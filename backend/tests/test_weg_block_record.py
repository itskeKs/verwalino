"""Issue #1128, fixture F through the booking, statement and reserve APIs."""
import json
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.engine.reserve_ledger import money, unit_reserve_part
from app.services import weg_settlement_service
from tests.financial_coverage_helpers import attest_fixture
from tests.test_m4_weg import HV, _derived, _draft_run, _finalize_statement, _next_statement_run
from tests.test_weg_record_rows import _inputs
from tests.weg_record_clock import at, clock as clock  # noqa: F401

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
    await finalize_plan(api, w['plan'], '0.00' if case in ('B9', 'B14', 'B28') else '300.00')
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


@pytest.mark.parametrize('case', ['B2', 'legacy', 'B3', 'B4', 'B9', 'B10', 'B14', 'B15', 'B28'])
async def test_block_statement(client_a_admin, monkeypatch, clock, case):
    api = client_a_admin
    if case != 'legacy':
        monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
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



@pytest.mark.parametrize('engine', ['m4.19.0', 'm4.20.0'])
async def test_reports_only_late_hausgeld_keeps_the_reserve_cash(client_a_admin, monkeypatch, clock, engine):
    from tests.test_weg_reserve_ledger_record import asset_report, finalize_report, ledger_of
    api = client_a_admin
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', engine)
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


@pytest.mark.no_db
@pytest.mark.parametrize('case,code', [
    ('rounding', 'weg_payment_unit_unknown'),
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
    failure = {
        'rounding': PaymentUnitUnknown(None, owner_id=owner),
        'planned': UnitOwnersUnknown(unit, start),
        'remainder': RecordRefusal(R6, older, field='paid_advances', owner_id=owner, reason=REMAINDER),
    }[case]
    session = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [])),
                              scalar=AsyncMock(return_value='Bernd' if case == 'rounding' else '2'))
    years = repo.WegPaymentYearRepository(session, UUID(int=4))
    years.statements = AsyncMock(return_value=[])
    monkeypatch.setattr(repo, 'build_payment_record', Mock(side_effect=failure))
    monkeypatch.setattr(repo.ReserveLedgerRepository, 'correction_draft_id', AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc:
        await years.payment_record(UUID(int=5), start, end, previous=None, unit_owners={}, plan_soll={},
                                   scope_id=None, mandate_id=None, run_id=None, engine='m4.20.0')
    detail = exc.value.detail
    assert exc.value.status_code == 422 and detail['code'] == code
    if case == 'rounding':
        assert 'Bernd' in detail['message'] and 'Rundungsbetrag' in detail['message']
    elif case == 'planned':
        assert 'Einheit 2' in detail['message'] and '01.01.2026' in detail['message']
    else:
        assert detail['owner_profile_id'] == str(owner) and detail['previous_period_end'] == end.isoformat()
