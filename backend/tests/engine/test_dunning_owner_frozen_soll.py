"""An owner draft keeps its Soll and has its paid amounts read again when it is issued (#1065).

An owner draft stores no plan or levy ids that could derive its Soll once more (a draft in an Abrechnungskreis
keeps them in its scope context, one without keeps only its period), so the Soll of every item stays the one the draft froze (`frozen_soll_charges`) and
only the paid amount is read again; the Soll of a special levy is read from the owner's live allocations instead,
because one month holds several levies and the money of that month goes to the levy due first. The open principal
of every frozen item is then compared with `open_principal_by_item` of the account as it is. Expected values are
written by hand from the rule: open = Soll - Ist, a Storno and a reversed booking count nothing, a refund (OUT)
counts negative, a position without a Soll is made by its payments alone.
"""
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import example, given, strategies as st

from app.engine import dunning
from app.engine.mietkonto import (
    ExpectedCharge, PaymentInput, account_statement, special_levy_expected_charges,
)
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import unit_account

pytestmark = pytest.mark.no_db

D = Decimal
OWNER = uuid.UUID("00000000-0000-4000-8000-000000000001")
REFERENCE = date(2026, 6, 30)


def hausgeld(month, amount="400.00"):
    """The Hausgeld Soll of a month, due on the 3rd (the plan's due day)."""
    return ExpectedCharge(period_year=2026, period_month=month, payment_type="HAUSGELD_VORSCHUSS", amount=D(amount),
                          owner_profile_id=OWNER, due_date=date(2026, month, 3))


def levies(*rows):
    """The owner's counting allocations as the levy charges of the account: (due date, share) rows."""
    return special_levy_expected_charges(list(rows), OWNER, date(2026, 1, 1), date(2026, 12, 31))


def paid(amount, month, *, payment_type="HAUSGELD_VORSCHUSS", direction="IN", reversed_=False, reversal=False):
    return PaymentInput(payment_id=None, payment_type=payment_type, direction=direction, amount=D(amount),
                        period_year=2026, period_month=month, owner_profile_id=OWNER, is_reversed=reversed_,
                        is_reversal=reversal)


def draft_of(charges, payments):
    """The overdue items an owner draft froze: what `create_dunning_for_unit` reads, as of the end of June."""
    statement = account_statement(charges, payments)
    return dunning.find_overdue_items(list(statement.open_items), REFERENCE)


def principals_at_issue(items, payments, levy_charges=()):
    """What the issue reads: the frozen Soll of the items, the live levy Soll and the payments of now."""
    charges = dunning.frozen_soll_charges(items, OWNER) + list(levy_charges)
    return dunning.open_principal_by_item(account_statement(charges, payments).open_items)


# --- the Soll the draft keeps -------------------------------------------------------------------------------------

def test_a_hausgeld_item_keeps_the_soll_and_the_due_date_the_draft_froze():
    items = draft_of([hausgeld(3), hausgeld(4, "450.00")], [])
    charges = dunning.frozen_soll_charges(items, OWNER)
    assert [(c.period_year, c.period_month, c.payment_type, c.amount, c.due_date, c.owner_profile_id) for c in charges] == [
        (2026, 3, "HAUSGELD_VORSCHUSS", D("400.00"), date(2026, 3, 3), OWNER),
        (2026, 4, "HAUSGELD_VORSCHUSS", D("450.00"), date(2026, 4, 3), OWNER)]


def test_an_item_that_is_told_apart_by_its_due_date_is_no_frozen_charge_because_its_soll_is_read_live():
    items = draft_of([hausgeld(6), *levies((date(2026, 6, 5), D("3000.00")), (date(2026, 6, 25), D("3000.00")))], [])
    assert [item.payment_type for item in items] == ["HAUSGELD_VORSCHUSS", "SONDERZAHLUNG", "SONDERZAHLUNG"]
    assert [(c.payment_type, c.amount) for c in dunning.frozen_soll_charges(items, OWNER)] == [
        ("HAUSGELD_VORSCHUSS", D("400.00"))]


def test_a_refund_without_a_claim_has_no_soll_and_is_made_by_its_payment_alone():
    refund = paid("100.00", 3, payment_type="NACHZAHLUNG", direction="OUT")
    items = draft_of([], [refund])
    assert [(item.soll, item.ist, item.open_amount) for item in items] == [(D("0.00"), D("-100.00"), D("100.00"))]
    assert dunning.frozen_soll_charges(items, OWNER) == []
    now = principals_at_issue(items, [refund])
    assert now[dunning.item_identity(items[0])] == D("100.00")


def unit_dunning_items(charges, payments):
    account = unit_account(charges, payments, [OwnerPeriodInput(uuid.UUID(int=1), OWNER, date(2026, 1, 1), None, None)],
                           as_of=date(2026, 10, 1), period=(date(2026, 1, 1), date(2026, 9, 30)), for_dunning=True)
    return [entry.item for entry in account.items]


@given(months=st.lists(st.tuples(st.sampled_from([0, 300, 400, 500]), st.integers(0, 650)), min_size=12, max_size=12),
       refunds=st.tuples(st.integers(1, 300), st.integers(1, 300)), repayment=st.integers(0, 100))
@example(months=[(400, 400), (400, 400), (400, 450)] + [(400, 400)] * 8 + [(400, 0)], refunds=(100, 25), repayment=0)
def test_unchanged_unit_ledger_keeps_every_drafted_principal(months, refunds, repayment):
    charges = [hausgeld(month, str(soll)) for month, (soll, _) in enumerate(months, 1) if soll]
    payments = [replace(paid(str(amount), month), value_date=date(2026, month, 10))
                for month, (_, amount) in enumerate(months, 1) if amount]
    payments += [replace(paid(str(amount), None, direction='OUT'), period_year=None, value_date=date(2026, month, 15))
                 for month, amount in zip((5, 7), refunds)]
    if repayment:
        payments.append(replace(paid(str(repayment), None), period_year=None, value_date=date(2026, 10, 5)))
    items = dunning.find_overdue_items(unit_dunning_items(charges, payments), date(2026, 10, 1))
    recheck_charges = dunning.overlay_frozen_charges(charges, dunning.frozen_soll_charges(items, OWNER))
    now = dunning.open_principal_by_item(unit_dunning_items(recheck_charges, payments))
    assert [now[dunning.item_identity(item)] for item in items] == [item.open_amount for item in items]


def test_frozen_charge_overrides_its_month_and_other_months_keep_the_live_soll():
    live = [hausgeld(3, '450.00'), hausgeld(4, '400.00')]
    frozen = [replace(hausgeld(3), due_date=date(2026, 3, 5))]
    assert dunning.overlay_frozen_charges(live, frozen) == [live[1], frozen[0]]


def test_a_nonitem_charge_change_alters_the_refund_surplus_at_recheck():
    charges = [hausgeld(3), hausgeld(9)]
    payments = [replace(paid('450.00', 3), value_date=date(2026, 3, 10)),
                replace(paid('100.00', None, direction='OUT'), period_year=None, value_date=date(2026, 5, 15)),
                replace(paid('900.00', 8), value_date=date(2026, 8, 10))]  # no August Soll: no refund surplus
    items = dunning.find_overdue_items(unit_dunning_items(charges, payments), date(2026, 10, 1))
    assert [item.open_amount for item in items] == [D('50.00'), D('400.00')]
    live = [hausgeld(3, '425.00'), hausgeld(9)]
    recheck_charges = dunning.overlay_frozen_charges(live, dunning.frozen_soll_charges(items, OWNER))
    now = dunning.open_principal_by_item(unit_dunning_items(recheck_charges, payments))
    assert [now[dunning.item_identity(item)] for item in items] == [D('75.00'), D('400.00')]


# --- the Hausgeld of a month: the paid amount is read again ---------------------------------------------------------

IN_100 = ("IN", "100.00")
# name: (payments at the draft, payments at the issue, open principal of March at the draft, at the issue).
# A row is (direction, amount) or, for a booking that was reversed, (direction, amount, "reversed") with its
# Storno (direction, amount, "reversal"). The Soll of March is 400.00 throughout.
EVENT_ORDER = {
    "nothing happens": ([], [], "400.00", "400.00"),
    "nothing happens to a part paid item": ([IN_100], [IN_100], "300.00", "300.00"),
    "a payment settles it in full": ([], [("IN", "400.00")], "400.00", "0.00"),
    "a payment settles it in part": ([], [IN_100], "400.00", "300.00"),
    "a second part payment": ([IN_100], [IN_100, ("IN", "150.00")], "300.00", "150.00"),
    "an overpayment leaves a credit": ([], [("IN", "450.00")], "400.00", "-50.00"),
    "a refund makes it larger": ([IN_100], [IN_100, ("OUT", "40.00")], "300.00", "340.00"),
    "a payment is booked and reversed": ([], [("IN", "400.00", "reversed"), ("OUT", "400.00", "reversal")],
                                         "400.00", "400.00"),
    "a payment and its Storno, then a second pair": ([], [
        ("IN", "400.00", "reversed"), ("OUT", "400.00", "reversal"),
        ("IN", "250.00", "reversed"), ("OUT", "250.00", "reversal")], "400.00", "400.00"),
    "the payment of the draft is reversed afterwards": ([IN_100], [
        ("IN", "100.00", "reversed"), ("OUT", "100.00", "reversal")], "300.00", "400.00"),
    "the payment of the draft is reversed and booked again": ([IN_100], [
        ("IN", "100.00", "reversed"), ("OUT", "100.00", "reversal"), IN_100], "300.00", "300.00"),
    "the payment of the draft is reversed and paid in full": ([IN_100], [
        ("IN", "100.00", "reversed"), ("OUT", "100.00", "reversal"), ("IN", "400.00")], "300.00", "0.00"),
}


def march_rows(rows):
    return [paid(amount, 3, direction=direction, reversed_=(rest == ("reversed",)), reversal=(rest == ("reversal",)))
            for direction, amount, *rest in rows]


@pytest.mark.parametrize("name", EVENT_ORDER)
def test_the_open_principal_of_a_frozen_hausgeld_item_follows_the_payments_after_its_draft(name):
    at_draft, at_issue, drafted, expected = EVENT_ORDER[name]
    (item,) = draft_of([hausgeld(3)], march_rows(at_draft))
    assert item.open_amount == D(drafted)
    now = principals_at_issue([item], march_rows(at_issue))[dunning.item_identity(item)]
    assert now == D(expected)
    # The issue refuses on any difference of the two figures, and only on a difference.
    assert (now == item.open_amount) == (D(expected) == D(drafted))


def test_a_payment_of_another_month_another_year_or_another_type_changes_nothing():
    (item,) = draft_of([hausgeld(3)], [])
    others = [
        paid("400.00", 4),  # April's Hausgeld
        paid("400.00", 3, payment_type="RUECKLAGENANTEIL"),  # another type
        PaymentInput(payment_id=None, payment_type="HAUSGELD_VORSCHUSS", direction="IN", amount=D("400.00"),
                     period_year=2025, period_month=3, owner_profile_id=OWNER),  # March of another year
    ]
    assert principals_at_issue([item], others)[dunning.item_identity(item)] == D("400.00")


def test_a_payment_that_is_not_booked_counts_nothing():
    (item,) = draft_of([hausgeld(3)], [])
    unbooked = PaymentInput(payment_id=None, payment_type="HAUSGELD_VORSCHUSS", direction="IN", amount=D("400.00"),
                            period_year=2026, period_month=3, owner_profile_id=OWNER, is_booked=False)
    assert principals_at_issue([item], [unbooked])[dunning.item_identity(item)] == D("400.00")


def test_a_refund_without_a_claim_follows_the_payments_of_its_key_and_is_gone_when_they_are():
    refund = paid("100.00", 3, payment_type="NACHZAHLUNG", direction="OUT")
    (item,) = draft_of([], [refund])
    key = dunning.item_identity(item)
    # Paid back 100.00 and now 30.00 of it paid in again: 70.00 are claimed.
    assert principals_at_issue([item], [refund, paid("30.00", 3, payment_type="NACHZAHLUNG")])[key] == D("70.00")
    # The refund was reversed: nothing is booked under the key, the position does not exist (never a zero).
    storno = [paid("100.00", 3, payment_type="NACHZAHLUNG", direction="OUT", reversed_=True),
              paid("100.00", 3, payment_type="NACHZAHLUNG", direction="IN", reversal=True)]
    assert key not in principals_at_issue([item], storno)


# --- several levies in one month: the money of the month goes to the levy due first ------------------------------------

FIRST, SECOND = date(2026, 6, 5), date(2026, 6, 25)
TWO_LEVIES = ((FIRST, D("3000.00")), (SECOND, D("3000.00")))


def levy_paid(amount, *, direction="IN", reversed_=False, reversal=False):
    return paid(amount, 6, payment_type="SONDERZAHLUNG", direction=direction, reversed_=reversed_, reversal=reversal)


@pytest.mark.parametrize("payments,first,second", [
    ([], "3000.00", "3000.00"),
    ([("IN", "1000.00")], "2000.00", "3000.00"),
    ([("IN", "3000.00")], "0.00", "3000.00"),
    ([("IN", "4000.00")], "0.00", "2000.00"),
    ([("IN", "6000.00")], "0.00", "0.00"),
    # What is paid beyond both levies stays on the one due last, as a credit.
    ([("IN", "7000.00")], "0.00", "-1000.00"),
    ([("IN", "4000.00"), ("OUT", "1500.00")], "500.00", "3000.00"),
    ([("IN", "3000.00", "reversed"), ("OUT", "3000.00", "reversal")], "3000.00", "3000.00"),
])
def test_the_money_of_a_month_goes_to_the_levy_due_first_when_the_account_is_read_again(payments, first, second):
    draft = draft_of(levies(*TWO_LEVIES), [])
    assert [(item.due_date, item.open_amount) for item in draft] == [(FIRST, D("3000.00")), (SECOND, D("3000.00"))]
    rows = [levy_paid(amount, direction=direction, reversed_=(rest == ("reversed",)), reversal=(rest == ("reversal",)))
            for direction, amount, *rest in payments]
    now = principals_at_issue(draft, rows, levies(*TWO_LEVIES))
    assert [now[dunning.item_identity(item)] for item in draft] == [D(first), D(second)]


def test_a_draft_of_the_second_levy_only_does_not_see_the_first_levys_share_of_the_money():
    # 3000.00 were paid at the draft: the levy due first is settled and is no item, the second is demanded in full.
    draft = draft_of(levies(*TWO_LEVIES), [levy_paid("3000.00")])
    assert [(item.due_date, item.open_amount) for item in draft] == [(SECOND, D("3000.00"))]
    # A refund of 500.00 afterwards reopens the first levy, not the second: the draft still holds.
    now = principals_at_issue(draft, [levy_paid("3000.00"), levy_paid("500.00", direction="OUT")], levies(*TWO_LEVIES))
    assert now[dunning.item_identity(draft[0])] == D("3000.00")
    # Without the live allocations the item has no position to be found in: its Soll is never taken from the frozen row.
    assert dunning.item_identity(draft[0]) not in principals_at_issue(draft, [levy_paid("3000.00")])


def test_a_levy_that_is_no_longer_counted_for_the_owner_has_no_position_so_it_is_neither_zero_nor_unchanged():
    draft = draft_of(levies(*TWO_LEVIES), [])
    now = principals_at_issue(draft, [], levies((FIRST, D("3000.00"))))
    assert dunning.item_identity(draft[0]) in now and dunning.item_identity(draft[1]) not in now


def test_a_levy_share_that_moved_shows_as_the_open_amount_it_now_is():
    draft = draft_of(levies((FIRST, D("3000.00"))), [])
    assert principals_at_issue(draft, [], levies((FIRST, D("1500.00"))))[dunning.item_identity(draft[0])] == D("1500.00")


def test_a_hausgeld_item_and_two_levies_of_one_month_are_read_side_by_side():
    charges = [hausgeld(6), *levies(*TWO_LEVIES)]
    draft = draft_of(charges, [])
    rows = [paid("400.00", 6), levy_paid("3000.00")]
    now = principals_at_issue(draft, rows, levies(*TWO_LEVIES))
    assert {(item.payment_type, item.due_date): now[dunning.item_identity(item)] for item in draft} == {
        ("HAUSGELD_VORSCHUSS", date(2026, 6, 3)): D("0.00"),
        ("SONDERZAHLUNG", FIRST): D("0.00"),
        ("SONDERZAHLUNG", SECOND): D("3000.00")}
