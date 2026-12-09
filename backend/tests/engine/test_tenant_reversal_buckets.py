"""#1036: the buckets of reversed tenant advances, which a payment list without the reversed rows no longer shows.

A reversed advance and its Storno both drop out of the booked advances (`AdvanceFilter.matches`), so a bucket shows no
sign of the reversal afterwards. `tenant_reversal_buckets` reads the rows before that filter, for the service to refuse
a statement it cannot reconcile with a finalized statement that froze no breakdown.

A Storno cannot itself be reversed (`PaymentService.reverse_payment` answers 409), so the books hold no reversal of a
reversal: a corrected booking is a new payment, which can be reversed in turn, and a chain of such corrections is one
bucket however long it is.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from app.engine import mietkonto
from app.engine.mietkonto import PT_HK_VORAUSZAHLUNG, PT_NK_VORAUSZAHLUNG, PaymentInput

pytestmark = pytest.mark.no_db

D = Decimal
LEASE = uuid.UUID(int=1036)
TENANT_ADVANCES = pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])


def pay(ptype, amount, month, *, direction="IN", year=2025, **flags):
    return PaymentInput(uuid.uuid4(), ptype, direction, D(amount), year, month, lease_agreement_id=LEASE, **flags)


def reverse(payment):
    """The payment and the Storno that cancels it, as the books hold them after a reversal."""
    return [replace(payment, is_reversed=True),
            replace(payment, payment_id=uuid.uuid4(), is_reversal=True,
                    direction="OUT" if payment.direction == "IN" else "IN")]


def buckets(payments):
    return mietkonto.tenant_reversal_buckets(payments)


@TENANT_ADVANCES
def test_a_reversed_advance_marks_its_month(ptype):
    assert buckets(reverse(pay(ptype, "100.00", 7))) == {(2025, 7)}


@TENANT_ADVANCES
@pytest.mark.parametrize("direction", ["IN", "OUT"])
def test_a_reversed_advance_and_a_reversed_refund_mark_their_month_alike(ptype, direction):
    # An advance (IN) and a refund of it (OUT) change what the month holds once reversed, in either direction.
    assert buckets(reverse(pay(ptype, "40.00", 7, direction=direction))) == {(2025, 7)}


@TENANT_ADVANCES
def test_a_refund_that_was_not_reversed_is_a_refund_bucket_not_a_reversal_bucket(ptype):
    # Refunds are `tenant_refund_buckets`' business; a payment that stands marks nothing here.
    assert buckets([pay(ptype, "100.00", 3), pay(ptype, "40.00", 3, direction="OUT")]) == set()


@TENANT_ADVANCES
def test_a_year_only_advance_marks_the_year_bucket(ptype):
    assert buckets(reverse(pay(ptype, "1200.00", None))) == {(2025, None)}


@TENANT_ADVANCES
def test_a_chain_of_corrections_is_one_bucket(ptype):
    # Booked, reversed, booked again, reversed again, booked a third time and left standing: July, once.
    chain = [*reverse(pay(ptype, "100.00", 7)), *reverse(pay(ptype, "100.00", 7)), pay(ptype, "100.00", 7)]
    assert buckets(chain) == {(2025, 7)}


@TENANT_ADVANCES
def test_the_buckets_of_separate_months_and_years_stay_apart(ptype):
    payments = [*reverse(pay(ptype, "100.00", 7)), *reverse(pay(ptype, "100.00", 9)),
                *reverse(pay(ptype, "100.00", 7, year=2024)), pay(ptype, "100.00", 8)]
    assert buckets(payments) == {(2025, 7), (2025, 9), (2024, 7)}


@TENANT_ADVANCES
def test_a_storno_whose_original_is_not_in_the_list_marks_its_month(ptype):
    # A list scoped to an account can hold the Storno without the row it cancels; the month changed all the same.
    storno = reverse(pay(ptype, "100.00", 7))[1]
    assert buckets([storno]) == {(2025, 7)}


@TENANT_ADVANCES
def test_a_row_that_claims_to_be_reversed_and_a_reversal_counts_once_like_any_other(ptype):
    # The books cannot hold it (a Storno is never reversed): the answer for such a row is the same bucket, not an error.
    assert buckets([pay(ptype, "100.00", 7, is_reversed=True, is_reversal=True)]) == {(2025, 7)}


@pytest.mark.parametrize("ptype", ["KALTMIETE", "HAUSGELD_VORSCHUSS", "KAUTION"])
def test_a_reversed_payment_of_another_type_marks_nothing(ptype):
    assert buckets(reverse(pay(ptype, "100.00", 7))) == set()


@TENANT_ADVANCES
def test_an_unbooked_row_and_a_payment_without_an_assigned_year_mark_nothing(ptype):
    unbooked = reverse(pay(ptype, "100.00", 7, is_booked=False))
    unassigned = reverse(pay(ptype, "100.00", None, year=None))
    assert buckets([*unbooked, *unassigned]) == set()


def test_nothing_reversed_marks_nothing():
    assert buckets([]) == set()
    assert buckets([pay(PT_NK_VORAUSZAHLUNG, "100.00", month) for month in range(1, 13)]) == set()
