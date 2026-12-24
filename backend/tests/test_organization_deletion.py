"""Organization erasure preserves immutable records and ends all access."""
from datetime import date, datetime, timedelta, timezone
import json
import asyncio
import uuid

import pytest
import pytest_asyncio

from sqlalchemy import text

from app.services.organization_deletion_service import ERASURE_SCRUB_COLUMNS
from tests.test_rent_changes import rent_db as rent_db, rent_world as base_rent_world, api_client  # noqa: F401
from tests.test_organization_export import export_store as export_store
from tests.payment_reversal_support import book_then_reverse, payment_clock as payment_clock  # noqa: F401


@pytest_asyncio.fixture
async def rent_world(base_rent_world, rent_db):  # noqa: F811
    rent_db.info['erasure_test_organizations'] = [base_rent_world['org'], base_rent_world['foreign_org']]
    return base_rent_world


@pytest_asyncio.fixture(autouse=True)
async def isolate_erasure_decisions(rent_db):
    # Pure scrub tests create no lifecycle rows. DB tests own only these UUIDs;
    # never delete new rows belonging to another test/session.
    try:
        yield
    finally:
        await rent_db.rollback()
        organizations = rent_db.info.get('erasure_test_organizations', [])
        if organizations:
            async with rent_db.begin():
                await rent_db.execute(text("SET LOCAL lock_timeout='1s'"))
                await rent_db.execute(text('''DELETE FROM organization_deletion WHERE organization_id IN (
                    SELECT organization_id FROM organization_deletion
                    WHERE organization_id=ANY(CAST(:orgs AS uuid[])) FOR UPDATE NOWAIT)'''), {'orgs': organizations})


async def assert_no_person_marker(db, org, marker):
    tables = (await db.execute(text('''SELECT c.relname FROM pg_class c
      JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r'
      AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid
        AND a.attname='organization_id' AND NOT a.attisdropped)'''))).scalars().all()
    for name in tables:
        rows = (await db.execute(text(f'SELECT to_jsonb(t)::text FROM public."{name}" t WHERE organization_id=:org'),
                                 {'org': org})).scalars().all()
        assert all(marker not in row for row in rows), name


@pytest_asyncio.fixture
async def reserve_erasure_db(rent_db, export_store):
    # Release test transactions before export_store's synchronous cleanup, even
    # when an assertion fails; its TRUNCATE must not wait on this connection.
    try:
        yield rent_db
    finally:
        await rent_db.rollback()


async def import_erasure_payments(api, w, *, db=None, scope=None):
    """Create real imported rent vouchers with unknown counterparty identities."""
    bank = await api.post('/api/bank-accounts', json={
        'property_id': str(w['property']), 'account_type': 'LAUFEND',
        'label': 'Private account holder', 'iban': 'DE89370400440532013000',
        'bic': 'COBADEFFXXX', 'bank_name': 'Private bank contact'})
    assert bank.status_code == 201, bank.text
    bank_id = bank.json()['id']
    if scope:
        await db.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
            bank_account_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,CAST(:bank AS uuid),
            'REVIEWED','Bank erasure',:admin)"""), {**w, 'scope': scope, 'bank': bank_id})
        await db.commit()
    statement = ('Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck;Währung\n'
        '01.02.2026;01.02.2026;700,00;Unregistered Payer;DE89370400440532013000;Private rent reference;EUR\n'
        '02.02.2026;02.02.2026;125,00;Another Payer;DE89370400440532013000;Private draft reference;EUR\n'
        '03.02.2026;03.02.2026;15,00;Unlinked Payer;;Private unassigned reference;EUR\n').encode()
    imported = await api.post(f'/api/bank-accounts/{bank_id}/imports', params={'dry_run': 'false'},
        files={'file': ('erasure.csv', statement, 'text/csv')})
    assert imported.status_code == 200, imported.text
    page = await api.get('/api/bank-transactions', params={'bank_account_id': bank_id})
    assert page.status_code == 200, page.text
    transactions = {row['amount']: row for row in page.json()['items']}
    payments = {}
    for amount in ('700.00', '125.00'):
        assigned = await api.post(f"/api/bank-transactions/{transactions[amount]['id']}/assign", json={'lines': [{
            'payment_type': 'KALTMIETE', 'amount': amount, 'tenant_profile_id': str(w['tenant']),
            'lease_agreement_id': str(w['lease']), 'period_year': 2026, 'period_month': 2}]})
        assert assigned.status_code == 200, assigned.text
        payments[amount] = assigned.json()['payments'][0]['id']
        assert assigned.json()['payments'][0]['status'] == 'booked'
    return bank_id, transactions, payments


async def test_due_erasure_retains_finalized_commercial_rules_and_foreign_financial_evidence(rent_world, reserve_erasure_db):
    from app.engine.canonical import canonical_json, canonical_sha256
    from app.services.organization_deletion_service import run_deletion
    from tests.commercial_preallocation_support import commercial_property, commercial_rule, REASON
    db, w = reserve_erasure_db, rent_world
    async with api_client(w) as api, api_client(w, foreign=True) as foreign:
        data = await commercial_property(api)
        other = await commercial_property(foreign)
        for client, sample in ((api, data), (foreign, other)):
            answer = await client.post(f"/api/settlements/{sample['rows'][0]['run']['id']}/finalize",
                json={'commercial_preallocations': [commercial_rule(sample)]})
            assert answer.status_code == 200, answer.text
        run_id = uuid.UUID(data['rows'][0]['run']['id'])
        frozen = (await db.execute(text('SELECT snapshot_payload,snapshot_sha256,total_cost FROM settlement_run WHERE id=:run'), {'run': run_id})).one()
        rule = await db.scalar(text('SELECT to_jsonb(r) FROM commercial_preallocation r WHERE organization_id=:org'), w)
        assert await db.scalar(text("SELECT disposition FROM organization_retention_catalog() WHERE entity='commercial_preallocation'")) == 'retain'
        retained = (await db.execute(text("SELECT identity FROM organization_retention_plan(:org) WHERE entity='commercial_preallocation'"), w)).scalars().all()
        assert {'id': rule['id']} in retained
        foreign_before = {}
        for table in ('commercial_preallocation', 'cost_entry', 'settlement_run', 'settlement_line'):
            foreign_before[table] = (await db.execute(text(f'SELECT to_jsonb(t) FROM {table} t WHERE organization_id=:org ORDER BY id'),
                {'org': w['foreign_org']})).scalars().all()
        await db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        answer = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})
        assert answer.status_code == 200, answer.text
    async with db.begin():
        assert await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    after = (await db.execute(text('SELECT snapshot_payload,snapshot_sha256,total_cost FROM settlement_run WHERE id=:run'), {'run': run_id})).one()
    assert canonical_json(after[0]) == canonical_json(frozen[0])
    assert canonical_sha256(after[0]) == after[1] == frozen[1]
    assert after[2] == frozen[2] == 600
    assert after[0]['inputs']['cost_positions'][0]['commercial_reason'] == REASON
    assert await db.scalar(text('SELECT to_jsonb(r) FROM commercial_preallocation r WHERE organization_id=:org'), w) == rule
    for table, original in foreign_before.items():
        assert (await db.execute(text(f'SELECT to_jsonb(t) FROM {table} t WHERE organization_id=:org ORDER BY id'),
            {'org': w['foreign_org']})).scalars().all() == original


async def test_cost_bank_evidence_inherits_retention_without_retaining_unassigned_lines(rent_world, reserve_erasure_db):
    from tests.test_bank_transaction_assign import cost_assignment_graph
    from app.services.organization_deletion_service import run_deletion
    db, w = reserve_erasure_db, rent_world
    async with api_client(w) as api:
        cost, bank, tids = await cost_assignment_graph(api, w['property'])
        rows = (await db.execute(text("SELECT entity,identity,retention_until FROM organization_retention_plan(:org) WHERE entity IN ('cost_entry','bank_transaction')"), w)).all()
        retained = {(row.entity, row.identity['id']): row.retention_until for row in rows}
        assert retained['bank_transaction', tids[0]] == retained['cost_entry', cost]
        assert ('bank_transaction', tids[1]) not in retained
        await db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with db.begin():
        assert await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    kept = (await db.execute(text('SELECT id,cost_entry_id,amount FROM bank_transaction WHERE bank_account_id=CAST(:bank AS uuid)'), {'bank': bank})).one()
    assert str(kept.id) == tids[0] and str(kept.cost_entry_id) == cost and kept.amount == -60


async def test_reversal_of_an_old_payment_is_retained_to_its_own_deadline_through_cooling_off_and_erasure(
        rent_world, reserve_erasure_db, payment_clock):
    from app.services.organization_deletion_service import run_deletion
    db, w = reserve_erasure_db, rent_world
    async with api_client(w) as api:
        bank = await api.post('/api/bank-accounts', json={
            'property_id': str(w['property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Reversal retention bank'})
        assert bank.status_code == 201, bank.text
        rent = {'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '700.00', 'value_date': '2016-03-15',
                'payment_type': 'KALTMIETE', 'tenant_profile_id': str(w['tenant']),
                'lease_agreement_id': str(w['lease']), 'period_year': 2016, 'period_month': 3}
        original, storno = await book_then_reverse(
            api, rent, payment_clock, booked_on='2016-03-16T09:00:00', reversed_on='2026-11-08T09:00:00')
        spare = await api.post('/api/payments', json=rent)
        assert spare.status_code == 201, spare.text
        assert (await api.post(f"/api/payments/{spare.json()['id']}/book")).status_code == 200
        rows = (await db.execute(text("""SELECT entity,identity,retention_until FROM organization_retention_plan(:org)
            WHERE entity IN ('payment','person')"""), w)).all()
        until = {(row.entity, row.identity['id']): row.retention_until for row in rows}
        # A booked 2016 payment that was not reversed expired with 2024. The Storno of 2026 and the tenant
        # it names are retained to 2034, and so is the original it requires; the original's stored date is unchanged.
        assert until['payment', spare.json()['id']] == date(2024, 12, 31)
        assert until['payment', storno['id']] == until['payment', original['id']] == date(2034, 12, 31)
        assert until['person', str(w['person'])] == date(2034, 12, 31)
        assert [await db.scalar(text('SELECT retention_until FROM payment WHERE id=CAST(:id AS uuid)'), {'id': row['id']})
                for row in (original, storno)] == [date(2024, 12, 31), date(2034, 12, 31)]
        await db.rollback()
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['payment']['until'] == '2034-12-31'
        confirmed = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})
        assert confirmed.status_code == 200, confirmed.text
        # Inside the cooling-off period the organization is read-only: no further Storno, no new anchor.
        refused = await api.post(f"/api/payments/{spare.json()['id']}/reverse")
        assert refused.status_code == 409, refused.text
        assert await db.scalar(text('SELECT count(*) FROM payment WHERE reverses_id=CAST(:id AS uuid)'),
                               {'id': spare.json()['id']}) == 0
    before = (await db.execute(text('SELECT id,retention_until,value_date,booked_at FROM payment WHERE id=ANY(CAST(:ids AS uuid[])) ORDER BY id'),
                               {'ids': [original['id'], storno['id']]})).all()
    await db.rollback()
    async with db.begin():
        assert await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert (await db.execute(text('SELECT id,retention_until,value_date,booked_at FROM payment WHERE id=ANY(CAST(:ids AS uuid[])) ORDER BY id'),
                             {'ids': [original['id'], storno['id']]})).all() == before
    assert await db.scalar(text('SELECT last_name FROM person WHERE id=:person'), w) == 'T23 tenant'


async def test_the_unit_a_booked_payment_names_is_retained_with_it_through_erasure(
        rent_world, reserve_erasure_db, payment_clock):
    """#1124: the composite key makes the unit a required dependency of the retained payment, so the erasure keeps it."""
    from app.services.organization_deletion_service import run_deletion
    db, w = reserve_erasure_db, rent_world
    owner, person = uuid.uuid4(), uuid.uuid4()
    await db.execute(text("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Olga','Owner')"),
                     {'person': person, 'org': w['org']})
    await db.execute(text("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)"),
                     {'owner': owner, 'org': w['org'], 'person': person})
    await db.commit()
    async with api_client(w) as api:
        weg = await api.post('/api/properties', json={'name': 'Unit retention WEG', 'management_type': 'WEG'})
        assert weg.status_code == 201, weg.text
        units = {}
        for name in ('named', 'unnamed'):
            unit = await api.post('/api/units', json={'property_id': weg.json()['id'], 'number': name, 'usage_type': 'WOHNUNG', 'area': '50'})
            assert unit.status_code == 201, unit.text
            units[name] = unit.json()['id']
            ownership = await api.post('/api/ownership', json={'unit_id': units[name], 'owner_profile_id': str(owner), 'valid_from': '2020-01-01'})
            assert ownership.status_code == 201, ownership.text
        bank = await api.post('/api/bank-accounts', json={'property_id': weg.json()['id'], 'account_type': 'LAUFEND',
                                                          'iban': 'DE89370400440532013000', 'label': 'Unit retention bank'})
        assert bank.status_code == 201, bank.text
        payment_clock('2026-03-03T09:00:00')
        created = await api.post('/api/payments', json={
            'bank_account_id': bank.json()['id'], 'direction': 'IN', 'amount': '40.00', 'value_date': '2026-03-02',
            'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': str(owner), 'period_year': 2026, 'period_month': 3,
            'unit_id': units['named']})
        assert created.status_code == 201, created.text
        booked = await api.post(f"/api/payments/{created.json()['id']}/book")
        assert booked.status_code == 200, booked.text
        rows = (await db.execute(text("""SELECT entity,identity,retention_until FROM organization_retention_plan(:org)
            WHERE entity IN ('payment','unit')"""), w)).all()
        until = {(row.entity, row.identity['id']): row.retention_until for row in rows}
        # The booked payment of 2026 is retained to 2034, and the unit it names is retained to the same day with it.
        assert until['payment', created.json()['id']] == until['unit', units['named']] == date(2034, 12, 31)
        assert ('unit', units['unnamed']) not in until
        await db.rollback()
        confirmed = await api.post('/api/organizations/deletion')
        assert confirmed.status_code == 200, confirmed.text
        confirmed = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})
        assert confirmed.status_code == 200, confirmed.text
    await db.rollback()
    async with db.begin():
        assert await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert (await db.scalar(text('SELECT unit_id::text FROM payment WHERE id=CAST(:id AS uuid)'), {'id': created.json()['id']})) == units['named']
    assert (await db.scalar(text('SELECT count(*) FROM unit WHERE id=CAST(:id AS uuid)'), {'id': units['named']})) == 1


@pytest.mark.parametrize('scoped', [False, True], ids=['booked', 'scope-bound-vouchers'])
async def test_erasure_keeps_the_text_of_imported_bank_lines_that_retained_vouchers_need(
        rent_world, reserve_erasure_db, scoped):
    """Owner decision of 2026-11-08 on #419: evidence of a booking inside its retention keeps its text, locked, until the end."""
    from sqlalchemy.exc import DBAPIError
    from app.services.organization_deletion_service import retained_hash, run_deletion
    db, w = reserve_erasure_db, rent_world
    if scoped:
        scope = await db.scalar(text("""INSERT INTO accounting_scope(organization_id,property_id,scope_type,
            label,valid_from,whole_property,origin,created_by) VALUES (:org,:property,'MIET',
            'Bank erasure scope','2025-01-01',true,'REVIEWED',:admin) RETURNING id"""), w)
        await db.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:admin,ARRAY['read','prepare','confirm','approve','export'],:admin,'Bank erasure')"""),
            {**w, 'scope': scope})
        await db.commit()
    async with api_client(w) as api, api_client(w, foreign=True) as foreign:
        bank, transactions, payments = await import_erasure_payments(api, w, db=db, scope=scope if scoped else None)
        foreign_world = {key: w['foreign_' + key] for key in ('property', 'tenant', 'lease')}
        foreign_bank, _, _ = await import_erasure_payments(foreign, foreign_world)
        await db.rollback()
        # Deleting a referenced line cannot silently create a dangling voucher.
        with pytest.raises(DBAPIError) as refused:
            async with db.begin_nested():
                await db.execute(text('DELETE FROM bank_transaction WHERE organization_id=:org AND id=CAST(:id AS uuid)'),
                    {**w, 'id': transactions['700.00']['id']})
        assert refused.value.orig.sqlstate == '23503'
        assert refused.value.orig.__cause__.constraint_name == 'fk_payment_bank_transaction_coherence'
        before = (await db.execute(text('SELECT to_jsonb(p) FROM payment p WHERE organization_id=:org'), w)).scalars().all()
        before_account = await db.scalar(text('SELECT to_jsonb(b) FROM bank_account b WHERE id=CAST(:id AS uuid)'), {'id': bank})
        before_lines = (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org'), w)).scalars().all()
        foreign_before = (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org ORDER BY id'),
            {'org': w['foreign_org']})).scalars().all()
        foreign_account = await db.scalar(text('SELECT to_jsonb(b) FROM bank_account b WHERE id=CAST(:id AS uuid)'), {'id': foreign_bank})
        bindings = (await db.execute(text('SELECT to_jsonb(b) FROM accounting_scope_binding b WHERE organization_id=:org ORDER BY id'), w)).scalars().all()
        assert {row['payment_id'] for row in bindings if row['payment_id']} == (set(payments.values()) if scoped else set())
        await db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with db.begin():
        assert await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    after = (await db.execute(text('SELECT to_jsonb(p) FROM payment p WHERE organization_id=:org'), w)).scalars().all()
    expected = [row for row in before if scoped or row['status'] == 'booked']
    assert {row['id']: row for row in after} == {row['id']: row for row in expected}
    assert {row['id']: retained_hash('payment', row) for row in after} == {
        row['id']: retained_hash('payment', row) for row in expected}
    lines = (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org'), w)).scalars().all()
    # The 15.00 line no retained record needs is gone; the two lines the booked payments name remain.
    assert {row['id'] for row in lines} == {row['bank_transaction_id'] for row in expected}
    assert transactions['15.00']['id'] not in {row['id'] for row in lines}
    # By hand: a booking of 2026 is retained to 2034-12-31, long after the day of this run, so the line it names is
    # readable for the operator until then, byte for byte, and unknown values were never replaced.
    texts = {transactions['700.00']['id']: ('Unregistered Payer', 'DE89370400440532013000', 'Private rent reference'),
             transactions['125.00']['id']: ('Another Payer', 'DE89370400440532013000', 'Private draft reference')}
    for row in lines:
        original = next(item for item in before_lines if item['id'] == row['id'])
        assert row == original
        assert row['bank_account_id'] == bank
        assert (row['counterparty_name'], row['counterparty_iban'], row['purpose']) == texts[row['id']]
    state = await db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w)
    # Never earlier than the bookings' 2034-12-31; a scope binding made later in the year than that anchor can only extend it.
    assert {item['id'] for item in state['retained']['bank_transaction']} == set(texts)
    assert all(item['until'] >= '2034-12-31' for item in state['retained']['bank_transaction'])
    for row in lines:
        # The retained-record hash of the line covers its three text columns: the default one, which leaves them out, differs.
        recorded = state['record_hashes']['bank_transaction:' + json.dumps({'id': row['id']}, separators=(',', ':'))]
        assert recorded == retained_hash('bank_transaction', row, keep_text=True) != retained_hash('bank_transaction', row)
    # A second run finds the erasure done and changes nothing.
    await db.rollback()
    async with db.begin():
        assert not await run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=9))
    assert {row['id']: row for row in (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org'), w)).scalars()} == {
        row['id']: row for row in lines}
    assert await db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w) == state
    await db.rollback()
    # Only the operator reaches the line now: its former owner has no session, and another organization's administrator
    # neither lists it nor finds a trace of it.
    async with api_client(w) as former_owner, api_client(w, foreign=True) as foreign:
        assert (await former_owner.get('/api/bank-transactions', params={'status': 'ALL'})).status_code == 401
        listing = await foreign.get('/api/bank-transactions', params={'status': 'ALL', 'limit': 100})
        assert listing.status_code == 200, listing.text
        assert {row['id'] for row in listing.json()['items']}.isdisjoint({row['id'] for row in lines})
    account = await db.scalar(text('SELECT to_jsonb(b) FROM bank_account b WHERE id=CAST(:id AS uuid)'), {'id': bank})
    assert account == before_account
    assert account['account_type'] == 'LAUFEND'
    assert (await db.execute(text('SELECT to_jsonb(b) FROM accounting_scope_binding b WHERE organization_id=:org ORDER BY id'), w)).scalars().all() == bindings
    assert (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org ORDER BY id'),
        {'org': w['foreign_org']})).scalars().all() == foreign_before
    assert await db.scalar(text('SELECT to_jsonb(b) FROM bank_account b WHERE id=CAST(:id AS uuid)'), {'id': foreign_bank}) == foreign_account
    assert await db.scalar(text('''SELECT count(*) FROM payment p LEFT JOIN bank_transaction b
        ON (b.organization_id,b.bank_account_id,b.id)=(p.organization_id,p.bank_account_id,p.bank_transaction_id)
        WHERE p.organization_id=:org AND p.bank_transaction_id IS NOT NULL AND b.id IS NULL'''), w) == 0
    await db.rollback()


BANK_IBAN = 'DE02120300000000202051'


# The retention end is a German calendar day (#749): the run of 2035-01-01 00:30 Europe/Berlin (CET, +01:00) is at
# 2034-12-31 23:30 UTC, and the line is then past its end, though the UTC date is still the last day.
@pytest.mark.parametrize('run,text_kept', [
    (datetime(2034, 12, 31, 12, tzinfo=timezone.utc), True),
    (datetime(2034, 12, 31, 22, 59, 59, tzinfo=timezone.utc), True),
    (datetime(2034, 12, 31, 23, 0, tzinfo=timezone.utc), False),
    (datetime(2034, 12, 31, 23, 30, tzinfo=timezone.utc), False),
    (datetime(2035, 1, 1, 12, tzinfo=timezone.utc), False)],
    ids=['on-the-last-day-of-retention', 'last-second-of-the-last-day-in-berlin',
         'first-second-of-the-day-after-in-berlin', 'half-past-midnight-in-berlin', 'the-day-after'])
async def test_erasure_keeps_bank_text_to_the_latest_dependent_end_and_scrubs_it_after(
        rent_world, reserve_erasure_db, payment_clock, run, text_kept):
    """#1056: whether a retained bank line still shows its text is decided by its retention end on the Berlin day of the run."""
    from app.services.organization_deletion_service import retained_hash, run_deletion
    db, w = reserve_erasure_db, rent_world
    statement = ('Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck;Währung\n'
        f'15.03.2016;15.03.2016;500,00;Erna Alt;{BANK_IBAN};Miete 03/2016;EUR\n'
        f'15.04.2016;15.04.2016;510,00;Rudi Storno;{BANK_IBAN};Miete 04/2016;EUR\n'
        f'01.03.2026;01.03.2026;650,00;Lisa Beispiel;{BANK_IBAN};Miete 03/2026;EUR\n'
        '01.04.2026;01.04.2026;640,00;Nadja Namenlos;;;EUR\n'
        '03.04.2026;03.04.2026;15,00;Unlinked Payer;;Private unassigned reference;EUR\n').encode()
    texts = {'500.00': ('Erna Alt', BANK_IBAN, 'Miete 03/2016'), '510.00': ('Rudi Storno', BANK_IBAN, 'Miete 04/2016'),
             '650.00': ('Lisa Beispiel', BANK_IBAN, 'Miete 03/2026'), '640.00': ('Nadja Namenlos', None, None)}
    async with api_client(w) as api:
        unit = await api.post('/api/units', json={'property_id': str(w['property']), 'number': '2016', 'usage_type': 'WOHNUNG', 'area': '60'})
        assert unit.status_code == 201, unit.text
        old_lease = await api.post('/api/leases', json={'unit_id': unit.json()['id'], 'tenant_profile_id': str(w['tenant']),
            'valid_from': '2016-01-01', 'base_rent': '500.00', 'advance_payment': '100.00'})
        assert old_lease.status_code == 201, old_lease.text
        bank = await api.post('/api/bank-accounts', json={'property_id': str(w['property']), 'account_type': 'LAUFEND',
                                                          'iban': 'DE89370400440532013000', 'label': 'Bank text retention'})
        assert bank.status_code == 201, bank.text
        imported = await api.post(f"/api/bank-accounts/{bank.json()['id']}/imports", params={'dry_run': 'false'},
                                  files={'file': ('text.csv', statement, 'text/csv')})
        assert imported.status_code == 200, imported.text
        page = await api.get('/api/bank-transactions', params={'bank_account_id': bank.json()['id']})
        assert page.status_code == 200, page.text
        transactions = {row['amount']: row['id'] for row in page.json()['items']}
        assert len(transactions) == 5

        async def book(amount, lease, year, month, booked_on):
            payment_clock(booked_on)
            assigned = await api.post(f'/api/bank-transactions/{transactions[amount]}/assign', json={'lines': [{
                'payment_type': 'KALTMIETE', 'amount': amount, 'tenant_profile_id': str(w['tenant']),
                'lease_agreement_id': str(lease), 'period_year': year, 'period_month': month}]})
            assert assigned.status_code == 200, assigned.text
            assert assigned.json()['payments'][0]['status'] == 'booked'
            return assigned.json()['payments'][0]['id']

        await book('500.00', old_lease.json()['id'], 2016, 3, '2016-03-16T09:00:00')
        reversed_payment = await book('510.00', old_lease.json()['id'], 2016, 4, '2016-04-16T09:00:00')
        await book('650.00', w['lease'], 2026, 3, '2026-11-08T09:00:00')
        await book('640.00', w['lease'], 2026, 4, '2026-11-08T09:00:00')
        reversal = await api.post(f'/api/payments/{reversed_payment}/reverse')
        assert reversal.status_code == 201, reversal.text
        # By hand from the domain: the 2016 booking is retained for eight years from the end of its year, to 2024-12-31,
        # and nothing newer needs its line. The Storno of 2026-11-08 runs to 2034-12-31 and requires its original, which
        # requires the line. The bookings of 2026 run to 2034-12-31. The 15.00 line is no record's dependency.
        plan = {row.identity['id']: row.retention_until for row in (await db.execute(text(
            "SELECT identity,retention_until FROM organization_retention_plan(:org) WHERE entity='bank_transaction'"), w)).all()}
        assert plan == {transactions['500.00']: date(2024, 12, 31), transactions['510.00']: date(2034, 12, 31),
                        transactions['650.00']: date(2034, 12, 31), transactions['640.00']: date(2034, 12, 31)}
        await db.rollback()
        before = {row['id']: row for row in (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org'), w)).scalars()}
        await db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with db.begin():
        assert await run_deletion(db, w['org'], now=run)
    after = {row['id']: row for row in (await db.execute(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE organization_id=:org'), w)).scalars()}
    # The unreferenced line is gone. The line of the expired 2016 booking stays as the structural dependency it is, scrubbed.
    assert set(after) == set(transactions.values()) - {transactions['15.00']}
    scrubbed = ('Gelöscht', 'Gelöscht', 'Gelöscht')
    columns = ('counterparty_name', 'counterparty_iban', 'purpose')
    state = await db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w)
    assert {item['id']: item['until'] for item in state['retained']['bank_transaction']} == {
        key: value.isoformat() for key, value in plan.items()}
    for amount, text_of_line in texts.items():
        row, original = after[transactions[amount]], before[transactions[amount]]
        kept = text_kept and amount != '500.00'
        assert tuple(row[column] for column in columns) == (text_of_line if kept else scrubbed), amount
        # Amount, dates, status, account and import hash never change; a kept line changes in no byte.
        assert {key: value for key, value in row.items() if key not in (*columns, 'updated_at')} == {
            key: value for key, value in original.items() if key not in (*columns, 'updated_at')}
        if kept:
            assert row == original
    for amount in texts:
        row = after[transactions[amount]]
        recorded = state['record_hashes']['bank_transaction:' + json.dumps({'id': row['id']}, separators=(',', ':'))]
        assert recorded == retained_hash('bank_transaction', row, keep_text=text_kept and amount != '500.00'), amount
    await db.rollback()


@pytest.mark.parametrize('run,until', [
    (datetime(2040, 12, 31, 22, 30, tzinfo=timezone.utc), '2048-12-31'),
    (datetime(2040, 12, 31, 23, 30, tzinfo=timezone.utc), '2049-12-31')],
    ids=['half-past-eleven-on-new-years-eve-in-berlin', 'half-past-midnight-on-new-year-in-berlin'])
async def test_the_erasure_audit_evidence_is_retained_from_the_berlin_year_of_the_run(
        rent_world, reserve_erasure_db, run, until):
    """#749: the evidence of the erasure itself ends eight years after the end of the year the run happened in, in German time.

    By hand: 2040-12-31 22:30 UTC is 23:30 on 31.12.2040 in Berlin (CET): year 2040, end 2048-12-31. One hour later,
    2040-12-31 23:30 UTC is 00:30 on 01.01.2041 in Berlin: year 2041, end 2049-12-31."""
    from app.services.organization_deletion_service import run_deletion
    db, w = reserve_erasure_db, rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    await db.rollback()
    async with db.begin():
        assert await run_deletion(db, w['org'], now=run)
    state = await db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w)
    evidence = [item for item in state['retained']['audit_event'] if item['basis'] == 'GoBD / ADR-0012: erasure audit evidence']
    assert [item['until'] for item in evidence] == [until]
    await db.rollback()


async def test_erasure_refuses_when_a_kept_bank_line_changes_in_any_of_its_three_text_columns(
        rent_world, reserve_erasure_db, monkeypatch):
    """#1056: the retained-record check covers counterparty name, IBAN and purpose of a line whose text is kept."""
    from app.services import organization_deletion_service as service
    db, w = reserve_erasure_db, rent_world
    async with api_client(w) as api:
        bank, transactions, payments = await import_erasure_payments(api, w)
        await db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    kept, unreferenced = transactions['700.00']['id'], transactions['15.00']['id']
    before = await db.scalar(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE id=CAST(:id AS uuid)'), {'id': kept})
    await db.rollback()
    scrub_payloads = service.scrub_retained_payloads
    for column in ('counterparty_name', 'counterparty_iban', 'purpose'):
        async def rewrite(session, org, tables, hashes, scrub, column=column):
            # After the hashes were taken and before the final check, as a defect in the erasure would.
            await session.execute(text(f'UPDATE bank_transaction SET {column}=:value WHERE id=CAST(:id AS uuid)'),
                                  {'value': 'Rewritten', 'id': kept})
            await scrub_payloads(session, org, tables, hashes, scrub)
        monkeypatch.setattr(service, 'scrub_retained_payloads', rewrite)
        with pytest.raises(RuntimeError, match='Retained record changed during erasure'):
            async with db.begin():
                await service.run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
        # The refused run rolled back as a whole: the line and the unreferenced line are as before, the erasure is still due.
        assert await db.scalar(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE id=CAST(:id AS uuid)'), {'id': kept}) == before
        assert await db.scalar(text('SELECT count(*) FROM bank_transaction WHERE id=CAST(:id AS uuid)'), {'id': unreferenced}) == 1
        assert await db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), w) == 'cooling_off'
        await db.rollback()
    monkeypatch.setattr(service, 'scrub_retained_payloads', scrub_payloads)
    async with db.begin():
        assert await service.run_deletion(db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await db.scalar(text('SELECT to_jsonb(t) FROM bank_transaction t WHERE id=CAST(:id AS uuid)'), {'id': kept}) == before
    await db.rollback()


@pytest.mark.engine_m4_19
async def test_operator_erasure_removes_an_empty_weg_draft_without_a_runtime_actor(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    async with api_client(w) as api:
        prop = await api.post('/api/properties', json={'name': 'Disposable empty WEG draft', 'management_type': 'WEG'})
        assert prop.status_code == 201, prop.text
        draft = await api.post('/api/weg-settlements/asset-reports', json={'property_id': prop.json()['id'],
            'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert draft.status_code == 201, draft.text
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await rent_db.execute(text("SELECT set_config('app.current_user_id','',true)"))
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await rent_db.scalar(text('SELECT count(*) FROM settlement_run WHERE id=:run'), {'run': draft.json()['id']}) == 0
    assert await rent_db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), w) == 'deleted_pending_retention'
    await rent_db.rollback()


async def test_erasure_deletes_recorded_ai_provider_confirmations(rent_world, rent_db, export_store):
    from app.services.ai_settings_service import _cipher
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    encrypted = _cipher(w['org']).encrypt(b'synthetic-erasure-key').decode()
    async with rent_db.begin():
        await rent_db.execute(text('INSERT INTO organization_ai_settings (organization_id,encrypted_api_key) VALUES (:org,:key)'),
                              {'org': w['org'], 'key': encrypted})
        await rent_db.execute(text("INSERT INTO organization_ai_confirmation (organization_id,confirmed_by_user_id,provider,base_url,text_version)"
                                   " VALUES (:org,:admin,'openai',NULL,'1')"), {'org': w['org'], 'admin': w['admin']})
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await rent_db.execute(text("SELECT set_config('app.current_user_id','',true)"))
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await rent_db.scalar(text('SELECT count(*) FROM organization_ai_confirmation WHERE organization_id=:org'), w) == 0
    assert await rent_db.scalar(text('SELECT count(*) FROM organization_ai_settings WHERE organization_id=:org'), w) == 0
    assert await rent_db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), w) == 'deleted_pending_retention'
    await rent_db.rollback()


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('scoped', [False, True], ids=['unscoped', 'immutable-scope-bindings'])
async def test_erasure_keeps_payment_retention_conditional_with_or_without_scope_bindings(
        rent_world, reserve_erasure_db, app_rw_session, scoped):
    from sqlalchemy.exc import DBAPIError
    from tests.test_reserve_ledger import imported_reserve_draft, payment
    from app.services.organization_deletion_service import run_deletion
    rent_db = reserve_erasure_db
    w = rent_world
    async with api_client(w) as api:
        prop = await api.post('/api/properties', json={'name': 'Disposable reserve property', 'management_type': 'WEG'})
        assert prop.status_code == 201, prop.text
        bank = await api.post('/api/bank-accounts', json={'property_id': prop.json()['id'], 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Reserve erasure bank'})
        assert bank.status_code == 201, bank.text
        rent_bank = await api.post('/api/bank-accounts', json={
            'property_id': str(w['property']), 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Draft rent bank'})
        assert rent_bank.status_code == 201, rent_bank.text
        cost = await rent_db.scalar(text("""INSERT INTO cost_entry(organization_id,property_id,cost_category_id,
            cost_category_plan_version,invoice_date,service_period_from,service_period_to,gross_amount,
            tenant_apportionable,status,source,confirmed_at,confirmed_by)
            SELECT :org,:property,id,1,'2025-02-01','2025-01-01','2025-12-31',4000,
            'NICHT_UMLAGEFAEHIG','confirmed','MANUAL',now(),:admin FROM cost_category
            WHERE code='GARTENPFLEGE' AND plan_version=1 RETURNING id"""), {**w, 'property': prop.json()['id']})
        if scoped:
            for property_id, bank_id, scope_type in (
                    (prop.json()['id'], bank.json()['id'], 'WEG'),
                    (str(w['property']), rent_bank.json()['id'], 'MIET')):
                values = {**w, 'property': property_id, 'bank': bank_id, 'scope_type': scope_type}
                scope = await rent_db.scalar(text("""INSERT INTO accounting_scope(organization_id,property_id,scope_type,
                    label,valid_from,whole_property,origin,created_by) VALUES (:org,:property,:scope_type,
                    'Erasure comparison scope','2025-01-01',true,'REVIEWED',:admin) RETURNING id"""), values)
                values['scope'] = scope
                await rent_db.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
                    VALUES (:org,:scope,:admin,ARRAY['read','prepare','confirm','approve','export'],:admin,'Reviewed erasure scope')"""), values)
                await rent_db.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
                    bank_account_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,:bank,
                    'REVIEWED','Scoped erasure bank',:admin)"""), values)
                if scope_type == 'WEG':
                    await rent_db.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
                        cost_entry_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,:cost,
                        'REVIEWED','Scoped reserve cost',:admin)"""), {**values, 'cost': cost})
        await rent_db.commit()
        world = {'bank_giro': bank.json()['id'], 'property': prop.json()['id'], 'ce_garten': str(cost)}
        transaction, released = await imported_reserve_draft(api, world)
        if scoped:
            response = await api.delete(f'/api/payments/{released}')
            assert response.status_code == 204, response.text
        else:
            # The unscoped API release deletes immediately. Seed a historical
            # cancelled row with the same bank reset and all guards enabled.
            await rent_db.execute(text("UPDATE bank_transaction SET status='NEU' WHERE id=CAST(:id AS uuid)"), {'id': transaction})
            await rent_db.execute(text('UPDATE payment SET cancelled_at=now() WHERE id=CAST(:id AS uuid)'), {'id': released})
            await rent_db.commit()
        retained = await api.get(f'/api/payments/{released}')
        assert retained.status_code == 200, retained.text
        assert retained.json()['status'] == 'cancelled'
        assigned = await api.post(f'/api/bank-transactions/{transaction}/assign', json={'lines': [{
            'payment_type': 'RUECKLAGENENTNAHME', 'amount': '1200.00', 'period_year': 2025, 'period_month': 2}]})
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()['payments'][0]['status'] == 'draft'
        bound = assigned.json()['payments'][0]['id']
        bank_drafts = (await rent_db.execute(text('SELECT id,bank_transaction_id,cancelled_at IS NOT NULL FROM payment WHERE id=ANY(CAST(:ids AS uuid[]))'),
            {'ids': [bound, released]})).all()
        assert set(bank_drafts) == {
            (uuid.UUID(bound), uuid.UUID(transaction), False),
            (uuid.UUID(released), uuid.UUID(transaction), True)}
        await rent_db.rollback()
        booked = await payment(api, world, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT')
        draft_rent = await api.post('/api/payments', json={'bank_account_id': rent_bank.json()['id'],
            'direction': 'IN', 'amount': '700.00', 'value_date': '2026-02-01', 'payment_type': 'KALTMIETE',
            'tenant_profile_id': str(w['tenant']), 'lease_agreement_id': str(w['lease']), 'period_year': 2026, 'period_month': 2})
        assert draft_rent.status_code == 201, draft_rent.text
        assert await rent_db.scalar(text('SELECT count(*) FROM payment WHERE organization_id=:org'), w) == 4
        drafts = {uuid.UUID(identifier) for identifier in (draft_rent.json()['id'], bound, released)}
        payment_ids = drafts | {uuid.UUID(booked)}
        bindings = (await rent_db.execute(text('SELECT payment_id FROM accounting_scope_binding WHERE organization_id=:org AND payment_id IS NOT NULL'), w)).scalars().all()
        assert set(bindings) == (payment_ids if scoped else set())
        if not scoped:
            assert await rent_db.scalar(text('SELECT count(*) FROM accounting_scope_binding WHERE organization_id=:org'), w) == 0
        assert (await rent_db.execute(text("SELECT disposition,retain_when FROM organization_retention_catalog() WHERE entity='payment'"))).one() == (
            'conditional', "t.status='booked'")
        plan = (await rent_db.execute(text('SELECT * FROM organization_retention_plan(:org)'), w)).mappings().all()
        retained_payments = {uuid.UUID(row['identity']['id']): row['legal_basis'] for row in plan if row['entity'] == 'payment'}
        assert set(retained_payments) == (payment_ids if scoped else {uuid.UUID(booked)})
        if scoped:
            # Binding immutability (0032) and the 0147 FK closure retain reserve
            # drafts exactly like the scope-bound rent draft, independently of
            # the reserve DELETE guard. Draft bindings seed no person deadline.
            assert {retained_payments[identifier] for identifier in drafts} == {
                'ADR-0012: required dependency of retained voucher or evidence'}
            assert any(row['entity'] == 'tenant_profile' and row['identity']['id'] == str(w['tenant']) for row in plan)
        assert not any(row['entity'] == 'person' and row['identity']['id'] == str(w['person']) for row in plan)
        payment_rows = (await rent_db.execute(text('SELECT to_jsonb(p) FROM payment p WHERE organization_id=:org'), w)).scalars().all()
        binding_rows = (await rent_db.execute(text('SELECT to_jsonb(b) FROM accounting_scope_binding b WHERE organization_id=:org ORDER BY id'), w)).scalars().all()
        await rent_db.rollback()
        with pytest.raises(DBAPIError) as immutable_draft:
            async with app_rw_session.bind.begin() as runtime:
                await runtime.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                    {'org': str(w['org']), 'actor': str(w['admin'])})
                await runtime.execute(text('UPDATE payment SET amount=amount+1 WHERE organization_id=:org AND id=CAST(:id AS uuid)'),
                    {**w, 'id': bound})
        assert immutable_draft.value.orig.sqlstate == '23514'
        assert immutable_draft.value.orig.__cause__.constraint_name == 'reserve_imported_draft_bound'
        assert 'Imported payment draft follows retained bank movement' in str(immutable_draft.value.orig)
        await rent_db.rollback()
        for draft in (bound, released):
            with pytest.raises(DBAPIError) as runtime_refusal:
                # Each refused attempt owns its connection and rollback; do not
                # reuse the fixture's transaction after a database exception.
                async with app_rw_session.bind.begin() as runtime:
                    await runtime.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),set_config('app.organization_erasure','on',true)"),
                        {'org': str(w['org']), 'actor': str(w['admin'])})
                    await runtime.execute(text('DELETE FROM payment WHERE id=CAST(:id AS uuid)'), {'id': draft})
            assert runtime_refusal.value.orig.sqlstate == '23514'
            assert runtime_refusal.value.orig.__cause__.constraint_name == 'reserve_imported_draft_bound'
        # Probe the operator-only guard independently of retention selection.
        # Scope bindings stay immutable under 0032/0147; roll this probe back
        # before deferred FK checks. Real erasure retains their draft payments.
        async with rent_db.begin_nested() as probe:
            await rent_db.execute(text("SET LOCAL app.organization_erasure='on'"))
            await rent_db.execute(text("DELETE FROM payment WHERE organization_id=:org AND status='draft'"), w)
            assert await rent_db.scalar(text('SELECT count(*) FROM payment WHERE organization_id=:org'), w) == 1
            await probe.rollback()
        await rent_db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    remaining = dict((await rent_db.execute(text('SELECT id,status FROM payment WHERE organization_id=:org'), w)).all())
    expected = {uuid.UUID(booked): 'booked'}
    if scoped:
        expected.update(dict.fromkeys(drafts, 'draft'))
        assert set((await rent_db.execute(text('SELECT payment_id FROM accounting_scope_binding WHERE organization_id=:org AND payment_id IS NOT NULL'), w)).scalars()) == payment_ids
    assert remaining == expected
    assert {row['id']: row for row in (await rent_db.execute(text('SELECT to_jsonb(p) FROM payment p WHERE organization_id=:org'), w)).scalars()} == {
        row['id']: row for row in payment_rows if uuid.UUID(row['id']) in expected}
    assert (await rent_db.execute(text('SELECT to_jsonb(b) FROM accounting_scope_binding b WHERE organization_id=:org ORDER BY id'), w)).scalars().all() == binding_rows
    retained_bank = (await rent_db.execute(text('SELECT counterparty_name,counterparty_iban,purpose FROM bank_transaction WHERE id=CAST(:id AS uuid)'),
        {'id': transaction})).one_or_none()
    # The scope-bound draft keeps its bank line, retained to the binding's end in 2034, with its text as imported
    # ("Gartenservice", no IBAN, "Reparatur"); an unknown IBAN stays NULL. Unscoped, no retained record needs the line.
    assert retained_bank == (('Gartenservice', None, 'Reparatur') if scoped else None)
    # The retained scope-bound rent draft has the existing 0147 person handling:
    # unlike a booked voucher it does not prevent tenant anonymization.
    person = (await rent_db.execute(text('SELECT last_name,anonymized_at FROM person WHERE id=:person'), w)).one()
    assert person.last_name == 'Anonymisiert'
    assert person.anonymized_at is not None
    await rent_db.rollback()


async def test_draft_dunning_dependencies_erase_person_text(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    marker = 'PrivateDunningPerson'
    for table in ('person', 'tenant_profile', 'lease_agreement'):
        column = 'first_name' if table == 'person' else 'notes'
        await rent_db.execute(text(f'UPDATE {table} SET {column}=:marker WHERE organization_id=:org'),
                              {**w, 'marker': marker})
    scope = await rent_db.scalar(text('''INSERT INTO accounting_scope(organization_id,property_id,scope_type,
      label,valid_from,whole_property,origin,created_by) VALUES (:org,:property,'MIET',
      'Rental scope','2026-01-01',true,'REVIEWED',:admin) RETURNING id'''), w)
    notice = uuid.uuid4()
    await rent_db.execute(text('''INSERT INTO dunning_scope_context(organization_id,dunning_notice_id,scope_id,
      lease_agreement_id,period_start,period_end,created_by,reason) VALUES (:org,:notice,:scope,:lease,
      '2026-01-01','2026-12-31',:admin,'Reviewed rental dunning')'''), {**w, 'notice': notice, 'scope': scope})
    await rent_db.execute(text('''INSERT INTO dunning_notice(id,organization_id,tenant_profile_id,level,
      issue_date,due_date,principal_amount,fee_amount,total_amount,status)
      VALUES (:notice,:org,:tenant,1,'2026-01-01','2026-02-01',99,0,99,'draft')'''), {**w, 'notice': notice})
    await rent_db.commit()
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    try:
        assert await rent_db.scalar(text('SELECT anonymized_at FROM person WHERE id=:person'), w)
        for table, key in (('lease_agreement', 'lease'), ('tenant_profile', 'tenant')):
            assert await rent_db.scalar(text(f'SELECT notes FROM {table} WHERE id=:id'), {'id': w[key]}) == 'Gelöscht'
        assert await rent_db.scalar(text('SELECT count(*) FROM dunning_scope_context WHERE dunning_notice_id=:notice'), {'notice': notice}) == 1
        await assert_no_person_marker(rent_db, w['org'], marker)
    finally:
        await rent_db.rollback()


async def test_registered_resolution_scrubs_retained_meeting_and_agenda_text(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    private = 'Hans-Jürgen Müller-Lüdenscheidt / DE89 3704 0044 0532 0130 00'
    async with api_client(w) as api:
        prop = await api.post('/api/properties', json={'name': 'Meeting erasure', 'management_type': 'WEG'})
        assert prop.status_code == 201, prop.text
        meeting = await api.post('/api/meetings', json={'property_id': prop.json()['id'],
            'meeting_date': '2026-03-15', 'meeting_type': 'ORDENTLICH', 'location': 'Synthetic hall', 'invitation_text': private})
        assert meeting.status_code == 201, meeting.text
        mid = meeting.json()['id']
        assert (await api.put(f'/api/meetings/{mid}', json={'protocol_text': private})).status_code == 200
        agenda = await api.post(f'/api/meetings/{mid}/agenda', json={'meeting_id': mid, 'title': private, 'description': private})
        assert agenda.status_code == 201, agenda.text
        assert (await api.put(f"/api/meetings/agenda/{agenda.json()['id']}",
                              json={'title': private, 'description': private})).status_code == 200
        resolution = await api.post('/api/meetings/resolutions', json={'meeting_id': mid,
            'agenda_item_id': agenda.json()['id'], 'wording': 'Retained legal wording',
            'votes_yes': 5, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
        assert resolution.status_code == 201, resolution.text
        assert (await api.post(f'/api/meetings/{mid}/hold')).status_code == 200
        entry = await api.post(f"/api/meetings/resolutions/{resolution.json()['id']}/register")
        assert entry.status_code == 201, entry.text
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    meeting_text = (await rent_db.execute(text('SELECT protocol_text,invitation_text FROM owners_meeting WHERE id=:id'), {'id': mid})).one()
    agenda_text = (await rent_db.execute(text('SELECT title,description FROM agenda_item WHERE id=:id'), {'id': agenda.json()['id']})).one()
    wording = await rent_db.scalar(text('SELECT wording FROM resolution_register_entry WHERE id=:id'), {'id': entry.json()['id']})
    audit_payloads = (await rent_db.execute(text('SELECT payload_diff FROM audit_event WHERE organization_id=:org'), w)).scalars().all()
    await rent_db.rollback()
    assert meeting_text == ('Gelöscht', 'Gelöscht')
    assert agenda_text == ('Gelöscht', 'Gelöscht')
    assert wording == 'Retained legal wording'
    assert private not in json.dumps(audit_payloads, ensure_ascii=False)


async def test_retained_text_inventory(rent_db):
    from pathlib import Path
    import re
    # Include every possible FK-retained parent, not just immutable roots.
    # All textual/JSON columns participate, including titles, text and reasons.
    rows = (await rent_db.execute(text('''WITH RECURSIVE retained(entity) AS (
      SELECT entity COLLATE "C" FROM organization_retention_catalog() WHERE disposition IN ('retain','conditional','anonymize')
      UNION SELECT parent.relname::text FROM retained r
        JOIN pg_constraint fk ON fk.conrelid=to_regclass('public.'||r.entity) AND fk.contype='f'
        JOIN pg_class parent ON parent.oid=fk.confrelid
        WHERE parent.relnamespace='public'::regnamespace AND EXISTS(SELECT 1 FROM pg_attribute a
          WHERE a.attrelid=parent.oid AND a.attname='organization_id' AND NOT a.attisdropped)
      ) SELECT r.entity,a.attname
      FROM retained r JOIN pg_class c ON c.oid=to_regclass('public.'||r.entity)
      JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
      JOIN pg_type typ ON typ.oid=a.atttypid
      WHERE typ.typname IN ('text','varchar','bpchar','json','jsonb')
        OR typ.typelem IN ('text'::regtype,'varchar'::regtype,'bpchar'::regtype)
      ORDER BY r.entity,a.attname'''))).all()
    scrubbed = {(table, column) for table, columns in ERASURE_SCRUB_COLUMNS.items() for column in columns}
    scrubbed |= set((await rent_db.execute(text('''SELECT r.entity,unnest(organization_erasure_payload_columns(r.entity))
      FROM organization_retention_catalog() r'''))).all())
    inventory = (Path(__file__).resolve().parents[2] / 'docs/operations/organization-export.md').read_text()
    inventory = inventory.split('### Catalog survivor contract\n', 1)[-1].split('\n### ', 1)[0]
    survivors = set()
    for line in inventory.splitlines():
        if line.startswith('| `'):
            cells = line.split('|')
            tables, columns = re.findall(r'`([^`]+)`', cells[1]), re.findall(r'`([^`]+)`', cells[2])
            survivors.update((table, column) for table in tables for column in columns)
    missing = sorted(set(rows) - scrubbed - survivors)
    assert not missing, '\n'.join(f'{table}.{column}' for table, column in missing)


async def test_erasure_deletes_the_reminder_fees_a_property_holds(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    async with rent_db.begin():
        await rent_db.execute(text("INSERT INTO weg_dunning_fee(organization_id,property_id,level,amount,resolved_on) "
                                   "VALUES (:org,:property,2,5.00,'2026-03-12')"), w)
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await rent_db.execute(text("SELECT set_config('app.current_user_id','',true)"))
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await rent_db.scalar(text('SELECT count(*) FROM weg_dunning_fee WHERE organization_id=:org'), w) == 0
    await rent_db.rollback()


async def test_every_organization_table_has_lifecycle_trigger(rent_db):
    missing = (await rent_db.execute(text('''SELECT c.relname FROM pg_class c
      WHERE c.relnamespace='public'::regnamespace AND c.relkind='r'
      AND (c.relname='organization' OR EXISTS(SELECT 1 FROM pg_attribute a
        WHERE a.attrelid=c.oid AND a.attname='organization_id' AND NOT a.attisdropped))
      AND NOT EXISTS(SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE t.tgrelid=c.oid AND t.tgname='a_organization_lifecycle'
          AND p.proname='organization_lifecycle_guard' AND t.tgenabled='O' AND t.tgtype=31)
      ORDER BY c.relname'''))).scalars().all()
    assert missing == []


@pytest.mark.parametrize('change', ["execute_after=now()-interval '1 day'", "status='deleted_pending_retention'"])
async def test_runtime_cannot_accelerate_or_complete_deletion(rent_world, rent_db, export_store, change):
    from sqlalchemy.exc import DBAPIError
    w = rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    await rent_db.execute(text('SET LOCAL SESSION AUTHORIZATION app_rw'))
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                          {'org': str(w['org']), 'actor': str(w['admin'])})
    try:
        with pytest.raises(DBAPIError):
            async with rent_db.begin_nested():
                result = await rent_db.execute(text(f'UPDATE organization_deletion SET {change} WHERE organization_id=:org'), w)
                assert result.rowcount == 1
    finally:
        await rent_db.rollback()


async def test_owner_cancel_preserves_confirmation_and_deadline(rent_world, rent_db, export_store):
    w = rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
        before = (await rent_db.execute(text('SELECT to_jsonb(d)-\'status\' FROM organization_deletion d WHERE organization_id=:org'), w)).scalar_one()
        await rent_db.rollback()
        assert (await api.post('/api/organizations/deletion/cancel')).status_code == 200
        after = (await rent_db.execute(text('SELECT to_jsonb(d)-\'status\' FROM organization_deletion d WHERE organization_id=:org'), w)).scalar_one()
        await rent_db.rollback()
        assert after == before


async def test_retained_event_payload_inventory(rent_db):
    rows = (await rent_db.execute(text('''SELECT r.entity,a.attname,typ.typname,
      (SELECT string_agg(DISTINCT p.proname,',' ORDER BY p.proname) FROM pg_trigger t
        JOIN pg_proc p ON p.oid=t.tgfoid WHERE t.tgrelid=c.oid AND NOT t.tgisinternal
        AND (t.tgtype & 16)>0) FROM organization_retention_catalog() r
      JOIN pg_class c ON c.oid=to_regclass('public.'||r.entity)
      JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
      JOIN pg_type typ ON typ.oid=a.atttypid
      WHERE r.disposition='retain' AND r.entity ~ '(event|receipt|batch|attempt)$'
      AND typ.typname IN ('json','jsonb','text','varchar')
      ORDER BY r.entity,a.attname'''))).all()
    technical = {'action', 'entity_type', 'prev_event_hash', 'operation', 'request_digest',
                 'resolution_state', 'workflow_state', 'error_code', 'processor_version',
                 'status', 'key', 'effect_key', 'event_type', 'mode', 'kind'}
    content = {(table, column) for table, column, *_ in rows if column not in technical}
    covered = set((await rent_db.execute(text('''SELECT r.entity,unnest(organization_erasure_payload_columns(r.entity))
      FROM organization_retention_catalog() r'''))).all())
    assert content == covered


@pytest.mark.parametrize('case', ['historical_import_key', 'bound_import_key', 'mail_metadata'])
async def test_payload_scrub_preserves_typed_person_bindings_and_mail_metadata(case):
    from app.services.organization_deletion_service import payload_scrubber
    erased, bound = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime(2026, 10, 31, tzinfo=timezone.utc)
    scrub = payload_scrubber([{'id': erased, 'first_name': 'prepared', 'last_name': 'a' * 64}], [bound], [], now)
    if case == 'historical_import_key':
        payload = {'kind': 'person', 'id': erased, 'key': 'historical-private@example.invalid'}
        result = scrub(payload)
        assert result['id'] == result['key'] == 'Gelöscht'
    elif case == 'bound_import_key':
        payload = {'kind': 'person', 'id': bound, 'key': 'prepared'}
        assert scrub(payload) == payload
    else:
        payload = {'person_id': erased, 'first_name': 'prepared', 'status': 'prepared',
                   'content_sha256': 'a' * 64, 'id': str(uuid.uuid4()), 'bytes': 42,
                   'storage_uri': 'prepared/' + 'a' * 64, 'created_at': now.isoformat()}
        result = scrub(payload)
        assert result['person_id'] == result['first_name'] == 'Gelöscht'
        assert {key: result[key] for key in payload if key not in {'person_id', 'first_name'}} == {
            key: value for key, value in payload.items() if key not in {'person_id', 'first_name'}}


ERASED_PERSON = {'id': '57a02ec5-d33a-43f1-98f9-7e221da8d220', 'first_name': 'A',
                 'last_name': 'Müller', 'email': 'private+test@example.invalid',
                 'iban': 'DE89370400440532013000', 'phone': '+493012345678',
                 'street': 'Hauptstraße 1', 'zip_code': '12345', 'city': 'Berlin'}


@pytest.mark.parametrize('value', [
    '12345.00', 'a short note', 'Berlin', 'Hauptstraße 1', '2026-01-23',
    'A', 'Müller', 'a@example.invalid', 'XDE89370400440532013000X',
    '157a02ec5d33a43f198f97e221da8d2200', '+4930123456789',
])
def test_payload_scrub_preserves_nonpersonal_values_and_identifier_neighbors(value):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    payload = {'amount': value, 'property': {'street': value, 'city': value}, 'status': value}
    assert scrub(payload) == payload


@pytest.mark.parametrize('value', [
    '  a   MÜLLER  ', 'PRIVATE+TEST@EXAMPLE.INVALID',
    'private%2Btest%40example.invalid', 'DE89 3704 0044 0532 0130 00',
    '57A02EC5D33A43F198F97E221DA8D220', '+49 (30) 1234-5678',
])
def test_payload_scrub_normalizes_whole_identifying_values(value):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    assert scrub({'value': value})['value'] == 'Gelöscht'


@pytest.mark.parametrize('value', [
    'private+test@example.invalid', 'private%2Btest%40example.invalid',
    'DE89 3704 0044 0532 0130 00', '57a02ec5-d33a-43f1-98f9-7e221da8d220',
    '57a02ec5d33a43f198f97e221da8d220', '+49 (30) 1234-5678',
])
def test_payload_scrub_replaces_only_identifier_tokens_inside_text(value):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    assert scrub('Contact: ' + value + '; a short note in Berlin, 12345.00') == (
        'Contact: Gelöscht; a short note in Berlin, 12345.00')


@pytest.mark.parametrize('phone,value', [
    ('0', '0.00'), ('0', '0'), ('000', '0'), ('-', '-'), ('-', '/'), ('( )', '.'),
    ('0000', '00.00'), ('1234', '12.34'), ('1234', '1234'), ('1234', '12/34'), ('12 34 56', '123456'),
])
def test_payload_scrub_ignores_placeholder_phones_shorter_than_seven_digits(phone, value):
    from app.services.organization_deletion_service import payload_scrubber
    person = dict(ERASED_PERSON, phone=phone)
    scrub = payload_scrubber([person], [], [], datetime.now(timezone.utc))
    assert scrub({'fee_amount': value, 'note': 'Betrag ' + value})['fee_amount'] == value
    assert scrub({'fee_amount': value, 'note': 'Betrag ' + value})['note'] == 'Betrag ' + value


@pytest.mark.parametrize('field', ['id', 'request_id', 'message_id', 'counts'])
def test_payload_scrub_walks_metadata_keys_and_values(field):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    identifier = ERASED_PERSON['id']
    payload = {field: {identifier: 2} if field == 'counts' else {'id': identifier}}
    result = scrub(payload)
    assert identifier not in json.dumps(result)
    if field == 'counts':
        assert result['counts']['Gelöscht'] == 2


@pytest.mark.parametrize('value', [ERASED_PERSON['email'], 'A Müller'])
def test_bound_person_context_still_scrubs_other_erased_identities(value):
    from app.services.organization_deletion_service import payload_scrubber
    bound = str(uuid.uuid4())
    scrub = payload_scrubber([ERASED_PERSON], [bound], [], datetime.now(timezone.utc))
    result = scrub({'person_id': bound, 'name': value}, bound)
    assert result['person_id'] == bound
    assert result['name'] == 'Gelöscht'


def test_payload_scrub_walks_keys_even_inside_structured_personal_fields():
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    result = scrub({'person_id': ERASED_PERSON['id'], 'address': {ERASED_PERSON['id']: 'private'}})
    assert ERASED_PERSON['id'] not in json.dumps(result)


def test_payload_scrub_preserves_a_nested_property_address_in_a_person_event():
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    property_record = {'kind': 'property', 'id': str(uuid.uuid4()),
                       'street': 'Hauptstraße 1', 'city': 'Berlin', 'zip': '12345'}
    result = scrub({'person_id': ERASED_PERSON['id'], 'property': property_record})
    assert result['property'] == property_record


@pytest.mark.parametrize('value', [
    'private%2Btest%40example.invalid', 'DE89%203704%200044%200532%200130%2000',
    '57a02ec5d33a43f198f97e221da8d220', '%2B49%20%2830%29%201234-5678',
])
def test_payload_scrub_uses_decoded_boundaries_and_preserves_unrelated_encoding(value):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    assert scrub('Contact%3A%20' + value + '%3B%20a%20short%20note') == (
        'Contact%3A%20Gelöscht%3B%20a%20short%20note')


@pytest.mark.parametrize('kind', [{'old': 'person', 'new': 'company'}, ['person']])
def test_payload_scrub_accepts_structured_kind_metadata(kind):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([ERASED_PERSON], [], [], datetime.now(timezone.utc))
    result = scrub({'kind': kind, 'email': ERASED_PERSON['email']})
    assert result['kind'] == kind
    assert result['email'] == 'Gelöscht'


@pytest.mark.parametrize('entity,column', [
    (entity, column)
    for entity, columns in ERASURE_SCRUB_COLUMNS.items()
    for column in columns
])
def test_payload_scrub_structurally_neutralizes_every_entity_scrub_column(entity, column):
    from app.services.organization_deletion_service import payload_scrubber
    scrub = payload_scrubber([], [], [], datetime.now(timezone.utc))
    payload = {'changes': [{column: {'old': 'Arbitrary private text', 'new': 'Other private text'}}]}
    result = scrub(payload, entity_type=entity)
    assert result['changes'][0][column] == {'old': 'Gelöscht', 'new': 'Gelöscht'}
    assert scrub(payload, entity_type='property') == payload


async def test_runtime_budget_review_completes_with_lifecycle_guard(rent_world, rent_db, export_store):
    from sqlalchemy import event
    from app.core.db import get_review_session_factory

    engine = get_review_session_factory().kw['bind']
    checked_out = []
    # Apply on every transaction, including pooled connections. The global
    # test begin listener otherwise overwrites a checkout-level timeout.
    def bounded_wait(connection):
        connection.exec_driver_sql("SET LOCAL lock_timeout='1s'")
        checked_out.append((connection.scalar(text('SELECT pg_backend_pid()')),
                            connection.scalar(text('SHOW lock_timeout'))))
    event.listen(engine.sync_engine, 'begin', bounded_wait)
    task = None
    try:
        assert await rent_db.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname='a_organization_lifecycle'")) > 0
        await rent_db.rollback()
        # Warm the review pool, then block its next attestation INSERT. The
        # request holds ACL while this second connection waits on our holder.
        async with api_client(rent_world) as api:
            state = (await api.get('/api/access-preparation/runtime-budget')).json()
            await rent_db.execute(text('LOCK TABLE runtime_budget_attestation IN SHARE MODE'))
            pid = await rent_db.scalar(text('SELECT pg_backend_pid()'))
            task = asyncio.create_task(api.post('/api/access-preparation/runtime-budget/review',
                json={'expected_review_id': None, 'policy_digest': state['policy_digest'],
                      'reason': 'Synthetic configured budget review', 'acknowledged': True},
                headers={'Idempotency-Key': str(uuid.uuid4())}))
            async with asyncio.timeout(3):
                while not await rent_db.scalar(text('''SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                    WHERE :pid=ANY(pg_blocking_pids(pid)))'''), {'pid': pid}):
                    if task.done():
                        pytest.fail(f'Review did not wait for attestation holder: {task.result()}')
                    await asyncio.sleep(0.01)
            await rent_db.rollback()
            done, _ = await asyncio.wait([task], timeout=5)
            assert done, 'Runtime review did not finish after explicit holder rollback'
            reviewed = task.result()
            assert reviewed.status_code == 201, reviewed.text
            assert len(checked_out) == 2
            assert checked_out[0] == checked_out[1]  # The pooled connection retained its 1s guard.
            assert checked_out[1][1] == '1s'
    finally:
        # Release before joining; cancellation must never release the holder.
        await rent_db.rollback()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        event.remove(engine.sync_engine, 'begin', bounded_wait)


async def test_me_reads_lifecycle_without_import_admission(rent_world, rent_db, export_store):
    # An independent ACL writer must not stall a banner read.
    await rent_db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                          {'key': f"scope-acl:{rent_world['org']}"})
    try:
        async with api_client(rent_world) as api:
            answer = await asyncio.wait_for(api.get('/api/organizations/me'), timeout=2)
            assert answer.status_code == 200, answer.text
    finally:
        await rent_db.rollback()


@pytest.mark.parametrize('lock', ['scope-acl', 'organization-lifecycle', 'organization_deletion', 'organization'])
async def test_operator_deletion_fails_fast_when_another_transaction_holds_a_lock(
    rent_world, rent_db, export_store, lock,
):
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.services.organization_deletion_service import run_deletion

    w = rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm',
                               json={'organization_name': 'T23 synthetic'})).status_code == 200
    holder = await rent_db.scalar(text('SELECT pg_backend_pid()'))
    if lock in {'scope-acl', 'organization-lifecycle'}:
        await rent_db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                              {'key': f"{lock}:{w['org']}"})
    else:
        column = 'id' if lock == 'organization' else 'organization_id'
        await rent_db.execute(text(f'SELECT 1 FROM {lock} WHERE {column}=:org FOR UPDATE'), w)
    task = None
    async with AsyncSession(rent_db.bind) as waiter:
        try:
            # Preserve a stricter caller bound, including subsequent row locks.
            await waiter.execute(text("SET LOCAL lock_timeout='250ms'"))
            pid = await waiter.scalar(text('SELECT pg_backend_pid()'))
            task = asyncio.create_task(run_deletion(waiter, w['org'],
                now=datetime.now(timezone.utc) + timedelta(days=8)))
            async with asyncio.timeout(10):
                while holder not in await rent_db.scalar(text('SELECT pg_blocking_pids(:pid)'), {'pid': pid}):
                    if task.done():
                        await task
                        pytest.fail('Deletion completed while its lock was held')
                    await asyncio.sleep(0.01)
            activity = (await rent_db.execute(text('''SELECT pid,wait_event_type,wait_event,query,
                pg_blocking_pids(pid) AS holders FROM pg_stat_activity WHERE pid=:pid'''), {'pid': pid})).mappings().one()
            locks = (await rent_db.execute(text('''SELECT locktype,mode,granted FROM pg_locks
                WHERE pid=:pid AND NOT granted'''), {'pid': pid})).all()
            assert activity['wait_event_type'] == 'Lock' and locks, (dict(activity), locks)
            with pytest.raises(DBAPIError) as error:
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=10)
                except TimeoutError:
                    pytest.fail(f'Deletion lock wait exceeded 10 seconds: {dict(activity)}, locks={locks}')
            assert error.value.orig.sqlstate == '55P03', (dict(activity), locks)
        finally:
            # Release the holder before joining a failed/cancelled waiter.
            await rent_db.rollback()
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await waiter.rollback()
    state = (await rent_db.execute(text('SELECT status,completed_at FROM organization_deletion WHERE organization_id=:org'), w)).one()
    assert state == ('cooling_off', None)
    await rent_db.rollback()


async def test_lifecycle_lock_preserves_a_stricter_transaction_timeout(rent_db):
    from app.services.organization_deletion_service import lifecycle_lock
    await rent_db.execute(text("SET LOCAL lock_timeout='100ms'"))
    await lifecycle_lock(rent_db, uuid.uuid4())
    assert await rent_db.scalar(text("SHOW lock_timeout")) == '100ms'
    await rent_db.rollback()


@pytest.mark.parametrize('key', ['scope-acl', 'financial-inputs'])
async def test_ordinary_tenant_sessions_keep_waiting_for_contended_writes(rent_world, rent_db, key):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.core.db import set_tenant_context
    from app.services.financial_scope_service import FinancialScopeService

    org = rent_world['org']
    await rent_db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'), {'key': f'{key}:{org}'})
    holder = await rent_db.scalar(text('SELECT pg_backend_pid()'))
    task = None
    async with AsyncSession(rent_db.bind) as waiter:
        try:
            await waiter.execute(text("SET LOCAL lock_timeout='0'"))
            await set_tenant_context(waiter, org)
            assert await waiter.scalar(text('SHOW lock_timeout')) == '0'
            pid = await waiter.scalar(text('SELECT pg_backend_pid()'))
            task = asyncio.create_task(FinancialScopeService(waiter, org, None).lock_inputs())
            async with asyncio.timeout(3):
                while holder not in await rent_db.scalar(text('SELECT pg_blocking_pids(:pid)'), {'pid': pid}):
                    if task.done():
                        await task
                        pytest.fail('Writer did not wait for the holder')
                    await asyncio.sleep(0.01)
            await rent_db.rollback()
            await asyncio.wait_for(asyncio.shield(task), timeout=3)
        finally:
            await rent_db.rollback()
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
            await waiter.rollback()


async def test_retention_catalog_classifies_every_organization_table(rent_db):
    guards = (await rent_db.execute(text('''SELECT DISTINCT p.proname FROM pg_trigger t
      JOIN pg_proc p ON p.oid=t.tgfoid WHERE NOT t.tgisinternal AND (t.tgtype & 8)>0
      ORDER BY p.proname'''))).scalars().all()
    assert await rent_db.scalar(text("SELECT to_regprocedure('organization_retention_catalog()')")), guards
    tables = set((await rent_db.execute(text('''SELECT c.relname FROM pg_class c
      JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r'
      AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid
        AND a.attname='organization_id' AND NOT a.attisdropped)'''))).scalars())
    classified = (await rent_db.execute(text('SELECT * FROM organization_retention_catalog()'))).mappings().all()
    assert {row['entity'] for row in classified} == tables
    assert all(row['disposition'] in {'retain', 'conditional', 'delete', 'lifecycle', 'anonymize'} for row in classified)
    by_name = {row['entity']: row['disposition'] for row in classified}
    assert next((row['disposition'], row['retain_when']) for row in classified if row['entity'] == 'payment') == (
        'conditional', "t.status='booked'")
    # No independent retention root: real FK closure follows every retained
    # payment, including drafts kept by immutable accounting scope bindings.
    assert next((row['disposition'], row['retain_when']) for row in classified if row['entity'] == 'bank_transaction') == (
        'conditional', 'false')
    for name in ('person_data_domain', 'person_data_grant', 'property_data_domain', 'property_data_grant',
                 'dunning_scope_context', 'property_source_admission', 'special_levy', 'special_levy_allocation',
                 'special_levy_allocation_supersession', 'reserve_ledger_entry', 'settlement_run_resolution',
                 'settlement_run_recipient'):
        assert by_name[name] == 'retain', name
    assert by_name['sepa_mandate'] == 'delete'
    # The reminder fees of a WEG property are configuration: erased with the organization, never retained (#1054).
    assert by_name['weg_dunning_fee'] == 'delete'
    await rent_db.execute(text('CREATE TRIGGER immutable_probe BEFORE DELETE ON sepa_mandate FOR EACH ROW EXECUTE FUNCTION protect_scope_evidence()'))
    assert await rent_db.scalar(text("SELECT disposition FROM organization_retention_catalog() WHERE entity='sepa_mandate'")) == 'retain'
    # A new table is discovered without updating a hand-maintained table list.
    # A missing identity cannot silently drop its rows from the retention plan.
    await rent_db.execute(text('CREATE TABLE public.retention_contract_probe(organization_id uuid, id uuid PRIMARY KEY)'))
    await rent_db.execute(text('GRANT SELECT,DELETE ON public.retention_contract_probe TO app_rw'))
    assert await rent_db.scalar(text("SELECT disposition FROM organization_retention_catalog() WHERE entity='retention_contract_probe'")) == 'delete'
    await rent_db.execute(text('CREATE TRIGGER immutable_probe BEFORE DELETE ON public.retention_contract_probe FOR EACH ROW EXECUTE FUNCTION protect_scope_evidence()'))
    assert await rent_db.scalar(text("SELECT disposition FROM organization_retention_catalog() WHERE entity='retention_contract_probe'")) == 'retain'
    await rent_db.execute(text('ALTER TABLE public.retention_contract_probe DROP CONSTRAINT retention_contract_probe_pkey'))
    assert await rent_db.scalar(text("SELECT disposition FROM organization_retention_catalog() WHERE entity='retention_contract_probe'")) == 'unclassified'
    from sqlalchemy.exc import DBAPIError
    with pytest.raises(DBAPIError, match='Unclassified organization retention table'):
        await rent_db.execute(text('SELECT * FROM organization_retention_plan(:org)'), {'org': uuid.uuid4()})
    await rent_db.rollback()


async def test_api_domains_survive_due_erasure_unchanged(rent_world, rent_db, export_store):
    from tests.test_person_data_domains import domain_fixture as person_domain
    from tests.test_property_data_domains import domain_fixture as property_domain
    from app.services.organization_deletion_service import run_deletion
    from app.services.organization_archive import json_bytes
    import hashlib
    w = rent_world
    async with api_client(w) as api:
        body, _, domain = await person_domain(api)
        person_id = uuid.UUID(body['person_id'])
        await rent_db.execute(text('''UPDATE person SET first_name='Erika',last_name='PrivateDomainMarker',
          email='erika.marker@example.invalid',iban='DE89370400440532013000',street='Geheimweg 1'
          WHERE id=:person'''), {'person': person_id})
        await rent_db.commit()
        granted = await api.post(f"/api/person-data-domains/{domain['id']}/grants",
            json={'user_id': str(w['clerk']), 'capabilities': ['read', 'prepare'], 'reason_code': 'TEAM_ACCESS'},
            headers={'Idempotency-Key': str(uuid.uuid4())})
        assert granted.status_code == 201, granted.text
        _, property_id = await property_domain(api)
        granted = await api.post(f'/api/property-data-domains/{property_id}/grants',
            json={'user_id': str(w['clerk']), 'capabilities': ['read', 'prepare'], 'reason': 'Synthetic reviewed audience'},
            headers={'Idempotency-Key': str(uuid.uuid4())})
        assert granted.status_code == 201, granted.text
        kinds = ('person_data_domain', 'person_data_grant', 'property_data_domain', 'property_data_grant')
        async def hashes():
            return {kind: hashlib.sha256(json_bytes((await rent_db.execute(text(
                f'SELECT to_jsonb(t) FROM {kind} t WHERE organization_id=:org ORDER BY id'), w)).scalars().all())).hexdigest() for kind in kinds}
        before = await hashes()
        await rent_db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await hashes() == before
    person = (await rent_db.execute(text('''SELECT first_name,last_name,email,iban,street,anonymized_at
      FROM person WHERE id=:person'''), {'person': person_id})).one()
    await rent_db.rollback()
    assert person[:5] == ('', 'Anonymisiert', None, None, '')
    assert person.anonymized_at is not None
    async with api_client(w) as api:
        assert (await api.get('/api/auth/session')).status_code == 401
    await rent_db.rollback()


@pytest.mark.parametrize('mode', ['PREPARATION', 'ENFORCED'])
async def test_due_erasure_with_computed_drafts_bound_finance_and_dunning(rent_world, rent_db, export_store, mode):
    from tests.test_financial_input_policy import attest
    from tests.test_source_security_lifecycle import status, transition, transition_body
    from tests.test_access_disposition import reviewed, assessment, decisions, acceptance_body
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    async with api_client(w) as api:
        property_response = await api.post('/api/properties', json={'name': 'Scoped plan property', 'management_type': 'WEG'})
        assert property_response.status_code == 201, property_response.text
        w = {**w, 'plan_property': uuid.UUID(property_response.json()['id'])}
        domain = await api.post('/api/property-data-domains',
            json={'property_id': str(w['plan_property']), 'label': 'Plan audience', 'reason': 'Reviewed plan access'},
            headers={'Idempotency-Key': str(uuid.uuid4())})
        assert domain.status_code == 201, domain.text
        grant = await api.post(f"/api/property-data-domains/{domain.json()['id']}/grants",
            json={'user_id': str(w['admin']), 'capabilities': ['read', 'prepare', 'export'], 'reason': 'Reviewed plan reader'},
            headers={'Idempotency-Key': str(uuid.uuid4())})
        assert grant.status_code == 201, grant.text
        for property_key in ('property', 'hidden_property'):
            domain = await api.post('/api/property-data-domains',
                json={'property_id': str(w[property_key]), 'label': 'Rental audience', 'reason': 'Reviewed rental access'},
                headers={'Idempotency-Key': str(uuid.uuid4())})
            assert domain.status_code == 201, domain.text
            grant = await api.post(f"/api/property-data-domains/{domain.json()['id']}/grants",
                json={'user_id': str(w['admin']), 'capabilities': ['read', 'prepare', 'export'], 'reason': 'Reviewed rental reader'},
                headers={'Idempotency-Key': str(uuid.uuid4())})
            assert grant.status_code == 201, grant.text
        for person_key in ('person', 'hidden_person'):
            domain = await api.post('/api/person-data-domains',
                json={'person_id': str(w[person_key]), 'reason_code': 'INITIAL_SETUP'},
                headers={'Idempotency-Key': str(uuid.uuid4())})
            assert domain.status_code == 201, domain.text
            grant = await api.post(f"/api/person-data-domains/{domain.json()['id']}/grants",
                json={'user_id': str(w['admin']), 'capabilities': ['read', 'prepare', 'export'], 'reason_code': 'TEAM_ACCESS'},
                headers={'Idempotency-Key': str(uuid.uuid4())})
            assert grant.status_code == 201, grant.text
        created = await api.post('/api/settlements', json={
            'heating_advance_payments_total': '0.00', 'property_id': str(w['property']), 'lease_agreement_id': str(w['lease']),
            'period_start': '2026-01-01', 'period_end': '2026-12-31', 'advance_payments_total': '0.00'})
        assert created.status_code == 201, created.text
        run = uuid.UUID(created.json()['id'])
        coverage = await attest(api, 'settlement', str(run),
            {'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'MANUAL', 'advance_payments_total': '0.00', 'advance_payments_source': 'MANUAL'})
        assert coverage.status_code == 201, coverage.text
        computed = await api.post(f'/api/settlements/{run}/compute', json={})
        assert computed.status_code == 200, computed.text
    plan = await rent_db.scalar(text('''INSERT INTO economic_plan(organization_id,property_id,plan_year,
      period_start,period_end,status,engine_version,snapshot_payload,snapshot_sha256) VALUES (:org,:plan_property,2026,
      '2026-01-01','2026-12-31','draft','test','{}',repeat('a',64)) RETURNING id'''), w)
    await rent_db.execute(text("INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,label,planned_amount) VALUES (:org,:plan,'SUBTOTAL','Draft personal label',99)"), {**w, 'plan': plan})
    scope = await rent_db.scalar(text('''INSERT INTO accounting_scope(organization_id,property_id,scope_type,
      label,valid_from,whole_property,origin,created_by) VALUES (:org,:plan_property,'WEG',
      'Retained configuration','2026-01-01',true,'REVIEWED',:admin) RETURNING id'''), w)
    await rent_db.execute(text('''INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
      economic_plan_id,origin,reason,reviewed_by) VALUES (:org,:plan_property,:scope,:plan,
      'REVIEWED','Historical financial binding',:admin)'''), {**w, 'scope': scope, 'plan': plan})
    await rent_db.execute(text('''INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
      VALUES (:org,:scope,:admin,ARRAY['read','prepare','confirm','approve','export'],:admin,'Reviewed live financial reader')'''),
      {**w, 'scope': scope})
    rental_scope = await rent_db.scalar(text('''INSERT INTO accounting_scope(organization_id,property_id,scope_type,
      label,valid_from,whole_property,origin,created_by) VALUES (:org,:property,'MIET',
      'Rental scope','2026-01-01',true,'REVIEWED',:admin) RETURNING id'''), w)
    await rent_db.execute(text('''INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
      VALUES (:org,:scope,:admin,ARRAY['read','prepare','confirm','approve','send','export'],:admin,'Reviewed rental finance')'''),
      {**w, 'scope': rental_scope})
    await rent_db.execute(text('''INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,
      settlement_run_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,:run,
      'REVIEWED','Historical settlement binding',:admin)'''), {**w, 'scope': rental_scope, 'run': run})
    bound_notice = uuid.uuid4()
    await rent_db.execute(text('''INSERT INTO dunning_scope_context(organization_id,dunning_notice_id,scope_id,
      lease_agreement_id,period_start,period_end,created_by,reason) VALUES (:org,:notice,:scope,:lease,
      '2026-01-01','2026-12-31',:admin,'Reviewed rental dunning')'''), {**w, 'scope': rental_scope, 'notice': bound_notice})
    await rent_db.execute(text('''INSERT INTO dunning_notice(id,organization_id,tenant_profile_id,
      level,issue_date,due_date,principal_amount,fee_amount,total_amount,status)
      VALUES (:notice,:org,:tenant,1,'2026-01-01','2026-02-01',99,0,99,'draft')'''), {**w, 'notice': bound_notice})
    await rent_db.commit()
    assert await rent_db.scalar(text('SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run'), {'run': run}) > 0
    await rent_db.rollback()
    async with api_client(w) as api:
        if mode == 'ENFORCED':
            report = await reviewed(api)
            state = await assessment(api, report)
            assert state['acceptance_available'], json.dumps([
                {'kind': item['kind'], 'disposition': item['disposition'], 'findings': item['findings']}
                for item in await decisions(api, report) if item['disposition'] == 'BLOCKED'])
            response = await api.post(f"/api/access-preparation/snapshots/{report['id']}/disposition/accept",
                json=acceptance_body(report, state), headers={'Idempotency-Key': str(uuid.uuid4())})
            assert response.status_code == 201, response.text
            decision = response.json()
            activated = await transition(api, transition_body(await status(api), 'ENFORCED', decision))
            assert activated.status_code == 201, activated.text
        # A historical unclassified notice can exist after activation. The
        # existing migration-owner fixture path admits it without altering guards.
        notice = await rent_db.scalar(text('''INSERT INTO dunning_notice(organization_id,tenant_profile_id,
          level,issue_date,due_date,principal_amount,fee_amount,total_amount,status)
          VALUES (:org,:tenant,1,'2026-01-01','2026-02-01',99,0,99,'draft') RETURNING id'''), w)
        await rent_db.commit()
        if mode == 'ENFORCED':
            # Isolate each real authorization trigger from target-table RLS:
            # a caller-set flag must not pass a SECURITY DEFINER capability check.
            from sqlalchemy.exc import DBAPIError
            for function, table in [
                ('guard_financial_source_input', 'settlement_line'),
                ('guard_strict_financial_resource', 'economic_plan'),
                ('authorize_bound_financial_write', 'economic_plan'),
                ('authorize_dunning_write', 'dunning_notice'),
            ]:
                await rent_db.execute(text(f'CREATE TEMP TABLE {table} (LIKE public.{table}) ON COMMIT DROP'))
                await rent_db.execute(text(f'INSERT INTO pg_temp.{table} SELECT * FROM public.{table} WHERE organization_id=:org'), w)
                assert await rent_db.scalar(text(f'SELECT count(*) FROM pg_temp.{table}')) > 0
                await rent_db.execute(text(f'GRANT SELECT,DELETE ON pg_temp.{table} TO app_rw'))
                await rent_db.execute(text(f'CREATE TRIGGER authorization_probe BEFORE DELETE ON pg_temp.{table} FOR EACH ROW EXECUTE FUNCTION public.{function}()'))
                await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id','',true),set_config('app.organization_erasure','on',true)"), {'org': str(w['org'])})
                await rent_db.execute(text('SET LOCAL SESSION AUTHORIZATION app_rw'))
                try:
                    with pytest.raises(DBAPIError) as refused:
                        async with rent_db.begin_nested():
                            await rent_db.execute(text(f'DELETE FROM pg_temp.{table}'))
                    assert refused.value.orig.sqlstate == '42501', function
                finally:
                    await rent_db.execute(text('SET LOCAL SESSION AUTHORIZATION DEFAULT'))
                await rent_db.execute(text(f'DROP TABLE pg_temp.{table}'))
            await rent_db.rollback()
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await rent_db.scalar(text("SELECT COALESCE(NULLIF(current_setting('app.current_user_id',true),''),'')")) == ''
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await rent_db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), w) == 'deleted_pending_retention'
    assert await rent_db.scalar(text('SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run'), {'run': run}) == 0
    assert await rent_db.scalar(text('SELECT count(*) FROM economic_plan_line WHERE economic_plan_id=:plan'), {'plan': plan}) == 0
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_notice WHERE id=:notice'), {'notice': notice}) == 0
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_notice WHERE id=:notice'), {'notice': bound_notice}) == 1
    if mode == 'ENFORCED':
        assert await rent_db.scalar(text('SELECT reason FROM property_source_security WHERE organization_id=:org'), w) == 'Gelöscht'
    assert await rent_db.scalar(text("SELECT COALESCE(current_setting('app.organization_erasure',true),'')")) != 'on'
    await rent_db.rollback()


async def test_erasure_scrubs_mutable_retained_text_and_keeps_immutable_fields(rent_world, rent_db, export_store):
    from tests.test_letters import create_template
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    marker = 'PrivateConfigurationMarker'
    async with api_client(w) as api:
        for _ in range(2):
            await create_template(api, name=marker, subject=marker, body=marker)
    job = await rent_db.scalar(text('''INSERT INTO declaration_import(organization_id,mode,target_property_id,
      status,initiated_by,max_cost_usd) VALUES (:org,'EXISTING_PROPERTY',:property,'DRAFT',:admin,1) RETURNING id'''), w)
    assignment = await rent_db.scalar(text('''INSERT INTO property_assignment(organization_id,property_id,stable_key,
      assignment_type,designation,location,description,details_json,source_import_id)
      VALUES (:org,:property,'synthetic-assignment','OTHER',CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text),
      jsonb_build_object('personal',CAST(:marker AS text)),:job) RETURNING id'''), {**w, 'job': job, 'marker': marker})
    params = {**w, 'job': job, 'marker': marker, 'assignment': assignment}
    await rent_db.execute(text('''INSERT INTO property_legal_reference(organization_id,property_id,reference_type,
      district,cadastral_district,field_number,parcel,sheet,details_json,source_import_id) VALUES (:org,:property,CAST(:marker AS text),
      CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text),
      jsonb_build_object('personal',CAST(:marker AS text)),:job)'''), params)
    rule = await rent_db.scalar(text('''INSERT INTO property_rule(organization_id,property_id,stable_key,topic,title,
      summary,scope_json,effect_json,source_import_id,approved_by,approved_at,search_text)
      VALUES (:org,:property,'synthetic-rule','OTHER',CAST(:marker AS text),CAST(:marker AS text),
      '{}','{}',:job,:admin,now(),CAST(:marker AS text)) RETURNING id'''), params)
    import hashlib
    original = b'%PDF-1.4 synthetic retained declaration'
    stored = export_store.put(f"{w['org']}/declaration.pdf", original, content_type='application/pdf')
    document = await rent_db.scalar(text('''INSERT INTO property_document(organization_id,property_id,doc_type,
      original_filename,mime_type,content_byte_size,content_sha256,storage_uri,storage_backend,page_count,uploaded_by,deed_reference)
      VALUES (:org,:property,'DECLARATION','synthetic.pdf','application/pdf',:size,:digest,:uri,'LOCAL_FS',1,:admin,:marker) RETURNING id'''),
      {**params, 'size': len(original), 'digest': hashlib.sha256(original).hexdigest(), 'uri': stored.uri})
    params.update(rule=rule, document=document)
    await rent_db.execute(text('''INSERT INTO property_rule_source(organization_id,property_id,property_rule_id,
      property_document_id,pdf_page,printed_page,section,quote,field_path) VALUES (:org,:property,:rule,:document,1,
      CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text),CAST(:marker AS text))'''), params)
    await rent_db.execute(text('''INSERT INTO property_rule_source(organization_id,property_id,property_rule_id,
      property_document_id,pdf_page,quote,field_path) VALUES (:org,:property,:rule,:document,1,
      CAST(:marker AS text),CAST(:marker AS text)||'-second-field')'''), params)
    await rent_db.execute(text('''INSERT INTO approved_fact_source(organization_id,property_id,subject_kind,subject_id,
      field_key,approved_value_json,value_fingerprint,valid_from,property_document_id,pdf_page,printed_page,section,
      quote,source_import_id,search_text) VALUES (:org,:property,'ASSIGNMENT',:assignment,'description',
      to_jsonb(CAST(:marker AS text)),repeat('a',64),now(),:document,1,CAST(:marker AS text),CAST(:marker AS text),
      CAST(:marker AS text),:job,CAST(:marker AS text))'''), params)
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"), {'org': str(w['org']), 'actor': str(w['admin'])})
    await rent_db.execute(text('''INSERT INTO knowledge_budget_policy(organization_id,max_cost_usd,
      window_minutes,reservation_seconds,changed_by,reason) VALUES (:org,1,60,120,:admin,:marker)'''), {**w, 'marker': marker})
    await rent_db.commit()
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    scrubbed = {}
    for table, columns in [('letter_template', 'name,subject,body'),
                           ('property_assignment', 'designation,location,description,details_json'),
                           ('property_legal_reference', 'reference_type,district,cadastral_district,field_number,parcel,sheet,details_json'),
                           ('property_document', 'deed_reference'),
                           ('property_rule', 'search_text,search_vector'),
                           ('property_rule_source', 'printed_page,section,quote,field_path'),
                           ('approved_fact_source', 'search_text,search_vector'),
                           ('knowledge_budget_policy', 'reason')]:
        rows = (await rent_db.execute(text(f'SELECT {columns} FROM {table} WHERE organization_id=:org'), w)).all()
        scrubbed[table] = rows
    # The administrative receipt retains structure and values except the reason
    # column, which belongs to the same structural scrub set as its entity.
    audit_payloads = (await rent_db.execute(text("SELECT payload_diff FROM audit_event WHERE organization_id=:org AND action='knowledge.budget_policy_changed'"), w)).scalars().all()
    immutable_title = await rent_db.scalar(text('SELECT title FROM property_rule WHERE id=:rule'), params)
    immutable_quote = await rent_db.scalar(text('SELECT quote FROM approved_fact_source WHERE subject_id=:assignment'), params)
    await rent_db.rollback()
    for table, rows in scrubbed.items():
        assert rows and marker not in str(rows), (table, rows)
    assert marker not in str(audit_payloads)
    assert any(payload['max_cost_usd'] == 1 and payload['reason'] == 'Gelöscht' for payload in audit_payloads)
    assert immutable_title == immutable_quote == marker


@pytest.mark.parametrize('lock', ['scope-acl', 'organization-lifecycle', 'row'])
async def test_cli_skips_a_contended_organization_and_finishes_the_next(rent_world, rent_db, export_store, lock):
    from app import organization_deletion as cli
    w = rent_world
    for foreign in (False, True):
        async with api_client(w, foreign=foreign) as api:
            assert (await api.post('/api/organizations/deletion')).status_code == 200
            assert (await api.post('/api/organizations/deletion/confirm',
                                  json={'organization_name': 'T23 synthetic'})).status_code == 200
    await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id IN (:org,:foreign_org)"), w)
    await rent_db.commit()
    first, second = sorted((w['org'], w['foreign_org']))
    if lock == 'row':
        await rent_db.execute(text('SELECT 1 FROM organization_deletion WHERE organization_id=:org FOR UPDATE'), {'org': first})
    else:
        await rent_db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'), {'key': f'{lock}:{first}'})
    task = asyncio.create_task(cli.run(organization_ids=[first, second]))
    try:
        # NOWAIT admission fails at once; 15 s tolerates a loaded host and stays
        # well below the 30 s lock bound a waiting CLI would hit.
        done, _ = await asyncio.wait([task], timeout=15)
        assert done, 'CLI waited for a contended organization instead of continuing'
        result = task.result()
        assert result.completed == 1
        assert result.failed == [first]
        assert not result.cleanup_pending
    finally:
        await rent_db.rollback()
        await asyncio.gather(task, return_exceptions=True)


async def test_cli_filter_never_visits_an_unrelated_lifecycle_row(rent_world, rent_db, export_store, monkeypatch):
    from app import organization_deletion as cli
    w = rent_world
    for foreign in (False, True):
        async with api_client(w, foreign=foreign) as api:
            assert (await api.post('/api/organizations/deletion')).status_code == 200
            assert (await api.post('/api/organizations/deletion/confirm',
                                  json={'organization_name': 'T23 synthetic'})).status_code == 200
    visited = []
    original = cli.run_deletion
    async def record(db, org, **kwargs):
        visited.append(org)
        return await original(db, org, **kwargs)
    monkeypatch.setattr(cli, 'run_deletion', record)
    await cli.run(organization_ids=[w['org']])
    assert visited == [w['org']]
    await cli.run(organization_ids=[])
    assert visited == [w['org']]


@pytest.mark.parametrize('nested', [False, True])
async def test_cli_continues_after_one_due_organization_fails(rent_world, rent_db, export_store, monkeypatch, capsys, nested):
    from app import organization_deletion as cli
    from app.services.organization_deletion_service import lifecycle_lock
    w = rent_world
    for foreign in (False, True):
        async with api_client(w, foreign=foreign) as api:
            assert (await api.post('/api/organizations/deletion')).status_code == 200
            assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id IN (:org,:foreign_org)"), w)
    await rent_db.commit()
    first, second = sorted((w['org'], w['foreign_org']))
    original = cli.run_deletion
    failed_sessions = []
    async def fail_first(db, org, **kwargs):
        if org == first:
            failed_sessions.append(db)
            if nested:
                await db.begin_nested()
            await lifecycle_lock(db, org, nowait=True)
            await db.execute(text('SELECT 1 FROM organization_deletion WHERE organization_id=:org FOR UPDATE NOWAIT'), {'org': org})
            await db.execute(text("UPDATE organization SET name='Must roll back' WHERE id=:org"), {'org': org})
            raise RuntimeError('Synthetic organization erasure failure')
        assert not failed_sessions[0].in_transaction()
        # This new session must acquire every lock from the failed organization
        # before processing the next one, without waiting for teardown.
        await lifecycle_lock(db, first, nowait=True)
        await db.execute(text('SELECT 1 FROM organization_deletion WHERE organization_id=:org FOR UPDATE NOWAIT'), {'org': first})
        return await original(db, org, **kwargs)
    monkeypatch.setattr(cli, 'run_deletion', fail_first)
    run = cli.run
    results = []
    async def run_owned():
        result = await run(organization_ids=[first, second])
        results.append(result)
        return result
    monkeypatch.setattr(cli, 'run', run_owned)
    monkeypatch.setattr('sys.argv', ['organization_deletion', 'organization-deletion-run'])
    with pytest.raises(SystemExit) as stopped:
        await asyncio.to_thread(cli.main)
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert 'Organizations erased: 1' in output.out
    assert str(first) in output.err
    result, = results
    assert result.completed == 1
    assert result.failed == [first]
    async with rent_db.begin():
        states = dict((await rent_db.execute(text('SELECT organization_id,status FROM organization_deletion WHERE organization_id IN (:org,:foreign_org)'), w)).all())
        assert states == {first: 'cooling_off', second: 'deleted_pending_retention'}
        assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), {'org': first}) == 'T23 synthetic'
    monkeypatch.setattr(cli, 'run_deletion', original)
    result = await run(organization_ids=[first, second])
    assert result.completed == 1
    assert result.failed == []
    async with rent_db.begin():
        assert await rent_db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), {'org': first}) == 'deleted_pending_retention'


def test_cli_reports_failure_with_nonzero_exit_and_organization_ids(monkeypatch, capsys):
    from types import SimpleNamespace
    from app import organization_deletion as cli
    # This CI UUID is masked as an IBAN by diagnostic logging. CLI summaries
    # must still report the operator's exact failed organization IDs.
    failed = uuid.UUID('2dd33013-e544-49df-945c-3f1f7a9587f2')
    async def mixed_result():
        return SimpleNamespace(completed=1, failed=[failed], cleanup_pending=[])
    monkeypatch.setattr(cli, 'run', mixed_result)
    monkeypatch.setattr('sys.argv', ['organization_deletion', 'organization-deletion-run'])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert 'Organizations erased: 1' in output.out
    assert str(failed) in output.err


@pytest.mark.parametrize('failure_point', ['after_commit', 'retry'])
async def test_cli_counts_committed_erasure_with_pending_cleanup_once(rent_world, rent_db, export_store, monkeypatch, failure_point):
    from app import organization_deletion as cli
    from app.services import organization_deletion_service as service
    w = rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id=:org"), w)
    await rent_db.commit()
    original = service.erase_unretained_files
    def fail_cleanup(*args):
        raise OSError('Synthetic cleanup failure')
    target = service if failure_point == 'after_commit' else cli
    monkeypatch.setattr(target, 'erase_unretained_files', fail_cleanup)
    result = await cli.run(organization_ids=[w['org'], w['foreign_org']])
    assert result.completed == 1
    assert result.failed == []
    assert result.cleanup_pending == [w['org']]
    assert await rent_db.scalar(text('SELECT status FROM organization_deletion WHERE organization_id=:org'), w) == 'deleted_pending_retention'
    await rent_db.rollback()
    monkeypatch.setattr(target, 'erase_unretained_files', original)
    retried = await cli.run(organization_ids=[w['org'], w['foreign_org']])
    assert retried.completed == 0
    assert retried.failed == retried.cleanup_pending == []


def test_cli_reports_pending_cleanup_with_nonzero_exit(monkeypatch, capsys):
    from app import organization_deletion as cli
    org = uuid.uuid4()
    async def pending_result():
        return cli.ErasureResult(completed=1, cleanup_pending=[org])
    monkeypatch.setattr(cli, 'run', pending_result)
    monkeypatch.setattr('sys.argv', ['organization_deletion', 'organization-deletion-run'])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert 'Organizations erased: 1' in output.out
    assert 'Organizations failed:' not in output.err
    assert f'Organizations erased, file cleanup pending/retry: {org}' in output.err


async def test_overdue_failed_deletion_can_still_be_cancelled(rent_world, rent_db, export_store):
    async with api_client(rent_world) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
        await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id=:org"), rent_world)
        await rent_db.commit()
        answer = await api.post('/api/organizations/deletion/cancel')
        assert answer.status_code == 200, answer.text


async def test_preview_confirmation_readonly_and_cancel(rent_world, rent_db, export_store):
    async with api_client(rent_world) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body['status'] == 'requested'
        assert body['export_url'] == '/api/organizations/export'
        assert 'Nach der Löschung ist keine Anmeldung mehr möglich' in body['notice']
        assert body['retention']['erased']['person'] == 2
        wrong = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'wrong'})
        assert wrong.status_code == 422
        confirmed = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()['status'] == 'cooling_off'
        assert (await api.post('/api/persons', json={'last_name': 'Forbidden'})).status_code == 409
        assert (await api.get('/api/organizations/me')).json()['deletion']['status'] == 'cooling_off'
        # Export is available immediately before and during the cooling-off.
        assert (await api.post('/api/organizations/export')).status_code == 200
        cancelled = await api.post('/api/organizations/deletion/cancel')
        assert cancelled.status_code == 200, cancelled.text
        assert (await api.post('/api/persons', json={'last_name': 'Allowed'})).status_code == 201


async def test_due_run_erases_all_unbound_text_preserves_retention_and_blocks_owner(rent_world, rent_db, export_store):
    w = rent_world
    marker = 'PrivateErasureMarker'
    await rent_db.execute(text('''UPDATE person SET first_name=:marker,email='PrivateErasureMarker@example.invalid',
        street=:marker,iban='DE89370400440532013000' WHERE organization_id=:org'''), {'org': w['org'], 'marker': marker})
    await rent_db.execute(text("UPDATE lease_agreement SET notes=:marker WHERE organization_id=:org"), {'org': w['org'], 'marker': marker})
    await rent_db.execute(text('''INSERT INTO audit_event(organization_id,actor_user_id,entity_type,entity_id,action,payload_diff)
      VALUES (:org,:admin,'person',:person,'mail_prepared',jsonb_build_object(
        'person_id',CAST(CAST(:person AS uuid) AS text),'email','PrivateErasureMarker@example.invalid',
        'nested',jsonb_build_array(jsonb_build_object('name',CAST(:marker AS text)))))'''), {**w, 'marker': marker})
    await rent_db.commit()
    orphan = export_store.put(f"{w['org']}/orphan.bin", marker.encode(), content_type='text/plain')
    retained = (await rent_db.execute(text("SELECT id,row_to_json(a)::text FROM audit_event a WHERE organization_id=:org"), w)).all()
    async with api_client(w) as api:
        changed = await api.patch('/api/auth/preferences', json={'design_theme': 'warm'})
        assert changed.status_code == 200, changed.text
        assert changed.json() == {'design_theme': 'warm'}
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    await rent_db.rollback()
    from app.services.organization_deletion_service import run_deletion
    future = datetime.now(timezone.utc) + timedelta(days=8)
    async with rent_db.begin():
        await rent_db.execute(text("""UPDATE "user" SET design_theme='warm' WHERE id=:foreign_admin"""), w)
        await run_deletion(rent_db, w['org'], now=future)
        assert await rent_db.scalar(text('SELECT design_theme FROM "user" WHERE id=:foreign_admin'), w) == 'warm'
        await rent_db.execute(text('UPDATE "user" SET design_theme=DEFAULT WHERE id=:foreign_admin'), w)
    async with api_client(w) as former_owner:
        assert (await former_owner.get('/api/auth/session')).status_code == 401
    assert await rent_db.scalar(text('SELECT design_theme FROM "user" WHERE id=:admin'), w) == 'klar'
    assert not export_store.exists(orphan.uri)
    stored = dict((await rent_db.execute(text("SELECT id,row_to_json(a)::text FROM audit_event a WHERE organization_id=:org"), w)).all())
    assert all({k: v for k, v in json.loads(stored[identity]).items() if k != 'payload_diff'} ==
               {k: v for k, v in json.loads(data).items() if k != 'payload_diff'} for identity, data in retained)
    # Scan every text-like column, JSON included, of every organization-owned row.
    state = await rent_db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w)
    assert state['retained']
    specs = (await rent_db.execute(text('''SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relkind='r' AND EXISTS(SELECT 1 FROM pg_attribute a
        WHERE a.attrelid=c.oid AND a.attname='organization_id')'''))).scalars().all()
    for name in specs:
        rows = (await rent_db.execute(text(f'SELECT row_to_json(t)::text FROM "{name}" t WHERE organization_id=:org'), w)).scalars().all()
        retained_ids = {item['id'] for item in state['retained'].get(name, [])}
        for data in rows:
            row = json.loads(data)
            if str(row.get('id')) not in retained_ids:
                assert marker not in data, (name, row)
    assert all(marker.encode() not in path.read_bytes() for path in export_store._root.rglob('*.bin'))
    await assert_no_person_marker(rent_db, w['org'], marker)
    await rent_db.rollback()


async def test_retained_voucher_and_bound_person_are_unchanged(rent_world, rent_db, export_store):
    from app.core.security import hash_password
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    email = await rent_db.scalar(text('SELECT email FROM "user" WHERE id=:admin'), w)
    await rent_db.execute(text('''UPDATE person SET first_name='Erika',last_name='Retained voucher addressee',
      email='retained@example.invalid',iban='DE89370400440532013000',street='Retained street 1'
      WHERE id=:person'''), w)
    personal_before = (await rent_db.execute(text('SELECT first_name,last_name,email,iban,street FROM person WHERE id=:person'), w)).one()
    await rent_db.execute(text('UPDATE "user" SET password_hash=:password WHERE id=:admin'), {**w, 'password': hash_password('Deletion-Owner-Password-123')})
    vendor = await rent_db.scalar(text('INSERT INTO vendor(organization_id,person_id) VALUES (:org,:person) RETURNING id'), w)
    category = await rent_db.scalar(text('SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1'))
    await rent_db.execute(text('''INSERT INTO cost_entry(organization_id,property_id,cost_category_id,cost_category_plan_version,
      vendor_id,invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source)
      VALUES (:org,:property,:category,1,:vendor,'2026-01-01','2026-01-01','2026-12-31',99,'UMLAGEFAEHIG','confirmed','MANUAL')'''), {**w, 'vendor': vendor, 'category': category})
    await rent_db.commit()
    before = (await rent_db.execute(text('SELECT row_to_json(t)::text FROM cost_entry t WHERE organization_id=:org'), w)).scalars().all()
    person = await rent_db.scalar(text('SELECT last_name FROM person WHERE id=:person'), w)
    await rent_db.rollback()
    async with api_client(w) as api:
        signed_in = await api.post('/api/auth/login', json={'email': email, 'password': 'Deletion-Owner-Password-123'})
        assert signed_in.status_code == 200, signed_in.text
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['cost_entry']['count'] == 1
        assert preview.json()['retention']['erased']['person'] == 1
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    after = (await rent_db.execute(text('SELECT row_to_json(t)::text FROM cost_entry t WHERE organization_id=:org'), w)).scalars().all()
    assert before == after
    row = (await rent_db.execute(text('SELECT last_name,processing_restricted FROM person WHERE id=:person'), w)).one()
    assert row == (person, True)
    assert (await rent_db.execute(text('SELECT first_name,last_name,email,iban,street FROM person WHERE id=:person'), w)).one() == personal_before
    async with api_client(w) as api:
        login = await api.post('/api/auth/login', json={'email': email, 'password': 'Deletion-Owner-Password-123'})
        assert login.status_code == 401, login.text
    await rent_db.rollback()


async def test_legacy_finalized_plan_keeps_owner_name_history(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    from app.services.render_names import _owner_names_map
    w = rent_world
    owner = await rent_db.scalar(text("INSERT INTO owner_profile(organization_id,person_id,notes) VALUES (:org,:person,'PrivateOwnerNotes') RETURNING id"), w)
    await rent_db.execute(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) VALUES (:org,:unit,:owner,'2020-01-01')"), {**w, 'owner': owner})
    await rent_db.execute(text('''INSERT INTO economic_plan(organization_id,property_id,plan_year,period_start,period_end,
      reserve_contribution_total,status,engine_version,snapshot_payload,snapshot_sha256)
      VALUES (:org,:property,2026,'2026-01-01','2026-12-31',0,'finalized','legacy','{}',repeat('a',64))'''), w)
    await rent_db.commit()
    before = await _owner_names_map(rent_db, w['org'], w['property'])
    assert before
    await rent_db.rollback()
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    try:
        assert await _owner_names_map(rent_db, w['org'], w['property']) == before
        assert await rent_db.scalar(text('SELECT notes FROM owner_profile WHERE id=:owner'), {'owner': owner}) == 'Gelöscht'
        await assert_no_person_marker(rent_db, w['org'], 'PrivateOwnerNotes')
    finally:
        await rent_db.rollback()



async def test_unused_sepa_consent_does_not_bind_person_to_retention(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:value,true)"), {'value': str(w['org'])})
    bank = await rent_db.scalar(text("INSERT INTO bank_account(organization_id,property_id,account_type,label) VALUES (:org,:property,'LAUFEND','Unused bank') RETURNING id"), w)
    await rent_db.execute(text('''INSERT INTO sepa_creditor(organization_id,bank_account_id,creditor_id,name,country,town,bank_fingerprint,bank_authorized)
      VALUES (:org,:bank,'DE98ZZZ09999999999','PrivateUnusedCreditor','DE','Berlin',repeat('a',64),true)'''), {**w, 'bank': bank})
    await rent_db.execute(text('''INSERT INTO sepa_mandate(organization_id,bank_account_id,tenant_profile_id,creditor_id,reference,signed_on,
      sequence_type,debtor_country,source_fingerprint,original_reference)
      VALUES (:org,:bank,:tenant,'DE98ZZZ09999999999','UNUSED','2026-01-01','FRST','DE',repeat('a',64),'PrivateUnusedReference')'''), {**w, 'bank': bank})
    await rent_db.commit()
    async with api_client(w) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert 'sepa_mandate' not in preview.json()['retention']['retained']
        assert preview.json()['retention']['erased']['person'] == 2
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await rent_db.scalar(text('SELECT count(*) FROM sepa_mandate WHERE organization_id=:org'), w) == 0
    assert await rent_db.scalar(text('SELECT count(*) FROM person WHERE organization_id=:org AND anonymized_at IS NOT NULL'), w) == 2
    await rent_db.rollback()


async def test_rental_settlement_does_not_retain_unrelated_owner_person(rent_world, rent_db, export_store):
    w = rent_world
    owner = await rent_db.scalar(text('INSERT INTO owner_profile(organization_id,person_id) VALUES (:org,:hidden_person) RETURNING id'), w)
    await rent_db.execute(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) VALUES (:org,:unit,:owner,'2020-01-01')"), {**w, 'owner': owner})
    await rent_db.execute(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,period_start,period_end,
      unit_id,lease_agreement_id,tenant_profile_id,status,engine_version)
      VALUES (:org,:property,'BK_MIETER','2026-01-01','2026-12-31',:unit,:lease,:tenant,'finalized','legacy')'''), w)
    await rent_db.commit()
    async with api_client(w) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert 'ownership_history' not in preview.json()['retention']['retained']
        assert preview.json()['retention']['erased']['person'] == 1


async def test_database_cooling_off_guard_refuses_a_previously_authenticated_write(rent_world, export_store):
    from app.main import app
    from app.core.tenant import AuthContext, get_current_user
    w = rent_world
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
        # Simulate authentication completing just before another transaction
        # confirms deletion. The write must still fail at the DB guard.
        async def previously_authenticated():
            return AuthContext(w['admin'], w['org'], 'OWNER_ADMIN')
        app.dependency_overrides[get_current_user] = previously_authenticated
        try:
            answer = await api.post('/api/persons', json={'last_name': 'Must not be committed'})
            assert answer.status_code == 409, answer.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)


async def test_each_retained_voucher_kind_keeps_row_and_original_hashes(rent_world, rent_db, export_store):
    import hashlib
    import uuid
    from app.services.organization_deletion_service import run_deletion
    from app.core.storage import make_storage_key
    w = rent_world
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:value,true)"), {'value': str(w['org'])})
    vendor = await rent_db.scalar(text('INSERT INTO vendor(organization_id,person_id) VALUES (:org,:person) RETURNING id'), w)
    category = await rent_db.scalar(text('SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1'))
    cost = await rent_db.scalar(text('''INSERT INTO cost_entry(organization_id,property_id,cost_category_id,cost_category_plan_version,
      vendor_id,invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source)
      VALUES (:org,:property,:category,1,:vendor,'2026-01-01','2026-01-01','2026-12-31',99,'UMLAGEFAEHIG','confirmed','MANUAL') RETURNING id'''), {**w, 'vendor': vendor, 'category': category})
    bank = await rent_db.scalar(text("INSERT INTO bank_account(organization_id,property_id,account_type,label) VALUES (:org,:property,'LAUFEND','Retained bank') RETURNING id"), w)
    await rent_db.execute(text('''INSERT INTO payment(organization_id,bank_account_id,property_id,direction,amount,value_date,
      tenant_profile_id,payment_type,lease_agreement_id,period_year,period_month,status,retention_until)
      VALUES (:org,:bank,:property,'IN',99,'2026-01-01',:tenant,'KALTMIETE',:lease,2026,1,'booked','2034-12-31')'''), {**w, 'bank': bank})
    run = await rent_db.scalar(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,period_start,period_end,
      unit_id,lease_agreement_id,tenant_profile_id,status,engine_version)
      VALUES (:org,:property,'BK_MIETER','2026-01-01','2026-12-31',:unit,:lease,:tenant,'finalized','legacy') RETURNING id'''), w)
    await rent_db.execute(text("INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount) VALUES (:org,:run,'SUBTOTAL','Retained total',99)"), {**w, 'run': run})
    plan = await rent_db.scalar(text('''INSERT INTO economic_plan(organization_id,property_id,plan_year,period_start,period_end,
      reserve_contribution_total,status,engine_version) VALUES (:org,:property,2026,'2026-01-01','2026-12-31',0,'finalized','legacy') RETURNING id'''), w)
    await rent_db.execute(text("INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,label,planned_amount) VALUES (:org,:plan,'SUBTOTAL','Retained planned total',99)"), {**w, 'plan': plan})
    await rent_db.execute(text('''INSERT INTO dunning_notice(organization_id,tenant_profile_id,level,issue_date,due_date,
      principal_amount,fee_amount,total_amount,status,issued_at,issued_by)
      VALUES (:org,:tenant,1,'2026-01-01','2026-02-01',99,0,99,'issued',now(),:admin)'''), w)
    original = b'%PDF-1.4\nRetained original with personal invoice content\n%%EOF'
    digest = hashlib.sha256(original).hexdigest()
    stored = export_store.put(make_storage_key(str(w['org']), digest), original, content_type='application/pdf')
    doc = uuid.uuid4()
    await rent_db.execute(text('''INSERT INTO invoice_document(id,organization_id,cost_entry_id,uploaded_by,
      storage_backend,storage_uri,original_filename,mime_type,content_byte_size,content_sha256,version,chain_root_id,status,released_at,retention_until)
      VALUES (:doc,:org,:cost,:admin,'LOCAL_FS',:uri,'Retained.pdf','application/pdf',:size,:digest,1,:doc,'active',now(),'2034-12-31')'''),
      {**w, 'doc': doc, 'cost': cost, 'uri': stored.uri, 'size': len(original), 'digest': digest})
    await rent_db.commit()
    kinds = ('cost_entry','payment','settlement_run','settlement_line','economic_plan','economic_plan_line','dunning_notice','invoice_document','document_ref')
    async def hashes():
        return {kind: hashlib.sha256('\n'.join((await rent_db.execute(text(f'SELECT row_to_json(t)::text FROM "{kind}" t WHERE organization_id=:org ORDER BY id'), w)).scalars()).encode()).hexdigest() for kind in kinds}
    before = await hashes()
    await rent_db.rollback()
    async with api_client(w) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        for kind in kinds:
            assert preview.json()['retention']['retained'][kind]['count'] == 1, kind
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert await hashes() == before
    assert hashlib.sha256(export_store.get(stored.uri)).hexdigest() == digest
    await rent_db.rollback()


async def test_erasure_retains_a_weg_correction_draft_as_the_ancestor_of_the_statement_it_corrects(rent_world, rent_db, export_store):
    """A correction draft is deletable by its own rule (#1116), but the finalized statement names it: erasure retains both."""
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    draft = await rent_db.scalar(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,period_start,period_end,status,engine_version)
      VALUES (:org,:property,'WEG_JAHRESABRECHNUNG','2026-01-01','2026-12-31','draft','legacy') RETURNING id'''), w)
    original = await rent_db.scalar(text('''INSERT INTO settlement_run(organization_id,property_id,run_type,period_start,period_end,status,engine_version)
      VALUES (:org,:property,'WEG_JAHRESABRECHNUNG','2026-01-01','2026-12-31','finalized','legacy') RETURNING id'''), w)
    await rent_db.execute(text('UPDATE settlement_run SET superseded_by_id=:draft WHERE id=:original'), {'draft': draft, 'original': original})
    await rent_db.commit()
    async with api_client(w) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['retained']['settlement_run']['count'] == 2
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    rows = (await rent_db.execute(text('SELECT id,status,superseded_by_id FROM settlement_run WHERE organization_id=:org ORDER BY status'), w)).all()
    assert [(row.id, row.status, row.superseded_by_id) for row in rows] == [(draft, 'draft', None), (original, 'finalized', draft)]
    await rent_db.rollback()


def test_file_erasure_refuses_a_symlink_to_another_organization(tmp_path):
    import uuid
    import pytest
    from app.core.storage import LocalFsDocumentStore, get_store, set_store
    from app.services.organization_deletion_service import erase_unretained_files
    previous = get_store()
    try:
        store = LocalFsDocumentStore(tmp_path)
        set_store(store)
        source, foreign = uuid.uuid4(), uuid.uuid4()
        original = store.put(f'{foreign}/original.bin', b'foreign retained original', content_type='text/plain')
        (tmp_path / str(source)).symlink_to(tmp_path / str(foreign), target_is_directory=True)
        with pytest.raises(RuntimeError, match='Unexpected link'):
            erase_unretained_files(source, set())
        assert store.get(original.uri) == b'foreign retained original'
    finally:
        set_store(previous)


def import_run(root, organization):
    """A run directory with a member in it, as an import killed before its cleanup leaves one (#1333)."""
    run = root / '.organization-imports' / str(organization) / str(uuid.uuid4())
    run.mkdir(parents=True)
    (run / '0').write_bytes(b'extracted person row of ' + str(organization).encode())
    return run


def test_file_erasure_removes_the_import_runs_of_that_organization_only(tmp_path):
    from app.core.storage import LocalFsDocumentStore, get_store, set_store
    from app.services.organization_deletion_service import erase_unretained_files
    previous = get_store()
    try:
        set_store(LocalFsDocumentStore(tmp_path))
        erased, kept = uuid.uuid4(), uuid.uuid4()
        killed = [import_run(tmp_path, erased), import_run(tmp_path, erased)]
        foreign = import_run(tmp_path, kept)
        erase_unretained_files(erased, set())
        assert not (tmp_path / '.organization-imports' / str(erased)).exists()
        assert not any(run.exists() for run in killed)
        assert (foreign / '0').read_bytes() == b'extracted person row of ' + str(kept).encode()
    finally:
        set_store(previous)


@pytest.mark.parametrize('place', ['organization', 'root', 'member'])
def test_file_erasure_refuses_a_link_in_the_import_storage(tmp_path, place):
    from app.core.storage import LocalFsDocumentStore, get_store, set_store
    from app.services.organization_deletion_service import erase_unretained_files
    previous = get_store()
    try:
        set_store(LocalFsDocumentStore(tmp_path))
        erased, kept = uuid.uuid4(), uuid.uuid4()
        foreign = import_run(tmp_path, kept)
        imports = tmp_path / '.organization-imports'
        if place == 'organization':
            (imports / str(erased)).symlink_to(imports / str(kept), target_is_directory=True)
        elif place == 'root':
            moved = tmp_path / 'moved-imports'
            imports.rename(moved)
            imports.symlink_to(moved, target_is_directory=True)
        else:
            run = import_run(tmp_path, erased)
            (run / 'link').symlink_to(foreign / '0')
        with pytest.raises(RuntimeError, match='Unexpected link'):
            erase_unretained_files(erased, set())
        assert (foreign / '0').read_bytes() == b'extracted person row of ' + str(kept).encode()
    finally:
        set_store(previous)


async def test_erasure_removes_the_import_runs_a_killed_import_left(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    killed, foreign = import_run(export_store._root, w['org']), import_run(export_store._root, w['foreign_org'])
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await rent_db.execute(text("SELECT set_config('app.current_user_id','',true)"))
        assert await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    assert not killed.exists() and not killed.parent.exists()
    assert (foreign / '0').is_file()
    await rent_db.rollback()


async def test_expired_personal_binding_is_anonymized_without_changing_voucher(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    # A new configuration reference must not extend an expired voucher deadline.
    async with api_client(w) as api:
        domain = await api.post('/api/person-data-domains',
            json={'person_id': str(w['person']), 'reason_code': 'INITIAL_SETUP'},
            headers={'Idempotency-Key': str(uuid.uuid4())})
        assert domain.status_code == 201, domain.text
    marker = 'PrivateVendorPerson'
    await rent_db.execute(text('UPDATE person SET first_name=:marker WHERE id=:person'), {**w, 'marker': marker})
    vendor = await rent_db.scalar(text('''INSERT INTO vendor(organization_id,person_id,notes,tax_id,vat_id)
      VALUES (:org,:person,:marker,:marker,:marker) RETURNING id'''), {**w, 'marker': marker})
    category = await rent_db.scalar(text('SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1'))
    await rent_db.execute(text('''INSERT INTO cost_entry(organization_id,property_id,cost_category_id,cost_category_plan_version,
      vendor_id,invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source)
      VALUES (:org,:property,:category,1,:vendor,'2000-01-01','2000-01-01','2000-12-31',99,'UMLAGEFAEHIG','confirmed','MANUAL')'''), {**w, 'vendor': vendor, 'category': category})
    await rent_db.commit()
    before = (await rent_db.execute(text('SELECT row_to_json(t)::text FROM cost_entry t WHERE organization_id=:org'), w)).scalars().all()
    await rent_db.rollback()
    async with api_client(w) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        assert preview.json()['retention']['erased']['person'] == 2
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    async with rent_db.begin():
        await run_deletion(rent_db, w['org'], now=datetime.now(timezone.utc) + timedelta(days=8))
    try:
        assert await rent_db.scalar(text('SELECT last_name FROM person WHERE id=:person'), w) == 'Anonymisiert'
        assert (await rent_db.execute(text('SELECT row_to_json(t)::text FROM cost_entry t WHERE organization_id=:org'), w)).scalars().all() == before
        assert (await rent_db.execute(text('SELECT notes,tax_id,vat_id FROM vendor WHERE id=:vendor'), {'vendor': vendor})).one() == ('Gelöscht', 'Gelöscht', 'Gelöscht')
        await assert_no_person_marker(rent_db, w['org'], marker)
    finally:
        await rent_db.rollback()


async def test_erasure_scrubs_expired_person_and_former_user_payloads_only(rent_world, rent_db, export_store):
    from app.services.organization_deletion_service import retained_hash, run_deletion
    w = rent_world
    private = {'person_id': str(w['person']), 'email': 'ExpiredPrivate@example.invalid',
               'first_name': 'ExpiredPrivateName', 'last_name': 'ExpiredPrivateSurname',
               'street': 'ExpiredPrivateStreet', 'phone': '+493012345678',
               'iban': 'DE89370400440532013000', 'zip_code': '12345', 'city': 'ExpiredPrivateCity'}
    await rent_db.execute(text('''UPDATE person SET first_name=:first_name,last_name=:last_name,email=:email,
      street=:street,phone=:phone,iban=:iban,zip_code=:zip_code,city=:city WHERE id=:person'''), {**w, **private})
    former_email = 'FormerPrivate@example.invalid'
    await rent_db.execute(text('UPDATE "user" SET email=:email WHERE id=:admin'), {**w, 'email': former_email})
    category = await rent_db.scalar(text('SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1'))
    for person, year in ((w['person'], 2000), (w['hidden_person'], 2026)):
        vendor = await rent_db.scalar(text('INSERT INTO vendor(organization_id,person_id) VALUES (:org,:person) RETURNING id'),
                                     {**w, 'person': person})
        await rent_db.execute(text('''INSERT INTO cost_entry(organization_id,property_id,cost_category_id,cost_category_plan_version,
          vendor_id,invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source)
          VALUES (:org,:property,:category,1,:vendor,:start,:start,:end,99,'UMLAGEFAEHIG','confirmed','MANUAL')'''),
          {**w, 'category': category, 'vendor': vendor, 'start': datetime(year, 1, 1).date(), 'end': datetime(year, 12, 31).date()})
    bound = {'person_id': str(w['hidden_person']), 'email': 'BoundPrivate@example.invalid', 'name': 'BoundPrivateName'}
    operational = {'id': str(uuid.uuid4()), 'status': 'prepared', 'created_at': '2026-01-01T00:00:00Z',
                   'content_sha256': 'a' * 64, 'bytes': 123}
    identities = []
    for payload in ({**private, **operational}, {**bound, **operational},
                    {'email': former_email, 'recipients': [private, bound], 'reason': 'Sent to ' + private['email']}):
        identities.append(await rent_db.scalar(text('''INSERT INTO audit_event(organization_id,actor_user_id,
          entity_type,entity_id,action,payload_diff,prev_event_hash) VALUES (:org,:admin,'person',:person,
          'mail_prepared',CAST(:payload AS jsonb),repeat('b',64)) RETURNING id'''), {**w, 'payload': json.dumps(payload)}))
    request = uuid.uuid4()
    await rent_db.execute(text('''INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)
      VALUES (:org,:admin,:request,repeat('c',64),CAST(:payload AS jsonb))'''),
      {**w, 'request': request, 'payload': json.dumps({'rows': [{'kind': 'person', 'id': private['person_id'], 'key': private['email']}], 'count': 1})})
    foreign = await rent_db.scalar(text('''INSERT INTO audit_event(organization_id,actor_user_id,entity_type,entity_id,
      action,payload_diff) VALUES (:foreign_org,:foreign_admin,'person',:foreign_person,'mail_prepared',CAST(:payload AS jsonb))
      RETURNING id'''), {**w, 'payload': json.dumps(private)})
    await rent_db.commit()
    async with api_client(w) as api:
        assert (await api.post('/api/organizations/deletion')).status_code == 200
        assert (await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})).status_code == 200
    before = dict((await rent_db.execute(text('SELECT id,to_jsonb(t) FROM audit_event t WHERE organization_id=:org'), w)).all())
    await rent_db.rollback()
    future = datetime.now(timezone.utc) + timedelta(days=8)
    async with rent_db.begin():
        assert await run_deletion(rent_db, w['org'], now=future)
    after = dict((await rent_db.execute(text('SELECT id,to_jsonb(t) FROM audit_event t WHERE organization_id=:org'), w)).all())
    assert len(after) == len(before) + 1  # Only the erasure completion event is appended.
    for identity, original in before.items():
        assert {k: v for k, v in after[identity].items() if k != 'payload_diff'} == {
            k: v for k, v in original.items() if k != 'payload_diff'}
    scrubbed = after[identities[0]]['payload_diff']
    for value in private.values():
        assert value not in json.dumps(scrubbed)
    assert scrubbed['person_id'] == 'Gelöscht'
    assert all(scrubbed[key] == value for key, value in operational.items())
    assert scrubbed['_organization_erasure']['scrubbed_at'] == future.isoformat()
    assert after[identities[1]] == before[identities[1]]
    mixed = after[identities[2]]['payload_diff']
    assert former_email not in json.dumps(mixed)
    assert mixed['recipients'][1] == bound
    assert mixed['recipients'][0]['person_id'] == 'Gelöscht'
    receipt = await rent_db.scalar(text('SELECT result FROM master_import_batch WHERE organization_id=:org AND request_key=:request'),
                                   {**w, 'request': request})
    assert private['person_id'] not in json.dumps(receipt)
    assert private['email'] not in json.dumps(receipt)
    assert receipt['count'] == 1
    assert await rent_db.scalar(text('SELECT payload_diff FROM audit_event WHERE id=:id'), {'id': foreign}) == private
    state = await rent_db.scalar(text('SELECT retention FROM organization_deletion WHERE organization_id=:org'), w)
    for identity in identities:
        key = 'audit_event:' + json.dumps({'id': str(identity)}, separators=(',', ':'))
        assert state['record_hashes'][key] == retained_hash('audit_event', after[identity])
    await assert_no_person_marker(rent_db, w['org'], 'ExpiredPrivate')
    await assert_no_person_marker(rent_db, w['org'], former_email)
    await rent_db.rollback()


@pytest.mark.parametrize('role', ['app_rw', 'app_review', 'app_worker'])
@pytest.mark.parametrize('statement', ["UPDATE audit_event SET payload_diff='{}'", 'DELETE FROM audit_event'])
async def test_runtime_cannot_update_audit_payload_even_with_erasure_flag(rent_world, rent_db, role, statement):
    from sqlalchemy.exc import DBAPIError
    w = rent_world
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.organization_erasure','on',true)"),
                          {'org': str(w['org'])})
    await rent_db.execute(text(f'SET LOCAL SESSION AUTHORIZATION {role}'))
    try:
        with pytest.raises(DBAPIError) as refused:
            async with rent_db.begin_nested():
                await rent_db.execute(text(statement + ' WHERE organization_id=:org'), w)
        assert refused.value.orig.sqlstate == '42501'
    finally:
        await rent_db.execute(text('SET LOCAL SESSION AUTHORIZATION DEFAULT'))
        await rent_db.rollback()


@pytest.mark.parametrize('mutation', ["payload_diff='{}'", "action='changed'", "actor_user_id=NULL,action='changed'",
                                    "occurred_at=now()+interval '1 day'", 'entity_id=NULL', 'prev_event_hash=NULL'])
async def test_audit_guard_refuses_non_erasure_or_structural_changes(rent_world, rent_db, mutation):
    from sqlalchemy.exc import DBAPIError
    w = rent_world
    identity = await rent_db.scalar(text('''INSERT INTO audit_event(organization_id,actor_user_id,entity_type,
      entity_id,action,payload_diff,prev_event_hash) VALUES (:org,:admin,'person',:person,'mail_prepared',
      '{"email":"private@example.invalid"}',repeat('a',64)) RETURNING id'''), w)
    # Even the operator cannot mutate ordinary live history. The flagged path
    # permits payload-only changes during the actual erasure transaction.
    if mutation != "payload_diff='{}'":
        await rent_db.execute(text('''INSERT INTO organization_deletion(organization_id,status,execute_after)
          VALUES (:org,'cooling_off',now()-interval '1 day')'''), w)
        await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {'org': str(w['org'])})
        await rent_db.execute(text("SET LOCAL app.organization_erasure='on'"))
    statement = 'UPDATE audit_event SET ' + mutation
    with pytest.raises(DBAPIError):
        async with rent_db.begin_nested():
            await rent_db.execute(text(statement + ' WHERE id=:id'), {'id': identity})
    await rent_db.rollback()


@pytest.mark.parametrize('session_role', ['app_migrator', 'app_rw', 'app_worker', 'app_review'])
async def test_user_hard_delete_nulls_only_audit_actor_and_operator_can_delete_history(rent_world, rent_db, session_role):
    w = rent_world
    actor = await rent_db.scalar(text('''INSERT INTO "user"(organization_id,email,password_hash,display_name)
      VALUES (:org,'hard-delete@example.invalid','synthetic','Synthetic') RETURNING id'''), w)
    identity = await rent_db.scalar(text('''INSERT INTO audit_event(organization_id,actor_user_id,entity_type,
      entity_id,action,payload_diff) VALUES (:org,:actor,'person',:person,'person.created',
      '{"note":"preserved"}') RETURNING id'''), {**w, 'actor': actor})
    before = await rent_db.scalar(text("SELECT to_jsonb(a)-'actor_user_id' FROM audit_event a WHERE id=:id"), {'id': identity})
    # Model an authorized user deletion under each actual login. The FK action
    # executes as the table owner even when session_user is a runtime role.
    await rent_db.execute(text('''CREATE FUNCTION public.delete_audit_actor_probe(actor uuid) RETURNS void
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
      DELETE FROM public."user" WHERE id=actor $$'''))
    await rent_db.execute(text(f'SET LOCAL SESSION AUTHORIZATION {session_role}'))
    try:
        await rent_db.execute(text('SELECT public.delete_audit_actor_probe(:actor)'), {'actor': actor})
    finally:
        await rent_db.execute(text('SET LOCAL SESSION AUTHORIZATION DEFAULT'))
    after = await rent_db.scalar(text('SELECT to_jsonb(a) FROM audit_event a WHERE id=:id'), {'id': identity})
    assert after.pop('actor_user_id') is None
    assert after == before
    assert (await rent_db.execute(text('DELETE FROM audit_event WHERE id=:id'), {'id': identity})).rowcount == 1
    await rent_db.rollback()


async def test_deletion_admission_bounds_acl_before_live_principal_check(rent_world, export_store, monkeypatch):
    from sqlalchemy import event
    from app.api import organizations
    from app.core.db import get_engine

    engine = get_engine()
    def unlimited(connection):
        connection.exec_driver_sql("SET LOCAL lock_timeout='0'")
    original = organizations.require_live_principal
    observed = []
    async def check(db, auth, **kwargs):
        observed.append(await db.scalar(text('SHOW lock_timeout')))
        assert observed[-1] == '30s'
        return await original(db, auth, **kwargs)
    monkeypatch.setattr(organizations, 'require_live_principal', check)
    event.listen(engine.sync_engine, 'begin', unlimited)
    try:
        async with api_client(rent_world) as api:
            assert (await api.post('/api/organizations/deletion')).status_code == 200
            assert (await api.post('/api/organizations/deletion/confirm',
                json={'organization_name': 'T23 synthetic'})).status_code == 200
            assert (await api.post('/api/organizations/deletion/cancel')).status_code == 200
        assert observed == ['30s'] * 3
    finally:
        event.remove(engine.sync_engine, 'begin', unlimited)


async def test_household_lifecycle_guard_blocks_a_previously_authorized_writer(rent_world, rent_db):
    from app.core.db import get_tenant_session
    from sqlalchemy.exc import DBAPIError
    w = rent_world
    await rent_db.execute(text('''INSERT INTO unit_household(organization_id,unit_id,valid_from,persons,is_vacancy)
        VALUES (:org,:unit,'2026-01-01',1,false)'''), w)
    await rent_db.commit()
    try:
        async with get_tenant_session(w['org']) as db:
            await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {'actor': str(w['admin'])})
            assert await db.scalar(text('SELECT persons FROM unit_household WHERE unit_id=:unit'), w) == 1
            await rent_db.execute(text('''INSERT INTO organization_deletion(organization_id,status,execute_after)
                VALUES (:org,'cooling_off',now()+interval '7 days')'''), w)
            await rent_db.commit()
            for sql in ("INSERT INTO unit_household(organization_id,unit_id,valid_from,persons,is_vacancy) VALUES (:org,:unit,'2027-01-01',2,false)",
                        'DELETE FROM unit_household WHERE unit_id=:unit'):
                with pytest.raises(DBAPIError) as refused:
                    async with db.begin_nested():
                        await db.execute(text(sql), w)
                assert refused.value.orig.sqlstate == 'P0023'
            assert await db.scalar(text('SELECT count(*) FROM unit_household WHERE unit_id=:unit'), w) == 1
    finally:
        await rent_db.execute(text('DELETE FROM organization_deletion WHERE organization_id=:org'), w)
        await rent_db.commit()
