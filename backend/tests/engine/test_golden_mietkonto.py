"""Golden tests for the M6 Mietkonto engine -- hand-computed, exact cents.

m6-zahlungen-mietkonto.md section 7.1. Each test asserts NOT only the end total
but the individual offene Posten / Salden / DERIVED sums against the hand
computation, so a compensating double error cannot slip through (same
discipline as the M3/M4 Golden tests).

2025 is a non-leap year (365 days). March has 31 days; a lease from the 15th is
occupied 17 of 31 days (15..31 inclusive).

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import uuid
from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal
from itertools import permutations

import pytest

from app.engine import mietkonto
from app.engine.mietkonto import (
    AdvanceFilter,
    ExpectedCharge,
    LeaseChargeInput,
    OwnerAdvanceChargeInput,
    PaymentInput,
    PT_HAUSGELD_VORSCHUSS,
    PT_HK_VORAUSZAHLUNG,
    PT_KALTMIETE,
    PT_NK_VORAUSZAHLUNG,
    account_statement,
    derive_advance_total,
    owner_expected_charges,
    tenant_expected_charges,
)

pytestmark = pytest.mark.no_db

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


@pytest.mark.parametrize('lease_start,expected_due', [
    (date(2026, 4, 1), date(2026, 4, 7)),
    (date(2026, 4, 11), date(2026, 4, 15)),
    (date(2026, 4, 15), date(2026, 4, 17)),
    (date(2026, 4, 30), date(2026, 5, 5)),
    (date(2026, 12, 31), date(2027, 1, 5)),
])
def test_first_rent_and_both_advances_allow_three_working_days(lease_start, expected_due):
    lease = LeaseChargeInput(uuid.UUID(int=91), lease_start, None, Decimal('900'), Decimal('150'),
        heating_advance_payment=Decimal('90'))
    charges = tenant_expected_charges(lease, lease_start, lease_start)
    assert [(charge.payment_type, charge.due_date) for charge in charges] == [
        (PT_KALTMIETE, expected_due), (PT_NK_VORAUSZAHLUNG, expected_due),
        (mietkonto.PT_HK_VORAUSZAHLUNG, expected_due)]


@pytest.mark.parametrize("operating,heating", [("240", "0"), ("150", "90")])
def test_april_rent_and_advances_share_dunning_and_default_interest_dates(operating, heating):
    from app.engine.dunning import assemble_dunning, find_overdue_items

    lease = LeaseChargeInput(uuid.UUID(int=93), date(2026, 1, 1), None, Decimal("750"),
        Decimal(operating), heating_advance_payment=Decimal(heating))
    charges = tenant_expected_charges(lease, date(2026, 4, 1), date(2026, 4, 30))
    account = account_statement(charges, [])
    assert account.soll_total == Decimal("990")
    assert find_overdue_items(account.open_items, date(2026, 4, 6), grace_days=0, current_year=2026) == []
    reference = date(2026, 4, 8)
    overdue = find_overdue_items(account.open_items, reference, grace_days=0, current_year=2026)
    assert len(overdue) == (2 if heating == "0" else 3)
    notice = assemble_dunning(overdue, 0, reference, rate_periods=((date(2026, 1, 1), Decimal("1.27")),))
    assert notice.principal_amount == Decimal("990")
    assert {(item["due_date"], item["interest_start"]) for item in notice.interest_snapshot["items"]} == {
        ("2026-04-07", "2026-04-08")}


@pytest.mark.parametrize('lease_start,expected_due', [
    (date(2026, 1, 1), date(2026, 4, 7)),
    (date(2026, 4, 11), date(2026, 4, 15)),
])
def test_clipped_rent_reports_and_rate_changes_keep_the_actual_rental_period_deadline(lease_start, expected_due):
    lease = LeaseChargeInput(uuid.UUID(int=92), lease_start, None, Decimal('900'), Decimal('150'),
        rent_changes=(mietkonto.RentChangeInput(date(2026, 4, 14), Decimal('1200'), Decimal('180')),))
    full = tenant_expected_charges(lease, date(2026, 4, 1), date(2026, 4, 30))
    clipped = tenant_expected_charges(lease, date(2026, 4, 14), date(2026, 4, 30))
    assert [charge.due_date for charge in full] == [expected_due, expected_due]
    assert [charge.due_date for charge in clipped] == [expected_due, expected_due]
    assert [charge.amount for charge in clipped] == [Decimal('680.00'), Decimal('102.00')]


def test_heating_advance_is_day_exact_across_a_partial_month_and_rent_change():
    lease = LeaseChargeInput(_U(90), date(2025, 3, 15), None, Decimal('750'), Decimal('150'),
        heating_advance_payment=Decimal('90'), rent_changes=(mietkonto.RentChangeInput(
            date(2025, 3, 25), Decimal('780'), Decimal('160'), heating_advance_payment=Decimal('100')),))
    charges = tenant_expected_charges(lease, date(2025, 3, 1), date(2025, 4, 30))
    assert [(c.period_month, c.payment_type, c.amount) for c in charges] == [
        (3, 'KALTMIETE', Decimal('418.06')), (3, 'NK_VORAUSZAHLUNG', Decimal('84.52')),
        (3, 'HK_VORAUSZAHLUNG', Decimal('51.61')), (4, 'KALTMIETE', Decimal('780.00')),
        (4, 'NK_VORAUSZAHLUNG', Decimal('160.00')), (4, 'HK_VORAUSZAHLUNG', Decimal('100.00'))]
    zero = replace(lease, heating_advance_payment=Decimal(0), rent_changes=())
    assert len(tenant_expected_charges(zero, date(2025, 4, 1), date(2025, 4, 30))) == 2


def test_combined_and_operating_credits_in_one_month_are_preserved_across_frozen_periods():
    lease_id = uuid.UUID(int=91)
    payments = [
        PaymentInput(uuid.UUID(int=1), PT_NK_VORAUSZAHLUNG, "IN", Decimal("240"), 2026, 12,
            lease_agreement_id=lease_id, combined_advance=True),
        PaymentInput(uuid.UUID(int=2), PT_NK_VORAUSZAHLUNG, "IN", Decimal("150"), 2026, 12,
            lease_agreement_id=lease_id),
    ]
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2026, lease_id)
    first, = mietkonto.derive_advance_credits_for_period(payments, filt, date(2026, 12, 1), date(2026, 12, 15))
    second, = mietkonto.derive_advance_credits_for_period(payments, filt, date(2026, 12, 16), date(2026, 12, 31),
        finalized_credits=(first,))
    assert (first.amount, first.combined_amount) == (Decimal("188.70"), Decimal("116.12"))
    assert (second.amount, second.combined_amount) == (Decimal("201.30"), Decimal("123.88"))


def test_rounding_two_overall_credits_never_creates_an_operating_credit():
    payments = [
        replace(_pay(1, PT_NK_VORAUSZAHLUNG, "0.01", month=7), combined_advance=True),
        replace(_pay(2, PT_NK_VORAUSZAHLUNG, "0.01", month=7), unallocated_advance=True),
    ]
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025)
    first, = mietkonto.derive_advance_credits_for_period(payments, filt, date(2025, 7, 1), date(2025, 7, 15))
    second, = mietkonto.derive_advance_credits_for_period(payments, filt, date(2025, 7, 16), date(2025, 7, 31),
        finalized_credits=(first,))
    for credit in (first, second):
        assert credit.amount == credit.combined_amount + credit.unallocated_amount
    assert first.combined_amount + second.combined_amount == Decimal("0.01")
    assert first.unallocated_amount + second.unallocated_amount == Decimal("0.01")


def test_annual_unallocated_credit_and_signed_refund_reconcile_after_finalization():
    receipt = replace(_pay(1, PT_NK_VORAUSZAHLUNG, "2340.00"), unallocated_advance=True)
    refund = replace(_pay(2, PT_NK_VORAUSZAHLUNG, "2400.00", direction="OUT"), combined_advance=True)
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025)
    june_end = date(2025, 6, 30)
    first, = mietkonto.derive_advance_credits_for_period([receipt, refund], filt, YEAR_START, june_end)
    assert (first.amount, first.combined_amount, first.unallocated_amount) == (
        Decimal("-30"), Decimal("-1200"), Decimal("1170"))

    second, = mietkonto.derive_advance_credits_for_period([
        receipt, replace(refund, is_reversed=True),
        replace(refund, payment_id=_U(3), direction="IN", is_reversal=True),
    ], filt, date(2025, 7, 1), YEAR_END, finalized_credits=(first,))
    assert (second.amount, second.combined_amount, second.unallocated_amount) == (
        Decimal("2370"), Decimal("1200"), Decimal("1170"))


@pytest.mark.parametrize("combined_refund", [False, True])
@pytest.mark.parametrize("december_first", [False, True])
def test_annual_advance_remainder_preserves_the_two_booked_attributions(combined_refund, december_first):
    payments = [
        replace(_pay(1, PT_NK_VORAUSZAHLUNG, "1441.11" if combined_refund else "1440.11"), combined_advance=True),
        replace(_pay(2, PT_NK_VORAUSZAHLUNG, "0.01"), unallocated_advance=True),
    ]
    if combined_refund:
        payments.append(replace(_pay(3, PT_NK_VORAUSZAHLUNG, "1.00", direction="OUT"), combined_advance=True))
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025)
    windows = [(YEAR_START, date(2025, 11, 30)), (date(2025, 12, 1), YEAR_END)]
    first, second = reversed(windows) if december_first else windows
    first_credit, = mietkonto.derive_advance_credits_for_period(payments, filt, *first)
    second_credit, = mietkonto.derive_advance_credits_for_period(payments, filt, *second,
        finalized_credits=(first_credit,))
    for credit in (first_credit, second_credit):
        assert credit.unallocated_amount >= 0
        assert credit.amount == credit.combined_amount + credit.unallocated_amount
        assert credit.amount == Decimal("120.01" if credit.period_start.month == 12 else "1320.11")
    assert first_credit.combined_amount + second_credit.combined_amount == Decimal("1440.11")
    assert first_credit.unallocated_amount + second_credit.unallocated_amount == Decimal("0.01")


def test_reversing_combined_bookings_preserves_the_unsigned_floor_after_a_december_credit():
    combined = [
        replace(_pay(1, PT_NK_VORAUSZAHLUNG, "2880.00"), combined_advance=True),
        replace(_pay(2, PT_NK_VORAUSZAHLUNG, "0.01", direction="OUT"), combined_advance=True),
    ]
    unallocated = replace(_pay(3, PT_NK_VORAUSZAHLUNG, "0.01"), unallocated_advance=True)
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025)
    december, = mietkonto.derive_advance_credits_for_period(
        [*combined, unallocated], filt, date(2025, 12, 1), YEAR_END)
    reversed_combined = [replace(payment, is_reversed=True) for payment in combined]
    january_to_november, = mietkonto.derive_advance_credits_for_period(
        [*reversed_combined, unallocated], filt, YEAR_START, date(2025, 11, 30), finalized_credits=(december,))

    assert january_to_november.amount == Decimal("0.00")
    assert december.amount == Decimal("240.00")
    assert Decimal("0.00") <= december.unallocated_amount <= Decimal("0.01")


@pytest.mark.parametrize("month,amount,first_end,lease_end,frozen,expected", [
    (None, "1200.00", date(2025, 3, 31), date(2025, 9, 30), "300.00", "900.00"),
    (3, "100.00", date(2025, 3, 14), date(2025, 3, 20), "45.16", "54.84"),
])
def test_late_lease_end_credits_the_frozen_remainder(month, amount, first_end, lease_end, frozen, expected):
    payment = PaymentInput(uuid.UUID(int=1), PT_NK_VORAUSZAHLUNG, "IN", Decimal(amount),
        2025, month, lease_agreement_id=uuid.UUID(int=2))
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, payment.lease_agreement_id)
    from datetime import timedelta

    assert mietkonto.derive_advance_total_for_period([payment], filt, first_end + timedelta(days=1),
        lease_end, lease_start=YEAR_START, lease_end=lease_end,
        finalized_credits=(mietkonto.AdvanceCredit(2025, month, YEAR_START, first_end, Decimal(frozen)),),
    ) == Decimal(expected)


@pytest.mark.parametrize("start,end,credits,expected", [
    (date(2025, 4, 1), date(2025, 6, 30), [(YEAR_START, date(2025, 3, 31), "300.00"),
        (date(2025, 7, 1), date(2025, 9, 30), "500.01")], "399.99"),
    (YEAR_START, date(2025, 3, 31), [(date(2025, 4, 1), date(2025, 9, 30), "900.00")], "300.00"),
])
def test_later_frozen_statements_preserve_the_remainder_during_reordering_and_correction(start, end, credits, expected):
    payment = PaymentInput(uuid.UUID(int=1), PT_NK_VORAUSZAHLUNG, "IN", Decimal("1200.00"),
        2025, None, lease_agreement_id=uuid.UUID(int=2))
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, payment.lease_agreement_id)
    frozen = tuple(mietkonto.AdvanceCredit(2025, None, a, b, Decimal(amount)) for a, b, amount in credits)
    assert mietkonto.derive_advance_total_for_period([payment], filt, start, end,
        lease_start=YEAR_START, lease_end=date(2025, 9, 30), finalized_credits=frozen) == Decimal(expected)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


@pytest.mark.parametrize('cutoff,due,future', [
    (date(2026, 11, 1), '100.00', '1800.00'),
    (date(2026, 11, 3), '100.00', '1800.00'),
    (date(2026, 11, 4), '1000.00', '900.00'),
    (date(2026, 11, 5), '1000.00', '900.00'),
    (date(2026, 11, 15), '1000.00', '900.00'),
])
def test_statement_cutoff_splits_the_full_year_without_prorating_or_reallocating(cutoff, due, future):
    lease = LeaseChargeInput(_U(170), date(2026, 1, 1), None, Decimal('750'), Decimal('150'))
    charges = tenant_expected_charges(lease, date(2026, 1, 1), date(2026, 12, 31))
    payments = [_pay(month * 2 + offset, kind, '650' if month == 4 and kind == PT_KALTMIETE else amount,
        year=2026, month=month) for month in range(1, 11)
        for offset, (kind, amount) in enumerate([(PT_KALTMIETE, '750'), (PT_NK_VORAUSZAHLUNG, '150')])]
    original = account_statement(charges, payments)
    result = account_statement(charges, payments, as_of=cutoff)
    assert (result.soll_total, result.ist_total, result.balance) == (
        Decimal('10800.00'), Decimal('8900.00'), Decimal('1900.00'))
    assert tuple(replace(item, is_due=None) for item in result.open_items) == original.open_items
    assert all(item.is_due == (item.period_month < 11 or
        item.period_month == 11 and cutoff >= date(2026, 11, 4)) for item in result.open_items)
    assert result.due_balance == Decimal(due)
    assert result.not_yet_due_balance == Decimal(future)
    assert result.due_balance + result.not_yet_due_balance == result.balance


@pytest.mark.parametrize('november_payment,future,balance', [
    ('200.02', '1295.03', '1325.02'),
    ('800.04', '695.01', '725.00'),
])
def test_statement_cutoff_keeps_signed_credits_partial_payments_and_undated_buckets(november_payment, future, balance):
    charges = [ExpectedCharge(2026, 10, PT_KALTMIETE, Decimal('750.03'), due_date=date(2026, 10, 5)),
        ExpectedCharge(2026, 11, PT_KALTMIETE, Decimal('750.03'), due_date=date(2026, 11, 4)),
        ExpectedCharge(2026, 11, 'HK_VORAUSZAHLUNG', Decimal('90.01')),
        ExpectedCharge(2026, 12, PT_KALTMIETE, Decimal('750.03'), due_date=date(2026, 12, 3))]
    payments = [_pay(1, PT_KALTMIETE, '800.04', year=2026, month=10),
        _pay(2, PT_KALTMIETE, november_payment, year=2026, month=11),
        _pay(3, PT_NK_VORAUSZAHLUNG, '10.01', year=2026),
        _pay(4, PT_KALTMIETE, '5.01', year=2026, month=12),
        _pay(5, PT_KALTMIETE, '999', year=2026, month=11, is_booked=False),
        _pay(6, PT_KALTMIETE, '999', year=2026, month=11, is_reversed=True)]
    result = account_statement(charges, payments, as_of=date(2026, 11, 1))
    assert tuple(replace(item, is_due=None) for item in result.open_items) == account_statement(charges, payments).open_items
    assert result.due_balance == sum(item.open_amount for item in result.open_items if item.is_due)
    assert all(item.is_due == (item.period_month in (None, 10) or
        item.payment_type == "HK_VORAUSZAHLUNG") for item in result.open_items)
    # October credit -50.01, annual credit -10.01 and existing first-of-month HK +90.01.
    assert result.due_balance == Decimal('29.99')
    assert result.not_yet_due_balance == Decimal(future)
    assert result.balance == Decimal(balance)


def _pay(
    pid: int,
    ptype: str,
    amount: str,
    *,
    year: int = 2025,
    month: int | None = None,
    lease=None,
    owner=None,
    direction: str = "IN",
    is_booked: bool = True,
    is_reversed: bool = False,
    is_reversal: bool = False,
) -> PaymentInput:
    return PaymentInput(
        payment_id=_U(pid),
        payment_type=ptype,
        direction=direction,
        amount=Decimal(amount),
        period_year=year,
        period_month=month,
        lease_agreement_id=lease,
        owner_profile_id=owner,
        is_booked=is_booked,
        is_reversed=is_reversed,
        is_reversal=is_reversal,
    )


def test_outside_lease_notice_belongs_only_to_the_statement_containing_lease_start():
    payments = [_pay(1, PT_NK_VORAUSZAHLUNG, "1200.00", year=2024, lease=_U(50)),
        _pay(2, PT_NK_VORAUSZAHLUNG, "20.00", year=2024, month=6, lease=_U(50)),
        _pay(3, PT_NK_VORAUSZAHLUNG, "30.00", year=2024, month=12, lease=_U(50)),
        _pay(4, PT_NK_VORAUSZAHLUNG, "99.00", year=2023, month=12, lease=_U(50))]
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2024, _U(50))
    totals = [mietkonto.uncredited_advance_total(payments, filt, YEAR_START, None,
        period_start=start, period_end=end) for start, end in (
            (date(2024, 1, 1), date(2024, 12, 31)),
            (YEAR_START, date(2025, 1, 1)), (date(2025, 1, 2), YEAR_END))]
    assert totals == [Decimal("0.00"), Decimal("1250.00"), Decimal("0.00")]
    assert sum(totals) == Decimal("1250.00")


def test_outside_lease_notice_belongs_only_to_the_statement_containing_lease_end():
    payments = [_pay(m, PT_NK_VORAUSZAHLUNG, "100.00", month=m, lease=_U(50)) for m in (2, 3, 7, 8)]
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, _U(50))
    totals = [mietkonto.uncredited_advance_total(payments, filt, date(2025, 3, 15), date(2025, 6, 30),
        period_start=start, period_end=end) for start, end in (
            (date(2025, 3, 15), date(2025, 3, 31)), (date(2025, 4, 1), date(2025, 6, 29)),
            (date(2025, 6, 30), date(2025, 6, 30)), (date(2025, 7, 1), YEAR_END))]
    assert totals == [Decimal("100.00"), Decimal("0.00"), Decimal("200.00"), Decimal("0.00")]


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
@pytest.mark.parametrize("month", [7, None])
def test_standalone_refunds_reduce_derived_tenant_advances(ptype, month):
    lease = _U(50)
    incoming = _pay(1, ptype, "50.00", month=month, lease=lease)
    refund = _pay(2, ptype, "70.00", month=month, lease=lease, direction="OUT")
    reversed_payment = replace(incoming, payment_id=_U(3), amount=Decimal("1234.56"), is_reversed=True)
    reversal = replace(reversed_payment, payment_id=_U(4), direction="OUT", is_reversed=False, is_reversal=True)
    payments = [
        incoming, refund, reversed_payment, reversal,
        replace(refund, payment_id=_U(5), lease_agreement_id=_U(51)),
        replace(refund, payment_id=_U(6), period_year=2024),
        replace(refund, payment_id=_U(7), is_booked=False),
        replace(refund, payment_id=_U(8), payment_type=PT_KALTMIETE),
    ]
    filt = AdvanceFilter(frozenset({ptype}), 2025, lease)

    assert derive_advance_total(payments, filt) == Decimal("-20.00")
    assert mietkonto.derive_advance_total_for_period(payments, filt, YEAR_START, YEAR_END) == Decimal("-20.00")
    assert derive_advance_total([reversed_payment], filt) == Decimal("0.00")
    assert derive_advance_total([reversal], filt) == Decimal("0.00")


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
@pytest.mark.parametrize("month,first_expected,second_expected", [
    (7, "-9.04", "-10.96"),
    (None, "-10.71", "-9.29"),
])
def test_negative_tenant_advances_reconcile_at_a_partial_month_cut(ptype, month, first_expected, second_expected):
    payments = [
        _pay(1, ptype, "50.00", month=month, lease=_U(50)),
        _pay(2, ptype, "70.00", month=month, lease=_U(50), direction="OUT"),
    ]
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))

    assert mietkonto.derive_advance_total_for_period(
        payments, filt, YEAR_START, date(2025, 7, 14),
    ) == Decimal(first_expected)
    assert mietkonto.derive_advance_total_for_period(
        payments, filt, date(2025, 7, 15), YEAR_END,
    ) == Decimal(second_expected)


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
def test_a_small_annual_refund_keeps_its_sign_in_the_remainder_month(ptype):
    refund = _pay(1, ptype, "0.01", lease=_U(50), direction="OUT")
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))

    assert mietkonto.derive_advance_total_for_period(
        [refund], filt, YEAR_START, date(2025, 11, 30),
    ) == Decimal("0.00")
    assert mietkonto.derive_advance_total_for_period(
        [refund], filt, date(2025, 12, 1), YEAR_END,
    ) == Decimal("-0.01")


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
@pytest.mark.parametrize("refund,remainder", [("50.00", "-24.96"), ("70.00", "-44.96")])
def test_later_refunds_reconcile_with_the_credit_already_frozen(ptype, refund, remainder):
    incoming = _pay(1, ptype, "50.00", lease=_U(50))
    outgoing = _pay(2, ptype, refund, lease=_U(50), direction="OUT")
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))
    frozen = mietkonto.derive_advance_credits_for_period([incoming], filt, YEAR_START, date(2025, 6, 30))
    assert [credit.amount for credit in frozen] == [Decimal("24.96")]

    assert mietkonto.derive_advance_total_for_period(
        [incoming, outgoing], filt, date(2025, 7, 1), YEAR_END, finalized_credits=frozen,
    ) == Decimal(remainder)
    assert [credit.amount for credit in frozen] == [Decimal("24.96")]


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
def test_a_refund_assigned_outside_the_lease_is_excluded_from_its_credit(ptype):
    lease_start = date(2025, 7, 1)
    refund = _pay(1, ptype, "70.00", month=6, lease=_U(50), direction="OUT")
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))

    assert mietkonto.derive_advance_total_for_period(
        [refund], filt, lease_start, YEAR_END, lease_start=lease_start,
    ) == Decimal("0.00")
    assert mietkonto.uncredited_advance_total([refund], filt, lease_start, None) == Decimal("-70.00")


@pytest.mark.parametrize("ptype,addressee", [("NK_VORAUSZAHLUNG", "lease"), ("HAUSGELD_VORSCHUSS", "owner")])
@pytest.mark.parametrize("cut,expected", [(14, "245.16"), (31, "300.00")])
def test_month_assigned_advances_reconcile_adjacent_periods(ptype, addressee, cut, expected):
    from datetime import timedelta

    payments = [_pay(m, ptype, "100.00", month=m, **{addressee: _U(50)}) for m in range(1, 13)]
    # Drafts, reversed payments, other types and addressees cannot enter either share.
    payments += [_pay(20, ptype, "999.99", month=3, is_booked=False, **{addressee: _U(50)}),
                 _pay(21, ptype, "999.99", month=3, is_reversed=True, **{addressee: _U(50)})]
    filt = AdvanceFilter(types=frozenset({ptype}), year=2025,
                         **{("lease_agreement_id" if addressee == "lease" else "owner_profile_id"): _U(50)})
    boundary = date(2025, 3, cut)
    first = mietkonto.derive_advance_total_for_period(payments, filt, date(2025, 1, 1), boundary)
    second = mietkonto.derive_advance_total_for_period(payments, filt, boundary + timedelta(days=1), date(2025, 12, 31))
    assert first == Decimal(expected)
    assert first + second == Decimal("1200.00")


@pytest.mark.parametrize("ptype,addressee", [("NK_VORAUSZAHLUNG", "lease"), ("HAUSGELD_VORSCHUSS", "owner")])
@pytest.mark.parametrize("start,end,months,amount,expected", [
    (date(2025, 3, 15), None, list(range(3, 13)), "100.00", "1000.00"),
    (date(2025, 7, 1), None, [None], "600.00", "600.00"),
    (date(2020, 1, 1), date(2025, 3, 14), [1, 2, 3], "100.00", "300.00"),
    (date(2025, 3, 15), None, [3], "54.84", "54.84"),
])
def test_advance_lease_boundaries_preserve_the_booked_amount(ptype, addressee, start, end, months, amount, expected):
    payments = [_pay(i, ptype, amount, month=m, **{addressee: _U(50)}) for i, m in enumerate(months)]
    filt = AdvanceFilter(types=frozenset({ptype}), year=2025,
                         **{("lease_agreement_id" if addressee == "lease" else "owner_profile_id"): _U(50)})
    assert mietkonto.derive_advance_total_for_period(
        payments, filt, max(start, YEAR_START), min(end or YEAR_END, YEAR_END),
        lease_start=start, lease_end=end,
    ) == Decimal(expected)


# ===========================================================================
# Golden 1: Soll-Ist je Mietvertrag, voll bezahlt (m6 section 7.1 #1)
#   Kaltmiete 700 + NK 150 = 850/Monat, 12 Monate, 12 Zahlungen a 850.
#   Jahres-Soll 10.200; Ist 10.200; Saldo 0; offene Posten ausgeglichen.
# ===========================================================================
class TestGolden1FullYearPaid:
    def test_soll_components_and_balance(self):
        lease = _U(21)
        lc = LeaseChargeInput(lease, YEAR_START, None, Decimal("700.00"), Decimal("150.00"))
        charges = tenant_expected_charges(lc, YEAR_START, YEAR_END)

        # 24 charges (12 KALTMIETE + 12 NK), each 700 / 150.
        assert len(charges) == 24
        kalt = [c for c in charges if c.payment_type == PT_KALTMIETE]
        nk = [c for c in charges if c.payment_type == PT_NK_VORAUSZAHLUNG]
        assert all(c.amount == Decimal("700.00") for c in kalt)
        assert all(c.amount == Decimal("150.00") for c in nk)
        assert sum((c.amount for c in kalt), Decimal("0")) == Decimal("8400.00")
        assert sum((c.amount for c in nk), Decimal("0")) == Decimal("1800.00")

        # 12 payments of 850 each, split into the two components (700 + 150).
        payments = []
        pid = 100
        for m in range(1, 13):
            payments.append(_pay(pid, PT_KALTMIETE, "700.00", month=m, lease=lease))
            payments.append(_pay(pid + 1, PT_NK_VORAUSZAHLUNG, "150.00", month=m, lease=lease))
            pid += 2

        result = account_statement(charges, payments)
        # Jahres-Soll 10.200, Ist 10.200, Saldo 0.
        assert result.soll_total == Decimal("10200.00")
        assert result.ist_total == Decimal("10200.00")
        assert result.balance == Decimal("0.00")
        # Every (month, type) open item is exactly 0 (ausgeglichen).
        assert all(item.open_amount == Decimal("0.00") for item in result.open_items)
        assert len(result.open_items) == 24


# ===========================================================================
# Golden 2: Teilzahlung -> offener Posten (m6 section 7.1 #2)
#   ein Monat 850 Soll, Zahlung 600 -> offener Posten 250 (offen > 0).
# ===========================================================================
class TestGolden2Partial:
    def test_partial_leaves_open_item(self):
        lease = _U(21)
        # One month of Soll: 700 KALTMIETE + 150 NK = 850.
        charges = [
            ExpectedCharge(2025, 6, PT_KALTMIETE, Decimal("700.00"), lease_agreement_id=lease),
            ExpectedCharge(2025, 6, PT_NK_VORAUSZAHLUNG, Decimal("150.00"), lease_agreement_id=lease),
        ]
        # Tenant pays only 600 against KALTMIETE.
        payments = [_pay(100, PT_KALTMIETE, "600.00", month=6, lease=lease)]
        result = account_statement(charges, payments)

        assert result.soll_total == Decimal("850.00")
        assert result.ist_total == Decimal("600.00")
        assert result.balance == Decimal("250.00")  # owes 250

        kalt_item = next(i for i in result.open_items if i.payment_type == PT_KALTMIETE)
        nk_item = next(i for i in result.open_items if i.payment_type == PT_NK_VORAUSZAHLUNG)
        assert kalt_item.open_amount == Decimal("100.00")  # 700 - 600
        assert kalt_item.is_arrears
        assert nk_item.open_amount == Decimal("150.00")  # 150 - 0
        assert nk_item.is_arrears


# ===========================================================================
# Golden 3: Ueberzahlung -> Guthaben (m6 section 7.1 #3)
#   ein Monat 850 Soll, Zahlung 1000 -> offener Posten -150 (Guthaben).
# ===========================================================================
class TestGolden3Overpayment:
    def test_overpayment_is_credit(self):
        lease = _U(21)
        charges = [
            ExpectedCharge(2025, 6, PT_KALTMIETE, Decimal("850.00"), lease_agreement_id=lease),
        ]
        payments = [_pay(100, PT_KALTMIETE, "1000.00", month=6, lease=lease)]
        result = account_statement(charges, payments)

        assert result.soll_total == Decimal("850.00")
        assert result.ist_total == Decimal("1000.00")
        assert result.balance == Decimal("-150.00")  # credit
        item = result.open_items[0]
        assert item.open_amount == Decimal("-150.00")
        assert item.is_credit


# ===========================================================================
# Golden 4: Unterjaehriger Mietbeginn -- tagegenauer Anschnitt (m6 §7.1 #4)
#   Lease ab 15.03., NK 150/Monat; Maerz anteilig 17/31 Tage.
#   Maerz-NK = 150 * 17/31 = 82.258.. -> 82.26 (ADR-0005); ganze Monate ab April voll.
# ===========================================================================
class TestGolden4PartialStart:
    def test_march_is_day_exact(self):
        lease = _U(21)
        lc = LeaseChargeInput(lease, date(2025, 3, 15), None, Decimal("700.00"), Decimal("150.00"))
        charges = tenant_expected_charges(lc, YEAR_START, YEAR_END)

        # Jan/Feb: no charge (lease starts 15.03). First month is March.
        nk = sorted(
            (c for c in charges if c.payment_type == PT_NK_VORAUSZAHLUNG),
            key=lambda c: c.period_month,
        )
        assert nk[0].period_month == 3
        # March: 17 of 31 days, day-exact share of 150.00.
        assert nk[0].days_occupied == 17
        assert nk[0].days_in_month == 31
        assert nk[0].amount == Decimal("82.26")  # 150 * 17/31 = 82.258.. -> 82.26
        # April..December are full months at 150.00 (9 full months: Apr..Dec).
        full = nk[1:]
        assert len(full) == 9
        assert all(c.amount == Decimal("150.00") for c in full)

        # KALTMIETE March = 700 * 17/31 = 383.87.. -> 383.87.
        kalt_march = next(
            c for c in charges if c.payment_type == PT_KALTMIETE and c.period_month == 3
        )
        assert kalt_march.amount == Decimal("383.87")  # 700*17/31 = 383.871 -> 383.87

    def test_no_charge_before_start(self):
        lease = _U(21)
        lc = LeaseChargeInput(lease, date(2025, 3, 15), None, Decimal("700.00"), Decimal("150.00"))
        charges = tenant_expected_charges(lc, YEAR_START, YEAR_END)
        months = {c.period_month for c in charges}
        assert 1 not in months and 2 not in months


# ===========================================================================
# Golden 5: DERIVED-NK-Vorauszahlung == MANUAL (m6 section 7.1 #5, Exit-Kern)
#   Mieter zahlt 12x 700 KALTMIETE + 12x 150 NK, period_year=2025, ein Lease.
#   DERIVED NK-Summe == 1800.00; die KALTMIETE-Zahlungen (8400) fliessen NICHT.
#   This is the direct image of the M6 exit + the sharpest Kaltmiete != NK test.
# ===========================================================================
class TestGolden5DerivedEqualsManual:
    def _scenario(self):
        lease = _U(21)
        payments = []
        pid = 100
        for m in range(1, 13):
            payments.append(_pay(pid, PT_KALTMIETE, "700.00", month=m, lease=lease))
            payments.append(_pay(pid + 1, PT_NK_VORAUSZAHLUNG, "150.00", month=m, lease=lease))
            pid += 2
        return lease, payments

    def test_derived_nk_sum_equals_manual_value(self):
        lease, payments = self._scenario()
        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        derived = derive_advance_total(payments, filt)
        # MANUAL value the clerk would have entered: 12 * 150 = 1800.00.
        manual = Decimal("1800.00")
        assert derived == manual

    def test_kaltmiete_does_not_flow_into_nk(self):
        lease, payments = self._scenario()
        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        derived = derive_advance_total(payments, filt)
        # The 12 * 700 = 8400 KALTMIETE must NOT be in the NK sum.
        assert derived == Decimal("1800.00")
        assert derived != Decimal("10200.00")  # would be the wrong total incl. rent

    def test_other_lease_payments_excluded(self):
        lease, payments = self._scenario()
        other_lease = _U(99)
        # Add NK payments for a DIFFERENT lease -- must not leak into this sum.
        payments = payments + [
            _pay(900, PT_NK_VORAUSZAHLUNG, "150.00", month=m, lease=other_lease)
            for m in range(1, 13)
        ]
        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        assert derive_advance_total(payments, filt) == Decimal("1800.00")

    def test_other_year_payments_excluded(self):
        lease, payments = self._scenario()
        payments = payments + [
            _pay(800, PT_NK_VORAUSZAHLUNG, "150.00", year=2024, month=m, lease=lease)
            for m in range(1, 13)
        ]
        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        assert derive_advance_total(payments, filt) == Decimal("1800.00")


# ===========================================================================
# Golden 6: Hausgeld-Soll-Ist (the M4 Spitze invariance lives in the WEG engine
#   test; here we check only the M6 part: owner Soll generation + Ist abgleich +
#   the DERIVED HAUSGELD_VORSCHUSS sum). m6 section 7.1 #6 / section 2.2.
#   Plan-Soll-Vorschuss from finalized annual plan advances, Ist 5000.
# ===========================================================================
class TestGolden6HausgeldSollIst:
    @pytest.mark.parametrize('with_history', [False, True])
    @pytest.mark.parametrize('annual,amounts', [
        ('1000.00', ['83.34'] * 4 + ['83.33'] * 8),
        ('1000.03', ['83.34'] * 7 + ['83.33'] * 5),
        ('1200.00', ['100.00'] * 12),
    ])
    def test_owner_installments_sum_to_the_annual_advance(self, annual, amounts, with_history):
        from app.engine.types import OwnerPeriodInput

        owner, unit = _U(31), _U(11)
        history = [OwnerPeriodInput(unit, owner, YEAR_START, None)] if with_history else None
        charges = owner_expected_charges([OwnerAdvanceChargeInput(owner, unit, Decimal(annual))],
            owner, YEAR_START, YEAR_END, owner_periods=history)
        assert [c.amount for c in charges] == [Decimal(amount) for amount in amounts]
        assert sum(c.amount for c in charges) == Decimal(annual)

    @pytest.mark.parametrize('with_history', [False, True])
    @pytest.mark.parametrize('start,end', [
        (date(2026, 7, 1), date(2027, 6, 30)),
        (date(2026, 7, 15), date(2027, 7, 14)),
    ])
    def test_owner_installments_start_with_the_plan_month_and_stop_after_twelve(self, start, end, with_history):
        from app.engine.types import OwnerPeriodInput

        owner, unit = _U(31), _U(11)
        history = [OwnerPeriodInput(unit, owner, date(2020, 1, 1), None)] if with_history else None
        lines = [OwnerAdvanceChargeInput(owner, unit, Decimal('1000.00'))]
        charges = owner_expected_charges(lines, owner, start, end, owner_periods=history, plan_start=start)
        assert [(c.period_year, c.period_month) for c in charges] == [
            (2026, m) for m in range(7, 13)] + [(2027, m) for m in range(1, 7)]
        assert [c.amount for c in charges] == [Decimal('83.34')] * 4 + [Decimal('83.33')] * 8
        assert sum(c.amount for c in charges) == Decimal('1000.00')
        later = owner_expected_charges(lines, owner, date(2027, 1, 1), end,
            owner_periods=history, plan_start=start)
        assert [c.amount for c in later] == [Decimal('83.33')] * 6

    def test_owner_monthly_soll_sums_over_units(self):
        owner = _U(31)
        # Plan: two annual unit advances, 3600.00 + 1900.08 = 458.34/mo.
        # (e.g. annual 5500.08 split monthly -- here we use a clean per-unit sum.)
        lines = [
            OwnerAdvanceChargeInput(owner, _U(11), Decimal("3600.00")),
            OwnerAdvanceChargeInput(owner, _U(12), Decimal("1900.08")),
        ]
        charges = owner_expected_charges(lines, owner, YEAR_START, YEAR_END)
        assert len(charges) == 12
        assert all(c.amount == Decimal("458.34") for c in charges)
        assert all(c.payment_type == PT_HAUSGELD_VORSCHUSS for c in charges)
        # 12 * 458.34 = 5500.08 (exact, no re-rounding).
        assert sum((c.amount for c in charges), Decimal("0")) == Decimal("5500.08")

    def test_derived_hausgeld_sum_per_owner(self):
        owner_a = _U(31)
        owner_b = _U(32)
        # Owner A paid 5000 (10 * 500), Owner B paid 6000 -- B must not leak.
        payments = [
            _pay(100 + m, PT_HAUSGELD_VORSCHUSS, "500.00", month=m, owner=owner_a)
            for m in range(1, 11)
        ] + [
            _pay(300 + m, PT_HAUSGELD_VORSCHUSS, "500.00", month=m, owner=owner_b)
            for m in range(1, 13)
        ]
        filt = AdvanceFilter(
            types=frozenset({PT_HAUSGELD_VORSCHUSS}), year=2025, owner_profile_id=owner_a
        )
        assert derive_advance_total(payments, filt) == Decimal("5000.00")

    def test_no_finalized_plan_means_empty_soll(self):
        # [F6-5] no advance_lines -> no owner Soll (Hausgeld-Konto shows only Ist).
        owner = _U(31)
        assert owner_expected_charges([], owner, YEAR_START, YEAR_END) == []


# ===========================================================================
# Golden 7: Storno fliesst nicht in DERIVED (m6 section 7.1 #7)
#   Mieter zahlt NK 150, dann Storno (gegenlaeufig), dann korrekte 160.
#   DERIVED-NK-Summe = 160.00 (Original + Storno netto null).
# ===========================================================================
class TestGolden7StornoNetNull:
    def test_storno_pair_nets_to_zero(self):
        lease = _U(21)
        # Original 150 (now reversed) + its Storno row (reversal) + correct 160.
        original = _pay(100, PT_NK_VORAUSZAHLUNG, "150.00", month=6, lease=lease, is_reversed=True)
        storno = _pay(
            101, PT_NK_VORAUSZAHLUNG, "150.00", month=6, lease=lease,
            direction="OUT", is_reversal=True,
        )
        correct = _pay(102, PT_NK_VORAUSZAHLUNG, "160.00", month=6, lease=lease)
        payments = [original, storno, correct]

        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        # Only the correct 160 survives (Variante A drops original + storno).
        assert derive_advance_total(payments, filt) == Decimal("160.00")

    def test_storno_pair_nets_to_zero_in_account_statement(self):
        lease = _U(21)
        charges = [
            ExpectedCharge(2025, 6, PT_NK_VORAUSZAHLUNG, Decimal("160.00"), lease_agreement_id=lease),
        ]
        original = _pay(100, PT_NK_VORAUSZAHLUNG, "150.00", month=6, lease=lease, is_reversed=True)
        storno = _pay(
            101, PT_NK_VORAUSZAHLUNG, "150.00", month=6, lease=lease,
            direction="OUT", is_reversal=True,
        )
        correct = _pay(102, PT_NK_VORAUSZAHLUNG, "160.00", month=6, lease=lease)
        result = account_statement(charges, [original, storno, correct])
        # Ist == 160 (the reversed pair is excluded), so balance is exactly 0.
        assert result.ist_total == Decimal("160.00")
        assert result.balance == Decimal("0.00")


# ===========================================================================
# Extra: draft payments do NOT count as Ist (only booked, m6 section 5).
# ===========================================================================
class TestDraftNotCounted:
    def test_draft_payment_excluded_from_ist_and_derived(self):
        lease = _U(21)
        booked = _pay(100, PT_NK_VORAUSZAHLUNG, "150.00", month=6, lease=lease)
        draft = _pay(101, PT_NK_VORAUSZAHLUNG, "999.00", month=6, lease=lease, is_booked=False)
        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        assert derive_advance_total([booked, draft], filt) == Decimal("150.00")

        charges = [ExpectedCharge(2025, 6, PT_NK_VORAUSZAHLUNG, Decimal("150.00"), lease_agreement_id=lease)]
        result = account_statement(charges, [booked, draft])
        assert result.ist_total == Decimal("150.00")


# T23: effective-dated full rates; round each monthly component only once.
class TestGoldenRentChanges:
    @staticmethod
    def change(day, rent="750.00", nk="150.00"):
        return mietkonto.RentChangeInput(day, Decimal(rent), Decimal(nk))

    @staticmethod
    def lease(changes=(), start=date(2026, 1, 1), end=None):
        return LeaseChargeInput(
            _U(21), start, end, Decimal("700.00"), Decimal("150.00"), changes
        )

    def test_march_fifteenth_is_day_exact(self):
        lc = self.lease((self.change(date(2026, 3, 15)),))
        charges = tenant_expected_charges(lc, date(2026, 1, 1), date(2026, 4, 30))
        assert [(c.period_month, c.payment_type, c.amount) for c in charges] == [
            (month, kind, Decimal(amount))
            for month, rent in [(1, "700.00"), (2, "700.00"), (3, "727.42"), (4, "750.00")]
            for kind, amount in [(PT_KALTMIETE, rent), (PT_NK_VORAUSZAHLUNG, "150.00")]
        ]
        assert all(c.lease_agreement_id == lc.lease_agreement_id for c in charges)
        assert all(c.period_year == 2026 and c.days_occupied == c.days_in_month for c in charges)
        assert lc.base_rent == Decimal("700.00")
        assert lc.advance_payment == Decimal("150.00")

    def test_unsorted_history_is_deterministic_and_not_mutated(self):
        changes = (
            self.change(date(2027, 1, 1), "999.00", "999.00"),
            self.change(date(2026, 3, 20), "0.00", "0.00"),
            self.change(date(2025, 12, 1), "600.00", "120.00"),
            self.change(date(2026, 3, 10), "900.00", "180.00"),
        )
        # March: 9*600 + 10*900 + 12*0 = 14400; NK numerator = 2880.
        for history in permutations(changes):
            lc = self.lease(history)
            charges = tenant_expected_charges(lc, date(2026, 3, 1), date(2026, 3, 31))
            assert [c.amount for c in charges] == [Decimal("464.52"), Decimal("92.90")]
            assert lc.rent_changes is history
            assert lc.rent_changes == history
        with pytest.raises(FrozenInstanceError):
            changes[0].base_rent = Decimal("1.00")
        with pytest.raises(FrozenInstanceError):
            lc.rent_changes = ()

    @pytest.mark.parametrize("day", [date(2025, 1, 1), date(2026, 3, 15), date(2027, 1, 1)])
    def test_duplicate_dates_are_rejected_even_outside_period(self, day):
        lc = self.lease((self.change(day), self.change(day, "800.00")))
        with pytest.raises(ValueError, match="[Dd]uplicate|[Dd]oppelt"):
            tenant_expected_charges(lc, date(2026, 3, 1), date(2026, 3, 31))

    @pytest.mark.parametrize(
        "start,end,period_start,period_end,rent,nk,days",
        [
            (date(2026, 3, 10), date(2026, 3, 20), date(2026, 1, 1), date(2026, 12, 31), "258.06", "53.23", 11),
            (date(2026, 1, 1), None, date(2026, 3, 12), date(2026, 3, 18), "164.52", "33.87", 7),
            (date(2026, 3, 15), date(2026, 3, 15), date(2026, 3, 1), date(2026, 3, 31), "24.19", "4.84", 1),
        ],
    )
    def test_lease_and_period_bounds(self, start, end, period_start, period_end, rent, nk, days):
        lc = self.lease((self.change(date(2026, 3, 15)),), start, end)
        charges = tenant_expected_charges(lc, period_start, period_end)
        assert [c.amount for c in charges] == [Decimal(rent), Decimal(nk)]
        assert all(c.days_occupied == days and c.days_in_month == 31 for c in charges)

    @pytest.mark.parametrize(
        "start,end,expected",
        [
            (date(2026, 2, 1), date(2026, 2, 28), ["700.00", "150.00"]),
            (date(2026, 3, 1), date(2026, 3, 1), ["24.19", "5.81"]),
            (date(2026, 3, 31), date(2026, 3, 31), ["25.81", "6.45"]),
            (date(2026, 4, 1), date(2026, 4, 30), ["900.00", "210.00"]),
        ],
    )
    def test_first_and_last_day_and_next_month(self, start, end, expected):
        lc = self.lease((
            self.change(date(2026, 3, 1), "750.00", "180.00"),
            self.change(date(2026, 3, 31), "800.00", "200.00"),
            self.change(date(2026, 4, 1), "900.00", "210.00"),
        ))
        assert [c.amount for c in tenant_expected_charges(lc, start, end)] == [Decimal(a) for a in expected]

    def test_leap_february_change_on_twenty_ninth(self):
        lc = self.lease((
            self.change(date(2024, 2, 15), "750.00", "180.00"),
            self.change(date(2024, 2, 29), "800.00", "200.00"),
        ), start=date(2024, 1, 1))
        charges = tenant_expected_charges(lc, date(2024, 2, 1), date(2024, 2, 29))
        assert [c.amount for c in charges] == [Decimal("727.59"), Decimal("166.21")]
        assert all(c.days_occupied == c.days_in_month == 29 for c in charges)

    def test_outside_lease_and_reversed_period(self):
        lc = self.lease((self.change(date(2026, 3, 15)),), date(2026, 3, 10), date(2026, 3, 20))
        for start, end in [
            (date(2026, 1, 1), date(2026, 3, 9)),
            (date(2026, 3, 21), date(2026, 12, 31)),
            (date(2026, 3, 20), date(2026, 3, 10)),
        ]:
            assert tenant_expected_charges(lc, start, end) == []

    def test_empty_history_keeps_old_positional_constructor(self):
        old = LeaseChargeInput(_U(21), YEAR_START, None, Decimal("700.00"), Decimal("150.00"))
        assert old.rent_changes == ()
        explicit = replace(old, rent_changes=())
        assert tenant_expected_charges(old, YEAR_START, YEAR_END) == tenant_expected_charges(explicit, YEAR_START, YEAR_END)

    def test_redundant_changes_preserve_constant_rate_half_cent_split(self):
        lc = replace(self.lease(), base_rent=Decimal("0.01"), advance_payment=Decimal("0.03"))
        changed = replace(lc, rent_changes=(
            self.change(date(2026, 2, 7), "0.01", "0.03"),
            self.change(date(2026, 2, 10), "0.01", "0.03"),
        ))
        start, end = date(2026, 2, 1), date(2026, 2, 14)
        original = tenant_expected_charges(lc, start, end)
        assert [c.amount for c in original] == [Decimal("0.01"), Decimal("0.02")]
        assert tenant_expected_charges(changed, start, end) == original

    def test_cent_fragments_sum_before_rounding_and_match_daily_oracle(self):
        changes = (
            self.change(date(2026, 3, 11), "0.05", "0.01"),
            self.change(date(2026, 3, 21), "0.02", "0.01"),
        )
        lc = replace(self.lease(changes), base_rent=Decimal("0.02"), advance_payment=Decimal("0.01"))
        charges = tenant_expected_charges(lc, date(2026, 3, 1), date(2026, 3, 31))
        # Segment rounding gives rent 0.04 and NK 0.00, instead of 0.03 / 0.01.
        assert [c.amount for c in charges] == [Decimal("0.03"), Decimal("0.01")]
        for day in range(2, 31):
            if day in (11, 21):
                continue
            varied = replace(lc, rent_changes=changes + (self.change(date(2026, 3, day), "0.01", "0.01"),))
            numerators = [Decimal(0), Decimal(0)]
            for occupied_day in range(1, 32):
                rate = lc
                for change in sorted(varied.rent_changes, key=lambda c: c.valid_from):
                    if change.valid_from <= date(2026, 3, occupied_day):
                        rate = change
                numerators[0] += rate.base_rent
                numerators[1] += rate.advance_payment
            actual = tenant_expected_charges(varied, date(2026, 3, 1), date(2026, 3, 31))
            assert [c.amount for c in actual] == [(n / 31).quantize(Decimal("0.01")) for n in numerators]

    @pytest.mark.parametrize("field", ["base_rent", "advance_payment"])
    @pytest.mark.parametrize("invalid", [1.5, "1.00", Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), Decimal("0.001")])
    def test_rate_validation(self, field, invalid):
        values = dict(valid_from=date(2026, 3, 15), base_rent=Decimal("750.00"), advance_payment=Decimal("150.00"))
        values[field] = invalid
        with pytest.raises((TypeError, ValueError)):
            mietkonto.RentChangeInput(**values)


def test_transferred_owner_installments_keep_the_annual_total():
    from app.engine.types import OwnerPeriodInput

    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('1000.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), YEAR_START, date(2025, 6, 30)),
               OwnerPeriodInput(_U(10), _U(2), date(2025, 7, 1), None)]
    seller = owner_expected_charges(lines, _U(1), YEAR_START, YEAR_END, owner_periods=history)
    buyer = owner_expected_charges(lines, _U(2), YEAR_START, YEAR_END, owner_periods=history)
    assert [c.amount for c in seller] == [Decimal('83.34')] * 4 + [Decimal('83.33')] * 2
    assert [c.amount for c in buyer] == [Decimal('83.33')] * 6
    assert sum(c.amount for c in seller + buyer) == Decimal('1000.00')
    later = owner_expected_charges(lines, _U(2), date(2025, 9, 1), YEAR_END,
        owner_periods=history, plan_start=YEAR_START)
    assert [(c.period_month, c.amount) for c in later] == [(m, Decimal('83.33')) for m in range(9, 13)]


def test_continuing_coowners_keep_their_own_varying_installments_after_successive_transfers():
    from app.engine.types import OwnerPeriodInput

    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('1000.00')),
             OwnerAdvanceChargeInput(_U(3), _U(10), Decimal('500.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), YEAR_START, date(2025, 6, 30), Decimal('2')),
               OwnerPeriodInput(_U(10), _U(2), date(2025, 7, 1), None, Decimal('2')),
               OwnerPeriodInput(_U(10), _U(3), YEAR_START, date(2025, 8, 31), Decimal('1')),
               OwnerPeriodInput(_U(10), _U(4), date(2025, 9, 1), None, Decimal('1'))]
    continuing = owner_expected_charges(lines, _U(3), YEAR_START, YEAR_END, owner_periods=history)
    assert [c.amount for c in continuing] == [Decimal('41.67')] * 8
    for oid, amount in [(2, '83.33'), (4, '41.66')]:
        later = owner_expected_charges(lines, _U(oid), date(2025, 9, 1), YEAR_END,
            owner_periods=history, plan_start=YEAR_START)
        assert [(c.period_month, c.amount) for c in later] == [(m, Decimal(amount)) for m in range(9, 13)]


def test_owner_charges_follow_the_inclusive_transfer_dates_without_moving_other_units():
    from app.engine.types import OwnerPeriodInput
    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('4800.00')),
             OwnerAdvanceChargeInput(_U(3), _U(11), Decimal('2400.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), date(2020, 1, 1), date(2026, 6, 30)),
               OwnerPeriodInput(_U(10), _U(2), date(2026, 7, 1), None),
               OwnerPeriodInput(_U(11), _U(3), date(2020, 1, 1), None)]
    for oid, months, total in [(1, list(range(1, 7)), '2400.00'),
                               (2, list(range(7, 13)), '2400.00'),
                               (3, list(range(1, 13)), '2400.00')]:
        charges = owner_expected_charges(lines, _U(oid), date(2026, 1, 1), date(2026, 12, 31), owner_periods=history)
        assert [c.period_month for c in charges] == months
        assert sum(c.amount for c in charges) == Decimal(total)


def test_owner_charges_keep_a_continuing_coowners_share():
    from app.engine.types import OwnerPeriodInput
    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('3600.00')),
             OwnerAdvanceChargeInput(_U(3), _U(10), Decimal('1200.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), date(2020, 1, 1), date(2026, 6, 30), Decimal('75')),
               OwnerPeriodInput(_U(10), _U(2), date(2026, 7, 1), None, Decimal('75')),
               OwnerPeriodInput(_U(10), _U(3), date(2020, 1, 1), None, Decimal('25'))]
    for oid, total in [(1, '1800.00'), (2, '1800.00'), (3, '1200.00')]:
        charges = owner_expected_charges(lines, _U(oid), date(2026, 1, 1), date(2026, 12, 31), owner_periods=history)
        assert sum(c.amount for c in charges) == Decimal(total)


def test_dated_owner_charges_preserve_frozen_coowner_rounding_after_a_transfer():
    from app.engine.types import OwnerPeriodInput
    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('9000.12')),
             OwnerAdvanceChargeInput(_U(3), _U(10), Decimal('3000.12'))]
    history = [OwnerPeriodInput(_U(10), _U(1), date(2020, 1, 1), date(2026, 6, 30), Decimal('75')),
               OwnerPeriodInput(_U(10), _U(2), date(2026, 7, 1), None, Decimal('75')),
               OwnerPeriodInput(_U(10), _U(3), date(2020, 1, 1), None, Decimal('25'))]
    for oid, monthly, months in [(1, '750.01', 6), (2, '750.01', 6), (3, '250.01', 12)]:
        charges = owner_expected_charges(lines, _U(oid), date(2026, 1, 1), date(2026, 12, 31), owner_periods=history)
        assert len(charges) == months
        assert all(c.amount == Decimal(monthly) for c in charges)


def test_successive_full_coowner_transfers_keep_inherited_frozen_cents():
    from app.engine.types import OwnerPeriodInput
    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('9000.12')),
             OwnerAdvanceChargeInput(_U(3), _U(10), Decimal('3000.12'))]
    history = [OwnerPeriodInput(_U(10), _U(1), date(2020, 1, 1), date(2026, 6, 30), Decimal('75')),
               OwnerPeriodInput(_U(10), _U(2), date(2026, 7, 1), None, Decimal('75')),
               OwnerPeriodInput(_U(10), _U(3), date(2020, 1, 1), date(2026, 8, 31), Decimal('25')),
               OwnerPeriodInput(_U(10), _U(4), date(2026, 9, 1), None, Decimal('25'))]
    for oid, monthly, months in [(2, '750.01', 6), (4, '250.01', 4)]:
        charges = owner_expected_charges(lines, _U(oid), date(2026, 1, 1), date(2026, 12, 31), owner_periods=history)
        assert len(charges) == months
        assert all(c.amount == Decimal(monthly) for c in charges)


def test_a_later_ledger_window_replays_transfers_from_the_plan_start():
    from app.engine.types import OwnerPeriodInput
    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('4800.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), date(2020, 1, 1), date(2026, 6, 30)),
               OwnerPeriodInput(_U(10), _U(2), date(2026, 7, 1), None)]
    charges = owner_expected_charges(lines, _U(2), date(2026, 9, 1), date(2026, 12, 31),
        owner_periods=history, plan_start=date(2026, 1, 1))
    assert [(c.period_month, c.amount) for c in charges] == [(m, Decimal('400.00')) for m in range(9, 13)]


@pytest.mark.parametrize('owner,monthly,months', [(1, '0.01', 1), (2, '0.00', 0), (3, '0.00', 0)])
def test_a_zero_rate_coowner_passes_the_real_plan_rate_to_the_successor(owner, monthly, months):
    from app.engine.types import OwnerPeriodInput, PropertyInput, UnitInput, WirtschaftsplanInput
    from app.engine.wirtschaftsplan import compute_wirtschaftsplan

    history = [OwnerPeriodInput(_U(10), _U(1), YEAR_START, None, Decimal('0.5')),
               OwnerPeriodInput(_U(10), _U(2), YEAR_START, date(2025, 6, 30), Decimal('0.5')),
               OwnerPeriodInput(_U(10), _U(3), date(2025, 7, 1), None, Decimal('0.5'))]
    plan = compute_wirtschaftsplan(WirtschaftsplanInput(
        plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(_U(20), 'One-cent WEG', 'WEG'),
        units=(UnitInput(_U(10), '1', 'WOHNUNG', mea=Decimal('1000')),),
        owner_periods=tuple(history), planned_costs=(), reserve_contribution_total=Decimal('0.01')))
    assert [(o.owner_profile_id, o.annual_advance, o.monthly_amount) for o in plan.owners] == [
        (_U(1), Decimal('0.01'), Decimal('0.01')), (_U(2), Decimal('0.00'), Decimal('0.00'))]
    lines = [OwnerAdvanceChargeInput(o.owner_profile_id, o.unit_id, o.annual_advance) for o in plan.owners]
    charges = owner_expected_charges(lines, _U(owner), YEAR_START, YEAR_END,
        owner_periods=history, plan_start=YEAR_START)
    assert len(charges) == months
    assert [c.period_month for c in charges] == list(range(1, months + 1))
    assert all(c.amount == Decimal(monthly) for c in charges)


@pytest.mark.parametrize('owner', [1, 2])
def test_a_continuing_coowner_can_buy_the_whole_departing_share(owner):
    from app.engine.types import OwnerPeriodInput

    lines = [OwnerAdvanceChargeInput(_U(1), _U(10), Decimal('3600.00')),
             OwnerAdvanceChargeInput(_U(2), _U(10), Decimal('1200.00'))]
    history = [OwnerPeriodInput(_U(10), _U(1), YEAR_START, date(2025, 6, 30), Decimal('75')),
               OwnerPeriodInput(_U(10), _U(2), YEAR_START, date(2025, 6, 30), Decimal('25')),
               OwnerPeriodInput(_U(10), _U(1), date(2025, 7, 1), None, Decimal('100'))]
    charges = owner_expected_charges(lines, _U(owner), YEAR_START, YEAR_END,
        owner_periods=history, plan_start=YEAR_START)
    expected = [(m, Decimal('300.00') if owner == 1 else Decimal('100.00')) for m in range(1, 7)]
    if owner == 1:
        expected.extend((m, Decimal('400.00')) for m in range(7, 13))
    assert [(c.period_month, c.amount) for c in charges] == expected


def test_a_departing_share_without_an_unambiguous_buyer_is_refused():
    from app.engine.types import OwnerPeriodInput

    lines = [OwnerAdvanceChargeInput(_U(oid), _U(10), Decimal('1200.00')) for oid in (1, 2, 3)]
    history = [OwnerPeriodInput(_U(10), _U(oid), YEAR_START,
        date(2025, 6, 30) if oid == 3 else None, Decimal('1')) for oid in (1, 2, 3)]
    with pytest.raises(ValueError, match='successors'):
        owner_expected_charges(lines, _U(1), YEAR_START, YEAR_END, owner_periods=history)


def test_owner_due_split_keeps_full_balances_signed_credit_and_levy_dates():
    from app.engine.dunning import find_overdue_items, assemble_dunning
    from app.engine.mietkonto import special_levy_expected_charges

    owner = _U(1)
    charges = owner_expected_charges([OwnerAdvanceChargeInput(owner, _U(10), Decimal('19200.12'))],
        owner, date(2026, 7, 1), date(2026, 8, 31), monthly_due_day=3)
    assert [c.due_date for c in charges] == [date(2026, 7, 3), date(2026, 8, 3)]
    charges += special_levy_expected_charges([(date(2026, 7, 4), Decimal('500.00'))],
        owner, date(2026, 7, 1), date(2026, 8, 31))
    payments = [_pay(1, PT_HAUSGELD_VORSCHUSS, '1700.01', month=8, year=2026, owner=owner)]
    before = account_statement(charges, payments, as_of=date(2026, 7, 2))
    after = account_statement(charges, payments, as_of=date(2026, 7, 4))
    assert before.balance == after.balance == Decimal('2000.01')
    assert before.due_balance == Decimal('0.00')
    assert before.not_yet_due_balance == Decimal('2000.01')
    assert after.due_balance == Decimal('2100.01')
    assert after.not_yet_due_balance == Decimal('-100.00')
    assert find_overdue_items(list(before.open_items), date(2026, 7, 2), current_year=2026) == []
    overdue = find_overdue_items(list(after.open_items), date(2026, 7, 4), current_year=2026)
    assert len(overdue) == 1
    notice = assemble_dunning(overdue, 0, date(2026, 7, 4))
    assert notice.items_snapshot()[0]['due_date'] == '2026-07-03'



@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
@pytest.mark.parametrize("july_refund", [False, True])
def test_extending_a_lease_preserves_the_non_refund_credit_floor(ptype, july_refund):
    receipt = _pay(1, ptype, "50.00", lease=_U(50))
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))
    june_end = date(2025, 6, 30)
    frozen = mietkonto.derive_advance_credits_for_period(
        [receipt], filt, YEAR_START, june_end, lease_start=YEAR_START, lease_end=june_end,
    )
    assert [credit.amount for credit in frozen] == [Decimal("50.00")]

    payments = [receipt]
    if july_refund:
        payments.append(_pay(2, ptype, "10.00", month=7, lease=_U(50), direction="OUT"))
    july_start, september_end = date(2025, 7, 1), date(2025, 9, 30)
    summer = mietkonto.derive_advance_credits_for_period(
        payments, filt, july_start, september_end, lease_start=YEAR_START,
        lease_end=YEAR_END, finalized_credits=frozen,
    )
    autumn = mietkonto.derive_advance_credits_for_period(
        payments, filt, date(2025, 10, 1), YEAR_END, lease_start=YEAR_START,
        lease_end=YEAR_END, finalized_credits=frozen + summer,
    )
    assert [credit.amount for credit in summer + autumn if credit.month is None] == [Decimal("0.00")] * 2
    if july_refund:
        assert [credit.amount for credit in summer if credit.month == 7] == [Decimal("-10.00")]


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
@pytest.mark.parametrize("direction,frozen_amount,expected", [
    ("IN", "24.96", "0.00"),
    ("OUT", "-24.96", "24.96"),
])
def test_reversal_after_finalization_preserves_the_frozen_credit_policy(ptype, direction, frozen_amount, expected):
    payment = _pay(1, ptype, "50.00", lease=_U(50), direction=direction)
    filt = AdvanceFilter(frozenset({ptype}), 2025, _U(50))
    june_end = date(2025, 6, 30)
    frozen = mietkonto.derive_advance_credits_for_period([payment], filt, YEAR_START, june_end)
    assert [credit.amount for credit in frozen] == [Decimal(frozen_amount)]
    reversal_direction = "OUT" if direction == "IN" else "IN"
    payments = [replace(payment, is_reversed=True),
                replace(payment, payment_id=_U(2), direction=reversal_direction, is_reversal=True)]

    assert mietkonto.derive_advance_total_for_period(
        payments, filt, date(2025, 7, 1), YEAR_END, finalized_credits=frozen,
    ) == Decimal(expected)


@pytest.mark.parametrize("ptype", [PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
def test_reversing_a_refund_after_a_zero_credit_preserves_the_full_remaining_advance(ptype):
    lease = _U(50)
    receipt = _pay(1, ptype, "50.00", lease=lease)
    refund = _pay(2, ptype, "50.00", lease=lease, direction="OUT")
    filt = AdvanceFilter(frozenset({ptype}), 2025, lease)
    june_end = date(2025, 6, 30)
    frozen = mietkonto.derive_advance_credits_for_period([receipt, refund], filt, YEAR_START, june_end)

    payments = [receipt, replace(refund, is_reversed=True),
                replace(refund, payment_id=_U(3), direction="IN", is_reversal=True)]
    assert mietkonto.derive_advance_total_for_period(
        payments, filt, date(2025, 7, 1), YEAR_END, finalized_credits=frozen,
    ) == Decimal("50.00")
    assert frozen == (mietkonto.AdvanceCredit(2025, None, YEAR_START, june_end, Decimal("0.00")),)


# ===========================================================================
# #602: a plan shorter than twelve months charges its WHOLE planned amount.
#   One instalment per calendar month the plan period touches (at most twelve),
#   decided by app.engine.periods.plan_instalment_count -- the same number the
#   Wirtschaftsplan engine splits the annual advance into. Expected values are
#   hand-computed: 3,000.00 over July..September is 3 x 1,000.00, not 3 x 250.00.
# ===========================================================================
def _short_plan_charges(amount, start, end, *, history=None, owner=_U(31), unit=_U(11),
                        window=None):
    lines = [OwnerAdvanceChargeInput(owner, unit, Decimal(amount))]
    first, last = window or (start, end)
    return owner_expected_charges(lines, owner, first, last, owner_periods=history,
                                  plan_start=start, plan_end=end)


def _months(charges):
    return [(c.period_year, c.period_month, str(c.amount)) for c in charges]


@pytest.mark.parametrize('with_history', [False, True])
@pytest.mark.parametrize('start,end,amount,expected', [
    # the issue: 3,000.00 over three months
    (date(2025, 7, 1), date(2025, 9, 30), '3000.00',
     [(2025, 7, '1000.00'), (2025, 8, '1000.00'), (2025, 9, '1000.00')]),
    # one month charges everything at once
    (date(2025, 7, 1), date(2025, 7, 31), '3000.00', [(2025, 7, '3000.00')]),
    # an amount that does not divide: the spare cents go to the first months
    (date(2025, 7, 1), date(2025, 9, 30), '1000.00',
     [(2025, 7, '333.34'), (2025, 8, '333.33'), (2025, 9, '333.33')]),
    (date(2025, 1, 1), date(2025, 5, 31), '1000.01',
     [(2025, 1, '200.01')] + [(2025, m, '200.00') for m in range(2, 6)]),
    (date(2025, 1, 1), date(2025, 11, 30), '1000.00',
     [(2025, m, '90.91') for m in range(1, 11)] + [(2025, 11, '90.90')]),
    # a year end inside the plan
    (date(2025, 11, 1), date(2026, 1, 31), '2500.00',
     [(2025, 11, '833.34'), (2025, 12, '833.33'), (2026, 1, '833.33')]),
    # a first and a last month that are only partly covered are charged as whole months
    (date(2025, 7, 15), date(2025, 9, 10), '3000.00',
     [(2025, 7, '1000.00'), (2025, 8, '1000.00'), (2025, 9, '1000.00')]),
    # twelve months from the 15th touch thirteen: twelve instalments, none for the thirteenth
    (date(2025, 7, 15), date(2026, 7, 14), '12000.00',
     [(2025, m, '1000.00') for m in range(7, 13)] + [(2026, m, '1000.00') for m in range(1, 7)]),
    # a plan of twelve months keeps today's instalments
    (date(2025, 1, 1), date(2025, 12, 31), '1000.00',
     [(2025, m, '83.34') for m in range(1, 5)] + [(2025, m, '83.33') for m in range(5, 13)]),
])
def test_a_short_plan_is_charged_in_full_in_its_months(start, end, amount, expected, with_history):
    from app.engine.types import OwnerPeriodInput

    history = [OwnerPeriodInput(_U(11), _U(31), date(2020, 1, 1), None)] if with_history else None
    charges = _short_plan_charges(amount, start, end, history=history)
    assert _months(charges) == expected
    assert sum(c.amount for c in charges) == Decimal(amount)


@pytest.mark.parametrize('window,expected', [
    ((date(2025, 8, 1), date(2025, 8, 31)), [(2025, 8, '333.33')]),
    ((date(2025, 9, 1), date(2025, 9, 30)), [(2025, 9, '333.33')]),
    # a window that runs past the plan end adds no instalment
    ((date(2025, 7, 1), date(2025, 12, 31)),
     [(2025, 7, '333.34'), (2025, 8, '333.33'), (2025, 9, '333.33')]),
])
def test_the_instalment_count_belongs_to_the_plan_not_to_the_reporting_window(window, expected):
    from app.engine.types import OwnerPeriodInput

    history = [OwnerPeriodInput(_U(11), _U(31), date(2020, 1, 1), None)]
    for owner_periods in (None, history):
        charges = _short_plan_charges('1000.00', date(2025, 7, 1), date(2025, 9, 30),
                                      history=owner_periods, window=window)
        assert _months(charges) == expected


def test_without_a_plan_end_the_plan_keeps_its_twelve_instalments():
    # Unknown is not "short": a caller that cannot name the plan end gets today's twelve
    # instalments, 3000.00 / 12 = 250.00, and nothing is silently charged in full.
    lines = [OwnerAdvanceChargeInput(_U(31), _U(11), Decimal('3000.00'))]
    charges = owner_expected_charges(lines, _U(31), date(2025, 7, 1), date(2025, 9, 30),
                                     plan_start=date(2025, 7, 1))
    assert _months(charges) == [(2025, m, '250.00') for m in (7, 8, 9)]


@pytest.mark.parametrize('with_history', [False, True])
def test_a_zero_short_plan_charges_nothing(with_history):
    from app.engine.types import OwnerPeriodInput

    history = [OwnerPeriodInput(_U(11), _U(31), date(2020, 1, 1), None)] if with_history else None
    assert _short_plan_charges('0.00', date(2025, 7, 1), date(2025, 9, 30), history=history) == []


@pytest.mark.parametrize('amount,expected', [
    # Positive: the spare cents go to the first instalments (largest remainder, rounded down).
    ('1000.00', ['333.34', '333.33', '333.33']),
    ('1000.01', ['333.34', '333.34', '333.33']),
    # Negative (a credit): the same rule, floor and then the spare cents to the first
    # instalments -- not mirrored in size: the first instalments are the smaller credits.
    ('-1000.00', ['-333.33', '-333.33', '-333.34']),
    ('-1000.01', ['-333.33', '-333.34', '-333.34']),
])
def test_the_spare_cents_of_a_short_plan_go_to_the_first_instalments_in_order(amount, expected):
    charges = _short_plan_charges(amount, date(2025, 7, 1), date(2025, 9, 30))
    assert [c.amount for c in charges] == [Decimal(value) for value in expected]
    assert sum(c.amount for c in charges) == Decimal(amount)


@pytest.mark.parametrize('with_history', [False, True])
def test_an_owner_of_two_units_is_charged_the_sum_of_both_short_instalments(with_history):
    from app.engine.types import OwnerPeriodInput

    owner = _U(31)
    lines = [OwnerAdvanceChargeInput(owner, _U(11), Decimal('3000.00')),
             OwnerAdvanceChargeInput(owner, _U(12), Decimal('1000.00'))]
    history = [OwnerPeriodInput(_U(11), owner, date(2020, 1, 1), None),
               OwnerPeriodInput(_U(12), owner, date(2020, 1, 1), None)] if with_history else None
    charges = owner_expected_charges(lines, owner, date(2025, 7, 1), date(2025, 9, 30),
                                     owner_periods=history, plan_start=date(2025, 7, 1),
                                     plan_end=date(2025, 9, 30))
    assert _months(charges) == [(2025, 7, '1333.34'), (2025, 8, '1333.33'), (2025, 9, '1333.33')]
    assert sum(c.amount for c in charges) == Decimal('4000.00')


@pytest.mark.parametrize('start,end', [
    (date(2025, 7, 1), date(2025, 9, 30)),
    (date(2025, 11, 15), date(2026, 2, 14)),
    (date(2025, 7, 15), date(2026, 7, 14)),
    (date(2025, 1, 1), date(2025, 12, 31)),
])
def test_the_ledger_charges_the_instalments_the_plan_shows(start, end):
    from app.engine.periods import plan_instalment_count
    from app.engine.types import (
        OwnerPeriodInput, PlannedCostInput, PropertyInput, UnitInput, WirtschaftsplanInput,
    )
    from app.engine.wirtschaftsplan import compute_wirtschaftsplan

    units = tuple(UnitInput(_U(10 + n), str(n), 'WOHNUNG', mea=Decimal(mea))
                  for n, mea in ((1, '500'), (2, '300'), (3, '200')))
    history = [OwnerPeriodInput(_U(10 + n), _U(30 + n), date(2020, 1, 1), None) for n in (1, 2, 3)]
    plan = compute_wirtschaftsplan(WirtschaftsplanInput(
        plan_year=start.year, period_start=start, period_end=end,
        property=PropertyInput(_U(20), 'WEG', 'WEG'), units=units, owner_periods=tuple(history),
        planned_costs=(PlannedCostInput(_U(91), 'HEIZUNG', 'Heizung', Decimal('7777.77'), 'MEA',
                                        'UMLAGEFAEHIG'),),
        reserve_contribution_total=Decimal('1234.56')))
    count = plan_instalment_count(start, end)
    lines = [OwnerAdvanceChargeInput(o.owner_profile_id, o.unit_id, o.annual_advance)
             for o in plan.owners]
    ledger_total = Decimal('0.00')
    for o in plan.owners:
        assert len(o.monthly_rates) == count
        for owner_periods in (None, history):
            charges = owner_expected_charges(lines, o.owner_profile_id, start, end,
                owner_periods=owner_periods, plan_start=start, plan_end=end)
            assert [c.amount for c in charges] == list(o.monthly_rates)
        ledger_total += sum(c.amount for c in charges)
    # Everything the owners are charged is exactly what the plan resolved.
    assert ledger_total == plan.total_advance_volume == Decimal('9012.33')


def test_a_transfer_inside_a_short_plan_splits_the_instalment_not_a_twelfth():
    from app.engine.types import OwnerPeriodInput

    unit, karl, lena = _U(10), _U(1), _U(2)
    lines = [OwnerAdvanceChargeInput(karl, unit, Decimal('3000.00'))]
    start, end = date(2025, 7, 1), date(2025, 9, 30)

    def charged(owner, sale_day):
        history = [OwnerPeriodInput(unit, karl, date(2020, 1, 1), date.fromordinal(sale_day.toordinal() - 1)),
                   OwnerPeriodInput(unit, lena, sale_day, None)]
        return owner_expected_charges(lines, owner, start, end, owner_periods=history,
                                      plan_start=start, plan_end=end)

    # Sold with effect from 16 August: August 1,000.00 splits by owner days, 15 : 16 of 31.
    karl_charges, lena_charges = charged(karl, date(2025, 8, 16)), charged(lena, date(2025, 8, 16))
    assert _months(karl_charges) == [(2025, 7, '1000.00'), (2025, 8, '483.87')]
    assert _months(lena_charges) == [(2025, 8, '516.13'), (2025, 9, '1000.00')]
    assert sum(c.amount for c in karl_charges + lena_charges) == Decimal('3000.00')
    # Sold with effect from 1 August: the whole of August goes to the buyer.
    assert _months(charged(karl, date(2025, 8, 1))) == [(2025, 7, '1000.00')]
    assert _months(charged(lena, date(2025, 8, 1))) == [(2025, 8, '1000.00'), (2025, 9, '1000.00')]


def test_every_continuing_coowner_of_a_short_plan_keeps_the_cents_of_the_plan_line():
    from app.engine.types import OwnerPeriodInput
    from app.services.payment_service import dated_plan_soll

    # #601 review: lines 1,500.01 (Anna) and 1,499.99 (Bernd), 01.07.-30.09.2025; Anna sells to
    # Carla with effect from 16 August. Bernd did not sell and is charged exactly his line.
    unit, anna, bernd, carla = _U(10), _U(1), _U(2), _U(3)
    lines = [OwnerAdvanceChargeInput(anna, unit, Decimal('1500.01')),
             OwnerAdvanceChargeInput(bernd, unit, Decimal('1499.99'))]
    history = [OwnerPeriodInput(unit, anna, date(2020, 1, 1), date(2025, 8, 15), Decimal('50')),
               OwnerPeriodInput(unit, bernd, date(2020, 1, 1), None, Decimal('50')),
               OwnerPeriodInput(unit, carla, date(2025, 8, 16), None, Decimal('50'))]
    start, end = date(2025, 7, 1), date(2025, 9, 30)
    charges = {owner: owner_expected_charges(lines, owner, start, end, owner_periods=history,
                                             plan_start=start, plan_end=end)
               for owner in (anna, bernd, carla)}
    assert _months(charges[bernd]) == [(2025, 7, '500.00'), (2025, 8, '500.00'), (2025, 9, '499.99')]
    assert sum(c.amount for c in charges[anna] + charges[carla]) == Decimal('1500.01')
    # The settlement divides each line by these dated charges and now returns them unchanged.
    shares = {(unit, owner): (next((ln.annual_amount for ln in lines if ln.owner_profile_id == owner),
                                   Decimal('0.00')), sum(c.amount for c in rows))
              for owner, rows in charges.items()}
    soll = dated_plan_soll(shares)
    assert soll[bernd] == Decimal('1499.99')
    assert {owner: sum(c.amount for c in rows) for owner, rows in charges.items()} == soll
    assert sum(soll.values()) == Decimal('3000.00')


# ===========================================================================
# #662: owners outside the plan period do not share its first and last instalment.
#   The instalment of a month the plan starts or ends in is shared only by the
#   days of that month INSIDE the plan period; its amount stays whole (#602).
#   Plan 15.07.-10.09.2026, 3,000.00 = 3 x 1,000.00. Karl owns until the day before
#   the sale, Lena from the sale day; the line is Karl's. Hand-computed:
#     first instalment: 15.07.-31.07. = 17 days; last: 01.09.-10.09. = 10 days.
#     Shares are weighted rate x owner days and rounded by the engine's own
#     largest-remainder rule (floor to the cent, spare cents to the largest
#     remainder, ties by larger share, then by owner id).
# ===========================================================================
_PLAN_START, _PLAN_END = date(2026, 7, 15), date(2026, 9, 10)
_KARL, _LENA, _MIA, _UNIT = _U(1), _U(2), _U(3), _U(10)


def _after(day):
    return date.fromordinal(day.toordinal() - 1)


def _sale_charges(amount, sale_day, owner, *, start=_PLAN_START, end=_PLAN_END):
    from app.engine.types import OwnerPeriodInput

    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal(amount))]
    history = [OwnerPeriodInput(_UNIT, _KARL, date(2020, 1, 1), _after(sale_day)),
               OwnerPeriodInput(_UNIT, _LENA, sale_day, None)]
    return owner_expected_charges(lines, owner, start, end, owner_periods=history,
                                  plan_start=start, plan_end=end)


def _amounts(charges):
    return [(c.period_month, str(c.amount)) for c in charges]


_ALL_THREE = [(7, '1000.00'), (8, '1000.00'), (9, '1000.00')]


@pytest.mark.parametrize('sale_day,karl,lena', [
    # The issue: sold 10.07., before the plan starts: the seller owned nothing while the plan ran.
    (date(2026, 7, 10), [], _ALL_THREE),
    (date(2026, 7, 1), [], _ALL_THREE),
    (date(2026, 6, 20), [], _ALL_THREE),
    # Sold on the plan start day itself: the buyer owns every plan day.
    (date(2026, 7, 15), [], _ALL_THREE),
    # Sold 16.07.: Karl owns 15.07. only, 1 of 17 days = 58.8235 -> 58.82; Lena 941.1764 -> 941.17,
    # and the spare cent goes to the larger remainder (Lena): 941.18.
    (date(2026, 7, 16), [(7, '58.82')], [(7, '941.18'), (8, '1000.00'), (9, '1000.00')]),
    # Sold 20.07. (the issue's user check): Karl 15.-19. = 5 of 17 days = 294.1176 -> 294.11,
    # Lena 12 of 17 = 705.8823 -> 705.88; the spare cent goes to the larger remainder (Karl).
    (date(2026, 7, 20), [(7, '294.12')], [(7, '705.88'), (8, '1000.00'), (9, '1000.00')]),
    # Sold 31.07.: Lena owns the last day only, 1 of 17 days.
    (date(2026, 7, 31), [(7, '941.18')], [(7, '58.82'), (8, '1000.00'), (9, '1000.00')]),
    # Sold 01.08.: the whole of August on, the first instalment stays with the seller.
    (date(2026, 8, 1), [(7, '1000.00')], [(8, '1000.00'), (9, '1000.00')]),
    # Sold 05.09. inside the last month: 01.-04.09. = 4 of 10 plan days -> 400.00, 05.-10.09. -> 600.00.
    (date(2026, 9, 5), [(7, '1000.00'), (8, '1000.00'), (9, '400.00')], [(9, '600.00')]),
    # Sold on the plan end day 10.09.: Lena owns 1 of 10 days.
    (date(2026, 9, 10), [(7, '1000.00'), (8, '1000.00'), (9, '900.00')], [(9, '100.00')]),
    # Sold the day after the plan end, and later: the seller owned every plan day.
    (date(2026, 9, 11), _ALL_THREE, []),
    (date(2026, 9, 20), _ALL_THREE, []),
    (date(2026, 10, 1), _ALL_THREE, []),
])
def test_owners_outside_the_plan_period_do_not_share_its_first_and_last_instalment(sale_day, karl, lena):
    karl_charges = _sale_charges('3000.00', sale_day, _KARL)
    lena_charges = _sale_charges('3000.00', sale_day, _LENA)
    assert _amounts(karl_charges) == karl
    assert _amounts(lena_charges) == lena
    # The instalment is never made larger or smaller by who shares it.
    by_month = {}
    for charge in karl_charges + lena_charges:
        by_month[charge.period_month] = by_month.get(charge.period_month, Decimal('0.00')) + charge.amount
    assert by_month == {7: Decimal('1000.00'), 8: Decimal('1000.00'), 9: Decimal('1000.00')}


@pytest.mark.parametrize('amount', ['3000.00', '1000.01', '1000.00', '0.01', '0.00'])
def test_the_owners_of_every_month_sum_to_the_instalment_on_every_sale_day(amount):
    from datetime import timedelta

    instalments = _amounts(_short_plan_charges(amount, _PLAN_START, _PLAN_END))
    day = date(2026, 6, 1)
    while day <= date(2026, 10, 15):
        totals = {}
        for owner in (_KARL, _LENA):
            for charge in _sale_charges(amount, day, owner):
                totals[charge.period_month] = totals.get(charge.period_month, Decimal('0.00')) + charge.amount
        assert [(month, str(total)) for month, total in sorted(totals.items())] == instalments, day
        day += timedelta(days=1)


def test_three_owners_in_the_first_month_share_only_its_plan_days():
    from app.engine.types import OwnerPeriodInput

    # Karl until 19.07., Lena 20.-24.07., Mia from 25.07.: 5 + 5 + 7 = 17 plan days of July.
    # 1,000.00 x 5/17 = 294.1176 (twice), x 7/17 = 411.7647; floors 294.11 + 294.11 + 411.76 =
    # 999.98: two spare cents go to the larger remainders, the two equal ones, i.e. both.
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('3000.00'))]
    history = [OwnerPeriodInput(_UNIT, _KARL, date(2020, 1, 1), date(2026, 7, 19)),
               OwnerPeriodInput(_UNIT, _LENA, date(2026, 7, 20), date(2026, 7, 24)),
               OwnerPeriodInput(_UNIT, _MIA, date(2026, 7, 25), None)]
    charges = {owner: owner_expected_charges(lines, owner, _PLAN_START, _PLAN_END,
                                             owner_periods=history, plan_start=_PLAN_START,
                                             plan_end=_PLAN_END)
               for owner in (_KARL, _LENA, _MIA)}
    assert _amounts(charges[_KARL]) == [(7, '294.12')]
    assert _amounts(charges[_LENA]) == [(7, '294.12')]
    assert _amounts(charges[_MIA]) == [(7, '411.76'), (8, '1000.00'), (9, '1000.00')]
    assert sum(c.amount for rows in charges.values() for c in rows) == Decimal('3000.00')


@pytest.mark.parametrize('sale_day,anna,carla', [
    # Anna's share of the plan sold 10.07., before the plan: Carla owes it from the first instalment.
    (date(2026, 7, 10), [], [(7, '500.00'), (8, '500.00'), (9, '500.00')]),
    # Sold 20.07.: July 1,000.00 over Anna 500 x 5, Bernd 500 x 17, Carla 500 x 12 plan days:
    # 147.0588 / 500.00 / 352.9411 -> the spare cent goes to Anna (larger remainder): 147.06.
    (date(2026, 7, 20), [(7, '147.06')], [(7, '352.94'), (8, '500.00'), (9, '500.00')]),
    # Sold 05.09. inside the last month: Anna 500 x 4, Bernd 500 x 10, Carla 500 x 6 of the 10 days.
    (date(2026, 9, 5), [(7, '500.00'), (8, '500.00'), (9, '200.00')], [(9, '300.00')]),
    # Sold 20.09., after the plan end: Anna keeps her share of every instalment.
    (date(2026, 9, 20), [(7, '500.00'), (8, '500.00'), (9, '500.00')], []),
])
def test_a_coowner_selling_around_the_plan_edges_leaves_the_other_one_untouched(sale_day, anna, carla):
    from app.engine.types import OwnerPeriodInput

    anna_id, bernd, carla_id = _U(1), _U(2), _U(3)
    lines = [OwnerAdvanceChargeInput(anna_id, _UNIT, Decimal('1500.00')),
             OwnerAdvanceChargeInput(bernd, _UNIT, Decimal('1500.00'))]
    history = [OwnerPeriodInput(_UNIT, anna_id, date(2020, 1, 1), _after(sale_day), Decimal('50')),
               OwnerPeriodInput(_UNIT, bernd, date(2020, 1, 1), None, Decimal('50')),
               OwnerPeriodInput(_UNIT, carla_id, sale_day, None, Decimal('50'))]
    charges = {owner: owner_expected_charges(lines, owner, _PLAN_START, _PLAN_END,
                                             owner_periods=history, plan_start=_PLAN_START,
                                             plan_end=_PLAN_END)
               for owner in (anna_id, bernd, carla_id)}
    assert _amounts(charges[anna_id]) == anna
    assert _amounts(charges[carla_id]) == carla
    # The continuing co-owner keeps exactly the instalments of the plan line, the unit its total.
    assert _amounts(charges[bernd]) == [(7, '500.00'), (8, '500.00'), (9, '500.00')]
    assert sum(c.amount for rows in charges.values() for c in rows) == Decimal('3000.00')


@pytest.mark.parametrize('sale_day,karl,lena', [
    # A plan inside one month is the first and the last month at once: 15.-20.07. = 6 days.
    (date(2026, 7, 10), [], [(7, '3000.00')]),
    (date(2026, 7, 15), [], [(7, '3000.00')]),
    (date(2026, 7, 17), [(7, '1000.00')], [(7, '2000.00')]),
    (date(2026, 7, 20), [(7, '2500.00')], [(7, '500.00')]),
    (date(2026, 7, 21), [(7, '3000.00')], []),
    (date(2026, 7, 25), [(7, '3000.00')], []),
])
def test_a_plan_inside_one_month_shares_its_only_instalment_by_its_own_days(sale_day, karl, lena):
    start, end = date(2026, 7, 15), date(2026, 7, 20)
    assert _amounts(_sale_charges('3000.00', sale_day, _KARL, start=start, end=end)) == karl
    assert _amounts(_sale_charges('3000.00', sale_day, _LENA, start=start, end=end)) == lena


@pytest.mark.parametrize('sale_day,karl,lena', [
    # A plan from the 1st to the last day of its months: nothing outside the plan to clamp,
    # the owner days of the first and last month are the calendar days as before (#601).
    (date(2026, 7, 10), [(7, '290.32')], [(7, '709.68'), (8, '1000.00'), (9, '1000.00')]),
    (date(2026, 7, 1), [], _ALL_THREE),
    # Sold 22.09.: Karl owns 21 of the 30 days of September, Lena 9.
    (date(2026, 9, 22), [(7, '1000.00'), (8, '1000.00'), (9, '700.00')], [(9, '300.00')]),
])
def test_a_plan_from_the_first_to_the_last_day_of_its_months_keeps_the_calendar_day_split(
        sale_day, karl, lena):
    start, end = date(2026, 7, 1), date(2026, 9, 30)
    assert _amounts(_sale_charges('3000.00', sale_day, _KARL, start=start, end=end)) == karl
    assert _amounts(_sale_charges('3000.00', sale_day, _LENA, start=start, end=end)) == lena


@pytest.mark.parametrize('sale_day,karl,lena', [
    # 12 instalments July 2026..June 2027 over a plan of 15.07.2026-14.07.2027 (13 touched months):
    # the first month is clamped to the 15th; the thirteenth has no instalment, so a sale in it
    # changes nothing, and the last instalment (June) is a whole month.
    (date(2026, 7, 5), [], [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)]),
    (date(2026, 7, 20), [(7, '294.12')],
     [(7, '705.88')] + [(m, '1000.00') for m in (8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)]),
    (date(2027, 7, 5), [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)], []),
    (date(2027, 6, 16), [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5)] + [(6, '500.00')],
     [(6, '500.00')]),
])
def test_a_twelve_month_plan_from_the_15th_clamps_only_its_first_instalment(sale_day, karl, lena):
    start, end = date(2026, 7, 15), date(2027, 7, 14)
    assert _amounts(_sale_charges('12000.00', sale_day, _KARL, start=start, end=end)) == karl
    assert _amounts(_sale_charges('12000.00', sale_day, _LENA, start=start, end=end)) == lena


def test_payments_of_other_accounting_scopes_count_like_any_payment_and_are_summed_up():
    """#803: 600.00 rent owed in June; 100.00 and 900.00 paid, the 900.00 into another scope, 150.00 paid back there."""
    lease = LeaseChargeInput(uuid.UUID(int=803), date(2025, 1, 1), None, Decimal('600'), Decimal('0'))
    charges = tenant_expected_charges(lease, date(2025, 6, 1), date(2025, 6, 30))

    def paid(amount, direction='IN', **kwargs):
        return PaymentInput(None if kwargs.get('other_scope') else uuid.uuid4(), PT_KALTMIETE, direction, Decimal(amount),
                            2025, 6, **kwargs)

    own = paid('100.00')
    elsewhere = [paid('900.00', other_scope=True), paid('150.00', 'OUT', other_scope=True)]
    result = account_statement(charges, [own, *elsewhere])
    # Soll 600.00; Ist 100.00 + 900.00 - 150.00 = 850.00, of which 750.00 came from the other scope.
    assert (result.soll_total, result.ist_total, result.balance, result.other_scope_ist) == (
        Decimal('600.00'), Decimal('850.00'), Decimal('-250.00'), Decimal('750.00'))
    assert [(item.ist, item.open_amount) for item in result.open_items if item.payment_type == PT_KALTMIETE] == [
        (Decimal('850.00'), Decimal('-250.00'))]
    # The same payments without the mark give the same statement but no summed amount.
    unmarked = account_statement(charges, [own, *(replace(p, other_scope=False) for p in elsewhere)])
    assert replace(result, other_scope_ist=None) == unmarked
    # Reversed payments, reversals and drafts of another scope are not counted, and without any there is no amount.
    uncounted = [replace(elsewhere[0], is_reversed=True), replace(elsewhere[0], is_reversal=True),
                 replace(elsewhere[0], is_booked=False)]
    assert account_statement(charges, [own, *uncounted]).other_scope_ist is None
    assert account_statement(charges, [own]).other_scope_ist is None


def _twelve_advances(ptype=PT_NK_VORAUSZAHLUNG, lease=None):
    return [_pay(month, ptype, "100.00", month=month, lease=lease or _U(805)) for month in range(1, 13)]


def test_statements_of_the_same_days_in_two_scopes_credit_each_advance_once():
    """#805: twelve advances of 100.00 were paid for 2025. Two statements for the whole year exist, one per scope."""
    lease = _U(805)
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease)
    payments = _twelve_advances()
    first = mietkonto.derive_advance_credits_for_period(payments, filt, YEAR_START, YEAR_END)
    assert sum(c.amount for c in first) == Decimal("1200.00")
    # The second statement of the same days credits what the first froze no second time: 1.200,00 - 1.200,00.
    second = mietkonto.derive_advance_credits_for_period(payments, filt, YEAR_START, YEAR_END, finalized_credits=first)
    assert [c.amount for c in second] == [Decimal("0.00")] * 12
    # The first froze eleven months; December was paid afterwards. The second credits the one it did not freeze.
    eleven = tuple(c for c in first if c.month != 12)
    second = mietkonto.derive_advance_credits_for_period(payments, filt, YEAR_START, YEAR_END, finalized_credits=eleven)
    assert {c.month: c.amount for c in second if c.amount} == {12: Decimal("100.00")}
    assert sum(c.amount for c in eleven) + sum(c.amount for c in second) == Decimal("1200.00")


def test_a_later_statement_subtracts_the_credits_of_every_statement_of_an_earlier_window():
    """#805: two scopes froze January to June (600.00 and 0.00); July to December must not credit that window again."""
    lease = _U(805)
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease)
    payments = _twelve_advances()
    june_end = date(2025, 6, 30)
    first = mietkonto.derive_advance_credits_for_period(payments, filt, YEAR_START, june_end)
    second = mietkonto.derive_advance_credits_for_period(payments, filt, YEAR_START, june_end, finalized_credits=first)
    assert (sum(c.amount for c in first), sum(c.amount for c in second)) == (Decimal("600.00"), Decimal("0.00"))
    rest = mietkonto.derive_advance_credits_for_period(
        payments, filt, date(2025, 7, 1), YEAR_END, finalized_credits=first + second)
    # 600.00 for July to December: the 600.00 and the 0.00 frozen for January to June add up to the window's own share.
    assert sum(c.amount for c in rest) == Decimal("600.00")


def test_a_refund_after_another_statement_froze_its_months_is_taken_from_the_statement_that_follows():
    """#805: July to December froze 600.00, then 40.00 of July's advance was paid back; January to June credits 560.00."""
    lease = _U(805)
    filt = AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease)
    payments = [*_twelve_advances(), _pay(20, PT_NK_VORAUSZAHLUNG, "40.00", month=7, lease=lease, direction="OUT")]
    summer = tuple(mietkonto.AdvanceCredit(2025, month, date(2025, 7, 1), YEAR_END, Decimal("100.00")) for month in range(7, 13))
    spring = mietkonto.derive_advance_credits_for_period(
        payments, filt, YEAR_START, date(2025, 6, 30), finalized_credits=summer)
    # January to June: 6 x 100.00, and July is 60.00 now where 100.00 was credited: -40.00.
    assert sum(c.amount for c in spring) == Decimal("560.00")
