"""Issue #1128, fixture F through the booking, statement and reserve APIs."""
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.engine import unit_account as ua
from app.engine.types import OwnerPeriodInput
from app.engine.reserve_ledger import money, unit_reserve_part
from app.services import weg_settlement_service
from tests.financial_coverage_helpers import attest_fixture
from tests.test_m4_weg import HV, _derived, _draft_run, _finalize_statement, _next_statement_run
from tests.test_weg_record_rows import _inputs
from tests.weg_record_clock import at, clock as clock  # noqa: F401
from tests.weg_statement import legacy_engine

pytestmark = pytest.mark.asyncio
SINCE = '2020-01-01'
SHARE = 'RUECKLAGENANTEIL'


async def create(api, path, **body):
    response = await api.post('/api/' + path, json=body)
    assert response.status_code == 201, response.text
    return response.json()['id']


async def finalize_plan(api, plan, reserve, amount='1200.00'):
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege',
              'planned_amount': amount, 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': reserve}
    await attest_fixture(api, 'economic_plan', plan, values)
    response = await api.post(f'/api/economic-plans/{plan}/finalize', json=values)
    assert response.status_code == 200, response.text


async def world(api, case, *, create_run=True):
    prop = await create(api, 'properties', name='WEG Gartenweg', management_type='WEG', mea_denominator=1000)
    units = sorted([await create(api, 'units', property_id=prop, number=f'T{i}', usage_type='WOHNUNG',
                                 area='100') for i in range(3)])
    for i, unit in enumerate(units, 1):
        response = await api.put(f'/api/units/{unit}', json={'number': str(i), 'mea': '200' if i == 3 else '400'})
        assert response.status_code == 200, response.text
    w = {'property': prop, 'units': [None, *units]}
    for name in ('Anna', 'Bernd', 'Carla', 'Dora'):
        person = await create(api, 'persons', first_name=name, last_name='Test')
        w[name[0]] = await create(api, 'owner-profiles', person_id=person)

    async def hold(i, who, start=SINCE, end=None, share='100'):
        return await create(api, 'ownership', unit_id=w['units'][i], owner_profile_id=w[who],
                            valid_from=start, valid_to=end, mea_share=share)

    await hold(1, 'A')
    await hold(3, 'B')
    ends = {'B9': '2026-06-30', 'B10': '2025-12-31', 'B28': '2026-06-10'}
    b = await hold(2, 'B', end=None if case == 'B28' else ends.get(case), share='50')
    c = await hold(2, 'C', end=ends.get(case), share='50')
    if case in ends:
        await hold(2, 'D', {'B9': '2026-07-01', 'B10': '2026-01-01', 'B28': '2026-06-11'}[case],
                   share='50' if case == 'B28' else '100')
    w['bank'] = await create(api, 'bank-accounts', property_id=prop, account_type='LAUFEND',
                             iban='DE89370400440532013000', label='Girokonto')
    if case == 'B10':
        prior = await create(api, 'economic-plans', property_id=prop, plan_year=2025,
                             period_start='2025-01-01', period_end='2025-12-31')
        await finalize_plan(api, prior, '300.00')
    w['plan'] = await create(api, 'economic-plans', property_id=prop, plan_year=2026,
                             period_start='2026-01-01', period_end='2026-12-31')
    await finalize_plan(api, w['plan'], '0.00' if case in ('B9', 'B11', 'B14', 'B28') else '300.00')
    if create_run:
        w['run'] = await _draft_run(api, w, w['plan'], 2026)
    if case == 'B14':
        for row, who in [(b, 'B'), (c, 'C')]:
            response = await api.patch(f'/api/ownership/{row}', json={'valid_to': '2026-03-31'})
            assert response.status_code == 200, response.text
            await hold(2, who, '2026-05-01', share='50')
    return w


async def pay(api, w, amount, day='03-10', owner='B', unit=2, kind=HV, month=None):
    body = dict(bank_account_id=w['bank'], owner_profile_id=w[owner], amount=f'{abs(amount):.2f}',
                direction='OUT' if amount < 0 else 'IN', payment_type=kind, value_date='2026-' + day)
    if unit:
        body.update(unit_id=w['units'][unit])
    if month:
        body.update(period_year=month[0], period_month=month[1])
    pid = await create(api, 'payments', **body)
    response = await api.post(f'/api/payments/{pid}/book')
    assert response.status_code == 200, response.text
    return pid


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('case', ['B2', 'legacy', 'B3', 'B4', 'B9', 'B10', 'B14', 'B15', 'B28'])
async def test_block_statement(client_a_admin, monkeypatch, clock, case):
    api = client_a_admin
    if case == 'legacy':
        monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.19.0')
    clock(at('2026-12-30'))
    w = await world(api, case)
    u, v = w['units'][2:]
    if case in ('B2', 'legacy', 'B3'):
        await pay(api, w, 480)
        if case == 'B3':
            await pay(api, w, 200, unit=3)
            await pay(api, w, 100, unit=3, kind=SHARE)
        else:
            await pay(api, w, 120, '03-12', 'C', kind=SHARE)
    elif case == 'B4':
        pid = await pay(api, w, Decimal('33.33'), unit=None, month=(2026, 3))
    elif case == 'B9':
        for args in [(240, '01-15', 'B'), (240, '07-15', 'D'), (40, '07-20', 'C'), (50, '06-20', 'D')]:
            await pay(api, w, *args)
        await pay(api, w, 40, '07-05', month=(2026, 6))
    elif case == 'B10':
        await pay(api, w, 120, '02-10', 'C', kind=SHARE)
        await pay(api, w, 50, '01-10', month=(2025, 12))
    elif case == 'B15':
        await pay(api, w, 100, owner='D', unit=None, month=(2026, 3))
    elif case == 'B28':
        for m in range(1, 13):
            if m != 7:
                await pay(api, w, 40, f'{m:02}-01', 'B' if m < 6 else 'C' if m == 6 else 'D', month=(2026, m))
        refund = await pay(api, w, -30, '06-05')
        receipt = await pay(api, w, 70, '07-03')
    if case == 'B28':
        from app.services import payment_service

        settle = payment_service.record_parts

        def at_cutoff(payments, credits, claims, history, end):
            assert end == date(2026, 12, 31)
            return settle(payments, credits, claims, history, end)

        monkeypatch.setattr(payment_service, 'record_parts', at_cutoff)
    clock(at('2027-01-15'))
    response = await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")
    if case in ('B14', 'B15'):
        assert response.status_code == 422
        assert response.json()['detail'] == ({
            'code': 'weg_unit_owners_unknown',
            'message': 'Für Einheit 2 sind die Eigentümer am 01.04.2026 nicht bekannt.'} if case == 'B14' else {
            'code': 'weg_payment_unit_unknown',
            'message': 'Die Zahlung vom 10.03.2026 über 100,00 € von Dora Test lässt sich keiner Einheit dieser '
                       'Abrechnung zuordnen. Bitte stornieren Sie die Zahlung und buchen Sie sie mit ihrer Einheit neu.'})
        return
    assert response.status_code == 200, response.text
    ledger = response.json()
    splits = [r for r in ledger['entries'] if r.get('correction') == 'SPLIT_RESERVE']
    if case == 'legacy':
        assert [(r['owner_profile_id'], r['amount']) for r in splits] == [(w['C'], '-60.00')]
        assert ledger['contributions_total'] == '156.00'
        return
    if case == 'B2':
        assert sorted(r['amount'] for r in ledger['entries'] if r.get('payment_id')) == ['120.00', '96.00']
        assert [(r['unit_id'], r['since'], r.get('owner_profile_id'), r['amount']) for r in splits] == [
            (u, SINCE, None, '-96.00')]
        assert ledger['contributions_total'] == '120.00'
        derived = await _derived(api, w['run'])
        assert (derived[w['B']], derived[w['C']]) == ('480.00', '120.00')
    if case == 'B3':
        assert [(r['unit_id'], r['amount']) for r in splits] == [(v, '-80.00')]
        assert ledger['contributions_total'] == '156.00'
    if case == 'B10':
        assert [(r['since'], r['amount'], r['reason']) for r in splits] == [
            (SINCE, '-120.00', 'Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben')]
    await _finalize_statement(api, w['run'])
    inputs = _inputs(w['run'])
    entries = inputs['payment_record']
    assert {(e['unit_id'], e['since']) for e in entries} == {
        (b['unit_id'], b['since']) for b in inputs['payment_record_blocks']}
    paid = {}
    for e in entries:
        key = e['unit_id'], e['since']
        paid[key] = paid.get(key, 0) + Decimal(e['paid'])
    if case == 'B2':
        assert paid == {(u, SINCE): 600}
        assert sorted((e['credit'], e.get('reserve'), e['out']) for e in entries) == [
            ('120.00', None, '96.00'), ('480.00', '96.00', '0.00')]
    elif case == 'B3':
        assert paid == {(u, SINCE): 480, (v, SINCE): 300}
    elif case == 'B9':
        assert paid == {(u, SINCE): 320, (u, '2026-07-01'): 290}
    elif case == 'B10':
        assert paid == {(u, SINCE): 170}
    elif case == 'B28':
        assert paid == {(u, SINCE): 240, (u, '2026-06-11'): 240}
        assert [(e['since'], e['paid']) for e in entries if e['movement_id'] == refund] == [(SINCE, '-30.00')]
        assert [(e['since'], e['paid']) for e in entries if e['movement_id'] == receipt] == [
            (SINCE, '30.00'), ('2026-06-11', '40.00')]
    elif case == 'B4':
        assert [(e['unit_id'], e['credit'], e['reserve']) for e in entries] == [
            (u, '16.67', '3.34'), (v, '16.66', '3.33')]
        from app.repositories.weg_payment_year_repo import WegPaymentYearRepository, _blocks, _entries

        read = WegPaymentYearRepository.statements
        loaded = {}

        async def statements(repo, property_id, scope_id, mandate_id, **kwargs):
            found = await read(repo, property_id, scope_id, mandate_id, **kwargs)
            loaded.update((str(statement.id), statement) for statement in found)
            return found

        monkeypatch.setattr(WegPaymentYearRepository, 'statements', statements)
        # B5. Change the weights before the reversal. The repository must read the frozen decision.
        # On 2,000 euros, 600/1000 shared by two gives Bernd 50 a month and 150/1000 gives him 25.
        for unit, mea in [(w['units'][1], '250'), (v, '150'), (u, '600')]:
            response = await api.put(f'/api/units/{unit}', json={'mea': mea})
            assert response.status_code == 200, response.text
        correction = await create(api, f"economic-plans/{w['plan']}/correction")
        await finalize_plan(api, correction, '0.00', '2000.00')
        clock(at('2027-02-10'))
        await create(api, f'payments/{pid}/reverse', note='Doppelt gebucht')
        following = await _next_statement_run(api, w, 2027, '1200.00')
        reversal = await api.get(f'/api/weg-settlements/{following}/reserve-ledger')
        assert reversal.status_code == 200, reversal.text
        frozen = loaded[w['run']]
        assert frozen.blocked and frozen.entries == _entries(entries)
        assert frozen.blocks == _blocks(inputs['payment_record_blocks'])
        assert [r['amount'] for r in reversal.json()['entries'] if r.get('payment_id')] == ['-6.67']
        await _finalize_statement(api, following)
        assert [(e['unit_id'], e['since'], e['cash'], e['paid'], e['reserve'], e['credited_by'])
                for e in _inputs(following)['payment_record']] == [
            (u, SINCE, '-16.67', '-16.67', '-3.34', [w['run']]),
            (v, SINCE, '-16.66', '-16.66', '-3.33', [w['run']])]


@pytest.mark.parametrize('advance,reserve', [([600, 600, 300], [120, 120, 60]), ([630, 630, 240], [150, 150, 0])])
async def test_unit_ratio_matches_sql(migrator_session, advance, reserve):
    units = ['1', '2', '3']
    owners = [dict(unit_id=u, owner_profile_id=u, annual_advance=str(a)) for u, a in zip(units, advance)]
    cells = [dict(unit_id=u, owner_profile_id=u, amount=str(a)) for u, a in zip(units, reserve)]
    for unit in units:
        cash = Decimal('1234.56')
        exact = unit_reserve_part(cash, unit, unit, cells, owners, date(2026, 1, 1), date(2026, 12, 31), 2026, 3)
        sql = await migrator_session.scalar(text(
            'SELECT reserve_hausgeld_share(:cash, ARRAY[CAST(:unit AS text)], CAST(:cells AS jsonb), CAST(:owners AS jsonb))'),
            dict(cash=cash, unit=unit, cells=json.dumps(cells), owners=json.dumps(owners)))
        assert money(exact) == sql


@pytest.mark.engine_m4_20
@pytest.mark.no_db
async def test_b14_precedes_the_owner_weight_walk(monkeypatch):
    """A missing due-day owner must be reported before a weighted payment needs the owner walk."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import UUID

    from fastapi import HTTPException

    from app.engine.mietkonto import OwnerAdvanceChargeInput
    from app.services.payment_service import PaymentService

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    unit = UUID(int=2)
    session = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [unit])))
    service = PaymentService(session, UUID(int=4), UUID(int=5))
    service._unit_numbers = {unit: '2'}
    plan = SimpleNamespace(id=UUID(int=6), period_start=date(2026, 4, 1), period_end=date(2026, 4, 30), monthly_due_day=1)
    line = OwnerAdvanceChargeInput(unit_id=unit, owner_profile_id=UUID(int=7), annual_amount=Decimal(40))
    service._owner_plan_inputs = AsyncMock(return_value=([line], [], SimpleNamespace(federal_state=None)))
    service._property_credits = AsyncMock(side_effect=AssertionError('Owner walk reached before gap refusal'))
    with pytest.raises(HTTPException) as error:
        await service.record_blocks(UUID(int=8), None, plan, plan.period_start, plan.period_end)
    assert error.value.status_code == 422
    assert error.value.detail == {'code': 'weg_unit_owners_unknown',
                                  'message': 'Für Einheit 2 sind die Eigentümer am 01.04.2026 nicht bekannt.'}


@pytest.mark.engine_m4_20
@pytest.mark.no_db
async def test_b4b_service_passes_exact_ratios_and_keeps_engine_total(monkeypatch):
    """The service and repository must never substitute the pooled 17.24 for FR2's 13.51."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.engine.mietkonto import OwnerAdvanceChargeInput
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from app.services.payment_service import PaymentService, PropertyCredits
    from app.services.reserve_ledger_service import ReserveLedgerService
    from tests.weg_block_rows import BERND, CARLA, FR2, NEW, U2, U3, Blocks

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', NEW)
    w = Blocks(FR2)
    payment = w.rows[w.pay(100, unit=None, month=(2026, 3))]
    start, end = w.period(2026)
    w.inputs(2026)
    _, credits, _ = w.account
    session = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [U2, U3])),
                              execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [payment])))
    service = PaymentService(session, None, None)
    service._property_credits = AsyncMock(return_value=PropertyCredits({payment.id: payment}, credits, w.history, []))
    owners, cells, lines = [], [], []
    for unit, owner, annual, reserve in ((U2, BERND, 315, 75), (U2, CARLA, 315, 75), (U3, BERND, 240, 0)):
        cell = dict(unit_id=str(unit), owner_profile_id=str(owner))
        owners.append(dict(cell, annual_advance=str(annual)))
        cells.append(dict(cell, amount=str(reserve)))
        lines.append(OwnerAdvanceChargeInput(unit_id=unit, owner_profile_id=owner, annual_amount=Decimal(annual)))
    plan = SimpleNamespace(id=1, period_start=start, period_end=end, monthly_due_day=1,
                           snapshot_payload={'result': {'owners': owners}})
    service._current_plans = AsyncMock(return_value=[plan])
    service._owner_plan_inputs = AsyncMock(return_value=(lines, w.history, SimpleNamespace(federal_state=None)))
    reserves = ReserveLedgerService(session, None, None)
    reserves.repo.plan_cells = AsyncMock(return_value=cells)
    run = SimpleNamespace(property_id=1, period_start=start, period_end=end)
    lam, blocks = await reserves.record_amounts(service, run, None, plan, rows=[], payments=[payment], assignments={}, history=[])
    assert all([c.period_month for c in blocks.claims[u]] == [3] for u in (U2, U3))
    reserves.repo.plan_cells.assert_awaited_once_with(plan)
    years = WegPaymentYearRepository(session, None)
    years.statements = AsyncMock(return_value=[])
    record = await years.payment_record(1, start, end, previous=None, unit_owners={}, plan_soll={}, scope_id=None,
                                        mandate_id=None, run_id=None, engine=NEW, blocks=blocks, lam=lam)
    assert record.lam == {payment.id: Decimal('13.51')}
    assert [(e.unit_id, e.credit, e.reserve) for e in record.entries] == [
        (U2, Decimal('56.76'), Decimal('13.51')), (U3, Decimal('43.24'), 0)]



@pytest.mark.parametrize('engine', [pytest.param('m4.19.0', marks=pytest.mark.engine_m4_19),
                                     pytest.param('m4.20.0', marks=pytest.mark.engine_m4_20)])
async def test_reports_only_late_hausgeld_keeps_the_reserve_cash(client_a_admin, monkeypatch, clock, engine):
    from tests.test_weg_reserve_ledger_record import asset_report, finalize_report, ledger_of
    api = client_a_admin
    clock(at('2027-01-20'))
    w = await world(api, 'B2', create_run=False)
    report = await asset_report(api, w, 2026)
    await finalize_report(api, w, report)
    clock(at('2027-02-01'))
    pid = await pay(api, w, 50, '12-01', month=(2026, 12))
    run = await _next_statement_run(api, w, 2027, '1200.00')
    ledger = await ledger_of(api, run)
    assert [(r['kind'], r.get('component'), r['amount']) for r in ledger['entries'] if r.get('payment_id') == pid] == [
        ('LATE_CASH', 'CONTRIBUTION', '10.00')]
    assert ledger['late_cash_total'] == '10.00'
    assert ledger['closing_balance'] == '10.00'


@pytest.mark.engine_m4_19
@pytest.mark.no_db
@pytest.mark.parametrize('case,code', [
    ('rounding', 'weg_payment_unit_unknown'),
    ('missing_block', 'weg_payment_unit_unknown'),
    ('planned', 'weg_unit_owners_unknown'),
    ('remainder', 'weg_previous_year_payments_mismatch'),
])
async def test_block_refusal_response(monkeypatch, case, code):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from uuid import UUID

    from fastapi import HTTPException

    from app.engine.payment_blocks import PaymentUnitUnknown, UnitOwnersUnknown
    from app.engine.payment_placement import R6, REMAINDER, RecordRefusal
    from app.repositories import weg_payment_year_repo as repo

    owner, unit = UUID(int=1), UUID(int=2)
    start, end = date(2026, 1, 1), date(2026, 12, 31)
    older = SimpleNamespace(id=UUID(int=3), period_start=start, period_end=end)

    def missing_block(*args, **kwargs):
        from app.engine import payment_record

        credit = Mock(return_value=None)
        monkeypatch.setattr(payment_record, 'credit_block', credit)
        try:
            place_rounding([OwnerPeriodInput(unit, owner, start, None)], {unit}, [owner])
        finally:
            credit.assert_called_once()
            assert credit.call_args.args[1] == unit

    failure = {
        'missing_block': missing_block,
        'rounding': PaymentUnitUnknown(None, owner_id=owner),
        'planned': UnitOwnersUnknown(unit, start),
        'remainder': RecordRefusal(R6, older, field='paid_advances', owner_id=owner, reason=REMAINDER),
    }[case]
    session = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [])),
                              scalar=AsyncMock(return_value='Bernd Brandt' if case in ('rounding', 'missing_block') else '2'))
    years = repo.WegPaymentYearRepository(session, UUID(int=4))
    years.statements = AsyncMock(return_value=[])
    monkeypatch.setattr(repo, 'build_payment_record', Mock(side_effect=failure))
    monkeypatch.setattr(repo.ReserveLedgerRepository, 'correction_draft_id', AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc:
        await years.payment_record(UUID(int=5), start, end, previous=None, unit_owners={}, plan_soll={},
                                   scope_id=None, mandate_id=None, run_id=None, engine='m4.20.0')
    detail = exc.value.detail
    assert exc.value.status_code == 422 and detail['code'] == code
    if case in ('rounding', 'missing_block'):
        assert detail['message'] == (
            'Der Rundungsbetrag von Bernd Brandt lässt sich keiner Einheit dieser Abrechnung zuordnen. '
            'Bitte prüfen Sie die Eigentümerhistorie der Einheiten dieses Abrechnungskreises.')
    elif case == 'planned':
        assert 'Einheit 2' in detail['message'] and '01.01.2026' in detail['message']
    else:
        assert detail['owner_profile_id'] == str(owner) and detail['previous_period_end'] == end.isoformat()


def rounding_world(amount):
    from tests.weg_block_rows import Blocks, F0, U2, U3

    w = Blocks(F0, periods={
        2025: (date(2025, 3, 15), date(2026, 3, 14)),
        2026: (date(2026, 3, 15), date(2027, 3, 14)),
    })
    # B20 with the smaller id on unit 3 (Haus B), the larger on joint unit 2 (Haus A).
    w.history = [replace(h, unit_id={U2: U3, U3: U2}.get(h.unit_id, h.unit_id)) for h in w.history]
    for unit in (U3, U2):
        for _ in range(2):
            w.pay(amount, unit, day='2026-03-05', month=(2026, 3))
    return w


@pytest.mark.no_db
@pytest.mark.parametrize('sign', [1, -1], ids=['receipts', 'refunds'])
async def test_rounding_in_sibling_scopes_and_corrections(sign):
    from tests.weg_block_rows import U2, U3, START, BERND

    w = rounding_world(sign * Decimal('100.01'))
    # Only the payment rows and statement chains are scope-specific. Both holdings stay visible.
    payments = w.rows
    chains = {U3: {}, U2: {}}

    def select(unit):
        w.scope = frozenset({unit})
        w.rows = {k: row for k, row in payments.items() if row.unit_id == unit}
        w.chains = chains[unit]

    for unit in chains:
        select(unit)
        w.fin(2025, '2026-05-01', 'm4.10.0')
    # March 1–14 takes round(200.02 * 14/31) = 90.33, leaving 200.02 - 90.33 = 109.69.
    # Each payment of 100.01 carries 54.85 into March 15–31 (the per-payment split of the documented example in
    # docs/m4-weg-abrechnung.md), 2 * 54.85 = 109.70, one cent above 109.69. Refunds reverse every sign.
    for compute, day in ((w.fin, '2027-05-01'), (w.cor, '2027-06-01')):
        total = Decimal(0)
        for unit in chains:
            select(unit)
            statement = compute(2026, day)
            block = ua.Block(unit, START)
            (entry,) = [e for e in statement.entries if e.role == 'rounding']
            cent = sign * Decimal('-0.01')
            assert (entry.owner_profile_id, entry.block, entry.cash, entry.paid) == (BERND, block, cent, cent)
            assert w.record.paid_by_block() == {block: sign * Decimal('109.69')}
            total += sum(e.paid for e in statement.entries)
        assert total == sign * Decimal('219.38')


@pytest.mark.no_db
async def test_no_rounding_entry_when_carried_parts_add_up():
    from tests.weg_block_rows import U3

    w = rounding_world('100.02')
    w.scope = frozenset({U3})
    w.rows = {k: row for k, row in w.rows.items() if row.unit_id == U3}
    w.fin(2025, '2026-05-01', 'm4.10.0')
    statement = w.fin(2026, '2027-05-01')
    assert [(e.role, e.paid) for e in statement.entries] == [('carried', Decimal('54.85'))] * 2


def place_rounding(history, scope, owners):
    from app.engine.payment_placement import Placement
    from app.engine.payment_record import RecordEntry, _block_entries
    from tests.weg_block_rows import Blocks

    inputs = replace(Blocks().inputs(2026), history=history, scope_units=frozenset(scope), soll={}, planned=())
    placement = Placement([], [], (inputs.start, inputs.end), None, reproduce=None, unreproduced=None)
    parts = [RecordEntry(owner, None, HV, 'rounding', Decimal('.01')) for owner in owners]
    return _block_entries(placement, inputs, parts, {}, set(), {})[0]


@pytest.mark.no_db
@pytest.mark.parametrize('former', [True, False], ids=['former_owner', 'buyer_ahead'])
async def test_rounding_uses_nearest_holding_within_scope(former):
    from tests.weg_block_rows import BERND, START, U1, U2, U3

    since = START if former else date(2026, 2, 1)
    history = [
        OwnerPeriodInput(U3, BERND, START, None),
        OwnerPeriodInput(U2, BERND, since, date(2025, 12, 31) if former else None),
        OwnerPeriodInput(U1, BERND, START, date(2025, 6, 30)) if former else
        OwnerPeriodInput(U1, BERND, date(2026, 3, 1), None),
    ]
    (entry,) = place_rounding(history, {U1, U2}, [BERND])
    assert (entry.block, entry.paid) == (ua.Block(U2, since), Decimal('.01'))


@pytest.mark.no_db
async def test_rounding_coowners_tied_units_use_smallest_id_in_either_order():
    from tests.weg_block_rows import Blocks, BC, BERND, CARLA, U2, U3

    history = Blocks().history
    for rows in (history, history[::-1]):
        entries = place_rounding(rows, {U2, U3}, [BERND, CARLA])
        assert {e.owner_profile_id: (e.block, e.paid) for e in entries} == {
            BERND: (BC, Decimal('.01')), CARLA: (BC, Decimal('.01'))}


@pytest.mark.no_db
async def test_rounding_corrected_away_refuses_despite_sibling_holding():
    from app.engine.payment_blocks import PaymentUnitUnknown
    from tests.weg_block_rows import Blocks, BERND, U1

    with pytest.raises(PaymentUnitUnknown) as exc:
        place_rounding(Blocks().history, {U1}, [BERND])
    assert exc.value.payment_id is None and exc.value.owner_id == BERND


@pytest.mark.no_db
async def test_former_coowner_keeps_the_joint_block_despite_current_sibling_holding():
    from tests.weg_block_rows import BERND, CARLA, START, U2, U3

    history = [
        OwnerPeriodInput(U2, BERND, START, None),
        OwnerPeriodInput(U3, CARLA, START, None),
        OwnerPeriodInput(U3, BERND, START, date(2025, 12, 31)),
    ]
    (entry,) = place_rounding(history, {U3}, [BERND])
    assert (entry.block, entry.paid) == (ua.Block(U3, START), Decimal('.01'))


@pytest.mark.engine_m4_20
async def test_rounding_in_two_partial_weg_statements(client_a_admin, seed_data, migrator_session, monkeypatch, clock):
    from uuid import uuid4

    from app.services.payment_service import PaymentService
    from tests.test_m4_weg import _statement_values
    from tests.test_weg_payment_transition import freeze_as_assigned_month_engine

    api = client_a_admin
    clock(at('2026-03-10'))
    prop = await create(api, 'properties', name='WEG Gartenweg', management_type='WEG', mea_denominator=1000)
    units = sorted([await create(api, 'units', property_id=prop, number=str(i), usage_type='WOHNUNG',
                                 area='100', mea='500') for i in (1, 2)])
    person = await create(api, 'persons', first_name='Bernd', last_name='Brandt')
    owner = await create(api, 'owner-profiles', person_id=person)
    for unit in units:
        await create(api, 'ownership', unit_id=unit, owner_profile_id=owner, valid_from=SINCE)
    houses = [(str(uuid4()), units[1], 'Haus A'), (str(uuid4()), units[0], 'Haus B')]
    for scope, unit, label in houses:
        ids = dict(org=seed_data['org_a_id'], actor=seed_data['user_a_admin_id'], prop=prop,
                   scope=scope, unit=unit, label=label)
        await migrator_session.execute(text("""INSERT INTO accounting_scope
            (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
            VALUES (:scope,:org,:prop,'WEG',:label,'2020-01-01',false,'REVIEWED',:actor)"""), ids)
        await migrator_session.execute(text("""INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id)
            VALUES (:org,:scope,:prop,:unit)"""), ids)
        await migrator_session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','confirm','approve','export'],:actor,'Reviewed WEG access')"""), ids)
    await migrator_session.commit()

    async def draft(scope, start, end):
        period = dict(property_id=prop, accounting_scope_id=scope, period_start=start, period_end=end)
        plan = await create(api, 'economic-plans', plan_year=2026, **period)
        await finalize_plan(api, plan, '0.00')
        return await create(api, 'weg-settlements', economic_plan_id=plan, **period)

    for scope, unit, label in houses:
        bank = await create(api, 'bank-accounts', property_id=prop, accounting_scope_id=scope,
                            account_type='LAUFEND', iban='DE89370400440532013000', label=label)
        for _ in range(2):
            await pay(api, {'bank': bank, 'B': owner, 'units': [None, unit]}, Decimal('100.01'), '03-05', unit=1,
                      month=(2026, 3))
    # March spans both periods in each house. 200.02 * 14/31 rounds to 90.33 in the first.
    # Each payment of 100.01 carries 54.85 (the documented per-payment split), 2 * 54.85 = 109.70, one cent above
    # 200.02 - 90.33 = 109.69.
    clock(at('2026-05-01'))
    for scope, _, _ in houses:
        prior = await draft(scope, '2026-01-01', '2026-03-14')
        with legacy_engine():                  # the prior statement was finalized before the block engine, as m4.10.0 froze it
            await _finalize_statement(api, prior)
        freeze_as_assigned_month_engine(prior, {owner: '90.33'}, 'm4.10.0')
    clock(at('2027-05-01'))
    record_blocks = PaymentService.record_blocks
    observed = []

    async def observe(service, *args, **kwargs):
        inputs = await record_blocks(service, *args, **kwargs)
        observed.append({str(u) for u in inputs.scope_units})
        return inputs

    monkeypatch.setattr(PaymentService, 'record_blocks', observe)
    for scope, unit, _ in houses:
        run = await draft(scope, '2026-03-15', '2026-12-31')
        values = await _statement_values(api, run)
        observed.clear()
        response = await api.post(f'/api/weg-settlements/{run}/compute', json=values)
        assert response.status_code == 200, response.text
        assert observed and all(seen == {unit} for seen in observed)
        from tests.test_m4_weg import SYNC_URL
        import psycopg2
        with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT snapshot_payload->'result'->'blocks' FROM settlement_run WHERE id=%s", (run,))
            (result,) = cursor.fetchone()[0]
        assert (result['unit_id'], result['owner_profile_ids'], result['paid']) == (unit, [owner], '109.69')
        entries = _inputs(run)['payment_record']
        (cent,) = [e for e in entries if e['role'] == 'rounding']
        assert (cent['owner_profile_id'], cent['unit_id'], cent['paid']) == (owner, unit, '-0.01')
        assert sum(Decimal(e['paid']) for e in entries) == Decimal('109.69')


@pytest.mark.engine_m4_20
@pytest.mark.no_db
@pytest.mark.parametrize('case', ['C1', 'C2', 'C3', 'C4', 'C5', 'C12', 'R7'])
async def test_chain_listed_cash(monkeypatch, case):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.engine.payment_blocks import reserve_paid_by_block
    from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from app.services.reserve_ledger_service import ReserveLedgerService
    from tests.weg_block_rows import A1, BC, B3, BERND, CARLA, DORA, NEW, U1, U2, Blocks

    w = Blocks()
    bd = ua.Block(U2, date(2026, 6, 11))
    if case in ('C12', 'R7'):
        w.scope = frozenset((U1, U2))
    if case in ('C2', 'C4'):
        w.history = [replace(h, valid_to=date(2026, 6, 10)) if h.owner_profile_id == CARLA else h for h in w.history]
        w.history.append(OwnerPeriodInput(U2, DORA, bd.since, None, Decimal(50)))
        w.soll[2026].update(c=150, d=150)
        for month in range(1, 13):
            if month != 6 or case == 'C4':
                w.pay(50, owner='b' if month < 6 else 'c' if month == 6 else 'd',
                      day=f'2026-{month:02}-01', month=(2026, month))
    if case in ('C1', 'C5'):
        for month in range(1, 13):
            w.pay(50, U1, 'a', day=f'2026-{month:02}-01', month=(2026, month))
    engine = 'm4.19.0' if case == 'R7' else 'm4.18.0'
    root = w.fin(engine=engine)
    w.tick('2027-01-20')
    unnamed = case in ('C3', 'C12', 'R7')
    name = w.pay(50, None if unnamed else U2, 'c' if case == 'C4' else 'b',
                 day={'C2': '2026-06-20', 'C4': '2026-07-20'}.get(case, '2026-12-20'),
                 month=(2026, 12) if unnamed else None)
    pid = w.rows[name].id
    w.correct(2026)
    if case != 'R7':
        older = w.fin(when='2027-02-02', engine=engine)
        assert older.ledger.cash[pid] == 10
        w.correct(2026)
    if case == 'C5':
        w.reverse(name)
        w.rows[name + "'"].value_date = date(2027, 2, 10)

    # Establish the placement and continuity independently, even for the refused scope.
    assert all(e.movement_id != pid for e in w.compute(2026).entries)
    legacy = w.compute_ledger(2026)[1]
    assert [r['amount'] for r in legacy if r['kind'] == 'CONTRIBUTION' and r.get('payment_id') == str(pid)] == (
        [] if case == 'R7' else ['10.00'])
    if case != 'R7':
        totals = {owner: sum(Decimal(r['amount']) for r in legacy if r.get('owner_profile_id') == str(owner)
                             and r['kind'] == 'CONTRIBUTION') for owner in (BERND, CARLA, DORA)}
        assert totals == dict(zip((BERND, CARLA, DORA), {
            'C2': (60, 0, 60), 'C4': (50, 20, 60)}.get(case, (10, 0, 0)), strict=True))

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', NEW)
    payments = list(w.rows.values())
    for p in payments:
        p.bank_account_id = U1
    session = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: payments)),
                              scalar=AsyncMock(side_effect=[root.chain, 'Bernd Brandt']))
    monkeypatch.setattr(WegPaymentYearRepository, 'statements', AsyncMock(return_value=w.statements()))
    monkeypatch.setattr(WegPaymentYearRepository, 'previous_statement', AsyncMock(return_value=None))
    monkeypatch.setattr(CoverageDeclarationRepository, 'unit_owners', AsyncMock(return_value={}))
    service = ReserveLedgerService(session, None, None)
    service._history = AsyncMock(return_value=([], [], None))
    service._own_members = AsyncMock(return_value=[s.ledger for s in w.statements()])
    service._booked = AsyncMock(return_value=[])
    service.repo.plans = AsyncMock(return_value=[])
    service.repo.entries = AsyncMock(return_value=[])
    service.repo.payments = AsyncMock(return_value=payments)
    service.record_amounts = AsyncMock(return_value=({}, w.inputs(2026)))
    run = SimpleNamespace(id=U1, property_id=U1, status='draft', run_type='WEG_JAHRESABRECHNUNG',
                          management_mandate_id=None, economic_plan_id=None, period_start=root.period_start,
                          period_end=root.period_end)
    if case == 'C12':
        with pytest.raises(HTTPException) as error:
            await service.read_with_record(run)
        assert error.value.status_code == 422
        assert error.value.detail == {'code': 'weg_payment_unit_unknown', 'message':
            'Die Zahlung vom 20.12.2026 über 50,00 € von Bernd Brandt lässt sich keiner Einheit dieser Abrechnung '
            'zuordnen. Bitte stornieren Sie die Zahlung und buchen Sie sie mit ihrer Einheit neu.'}
        return
    ledger, record = await service.read_with_record(run)
    assert all(e.movement_id != pid for e in record.entries)
    rows = [r for r in ledger['entries'] if r['kind'] == 'CONTRIBUTION']
    if case == 'R7':
        assert pid not in record.counted and not rows
        return
    assert [r['amount'] for r in rows if r.get('payment_id') == str(pid)] == ['10.00']
    paid = reserve_paid_by_block(rows, record.reserve_blocks)
    assert paid == {'C2': {BC: 60, bd: 60}, 'C3': {BC: 5, B3: 5}, 'C4': {BC: 70, bd: 60}}.get(case, {A1: 120, BC: 10})
    assert sum(paid.values()) == sum(Decimal(r['amount']) for r in rows)
    if case in ('C1', 'C5'):
        assert record.paid_by_block().get(BC, 0) == 0
    if case == 'C5':
        w.fin(when='2027-03-01')
        w.fin(2027)
        assert [r['amount'] for r in w.lines if r.get('payment_id') == str(w.rows[name + "'"].id)] == ['-10.00']
        assert reserve_paid_by_block(w.lines, w.record.reserve_blocks) == {BC: -10}


@pytest.mark.no_db
@pytest.mark.parametrize('case', ['B4', 'B5', 'B2'])
async def test_reserve_export(case):
    from app.engine.payment_blocks import reserve_paid_by_block
    from tests.weg_block_rows import BC, B3, Blocks

    w = Blocks()
    if case == 'B2':
        p = w.pay(480)
        share = w.pay(120, owner='c', kind='R')
        w.fin()
        assert sorted(Decimal(r['amount']) for r in w.lines if r.get('payment_id')) == [96, 120]
        assert w.record.reserve_blocks[w.rows[p].id] == {BC: 96}
        assert w.record.reserve_blocks[w.rows[share].id] == {BC: 120}
        assert reserve_paid_by_block(w.lines, w.record.reserve_blocks) == {BC: 120}
        return
    p = w.pay('33.33', None, month=(2026, 3))
    w.fin()
    sign = 1
    if case == 'B5':
        w.reverse(p)
        w.fin(2027)
        p += "'"
        sign = -1
    mid = w.rows[p].id
    assert w.record.lam[mid] == sign * Decimal('6.67')
    assert w.record.reserve_blocks[mid] == {BC: sign * Decimal('3.34'), B3: sign * Decimal('3.33')}
