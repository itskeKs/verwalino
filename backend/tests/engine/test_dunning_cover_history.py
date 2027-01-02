"""Interest on the claims competing for temporary cover (#1501)."""
from collections import Counter
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID

import pytest

from app.engine import dunning
from app.engine.mietkonto import ExpectedCharge, PaymentInput
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import unit_account
from tests.engine import oracle1501 as oracle
from tests.engine.oracle1501 import HG, NK, R
from tests.engine.test_dunning_yearless_due_date import (
    BASES, CROSS_YEAR_ACCOUNTS, OCTOBER, OUT, PAID, REFUND, REFUND_DAY, TAKE_BACK, booked, refund_notice,
)

pytestmark = pytest.mark.no_db
D = Decimal


@CROSS_YEAR_ACCOUNTS
def test_refund_bears_from_the_take_back_not_from_its_value_date(payment_type, set_off):
    # 900 - 400 covers 500 until September 10. 500 x 6.52% x 22 / 365 = 1.96.
    notice = refund_notice([OUT, REFUND, PAID], payment_type, set_off)
    tagged = refund_notice([PAID, (REFUND_DAY, -500, True), OUT], payment_type, set_off)
    assert notice.principal_amount == tagged.principal_amount == 500
    assert notice.interest_amount == tagged.interest_amount == D("1.96")


@CROSS_YEAR_ACCOUNTS
def test_take_back_before_the_refund_bears_from_the_refund(payment_type, set_off):
    # No excess remains. 500 x (6.27% x 112 + 6.52% x 93) / 365 = 17.93.
    notice = refund_notice([PAID, (date(2026, 2, 10), -500, True), REFUND], payment_type, set_off)
    assert notice.interest_amount == D("17.93")


def test_take_back_larger_than_the_surplus_reopens_the_position():
    # 500 and 100 each bear 22 days at 6.52%, giving 1.96 + 0.39.
    assert refund_notice([PAID, REFUND, (TAKE_BACK, -600, True)]).interest_amount == D("2.35")


def test_later_receipt_restores_cover_on_its_value_date():
    # 100 stays on the older refund for five days. Both are paid on the 15th and reopen on the 20th.
    notice = refund_notice([PAID, (REFUND_DAY, -300, False), (date(2026, 3, 12), -200, False),
                            (TAKE_BACK, -400, True), (date(2026, 9, 15), 400, True), (date(2026, 9, 20), -500, True)])
    assert [[(s["days"], s["principal"]) for s in row["segments"]] for row in notice.interest_snapshot["items"]] == [
        [(5, "200.00"), (12, "300.00")], [(5, "200.00"), (12, "200.00")]]


def test_yearless_money_covers_the_refund_until_a_take_back_reopens_rent():
    # Rent takes 400 of 900, then 900 on September 10. Refund bears 500 x 6.52% x 22 / 365.
    assert refund_notice([(PAID[0], 900, False), REFUND, OUT], R, True).interest_amount == D("1.96")


def test_take_back_on_paid_rent_moves_yearless_cover_off_the_refund():
    # Rent needs the 200 only from March 20. 200 x (6.27% x 103 + 6.52% x 93) / 365 = 6.86.
    notice = refund_notice([(PAID[0], 400, True), (date(2026, 3, 4), 200, False),
                            (date(2026, 3, 5), -200, False), (date(2026, 3, 20), -200, True)], R, True)
    assert notice.interest_amount == D("6.86")
    assert notice.interest_snapshot["items"][0]["segments"][0]["start"] == "2026-03-20"


def rent(events, months=(3, 4)):
    charges = [ExpectedCharge(2026, m, R, D(400), due_date=date(2026, m, 3)) for m in months]
    payments = [booked(abs(a), day, direction="IN" if a > 0 else "OUT", payment_type=R,
                       year=2026 if m else None, month=m) for day, a, m in events]
    items = dunning.dunning_account(charges, payments, as_of=OCTOBER, set_off_surplus=True, include_payment_dates=True)
    return dunning.assemble_dunning(dunning.find_overdue_items(list(items.open_items), OCTOBER), 0, OCTOBER, rate_periods=BASES)


APRIL_REFUND = (date(2026, 4, 10), -500, None)
APRIL_EXCESS = [(date(2026, 4, 5), 900, 4), APRIL_REFUND, (TAKE_BACK, -500, 4)]
LATE_MARCH = (date(2026, 9, 20), 400, 3)


def test_an_older_unpaid_month_takes_temporary_cover_before_a_younger_refund():
    # April takes 400, then bears 400 x 6.52% x 22 / 365 = 1.57. Refund bears
    # (400 x (6.27% x 81 + 6.52% x 71) + 500 x 6.52% x 22) / 365 = 12.60.
    notice = rent([(PAID[0], 900, 3), APRIL_REFUND, (TAKE_BACK, -500, 3)])
    assert notice.interest_amount == D("14.17")
    assert sorted(i["interest"] for i in notice.interest_snapshot["items"]) == ["1.57", "12.60"]


def test_an_older_open_month_and_the_refund_share_the_cover_history():
    # Refund bears 400 for 81 + 71 days then 500 for 22 = 12.60. March also bears
    # 400 x (6.27% x 32 + 6.52% x 22) / 365 = 3.77 before and after April's excess.
    assert rent(APRIL_EXCESS).interest_amount == D("16.37")


def test_a_month_paid_later_by_its_own_payment_takes_no_temporary_cover():
    # March has its own 400. April's 500 covers the refund until September 10. 500 x 6.52% x 22 / 365.
    assert rent([*APRIL_EXCESS, LATE_MARCH]).interest_amount == D("1.96")


def test_without_a_take_back_the_dating_is_unchanged():
    # March has its own payment. Only 600 - 500 bears (6.27% x 81 + 6.52% x 93) / 365.
    twin = [(date(2026, 4, 5), 500, None), (APRIL_REFUND[0], -600, None), LATE_MARCH]
    assert rent(twin, (3,)).interest_amount == D("3.05")
    payments = [booked(500, REFUND_DAY)]
    _, items = dunning._allocated([], payments, OCTOBER, False)
    assert dunning._cover_history([], payments, OCTOBER, False, items) is items


def test_take_back_after_the_reference_date_adds_principal_but_no_interest():
    # All 500 remain covered through October 1. The booked November OUT still adds 500 to principal.
    notice = refund_notice([PAID, REFUND, (date(2026, 11, 10), -500, True)])
    assert (notice.principal_amount, notice.interest_amount) == (500, D("0.00"))


def test_receipt_after_the_reference_date_keeps_the_interest_balance():
    notice = refund_notice([PAID, REFUND, OUT, (date(2026, 11, 10), 200, True)])
    # The receipt reduces principal by 200 but leaves all 500 bearing for 22 days.
    assert (notice.principal_amount, notice.interest_amount) == (300, D("1.96"))


def test_an_undated_refund_is_refused():
    with pytest.raises(dunning.UnknownDueDate):
        refund_notice([(None, -500, False)], R, True)


def test_a_refund_takes_no_temporary_surplus_of_another_type():
    refund = booked(500, REFUND_DAY, payment_type=NK)
    assert refund_notice([PAID, OUT], R, True, extra=[refund]).interest_amount == D("17.93")


def test_a_type_without_a_refund_keeps_main_dating():
    events = [(PAID[0], 900, False), (TAKE_BACK, -600, True)]
    plain = refund_notice(events, R, True)
    mixed = refund_notice(events, R, True, extra=[booked(500, REFUND_DAY, payment_type=NK)])
    assert [i for i in mixed.interest_snapshot["items"] if i["payment_type"] == R] == plain.interest_snapshot["items"]


def test_allocations_count_distinct_take_back_dates_through_the_reference_date():
    with patch.object(dunning, "_allocated", wraps=dunning._allocated) as allocate:
        refund_notice([PAID, REFUND, OUT, OUT, (date(2026, 9, 15), -100, True), (date(2026, 11, 1), -50, True)])
        assert allocate.call_count == 1 + 1 + 2  # notice, initial state, two dates


def account(ledger):
    cutoff = ledger["D"]
    owners = ledger.get("owners", [(0, date(2020, 1, 1), None)])
    holdings = [OwnerPeriodInput(UUID(int=3), UUID(int=i), start, end, None) for i, start, end in owners]

    def holder(day):
        return next(h.owner_profile_id for h in holdings if h.valid_from <= day and (not h.valid_to or day <= h.valid_to))

    charges = [ExpectedCharge(y, m, t, D(a), due_date=due) for t, y, m, a, due in ledger["charges"]]
    owner = ledger["kind"] == "owner"
    payments = [PaymentInput(None, t, direction, D(a), y, m, value_date=v, owner_profile_id=holder(v) if owner else None)
                for t, direction, a, y, m, v in ledger["rows"]]
    if owner:
        result = unit_account(charges, payments, holdings, as_of=cutoff, period=(date(2025, 1, 1), date(2027, 12, 31)),
                              include_payment_dates=True, for_dunning=True)
        return [(entry.item, next(iter(entry.debtors)).int) for entry in result.items]
    result = dunning.dunning_account(charges, payments, as_of=cutoff, set_off_surplus=True, include_payment_dates=True)
    return [(item, 0) for item in result.open_items]


def test_owner_change_keeps_cover_inside_its_debtor_group():
    ledger = dict(kind="owner", D=OCTOBER, owners=[(1, date(2020, 1, 1), date(2026, 3, 10)),
                                                (2, date(2026, 3, 11), None)],
                  charges=[(HG, 2026, 4, "400", date(2026, 4, 3))],
                  rows=[(HG, "OUT", "500", None, None, REFUND_DAY), (HG, "IN", "900", 2026, 4, date(2026, 4, 5)),
                        (HG, "OUT", "500", 2026, 4, TAKE_BACK)])
    [(item, group)] = [(i, g) for i, g in account(ledger) if i.is_arrears]
    assert (group, item.open_amount, item.payment_changes) == (1, 500, ())


@pytest.mark.parametrize("kind", ["tenant", "owner"])
def test_interest_equals_the_day_by_day_oracle(kind):
    rates = tuple((date(y, 6*h-5, 1), D(rate)/100) for (y, h), rate in oracle.BASE.items())
    for label, ledger in oracle.ledgers(kind, 2000):
        cutoff = ledger["D"]
        expected = oracle.notice(ledger)
        items = account(ledger)
        if not any(direction == "OUT" and y is not None for _, direction, _, y, _, _ in ledger["rows"]):
            # Differential against main's allocation, with no history corrections.
            with patch.object(dunning, "_cover_history", lambda *args: args[-1], create=True):
                assert items == account(ledger), label
        for item, group in items:
            overdue = dunning.find_overdue_items([item], cutoff)
            if not overdue:
                continue
            notice = dunning.assemble_dunning(overdue, 0, cutoff, rate_periods=rates)
            [row] = notice.interest_snapshot["items"]
            key = ("R", item.due_date) if item.period_year is None else ("P", item.period_year, item.period_month)
            principal, interest, days = expected.pop((item.payment_type, key, group))
            assert oracle.cents(item.open_amount) == principal, label
            actual = Counter()
            for segment in row["segments"]:
                start = date.fromisoformat(segment["start"])
                actual[start.year, 1 if start.month < 7 else 2] += oracle.cents(segment["principal"]) * segment["days"]
            assert actual == Counter(days), (label, key)
            # Segment division can round an exact half cent down. Never relax principal-days.
            numerator = sum(v * (oracle.BASE[h] + 500) for h, v in days.items())
            if numerator % 3650000 != 1825000:
                assert oracle.cents(row["interest"]) == interest, label
        assert not expected, label


@pytest.mark.parametrize("assigned,floating", [(500, 0), (0, 500), (300, 200)])
def test_same_day_levies_keep_their_own_take_back_dates(assigned, floating):
    due, paid, returned, day = (date(2026, 6, d) for d in (5, 20, 24, 28))
    charges = [ExpectedCharge(2026, 6, "SONDERZAHLUNG", D(3000), due_date=due, special_levy_id=UUID(int=i))
               for i in (1, 2)]
    payments = [PaymentInput(UUID(int=3), "SONDERZAHLUNG", "IN", D(3000), 2026, 6, value_date=paid)]
    if assigned:
        payments.append(PaymentInput(UUID(int=4), "SONDERZAHLUNG", "OUT", D(assigned), 2026, 6, value_date=returned))
    if floating:
        payments.append(PaymentInput(UUID(int=5), "SONDERZAHLUNG", "OUT", D(floating), None, None, value_date=returned))
    account = dunning.dunning_account(charges, payments, as_of=day, include_payment_dates=True)
    items = dunning.find_overdue_items(account.open_items, day)
    assert sum(i.open_amount for i in items) == 3500
    expected = {UUID(int=2): (due, 3000, ())}
    if assigned:
        expected[UUID(int=1)] = (due, assigned, ((paid, 3000), (returned, -assigned)))
    if floating:
        expected[None] = (returned, floating, ())
    assert {i.special_levy_id: (i.due_date, i.open_amount, i.payment_changes) for i in items} == expected
