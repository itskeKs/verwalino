"""Portable reserve histories, including corrections that only make sense as a whole."""
import json
import re
import uuid
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.engine.canonical import canonical_sha256
from app.services.organization_export_service import inventory
from app.services.organization_import_service import remap
from tests.financial_coverage_helpers import attest_fixture, reserve_evidence
from tests.test_m4_weg import _seed_weg
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import (
    archive_with_entity_rows, import_target as import_target, repack, source_organization_deleted,
)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_reserve_ledger import (
    add_entry, correct_cost, evidence_body, finalize_declared, isolated_reserve_admin as isolated_reserve_admin,
    ledger_of, make_cost, reserve_payout, reserve_world, take_back, teil_world, teil_plan, teil_payment, teil_post, teil_statement,
)
from tests.test_weg_correction_draft_deletion import asset_values
from tests.test_weg_draft_deletion import asset_draft
from tests.test_weg_standing_statement import correction

pytestmark = pytest.mark.engine_m4_20
IBAN = 'DE89370400440532013000'
LEDGER = 'reserve_ledger_entry'

# Each history declares its actual shapes, payment count, net funding and Endbestand.
CASES = {
    'finalized withdrawal': (['WITHDRAWAL'], 0, 100, -100),
    'finalized opening': (['OPENING'], 0, 0, 300),
    'finalized take-backs': (['WITHDRAWAL', 'ADJUSTMENT', 'ADJUSTMENT counter',
                              'WITHDRAWAL counter', 'WITHDRAWAL'], 0, 100, -100),
    'finalized report': (['WITHDRAWAL', 'WITHDRAWAL counter'], 0, 0, 0),
    'draft beside report': (['WITHDRAWAL'], 0, 100, -100),
    'lowered cost': (['WITHDRAWAL'], 0, 400, -400),
    'payout after take-back': (['WITHDRAWAL', 'WITHDRAWAL counter'], 1, 1000, -1000),
    'remaining payout': ([], 1, 400, -400),
    'two Stornos': ([], 5, 1000, -1000),
    'funding link': (['FUNDING'], 1, 1000, -1000),
    'both taken back': (['WITHDRAWAL', 'ADJUSTMENT', 'ADJUSTMENT counter', 'WITHDRAWAL counter'], 0, 0, 0),
    'clerk': (['WITHDRAWAL'], 0, 100, -100),
    'unit': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 1, None, 120),
    'unit after Storno': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 2, None, 120),
}


def shape(row):
    component = row['component']
    if component == 'CONTRIBUTION':
        component += ' payment' if row['payment_id'] else ' unit'
    return component + (' counter' if row['reverses_entry_id'] else '')


@pytest.mark.asyncio
async def test_every_database_component_and_counter_has_a_round_trip(rent_db):
    checks = await rent_db.scalars(text("""
        SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid='reserve_ledger_entry'::regclass AND contype='c'
          AND conname='reserve_ledger_entry_component_check'
    """))
    components = set(re.findall(r"'([A-Z_]+)'", ' '.join(checks)))
    declared = {kind for shapes, *_ in CASES.values() for kind in shapes}
    assert components == {kind.split()[0] for kind in declared}
    assert declared == {
        'OPENING', 'WITHDRAWAL', 'WITHDRAWAL counter', 'ADJUSTMENT', 'ADJUSTMENT counter',
        'FUNDING', 'CONTRIBUTION payment', 'CONTRIBUTION unit', 'CONTRIBUTION unit counter',
    }


async def unit_history(api, seed, *, storno=False):
    w = await teil_world(api, seed, export=True)
    cash = await teil_payment(api, w, '1300.00', 'HAUSGELD_VORSCHUSS', '2025-02-01')
    report = (await teil_post(api, '/api/weg-settlements/asset-reports', {
        'property_id': w['property'], 'accounting_scope_id': w['scope'],
        'period_start': '2025-01-01', 'period_end': '2025-12-31'}))['id']
    assigned = await api.post(f'/api/weg-settlements/{report}/reserve-ledger/overrides', json={
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '100.00', 'reason': 'Partial cash assignment'})
    assert assigned.status_code == 201, assigned.text
    plan = await teil_plan(api, w, 2025, administration='3000.00', reserve='6000.00')
    w['run'] = await teil_statement(api, w, plan, 2025)
    draft = await correction(api, w['run'])
    path = f'/api/weg-settlements/{draft}/reserve-ledger/overrides'
    added = await api.post(path, json={
        'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': '100.00', 'reason': 'Reconciled'})
    assert added.status_code == 201, added.text
    original = added.json()['id']
    for amount in ('40.00', '100.00', '20.00'):
        reduced = await api.post(f'{path}/{original}/reduce', json={'reduced_to': amount, 'reason': 'Reviewed'})
        assert reduced.status_code == 201, reduced.text
    if storno:
        reversed_payment = await api.post(f'/api/payments/{cash}/reverse')
        assert reversed_payment.status_code == 201, reversed_payment.text
    return {**w, 'run': draft, 'original': original, 'last': reduced.json()['id']}


async def cost_world(api, seed, *, report=False):
    if report:
        w = _seed_weg(seed, iban=IBAN)
        w['run'] = await asset_draft(api, w, 2025)
    else:
        w = await reserve_world(api, seed, iban=IBAN)
    w['cost'] = await make_cost(api, w)
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    return w


async def cancel_entry(api, w, component, amount):
    entry = await add_entry(api, w, w['run'], component, amount)
    answer = await take_back(api, w['run'], entry)
    assert answer.status_code == 201, answer.text


async def make_history(case, api, seed, world):
    if case.startswith('unit'):
        return await unit_history(api, seed, storno=case == 'unit after Storno')
    report = case == 'finalized report'
    w = await cost_world(api, seed, report=report)
    run = w['run']
    if case == 'finalized opening':
        answer = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides',
            json={'component': 'OPENING', 'amount': '300.00', 'reason': 'Opening balance'})
        assert answer.status_code == 201, answer.text
    elif case in ('finalized take-backs', 'both taken back'):
        withdrawal = await add_entry(api, w, run, 'WITHDRAWAL', '500.00')
        await cancel_entry(api, w, 'ADJUSTMENT', '400.00')
        assert (await take_back(api, run, withdrawal)).status_code == 201
        if case == 'finalized take-backs':
            await add_entry(api, w, run, 'WITHDRAWAL', '100.00')
    elif case == 'finalized report':
        await cancel_entry(api, w, 'WITHDRAWAL', '100.00')
    elif case == 'payout after take-back':
        await cancel_entry(api, w, 'WITHDRAWAL', '600.00')
        await reserve_payout(api, w, '1000.00')
    elif case == 'remaining payout':
        await reserve_payout(api, w, '400.00')
        w['cost'] = await correct_cost(api, w['cost'], gross_amount='500.00')
    elif case == 'two Stornos':
        for _ in range(2):
            cash = await reserve_payout(api, w, '1000.00')
            reversed_payment = await api.post(f'/api/payments/{cash}/reverse')
            assert reversed_payment.status_code == 201, reversed_payment.text
        await reserve_payout(api, w, '1000.00')
    elif case == 'funding link':
        cash = await reserve_payout(api, w, '1000.00')
        linked = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json={
            **evidence_body(w, 'FUNDING', '0.00'), 'payment_id': cash})
        assert linked.status_code == 201, linked.text
    elif case == 'lowered cost':
        await add_entry(api, w, run, 'WITHDRAWAL', '400.00')
    elif case == 'clerk':
        async with api_client(world, 'clerk') as clerk:
            await add_entry(clerk, w, run, 'WITHDRAWAL', '100.00')
    elif case == 'finalized withdrawal':
        opening = Decimal((await ledger_of(api, run))['closing_balance'])
        await add_entry(api, w, run, 'WITHDRAWAL', '100.00', reason=str(seed['org_a_id']))
        assert Decimal((await ledger_of(api, run))['closing_balance']) == opening - 100

    if case == 'draft beside report':
        await add_entry(api, w, run, 'WITHDRAWAL', '100.00')
        report = True
        run = await asset_draft(api, w, 2025)
    if report:
        values = asset_values(w)
        await attest_fixture(api, 'settlement', run, values)
        answer = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
        assert answer.status_code == 200, answer.text
    elif case.startswith('finalized') or case == 'funding link':
        await finalize_declared(api, w, run)
    if case in ('lowered cost', 'funding link'):
        w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
    return w


async def history(db, org, cost):
    params = {'org': org, 'cost': uuid.UUID(cost) if cost else None}
    entries = (await db.scalars(text("""
        SELECT to_jsonb(e) FROM reserve_ledger_entry e WHERE organization_id=:org
    """), params)).all()
    payments = (await db.scalars(text("""
        SELECT to_jsonb(p) FROM payment p WHERE organization_id=:org
    """), params)).all()
    funding = await db.scalar(text('SELECT reserve_funded_amount(:org,:cost,NULL)'), params) if cost else None
    await db.rollback()
    return entries, payments, funding


async def newest_first(api):
    archive = await api.post('/api/organizations/export')
    assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    for name in (LEDGER, 'payment', 'settlement_run'):
        path = f'entities/{name}.jsonl'
        rows = sorted(files[path].splitlines(), key=lambda line: datetime.fromisoformat(json.loads(line)['created_at']), reverse=True)
        if name == LEDGER:
            # Newest first alone gives 100 -> 20 -> 80 -> 20, a legal replay.
            # Put both reductions ahead of the restoration to expose the transient negative balance.
            rows.sort(key=lambda line: (row := json.loads(line))['component'] == 'CONTRIBUTION'
                      and bool(row['reverses_entry_id']) and Decimal(row['amount']) > 0)
        files[path] = b''.join(line + b'\n' for line in rows)
    return files


async def check_remaining_payout(api, w, ids):
    for amount, status in [('100.01', 422), ('100.00', 200)]:
        draft = await api.post('/api/payments', json={
            'bank_account_id': ids['bank_account'][w['bank_giro']], 'direction': 'OUT', 'amount': amount,
            'value_date': '2025-02-01', 'payment_type': 'RUECKLAGENENTNAHME',
            'reserve_cost_entry_id': ids['cost_entry'][w['cost']],
            'reserve_register_entry_id': ids['resolution_register_entry'][w['register']]})
        assert draft.status_code == 201, draft.text
        booked = await api.post(f"/api/payments/{draft.json()['id']}/book")
        assert booked.status_code == status, booked.text
        if status == 422:
            assert booked.json()['detail']['code'] == 'RESERVE_PAYOUT_EVIDENCE_REQUIRED'


async def assert_append_only(db, target, entry):
    await db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                     {'org': str(target['org']), 'actor': str(target['admin'])})
    for statement, state in [('UPDATE reserve_ledger_entry SET amount=0', '42501'),
                             ('DELETE FROM reserve_ledger_entry', '23514')]:
        with pytest.raises(DBAPIError) as refused:
            async with db.begin_nested():
                await db.execute(text(statement + ' WHERE id=:entry'), {'entry': uuid.UUID(entry)})
        assert refused.value.orig.sqlstate == state
        if state == '23514':
            assert refused.value.orig.__cause__.constraint_name == 'reserve_ledger_append_only'


@pytest.mark.asyncio
@pytest.mark.parametrize('case', CASES)
async def test_restore_keeps_the_complete_reserve_history(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store, app_rw_session):
    api, seed = isolated_reserve_admin
    w = await make_history(case, api, seed, rent_world)
    shapes, count, funded, closing = CASES[case]
    entries, payments, funding = await history(rent_db, rent_world['org'], w.get('cost'))
    assert sorted(map(shape, entries)) == sorted(shapes)
    assert len(payments) == count
    assert entries or payments
    if case.startswith('unit'):
        assert sum(row['amount'] for row in entries if row['unit_id']) == 20
        assert [row['amount'] for row in entries if row['payment_id']] == [100]
    if case == 'funding link':
        assert entries[0]['amount'] == 0
    assert funding == funded
    before = await ledger_of(api, w['run'])
    assert Decimal(before['closing_balance']) == closing
    assert before['entries']
    files = await newest_first(api)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', repack(files))})
        assert restored.status_code == 200, restored.text
        result = restored.json()
        ids = result['id_map']
        assert result['row_counts'][LEDGER] == len(entries)
        assert result['row_counts']['payment'] == len(payments)
        identities = {old: new for mapping in ids.values() for old, new in mapping.items()}
        identities[str(rent_world['org'])] = str(import_target['org'])
        cost = ids['cost_entry'][w['cost']] if w.get('cost') else None
        actual, cash, net = await history(rent_db, import_target['org'], cost)
        assert net == funded
        assert {row['id']: row for row in actual} == {
            ids[LEDGER][row['id']]: {**remap(row, identities), 'reason': row['reason']} for row in entries}
        fields = ('id', 'amount', 'status', 'payment_type', 'reverses_id', 'reversed_by_id',
                  'reserve_cost_entry_id', 'reserve_register_entry_id')
        assert {row['id']: {k: row[k] for k in fields} for row in cash} == {
            ids['payment'][row['id']]: remap({k: row[k] for k in fields}, identities) for row in payments}
        run = ids['settlement_run'][w['run']]
        after = await ledger_of(target, run)
        assert after['closing_balance'] == before['closing_balance']
        expected = [{**remap(row, identities), **({'reason': row['reason']} if 'reason' in row else {})}
                    for row in before['entries']]
        # A draft breaks ties between monthly plan rows by the new unit UUID.
        # Compare those by unit, and require the movement order itself to survive.
        def movements(rows):
            return [row for row in rows if row['kind'] != 'PLANNED']

        def planned(rows):
            return sorted((row for row in rows if row['kind'] == 'PLANNED'), key=lambda row: json.dumps(row, sort_keys=True))

        assert movements(after['entries']) == movements(expected)
        assert planned(after['entries']) == planned(expected)
        if case == 'finalized opening':
            assert after['frozen'] and after['opening_balance'] == '300.00'
            payload, digest = (await rent_db.execute(text("""
                SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=:id
            """), {'id': uuid.UUID(run)})).one()
            assert canonical_sha256(payload) == digest
        if case == 'finalized withdrawal':
            audit_reason = await rent_db.scalar(text("""
                SELECT payload_diff->>'reason' FROM audit_event
                WHERE organization_id=:org AND entity_type='settlement_run' AND entity_id=:run
                  AND action='reserve.override_added' AND payload_diff->>'entry_id'=:entry
            """), {'org': import_target['org'], 'run': uuid.UUID(run), 'entry': actual[0]['id']})
            assert audit_reason == actual[0]['reason'] == str(seed['org_a_id'])
            await assert_append_only(app_rw_session, import_target, actual[0]['id'])
        if case == 'clerk':
            clerk = ids['user'][str(rent_world['clerk'])]
            assert actual[0]['created_by'] == clerk
            row = (await rent_db.execute(text('SELECT is_active,password_hash FROM "user" WHERE id=:id'),
                                         {'id': uuid.UUID(clerk)})).one()
            assert row == (False, '!')
        if case == 'remaining payout':
            await check_remaining_payout(target, w, ids)
            assert (await history(rent_db, import_target['org'], cost))[2] == 500


async def assert_empty_target(db, target):
    org = target['org']
    for name in await inventory(db):
        if name in ('organization', 'cost_category'):
            continue
        count = await db.scalar(text(f'SELECT count(*) FROM "{name}" WHERE organization_id=:org'), {'org': org})
        assert count == (1 if name in ('membership', 'user') else 0), name
    membership = (await db.execute(text('SELECT user_id,role FROM membership WHERE organization_id=:org'),
                                   {'org': org})).one()
    assert membership == (target['admin'], 'OWNER_ADMIN')


@pytest.mark.asyncio
@pytest.mark.parametrize('forgery', ['overfunded', 'excess adjustment', 'finalized copy', 'negative unit', 'single'])
async def test_forged_reserve_history_is_refused_without_restoring_any_rows(
        forgery, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    entity = LEDGER
    if forgery == 'negative unit':
        w = await unit_history(api, seed)
        changed, amount = w['last'], '-120.00'
        refused = [w['original']]
    else:
        w = await cost_world(api, seed)
        run = w['run']
        if forgery in ('finalized copy', 'single'):
            changed = await add_entry(api, w, run, 'WITHDRAWAL', '100.00')
            if forgery == 'finalized copy':
                await finalize_declared(api, w, run)
                refused = [str(uuid.uuid4())]
            else:
                amount = '1100.00'
        else:
            await add_entry(api, w, run, 'WITHDRAWAL', '600.00')
            component = 'ADJUSTMENT' if forgery == 'excess adjustment' else 'WITHDRAWAL'
            changed = await add_entry(api, w, run, component, '100.00')
            amount = '700.00' if component == 'ADJUSTMENT' else '500.00'
            entity, refused = 'cost_entry', [w['cost']]

    def forge(rows):
        row, = [r for r in rows if r['id'] == changed]
        if forgery == 'finalized copy':
            rows.append({**row, 'id': refused[0], 'source_id': refused[0]})
        else:
            row['amount'] = amount
        return rows

    archive = archive_with_entity_rows(await newest_first(api), LEDGER, forge)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    if forgery == 'single':
        assert detail['code'] == 'IMPORT_INTEGRITY_REFUSAL'
    else:
        assert detail['code'] == 'IMPORT_RESERVE_LEDGER_STATE', detail
        assert (detail['entity'], detail['source_ids'], detail['count']) == (entity, sorted(refused), len(refused))
    await assert_empty_target(rent_db, import_target)


@pytest.mark.no_db
@pytest.mark.parametrize('items, expected, last_status', [
    ([(1000, None)], 1000, 'confirmed'),
    ([(1000, 1), (100, None)], 1000, 'confirmed'),
    ([(100, 1), (1000, None)], 1000, 'confirmed'),
    ([(600, 2), (400, 2), (700, None)], 1000, 'confirmed'),
    ([(1000, 1), (1500, None)], 1000, 'draft'),
])
def test_reserve_chain_bound(items, expected, last_status):
    from types import SimpleNamespace
    from app.services.organization_import_service import reserve_chain_bounds

    costs = {i: SimpleNamespace(superseded_by_id=successor, gross_amount=Decimal(amount),
                                status=last_status if successor is None else 'confirmed')
             for i, (amount, successor) in enumerate(items)}
    assert reserve_chain_bounds(costs, {0}) == {len(items) - 1: expected}


@pytest.mark.asyncio
async def test_reserve_restore_guard_round_trip(migrator_session):
    from importlib import import_module
    from tests.test_reserve_ledger import run_revision_step

    revision = import_module('migrations.versions.0254_import_restores_reserve_ledger')
    session = migrator_session

    async def guards():
        return {name: await session.scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'),
                                           {'name': f'public.{name}'}) for name in revision.PATCHES}

    savepoint = await session.begin_nested()
    try:
        current = await guards()
        for role in ('app_rw', 'app_worker', 'app_review'):
            assert not await session.scalar(text("SELECT has_function_privilege(:role,:sig,'EXECUTE')"),
                                            {'role': role, 'sig': revision.SIGNATURE})
        await session.run_sync(lambda sync: run_revision_step(revision.downgrade, sync))
        previous = await guards()
        assert all('import_restores_reserve_row' not in body for body in previous.values())
        assert await session.scalar(text('SELECT to_regprocedure(:sig)'), {'sig': revision.SIGNATURE}) is None
        await session.run_sync(lambda sync: run_revision_step(revision.upgrade, sync))
        assert await guards() == current
        await session.run_sync(lambda sync: run_revision_step(revision.downgrade, sync))
        assert await guards() == previous
        for name, changes in revision.PATCHES.items():
            altered = await session.begin_nested()
            token = changes[0][0]
            await session.execute(text(previous[name].replace(token, token.replace(' ', '  ', 1))))
            before = await guards()
            with pytest.raises(RuntimeError, match='does not hold the text'):
                await session.run_sync(lambda sync: run_revision_step(revision.upgrade, sync))
            assert await guards() == before
            assert await session.scalar(text('SELECT to_regprocedure(:sig)'), {'sig': revision.SIGNATURE}) is None
            await altered.rollback()
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_live_reserve_insert_still_requires_an_open_period(client_a_admin, seed_data, app_rw_session):
    from tests.test_reserve_ledger import finalize

    world = await reserve_world(client_a_admin, seed_data)
    await finalize(client_a_admin, world)
    session = app_rw_session
    admin, clerk = seed_data['user_a_admin_id'], seed_data['user_a_clerk_id']
    org = seed_data['org_a_id']

    async def sign_in(user, organization):
        await session.execute(text("""SELECT set_config('app.current_org_id',:org,true),
            set_config('app.current_user_id',:user,true)"""), {'org': str(organization), 'user': str(user)})

    await sign_in(admin, org)
    # This draft has the right xmin. Only the marker could admit an opening
    # beside the finalized annual statement, so each condition matters.
    draft = uuid.uuid4()
    await session.execute(text("""INSERT INTO settlement_run
        (id,organization_id,property_id,run_type,period_start,period_end,status,engine_version,advance_payments_source)
        VALUES (:id,:org,:property,'VERMOEGENSBERICHT','2025-01-01','2025-12-31','draft','0.1','MANUAL')"""),
        {'id': draft, 'org': org, 'property': world['property']})
    for case in ('missing', 'wrong_id', 'malformed', 'array', 'extra_key', 'committed', 'clerk', 'colleague', 'foreign'):
        identity = uuid.uuid4()
        foreign = case == 'foreign'
        actor = seed_data['user_b_admin_id'] if foreign else clerk if case == 'clerk' else admin
        organization = seed_data['org_b_id'] if foreign else org
        await sign_in(actor, organization)
        creator = clerk if case == 'colleague' else actor
        named = {'entry_id': str(uuid.uuid4() if case == 'wrong_id' else identity), 'created_by': str(creator)}
        if case == 'extra_key':
            named['other'] = True
        if case != 'missing':
            marker = {'malformed': '{', 'array': json.dumps([named])}.get(case, json.dumps(named))
            await session.execute(text("SELECT set_config('app.organization_import_reserve_ledger_entry',:marker,true)"),
                                  {'marker': marker})
        with pytest.raises(DBAPIError) as error:
            async with session.begin_nested():
                await session.execute(text("""INSERT INTO reserve_ledger_entry
                    (id,organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by)
                    VALUES (:id,:org,:property,:run,'2025-01-01','OPENING',300,'Opening',:actor)"""),
                    {'id': identity, 'org': organization, 'property': world['property'],
                     'run': world['run'] if case == 'committed' else draft, 'actor': creator})
        assert error.value.orig.sqlstate == '23514', case
        if case not in ('foreign', 'colleague'):
            assert error.value.orig.__cause__.constraint_name == 'reserve_period_finalized', case
        await sign_in(admin, org)
        assert not await session.scalar(text('SELECT EXISTS(SELECT FROM reserve_ledger_entry WHERE id=:id)'), {'id': identity})
