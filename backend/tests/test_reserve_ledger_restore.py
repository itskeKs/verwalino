"""Portable reserve histories, including corrections that only make sense as a whole."""
import contextlib
import json
import random
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import count
from types import SimpleNamespace

import psycopg2
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.canonical import canonical_sha256
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.services import organization_import_service
from app.services.organization_export_service import inventory
from app.services.organization_import_service import remap
from tests.conftest import MIGRATOR_SYNC_URL, clear_disposable_source_context
from tests.financial_coverage_helpers import attest_fixture, reserve_evidence
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m4_weg import _create_and_finalize_plan, _seed_weg
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import (
    archive_with_entity_rows, import_target as import_target, repack, source_organization_deleted,
)
from tests.test_ownership_change import correct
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


async def teil_assignment(api, seed):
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
    return w, cash, assigned.json()['id']


async def unit_history(api, seed, *, storno=False, amount='100.00', finalized=False):
    w, cash, assigned = await teil_assignment(api, seed)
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
    return {**w, 'run': draft, 'original': original, 'last': reduced.json()['id'], 'assigned': assigned}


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


async def payout_before_storno(api, seed, case):
    w = await cost_world(api, seed)
    run = w['run']
    if case in ('correction', 'late'):
        await finalize_declared(api, w, run)
    cash = await reserve_payout(api, w, '1000.00')
    if case == 'correction':
        run = await correction(api, run)
    elif case == 'late':
        run = await asset_draft(api, w, 2026)
    await link_funding(api, w, run, cash)
    if case == 'late':
        await finalize_report(api, w, run)
    else:
        await finalize_declared(api, w, run)
    return w, cash, run


async def assignment_before_storno(api, seed):
    w = _seed_weg(seed, iban=IBAN)
    cash = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    run = await asset_draft(api, w, 2025)
    await teil_post(api, f'/api/weg-settlements/{run}/reserve-ledger/overrides', {
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '100.00', 'reason': 'Partial cash assignment'})
    await finalize_report(api, w, run)
    return w, cash, run


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['report', 'annual', 'correction', 'late', 'assignment', 'correct 2025', 'correct 2026'])
async def test_storno_across_finalized_periods_round_trips(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    if case in ('assignment', 'correct 2025', 'correct 2026'):
        w, cash, first = await assignment_before_storno(api, seed)
    else:
        w, cash, first = await payout_before_storno(api, seed, case)
    reversed_payment = await api.post(f'/api/payments/{cash}/reverse')
    assert reversed_payment.status_code == 201, reversed_payment.text
    if case == 'annual':
        second = await next_year(api, w)
        await finalize_declared(api, w, second)
    else:
        second = await asset_draft(api, w, 2027 if case == 'late' else 2026)
        await finalize_report(api, w, second)
    later = await ledger_of(api, second)
    assert any(row['kind'] == 'LATE_CASH' and row.get('payment_id') == reversed_payment.json()['id']
               for row in later['entries'])
    runs = [first, second]
    if case in ('correct 2025', 'correct 2026'):
        draft = await correction(api, first if case == 'correct 2025' else second)
        await finalize_report(api, w, draft)
        runs.append(draft)
    await assert_unchanged_round_trip(api, runs, rent_world, rent_db, import_target)


@pytest.mark.asyncio
async def test_teil_assignment_in_finalized_annual_round_trips(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    w, _, assigned = await teil_assignment(api, seed)
    ledger = await ledger_of(api, w['run'])
    assert any(row.get('id') == assigned for row in ledger['entries'])
    await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target)


async def assert_unchanged_round_trip(api, runs, rent_world, rent_db, import_target, *, draft=None):
    before = {run: await ledger_of(api, run) for run in runs}
    assert all(ledger['frozen'] == (run != draft) for run, ledger in before.items())
    archive = await api.post('/api/organizations/export')
    assert archive.status_code == 200, archive.text
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()['id_map']
        identities = {old: new for mapping in ids.values() for old, new in mapping.items()}
        for run, ledger in before.items():
            actual = await ledger_of(target, ids['settlement_run'][run])
            expected = remap(ledger, identities)
            if run == draft:
                # Drafts are recomputed with the restored plan and new IDs break ties in the display order.
                plan = await target.get(f"/api/economic-plans/{expected['economic_plan_id']}")
                assert plan.status_code == 200, plan.text
                expected['economic_plan_sha256'] = plan.json()['snapshot_sha256']
                for rows in (actual['entries'], expected['entries']):
                    rows.sort(key=lambda row: json.dumps(row, sort_keys=True))
            assert actual == expected
        return ids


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


# Each step passed the live rules at its time. Later take-backs leave more funding than the current item allows,
# and nothing that still stands shows why. Amounts in whole euros; `back` names the draw or adjustment by position.
ENDS_ABOVE_GROSS = {
    'lowered cost': (1000, 600, [('payout', 600), ('WITHDRAWAL', 400), ('gross', 200), ('ADJUSTMENT', 1000), ('ADJUSTMENT', -200),
                                 ('ADJUSTMENT', 200), ('back', 2), ('back', 0), ('back', 4)]),
    'full gross': (1000, 1000, [('payout', 500), ('WITHDRAWAL', 500), ('gross', 500), ('ADJUSTMENT', 1000), ('WITHDRAWAL', 100),
                                ('ADJUSTMENT', -400), ('ADJUSTMENT', 500), ('back', 2), ('back', 0), ('back', 5)]),
    'three payouts': (1300, 1300, [('payout', 100), ('payout', 200), ('payout', 1000), ('gross', 1000), ('ADJUSTMENT', 1300),
                                   ('WITHDRAWAL', 1000), ('ADJUSTMENT', 1000), ('back', 3), ('back', 2), ('back', 5)]),
    'adjustments only': (2000, 2000, [('ADJUSTMENT', -600), ('ADJUSTMENT', -1400), ('ADJUSTMENT', 1400), ('ADJUSTMENT', 100),
                                      ('gross', 1900), ('ADJUSTMENT', -1400), ('back', 3), ('back', 1), ('back', 2)]),
}


async def play_cost_history(api, w, steps):
    rows = []
    for step, value in steps:
        if step == 'gross':
            w['cost'] = await correct_cost(api, w['cost'], gross_amount=f'{value}.00')
        elif step == 'payout':
            rows.append((step, await reserve_payout(api, w, f'{value}.00')))
        elif step == 'back':
            kind, key = rows[value]
            answer = (await api.post(f'/api/payments/{key}/reverse', json={'note': 'Payout cancelled'}) if kind == 'payout'
                      else await take_back(api, w['run'], key))
            assert answer.status_code == 201, answer.text
        else:
            rows.append((step, await add_entry(api, w, w['run'], step, f'{value}.00')))


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ENDS_ABOVE_GROSS)
async def test_funding_the_live_rules_reached_round_trips(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    gross, funding, steps = ENDS_ABOVE_GROSS[case]
    w = await reserve_world(api, seed, iban=IBAN)
    w['cost'] = await make_cost(api, w, f'{gross}.00')
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    await play_cost_history(api, w, steps)
    assert (await history(rent_db, rent_world['org'], w['cost']))[2] == funding
    ids = await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target, draft=w['run'])
    assert (await history(rent_db, import_target['org'], ids['cost_entry'][w['cost']]))[2] == funding


@pytest.mark.asyncio
async def test_the_whole_cost_chain_is_restored_before_its_movements(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    w = await cost_world(api, seed)
    await add_entry(api, w, w['run'], 'WITHDRAWAL', '1000.00')
    chain = [w['cost']]
    for number in range(8):
        chain.append(await correct_cost(api, chain[-1], document_number=f'K-{number}'))
    w['cost'] = chain[-1]
    await add_entry(api, w, w['run'], 'ADJUSTMENT', '600.00')
    archive = await api.post('/api/organizations/export')
    assert archive.status_code == 200, archive.text
    # Oldest first, every item waits one pass longer than the item it was corrected into. The adjustment alone would
    # leave the newest item with negative funding, and no older one could join it.
    archive = archive_with_entity_rows(unpack(archive.content), 'cost_entry',
                                       lambda rows: sorted(rows, key=lambda row: [*chain, row['id']].index(row['id'])))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        restored = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert restored.status_code == 200, restored.text
    ids = restored.json()['id_map']['cost_entry']
    assert {(await history(rent_db, import_target['org'], ids[cost]))[2] for cost in chain} == {400}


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
            refused[:] = [duplicate(rows, original, amount=amount)]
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
                if case == 'adjustment counter peak':
                    next(row for row in rows if row['component'] == 'WITHDRAWAL' and row['amount'] == '700.00')['amount'] = '950.00'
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
    limits = await repo.restored_contribution_limits()
    period = (uuid.UUID(w['property']), date(2025, 1, 1), date(2025, 12, 31))
    headroom, net = (await session.execute(text("""
        SELECT sum(reserve_contribution_headroom(:org,:run,unit_id)),
               (SELECT COALESCE(sum(amount),0) FROM reserve_ledger_entry WHERE organization_id=:org AND unit_id IS NOT NULL)
        FROM unnest(CAST(:units AS uuid[])) AS unit_id
    """), {'org': org, 'run': uuid.UUID(w['run']), 'units': units})).one()
    assert limits[period] >= headroom + net
    return headroom, net, limits[period]


@pytest.mark.asyncio
@pytest.mark.parametrize('storno', [False, True])
async def test_restored_limits_cover_the_live_headroom_and_net_contribution(
        isolated_reserve_admin, app_rw_session, storno):
    api, seed = isolated_reserve_admin
    w = await unit_history(api, seed, storno=storno)
    headroom, net, limit = await restored_limits(app_rw_session, seed, w, [w['u1']])
    assert (headroom, net) == (-20 if storno else 480, 20)
    assert limit >= 500


async def fill_headroom(api, w):
    ledger = await ledger_of(api, w['run'])
    remaining = {row['unit_id']: Decimal(row['remaining']) for row in ledger['contribution_headroom']
                 if Decimal(row['remaining']) > 0}
    await contribute(api, w['run'], remaining, map(str, remaining.values()))
    return remaining


async def assign_contribution(api, w, cash, amount):
    return await teil_post(api, f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", {
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': str(amount), 'reason': 'Partial cash assignment'})


async def randomized_contributions(api, seed, weights=None, *, shared=False, storno=False, refund=False):
    rng = random.Random(seed)
    if weights is None:
        # Partition 10,000 MEA into multiples of five, reserving a tiny first unit.
        unit_count = rng.randint(2, 7)
        tiny = rng.randint(1, 4)
        cuts = sorted(rng.sample(range(5, 2000 - tiny), unit_count - 2))
        bounds = [0, *cuts, 2000 - tiny]
        weights = [5 * tiny, *(5 * (end - start) for start, end in zip(bounds, bounds[1:]))]
        owners = None
        payments = 12
    else:
        rng.shuffle(weights)
        owners = [0, 1, *rng.choices([0, 1], k=len(weights) - 2)]
        rng.shuffle(owners)
        payments = rng.randint(1, 12)
    w, _, _ = await three_unit_world(api, weights, owners=owners, shared=rng.randrange(len(weights)) if shared else None)
    w['run'] = await asset_draft(api, w, 2025)
    amounts = [Decimal(rng.randint(10000, 40000)) / 100 for _ in range(payments)]
    for index, amount in enumerate(amounts):
        outgoing = refund and index == payments - 1
        payer = w['owner_a'] if owners is None else rng.choice([w['owner_a'], w['owner_b']])
        cash = await payment(api, {**w, 'owner_a': payer}, str(amount), kind='HAUSGELD_VORSCHUSS',
                             direction='OUT' if outgoing else 'IN', when=f'2025-{index + 1:02d}-01')
        share = (amount * 6 / 13).quantize(Decimal('0.01'))
        delta = rng.randint(20, 60) if owners is None else rng.randint(-5, 60)
        assigned = share - Decimal(delta) / 100
        await assign_contribution(api, w, cash, -assigned if outgoing else assigned)
        if storno and index == 0:
            response = await api.post(f'/api/payments/{cash}/reverse')
            assert response.status_code == 201, response.text
    await rounding_plan(api, w)
    entered = await fill_headroom(api, w)
    assert entered, seed
    await finalize_report(api, w, w['run'])
    ledger = await ledger_of(api, w['run'])
    frozen = sum(Decimal(row['amount']) for row in ledger['entries'] if row['kind'] == 'OVERRIDE' and row.get('unit_id'))
    assert frozen == sum(entered.values()), seed
    return w, frozen


@pytest.mark.asyncio
async def test_restored_limits_cover_randomized_frozen_contributions_in_one_organization(
        isolated_reserve_admin, app_rw_session, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    # Seed 1512 leaves -0.01 on the tiny unit and 5.32 on the others, against 5.31 in total.
    cases = {
        1506: {}, 1512: {}, 1513: {}, 1515: {},
        1520: {'weights': [2000] * 5, 'storno': True},
        1525: {'weights': [5000] * 2},
        1522: {'weights': [500, 1000, 1500, 2000, 2500, 2500], 'shared': True},
        1526: {'weights': [1000, 2000, 3000, 4000], 'refund': True},
    }
    reports = {key: await randomized_contributions(api, key, **case) for key, case in cases.items()}
    org = seed['org_a_id']
    await app_rw_session.execute(text("""
        SELECT set_config('app.current_org_id',:org,true), set_config('app.current_user_id',:actor,true)
    """), {'org': str(org), 'actor': str(seed['user_a_admin_id'])})
    limits = await ReserveLedgerRepository(app_rw_session, org).restored_contribution_limits()
    # Release the read transaction before the restore fixture rewrites the source user.
    await app_rw_session.rollback()
    for key, (w, frozen) in reports.items():
        period = (uuid.UUID(w['property']), date(2025, 1, 1), date(2025, 12, 31))
        assert limits[period] >= frozen, (key, limits[period], frozen)
    await assert_unchanged_round_trip(api, [w['run'] for w, _ in reports.values()], rent_world, rent_db, import_target)


async def three_unit_world(api, weights=(500, 300, 200), *, owners=None, shared=None):
    prop = await teil_post(api, '/api/properties', {
        'name': 'WEG', 'management_type': 'WEG', 'mea_denominator': sum(weights)})
    person = await teil_post(api, '/api/persons', {'first_name': 'Anna', 'last_name': 'Albers'})
    owner = await teil_post(api, '/api/owner-profiles', {'person_id': person['id']})
    profiles = [owner['id']]
    if owners is not None:
        person = await teil_post(api, '/api/persons', {'first_name': 'Berta', 'last_name': 'Berger'})
        profiles.append((await teil_post(api, '/api/owner-profiles', {'person_id': person['id']}))['id'])
    else:
        owners = [0] * len(weights)
    units = []
    for number, (mea, index) in enumerate(zip(weights, owners, strict=True), 1):
        unit = await teil_post(api, '/api/units', {'property_id': prop['id'], 'number': str(number),
                                                  'usage_type': 'WOHNUNG', 'area': '70', 'mea': str(mea)})
        units.append(unit['id'])
        if number - 1 == shared:
            for profile in profiles:
                holding = await teil_post(api, '/api/ownership', {
                    'unit_id': unit['id'], 'owner_profile_id': profile, 'valid_from': '2020-01-01', 'mea_share': '0.5'})
        else:
            holding = await teil_post(api, '/api/ownership', {
                'unit_id': unit['id'], 'owner_profile_id': profiles[index], 'valid_from': '2020-01-01'})
    bank = await teil_post(api, '/api/bank-accounts', {'property_id': prop['id'], 'account_type': 'LAUFEND',
                                                      'iban': IBAN, 'label': 'WEG Giro'})
    reserve = await teil_post(api, '/api/bank-accounts', {'property_id': prop['id'], 'account_type': 'RUECKLAGE',
                                                         'label': 'Reserve'})
    w = {'property': prop['id'], 'owner_a': owner['id'], 'bank_giro': bank['id'], 'bank_ruecklage': reserve['id']}
    if len(profiles) == 2:
        w['owner_b'] = profiles[1]
    return w, units, holding


async def assign_hausgeld(api, w, paid):
    cash = await payment(api, w, paid, kind='HAUSGELD_VORSCHUSS')
    w['run'] = await asset_draft(api, w, 2025)
    assigned = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '100.00',
        'reason': 'Partial cash assignment'})
    assert assigned.status_code == 201, assigned.text
    return cash


async def three_unit_history(api, direction, amounts, *, weights=(500, 300, 200), paid='2600.00', starts=()):
    w, units, holding = await three_unit_world(api, weights)
    cash = await assign_hausgeld(api, w, paid)
    if direction == 'OUT':
        cash = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS', direction='OUT')
        assigned = await api.post(f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", json={
            'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': '-1100.00', 'reason': 'Refund'})
        assert assigned.status_code == 201, assigned.text
    w['plan'] = await _create_and_finalize_plan(api, w)
    for start in starts:
        corrected = await correct(api, holding, valid_from=start)
        assert corrected.status_code == 201, corrected.text
        holding = corrected.json()
    if starts:
        await add_berta(api, units[2], '2020-01-01', valid_to='2025-05-31')
    await contribute(api, w['run'], units[:2] if starts else units, amounts)
    return w, units, cash


async def contribute(api, run, units, amounts):
    for unit, amount in zip(units, amounts, strict=True):
        added = await api.post(f"/api/weg-settlements/{run}/reserve-ledger/overrides", json={
            'component': 'CONTRIBUTION', 'unit_id': unit, 'amount': amount, 'reason': 'Reconciled'})
        assert added.status_code == 201, added.text


async def add_berta(api, unit, start, **dates):
    person = await teil_post(api, '/api/persons', {'first_name': 'Berta', 'last_name': 'Berger'})
    owner = await teil_post(api, '/api/owner-profiles', {'person_id': person['id']})
    await teil_post(api, '/api/ownership', {'unit_id': unit, 'owner_profile_id': owner['id'],
                                           'valid_from': start, **dates})


async def sell_to_berta(api, unit):
    holding = (await api.get('/api/ownership', params={'unit_id': unit})).json()[0]
    ended = await api.patch(f"/api/ownership/{holding['id']}", json={'valid_to': '2024-12-31'})
    assert ended.status_code == 200, ended.text
    await add_berta(api, unit, '2025-01-01')


@pytest.mark.asyncio
async def test_different_unit_ratios_preserve_the_live_rounded_share(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    w, units, _ = await three_unit_world(api)
    await sell_to_berta(api, units[0])
    await sell_to_berta(api, units[1])
    await assign_hausgeld(api, w, '2600.00')
    await _create_and_finalize_plan(api, w, administration='3000.06')
    # The 20% unit's €1,200 / €2,600.01 rounds to €1,200 on €2,600 of cash.
    # The whole plan's €6,000 / €13,000.06 gives only €1,199.99.
    await teil_post(api, f"/api/weg-settlements/{w['run']}/reserve-ledger/overrides", {
        'component': 'CONTRIBUTION', 'unit_id': units[2], 'amount': '1100.00', 'reason': 'Reconciled'})
    await finalize_report(api, w, w['run'])
    await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target)


@pytest.mark.asyncio
@pytest.mark.parametrize('finalized', [False, True])
@pytest.mark.parametrize('third', ['220.00', '10.00'])
async def test_sale_after_contributions_round_trips(
        finalized, third, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    w, units, _ = await three_unit_history(api, 'IN', ['550.00', '330.00', third])
    run = w['run']
    if finalized:
        await finalize_report(api, w, run)
    await sell_to_berta(api, units[2])
    await assert_unchanged_round_trip(api, [run], rent_world, rent_db, import_target, draft=None if finalized else run)


@pytest.mark.asyncio
@pytest.mark.parametrize('starts', [('2025-06-01',), ('2025-04-01', '2025-06-01')])
async def test_corrected_start_before_contributions_round_trips(
        starts, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    w, _, _ = await three_unit_history(api, 'IN', ['687.50', '412.50'], starts=starts)
    await finalize_report(api, w, w['run'])
    await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target)


@pytest.mark.asyncio
async def test_missing_teil_assignment_is_refused(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    w, _, assigned = await teil_assignment(api, seed)
    ledger = await ledger_of(api, w['run'])
    assert any(row.get('id') == assigned for row in ledger['entries'])
    archive = archive_with_entity_rows(await newest_first(api), LEDGER, lambda rows: [])
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    assert detail['code'] == 'IMPORT_RESERVE_LEDGER_STATE'
    assert detail['entity'] == 'settlement_run' and detail['source_ids'] == [w['run']]
    await assert_empty_target(rent_db, import_target)


async def assign_cash(api, run, cash, amount):
    return (await teil_post(api, f'/api/weg-settlements/{run}/reserve-ledger/overrides', {
        'component': 'CONTRIBUTION', 'payment_id': cash, 'amount': str(amount), 'reason': 'Partial cash assignment'}))['id']


async def reverse_cash(api, cash):
    return (await teil_post(api, f'/api/payments/{cash}/reverse', {}))['id']


async def assigned_storno(api, seed, storno_amount, amount):
    """The Storno may be assigned by hand while its payment is still unassigned."""
    w = _seed_weg(seed, iban=IBAN)
    cash = await payment(api, w, '1300.00', kind='HAUSGELD_VORSCHUSS')
    storno = await reverse_cash(api, cash)
    run = await asset_draft(api, w, 2025)
    entries = {}
    for target, value in ((storno, storno_amount), (cash, amount)):
        if value is not None:
            entries[target] = await assign_cash(api, run, target, value)
    await finalize_report(api, w, run)
    listed = {row['payment_id']: Decimal(row['amount']) for row in (await ledger_of(api, run))['entries']}
    # The ledger derives the Storno from its payment, whatever was assigned to the Storno.
    assert listed == {cash: Decimal(amount), storno: -Decimal(amount)}
    return w, cash, storno, run, entries


@pytest.mark.asyncio
@pytest.mark.parametrize('storno_amount,amount', [
    ('-1300.00', '100.00'), ('-1300.00', '0.00'), ('-50.00', '100.00'), ('0.00', '1300.00'), ('-100.00', '100.00'), (None, '0.00')])
async def test_storno_assigned_before_its_payment_round_trips(
        storno_amount, amount, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    w, _, _, run, _ = await assigned_storno(api, seed, storno_amount, amount)
    corrected = await correction(api, run)
    await finalize_report(api, w, corrected)
    await assert_unchanged_round_trip(api, [run, corrected], rent_world, rent_db, import_target)


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['payment amount', 'swapped payments', 'unlisted Storno assignment', 'missing Storno assignment'])
async def test_forged_storno_assignments_are_refused(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    unlisted = case == 'unlisted Storno assignment'
    w, cash, storno, run, entries = await assigned_storno(api, seed, None if unlisted else '-50.00', '100.00')
    entity, refused = LEDGER, [entries[cash]]

    def change(rows):
        by_cash = {row['payment_id']: row for row in rows}
        if case == 'payment amount':
            by_cash[cash]['amount'] = '90.00'
        elif case == 'swapped payments':
            by_cash[cash].update(payment_id=storno, amount='-100.00')
            by_cash[storno].update(payment_id=cash, amount='50.00')
            refused.append(entries[storno])
        elif unlisted:
            refused[:] = [duplicate(rows, by_cash[cash], payment_id=storno, amount='-100.00')]
        else:
            rows.remove(by_cash[storno])
        return rows

    if case == 'missing Storno assignment':
        entity, refused = 'settlement_run', [run]
    archive = archive_with_entity_rows(await newest_first(api), LEDGER, change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    assert (detail['code'], detail['entity'], detail['source_ids']) == ('IMPORT_RESERVE_LEDGER_STATE', entity, sorted(refused))
    await assert_empty_target(rent_db, import_target)


async def random_assignments(api, seed, key):
    """Payments, Stornos and their assignments in a random order, then every report that lists them."""
    rng = random.Random(key)
    w = _seed_weg(seed, iban=IBAN)
    runs = [await asset_draft(api, w, 2025)]
    stornos, queues, later, own = {}, [], [], 0

    def part(signed):
        return (signed * rng.choice([0, 0, 25, 50, 77, 100]) / 100).quantize(Decimal('0.01'))

    async def reverse(cash):
        stornos[cash] = await reverse_cash(api, cash)

    for month in range(1, rng.randint(3, 5)):
        signed = Decimal(rng.choice(['1300.00', '541.67', '0.03'])) * rng.choice([1, 1, 1, -1])
        cash = await payment(api, w, str(abs(signed)), kind='HAUSGELD_VORSCHUSS', direction='IN' if signed > 0 else 'OUT',
                             when=f'2025-{month:02d}-01')
        assign = ('assign', cash, part(signed))
        order = rng.choice(['alone', 'storno assigned', 'storno assigned', 'storno derived', 'storno last', 'storno after report'])
        if order == 'storno assigned':
            own += 1
        queues.append({'alone': [assign], 'storno derived': [('reverse', cash), assign], 'storno last': [assign, ('reverse', cash)],
                       'storno assigned': [('reverse', cash), ('assign storno', cash, part(-signed)), assign],
                       'storno after report': [assign]}[order])
        if order == 'storno after report':
            later.append(cash)
    while queues:
        queue = rng.choice(queues)
        step, cash, *amount = queue.pop(0)
        if step == 'reverse':
            await reverse(cash)
        else:
            await assign_cash(api, runs[0], cash if step == 'assign' else stornos[cash], *amount)
        queues = [queue for queue in queues if queue]
    await finalize_report(api, w, runs[0])
    for cash in later:
        await reverse(cash)
    runs.append(await asset_draft(api, w, 2026))
    await finalize_report(api, w, runs[-1])
    if rng.random() < .5:
        runs.append(await correction(api, rng.choice(runs)))
        await finalize_report(api, w, runs[-1])
    return runs, own


@pytest.mark.asyncio
async def test_random_assignment_orders_round_trip_in_one_organization(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, seed = isolated_reserve_admin
    histories = [await random_assignments(api, seed, f'1506-{number}') for number in range(24)]
    assert sum(bool(own) for _, own in histories) >= 8
    await assert_unchanged_round_trip(api, [run for runs, _ in histories for run in runs], rent_world, rent_db, import_target)


@pytest.mark.asyncio
async def test_restored_limits_count_a_tied_cent_once(isolated_reserve_admin, app_rw_session):
    api, seed = isolated_reserve_admin
    w, units, _ = await three_unit_history(api, 'IN', ['1.00'] * 3, weights=(400, 400, 200), paid='2600.02')
    headroom, net, limit = await restored_limits(app_rw_session, seed, w, units)
    assert headroom + net == Decimal('1100.01')
    assert limit == Decimal('1100.02')


@pytest.mark.asyncio
@pytest.mark.parametrize('direction,storno', [('IN', False), ('OUT', False), ('OUT', True)])
async def test_restored_limits_handle_a_three_unit_payer_and_signed_assignments(
        isolated_reserve_admin, app_rw_session, direction, storno):
    api, seed = isolated_reserve_admin
    w, units, cash = await three_unit_history(api, direction, ['1.00'] * 3)
    if storno:
        answer = await api.post(f'/api/payments/{cash}/reverse')
        assert answer.status_code == 201, answer.text
    _, _, limit = await restored_limits(app_rw_session, seed, w, units)
    assert limit == Decimal('1600.03' if storno else '1600.02' if direction == 'OUT' else '1100.01')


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


async def correct_start(api, owner, unit, start, **changes):
    rows = (await api.get('/api/ownership', params={'unit_id': unit})).json()
    current = next(row for row in rows if row['owner_profile_id'] == owner and not row['corrected_at'])
    corrected = await correct(api, current, valid_from=start, **changes)
    assert corrected.status_code == 201, corrected.text


async def correct_three_unit_plan(api, original):
    plan = (await teil_post(api, f"/api/economic-plans/{original}/correction", None))['id']
    values = {'planned_costs': [
        {'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege', 'planned_amount': '4000.00', 'cost_group': 'UMLAGEFAEHIG'},
        {'category_code': 'WEG_VERWALTERKOSTEN', 'label': 'Verwalter', 'planned_amount': '3000.00', 'cost_group': 'NICHT_UMLAGEFAEHIG'}],
        'reserve_contribution_total': '6000.00'}
    await attest_fixture(api, 'economic_plan', plan, values)
    finalized = await api.post(f'/api/economic-plans/{plan}/finalize', json=values)
    assert finalized.status_code == 200, finalized.text


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['co-owner', 'move start twice'])
async def test_moving_the_payers_ownership_round_trips(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    w, units, _ = await three_unit_world(api)
    owner = w['owner_a']
    if case == 'co-owner':
        person = await teil_post(api, '/api/persons', {'first_name': 'Berta', 'last_name': 'Berger'})
        owner = (await teil_post(api, '/api/owner-profiles', {'person_id': person['id']}))['id']
        for unit in units[:2]:
            await correct_start(api, w['owner_a'], unit, '2020-01-01', mea_share='0.5')
            await teil_post(api, '/api/ownership', {'unit_id': unit, 'owner_profile_id': owner,
                                                  'valid_from': '2020-01-01', 'mea_share': '0.5'})
        units = units[:2]
        amount = '600.00'
        w['owner_a'] = owner
    else:
        amount = '1100.00'
    await assign_hausgeld(api, w, '2600.00')
    await _create_and_finalize_plan(api, w)
    for unit in units[1:]:
        await correct_start(api, owner, unit, '2025-06-01')
    run = w['run']
    await contribute(api, run, units[:1], [amount])
    for previous, current in zip(units, units[1:]):
        await correct_start(api, owner, previous, '2025-06-01')
        await correct_start(api, owner, current, '2020-01-01')
        await contribute(api, run, [current], [amount])
    if case == 'co-owner':
        await correct_start(api, owner, units[0], '2020-01-01')
    else:
        for unit in units[:2]:
            await add_berta(api, unit, '2020-01-01', valid_to='2025-05-31')
    await assert_unchanged_round_trip(api, [run], rent_world, rent_db, import_target, draft=run)


@pytest.mark.asyncio
async def test_swapping_mea_in_a_plan_correction_round_trips(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    w, units, _ = await three_unit_history(api, 'IN', ['550.00', '330.00', '220.00'])
    for unit, mea in ((units[0], '200'), (units[2], '500')):
        changed = await api.put(f'/api/units/{unit}', json={'mea': mea})
        assert changed.status_code == 200, changed.text
    await correct_three_unit_plan(api, w['plan'])
    run = w['run']
    await contribute(api, run, units[2:], ['330.00'])
    await assert_unchanged_round_trip(api, [run], rent_world, rent_db, import_target, draft=run)


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['sale', 'sale after finalization', 'later start', 'earlier start'])
async def test_refilled_contributions_round_trip(
        case, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    if case == 'earlier start':
        w, units, _ = await three_unit_world(api)
        await assign_hausgeld(api, w, '2600.00')
        await _create_and_finalize_plan(api, w)
        await correct_start(api, w['owner_a'], units[2], '2025-06-01')
        await contribute(api, w['run'], units[:2], ['687.50', '412.50'])
    else:
        w, units, _ = await three_unit_history(api, 'IN', ['550.00', '330.00', '220.00'])
    run = w['run']
    runs = [run]
    if case == 'sale after finalization':
        await finalize_report(api, w, run)
        run = await correction(api, run)
        runs.append(run)
    if case.startswith('sale'):
        await sell_to_berta(api, units[2])
    else:
        start = '2020-01-01' if case == 'earlier start' else '2025-06-01'
        await correct_start(api, w['owner_a'], units[2], start)
        if case == 'later start':
            await add_berta(api, units[2], '2020-01-01', valid_to='2025-05-31')
    if case == 'earlier start':
        await contribute(api, run, units[2:], ['220.00'])
    else:
        await contribute(api, run, units[:2], ['137.50', '82.50'])
    await assert_unchanged_round_trip(api, runs, rent_world, rent_db, import_target, draft=run)


async def rounding_plan(api, w, reserve='6000.00', cost='7000.00'):
    plan = await teil_post(api, '/api/economic-plans', {
        'property_id': w['property'], 'plan_year': 2025, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    values = {'planned_costs': [{'category_code': 'WEG_VERWALTERKOSTEN', 'label': 'Verwalter',
                                'planned_amount': cost, 'cost_group': 'NICHT_UMLAGEFAEHIG'}],
              'reserve_contribution_total': reserve}
    await attest_fixture(api, 'economic_plan', plan['id'], values)
    response = await api.post(f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    return plan['id']


def change_frozen_contributions(files, units, change, excess):
    def change_snapshot(rows):
        snapshot = rows[0]['snapshot_payload']
        ledger = snapshot['reserve_ledger']
        overrides = [row for row in ledger['entries'] if row['kind'] == 'OVERRIDE']
        change(overrides)
        for row in overrides:
            if row.get('unit_id') in units:
                row['current_amount'] = row['amount']
        for field in ('contributions_total', 'closing_balance'):
            ledger[field] = str(Decimal(ledger[field]) + excess)
        rows[0]['snapshot_sha256'] = canonical_sha256(snapshot)
        return rows

    return unpack(archive_with_entity_rows(files, 'settlement_run', change_snapshot))


@pytest.mark.asyncio
@pytest.mark.parametrize('count,paid,assigned,total,forge', [
    (12, '328.00', '151.00', '4.68', False),
    (1, '2880.00', '1328.10', '1.14', False),
    (1, '100.00', '29.17', '50.00', False),
    (12, '328.00', '151.00', '4.68', True),
    (1, '2880.00', '1328.10', '1.14', True),
])
async def test_frozen_split_rounding(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store, count, paid, assigned, total, forge):
    api, _ = isolated_reserve_admin
    zero_advance = paid == '100.00'
    weights = (685, 314, 1) if zero_advance else (5200, 4795, 5)
    w, units, _ = await three_unit_world(api, weights)
    w['run'] = await asset_draft(api, w, 2025)
    for _ in range(count):
        cash = await payment(api, w, paid, kind='HAUSGELD_VORSCHUSS')
        await assign_contribution(api, w, cash, Decimal(assigned))
    if zero_advance:
        await rounding_plan(api, w, '3.80', '1.00')
    else:
        await rounding_plan(api, w)
    await fill_headroom(api, w)
    await finalize_report(api, w, w['run'])
    ledger = await ledger_of(api, w['run'])
    listed = {row['unit_id']: Decimal(row['amount']) for row in ledger['entries'] if row['kind'] == 'OVERRIDE' and row.get('unit_id')}
    assert sum(listed.values()) == Decimal(total)
    if not zero_advance:
        assert set(listed) == set(units[:2])
    if not forge:
        await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target)
        return

    def change(rows):
        for row in rows:
            if row.get('unit_id') == units[0]:
                row['amount'] = str(listed[units[0]] + Decimal('0.01'))
        return rows

    files = change_frozen_contributions(await newest_first(api), listed, change, Decimal('0.01'))
    archive = archive_with_entity_rows(files, LEDGER, change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
        await assert_contribution_refusal(answer, files, listed, rent_db, import_target)


@pytest.mark.asyncio
@pytest.mark.parametrize('step', [1, -1])
async def test_renewed_unit_ids_can_move_the_reserve_cent(
        isolated_reserve_admin, rent_world, rent_db, import_target, export_store, monkeypatch, step):
    api, _ = isolated_reserve_admin
    for _ in range(40):
        w, units, _ = await three_unit_world(api, (500, 500), owners=(0, 1))
        if units[1] < units[0]:
            break
    else:
        pytest.fail('Could not put the second unit first in UUID order')
    w['owner_a'] = w['owner_b']
    w['run'] = await asset_draft(api, w, 2025)
    cash = await payment(api, w, '13000.00', kind='HAUSGELD_VORSCHUSS')
    await assign_contribution(api, w, cash, Decimal('5900.00'))
    plan = await rounding_plan(api, w, '6000.01')
    lines = (await api.get(f'/api/economic-plans/{plan}')).json()['lines']
    advances = {line['unit_id']: Decimal(line['planned_amount']) for line in lines if line['unit_id']}
    assert advances == {units[0]: Decimal('6500.01'), units[1]: Decimal('6500.00')}
    assert await fill_headroom(api, w) == {units[1]: Decimal('100.02')}
    await finalize_report(api, w, w['run'])

    sequence = count(2**126, step)
    monkeypatch.setattr(organization_import_service, 'uuid',
                        SimpleNamespace(UUID=uuid.UUID, uuid4=lambda: uuid.UUID(int=next(sequence))))
    ids = await assert_unchanged_round_trip(api, [w['run']], rent_world, rent_db, import_target)
    # The lower UUID wins the reserve cent. Descending renewal reverses the tie.
    assert (ids['unit'][units[1]] < ids['unit'][units[0]]) == (step == 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('finalized', [False, True])
@pytest.mark.parametrize('forgery', [None, 'all', 0, 1, 2])
async def test_three_units_share_the_payers_remaining_hausgeld(
        finalized, forgery, isolated_reserve_admin, rent_world, rent_db, import_target, export_store):
    api, _ = isolated_reserve_admin
    amounts = ['550.00', '330.00', '220.00']
    w, units, _ = await three_unit_history(api, 'IN', amounts)
    if finalized:
        await finalize_report(api, w, w['run'])

    def change(rows):
        for row in rows:
            if row.get('unit_id') in units:
                index = units.index(row['unit_id'])
                if forgery == 'all':
                    row['amount'] = '1100.00'
                elif forgery == index:
                    row['amount'] = str(Decimal(amounts[index]) + Decimal('0.02'))
        return rows

    files = await newest_first(api)
    if finalized and forgery is not None:
        excess = Decimal('2200.00' if forgery == 'all' else '0.02')
        files = change_frozen_contributions(files, units, change, excess)
    archive = archive_with_entity_rows(files, LEDGER, change)
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as target:
        answer = await target.post('/api/organizations/import', files={'file': ('reserve.tar.gz', archive)})
        if forgery is None or not finalized:
            assert answer.status_code == 200, answer.text
            assert answer.json()['row_counts'][LEDGER] == 4
            if forgery is not None:
                ids = answer.json()['id_map']
                run = ids['settlement_run'][w['run']]
                values = asset_values({key: ids['bank_account'][w[key]] for key in ('bank_giro', 'bank_ruecklage')})
                await attest_fixture(target, 'settlement', run, values)
                refused = await target.post(f'/api/weg-settlements/asset-reports/{run}/finalize', json=values)
                assert refused.status_code == 422, refused.text
                assert refused.json()['detail']['code'] == 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED'
            return
        await assert_contribution_refusal(answer, files, units, rent_db, import_target)


async def assert_contribution_refusal(answer, files, units, rent_db, import_target):
    assert answer.status_code == 422, answer.text
    detail = answer.json()['detail']
    assert detail['code'] == 'IMPORT_RESERVE_LEDGER_STATE'
    assert detail['entity'] == LEDGER
    assert detail['source_ids'] == sorted(row['id'] for row in map(json.loads, files[f'entities/{LEDGER}.jsonl'].splitlines())
                                          if row['unit_id'] in units)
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

    revision = import_module('migrations.versions.0256_import_restores_reserve_ledger')
    session = migrator_session

    async def guards():
        return {name: await session.scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'),
                                           {'name': f'public.{name}'}) for name in revision.PATCHES}

    async def triggers():
        return (await session.scalars(text("""SELECT pg_get_triggerdef(oid) FROM pg_trigger
            WHERE tgname=ANY(:names) ORDER BY tgrelid::regclass::text"""),
            {'names': [trigger.split()[0] for trigger in revision.TRIGGERS.values()]})).all()

    savepoint = await session.begin_nested()
    try:
        current, installed = await guards(), await triggers()
        assert installed == [
            'CREATE TRIGGER guard_cost_chain_funding BEFORE INSERT OR UPDATE ON public.cost_entry '
            'FOR EACH ROW EXECUTE FUNCTION guard_cost_chain_funding()',
            'CREATE TRIGGER zzz_stamp_updated_row BEFORE UPDATE ON public.property FOR EACH ROW EXECUTE FUNCTION stamp_updated_row()']
        added = (revision.SIGNATURE, *(f'public.{name}()' for name in revision.TRIGGERS))
        for role in ('app_rw', 'app_worker', 'app_review'):
            for signature in added:
                assert not await session.scalar(text("SELECT has_function_privilege(:role,:sig,'EXECUTE')"),
                                                {'role': role, 'sig': signature})
        await session.run_sync(lambda sync: run_revision_step(revision.downgrade, sync))
        previous = await guards()
        assert all('import_restores_reserve_row' not in body for body in previous.values())
        for signature in added:
            assert await session.scalar(text('SELECT to_regprocedure(:sig)'), {'sig': signature}) is None
        assert await triggers() == []
        await session.run_sync(lambda sync: run_revision_step(revision.upgrade, sync))
        assert (await guards(), await triggers()) == (current, installed)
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


ARCHIVED = '2026-01-01T00:00:00Z'  # A restored row keeps the updated_at of its archive.


async def sign_in(session, organization, user):
    await session.execute(text("""SELECT set_config('app.current_org_id',:org,true),
        set_config('app.current_user_id',:user,true)"""), {'org': str(organization), 'user': str(user)})


async def write_like(session, table, source, **fields):
    """A row like `source` as the import writes one: new ID, archived updated_at, inserted once."""
    identity = uuid.uuid4()
    await session.execute(text(f"""INSERT INTO {table} SELECT (jsonb_populate_record(r,CAST(:fresh AS jsonb))).*
        FROM {table} r WHERE id=:source"""), {'source': uuid.UUID(str(source)), 'fresh': json.dumps(
            {'id': identity, 'updated_at': ARCHIVED, **fields}, default=str)})
    return identity


async def write_report(session, w, property_id, **fields):
    """A draft Vermögensbericht 2025 beside whatever the property already holds."""
    return await write_like(session, 'settlement_run', w['run'], **{
        'property_id': property_id, 'run_type': 'VERMOEGENSBERICHT', 'status': 'draft', 'economic_plan_id': None,
        'finalized_at': None, 'finalized_by': None, 'snapshot_payload': None, 'snapshot_sha256': None, **fields})


async def write_property(session, w):
    """A property of this transaction with its cost item, accepted resolution and draft report."""
    created = await write_like(session, 'property', w['property'], name='Restored')
    register = uuid.uuid4()
    await session.execute(text("""INSERT INTO resolution_register_entry
        SELECT (jsonb_populate_record(e,jsonb_build_object('id',CAST(:id AS uuid),'property_id',CAST(:property AS uuid)))).*
          FROM resolution_register_entry e WHERE id=:source"""),
        {'id': register, 'property': created, 'source': uuid.UUID(w['register'])})
    return {**w, 'property': created, 'register': register, 'report': await write_report(session, w, created),
            'cost': await write_like(session, 'cost_entry', w['cost'], property_id=created, superseded_by_id=None)}


async def write_marked_entry(session, w, component, amount, *, marker=None, **fields):
    """The entry of `w['report']` under the marker the import sets for it."""
    identity = uuid.uuid4()
    row = {'id': identity, 'organization_id': w['org'], 'property_id': w['property'], 'settlement_run_id': w['report'],
           'entry_date': '2025-06-01', 'component': component, 'amount': amount, 'reason': 'Restored',
           'created_by': w['admin'], 'created_at': ARCHIVED, **fields}
    if component != 'OPENING':
        row = {'cost_entry_id': w['cost'], 'register_entry_id': w['register'], **row}
    if marker is None:
        marker = json.dumps({'entry_id': str(identity), 'created_by': str(row['created_by'])})
    await session.execute(text("SELECT set_config('app.organization_import_reserve_ledger_entry',:marker,true)"),
                          {'marker': marker.replace('ENTRY', str(identity))})
    await session.execute(text("""INSERT INTO reserve_ledger_entry
        SELECT (json_populate_record(NULL::reserve_ledger_entry,CAST(:row AS json))).*"""), {'row': json.dumps(row, default=str)})
    return identity


async def write_marked_payout(session, w, **fields):
    """A booked payout like `w['payout']` on the cost item of `w` under the marker the import sets for it."""
    identity = str(uuid.uuid4())
    await session.execute(text("SELECT set_config('app.organization_import_reserve_payout',:marker,true)"),
                          {'marker': json.dumps({'payment_id': identity, 'cost_entry_id': str(w['cost'])})})
    await session.execute(text("""INSERT INTO payment SELECT (jsonb_populate_record(p,CAST(:fresh AS jsonb))).*
        FROM payment p WHERE id=:payout"""), {'payout': uuid.UUID(w['payout']), 'fresh': json.dumps(
            {'id': identity, 'reserve_cost_entry_id': w['cost'], **fields}, default=str)})
    return identity


@contextlib.asynccontextmanager
async def refused(session, constraint):
    await session.execute(text('SAVEPOINT attempt'))
    with pytest.raises(DBAPIError) as error:
        yield
    # Without the release, the xmin of every later row would be the subtransaction.
    await session.execute(text('ROLLBACK TO SAVEPOINT attempt'))
    await session.execute(text('RELEASE SAVEPOINT attempt'))
    assert error.value.orig.sqlstate == '23514', error.value
    assert error.value.orig.__cause__.constraint_name == constraint


@pytest_asyncio.fixture
async def raw_sql(app_rw_session, seed_data):
    """app_rw signed in as the active administrator, as any SQL of this role can be. Nothing it writes stays."""
    await sign_in(app_rw_session, seed_data['org_a_id'], seed_data['user_a_admin_id'])
    yield app_rw_session
    await app_rw_session.rollback()


@pytest_asyncio.fixture
async def committing_sql(app_rw_session, seed_data):
    """Like `raw_sql`, for SQL of two transactions. The teardown removes what it commits: a later whole-chain
    downgrade rehearsal refuses a register entry that lies in another property than its meeting."""
    try:
        async with AsyncSession(app_rw_session.bind) as session:
            await sign_in(session, seed_data['org_a_id'], seed_data['user_a_admin_id'])
            yield session
    finally:
        with contextlib.closing(psycopg2.connect(MIGRATOR_SYNC_URL)) as connection:
            with connection, connection.cursor() as cursor:
                clear_disposable_source_context(cursor)


async def next_transaction(session, seed):
    await session.commit()
    await sign_in(session, seed['org_a_id'], seed['user_a_admin_id'])


async def finalized_cost(api, seed):
    """The Jahresabrechnung 2025 lists a payout and a withdrawal that use up the cost item of 2000.00."""
    w = await reserve_world(api, seed)
    w['cost'] = await make_cost(api, w, '2000.00')
    w['register'] = (await reserve_evidence(api, w))['reserve_register_entry_id']
    w['payout'] = await reserve_payout(api, w, '1000.00')
    w['withdrawal'] = await add_entry(api, w, w['run'], 'WITHDRAWAL', '1000.00')
    await finalize_declared(api, w, w['run'])
    return {**w, 'org': seed['org_a_id'], 'admin': seed['user_a_admin_id']}


@pytest.mark.asyncio
async def test_the_marker_admits_only_the_named_row_of_a_restored_property(client_a_admin, seed_data, raw_sql):
    session, seed = raw_sql, seed_data
    committed = await finalized_cost(client_a_admin, seed)
    w = await write_property(session, committed)
    # Beside a finalized statement of the period, only the marker can admit an opening. Each condition matters.
    await write_report(session, w, w['property'], status='finalized', finalized_at=ARCHIVED,
                       finalized_by=seed['user_a_admin_id'], snapshot_payload={}, snapshot_sha256='0' * 64)
    named = {'entry_id': 'ENTRY', 'created_by': str(w['admin'])}
    markers = {'missing': '', 'wrong id': json.dumps({**named, 'entry_id': str(uuid.uuid4())}), 'malformed': '{',
               'array': json.dumps([named]), 'extra key': json.dumps({**named, 'other': True})}
    for marker in markers.values():
        async with refused(session, 'reserve_period_finalized'):
            await write_marked_entry(session, w, 'OPENING', 300, marker=marker)
    clerk = seed['user_a_clerk_id']
    async with refused(session, None):  # An active colleague is no placeholder.
        await write_marked_entry(session, w, 'OPENING', 300, created_by=clerk)
    await sign_in(session, seed['org_a_id'], clerk)
    async with refused(session, 'reserve_period_finalized'):
        await write_marked_entry(session, w, 'OPENING', 300, created_by=clerk)
    await sign_in(session, seed['org_b_id'], seed['user_b_admin_id'])
    async with refused(session, None):
        await write_marked_entry(session, w, 'OPENING', 300, organization_id=seed['org_b_id'], created_by=seed['user_b_admin_id'])
    await sign_in(session, seed['org_a_id'], seed['user_a_admin_id'])
    assert not await session.scalar(text('SELECT count(*) FROM reserve_ledger_entry WHERE property_id=:id'), {'id': w['property']})
    entry = await write_marked_entry(session, w, 'OPENING', 300)
    assert await session.scalar(text('SELECT amount FROM reserve_ledger_entry WHERE id=:id'), {'id': entry}) == 300


# Rows that a marker named in a committed, finalized period (None: a payout instead of a ledger entry).
ATTEMPTS = {
    'counter-entry to a frozen withdrawal': ('WITHDRAWAL', -1000),
    'funding link to a booked payout': ('FUNDING', 0),
    'withdrawal above the cost item': ('WITHDRAWAL', 1000),
    'withdrawal on a new cost item': ('WITHDRAWAL', 500),
    'adjustment above the withdrawals': ('ADJUSTMENT', 5000),
    'opening': ('OPENING', 300),
    'payout above the cost item': None,
}
# What app_rw can do to the committed property first. An UPDATE gives it the xmin of a restored one.
TOUCHED = {
    'update': 'UPDATE property SET name=name WHERE id=:id',
    'chosen timestamp': f"UPDATE property SET updated_at='{ARCHIVED}' WHERE id=:id",
    'upsert': f"""INSERT INTO property SELECT * FROM property WHERE id=:id
                  ON CONFLICT (id) DO UPDATE SET updated_at='{ARCHIVED}'""",
    'merge': f"""MERGE INTO property p USING (SELECT CAST(:id AS uuid) AS id) n ON p.id=n.id
                 WHEN MATCHED THEN UPDATE SET updated_at='{ARCHIVED}'""",
}


@pytest.mark.asyncio
@pytest.mark.parametrize('attempt,touched', [
    *((attempt, None) for attempt in ATTEMPTS), *(('counter-entry to a frozen withdrawal', touched) for touched in TOUCHED)])
async def test_the_marker_reaches_no_row_of_a_committed_property(attempt, touched, client_a_admin, seed_data, raw_sql):
    session = raw_sql
    w = await finalized_cost(client_a_admin, seed_data)
    if touched:
        await session.execute(text(TOUCHED[touched]), {'id': uuid.UUID(w['property'])})
    # The statement and the cost item are new. The property and what else it holds are not.
    w['report'] = await write_report(session, w, w['property'])
    new_cost = await write_like(session, 'cost_entry', w['cost'])
    fields = {'counter-entry to a frozen withdrawal': {'reverses_entry_id': w['withdrawal']},
              'funding link to a booked payout': {'payment_id': w['payout']},
              'withdrawal on a new cost item': {'cost_entry_id': new_cost}}.get(attempt, {})
    if ATTEMPTS[attempt]:
        async with refused(session, 'reserve_period_finalized'):
            await write_marked_entry(session, w, *ATTEMPTS[attempt], **fields)
    else:
        # It names the new cost item, which stands behind the committed one.
        await session.execute(text('UPDATE cost_entry SET superseded_by_id=:next WHERE id=:id'),
                              {'id': uuid.UUID(w['cost']), 'next': new_cost})
        async with refused(session, 'reserve_payout_evidence_required'):
            await write_marked_payout(session, {**w, 'cost': new_cost})


@pytest.mark.asyncio
async def test_a_restored_property_refers_to_no_row_of_a_committed_one(client_a_admin, seed_data, raw_sql):
    session = raw_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = await write_property(session, committed)
    # These checks have no waiver: they keep every row that a marked entry names in its own property.
    for constraint, component, amount, fields in (
            ('reserve_contribution_reduction_invalid', 'WITHDRAWAL', -1000, {'reverses_entry_id': committed['withdrawal']}),
            ('reserve_payout_evidence_required', 'WITHDRAWAL', 1000, {'cost_entry_id': committed['cost']}),
            (None, 'FUNDING', 0, {'payment_id': committed['payout']}),
            (None, 'OPENING', 300, {'settlement_run_id': committed['run']})):
        async with refused(session, constraint):
            await write_marked_entry(session, w, component, amount, **fields)


@pytest.mark.asyncio
async def test_the_marker_waives_no_balance_of_a_committed_draft(client_a_admin, seed_data, raw_sql):
    api, session = client_a_admin, raw_sql
    w = await cost_world(api, seed_data)
    withdrawal = await add_entry(api, w, w['run'], 'WITHDRAWAL', '1000.00')
    await add_entry(api, w, w['run'], 'ADJUSTMENT', '1000.00')
    w = {**w, 'org': seed_data['org_a_id'], 'admin': seed_data['user_a_admin_id']}
    w['report'] = await write_report(session, w, w['property'])
    async with refused(session, 'reserve_adjustment_exceeds_withdrawals'):
        await write_marked_entry(session, w, 'WITHDRAWAL', -1000, reverses_entry_id=withdrawal)


LINK = text('UPDATE cost_entry SET superseded_by_id=:next WHERE id=:id')


@pytest.mark.asyncio
async def test_the_marker_needs_a_restored_property_for_the_whole_cost_chain(client_a_admin, seed_data, raw_sql):
    session = raw_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = await write_property(session, committed)
    account = {'property_id': w['property'], 'reserve_register_entry_id': w['register'], 'bank_account_id':
               await write_like(session, 'bank_account', w['bank_giro'], property_id=w['property'], iban=None)}
    # Before a cost item of the committed property, committed itself or new, a restored one would lower its funding.
    for later in (committed['cost'], await write_like(session, 'cost_entry', committed['cost'])):
        before = {**w, 'cost': await write_like(session, 'cost_entry', w['cost'], superseded_by_id=later)}
        async with refused(session, 'reserve_payout_evidence_required'):
            await write_marked_entry(session, before, 'ADJUSTMENT', 1000)
    # After it, a restored one would pay out what the committed one has used up, or take back more than it drew.
    link = {'id': uuid.UUID(committed['cost']), 'next': w['cost']}
    async with refused(session, 'reserve_payout_evidence_required'):
        await session.execute(LINK, link)
        await write_marked_payout(session, w, **account)
    async with refused(session, 'reserve_adjustment_exceeds_withdrawals'):
        await session.execute(LINK, link)
        await write_marked_entry(session, w, 'ADJUSTMENT', 5000)
    # A chain of restored properties is what an import writes, whatever order its rows need.
    chain = {**w, 'cost': await write_like(session, 'cost_entry', w['cost'], superseded_by_id=w['cost'])}
    assert await write_marked_entry(session, chain, 'ADJUSTMENT', 1000)
    assert await write_marked_payout(session, chain, **account)


@pytest.mark.asyncio
async def test_a_link_made_later_carries_no_negative_funding(client_a_admin, seed_data, raw_sql):
    session = raw_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = await write_property(session, committed)
    cost, new = uuid.UUID(committed['cost']), await write_like(session, 'cost_entry', committed['cost'])
    draft = await write_like(session, 'cost_entry', w['cost'], status='needs_review', confirmed_at=None, confirmed_by=None)
    before = await write_like(session, 'cost_entry', w['cost'], superseded_by_id=draft)
    for restored in (w['cost'], before):
        await write_marked_entry(session, {**w, 'cost': restored}, 'ADJUSTMENT', 1000)
    for item, following in ((w['cost'], cost), (w['cost'], new), (cost, w['cost']), (new, w['cost']), (draft, cost)):
        async with refused(session, 'reserve_cost_chain_negative'):
            await session.execute(LINK, {'id': item, 'next': following})
    for following in (w['cost'], before):
        async with refused(session, 'reserve_cost_chain_negative'):
            await write_like(session, 'cost_entry', cost, superseded_by_id=following)
    async with refused(session, 'reserve_cost_chain_negative'):
        await session.execute(text('UPDATE cost_entry SET property_id=:property WHERE id=:id'),
                              {'id': draft, 'property': uuid.UUID(committed['property'])})
    # Without the negative funding both are ordinary updates.
    for restored in (w['cost'], before):
        await write_marked_entry(session, {**w, 'cost': restored}, 'WITHDRAWAL', 1000)
    await session.execute(LINK, {'id': w['cost'], 'next': cost})
    await session.execute(text('UPDATE cost_entry SET property_id=:property WHERE id=:id'),
                          {'id': draft, 'property': uuid.UUID(committed['property'])})


@pytest.mark.asyncio
async def test_one_statement_links_no_negative_funding(client_a_admin, seed_data, raw_sql):
    session = raw_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = await write_property(session, committed)
    # The foreign keys are checked at the end of the statement. Until then the restored item names a successor that
    # does not exist, so its marked entry sees a chain of its own, and the successor joins it to the committed item.
    restored, between, entry = (uuid.uuid4() for _ in range(3))
    items = [{'id': restored, 'property_id': w['property'], 'superseded_by_id': between},
             {'id': between, 'property_id': committed['property'], 'superseded_by_id': committed['cost']}]
    await session.execute(text("SELECT set_config('app.organization_import_reserve_ledger_entry',:marker,true)"),
                          {'marker': json.dumps({'entry_id': str(entry), 'created_by': str(w['admin'])})})
    async with refused(session, 'reserve_cost_chain_negative'):
        await session.execute(text("""WITH first AS (
                INSERT INTO cost_entry SELECT (jsonb_populate_record(c,CAST(:restored AS jsonb))).* FROM cost_entry c
                WHERE id=:cost RETURNING id),
              marked AS (INSERT INTO reserve_ledger_entry
                SELECT (json_populate_record(NULL::reserve_ledger_entry,CAST(:entry AS json))).* FROM first RETURNING id)
            INSERT INTO cost_entry SELECT (jsonb_populate_record(c,CAST(:between AS jsonb))).* FROM cost_entry c,marked
            WHERE c.id=:cost"""), {'cost': uuid.UUID(committed['cost']), **{
                name: json.dumps(row, default=str) for name, row in zip(('restored', 'between', 'entry'), (*items, {
                    'id': entry, 'organization_id': w['org'], 'property_id': w['property'], 'settlement_run_id': w['report'],
                    'entry_date': '2025-06-01', 'component': 'ADJUSTMENT', 'amount': 1000, 'reason': 'Restored',
                    'created_by': w['admin'], 'created_at': ARCHIVED, 'cost_entry_id': restored,
                    'register_entry_id': w['register']}))}})


@pytest.mark.asyncio
@pytest.mark.parametrize('transactions', [1, 2])
async def test_a_renamed_cost_item_joins_no_negative_funding(transactions, client_a_admin, seed_data, committing_sql):
    session = committing_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = await write_property(session, committed)
    unconfirmed = {'status': 'needs_review', 'confirmed_at': None, 'confirmed_by': None}
    draft = await write_like(session, 'cost_entry', w['cost'], **unconfirmed)
    await session.execute(LINK, {'id': w['cost'], 'next': draft})
    await write_marked_entry(session, w, 'ADJUSTMENT', 1000)
    if transactions == 2:
        await next_transaction(session, seed_data)
    other = await write_like(session, 'cost_entry', committed['cost'],
                             superseded_by_id=committed['cost'], **unconfirmed)
    # One statement: the draft leaves its ID and the item before the committed one takes it, so the link of the
    # restored item, which the foreign key only checks at the end, then leads into the committed chain.
    async with refused(session, 'reserve_cost_chain_negative'):
        await session.execute(text("""WITH gone AS (UPDATE cost_entry SET id=gen_random_uuid() WHERE id=:draft RETURNING id)
            UPDATE cost_entry SET id=:draft FROM gone WHERE cost_entry.id=:other"""), {'draft': draft, 'other': other})


# The foreign keys of a ledger entry are checked at the end of the statement, so this deletes and inserts a property
# that only movable rows and reserve entries refer to.
REPLACE = text(f"""WITH gone AS (DELETE FROM property WHERE id=:id RETURNING *)
    INSERT INTO property SELECT (jsonb_populate_record(NULL::property,
        to_jsonb(gone)||jsonb_build_object('updated_at','{ARCHIVED}'))).* FROM gone""")


@pytest.mark.asyncio
async def test_a_replaced_property_reaches_no_frozen_row(client_a_admin, seed_data, committing_sql):
    session = committing_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    w = {**committed, 'property': await write_like(session, 'property', committed['property'], name='Restored')}
    w['report'] = await write_report(session, committed, w['property'])
    opening = await write_marked_entry(session, w, 'OPENING', 300)
    await next_transaction(session, seed_data)
    aside = await write_like(session, 'property', committed['property'], name='Aside')
    move = text('UPDATE settlement_run SET property_id=:property WHERE id=:id')
    await session.execute(move, {'id': w['report'], 'property': aside})
    await session.execute(REPLACE, {'id': w['property']})
    await session.execute(move, {'id': w['report'], 'property': w['property']})
    await write_report(session, committed, w['property'], status='finalized', finalized_at=ARCHIVED,
                       finalized_by=seed_data['user_a_admin_id'], snapshot_payload={}, snapshot_sha256='0' * 64)
    # The limit of ADR 0016: with only drafts and reserve entries, the replaced property passes as a new one.
    assert await write_marked_entry(session, w, 'OPENING', 5000)
    assert await session.scalar(text('SELECT amount FROM reserve_ledger_entry WHERE id=:id'), {'id': opening}) == 300
    # What keeps every frozen row out of its reach: such a row never changes its property, and it holds it.
    for table, row in (('cost_entry', committed['cost']), ('payment', committed['payout']),
                       ('settlement_run', committed['run'])):
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(text(f'UPDATE {table} SET property_id=:property WHERE id=:id'),
                                      {'id': uuid.UUID(row), 'property': aside})
        assert await session.scalar(text("""SELECT confdeltype='r' FROM pg_constraint WHERE contype='f'
            AND confrelid='public.property'::regclass AND conrelid=CAST(:name AS regclass)"""), {'name': table}), table


@pytest.mark.asyncio
async def test_a_property_of_a_savepoint_or_a_replaced_one_restores_nothing(client_a_admin, seed_data, raw_sql):
    session = raw_sql
    committed = await finalized_cost(client_a_admin, seed_data)
    # Its xmin is the subtransaction. The import writes its property outside of any savepoint.
    async with session.begin_nested():
        w = await write_property(session, committed)
    async with refused(session, 'reserve_adjustment_exceeds_withdrawals'):
        await write_marked_entry(session, w, 'ADJUSTMENT', 1000)
    with pytest.raises(DBAPIError) as error:
        async with session.begin_nested():
            await session.execute(REPLACE, {'id': uuid.UUID(committed['property'])})
    assert error.value.orig.sqlstate in ('23001', '23503', '23505')


@pytest.mark.asyncio
async def test_revision_0256_keeps_every_row_in_both_directions(client_a_admin, seed_data, migrator_session):
    from importlib import import_module
    from tests.test_reserve_ledger import run_revision_step

    api, session = client_a_admin, migrator_session
    revision = import_module('migrations.versions.0256_import_restores_reserve_ledger')
    w = await cost_world(api, seed_data)
    await cancel_entry(api, w, 'WITHDRAWAL', '100.00')
    await add_entry(api, w, w['run'], 'WITHDRAWAL', '300.00')
    await reserve_payout(api, w, '200.00')
    await finalize_declared(api, w, w['run'])
    await correction(api, w['run'])
    w['cost'] = await correct_cost(api, w['cost'], gross_amount='600.00')

    async def rows():
        return {table: (await session.scalars(text(f"SELECT to_jsonb(r) FROM {table} r WHERE organization_id=:org ORDER BY id"),
                                              {'org': seed_data['org_a_id']})).all()
                for table in ('property', 'settlement_run', 'cost_entry', 'payment', LEDGER)}

    savepoint = await session.begin_nested()
    try:
        before = await rows()
        assert sum(row['property_id'] == w['property'] for row in before[LEDGER]) == 3 and any(row['status'] == 'finalized' for row in before['settlement_run'])
        for step in (revision.downgrade, revision.upgrade, revision.downgrade, revision.upgrade):
            await session.run_sync(lambda sync, step=step: run_revision_step(step, sync))
            assert await rows() == before
    finally:
        await savepoint.rollback()
