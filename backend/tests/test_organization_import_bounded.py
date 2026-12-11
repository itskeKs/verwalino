"""The organization import is bounded in memory and linear in time, whatever the archive size (#1333).

The archive is extracted into a private run directory on the documents volume, never into the temporary directory;
originals move into the store by path instead of passing through memory; the record of an original and the insertion
order of the rows are found in linear time. Expected figures are written by hand: a chain of rows listed child first
is inserted root first, one row per pass of the former pass loop.
"""
import asyncio
import gc
import hashlib
import json
import os
import random
import stat
import time
import tracemalloc
import uuid
from contextlib import contextmanager, suppress
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.config import settings
from app.core.storage import LocalFsDocumentStore, get_store, make_storage_key, set_store
from app.core.transfer_capacity import get_transfer_capacity
from app.services import organization_import_service as service
from tests.test_organization_archive_limits import archive_bytes
from tests.test_organization_export import FullTemporaryDirectory, unpack
from tests.test_organization_export import export_store as export_store  # noqa: F401
from tests.test_organization_import import (  # noqa: F401
    exported, import_target as import_target, repack, source_organization_deleted)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401

MiB = 1024**2


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def local_store(tmp_path):
    previous = get_store()
    store = LocalFsDocumentStore(tmp_path / 'documents')
    set_store(store)
    try:
        yield store
    finally:
        set_store(previous)


def best_seconds(run, repeats=5):
    """The fastest of a few runs, with the collector paused: a ratio of two sizes, never an absolute time, is asserted."""
    times = []
    for _ in range(repeats):
        gc.collect()
        gc.disable()
        try:
            started = time.perf_counter()
            run()
            times.append(time.perf_counter() - started)
        finally:
            gc.enable()
    return min(times)


# Dependency order -----------------------------------------------------------------------------------------------------

def child_first_chain(rows):
    """Row i names row i + 1 as its parent; the last row is the root. The former pass loop inserted one row per pass."""
    supplies = [('node', str(position)) for position in range(rows)]

    def dependencies(position):
        return [('node', str(position + 1))] if position + 1 < rows else []
    return supplies, dependencies


@pytest.mark.no_db
def test_dependency_order_is_linear_in_the_number_of_rows():
    from app.services.organization_import_service import insertion_order
    rows = get_transfer_capacity().rows
    assert rows == 20_000  # the row limit of today's capacity table, the size this test is about
    supplies, dependencies = child_first_chain(rows)
    evaluations = 0

    def counted(position):
        nonlocal evaluations
        evaluations += 1
        if evaluations > 2 * rows:
            raise AssertionError(f'more than {2 * rows} dependency evaluations for {rows} rows')
        return dependencies(position)

    order, unresolved = insertion_order(supplies, counted)
    assert order == list(range(rows - 1, -1, -1)) and unresolved == []
    assert evaluations == rows
    # Four times the rows take about four times as long (a little more for the heap); the pass loop took sixteen times.
    small, large = (child_first_chain(rows // 4), child_first_chain(rows))
    ratio = best_seconds(lambda: insertion_order(*large)) / best_seconds(lambda: insertion_order(*small))
    assert ratio < 8, ratio


def former_pass_loop(supplies, dependencies, present, groups):
    """The pass loop of the import before #1333, as the reference of the order: every pass reads every waiting row in
    archive position and inserts it when every key it waits for is present; a group is present when all its members are."""
    inserted = set(present)

    def supplied(key):
        return all(member in inserted for member in groups[key]) if key in groups else key in inserted

    pending, order = list(range(len(supplies))), []
    while pending:
        progress = False
        for position in pending[:]:
            if all(supplied(key) for key in dependencies[position]):
                inserted.add(supplies[position])
                order.append(position)
                pending.remove(position)
                progress = True
        if not progress:
            break
    return order, pending


@pytest.mark.no_db
def test_insertion_order_is_the_order_of_the_former_pass_loop():
    """Ties are broken exactly as before: pass first, then archive position; cycles and missing keys stay unresolved.

    Random archives of up to 40 rows: keys shared by several rows (a context hangs on its notice), keys no row supplies,
    keys present before the first row (a reused account), groups (all grants of a scope) and cycles."""
    from app.services.organization_import_service import insertion_order
    generator = random.Random(1333)
    for _ in range(3000):
        rows = generator.randint(0, 40)
        pool = [('row', str(number)) for number in range(generator.randint(1, 45))]
        supplies = [generator.choice(pool) for _ in range(rows)]
        groups = {('group', str(number), None): generator.sample(pool, generator.randint(0, min(4, len(pool))))
                  for number in range(generator.randint(0, 3))}
        keys = pool + list(groups)
        present = set(generator.sample(pool, generator.randint(0, min(3, len(pool)))))
        dependencies = [[generator.choice(keys) for _ in range(generator.randint(0, 3))] for _ in range(rows)]
        expected = former_pass_loop(supplies, dependencies, present, groups)
        assert insertion_order(supplies, dependencies.__getitem__, present, groups) == expected, (
            supplies, dependencies, present, groups)


# Lookup of the records of originals --------------------------------------------------------------------------------

class CountedRow(dict):
    """A row that counts how often it is read."""
    reads = 0
    limit = None

    def _read(self):
        CountedRow.reads += 1
        if CountedRow.limit is not None and CountedRow.reads > CountedRow.limit:
            raise AssertionError(f'more than {CountedRow.limit} row reads')

    def get(self, key, default=None):
        self._read()
        return super().get(key, default)

    def __getitem__(self, key):
        self._read()
        return super().__getitem__(key)


@pytest.mark.no_db
def test_original_lookup_is_not_quadratic():
    from app.services.organization_import_service import original_records
    rows = get_transfer_capacity().rows
    attachments = [CountedRow(id=str(uuid.UUID(int=number))) for number in range(rows)]
    documents = {('attachment', row['id']): f"documents/{row['id']}" for row in attachments[::4]}
    assert len(documents) == 5_000
    CountedRow.reads, CountedRow.limit = 0, 2 * rows
    try:
        records = original_records(documents, {'attachment': attachments, 'person': [CountedRow(id='p')] * rows})
        assert CountedRow.reads <= rows, CountedRow.reads
    finally:
        CountedRow.limit = None
    assert all(records.get(key) is attachments[4 * number] for number, key in enumerate(documents))
    assert records.get(('attachment', 'not archived')) is None


# Extraction directory -------------------------------------------------------------------------------------------------

@pytest.mark.no_db
@pytest.mark.parametrize('outcome', ['success', 'refusal', 'exception', 'cancellation'])
def test_the_extraction_directory_is_private_and_gone_after_every_outcome(local_store, outcome):
    organization = uuid.uuid4()
    root = local_store._root / '.organization-imports'
    content = b'%PDF-1.4\n' + bytes(70 * 1024)
    seen = {}
    with suppress(HTTPException, RuntimeError, asyncio.CancelledError):
        with service.read_archive(archive_bytes(extra={'documents/original': content}), organization) as (_, _, members):
            path, digest = members['documents/original']
            seen.update(run=path.parent, digest=digest, content=path.read_bytes(),
                        modes=(mode(root), mode(root / str(organization)), mode(path.parent)))
            if outcome == 'refusal':
                service.refuse('Synthetic refusal')
            if outcome == 'exception':
                raise RuntimeError('synthetic failure during the restore')
            if outcome == 'cancellation':
                raise asyncio.CancelledError
    assert seen['run'].parent == root / str(organization)
    assert seen['modes'] == (0o700, 0o700, 0o700)
    assert (seen['content'], seen['digest']) == (content, hashlib.sha256(content).hexdigest())
    assert not seen['run'].exists() and not (root / str(organization)).exists()


@pytest.mark.no_db
def test_a_refused_archive_leaves_no_extraction_directory_and_a_remnant_stays_for_the_sweep(local_store):
    organization = uuid.uuid4()
    directory = local_store._root / '.organization-imports' / str(organization)
    remnant = directory / str(uuid.uuid4())
    remnant.mkdir(parents=True)
    (remnant / '0').write_bytes(b'left behind by a killed run')
    files = unpack(archive_bytes().getvalue())
    files['entities/organization.jsonl'] += b'\n'  # no longer matches its checksum
    with pytest.raises(HTTPException) as refusal:
        with service.read_archive(archive_bytes_from(files), organization):
            pytest.fail('a damaged archive was accepted')
    assert refusal.value.detail['message'] == 'Die Prüfsumme einer Archivdatei stimmt nicht.'
    assert [path.name for path in directory.iterdir()] == [remnant.name]


def archive_bytes_from(files):
    import io
    import tarfile
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    output.seek(0)
    return output


@pytest.mark.no_db
def test_the_daily_sweep_removes_import_runs_older_than_a_day_and_nothing_else(local_store, tmp_path):
    from app.services.organization_export_service import cleanup_expired_exports
    root = local_store._root / '.organization-imports'
    organization = root / str(uuid.uuid4())
    killed, running, foreign = (organization / str(uuid.uuid4()), organization / str(uuid.uuid4()),
                                organization / 'not-a-run')
    outside = tmp_path / 'outside'
    for directory in (killed, running, foreign, outside):
        directory.mkdir(parents=True)
        (directory / '0').write_bytes(b'extracted member')
    linked = organization / str(uuid.uuid4())
    linked.symlink_to(outside, target_is_directory=True)
    day_ago = time.time() - 25 * 3600
    for directory in (killed, foreign, outside):
        os.utime(directory, (day_ago, day_ago))
    assert cleanup_expired_exports() == 1
    assert not killed.exists()
    assert running.exists() and foreign.exists() and (outside / '0').read_bytes() == b'extracted member'


# Storing an original by path -----------------------------------------------------------------------------------------

@pytest.mark.no_db
def test_an_original_moves_into_the_store_and_the_same_bytes_share_one_object(local_store):
    organization = str(uuid.uuid4())
    run = local_store._root / '.organization-imports' / organization / str(uuid.uuid4())
    run.mkdir(parents=True)
    content = b'%PDF-1.4\n' + os.urandom(200 * 1024)
    digest = hashlib.sha256(content).hexdigest()
    key = make_storage_key(organization, digest)
    first, second = run / '0', run / '1'
    first.write_bytes(content)
    second.write_bytes(content)
    stored = local_store.put_path(key, first, digest, content_type='application/pdf')
    assert (stored.uri, stored.sha256, stored.byte_size, stored.backend) == (key, digest, len(content), 'LOCAL_FS')
    assert not first.exists() and local_store.get(key) == content
    assert mode(local_store._resolve_key(key)) == 0o400
    assert local_store.put_path(key, second, digest, content_type='application/pdf') == stored
    assert not second.exists()
    assert [path.name for path in (local_store._root / organization).rglob('*.bin')] == [f'{digest}.bin']


@pytest.mark.no_db
def test_an_original_that_does_not_hash_to_its_key_is_not_moved(local_store):
    organization = str(uuid.uuid4())
    run = local_store._root / '.organization-imports' / organization / str(uuid.uuid4())
    run.mkdir(parents=True)
    source = run / '0'
    source.write_bytes(b'%PDF-1.4\nchanged after it was hashed')
    digest = hashlib.sha256(b'%PDF-1.4\nas it was hashed').hexdigest()
    with pytest.raises(ValueError):
        local_store.put_path(make_storage_key(organization, digest), source, digest, content_type='application/pdf')
    assert source.read_bytes() == b'%PDF-1.4\nchanged after it was hashed'
    assert not local_store.exists(make_storage_key(organization, digest))


@pytest.mark.parametrize('limit', ['upload_bytes', 'storage_bytes'])
async def test_the_path_form_refuses_a_plan_one_byte_too_small_before_any_move(rent_world, local_store, monkeypatch, limit):
    from app.core import quotas
    from app.core.db import get_tenant_session
    from app.core.storage import put_document_from_path
    from app.services.quota_service import database_usage
    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    run = local_store._root / '.organization-imports' / str(rent_world['org']) / str(uuid.uuid4())
    run.mkdir(parents=True)
    source = run / '0'
    content = b'%PDF-1.4\n' + bytes(4096)
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    key = make_storage_key(str(rent_world['org']), digest)

    async def store_by_path():
        async with get_tenant_session(rent_world['org']) as db:
            await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {'actor': str(rent_world['admin'])})
            usage = (await database_usage(db, rent_world['org']))['storage_bytes']
            allowed = len(content) if limit == 'upload_bytes' else usage + len(content)
            monkeypatch.setattr(quotas, 'FREE_PLAN', replace(quotas.FREE_PLAN, **{limit: allowed - shortfall}))
            return await put_document_from_path(db, rent_world['org'], source, digest, content_type='application/pdf')

    shortfall = 1
    with pytest.raises(HTTPException) as refusal:
        await store_by_path()
    assert refusal.value.status_code == 413
    assert source.read_bytes() == content and not local_store.exists(key)
    shortfall = 0
    stored = await store_by_path()
    assert stored.uri == key and not source.exists() and local_store.get(key) == content


# Through the import ---------------------------------------------------------------------------------------------------

def with_attachment_originals(files, contents):
    """The archive with one more attachment per content, each a copy of its first attachment row with its own original."""
    manifest = json.loads(files['manifest.json'])
    rows = [json.loads(line) for line in files['entities/attachment.jsonl'].splitlines()]
    template = rows[0]
    for content in contents:
        identity = str(uuid.uuid4())
        digest = hashlib.sha256(content).hexdigest()
        rows.append({**template, 'id': identity, 'source_id': identity, 'content_sha256': digest,
                     'content_byte_size': len(content),
                     'storage_uri': make_storage_key(manifest['organization']['id'], digest)})
        files = {**files, f'documents/{identity}': content}
        manifest['documents'].append({'entity': 'attachment', 'id': identity, 'member': f'documents/{identity}'})
    manifest['row_counts']['attachment'] = len(rows)
    files['entities/attachment.jsonl'] = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    files['manifest.json'] = json.dumps(manifest).encode()
    return repack(files)


async def source_with_one_attachment(rent_world):
    async with api_client(rent_world) as api:
        response = await api.post('/api/attachments', data={'property_id': str(rent_world['property'])},
                                  files={'file': ('original.pdf', b'%PDF-1.4\nfirst original\n%%EOF', 'application/pdf')})
        assert response.status_code == 201, response.text
    return unpack(await exported(rent_world))


async def empty_target(rent_db, confirmed_second_factor):
    """One more empty organization with its administrator, as `import_target` makes one."""
    target = {'org': uuid.uuid4(), 'admin': uuid.uuid4(), 'email': f'target-{uuid.uuid4().hex}@rent-change.invalid'}
    await rent_db.execute(text("INSERT INTO organization(id,name) VALUES (:org,'Empty target')"), target)
    await rent_db.execute(text('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name)
        VALUES (:admin,:org,:email,'keep-this-account','Target admin')'''), target)
    await rent_db.execute(text("INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:admin,'OWNER_ADMIN')"), target)
    await rent_db.commit()
    if settings.deployment_mode == 'hosted':
        confirmed_second_factor(target['org'], target['admin'])
    return target


async def hand_address_to(rent_db, address, target):
    """The sign-in address moves to `target`'s administrator, who then imports as the archived administrator.

    An attachment names its uploader, and the import refuses one uploaded by a placeholder account (see the runbook);
    `source_organization_deleted` freed the address of the source's administrator for the first target."""
    await rent_db.execute(text("""UPDATE "user" SET email=id::text||'@handed-on.invalid'
        WHERE lower(btrim(email))=lower(btrim(:email))"""), {'email': address})
    await rent_db.execute(text('UPDATE "user" SET email=:email WHERE id=:admin'), {'email': address, 'admin': target['admin']})
    await rent_db.commit()


def original(number, size):
    """Distinct, compressible bytes: the archive stays small while the originals are large."""
    head = b'%PDF-1.4\n%' + str(number).encode() + b'\n'
    return head + bytes(size - len(head))


async def test_import_writes_nothing_under_the_temporary_directory(
        rent_world, import_target, rent_db, export_store, monkeypatch, tmp_path):
    archive = with_attachment_originals(await source_with_one_attachment(rent_world), [original(1, 300 * 1024)])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    refusing = tmp_path / 'read-only-tmp'
    refusing.mkdir()
    refusing.chmod(0o500)
    monkeypatch.setenv('TMPDIR', str(refusing))
    monkeypatch.setattr('tempfile.tempdir', str(refusing))
    temporary = FullTemporaryDirectory(monkeypatch)
    moved = []
    stored = getattr(service, 'put_document_from_path', None)

    async def recorded(db, organization, source, *args, **kwargs):
        moved.append(source.parent)
        return await stored(db, organization, source, *args, **kwargs)
    monkeypatch.setattr(service, 'put_document_from_path', recorded, raising=False)
    try:
        async with api_client(import_target) as api:
            response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
    finally:
        refusing.chmod(0o700)
    assert response.status_code == 200, response.text
    assert temporary.refused == [] and list(refusing.iterdir()) == []
    imports = export_store._root / '.organization-imports' / str(import_target['org'])
    assert len(moved) == 2 and {run.parent for run in moved} == {imports}
    assert not imports.exists()


async def test_import_memory_does_not_grow_with_the_number_of_originals(
        rent_world, rent_db, export_store, confirmed_second_factor, monkeypatch):
    """Peak traced allocation of the import, which holds 64 KiB of an original at a time.

    32 originals of 2 MiB, and 4 of 16 MiB, cost what 4 originals of 2 MiB cost, within MARGIN. A whole original in
    memory (`read_bytes()`) passes the first comparison, since it holds one original at a time, and fails the second by
    14 MiB. The margin covers what grows with the rows of the larger archives and the allocator's noise, measured in the
    PR at well below 1 MiB."""
    margin = 8 * MiB
    files = await source_with_one_attachment(rent_world)
    archives = {
        'warm-up': with_attachment_originals(files, [original(number, 2 * MiB) for number in range(4)]),
        '4 x 2 MiB': with_attachment_originals(files, [original(number, 2 * MiB) for number in range(4)]),
        '32 x 2 MiB': with_attachment_originals(files, [original(number, 2 * MiB) for number in range(32)]),
        '4 x 16 MiB': with_attachment_originals(files, [original(number, 16 * MiB) for number in range(4)]),
    }
    restore, peaks = service.import_organization, {}

    async def measured(*args, **kwargs):
        tracemalloc.start()
        try:
            return await restore(*args, **kwargs)
        finally:
            peaks[name] = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
    monkeypatch.setattr(service, 'import_organization', measured)
    address = await rent_db.scalar(text('SELECT email FROM "user" WHERE id=:id'), {'id': rent_world['admin']})
    for number, (name, archive) in enumerate(archives.items()):
        target = await empty_target(rent_db, confirmed_second_factor)
        if number:
            await hand_address_to(rent_db, address, target)
        else:
            await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], target)
        async with api_client(target) as api:
            response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert response.status_code == 200, response.text
    print('import peaks (MiB):', {name: round(peak / MiB, 2) for name, peak in peaks.items()})
    assert peaks['32 x 2 MiB'] <= peaks['4 x 2 MiB'] + margin, peaks
    assert peaks['4 x 16 MiB'] <= peaks['4 x 2 MiB'] + margin, peaks


async def test_the_import_finds_the_record_of_each_original_in_linear_time(
        rent_world, rent_db, export_store, confirmed_second_factor, monkeypatch):
    """Reads of the archived attachment rows during a whole import of N and of 2N originals (the guard of #1333).

    Each row is read a fixed number of times by the validation, so the reads grow in proportion to the rows: 2N
    originals cost less than 2.4 times what N cost: 1.99 times today. A scan of the rows of the entity for every
    original, which the helper test cannot see once the import stops calling it, reads N / 2 rows per original: 2.8
    times at N = 64."""
    count = 64
    files = await source_with_one_attachment(rent_world)
    archives = {size: with_attachment_originals(files, [original(number, 1024) for number in range(size)])
                for size in (count, 2 * count)}
    reads, read_archive = {}, service.read_archive

    @contextmanager
    def counting(*args, **kwargs):
        with read_archive(*args, **kwargs) as (manifest, entities, members):
            entities['attachment'] = [CountedRow(row) for row in entities['attachment']]
            CountedRow.reads = 0
            yield manifest, entities, members
    monkeypatch.setattr(service, 'read_archive', counting)
    address = await rent_db.scalar(text('SELECT email FROM "user" WHERE id=:id'), {'id': rent_world['admin']})
    for number, (size, archive) in enumerate(archives.items()):
        target = await empty_target(rent_db, confirmed_second_factor)
        if number:
            await hand_address_to(rent_db, address, target)
        else:
            await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], target)
        async with api_client(target) as api:
            response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert response.status_code == 200, response.text
        reads[size] = CountedRow.reads
    print('attachment row reads:', reads)
    assert reads[count] >= count, reads  # the rows are counted at all
    assert reads[2 * count] < 2.4 * reads[count], reads


async def test_two_rows_with_the_same_original_bytes_share_one_stored_object(rent_world, import_target, rent_db, export_store):
    same = original(7, 64 * 1024)
    archive = with_attachment_originals(await source_with_one_attachment(rent_world), [same, same])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert response.status_code == 200, response.text
    key = make_storage_key(str(import_target['org']), hashlib.sha256(same).hexdigest())
    uris = (await rent_db.execute(text('SELECT storage_uri FROM attachment WHERE organization_id=:org AND content_sha256=:sha'),
                                  {'org': import_target['org'], 'sha': hashlib.sha256(same).hexdigest()})).scalars().all()
    await rent_db.rollback()
    assert uris == [key, key]
    assert export_store.get(key) == same
    assert len(list((export_store._root / str(import_target['org'])).rglob('*.bin'))) == 2  # the first attachment and this one


async def test_an_exception_during_the_restore_leaves_no_extraction_directory_and_no_original(
        rent_world, import_target, export_store, monkeypatch):
    archive = with_attachment_originals(await source_with_one_attachment(rent_world), [original(3, 100 * 1024)])
    imports = export_store._root / '.organization-imports' / str(import_target['org'])
    extracted = []

    def fail(*args, **kwargs):
        extracted.append(sum(1 for path in imports.rglob('*') if path.is_file()))
        raise RuntimeError('synthetic failure during the restore')
    monkeypatch.setattr(service, 'insertion_order', fail, raising=False)
    monkeypatch.setattr(service, 'remap', fail)
    async with api_client(import_target) as api:
        with pytest.raises(RuntimeError, match='synthetic failure during the restore'):
            await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
    # Every member of the archive lay in the run directory when the restore failed: the manifest, the entity files,
    # their CSV companions, the README and both originals.
    assert extracted and extracted[0] == len(unpack(archive))
    assert not imports.exists()
    assert not list((export_store._root / str(import_target['org'])).rglob('*.bin'))
