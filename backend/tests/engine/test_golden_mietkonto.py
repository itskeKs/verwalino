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
    RentChangeInput,
    account_statement,
    deposit_statement,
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


# The published base rates of 2026 (migration 0174): 1.27 % from 1 January, 1.52 % from 1 July.
RATES_2026 = ((date(2026, 1, 1), Decimal("1.27")), (date(2026, 7, 1), Decimal("1.52")))


def _unpaid_notice(months, payments=(), reference=date(2026, 3, 1)):
    """The first reminder for the 400.00 rent of the given 2026 months, the way the service assembles it."""
    from app.engine.dunning import assemble_dunning, find_overdue_items

    lease = LeaseChargeInput(uuid.UUID(int=1075), date(2026, 1, 1), None, Decimal("400"), Decimal("0"))
    charges = [c for c in tenant_expected_charges(lease, date(2026, 1, 1), date(2026, 12, 31))
               if c.period_month in months]
    account = account_statement(charges, list(payments), as_of=reference, include_payment_dates=True)
    overdue = find_overdue_items(account.open_items, reference, grace_days=0, current_year=2026)
    return assemble_dunning(overdue, 0, reference, rate_periods=RATES_2026)


def test_january_rent_of_400_unpaid_until_1_march_accrues_3_71_interest_from_the_day_after_the_third_working_day():
    """#1075. January 2026 rent is due on the third working day: 1 January is a holiday, Saturday does not count, so
    2, 5 and 6 January are the working days and the rent is due on 6 January (a due date of 1 January is not the rule).
    Interest runs from 7 January through 1 March: 25 + 28 + 1 = 54 days at the 1.27 % base rate of the first half-year
    plus 5 points = 6.27 %: 400.00 x 6.27 x 54 / 36500 = 3.7104, so 3.71. Fee of level 1 is 0.00."""
    notice = _unpaid_notice({1})
    assert (notice.principal_amount, notice.fee_amount, notice.interest_amount, notice.total_amount) == (
        Decimal("400.00"), Decimal("0.00"), Decimal("3.71"), Decimal("403.71"))
    item, = notice.interest_snapshot["items"]
    assert (item["due_date"], item["interest_start"], item["days"]) == ("2026-01-06", "2026-01-07", 54)


def test_a_storno_before_the_notice_leaves_the_interest_of_the_full_rent():
    """#1075. 400.00 was booked on 5 January and reversed again: nothing was paid, the interest is the 3.71 of the full
    rent (the reversed booking and its Storno row are not Ist)."""
    paid = replace(_pay(1, PT_KALTMIETE, "400.00", year=2026, month=1, is_reversed=True), value_date=date(2026, 1, 5))
    storno = replace(_pay(2, PT_KALTMIETE, "400.00", year=2026, month=1, direction="OUT", is_reversal=True),
                     value_date=date(2026, 1, 20))
    notice = _unpaid_notice({1}, [paid, storno])
    assert (notice.principal_amount, notice.interest_amount) == (Decimal("400.00"), Decimal("3.71"))


def test_a_part_payment_before_the_notice_lowers_the_interest_from_its_value_date():
    """#1075. 100.00 value 1 February: 400.00 accrues 25 days (7 to 31 January), 300.00 the 29 days from 1 February
    through 1 March, at 6.27 %: 400 x 6.27 x 25 / 36500 = 1.7178 and 300 x 6.27 x 29 / 36500 = 1.4945, together
    3.2123, so 3.21 on the 300.00 that is still open."""
    part = replace(_pay(3, PT_KALTMIETE, "100.00", year=2026, month=1), value_date=date(2026, 2, 1))
    notice = _unpaid_notice({1}, [part])
    assert (notice.principal_amount, notice.interest_amount, notice.total_amount) == (
        Decimal("300.00"), Decimal("3.21"), Decimal("303.21"))


def test_two_unpaid_months_add_up_the_interest_of_each_position_rounded_to_the_cent():
    """#1075. February rent is due on 4 February (2, 3 and 4 February): 5 February through 1 March is 24 + 1 = 25 days,
    400 x 6.27 x 25 / 36500 = 1.7178, so 1.72 beside the 3.71 of January: 800.00 principal, 5.43 interest."""
    notice = _unpaid_notice({1, 2})
    assert (notice.principal_amount, notice.interest_amount, notice.total_amount) == (
        Decimal("800.00"), Decimal("5.43"), Decimal("805.43"))
    assert [item["interest"] for item in notice.interest_snapshot["items"]] == ["3.71", "1.72"]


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


def test_reversing_combined_bookings_after_a_december_credit_is_taken_from_the_statement_that_follows():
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

    # Only the 0.01 paid without an allocation is left of what was paid; December froze 240.00 (239.99 and that 0.01),
    # so January to November takes back the 239.99 of the combined payments that were reversed (#966).
    assert january_to_november.amount == Decimal("-239.99")
    assert january_to_november.combined_amount == Decimal("-239.99")
    assert january_to_november.unallocated_amount == Decimal("0.00")
    assert december.amount == Decimal("240.00")
    assert Decimal("0.00") <= december.unallocated_amount <= Decimal("0.01")
    assert december.amount + january_to_november.amount == Decimal("0.01")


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

    def test_a_rent_change_that_lands_on_a_half_cent_rounds_commercially(self):
        # February 2026 has 28 days; the rates change on the 15th, so 14 days run at the old and 14 at the new rate.
        #   rent:    (14 * 650.00 + 14 * 700.01) / 28 = 18900.14 / 28 = 675.005 -> 675.01
        #   NK:      (14 * 100.00 + 14 * 100.01) / 28 = 2800.14 / 28  = 100.005 -> 100.01
        #   heating: (14 *  50.00 + 14 *  50.01) / 28 = 1400.14 / 28  =  50.005 ->  50.01
        # Each is exactly half a cent after an even digit, so half-even rounding would give .00 instead of .01.
        lc = LeaseChargeInput(_U(21), date(2026, 1, 1), None, Decimal("650.00"), Decimal("100.00"),
            (RentChangeInput(date(2026, 2, 15), Decimal("700.01"), Decimal("100.01"), Decimal("50.01")),),
            heating_advance_payment=Decimal("50.00"))
        charges = tenant_expected_charges(lc, date(2026, 1, 1), date(2026, 3, 31))
        assert [(c.period_month, c.payment_type, c.amount) for c in charges] == [
            (month, kind, Decimal(amount))
            for month, rent, nk, hk in [(1, "650.00", "100.00", "50.00"), (2, "675.01", "100.01", "50.01"),
                                        (3, "700.01", "100.01", "50.01")]
            for kind, amount in [(PT_KALTMIETE, rent), (PT_NK_VORAUSZAHLUNG, nk), (PT_HK_VORAUSZAHLUNG, hk)]
        ]
        # The statement's Soll is the sum of the three months: 800.00 + 825.03 + 850.03.
        assert account_statement(charges, []).soll_total == Decimal("2475.06")

    @pytest.mark.parametrize("field", ["base_rent", "advance_payment"])
    @pytest.mark.parametrize("invalid", [1.5, "1.00", Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), Decimal("0.001")])
    def test_rate_validation(self, field, invalid):
        values = dict(valid_from=date(2026, 3, 15), base_rent=Decimal("750.00"), advance_payment=Decimal("150.00"))
        values[field] = invalid
        with pytest.raises((TypeError, ValueError)):
            mietkonto.RentChangeInput(**values)


def test_deposit_figures_round_half_cents_away_from_zero_in_both_signs():
    # Commercial rounding (ADR-0005): a tie goes to the larger magnitude, so +100.125 is 100.13 and -0.125 is -0.13.
    def deposit(direction, amount):
        return PaymentInput(_U(1), mietkonto.PT_KAUTION, direction, Decimal(amount), None, None)

    result = deposit_statement(Decimal("1000.125"), [deposit("IN", "100.00"), deposit("OUT", "100.125")])
    assert (result.expected_amount, result.paid_amount, result.refunded_amount) == (
        Decimal("1000.13"), Decimal("100.00"), Decimal("100.13"))
    # Held = 100.00 - 100.125 = -0.125 (more refunded than paid in), the negative tie.
    assert result.held_amount == Decimal("-0.13")
    assert result.paid_amount - result.refunded_amount == result.held_amount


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
    # The payment of 50.00 is reversed after January to June froze 24.96 of it: nothing was paid in the end, so the
    # statement that follows takes the 24.96 back (#966). A reversed refund gives back what the refund took.
    ("IN", "24.96", "-24.96"),
    ("OUT", "-24.96", "24.96"),
])
def test_reversal_after_finalization_is_taken_from_the_statement_that_follows(ptype, direction, frozen_amount, expected):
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


def test_a_transfer_inside_a_short_plan_charges_each_whole_instalment_to_the_owner_on_its_due_date():
    from app.engine.types import OwnerPeriodInput

    unit, karl, lena = _U(10), _U(1), _U(2)
    lines = [OwnerAdvanceChargeInput(karl, unit, Decimal('3000.00'))]
    start, end = date(2025, 7, 1), date(2025, 9, 30)

    def charged(owner, sale_day):
        history = [OwnerPeriodInput(unit, karl, date(2020, 1, 1), date.fromordinal(sale_day.toordinal() - 1)),
                   OwnerPeriodInput(unit, lena, sale_day, None)]
        return owner_expected_charges(lines, owner, start, end, owner_periods=history,
                                      plan_start=start, plan_end=end)

    # The instalments are due on Tuesday 01.07., Friday 01.08. and Monday 01.09.2025. Sold with effect from
    # 16 August: Karl owned the unit on 01.08. and owes August in full (was 483.87 / 516.13 by owner days).
    karl_charges, lena_charges = charged(karl, date(2025, 8, 16)), charged(lena, date(2025, 8, 16))
    assert _months(karl_charges) == [(2025, 7, '1000.00'), (2025, 8, '1000.00')]
    assert _months(lena_charges) == [(2025, 9, '1000.00')]
    assert sum(c.amount for c in karl_charges + lena_charges) == Decimal('3000.00')
    # Sold on 1 August, the due date itself: the buyer owes August.
    assert _months(charged(karl, date(2025, 8, 1))) == [(2025, 7, '1000.00')]
    assert _months(charged(lena, date(2025, 8, 1))) == [(2025, 8, '1000.00'), (2025, 9, '1000.00')]
    # Sold on 2 August, the day after: the seller still owes it.
    assert _months(charged(karl, date(2025, 8, 2))) == [(2025, 7, '1000.00'), (2025, 8, '1000.00')]
    assert _months(charged(lena, date(2025, 8, 2))) == [(2025, 9, '1000.00')]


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
# #898: an installment is owed in full by whoever owns the unit on its due date.
#   Hausgeld of 400.00 a month (4,800.00 a year), due on the 1st; Karl owns until 15.07.2026,
#   Lena from 16.07.: July is Karl's (400.00), August is Lena's, nothing is split by days.
#   The 2026 due dates at due day 1, shifted past weekends and nationwide holidays (§ 193 BGB),
#   read off the calendar: 02.01. (1.1. is a holiday), 02.02. and 02.03. (Sundays), 01.04.,
#   04.05. (1.5. is a Friday holiday), 01.06., 01.07., 03.08. (a Saturday), 01.09., 01.10.,
#   02.11. (a Sunday), 01.12.
#   Owner decision of 2026-11-28: a plan that begins on a weekend or a holiday moves the due
#   date of its first installment to the next working day; a last installment whose regular due
#   date lies after the plan's last day is due on that day.
# ===========================================================================
_PLAN_START, _PLAN_END = date(2026, 7, 15), date(2026, 9, 10)
_KARL, _LENA, _MIA, _EVA, _UNIT = _U(1), _U(2), _U(3), _U(4), _U(10)
_DUE_2026 = {1: date(2026, 1, 2), 2: date(2026, 2, 2), 3: date(2026, 3, 2), 4: date(2026, 4, 1),
             5: date(2026, 5, 4), 6: date(2026, 6, 1), 7: date(2026, 7, 1), 8: date(2026, 8, 3),
             9: date(2026, 9, 1), 10: date(2026, 10, 1), 11: date(2026, 11, 2), 12: date(2026, 12, 1)}
_JUL, _AUG, _SEP = (7, '1000.00'), (8, '1000.00'), (9, '1000.00')
_ALL_THREE = [_JUL, _AUG, _SEP]


def _after(day):
    return date.fromordinal(day.toordinal() - 1)


def _owned(owner, first, last=None, share=None, unit=_UNIT):
    from app.engine.types import OwnerPeriodInput

    return OwnerPeriodInput(unit, owner, first, last, share)


def _sale_charges(amount, sale_day, owner, *, start=_PLAN_START, end=_PLAN_END, due_day=None, state=None):
    """The charges of `owner` when Karl's unit is sold with effect from `sale_day` to Lena."""
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal(amount))]
    history = [_owned(_KARL, date(2020, 1, 1), _after(sale_day)), _owned(_LENA, sale_day)]
    return owner_expected_charges(lines, owner, start, end, owner_periods=history,
                                  plan_start=start, plan_end=end, monthly_due_day=due_day,
                                  federal_state=state)


def _year_charges(amount, sale_day, owner, **more):
    return _sale_charges(amount, sale_day, owner, start=date(2026, 1, 1), end=date(2026, 12, 31), **more)


def _amounts(charges):
    return [(c.period_month, str(c.amount)) for c in charges]


def _dues(*charge_lists):
    return [c.due_date for charges in charge_lists for c in charges]


def test_the_owner_on_the_due_date_owes_the_whole_installment_and_the_other_owner_nothing():
    karl, lena = (_year_charges('4800.00', date(2026, 7, 16), owner) for owner in (_KARL, _LENA))
    assert _amounts(karl) == [(month, '400.00') for month in range(1, 8)]
    assert _amounts(lena) == [(month, '400.00') for month in range(8, 13)]
    assert (sum(c.amount for c in karl), sum(c.amount for c in lena)) == (Decimal('2800.00'), Decimal('2000.00'))
    # The decisive date is the due date the account shows: Karl's July is due on 01.07., Lena's first
    # installment on Monday 03.08., because the 1st is a Saturday.
    assert (karl[-1].due_date, lena[0].due_date) == (date(2026, 7, 1), date(2026, 8, 3))
    assert _dues(karl, lena) == [_DUE_2026[month] for month in range(1, 13)]


@pytest.mark.parametrize('lena_from,karl_months', [
    # July is due on 01.07.: the owner on that day owes it, whoever owned the days after.
    (date(2026, 6, 30), range(1, 7)),
    (date(2026, 7, 1), range(1, 7)),
    (date(2026, 7, 2), range(1, 8)),   # the day split gave Karl 12.90 and Lena 387.10 of 400.00
    # August is due on Monday 03.08., not on Saturday 01.08.
    (date(2026, 8, 1), range(1, 8)),
    (date(2026, 8, 2), range(1, 8)),   # Karl owns until Saturday 01.08.: the buyer owes August
    (date(2026, 8, 3), range(1, 8)),
    (date(2026, 8, 4), range(1, 9)),
])
def test_a_change_before_on_or_after_a_due_date_moves_the_installment_only_with_the_due_date(lena_from, karl_months):
    karl, lena = (_year_charges('4800.00', lena_from, owner) for owner in (_KARL, _LENA))
    assert [c.period_month for c in karl] == list(karl_months)
    assert [c.period_month for c in lena] == [m for m in range(1, 13) if m not in karl_months]
    assert {c.amount for c in karl + lena} == {Decimal('400.00')}


def test_every_installment_belongs_to_the_owner_on_its_due_date_whatever_the_day_of_the_change():
    from datetime import timedelta

    day = date(2025, 12, 1)
    while day <= date(2027, 1, 31):
        karl, lena = (_year_charges('4800.00', day, owner) for owner in (_KARL, _LENA))
        assert [c.period_month for c in karl] == [m for m, due in _DUE_2026.items() if due < day], day
        assert [c.period_month for c in lena] == [m for m, due in _DUE_2026.items() if due >= day], day
        assert {c.amount for c in karl + lena} == {Decimal('400.00')}
        day += timedelta(days=1)


def test_two_changes_in_one_year_give_each_owner_the_installments_due_while_he_owned_the_unit():
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('4800.00'))]
    history = [_owned(_KARL, date(2020, 1, 1), date(2026, 7, 15)), _owned(_LENA, date(2026, 7, 16), date(2026, 10, 31)),
               _owned(_MIA, date(2026, 11, 1))]
    charges = {owner: owner_expected_charges(lines, owner, date(2026, 1, 1), date(2026, 12, 31),
                                             owner_periods=history, plan_start=date(2026, 1, 1),
                                             plan_end=date(2026, 12, 31))
               for owner in (_KARL, _LENA, _MIA)}
    assert [c.period_month for c in charges[_KARL]] == list(range(1, 8))
    assert [c.period_month for c in charges[_LENA]] == [8, 9, 10]
    assert [c.period_month for c in charges[_MIA]] == [11, 12]   # 02.11. is November's due date
    assert [sum(c.amount for c in charges[owner]) for owner in (_KARL, _LENA, _MIA)] == [
        Decimal('2800.00'), Decimal('1200.00'), Decimal('800.00')]


def test_a_coowner_who_sells_his_half_leaves_the_installment_of_the_day_to_the_seller_and_the_other_half_alone():
    # Karl and Eva own a unit 50:50 and each pays 2,400.00 a year; Karl sells his half to Lena from 16.07.
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('2400.00')),
             OwnerAdvanceChargeInput(_EVA, _UNIT, Decimal('2400.00'))]
    history = [_owned(_KARL, date(2020, 1, 1), date(2026, 7, 15), Decimal('50')),
               _owned(_LENA, date(2026, 7, 16), None, Decimal('50')),
               _owned(_EVA, date(2020, 1, 1), None, Decimal('50'))]
    charges = {owner: owner_expected_charges(lines, owner, date(2026, 1, 1), date(2026, 12, 31),
                                             owner_periods=history, plan_start=date(2026, 1, 1),
                                             plan_end=date(2026, 12, 31))
               for owner in (_KARL, _LENA, _EVA)}
    assert _amounts(charges[_KARL]) == [(month, '200.00') for month in range(1, 8)]
    assert _amounts(charges[_LENA]) == [(month, '200.00') for month in range(8, 13)]
    assert _amounts(charges[_EVA]) == [(month, '200.00') for month in range(1, 13)]
    july = sum(c.amount for rows in charges.values() for c in rows if c.period_month == 7)
    assert july == Decimal('400.00')
    assert sum(c.amount for rows in charges.values() for c in rows) == Decimal('4800.00')


@pytest.mark.parametrize('sale_day,karl,lena', [
    # Plan 15.07.-10.09.2026, 3,000.00 = 3 x 1,000.00, due on the 1st: July's due date lies before the
    # plan, so it moves to the plan's first day, Wednesday 15.07.; August is due on 03.08., September on 01.09.
    (date(2026, 6, 20), [], _ALL_THREE),
    (date(2026, 7, 1), [], _ALL_THREE),
    (date(2026, 7, 10), [], _ALL_THREE),   # sold before the plan: the buyer owes every installment (was 0.00 / 3,000.00)
    (date(2026, 7, 15), [], _ALL_THREE),   # sold on the plan's first day
    (date(2026, 7, 16), [_JUL], [_AUG, _SEP]),
    (date(2026, 7, 20), [_JUL], [_AUG, _SEP]),   # was 294.12 for the seller and 705.88 for the buyer
    (date(2026, 8, 3), [_JUL], [_AUG, _SEP]),
    (date(2026, 8, 4), [_JUL, _AUG], [_SEP]),
    (date(2026, 9, 1), [_JUL, _AUG], [_SEP]),
    (date(2026, 9, 2), _ALL_THREE, []),
    (date(2026, 9, 5), _ALL_THREE, []),
    (date(2026, 9, 10), _ALL_THREE, []),
    (date(2026, 9, 20), _ALL_THREE, []),
    (date(2026, 10, 1), _ALL_THREE, []),
])
def test_a_mid_month_plan_is_owed_by_the_owners_on_its_due_dates_the_first_one_being_the_plan_start(sale_day, karl, lena):
    karl_charges, lena_charges = (_sale_charges('3000.00', sale_day, owner) for owner in (_KARL, _LENA))
    assert _amounts(karl_charges) == karl
    assert _amounts(lena_charges) == lena
    assert _dues(karl_charges, lena_charges) == [date(2026, 7, 15), date(2026, 8, 3), date(2026, 9, 1)]
    # The instalment is never made larger or smaller by who owes it.
    by_month = {}
    for charge in karl_charges + lena_charges:
        by_month[charge.period_month] = by_month.get(charge.period_month, Decimal('0.00')) + charge.amount
    assert by_month == {7: Decimal('1000.00'), 8: Decimal('1000.00'), 9: Decimal('1000.00')}


@pytest.mark.parametrize('sale_day,karl,lena', [
    # Due on the 25th: 25.07. is a Saturday, so July is due on Monday 27.07.; August on Tuesday 25.08.;
    # September's 25.09. lies after the plan's last day 10.09., so it is due on 10.09. itself.
    (date(2026, 7, 27), [], _ALL_THREE),
    (date(2026, 7, 28), [_JUL], [_AUG, _SEP]),
    (date(2026, 8, 25), [_JUL], [_AUG, _SEP]),
    (date(2026, 8, 26), [_JUL, _AUG], [_SEP]),
    (date(2026, 9, 10), [_JUL, _AUG], [_SEP]),   # sold on the plan's last day: the buyer owes September
    (date(2026, 9, 11), _ALL_THREE, []),
    (date(2026, 9, 20), _ALL_THREE, []),         # sold after the plan ended: the seller owned the unit on 10.09.
])
def test_the_last_installment_due_after_the_plan_end_is_due_on_the_plans_last_day(sale_day, karl, lena):
    karl_charges, lena_charges = (_sale_charges('3000.00', sale_day, owner, due_day=25) for owner in (_KARL, _LENA))
    assert _amounts(karl_charges) == karl
    assert _amounts(lena_charges) == lena
    assert _dues(karl_charges, lena_charges) == [date(2026, 7, 27), date(2026, 8, 25), date(2026, 9, 10)]


def test_the_due_dates_of_a_plan_do_not_depend_on_the_ownership_history():
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('3000.00'))]
    for history in (None, [_owned(_KARL, date(2020, 1, 1))]):
        charges = owner_expected_charges(lines, _KARL, _PLAN_START, _PLAN_END, owner_periods=history,
                                         plan_start=_PLAN_START, plan_end=_PLAN_END, monthly_due_day=25)
        assert _dues(charges) == [date(2026, 7, 27), date(2026, 8, 25), date(2026, 9, 10)]


@pytest.mark.parametrize('start,end,state,dues', [
    # A plan that begins on a Saturday or a Sunday: the 03.08. due date lies before it, so the first
    # installment is due on the next working day, Monday 17.08.
    (date(2026, 8, 15), date(2026, 10, 31), None, [date(2026, 8, 17), date(2026, 9, 1), date(2026, 10, 1)]),
    (date(2026, 8, 16), date(2026, 10, 31), None, [date(2026, 8, 17), date(2026, 9, 1), date(2026, 10, 1)]),
    # Christmas Day, then Saturday and Sunday: Monday 28.12.; January's 01.01. holiday shifts to Monday 04.01.
    (date(2026, 12, 25), date(2027, 2, 28), None, [date(2026, 12, 28), date(2027, 1, 4), date(2027, 2, 1)]),
    # Epiphany is a holiday in Bavaria only: the plan begin 06.01.2027 is a working day elsewhere.
    (date(2027, 1, 6), date(2027, 3, 31), None, [date(2027, 1, 6), date(2027, 2, 1), date(2027, 3, 1)]),
    (date(2027, 1, 6), date(2027, 3, 31), 'BY', [date(2027, 1, 7), date(2027, 2, 1), date(2027, 3, 1)]),
])
def test_a_plan_that_begins_on_a_weekend_or_a_holiday_has_its_first_installment_due_on_the_next_working_day(
        start, end, state, dues):
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('3000.00'))]
    for history in (None, [_owned(_KARL, date(2020, 1, 1))]):
        charges = owner_expected_charges(lines, _KARL, start, end, owner_periods=history,
                                         plan_start=start, plan_end=end, federal_state=state)
        assert _dues(charges) == dues
    # The buyer from the due date owes the first installment, the buyer from the day after does not.
    assert [c.period_month for c in _sale_charges('3000.00', dues[0], _LENA, start=start, end=end, state=state)] == [
        c.period_month for c in charges]
    after = date.fromordinal(dues[0].toordinal() + 1)
    assert [c.period_month for c in _sale_charges('3000.00', after, _KARL, start=start, end=end, state=state)][:1] == [
        charges[0].period_month]


def test_a_plan_that_ends_on_a_sunday_has_its_last_installment_due_on_that_sunday():
    # Due on the 31st: July's 31.07. is a Friday; August's 31.08. is a Monday after the plan's last day,
    # Sunday 30.08., and a due date outside the plan is not allowed: the installment is due on the 30th.
    start, end = date(2026, 7, 1), date(2026, 8, 30)
    assert _dues(_sale_charges('2000.00', date(2026, 8, 30), _KARL, start=start, end=end, due_day=31),
                 _sale_charges('2000.00', date(2026, 8, 30), _LENA, start=start, end=end, due_day=31)) == [
        date(2026, 7, 31), date(2026, 8, 30)]
    assert _amounts(_sale_charges('2000.00', date(2026, 8, 30), _LENA, start=start, end=end, due_day=31)) == [
        (8, '1000.00')]
    assert _amounts(_sale_charges('2000.00', date(2026, 8, 31), _LENA, start=start, end=end, due_day=31)) == []


@pytest.mark.parametrize('sale_day,karl,lena', [
    # A plan inside one month has one installment, due on the plan's first day 15.07. (the 1st lies before it).
    (date(2026, 7, 10), [], [(7, '3000.00')]),
    (date(2026, 7, 15), [], [(7, '3000.00')]),
    (date(2026, 7, 16), [(7, '3000.00')], []),
    (date(2026, 7, 17), [(7, '3000.00')], []),   # was 1,000.00 / 2,000.00 by the owner days of the plan
    (date(2026, 7, 21), [(7, '3000.00')], []),
])
def test_a_plan_inside_one_month_is_owed_in_full_by_the_owner_on_its_first_day(sale_day, karl, lena):
    start, end = date(2026, 7, 15), date(2026, 7, 20)
    assert _amounts(_sale_charges('3000.00', sale_day, _KARL, start=start, end=end)) == karl
    assert _amounts(_sale_charges('3000.00', sale_day, _LENA, start=start, end=end)) == lena


@pytest.mark.parametrize('sale_day,karl,lena', [
    # Due on the 25th a plan inside one month (15.-20.07.) has its only installment due on its last day, 20.07.
    (date(2026, 7, 20), [], [(7, '3000.00')]),
    (date(2026, 7, 21), [(7, '3000.00')], []),
])
def test_a_plan_inside_one_month_with_a_due_day_after_its_end_is_due_on_its_last_day(sale_day, karl, lena):
    start, end = date(2026, 7, 15), date(2026, 7, 20)
    for owner, expected in ((_KARL, karl), (_LENA, lena)):
        charges = _sale_charges('3000.00', sale_day, owner, start=start, end=end, due_day=25)
        assert _amounts(charges) == expected
        assert _dues(charges) == [date(2026, 7, 20)] * len(expected)


@pytest.mark.parametrize('sale_day,karl,lena', [
    # 12 installments July 2026..June 2027 over a plan of 15.07.2026-14.07.2027 (13 touched months): the
    # first is due on the plan's first day, the thirteenth month has no installment, so a sale in it
    # changes nothing, and the last installment (June) is due on 01.06.2027.
    (date(2026, 7, 5), [], [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)]),
    (date(2026, 7, 20), [(7, '1000.00')], [(m, '1000.00') for m in (8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)]),
    (date(2027, 6, 1), [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5)], [(6, '1000.00')]),
    (date(2027, 6, 2), [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)], []),
    (date(2027, 7, 5), [(m, '1000.00') for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)], []),
])
def test_a_twelve_month_plan_from_the_15th_is_owed_by_the_owners_on_its_twelve_due_dates(sale_day, karl, lena):
    start, end = date(2026, 7, 15), date(2027, 7, 14)
    assert _amounts(_sale_charges('12000.00', sale_day, _KARL, start=start, end=end)) == karl
    assert _amounts(_sale_charges('12000.00', sale_day, _LENA, start=start, end=end)) == lena


def test_the_installments_of_every_owner_add_up_to_the_unit_and_the_annual_amount_to_the_cent():
    # 1,000.03 = 7 x 83.34 + 5 x 83.33: the spare cents go to the first installments, in one place,
    # and a change moves whole installments, so the sum stays the line's amount.
    karl, lena = (_year_charges('1000.03', date(2026, 7, 16), owner) for owner in (_KARL, _LENA))
    assert [c.amount for c in karl] == [Decimal('83.34')] * 7
    assert [c.amount for c in lena] == [Decimal('83.33')] * 5
    assert sum(c.amount for c in karl + lena) == Decimal('1000.03')


@pytest.mark.parametrize('amount', ['4800.00', '1000.03', '1000.01', '0.01', '-1200.00', '-1000.01'])
def test_the_owners_of_every_installment_sum_to_it_on_every_day_of_change(amount):
    from datetime import timedelta

    whole = _amounts(_year_charges(amount, date(2027, 6, 1), _KARL))   # sold long after the plan: every installment
    day = date(2025, 12, 15)
    while day <= date(2027, 1, 15):
        totals = {}
        for owner in (_KARL, _LENA):
            for charge in _year_charges(amount, day, owner):
                assert charge.period_month not in totals
                totals[charge.period_month] = charge.amount
        assert [(month, str(total)) for month, total in sorted(totals.items())] == whole, day
        day += timedelta(days=7)
    assert sum(Decimal(value) for _, value in whole) == Decimal(amount)


@pytest.mark.parametrize('amount,karl_amount,lena_amount', [
    # A credit (negative planned amount) follows the same rule; the sign stays with the owner on the date.
    ('-4800.00', '-400.00', '-400.00'),
    ('4800.00', '400.00', '400.00'),
])
def test_a_negative_planned_amount_is_owed_by_the_owner_on_the_due_date_like_a_positive_one(
        amount, karl_amount, lena_amount):
    karl, lena = (_year_charges(amount, date(2026, 7, 16), owner) for owner in (_KARL, _LENA))
    assert [(c.period_month, str(c.amount)) for c in karl] == [(m, karl_amount) for m in range(1, 8)]
    assert [(c.period_month, str(c.amount)) for c in lena] == [(m, lena_amount) for m in range(8, 13)]


def test_a_zero_planned_amount_charges_nobody_on_any_due_date():
    assert [_year_charges('0.00', date(2026, 7, 16), owner) for owner in (_KARL, _LENA)] == [[], []]


def test_an_unknown_plan_period_does_not_move_a_due_date():
    # Unknown is not "short": without the plan's first and last day the regular due dates apply.
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('4800.00'))]
    history = [_owned(_KARL, date(2020, 1, 1), date(2026, 7, 15)), _owned(_LENA, date(2026, 7, 16))]
    for owner, months in ((_KARL, range(1, 8)), (_LENA, range(8, 13))):
        charges = owner_expected_charges(lines, owner, date(2026, 1, 1), date(2026, 12, 31), owner_periods=history)
        assert [c.period_month for c in charges] == list(months)
        assert _dues(charges) == [_DUE_2026[month] for month in months]
    # Nor is a due date clamped to a plan end nobody named: December's 31st stays December's.
    late = owner_expected_charges(lines, _KARL, date(2026, 1, 1), date(2026, 12, 31), monthly_due_day=31)
    assert _dues(late)[-1] == date(2026, 12, 31)


def test_an_owner_of_two_units_owes_each_installment_of_each_unit_by_that_units_owner_on_the_due_date():
    other = _U(11)
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('4800.00')),
             OwnerAdvanceChargeInput(_KARL, other, Decimal('1200.00'))]
    history = [_owned(_KARL, date(2020, 1, 1), date(2026, 7, 15)), _owned(_LENA, date(2026, 7, 16)),
               _owned(_KARL, date(2020, 1, 1), unit=other)]
    karl = owner_expected_charges(lines, _KARL, date(2026, 1, 1), date(2026, 12, 31), owner_periods=history,
                                  plan_start=date(2026, 1, 1), plan_end=date(2026, 12, 31))
    lena = owner_expected_charges(lines, _LENA, date(2026, 1, 1), date(2026, 12, 31), owner_periods=history,
                                  plan_start=date(2026, 1, 1), plan_end=date(2026, 12, 31))
    assert _amounts(karl) == [(m, '500.00') for m in range(1, 8)] + [(m, '100.00') for m in range(8, 13)]
    assert _amounts(lena) == [(m, '400.00') for m in range(8, 13)]


@pytest.mark.parametrize('karl_until,lena_from', [
    # April has no owner at all, and no due date lies in the gap of the second case: both are refused.
    (date(2026, 3, 31), date(2026, 5, 1)),
    (date(2026, 4, 10), date(2026, 4, 20)),
    # The day the due date falls on has no owner.
    (date(2026, 6, 30), date(2026, 7, 2)),
])
def test_a_unit_without_an_owner_on_some_day_of_the_plan_is_still_refused(karl_until, lena_from):
    lines = [OwnerAdvanceChargeInput(_KARL, _UNIT, Decimal('4800.00'))]
    history = [_owned(_KARL, date(2020, 1, 1), karl_until), _owned(_LENA, lena_from)]
    for owner in (_KARL, _LENA):
        with pytest.raises(ValueError):
            owner_expected_charges(lines, owner, date(2026, 1, 1), date(2026, 12, 31), owner_periods=history,
                                   plan_start=date(2026, 1, 1), plan_end=date(2026, 12, 31))


def test_the_ownership_of_a_whole_property_over_a_full_year_is_charged_installment_by_installment():
    # 36 units of one property, each sold on another day of 2026: every unit's installments add up
    # to its line, every installment to its owner on the due date.
    from datetime import timedelta

    first_day, last_day = date(2026, 1, 1), date(2026, 12, 31)
    sellers = {n: _U(100 + n) for n in range(36)}
    buyers = {n: _U(200 + n) for n in range(36)}
    units = {n: _U(300 + n) for n in range(36)}
    lines = [OwnerAdvanceChargeInput(sellers[n], units[n], Decimal(1200 + 12 * n)) for n in range(36)]
    sale_day = {n: first_day + timedelta(days=11 * n + 3) for n in range(36)}
    history = []
    for n in range(36):
        history += [_owned(sellers[n], date(2020, 1, 1), _after(sale_day[n]), unit=units[n]),
                    _owned(buyers[n], sale_day[n], unit=units[n])]
    for n in range(36):
        both = {owner: owner_expected_charges(
            [ln for ln in lines if ln.unit_id == units[n]], owner, first_day, last_day, owner_periods=history,
            plan_start=first_day, plan_end=last_day) for owner in (sellers[n], buyers[n])}
        owed = {owner: [c.period_month for c in charges] for owner, charges in both.items()}
        assert owed[sellers[n]] == [m for m, due in _DUE_2026.items() if due < sale_day[n]]
        assert owed[buyers[n]] == [m for m, due in _DUE_2026.items() if due >= sale_day[n]]
        assert sum(c.amount for charges in both.values() for c in charges) == Decimal(1200 + 12 * n)
    # The owner of several units asks once for all of them, as the Hausgeld offer does.
    every_unit = owner_expected_charges(lines, sellers[0], first_day, last_day, owner_periods=history,
                                        plan_start=first_day, plan_end=last_day)
    assert [c.period_month for c in every_unit] == [m for m, due in _DUE_2026.items() if due < sale_day[0]]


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


# ---------------------------------------------------------------------------------------------------------------------
# The Hausgeld account of a unit (#1125): claims grouped by their debtors, credits placed in a group.
#
# The example of #1051: unit 2 belongs to Bernd and Carla (50 / 50) and owes 40,00 EUR a month, unit 3 to Bernd alone and owes
# 20,00 EUR a month. Every Soll is due on the 2nd of its month here; the figures are worked by hand.
# ---------------------------------------------------------------------------------------------------------------------
from app.engine.types import OwnerPeriodInput  # noqa: E402
from app.engine.unit_account import unit_account  # noqa: E402

BERND, CARLA, DORA = uuid.UUID(int=101), uuid.UUID(int=102), uuid.UUID(int=103)
HGV = PT_HAUSGELD_VORSCHUSS
SINCE = date(2020, 1, 1)
YEAR_2026 = (date(2026, 1, 1), date(2026, 12, 31))


def claims(amount, months=range(1, 13)):
    return [ExpectedCharge(2026, month, HGV, Decimal(amount), due_date=date(2026, month, 2)) for month in months]


def credit(payer, amount, month=None, *, year=2026, value_date=None, out=False):
    return PaymentInput(payment_id=uuid.uuid4(), payment_type=HGV, direction='OUT' if out else 'IN', amount=Decimal(amount),
                        period_year=year if month is not None else None, period_month=month, owner_profile_id=payer,
                        value_date=value_date or date(2026, month or 1, 2))


def rows_of(account):
    return [(i.item.period_year, i.item.period_month, str(i.item.soll), str(i.item.ist), str(i.item.open_amount),
             None if i.debtors is None else sorted(d.int for d in i.debtors)) for i in account.items]


def test_a_unit_account_has_one_claim_whoever_pays_and_a_second_payment_is_a_credit():
    # Bernd pays 40,00 for March naming unit 2: March is settled. Carla pays 40,00 as well: March is a credit of 40,00.
    holdings = [OwnerPeriodInput(uuid.UUID(int=2), BERND, SINCE, None, Decimal('50')),
                OwnerPeriodInput(uuid.UUID(int=2), CARLA, SINCE, None, Decimal('50'))]
    march = claims('40.00', [3])
    one = unit_account(march, [credit(BERND, '40.00', 3)], holdings, as_of=date(2026, 4, 1), period=YEAR_2026)
    assert rows_of(one) == [(2026, 3, '40.00', '40.00', '0.00', [101, 102])]
    both = unit_account(march, [credit(BERND, '40.00', 3), credit(CARLA, '40.00', 3)], holdings,
                        as_of=date(2026, 4, 1), period=YEAR_2026)
    assert rows_of(both) == [(2026, 3, '40.00', '80.00', '-40.00', [101, 102])]
    assert (both.soll_total, both.ist_total, both.balance) == (Decimal('40.00'), Decimal('80.00'), Decimal('-40.00'))


def test_a_transfer_that_does_not_follow_the_own_soll_leaves_one_unit_open_and_the_other_a_credit():
    # Bernd's 60,00 for March, credited 30,00 / 30,00 (credit_to_units): unit 2 owes 40,00 and Carla paid nothing, so 10,00 stay
    # open; unit 3 owes 20,00 and holds 30,00, a credit of 10,00 owed to Bernd's own account.
    two = unit_account(claims('40.00', [3]), [credit(BERND, '30.00', 3)],
                       [OwnerPeriodInput(uuid.UUID(int=2), BERND, SINCE, None, Decimal('50')),
                        OwnerPeriodInput(uuid.UUID(int=2), CARLA, SINCE, None, Decimal('50'))],
                       as_of=date(2026, 4, 1), period=YEAR_2026)
    three = unit_account(claims('20.00', [3]), [credit(BERND, '30.00', 3)],
                         [OwnerPeriodInput(uuid.UUID(int=3), BERND, SINCE, None, Decimal('100'))],
                         as_of=date(2026, 4, 1), period=YEAR_2026)
    assert rows_of(two) == [(2026, 3, '40.00', '30.00', '10.00', [101, 102])]
    assert rows_of(three) == [(2026, 3, '20.00', '30.00', '-10.00', [101])]


def test_a_surplus_is_never_set_off_across_groups():
    # From 01.07.2026 Carla owns unit 2 alone, so its claims of July to December have the debtor group {Carla}, the claims of
    # January to June {Bernd, Carla}. Bernd pays 100,00 for January: January is a credit of 60,00 in the first group. Nothing
    # of it settles February (the unit account sets nothing off) and nothing crosses to the second group.
    unit = uuid.UUID(int=2)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, date(2026, 6, 30), Decimal('50')),
                OwnerPeriodInput(unit, CARLA, SINCE, None, Decimal('50'))]
    account = unit_account(claims('40.00'), [credit(BERND, '100.00', 1)], holdings, as_of=date(2026, 12, 31), period=YEAR_2026)
    rows = rows_of(account)
    assert rows[0] == (2026, 1, '40.00', '100.00', '-60.00', [101, 102])
    assert rows[1:6] == [(2026, m, '40.00', '0.00', '40.00', [101, 102]) for m in range(2, 7)]
    assert rows[6:] == [(2026, m, '40.00', '0.00', '40.00', [102]) for m in range(7, 13)]
    assert (account.soll_total, account.ist_total, account.balance) == (Decimal('480.00'), Decimal('100.00'), Decimal('380.00'))


def test_a_co_owner_paying_a_month_after_the_other_left_settles_it_in_the_group_that_owed_it():
    # Bernd's half of unit 2 passes to Carla on 01.07.2026: June (due 02.06.) is owed by {Bernd, Carla}, July (due 02.07.) by {Carla}
    # alone. Carla pays 40,00 for June on 15.07.2026. She is a debtor of June's claim, so her payment counts in June's group and
    # settles it: June 40,00 / 40,00, open 0,00, and July stays open with 40,00. Placed by the group she belongs to on the value
    # date ({Carla}) it would be a credit position of that group, and June would stay open with 40,00.
    unit = uuid.UUID(int=2)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, date(2026, 6, 30), Decimal('50')),
                OwnerPeriodInput(unit, CARLA, SINCE, None, Decimal('50'))]
    account = unit_account(claims('40.00', [6, 7]), [credit(CARLA, '40.00', 6, value_date=date(2026, 7, 15))], holdings,
                           as_of=date(2026, 12, 31), period=YEAR_2026)
    assert rows_of(account) == [(2026, 6, '40.00', '40.00', '0.00', [101, 102]), (2026, 7, '40.00', '0.00', '40.00', [102])]


def test_a_payer_who_no_longer_holds_a_unit_leaves_a_credit_in_the_last_group_he_belonged_to():
    # Bernd's half of unit 2 passes to Carla and unit 3 to Dora on 01.07.2026. On 15.08.2026 he pays 60,00 without unit and
    # period, credited 40,00 / 20,00 by MEA: each is a credit of the January to June group of its unit; July of unit 2 stays
    # open with 40,00, owed by Carla alone.
    two = uuid.UUID(int=2)
    three = uuid.UUID(int=3)
    held_two = [OwnerPeriodInput(two, BERND, SINCE, date(2026, 6, 30), Decimal('50')),
                OwnerPeriodInput(two, CARLA, SINCE, None, Decimal('50'))]
    held_three = [OwnerPeriodInput(three, BERND, SINCE, date(2026, 6, 30), Decimal('100')),
                  OwnerPeriodInput(three, DORA, date(2026, 7, 1), None, Decimal('100'))]
    paid = date(2026, 8, 15)
    account_two = unit_account(claims('40.00'), [credit(BERND, '40.00', None, value_date=paid)], held_two,
                               as_of=date(2026, 12, 31), period=YEAR_2026)
    account_three = unit_account(claims('20.00'), [credit(BERND, '20.00', None, value_date=paid)], held_three,
                                 as_of=date(2026, 12, 31), period=YEAR_2026)
    open_two = rows_of(account_two)
    assert (None, None, '0.00', '40.00', '-40.00', [101, 102]) in open_two
    assert (2026, 7, '40.00', '0.00', '40.00', [102]) in open_two
    assert (None, None, '0.00', '20.00', '-20.00', [101]) in rows_of(account_three)
    assert (2026, 7, '20.00', '0.00', '20.00', [103]) in rows_of(account_three)
    assert (account_two.ist_total, account_two.balance) == (Decimal('40.00'), Decimal('440.00'))


def test_a_claim_in_a_gap_of_the_ownership_history_has_unknown_debtors_and_no_payment_settles_it():
    # Bernd holds the unit until 28.02.2026, Carla from 01.04.2026: the claim of March (due 02.03.) falls in the gap. It stays
    # open, marked with unknown debtors (None). Bernd's payment for March is no payment of a debtor: it is a credit of
    # the group he belonged to on the value date, else the last one ({Bernd}).
    unit = uuid.UUID(int=2)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, date(2026, 2, 28), None),
                OwnerPeriodInput(unit, CARLA, date(2026, 4, 1), None, None)]
    account = unit_account(claims('40.00', [2, 3, 4]), [credit(BERND, '40.00', 3)], holdings,
                           as_of=date(2026, 5, 1), period=YEAR_2026)
    rows = rows_of(account)
    assert (2026, 3, '40.00', '0.00', '40.00', None) in rows
    assert (2026, 3, '0.00', '40.00', '-40.00', [101]) in rows
    assert (2026, 2, '40.00', '0.00', '40.00', [101]) in rows
    assert (2026, 4, '40.00', '0.00', '40.00', [102]) in rows
    # due on 01.05.: February 40,00 + March 40,00 - the credit 40,00 + April 40,00
    assert account.due_balance == Decimal('80.00')


def test_the_owners_of_the_period_come_with_their_dates_and_a_group_is_the_owners_of_the_due_date():
    unit = uuid.UUID(int=2)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, date(2026, 6, 30), Decimal('50')),
                OwnerPeriodInput(unit, CARLA, SINCE, None, Decimal('50')),
                OwnerPeriodInput(unit, DORA, date(2027, 1, 1), None, Decimal('50'))]
    account = unit_account(claims('40.00', [6, 7]), [], holdings, as_of=date(2026, 12, 31), period=YEAR_2026)
    assert [(o.owner_profile_id.int, o.valid_from, o.valid_to) for o in account.owners] == [
        (101, SINCE, date(2026, 6, 30)), (102, SINCE, None)]
    assert rows_of(account) == [(2026, 6, '40.00', '0.00', '40.00', [101, 102]), (2026, 7, '40.00', '0.00', '40.00', [102])]


def test_a_refund_without_a_claim_is_a_negative_credit_of_the_payers_group():
    unit = uuid.UUID(int=3)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, None, Decimal('100'))]
    account = unit_account(claims('20.00', [3]), [credit(BERND, '20.00', 3), credit(BERND, '20.00', 3, out=True)], holdings,
                           as_of=date(2026, 4, 1), period=YEAR_2026)
    assert rows_of(account) == [(2026, 3, '20.00', '0.00', '20.00', [101])]


def test_the_owners_of_a_due_date_outside_the_period_are_named_too():
    # The period starts on 15.01.2026; January's claim is due on 02.01. (before it) when Bernd still owns the unit until
    # 10.01.: the account names him, or its claim of January would show debtors it does not list.
    unit = uuid.UUID(int=2)
    holdings = [OwnerPeriodInput(unit, BERND, SINCE, date(2026, 1, 10), Decimal('100')),
                OwnerPeriodInput(unit, CARLA, date(2026, 1, 11), None, Decimal('100'))]
    account = unit_account(claims('40.00', [1]), [], holdings, as_of=date(2026, 2, 1), period=(date(2026, 1, 15), date(2026, 3, 31)))
    assert [o.owner_profile_id.int for o in account.owners] == [101, 102]
    assert rows_of(account) == [(2026, 1, '40.00', '0.00', '40.00', [101])]
