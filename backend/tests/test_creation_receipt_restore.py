"""The import restores creation receipts and CSV import batches with their archived actor (issue #750, ADR 0016).

A property made in the property form keeps a `property_creation_receipt`, a CSV master-data import keeps a
`master_import_batch` and a receipt for each property it made, and the source refuses to delete a property, unit or person
one of them names: 409 "Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen
Eintrag fest. Er kann deshalb nicht gelöscht werden.". The import left both tables out, so
the same records could be deleted in the restored organization (204). Their insert policies bind `actor_user_id` to the
signed-in user, and the archived actor is an inactive placeholder whenever the importing administrator does not carry the
archived actor's address. The import names the very row it restores and its archived actor in a transaction-local setting,
and each policy has one more way in for that row (revision 0234). That only the import sets the settings is checked beside
the other markers in `test_dunning_context_restore.py`.

The source refuses the deletion whoever made the receipt, but a receipt is read only by its own actor, and the export reads
under the exporting administrator's row-level security; so the export, and only the export, reads every member's receipts
and batches (the setting `app.organization_export`, revision 0234), and a batch is carried with the records of it that the
archive holds.
"""
import importlib
import json
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from tests.conftest import APP_RW_URL, MIGRATOR_SYNC_URL, MIGRATOR_URL
from tests.test_master_import import apply, body, preview
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import import_target as import_target, repack, source_organization_deleted
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401

RECEIPT = 'Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag fest. Er kann deshalb nicht gelöscht werden.'
MARKERS = {'property_creation_receipt': 'app.organization_import_property_creation_receipt',
           'master_import_batch': 'app.organization_import_master_import_batch'}
FORM_PROPERTY = {'name': 'Formhaus', 'street': 'Formweg 3', 'zip_code': '12345', 'city': 'Teststadt',
                 'management_type': 'MIET', 'fiscal_year_start_month': 1}
# A CSV property with one Wohnung, a CSV property without a unit and one contact: the first property is held by its unit,
# so only the second shows the receipt of a CSV property.
CSV_ROWS = [
    {'kind': 'property', 'key': 'P1', 'name': 'CSV Haus mit Wohnung', 'street': 'CSV-Weg 7', 'zip_code': '12345',
     'city': 'Teststadt', 'management_type': 'MIET'},
    {'kind': 'property', 'key': 'P2', 'name': 'CSV Haus ohne Wohnung', 'street': 'CSV-Weg 9', 'zip_code': '12345',
     'city': 'Teststadt', 'management_type': 'MIET'},
    {'kind': 'unit', 'key': 'U1', 'property_key': 'P1', 'number': 'W1', 'area': '60,25', 'heated_area': '55.00',
     'usage_type': 'WOHNUNG'},
    {'kind': 'person', 'key': 'C1', 'first_name': 'Carla', 'last_name': 'Import', 'email': 'carla.import@example.invalid'},
]


async def made_in_the_form_and_by_csv(api, world, unit_number='W9'):
    """What a user does: "+ Neues Objekt" (the form always sends an Idempotency-Key), a Wohnung and a contact in their
    forms, and one CSV master-data import. Returns {label: (route, id)}."""
    made = {}
    created = await api.post('/api/properties', headers={'Idempotency-Key': str(uuid.uuid4())}, json=FORM_PROPERTY)
    assert created.status_code == 201, created.text
    made['form property'] = ('properties', created.json()['id'])
    unit = await api.post('/api/units', json={'property_id': str(world['property']), 'number': unit_number, 'usage_type': 'WOHNUNG'})
    assert unit.status_code == 201, unit.text
    made['form unit'] = ('units', unit.json()['id'])
    person = await api.post('/api/persons', json={'first_name': 'Fritz', 'last_name': 'Formular'})
    assert person.status_code == 201, person.text
    made['form person'] = ('persons', person.json()['id'])
    value = body(CSV_ROWS)
    applied = await apply(api, value, await preview(api, value))
    assert applied.status_code == 201, applied.text
    ids = {row['key']: row['id'] for row in applied.json()['rows']}
    made.update({'CSV property without unit': ('properties', ids['P2']), 'CSV unit': ('units', ids['U1']),
                 'CSV person': ('persons', ids['C1'])})
    return made


# What deleting each record answers, in the source as after the restore: a receipt names the form property, and the CSV
# batch names everything the import made; the Wohnung and the contact made in their forms have no receipt.
EXPECTED = {
    'form property': (409, RECEIPT), 'CSV property without unit': (409, RECEIPT), 'CSV unit': (409, RECEIPT),
    'CSV person': (409, RECEIPT), 'form unit': (204, None), 'form person': (204, None),
}


async def delete_answers(api, made, ids=None):
    answers = {}
    for label, (route, identity) in made.items():
        kind = {'properties': 'property', 'units': 'unit', 'persons': 'person'}[route]
        response = await api.delete(f'/api/{route}/{ids[kind][identity] if ids else identity}')
        answers[label] = (response.status_code, response.json()['detail'] if response.status_code == 409 else None)
    return answers


async def receipt_rows(db, org):
    receipts = (await db.execute(text('SELECT actor_user_id::text,request_key::text,request_digest,property_id::text,'
        "to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.US') AS created FROM property_creation_receipt "
        'WHERE organization_id=:org ORDER BY property_id'), {'org': org})).mappings().all()
    batches = (await db.execute(text('SELECT actor_user_id::text,request_key::text,request_digest,result,'
        "to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.US') AS created FROM master_import_batch "
        'WHERE organization_id=:org'), {'org': org})).mappings().all()
    return [dict(row) for row in receipts], [dict(row) for row in batches]


@pytest.mark.parametrize('restore', ['source_deleted_same_address', 'source_deleted_other_address', 'beside_the_living_source'])
async def test_restored_records_keep_the_deletion_refusal_of_their_receipts(
    rent_world, import_target, rent_db, export_store, restore,
):
    async with api_client(rent_world) as api:
        made = await made_in_the_form_and_by_csv(api, rent_world)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
        # The source refuses the records a receipt names; a refused deletion changes nothing.
        assert await delete_answers(api, made) == EXPECTED
    files = unpack(archive.content)
    assert (len(files['entities/property_creation_receipt.jsonl'].splitlines()),
            len(files['entities/master_import_batch.jsonl'].splitlines())) == (3, 1)
    source_receipts, source_batches = await receipt_rows(rent_db, rent_world['org'])
    await rent_db.rollback()
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    elif restore == 'source_deleted_other_address':
        await rent_db.execute(text("""UPDATE "user" SET email=id::text||'@deleted.invalid' WHERE organization_id=:org"""),
                              {'org': rent_world['org']})
        await rent_db.commit()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('receipts.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        assert (answer.json()['row_counts']['property_creation_receipt'], answer.json()['row_counts']['master_import_batch']) == (3, 1)
        # The restored organization refuses exactly what the source refuses.
        assert await delete_answers(api, made, ids) == EXPECTED
    # The receipts are those of the source, the actor being the account the archived administrator maps to: the importing
    # administrator where they carry the archived address, otherwise the archived administrator's placeholder.
    actor = ids['user'][str(rent_world['admin'])]
    if restore == 'source_deleted_same_address':
        assert actor == str(import_target['admin'])
    else:
        assert actor != str(import_target['admin'])
        account = (await rent_db.execute(text('SELECT is_active,password_hash FROM "user" WHERE id=:id'), {'id': actor})).one()
        assert (account.is_active, account.password_hash) == (False, '!')
    restored_receipts, restored_batches = await receipt_rows(rent_db, import_target['org'])
    assert sorted((row['actor_user_id'], row['request_digest'], row['property_id'], row['created']) for row in restored_receipts) == sorted(
        (actor, row['request_digest'], ids['property'][row['property_id']], row['created']) for row in source_receipts)
    batch, = restored_batches
    source_batch, = source_batches
    assert (batch['actor_user_id'], batch['request_digest'], batch['created']) == (
        actor, source_batch['request_digest'], source_batch['created'])
    assert batch['result'] == {**source_batch['result'], 'rows': [
        {**row, 'id': ids[row['kind']][row['id']]} for row in source_batch['result']['rows']]}
    # Request keys are renewed like every request identity of an import; the source keeps its own.
    assert not {row['request_key'] for row in restored_receipts + restored_batches} & {
        row['request_key'] for row in source_receipts + source_batches}
    await rent_db.rollback()
    # A foreign organization sees none of it and cannot address the restored records.
    async with api_client(rent_world, foreign=True) as foreign:
        for label, (route, identity) in made.items():
            if EXPECTED[label][0] == 409:
                kind = {'properties': 'property', 'units': 'unit', 'persons': 'person'}[route]
                assert (await foreign.delete(f'/api/{route}/{ids[kind][identity]}')).status_code == 404, label
    assert await foreign_count(rent_world, import_target['org']) == (0, 0)


@pytest.fixture
async def members(rent_db, rent_world, confirmed_second_factor):
    """The organization of `rent_world` with a second administrator beside its administrator, clerk and reader."""
    world = dict(rent_world)
    world['second_admin'] = await add_user(rent_db, world['org'], active=True, password_hash='unused-synthetic-password',
                                           role='OWNER_ADMIN')
    await rent_db.commit()
    if settings.deployment_mode == 'hosted':
        confirmed_second_factor(world['org'], world['second_admin'])
    return world


@pytest.mark.parametrize('restore', ['source_deleted_same_address', 'beside_the_living_source'])
async def test_records_a_clerk_or_another_administrator_made_keep_their_deletion_refusal(
    members, import_target, rent_db, export_store, restore,
):
    """The source refuses the deletion whoever made the receipt; the archive the administrator exports holds the receipts
    and batches of the clerk and of the second administrator too, and the restore refuses the same deletions."""
    made = {}
    # The Wohnung each makes in the form goes to the same property, so each gets its own number.
    for creator, unit_number in (('clerk', 'W8'), ('second_admin', 'W9')):
        async with api_client(members, creator) as api:
            made.update({(creator, label): record
                         for label, record in (await made_in_the_form_and_by_csv(api, members, unit_number)).items()})
    expected = {(creator, label): EXPECTED[label] for creator, label in made}
    async with api_client(members) as api:
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
        # The download compares the archive with what its administrator reads now: the same receipts.
        downloaded = await api.get(f"/api/organizations/export/{archive.headers['X-Export-ID']}")
        assert (downloaded.status_code, downloaded.content == archive.content) == (200, True)
        assert await delete_answers(api, made) == expected
    files = unpack(archive.content)
    # Per creator one form receipt, one receipt per CSV property (two) and one batch.
    archived = {table: [json.loads(line) for line in files[f'entities/{table}.jsonl'].splitlines()] for table in INSERTS}
    assert sorted(row['actor_user_id'] for row in archived['property_creation_receipt']) == sorted(
        [str(members['clerk'])] * 3 + [str(members['second_admin'])] * 3)
    assert sorted(row['actor_user_id'] for row in archived['master_import_batch']) == sorted(
        [str(members['clerk']), str(members['second_admin'])])
    # Each batch whole: two properties, one unit, one contact.
    assert [row['result']['counts'] for row in archived['master_import_batch']] == [
        {'properties': 2, 'units': 1, 'persons': 1}] * 2
    assert all(len(row['result']['rows']) == 4 for row in archived['master_import_batch'])
    await rent_db.rollback()
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, members['org'], members['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('members.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        assert (answer.json()['row_counts']['property_creation_receipt'], answer.json()['row_counts']['master_import_batch']) == (6, 2)
        assert await delete_answers(api, made, ids) == expected
    # The actor of each restored receipt and batch is the placeholder of the member who made it, never the importer.
    placeholders = {ids['user'][str(members[creator])] for creator in ('clerk', 'second_admin')}
    for placeholder in placeholders:
        account = (await rent_db.execute(text('SELECT is_active,password_hash FROM "user" WHERE id=:id'), {'id': placeholder})).one()
        assert (account.is_active, account.password_hash) == (False, '!')
    assert str(import_target['admin']) not in placeholders
    restored_receipts, restored_batches = await receipt_rows(rent_db, import_target['org'])
    assert sorted(row['actor_user_id'] for row in restored_receipts) == sorted(
        [ids['user'][str(members['clerk'])]] * 3 + [ids['user'][str(members['second_admin'])]] * 3)
    assert sorted(row['actor_user_id'] for row in restored_batches) == sorted(placeholders)
    await rent_db.rollback()
    assert await foreign_count(members, import_target['org']) == (0, 0)


async def foreign_count(world, org):
    """What the foreign administrator's session reads of the receipts of `org` under row-level security."""
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.connect() as connection, connection.begin():
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                     {'org': str(world['foreign_org']), 'user': str(world['foreign_admin'])})
            return tuple([await connection.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), {'org': org})
                          for table in ('property_creation_receipt', 'master_import_batch')])
    finally:
        await engine.dispose()


async def test_a_receipt_whose_actor_the_archive_does_not_hold_refuses_the_whole_import(
    rent_world, import_target, rent_db, export_store,
):
    """The actor of a restored receipt is an account the archive restores; one the archive does not hold is a missing
    dependency, and the import writes nothing."""
    async with api_client(rent_world) as api:
        created = await api.post('/api/properties', headers={'Idempotency-Key': str(uuid.uuid4())}, json=FORM_PROPERTY)
        assert created.status_code == 201, created.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    stranger = str(uuid.uuid4())
    receipt, = [json.loads(line) for line in files['entities/property_creation_receipt.jsonl'].splitlines()]
    files['entities/property_creation_receipt.jsonl'] = json.dumps({**receipt, 'actor_user_id': stranger}).encode() + b'\n'
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('stranger.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert {'entity': 'user', 'source_ids': [stranger], 'count': 1} in answer.json()['detail']['missing_dependencies']
    assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), {'org': import_target['org']}) == 0
    await rent_db.rollback()


# ---- the policies themselves: direct writes under the runtime role ---------------------------------------

INSERTS = {
    'property_creation_receipt': text('INSERT INTO property_creation_receipt(organization_id,actor_user_id,request_key,'
                                      "request_digest,property_id) VALUES (:org,:actor,:request,repeat('a',64),:property)"),
    'master_import_batch': text('INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)'
                                """ VALUES (:org,:actor,:request,repeat('a',64),CAST('{"rows": [], "counts": {}}' AS jsonb))"""),
}
TABLES = pytest.mark.parametrize('table', list(INSERTS))


async def add_user(db, org, *, active, password_hash, role=None):
    user = uuid.uuid4()
    await db.execute(text('INSERT INTO "user"(id,organization_id,email,password_hash,display_name,is_active)'
                          " VALUES (:user,:org,:email,:hash,'Probe',:active)"),
                     {'user': user, 'org': org, 'email': f'{user}@probe.invalid', 'hash': password_hash, 'active': active})
    if role:
        await db.execute(text('INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:user,:role)'),
                         {'org': org, 'user': user, 'role': role})
    return user


@pytest.fixture
async def probe(rent_db, rent_world):
    """The administrator, clerk and reader of the organization, and the accounts a restore may name as actor."""
    ids = dict(rent_world)
    ids.update(
        placeholder=await add_user(rent_db, ids['org'], active=False, password_hash='!'),
        colleague=await add_user(rent_db, ids['org'], active=True, password_hash='$argon2id$real', role='CLERK'),
        deactivated_colleague=await add_user(rent_db, ids['org'], active=False, password_hash='$argon2id$real'),
        foreign_placeholder=await add_user(rent_db, ids['foreign_org'], active=False, password_hash='!'))
    await rent_db.commit()
    return ids


async def insert_receipt(ids, table, *, actor, marker, request=None, user='admin', session_org=None, row_org=None,
                         marker_table=None):
    """One INSERT of a receipt as the runtime role would run it, in a transaction that is rolled back.

    The transaction-local settings are those of a request (organization, signed-in user) plus the import's marker where the
    case has one, under the setting of `marker_table` (by default the table's own). Returns the row count; a refusal is
    raised by the database.
    """
    request = request or uuid.uuid4()
    session_user = ids[user] if isinstance(user, str) else user
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                         {'org': str(session_org or ids['org']), 'user': str(session_user)})
                if marker is not None:
                    value = marker(request) if callable(marker) else marker
                    await connection.execute(text('SELECT set_config(:name,:value,true)'), {
                        'name': MARKERS[marker_table or table], 'value': value if isinstance(value, str) else json.dumps(value)})
                return (await connection.execute(INSERTS[table], {'org': row_org or ids['org'], 'actor': actor, 'request': request,
                                                                   'property': ids['property']})).rowcount
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def naming(actor, *, request=None):
    """The marker the import sets: the actor and the request key of the row it restores."""
    return lambda row: {'actor_user_id': str(actor), 'request_key': str(request or row)}


async def refused(ids, table, **kwargs):
    with pytest.raises(DBAPIError) as denied:
        await insert_receipt(ids, table, **kwargs)
    assert denied.value.orig.sqlstate == '42501' and table in str(denied.value), denied.value


@TABLES
async def test_the_policy_accepts_the_restore_of_this_row_for_its_archived_placeholder_actor(probe, table):
    assert await insert_receipt(probe, table, marker=naming(probe['placeholder']), actor=probe['placeholder']) == 1


@TABLES
async def test_a_receipt_for_another_actor_is_refused_without_the_marker(probe, table):
    """A request cannot forge a receipt for somebody else: without the import's marker the actor is the signed-in user."""
    for actor in ('placeholder', 'colleague', 'clerk', 'deactivated_colleague'):
        await refused(probe, table, marker=None, actor=probe[actor])
        await refused(probe, table, marker='', actor=probe[actor])
    # The ordinary path is untouched: the signed-in administrator's or clerk's own receipt, with or without a marker.
    assert await insert_receipt(probe, table, marker=None, actor=probe['admin']) == 1
    assert await insert_receipt(probe, table, marker=None, actor=probe['clerk'], user='clerk') == 1
    assert await insert_receipt(probe, table, marker=naming(probe['placeholder']), actor=probe['admin']) == 1


@TABLES
async def test_the_policy_refuses_a_marker_that_names_another_row_or_actor(probe, table):
    await refused(probe, table, marker=naming(probe['placeholder'], request=uuid.uuid4()), actor=probe['placeholder'])
    other = await add_user_committed(probe['org'])
    await refused(probe, table, marker=naming(other), actor=probe['placeholder'])
    # The marker of the other table does not open this one.
    other_table, = set(INSERTS) - {table}
    await refused(probe, table, marker=naming(probe['placeholder']), actor=probe['placeholder'], marker_table=other_table)


async def add_user_committed(org):
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            user = uuid.uuid4()
            await connection.execute(text('INSERT INTO "user"(id,organization_id,email,password_hash,display_name,is_active)'
                                          " VALUES (:user,:org,:email,'!','Probe',false)"),
                                     {'user': user, 'org': org, 'email': f'{user}@probe.invalid'})
            return user
    finally:
        await engine.dispose()


@TABLES
@pytest.mark.parametrize('account', ['colleague', 'deactivated_colleague', 'foreign_placeholder', 'clerk'])
async def test_the_policy_accepts_only_a_placeholder_of_this_organization(probe, table, account):
    """An active member, a colleague deactivated in the user list (their password is intact) and an account of another
    organization are no placeholder, whatever the marker says."""
    await refused(probe, table, marker=naming(probe[account]), actor=probe[account])


@TABLES
@pytest.mark.parametrize('marker', [
    pytest.param('{not json', id='malformed'), pytest.param('{"request_key": ', id='cut-off'), pytest.param('[]', id='array'),
    pytest.param('"text"', id='string'), pytest.param('7', id='number'), pytest.param('null', id='json-null'),
    pytest.param('{}', id='empty-object'), pytest.param('{"actor_user_id": 7, "request_key": 7}', id='numbers'),
    pytest.param('{"actor_user_id": "not-a-uuid", "request_key": "not-a-uuid"}', id='not-uuids'),
    pytest.param('{"actor_user_id": null, "request_key": null}', id='nulls'),
    pytest.param(lambda row: {'request_key': str(row)}, id='no-actor'),
    pytest.param(lambda row: {'actor_user_id': 'PLACEHOLDER'}, id='no-request-key')])
async def test_a_missing_or_malformed_marker_is_refused_like_any_other_actor_and_never_raises_another_error(probe, table, marker):
    """The policy answers false for a setting of any shape; the refusal is the policy's 42501, never a cast error."""
    if callable(marker):
        build = marker
        marker = lambda row: json.loads(json.dumps(build(row)).replace('PLACEHOLDER', str(probe['placeholder'])))  # noqa: E731
    await refused(probe, table, marker=marker, actor=probe['placeholder'])


@TABLES
async def test_the_marker_still_wants_an_active_administrator_of_this_organization(probe, rent_db, table):
    """The marker changes the actor comparison only, and only for an administrator's session: the import is
    administrator-only. A clerk and a reader, a foreign administrator and a deactivated administrator are refused."""
    marker = naming(probe['placeholder'])
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='clerk')
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='reader')
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user=uuid.uuid4())
    # A session of another organization inserts nothing into this one, nor does a foreign administrator who names it.
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='foreign_admin', session_org=probe['foreign_org'])
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='foreign_admin')
    # A foreign administrator cannot restore a receipt of their own placeholder into this organization either.
    await refused(probe, table, marker=naming(probe['foreign_placeholder']), actor=probe['foreign_placeholder'],
                  user='foreign_admin', session_org=probe['foreign_org'])
    await rent_db.execute(text('UPDATE "user" SET is_active=false WHERE id=:admin'), {'admin': probe['admin']})
    await rent_db.commit()
    await refused(probe, table, marker=marker, actor=probe['placeholder'])


@TABLES
async def test_a_receipt_stays_immutable_with_the_marker(probe, table):
    """No UPDATE or DELETE grant of the runtime role, and the immutability trigger refuses the owner of the table too."""
    for statement in (f"UPDATE {table} SET request_digest=repeat('0',64) WHERE organization_id=:org",
                      f'DELETE FROM {table} WHERE organization_id=:org'):
        engine = create_async_engine(APP_RW_URL)
        try:
            with pytest.raises(DBAPIError) as denied:
                async with engine.begin() as connection:
                    await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                             {'org': str(probe['org']), 'user': str(probe['admin'])})
                    await connection.execute(text('SELECT set_config(:name,:value,true)'), {
                        'name': MARKERS[table], 'value': json.dumps({'actor_user_id': str(probe['placeholder']), 'request_key': str(uuid.uuid4())})})
                    await connection.execute(text(statement), {'org': probe['org']})
            assert denied.value.orig.sqlstate == '42501', denied.value
        finally:
            await engine.dispose()


# ---- the export's read path ---------------------------------------------------------------------------

async def read_actors(ids, *, user, export=None, session_org=None, read_org=None):
    """The actors of the receipts and batches of `read_org` (by default the organization) that a session of the runtime
    role reads, signed in as `user` in `session_org`, with the export's setting naming `export` (None: not set)."""
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.connect() as connection, connection.begin():
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                     {'org': str(session_org or ids['org']), 'user': str(ids[user])})
            if export is not None:
                await connection.execute(text("SELECT set_config('app.organization_export',:value,true)"), {'value': str(export)})
            return {table: sorted(row[0] for row in await connection.execute(
                text(f'SELECT actor_user_id::text FROM {table} WHERE organization_id=:org'), {'org': read_org or ids['org']}))
                for table in INSERTS}
    finally:
        await engine.dispose()


async def test_only_the_export_of_an_active_administrator_reads_the_receipts_of_every_member(probe, rent_db):
    """While the export's setting names the organization, its active administrator reads every member's receipts and
    batches. Without the setting, with a setting naming another organization or a malformed one, the administrator reads
    their own only, as every request does; a clerk, a reader, a deactivated administrator and a session of another
    organization read with the setting exactly what they read without it."""
    probe['second_admin'] = await add_user(rent_db, probe['org'], active=True, password_hash='$argon2id$real', role='OWNER_ADMIN')
    for org, actors, property_id in (
            (probe['org'], ('admin', 'clerk', 'second_admin', 'placeholder'), probe['property']),
            (probe['foreign_org'], ('foreign_admin', 'foreign_placeholder'), probe['foreign_property'])):
        for actor in actors:
            await rent_db.execute(INSERTS['property_creation_receipt'], {'org': org, 'actor': probe[actor], 'request': uuid.uuid4(),
                                                                         'property': property_id})
            await rent_db.execute(INSERTS['master_import_batch'], {'org': org, 'actor': probe[actor], 'request': uuid.uuid4()})
    await rent_db.commit()

    def actors(*names):
        return {table: sorted(str(probe[name]) for name in names) for table in INSERTS}
    everyone = actors('admin', 'clerk', 'second_admin', 'placeholder')
    assert await read_actors(probe, user='admin', export=probe['org']) == everyone
    assert await read_actors(probe, user='second_admin', export=probe['org']) == everyone
    for setting in (None, '', probe['foreign_org'], 'not-a-uuid', str(probe['org']).upper(), f"{probe['org']} "):
        assert await read_actors(probe, user='admin', export=setting) == actors('admin'), setting
    # A clerk and a reader of the organization: what they read without the setting.
    assert await read_actors(probe, user='clerk', export=probe['org']) == actors('clerk')
    assert await read_actors(probe, user='reader', export=probe['org']) == actors()
    # Another organization's administrator, in their own session or naming this organization, reads none of it.
    for session_org in (probe['foreign_org'], probe['org']):
        for setting in (probe['org'], probe['foreign_org']):
            assert await read_actors(probe, user='foreign_admin', session_org=session_org, export=setting) == actors()
    # This organization's administrator reads nothing of another organization, whatever the setting names.
    for setting in (probe['org'], probe['foreign_org']):
        assert await read_actors(probe, user='admin', export=setting, read_org=probe['foreign_org']) == actors()
    # A deactivated administrator reads nothing, not even their own.
    await rent_db.execute(text('UPDATE "user" SET is_active=false WHERE id=:id'), {'id': probe['second_admin']})
    await rent_db.commit()
    assert await read_actors(probe, user='second_admin', export=probe['org']) == actors()
    assert await read_actors(probe, user='admin', export=probe['org']) == everyone
    # The export itself is administrator-only.
    for role in ('clerk', 'reader'):
        async with api_client(probe, role) as api:
            assert (await api.post('/api/organizations/export')).status_code == 403


async def test_a_batch_is_exported_with_the_records_the_archive_holds(rent_world, rent_db, export_store):
    """A CSV import batch names records the exporting administrator may not export (strict source security). The archive
    carries the batch with the rows and counts of the records it holds, so these keep their deletion refusal, and shows
    nothing of the others; a batch whose records are all outside the export is left out."""
    from tests.test_person_source_access import audience
    from tests.test_property_source_access import grant
    from tests.test_property_source_enforcement import synthetic_enforcement
    w = rent_world
    seed = {'org_a_id': w['org'], 'user_a_admin_id': w['admin']}
    statement = text('INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)'
                     " VALUES (:org,:actor,:request,repeat('b',64),CAST(:result AS jsonb))")
    mixed = {'rows': [
        {'line': 2, 'kind': 'property', 'key': 'private-property-key', 'id': str(w['hidden_property'])},
        {'line': 3, 'kind': 'property', 'key': 'exported-property-key', 'id': str(w['property'])},
        {'line': 4, 'kind': 'person', 'key': 'private-person-key', 'id': str(w['person'])}],
        'counts': {'properties': 2, 'units': 0, 'persons': 1}}
    hidden = {'rows': [{'line': 2, 'kind': 'person', 'key': 'private-only-key', 'id': str(w['person'])}],
              'counts': {'properties': 0, 'units': 0, 'persons': 1}}
    for result in (mixed, hidden):
        # The clerk ran both imports: the administrator reads them through the export only.
        await rent_db.execute(statement, {'org': w['org'], 'actor': w['clerk'], 'request': uuid.uuid4(), 'result': json.dumps(result)})
    await rent_db.commit()
    async with api_client(w) as api, synthetic_enforcement(seed):
        await grant(api, seed, w['property'])
        await audience(api, str(w['person']), w['admin'], ('read',))
        response = await api.post('/api/organizations/export')
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        assert [row['id'] for row in map(json.loads, files['entities/property.jsonl'].splitlines())] == [str(w['property'])]
        assert files['entities/person.jsonl'] == b''
        batch, = [json.loads(line) for line in files['entities/master_import_batch.jsonl'].splitlines()]
        # The row of the exported property, without its CSV line: the gap to the next line would count the rows left out.
        assert (batch['actor_user_id'], batch['result']) == (str(w['clerk']), {
            'rows': [{'kind': 'property', 'key': 'exported-property-key', 'id': str(w['property'])}],
            'counts': {'properties': 1, 'units': 0, 'persons': 0}})
        everything = b''.join(files.values())
        assert not any(key in everything for key in (b'private-property-key', b'private-person-key', b'private-only-key'))
        assert str(w['hidden_property']).encode() not in everything
        # The download compares the archive with the same reading.
        downloaded = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert (downloaded.status_code, downloaded.content == response.content) == (200, True)


# ---- the migration ---------------------------------------------------------------------------------

def test_0234_adds_one_alternative_to_each_insert_and_read_policy_and_its_downgrade_restores_the_policies():
    migration = importlib.import_module('migrations.versions.0234_import_restores_creation_receipts')
    policies = text("""SELECT c.relname||'.'||polname,polcmd::text,pg_get_expr(polwithcheck,polrelid),pg_get_expr(polqual,polrelid),
        polroles::regrole[]::text FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
        WHERE c.relname IN ('property_creation_receipt','master_import_batch') ORDER BY 1""")
    functions = text("""SELECT p.oid::regprocedure::text,pg_get_functiondef(p.oid),p.proacl::text,p.proconfig,p.proowner,p.prosecdef
        FROM pg_proc p WHERE p.pronamespace='public'::regnamespace ORDER BY 1""")
    guard, export_guard = 'import_restores_receipt(text,uuid,uuid,uuid)', 'organization_export_reads(uuid)'
    actor = "(actor_user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
    export_reads = ' OR organization_export_reads(organization_id)'
    # policy: (command, the expression that changes (1 WITH CHECK, 2 USING), the one alternative it gains)
    changed = {
        'property_creation_receipt.property_creation_insert': ('a', 1,
            " OR import_restores_receipt('property_creation_receipt'::text, organization_id, actor_user_id, request_key)"),
        'master_import_batch.master_import_insert': ('a', 1,
            " OR import_restores_receipt('master_import_batch'::text, organization_id, actor_user_id, request_key)"),
        'property_creation_receipt.property_creation_read': ('r', 2, export_reads),
        'master_import_batch.master_import_read': ('r', 2, export_reads),
    }
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            savepoint = db.begin_nested()
            try:
                head = {row[0]: tuple(row[1:]) for row in db.execute(functions)}
                head_policies = {row[0]: tuple(row[1:]) for row in db.execute(policies)}
                migration.downgrade()
                older = {row[0]: tuple(row[1:]) for row in db.execute(functions)}
                older_policies = {row[0]: tuple(row[1:]) for row in db.execute(policies)}
                # Only the two functions go with it; every policy of both tables changes by exactly one alternative.
                assert set(head) - set(older) == {guard, export_guard} and not set(older) - set(head)
                assert all(head[name] == older[name] for name in older)
                assert sorted(head_policies) == sorted(older_policies) == sorted(changed)
                for name, (command, column, alternative) in changed.items():
                    assert head_policies[name][0] == older_policies[name][0] == command
                    for other in {1, 2, 3} - {column}:
                        assert head_policies[name][other] == older_policies[name][other], (name, other)
                    # The policy of 0061 or 0134: the signed-in user is the actor, and no other way in.
                    assert ' OR ' not in older_policies[name][column] and actor in older_policies[name][column]
                    # Head: the same conditions with one more way for the actor; nothing else is let in.
                    assert head_policies[name][column].count(' OR ') == 1 and alternative in head_policies[name][column]
                    assert head_policies[name][column].replace(alternative, '').replace(f'({actor})', actor) == older_policies[name][column]
                # The import's guard: definer rights with a fixed search path. The export's: the caller's rights with a
                # fixed search path. Both executable by the runtime role only.
                for function, definer in ((guard, True), (export_guard, False)):
                    definition, acl, config, owner, security_definer = head[function]
                    assert security_definer is definer and config == ['search_path=pg_catalog, pg_temp']
                    assert sorted(acl.strip('{}').split(',')) == ['app_migrator=X/app_migrator', 'app_rw=X/app_migrator']
                migration.upgrade()
                assert {row[0]: tuple(row[1:]) for row in db.execute(functions)} == head
                assert {row[0]: tuple(row[1:]) for row in db.execute(policies)} == head_policies
            finally:
                savepoint.rollback()
    finally:
        engine.dispose()


# ---- the export's setting has one writer ------------------------------------------------------------

@pytest.mark.no_db
def test_only_the_organization_export_sets_its_read_setting():
    """The read policies trust the setting, so no other code may set it: the UI and every other route read a receipt
    of its own actor only."""
    app_root = Path(__file__).resolve().parents[1] / 'app'
    writers = sorted(str(path.relative_to(app_root)) for path in app_root.rglob('*.py')
                     if "'app.organization_export'" in path.read_text())
    assert writers == ['services/organization_export_service.py']
