"""Credit placement on ownership stretches, design #1128 §3.1."""
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.engine import unit_account as ua
from app.engine.mietkonto import ExpectedCharge
from app.engine.payment_blocks import UnitOwnersUnknown, block_of_month, record_parts, spread
from app.engine.reserve_ledger import block_reserve, reserve_parts_by_block, unit_reserve_part
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import Block, block_of, claim_days, credit_block
from tests.engine.test_unit_account import BERND, CARLA, DORA, START, U2, U3, MEA, pay, credit_inputs

pytestmark = pytest.mark.no_db
END = date(2026, 12, 31)
HG, SZ = ua.CLAIM_TYPES
BC, BD, B3 = Block(U2, START), Block(U2, date(2026, 6, 11)), Block(U3, START)
FC = [OwnerPeriodInput(U2, BERND, START, None), OwnerPeriodInput(U2, CARLA, START, date(2026, 6, 10)),
      OwnerPeriodInput(U2, DORA, BD.since, END)]
MONTHS = [ExpectedCharge(2026, m, HG, D(40), due_date=date(2026, m, day))
          for m, day in enumerate([2, 2, 2, 1, 4, 1, 1, 3, 1, 1, 2, 1], 1)]
LEVIES = [ExpectedCharge(2026, 6, SZ, D(200), due_date=date(2026, 6, d)) for d in (1, 20)]


def test_separate_stretches_and_b14_gap():
    held = [OwnerPeriodInput(U2, BERND, START, date(2026, 3, 31)),
            OwnerPeriodInput(U2, BERND, date(2026, 5, 1), None)]
    assert block_of(held, U2, START) == BC
    assert block_of_month(held, U2, MONTHS[4]) == Block(U2, date(2026, 5, 1))
    held.append(OwnerPeriodInput(U3, BERND, START, None))
    with pytest.raises(UnitOwnersUnknown) as error:
        block_of_month(held, U2, MONTHS[3])
    assert (error.value.unit_id, error.value.day) == (U2, date(2026, 4, 1))
    assert credit_block(held, U2, {}, (None, None, HG), None, DORA, END) is None


def test_b22_tie_keeps_zero_remainder():
    credits = {B3: D('.01'), BC: D('.01')}
    held = spread(D('.01'), credits)
    assert {b: v - held[b] for b, v in credits.items()} == {BC: D(0), B3: D('.01')}


def parts_of(payments, claims, history=FC, end=END):
    credits = ua.credit_to_units(payments, [], history, MEA, {U2: claims})
    rows = {p.payment_id: SimpleNamespace(owner_profile_id=p.payer, payment_type=p.payment_type,
            period_year=p.period_year, period_month=p.period_month, value_date=p.value_date,
            reverses_id=p.reverses_id, reversed_by_id=next((q.payment_id for q in payments
                                                          if q.reverses_id == p.payment_id), None)) for p in payments}
    parts = record_parts(rows, credits, {U2: claims}, history, end)
    days = claim_days(history, claims)
    totals = {}
    for pid, shares in parts.items():
        by_block = defaultdict(D)
        for s in shares:
            if s.due:
                assert days[s.key, s.payer, s.due] == s.due
            block = credit_block(history, s.unit_id, days, s.key, s.due, s.payer, s.value_date, s.group_day)
            by_block[block] += s.amount
        totals[pid] = {b: v for b, v in by_block.items() if v}
    return totals, parts


def test_b9_and_b10():
    def sale(day, last):
        return [OwnerPeriodInput(U2, owner, START, last) for owner in (BERND, CARLA)] + [OwnerPeriodInput(U2, DORA, day, None)]

    july = date(2026, 7, 1)
    d2 = Block(U2, july)
    payments = [pay(BERND, HG, 240, date(2026, 1, 15), unit=U2), pay(DORA, HG, 240, date(2026, 7, 15), unit=U2),
                pay(BERND, HG, 40, date(2026, 7, 5), year=2026, month=6, unit=U2),
                pay(CARLA, HG, 40, date(2026, 7, 20), unit=U2), pay(DORA, HG, 50, date(2026, 6, 20), unit=U2)]
    totals, _ = parts_of(payments, MONTHS, sale(july, date(2026, 6, 30)))
    assert [totals[p.payment_id] for p in payments] == [{BC: 240}, {d2: 240}, {BC: 40}, {BC: 40}, {d2: 50}]
    payments = [pay(CARLA, 'RUECKLAGENANTEIL', 120, date(2026, 2, 10), unit=U2),
                pay(BERND, HG, 50, date(2026, 1, 10), year=2025, month=12, unit=U2)]
    totals, _ = parts_of(payments, [ExpectedCharge(2025, 12, HG, D(50), due_date=date(2025, 12, 1))],
                         sale(date(2026, 1, 1), date(2025, 12, 31)))
    assert [totals[p.payment_id] for p in payments] == [{BC: 120}, {BC: 50}]


def booked(exclude=()):
    return [pay(BERND if m <= 6 else DORA, HG, 40, date(2026, m, 1), year=2026, month=m, unit=U2)
            for m in range(1, 13) if m not in exclude]


def test_b27_two_due_dates_refund_and_reversal():
    receipt = pay(BERND, SZ, 450, date(2026, 6, 25), unit=U2)
    refund = pay(BERND, SZ, 50, date(2026, 6, 30), unit=U2, out=True)
    reversal = pay(BERND, SZ, 450, receipt.value_date, unit=U2, out=True, reverses=receipt.payment_id)
    for extra in ([], [refund], [refund, reversal]):
        totals, parts = parts_of([*booked(), receipt, *extra], MONTHS + LEVIES)
        assert totals[receipt.payment_id] == {BC: 200, BD: 250}
        assert {(s.due, s.amount) for s in parts[receipt.payment_id] if s.due} == {
            (date(2026, 6, 1), 200), (date(2026, 6, 20), 200)}
        if extra:
            assert totals[refund.payment_id] == {BD: -50}
        if extra == [refund]:
            assert any(s.group_day == refund.value_date and s.amount == 50 for s in parts[receipt.payment_id])
        if reversal in extra:
            assert totals[reversal.payment_id] == {BC: -200, BD: -250}
            assert all(s.group_day is None for s in parts[receipt.payment_id])


def test_b28_refund_and_reference_date():
    receipt = pay(BERND, HG, 70, date(2026, 7, 3), unit=U2)
    base = [*booked({6, 7}), pay(CARLA, HG, 40, date(2026, 6, 1), year=2026, month=6, unit=U2), receipt]
    assert parts_of(base, MONTHS)[0][receipt.payment_id] == {BD: 70}
    refund = pay(BERND, HG, 30, date(2026, 6, 5), unit=U2, out=True)
    totals, _ = parts_of([*base, refund], MONTHS)
    assert totals[refund.payment_id] == {BC: -30}
    assert totals[receipt.payment_id] == {BC: 30, BD: 40}
    later = pay(BERND, HG, 30, date(2027, 1, 5), unit=U2, out=True)
    assert parts_of([*base, later], MONTHS)[0][receipt.payment_id] == {BD: 70}
    totals, _ = parts_of([*base, later], MONTHS, end=date(2027, 3, 31))
    assert totals[receipt.payment_id] == {Block(U2, date(2027, 1, 1)): 30, BD: 40}


def test_b29_booked_months_and_second_levy_account_parity():
    june = [pay(owner, kind, amount, date(2026, 6, day), year=2026, month=6, unit=U2)
            for owner, kind, amount, day in [(BERND, HG, 40, 25), (DORA, HG, 40, 22), (BERND, SZ, 200, 5), (BERND, SZ, 200, 26)]]
    payments = booked({6}) + june
    claims = MONTHS + LEVIES
    totals, _ = parts_of(payments, claims)
    assert [totals[p.payment_id] for p in june[:3]] == [{BC: 40}, {BD: 40}, {BC: 200}]
    inputs = credit_inputs(U2, payments, ua.credit_to_units(payments, [], FC, MEA, {U2: claims}))
    account = ua.unit_account(claims, inputs, FC, as_of=END, period=(START, END))
    for block in (BC, BD):
        assert sum(t.get(block, 0) for t in totals.values()) == sum(
            i.item.ist for i in account.items if i.debtors == ua.holders_on(FC, block.since))


def test_b27_fr_unit_ratio_and_frozen_fallback():
    credits = {BC: D(200), BD: D(250)}
    exact = unit_reserve_part(D(450), 'B', '2', [{'unit_id': '2', 'owner_profile_id': 'B', 'amount': '120'}],
                              [{'unit_id': '2', 'owner_profile_id': 'B', 'annual_advance': '600'}],
                              date(2026, 1, 1), END, 2026, 6)
    assert exact == 90
    assert reserve_parts_by_block({U2: exact}, credits) == {BC: 40, BD: 50}
    assert block_reserve(reserve_parts_by_block({U2: exact}, credits), None, credits) == (90, {BC: 40, BD: 50})
    assert block_reserve({BC: None, BD: None}, None, credits) == (None, {})
    assert block_reserve({BC: D(0), BD: None}, D(45), credits) == (45, {BC: 20, BD: 25})


def test_one_instalment_and_missing_hausgeld():
    def share(cash, owners):
        return unit_reserve_part(D(cash), 'B', '2', [{'unit_id': '2', 'owner_profile_id': 'B', 'amount': '100'}],
                                 owners, date(2026, 1, 1), END, 2026, 1)
    assert share('-50', [{'unit_id': '2', 'owner_profile_id': 'B', 'annual_advance': '600'}]) == D('-8.34')
    assert share('50', []) is None


def test_settlement_records_one_payment_part_for_two_levies_of_one_day():
    due = date(2026, 6, 5)
    claims = [ExpectedCharge(2026, 6, SZ, D(3000), due_date=due) for _ in range(2)]
    receipt = pay(BERND, SZ, 6000, date(2026, 6, 20), unit=U2)
    _, parts = parts_of([receipt], claims)
    assert [(part.due, part.amount) for part in parts[receipt.payment_id]] == [(due, 6000)]
