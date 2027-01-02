"""Reserve API and frozen annual statements, on synthetic WEG records."""
import pytest
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from decimal import Decimal
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.weg_record_clock import at, clock as clock
from tests.weg_statement import statement_block
from tests.test_m4_weg import _seed_weg, _create_and_finalize_plan
from tests.financial_coverage_helpers import attest_fixture, reserve_evidence
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client
from tests.test_organization_export import export_store as export_store
from tests.test_organization_import import import_target as import_target, source_organization_deleted
from tests.person_retention_support import repayment_recipient
from tests.test_financial_scope_boundary import scope_seed as scope_seed
from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant
from tests.test_ownership_change import (
    ownership_world as ownership_world, ownership_client, create_owner, end_owner,
)


async def reserve_world(api, seed, paid=True, iban=None):
    """The seed WEG with its plan and a draft run; `paid=False` leaves its costs without a bank line (so they can be corrected below it).

    `iban` is the one of the „Girokonto“, which the seed saves without one; a world that is exported and imported needs it (#618).
    """
    world = _seed_weg(seed, paid=paid, iban=iban)
    plan = await _create_and_finalize_plan(api, world)
    response = await api.post('/api/weg-settlements', json={
        'property_id': world['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    world['run'] = response.json()['id']
    world['plan'] = plan
    return world


async def reserve_erasure_case(api, seed):
    w = await reserve_world(api, seed)
    person = await api.post('/api/persons', json={'first_name': 'Eva', 'last_name': 'Muster'})
    assert person.status_code == 201, person.text
    w['person'] = person.json()['id']
    entry = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '300.00', 'reason': 'Abstimmung mit Eva Muster'})
    assert entry.status_code == 201, entry.text
    w['entry'] = entry.json()['id']
    return w


async def retained_anna(api, property_id):
    person, payment = await repayment_recipient(api, property_id, book=False)
    response = await api.put('/api/persons/' + person['id'], json={'first_name': 'Anna', 'last_name': 'Beispiel'})
    assert response.status_code == 200, response.text
    person = response.json()
    booked = await api.post(f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, booked.text
    return person, booked.json()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['request-deletion', 'anonymize'])
async def test_real_repayment_retains_anna_while_incidental_eva_is_anonymized(
        export_store, isolated_reserve_admin, rent_world, migrator_session, command):
    from app.engine.canonical import canonical_json, sha256_hex
    api, seed = isolated_reserve_admin
    w = await reserve_erasure_case(api, seed)
    anna, payment = await retained_anna(api, rent_world['property'])
    preserved = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '300.00', 'reason': 'Abstimmung mit Anna Beispiel'})
    assert preserved.status_code == 201, preserved.text
    frozen = await finalize(api, w)
    query = text('SELECT to_jsonb(r) FROM settlement_run r WHERE id=CAST(:id AS uuid)')
    before_run = await migrator_session.scalar(query, {'id': w['run']})
    before = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
    status = (await api.get(f"/api/dsgvo/persons/{anna['id']}/status")).json()
    assert status['decision'] == 'RESTRICT' and not status['has_active_relationship']
    assert status['bindings'] == [{'kind': 'BOOKED_PAYMENT', 'entity_type': 'payment',
        'entity_id': payment['id'], 'retention_until': payment['retention_until']}]
    restricted = await api.post(f"/api/dsgvo/persons/{anna['id']}/request-deletion")
    assert restricted.status_code == 200, restricted.text
    assert restricted.json()['applied'] == 'RESTRICTED'
    assert (await api.post(f"/api/dsgvo/persons/{anna['id']}/anonymize")).status_code == 409
    assert (await api.get('/api/persons/' + anna['id'])).json() == anna
    assert (await api.get('/api/payments/' + payment['id'])).json() == payment
    assert await reserve_erasure_rows(migrator_session, seed['org_a_id']) == before
    response = await api.post(f"/api/dsgvo/persons/{w['person']}/{command}")
    assert response.status_code == 200, response.text
    assert response.json()['applied'] == 'ANONYMIZED'
    expected_ledger, expected_audit = before
    expected_ledger[w['entry']]['reason'] = 'Abstimmung mit Gelöscht'
    for event in expected_audit.values():
        if event['payload_diff'].get('entry_id') == w['entry']:
            event['payload_diff']['reason'] = 'Abstimmung mit Gelöscht'
    assert await reserve_erasure_rows(migrator_session, seed['org_a_id']) == (expected_ledger, expected_audit)
    assert (await api.get('/api/payments/' + payment['id'])).json() == payment
    assert await migrator_session.scalar(query, {'id': w['run']}) == before_run
    assert sha256_hex(canonical_json(before_run['snapshot_payload'])) == frozen['snapshot_sha256']
    repeated = await api.post(f"/api/dsgvo/persons/{w['person']}/{command}")
    assert repeated.json()['applied'] == 'NONE_ALREADY_ANONYMIZED'


async def reserve_erasure_rows(db, org):
    params = {'org': org}
    ledger = (await db.execute(text('SELECT to_jsonb(e) FROM reserve_ledger_entry e WHERE organization_id=:org'), params)).scalars().all()
    audit = (await db.execute(text("SELECT to_jsonb(e) FROM audit_event e WHERE organization_id=:org AND action LIKE 'reserve.%'"), params)).scalars().all()
    return {r['id']: r for r in ledger}, {r['id']: r for r in audit}


@pytest.fixture
async def isolated_reserve_admin(seed_data, rent_world):
    seed = {**seed_data, 'org_a_id': rent_world['org'], 'user_a_admin_id': rent_world['admin']}
    async with api_client(rent_world) as api:
        yield api, seed


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['request-deletion', 'anonymize'])
async def test_person_erasure_preserves_a_known_longer_person_name_in_both_copies(
        isolated_reserve_admin, migrator_session, command):
    api, seed = isolated_reserve_admin
    w = await reserve_erasure_case(api, seed)
    maria = await api.post('/api/persons', json={'first_name': 'Maria Eva', 'last_name': 'Muster'})
    assert maria.status_code == 201, maria.text
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    for reason in ['Abstimmung mit Maria Eva Muster',
                   'Abstimmung mit Eva Muster; Abstimmung mit MARIA\tEVA MUSTER; 300,00 €']:
        entry = await api.post(path, json={'component': 'OPENING', 'amount': '300.00', 'reason': reason})
        assert entry.status_code == 201, entry.text
    frozen = await finalize(api, w)
    before = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
    response = await api.post(f"/api/dsgvo/persons/{w['person']}/{command}")
    assert response.status_code == 200, response.text
    assert response.json()['applied'] == 'ANONYMIZED'
    expected_ledger, expected_audit = before
    for row in expected_ledger.values():
        row['reason'] = row['reason'].replace('mit Eva Muster', 'mit Gelöscht')
    for row in expected_audit.values():
        row['payload_diff']['reason'] = row['payload_diff']['reason'].replace('mit Eva Muster', 'mit Gelöscht')
    assert await reserve_erasure_rows(migrator_session, seed['org_a_id']) == (expected_ledger, expected_audit)
    person = (await api.get('/api/persons/' + maria.json()['id'])).json()
    assert (person['first_name'], person['last_name']) == ('Maria Eva', 'Muster')
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['snapshot_sha256'] == frozen['snapshot_sha256']


@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['request-deletion', 'anonymize'])
async def test_person_erasure_fits_an_accepted_maximum_length_reason_without_truncating_context(
        isolated_reserve_admin, migrator_session, command):
    api, seed = isolated_reserve_admin
    w = await reserve_world(api, seed)
    person = await api.post('/api/persons', json={'first_name': 'Li', 'last_name': 'Wu'})
    assert person.status_code == 201, person.text
    prefix = 'Abstimmung mit Li Wu; '
    reason = prefix + 'x' * (2000 - len(prefix))
    assert len(reason) == 2000
    entry = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '300.00', 'reason': reason})
    assert entry.status_code == 201, entry.text
    before = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
    response = await api.post(f"/api/dsgvo/persons/{person.json()['id']}/{command}")
    assert response.status_code == 200, response.text
    assert response.json()['applied'] == 'ANONYMIZED'
    after = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
    scrubbed = after[0][entry.json()['id']]['reason']
    assert len(scrubbed) <= 2000
    assert 'Li Wu' not in scrubbed
    assert scrubbed.startswith('Abstimmung mit ')
    assert scrubbed.endswith('; ' + 'x' * (2000 - len(prefix)))
    expected_ledger, expected_audit = before
    expected_ledger[entry.json()['id']]['reason'] = scrubbed
    for row in expected_audit.values():
        if row['payload_diff']['entry_id'] == entry.json()['id']:
            row['payload_diff']['reason'] = scrubbed
    assert after == (expected_ledger, expected_audit)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['insert', 'update', 'delete'])
@pytest.mark.parametrize('with_actor', [True, False])
async def test_person_identity_writes_wait_for_the_existing_erasure_financial_lock(
        isolated_reserve_admin, migrator_session, app_rw_session, operation, with_actor):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    api, seed = isolated_reserve_admin
    person = await api.post('/api/persons', json={'first_name': 'Maria Eva', 'last_name': 'Muster'})
    assert person.status_code == 201, person.text
    await migrator_session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('financial-inputs:'||CAST(:org AS text),0))"),
        {'org': str(seed['org_a_id'])})
    statements = {
        'insert': "INSERT INTO person(organization_id,first_name,last_name,street,zip_code,city) VALUES (:org,'Maria Eva','Muster','','','')",
        'update': 'UPDATE person SET first_name=first_name WHERE id=CAST(:person AS uuid)',
        'delete': 'DELETE FROM person WHERE id=CAST(:person AS uuid)',
    }
    async with async_sessionmaker(app_rw_session.bind).begin() as db:
        await db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(seed['org_a_id']), 'actor': str(seed['user_a_admin_id']) if with_actor else ''})
        await db.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(DBAPIError) as refused:
            async with db.begin_nested():
                await db.execute(text(statements[operation]), {'org': seed['org_a_id'], 'person': person.json()['id']})
        assert refused.value.orig.sqlstate == '55P03'


@pytest.mark.asyncio
async def test_person_erasure_prepares_known_names_once_for_many_contacts_and_reasons(
        isolated_reserve_admin, migrator_session):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    api, seed = isolated_reserve_admin
    w = await reserve_erasure_case(api, seed)
    async with async_sessionmaker(migrator_session.bind).begin() as db:
        await db.execute(text("""INSERT INTO person(organization_id,first_name,last_name,street,zip_code,city)
            SELECT :org,'Contact '||n,'Other '||n,'','','' FROM generate_series(1,1000) n"""), {'org': seed['org_a_id']})
    for _ in range(20):
        entry = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'OPENING', 'amount': '300.00', 'reason': 'Abstimmung mit Eva Muster'})
        assert entry.status_code == 201, entry.text
    async with migrator_session.begin_nested() as instrumentation:
        await migrator_session.execute(text('CREATE TEMP TABLE reserve_erasure_lookups(calls integer) ON COMMIT DROP'))
        await migrator_session.execute(text('ALTER FUNCTION prepare_person_reserve_erasure(uuid) RENAME TO reserve_erasure_test_original'))
        await migrator_session.execute(text("""CREATE FUNCTION public.prepare_person_reserve_erasure(org uuid) RETURNS jsonb
            LANGUAGE plpgsql AS $$ BEGIN INSERT INTO pg_temp.reserve_erasure_lookups VALUES(1);
            RETURN public.reserve_erasure_test_original(org); END $$"""))
        await migrator_session.execute(text('REVOKE ALL ON FUNCTION prepare_person_reserve_erasure(uuid) FROM PUBLIC,app_rw,app_worker,app_review'))
        await migrator_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(seed['org_a_id']), 'actor': str(seed['user_a_admin_id'])})
        assert await migrator_session.scalar(text("SELECT apply_person_privacy(:org,CAST(:person AS uuid),'ANONYMIZE')"),
            {'org': seed['org_a_id'], 'person': w['person']}) == 'ANONYMIZED'
        assert await migrator_session.scalar(text('SELECT count(*) FROM pg_temp.reserve_erasure_lookups')) == 1
        ledger, audit = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
        assert len(ledger) == len(audit) == 21
        assert {row['reason'] for row in ledger.values()} == {'Abstimmung mit Gelöscht'}
        assert {row['payload_diff']['reason'] for row in audit.values()} == {'Abstimmung mit Gelöscht'}
        assert not await migrator_session.scalar(text("SELECT NULLIF(current_setting('app.person_reserve_erasure_names',true),'') IS NOT NULL"))
        await instrumentation.rollback()


@pytest.mark.asyncio
async def test_person_erasure_includes_reductions_and_restorations_but_not_similar_names_or_foreign_rows(
        client_a_admin, client_b_admin, seed_data, migrator_session):
    api = client_a_admin
    person = (await api.post('/api/persons', json={'first_name': 'Eva', 'last_name': 'Muster'})).json()['id']
    for first, last in [('Eva', 'Musterdorf'), ('Eva', 'Muster-Sommer'), ('Hanna', 'Muster'), ('Maria Eva', 'Muster')]:
        assert (await api.post('/api/persons', json={'first_name': first, 'last_name': last})).status_code == 201
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    reason = 'Abstimmung mit Eva Muster; Eva Musterdorf; Eva Muster-Sommer; Hanna Muster; Maria Eva Muster; 300,00 €'
    entry = await api.post(path, json={'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '300.00', 'reason': reason})
    assert entry.status_code == 201, entry.text
    correction = path + '/' + entry.json()['id']
    for amount in ('100.00', '300.00'):
        changed = await api.post(correction + '/reduce', json={'reduced_to': amount, 'reason': reason})
        assert changed.status_code == 201, changed.text
    foreign_property = (await client_b_admin.post('/api/properties', json={'name': 'Erasure isolation', 'management_type': 'WEG'})).json()['id']
    foreign_run = (await client_b_admin.post('/api/weg-settlements/asset-reports', json={
        'property_id': foreign_property, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})).json()['id']
    foreign_entry = await client_b_admin.post(f'/api/weg-settlements/{foreign_run}/reserve-ledger/overrides', json={
        'component': 'OPENING', 'amount': '300.00', 'reason': reason})
    assert foreign_entry.status_code == 201, foreign_entry.text
    before = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    foreign_before = await reserve_erasure_rows(migrator_session, seed_data['org_b_id'])
    response = await api.post(f'/api/dsgvo/persons/{person}/request-deletion')
    assert response.status_code == 200, response.text
    after = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    expected_ledger, expected_audit = before
    for row in expected_ledger.values():
        if row['reason'] == reason:
            row['reason'] = reason.replace('mit Eva Muster;', 'mit Gelöscht;')
    for row in expected_audit.values():
        if row['payload_diff'].get('reason') == reason:
            row['payload_diff']['reason'] = reason.replace('mit Eva Muster;', 'mit Gelöscht;')
    assert after == (expected_ledger, expected_audit)
    assert {'reserve.override_added', 'reserve.contribution_reduced', 'reserve.contribution_restored'} <= {r['action'] for r in after[1].values()}
    assert await reserve_erasure_rows(migrator_session, seed_data['org_b_id']) == foreign_before


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_person_erasure_context_does_not_authorize_direct_financial_mutation(
        client_a_admin, seed_data, app_rw_session, migrator_session):
    w = await reserve_erasure_case(client_a_admin, seed_data)
    params = {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id']),
              'person': w['person'], 'entry': w['entry'], 'run': w['run']}
    await app_rw_session.execute(text("""SELECT set_config('app.current_org_id',:org,true),
        set_config('app.current_user_id',:actor,true),set_config('app.person_reserve_erasure',:person,true)"""), params)
    statements = [
        "UPDATE reserve_ledger_entry SET reason='Abstimmung mit Gelöscht' WHERE id=CAST(:entry AS uuid)",
        "UPDATE reserve_ledger_entry SET amount=301 WHERE id=CAST(:entry AS uuid)",
        "DELETE FROM reserve_ledger_entry WHERE id=CAST(:entry AS uuid)",
        "UPDATE person SET anonymized_at=now() WHERE id=CAST(:person AS uuid)",
        "UPDATE audit_event SET payload_diff=jsonb_set(payload_diff,'{reason}','\"Gelöscht\"') WHERE entity_id=CAST(:run AS uuid)",
        "SELECT person_reserve_erasure_text(CAST(:org AS uuid),'Eva Muster')",
    ]
    for statement in statements:
        with pytest.raises(DBAPIError) as refused:
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text(statement), params)
        assert refused.value.orig.sqlstate in {'23514', '42501'}
    assert not await app_rw_session.scalar(text("SELECT has_function_privilege(current_user,'erase_person_reserve_reasons()','EXECUTE')"))
    before = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    # Even an operator's forged context outside the nested person trigger is refused.
    await migrator_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.person_reserve_erasure',:person,true)"), params)
    for statement in (statements[0], statements[1], statements[4]):
        with pytest.raises(DBAPIError) as refused:
            async with migrator_session.begin_nested():
                await migrator_session.execute(text(statement), params)
        assert refused.value.orig.sqlstate == '23514'
    assert await reserve_erasure_rows(migrator_session, seed_data['org_a_id']) == before


@pytest.mark.asyncio
async def test_retained_repayment_identity_cannot_be_scrubbed_from_a_forged_context(
        isolated_reserve_admin, rent_world, migrator_session, app_rw_session):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    api, seed = isolated_reserve_admin
    w = await reserve_world(api, seed)
    anna, payment = await retained_anna(api, rent_world['property'])
    entry = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '300.00', 'reason': 'Abstimmung mit Anna Beispiel'})
    assert entry.status_code == 201, entry.text
    before = await reserve_erasure_rows(migrator_session, seed['org_a_id'])
    async with async_sessionmaker(app_rw_session.bind).begin() as db:
        await db.execute(text("""SELECT set_config('app.current_org_id',:org,true),
            set_config('app.current_user_id',:actor,true),set_config('app.person_reserve_erasure',:person,true)"""),
            {'org': str(seed['org_a_id']), 'actor': str(seed['user_a_admin_id']), 'person': anna['id']})
        await db.execute(text('CREATE TEMP TABLE erasure_attack(id uuid) ON COMMIT DROP'))
        await db.execute(text("""CREATE FUNCTION pg_temp.erasure_attack() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN UPDATE public.reserve_ledger_entry SET reason='Abstimmung mit Gelöscht' WHERE id=NEW.id;
            RETURN NEW; END $$"""))
        await db.execute(text("""CREATE TRIGGER erasure_attack AFTER INSERT ON erasure_attack
            FOR EACH ROW EXECUTE FUNCTION pg_temp.erasure_attack()"""))
        with pytest.raises(DBAPIError) as refused:
            async with db.begin_nested():
                await db.execute(text('INSERT INTO erasure_attack VALUES (CAST(:entry AS uuid))'), {'entry': entry.json()['id']})
        assert refused.value.orig.sqlstate == '42501'
        assert await db.scalar(text("SELECT apply_person_privacy(:org,CAST(:person AS uuid),'ANONYMIZE')"),
            {'org': seed['org_a_id'], 'person': anna['id']}) == 'RETAINED'
    assert await reserve_erasure_rows(migrator_session, seed['org_a_id']) == before
    assert (await api.get('/api/payments/' + payment['id'])).json() == payment


@pytest.mark.asyncio
async def test_person_name_lock_does_not_lock_an_unwritable_strict_tenant(seed_data, app_rw_session):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from tests.test_property_source_enforcement import synthetic_enforcement
    async with synthetic_enforcement(seed_data):
        async with async_sessionmaker(app_rw_session.bind).begin() as denied:
            await denied.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id','',true)"),
                {'org': str(seed_data['org_a_id'])})
            assert (await denied.execute(text("UPDATE person SET first_name='Forbidden' WHERE false"))).rowcount == 0
            async with async_sessionmaker(app_rw_session.bind).begin() as other:
                assert await other.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended('financial-inputs:'||CAST(:org AS text),0))"),
                    {'org': str(seed_data['org_a_id'])})


@pytest.mark.asyncio
@pytest.mark.parametrize('first,last,company,value,expected', [
    ('Eva', 'Muster', None, 'Abstimmung mit EVA\tMUSTER (300,00 €)', 'Abstimmung mit Gelöscht (300,00 €)'),
    ('Eva', 'Muster', None, 'Eva, Muster, Hanna Muster, Eva Musterdorf, Eva Muster-Sommer',
     'Eva, Muster, Hanna Muster, Eva Musterdorf, Eva Muster-Sommer'),
    ('A(nna)', 'Bei.spiel+', None, 'A(nna) Bei.spiel+; Eva Muster', 'Gelöscht; Eva Muster'),
    ('Eva', 'Muster', 'Beispiel (GmbH)', 'An Beispiel (GmbH); Beispiel GmbH', 'An Gelöscht; Beispiel GmbH'),
])
async def test_person_erasure_matches_complete_literal_names_without_touching_amounts(
        client_a_admin, seed_data, migrator_session, first, last, company, value, expected):
    person = await client_a_admin.post('/api/persons', json={'first_name': first, 'last_name': last, 'company_name': company})
    assert person.status_code == 201, person.text
    await migrator_session.execute(text("SELECT set_config('app.person_reserve_erasure',:person,true)"), {'person': person.json()['id']})
    assert await migrator_session.scalar(text('SELECT person_reserve_erasure_text(:org,:value)'),
        {'org': seed_data['org_a_id'], 'value': value}) == expected


@pytest.mark.asyncio
async def test_person_erasure_preserves_unrelated_audit_fields_events_and_operator_erasure_path(
        client_a_admin, seed_data, migrator_session):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    import json
    api = client_a_admin
    w = await reserve_erasure_case(api, seed_data)
    original = 'Abstimmung mit Eva Muster'
    # Seed extra payload fields and misleading copies through ordinary INSERTs.
    async with async_sessionmaker(migrator_session.bind).begin() as db:
        for kind, action, entry_id, reason in [
            ('settlement_run', 'reserve.override_added', w['entry'], original),
            ('person', 'reserve.override_added', w['entry'], original),
            ('settlement_run', 'reserve.unrelated', w['entry'], original),
            ('settlement_run', 'reserve.override_added', w['person'], original),
            ('settlement_run', 'reserve.override_added', w['entry'], original + ' (different copy)'),
        ]:
            await db.execute(text("""INSERT INTO audit_event(organization_id,entity_type,entity_id,action,payload_diff,prev_event_hash)
                VALUES (:org,:kind,CAST(:run AS uuid),:action,CAST(:payload AS jsonb),'retained-original-hash')"""),
                {'org': seed_data['org_a_id'], 'kind': kind, 'run': w['run'], 'action': action,
                 'payload': json.dumps({'entry_id': entry_id, 'reason': reason, 'other': 'Eva Muster',
                                        'nested': {'reason': original}, 'amount': '300.00'})})
    before = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    # Organization/operator master-data anonymization must not invoke this new individual path.
    async with migrator_session.begin_nested() as point:
        await migrator_session.execute(text("UPDATE person SET anonymized_at=now() WHERE id=CAST(:person AS uuid)"), {'person': w['person']})
        assert await reserve_erasure_rows(migrator_session, seed_data['org_a_id']) == before
        await point.rollback()
    response = await api.post(f"/api/dsgvo/persons/{w['person']}/anonymize")
    assert response.status_code == 200, response.text
    expected_ledger, expected_audit = before
    affected = {identifier for identifier, row in expected_ledger.items() if row['reason'] == original}
    for identifier in affected:
        expected_ledger[identifier]['reason'] = 'Abstimmung mit Gelöscht'
    for row in expected_audit.values():
        if (row['entity_type'] == 'settlement_run' and row['action'] == 'reserve.override_added'
                and row['payload_diff'].get('entry_id') in affected and row['payload_diff'].get('reason') == original):
            row['payload_diff']['reason'] = 'Abstimmung mit Gelöscht'
    assert await reserve_erasure_rows(migrator_session, seed_data['org_a_id']) == (expected_ledger, expected_audit)


@pytest.mark.asyncio
async def test_reserve_append_only_guard_is_always_enabled(migrator_session):
    assert await migrator_session.scalar(text("""SELECT tgenabled::text FROM pg_trigger
        WHERE tgrelid='public.reserve_ledger_entry'::regclass
        AND tgname='guard_reserve_ledger'""")) == 'A'
    retained = (await migrator_session.execute(text("""SELECT pk,disposition,retain_when
        FROM organization_retention_catalog() WHERE entity='reserve_ledger_entry'"""))).one()
    assert tuple(retained) == (['id'], 'retain', 'true')


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['DELETE FROM', 'UPDATE'])
async def test_replica_superuser_cannot_mutate_reserve_history(client_a_admin, seed_data, operation):
    import psycopg2
    from contextlib import closing
    from app.core.config import settings
    from app.core.declaration_test_database import require_disposable_database_settings

    w = await unit_correction_world(client_a_admin, seed_data)
    _, _, url = require_disposable_database_settings(settings)
    with closing(psycopg2.connect(url)) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT current_user,session_user,rolsuper FROM pg_roles WHERE rolname=current_user')
        assert cursor.fetchone() == ('app_migrator', 'app_migrator', True)
        cursor.execute("SET LOCAL session_replication_role='replica'")
        cursor.execute('SHOW session_replication_role')
        assert cursor.fetchone() == ('replica',)
        assignment = ' SET reason=reason' if operation == 'UPDATE' else ''
        with pytest.raises(psycopg2.errors.CheckViolation) as refused:
            cursor.execute(f'{operation} reserve_ledger_entry{assignment} WHERE settlement_run_id=%s', (w['run'],))
        assert refused.value.pgcode == '23514'
        assert refused.value.diag.constraint_name == 'reserve_ledger_append_only'
        connection.rollback()
        cursor.execute('SHOW session_replication_role')
        assert cursor.fetchone() == ('origin',)
        cursor.execute('SELECT count(*) FROM reserve_ledger_entry WHERE settlement_run_id=%s', (w['run'],))
        assert cursor.fetchone() == (1,)


@pytest.mark.asyncio
async def test_reserve_ledger_foreign_keys_match_database_columns_and_delete_actions(migrator_session):
    from app.models.reserve_ledger_entry import ReserveLedgerEntry

    rows = (await migrator_session.execute(text("""
        SELECT c.confdeltype::text AS confdeltype,
            array_agg(source.attname ORDER BY key.ordinality) AS local_columns,
            array_agg(target.relname || '.' || referenced.attname ORDER BY key.ordinality) AS target_columns
        FROM pg_constraint c
        JOIN pg_class target ON target.oid = c.confrelid
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS key(local_num, target_num, ordinality)
        JOIN pg_attribute source ON source.attrelid = c.conrelid AND source.attnum = key.local_num
        JOIN pg_attribute referenced ON referenced.attrelid = c.confrelid AND referenced.attnum = key.target_num
        WHERE c.conrelid = 'reserve_ledger_entry'::regclass AND c.contype = 'f'
        GROUP BY c.oid, target.relname
    """))).mappings().all()
    actions = {'a': 'NO ACTION', 'r': 'RESTRICT', 'c': 'CASCADE', 'n': 'SET NULL', 'd': 'SET DEFAULT'}
    database = {(tuple(row['local_columns']), tuple(row['target_columns'])):
                actions[row['confdeltype']] for row in rows}
    constraints = ReserveLedgerEntry.__table__.foreign_key_constraints
    model = {(tuple(element.parent.name for element in constraint.elements),
              tuple(element.target_fullname for element in constraint.elements)):
             constraint.ondelete or 'NO ACTION' for constraint in constraints}
    assert len(database) == len(rows)
    assert len(model) == len(constraints)
    assert database.keys() == model.keys()
    mismatches = [f'{local} -> {target}: database={database[(local, target)]}, model={model[(local, target)]}'
                  for local, target in sorted(database) if database[(local, target)] != model[(local, target)]]
    assert not mismatches, '\n'.join(mismatches)


@pytest.mark.asyncio
async def test_reducing_300_to_100_retains_minus_200_and_refuses_direct_delete_as_app_rw(
        client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    added = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '300.00', 'reason': 'Reconcile booked unit contribution'})
    assert added.status_code == 201, added.text
    original = added.json()['id']
    reduced = await api.post(path + f'/overrides/{original}/reduce', json={
        'reduced_to': '100.00', 'reason': 'Correct contribution to 100 euros'})
    assert reduced.status_code == 201, reduced.text
    ledger = (await api.get(path)).json()
    row = next(row for row in ledger['entries'] if row.get('id') == original)
    assert row['amount'] == '300.00'
    assert row['current_amount'] == '100.00'
    counters = [row for row in ledger['entries'] if row.get('reverses_entry_id') == original]
    assert len(counters) == 1
    assert counters[0]['amount'] == '-200.00'

    assert await app_rw_session.scalar(text('SELECT current_user')) == 'app_rw'
    with pytest.raises(DBAPIError) as mode_refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("SET LOCAL session_replication_role='replica'"))
    assert mode_refused.value.orig.sqlstate == '42501'
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('DELETE FROM reserve_ledger_entry WHERE id=:entry'), {'entry': original})
    assert refused.value.orig.sqlstate == '23514'
    assert refused.value.orig.__cause__.constraint_name == 'reserve_ledger_append_only'
    retained = (await app_rw_session.execute(text('SELECT id,amount FROM reserve_ledger_entry WHERE id IN (:original,:counter)'),
        {'original': original, 'counter': counters[0]['id']})).all()
    assert {str(row.id): row.amount for row in retained} == {
        original: Decimal('300.00'), counters[0]['id']: Decimal('-200.00')}


@pytest.mark.asyncio
async def test_ledger_separates_planned_from_cash_and_requires_override_reason(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    response = await api.get(path)
    assert response.status_code == 200, response.text
    assert response.json()['planned_contributions_total'] == '6000.00'
    assert response.json()['contributions_total'] == '0.00'
    assert {row['owner_name'] for row in response.json()['entries']} == {'Anton Eigentuemer', 'Berta Eigentuemer'}
    override = path + '/overrides'
    for reason in ('', ' '):
        refused = await api.post(override, json={'component': 'OPENING', 'amount': '20000.00', 'reason': reason})
        assert refused.status_code == 422
        assert refused.json()['detail']['code'] == 'RESERVE_CORRECTION_REASON_REQUIRED'
    response = await api.post(override, json={'component': 'OPENING', 'amount': '20000.00', 'reason': 'Imported bank-confirmed balance'})
    assert response.status_code == 201, response.text
    assert (await api.get(path)).json()['closing_balance'] == '20000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_ledger_keeps_readable_payment_references_on_draft_and_frozen_reads(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    response = await api.post('/api/payments', json={
        'bank_account_id': w['bank_giro'], 'direction': 'IN', 'amount': '1000.00',
        'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENANTEIL',
        'owner_profile_id': w['owner_a'], 'note': 'Zuführung für Änne Groß'})
    assert response.status_code == 201, response.text
    cash = response.json()['id']
    assert (await api.post(f'/api/payments/{cash}/book')).status_code == 200
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    for frozen in (False, True):
        if frozen:
            await finalize(api, w)
        ledger = (await api.get(path)).json()
        row = next(row for row in ledger['entries'] if row.get('payment_id') == cash)
        assert row['payment_note'] == 'Zuführung für Änne Groß'
        assert row['owner_name'] == 'Anton Eigentuemer'
        assert ledger['frozen'] is frozen


@pytest.mark.asyncio
async def test_ledger_foreign_ids_and_readonly_writes_are_refused(client_a_admin, client_b_admin, client_a_readonly, seed_data):
    w = await reserve_world(client_a_admin, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    assert (await client_b_admin.get(path)).status_code == 404
    body = {'component': 'ADJUSTMENT', 'amount': '1.00', 'reason': 'Reviewed interest'}
    assert (await client_b_admin.post(path + '/overrides', json=body)).status_code == 404
    assert (await client_a_readonly.post(path + '/overrides', json=body)).status_code == 403


@pytest.mark.asyncio
async def test_hidden_reserve_history_has_the_same_answer_as_a_missing_run(client_a_admin, seed_data, monkeypatch):
    import uuid
    from unittest.mock import AsyncMock
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    w = await reserve_world(client_a_admin, seed_data)
    missing = await client_a_admin.get(f'/api/weg-settlements/{uuid.uuid4()}/reserve-ledger')
    class HiddenHistory(Exception):
        sqlstate = '42501'
    monkeypatch.setattr(ReserveLedgerRepository, 'finalized', AsyncMock(side_effect=DBAPIError(None, None, HiddenHistory())))
    hidden = await client_a_admin.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_reserve_history_helper_refuses_missing_properties(client_a_admin, seed_data, app_rw_session):
    import uuid
    w = await reserve_world(client_a_admin, seed_data)
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
        {'org': str(seed_data['org_a_id'])})
    await app_rw_session.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
        {'actor': str(seed_data['user_a_admin_id'])})
    statement = text("SELECT reserve_history_access(:org,:property,'2026-12-31')")
    assert await app_rw_session.scalar(statement, {'org': seed_data['org_a_id'], 'property': w['property']}) is None
    with pytest.raises(DBAPIError) as hidden:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(statement, {'org': seed_data['org_a_id'], 'property': uuid.uuid4()})
    assert hidden.value.orig.sqlstate == '42501'


def owner_payment(identifier, kind, amount, *, owner, value_date, direction='IN', reverses_id=None, reversed_by_id=None):
    """A booked owner payment as the repository returns it to the reserve ledger (no database)."""
    return SimpleNamespace(id=identifier, payment_type=kind, amount=Decimal(amount), direction=direction, value_date=value_date,
        period_year=value_date.year, period_month=value_date.month, owner_profile_id=owner, bank_account_id='bank',
        status='booked', booked_at=datetime.combine(value_date, datetime.min.time(), timezone.utc), created_at=None,
        reverses_id=reverses_id, reversed_by_id=reversed_by_id)


def reads_without_database(monkeypatch, payments):
    """The database boundary of `ReserveLedgerService.read` of a draft, faked: the payment record of the run is built over
    `payments` by the engine's own function, as the repository does, with no finalized statement of the reserve and no owner
    that ever held a unit; the engine functions it calls (`build_payment_record`, `record_ledger`) run for real."""
    from dataclasses import replace
    from unittest.mock import AsyncMock
    from app.engine.payment_record import build_payment_record
    from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository, reserve_cash_of

    async def payment_record(self, property_id, start, end, *, previous, unit_owners, plan_soll, scope_id, mandate_id, run_id,
                             lam=None, planned=None, refused_type=None, engine=None, blocks=None,
                             listed=frozenset()):
        reserve_cash = reserve_cash_of(payments, [], lam or {})
        record = build_payment_record(payments, start, end, previous=previous, plan_soll=plan_soll, planned=planned or {},
            unit_owners={uuid.UUID(owner): holds for owner, holds in unit_owners.items()},
            lam={movement: amount for movement, amount in reserve_cash.items() if amount is not None}, listed=listed)
        return replace(record, lam=reserve_cash)
    monkeypatch.setattr(WegPaymentYearRepository, 'previous_statement', AsyncMock(return_value=None))
    monkeypatch.setattr(WegPaymentYearRepository, 'payment_record', payment_record)
    monkeypatch.setattr(CoverageDeclarationRepository, 'unit_owners', AsyncMock(return_value={}))


@pytest.mark.no_db
@pytest.mark.asyncio
@pytest.mark.parametrize('storno', [False, True])
async def test_late_hausgeld_uses_frozen_plan_and_storno_amount_after_source_changes(storno):
    """The reserve cash of a Hausgeld payment booked after its year was finalized is its share of the plan that year froze, not of
    the plan that replaced it since (`ReserveLedgerService._draft_lam`), and the Storno of a payment gives back what the
    earliest ledger row of the payment listed (`reserve_cash_of`); the ledger then lists both once (#1120)."""
    from unittest.mock import AsyncMock
    from app.engine.payment_placement import Statement
    from app.repositories.weg_payment_year_repo import ledger_facts, reserve_cash_of
    from app.services.reserve_ledger_service import ReserveLedgerService
    start, end = date(2025, 1, 1), date(2025, 12, 31)
    payer = uuid.UUID(int=1)
    original = SimpleNamespace(id='original-plan', period_start=start, period_end=end)
    replacement = SimpleNamespace(id='replacement-plan', period_start=start, period_end=end)
    frozen = SimpleNamespace(id='closed', status='finalized', run_type='WEG_JAHRESABRECHNUNG', period_start=start, period_end=end,
        snapshot_payload={'reserve_ledger': {'closing_balance': '50.00', 'economic_plan_id': original.id, 'entries': []}})
    run = SimpleNamespace(id='next', status='draft', run_type='WEG_JAHRESABRECHNUNG', period_start=date(2026, 1, 1),
                          period_end=date(2026, 12, 31), economic_plan_id=None)
    units = {'a', 'b'} if storno else {'a'}
    original_cash = owner_payment(uuid.UUID(int=10), 'HAUSGELD_VORSCHUSS', '100', owner=payer, value_date=date(2025, 5, 5),
                           reversed_by_id=uuid.UUID(int=11) if storno else None)
    late = owner_payment(uuid.UUID(int=11), 'HAUSGELD_VORSCHUSS', '100', owner=payer, value_date=date(2025, 8, 5),
                  direction='OUT' if storno else 'IN', reverses_id=original_cash.id if storno else None)
    payments = [original_cash, late] if storno else [late]

    async def shares(plan, items):
        assert plan is original and all(found == units for _, _, found in items)    # the plan the year froze, never the replacement
        return {payment.id: Decimal('0.5') * signed for payment, signed, _ in items}  # the plan's reserve part of the Hausgeld is a half
    service = ReserveLedgerService(None, 'org', 'actor')
    service.repo = SimpleNamespace(owner_units=AsyncMock(return_value={p.id: units for p in payments}),
        cash_plans=AsyncMock(return_value=[replacement, original]), hausgeld_shares=AsyncMock(side_effect=shares))
    lam = await service._draft_lam(run, None, payments, {}, [frozen])
    # By hand: the frozen plan puts a half of a Hausgeld payment into the reserve, so a late payment of 100,00 € carries 50,00 € and the
    # Storno of 100,00 € of a payment of 100,00 € carries -50,00 €.
    assert lam == ({original_cash.id: Decimal('50'), late.id: Decimal('-50')} if storno else {late.id: Decimal('50')})
    assert all(call.args[0] is original for call in service.repo.hausgeld_shares.await_args_list)
    if storno:
        # What the year listed of the payment decides, whatever a plan would give now: the earliest finalized row wins.
        listed = Statement(start, end, datetime(2026, 1, 20, tzinfo=timezone.utc), 'm4.19.0', ledger=ledger_facts([
            {'kind': 'CONTRIBUTION', 'date': '2025-05-05', 'amount': '50.00', 'payment_id': str(original_cash.id),
             'owner_profile_id': str(payer)}], start, end))
        assert reserve_cash_of(payments, [listed], {late.id: Decimal('-75')}) == {original_cash.id: Decimal('50.00'),
                                                                                      late.id: Decimal('-50.00')}


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_same_period_frozen_ledger_cannot_replace_another_accessible_scope(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services.reserve_ledger_service import ReserveLedgerService
    reads_without_database(monkeypatch, [])
    scope_a, scope_b = SimpleNamespace(id='a', whole_property=False), SimpleNamespace(id='b', whole_property=False)
    frozen = SimpleNamespace(status='finalized', run_type='WEG_JAHRESABRECHNUNG', period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
        snapshot_payload={'reserve_ledger': {'closing_balance': '9999.00'}}, management_mandate_id=None)
    run = SimpleNamespace(id='draft-b', status='draft', run_type='VERMOEGENSBERICHT', period_start=frozen.period_start, period_end=frozen.period_end,
        economic_plan_id=None, management_mandate_id=None, property_id=uuid.UUID(int=5))
    service = ReserveLedgerService(None, 'org', 'actor')
    service.repo = SimpleNamespace(finalized=AsyncMock(return_value=[(frozen, scope_a)]),
        current_scope=AsyncMock(return_value=scope_b), plans=AsyncMock(return_value=[]),
        owner_units=AsyncMock(return_value={}), chain_members=AsyncMock(return_value={}),
        entries=AsyncMock(return_value=[]), payments=AsyncMock(return_value=[]))
    ledger = await service.read(run)
    assert ledger['closing_balance'] == '0.00' and not ledger['frozen']


async def payment(api, w, amount, *, kind='RUECKLAGENANTEIL', direction='IN', when='2025-02-01', evidence=None):
    body = {'bank_account_id': w['bank_giro'], 'direction': direction, 'amount': amount,
            'value_date': when, 'payment_type': kind, 'period_year': int(when[:4]), 'period_month': int(when[5:7])}
    if direction == 'IN' or kind == 'HAUSGELD_VORSCHUSS':
        body['owner_profile_id'] = w['owner_a']
    if kind == 'RUECKLAGENENTNAHME':
        body.update(evidence or await reserve_evidence(api, w))
    response = await api.post('/api/payments', json=body)
    assert response.status_code == 201, response.text
    identifier = response.json()['id']
    response = await api.post(f'/api/payments/{identifier}/book')
    assert response.status_code == 200, response.text
    return identifier


def paid(w, *payers):
    """The coverage of the statement: both owners and any payer outside the period's owners (#904)."""
    return {'paid_advances': [{'owner_profile_id': owner, 'paid_total': '0.00'}
                              for owner in (w['owner_a'], w['owner_b'], *payers)]}


async def finalize(api, w, *payers):
    await attest_fixture(api, 'settlement', w['run'], paid(w, *payers))
    response = await api.post(f"/api/weg-settlements/{w['run']}/finalize", json=paid(w, *payers))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('hausgeld,reserve,refund,reverse,expected', [
    ('4200.00', '3600.00', '0.00', False, '3600.00'),
    ('7800.00', '1000.00', '0.00', False, '4600.00'),
    ('0.00', '3600.00', '0.00', False, '3600.00'),
    ('4200.00', '1000.00', '0.00', False, '2938.46'),
    ('4200.00', '3600.00', '0.00', True, '1938.46'),
    ('9000.00', '3600.00', '0.00', True, '4153.85'),
    ('4200.00', '100.00', '200.00', False, '1838.46'),
    ('-100.00', '8000.00', '0.00', False, '3700.00'),
], ids=['split-payer', 'excess', 'reserve-only', 'partial-split', 'reserve-storno', 'hausgeld-only-overpayment', 'negative-net-reserve', 'negative-net-hausgeld'])
async def test_split_reserve_cash_counts_each_euro_once(
        client_a_admin, seed_data, hausgeld, reserve, refund, reverse, expected):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if Decimal(hausgeld):
        await payment(api, w, str(abs(Decimal(hausgeld))), kind='HAUSGELD_VORSCHUSS',
                      direction='OUT' if Decimal(hausgeld) < 0 else 'IN')
    receipt = await payment(api, w, reserve)
    if reverse:
        response = await api.post(f'/api/payments/{receipt}/reverse', json={'note': 'Synthetic duplicate'})
        assert response.status_code == 201, response.text
    if Decimal(refund):
        response = await api.post('/api/payments', json={
            'bank_account_id': w['bank_giro'], 'owner_profile_id': w['owner_a'],
            'direction': 'OUT', 'amount': refund, 'value_date': '2025-02-01',
            'payment_type': 'RUECKLAGENANTEIL', 'period_year': 2025, 'period_month': 2})
        assert response.status_code == 201, response.text
        assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert ledger['contributions_total'] == expected
    assert ledger['closing_balance'] == expected
    correction = [row for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION'
                  and not row.get('payment_id')]
    assert len(correction) == (1 if expected in ('3600.00', '3700.00') and Decimal(hausgeld) else 0)
    if correction:
        assert correction[0]['owner_profile_id'] == w['owner_a']
        assert correction[0]['date'] == '2025-12-31'
        assert correction[0]['reason']


@pytest.mark.asyncio
@pytest.mark.parametrize('topology,hausgeld,reserve,expected', [
    ('two-units', '7000.00', '6500.00', '6500.00'),
    ('coowners', '2100.00', '1800.00', '1800.00'),
])
async def test_split_reserve_uses_the_owners_plan_totals_across_units_and_coowners(
        client_a_admin, seed_data, topology, hausgeld, reserve, expected):
    api = client_a_admin
    w = _seed_weg(seed_data)
    unit = w['u2'] if topology == 'two-units' else w['u1']
    old = (await api.get('/api/ownership', params={'unit_id': unit})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2024-12-31'})
    assert response.status_code == 200, response.text
    owners = [(w['owner_a'], '1')] if topology == 'two-units' else [
        (w['owner_a'], '0.5'), (w['owner_b'], '0.5')]
    for owner, share in owners:
        response = await api.post('/api/ownership', json={'unit_id': unit,
            'owner_profile_id': owner, 'valid_from': '2025-01-01', 'mea_share': share})
        assert response.status_code == 201, response.text
    plan = await _create_and_finalize_plan(api, w)
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    await payment(api, w, hausgeld, kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, reserve)
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    assert ledger['contributions_total'] == expected


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('hausgeld,reserve,expected,late,closing', [
    ('4200.00', '3600.00', '3600.00', '1600.00', '5200.00'),
    ('7800.00', '1000.00', '4600.00', '1600.00', '6200.00'),
], ids=['split-payer', 'excess'])
async def test_split_reserve_frozen_entries_hash_and_pdf_ignore_late_cash(
        client_a_admin, seed_data, migrator_session, hausgeld, reserve, expected, late, closing):
    # By hand (Soll 7.800,00 €, planned reserve 3.600,00 €, a reserve part of the Hausgeld of 3.600 / 7.800). Split-payer: Hausgeld
    # 4.200 carries 1.938,46 of reserve, the share 3.600 is covered by min(3.600, 7.800 - 4.200) = 3.600 and leaves 3.600 + 1.938,46 -
    # 3.600 = 1.938,46: 1.938,46 + 3.600 - 1.938,46 = 3.600,00 in 2025. Excess: Hausgeld 7.800 carries 3.600, nothing is covered:
    # 3.600 + 1.000 = 4.600,00. Both then book 1.000,00 of reserve and 1.300,00 of Hausgeld dated 31.12.2025 after the finalization (the
    # Hausgeld carries 1.300 x 3.600 / 7.800 = 600,00); the report of 2026, which has no Soll to cover with, lists each once and
    # re-covers nothing: late 1.000 + 600 = 1.600,00, closing 3.600 + 1.600 = 5.200,00 and 4.600 + 1.600 = 6.200,00.
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, hausgeld, kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, reserve)
    statement = await finalize(api, w)
    path = f"/api/weg-settlements/{w['run']}"
    frozen = (await api.get(path + '/reserve-ledger')).json()
    assert frozen['contributions_total'] == expected
    payload = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'), {'id': w['run']})
    assert payload['reserve_ledger']['entries'] == [
        {key: value for key, value in row.items() if key not in (
            'owner_name', 'payment_note', 'cost_document_number', 'register_sequence_number')}
        for row in frozen['entries']]
    before_pdf = (await api.get(path + '/pdf')).content
    await payment(api, w, '1000.00', when='2025-12-31')
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', when='2025-12-31')
    assert (await api.get(path + '/reserve-ledger')).json() == frozen
    assert (await api.get(path)).json() == statement
    assert (await api.get(path + '/pdf')).content == before_pdf
    assert await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'), {'id': w['run']}) == payload
    response = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger_response = await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")
    assert ledger_response.status_code == 200, ledger_response.text
    ledger = ledger_response.json()
    assert ledger['late_cash_total'] == late
    assert ledger['contributions_total'] == '0.00'
    assert ledger['closing_balance'] == closing


@pytest.mark.asyncio
@pytest.mark.parametrize('successor', [False, True], ids=['ownership-change', 'owner-without-soll'])
async def test_split_reserve_uses_cash_date_ownership_and_never_invents_successor_soll(
        client_a_admin, seed_data, successor):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    old = (await api.get('/api/ownership', params={'unit_id': w['u1']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2025-06-30'})
    assert response.status_code == 200, response.text
    if successor:
        person = (await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})).json()
        new_owner = (await api.post('/api/owner-profiles', json={'person_id': person['id']})).json()['id']
    else:
        new_owner = w['owner_b']
    response = await api.post('/api/ownership', json={'unit_id': w['u1'],
        'owner_profile_id': new_owner, 'valid_from': '2025-07-01'})
    assert response.status_code == 201, response.text
    cash = []
    for owner, when, h, r in ([(new_owner, '2025-08-01', '4200.00', '3600.00')] if successor else [
        (w['owner_a'], '2025-02-01', '4200.00', '3600.00'),
        (new_owner, '2025-08-01', '2800.00', '2400.00')]):
        local = {**w, 'owner_a': owner}
        cash.append(await payment(api, local, h, kind='HAUSGELD_VORSCHUSS', when=when))
        await payment(api, local, r, when=when)
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    # Decision 1(b) with the dated Soll: owner_a's 4,200.00 Hausgeld covers his 3,900.00
    # (6 x 650.00), so neither his 3,600.00 reserve nor his 1,938.46 share is corrected;
    # owner_b's covered 2,400.00 stays and only his share above the planned 2,400.00
    # (1,292.31) leaves the reserve.
    assert ledger['contributions_total'] == ('5538.46' if successor else '7938.46')
    if not successor:
        # Raw payment rows retain the different unit sets at each value date.
        raw = {row['payment_id']: row['amount'] for row in ledger['entries'] if row.get('payment_id') in cash}
        assert raw == {cash[0]: '1938.46', cash[1]: '1292.31'}


@pytest.mark.no_db
@pytest.mark.asyncio
@pytest.mark.parametrize('selected,manual,expected', [
    (True, False, '3600.00'), (False, False, '5538.46'), (True, True, '3600.00'),
], ids=['run-own-plan', 'no-run-plan', 'manual-hausgeld-assignment'])
async def test_split_reserve_correction_uses_only_run_plan_and_actual_credited_hausgeld(
        monkeypatch, selected, manual, expected):
    """Hausgeld 4.200,00 € and a share of 3.600,00 € of the owner, whose Soll is 7.800,00 € and planned reserve 3.600,00 €. With the
    plan of the run: the cover is min(3.600, 7.800 - 4.200) = 3.600, the reserve part of the Hausgeld 1.938,46 € (4.200 x 3.600 /
    7.800), so 3.600 + 1.938,46 - 3.600 = 1.938,46 € leave the reserve and 1.938,46 + 3.600 - 1.938,46 = 3.600,00 € stay. Without a plan
    of the run there is no Soll to cover: nothing leaves, 1.938,46 + 3.600 = 5.538,46 €. A manual assignment of 1.000,00 € of the
    Hausgeld is what it credits: 3.600 + 1.000 - 3.600 = 1.000 leave, 1.000 + 3.600 - 1.000 = 3.600,00 € stay."""
    from unittest.mock import AsyncMock
    from app.services.reserve_ledger_service import ReserveLedgerService
    from app.services.payment_service import PaymentService
    owner = uuid.UUID(int=1)
    run = SimpleNamespace(id='run', status='draft', run_type='WEG_JAHRESABRECHNUNG', property_id=uuid.UUID(int=5),
        period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), economic_plan_id='plan' if selected else None,
        management_mandate_id=None)
    plan = SimpleNamespace(id='plan', reserve_contribution_total=Decimal('3600'), snapshot_sha256='plan-hash')
    payments = [owner_payment(uuid.UUID(int=number), kind, amount, owner=owner, value_date=date(2025, 2, 1)) for number, kind, amount in [
        (10, 'HAUSGELD_VORSCHUSS', '4200'), (11, 'RUECKLAGENANTEIL', '3600')]]
    reads_without_database(monkeypatch, payments)
    service = ReserveLedgerService(None, 'org', 'actor')
    assignment = SimpleNamespace(id='assignment', payment_id=payments[0].id, component='CONTRIBUTION',
        amount=Decimal('1000'), reason='Reviewed assignment', reverses_entry_id=None) if manual else None
    service.repo = SimpleNamespace(finalized=AsyncMock(return_value=[]), current_scope=AsyncMock(return_value=None),
        plans=AsyncMock(return_value=[plan] if selected else []),
        plan_rows=AsyncMock(return_value=[{'kind': 'PLANNED', 'owner_profile_id': str(owner),
            'amount': '3600.00', 'date': '2025-01-01'}]),
        entries=AsyncMock(return_value=[assignment] if manual else []), payments=AsyncMock(return_value=payments),
        owner_units=AsyncMock(return_value={}), cash_plans_on=AsyncMock(side_effect=lambda run, days: {day: plan for day in days}),
        chain_members=AsyncMock(return_value={}),
        hausgeld_shares=AsyncMock(side_effect=lambda plan, items: {payment.id: Decimal('1938.46') for payment, _, _ in items}))
    shares = AsyncMock(return_value={(uuid.UUID(int=2), owner): (Decimal('7800'), Decimal('7800'))})
    monkeypatch.setattr(PaymentService, 'owner_plan_charge_totals', shares)
    ledger = await service.read(run)
    assert ledger['contributions_total'] == expected
    if selected:
        shares.assert_awaited_once_with(plan, run.period_start, run.period_end)
    else:
        shares.assert_not_awaited()


@pytest.mark.asyncio
async def test_split_reserve_already_frozen_overcount_is_returned_without_recomputation():
    from copy import deepcopy
    from types import SimpleNamespace as S
    from app.services.reserve_ledger_service import ReserveLedgerService
    ledger = {'contributions_total': '5538.46', 'closing_balance': '5538.46',
        'entries': [{'kind': 'CONTRIBUTION', 'payment_id': 'original-receipt', 'amount': '5538.46'}]}
    run = S(status='finalized', snapshot_payload={'reserve_ledger': deepcopy(ledger)}, snapshot_sha256='retained-hash')
    service = ReserveLedgerService(None, 'org', 'actor')
    service.repo = None  # Any attempt to read current inputs must fail.
    assert await service.read(run) == {**ledger, 'frozen': True}
    assert run.snapshot_payload == {'reserve_ledger': ledger}
    assert run.snapshot_sha256 == 'retained-hash'


def asset_report_values(w):
    return {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
                              for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]],
            'receivables': [], 'payables': []}


async def half_year_reports(api, w):
    async def report(start, end):
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': start, 'period_end': end})
        assert response.status_code == 201, response.text
        return response.json()['id']

    values = asset_report_values(w)
    for start, end in [('2025-01-01', '2025-06-30'), ('2025-07-01', '2025-12-31')]:
        run = await report(start, end)
        await attest_fixture(api, 'settlement', run, values)
        response = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
        assert response.status_code == 200, response.text
        assert (await ledger_of(api, run))['closing_balance'] == '3600.00'

    return await report('2026-01-01', '2026-06-30')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('change, typed, before, after', [
    ('finalize', True, '5538.46', '3600.00'),
    ('correct', True, '3600.00', '5538.46'),
    ('finalize', False, '5538.46', '3600.00'),
    ('correct', False, '3600.00', '5538.46'),
])
async def test_asset_report_rechecks_the_attested_opening_at_finalization(
        client_a_admin, seed_data, migrator_session, change, typed, before, after):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if change == 'correct':
        plan = await _create_and_finalize_plan(api, w, plan_year=2026)
    await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, '3600.00')
    draft = await half_year_reports(api, w)
    path = f'/api/weg-settlements/asset-reports/{draft}/finalize'
    values = asset_report_values(w)
    assert (await ledger_of(api, draft))['opening_balance'] == before
    if typed:
        values.update(reserve_opening_balance=before, reserve_override_reason='Opening checked against the report')
    attested = await attest_fixture(api, 'settlement', draft, values)

    if change == 'finalize':
        await _create_and_finalize_plan(api, w, plan_year=2026)
    else:
        correction = await api.post(f'/api/economic-plans/{plan}/correction')
        assert correction.status_code == 201, correction.text
    assert (await ledger_of(api, draft))['opening_balance'] == after

    if typed:
        changed = {**values, 'reserve_opening_balance': after}
        stale = await api.post(path, json=changed)
        assert stale.status_code == 422, stale.text
        assert stale.json()['detail']['blockers'][0]['code'] == 'coverage_stale'
        refused = await api.post(path, json=values)
        assert refused.status_code == 422, refused.text
        assert refused.json() == stale.json()
        values = changed
        refreshed = await attest_fixture(api, 'settlement', draft, values)
        assert refreshed['source_revision'] == attested['source_revision']
        attested = refreshed

    finalized = await api.post(path, json=values)
    assert finalized.status_code == 200, finalized.text
    snapshot = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'),
                                             {'id': draft})
    assert snapshot['reserve_ledger']['opening_balance'] == after
    assert snapshot['financial_input_coverage']['id'] == attested['id']
    opening = snapshot['financial_input_coverage']['values']['reserve_opening_balance']
    if typed:
        assert Decimal(opening) == Decimal(after)
    else:
        assert opening is None


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_plan_correction_draft_leaves_the_open_asset_report_without_a_standing_plan(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    plan = await _create_and_finalize_plan(api, w, plan_year=2026)
    # Round each 2025 receipt separately: 484.62 + 484.62 + 969.23 = 1,938.47. In 2026 one receipt gives 1,938.46.
    for year, amounts in [(2025, ['1050.00', '1050.00', '2100.00']), (2026, ['4200.00'])]:
        for day, amount in enumerate(amounts, 1):
            await payment(api, w, amount, kind='HAUSGELD_VORSCHUSS', when=f'{year}-02-{day:02d}')
        await payment(api, w, '3600.00', when=f'{year}-02-04')

    draft = await half_year_reports(api, w)
    before = await ledger_of(api, draft)
    assert (before['opening_balance'], before['closing_balance']) == ('3600.00', '7200.00')
    correction = await api.post(f'/api/economic-plans/{plan}/correction')
    assert correction.status_code == 201, correction.text
    after = await ledger_of(api, draft)
    assert (after['opening_balance'], after['closing_balance']) == ('5538.47', '11076.93')


async def asset_report_of(api, w, year):
    """The draft asset report of `year`, after the finalized (empty) reports of the years from 2026 to the one before, which leave no
    gap in the reserve: a Storno counts in the year of its booking day (Europe/Berlin), which is the year the test runs in."""
    values = asset_report_values(w)
    for earlier in range(2026, year + 1):
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': f'{earlier}-01-01', 'period_end': f'{earlier}-12-31'})
        assert response.status_code == 201, response.text
        if earlier == year:
            return response.json()['id']
        await attest_fixture(api, 'settlement', response.json()['id'], values)
        finalized = await api.post(f"/api/weg-settlements/asset-reports/{response.json()['id']}/finalize", json=values)
        assert finalized.status_code == 200, finalized.text


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('late_kind,expected', [
    ('reserve-storno', '-1661.54'),
    ('hausgeld-storno', '-1938.46'),
    ('hausgeld-receipt', '1938.46'),
])
async def test_a_booking_after_the_year_is_listed_once_by_the_report_that_counts_it_and_recovers_nothing_of_the_year(
        client_a_admin, seed_data, migrator_session, late_kind, expected):
    # By hand (Soll 7.800,00 €, planned reserve 3.600,00 €, a reserve part of the Hausgeld of 3.600 / 7.800): Hausgeld 4.200 carries
    # 1.938,46 of reserve, the share 3.600 is covered by min(3.600, 7.800 - 4.200) = 3.600 and 3.600 + 1.938,46 - 3.600 = 1.938,46 leave
    # it: 2025 closes at 1.938,46 + 3.600 - 1.938,46 = 3.600,00 (without the Hausgeld, the cover is 3.600 and nothing leaves: 3.600).
    # The report of the period that counts the booking lists it once and does not recompute 2025 (the closed year keeps its cover):
    #   share Storno:    -3.600,00, and the 1.938,46 that left for the share come back (a take-back): -1.661,54
    #   Hausgeld Storno: -1.938,46, the reserve part the payment brought; no share is taken back with it, so 2025's cover stays
    #   Hausgeld booked late, Berlin day 31.12.2025: +1.938,46 (4.200 x 3.600 / 7.800), it has no share to cover with in 2026.
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if late_kind != 'hausgeld-receipt':
        hausgeld = await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    reserve = await payment(api, w, '3600.00')
    statement = await finalize(api, w)
    path = f"/api/weg-settlements/{w['run']}"
    frozen = (await api.get(path + '/reserve-ledger')).json()
    assert frozen['closing_balance'] == '3600.00'
    query = text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)')
    payload = await migrator_session.scalar(query, {'id': w['run']})
    year = 2026
    if late_kind == 'hausgeld-receipt':
        late_payment = await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    else:
        original = reserve if late_kind == 'reserve-storno' else hausgeld
        response = await api.post(f'/api/payments/{original}/reverse', json={'note': 'Late correction'})
        assert response.status_code == 201, response.text
        late_payment = response.json()['id']
        year = datetime.fromisoformat(response.json()['booked_at']).astimezone(ZoneInfo('Europe/Berlin')).year
    report = await asset_report_of(api, w, year)
    ledger_response = await api.get(f'/api/weg-settlements/{report}/reserve-ledger')
    assert ledger_response.status_code == 200, ledger_response.text
    ledger = ledger_response.json()
    assert (await api.get(path + '/reserve-ledger')).json() == frozen
    assert (await api.get(path)).json() == statement
    assert await migrator_session.scalar(query, {'id': w['run']}) == payload
    assert ledger['opening_balance'] == '3600.00'
    assert ledger['late_cash_total'] == expected
    assert Decimal(ledger['closing_balance']) == Decimal('3600.00') + Decimal(expected)
    assert ledger['contributions_total'] == '0.00'
    assert [row['kind'] for row in ledger['entries'] if row.get('payment_id') == late_payment] == ['LATE_CASH']
    # The only other late row is what left the reserve for the share, taken back with it; the closed year is not recovered. Its
    # row names the block of the payer (the unit of owner A since 01.01.2000) and, as every row with a unit, the unit's number
    # (`display_entries` adds it; the unit of `_seed_weg` is number 1, as `test_unit_contribution_corrections_consume_...` reads).
    others = [row for row in ledger['entries'] if row['kind'] == 'LATE_CASH' and not row.get('payment_id')]
    assert others == ([{
        'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': f'{year}-12-31', 'amount': '1938.46',
        'owner_profile_id': w['owner_a'], 'unit_id': w['u1'], 'unit_number': '1', 'since': '2000-01-01',
        'movement_id': late_payment, 'correction': 'PINNED', 'reason': 'Rücklagenanteil zurückgenommen (Zahlung vom 01.02.2025)',
        'owner_name': 'Anton Eigentuemer', 'payment_note': None,
        'cost_document_number': None, 'register_sequence_number': None,
    }] if late_kind == 'reserve-storno' else [])


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_annual_statement_and_the_asset_report_of_one_period_are_one_statement_of_the_history(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, '3600.00')
    statement = await finalize(api, w)
    # The report of 2025 copies the ledger of the statement and is finalized too: the history holds one of the two.
    values = asset_report_values(w)
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    await attest_fixture(api, 'settlement', report, values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=values)
    assert response.status_code == 200, response.text
    query = text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)')
    payloads = [await migrator_session.scalar(query, {'id': run}) for run in (w['run'], report)]
    late = await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    # By hand: 2025 closed at 1.938,46 (the Hausgeld's reserve part, 4.200 x 3.600 / 7.800) + 3.600 - 1.938,46 (the split) = 3.600,00.
    # The statement and its report are one period: 2026 opens at 3.600,00 (not 7.200,00) and lists the late Hausgeld once, with its
    # reserve part 1.938,46, in no way recovering 2025 (a second listing would show 3.876,92).
    assert (ledger['opening_balance'], ledger['late_cash_total'], ledger['closing_balance']) == ('3600.00', '1938.46', '5538.46')
    assert [row['amount'] for row in ledger['entries'] if row.get('payment_id') == late] == ['1938.46']
    assert [await migrator_session.scalar(query, {'id': run}) for run in (w['run'], report)] == payloads
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == statement


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_late_booking_that_one_report_lists_is_in_the_opening_of_the_next_and_not_listed_again(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '3600.00')
    await finalize(api, w)
    # By hand: 2025 closes at 3.600,00 (a share of 3.600 with no Hausgeld: cover 3.600, and 3.600 + 0 - 3.600 leaves nothing). The
    # Hausgeld of 4.200,00 € dated 01.02.2025 is booked after the finalization and carries 4.200 x 3.600 / 7.800 = 1.938,46 of reserve:
    # the report of 2026 lists it once (it has no Soll, so no cover): late 1.938,46, closing 3.600 + 1.938,46 = 5.538,46. The report of
    # 2027 opens at that closing, lists nothing of it and closes at 5.538,46.
    hausgeld = await payment(api, w, '4200.00', kind='HAUSGELD_VORSCHUSS')
    report = await asset_report_of(api, w, 2026)
    values = asset_report_values(w)
    await attest_fixture(api, 'settlement', report, values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=values)
    assert response.status_code == 200, response.text
    path = f'/api/weg-settlements/{report}/reserve-ledger'
    frozen = (await api.get(path)).json()
    assert [row['amount'] for row in frozen['entries'] if row.get('payment_id') == hausgeld] == ['1938.46']
    query = text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)')
    payload = await migrator_session.scalar(query, {'id': report})
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2027-01-01', 'period_end': '2027-12-31'})
    assert response.status_code == 201, response.text
    next_report = response.json()['id']
    ledger_response = await api.get(f'/api/weg-settlements/{next_report}/reserve-ledger')
    assert ledger_response.status_code == 200, ledger_response.text
    ledger = ledger_response.json()
    assert (await api.get(path)).json() == frozen
    assert await migrator_session.scalar(query, {'id': report}) == payload
    assert (frozen['opening_balance'], frozen['late_cash_total'], frozen['closing_balance']) == ('3600.00', '1938.46', '5538.46')
    assert (ledger['opening_balance'], ledger['late_cash_total'], ledger['closing_balance']) == ('5538.46', '0.00', '5538.46')
    assert not any(row.get('payment_id') == hausgeld for row in ledger['entries'])
    await attest_fixture(api, 'settlement', next_report, values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{next_report}/finalize', json=values)
    assert response.status_code == 200, response.text
    issued = (await api.get(f'/api/weg-settlements/{next_report}/reserve-ledger')).json()
    assert issued == {**ledger, 'frozen': True, 'contribution_headroom': []}
    assert (await api.get(path)).json() == frozen
    assert await migrator_session.scalar(query, {'id': report}) == payload


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('financing, funded', [
    ('draft', '0.00'), ('split', '1000.00'), ('reversed', '0.00'),
    ('corrected', '1000.00'), ('adjusted', '800.00'),
])
async def test_owner_costs_use_net_reserve_financing_of_the_active_receipt_chain(
        client_a_admin, seed_data, migrator_session, financing, funded):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    if financing == 'draft':
        draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'],
            'direction': 'OUT', 'amount': '1000.00', 'value_date': '2025-02-01',
            'payment_type': 'RUECKLAGENENTNAHME', **evidence})
        assert draft.status_code == 201, draft.text
    else:
        cash = await payment(api, w, '400.00' if financing == 'split' else '1000.00',
                             kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
        if financing == 'split':
            await payment(api, w, '600.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
        elif financing == 'reversed':
            response = await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Repair payout cancelled'})
            assert response.status_code == 201, response.text
        elif financing == 'adjusted':
            response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
                'component': 'ADJUSTMENT', 'amount': '200.00', 'reason': 'Correct receipt financing',
                **{k.removeprefix('reserve_'): v for k, v in evidence.items()}})
            assert response.status_code == 201, response.text
    receipt = w['ce_garten']
    if financing == 'corrected':
        response = await api.post(f'/api/cost-entries/{receipt}/correction', json={
            'document_number': 'RE-corrected-with-frozen-financing'})
        assert response.status_code == 201, response.text
        receipt = response.json()['id']
        assert (await api.post(f'/api/cost-entries/{receipt}/confirm')).status_code == 200
    statement = await finalize(api, w)
    expected = Decimal('7000.00') - Decimal(funded)
    assert Decimal(statement['total_cost']) == expected
    for key, share in [('owner_a', Decimal('0.6')), ('owner_b', Decimal('0.4'))]:
        assert Decimal(statement_block(statement, w[key])['owner_cost_total']) == expected * share
    payload = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'),
        {'id': w['run']})
    position = next(row for row in payload['inputs']['cost_positions'] if row['cost_entry_id'] == receipt)
    assert position['gross_amount'] == '4000.00'
    assert position.get('reserve_funded_amount', '0.00') == funded
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert ledger['withdrawals_total'] == ('1000.00' if financing == 'adjusted' else funded)
    assert ledger['overrides_total'] == ('200.00' if financing == 'adjusted' else '0.00')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_finalized_unfinanced_statement_keeps_its_amounts_hash_and_pdf_after_late_financing(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    statement = await finalize(api, w)
    assert statement['total_cost'] == '7000.00'
    payload = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'),
        {'id': w['run']})
    assert all('reserve_funded_amount' not in row for row in payload['inputs']['cost_positions'])
    before_pdf = pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content)
    await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT')
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == statement
    assert pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content) == before_pdf
    assert (await api.post(f"/api/weg-settlements/{w['run']}/compute", json=paid(w))).status_code == 409
    assert await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'),
        {'id': w['run']}) == payload


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_receipt_financing_batch_does_not_expose_foreign_or_missing_costs(
        client_a_admin, client_b_admin, seed_data, app_rw_session):
    import uuid
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    w = await reserve_world(client_a_admin, seed_data)
    await payment(client_a_admin, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT')
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
        {'org': str(seed_data['org_b_id'])})
    await app_rw_session.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
        {'actor': str(seed_data['user_b_admin_id'])})
    repo = ReserveLedgerRepository(app_rw_session, seed_data['org_b_id'])
    assert await repo.funded_amounts([uuid.UUID(w['ce_garten']), uuid.uuid4()]) == {}
    for action in ('compute', 'finalize'):
        response = await client_b_admin.post(f"/api/weg-settlements/{w['run']}/{action}", json=paid(w))
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_hausgeld_uses_only_its_frozen_reserve_share_and_reversal_net_cash(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    identifier = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    first = (await api.get(path)).json()
    assert first['contributions_total'] == '600.00'
    # An unrelated cash movement and the synthetic reserve cost do not fund reserves.
    await payment(api, w, '500.00', kind='SONDERZAHLUNG')
    assert (await api.get(path)).json()['contributions_total'] == '600.00'
    reversed_payment = await api.post(f'/api/payments/{identifier}/reverse', json={'note': 'Incorrect receipt'})
    assert reversed_payment.status_code == 201, reversed_payment.text
    assert (await api.get(path)).json()['contributions_total'] == '0.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_finalized_year_freezes_cash_and_carries_closing_into_next_period(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '20000.00', 'reason': 'Imported balance'})
    await payment(api, w, '6000.00')
    result = await finalize(api, w)
    frozen = (await api.get(path)).json()
    # H=0, R=6000, Soll=7800, planned=3600: Rc=6000, correction=2400.
    assert frozen['closing_balance'] == '23600.00'
    assert frozen['frozen'] is True
    # Preserve the issued opening; expose late cash separately in the next period. By hand: the late R 2000 dated 31.12.2025 is
    # carried by 2026 with its whole cash and re-covers nothing of 2025: 2026 has a Soll of 720,00 (60 % of 1.200,00), a planned
    # reserve of 720,00 and no Hausgeld, so the cover min(2.000, 720 - 0) = 720 and 720 + 0 - 720 = 0 leave the reserve: late cash
    # 2.000,00, closing 23.600 + 2.000 = 25.600,00 (the closed year's own cover of 6.000 is not recomputed with the 2.000).
    late = await payment(api, w, '2000.00', when='2025-12-31')
    assert (await api.get(path)).json() == frozen
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['snapshot_sha256'] == result['snapshot_sha256']
    response = await api.post('/api/economic-plans', json={'property_id': w['property'], 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    plan = response.json()['id']
    values = {'planned_costs': [], 'reserve_contribution_total': '1200.00'}
    await attest_fixture(api, 'economic_plan', plan, values)
    assert (await api.post(f'/api/economic-plans/{plan}/finalize', json=values)).status_code == 200
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    next_run = response.json()['id']
    ledger = (await api.get(f'/api/weg-settlements/{next_run}/reserve-ledger')).json()
    assert ledger['opening_balance'] == '23600.00'
    assert ledger['opening_source_run_id'] == w['run']
    assert ledger['late_cash_total'] == '2000.00'
    assert ledger['closing_balance'] == '25600.00'
    assert next(row for row in ledger['entries'] if row.get('payment_id') == late) == {
        'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': '2025-12-31',
        'amount': '2000.00', 'payment_id': late, 'bank_account_id': w['bank_giro'],
        'owner_profile_id': w['owner_a'],
        'owner_name': 'Anton Eigentuemer', 'payment_note': None,
        'cost_document_number': None, 'register_sequence_number': None,
    }
    assert [row for row in ledger['entries'] if row['kind'] == 'LATE_CASH' and not row.get('payment_id')] == []
    next_world = {**w, 'run': next_run}
    next_result = await finalize(api, next_world)
    lines = next_result['lines']
    assert next(row['sort_order'] for row in lines if row['line_type'] == 'RESERVE_OPENING') < next(
        row['sort_order'] for row in lines if row['label'] == 'Nachträgliche Buchungen zum abgeschlossenen Jahr')
    closing_note = next(row['note'] for row in lines if row['line_type'] == 'RESERVE_CLOSING')
    assert 'nachträgliche Buchungen' in closing_note
    assert (await api.get(f'/api/weg-settlements/{next_run}/reserve-ledger')).json()['closing_balance'] == '25600.00'
    # A report for the issued year consumes the exact same frozen ledger.
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    report_values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
                      for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]],
                     'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', report, report_values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=report_values)
    assert response.status_code == 200, response.text
    assert next(row['amount'] for row in response.json()['lines'] if row['line_type'] == 'RESERVE_CLOSING') == '23600.00'
    stored = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'), {'id': report})
    assert stored['reserve_ledger']['closing_balance'] == '23600.00'
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    await attest_fixture(api, 'settlement', report, report_values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=report_values)
    assert response.status_code == 200, response.text
    document = await api.get(f'/api/weg-settlements/asset-reports/{report}/pdf')
    assert document.status_code == 200, document.text
    content = pdf_text(document.content)
    assert 'Nachträgliche Buchungen zum abgeschlossenen Jahr' in content
    assert '2.000,00 EUR' in content
    assert '23.600,00 EUR' in content and '25.600,00 EUR' in content
    assert 'nachträgliche Buchungen' in content
    amounts = {line['line_type']: Decimal(line['amount']) for line in response.json()['lines']}
    assert amounts['RESERVE_OPENING'] + amounts['RESERVE_CONTRIBUTION'] - amounts['RESERVE_WITHDRAWAL'] + amounts['RESERVE_LATE_CASH'] == amounts['RESERVE_CLOSING'] == Decimal('25600.00')


async def ownership_plan(api, w, year, reserve='365.00'):
    response = await api.post('/api/economic-plans', json={
        'property_id': w['property'], 'plan_year': year,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    plan = response.json()['id']
    values = {'planned_costs': [{'category_code': 'WEG_VERWALTERKOSTEN', 'label': 'Annual cost',
        'planned_amount': '365.00', 'cost_group': 'NICHT_UMLAGEFAEHIG'}], 'reserve_contribution_total': reserve}
    await attest_fixture(api, 'economic_plan', plan, values)
    assert (await api.post(f'/api/economic-plans/{plan}/finalize', json=values)).status_code == 200
    return plan


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_buyer_hausgeld_uses_unit_ratio_and_allows_attestation_compute_and_finalize(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        seller = await create_owner(api, w)
        plan = await ownership_plan(api, w, 2026)
        await end_owner(api, seller)
        await create_owner(api, w, 'buyer', valid_from='2026-07-01')
        response = await api.post('/api/bank-accounts', json={
            'property_id': w['property'], 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Synthetic change-month cash'})
        assert response.status_code == 201, response.text
        cash_world = {'bank_giro': response.json()['id'], 'owner_a': w['buyer']}
        buyer_payment = await payment(api, cash_world, '100.00', kind='HAUSGELD_VORSCHUSS', when='2026-08-05')
        response = await api.post('/api/weg-settlements', json={
            'property_id': w['property'], 'economic_plan_id': plan,
            'period_start': '2026-01-01', 'period_end': '2026-12-31'})
        assert response.status_code == 201, response.text
        run = response.json()['id']
        response = await api.get(f'/api/weg-settlements/{run}/reserve-ledger')
        assert response.status_code == 200, response.text
        assert response.json()['contributions_total'] == '50.00'
        assert next(row['amount'] for row in response.json()['entries'] if row.get('payment_id') == buyer_payment) == '50.00'
        # Attribute each party's cash using ownership on its value date.
        for payer, when in [('seller', '2026-06-30'), ('buyer', '2026-07-15')]:
            await payment(api, {**cash_world, 'owner_a': w[payer]}, '10.00', kind='HAUSGELD_VORSCHUSS', when=when)
        values = {'paid_advances': [{'owner_profile_id': w[payer], 'paid_total': '0.00'} for payer in ('seller', 'buyer')]}
        await attest_fixture(api, 'settlement', run, values)
        for action in ('compute', 'finalize'):
            response = await api.post(f'/api/weg-settlements/{run}/{action}', json=values)
            assert response.status_code == 200, response.text
        assert (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()['contributions_total'] == '60.00'
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
        assert response.status_code == 201, response.text
        report = response.json()['id']
        report_values = {'bank_balances': [{'bank_account_id': cash_world['bank_giro'], 'label': 'Cash',
            'account_type': 'LAUFEND', 'balance': '120.00'}], 'receivables': [], 'payables': []}
        await attest_fixture(api, 'settlement', report, report_values)
        for action in ('compute', 'finalize'):
            response = await api.post(f'/api/weg-settlements/asset-reports/{report}/{action}', json=report_values)
            assert response.status_code == 200, response.text
        # The buyer's next-year cash uses the unit's current cash-year ratio.
        next_plan = await ownership_plan(api, w, 2027, reserve='1095.00')
        await payment(api, cash_world, '100.00', kind='HAUSGELD_VORSCHUSS', when='2027-02-01')
        response = await api.post('/api/weg-settlements', json={
            'property_id': w['property'], 'economic_plan_id': next_plan,
            'period_start': '2027-01-01', 'period_end': '2027-12-31'})
        assert response.status_code == 201, response.text
        response = await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")
        assert response.status_code == 200, response.text
        assert response.json()['contributions_total'] == '75.00'
        assert response.json()['late_cash_total'] == '0.00'


@pytest.mark.asyncio
async def test_unknown_hausgeld_payer_is_accepted_and_listed_without_plan_assignment(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    person = await api.post('/api/persons', json={'first_name': 'Unknown', 'last_name': 'Synthetic payer'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    response = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'IN',
        'amount': '100.00', 'value_date': '2025-08-05', 'payment_type': 'HAUSGELD_VORSCHUSS',
        'owner_profile_id': owner.json()['id'], 'period_year': 2025, 'period_month': 8})
    assert response.status_code == 201, response.text
    cash = response.json()['id']
    response = await api.post(f'/api/payments/{cash}/book')
    assert response.status_code == 200, response.text
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert ledger['unlinked_payment_ids'] == [cash]
    assert next(row for row in ledger['entries'] if row.get('payment_id') == cash)['kind'] == 'UNASSIGNED'


@pytest.mark.asyncio
@pytest.mark.parametrize('known_owner', [False, True])
async def test_hausgeld_booked_before_plan_stays_unassigned_until_resolved(client_a_admin, seed_data, migrator_session, known_owner):
    api = client_a_admin
    w = _seed_weg(seed_data)
    if not known_owner:
        person = await api.post('/api/persons', json={'first_name': 'Unknown', 'last_name': 'Synthetic payer'})
        owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
        w['owner_a'] = owner.json()['id']
    cash = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', when='2025-08-05')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    path = f'/api/weg-settlements/{report}/reserve-ledger'
    ledger = (await api.get(path)).json()
    assert ledger['unlinked_payment_ids'] == [cash]
    assert next(row for row in ledger['entries'] if row.get('payment_id') == cash)['amount'] == '1300.00'
    assert next(row for row in ledger['entries'] if row.get('payment_id') == cash)['kind'] == 'UNASSIGNED'
    audit = await migrator_session.scalar(text("SELECT payload_diff FROM audit_event WHERE entity_id=CAST(:id AS uuid) AND action='payment.booked'"), {'id': cash})
    assert audit['reserve_plan_unresolved'] is True
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Girokonto', 'account_type': 'LAUFEND', 'balance': '1300.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Rücklagenkonto', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', report, values)
    blocked = await api.post(f'/api/weg-settlements/asset-reports/{report}/compute', json=values)
    assert blocked.status_code == 422
    assert blocked.json()['detail']['code'] == 'RESERVE_ASSIGNMENT_REQUIRED'
    await _create_and_finalize_plan(api, w)
    ledger = (await api.get(path)).json()
    if not known_owner:
        assert ledger['unlinked_payment_ids'] == [cash]
        assigned = await api.post(path + '/overrides', json={
            'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '600.00',
            'reason': 'Bank statement and unit assignment reviewed'})
        assert assigned.status_code == 201, assigned.text
        ledger = (await api.get(path)).json()
        row = next(row for row in ledger['entries'] if row.get('payment_id') == cash)
        assert row['reason'] == 'Bank statement and unit assignment reviewed'
        duplicate = await api.post(path + '/overrides', json={
            'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '600.00', 'reason': 'Duplicate'})
        assert duplicate.status_code == 422
        overlapping = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2025-07-01', 'period_end': '2025-12-31'})
        assert overlapping.status_code == 201, overlapping.text
        other = (await api.get(f"/api/weg-settlements/{overlapping.json()['id']}/reserve-ledger")).json()
        assert other['unlinked_payment_ids'] == []
        assert other['contributions_total'] == '600.00'
    assert ledger['unlinked_payment_ids'] == []
    assert ledger['contributions_total'] == '600.00'
    await attest_fixture(api, 'settlement', report, values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/compute', json=values)
    assert response.status_code == 200, response.text
    if not known_owner:
        response = await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Cancel reviewed assignment'})
        assert response.status_code == 201, response.text
        ledger = (await api.get(path)).json()
        assert ledger['contributions_total'] == '0.00' and ledger['unlinked_payment_ids'] == []


@pytest.mark.asyncio
async def test_cash_ratio_excludes_units_owned_only_before_or_after_value_date(client_a_admin, seed_data, migrator_session):
    from uuid import UUID
    from types import SimpleNamespace
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository

    api = client_a_admin
    w = _seed_weg(seed_data)
    cash = UUID(await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', when='2025-08-05'))
    await migrator_session.execute(text("""INSERT INTO ownership_history
        (organization_id,unit_id,owner_profile_id,valid_from,valid_to)
        VALUES (:org,:unit,:owner,'2000-01-01','2025-07-01'),
               (:org,:unit,:owner,'2025-09-01',NULL)"""),
        {'org': seed_data['org_a_id'], 'unit': w['u2'], 'owner': w['owner_a']})
    units = await ReserveLedgerRepository(migrator_session, seed_data['org_a_id']).owner_units(
        [SimpleNamespace(id=cash)])
    assert units == {cash: {w['u1']}}
    # Unequal unit ratios expose an accidental historical/future unit union.
    planned = [{'unit_id': w['u1'], 'amount': '3600.00'}, {'unit_id': w['u2'], 'amount': '2400.00'}]
    owners = [{'unit_id': w['u1'], 'annual_advance': '7100.00'}, {'unit_id': w['u2'], 'annual_advance': '5900.00'}]
    import json
    amount = await migrator_session.scalar(text('SELECT reserve_hausgeld_share(1300,:units,CAST(:planned AS jsonb),CAST(:owners AS jsonb))'),
        {'units': list(units[cash]), 'planned': json.dumps(planned), 'owners': json.dumps(owners)})
    assert amount == Decimal('659.15')


@pytest.mark.asyncio
async def test_the_unit_a_payment_names_wins_over_the_units_derived_from_its_payer(client_a_admin, seed_data, migrator_session):
    """#1124: the payer holds two units on the value date, so a payment without a unit is read as both; one that names
    the second unit, and the Storno that mirrors it, belong to that unit alone."""
    from uuid import UUID
    from types import SimpleNamespace
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository

    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    api = client_a_admin
    w = _seed_weg(seed_data)
    connection = psycopg2.connect(MIGRATOR_SYNC_URL)
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute("INSERT INTO ownership_history (organization_id,unit_id,owner_profile_id,valid_from) "
                           "VALUES (%s,%s,%s,'2000-01-01')", (str(seed_data['org_a_id']), str(w['u2']), str(w['owner_a'])))
    finally:
        connection.close()
    without_unit = UUID(await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', when='2025-08-05'))
    created = await api.post('/api/payments', json={
        'bank_account_id': w['bank_giro'], 'direction': 'IN', 'amount': '600.00', 'value_date': '2025-08-05',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2025, 'period_month': 8, 'owner_profile_id': w['owner_a'],
        'unit_id': w['u2']})
    assert created.status_code == 201, created.text
    stated = UUID(created.json()['id'])
    assert (await api.post(f'/api/payments/{stated}/book')).status_code == 200
    storno = UUID((await api.post(f'/api/payments/{stated}/reverse')).json()['id'])
    units = await ReserveLedgerRepository(migrator_session, seed_data['org_a_id']).owner_units(
        [SimpleNamespace(id=without_unit), SimpleNamespace(id=stated), SimpleNamespace(id=storno)])
    assert units == {without_unit: {w['u1'], w['u2']}, stated: {w['u2']}, storno: {w['u2']}}
    assert await ReserveLedgerRepository(migrator_session, seed_data['org_a_id']).owner_units([]) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('half_year_first', [False, True])
@pytest.mark.parametrize('database_backstop', [False, True])
async def test_imported_opening_blocks_overlapping_half_and_full_year_creation(
        client_a_admin, seed_data, monkeypatch, half_year_first, database_backstop):
    from unittest.mock import AsyncMock
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    api = client_a_admin
    w = _seed_weg(seed_data)
    imported_end, refused_end = ('2025-06-30', '2025-12-31') if half_year_first else ('2025-12-31', '2025-06-30')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': imported_end})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    response = await api.post(f'/api/weg-settlements/{report}/reserve-ledger/overrides', json={
        'component': 'OPENING', 'amount': '1000.00', 'reason': 'Synthetic first-period opening'})
    assert response.status_code == 201, response.text
    assert (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()['opening_balance'] == '1000.00'
    if database_backstop:
        monkeypatch.setattr(ReserveLedgerRepository, 'has_later_opening_import', AsyncMock(return_value=False))
    refused = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': refused_end})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_EXISTS'
    # An identical period is still valid for sibling and correction runs.
    sibling = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': imported_end})
    assert sibling.status_code == 201, sibling.text
    assert (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()['opening_balance'] == '1000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('evidence', ['ledger', 'payout', 'statement'])
async def test_populated_reserve_downgrade_refuses_without_losing_state(client_a_admin, seed_data, evidence):
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from tests.conftest import MIGRATOR_SYNC_URL, clear_disposable_source_context
    from tests.test_session_review_access import _chain_snapshot

    w = await reserve_world(client_a_admin, seed_data)
    if evidence == 'ledger':
        response = await client_a_admin.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'OPENING', 'amount': '1.00', 'reason': 'Retained synthetic opening'})
        assert response.status_code == 201, response.text
    elif evidence == 'payout':
        await payment(client_a_admin, w, '1.00', kind='RUECKLAGENENTNAHME', direction='OUT')
    else:
        sources = await reserve_evidence(client_a_admin, w)
        response = await client_a_admin.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'ADJUSTMENT', 'amount': '-1.00', 'reason': 'Retained statement evidence',
            **{key.removeprefix('reserve_'): value for key, value in sources.items()}})
        assert response.status_code == 201, response.text
        result = await finalize(client_a_admin, w)
        assert any(line['line_type'] == 'RESERVE_ADJUSTMENT' for line in result['lines'])
    path = Path(__file__).parents[1] / 'migrations/versions/0149_maintenance_reserve_ledger.py'
    spec = importlib.util.spec_from_file_location('reserve_migration', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as outer:
            # Isolate each refusal from evidence retained by earlier tests.
            if evidence in ('payout', 'statement'):
                connection.execute(text('TRUNCATE public.reserve_ledger_entry'))
            if evidence == 'statement':
                connection.execute(text('TRUNCATE public.payment CASCADE'))
                assert connection.scalar(text("""SELECT EXISTS(SELECT 1 FROM settlement_line l
                    JOIN settlement_run r ON r.id=l.settlement_run_id
                    WHERE r.id=CAST(:run AS uuid) AND r.status='finalized'
                      AND l.line_type='RESERVE_ADJUSTMENT')"""), {'run': w['run']})
            before = _chain_snapshot(connection)
            message = {'ledger': 'Retain reserve ledger evidence', 'payout': 'Retain reserve payout bookings',
                       'statement': 'Retain reserve statement evidence'}[evidence]
            with pytest.raises(DBAPIError, match=message):
                with connection.begin_nested(), Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()
            assert _chain_snapshot(connection) == before
            with connection.connection.cursor() as cursor:
                clear_disposable_source_context(cursor)
            with Operations.context(MigrationContext.configure(connection)):
                # The chain undoes 0206 before 0149: the reversal keys of 0206 depend on uq_reserve_payment_org, which 0149 drops.
                ScriptDirectory('migrations').get_revision('0206').module.downgrade()
                migration.downgrade()
            assert connection.scalar(text("SELECT to_regclass('public.reserve_ledger_entry')")) is None
            outer.rollback()
    finally:
        engine.dispose()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("correction_finalized", [False, True])
async def test_late_storno_and_hausgeld_keep_original_ratio_and_are_carried_once(client_a_admin, seed_data, clock, correction_finalized):
    # A Storno is late cash of the year of its booking day: 2025 is finalized on 01.02.2026, the payment reversed on 10.02.2026.
    api = client_a_admin
    clock(at('2026-01-10'))
    w = await reserve_world(api, seed_data)
    original = await payment(api, w, '100.00')
    clock(at('2026-02-01'))
    await finalize(api, w)
    clock(at('2026-02-10'))
    response = await api.post(f'/api/payments/{original}/reverse', json={'note': 'Late synthetic cancellation'})
    assert response.status_code == 201, response.text
    storno = response.json()['id']
    response = await api.post(f"/api/economic-plans/{w['plan']}/correction")
    assert response.status_code == 201, response.text
    if correction_finalized:
        correction = response.json()['id']
        values = {'planned_costs': [], 'reserve_contribution_total': '1200.00'}
        await attest_fixture(api, 'economic_plan', correction, values)
        assert (await api.post(f'/api/economic-plans/{correction}/finalize', json=values)).status_code == 200
    late = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', when='2025-12-31')
    values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
        for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
    for year, opening, late_total in [(2026, '100.00', '500.00'), (2027, '600.00', '0.00')]:
        clock(at(f'{year + 1}-02-01'))
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
        assert response.status_code == 201, response.text
        run = response.json()['id']
        ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
        assert ledger['opening_balance'] == opening
        assert ledger['late_cash_total'] == late_total
        assert ledger['closing_balance'] == '600.00'
        if year == 2026:
            cash = {row['payment_id']: row for row in ledger['entries'] if row.get('payment_id')}
            assert cash[storno]['amount'] == '-100.00' and cash[storno]['kind'] == 'LATE_CASH'
            assert cash[late]['amount'] == '600.00' and cash[late]['date'] == '2025-12-31'
        else:
            assert not [row for row in ledger['entries'] if row['kind'] == 'LATE_CASH']
        await attest_fixture(api, 'settlement', run, values)
        for action in ('compute', 'finalize'):
            response = await api.post(f'/api/weg-settlements/asset-reports/{run}/{action}', json=values)
            assert response.status_code == 200, response.text
            assert next(row['amount'] for row in response.json()['lines'] if row['line_type'] == 'RESERVE_CLOSING') == '600.00'
            if year == 2026:
                lines = response.json()['lines']
                assert next(row['sort_order'] for row in lines if row['line_type'] == 'RESERVE_OPENING') < next(
                    row['sort_order'] for row in lines if row['label'] == 'Nachträgliche Buchungen zum abgeschlossenen Jahr')
    assert (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()['closing_balance'] == '100.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_late_payout_can_be_funded_and_its_later_storno_keeps_the_evidence(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await finalize(api, w)
    response = await api.post('/api/meetings', json={'property_id': w['property'], 'meeting_date': '2025-01-15', 'meeting_type': 'ORDENTLICH'})
    assert response.status_code == 201, response.text
    meeting = response.json()['id']
    assert (await api.post(f'/api/meetings/{meeting}/hold')).status_code == 200
    response = await api.post('/api/meetings/resolutions', json={'meeting_id': meeting, 'wording': 'Fund synthetic late repair',
        'votes_yes': 2, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    assert response.status_code == 201, response.text
    response = await api.post(f"/api/meetings/resolutions/{response.json()['id']}/register")
    assert response.status_code == 201, response.text
    register = response.json()['id']
    cash = await payment(api, w, '10.00', kind='RUECKLAGENENTNAHME', direction='OUT', when='2025-12-31',
        evidence={'reserve_cost_entry_id': w['ce_garten'], 'reserve_register_entry_id': register})
    values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
        for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
    for year, late, closing in [(2026, '-10.00', '-10.00'), (2027, '10.00', '0.00')]:
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
        assert response.status_code == 201, response.text
        run = response.json()['id']
        path = f'/api/weg-settlements/{run}/reserve-ledger'
        if year == 2026:
            assert (await api.get(path)).json()['unlinked_payment_ids'] == []
            response = await api.post(path + '/overrides', json={'component': 'FUNDING', 'amount': '0.00',
                'reason': 'Synthetic late payout evidence', 'payment_id': cash,
                'cost_entry_id': w['ce_garten'], 'register_entry_id': register})
            assert response.status_code == 201, response.text
        ledger = (await api.get(path)).json()
        assert ledger['late_cash_total'] == late
        assert ledger['closing_balance'] == closing
        assert ledger['unlinked_payment_ids'] == []
        assert next(row['register_entry_id'] for row in ledger['entries'] if row['kind'] == 'LATE_CASH') == register
        await attest_fixture(api, 'settlement', run, values)
        response = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
        assert response.status_code == 200, response.text
        if year == 2026:
            response = await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Late payout cancelled'})
            assert response.status_code == 201, response.text


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_typed_reserve_totals_require_reason_and_persist_an_audited_delta(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    values = {**paid(w), 'reserve_opening_balance': '1000.00'}
    response = await api.post('/api/financial-input-coverage', json={'subject_kind': 'settlement', 'subject_id': w['run'],
        'values': values, 'confirmed_complete': True, 'reason': 'Reviewed records'})
    assert response.status_code == 422, response.text
    values['reserve_override_reason'] = 'Imported bank-confirmed opening'
    await attest_fixture(api, 'settlement', w['run'], values)
    unchanged = await api.post('/api/financial-input-coverage', json={'subject_kind': 'settlement',
        'subject_id': w['run'], 'values': values, 'confirmed_complete': True, 'reason': 'Reviewed records'})
    assert unchanged.status_code == 201, unchanged.text
    response = await api.post(f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert response.status_code == 200, response.text
    count = await migrator_session.scalar(text('SELECT count(*) FROM reserve_ledger_entry WHERE settlement_run_id=CAST(:id AS uuid)'), {'id': w['run']})
    assert count == 1
    audits = await migrator_session.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=CAST(:id AS uuid) AND action='reserve.override_added'"), {'id': w['run']})
    assert audits == 1


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_new_override_invalidates_coverage_and_cannot_be_edited(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await attest_fixture(api, 'settlement', w['run'], paid(w))
    evidence = {k.removeprefix('reserve_'): v for k, v in (await reserve_evidence(api, w)).items()}
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        **evidence, 'component': 'ADJUSTMENT', 'amount': '-1.00', 'reason': 'Bank fee correction'})
    assert response.status_code == 201, response.text
    assert (await api.post(f"/api/weg-settlements/{w['run']}/finalize", json=paid(w))).status_code == 422
    with pytest.raises(DBAPIError, match='append-only'):
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE reserve_ledger_entry SET reason='changed' WHERE id=CAST(:id AS uuid)"), response.json())
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert Decimal(ledger['closing_balance']) == Decimal('-1.00') and ledger['overdrawn']


@pytest.mark.asyncio
async def test_withdrawal_requires_cash_cost_and_registered_resolution(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    response = await api.post('/api/meetings', json={'property_id': w['property'], 'meeting_date': '2025-01-15', 'meeting_type': 'ORDENTLICH'})
    assert response.status_code == 201, response.text
    meeting = response.json()['id']
    assert (await api.post(f'/api/meetings/{meeting}/hold')).status_code == 200
    response = await api.post('/api/meetings/resolutions', json={'meeting_id': meeting, 'wording': 'Fund garden repairs from reserves',
        'votes_yes': 2, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    assert response.status_code == 201, response.text
    response = await api.post(f"/api/meetings/resolutions/{response.json()['id']}/register")
    assert response.status_code == 201, response.text
    register = response.json()['id']
    cost = (await api.get(f"/api/cost-entries/{w['ce_garten']}")).json()
    response = await api.post('/api/cost-entries', json={
        **{key: cost[key] for key in ('property_id', 'cost_category_id', 'invoice_date',
            'service_period_from', 'service_period_to', 'gross_amount', 'owner_distribution_key',
            'tenant_distribution_key', 'tenant_apportionable')}, 'document_number': 'RE-2025-Ä-42'})
    assert response.status_code == 201, response.text
    w['ce_garten'] = response.json()['id']
    response = await api.post(f"/api/cost-entries/{w['ce_garten']}/confirm")
    assert response.status_code == 200, response.text
    evidence = {'reserve_cost_entry_id': w['ce_garten'], 'reserve_register_entry_id': register}
    cash = await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    assert (await api.get(path)).json()['withdrawals_total'] == '1000.00'
    assert (await api.get(path)).json()['unlinked_payment_ids'] == []
    body = {'component': 'FUNDING', 'amount': '0.00', 'reason': 'Executed garden repair resolution',
            'payment_id': cash, 'cost_entry_id': w['ce_garten'], 'register_entry_id': register}
    response = await api.post(path + '/overrides', json=body)
    assert response.status_code == 201, response.text
    assert (await api.post(path + '/overrides', json=body)).status_code == 409
    ledger = (await api.get(path)).json()
    assert ledger['withdrawals_total'] == '1000.00'
    assert any(row.get('register_entry_id') == register for row in ledger['entries'])
    row = next(row for row in ledger['entries'] if row.get('register_entry_id') == register)
    assert row['cost_document_number'] == 'RE-2025-Ä-42'
    assert row['register_sequence_number'] == 1

    # Storno frees the funding limit for the corrected booking.
    response = await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Corrected payout'})
    assert response.status_code == 201, response.text
    replacement = await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    body['payment_id'] = replacement
    response = await api.post(path + '/overrides', json=body)
    assert response.status_code == 201, response.text
    assert (await api.get(path)).json()['withdrawals_total'] == '1000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_reversed_payout_retains_cash_and_evidence_without_blocking_finalization(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    cash = await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT')
    response = await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Payout cancelled before allocation'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert ledger['withdrawals_total'] == '0.00'
    assert ledger['unlinked_payment_ids'] == []
    assert len([row for row in ledger['entries'] if row['kind'] == 'WITHDRAWAL']) == 2
    await finalize(api, w)


@pytest.mark.asyncio
async def test_reserve_payout_refuses_rental_accounts_and_personal_counterparties(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    body = {'bank_account_id': w['bank_giro'], 'payment_type': 'RUECKLAGENENTNAHME',
            'amount': '10.00', 'value_date': '2025-02-01', 'direction': 'OUT'}
    assert (await api.post('/api/payments', json={**body, 'owner_profile_id': w['owner_a']})).status_code == 422
    assert (await api.post('/api/payments', json={**body, 'direction': 'IN'})).status_code == 422
    prop = await api.post('/api/properties', json={'name': 'Rental payout rejection', 'management_type': 'MIET'})
    assert prop.status_code == 201, prop.text
    bank = await api.post('/api/bank-accounts', json={'property_id': prop.json()['id'], 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Rental account'})
    assert bank.status_code == 201, bank.text
    assert (await api.post('/api/payments', json={**body, 'bank_account_id': bank.json()['id']})).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize('signed,amount', [('100.00', '5000.00'), ('100.00', '-250.00'), ('-100.00', '-5000.00'), ('-100.00', '250.00')])
async def test_service_rejects_unassigned_amount_before_writing(signed, amount):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.services.reserve_ledger_service import ReserveLedgerService

    service = ReserveLedgerService(None, 'org', 'actor')
    service.read = AsyncMock(return_value={'frozen': False, 'entries': [
        {'kind': 'UNASSIGNED', 'payment_id': 'cash', 'amount': signed},
    ]})
    service.repo.create = AsyncMock(side_effect=AssertionError('Invalid assignment reached persistence'))
    with pytest.raises(HTTPException) as refused:
        await service.add(SimpleNamespace(id='run', property_id='property', period_start=None, period_end=None), 'CONTRIBUTION',
                          Decimal(amount), 'Reviewed receipt', payment_id='cash')
    assert refused.value.status_code == 422
    assert refused.value.detail['code'] == 'RESERVE_ASSIGNMENT_EXCEEDS_PAYMENT'
    service.repo.create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('direction,amount', [('IN', '5000.00'), ('IN', '-250.00'), ('OUT', '-5000.00'), ('OUT', '250.00')])
async def test_unassigned_reserve_amount_cannot_exceed_or_reverse_payment(client_a_admin, seed_data, migrator_session, direction, amount):
    api = client_a_admin
    w = _seed_weg(seed_data)
    cash = await payment(api, w, '100.00', kind='HAUSGELD_VORSCHUSS', direction=direction, when='2025-08-05')
    # Remove the plan ratio: this is a cash assignment, not a general adjustment.
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-08-01', 'period_end': '2025-08-31'})
    assert response.status_code == 201, response.text
    path = f"/api/weg-settlements/{response.json()['id']}/reserve-ledger"
    before = (await api.get(path)).json()
    assert cash in before['unlinked_payment_ids']
    refused = await api.post(path + '/overrides', json={
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': amount, 'reason': 'Reviewed bank receipt'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_ASSIGNMENT_EXCEEDS_PAYMENT'
    assert (await api.get(path)).json() == before
    await migrator_session.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused_write:
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,payment_id,created_by)
                VALUES (:org,:property,:run,'2025-08-31','CONTRIBUTION',:amount,'Reviewed receipt',:payment,:actor)"""),
                {'org': seed_data['org_a_id'], 'property': w['property'], 'run': path.split('/')[3],
                 'amount': Decimal(amount), 'payment': cash, 'actor': seed_data['user_a_admin_id']})
    assert refused_write.value.orig.sqlstate == '23514'
    assert refused_write.value.orig.__cause__.constraint_name == 'reserve_assignment_amount'


@pytest.mark.asyncio
@pytest.mark.parametrize('direction,amount', [('IN', '0.00'), ('IN', '25.00'), ('IN', '100.00'), ('OUT', '-25.00'), ('OUT', '-100.00')])
async def test_unassigned_reserve_accepts_zero_partial_and_full_signed_payment(client_a_admin, seed_data, direction, amount):
    api = client_a_admin
    w = _seed_weg(seed_data)
    cash = await payment(api, w, '100.00', kind='HAUSGELD_VORSCHUSS', direction=direction, when='2025-08-05')
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    path = f"/api/weg-settlements/{report.json()['id']}/reserve-ledger"
    body = {'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': amount, 'reason': 'Reviewed bank receipt'}
    response = await api.post(path + '/overrides', json=body)
    assert response.status_code == 201, response.text
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == amount
    assert ledger['unlinked_payment_ids'] == []
    # One retained assignment per payment also bounds the aggregate across drafts.
    duplicate = await api.post(path + '/overrides', json=body)
    assert duplicate.status_code == 422
    assert duplicate.json()['detail']['code'] == 'RESERVE_ASSIGNMENT_REQUIRED'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_reserve_payer_without_cost_or_plan_lines_is_listed_with_notice(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '600.00')
    person = await api.post('/api/persons', json={'first_name': 'Synthetic', 'last_name': 'Reserve payer without unit'})
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    outsider = owner.json()['id']
    await payment(api, {**w, 'owner_a': outsider}, '500.00')
    # He paid in the period, so the statement lists him (Soll 0,00, no Hausgeld, no reserve credit without a Soll).
    result = await finalize(api, w, outsider)
    row = next(row for row in result['owner_results'] if row['owner_profile_id'] == outsider)
    assert (row['plan_soll'], row['paid'], row['account_balance']) == ('0.00', '0.00', '0.00')
    reserves = [line for line in result['lines'] if line['line_type'] == 'RESERVE_CONTRIBUTION' and line['addressee_owner_profile_id']]
    assert sum(Decimal(line['amount']) for line in reserves) == Decimal('1100.00')
    line = next(line for line in reserves if line['addressee_owner_profile_id'] == outsider)
    assert line['amount'] == '500.00'
    assert 'ohne Kosten- oder Planposition' in line['note']
    document = await api.get(f"/api/weg-settlements/{w['run']}/pdf")
    assert 'ohne Kosten- oder Planposition' in pdf_text(document.content)


def pdf_text(data):
    import io
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as document:
        return '\n'.join(page.extract_text() or '' for page in document.pages)


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['weg', 'asset'])
async def test_negative_reserve_is_explicitly_flagged_in_pdf(client_a_admin, seed_data, family):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if family == 'asset':
        report = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert report.status_code == 201, report.text
        w['run'] = report.json()['id']
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    response = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '-1000.00', 'reason': 'Imported opening overdraft'})
    assert response.status_code == 201, response.text
    if family == 'weg':
        await finalize(api, w)
        url = f"/api/weg-settlements/{w['run']}/pdf"
    else:
        values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
                  for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
        await attest_fixture(api, 'settlement', w['run'], values)
        response = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
        assert response.status_code == 200, response.text
        url = f"/api/weg-settlements/asset-reports/{w['run']}/pdf"
    document = await api.get(url)
    assert document.status_code == 200, document.text
    content = pdf_text(document.content)
    assert 'Die Rücklage ist überzogen.' in content
    assert '-1.000,00 EUR' in content
    if family == 'asset':
        assert 'Zuführungen' in content
        assert 'Erhaltungsrücklage' in content


@pytest.mark.asyncio
async def test_reserve_migration_roundtrip_below_oldest_affected_revision(migrator_session):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine
    from app.deployment import TARGET
    from tests.conftest import MIGRATOR_SYNC_URL, clear_disposable_source_context
    graph = ScriptDirectory('migrations')
    revisions = list(graph.iterate_revisions(TARGET, '0091'))
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
            with connection.connection.cursor() as cursor:
                clear_disposable_source_context(cursor)
            signatures = ['financial_computation_source_digest(uuid,uuid,uuid,boolean)',
                          'validate_accounting_binding_baseline(public.accounting_scope_binding)',
                          'organization_retention_catalog()',
                          'reserve_contribution_headroom(uuid,uuid,uuid)']
            def definitions():
                return {signature: connection.scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                    {'signature': signature}) for signature in signatures}
            before = definitions()
            with Operations.context(MigrationContext.configure(connection)):
                for revision in revisions:
                    from tests.migration_rehearsal import downgrade_rehearsal_revision
                    downgrade_rehearsal_revision(revision)
                    if revision.revision == '0149':
                        assert connection.scalar(text("SELECT to_regclass('reserve_ledger_entry')")) is None
                        assert connection.scalar(text("SELECT to_regprocedure('recheck_reserve_computations()')")) is None
                        assert 'RUECKLAGENENTNAHME' not in connection.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='payment'::regclass AND conname='ck_payment_ck_payment_type'"))
                        assert 'RESERVE_LATE_CASH' not in connection.scalar(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='settlement_line'::regclass AND conname='ck_settlement_line_ck_settlement_line_line_type'"))
                for revision in reversed(revisions):
                    revision.module.upgrade()
            assert definitions() == before
            transaction.rollback()
    finally:
        engine.dispose()




@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['both', 'cost', 'resolution'])
async def test_reserve_payout_requires_both_references_at_booking(client_a_admin, seed_data, migrator_session, missing):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
        'amount': '100.00', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME',
        **({} if missing == 'both' else {k: v for k, v in evidence.items() if ('cost' in k) != (missing == 'cost')})})
    assert draft.status_code == 201, draft.text
    path = f"/api/payments/{draft.json()['id']}"
    refused = await api.post(path + '/book')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'
    assert (await api.get(path)).json()['status'] == 'draft'
    with pytest.raises(DBAPIError) as database_refusal:
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE payment SET status='booked',booked_at=now(),booked_by=:actor,retention_until='2034-12-31' WHERE id=CAST(:id AS uuid)"),
                {'actor': seed_data['user_a_admin_id'], 'id': draft.json()['id']})
    assert database_refusal.value.orig.sqlstate == '23514'
    linked = await api.patch(path, json=evidence)
    assert linked.status_code == 200, linked.text
    assert (await api.post(path + '/book')).status_code == 200
    with pytest.raises(DBAPIError, match='GoBD'):
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE payment SET reserve_cost_entry_id=NULL WHERE id=CAST(:id AS uuid)"), {'id': draft.json()['id']})
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert ledger['unlinked_payment_ids'] == []
    assert ledger['withdrawals_total'] == '100.00'
    assert next(row for row in ledger['entries'] if row.get('payment_id') == draft.json()['id'])['register_entry_id'] == evidence['reserve_register_entry_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['both', 'cost', 'resolution'])
@pytest.mark.parametrize('component', ['WITHDRAWAL', 'ADJUSTMENT'])
async def test_typed_withdrawal_correction_requires_both_references(client_a_admin, seed_data, missing, component):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = {k.removeprefix('reserve_'): v for k, v in (await reserve_evidence(api, w)).items()}
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    body = {'component': component, 'amount': '-1200.00' if component == 'ADJUSTMENT' else '1200.00',
            'reason': 'Correct documented reserve movement'}
    partial = {} if missing == 'both' else {k: v for k, v in evidence.items() if ('cost' in k) != (missing == 'cost')}
    refused = await api.post(path, json={**body, **partial})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'
    accepted = await api.post(path, json={**body, **evidence})
    assert accepted.status_code == 201, accepted.text


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_opening_import_is_only_allowed_in_first_ledger_year(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    body = {'component': 'OPENING', 'amount': '1000.00', 'reason': 'Imported opening balance'}
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    assert (await api.post(path, json=body)).status_code == 201
    await finalize(api, w)
    run = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert run.status_code == 201, run.text
    refused = await api.post(f"/api/weg-settlements/{run.json()['id']}/reserve-ledger/overrides", json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_earlier_draft_blocks_opening_import_and_carry_equals_frozen_closing(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    run = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert run.status_code == 201, run.text
    path = f"/api/weg-settlements/{run.json()['id']}/reserve-ledger"
    for amount in ('5000.00', '7.00'):
        refused = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': amount,
            'reason': 'Must not import above an earlier draft'})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'
    await payment(api, w, '123.45')
    await finalize(api, w)
    frozen = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    carried = (await api.get(path)).json()
    assert carried['opening_balance'] == frozen['closing_balance'] == '123.45'
    assert carried['opening_source_run_id'] == w['run']


@pytest.mark.asyncio
async def test_first_draft_opening_accepts_audited_positive_and_negative_deltas(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    for amount in ('5000.00', '500.00', '-300.00'):
        response = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': amount,
            'reason': 'Audited opening import'})
        assert response.status_code == 201, response.text
    ledger = (await api.get(path)).json()
    assert ledger['opening_balance'] == '5200.00'
    assert sorted(Decimal(row['amount']) for row in ledger['entries'] if row.get('component') == 'OPENING') == [Decimal('-300'), Decimal('500'), Decimal('5000')]
    response = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '0.00', 'reason': 'No change'})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_AMOUNT_INVALID'


async def imported_reserve_draft(api, w, *, split=False):
    statement = ('Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck;Währung\n'
        '02.02.2025;03.02.2025;-1200,00;Gartenservice;;Reparatur;EUR\n').encode()
    response = await api.post(f"/api/bank-accounts/{w['bank_giro']}/imports", params={'dry_run': 'false'},
        files={'file': ('reserve.csv', statement, 'text/csv')})
    assert response.status_code == 200, response.text
    page = await api.get('/api/bank-transactions', params={'bank_account_id': w['bank_giro']})
    transaction = next(row for row in page.json()['items'] if row['amount'] == '-1200.00')
    line = {'payment_type': 'RUECKLAGENENTNAHME', 'amount': '600.00' if split else '1200.00', 'period_year': 2025, 'period_month': 2}
    assigned = await api.post(f"/api/bank-transactions/{transaction['id']}/assign", json={'lines': [line, line] if split else [line]})
    assert assigned.status_code == 200, assigned.text
    return transaction['id'], assigned.json()['payments'][0]['id']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('evidence_part', ['none', 'cost', 'register'])
async def test_legacy_import_release_deletes_draft_and_allows_retyping(client_a_admin, client_b_admin, seed_data, migrator_session, evidence_part):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    transaction, draft = await imported_reserve_draft(api, w)
    path = f'/api/payments/{draft}'
    if evidence_part != 'none':
        evidence = await reserve_evidence(api, w)
        response = await api.patch(path, json={key: value for key, value in evidence.items() if evidence_part in key})
        assert response.status_code == 200, response.text
    assert (await client_b_admin.delete(path)).status_code == 404
    response = await api.delete(path)
    assert response.status_code == 204, response.text
    audit = (await migrator_session.execute(text("SELECT payload_diff FROM audit_event WHERE entity_id=CAST(:id AS uuid) AND action='bank_transaction.released'"), {'id': transaction})).scalar_one()
    assert audit == {'payment_id': draft, 'previous_status': 'ZUGEORDNET'}
    await migrator_session.rollback()
    retained = await api.get(path)
    assert retained.status_code == 404, retained.text
    assert (await api.delete(path)).status_code == 404
    page = await api.get('/api/bank-transactions', params={'bank_account_id': w['bank_giro'], 'status': 'NEU'})
    assert next(row for row in page.json()['items'] if row['id'] == transaction)['status'] == 'NEU'
    response = await api.post(f'/api/bank-transactions/{transaction}/assign', json={'lines': [{
        'payment_type': 'RUECKLAGENANTEIL', 'owner_profile_id': w['owner_a'], 'amount': '1200.00', 'period_year': 2025, 'period_month': 2}]})
    assert response.status_code == 200, response.text
    assert response.json()['payments'][0]['status'] == 'booked'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['booked', 'evidenced', 'ledger', 'booking_stamp', 'split'])
async def test_imported_payout_release_refuses_bound_states(client_a_admin, seed_data, monkeypatch, state):
    from unittest.mock import AsyncMock
    from app.repositories.payment_repo import PaymentRepository
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    transaction, draft = await imported_reserve_draft(api, w, split=state == 'split')
    if state in ('booked', 'evidenced'):
        evidence = await reserve_evidence(api, w)
        response = await api.patch(f'/api/payments/{draft}', json=evidence)
        assert response.status_code == 200, response.text
        if state == 'booked':
            response = await api.post(f'/api/payments/{draft}/book')
            assert response.status_code == 200, response.text
    elif state == 'ledger':
        monkeypatch.setattr(PaymentRepository, 'has_reserve_entry', AsyncMock(return_value=True), raising=False)
    elif state == 'booking_stamp':
        original = PaymentRepository.get_by_id
        async def legacy_stamp(repo, payment_id):
            payment = await original(repo, payment_id)
            if payment is not None:
                from datetime import datetime, timezone
                payment.booked_at = datetime.now(timezone.utc)
            return payment
        monkeypatch.setattr(PaymentRepository, 'get_by_id', legacy_stamp)
    response = await api.delete(f'/api/payments/{draft}')
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'RESERVE_IMPORTED_DRAFT_BOUND'
    page = await api.get('/api/bank-transactions', params={'bank_account_id': w['bank_giro'], 'status': 'ZUGEORDNET'})
    assert next(row for row in page.json()['items'] if row['id'] == transaction)['status'] == 'ZUGEORDNET'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['release', 'without_reset', 'movement', 'ledger', 'booking_stamp', 'evidenced', 'booked', 'split'])
async def test_database_only_releases_unbooked_unbacked_import_without_ledger(client_a_admin, seed_data, migrator_session, case):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    transaction, draft = await imported_reserve_draft(api, w, split=case == 'split')
    if case in ('evidenced', 'booked'):
        evidence = await reserve_evidence(api, w)
        assert (await api.patch(f'/api/payments/{draft}', json=evidence)).status_code == 200
        if case == 'booked':
            assert (await api.post(f'/api/payments/{draft}/book')).status_code == 200
    await migrator_session.execute(text("SELECT set_config('app.current_user_id',:actor,true),set_config('app.current_org_id',:org,true)"),
        {'actor': str(seed_data['user_a_admin_id']), 'org': str(seed_data['org_a_id'])})
    if case == 'ledger':
        # Reproduce a historical draft-linked row; normal inserts already forbid it.
        await migrator_session.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER guard_reserve_ledger'))
        await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
            (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,payment_id,created_by)
            VALUES (:org,:property,:run,'2025-02-03','CONTRIBUTION',0,'Historical retained reference',:payment,:actor)"""),
            {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'], 'payment': draft, 'actor': seed_data['user_a_admin_id']})
        await migrator_session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
        await migrator_session.execute(text('ALTER TABLE reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
    if case == 'booking_stamp':
        await migrator_session.execute(text("UPDATE payment SET booked_at=now() WHERE id=CAST(:id AS uuid)"), {'id': draft})
    if case != 'without_reset':
        await migrator_session.execute(text("UPDATE bank_transaction SET status='NEU' WHERE id=CAST(:id AS uuid)"), {'id': transaction})
    statement = text("UPDATE payment SET cancelled_at=now()" + (",amount=1" if case == 'movement' else '') + " WHERE id=CAST(:id AS uuid)")
    if case == 'release':
        await migrator_session.execute(statement, {'id': draft})
        assert await migrator_session.scalar(text("SELECT cancelled_at IS NOT NULL FROM payment WHERE id=CAST(:id AS uuid)"), {'id': draft})
    else:
        with pytest.raises(DBAPIError):
            async with migrator_session.begin_nested():
                await migrator_session.execute(statement, {'id': draft})


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_opening_reattestation_records_only_the_difference_and_stays_first_year_only(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    async def attest(run, balance, reason='Opening reconciled against bank records'):
        return await api.post('/api/financial-input-coverage', json={'subject_kind': 'settlement',
            'subject_id': run, 'values': {**paid(w), 'reserve_opening_balance': balance, 'reserve_override_reason': reason},
            'confirmed_complete': True, 'reason': 'Complete synthetic records'})
    for balance, expected in [('5000.00', ['5000.00']), ('5500.00', ['5000.00', '500.00']),
                              ('5200.00', ['5000.00', '500.00', '-300.00'])]:
        response = await attest(w['run'], balance)
        assert response.status_code == 201, response.text
        ledger = (await api.get(path)).json()
        assert ledger['opening_balance'] == balance
        rows = [row for row in ledger['entries'] if row.get('component') == 'OPENING']
        assert sorted(Decimal(row['amount']) for row in rows) == sorted(map(Decimal, expected))
        assert all(row['reason'] == 'Opening reconciled against bank records' for row in rows)
    rows = (await migrator_session.execute(text("SELECT amount,created_by FROM reserve_ledger_entry WHERE settlement_run_id=CAST(:id AS uuid) ORDER BY created_at,id"), {'id': w['run']})).all()
    assert all(row.created_by == seed_data['user_a_admin_id'] for row in rows)
    assert await migrator_session.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=CAST(:id AS uuid) AND action='reserve.override_added'"), {'id': w['run']}) == 3
    refused = await attest(w['run'], '5300.00', '')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CORRECTION_REASON_REQUIRED'
    unchanged = await attest(w['run'], '5200.00')
    assert unchanged.status_code == 201, unchanged.text
    later_plan = await ownership_plan(api, w, 2026)
    later = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': later_plan,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert later.status_code == 201, later.text
    refused = await attest(later.json()['id'], '6000.00')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'
    await finalize(api, w)
    refused = await attest(w['run'], '6000.00')
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'
    refused = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '1.00', 'reason': 'Frozen'})
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['weg', 'asset'])
@pytest.mark.parametrize('database_backstop', [False, True])
async def test_imported_opening_blocks_creation_of_an_earlier_period(
        client_a_admin, seed_data, monkeypatch, kind, database_backstop):
    from unittest.mock import AsyncMock
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository

    api = client_a_admin
    w = _seed_weg(seed_data)
    plan = await _create_and_finalize_plan(api, w)
    later = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert later.status_code == 201, later.text
    response = await api.post(f"/api/weg-settlements/{later.json()['id']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '5000.00', 'reason': 'Audited first opening'})
    assert response.status_code == 201, response.text
    if database_backstop:
        monkeypatch.setattr(ReserveLedgerRepository, 'has_later_opening_import', AsyncMock(return_value=False), raising=False)
    body = {'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    if kind == 'weg':
        body['economic_plan_id'] = plan
    response = await api.post('/api/weg-settlements' + ('/asset-reports' if kind == 'asset' else ''), json=body)
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_EXISTS'
    assert (await api.get(f"/api/weg-settlements/{later.json()['id']}/reserve-ledger")).json()['opening_balance'] == '5000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_earliest_import_carries_exact_frozen_closing_through_later_years(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '700.00', 'reason': 'Audited earliest opening'})
    assert response.status_code == 201, response.text
    await payment(api, w, '123.45')
    await finalize(api, w)
    previous = w['run']
    values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
        for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
    for year in (2026, 2027):
        response = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
        assert response.status_code == 201, response.text
        run = response.json()['id']
        ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
        frozen = (await api.get(f'/api/weg-settlements/{previous}/reserve-ledger')).json()
        assert ledger['opening_balance'] == frozen['closing_balance'] == '823.45'
        assert ledger['opening_source_run_id'] == previous
        await attest_fixture(api, 'settlement', run, values)
        response = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
        assert response.status_code == 200, response.text
        previous = run


@pytest.mark.asyncio
@pytest.mark.parametrize('constraint,sqlstate,status,code', [
    ('reserve_opening_import_only', '23514', 422, 'RESERVE_OPENING_IMPORT_ONLY'),
    ('reserve_period_finalized', '23514', 409, 'RESERVE_PERIOD_FINALIZED'),
    ('reserve_ledger_entry_organization_id_payment_id_key', '23505', 409, 'RESERVE_PAYMENT_ALREADY_ASSIGNED'),
])
async def test_override_database_errors_keep_the_specific_reserve_code(monkeypatch, constraint, sqlstate, status, code):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from fastapi import HTTPException
    from sqlalchemy.exc import IntegrityError
    from app.api import weg_settlements as routes

    class DriverError(Exception):
        pass
    driver = DriverError()
    driver.sqlstate = sqlstate
    driver.__cause__ = DriverError()
    driver.__cause__.constraint_name = constraint
    service = SimpleNamespace(subject=AsyncMock(), add=AsyncMock(side_effect=IntegrityError(None, None, driver)))
    monkeypatch.setattr(routes, 'ReserveLedgerService', lambda *args: service)
    with pytest.raises(HTTPException) as refusal:
        await routes.reserve_override(uuid4(), routes.ReserveOverrideRequest(
            component='OPENING', amount='1.00', reason='Audited import'),
            SimpleNamespace(organization_id=uuid4(), user_id=uuid4()), None)
    assert refusal.value.status_code == status
    assert refusal.value.detail['code'] == code


@pytest.mark.asyncio
@pytest.mark.parametrize('constraint,status,code', [
    ('reserve_opening_import_only', 422, 'RESERVE_OPENING_IMPORT_ONLY'),
    ('reserve_period_finalized', 409, 'RESERVE_PERIOD_FINALIZED'),
])
async def test_attestation_maps_opening_database_refusals(monkeypatch, constraint, status, code):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from fastapi import HTTPException
    from app.api import financial_input_coverage as routes
    from app.services.financial_scope_service import FinancialScopeService
    class DriverError(Exception):
        sqlstate = '23514'
    driver = DriverError()
    driver.__cause__ = DriverError()
    driver.__cause__.constraint_name = constraint
    failure = DBAPIError(None, None, driver)
    subject = SimpleNamespace(id=uuid4(), run_type='WEG_JAHRESABRECHNUNG')
    monkeypatch.setattr(FinancialScopeService, 'lock_inputs', AsyncMock())
    monkeypatch.setattr(routes, 'SettlementRunRepository', lambda *args: SimpleNamespace(get_by_id_for_update=AsyncMock(return_value=subject)))
    monkeypatch.setattr(routes, 'FinancialInputPolicy', lambda *args: SimpleNamespace(attest=AsyncMock(side_effect=failure)))
    with pytest.raises(HTTPException) as refused:
        await routes.attest(routes.Attestation(subject_kind='settlement', subject_id=subject.id,
            values={'paid_advances': []}, confirmed_complete=True, reason='Reviewed inputs'),
            SimpleNamespace(organization_id=uuid4(), user_id=uuid4()), None)
    assert refused.value.status_code == status
    assert refused.value.detail['code'] == code


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_unchanged_opening_reattestation_refreshes_stale_cash_coverage(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    values = {**paid(w), 'reserve_opening_balance': '5000.00', 'reserve_override_reason': 'Reviewed opening'}
    first = await attest_fixture(api, 'settlement', w['run'], values)
    repeated = await attest_fixture(api, 'settlement', w['run'], values)
    assert repeated['id'] == first['id']
    await payment(api, w, '100.00')
    stale = await api.post(f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert stale.status_code == 422, stale.text
    assert stale.json()['detail']['blockers'][0]['code'] == 'coverage_stale'
    refreshed = await attest_fixture(api, 'settlement', w['run'], values)
    assert refreshed['revision'] == first['revision'] + 1
    computed = await api.post(f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert computed.status_code == 200, computed.text
    ledger = (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()
    assert [row['amount'] for row in ledger['entries'] if row.get('component') == 'OPENING'] == ['5000.00']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('sibling_type', ['WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'])
async def test_draft_with_finalized_sibling_accepts_unchanged_opening_and_non_reserve_attestation(
        client_a_admin, seed_data, sibling_type):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    body = {'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    route = '/api/weg-settlements'
    if sibling_type == 'WEG_JAHRESABRECHNUNG':
        body['economic_plan_id'] = w['plan']
    else:
        route += '/asset-reports'
    sibling = await api.post(route, json=body)
    assert sibling.status_code == 201, sibling.text
    sibling_id = sibling.json()['id']
    original_path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    imported = await api.post(original_path + '/overrides', json={
        'component': 'OPENING', 'amount': '5000.00', 'reason': 'Bank-confirmed initial balance'})
    assert imported.status_code == 201, imported.text
    await finalize(api, w)
    frozen = (await api.get(original_path)).json()
    if sibling_type == 'WEG_JAHRESABRECHNUNG':
        values = paid(w)
    else:
        accounts = (await api.get('/api/bank-accounts')).json()
        values = {'bank_balances': [{'bank_account_id': account['id'], 'account_type': account['account_type'],
            'label': account['label'], 'balance': '0.00'} for account in accounts if account['property_id'] == w['property']],
            'receivables': [], 'payables': []}
    for include_opening in (True, False):
        reviewed = {**values, **({'reserve_opening_balance': '5000.00',
            'reserve_override_reason': 'Unchanged bank-confirmed balance'} if include_opening else {})}
        first = await attest_fixture(api, 'settlement', sibling_id, reviewed)
        repeated = await attest_fixture(api, 'settlement', sibling_id, reviewed)
        assert first['id'] == repeated['id']
        computed = await api.post(f'{route}/{sibling_id}/compute', json=reviewed)
        assert computed.status_code == 200, computed.text
    refused = await api.post('/api/financial-input-coverage', json={
        'subject_kind': 'settlement', 'subject_id': sibling_id,
        'values': {**values, 'reserve_opening_balance': '5001.00', 'reserve_override_reason': 'Actual change'},
        'confirmed_complete': True, 'reason': 'Reviewed period', 'source_document_ids': []})
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'
    assert (await api.get(original_path)).json() == frozen


@pytest.mark.asyncio
async def test_same_day_ledger_entries_keep_creation_order_across_reads(client_a_admin, seed_data, monkeypatch):
    from datetime import datetime
    from uuid import UUID
    from app.services import reserve_ledger_service as module
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    entry_class = module.ReserveLedgerEntry
    identifiers = iter([UUID(int=3), UUID(int=2), UUID(int=1)])
    timestamps = iter([datetime(2025, 1, 1, hour) for hour in (1, 2, 2)])
    monkeypatch.setattr(module, 'ReserveLedgerEntry', lambda **values: entry_class(
        **values, id=next(identifiers), created_at=next(timestamps)))
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    for reason in ('First correction', 'Second correction', 'Same timestamp, lower ID'):
        response = await api.post(path + '/overrides', json={
            'component': 'OPENING', 'amount': '100.00', 'reason': reason})
        assert response.status_code == 201, response.text
    for _ in range(2):
        response = await api.get(path)
        assert response.status_code == 200, response.text
        assert [row['reason'] for row in response.json()['entries'] if row['kind'] == 'OVERRIDE'] == [
            'First correction', 'Same timestamp, lower ID', 'Second correction']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('database_backstop', [False, True])
async def test_correction_period_keeps_finalized_opening_but_accepts_evidenced_corrections(
        client_a_admin, seed_data, migrator_session, database_backstop):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    report = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    for run, amount in [(w['run'], '5000.00'), (report.json()['id'], '7000.00')]:
        response = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides',
            json={'component': 'OPENING', 'amount': amount, 'reason': 'Reviewed import'})
        assert response.status_code == 201, response.text
    await finalize(api, w)
    correction = await api.post(f"/api/settlements/{w['run']}/correction")
    assert correction.status_code == 201, correction.text
    run = correction.json()['id']
    path = f'/api/weg-settlements/{run}/reserve-ledger'
    assert (await api.get(path)).json()['opening_balance'] == '12000.00'
    if database_backstop:
        await migrator_session.execute(text("SELECT set_config('app.current_user_id',:actor,true),set_config('app.current_org_id',:org,true)"),
            {'actor': str(seed_data['user_a_admin_id']), 'org': str(seed_data['org_a_id'])})
        with pytest.raises(DBAPIError) as refused:
            async with migrator_session.begin_nested():
                await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by)
                    VALUES (:org,:property,:run,'2025-01-01','OPENING',100,'Frozen import',:actor)"""),
                    {'org': seed_data['org_a_id'], 'property': w['property'], 'run': run, 'actor': seed_data['user_a_admin_id']})
        assert refused.value.orig.__cause__.constraint_name == 'reserve_period_finalized'
        await migrator_session.rollback()
    else:
        refused = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '100.00', 'reason': 'Frozen import'})
        assert refused.status_code == 409, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'
    evidence = await reserve_evidence(api, w)
    for component in ('WITHDRAWAL', 'ADJUSTMENT'):
        response = await api.post(path + '/overrides', json={'component': component, 'amount': '1.00',
            'reason': 'Evidence-backed correction', **{key.removeprefix('reserve_'): value for key, value in evidence.items()}})
        assert response.status_code == 201, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('overlap', [False, True])
@pytest.mark.parametrize('database_backstop', [False, True])
async def test_opening_refuses_earlier_or_overlapping_period_on_both_input_paths(
        client_a_admin, seed_data, monkeypatch, overlap, database_backstop):
    from unittest.mock import AsyncMock
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    from tests.test_financial_input_policy import attest
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    report = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2025-01-01' if overlap else '2026-01-01',
        'period_end': '2025-06-30' if overlap else '2026-12-31'})
    assert report.status_code == 201, report.text
    if database_backstop:
        monkeypatch.setattr(ReserveLedgerRepository, 'has_earlier_ledger', AsyncMock(return_value=False))
        monkeypatch.setattr(ReserveLedgerRepository, 'has_overlapping_ledger', AsyncMock(return_value=False), raising=False)
    run = report.json()['id']
    body = {'component': 'OPENING', 'amount': '5000.00', 'reason': 'Conflicting import'}
    refused = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'
    values = {'bank_balances': [{'bank_account_id': w[key], 'account_type': kind, 'label': kind, 'balance': '0.00'}
        for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]],
        'receivables': [], 'payables': [], 'reserve_opening_balance': '5000.00', 'reserve_override_reason': 'Conflicting import'}
    refused = await attest(api, 'settlement', run, values)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('reserve_fields', [False, True])
async def test_finalized_attestation_uses_reserve_code_only_for_reserve_fields(client_a_admin, seed_data, reserve_fields):
    from tests.test_financial_input_policy import attest
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await finalize(api, w)
    values = {**paid(w), **({'reserve_opening_balance': '1.00'} if reserve_fields else {})}
    refused = await attest(api, 'settlement', w['run'], values)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == ({'code': 'RESERVE_PERIOD_FINALIZED',
        'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'} if reserve_fields
        else 'Die Datengrundlage kann nur für Entwürfe bestätigt werden. Bitte laden Sie die Seite neu.')


@pytest.mark.asyncio
async def test_direct_ledger_write_locks_its_cost_evidence(client_a_admin, seed_data, migrator_session, app_rw_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    # NO KEY UPDATE permits the FK's KEY SHARE lock, but blocks the guard's UPDATE lock.
    await migrator_session.execute(text('SELECT id FROM cost_entry WHERE id=:cost FOR NO KEY UPDATE'),
        {'cost': evidence['reserve_cost_entry_id']})
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    await app_rw_session.execute(text("SET LOCAL lock_timeout='200ms'"))
    with pytest.raises(DBAPIError) as blocked:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,cost_entry_id,register_entry_id,created_by)
                VALUES (:org,:property,:run,'2025-01-01','WITHDRAWAL',1,'Concurrent evidence',:cost,:register,:actor)"""),
                {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                 'cost': evidence['reserve_cost_entry_id'], 'register': evidence['reserve_register_entry_id'],
                 'actor': seed_data['user_a_admin_id']})
    assert blocked.value.orig.sqlstate == '55P03'


@pytest.mark.asyncio
@pytest.mark.parametrize('database_backstop', [False, True])
async def test_compatible_weg_scope_cannot_reimport_a_finalized_opening(
        migrator_session, app_rw_session, scope_seed, worker_tenant, monkeypatch, database_backstop):
    from uuid import uuid4
    from unittest.mock import AsyncMock
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    from app.services.reserve_ledger_service import ReserveLedgerService
    from tests.test_scope_grants import scope_fixture, bind
    from tests.financial_coverage_helpers import add_report_recipient

    session = migrator_session
    api, _ = worker_tenant
    ids = await scope_fixture(session, scope_seed)
    ids['next_scope'] = uuid4()
    await session.execute(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:next_scope,:org,:property,'WEG','Second whole-property scope','2025-01-01',true,'REVIEWED',:actor)"""), ids)
    for scope in (ids['scope'], ids['next_scope']):
        await session.execute(text("""INSERT INTO scope_grant
            (organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','confirm','approve','export'],:actor,'Reviewed report access')"""),
            {**ids, 'scope': scope})
    await bind(session, ids)
    await session.commit()
    await add_report_recipient(ids)
    body = {'property_id': str(ids['property']), 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    original = await api.post('/api/weg-settlements/asset-reports', json={**body, 'accounting_scope_id': str(ids['scope'])})
    assert original.status_code == 201, original.text
    run = original.json()['id']
    opening = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json={
        'component': 'OPENING', 'amount': '5000.00', 'reason': 'Reviewed first import'})
    assert opening.status_code == 201, opening.text
    values = {'bank_balances': [{'bank_account_id': str(ids['bank']), 'account_type': 'LAUFEND', 'label': 'Test', 'balance': '0.00'}],
        'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', run, values)
    finalized = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
    assert finalized.status_code == 200, finalized.text
    sibling = await api.post('/api/weg-settlements/asset-reports', json={**body, 'accounting_scope_id': str(ids['next_scope'])})
    assert sibling.status_code == 201, sibling.text
    if database_backstop:
        monkeypatch.setattr(ReserveLedgerRepository, 'has_finalized_opening_period', AsyncMock(return_value=False))
    else:
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(ids['org']), 'actor': str(ids['actor'])})
        ledger = ReserveLedgerService(app_rw_session, ids['org'], ids['actor'])
        subject = await ledger.subject(sibling.json()['id'], write=True)
        assert await ledger.repo.has_finalized_opening_period(subject) is True
        await app_rw_session.rollback()
    refused = await api.post(f"/api/weg-settlements/{sibling.json()['id']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '100.00', 'reason': 'Incompatible reimport'})
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'
    assert (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()['opening_balance'] == '5000.00'


@pytest.mark.asyncio
@pytest.mark.parametrize('import_first', [False, True])
@pytest.mark.parametrize('overlap', [False, True])
async def test_whole_property_weg_scopes_share_the_first_period_rule(migrator_session, scope_seed, monkeypatch, import_first, overlap):
    from uuid import uuid4
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.services.reserve_ledger_service import ReserveLedgerService
    from app.services.weg_settlement_service import WegSettlementService
    from tests.test_financial_scope_boundary import actor
    from tests.test_scope_grants import scope_fixture

    session = migrator_session
    ids = await scope_fixture(session, scope_seed)
    ids['next_scope'] = uuid4()
    await session.execute(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:next_scope,:org,:property,'WEG','Next reserve year','2025-01-01',true,'REVIEWED',:actor)"""), ids)
    await session.execute(text("""INSERT INTO scope_grant
        (organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:next_scope,:clerk,ARRAY['read','prepare'],:actor,'Prepare next reserve year')"""), ids)
    await actor(session, ids)
    service = WegSettlementService(session, ids['org'], ids['clerk'])
    if not import_first:
        await service.create_asset_report_draft(ids['property'], date(2025, 1, 1), date(2025, 12, 31), accounting_scope_id=ids['scope'])
    await session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
    later = await service.create_asset_report_draft(ids['property'], date(2025, 1, 1) if overlap else date(2026, 1, 1),
        date(2025, 6, 30) if overlap else date(2026, 12, 31), accounting_scope_id=ids['next_scope'])
    ledger = ReserveLedgerService(session, ids['org'], ids['clerk'])
    monkeypatch.setattr(ledger, 'read', AsyncMock(return_value={'frozen': False, 'entries': []}))
    if import_first:
        await ledger.add(later, 'OPENING', Decimal('5000'), 'Audited first import')
        await session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
    with pytest.raises(HTTPException) as refused:
        if import_first:
            await service.create_asset_report_draft(ids['property'], date(2025, 1, 1), date(2025, 12, 31), accounting_scope_id=ids['scope'])
        else:
            await ledger.add(later, 'OPENING', Decimal('5000'), 'Not the earliest WEG period')
    assert refused.value.status_code == 422
    assert refused.value.detail['code'] == ('RESERVE_OPENING_IMPORT_EXISTS' if import_first else 'RESERVE_OPENING_IMPORT_ONLY')
    await session.execute(text('RESET ROLE'))


@pytest.mark.asyncio
@pytest.mark.parametrize('component,amount', [('WITHDRAWAL', '1000000.00'),
                                            ('ADJUSTMENT', '-50000.00')])
async def test_typed_correction_cannot_exceed_confirmed_cost(client_a_admin, seed_data, component, amount):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = {k.removeprefix('reserve_'): v for k, v in (await reserve_evidence(api, w)).items()}
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': component, 'amount': amount, 'reason': 'Over cost amount', **evidence})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'


@pytest.mark.asyncio
@pytest.mark.parametrize('component', ['WITHDRAWAL'])
@pytest.mark.parametrize('amount', ['-999999.00', '0.00'])
async def test_typed_cash_correction_requires_positive_amount(client_a_admin, seed_data, component, amount):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = {k.removeprefix('reserve_'): v for k, v in (await reserve_evidence(api, w)).items()}
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': component, 'amount': amount, 'reason': 'Invalid sign', **evidence})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_AMOUNT_INVALID'


@pytest.mark.asyncio
@pytest.mark.parametrize('first', ['WITHDRAWAL', 'ADJUSTMENT', 'PAYOUT'])
async def test_corrections_share_the_remaining_cost_with_booked_payouts(client_a_admin, seed_data, first):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    payment_evidence = await reserve_evidence(api, w)
    evidence = {k.removeprefix('reserve_'): v for k, v in payment_evidence.items()}
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    if first == 'PAYOUT':
        await payment(api, w, '3000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=payment_evidence)
    else:
        response = await api.post(path, json={'component': first, 'amount': '-3000.00' if first == 'ADJUSTMENT' else '3000.00',
            'reason': 'Documented correction', **evidence})
        assert response.status_code == 201, response.text
    for amount, status in [('1200.00', 422), ('1000.00', 201), ('0.01', 422)]:
        response = await api.post(path, json={'component': 'WITHDRAWAL', 'amount': amount,
            'reason': 'Use remaining confirmed cost', **evidence})
        assert response.status_code == status, response.text
        if status == 422:
            assert response.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'


@pytest.mark.asyncio
async def test_booking_includes_typed_corrections_in_cost_cap(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'ADJUSTMENT', 'amount': '-3000.00', 'reason': 'Documented correction',
        **{k.removeprefix('reserve_'): v for k, v in evidence.items()}})
    assert response.status_code == 201, response.text
    draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
        'amount': '1200.00', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME', **evidence})
    assert draft.status_code == 201, draft.text
    response = await api.post(f"/api/payments/{draft.json()['id']}/book")
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'
    with pytest.raises(DBAPIError) as refusal:
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE payment SET status='booked',booked_at=now(),booked_by=:actor,retention_until='2034-12-31' WHERE id=CAST(:id AS uuid)"),
                {'actor': seed_data['user_a_admin_id'], 'id': draft.json()['id']})
    assert refusal.value.orig.__cause__.constraint_name == 'reserve_payout_evidence_required'


@pytest.mark.asyncio
@pytest.mark.parametrize('case,component,amount,constraint', [
    ('earlier_draft', 'OPENING', '5000.00', 'reserve_opening_import_only'),
    ('duplicate', 'OPENING', '-7.00', None),
    ('sign', 'OPENING', '0.00', 'reserve_amount_invalid'),
    ('sign', 'WITHDRAWAL', '-1.00', 'reserve_amount_invalid'),
    ('cap', 'ADJUSTMENT', '-50000.00', 'reserve_payout_evidence_required'),
    ('payout', 'WITHDRAWAL', '1200.00', 'reserve_payout_evidence_required'),
    ('correction', 'ADJUSTMENT', '-1200.00', 'reserve_payout_evidence_required'),
    ('valid', 'WITHDRAWAL', '1000.00', None),
])
async def test_database_mirrors_opening_and_correction_limits(client_a_admin, seed_data, migrator_session,
                                                           case, component, amount, constraint):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = {} if component == 'OPENING' else await reserve_evidence(api, w)
    run, entry_date = w['run'], '2025-01-01'
    if case == 'earlier_draft':
        response = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
            'period_start': '2026-01-01', 'period_end': '2026-12-31'})
        assert response.status_code == 201, response.text
        run, entry_date = response.json()['id'], '2026-01-01'
    elif case in ('duplicate', 'correction'):
        response = await api.post(f"/api/weg-settlements/{run}/reserve-ledger/overrides", json={
            'component': 'OPENING' if case == 'duplicate' else 'WITHDRAWAL', 'amount': '3000.00',
            'reason': 'Retained first entry', **{k.removeprefix('reserve_'): v for k, v in evidence.items()}})
        assert response.status_code == 201, response.text
    elif case == 'payout':
        await payment(api, w, '3000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    await migrator_session.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
        {'actor': str(seed_data['user_a_admin_id'])})
    await migrator_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
        {'org': str(seed_data['org_a_id'])})
    async def insert():
        await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,cost_entry_id,register_entry_id,created_by)
                VALUES (:org,:property,:run,CAST(:date AS date),:component,:amount,'Database boundary',:cost,:register,:actor)"""),
                {'org': seed_data['org_a_id'], 'property': w['property'], 'run': run, 'date': date.fromisoformat(entry_date),
                 'component': component, 'amount': Decimal(amount), 'actor': seed_data['user_a_admin_id'],
                 'cost': evidence.get('reserve_cost_entry_id'), 'register': evidence.get('reserve_register_entry_id')})
    if constraint is None:
        await insert()
        return
    message = 'Active reserve withdrawals exceed confirmed cost amount' if case in ('cap', 'payout', 'correction') else None
    with pytest.raises(DBAPIError, match=message) as refusal:
        async with migrator_session.begin_nested():
            await insert()
    assert refusal.value.orig.__cause__.constraint_name == constraint


@pytest.mark.asyncio
async def test_evidence_picker_register_exposes_resolution_results(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    response = await api.get(f"/api/meetings/register/{w['property']}")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json() if row['id'] == evidence['reserve_register_entry_id'])
    assert row['result'] == 'ANGENOMMEN'


@pytest.mark.asyncio
async def test_typed_withdrawal_target_without_evidence_is_refused(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    response = await api.post('/api/financial-input-coverage', json={'subject_kind': 'settlement', 'subject_id': w['run'],
        'values': {**paid(w), 'reserve_withdrawals_total': '1200.00', 'reserve_override_reason': 'Unsupported manual target'},
        'confirmed_complete': True, 'reason': 'Reviewed records'})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_DERIVED_TOTAL_READ_ONLY'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_compute_keeps_its_guard_for_historical_unbacked_payouts(client_a_admin, seed_data, monkeypatch):
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '100.00', kind='RUECKLAGENENTNAHME', direction='OUT')
    original = ReserveLedgerRepository.payments
    async def historical_payments(self, run, start=None):
        rows = await original(self, run, start)
        for row in rows:
            if row.payment_type == 'RUECKLAGENENTNAHME':
                # Model a retained pre-gate booking without mutating its stored original.
                row.__dict__['reserve_cost_entry_id'] = None
                row.__dict__['reserve_register_entry_id'] = None
        return rows
    monkeypatch.setattr(ReserveLedgerRepository, 'payments', historical_payments)
    await attest_fixture(api, 'settlement', w['run'], paid(w))
    refused = await api.post(f"/api/weg-settlements/{w['run']}/compute", json=paid(w))
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['reserve_cost_entry_id', 'reserve_register_entry_id'])
async def test_payout_draft_foreign_and_unknown_evidence_are_indistinguishable(client_a_admin, client_b_admin, seed_data, field):
    import uuid
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    foreign_property = await client_b_admin.post('/api/properties', json={'name': 'Foreign evidence', 'management_type': 'WEG'})
    assert foreign_property.status_code == 201, foreign_property.text
    category = (await client_b_admin.get('/api/cost-categories')).json()[0]
    foreign_cost = await client_b_admin.post('/api/cost-entries', json={
        'property_id': foreign_property.json()['id'], 'cost_category_id': category['id'],
        'invoice_date': '2025-01-15', 'service_period_from': '2025-01-01', 'service_period_to': '2025-12-31',
        'gross_amount': '100.00', 'tenant_apportionable': 'UMLAGEFAEHIG'})
    assert foreign_cost.status_code == 201, foreign_cost.text
    evidence = await reserve_evidence(client_b_admin, {'property': foreign_property.json()['id'], 'ce_garten': foreign_cost.json()['id']})
    responses = []
    for identifier in (evidence[field], uuid.uuid4()):
        response = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
            'amount': '100.00', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME', field: str(identifier)})
        assert response.status_code == 404, response.text
        responses.append(response.json())
    assert responses[0] == responses[1]


@pytest.mark.asyncio
async def test_booking_limits_total_active_payouts_to_confirmed_cost(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    original = await payment(api, w, '3000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
        'amount': '1200.00', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME', **evidence})
    assert draft.status_code == 201, draft.text
    path = f"/api/payments/{draft.json()['id']}"
    refused = await api.post(path + '/book')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'
    assert (await api.post(f'/api/payments/{original}/reverse')).status_code == 201
    accepted = await api.post(path + '/book')
    assert accepted.status_code == 200, accepted.text


@pytest.mark.asyncio
@pytest.mark.parametrize('corrected_gross,amount,status', [
    (None, '4000.00', 422), ('9000.00', '4000.00', 200), ('3000.00', '0.01', 422),
])
async def test_cost_correction_chain_keeps_payout_cap_and_frozen_references(
        client_a_admin, seed_data, corrected_gross, amount, status):
    api = client_a_admin
    w = await reserve_world(api, seed_data, paid=False)
    evidence = await reserve_evidence(api, w)
    original = await payment(api, w, '4000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    before = (await api.get(f'/api/payments/{original}')).json()
    changes = {'document_number': 'RE-2025-corrected'}
    if corrected_gross:
        changes['gross_amount'] = corrected_gross
    response = await api.post(f"/api/cost-entries/{w['ce_garten']}/correction", json=changes)
    assert response.status_code == 201, response.text
    current = response.json()['id']
    assert (await api.post(f'/api/cost-entries/{current}/confirm')).status_code == 200
    assert (await api.get(f"/api/cost-entries/{w['ce_garten']}")).json()['superseded_by_id'] == current
    assert (await api.get(f'/api/payments/{original}')).json() == before
    assert before['status'] == 'booked'
    assert before['reserve_cost_entry_id'] == w['ce_garten']
    draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
        'amount': amount, 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME',
        **evidence, 'reserve_cost_entry_id': current})
    assert draft.status_code == 201, draft.text
    response = await api.post(f"/api/payments/{draft.json()['id']}/book")
    assert response.status_code == status, response.text
    if status == 422:
        assert response.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'


@pytest.mark.asyncio
async def test_funded_amount_follows_predecessors_and_successors_in_cost_chain(client_a_admin, seed_data, app_rw_session):
    from uuid import UUID
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository

    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    original = await payment(api, w, '3000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    ids = [w['ce_garten']]
    for gross in ('5000.00', '9000.00'):
        response = await api.post(f'/api/cost-entries/{ids[-1]}/correction', json={'gross_amount': gross})
        assert response.status_code == 201, response.text
        ids.append(response.json()['id'])
        assert (await api.post(f'/api/cost-entries/{ids[-1]}/confirm')).status_code == 200
        if gross == '5000.00':
            response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
                'component': 'ADJUSTMENT', 'amount': '-1000.00', 'reason': 'Documented additional funding',
                'cost_entry_id': ids[-1], 'register_entry_id': evidence['reserve_register_entry_id']})
            assert response.status_code == 201, response.text
    await app_rw_session.execute(text("SELECT set_config('app.current_user_id',:actor,true), set_config('app.current_org_id',:org,true)"),
        {'actor': str(seed_data['user_a_admin_id']), 'org': str(seed_data['org_a_id'])})
    repo = ReserveLedgerRepository(app_rw_session, seed_data['org_a_id'])
    for cost in ids:
        assert await repo.funded_amount(UUID(cost)) == Decimal('4000.00')
        assert await repo.funded_amount(UUID(cost), UUID(original)) == Decimal('1000.00')


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['payout', 'ledger'])
async def test_database_guards_keep_cost_chain_cap(client_a_admin, seed_data, migrator_session, boundary):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    evidence = await reserve_evidence(api, w)
    await payment(api, w, '4000.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    response = await api.post(f"/api/cost-entries/{w['ce_garten']}/correction", json={'document_number': 'RE-corrected'})
    assert response.status_code == 201, response.text
    current = response.json()['id']
    assert (await api.post(f'/api/cost-entries/{current}/confirm')).status_code == 200
    values = {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'],
              'property': w['property'], 'run': w['run'], 'cost': current,
              'register': evidence['reserve_register_entry_id']}
    if boundary == 'payout':
        draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
            'amount': '4000.00', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME',
            **evidence, 'reserve_cost_entry_id': current})
        assert draft.status_code == 201, draft.text
        values['payment'] = draft.json()['id']
    await migrator_session.execute(text("SELECT set_config('app.current_user_id',:actor,true), set_config('app.current_org_id',:org,true)"),
        {'actor': str(values['actor']), 'org': str(values['org'])})
    with pytest.raises(DBAPIError) as refusal:
        async with migrator_session.begin_nested():
            if boundary == 'payout':
                await migrator_session.execute(text("""UPDATE payment SET status='booked',booked_at=now(),
                    booked_by=:actor,retention_until='2034-12-31' WHERE id=CAST(:payment AS uuid)"""), values)
            else:
                await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,cost_entry_id,register_entry_id,created_by)
                    VALUES (:org,:property,:run,'2025-02-01','WITHDRAWAL',4000,'Cost correction chain',:cost,:register,:actor)"""), values)
    assert refusal.value.orig.__cause__.constraint_name == 'reserve_payout_evidence_required'


async def unit_correction_world(api, seed):
    w = _seed_weg(seed)
    w['cash'] = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    w['run'] = report.json()['id']
    assigned = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'CONTRIBUTION', 'payment_id': w['cash'], 'amount': '100.00', 'reason': 'Partial cash assignment'})
    assert assigned.status_code == 201, assigned.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    return w


@pytest.mark.asyncio
async def test_unit_contribution_corrections_consume_only_remaining_booked_headroom(client_a_admin, seed_data):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    body = {'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '300.00', 'reason': 'Reconcile booked unit reserve share'}
    first = await api.post(path + '/overrides', json=body)
    assert first.status_code == 201, first.text
    ledger = (await api.get(path)).json()
    row = next(row for row in ledger['entries'] if row.get('id') == first.json()['id'])
    assert row['unit_id'] == w['u1'] and row['unit_number'] == '1'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '200.00'
    refused = await api.post(path + '/overrides', json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert refused.json()['detail']['message'] == 'Sie können dieser Einheit noch höchstens 200,00 € als Zuführung zuordnen.'
    final = await api.post(path + '/overrides', json={**body, 'amount': '200.00'})
    assert final.status_code == 201, final.text
    assert (await api.get(path)).json()['contributions_total'] == '600.00'


@pytest.mark.asyncio
@pytest.mark.parametrize('paid,adjusted,requested,allowed', [
    ('0.00', None, '1.00', '0,00'), ('1200.00', '200.00', '1000.01', '1.000,00'),
])
async def test_positive_adjustment_cannot_exceed_active_withdrawals(
        client_a_admin, seed_data, app_rw_session, paid, adjusted, requested, allowed):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    evidence = {k.removeprefix('reserve_'): v for k, v in sources.items()}
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    if Decimal(paid):
        await payment(api, w, paid, kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    if adjusted:
        accepted = await api.post(path + '/overrides', json={
            'component': 'ADJUSTMENT', 'amount': adjusted, 'reason': 'Reduce evidenced withdrawal', **evidence})
        assert accepted.status_code == 201, accepted.text
    before = (await api.get(path)).json()
    refused = await api.post(path + '/overrides', json={
        'component': 'ADJUSTMENT', 'amount': requested, 'reason': 'Cannot create free contributions', **evidence})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS',
        'message': f'Sie können die Entnahmen dieses Kostenbelegs noch um höchstens {allowed} € vermindern.'}
    assert (await api.get(path)).json() == before
    await app_rw_session.execute(text("SELECT set_config('app.current_user_id',:actor,true), set_config('app.current_org_id',:org,true)"),
        {'actor': str(seed_data['user_a_admin_id']), 'org': str(seed_data['org_a_id'])})
    with pytest.raises(DBAPIError) as refusal:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,cost_entry_id,register_entry_id,created_by)
                VALUES (:org,:property,:run,'2025-02-01','ADJUSTMENT',:amount,'Direct correction',:cost,:register,:actor)"""),
                {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                 'amount': Decimal(requested), 'cost': evidence['cost_entry_id'],
                 'register': evidence['register_entry_id'], 'actor': seed_data['user_a_admin_id']})
    assert refusal.value.orig.sqlstate == '23514'
    assert refusal.value.orig.__cause__.constraint_name == 'reserve_adjustment_exceeds_withdrawals'


@pytest.mark.asyncio
async def test_adjustment_net_withdrawals_follow_the_receipt_correction_chain(client_a_admin, seed_data, app_rw_session):
    from uuid import UUID
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    await payment(api, w, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    corrected = await api.post(f"/api/cost-entries/{w['ce_garten']}/correction", json={'document_number': 'RE-corrected'})
    assert corrected.status_code == 201, corrected.text
    current = corrected.json()['id']
    assert (await api.post(f'/api/cost-entries/{current}/confirm')).status_code == 200
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    for component, amount in [('WITHDRAWAL', '100.00'), ('ADJUSTMENT', '-50.00'), ('ADJUSTMENT', '200.00')]:
        accepted = await api.post(path, json={'component': component, 'amount': amount, 'reason': 'Receipt chain correction',
            'cost_entry_id': current, 'register_entry_id': sources['reserve_register_entry_id']})
        assert accepted.status_code == 201, accepted.text
    await app_rw_session.execute(text("SELECT set_config('app.current_user_id',:actor,true), set_config('app.current_org_id',:org,true)"),
        {'actor': str(seed_data['user_a_admin_id']), 'org': str(seed_data['org_a_id'])})
    repo = ReserveLedgerRepository(app_rw_session, seed_data['org_a_id'])
    for receipt in (w['ce_garten'], current):
        assert await repo.funded_amount(UUID(receipt)) == Decimal('1150.00')
    refused = await api.post(path, json={'component': 'ADJUSTMENT', 'amount': '1150.01', 'reason': 'One cent too much',
        'cost_entry_id': current, 'register_entry_id': sources['reserve_register_entry_id']})
    assert refused.status_code == 422, refused.text
    accepted = await api.post(path, json={'component': 'ADJUSTMENT', 'amount': '1150.00', 'reason': 'Reduce net withdrawals to zero',
        'cost_entry_id': current, 'register_entry_id': sources['reserve_register_entry_id']})
    assert accepted.status_code == 201, accepted.text


@pytest.mark.asyncio
async def test_positive_adjustment_can_reduce_a_receipt_whose_corrected_gross_is_lower(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data, paid=False)
    sources = await reserve_evidence(api, w)
    await payment(api, w, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    corrected = await api.post(f"/api/cost-entries/{w['ce_garten']}/correction", json={'gross_amount': '500.00'})
    assert corrected.status_code == 201, corrected.text
    current = corrected.json()['id']
    assert (await api.post(f'/api/cost-entries/{current}/confirm')).status_code == 200
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'ADJUSTMENT', 'amount': '200.00', 'reason': 'Reduce retained withdrawal',
        'cost_entry_id': current, 'register_entry_id': sources['reserve_register_entry_id']})
    assert response.status_code == 201, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['service', 'trigger'])
async def test_storno_cannot_make_receipt_net_withdrawals_negative_after_adjustment(client_a_admin, seed_data, migrator_session, monkeypatch, boundary):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    cash = await payment(api, w, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'ADJUSTMENT', 'amount': '200.00', 'reason': 'Reduce withdrawal',
        **{k.removeprefix('reserve_'): v for k, v in sources.items()}})
    assert response.status_code == 201, response.text
    if boundary == 'trigger':
        from unittest.mock import AsyncMock
        from app.services.reserve_ledger_service import ReserveLedgerService
        monkeypatch.setattr(ReserveLedgerService, 'require_payout_reversal', AsyncMock())
    refused = await api.post(f'/api/payments/{cash}/reverse')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS'
    assert refused.json()['detail']['message'] == (
        'Der Storno ist nicht möglich: Die positiven Korrekturen des Belegs (200,00 €) '
        'übersteigen die verbleibenden Entnahmen. Bitte gleichen Sie die Korrekturen zuerst aus.')
    original = await api.get(f'/api/payments/{cash}')
    assert original.status_code == 200, original.text
    assert original.json()['reversed_by_id'] is None
    with pytest.raises(DBAPIError) as refusal:
        async with migrator_session.begin_nested():
            await migrator_session.execute(text('UPDATE payment SET reversed_by_id=id WHERE id=CAST(:id AS uuid)'), {'id': cash})
    assert refusal.value.orig.sqlstate == '23514'
    assert refusal.value.orig.__cause__.constraint_name == 'reserve_adjustment_exceeds_withdrawals'


@pytest.mark.asyncio
@pytest.mark.parametrize('component', ['WITHDRAWAL', 'ADJUSTMENT', 'PAYOUT'])
async def test_withdrawal_cap_message_names_the_remaining_cost(client_a_admin, seed_data, component):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    await payment(api, w, '3700.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    if component == 'PAYOUT':
        draft = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'], 'direction': 'OUT',
            'amount': '300.01', 'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME', **sources})
        assert draft.status_code == 201, draft.text
        refused = await api.post(f"/api/payments/{draft.json()['id']}/book")
    else:
        refused = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': component, 'amount': '-300.01' if component == 'ADJUSTMENT' else '300.01',
            'reason': 'Exceeds remaining receipt cap', **{k.removeprefix('reserve_'): v for k, v in sources.items()}})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['message'] == 'Sie können diesem Kostenbeleg noch höchstens 300,00 € als Rücklagenentnahme zuordnen.'


@pytest.mark.asyncio
async def test_funding_cap_refusal_message_uses_the_shared_remaining_receipt_amount(client_a_admin, seed_data, monkeypatch):
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    cash = await payment(api, w, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    original = ReserveLedgerRepository.funding_sources
    async def legacy_sources(self, *args):
        payment, cost, register = await original(self, *args)
        # Model the retained legacy payout, without changing its stored evidence.
        payment.__dict__['reserve_cost_entry_id'] = None
        payment.__dict__['reserve_register_entry_id'] = None
        cost.__dict__['gross_amount'] = Decimal('1000.00')
        return payment, cost, register
    monkeypatch.setattr(ReserveLedgerRepository, 'funding_sources', legacy_sources)
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'FUNDING', 'amount': '0.00', 'reason': 'Link retained payout', 'payment_id': cash,
        **{k.removeprefix('reserve_'): v for k, v in sources.items()}})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['message'] == 'Sie können diesem Kostenbeleg noch höchstens 1.000,00 € als Rücklagenentnahme zuordnen.'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['', '/asset-reports'])
async def test_correction_draft_retains_superseded_engine_version_until_computed(client_a_admin, seed_data, family, monkeypatch):
    from app.services import weg_settlement_service
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if family:
        created = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
            'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert created.status_code == 201, created.text
        w['run'] = created.json()['id']
        values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
            for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
    else:
        values = paid(w)
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.1.0')
    await attest_fixture(api, 'settlement', w['run'], values)
    original = await api.post(f"/api/weg-settlements{family}/{w['run']}/finalize", json=values)
    assert original.status_code == 200, original.text
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.2.0')
    corrected = await api.post(f"/api/settlements/{w['run']}/correction")
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()['engine_version'] == original.json()['engine_version'] == 'm4.1.0'
    current = corrected.json()['id']
    await attest_fixture(api, 'settlement', current, values)
    computed = await api.post(f'/api/weg-settlements{family}/{current}/compute', json=values)
    assert computed.status_code == 200, computed.text
    assert computed.json()['engine_version'] == 'm4.2.0'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['', '/asset-reports'])
async def test_correction_invalidates_stored_draft_computation_before_refetch(client_a_admin, seed_data, family):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if family:
        created = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
            'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        w['run'] = created.json()['id']
        values = {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
            for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]], 'receivables': [], 'payables': []}
    else:
        values = paid(w)
    await attest_fixture(api, 'settlement', w['run'], values)
    computed = await api.post(f"/api/weg-settlements{family}/{w['run']}/compute", json=values)
    assert computed.status_code == 200 and computed.json()['lines'], computed.text
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'amount': '500.00', 'reason': 'Correct after computing'})
    assert response.status_code == 201, response.text
    refreshed = (await api.get(f"/api/weg-settlements/{w['run']}")).json()
    assert refreshed['lines'] == []
    assert refreshed['total_cost'] is None and refreshed['balance'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('receipt', [False, True])
async def test_hausgeld_refunds_do_not_create_unit_contribution_headroom(client_a_admin, seed_data, receipt):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if receipt:
        await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == ('0.00' if receipt else '-600.00')
    refused = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '600.00', 'reason': 'Refunds cannot fund a unit correction'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'


@pytest.mark.asyncio
@pytest.mark.parametrize('receipt', [False, True])
async def test_database_refuses_unit_contribution_headroom_from_hausgeld_refunds(client_a_admin, seed_data, app_rw_session, receipt):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if receipt:
        await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',600,'Refund cap',:actor,:unit)"""),
                {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                 'actor': seed_data['user_a_admin_id'], 'unit': w['u1']})
    assert refused.value.orig.sqlstate == '23514'
    assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_exceeds_booked'
    assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
        {'org': seed_data['org_a_id'], 'run': w['run'], 'unit': w['u1']}) == Decimal('0.00')


@pytest.mark.asyncio
async def test_refunded_partial_hausgeld_assignment_cannot_fund_a_unit_correction(client_a_admin, seed_data):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    before = (await api.get(path)).json()
    assert next(u for u in before['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '500.00'
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == '-500.00'
    refused = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '1.00', 'reason': 'A refunded partial assignment leaves no backing'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'


@pytest.mark.asyncio
async def test_matching_hausgeld_refund_keeps_an_accepted_unit_contribution_correction_backed(client_a_admin, seed_data):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    accepted = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '500.00', 'reason': 'Remaining booked reserve share'})
    assert accepted.status_code == 201, accepted.text
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == '0.00'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    finalized = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()['status'] == 'finalized'


@pytest.mark.asyncio
async def test_refund_storno_restores_backing_for_an_accepted_unit_contribution_correction(client_a_admin, seed_data):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    accepted = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '500.00', 'reason': 'Remaining booked reserve share'})
    assert accepted.status_code == 201, accepted.text
    refund = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == '0.00'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'
    reversed_refund = await api.post(f'/api/payments/{refund}/reverse', json={'note': 'Refund was not made'})
    assert reversed_refund.status_code == 201, reversed_refund.text
    restored = (await api.get(path)).json()
    assert restored['contributions_total'] == '600.00'
    assert next(row for row in restored['entries'] if row.get('id') == accepted.json()['id'])['amount'] == '500.00'
    assert next(u for u in restored['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '1300.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    finalized = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()['status'] == 'finalized'


@pytest.mark.asyncio
@pytest.mark.parametrize('correction,remaining', [('300.00', '200.00'), ('500.00', '0.00')])
async def test_later_direct_reserve_contribution_preserves_hausgeld_headroom_and_finalization(client_a_admin, seed_data, correction, remaining):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    accepted = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': correction, 'reason': 'Remaining booked reserve share'})
    assert accepted.status_code == 201, accepted.text
    before = (await api.get(path)).json()
    assert next(u for u in before['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == remaining
    direct = await payment(api, w, '200.00')
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == format(Decimal('300.00') + Decimal(correction), '.2f')
    assert next(row for row in ledger['entries'] if row.get('payment_id') == direct)['amount'] == '200.00'
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '1500.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    finalized = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()['status'] == 'finalized'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == remaining


@pytest.mark.asyncio
@pytest.mark.parametrize('amount,reason,code', [
    ('500.01', 'Above booked amount', 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'),
    ('0.00', 'Zero correction', 'RESERVE_AMOUNT_INVALID'),
    ('-1.00', 'Negative correction', 'RESERVE_AMOUNT_INVALID'),
    ('1.00', ' ', 'RESERVE_CORRECTION_REASON_REQUIRED'),
])
async def test_unit_contribution_correction_rejects_invalid_inputs(client_a_admin, seed_data, amount, reason, code):
    w = await unit_correction_world(client_a_admin, seed_data)
    response = await client_a_admin.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': amount, 'reason': reason})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == code


@pytest.mark.asyncio
async def test_unit_contribution_correction_hides_other_properties_and_organizations(client_a_admin, client_b_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    other = _seed_weg(seed_data)
    body = {'component': 'CONTRIBUTION', 'unit_id': other['u1'], 'amount': '1.00', 'reason': 'Foreign unit'}
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    assert (await api.post(path, json=body)).status_code == 404
    body['unit_id'] = w['u1']
    assert (await client_b_admin.post(path, json=body)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize('evidenced', [False, True])
async def test_free_and_evidenced_contribution_corrections_are_refused(client_a_admin, seed_data, evidenced):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    body = {'component': 'CONTRIBUTION', 'amount': '1.00', 'reason': 'No unit reference'}
    if evidenced:
        body.update({k.removeprefix('reserve_'): v for k, v in (await reserve_evidence(api, w)).items()})
    refused = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_UNIT_REQUIRED'


@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['weg', 'asset_report'])
@pytest.mark.parametrize('field', ['reserve_contributions_total', 'reserve_withdrawals_total'])
async def test_attesting_derived_reserve_totals_is_precisely_refused(client_a_admin, seed_data, family, field):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if family == 'asset_report':
        report = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        w['run'] = report.json()['id']
    refused = await api.post('/api/financial-input-coverage', json={'subject_kind': 'settlement', 'subject_id': w['run'],
        'confirmed_complete': True, 'reason': 'Reviewed records', 'values': {field: '1000.00'}})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_DERIVED_TOTAL_READ_ONLY',
        'message': 'Zuführungen und Entnahmen werden aus Buchungen abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch.'}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['no_unit', 'above_cap', 'remaining', 'wrong_property'])
async def test_database_enforces_unit_contribution_cap_as_app_rw(client_a_admin, seed_data, app_rw_session, case):
    w = await unit_correction_world(client_a_admin, seed_data)
    if case == 'remaining':
        accepted = await client_a_admin.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '400.00', 'reason': 'First correction'})
        assert accepted.status_code == 201, accepted.text
    unit = None if case == 'no_unit' else _seed_weg(seed_data)['u1'] if case == 'wrong_property' else w['u1']
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',:amount,'No unit',:actor)""") if case == 'no_unit' else text("""
                INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',:amount,'Unit cap',:actor,:unit)"""),
                {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
                 'run': w['run'], 'unit': unit, 'amount': Decimal('500.01') if case == 'above_cap' else Decimal('101.00')})
    assert refused.value.orig.sqlstate == '23514'


@pytest.mark.asyncio
async def test_unit_contribution_foreign_key_requires_the_entry_property(client_a_admin, seed_data, migrator_session):
    w = await unit_correction_world(client_a_admin, seed_data)
    other = _seed_weg(seed_data)
    await migrator_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    point = await migrator_session.begin_nested()
    try:
        # Isolate the FK from the earlier ledger guard; rollback restores the trigger.
        await migrator_session.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER guard_reserve_ledger'))
        with pytest.raises(DBAPIError) as refused:
            async with migrator_session.begin_nested():
                await migrator_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id)
                    VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',1,'Unit of another property',:actor,:unit)"""),
                    {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                     'actor': seed_data['user_a_admin_id'], 'unit': other['u1']})
        assert refused.value.orig.sqlstate == '23503'
        assert refused.value.orig.__cause__.constraint_name == 'fk_reserve_entry_unit'
    finally:
        await point.rollback()


@pytest.mark.asyncio
async def test_random_unit_cash_ratios_use_the_canonical_sql_and_exact_reversals(migrator_session):
    import json
    from fractions import Fraction
    from random import Random
    rng = Random(36)
    cases = []
    for _ in range(400):
        reserve = rng.randint(0, 100000)
        advance = reserve + rng.randint(1, 100000)
        amount = rng.randint(1, 1000000) * rng.choice([-1, 1])
        exact = Fraction(amount * reserve, advance)
        rounded = (abs(exact.numerator) * 2 + exact.denominator) // (2 * exact.denominator)
        expected = Decimal(rounded if amount > 0 else -rounded) / 100
        cases.append({'cash': str(Decimal(amount) / 100), 'expected': str(expected),
            'planned': [{'unit_id': 'u1', 'amount': str(Decimal(reserve) / 100)}],
            'owners': [{'unit_id': 'u1', 'annual_advance': str(Decimal(advance // 2) / 100)},
                       {'unit_id': 'u1', 'annual_advance': str(Decimal(advance - advance // 2) / 100)}]})
    failures = await migrator_session.scalar(text("""SELECT count(*) FROM jsonb_array_elements(CAST(:cases AS jsonb)) c
        WHERE reserve_hausgeld_share((c->>'cash')::numeric,ARRAY['u1'],c->'planned',c->'owners')<>(c->>'expected')::numeric
        OR reserve_hausgeld_share(-(c->>'cash')::numeric,ARRAY['u1'],c->'planned',c->'owners')<> -(c->>'expected')::numeric"""),
        {'cases': json.dumps(cases)})
    assert failures == 0
    for units, planned, owners in [([], [], []), (['u1'], [], []),
            (['u1'], [{'unit_id': 'u1', 'amount': '100'}], [{'unit_id': 'u1', 'annual_advance': '0'}])]:
        assert await migrator_session.scalar(text('SELECT reserve_hausgeld_share(1300,:units,CAST(:planned AS jsonb),CAST(:owners AS jsonb))'),
            {'units': units, 'planned': json.dumps(planned), 'owners': json.dumps(owners)}) is None


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_zero_reserve_plan_keeps_zero_planned_rows_and_allows_finalization(client_a_admin, seed_data):
    api = client_a_admin
    w = _seed_weg(seed_data)
    plan = await _create_and_finalize_plan(api, w, reserve='0.00')
    created = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert created.status_code == 201, created.text
    w['run'] = created.json()['id']
    ledger = await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")
    assert ledger.status_code == 200, ledger.text
    assert len(ledger.json()['entries']) == 24
    assert {r['amount'] for r in ledger.json()['entries']} == {'0.00'}
    assert (await finalize(api, w))['status'] == 'finalized'


@pytest.mark.asyncio
async def test_storno_cannot_finalize_a_unit_correction_without_booked_backing(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    response = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '500.00', 'reason': 'Remaining booked reserve share'})
    assert response.status_code == 201, response.text
    assert (await api.post(f"/api/payments/{w['cash']}/reverse", json={'note': 'Returned receipt'})).status_code == 201
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
        {'org': seed_data['org_a_id'], 'run': w['run'], 'unit': w['u1']}) == Decimal('-500.00')
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    refused = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert 'Einheit 1' in refused.json()['detail']['message']
    # Retained corrections stay unchanged; replacement cash cannot be credited twice.
    await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    await attest_fixture(api, 'settlement', w['run'], values)
    # Automatic credit consumes all replacement cash, so the old correction is still unsupported.
    refused = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert refused.status_code == 422, refused.text


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['finalize', 'database'])
async def test_post_storno_refund_cannot_restore_backing_for_a_unit_correction(client_a_admin, seed_data, app_rw_session, boundary):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    accepted = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '500.00', 'reason': 'Remaining booked reserve share'})
    assert accepted.status_code == 201, accepted.text
    reversed_receipt = await api.post(f"/api/payments/{w['cash']}/reverse", json={'note': 'Returned receipt'})
    assert reversed_receipt.status_code == 201, reversed_receipt.text
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'},
    ], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    refused = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert 'Einheit 1' in refused.json()['detail']['message']
    refund = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == '-100.00'
    assert {row['payment_id']: row['amount'] for row in ledger['entries'] if row.get('payment_id')} == {
        w['cash']: '100.00', reversed_receipt.json()['id']: '-100.00', refund: '-600.00'}
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '0.00'
    if boundary == 'finalize':
        values['bank_balances'][0]['balance'] = '-1300.00'
        await attest_fixture(api, 'settlement', w['run'], values)
        refused = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
        assert 'Einheit 1' in refused.json()['detail']['message']
    else:
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
        with pytest.raises(DBAPIError) as refused:
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id)
                    VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',0.01,'Post-Storno refund cap',:actor,:unit)"""),
                    {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                     'actor': seed_data['user_a_admin_id'], 'unit': w['u1']})
        assert refused.value.orig.sqlstate == '23514'
        assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_exceeds_booked'
        assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
            {'org': seed_data['org_a_id'], 'run': w['run'], 'unit': w['u1']}) == Decimal('-500.00')


@pytest.mark.asyncio
async def test_report_refuses_unsupported_unit_corrections_before_building_the_statement(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from fastapi import HTTPException
    from app.services.reserve_ledger_service import ReserveLedgerService
    from app.services.weg_settlement_service import WegSettlementService, AssetReportInputs
    ledger = {'entries': [], 'frozen': False, 'opening_balance': '0.00', 'contributions_total': '500.00',
        'withdrawals_total': '0.00', 'overrides_total': '0.00', 'late_cash_total': '0.00'}
    monkeypatch.setattr(ReserveLedgerService, 'read', AsyncMock(return_value=ledger))
    session = SimpleNamespace(scalar=AsyncMock(return_value='1'))
    run = SimpleNamespace(id=uuid4(), property_id=uuid4(), status='draft',
        period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    service = WegSettlementService(session, uuid4(), uuid4())
    with pytest.raises(HTTPException) as refused:
        await service._compute_report_engine(run, AssetReportInputs(bank_balances=[], receivables=[], payables=[]))
    assert refused.value.status_code == 422
    assert refused.value.detail['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert 'Einheit 1' in refused.value.detail['message']


@pytest.mark.asyncio
async def test_partial_period_unit_correction_uses_the_covering_frozen_plan(client_a_admin, seed_data):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-06-30'})
    assert report.status_code == 201, report.text
    path = f"/api/weg-settlements/{report.json()['id']}/reserve-ledger"
    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == '100.00'
    assert next(u for u in ledger['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '500.00'
    accepted = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '500.00', 'reason': 'Reconcile booked first-half Hausgeld against annual plan'})
    assert accepted.status_code == 201, accepted.text
    assert (await api.get(path)).json()['contributions_total'] == '600.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['api', 'database'])
async def test_zero_adjustment_is_refused_without_invalidating_computation(client_a_admin, seed_data, app_rw_session, boundary):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    values = paid(w)
    await attest_fixture(api, 'settlement', w['run'], values)
    computed = await api.post(f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert computed.status_code == 200, computed.text
    before = (await api.get(f"/api/weg-settlements/{w['run']}")).json()
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    ledger = (await api.get(path)).json()
    if boundary == 'api':
        refused = await api.post(path + '/overrides', json={'component': 'ADJUSTMENT', 'amount': '0.00',
            'reason': 'No change', **{k.removeprefix('reserve_'): v for k, v in sources.items()}})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_AMOUNT_INVALID'
    else:
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
        with pytest.raises(DBAPIError) as refused:
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,cost_entry_id,register_entry_id,created_by)
                    VALUES (:org,:property,:run,'2025-02-01','ADJUSTMENT',0,'No change',:cost,:register,:actor)"""),
                    {'org': seed_data['org_a_id'], 'property': w['property'], 'run': w['run'],
                     'cost': sources['reserve_cost_entry_id'], 'register': sources['reserve_register_entry_id'],
                     'actor': seed_data['user_a_admin_id']})
        assert refused.value.orig.sqlstate == '23514'
        assert refused.value.orig.__cause__.constraint_name == 'reserve_amount_invalid'
    assert (await api.get(path)).json() == ledger
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['', '/asset-reports'])
async def test_opening_total_correction_refuses_a_second_client_with_the_same_seen_opening(client_a_admin, seed_data, family):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if family:
        report = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert report.status_code == 201, report.text
        w['run'] = report.json()['id']
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    body = {'component': 'OPENING', 'corrected_opening_balance': '400.00', 'expected_opening_balance': '0.00',
        'reason': 'Correct total from bank evidence'}
    accepted = await api.post(path + '/overrides', json=body)
    assert accepted.status_code == 201, accepted.text
    before = (await api.get(path)).json()
    assert before['opening_balance'] == '400.00'
    refused = await api.post(path + '/overrides', json=body)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_OPENING_CONFLICT',
        'message': 'Der Anfangsbestand wurde inzwischen geändert. Bitte laden Sie das Rücklagenbuch neu.'}
    assert (await api.get(path)).json() == before
    accepted = await api.post(path + '/overrides', json={**body, 'corrected_opening_balance': '300.00', 'expected_opening_balance': '400.00'})
    assert accepted.status_code == 201, accepted.text
    after = (await api.get(path)).json()
    assert after['opening_balance'] == '300.00'
    assert [row['amount'] for row in after['entries'] if row.get('component') == 'OPENING'] == ['400.00', '-100.00']


@pytest.mark.asyncio
async def test_payout_storno_locks_the_cost_row_before_checking_adjustments(migrator_session):
    definition = await migrator_session.scalar(text("SELECT pg_get_functiondef('guard_reserve_payment_evidence()'::regprocedure)"))
    reversal = definition.split("IF OLD.payment_type='RUECKLAGENENTNAHME'")[1].split('RETURN NEW;')[0]
    assert 'SELECT * INTO cost FROM public.cost_entry' in reversal
    assert 'FOR UPDATE;' in reversal
    assert 'reserve_funded_amount(OLD.organization_id,cost.id,OLD.id)' in reversal


@pytest.mark.asyncio
@pytest.mark.parametrize('constraint,status,detail', [
    ('reserve_period_finalized', 409, {'code': 'RESERVE_PERIOD_FINALIZED',
        'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'}),
    ('reserve_correction_already_zero', 422, {'code': 'RESERVE_AMOUNT_INVALID',
        'message': 'Diese Korrektur ist bereits vollständig aufgehoben. Es ist kein Restbetrag mehr vorhanden.'}),
    ('reserve_amount_invalid', 422, {'code': 'RESERVE_AMOUNT_INVALID',
        'message': 'Bitte geben Sie einen anderen, nicht negativen Korrekturbetrag ein.'}),
])
async def test_contribution_reduction_maps_named_database_guards(monkeypatch, constraint, status, detail):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from fastapi import HTTPException
    from app.api import weg_settlements as routes

    class DriverError(Exception):
        sqlstate = '23514'

    driver = DriverError('Unrelated driver message')
    driver.__cause__ = DriverError()
    driver.__cause__.constraint_name = constraint
    run_id, entry_id = uuid4(), uuid4()
    run = SimpleNamespace(id=run_id)
    failure = DBAPIError(None, None, driver)
    service = SimpleNamespace(subject=AsyncMock(return_value=run),
        reduce_contribution=AsyncMock(side_effect=failure))
    monkeypatch.setattr(routes, 'ReserveLedgerService', lambda *args: service)
    with pytest.raises(HTTPException) as refused:
        await routes._reduce_reserve_contribution(run_id, entry_id, Decimal('100.00'), 'Reconcile correction',
            SimpleNamespace(organization_id=uuid4(), user_id=uuid4()),
            SimpleNamespace(begin_nested=nullcontext))
    service.reduce_contribution.assert_awaited_once_with(run, entry_id, Decimal('100.00'), 'Reconcile correction')
    assert refused.value.status_code == status
    assert refused.value.detail == detail


async def draft_unit_correction(api, seed, *, two_receipts=False):
    w = _seed_weg(seed)
    receipts = [await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
                for _ in range(2 if two_receipts else 1)]
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    w['run'], w['cash'] = report.json()['id'], receipts[0]
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    for cash in receipts:
        assigned = await api.post(path, json={'component': 'CONTRIBUTION', 'payment_id': cash,
            'amount': '100.00', 'reason': 'Partial assignment before plan'})
        assert assigned.status_code == 201, assigned.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    added = await api.post(path, json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '800.00' if two_receipts else '500.00', 'reason': 'Reconciled unit share'})
    assert added.status_code == 201, added.text
    w['entry'] = added.json()['id']
    return w, path + '/' + w['entry']


@pytest.mark.asyncio
@pytest.mark.parametrize('path_kind', ['service', 'guard'])
async def test_reduced_unit_correction_can_be_restored_only_to_its_original_amount(
        client_a_admin, seed_data, app_rw_session, migrator_session, path_kind):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    added = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '300.00', 'reason': 'Reviewed booked Hausgeld'})
    assert added.status_code == 201, added.text
    original = added.json()['id']
    correction = path + f'/overrides/{original}'
    reduction = await api.post(correction + '/reduce', json={'reduced_to': '100.00', 'reason': 'Wrong correction selected'})
    assert reduction.status_code == 201, reduction.text
    before = (await api.get(path)).json()
    assert next(u for u in before['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining'] == '400.00'
    query = text('SELECT id,action,actor_user_id,payload_diff FROM audit_event WHERE entity_id=:run ORDER BY id')
    async def audit_events():
        async with app_rw_session.bind.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
                {'org': str(seed_data['org_a_id'])})
            return (await connection.execute(query, {'run': w['run']})).all()
    prior_events = await audit_events()
    assert any(event.action == 'reserve.contribution_reduced' for event in prior_events)
    if path_kind == 'service':
        restored = await api.post(correction + '/reduce', json={'reduced_to': '300.00', 'reason': 'Versehentlich verringert'})
        assert restored.status_code == 201, restored.text
        refused = await api.post(correction + '/reduce', json={'reduced_to': '400.00', 'reason': 'Exceeds original'})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
        assert '300,00 €' in refused.json()['detail']['message']
    else:
        insert = text("""INSERT INTO reserve_ledger_entry
            (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
            VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',:delta,'Versehentlich verringert',:actor,:unit,:original)""")
        values = {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'],
            'property': w['property'], 'run': w['run'], 'unit': w['u1'], 'original': original}
        async with app_rw_session.bind.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
            await connection.execute(insert, {**values, 'delta': Decimal('200.00')})
            with pytest.raises(DBAPIError) as refused:
                async with connection.begin_nested():
                    await connection.execute(insert, {**values, 'delta': Decimal('100.00')})
            assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_exceeds_booked'
    after = (await api.get(path)).json()
    assert next(row for row in after['entries'] if row.get('id') == original)['current_amount'] == '300.00'
    for row in before['entries']:
        if row.get('id') != original:
            assert row in after['entries']
    assert next(row for row in after['entries'] if row.get('id') == original) == {
        **next(row for row in before['entries'] if row.get('id') == original), 'current_amount': '300.00'}
    assert [row['amount'] for row in after['entries'] if row.get('reverses_entry_id') == original] == ['-200.00', '200.00']
    events = await audit_events()
    assert all(event in events for event in prior_events)
    if path_kind == 'service':
        event = next(event for event in events if event.action == 'reserve.contribution_restored')
        assert event.actor_user_id == seed_data['user_a_admin_id']
        assert event.payload_diff == {'entry_id': restored.json()['id'], 'reverses_entry_id': original,
            'old_amount': '100.00', 'new_amount': '300.00', 'reason': 'Versehentlich verringert'}
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    def refuse_downgrade(session):
        with Operations.context(MigrationContext.configure(session.connection())):
            with pytest.raises(RuntimeError, match='restored reserve contribution'):
                ScriptDirectory('migrations').get_revision('0154').module.downgrade()
    await migrator_session.run_sync(refuse_downgrade)


@pytest.mark.asyncio
async def test_zero_remaining_correction_explains_that_nothing_remains_to_delete(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data)
    assert (await api.post(path + '/delete', json={'reason': 'Remove correction'})).status_code == 201
    refused = await api.post(path + '/delete', json={'reason': 'Already removed'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_AMOUNT_INVALID',
        'message': 'Diese Korrektur ist bereits vollständig aufgehoben. Es ist kein Restbetrag mehr vorhanden.'}
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',0,'Already removed',:actor,:unit,:entry)"""),
                {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
                 'run': w['run'], 'unit': w['u1'], 'entry': w['entry']})
    assert refused.value.orig.__cause__.constraint_name == 'reserve_correction_already_zero'
    await app_rw_session.rollback()
    restored = await api.post(path + '/reduce', json={'reduced_to': '500.00', 'reason': 'Versehentlich verringert'})
    assert restored.status_code == 201, restored.text


@pytest.mark.asyncio
@pytest.mark.parametrize('path_kind', ['service', 'guard'])
async def test_concurrent_hausgeld_reversal_limits_restoration_to_the_booked_200_euros(
        client_a_admin, seed_data, app_rw_session, monkeypatch, path_kind):
    import asyncio
    from app.services.payment_service import PaymentService
    from app.services.reserve_ledger_service import ReserveLedgerService

    api = client_a_admin
    w = _seed_weg(seed_data)
    receipts = [await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS') for _ in range(2)]
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    w['run'] = report.json()['id']
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    for cash, amount in zip(receipts, ('100.00', '400.00'), strict=True):
        assert (await api.post(path + '/overrides', json={'component': 'CONTRIBUTION',
            'payment_id': cash, 'amount': amount, 'reason': 'Reviewed payment share'})).status_code == 201
    w['plan'] = await _create_and_finalize_plan(api, w)
    added = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'],
        'amount': '300.00', 'reason': 'Reconcile booked reserve'})
    assert added.status_code == 201, added.text
    original = added.json()['id']
    correction = path + f'/overrides/{original}/reduce'
    assert (await api.post(correction, json={'reduced_to': '100.00', 'reason': 'Wrong correction selected'})).status_code == 201
    reversed_cash, restoration_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    reverse, subject = PaymentService.reverse_payment, ReserveLedgerService.subject

    async def hold_reversal(service, *args, **kwargs):
        result = await reverse(service, *args, **kwargs)
        reversed_cash.set()
        await asyncio.wait_for(release.wait(), 10)
        return result

    async def observe_restoration(service, *args, **kwargs):
        restoration_started.set()
        return await subject(service, *args, **kwargs)

    async def direct_restoration():
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
            {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
        restoration_started.set()
        with pytest.raises(DBAPIError) as refused:
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                    (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
                    VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',200,'Versehentlich verringert',:actor,:unit,:entry)"""),
                    {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
                     'run': w['run'], 'unit': w['u1'], 'entry': original})
        assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_exceeds_booked'
        await app_rw_session.rollback()

    monkeypatch.setattr(PaymentService, 'reverse_payment', hold_reversal)
    monkeypatch.setattr(ReserveLedgerService, 'subject', observe_restoration)
    async with asyncio.TaskGroup() as tasks:
        reversal = tasks.create_task(api.post(f'/api/payments/{receipts[0]}/reverse'))
        try:
            await asyncio.wait_for(reversed_cash.wait(), 10)
            restoration = tasks.create_task(direct_restoration() if path_kind == 'guard' else
                api.post(correction, json={'reduced_to': '300.00', 'reason': 'Versehentlich verringert'}))
            await asyncio.wait_for(restoration_started.wait(), 10)
            assert not restoration.done()
        finally:
            release.set()
    assert reversal.result().status_code == 201, reversal.result().text
    if path_kind == 'service':
        assert restoration.result().status_code == 422, restoration.result().text
        assert restoration.result().json()['detail'] == {'code': 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED',
            'message': 'Sie können für diese Korrektur höchstens 200,00 € beibehalten.'}
    accepted = await api.post(correction, json={'reduced_to': '200.00', 'reason': 'Restore only booked backing'})
    assert accepted.status_code == 201, accepted.text
    ledger = (await api.get(path)).json()
    assert next(row for row in ledger['entries'] if row.get('id') == original)['current_amount'] == '200.00'
    assert ledger['contributions_total'] == '600.00'


def test_direct_zero_counter_entry_audit_boundary_is_documented():
    architecture = (Path(__file__).resolve().parents[2] / 'docs/architecture.md').read_text()
    _, heading, section = architecture.partition('### Contribution reduction audit path')
    assert heading, 'Document the service audit and direct INSERT boundary'
    section = ' '.join(section.split('\n## ', 1)[0].split())
    for contract in (
        'ReserveLedgerService.reduce_contribution',
        'reserve.contribution_reduced',
        'POST /api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry_id}/reduce',
        'POST /api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry_id}/delete',
        'Direct SQL INSERT is not a supported application path',
        '300.00', '-300.00', '0.00',
        'does not emit `reserve.contribution_reduced`',
    ):
        assert contract in section


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['delete', 'reduce', 'direct_insert'])
async def test_zero_contribution_counter_entry_is_audited_only_through_the_service(
        client_a_admin, client_b_admin, seed_data, app_rw_session, operation):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    added = await api.post(path + '/overrides', json={
        'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '300.00',
        'reason': 'Reconcile booked unit reserve share'})
    assert added.status_code == 201, added.text
    original_id = added.json()['id']
    assert (await api.post(f"/api/payments/{w['cash']}/reverse")).status_code == 201
    before = (await api.get(path)).json()
    assert before['contributions_total'] == '300.00'
    assert next(row for row in before['entries'] if row.get('id') == original_id)['current_amount'] == '300.00'

    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    assert await app_rw_session.scalar(text('SELECT current_user')) == 'app_rw'
    audit_query = text('SELECT id,action,actor_user_id,payload_diff FROM audit_event WHERE entity_id=:run')
    prior_events = (await app_rw_session.execute(audit_query, {'run': w['run']})).all()
    assert not any(row.action == 'reserve.contribution_reduced' for row in prior_events)
    reason = 'Fehlbuchung'
    if operation == 'direct_insert':
        async with app_rw_session.bind.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
            counter_id = str(await connection.scalar(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',-300.00,:reason,:actor,:unit,:entry)
                RETURNING id"""), {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'],
                'property': w['property'], 'run': w['run'], 'unit': w['u1'], 'entry': original_id, 'reason': reason}))
    else:
        url = path + '/overrides/' + original_id
        response = await api.post(url + '/delete', json={'reason': reason}) if operation == 'delete' else await api.post(
            url + '/reduce', json={'reduced_to': '0.00', 'reason': reason})
        assert response.status_code == 201, response.text
        counter_id = response.json()['id']

    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    events = (await app_rw_session.execute(audit_query, {'run': w['run']})).all()
    new_events = [row for row in events if row.id not in {event.id for event in prior_events}]
    if operation == 'direct_insert':
        assert new_events == []
        assert not any(row.action == 'reserve.contribution_reduced' for row in events)
    else:
        assert len(new_events) == 1
        audit = new_events[0]
        assert audit.action == 'reserve.contribution_reduced'
        assert audit.actor_user_id == seed_data['user_a_admin_id']
        assert audit.payload_diff == {'entry_id': counter_id, 'reverses_entry_id': original_id,
            'old_amount': '300.00', 'new_amount': '0.00', 'reason': reason}

    ledger = (await api.get(path)).json()
    assert ledger['contributions_total'] == ledger['closing_balance'] == '0.00'
    original = next(row for row in ledger['entries'] if row.get('id') == original_id)
    assert original['amount'] == '300.00' and original['current_amount'] == '0.00'
    counters = [row for row in ledger['entries'] if row.get('reverses_entry_id') == original_id]
    assert len(counters) == 1
    assert counters[0]['id'] == counter_id and counters[0]['amount'] == '-300.00'
    assert counters[0]['reason'] == reason and counters[0]['unit_id'] == w['u1']
    assert (await client_b_admin.get(path)).status_code == 404
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_b_id']), 'actor': str(seed_data['user_b_admin_id'])})
    assert (await app_rw_session.execute(audit_query, {'run': w['run']})).all() == []
    assert await app_rw_session.scalar(text('SELECT count(*) FROM reserve_ledger_entry WHERE id IN (:original,:counter)'),
        {'original': original_id, 'counter': counter_id}) == 0


@pytest.mark.asyncio
async def test_delete_unbacked_contribution_correction_restores_headroom_and_finalization(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data)
    assert (await api.post(f"/api/payments/{w['cash']}/reverse")).status_code == 201
    deleted = await api.post(path + '/delete', json={'reason': 'Remove correction after returned Hausgeld'})
    assert deleted.status_code == 201, deleted.text
    ledger = (await api.get(path.rsplit('/overrides/', 1)[0])).json()
    assert ledger['contributions_total'] == '0.00'
    original = next(row for row in ledger['entries'] if row.get('id') == w['entry'])
    assert original['amount'] == '500.00' and original['current_amount'] == '0.00'
    reversal = next(row for row in ledger['entries'] if row.get('id') == deleted.json()['id'])
    assert reversal['amount'] == '-500.00' and reversal['reverses_entry_id'] == w['entry']
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
        {'org': seed_data['org_a_id'], 'run': w['run'], 'unit': w['u1']}) == 0
    audit = (await app_rw_session.execute(text("SELECT actor_user_id,payload_diff FROM audit_event WHERE action='reserve.contribution_reduced' AND entity_id=:run"), {'run': w['run']})).one()
    assert audit.actor_user_id == seed_data['user_a_admin_id']
    assert audit.payload_diff['old_amount'] == '500.00' and audit.payload_diff['new_amount'] == '0.00'
    assert audit.payload_diff['reason'] == 'Remove correction after returned Hausgeld'
    assert audit.payload_diff['reverses_entry_id'] == w['entry']
    values = {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'}],
        'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', w['run'], values)
    finalized = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text


@pytest.mark.asyncio
@pytest.mark.parametrize('refusal_path', ['service', 'guard'])
@pytest.mark.parametrize('remaining_assignment,headroom,limit,target,message', [
    ('400.00', '-100.00', '200.00', '250.00', 'Sie können für diese Korrektur höchstens 200,00 € beibehalten.'),
    ('600.00', '-300.00', '0.00', '100.00', 'Für diese Korrektur ist kein positiver Restbetrag mehr möglich. Bitte verwenden Sie „Korrektur löschen“.'),
    ('700.00', '-400.00', '-100.00', '100.00', 'Für diese Korrektur ist kein positiver Restbetrag mehr möglich. Bitte verwenden Sie „Korrektur löschen“.'),
], ids=['positive', 'zero', 'negative'])
async def test_contribution_reduction_uses_the_same_limit_and_detail_for_both_refusal_paths(
        client_a_admin, seed_data, app_rw_session, monkeypatch, refusal_path, remaining_assignment, headroom, limit, target, message):
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    from app.services.reserve_ledger_service import ReserveLedgerService

    api = client_a_admin
    w = _seed_weg(seed_data)
    receipts = [await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS') for _ in range(2)]
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    w['run'] = report.json()['id']
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    for cash, amount in zip(receipts, ('100.00', remaining_assignment), strict=True):
        assigned = await api.post(path + '/overrides', json={
            'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': amount,
            'reason': 'Partial assignment before plan'})
        assert assigned.status_code == 201, assigned.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    added = await api.post(path + '/overrides', json={
        'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '300.00',
        'reason': 'Reconcile booked unit reserve share'})
    assert added.status_code == 201, added.text
    assert (await api.post(f'/api/payments/{receipts[0]}/reverse')).status_code == 201
    before = (await api.get(path)).json()
    assert next(row for row in before['entries'] if row.get('id') == added.json()['id'])['current_amount'] == '300.00'
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
        {'org': str(seed_data['org_a_id'])})
    assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
        {'org': seed_data['org_a_id'], 'run': w['run'], 'unit': w['u1']}) == Decimal(headroom)
    await app_rw_session.rollback()

    read_headroom = ReserveLedgerRepository.contribution_headroom
    headroom_reads, calculations = [], []
    reduction_limit = getattr(ReserveLedgerService, 'contribution_reduction_limit', None)

    async def observed_limit(service, *args):
        result = await reduction_limit(service, *args)
        calculations.append(result)
        return result

    async def observed_headroom(repo, *args):
        remaining = await read_headroom(repo, *args)
        headroom_reads.append(remaining)
        # Simulate a stale service read; the real INSERT guard sees the current backing.
        if refusal_path == 'guard' and len(headroom_reads) == 1:
            return Decimal('0.00')
        return remaining

    monkeypatch.setattr(ReserveLedgerService, 'contribution_reduction_limit', observed_limit, raising=False)
    monkeypatch.setattr(ReserveLedgerRepository, 'contribution_headroom', observed_headroom)
    refused = await api.post(path + f"/overrides/{added.json()['id']}/reduce", json={
        'reduced_to': target, 'reason': 'Reconcile after Hausgeld reversal'})
    expected_detail = {'code': 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED',
        'message': message}
    assert refused.status_code == 422, refused.text
    assert refused.json() == {'detail': expected_detail}
    expected_reads = 2 if refusal_path == 'guard' else 1
    assert headroom_reads == [Decimal(headroom)] * expected_reads
    assert len(calculations) == expected_reads
    assert calculations[-1] == (Decimal(limit), expected_detail)
    assert (await api.get(path)).json() == before


@pytest.mark.asyncio
async def test_reduce_contribution_correction_to_new_headroom_then_delete_remaining_amount(client_a_admin, seed_data):
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data, two_receipts=True)
    assert (await api.post(f"/api/payments/{w['cash']}/reverse")).status_code == 201
    for amount in ('800.01', '500.01'):
        refused = await api.post(path + '/reduce', json={'reduced_to': amount, 'reason': 'Reconcile after reversal'})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
        assert '500,00 €' in refused.json()['detail']['message']
    reduced = await api.post(path + '/reduce', json={'reduced_to': '500.00', 'reason': 'Reconcile after reversal'})
    assert reduced.status_code == 201, reduced.text
    ledger = (await api.get(path.rsplit('/overrides/', 1)[0])).json()
    assert ledger['contributions_total'] == '600.00'
    assert next(row for row in ledger['entries'] if row.get('id') == w['entry'])['current_amount'] == '500.00'
    reduced = await api.post(path + '/reduce', json={'reduced_to': '200.00', 'reason': 'Further reconciliation'})
    assert reduced.status_code == 201, reduced.text
    deleted = await api.post(path + '/delete', json={'reason': 'Remove remainder'})
    assert deleted.status_code == 201, deleted.text
    ledger = (await api.get(path.rsplit('/overrides/', 1)[0])).json()
    assert [row['amount'] for row in ledger['entries'] if row.get('reverses_entry_id') == w['entry']] == ['-300.00', '-300.00', '-200.00']
    assert ledger['contributions_total'] == '100.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_concurrent_finalization_refuses_reduction_with_the_finalized_message(client_a_admin, seed_data, monkeypatch):
    import asyncio
    from app.services.reserve_ledger_service import ReserveLedgerService
    from app.services.weg_settlement_service import WegSettlementService

    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data)
    sibling = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert sibling.status_code == 201, sibling.text
    sibling_id = sibling.json()['id']
    await attest_fixture(api, 'settlement', sibling_id, paid(w))
    finalized, reduction_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    finalize_weg, subject = WegSettlementService.finalize_weg, ReserveLedgerService.subject

    async def hold_finalization(service, *args, **kwargs):
        run = await finalize_weg(service, *args, **kwargs)
        finalized.set()
        await asyncio.wait_for(release.wait(), 10)
        return run

    async def observe_reduction(service, *args, **kwargs):
        if kwargs.get('require_draft') is False:
            reduction_started.set()
        return await subject(service, *args, **kwargs)

    monkeypatch.setattr(WegSettlementService, 'finalize_weg', hold_finalization)
    monkeypatch.setattr(ReserveLedgerService, 'subject', observe_reduction)
    async with asyncio.TaskGroup() as tasks:
        finalization = tasks.create_task(api.post(f'/api/weg-settlements/{sibling_id}/finalize', json=paid(w)))
        try:
            await asyncio.wait_for(finalized.wait(), 10)
            reduction = tasks.create_task(api.post(path + '/reduce',
                json={'reduced_to': '100.00', 'reason': 'Reconcile while colleague finalizes'}))
            await asyncio.wait_for(reduction_started.wait(), 10)
            assert not reduction.done()
        finally:
            release.set()
    assert finalization.result().status_code == 200, finalization.result().text
    refused = reduction.result()
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_PERIOD_FINALIZED',
        'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'}
    ledger = (await api.get(path.rsplit('/overrides/', 1)[0])).json()
    assert ledger['frozen'] is True
    assert ledger['contributions_total'] == '600.00'
    original = next(row for row in ledger['entries'] if row.get('id') == w['entry'])
    assert original['current_amount'] == '500.00'
    assert not any(row.get('reverses_entry_id') == w['entry'] for row in ledger['entries'])


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reduce', 'delete'])
async def test_contribution_reduction_requires_reason_hides_foreign_ids_and_freezes_period(client_a_admin, client_b_admin, seed_data, operation):
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data)
    async def change(client, reason=None):
        body = {} if reason is None else {'reason': reason}
        if operation == 'reduce':
            return await client.post(path + '/reduce', json={**body, 'reduced_to': '100.00'})
        return await client.post(path + '/delete', json=body)
    if operation == 'delete':
        refused = await api.post(path + '/delete')
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_CORRECTION_REASON_REQUIRED'
    for reason in (None, '', ' '):
        refused = await change(api, reason)
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_CORRECTION_REASON_REQUIRED'
    assert (await change(client_b_admin, 'Foreign correction')).status_code == 404
    # A finalized WEG sibling freezes the same draft asset-report period.
    sibling = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert sibling.status_code == 201, sibling.text
    await finalize(api, {**w, 'run': sibling.json()['id']})
    refused = await change(api, 'Frozen correction')
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reduce', 'delete'])
async def test_contribution_reduction_refuses_other_ledger_components_and_payment_assignments(client_a_admin, seed_data, operation):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    added = await api.post(path + '/overrides', json={'component': 'OPENING', 'amount': '100.00', 'reason': 'Opening'})
    ledger = (await api.get(path)).json()
    assignment = next(row['id'] for row in ledger['entries'] if row.get('payment_id') == w['cash'])
    for entry in (added.json()['id'], assignment):
        url = path + '/overrides/' + entry
        refused = await api.post(url + '/reduce', json={'reduced_to': '1.00', 'reason': 'Wrong component'}) if operation == 'reduce' else await api.post(url + '/delete', json={'reason': 'Wrong component'})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail']['code'] == 'RESERVE_INPUT_INVALID'


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['update', 'delete'])
async def test_database_refuses_direct_mutation_of_contribution_original_as_app_rw(client_a_admin, seed_data, app_rw_session, operation):
    w, _ = await draft_unit_correction(client_a_admin, seed_data)
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('UPDATE reserve_ledger_entry SET amount=0 WHERE id=:entry' if operation == 'update' else 'DELETE FROM reserve_ledger_entry WHERE id=:entry'), {'entry': w['entry']})
    assert refused.value.orig.sqlstate == ('42501' if operation == 'update' else '23514')
    if operation == 'delete':
        assert refused.value.orig.__cause__.constraint_name == 'reserve_ledger_append_only'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case,constraint', [('above_headroom', 'reserve_contribution_exceeds_booked'),
    ('increase', 'reserve_contribution_exceeds_booked'), ('blank_reason', 'reserve_correction_reason_required'),
    ('not_contribution', 'reserve_contribution_reduction_invalid'), ('finalized', 'reserve_period_finalized')])
async def test_database_mirrors_contribution_reduction_rules(client_a_admin, seed_data, app_rw_session, case, constraint):
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data, two_receipts=True)
    if case == 'finalized':
        sibling = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
            'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        await finalize(api, {**w, 'run': sibling.json()['id']})
    else:
        assert (await api.post(f"/api/payments/{w['cash']}/reverse")).status_code == 201
    if case == 'not_contribution':
        opening = await api.post(path.rsplit('/', 1)[0], json={'component': 'OPENING', 'amount': '100.00', 'reason': 'Opening'})
        w['entry'] = opening.json()['id']
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed_data['org_a_id']), 'actor': str(seed_data['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',:delta,:reason,:actor,:unit,:entry)"""),
                {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
                 'run': w['run'], 'unit': w['u1'], 'entry': w['entry'],
                 'delta': Decimal('0.01') if case == 'increase' else Decimal('-299.99'),
                 'reason': ' ' if case == 'blank_reason' else 'Direct reduction'})
    assert refused.value.orig.sqlstate == '23514'
    assert refused.value.orig.__cause__.constraint_name == constraint


@pytest.mark.asyncio
async def test_opening_period_refusal_precedes_stale_opening_conflict(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    later = await api.post('/api/weg-settlements/asset-reports', json={'property_id': w['property'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    refused = await api.post(f"/api/weg-settlements/{later.json()['id']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'corrected_opening_balance': '300.00', 'expected_opening_balance': '1.00', 'reason': 'Stale forbidden import'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_OPENING_IMPORT_ONLY'


@pytest.mark.asyncio
async def test_payout_storno_maps_trigger_refusal_even_when_reread_finds_no_refusal(client_a_admin, seed_data, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services.reserve_ledger_service import ReserveLedgerService
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    sources = await reserve_evidence(api, w)
    cash = await payment(api, w, '1200.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=sources)
    added = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'ADJUSTMENT', 'amount': '200.00', 'reason': 'Reduce withdrawal',
        **{k.removeprefix('reserve_'): v for k, v in sources.items()}})
    assert added.status_code == 201, added.text
    monkeypatch.setattr(ReserveLedgerService, 'require_payout_reversal', AsyncMock())
    monkeypatch.setattr(ReserveLedgerService, 'payout_reversal_refusal', AsyncMock(return_value=None))
    refused = await api.post(f'/api/payments/{cash}/reverse')
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS'


@pytest.mark.asyncio
@pytest.mark.parametrize('fields', [
    {'amount': '300.00', 'expected_opening_balance': '0.00'},
    {'corrected_opening_balance': '300.00'},
    {'amount': '300.00', 'corrected_opening_balance': '300.00', 'expected_opening_balance': '0.00'},
    {'component': 'CONTRIBUTION', 'corrected_opening_balance': '300.00', 'expected_opening_balance': '0.00'},
])
async def test_opening_override_accepts_only_an_unambiguous_delta_or_paired_total(client_a_admin, seed_data, fields):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'OPENING', 'reason': 'Reviewed bank opening', **fields})
    assert response.status_code == 422, response.text
    assert response.json()['detail']['code'] == 'RESERVE_INPUT_INVALID'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reduce', 'delete'])
@pytest.mark.parametrize('finalized_parent', [False, True])
async def test_contribution_reduction_hides_foreign_and_unknown_entries_before_frozen_conflict(
        client_a_admin, client_b_admin, seed_data, operation, finalized_parent):
    import uuid
    api = client_a_admin
    w, path = await draft_unit_correction(api, seed_data)
    beta = _seed_weg({**seed_data, 'org_a_id': seed_data['org_b_id']})
    foreign_run = await client_b_admin.post('/api/weg-settlements/asset-reports', json={
        'property_id': beta['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert foreign_run.status_code == 201, foreign_run.text
    foreign = await client_b_admin.post(f"/api/weg-settlements/{foreign_run.json()['id']}/reserve-ledger/overrides",
        json={'component': 'OPENING', 'amount': '100.00', 'reason': 'Foreign opening'})
    assert foreign.status_code == 201, foreign.text
    sibling = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert sibling.status_code == 201, sibling.text
    await finalize(api, {**w, 'run': sibling.json()['id']})
    run_id = sibling.json()['id'] if finalized_parent else w['run']
    responses = []
    for entry in (foreign.json()['id'], str(uuid.uuid4())):
        url = f'/api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry}'
        response = await api.post(url + '/reduce', json={'reduced_to': '1.00', 'reason': 'Foreign entry'}) if operation == 'reduce' else await api.post(url + '/delete', json={'reason': 'Foreign entry'})
        assert response.status_code == 404, response.text
        responses.append(response.json())
    assert responses[0] == responses[1]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_database_refuses_reducing_a_frozen_original_through_another_scope(
        client_a_admin, seed_data, migrator_session, app_rw_session):
    from uuid import uuid4
    api = client_a_admin
    w, _ = await draft_unit_correction(api, seed_data)
    sibling = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    await finalize(api, {**w, 'run': sibling.json()['id']})
    ids = {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
        'original_scope': uuid4(), 'destination_scope': uuid4(), 'destination': uuid4(), 'unit': w['u1']}
    for key, whole in [('original_scope', False), ('destination_scope', True)]:
        await migrator_session.execute(text("""INSERT INTO accounting_scope
            (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
            VALUES (:scope,:org,:property,'WEG','Reviewed reserve scope','2025-01-01',:whole,'REVIEWED',:actor)"""),
            {**ids, 'scope': ids[key], 'whole': whole})
        if not whole:
            await migrator_session.execute(text('INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id) VALUES (:org,:original_scope,:property,:unit)'), ids)
        await migrator_session.execute(text("""INSERT INTO scope_grant
            (organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','approve'],:actor,'Reviewed reserve scope')"""),
            {**ids, 'scope': ids[key]})
    await migrator_session.execute(text("""INSERT INTO accounting_scope_binding
        (organization_id,property_id,scope_id,economic_plan_id,origin,reason,reviewed_by)
        VALUES (:org,:property,:original_scope,:plan,'REVIEWED','Reviewed reserve plan',:actor)"""), {**ids, 'plan': w['plan']})
    for run in (w['run'], sibling.json()['id']):
        await migrator_session.execute(text("""INSERT INTO accounting_scope_binding
            (organization_id,property_id,scope_id,settlement_run_id,origin,reason,reviewed_by)
            VALUES (:org,:property,:original_scope,:run,'REVIEWED','Reviewed reserve period',:actor)"""), {**ids, 'run': run})
    await migrator_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),set_config('app.current_scope_id',:scope,true)"),
        {'org': str(ids['org']), 'actor': str(ids['actor']), 'scope': str(ids['destination_scope'])})
    await migrator_session.execute(text("""INSERT INTO settlement_run
        (id,organization_id,property_id,run_type,period_start,period_end,status,engine_version,advance_payments_source)
        VALUES (:destination,:org,:property,'VERMOEGENSBERICHT','2025-01-01','2025-12-31','draft','0.1','MANUAL')"""), ids)
    await migrator_session.commit()
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),set_config('app.current_scope_id','',true)"),
        {'org': str(ids['org']), 'actor': str(ids['actor'])})
    assert await app_rw_session.scalar(text("SELECT financial_scope_access(:org,'settlement_run',:run,'read')"), {**ids, 'run': w['run']}) is True
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id,reverses_entry_id)
                VALUES (:org,:property,:destination,'2025-12-31','CONTRIBUTION',-500,'Foreign scope reversal',:actor,:unit,:entry)"""),
                {**ids, 'entry': w['entry']})
    assert refused.value.orig.sqlstate == '23514'
    assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_reduction_invalid'


def test_contribution_deletion_uses_only_the_post_action_route():
    from tests.test_route_isolation_sweep import app_routes
    routes = app_routes()
    base = '/api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry_id}'
    assert 'POST ' + base + '/delete' in routes
    assert 'DELETE ' + base not in routes


@pytest.fixture
async def retention_loop():
    import asyncio
    return asyncio.get_running_loop()


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('erase', ['anna', 'eva'])
def test_external_retention_setup_preserves_the_original_privacy_assertions(
        retention_loop, client_a_admin, client_b_admin, client_unauth, seed_data, monkeypatch, erase, rent_world, export_store):
    from tests.bdd.world import World
    from tests.bdd.test_maintenance_reserve_ledger import (
        reserve_privacy_case, request_retained_anna, retained_repayment_export,
        request_incidental_eva, incidental_reason_export, preserved_privacy_snapshot,
    )
    world = World(retention_loop, [client_a_admin, client_b_admin], client_unauth)
    isolated_client = api_client(rent_world)
    from types import SimpleNamespace
    from datetime import timedelta
    from tests.bdd.steps.person_retention import retention_setup
    from tests.bdd.steps.person_retention import repayment_only, review_person, repayment_binding, erase_recipient, restricted_recipient

    def forbidden(*args, **kwargs):
        pytest.fail('External retention setup requested a local database fixture or connection')

    # Exercise the external setup path against the real local HTTP app. Only
    # the test's in-process server clock is accelerated; remote cooldown behavior
    # is covered separately in test_scenario_target.py.
    with monkeypatch.context() as guard:
        guard.setattr('tests.bdd.world.target_url', lambda: 'http://synthetic.invalid')
        guard.setattr('tests.bdd.steps.person_retention.target_url', lambda: 'http://synthetic.invalid')
        guard.setattr('psycopg2.connect', forbidden)
        guard.setattr(world, 'administrator_of', lambda name: isolated_client)
        guard.setattr('app.services.organization_export_service.EXPORT_INTERVAL', timedelta(0))
        source = retention_setup(world, SimpleNamespace(getfixturevalue=forbidden), {**seed_data, 'org_a_id': rent_world['org'], 'user_a_admin_id': rent_world['admin']})
        try:
            context = next(source)
            repayment_only(world, context)
            review_person(world)
            repayment_binding(world)
            erase_recipient(world)
            restricted_recipient(world)
            w = reserve_privacy_case(world, seed_data, context, monkeypatch)
            if erase == 'anna':
                request_retained_anna(world, w)
                retained_repayment_export(world, w)
            else:
                request_incidental_eva(world, w)
                incidental_reason_export(world, w)
            preserved_privacy_snapshot(world, w)
        finally:
            source.close()
            world.run(isolated_client.aclose())


async def split_payer_world(api, seed, payers, *, two_units=False):
    """Hausgeld and reserve receipts booked before the plan, as in the unit correction world.

    A payment booked before the plan cannot be resolved by it, so the manager assigns the reserve part
    of the Hausgeld by hand (`assigned`, between zero and the payment). `None` leaves it to the plan, which
    then resolves it automatically. `payers` are (owner key, Hausgeld, assigned, reserve receipt or None).
    Plan 2025: costs 7,000.00 and reserve 6,000.00 over MEA 600/400, so Anna's Soll is 7,800.00 with a
    planned reserve of 3,600.00 and Bernd's 5,200.00 with 2,400.00.
    """
    w = _seed_weg(seed)
    if two_units:
        old = (await api.get('/api/ownership', params={'unit_id': w['u2']})).json()[0]
        response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2024-12-31'})
        assert response.status_code == 200, response.text
        response = await api.post('/api/ownership', json={'unit_id': w['u2'],
            'owner_profile_id': w['owner_a'], 'valid_from': '2025-01-01', 'mea_share': '1'})
        assert response.status_code == 201, response.text
    cash = {}
    for key, hausgeld, assigned, reserve in payers:
        local = {**w, 'owner_a': w[key]}
        cash[key] = await payment(api, local, hausgeld, kind='HAUSGELD_VORSCHUSS')
        if reserve:
            await payment(api, local, reserve)
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    w['run'] = report.json()['id']
    for key, hausgeld, assigned, reserve in payers:
        if assigned is not None:
            response = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
                'component': 'CONTRIBUTION', 'payment_id': cash[key], 'amount': assigned,
                'reason': 'Reserve part of the Hausgeld assigned by hand'})
            assert response.status_code == 201, response.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    w['cash'] = cash
    return w


async def unit_headroom(api, w, unit='u1', run=None):
    ledger = (await api.get(f"/api/weg-settlements/{run or w['run']}/reserve-ledger")).json()
    return next(row for row in ledger['contribution_headroom'] if row['unit_id'] == w[unit])['remaining']


async def ledger_contributions(api, w, run=None):
    return (await api.get(f"/api/weg-settlements/{run or w['run']}/reserve-ledger")).json()['contributions_total']


async def book_unit_correction(api, w, amount, *, unit='u1', run=None, status=201):
    response = await api.post(f"/api/weg-settlements/{run or w['run']}/reserve-ledger/overrides", json={
        'component': 'CONTRIBUTION', 'unit_id': w[unit], 'amount': amount, 'reason': 'Reconcile the unit reserve share'})
    assert response.status_code == status, response.text
    return response.json()


async def refused_unit_correction(api, w, amount, remaining, **kwargs):
    detail = (await book_unit_correction(api, w, amount, status=422, **kwargs))['detail']
    assert detail['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
    assert detail['message'] == f'Sie können dieser Einheit noch höchstens {remaining} € als Zuführung zuordnen.'


@pytest.mark.asyncio
@pytest.mark.parametrize('hausgeld,assigned,reserve,remaining,total', [
    # Soll 7,800.00, planned reserve 3,600.00, so 4,200.00 Hausgeld carries 1,938.46 of reserve. The total is
    # the owner's contribution once the headroom is used: R_c + min(Hausgeld part, planned - R_c) + (R - R_c).
    ('4200.00', None, '3600.00', '0.00', '3600.00'),
    ('4200.00', '1000.00', '3600.00', '0.00', '3600.00'),
    ('4200.00', '0.00', '3600.00', '0.00', '3600.00'),
    ('4200.00', '1000.00', '1000.00', '938.46', '2938.46'),
    ('6000.00', '0.00', '1800.00', '1800.00', '3600.00'),
    ('4200.00', '1000.00', None, '938.46', '1938.46'),
    ('7800.00', '2000.00', '1000.00', '1600.00', '4600.00'),
], ids=['plan-share', 'assigned-partly', 'assigned-zero', 'reserve-below-planned', 'room-binds',
        'hausgeld-only', 'excess-reserve'])
async def test_a_unit_contribution_never_exceeds_what_the_corrected_ledger_leaves(
        client_a_admin, seed_data, hausgeld, assigned, reserve, remaining, total):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [('owner_a', hausgeld, assigned, reserve)])
    assert await unit_headroom(api, w) == remaining
    if Decimal(remaining):
        await book_unit_correction(api, w, remaining)
    else:
        await refused_unit_correction(api, w, '1000.00', '0,00')
    await refused_unit_correction(api, w, '0.01', '0,00')
    assert await unit_headroom(api, w) == '0.00'
    assert await ledger_contributions(api, w) == total


@pytest.mark.asyncio
async def test_a_reserve_storno_and_a_net_refund_return_the_hausgeld_only_headroom(client_a_admin, seed_data):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [('owner_a', '4200.00', '1000.00', '3600.00')])
    # R_c = 3,600.00 fills the planned reserve, so nothing of the Hausgeld's 1,938.46 is left to assign.
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('0.00', '3600.00')
    receipt = next(row['payment_id'] for row in (await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")).json()['entries']
                   if row.get('payment_id') and row['amount'] == '3600.00')
    response = await api.post(f'/api/payments/{receipt}/reverse', json={'note': 'Synthetic duplicate'})
    assert response.status_code == 201, response.text
    # The Storno takes the receipt and its cap back: the Hausgeld alone, 1,938.46 - 1,000.00 still assignable.
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('938.46', '1000.00')
    await payment(api, w, '3500.00')
    # Net reserve 3,500.00: 3,500.00 + 1,000.00 - 3,600.00 = 900.00 of the Hausgeld part leaves, no room remains.
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('0.00', '3600.00')
    refund = await api.post('/api/payments', json={
        'bank_account_id': w['bank_giro'], 'owner_profile_id': w['owner_a'], 'direction': 'OUT', 'amount': '4000.00',
        'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENANTEIL', 'period_year': 2025, 'period_month': 2})
    assert refund.status_code == 201, refund.text
    assert (await api.post(f"/api/payments/{refund.json()['id']}/book")).status_code == 200
    # A net negative reserve adds nothing to R_c: the Hausgeld-only headroom is back, the refund stays.
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('938.46', '500.00')


@pytest.mark.asyncio
async def test_a_chain_of_unit_corrections_stays_inside_the_cap(client_a_admin, seed_data):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [('owner_a', '6000.00', '0.00', '1800.00')])
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides"
    original = (await book_unit_correction(api, w, '1800.00'))['id']
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('0.00', '3600.00')
    for amount, remaining, total in [('1000.00', '800.00', '2800.00'), ('1800.00', '0.00', '3600.00'), ('0.00', '1800.00', '1800.00')]:
        response = await api.post(f'{path}/{original}/reduce', json={'reduced_to': amount, 'reason': 'Chain of corrections'})
        assert response.status_code == 201, response.text
        assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == (remaining, total)
    await refused_unit_correction(api, w, '1800.01', '1.800,00')
    await book_unit_correction(api, w, '1800.00')
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('0.00', '3600.00')


@pytest.mark.asyncio
async def test_a_correction_in_a_sibling_run_of_the_same_period_uses_up_the_room(client_a_admin, seed_data):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [('owner_a', '6000.00', '0.00', '1800.00')])
    created = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert created.status_code == 201, created.text
    sibling = created.json()['id']
    await book_unit_correction(api, w, '1000.00')
    assert await unit_headroom(api, w, run=sibling) == '800.00'
    await refused_unit_correction(api, w, '800.01', '800,00', run=sibling)
    await book_unit_correction(api, w, '800.00', run=sibling)
    assert [await unit_headroom(api, w, run=each) for each in (w['run'], sibling)] == ['0.00', '0.00']
    assert [await ledger_contributions(api, w, run=each) for each in (w['run'], sibling)] == ['3600.00', '3600.00']


@pytest.mark.asyncio
async def test_a_split_payers_cap_leaves_the_other_owners_unit_alone(client_a_admin, seed_data):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [
        ('owner_a', '4200.00', '1000.00', '3600.00'), ('owner_b', '5200.00', '0.00', None)])
    # Bernd's 5,200.00 Hausgeld carries 2,400.00 of reserve (Soll 5,200.00, planned reserve 2,400.00).
    assert [await unit_headroom(api, w, unit=unit) for unit in ('u1', 'u2')] == ['0.00', '2400.00']
    await book_unit_correction(api, w, '2400.00', unit='u2')
    await refused_unit_correction(api, w, '1.00', '0,00', unit='u1')
    assert await ledger_contributions(api, w) == '6000.00'


@pytest.mark.asyncio
@pytest.mark.parametrize('reserve,first,second', [('3000.00', '1800.00', '1200.00'), ('6000.00', '0.00', '0.00')])
async def test_the_room_of_an_owner_with_two_units_is_split_by_the_plan_weights(
        client_a_admin, seed_data, reserve, first, second):
    api = client_a_admin
    # Anna owns both units: Soll 13,000.00, planned reserve 6,000.00 (3,600.00 and 2,400.00).
    # Her 7,000.00 Hausgeld carries 3,230.77 of reserve; R_c is 3,000.00 or 6,000.00.
    w = await split_payer_world(api, seed_data, [('owner_a', '7000.00', '0.00', reserve)], two_units=True)
    assert [await unit_headroom(api, w, unit=unit) for unit in ('u1', 'u2')] == [first, second]
    for unit, amount in (('u1', first), ('u2', second)):
        if Decimal(amount):
            await book_unit_correction(api, w, amount, unit=unit)
    assert await ledger_contributions(api, w) == '6000.00'


@pytest.mark.asyncio
async def test_a_run_without_its_own_plan_keeps_the_uncapped_headroom_like_its_ledger(client_a_admin, seed_data):
    api = client_a_admin
    w = await split_payer_world(api, seed_data, [('owner_a', '4200.00', '0.00', '3600.00')])
    assert (await unit_headroom(api, w), await ledger_contributions(api, w)) == ('0.00', '3600.00')
    # The first half-year has no plan of exactly its period: the covering plan serves the Hausgeld, but no
    # correction is made (Soll unknown for the run), so neither the ledger nor the headroom is capped.
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-06-30'})
    assert report.status_code == 201, report.text
    half = report.json()['id']
    assert (await unit_headroom(api, w, run=half), await ledger_contributions(api, w, run=half)) == ('1938.46', '3600.00')
    await book_unit_correction(api, w, '1938.46', run=half)
    assert await ledger_contributions(api, w, run=half) == '5538.46'


@pytest.mark.asyncio
async def test_database_guard_and_function_apply_the_cap_as_app_rw(client_a_admin, seed_data, app_rw_session):
    w = await split_payer_world(client_a_admin, seed_data, [('owner_a', '6000.00', '0.00', '1800.00')])
    values = {'org': seed_data['org_a_id'], 'actor': seed_data['user_a_admin_id'], 'property': w['property'],
              'run': w['run'], 'unit': w['u1']}
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(values['org']), 'actor': str(values['actor'])})
    assert await app_rw_session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'), values) == Decimal('1800.00')
    insert = text("""INSERT INTO reserve_ledger_entry
        (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,unit_id)
        VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',:amount,'Unit cap',:actor,:unit)""")
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(insert, {**values, 'amount': Decimal('1800.01')})
    assert refused.value.orig.sqlstate == '23514'
    assert refused.value.orig.__cause__.constraint_name == 'reserve_contribution_exceeds_booked'


@pytest.mark.asyncio
async def test_the_headroom_revision_downgrade_restores_the_uncapped_function(migrator_session):
    from importlib import import_module
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = import_module('migrations.versions.0222_reserve_headroom_covered_reserve')
    signature = 'public.reserve_contribution_headroom(uuid,uuid,uuid)'
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    privileges = text('SELECT proacl::text FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)')

    def run(step, sync_session):
        with Operations.context(MigrationContext.configure(sync_session.connection())):
            step()

    savepoint = await migrator_session.begin_nested()
    try:
        current = await migrator_session.scalar(definition, {'signature': signature})
        acl = await migrator_session.scalar(privileges, {'signature': signature})
        assert 'RUECKLAGENANTEIL' in current
        await migrator_session.run_sync(lambda sync: run(migration.downgrade, sync))
        previous = await migrator_session.scalar(definition, {'signature': signature})
        assert 'RUECKLAGENANTEIL' not in previous and 'corrected_at IS NULL' in previous
        assert await migrator_session.scalar(privileges, {'signature': signature}) == acl
        await migrator_session.run_sync(lambda sync: run(migration.upgrade, sync))
        assert await migrator_session.scalar(definition, {'signature': signature}) == current
        assert await migrator_session.scalar(privileges, {'signature': signature}) == acl
    finally:
        await savepoint.rollback()


# ---------------------------------------------------------------------------
# A correction draft takes back its own reserve-ledger entries (#1143)
#
# Hand figures of the issue: one owner, Hausgeld-Soll 12.000,00 € in 2025; 2025 booked Hausgeld 11.000,00 € and Rücklagenanteil
# 1.000,00 €, so the Jahresabrechnung 2025 takes 1.000,00 € out of the reserve and closes at 0,00 € (paid 12.000,00 €). The Kostenbeleg
# K of 1.000,00 € is confirmed and has no payment (no statement charges it), the Beschluss B is accepted. The funding of K is
# `reserve_funded_amount`: an Entnahmekorrektur adds its amount, a Sonstige Korrektur takes it away (a negative one adds).
# ---------------------------------------------------------------------------
TAKE_BACK_REASON = 'Versehentlich erfasst'
INHERITED_SENTENCE = 'Diese Korrektur gehört zu einer finalisierten Abrechnung und kann hier nicht zurückgenommen werden.'
PAYMENT_LINK_SENTENCE = 'Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden.'
FINALIZED_SENTENCE = 'Die Rücklage dieses Zeitraums ist finalisiert.'
ALREADY_TAKEN_BACK_SENTENCE = 'Diese Korrektur ist bereits vollständig aufgehoben. Es ist kein Restbetrag mehr vorhanden.'
# What a correction draft with reserve-ledger entries of its own says when it cannot be deleted (#1137, #1178): it names only
# steps the Rücklagenbuch offers on its entries, with the labels of its buttons, and what it refuses. Written by hand, word for word;
# an ordinary WEG draft keeps its own sentence.
CORRECTION_LEDGER_BASE = 'Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht werden.'
CORRECTION_LEDGER_LINK = ('Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden; '
                          'der Korrekturentwurf kann nur mit ihr finalisiert werden.')


def correction_ledger_refusal(message):
    return {'code': 'SETTLEMENT_DELETE_HAS_LEDGER', 'message': message}


# An Entnahmekorrektur or a Sonstige Korrektur offers „Korrektur zurücknehmen“, a Zuführungskorrektur „Korrektur ändern / löschen“.
CORRECTION_LEDGER_TAKE_BACK = correction_ledger_refusal(
    CORRECTION_LEDGER_BASE + ' Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit '
    '„Korrektur zurücknehmen“ auf und finalisieren Sie danach den Korrekturentwurf.')
CORRECTION_LEDGER_REDUCE = correction_ledger_refusal(
    CORRECTION_LEDGER_BASE + ' Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit '
    '„Korrektur ändern / löschen“ auf und finalisieren Sie danach den Korrekturentwurf.')
# Every entry is taken back, or none offers a step (an opening of a legacy draft): only finalizing is left.
CORRECTION_LEDGER_FINALIZE = correction_ledger_refusal(CORRECTION_LEDGER_BASE + ' Finalisieren Sie den Korrekturentwurf.')
# A link of a booked payment (FUNDING) stays: the draft can only be finalized with it; the other entries keep their steps.
CORRECTION_LEDGER_LINK_ONLY = correction_ledger_refusal(CORRECTION_LEDGER_BASE + ' ' + CORRECTION_LEDGER_LINK)
CORRECTION_LEDGER_LINK_AND_BOTH = correction_ledger_refusal(
    CORRECTION_LEDGER_BASE + ' Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im Rücklagenbuch mit '
    '„Korrektur zurücknehmen“ oder „Korrektur ändern / löschen“ auf. ' + CORRECTION_LEDGER_LINK)
CORRECTION_LEDGER_LINK_AND_REDUCE = correction_ledger_refusal(
    CORRECTION_LEDGER_BASE + ' Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im Rücklagenbuch mit '
    '„Korrektur ändern / löschen“ auf. ' + CORRECTION_LEDGER_LINK)


def exceeds_sentence(excess):
    return (f'Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs ({excess}) übersteigen die verbleibenden '
            'Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.')


def evidence_body(w, component, amount, reason='Erfasst'):
    return {'component': component, 'amount': amount, 'reason': reason, 'cost_entry_id': w['cost'], 'register_entry_id': w['register']}


async def make_cost(api, w, gross='1000.00', number='Dachrinne'):
    """The confirmed Kostenbeleg K without a payment, copied from the seed cost, and the accepted Beschluss B."""
    seed_cost = (await api.get(f"/api/cost-entries/{w['ce_garten']}")).json()
    response = await api.post('/api/cost-entries', json={
        **{key: seed_cost[key] for key in ('property_id', 'cost_category_id', 'invoice_date', 'service_period_from',
            'service_period_to', 'owner_distribution_key', 'tenant_distribution_key', 'tenant_apportionable')},
        'gross_amount': gross, 'document_number': number})
    assert response.status_code == 201, response.text
    cost = response.json()['id']
    assert (await api.post(f'/api/cost-entries/{cost}/confirm')).status_code == 200
    return cost


async def take_back_world(api, seed):
    """The Jahresabrechnung 2025 finalized (closing 0,00 €), K and B, and the correction draft of the statement."""
    from tests.test_weg_finalize_previous_correction_draft import finalized_2025
    from tests.test_weg_standing_statement import correction
    w = await finalized_2025(api, seed)
    w['cost'] = await make_cost(api, w)
    evidence = await reserve_evidence(api, {**w})
    w['register'] = evidence['reserve_register_entry_id']
    w['draft'] = await correction(api, w['root'])
    return w


def declared(w):
    """The data basis of a statement that has K: the Kostenbeleg is declared „im Jahr nicht gezahlt“, so it is charged to nobody."""
    return {**paid(w), 'cost_payments': [{'cost_entry_id': w['cost']}]}


async def finalize_declared(api, w, run):
    values = declared(w)
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    return response.json()


async def ledger_of(api, run):
    response = await api.get(f'/api/weg-settlements/{run}/reserve-ledger')
    assert response.status_code == 200, response.text
    return response.json()


async def add_entry(api, w, run, component, amount, reason='Erfasst'):
    response = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json=evidence_body(w, component, amount, reason))
    assert response.status_code == 201, response.text
    return response.json()['id']


async def take_back(api, run, entry, reason=TAKE_BACK_REASON):
    return await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides/{entry}/delete', json={'reason': reason})


async def funding_of(session, seed, cost):
    """The net funding of the cost chain, as the guard sees it."""
    from uuid import UUID
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    await session.execute(text("SELECT set_config('app.current_user_id',:actor,true), set_config('app.current_org_id',:org,true)"),
        {'actor': str(seed['user_a_admin_id']), 'org': str(seed['org_a_id'])})
    return await ReserveLedgerRepository(session, seed['org_a_id']).funded_amount(UUID(cost))


def own_rows(ledger):
    return [row for row in ledger['entries'] if row['kind'] == 'OVERRIDE']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_correction_draft_takes_back_its_own_corrections_one_by_one_in_the_order_the_funding_allows(
        client_a_admin, seed_data, app_rw_session):
    """Rows (a) and (b) of the issue: Endbestand and the funding of K after each step."""
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    assert (await ledger_of(api, draft))['closing_balance'] == '0.00'
    assert await funding_of(app_rw_session, seed, w['cost']) == Decimal('0.00')
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-100.00', Decimal('100.00'))
    negative = await add_entry(api, w, draft, 'ADJUSTMENT', '-50.00')
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-150.00', Decimal('150.00'))
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-120.00', Decimal('120.00'))
    assert ledger['overdrawn'] is True
    # Each of the three own corrections offers a take-back; the corrections of nothing else do.
    assert [row['can_take_back'] for row in own_rows(ledger)] == [True, True, True]

    taken = await take_back(api, draft, negative)
    assert taken.status_code == 201, taken.text
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-70.00', Decimal('70.00'))
    counter = next(row for row in own_rows(ledger) if row['id'] == taken.json()['id'])
    assert (counter['component'], counter['amount'], counter['reverses_entry_id'], counter['reason']) == (
        'ADJUSTMENT', '50.00', negative, TAKE_BACK_REASON)
    assert (counter['cost_entry_id'], counter['register_entry_id']) == (w['cost'], w['register'])
    original = next(row for row in own_rows(ledger) if row['id'] == negative)
    assert original['can_take_back'] is False and counter['can_take_back'] is False

    before = len(own_rows(ledger))
    refused = await take_back(api, draft, withdrawal)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence('30,00 €')}
    ledger = await ledger_of(api, draft)
    assert len(own_rows(ledger)) == before and await funding_of(app_rw_session, seed, w['cost']) == Decimal('70.00')

    assert (await take_back(api, draft, positive)).status_code == 201
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-100.00', Decimal('100.00'))
    assert (await take_back(api, draft, withdrawal)).status_code == 201
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total']) == ('0.00', '0.00', '0.00')
    assert await funding_of(app_rw_session, seed, w['cost']) == Decimal('0.00')
    assert len(own_rows(ledger)) == 6 and not any(row['can_take_back'] for row in own_rows(ledger))


async def take_back_report_world(api, seed):
    """A finalized Vermögensbericht 2025 that computes its own ledger (no Jahresabrechnung of the period), K, B and its correction draft."""
    from tests.test_weg_correction_draft_deletion import asset_values
    from tests.test_weg_draft_deletion import asset_draft
    from tests.test_weg_standing_statement import correction
    w = _seed_weg(seed)
    w['cost'] = await make_cost(api, w)
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    run = await asset_draft(api, w, 2025)
    await attest_fixture(api, 'settlement', run, asset_values(w))
    finalized = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=asset_values(w))
    assert finalized.status_code == 200, finalized.text
    w['root'] = run
    w['draft'] = await correction(api, run)
    return w


async def take_back_ordinary_world(api, seed):
    """A Jahresabrechnung draft of 2025 with no finalized statement: K, B and the draft itself."""
    w = await reserve_world(api, seed)
    w['cost'] = await make_cost(api, w)
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    w['draft'] = w['run']
    return w


async def world_of(api, seed, family):
    return await {'statement': take_back_world, 'report': take_back_report_world, 'ordinary': take_back_ordinary_world}[family](api, seed)


async def counters_of(api, run, entry):
    return [row for row in own_rows(await ledger_of(api, run)) if row.get('reverses_entry_id') == entry]


async def audit_events(session, run, action):
    return (await session.execute(text("""SELECT payload_diff,actor_user_id FROM audit_event
        WHERE entity_id=CAST(:run AS uuid) AND action=:action ORDER BY occurred_at"""), {'run': run, 'action': action})).all()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['statement', 'report', 'ordinary'])
@pytest.mark.parametrize('kind', ['withdrawal', 'negative adjustment', 'positive adjustment'])
async def test_each_own_correction_is_taken_back_by_one_counter_entry_on_every_kind_of_draft(
        client_a_admin, seed_data, migrator_session, family, kind):
    """A correction draft of a Jahresabrechnung and of a Vermögensbericht that computes its own ledger, and an ordinary draft."""
    api = client_a_admin
    w = await world_of(api, seed_data, family)
    draft = w['draft']
    start = Decimal((await ledger_of(api, draft))['closing_balance'])
    component, amount, added = {'withdrawal': ('WITHDRAWAL', '100.00', Decimal('-100.00')),
        'negative adjustment': ('ADJUSTMENT', '-50.00', Decimal('-50.00')),
        'positive adjustment': ('ADJUSTMENT', '30.00', Decimal('30.00'))}[kind]
    kept = Decimal('0.00')
    if kind == 'positive adjustment':
        # A positive Sonstige Korrektur lowers what the receipt's withdrawals are; it needs an Entnahmekorrektur to relate to.
        await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
        kept = Decimal('-100.00')
    entry = await add_entry(api, w, draft, component, amount)
    assert Decimal((await ledger_of(api, draft))['closing_balance']) == start + kept + added
    taken = await take_back(api, draft, entry)
    assert taken.status_code == 201, taken.text
    ledger = await ledger_of(api, draft)
    assert Decimal(ledger['closing_balance']) == start + kept
    counters = await counters_of(api, draft, entry)
    assert len(counters) == 1 and counters[0]['id'] == taken.json()['id']
    assert (counters[0]['component'], Decimal(counters[0]['amount']), counters[0]['reason']) == (component, -Decimal(amount), TAKE_BACK_REASON)
    assert (counters[0]['cost_entry_id'], counters[0]['register_entry_id']) == (w['cost'], w['register'])
    assert next(row for row in own_rows(ledger) if row['id'] == entry)['can_take_back'] is False
    events = await audit_events(migrator_session, draft, 'reserve.override_reversed')
    assert len(events) == 1 and events[0].actor_user_id == seed_data['user_a_admin_id']
    assert events[0].payload_diff == {'entry_id': counters[0]['id'], 'reverses_entry_id': entry, 'component': component,
        'amount': format(-Decimal(amount), '.2f'), 'cost_entry_id': w['cost'], 'reason': TAKE_BACK_REASON}
    assert await audit_events(migrator_session, draft, 'reserve.contribution_reduced') == []


async def inherited_world(api, seed, amount='100.00'):
    """A Jahresabrechnung 2025 with an Entnahmekorrektur of its own, finalized, and the correction draft of it: the entry is inherited."""
    from tests.test_weg_finalize_previous_correction_draft import plan
    from tests.test_weg_standing_statement import correction, statement
    w = _seed_weg(seed)
    w['plan_2025'] = await plan(api, w, 2025, '16000.00')
    await payment(api, w, '11000.00', kind='HAUSGELD_VORSCHUSS', when='2025-02-01')
    await payment(api, w, '1000.00', when='2025-02-01')
    w['cost'] = await make_cost(api, w)
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    w['root'] = await statement(api, w, 2025, plan=w['plan_2025'], finalized=False)
    w['inherited'] = await add_entry(api, w, w['root'], 'WITHDRAWAL', amount)
    await finalize_declared(api, w, w['root'])
    w['draft'] = await correction(api, w['root'])
    return w


async def insert_counter(session, seed, run, entry, *, component, amount, reason='Direct take-back', date_='2025-12-31'):
    """INSERT a counter-entry of `entry` as `app_rw`, so that only the guard decides; the constraint it names, None when it accepts."""
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(seed['org_a_id']), 'actor': str(seed['user_a_admin_id'])})
    original = (await session.execute(text("""SELECT property_id,cost_entry_id,register_entry_id,unit_id,payment_id
        FROM reserve_ledger_entry WHERE id=CAST(:entry AS uuid)"""), {'entry': entry})).one()
    try:
        async with session.begin_nested():
            await session.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,cost_entry_id,register_entry_id,
                 unit_id,reverses_entry_id)
                VALUES (:org,:property,CAST(:run AS uuid),:day,:component,:amount,:reason,:actor,:cost,:register,:unit,CAST(:entry AS uuid))"""),
                {'org': seed['org_a_id'], 'actor': seed['user_a_admin_id'], 'property': original.property_id, 'run': run,
                 'day': date.fromisoformat(date_), 'component': component, 'amount': Decimal(amount), 'reason': reason,
                 'cost': original.cost_entry_id, 'register': original.register_entry_id, 'unit': original.unit_id, 'entry': entry})
    except DBAPIError as refused:
        assert refused.orig.sqlstate == '23514'
        return refused.orig.__cause__.constraint_name
    return None


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('route', ['delete', 'reduce'])
async def test_an_inherited_correction_cannot_be_taken_back_by_the_correction_draft(
        client_a_admin, seed_data, app_rw_session, route):
    api = client_a_admin
    w = await inherited_world(api, seed_data)
    ledger = await ledger_of(api, w['draft'])
    inherited = next(row for row in own_rows(ledger) if row['id'] == w['inherited'])
    assert inherited['can_take_back'] is False
    url = f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{w['inherited']}/{route}"
    refused = await api.post(url, json={'reason': TAKE_BACK_REASON, **({'reduced_to': '0.00'} if route == 'reduce' else {})})
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_PERIOD_FINALIZED', 'message': INHERITED_SENTENCE}
    assert await counters_of(api, w['draft'], w['inherited']) == []
    # The guard decides the same, with the constraint of its own.
    assert await insert_counter(app_rw_session, seed_data, w['draft'], w['inherited'], component='WITHDRAWAL', amount='-100.00') == 'reserve_correction_inherited'


@pytest.mark.asyncio
async def test_an_entry_that_a_finalized_vermoegensbericht_lists_is_not_taken_back_while_the_jahresabrechnung_is_a_draft(
        client_a_admin, seed_data, app_rw_session):
    from tests.test_weg_correction_draft_deletion import asset_values
    from tests.test_weg_draft_deletion import asset_draft
    api = client_a_admin
    w = await take_back_ordinary_world(api, seed_data)
    entry = await add_entry(api, w, w['run'], 'WITHDRAWAL', '100.00')
    assert next(row for row in own_rows(await ledger_of(api, w['run'])) if row['id'] == entry)['can_take_back'] is True
    # The Vermögensbericht of the period computes its own ledger while the Jahresabrechnung is a draft, and lists the entry.
    report = await asset_draft(api, w, 2025)
    await attest_fixture(api, 'settlement', report, asset_values(w))
    finalized = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=asset_values(w))
    assert finalized.status_code == 200, finalized.text
    listed = [row.get('id') for row in (await ledger_of(api, report))['entries']]
    assert entry in listed
    refused = await take_back(api, w['run'], entry)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_PERIOD_FINALIZED', 'message': INHERITED_SENTENCE}
    assert next(row for row in own_rows(await ledger_of(api, w['run'])) if row['id'] == entry)['can_take_back'] is False
    assert await counters_of(api, w['run'], entry) == []
    assert await insert_counter(app_rw_session, seed_data, w['run'], entry, component='WITHDRAWAL', amount='-100.00') in (
        'reserve_period_finalized', 'reserve_correction_inherited')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_payment_link_is_not_taken_back_and_nothing_is_written(client_a_admin, seed_data, app_rw_session):
    """A FUNDING is 0,00 € and repeats the payment's own Kostenbeleg and Beschluss; a counter-entry of one is impossible."""
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    evidence = {'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register']}
    cash = await payment(api, w, '300.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    linked = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides", json={
        'component': 'FUNDING', 'amount': '0.00', 'reason': 'Ausgeführte Reparatur', 'payment_id': cash,
        'cost_entry_id': w['cost'], 'register_entry_id': w['register']})
    assert linked.status_code == 201, linked.text
    link = linked.json()['id']
    before = await ledger_of(api, w['draft'])
    for route, body in (('delete', {}), ('reduce', {'reduced_to': '0.00'})):
        refused = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{link}/{route}",
                                 json={'reason': TAKE_BACK_REASON, **body})
        assert refused.status_code == 422, refused.text
        assert refused.json()['detail'] == {'code': 'RESERVE_INPUT_INVALID', 'message': PAYMENT_LINK_SENTENCE}
    assert await ledger_of(api, w['draft']) == before
    assert await insert_counter(app_rw_session, seed_data, w['draft'], link, component='WITHDRAWAL', amount='0.00') in (
        'reserve_contribution_reduction_invalid', 'reserve_amount_invalid', 'reserve_correction_already_zero')


@pytest.mark.asyncio
async def test_a_payment_assignment_is_not_taken_back_either(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await unit_correction_world(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}/reserve-ledger"
    ledger = (await api.get(path)).json()
    assignment = next(row['id'] for row in ledger['entries'] if row.get('payment_id') == w['cash'] and row.get('id'))
    refused = await take_back(api, w['run'], assignment)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_INPUT_INVALID', 'message': PAYMENT_LINK_SENTENCE}
    assert (await api.get(path)).json() == ledger
    assert await insert_counter(app_rw_session, seed_data, w['run'], assignment, component='CONTRIBUTION', amount='-1.00') == 'reserve_contribution_reduction_invalid'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_counter_entry_and_an_entry_taken_back_are_refused_with_the_sentences_of_today(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    entry = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    counter = (await take_back(api, draft, entry)).json()['id']
    # A counter-entry is no entry to take back.
    refused = await take_back(api, draft, counter)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_INPUT_INVALID',
        'message': 'Sie können nur eine Zuführungskorrektur mit Einheitenbezug ändern oder löschen.'}
    assert await insert_counter(app_rw_session, seed_data, draft, counter, component='WITHDRAWAL', amount='100.00') == 'reserve_contribution_reduction_invalid'
    # An entry that is taken back to zero has nothing left.
    again = await take_back(api, draft, entry)
    assert again.status_code == 422, again.text
    assert again.json()['detail'] == {'code': 'RESERVE_AMOUNT_INVALID', 'message': ALREADY_TAKEN_BACK_SENTENCE}
    assert await insert_counter(app_rw_session, seed_data, draft, entry, component='WITHDRAWAL', amount='-100.00') == 'reserve_correction_already_zero'
    assert len(await counters_of(api, draft, entry)) == 1


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('reason', [None, '', '   '])
async def test_a_take_back_needs_a_reason_in_the_service_and_in_the_guard(client_a_admin, seed_data, app_rw_session, reason):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '-50.00')
    url = f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{entry}/delete"
    refused = await api.post(url, json={} if reason is None else {'reason': reason})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail']['code'] == 'RESERVE_CORRECTION_REASON_REQUIRED'
    assert await counters_of(api, w['draft'], entry) == []
    assert await insert_counter(app_rw_session, seed_data, w['draft'], entry, component='ADJUSTMENT', amount='50.00',
                                reason=reason or '') == 'reserve_correction_reason_required'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('component,amount,partial', [('WITHDRAWAL', '100.00', '-40.00'), ('ADJUSTMENT', '-50.00', '20.00')])
async def test_a_partial_change_of_a_withdrawal_or_adjustment_is_refused_in_the_service_and_in_the_guard(
        client_a_admin, seed_data, app_rw_session, component, amount, partial):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], component, amount)
    refused = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{entry}/reduce",
                             json={'reduced_to': '40.00', 'reason': 'Teilweise'})
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_INPUT_INVALID',
        'message': 'Sie können nur eine Zuführungskorrektur mit Einheitenbezug ändern oder löschen.'}
    assert await counters_of(api, w['draft'], entry) == []
    assert await insert_counter(app_rw_session, seed_data, w['draft'], entry, component=component, amount=partial) == 'reserve_amount_invalid'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_run_that_is_finalized_meanwhile_refuses_the_take_back_in_the_service_and_in_the_guard(
        client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    assert (await take_back(api, w['draft'], entry)).status_code == 201
    await finalize_declared(api, w, w['draft'])
    other = await add_entry_after_finalization(api, w, w['draft'])
    refused = await take_back(api, w['draft'], entry)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_PERIOD_FINALIZED', 'message': FINALIZED_SENTENCE}
    assert other.status_code == 409
    assert await insert_counter(app_rw_session, seed_data, w['draft'], entry, component='WITHDRAWAL', amount='100.00') == 'reserve_period_finalized'


async def add_entry_after_finalization(api, w, run):
    return await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json=evidence_body(w, 'WITHDRAWAL', '1.00'))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_funding_order_holds_when_the_relying_correction_belongs_to_another_run(client_a_admin, seed_data, app_rw_session):
    """A positive Sonstige Korrektur of the draft of 2026 relies on the Entnahmekorrektur of the correction draft of 2025."""
    from tests.test_weg_finalize_previous_correction_draft import with_2026
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    withdrawal = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    await with_2026(api, w)
    other = await api.post(f"/api/weg-settlements/{w['run_2026']}/reserve-ledger/overrides",
                           json={**evidence_body(w, 'ADJUSTMENT', '30.00'), 'reason': 'Aus dem Jahr 2026'})
    assert other.status_code == 201, other.text
    assert await funding_of(app_rw_session, seed_data, w['cost']) == Decimal('70.00')
    refused = await take_back(api, w['draft'], withdrawal)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence('30,00 €')}
    assert await counters_of(api, w['draft'], withdrawal) == []
    assert await insert_counter(app_rw_session, seed_data, w['draft'], withdrawal, component='WITHDRAWAL',
                                amount='-100.00') == 'reserve_adjustment_exceeds_withdrawals'
    # Taken back first, the withdrawal goes.
    assert (await take_back(api, w['run_2026'], other.json()['id'])).status_code == 201
    assert (await take_back(api, w['draft'], withdrawal)).status_code == 201


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_sibling_cost_funding_does_not_change_the_adjustment_limit(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    sibling = {**w, 'cost': await make_cost(api, w, number='Garage')}
    await add_entry(api, sibling, w['draft'], 'WITHDRAWAL', '900.00')
    entries = await out_of_order_entries(api, w, w['draft'])
    await correct_cost(api, w['cost'], gross_amount='100.00')
    assert (await take_back(api, w['draft'], entries['A'])).json()['detail'] == funding_refusal('0,00 €')
    assert await funding_of(app_rw_session, seed_data, sibling['cost']) == Decimal('900.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_partial_room_refuses_the_whole_adjustment_with_the_exact_german_amount(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    await add_entry(api, w, draft, 'WITHDRAWAL', '300.00')
    adjustment = await add_entry(api, w, draft, 'ADJUSTMENT', '120.00')
    await add_entry(api, w, draft, 'WITHDRAWAL', '50.00')
    lowered = await correct_cost(api, w['cost'], gross_amount='100.00')
    refused = await take_back(api, draft, adjustment)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == funding_refusal('70,00 €', '120,00 €')
    assert await funding_of(app_rw_session, seed_data, lowered) == Decimal('230.00')
    assert await counters_of(api, draft, adjustment) == []
    assert await insert_counter(app_rw_session, seed_data, draft, adjustment, component='ADJUSTMENT',
                                amount='-120.00') == 'reserve_payout_evidence_required'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_cost_entry_that_was_corrected_after_the_entry_was_written_does_not_trap_it(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    withdrawal = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    corrected = await api.post(f"/api/cost-entries/{w['cost']}/correction", json={'document_number': 'Dachrinne berichtigt'})
    assert corrected.status_code == 201, corrected.text
    assert (await api.post(f"/api/cost-entries/{corrected.json()['id']}/confirm")).status_code == 200
    # The entry names the cost entry that stands no more; it can still be added to no further, but it can be taken back.
    assert await funding_of(app_rw_session, seed_data, corrected.json()['id']) == Decimal('100.00')
    taken = await take_back(api, w['draft'], withdrawal)
    assert taken.status_code == 201, taken.text
    assert await funding_of(app_rw_session, seed_data, corrected.json()['id']) == Decimal('0.00')
    assert (await ledger_of(api, w['draft']))['closing_balance'] == '0.00'


async def correct_cost(api, cost, **fields):
    """The Kostenbeleg corrected and confirmed as the user does it; the id of the item that counts from then on."""
    corrected = await api.post(f'/api/cost-entries/{cost}/correction', json=fields)
    assert corrected.status_code == 201, corrected.text
    assert (await api.post(f"/api/cost-entries/{corrected.json()['id']}/confirm")).status_code == 200
    return corrected.json()['id']


def funding_refusal(headroom, amount='400,00 €'):
    return {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED',
        'message': f'Die Rücknahme ist nicht möglich: Sie würde die Entnahmen dieses Kostenbelegs um {amount} erhöhen; zulässig sind noch höchstens {headroom}.'}


def withdrawals_refusal(excess):
    return {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence(excess)}


async def out_of_order_entries(api, w, draft):
    """State S of #1167: net funding 500,00 €, from W1 500, A +400, W2 400."""
    return {
        'W1': await add_entry(api, w, draft, 'WITHDRAWAL', '500.00'),
        'A': await add_entry(api, w, draft, 'ADJUSTMENT', '400.00'),
        'W2': await add_entry(api, w, draft, 'WITHDRAWAL', '400.00'),
    }


async def take_back_rows(session, draft):
    rows = (await session.execute(text("""SELECT id::text,to_jsonb(r) FROM reserve_ledger_entry r
        WHERE settlement_run_id=CAST(:run AS uuid)"""), {'run': draft})).all()
    return dict(rows)


async def check_take_back(api, draft, entry, refusal, session):
    """An accepted step appends exactly one counter and audit event; refused steps leave both unchanged."""
    before = await take_back_rows(session, draft)
    events = await audit_events(session, draft, 'reserve.override_reversed')
    response = await take_back(api, draft, entry)
    after = await take_back_rows(session, draft)
    later_events = await audit_events(session, draft, 'reserve.override_reversed')
    assert all(after.get(key) == row for key, row in before.items())
    if refusal is not None:
        assert (response.status_code, response.json().get('detail')) == (422, refusal)
        assert before == after
        assert later_events == events
    else:
        assert response.status_code == 201, response.text
        counter_id = response.json()['id']
        assert set(after) - set(before) == {counter_id}
        counter, original = after[counter_id], before[entry]
        assert counter['reverses_entry_id'] == entry
        assert Decimal(str(counter['amount'])) == -Decimal(str(original['amount']))
        for field in ('component', 'cost_entry_id', 'register_entry_id'):
            assert counter[field] == original[field]
        assert len(later_events) == len(events) + 1
        assert sum(event.payload_diff['entry_id'] == counter_id for event in later_events) == 1


async def assert_funding_and_closing(api, w, session, seed, expected):
    funding = await funding_of(session, seed, w['cost'])
    assert funding == Decimal(expected)
    assert Decimal((await ledger_of(api, w['draft']))['closing_balance']) == -Decimal(expected)
    return funding


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['service', 'guard'])
async def test_an_out_of_order_take_back_cannot_exceed_funding_before_the_adjustment(
        client_a_admin, seed_data, app_rw_session, migrator_session, boundary):
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    entries = await out_of_order_entries(api, w, draft)
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    lowered = await correct_cost(api, w['cost'], gross_amount='100.00')
    w['cost'] = lowered
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    if boundary == 'service':
        await check_take_back(api, draft, entries['A'], funding_refusal('0,00 €'), migrator_session)
    else:
        before = await take_back_rows(migrator_session, draft)
        events = await audit_events(migrator_session, draft, 'reserve.override_reversed')
        assert await insert_counter(app_rw_session, seed, draft, entries['A'], component='ADJUSTMENT',
                                    amount='-400.00') == 'reserve_payout_evidence_required'
        assert await take_back_rows(migrator_session, draft) == before
        assert await audit_events(migrator_session, draft, 'reserve.override_reversed') == events
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    for key, expected in (('W2', '100.00'), ('A', '500.00'), ('W1', '0.00')):
        await check_take_back(api, draft, entries[key], None, migrator_session)
        await assert_funding_and_closing(api, w, app_rw_session, seed, expected)


# Hand values for state S. The ceiling is 500 after correction and 1000 without it.
@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('gross,order,steps', [
    ('100.00', ('A', 'W1', 'W2'), [('500.00', funding_refusal('0,00 €')), ('0.00', None), ('0.00', withdrawals_refusal('400,00 €'))]),
    ('100.00', ('A', 'W2', 'W1'), [('500.00', funding_refusal('0,00 €')), ('100.00', None), ('100.00', withdrawals_refusal('400,00 €'))]),
    ('100.00', ('W1', 'A', 'W2'), [('0.00', None), ('400.00', None), ('0.00', None)]),
    ('100.00', ('W1', 'W2', 'A'), [('0.00', None), ('0.00', withdrawals_refusal('400,00 €')), ('400.00', None)]),
    ('100.00', ('W2', 'A', 'W1'), [('100.00', None), ('500.00', None), ('0.00', None)]),
    ('100.00', ('W2', 'W1', 'A'), [('100.00', None), ('100.00', withdrawals_refusal('400,00 €')), ('500.00', None)]),
    ('1000.00', ('A', 'W1', 'W2'), [('900.00', None), ('400.00', None), ('0.00', None)]),
    ('1000.00', ('W2', 'A', 'W1'), [('100.00', None), ('500.00', None), ('0.00', None)]),
], ids=['A-W1-W2', 'A-W2-W1', 'W1-A-W2', 'W1-W2-A', 'W2-A-W1', 'W2-W1-A',
        'uncorrected-A-first', 'uncorrected-W2-first'])
async def test_every_order_of_take_backs_keeps_funding_between_zero_and_the_amount_before_the_adjustment(
        client_a_admin, seed_data, app_rw_session, migrator_session, gross, order, steps):
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    entries = await out_of_order_entries(api, w, draft)
    if gross != '1000.00':
        w['cost'] = await correct_cost(api, w['cost'], gross_amount=gross)
    previous = await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    for key, (expected, refusal) in zip(order, steps, strict=True):
        # Probe the guard from the very same state, then let the API make the lasting change.
        probe = await app_rw_session.begin_nested()
        try:
            constraint = await insert_counter(app_rw_session, seed, draft, entries[key],
                component='ADJUSTMENT' if key == 'A' else 'WITHDRAWAL',
                amount='-500.00' if key == 'W1' else '-400.00')
            assert constraint == (refusal['code'].lower() if refusal else None)
        finally:
            await probe.rollback()
        await check_take_back(api, draft, entries[key], refusal, migrator_session)
        funding = await assert_funding_and_closing(api, w, app_rw_session, seed, expected)
        assert funding >= 0
        if refusal is None and funding > previous:
            assert funding <= max(Decimal(gross), Decimal('500.00'))
        previous = funding


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_taking_back_a_negative_adjustment_lowers_a_funding_above_a_lowered_gross_amount(
        client_a_admin, seed_data, app_rw_session, migrator_session):
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '500.00')
    adjustment = await add_entry(api, w, draft, 'ADJUSTMENT', '-100.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    await assert_funding_and_closing(api, w, app_rw_session, seed, '600.00')
    await check_take_back(api, draft, adjustment, None, migrator_session)
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    await check_take_back(api, draft, withdrawal, None, migrator_session)
    await assert_funding_and_closing(api, w, app_rw_session, seed, '0.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('correction', ['open', 'rejected', 'raised'])
async def test_only_a_confirmed_raise_moves_the_take_back_bound(
        client_a_admin, seed_data, app_rw_session, correction):
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    entries = await out_of_order_entries(api, w, w['draft'])
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    response = await api.post(f"/api/cost-entries/{w['cost']}/correction", json={'gross_amount': '2000.00'})
    assert response.status_code == 201, response.text
    raised = response.json()['id']
    assert response.json()['status'] == 'needs_review'
    if correction == 'rejected':
        assert (await api.post(f'/api/cost-entries/{raised}/reject')).status_code == 200
    elif correction == 'raised':
        assert (await api.post(f'/api/cost-entries/{raised}/confirm')).status_code == 200
        assert (await take_back(api, w['draft'], entries['A'])).status_code == 201
        await assert_funding_and_closing(api, w, app_rw_session, seed, '900.00')
        return
    refused = await take_back(api, w['draft'], entries['A'])
    assert (refused.status_code, refused.json()['detail']) == (422, funding_refusal('0,00 €'))
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('history,steps', [
    ('W900 -W900 W500 A400 W400 K100', [('A400', 500, '0,00 €')]),
    ('P900 S W500 A400 W400 K100', [('A400', 500, '0,00 €')]),
    ('W500 A400 W400 B400 K100', [('A400', 500, None), ('B400', 500, '0,00 €')]),
    ('W500 A400 W400 B400 K100', [('B400', 500, None), ('A400', 500, '0,00 €')]),
    ('W500 A400 P400 K100', [('A400', 500, '0,00 €'), ('W500', 0, None), ('A400', 400, None)]),
    ('W100 K80 A30', [('A30', 100, None), ('W100', 0, None)]),
    ('W400 A400 P300 K100', [('A400', 300, '100,00 €')]),
    ('W100 A100 P300', [('A100', 400, None)]),
    ('W100 A100 P300', [('W100', 200, None), ('A100', 300, None)]),
    ('W100 A100 P300 K200', [('W100', 200, None), ('A100', 300, None)]),
    ('W50 V50 A60 K30', [('A60', 100, None)]),
    ('N200 A150 W100 K100', [('A150', 150, '50,00 €'), ('W100', 50, None), ('A150', 200, None), ('N200', 0, None)]),
    ('W500 P400 A400 S K100', [('A400', 500, None)]),
], ids=['withdrawal-undone', 'payout-reversed', 'split-first', 'split-second', 'payout-consumer',
        'lowered-before-adjustment', 'class-X', 'gross', 'withdrawal-first', 'without-draft',
        'two-withdrawals', 'negative-adjustment', 'later-storno'])
async def test_the_guard_and_service_apply_the_same_ceiling_to_each_history(
        client_a_admin, seed_data, app_rw_session, migrator_session, history, steps):
    """W/V are withdrawals, A/B positive and N negative adjustments, P a payout, S its reversal, K a confirmed correction."""
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    entries = {}
    cash = None
    for move in history.split():
        if move == 'S':
            assert (await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Payout cancelled'})).status_code == 201
        elif move.startswith('-'):
            await check_take_back(api, draft, entries[move[1:]], None, migrator_session)
        elif move.startswith('K'):
            w['cost'] = await correct_cost(api, w['cost'], gross_amount=move[1:] + '.00')
        elif move.startswith('P'):
            cash = await reserve_payout(api, w, move[1:] + '.00')
        else:
            component = 'WITHDRAWAL' if move[0] in 'WV' else 'ADJUSTMENT'
            amount = ('-' if move[0] == 'N' else '') + move[1:] + '.00'
            entries[move] = await add_entry(api, w, draft, component, amount)
    for key, expected, room in steps:
        component = 'WITHDRAWAL' if key[0] in 'WV' else 'ADJUSTMENT'
        counter = ('' if key[0] == 'N' else '-') + key[1:] + '.00'
        probe = await app_rw_session.begin_nested()
        try:
            constraint = await insert_counter(app_rw_session, seed_data, draft, entries[key], component=component, amount=counter)
            assert constraint == ('reserve_payout_evidence_required' if room else None)
        finally:
            await probe.rollback()
        refusal = funding_refusal(room, key[1:] + ',00 €') if room else None
        await check_take_back(api, draft, entries[key], refusal, migrator_session)
        assert await funding_of(app_rw_session, seed_data, w['cost']) == Decimal(expected)


async def reserve_payout(api, w, amount):
    return await payment(api, w, amount, kind='RUECKLAGENENTNAHME', direction='OUT',
        evidence={'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register']})


async def check_adjustment_bound(api, seed, w, session, migrator, entry, amount, room, expected):
    probe = await session.begin_nested()
    try:
        constraint = await insert_counter(session, seed, w['draft'], entry, component='ADJUSTMENT', amount=f'-{amount}.00')
    finally:
        await probe.rollback()
    refusal = funding_refusal(f'{room},00 €', f'{amount},00 €') if room is not None else None
    await check_take_back(api, w['draft'], entry, refusal, migrator)
    assert constraint == ('reserve_payout_evidence_required' if refusal else None)
    assert await funding_of(session, seed, w['cost']) == Decimal(expected)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_take_back_after_a_payout_uses_the_adjustments_room(client_a_admin, seed_data, app_rw_session, migrator_session):
    api = client_a_admin
    w = await inherited_world(api, seed_data, '600.00')
    entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '600.00')
    cash = await reserve_payout(api, w, '900.00')
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, 100, 900)
    assert (await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Payout cancelled'})).status_code == 201
    assert await funding_of(app_rw_session, seed_data, w['cost']) == 0
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, None, 600)


async def second_draft(api, w):
    from tests.test_weg_finalize_previous_correction_draft import plan
    from tests.test_weg_standing_statement import statement
    return await statement(api, w, 2026, plan=await plan(api, w, 2026, '16000.00'), finalized=False)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_take_back_excludes_another_drafts_withdrawals(client_a_admin, seed_data, app_rw_session, migrator_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    other = await second_draft(api, w)
    first = await add_entry(api, w, other, 'WITHDRAWAL', '600.00')
    entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '600.00')
    last = await add_entry(api, w, other, 'WITHDRAWAL', '400.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, 200, 400)
    await check_take_back(api, other, last, None, migrator_session)
    assert await funding_of(app_rw_session, seed_data, w['cost']) == 0
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, None, 600)
    await check_take_back(api, other, first, None, migrator_session)
    assert await funding_of(app_rw_session, seed_data, w['cost']) == 0


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('link_first', [False, True])
async def test_take_back_keeps_a_linked_payout_with_its_own_evidence(
        client_a_admin, seed_data, app_rw_session, migrator_session, link_first):
    # The 0149 CHECK rules out link-only payouts (L). A payout naming the cost stays in Z in either order.
    api = client_a_admin
    w = await inherited_world(api, seed_data, '600.00')
    if not link_first:
        entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '600.00')
    cash = await reserve_payout(api, w, '300.00')
    linked = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides", json={
        **evidence_body(w, 'FUNDING', '0.00'), 'payment_id': cash})
    assert linked.status_code == 201, linked.text
    if link_first:
        entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '600.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    assert await funding_of(app_rw_session, seed_data, w['cost']) == 300
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, None, 900)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_take_back_class_x_prime_across_two_drafts(client_a_admin, seed_data, app_rw_session, migrator_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    other = await second_draft(api, w)
    withdrawal = await add_entry(api, w, other, 'WITHDRAWAL', '400.00')
    entry = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '400.00')
    await reserve_payout(api, w, '300.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 400, 100, 300)
    await check_take_back(api, other, withdrawal, withdrawals_refusal('100,00 €'), migrator_session)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_take_back_discards_settled_funding_above_the_bound(client_a_admin, seed_data, app_rw_session, migrator_session):
    api = client_a_admin
    w = await inherited_world(api, seed_data, '500.00')
    first = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '100.00')
    await add_entry(api, w, w['draft'], 'ADJUSTMENT', '100.00')
    await reserve_payout(api, w, '300.00')
    await reserve_payout(api, w, '300.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, first, 100, 0, 900)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('earliest_first', [True, False])
async def test_take_back_class_y_depends_on_which_withdrawal_goes_first(
        client_a_admin, seed_data, app_rw_session, migrator_session, earliest_first):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    first = await add_entry(api, w, draft, 'WITHDRAWAL', '400.00')
    second = await add_entry(api, w, draft, 'WITHDRAWAL', '400.00')
    entry = await add_entry(api, w, draft, 'ADJUSTMENT', '600.00')
    last = await add_entry(api, w, draft, 'WITHDRAWAL', '400.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    await check_take_back(api, draft, first if earliest_first else last, None, migrator_session)
    assert await funding_of(app_rw_session, seed_data, w['cost']) == 200
    if earliest_first:
        await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, 400, 200)
        for withdrawal in (second, last):
            await check_take_back(api, draft, withdrawal, withdrawals_refusal('200,00 €'), migrator_session)
    else:
        await check_adjustment_bound(api, seed_data, w, app_rw_session, migrator_session, entry, 600, None, 800)
        for withdrawal in (first, second):
            await check_take_back(api, draft, withdrawal, None, migrator_session)
        assert await funding_of(app_rw_session, seed_data, w['cost']) == 0


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_take_back_bound_counts_the_entries_of_a_finalized_statement_and_a_booked_payout(
        client_a_admin, seed_data, app_rw_session, migrator_session):
    api = client_a_admin
    w = await inherited_world(api, seed_data, '50.00')
    draft = w['draft']
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    await reserve_payout(api, w, '50.00')
    lowered = await correct_cost(api, w['cost'], gross_amount='80.00')
    assert await funding_of(app_rw_session, seed_data, lowered) == Decimal('70.00')
    probe = await app_rw_session.begin_nested()
    try:
        assert await insert_counter(app_rw_session, seed_data, draft, positive, component='ADJUSTMENT', amount='-30.00') is None
    finally:
        await probe.rollback()
    await check_take_back(api, draft, positive, None, migrator_session)
    assert await funding_of(app_rw_session, seed_data, lowered) == Decimal('100.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('gross', ['80.00', '50.00'], ids=['above-funding', 'below-funding'])
async def test_a_take_back_is_not_trapped_by_a_gross_amount_that_was_lowered_after_the_entries(client_a_admin, seed_data, app_rw_session, gross):
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    lowered = await correct_cost(api, w['cost'], gross_amount=gross)
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, lowered)) == ('-70.00', Decimal('70.00'))

    refused = await take_back(api, draft, withdrawal)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence('30,00 €')}
    assert await counters_of(api, draft, withdrawal) == []

    taken = await take_back(api, draft, positive)
    assert taken.status_code == 201, taken.text
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, lowered)) == ('-100.00', Decimal('100.00'))
    counter = (await counters_of(api, draft, positive))[0]
    assert (counter['component'], counter['amount'], counter['cost_entry_id']) == ('ADJUSTMENT', '-30.00', w['cost'])

    assert (await take_back(api, draft, withdrawal)).status_code == 201
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total']) == ('0.00', '0.00', '0.00')
    assert await funding_of(app_rw_session, seed, lowered) == Decimal('0.00')
    assert not any(row['can_take_back'] for row in own_rows(ledger))
    deleted = await api.delete(f'/api/weg-settlements/{draft}')
    assert (deleted.status_code, deleted.json()['detail']) == (409, CORRECTION_LEDGER_FINALIZE)
    assert (await finalize_declared(api, {**w, 'cost': lowered}, draft))['status'] == 'finalized'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_guard_decides_the_lowered_gross_amount_like_the_service(client_a_admin, seed_data, app_rw_session):
    """The same state at the database: the withdrawal first is refused for its funding, the positive correction first is accepted."""
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    await correct_cost(api, w['cost'], gross_amount='80.00')
    assert await insert_counter(app_rw_session, seed_data, draft, withdrawal, component='WITHDRAWAL',
                                amount='-100.00') == 'reserve_adjustment_exceeds_withdrawals'
    assert await insert_counter(app_rw_session, seed_data, draft, positive, component='ADJUSTMENT', amount='-30.00') is None


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_raised_gross_amount_creates_room_for_a_take_back(client_a_admin, seed_data, app_rw_session):
    """K 1.000,00 €: W 1.000,00 (funding 1.000,00), +500,00 (500,00), W 500,00 (1.000,00). Taking back the +500,00 would give
    1.500,00 > 1.000,00: refused, 'noch höchstens 0,00 €'. K corrected to 1.500,00 €: accepted."""
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    await add_entry(api, w, draft, 'WITHDRAWAL', '1000.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '500.00')
    await add_entry(api, w, draft, 'WITHDRAWAL', '500.00')
    refused = await take_back(api, draft, positive)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == funding_refusal('0,00 €', '500,00 €')
    raised = await correct_cost(api, w['cost'], gross_amount='1500.00')
    assert (await take_back(api, draft, positive)).status_code == 201
    assert await funding_of(app_rw_session, seed, raised) == Decimal('1500.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('order', ['ABW', 'BAW', 'AWB', 'BWA', 'WAB', 'WBA'])
@pytest.mark.parametrize('lowered', [False, True])
async def test_two_positive_adjustments_can_restore_the_same_amount_held_in_either_order(
        client_a_admin, seed_data, app_rw_session, migrator_session, order, lowered):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    entries = {'W': await add_entry(api, w, draft, 'WITHDRAWAL', '100.00'),
               'A': await add_entry(api, w, draft, 'ADJUSTMENT', '10.00'),
               'B': await add_entry(api, w, draft, 'ADJUSTMENT', '10.00')}
    await assert_funding_and_closing(api, w, app_rw_session, seed_data, '80.00')
    if lowered:
        w['cost'] = await correct_cost(api, w['cost'], gross_amount='50.00')
    # An early withdrawal would leave -20 or -10. Retry it once both adjustments are back.
    steps = iter(('90.00', '100.00', '0.00'))
    for index, key in enumerate(order if order.endswith('W') else order + 'W'):
        refusal = None
        if key == 'W' and index < 2:
            refusal = withdrawals_refusal(('20,00 €', '10,00 €')[index])
            expected = ('80.00', '90.00')[index]
        else:
            expected = next(steps)
        probe = await app_rw_session.begin_nested()
        try:
            assert await insert_counter(app_rw_session, seed_data, draft, entries[key],
                component='WITHDRAWAL' if key == 'W' else 'ADJUSTMENT',
                amount='-100.00' if key == 'W' else '-10.00') == (refusal['code'].lower() if refusal else None)
        finally:
            await probe.rollback()
        await check_take_back(api, draft, entries[key], refusal, migrator_session)
        await assert_funding_and_closing(api, w, app_rw_session, seed_data, expected)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('reverse_order', [True, False], ids=['last-in-first-out', 'out-of-order'])
async def test_two_cost_corrections_preserve_the_same_peak_for_both_adjustments(
        client_a_admin, seed_data, app_rw_session, reverse_order):
    """K 1.000,00 -> K' 80,00 -> K'' 60,00. Against K: W 100,00 and +30,00 (funding 70,00). Against K': W 10,00 (80,00) and +5,00 (75,00).
    Both adjustments can restore 100."""
    api, seed = client_a_admin, seed_data
    w = await take_back_world(api, seed)
    draft = w['draft']
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    first = await correct_cost(api, w['cost'], gross_amount='80.00')
    again = {**w, 'cost': first}
    withdrawal_2 = await add_entry(api, again, draft, 'WITHDRAWAL', '10.00')
    positive_2 = await add_entry(api, again, draft, 'ADJUSTMENT', '5.00')
    second = await correct_cost(api, first, gross_amount='60.00')
    assert await funding_of(app_rw_session, seed, second) == Decimal('75.00')
    if reverse_order:
        for entry, expected in ((positive_2, '80.00'), (withdrawal_2, '70.00'), (positive, '100.00'), (withdrawal, '0.00')):
            assert (await take_back(api, draft, entry)).status_code == 201
            assert await funding_of(app_rw_session, seed, second) == Decimal(expected)
        assert (await ledger_of(api, draft))['closing_balance'] == '0.00'
        return
    for entry, refusal, funding in (
        (positive, funding_refusal('25,00 €', '30,00 €'), '75.00'),
        (withdrawal_2, None, '65.00'),
        (positive, None, '95.00'),
        (positive_2, None, '100.00'),
        (withdrawal, None, '0.00'),
    ):
        taken = await take_back(api, draft, entry)
        if refusal is None:
            assert taken.status_code == 201, taken.text
        else:
            assert (taken.status_code, taken.json().get('detail')) == (422, refusal)
        await assert_funding_and_closing(api, {**w, 'cost': second}, app_rw_session, seed, funding)


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_draft_keeps_its_rows_so_it_is_not_deleted_but_finalizes_with_the_figures_it_corrects(
        client_a_admin, seed_data, migrator_session):
    """Row (c) and the second half of row (b): the take-backs net to nothing; delete stays refused; the year after opens from it."""
    from tests.test_weg_finalize_previous_correction_draft import with_2026
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft, root = w['draft'], w['root']
    # m4.19.0 on purpose: the PDF of a block statement answers 409 until #1129, and this test compares PDF bytes.
    corrected_paid = await teil_paid(api, w, root)
    frozen_before = (await migrator_session.execute(text("SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:run AS uuid)"),
                                                    {'run': root})).one()
    pdf_before = (await api.get(f'/api/weg-settlements/{root}/pdf')).content
    entries = [await add_entry(api, w, draft, 'WITHDRAWAL', '100.00'), await add_entry(api, w, draft, 'ADJUSTMENT', '-50.00'),
               await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')]
    # #1137, #1178: the way the sentence names is the way taken here; once every entry is taken back it names finalizing only.
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction'] == CORRECTION_LEDGER_TAKE_BACK
    for entry in (entries[1], entries[2], entries[0]):
        assert (await take_back(api, draft, entry)).status_code == 201
    shown = (await api.get(f'/api/weg-settlements/{draft}')).json()
    assert shown['delete_restriction'] == CORRECTION_LEDGER_FINALIZE
    deleted = await api.delete(f'/api/weg-settlements/{draft}')
    assert (deleted.status_code, deleted.json()['detail']) == (409, CORRECTION_LEDGER_FINALIZE)
    finalized = await finalize_declared(api, w, draft)
    assert finalized['status'] == 'finalized'
    assert await teil_paid(api, w, draft) == corrected_paid == Decimal('12000.00')
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total'], ledger['frozen']) == ('0.00', '0.00', '0.00', True)
    assert len(own_rows(ledger)) == 6 and not any('can_take_back' in row for row in ledger['entries'])
    # The statement it corrects is as it was, byte for byte.
    frozen_after = (await migrator_session.execute(text("SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:run AS uuid)"),
                                                   {'run': root})).one()
    assert tuple(frozen_after) == tuple(frozen_before)
    assert (await api.get(f'/api/weg-settlements/{root}/pdf')).content == pdf_before
    # The year after opens from it and finalizes (the correction draft no longer waits).
    await with_2026(api, w)
    await attest_fixture(api, 'settlement', w['run_2026'], declared(w))
    computed = await api.post(f"/api/weg-settlements/{w['run_2026']}/compute", json=declared(w))
    assert computed.status_code == 200, computed.text
    later = await ledger_of(api, w['run_2026'])
    assert (later['opening_balance'], later['closing_balance']) == ('0.00', '0.00')
    assert (await api.post(f"/api/weg-settlements/{w['run_2026']}/finalize", json=declared(w))).status_code == 200


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_corrected_statement_is_byte_equal_after_the_first_entry_and_after_each_take_back(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    async def frozen_root():
        row = (await migrator_session.execute(text("SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:run AS uuid)"),
                                              {'run': w['root']})).one()
        return tuple(row), (await api.get(f"/api/weg-settlements/{w['root']}/pdf")).content
    before = await frozen_root()
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    assert await frozen_root() == before
    assert (await take_back(api, w['draft'], entry)).status_code == 201
    assert await frozen_root() == before


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_foreign_organization_and_another_property_find_nothing_to_take_back(client_a_admin, client_b_admin, seed_data):
    from uuid import uuid4
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    unknown = uuid4()
    for route, body in (('delete', {'reason': TAKE_BACK_REASON}), ('reduce', {'reduced_to': '0.00', 'reason': TAKE_BACK_REASON})):
        foreign = await client_b_admin.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{entry}/{route}", json=body)
        missing = await client_b_admin.post(f'/api/weg-settlements/{unknown}/reserve-ledger/overrides/{unknown}/{route}', json=body)
        assert (foreign.status_code, foreign.json()) == (missing.status_code, missing.json()) and foreign.status_code == 404
    other = await reserve_world(api, seed_data)
    for route, body in (('delete', {'reason': TAKE_BACK_REASON}), ('reduce', {'reduced_to': '0.00', 'reason': TAKE_BACK_REASON})):
        wrong = await api.post(f"/api/weg-settlements/{other['run']}/reserve-ledger/overrides/{entry}/{route}", json=body)
        assert wrong.status_code == 404, wrong.text
        assert wrong.json()['detail']['code'] == 'RESERVE_NOT_FOUND'
    assert len(await counters_of(api, w['draft'], entry)) == 0


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_take_back_asks_for_the_right_of_adding_an_entry_and_a_read_only_role_is_refused(
        client_a_admin, client_a_readonly, seed_data, monkeypatch):
    from fastapi import HTTPException
    from app.core.rbac import ScopeCapability
    from app.services.financial_scope_service import FinancialScopeService
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    for route, body in (('delete', {'reason': TAKE_BACK_REASON}), ('reduce', {'reduced_to': '0.00', 'reason': TAKE_BACK_REASON})):
        refused = await client_a_readonly.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides/{entry}/{route}", json=body)
        assert refused.status_code == 403, refused.text
    asked = []
    enter = FinancialScopeService.enter

    async def record(service, run, *args, **kwargs):
        asked.append(kwargs.get('capability'))
        if kwargs.get('capability') == ScopeCapability.PREPARE and refuse:
            raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
        return await enter(service, run, *args, **kwargs)

    refuse = False
    monkeypatch.setattr(FinancialScopeService, 'enter', record)
    added = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides", json=evidence_body(w, 'ADJUSTMENT', '-1.00'))
    asked_to_add = list(asked)
    del asked[:]
    taken = await take_back(api, w['draft'], entry)
    assert (added.status_code, taken.status_code) == (201, 201)
    assert ScopeCapability.PREPARE in asked_to_add and ScopeCapability.PREPARE in asked
    refuse = True
    adding = await api.post(f"/api/weg-settlements/{w['draft']}/reserve-ledger/overrides", json=evidence_body(w, 'ADJUSTMENT', '-1.00'))
    taking = await take_back(api, w['draft'], entry)
    assert (adding.status_code, adding.json()) == (taking.status_code, taking.json())


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_two_take_backs_of_one_entry_write_one_counter_entry_and_the_second_is_told(client_a_admin, seed_data):
    import asyncio
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    first, second = await asyncio.gather(take_back(api, w['draft'], entry, 'Erste Sitzung'), take_back(api, w['draft'], entry, 'Zweite Sitzung'))
    assert sorted((first.status_code, second.status_code)) == [201, 422]
    loser = first if first.status_code == 422 else second
    assert loser.json()['detail'] == {'code': 'RESERVE_AMOUNT_INVALID', 'message': ALREADY_TAKEN_BACK_SENTENCE}
    assert len(await counters_of(api, w['draft'], entry)) == 1


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_take_back_and_the_deletion_of_the_draft_leave_one_winner(client_a_admin, seed_data):
    import asyncio
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    taken, deleted = await asyncio.gather(take_back(api, w['draft'], entry), api.delete(f"/api/weg-settlements/{w['draft']}"))
    assert (taken.status_code, deleted.status_code) == (201, 409)
    assert deleted.json()['detail']['code'] == 'SETTLEMENT_DELETE_HAS_LEDGER'
    assert len(await counters_of(api, w['draft'], entry)) == 1


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_take_back_and_the_finalization_of_the_draft_are_serialized(client_a_admin, seed_data):
    import asyncio
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    values = declared(w)
    await attest_fixture(api, 'settlement', w['draft'], values)
    finalized, taken = await asyncio.gather(api.post(f"/api/weg-settlements/{w['draft']}/finalize", json=values), take_back(api, w['draft'], entry))
    assert taken.status_code in (201, 409), taken.text
    ledger = await ledger_of(api, w['draft'])
    counters = [row for row in own_rows(ledger) if row.get('reverses_entry_id') == entry]
    if taken.status_code == 409:
        assert taken.json()['detail'] == {'code': 'RESERVE_PERIOD_FINALIZED', 'message': FINALIZED_SENTENCE}
        assert finalized.status_code == 200 and counters == []
    else:
        assert len(counters) == 1
    assert len(counters) <= 1


async def contribution_world(api, seed, family):
    """A correction draft of a finalized statement whose unit u1 still has Hausgeld headroom (the fixture of the reduction tests)."""
    from tests.test_weg_correction_draft_deletion import asset_values
    from tests.test_weg_standing_statement import correction
    w = await unit_correction_world(api, seed)
    if family == 'statement':
        response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
            'period_start': '2025-01-01', 'period_end': '2025-12-31'})
        assert response.status_code == 201, response.text
        w['root'] = response.json()['id']
        await finalize(api, {**w, 'run': w['root']})
    else:
        await attest_fixture(api, 'settlement', w['run'], asset_values(w))
        done = await api.post(f"/api/weg-settlements/asset-reports/{w['run']}/finalize", json=asset_values(w))
        assert done.status_code == 200, done.text
        w['root'] = w['run']
    w['draft'] = await correction(api, w['root'])
    return w


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['statement', 'report'])
async def test_a_unit_contribution_correction_of_a_correction_draft_is_reduced_restored_and_taken_back(
        client_a_admin, seed_data, migrator_session, family):
    """Row (e): E + 100,00 €, after „Korrektur löschen“ E, finalized E, and the following year opens at E."""
    from tests.test_weg_correction_draft_deletion import asset_values
    api = client_a_admin
    w = await contribution_world(api, seed_data, family)
    draft = w['draft']
    path = f'/api/weg-settlements/{draft}/reserve-ledger'
    start = Decimal((await ledger_of(api, draft))['closing_balance'])
    assert Decimal(next(u for u in (await ledger_of(api, draft))['contribution_headroom'] if u['unit_id'] == w['u1'])['remaining']) >= Decimal('100.00')
    added = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '100.00', 'reason': 'Abgeglichen'})
    assert added.status_code == 201, added.text
    entry = added.json()['id']
    ledger = await ledger_of(api, draft)
    assert Decimal(ledger['closing_balance']) == start + Decimal('100.00')
    assert next(row for row in own_rows(ledger) if row['id'] == entry)['can_take_back'] is True
    # Partial change and restoration stay the Zuführungskorrektur's own; each is one counter-entry.
    reduced = await api.post(f'{path}/overrides/{entry}/reduce', json={'reduced_to': '40.00', 'reason': 'Teilweise'})
    assert reduced.status_code == 201, reduced.text
    restored = await api.post(f'{path}/overrides/{entry}/reduce', json={'reduced_to': '100.00', 'reason': 'Wiederhergestellt'})
    assert restored.status_code == 201, restored.text
    assert [Decimal(row['amount']) for row in await counters_of(api, draft, entry)] == [Decimal('-60.00'), Decimal('60.00')]
    taken = await take_back(api, draft, entry)
    assert taken.status_code == 201, taken.text
    assert Decimal((await ledger_of(api, draft))['closing_balance']) == start
    assert len(await audit_events(migrator_session, draft, 'reserve.contribution_reduced')) == 2
    assert len(await audit_events(migrator_session, draft, 'reserve.contribution_restored')) == 1
    assert await audit_events(migrator_session, draft, 'reserve.override_reversed') == []
    # The correction finalizes with the figures it corrects and the following year opens at them.
    values = paid(w) if family == 'statement' else asset_values(w)
    await attest_fixture(api, 'settlement', draft, values)
    done = await api.post(f"/api/weg-settlements/{'asset-reports/' if family == 'report' else ''}{draft}/finalize", json=values)
    assert done.status_code == 200, done.text
    assert Decimal((await ledger_of(api, draft))['closing_balance']) == start
    from tests.test_weg_standing_statement import report
    following = await report(api, w, 2026)
    assert Decimal((await ledger_of(api, following))['opening_balance']) == start


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_person_erasure_scrubs_the_reason_of_a_take_back_in_the_ledger_and_in_its_audit_event(
        client_a_admin, seed_data, migrator_session):
    """The audit event of a take-back (#1143) keeps a copy of the reason, so the erasure path of 0161 must find it too."""
    api = client_a_admin
    person = (await api.post('/api/persons', json={'first_name': 'Eva', 'last_name': 'Muster'})).json()['id']
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00', 'Abstimmung mit Eva Muster')
    taken = await take_back(api, w['draft'], entry, 'Rücknahme nach Rückfrage bei Eva Muster')
    assert taken.status_code == 201, taken.text
    before = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    assert any(row['action'] == 'reserve.override_reversed' and 'Eva Muster' in row['payload_diff']['reason'] for row in before[1].values())
    response = await api.post(f'/api/dsgvo/persons/{person}/request-deletion')
    assert response.status_code == 200, response.text
    ledger, audit = await reserve_erasure_rows(migrator_session, seed_data['org_a_id'])
    assert ledger[taken.json()['id']]['reason'] == 'Rücknahme nach Rückfrage bei Gelöscht'
    reversed_events = [row for row in audit.values() if row['action'] == 'reserve.override_reversed']
    assert [row['payload_diff']['reason'] for row in reversed_events if row['payload_diff']['entry_id'] == taken.json()['id']] == [
        'Rücknahme nach Rückfrage bei Gelöscht']
    # Only the two entries of this test: the organization is shared, and another test keeps copies of the name there on purpose.
    mine = {entry, taken.json()['id']}
    assert not any('Eva Muster' in row['payload_diff'].get('reason', '') for row in audit.values()
                   if row['action'].startswith('reserve.') and row['payload_diff'].get('entry_id') in mine)


def run_revision_step(step, sync_session):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_session.connection())):
        step()


@pytest.mark.asyncio
async def test_historical_and_current_funding_both_exclude_payment_linked_corrections(migrator_session):
    # The 0149 CHECK precludes such rows, so check both installed predicates directly.
    for signature in ('reserve_take_back_ceiling(uuid,uuid)', 'reserve_funded_amount(uuid,uuid,uuid)'):
        body = await migrator_session.scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                             {'signature': signature})
        assert "e.payment_id IS NULL AND e.component IN ('WITHDRAWAL','ADJUSTMENT')" in body


async def ceiling_of(session, seed, w):
    return await session.scalar(text('SELECT reserve_take_back_ceiling(:org,:cost)'),
        {'org': seed['org_a_id'], 'cost': uuid.UUID(w['cost'])})


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_ceiling_without_a_countable_item_keeps_standing_funding_and_returns_zero_for_empty_history(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    assert await ceiling_of(migrator_session, seed_data, {**w, 'cost': str(uuid.uuid4())}) == 0
    await out_of_order_entries(api, w, w['draft'])
    async with migrator_session.begin_nested() as probe:
        await migrator_session.execute(text('ALTER TABLE cost_entry DISABLE TRIGGER USER'))
        await migrator_session.execute(text("UPDATE cost_entry SET status='needs_review' WHERE id=:cost"),
                                       {'cost': uuid.UUID(w['cost'])})
        assert await ceiling_of(migrator_session, seed_data, w) == 500
        await probe.rollback()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_simultaneous_movements_count_as_one_step(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    withdrawal = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '500.00')
    adjustment = await add_entry(api, w, w['draft'], 'ADJUSTMENT', '400.00')
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='50.00')
    assert await ceiling_of(migrator_session, seed_data, w) == 500
    async with migrator_session.begin_nested() as probe:
        await migrator_session.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER USER'))
        await migrator_session.execute(text("""
            UPDATE reserve_ledger_entry SET created_at=(SELECT created_at FROM reserve_ledger_entry WHERE id=:entry)
            WHERE id=:withdrawal
        """), {'entry': uuid.UUID(adjustment), 'withdrawal': uuid.UUID(withdrawal)})
        assert await ceiling_of(migrator_session, seed_data, w) == 100
        await probe.rollback()


@pytest.mark.asyncio
async def test_draft_reserve_history_survives_an_organization_round_trip(
        isolated_reserve_admin, rent_db, import_target, export_store):
    api, seed_data = isolated_reserve_admin
    w = await reserve_world(api, seed_data, iban='DE89370400440532013000')
    w['cost'] = await make_cost(api, w)
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    await reserve_payout(api, w, '300.00')
    cash = await reserve_payout(api, w, '200.00')
    assert (await api.post(f'/api/payments/{cash}/reverse', json={'note': 'Payout cancelled'})).status_code == 201
    withdrawal = await add_entry(api, w, w['run'], 'WITHDRAWAL', '400.00')
    for component in ('ADJUSTMENT', 'WITHDRAWAL'):
        entry = await add_entry(api, w, w['run'], component, '100.00')
        assert (await take_back(api, w['run'], entry)).status_code == 201

    async def history(org, cost):
        params = {'org': org, 'cost': uuid.UUID(cost)}
        funding = await rent_db.scalar(text('SELECT reserve_funded_amount(:org,:cost,NULL)'), params)
        rows = (await rent_db.execute(text("""
            SELECT id::text, component, amount, reverses_entry_id::text FROM reserve_ledger_entry
            WHERE organization_id=:org AND cost_entry_id=:cost"""), params)).all()
        payments = (await rent_db.execute(text("""
            SELECT id::text, status, amount, reverses_id::text, reversed_by_id::text FROM payment
            WHERE organization_id=:org AND payment_type='RUECKLAGENENTNAHME'"""), {'org': org})).all()
        return funding, set(rows), set(payments)

    org = seed_data['org_a_id']
    funding, rows, payments = await history(org, w['cost'])
    assert (funding, len(rows), len(payments)) == (700, 5, 3)
    archive = await api.post('/api/organizations/export')
    assert archive.status_code == 200, archive.text
    await source_organization_deleted(rent_db, org, seed_data['user_a_admin_id'], import_target)
    async with api_client(import_target) as target:
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        ledger_ids, payment_ids = ids['reserve_ledger_entry'], ids['payment']
        cost = ids['cost_entry'][w['cost']]
        assert await history(import_target['org'], cost) == (
            700, {(ledger_ids[i], kind, amount, ledger_ids.get(original)) for i, kind, amount, original in rows},
            {(payment_ids[i], status, amount, payment_ids.get(original), payment_ids.get(counter))
             for i, status, amount, original, counter in payments})
        taken = await take_back(target, ids['settlement_run'][w['run']], ledger_ids[withdrawal])
        assert taken.status_code == 201, taken.text
        assert (await history(import_target['org'], cost))[0] == 300


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_revision_0252_reads_legacy_funding_without_rewriting_entries(client_a_admin, seed_data, migrator_session):
    from importlib import import_module

    api = client_a_admin
    w = await take_back_world(api, seed_data)
    await out_of_order_entries(api, w, w['draft'])
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    migration = import_module('migrations.versions.0252_reserve_take_back_bound')
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        restore = import_module('migrations.versions.0256_import_restores_reserve_ledger')
        await session.run_sync(lambda sync: run_revision_step(restore.downgrade, sync))
        captured = await take_back_rows(session, w['draft'])
        await session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
        legacy = await take_back_rows(session, w['draft'])
        await session.run_sync(lambda sync: run_revision_step(migration.upgrade, sync))
        upgraded = await take_back_rows(session, w['draft'])
        assert upgraded == legacy == captured
        assert await ceiling_of(session, seed_data, w) == Decimal('500.00')
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_revision_0252_puts_the_0227_guard_text_back_and_changes_neither_privileges_nor_the_retention_catalog(
        migrator_session):
    from importlib import import_module
    signature = 'public.guard_reserve_ledger()'
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    properties = text('SELECT proacl::text,prosecdef,proconfig::text,pg_get_userbyid(proowner) FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)')
    catalog = text('SELECT * FROM public.organization_retention_catalog()')
    params = {'signature': signature}
    savepoint = await migrator_session.begin_nested()
    try:
        restore = import_module('migrations.versions.0256_import_restores_reserve_ledger')
        await migrator_session.run_sync(lambda sync: run_revision_step(restore.downgrade, sync))
        current = await migrator_session.scalar(definition, params)
        assert 'GREATEST(gross,cost.gross_amount)' not in current
        assert 'IF funded+delta>ceiling THEN' in current
        migration = import_module('migrations.versions.0252_reserve_take_back_bound')
        kept = (await migrator_session.execute(properties, params)).one()
        retained = (await migrator_session.execute(catalog)).all()
        await migrator_session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
        ceiling = 'public.reserve_take_back_ceiling(uuid,uuid)'
        assert await migrator_session.scalar(text('SELECT to_regprocedure(:name)'), {'name': ceiling}) is None
        previous = await migrator_session.scalar(definition, params)
        assert 'IF gross IS NOT NULL AND funded+delta>GREATEST(gross,cost.gross_amount) THEN' in previous
        assert previous == migration.patched(current, reverse=True)
        assert (await migrator_session.execute(properties, params)).one() == kept
        assert (await migrator_session.execute(catalog)).all() == retained
        await migrator_session.run_sync(lambda sync: run_revision_step(migration.upgrade, sync))
        assert await migrator_session.scalar(definition, params) == current
        privileges = await migrator_session.execute(text('''
            SELECT has_function_privilege('app_rw',oid,'EXECUTE'),prosecdef,
                   EXISTS (SELECT FROM aclexplode(proacl) WHERE grantee=0 AND privilege_type='EXECUTE')
            FROM pg_proc WHERE oid=CAST(:name AS regprocedure)'''), {'name': ceiling})
        assert privileges.one() == (True, False, False)
        assert (await migrator_session.execute(properties, params)).one() == kept
        assert (await migrator_session.execute(catalog)).all() == retained
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('direction', ['upgrade', 'downgrade'])
async def test_revision_0252_refuses_a_guard_text_that_is_not_its_own_and_writes_nothing(migrator_session, direction):
    from importlib import import_module
    signature = 'public.guard_reserve_ledger()'
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    params = {'signature': signature}
    savepoint = await migrator_session.begin_nested()
    try:
        restore = import_module('migrations.versions.0256_import_restores_reserve_ledger')
        await migrator_session.run_sync(lambda sync: run_revision_step(restore.downgrade, sync))
        migration = import_module('migrations.versions.0252_reserve_take_back_bound')
        if direction == 'upgrade':
            await migrator_session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
        current = await migrator_session.scalar(definition, params)
        expected = migration.BEFORE if direction == 'upgrade' else migration.AFTER
        altered = current.replace(expected, expected.replace('funded+delta>', 'funded + delta>'))
        assert altered != current
        await migrator_session.execute(text(altered))
        with pytest.raises(RuntimeError, match='does not hold the text that revision 0252'):
            await migrator_session.run_sync(lambda sync: run_revision_step(getattr(migration, direction), sync))
        assert await migrator_session.scalar(definition, params) == altered
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_revision_0227_puts_the_previous_function_texts_back_and_changes_neither_privileges_nor_the_retention_catalog(migrator_session):
    from importlib import import_module
    from tests.migration_rehearsal import project_reserve_take_backs
    migration = import_module('migrations.versions.0227_reserve_ledger_take_back')
    bound = import_module('migrations.versions.0252_reserve_take_back_bound')
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    properties = text('SELECT proacl::text,prosecdef,proconfig::text,pg_get_userbyid(proowner) FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)')
    catalog = text("SELECT * FROM public.organization_retention_catalog() WHERE entity='reserve_ledger_entry'")
    signatures = [f'public.{name}' for name in (migration.GUARD, migration.AUDIT_GUARD, migration.ERASURE)]
    savepoint = await migrator_session.begin_nested()
    try:
        restore = import_module('migrations.versions.0256_import_restores_reserve_ledger')
        await migrator_session.run_sync(lambda sync: run_revision_step(restore.downgrade, sync))
        await migrator_session.run_sync(lambda sync: run_revision_step(bound.downgrade, sync))
        current = {name: await migrator_session.scalar(definition, {'signature': name}) for name in signatures}
        kept = {name: (await migrator_session.execute(properties, {'signature': name})).one() for name in signatures}
        retained = (await migrator_session.execute(catalog)).all()
        assert [row[2] for row in retained] == ['retain']
        assert 'reserve_correction_inherited' in current[signatures[0]]
        assert all('reserve.override_reversed' in current[name] for name in signatures[1:])
        await migrator_session.run_sync(lambda sync: project_reserve_take_backs(sync.connection()))
        await migrator_session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
        previous = {name: await migrator_session.scalar(definition, {'signature': name}) for name in signatures}
        assert 'reserve_correction_inherited' not in previous[signatures[0]]
        assert "IF (NEW.component='OPENING' OR NEW.reverses_entry_id IS NOT NULL) AND EXISTS" in previous[signatures[0]]
        assert not any('reserve.override_reversed' in previous[name] for name in signatures[1:])
        assert {name: (await migrator_session.execute(properties, {'signature': name})).one() for name in signatures} == kept
        assert (await migrator_session.execute(catalog)).all() == retained
        await migrator_session.run_sync(lambda sync: run_revision_step(migration.upgrade, sync))
        assert {name: await migrator_session.scalar(definition, {'signature': name}) for name in signatures} == current
        assert (await migrator_session.execute(catalog)).all() == retained
        await migrator_session.run_sync(lambda sync: run_revision_step(bound.upgrade, sync))
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('direction', ['upgrade', 'downgrade'])
async def test_revision_0227_refuses_a_function_text_that_is_not_its_own_and_writes_nothing(migrator_session, direction):
    from importlib import import_module
    from tests.migration_rehearsal import project_reserve_take_backs
    migration = import_module('migrations.versions.0227_reserve_ledger_take_back')
    bound = import_module('migrations.versions.0252_reserve_take_back_bound')
    signature = f'public.{migration.GUARD}'
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    savepoint = await migrator_session.begin_nested()
    try:
        restore = import_module('migrations.versions.0256_import_restores_reserve_ledger')
        await migrator_session.run_sync(lambda sync: run_revision_step(restore.downgrade, sync))
        await migrator_session.run_sync(lambda sync: run_revision_step(bound.downgrade, sync))
        altered_state = await migrator_session.begin_nested()
        await migrator_session.run_sync(lambda sync: project_reserve_take_backs(sync.connection()))
        if direction == 'upgrade':
            await migrator_session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
            altered = (await migrator_session.scalar(definition, {'signature': signature})).replace(
                "IF NEW.cost_entry_id IS NOT NULL OR NEW.component IN", "IF NEW.cost_entry_id IS NOT NULL  OR NEW.component IN")
        else:
            altered = (await migrator_session.scalar(definition, {'signature': signature})).replace(
                "'reserve_correction_inherited'", "'reserve_correction_inherited_by_hand'")
        assert altered != ''
        await migrator_session.execute(text(altered))
        audit = await migrator_session.scalar(definition, {'signature': f'public.{migration.AUDIT_GUARD}'})
        with pytest.raises(RuntimeError, match='does not hold the text that revision 0227'):
            await migrator_session.run_sync(lambda sync: run_revision_step(getattr(migration, direction), sync))
        assert await migrator_session.scalar(definition, {'signature': signature}) == altered
        assert await migrator_session.scalar(definition, {'signature': f'public.{migration.AUDIT_GUARD}'}) == audit
        await altered_state.rollback()
        await migrator_session.run_sync(lambda sync: run_revision_step(bound.upgrade, sync))
    finally:
        await savepoint.rollback()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_revision_0227_downgrade_refuses_while_a_withdrawal_has_been_taken_back(client_a_admin, seed_data, migrator_session):
    from importlib import import_module
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    entry = await add_entry(api, w, w['draft'], 'WITHDRAWAL', '100.00')
    assert (await take_back(api, w['draft'], entry)).status_code == 201
    migration = import_module('migrations.versions.0227_reserve_ledger_take_back')
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    signature = f'public.{migration.GUARD}'
    savepoint = await migrator_session.begin_nested()
    try:
        current = await migrator_session.scalar(definition, {'signature': signature})
        with pytest.raises(DBAPIError, match='Cannot downgrade 0227'):
            await migrator_session.run_sync(lambda sync: run_revision_step(migration.downgrade, sync))
    finally:
        await savepoint.rollback()
    assert await migrator_session.scalar(definition, {'signature': signature}) == current


@pytest.mark.asyncio
async def test_a_teil_abrechnungskreis_with_its_own_reserve_takes_back_the_entries_of_its_correction_draft(migrator_session, scope_seed):
    """Row (f), at the database: the same predicate per run, read from the rows of the reserve's own scope; the whole-property reserve stays."""
    from uuid import uuid4
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    from tests.test_financial_scope_boundary import actor
    from tests.test_weg_finalize_previous_correction_draft import partial_scope
    from tests.test_weg_standing_statement import add_chain, reserve_scopes
    session = migrator_session
    ids = await reserve_scopes(session, scope_seed)
    await partial_scope(session, ids)
    (whole,) = await add_chain(session, ids, 'scope', ['finalized'])
    root, draft = await add_chain(session, ids, 'partial', ['finalized', 'draft'])
    # An entry of the finalized statement and one of its correction draft, written as the retained rows of older data are written.
    inherited, own = uuid4(), uuid4()
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                          {'org': str(ids['org']), 'actor': str(ids['actor'])})
    await session.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER guard_reserve_ledger'))
    for entry, run in ((inherited, root), (own, draft)):
        await session.execute(text("""INSERT INTO reserve_ledger_entry
            (id,organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,unit_id,created_by)
            VALUES (:entry,:org,:property,:run,'2025-12-31','CONTRIBUTION',100,'Geprüfte Zuführungskorrektur',:unit,:actor)"""),
            {**ids, 'entry': entry, 'run': run})
    await session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
    await session.execute(text('ALTER TABLE reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
    await actor(session, ids, 'actor')
    await session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(ids['partial'])})
    assert await ReserveLedgerRepository(session, ids['org']).takeable_entries([inherited, own]) == {own}
    counter = text("""INSERT INTO reserve_ledger_entry
        (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,unit_id,reverses_entry_id,created_by)
        VALUES (:org,:property,:draft,'2025-12-31','CONTRIBUTION',-100,'Zurückgenommen',:unit,:entry,:actor)""")
    with pytest.raises(DBAPIError) as refused:
        async with session.begin_nested():
            await session.execute(counter, {**ids, 'draft': draft, 'entry': inherited})
    assert refused.value.orig.__cause__.constraint_name == 'reserve_correction_inherited'
    await session.execute(counter, {**ids, 'draft': draft, 'entry': own})
    assert await session.scalar(text('SELECT count(*) FROM reserve_ledger_entry WHERE reverses_entry_id=:entry'), {'entry': own}) == 1
    # The whole-property reserve has no entry and none was written for it.
    assert await session.scalar(text('SELECT count(*) FROM reserve_ledger_entry WHERE settlement_run_id=:run'), {'run': whole}) == 0


async def rows_of(query, **params):
    """The rows of a query as the migrator reads them, on a connection of its own (the fixture's session is committed and closed)."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from tests.conftest import MIGRATOR_URL
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text(query), params)).all()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_teil_abrechnungskreis_with_its_own_reserve_takes_back_its_corrections_through_the_api(
        migrator_session, app_rw_session, worker_tenant, scope_seed):
    """Row (f) with the figures of rows (a) and (b): the statements are rows at the database (this test does not calculate a Teil-Abrechnungskreis
    statement), every Kostenbeleg, Beschluss, correction and take-back goes through the API with the guard enabled.

    The finalized statement of the Teil-Abrechnungskreis has a correction draft; K 1.000,00 € is bound to the Teil-Abrechnungskreis. Endbestand
    0,00 -> W 100 -100 -> A -50 -150 -> A +30 -120; take back -50: -70; W refused „(30,00 €)“, also at the guard; +30: -100; W: 0,00.
    The whole-property reserve of the same property has a statement of its own that stays byte for byte as it was.
    """
    from tests.financial_coverage_helpers import reserve_evidence
    from tests.test_scope_grants import bind
    from tests.test_weg_finalize_previous_correction_draft import partial_scope
    from tests.test_weg_standing_statement import add_chain, reserve_scopes
    api, seed, session = worker_tenant[0], scope_seed, migrator_session
    ids = await reserve_scopes(session, seed)
    await partial_scope(session, ids, ('read', 'prepare', 'confirm', 'approve'))  # the administrator also confirms the Kostenbeleg
    await bind(session, ids, scope=ids['partial'])  # the property's one bank account belongs to the Teil-Abrechnungskreis
    (whole,) = await add_chain(session, ids, 'scope', ['finalized'])
    root, draft = (str(run) for run in await add_chain(session, ids, 'partial', ['finalized', 'draft']))
    category = await session.scalar(text("SELECT id FROM cost_category WHERE code='GRUNDSTEUER' AND plan_version=1"))
    await session.commit()
    created = await api.post('/api/cost-entries', json={
        'accounting_scope_id': str(ids['partial']), 'property_id': str(ids['property']), 'cost_category_id': str(category),
        'invoice_date': '2025-06-01', 'service_period_from': '2025-01-01', 'service_period_to': '2025-12-31', 'gross_amount': '1000.00',
        'document_number': 'Dachrinne', 'tenant_apportionable': 'UMLAGEFAEHIG'})
    assert created.status_code == 201, created.text
    assert (await api.post(f"/api/cost-entries/{created.json()['id']}/confirm")).status_code == 200
    w = {'property': str(ids['property']), 'ce_garten': created.json()['id'], 'cost': created.json()['id']}
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    frozen = "SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:run AS uuid)"
    whole_before = tuple((await rows_of(frozen, run=str(whole)))[0])

    assert (await ledger_of(api, draft))['closing_balance'] == '0.00'
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    negative = await add_entry(api, w, draft, 'ADJUSTMENT', '-50.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-120.00', Decimal('120.00'))
    assert [row['can_take_back'] for row in own_rows(ledger)] == [True, True, True]

    assert (await take_back(api, draft, negative)).status_code == 201
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-70.00', Decimal('70.00'))
    refused = await take_back(api, draft, withdrawal)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence('30,00 €')}
    assert await counters_of(api, draft, withdrawal) == []
    assert await insert_counter(app_rw_session, seed, draft, withdrawal, component='WITHDRAWAL',
                                amount='-100.00') == 'reserve_adjustment_exceeds_withdrawals'
    assert (await take_back(api, draft, positive)).status_code == 201
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-100.00', Decimal('100.00'))
    assert (await take_back(api, draft, withdrawal)).status_code == 201
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total']) == ('0.00', '0.00', '0.00')
    assert await funding_of(app_rw_session, seed, w['cost']) == Decimal('0.00')
    assert len(own_rows(ledger)) == 6 and not any(row['can_take_back'] for row in own_rows(ledger))
    # Nothing was written for the statement it corrects or for the whole-property reserve, and the latter is byte for byte as it was.
    count = "SELECT count(*) FROM reserve_ledger_entry WHERE settlement_run_id=CAST(:run AS uuid)"
    assert [(await rows_of(count, run=run))[0][0] for run in (str(whole), root, draft)] == [0, 0, 6]
    assert tuple((await rows_of(frozen, run=str(whole)))[0]) == whole_before


# ---------------------------------------------------------------------------
# A Teil-Abrechnungskreis with its own reserve, built entirely through the API (#1143, row f)
#
# One property whose only Abrechnungskreis is a Teil-Abrechnungskreis (not the whole property) with unit 1 and its owner Anna; her
# account, plans, payments, Kostenbeleg, statements and corrections are all bound to it by the product's own routes. Nothing is a row
# written at the database: the guard of `reserve_ledger_entry` decides every entry and take-back.
# ---------------------------------------------------------------------------
async def teil_post(api, path, payload, **kwargs):
    answer = await api.post(path, json=payload, **kwargs)
    assert answer.status_code == 201, (path, answer.status_code, answer.text)
    return answer.json()


async def teil_world(api, seed, *, export=False):
    """The Teil-Abrechnungskreis: property, unit 1 (MEA 1000 of 1000), owner Anna, the scope with the administrator's grants, its account."""
    from uuid import uuid4
    prop = await teil_post(api, '/api/properties', {'name': 'WEG Teilkreis', 'management_type': 'WEG', 'mea_denominator': 1000})
    unit = await teil_post(api, '/api/units', {'property_id': prop['id'], 'number': '1', 'usage_type': 'WOHNUNG', 'area': '70', 'mea': '1000'})
    person = await teil_post(api, '/api/persons', {'first_name': 'Anna', 'last_name': 'Albers'})
    owner = await teil_post(api, '/api/owner-profiles', {'person_id': person['id']})
    await teil_post(api, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'], 'valid_from': '2020-01-01'})
    scope = await teil_post(api, '/api/accounting-scopes', {
        'property_id': prop['id'], 'scope_type': 'WEG', 'label': 'Teil-Abrechnungskreis', 'valid_from': '2020-01-01',
        'whole_property': False, 'units': [{'unit_id': unit['id'], 'owner_profile_id': owner['id']}]},
        headers={'Idempotency-Key': str(uuid4())})
    await teil_post(api, f"/api/accounting-scopes/{scope['id']}/grants", {
        'user_id': str(seed['user_a_admin_id']), 'capabilities': ['read', 'prepare', 'confirm', 'approve'] + (['export'] if export else []),
        'reason': 'Synthetic Teil-Abrechnungskreis'}, headers={'Idempotency-Key': str(uuid4())})
    bank = await teil_post(api, '/api/bank-accounts', {'property_id': prop['id'], 'account_type': 'LAUFEND',
        'iban': 'DE89370400440532013000', 'label': 'WEG Giro', 'accounting_scope_id': scope['id']})
    return {'property': prop['id'], 'u1': unit['id'], 'owner_a': owner['id'], 'scope': scope['id'], 'bank_giro': bank['id']}


async def teil_plan(api, w, year, *, administration, reserve):
    """A finalized plan of the Teil-Abrechnungskreis: Gartenpflege 4.000,00 €, Verwalter `administration`, reserve part `reserve`."""
    plan = await teil_post(api, '/api/economic-plans', {'property_id': w['property'], 'plan_year': year,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31', 'accounting_scope_id': w['scope']})
    values = {'planned_costs': [
        {'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege', 'planned_amount': '4000.00', 'cost_group': 'UMLAGEFAEHIG'},
        {'category_code': 'WEG_VERWALTERKOSTEN', 'label': 'Verwalter', 'planned_amount': administration, 'cost_group': 'NICHT_UMLAGEFAEHIG'}],
        'reserve_contribution_total': reserve}
    await attest_fixture(api, 'economic_plan', plan['id'], values)
    finalized = await api.post(f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    return plan['id']


async def teil_payment(api, w, amount, kind, when):
    payment = await teil_post(api, '/api/payments', {'bank_account_id': w['bank_giro'], 'direction': 'IN', 'amount': amount,
        'value_date': when, 'payment_type': kind, 'period_year': int(when[:4]), 'period_month': int(when[5:7]),
        'owner_profile_id': w['owner_a']})
    booked = await api.post(f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, booked.text
    return payment['id']


def teil_values(w, *costs):
    """The data basis of a statement: Anna's paid advance is read from the bookings; each Kostenbeleg is declared „im Jahr nicht gezahlt“."""
    return {'paid_advances': [{'owner_profile_id': w['owner_a'], 'paid_total': '0.00'}],
            **({'cost_payments': [{'cost_entry_id': cost} for cost in costs]} if costs else {})}


async def teil_statement(api, w, plan, year, *costs, finalize=True):
    run = (await teil_post(api, '/api/weg-settlements', {'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'}))['id']
    if finalize:
        await teil_finalize(api, w, run, *costs)
    return run


async def teil_finalize(api, w, run, *costs):
    await attest_fixture(api, 'settlement', run, teil_values(w, *costs))
    answer = await api.post(f'/api/weg-settlements/{run}/finalize', json=teil_values(w, *costs))
    assert answer.status_code == 200, answer.text
    return answer.json()


async def teil_paid(api, w, run):
    """What the statement shows as paid for Anna, the only owner of the one unit: her row of a per-owner statement (m4.19.0), the
    one block of the unit in a block statement (m4.20.0, which has no `owner_results`)."""
    shown = (await api.get(f'/api/weg-settlements/{run}')).json()
    if 'block_results' in shown:
        return Decimal(statement_block(shown, w['owner_a'])['paid'])
    rows = [row for row in shown['owner_results'] if row['owner_profile_id'] == w['owner_a']]
    assert len(rows) == 1, f"Expected one owner row for Anna in a statement of {shown['engine_version']}, got {len(rows)}"
    return Decimal(rows[0]['paid'])


async def teil_take_back_world(api, seed, migrator_session):
    from tests.test_weg_standing_statement import correction
    w = await teil_world(api, seed)
    plan = await teil_plan(api, w, 2025, administration='8000.00', reserve='0.00')
    await teil_payment(api, w, '11000.00', 'HAUSGELD_VORSCHUSS', '2025-02-01')
    await teil_payment(api, w, '1000.00', 'RUECKLAGENANTEIL', '2025-02-01')
    root = await teil_statement(api, w, plan, 2025)
    assert await teil_paid(api, w, root) == Decimal('12000.00')
    assert (await ledger_of(api, root))['closing_balance'] == '0.00'
    category = await migrator_session.scalar(text("SELECT id FROM cost_category WHERE code='GARTENPFLEGE' AND plan_version=1"))
    await migrator_session.commit()
    cost = await teil_post(api, '/api/cost-entries', {
        'accounting_scope_id': w['scope'], 'property_id': w['property'], 'cost_category_id': str(category),
        'invoice_date': '2025-06-01', 'service_period_from': '2025-01-01', 'service_period_to': '2025-12-31', 'gross_amount': '1000.00',
        'document_number': 'Dachrinne', 'tenant_apportionable': 'UMLAGEFAEHIG'})
    assert (await api.post(f"/api/cost-entries/{cost['id']}/confirm")).status_code == 200
    w['cost'], w['ce_garten'] = cost['id'], cost['id']
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    draft = await correction(api, root)
    w['draft'] = draft
    w['root'] = root
    return w


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['service', 'guard'])
async def test_a_teil_abrechnungskreis_refuses_the_out_of_order_take_back_the_same_way(
        worker_tenant, migrator_session, app_rw_session, boundary):
    """A Teil-Abrechnungskreis with its own reserve has the same bound and keeps all original rows."""
    api, seed = worker_tenant
    w = await teil_take_back_world(api, seed, migrator_session)
    draft = w['draft']
    entries = await out_of_order_entries(api, w, draft)
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    before = await ledger_of(api, draft)
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')
    if boundary == 'service':
        refused = await take_back(api, draft, entries['A'])
        assert (refused.status_code, refused.json().get('detail')) == (422, funding_refusal('0,00 €'))
    else:
        assert await insert_counter(app_rw_session, seed, draft, entries['A'], component='ADJUSTMENT',
                                    amount='-400.00') == 'reserve_payout_evidence_required'
    assert await ledger_of(api, draft) == before
    await assert_funding_and_closing(api, w, app_rw_session, seed, '500.00')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_teil_abrechnungskreis_finalizes_its_correction_draft_with_the_figures_it_corrects_after_the_take_backs(
        worker_tenant, migrator_session, app_rw_session):
    """Rows (a) to (c) of the issue in a Teil-Abrechnungskreis with its own reserve, all through the API with the guard enabled.

    Hand figures: Anna's Soll 12.000,00 € (Gartenpflege 4.000,00 + Verwalter 8.000,00, no reserve part), Hausgeld 11.000,00 € and
    Rücklagenanteil 1.000,00 € booked in 2025: paid 12.000,00 €, Endbestand 0,00 €. The Kostenbeleg K of 1.000,00 € is confirmed after that
    and declared „im Jahr nicht gezahlt“. On the correction draft: W 100 -> -100,00, A -50 -> -150,00, A +30 -> -120,00; take back -50:
    -70,00; W refused „(30,00 €)“; +30: -100,00; W: 0,00. The draft keeps its six rows (no deletion), finalizes with paid 12.000,00 € and
    Endbestand 0,00 € like the statement it corrects, and 2026 (Hausgeld 12.000,00 €) opens and closes at 0,00 € and finalizes.
    """
    api, seed = worker_tenant
    w = await teil_take_back_world(api, seed, migrator_session)
    root, draft = w['root'], w['draft']
    cost = {'id': w['cost']}
    frozen = "SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=CAST(:run AS uuid)"
    root_before = tuple((await rows_of(frozen, run=root))[0])
    pdf_before = (await api.get(f'/api/weg-settlements/{root}/pdf')).content

    assert (await ledger_of(api, draft))['closing_balance'] == '0.00'
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    negative = await add_entry(api, w, draft, 'ADJUSTMENT', '-50.00')
    positive = await add_entry(api, w, draft, 'ADJUSTMENT', '30.00')
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-120.00', Decimal('120.00'))
    assert [row['can_take_back'] for row in own_rows(await ledger_of(api, draft))] == [True, True, True]
    assert (await take_back(api, draft, negative)).status_code == 201
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-70.00', Decimal('70.00'))
    refused = await take_back(api, draft, withdrawal)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': exceeds_sentence('30,00 €')}
    assert (await take_back(api, draft, positive)).status_code == 201
    assert ((await ledger_of(api, draft))['closing_balance'], await funding_of(app_rw_session, seed, w['cost'])) == ('-100.00', Decimal('100.00'))
    assert (await take_back(api, draft, withdrawal)).status_code == 201
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total']) == ('0.00', '0.00', '0.00')
    assert await funding_of(app_rw_session, seed, w['cost']) == Decimal('0.00')
    assert len(own_rows(ledger)) == 6 and not any(row['can_take_back'] for row in own_rows(ledger))

    # Row (c): the draft keeps its rows, so it is not deleted; it finalizes with the figures of the statement it corrects.
    shown = (await api.get(f'/api/weg-settlements/{draft}')).json()
    assert shown['delete_restriction'] == CORRECTION_LEDGER_FINALIZE
    deleted = await api.delete(f'/api/weg-settlements/{draft}')
    assert (deleted.status_code, deleted.json()['detail']) == (409, CORRECTION_LEDGER_FINALIZE)
    assert (await teil_finalize(api, w, draft, cost['id']))['status'] == 'finalized'
    assert await teil_paid(api, w, draft) == await teil_paid(api, w, root) == Decimal('12000.00')
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total'], ledger['frozen']) == ('0.00', '0.00', '0.00', True)
    assert len(own_rows(ledger)) == 6 and not any('can_take_back' in row for row in ledger['entries'])
    # The statement it corrects is as it was, byte for byte.
    assert tuple((await rows_of(frozen, run=root))[0]) == root_before
    assert (await api.get(f'/api/weg-settlements/{root}/pdf')).content == pdf_before

    # The year after starts from the Endbestand of the finalized correction and finalizes.
    plan_2026 = await teil_plan(api, w, 2026, administration='8000.00', reserve='0.00')
    await teil_payment(api, w, '12000.00', 'HAUSGELD_VORSCHUSS', '2026-02-01')
    run_2026 = await teil_statement(api, w, plan_2026, 2026, cost['id'], finalize=False)
    await attest_fixture(api, 'settlement', run_2026, teil_values(w, cost['id']))
    computed = await api.post(f'/api/weg-settlements/{run_2026}/compute', json=teil_values(w, cost['id']))
    assert computed.status_code == 200, computed.text
    later = await ledger_of(api, run_2026)
    assert (later['opening_balance'], later['closing_balance']) == ('0.00', '0.00')
    assert (await teil_finalize(api, w, run_2026, cost['id']))['status'] == 'finalized'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_unit_contribution_correction_of_a_teil_abrechnungskreis_is_reduced_restored_and_taken_back_through_the_api(
        worker_tenant, migrator_session):
    """A Zuführungskorrektur (full, partial, restored) of the correction draft of a Teil-Abrechnungskreis, through the API.

    Hand figures: the plan has costs of 7.000,00 € (Gartenpflege 4.000,00, Verwalter 3.000,00) and a reserve part of 6.000,00 € (Soll 13.000,00 €),
    so of the Hausgeld of 1.300,00 € booked on 01.02.2025 the reserve share is 6.000 / 13.000 x 1.300 = 600,00 €. The manager assigned 100,00 € of
    that payment to the reserve before the plan existed, so the Endbestand E of the statement is 100,00 € and unit 1 has a headroom of
    600,00 - 100,00 = 500,00 €. The correction draft: +100,00 -> E + 100 = 200,00; reduced to 40,00 (counter-entry -60,00): 140,00; restored
    to 100,00 (+60,00): 200,00; „Korrektur löschen“ (-100,00): E = 100,00, headroom 500,00 again. The draft finalizes with E and the following
    year opens at E.
    """
    api, seed = worker_tenant
    from tests.test_weg_standing_statement import correction
    w = await teil_world(api, seed)
    cash = await teil_payment(api, w, '1300.00', 'HAUSGELD_VORSCHUSS', '2025-02-01')
    # A draft Vermögensbericht of the period carries the manual assignment; the plan is finalized after it, as in the reduction tests.
    report = (await teil_post(api, '/api/weg-settlements/asset-reports', {
        'property_id': w['property'], 'accounting_scope_id': w['scope'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}))['id']
    assigned = await api.post(f'/api/weg-settlements/{report}/reserve-ledger/overrides', json={
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '100.00', 'reason': 'Partial cash assignment'})
    assert assigned.status_code == 201, assigned.text
    plan = await teil_plan(api, w, 2025, administration='3000.00', reserve='6000.00')
    root = await teil_statement(api, w, plan, 2025)
    draft = await correction(api, root)

    def headroom(ledger):
        return next(unit['remaining'] for unit in ledger['contribution_headroom'] if unit['unit_id'] == w['u1'])
    path = f'/api/weg-settlements/{draft}/reserve-ledger'
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], headroom(ledger)) == ('100.00', '500.00')
    added = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '100.00', 'reason': 'Abgeglichen'})
    assert added.status_code == 201, added.text
    entry = added.json()['id']
    ledger = await ledger_of(api, draft)
    assert ledger['closing_balance'] == '200.00'
    assert next(row for row in own_rows(ledger) if row['id'] == entry)['can_take_back'] is True
    reduced = await api.post(f'{path}/overrides/{entry}/reduce', json={'reduced_to': '40.00', 'reason': 'Teilweise'})
    assert reduced.status_code == 201, reduced.text
    assert (await ledger_of(api, draft))['closing_balance'] == '140.00'
    restored = await api.post(f'{path}/overrides/{entry}/reduce', json={'reduced_to': '100.00', 'reason': 'Wiederhergestellt'})
    assert restored.status_code == 201, restored.text
    assert (await ledger_of(api, draft))['closing_balance'] == '200.00'
    assert [Decimal(row['amount']) for row in await counters_of(api, draft, entry)] == [Decimal('-60.00'), Decimal('60.00')]
    taken = await take_back(api, draft, entry)
    assert taken.status_code == 201, taken.text
    ledger = await ledger_of(api, draft)
    assert (ledger['closing_balance'], headroom(ledger)) == ('100.00', '500.00')
    assert [Decimal(row['amount']) for row in await counters_of(api, draft, entry)] == [Decimal('-60.00'), Decimal('60.00'), Decimal('-100.00')]
    assert len(await audit_events(migrator_session, draft, 'reserve.contribution_reduced')) == 2
    assert len(await audit_events(migrator_session, draft, 'reserve.contribution_restored')) == 1
    assert await audit_events(migrator_session, draft, 'reserve.override_reversed') == []
    # The correction finalizes with the Endbestand of the statement it corrects, and the following year opens at it.
    await teil_finalize(api, w, draft)
    assert (await ledger_of(api, draft))['closing_balance'] == '100.00'
    plan_2026 = await teil_plan(api, w, 2026, administration='3000.00', reserve='6000.00')
    run_2026 = await teil_statement(api, w, plan_2026, 2026, finalize=False)
    await attest_fixture(api, 'settlement', run_2026, teil_values(w))
    computed = await api.post(f'/api/weg-settlements/{run_2026}/compute', json=teil_values(w))
    assert computed.status_code == 200, computed.text
    assert (await ledger_of(api, run_2026))['opening_balance'] == '100.00'
