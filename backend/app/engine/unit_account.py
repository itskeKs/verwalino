"""The Hausgeld account of a unit: its claims, the rule that credits a payment to units, its debtor groups (#1125).

Owner decision of 2026-12-01 on #1051: one claim and one account per unit, nobody pays a share, every payment is
credited to the unit's one claim and a credit goes back to the account the payment came from. Four pure parts:

- `unit_expected_charges`: the Soll of one unit, the installments of the frozen OWNER_ADVANCE lines of the unit summed
  per due date, whoever owes them (a transfer of the unit changes only the debtors, never the volume).
- `credit_to_units`: the one rule that credits a booked owner payment to units, so that the credits of a payment add up to
  its signed amount to the cent, or there is no credit at all.
- `settle_unit`: repay refunds through the reference date and date any take-backs.
- `unit_account`: the claims of a unit grouped by their debtors, each credit placed in a group, the existing matching
  (`mietkonto.account_statement`: same key, oldest due first) applied inside a group and nowhere across groups.

No database, no clock, no float: explicit inputs and outputs, `Decimal` money, largest-remainder rounding
(`rounding.distribute_amount`, ADR-0005).
"""

from __future__ import annotations

import uuid
from collections import OrderedDict, defaultdict, deque
from collections.abc import Collection, Mapping, Sequence
from functools import total_ordering
from heapq import heappop, heappush
from dataclasses import KW_ONLY, dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import NamedTuple

from app.engine.dunning import dunning_account, select_dunning_period
from app.engine.fristen import FederalState, owner_installment_due_date
from app.engine.mietkonto import (
    ExpectedCharge, OpenItem, OwnerAdvanceChargeInput, PT_HAUSGELD_VORSCHUSS, PT_SONDERZAHLUNG, PaymentInput,
    _months_in_period, account_statement,
)
from app.engine.periods import plan_instalment_count
from app.engine.rounding import distribute_amount
from app.engine.types import OwnerPeriodInput

ZERO = Decimal("0.00")
CLAIM_TYPES = (PT_HAUSGELD_VORSCHUSS, PT_SONDERZAHLUNG)  # tie order on the same due date
KIND_HAUSGELD, KIND_LEVY = "HAUSGELD", "LEVY"


class UnitCreditError(ValueError):
    """The crediting rule has no weight it may use; the caller refuses instead of guessing one."""


class HausgeldPlanAmbiguous(ValueError):
    """A receipt reaches an open Hausgeld claim of competing finalized plans."""


@dataclass(frozen=True)
class OwnerPayment:
    """A booked owner payment as the crediting rule reads it (`HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL`, `SONDERZAHLUNG`
    or a `NACHZAHLUNG` with an owner). `amount` is positive, `direction` carries the sign; `unit_id` is the unit the payment
    names (None: it names none); a Storno has the payment it reverses in `reverses_id` and the original's type, period,
    value date and unit. `booked_at` orders payments of one value date."""

    payment_id: uuid.UUID
    payer: uuid.UUID
    payment_type: str
    direction: str
    amount: Decimal
    value_date: date
    booked_at: datetime
    period_year: int | None = None
    period_month: int | None = None
    unit_id: uuid.UUID | None = None
    reverses_id: uuid.UUID | None = None

    @property
    def signed_amount(self) -> Decimal:
        return self.amount if self.direction == "IN" else -self.amount


@dataclass(frozen=True)
class OwnSoll:
    """What one owner owes on one unit: a Hausgeld installment of `year`/`month` (the planned reserve is part of it) or a
    levy due on `due_date`."""

    owner_id: uuid.UUID
    unit_id: uuid.UUID
    kind: str  # KIND_HAUSGELD | KIND_LEVY
    year: int
    month: int
    due_date: date
    amount: Decimal


LevyClaim = tuple[int, int]


@dataclass(frozen=True)
class UnitCredit:
    """The signed share of a payment on a unit, optionally assigned to a claim.

    The due date distinguishes debtor groups when several claims have the same
    month and type. Unassigned credits keep the payment's own key.
    """

    unit_id: uuid.UUID
    amount: Decimal
    claim: tuple[int, int] | None = None
    _: KW_ONLY
    claim_type: str | None = None
    rank: int | None = field(default=None, compare=False)  # Ordering metadata, outside the credited amount and key.
    claim_due_date: date | None = None


@dataclass(frozen=True)
class _UnitPaymentInput(PaymentInput):
    floating: bool = False
    group: frozenset[uuid.UUID] | None = None
    group_day: date | None = None
    rank: int | None = None
    booked_type: str | None = None
    claim_due_date: date | None = None


def needs_allocation(payment: OwnerPayment) -> bool:
    return (payment.reverses_id is None and payment.direction == "IN" and payment.payment_type in CLAIM_TYPES
            and (payment.period_year is None or payment.period_month is None))


def credit_key(
    credit: UnitCredit, period_year: int | None, period_month: int | None, payment_type: str,
) -> tuple[int | None, int | None, str]:
    """The key the account counts a credit under: its allocated claim or its booked period."""
    if credit.claim is not None:
        return *credit.claim, credit.claim_type or payment_type
    if credit.amount > ZERO and payment_type in CLAIM_TYPES and (period_year is None or period_month is None):
        return None, None, payment_type
    return period_year, period_month, payment_type


def credit_input(
    share: UnitCredit, payment_id: uuid.UUID, payment_type: str, period_year: int | None,
    period_month: int | None, payer: uuid.UUID, value_date: date,
) -> _UnitPaymentInput:
    year, month, kind = credit_key(share, period_year, period_month, payment_type)
    return _UnitPaymentInput(payment_id=payment_id, payment_type=kind, direction="IN" if share.amount > ZERO else "OUT",
                             amount=abs(share.amount), period_year=year, period_month=month, owner_profile_id=payer,
                             value_date=value_date, claim_due_date=share.claim_due_date,
                             rank=share.rank, booked_type=payment_type,
                             floating=share.amount > ZERO and payment_type in CLAIM_TYPES
                             and (period_year is None or period_month is None))


def _held_on(holdings: Sequence[OwnerPeriodInput], owner: uuid.UUID, day: date) -> list[uuid.UUID]:
    return [h.unit_id for h in holdings if h.owner_profile_id == owner and h.valid_from <= day
            and (h.valid_to is None or day <= h.valid_to)]


def _held_around(holdings: Sequence[OwnerPeriodInput], owner: uuid.UUID, day: date) -> list[uuid.UUID]:
    """The units the owner holds on `day`; none: those he held on the last day he held any before it; none: those he holds
    on the first day he holds any after it (a buyer paying ahead); none: no unit at all."""
    units = _held_on(holdings, owner, day)
    if units:
        return units
    mine = [h for h in holdings if h.owner_profile_id == owner]
    ended = [h.valid_to for h in mine if h.valid_to is not None and h.valid_to < day]
    if ended:
        return _held_on(holdings, owner, max(ended))
    started = [h.valid_from for h in mine if h.valid_from > day]
    return _held_on(holdings, owner, min(started)) if started else []


def _by_weight(amount: Decimal, weights: Mapping[uuid.UUID, Decimal]) -> tuple[UnitCredit, ...]:
    """Distribute once, with ties of remainders going to the earlier unit id."""
    units = sorted(weights)
    shares = distribute_amount(amount, [weights[unit] for unit in units])
    return tuple(UnitCredit(unit, share) for unit, share in zip(units, shares, strict=True) if share != ZERO)


@dataclass(eq=False)
class _OpenClaim:
    item: OpenItem
    debtors: frozenset[uuid.UUID]
    remaining: Decimal
    ambiguous: bool = False


class _AllocationWalk:
    """Each debtor has an ordered queue of the same shared open claims."""

    def __init__(self, account: UnitAccount, alternatives: Sequence[UnitAccount]):
        self._by_payer: dict[uuid.UUID, OrderedDict[_OpenClaim, None]] = {}
        entries = [(entry, False) for entry in account.items]
        entries += [(entry, True) for alternative in alternatives for entry in alternative.items]
        entries = [(entry, ambiguous) for entry, ambiguous in entries if entry.item.soll and entry.item.open_amount > ZERO
                   and entry.item.payment_type in CLAIM_TYPES and entry.item.due_date]
        entries.sort(key=lambda pair: (pair[0].item.due_date, CLAIM_TYPES.index(pair[0].item.payment_type),
                                      pair[0].item.period_year, pair[0].item.period_month))
        for entry, ambiguous in entries:
            item = entry.item
            if entry.debtors:
                claim = _OpenClaim(item, entry.debtors, item.open_amount, ambiguous)
                for debtor in entry.debtors:
                    self._by_payer.setdefault(debtor, OrderedDict())[claim] = None

    def allocate(self, payer: uuid.UUID, day: date, share: UnitCredit, *, consume: bool) -> list[UnitCredit]:
        remaining = share.amount
        result = []
        settled = []
        for claim in self._by_payer.get(payer, ()):
            item = claim.item
            if not remaining or item.due_date > day:
                break
            if claim.ambiguous:
                if consume:
                    raise HausgeldPlanAmbiguous()
                break
            amount = min(remaining, claim.remaining)
            result.append(UnitCredit(share.unit_id, amount,
                                     (item.period_year, item.period_month), claim_type=item.payment_type,
                                     claim_due_date=item.due_date))
            remaining -= amount
            if consume:
                claim.remaining -= amount
                if not claim.remaining:
                    settled.append(claim)
        # Delete after iteration. OrderedDict unlinks even a claim in the middle of
        # another debtor's queue, so reversed receipts never revisit settled claims.
        for claim in settled:
            for debtor in claim.debtors:
                del self._by_payer[debtor][claim]
        if remaining:
            result.append(UnitCredit(share.unit_id, remaining))
        return result


class _OpenLevyWeight:
    """Running own levy dues and credits for one payer and unit, in value-date order."""

    def __init__(self, dues: Mapping[date, Decimal]):
        self.months = {(day.year, day.month) for day in dues}
        self._pending = deque(sorted(dues.items()))
        self._due = defaultdict(Decimal)
        self._paid = defaultdict(Decimal)
        self._open = set()
        self._weight = ZERO

    def _refresh(self, month: LevyClaim) -> None:
        if month in self._due and self._due[month] > self._paid[month]:
            self._open.add(month)
        else:
            self._open.discard(month)

    def credit(self, month: LevyClaim, amount: Decimal) -> None:
        self._weight -= amount
        self._paid[month] += amount
        self._refresh(month)

    def on(self, day: date) -> Decimal:
        while self._pending and self._pending[0][0] <= day:
            due, amount = self._pending.popleft()
            month = due.year, due.month
            self._weight += amount
            self._due[month] += amount
            self._refresh(month)
        return self._weight

    def levy_claim_to_settle(self, day: date) -> LevyClaim | None:
        return next(iter(self._open)) if self.on(day) > ZERO and len(self._open) == 1 else None


def credit_to_units(
    payments: Sequence[OwnerPayment],
    own_soll: Sequence[OwnSoll],
    holdings: Sequence[OwnerPeriodInput],
    unit_mea: Mapping[uuid.UUID, Decimal | None],
    claims_by_unit: Mapping[uuid.UUID, Sequence[ExpectedCharge]],
    *, ambiguous_claims: Mapping[uuid.UUID, Sequence[Sequence[ExpectedCharge]]] | None = None,
) -> dict[uuid.UUID, tuple[UnitCredit, ...]]:
    """Credit every booked owner payment of a property to units, to the cent.

    Named payments go to their unit. Others are weighed by the payer's own Soll
    of their period (otherwise their value month), the open own levies when a
    Sonderzahlung has no weight in that month, or the MEA of units held around
    the value date. The signed shares are rounded once by largest remainder.

    All pinned payments count first. A period-less Hausgeld or Sonderzahlung
    receipt provisionally settles claims due by its value date without
    deducting refunds (settle_unit applies them at the reader's date),
    oldest first, with Hausgeld first on equal dates. Any surplus stays a
    credit. No surplus is transferred between units, claims or debtor groups.
    Reversed originals are calculated for their Storno's mirror but neither
    changes the balances. Competing Hausgeld claims are matched against pinned
    money per alternative; a receipt reaching one that is open refuses the read.
    Each pass is ordered by value date, booking time, id.
    """
    month_weights: dict[tuple[uuid.UUID, str, int, int], dict[uuid.UUID, Decimal]] = {}
    own_levies: dict[tuple[uuid.UUID, uuid.UUID], dict[date, Decimal]] = {}
    for row in own_soll:
        year, month = (row.due_date.year, row.due_date.month) if row.kind == KIND_LEVY else (row.year, row.month)
        weights = month_weights.setdefault((row.owner_id, row.kind, year, month), {})
        weights[row.unit_id] = weights.get(row.unit_id, ZERO) + row.amount
        # Main also considers negative SZ balances on units with Hausgeld Soll only.
        dues = own_levies.setdefault((row.owner_id, row.unit_id), {})
        if row.kind == KIND_LEVY:
            dues[row.due_date] = dues.get(row.due_date, ZERO) + row.amount
    levy_units: dict[uuid.UUID, list[uuid.UUID]] = {}
    for owner, unit in own_levies:
        levy_units.setdefault(owner, []).append(unit)
    held_by_unit: dict[uuid.UUID, list[OwnerPeriodInput]] = {}
    for holding in holdings:
        held_by_unit.setdefault(holding.unit_id, []).append(holding)
    reversed_ids = {p.reverses_id for p in payments if p.reverses_id is not None}
    ordered = sorted(payments, key=lambda p: (p.value_date, p.booked_at, p.payment_id))
    credits: dict[uuid.UUID, tuple[UnitCredit, ...]] = {}
    pinned_history: dict[uuid.UUID, list[PaymentInput]] = {}
    levy_weights = {key: _OpenLevyWeight(dues) for key, dues in own_levies.items()}
    walks: dict[uuid.UUID, _AllocationWalk] = {}
    pinned_accounts: dict[uuid.UUID, tuple[UnitAccount, list[UnitAccount]]] = {}

    def soll_in_month(p: OwnerPayment, kind: str, year: int, month: int) -> dict[uuid.UUID, Decimal]:
        return {unit: amount for unit, amount in month_weights.get((p.payer, kind, year, month), {}).items() if amount > ZERO}

    def open_levy(p: OwnerPayment) -> dict[uuid.UUID, Decimal]:
        """Keep open own levy weights as the receipts advance through the due dates."""
        weights = {}
        for unit in levy_units.get(p.payer, ()):
            still = levy_weights[p.payer, unit].on(p.value_date)
            if still > ZERO:
                weights[unit] = still
        return weights

    def by_mea(p: OwnerPayment) -> dict[uuid.UUID, Decimal]:
        units = sorted(set(_held_around(holdings, p.payer, p.value_date)))
        if len(units) <= 1:
            return {unit: Decimal(1) for unit in units}
        weights = {unit: unit_mea.get(unit) or ZERO for unit in units}
        if any(weight <= 0 for weight in weights.values()):
            raise UnitCreditError("A unit of the payer has no MEA to weigh a payment by")
        return weights

    def split(p: OwnerPayment) -> tuple[UnitCredit, ...]:
        if p.unit_id is not None:
            return (UnitCredit(p.unit_id, p.signed_amount),)
        month = (p.period_year, p.period_month) if p.period_year is not None and p.period_month is not None \
            else (p.value_date.year, p.value_date.month)
        weights = soll_in_month(p, KIND_LEVY if p.payment_type == PT_SONDERZAHLUNG else KIND_HAUSGELD, *month)
        if not weights and p.payment_type == PT_SONDERZAHLUNG:
            weights = open_levy(p)
        weights = weights or by_mea(p)
        return _by_weight(p.signed_amount, weights) if weights else ()

    def pinned_account(unit: uuid.UUID, day: date) -> tuple[UnitAccount, list[UnitAccount]]:
        if unit not in pinned_accounts:
            def read(charges):
                return unit_account(charges, pinned_history.get(unit, ()), held_by_unit.get(unit, ()),
                                    as_of=day, period=(day, day))

            account = read(claims_by_unit.get(unit, ()))
            alternatives = [read(charges) for charges in (ambiguous_claims or {}).get(unit, ())]
            pinned_accounts[unit] = account, alternatives
        return pinned_accounts[unit]

    originals = [p for p in ordered if p.reverses_id is None]
    for p in originals:
        if p.period_year is None or p.period_month is None:
            continue
        placed = split(p)
        if (p.unit_id is None and p.payment_type == PT_SONDERZAHLUNG
                and not soll_in_month(p, KIND_LEVY, p.period_year, p.period_month)):
            placed = tuple(replace(c, claim=levy_weights[p.payer, c.unit_id].levy_claim_to_settle(p.value_date))
                           if (p.payer, c.unit_id) in levy_weights else c for c in placed)
        credits[p.payment_id] = placed
        if p.payment_id in reversed_ids:
            continue
        for share in placed:
            payment = credit_input(share, p.payment_id, p.payment_type, p.period_year, p.period_month, p.payer, p.value_date)
            pinned_history.setdefault(share.unit_id, []).append(payment)
            weight = levy_weights.get((p.payer, share.unit_id))
            if payment.payment_type == PT_SONDERZAHLUNG and weight:
                weight.credit((payment.period_year, payment.period_month), share.amount)

    # Replay in chronological order. Only earlier SZ credits naming a levy
    # enter the second pool, even though all pinned money blocks claim room.
    levy_weights = {key: _OpenLevyWeight(dues) for key, dues in own_levies.items()}
    for rank, p in enumerate(originals):
        if p.payment_id in credits:
            if p.payment_type == PT_SONDERZAHLUNG and p.payment_id not in reversed_ids:
                for share in credits[p.payment_id]:
                    weight = levy_weights.get((p.payer, share.unit_id))
                    month = share.claim or (p.period_year, p.period_month)
                    if weight and month in weight.months:
                        weight.credit(month, share.amount)
            continue
        parts = []
        active = p.payment_id not in reversed_ids
        for share in split(p):
            unit = share.unit_id
            key = p.payer, unit
            if needs_allocation(p):
                if unit not in walks:
                    walks[unit] = _AllocationWalk(*pinned_account(unit, p.value_date))
                allocated = walks[unit].allocate(p.payer, p.value_date, share, consume=active)
                parts.extend(allocated)
                if active and p.payment_type == PT_SONDERZAHLUNG and key in levy_weights:
                    for part in allocated:
                        if part.claim_type == PT_SONDERZAHLUNG:
                            levy_weights[key].credit(part.claim, part.amount)
            else:
                parts.append(share)
        credits[p.payment_id] = tuple(replace(c, rank=rank) for c in parts)

    for p in ordered:
        if p.reverses_id is None:
            continue
        original = credits.get(p.reverses_id)
        if original is None:
            raise UnitCreditError("A Storno needs the credits of the payment it reverses")
        credits[p.payment_id] = tuple(replace(credit, amount=-credit.amount)
                                      for credit in original)
    return {p.payment_id: credits[p.payment_id] for p in payments}


def unit_expected_charges(
    advance_lines: Sequence[OwnerAdvanceChargeInput], unit_id: uuid.UUID, period_start: date, period_end: date,
    *, plan_start: date, plan_end: date, monthly_due_day: int | None = None, federal_state: FederalState | None = None,
) -> list[ExpectedCharge]:
    """The Hausgeld Soll of one unit over the period: its frozen OWNER_ADVANCE lines, installment by installment.

    Each line's annual amount is split into largest-remainder installments, one per calendar month of the plan period and
    at most twelve (`plan_instalment_count`, #602), and the installments of the unit's lines are summed per month. The due
    date is the one of the owner Soll (`owner_installment_due_date`, #788/#898): a plan that begins after the due day
    moves it to its begin. A transfer of the unit changes nobody's amount here, only who owes it (`unit_account`).
    """
    lines = [line for line in advance_lines if line.unit_id == unit_id]
    count = plan_instalment_count(plan_start, plan_end)
    installments = [distribute_amount(line.annual_amount, [Decimal(1)] * count) for line in lines]
    months = _months_in_period(plan_start, period_end)[:count]
    charges = []
    for index, (year, month) in enumerate(months):
        total = sum((parts[index] for parts in installments), ZERO)
        if total and (year, month) >= (period_start.year, period_start.month):
            charges.append(ExpectedCharge(
                period_year=year, period_month=month, payment_type=PT_HAUSGELD_VORSCHUSS, amount=total,
                due_date=owner_installment_due_date(year, month, monthly_due_day, plan_start=plan_start,
                                                    plan_end=plan_end, federal_state=federal_state)))
    return charges


@dataclass(frozen=True)
class UnitItem:
    """An open item of a unit account and the debtors of its group: the owners of the unit on the due date of the claim, None
    where that date falls in a gap of the ownership history (the debtors are unknown, not none)."""

    item: OpenItem
    debtors: frozenset[uuid.UUID] | None


@dataclass(frozen=True)
class UnitAccount:
    """A unit account: the open items of every group, their totals and the owners of the unit in the period."""

    items: tuple[UnitItem, ...]
    soll_total: Decimal
    ist_total: Decimal
    balance: Decimal
    due_balance: Decimal
    not_yet_due_balance: Decimal
    owners: tuple[OwnerPeriodInput, ...]

    @property
    def open_items(self) -> tuple[OpenItem, ...]:
        return tuple(entry.item for entry in self.items)


def _holders(holdings: Sequence[OwnerPeriodInput], day: date) -> frozenset[uuid.UUID]:
    return frozenset(h.owner_profile_id for h in holdings
                     if h.valid_from <= day and (h.valid_to is None or day <= h.valid_to))


def holders_on(holdings: Sequence[OwnerPeriodInput], day: date) -> frozenset[uuid.UUID]:
    """The owners of the unit on `day` (`valid_to` inclusive)."""
    return _holders(holdings, day)


def owner_change_day(holdings: Sequence[OwnerPeriodInput], day: date) -> date | None:
    """The last day d <= `day` on which the owners of the unit differ from those of d - 1, None where they never changed up to it.

    The day a notice for one group of debtors stops being possible and another group begins (#1127): the owners change on the
    first day of an ownership row and on the day after one ends, so only those days are looked at.
    """
    candidates = {h.valid_from for h in holdings} | {h.valid_to + timedelta(days=1) for h in holdings if h.valid_to is not None}
    changes = [d for d in candidates if d <= day and _holders(holdings, d) != _holders(holdings, d - timedelta(days=1))]
    return max(changes) if changes else None


def owes_claim(debtors: Collection[uuid.UUID] | None, payer: uuid.UUID) -> bool:
    """Whether `payer` owes a claim whose debtors are `debtors` (`UnitItem.debtors`); None, the owners being unknown, names
    nobody. The one answer to "does a payment of this payer count for that claim": the account files a credit in the claim's
    group only for a debtor (`unit_account`), the Hausgeld booking refuses a payer who is none (`HausgeldBookingService.book`)
    and a Hausgeld draft holds a month in the booking form only for a payer who owes it (`HausgeldBookingService.offer`)."""
    return debtors is not None and payer in debtors


@total_ordering
@dataclass(frozen=True)
class Block:
    unit_id: uuid.UUID
    since: date

    def __lt__(self, other: Block) -> bool:
        return (str(self.unit_id), self.since) < (str(other.unit_id), other.since)


def block_of(history: Sequence[OwnerPeriodInput], unit_id: uuid.UUID, day: date) -> Block | None:
    if not holders_on(history, day):
        return None
    since = owner_change_day(history, day)
    assert since is not None
    return Block(unit_id, since)


def _day_of_payer(holdings: Sequence[OwnerPeriodInput], payer: uuid.UUID, day: date) -> date | None:
    """The payer's holding day, preferring the last past day over the first future day."""
    if payer in _holders(holdings, day):
        return day
    mine = [h for h in holdings if h.owner_profile_id == payer]
    ended = [h.valid_to for h in mine if h.valid_to is not None and h.valid_to < day]
    if ended:
        return max(ended)
    started = [h.valid_from for h in mine if h.valid_from > day]
    return min(started, default=None)


def _due(charge: ExpectedCharge) -> date:
    return charge.due_date or date(charge.period_year, charge.period_month or 1, 1)


CreditKey = tuple[int | None, int | None, str]
ClaimDays = Mapping[tuple[CreditKey, uuid.UUID, date | None], date]


def claim_days(history: Sequence[OwnerPeriodInput], claims: Sequence[ExpectedCharge]) -> ClaimDays:
    """Index both exact and earliest month-only matches by debtor."""
    days = {}
    for charge in claims:
        due = _due(charge)
        key = charge.period_year, charge.period_month, charge.payment_type
        for debtor in holders_on(history, due):
            days[key, debtor, due] = due
            month = key, debtor, None
            days[month] = min(days.get(month, due), due)
    return days


def credit_day(history: Sequence[OwnerPeriodInput], claim_days: ClaimDays, key: CreditKey,
               due: date | None, payer: uuid.UUID, value_date: date, group_day: date | None = None) -> date | None:
    return group_day or claim_days.get((key, payer, due)) or _day_of_payer(history, payer, value_date)


def credit_block(history: Sequence[OwnerPeriodInput], unit_id: uuid.UUID, claim_days: ClaimDays, key: CreditKey,
                 due: date | None, payer: uuid.UUID, value_date: date, group_day: date | None = None) -> Block | None:
    day = credit_day(history, claim_days, key, due, payer, value_date, group_day)
    return block_of(history, unit_id, day) if day else None


def unit_account(
    charges: Sequence[ExpectedCharge], credits: Sequence[PaymentInput], holdings: Sequence[OwnerPeriodInput],
    *, as_of: date, period: tuple[date, date], include_payment_dates: bool = False, for_dunning: bool = False,
) -> UnitAccount:
    """The account of one unit: `charges` are its claims (due dates set), `credits` what `credit_to_units` credited to it
    (booked payments carrying the payer, the period of each being its `credit_key`), `holdings` its uncorrected ownership rows.

    A claim is owed by the owners of the unit on its due date; those owners are its group. A credit counts in the group of its
    key's claim (period year, month and type) when the payer is one of that claim's debtors, otherwise in the group the payer
    belonged to on the value date, else on the last day he held the unit before it. Inside a group the matching is the existing
    one (`account_statement`: the same key, the oldest due first); a surplus is never set off, so nothing crosses a group, and
    a claim whose due date falls in a gap of the ownership history is a group of unknown debtors that no payment settles.

    The account reads the key the credit carries (`credit_key`), which is the claim allocated by `credit_to_units` or the
    payment's own period. An allocated due date identifies the matching debtor group when a key has several groups.
    A credit without any period is a position of its own. `include_payment_dates` is the one of `account_statement`: the
    items then carry the dated payment changes that the interest of a dunning notice is computed from (#1127).
    """
    groups: dict[frozenset[uuid.UUID] | None, tuple[list[ExpectedCharge], list[PaymentInput]]] = {}
    days = claim_days(holdings, charges)
    for charge in sorted(charges, key=_due):
        debtors = holders_on(holdings, _due(charge)) or None
        groups.setdefault(debtors, ([], []))[0].append(charge)

    for credit in credits:
        key = (credit.period_year, credit.period_month, credit.payment_type)
        due = credit.claim_due_date if isinstance(credit, _UnitPaymentInput) else None
        group = credit.group if isinstance(credit, _UnitPaymentInput) else None
        if group is None:
            day = credit_day(holdings, days, key, due, credit.owner_profile_id, credit.value_date)
            group = holders_on(holdings, day) if day else frozenset({credit.owner_profile_id})
        groups.setdefault(group, ([], []))[1].append(credit)

    entries: list[UnitItem] = []
    soll = ist = due_balance = not_yet_due = ZERO
    for group in sorted(groups, key=lambda g: (g is None, sorted(map(str, g or ())))):
        charges, payments = groups[group]
        if for_dunning:
            # Exclude future refunds before same-day netting: a receipt on
            # that day can still repay an earlier refund at this cutoff.
            # A floating OUT is a transfer, so keep both sides even after D.
            payments = [p for p in payments if not (p.period_year is None and p.direction == "OUT"
                        and p.payment_type in CLAIM_TYPES and p.value_date and p.value_date > as_of
                        and not (isinstance(p, _UnitPaymentInput) and p.floating))]
            allocated = dunning_account(charges, payments, as_of=as_of, include_payment_dates=include_payment_dates)
            result = select_dunning_period(allocated, period)
        else:
            result = account_statement(charges, payments, as_of=as_of, include_payment_dates=include_payment_dates)
        entries += [UnitItem(item, group) for item in result.open_items]
        soll += result.soll_total
        ist += result.ist_total
        due_balance += result.due_balance
        not_yet_due += result.not_yet_due_balance
    entries.sort(key=lambda entry: (entry.item.period_year or 0, entry.item.period_month or 0, entry.item.payment_type,
                                    entry.item.due_date or date.min))
    # The owners of the period, and of every due date the listed claims have (a due date moved over a month end or a
    # weekend can lie outside it), so that the account never shows a claim whose debtors it does not name.
    dues = [entry.item.due_date for entry in entries if entry.item.due_date is not None]
    start, end = min([period[0], *dues]), max([period[1], *dues])
    owners = tuple(sorted((h for h in holdings if h.valid_from <= end and (h.valid_to is None or h.valid_to >= start)),
                          key=lambda h: (h.valid_from, str(h.owner_profile_id))))
    return UnitAccount(tuple(entries), soll, ist, soll - ist, due_balance, not_yet_due, owners)


@dataclass
class _Lot:
    credit: _UnitPaymentInput
    remaining: Decimal


def _take_money(queues, debtors, kind, needed):
    """Merge each debtor's next lot. Free lots share balances between both indexes."""
    heap = []

    def advance(payer):
        queue = queues.get((payer, kind))
        while queue and not queue[0].remaining:
            queue.popleft()
        if queue:
            credit = queue[0].credit
            heappush(heap, (credit.value_date, credit.rank or 0, payer, queue[0]))

    for payer in debtors:
        advance(payer)
    while needed and heap:
        _, _, payer, lot = heappop(heap)
        amount = min(needed, lot.remaining)
        lot.remaining -= amount
        needed -= amount
        yield lot.credit, amount
        advance(payer)


class _Target(NamedTuple):
    """One claim, one refund or the share's unused credit."""
    kind: str
    claim: LevyClaim | None = None
    due: date | None = None
    group: frozenset[uuid.UUID] | None = None
    group_day: date | None = None
    refund: uuid.UUID | None = None


def _placements(account, shares, unit):
    """Keep refund queues and repayments until a booked OUT changes the pinned basis."""
    surplus = defaultdict(Decimal)
    for entry in account.items:
        item = entry.item
        if item.soll > ZERO and item.open_amount < ZERO:
            surplus[entry.debtors, item.payment_type] -= item.open_amount

    def allocate(walk, c, amount):
        return walk.allocate(c.owner_profile_id, c.value_date, UnitCredit(unit, amount), consume=True)

    # A local queue and a queue across groups point to the same lots.
    free, used = defaultdict(deque), defaultdict(deque)
    local_free, local_used = defaultdict(lambda: defaultdict(deque)), defaultdict(lambda: defaultdict(deque))
    walk = _AllocationWalk(account, ())
    reserved = defaultdict(lambda: defaultdict(Decimal))
    # Compile the same ordered, shared claims once. Each snapshot consumes
    # a private vector of balances. A refund may shift every later receipt.
    by_payer = {}
    targets, balances = {}, {}
    for payer, queue in walk._by_payer.items():
        by_payer[payer] = list(queue)
        for claim in queue:
            item = claim.item
            targets[claim] = _Target(item.payment_type, (item.period_year, item.period_month), item.due_date)
            balances[claim] = claim.remaining
    for c in shares:
        parts = allocate(walk, c, c.amount)
        left = parts[-1].amount if parts and not parts[-1].claim else ZERO
        key = c.owner_profile_id, c.booked_type
        for amount, local, pool in ((left, local_free, free), (c.amount - left, local_used, used)):
            if amount:
                lot = _Lot(c, amount)
                local[c.group][key].append(lot)
                pool[key].append(lot)

    rest = {c.payment_id: _Target(c.booked_type, group=c.group, group_day=c.group_day) for c in shares}

    def advance(refunds, until):
        for refund in refunds:
            group, kind = refund.group, refund.payment_type
            assigned = min(surplus[group, kind], refund.amount)
            surplus[group, kind] -= assigned
            needed = refund.amount - assigned
            target = _Target(kind, group=group, group_day=refund.group_day, refund=refund.payment_id)
            for queues in (local_free[group], free, local_used[group], used):
                if not needed:
                    break
                for c, amount in _take_money(queues, group, kind, needed):
                    reserved[c.payment_id][target] += amount
                    needed -= amount

        remaining = balances.copy()
        queues = {payer: deque(queue) for payer, queue in by_payer.items()}
        placement = {}
        # Later shares can repay refunds today, but their own claim
        # placements are first read after the next event on their value day.
        for c in shares:
            if until is not None and c.value_date >= until:
                break
            pid = c.payment_id
            parts = dict(reserved[pid]) if pid in reserved else {}
            placement[pid] = parts
            left = c.amount - sum(parts.values(), ZERO) if parts else c.amount
            queue = queues.get(c.owner_profile_id)
            while left and queue:
                claim = queue[0]
                target = targets[claim]
                if target.due > c.value_date:
                    break
                available = remaining[claim]
                if available:
                    amount = min(left, available)
                    parts[target] = parts.get(target, ZERO) + amount
                    left -= amount
                    remaining[claim] -= amount
                if not remaining[claim]:
                    queue.popleft()
            if left:
                parts[rest[pid]] = left
        return placement

    return advance


def _dated_parts(shares, states, refund_days):
    """Place each share in its value-day state, then record only changes at later points."""
    entries = defaultdict(list)
    departures = defaultdict(list)
    pending = deque(shares)
    previous = None
    for day, refund_phase, current in states:
        # Keep the last state through the share's value date, including both phases.
        if previous is None:
            previous = current
            continue
        while pending and pending[0].value_date < day:
            c = pending.popleft()
            for target, amount in previous[c.payment_id].items():
                entries[c.payment_id, target].append((c.value_date, amount))
        budget = defaultdict(Decimal)
        moves = []
        for c in shares:
            pid = c.payment_id
            if c.value_date >= day:
                break
            before, after = previous[pid], current[pid]
            for target in before.keys() | after.keys():
                delta = after.get(target, ZERO) - before.get(target, ZERO)
                if delta:
                    moves.append((c, target, delta))
                    if delta > ZERO and not target.claim:
                        budget[target.group, target.kind] += delta
        # Apply departures in walk order, repayments before leftover credit.
        moves.sort(key=lambda m: (m[0].rank or 0, m[1].refund is None, m[1].refund))
        claim_day = None
        for c, target, delta in moves:
            history = entries[c.payment_id, target]
            if target.claim:
                if claim_day is None:
                    claim_day = day + timedelta(days=refund_phase)
                history.append((claim_day, delta))
            elif delta > ZERO:
                history.append((day, delta))
            else:
                row = target.group, target.kind
                dated = -delta if refund_phase and (row, day) in refund_days else min(-delta, budget[row])
                budget[row] -= dated
                if dated:
                    departures[c.payment_id, target].append((day, -dated))
                # Unmatched departures cancel the latest positive entries first.
                need = -delta - dated
                while need:
                    when, amount = history.pop()
                    take = min(need, amount)
                    if amount > take:
                        history.append((when, amount - take))
                    need -= take
        previous = current
    for c in pending:
        for target, amount in previous[c.payment_id].items():
            entries[c.payment_id, target].append((c.value_date, amount))
    for key, rows in departures.items():
        entries[key].extend(rows)
    return entries


def _settlement_basis(credits: Sequence[_UnitPaymentInput], holdings: Sequence[OwnerPeriodInput], *, as_of: date):
    refunds = [c for c in credits if c.direction == "OUT" and c.period_year is None
               and c.payment_type in CLAIM_TYPES and c.value_date <= as_of]
    pinned = [c for c in credits if c.period_year is not None and c.period_month is not None and not c.floating]
    points = {(c.value_date, False) for c in pinned if c.direction == "OUT"} | {(r.value_date, True) for r in refunds}
    if not points or not holdings or not any(c.floating for c in credits):
        return None

    def grouped(c):
        day = _day_of_payer(holdings, c.owner_profile_id, c.value_date)
        group = holders_on(holdings, day) if day else frozenset({c.owner_profile_id})
        return replace(c, group=group, group_day=day)

    def order(c):
        return c.value_date, c.rank or 0

    # Reassemble the provisional claim parts into one share per receipt on this unit.
    by_id = {}
    for c in credits:
        if c.floating:
            prior = by_id.get(c.payment_id)
            by_id[c.payment_id] = replace(prior, amount=prior.amount + c.amount) if prior else grouped(c)
    shares = sorted(by_id.values(), key=order)
    refunds = sorted(map(grouped, refunds), key=order)
    return pinned, points, by_id, shares, refunds


def settled_totals(credits: Sequence[_UnitPaymentInput], claims: Sequence[ExpectedCharge],
                   holdings: Sequence[OwnerPeriodInput], *, as_of: date):
    """Read the final placement once per unit. Dated changes sum to this state."""
    basis = _settlement_basis(credits, holdings, as_of=as_of)
    if basis is None:
        return credits, {}, {}
    pinned, _, by_id, shares, refunds = basis
    account = unit_account(claims, pinned, holdings, as_of=as_of, period=(as_of, as_of))
    placement = _placements(account, shares, holdings[0].unit_id)(refunds, None)
    totals = {(pid, target): amount for pid, parts in placement.items()
              for target, amount in parts.items() if amount}
    return [c for c in credits if not c.floating], by_id, totals


def settlement_parts(credits: Sequence[_UnitPaymentInput], claims: Sequence[ExpectedCharge],
                     holdings: Sequence[OwnerPeriodInput], *, as_of: date):
    """Return unchanged credits and dated reallocations for the live account."""
    basis = _settlement_basis(credits, holdings, as_of=as_of)
    if basis is None:
        return credits, {}, {}
    pinned, points, by_id, shares, refunds = basis
    refund_days = {((r.group, r.payment_type), r.value_date) for r in refunds}

    def states():
        def key(row):
            return row.period_year, row.period_month, row.payment_type

        def read(charges, payments):
            return unit_account(charges, payments, holdings, as_of=as_of, period=(as_of, as_of))

        incoming = [c for c in pinned if c.direction == "IN"]
        account = read(claims, incoming)
        advance = _placements(account, shares, holdings[0].unit_id)
        events = sorted(points)
        yield date.min, False, advance((), events[0][0])

        charges, assigned, items = defaultdict(list), defaultdict(list), defaultdict(list)
        outgoing, repayments = defaultdict(list), defaultdict(list)
        for r in refunds:
            repayments[r.value_date].append(r)
        for c in pinned:
            if c.direction == "OUT":
                outgoing[c.value_date].append(c)
        if outgoing:
            for charge in claims:
                charges[key(charge)].append(charge)
            for c in incoming:
                assigned[key(c)].append(c)
            for entry in account.items:
                items[key(entry.item)].append(entry)
        active = []
        for index, (day, phase) in enumerate(events):
            until = events[index + 1][0] if index + 1 < len(events) else None
            if phase:
                active.extend(repayments[day])
                yield day, phase, advance(repayments[day], until)
            else:
                # The account matches independently per month/type. Reprice
                # only changed keys, preserving all debtor groups within each.
                for c in outgoing[day]:
                    assigned[key(c)].append(c)
                for k in {key(c) for c in outgoing[day]}:
                    items[k] = read(charges[k], assigned[k]).items
                # Only items feed placement. Reopen earlier repayments because
                # changed surplus can release lots reserved for those refunds.
                account = replace(account, items=tuple(e for group in items.values() for e in group))
                advance = _placements(account, shares, holdings[0].unit_id)
                yield day, phase, advance(active, until)

    entries = _dated_parts(shares, states(), refund_days)
    return [c for c in credits if not c.floating], by_id, entries


def settle_unit(credits: Sequence[_UnitPaymentInput], claims: Sequence[ExpectedCharge],
                holdings: Sequence[OwnerPeriodInput], *, as_of: date) -> Sequence[PaymentInput]:
    """Settle once against the full unit basis, independently of the reader's visible charges."""
    unchanged, by_id, entries = settlement_parts(credits, claims, holdings, as_of=as_of)
    if not entries:
        return unchanged
    result = list(unchanged)
    for (pid, target), history in entries.items():
        year, month = target.claim or (None, None)
        for when, amount in history:
            if amount:
                result.append(replace(by_id[pid], payment_type=target.kind, period_year=year, period_month=month,
                                      group=target.group, group_day=target.group_day,
                                      claim_due_date=target.due, value_date=when,
                                      amount=abs(amount), direction="IN" if amount > ZERO else "OUT"))
    return result
