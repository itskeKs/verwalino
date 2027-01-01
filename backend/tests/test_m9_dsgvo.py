"""M9 DSGVO integration tests -- request_deletion / anonymize / export + RBAC.

Proves the ADR-0012 reconciliation against the live DB:
  * A retention-bound person (vendor of a confirmed cost entry) is RESTRICTED,
    never anonymized; the bound Beleg stays byte-for-byte unchanged (invariant).
  * An explicit anonymize on a bound person is refused (409) until retention.
  * An unbound person is anonymized immediately; PII is neutralized; idempotent.
  * A person with a live lease cannot be erased (409).
  * Endpoints are OWNER_ADMIN-only; tenant-isolated; unknown id -> 404.

The pure restrict/anonymize logic is unit-tested in tests/engine (engine.dsgvo);
here we test the service wiring + DB invariants.
"""

from __future__ import annotations

import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client
from tests.test_organization_export import export_store as export_store
from tests.person_retention_support import repayment_recipient, manual_cost_recipient


def evidence_year():
    """Evidence of six years ago is kept to the end of the year after next, evidence of three years before it expired last year.

    The database decides an erasure on its own day, so a test that needs one end ahead and one behind counts back from the year
    of the run; with fixed years it fails once the later end has passed (#1614)."""
    return date.today().year - 6


@pytest.mark.asyncio
@pytest.mark.parametrize('years_earlier,retained', [(0, True), (20, False)])
@pytest.mark.parametrize('operation', ['status', 'request-deletion'])
async def test_manual_invoice_and_service_years_share_the_existing_governing_deadline(
        rent_world, export_store, years_earlier, retained, operation):
    invoice_year = evidence_year() - years_earlier
    until = f'{invoice_year + 8}-12-31'
    async with api_client(rent_world) as api:
        person, cost = await manual_cost_recipient(api, rent_world['property'],
            invoice_year=invoice_year, service_year=invoice_year - 3)
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['person'] == {
            'count': 1, 'until': until, 'basis': 'GoBD / ADR-0012; required dependencies'}
        assert preview.json()['retention']['erased']['person'] == (2 if retained else 3)
        url = f"/api/dsgvo/persons/{person['id']}"
        result = await (api.get(url + '/status') if operation == 'status' else api.post(url + '/request-deletion'))
        assert result.status_code == 200, result.text
        if operation == 'request-deletion':
            assert result.json()['applied'] == ('RESTRICTED' if retained else 'ANONYMIZED')
        assert result.json()['governing_retention_until'] == until
        assert result.json()['decision'] == ('RESTRICT' if retained else 'ANONYMIZE_NOW')
        disclosure = await api.get(url + '/export')
        assert disclosure.status_code == 200, disclosure.text
        assert disclosure.json()['retention_bindings'] == [{'kind': 'COST_ENTRY_VENDOR',
            'entity_type': 'cost_entry', 'entity_id': cost['id'], 'retention_until': until}]
        assert disclosure.json()['person']['last_name'] == (
            'Anonymisiert' if operation == 'request-deletion' and not retained else person['last_name'])
        assert (await api.get(f"/api/cost-entries/{cost['id']}")).json() == cost


@pytest.mark.asyncio
@pytest.mark.parametrize('role', ['tenant', 'owner'])
async def test_booked_repayment_alone_restricts_person_in_status_command_and_export(rent_world, rent_db, export_store, role):
    async with api_client(rent_world) as api:
        person, payment = await repayment_recipient(api, rent_world['property'], role=role)
        evidence = text('SELECT row_to_json(t)::text FROM payment t WHERE id=CAST(:id AS uuid)')
        original = await rent_db.scalar(evidence, {'id': payment['id']})
        audit = text('SELECT row_to_json(t)::text FROM audit_event t WHERE entity_id=CAST(:id AS uuid) ORDER BY id')
        original_audit = (await rent_db.execute(audit, {'id': payment['id']})).scalars().all()
        await rent_db.rollback()
        url = f"/api/dsgvo/persons/{person['id']}"
        status = await api.get(url + '/status')
        assert status.status_code == 200, status.text
        assert status.json()['decision'] == 'RESTRICT'
        assert status.json()['bindings'] == [{'kind': 'BOOKED_PAYMENT', 'entity_type': 'payment',
            'entity_id': payment['id'], 'retention_until': payment['retention_until']}]
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['person']['count'] == 1
        assert preview.json()['retention']['retained']['person']['until'] == payment['retention_until']
        assert (await api.post(url + '/anonymize')).status_code == 409
        erased = await api.post(url + '/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'
        exported = await api.get(url + '/export')
        assert exported.status_code == 200, exported.text
        assert exported.json()['person']['last_name'] == person['last_name']
        assert exported.json()['retention_bindings'] == status.json()['bindings']
        assert (await api.get(f"/api/payments/{payment['id']}")).json() == payment
        assert await rent_db.scalar(evidence, {'id': payment['id']}) == original
        assert (await rent_db.execute(audit, {'id': payment['id']})).scalars().all() == original_audit
        await rent_db.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('role', ['tenant', 'owner'])
@pytest.mark.parametrize('legacy', [False, True], ids=['stored-date', 'missing-date'])
@pytest.mark.parametrize('value_date,retained', [('2026-02-01', True), ('2000-02-01', False)])
async def test_historical_payment_dates_agree_with_organization_preview(rent_world, rent_db, export_store, role, legacy, value_date, retained):
    async with api_client(rent_world) as api:
        person, payment = await repayment_recipient(api, rent_world['property'], role=role,
            value_date=value_date, book=not legacy)
        if legacy:
            # Schema-valid historical booking, not an edit of a frozen row.
            await rent_db.execute(text("UPDATE payment SET status='booked' WHERE id=CAST(:id AS uuid)"),
                                  {'id': payment['id']})
            await rent_db.commit()
        url = f"/api/dsgvo/persons/{person['id']}"
        state = await api.get(url + '/status')
        assert state.status_code == 200, state.text
        assert state.json()['bindings'][0]['retention_until'] == f'{int(value_date[:4]) + 8}-12-31'
        assert state.json()['decision'] == ('RESTRICT' if retained else 'ANONYMIZE_NOW')
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['erased']['person'] == (2 if retained else 3)
        result = await api.post(url + '/request-deletion')
        assert result.status_code == 200, result.text
        assert result.json()['applied'] == ('RESTRICTED' if retained else 'ANONYMIZED')


@pytest.fixture
def dsgvo_clock(monkeypatch):
    """The instant DsgvoService reads as "now" (ISO text: UTC, or with an offset such as +01:00)."""
    from datetime import datetime as real_datetime, timezone
    from app.services import dsgvo_service

    now = {'at': real_datetime.now(timezone.utc)}

    class Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return now['at']

    monkeypatch.setattr(dsgvo_service, 'datetime', Clock)

    def set_clock(iso):
        now['at'] = real_datetime.fromisoformat(iso).astimezone(timezone.utc)

    return set_clock


@pytest.mark.asyncio
@pytest.mark.parametrize('now,decision,purgeable', [
    ('2024-12-31T12:00:00+01:00', 'RESTRICT', False),
    ('2024-12-31T23:59:59+01:00', 'RESTRICT', False),
    ('2025-01-01T00:00:00+01:00', 'ANONYMIZE_NOW', True),
    ('2025-01-01T00:30:00+01:00', 'ANONYMIZE_NOW', True)],
    ids=['noon-on-the-last-day', 'last-second-of-the-last-day-in-berlin', 'first-second-after-it-in-berlin',
         'half-past-midnight-in-berlin'])
async def test_retention_expires_with_the_berlin_day_not_the_utc_date(
        rent_world, rent_db, export_store, dsgvo_clock, now, decision, purgeable):
    """#749: a booking of 15.03.2016 is retained to 2024-12-31 (end of its year + 8). The person is released on 2025-01-01
    in Germany, which begins at 2024-12-31 23:00 UTC; the UTC date of that first hour is still the last day of retention."""
    async with api_client(rent_world) as api:
        person, _ = await repayment_recipient(api, rent_world['property'], value_date='2016-03-15')
        dsgvo_clock(now)
        state = await api.get(f"/api/dsgvo/persons/{person['id']}/status")
        assert state.status_code == 200, state.text
        assert state.json()['governing_retention_until'] == '2024-12-31'
        assert (state.json()['decision'], state.json()['purgeable_now']) == (decision, purgeable)


async def person_retained_to(api, rent_db, w, bank, name, ends):
    """A person whose only retention evidence is a booked payment with the stored retention end `ends`."""
    person = await api.post('/api/persons', json={'last_name': name})
    assert person.status_code == 201, person.text
    tenant = await api.post('/api/tenant-profiles', json={'person_id': person.json()['id']})
    assert tenant.status_code == 201, tenant.text
    await rent_db.execute(text("""INSERT INTO payment(id,organization_id,property_id,bank_account_id,tenant_profile_id,
        direction,amount,value_date,payment_type,status,retention_until) VALUES (gen_random_uuid(),:org,:property,
        CAST(:bank AS uuid),CAST(:tenant AS uuid),'IN',10,'2026-02-01','KALTMIETE','booked',:ends)"""),
        {'org': w['org'], 'property': w['property'], 'bank': bank, 'tenant': tenant.json()['id'], 'ends': ends})
    await rent_db.commit()  # the next request waits for the locks of an open insert
    return person.json()['id']


async def stored_person(rent_db, person):
    await rent_db.rollback()
    return (await rent_db.execute(text(
        'SELECT last_name,anonymized_at,processing_restricted,deletion_requested_at FROM person WHERE id=CAST(:id AS uuid)'),
        {'id': person})).one()


@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['request-deletion', 'anonymize'])
async def test_a_privacy_command_answers_with_the_day_the_database_decided_on(
        rent_world, rent_db, export_store, dsgvo_clock, command):
    """#1363: the database decides a privacy command on the German day its transaction began, and the answer names that day,
    whatever the wall clock reads when the answer is put together. The retention end is the last retained day, so a person
    retained to today is released tomorrow.

    * A command begun before German midnight and answered half an hour after it: the person retained to today is still
      retained. The deletion request restricts and says so; the explicit anonymization is refused naming the end. The record
      is kept either way. The read-only preview of half past midnight is of the new day and names the release.
    * A command begun on the day after the end, answered by a wall clock that still reads the day before: the person is
      anonymized, and the answer says so."""
    from datetime import datetime, time, timedelta
    from app.engine.booking_day import BERLIN
    w = rent_world
    today = await rent_db.scalar(text("SELECT (now() AT TIME ZONE 'Europe/Berlin')::date"))
    await rent_db.rollback()
    async with api_client(w) as api:
        bank = await api.post('/api/bank-accounts', json={'property_id': str(w['property']), 'account_type': 'LAUFEND',
                                                         'label': 'Reference day', 'iban': 'DE89370400440532013000'})
        assert bank.status_code == 201, bank.text
        kept = await person_retained_to(api, rent_db, w, bank.json()['id'], 'Noch gebunden', today)
        expired = await person_retained_to(api, rent_db, w, bank.json()['id'], 'Frist abgelaufen', today - timedelta(days=1))

        dsgvo_clock(datetime.combine(today + timedelta(days=1), time(0, 30), BERLIN).isoformat())
        preview = await api.get(f'/api/dsgvo/persons/{kept}/status')
        assert preview.status_code == 200, preview.text
        assert (preview.json()['decision'], preview.json()['purgeable_now']) == ('ANONYMIZE_NOW', True)
        answer = await api.post(f'/api/dsgvo/persons/{kept}/{command}')
        if command == 'request-deletion':
            assert answer.status_code == 200, answer.text
            state = answer.json()
            assert (state['applied'], state['decision'], state['is_bound'], state['purgeable_now']) == (
                'RESTRICTED', 'RESTRICT', True, False)
            assert state['governing_retention_until'] == today.isoformat()
            assert (state['processing_restricted'], state['already_anonymized'], state['anonymized_at']) == (True, False, None)
        else:
            assert answer.status_code == 409, answer.text
            assert answer.json()['detail'] == f'Person ist aufbewahrungspflichtig gebunden bis {today.isoformat()}'
        row = await stored_person(rent_db, kept)
        assert (row.last_name, row.anonymized_at) == ('Noch gebunden', None)
        assert (row.processing_restricted, row.deletion_requested_at is not None) == (
            (True, True) if command == 'request-deletion' else (False, False))

        dsgvo_clock(datetime.combine(today - timedelta(days=1), time(12), BERLIN).isoformat())
        answer = await api.post(f'/api/dsgvo/persons/{expired}/{command}')
        assert answer.status_code == 200, answer.text
        state = answer.json()
        assert (state['applied'], state['decision'], state['is_bound'], state['purgeable_now']) == (
            'ANONYMIZED', 'ANONYMIZE_NOW', True, True)
        assert state['governing_retention_until'] == (today - timedelta(days=1)).isoformat()
        assert state['already_anonymized'] is True and state['anonymized_at'] is not None
        row = await stored_person(rent_db, expired)
        assert row.last_name == 'Anonymisiert' and row.anonymized_at is not None


@pytest.mark.asyncio
async def test_draft_payment_and_unbound_person_are_erasable(rent_world, export_store):
    async with api_client(rent_world) as api:
        draft_person, _ = await repayment_recipient(api, rent_world['property'], book=False)
        solo = await api.post('/api/persons', json={'last_name': 'Unbound comparison'})
        assert solo.status_code == 201, solo.text
        for person in (draft_person, solo.json()):
            url = f"/api/dsgvo/persons/{person['id']}"
            state = await api.get(url + '/status')
            assert state.status_code == 200, state.text
            assert state.json()['bindings'] == []
            assert state.json()['decision'] == 'ANONYMIZE_NOW'
            erased = await api.post(url + '/request-deletion')
            assert erased.status_code == 200, erased.text
            assert erased.json()['applied'] == 'ANONYMIZED'


@pytest.mark.asyncio
async def test_payment_retention_keeps_role_isolation_and_hidden_financial_access(rent_world, rent_db, export_store):
    w = rent_world
    async with api_client(w) as api, api_client(w, actor='clerk') as clerk, api_client(w, foreign=True) as foreign:
        person, payment = await repayment_recipient(api, w['property'])
        url = f"/api/dsgvo/persons/{person['id']}"
        for suffix, method in (('/status', 'get'), ('/export', 'get'), ('/request-deletion', 'post'), ('/anonymize', 'post')):
            assert (await getattr(clerk, method)(url + suffix)).status_code == 403
            assert (await getattr(foreign, method)(url + suffix)).status_code == 404
        scope = await rent_db.scalar(text("""INSERT INTO accounting_scope(organization_id,property_id,scope_type,
            label,valid_from,whole_property,origin,created_by) VALUES (:org,:property,'MIET','Privacy boundary',
            '2025-01-01',true,'REVIEWED',:admin) RETURNING id"""), w)
        params = {**w, 'scope': scope, 'bank': uuid.UUID(payment['bank_account_id']), 'payment': uuid.UUID(payment['id'])}
        await rent_db.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
            bank_account_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,:bank,'REVIEWED','Privacy test',:admin)"""), params)
        await rent_db.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
            payment_id,payment_bank_account_id,origin,reason,reviewed_by)
            VALUES (:org,:property,:scope,:payment,:bank,'REVIEWED','Privacy test',:admin)"""), params)
        await rent_db.commit()
        for suffix, method in (('/status', 'get'), ('/export', 'get'), ('/request-deletion', 'post'), ('/anonymize', 'post')):
            denied = await getattr(api, method)(url + suffix)
            assert denied.status_code == 409, denied.text
        await rent_db.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:admin,ARRAY['read'],:admin,'Privacy read only')"""), params)
        await rent_db.commit()
        state = await api.get(url + '/status')
        assert state.status_code == 200, state.text
        assert state.json()['decision'] == 'RESTRICT'
        assert (await api.get(url + '/export')).status_code == 409


@pytest.mark.asyncio
async def test_retention_catalog_and_raw_facts_remain_private(rent_db):
    categories = (await rent_db.execute(text('SELECT entity_type,kind FROM person_retention_categories()'))).all()
    assert {kind for _, kind in categories if kind} == {
        'COST_ENTRY_VENDOR', 'SETTLEMENT_ADDRESSEE', 'FINALIZED_OWNERSHIP', 'DUNNING', 'BOOKED_PAYMENT'}
    assert {entity for entity, _ in categories} == {'cost_entry', 'payment', 'settlement_run', 'settlement_line',
        'economic_plan', 'economic_plan_line', 'dunning_notice', 'invoice_document', 'letter_document'}
    for role in ('app_rw', 'app_worker', 'app_review'):
        for signature in ('person_retention_categories()', 'person_retention_bindings(uuid,uuid,text)',
                          'privacy_retention_facts(uuid,uuid)', 'privacy_retention_facts_before0159(uuid,uuid)',
                          'report_retention_recipients(jsonb)', 'retention_base_until(jsonb)', 'retention_source_until(text,jsonb)'):
            assert not await rent_db.scalar(text('SELECT has_function_privilege(:role,:signature,\'EXECUTE\')'),
                                           {'role': role, 'signature': signature})


@pytest.mark.asyncio
async def test_rental_addressee_keeps_the_existing_later_line_deadline(rent_world, rent_db, export_store):
    w, year = rent_world, evidence_year()
    until = f'{year + 8}-12-31'
    async with api_client(w) as api:
        response = await api.post('/api/persons', json={'last_name': 'Retained rental addressee'})
        assert response.status_code == 201, response.text
        person = response.json()['id']
        tenant = await api.post('/api/tenant-profiles', json={'person_id': person})
        assert tenant.status_code == 201, tenant.text
        run = await rent_db.scalar(text("""INSERT INTO settlement_run(organization_id,property_id,run_type,
            tenant_profile_id,period_start,period_end,status,engine_version)
            VALUES (:org,:property,'BK_MIETER',:tenant,:start,:end,'finalized','legacy') RETURNING id"""),
            {**w, 'tenant': uuid.UUID(tenant.json()['id']), 'start': date(year - 3, 1, 1), 'end': date(year - 3, 12, 31)})
        await rent_db.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,created_at)
            VALUES (:org,:run,'SUBTOTAL','Retained total',99,:created)"""), {**w, 'run': run, 'created': date(year, 6, 1)})
        await rent_db.commit()
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['person']['until'] == until
        state = await api.get(f'/api/dsgvo/persons/{person}/status')
        assert state.status_code == 200, state.text
        assert state.json()['bindings'] == [{'kind': 'SETTLEMENT_ADDRESSEE', 'entity_type': 'settlement_run',
            'entity_id': str(run), 'retention_until': until}]
        erased = await api.post(f'/api/dsgvo/persons/{person}/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'


@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['weg', 'plan'])
async def test_recipient_lines_use_their_own_evidence_dates_without_a_sibling_extension(
        rent_world, rent_db, export_store, family):
    from app.engine.canonical import canonical_sha256
    w, year = rent_world, evidence_year()
    expired, retained = f'{year + 5}-12-31', f'{year + 8}-12-31'
    async with api_client(w) as api:
        people, owners = [], []
        for name in ('Expired line recipient', 'Retained line recipient'):
            person = await api.post('/api/persons', json={'last_name': name})
            assert person.status_code == 201, person.text
            people.append(person.json())
            owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
            assert owner.status_code == 201, owner.text
            owners.append(uuid.UUID(owner.json()['id']))
        root_table, line_table = ('settlement_run', 'settlement_line') if family == 'weg' else ('economic_plan', 'economic_plan_line')
        fields = "run_type" if family == 'weg' else 'plan_year,reserve_contribution_total'
        values = "'WEG_JAHRESABRECHNUNG'" if family == 'weg' else f'{year - 3},0'
        root = await rent_db.scalar(text(f"""INSERT INTO {root_table}(organization_id,property_id,{fields},
            period_start,period_end,status,engine_version,snapshot_payload,snapshot_sha256)
            VALUES (:org,:property,{values},:start,:end,'finalized','legacy','{{}}',:sha) RETURNING id"""),
            {**w, 'sha': canonical_sha256({}), 'start': date(year - 3, 1, 1), 'end': date(year - 3, 12, 31)})
        recipient = 'addressee_owner_profile_id' if family == 'weg' else 'owner_profile_id'
        amount = 'amount' if family == 'weg' else 'planned_amount'
        for owner, written in ((owners[0], year - 3), (owners[1], year - 1), (owners[1], year)):
            await rent_db.execute(text(f"""INSERT INTO {line_table}(organization_id,{root_table}_id,{recipient},
                line_type,label,{amount},created_at) VALUES (:org,:root,:owner,'SUBTOTAL','Retained source',99,:created)"""),
                {**w, 'root': root, 'owner': owner, 'created': date(written, 6, 1)})
        await rent_db.commit()
        statement = text(f'SELECT row_to_json(t)::text FROM {line_table} t WHERE {root_table}_id=:root ORDER BY id')
        before = (await rent_db.execute(statement, {'root': root})).scalars().all()
        planned = (await rent_db.execute(text("SELECT identity,retention_until FROM organization_retention_plan(:org) WHERE entity='person'"), w)).all()
        assert {row.identity['id']: row.retention_until.isoformat() for row in planned} == {
            people[0]['id']: expired, people[1]['id']: retained}
        await rent_db.rollback()
        for person, until, outcome in ((people[0], expired, 'ANONYMIZED'), (people[1], retained, 'RESTRICTED')):
            url = f"/api/dsgvo/persons/{person['id']}"
            status = await api.get(url + '/status')
            assert status.status_code == 200, status.text
            assert status.json()['bindings'] == [{'kind': 'FINALIZED_OWNERSHIP', 'entity_type': root_table,
                'entity_id': str(root), 'retention_until': until}]
            erased = await api.post(url + '/request-deletion')
            assert erased.status_code == 200, erased.text
            assert erased.json()['applied'] == outcome
        assert (await rent_db.execute(statement, {'root': root})).scalars().all() == before
        await rent_db.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('document_years,years', [(None, 10), (4, 8), (14, 14)],
                         ids=['document-of-two-years-later', 'stored-end-before-the-cost', 'stored-end-after-the-cost'])
async def test_cost_and_original_dates_use_the_same_latest_evidence_deadline(
        rent_world, rent_db, export_store, document_years, years):
    import hashlib
    from app.core.storage import make_storage_key
    w, year = rent_world, evidence_year()
    until = f'{year + years}-12-31'
    async with api_client(w) as api:
        person, cost = await manual_cost_recipient(api, w['property'], invoice_year=year, service_year=year - 3)
        original = b'%PDF-1.4\nSynthetic retained invoice\n%%EOF'
        digest = hashlib.sha256(original).hexdigest()
        stored = export_store.put(make_storage_key(str(w['org']), digest), original, content_type='application/pdf')
        document = uuid.uuid4()
        await rent_db.execute(text("""INSERT INTO invoice_document(id,organization_id,cost_entry_id,uploaded_by,
            storage_backend,storage_uri,original_filename,mime_type,content_byte_size,content_sha256,version,
            chain_root_id,status,released_at,retention_until,created_at) VALUES (:doc,:org,:cost,:admin,'LOCAL_FS',
            :uri,'Synthetic.pdf','application/pdf',:size,:sha,1,:doc,'active',now(),:until,:created)"""),
            {**w, 'doc': document, 'cost': uuid.UUID(cost['id']), 'uri': stored.uri, 'size': len(original),
             'sha': digest, 'until': date(year + document_years, 12, 31) if document_years else None, 'created': date(year + 2, 6, 1)})
        await rent_db.commit()
        original_row = await rent_db.scalar(text('SELECT row_to_json(d)::text FROM invoice_document d WHERE id=:doc'), {'doc': document})
        await rent_db.rollback()
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['person']['until'] == until
        url = f"/api/dsgvo/persons/{person['id']}"
        status = await api.get(url + '/status')
        assert status.status_code == 200, status.text
        assert status.json()['governing_retention_until'] == until
        erased = await api.post(url + '/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'
        assert (await api.get(f"/api/cost-entries/{cost['id']}")).json() == cost
        assert await rent_db.scalar(text('SELECT row_to_json(d)::text FROM invoice_document d WHERE id=:doc'), {'doc': document}) == original_row
        assert hashlib.sha256(export_store.get(stored.uri)).hexdigest() == digest
        await rent_db.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('category,kind,entity', [
    ('cost', 'COST_ENTRY_VENDOR', 'cost_entry'),
    ('rental', 'SETTLEMENT_ADDRESSEE', 'settlement_run'),
    ('weg', 'FINALIZED_OWNERSHIP', 'settlement_run'),
    ('plan', 'FINALIZED_OWNERSHIP', 'economic_plan'),
    ('dunning', 'DUNNING', 'dunning_notice'),
])
async def test_original_categories_agree_in_disclosure_command_and_organization_plan(rent_world, rent_db, export_store, category, kind, entity):
    w = rent_world
    async with api_client(w) as api:
        person = await api.post('/api/persons', json={'first_name': 'Retained', 'last_name': 'Original category'})
        assert person.status_code == 201, person.text
        person_id = person.json()['id']
        tenant = await api.post('/api/tenant-profiles', json={'person_id': person_id})
        owner = await api.post('/api/owner-profiles', json={'person_id': person_id})
        assert tenant.status_code == owner.status_code == 201
        values = {**w, 'subject': uuid.UUID(person_id), 'recipient': uuid.UUID(tenant.json()['id']),
                  'owner': uuid.UUID(owner.json()['id'])}
        if category == 'cost':
            vendor = await rent_db.scalar(text('INSERT INTO vendor(organization_id,person_id) VALUES (:org,:subject) RETURNING id'), values)
            cost_category = await rent_db.scalar(text('SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1'))
            bound = await rent_db.scalar(text("""INSERT INTO cost_entry(organization_id,property_id,cost_category_id,
                cost_category_plan_version,vendor_id,invoice_date,service_period_from,service_period_to,
                gross_amount,tenant_apportionable,status,source) VALUES (:org,:property,:category,1,:vendor,
                '2026-01-01','2026-01-01','2026-12-31',99,'UMLAGEFAEHIG','confirmed','MANUAL') RETURNING id"""),
                {**values, 'category': cost_category, 'vendor': vendor})
        elif category in ('rental', 'weg'):
            bound = await rent_db.scalar(text("""INSERT INTO settlement_run(organization_id,property_id,run_type,
                period_start,period_end,tenant_profile_id,status,engine_version,snapshot_payload,snapshot_sha256)
                VALUES (:org,:property,:type,'2026-01-01','2026-12-31',:tenant,'finalized','legacy','{}',repeat('a',64)) RETURNING id"""),
                {**values, 'type': 'BK_MIETER' if category == 'rental' else 'WEG_JAHRESABRECHNUNG',
                 'tenant': values['recipient'] if category == 'rental' else None})
            if category == 'weg':
                # A line is kept eight years after the year it was written in, so it names that day (the default is the day of the run).
                await rent_db.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,
                    addressee_owner_profile_id,line_type,label,amount,created_at)
                    VALUES (:org,:bound,:owner,'SUBTOTAL','Original owner',99,'2026-12-31T12:00:00+01:00')"""),
                    {**values, 'bound': bound})
        elif category == 'plan':
            bound = await rent_db.scalar(text("""INSERT INTO economic_plan(organization_id,property_id,plan_year,
                period_start,period_end,reserve_contribution_total,status,engine_version,snapshot_payload,snapshot_sha256)
                VALUES (:org,:property,2026,'2026-01-01','2026-12-31',0,'finalized','legacy','{}',repeat('b',64)) RETURNING id"""), values)
            await rent_db.execute(text("""INSERT INTO economic_plan_line(organization_id,economic_plan_id,
                owner_profile_id,line_type,label,planned_amount,created_at)
                VALUES (:org,:bound,:owner,'SUBTOTAL','Original plan',99,'2026-12-31T12:00:00+01:00')"""),
                {**values, 'bound': bound})
        else:
            bound = await rent_db.scalar(text("""INSERT INTO dunning_notice(organization_id,tenant_profile_id,
                level,issue_date,due_date,principal_amount,fee_amount,total_amount,status,issued_at,issued_by)
                VALUES (:org,:recipient,1,'2026-01-01','2026-02-01',99,0,99,'issued',now(),:admin) RETURNING id"""), values)
        await rent_db.commit()
        original_sql = text(f'SELECT row_to_json(t)::text FROM {entity} t WHERE id=:bound')
        original = await rent_db.scalar(original_sql, {'bound': bound})
        facts = (await rent_db.execute(text('SELECT * FROM privacy_retention_facts(:org,:subject)'), values)).all()
        assert {(f.kind, f.entity, f.until_date) for f in facts} == {(entity, bound, date(2034, 12, 31))}
        org_person = (await rent_db.execute(text("SELECT * FROM organization_retention_plan(:org) WHERE entity='person'"), values)).mappings().all()
        assert any(row['identity']['id'] == person_id and row['retention_until'] == date(2034, 12, 31) for row in org_person)
        await rent_db.rollback()
        url = f'/api/dsgvo/persons/{person_id}'
        status = await api.get(url + '/status')
        assert status.status_code == 200, status.text
        assert status.json()['bindings'] == [{'kind': kind, 'entity_type': entity,
            'entity_id': str(bound), 'retention_until': '2034-12-31'}]
        erased = await api.post(url + '/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'
        assert await rent_db.scalar(original_sql, {'bound': bound}) == original
        await rent_db.rollback()

SYNC_URL = os.environ.get(
    "HV_DATABASE_URL_SYNC",
    "postgresql://app_migrator:migrator_secret@localhost:5433/hausverwaltung",
)


@pytest.fixture(scope="session")
def m9_dsgvo_seed(seed_data):
    """A bound vendor person, an unbound person, and a tenant with a live lease."""
    import psycopg2

    org_a = str(seed_data["org_a_id"])
    ids = {
        "prop": uuid.uuid4(),
        "unit": uuid.uuid4(),
        "person_vendor": uuid.uuid4(),
        "vendor": uuid.uuid4(),
        "cost_entry": uuid.uuid4(),
        "person_solo": uuid.uuid4(),
        "person_tenant": uuid.uuid4(),
        "tenant_profile": uuid.uuid4(),
        "lease": uuid.uuid4(),
    }

    conn = psycopg2.connect(SYNC_URL)
    conn.autocommit = False
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM cost_category WHERE code='GRUNDSTEUER' AND plan_version=1"
        )
        cost_category_id = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO property (id, organization_id, name, management_type) VALUES (%s,%s,%s,%s)",
            (str(ids["prop"]), org_a, "DSGVO Haus", "MIET"),
        )
        cur.execute(
            "INSERT INTO unit (id, organization_id, property_id, number, usage_type, area, heated_area, mea) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["unit"]), org_a, str(ids["prop"]), "D-1", "WOHNUNG", 70, 70, 400),
        )

        # --- Bound vendor: person -> vendor -> confirmed cost entry (2024) ---
        cur.execute(
            "INSERT INTO person (id, organization_id, first_name, last_name, email, street, zip_code, city, iban) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["person_vendor"]), org_a, "Vera", "Vendor", "vera@vendor.de",
             "Lieferweg 3", "10115", "Berlin", "DE89370400440532013000"),
        )
        cur.execute(
            "INSERT INTO vendor (id, organization_id, person_id) VALUES (%s,%s,%s)",
            (str(ids["vendor"]), org_a, str(ids["person_vendor"])),
        )
        cur.execute(
            "INSERT INTO cost_entry (id, organization_id, property_id, cost_category_id, "
            "cost_category_plan_version, vendor_id, invoice_date, service_period_from, "
            "service_period_to, gross_amount, tenant_apportionable, status, source, "
            "confirmed_at, confirmed_by) "
            "VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,'NICHT_UMLAGEFAEHIG','confirmed','MANUAL',now(),%s)",
            (str(ids["cost_entry"]), org_a, str(ids["prop"]), str(cost_category_id),
             str(ids["vendor"]), date(2024, 6, 1), date(2024, 1, 1), date(2024, 12, 31),
             Decimal("1190.00"), str(seed_data["user_a_admin_id"])),
        )

        # --- Unbound person (no roles, no records) ---
        cur.execute(
            "INSERT INTO person (id, organization_id, first_name, last_name, email, street, zip_code, city) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["person_solo"]), org_a, "Solo", "Solitaer", "solo@x.de",
             "Einzelweg 1", "20095", "Hamburg"),
        )

        # --- Tenant with a LIVE (open-ended) lease ---
        cur.execute(
            "INSERT INTO person (id, organization_id, first_name, last_name) VALUES (%s,%s,%s,%s)",
            (str(ids["person_tenant"]), org_a, "Tim", "Tenant"),
        )
        cur.execute(
            "INSERT INTO tenant_profile (id, organization_id, person_id) VALUES (%s,%s,%s)",
            (str(ids["tenant_profile"]), org_a, str(ids["person_tenant"])),
        )
        cur.execute(
            "INSERT INTO lease_agreement (id, organization_id, unit_id, tenant_profile_id, "
            "valid_from, valid_to, base_rent, advance_payment) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["lease"]), org_a, str(ids["unit"]), str(ids["tenant_profile"]),
             date(2025, 1, 1), None, Decimal("700.00"), Decimal("150.00")),
        )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {**seed_data, **{k: str(v) for k, v in ids.items()}}


class TestDsgvoStatusAndExport:
    @pytest.mark.asyncio
    async def test_status_bound_vendor_is_restrict(self, client_a_admin, m9_dsgvo_seed):
        r = await client_a_admin.get(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/status"
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["is_bound"] is True
        assert data["decision"] == "RESTRICT"
        assert data["purgeable_now"] is False
        # Retention = end of 2024 + 8 years -> 2032-12-31 (provisional rule).
        assert data["governing_retention_until"] == "2032-12-31"
        assert any(b["entity_type"] == "cost_entry" for b in data["bindings"])

    @pytest.mark.asyncio
    async def test_export_returns_roles_and_bindings(self, client_a_admin, m9_dsgvo_seed):
        r = await client_a_admin.get(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/export"
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["person"]["last_name"] == "Vendor"
        assert m9_dsgvo_seed["vendor"] in data["roles"]["vendor_ids"]
        assert len(data["retention_bindings"]) >= 1

    @pytest.mark.asyncio
    async def test_unknown_person_404(self, client_a_admin, m9_dsgvo_seed):
        r = await client_a_admin.get(f"/api/dsgvo/persons/{uuid.uuid4()}/status")
        assert r.status_code == 404


class TestDsgvoReconciliation:
    @pytest.mark.asyncio
    async def test_request_deletion_bound_restricts_and_keeps_beleg(
        self, client_a_admin, m9_dsgvo_seed, app_rw_session
    ):
        pid = m9_dsgvo_seed["person_vendor"]
        r = await client_a_admin.post(f"/api/dsgvo/persons/{pid}/request-deletion")
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["applied"] == "RESTRICTED"
        assert data["processing_restricted"] is True
        assert data["already_anonymized"] is False

        # Person PII is NOT anonymized (still bound).
        r = await client_a_admin.get(f"/api/dsgvo/persons/{pid}/export")
        assert r.json()["person"]["last_name"] == "Vendor"

        # INVARIANT: the bound cost entry is byte-for-byte unchanged.
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :o, true)"),
            {"o": str(m9_dsgvo_seed["org_a_id"])},
        )
        row = await app_rw_session.execute(
            text("SELECT gross_amount, status, vendor_id FROM cost_entry WHERE id = :id"),
            {"id": m9_dsgvo_seed["cost_entry"]},
        )
        gross, status, vendor_id = row.one()
        assert gross == Decimal("1190.00")
        assert status == "confirmed"
        assert str(vendor_id) == m9_dsgvo_seed["vendor"]

    @pytest.mark.asyncio
    async def test_anonymize_bound_rejected(self, client_a_admin, m9_dsgvo_seed):
        r = await client_a_admin.post(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/anonymize"
        )
        assert r.status_code == 409
        assert "2032-12-31" in r.json()["detail"]

    @pytest.mark.asyncio
    async def test_request_deletion_unbound_anonymizes_and_idempotent(
        self, client_a_admin, m9_dsgvo_seed
    ):
        pid = m9_dsgvo_seed["person_solo"]
        r = await client_a_admin.post(f"/api/dsgvo/persons/{pid}/request-deletion")
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["applied"] == "ANONYMIZED"
        assert data["already_anonymized"] is True

        # PII neutralized.
        exp = (await client_a_admin.get(f"/api/dsgvo/persons/{pid}/export")).json()
        assert exp["person"]["last_name"] == "Anonymisiert"
        assert exp["person"]["first_name"] == ""
        assert exp["person"]["email"] is None

        # Idempotent: a second request reports already-anonymized, no error.
        r2 = await client_a_admin.post(f"/api/dsgvo/persons/{pid}/request-deletion")
        assert r2.status_code == 200
        assert r2.json()["applied"] == "NONE_ALREADY_ANONYMIZED"

    @pytest.mark.asyncio
    async def test_active_relationship_blocks_erasure(self, client_a_admin, m9_dsgvo_seed):
        r = await client_a_admin.post(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_tenant']}/request-deletion"
        )
        assert r.status_code == 409
        assert "vertragliche" in r.json()["detail"].lower()


class TestDsgvoRbacAndIsolation:
    @pytest.mark.asyncio
    async def test_clerk_forbidden(self, client_a_clerk, m9_dsgvo_seed):
        r = await client_a_clerk.get(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/status"
        )
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_readonly_forbidden(self, client_a_readonly, m9_dsgvo_seed):
        r = await client_a_readonly.post(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/request-deletion"
        )
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_cross_org_404(self, client_b_admin, m9_dsgvo_seed):
        r = await client_b_admin.get(
            f"/api/dsgvo/persons/{m9_dsgvo_seed['person_vendor']}/status"
        )
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_an_issued_unit_notice_binds_each_frozen_owner_also_after_an_ownership_correction(rent_world, rent_db, export_store):
    """An unscoped unit notice for November 2026 binds both owners through 31.12.2035 after its 01.01.2027 issue.

    The notice keeps the owners it froze when issued (#1127). Carla's ownership is later corrected to start after the
    arrears fell due. Her binding and the issued notice survive her erasure request.
    """
    import json

    w = rent_world
    async with api_client(w) as api:
        owners = {}
        for name in ('Bernd', 'Carla'):
            person = await api.post('/api/persons', json={'first_name': name, 'last_name': 'Brandt'})
            assert person.status_code == 201, person.text
            owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
            assert owner.status_code == 201, owner.text
            # Both owners sold on 1 December 2026: a person who holds a unit today has an active relationship and is not erased.
            history = await rent_db.scalar(text("""INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,valid_to)
                VALUES (:org,:unit,CAST(:owner AS uuid),'2026-01-01','2026-12-01') RETURNING id"""), {**w, 'owner': owner.json()['id']})
            await rent_db.commit()  # an open transaction of this session would hold the next request of the API in a lock wait
            owners[name] = {'person': person.json()['id'], 'owner': owner.json()['id'], 'history': history}
        frozen = {'schema_version': 1, 'values': {
            'person_name': 'Bernd Brandt und Carla Brandt', 'person_address': '', 'organization_name': '',
            'owner_profile_ids': sorted(owners[name]['owner'] for name in owners)}}
        item = {'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026, 'period_month': 11, 'soll': '99.00', 'ist': '0.00',
                'open_amount': '99.00', 'due_date': '2026-11-02'}
        bound = await rent_db.scalar(text("""INSERT INTO dunning_notice(organization_id,unit_id,level,issue_date,due_date,
            period_start,period_end,principal_amount,fee_amount,total_amount,included_items,frozen_display_names,status,issued_at,issued_by)
            VALUES (:org,:unit,1,'2027-01-01','2027-02-01','2026-11-01','2026-11-30',
                99,0,99,CAST(:items AS jsonb),CAST(:frozen AS jsonb),'issued','2027-01-01 09:00:00+01',:admin)
            RETURNING id"""), {**w, 'items': json.dumps([item]), 'frozen': json.dumps(frozen)})
        await rent_db.commit()
        original_sql = text('SELECT row_to_json(t)::text FROM dunning_notice t WHERE id=:bound')
        original = await rent_db.scalar(original_sql, {'bound': bound})
        until = date(2035, 12, 31)
        for owner in owners.values():
            facts = (await rent_db.execute(text('SELECT * FROM privacy_retention_facts(:org,CAST(:subject AS uuid))'),
                                           {**w, 'subject': owner['person']})).all()
            assert {(f.kind, f.entity, f.until_date) for f in facts} == {('dunning_notice', bound, until)}
        plan = (await rent_db.execute(text("""SELECT entity,identity,retention_until FROM organization_retention_plan(:org)
            WHERE entity IN ('dunning_notice', 'owner_profile')"""), w)).mappings().all()
        kept = {(row['entity'], row['identity']['id']): row['retention_until'] for row in plan}
        assert kept[('dunning_notice', str(bound))] == until
        for owner in owners.values():
            assert kept[('owner_profile', owner['owner'])] == until
        # Without the catalog branch of revision 0230 the person would not be bound: the catalog before it has none.
        assert await rent_db.scalar(text("SELECT count(*) FROM person_retention_categories() WHERE retain_when LIKE '%unit_id%'")) == 1 + (
            await rent_db.scalar(text("SELECT count(*) FROM person_retention_categories_before0230() WHERE retain_when LIKE '%unit_id%'")))
        await rent_db.rollback()
        expected = [{'kind': 'DUNNING', 'entity_type': 'dunning_notice', 'entity_id': str(bound), 'retention_until': until.isoformat()}]
        for owner in owners.values():
            status = await api.get(f"/api/dsgvo/persons/{owner['person']}/status")
            assert status.status_code == 200, status.text
            assert (status.json()['decision'], status.json()['bindings']) == ('RESTRICT', expected)
        # Carla's start is corrected after the issue to a day after every item of the notice: the binding holds.
        carla = owners['Carla']
        url = f"/api/dsgvo/persons/{carla['person']}"
        corrected = await api.post(f"/api/ownership/{carla['history']}/correction", json={'valid_from': '2026-11-03', 'mea_share': '1'})
        assert corrected.status_code == 201, corrected.text
        status = await api.get(url + '/status')
        assert status.status_code == 200, status.text
        assert (status.json()['decision'], status.json()['bindings']) == ('RESTRICT', expected)
        erased = await api.post(url + '/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'
        assert await rent_db.scalar(original_sql, {'bound': bound}) == original
        await rent_db.rollback()


@pytest.mark.asyncio
async def test_a_finalized_statement_block_binds_both_frozen_owners_after_correction(rent_world, rent_db, export_store):
    import json
    from app.engine.canonical import canonical_sha256

    w = {**rent_world, 'property': uuid.uuid4(), 'unit': uuid.uuid4()}
    await rent_db.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Synthetic WEG','WEG')"), w)
    await rent_db.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
        VALUES (:unit,:org,:property,'2','WOHNUNG',100,100,1000)"""), w)
    await rent_db.commit()
    async with api_client(w) as api:
        owners = {}
        for name in ('Bernd', 'Carla'):
            person = await api.post('/api/persons', json={'first_name': name, 'last_name': 'Brandt'})
            assert person.status_code == 201, person.text
            owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
            assert owner.status_code == 201, owner.text
            # Both holdings ended before the erasure request. No active relationship masks the binding.
            history = await rent_db.scalar(text('''INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,valid_to)
                VALUES (:org,:unit,CAST(:owner AS uuid),'2020-01-01','2026-01-01') RETURNING id'''),
                {**w, 'owner': owner.json()['id']})
            await rent_db.commit()
            owners[name] = {'person': person.json()['id'], 'owner': owner.json()['id'], 'history': history}
        payload = {'display_names': {'schema_version': 1, 'values': {}}, 'result': {'blocks': [
            {'unit_id': str(w['unit']), 'since': '2020-01-01', 'owner_profile_ids': [v['owner'] for v in owners.values()]}]}}
        bound = await rent_db.scalar(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,
            period_start,period_end,status,engine_version,snapshot_payload,snapshot_sha256)
            VALUES (:org,:property,'WEG_JAHRESABRECHNUNG','2025-01-01','2025-12-31','finalized','m4.20.0',
                CAST(:payload AS jsonb),:sha) RETURNING id'''),
            {**w, 'payload': json.dumps(payload), 'sha': canonical_sha256(payload)})
        await rent_db.execute(text('''INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,
            addressee_unit_id,addressee_since,created_at) VALUES (:org,:bound,'SUBTOTAL','Unit amount',99,:unit,'2020-01-01','2026-03-15')'''),
            {**w, 'bound': bound})
        await rent_db.commit()
        original_sql = text('SELECT row_to_json(t)::text FROM settlement_run t WHERE id=:bound')
        original = await rent_db.scalar(original_sql, {'bound': bound})
        await rent_db.rollback()
        expected = [{'kind': 'FINALIZED_OWNERSHIP', 'entity_type': 'settlement_run', 'entity_id': str(bound),
                     'retention_until': '2034-12-31'}]
        for owner in owners.values():
            response = await api.get(f"/api/dsgvo/persons/{owner['person']}/status")
            assert response.status_code == 200, response.text
            assert (response.json()['decision'], response.json()['bindings']) == ('RESTRICT', expected)
        carla = owners['Carla']
        corrected = await api.post(f"/api/ownership/{carla['history']}/correction", json={'valid_from': '2021-01-01', 'mea_share': '1'})
        assert corrected.status_code == 201, corrected.text
        url = f"/api/dsgvo/persons/{carla['person']}"
        status = await api.get(url + '/status')
        assert status.status_code == 200, status.text
        assert (status.json()['decision'], status.json()['bindings']) == ('RESTRICT', expected)
        assert (await api.post(url + '/anonymize')).status_code == 409
        erased = await api.post(url + '/request-deletion')
        assert erased.status_code == 200, erased.text
        assert erased.json()['applied'] == 'RESTRICTED'
        disclosure = await api.get(url + '/export')
        assert disclosure.status_code == 200, disclosure.text
        assert disclosure.json()['person']['last_name'] == 'Brandt'
        assert await rent_db.scalar(original_sql, {'bound': bound}) == original
        await rent_db.rollback()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_computed_statement_restricts_both_former_owners_after_correction(rent_world, rent_db, export_store, monkeypatch):
    from app.services import weg_settlement_service
    from tests.test_m4_weg import _single_unit_weg, _draft_run, _finalize_statement

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    async with api_client(rent_world) as api:
        w = await _single_unit_weg(api, rent_world, co_owner=True)
        run = await _draft_run(api, w, w['plan'], 2025)
        await _finalize_statement(api, run)
        rows = (await rent_db.execute(text("""SELECT h.id,h.owner_profile_id::text,p.person_id
            FROM ownership_history h JOIN owner_profile p ON p.id=h.owner_profile_id WHERE h.unit_id=:unit"""),
            {'unit': uuid.UUID(w['unit'])})).all()
        await rent_db.rollback()
        assert len(rows) == 2
        for history, owner, person in rows:
            response = await api.patch(f'/api/ownership/{history}', json={'valid_to': '2025-12-31'})
            assert response.status_code == 200, response.text

            async def check_binding(person):
                response = await api.get(f'/api/dsgvo/persons/{person}/status')
                assert response.status_code == 200, response.text
                assert response.json()['decision'] == 'RESTRICT'
                assert any(b['kind'] == 'FINALIZED_OWNERSHIP' and b['entity_id'] == run for b in response.json()['bindings'])
                assert (await api.post(f'/api/dsgvo/persons/{person}/anonymize')).status_code == 409

            await check_binding(person)
            if owner == w['carla']:
                corrected = await api.post(f'/api/ownership/{history}/correction',
                    json={'valid_from': '2021-01-01', 'mea_share': '50'})
                assert corrected.status_code == 201, corrected.text
                await check_binding(person)
