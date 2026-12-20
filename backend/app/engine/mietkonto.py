"""M6 Mietkonto engine -- a layer of PURE functions (Soll/Ist/Saldo, derive).

m6-zahlungen-mietkonto.md section 2/3/6; ADR-0009 (Soll abgeleitet), ADR-0010.

HARD RULE (same as the rest of app/engine, SDD section 16):
  This module contains ONLY pure computation. It MUST NOT import from
  app.models, app.repositories, app.services, app.api, sqlalchemy, fastapi,
  or perform any DB / HTTP / file I/O. Everything in and out is Decimal,
  date, and frozen dataclasses.

  This separation is what makes the M6 arithmetic testable in isolation
  (Golden tests + property-based invariants, m6 section 7) and is the
  precondition for the deterministic DERIVED bridge into the M3/M4 abrechnung
  (derive_advance_total, section 6) WITHOUT touching the M3/M4 engine.

Three responsibilities, mirroring m6 section 2/3/6:

  1. Soll-Generierung (section 2) -- monthly scale (consistent with ADR-0007
     E4-3b), tag-exact partial months at lease start/end:
       tenant_expected_charges(lease, period) -> [ExpectedCharge]
       owner_expected_charges(owner_advance_lines, period) -> [ExpectedCharge]
     The Soll is DERIVED from contract/plan, never persisted (ADR-0009).

  2. Ist / Saldo (section 3) -- group Soll vs the booked, non-reversed payments
     per (period, type); offen = Soll - zugeordnetes Ist; running balance:
       account_statement(expected_charges, payments) -> MietkontoResult

  3. Abrechnungs-Anbindung (section 6) -- the DERIVED advance-payment sum, a
     pure filter+sum used by the M3/M4 service to fill advance_payments_total /
     paid_advances. Storno Variante A (section 6.6):
       derive_advance_total(payments, filter) -> Decimal

Money is ALWAYS Decimal, never float (architecture.md I4, ADR-0005). Soll/Ist
summation uses final cent amounts (m6 §3.1). Constant-rate partial months keep
the Largest-Remainder split (ADR-0005). Effective-dated rates accumulate exact
rate-days per month/component before a single final cent rounding.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from app.engine.fristen import FederalState, owner_installment_due_date, public_holidays, third_working_day

from app.engine.periods import (
    PLAN_MAX_INSTALMENTS, build_owner_cover, day_count, owner_at, plan_instalment_count,
)
from app.engine.types import OwnerPeriodInput
from app.engine.rounding import (
    CENT, advance_attributions_through, annual_advance_share_for_period,
    distribute_amount, monthly_advance_share_for_period, round_money as _money,
)

AdvanceMode = Literal["COMBINED", "SEPARATE"]


def rate_on(lease, changes, day: date):
    """Resolve one effective rate from ascending dated history."""
    return next((row for row in reversed(changes) if row.valid_from <= day), lease)


def advance_modes_for_period(lease, changes, start: date, end: date) -> frozenset[AdvanceMode | None]:
    """Return the rate meanings active over the given occupied window."""
    return frozenset([rate_on(lease, changes, start).advance_mode,
        *(row.advance_mode for row in changes if start < row.valid_from <= end)])


# Payment-type vocabulary (m6 section 1.3). Kept here as the engine's view of
# the controlled vocabulary; the DB CHECK in migration 0016 is the source of
# truth. The engine never invents a type.
PT_KALTMIETE = "KALTMIETE"
PT_NK_VORAUSZAHLUNG = "NK_VORAUSZAHLUNG"
PT_HK_VORAUSZAHLUNG = "HK_VORAUSZAHLUNG"
_TENANT_ADVANCE_TYPES = frozenset({PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG})
PT_HAUSGELD_VORSCHUSS = "HAUSGELD_VORSCHUSS"
PT_RUECKLAGENANTEIL = "RUECKLAGENANTEIL"
PT_SONDERZAHLUNG = "SONDERZAHLUNG"
PT_NACHZAHLUNG = "NACHZAHLUNG"
PT_KAUTION = "KAUTION"


def _months_in_period(period_start: date, period_end: date) -> list[tuple[int, int]]:
    """The (year, month) pairs the period touches, in chronological order.

    A period that begins/ends mid-month still yields that whole calendar month
    (the Soll for it is then computed tag-exact in tenant_expected_charges).
    """
    months: list[tuple[int, int]] = []
    y, m = period_start.year, period_start.month
    while (y, m) <= (period_end.year, period_end.month):
        months.append((y, m))
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1
    return months


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    """Tag-inclusive [first, last] day of a calendar month."""
    first = date(year, month, 1)
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    last = date.fromordinal(nxt.toordinal() - 1)
    return first, last


# ===========================================================================
# Inputs (frozen copies; the service maps ORM rows to these at the read-edge).
# ===========================================================================
@dataclass(frozen=True)
class RentChangeInput:
    """Full monthly rates effective from valid_from (inclusive), without I/O."""

    valid_from: date
    base_rent: Decimal
    advance_payment: Decimal
    heating_advance_payment: Decimal = Decimal('0.00')
    advance_mode: AdvanceMode | None = None

    def __post_init__(self) -> None:
        for name in ("base_rent", "advance_payment", "heating_advance_payment"):
            value = getattr(self, name)
            if not isinstance(value, Decimal):
                raise TypeError(f"{name} must be Decimal")
            if not value.is_finite() or value < 0 or value % CENT != 0:
                raise ValueError(f"{name} must be finite, non-negative and cent-exact")


@dataclass(frozen=True)
class LeaseChargeInput:
    """Frozen copy of a lease_agreement row for Soll generation (m6 section 2.1).

    valid_to is TAG-INCLUSIVE (last occupied day) -- the service converts the
    half-open DB bound via app.core.temporal.db_exclusive_to_engine_inclusive
    (ADR-0006), exactly like the M3 read-edge. None = open-ended.
    """

    lease_agreement_id: uuid.UUID
    valid_from: date
    valid_to: date | None
    base_rent: Decimal
    advance_payment: Decimal
    rent_changes: tuple[RentChangeInput, ...] = ()
    heating_advance_payment: Decimal = Decimal('0.00')
    advance_mode: AdvanceMode | None = None


@dataclass(frozen=True)
class OwnerAdvanceChargeInput:
    """Frozen copy of an OWNER_ADVANCE economic_plan_line (m6 section 2.2).

    annual_amount is the frozen planned_amount, split into cent-exact installments,
    one per calendar month of the plan period and at most twelve (ADR-0007 E4-3b,
    #602). One line per (owner, unit); the owner Soll per month sums the
    installments over their units (m6 section 2.2).
    """

    owner_profile_id: uuid.UUID
    unit_id: uuid.UUID | None
    annual_amount: Decimal


@dataclass(frozen=True)
class PaymentInput:
    """Frozen copy of a payment row (m6 section 1.2) for Ist / derivation.

    Only the fields the pure arithmetic needs. `is_booked` and `is_reversed`
    are pre-resolved by the service from status / reversed_by_id so the engine
    has no notion of the DB lifecycle (it just filters on the two booleans).
    """

    payment_id: uuid.UUID | None  # None only for other_scope: known by its amounts, not by an id (#803)
    payment_type: str
    direction: str  # 'IN' | 'OUT'
    amount: Decimal  # always positive; direction carries the sign
    period_year: int | None
    period_month: int | None
    lease_agreement_id: uuid.UUID | None = None
    tenant_profile_id: uuid.UUID | None = None
    owner_profile_id: uuid.UUID | None = None
    is_booked: bool = True
    is_reversed: bool = False  # True if reversed_by_id IS NOT NULL
    is_reversal: bool = False  # True if reverses_id IS NOT NULL (a Storno row)
    value_date: date | None = None
    combined_advance: bool = False
    unallocated_advance: bool = False
    # Paid into an account of another accounting scope than the one the statement reads: counted like any payment
    # of the lease, and summed up in MietkontoResult.other_scope_ist (#803).
    other_scope: bool = False

    @property
    def signed_amount(self) -> Decimal:
        """+amount for IN, -amount for OUT (for net Ist / balance, m6 §3)."""
        return self.amount if self.direction == "IN" else -self.amount


@dataclass(frozen=True)
class DepositResult:
    """Contractual deposit and active lifetime receipts/refunds, separate from rent."""

    expected_amount: Decimal
    paid_amount: Decimal
    refunded_amount: Decimal
    held_amount: Decimal


def deposit_statement(expected_amount: Decimal, payments: list[PaymentInput]) -> DepositResult:
    """Summarize one lease's deposit without interest or repayment assumptions."""
    active = [p for p in payments if p.payment_type == PT_KAUTION
              and p.is_booked and not p.is_reversed and not p.is_reversal]
    paid = sum((p.amount for p in active if p.direction == "IN"), Decimal("0.00"))
    refunded = sum((p.amount for p in active if p.direction == "OUT"), Decimal("0.00"))
    return DepositResult(_money(expected_amount), _money(paid), _money(refunded), _money(paid - refunded))


# ===========================================================================
# Soll (expected charges) -- DERIVED, monthly scale, tag-exact partial months.
# ===========================================================================
@dataclass(frozen=True)
class ExpectedCharge:
    """One monthly Soll position (m6 section 2.3).

    For a tenant: split rent, operating advances and heating advances so
    each advance credits its matching statement component (section 6.2). For an owner: the
    HAUSGELD_VORSCHUSS monthly Soll. `days_occupied`/`days_in_month` document a
    tag-exact partial month (full month => equal); they are nachrichtlich, the
    amount is already the final cent value.
    """

    period_year: int
    period_month: int
    payment_type: str
    amount: Decimal
    lease_agreement_id: uuid.UUID | None = None
    owner_profile_id: uuid.UUID | None = None
    days_occupied: int | None = None
    days_in_month: int | None = None
    due_date: date | None = None
    combined_advance: bool = False


def special_levy_expected_charges(
    allocations: list[tuple[date, Decimal]], owner_profile_id: uuid.UUID,
    period_start: date, period_end: date,
) -> list[ExpectedCharge]:
    """Frozen one-off obligations, in their due month, without daily proration."""
    return [ExpectedCharge(period_year=due.year, period_month=due.month,
        payment_type="SONDERZAHLUNG", amount=amount, owner_profile_id=owner_profile_id, due_date=due)
        for due, amount in allocations if period_start <= due <= period_end]


def _split_partial_month(monthly_amount: Decimal, days_occupied: int, days_in_month: int) -> Decimal:
    """Tag-exact partial-month share of `monthly_amount` (m6 section 2.1).

    The split routes through distribute_amount (ADR-0005 Largest-Remainder)
    over weights [days_occupied, days_not_occupied], taking the occupied share.
    This guarantees that, over the months of a split (e.g. a mid-month move-in),
    the occupied + the (theoretical) unoccupied parts sum EXACTLY to the full
    monthly amount -- no cent invented or lost (consistent with M3 day-split).

    A full month (days_occupied == days_in_month) returns monthly_amount
    unchanged (distribute over a single positive weight).
    """
    monthly_amount = _money(monthly_amount)
    if days_occupied >= days_in_month:
        return monthly_amount
    if days_occupied <= 0:
        return Decimal("0.00")
    days_rest = days_in_month - days_occupied
    occupied_share, _rest = distribute_amount(
        monthly_amount, [Decimal(days_occupied), Decimal(days_rest)]
    )
    return occupied_share


def _sum_rate_segments(segments: list[tuple[Decimal, int]], days_in_month: int) -> Decimal:
    """Round once after summing rate-days; preserve constant-rate day splits."""
    first_rate = segments[0][0]
    if all(rate == first_rate for rate, _days in segments):
        return _split_partial_month(first_rate, sum(days for _rate, days in segments), days_in_month)
    numerator = sum((rate * days for rate, days in segments), Decimal(0))
    return _money(numerator / Decimal(days_in_month))


# The payment types of a lease that have a Soll in its statement: exactly the types `tenant_expected_charges` charges
# (guarded by a test). Only their positions take part in the set-off of a surplus (#806), each type within itself;
# a payment of any other type on a lease (a settlement balance, NACHZAHLUNG, or a deposit, KAUTION) has no Soll to be
# paid beyond and settles nothing.
TENANT_SOLL_TYPES = frozenset({PT_KALTMIETE, PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG})


def tenant_expected_charges(
    lease: LeaseChargeInput,
    period_start: date,
    period_end: date,
    *, federal_state: FederalState | None = None,
) -> list[ExpectedCharge]:
    """Monthly tenant Soll over [period_start, period_end] (m6 section 2.1).

    Rent and operating charges per occupied month, plus HK_VORAUSZAHLUNG
    when the heating rate is positive. The lease is clamped to its own
    tag-inclusive [valid_from, valid_to]; a month the lease does not touch
    yields no charge. A month the lease only partially covers is tag-exact
    (section 2.1, provisional assumption F6-4: tagegenau, consistent with M3).

    Rent changes are full rates effective on their date (inclusive), regardless
    of input order. Base rates apply before the first change. Each component's
    rate-days are summed before its single monthly rounding.

    Deterministic order: chronological months, KALTMIETE, then NK, then HK per month.
    """
    changes = sorted(lease.rent_changes, key=lambda change: change.valid_from)
    for previous, current in zip(changes, changes[1:]):
        if previous.valid_from == current.valid_from:
            raise ValueError(f"Duplicate rent change date: {current.valid_from}")

    charges: list[ExpectedCharge] = []
    lease_end = lease.valid_to  # tag-inclusive; None = open-ended
    for year, month in _months_in_period(period_start, period_end):
        m_first, m_last = _month_bounds(year, month)
        # The occupied span = month ∩ lease ∩ settlement period.
        occ_start = max(m_first, lease.valid_from, period_start)
        occ_end = m_last if lease_end is None else min(m_last, lease_end)
        occ_end = min(occ_end, period_end)
        days_occupied = day_count(occ_start, occ_end)
        if days_occupied <= 0:
            continue
        days_in_month = day_count(m_first, m_last)
        rate = lease
        segment_start = occ_start
        rent_segments: list[tuple[Decimal, int]] = []
        nk_segments: list[tuple[Decimal, int]] = []
        hk_segments: list[tuple[Decimal, int]] = []
        modes = set()
        for change in changes:
            if change.valid_from <= occ_start:
                rate = change
                continue
            if change.valid_from > occ_end:
                break
            # The previous rate ends immediately before the change's first day.
            days = change.valid_from.toordinal() - segment_start.toordinal()
            modes.add(rate.advance_mode)
            rent_segments.append((rate.base_rent, days))
            nk_segments.append((rate.advance_payment, days))
            hk_segments.append((rate.heating_advance_payment, days))
            segment_start = change.valid_from
            rate = change
        days = day_count(segment_start, occ_end)
        modes.add(rate.advance_mode)
        rent_segments.append((rate.base_rent, days))
        nk_segments.append((rate.advance_payment, days))
        hk_segments.append((rate.heating_advance_payment, days))
        holidays = public_holidays(year, federal_state)
        if month == 12:
            holidays |= public_holidays(year + 1, federal_state)
        due = third_working_day(year, month, holidays, start_date=max(m_first, lease.valid_from))
        rent = _sum_rate_segments(rent_segments, days_in_month)
        nk = _sum_rate_segments(nk_segments, days_in_month)
        hk = _sum_rate_segments(hk_segments, days_in_month)
        charges.append(
            ExpectedCharge(
                period_year=year,
                period_month=month,
                payment_type=PT_KALTMIETE,
                due_date=due,
                amount=rent,
                lease_agreement_id=lease.lease_agreement_id,
                days_occupied=days_occupied,
                days_in_month=days_in_month,
            )
        )
        charges.append(
            ExpectedCharge(
                period_year=year,
                period_month=month,
                payment_type=PT_NK_VORAUSZAHLUNG,
                due_date=due,
                combined_advance=modes == {"COMBINED"},
                amount=nk,
                lease_agreement_id=lease.lease_agreement_id,
                days_occupied=days_occupied,
                days_in_month=days_in_month,
            )
        )
        if any(amount > 0 for amount, days in hk_segments if days > 0):
            charges.append(ExpectedCharge(period_year=year, period_month=month,
                payment_type=PT_HK_VORAUSZAHLUNG, amount=hk, due_date=due,
                lease_agreement_id=lease.lease_agreement_id,
                days_occupied=days_occupied, days_in_month=days_in_month))
    return charges


def owner_expected_charges(
    advance_lines: list[OwnerAdvanceChargeInput],
    owner_profile_id: uuid.UUID,
    period_start: date,
    period_end: date,
    *, owner_periods: list[OwnerPeriodInput] | None = None,
    plan_start: date | None = None,
    plan_end: date | None = None,
    monthly_due_day: int | None = None,
    federal_state: FederalState | None = None,
) -> list[ExpectedCharge]:
    """Monthly owner Hausgeld Soll over the period (m6 section 2.2).

    Each annual advance yields largest-remainder installments, one per calendar
    month of the plan period [plan_start, plan_end] and at most twelve, indexed
    from the plan's first calendar month (`plan_instalment_count`, the number the
    Wirtschaftsplan engine splits into as well, so a short plan charges its whole
    amount, #602). Without plan_end the plan period is unknown, not short: the
    twelve installments of a full year apply. The volume stays with its unit.

    An installment is owed in full by whoever owns the unit on its due date (#898): the
    regular due date of its month (`owner_due_date`), moved to the plan's first working
    day when it lies before the plan and to the plan's last day when it lies after it
    (`owner_installment_due_date`). That date is also the `due_date` of the charge.
    Nothing is split by days; an owner who sold before the date owes nothing of the
    installment, one who sold after it owes all of it. Concurrent co-owners owe what
    their own frozen advance and the shares passed to them make. Continuing co-owners
    retain their frozen cents; only departed owners' rates pass to successors. Ambiguous
    transfers fail instead of moving other shares, and so does a unit without an owner on
    a day of the plan months, whether a due date falls on it or not. Each holder carries
    one rate per installment, so one walk from the plan's beginning applies every
    transfer to all installments and installment k is read at the due date of month k.
    Without history, retain each frozen owner's own installments.

    [F6-5] no finalized plan => caller passes no advance_lines => empty Soll
    (the Hausgeld-Konto then shows only Ist, no Soll abgleich); the engine does
    not invent a Soll.
    """
    charges: list[ExpectedCharge] = []
    first_month = plan_start or period_start
    count = PLAN_MAX_INSTALMENTS if plan_end is None else plan_instalment_count(first_month, plan_end)
    installments = [(ln, distribute_amount(ln.annual_amount, [Decimal(1)] * count)) for ln in advance_lines]
    months = _months_in_period(first_month, period_end)[:count]
    due_dates = [owner_installment_due_date(year, month, monthly_due_day, plan_start=plan_start, plan_end=plan_end,
                                            federal_state=federal_state) for year, month in months]
    monthly_totals = [Decimal("0.00")] * len(months)
    if owner_periods is None:
        for k in range(len(months)):
            monthly_totals[k] = sum((amounts[k] for ln, amounts in installments
                if ln.owner_profile_id == owner_profile_id), Decimal("0.00"))
    else:
        # Only a unit's own frozen advance funds its dated successors.
        unit_lines: dict[uuid.UUID, list[tuple[uuid.UUID, list[Decimal]]]] = {}
        for ln, amounts in installments:
            if ln.unit_id is None:
                raise ValueError("Hausgeld plan line has no unit")
            unit_lines.setdefault(ln.unit_id, []).append((ln.owner_profile_id, amounts))
        for unit, lines_here in sorted(unit_lines.items(), key=lambda pair: str(pair[0])):
            nonzero = [k for k in range(len(months)) if any(amounts[k] for _, amounts in lines_here)]
            if not nonzero:
                continue
            last = nonzero[-1]
            # The days of the plan months up to the last installment need an owner (the unit is never
            # owner-less); the plan days only, and a due date a weekend pushed into the next month too.
            first_day = _month_bounds(*months[0])[0]
            last_day = _month_bounds(*months[last])[1]
            if plan_start is not None:
                first_day = max(first_day, plan_start)
            if plan_end is not None:
                last_day = min(last_day, plan_end)
            last_day = max(last_day, *due_dates[:last + 1])
            cover = build_owner_cover(unit, first_day, last_day, owner_periods)
            boundaries = sorted({first_day, *(p.start for p in cover),
                *(date.fromordinal(p.end.toordinal() + 1) for p in cover if p.end < last_day)})
            # Each holder carries one rate per installment index, so one walk from the plan
            # start applies every transfer to all installments.
            previous = {oid: list(amounts) for oid, amounts in lines_here}
            held: list[tuple[date, dict[uuid.UUID, list[Decimal]]]] = []
            for start in boundaries:
                owners = owner_at(owner_periods, unit, start)
                if len(owners) > 1 and any(o.mea_share is None or o.mea_share <= 0 for o in owners):
                    raise ValueError("Co-ownership requires positive shares for Hausgeld")
                active = {o.owner_profile_id for o in owners}
                rates = {oid: vector for oid, vector in previous.items() if oid in active}
                departed = set(previous) - active
                successors = [o for o in owners if o.owner_profile_id not in previous]
                # A sole remaining co-owner is an unambiguous full buyer.
                if departed and not successors and len(owners) == 1:
                    successors = owners
                if bool(departed) != bool(successors):
                    raise ValueError("Ownership does not identify successors of the frozen advances")
                if len(departed) > 1 and len(successors) > 1:
                    raise ValueError("Several concurrent transfers do not identify individual successors")
                if successors:
                    shares = [o.mea_share if len(successors) > 1 else Decimal(1) for o in successors]
                    received = {o.owner_profile_id: list(rates.get(o.owner_profile_id, [Decimal(0)] * count))
                        for o in successors}
                    for c in range(count):
                        transferred = sum((previous[oid][c] for oid in departed), Decimal(0))
                        for op, amount in zip(successors, distribute_amount(transferred, shares)):
                            received[op.owner_profile_id][c] += amount
                    rates.update(received)
                previous = rates
                held.append((start, rates))
            for k in range(last + 1):
                # The holders on the due date of installment k, each with the rate of installment k.
                rates = next((holders for since, holders in reversed(held) if since <= due_dates[k]), held[0][1])
                if owner_profile_id in rates:
                    monthly_totals[k] += rates[owner_profile_id][k]
    for (year, month), monthly_total, due in zip(months, monthly_totals, due_dates):
        days_in_month = day_count(*_month_bounds(year, month))
        if monthly_total and (year, month) >= (period_start.year, period_start.month):
            charges.append(ExpectedCharge(period_year=year, period_month=month,
                payment_type=PT_HAUSGELD_VORSCHUSS, amount=monthly_total,
                owner_profile_id=owner_profile_id, days_occupied=days_in_month, days_in_month=days_in_month,
                due_date=due))
    return charges


# ===========================================================================
# Ist / Saldo / offene Posten (m6 section 3).
# ===========================================================================
@dataclass(frozen=True)
class OpenItem:
    """The DERIVED saldo per (period, type, optional due date) -- m6 section 1.4 / 3.

    open = Soll - zugeordnetes Ist.
      open > 0 -> Rückstand (owes); open < 0 -> Guthaben; 0 -> ausgeglichen.
    On a lease the Ist of a position includes what the surplus of another position of the same calendar year and
    payment type settled on it (`_set_off_surplus`, #806); the sum of Ist over those positions stays what was paid.
    NOT persisted (ADR-0009): purely computed and returned read-only.
    """

    period_year: int
    period_month: int | None
    payment_type: str
    soll: Decimal
    ist: Decimal
    open_amount: Decimal  # soll - ist
    due_date: date | None = None
    is_due: bool | None = None
    # The dated changes of Ist of the position (the value date and the signed amount of each payment), kept with
    # `include_payment_dates` and always for a booking without a year, whose value dates are its due dates (#1187).
    payment_changes: tuple[tuple[date, Decimal], ...] = ()
    combined_advance: bool = False
    reconciled_advance: bool = False

    @property
    def is_arrears(self) -> bool:
        return self.open_amount > 0

    @property
    def is_credit(self) -> bool:
        return self.open_amount < 0


@dataclass(frozen=True)
class MietkontoResult:
    """Soll/Ist/Saldo over a period (m6 section 3.1).

    `open_items` is one row per (period_year, period_month, payment_type), with
    separate due dates for frozen one-off obligations. Totals are cent-exact
    sums (no re-round).
    `balance` = soll_total - ist_total (>0 = owes; <0 = overpaid/credit).
    `other_scope_ist` is the part of `ist_total` that came from payments marked `other_scope`
    (a lease's debt counts every booked payment of the lease whichever accounting scope's account
    received it, #803); None when no such payment counts.
    """

    open_items: tuple[OpenItem, ...]
    soll_total: Decimal
    ist_total: Decimal
    balance: Decimal
    due_balance: Decimal | None = None
    not_yet_due_balance: Decimal | None = None
    other_scope_ist: Decimal | None = None


def _ist_key(p: PaymentInput) -> tuple[int | None, int | None, str]:
    return (p.period_year, p.period_month, p.payment_type)


def _in_period(
    year: int | None, month: int | None, period: tuple[date, date] | None, value_date: date | None = None,
) -> bool:
    """Whether a position or a payment of (year, month) belongs to the period (None: every one does).

    By the month it names, by the year when it names no month, exactly as a payment's assigned period is read
    for a statement (`PaymentService._scope_payments_to_period`); a booking without a year is read by its value date
    (one without a value date is in).
    """
    if period is None:
        return True
    start, end = period
    if year is None:
        return value_date is None or start <= value_date <= end
    if month is None:
        return start.year <= year <= end.year
    return (start.year, start.month) <= (year, month) <= (end.year, end.month)


def _unassigned_groups(
    ist: Decimal, changes: list[tuple[date, Decimal]], period: tuple[date, date] | None,
) -> list[tuple[Decimal, list[tuple[date, Decimal]], bool]]:
    """The money booked without a year of one type as (Ist, dated changes, outside the period) groups.

    A booking without a year counts in the calendar year of its value date, so the bookings of two years are two
    positions; the bookings of one year that the period holds and those it does not hold are two positions as well,
    because the period lists only the money whose value date it holds. Money without a value date is one group
    of its own, first, and is in.
    """
    groups: dict[tuple[int, bool], list[tuple[date, Decimal]]] = {}
    for day, delta in changes:
        groups.setdefault((day.year, period is not None and not period[0] <= day <= period[1]), []).append((day, delta))
    undated = _money(ist - sum((delta for _, delta in changes), Decimal("0.00")))
    result = [(undated, [], False)] if undated or not groups else []
    for (year, outside) in sorted(groups):
        result.append((_money(sum((delta for _, delta in groups[year, outside]), Decimal("0.00"))),
                       groups[year, outside], outside))
    return result


def _due_on(item: OpenItem) -> date:
    """The day a position of a month falls due."""
    return item.due_date or date(item.period_year, item.period_month or 1, 1)


def _surplus_lots(item: OpenItem) -> list[list]:
    """What a credit position holds as [value date or None, amount] lots, the oldest money first.

    The booked payments of the position, in the order of their value dates, cover its Soll first; what exceeds it
    after a payment is a lot of that payment's value date. A payment paid back (OUT) takes the latest lots back
    first. Money without a known value date (a booking without one) comes first as one lot without a date, so the
    lots always add up to the credit.
    """
    credit = -item.open_amount
    lots: list[list] = []
    paid = held = Decimal("0.00")
    for day, delta in sorted(item.payment_changes):
        paid += delta
        change = max(paid - item.soll, Decimal("0.00")) - held
        held += change
        if change > 0:
            lots.append([day, change])
        while change < 0 and lots:
            take = min(-change, lots[-1][1])
            lots[-1][1] -= take
            change += take
            if not lots[-1][1]:
                lots.pop()
    known = sum((amount for _, amount in lots), Decimal("0.00"))
    if known < credit:
        lots.insert(0, [None, credit - known])
    while known > credit:
        take = min(known - credit, lots[-1][1])
        lots[-1][1] -= take
        known -= take
        if not lots[-1][1]:
            lots.pop()
    return lots


def _set_off_surplus(items: list[OpenItem], as_of: date) -> list[OpenItem]:
    """Settle the oldest due open positions with the surplus other positions hold (owner decision of #806).

    A credit position (open < 0) is money paid beyond what that position owed. Its lots settle the open
    positions of the same calendar year and the same payment type that are due at `as_of`, the oldest due date
    first and, on one due date, in the order of the open items; the oldest money is used first. Nothing is set off
    across the year end or between payment types. A position that is not yet due is never settled, so a surplus
    larger than the due debt of its year and type stays a credit. The positions keep their Soll; Ist and open
    amount move, the settled part of a payment is named on the position it settles with the value date of the
    payment that produced the surplus, so that interest on it ends there and not before. Totals stay as they are.
    The year of a position is the year of its month; a payment without an assigned year counts in the year of its
    value date (one without a value date in no year), a refund without a year is no position of a year and is not
    settled.
    Only positions of the types that have a Soll on a lease (`TENANT_SOLL_TYPES`) take part, as a surplus or as
    a debt: a payment of another type is no money paid beyond a charge, and a position of another type is no
    charge that a surplus of rent or advances was meant for.
    """
    pools: dict[tuple[int, str], list[list]] = {}
    dues: dict[tuple[int, str], list[int]] = {}
    for index, item in enumerate(items):
        if item.payment_type not in TENANT_SOLL_TYPES:
            continue
        if item.open_amount < 0:
            for day, amount in _surplus_lots(item):
                year = item.period_year if item.period_year is not None else day.year if day is not None else None
                if year is not None:
                    pools.setdefault((year, item.payment_type), []).append([day, index, amount])
        elif item.open_amount > 0 and item.period_year is not None and _due_on(item) <= as_of:
            dues.setdefault((item.period_year, item.payment_type), []).append(index)
    settled = [Decimal("0.00")] * len(items)
    moved = [Decimal("0.00")] * len(items)
    changes: list[dict[date, Decimal]] = [{} for _ in items]
    for key in pools.keys() & dues.keys():
        pool = sorted(pools[key], key=lambda lot: (lot[0] or date.min, lot[1]))
        pending = iter(pool)
        lot = next(pending, None)
        for target in sorted(dues[key], key=lambda index: (_due_on(items[index]), index)):
            need = items[target].open_amount
            while need > 0 and lot is not None:
                day, source, amount = lot
                take = min(need, amount)
                need -= take
                settled[target] += take
                moved[source] += take
                if day is not None:
                    changes[target][day] = changes[target].get(day, Decimal("0.00")) + take
                    changes[source][day] = changes[source].get(day, Decimal("0.00")) - take
                lot[2] -= take
                if not lot[2]:
                    lot = next(pending, None)
    result = []
    for index, item in enumerate(items):
        if not (settled[index] or moved[index]):
            result.append(item)
            continue
        merged = dict(item.payment_changes)
        for day, delta in changes[index].items():
            merged[day] = merged.get(day, Decimal("0.00")) + delta
        result.append(replace(
            item, ist=_money(item.ist + settled[index] - moved[index]),
            open_amount=_money(item.open_amount - settled[index] + moved[index]),
            payment_changes=tuple(sorted((day, delta) for day, delta in merged.items() if delta))))
    return result


def _show_period_soll(items: list[OpenItem], period_charges: list[ExpectedCharge]) -> list[OpenItem]:
    """The listed positions with the Soll of the period itself instead of that of the whole month.

    The set-off reads every month in full; a statement over a period that starts or ends inside a month has always
    shown that month day-accurate. A position the period has no charge for (the lease ends before the period starts
    inside the month) is shown with no Soll, and not at all when nothing was paid on it.
    """
    shown: dict[tuple[int, int | None, str], Decimal] = {}
    for charge in period_charges:
        key = (charge.period_year, charge.period_month, charge.payment_type)
        shown[key] = shown.get(key, Decimal("0.00")) + _money(charge.amount)
    listed = []
    for item in items:
        key = (item.period_year, item.period_month, item.payment_type)
        if key not in shown and item.soll and not item.ist:
            continue
        soll = shown.get(key, Decimal("0.00"))
        listed.append(item if soll == item.soll else replace(item, soll=soll, open_amount=_money(soll - item.ist)))
    return listed


def account_statement(
    expected_charges: list[ExpectedCharge],
    payments: list[PaymentInput],
    *, as_of: date | None = None, include_payment_dates: bool = False, set_off_surplus: bool = False,
    period: tuple[date, date] | None = None, period_charges: list[ExpectedCharge] | None = None,
    dunning_period: tuple[date, date] | None = None,
) -> MietkontoResult:
    """Soll vs Ist per (period, type) -> offene Posten + Saldo (m6 section 3.1).

    Ist counts ONLY booked, non-reversed, non-reversal payments (Storno
    Variante A, section 6.6) and uses the SIGNED amount (an OUT reduces Ist --
    e.g. a Guthaben-Rueckzahlung). Grouping key: (period_year, period_month,
    payment_type). A payment with period_month=None groups under that type for
    the (year, None) bucket (a Pauschalzahlung for the whole period).

    Dated one-off charges retain their due dates; each monthly payment bucket
    is applied once, oldest due first. Recurring monthly charges are unchanged.
    Deterministic order: by (year, month-or-0, payment_type, due_date).
    With as_of, partition the signed open amounts by their existing due dates,
    inclusive of the cutoff. Undated buckets fall back to their period start;
    bookings without a period are due. No payment allocation or total changes.

    set_off_surplus (a lease's statement, #806; needs as_of, the reference date): what a position was paid
    beyond its Soll settles the oldest due open positions of the same calendar year and the same payment type
    (`_set_off_surplus`, only the types in `TENANT_SOLL_TYPES` take part), never across the year end and never
    between rent and advances. Only the split of the same Ist over the positions changes, never a total.

    period (the lease's statement): the charges and payments given are those of the complete calendar years the
    period touches, and all of them take part in the set-off, so that a month the period starts or ends in is read
    in full and a payment of the whole month is never taken for a surplus; the statement lists only the positions
    of the months the period names (`_in_period`), as they stand after the set-off. Its totals and its due and not
    yet due balances add up those listed positions, so the rows, the balance and the due balance always agree. For
    the whole of the years touched they are what was charged and paid. The period selects what is shown, it never
    changes what a position owes.

    period_charges (with the period): the charges of the period itself, `tenant_expected_charges` over the period
    as every statement shows them, day-accurate in a month the period starts or ends in. The listed positions show
    this Soll; the Ist they hold is the one the set-off over the complete years left on them.
    """
    # Dunning uses every yearless booking through the reference date, then selects the claims of its period.
    # The annual set-off must run with its existing grouping before the remaining yearless money is settled (#1439).
    if dunning_period is not None and as_of is None:
        raise ValueError("Dunning positions need the reference date (as_of)")
    if set_off_surplus and as_of is None:
        raise ValueError("The set-off of a surplus needs the reference date (as_of)")
    payments = [p for p in payments if p.is_booked and not p.is_reversed and not p.is_reversal]
    if dunning_period is not None:
        payments = [p for p in payments if p.period_year is not None or p.value_date is None or p.value_date <= as_of]
    elsewhere = [p.signed_amount for p in payments
                 if p.other_scope and _in_period(p.period_year, p.period_month, period, p.value_date)]
    heating_periods = {(c.period_year, c.period_month) for c in expected_charges if c.payment_type == PT_HK_VORAUSZAHLUNG}
    combined_prepayments = {(p.period_year, p.period_month) for p in payments if p.combined_advance}
    reconciled_periods = heating_periods & combined_prepayments
    if reconciled_periods:
        # Named credits stay on their booked components. Where one component
        # is already overpaid, only the joint receipts can cover the other.
        component_open = {}
        for charge in expected_charges:
            if charge.payment_type in (PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG):
                key = (charge.period_year, charge.period_month, charge.payment_type)
                component_open[key] = component_open.get(key, Decimal(0)) + charge.amount
        for payment in payments:
            key = _ist_key(payment)
            if key in component_open and not payment.combined_advance:
                component_open[key] -= payment.signed_amount
        heating_only = set()
        for year, month in tuple(reconciled_periods):
            operating = component_open.get((year, month, PT_NK_VORAUSZAHLUNG), Decimal(0))
            heating = component_open[(year, month, PT_HK_VORAUSZAHLUNG)]
            if operating < 0 or heating < 0:
                reconciled_periods.remove((year, month))
                if operating < 0 < heating:
                    heating_only.add((year, month))
        payments = [
            replace(p, payment_type=PT_HK_VORAUSZAHLUNG)
            if p.combined_advance and (p.period_year, p.period_month) in heating_only else p
            for p in payments
        ]
    # Otherwise a joint receipt covers the same-day components together.
    if reconciled_periods:
        def joint(charges):
            return [
                replace(c, payment_type=PT_NK_VORAUSZAHLUNG, combined_advance=True)
                if c.payment_type in (PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG)
                and (c.period_year, c.period_month) in reconciled_periods else c
                for c in charges
            ]
        expected_charges = joint(expected_charges)
        if period_charges is not None:
            period_charges = joint(period_charges)
    combined_periods = {(c.period_year, c.period_month) for c in expected_charges if c.combined_advance}
    if combined_periods:
        # Also credit separately booked heating when the assigned month now
        # has one joint obligation. This changes no booked payment or type.
        payments = [
            replace(p, payment_type=PT_NK_VORAUSZAHLUNG)
            if p.payment_type == PT_HK_VORAUSZAHLUNG and (p.period_year, p.period_month) in combined_periods else p
            for p in payments
        ]

    # Aggregate Soll per key.
    soll_by_key: dict[tuple[int | None, int | None, str], Decimal] = {}
    dated_soll: dict[tuple[int | None, int | None, str], dict[date, Decimal]] = {}
    combined_keys = {(c.period_year, c.period_month, c.payment_type) for c in expected_charges if c.combined_advance}
    for c in expected_charges:
        key = (c.period_year, c.period_month, c.payment_type)
        soll_by_key[key] = soll_by_key.get(key, Decimal("0.00")) + _money(c.amount)
        if c.due_date is not None:
            dates = dated_soll.setdefault(key, {})
            dates[c.due_date] = dates.get(c.due_date, Decimal("0.00")) + _money(c.amount)

    # Dunning can retain the dates of the same allocations for interest.
    # Neither the allocation order nor the resulting open balances change.
    # The set-off needs them too: it places a payment without a year by its value date, and a dunning notice dates
    # such a booking by it, so a booking without a year always keeps them (#1187).
    dated_ist: dict[tuple[int | None, int | None, str], dict[date, Decimal]] = {}
    # Aggregate Ist per key (booked, not reversed, not a reversal-of -> net).
    ist_by_key: dict[tuple[int | None, int | None, str], Decimal] = {}
    hidden_yearless_ist: dict[tuple[int | None, int | None, str], Decimal] = {}
    hidden_yearless_dates: dict[tuple[int | None, int | None, str], dict[date, Decimal]] = {}
    for p in payments:
        key = _ist_key(p)
        # Other scopes' yearless money can settle assigned dues under #803/#806, but a notice's yearless
        # claims are settled only within its own scope (#1439). Keep the hidden rows separate for set-off.
        hidden = dunning_period is not None and p.period_year is None and p.other_scope
        nets = hidden_yearless_ist if hidden else ist_by_key
        dates_by_key = hidden_yearless_dates if hidden else dated_ist
        if (include_payment_dates or set_off_surplus or p.period_year is None) and p.value_date is not None:
            daily = dates_by_key.setdefault(key, {})
            daily[p.value_date] = daily.get(p.value_date, Decimal("0")) + p.signed_amount
        nets[key] = nets.get(key, Decimal("0.00")) + p.signed_amount

    all_keys = set(soll_by_key) | set(ist_by_key)
    items: list[OpenItem] = []
    outside_period: set[int] = set()  # the positions (by index) of bookings without a year that the period does not hold
    soll_total = Decimal("0.00")
    ist_total = Decimal("0.00")
    for key in sorted(all_keys, key=lambda k: (k[0] or 0, k[1] or 0, k[2])):
        soll = _money(soll_by_key.get(key, Decimal("0.00")))
        ist = _money(ist_by_key.get(key, Decimal("0.00")))
        soll_total += soll
        ist_total += ist
        dates = dated_soll.get(key)
        changes = sorted(dated_ist.get(key, {}).items())
        if dates:
            # Payments have a month, not a levy ID: consume that month's money
            # oldest due first, exactly once. Future levies must not accelerate
            # arrears, and surplus credit remains on the last dated position
            # (until `_set_off_surplus` moves it, where the statement asks for that).
            remaining = ist
            dated_amounts = sorted(dates.items())
            undated = soll - sum(dates.values(), Decimal("0.00"))
            if undated:
                fallback = date(key[0], key[1] or 1, 1)
                dates = {**dates, fallback: dates.get(fallback, Decimal("0.00")) + undated}
                dated_amounts = sorted(dates.items())
            for index, (due, amount) in enumerate(dated_amounts):
                last = index == len(dated_amounts) - 1
                paid = remaining if last else min(remaining, amount)
                remaining -= paid
                # Apply the same oldest-due-first allocation to each day's
                # cumulative Ist. Pass only the unallocated deltas to the next row.
                prior = paid - sum((delta for _, delta in changes), Decimal("0")) + remaining
                allocated = prior if last else min(prior, amount)
                paid_changes = []
                remainder_changes = []
                for day, delta in changes:
                    prior += delta
                    next_allocated = prior if last else min(prior, amount)
                    change = next_allocated - allocated
                    if change:
                        paid_changes.append((day, change))
                    if delta != change:
                        remainder_changes.append((day, delta - change))
                    allocated = next_allocated
                changes = remainder_changes
                items.append(OpenItem(period_year=key[0], period_month=key[1], payment_type=key[2],
                    soll=amount, ist=paid, open_amount=_money(amount - paid), due_date=due,
                    payment_changes=tuple(paid_changes), combined_advance=key in combined_keys,
                    reconciled_advance=key in combined_keys and key[:2] in reconciled_periods))
        else:
            # A booking without a year is positioned by the calendar year of its value date and by whether the
            # period holds it (`_unassigned_groups`); the set-off reads all of them, the period lists those it holds.
            groups = _unassigned_groups(ist, changes, period) if set_off_surplus and key[0] is None else [(ist, changes, False)]
            for held, dated, outside in groups:
                if outside:
                    outside_period.add(len(items))
                items.append(OpenItem(period_year=key[0], period_month=key[1], payment_type=key[2],
                    soll=soll, ist=held, open_amount=_money(soll - held), payment_changes=tuple(dated)))
    if set_off_surplus:
        visible_count = len(items)
        for key, ist in hidden_yearless_ist.items():
            groups = _unassigned_groups(ist, sorted(hidden_yearless_dates.get(key, {}).items()), period)
            items += [OpenItem(period_year=None, period_month=key[1], payment_type=key[2], soll=Decimal("0.00"),
                               ist=held, open_amount=-held, payment_changes=tuple(dated)) for held, dated, _ in groups]
        items = _set_off_surplus(items, as_of)[:visible_count]
        if not include_payment_dates:
            # A booking without a year keeps its dates: they are its due dates in a dunning (`dated_positions`, #1187).
            items = [item if item.period_year is None else replace(item, payment_changes=()) for item in items]
    if dunning_period is not None:
        # dunning imports OpenItem from this module; import its allocation only when the caller asks for it.
        from app.engine.dunning import dunning_period_positions

        items = dunning_period_positions(items, dunning_period)
        # The allocation selected claims by their dates; the original row indices no longer apply.
        outside_period.clear()
    if period is not None:
        # A position of money outside the period is no row of it; one that holds nothing any more (its money settled
        # other positions) changes no figure and stays listed, as it always was.
        items = [item for index, item in enumerate(items) if _in_period(item.period_year, item.period_month, period)
                 and (index not in outside_period or not (item.ist or item.open_amount))]
        if period_charges is not None:
            items = _show_period_soll(items, period_charges)
    if period is not None or dunning_period is not None:
        soll_total = sum((item.soll for item in items), Decimal("0.00"))
        ist_total = sum((item.ist for item in items), Decimal("0.00"))
    due_balance = None
    not_yet_due_balance = None
    if as_of is not None:
        items = [replace(item, is_due=item.period_year is None or (item.due_date or
            date(item.period_year, item.period_month or 1, 1)) <= as_of) for item in items]
        due_balance = sum((item.open_amount for item in items if item.is_due), Decimal('0.00'))
        not_yet_due_balance = _money(soll_total - ist_total - due_balance)
    return MietkontoResult(
        open_items=tuple(items),
        soll_total=_money(soll_total),
        ist_total=_money(ist_total),
        balance=_money(soll_total - ist_total),
        due_balance=due_balance,
        not_yet_due_balance=not_yet_due_balance,
        other_scope_ist=_money(sum(elsewhere, Decimal("0.00"))) if elsewhere else None,
    )


# ===========================================================================
# Abrechnungs-Anbindung -- the DERIVED advance-payment sum (m6 section 6.1).
# ===========================================================================
@dataclass(frozen=True)
class AdvanceFilter:
    """Select the payment types for one derived amount.

    types: the payment_type(s) that feed this size (e.g. {NK_VORAUSZAHLUNG} for
    the BK advance). WEG derives HAUSGELD_VORSCHUSS and RUECKLAGENANTEIL
    separately with identical period and Storno rules. WEG paid is
    H + min(max(R, 0), max(Soll - H, 0)); absent plan Soll credits no reserve
    (#401). The draft reserve ledger counts the same covered reserve once and
    keeps any excess in full (#447); rental/BK selection is unchanged.
    """

    types: frozenset[str]
    year: int
    lease_agreement_id: uuid.UUID | None = None
    owner_profile_id: uuid.UUID | None = None

    def matches(self, payment: PaymentInput) -> bool:
        return (
            payment.is_booked and not payment.is_reversed and not payment.is_reversal
            and payment.payment_type in self.types and payment.period_year == self.year
            and (self.lease_agreement_id is None or payment.lease_agreement_id == self.lease_agreement_id)
            and (self.owner_profile_id is None or payment.owner_profile_id == self.owner_profile_id)
        )


def _sum_advances(payments: list[PaymentInput]) -> Decimal:
    return _money(sum((
        p.signed_amount if p.payment_type in _TENANT_ADVANCE_TYPES else p.amount
        for p in payments
    ), Decimal("0.00")))


def derive_advance_total(
    payments: list[PaymentInput],
    filt: AdvanceFilter,
) -> Decimal:
    """Σ amount of booked, non-reversed payments matching `filt` (m6 §6.1).

    Storno Variante A (section 6.6): a payment counts iff it is booked, NOT
    reversed (reversed_by_id IS NULL) and NOT itself a reversal row
    (reverses_id IS NULL). A reversed original + its Storno therefore BOTH drop
    out -> net null, no sign juggling.

    The filter is period- and addressee-exact (section 6.2/6.3): period_year
    must equal filt.year; if a lease/owner is given, it must match. This is the
    SAME value the MANUAL path would carry, so feeding it through the unchanged
    M3/M4 engine yields a bit-identical result (m6 §6.7 / I6-E).

    Tenant advance refunds reduce the corresponding NK or HK total. Hausgeld
    uses gross amounts here, with direction applied separately by its period
    derivation.
    """
    return _sum_advances([p for p in payments if filt.matches(p)])


@dataclass(frozen=True)
class AdvanceCredit:
    """Frozen credit for one assigned year/month bucket."""

    year: int
    month: int | None
    period_start: date
    period_end: date
    amount: Decimal
    combined_amount: Decimal = Decimal("0.00")
    unallocated_amount: Decimal = Decimal("0.00")


def tenant_refund_buckets(
    payments: list[PaymentInput], frozen: list[AdvanceCredit],
) -> set[tuple[int, int | None]]:
    """Find signed buckets in one scoped input, including frozen refund effects."""
    return {
        (p.period_year, p.period_month) for p in payments
        if p.payment_type in _TENANT_ADVANCE_TYPES and p.direction == "OUT" and p.period_year is not None
        and p.is_booked and not p.is_reversal and not p.is_reversed
    } | {
        (credit.year, credit.month) for credit in frozen
        if min(credit.amount, credit.combined_amount, credit.unallocated_amount,
               credit.amount - credit.combined_amount - credit.unallocated_amount) < 0
    }


def tenant_reversal_buckets(payments: list[PaymentInput]) -> set[tuple[int, int | None]]:
    """Find the buckets of tenant advances that were reversed, an advance or a refund alike.

    A reversed payment and its Storno both drop out of the booked advances (`AdvanceFilter.matches`), so a bucket
    shows no sign of the reversal afterwards; this reads the rows before that filter. A Storno cannot itself be
    reversed, so a corrected booking is a new payment and a chain of corrections marks its bucket once, however long it
    is. Whether a reversal came before or after a statement froze its month cannot be told from the rows.
    """
    return {
        (p.period_year, p.period_month) for p in payments
        if p.payment_type in _TENANT_ADVANCE_TYPES and p.period_year is not None and p.is_booked
        and (p.is_reversed or p.is_reversal)
    }


def derive_advance_credits_for_period(
    payments: list[PaymentInput],
    filt: AdvanceFilter,
    period_start: date,
    period_end: date,
    *, lease_start: date | None = None, lease_end: date | None = None,
    finalized_credits: tuple[AdvanceCredit, ...] = (),
    finalized_windows: tuple[tuple[date, date], ...] = (),
    reconcile_reversals: bool = True,
) -> tuple[AdvanceCredit, ...]:
    """Select stable month shares, substituting already frozen credits after edits.

    Replace the current expected shares of other finalized windows with what
    their snapshots actually credited. Open drafts may share an outstanding
    adjustment until one finalizes; the final window receives the remainder.
    With fixed lease dates and payments each substitution is zero.

    A bucket whose booked net fell below what the finalized windows credited for it (an advance reversed after
    another statement froze its month, down to a net of zero) is reconciled like a refunded one: the statement
    derived next takes the difference, below zero if need be, and the finalized statements are never recomputed.
    Every other bucket keeps the zero floor.

    `finalized_windows` names the bounds of every finalized statement that froze a breakdown of its credits, which
    lists a bucket only when the bucket held a booked advance. A bucket such a statement lists no credit for was
    credited 0.00 by it: an advance booked for that month afterwards is reconciled like one that was reversed, the
    statement derived next takes the share of the days that statement covered. A window that never overlapped the
    month, or whose lease days do not include it, shares nothing of it, so such a month behaves as without the window.

    A finalized window of the same bounds (another accounting scope's: the
    database allows identical periods across scopes) credited these very days:
    what it froze, summed over all such windows, is credited already, so this
    statement credits the share of its days less that, and the credits of
    all statements of one lease add up to what was paid.
    """
    if not period_start.year <= filt.year <= period_end.year:
        return ()
    active = [p for p in payments if filt.matches(p)]

    def comparable(start, end):
        return end < period_start or start > period_end or (start, end) == (period_start, period_end)

    frozen = [credit for credit in finalized_credits
              if credit.year == filt.year and comparable(credit.period_start, credit.period_end)]
    recorded = {(start, end) for start, end in finalized_windows
                if start.year <= filt.year <= end.year and comparable(start, end)}
    tenant = bool(filt.types & _TENANT_ADVANCE_TYPES)
    signed_buckets = tenant_refund_buckets(active, frozen) if tenant else set()
    year_start = date(filt.year, 1, 1)
    credits = []
    for month in [*range(1, 13), None]:
        bucket = [p for p in active if p.period_month == month]
        total = _sum_advances(bucket)
        # A reversal removes the payment and its Storno from `active`, so the bucket shows no sign of it: what
        # finalized statements credited more than the bucket nets to is the trace.
        credited = sum((credit.amount for credit in frozen if credit.month == month), Decimal("0.00"))
        signed = (filt.year, month) in signed_buckets or (reconcile_reversals and tenant and credited > total)
        if not total and not signed:
            continue
        combined = _sum_advances([p for p in bucket if p.combined_advance])
        unallocated = _sum_advances([p for p in bucket if p.unallocated_advance])
        operating = total - combined - unallocated
        negative = -sum(value for value in (combined, unallocated, operating) if value < 0)
        offset = min(negative, total + negative)

        def share(value, start, end):
            args = (value, filt.year, start, end)
            span = {"lease_start": lease_start, "lease_end": lease_end}
            if month is None:
                return annual_advance_share_for_period(*args, **span)
            return monthly_advance_share_for_period(value, filt.year, month, start, end, **span)

        def attributions_through(end):
            if not (combined or unallocated) or end < year_start:
                return Decimal("0.00"), Decimal("0.00")
            return advance_attributions_through(
                share(total, year_start, end), share(offset, year_start, end) if offset else Decimal("0.00"),
                combined=combined, unallocated=unallocated, operating=operating,
            )

        def attributions(start, end):
            through_combined, through_unallocated = attributions_through(end)
            if start <= year_start:
                return through_combined, through_unallocated
            before_combined, before_unallocated = attributions_through(start - timedelta(days=1))
            return through_combined - before_combined, through_unallocated - before_unallocated

        amount = share(total, period_start, period_end)
        combined_amount, unallocated_amount = attributions(period_start, period_end)
        # What the statements of one window froze for this month, summed: several can share their bounds. A window
        # that lists no credit for the month froze 0.00 of it.
        windows: dict[tuple[date, date], list[Decimal]] = {bounds: [Decimal("0.00")] * 3 for bounds in recorded}
        for previous in frozen:
            if previous.month == month:
                sums = windows.setdefault((previous.period_start, previous.period_end), [Decimal("0.00")] * 3)
                sums[0] += previous.amount
                sums[1] += previous.combined_amount
                sums[2] += previous.unallocated_amount
        for (start, end), (credited, credited_combined, credited_unallocated) in windows.items():
            # The share of this statement's own days is the one above: only what is credited is taken from it.
            own = (start, end) == (period_start, period_end)
            prior_combined, prior_unallocated = (Decimal("0.00"),) * 2 if own else attributions(start, end)
            amount += (Decimal("0.00") if own else share(total, start, end)) - credited
            combined_amount += prior_combined - credited_combined
            unallocated_amount += prior_unallocated - credited_unallocated
        # Freeze even a zero refund credit so a later reversal can reconcile it.
        if not signed:
            amount = max(Decimal("0.00"), amount)
            combined_amount = min(amount, max(Decimal("0.00"), combined_amount))
            unallocated_amount = min(amount - combined_amount, max(Decimal("0.00"), unallocated_amount))
        credits.append(AdvanceCredit(filt.year, month, period_start, period_end, amount,
            combined_amount, unallocated_amount))
    return tuple(credits)


def derive_advance_total_for_period(
    payments: list[PaymentInput], filt: AdvanceFilter, period_start: date, period_end: date,
    *, lease_start: date | None = None, lease_end: date | None = None,
    finalized_credits: tuple[AdvanceCredit, ...] = (),
) -> Decimal:
    """Credit booked advances over occupied lease months (all months for Hausgeld)."""
    return sum((c.amount for c in derive_advance_credits_for_period(payments, filt, period_start, period_end,
        lease_start=lease_start, lease_end=lease_end, finalized_credits=finalized_credits)), Decimal("0.00"))


def uncredited_advance_total(
    payments: list[PaymentInput], filt: AdvanceFilter, lease_start: date, lease_end: date | None,
    *, period_start: date | None = None, period_end: date | None = None,
) -> Decimal:
    """Place outside-lease bookings on the statement containing that lease boundary."""
    year_start, year_end = date(filt.year, 1, 1), date(filt.year, 12, 31)
    start, end = period_start or date.min, period_end or date.max
    result = Decimal("0.00")
    for month in [*range(1, 13), None]:
        bucket = [p for p in payments if p.period_month == month]
        excluded = derive_advance_total(bucket, filt) - derive_advance_total_for_period(
            bucket, filt, year_start, year_end, lease_start=lease_start, lease_end=lease_end)
        if not excluded:
            continue
        _, bucket_end = _month_bounds(filt.year, month) if month is not None else (year_start, year_end)
        boundary = lease_start if bucket_end < lease_start else lease_end
        if boundary is not None and start <= boundary <= end:
            result += excluded
    return result
