"""Golden tests for the M4 WEG engine -- hand-computed Soll results, exact cents.

m4-weg-abrechnung.md section 9.1. Each test asserts NOT only end totals but the
individual per-owner line amounts, key bases, subtotals, the Abrechnungsspitze
and the reserve development against the hand computation, so a compensating
double error cannot slip through (same discipline as the M3 Golden tests).

2025 is a non-leap year (365 days): Jan-Jun = 181 days, Jul-Dec = 184.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from app.engine.canonical import canonical_sha256
from app.engine.snapshot import build_weg_snapshot_payload
from app.engine.types import (
    OwnerAdvanceInput,
    OwnerPeriodInput,
    PropertyInput,
    ReserveInput,
    UnitInput,
    UnitPlanInput,
    WegSettlementInput,
    WegCostPositionInput,
)
from app.engine import weg as weg_engine
from app.engine.weg import WegValidationError
from tests.engine.weg_support import compute_with_unit_plan as compute_weg_jahresabrechnung, with_unit_plan

pytestmark = pytest.mark.no_db

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def _owner_result(result, owner_id):
    return next(o for o in result.owners if o.owner_profile_id == owner_id)


def _cost_line(owner_result, category_code):
    return next(
        ln for ln in owner_result.cost_lines if ln.category_code == category_code
    )


@pytest.mark.parametrize('cost,plan,paid,spitze,balance,payment', [
    ('6400.00', '7200.00', '6600.00', '-800.00', '600.00', '-200.00'),
    ('8000.00', '7200.00', '7500.00', '800.00', '-300.00', '500.00'),
    ('6400.00', '7200.00', '7200.00', '-800.00', '0.00', '-800.00'),
    ('6400.01', '7200.02', '6600.03', '-800.01', '599.99', '-200.02'),
])
def test_owner_payment_amount_keeps_the_resolved_spitze(cost, plan, paid, spitze, balance, payment):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, units=(inp.units[0],), owner_periods=(inp.owner_periods[0],),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal(cost)),),
        plan_advances=(OwnerAdvanceInput(_U(21), Decimal(plan)),),
        paid_advances=(OwnerAdvanceInput(_U(21), Decimal(paid)),))
    result = compute_weg_jahresabrechnung(inp)
    owner = result.owners[0]
    assert owner.abrechnungsspitze == Decimal(spitze)
    assert owner.account_balance == Decimal(balance)
    assert owner.payment_amount == Decimal(payment)
    saved = build_weg_snapshot_payload(inp, result)['result']['owners'][0]
    assert {key: saved[key] for key in ('plan_soll', 'paid', 'account_balance', 'payment_amount')} == {
        'plan_soll': plan, 'paid': paid, 'account_balance': balance, 'payment_amount': payment}


@pytest.mark.parametrize('plan,paid,plan_rounded,paid_rounded,spitze,balance,payment', [
    # 7200.125 -> 7200.13 and 6600.125 -> 6600.13 (half-even: .12). Spitze 6400.00 - 7200.13 = -800.13,
    # account balance 7200.13 - 6600.13 = 600.00, payment -800.13 + 600.00 = -200.13.
    ('7200.125', '6600.125', '7200.13', '6600.13', '-800.13', '600.00', '-200.13'),
    # A net refund: paid -0.125 -> -0.13 (the tie goes to the larger magnitude). Balance 7200.13 + 0.13 = 7200.26,
    # payment -800.13 + 7200.26 = 6400.13: the 6400.00 of costs and the 0.13 refunded.
    ('7200.125', '-0.125', '7200.13', '-0.13', '-800.13', '7200.26', '6400.13'),
])
def test_owner_figures_round_half_cents_commercially(plan, paid, plan_rounded, paid_rounded, spitze, balance, payment):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, units=(inp.units[0],), owner_periods=(inp.owner_periods[0],),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('6400.00')),),
        plan_advances=(OwnerAdvanceInput(_U(21), Decimal(plan)),),
        paid_advances=(OwnerAdvanceInput(_U(21), Decimal(paid)),))
    owner = compute_weg_jahresabrechnung(inp).owners[0]
    assert owner.abrechnungsspitze == Decimal(spitze)
    assert owner.account_balance == Decimal(balance)
    assert owner.payment_amount == Decimal(payment)
    assert owner.paid_advances == Decimal(paid_rounded)
    assert owner.account_balance == Decimal(plan_rounded) - owner.paid_advances
    assert owner.payment_amount == owner.abrechnungsspitze + owner.account_balance + owner.levy_balance


@pytest.mark.parametrize('reserve,shares,advances', [
    ('6000.00', ('3600.00', '2400.00'), ('7800.00', '5200.00')),
    ('6000.01', ('3600.01', '2400.00'), ('7800.01', '5200.00')),
])
def test_planned_reserve_is_owner_soll_without_becoming_cost(reserve, shares, advances):
    from app.engine.rounding import distribute_amount

    inp = TestGolden2Abrechnungsspitze()._scenario()
    expected = distribute_amount(Decimal(reserve), [Decimal('600'), Decimal('400')])
    assert expected == [Decimal(amount) for amount in shares]
    inp = replace(inp,
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('7000.00')),),
        plan_advances=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(amount)) for i, amount in enumerate(advances)),
        plan_reserve=tuple(OwnerAdvanceInput(_U(21 + i), amount) for i, amount in enumerate(expected)))
    result = compute_weg_jahresabrechnung(inp)
    assert result.cost_total == Decimal('7000.00')
    assert sum((o.plan_reserve_soll for o in result.owners), Decimal('0.00')) == Decimal(reserve)
    for owner, cost, share in zip(result.owners, ('4200.00', '2800.00'), shares):
        assert owner.owner_cost_total == Decimal(cost)
        assert owner.plan_reserve_soll == Decimal(share)
        assert owner.abrechnungsspitze == Decimal('0.00')
    assert result.abrechnungsspitze_total == Decimal('0.00')
    saved = build_weg_snapshot_payload(inp, result)['result']['owners']
    assert [o['plan_reserve_soll'] for o in saved] == list(shares)


def test_owner_of_a_unit_with_only_planned_reserve_has_a_billed_result():
    # No costs, no Hausgeld Soll: unit 2 has only a planned reserve of 123.45. Its Spitze is that reserve
    # and goes to the owner of the unit; the other unit has nothing and nobody is billed for it (#899).
    inp = replace(TestGolden2Abrechnungsspitze()._scenario(), cost_positions=(), plan_advances=(),
        plan_units=(UnitPlanInput(_U(12), Decimal('0.00'), Decimal('123.45')),))
    result = compute_weg_jahresabrechnung(inp)
    assert [o.owner_profile_id for o in result.owners] == [_U(22)]
    owner = _owner_result(result, _U(22))
    assert owner.owner_cost_total == Decimal('0.00')
    assert owner.plan_reserve_soll == owner.abrechnungsspitze == Decimal('123.45')
    assert owner.reserve_notice is None


def test_equal_mea_keeps_canonical_reserve_cents_and_exact_aggregate_spitze():
    # The frozen plan has no per-owner planned cost share: #401 decision 2(a).
    inp = TestGolden2Abrechnungsspitze()._scenario()
    advances = ('66.67', '66.67', '66.66')
    reserves = ('33.34', '33.33', '33.33')
    inp = replace(inp,
        units=tuple(replace(inp.units[0], id=_U(11 + i), number=str(i + 1), mea=Decimal('1')) for i in range(3)),
        owner_periods=tuple(replace(inp.owner_periods[0], unit_id=_U(11 + i), owner_profile_id=_U(21 + i)) for i in range(3)),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('100.00')),),
        plan_advances=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(amount)) for i, amount in enumerate(advances)),
        plan_reserve=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(amount)) for i, amount in enumerate(reserves)))
    result = compute_weg_jahresabrechnung(inp)
    assert [o.owner_cost_total for o in result.owners] == list(map(Decimal, reserves))
    assert [o.plan_advance for o in result.owners] == list(map(Decimal, advances))
    assert [o.plan_reserve_soll for o in result.owners] == list(map(Decimal, reserves))
    assert [o.abrechnungsspitze for o in result.owners] == list(map(Decimal, ('0.01', '-0.01', '0.00')))
    assert all(abs(o.abrechnungsspitze) <= Decimal('0.01') for o in result.owners)
    assert result.abrechnungsspitze_total == Decimal('0.00')


def _spitze_from_the_frozen_payload(payload):
    """Every unit's Abrechnungsspitze from the frozen payload alone, without the economic plan (#449, #899).

    The unit's cost total is the result block's; the Soll positions (planned reserve, Hausgeld, levies)
    are read from `inputs`, never from the result's own copy of them.
    """
    inputs = payload['inputs']
    plan = {row['unit_id']: row for row in inputs['plan_units']}
    levy = {}
    for row in inputs.get('special_levies', []):
        levy[row['unit_id']] = levy.get(row['unit_id'], Decimal('0.00')) + Decimal(row['amount'])
    return {u['unit_id']: Decimal(u['cost_total'])
            + Decimal(plan.get(u['unit_id'], {}).get('plan_reserve_total', '0.00'))
            - Decimal(plan.get(u['unit_id'], {}).get('plan_advance_total', '0.00'))
            - levy.get(u['unit_id'], Decimal('0.00'))
            for u in payload['result']['units']}


def _check_the_frozen_spitze(inp, expected_units, expected_owners, total):
    """The engine, the payload's result block and the recomputation from `inputs` agree with the hand figures.

    `expected_units` is every unit's Spitze, `expected_owners` what each owner receives of them.
    """
    inp = with_unit_plan(inp)
    result = compute_weg_jahresabrechnung(inp)
    payload = build_weg_snapshot_payload(inp, result)
    units = {str(unit): Decimal(spitze) for unit, spitze in expected_units.items()}
    owners = {str(owner): Decimal(spitze) for owner, spitze in expected_owners.items()}
    assert {u['unit_id']: Decimal(u['abrechnungsspitze']) for u in payload['result']['units']} == units
    assert _spitze_from_the_frozen_payload(payload) == units
    # Every unit's Spitze is handed out to the cent, and an owner's Spitze is what the owner receives.
    for unit in payload['result']['units']:
        assert sum((Decimal(r['amount']) for r in unit['recipients']), Decimal('0.00')) == Decimal(unit['abrechnungsspitze'])
    assert {o['owner_profile_id']: Decimal(o['abrechnungsspitze']) for o in payload['result']['owners']} == owners
    # The result's planned reserve Soll adds up to the frozen input, unit by unit.
    assert sum((Decimal(o['plan_reserve_soll']) for o in payload['result']['owners']), Decimal('0.00')) == sum(
        (Decimal(row['plan_reserve_total']) for row in payload['inputs']['plan_units']), Decimal('0.00'))
    # No drift: Σ Spitzen = costs + Σ planned reserve - Σ Hausgeld Soll, read from the inputs.
    frozen = payload['inputs']
    assert sum(units.values(), Decimal('0.00')) == sum(owners.values(), Decimal('0.00')) == Decimal(total) == (
        Decimal(payload['result']['cost_total'])
        + sum((Decimal(r['plan_reserve_total']) for r in frozen['plan_units']), Decimal('0.00'))
        - sum((Decimal(r['plan_advance_total']) for r in frozen['plan_units']), Decimal('0.00')))
    assert payload['result']['abrechnungsspitze_total'] == total


def test_the_frozen_inputs_rebuild_every_units_spitze_without_the_plan():
    # Costs 7,000.00 by MEA 600 / 400: 4,200.00 / 2,800.00. The planned reserve 6,000.00 by the same
    # MEA: 3,600.00 / 2,400.00. Hausgeld Soll 4,000.00 / 3,000.00.
    # Unit 1: 4,200.00 + 3,600.00 - 4,000.00 = 3,800.00; unit 2: 2,800.00 + 2,400.00 - 3,000.00 = 2,200.00;
    # Σ = 7,000.00 + 6,000.00 - 7,000.00 = 6,000.00. One owner each: the owners receive the same.
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp,
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('7000.00')),),
        plan_advances=(OwnerAdvanceInput(_U(21), Decimal('4000.00')), OwnerAdvanceInput(_U(22), Decimal('3000.00'))),
        plan_reserve=(OwnerAdvanceInput(_U(21), Decimal('3600.00')), OwnerAdvanceInput(_U(22), Decimal('2400.00'))))
    _check_the_frozen_spitze(inp, {_U(11): '3800.00', _U(12): '2200.00'}, {_U(21): '3800.00', _U(22): '2200.00'}, '6000.00')
    payload = build_weg_snapshot_payload(with_unit_plan(inp), compute_weg_jahresabrechnung(inp))
    assert payload['inputs']['plan_units'] == [
        {'unit_id': str(_U(11)), 'plan_advance_total': '4000.00', 'plan_reserve_total': '3600.00'},
        {'unit_id': str(_U(12)), 'plan_advance_total': '3000.00', 'plan_reserve_total': '2400.00'}]


@pytest.mark.parametrize('reserve,advance,spitze,total', [
    # Anna owns 01.01.-30.06., Carla from 01.07.; costs 3,650.00, planned reserve 1,200.00 + 1,500.00 and
    # Hausgeld Soll 1,800.00 + 1,800.00 belong to the unit: 3,650.00 + 2,700.00 - 3,600.00 = 2,750.00.
    # Carla owns the unit on 31.12., so the whole Spitze is hers and Anna has none.
    (('1200.00', '1500.00'), ('1800.00', '1800.00'), '2750.00', '2750.00'),
    # Credits: 3,650.00 + 300.00 - 4,900.00 = -950.00, all Carla's.
    (('200.00', '100.00'), ('2500.00', '2400.00'), '-950.00', '-950.00'),
    # Cents: 3,650.00 + 666.67 - 3,600.00 = 716.67, all Carla's.
    (('333.33', '333.34'), ('1800.00', '1800.00'), '716.67', '716.67'),
])
def test_the_frozen_inputs_rebuild_the_spitze_of_an_owner_change_inside_the_year(reserve, advance, spitze, total):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, units=(inp.units[0],), owner_periods=(
        replace(inp.owner_periods[0], valid_to=date(2025, 6, 30)),
        replace(inp.owner_periods[0], owner_profile_id=_U(22), valid_from=date(2025, 7, 1))),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('3650.00')),),
        plan_advances=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(a)) for i, a in enumerate(advance)),
        plan_reserve=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(r)) for i, r in enumerate(reserve)))
    _check_the_frozen_spitze(inp, {_U(11): spitze}, {_U(21): '0.00', _U(22): spitze}, total)


@pytest.mark.parametrize('reserve,advance,units,spitze,total', [
    # One unit, costs 1,000.00 shared 50 / 50 by Bernd and Carla next to Anna: 500.00 / 500.00 by unit.
    # Unit 1: 500.00 + 100.00 - 400.00 = 200.00 (Anna). Unit 2: 500.00 + 100.00 - 400.00 = 200.00, half each:
    # Bernd and Carla 100.00 each; Σ = 1,000.00 + 200.00 - 800.00 = 400.00.
    (('100.00', '50.00', '50.00'), ('400.00', '200.00', '200.00'), ('200.00', '200.00'),
     ('200.00', '100.00', '100.00'), '400.00'),
    # Credits and a cent: unit 1: 500.00 + 100.01 - 700.00 = -99.99; unit 2: 500.00 + 50.00 - 600.00 = -50.00,
    # half each: -25.00; Σ = 1,000.00 + 150.01 - 1,300.00 = -149.99.
    (('100.01', '25.00', '25.00'), ('700.00', '300.00', '300.00'), ('-99.99', '-50.00'),
     ('-99.99', '-25.00', '-25.00'), '-149.99'),
])
def test_the_frozen_inputs_rebuild_the_spitze_of_every_co_owner(reserve, advance, units, spitze, total):
    inp = _co_owner_scenario([_whole_year(_U(22), '50'), _whole_year(_U(23), '50')])
    assert _owner_costs(compute_weg_jahresabrechnung(inp), _U(21), _U(22), _U(23)) == (
        Decimal('500.00'), Decimal('250.00'), Decimal('250.00'))
    # Unit 2 has two owners: its Soll is stated for the unit.
    inp = replace(inp,
        plan_advances=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(a)) for i, a in enumerate(advance)),
        plan_reserve=tuple(OwnerAdvanceInput(_U(21 + i), Decimal(r)) for i, r in enumerate(reserve)),
        plan_units=(
            UnitPlanInput(_U(11), Decimal(advance[0]), Decimal(reserve[0])),
            UnitPlanInput(_U(12), Decimal(advance[1]) + Decimal(advance[2]), Decimal(reserve[1]) + Decimal(reserve[2]))))
    _check_the_frozen_spitze(inp, dict(zip((_U(11), _U(12)), units)), dict(zip((_U(21), _U(22), _U(23)), spitze)), total)


def test_the_snapshot_freezes_the_planned_reserve_input_in_owner_order_and_hashes_it_stably():
    inp = replace(TestGolden2Abrechnungsspitze()._scenario(),
        plan_reserve=(OwnerAdvanceInput(_U(22), Decimal('2400.00')), OwnerAdvanceInput(_U(21), Decimal('3600.00'))))
    payload = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
    assert payload['inputs']['plan_reserve'] == [
        {'owner_profile_id': str(_U(21)), 'plan_reserve_total': '3600.00'},
        {'owner_profile_id': str(_U(22)), 'plan_reserve_total': '2400.00'}]
    # The key sits beside plan_advances and is hashed with it: the same input twice, or in another
    # order, gives the same digest; another amount gives another one.
    again = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
    swapped = replace(inp, plan_reserve=tuple(reversed(inp.plan_reserve)))
    assert canonical_sha256(again) == canonical_sha256(payload)
    assert canonical_sha256(build_weg_snapshot_payload(swapped, compute_weg_jahresabrechnung(swapped))) == \
        canonical_sha256(payload)
    changed = replace(inp, plan_reserve=(inp.plan_reserve[0], OwnerAdvanceInput(_U(21), Decimal('3600.01'))))
    assert canonical_sha256(build_weg_snapshot_payload(changed, compute_weg_jahresabrechnung(changed))) != \
        canonical_sha256(payload)


def test_the_snapshot_freezes_the_previous_period_of_a_year_counted_by_the_assigned_month_only_when_there_is_one():
    # #907, engine m4.16.0: the key joins the payload of a statement that follows a year counted by the assigned month,
    # whether or not a payment was carried over, so the digest of every other statement is what it was; with it,
    # nothing else of the inputs moves.
    inp = TestGolden2Abrechnungsspitze()._scenario()
    plain = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
    assert 'payment_transition' not in plain['inputs']
    carried = replace(inp, previous_period=(date(2024, 1, 1), date(2024, 12, 31)))
    payload = build_weg_snapshot_payload(carried, compute_weg_jahresabrechnung(carried))
    assert payload['inputs']['payment_transition'] == {'previous_period': {'start': '2024-01-01', 'end': '2024-12-31'}}
    assert {key: value for key, value in payload['inputs'].items() if key != 'payment_transition'} == plain['inputs']
    assert canonical_sha256(payload) != canonical_sha256(plain)


def test_the_snapshot_writes_the_engine_inputs_entries_and_an_empty_input_as_an_empty_list():
    # This pins the writer only: one entry per entry of the engine input it is given, and `[]` for an
    # empty input. Which owners have an entry (none for an owner without planned reserve, none at all
    # for a plan without reserve) is decided where the service builds the input, and is pinned on the
    # database path by `test_a_settlement_freezes_no_planned_reserve_entry_for_an_owner_without_planned_reserve`
    # and `test_planned_reserve_sums_the_ledger_planned_rows_per_owner` in test_m4_weg.py.
    inp = replace(TestGolden2Abrechnungsspitze()._scenario(),
        plan_reserve=(OwnerAdvanceInput(_U(21), Decimal('3600.00')),))
    payload = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
    assert [row['owner_profile_id'] for row in payload['inputs']['plan_reserve']] == [str(_U(21))]
    assert next(o for o in payload['result']['owners'] if o['owner_profile_id'] == str(_U(22)))[
        'plan_reserve_soll'] == '0.00'
    # A known empty list (the engine froze the input and the plan had no reserve) differs from an
    # absent key, which is what a payload of an older engine looks like.
    none = replace(inp, plan_reserve=())
    assert build_weg_snapshot_payload(none, compute_weg_jahresabrechnung(none))['inputs']['plan_reserve'] == []


def test_owner_change_never_transfers_payments_to_the_successor():
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, units=(inp.units[0],), owner_periods=(
        replace(inp.owner_periods[0], valid_to=date(2025, 6, 30)),
        replace(inp.owner_periods[0], owner_profile_id=_U(22), valid_from=date(2025, 7, 1)),),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('3650.00')),),
        plan_advances=(OwnerAdvanceInput(_U(21), Decimal('1800.00')), OwnerAdvanceInput(_U(22), Decimal('1800.00'))),
        paid_advances=(OwnerAdvanceInput(_U(21), Decimal('1600.00')), OwnerAdvanceInput(_U(22), Decimal('1900.00'))))
    old, new = compute_weg_jahresabrechnung(inp).owners
    # The unit's Spitze is 3,650.00 - 3,600.00 = 50.00 and belongs to Carla, the owner on 31.12. (#899); what each
    # paid stays with the payer: Anna 1,800.00 - 1,600.00 = 200.00 behind, Carla 100.00 ahead.
    assert (old.abrechnungsspitze, old.account_balance, old.payment_amount) == (Decimal('0'), Decimal('200'), Decimal('200'))
    assert (new.abrechnungsspitze, new.account_balance, new.payment_amount) == (Decimal('50'), Decimal('-100'), Decimal('-50'))


def test_payment_only_owner_keeps_credit_without_changing_original_owners():
    # An owner outside the period's owners who paid (say a seller of the year before) is listed with the
    # payment alone: no costs, no Soll, no share of any unit's Spitze.
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, paid_advances=(OwnerAdvanceInput(_U(21), Decimal('5000.00')), OwnerAdvanceInput(_U(22), Decimal('4000.00'))))
    original = compute_weg_jahresabrechnung(inp)
    inp = replace(inp, paid_advances=(*inp.paid_advances, OwnerAdvanceInput(_U(23), Decimal('1900.00'))))
    result = compute_weg_jahresabrechnung(inp)
    payer = next((o for o in result.owners if o.owner_profile_id == _U(23)), None)
    assert payer is not None, 'An owner with only booked payments must have a result'
    assert (payer.owner_cost_total, payer.plan_advance, payer.abrechnungsspitze) == (Decimal('0.00'),) * 3
    assert (payer.paid_advances, payer.account_balance, payer.payment_amount) == (Decimal('1900.00'), Decimal('-1900.00'), Decimal('-1900.00'))
    assert payer.reserve_notice is None
    assert tuple(o for o in result.owners if o.owner_profile_id != _U(23)) == original.owners
    assert result.abrechnungsspitze_total == original.abrechnungsspitze_total
    saved = build_weg_snapshot_payload(with_unit_plan(inp), result)['result']['owners']
    assert next(o['payment_amount'] for o in saved if o['owner_profile_id'] == str(_U(23))) == '-1900.00'


def test_a_buyer_without_a_cost_of_his_months_receives_the_whole_spitze_of_the_unit():
    # Unit 2 (400 of 1,000 MEA): Berta until 30.06., Clara from 01.07.; every cost belongs to January through
    # June (cost 10,666.67, unit 2: 4,266.67). Hausgeld Soll of the unit 4,800.00 (Berta 2,400.00, Clara 2,400.00).
    # The unit's Spitze 4,266.67 - 4,800.00 = -533.33 is Clara's, who owns it on 31.12.; Berta has none (#899).
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp,
        owner_periods=(inp.owner_periods[0], replace(inp.owner_periods[1], valid_to=date(2025, 6, 30)),
            replace(inp.owner_periods[1], owner_profile_id=_U(23), valid_from=date(2025, 7, 1))),
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('10666.67'), service_period_to=date(2025, 6, 30)),),
        plan_advances=(OwnerAdvanceInput(_U(21), Decimal('7200.00')), OwnerAdvanceInput(_U(22), Decimal('2400.00')),
                       OwnerAdvanceInput(_U(23), Decimal('2400.00'))),
        plan_units=(UnitPlanInput(_U(11), Decimal('7200.00')), UnitPlanInput(_U(12), Decimal('4800.00'))))
    result = compute_weg_jahresabrechnung(inp)
    anna, berta, clara = (_owner_result(result, _U(21 + i)) for i in range(3))
    assert (anna.owner_cost_total, anna.abrechnungsspitze) == (Decimal('6400.00'), Decimal('-800.00'))
    assert (berta.owner_cost_total, berta.plan_advance, berta.abrechnungsspitze) == (Decimal('0.00'), Decimal('2400.00'), Decimal('0.00'))
    assert (clara.owner_cost_total, clara.plan_advance, clara.abrechnungsspitze) == (
        Decimal('4266.67'), Decimal('2400.00'), Decimal('-533.33'))
    assert result.abrechnungsspitze_total == Decimal('-1333.33')


@pytest.mark.parametrize('funded, expected', [
    ('0.00', ('4200.00', '2800.00')),
    ('400.00', ('3960.00', '2640.00')),
    ('1000.00', ('3600.00', '2400.00')),
])
def test_reserve_financing_is_deducted_before_owner_distribution(funded, expected):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    ordinary = replace(inp.cost_positions[0], gross_amount=Decimal('6000.00'))
    repair = replace(ordinary, cost_entry_id=_U(51), category_code='REPARATUR',
                     gross_amount=Decimal('1000.00'), reserve_funded_amount=Decimal(funded))
    inp = replace(inp, cost_positions=(ordinary, repair),
                  reserve=ReserveInput(opening_balance=Decimal('5000.00'),
                                       withdrawals_total=Decimal(funded)))
    result = compute_weg_jahresabrechnung(inp)
    assert result.cost_total == Decimal('7000.00') - Decimal(funded)
    for owner_id, total in zip((_U(21), _U(22)), expected):
        owner = _owner_result(result, owner_id)
        assert owner.owner_cost_total == Decimal(total)
        assert owner.subtotal_umlagefaehig == Decimal(total)
        assert owner.abrechnungsspitze == Decimal(total) - next(
            a.plan_advance_total for a in inp.plan_advances if a.owner_profile_id == owner_id)
        assert _cost_line(owner, 'REPARATUR').total_amount == Decimal('1000.00') - Decimal(funded)
    assert result.reserve.closing_balance == Decimal('5000.00') - Decimal(funded)
    payload = build_weg_snapshot_payload(inp, result)
    position = next(p for p in payload['inputs']['cost_positions'] if p['category_code'] == 'REPARATUR')
    assert position['gross_amount'] == '1000.00'
    assert position.get('reserve_funded_amount', '0.00') == funded
    assert ('reserve_funded_amount' in position) is (Decimal(funded) != 0)


@pytest.mark.parametrize('key', ['MANUELLER_BETRAG', 'EXTERNE_ABRECHNUNG'])
def test_financing_preserves_direct_owner_weights(key):
    from app.engine.types import ExternalAmountInput, ManualAmountInput
    inp = TestGolden2Abrechnungsspitze()._scenario()
    pos = replace(inp.cost_positions[0], gross_amount=Decimal('1000.00'),
        owner_distribution_key=key, reserve_funded_amount=Decimal('400.00'),
        manual_amounts=tuple(ManualAmountInput(unit_id=unit.id, amount=Decimal(amount))
                            for unit, amount in zip(inp.units, ('700.00', '300.00'))),
        external_amounts=tuple(ExternalAmountInput(unit_id=unit.id, tenant_amount=Decimal(amount))
                              for unit, amount in zip(inp.units, ('700.00', '300.00'))))
    result = compute_weg_jahresabrechnung(replace(inp, cost_positions=(pos,)))
    assert _owner_result(result, _U(21)).owner_cost_total == Decimal('420.00')
    assert _owner_result(result, _U(22)).owner_cost_total == Decimal('180.00')
    assert result.cost_total == Decimal('600.00')


@pytest.mark.parametrize('funded', ['-0.01', '10000.01'])
def test_invalid_financing_cannot_create_a_negative_owner_cost(funded):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    pos = replace(inp.cost_positions[0], reserve_funded_amount=Decimal(funded))
    refusal = ('Die Finanzierung der Kostenposition „Bewirtschaftung“ aus der Rücklage ist ungültig. '
               'Bitte prüfen Sie das Rücklagenbuch und den Verteilerschlüssel für die Eigentümer.')
    with pytest.raises(WegValidationError, match=re.escape(refusal)):
        compute_weg_jahresabrechnung(replace(inp, cost_positions=(pos,)))


# ===========================================================================
# Golden 1: trivial MEA distribution (m4 section 9.1 #1)
#   3 units MEA 500/300/200 (of 1000); Verwalterkosten 3000.00 NICHT_UMLAGEFAEHIG
#   MEA, full year, no change. Soll: 1500/900/600.
# ===========================================================================
class TestGolden1MeaTrivial:
    def _scenario(self):
        u1, u2, u3 = _U(11), _U(12), _U(13)
        o1, o2, o3 = _U(21), _U(22), _U(23)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("500")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("300")),
            UnitInput(id=u3, number="3", usage_type="WOHNUNG", mea=Decimal("200")),
        )
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
            OwnerPeriodInput(unit_id=u2, owner_profile_id=o2, valid_from=date(2000, 1, 1), valid_to=None),
            OwnerPeriodInput(unit_id=u3, owner_profile_id=o3, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="WEG_VERWALTERKOSTEN",
                label="Verwalterkosten",
                gross_amount=Decimal("3000.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                owner_distribution_key="MEA",
                cost_group="NICHT_UMLAGEFAEHIG",
            ),
        )
        # No plan advances -> Spitze = owner_cost_total - 0.
        return WegSettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG Haus", management_type="WEG"),
            units=units,
            owner_periods=owners,
            cost_positions=pos,
            plan_advances=(),
        )

    def test_mea_shares(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        o1 = _owner_result(r, _U(21))
        o2 = _owner_result(r, _U(22))
        o3 = _owner_result(r, _U(23))
        # 3000 * 500/1000 = 1500 ; * 300/1000 = 900 ; * 200/1000 = 600
        assert _cost_line(o1, "WEG_VERWALTERKOSTEN").amount == Decimal("1500.00")
        assert _cost_line(o2, "WEG_VERWALTERKOSTEN").amount == Decimal("900.00")
        assert _cost_line(o3, "WEG_VERWALTERKOSTEN").amount == Decimal("600.00")
        # Key base recorded (numerator/denominator).
        ln = _cost_line(o1, "WEG_VERWALTERKOSTEN")
        assert ln.distribution_base_share == Decimal("500")
        assert ln.distribution_base_total == Decimal("1000")
        assert ln.total_amount == Decimal("3000.00")
        # NICHT_UMLAGEFAEHIG subtotal carries it; umlagefaehig + reserve = 0.
        assert o1.subtotal_nicht_umlagefaehig == Decimal("1500.00")
        assert o1.subtotal_umlagefaehig == Decimal("0.00")
        assert o1.subtotal_reserve == Decimal("0.00")
        # OWNER_COST_TOTAL = umlagefaehig + nicht (no reserve).
        assert o1.owner_cost_total == Decimal("1500.00")

    def test_sum_equals_total(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        s = sum((o.owner_cost_total for o in r.owners), Decimal("0.00"))
        assert s == Decimal("3000.00")
        assert r.cost_total == Decimal("3000.00")


# ===========================================================================
# Golden 2: Abrechnungsspitze (m4 section 9.1 #2) -- THE core
#   2 units MEA 600/400; Ist gesamt 10.000,00 (MEA -> 6000/4000);
#   plan Soll-Vorschuesse 5500/4200.
#   Spitze A = 6000 - 5500 = +500.00 (Nachschuss); B = 4000 - 4200 = -200.00.
# ===========================================================================
class TestGolden2Abrechnungsspitze:
    def _scenario(self):
        u1, u2 = _U(11), _U(12)
        oa, ob = _U(21), _U(22)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("600")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("400")),
        )
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=oa, valid_from=date(2000, 1, 1), valid_to=None),
            OwnerPeriodInput(unit_id=u2, owner_profile_id=ob, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="HEIZUNG",
                label="Bewirtschaftung",
                gross_amount=Decimal("10000.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                owner_distribution_key="MEA",
                cost_group="UMLAGEFAEHIG",
            ),
        )
        plan = (
            OwnerAdvanceInput(owner_profile_id=oa, plan_advance_total=Decimal("5500.00")),
            OwnerAdvanceInput(owner_profile_id=ob, plan_advance_total=Decimal("4200.00")),
        )
        return WegSettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG Haus", management_type="WEG"),
            units=units,
            owner_periods=owners,
            cost_positions=pos,
            plan_advances=plan,
        )

    def test_spitze_exact(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        oa = _owner_result(r, _U(21))
        ob = _owner_result(r, _U(22))
        assert oa.owner_cost_total == Decimal("6000.00")
        assert ob.owner_cost_total == Decimal("4000.00")
        assert oa.plan_advance == Decimal("5500.00")
        assert ob.plan_advance == Decimal("4200.00")
        # The beschlussrelevante Spitze = Ist - Soll (NOT Ist - gezahlt).
        assert oa.abrechnungsspitze == Decimal("500.00")  # Nachschuss
        assert ob.abrechnungsspitze == Decimal("-200.00")  # Guthaben

    def test_spitze_total_no_drift(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        # Σ Spitzen == Σ Ist - Σ Soll = 10000 - 9700 = 300.
        assert r.cost_total == Decimal("10000.00")
        assert r.plan_advances_total == Decimal("9700.00")
        assert r.abrechnungsspitze_total == Decimal("300.00")
        s = sum((o.abrechnungsspitze for o in r.owners), Decimal("0.00"))
        assert s == Decimal("300.00")

    def test_paid_advances_kept_separate_from_spitze(self):
        # A säumiger owner (paid less than Soll) must NOT change the Spitze.
        inp = self._scenario()
        inp = WegSettlementInput(
            period_start=inp.period_start,
            period_end=inp.period_end,
            property=inp.property,
            units=inp.units,
            owner_periods=inp.owner_periods,
            cost_positions=inp.cost_positions,
            plan_advances=inp.plan_advances,
            paid_advances=(
                OwnerAdvanceInput(owner_profile_id=_U(21), plan_advance_total=Decimal("0.00")),
                OwnerAdvanceInput(owner_profile_id=_U(22), plan_advance_total=Decimal("4200.00")),
            ),
        )
        r = compute_weg_jahresabrechnung(inp)
        oa = _owner_result(r, _U(21))
        # Spitze unchanged (Ist - Soll), paid only nachrichtlich.
        assert oa.abrechnungsspitze == Decimal("500.00")
        assert oa.paid_advances == Decimal("0.00")


# ===========================================================================
# Golden 3: Trennung umlagefaehig / nicht / Ruecklage (m4 section 9.1 #3)
#   1 unit (MEA 1000, sole owner) so the split is unambiguous.
#   Gartenpflege 1000 UMLAGEFAEHIG; Verwalter 500 NICHT_UMLAGEFAEHIG;
#   Erhaltungsruecklage-Zufuehrung 2000 reserve_relevant.
#   Soll: subtotal_uml=1000, subtotal_nicht=500, subtotal_reserve=2000,
#         OWNER_COST_TOTAL = 1500 (reserve NOT included).
# ===========================================================================
class TestGolden3ThreeSpheres:
    def _scenario(self):
        u1 = _U(11)
        o1 = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(91), category_code="GARTENPFLEGE",
                label="Gartenpflege", gross_amount=Decimal("1000.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
            WegCostPositionInput(
                cost_entry_id=_U(51), category_id=_U(92), category_code="WEG_VERWALTERKOSTEN",
                label="Verwalter", gross_amount=Decimal("500.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="NICHT_UMLAGEFAEHIG",
            ),
            WegCostPositionInput(
                cost_entry_id=_U(52), category_id=_U(93), category_code="ERHALTUNGSRUECKLAGE",
                label="Zufuehrung Ruecklage", gross_amount=Decimal("2000.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="NICHT_UMLAGEFAEHIG",
                reserve_relevant=True,
            ),
        )
        return WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos,
            plan_advances=(OwnerAdvanceInput(owner_profile_id=o1, plan_advance_total=Decimal("1400.00")),),
        )

    def test_three_subtotals(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        o1 = _owner_result(r, _U(21))
        assert o1.subtotal_umlagefaehig == Decimal("1000.00")
        assert o1.subtotal_nicht_umlagefaehig == Decimal("500.00")
        assert o1.subtotal_reserve == Decimal("2000.00")

    def test_reserve_not_in_owner_cost_total_or_spitze(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        o1 = _owner_result(r, _U(21))
        # OWNER_COST_TOTAL = 1000 + 500 = 1500 (reserve 2000 NOT counted).
        assert o1.owner_cost_total == Decimal("1500.00")
        # Spitze = 1500 - 1400 = 100 (reserve must not push this to 2100).
        assert o1.abrechnungsspitze == Decimal("100.00")
        # The reserve contribution line is RESERVE_CONTRIBUTION, not COST.
        res_line = _cost_line(o1, "ERHALTUNGSRUECKLAGE")
        assert res_line.line_type == "RESERVE_CONTRIBUTION"

    def test_cost_total_excludes_reserve(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        assert r.cost_total == Decimal("1500.00")
        assert r.reserve_contributions_total == Decimal("2000.00")


# ===========================================================================
# Golden 4: Reserve development (m4 section 9.1 #4)
#   opening 20000, contribution 6000 (a reserve cost position), withdrawal 8000
#   -> closing 18000. Invariant + escalation on inconsistency (the engine
#   DERIVES closing, so an inconsistent closing cannot be supplied; we instead
#   verify the development math and that a wrong opening/withdrawal is reflected).
# ===========================================================================
class TestGolden4ReserveDevelopment:
    def _scenario(self, opening, withdrawal, contribution):
        u1 = _U(11)
        o1 = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(52), category_id=_U(93), category_code="ERHALTUNGSRUECKLAGE",
                label="Zufuehrung", gross_amount=contribution,
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="NICHT_UMLAGEFAEHIG",
                reserve_relevant=True,
            ),
        )
        return WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
            reserve=ReserveInput(opening_balance=opening, withdrawals_total=withdrawal),
        )

    def test_development(self):
        r = compute_weg_jahresabrechnung(
            self._scenario(Decimal("20000.00"), Decimal("8000.00"), Decimal("6000.00"))
        )
        dev = r.reserve
        assert dev.opening_balance == Decimal("20000.00")
        assert dev.contributions_total == Decimal("6000.00")
        assert dev.withdrawals_total == Decimal("8000.00")
        # closing = 20000 + 6000 - 8000 = 18000.
        assert dev.closing_balance == Decimal("18000.00")

    def test_invariant_holds_for_random_like_values(self):
        r = compute_weg_jahresabrechnung(
            self._scenario(Decimal("1234.56"), Decimal("789.10"), Decimal("321.00"))
        )
        dev = r.reserve
        assert dev.closing_balance == (
            dev.opening_balance + dev.contributions_total - dev.withdrawals_total
        )

    @pytest.mark.parametrize("opening,withdrawal,opening_rounded,withdrawal_rounded,closing", [
        # 20000.125 -> 20000.13 (half-even: .12); closing 20000.13 + 6000.00 - 8000.00 = 18000.13.
        ("20000.125", "8000.00", "20000.13", "8000.00", "18000.13"),
        # 8000.125 -> 8000.13; closing 20000.00 + 6000.00 - 8000.13 = 17999.87.
        ("20000.00", "8000.125", "20000.00", "8000.13", "17999.87"),
        # A deficit: -20000.125 -> -20000.13 (the tie goes to the larger magnitude); closing -22000.13.
        ("-20000.125", "8000.00", "-20000.13", "8000.00", "-22000.13"),
    ])
    def test_half_cent_balances_round_commercially(self, opening, withdrawal, opening_rounded, withdrawal_rounded, closing):
        dev = compute_weg_jahresabrechnung(
            self._scenario(Decimal(opening), Decimal(withdrawal), Decimal("6000.00"))
        ).reserve
        assert (dev.opening_balance, dev.withdrawals_total, dev.closing_balance) == (
            Decimal(opening_rounded), Decimal(withdrawal_rounded), Decimal(closing))
        assert dev.closing_balance == dev.opening_balance + dev.contributions_total - dev.withdrawals_total


# ===========================================================================
# Golden 5: Eigentuemerwechsel unterjaehrig tagegenau (m4 section 9.1 #5)
#   Unit verkauft 30.06.->01.07. (2025); 1 MEA cost position full year.
#   Verkaeufer 181/365, Kaeufer 184/365 of the unit's share; Σ = unit share.
# ===========================================================================
class TestGolden5OwnerChangeKeyDate:
    def _scenario(self):
        # Two units MEA 500/500 of 1000. Cost 1000.00 -> each unit 500.00. Unit 1 changes
        # owner mid-year: the unit's costs are not split by days (#899), they belong to the
        # owner on the key date, 31.12.
        u1, u2 = _U(11), _U(12)
        seller, buyer, o2 = _U(21), _U(22), _U(23)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("500")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("500")),
        )
        owners = (
            # Seller owns unit 1 until 30.06 (inclusive, engine tag-inclusive).
            OwnerPeriodInput(unit_id=u1, owner_profile_id=seller, valid_from=date(2000, 1, 1), valid_to=date(2025, 6, 30)),
            # Buyer owns unit 1 from 01.07 onward.
            OwnerPeriodInput(unit_id=u1, owner_profile_id=buyer, valid_from=date(2025, 7, 1), valid_to=None),
            OwnerPeriodInput(unit_id=u2, owner_profile_id=o2, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
                label="Grundsteuer", gross_amount=Decimal("1000.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        return WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )

    def test_the_unit_belongs_to_the_buyer_on_the_key_date(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        buyer = _owner_result(r, _U(22))
        o2 = _owner_result(r, _U(23))
        # Unit 1 share = 1000 * 500/1000 = 500.00, all of it the buyer's (before #899: seller 247.95,
        # buyer 252.05 by the days of each). The seller has no plan Soll here and no cost: no entry.
        assert buyer.owner_cost_total == Decimal("500.00")
        assert o2.owner_cost_total == Decimal("500.00")
        assert [o.owner_profile_id for o in r.owners] == [_U(22), _U(23)]
        assert _cost_line(buyer, "GRUNDSTEUER").time_share_days == 365

    def test_property_total_consistent(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        s = sum((o.owner_cost_total for o in r.owners), Decimal("0.00"))
        assert s == Decimal("1000.00")


# ===========================================================================
# Golden 6: Miteigentum / Bruchteilseigentum (m4 section 9.1 #6)
#   Unit with two co-owners mea_share 0.6 / 0.4, MEA cost position.
#   Unit share split exactly 0.6/0.4, Largest-Remainder summengenau.
# ===========================================================================
class TestGolden6CoOwnership:
    def _scenario(self):
        # One unit MEA 1000 (sole in WEG) cost 1000.00 -> co-owners 600/400.
        u1 = _U(11)
        co_a, co_b = _U(21), _U(22)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=co_a, valid_from=date(2000, 1, 1), valid_to=None, mea_share=Decimal("0.6")),
            OwnerPeriodInput(unit_id=u1, owner_profile_id=co_b, valid_from=date(2000, 1, 1), valid_to=None, mea_share=Decimal("0.4")),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
                label="Grundsteuer", gross_amount=Decimal("1000.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        return WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )

    def test_co_owner_split(self):
        r = compute_weg_jahresabrechnung(self._scenario())
        a = _owner_result(r, _U(21))
        b = _owner_result(r, _U(22))
        # 1000 * 0.6 = 600.00 ; * 0.4 = 400.00.
        assert a.owner_cost_total == Decimal("600.00")
        assert b.owner_cost_total == Decimal("400.00")
        assert a.owner_cost_total + b.owner_cost_total == Decimal("1000.00")

    def test_co_owner_split_summengenau_odd(self):
        # An odd amount that does not divide cleanly: 100.01 * 0.6 = 60.006 -> 60.01
        # 100.01 * 0.4 = 40.004 -> 40.00 ; Σ = 100.01 (Largest-Remainder).
        inp = self._scenario()
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
                label="Grundsteuer", gross_amount=Decimal("100.01"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=inp.period_start, period_end=inp.period_end,
            property=inp.property, units=inp.units, owner_periods=inp.owner_periods,
            cost_positions=pos, plan_advances=(),
        )
        r = compute_weg_jahresabrechnung(inp)
        a = _owner_result(r, _U(21))
        b = _owner_result(r, _U(22))
        assert a.owner_cost_total + b.owner_cost_total == Decimal("100.01")
        # 60.006 has the larger fractional remnant (.006 vs .004) -> gets the cent.
        assert a.owner_cost_total == Decimal("60.01")
        assert b.owner_cost_total == Decimal("40.00")


# ===========================================================================
# Golden 10: service period crossing the year boundary (issue #403)
#   A weighted key's effective total is windowed to the settlement period
#   day-accurately (ADR-0004), like the M3 tenant side since #122: 184/365 of
#   3,650.00 = 1,840.00 in 2024 and 181/365 = 1,810.00 in 2025, never the
#   full amount in both years. Cumulative cents make adjacent years telescope
#   exactly back to the gross amount.
# ===========================================================================
class TestGolden10CrossYearServicePeriod:
    def _scenario(self, *, period_start, period_end, gross, sp_from, sp_to,
                  units=None, owner_periods=None):
        if units is None:
            units = (UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        if owner_periods is None:
            owner_periods = (
                OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None),
            )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GEBAEUDEVERSICHERUNG",
                label="Gebaeudeversicherung", gross_amount=gross,
                service_period_from=sp_from, service_period_to=sp_to,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        return WegSettlementInput(
            period_start=period_start, period_end=period_end,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owner_periods, cost_positions=pos, plan_advances=(),
        )

    def test_3650_splits_1840_1810(self):
        gross = Decimal("3650.00")
        pos_period = (date(2024, 7, 1), date(2025, 6, 30))  # 184 + 181 = 365 days
        r2024 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2024, 1, 1), period_end=date(2024, 12, 31),
            gross=gross, sp_from=pos_period[0], sp_to=pos_period[1]))
        r2025 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
            gross=gross, sp_from=pos_period[0], sp_to=pos_period[1]))
        owner_2024 = _owner_result(r2024, _U(21))
        owner_2025 = _owner_result(r2025, _U(21))
        # 3650 * 184/365 = 1840.00 ; 3650 * 181/365 = 1810.00.
        assert r2024.cost_total == Decimal("1840.00")
        assert owner_2024.owner_cost_total == Decimal("1840.00")
        assert r2025.cost_total == Decimal("1810.00")
        assert owner_2025.owner_cost_total == Decimal("1810.00")
        # The line carries the windowed total and the real day counts.
        ln2024 = _cost_line(owner_2024, "GEBAEUDEVERSICHERUNG")
        assert ln2024.total_amount == Decimal("1840.00")
        assert (ln2024.time_share_days, ln2024.time_share_total_days) == (184, 365)
        ln2025 = _cost_line(owner_2025, "GEBAEUDEVERSICHERUNG")
        assert ln2025.total_amount == Decimal("1810.00")
        assert (ln2025.time_share_days, ln2025.time_share_total_days) == (181, 365)
        # Adjacent years telescope exactly to the gross amount.
        assert r2024.cost_total + r2025.cost_total == gross

    def test_1200_splits_604_93_595_07(self):
        gross = Decimal("1200.00")
        pos_period = (date(2025, 7, 1), date(2026, 6, 30))  # 184 + 181 = 365 days
        r2025 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
            gross=gross, sp_from=pos_period[0], sp_to=pos_period[1]))
        r2026 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2026, 1, 1), period_end=date(2026, 12, 31),
            gross=gross, sp_from=pos_period[0], sp_to=pos_period[1]))
        # floor(1200 * 184/365) = 604.93 ; the remainder 1200 - 604.93 = 595.07.
        assert r2025.cost_total == Decimal("604.93")
        assert r2026.cost_total == Decimal("595.07")
        assert r2025.cost_total + r2026.cost_total == gross

    def test_two_units_owner_change_inside_the_window_sums_exactly(self):
        # Units MEA 600/400; unit 1 changes owner at the year boundary
        # (seller until 31.12.2025, buyer from 01.01.2026). One position
        # 1,200.00 for 01.07.2025-30.06.2026, key MEA.
        units = (
            UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("600")),
            UnitInput(id=_U(12), number="2", usage_type="WOHNUNG", mea=Decimal("400")),
        )
        owners = (
            OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=date(2025, 12, 31)),
            OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(22), valid_from=date(2026, 1, 1), valid_to=None),
            OwnerPeriodInput(unit_id=_U(12), owner_profile_id=_U(23), valid_from=date(2000, 1, 1), valid_to=None),
        )
        sp_from, sp_to = date(2025, 7, 1), date(2026, 6, 30)
        r2025 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
            gross=Decimal("1200.00"), sp_from=sp_from, sp_to=sp_to,
            units=units, owner_periods=owners))
        r2026 = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2026, 1, 1), period_end=date(2026, 12, 31),
            gross=Decimal("1200.00"), sp_from=sp_from, sp_to=sp_to,
            units=units, owner_periods=owners))
        seller = _owner_result(r2025, _U(21))
        buyer = _owner_result(r2026, _U(22))
        steady = (  # the owner of unit 2 appears in both settlements
            _owner_result(r2025, _U(23)), _owner_result(r2026, _U(23)))
        # Windowed totals: 604.93 (2025) / 595.07 (2026).
        assert r2025.cost_total == Decimal("604.93")
        assert r2026.cost_total == Decimal("595.07")
        # 2025: 604.93 x 0.6 = 362.958 -> 362.96 (larger remnant gets the cent);
        #       604.93 x 0.4 = 241.972 -> 241.97.
        # 2026: 595.07 x 0.6 = 357.042 -> 357.04 ; 595.07 x 0.4 = 238.028 -> 238.03.
        assert seller.owner_cost_total == Decimal("362.96")
        assert steady[0].owner_cost_total == Decimal("241.97")
        assert buyer.owner_cost_total == Decimal("357.04")
        assert steady[1].owner_cost_total == Decimal("238.03")
        # Unit 1 across the boundary: exactly its 60% share (720.00).
        assert seller.owner_cost_total + buyer.owner_cost_total == Decimal("720.00")
        # Unit 2 across the boundary: exactly its 40% share (480.00).
        assert steady[0].owner_cost_total + steady[1].owner_cost_total == Decimal("480.00")
        assert r2025.cost_total + r2026.cost_total == Decimal("1200.00")

    def test_service_period_inside_the_year_is_unchanged_in_full(self):
        # Jan-Jun service period fully inside the 2025 settlement: no window.
        r = compute_weg_jahresabrechnung(self._scenario(
            period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
            gross=Decimal("1000.00"),
            sp_from=date(2025, 1, 1), sp_to=date(2025, 6, 30)))
        owner = _owner_result(r, _U(21))
        assert r.cost_total == Decimal("1000.00")
        assert owner.owner_cost_total == Decimal("1000.00")
        ln = _cost_line(owner, "GEBAEUDEVERSICHERUNG")
        assert ln.total_amount == Decimal("1000.00")
        assert (ln.time_share_days, ln.time_share_total_days) == (181, 181)


# ===========================================================================
# Golden 9 (engine part): snapshot/hash determinism (m4 section 9.1 #9)
#   Scenario 2 finalized twice (identical inputs) -> identical sha256.
# ===========================================================================
class TestGolden9SnapshotDeterminism:
    def test_hash_stable(self):
        s2 = TestGolden2Abrechnungsspitze()
        inp = s2._scenario()
        r1 = compute_weg_jahresabrechnung(inp)
        r2 = compute_weg_jahresabrechnung(inp)
        p1 = build_weg_snapshot_payload(inp, r1)
        p2 = build_weg_snapshot_payload(inp, r2)
        assert canonical_sha256(p1) == canonical_sha256(p2)


# ===========================================================================
# Fail-loud validation (m4 section 10.1)
# ===========================================================================
class TestWegFailLoud:
    def test_ownership_gap_escalates(self):
        u1 = _U(11)
        o1 = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        # Owner only covers half the year -> a gap in [01.07..31.12].
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=YEAR_START, valid_to=date(2025, 6, 30)),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
                label="x", gross_amount=Decimal("100.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )
        refusal = ("Bei Einheit 1: Vom 01.07.2025 bis 31.12.2025 ist kein Eigentümer erfasst. "
                   "Bitte ergänzen Sie die Eigentümer-Historie der Einheit.")
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(inp)

    def test_missing_mea_escalates(self):
        from app.engine.rounding import DistributionError

        u1 = _U(11)
        o1 = _U(21)
        # Unit has no MEA -> no participating unit for the MEA key.
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=None),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
                label="x", gross_amount=Decimal("100.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )
        with pytest.raises(DistributionError):
            compute_weg_jahresabrechnung(inp)

    def test_invalid_owner_key_escalates(self):
        u1 = _U(11)
        o1 = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="X",
                label="x", gross_amount=Decimal("100.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="FANTASIE", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )
        refusal = ("Für die Kostenposition „x“ fehlt ein gültiger Verteilerschlüssel für die Eigentümer. "
                   "Bitte ergänzen Sie ihn an der Kostenposition.")
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(inp)


def test_refund_only_hausgeld_is_a_negative_payment_not_an_unpaid_zero():
    inp = TestGolden2Abrechnungsspitze()._scenario()
    inp = replace(inp, paid_advances=(OwnerAdvanceInput(_U(21), Decimal('-50.01')),))
    owner = _owner_result(compute_weg_jahresabrechnung(inp), _U(21))
    assert owner.account_balance == Decimal('5550.01')
    assert owner.payment_amount == Decimal('6050.01')


# ===========================================================================
# Golden 12: co-owner shares are ratios inside their unit (issue #404)
#   A co-owner is weighted by mea_share / (sum of the mea_share of the owners
#   active on the same days); a sole owner weighs 1 whatever mea_share says
#   (the one place where the share is looked at is the key date, Golden 16, #747).
#   The unit's ownership timeline is split at every ownership boundary, so a
#   part-year overlap weights each span by its own days. A calculation is
#   refused (WegShareSumError) when the active shares of a unit sum to neither
#   1 nor 100 in some span of the settlement period.
#
#   All values by hand, 2025 (365 days: Jan-Jun 181, Jul-Dec 184), cost 1,000.00
#   by MEA, no cents lost: floors, then the remaining cents by largest remainder.
# ===========================================================================
def _co_owner_scenario(unit2_owners, *, unit1_share=None, cost="1000.00", sp=(YEAR_START, YEAR_END)):
    """Two units of 500 MEA: unit 1 owned by Anna alone, unit 2 by `unit2_owners`.

    `unit2_owners` is a list of (owner id, share, valid_from, valid_to); shares are
    strings or None, as they are stored in ownership_history.mea_share.
    """
    u1, u2 = _U(11), _U(12)
    units = (
        UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("500")),
        UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("500")),
    )
    owners = [OwnerPeriodInput(unit_id=u1, owner_profile_id=_U(21), valid_from=date(2000, 1, 1),
                               valid_to=None, mea_share=None if unit1_share is None else Decimal(unit1_share))]
    for owner, share, start, end in unit2_owners:
        owners.append(OwnerPeriodInput(unit_id=u2, owner_profile_id=owner, valid_from=start, valid_to=end,
                                       mea_share=None if share is None else Decimal(share)))
    pos = (
        WegCostPositionInput(
            cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER",
            label="Grundsteuer", gross_amount=Decimal(cost),
            service_period_from=sp[0], service_period_to=sp[1],
            owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
        ),
    )
    return WegSettlementInput(
        period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=units, owner_periods=tuple(owners), cost_positions=pos, plan_advances=(),
    )


def _whole_year(owner, share):
    return (owner, share, date(2000, 1, 1), None)


ANNA, BERND, CARLA, DORA = _U(21), _U(22), _U(23), _U(24)


def _owner_costs(result, *owners):
    return tuple(_owner_result(result, o).owner_cost_total for o in owners)


class TestGolden12CoOwnerShares:
    def test_table_50_50_splits_the_unit_share_in_half(self):
        # Unit 1 share 500.00 -> Anna. Unit 2 share 500.00 -> Bernd 50 / Carla 50 = 1/2 each.
        # Cell weights 1/2, 1/4, 1/4 -> 500.00 / 250.00 / 250.00 exactly.
        # (Before #404 the raw 50 outweighed Anna's 1: 9.90 / 495.05 / 495.05.)
        r = compute_weg_jahresabrechnung(_co_owner_scenario([_whole_year(BERND, "50"), _whole_year(CARLA, "50")]))
        assert _owner_costs(r, ANNA, BERND, CARLA) == (Decimal("500.00"), Decimal("250.00"), Decimal("250.00"))
        assert r.cost_total == Decimal("1000.00")

    @pytest.mark.parametrize("fraction,percent,expected", [
        # 0.6 / 0.4 of 500.00 = 300.00 / 200.00
        (("0.6", "0.4"), ("60", "40"), ("300.00", "200.00")),
        # 0.25 / 0.75 of 500.00 = 125.00 / 375.00
        (("0.25", "0.75"), ("25", "75"), ("125.00", "375.00")),
        # 0.5 / 0.5 was right before and stays right
        (("0.5", "0.5"), ("50", "50"), ("250.00", "250.00")),
    ])
    def test_share_scale_one_or_hundred_gives_the_same_split(self, fraction, percent, expected):
        for shares in (fraction, percent):
            r = compute_weg_jahresabrechnung(
                _co_owner_scenario([_whole_year(BERND, shares[0]), _whole_year(CARLA, shares[1])]))
            assert _owner_costs(r, ANNA, BERND, CARLA) == (Decimal("500.00"), *map(Decimal, expected))

    def test_three_co_owners_in_percent(self):
        # 50 / 30 / 20 of the unit's 500.00 = 250.00 / 150.00 / 100.00.
        r = compute_weg_jahresabrechnung(_co_owner_scenario(
            [_whole_year(BERND, "50"), _whole_year(CARLA, "30"), _whole_year(DORA, "20")]))
        assert _owner_costs(r, ANNA, BERND, CARLA, DORA) == tuple(
            Decimal(x) for x in ("500.00", "250.00", "150.00", "100.00"))

    def test_july_joiner_bears_his_share_of_the_whole_year(self):
        # One unit MEA 1000. Anna 0.5 all year, Bernd 0.5 from 01.07. On the key date, 31.12., both own the
        # unit: the unit's 1000.00 is split by their shares on that day, 1/2 each, whatever their days were
        # (#899; before: by the days of each span, 747.95 / 252.05, and before #404 664.85 / 335.15).
        u1 = _U(11)
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=(UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
            owner_periods=(
                OwnerPeriodInput(unit_id=u1, owner_profile_id=ANNA, valid_from=date(2020, 1, 1),
                                 valid_to=None, mea_share=Decimal("0.5")),
                OwnerPeriodInput(unit_id=u1, owner_profile_id=BERND, valid_from=date(2025, 7, 1),
                                 valid_to=None, mea_share=Decimal("0.5")),
            ),
            cost_positions=_co_owner_scenario([]).cost_positions, plan_advances=(),
        )
        r = compute_weg_jahresabrechnung(inp)
        assert _owner_costs(r, ANNA, BERND) == (Decimal("500.00"), Decimal("500.00"))
        assert _cost_line(_owner_result(r, ANNA), "GRUNDSTEUER").time_share_days == 365
        assert _cost_line(_owner_result(r, BERND), "GRUNDSTEUER").time_share_days == 365

    @pytest.mark.parametrize("anna,bernd", [("0.7", "0.3"), ("70", "30")])
    def test_july_joiner_with_unequal_shares(self, anna, bernd):
        # On 31.12. Anna holds 0.7 and Bernd 0.3 of the unit: 700.00 / 300.00 of the unit's 1000.00.
        u1 = _U(11)
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=(UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
            owner_periods=(
                OwnerPeriodInput(unit_id=u1, owner_profile_id=ANNA, valid_from=date(2020, 1, 1),
                                 valid_to=None, mea_share=Decimal(anna)),
                OwnerPeriodInput(unit_id=u1, owner_profile_id=BERND, valid_from=date(2025, 7, 1),
                                 valid_to=None, mea_share=Decimal(bernd)),
            ),
            cost_positions=_co_owner_scenario([]).cost_positions, plan_advances=(),
        )
        r = compute_weg_jahresabrechnung(inp)
        assert _owner_costs(r, ANNA, BERND) == (Decimal("700.00"), Decimal("300.00"))

    def test_a_co_owner_swap_keeps_the_shares_of_the_key_date(self):
        # Dated ownership of #601/#663 is unchanged: shares add up to 1 in both spans.
        # Unit 2 share 500.00: Bernd 0.7 all year; Carla 0.3 until 30.06. and Dora 0.3 from 01.07.
        # On 31.12. Bernd 0.7 and Dora 0.3 own the unit: 350.00 / 150.00; Carla, out since 30.06., none (#899).
        r = compute_weg_jahresabrechnung(_co_owner_scenario([
            _whole_year(BERND, "0.7"),
            (CARLA, "0.3", date(2000, 1, 1), date(2025, 6, 30)),
            (DORA, "0.3", date(2025, 7, 1), None),
        ]))
        assert [o.owner_profile_id for o in r.owners] == [ANNA, BERND, DORA]
        assert _owner_costs(r, ANNA, BERND, DORA) == (Decimal("500.00"), Decimal("350.00"), Decimal("150.00"))

    @pytest.mark.parametrize("shares,total", [
        (("0.6", "0.3"), "0.9"),
        (("60", "30"), "90"),
        (("0.5", "0.4"), "0.9"),
        (("1", "1"), "2"),
        (("50", "60"), "110"),
        (("0.5", "0.5", "0.5"), "1.5"),
        (("0.3", "0.3", "0.3"), "0.9"),
        # Thirds rounded by the user to two places are not stored rounding noise.
        (("33.33", "33.33", "33.33"), "99.99"),
    ])
    def test_shares_adding_up_to_neither_one_nor_hundred_are_refused(self, shares, total):
        owners = [_whole_year(o, s) for o, s in zip((BERND, CARLA, DORA), shares)]
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario(owners))
        exc = caught.value
        assert isinstance(exc, WegValidationError)
        assert (exc.unit_id, exc.unit_number) == (_U(12), "2")
        assert (exc.span_start, exc.span_end) == (YEAR_START, YEAR_END)
        assert exc.share_sum == Decimal(total)

    @pytest.mark.parametrize("shares", [
        ("0.5", "0.5"), ("50", "50"),
        # 1/3 + 2/3 as stored (NUMERIC(12,6)): the last digit is rounded, never refused.
        ("0.333333", "0.666667"), ("0.333333", "0.666666"), ("0.333334", "0.666666"),
        ("33.333333", "66.666667"), ("33.333333", "66.666666"), ("33.33", "66.67"),
        ("0.333333", "0.333333", "0.333333"), ("33.333333", "33.333333", "33.333333"),
        ("0.333334", "0.333333", "0.333333"),
        ("0.3333333333333333333333333333", "0.6666666666666666666666666667"),
        ("0.2", "0.3", "0.5"), ("20", "30", "50"),
    ])
    def test_shares_adding_up_to_one_or_hundred_within_stored_rounding_are_accepted(self, shares):
        owners = [_whole_year(o, s) for o, s in zip((BERND, CARLA, DORA), shares)]
        r = compute_weg_jahresabrechnung(_co_owner_scenario(owners))
        costs = _owner_costs(r, ANNA, *(o for o, _ in zip((BERND, CARLA, DORA), shares)))
        assert sum(costs, Decimal("0.00")) == Decimal("1000.00")
        assert costs[0] == Decimal("500.00")
        total_share = sum((Decimal(s) for s in shares), Decimal(0))
        for amount, share in zip(costs[1:], shares):
            exact = Fraction(500) * Fraction(Decimal(share)) / Fraction(total_share)
            assert abs(Fraction(amount) - exact) < Fraction(1, 100)

    def test_the_span_with_wrong_shares_is_named_when_the_other_span_is_fine(self):
        # Bernd 0.5 all year; Carla 0.5 until 30.06. (sum 1 in H1); Dora 0.3 from 01.07. (sum 0.8 in H2).
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario([
                _whole_year(BERND, "0.5"),
                (CARLA, "0.5", date(2000, 1, 1), date(2025, 6, 30)),
                (DORA, "0.3", date(2025, 7, 1), None),
            ]))
        exc = caught.value
        assert (exc.unit_number, exc.span_start, exc.span_end, exc.share_sum) == (
            "2", date(2025, 7, 1), YEAR_END, Decimal("0.8"))

    def test_the_first_span_is_named_when_only_it_is_wrong(self):
        # Carla 0.3 until 30.06. (sum 0.8 in H1); Dora 0.5 from 01.07. (sum 1 in H2).
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario([
                _whole_year(BERND, "0.5"),
                (CARLA, "0.3", date(2000, 1, 1), date(2025, 6, 30)),
                (DORA, "0.5", date(2025, 7, 1), None),
            ]))
        exc = caught.value
        assert (exc.span_start, exc.span_end, exc.share_sum) == (YEAR_START, date(2025, 6, 30), Decimal("0.8"))

    def test_wrong_shares_in_a_span_without_costs_still_refuse_the_calculation(self):
        # The cost only falls in H1 where the shares add up; the unit's H2 shares do not.
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario([
                _whole_year(BERND, "0.5"),
                (CARLA, "0.5", date(2000, 1, 1), date(2025, 6, 30)),
                (DORA, "0.3", date(2025, 7, 1), None),
            ], sp=(YEAR_START, date(2025, 6, 30))))
        assert caught.value.span_start == date(2025, 7, 1)

    def test_wrong_shares_before_the_settlement_period_do_not_matter(self):
        # 2024: Bernd 0.5 + Carla 0.3 = 0.8, but the settlement covers 2025 only,
        # where Bernd 0.5 + Dora 0.5 = 1.
        r = compute_weg_jahresabrechnung(_co_owner_scenario([
            _whole_year(BERND, "0.5"),
            (CARLA, "0.3", date(2000, 1, 1), date(2024, 12, 31)),
            (DORA, "0.5", date(2025, 1, 1), None),
        ]))
        assert _owner_costs(r, ANNA, BERND, DORA) == (
            Decimal("500.00"), Decimal("250.00"), Decimal("250.00"))
        assert all(o.owner_profile_id != CARLA for o in r.owners)

    NO_SHARE = ("Bei Einheit 2 fehlt für einen Miteigentümer der MEA-Anteil im Zeitraum 01.01.2025 bis 31.12.2025. "
                "Bitte ergänzen Sie ihn in der Eigentümer-Historie der Einheit.")
    SHARE_NOT_POSITIVE = ("Bei Einheit 2 hat ein Miteigentümer keinen MEA-Anteil größer als 0. "
                          "Bitte korrigieren Sie die Anteile in der Eigentümer-Historie der Einheit.")

    @pytest.mark.parametrize("shares,message", [
        ((None, "0.5"), NO_SHARE),
        (("0.5", None), NO_SHARE),
        (("0.5", "0"), SHARE_NOT_POSITIVE),
        (("1.5", "-0.5"), SHARE_NOT_POSITIVE),
    ])
    def test_missing_or_non_positive_shares_keep_their_own_error(self, shares, message):
        with pytest.raises(WegValidationError, match=re.escape(message)) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario(
                [_whole_year(BERND, shares[0]), _whole_year(CARLA, shares[1])]))
        assert not isinstance(caught.value, weg_engine.WegShareSumError)

    def test_a_refused_sum_would_still_normalise_to_the_issue_ratio(self):
        # 0.6 / 0.3 -> 2/3 and 1/3 of the unit's 500.00 = 333.33 / 166.67 (second row of the
        # issue). The sum check refuses it, so no result carries these amounts; the ratio is
        # what the weights of any accepted scale are made of.
        owners = [OwnerPeriodInput(unit_id=_U(12), owner_profile_id=o, valid_from=date(2000, 1, 1),
                                   valid_to=None, mea_share=Decimal(s))
                  for o, s in ((BERND, "0.6"), (CARLA, "0.3"))]
        from app.engine.periods import build_owner_cover

        unit = UnitInput(id=_U(12), number="2", usage_type="WOHNUNG", mea=Decimal("500"))
        spans = weg_engine._unit_owner_spans(unit, build_owner_cover(_U(12), YEAR_START, YEAR_END, owners))
        assert len(spans) == 1 and spans[0].share_sum == Decimal("0.9")
        assert sorted(spans[0].fractions.values()) == [Fraction(1, 3), Fraction(2, 3)]


# ===========================================================================
# #405: a special levy is an additional Soll of the owner (ADR-0007 amendment 2026-11-15).
#
#   Spitze = owner costs + planned reserve Soll - plan Soll - levy Soll; the net booked
#   SONDERZAHLUNG is its own "gezahlt" figure and the open part of the levy joins the payment.
#   All values by hand. Units 600 / 400 MEA (Anna / Bernd), 2025:
#     ordinary costs 7,000.00 -> 4,200.00 / 2,800.00; roof repair 5,000.00 -> 3,000.00 / 2,000.00
#     costs 12,000.00 -> 7,200.00 / 4,800.00; plan Soll 4,200.00 / 2,800.00 (the ordinary costs).
# ===========================================================================
from app.engine.types import OwnerLevyInput  # noqa: E402

LEVY_DUE = date(2025, 3, 1)
# The unit each owner holds on the due date: Anna unit 1, Bernd (and co-owner Dora) unit 2, Carla unit 3.
LEVY_UNITS = {ANNA: _U(11), BERND: _U(12), DORA: _U(12), CARLA: _U(13)}


def _levy(owner, amount, due=LEVY_DUE, levy=50, unit=None):
    return OwnerLevyInput(owner_profile_id=owner, special_levy_id=_U(levy), unit_id=unit or LEVY_UNITS[owner],
                          due_date=due, amount=Decimal(amount))


def _roof_scenario(levies=(), **changes):
    inp = TestGolden2Abrechnungsspitze()._scenario()
    ordinary, roof = (
        replace(inp.cost_positions[0], cost_entry_id=_U(50 + i), category_code=code, label=code,
                gross_amount=Decimal(amount))
        for i, (code, amount) in enumerate((("GARTENPFLEGE", "7000.00"), ("DACHREPARATUR", "5000.00"))))
    fields = {"cost_positions": (ordinary, roof), "special_levies": tuple(levies),
              "plan_advances": (OwnerAdvanceInput(ANNA, Decimal("4200.00")),
                                OwnerAdvanceInput(BERND, Decimal("2800.00"))), **changes}
    return replace(inp, **fields)


def _figures(result, owner):
    o = _owner_result(result, owner)
    return (o.owner_cost_total, o.levy_soll, o.abrechnungsspitze)


class TestGolden13SpecialLevy:
    def test_without_the_levy_the_owners_pay_twice(self):
        # Today's figures (and those of a settlement without levies): 7,200.00 - 4,200.00 = 3,000.00
        # for Anna and 4,800.00 - 2,800.00 = 2,000.00 for Bernd.
        r = compute_weg_jahresabrechnung(_roof_scenario())
        assert _figures(r, ANNA) == (Decimal("7200.00"), Decimal("0.00"), Decimal("3000.00"))
        assert _figures(r, BERND) == (Decimal("4800.00"), Decimal("0.00"), Decimal("2000.00"))

    def test_a_levy_of_the_repair_leaves_no_spitze(self):
        # Levy 5,000.00 -> Anna 3,000.00, Bernd 2,000.00.
        # Anna: 7,200.00 - 4,200.00 - 3,000.00 = 0.00; Bernd: 4,800.00 - 2,800.00 - 2,000.00 = 0.00.
        r = compute_weg_jahresabrechnung(_roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")]))
        assert _figures(r, ANNA) == (Decimal("7200.00"), Decimal("3000.00"), Decimal("0.00"))
        assert _figures(r, BERND) == (Decimal("4800.00"), Decimal("2000.00"), Decimal("0.00"))
        assert r.cost_total == Decimal("12000.00")
        assert r.plan_advances_total == Decimal("7000.00")
        assert r.abrechnungsspitze_total == Decimal("0.00")

    def test_a_levy_above_the_repair_comes_back_as_credit(self):
        # Levy 6,000.00 -> Anna 3,600.00, Bernd 2,400.00 on the same 5,000.00 repair.
        # Anna: 7,200.00 - 4,200.00 - 3,600.00 = -600.00; Bernd: 4,800.00 - 2,800.00 - 2,400.00 = -400.00.
        r = compute_weg_jahresabrechnung(_roof_scenario([_levy(ANNA, "3600.00"), _levy(BERND, "2400.00")]))
        assert _figures(r, ANNA)[2] == Decimal("-600.00")
        assert _figures(r, BERND)[2] == Decimal("-400.00")
        # Σ Spitzen = costs 12,000.00 - plan 7,000.00 - levies 6,000.00.
        assert r.abrechnungsspitze_total == Decimal("-1000.00")

    def test_two_levies_of_one_owner_add_up(self):
        # 5,000.00 (3,000.00 / 2,000.00) and 1,200.00 (720.00 / 480.00): Soll 3,720.00 / 2,480.00.
        # Anna: 7,200.00 - 4,200.00 - 3,720.00 = -720.00; Bernd: 4,800.00 - 2,800.00 - 2,480.00 = -480.00.
        r = compute_weg_jahresabrechnung(_roof_scenario([
            _levy(ANNA, "3000.00"), _levy(BERND, "2000.00"),
            _levy(ANNA, "720.00", date(2025, 10, 1), 51), _levy(BERND, "480.00", date(2025, 10, 1), 51)]))
        assert _figures(r, ANNA) == (Decimal("7200.00"), Decimal("3720.00"), Decimal("-720.00"))
        assert _figures(r, BERND) == (Decimal("4800.00"), Decimal("2480.00"), Decimal("-480.00"))
        assert r.abrechnungsspitze_total == Decimal("-1200.00")

    @pytest.mark.parametrize("due", [YEAR_START, YEAR_END])
    def test_a_levy_due_on_the_first_or_last_day_of_the_period_counts(self, due):
        r = compute_weg_jahresabrechnung(_roof_scenario([_levy(ANNA, "3000.00", due), _levy(BERND, "2000.00", due)]))
        assert _owner_result(r, ANNA).levy_soll == Decimal("3000.00")

    @pytest.mark.parametrize("due", [date(2024, 12, 31), date(2026, 1, 1)])
    def test_a_levy_due_outside_the_period_is_refused_not_counted(self, due):
        refusal = (f"Eine Sonderumlage mit Fälligkeit am {due:%d.%m.%Y} liegt außerhalb des Abrechnungszeitraums "
                   "(01.01.2025 bis 31.12.2025).")
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(_roof_scenario([_levy(ANNA, "3000.00", due)]))

    def test_a_negative_levy_share_is_refused(self):
        refusal = "Eine Sonderumlage enthält für einen Eigentümer einen negativen Anteil."
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(_roof_scenario([_levy(ANNA, "-1.00")]))

    @pytest.mark.parametrize("paid,balance,payment", [
        # Anna's Soll 3,000.00; the Hausgeld is paid in full (account balance 0.00), so the open levy
        # is the whole payment: spitze 0.00 + 0.00 + levy balance.
        ("0.00", "3000.00", "3000.00"),      # nothing paid: she owes the levy
        ("1000.00", "2000.00", "2000.00"),   # part payment
        ("3000.00", "0.00", "0.00"),         # paid in full
        ("3500.00", "-500.00", "-500.00"),   # overpaid: credit
    ])
    def test_levy_payments_settle_the_levy_without_touching_the_spitze(self, paid, balance, payment):
        r = compute_weg_jahresabrechnung(_roof_scenario(
            [_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")],
            paid_advances=(OwnerAdvanceInput(ANNA, Decimal("4200.00")), OwnerAdvanceInput(BERND, Decimal("2800.00"))),
            levy_paid=(OwnerAdvanceInput(ANNA, Decimal(paid)), OwnerAdvanceInput(BERND, Decimal("2000.00")))))
        anna, bernd = _owner_result(r, ANNA), _owner_result(r, BERND)
        assert (anna.abrechnungsspitze, anna.levy_soll, anna.levy_paid) == (
            Decimal("0.00"), Decimal("3000.00"), Decimal(paid))
        assert (anna.levy_balance, anna.account_balance, anna.payment_amount) == (
            Decimal(balance), Decimal("0.00"), Decimal(payment))
        # Bernd paid his levy in full: the payment equals his resolved Spitze.
        assert (bernd.levy_balance, bernd.payment_amount) == (Decimal("0.00"), Decimal("0.00"))

    def test_an_unpaid_levy_is_not_a_credit_of_the_spitze(self):
        # Only the ordinary costs (7,000.00 -> 4,200.00) against Soll 4,200.00 and a levy of 3,000.00:
        # the Spitze is -3,000.00 (levy Soll without cost), but when nothing of the levy was paid the
        # owner owes it, so the payment is -3,000.00 + 3,000.00 = 0.00, not a 3,000.00 credit.
        inp = _roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")],
            paid_advances=(OwnerAdvanceInput(ANNA, Decimal("4200.00")), OwnerAdvanceInput(BERND, Decimal("2800.00"))))
        inp = replace(inp, cost_positions=inp.cost_positions[:1])
        anna = _owner_result(compute_weg_jahresabrechnung(inp), ANNA)
        assert (anna.abrechnungsspitze, anna.levy_balance, anna.payment_amount) == (
            Decimal("-3000.00"), Decimal("3000.00"), Decimal("0.00"))
        # Paid in full: the 3,000.00 of the levy that no cost used is her credit.
        paid = replace(inp, levy_paid=(OwnerAdvanceInput(ANNA, Decimal("3000.00")),))
        anna = _owner_result(compute_weg_jahresabrechnung(paid), ANNA)
        assert (anna.abrechnungsspitze, anna.levy_balance, anna.payment_amount) == (
            Decimal("-3000.00"), Decimal("0.00"), Decimal("-3000.00"))

    def test_the_seller_owes_the_levy_the_successor_receives_the_units_spitze(self):
        # Anna owns unit 1 until 30.06.2025, Carla from 01.07.2025; every cost belongs to 01.01.-30.06.
        # (181 days). The levy fell due on 01.03.2025: the allocation names Anna (3,000.00) and Bernd (2,000.00).
        # Plan Soll (dated) Anna 2,100.00, Carla 2,100.00, Bernd 2,800.00.
        # Unit 1 (#899): 7,200.00 - 4,200.00 - 3,000.00 = 0.00, Carla's, who owns it on 31.12. Anna keeps her own
        # levy block (Soll 3,000.00, to be paid) but receives no cost and no Spitze.
        # Unit 2: 4,800.00 - 2,800.00 - 2,000.00 = 0.00, Bernd's; Σ = 12,000.00 - 7,000.00 - 5,000.00 = 0.00.
        inp = _roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")])
        inp = replace(inp,
            owner_periods=(replace(inp.owner_periods[0], valid_to=date(2025, 6, 30)),
                           replace(inp.owner_periods[0], owner_profile_id=CARLA, valid_from=date(2025, 7, 1)),
                           inp.owner_periods[1]),
            cost_positions=tuple(replace(p, service_period_to=date(2025, 6, 30)) for p in inp.cost_positions),
            plan_advances=(OwnerAdvanceInput(ANNA, Decimal("2100.00")), OwnerAdvanceInput(CARLA, Decimal("2100.00")),
                           OwnerAdvanceInput(BERND, Decimal("2800.00"))))
        r = compute_weg_jahresabrechnung(inp)
        assert _figures(r, ANNA) == (Decimal("0.00"), Decimal("3000.00"), Decimal("0.00"))
        assert _figures(r, CARLA) == (Decimal("7200.00"), Decimal("0.00"), Decimal("0.00"))
        assert _figures(r, BERND) == (Decimal("4800.00"), Decimal("2000.00"), Decimal("0.00"))
        assert r.abrechnungsspitze_total == Decimal("0.00")

    def test_co_owners_each_carry_their_allocated_share(self):
        # Unit 2 (400 MEA) belongs to Bernd and Dora 50 / 50: costs 4,800.00 -> 2,400.00 each, plan Soll
        # 1,400.00 each, and the levy allocation (2,000.00 of the unit by the same relative shares)
        # 1,000.00 each. Spitze = 2,400.00 - 1,400.00 - 1,000.00 = 0.00 for both.
        inp = _roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "1000.00"), _levy(DORA, "1000.00")])
        inp = replace(inp,
            owner_periods=(inp.owner_periods[0],
                           replace(inp.owner_periods[1], mea_share=Decimal("50")),
                           replace(inp.owner_periods[1], owner_profile_id=DORA, mea_share=Decimal("50"))),
            plan_advances=(OwnerAdvanceInput(ANNA, Decimal("4200.00")), OwnerAdvanceInput(BERND, Decimal("1400.00")),
                           OwnerAdvanceInput(DORA, Decimal("1400.00"))))
        r = compute_weg_jahresabrechnung(inp)
        assert _figures(r, BERND) == (Decimal("2400.00"), Decimal("1000.00"), Decimal("0.00"))
        assert _figures(r, DORA) == (Decimal("2400.00"), Decimal("1000.00"), Decimal("0.00"))
        assert r.abrechnungsspitze_total == Decimal("0.00")

    def test_the_planned_reserve_is_unchanged_by_the_levy(self):
        # Planned reserve 6,000.00 -> 3,600.00 / 2,400.00, plan advances 7,800.00 / 5,200.00.
        # Anna: 7,200.00 + 3,600.00 - 7,800.00 - 3,000.00 = 0.00; Bernd: 4,800.00 + 2,400.00 - 5,200.00
        # - 2,000.00 = 0.00. The reserve Soll and the cost total are what they were without the levy.
        reserve = (OwnerAdvanceInput(ANNA, Decimal("3600.00")), OwnerAdvanceInput(BERND, Decimal("2400.00")))
        plan = (OwnerAdvanceInput(ANNA, Decimal("7800.00")), OwnerAdvanceInput(BERND, Decimal("5200.00")))
        without = compute_weg_jahresabrechnung(_roof_scenario(plan_reserve=reserve, plan_advances=plan))
        with_levy = compute_weg_jahresabrechnung(_roof_scenario(
            [_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")], plan_reserve=reserve, plan_advances=plan))
        for owner, soll, spitze_without in ((ANNA, "3600.00", "3000.00"), (BERND, "2400.00", "2000.00")):
            before, after = _owner_result(without, owner), _owner_result(with_levy, owner)
            assert before.plan_reserve_soll == after.plan_reserve_soll == Decimal(soll)
            assert before.owner_cost_total == after.owner_cost_total
            assert before.abrechnungsspitze == Decimal(spitze_without)
            assert after.abrechnungsspitze == Decimal("0.00")
        assert with_levy.cost_total == without.cost_total == Decimal("12000.00")

    def test_cents_are_never_lost_between_the_owners(self):
        # Cost 100.01 by MEA 600 / 400: 60.006 / 40.004 -> floors 60.00 / 40.00, the cent goes to the
        # larger remainder, Anna: 60.01 / 40.00. Plan Soll 50.00 / 30.00, levy 33.33 allocated 20.00 /
        # 13.33 (19.998 / 13.332, the cent to Anna).
        # Anna: 60.01 - 50.00 - 20.00 = -9.99; Bernd: 40.00 - 30.00 - 13.33 = -3.33;
        # Σ = 100.01 - 80.00 - 33.33 = -13.32.
        inp = _roof_scenario([_levy(ANNA, "20.00"), _levy(BERND, "13.33")])
        inp = replace(inp, cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal("100.01")),),
            plan_advances=(OwnerAdvanceInput(ANNA, Decimal("50.00")), OwnerAdvanceInput(BERND, Decimal("30.00"))))
        r = compute_weg_jahresabrechnung(inp)
        assert (_figures(r, ANNA)[0], _figures(r, ANNA)[2]) == (Decimal("60.01"), Decimal("-9.99"))
        assert (_figures(r, BERND)[0], _figures(r, BERND)[2]) == (Decimal("40.00"), Decimal("-3.33"))
        assert r.abrechnungsspitze_total == Decimal("-13.32")

    def test_an_owner_with_only_a_levy_share_is_billed(self):
        # Carla owns unit 3 without a MEA, so she bears no cost and has no plan Soll, only a levy
        # allocation of 100.00: Spitze -100.00, and the total stays costs - plan - levies.
        inp = _roof_scenario([_levy(CARLA, "100.00")])
        inp = replace(inp,
            units=(*inp.units, UnitInput(id=_U(13), number="3", usage_type="WOHNUNG", mea=Decimal("0"))),
            owner_periods=(*inp.owner_periods, OwnerPeriodInput(
                unit_id=_U(13), owner_profile_id=CARLA, valid_from=date(2000, 1, 1), valid_to=None)))
        r = compute_weg_jahresabrechnung(inp)
        carla = _owner_result(r, CARLA)
        assert (carla.levy_soll, carla.abrechnungsspitze, carla.reserve_notice) == (
            Decimal("100.00"), Decimal("-100.00"), None)
        assert r.abrechnungsspitze_total == Decimal("4800.00") - Decimal("2800.00") + Decimal("7200.00") \
            - Decimal("4200.00") - Decimal("100.00")

    def test_a_levy_payment_without_a_levy_is_a_credit_not_a_cost(self):
        inp = _roof_scenario(levy_paid=(OwnerAdvanceInput(CARLA, Decimal("75.00")),),
                             paid_advances=(OwnerAdvanceInput(CARLA, Decimal("0.00")),))
        carla = _owner_result(compute_weg_jahresabrechnung(inp), CARLA)
        assert (carla.abrechnungsspitze, carla.levy_balance, carla.payment_amount) == (
            Decimal("0.00"), Decimal("-75.00"), Decimal("-75.00"))

    def test_the_snapshot_freezes_the_levies_and_the_levy_figures(self):
        inp = _roof_scenario([_levy(BERND, "2000.00"), _levy(ANNA, "3000.00")],
            paid_advances=(OwnerAdvanceInput(ANNA, Decimal("4200.00")), OwnerAdvanceInput(BERND, Decimal("2800.00"))),
            levy_paid=(OwnerAdvanceInput(ANNA, Decimal("3000.00")),))
        payload = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
        assert payload["inputs"]["special_levies"] == [
            {"owner_profile_id": str(ANNA), "special_levy_id": str(_U(50)), "unit_id": str(_U(11)),
             "due_date": "2025-03-01", "amount": "3000.00"},
            {"owner_profile_id": str(BERND), "special_levy_id": str(_U(50)), "unit_id": str(_U(12)),
             "due_date": "2025-03-01", "amount": "2000.00"}]
        assert payload["inputs"]["levy_paid"] == [{"owner_profile_id": str(ANNA), "paid_total": "3000.00"}]
        anna, bernd = payload["result"]["owners"]
        assert {k: anna[k] for k in ("levy_soll", "levy_paid", "levy_balance", "abrechnungsspitze")} == {
            "levy_soll": "3000.00", "levy_paid": "3000.00", "levy_balance": "0.00", "abrechnungsspitze": "0.00"}
        assert {k: bernd[k] for k in ("levy_soll", "levy_paid", "levy_balance", "payment_amount")} == {
            "levy_soll": "2000.00", "levy_paid": "0.00", "levy_balance": "2000.00", "payment_amount": "2000.00"}

    def test_a_settlement_without_levies_keeps_its_figures_and_its_payload_digest(self):
        # The levy keys exist only for a run that has levy figures, so the digest of every other
        # statement is what it was before #405 (pinned from the unchanged engine).
        inp = with_unit_plan(replace(TestGolden2Abrechnungsspitze()._scenario(),
            paid_advances=(OwnerAdvanceInput(_U(21), Decimal("5000.00")), OwnerAdvanceInput(_U(22), Decimal("4200.00"))),
            plan_reserve=(OwnerAdvanceInput(_U(21), Decimal("100.00")),)))
        result = compute_weg_jahresabrechnung(inp)
        payload = build_weg_snapshot_payload(inp, result)
        assert "special_levies" not in payload["inputs"] and "levy_paid" not in payload["inputs"]
        assert all("levy_soll" not in o for o in payload["result"]["owners"])
        # The planned reserve input (#449), the Soll per unit with the units' Spitzen (#899) and the payment record
        # (#1062) are the only keys the payload has gained since: without them the digest is the one pinned for #405.
        assert payload["inputs"]["plan_reserve"] == [
            {"owner_profile_id": str(_U(21)), "plan_reserve_total": "100.00"}]
        legacy = {**payload,
                  "inputs": {k: v for k, v in payload["inputs"].items()
                             if k not in ("plan_reserve", "plan_units", "payment_record")},
                  "result": {k: v for k, v in payload["result"].items() if k != "units"}}
        assert canonical_sha256(legacy) == "6ad5676f5720d1d7c6cea5008ac5b8ed9a36f8b1f2c6cb875cdf764a92ef2a13"
        # Without the per-unit keys, as #449 shaped the payload.
        shaped = {**payload, "inputs": {k: v for k, v in payload["inputs"].items()
                                        if k not in ("plan_units", "payment_record")},
                  "result": {k: v for k, v in payload["result"].items() if k != "units"}}
        assert canonical_sha256(shaped) == "218cf2e999873337da598b7cebb82a50df175ce2764b0dfa2f8192956036fd1b"
        assert all(o.levy_soll == o.levy_paid == o.levy_balance == Decimal("0.00") for o in result.owners)


# ---------------------------------------------------------------------------
# #405: the allocation of a levy must name, per unit, the owners of its due date as the ownership
# rows are now. An ownership change recorded after the levy was created leaves the allocation with
# the previous owner; charging them would put the Soll on the wrong Spitze, so the calculation stops.
# Unit 2 (400 MEA): Bernd until 30.06.2025, Carla from 01.07.2025.
# ---------------------------------------------------------------------------
def _unit_2_sold(levies):
    inp = _roof_scenario(levies)
    return replace(inp, owner_periods=(
        inp.owner_periods[0],
        replace(inp.owner_periods[1], valid_to=date(2025, 6, 30)),
        replace(inp.owner_periods[1], owner_profile_id=CARLA, valid_from=date(2025, 7, 1))))


class TestGolden14LevyOwnerOnDueDate:
    def test_a_levy_allocated_to_the_seller_but_due_after_the_sale_is_refused(self):
        # Levy 5,000.00 due 01.10.2025, allocated while Bernd owned unit 2: Anna 3,000.00, Bernd 2,000.00.
        # On 01.10.2025 the rows name Carla for unit 2, so Bernd's 2,000.00 would be charged to the seller
        # (his Spitze off by -2,000.00) and Carla's stay missing (off by +2,000.00).
        due = date(2025, 10, 1)
        inp = _unit_2_sold([_levy(ANNA, "3000.00", due), _levy(BERND, "2000.00", due)])
        with pytest.raises(weg_engine.WegLevyOwnerError) as caught:
            compute_weg_jahresabrechnung(inp)
        assert (caught.value.levy_id, caught.value.unit_id, caught.value.unit_number, caught.value.due_date,
                caught.value.levy_amount) == (_U(50), _U(12), "2", due, Decimal("5000.00"))
        assert isinstance(caught.value, WegValidationError)

    def test_a_levy_due_before_the_sale_stays_with_the_seller(self):
        # The same sale, levy due 01.03.2025: Bernd owns unit 2 that day, so he keeps his 2,000.00.
        # Costs are not split by the sale in this scenario's dated plan, only the levy matters here.
        inp = _unit_2_sold([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")])
        r = compute_weg_jahresabrechnung(inp)
        assert [_owner_result(r, o).levy_soll for o in (ANNA, BERND, CARLA)] == [
            Decimal("3000.00"), Decimal("2000.00"), Decimal("0.00")]

    def test_a_levy_due_on_the_last_day_of_the_sellers_ownership_stays_with_the_seller(self):
        due = date(2025, 6, 30)
        r = compute_weg_jahresabrechnung(_unit_2_sold([_levy(ANNA, "3000.00", due), _levy(BERND, "2000.00", due)]))
        assert _owner_result(r, BERND).levy_soll == Decimal("2000.00")

    def test_a_levy_due_on_the_first_day_of_the_buyers_ownership_belongs_to_the_buyer(self):
        due = date(2025, 7, 1)
        r = compute_weg_jahresabrechnung(_unit_2_sold([_levy(ANNA, "3000.00", due), _levy(CARLA, "2000.00", due, unit=_U(12))]))
        assert [_owner_result(r, o).levy_soll for o in (BERND, CARLA)] == [Decimal("0.00"), Decimal("2000.00")]
        with pytest.raises(weg_engine.WegLevyOwnerError):
            compute_weg_jahresabrechnung(_unit_2_sold([_levy(ANNA, "3000.00", due), _levy(BERND, "2000.00", due)]))

    def test_every_co_owner_of_the_due_date_must_be_named(self):
        # Bernd and Dora own unit 2 (50 / 50) on the due date, but the allocation names only Bernd.
        inp = replace(_roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")]),
            owner_periods=(_roof_scenario().owner_periods[0],
                           replace(_roof_scenario().owner_periods[1], mea_share=Decimal("50")),
                           replace(_roof_scenario().owner_periods[1], owner_profile_id=DORA, mea_share=Decimal("50"))))
        with pytest.raises(weg_engine.WegLevyOwnerError) as caught:
            compute_weg_jahresabrechnung(inp)
        assert caught.value.unit_number == "2"

    def test_nobody_may_be_named_who_does_not_own_the_unit_on_the_due_date(self):
        # Allocation names Bernd and Dora for unit 2, but Dora does not own it.
        with pytest.raises(weg_engine.WegLevyOwnerError) as caught:
            compute_weg_jahresabrechnung(_roof_scenario(
                [_levy(ANNA, "3000.00"), _levy(BERND, "1000.00"), _levy(DORA, "1000.00")]))
        assert caught.value.unit_number == "2"

    def test_co_owners_who_are_all_named_calculate(self):
        inp = _roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "1000.00"), _levy(DORA, "1000.00")])
        inp = replace(inp, owner_periods=(inp.owner_periods[0],
            replace(inp.owner_periods[1], mea_share=Decimal("50")),
            replace(inp.owner_periods[1], owner_profile_id=DORA, mea_share=Decimal("50"))))
        assert [_owner_result(compute_weg_jahresabrechnung(inp), o).levy_soll for o in (BERND, DORA)] == [
            Decimal("1000.00"), Decimal("1000.00")]

    def test_a_unit_added_after_the_levy_does_not_block_the_settlement(self):
        # Unit 3 (a garage without MEA) was added after the levy was created, so the levy has no
        # allocation row for it; Carla owns it on the due date and has a Hausgeld Soll of 100.00.
        # The unit is not checked and bears no levy: Anna and Bernd keep 3,000.00 / 2,000.00 and
        # Spitze 0.00 / 0.00, Carla has levy Soll 0.00 and Spitze 0.00 - 100.00 = -100.00.
        inp = _roof_scenario([_levy(ANNA, "3000.00"), _levy(BERND, "2000.00")])
        inp = replace(inp,
            units=(*inp.units, UnitInput(id=_U(13), number="3", usage_type="WOHNUNG", mea=Decimal("0"))),
            owner_periods=(*inp.owner_periods, OwnerPeriodInput(
                unit_id=_U(13), owner_profile_id=CARLA, valid_from=date(2000, 1, 1), valid_to=None)),
            plan_advances=(*inp.plan_advances, OwnerAdvanceInput(CARLA, Decimal("100.00"))))
        r = compute_weg_jahresabrechnung(inp)
        assert _figures(r, ANNA) == (Decimal("7200.00"), Decimal("3000.00"), Decimal("0.00"))
        assert _figures(r, BERND) == (Decimal("4800.00"), Decimal("2000.00"), Decimal("0.00"))
        assert _figures(r, CARLA) == (Decimal("0.00"), Decimal("0.00"), Decimal("-100.00"))
        assert r.abrechnungsspitze_total == Decimal("-100.00")

    def test_a_unit_added_after_the_levy_does_not_excuse_the_units_it_names(self):
        # The levy still names unit 2's seller: unit 3's missing row changes nothing about unit 2.
        inp = _unit_2_sold([_levy(ANNA, "3000.00", date(2025, 10, 1)), _levy(BERND, "2000.00", date(2025, 10, 1))])
        inp = replace(inp,
            units=(*inp.units, UnitInput(id=_U(13), number="3", usage_type="WOHNUNG", mea=Decimal("0"))),
            owner_periods=(*inp.owner_periods, OwnerPeriodInput(
                unit_id=_U(13), owner_profile_id=DORA, valid_from=date(2000, 1, 1), valid_to=None)))
        with pytest.raises(weg_engine.WegLevyOwnerError) as caught:
            compute_weg_jahresabrechnung(inp)
        assert caught.value.unit_number == "2"

    def test_the_earliest_offending_levy_and_the_lowest_unit_are_named(self):
        early, late = date(2025, 5, 1), date(2025, 10, 1)
        inp = _unit_2_sold([_levy(ANNA, "3000.00", late, 52), _levy(BERND, "2000.00", late, 52),
                            _levy(ANNA, "30.00", early, 51, unit=_U(11)), _levy(CARLA, "20.00", early, 51, unit=_U(12))])
        with pytest.raises(weg_engine.WegLevyOwnerError) as caught:
            compute_weg_jahresabrechnung(inp)
        assert (caught.value.levy_id, caught.value.unit_number) == (_U(51), "2")

    def test_a_run_without_levies_is_not_checked(self):
        compute_weg_jahresabrechnung(_unit_2_sold([]))


# ===========================================================================
# Golden 15 (#899): the Abrechnungsspitze is computed per UNIT and goes to the owners of the unit on
# the key date, the last day of the settlement period (31.12.2025), not split by ownership days.
#   One unit of 1000 MEA, plan 12,000.00 (Hausgeld Soll 6,000.00 for each of two owners who owned it
#   half a year: Anna until 30.06. = 181 days, Bernd from 01.07. = 184 days).
#   Spitze of the unit = costs - 12,000.00. The old engine split the costs by the days of each owner:
#   costs 13,500.00 -> Anna 6,694.52 (Spitze +694.52), Bernd 6,805.48 (Spitze +805.48), Σ 1,500.00.
# ===========================================================================
def _sold_unit(cost, *, owners=None, advances=("6000.00", "6000.00"), **changes):
    """One unit (1000 MEA), one cost position, `owners` (id, from, to, share) with their Hausgeld Soll `advances`.

    The default is Anna until 30.06. and Bernd from 01.07., 6,000.00 each; the unit's Soll is their sum.
    """
    unit = _U(11)
    owners = owners or [(ANNA, date(2000, 1, 1), date(2025, 6, 30), None), (BERND, date(2025, 7, 1), None, None)]
    soll = tuple(Decimal(a) for a in advances)
    inp = WegSettlementInput(
        period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=(UnitInput(id=unit, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
        owner_periods=tuple(OwnerPeriodInput(unit_id=unit, owner_profile_id=o, valid_from=start, valid_to=end,
                                             mea_share=None if share is None else Decimal(share))
                            for o, start, end, share in owners),
        cost_positions=(WegCostPositionInput(
            cost_entry_id=_U(50), category_id=_U(99), category_code="GARTENPFLEGE", label="Gartenpflege",
            gross_amount=Decimal(cost), service_period_from=YEAR_START, service_period_to=YEAR_END,
            owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG"),),
        plan_advances=tuple(OwnerAdvanceInput(o[0], s) for o, s in zip(owners, soll)),
        plan_units=(UnitPlanInput(unit, sum(soll, Decimal("0.00"))),),
    )
    return replace(inp, **changes)


def _spitzen(result, *owners):
    return tuple(_owner_result(result, o).abrechnungsspitze for o in owners)


class TestGolden15SpitzePerUnit:
    @pytest.mark.parametrize("cost,spitze,old_split", [
        # Costs as planned: nothing to settle. Anna, who sold, has no Spitze at all.
        ("12000.00", "0.00", ("0.00", "0.00")),
        # Nachschuss 1,500.00 -- the old engine gave +694.52 for Anna and +805.48 for Bernd (Σ 1,500.00).
        ("13500.00", "1500.00", ("694.52", "805.48")),
        # Guthaben -1,200.00 -- the old engine gave -644.38 and -555.62 (Σ -1,200.00).
        ("10800.00", "-1200.00", ("-644.38", "-555.62")),
    ])
    def test_a_sold_units_spitze_is_one_amount_for_the_owner_on_the_key_date(self, cost, spitze, old_split):
        r = compute_weg_jahresabrechnung(_sold_unit(cost))
        assert _spitzen(r, ANNA, BERND) == (Decimal("0.00"), Decimal(spitze))
        # The total is what the day split added up to, to the cent.
        assert sum(map(Decimal, old_split)) == Decimal(spitze)
        assert r.abrechnungsspitze_total == Decimal(spitze)
        unit = r.units[0]
        assert (unit.unit_number, unit.key_date, unit.cost_total) == ("1", YEAR_END, Decimal(cost))
        assert (unit.plan_advance, unit.plan_reserve_soll, unit.levy_soll) == (Decimal("12000.00"), Decimal("0.00"), Decimal("0.00"))
        assert unit.abrechnungsspitze == Decimal(spitze)
        assert [(x.owner_profile_id, x.amount) for x in unit.recipients] == [(BERND, Decimal(spitze))]
        # Anna bears none of the costs; her own Hausgeld block is her own time.
        anna = _owner_result(r, ANNA)
        assert (anna.owner_cost_total, anna.plan_advance) == (Decimal("0.00"), Decimal("6000.00"))
        assert _owner_result(r, BERND).owner_cost_total == Decimal(cost)

    def test_the_payments_stay_in_each_owners_own_block_and_the_zahlbetrag_adds_the_spitze_received(self):
        # Anna paid 5,000.00 of her 6,000.00, Bernd paid 6,000.00; the Spitze of 1,500.00 is Bernd's.
        inp = replace(_sold_unit("13500.00"), paid_advances=(
            OwnerAdvanceInput(ANNA, Decimal("5000.00")), OwnerAdvanceInput(BERND, Decimal("6000.00"))))
        r = compute_weg_jahresabrechnung(inp)
        anna, bernd = _owner_result(r, ANNA), _owner_result(r, BERND)
        assert (anna.abrechnungsspitze, anna.account_balance, anna.payment_amount) == (
            Decimal("0.00"), Decimal("1000.00"), Decimal("1000.00"))
        assert (bernd.abrechnungsspitze, bernd.account_balance, bernd.payment_amount) == (
            Decimal("1500.00"), Decimal("0.00"), Decimal("1500.00"))

    def test_two_changes_in_a_year_give_the_spitze_to_the_last_owner(self):
        # Anna until 31.03. (Soll 3,000.00), Bernd 01.04.-30.09. (6,000.00), Carla from 01.10. (3,000.00).
        owners = [(ANNA, date(2000, 1, 1), date(2025, 3, 31), None), (BERND, date(2025, 4, 1), date(2025, 9, 30), None),
                  (CARLA, date(2025, 10, 1), None, None)]
        r = compute_weg_jahresabrechnung(_sold_unit("13500.00", owners=owners, advances=("3000.00", "6000.00", "3000.00")))
        assert _spitzen(r, ANNA, BERND, CARLA) == (Decimal("0.00"), Decimal("0.00"), Decimal("1500.00"))
        assert tuple(_owner_result(r, o).plan_advance for o in (ANNA, BERND, CARLA)) == (
            Decimal("3000.00"), Decimal("6000.00"), Decimal("3000.00"))
        assert [x.owner_profile_id for x in r.units[0].recipients] == [CARLA]

    def test_the_owner_on_the_last_day_receives_it_even_when_he_owned_it_for_one_day_only(self):
        owners = [(ANNA, date(2000, 1, 1), date(2025, 12, 30), None), (BERND, date(2025, 12, 31), None, None)]
        r = compute_weg_jahresabrechnung(_sold_unit("13500.00", owners=owners, advances=("11990.00", "10.00")))
        assert _spitzen(r, ANNA, BERND) == (Decimal("0.00"), Decimal("1500.00"))

    def test_the_owner_until_the_last_day_receives_it_and_the_buyer_of_the_next_day_does_not(self):
        owners = [(ANNA, date(2000, 1, 1), date(2025, 12, 31), None), (BERND, date(2026, 1, 1), None, None)]
        r = compute_weg_jahresabrechnung(_sold_unit("13500.00", owners=owners, advances=("12000.00",)))
        assert _spitzen(r, ANNA) == (Decimal("1500.00"),)
        assert [o.owner_profile_id for o in r.owners] == [ANNA]

    @pytest.mark.parametrize("cost,halves", [
        # No plan Soll, so the Spitze is the costs: 1,500.01 split 50 / 50.
        ("1500.01", ("750.01", "750.00")),
        ("1500.00", ("750.00", "750.00")),
        ("0.01", ("0.01", "0.00")),
    ])
    def test_co_owners_split_the_spitze_to_the_cent(self, cost, halves):
        owners = [(BERND, date(2000, 1, 1), None, "50"), (CARLA, date(2000, 1, 1), None, "50")]
        inp = replace(_sold_unit(cost, owners=owners, advances=("0.00", "0.00")), plan_advances=(), plan_units=())
        r = compute_weg_jahresabrechnung(inp)
        # The cent that cannot be split goes to the first co-owner of the cover (by owner id).
        assert _spitzen(r, BERND, CARLA) == tuple(map(Decimal, halves))
        assert sum(_spitzen(r, BERND, CARLA), Decimal("0.00")) == Decimal(cost)
        assert [x.amount for x in r.units[0].recipients] == list(map(Decimal, halves))

    def test_co_owners_with_unequal_shares_split_a_credit_to_the_cent(self):
        owners = [(BERND, date(2000, 1, 1), None, "60"), (CARLA, date(2000, 1, 1), None, "40")]
        inp = _sold_unit("999.99", owners=owners, advances=("2000.00", "0.00"))
        r = compute_weg_jahresabrechnung(inp)
        # Spitze 999.99 - 2,000.00 = -1,000.01: Bernd's exact share is -600.006, Carla's -400.004. The floors
        # -600.01 and -400.01 add up to -1,000.02, so one cent goes back to the larger remainder
        # (.004 of Bernd's floor, .006 of Carla's): Bernd -600.01, Carla -400.00.
        assert r.units[0].abrechnungsspitze == Decimal("-1000.01")
        assert _spitzen(r, BERND, CARLA) == (Decimal("-600.01"), Decimal("-400.00"))
        assert sum(_spitzen(r, BERND, CARLA), Decimal("0.00")) == Decimal("-1000.01")

    def test_an_owner_of_two_units_receives_two_spitzen_and_the_zahlbetrag_adds_both(self):
        # Anna owns units 1 (600 MEA) and 2 (400 MEA); costs 10,000.00 -> 6,000.00 / 4,000.00; Hausgeld Soll
        # 5,500.00 / 4,200.00: the Spitzen +500.00 and -200.00 stay two amounts, her own are +300.00 in all.
        base = TestGolden2Abrechnungsspitze()._scenario()
        inp = replace(base,
            owner_periods=tuple(replace(p, owner_profile_id=ANNA) for p in base.owner_periods),
            plan_advances=(OwnerAdvanceInput(ANNA, Decimal("9700.00")),),
            plan_units=(UnitPlanInput(_U(11), Decimal("5500.00")), UnitPlanInput(_U(12), Decimal("4200.00"))),
            paid_advances=(OwnerAdvanceInput(ANNA, Decimal("9000.00")),))
        r = compute_weg_jahresabrechnung(inp)
        assert [(u.unit_number, u.abrechnungsspitze) for u in r.units] == [("1", Decimal("500.00")), ("2", Decimal("-200.00"))]
        anna = _owner_result(r, ANNA)
        assert (anna.owner_cost_total, anna.plan_advance, anna.abrechnungsspitze) == (
            Decimal("10000.00"), Decimal("9700.00"), Decimal("300.00"))
        assert (anna.account_balance, anna.payment_amount) == (Decimal("700.00"), Decimal("1000.00"))
        assert r.abrechnungsspitze_total == Decimal("300.00")

    def test_a_unit_without_soll_has_its_costs_as_spitze_and_a_unit_without_anything_has_no_entry(self):
        # Unit 3 has a MEA of 0: no cost. Unit 2 has costs but no plan Soll. Unit 1 has both.
        base = TestGolden2Abrechnungsspitze()._scenario()
        units = (*base.units, UnitInput(id=_U(13), number="3", usage_type="WOHNUNG", mea=Decimal("0")))
        owners = (*base.owner_periods, OwnerPeriodInput(unit_id=_U(13), owner_profile_id=_U(23),
                                                       valid_from=date(2000, 1, 1), valid_to=None))
        inp = replace(base, units=units, owner_periods=owners,
                      plan_advances=(OwnerAdvanceInput(_U(21), Decimal("5500.00")),),
                      plan_units=(UnitPlanInput(_U(11), Decimal("5500.00")),))
        r = compute_weg_jahresabrechnung(inp)
        assert [(u.unit_number, u.cost_total, u.plan_advance, u.abrechnungsspitze) for u in r.units] == [
            ("1", Decimal("6000.00"), Decimal("5500.00"), Decimal("500.00")),
            ("2", Decimal("4000.00"), Decimal("0.00"), Decimal("4000.00"))]
        assert [o.owner_profile_id for o in r.owners] == [_U(21), _U(22)]

    def test_levy_and_planned_reserve_are_subtracted_and_added_per_unit(self):
        # Anna until 30.06., Bernd from 01.07.; costs 13,500.00, planned reserve 2,400.00 of the unit (all year),
        # Hausgeld Soll 12,000.00 (6,000.00 + 6,000.00), a levy of 3,000.00 due 01.03. allocated to Anna.
        # Spitze = 13,500.00 + 2,400.00 - 12,000.00 - 3,000.00 = 900.00, Bernd's. Anna keeps her own levy block.
        inp = replace(_sold_unit("13500.00"),
            plan_units=(UnitPlanInput(_U(11), Decimal("12000.00"), Decimal("2400.00")),),
            special_levies=(OwnerLevyInput(ANNA, _U(60), _U(11), date(2025, 3, 1), Decimal("3000.00")),),
            levy_paid=(OwnerAdvanceInput(ANNA, Decimal("3000.00")),))
        r = compute_weg_jahresabrechnung(inp)
        unit = r.units[0]
        assert (unit.cost_total, unit.plan_reserve_soll, unit.plan_advance, unit.levy_soll, unit.abrechnungsspitze) == (
            Decimal("13500.00"), Decimal("2400.00"), Decimal("12000.00"), Decimal("3000.00"), Decimal("900.00"))
        anna, bernd = _owner_result(r, ANNA), _owner_result(r, BERND)
        assert (anna.abrechnungsspitze, anna.levy_soll, anna.levy_paid, anna.levy_balance) == (
            Decimal("0.00"), Decimal("3000.00"), Decimal("3000.00"), Decimal("0.00"))
        assert (bernd.abrechnungsspitze, bernd.plan_reserve_soll, bernd.levy_soll, bernd.payment_amount) == (
            Decimal("900.00"), Decimal("2400.00"), Decimal("0.00"), None)

    def test_rounding_remainders_are_never_lost_between_the_units(self):
        # 100.00 over three units of equal MEA: 33.34 / 33.33 / 33.33; Hausgeld Soll 33.33 each (99.99):
        # the Spitzen are 0.01 / 0.00 / 0.00 -- exactly 100.00 - 99.99, no +-0.01 per owner (#401 had that).
        base = TestGolden2Abrechnungsspitze()._scenario()
        units = tuple(replace(base.units[0], id=_U(11 + i), number=str(i + 1), mea=Decimal("1")) for i in range(3))
        owners = tuple(replace(base.owner_periods[0], unit_id=_U(11 + i), owner_profile_id=_U(21 + i)) for i in range(3))
        inp = replace(base, units=units, owner_periods=owners,
                      cost_positions=(replace(base.cost_positions[0], gross_amount=Decimal("100.00")),),
                      plan_advances=tuple(OwnerAdvanceInput(_U(21 + i), Decimal("33.33")) for i in range(3)),
                      plan_units=tuple(UnitPlanInput(_U(11 + i), Decimal("33.33")) for i in range(3)))
        r = compute_weg_jahresabrechnung(inp)
        assert [u.cost_total for u in r.units] == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]
        assert _spitzen(r, _U(21), _U(22), _U(23)) == (Decimal("0.01"), Decimal("0.00"), Decimal("0.00"))
        assert r.abrechnungsspitze_total == Decimal("0.01") == r.cost_total - r.plan_advances_total

    def test_the_snapshot_freezes_the_units_and_the_soll_per_unit(self):
        inp = replace(_sold_unit("13500.00"), plan_units=(UnitPlanInput(_U(11), Decimal("12000.00"), Decimal("0.00")),))
        payload = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
        assert payload["inputs"]["plan_units"] == [
            {"unit_id": str(_U(11)), "plan_advance_total": "12000.00", "plan_reserve_total": "0.00"}]
        assert payload["result"]["units"] == [{
            "unit_id": str(_U(11)), "unit_number": "1", "key_date": "2025-12-31", "cost_total": "13500.00",
            "plan_reserve_soll": "0.00", "plan_advance": "12000.00", "levy_soll": "0.00",
            "abrechnungsspitze": "1500.00",
            "recipients": [{"owner_profile_id": str(BERND), "amount": "1500.00"}]}]
        # The owners' own figures stay where they were: Anna's Hausgeld Soll of her time, no Spitze.
        anna = next(o for o in payload["result"]["owners"] if o["owner_profile_id"] == str(ANNA))
        assert (anna["plan_soll"], anna["abrechnungsspitze"], anna["owner_cost_total"]) == ("6000.00", "0.00", "0.00")
        # Same input, same digest.
        assert canonical_sha256(payload) == canonical_sha256(build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp)))

    def test_the_hausgeld_soll_of_the_owners_and_of_the_units_must_add_up(self):
        inp = replace(_sold_unit("13500.00"), plan_units=(UnitPlanInput(_U(11), Decimal("12000.01")),))
        refusal = ("Das Hausgeld-Soll der Eigentümer (12.000,00 €) weicht vom Hausgeld-Soll der Einheiten "
                   "(12.000,01 €) ab. Bitte prüfen Sie den Wirtschaftsplan.")
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(inp)

    def test_a_soll_for_a_unit_that_is_not_in_the_property_or_given_twice_is_refused(self):
        refusal = "Der Wirtschaftsplan enthält ein Hausgeld-Soll für eine Einheit, die nicht zum Objekt gehört."
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(replace(_sold_unit("13500.00"), plan_units=(
                UnitPlanInput(_U(11), Decimal("11000.00")), UnitPlanInput(_U(99), Decimal("1000.00")))))
        refusal = "Für eine Einheit ist das Hausgeld-Soll doppelt enthalten."
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_weg_jahresabrechnung(replace(_sold_unit("13500.00"), plan_units=(
                UnitPlanInput(_U(11), Decimal("6000.00")), UnitPlanInput(_U(11), Decimal("6000.00")))))


# ===========================================================================
# Golden 11: a cost belongs to the year it was paid, heating and hot water to their
#   consumption period (issue #903, engine m4.15.0)
#   Expected values are computed by hand from the domain rule: a PAYMENT_YEAR position is
#   charged with what was paid inside the settlement period, whatever its service period;
#   a SERVICE_PERIOD position (heating, hot water, a legacy chain) keeps the day share of #403.
# ===========================================================================
def _paid(gross, paid, *, sp, dates, cost=50, code="GEBAEUDEVERSICHERUNG", before="0.00", funded="0.00",
          deducted_before="0.00", declared=None, key="MEA", cost_group="UMLAGEFAEHIG", caught="0.00"):
    """A PAYMENT_YEAR position: `paid` inside the period (`dates` are its bank lines, `declared` a declared date),
    `caught` what an earlier, already finalized year left uncharged."""
    return WegCostPositionInput(
        cost_entry_id=_U(cost), category_id=_U(99), category_code=code, label=code.title(),
        gross_amount=Decimal(gross), service_period_from=sp[0], service_period_to=sp[1],
        owner_distribution_key=key, cost_group=cost_group, charge_basis="PAYMENT_YEAR",
        paid_in_period=Decimal(paid), caught_up=Decimal(caught), evidence_dates=tuple(dates), declared_date=declared,
        declared_in_period=Decimal(paid) if declared else Decimal("0.00"),
        charged_before=Decimal(before), reserve_funded_amount=Decimal(funded),
        reserve_deducted_before=Decimal(deducted_before),
    )


def _by_service_period(gross, sp, *, cost=60, code="HEIZUNG_ZENTRAL"):
    return WegCostPositionInput(
        cost_entry_id=_U(cost), category_id=_U(98), category_code=code, label=code.title(),
        gross_amount=Decimal(gross), service_period_from=sp[0], service_period_to=sp[1],
        owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
    )


class TestGolden11PaymentYear:
    def _run(self, year, positions, *, units=None, owner_periods=None):
        if units is None:
            units = (UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        if owner_periods is None:
            owner_periods = (
                OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None),
            )
        return compute_weg_jahresabrechnung(WegSettlementInput(
            period_start=date(year, 1, 1), period_end=date(year, 12, 31),
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owner_periods, cost_positions=tuple(positions), plan_advances=(),
        ))

    def test_insurance_paid_in_2024_is_charged_whole_in_2024_and_not_in_2025(self):
        # 3.650,00 for 01.07.2024-30.06.2025, paid 15.07.2024: the old day share gave 1.840,00 / 1.810,00.
        sp = (date(2024, 7, 1), date(2025, 6, 30))
        r2024 = self._run(2024, [_paid("3650.00", "3650.00", sp=sp, dates=[date(2024, 7, 15)])])
        r2025 = self._run(2025, [])
        assert r2024.cost_total == Decimal("3650.00")
        assert r2025.cost_total == Decimal("0.00")
        line = _cost_line(_owner_result(r2024, _U(21)), "GEBAEUDEVERSICHERUNG")
        assert line.amount == Decimal("3650.00") and line.total_amount == Decimal("3650.00")
        assert (line.time_share_days, line.time_share_total_days) == (None, None)
        assert line.note == "gezahlt am 15.07.2024"

    def test_heating_follows_its_consumption_period_with_insurance_in_the_same_run(self):
        # Heizung zentral 7.665,00 for 01.10.2024-30.09.2025: 365 days at 21,00 EUR a day, 92 days in 2024 and 273 in 2025.
        insurance = _paid("3650.00", "3650.00", sp=(date(2024, 7, 1), date(2025, 6, 30)), dates=[date(2024, 7, 15)])
        heating = _by_service_period("7665.00", (date(2024, 10, 1), date(2025, 9, 30)))
        r2024 = self._run(2024, [insurance, heating])
        r2025 = self._run(2025, [heating])
        assert r2024.cost_total == Decimal("5582.00")  # 3650,00 + 92 * 21,00
        assert r2025.cost_total == Decimal("5733.00")  # 273 * 21,00
        assert _cost_line(_owner_result(r2024, _U(21)), "HEIZUNG_ZENTRAL").amount == Decimal("1932.00")
        assert (_cost_line(_owner_result(r2024, _U(21)), "HEIZUNG_ZENTRAL").time_share_days) == 92
        assert r2024.cost_total + r2025.cost_total - Decimal("3650.00") == Decimal("7665.00")

    def test_a_payment_in_two_instalments_across_the_year_end_gives_500_and_700(self):
        # Hausmeister 1.200,00 invoiced 10.12.2024: 500,00 paid 20.12.2024 and 700,00 paid 15.01.2025.
        sp = (date(2024, 12, 10), date(2024, 12, 10))
        r2024 = self._run(2024, [_paid("1200.00", "500.00", sp=sp, dates=[date(2024, 12, 20)], code="HAUSMEISTER")])
        r2025 = self._run(2025, [_paid("1200.00", "700.00", sp=sp, dates=[date(2025, 1, 15)], code="HAUSMEISTER",
                                        before="500.00")])
        assert (r2024.cost_total, r2025.cost_total) == (Decimal("500.00"), Decimal("700.00"))
        assert _cost_line(_owner_result(r2024, _U(21)), "HAUSMEISTER").note == (
            "gezahlt am 20.12.2024 (Zahlung 500,00 € von 1.200,00 €)")
        assert _cost_line(_owner_result(r2025, _U(21)), "HAUSMEISTER").note == (
            "gezahlt am 15.01.2025 (Zahlung 700,00 € von 1.200,00 €)")
        assert r2024.cost_total + r2025.cost_total == Decimal("1200.00")

    def test_invoiced_in_2024_and_paid_in_2025_is_charged_in_2025_only(self):
        # Gartenpflege 480,00 invoiced 28.12.2024, paid 08.01.2025; the service period lies in 2024.
        sp = (date(2024, 12, 28), date(2024, 12, 28))
        r2024 = self._run(2024, [])
        r2025 = self._run(2025, [_paid("480.00", "480.00", sp=sp, dates=[date(2025, 1, 8)], code="GARTENPFLEGE")])
        assert (r2024.cost_total, r2025.cost_total) == (Decimal("0.00"), Decimal("480.00"))
        assert _owner_result(r2025, _U(21)).owner_cost_total == Decimal("480.00")

    def test_a_declared_payment_is_charged_like_evidence_and_noted_as_a_declaration(self):
        sp = (date(2024, 12, 28), date(2024, 12, 28))
        result = self._run(2024, [_paid("480.00", "480.00", sp=sp, dates=[], code="GARTENPFLEGE",
                                        declared=date(2024, 12, 30))])
        line = _cost_line(_owner_result(result, _U(21)), "GARTENPFLEGE")
        assert (result.cost_total, line.note) == (Decimal("480.00"), "laut Erklärung gezahlt am 30.12.2024")

    def test_a_payment_above_what_the_statements_before_left_is_refused_naming_the_cost(self):
        # 1.200,00, 500,00 charged before, 800,00 paid now: 1.300,00 for a cost of 1.200,00.
        sp = (date(2024, 12, 10), date(2024, 12, 10))
        with pytest.raises(weg_engine.WegCostCapError) as refusal:
            self._run(2025, [_paid("1200.00", "800.00", sp=sp, dates=[date(2025, 1, 15)], code="HAUSMEISTER",
                                   before="500.00")])
        assert isinstance(refusal.value, WegValidationError)
        assert refusal.value.cost_entry_id == _U(50) and refusal.value.category_code == "HAUSMEISTER"
        assert (refusal.value.charged, refusal.value.charged_before) == (Decimal("800.00"), Decimal("500.00"))
        # Exactly what is left is fine: 700,00.
        assert self._run(2025, [_paid("1200.00", "700.00", sp=sp, dates=[date(2025, 1, 15)], before="500.00")]
                         ).cost_total == Decimal("700.00")

    def test_reserve_financing_is_deducted_from_the_payment_and_a_rest_in_the_next_year(self):
        # Repair 3.000,00 of which 1.000,00 from the reserve: 1.000,00 paid 10.11.2024 and 2.000,00 paid 10.02.2025.
        sp = (date(2024, 11, 1), date(2024, 11, 1))
        r2024 = self._run(2024, [_paid("3000.00", "1000.00", sp=sp, dates=[date(2024, 11, 10)], funded="1000.00",
                                       code="INSTANDSETZUNG")])
        r2025 = self._run(2025, [_paid("3000.00", "2000.00", sp=sp, dates=[date(2025, 2, 10)], funded="1000.00",
                                       before="1000.00", deducted_before="1000.00", code="INSTANDSETZUNG")])
        assert (r2024.cost_total, r2025.cost_total) == (Decimal("0.00"), Decimal("2000.00"))
        assert _owner_result(r2024, _U(21)).owner_cost_total == Decimal("0.00")
        assert _owner_result(r2025, _U(21)).owner_cost_total == Decimal("2000.00")

    def test_reserve_financing_above_the_first_payment_is_deducted_in_the_next_year(self):
        # 3.000,00 with 1.000,00 financing: 400,00 paid in 2024 (all of it financed), 2.600,00 in 2025 (600,00 financed).
        sp = (date(2024, 11, 1), date(2024, 11, 1))
        r2024 = self._run(2024, [_paid("3000.00", "400.00", sp=sp, dates=[date(2024, 11, 10)], funded="1000.00")])
        r2025 = self._run(2025, [_paid("3000.00", "2600.00", sp=sp, dates=[date(2025, 2, 10)], funded="1000.00",
                                       before="400.00", deducted_before="400.00")])
        assert (r2024.cost_total, r2025.cost_total) == (Decimal("0.00"), Decimal("2000.00"))
        assert r2024.cost_total + r2025.cost_total == Decimal("3000.00") - Decimal("1000.00")

    def test_two_consecutive_years_charge_exactly_what_was_paid_in_both(self):
        sp = (date(2024, 3, 1), date(2025, 2, 28))
        paid_2024, paid_2025 = Decimal("1234.57"), Decimal("2345.68")
        gross = paid_2024 + paid_2025
        r2024 = self._run(2024, [_paid(gross, paid_2024, sp=sp, dates=[date(2024, 3, 5), date(2024, 9, 5)])])
        r2025 = self._run(2025, [_paid(gross, paid_2025, sp=sp, dates=[date(2025, 1, 5)], before=paid_2024)])
        assert r2024.cost_total + r2025.cost_total == gross == Decimal("3580.25")

    def test_a_payment_year_amount_splits_over_units_to_the_cent(self):
        # 1.000,01 paid, units of 600 and 400 MEA: 600,006 and 400,004 -> 600,01 and 400,00.
        units = (UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("600")),
                 UnitInput(id=_U(12), number="2", usage_type="WOHNUNG", mea=Decimal("400")))
        owners = (OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None),
                  OwnerPeriodInput(unit_id=_U(12), owner_profile_id=_U(22), valid_from=date(2000, 1, 1), valid_to=None))
        result = self._run(2025, [_paid("1000.01", "1000.01", sp=(date(2025, 3, 1), date(2025, 3, 1)),
                                         dates=[date(2025, 3, 3)])], units=units, owner_periods=owners)
        shares = (_owner_result(result, _U(21)).owner_cost_total, _owner_result(result, _U(22)).owner_cost_total)
        assert shares == (Decimal("600.01"), Decimal("400.00"))
        assert sum(shares) == result.cost_total == Decimal("1000.01")

    def test_a_payment_year_position_needs_no_service_period_inside_the_year(self):
        # Paid in 2025 for a service period that ended in 2023: no overlap error, the payment decides.
        result = self._run(2025, [_paid("100.00", "100.00", sp=(date(2023, 1, 1), date(2023, 12, 31)),
                                         dates=[date(2025, 5, 5)])])
        assert result.cost_total == Decimal("100.00")

    def test_an_unknown_charge_basis_is_refused(self):
        position = replace(_paid("100.00", "100.00", sp=(date(2025, 1, 1), date(2025, 1, 1)), dates=[]), charge_basis="PAID")
        with pytest.raises(WegValidationError):
            self._run(2025, [position])

    def test_the_snapshot_freezes_what_later_statements_need_only_for_a_payment_year_position(self):
        paid = _paid("3000.00", "1000.00", sp=(date(2024, 11, 1), date(2024, 11, 1)), dates=[date(2024, 11, 10)],
                     funded="1000.00")
        heating = _by_service_period("7665.00", (date(2024, 10, 1), date(2025, 9, 30)))
        inp = WegSettlementInput(
            period_start=date(2024, 1, 1), period_end=date(2024, 12, 31),
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=(UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
            owner_periods=(OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1),
                                            valid_to=None),),
            cost_positions=(paid, heating), plan_advances=(),
        )
        payload = build_weg_snapshot_payload(with_unit_plan(inp), compute_weg_jahresabrechnung(inp))
        by_code = {p["category_code"]: p for p in payload["inputs"]["cost_positions"]}
        frozen = by_code["GEBAEUDEVERSICHERUNG"]
        assert (frozen["charge_basis"], frozen["paid_in_period"], frozen["declared_in_period"], frozen["caught_up"],
                frozen["reserve_deducted"], frozen["evidence_dates"], frozen["declared_date"],
                frozen["charged_before"], frozen["reserve_deducted_before"]) == (
            "PAYMENT_YEAR", "1000.00", "0.00", "0.00", "1000.00", ["2024-11-10"], None, "0.00", "0.00")
        assert "charge_basis" not in by_code["HEIZUNG_ZENTRAL"] and "paid_in_period" not in by_code["HEIZUNG_ZENTRAL"]

    def test_a_legacy_chain_keeps_the_day_share_for_its_remaining_days(self):
        # Insurance 3.650,00 for 01.07.2024-30.06.2025 charged by days (10,00 EUR a day): 184 days = 1.840,00 in 2024 and
        # 181 days = 1.810,00 in 2025, 3.650,00 in total: never 0,00 in 2025 and never 3.650,00 twice.
        chain = _by_service_period("3650.00", (date(2024, 7, 1), date(2025, 6, 30)), cost=50, code="GEBAEUDEVERSICHERUNG")
        r2024, r2025 = self._run(2024, [chain]), self._run(2025, [chain])
        assert (r2024.cost_total, r2025.cost_total) == (Decimal("1840.00"), Decimal("1810.00"))
        assert r2024.cost_total + r2025.cost_total == Decimal("3650.00")
        assert _cost_line(_owner_result(r2025, _U(21)), "GEBAEUDEVERSICHERUNG").time_share_days == 181

    def test_a_payment_of_a_closed_year_that_its_statement_did_not_charge_is_caught_up_with_its_own_date(self):
        # Insurance 1.200,00 for calendar 2025 paid 15.12.2024; 2024 was finalized without it. The 2025 statement has
        # Gartenpflege 7.000,00 paid in 2025 and charges the 1.200,00 as well: 8.200,00, not 7.000,00.
        sp = (date(2025, 1, 1), date(2025, 12, 31))
        caught = _paid("1200.00", "0.00", sp=sp, dates=[date(2024, 12, 15)], caught="1200.00")
        garden = _paid("7000.00", "7000.00", sp=sp, dates=[date(2025, 6, 3)], code="GARTENPFLEGE", cost=51)
        result = self._run(2025, [caught, garden])
        assert result.cost_total == Decimal("8200.00")
        line = _cost_line(_owner_result(result, _U(21)), "GEBAEUDEVERSICHERUNG")
        assert (line.amount, line.note) == (Decimal("1200.00"), "gezahlt am 15.12.2024")

    def test_a_caught_up_payment_counts_against_the_cap_with_what_statements_charged_before(self):
        # 1.200,00 with 500,00 charged before: 700,00 left, whether paid in the period or caught up from a closed year.
        sp = (date(2025, 1, 1), date(2025, 12, 31))
        assert self._run(2025, [_paid("1200.00", "0.00", sp=sp, dates=[date(2024, 12, 15)], caught="700.00",
                                      before="500.00")]).cost_total == Decimal("700.00")
        with pytest.raises(weg_engine.WegCostCapError) as refusal:
            self._run(2025, [_paid("1200.00", "100.00", sp=sp, dates=[date(2025, 2, 1)], caught="700.00", before="500.00")])
        assert (refusal.value.charged, refusal.value.charged_before) == (Decimal("800.00"), Decimal("500.00"))

    def test_a_cost_charged_on_a_declaration_and_paid_by_a_bank_line_later_is_refused_by_the_cap(self):
        # Gartenpflege 480,00: 480,00 declared as paid on 30.12.2024 and charged in 2024; the bank line of 08.01.2025 is
        # assigned afterwards. 2025 would charge 480,00 on top of 480,00 charged before: 960,00 for a cost of 480,00.
        sp = (date(2024, 12, 28), date(2024, 12, 28))
        with pytest.raises(weg_engine.WegCostCapError) as refusal:
            self._run(2025, [_paid("480.00", "480.00", sp=sp, dates=[date(2025, 1, 8)], code="GARTENPFLEGE", before="480.00")])
        assert (refusal.value.gross_amount, refusal.value.charged, refusal.value.charged_before) == (
            Decimal("480.00"), Decimal("480.00"), Decimal("480.00"))

    def test_the_snapshot_freezes_what_a_position_caught_up(self):
        sp = (date(2025, 1, 1), date(2025, 12, 31))
        inp = WegSettlementInput(
            period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=(UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
            owner_periods=(OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1),
                                            valid_to=None),),
            cost_positions=(_paid("1200.00", "0.00", sp=sp, dates=[date(2024, 12, 15)], caught="1200.00"),), plan_advances=(),
        )
        payload = build_weg_snapshot_payload(with_unit_plan(inp), compute_weg_jahresabrechnung(inp))
        frozen = payload["inputs"]["cost_positions"][0]
        assert (frozen["paid_in_period"], frozen["caught_up"], frozen["evidence_dates"]) == ("0.00", "1200.00", ["2024-12-15"])



# ===========================================================================
# Golden 16 (#747): ownership rows of a unit, the owners of the key date and their cents.
#   Since #899 a unit's amount goes to the owners of the unit on the key date (31.12.2025), so a gap
#   or an overlap inside the year moves no amount and several rows of one owner are never rounded one
#   by one: the unit's amount is split once among the owners of that day, cents by largest remainder
#   (ADR-0005) in the order of the cover (start, owner id). The owner decision of #747 (option B): the
#   statement refuses only a unit whose ONE owner on the key date has a stored MEA-Anteil that is
#   neither empty, 1 nor 100; a sole owner of any other span weighs 1 whatever the share says.
#   All values by hand, cost 1,000.00 by MEA unless stated.
# ===========================================================================
def _rows_scenario(meas, rows, *, cost="1000.00"):
    """Units 1, 2, ... with the MEA of `meas`; `rows` are (unit number, owner, share, valid from, valid to).

    One cost by MEA over the whole year; every owner of a unit on the key date bears its share of it.
    """
    units = tuple(UnitInput(id=_U(10 + i), number=str(i + 1), usage_type="WOHNUNG", mea=Decimal(m))
                  for i, m in enumerate(meas))
    owners = tuple(OwnerPeriodInput(unit_id=_U(10 + int(number) - 1), owner_profile_id=owner, valid_from=start,
                                    valid_to=end, mea_share=None if share is None else Decimal(share))
                   for number, owner, share, start, end in rows)
    return WegSettlementInput(
        period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=units, owner_periods=owners, plan_advances=(),
        cost_positions=(WegCostPositionInput(
            cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER", label="Grundsteuer",
            gross_amount=Decimal(cost), service_period_from=YEAR_START, service_period_to=YEAR_END,
            owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG"),),
    )


EVER = date(2000, 1, 1)


class TestGolden16OwnershipRows:
    # ----- a gap in the co-owner list (issue case 1) -----------------------------------------------------
    def test_a_gap_inside_the_year_changes_no_amount(self):
        # Unit 2 (500 of 1000 MEA): Bernd 50 until 30.06., Dora 50 from 01.08., Carla 50 all year. In July Carla is
        # the only owner and weighs 1 (a sole owner is not sum-checked there); on 31.12. Carla and Dora own the unit
        # 50 / 50: 250.00 each. Anna owns unit 1 alone: 500.00. Bernd left in June and bears nothing.
        r = compute_weg_jahresabrechnung(_rows_scenario(("500", "500"), [
            ("1", ANNA, None, EVER, None),
            ("2", BERND, "50", EVER, date(2025, 6, 30)),
            ("2", CARLA, "50", EVER, None),
            ("2", DORA, "50", date(2025, 8, 1), None),
        ]))
        assert [o.owner_profile_id for o in r.owners] == [ANNA, CARLA, DORA]
        assert _owner_costs(r, ANNA, CARLA, DORA) == (Decimal("500.00"), Decimal("250.00"), Decimal("250.00"))
        assert r.cost_total == Decimal("1000.00")

    def test_a_gap_that_reaches_the_key_date_refuses_naming_unit_owner_and_period(self):
        # Dora's row ends 30.11., Carla alone keeps her stored 50: from 01.12. to the key date she would bear all of
        # unit 2, 500.00 instead of the 250.00 of the same unit with Dora. The data is a co-owner list with a gap or a
        # buy-out with a stale share; either way the amount is not decided by the engine.
        with pytest.raises(weg_engine.WegSoleOwnerShareError) as caught:
            compute_weg_jahresabrechnung(_rows_scenario(("500", "500"), [
                ("1", ANNA, None, EVER, None),
                ("2", CARLA, "50", EVER, None),
                ("2", DORA, "50", EVER, date(2025, 11, 30)),
            ]))
        exc = caught.value
        assert isinstance(exc, WegValidationError)
        assert (exc.unit_id, exc.unit_number, exc.owner_profile_id) == (_U(11), "2", CARLA)
        assert (exc.span_start, exc.span_end, exc.mea_share) == (date(2025, 12, 1), YEAR_END, Decimal("50"))

    @pytest.mark.parametrize("share", ["0.5", "7", "50", "0", "-1", "99.999999", "100.000001", "1.000001", "1000"])
    def test_a_sole_owner_on_the_key_date_with_a_share_other_than_empty_one_or_hundred_is_refused(self, share):
        with pytest.raises(weg_engine.WegSoleOwnerShareError) as caught:
            compute_weg_jahresabrechnung(_co_owner_scenario(
                [_whole_year(BERND, "50"), _whole_year(CARLA, "50")], unit1_share=share))
        exc = caught.value
        assert (exc.unit_number, exc.owner_profile_id, exc.mea_share) == ("1", ANNA, Decimal(share))
        assert (exc.span_start, exc.span_end) == (YEAR_START, YEAR_END)

    @pytest.mark.parametrize("share", [None, "1", "100", "1.000000", "100.000000"])
    def test_a_sole_owner_on_the_key_date_with_an_empty_one_or_hundred_share_bears_the_whole_unit(self, share):
        r = compute_weg_jahresabrechnung(_co_owner_scenario(
            [_whole_year(BERND, "50"), _whole_year(CARLA, "50")], unit1_share=share))
        assert _owner_costs(r, ANNA, BERND, CARLA) == (Decimal("500.00"), Decimal("250.00"), Decimal("250.00"))

    def test_a_sole_owner_with_a_stale_share_before_the_key_date_weighs_one_and_is_not_refused(self):
        # Anna holds the unit alone with a stored 0.5 until 30.06.; Bernd, sole from 01.07., has no share: the owner
        # of the key date carries the unit, the earlier span is not checked (owner decision on #747: only the span
        # that contains the key date).
        r = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, "0.5", EVER, date(2025, 6, 30)),
            ("1", BERND, None, date(2025, 7, 1), None),
        ]))
        assert [o.owner_profile_id for o in r.owners] == [BERND]
        assert _owner_costs(r, BERND) == (Decimal("1000.00"),)

    def test_a_sole_owner_who_takes_over_on_the_key_date_is_checked_and_the_seller_is_not(self):
        # Anna (stale 50) until 30.12.; Bernd from 31.12., the key date: his share decides, hers is not looked at.
        ok = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, "50", EVER, date(2025, 12, 30)), ("1", BERND, "100", date(2025, 12, 31), None)]))
        assert [o.owner_profile_id for o in ok.owners] == [BERND]
        assert _owner_costs(ok, BERND) == (Decimal("1000.00"),)
        with pytest.raises(weg_engine.WegSoleOwnerShareError) as caught:
            compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
                ("1", ANNA, None, EVER, date(2025, 12, 30)), ("1", BERND, "50", date(2025, 12, 31), None)]))
        exc = caught.value
        assert (exc.owner_profile_id, exc.span_start, exc.span_end) == (BERND, YEAR_END, YEAR_END)

    def test_a_seller_with_a_stale_share_who_owns_until_the_key_date_is_refused(self):
        # The row ends on 31.12. itself: Anna is the owner of the key date, and her 50 is stale.
        with pytest.raises(weg_engine.WegSoleOwnerShareError) as caught:
            compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
                ("1", ANNA, "50", EVER, YEAR_END), ("1", BERND, None, date(2026, 1, 1), None)]))
        assert caught.value.owner_profile_id == ANNA

    def test_two_co_owners_on_the_key_date_are_no_sole_owner_whatever_share_a_former_sole_owner_had(self):
        # Anna alone with a stored 7 until 31.03.; Bernd 0.6 and Carla 0.4 from 01.04.: 600.00 / 400.00.
        r = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, "7", EVER, date(2025, 3, 31)),
            ("1", BERND, "0.6", date(2025, 4, 1), None), ("1", CARLA, "0.4", date(2025, 4, 1), None)]))
        assert _owner_costs(r, BERND, CARLA) == (Decimal("600.00"), Decimal("400.00"))

    # ----- two overlapping rows of the same owner (issue case 2) ---------------------------------------
    @pytest.mark.parametrize("first,second", [(None, None), ("1", "1"), ("0.5", "0.5"), ("100", None)])
    def test_two_overlapping_rows_of_the_same_owner_are_refused_as_an_overlap_not_as_a_co_ownership(self, first, second):
        with pytest.raises(weg_engine.WegOwnerOverlapError) as caught:
            compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
                ("1", ANNA, first, EVER, None), ("1", ANNA, second, date(2025, 3, 1), date(2025, 9, 30))]))
        exc = caught.value
        assert isinstance(exc, WegValidationError) and not isinstance(exc, weg_engine.WegShareSumError)
        assert (exc.unit_id, exc.unit_number, exc.owner_profile_id) == (_U(10), "1", ANNA)
        assert (exc.period_start, exc.period_end) == (date(2025, 3, 1), date(2025, 9, 30))
        assert "MEA-Anteil" not in str(exc) and "Miteigentümer" not in str(exc)

    def test_an_overlap_of_one_owner_is_refused_while_other_co_owners_are_active_too(self):
        with pytest.raises(weg_engine.WegOwnerOverlapError) as caught:
            compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
                ("1", ANNA, "0.5", EVER, None), ("1", BERND, "0.5", EVER, None),
                ("1", BERND, "0.1", date(2025, 6, 1), date(2025, 6, 30))]))
        exc = caught.value
        assert (exc.owner_profile_id, exc.period_start, exc.period_end) == (BERND, date(2025, 6, 1), date(2025, 6, 30))

    def test_consecutive_rows_of_the_same_owner_are_no_overlap(self):
        r = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, None, EVER, date(2025, 6, 30)), ("1", ANNA, None, date(2025, 7, 1), None)]))
        assert _owner_costs(r, ANNA) == (Decimal("1000.00"),)

    # ----- several rows of one owner, rounded once per owner (issue case 3) -------------------------
    def test_an_owner_with_several_rows_is_charged_the_share_of_the_key_date_not_a_sum_of_rounded_rows(self):
        # Anna 0.7 / Bernd 0.3 until 30.06., then Anna 30 / Bernd 70 from 01.07. (each owner holds two rows).
        # By days Anna's exact amount was 1,000.00 * (181 * 0.7 + 184 * 0.3) / 365 = 498.356 and Bernd's 501.644;
        # since #899 the unit goes to the owners of 31.12.: 30 / 70 of 1,000.00 = 300.00 / 700.00, one split, no
        # rounding per row.
        r = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, "0.7", EVER, date(2025, 6, 30)), ("1", BERND, "0.3", EVER, date(2025, 6, 30)),
            ("1", ANNA, "30", date(2025, 7, 1), None), ("1", BERND, "70", date(2025, 7, 1), None)]))
        assert _owner_costs(r, ANNA, BERND) == (Decimal("300.00"), Decimal("700.00"))
        assert r.cost_total == Decimal("1000.00")
        assert [(x.owner_profile_id, x.amount) for x in r.units[0].recipients] == [
            (ANNA, Decimal("300.00")), (BERND, Decimal("700.00"))]

    def test_the_cent_of_a_split_goes_to_the_larger_remainder_once_per_owner(self):
        # 1,000.01 by 30 / 70: exact 300.003 and 700.007 -> 300.00 + 700.00, the cent to the larger remainder (Bernd).
        r = compute_weg_jahresabrechnung(_rows_scenario(("1000",), [
            ("1", ANNA, "0.7", EVER, date(2025, 6, 30)), ("1", BERND, "0.3", EVER, date(2025, 6, 30)),
            ("1", ANNA, "30", date(2025, 7, 1), None), ("1", BERND, "70", date(2025, 7, 1), None)],
            cost="1000.01"))
        assert _owner_costs(r, ANNA, BERND) == (Decimal("300.00"), Decimal("700.01"))
        assert r.cost_total == Decimal("1000.01")

    @pytest.mark.parametrize("cost,units,anna,bernd", [
        # Units 3 / 3 / 4 of 10 MEA: 100.01 -> 30.003 / 30.003 / 40.004 -> 30.00 / 30.00 / 40.01 (the cent to the
        # larger remainder, unit 3). Unit 3 is owned by Anna and Bernd 50 / 50: 20.005 each -> 20.00 + 20.00 and
        # the cent to Anna (equal remainders: the first of the cover, Anna 21 before Bernd 22).
        # Anna: unit 1 30.00 + 20.01 = 50.01; Bernd: unit 2 30.00 + 20.00 = 50.00; together 100.01.
        ("100.01", ("30.00", "30.00", "40.01"), "50.01", "50.00"),
        # The credit mirrors it (floor toward minus infinity, ADR-0005): -100.01 -> -30.00 / -30.00 / -40.01;
        # unit 3: -20.005 each -> -20.01 + -20.01 and the cent back to Anna: -20.00 / -20.01.
        # Anna -30.00 + -20.00 = -50.00; Bernd -30.00 + -20.01 = -50.01; together -100.01.
        ("-100.01", ("-30.00", "-30.00", "-40.01"), "-50.00", "-50.01"),
    ])
    def test_owners_of_several_units_and_credits_add_up_to_the_position_to_the_cent(self, cost, units, anna, bernd):
        r = compute_weg_jahresabrechnung(_rows_scenario(("3", "3", "4"), [
            ("1", ANNA, None, EVER, None), ("2", BERND, None, EVER, None),
            ("3", ANNA, "50", EVER, None), ("3", BERND, "50", EVER, None)], cost=cost))
        assert _owner_costs(r, ANNA, BERND) == (Decimal(anna), Decimal(bernd))
        assert [u.cost_total for u in r.units] == [Decimal(u) for u in units]
        assert r.cost_total == Decimal(cost)
        assert sum(_owner_costs(r, ANNA, BERND), Decimal("0.00")) == Decimal(cost)


class TestGolden17Blocks:
    def scenario(self, *, costs='1000', share='50', change=None, reserve=False, levy=False, paid=480, year=2026):
        from app.engine.types import OwnerLevyInput, WegBlockInput
        from app.engine.unit_account import Block
        from datetime import timedelta

        base = TestGolden1MeaTrivial()._scenario()
        start, end, since = date(year, 1, 1), date(year, 12, 31), date(2020, 1, 1)
        units = tuple(replace(u, mea=Decimal(m)) for u, m in zip(base.units, [400, 400, 200]))
        a, bc, b = [Block(u.id, since) for u in units]
        groups = {a: (_U(21),), bc: (_U(22), _U(23)), b: (_U(22),)}
        advance = Decimal(600 if reserve else 480)
        soll = {a: advance, bc: advance, b: advance / 2}
        payments = {a: advance, bc: Decimal(paid), b: advance / 2}
        history = [OwnerPeriodInput(k.unit_id, owner, since, change - timedelta(days=1) if change and k == bc else None,
                                    (Decimal(share) if owner == _U(22) else 100 - Decimal(share)) if k == bc else None)
                   for k, ids in groups.items() for owner in ids]
        levies = tuple(OwnerLevyInput(owner, _U(80), k.unit_id, date(year, 6, 1), Decimal(400 if k == a else 200))
                       for k, ids in groups.items() for owner in ids) if levy else ()
        if change:
            d = Block(bc.unit_id, change)
            groups[d] = (_U(24),)
            history.append(OwnerPeriodInput(d.unit_id, _U(24), change, None))
            soll[d] = advance if change == start else advance / 2
            if change == start:
                del soll[bc]
            else:
                soll[bc] = advance / 2
                payments[d] = Decimal(290)
        blocks = WegBlockInput(hausgeld_soll=soll, paid=payments, owners=groups, record_blocks=frozenset(payments),
                               levy_paid={bc: Decimal(200), b: Decimal(200)} if levy else {},
                               reserve_paid={bc: Decimal(10 if change else 120)} if reserve else {})
        return replace(base, units=units, owner_periods=tuple(history), period_start=start, period_end=end,
                       cost_positions=(replace(base.cost_positions[0], gross_amount=Decimal(costs),
                                               service_period_from=start, service_period_to=end),),
                       plan_units=tuple(UnitPlanInput(u.id, amount, amount / 5 if reserve else Decimal(0))
                                        for u, amount in zip(units, (advance, advance, advance / 2))),
                       plan_advances=(OwnerAdvanceInput(_U(21), advance), OwnerAdvanceInput(_U(22), advance),
                                      OwnerAdvanceInput(_U(23), advance / 2)),
                       special_levies=levies, blocks=blocks, engine_version='m4.20.0')

    def test_e1_full_costs_and_negative_spitze_once_per_unit(self):
        inp = self.scenario()
        r = weg_engine.compute_weg_jahresabrechnung(inp)
        assert not r.owners
        assert [(x.owner_cost_total, x.plan_advance, x.abrechnungsspitze, x.paid_advances,
                 x.account_balance, x.payment_amount) for x in r.blocks] == [
                     (400, 480, -80, 480, 0, -80), (400, 480, -80, 480, 0, -80), (200, 240, -40, 240, 0, -40)]
        assert (r.cost_total, r.plan_advances_total, r.abrechnungsspitze_total) == (1000, 1200, -200)
        p = build_weg_snapshot_payload(inp, r)
        assert 'owners' not in p['result']
        assert p['result']['blocks'][1]['owner_profile_ids'] == [str(_U(22)), str(_U(23))]
        assert all('recipients' not in u and u['since'] == '2020-01-01' for u in p['result']['units'])
        assert all('owner_profile_id' not in c and c['since'] == '2020-01-01' for c in p['computation'])

    def test_e2_uneven_shares_do_not_split_the_cent(self):
        r = weg_engine.compute_weg_jahresabrechnung(self.scenario(costs='1234.57', share='33.333'))
        assert [[line.amount for line in x.cost_lines] for x in r.blocks] == [
            [Decimal('493.83')], [Decimal('493.83')], [Decimal('246.91')]]

    def test_e3_levy_due_once_and_paid_across_units(self):
        r = weg_engine.compute_weg_jahresabrechnung(self.scenario(levy=True))
        assert (r.blocks[1].levy_soll, r.blocks[1].abrechnungsspitze, r.abrechnungsspitze_total) == (400, -480, -1200)
        assert [x.levy_paid for x in r.blocks] == [0, 200, 200]

    def test_e4_joint_reserve(self):
        x = weg_engine.compute_weg_jahresabrechnung(self.scenario(reserve=True, paid=600)).blocks[1]
        assert (x.subtotal_reserve, x.plan_reserve_soll, x.payment_amount) == (120, 120, -80)

    def test_e5_only_the_buyer_receives_costs_and_spitze(self):
        r = weg_engine.compute_weg_jahresabrechnung(self.scenario(change=date(2026, 7, 1), paid=320))
        assert [(x.plan_advance, x.paid_advances, x.account_balance, x.owner_cost_total, x.abrechnungsspitze,
                 x.payment_amount) for x in r.blocks[1:3]] == [(240, 320, -80, 0, 0, -80), (240, 290, -50, 400, -80, -130)]

    def test_e6_former_group_paid_in_full(self):
        x = weg_engine.compute_weg_jahresabrechnung(self.scenario(change=date(2026, 1, 1), reserve=True, paid=170)).blocks[1]
        assert (x.plan_advance, x.paid_advances, x.payment_amount, x.subtotal_reserve) == (0, 170, -170, 10)
        assert x.reserve_notice

    def test_e7_refund_and_its_reversal(self):
        x = weg_engine.compute_weg_jahresabrechnung(self.scenario(paid=480-50)).blocks[1]
        assert (x.paid_advances, x.account_balance, x.payment_amount) == (430, 50, -30)
        assert weg_engine.compute_weg_jahresabrechnung(self.scenario(year=2027, paid=50)).blocks[1].paid_advances == 50

    @pytest.mark.parametrize('version,digest', [
        ('m4.9.0', '7bad880aa51bfde995b93a696931cba7f7c26afeacfef6d41ce57818779e4420'),
        ('m4.18.0', '0c5e776a733d3352c1c63d77c5c2916c9a8f60f39153926ed755f39d960c670d'),
        ('m4.19.0', '2deea45f5e60c16e4065c2ba861daaebc93649cda4a3bf3bbad7d951dc04d4df')])
    def test_legacy_digest(self, version, digest):
        inp = replace(TestGolden1MeaTrivial()._scenario(), engine_version=version)
        assert canonical_sha256(build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))) == digest


@pytest.mark.parametrize('case', ['P1', 'P2', 'P3', 'P4', 'P5', 'P6'])
def test_decided_reserve_cash(case):
    from app.engine.payment_blocks import reserve_paid_by_block, spread
    from tests.weg_block_rows import BC, B3

    mid = _U(2)
    weights = {BC: Decimal(20), B3: Decimal(-10)}
    row = dict(kind='CONTRIBUTION', amount='10.00', payment_id=str(mid))
    if case == 'P6':
        assert min(weights.values()) < 0 < max(weights.values())
        with pytest.raises(ValueError):
            spread(Decimal(10), weights)
        return
    if case == 'P2':
        row['amount'] = '0.00'
        weights = {}
        assert not Decimal(row['amount']) and not weights
    elif case == 'P3':
        weights = {BC: Decimal(10)}
        assert sum(weights.values()) == Decimal(row['amount'])
    elif case == 'P4':
        row['amount'] = '3.33'
        weights = {BC: Decimal(6), B3: Decimal(3)}
        assert sum(weights.values()) != Decimal(row['amount'])
    elif case == 'P5':
        del row['payment_id']
        assert 'unit_id' not in row and 'payment_id' not in row
    else:
        assert sum(weights.values()) == Decimal(row['amount']) and weights[B3] < 0
    decisions = {mid: weights} if weights else {}
    if case in ('P4', 'P5'):
        with pytest.raises(RuntimeError, match=str(mid) if case == 'P4' else None):
            reserve_paid_by_block([row], decisions)
    else:
        assert reserve_paid_by_block([row], decisions) == weights


def test_levy_only_unit_and_idle_unit_after_a_chain_of_ownership_changes():
    from app.engine.types import OwnerLevyInput
    from app.engine.unit_account import Block

    base = TestGolden17Blocks().scenario()
    unit = base.units[1].id
    sellers = Block(unit, date(2020, 1, 1))
    middle = Block(unit, date(2026, 6, 1))
    buyers = Block(unit, date(2026, 12, 31))
    history = tuple(o for o in base.owner_periods if o.unit_id != unit) + (
        OwnerPeriodInput(unit, _U(22), sellers.since, date(2026, 5, 31)),
        OwnerPeriodInput(unit, _U(24), middle.since, date(2026, 12, 30)),
        OwnerPeriodInput(unit, _U(22), buyers.since, None))
    groups = {sellers: (_U(22),), middle: (_U(24),), buyers: (_U(22),)}
    inputs = replace(base.blocks, owners=groups, hausgeld_soll={}, paid={}, record_blocks=frozenset())
    inp = replace(base, owner_periods=history, cost_positions=(), plan_units=(), plan_advances=(), blocks=inputs,
                  special_levies=(OwnerLevyInput(_U(24), _U(80), unit, middle.since, Decimal(400)),))
    r = weg_engine.compute_weg_jahresabrechnung(inp)
    assert [(b.since, b.levy_soll, b.abrechnungsspitze, b.payment_amount) for b in r.blocks] == [
        (middle.since, 400, 0, 400), (buyers.since, 0, -400, -400)]
    assert [u.unit_id for u in r.units] == [unit]


@pytest.mark.parametrize('change', [None, date(2026, 7, 1)], ids=['E1', 'E5'])
def test_key_date_recipients(change):
    inp = TestGolden17Blocks().scenario(change=change, paid=320 if change else 480)
    result = compute_weg_jahresabrechnung(inp)
    assert len(result.units) == 3
    for unit in result.units:
        block, = [b for b in result.blocks if (b.unit_id, b.since) == (unit.unit_id, unit.since)]
        assert not unit.recipients
        assert set(block.owner_profile_ids) == {h.owner_profile_id for h in inp.owner_periods
            if h.unit_id == unit.unit_id and h.valid_from <= inp.period_end and (not h.valid_to or h.valid_to >= inp.period_end)}
        assert block.abrechnungsspitze == unit.abrechnungsspitze
        if unit.unit_id == inp.units[1].id:
            assert block.owner_profile_ids == ((_U(24),) if change else (_U(22), _U(23)))
            assert block.abrechnungsspitze == -80
    payload = build_weg_snapshot_payload(inp, result)['result']
    assert all('recipients' not in row for row in [*payload['units'], *payload['blocks']])
