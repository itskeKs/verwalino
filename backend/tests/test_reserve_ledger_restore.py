"""Portable reserve histories, including corrections that only make sense as a whole."""
import json
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.engine.canonical import canonical_sha256
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.services.organization_export_service import inventory
from app.services.organization_import_service import remap
from tests.financial_coverage_helpers import attest_fixture, reserve_evidence
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m4_weg import _create_and_finalize_plan, _seed_weg
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import (
    archive_with_entity_rows, import_target as import_target, repack, source_organization_deleted,
)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_reserve_ledger import (
    add_entry, correct_cost, evidence_body, finalize_declared, isolated_reserve_admin as isolated_reserve_admin,
    ledger_of, make_cost, reserve_payout, reserve_world, take_back, teil_world, teil_plan, teil_payment, teil_post, teil_statement,
    payment, teil_finalize,
)
from tests.test_weg_correction_draft_deletion import asset_values
from tests.test_weg_draft_deletion import asset_draft
from tests.test_weg_standing_statement import add_statement, correction, next_year, reserve_scopes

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
    'frozen payout with correction': ([], 1, 1000, -1000),
    'both taken back': (['WITHDRAWAL', 'ADJUSTMENT', 'ADJUSTMENT counter', 'WITHDRAWAL counter'], 0, 0, 0),
    'clerk': (['WITHDRAWAL'], 0, 100, -100),
    'unit': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 1, None, 120),
    'unit after Storno': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 2, None, 120),
    'unit finalized': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 1, None, 120),
    'unit limit': (['CONTRIBUTION payment', 'CONTRIBUTION unit'] + ['CONTRIBUTION unit counter'] * 3, 1, None, 120),
    'late payout': (['FUNDING'], 1, 1000, -1000),
    'finalized late payout': (['FUNDING'], 1, 1000, -1000),
    'deleted report correction': (['WITHDRAWAL'], 0, 100, -100),
    'corrected statement and report': (['WITHDRAWAL', 'WITHDRAWAL counter', 'WITHDRAWAL'], 0, 100, -100),
    'all taken back': (['WITHDRAWAL', 'WITHDRAWAL counter', 'ADJUSTMENT', 'ADJUSTMENT counter'] * 2, 0, 0, 0),
    'corrected cost with room': (['WITHDRAWAL', 'ADJUSTMENT', 'WITHDRAWAL'], 0, 100, -100),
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


@pytest.mark.no_db
def test_contributions_cannot_combine_different_plans_or_reuse_another_payers_share():
    from app.engine.reserve_restore import excess_contributions

    # Each payer has room for €100 in either of two units under different
    # plans. Their common unit can use both payments, but only once each.
    pools = [(Decimal(100), {'a': Decimal(100), 'b': Decimal(100)}),
             (Decimal(100), {'b': Decimal(100), 'c': Decimal(100)})]
    assert not excess_contributions({'a': Decimal(100), 'b': Decimal(100)}, pools)
    assert not excess_contributions({'a': Decimal(100), 'c': Decimal(100)}, pools)
    assert excess_contributions({'a': Decimal(100), 'b': Decimal('0.01'), 'c': Decimal(100)}, pools)
    # Unrelated cash cannot cover a shortfall in this group.
    assert excess_contributions({'a': Decimal(100), 'b': Decimal(100), 'c': Decimal(100)},
                                [*pools, (Decimal(100), {'d': Decimal(100)})])


@pytest.mark.no_db
def test_each_field_written_to_a_frozen_override_is_checked():
    from app.engine.reserve_ledger import override_row
    from app.repositories.reserve_ledger_repo import matches_frozen_override

    entry = SimpleNamespace(id=uuid.uuid4(), entry_date=date(2025, 12, 31), amount=Decimal('100.00'),
                            reason='Reconciled', component='WITHDRAWAL', cost_entry_id=uuid.uuid4(),
                            register_entry_id=uuid.uuid4(), reverses_entry_id=uuid.uuid4(), unit_id=None)
    for fields in ({}, {'component': 'CONTRIBUTION', 'unit_id': uuid.uuid4(), 'cost_entry_id': None,
                        'register_entry_id': None, 'reverses_entry_id': None}):
        source = SimpleNamespace(**{**vars(entry), **fields})
        line = override_row(source, Decimal('20.00'))
        assert matches_frozen_override(line, source, Decimal('20.00'))
        for field in line:
            assert not matches_frozen_override({**line, field: None}, source, Decimal('20.00')), field


async def unit_history(api, seed, *, storno=False, amount='100.00', finalized=False):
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
        'component': 'CONTRIBUTION', 'unit_id': w['u1'], 'amount': amount, 'reason': 'Reconciled'})
    assert added.status_code == 201, added.text
    original = added.json()['id']
    for target in ('40.00', amount, '20.00'):
        reduced = await api.post(f'{path}/{original}/reduce', json={'reduced_to': target, 'reason': 'Reviewed'})
        assert reduced.status_code == 201, reduced.text
    if storno:
        reversed_payment = await api.post(f'/api/payments/{cash}/reverse')
        assert reversed_payment.status_code == 201, reversed_payment.text
    if finalized:
        await teil_finalize(api, w, draft)
    return {**w, 'run': draft, 'original': original, 'last': reduced.json()['id'], 'assigned': assigned.json()['id']}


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


async def link_funding(api, w, run, cash, reason='Erfasst'):
    linked = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json={
        **evidence_body(w, 'FUNDING', '0.00', reason), 'payment_id': cash})
    assert linked.status_code == 201, linked.text
    return linked.json()['id']


async def late_payout(api, seed, *, finalized=False):
    w = await cost_world(api, seed)
    await finalize_declared(api, w, w['run'])
    cash = await reserve_payout(api, w, '1000.00')
    later = await asset_draft(api, w, 2026)
    funding = await link_funding(api, w, later, cash)
    if finalized:
        await finalize_report(api, w, later)
    draft = await correction(api, w['run'])
    return {**w, 'run': later, 'root': w['run'], 'draft': draft, 'funding': funding}


async def finalize_report(api, w, run):
    values = asset_values(w)
    await attest_fixture(api, 'settlement', run, values)
    answer = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
    assert answer.status_code == 200, answer.text


async def corrected_history(api, w, case):
    if case == 'deleted report correction':
        report = await asset_draft(api, w, 2025)
        await finalize_report(api, w, report)
        draft = await correction(api, report)
        await add_entry(api, w, w['run'], 'WITHDRAWAL', '100.00')
        assert (await api.delete(f'/api/weg-settlements/{draft}')).status_code == 204
        refused = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides",
                                 json=evidence_body(w, 'WITHDRAWAL', '100.00'))
        assert refused.status_code == 409 and refused.json()['detail']['code'] == 'RESERVE_PERIOD_FINALIZED'
        return w

    await finalize_declared(api, w, w['run'])
    draft = await correction(api, w['run'])
    if case == 'all taken back':
        entries = [await add_entry(api, w, draft, component, amount) for component, amount in (
            ('WITHDRAWAL', '200.00'), ('WITHDRAWAL', '300.00'), ('ADJUSTMENT', '100.00'), ('ADJUSTMENT', '-250.00'))]
        for entry in reversed(entries):
            answer = await take_back(api, draft, entry)
            assert answer.status_code == 201, answer.text
        return {**w, 'run': draft}

    await cancel_entry(api, {**w, 'run': draft}, 'WITHDRAWAL', '100.00')
    await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    await finalize_declared(api, w, draft)
    report = await asset_draft(api, w, 2025)
    await finalize_report(api, w, report)
    return {**w, 'run': report}


async def make_history(case, api, seed, world):
    if case.startswith('unit'):
        return await unit_history(api, seed, storno=case == 'unit after Storno', finalized=case == 'unit finalized',
                                  amount='500.00' if case == 'unit limit' else '100.00')
    if case in ('late payout', 'finalized late payout'):
        return await late_payout(api, seed, finalized=case == 'finalized late payout')
    report = case == 'finalized report'
    w = await cost_world(api, seed, report=report)
    run = w['run']
    if case in ('deleted report correction', 'corrected statement and report', 'all taken back'):
        return await corrected_history(api, w, case)
    if case == 'corrected cost with room':
        await add_entry(api, w, run, 'WITHDRAWAL', '900.00')
        await add_entry(api, w, run, 'ADJUSTMENT', '850.00')
        w['cost'] = await correct_cost(api, w['cost'], gross_amount='100.00')
        await add_entry(api, w, run, 'WITHDRAWAL', '50.00')
    elif case == 'finalized opening':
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
    elif case == 'frozen payout with correction':
        await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT',
                      evidence={'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register'],
                                'note': str(seed['org_a_id'])})
        await finalize_declared(api, w, run)
        await correction(api, run)
    elif case == 'funding link':
        cash = await reserve_payout(api, w, '1000.00')
        await link_funding(api, w, run, cash)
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
        await finalize_report(api, w, run)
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


async def check_remaining_payout(api, w, ids, attempts):
    for amount, status in attempts:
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
    if case == 'finalized late payout':
        assert_frozen_payment_fields(files)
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
        if case == 'frozen payout with correction':
            assert cash[0]['note'] == str(seed['org_a_id'])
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
        if case == 'frozen payout with correction':
            next(row for row in expected if row.get('payment_id'))['payment_note'] = str(seed['org_a_id'])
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
            await check_remaining_payout(target, w, ids, [('100.01', 422), ('100.00', 200)])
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


ORIGINAL_FORGERIES = ('overfunded', 'excess adjustment', 'finalized copy', 'negative unit', 'single')


@pytest.mark.asyncio
@pytest.mark.parametrize('forgery', ORIGINAL_FORGERIES)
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


UNIT_FORGERIES = {
    'unit original': '999999.00',
    'unit restored above original': '-280.00',
    'unit reduced below peak': '600.00',
    'unit cent': '500.01',
    'unit total': '650.00',
    'finalized assignment': '90.00',
    'finalized unit counter': '-10.00',
}
PERIOD_FORGERIES = (
    'inherited withdrawal', 'period finalized', 'later opening', 'opening beside statement',
    'opening after draft', 'changed opening', 'missing withdrawal', 'late correction', 'late on finalized',
)
COST_FORGERIES = (
    'lowered gross', 'phantom peak', 'adjustment counter peak', 'withdrawal counter floor',
    'excess adjustment counter', 'payout peak', 'linked payout peak', 'missing Storno funding',
)


def duplicate(rows, original, **fields):
    key = str(uuid.uuid4())
    created = max(datetime.fromisoformat(row['created_at']) for row in rows) + timedelta(seconds=1)
    rows.append({**original, 'id': key, 'source_id': key, 'created_at': created.isoformat(), **fields})
    return key


def counter(rows, original, amount):
    return duplicate(rows, original, amount=amount, reverses_entry_id=original['id'])


async def forge_unit(api, seed, case):
    w = await unit_history(api, seed, finalized=case.startswith('finalized'))
    changed = {'finalized assignment': w['assigned'], 'unit restored above original': w['last']}.get(case, w['original'])
    refused = [w['assigned'] if case == 'finalized assignment' else w['original']]

    def change(rows):
        original = next(row for row in rows if row['id'] == w['original'])
        amount = UNIT_FORGERIES[case]
        if case == 'finalized unit counter':
            refused[:] = [counter(rows, original, amount)]
        elif case == 'unit total':
            refused.append(duplicate(rows, original, amount=amount))
        else:
            next(row for row in rows if row['id'] == changed)['amount'] = amount
        if case == 'unit restored above original':
            counter(rows, original, '200.00')
        elif case == 'unit reduced below peak':
            counter(rows, original, '-300.00')
        return rows

    archive = archive_with_entity_rows(await newest_first(api), LEDGER, change)
    return archive, LEDGER, refused


async def forge_period(api, seed, case):
    if case.startswith('late'):
        w = await late_payout(api, seed)
        files = await newest_first(api)
        if case == 'late correction':
            def move_correction(rows):
                draft = next(row for row in rows if row['id'] == w['draft'])
                draft['created_at'] = '2025-01-01T00:00:00+00:00'
                return rows

            archive = archive_with_entity_rows(files, 'settlement_run', move_correction)
        else:
            def move_link(rows):
                rows[0].update(settlement_run_id=w['root'], entry_date='2025-12-31')
                return rows

            archive = archive_with_entity_rows(files, LEDGER, move_link)
        return archive, LEDGER, [w['funding']]

    w = await cost_world(api, seed)
    run = w['run']
    if case in ('inherited withdrawal', 'period finalized', 'missing withdrawal'):
        await add_entry(api, w, run, 'WITHDRAWAL', '1000.00' if case == 'inherited withdrawal' else '100.00')
    if case == 'changed opening':
        answer = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides',
                                json={'component': 'OPENING', 'amount': '300.00', 'reason': 'Opening'})
        assert answer.status_code == 201, answer.text
    if case != 'opening after draft':
        await finalize_declared(api, w, run)
    if case == 'missing withdrawal':
        archive = archive_with_entity_rows(await newest_first(api), LEDGER, lambda rows: [])
        return archive, 'settlement_run', [run]
    if case == 'inherited withdrawal':
        draft = await correction(api, run)
    elif case == 'later opening':
        draft = await next_year(api, w)
    elif case != 'changed opening':
        draft = await asset_draft(api, w, 2026 if case == 'opening after draft' else 2025)
    refused = []
    files = await newest_first(api)
    runs = [json.loads(line) for line in files['entities/settlement_run.jsonl'].splitlines()]
    created = max(datetime.fromisoformat(row['created_at']) for row in runs) + timedelta(seconds=1)

    def change(rows):
        if case == 'changed opening':
            rows[0]['amount'] = '400.00'
            refused.append(rows[0]['id'])
        elif case == 'inherited withdrawal':
            refused.append(duplicate(rows, rows[0], settlement_run_id=draft, amount='-1000.00', created_at=created.isoformat(),
                                     reverses_entry_id=rows[0]['id']))
        elif case == 'period finalized':
            refused.append(duplicate(rows, rows[0], settlement_run_id=draft, created_at=created.isoformat()))
        else:
            key = str(uuid.uuid4())
            rows.append({'id': key, 'source_id': key, 'organization_id': str(seed['org_a_id']),
                         'property_id': w['property'], 'settlement_run_id': draft, 'component': 'OPENING',
                         'entry_date': '2025-01-01' if case == 'opening beside statement' else '2026-01-01',
                         'amount': '5000.00', 'created_by': str(seed['user_a_admin_id']), 'reason': 'Opening',
                         'created_at': created.isoformat(), 'unit_id': None, 'payment_id': None,
                         'cost_entry_id': None, 'register_entry_id': None, 'reverses_entry_id': None})
            refused.append(key)
        return rows

    archive = archive_with_entity_rows(files, LEDGER, change)
    return archive, LEDGER, refused


async def forge_cost(api, seed, case):
    w = await cost_world(api, seed)
    run = w['run']
    original = w['cost']
    if case == 'linked payout peak':
        cash = await reserve_payout(api, w, '1000.00')
        await link_funding(api, w, run, cash)
    elif case == 'missing Storno funding':
        cash = await reserve_payout(api, w, '400.00')
        await add_entry(api, w, run, 'ADJUSTMENT', '400.00')
        await add_entry(api, w, run, 'WITHDRAWAL', '400.00')
        reversed_payment = await api.post(f'/api/payments/{cash}/reverse')
        assert reversed_payment.status_code == 201, reversed_payment.text
    elif case == 'payout peak':
        await add_entry(api, w, run, 'WITHDRAWAL', '400.00')
        await reserve_payout(api, w, '600.00')
    elif case in ('lowered gross', 'phantom peak'):
        await add_entry(api, w, run, 'WITHDRAWAL', '100.00' if case == 'lowered gross' else '900.00')
        if case == 'phantom peak':
            await add_entry(api, w, run, 'ADJUSTMENT', '850.00')
        w['cost'] = await correct_cost(api, original, gross_amount='150.00' if case == 'lowered gross' else '100.00')
        await add_entry(api, w, run, 'WITHDRAWAL', '50.00')
    else:
        peak = case == 'adjustment counter peak'
        await add_entry(api, w, run, 'WITHDRAWAL', '900.00' if peak else '600.00')
        await add_entry(api, w, run, 'ADJUSTMENT', '800.00' if peak else '500.00')
        if peak:
            await add_entry(api, w, run, 'WITHDRAWAL', '700.00')

    files = await newest_first(api)
    if case == 'lowered gross':
        def lower(rows):
            next(row for row in rows if row['cost_entry_id'] == w['cost'])['amount'] = '149.00'
            return rows

        archive = archive_with_entity_rows(files, LEDGER, lower)
    else:
        def change(rows):
            if case == 'missing Storno funding':
                return [row for row in rows if row['component'] != 'WITHDRAWAL']
            if case == 'linked payout peak':
                duplicate(rows, rows[0], component='WITHDRAWAL', payment_id=None, amount='100.00')
            elif case == 'payout peak':
                rows[0]['amount'] = '500.00'
            elif case == 'withdrawal counter floor':
                withdrawal = next(row for row in rows if row['component'] == 'WITHDRAWAL')
                counter(rows, withdrawal, '-600.00')
            else:
                adjustment = next(row for row in rows if row['component'] == 'ADJUSTMENT')
                if case == 'phantom peak':
                    next(row for row in rows if row['cost_entry_id'] == w['cost'])['amount'] = '100.00'
                if case == 'excess adjustment counter':
                    adjustment['amount'] = '700.00'
                counter(rows, adjustment, str(-Decimal(adjustment['amount'])))
            return rows

        archive = archive_with_entity_rows(files, LEDGER, change)
    return archive, 'cost_entry', [w['cost']]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', [*PERIOD_FORGERIES, *UNIT_FORGERIES, *COST_FORGERIES])
async def test_forged_reserve_states_leave_an_empty_target(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    if case in UNIT_FORGERIES:
        archive, entity, refused = await forge_unit(api, seed, case)
    elif case in PERIOD_FORGERIES:
        archive, entity, refused = await forge_period(api, seed, case)
    else:
        archive, entity, refused = await forge_cost(api, seed, case)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    assert detail['code'] == 'IMPORT_RESERVE_LEDGER_STATE', detail
    assert (detail['entity'], detail['source_ids'], detail['count']) == (entity, sorted(refused), len(refused))
    await assert_empty_target(rent_db, import_target)


@pytest.mark.asyncio
@pytest.mark.parametrize('proof', ['deleted correction', 'one binding'])
async def test_a_report_can_copy_a_statement_without_its_own_movement(migrator_session, scope_seed, proof):
    session = migrator_session
    ids = await reserve_scopes(session, scope_seed)
    year = ('2025-01-01', '2025-12-31')
    statement = await add_statement(session, ids, 'scope', *year, day=10)
    report = await add_statement(session, ids, 'scope', *year, day=20, kind='VERMOEGENSBERICHT',
                                 state='draft' if proof == 'one binding' else 'finalized')
    entry = uuid.uuid4()
    params = {**ids, 'statement': statement, 'report': report, 'entry': entry}
    # Insert a named row exactly as the importer does, then check the reader independently.
    params['unit'] = uuid.uuid4()
    await session.execute(text("""
        INSERT INTO unit(id,organization_id,property_id,number,usage_type)
        VALUES (:unit,:org,:property,'1','WOHNUNG')
    """), params)
    await session.execute(text("SELECT set_config('app.organization_import_reserve_ledger_entry',:marker,true)"),
                          {'marker': json.dumps({'entry_id': str(entry), 'created_by': str(ids['actor'])})})
    await session.execute(text("""
        INSERT INTO reserve_ledger_entry
            (id,organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by,created_at,unit_id)
        VALUES (:entry,:org,:property,:report,'2025-12-31','CONTRIBUTION',300,'Reserve',:actor,'2026-01-15 12:00+00',:unit)
    """), params)
    repo = ReserveLedgerRepository(session, ids['org'])
    entries, _ = await repo.restored_history()
    assert entries[entry].unlisted
    savepoint = await session.begin_nested()
    try:
        if proof == 'deleted correction':
            await session.execute(text("""
                INSERT INTO audit_event (organization_id,actor_user_id,entity_type,entity_id,action,payload_diff,occurred_at)
                VALUES (:org,:actor,'settlement_run',:statement,'settlement.superseded',
                        jsonb_build_object('superseded_by_id',CAST(:deleted AS text)),'2026-01-12 12:00+00')
            """), {**params, 'deleted': str(uuid.uuid4())})
        else:
            await session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
            await session.execute(text('ALTER TABLE accounting_scope_binding DISABLE TRIGGER USER'))
            await session.execute(text("""
                UPDATE accounting_scope_binding SET created_at='2026-01-01 12:00+00'
                 WHERE settlement_run_id=:statement
            """), params)
            await session.execute(text('ALTER TABLE accounting_scope_binding ENABLE TRIGGER USER'))
        entries, _ = await ReserveLedgerRepository(session, ids['org']).restored_history()
        assert entries[entry].unlisted is False
    finally:
        await savepoint.rollback()


async def restored_limits(session, seed, w, units):
    org = seed['org_a_id']
    await session.execute(text("""
        SELECT set_config('app.current_org_id',:org,true), set_config('app.current_user_id',:actor,true)
    """), {'org': str(org), 'actor': str(seed['user_a_admin_id'])})
    repo = ReserveLedgerRepository(session, org)
    limits, _ = await repo.restored_contribution_limits()
    period = (uuid.UUID(w['property']), date(2025, 1, 1), date(2025, 12, 31))
    for unit in units:
        unit_id = uuid.UUID(unit)
        headroom, net = (await session.execute(text("""
            SELECT reserve_contribution_headroom(:org,:run,:unit),
                   (SELECT COALESCE(sum(amount),0) FROM reserve_ledger_entry WHERE organization_id=:org AND unit_id=:unit)
        """), {'org': org, 'run': uuid.UUID(w['run']), 'unit': unit_id})).one()
        assert limits[(*period, unit_id)] >= headroom + net
        yield headroom, net, limits[(*period, unit_id)]


@pytest.mark.asyncio
@pytest.mark.parametrize('storno', [False, True])
async def test_restored_limits_cover_the_live_headroom_and_net_contribution(
        isolated_reserve_admin, app_rw_session, storno):
    api, seed = isolated_reserve_admin
    w = await unit_history(api, seed, storno=storno)
    values = [value async for value in restored_limits(app_rw_session, seed, w, [w['u1']])]
    headroom, net, limit = values[0]
    assert (headroom, net) == (-20 if storno else 480, 20)
    assert limit >= 500


async def three_unit_history(api, direction, amounts, *, weights=(500, 300, 200), paid='2600.00'):
    prop = await teil_post(api, '/api/properties', {'name': 'WEG', 'management_type': 'WEG', 'mea_denominator': 1000})
    person = await teil_post(api, '/api/persons', {'first_name': 'Anna', 'last_name': 'Albers'})
    owner = await teil_post(api, '/api/owner-profiles', {'person_id': person['id']})
    units = []
    for number, mea in enumerate(weights, 1):
        unit = await teil_post(api, '/api/units', {'property_id': prop['id'], 'number': str(number),
                                                  'usage_type': 'WOHNUNG', 'area': '70', 'mea': str(mea)})
        units.append(unit['id'])
        await teil_post(api, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'],
                                               'valid_from': '2020-01-01'})
    bank = await teil_post(api, '/api/bank-accounts', {'property_id': prop['id'], 'account_type': 'LAUFEND',
                                                      'iban': IBAN, 'label': 'WEG Giro'})
    w = {'property': prop['id'], 'owner_a': owner['id'], 'bank_giro': bank['id']}
    cash = await payment(api, w, paid, kind='HAUSGELD_VORSCHUSS')
    w['run'] = await asset_draft(api, w, 2025)
    assigned = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '100.00',
        'reason': 'Partial cash assignment'})
    assert assigned.status_code == 201, assigned.text
    if direction == 'OUT':
        cash = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
        assigned = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '-1100.00', 'reason': 'Refund'})
        assert assigned.status_code == 201, assigned.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    for unit, amount in zip(units, amounts, strict=True):
        added = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'CONTRIBUTION', 'unit_id': unit, 'amount': amount, 'reason': 'Reconciled'})
        assert added.status_code == 201, added.text
    return w, units, cash


@pytest.mark.asyncio
async def test_import_uses_the_archived_unit_order_for_a_tied_cent(isolated_reserve_admin, app_rw_session):
    api, seed = isolated_reserve_admin
    w, units, _ = await three_unit_history(api, 'IN', ['1.00'] * 3, weights=(400, 400, 200), paid='2600.02')
    first, second = sorted(units[:2])
    # Simulate a collision remapping that reverses the order of the tied units.
    original_ids = {first: second, second: first, units[2]: units[2]}
    session = app_rw_session
    org = seed['org_a_id']
    await session.execute(text("""
        SELECT set_config('app.current_org_id',:org,true), set_config('app.current_user_id',:actor,true)
    """), {'org': str(org), 'actor': str(seed['user_a_admin_id'])})
    payload = await session.scalar(text('SELECT snapshot_payload FROM economic_plan WHERE organization_id=:org AND id=:plan'),
                                   {'org': org, 'plan': uuid.UUID(w['plan'])})
    repo = ReserveLedgerRepository(session, org)
    limits, _ = await repo.restored_contribution_limits(original_ids, {w['plan']: remap(payload, original_ids)})
    period = (uuid.UUID(w['property']), date(2025, 1, 1), date(2025, 12, 31))
    assert limits[(*period, uuid.UUID(first))] == Decimal('440.00')
    assert limits[(*period, uuid.UUID(second))] == Decimal('440.01')


@pytest.mark.asyncio
@pytest.mark.parametrize('direction,storno', [('IN', False), ('OUT', False), ('OUT', True)])
async def test_restored_limits_handle_a_three_unit_payer_and_signed_assignments(
        isolated_reserve_admin, app_rw_session, direction, storno):
    api, seed = isolated_reserve_admin
    w, units, cash = await three_unit_history(api, direction, ['1.00'] * 3)
    if storno:
        answer = await api.post(f'/api/payments/{cash}/reverse')
        assert answer.status_code == 201, answer.text
    values = [value async for value in restored_limits(app_rw_session, seed, w, units)]
    expected = [Decimal(value) for value in (550, 330, 220)]
    if direction == 'OUT':
        expected = [Decimal(value) for value in (800, 480, 320)]
    assert [limit for _, _, limit in values] == expected


def assert_frozen_payment_fields(files):
    """Derive the fields from the actual statement writer, including future additions."""
    from app.repositories.reserve_ledger_repo import matches_frozen_payment

    payment = SimpleNamespace(**json.loads(files['entities/payment.jsonl']))
    payment.amount = Decimal(payment.amount)
    statements = map(json.loads, files['entities/settlement_run.jsonl'].splitlines())
    snapshot, line = next((row['snapshot_payload'], line) for row in statements if row['status'] == 'finalized'
                          for line in row['snapshot_payload']['reserve_ledger']['entries'] if line.get('payment_id') == payment.id)
    record = [row for row in snapshot['inputs'].get('payment_record', []) if row['movement_id'] == payment.id]
    entries = map(json.loads, files[f'entities/{LEDGER}.jsonl'].splitlines())
    entry = next((SimpleNamespace(**row) for row in entries if row['payment_id'] == payment.id), None)
    if entry:
        entry.amount = Decimal(entry.amount)
    assert matches_frozen_payment(line, payment, entry, record)
    for field in line:
        assert not matches_frozen_payment({**line, field: None}, payment, entry, record), field
    assert not matches_frozen_payment(line, SimpleNamespace(**{**vars(payment), 'status': 'draft'}), entry, record)
    if entry and entry.component == 'CONTRIBUTION':
        assert record
        # These fields describe placement and allocation within the statement.
        allocation = {'role', 'cash', 'paid', 'levy', 'out', 'unit_id', 'since', 'reserve',
                      'closed_by', 'credited_by', 'charged_by'}
        for index, part in enumerate(record):
            for field in part.keys() - allocation:
                changed = record.copy()
                changed[index] = {**part, field: None}
                assert not matches_frozen_payment(line, payment, entry, changed), field


@pytest.mark.asyncio
@pytest.mark.parametrize('forgery', ['draft payout', 'inflated Hausgeld'])
async def test_frozen_payment_cannot_be_rewritten(
        forgery, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    if forgery == 'draft payout':
        w = await cost_world(api, seed)
        await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT',
                      evidence={'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register'],
                                'note': 'Dachrinne bezahlt'})
        await finalize_declared(api, w, w['run'])
    else:
        await unit_history(api, seed, finalized=True)

    def change(rows):
        payment, = rows
        assert payment['status'] == 'booked'
        if forgery == 'draft payout':
            assert payment['amount'] == '1000.00'
            payment.update(status='draft', booked_at=None, booked_by=None)
        else:
            assert payment['amount'] == '1300.00'
            payment['amount'] = '13000.00'
        return rows

    files = await newest_first(api)
    archive = archive_with_entity_rows(files, 'payment', change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail']['code'] == 'IMPORT_RESERVE_LEDGER_STATE', answer.text
        await assert_empty_target(rent_db, import_target)
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', repack(files))})
        assert restored.status_code == 200, restored.text
        if forgery == 'draft payout':
            await check_remaining_payout(target, w, restored.json()['id_map'], [('1000.00', 422)])
    assert_frozen_payment_fields(files)


@pytest.mark.asyncio
@pytest.mark.parametrize('finalized', [False, True])
async def test_funding_link_added_in_correction_preserves_the_original_payment_note(
        finalized, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    w = await cost_world(api, seed)
    cash = await payment(api, w, '1000.00', kind='RUECKLAGENENTNAHME', direction='OUT',
                         evidence={'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register'],
                                   'note': 'Dachrinne bezahlt'})
    await finalize_declared(api, w, w['run'])
    draft = await correction(api, w['run'])
    await link_funding(api, w, draft, cash, 'Beleg nachgetragen')
    if finalized:
        await finalize_declared(api, w, draft)
    files = await newest_first(api)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', repack(files))})
        assert restored.status_code == 200, restored.text
        runs = restored.json()['id_map']['settlement_run']
        for run, reason in [(w['run'], 'Dachrinne bezahlt'), (draft, 'Beleg nachgetragen')]:
            ledger = await ledger_of(target, runs[run])
            assert ledger['frozen'] == (run == w['run'] or finalized)
            assert [row['reason'] for row in ledger['entries'] if row.get('payment_id')] == [reason]


@pytest.mark.asyncio
@pytest.mark.parametrize('forgery', ['receipt', 'replaced receipt', 'next year', 'register', 'payout receipt',
                                     'payout amount', 'missing funding', 'matching note', 'assignment', 'unit', 'counter', 'sign'])
async def test_frozen_reserve_evidence_survives_correction(
        forgery, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    entity = LEDGER
    if forgery in ('assignment', 'unit'):
        w, units, _ = await three_unit_history(api, 'IN', ['1.00'] * 3)
        run = w['run']
        values = {'bank_balances': [{'bank_account_id': w['bank_giro'], 'label': 'Girokonto',
                                     'account_type': 'LAUFEND', 'balance': '2600.00'}], 'receivables': [], 'payables': []}
        await attest_fixture(api, 'settlement', run, values)
        answer = await api.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
        assert answer.status_code == 200, answer.text
        if forgery == 'assignment':
            draft = await correction(api, run)
    else:
        w = await cost_world(api, seed)
        run = w['run']
        if forgery.startswith('payout') or forgery in ('missing funding', 'matching note'):
            cash = await reserve_payout(api, w, '1000.00')
            if forgery in ('missing funding', 'matching note'):
                await link_funding(api, w, run, cash)
            else:
                entity = 'payment'
        elif forgery == 'counter':
            for _ in range(2):
                await cancel_entry(api, w, 'WITHDRAWAL', '1000.00')
        elif forgery == 'sign':
            await add_entry(api, w, run, 'ADJUSTMENT', '-1000.00')
            await add_entry(api, w, run, 'ADJUSTMENT', '1000.00')
        else:
            await add_entry(api, w, run, 'WITHDRAWAL', '1000.00')
        if forgery == 'register':
            other = (await reserve_evidence(api, w))['reserve_register_entry_id']
        await finalize_declared(api, w, run)
        if forgery in ('receipt', 'replaced receipt', 'payout receipt'):
            other = await make_cost(api, w, number='Dachziegel')
        if forgery in ('replaced receipt', 'sign'):
            await correction(api, run)
        if forgery == 'next year':
            draft = await asset_draft(api, w, 2026)

    def change(rows):
        if forgery in ('missing funding', 'matching note'):
            return []
        if forgery == 'assignment':
            assigned = next(row for row in rows if row['payment_id'])
            assigned.update(settlement_run_id=draft, amount='0.00')
        elif forgery == 'unit':
            for row in rows:
                if row['unit_id'] in units[:2]:
                    row['unit_id'] = units[1 - units.index(row['unit_id'])]
        elif forgery == 'counter':
            first, second = [row for row in rows if row['reverses_entry_id']]
            first['reverses_entry_id'], second['reverses_entry_id'] = second['reverses_entry_id'], first['reverses_entry_id']
        elif forgery.startswith('payout'):
            payout = next(row for row in rows if row['id'] == cash)
            if forgery == 'payout receipt':
                payout['reserve_cost_entry_id'] = other
            else:
                payout['amount'] = '1.00'
        elif forgery == 'register':
            rows[0]['register_entry_id'] = other
        elif forgery == 'next year':
            rows[0].update(settlement_run_id=draft, entry_date='2026-12-31')
        elif forgery == 'sign':
            for row in rows:
                row['amount'] = str(-Decimal(row['amount']))
        else:
            rows[0]['cost_entry_id'] = other
        return rows

    files = await newest_first(api)
    if forgery == 'matching note':
        reason = json.loads(files[f'entities/{LEDGER}.jsonl'])['reason']

        def copy_reason(rows):
            next(row for row in rows if row['id'] == cash)['note'] = reason
            return rows

        files = unpack(archive_with_entity_rows(files, 'payment', copy_reason))
    archive = archive_with_entity_rows(files, entity, change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    assert answer.json()['detail']['code'] == 'IMPORT_RESERVE_LEDGER_STATE', answer.text
    await assert_empty_target(rent_db, import_target)


@pytest.mark.asyncio
@pytest.mark.parametrize('forgery', [None, 'all', 0, 1, 2])
async def test_three_units_share_the_payers_remaining_hausgeld(
        forgery, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    amounts = ['550.00', '330.00', '220.00']
    _, units, _ = await three_unit_history(api, 'IN', amounts)

    def change(rows):
        for row in rows:
            if row['unit_id'] in units:
                index = units.index(row['unit_id'])
                if forgery == 'all':
                    row['amount'] = '1100.00'
                elif forgery == index:
                    row['amount'] = str(Decimal(amounts[index]) + Decimal('0.01'))
        return rows

    archive = archive_with_entity_rows(await newest_first(api), LEDGER, change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    if forgery is None:
        assert answer.status_code == 200, answer.text
        assert answer.json()['row_counts'][LEDGER] == 4
    else:
        assert answer.status_code == 422, answer.text
        assert answer.json()['detail']['code'] == 'IMPORT_RESERVE_LEDGER_STATE'
        await assert_empty_target(rent_db, import_target)


# Each archive exception has a failing archive or a positive proof. The two
# ordering constraints are covered by the same histories without a marker.
WAIVED = {
    'own_statement': ('finalized copy', 'finalized assignment', 'late on finalized', 'changed opening'),
    'actor': 'The marker requires the importer or an inactive organization placeholder with password !.',
    'opening_finalized': ('opening beside statement',),
    'period_finalized': ('period finalized',),
    'opening_first_year': ('later opening',),
    'inherited': ('inherited withdrawal', 'finalized unit counter'),
    'take_back_floor': ('withdrawal counter floor',),
    'take_back_ceiling': ('adjustment counter peak', 'phantom peak'),
    'contribution_remaining': ('negative unit', 'unit restored above original'),
    'contribution_restored': ('unit reduced below peak',),
    'contribution_headroom': ('unit original', 'unit cent', 'unit total'),
    'cost_superseded': 'A movement can precede correction. Its own cost still bounds it.',
    'adjustment_funding': ('excess adjustment', 'excess adjustment counter'),
    'withdrawal_gross': ('overfunded', 'lowered gross'),
    'funding_gross': ('linked payout peak',),
    'payout_gross': ('payout peak',),
    'late_cash': ('late correction',),
    'order:opening_period': ('opening after draft',),
    'order:storno_link': ('missing Storno funding',),
}


async def assert_waivers(session):
    guards = (await session.execute(text("""
        SELECT p.proname, pg_get_functiondef(p.oid)
          FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
         WHERE n.nspname='public' AND p.prosrc LIKE '%import_restores_reserve_row%'
    """))).all()
    assert sorted(name for name, _ in guards) == ['guard_reserve_ledger', 'guard_reserve_payment_evidence']
    keys = set()
    for name, body in guards:
        for occurrence in re.finditer(r'\barchived\b', body):
            tail = body[occurrence.end():]
            if re.match(r'\s*(?:boolean\b|:=)', tail):
                continue
            label = re.match(r'\s*/\*restored:([a-z_]+)\*/', tail)
            assert label, f"{name}: {tail[:80]}"
            keys.add(label[1])
    assert keys == {key for key in WAIVED if not key.startswith('order:')}
    assert {key for key in WAIVED if key.startswith('order:')} == {'order:opening_period', 'order:storno_link'}
    assert {key for key, proof in WAIVED.items() if isinstance(proof, str)} == {'actor', 'cost_superseded'}
    cases = {*PERIOD_FORGERIES, *UNIT_FORGERIES, *COST_FORGERIES, *ORIGINAL_FORGERIES}
    assert {case for proof in WAIVED.values() if isinstance(proof, tuple) for case in proof} == cases - {
        'single', 'missing withdrawal'}  # Live gross check and snapshot completeness have no waiver.
    return dict(guards)


@pytest.mark.asyncio
async def test_every_waived_check_has_an_invariant(migrator_session):
    session = migrator_session
    guards = await assert_waivers(session)
    body = guards['guard_reserve_ledger']
    for label in ('', '/*restored:unknown*/'):
        savepoint = await session.begin_nested()
        try:
            altered = body.replace("IF TG_OP<>'INSERT' THEN", f"IF TG_OP<>'INSERT' AND NOT archived{label} THEN")
            assert altered != body
            await session.execute(text(altered))
            with pytest.raises(AssertionError):
                await assert_waivers(session)
        finally:
            await savepoint.rollback()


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
