"""#995: an advance booked after a statement froze its month with 0.00 is credited by the statement derived next.

Twelve advances of 100.00 were paid for 2025 but the one of February. The statement for February was finalized and
credited 0.00 for it; its breakdown lists the other eleven months, each with 0.00, and has no entry for February
(a month is listed only when it held an advance). When the advance of February is booked afterwards, no frozen credit
names the month, so the statement for January used to credit its own 100.00 and nothing for February, and no statement
ever gave that payment back. The finalized statement is never recomputed: the one derived next takes the share of the
days February covered, 200.00 and not 100.00, and the credits of all the statements of the lease add up to what was
paid, no more and no less.

The expected values are derived by hand in the comments from that rule, not read from the engine.
"""
from __future__ import annotations

import calendar
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from app.engine import mietkonto
from app.engine.mietkonto import AdvanceCredit, AdvanceFilter, PT_HK_VORAUSZAHLUNG, PT_NK_VORAUSZAHLUNG, PaymentInput
from tests.engine.test_reversed_advance_frozen_month import LEASE, books, by_month, pay, reverse, total, twelve

pytestmark = pytest.mark.no_db

D = Decimal
JAN = (date(2025, 1, 1), date(2025, 1, 31))
FEB = (date(2025, 2, 1), date(2025, 2, 28))
MAR = (date(2025, 3, 1), date(2025, 3, 31))
FEB_FIRST_HALF = (date(2025, 2, 1), date(2025, 2, 14))
FEB_SECOND_HALF = (date(2025, 2, 15), date(2025, 2, 28))
ADVANCE_TYPES = pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])


class Statements:
    """The finalized statements of one lease as the service hands them to the engine: the credits they froze and the
    bounds of every statement that recorded a breakdown."""

    def __init__(self, ptype, *, lease=(None, None)):
        self.ptype, self.lease = ptype, lease
        self.frozen: list[AdvanceCredit] = []
        self.windows: list[tuple[date, date]] = []

    def derive(self, payments, window, *, windows=None):
        lease_start, lease_end = self.lease
        return mietkonto.derive_advance_credits_for_period(
            payments, AdvanceFilter(frozenset({self.ptype}), 2025, LEASE), *window,
            lease_start=lease_start, lease_end=lease_end, finalized_credits=tuple(self.frozen),
            finalized_windows=tuple(self.windows if windows is None else windows))

    def finalize(self, payments, window):
        rows = self.derive(payments, window)
        self.frozen.extend(rows)
        self.windows.append(window)
        return rows


def without(advances, *months):
    return {month: payment for month, payment in advances.items() if month not in months}


def february_frozen_at_zero(ptype):
    """The twelve advances but February's, and the statement for February finalized on them: 0.00."""
    advances = twelve(ptype)
    statements = Statements(ptype)
    february = statements.finalize(books(without(advances, 2)), FEB)
    assert total(february) == D("0.00")
    assert 2 not in {credit.month for credit in february}   # the month held no advance: no entry
    return advances, statements, february


# ---------------------------------------------------------------------------
# The case of the issue.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
@pytest.mark.parametrize("late,expected", [("100.00", "200.00"), ("0.01", "100.01")])
def test_an_advance_paid_after_the_statement_froze_its_month_at_zero_is_credited_by_the_next_statement(
        ptype, late, expected):
    advances, statements, february = february_frozen_at_zero(ptype)
    frozen_before = tuple(statements.frozen)
    paid = books(without(advances, 2), extra=[pay(ptype, late, 2)])

    january = statements.derive(paid, JAN)

    # January's own 100.00 and the advance of February that the statement for February credited nothing for.
    assert by_month(january) == {1: D("100.00"), 2: D(late)}
    assert total(january) == D(expected)
    # Paid for January and February: 100.00 + `late`; credited: 0.00 by February and the rest by January.
    assert total(february) + total(january) == D("100.00") + D(late)
    # The finalized statement and what it froze are as they were.
    assert tuple(statements.frozen) == frozen_before


@ADVANCE_TYPES
def test_without_the_bounds_of_the_finalized_statement_the_late_payment_is_not_found(ptype):
    # What the service passes since #995 is what makes the month count as frozen: the credits alone name no window
    # for February (it was never listed), which is the defect this test pins.
    advances, statements, _ = february_frozen_at_zero(ptype)
    paid = books(without(advances, 2), extra=[pay(ptype, "100.00", 2)])
    assert total(statements.derive(paid, JAN, windows=())) == D("100.00")
    assert total(statements.derive(paid, JAN)) == D("200.00")


# ---------------------------------------------------------------------------
# Exactly once.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
def test_the_late_payment_is_credited_once_whichever_of_two_later_statements_is_finalized_first(ptype):
    advances, statements, february = february_frozen_at_zero(ptype)
    paid = books(advances)
    # Derived side by side from the same finalized statements, both would credit it (a draft freezes nothing).
    assert total(statements.derive(paid, JAN)) == D("200.00")
    assert total(statements.derive(paid, MAR)) == D("200.00")

    january = statements.finalize(paid, JAN)
    # Once January is finalized, March has the 100.00 of its own month and nothing of February to take.
    march = statements.derive(paid, MAR)
    assert by_month(march) == {3: D("100.00")}
    # January to March were paid 300.00: 0.00 + 200.00 + 100.00.
    assert total(february) + total(january) + total(march) == D("300.00")


@ADVANCE_TYPES
def test_a_second_statement_derived_afterwards_does_not_credit_the_late_payment_again(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    paid = books(advances)
    statements.finalize(paid, JAN)
    statements.finalize(paid, MAR)
    april = statements.derive(paid, (date(2025, 4, 1), date(2025, 4, 30)))
    assert by_month(april) == {4: D("100.00")}


@ADVANCE_TYPES
def test_a_statement_of_the_days_that_caught_it_up_credits_nothing_more_in_another_scope(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    paid = books(advances)
    statements.finalize(paid, JAN)
    # The same January once more (the database allows identical bounds in two scopes): the first credited the 200.00.
    assert total(statements.derive(paid, JAN)) == D("0.00")


@ADVANCE_TYPES
def test_a_correction_of_the_statement_that_caught_it_up_keeps_the_credit(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    paid = books(advances)
    statements.finalize(paid, JAN)
    # A correction supersedes January (its credits and its bounds no longer count) and derives the days again.
    corrected = Statements(ptype)
    corrected.frozen = [c for c in statements.frozen if (c.period_start, c.period_end) != JAN]
    corrected.windows = [window for window in statements.windows if window != JAN]
    assert by_month(corrected.derive(paid, JAN)) == {1: D("100.00"), 2: D("100.00")}


@ADVANCE_TYPES
def test_a_superseded_statement_that_caught_it_up_does_not_count(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    paid = books(advances)
    statements.finalize(paid, JAN)
    # January is superseded by a correction that is still a draft: nothing of it is frozen any more, so the late
    # payment is open again and the statement for March credits it with its own 100.00.
    live = Statements(ptype)
    live.frozen = [c for c in statements.frozen if (c.period_start, c.period_end) != JAN]
    live.windows = [window for window in statements.windows if window != JAN]
    assert total(live.derive(paid, MAR)) == D("200.00")


@ADVANCE_TYPES
def test_two_finalized_statements_of_the_same_days_in_two_scopes_credit_the_late_payment_once(ptype):
    advances = twelve(ptype)
    statements = Statements(ptype)
    # The database allows identical bounds in two Abrechnungskreise; both froze February at 0.00.
    statements.finalize(books(without(advances, 2)), FEB)
    statements.finalize(books(without(advances, 2)), FEB)
    paid = books(advances)
    january = statements.derive(paid, JAN)
    assert by_month(january) == {1: D("100.00"), 2: D("100.00")}
    # And the days of February once more, in a third scope: its own 100.00 and nothing frozen against it.
    assert total(statements.derive(paid, FEB)) == D("100.00")
    statements.finalize(paid, JAN)
    # Once January took it, a statement of February's days takes nothing: the 100.00 is credited already.
    assert total(statements.derive(paid, FEB)) == D("0.00")


# ---------------------------------------------------------------------------
# Several payments, a reversal, a refund.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
def test_a_partial_late_payment_followed_by_a_second_one_is_credited_in_two_steps(ptype):
    advances, statements, february = february_frozen_at_zero(ptype)
    first = pay(ptype, "40.00", 2)
    january = statements.finalize(books(without(advances, 2), extra=[first]), JAN)
    assert by_month(january) == {1: D("100.00"), 2: D("40.00")}

    second = pay(ptype, "60.00", 2)
    march = statements.derive(books(without(advances, 2), extra=[first, second]), MAR)
    # March's own 100.00 and the 60.00 of February that January has not credited: 40.00 + 60.00 = the 100.00 paid.
    assert by_month(march) == {3: D("100.00"), 2: D("60.00")}
    assert total(february) + total(january) + total(march) == D("300.00")


@ADVANCE_TYPES
def test_a_late_payment_that_is_reversed_afterwards_nets_to_nothing(ptype):
    advances, statements, february = february_frozen_at_zero(ptype)
    late = pay(ptype, "100.00", 2)
    january = statements.finalize(books(without(advances, 2), extra=[late]), JAN)
    assert total(january) == D("200.00")

    # The payment and its Storno both drop out of the booked advances: February nets to nothing.
    after = books(without(advances, 2), extra=reverse(late))
    march = statements.derive(after, MAR)
    # March's own 100.00 less the 100.00 January credited for February: 0.00. Paid for January to March: 100.00 +
    # 0.00 + 100.00 = 200.00 = what January and March credited.
    assert by_month(march) == {3: D("100.00"), 2: D("-100.00")}
    assert total(february) + total(january) + total(march) == D("200.00")


@ADVANCE_TYPES
def test_a_late_payment_reversed_before_any_statement_followed_has_nothing_to_credit(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    after = books(without(advances, 2), extra=reverse(pay(ptype, "100.00", 2)))
    assert by_month(statements.derive(after, JAN)) == {1: D("100.00")}


@ADVANCE_TYPES
def test_a_refund_of_the_same_month_leaves_the_net_to_the_next_statement(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    late = [pay(ptype, "100.00", 2), pay(ptype, "30.00", 2, direction="OUT")]
    january = statements.derive(books(without(advances, 2), extra=late), JAN)
    # 100.00 paid for February less 30.00 paid back: 70.00 for the month, 170.00 with January's own.
    assert by_month(january) == {1: D("100.00"), 2: D("70.00")}


@ADVANCE_TYPES
def test_a_refund_of_a_month_nobody_credited_is_taken_by_the_next_statement(ptype):
    advances, statements, _ = february_frozen_at_zero(ptype)
    january = statements.derive(books(without(advances, 2), extra=[pay(ptype, "30.00", 2, direction="OUT")]), JAN)
    # Nothing was paid for February and 30.00 came back: -30.00 for the month, 70.00 for the statement.
    assert by_month(january) == {1: D("100.00"), 2: D("-30.00")}
    assert total(january) == D("70.00")


# ---------------------------------------------------------------------------
# Unknown versus zero: what is not a frozen zero behaves as before.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
def test_a_month_no_finalized_statement_covered_behaves_as_it_did(ptype):
    advances = twelve(ptype)
    statements = Statements(ptype)
    statements.finalize(books(without(advances, 2)), MAR)      # March froze 100.00 and nothing of February
    paid = books(advances)

    # February is paid but nobody froze it: January credits its own month, February's statement credits the 100.00.
    january = statements.derive(paid, JAN)
    assert by_month(january) == {1: D("100.00")}
    assert statements.derive(paid, JAN, windows=()) == january
    february = statements.derive(paid, FEB)
    assert by_month(february) == {2: D("100.00")}
    assert statements.derive(paid, FEB, windows=()) == february


@ADVANCE_TYPES
def test_a_finalized_statement_that_never_covered_the_month_shares_nothing_of_it(ptype):
    advances = twelve(ptype)
    statements = Statements(ptype)
    statements.finalize(books(without(advances, 2)), (date(2025, 7, 1), date(2025, 9, 30)))
    paid = books(advances)
    # July to September never covered February: January to June credits 6 x 100.00, as without that statement.
    first_half = (date(2025, 1, 1), date(2025, 6, 30))
    assert total(statements.derive(paid, first_half)) == D("600.00")
    assert statements.derive(paid, first_half) == statements.derive(paid, first_half, windows=())


@ADVANCE_TYPES
def test_a_month_before_the_lease_began_inside_a_finalized_period_is_credited_by_nobody_as_before(ptype):
    # The lease began on 1 March; the statement for January to March froze March only and 0.00 for January, a month
    # before the lease (the advances for it are placed on the statement of the lease boundary elsewhere).
    advances = twelve(ptype)
    statements = Statements(ptype, lease=(date(2025, 3, 1), None))
    statements.finalize(books(without(advances, 1)), (date(2025, 1, 1), date(2025, 3, 31)))
    paid = books(advances)
    april_to_december = (date(2025, 4, 1), date(2025, 12, 31))
    result = statements.derive(paid, april_to_december)
    # The nine months of the lease, and nothing for January before it: the same as without the finalized statement.
    assert total(result) == D("900.00")
    assert result == statements.derive(paid, april_to_december, windows=())


@ADVANCE_TYPES
def test_a_month_after_the_lease_ended_inside_a_finalized_period_is_credited_by_nobody_as_before(ptype):
    # The lease ended on 31 October; the statement for October to December froze October and nothing for December.
    advances = twelve(ptype)
    statements = Statements(ptype, lease=(None, date(2025, 10, 31)))
    statements.finalize(books(without(advances, 12)), (date(2025, 10, 1), date(2025, 12, 31)))
    paid = books(advances)
    january_to_september = (date(2025, 1, 1), date(2025, 9, 30))
    result = statements.derive(paid, january_to_september)
    assert total(result) == D("900.00")
    assert result == statements.derive(paid, january_to_september, windows=())


@pytest.mark.parametrize("flag", ["combined_advance", "unallocated_advance"])
def test_a_late_joint_advance_keeps_its_attribution_when_it_is_credited(flag):
    ptype = PT_NK_VORAUSZAHLUNG
    advances, statements, _ = february_frozen_at_zero(ptype)
    late = replace(pay(ptype, "100.00", 2), **{flag: True})
    january = statements.derive(books(without(advances, 2), extra=[late]), JAN)
    row = next(credit for credit in january if credit.month == 2)
    # The 100.00 paid for February as one joint (or unallocated) advance is credited in full, and all of it carries
    # the attribution it was booked with: nothing of it is the operating advance.
    assert row.amount == D("100.00")
    assert (row.combined_amount, row.unallocated_amount) == (
        (D("100.00"), D("0.00")) if flag == "combined_advance" else (D("0.00"), D("100.00")))


# ---------------------------------------------------------------------------
# Part of a month, and the annual advance.
# ---------------------------------------------------------------------------
@ADVANCE_TYPES
def test_a_statement_that_covered_half_of_the_month_gets_half_of_the_late_payment_credited_by_each_follower(ptype):
    advances = twelve(ptype)
    statements = Statements(ptype)
    statements.finalize(books(without(advances, 2)), FEB_SECOND_HALF)    # 15 to 28 February: 0.00
    paid = books(without(advances, 2), extra=[pay(ptype, "280.00", 2)])
    # The second half of February is 14 of its 28 days: 140.00 of the 280.00. January has its own 100.00 as well.
    january = statements.finalize(paid, JAN)
    assert by_month(january) == {1: D("100.00"), 2: D("140.00")}
    # The first half takes its own 140.00 and nothing more: 140.00 + 140.00 is the 280.00 paid.
    first_half = statements.derive(paid, FEB_FIRST_HALF)
    assert by_month(first_half) == {2: D("140.00")}
    assert total(january) + total(first_half) == D("100.00") + D("280.00")


@ADVANCE_TYPES
def test_an_annual_advance_paid_after_the_second_half_year_froze_it_at_zero_is_credited_in_full(ptype):
    statements = Statements(ptype)
    second_half = (date(2025, 7, 1), date(2025, 12, 31))
    first_half = (date(2025, 1, 1), date(2025, 6, 30))
    statements.finalize([], second_half)
    paid = [pay(ptype, "1200.00", None)]
    # The second half froze nothing of the annual 1.200,00 that was paid afterwards: the first half credits the
    # share of its own days and what the second half did not, all 1.200,00, once.
    assert total(statements.derive(paid, first_half)) == D("1200.00")
    # Both halves finalized in this order credit exactly what was paid.
    january = statements.finalize(paid, first_half)
    assert total(january) == D("1200.00")
    assert total(statements.derive(paid, second_half)) == D("0.00")


# ---------------------------------------------------------------------------
# Property: whatever is paid, refunded and reversed, and in whatever order the statements are finalized, the credits
# of the finalized statements add up to what was paid for exactly the months they cover.
# ---------------------------------------------------------------------------
MONTHS = st.integers(1, 6)   # few months, so that statements, payments and reversals meet often
AMOUNTS = st.integers(1, 30000).map(lambda cents: Decimal(cents).scaleb(-2))
EVENTS = st.one_of(
    st.tuples(st.just("pay"), MONTHS, AMOUNTS),
    st.tuples(st.just("refund"), MONTHS, AMOUNTS),
    st.tuples(st.just("reverse"), st.integers(0, 60)),
    st.tuples(st.just("finalize"), MONTHS, MONTHS),
)


def month_window(first, last):
    first, last = sorted((first, last))
    return date(2025, first, 1), date(2025, last, calendar.monthrange(2025, last)[1])


def compatible(window, others):
    """A window may repeat another's bounds but never overlap it otherwise (the guard 0182 of the database)."""
    return all(other == window or other[1] < window[0] or other[0] > window[1] for other in others)


@settings(max_examples=500, deadline=None)
@given(events=st.lists(EVENTS, min_size=1, max_size=30))
def test_the_credits_of_all_statements_equal_what_was_paid_for_the_months_they_cover(events):
    ptype = PT_NK_VORAUSZAHLUNG
    payments: list[PaymentInput] = []
    statements = Statements(ptype)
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
            if not compatible(window, statements.windows):
                continue
            statements.finalize(payments, window)
            # After a statement is finalized the statements credit, for every month they cover, exactly the net that
            # was paid for it (a negative net included), and nothing for a month none of them covers: the one
            # finalized last has taken what the earlier ones missed, late payments, refunds and reversals alike.
            active = [p for p in payments if not p.is_reversed and not p.is_reversal]
            for month in range(1, 7):
                paid = sum((p.signed_amount for p in active if p.period_month == month), Decimal("0.00"))
                credited = sum((c.amount for c in statements.frozen if c.month == month), Decimal("0.00"))
                covered = any(start.month <= month <= end.month for start, end in statements.windows)
                assert credited == (paid if covered else Decimal("0.00")), (month, paid, credited, statements.windows)
