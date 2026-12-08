"""#1036: statements of identical bounds that each froze the same days are taken back by the statement that follows.

Before #943 two finalized statements of identical bounds (the database allows them across accounting scopes) each froze
the advances of those days, 600.00 each for July to December. Twelve advances of 100.00 were paid, so 600.00 were
credited twice. A statement over January to June is derived next. The rule the engine keeps is that the credits of all
the statements of a lease add up to what was paid, net of refunds: the duplicate comes back through the bucket whose
frozen credits exceed what it holds (#966), also when a refund is the only reason a bucket is signed (#943).

The expected values are derived by hand in the comments from that rule, not read from the engine. They are the
guard of a case that cannot go wrong any more: without the `credited > total` rule of `derive_advance_credits_for_period`
the statement over January to June keeps its own 600.00 and the three statements credit 1.800,00 for 1.200,00 paid.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.engine.mietkonto import (
    AdvanceCredit,
    AdvanceFilter,
    PT_HK_VORAUSZAHLUNG,
    PT_NK_VORAUSZAHLUNG,
    PaymentInput,
)
from app.engine import mietkonto

pytestmark = pytest.mark.no_db

D = Decimal
LEASE = uuid.UUID(int=1036)
JAN_JUN = (date(2025, 1, 1), date(2025, 6, 30))
JUL_DEC = (date(2025, 7, 1), date(2025, 12, 31))
ADVANCE_TYPES = pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])


def paid(ptype, amount, month, *, direction="IN"):
    return PaymentInput(uuid.uuid4(), ptype, direction, D(amount), 2025, month, lease_agreement_id=LEASE)


def twelve(ptype):
    """One advance of 100.00 for each month of 2025."""
    return [paid(ptype, "100.00", month) for month in range(1, 13)]


def froze(window, amount_per_month="100.00"):
    """The credits one finalized statement froze for July to December: 6 x 100.00 = 600.00."""
    return [AdvanceCredit(2025, month, *window, D(amount_per_month)) for month in range(7, 13)]


def derive(payments, ptype, window, frozen, *, windows):
    return mietkonto.derive_advance_credits_for_period(
        payments, AdvanceFilter(frozenset({ptype}), 2025, LEASE), *window,
        finalized_credits=tuple(frozen), finalized_windows=tuple(windows))


def total(credits):
    return sum((credit.amount for credit in credits), D("0.00"))


def by_month(credits):
    return {credit.month: credit.amount for credit in credits}


@ADVANCE_TYPES
def test_two_statements_of_identical_bounds_that_each_froze_the_days_are_taken_back_after_a_refund(ptype):
    # A and B: July to December, 6 x 100.00 each = 600.00 each, 1.200,00 together for 600,00 paid in those months.
    first, second = froze(JUL_DEC), froze(JUL_DEC)
    # 40.00 of July's advance is paid back afterwards: 12 x 100.00 - 40.00 = 1.160,00 paid.
    payments = [*twelve(ptype), paid(ptype, "40.00", 7, direction="OUT")]

    spring = derive(payments, ptype, JAN_JUN, [*first, *second], windows=[JUL_DEC, JUL_DEC])

    # January to June: its own 6 x 100.00 = 600.00, and for July to December what A and B froze, 200.00 a month,
    # against what the month holds: July 60.00 net -> 60.00 - 200.00 = -140.00, August to December 100.00 -> -100.00.
    assert by_month(spring) == {**{month: D("100.00") for month in range(1, 7)}, 7: D("-140.00"),
                                **{month: D("-100.00") for month in range(8, 13)}}
    # 600.00 - 140.00 - 5 x 100.00 = -40.00, and A + B + C = 600.00 + 600.00 - 40.00 = 1.160,00: what was paid net of
    # the refund, with the duplicate taken back and nothing credited twice.
    assert total(spring) == D("-40.00")
    assert total(first) + total(second) + total(spring) == D("1160.00")


@ADVANCE_TYPES
def test_two_statements_of_identical_bounds_that_each_froze_the_days_are_taken_back_without_a_refund(ptype):
    first, second = froze(JUL_DEC), froze(JUL_DEC)
    payments = twelve(ptype)

    spring = derive(payments, ptype, JAN_JUN, [*first, *second], windows=[JUL_DEC, JUL_DEC])

    # No refund, so no bucket is signed by one: every month of July to December holds 100.00 against the 200.00
    # frozen, -100.00 each, 600.00 - 6 x 100.00 = 0.00 for the statement, and 1.200,00 = 12 x 100.00 together.
    assert by_month(spring) == {**{month: D("100.00") for month in range(1, 7)},
                                **{month: D("-100.00") for month in range(7, 13)}}
    assert total(spring) == D("0.00")
    assert total(first) + total(second) + total(spring) == D("1200.00")


@ADVANCE_TYPES
def test_a_third_statement_of_the_same_days_finds_nothing_left_to_take_back(ptype):
    first, second = froze(JUL_DEC), froze(JUL_DEC)
    payments = [*twelve(ptype), paid(ptype, "40.00", 7, direction="OUT")]
    windows = [JUL_DEC, JUL_DEC, JAN_JUN]
    spring = derive(payments, ptype, JAN_JUN, [*first, *second], windows=windows[:2])

    # The January to June statement above froze its -140.00 and -100.00: the same days again take back nothing more.
    again = derive(payments, ptype, JUL_DEC, [*first, *second, *spring], windows=windows)
    assert total(again) == D("0.00")
    assert total(first) + total(second) + total(spring) + total(again) == D("1160.00")
