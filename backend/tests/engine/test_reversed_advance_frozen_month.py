"""#966: an advance reversed after another statement froze its month is taken from the statement derived next.

Twelve advances of 100.00 were paid for 2025. A statement for July to December froze 600.00 of them. When the advance
of July is reversed afterwards, the payment and its Storno both drop out of the booked advances, so the month shows
nothing; the statement for January to June has to credit what was paid net of it, 500.00 and not 600.00, and the
credits of all the statements of the lease add up to what was paid, never to more. The finalized statement is never
recomputed: its credits go into the next statement as they were frozen.

The expected values are derived by hand in the comments from that rule, not read from the engine.
"""
from __future__ import annotations

import calendar
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import count

import pytest
from hypothesis import given, settings, strategies as st

from app.engine import mietkonto
from app.engine.mietkonto import (
    AdvanceCredit,
    AdvanceFilter,
    PT_HK_VORAUSZAHLUNG,
    PT_NK_VORAUSZAHLUNG,
    PaymentInput,
)

pytestmark = pytest.mark.no_db

LEASE = uuid.UUID(int=966)
YEAR = (date(2025, 1, 1), date(2025, 12, 31))
JAN_JUN = (date(2025, 1, 1), date(2025, 6, 30))
JUL_DEC = (date(2025, 7, 1), date(2025, 12, 31))
JUL_SEP = (date(2025, 7, 1), date(2025, 9, 30))
OCT_DEC = (date(2025, 10, 1), date(2025, 12, 31))
ADVANCE_TYPES = pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
_ids = count(1)


def pay(ptype, amount, month, *, direction="IN"):
    return PaymentInput(uuid.UUID(int=next(_ids)), ptype, direction, Decimal(amount), 2025, month,
                        lease_agreement_id=LEASE)


def reverse(payment):
    """The payment and the Storno that cancels it, as the books hold them after a reversal."""
    storno = replace(payment, payment_id=uuid.UUID(int=next(_ids)), is_reversal=True,
                     direction="OUT" if payment.direction == "IN" else "IN")
    return [replace(payment, is_reversed=True), storno]


def twelve(ptype):
    """One advance of 100.00 for each month of 2025, by month."""
    return {month: pay(ptype, "100.00", month) for month in range(1, 13)}


def books(advances, *, reversed_months=(), extra=()):
    """The advances of `twelve` with those of `reversed_months` reversed, and `extra` payments."""
    rows = []
    for month, payment in advances.items():
        rows += reverse(payment) if month in reversed_months else [payment]
    return [*rows, *extra]


def derive(payments, ptype, window, frozen=()):
    return mietkonto.derive_advance_credits_for_period(
        payments, AdvanceFilter(frozenset({ptype}), 2025, LEASE), *window, finalized_credits=tuple(frozen))


def total(credits):
    return sum((credit.amount for credit in credits), Decimal("0.00"))


def by_month(credits):
    """The credits that are not zero, by month (None: the annual advance)."""
    return {credit.month: credit.amount for credit in credits if credit.amount}


D = Decimal


# ---------------------------------------------------------------------------
# The case of the issue, and the same days twice.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
def test_a_reversed_advance_is_taken_from_the_statement_that_follows_the_one_that_froze_its_month(ptype):
    advances = twelve(ptype)
    summer = derive(books(advances), ptype, JUL_DEC)
    assert total(summer) == D("600.00")          # the finalized statement: 6 x 100.00

    spring = derive(books(advances, reversed_months=[7]), ptype, JAN_JUN, summer)
    # January to June: its own 6 x 100.00, and July, where 100.00 is frozen against a net of 0.00: -100.00.
    assert by_month(spring) == {**{month: D("100.00") for month in range(1, 7)}, 7: D("-100.00")}
    assert total(spring) == D("500.00")
    # 12 x 100.00 were paid and one reversed: 1.100,00 for the two statements, not 1.200,00.
    assert total(summer) + total(spring) == D("1100.00")
    # The frozen credits went in as they were and are untouched.
    assert total(summer) == D("600.00") and by_month(summer) == {month: D("100.00") for month in range(7, 13)}


@ADVANCE_TYPES
@pytest.mark.parametrize("window,paid_in_window", [
    (JUL_DEC, "500.00"),   # July to December: 6 x 100.00 and July reversed
    (YEAR, "1100.00"),     # the whole year: 12 x 100.00 and July reversed
])
def test_a_later_statement_of_the_same_days_takes_the_reversed_advance_back(ptype, window, paid_in_window):
    advances = twelve(ptype)
    first = derive(books(advances), ptype, window)
    second = derive(books(advances, reversed_months=[7]), ptype, window, first)
    # The first froze July's 100.00; of that month nothing was paid in the end: -100.00 where 0.00 was credited.
    assert total(second) == D("-100.00")
    assert by_month(second)[7] == D("-100.00")
    assert total(first) + total(second) == D(paid_in_window)


@ADVANCE_TYPES
def test_a_reversed_annual_advance_is_taken_back_as_a_whole(ptype):
    year_only = pay(ptype, "1200.00", None)
    summer = derive([year_only], ptype, JUL_DEC)
    assert total(summer) == D("600.00")          # half of the year
    spring = derive(reverse(year_only), ptype, JAN_JUN, summer)
    # Nothing was paid in the end: January to June credits -600.00 and the two together 0.00.
    assert by_month(spring) == {None: D("-600.00")}
    assert total(summer) + total(spring) == D("0.00")


# ---------------------------------------------------------------------------
# What is reconciled and what is not.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
@pytest.mark.parametrize("again,expected", [
    ("100.00", "600.00"),   # paid again in full: the 100.00 frozen is right, nothing to take back
    ("70.00", "570.00"),    # 70.00 net against 100.00 frozen: -30.00
    ("130.00", "630.00"),   # 130.00 net against 100.00 frozen: +30.00, as before
])
def test_a_reversal_followed_by_a_new_payment_for_the_month_reconciles_the_difference(ptype, again, expected):
    advances = twelve(ptype)
    summer = derive(books(advances), ptype, JUL_DEC)
    after = books(advances, reversed_months=[7], extra=[pay(ptype, again, 7)])
    spring = derive(after, ptype, JAN_JUN, summer)
    # 6 x 100.00 of January to June, plus the net of July less the 100.00 frozen for it.
    assert total(spring) == D(expected)
    # Paid: 12 x 100.00, July's 100.00 reversed and `again` paid for it.
    assert total(summer) + total(spring) == D("1100.00") + D(again)


@ADVANCE_TYPES
def test_a_reversal_of_a_month_no_statement_froze_leaves_nothing_to_reconcile(ptype):
    advances = twelve(ptype)
    summer = derive(books(advances), ptype, JUL_DEC)
    spring = derive(books(advances, reversed_months=[3]), ptype, JAN_JUN, summer)
    # March's advance was reversed before any statement froze it: the five months left are 500.00, and March shows no
    # credit at all (neither a zero credit nor a negative one).
    assert by_month(spring) == {1: D("100.00"), 2: D("100.00"), 4: D("100.00"), 5: D("100.00"), 6: D("100.00")}
    assert 3 not in [credit.month for credit in spring]
    assert total(spring) == D("500.00")
    # No finalized statement at all: the same.
    assert total(derive(books(advances, reversed_months=[9]), ptype, JUL_DEC)) == D("500.00")


@ADVANCE_TYPES
def test_two_finalized_statements_that_froze_different_months_are_each_reconciled(ptype):
    advances = twelve(ptype)
    july_to_september = derive(books(advances), ptype, JUL_SEP)
    october_to_december = derive(books(advances), ptype, OCT_DEC, july_to_september)
    assert (total(july_to_september), total(october_to_december)) == (D("300.00"), D("300.00"))

    after = books(advances, reversed_months=[7, 11])
    spring = derive(after, ptype, JAN_JUN, [*july_to_september, *october_to_december])
    # 6 x 100.00 and 100.00 taken back for July (the first froze it) and for November (the second froze it): 400.00.
    assert by_month(spring) == {**{month: D("100.00") for month in range(1, 7)}, 7: D("-100.00"), 11: D("-100.00")}
    assert total(spring) == D("400.00")
    # 12 x 100.00 paid and two reversed: 1.000,00 together.
    assert total(july_to_september) + total(october_to_december) + total(spring) == D("1000.00")


@ADVANCE_TYPES
def test_a_refund_in_one_month_and_a_reversal_in_another_are_both_taken_from_the_statement_that_follows(ptype):
    advances = twelve(ptype)
    summer = derive(books(advances), ptype, JUL_DEC)
    # After the freeze, 40.00 of July's advance is paid back (OUT) and September's advance is reversed.
    after = books(advances, reversed_months=[9], extra=[pay(ptype, "40.00", 7, direction="OUT")])
    spring = derive(after, ptype, JAN_JUN, summer)
    # 6 x 100.00 - 40.00 for July (60.00 net against 100.00 frozen) - 100.00 for September (0.00 net) = 460.00.
    assert by_month(spring) == {**{month: D("100.00") for month in range(1, 7)}, 7: D("-40.00"), 9: D("-100.00")}
    assert total(spring) == D("460.00")
    # 12 x 100.00 - 40.00 - 100.00 = 1.060,00 paid.
    assert total(summer) + total(spring) == D("1060.00")


@ADVANCE_TYPES
def test_a_refund_and_a_reversal_in_the_same_month_leave_the_net_of_that_month(ptype):
    advances = twelve(ptype)
    extra = pay(ptype, "50.00", 7)               # a second advance for July, paid before the statement froze it
    summer = derive(books(advances, extra=[extra]), ptype, JUL_DEC)
    assert by_month(summer)[7] == D("150.00")
    after = books(advances, extra=[*reverse(extra), pay(ptype, "20.00", 7, direction="OUT")])
    spring = derive(after, ptype, JAN_JUN, summer)
    # July nets to 100.00 - 20.00 = 80.00 against the 150.00 frozen: -70.00; 6 x 100.00 - 70.00 = 530.00.
    assert by_month(spring)[7] == D("-70.00")
    assert total(spring) == D("530.00")
    # Paid: 11 x 100.00 + 80.00 = 1.180,00 = 650.00 (frozen) + 530.00.
    assert total(summer) + total(spring) == D("1180.00")


@ADVANCE_TYPES
@pytest.mark.parametrize("reversed_parts,july_net,expected", [
    (("sixty", "forty"), "0.00", "500.00"),    # both parts reversed: July nets to zero
    (("sixty",), "40.00", "540.00"),           # one part reversed: 40.00 net against 100.00 frozen
])
def test_a_month_paid_in_two_parts_that_are_reversed_is_reconciled(ptype, reversed_parts, july_net, expected):
    advances = twelve(ptype)
    del advances[7]
    parts = {"sixty": pay(ptype, "60.00", 7), "forty": pay(ptype, "40.00", 7)}
    summer = derive(books(advances, extra=parts.values()), ptype, JUL_DEC)
    assert by_month(summer)[7] == D("100.00")
    reversals = [row for name in reversed_parts for row in reverse(parts[name])]
    left = [part for name, part in parts.items() if name not in reversed_parts]
    spring = derive(books(advances, extra=[*left, *reversals]), ptype, JAN_JUN, summer)
    # July's net is `july_net`; 100.00 was frozen for it, so January to June credits 6 x 100.00 minus the difference.
    assert by_month(spring)[7] == D(july_net) - D("100.00")
    assert total(spring) == D(expected)


def test_the_credit_of_a_reversed_advance_is_not_taken_back_twice_by_two_statements_that_follow():
    ptype = PT_NK_VORAUSZAHLUNG
    advances = twelve(ptype)
    summer = derive(books(advances), ptype, JUL_DEC)
    after = books(advances, reversed_months=[7])
    spring = derive(after, ptype, JAN_JUN, summer)
    # A third statement of the same days as the first sees the -100.00 the second froze: the 100.00 of July is
    # taken back once, by the second, so the third has nothing left to take.
    third = derive(after, ptype, JUL_DEC, [*summer, *spring])
    assert total(third) == D("0.00")
    assert total(summer) + total(spring) + total(third) == D("1100.00")


# ---------------------------------------------------------------------------
# Property: whatever is paid, refunded and reversed, and in whatever order the statements are finalized, the
# credits of the finalized statements never exceed what was paid for a month they credit.
# ---------------------------------------------------------------------------
MONTHS = st.one_of(st.none(), st.integers(1, 12))
AMOUNTS = st.integers(1, 30000).map(lambda cents: Decimal(cents).scaleb(-2))
EVENTS = st.one_of(
    st.tuples(st.just("pay"), MONTHS, AMOUNTS),
    st.tuples(st.just("refund"), MONTHS, AMOUNTS),
    st.tuples(st.just("reverse"), st.integers(0, 60)),
    st.tuples(st.just("finalize"), st.integers(1, 12), st.integers(1, 12)),
)


def month_window(first, last):
    first, last = sorted((first, last))
    return date(2025, first, 1), date(2025, last, calendar.monthrange(2025, last)[1])


def compatible(window, others):
    """A window may repeat another's bounds but never overlap it otherwise (the guard 0182 of the database)."""
    return all(other == window or other[1] < window[0] or other[0] > window[1] for other in others)


@settings(max_examples=300, deadline=None)
@given(events=st.lists(EVENTS, min_size=1, max_size=30))
def test_the_credits_of_all_statements_never_exceed_what_was_paid_for_the_months_they_credit(events):
    ptype = PT_NK_VORAUSZAHLUNG
    payments: list[PaymentInput] = []
    frozen: list[AdvanceCredit] = []
    windows = []
    for event in events:
        kind = event[0]
        if kind in ("pay", "refund"):
            payments.append(pay(ptype, str(event[2]), event[1], direction="IN" if kind == "pay" else "OUT"))
        elif kind == "reverse":
            open_rows = [i for i, p in enumerate(payments) if not p.is_reversed and not p.is_reversal]
            if open_rows:
                index = open_rows[event[1] % len(open_rows)]
                payments[index:index + 1] = reverse(payments[index])
        else:
            window = month_window(event[1], event[2])
            if not compatible(window, windows):
                continue
            windows.append(window)
            frozen.extend(derive(payments, ptype, window, frozen))
            # After a statement is finalized, a bucket it credits for holds at most what was paid for it, of which
            # a negative net credits nothing: the later statements have taken every reversal into account.
            active = [p for p in payments if not p.is_reversed and not p.is_reversal]
            for month in {credit.month for credit in frozen}:
                paid = sum((p.signed_amount for p in active if p.period_month == month), Decimal("0.00"))
                credited = sum((c.amount for c in frozen if c.month == month), Decimal("0.00"))
                assert credited <= max(paid, Decimal("0.00")), (month, paid, credited, windows)
