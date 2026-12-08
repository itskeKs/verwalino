"""The Soll of a month that a dunning period cuts, and what it leaves open (#1070).

A draft over a period that starts or ends inside a month demands the day-accurate part of that month. Issuing the draft
reads the lease's statement over the same period again, so the cut month must come out the same, to the cent: the parts
of a split month add up to the monthly amount (largest remainder, ADR-0005), the cut month is listed with the Soll of the
period and the Ist the whole month holds, and its open principal is `open_principal`, Soll less Ist half up, negative for
a credit. Every figure is written by hand from the rule: a lease of 700.00 rent from 1 January 2026, nothing else.
January and March have 31 days, February 28 (2026 is no leap year); the day count of a part is inclusive of both ends.

Pure-function tests, no database: the call is the one `PaymentService.tenant_statement_in_current_scope` makes.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.engine.dunning import open_principal_by_item
from app.engine.mietkonto import (
    LeaseChargeInput, PaymentInput, PT_KALTMIETE, account_statement, tenant_expected_charges)

pytestmark = pytest.mark.no_db

D = Decimal
LEASE = LeaseChargeInput(uuid.uuid4(), date(2026, 1, 1), None, D('700.00'), D('0.00'))


def soll(start, end):
    """The Soll of the period, by month: [(month, amount)]."""
    return [(c.period_month, c.amount) for c in tenant_expected_charges(LEASE, start, end) if c.payment_type == PT_KALTMIETE]


@pytest.mark.parametrize('start,end,expected', [
    # Cut start: 15 to 31 January is 17 of 31 days, 700.00 x 17 / 31 = 383.8709; February whole.
    (date(2026, 1, 15), date(2026, 2, 28), [(1, D('383.87')), (2, D('700.00'))]),
    # Cut end: 1 to 14 February is 14 of 28 days, 700.00 x 14 / 28 = 350.00 exactly.
    (date(2026, 1, 1), date(2026, 2, 14), [(1, D('700.00')), (2, D('350.00'))]),
    # Both: January from the 15th (383.87), February whole, March to the 14th: 14 of 31 days, 700.00 x 14 / 31 = 316.1290.
    (date(2026, 1, 15), date(2026, 3, 14), [(1, D('383.87')), (2, D('700.00')), (3, D('316.13'))]),
    # The end day counts: 14 March itself is part of the period, 13 days would be 293.55.
    (date(2026, 3, 1), date(2026, 3, 14), [(3, D('316.13'))]),
    (date(2026, 3, 1), date(2026, 3, 13), [(3, D('293.55'))]),
    # A whole month stays whole.
    (date(2026, 2, 1), date(2026, 2, 28), [(2, D('700.00'))]),
])
def test_the_soll_of_a_cut_month_is_its_days_of_the_monthly_amount_to_the_cent(start, end, expected):
    assert soll(start, end) == expected


@pytest.mark.parametrize('month,days', [(1, 31), (2, 28), (3, 31), (4, 30)])
def test_the_parts_of_a_month_cut_anywhere_add_up_to_the_monthly_amount_to_the_cent(month, days):
    """Largest remainder: whatever day the month is cut at, its two parts are 700.00 together, no cent lost or invented."""
    first, last = date(2026, month, 1), date(2026, month, days)
    for cut in range(2, days + 1):
        before = soll(first, date(2026, month, cut - 1))
        after = soll(date(2026, month, cut), last)
        assert sum(amount for _, amount in before + after) == D('700.00'), (month, cut, before, after)


def statement(start, end, payments=()):
    """The statement of a lease over a period as the service reads it: the whole years for the set-off, the period's Soll."""
    years = (start.replace(month=1, day=1), end.replace(month=12, day=31))
    return account_statement(
        tenant_expected_charges(LEASE, *years), list(payments), as_of=date(2026, 4, 20), set_off_surplus=True,
        period=(start, end), period_charges=tenant_expected_charges(LEASE, start, end))


def paid(amount, month, *, direction='IN', reversed_=False, reversal=False):
    return PaymentInput(payment_id=uuid.uuid4(), payment_type=PT_KALTMIETE, direction=direction, amount=D(amount),
                        period_year=2026, period_month=month, is_reversed=reversed_, is_reversal=reversal)


def owed(start, end, payments=()):
    """The open principal of every position of the statement, by month of the Kaltmiete."""
    now = open_principal_by_item(statement(start, end, payments).open_items)
    return {dict(key)['period_month']: amount for key, amount in now.items() if dict(key)['payment_type'] == PT_KALTMIETE}


CUT_START = (date(2026, 1, 15), date(2026, 2, 28))


@pytest.mark.parametrize('payments,expected', [
    # Nothing paid: the part month owes its own Soll.
    ([], {1: D('383.87'), 2: D('700.00')}),
    # A part payment of 100.00 leaves 383.87 - 100.00 = 283.87; 200.00 leaves 183.87.
    ([paid('100.00', 1)], {1: D('283.87'), 2: D('700.00')}),
    ([paid('200.00', 1)], {1: D('183.87'), 2: D('700.00')}),
    # Paid in full: nothing open.
    ([paid('383.87', 1)], {1: D('0.00'), 2: D('700.00')}),
    # 400.00 paid: the month is read in full for the set-off (700.00 owed, so no surplus there) and listed with the Soll
    # of the period, so the credit of the position is 383.87 - 400.00 = -16.13, negative, never silently zero.
    ([paid('400.00', 1)], {1: D('-16.13'), 2: D('700.00')}),
    # The whole January (700.00) paid: no surplus for the set-off (the month owes 700.00), and the part month shows the
    # credit of 383.87 - 700.00 = -316.13; February is untouched.
    ([paid('700.00', 1)], {1: D('-316.13'), 2: D('700.00')}),
    # A refund after a payment makes the open amount larger again: 100.00 paid, 30.00 paid back, 383.87 - 70.00 = 313.87.
    ([paid('100.00', 1), paid('30.00', 1, direction='OUT')], {1: D('313.87'), 2: D('700.00')}),
    # A refund without a payment is a claim of the tenant: Ist -30.00, open 383.87 + 30.00 = 413.87.
    ([paid('30.00', 1, direction='OUT')], {1: D('413.87'), 2: D('700.00')}),
    # A Storno: a payment that was reversed, and its reversal, count for nothing.
    ([paid('383.87', 1, reversed_=True), paid('383.87', 1, direction='OUT', reversal=True)], {1: D('383.87'), 2: D('700.00')}),
])
def test_what_a_part_month_leaves_open_is_its_soll_less_the_ist_to_the_cent(payments, expected):
    assert owed(*CUT_START, payments) == expected
