"""What a dunning item still owes is one rule: its Soll less what is assigned to it, to the cent (#973).

A draft freezes the Soll and the open principal of its items. Issuing it reads the Ist of every item from the ledger
again and compares: the same function, `open_principal`, gives the frozen and the current figure, and the identity of
an item (`item_key`, the identity the level counts by) finds its position in the ledger. Expected values are written
by hand from the rule: open = Soll - Ist, rounded half up, a surplus is negative.
"""
from datetime import date
from decimal import Decimal

import pytest

from app.engine import dunning
from app.engine.mietkonto import ExpectedCharge, OpenItem, PaymentInput, account_statement

pytestmark = pytest.mark.no_db

D = Decimal


@pytest.mark.parametrize("soll,ist,expected", [
    # A claim, part paid, fully paid, overpaid (a credit is negative: the sign is kept).
    ("500.00", "0.00", "500.00"),
    ("500.00", "200.00", "300.00"),
    ("500.00", "500.00", "0.00"),
    ("500.00", "620.00", "-120.00"),
    # A refund without a charge claims money back: Ist is negative, so the item is open.
    ("0.00", "-100.00", "100.00"),
    # A refund of 50.00 after a payment of 200.00 leaves 150.00 paid: the open amount is larger again.
    ("500.00", "150.00", "350.00"),
    # To the cent, half up (away from zero for a credit).
    ("10.005", "0.00", "10.01"),
    ("10.004", "0.00", "10.00"),
    ("0.010", "0.005", "0.01"),
    ("0.00", "0.005", "-0.01"),
    ("1234567.895", "0.00", "1234567.90"),
    # A day-accurate Soll of a part month stays what it is.
    ("609.68", "100.00", "509.68"),
])
def test_open_principal_is_soll_less_ist_to_the_cent_half_up(soll, ist, expected):
    result = dunning.open_principal(D(soll), D(ist))
    assert result == D(expected)
    assert isinstance(result, Decimal) and result.as_tuple().exponent == -2


def test_find_overdue_items_reads_the_same_rule_for_the_amount_and_for_the_filter():
    items = [
        OpenItem(2025, 3, "KALTMIETE", soll=D("10.005"), ist=D("0.00"), open_amount=D("10.005")),
        # Less than half a cent owed is no claim: the same rule that rounds the amount decides it is not overdue.
        OpenItem(2025, 4, "KALTMIETE", soll=D("0.004"), ist=D("0.00"), open_amount=D("0.004")),
    ]
    overdue = dunning.find_overdue_items(items, date(2025, 7, 1), current_year=2026)
    assert [(item.period_month, item.open_amount) for item in overdue] == [(3, D("10.01"))]


def charge(month, amount="500.00", payment_type="KALTMIETE", due=None):
    return ExpectedCharge(period_year=2025, period_month=month, payment_type=payment_type, amount=D(amount),
                          due_date=due or date(2025, month, 3))


def payment(amount, month, *, direction="IN", payment_type="KALTMIETE", reversed_=False, reversal=False):
    return PaymentInput(payment_id=None, payment_type=payment_type, direction=direction, amount=D(amount),
                        period_year=2025, period_month=month, is_reversed=reversed_, is_reversal=reversal)


def ledger(payments, charges=None):
    charges = charges if charges is not None else [charge(1), charge(2), charge(3)]
    return account_statement(charges, payments, as_of=date(2025, 12, 1))


def frozen(payments, month=2):
    """The overdue item of a month as a draft froze it."""
    (item,) = [item for item in dunning.find_overdue_items(
        list(ledger(payments).open_items), date(2025, 12, 1), current_year=2026) if item.period_month == month]
    return item


def test_every_overdue_item_finds_its_own_position_with_the_ist_it_froze():
    statement = ledger([payment("200.00", 2)])
    paid = dunning.paid_by_item(statement.open_items)
    for item in dunning.find_overdue_items(list(statement.open_items), date(2025, 12, 1), current_year=2026):
        assert paid[dunning.item_identity(item)] == item.ist
        assert dunning.principal_now(item, paid) == item.open_amount


def test_two_levies_of_one_month_are_two_positions_and_two_identities():
    first, second = date(2025, 6, 10), date(2025, 6, 20)
    statement = ledger([payment("40.00", 6, payment_type="SONDERZAHLUNG")], charges=[
        charge(6, "100.00", "SONDERZAHLUNG", first), charge(6, "50.00", "SONDERZAHLUNG", second)])
    paid = dunning.paid_by_item(statement.open_items)
    items = dunning.find_overdue_items(list(statement.open_items), date(2025, 12, 1), current_year=2026)
    assert len({dunning.item_identity(item) for item in items}) == 2
    # The 40.00 paid for the month go to the levy due first: 60.00 of it and all 50.00 of the second stay open.
    assert [dunning.principal_now(item, paid) for item in items] == [D("60.00"), D("50.00")]


def test_an_item_the_ledger_does_not_hold_is_unknown_not_zero_and_not_unchanged():
    item = frozen([payment("200.00", 2)])
    paid = dunning.paid_by_item(ledger([], charges=[charge(1), charge(3)]).open_items)
    assert dunning.principal_now(item, paid) is None
    assert dunning.principal_now(item, {}) is None


def test_a_key_that_two_positions_share_is_unknown_not_one_of_them():
    # Two bookings without a year of one type are two positions of the same identity (year 0, no month).
    twice = [OpenItem(None, None, "KALTMIETE", D("0.00"), D("-50.00"), D("50.00")),
             OpenItem(None, None, "KALTMIETE", D("0.00"), D("30.00"), D("-30.00"))]
    paid = dunning.paid_by_item(twice)
    (key,) = paid
    assert paid[key] is None
    item = dunning.OverdueItem(0, None, "KALTMIETE", D("0.00"), D("-50.00"), D("50.00"))
    assert dunning.item_identity(item) == key
    assert dunning.principal_now(item, paid) is None


# The ledger of the lease at the draft and at the issue: what a draft that demanded the February rent (500.00 owed)
# finds when it is issued. A row is (direction, amount) or, for a booking that was reversed, (direction, amount,
# "reversed") with its reversal (direction, amount, "reversal"). Every expected figure is 500.00 less what counts:
# the net of the booked payments that are not reversed and no reversal, an OUT counting negative.
IN_200 = ("IN", "200.00")
EVENT_ORDER = {
    # name: (payments at the draft, payments at the issue, open principal at the draft, open principal at the issue)
    "nothing happens": ([IN_200], [IN_200], "300.00", "300.00"),
    "nothing happens to an unpaid item": ([], [], "500.00", "500.00"),
    "a payment settles it in full": ([IN_200], [IN_200, ("IN", "300.00")], "300.00", "0.00"),
    "a payment settles it in part": ([IN_200], [IN_200, ("IN", "100.00")], "300.00", "200.00"),
    "an overpayment leaves a credit": ([IN_200], [IN_200, ("IN", "420.00")], "300.00", "-120.00"),
    "a refund makes it larger": ([IN_200], [IN_200, ("OUT", "50.00")], "300.00", "350.00"),
    "a payment is booked and reversed": ([IN_200], [
        IN_200, ("IN", "300.00", "reversed"), ("OUT", "300.00", "reversal")], "300.00", "300.00"),
    "a payment and its reversal, then a second pair": ([IN_200], [
        IN_200, ("IN", "300.00", "reversed"), ("OUT", "300.00", "reversal"),
        ("IN", "100.00", "reversed"), ("OUT", "100.00", "reversal")], "300.00", "300.00"),
    "the payment of the draft is reversed afterwards": ([IN_200], [
        ("IN", "200.00", "reversed"), ("OUT", "200.00", "reversal")], "300.00", "500.00"),
    "the payment of the draft is reversed and booked again": ([IN_200], [
        ("IN", "200.00", "reversed"), ("OUT", "200.00", "reversal"), IN_200], "300.00", "300.00"),
    "the payment of the draft is reversed and paid in full": ([IN_200], [
        ("IN", "200.00", "reversed"), ("OUT", "200.00", "reversal"), ("IN", "500.00")], "300.00", "0.00"),
}


def ledger_of(rows):
    return [payment(amount, 2, direction=direction, reversed_=(rest == ("reversed",)), reversal=(rest == ("reversal",)))
            for direction, amount, *rest in rows]


@pytest.mark.parametrize("name", EVENT_ORDER)
def test_the_open_principal_of_a_frozen_item_follows_the_events_after_its_draft(name):
    at_draft, at_issue, drafted, expected = EVENT_ORDER[name]
    item = frozen(ledger_of(at_draft))
    assert item.open_amount == D(drafted)
    now = ledger(ledger_of(at_issue))
    assert dunning.principal_now(item, dunning.paid_by_item(now.open_items)) == D(expected)
