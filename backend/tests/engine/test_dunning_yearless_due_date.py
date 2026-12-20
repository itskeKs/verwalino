"""The due date of a booking without a year is its value date, never a day read from the clock (#1187).

A refund or payout booked without a period (an OUT payment with no year) makes an item that has no Soll and no month:
the money left, and that is the claim. The owner decided on 2026-12-19: such an item is due on its VALUE DATE; a position
that merges refunds of different days is split per value date, one due date per item; a booking without a value date is
refused for that item with a structured code. Before, the item was due on 1 January of the year the notice was made in,
so the same data demanded another amount (and another interest) the day the year turned.

Every expected value is written by hand from the rule: open = Soll less Ist (a refund counts negative, so it is a claim),
an item is overdue the day after its due date plus the grace days, interest starts the day after the due date (statutory
interest from the due date, rate 7.00 % a year = base 2.00 % + 5 points, 365 days). Nothing here reads a clock: the engine
is pure, and the reference date is the only date a notice is judged on.
"""
from __future__ import annotations

import inspect
import random
import uuid
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.engine import dunning
from app.engine.dunning import (
    OverdueItem, UnknownDueDate, assemble_dunning, dated_positions, dunning_account, find_overdue_items, item_identity, item_key,
    open_item_identity, open_principal_by_item, select_dunning_period,
)
from app.engine.mietkonto import ExpectedCharge, OpenItem, PaymentInput, account_statement

pytestmark = pytest.mark.no_db

D = Decimal
OWNER = uuid.UUID(int=1187)
HAUSGELD = "HAUSGELD_VORSCHUSS"
REFERENCE = date(2026, 3, 20)
MARCH = (date(2026, 3, 1), date(2026, 3, 31))
RATES = ((date(2026, 1, 1), D("2.00")),)  # base rate 2.00 % + 5 points = 7.00 % a year


def hausgeld(amount="400.00"):
    """The Hausgeld of March 2026, due on the 3rd."""
    return ExpectedCharge(period_year=2026, period_month=3, payment_type=HAUSGELD, amount=D(amount),
                          owner_profile_id=OWNER, due_date=date(2026, 3, 3))


def booked(amount, on, *, direction="OUT", year=None, month=None, payment_type=HAUSGELD):
    """A booked payment of the owner; by default a refund without a period."""
    return PaymentInput(payment_id=None, payment_type=payment_type, direction=direction, amount=D(amount),
                        period_year=year, period_month=month, owner_profile_id=OWNER, value_date=on)


def unit_statement(payments, charges=None):
    """The account of an owner or a unit: no set-off, as `unit_account` reads it (the dates of the bookings without a year
    are kept whatever the caller asks for)."""
    return account_statement([hausgeld()] if charges is None else charges, payments, as_of=REFERENCE)


def lease_statement(payments, charges=None):
    """The statement of a lease: the surplus is set off and the period selects the positions shown."""
    return account_statement([hausgeld()] if charges is None else charges, payments, as_of=REFERENCE,
                             set_off_surplus=True, period=MARCH)


def overdue_of(result, reference=REFERENCE, **kwargs):
    return find_overdue_items(list(result.open_items), reference, **kwargs)


def shown(items):
    """(year, month, type, open, due) of each overdue item."""
    return [(item.period_year, item.period_month, item.payment_type, item.open_amount, item.due_date) for item in items]


def total(items):
    return sum((item.open_amount for item in items), D("0.00"))


STATEMENTS = pytest.mark.parametrize("statement", [unit_statement, lease_statement], ids=["unit-account", "lease-statement"])


# --- the rule ---------------------------------------------------------------------------------------------------------

@STATEMENTS
def test_a_refund_without_a_year_is_due_on_its_value_date(statement):
    """Hausgeld March 2026 400.00 (due 3 March) and a refund of 50.00 without a year, value date 10 March, as of 20 March:
    both are overdue, 450.00, the refund since 10 March."""
    items = overdue_of(statement([booked("50.00", date(2026, 3, 10))]))
    assert shown(items) == [(None, None, HAUSGELD, D("50.00"), date(2026, 3, 10)),
                            (2026, 3, HAUSGELD, D("400.00"), date(2026, 3, 3))]
    assert total(items) == D("450.00")


@STATEMENTS
def test_two_refunds_of_different_days_are_two_items_with_a_due_date_each(statement):
    items = overdue_of(statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15))]))
    assert shown(items) == [(None, None, HAUSGELD, D("50.00"), date(2026, 3, 10)),
                            (None, None, HAUSGELD, D("30.00"), date(2026, 3, 15)),
                            (2026, 3, HAUSGELD, D("400.00"), date(2026, 3, 3))]
    assert total(items) == D("480.00")


@STATEMENTS
def test_two_refunds_of_one_day_are_one_item(statement):
    items = overdue_of(statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 10))]))
    assert shown(items)[0] == (None, None, HAUSGELD, D("80.00"), date(2026, 3, 10))
    assert len(items) == 2


@pytest.mark.parametrize("reference,grace,overdue", [
    (date(2026, 3, 10), 0, False),   # on its value date a refund is due, not overdue
    (date(2026, 3, 11), 0, True),    # the day after it is
    (date(2026, 3, 15), 5, False),   # with five days of grace the fifth day after is the last one that is not
    (date(2026, 3, 16), 5, True),
    (date(2025, 12, 31), 0, False),  # a notice dated before the refund does not demand it (back-dated, an earlier year)
    (date(2027, 1, 1), 0, True),     # and one dated in a later year does, the same amount
])
@STATEMENTS
def test_a_refund_is_overdue_the_day_after_its_value_date_plus_the_grace_days(statement, reference, grace, overdue):
    items = find_overdue_items(list(statement([booked("50.00", date(2026, 3, 10))], charges=[]).open_items), reference, grace)
    assert [item.open_amount for item in items] == ([D("50.00")] if overdue else [])


@STATEMENTS
def test_a_refund_whose_value_date_lies_after_the_reference_date_is_not_overdue_and_does_not_enter_the_principal(statement):
    items = overdue_of(statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 25))]))
    assert total(items) == D("450.00")
    assert [item.due_date for item in items] == [date(2026, 3, 10), date(2026, 3, 3)]


def test_the_due_date_of_an_item_with_a_year_is_unchanged():
    """An item with a year takes its own due date, else the first of its month (January without a month): the rule of a
    booking without a year touches none of them."""
    own = ExpectedCharge(2026, 3, "KALTMIETE", D("500.00"), due_date=date(2026, 3, 5))
    assert dunning.due_day(overdue_of(account_statement([own], []))[0]) == date(2026, 3, 5)
    items = overdue_of(account_statement([ExpectedCharge(2026, 3, HAUSGELD, D("10.00")),
                                          ExpectedCharge(2026, None, "NACHZAHLUNG", D("20.00"))], []))
    assert [(item.period_month, item.due_date, dunning.due_day(item)) for item in items] == [
        (None, None, date(2026, 1, 1)), (3, None, date(2026, 3, 1))]


# --- the demand does not depend on the day it is made --------------------------------------------------------------------

def test_the_engine_is_given_no_year_to_date_an_item_with():
    """The year of the clock was the argument that moved the demand. There is none any more: the one reference date is the
    day a notice is judged on, and a booking without a year is dated by its own value date."""
    parameters = inspect.signature(find_overdue_items).parameters
    assert not [name for name in parameters if "year" in name], list(parameters)
    assert [name for name in parameters] == ["open_items", "reference_date", "grace_days"]
    with pytest.raises(TypeError):
        find_overdue_items([], REFERENCE, current_year=2027)  # type: ignore[call-arg]


@pytest.mark.parametrize("reference", [date(2026, 3, 20), date(2026, 12, 15), date(2027, 1, 5)])
@STATEMENTS
def test_the_principal_of_a_notice_is_the_same_whatever_year_it_is_made_in(statement, reference):
    """The reference date is all there is: for a reference date inside 2026 or after it the same refund is the same 50.00,
    whichever calendar year `today` is in. The Hausgeld of March and the refund of 10 March are 450.00 on all three."""
    items = find_overdue_items(list(statement([booked("50.00", date(2026, 3, 10))]).open_items), reference)
    assert total(items) == D("450.00")


# --- a booking without a value date --------------------------------------------------------------------------------------

@pytest.mark.parametrize("statement", [unit_statement, lease_statement], ids=["unit-account", "lease-statement"])
def test_a_refund_without_a_year_and_without_a_value_date_is_refused_with_a_code_never_dated(statement):
    result = statement([booked("50.00", None), booked("30.00", date(2026, 3, 10))])
    with pytest.raises(UnknownDueDate) as refused:
        overdue_of(result)
    assert refused.value.code == "dunning_value_date_missing"
    assert [(item.payment_type, item.open_amount, item.due_date) for item in refused.value.undated] == [
        (HAUSGELD, D("50.00"), None)]
    # What could be dated is handed on, so that a caller that only counts can count it too.
    assert shown(refused.value.overdue) == [(None, None, HAUSGELD, D("30.00"), date(2026, 3, 10)),
                                            (2026, 3, HAUSGELD, D("400.00"), date(2026, 3, 3))]


def test_money_without_a_value_date_that_is_no_claim_refuses_nothing():
    """A receipt without a year and without a value date is a credit: never overdue, never refused."""
    result = unit_statement([booked("50.00", None, direction="IN")])
    assert shown(overdue_of(result)) == [(2026, 3, HAUSGELD, D("400.00"), date(2026, 3, 3))]


def test_a_position_that_was_read_without_its_dates_is_refused_and_not_dated_by_the_reference_date():
    """The reference date is the day a notice is judged on, never the day a claim fell due: a refund whose dates were not read
    has no due date, whatever year the notice is made in."""
    undated = dated_positions(OpenItem(period_year=None, period_month=None, payment_type=HAUSGELD, soll=D("0.00"),
                                       ist=D("-50.00"), open_amount=D("50.00")))
    assert [(item.due_date, item.open_amount) for item in undated] == [(None, D("50.00"))]
    for year in (2026, 2027):
        with pytest.raises(UnknownDueDate):
            find_overdue_items(undated, date(year, 6, 30))


# --- what pays a refund ----------------------------------------------------------------------------------------------------

@STATEMENTS
def test_an_incoming_booking_without_a_year_pays_the_oldest_refund_first(statement):
    """Refunds of 50.00 (10 March) and 30.00 (15 March), 60.00 paid back without a year on 18 March: the oldest refund is paid
    in full and 10.00 of the next one, 20.00 are left, due on 15 March. 80.00 - 60.00 = 20.00 is the position's own amount."""
    result = statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15)),
                        booked("60.00", date(2026, 3, 18), direction="IN")], charges=[])
    assert shown(overdue_of(result)) == [(None, None, HAUSGELD, D("20.00"), date(2026, 3, 15))]


@STATEMENTS
def test_a_refund_that_was_paid_back_in_full_is_no_claim(statement):
    result = statement([booked("50.00", date(2026, 3, 10)), booked("50.00", date(2026, 3, 12), direction="IN")], charges=[])
    assert overdue_of(result) == []
    assert unit_statement([booked("50.00", date(2026, 3, 10)), booked("70.00", date(2026, 3, 12), direction="IN")],
                          charges=[]).open_items[0].open_amount == D("-20.00")


@STATEMENTS
def test_money_paid_before_the_refund_is_taken_off_it_whatever_the_order_of_the_days(statement):
    result = statement([booked("20.00", date(2026, 3, 5), direction="IN"), booked("50.00", date(2026, 3, 10))], charges=[])
    assert shown(overdue_of(result)) == [(None, None, HAUSGELD, D("30.00"), date(2026, 3, 10))]


@pytest.mark.parametrize("events", [
    [("OUT", "50.00", 10)],
    [("OUT", "50.00", 10), ("OUT", "30.00", 15)],
    [("OUT", "50.00", 10), ("IN", "20.00", 12)],
    [("IN", "20.00", 5), ("OUT", "50.00", 10), ("OUT", "30.00", 15), ("IN", "25.00", 16)],
    [("OUT", "50.00", 10), ("OUT", "30.00", 10), ("IN", "80.00", 11)],
    [("OUT", "50.00", 10), ("IN", "70.00", 11), ("OUT", "30.00", 15)],
    [("OUT", "50.00", 10), ("IN", "50.00", 12)],                                         # paid back in full
    [("IN", "50.00", 5), ("OUT", "50.00", 10)],                                          # paid back before the refund
    [("OUT", "50.00", 10), ("OUT", "30.00", 15), ("IN", "50.00", 18)],                   # the older of two is settled
    [("OUT", "50.00", 10), ("IN", "50.00", 10)],                                         # the same day
    [("OUT", "50.00", 10), ("IN", "20.00", 10)],                                         # the same day, in part
])
@STATEMENTS
def test_the_items_of_a_position_add_up_to_what_the_position_holds_open(statement, events):
    """The split changes how many items there are and when each falls due, never how much the position owes: the open
    principal of the items is the position's open amount when it is a claim (a credit is no item)."""
    result = statement([booked(amount, date(2026, 3, day), direction=direction) for direction, amount, day in events], charges=[])
    position = sum((item.open_amount for item in result.open_items), D("0.00"))
    claim = sum((item.open_amount for item in dated_positions(result.open_items[0])), D("0.00"))
    assert claim == max(position, D("0.00"))
    assert total(find_overdue_items(list(result.open_items), date(2026, 12, 31))) == claim


# --- a refund that was paid back after a draft demanded it ---------------------------------------------------------------------
#
# The draft holds an item per value date. Issuing it reads the ledger again and finds each item by its key (type, year, month and
# value date); a refund that is paid back by then is a position that owes 0.00 and stays listed, so the refusal names the 0.00
# the account holds open (`dunning_principal_changed`) and not "no unique position" (`dunning_item_missing`). Sign is the risk:
# the same key must read 50.00 when nothing was paid, 30.00 after 20.00 were paid, 0.00 after all of it was, never negative.

def drafted(statement):
    """The item a draft holds for a refund of 10 March: what the engine makes of the account on the day the draft is made (its
    key is the value date, whatever the amount)."""
    [item] = overdue_of(statement([booked("50.00", date(2026, 3, 10))], charges=[]))
    return item


@pytest.mark.parametrize("events,owes", [
    ([("OUT", "50.00", 10)], "50.00"),
    ([("OUT", "50.00", 10), ("IN", "20.00", 12)], "30.00"),                  # part paid: the figure of the draft minus 20.00
    ([("OUT", "50.00", 10), ("IN", "50.00", 12)], "0.00"),                   # paid back after the refund
    ([("IN", "50.00", 5), ("OUT", "50.00", 10)], "0.00"),                    # paid back before the refund
    ([("OUT", "50.00", 10), ("IN", "70.00", 12)], "0.00"),                   # paid back with 20.00 more: a credit is no negative item
    ([("OUT", "50.00", 10), ("IN", "50.00", 10)], "0.00"),                   # the same day, net nothing
    ([("OUT", "50.00", 10), ("IN", "20.00", 10)], "30.00"),                  # the same day, net 30.00
    ([("OUT", "50.00", 10), ("OUT", "30.00", 10), ("IN", "80.00", 11)], "0.00"),  # the refunds of the day, paid back
])
@STATEMENTS
def test_the_item_of_a_draft_stays_listed_with_what_it_owes_now_even_when_it_is_paid_back(statement, events, owes):
    item = drafted(statement)
    now = statement([booked(amount, date(2026, 3, day), direction=direction) for direction, amount, day in events], charges=[])
    assert open_principal_by_item(now.open_items)[item_identity(item)] == D(owes)
    # Never an item that a notice demands unless something is owed on it.
    assert [i.open_amount for i in overdue_of(now)] == ([D(owes)] if D(owes) else [])


@STATEMENTS
def test_of_two_refunds_the_one_that_is_paid_back_stays_listed_at_zero_and_only_the_other_is_overdue(statement):
    """Refunds of 50.00 (10 March) and 30.00 (15 March), 50.00 paid back on 18 March: the oldest is settled (money pays the
    oldest claim first), the second is 30.00 open. Both draft items are found; 0.00 + 30.00 is what the position holds."""
    draft = overdue_of(statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15))], charges=[]))
    now = statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15)),
                     booked("50.00", date(2026, 3, 18), direction="IN")], charges=[])
    owed = open_principal_by_item(now.open_items)
    assert [owed[item_identity(item)] for item in draft] == [D("0.00"), D("30.00")]
    assert shown(overdue_of(now)) == [(None, None, HAUSGELD, D("30.00"), date(2026, 3, 15))]
    assert sum((value for value in owed.values()), D("0.00")) == now.open_items[0].open_amount == D("30.00")


def test_a_settled_refund_is_listed_with_nothing_open_and_no_payment_to_count():
    """The settled position of a refund carries no Soll, no Ist and no open amount; it is the due date alone that identifies it."""
    [settled] = dated_positions(unit_statement([booked("50.00", date(2026, 3, 10)), booked("50.00", date(2026, 3, 12), direction="IN")],
                                               charges=[]).open_items[0])
    assert (settled.due_date, settled.soll, settled.ist, settled.open_amount) == (date(2026, 3, 10), D("0.00"), D("0.00"), D("0.00"))
    assert not str(settled.ist).startswith("-")


@STATEMENTS
def test_a_credit_without_a_refund_is_listed_as_it_is(statement):
    credit = statement([booked("50.00", date(2026, 3, 10), direction="IN")], charges=[]).open_items[0]
    assert dated_positions(credit) == [credit]


# --- interest runs from each item's own date ------------------------------------------------------------------------------

def test_interest_runs_from_the_value_date_of_each_refund():
    """50.00 from 11 March to 20 March (10 days): 50 x 7 x 10 / 36500 = 0.0959, 0.10 EUR; 30.00 from 16 March to 20 March
    (5 days): 30 x 7 x 5 / 36500 = 0.0288, 0.03 EUR. Together 0.13 EUR on 80.00."""
    items = overdue_of(unit_statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15))], charges=[]))
    notice = assemble_dunning(items, 0, REFERENCE, rate_periods=RATES)
    assert (notice.principal_amount, notice.interest_amount) == (D("80.00"), D("0.13"))
    assert [(row["due_date"], row["interest_start"], row["days"], row["interest"]) for row in notice.interest_snapshot["items"]] == [
        ("2026-03-10", "2026-03-11", 10, "0.10"), ("2026-03-15", "2026-03-16", 5, "0.03")]


def test_interest_on_a_part_paid_refund_runs_on_what_was_left_and_stops_when_the_money_came_back():
    """50.00 refunded on 10 March, 20.00 paid back on 12 March: 50.00 for 1 day (11 March), 30.00 for the 9 days from 12 to
    20 March: 50 x 7 x 1 / 36500 + 30 x 7 x 9 / 36500 = 0.0096 + 0.0518 = 0.0614, 0.06 EUR."""
    items = overdue_of(unit_statement([booked("50.00", date(2026, 3, 10)), booked("20.00", date(2026, 3, 12), direction="IN")],
                                      charges=[]))
    notice = assemble_dunning(items, 0, REFERENCE, rate_periods=RATES)
    assert (notice.principal_amount, notice.interest_amount) == (D("30.00"), D("0.06"))


def test_the_interest_of_a_claim_that_is_not_dated_is_refused_not_started_on_a_guessed_day():
    item = OverdueItem(None, None, HAUSGELD, D("0.00"), D("-10.00"), D("10.00"))
    for issued in (date(2026, 3, 20), date(2027, 3, 20)):
        with pytest.raises(UnknownDueDate):
            assemble_dunning([item], 0, issued, rate_periods=RATES)


# --- the identity of an item: what a notice and the ledger find each other by ---------------------------------------------------

def test_two_refunds_of_one_type_are_two_keys_and_two_identities_and_each_finds_its_own_position():
    result = unit_statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 15))], charges=[])
    items = overdue_of(result)
    keys = [item_key(item) for item in items]
    assert keys == [{"payment_type": HAUSGELD, "period_year": None, "period_month": None, "due_date": "2026-03-10"},
                    {"payment_type": HAUSGELD, "period_year": None, "period_month": None, "due_date": "2026-03-15"}]
    owed = open_principal_by_item(result.open_items)
    assert [owed[item_identity(item)] for item in items] == [D("50.00"), D("30.00")]
    # What the draft froze finds the same positions again: the identity of a frozen row is the one of the item it came from.
    frozen = assemble_dunning(items, 0, REFERENCE).items_snapshot()
    assert [{key: row[key] for key in ("payment_type", "period_year", "period_month", "due_date")} for row in frozen] == keys


def test_a_position_that_moved_is_not_found_under_its_old_identity():
    """A second refund on the day of the first one makes one item of 80.00 (due 10 March); a draft of 50.00 finds its
    position with 80.00 open now, and a refund of another day is a position of its own and leaves the first alone."""
    item = overdue_of(unit_statement([booked("50.00", date(2026, 3, 10))], charges=[]))[0]
    same_day = open_principal_by_item(unit_statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 10))],
                                                     charges=[]).open_items)
    assert same_day[item_identity(item)] == D("80.00")
    other_day = open_principal_by_item(unit_statement([booked("50.00", date(2026, 3, 10)), booked("30.00", date(2026, 3, 12))],
                                                      charges=[]).open_items)
    assert other_day[item_identity(item)] == D("50.00")
    assert len(other_day) == 2


def test_a_credit_or_a_settled_position_is_listed_without_a_due_date_and_matches_no_item():
    credit = unit_statement([booked("50.00", date(2026, 3, 10), direction="IN")], charges=[]).open_items[0]
    assert open_item_identity(credit) == (("payment_type", HAUSGELD), ("period_month", None), ("period_year", None))
    assert open_principal_by_item([credit]) == {open_item_identity(credit): D("-50.00")}


def test_a_row_of_the_old_rule_is_never_the_identity_of_a_refund_valued_on_the_day_it_stored():
    """The old rule stored a refund without a year as the year 0 with the first of January of the year it was made in as its date.
    A refund of the new rule valued exactly on 1 January has the same date, and still is another item: its ledger position is
    found by its own identity, and the identity of that old row finds no position of the ledger (a position is never dated by
    the clock)."""
    result = unit_statement([booked("50.00", date(2026, 1, 1))], charges=[])
    (new,) = overdue_of(result)
    assert (new.period_year, new.due_date) == (None, date(2026, 1, 1))
    old = OverdueItem(0, None, HAUSGELD, D("0.00"), D("-50.00"), D("50.00"), due_date=date(2026, 1, 1))
    owed = open_principal_by_item(result.open_items)
    assert owed[item_identity(new)] == D("50.00")
    assert item_identity(old) not in owed


def test_an_item_with_a_year_keeps_its_key_whatever_its_due_date():
    key = item_key(OverdueItem(2026, 3, HAUSGELD, D("400.00"), D("0.00"), D("400.00"), due_date=date(2026, 3, 3)))
    assert key == {"payment_type": HAUSGELD, "period_year": 2026, "period_month": 3}


# --- repayment across calendar years (#1439) -----------------------------------------------------------------------------

DECEMBER_REFUND = date(2026, 12, 20)
JANUARY_REFUND = date(2027, 1, 2)
LAST_DAY = date(2029, 1, 10)
CROSS_YEAR_ACCOUNTS = pytest.mark.parametrize("payment_type,set_off", [("KALTMIETE", True), (HAUSGELD, False)],
                                               ids=["tenant", "owner"])


def cross_year_account(payment_type, set_off, events, charges=()):
    payments = [booked(amount, day, direction=direction, payment_type=payment_type)
                for direction, amount, day in events]
    return account_statement(list(charges), payments, as_of=LAST_DAY, set_off_surplus=set_off,
                             period=(date(2025, 1, 1), LAST_DAY))


@CROSS_YEAR_ACCOUNTS
@pytest.mark.parametrize("receipt,remaining", [
    ([("IN", "50.00", date(2027, 1, 5))], "0.00"),
    ([("IN", "20.00", date(2027, 1, 5))], "30.00"),
    ([("IN", "20.00", date(2025, 12, 31))], "30.00"),
    ([("IN", "50.00", date(2026, 12, 25))], "0.00"),
    ([("IN", "20.00", date(2028, 1, 5))], "30.00"),
    ([("IN", "70.00", date(2027, 1, 5))], "0.00"),
    ([("IN", "10.00", date(2027, 1, 5)), ("IN", "20.00", date(2028, 3, 5))], "20.00"),
])
def test_yearless_repayment_settles_the_refund_whichever_year_it_is_booked_in(payment_type, set_off, receipt, remaining):
    refund = [("OUT", "50.00", DECEMBER_REFUND)]
    [draft] = overdue_of(cross_year_account(payment_type, set_off, refund), LAST_DAY)
    now = cross_year_account(payment_type, set_off, refund + receipt)
    remaining = D(remaining)
    # The creation and issue-time readers must use the same cross-year allocation, retaining the settled item's key.
    assert open_principal_by_item(now.open_items)[item_identity(draft)] == remaining
    assert shown(overdue_of(now, LAST_DAY)) == ([(None, None, payment_type, remaining, DECEMBER_REFUND)] if remaining else [])


@CROSS_YEAR_ACCOUNTS
def test_repayment_across_two_years_settles_the_oldest_refund_first(payment_type, set_off):
    refunds = [("OUT", "50.00", DECEMBER_REFUND), ("OUT", "30.00", JANUARY_REFUND)]
    draft = overdue_of(cross_year_account(payment_type, set_off, refunds), LAST_DAY)
    now = cross_year_account(payment_type, set_off, refunds + [("IN", "60.00", date(2027, 1, 5))])
    owed = open_principal_by_item(now.open_items)
    assert [owed[item_identity(item)] for item in draft] == [D("0.00"), D("20.00")]
    assert shown(overdue_of(now, LAST_DAY)) == [(None, None, payment_type, D("20.00"), JANUARY_REFUND)]


@CROSS_YEAR_ACCOUNTS
def test_a_yearless_receipt_only_settles_refunds_of_its_own_type(payment_type, set_off):
    other = "NK_VORAUSZAHLUNG" if set_off else "RUECKLAGENANTEIL"
    result = account_statement([], [booked("50.00", DECEMBER_REFUND, payment_type=payment_type),
                                     booked("50.00", date(2027, 1, 5), direction="IN", payment_type=other)],
                               as_of=LAST_DAY, set_off_surplus=set_off)
    [item] = overdue_of(result, LAST_DAY)
    assert (item.payment_type, item.open_amount) == (payment_type, D("50.00"))
    assert open_principal_by_item(result.open_items)[item_identity(item)] == D("50.00")


def test_ordinary_tenant_statement_keeps_its_annual_setoff_before_joining_refunds():
    charge = ExpectedCharge(2027, 1, "KALTMIETE", D("30.00"), due_date=date(2027, 1, 3))
    result = cross_year_account("KALTMIETE", True, [("OUT", "50.00", DECEMBER_REFUND),
                                                     ("IN", "50.00", date(2027, 1, 5))], [charge])
    assert sorted(item.open_amount for item in result.open_items) == [D("-20.00"), D("0.00"), D("50.00")]
    [item] = overdue_of(result, LAST_DAY)
    assert (item.open_amount, item.due_date) == (D("30.00"), DECEMBER_REFUND)
    assert open_principal_by_item(result.open_items)[item_identity(item)] == D("30.00")
    assert result.balance == D("30.00")


def test_yearless_repayment_keeps_the_date_it_reduces_interest():
    reference = date(2027, 1, 10)
    result = cross_year_account("KALTMIETE", True, [("OUT", "50.00", DECEMBER_REFUND),
                                                     ("IN", "20.00", date(2027, 1, 5))])
    notice = assemble_dunning(overdue_of(result, reference), 0, reference,
                              rate_periods=((date(2026, 7, 1), D("2.00")), (date(2027, 1, 1), D("2.00"))))
    # 15 days at 50.00 + 6 days at 30.00, at 7% per year, round(930 * 7 / 36500) = 0.18 EUR.
    assert (notice.principal_amount, notice.interest_amount) == (D("30.00"), D("0.18"))
    [row] = notice.interest_snapshot["items"]
    assert [(segment["start"], segment["end"], segment["principal"]) for segment in row["segments"]] == [
        ("2026-12-21", "2027-01-04", "50.00"), ("2027-01-05", "2027-01-10", "30.00")]


def test_disjoint_fragments_of_a_yearless_position_can_share_a_calendar_year():
    refund = OpenItem(None, None, "KALTMIETE", D("0.00"), D("-50.00"), D("50.00"),
                      payment_changes=((DECEMBER_REFUND, D("-50.00")),))
    receipt = OpenItem(None, None, "KALTMIETE", D("0.00"), D("20.00"), D("-20.00"),
                       payment_changes=((date(2026, 12, 30), D("10.00")), (date(2027, 1, 5), D("10.00"))))
    [item] = find_overdue_items([refund, receipt], LAST_DAY)
    assert (item.due_date, item.open_amount) == (DECEMBER_REFUND, D("30.00"))
    assert open_principal_by_item([refund, receipt])[item_identity(item)] == D("30.00")


def test_overlapping_dated_positions_still_have_an_ambiguous_identity():
    first = OpenItem(None, None, "KALTMIETE", D("0.00"), D("-50.00"), D("50.00"),
                     payment_changes=((DECEMBER_REFUND, D("-50.00")),))
    second = OpenItem(None, None, "KALTMIETE", D("0.00"), D("-20.00"), D("20.00"),
                      payment_changes=((DECEMBER_REFUND, D("-20.00")),))
    items = find_overdue_items([first, second], LAST_DAY)
    assert [item.open_amount for item in items] == [D("50.00"), D("20.00")]
    assert open_principal_by_item([first, second]) == {item_identity(items[0]): None}


def test_undated_and_settled_refunds_and_legacy_year_zero_keep_distinct_keys():
    result = cross_year_account("KALTMIETE", True, [("OUT", "50.00", DECEMBER_REFUND),
                                                     ("OUT", "10.00", None),
                                                     ("IN", "50.00", date(2027, 1, 5))])
    legacy = OpenItem(0, None, "KALTMIETE", D("0.00"), D("-20.00"), D("20.00"), due_date=DECEMBER_REFUND)
    items = [*result.open_items, legacy]
    with pytest.raises(UnknownDueDate) as refused:
        find_overdue_items(items, LAST_DAY)
    assert [item.open_amount for item in refused.value.undated] == [D("10.00")]
    assert shown(refused.value.overdue) == [(0, None, "KALTMIETE", D("20.00"), DECEMBER_REFUND)]
    owed = open_principal_by_item(items)
    refund = OverdueItem(None, None, "KALTMIETE", D("0.00"), D("0.00"), D("0.00"), due_date=DECEMBER_REFUND)
    assert owed[item_identity(refund)] == D("0.00")
    assert owed[open_item_identity(refused.value.undated[0])] == D("10.00")
    assert owed[open_item_identity(legacy)] == D("20.00")


def test_a_month_alone_keeps_its_key_but_assigns_no_year_to_a_refund():
    payments = [booked("50", DECEMBER_REFUND, month=12, payment_type="KALTMIETE"),
                booked("20", date(2027, 1, 5), month=12, payment_type="KALTMIETE", direction="IN")]
    result = account_statement([], payments, as_of=LAST_DAY, set_off_surplus=True)
    [item] = overdue_of(result, LAST_DAY)
    assert shown([item]) == [(None, 12, "KALTMIETE", D("30.00"), DECEMBER_REFUND)]
    assert open_principal_by_item(result.open_items)[item_identity(item)] == D("30.00")



def test_yearless_dunning_keeps_assigned_rent_set_off_and_settles_only_the_remaining_refund():
    period = (date(2026, 3, 1), date(2026, 6, 30))
    reference = date(2026, 9, 15)
    rent = ExpectedCharge(2026, 4, 'KALTMIETE', D('100.00'), due_date=date(2026, 4, 3))
    payments = [booked('100.00', date(2026, 2, 1), direction='IN', payment_type='KALTMIETE'),
                booked('100.00', date(2026, 5, 15), payment_type='KALTMIETE')]
    result = select_dunning_period(dunning_account([rent], payments, as_of=reference, set_off_surplus=True), period)
    assert shown(overdue_of(result, reference)) == [(2026, 4, 'KALTMIETE', D('100.00'), date(2026, 4, 3))]


# --- selection after allocation (#1439, round 2) ----------------------------------------------------------------------


def rent_ledger(months, rent, shortfalls, payment_type="KALTMIETE"):
    charges = []
    payments = []
    for year, month in months:
        due = date(year, month, 3)
        charges.append(ExpectedCharge(year, month, payment_type, D(rent), due_date=due))
        paid = D(rent) - D(shortfalls.get((year, month), 0))
        if paid:
            payments.append(booked(paid, due, direction="IN", year=year, month=month, payment_type=payment_type))
    return charges, payments


def lease_notice(charges, payments, reference, period):
    result = select_dunning_period(dunning_account(charges, payments, as_of=reference, set_off_surplus=True), period)
    return overdue_of(result, reference)


def claim(amount, due, *, assigned=False, payment_type="KALTMIETE"):
    return (due.year if assigned else None, due.month if assigned else None, payment_type, D(amount), due)


def test_a_cross_year_notice_and_its_three_periods_demand_the_same_claims():
    charges, payments = rent_ledger([(y, m) for y in (2025, 2026) for m in range(1, 13)],
                                    500, {(2026, 6): 500})
    payments += [booked("20", date(2025, 7, 31), payment_type="KALTMIETE"),
                 booked("50", date(2026, 5, 25), payment_type="KALTMIETE"),
                 booked("20", date(2026, 12, 12), direction="IN", payment_type="KALTMIETE")]
    reference = date(2027, 1, 15)
    periods = [(date(2025, 1, 1), date(2026, 12, 31)), (date(2025, 1, 1), date(2025, 12, 31)),
               (date(2026, 1, 1), date(2026, 6, 30)), (date(2026, 7, 1), date(2026, 12, 31))]
    # Ledger A: the 20 receipt clears July 2025 first. May still owes 50 and June 500.
    expected = [claim("50", date(2026, 5, 25)), claim("500", date(2026, 6, 3), assigned=True)]
    assert [shown(lease_notice(charges, payments, reference, period)) for period in periods] == [expected, [], expected, []]


def test_a_refund_repaid_in_the_second_half_is_already_settled_in_the_first_half_notice():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 10)], 500, {(2026, 9): 50})
    payments += [booked("50", date(2026, 2, 1), payment_type="KALTMIETE"),
                 booked("50", date(2026, 8, 10), direction="IN", payment_type="KALTMIETE")]
    reference = date(2026, 9, 15)
    periods = [(date(2026, 1, 1), date(2026, 12, 31)), (date(2026, 1, 1), date(2026, 6, 30)),
               (date(2026, 7, 1), date(2026, 12, 31))]
    # Ledger B: February 50 is repaid in August, leaving only September 50.
    expected = [claim("50", date(2026, 9, 3), assigned=True)]
    assert [shown(lease_notice(charges, payments, reference, period)) for period in periods] == [expected, [], expected]


def test_annual_setoff_uses_only_the_net_yearless_credit_before_the_period_selects_claims():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 10)], 40, {(2026, 4): 40})
    payments += [booked("50", date(2026, 2, 1), direction="IN", payment_type="KALTMIETE"),
                 booked("30", date(2026, 5, 15), payment_type="KALTMIETE")]
    reference = date(2026, 9, 15)
    periods = [(date(2026, 4, 1), date(2026, 4, 30)), (date(2026, 5, 1), date(2026, 5, 31)),
               (date(2026, 4, 1), date(2026, 12, 31)), (date(2026, 1, 1), date(2026, 12, 31))]
    # Ledger C: 50 - 30 leaves 20 surplus for April (40), so April owes 20.
    expected = [claim("20", date(2026, 4, 3), assigned=True)]
    assert [shown(lease_notice(charges, payments, reference, period)) for period in periods] == [expected, [], expected, expected]


def test_a_lease_refund_is_repaid_whichever_scopes_account_received_the_money():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 5)], 500, {})
    refund = booked("50", date(2026, 3, 10), payment_type="KALTMIETE")
    receipt = booked("50", date(2026, 3, 20), direction="IN", payment_type="KALTMIETE")
    reference, period = date(2026, 4, 15), (date(2026, 1, 1), date(2026, 4, 15))
    # Ledger D: both scopes count for this lease; 50 - 50 = 0.
    assert [shown(lease_notice(charges, payments + pair, reference, period)) for pair in (
        [refund, replace(receipt, other_scope=True)], [replace(refund, other_scope=True), receipt])] == [[], []]


@pytest.mark.parametrize("refund_date", [DECEMBER_REFUND, date(2027, 1, 2)])
def test_yearless_repayment_precedes_annual_setoff_of_assigned_overpayments(refund_date):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, m) for m in range(1, 10)],
                                    500, {(2027, 3): 60, (2027, 7): -60})
    payments += [booked("50", refund_date, payment_type="KALTMIETE"),
                 booked("23", date(2027, 2, 20), direction="IN", payment_type="KALTMIETE")]
    reference = date(2027, 9, 15)
    period = (date(2026, 1, 1), reference)
    # March's 60 shortfall is fully paid by July's 60 surplus (#806).
    # All rent is settled; the refund alone remains 50 - 23 = 27 regardless of its year.
    result = dunning_account(charges, payments, as_of=reference, set_off_surplus=True)
    by_month = {(item.period_year, item.period_month): item.open_amount for item in result.open_items if item.period_year}
    assert (by_month[2027, 3], by_month[2027, 7],
            shown(lease_notice(charges, payments, reference, period))) == (D(0), D(0), [claim("27", refund_date)])
    ledger = account_statement(charges, payments, as_of=reference, set_off_surplus=True)
    assert total(lease_notice(charges, payments, reference, period)) == ledger.due_balance == D(27)


def test_same_day_receipt_and_refund_net_to_zero_before_settling_older_refunds():
    new_day = date(2027, 2, 20)
    payments = [booked("50", DECEMBER_REFUND, payment_type="KALTMIETE"),
                booked("30", new_day, payment_type="KALTMIETE"),
                booked("30", new_day, direction="IN", payment_type="KALTMIETE")]
    # Step 2 nets the newer day to zero, so December still owes all 50.
    assert shown(lease_notice([], payments, LAST_DAY, (date(2026, 1, 1), LAST_DAY))) == [
        claim("50", DECEMBER_REFUND)]


def test_a_partial_yearless_repayment_after_reference_does_not_extend_interest():
    reference = date(2027, 1, 10)
    payments = [booked("50", DECEMBER_REFUND, payment_type="KALTMIETE"),
                booked("20", date(2027, 1, 12), direction="IN", payment_type="KALTMIETE")]
    result = dunning_account([], payments, as_of=reference, set_off_surplus=True, include_payment_dates=True)
    notice = assemble_dunning(overdue_of(result, reference), 0, reference,
                              rate_periods=((date(2026, 7, 1), D("2.00")), (date(2027, 1, 1), D("2.00"))))
    # The principal is 30 now; interest through 10 January is 21 days on 50, or 0.20 EUR.
    assert (notice.principal_amount, notice.interest_amount) == (D("30.00"), D("0.20"))


# --- allocation rule, review ledgers and owner decisions (#1439) ---------------------------------------

GOLDEN_RATES = tuple((date(year, month, 1), D("1.27")) for year in range(2024, 2030) for month in (1, 7))
RENT = "KALTMIETE"
ADVANCE = "NK_VORAUSZAHLUNG"


def yearless(amount, day, payment_type=RENT):
    return booked(abs(D(amount)), day, direction="IN" if D(amount) > 0 else "OUT", payment_type=payment_type)


def notice_rows(items, reference):
    notice = assemble_dunning(items, 0, reference, rate_periods=GOLDEN_RATES)
    if notice is None:
        return Counter(), D(0), D(0)
    rows = Counter((row["period_year"] or None, row["period_month"], row["payment_type"], D(row["principal"]),
                    date.fromisoformat(row["due_date"]), D(row["interest"]))
                   for row in notice.interest_snapshot["items"])
    return rows, notice.principal_amount, notice.interest_amount


def check_golden(charges, payments, reference, expected=(), *, period=None, set_off=True):
    allocated = dunning_account(charges, payments, as_of=reference, set_off_surplus=set_off,
                                include_payment_dates=True)
    if period is not None:
        allocated = select_dunning_period(allocated, period)
    expected_rows = Counter((*claim(amount, due, assigned=assigned, payment_type=ptype), D(interest))
                            for amount, interest, due, assigned, ptype in expected)
    overdue = overdue_of(allocated, reference)
    assert Counter(shown(overdue)) == Counter(row[:-1] for row in expected_rows)
    assert notice_rows(overdue, reference) == (
        expected_rows, sum(D(row[0]) for row in expected), sum(D(row[1]) for row in expected))


@pytest.mark.parametrize("receipt,reference", [
    (date(2027, 1, 5), date(2027, 1, 15)),
    (date(2027, 1, 20), date(2027, 1, 22)),
], ids=["receipt-before-refund", "receipt-after-refund"])
def test_december_rent_stays_paid_when_the_january_refund_has_its_own_receipt(receipt, reference):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, 1)], 500, {(2026, 12): 500})
    payments += [yearless(500, date(2026, 12, 28)), yearless(100, receipt), yearless(-100, date(2027, 1, 10))]
    # December's 500 is needed for rent; the January 100 settles January's refund in either date order.
    check_golden(charges, payments, reference)


@pytest.mark.parametrize("repaid", [True, False], ids=["repaid", "unrepaid"])
def test_may_2024_rent_stays_paid_when_a_refund_occurs_in_december_2026(repaid):
    charges, payments = rent_ledger([(y, m) for y in (2024, 2025, 2026) for m in range(1, 13)] + [(2027, 1)],
                                    500, {(2024, 5): 500})
    payments += [yearless(500, date(2024, 5, 3)), yearless(-50, DECEMBER_REFUND)]
    if repaid:
        payments.append(yearless(50, date(2027, 1, 5)))
    # May's receipt is reserved. Without repayment, the remaining refund accrues 21 days at 6.27% on 50 = 0.18.
    expected = () if repaid else [("50.00", "0.18", DECEMBER_REFUND, False, RENT)]
    check_golden(charges, payments, date(2027, 1, 10), expected)


def test_february_rent_stays_paid_when_a_december_refund_is_repaid_in_january():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, 1)], 500, {(2026, 2): 500})
    payments += [yearless(500, date(2026, 2, 3)), yearless(-50, DECEMBER_REFUND), yearless(50, date(2027, 1, 5))]
    # The receipt after the refund repays it before the earlier needed receipt can be taken.
    check_golden(charges, payments, date(2027, 1, 10))


def test_june_refund_reopens_january_rent_using_the_latest_receipt_first():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 8)], 500, {(2026, 1): 500})
    payments += [yearless(400, date(2026, 1, 10)), yearless(100, date(2026, 6, 10)),
                 yearless(-100, date(2026, 6, 20))]
    # June's receipt is taken, leaving January's 400 paid on 10 January. Interest is 6 days on 500 and
    # 187 days on 100 through 15 July at 6.27%, rounded to 3.73.
    check_golden(charges, payments, date(2026, 7, 15), [("100.00", "3.73", date(2026, 1, 3), True, RENT)])


def test_december_refund_takes_january_receipt_before_january_unpaid_rent():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, 1)], 500, {(2027, 1): 500})
    payments += [yearless(-50, DECEMBER_REFUND), yearless(50, date(2027, 1, 5))]
    # January's 50 repays the older refund, leaving January rent wholly unpaid: 7 days at 6.27% gives 0.60.
    check_golden(charges, payments, date(2027, 1, 10), [("500.00", "0.60", date(2027, 1, 3), True, RENT)])


@pytest.mark.parametrize("refund,interest", [(DECEMBER_REFUND, "1.49"), (JANUARY_REFUND, "1.38")],
                         ids=["december-refund", "january-refund"])
def test_assigned_july_surplus_covers_march_while_february_receipt_reduces_refund(refund, interest):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, m) for m in range(1, 10)],
                                    500, {(2027, 3): 60, (2027, 7): -60})
    payments += [yearless(-50, refund), yearless(23, date(2027, 2, 20))]
    # July's assigned surplus 60 covers March's 60. Refund interest: 50 until 19 February (61 or 48 days),
    # then 27 for 208 days through 15 September at 6.27%.
    check_golden(charges, payments, date(2027, 9, 15), [("27.00", interest, refund, False, RENT)])


@pytest.mark.parametrize("refund", [False, True], ids=["june-rent", "june-refund"])
def test_a_payment_after_reference_already_settles_june_debt(refund):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 7)], 500, {} if refund else {(2026, 6): 500})
    if refund:
        payments += [yearless(-40, date(2026, 6, 1)), yearless(40, date(2026, 6, 20))]
    else:
        payments.append(yearless(500, date(2026, 6, 20)))
    # All booked payments count even when dated after 15 June (second owner decision).
    check_golden(charges, payments, date(2026, 6, 15))


def test_june_rent_and_may_refund_remain_after_december_receipt_repaid_the_previous_year_refund():
    charges, payments = rent_ledger([(y, m) for y in (2025, 2026) for m in range(1, 13)] + [(2027, 1)],
                                    500, {(2026, 6): 500})
    payments += [yearless(-20, date(2025, 7, 31)), yearless(-50, date(2026, 5, 25)), yearless(20, date(2026, 12, 12))]
    # The 20 receipt clears July 2025; May's 50 and June's 500 accrue respectively 235 and 226 days at 6.27%.
    expected = [("50.00", "2.02", date(2026, 5, 25), False, RENT), ("500.00", "19.41", date(2026, 6, 3), True, RENT)]
    reference = date(2027, 1, 15)
    check_golden(charges, payments, reference, expected)
    check_golden(charges, payments, reference, period=(date(2025, 1, 1), date(2025, 12, 31)))
    check_golden(charges, payments, reference, expected, period=(date(2026, 1, 1), date(2026, 6, 30)))
    check_golden(charges, payments, reference, period=(date(2026, 7, 1), date(2026, 12, 31)))


def test_february_refund_repaid_in_august_is_absent_from_the_first_half_notice():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 9)], 500, {})
    payments += [yearless(-80, date(2026, 2, 1)), yearless(80, date(2026, 8, 10))]
    # The period selects the claims after allocation, so the August receipt extinguishes February's refund.
    check_golden(charges, payments, date(2026, 8, 20), period=(date(2026, 1, 1), date(2026, 6, 30)))


def test_refund_repaid_in_another_scope_is_absent_from_the_lease_notice():
    charges, payments = rent_ledger([(2026, m) for m in range(1, 9)], 500, {})
    payments += [yearless(-50, date(2026, 3, 10)), replace(yearless(50, date(2026, 3, 20)), other_scope=True)]
    # Both scope accounts belong to the same lease (#803), so the refund has been repaid.
    check_golden(charges, payments, date(2026, 8, 20))


@pytest.mark.parametrize("amount,receipt,period", [
    (50, date(2027, 1, 5), (date(2026, 1, 1), date(2026, 12, 31))),
    (60, date(2027, 1, 12), None),
], ids=["plan-period", "repayment-after-reference"])
def test_hausgeld_refund_repaid_in_january_is_absent_from_the_unit_notice(amount, receipt, period):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, 1)], 300, {}, HAUSGELD)
    payments += [yearless(-amount, DECEMBER_REFUND, HAUSGELD), yearless(amount, receipt, HAUSGELD)]
    # The unit has no set-off, and the January receipt settles December's refund even after the reference.
    check_golden(charges, payments, date(2027, 1, 10), period=period, set_off=False)


@pytest.mark.parametrize("january_yearless", [False, True], ids=["january-assigned", "january-yearless"])
def test_unused_december_credit_settles_january_refund_even_when_january_rent_needs_its_receipt(january_yearless):
    charges, payments = rent_ledger([(2026, m) for m in range(1, 13)] + [(2027, 1)], 500,
                                    {(2027, 1): 500} if january_yearless else {})
    payments += [yearless(100, date(2026, 12, 28)), yearless(-100, date(2027, 1, 10))]
    if january_yearless:
        payments.append(yearless(500, date(2027, 1, 3)))
    # Fourth owner decision: unused December credit pays January's refund; January's needed rent stays paid.
    check_golden(charges, payments, date(2027, 1, 15))


def test_march_rent_accrues_interest_only_on_its_real_shortfall():
    charges, payments = rent_ledger([(2026, 3)], 500, {(2026, 3): 500})
    payments += [yearless(400, date(2026, 3, 3)), yearless(-100, date(2026, 5, 15)), yearless(100, date(2026, 8, 15))]
    # Fifth owner decision: August repays May's refund, leaving the March 400 in place. Interest on 100 for
    # 212 days (4 March through 1 October) at 6.27% is 3.64.
    check_golden(charges, payments, date(2026, 10, 1), [("100.00", "3.64", date(2026, 3, 3), True, RENT)])


# --- property tests: independent conservation and closed-form bounds ---------------------------------


def random_day(rng, start, end):
    return start + timedelta(days=rng.randint(0, (end - start).days))


def generated_ledger(rng, *, set_off, refunds, within_year, two_types):
    first_year = rng.choice([2024, 2025])
    last_year = first_year + rng.choice([0, 1, 1, 2])
    first_month = rng.choice([1, 1, 1, 3, 7]) if last_year > first_year else 1
    due_day = rng.choice([1, 3, 3, 5])
    reference = random_day(rng, date(last_year, 1, 15), date(last_year, 12, 28))
    start, end = date(first_year, first_month, 1), date(last_year, 12, 31)
    types = (RENT, ADVANCE) if two_types else (RENT,) if set_off else (HAUSGELD,)
    charges, payments = [], []
    for ptype in types:
        amount = D(rng.choice([80, 120]) if ptype == ADVANCE else rng.choice([300, 450, 500, 720]))
        for year in range(first_year, last_year + 1):
            for month in range(first_month if year == first_year else 1, 13):
                due = date(year, month, due_day)
                charges.append(ExpectedCharge(year, month, ptype, amount, due_date=due))
                sample = rng.random()
                valued = min(max(due + timedelta(days=rng.randint(-2, 5)), start), end)
                # Exact, unpaid, underpaid, overpaid, late or split; even future-dated bookings count.
                if sample < 0.55:
                    receipts = [(amount, valued)]
                elif sample < 0.65:
                    receipts = []
                elif sample < 0.75:
                    receipts = [(max(10, amount - rng.choice([10, 50, 100, int(amount) // 2])), valued)]
                elif sample < 0.85:
                    receipts = [(amount + rng.choice([10, 50, 100, 200]), valued)]
                elif sample < 0.95:
                    receipts = [(amount, min(due + timedelta(days=rng.randint(10, 60)), end))]
                else:
                    receipts = [(amount / 2, valued), (amount / 2, min(valued + timedelta(days=rng.randint(1, 40)), end))]
                payments.extend(booked(paid, day, direction="IN", year=year, month=month, payment_type=ptype)
                                for paid, day in receipts)
        days = []
        for _ in range(rng.choice([0, 1, 1, 2, 3, 4])):
            day = random_day(rng, start, end)
            days.append(day)
            payments.append(yearless(rng.choice([50, 100, 200, 500, int(amount), rng.randint(1, 60) * 10]), day, ptype))
        if refunds:
            for _ in range(rng.choice([1, 1, 2, 3] if within_year else [0, 1, 1, 2, 3])):
                paid = rng.choice([20, 50, 100, 200, rng.randint(1, 30) * 10])
                day = rng.choice(days) if days and rng.random() < 0.25 else random_day(rng, start, end - timedelta(days=1))
                if (day.month, day.day) == (12, 31):
                    day -= timedelta(days=1)
                payments.append(yearless(-paid, day, ptype))
                if within_year:
                    back = random_day(rng, day + timedelta(days=1), date(day.year, 12, 31))
                    payments.append(yearless(paid + rng.choice([0, 0, 10, 100]), back, ptype))
    return charges, payments, reference


def debt_bounds(charges, payments, reference, set_off):
    """Independent arithmetic over the raw inputs: net days and sums, never the order of allocation."""
    assigned, days = Counter(), Counter()
    for payment in payments:
        signed = payment.amount if payment.direction == "IN" else -payment.amount
        if payment.period_year is None:
            days[payment.payment_type, payment.value_date] += signed
        else:
            assigned[payment.period_year, payment.period_month, payment.payment_type] += signed
    deficits, surpluses = Counter(), Counter()
    for charge in charges:
        key = (charge.period_year, charge.payment_type)
        net = charge.amount - assigned[charge.period_year, charge.period_month, charge.payment_type]
        if net > 0 and charge.due_date <= reference:
            deficits[key] += net
        elif net < 0 and set_off:
            surpluses[key] -= net
    receipts, refunds = Counter(), Counter()
    for (ptype, day), net in days.items():
        (receipts if net > 0 else refunds)[day.year, ptype] += abs(net)
    base = sum(deficits.values()) - sum(surpluses.values()) + sum(refunds.values()) - sum(receipts.values())
    lower = upper = D(0)
    for ptype in {charge.payment_type for charge in charges}:
        keys = {key for key in deficits.keys() | surpluses.keys() | receipts.keys() | refunds.keys() if key[1] == ptype}
        need = {key: max(0, deficits[key] - surpluses[key]) if set_off else 0 for key in keys}
        if not set_off:
            # Unit claims cannot be paid by money assigned to a different position or no position at all.
            assigned_debt = sum(deficits[key] for key in keys)
            lower += assigned_debt
            upper += assigned_debt
        # Main nets refunds and receipts separately each year, and only the net credit can pay rent.
        upper += sum(max(0, refunds[key] - receipts[key]) + max(0, need[key] - max(0, receipts[key] - refunds[key]))
                     for key in keys)
        # Maximal coverage allows every receipt to pay refunds, and rent only its own year's receipts.
        lower += max(sum(need[key] + refunds[key] - receipts[key] for key in keys),
                     sum(max(0, need[key] - receipts[key]) for key in keys))
    return base, lower, upper


def assert_debt_conserved(items, charges, payments, reference, set_off):
    # The conservation identity uses all refunds (including future ones) and every assigned due item,
    # including those due today. Only the notice below filters these down to overdue items.
    claims = [item for item in items if item.open_amount > 0 and (item.period_year is None or item.due_date <= reference)]
    debt = sum(item.open_amount for item in claims)
    unused = D(0)
    for item in items:
        if item.open_amount >= 0 or (not set_off and item.period_year is not None):
            continue
        unused -= item.open_amount
        if item.period_year is None:
            # A yearless receipt may pay a refund of any year. No eligible claim may remain beside it.
            assert not any(c.period_year is None and c.payment_type == item.payment_type for c in claims)
            years = {day.year for day, delta in item.payment_changes if delta > 0}
            assert sum(delta for _, delta in item.payment_changes) == -item.open_amount
        else:
            years = {item.period_year}
        if set_off:
            assert not any(c.period_year in years and c.payment_type == item.payment_type for c in claims)
    base, lower, upper = debt_bounds(charges, payments, reference, set_off)
    assert debt == base + unused
    assert lower <= debt <= upper


@pytest.mark.parametrize("seed", range(1439, 2039))
def test_notice_partitions_preserve_every_claim_interest_and_the_ledger_debt(seed):
    rng = random.Random(seed)
    set_off = seed % 5 != 0
    refunds = seed % 3 != 0
    charges, payments, reference = generated_ledger(rng, set_off=set_off, refunds=refunds,
                                                     within_year=seed % 4 == 0, two_types=set_off and seed % 2 == 0)
    allocated = dunning_account(charges, payments, as_of=reference, set_off_surplus=set_off, include_payment_dates=True)
    assert_debt_conserved(allocated.open_items, charges, payments, reference, set_off)
    whole = notice_rows(overdue_of(allocated, reference), reference)
    if not any(payment.direction == "OUT" for payment in payments):
        # The unchanged refund-free statement is the reference for main's exact item and interest results.
        ordinary = account_statement(charges, payments, as_of=reference, set_off_surplus=set_off, include_payment_dates=True)
        assert whole == notice_rows(overdue_of(ordinary, reference), reference)

    first_year, last_year = charges[0].period_year, reference.year
    first, last = date(first_year, 1, 1), date(last_year, 12, 31)
    years = range(first_year, last_year + 1)
    cuts = [first, *sorted(first + timedelta(days=offset) for offset in rng.sample(range(1, (last-first).days), 8)),
            last + timedelta(days=1)]
    partitions = [list(zip(cuts, (day - timedelta(days=1) for day in cuts[1:]))),
                  [(date(y, 1, 1), date(y, 12, 31)) for y in years],
                  [(start, end) for y in years for start, end in [(date(y, 1, 1), date(y, 6, 30)),
                                                                (date(y, 7, 1), date(y, 12, 31))]]]
    for periods in partitions:
        rows, principal, interest = Counter(), D(0), D(0)
        for start, end in periods:
            items = overdue_of(select_dunning_period(allocated, (start, end)), reference)
            assert all(start <= item.due_date <= end for item in items)
            part_rows, part_principal, part_interest = notice_rows(items, reference)
            rows.update(part_rows)
            principal += part_principal
            interest += part_interest
        assert (rows, principal, interest) == whole
