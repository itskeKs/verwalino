"""Portable archive validation and transactional, tenant-scoped restoration."""
import hashlib
import importlib
import io
import json
import re
import tarfile
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text

from app.core.config import settings
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client
from tests.test_organization_export import export_store as export_store, unpack
from tests.weg_record_clock import clock as clock  # noqa: F401


def repack(files):
    manifest = json.loads(files['manifest.json'])
    manifest['sha256'] = {name: hashlib.sha256(data).hexdigest()
                          for name, data in files.items() if name != 'manifest.json'}
    files = {**files, 'manifest.json': json.dumps(manifest).encode()}
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return output.getvalue()


def archive_with_user_email(files, user_id, email):
    """The archive with one user's sign-in address replaced."""
    rows = []
    for line in files['entities/user.jsonl'].splitlines():
        row = json.loads(line)
        if row['id'] == str(user_id):
            row['email'] = email
        rows.append(json.dumps(row).encode() + b'\n')
    return {**files, 'entities/user.jsonl': b''.join(rows)}


def another_uuid_spelling(identity):
    uppercase = identity.upper()
    return uppercase if uppercase != identity else uuid.UUID(identity).hex


@pytest.fixture
async def import_target(rent_db, rent_world, confirmed_second_factor):
    target = {'org': uuid.uuid4(), 'admin': uuid.uuid4(), 'email': f"target-{uuid.uuid4().hex}@rent-change.invalid"}
    # The target administrator has their own sign-in address: one address
    # belongs to one organization (issue #134), so every archived address is
    # still owned by the live source organization and the imported
    # placeholders receive deterministic synthetic addresses.
    await rent_db.execute(text("INSERT INTO organization(id,name) VALUES (:org,'Empty target')"), target)
    await rent_db.execute(text('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name)
        VALUES (:admin,:org,:email,'keep-this-account','Target admin')'''), target)
    await rent_db.execute(text("INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:admin,'OWNER_ADMIN')"), target)
    await rent_db.commit()
    if settings.deployment_mode == "hosted":
        # Hosted mode refuses an account without a confirmed second factor (issue #208).
        confirmed_second_factor(target['org'], target['admin'])
    return target


async def exported(w):
    async with api_client(w) as api:
        answer = await api.post('/api/organizations/export')
        assert answer.status_code == 200, answer.text
        return answer.content


async def source_organization_deleted(rent_db, source_org, source_admin, target):
    """The supported restore: the archive was taken, then the source organization was deleted.

    Deletion rewrites every account address of the deleted organization to
    `<id>@deleted.invalid` (organization_deletion_service.py), which frees the
    archived administrator's address. The importing administrator's account
    carries it, so the address match maps the archived administrator to the
    session user, whose actor columns the insert policies accept.
    """
    email = await rent_db.scalar(text('SELECT email FROM "user" WHERE id=:id'), {'id': source_admin})
    await rent_db.execute(text("""UPDATE "user" SET email=id::text||'@deleted.invalid'
        WHERE organization_id=:org"""), {'org': source_org})
    await rent_db.execute(text('UPDATE "user" SET email=:email WHERE id=:admin'),
                          {'email': email, 'admin': target['admin']})
    await rent_db.commit()


@pytest.mark.parametrize('scoped', [False, True])
@pytest.mark.parametrize('corrected_source', [False, True])
async def test_cost_bank_links_and_corrected_coverage_survive_archive_round_trip(rent_world, import_target, rent_db, export_store, scoped, corrected_source):
    from tests.test_bank_transaction_assign import cost_assignment_graph, cost_open
    async with api_client(rent_world) as api:
        scope_id = None
        if scoped:
            response = await api.post('/api/accounting-scopes', headers={'Idempotency-Key': str(uuid.uuid4())}, json={
                'property_id': str(rent_world['property']), 'scope_type': 'MIET', 'label': 'Electricity',
                'valid_from': '2026-01-01', 'valid_to': '2026-12-31', 'whole_property': True,
            })
            assert response.status_code == 201, response.text
            scope_id = response.json()['id']
            response = await api.post(f'/api/accounting-scopes/{scope_id}/grants',
                headers={'Idempotency-Key': str(uuid.uuid4())}, json={'user_id': str(rent_world['admin']),
                    'capabilities': ['read', 'prepare', 'confirm', 'approve', 'export'], 'reason': 'Archive regression'})
            assert response.status_code == 201, response.text
        cost, bank, tids = await cost_assignment_graph(api, rent_world['property'], scope_id=scope_id)
        assert await cost_open(api, cost) == 60
        successor = cost
        if corrected_source:
            corrected = await api.post(f'/api/cost-entries/{cost}/correction', json={'gross_amount': '120.00'})
            assert corrected.status_code == 201, corrected.text
            successor = corrected.json()['id']
            assert (await api.post(f'/api/cost-entries/{successor}/confirm')).status_code == 200
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('costs.tar.gz', archive.content)})
        assert response.status_code == 200, response.text
        ids = response.json()['id_map']
        mapped_cost = ids['cost_entry'][cost]
        mapped_successor = ids['cost_entry'][successor]
        assert await cost_open(api, mapped_successor) == 60
        page = await api.get('/api/bank-transactions', params={'bank_account_id': ids['bank_account'][bank], 'status': 'ALL'})
        assert page.status_code == 200, page.text
        rows = {row['id']: row for row in page.json()['items']}
        assert rows[ids['bank_transaction'][tids[0]]]['cost_entry_id'] == mapped_cost
        for tid, target in zip(tids, (mapped_cost, mapped_successor), strict=True):
            response = await api.post(f"/api/bank-transactions/{ids['bank_transaction'][tid]}/assign", json={'cost_entry_id': target})
            assert response.status_code == 200, response.text
        assert await cost_open(api, mapped_successor) == 0


async def classify_scope(api, world, property_id, scope_type):
    response = await api.post('/api/accounting-scopes', headers={'Idempotency-Key': str(uuid.uuid4())}, json={
        'property_id': str(property_id), 'scope_type': scope_type, 'label': 'Archived evidence',
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31', 'whole_property': True,
    })
    assert response.status_code == 201, response.text
    scope_id = response.json()['id']
    response = await api.post(f'/api/accounting-scopes/{scope_id}/grants',
        headers={'Idempotency-Key': str(uuid.uuid4())}, json={'user_id': str(world['admin']),
            'capabilities': ['read', 'prepare', 'confirm', 'approve', 'export'], 'reason': 'Archive regression'})
    assert response.status_code == 201, response.text
    return scope_id


@pytest.mark.parametrize('bound', ['bank_account', 'cost_entry'])
async def test_partially_classified_bank_cost_archive_restores_the_existing_link(
    rent_world, import_target, rent_db, export_store, bound,
):
    from tests.test_bank_transaction_assign import cost_assignment_graph, cost_open

    async with api_client(rent_world) as api:
        property_id = rent_world['property']
        cost, bank, (assigned, unassigned) = await cost_assignment_graph(api, property_id)
        scope = await classify_scope(api, rent_world, property_id, 'MIET')
        classified = bank if bound == 'bank_account' else cost
        response = await api.post(f'/api/accounting-scopes/{scope}/bindings', json={
            'resource_type': bound, 'resource_id': classified, 'reason': 'Classify archived evidence'})
        assert response.status_code == 201, response.text
    archive = await exported(rent_world)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('partial.tar.gz', archive)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        bank_id, cost_id = ids['bank_account'][bank], ids['cost_entry'][cost]
        rows = (await api.get('/api/bank-transactions', params={'bank_account_id': bank_id, 'status': 'ALL'})).json()['items']
        assert {row['id']: row['cost_entry_id'] for row in rows} == {
            ids['bank_transaction'][assigned]: cost_id, ids['bank_transaction'][unassigned]: None}
        new_match = await api.post(f"/api/bank-transactions/{ids['bank_transaction'][unassigned]}/assign",
                                   json={'cost_entry_id': cost_id})
        assert new_match.status_code in (404, 422), new_match.text
        missing, resource = ('cost_entry', cost_id) if bound == 'bank_account' else ('bank_account', bank_id)
        response = await api.post(f"/api/accounting-scopes/{ids['accounting_scope'][scope]}/bindings", json={
            'resource_type': missing, 'resource_id': resource, 'reason': 'Complete archived classification'})
        assert response.status_code == 201, response.text
        assert await cost_open(api, cost_id) == 60


async def test_released_scoped_reserve_draft_and_later_cost_link_survive_archive(
    rent_world, import_target, rent_db, export_store,
):
    from tests.test_bank_transaction_assign import cost_assignment_graph, cost_open

    async with api_client(rent_world) as api:
        response = await api.post('/api/properties', json={'name': 'Reserve evidence', 'management_type': 'WEG'})
        assert response.status_code == 201, response.text
        property_id = response.json()['id']
        scope = await classify_scope(api, rent_world, property_id, 'WEG')
        cost, bank, (_, debit) = await cost_assignment_graph(api, property_id, scope_id=scope)
        response = await api.post(f'/api/bank-transactions/{debit}/assign', json={'lines': [{
            'payment_type': 'RUECKLAGENENTNAHME', 'amount': '60.00', 'period_year': 2026, 'period_month': 2}]})
        assert response.status_code == 200, response.text
        draft, = response.json()['payments']
        payment_id = draft['id']
        assert draft['status'] == 'draft'
        response = await api.delete(f'/api/payments/{payment_id}')
        assert response.status_code == 204, response.text
        retained = (await api.get(f'/api/payments/{payment_id}')).json()
        assert (retained['status'], retained['bank_transaction_id']) == ('cancelled', debit)
        response = await api.post(f'/api/bank-transactions/{debit}/assign', json={'cost_entry_id': cost})
        assert response.status_code == 200, response.text
        assert response.json()['payments'] == []
        assert await cost_open(api, cost) == 0
    archive = await exported(rent_world)
    binding_sql = text('SELECT to_jsonb(b) FROM accounting_scope_binding b WHERE payment_id=CAST(:payment AS uuid)')
    payment_sql = text('SELECT cancelled_at FROM payment WHERE id=CAST(:payment AS uuid)')
    original_binding = await rent_db.scalar(binding_sql, {'payment': payment_id})
    original_cancellation = await rent_db.scalar(payment_sql, {'payment': payment_id})
    assert original_binding is not None and original_cancellation is not None
    await rent_db.rollback()
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('cancelled-draft.tar.gz', archive)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        debit_id, cost_id = ids['bank_transaction'][debit], ids['cost_entry'][cost]
        retained = await api.get(f"/api/payments/{ids['payment'][payment_id]}")
        assert retained.status_code == 200, retained.text
        assert (retained.json()['status'], retained.json()['bank_transaction_id']) == ('cancelled', debit_id)
        assert await cost_open(api, cost_id) == 0
        restored_payment = {'payment': ids['payment'][payment_id]}
        assert await rent_db.scalar(payment_sql, restored_payment) == original_cancellation
        restored_binding = await rent_db.scalar(binding_sql, restored_payment)
        assert restored_binding == {**original_binding, 'organization_id': str(import_target['org']),
            'id': ids['accounting_scope_binding'][original_binding['id']],
            'property_id': ids['property'][original_binding['property_id']],
            'scope_id': ids['accounting_scope'][original_binding['scope_id']],
            'payment_id': restored_payment['payment'], 'payment_bank_account_id': ids['bank_account'][bank],
            'reviewed_by': ids['user'][original_binding['reviewed_by']]}
        await rent_db.rollback()
        page = await api.get('/api/bank-transactions', params={'bank_account_id': ids['bank_account'][bank], 'status': 'ALL'})
        line = next(row for row in page.json()['items'] if row['id'] == debit_id)
        assert line['cost_entry_id'] == cost_id


@pytest.mark.parametrize('corrected_source', [False, True])
async def test_commercial_rules_and_finalized_statements_survive_an_archive_round_trip(rent_world, import_target, rent_db, export_store, corrected_source):
    from tests.commercial_preallocation_support import commercial_property, commercial_rule, REASON
    from app.engine.canonical import canonical_sha256
    async with api_client(rent_world) as api:
        data = await commercial_property(api)
        run_id = data['rows'][0]['run']['id']
        result = await api.post(f'/api/settlements/{run_id}/finalize', json={'commercial_preallocations': [commercial_rule(data)]})
        assert result.status_code == 200, result.text
        if corrected_source:
            result = await api.post(f"/api/cost-entries/{data['cost']['id']}/correction", json={'gross_amount': '1200.00'})
            assert result.status_code == 201, result.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('commercial.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        restored_run = ids['settlement_run'][run_id]
        result = await api.get(f'/api/settlements/{restored_run}')
        assert result.status_code == 200 and result.json()['total_cost'] == '600.00', result.text
        pdf = await api.get(f'/api/settlements/{restored_run}/pdf')
        assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-'), pdf.text
    rule = (await rent_db.execute(text('SELECT commercial_reason FROM commercial_preallocation WHERE organization_id=:org'), import_target)).scalar_one()
    assert rule == REASON
    payload, digest = (await rent_db.execute(text('SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=:id'),
        {'id': uuid.UUID(restored_run)})).one()
    assert canonical_sha256(payload) == digest
    await rent_db.rollback()


async def test_tenant_statement_supersession_time_survives_archive_round_trip(rent_world, import_target, rent_db, export_store):
    from tests.settlement_period_support import booked, period_property
    from tests.test_settlement_period import _finalize_derived

    async with api_client(rent_world) as api:
        data = await period_property(api, month=1)
        await booked(api, data, 2025, 10)
        original = await _finalize_derived(api, data, '2025-10-01', '2025-10-31', '100.00')
        correction = await api.post(f"/api/settlements/{original['id']}/correction")
        assert correction.status_code == 201, correction.text

    event = text("""SELECT payload_diff FROM audit_event WHERE organization_id=:org AND entity_id=CAST(:run AS uuid)
        AND action='settlement.superseded'""")
    source = await rent_db.scalar(event, {**rent_world, 'run': original['id']})
    assert source['superseded_after_lock_at']
    async with api_client(rent_world) as api:
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('correction.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
    ids = restored.json()['id_map']['settlement_run']
    imported = await rent_db.scalar(event, {**import_target, 'run': ids[original['id']]})
    assert imported == {'superseded_after_lock_at': source['superseded_after_lock_at'],
                        'superseded_by_id': ids[correction.json()['id']]}


@pytest.mark.engine_m4_19
async def test_import_restores_the_frozen_recipients_of_a_statement_linked_to_its_resolution(
    rent_world, import_target, rent_db, export_store,
):
    # Issue #901: the owners on the day of the resolution are frozen beside the link. A recipient names the link of its
    # statement by (organization_id, settlement_run_id), a key without an `id`, and must still be written after it.
    from tests.test_weg_statement_recipients import hand_over, recipients_of, resolve_on, sold_unit
    from tests.test_weg_statement_resolution import _link
    async with api_client(rent_world) as api:
        w = await sold_unit(api, rent_world)
        await hand_over(api, w)
        await resolve_on(api, w, '2027-04-20')
        linked = await _link(api, w['run'], w['accepted'])
        assert linked.status_code == 200, linked.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    frozen = await recipients_of(rent_db, w['run'])
    assert frozen == [(w['unit'], w['clara'], 'Clara Roth', Decimal('1500.00'))]
    await rent_db.rollback()
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('weg.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
    rows = await rent_db.execute(text('''SELECT unit_id, owner_profile_id, owner_name, amount FROM settlement_run_recipient
        WHERE organization_id=:org ORDER BY owner_name'''), import_target)
    # The same unit, owner, name and amount, with the identities of the target organization.
    assert [(str(unit), str(owner), name, amount) for unit, owner, name, amount in rows] == [
        (ids['unit'][unit], ids['owner_profile'][owner], name, amount) for unit, owner, name, amount in frozen]
    await rent_db.rollback()


async def test_the_reminder_fees_of_a_property_travel_with_the_organization(rent_world, import_target, rent_db, export_store):
    # Issue #1054: one row per property and level, bound to its property by a composite key; the import maps the
    # property and keeps the amount, the level and the date of the resolution.
    async with rent_db.begin():
        await rent_db.execute(text("INSERT INTO weg_dunning_fee(organization_id,property_id,level,amount,resolved_on) "
                                   "VALUES (:org,:property,1,0.00,'2026-03-10'),(:org,:property,2,5.00,'2026-03-12')"), rent_world)
    async with api_client(rent_world) as api:
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('fees.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
    rows = await rent_db.execute(text('''SELECT property_id, level, amount, resolved_on FROM weg_dunning_fee
        WHERE organization_id=:org ORDER BY level'''), import_target)
    assert [(str(prop), level, amount, str(day)) for prop, level, amount, day in rows] == [
        (ids['property'][str(rent_world['property'])], 1, Decimal('0.00'), '2026-03-10'),
        (ids['property'][str(rent_world['property'])], 2, Decimal('5.00'), '2026-03-12')]
    await rent_db.rollback()


async def test_import_remaps_collisions_and_preserves_source_identity(rent_world, import_target, rent_db, export_store):
    archive = await exported(rent_world)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        result = answer.json()
        assert result['row_counts']['property'] == 2
        mapped = result['id_map']['property'][str(rent_world['property'])]
        assert mapped != str(rent_world['property'])
        again = await api.post('/api/organizations/export')
        assert again.status_code == 200, again.text
        files = unpack(again.content)
        rows = [json.loads(line) for line in files['entities/property.jsonl'].splitlines()]
        assert {row['source_id'] for row in rows} == {str(rent_world['property']), str(rent_world['hidden_property'])}
    assert await rent_db.scalar(text('SELECT password_hash FROM "user" WHERE id=:admin'), import_target) == 'keep-this-account'
    # The archived administrator is an inactive placeholder too: its sign-in
    # address still belongs to the live source organization (issue #134).
    people = (await rent_db.execute(text('SELECT is_active,password_hash FROM "user" WHERE organization_id=:org AND id<>:admin'), import_target)).all()
    assert len(people) == 3 and all(not active and password == '!' for active, password in people)
    await rent_db.rollback()


async def test_import_lists_missing_dependencies_and_writes_nothing(rent_world, import_target, rent_db, export_store, caplog):
    files = unpack(await exported(rent_world))
    files['entities/person.jsonl'] = b''
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['person'] = 0
    files['manifest.json'] = json.dumps(manifest).encode()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
    assert answer.status_code == 422, answer.text
    missing = answer.json()['detail']['missing_dependencies']
    assert any(item['entity'] == 'person' and str(rent_world['person']) in item['source_ids'] for item in missing)
    assert 'Fehlende Abhängigkeiten' in answer.json()['detail']['message']
    assert 'missing_dependencies' in caplog.text
    assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_import_refuses_nonempty_target_and_bad_hash(rent_world, import_target, rent_db, export_store):
    archive = await exported(rent_world)
    async with api_client(rent_world) as source:
        assert (await source.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})).status_code == 409
    files = unpack(archive)
    files['entities/person.jsonl'] += b'\n'
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as tar:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', output.getvalue())})
        assert answer.status_code == 422, answer.text


@pytest.mark.parametrize('preexisting', [False, True])
async def test_import_restores_originals_and_cleans_files_after_late_failure(rent_world, import_target, rent_db, export_store, monkeypatch, preexisting):
    from app.services import organization_import_service as service
    async with api_client(rent_world) as api:
        response = await api.post('/api/attachments', data={'property_id': str(rent_world['property'])},
                                  files={'file': ('original.pdf', b'%PDF-1.4\nportable original\n%%EOF', 'application/pdf')})
        assert response.status_code == 201, response.text
    archive = await exported(rent_world)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    from app.core.storage import make_storage_key
    content = b'%PDF-1.4\nportable original\n%%EOF'
    key = make_storage_key(str(import_target['org']), hashlib.sha256(content).hexdigest())
    if preexisting:
        export_store.put(key, content, content_type='application/pdf')
    import fcntl
    import os
    import psycopg2
    from contextlib import closing
    from app.core.quotas import get_quota_plan
    from app.core.storage import open_storage_lock
    from tests.conftest import MIGRATOR_SYNC_URL
    locks_during_cleanup = []
    discard = export_store.discard_uncommitted
    def admission_is_free():
        with closing(psycopg2.connect(MIGRATOR_SYNC_URL)) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,0))',
                           (f"scope-acl:{import_target['org']}",))
            return cursor.fetchone()[0]
    def storage_lock_is_free():
        handle = open_storage_lock(export_store, import_target['org'])
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        finally:
            os.close(handle)
    def discard_with_lock_held(key):
        # Without a quota plan the connection-rollback hook runs while the exclusive import admission is
        # still held. With the FREE plan no hook is registered: PostgreSQL releases its locks before the
        # session's rollback callbacks, so the organization's storage lock, which put_document keeps
        # until they ran, is what keeps a concurrent upload of the same bytes out until the files are gone.
        locks_during_cleanup.append(admission_is_free() if get_quota_plan().name == 'unlimited' else storage_lock_is_free())
        discard(key)
    monkeypatch.setattr(export_store, 'discard_uncommitted', discard_with_lock_held)
    # The archive is extracted into a run directory of the organization on the documents volume (#1333); after a
    # failure and after the success that follows it, nothing of it remains.
    imports = export_store._root / '.organization-imports' / str(import_target['org'])
    original = service.put_document_from_path
    extracted = []
    async def write_then_fail(db, organization, source, *args, **kwargs):
        extracted.append(source.parent.parent)
        await original(db, organization, source, *args, **kwargs)
        raise RuntimeError('synthetic late failure')
    monkeypatch.setattr(service, 'put_document_from_path', write_then_fail)
    async with api_client(import_target) as api:
        with pytest.raises(RuntimeError, match='synthetic late failure'):
            await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
    assert extracted == [imports]
    assert export_store.exists(key) == preexisting
    assert locks_during_cleanup == ([] if preexisting else [False])
    assert not imports.exists()
    monkeypatch.setattr(service, 'put_document_from_path', original)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert response.status_code == 200, response.text
    assert len(list((export_store._root / str(import_target['org'])).rglob('*.bin'))) == 1
    assert not imports.exists()


async def test_import_supports_v1_and_refuses_newer_schema(rent_world, import_target, export_store):
    files = unpack(await exported(rent_world))
    manifest = json.loads(files['manifest.json'])
    manifest['schema_head'] = '9999'
    files['manifest.json'] = json.dumps(manifest).encode()
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert response.status_code == 422
        manifest['schema_head'] = '0146'
        manifest['version'] = 1
        files['manifest.json'] = json.dumps(manifest).encode()
        for name in manifest['entity_order']:
            rows = [json.loads(line) for line in files[f'entities/{name}.jsonl'].splitlines()]
            files[f'entities/{name}.jsonl'] = b''.join(json.dumps({k: v for k, v in row.items() if k != 'source_id'}).encode()+b'\n' for row in rows)
        response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert response.status_code == 200, response.text


@pytest.mark.parametrize('schema_head,status', [
    ('0181', 200), ('0222', 200), ('0237', 200),  # the heads of v0.4.0, v0.5.1 and v0.6.0
    ('0252', 200), ('0253', 422),
])
async def test_the_retired_personal_design_is_dropped_only_from_older_archives(
    rent_world, import_target, rent_db, export_store, schema_head, status,
):
    """Releases up to v0.6.0 write `user.design_theme`, the column that revision 0253 dropped (#1577)."""
    files = unpack(await exported(rent_world))
    manifest = json.loads(files['manifest.json'])
    manifest['schema_head'] = schema_head
    files['manifest.json'] = json.dumps(manifest).encode()
    users = [json.loads(line) for line in files['entities/user.jsonl'].splitlines()]
    assert users and all('design_theme' not in row for row in users)
    files['entities/user.jsonl'] = b''.join(json.dumps({**row, 'design_theme': 'warm'}).encode() + b'\n' for row in users)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
    assert response.status_code == status, response.text
    accounts = await rent_db.scalar(text('SELECT count(*) FROM "user" WHERE organization_id=:org'), import_target)
    if status == 200:
        assert accounts > 1
    else:
        assert response.json()['detail']['message'] == 'Das Archiv enthält unzulässige Spalten.'
        assert response.json()['detail']['entity'] == 'user'
        assert accounts == 1
    await rent_db.rollback()


async def test_import_keeps_collision_free_entity_ids(rent_world, import_target, export_store):
    from app.services.organization_import_service import remap
    files = unpack(await exported(rent_world))
    manifest = json.loads(files['manifest.json'])
    fresh_id = str(uuid.uuid4())
    mapping = {str(rent_world['property']): fresh_id}
    for name in manifest['entity_order']:
        rows = [json.loads(line) for line in files[f'entities/{name}.jsonl'].splitlines()]
        files[f'entities/{name}.jsonl'] = b''.join(json.dumps(remap(row, mapping)).encode()+b'\n' for row in rows)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        assert answer.json()['id_map']['property'][fresh_id] == fresh_id


async def test_deferred_import_refusal_erases_new_files_before_releasing_admission(rent_world, import_target, rent_db, export_store):
    async with api_client(rent_world) as api:
        response = await api.post('/api/attachments', data={'property_id': str(rent_world['property'])},
                                  files={'file': ('original.pdf', b'%PDF-1.4\ndeferred original\n%%EOF', 'application/pdf')})
        assert response.status_code == 201, response.text
    archive = await exported(rent_world)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    await rent_db.execute(text(f'''CREATE FUNCTION reject_synthetic_import() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN IF NEW.organization_id='{import_target['org']}'::uuid THEN
        RAISE EXCEPTION 'Synthetic deferred import refusal' USING ERRCODE='23514';
      END IF; RETURN NEW; END $$'''))
    await rent_db.execute(text('''CREATE CONSTRAINT TRIGGER reject_synthetic_import AFTER INSERT ON attachment
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reject_synthetic_import()'''))
    await rent_db.commit()
    try:
        async with api_client(import_target) as api:
            answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail'] == {
            'message': 'Die abschließende Integritätsprüfung des Archivimports ist fehlgeschlagen.',
            'code': 'IMPORT_INTEGRITY_REFUSAL'}
        assert not list((export_store._root / str(import_target['org'])).rglob('*.bin'))
        assert not (export_store._root / '.organization-imports' / str(import_target['org'])).exists()
    finally:
        await rent_db.rollback()
        async with rent_db.begin():
            await rent_db.execute(text('DROP TRIGGER reject_synthetic_import ON attachment'))
            await rent_db.execute(text('DROP FUNCTION reject_synthetic_import()'))


@pytest.mark.parametrize('actor', ['reader', 'clerk'])
async def test_import_and_deletion_require_owner_administrator(rent_world, actor, export_store):
    async with api_client(rent_world, actor) as api:
        for path in ('/api/organizations/import', '/api/organizations/deletion', '/api/organizations/deletion/cancel'):
            assert (await api.post(path, files={'file': ('invalid.tar.gz', b'invalid')})).status_code == 403


async def test_import_refuses_false_original_size_without_rows_or_files(rent_world, import_target, rent_db, export_store):
    async with api_client(rent_world) as api:
        answer = await api.post('/api/attachments', data={'property_id': str(rent_world['property'])},
                                files={'file': ('original.pdf', b'%PDF-1.4\nActual original bytes\n%%EOF', 'application/pdf')})
        assert answer.status_code == 201, answer.text
    files = unpack(await exported(rent_world))
    rows = [json.loads(line) for line in files['entities/attachment.jsonl'].splitlines()]
    rows[0]['content_byte_size'] = 0
    files['entities/attachment.jsonl'] = b''.join(json.dumps(row).encode()+b'\n' for row in rows)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
    assert not list((export_store._root / str(import_target['org'])).rglob('*.bin'))
    assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_import_refuses_a_forged_negative_quota_recount(rent_world, import_target, rent_db, export_store):
    files = unpack(await exported(rent_world))
    events = [json.loads(line) for line in files['entities/audit_event.jsonl'].splitlines()]
    events.append({'id': str(uuid.uuid4()), 'organization_id': str(rent_world['org']),
                   'entity_type': 'organization', 'entity_id': str(rent_world['org']),
                   'actor_user_id': str(rent_world['admin']), 'action': 'quota_recount',
                   'payload_diff': {'storage_uri': 'made-up-uri', 'bytes': -2147483648}})
    files['entities/audit_event.jsonl'] = b''.join(json.dumps(row).encode()+b'\n' for row in events)
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['audit_event'] = len(events)
    files['manifest.json'] = json.dumps(manifest).encode()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail']['entity'] == 'audit_event'
    assert await rent_db.scalar(text('SELECT count(*) FROM audit_event WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_invalid_organization_metadata_is_a_refusal_and_preserves_target(rent_world, import_target, rent_db, export_store):
    files = unpack(await exported(rent_world))
    row = json.loads(files['entities/organization.jsonl'].splitlines()[0])
    row['name'] = None
    files['entities/organization.jsonl'] = json.dumps(row).encode()+b'\n'
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail']['entity'] == 'organization'
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    await rent_db.rollback()


COLLEAGUE_CODE = 'IMPORT_USER_ADDRESS_HELD'


async def add_colleague(db, target, email, *, active=True):
    """A clerk of the destination with their own password (the clerk Karl Weiß of the user check)."""
    colleague = uuid.uuid4()
    await db.execute(text('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name,is_active)
      VALUES (:id,:org,:email,'previous-password','Karl Weiß',:active)'''),
        {**target, 'id': colleague, 'email': email, 'active': active})
    await db.execute(text("INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:id,'CLERK')"), {**target, 'id': colleague})
    await db.commit()
    return colleague


async def accounts_of(db, organization):
    return (await db.execute(text('SELECT id,email,display_name,is_active,password_hash FROM "user" '
                                  'WHERE organization_id=:org ORDER BY id'), {'org': organization})).all()


@pytest.mark.parametrize('written,active', [('exact', True), ('with other case and blanks', True), ('exact', False)])
async def test_import_refuses_an_archive_that_names_a_colleagues_address(
    rent_world, import_target, rent_db, export_store, written, active,
):
    # An account of the destination that is not the importing administrator holds the archived clerk's address. The import
    # used to map the archived clerk onto that account and deactivate it without a usable password (issue #819): a living
    # colleague was locked out without a word. Now the whole import is refused, names the address and changes nothing.
    email = f"karl-{uuid.uuid4().hex}@rent-change.invalid"
    colleague = await add_colleague(rent_db, import_target, email, active=active)
    before = await accounts_of(rent_db, import_target['org'])
    named = email if written == 'exact' else f'  {email.upper()} '
    files = archive_with_user_email(unpack(await exported(rent_world)), rent_world['clerk'], named)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    # Stable code, the archived account by its archived identity, and a German sentence that names the address as written.
    assert (detail['code'], detail['entity'], detail['source_ids'], detail['count']) == (
        COLLEAGUE_CODE, 'user', [str(rent_world['clerk'])], 1)
    assert named.strip() in detail['message'] and 'Konto' in detail['message'] and 'nichts geändert' in detail['message']
    # The colleague keeps their password, their status and their name, and the destination holds nothing of the archive.
    assert await accounts_of(rent_db, import_target['org']) == before
    assert any(row[0] == colleague and row[3] is active and row[4] == 'previous-password' for row in before)
    for table in ('property', 'person', 'lease_agreement', 'audit_event'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0, table
    assert await rent_db.scalar(text('SELECT count(*) FROM membership WHERE organization_id=:org'), import_target) == 2
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    assert not list((export_store._root / str(import_target['org'])).rglob('*.bin'))
    await rent_db.rollback()


async def test_import_names_one_address_and_counts_the_others_when_several_colleagues_are_named(
    rent_world, import_target, rent_db, export_store,
):
    # The sentence stays short however many accounts of the destination the archive names: the first address in
    # alphabetical order, the number of the others, and every archived account in `source_ids`.
    first, second = f"anna-{uuid.uuid4().hex}@rent-change.invalid", f"zora-{uuid.uuid4().hex}@rent-change.invalid"
    await add_colleague(rent_db, import_target, second)
    await add_colleague(rent_db, import_target, first)
    before = await accounts_of(rent_db, import_target['org'])
    files = archive_with_user_email(unpack(await exported(rent_world)), rent_world['clerk'], second)
    files = archive_with_user_email(files, rent_world['admin'], first)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    assert (detail['code'], detail['entity'], detail['count']) == (COLLEAGUE_CODE, 'user', 2)
    assert detail['source_ids'] == sorted([str(rent_world['admin']), str(rent_world['clerk'])])
    assert first in detail['message'] and second not in detail['message'] and 'und 1 weitere' in detail['message']
    assert await accounts_of(rent_db, import_target['org']) == before
    await rent_db.rollback()


async def test_import_refuses_a_scope_created_by_an_account_whose_address_the_source_still_holds(
    rent_world, import_target, rent_db, export_store,
):
    # One sign-in address belongs to one organization (issue #134). While the
    # source organization still holds its administrator's address, the archived
    # administrator cannot be the importing administrator, so the accounting
    # scope they created cannot be restored: the whole import is refused and
    # the destination stays as it was.
    async with api_client(rent_world) as api:
        scope = await classify_scope(api, rent_world, rent_world['property'], 'MIET')
    archive = await exported(rent_world)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail'] == {
        'message': 'Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL', 'entity': 'accounting_scope', 'source_ids': [scope], 'count': 1}
    for table in ('property', 'accounting_scope', 'scope_grant', 'audit_event'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0, table
    # Only the destination's own administrator account remains.
    assert await rent_db.scalar(text('SELECT count(*) FROM "user" WHERE organization_id=:org'), import_target) == 1
    assert await rent_db.scalar(text('SELECT count(*) FROM membership WHERE organization_id=:org'), import_target) == 1
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    assert not list((export_store._root / str(import_target['org'])).rglob('*.bin'))
    await rent_db.rollback()


@pytest.mark.parametrize('malformed', [False, True])
async def test_import_names_the_archived_organization_if_its_update_is_refused(
    rent_world, import_target, rent_db, export_store, malformed,
):
    files = unpack(await exported(rent_world))
    if malformed:
        source_id = str(rent_world['org']).encode()
        files = {path: data.replace(source_id, b'0x' + b'a' * 30) for path, data in files.items()}
    broken = archive_with_entity_rows(files, 'organization', lambda rows: [{**rows[0], 'name': None}])
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
    assert refused.status_code == 422, refused.text
    expected = {
        'message': 'Die Organisationsdaten aus dem Archiv konnten nicht übernommen werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL'}
    if not malformed:
        expected.update(entity='organization', source_ids=[str(rent_world['org'])], count=1)
    assert refused.json()['detail'] == expected
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    await rent_db.rollback()


async def test_import_omits_a_refused_property_key_shared_by_two_archived_rows(rent_world, import_target, export_store):
    files = unpack(await exported(rent_world))
    property_id = str(rent_world['property'])

    def broken_properties(rows):
        affected = next(row for row in rows if row['id'] == property_id)
        return [{**affected, 'name': None}, *[row for row in rows if row is not affected],
                {**affected, 'id': another_uuid_spelling(property_id)}]

    broken = archive_with_entity_rows(files, 'property', broken_properties)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {
        'message': 'Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL'}


async def test_imported_account_with_globally_taken_address_is_inactive_placeholder(rent_world, import_target, rent_db, export_store):
    # One sign-in address belongs to one organization (issue #134): the source
    # clerk's address is still owned by the live source organization, so the
    # imported placeholder keeps a deterministic synthetic address and cannot
    # sign in.
    email = await rent_db.scalar(text('SELECT email FROM "user" WHERE id=:clerk'), rent_world)
    source_accounts = await accounts_of(rent_db, rent_world['org'])
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', await exported(rent_world))})
        # An address another organization holds is no refusal and no different answer (issue #819): only an account of the
        # destination itself can make the import refuse, so the answer never tells whether another organization holds an address.
        assert answer.status_code == 200, answer.text
        placeholder_id = answer.json()['id_map']['user'][str(rent_world['clerk'])]
    row = (await rent_db.execute(text('SELECT email,is_active,password_hash FROM "user" WHERE id=:id'),
                                 {'id': uuid.UUID(placeholder_id)})).one()
    assert row == (f"{placeholder_id}-{import_target['org']}@imported.archive.invalid", False, '!')
    assert row[0] != email
    # The accounts of the other organization are not changed by an import into this one.
    assert await accounts_of(rent_db, rent_world['org']) == source_accounts
    await rent_db.rollback()


async def test_imported_account_keeps_an_address_nobody_holds(rent_world, import_target, rent_db, export_store):
    # Only a globally taken address becomes a synthetic placeholder (issue
    # #134): an address nobody holds is restored unchanged so the placeholder
    # stays identifiable with the archived account.
    fresh_email = f"free-{uuid.uuid4().hex}@example.invalid"
    files = archive_with_user_email(unpack(await exported(rent_world)), rent_world['clerk'], fresh_email)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        placeholder_id = answer.json()['id_map']['user'][str(rent_world['clerk'])]
    row = (await rent_db.execute(text('SELECT email,is_active,password_hash FROM "user" WHERE id=:id'),
                                 {'id': uuid.UUID(placeholder_id)})).one()
    assert row == (fresh_email, False, '!')
    await rent_db.rollback()


async def test_private_invoice_admission_is_listed_as_a_missing_dependency(rent_world, import_target, rent_db, export_store):
    from app.core.storage import make_storage_key
    files = unpack(await exported(rent_world))
    identity = str(uuid.uuid4())
    original = b'%PDF-1.4\nPortable invoice original\n%%EOF'
    digest = hashlib.sha256(original).hexdigest()
    row = {'id': identity, 'source_id': identity, 'organization_id': str(rent_world['org']),
           'uploaded_by': str(rent_world['admin']), 'cost_entry_id': None, 'version': 1,
           'chain_root_id': identity, 'status': 'active', 'storage_backend': 'LOCAL_FS',
           'storage_uri': make_storage_key(str(rent_world['org']), digest),
           'original_filename': 'invoice.pdf', 'mime_type': 'application/pdf',
           'content_byte_size': len(original), 'content_sha256': digest}
    files['entities/invoice_document.jsonl'] = json.dumps(row).encode()+b'\n'
    files[f'documents/{identity}'] = original
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['invoice_document'] = 1
    manifest['documents'].append({'entity': 'invoice_document', 'id': identity, 'member': f'documents/{identity}'})
    files['manifest.json'] = json.dumps(manifest).encode()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert {'entity': 'invoice_upload_admission', 'source_ids': [identity], 'count': 1} in answer.json()['detail']['missing_dependencies']
    assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_archive_cannot_supply_a_reviewed_bank_successor_without_native_provenance(rent_world, import_target, rent_db, export_store):
    from tests.test_bank_transaction_assign import cost_assignment_graph
    async with api_client(rent_world) as api:
        first, _, _ = await cost_assignment_graph(api, rent_world['property'])
        predecessor = first
        for _ in range(2):
            response = await api.post(f'/api/cost-entries/{predecessor}/correction', json={'gross_amount': '120.00'})
            assert response.status_code == 201, response.text
            predecessor = response.json()['id']
            response = await api.post(f'/api/cost-entries/{predecessor}/confirm')
            assert response.status_code == 200, response.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    costs = [json.loads(line) for line in files['entities/cost_entry.jsonl'].splitlines()]
    old = next(row for row in costs if row['id'] == first)
    assert old['superseded_by_id'] != predecessor and old['bank_coverage_successor_id'] is None
    old['bank_coverage_successor_id'] = predecessor
    files['entities/cost_entry.jsonl'] = b''.join(json.dumps(row).encode() + b'\n' for row in costs)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('tampered.tar.gz', repack(files))})
        assert response.status_code == 422 and response.json()['detail']['code'] == 'IMPORT_INTEGRITY_REFUSAL', response.text
    assert await rent_db.scalar(text('SELECT count(*) FROM cost_entry WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.parametrize('archive_case', ['legacy', 'wrong_property', 'orphan', 'current_missing', 'current_snapshot'])
async def test_register_archive_upgrade_preserves_both_dates_and_refuses_invalid_sources(
    rent_world, import_target, rent_db, export_store, archive_case,
):
    """A real pre-0167 row shape must work, not merely a relabelled current export."""
    async with api_client(rent_world) as api:
        prop = await api.post('/api/properties', json={'name': 'Gartenstraße 5', 'management_type': 'WEG'})
        assert prop.status_code == 201, prop.text
        prop_id = prop.json()['id']
        meeting = await api.post('/api/meetings', json={'property_id': prop_id, 'meeting_date': '2026-06-15',
            'meeting_type': 'ORDENTLICH', 'location': 'Historic meeting place'})
        assert meeting.status_code == 201, meeting.text
        assert (await api.post(f"/api/meetings/{meeting.json()['id']}/hold")).status_code == 200
        resolution = await api.post('/api/meetings/resolutions', json={'meeting_id': meeting.json()['id'],
            'wording': 'Historic registered wording', 'votes_yes': 5, 'votes_no': 0, 'votes_abstain': 0,
            'result': 'ANGENOMMEN'})
        assert resolution.status_code == 201, resolution.text
        entry = await api.post(f"/api/meetings/resolutions/{resolution.json()['id']}/register")
        assert entry.status_code == 201, entry.text
    files = unpack(await exported(rent_world))
    manifest = json.loads(files['manifest.json'])
    manifest['schema_head'] = '0167' if archive_case.startswith('current_') else '0166'
    files['manifest.json'] = json.dumps(manifest).encode()
    name = 'entities/resolution_register_entry.jsonl'
    rows = [json.loads(line) for line in files[name].splitlines()]
    historic = next(row for row in rows if row['id'] == entry.json()['id'])
    historic['entry_date'] = '2026-11-01'  # Synthetic archive evidence, never a backdated live entry.
    if archive_case == 'current_snapshot':
        historic['resolution_date'] = '2026-06-14'  # Existing snapshots are not re-derived on import.
    else:
        historic.pop('resolution_date')
    if archive_case == 'wrong_property':
        historic['property_id'] = str(rent_world['property'])
    if archive_case == 'orphan':
        historic['resolution_id'] = str(uuid.uuid4())
    files[name] = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    async with api_client(import_target) as api:
        response = await api.post('/api/organizations/import', files={'file': ('legacy.tar.gz', repack(files))})
    if archive_case in ('legacy', 'current_snapshot'):
        assert response.status_code == 200, response.text
        mapping = response.json()['id_map']
        stored = (await rent_db.execute(text('SELECT * FROM resolution_register_entry WHERE id=:id'),
            {'id': uuid.UUID(mapping['resolution_register_entry'][historic['id']])})).mappings().one()
        assert str(stored['resolution_date']) == ('2026-06-14' if archive_case == 'current_snapshot' else '2026-06-15')
        assert str(stored['entry_date']) == '2026-11-01'
        assert stored['location'] == historic['location']
        assert stored['wording'] == historic['wording']
        assert stored['sequence_number'] == historic['sequence_number']
        assert str(stored['property_id']) == mapping['property'][historic['property_id']]
        assert str(stored['resolution_id']) == mapping['resolution'][historic['resolution_id']]
    else:
        assert response.status_code == 422, response.text
        assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


from tests.test_special_levy import levy_db as levy_db, scope_seed as scope_seed, worker_tenant, client as levy_client  # noqa: E402,F401
from tests.test_m4_weg import legacy_levy  # noqa: E402


async def test_import_retains_historical_unlinked_levy_and_frozen_allocations(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    ids = {'org': scope_seed['org_a_id'], 'actor': scope_seed['user_a_admin_id'],
        'property': uuid.uuid4(), 'scope': uuid.uuid4()}
    # This historical source contains only the levy's actual dependencies,
    # without unrelated unclassified bank inputs or revoked grant history.
    await levy_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Historical WEG','WEG')"), ids)
    await levy_db.execute(text("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) VALUES (:scope,:org,:property,'WEG','Historical WEG','2025-01-01',true,'REVIEWED',:actor)"), ids)
    ids.update(unit=uuid.uuid4(), owner=uuid.uuid4(), person=uuid.uuid4(), history=uuid.uuid4())
    for statement in (
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:unit,:org,:property,'Archive unit','WOHNUNG',1000)",
        "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Anna','Archive')",
        "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
        "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from) VALUES (:history,:org,:unit,:owner,'2025-01-01')",
    ):
        await levy_db.execute(text(statement), ids)
    ids.update(units=[ids['unit']], owners=[ids['owner']], histories=[ids['history']], legacy_meas=[1000])
    await levy_db.commit()
    levy = await legacy_levy(levy_db, ids)
    await levy_db.execute(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES (:org,:scope,:actor,ARRAY['read','prepare','export'],:actor,'Archive historical levy')"), ids)
    await levy_db.commit()
    async with levy_client(ids, 'actor') as api:
        answer = await api.post('/api/organizations/export')
        assert answer.status_code == 200, answer.text
    files = unpack(answer.content)
    manifest = json.loads(files['manifest.json'])
    manifest['schema_head'] = '0167'
    files['manifest.json'] = json.dumps(manifest).encode()
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('historical.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
        prop = mapping['property'][str(ids['property'])]
        scope = mapping['accounting_scope'][str(ids['scope'])]
        response = await api.get('/api/special-levies', params={'property_id': prop, 'accounting_scope_id': scope})
        assert response.status_code == 200, response.text
        row = next(row for row in response.json() if row['id'] == mapping['special_levy'][str(levy)])
        assert row['resolution_id'] is None
        assert row['amount'] == '1200.00' and row['due_date'] == '2026-07-01'
        assert sorted(a['amount'] for a in row['allocations']) == ['1200.00']
        payload = {'property_id': prop, 'accounting_scope_id': scope, 'amount': '1200.00', 'due_date': '2026-07-01'}
        assert (await api.post('/api/special-levies', json=payload)).status_code == 422
    await rent_db.rollback()


async def test_import_restores_the_superseded_allocations_of_a_moved_levy_with_their_markers(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    ids = {'org': scope_seed['org_a_id'], 'actor': scope_seed['user_a_admin_id'],
        'property': uuid.uuid4(), 'scope': uuid.uuid4(), 'unit': uuid.uuid4(), 'owner': uuid.uuid4(),
        'person': uuid.uuid4(), 'history': uuid.uuid4(), 'buyer': uuid.uuid4(), 'buyer_person': uuid.uuid4()}
    await levy_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Moved WEG','WEG')"), ids)
    await levy_db.execute(text("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) VALUES (:scope,:org,:property,'WEG','Moved WEG','2025-01-01',true,'REVIEWED',:actor)"), ids)
    for statement in (
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:unit,:org,:property,'Archive unit','WOHNUNG',1000)",
        "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Berta','Archive')",
        "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
        "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from) VALUES (:history,:org,:unit,:owner,'2025-01-01')",
        "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:buyer_person,:org,'Clara','Archive')",
        "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:buyer,:org,:buyer_person)",
    ):
        await levy_db.execute(text(statement), ids)
    ids.update(units=[ids['unit']], owners=[ids['owner']], histories=[ids['history']], legacy_meas=[1000])
    await levy_db.commit()
    levy = await legacy_levy(levy_db, ids)
    await levy_db.execute(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES (:org,:scope,:actor,ARRAY['read','prepare','export'],:actor,'Archive a moved levy')"), ids)
    await levy_db.commit()
    async with levy_client(ids, 'actor') as api:
        # The sale is recorded after the levy: the allocation moves from Berta to Clara.
        assert (await api.patch(f"/api/ownership/{ids['history']}", json={'valid_to': '2026-06-30'})).status_code == 200
        sold = await api.post('/api/ownership', json={'unit_id': str(ids['unit']), 'owner_profile_id': str(ids['buyer']), 'valid_from': '2026-07-01'})
        assert sold.status_code == 201, sold.text
        statement = await api.get(f"/api/payments/mietkonto/unit/{ids['unit']}", params={
            'accounting_scope_id': str(ids['scope']), 'period_start': '2026-07-01', 'period_end': '2026-07-31'})
        assert statement.status_code == 200, statement.text
        before = {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')}
        # The unit owes the levy of 1200.00 once, whoever owns it: the moved allocation row does not count twice.
        assert before['soll_total'] == '1200.00'
        answer = await api.post('/api/organizations/export')
        assert answer.status_code == 200, answer.text
    files = unpack(answer.content)
    allocations = [json.loads(line) for line in files['entities/special_levy_allocation.jsonl'].splitlines()]
    markers = [json.loads(line) for line in files['entities/special_levy_allocation_supersession.jsonl'].splitlines()]
    assert sorted((row['owner_profile_id'], row['amount']) for row in allocations) == sorted(
        [(str(ids['owner']), '1200.00'), (str(ids['buyer']), '1200.00')])
    superseded = next(row['id'] for row in allocations if row['owner_profile_id'] == str(ids['owner']))
    assert [(row['allocation_id'], row['superseded_by']) for row in markers] == [(superseded, str(ids['actor']))]
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('moved.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
        scope = mapping['accounting_scope'][str(ids['scope'])]
        response = await api.get('/api/special-levies', params={'property_id': mapping['property'][str(ids['property'])],
            'accounting_scope_id': scope})
        assert response.status_code == 200, response.text
        row = next(row for row in response.json() if row['id'] == mapping['special_levy'][str(levy)])
        assert [(a['owner_profile_id'], a['amount']) for a in row['allocations']] == [(mapping['owner_profile'][str(ids['buyer'])], '1200.00')]
        # The unit account is the same after the restore: the superseded row is back but does not count.
        statement = await api.get(f"/api/payments/mietkonto/unit/{mapping['unit'][str(ids['unit'])]}", params={
            'accounting_scope_id': scope, 'period_start': '2026-07-01', 'period_end': '2026-07-31'})
        assert statement.status_code == 200, statement.text
        assert {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')} == before
    levy_id = {'levy': uuid.UUID(mapping['special_levy'][str(levy)])}
    assert await rent_db.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=:levy AND action='special_levy.allocation_moved'"), levy_id) == 1
    assert await rent_db.scalar(text('SELECT count(*) FROM special_levy_allocation WHERE special_levy_id=:levy'), levy_id) == 2
    restored = (await rent_db.execute(text("""SELECT a.owner_profile_id,s.superseded_by,s.superseded_at FROM special_levy_allocation_supersession s
        JOIN special_levy_allocation a ON a.id=s.allocation_id WHERE a.special_levy_id=:levy"""), levy_id)).all()
    assert [(str(owner), str(user)) for owner, user, _at in restored] == [
        (mapping['owner_profile'][str(ids['owner'])], mapping['user'][str(ids['actor'])])]
    # The restore keeps the archived time of the supersession.
    assert restored[0].superseded_at == datetime.fromisoformat(markers[0]['superseded_at'])
    await rent_db.rollback()


async def test_import_restores_a_levy_allocation_that_names_an_ownership_row_corrected_after_the_levy(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    ids = {'org': scope_seed['org_a_id'], 'actor': scope_seed['user_a_admin_id'],
        'property': uuid.uuid4(), 'scope': uuid.uuid4(), 'unit': uuid.uuid4(), 'owner': uuid.uuid4(),
        'person': uuid.uuid4(), 'history': uuid.uuid4()}
    await levy_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Corrected WEG','WEG')"), ids)
    await levy_db.execute(text("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) VALUES (:scope,:org,:property,'WEG','Corrected WEG','2025-01-01',true,'REVIEWED',:actor)"), ids)
    for statement in (
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:unit,:org,:property,'Archive unit','WOHNUNG',1000)",
        "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Berta','Archive')",
        "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
        "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from) VALUES (:history,:org,:unit,:owner,'2025-01-01')",
    ):
        await levy_db.execute(text(statement), ids)
    ids.update(units=[ids['unit']], owners=[ids['owner']], histories=[ids['history']], legacy_meas=[1000])
    await levy_db.commit()
    levy = await legacy_levy(levy_db, ids)
    await levy_db.execute(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES (:org,:scope,:actor,ARRAY['read','prepare','export'],:actor,'Archive a corrected levy basis')"), ids)
    await levy_db.commit()
    async with levy_client(ids, 'actor') as api:
        # The share is corrected after the levy: the owner of the due date stays the same, so the allocation does not
        # move and keeps naming the row it was calculated from, which is now a corrected row.
        corrected = await api.post(f"/api/ownership/{ids['history']}/correction", json={'valid_from': '2025-01-01', 'mea_share': '50'})
        assert corrected.status_code == 201, corrected.text
        answer = await api.post('/api/organizations/export')
        assert answer.status_code == 200, answer.text
    files = unpack(answer.content)
    allocations = [json.loads(line) for line in files['entities/special_levy_allocation.jsonl'].splitlines()]
    assert [row['ownership_history_id'] for row in allocations] == [str(ids['history'])]
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('corrected.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
    restored = (await rent_db.execute(text("""SELECT a.amount, h.corrected_at IS NOT NULL FROM special_levy_allocation a
        JOIN ownership_history h ON h.id=a.ownership_history_id WHERE a.special_levy_id=:levy"""),
        {'levy': uuid.UUID(mapping['special_levy'][str(levy)])})).all()
    assert [tuple(row) for row in restored] == [(Decimal('1200.00'), True)]
    await rent_db.rollback()


async def test_levy_shares_keep_their_order_by_unit_number_through_export_and_import(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    ids = {'org': scope_seed['org_a_id'], 'actor': scope_seed['user_a_admin_id'],
        'property': uuid.uuid4(), 'scope': uuid.uuid4()}
    await levy_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Ordered WEG','WEG')"), ids)
    await levy_db.execute(text("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) VALUES (:scope,:org,:property,'WEG','Ordered WEG','2025-01-01',true,'REVIEWED',:actor)"), ids)
    # The unit ids run against the numbers (1, 2, 10), so only the number can put the shares in order.
    by_number = dict(zip(('1', '2', '10'), sorted((uuid.uuid4() for _ in range(3)), reverse=True)))
    ids.update(units=[], owners=[], histories=[], legacy_meas=[300, 300, 400])
    for number, name in (('10', 'Clara'), ('2', 'Berta'), ('1', 'Anna')):
        unit, person, owner, history = by_number[number], uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        params = {**ids, 'unit': unit, 'person': person, 'owner': owner, 'history': history, 'number': number, 'name': name}
        for statement in (
            "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:unit,:org,:property,:number,'WOHNUNG',1000)",
            "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,:name,'Archive')",
            "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
            "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from) VALUES (:history,:org,:unit,:owner,'2025-01-01')",
        ):
            await levy_db.execute(text(statement), params)
        ids['units'].append(unit)
        ids['owners'].append(owner)
        ids['histories'].append(history)
    await levy_db.commit()
    levy = await legacy_levy(levy_db, ids)
    await levy_db.execute(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES (:org,:scope,:actor,ARRAY['read','prepare','export'],:actor,'Archive an ordered levy')"), ids)
    await levy_db.commit()
    by_unit = {unit: number for number, unit in by_number.items()}
    async with levy_client(ids, 'actor') as api:
        before = await api.get('/api/special-levies', params={'property_id': str(ids['property']), 'accounting_scope_id': str(ids['scope'])})
        assert before.status_code == 200, before.text
        row = next(row for row in before.json() if row['id'] == str(levy))
        assert [by_unit[uuid.UUID(a['unit_id'])] for a in row['allocations']] == ['1', '2', '10']
        answer = await api.post('/api/organizations/export')
        assert answer.status_code == 200, answer.text
    files = unpack(answer.content)
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('ordered.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
        after = await api.get('/api/special-levies', params={'property_id': mapping['property'][str(ids['property'])],
            'accounting_scope_id': mapping['accounting_scope'][str(ids['scope'])]})
        assert after.status_code == 200, after.text
        restored = next(row for row in after.json() if row['id'] == mapping['special_levy'][str(levy)])
        source_unit = {target: source for source, target in mapping['unit'].items()}
        assert [by_unit[uuid.UUID(source_unit[a['unit_id']])] for a in restored['allocations']] == ['1', '2', '10']
    await rent_db.rollback()


async def levy_notice_source(db, seed):
    """A WEG with three owners and one live grant: everything an issued levy notice needs, nothing revoked.

    A revoked grant cannot be restored (`scope_insert` takes only live rows), so unlike `levy_fixture`
    this source keeps the one grant of the administrator who prepared and issued the notices.
    """
    ids = {key: uuid.uuid4() for key in ('property', 'scope', 'meeting', 'resolution')}
    ids.update(org=seed['org_a_id'], actor=seed['user_a_admin_id'], owners=[], units=[])
    for statement in (
        "INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Levy notice WEG','WEG')",
        "INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)"
        " VALUES (:scope,:org,:property,'WEG','Levy notice WEG','2025-01-01',true,'REVIEWED',:actor)",
        "INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status)"
        " VALUES (:meeting,:org,:property,'2025-05-15','Test','ORDENTLICH','HELD')",
        "INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result)"
        " VALUES (:resolution,:org,:meeting,'Dachreparatur',2,0,0,'ANGENOMMEN')",
        "INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES"
        " (:org,:scope,:actor,ARRAY['read','prepare','approve','confirm','export'],:actor,'Prepare and issue levy notices')",
    ):
        await db.execute(text(statement), ids)
    for number, mea in enumerate((300, 300, 400), 1):
        unit, person, owner = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        params = {**ids, 'unit': unit, 'person': person, 'owner': owner, 'mea': mea, 'number': str(number)}
        for statement in (
            "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:unit,:org,:property,:number,'WOHNUNG',:mea)",
            "INSERT INTO person(id,organization_id,first_name,last_name,street,zip_code,city) VALUES (:person,:org,'Levy',:number,'','','')",
            "INSERT INTO owner_profile(id,organization_id,person_id,notes) VALUES (:owner,:org,:person,'')",
            "INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) VALUES (:org,:unit,:owner,'2024-01-01')",
        ):
            await db.execute(text(statement), params)
        ids['owners'].append(owner)
        ids['units'].append(unit)
    await db.commit()
    return ids


def levy_notice_body(ids, unit):
    """The owner notice form: scope, unit, period and the reference date."""
    return {'accounting_scope_id': str(ids['scope']), 'unit_id': str(unit),
            'period_start': '2026-03-01', 'period_end': '2026-03-31', 'reference_date': '2026-03-16'}


def in_target_ids(value, mapping):
    """The same JSON with every archived identity replaced by the restored one."""
    flat = {source: target for kind in mapping.values() for source, target in kind.items()}
    pattern = re.compile('|'.join(map(re.escape, flat)))
    return json.loads(pattern.sub(lambda found: flat[found.group(0)], json.dumps(value)))


LEVY_NOTICE_WINDOW = {'period_start': '2026-03-01', 'period_end': '2026-03-31'}


async def levy_notice_archive(db, seed):
    """Source organization with two levies, an issued owner notice and a draft beside it, and its export.

    Returns the ids, both notices as the API showed them, the owner statements and the archive bytes.
    """
    ids = await levy_notice_source(db, seed)
    first, _second, third = ids['units']  # each owner holds one unit alone
    async with levy_client(ids, 'actor') as api:
        # The requests of the UI: the levy form, the owner notice form and the issue button
        # send no Idempotency-Key and no scope header. The levies stay unpaid here; a payment on a
        # scope-classified bank account has its own test below.
        for amount, due in (('5000.00', '2026-03-01'), ('2000.00', '2026-03-15')):
            made = await api.post('/api/special-levies', json={
                'property_id': str(ids['property']), 'accounting_scope_id': str(ids['scope']),
                'amount': amount, 'due_date': due, 'resolution_id': str(ids['resolution'])})
            assert made.status_code == 201, made.text
        fees = await api.put('/api/dunning/settings', json={'fee_level_1': '5.00', 'fee_level_2': '10.00',
            'fee_level_3': '15.00', 'default_interest_enabled': True})
        assert fees.status_code == 200, fees.text
        # An owner notice charges the fee that the owners of its WEG resolved, not the organization's (#1054).
        held = await api.put(f"/api/properties/{ids['property']}/dunning-fees", json={"fees": [
            {"level": 1, "amount": "5.00", "resolved_on": "2026-03-10"}]})
        assert held.status_code == 200, held.text
        issued_draft = await api.post('/api/dunning/owner', json=levy_notice_body(ids, first))
        assert issued_draft.status_code == 201, issued_draft.text
        issued = await api.post(f"/api/dunning/{issued_draft.json()['id']}/issue")
        assert issued.status_code == 200, issued.text
        draft = await api.post('/api/dunning/owner', json=levy_notice_body(ids, third))
        assert draft.status_code == 201, draft.text
        notices = {'issued': issued.json(), 'draft': draft.json()}
        # The first owner holds 30 % of 5000.00 and 2000.00, both due in March: 1500.00 + 600.00 overdue on 16.03.
        assert (notices['issued']['principal_amount'], notices['issued']['level'], notices['issued']['status']) == ('2100.00', 1, 'issued')
        assert (notices['issued']['fee_amount'], notices['issued']['fee_resolved_on']) == ('5.00', '2026-03-10')
        assert Decimal(notices['issued']['interest_amount']) > 0
        assert Decimal(notices['issued']['total_amount']) == sum(
            Decimal(notices['issued'][key]) for key in ('principal_amount', 'fee_amount', 'interest_amount'))
        assert notices['draft']['status'] == 'draft'
        statements = {}
        for owner, unit in zip(ids['owners'], ids['units']):  # each owner holds one unit alone
            statement = await api.get(f'/api/payments/mietkonto/unit/{unit}', params={
                'accounting_scope_id': str(ids['scope']), **LEVY_NOTICE_WINDOW})
            assert statement.status_code == 200, statement.text
            statements[owner] = statement.json()
        # 30 %, 30 % and 40 % of the 7000.00 of both levies; the third owner has a draft, the second no notice.
        assert [statements[owner]['balance'] for owner in ids['owners']] == ['2100.00', '2100.00', '2800.00']
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    return ids, notices, statements, archive.content


async def test_import_restores_the_issued_owner_notice_of_a_special_levy(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    ids, notices, before, archive = await levy_notice_archive(levy_db, scope_seed)
    source = {'notices': await rent_db.scalar(text('SELECT count(*) FROM dunning_notice WHERE organization_id=:org'), ids),
              'contexts': await rent_db.scalar(text('SELECT count(*) FROM dunning_scope_context WHERE organization_id=:org'), ids)}
    assert source == {'notices': 2, 'contexts': 2}
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('levy-notices.tar.gz', archive)})
        assert restored.status_code == 200, restored.text
        mapping = restored.json()['id_map']
        scope = mapping['accounting_scope'][str(ids['scope'])]
        for owner, unit in zip(ids['owners'], ids['units']):
            target = mapping['unit'][str(unit)]
            statement = await api.get(f'/api/payments/mietkonto/unit/{target}', params={'accounting_scope_id': scope, **LEVY_NOTICE_WINDOW})
            assert statement.status_code == 200, statement.text
            assert in_target_ids(before[owner], mapping) == statement.json()
        for kind, notice in notices.items():
            shown = await api.get(f"/api/dunning/{mapping['dunning_notice'][notice['id']]}")
            assert shown.status_code == 200, shown.text
            assert in_target_ids(notice, mapping) == shown.json(), kind
            # The archive carries the unit the notice was made for (#1127).
            assert shown.json()['unit_id'] == mapping['unit'][notice['unit_id']] and shown.json()['owner_profile_id'] is None
        listed = await api.get('/api/dunning')
        assert sorted(row['status'] for row in listed.json()) == ['draft', 'issued']
        # The issued notice stays frozen: it is not issued again, renumbered or deleted.
        restored_issued = mapping['dunning_notice'][notices['issued']['id']]
        assert (await api.post(f'/api/dunning/{restored_issued}/issue')).status_code == 409
        assert (await api.delete(f'/api/dunning/{restored_issued}')).status_code == 409
    target_id = {'org': import_target['org']}
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_notice WHERE organization_id=:org'), target_id) == 2
    assert await rent_db.scalar(text("SELECT count(*) FROM audit_event WHERE organization_id=:org AND action='dunning_notice.issued'"), target_id) == 1
    contexts = (await rent_db.execute(text('SELECT special_levy_ids,scope_id FROM dunning_scope_context WHERE organization_id=:org'), target_id)).all()
    levies = sorted(mapping['special_levy'].values())
    assert [(sorted(str(levy) for levy in row.special_levy_ids), str(row.scope_id)) for row in contexts] == [(levies, scope)] * 2
    # The source organization keeps exactly the rows it had.
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_notice WHERE organization_id=:org'), ids) == source['notices']
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_scope_context WHERE organization_id=:org'), ids) == source['contexts']
    await rent_db.rollback()


def levy_notice_refusal_archive(archive, stage):
    """Keep the original dependencies and corrupt one context for the selected refusal stage."""
    files = unpack(archive)
    contexts = [json.loads(line) for line in files['entities/dunning_scope_context.jsonl'].splitlines()]
    assert len(contexts) == 2
    affected_notice = contexts[0]['dunning_notice_id']
    if stage == 'write':
        # Without its preparer the native BEFORE INSERT guard refuses this write (42501).
        contexts[0]['created_by'] = None
    else:
        # The context inserts but the frozen levies do not back it. The other notice follows
        # the affected one after both contexts have been written.
        contexts[0]['special_levy_ids'] = [str(uuid.uuid4())]
        manifest = json.loads(files['manifest.json'])
        for entity in ('dunning_scope_context', 'dunning_notice'):
            manifest['entity_order'].remove(entity)
            manifest['entity_order'].append(entity)
        files['manifest.json'] = json.dumps(manifest).encode()
        files = unpack(archive_with_entity_rows(files, 'dunning_notice', lambda rows: sorted(
            rows, key=lambda row: row['id'] != affected_notice)))
    broken = archive_with_entity_rows(files, 'dunning_scope_context', lambda _rows: contexts)
    return affected_notice, broken


@pytest.mark.parametrize('stage', ['write', 'final_check'])
async def test_import_names_the_notice_only_when_its_context_write_is_refused(
    levy_db, scope_seed, import_target, rent_db, export_store, caplog, stage,
):
    ids, _notices, _statements, archive = await levy_notice_archive(levy_db, scope_seed)
    affected_notice, broken = levy_notice_refusal_archive(archive, stage)
    expected = {'code': 'IMPORT_INTEGRITY_REFUSAL'}
    if stage == 'write':
        expected.update(message='Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.',
                        entity='dunning_scope_context', source_ids=[affected_notice], count=1)
        sqlstate = '42501'
    else:
        expected.update(message='Die abschließende Integritätsprüfung des Archivimports ist fehlgeschlagen.')
        sqlstate = '23514'
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
        assert refused.status_code == 422, refused.text
        assert f'sqlstate={sqlstate}' in caplog.text
        assert refused.json()['detail'] == expected
    for table in ('dunning_notice', 'dunning_scope_context', 'special_levy', 'audit_event'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    await rent_db.rollback()
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('corrected.tar.gz', archive)})
    assert restored.status_code == 200, restored.text
    assert restored.json()['row_counts']['dunning_scope_context'] == 2


async def test_import_restores_a_corrected_ownership_row_beside_its_replacement(
    rent_world, import_target, rent_db, export_store,
):
    ids = {'org': rent_world['org'], 'admin': rent_world['admin'], 'unit': rent_world['unit'],
           'person': uuid.uuid4(), 'owner': uuid.uuid4(), 'mistaken': uuid.uuid4(), 'replacement': uuid.uuid4()}
    for statement in (
        "INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Carla','Archive')",
        "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
        "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from,mea_share,corrected_at,corrected_by)"
        " VALUES (:mistaken,:org,:unit,:owner,'2025-01-01',30,'2026-11-15T12:00:00+00',:admin)",
        "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from,mea_share)"
        " VALUES (:replacement,:org,:unit,:owner,'2025-01-01',50)",
    ):
        await rent_db.execute(text(statement), ids)
    await rent_db.commit()
    files = unpack(await exported(rent_world))
    await source_organization_deleted(rent_db, ids['org'], ids['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']['ownership_history']
        rows = (await api.get('/api/ownership')).json()
    by_id = {row['id']: row for row in rows}
    mistaken, replacement = by_id[mapping[str(ids['mistaken'])]], by_id[mapping[str(ids['replacement'])]]
    assert mistaken['corrected_at'] is not None and replacement['corrected_at'] is None
    assert mistaken['corrected_by_name'] == 'Target admin'  # the archived author is the importing session user
    assert (float(mistaken['mea_share']), float(replacement['mea_share'])) == (30.0, 50.0)
    await rent_db.rollback()


async def test_import_accepts_but_does_not_restore_forged_legal_assents(rent_world, import_target, rent_db, export_store):
    """Assent records are evidence the installation collected; an archive must not
    be able to plant them. A forged archive (rewritten version and time, an added
    row, re-hashed) imports with 200 and stores no assent rows from the archive."""
    await rent_db.execute(text('''INSERT INTO legal_document_assent(organization_id,user_id,document,version,assented_at)
        VALUES (:org,:admin,'TERMS','2026-11-13',now()),(:org,:admin,'AV','2026-11-13',now())'''),
        {'org': rent_world['org'], 'admin': rent_world['admin']})
    await rent_db.commit()
    files = unpack(await exported(rent_world))
    forged = []
    for line in files['entities/legal_document_assent.jsonl'].splitlines():
        row = json.loads(line)
        row['version'] = '1999-01-01'
        row['assented_at'] = '2099-01-01T00:00:00+00'
        forged.append(json.dumps(row).encode() + b'\n')
    extra = json.loads(forged[0])
    extra['id'] = str(uuid.uuid4())
    forged.append(json.dumps(extra).encode() + b'\n')
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['legal_document_assent'] = len(forged)
    files = {**files, 'entities/legal_document_assent.jsonl': b''.join(forged),
             'manifest.json': json.dumps(manifest).encode()}
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
    assert answer.status_code == 200, answer.text
    stored = (await rent_db.execute(text(
        'SELECT count(*) FROM legal_document_assent WHERE organization_id=:org'),
        {'org': import_target['org']})).scalar()
    assert stored == 0


@pytest.mark.parametrize('labeled', [False, True], ids=['earlier-archive', 'labeled-archive'])
async def test_import_keeps_the_signup_assents_of_the_importing_organization(
    rent_world, import_target, rent_db, export_store, labeled,
):
    """An organization created by a hosted sign-up keeps exactly its own assent
    records when an archive fills it; the archived assents are not taken over."""
    await rent_db.execute(text('''INSERT INTO legal_document_assent(organization_id,user_id,document,version,assented_at)
        VALUES (:org,:admin,'TERMS','2026-11-13',now()),(:org,:admin,'AV','2026-11-13',now())'''),
        {'org': rent_world['org'], 'admin': rent_world['admin']})
    await rent_db.commit()
    # The importing organization signed up on 2026-10-01 with the older documents.
    own_at = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    await rent_db.execute(text('''INSERT INTO legal_document_assent(organization_id,user_id,document,version,assented_at)
        VALUES (:org,:admin,'TERMS','2026-10-01',:at),(:org,:admin,'AV','2026-10-01',:at)'''),
        {'org': import_target['org'], 'admin': import_target['admin'], 'at': own_at})
    await rent_db.commit()
    stored_rows = text('SELECT * FROM legal_document_assent WHERE organization_id=:org ORDER BY document')
    original = (await rent_db.execute(stored_rows, import_target)).all()
    await rent_db.rollback()

    def set_labels(rows):
        for row in rows:
            if labeled:
                row['document_label'] = 'Forged description'
            else:
                row.pop('document_label', None)
        return rows

    files = unpack(await exported(rent_world))
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={
            'file': ('organization.tar.gz', archive_with_entity_rows(files, 'legal_document_assent', set_labels))})
    assert answer.status_code == 200, answer.text
    assert answer.json()['row_counts']['legal_document_assent'] == 0
    assert (await rent_db.execute(stored_rows, import_target)).all() == original


async def test_import_refuses_a_document_label_outside_an_assent(rent_world, import_target, export_store):
    files = unpack(await exported(rent_world))
    archive = archive_with_entity_rows(files, 'organization', lambda rows: [
        {**row, 'document_label': 'Unexpected field'} for row in rows])
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail']['entity'] == 'organization'


async def test_import_accepts_but_does_not_restore_forged_ai_confirmations(rent_world, import_target, rent_db, export_store):
    """Provider confirmations are evidence the installation collected; an archive
    must not plant them. The export carries the record; a forged archive
    (rewritten version and time, an added row, re-hashed) imports with 200 and
    stores no confirmation rows from the archive."""
    from app.services.ai_settings_service import _cipher
    encrypted = _cipher(rent_world['org']).encrypt(b'synthetic-export-key').decode()
    await rent_db.execute(text('INSERT INTO organization_ai_settings (organization_id,encrypted_api_key) VALUES (:org,:key)'),
                          {'org': rent_world['org'], 'key': encrypted})
    await rent_db.execute(text('''INSERT INTO organization_ai_confirmation
        (organization_id,confirmed_by_user_id,provider,base_url,text_version) VALUES (:org,:admin,'openai',NULL,'1')'''),
                          {'org': rent_world['org'], 'admin': rent_world['admin']})
    await rent_db.commit()
    files = unpack(await exported(rent_world))
    lines = files['entities/organization_ai_confirmation.jsonl'].splitlines()
    assert len(lines) == 1
    assert 'synthetic-export-key' not in files['entities/organization_ai_confirmation.jsonl'].decode()
    forged = []
    for line in lines:
        row = json.loads(line)
        row['text_version'] = 'forged'
        row['confirmed_at'] = '2099-01-01T00:00:00+00'
        forged.append(json.dumps(row).encode() + b'\n')
    extra = json.loads(forged[0])
    extra['id'] = str(uuid.uuid4())
    forged.append(json.dumps(extra).encode() + b'\n')
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['organization_ai_confirmation'] = len(forged)
    files = {**files, 'entities/organization_ai_confirmation.jsonl': b''.join(forged),
             'manifest.json': json.dumps(manifest).encode()}
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
    assert answer.status_code == 200, answer.text
    stored = (await rent_db.execute(text(
        'SELECT count(*) FROM organization_ai_confirmation WHERE organization_id=:org'),
        {'org': import_target['org']})).scalar()
    assert stored == 0


from tests.payment_reversal_support import book_then_reverse, payment_clock as payment_clock  # noqa: E402,F401

REVERSAL_COLUMNS = ('direction', 'amount', 'value_date', 'status', 'booked_at', 'retention_until',
                    'payment_type', 'period_year', 'period_month', 'note', 'created_at')


async def reversed_payment_world(api, world, payment_clock, *, rebooked_reversal=False):
    """One reversed payment (with its re-booking reversed again when asked) and one open payment."""
    bank = await api.post('/api/bank-accounts', json={
        'property_id': str(world['property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Archive reversal bank'})
    assert bank.status_code == 201, bank.text
    body = {'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '700.00', 'value_date': '2026-03-15',
            'payment_type': 'KALTMIETE', 'tenant_profile_id': str(world['tenant']),
            'lease_agreement_id': str(world['lease']), 'period_year': 2026, 'period_month': 3}
    original, storno = await book_then_reverse(api, body, payment_clock,
        booked_on='2026-03-16T09:00:00', reversed_on='2026-04-02T09:00:00')
    pairs = [(original, storno)]
    if rebooked_reversal:
        # The correction is a fresh booking; reversing it again is a second, independent pair.
        pairs.append(await book_then_reverse(api, {**body, 'amount': '650.00', 'value_date': '2026-03-20'},
            payment_clock, booked_on='2026-04-03T09:00:00', reversed_on='2026-05-04T09:00:00'))
    payment_clock('2026-06-01T09:00:00')
    open_payment = await api.post('/api/payments', json={**body, 'amount': '700.00', 'period_month': 4,
                                                          'value_date': '2026-04-15'})
    assert open_payment.status_code == 201, open_payment.text
    assert (await api.post(f"/api/payments/{open_payment.json()['id']}/book")).status_code == 200
    return pairs, open_payment.json()['id']


async def payment_rows(rent_db, ids):
    rows = (await rent_db.execute(text(f'''SELECT id::text,reverses_id::text,reversed_by_id::text,{','.join(REVERSAL_COLUMNS)}
        FROM payment WHERE id=ANY(CAST(:ids AS uuid[]))'''), {'ids': list(ids)})).mappings().all()
    return {row['id']: dict(row) for row in rows}


async def test_import_summary_and_audit_count_only_archived_rows_restored(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    from app.core.storage import make_storage_key
    from tests.test_creation_receipt_restore import made_in_the_form_and_by_csv

    original = b'%PDF-1.4\nportable original\n%%EOF'
    digest = hashlib.sha256(original).hexdigest()
    uri = make_storage_key(str(rent_world['org']), digest)
    export_store.put(uri, original, content_type='application/pdf')
    await rent_db.execute(text("""INSERT INTO property_document(organization_id,property_id,doc_type,title,
        original_filename,mime_type,content_byte_size,content_sha256,storage_uri,storage_backend,page_count)
        VALUES (:org,:property,'DECLARATION','Portable original','original.pdf','application/pdf',:size,:digest,:uri,'LOCAL_FS',1)"""),
        {**rent_world, 'size': len(original), 'digest': digest, 'uri': uri})
    await rent_db.execute(text("""INSERT INTO legal_document_assent(organization_id,user_id,document,version,assented_at)
        VALUES (:org,:admin,'TERMS','2026-11-13',now())"""), rent_world)
    await rent_db.execute(text("""INSERT INTO organization_ai_confirmation
        (organization_id,confirmed_by_user_id,provider,base_url,text_version)
        VALUES (:org,:admin,'openai',NULL,'1')"""), rent_world)
    await rent_db.commit()
    async with api_client(rent_world) as api:
        await made_in_the_form_and_by_csv(api, rent_world)
        await reversed_payment_world(api, rent_world, payment_clock)
    files = unpack(await exported(rent_world))
    manifest = json.loads(files['manifest.json'])
    assert manifest['row_counts']['legal_document_assent'] == manifest['row_counts']['organization_ai_confirmation'] == 1
    assert manifest['row_counts']['user'] == manifest['row_counts']['membership'] == 3
    assert manifest['row_counts']['cost_category'] > 0

    # Deletion state is never in a current export. An empty entry remains harmless; a row is refused.
    assert 'organization_deletion' not in manifest['row_counts']
    manifest['entity_order'].append('organization_deletion')
    manifest['row_counts']['organization_deletion'] = 1
    files['entities/organization_deletion.jsonl'] = json.dumps({'organization_id': str(rent_world['org'])}).encode() + b'\n'
    files['manifest.json'] = json.dumps(manifest).encode()
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['entity'] == 'organization_deletion'
        manifest['row_counts']['organization_deletion'] = 0
        files['entities/organization_deletion.jsonl'] = b''
        files['manifest.json'] = json.dumps(manifest).encode()
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text

    audits = (await rent_db.execute(text("SELECT action,payload_diff FROM audit_event WHERE organization_id=:org"),
                                    import_target)).all()
    completion, = [payload for action, payload in audits if action == 'organization.import.completed']
    # Each source record appears once. No new completion audit, copy of the reused admin, Storno link update,
    # or second copy of the trigger-created document reference belongs in the tally.
    expected = dict.fromkeys(manifest['entity_order'], 0)
    expected.update(organization=1, user=2, membership=2, property=5, unit=4, person=4, tenant_profile=2,
                    lease_agreement=2, property_creation_receipt=3, master_import_batch=1, bank_account=1,
                    payment=3, property_document=1, document_ref=1,
                    audit_event=len(audits) - 1)
    assert answer.json()['row_counts'] == expected
    assert completion['row_counts'] == expected
    assert await rent_db.scalar(text("SELECT name FROM organization WHERE id=:org"), import_target) == 'T23 synthetic'
    await rent_db.rollback()


@pytest.mark.parametrize('rebooked_reversal', [False, True])
async def test_import_restores_reversed_payments_with_their_storno_links(
    rent_world, import_target, rent_db, export_store, payment_clock, rebooked_reversal,
):
    async with api_client(rent_world) as api:
        pairs, open_id = await reversed_payment_world(api, rent_world, payment_clock, rebooked_reversal=rebooked_reversal)
        window = {'period_start': '2026-01-01', 'period_end': '2026-12-31'}
        statement = await api.get(f"/api/payments/mietkonto/lease/{rent_world['lease']}", params=window)
        assert statement.status_code == 200, statement.text
        before = {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')}
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await payment_rows(rent_db, [p['id'] for pair in pairs for p in pair] + [open_id])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('reversed.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']['payment']
        restored = await payment_rows(rent_db, [mapping[i] for i in source])
        for original, storno in pairs:
            new_original, new_storno = restored[mapping[original['id']]], restored[mapping[storno['id']]]
            assert (new_original['reversed_by_id'], new_original['reverses_id']) == (mapping[storno['id']], None)
            assert (new_storno['reverses_id'], new_storno['reversed_by_id']) == (mapping[original['id']], None)
            assert (new_storno['direction'], new_original['direction']) == ('OUT', 'IN')
        assert restored[mapping[open_id]]['reversed_by_id'] is None
        for identifier, row in source.items():
            # Dates, amounts and every retention anchor are exactly the archived values.
            assert {k: restored[mapping[identifier]][k] for k in REVERSAL_COLUMNS} == {k: row[k] for k in REVERSAL_COLUMNS}
        assert [source[p['id']]['retention_until'] for p in pairs[0]] == [date(2034, 12, 31), date(2034, 12, 31)]
        statement = await api.get(f"/api/payments/mietkonto/lease/{answer.json()['id_map']['lease_agreement'][str(rent_world['lease'])]}",
                                  params=window)
        assert statement.status_code == 200, statement.text
        assert {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')} == before
    await rent_db.rollback()


async def test_import_restores_the_period_of_a_draft_and_a_notice_made_without_an_accounting_scope(
    rent_world, import_target, rent_db, export_store,
):
    """A draft and an issued notice over a part month (#1070): the stored period is a column of an existing table, so it
    travels in the archive and comes back as it was, the issued notice's included (frozen, never rewritten)."""
    from tests.test_dunning_principal_recheck import unscoped_lease
    from tests.test_m7_dunning import _issue_notice, _tenant_notice

    periods = {'issued': ('2026-01-15', '2026-02-28'), 'draft': ('2026-01-01', '2026-02-14')}
    async with api_client(rent_world) as api:
        lease, _ = await unscoped_lease(api, rent_world)
        issued = await _tenant_notice(api, rent_world, lease, *periods['issued'], '2026-03-05')
        await _issue_notice(api, issued['id'])
        await _tenant_notice(api, rent_world, lease, *periods['draft'], '2026-03-05')
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    exported_rows = [json.loads(line) for line in unpack(archive.content)['entities/dunning_notice.jsonl'].splitlines()]
    assert sorted((row['status'], row['period_start'], row['period_end']) for row in exported_rows) == sorted(
        (status, *period) for status, period in periods.items())
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('periods.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
    restored = (await rent_db.execute(text(
        'SELECT status, period_start, period_end FROM dunning_notice WHERE organization_id=:org ORDER BY status'),
        import_target)).all()
    assert [(status, start.isoformat(), end.isoformat()) for status, start, end in restored] == sorted(
        (status, *period) for status, period in periods.items())
    await rent_db.rollback()


async def bank_matched_split(api, db, world, bank):
    """A bank movement booked as rent plus advance: two payments that carry the movement's id."""
    movement = uuid.uuid4()
    await db.execute(text("""INSERT INTO bank_transaction(id,organization_id,bank_account_id,booking_date,value_date,amount,
        counterparty_name,counterparty_iban,purpose,import_hash,status) VALUES (:id,:org,:bank,'2026-03-03','2026-03-03',850.00,
        'Synthetic payer','DE89370400440532013000','Warmmiete Maerz 2026',:hash,'NEU')"""),
        {'id': movement, 'org': world['org'], 'bank': uuid.UUID(bank), 'hash': movement.hex})
    await db.commit()
    assigned = await api.post(f'/api/bank-transactions/{movement}/assign', json={'lines': [
        {'payment_type': kind, 'amount': amount, 'period_year': 2026, 'period_month': 3,
         'lease_agreement_id': str(world['lease']), 'tenant_profile_id': str(world['tenant'])}
        for kind, amount in (('KALTMIETE', '700.00'), ('NK_VORAUSZAHLUNG', '150.00'))]})
    assert assigned.status_code == 200, assigned.text
    return str(movement), assigned.json()['payments']


async def test_import_restores_a_reversed_payment_of_a_bank_movement_beside_its_open_sibling(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    async with api_client(rent_world) as api:
        bank = await api.post('/api/bank-accounts', json={'property_id': str(rent_world['property']),
            'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Matched reversal bank'})
        assert bank.status_code == 201, bank.text
        payment_clock('2026-03-04T09:00:00')
        movement, (rent, advance) = await bank_matched_split(api, rent_db, rent_world, bank.json()['id'])
        payment_clock('2026-04-02T09:00:00')
        storno = await api.post(f"/api/payments/{rent['id']}/reverse")
        assert storno.status_code == 201, storno.text
        window = {'period_start': '2026-01-01', 'period_end': '2026-12-31'}
        statement = await api.get(f"/api/payments/mietkonto/lease/{rent_world['lease']}", params=window)
        assert statement.status_code == 200, statement.text
        before = {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')}
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await payment_rows(rent_db, [rent['id'], advance['id'], storno.json()['id']])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('matched.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        restored = await payment_rows(rent_db, [ids['payment'][i] for i in source])
        assert restored[ids['payment'][rent['id']]]['reversed_by_id'] == ids['payment'][storno.json()['id']]
        assert restored[ids['payment'][storno.json()['id']]]['reverses_id'] == ids['payment'][rent['id']]
        assert restored[ids['payment'][advance['id']]]['reversed_by_id'] is None
        for identifier, row in source.items():
            assert {k: restored[ids['payment'][identifier]][k] for k in REVERSAL_COLUMNS} == {k: row[k] for k in REVERSAL_COLUMNS}
        links = (await rent_db.execute(text('SELECT id::text,bank_transaction_id::text FROM payment WHERE id=ANY(CAST(:ids AS uuid[]))'),
                                       {'ids': [ids['payment'][i] for i in source]})).all()
        assert dict(links) == {ids['payment'][rent['id']]: ids['bank_transaction'][movement],
                               ids['payment'][advance['id']]: ids['bank_transaction'][movement],
                               ids['payment'][storno.json()['id']]: None}
        statement = await api.get(f"/api/payments/mietkonto/lease/{ids['lease_agreement'][str(rent_world['lease'])]}", params=window)
        assert statement.status_code == 200, statement.text
        assert {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')} == before
    await rent_db.rollback()


def archive_with_payments(files, change):
    """The archive with its payment rows rewritten by `change(rows)`; hashes and counts follow."""
    rows = change([json.loads(line) for line in files['entities/payment.jsonl'].splitlines()])
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['payment'] = len(rows)
    return repack({**files, 'entities/payment.jsonl': b''.join(json.dumps(row).encode() + b'\n' for row in rows),
                   'manifest.json': json.dumps(manifest).encode()})


def forge(case, pairs, open_id):
    """Row rewrites that turn a sound archive into a forged or damaged reversal chain."""
    (original, storno), (second_original, second_storno) = pairs

    def edit(rows, **changes):
        for row in rows:
            for identifier, values in changes.items():
                if row['id'] == identifier:
                    row.update(values)
        return rows

    return {
        'storno_without_original': lambda rows: [r for r in rows if r['id'] != original['id']],
        'original_without_storno': lambda rows: [r for r in rows if r['id'] != storno['id']],
        'two_stornos_for_one_original': lambda rows: rows + [
            {**next(r for r in rows if r['id'] == storno['id']), 'id': str(uuid.uuid4())}],
        'pointer_to_another_reversal': lambda rows: edit(rows, **{original['id']: {'reversed_by_id': second_storno['id']}}),
        'pointer_to_an_unrelated_payment': lambda rows: edit(rows, **{original['id']: {'reversed_by_id': open_id}}),
        'cycle_between_unreversed_payments': lambda rows: edit(rows, **{
            open_id: {'reversed_by_id': second_original['id']}, second_original['id']: {'reversed_by_id': open_id}}),
        'cycle_between_stornos': lambda rows: edit(rows, **{
            storno['id']: {'reverses_id': second_storno['id']}, second_storno['id']: {'reverses_id': storno['id']}}),
        'storno_reversed_again': lambda rows: edit(rows, **{storno['id']: {'reversed_by_id': second_storno['id']}}),
        'payment_reversing_itself': lambda rows: edit(rows, **{
            open_id: {'reverses_id': open_id, 'reversed_by_id': open_id}}),
        'original_not_booked': lambda rows: edit(rows, **{original['id']: {'status': 'draft'}}),
        # A Storno is the application's copy of its original with the opposite direction.
        'storno_amount_changed': lambda rows: edit(rows, **{storno['id']: {'amount': '1.00'}}),
        'storno_direction_not_opposite': lambda rows: edit(rows, **{storno['id']: {'direction': 'IN'}}),
        'storno_period_month_changed': lambda rows: edit(rows, **{storno['id']: {'period_month': 4}}),
        'storno_payment_type_changed': lambda rows: edit(rows, **{storno['id']: {'payment_type': 'NK_VORAUSZAHLUNG'}}),
        'original_value_date_changed': lambda rows: edit(rows, **{original['id']: {'value_date': '2026-03-16'}}),
        'storno_reserve_link_added': lambda rows: edit(rows, **{storno['id']: {'reserve_cost_entry_id': str(uuid.uuid4())}}),
    }[case]


FORGED_CHAINS = ['storno_without_original', 'original_without_storno', 'two_stornos_for_one_original',
                 'pointer_to_another_reversal', 'pointer_to_an_unrelated_payment', 'cycle_between_unreversed_payments',
                 'cycle_between_stornos', 'storno_reversed_again', 'payment_reversing_itself', 'original_not_booked',
                 'storno_amount_changed', 'storno_direction_not_opposite', 'storno_period_month_changed',
                 'storno_payment_type_changed', 'original_value_date_changed', 'storno_reserve_link_added']


@pytest.mark.parametrize('case', FORGED_CHAINS)
async def test_import_refuses_a_forged_reversal_chain_and_writes_nothing(
    rent_world, import_target, rent_db, export_store, payment_clock, case,
):
    async with api_client(rent_world) as api:
        pairs, open_id = await reversed_payment_world(api, rent_world, payment_clock, rebooked_reversal=True)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    forged = archive_with_payments(unpack(archive.content), forge(case, pairs, open_id))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', forged)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail']['code'] == 'IMPORT_PAYMENT_REVERSAL_CHAIN'
    assert answer.json()['detail']['entity'] == 'payment' and answer.json()['detail']['count'] >= 1
    for table in ('payment', 'property', 'bank_account'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.parametrize('order', ['storno_first', 'original_first'])
async def test_import_restores_a_reversal_pair_in_whichever_order_the_archive_lists_it(
    rent_world, import_target, rent_db, export_store, payment_clock, order,
):
    """The pair names itself both ways: the import inserts the original, then its Storno, then sets the link."""
    async with api_client(rent_world) as api:
        pairs, _ = await reversed_payment_world(api, rent_world, payment_clock, rebooked_reversal=True)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    stornos = {storno['id'] for _, storno in pairs}
    listed = archive_with_payments(unpack(archive.content), lambda rows: sorted(
        rows, key=lambda row: (row['id'] in stornos) if order == 'original_first' else (row['id'] not in stornos)))
    position = [json.loads(line)['id'] for line in unpack(listed)['entities/payment.jsonl'].splitlines()]
    for original, storno in pairs:
        assert (position.index(storno['id']) < position.index(original['id'])) == (order == 'storno_first')
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('listed.tar.gz', listed)})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']['payment']
        restored = await payment_rows(rent_db, [mapping[p['id']] for pair in pairs for p in pair])
        for original, storno in pairs:
            assert restored[mapping[original['id']]]['reversed_by_id'] == mapping[storno['id']]
            assert restored[mapping[storno['id']]]['reverses_id'] == mapping[original['id']]
    await rent_db.rollback()


async def test_import_refuses_a_reversal_pair_of_another_organization_and_writes_nothing(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    async with api_client(rent_world) as api:
        pairs, _ = await reversed_payment_world(api, rent_world, payment_clock)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    foreign = str(rent_world['foreign_org'])
    forged = archive_with_payments(unpack(archive.content), lambda rows: [
        {**row, 'organization_id': foreign} if row['id'] == pairs[0][1]['id'] else row for row in rows])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('foreign.tar.gz', forged)})
    assert answer.status_code == 422, answer.text
    for table in ('payment', 'property'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_import_keeps_the_owner_account_of_a_reversed_special_payment(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    owner, person = uuid.uuid4(), uuid.uuid4()
    async with api_client(rent_world) as api:
        weg = await api.post('/api/properties', json={'name': 'Owner reversal WEG', 'management_type': 'WEG'})
        assert weg.status_code == 201, weg.text
        prop = weg.json()['id']
        await rent_db.execute(text("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Olga','Owner')"),
                              {'person': person, 'org': rent_world['org']})
        await rent_db.execute(text("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)"),
                              {'owner': owner, 'org': rent_world['org'], 'person': person})
        await rent_db.commit()
        unit = await api.post('/api/units', json={'property_id': prop, 'number': '1', 'usage_type': 'WOHNUNG', 'area': '70'})
        assert unit.status_code == 201, unit.text
        unit = unit.json()['id']
        held = await api.post('/api/ownership', json={'unit_id': unit, 'owner_profile_id': str(owner), 'valid_from': '2020-01-01'})
        assert held.status_code == 201, held.text
        bank = await api.post('/api/bank-accounts', json={'property_id': prop, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG bank'})
        assert bank.status_code == 201, bank.text
        body = {'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '400.00', 'value_date': '2026-03-10',
                'payment_type': 'SONDERZAHLUNG', 'owner_profile_id': str(owner), 'period_year': 2026, 'period_month': 3}
        pair = await book_then_reverse(api, body, payment_clock, booked_on='2026-03-11T09:00:00', reversed_on='2026-04-02T09:00:00')
        payment_clock('2026-04-03T09:00:00')
        kept = await api.post('/api/payments', json={**body, 'amount': '250.00', 'value_date': '2026-04-03'})
        assert kept.status_code == 201, kept.text
        assert (await api.post(f"/api/payments/{kept.json()['id']}/book")).status_code == 200
        window = {'period_start': '2026-01-01', 'period_end': '2026-12-31'}
        statement = await api.get(f'/api/payments/mietkonto/unit/{unit}', params=window)
        assert statement.status_code == 200, statement.text
        before = {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')}
        assert before['ist_total'] == '250.00'
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('owner.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        statement = await api.get(f"/api/payments/mietkonto/unit/{ids['unit'][unit]}", params=window)
        assert statement.status_code == 200, statement.text
        assert {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')} == before
        restored = await payment_rows(rent_db, [ids['payment'][p['id']] for p in pair])
        assert restored[ids['payment'][pair[0]['id']]]['reversed_by_id'] == ids['payment'][pair[1]['id']]
    await rent_db.rollback()


async def unit_payment_world(api, rent_db, world, payment_clock):
    """A WEG with two units of one owner, a Hausgeld payment for the flat that is reversed, and one for the Stellplatz."""
    weg = await api.post('/api/properties', json={'name': 'Unit payment WEG', 'management_type': 'WEG'})
    assert weg.status_code == 201, weg.text
    units = {}
    for number in ('1', 'S'):
        created = await api.post('/api/units', json={'property_id': weg.json()['id'], 'number': number,
                                                      'usage_type': 'WOHNUNG', 'area': '100'})
        assert created.status_code == 201, created.text
        units[number] = created.json()['id']
    owner, person = uuid.uuid4(), uuid.uuid4()
    await rent_db.execute(text("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Olga','Owner')"),
                          {'person': person, 'org': world['org']})
    await rent_db.execute(text("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)"),
                          {'owner': owner, 'org': world['org'], 'person': person})
    await rent_db.commit()
    for unit in units.values():
        ownership = await api.post('/api/ownership', json={'unit_id': unit, 'owner_profile_id': str(owner), 'valid_from': '2020-01-01'})
        assert ownership.status_code == 201, ownership.text
    bank = await api.post('/api/bank-accounts', json={'property_id': weg.json()['id'], 'account_type': 'LAUFEND',
                                                      'iban': 'DE89370400440532013000', 'label': 'Unit payment bank'})
    assert bank.status_code == 201, bank.text
    body = {'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '40.00', 'value_date': '2026-03-02',
            'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': str(owner), 'period_year': 2026, 'period_month': 3}
    pair = await book_then_reverse(api, {**body, 'unit_id': units['1']}, payment_clock,
                                   booked_on='2026-03-03T09:00:00', reversed_on='2026-04-02T09:00:00')
    payment_clock('2026-04-03T09:00:00')
    kept = await api.post('/api/payments', json={**body, 'amount': '20.00', 'unit_id': units['S']})
    assert kept.status_code == 201, kept.text
    assert (await api.post(f"/api/payments/{kept.json()['id']}/book")).status_code == 200
    return units, pair, kept.json()['id']


async def test_import_restores_the_unit_a_payment_names_with_its_storno(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    async with api_client(rent_world) as api:
        units, pair, kept = await unit_payment_world(api, rent_db, rent_world, payment_clock)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    named = {row['id']: row['unit_id'] for row in map(json.loads, unpack(archive.content)['entities/payment.jsonl'].splitlines())
             if row['payment_type'] == 'HAUSGELD_VORSCHUSS'}
    # The archive carries the column: the original and its Storno name the flat, the other payment the Stellplatz.
    assert named == {pair[0]['id']: units['1'], pair[1]['id']: units['1'], kept: units['S']}
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('units.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        rows = (await rent_db.execute(text('''SELECT p.id::text,p.unit_id::text,u.organization_id FROM payment p
            JOIN unit u ON u.id=p.unit_id AND u.organization_id=p.organization_id
            WHERE p.id=ANY(CAST(:ids AS uuid[]))'''), {'ids': [ids['payment'][i] for i in named]})).all()
        assert {identifier: unit for identifier, unit, _ in rows} == {
            ids['payment'][identifier]: ids['unit'][unit] for identifier, unit in named.items()}
        # The units the payments name are the imported ones, in the importing organization.
        assert {organization for *_, organization in rows} == {import_target['org']}
    await rent_db.rollback()


async def test_import_refuses_a_reversal_pair_whose_units_differ_and_writes_nothing(
    rent_world, import_target, rent_db, export_store, payment_clock,
):
    async with api_client(rent_world) as api:
        units, pair, _ = await unit_payment_world(api, rent_db, rent_world, payment_clock)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    forged = archive_with_payments(unpack(archive.content), lambda rows: [
        {**row, 'unit_id': units['S']} if row['id'] == pair[1]['id'] else row for row in rows])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', forged)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail']['code'] == 'IMPORT_PAYMENT_REVERSAL_CHAIN'
    for table in ('payment', 'property', 'unit'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.no_db
@pytest.mark.parametrize('original_unit, storno_unit, accepted', [
    (None, None, True), ('u1', 'u1', True), ('u1', None, False), (None, 'u1', False), ('u1', 'u2', False)])
def test_a_storno_names_the_unit_of_its_original_in_an_archived_pair(original_unit, storno_unit, accepted):
    from fastapi import HTTPException
    from app.services.organization_import_service import payment_reversal_pairs
    common = {'status': 'booked', 'amount': '10.00', 'value_date': '2026-03-15', 'payment_type': 'HAUSGELD_VORSCHUSS'}
    rows = [{**common, 'id': 'o', 'direction': 'IN', 'reverses_id': None, 'reversed_by_id': 's', 'unit_id': original_unit},
            {**common, 'id': 's', 'direction': 'OUT', 'reverses_id': 'o', 'reversed_by_id': None, 'unit_id': storno_unit}]
    if accepted:
        assert payment_reversal_pairs(rows) == {'s': 'o'}
    else:
        with pytest.raises(HTTPException) as refusal:
            payment_reversal_pairs(rows)
        assert refusal.value.status_code == 422 and refusal.value.detail['code'] == 'IMPORT_PAYMENT_REVERSAL_CHAIN'


UNIT_NOT_ALLOWED = 'Für diesen Zahlungstyp kann keine Einheit angegeben werden.'
UNIT_WRONG_PROPERTY = 'Die Einheit gehört nicht zum Objekt dieser Zahlung.'
UNIT_NOT_OWNED = 'Der Zahler war nie Eigentümer dieser Einheit.'
UNIT_REFUSED = 'IMPORT_PAYMENT_UNIT_REFUSED'
NOTHING_CHANGED = 'Der Import wurde nicht ausgeführt; es wurde nichts geändert.'


def unit_archive(*payments):
    """An archive in memory (#1154): units 1 and 2 of property p1 and unit 3 of p2.

    o1 held unit 1 until 2023 (a seller), holds unit 2 from 2030 (not yet) and has only a corrected row of unit 3;
    o2 and o3 own unit 2 together. A payment is an owner's Hausgeld payment of o1 for p1 and unit 1 unless it says otherwise."""
    history = [('o1', 'u1', '2015-01-01', '2023-01-01', None), ('o1', 'u2', '2030-01-01', None, None),
               ('o2', 'u2', '2020-01-01', None, None), ('o3', 'u2', '2020-01-01', None, None),
               ('o1', 'u3', '2015-01-01', None, '2024-05-01T10:00:00+00:00')]
    return {'unit': [{'id': 'u1', 'property_id': 'p1'}, {'id': 'u2', 'property_id': 'p1'}, {'id': 'u3', 'property_id': 'p2'}],
            'ownership_history': [{'id': f'h{n}', 'owner_profile_id': owner, 'unit_id': unit, 'valid_from': valid_from,
                                   'valid_to': valid_to, 'corrected_at': corrected}
                                  for n, (owner, unit, valid_from, valid_to, corrected) in enumerate(history)],
            'payment': [{'id': f'pay{n}', 'status': 'booked', 'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': 'o1',
                         'property_id': 'p1', 'unit_id': 'u1', 'value_date': '2026-03-02', **payment}
                        for n, payment in enumerate(payments, 1)]}


@pytest.mark.no_db
@pytest.mark.parametrize('payment', [
    {},  # a seller whose row ended before the value date
    {'unit_id': 'u2'},  # a row that starts after the value date: any time counts, no date decides
    {'owner_profile_id': 'o2', 'unit_id': 'u2'}, {'owner_profile_id': 'o3', 'unit_id': 'u2'},  # co-owners of one unit
    {'unit_id': None, 'owner_profile_id': 'o9'},  # no unit stated is not a wrong unit
    {'unit_id': None, 'payment_type': 'KALTMIETE', 'owner_profile_id': None},
    {'payment_type': 'NACHZAHLUNG'}, {'payment_type': 'RUECKLAGENANTEIL'}, {'payment_type': 'SONDERZAHLUNG', 'status': 'draft'},
    {'direction': 'OUT', 'reverses_id': 'pay1'},  # the Storno of a sound payment
])
def test_an_archived_payment_whose_unit_fits_its_payer_is_accepted(payment):
    from app.services.organization_import_service import refuse_payment_units
    entities = unit_archive(payment)
    refuse_payment_units(entities)
    # An archive of an earlier release has no `unit_id` column on its payments, and no payment at all is no refusal either.
    refuse_payment_units({**entities, 'payment': [{key: value for key, value in row.items() if key != 'unit_id'}
                                                  for row in entities['payment']]})
    refuse_payment_units({key: value for key, value in entities.items() if key != 'payment'})


@pytest.mark.no_db
@pytest.mark.parametrize('payment, reason', [
    ({'owner_profile_id': 'o2'}, UNIT_NOT_OWNED),  # o2 never held unit 1
    ({'owner_profile_id': 'o1', 'unit_id': 'u3', 'property_id': 'p2'}, UNIT_NOT_OWNED),  # only a corrected row of unit 3
    ({'unit_id': 'u2', 'status': 'draft', 'owner_profile_id': 'o4'}, UNIT_NOT_OWNED),  # a draft is checked like a booked row
    ({'payment_type': 'KALTMIETE', 'owner_profile_id': None, 'tenant_profile_id': 't1'}, UNIT_NOT_ALLOWED),
    ({'payment_type': 'RUECKLAGENENTNAHME', 'owner_profile_id': None, 'direction': 'OUT'}, UNIT_NOT_ALLOWED),
    ({'payment_type': 'NACHZAHLUNG', 'owner_profile_id': None, 'tenant_profile_id': 't1'}, UNIT_NOT_ALLOWED),
    ({'property_id': 'p2'}, UNIT_WRONG_PROPERTY),  # a payment of property p2 names a unit of p1
    ({'unit_id': 'u9'}, UNIT_WRONG_PROPERTY),  # (the composite key reports a unit that is not in the archive first)
])
def test_an_archived_payment_whose_unit_does_not_fit_is_refused_naming_the_row(payment, reason):
    from fastapi import HTTPException
    from app.services.organization_import_service import refuse_payment_units
    with pytest.raises(HTTPException) as refusal:
        refuse_payment_units(unit_archive({}, payment, {'owner_profile_id': 'o1', 'unit_id': None}))
    assert refusal.value.status_code == 422
    assert refusal.value.detail == {
        'message': f'Eine Zahlung im Archiv nennt eine Einheit, die nicht zu ihr passt. {reason} {NOTHING_CHANGED}',
        'code': UNIT_REFUSED, 'entity': 'payment', 'source_ids': ['pay2'], 'count': 1}


@pytest.mark.no_db
def test_every_archived_payment_with_the_first_reason_is_named_and_a_storno_is_checked_like_its_original():
    from fastapi import HTTPException
    from app.services.organization_import_service import refuse_payment_units
    entities = unit_archive(
        {}, {'payment_type': 'KALTMIETE', 'owner_profile_id': None}, {'owner_profile_id': 'o3'},
        {'owner_profile_id': 'o2', 'reversed_by_id': 'pay5'},
        {'owner_profile_id': 'o2', 'direction': 'OUT', 'reverses_id': 'pay4'})
    with pytest.raises(HTTPException) as refusal:
        refuse_payment_units(entities)
    # The first reason by code is `payment_unit_not_allowed`: only its row is named, not the three that never owned the unit.
    assert refusal.value.detail == {
        'message': f'Eine Zahlung im Archiv nennt eine Einheit, die nicht zu ihr passt. {UNIT_NOT_ALLOWED} {NOTHING_CHANGED}',
        'code': UNIT_REFUSED, 'entity': 'payment', 'source_ids': ['pay2'], 'count': 1}
    del entities['payment'][1]
    with pytest.raises(HTTPException) as refusal:
        refuse_payment_units(entities)
    assert refusal.value.detail == {
        'message': f'3 Zahlungen im Archiv nennen eine Einheit, die nicht zu ihnen passt. {UNIT_NOT_OWNED} {NOTHING_CHANGED}',
        'code': UNIT_REFUSED, 'entity': 'payment', 'source_ids': ['pay3', 'pay4', 'pay5'], 'count': 3}


def archive_with_entity_rows(files, entity, change):
    """The archive with the rows of one entity rewritten by `change(rows)`; hashes and counts follow."""
    rows = change([json.loads(line) for line in files[f'entities/{entity}.jsonl'].splitlines()])
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts'][entity] = len(rows)
    return repack({**files, f'entities/{entity}.jsonl': b''.join(json.dumps(row).encode() + b'\n' for row in rows),
                   'manifest.json': json.dumps(manifest).encode()})


@pytest.mark.parametrize('forgery, reason', [('payer', UNIT_NOT_OWNED), ('type', UNIT_NOT_ALLOWED)])
async def test_import_refuses_a_payment_whose_unit_does_not_fit_and_writes_nothing(
    rent_world, import_target, rent_db, export_store, payment_clock, forgery, reason,
):
    """The Stellplatz payment of the archive is forged; the reversed pair for the flat beside it is sound and not imported."""
    async with api_client(rent_world) as api:
        units, pair, kept = await unit_payment_world(api, rent_db, rent_world, payment_clock)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    if forgery == 'payer':
        # The payer's only entry of the Stellplatz was corrected: it never counts, so she never held it.
        forged = archive_with_entity_rows(files, 'ownership_history', lambda rows: [
            {**row, 'corrected_at': '2026-01-01T00:00:00+00:00'} if row['unit_id'] == units['S'] else row for row in rows])
    else:
        forged = archive_with_payments(files, lambda rows: [
            {**row, 'payment_type': 'KALTMIETE'} if row['id'] == kept else row for row in rows])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', forged)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail'] == {
        'message': f'Eine Zahlung im Archiv nennt eine Einheit, die nicht zu ihr passt. {reason} {NOTHING_CHANGED}',
        'code': UNIT_REFUSED, 'entity': 'payment', 'source_ids': [kept], 'count': 1}
    for table in ('payment', 'property', 'unit', 'ownership_history', 'owner_profile'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.parametrize('ambiguous', [False, True])
@pytest.mark.parametrize('database_error', [False, True])
async def test_import_refuses_when_the_storno_link_cannot_be_restored_and_writes_nothing(
    rent_world, import_target, rent_db, export_store, payment_clock, monkeypatch, database_error, ambiguous,
):
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import AsyncSession

    async with api_client(rent_world) as api:
        pairs, open_id = await reversed_payment_world(api, rent_world, payment_clock)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    original, storno = pairs[0]
    source_id = original['id']
    content = archive.content
    if ambiguous:
        # A separate, unlinked payment has a different spelling of the refused operation's source ID.
        def ambiguous_payments(rows):
            by_id = {row['id']: row for row in rows}
            return [by_id[original['id']], by_id[storno['id']], by_id[open_id],
                    {**by_id[open_id], 'id': another_uuid_spelling(source_id)}]

        content = archive_with_entity_rows(unpack(content), 'payment', ambiguous_payments)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    execute = AsyncSession.execute

    class RefusedWrite(Exception):
        sqlstate = '23514'

    class NoRow:
        rowcount = 0

    async def refused_link(self, statement, *args, **kwargs):
        if 'SET reversed_by_id' not in str(statement):
            return await execute(self, statement, *args, **kwargs)
        if database_error:
            raise DBAPIError(str(statement), None, RefusedWrite('Private database diagnostic'))
        return NoRow()

    monkeypatch.setattr(AsyncSession, 'execute', refused_link)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('unlinked.tar.gz', content)})
    monkeypatch.undo()
    assert answer.status_code == 422, answer.text
    expected = {
        'message': 'Die Stornoverknüpfung konnte nicht wiederhergestellt werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL' if database_error else 'IMPORT_PAYMENT_REVERSAL_CHAIN'}
    if not ambiguous:
        expected.update(entity='payment', source_ids=[source_id], count=1)
    assert answer.json()['detail'] == expected
    assert await rent_db.scalar(text('SELECT count(*) FROM payment WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.no_db
@pytest.mark.parametrize('original_mandate, storno_mandate, accepted', [
    (None, None, True), ('m1', 'm1', True),
    (None, 'm1', True),  # classified into a scope after the original was booked
    ('m1', None, False), ('m1', 'm2', False)])
def test_a_storno_may_gain_the_mandate_of_a_later_account_scope_but_never_change_it(original_mandate, storno_mandate, accepted):
    from fastapi import HTTPException
    from app.services.organization_import_service import payment_reversal_pairs
    common = {'status': 'booked', 'amount': '10.00', 'value_date': '2026-03-15', 'payment_type': 'KALTMIETE'}
    rows = [{**common, 'id': 'o', 'direction': 'IN', 'reverses_id': None, 'reversed_by_id': 's',
             'management_mandate_id': original_mandate},
            {**common, 'id': 's', 'direction': 'OUT', 'reverses_id': 'o', 'reversed_by_id': None,
             'management_mandate_id': storno_mandate}]
    if accepted:
        assert payment_reversal_pairs(rows) == {'s': 'o'}
    else:
        with pytest.raises(HTTPException) as refusal:
            payment_reversal_pairs(rows)
        assert refusal.value.status_code == 422 and refusal.value.detail['code'] == 'IMPORT_PAYMENT_REVERSAL_CHAIN'


PROPERTY_FORM = {'federal_state': None, 'construction_year': None, 'total_area': None, 'name': 'Probehaus',
                 'street': 'Probeweg 1', 'zip_code': '12345', 'city': 'Teststadt',
                 'management_type': 'MIET', 'fiscal_year_start_month': 1}


async def rented_form_property(api, world, payment_clock, key):
    """What a user does: "+ Neues Objekt" (the form always sends an Idempotency-Key),
    a Wohnung, a Mietvertrag, a Bankkonto and a booked payment of 700,00 EUR on 15.03.2026."""
    created = await api.post('/api/properties', headers={'Idempotency-Key': key}, json=PROPERTY_FORM)
    assert created.status_code == 201, created.text
    property_id = created.json()['id']
    unit = await api.post('/api/units', json={'property_id': property_id, 'number': 'W1', 'usage_type': 'WOHNUNG', 'area': '60,25'})
    assert unit.status_code == 201, unit.text
    lease = await api.post('/api/leases', json={'unit_id': unit.json()['id'], 'tenant_profile_id': str(world['tenant']),
        'valid_from': '2026-01-01', 'base_rent': '700.00', 'advance_payment': '0.00'})
    assert lease.status_code == 201, lease.text
    bank = await api.post('/api/bank-accounts', json={'property_id': property_id, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Probehaus Konto'})
    assert bank.status_code == 201, bank.text
    payment_clock('2026-06-01T09:00:00')
    payment = await api.post('/api/payments', json={
        'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '700.00', 'value_date': '2026-03-15',
        'payment_type': 'KALTMIETE', 'tenant_profile_id': str(world['tenant']),
        'lease_agreement_id': lease.json()['id'], 'period_year': 2026, 'period_month': 3})
    assert payment.status_code == 201, payment.text
    assert (await api.post(f"/api/payments/{payment.json()['id']}/book")).status_code == 200
    return property_id, unit.json()['id'], payment.json()['id']


@pytest.mark.parametrize('restore', ['beside_the_living_source', 'source_deleted_other_address', 'source_deleted_same_address'])
async def test_import_restores_an_organization_whose_property_was_created_with_an_idempotency_key(
    rent_world, import_target, rent_db, export_store, payment_clock, restore,
):
    """The property, its Wohnung and the booked payment come back, and so does the creation
    receipt, with the account the archived administrator maps to as its actor (#750)."""
    key = str(uuid.uuid4())
    async with api_client(rent_world) as api:
        property_id, unit_id, payment_id = await rented_form_property(api, rent_world, payment_clock, key)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    assert len(unpack(archive.content)['entities/property_creation_receipt.jsonl'].splitlines()) == 1
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    elif restore == 'source_deleted_other_address':
        await rent_db.execute(text("""UPDATE "user" SET email=id::text||'@deleted.invalid' WHERE organization_id=:org"""),
                              {'org': rent_world['org']})
        await rent_db.commit()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('form-property.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
        properties = {row['id']: row for row in (await api.get('/api/properties')).json()}
        restored = properties[mapping['property'][property_id]]
        assert {k: restored[k] for k in ('name', 'street', 'zip_code', 'city', 'management_type')} == {
            k: PROPERTY_FORM[k] for k in ('name', 'street', 'zip_code', 'city', 'management_type')}
        units = (await api.get('/api/units')).json()
        assert [(u['id'], u['property_id'], u['number']) for u in units if u['property_id'] == restored['id']] == [
            (mapping['unit'][unit_id], restored['id'], 'W1')]
        payments = {row['id']: row for row in (await api.get('/api/payments')).json()}
        paid = payments[mapping['payment'][payment_id]]
        assert (paid['amount'], paid['value_date'], paid['status'], paid['payment_type']) == ('700.00', '2026-03-15', 'booked', 'KALTMIETE')
    # The receipt of the source is restored for the property it names, with the importing administrator as actor where
    # they carry the archived address and the archived administrator's placeholder otherwise.
    actor = mapping['user'][str(rent_world['admin'])]
    assert (actor == str(import_target['admin'])) == (restore == 'source_deleted_same_address')
    receipts = (await rent_db.execute(text('SELECT actor_user_id::text,property_id::text FROM property_creation_receipt '
                                           'WHERE organization_id=:org'), import_target)).all()
    assert [tuple(row) for row in receipts] == [(actor, mapping['property'][property_id])]
    if restore == 'beside_the_living_source':
        # The source still answers a repeated creation as before: same key, same body, same property.
        async with api_client(rent_world) as api:
            again = await api.post('/api/properties', headers={'Idempotency-Key': key}, json=PROPERTY_FORM)
            assert (again.status_code, again.json()['id']) == (201, property_id)
            changed = await api.post('/api/properties', headers={'Idempotency-Key': key}, json={**PROPERTY_FORM, 'name': 'Anderes Haus'})
            assert changed.status_code == 409, changed.text
        assert await rent_db.scalar(text('SELECT count(*) FROM property_creation_receipt WHERE organization_id=:org'), rent_world) == 1
    await rent_db.rollback()


@pytest.mark.parametrize('restore', ['beside_the_living_source', 'source_deleted_same_address'])
async def test_import_restores_an_organization_whose_master_data_came_from_the_csv_import(
    rent_world, import_target, rent_db, export_store, restore,
):
    """The master data of a CSV master-data import comes back equal, and so do the batch of
    the import and the receipt of the property it created (#750)."""
    from tests.test_master_import import apply, body, inventory, preview
    request_id = uuid.uuid4()
    async with api_client(rent_world) as api:
        value = body()
        projected = await preview(api, value)
        applied = await apply(api, value, projected, request_id)
        assert applied.status_code == 201, applied.text
        before = await inventory(api)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    assert len(files['entities/master_import_batch.jsonl'].splitlines()) == 1
    assert len(files['entities/property_creation_receipt.jsonl'].splitlines()) == 1
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('csv-master-data.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        after = await inventory(api)
    expected = {
        'properties': [{**row, 'id': ids['property'][row['id']]} for row in before['properties']],
        'units': [{**row, 'id': ids['unit'][row['id']], 'property_id': ids['property'][row['property_id']]}
                  for row in before['units']],
        'persons': [{**row, 'id': ids['person'][row['id']]} for row in before['persons']],
    }
    assert {kind: sorted(rows, key=lambda row: row['id']) for kind, rows in expected.items()} == after
    assert [row['name'] for row in after['properties']].count('T51 CSV Objekt') == 1
    for table in ('master_import_batch', 'property_creation_receipt'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 1
    if restore == 'beside_the_living_source':
        # The source still answers a repeated request as before: same key and CSV, the stored result.
        async with api_client(rent_world) as api:
            again = await apply(api, value, projected, request_id)
            assert again.status_code == 201 and again.json() == applied.json(), again.text
        assert await rent_db.scalar(text('SELECT count(*) FROM master_import_batch WHERE organization_id=:org'), rent_world) == 1
    await rent_db.rollback()


@pytest.mark.parametrize('entity, key_form', [
    ('property_creation_receipt', 'valid'), ('master_import_batch', 'valid'),
    ('property_creation_receipt', 'missing'), ('property_creation_receipt', 'malformed'),
])
async def test_import_names_the_archived_request_key_of_a_refused_receipt(
    rent_world, import_target, export_store, entity, key_form,
):
    from tests.test_master_import import apply, body, preview

    async with api_client(rent_world) as api:
        value = body()
        projected = await preview(api, value)
        applied = await apply(api, value, projected, uuid.uuid4())
        assert applied.status_code == 201, applied.text
    files = unpack(await exported(rent_world))
    receipt = json.loads(files[f'entities/{entity}.jsonl'])
    request_key = {'valid': receipt['request_key'], 'missing': None, 'malformed': '0x' + 'a' * 30}[key_form]
    broken = archive_with_entity_rows(files, entity, lambda rows: [
        {**rows[0], 'request_digest': 'invalid', 'request_key': request_key}])
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
    assert refused.status_code == 422, refused.text
    expected = {
        'message': 'Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL'}
    if key_form == 'valid':
        expected.update(entity=entity, source_ids=[request_key], count=1)
    assert refused.json()['detail'] == expected


@pytest.mark.parametrize('entity, duplicate_actor', [
    ('property_creation_receipt', False), ('master_import_batch', False), ('property_creation_receipt', True),
])
async def test_import_distinguishes_receipts_of_two_actors_with_the_same_request_key(
    rent_world, import_target, export_store, entity, duplicate_actor,
):
    from tests.test_master_import import apply, body, example_rows, preview

    request_id = uuid.uuid4()
    for actor in ('admin', 'clerk'):
        async with api_client(rent_world, actor) as api:
            value = body([{**example_rows()[0], 'name': f'Synthetic property from {actor}'}])
            applied = await apply(api, value, await preview(api, value), request_id)
            assert applied.status_code == 201, applied.text
    archive = await exported(rent_world)
    files = unpack(archive)
    receipts = [json.loads(line) for line in files[f'entities/{entity}.jsonl'].splitlines()]
    admin, clerk = (str(rent_world[actor]) for actor in ('admin', 'clerk'))
    key = str(request_id if entity == 'master_import_batch' else uuid.uuid5(request_id, 'property:P1'))
    assert {(row['actor_user_id'], row['request_key']) for row in receipts} == {(admin, key), (clerk, key)}

    def broken_receipts(rows):
        broken = [{**row, 'request_digest': 'invalid'} if row['actor_user_id'] == clerk else row for row in rows]
        if duplicate_actor:
            broken.append(next(row for row in rows if row['actor_user_id'] == clerk))
        return broken

    broken = archive_with_entity_rows(files, entity, broken_receipts)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
    assert refused.status_code == 422, refused.text
    expected = {
        'message': 'Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.',
        'code': 'IMPORT_INTEGRITY_REFUSAL'}
    if not duplicate_actor:
        expected.update(entity=entity, source_ids=[f'{clerk} / {key}'], count=1)
    assert refused.json()['detail'] == expected
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('corrected.tar.gz', archive)})
    assert restored.status_code == 200, restored.text
    assert restored.json()['row_counts'][entity] == 2


async def test_import_refuses_a_csv_batch_that_names_a_missing_record_and_writes_nothing(
    rent_world, import_target, rent_db, export_store,
):
    from tests.test_master_import import apply, body, preview

    async with api_client(rent_world) as api:
        value = body()
        applied = await apply(api, value, await preview(api, value))
        assert applied.status_code == 201, applied.text
    files = unpack(await exported(rent_world))
    member = 'entities/master_import_batch.jsonl'
    batch = json.loads(files[member])
    named = batch['result']['rows'][0]
    named['id'] = str(uuid.uuid4())
    files[member] = json.dumps(batch).encode() + b'\n'
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail']['missing_dependencies'] == [
        {'entity': named['kind'], 'source_ids': [named['id']], 'count': 1},
    ]
    assert await rent_db.scalar(text("SELECT name FROM organization WHERE id=:org"), import_target) == 'Empty target'
    assert await rent_db.scalar(text("SELECT count(*) FROM master_import_batch WHERE organization_id=:org"), import_target) == 0
    assert await rent_db.scalar(text("SELECT count(*) FROM audit_event WHERE organization_id=:org"), import_target) == 0
    await rent_db.rollback()


@pytest.mark.no_db
def test_a_csv_batch_row_keeps_its_key_while_its_id_follows_the_renewed_record():
    """Only the `id` of a batch row is a reference; the `key` is CSV text, also where it spells a renewed identifier (#1366)."""
    from app.services.organization_import_service import remap, remap_row
    record, request = str(uuid.uuid4()), str(uuid.uuid4())
    renewed = {record: str(uuid.uuid4()), request: str(uuid.uuid4())}
    rows = [{'line': 2, 'kind': 'person', 'key': 'C1', 'id': record},
            {'line': 3, 'kind': 'person', 'key': record, 'id': str(uuid.uuid4())},
            {'line': 4, 'kind': 'unit', 'key': request, 'id': record}]
    batch = {'request_key': request, 'request_digest': 'a' * 64, 'result': {'rows': rows, 'counts': {'persons': 2, 'units': 1}}}
    restored = remap_row('master_import_batch', batch, renewed)
    assert restored['request_key'] == renewed[request]
    assert [(row['line'], row['kind'], row['key']) for row in restored['result']['rows']] == [
        (2, 'person', 'C1'), (3, 'person', record), (4, 'unit', request)]
    assert [row['id'] for row in restored['result']['rows']] == [renewed[record], rows[1]['id'], renewed[record]]
    assert restored['result']['counts'] == batch['result']['counts']
    assert rows[1]['key'] == record  # the archived row is not changed
    # Every other row, receipts included, is remapped as before.
    assert remap_row('property_creation_receipt', batch, renewed) == remap(batch, renewed)


async def test_import_keeps_a_csv_record_key_that_spells_a_renewed_identifier(
    rent_world, import_target, rent_db, export_store,
):
    """The `key` of a row of a CSV import batch is the clerk's own text, evidence of what was imported; only the `id` beside
    it is a reference (#1366). A key that spells an identifier the restore renews comes back as typed, and each `id` follows
    its record: the keys here are the request key of their own batch, the request key of the receipt of the property it made,
    and the ids the records of an earlier import got, which the living source still holds and so the restore renews."""
    from tests.test_master_import import apply, body, preview
    receipt_retains = 'Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag fest. Er kann deshalb nicht gelöscht werden.'
    first, second = uuid.uuid4(), uuid.uuid4()
    first_keys = ['P1', str(first), str(uuid.uuid5(first, 'property:P1'))]
    first_rows = [
        {'kind': 'property', 'key': first_keys[0], 'name': 'T1366 CSV Objekt', 'street': 'CSV-Weg 1', 'zip_code': '12345',
         'city': 'Teststadt', 'management_type': 'MIET'},
        {'kind': 'unit', 'key': first_keys[1], 'property_key': 'P1', 'number': '1', 'usage_type': 'WOHNUNG'},
        {'kind': 'person', 'key': first_keys[2], 'last_name': 'Synthetic'},
    ]
    async with api_client(rent_world) as api:
        value = body(first_rows)
        applied = await apply(api, value, await preview(api, value), first)
        assert applied.status_code == 201, applied.text
        made = {row['kind']: row['id'] for row in applied.json()['rows']}
        # A later import types the ids of the records the first one made as the keys of its own records.
        second_rows = [{'kind': 'person', 'key': made[kind], 'last_name': f'Synthetic {kind}'}
                       for kind in ('property', 'unit', 'person')]
        value = body(second_rows)
        applied = await apply(api, value, await preview(api, value), second)
        assert applied.status_code == 201, applied.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    archived = {batch['request_digest']: batch for batch in
                (json.loads(line) for line in files['entities/master_import_batch.jsonl'].splitlines())}
    first_batch, second_batch = (next(batch for batch in archived.values() if batch['request_key'] == str(key))
                                 for key in (first, second))
    assert [row['key'] for row in first_batch['result']['rows']] == first_keys
    assert [row['key'] for row in second_batch['result']['rows']] == [made['property'], made['unit'], made['person']]

    # A key never stands for the record it spells: a batch row whose `id` the archive does not hold refuses the import,
    # whatever its key says, and nothing is written.
    stranger = str(uuid.uuid4())
    broken = archive_with_entity_rows(files, 'master_import_batch', lambda rows: [
        {**row, 'result': {**row['result'], 'rows': [{**row['result']['rows'][0], 'id': stranger}, *row['result']['rows'][1:]]}}
        if row['request_key'] == str(second) else row for row in rows])
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', broken)})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['missing_dependencies'] == [{'entity': 'person', 'source_ids': [stranger], 'count': 1}]
    org = {'org': import_target['org']}
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), org) == 'Empty target'
    for table in ('master_import_batch', 'property_creation_receipt', 'property', 'person', 'audit_event'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), org) == 0, table
    await rent_db.rollback()

    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('csv-keys.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        # The identifiers the keys spell are renewed: the receipt keys and the ids of the first import's records.
        assert all(ids[kind][made[kind]] != made[kind] for kind in ('property', 'unit', 'person'))
        restored = {row['request_digest']: row for row in (await rent_db.execute(text(
            'SELECT request_key::text AS request_key, request_digest, result FROM master_import_batch '
            'WHERE organization_id=:org'), org)).mappings()}
        assert set(restored) == set(archived)
        assert not {row['request_key'] for row in restored.values()} & {str(first), str(second)}
        for digest, batch in archived.items():
            # Every key as typed, each id the restored record, line, kind and counts as archived.
            assert restored[digest]['result'] == {**batch['result'], 'rows': [
                {**row, 'id': ids[row['kind']][row['id']]} for row in batch['result']['rows']]}
        assert [row['key'] for row in restored[first_batch['request_digest']]['result']['rows']] == first_keys
        assert [row['key'] for row in restored[second_batch['request_digest']]['result']['rows']] == [
            made['property'], made['unit'], made['person']]
        # The receipt is still read where it matters: the restored records, and only they, are the ones it retains.
        route = {'property': 'properties', 'unit': 'units', 'person': 'persons'}
        named = [(row['kind'], row['id']) for batch in restored.values() for row in batch['result']['rows']]
        assert len(named) == 6
        for kind, identity in named:
            assert (await api.get(f'/api/{route[kind]}/{identity}')).status_code == 200, (kind, identity)
            if kind != 'property':
                refusal = await api.delete(f'/api/{route[kind]}/{identity}')
                assert (refusal.status_code, refusal.json()['detail']) == (409, receipt_retains), (kind, identity)
    async with api_client(rent_world, foreign=True) as foreign:
        for kind, identity in named:
            assert (await foreign.get(f'/api/{route[kind]}/{identity}')).status_code == 404, (kind, identity)
    await rent_db.rollback()


# creator, assignee, linked to the property, title, due date, done: the administrator and the
# second user (clerk) of the source each make one task on the property and one without.
TASK_FORM_ROWS = (
    ('admin', 'admin', True, 'Dach prüfen', '2026-12-01', False),
    ('admin', 'clerk', False, 'Heizung warten lassen', '2027-01-15', True),
    ('clerk', 'clerk', True, 'Treppenhaus streichen', '2026-12-20', False),
    ('clerk', 'admin', False, 'Mieterliste prüfen', None, False),
)


async def tasks_from_the_task_form(world):
    """What the task form sends: title, note, due date, the assignee it pre-selects (the signed-in
    user, or another one chosen in the list) and the property or none; a done task is a later PATCH."""
    made = []
    for creator, assignee, linked, title, due, done in TASK_FORM_ROWS:
        async with api_client(world, creator) as api:
            created = await api.post('/api/tasks', json={
                'title': title, 'note': '', 'due_date': due, 'assigned_user_id': str(world[assignee]),
                'property_id': str(world['property']) if linked else None, 'unit_id': None, 'lease_agreement_id': None})
            assert created.status_code == 201, created.text
            if done:
                patched = await api.patch(f"/api/tasks/{created.json()['id']}", json={'completed': True})
                assert patched.status_code == 200, patched.text
                created = patched
            made.append(created.json())
    return made


@pytest.mark.parametrize('restore', ['beside_the_living_source', 'source_deleted_same_address'])
async def test_import_restores_tasks_made_in_the_task_form_by_the_administrator_and_a_second_user(
    rent_world, import_target, rent_db, export_store, restore,
):
    """`task_insert` binds the creator to the signed-in user and the task guard accepts only an active
    member as assignee; the archived users are inactive placeholders after an import, so the import
    writes the importing administrator as creator and assignee and keeps everything else."""
    source = await tasks_from_the_task_form(rent_world)
    assert [t['created_by'] for t in source] == [str(rent_world[c]) for c, *_ in TASK_FORM_ROWS]
    archive = await exported(rent_world)
    assert len(unpack(archive)['entities/task.jsonl'].splitlines()) == len(TASK_FORM_ROWS)
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('tasks.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
        restored = {row['id']: row for row in (await api.get('/api/tasks?limit=100')).json()['items']}
    assert len(restored) == len(source)
    for task in source:
        row = restored[mapping['task'][task['id']]]
        linked = mapping['property'][task['property_id']] if task['property_id'] else None
        assert (row['title'], row['due_date'], row['completed'], row['property_id']) == (
            task['title'], task['due_date'], task['completed'], linked)
        assert (row['created_by'], row['assigned_user_id']) == (str(import_target['admin']),) * 2
    if restore == 'beside_the_living_source':
        # The source keeps its own creators and assignees.
        rows = (await rent_db.execute(text('SELECT id,created_by,assigned_user_id FROM task WHERE organization_id=:org'),
                                      {'org': rent_world['org']})).all()
        assert {str(r[0]): (str(r[1]), str(r[2])) for r in rows} == {
            t['id']: (t['created_by'], t['assigned_user_id']) for t in source}
    await rent_db.rollback()


async def person_data_domain_of_an_owner(world):
    """What the person pages send: an owner person, then the data domain for it under a fresh idempotency key."""
    async with api_client(world) as api:
        person = await api.post('/api/persons', json={'first_name': 'Synthetic', 'last_name': 'Owner contact'})
        assert person.status_code == 201, person.text
        owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id'], 'notes': ''})
        assert owner.status_code == 201, owner.text
        domain = await api.post('/api/person-data-domains', json={
            'person_id': person.json()['id'], 'reason_code': 'INITIAL_SETUP'}, headers={'Idempotency-Key': str(uuid.uuid4())})
        assert domain.status_code == 201, domain.text
        return person.json()['id'], domain.json()


async def person_data_domain_page(world, person):
    async with api_client(world) as api:
        answer = await api.get(f'/api/person-data-domains/page?person_id={person}')
        assert answer.status_code == 200, answer.text
        return answer.json()['items']


async def stored_domain_label(db, world, person):
    """The generated column itself; the page shows the contact's name instead."""
    await db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:admin,true)"),
                     {'org': str(world['org']), 'admin': str(world['admin'])})
    label = await db.scalar(text('SELECT label FROM person_data_domain WHERE organization_id=:org AND person_id=:person'),
                            {'org': world['org'], 'person': uuid.UUID(person)})
    await db.rollback()
    return label


def archive_with_person_id_moved(files, person):
    """The archive as a restore after the source's deletion has it: the contact's id is one nobody holds in the target."""
    from app.services.organization_import_service import remap
    fresh = str(uuid.uuid4())
    moved = dict(files)
    for name in json.loads(files['manifest.json'])['entity_order']:
        rows = [remap(json.loads(line), {person: fresh}) for line in files[f'entities/{name}.jsonl'].splitlines()]
        for row in rows:
            if name == 'person_data_domain':
                row['label'] = f'Contact {fresh}'
        moved[f'entities/{name}.jsonl'] = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    return moved, fresh


@pytest.mark.parametrize('ids', ['remapped', 'kept'])
async def test_import_restores_a_person_data_domain_with_the_label_the_database_derives(
    rent_world, import_target, rent_db, export_store, ids,
):
    """`person_data_domain.label` is generated from the contact's id: the archive carries it, the import must not write it.

    Restored as after a deletion of the source, so the importer is the archived creator of the domain.
    """
    person, domain = await person_data_domain_of_an_owner(rent_world)
    assert domain['label'] == 'Synthetic Owner contact'
    assert await stored_domain_label(rent_db, rent_world, person) == f'Contact {person}'
    files = unpack(await exported(rent_world))
    assert files['entities/person_data_domain.jsonl'].splitlines()
    if ids == 'kept':
        files, person = archive_with_person_id_moved(files, person)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('domain.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']
    restored = await person_data_domain_page(import_target, mapping['person'][person])
    assert len(restored) == 1
    # The target derives the stored label from the contact's id there, the archived one when the id is kept, and shows the name.
    assert await stored_domain_label(rent_db, import_target, mapping['person'][person]) == f"Contact {mapping['person'][person]}"
    assert restored[0]['label'] == 'Synthetic Owner contact'
    if ids == 'kept':
        assert mapping['person'][person] == person
    await rent_db.rollback()


async def test_import_ignores_the_generated_column_an_archive_carries(
    rent_world, import_target, rent_db, export_store,
):
    """Every archive exported so far carries `label`; the database value wins over the archived one."""
    person, _ = await person_data_domain_of_an_owner(rent_world)
    files = unpack(await exported(rent_world))
    rows = [json.loads(line) for line in files['entities/person_data_domain.jsonl'].splitlines()]
    assert rows and all(row['label'] == f'Contact {person}' for row in rows)
    rows[0]['label'] = 'Contact edited after the export'
    files['entities/person_data_domain.jsonl'] = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('old.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapped = answer.json()['id_map']['person'][person]
    assert await stored_domain_label(rent_db, import_target, mapped) == f'Contact {mapped}'
    assert [d['label'] for d in await person_data_domain_page(import_target, mapped)] == ['Synthetic Owner contact']
    await rent_db.rollback()


async def test_a_person_data_domain_beside_the_living_source_is_not_refused_for_its_generated_column(
    rent_world, import_target, rent_db, export_store, caplog,
):
    """Here the archived creator is an inactive placeholder; the domain keeps it (ADR 0016, issue #817) and is restored, and
    `label` (428C9) is not a cause either."""
    await person_data_domain_of_an_owner(rent_world)
    archive = await exported(rent_world)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('domain.tar.gz', archive)})
    assert answer.status_code == 200, answer.text
    assert 'sqlstate=428C9' not in caplog.text
    await rent_db.rollback()


async def test_the_import_writes_no_generated_column_of_any_exported_entity(rent_db):
    """Catalog-driven: a migration that adds a generated column needs no change here or in the import."""
    from app.services.organization_export_service import inventory
    from app.services.organization_import_service import without_generated_columns
    generated = {}
    for name, column in (await rent_db.execute(text("""SELECT c.relname,a.attname FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        WHERE n.nspname='public' AND c.relkind='r' AND a.attgenerated<>''"""))).all():
        generated.setdefault(name, set()).add(column)
    specs = await inventory(rent_db)
    assert 'label' in generated['person_data_domain'] and 'person_data_domain' in specs
    for name, spec in specs.items():
        archived = {column: None for column in spec['columns']}
        written = set(without_generated_columns(archived, spec))
        assert not written & generated.get(name, set()), name
        assert written == set(spec['columns']) - generated.get(name, set()), name
    await rent_db.rollback()


async def test_every_restorable_entity_without_an_id_has_an_archived_write_key(rent_db):
    from app.services.organization_export_service import inventory
    from app.services.organization_import_service import ARCHIVE_WRITE_KEYS, NOT_RESTORED_ENTITIES

    specs = await inventory(rent_db)
    writable = (await rent_db.execute(text("""SELECT c.relname, array_agg(a.attname) AS primary_key
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_constraint p ON p.conrelid=c.oid AND p.contype='p'
        LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=ANY(p.conkey)
        WHERE n.nspname='public' AND c.relkind='r'
            AND EXISTS (SELECT 1 FROM pg_attribute org WHERE org.attrelid=c.oid AND org.attname='organization_id'
                AND has_column_privilege('app_rw', c.oid, org.attnum, 'SELECT'))
            AND has_any_column_privilege('app_rw', c.oid, 'INSERT')
        GROUP BY c.oid,c.relname"""))).all()
    restorable = {name: set(key) for name, key in writable if name in specs
                  and name not in NOT_RESTORED_ENTITIES and 'id' not in specs[name]['columns']}
    assert set(ARCHIVE_WRITE_KEYS) == set(restorable)
    for name, columns in ARCHIVE_WRITE_KEYS.items():
        # All rows in the archive have the same validated organization ID.
        distinguishing_columns = (restorable[name] - {'organization_id'}) or {'organization_id'}
        assert set(columns) == distinguishing_columns, name
    await rent_db.rollback()


RENT_WINDOW = {'period_start': '2026-01-01', 'period_end': '2026-12-31'}
BINDING_COLUMNS = ('scope_id', 'property_id', 'bank_account_id', 'payment_id', 'payment_bank_account_id',
                   'origin', 'reason', 'reviewed_by')


async def rent_booked_on_a_scoped_account(api, world, *, kind=''):
    """The UI path: a rent scope, a bank account classified into it, one bank movement booked as rent plus advance.

    The statement is imported as a CSV, the movement is assigned in the matching dialog, and the account is
    classified with the button of the bank account page; none of these requests carries an Idempotency-Key.
    """
    scope = await classify_scope(api, world, world[kind + 'property'], 'MIET')
    bank = await api.post('/api/bank-accounts', json={
        'property_id': str(world[kind + 'property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': f'Scoped rent {kind or "main"}'})
    assert bank.status_code == 201, bank.text
    bank = bank.json()['id']
    classified = await api.post(f'/api/accounting-scopes/{scope}/bindings', json={
        'resource_type': 'bank_account', 'resource_id': bank, 'reason': 'Konto der Mieten'})
    assert classified.status_code == 201, classified.text
    statement = ('Buchungstag;Wertstellung;Betrag;Name;Verwendungszweck\n'
                 '03.03.2026;03.03.2026;850,00;Synthetic payer;Warmmiete Maerz 2026\n').encode()
    imported = await api.post(f'/api/bank-accounts/{bank}/imports', params={'dry_run': 'false'},
                              files={'file': ('rent.csv', statement, 'text/csv')})
    assert imported.status_code == 200, imported.text
    page = await api.get('/api/bank-transactions', params={'bank_account_id': bank})
    movement, = [row['id'] for row in page.json()['items']]
    assigned = await api.post(f'/api/bank-transactions/{movement}/assign', json={'lines': [
        {'payment_type': payment_type, 'amount': amount, 'period_year': 2026, 'period_month': 3,
         'lease_agreement_id': str(world[kind + 'lease']), 'tenant_profile_id': str(world[kind + 'tenant'])}
        for payment_type, amount in (('KALTMIETE', '700.00'), ('NK_VORAUSZAHLUNG', '150.00'))]})
    assert assigned.status_code == 200, assigned.text
    rent, advance = assigned.json()['payments']
    assert (rent['status'], advance['status']) == ('booked', 'booked')
    return scope, bank, [rent['id'], advance['id']]


async def rent_statement(api, lease, scope):
    statement = await api.get(f'/api/payments/mietkonto/lease/{lease}', params={**RENT_WINDOW, 'accounting_scope_id': scope})
    assert statement.status_code == 200, statement.text
    return {key: statement.json()[key] for key in ('soll_total', 'ist_total', 'balance')}


async def binding_rows(db, org):
    rows = (await db.execute(text(f"""SELECT id::text,{','.join(c + '::text' for c in BINDING_COLUMNS)}
        FROM accounting_scope_binding WHERE organization_id=:org"""), {'org': org})).mappings().all()
    return {row['id']: dict(row) for row in rows}


def archive_with_bindings(files, change):
    """The archive with its accounting_scope_binding rows rewritten by `change(rows)`; counts and hashes follow."""
    rows = change([json.loads(line) for line in files['entities/accounting_scope_binding.jsonl'].splitlines()])
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['accounting_scope_binding'] = len(rows)
    return repack({**files, 'entities/accounting_scope_binding.jsonl': b''.join(json.dumps(row).encode() + b'\n' for row in rows),
                   'manifest.json': json.dumps(manifest).encode()})


def payment_bindings_ordered(first):
    """Rewrite that puts every payment binding row before ('payment') or after ('bank_account') the account bindings."""
    def order(rows):
        rows = sorted(rows, key=lambda row: (row.get('payment_bank_account_id') is None) == (first == 'payment'))
        leading = [row.get('payment_bank_account_id') is not None for row in rows]
        assert leading == sorted(leading, reverse=first == 'payment') and any(leading) and not all(leading)
        return rows
    return order


def mapped_binding(row, ids):
    """A source binding row as it must look after the restore: every archived identity replaced by its target."""
    mapping = {'scope_id': 'accounting_scope', 'property_id': 'property', 'bank_account_id': 'bank_account',
               'payment_id': 'payment', 'payment_bank_account_id': 'bank_account', 'reviewed_by': 'user'}
    return {column: ids[mapping[column]][value] if column in mapping and value else value for column, value in row.items()}


@pytest.mark.parametrize('first', ['payment', 'bank_account'])
async def test_import_restores_payments_on_a_scope_classified_bank_account_in_either_archive_order(
    rent_world, import_target, rent_db, export_store, first,
):
    async with api_client(rent_world) as api:
        scope, bank, payments = await rent_booked_on_a_scoped_account(api, rent_world)
        before = await rent_statement(api, rent_world['lease'], scope)
        assert before['ist_total'] == '850.00'
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, rent_world['org'])
    source_payments = await payment_rows(rent_db, payments)
    assert sorted((row['payment_id'] is None, row['bank_account_id'] is None) for row in source.values()) == [
        (False, True), (False, True), (True, False)]
    await rent_db.rollback()
    archive = archive_with_bindings(unpack(archive.content), payment_bindings_ordered(first))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('scoped-rent.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        restored = await binding_rows(rent_db, import_target['org'])
        assert restored == {ids['accounting_scope_binding'][identifier]: {**mapped_binding(row, ids),
            'id': ids['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        assert all(restored[ids['accounting_scope_binding'][b]]['scope_id'] == ids['accounting_scope'][scope] for b in source)
        paid = await payment_rows(rent_db, [ids['payment'][identifier] for identifier in payments])
        for identifier in payments:
            assert {k: paid[ids['payment'][identifier]][k] for k in REVERSAL_COLUMNS} == {
                k: source_payments[identifier][k] for k in REVERSAL_COLUMNS}
        assert await rent_statement(api, ids['lease_agreement'][str(rent_world['lease'])], ids['accounting_scope'][scope]) == before
    await rent_db.rollback()


async def test_import_refuses_a_payment_binding_without_its_account_binding_and_writes_nothing(
    rent_world, import_target, rent_db, export_store,
):
    async with api_client(rent_world) as api:
        await rent_booked_on_a_scoped_account(api, rent_world)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    forged = archive_with_bindings(unpack(archive.content), lambda rows: [row for row in rows if row.get('bank_account_id') is None])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', forged)})
    assert answer.status_code == 422, answer.text
    assert [row['entity'] for row in answer.json()['detail']['missing_dependencies']] == ['accounting_scope_binding']
    for table in ('payment', 'bank_account', 'accounting_scope_binding'):
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


@pytest.mark.parametrize('first', ['payment', 'bank_account'])
async def test_import_restores_each_scope_binding_of_two_scopes_with_one_bank_account_each(
    rent_world, import_target, rent_db, export_store, first,
):
    async with api_client(rent_world) as api:
        scopes = [await rent_booked_on_a_scoped_account(api, rent_world, kind=kind)
                  for kind in ('', 'hidden_')]
        before = [await rent_statement(api, rent_world[kind + 'lease'], scope) for kind, (scope, _, _) in zip(('', 'hidden_'), scopes, strict=True)]
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, rent_world['org'])
    await rent_db.rollback()
    assert len(source) == 6 and {row['scope_id'] for row in source.values()} == {scope for scope, _, _ in scopes}
    archive = archive_with_bindings(unpack(archive.content), payment_bindings_ordered(first))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('two-scopes.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        restored = await binding_rows(rent_db, import_target['org'])
        assert restored == {ids['accounting_scope_binding'][identifier]: {**mapped_binding(row, ids),
            'id': ids['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        for kind, (scope, _, _), expected in zip(('', 'hidden_'), scopes, before, strict=True):
            assert await rent_statement(api, ids['lease_agreement'][str(rent_world[kind + 'lease'])], ids['accounting_scope'][scope]) == expected
    await rent_db.rollback()


@pytest.mark.parametrize('first', ['payment', 'bank_account'])
async def test_import_restores_a_reversed_payment_on_a_scope_classified_bank_account_in_either_archive_order(
    rent_world, import_target, rent_db, export_store, payment_clock, first,
):
    async with api_client(rent_world) as api:
        scope = await classify_scope(api, rent_world, rent_world['property'], 'MIET')
        bank = await api.post('/api/bank-accounts', json={'property_id': str(rent_world['property']),
            'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Scoped reversal bank'})
        assert bank.status_code == 201, bank.text
        classified = await api.post(f'/api/accounting-scopes/{scope}/bindings', json={
            'resource_type': 'bank_account', 'resource_id': bank.json()['id'], 'reason': 'Konto der Mieten'})
        assert classified.status_code == 201, classified.text
        body = {'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '700.00', 'value_date': '2026-03-15',
                'payment_type': 'KALTMIETE', 'tenant_profile_id': str(rent_world['tenant']),
                'lease_agreement_id': str(rent_world['lease']), 'period_year': 2026, 'period_month': 3}
        original, storno = await book_then_reverse(api, body, payment_clock,
            booked_on='2026-03-16T09:00:00', reversed_on='2026-04-02T09:00:00')
        before = await rent_statement(api, rent_world['lease'], scope)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, rent_world['org'])
    source_payments = await payment_rows(rent_db, [original['id'], storno['id']])
    await rent_db.rollback()
    assert len(source) == 3
    archive = archive_with_bindings(unpack(archive.content), payment_bindings_ordered(first))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('scoped-reversal.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        restored = await binding_rows(rent_db, import_target['org'])
        assert restored == {ids['accounting_scope_binding'][identifier]: {**mapped_binding(row, ids),
            'id': ids['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        paid = await payment_rows(rent_db, [ids['payment'][identifier] for identifier in source_payments])
        assert paid[ids['payment'][original['id']]]['reversed_by_id'] == ids['payment'][storno['id']]
        for identifier, row in source_payments.items():
            assert {k: paid[ids['payment'][identifier]][k] for k in REVERSAL_COLUMNS} == {k: row[k] for k in REVERSAL_COLUMNS}
        assert await rent_statement(api, ids['lease_agreement'][str(rent_world['lease'])], ids['accounting_scope'][scope]) == before
    await rent_db.rollback()


async def clerk_payment_reversed_by_the_administrator(world):
    """The UI path with two people: a clerk with the rights for the scope books a rent payment of 700.00 on 15.03.2026
    on the classified bank account, and the administrator reverses it („Stornieren (Gegenbuchung)“).

    Returns the scope, the bank account, the original and its Storno.
    """
    async with api_client(world) as admin:
        scope = await classify_scope(admin, world, world['property'], 'MIET')
        granted = await admin.post(f'/api/accounting-scopes/{scope}/grants', headers={'Idempotency-Key': str(uuid.uuid4())},
            json={'user_id': str(world['clerk']), 'capabilities': ['read', 'prepare', 'confirm'], 'reason': 'Rent bookings'})
        assert granted.status_code == 201, granted.text
        bank = await admin.post('/api/bank-accounts', json={'property_id': str(world['property']),
            'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Scoped clerk bank'})
        assert bank.status_code == 201, bank.text
        bank = bank.json()['id']
        classified = await admin.post(f'/api/accounting-scopes/{scope}/bindings', json={
            'resource_type': 'bank_account', 'resource_id': bank, 'reason': 'Konto der Mieten'})
        assert classified.status_code == 201, classified.text
    async with api_client(world, 'clerk') as clerk:
        created = await clerk.post('/api/payments', json={'bank_account_id': bank, 'direction': 'IN', 'amount': '700.00',
            'value_date': '2026-03-15', 'payment_type': 'KALTMIETE', 'tenant_profile_id': str(world['tenant']),
            'lease_agreement_id': str(world['lease']), 'period_year': 2026, 'period_month': 3})
        assert created.status_code == 201, created.text
        booked = await clerk.post(f"/api/payments/{created.json()['id']}/book")
        assert booked.status_code == 200, booked.text
    async with api_client(world) as admin:
        storno = await admin.post(f"/api/payments/{created.json()['id']}/reverse")
        assert storno.status_code == 201, storno.text
    return scope, bank, created.json()['id'], storno.json()['id']


async def booking_users(db, ids):
    rows = await db.execute(text('SELECT id::text,booked_by::text FROM payment WHERE id=ANY(CAST(:ids AS uuid[]))'),
                            {'ids': list(ids)})
    return dict(rows.all())


@pytest.mark.parametrize('bindings', ['payment', 'bank_account'])
@pytest.mark.parametrize('order', ['storno_first', 'original_first'])
async def test_import_restores_a_clerks_payment_the_administrator_reversed_on_a_scope_classified_account_in_either_order(
    rent_world, import_target, rent_db, export_store, order, bindings,
):
    """The original waits a pass for the clerk's account and its Storno one more; the account's binding must not be
    there before either of them, whichever the archive lists first."""
    scope, bank, original, storno = await clerk_payment_reversed_by_the_administrator(rent_world)
    async with api_client(rent_world) as api:
        before = await rent_statement(api, rent_world['lease'], scope)
        # 700.00 received and the same 700.00 paid back by the Storno.
        assert before['ist_total'] == '0.00'
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, rent_world['org'])
    source_payments = await payment_rows(rent_db, [original, storno])
    source_bookers = await booking_users(rent_db, [original, storno])
    await rent_db.rollback()
    # Whoever books is the reviewer of the payment's binding: the clerk for the original, the administrator for the Storno.
    assert source_bookers == {original: str(rent_world['clerk']), storno: str(rent_world['admin'])}
    assert {row['payment_id']: row['reviewed_by'] for row in source.values() if row['payment_id']} == source_bookers
    listed = archive_with_payments(unpack(archive.content), lambda rows: sorted(
        rows, key=lambda row: (row['id'] == storno) == (order == 'original_first')))
    position = [json.loads(line)['id'] for line in unpack(listed)['entities/payment.jsonl'].splitlines()]
    assert (position.index(storno) < position.index(original)) == (order == 'storno_first')
    archive = archive_with_bindings(unpack(listed), payment_bindings_ordered(bindings))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('clerk-reversal.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        restored = await binding_rows(rent_db, import_target['org'])
        assert restored == {ids['accounting_scope_binding'][identifier]: {**mapped_binding(row, ids),
            'id': ids['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        paid = await payment_rows(rent_db, [ids['payment'][identifier] for identifier in source_payments])
        assert paid[ids['payment'][original]]['reversed_by_id'] == ids['payment'][storno]
        assert paid[ids['payment'][storno]]['reverses_id'] == ids['payment'][original]
        for identifier, row in source_payments.items():
            assert {k: paid[ids['payment'][identifier]][k] for k in REVERSAL_COLUMNS} == {k: row[k] for k in REVERSAL_COLUMNS}
        assert await booking_users(rent_db, [ids['payment'][identifier] for identifier in source_bookers]) == {
            ids['payment'][identifier]: ids['user'][user] for identifier, user in source_bookers.items()}
        assert await rent_statement(api, ids['lease_agreement'][str(rent_world['lease'])], ids['accounting_scope'][scope]) == before
        listed = await api.get('/api/payments', params={'bank_account_id': ids['bank_account'][bank]})
        assert listed.status_code == 200, listed.text
        assert sorted((row['direction'], row['amount'], row['value_date']) for row in listed.json()) == [
            ('IN', '700.00', '2026-03-15'), ('OUT', '700.00', '2026-03-15')]
    await rent_db.rollback()


@pytest.mark.parametrize('first', ['payment', 'bank_account'])
async def test_import_restores_a_partly_paid_special_levy_on_a_scope_classified_account_in_either_archive_order(
    levy_db, scope_seed, import_target, rent_db, export_store, first,
):
    ids = await levy_notice_source(levy_db, scope_seed)
    owner = ids['owners'][0]
    async with levy_client(ids, 'actor') as api:
        bank = await api.post('/api/bank-accounts', json={
            'property_id': str(ids['property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG levy account'})
        assert bank.status_code == 201, bank.text
        classified = await api.post(f"/api/accounting-scopes/{ids['scope']}/bindings", json={
            'resource_type': 'bank_account', 'resource_id': bank.json()['id'], 'reason': 'Konto der Eigentümergemeinschaft'})
        assert classified.status_code == 201, classified.text
        levy = await api.post('/api/special-levies', json={
            'property_id': str(ids['property']), 'accounting_scope_id': str(ids['scope']),
            'amount': '5000.00', 'due_date': '2026-03-01', 'resolution_id': str(ids['resolution'])})
        assert levy.status_code == 201, levy.text
        paid = await api.post('/api/payments', json={'bank_account_id': bank.json()['id'], 'amount': '1000.00',
            'direction': 'IN', 'value_date': '2026-03-10', 'payment_type': 'SONDERZAHLUNG',
            'owner_profile_id': str(owner), 'period_year': 2026, 'period_month': 3})
        assert paid.status_code == 201, paid.text
        booked = await api.post(f"/api/payments/{paid.json()['id']}/book")
        assert booked.status_code == 200, booked.text
        statement = await api.get(f"/api/payments/mietkonto/unit/{ids['units'][0]}", params={
            'accounting_scope_id': str(ids['scope']), **LEVY_NOTICE_WINDOW})
        assert statement.status_code == 200, statement.text
        before = statement.json()
        # 30 % of the 5000.00 levy fall due on 01.03.; 1000.00 of it are paid.
        assert (before['soll_total'], before['ist_total'], before['balance']) == ('1500.00', '1000.00', '500.00')
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, ids['org'])
    await rent_db.rollback()
    assert sorted((row['payment_id'] is None, row['bank_account_id'] is None) for row in source.values()) == [
        (False, True), (True, False)]
    archive = archive_with_bindings(unpack(archive.content), payment_bindings_ordered(first))
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('levy-payment.tar.gz', archive)})
        assert restored.status_code == 200, restored.text
        mapping = restored.json()['id_map']
        rows = await binding_rows(rent_db, import_target['org'])
        assert rows == {mapping['accounting_scope_binding'][identifier]: {**mapped_binding(row, mapping),
            'id': mapping['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        statement = await api.get(f"/api/payments/mietkonto/unit/{mapping['unit'][str(ids['units'][0])]}", params={
            'accounting_scope_id': mapping['accounting_scope'][str(ids['scope'])], **LEVY_NOTICE_WINDOW})
        assert statement.status_code == 200, statement.text
        assert in_target_ids(before, mapping) == statement.json()
    await rent_db.rollback()


@pytest.mark.parametrize('reverse', [False, True])
async def test_same_scope_overlapping_drafts_restore_in_any_row_order(rent_world, import_target, rent_db, export_store, reverse):
    """The restore inserts every statement before its binding and orders the rows as the archive has them (issue #546)."""
    async with api_client(rent_world) as api:
        scope = await classify_scope(api, rent_world, rent_world['property'], 'MIET')
        runs = []
        for start, end in (('2026-01-01', '2026-06-30'), ('2026-04-01', '2026-12-31'), ('2026-09-01', '2026-11-30')):
            created = await api.post('/api/settlements', json={
                'property_id': str(rent_world['property']), 'lease_agreement_id': str(rent_world['lease']),
                'period_start': start, 'period_end': end})
            assert created.status_code == 201, created.text
            runs.append(created.json()['id'])
        for run in runs:
            bound = await api.post(f'/api/accounting-scopes/{scope}/bindings', json={
                'resource_type': 'settlement_run', 'resource_id': run, 'reason': 'Classify archived drafts'})
            assert bound.status_code == 201, bound.text
    files = unpack(await exported(rent_world))
    for name in ('entities/settlement_run.jsonl', 'entities/accounting_scope_binding.jsonl'):
        rows = files[name].splitlines(keepends=True)
        assert len(rows) >= len(runs)
        files[name] = b''.join(reversed(rows) if reverse else rows)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('overlapping.tar.gz', repack(files))})
        assert restored.status_code == 200, restored.text
        mapped = [restored.json()['id_map']['settlement_run'][run] for run in runs]
    held = (await rent_db.execute(text('''SELECT r.id::text,b.scope_id::text FROM settlement_run r
        JOIN accounting_scope_binding b ON b.organization_id=r.organization_id AND b.settlement_run_id=r.id
        WHERE r.organization_id=:org'''), import_target)).all()
    assert sorted(run for run, _ in held) == sorted(mapped) and len({scope for _, scope in held}) == 1
    await rent_db.rollback()


async def test_an_archive_that_already_holds_overlapping_statements_in_two_scopes_is_refused(rent_world, import_target, rent_db, export_store):
    """Documented limit (issue #546): the second binding of such a pair is refused as every new binding is."""
    async with api_client(rent_world) as api:
        scopes = [await classify_scope(api, rent_world, rent_world['property'], 'MIET') for _ in range(2)]
        runs = []
        for start, end in (('2026-01-01', '2026-06-30'), ('2026-04-01', '2026-12-31')):
            created = await api.post('/api/settlements', json={
                'property_id': str(rent_world['property']), 'lease_agreement_id': str(rent_world['lease']),
                'period_start': start, 'period_end': end})
            assert created.status_code == 201, created.text
            runs.append(created.json()['id'])
        for run in runs:
            bound = await api.post(f'/api/accounting-scopes/{scopes[0]}/bindings', json={
                'resource_type': 'settlement_run', 'resource_id': run, 'reason': 'Classify archived drafts'})
            assert bound.status_code == 201, bound.text
    files = unpack(await exported(rent_world))
    name = 'entities/accounting_scope_binding.jsonl'
    rows = [json.loads(line) for line in files[name].splitlines()]
    crossed = next(row for row in rows if row.get('settlement_run_id') == runs[1])
    crossed['scope_id'] = scopes[1]
    files[name] = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('crossed.tar.gz', repack(files))})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'IMPORT_INTEGRITY_REFUSAL'
        assert refused.json()['detail']['entity'] == 'accounting_scope_binding'
    assert await rent_db.scalar(text('SELECT count(*) FROM settlement_run WHERE organization_id=:org'), import_target) == 0
    await rent_db.rollback()


async def test_import_restores_a_payment_that_names_a_weg_settlement_on_a_scope_classified_account(
    levy_db, scope_seed, import_target, rent_db, export_store,
):
    """A WEG settlement names its economic plan, which the archive lists after it, so the settlement and a payment that
    names it are restored passes after the account's binding could be; the payment still comes first."""
    ids = await levy_notice_source(levy_db, scope_seed)
    owner = ids['owners'][0]
    async with levy_client(ids, 'actor') as api:
        bank = await api.post('/api/bank-accounts', json={
            'property_id': str(ids['property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG settlement account'})
        assert bank.status_code == 201, bank.text
        bank = bank.json()['id']
        classified = await api.post(f"/api/accounting-scopes/{ids['scope']}/bindings", json={
            'resource_type': 'bank_account', 'resource_id': bank, 'reason': 'Konto der Eigentümergemeinschaft'})
        assert classified.status_code == 201, classified.text
        plan = await api.post('/api/economic-plans', json={'property_id': str(ids['property']), 'plan_year': 2025,
            'period_start': '2025-01-01', 'period_end': '2025-12-31', 'accounting_scope_id': str(ids['scope'])})
        assert plan.status_code == 201, plan.text
        run = await api.post('/api/weg-settlements', json={'property_id': str(ids['property']),
            'economic_plan_id': plan.json()['id'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert run.status_code == 201, run.text
        run = run.json()['id']
        paid = await api.post('/api/payments', json={'bank_account_id': bank, 'amount': '1000.00', 'direction': 'IN',
            'value_date': '2026-03-10', 'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': str(owner),
            'period_year': 2026, 'period_month': 3, 'settlement_run_id': run})
        assert paid.status_code == 201, paid.text
        paid = paid.json()['id']
        booked = await api.post(f'/api/payments/{paid}/book')
        assert booked.status_code == 200, booked.text
        statement = await api.get(f"/api/payments/mietkonto/unit/{ids['units'][0]}", params={
            'accounting_scope_id': str(ids['scope']), **LEVY_NOTICE_WINDOW})
        assert statement.status_code == 200, statement.text
        before = statement.json()
        assert before['ist_total'] == '1000.00'
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    source = await binding_rows(rent_db, ids['org'])
    source_payment = (await payment_rows(rent_db, [paid]))[paid]
    await rent_db.rollback()
    assert {row['payment_id'] for row in source.values() if row['payment_id']} == {paid}
    order = json.loads(unpack(archive.content)['manifest.json'])['entity_order']
    assert order.index('settlement_run') < order.index('economic_plan')
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('weg-settlement-payment.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        mapping = restored.json()['id_map']
        rows = await binding_rows(rent_db, import_target['org'])
        assert rows == {mapping['accounting_scope_binding'][identifier]: {**mapped_binding(row, mapping),
            'id': mapping['accounting_scope_binding'][identifier]} for identifier, row in source.items()}
        listed = await api.get(f"/api/payments/{mapping['payment'][paid]}")
        assert listed.status_code == 200, listed.text
        assert (listed.json()['settlement_run_id'], listed.json()['amount'], listed.json()['value_date']) == (
            mapping['settlement_run'][run], '1000.00', '2026-03-10')
        restored_payment = (await payment_rows(rent_db, [mapping['payment'][paid]]))[mapping['payment'][paid]]
        assert {k: restored_payment[k] for k in REVERSAL_COLUMNS} == {k: source_payment[k] for k in REVERSAL_COLUMNS}
        statement = await api.get(f"/api/payments/mietkonto/unit/{mapping['unit'][str(ids['units'][0])]}", params={
            'accounting_scope_id': mapping['accounting_scope'][str(ids['scope'])], **LEVY_NOTICE_WINDOW})
        assert statement.status_code == 200, statement.text
        assert in_target_ids(before, mapping) == statement.json()
    await rent_db.rollback()


async def test_signed_out_sessions_are_not_exported_and_the_archive_still_imports(rent_world, import_target, rent_db, export_store):
    """Everyone who ever signed out has a `session_revocation` row (issue #741). The table is credential
    infrastructure, like the second-factor secrets: the archive does not carry it, so export and restore keep
    working for every organization that has users who signed out."""
    for actor in ('admin', 'clerk'):
        async with api_client(rent_world, actor) as api:
            assert (await api.post('/api/auth/logout')).status_code == 204
    revoked = 'SELECT count(*) FROM session_revocation WHERE organization_id=:org'
    assert (await rent_db.execute(text(revoked), {'org': rent_world['org']})).scalar() == 2
    files = unpack(await exported(rent_world))
    assert 'entities/session_revocation.jsonl' not in files
    assert 'session_revocation' not in json.loads(files['manifest.json'])['row_counts']
    assert b'session_revocation' not in b''.join(files.values())
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('organization.tar.gz', repack(files))})
    assert answer.status_code == 200, answer.text
    await rent_db.rollback()
    assert (await rent_db.execute(text(revoked), {'org': import_target['org']})).scalar() == 0


@pytest.mark.engine_m4_19
async def test_import_remaps_the_movement_ids_of_a_statements_payment_record_and_a_later_statement_gives_the_source_figures(
    rent_world, import_target, rent_db, export_store,
):
    # Issue #1062: a statement freezes the ids of the payments and Stornos it counted as bare UUID strings inside its
    # payload. The import remaps them with the rows they name, recomputes the digest over the remapped payload, and a
    # statement computed after the import reads the imported payments to the source's figures.
    from app.engine.canonical import canonical_sha256
    from tests.test_m4_weg import (
        HV, _derived, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _single_unit_weg,
    )
    frozen = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\', snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id'
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world)
        await _owner_payment(api, w, w['anna'], '6000.00', HV, '2025-03-01', assigned=(2025, 3))
        await _owner_payment(api, w, w['anna'], '300.00', HV, '2025-04-01', assigned=(2025, 4), reverse=True)
        run = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run)
        await _owner_payment(api, w, w['anna'], '1000.00', HV, '2026-02-01', assigned=(2026, 2))
        run_2026 = await _next_statement_run(api, w)
        source_figures = await _derived(api, run_2026)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    record = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run)})).one()[0]
    await rent_db.rollback()
    # By hand: the 6.000,00 received, the 300,00 duplicate and its Storno netted.
    assert [(e['role'], e['cash']) for e in record] == [('received', '6000.00'), ('netted', '300.00'), ('netted', '-300.00')]
    assert source_figures == {w['anna']: '1000.00'}
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('payment-record.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        figures = await _derived(api, ids['settlement_run'][run_2026])
    restored_record, payload, digest = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][run])})).one()
    await rent_db.rollback()
    # The same entries with the identities of the target organization; none names a row of the source.
    assert restored_record == [{**entry, 'owner_profile_id': ids['owner_profile'][entry['owner_profile_id']],
                                'movement_id': ids['payment'][entry['movement_id']]} for entry in record]
    assert canonical_sha256(payload) == digest
    assert figures == {ids['owner_profile'][owner]: paid for owner, paid in source_figures.items()}


def restored_entry(entry, ids):
    """An entry of a frozen payment record with the identities of the target organization: the owner, the movement and, on a `taken_back`
    entry, the statements that credited it (`credited_by`, #1121) or that charged the refund it gives back (`charged_by`, #1260), on a
    `carried` entry the statement that closed its year (`closed_by`, #1122); none names a row of the source."""
    return {**entry, 'owner_profile_id': ids['owner_profile'][entry['owner_profile_id']],
            'movement_id': ids['payment'][entry['movement_id']],
            **({'credited_by': [ids['settlement_run'][run] for run in entry['credited_by']]} if 'credited_by' in entry else {}),
            **({'charged_by': [ids['settlement_run'][run] for run in entry['charged_by']]} if 'charged_by' in entry else {}),
            **({'closed_by': ids['settlement_run'][entry['closed_by']]} if 'closed_by' in entry else {})}


@pytest.mark.engine_m4_19
async def test_import_remaps_the_movement_ids_of_a_taken_back_and_a_kept_entry_and_a_late_statement_gives_the_source_figures(
    rent_world, import_target, rent_db, export_store, clock,
):
    # Issue #1118: the roles `taken_back` (the Storno of a payment a finalized year credited, in the year of its booking
    # day) and `kept` (the payment, in the correction of its year, whose Storno another statement holds) name movements by
    # bare UUID strings too. The import remaps them with the rows they name and the digest is computed again over the
    # remapped payload; a statement drafted after the import counts the imported payments to the source's figures.
    from app.engine.canonical import canonical_sha256
    from tests.test_m4_weg import (
        HV, _derived, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _single_unit_weg,
    )
    from tests.weg_record_clock import at
    frozen = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\', snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id'
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world)
        clock(at('2025-12-10'))
        december = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-10', assigned=(2025, 12))
        clock(at('2026-01-20'))
        run_2025 = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run_2025)
        clock(at('2026-02-10T13:00'))
        reversed_ = await api.post(f'/api/payments/{december}/reverse', json={'note': 'Synthetic return'})
        assert reversed_.status_code == 201, reversed_.text
        storno = reversed_.json()['id']
        run_2026 = await _next_statement_run(api, w)
        clock(at('2026-02-20'))
        await _finalize_statement(api, run_2026)
        clock(at('2026-03-01'))
        correction = await api.post(f'/api/settlements/{run_2025}/correction')
        assert correction.status_code == 201, correction.text
        run_2025_corrected = correction.json()['id']
        clock(at('2026-03-02'))
        await _finalize_statement(api, run_2025_corrected)
        run_2027 = await _next_statement_run(api, w, year=2027)
        source_figures = await _derived(api, run_2027)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    record_2026 = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2026)})).one()[0]
    record_corrected = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2025_corrected)})).one()[0]
    await rent_db.rollback()
    # By hand: the 600,00 of December 2025 was credited by 2025, its Storno of 10.02.2026 is taken back by 2026 (-600,00), and
    # the correction of 2025 keeps the payment, the Storno being held by 2026.
    assert [(e['movement_id'], e['role'], e['cash']) for e in record_2026] == [(storno, 'taken_back', '-600.00')]
    assert [(e['movement_id'], e['role'], e['cash']) for e in record_corrected] == [(december, 'kept', '600.00')]
    # and 2026 names the statement that credited it, 2025 (#1121), by the id of its run; the correction names none
    assert [e.get('credited_by') for e in record_2026] == [[run_2025]] and [e.get('credited_by') for e in record_corrected] == [None]
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('placement.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        figures = await _derived(api, ids['settlement_run'][run_2027])
    for source, record in ((run_2026, record_2026), (run_2025_corrected, record_corrected)):
        restored_record, payload, digest = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][source])})).one()
        await rent_db.rollback()
        assert restored_record == [restored_entry(entry, ids) for entry in record]
        assert canonical_sha256(payload) == digest
    restored_2026 = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][run_2026])})).one()[0]
    await rent_db.rollback()
    assert [e.get('credited_by') for e in restored_2026] == [[ids['settlement_run'][run_2025]]] != [[run_2025]]
    assert figures == {ids['owner_profile'][owner]: paid for owner, paid in source_figures.items()}


@pytest.mark.engine_m4_19
async def test_import_remaps_the_closed_by_of_a_late_payment_and_the_imported_statement_names_the_imported_year(
    rent_world, import_target, rent_db, export_store, clock,
):
    # Issue #1122: a `carried` entry of a late payment freezes the statement that closed its year as `closed_by`, a bare UUID string
    # of the payload. The import remaps it with the rows it names, the digest is computed again over the remapped payload, and the
    # statement of the target says the line of the source: the payment, its value date and the period of the imported 2025.
    # By hand (Soll 7.200,00 €, 600,00 € a month): 2025 is finalized on 15.02.2026 with eleven payments (6.600,00 €), the November
    # payment (value date 20.11.2025) is booked on 01.03.2026, 2026 has 1.200,00 € received in January and February and finalizes on
    # 20.03.2026 with 1.800,00 €: the entry of the late payment is `carried` and names the run of 2025, the others name nothing.
    from app.engine.canonical import canonical_sha256
    from tests.test_m4_weg import (
        HV, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _single_unit_weg,
    )
    from tests.weg_record_clock import at
    frozen = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\', snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id'
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world)
        clock(at('2025-12-10'))
        for month in (m for m in range(1, 13) if m != 11):
            await _owner_payment(api, w, w['anna'], '600.00', HV, f'2025-{month:02d}-10', assigned=(2025, month))
        clock(at('2026-01-10'))
        await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-10', assigned=(2026, 1))
        clock(at('2026-02-10'))
        await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-02-10', assigned=(2026, 2))
        clock(at('2026-02-15'))
        run_2025 = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run_2025)
        clock(at('2026-03-01'))
        november = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-11-20', assigned=(2025, 11))
        run_2026 = await _next_statement_run(api, w, amount='7200.00')
        clock(at('2026-03-20'))
        await _finalize_statement(api, run_2026)
        source = (await api.get(f'/api/weg-settlements/{run_2026}')).json()['owner_results'][0]
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    record = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2026)})).one()[0]
    await rent_db.rollback()
    assert [(e['movement_id'] == november, e['role'], e['cash'], e.get('closed_by')) for e in record] == [
        (True, 'carried', '600.00', run_2025), (False, 'received', '600.00', None), (False, 'received', '600.00', None)]
    line = {'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': '2025-11-20', 'closed': {'start': '2025-01-01', 'end': '2025-12-31'},
            'amount': '600.00'}
    assert source['late_bookings'] == [line] and source['paid'] == '1800.00'
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('late-booking.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        target = (await api.get(f"/api/weg-settlements/{ids['settlement_run'][run_2026]}")).json()['owner_results'][0]
    restored_record, payload, digest = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][run_2026])})).one()
    await rent_db.rollback()
    assert restored_record == [restored_entry(entry, ids) for entry in record]
    assert [e.get('closed_by') for e in restored_record] == [ids['settlement_run'][run_2025], None, None] != [run_2025, None, None]
    assert canonical_sha256(payload) == digest
    assert target['late_bookings'] == [line] and target['paid'] == '1800.00'


@pytest.mark.engine_m4_19
async def test_import_remaps_the_charged_by_and_the_closed_by_of_a_refund_and_the_imported_statement_names_the_imported_year(
    rent_world, import_target, rent_db, export_store, clock,
):
    # Issue #1260: the Storno of a refund that a finalized year charged freezes the statements that charged it as `charged_by` (a list of
    # bare UUID strings), and a late refund freezes the statement that closed its year as `closed_by`. The import remaps both with the
    # rows they name, the digest is computed again over the remapped payload, and the statement of the target says the lines of the source.
    # By hand (Soll 7.200,00, 600,00 a month): 2025 has twelve payments and a refund A of 100,00 (value date 10.11.2025), finalized on
    # 15.02.2026 with 7.100,00. A refund B of 100,00 (value date 20.12.2025) is booked on 01.03.2026 and A is reversed on 05.03.2026;
    # 2026 has 1.200,00 received in January and February and finalizes on 20.03.2026 with 1.200,00 = 1.200,00 - 100,00 (B) + 100,00 (A back):
    # B is `carried` and names the run of 2025, the Storno of A is `taken_back` and names the run of 2025 as the one that charged A.
    from app.engine.canonical import canonical_sha256
    from tests.test_m4_weg import (
        HV, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _single_unit_weg,
    )
    from tests.weg_record_clock import at
    frozen = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\', snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id'
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world)
        clock(at('2025-12-10'))
        for month in range(1, 13):
            await _owner_payment(api, w, w['anna'], '600.00', HV, f'2025-{month:02d}-10', assigned=(2025, month))
        refund_a = await _owner_payment(api, w, w['anna'], '100.00', HV, '2025-11-10', direction='OUT', assigned=(2025, 11))
        clock(at('2026-01-10'))
        await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-10', assigned=(2026, 1))
        clock(at('2026-02-10'))
        await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-02-10', assigned=(2026, 2))
        clock(at('2026-02-15'))
        run_2025 = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run_2025)
        clock(at('2026-03-01'))
        refund_b = await _owner_payment(api, w, w['anna'], '100.00', HV, '2025-12-20', direction='OUT', assigned=(2025, 12))
        clock(at('2026-03-05'))
        reversed_a = await api.post(f'/api/payments/{refund_a}/reverse', json={'note': 'Refund paid back'})
        assert reversed_a.status_code == 201, reversed_a.text
        run_2026 = await _next_statement_run(api, w, amount='7200.00')
        clock(at('2026-03-20'))
        await _finalize_statement(api, run_2026)
        source = (await api.get(f'/api/weg-settlements/{run_2026}')).json()['owner_results'][0]
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    record = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2026)})).one()[0]
    await rent_db.rollback()
    assert sorted((e['role'], e['cash'], e.get('closed_by'), e.get('charged_by')) for e in record if e['movement_id'] in (
        refund_a, refund_b) or e['role'] == 'taken_back') == sorted([
        ('carried', '-100.00', run_2025, None), ('taken_back', '100.00', None, [run_2025])])
    late = {'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': '2025-12-20', 'closed': {'start': '2025-01-01', 'end': '2025-12-31'},
            'amount': '-100.00'}
    given_back = {'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': '2025-11-10', 'reversed_on': '2026-03-05', 'amount': '100.00'}
    assert source['late_bookings'] == [late] and source['refund_takebacks'] == [given_back] and source['paid'] == '1200.00'
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('refund-lines.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        target = (await api.get(f"/api/weg-settlements/{ids['settlement_run'][run_2026]}")).json()['owner_results'][0]
    restored_record, payload, digest = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][run_2026])})).one()
    await rent_db.rollback()
    assert restored_record == [restored_entry(entry, ids) for entry in record]
    assert {e['charged_by'][0] for e in restored_record if 'charged_by' in e} == {e['closed_by'] for e in restored_record if 'closed_by' in e} \
        == {ids['settlement_run'][run_2025]} != {run_2025}
    assert canonical_sha256(payload) == digest
    assert target['late_bookings'] == [late] and target['refund_takebacks'] == [given_back] and target['paid'] == '1200.00'


@pytest.mark.engine_m4_19
async def test_import_keeps_the_out_of_the_reserve_shares_and_a_correction_after_it_pins_to_the_source_parts(
    rent_world, import_target, rent_db, export_store, clock,
):
    # Issue #1119: an entry of the payment record freezes what leaves the reserve for it (`out`) beside `paid` and `levy`. The
    # import copies the entries as they are, so `out` is still there and a statement computed after the import reads it.
    # By hand (Soll 12.000,00 €, no plan reserve part): 2025 has Hausgeld 11.000,00 € and a share of 1.000,00 €, whose cover is
    # the 1.000,00 € the Hausgeld leaves, so `paid` 1.000,00 and `out` 1.000,00; the share is reversed on 10.02.2026 and 2026
    # takes it back with the negated parts (-1.000,00 / -1.000,00); the correction of 2025 keeps the share with the parts the
    # take-back pins against (1.000,00 / 1.000,00).
    from app.engine.canonical import canonical_sha256
    from tests.test_m4_weg import (
        HV, RN, _compute_statement, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _single_unit_weg,
    )
    from tests.weg_record_clock import at
    frozen = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\', snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id'
    draft = 'SELECT snapshot_payload->\'inputs\'->\'payment_record\' FROM settlement_run WHERE id=:id'
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world)
        clock(at('2025-06-01'))
        await _owner_payment(api, w, w['anna'], '11000.00', HV, '2025-06-01', assigned=(2025, 6))
        clock(at('2025-11-20'))
        share = await _owner_payment(api, w, w['anna'], '1000.00', RN, '2025-11-20', assigned=(2025, 11))
        clock(at('2026-01-20'))
        run_2025 = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run_2025)
        clock(at('2026-02-10T13:00'))
        reversed_ = await api.post(f'/api/payments/{share}/reverse', json={'note': 'Synthetic return'})
        assert reversed_.status_code == 201, reversed_.text
        storno = reversed_.json()['id']
        clock(at('2026-03-01'))
        await _owner_payment(api, w, w['anna'], '12000.00', HV, '2026-03-01', assigned=(2026, 3))
        run_2026 = await _next_statement_run(api, w)
        clock(at('2026-03-20'))
        await _finalize_statement(api, run_2026)
        clock(at('2026-03-21'))
        correction = await api.post(f'/api/settlements/{run_2025}/correction')
        assert correction.status_code == 201, correction.text
        run_corrected = correction.json()['id']
        await _compute_statement(api, run_corrected)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    record_2025 = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2025)})).one()[0]
    record_2026 = (await rent_db.execute(text(frozen), {'id': uuid.UUID(run_2026)})).one()[0]
    record_corrected = (await rent_db.execute(text(draft), {'id': uuid.UUID(run_corrected)})).one()[0]
    await rent_db.rollback()
    parts = lambda record: [(e['movement_id'], e['role'], e['cash'], e['paid'], e['levy'], e['out']) for e in record if e['type'] == RN]  # noqa: E731
    assert parts(record_2025) == [(share, 'received', '1000.00', '1000.00', '0.00', '1000.00')]
    assert parts(record_2026) == [(storno, 'taken_back', '-1000.00', '-1000.00', '0.00', '-1000.00')]
    assert parts(record_corrected) == [(share, 'kept', '1000.00', '1000.00', '0.00', '1000.00')]
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('parts.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        await _compute_statement(api, ids['settlement_run'][run_corrected])
    for source, record in ((run_2025, record_2025), (run_2026, record_2026)):
        restored_record, payload, digest = (await rent_db.execute(text(frozen), {'id': uuid.UUID(ids['settlement_run'][source])})).one()
        await rent_db.rollback()
        assert restored_record == [restored_entry(entry, ids) for entry in record]
        assert canonical_sha256(payload) == digest
    # the correction drafted before the export, calculated again in the target, reads the imported record of 2026 and gives the
    # parts of the source: the share kept at 1.000,00 / 1.000,00
    restored_draft = (await rent_db.execute(text(draft), {'id': uuid.UUID(ids['settlement_run'][run_corrected])})).one()[0]
    await rent_db.rollback()
    assert parts(restored_draft) == [(ids['payment'][share], 'kept', '1000.00', '1000.00', '0.00', '1000.00')]


# ---------------------------------------------------------------------------
# Saved settings do not make an organization non-empty (issue #416, revision 0236)
# ---------------------------------------------------------------------------
NON_EMPTY = 'Daten können nur in eine leere Organisation importiert werden.'
# Mahneinstellungen as the administrator enters them: fees of levels 1, 2 and 3 in euros, and default interest.
ARCHIVED_POLICY = {'fee_level_1': '0.00', 'fee_level_2': '5.00', 'fee_level_3': '6.00', 'default_interest_enabled': False}
SAVED_POLICY = {'fee_level_1': '0.00', 'fee_level_2': '3.00', 'fee_level_3': '4.00', 'default_interest_enabled': True}
LATER_SOURCE_POLICY = {'fee_level_1': '0.00', 'fee_level_2': '7.00', 'fee_level_3': '8.00', 'default_interest_enabled': True}
FOREIGN_POLICY = {'fee_level_1': '1.00', 'fee_level_2': '9.00', 'fee_level_3': '9.50', 'default_interest_enabled': False}
AI_KEY = {'provider': 'openai', 'api_key': 'synthetic-ai-settings-key', 'model': 'gpt-5.6-luna',
          'import_enabled': True, 'confirmation': True}


def shown_policy(answer):
    """The four values the Mahneinstellungen show."""
    assert answer.status_code == 200, answer.text
    body = answer.json()
    return {'fee_level_1': f"{Decimal(body['fee_level_1']):.2f}", 'fee_level_2': f"{Decimal(body['fee_level_2']):.2f}",
            'fee_level_3': f"{Decimal(body['fee_level_3']):.2f}", 'default_interest_enabled': body['default_interest_enabled']}


async def save_policy(api, policy):
    answer = await api.put('/api/dunning/settings', json=policy)
    assert answer.status_code == 200, answer.text


async def save_ai_key(api, organization):
    path = f'/api/organizations/{organization}/ai-settings'
    answer = await api.put(path, json=AI_KEY)
    assert answer.status_code == 200, answer.text
    return path


async def stored_ai_key(rent_db, organization):
    key = await rent_db.scalar(text('SELECT encrypted_api_key FROM organization_ai_settings WHERE organization_id=:org'),
                               {'org': organization})
    await rent_db.rollback()
    return key


async def admission_of(target, identities):
    """The admission answer as the importing administrator's runtime connection receives it."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from tests.conftest import APP_RW_URL
    engine = create_async_engine(APP_RW_URL)
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id', :org, false)"), {'org': str(target['org'])})
            await session.execute(text("SELECT set_config('app.current_user_id', :user, false)"), {'user': str(target['admin'])})
            return json.loads(await session.scalar(
                text('SELECT public.organization_import_admission(:org, CAST(:ids AS jsonb))::text'),
                {'org': str(target['org']), 'ids': json.dumps(identities)}))
    finally:
        await engine.dispose()


@pytest.mark.parametrize('saved', ['dunning', 'ai', 'dunning_and_ai'])
async def test_settings_saved_before_an_import_do_not_block_it_and_the_archived_policy_replaces_the_saved_one(
        rent_world, import_target, rent_db, export_store, saved):
    async with api_client(rent_world) as source:
        await save_policy(source, ARCHIVED_POLICY)
    archive = await exported(rent_world)
    # After the export the source organization, which lives on, changes its policy, and another organization has its own.
    async with api_client(rent_world) as source:
        await save_policy(source, LATER_SOURCE_POLICY)
    async with api_client(rent_world, foreign=True) as foreign:
        await save_policy(foreign, FOREIGN_POLICY)
    async with api_client(import_target) as target:
        if saved in {'dunning', 'dunning_and_ai'}:
            await save_policy(target, SAVED_POLICY)
        ai_path = await save_ai_key(target, import_target['org']) if saved in {'ai', 'dunning_and_ai'} else None
        ai_before = (await target.get(ai_path)).json() if ai_path else None
        key_before = await stored_ai_key(rent_db, import_target['org'])
        # The admission answers only the boolean and the collisions, also when settings are saved.
        assert await admission_of(import_target, {'property': [str(rent_world['property'])]}) == {
            'empty': True, 'collisions': {'property': [str(rent_world['property'])]}}
        answer = await target.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        assert answer.json()['row_counts']['dunning_settings'] == 1
        assert shown_policy(await target.get('/api/dunning/settings')) == ARCHIVED_POLICY
        if ai_path:
            # „Ein Schlüssel ist gespeichert.“ remains: the same settings and the same stored key.
            assert (await target.get(ai_path)).json() == ai_before
            assert ai_before['key_set'] is True and ai_before['model'] == 'gpt-5.6-luna'
        assert await stored_ai_key(rent_db, import_target['org']) == key_before
        assert (key_before is not None) == (ai_path is not None)
    async with api_client(rent_world) as source:
        assert shown_policy(await source.get('/api/dunning/settings')) == LATER_SOURCE_POLICY
    async with api_client(rent_world, foreign=True) as foreign:
        assert shown_policy(await foreign.get('/api/dunning/settings')) == FOREIGN_POLICY


async def test_an_archive_without_a_policy_keeps_the_policy_saved_before_the_import(
        rent_world, import_target, rent_db, export_store):
    archive = await exported(rent_world)
    assert unpack(archive)['entities/dunning_settings.jsonl'] == b''
    async with api_client(import_target) as target:
        await save_policy(target, SAVED_POLICY)
        answer = await target.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert answer.status_code == 200, answer.text
        assert shown_policy(await target.get('/api/dunning/settings')) == SAVED_POLICY


async def test_a_refused_import_keeps_the_policy_saved_before_it(rent_world, import_target, rent_db, export_store):
    """The saved policy is replaced in the import's own transaction: a refusal after the replacement leaves it as it was."""
    async with api_client(rent_world) as source:
        await save_policy(source, ARCHIVED_POLICY)
    files = unpack(await exported(rent_world))
    rows = files['entities/dunning_settings.jsonl'].splitlines()
    assert len(rows) == 1
    # The archive lists the organization's policy twice; the second row cannot be inserted.
    files['entities/dunning_settings.jsonl'] = rows[0] + b'\n' + rows[0] + b'\n'
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['dunning_settings'] = 2
    files['manifest.json'] = json.dumps(manifest).encode()
    async with api_client(import_target) as target:
        await save_policy(target, SAVED_POLICY)
        answer = await target.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail']['code'] == 'IMPORT_INTEGRITY_REFUSAL'
        assert shown_policy(await target.get('/api/dunning/settings')) == SAVED_POLICY


async def test_saved_settings_beside_a_property_still_refuse_an_import(rent_world, import_target, rent_db, export_store):
    archive = await exported(rent_world)
    async with api_client(import_target) as target:
        await save_policy(target, SAVED_POLICY)
        ai_path = await save_ai_key(target, import_target['org'])
        created = await target.post('/api/properties', json={'name': 'Lindenhof', 'management_type': 'WEG'})
        assert created.status_code == 201, created.text
        assert await admission_of(import_target, {'property': [str(rent_world['property'])]}) == {
            'empty': False, 'collisions': {}}
        answer = await target.post('/api/organizations/import', files={'file': ('org.tar.gz', archive)})
        assert (answer.status_code, answer.json()['detail']) == (409, NON_EMPTY)
        assert shown_policy(await target.get('/api/dunning/settings')) == SAVED_POLICY
        assert (await target.get(ai_path)).json()['key_set'] is True
        assert [row['name'] for row in (await target.get('/api/properties')).json()] == ['Lindenhof']


@contextmanager
def migration_transaction():
    """A rollback-only transaction of the migrator in which a revision's upgrade() and downgrade() can run."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from tests.conftest import MIGRATOR_SYNC_URL

    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            with Operations.context(MigrationContext.configure(connection)):
                yield connection
            transaction.rollback()
    finally:
        engine.dispose()


ADMISSION_SOURCE = "SELECT prosrc FROM pg_proc WHERE oid='public.organization_import_admission(uuid,jsonb)'::regprocedure"
EXCLUSIONS_0235 = "'user_second_factor','user_recovery_code','session_revocation')"
EXCLUSIONS_0236 = "'user_second_factor','user_recovery_code','session_revocation','dunning_settings','organization_ai_settings')"


def test_revision_0236_excludes_the_settings_and_its_downgrade_restores_the_exact_previous_admission(run_migrations):
    migration = importlib.import_module('migrations.versions.0236_import_admission_settings')
    assert migration.down_revision == '0235'
    with migration_transaction() as connection:
        head = connection.scalar(text(ADMISSION_SOURCE))
        assert head.count(EXCLUSIONS_0236) == 1
        with pytest.raises(RuntimeError, match='organization_import_admission'):
            migration.upgrade()  # a second apply
        migration.downgrade()
        assert connection.scalar(text(ADMISSION_SOURCE)) == head.replace(EXCLUSIONS_0236, EXCLUSIONS_0235)
        with pytest.raises(RuntimeError, match='organization_import_admission'):
            migration.downgrade()  # a second downgrade
        migration.upgrade()
        assert connection.scalar(text(ADMISSION_SOURCE)) == head
        # A text other than the one 0215 left is refused, not patched.
        migration.downgrade()
        importlib.import_module('migrations.versions.0215_session_revocation').patch_import_admission(reverse=True)
        with pytest.raises(RuntimeError, match='organization_import_admission'):
            migration.upgrade()


@pytest.mark.engine_m4_20
async def test_import_remaps_frozen_payment_blocks(rent_world, import_target, rent_db, export_store, monkeypatch):
    from app.engine.canonical import canonical_sha256
    from app.services import weg_settlement_service
    from tests.test_m4_weg import HV, _draft_run, _finalize_statement, _owner_payment, _single_unit_weg

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world, co_owner=True)
        await _owner_payment(api, w, w['anna'], '6000.00', HV, '2025-03-01', assigned=(2025, 3))
        run = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('blocks.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
    payload, digest = (await rent_db.execute(text(
        'SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=:id'),
        {'id': uuid.UUID(ids['settlement_run'][run])})).one()
    await rent_db.rollback()
    assert canonical_sha256(payload) == digest
    unit = ids['unit'][w['unit']]
    assert unit != w['unit']
    block, = payload['result']['blocks']
    owners = {ids['owner_profile'][w[key]] for key in ('anna', 'carla')}
    assert (block['unit_id'], block['since'], set(block['owner_profile_ids'])) == (unit, '2020-01-01', owners)
    restored_id = uuid.UUID(ids['settlement_run'][run])
    pairs = (await rent_db.execute(text("""SELECT DISTINCT addressee_unit_id::text,addressee_since::text,
        addressee_owner_profile_id FROM settlement_line WHERE settlement_run_id=:run AND addressee_unit_id IS NOT NULL"""),
        {'run': restored_id})).all()
    assert pairs == [(unit, '2020-01-01', None)]
    found = await rent_db.scalars(text("""SELECT o.owner_profile_id::text FROM settlement_run r,
        settlement_run_owner_ids(r.id,r.organization_id,r.run_type,r.status,r.snapshot_payload) o WHERE r.id=:run"""),
        {'run': restored_id})
    assert set(found) == owners
    await rent_db.rollback()
    for key in ('payment_record', 'payment_record_blocks'):
        assert [(r['unit_id'], r['since']) for r in payload['inputs'][key]] == [(unit, '2020-01-01')]


async def test_finalized_block_line_and_frozen_owner_ids_survive_archive_round_trip(rent_world, import_target, rent_db, export_store):
    from app.engine.canonical import canonical_sha256

    w = {**rent_world, 'property': uuid.uuid4(), 'unit': uuid.uuid4()}
    await rent_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Synthetic WEG','WEG')"), w)
    await rent_db.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
        VALUES (:unit,:org,:property,'2','WOHNUNG',100,100,1000)"""), w)
    await rent_db.commit()
    async with api_client(w) as api:
        person = await api.post('/api/persons', json={'first_name': 'Carla', 'last_name': 'Brandt'})
        assert person.status_code == 201, person.text
        owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
        assert owner.status_code == 201, owner.text
        owner_id = owner.json()['id']
    payload = {'display_names': {'schema_version': 1, 'values': {}}, 'result': {'blocks': [
        {'unit_id': str(w['unit']), 'since': '2020-01-01', 'owner_profile_ids': [owner_id]}]}}
    run = await rent_db.scalar(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,
        period_start,period_end,status,engine_version,snapshot_payload,snapshot_sha256,finalized_at,finalized_by)
        VALUES (:org,:property,'WEG_JAHRESABRECHNUNG','2025-01-01','2025-12-31','finalized','m4.20.0',
            CAST(:payload AS jsonb),:sha,now(),:admin) RETURNING id'''),
        {**w, 'payload': json.dumps(payload), 'sha': canonical_sha256(payload)})
    line = await rent_db.scalar(text('''INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,
        addressee_unit_id,addressee_since) VALUES (:org,:run,'SUBTOTAL','Unit amount',99,:unit,'2020-01-01') RETURNING id'''),
        {**w, 'run': run})
    await rent_db.commit()
    archive = await exported(w)
    files = unpack(archive)
    rows = [json.loads(row) for row in files['entities/settlement_line.jsonl'].splitlines()]
    archived = next(row for row in rows if row['id'] == str(line))
    assert archived['addressee_unit_id'] == str(w['unit']) and archived['addressee_since'] == '2020-01-01'
    await source_organization_deleted(rent_db, w['org'], w['admin'], import_target)
    async with api_client(import_target) as api:
        result = await api.post('/api/organizations/import', files={'file': ('block.tar.gz', archive)})
        assert result.status_code == 200, result.text
        ids = result.json()['id_map']
    restored = ids['settlement_run'][str(run)]
    unit = ids['unit'][str(w['unit'])]
    row = (await rent_db.execute(text('''SELECT addressee_unit_id::text,addressee_since,addressee_owner_profile_id,amount
        FROM settlement_line WHERE organization_id=:org AND settlement_run_id=CAST(:run AS uuid)'''),
        {**import_target, 'run': restored})).one()
    assert tuple(row) == (unit, date(2020, 1, 1), None, Decimal('99.00'))
    snapshot, sha = (await rent_db.execute(text('SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:id AS uuid)'),
                                         {'id': restored})).one()
    assert snapshot['result']['blocks'] == [{'unit_id': unit, 'since': '2020-01-01',
                                             'owner_profile_ids': [ids['owner_profile'][owner_id]]}]
    assert canonical_sha256(snapshot) == sha
    await rent_db.rollback()
