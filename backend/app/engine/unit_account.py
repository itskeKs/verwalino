"""The Hausgeld account of a unit: its claims, the rule that credits a payment to units, its debtor groups (#1125).

Owner decision of 2026-12-01 on #1051: one claim and one account per unit, nobody pays a share, every payment is
credited to the unit's one claim and a credit goes back to the account the payment came from. Three pure parts:

- `unit_expected_charges`: the Soll of one unit, the installments of the frozen OWNER_ADVANCE lines of the unit summed
  per due date, whoever owes them (a transfer of the unit changes only the debtors, never the volume).
- `credit_to_units`: the one rule that credits a booked owner payment to units, so that the credits of a payment add up to
  its signed amount to the cent, or there is no credit at all.
- `unit_account`: the claims of a unit grouped by their debtors, each credit placed in a group, the existing matching
  (`mietkonto.account_statement`: same key, oldest due first) applied inside a group and nowhere across groups.

No database, no clock, no float: explicit inputs and outputs, `Decimal` money, largest-remainder rounding
(`rounding.distribute_amount`, ADR-0005).
"""

from __future__ import annotations

import uuid
from collections import OrderedDict, defaultdict, deque
from collections.abc import Callable, Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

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


ClaimKey = tuple[int, int, str]


@dataclass(frozen=True)
class UnitCredit:
    """The signed share of a payment on a unit, optionally assigned to a claim.

    The due date distinguishes debtor groups when several claims have the same
    month and type. Unassigned credits keep the payment's own key.
    """

    unit_id: uuid.UUID
    amount: Decimal
    claim: ClaimKey | None = None
    claim_due_date: date | None = None


@dataclass(frozen=True)
class _UnitPaymentInput(PaymentInput):
    claim_due_date: date | None = None


def needs_allocation(payment: OwnerPayment) -> bool:
    return (payment.reverses_id is None and payment.direction == "IN" and payment.payment_type in CLAIM_TYPES
            and (payment.period_year is None or payment.period_month is None))


def credit_key(
    credit: UnitCredit, period_year: int | None, period_month: int | None, payment_type: str,
) -> tuple[int | None, int | None, str]:
    """The key the account counts a credit under: its allocated claim or its booked period."""
    if credit.claim is not None:
        return credit.claim
    if credit.amount > ZERO and payment_type in CLAIM_TYPES and (period_year is None or period_month is None):
        return None, None, payment_type
    return period_year, period_month, payment_type


def credit_input(
    share: UnitCredit, payment_id: uuid.UUID, payment_type: str, period_year: int | None,
    period_month: int | None, payer: uuid.UUID, value_date: date,
) -> PaymentInput:
    year, month, kind = credit_key(share, period_year, period_month, payment_type)
    return _UnitPaymentInput(payment_id=payment_id, payment_type=kind, direction="IN" if share.amount > ZERO else "OUT",
                             amount=abs(share.amount), period_year=year, period_month=month, owner_profile_id=payer,
                             value_date=value_date, claim_due_date=share.claim_due_date)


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
        self.deferred_ambiguity = False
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

    def allocate(self, payment: OwnerPayment, share: UnitCredit, *, consume: bool,
                 refuse_ambiguous: bool = True) -> list[UnitCredit]:
        remaining = share.amount
        result = []
        settled = []
        for claim in self._by_payer.get(payment.payer, ()):
            item = claim.item
            if not remaining or item.due_date > payment.value_date:
                break
            if claim.ambiguous:
                if consume and refuse_ambiguous:
                    raise HausgeldPlanAmbiguous()
                if consume:
                    self.deferred_ambiguity = True
                break
            amount = min(remaining, claim.remaining)
            result.append(UnitCredit(share.unit_id, amount,
                                     (item.period_year, item.period_month, item.payment_type), item.due_date))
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
    """Own levy amounts due so far, after pinned and allocated money of this payer."""

    def __init__(self, dues: Mapping[date, Decimal]):
        self._soll = dues
        self._open = {due: max(ZERO, amount) for due, amount in dues.items()}
        self._dues = sorted(dues)
        self.reset()

    def reset(self) -> None:
        """The period-less pass starts earlier in time, retaining pinned balances."""
        self._index = 0
        self._total = ZERO
        self._day: date | None = None

    def set_paid(self, due: date, amount: Decimal) -> None:
        if due in self._open:
            still = max(ZERO, self._soll[due] - amount)
            if self._day is not None and due <= self._day:
                self._total += still - self._open[due]
            self._open[due] = still

    def on(self, day: date) -> Decimal:
        while self._index < len(self._dues) and self._dues[self._index] <= day:
            self._total += self._open[self._dues[self._index]]
            self._index += 1
        self._day = day
        return self._total

    def credit(self, due: date, amount: Decimal) -> None:
        covered = min(self._open.get(due, ZERO), amount)
        if covered:
            self._open[due] -= covered
            if self._day is not None and due <= self._day:
                self._total -= covered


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
    receipt first repays yearless refunds of its type and debtor group on its
    credited unit. The rest settles eligible claims due by its value date,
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
        if row.kind == KIND_LEVY:
            dues = own_levies.setdefault((row.owner_id, row.unit_id), {})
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
    pinned_levy_totals: dict[tuple[uuid.UUID, uuid.UUID, int, int], Decimal] = {}
    levy_claims: dict[tuple[uuid.UUID, int, int], list[ExpectedCharge]] = {}
    for unit, charges in claims_by_unit.items():
        for charge in charges:
            if charge.payment_type == PT_SONDERZAHLUNG:
                levy_claims.setdefault((unit, charge.period_year, charge.period_month), []).append(charge)
    levy_weights = {key: _OpenLevyWeight(dues) for key, dues in own_levies.items()}
    walks: dict[uuid.UUID, _AllocationWalk] = {}
    pinned_accounts: dict[uuid.UUID, tuple[UnitAccount, list[UnitAccount]]] = {}

    def soll_in_month(p: OwnerPayment, kind: str, year: int, month: int) -> dict[uuid.UUID, Decimal]:
        return {unit: amount for unit, amount in month_weights.get((p.payer, kind, year, month), {}).items() if amount > ZERO}

    def update_pinned_levy(p: OwnerPayment, unit: uuid.UUID, payment: PaymentInput) -> None:
        weight = levy_weights.get((p.payer, unit))
        charges = levy_claims.get((unit, payment.period_year, payment.period_month))
        if weight is None or not charges:
            return
        key = p.payer, unit, payment.period_year, payment.period_month
        total = pinned_levy_totals.get(key, ZERO) + payment.signed_amount
        pinned_levy_totals[key] = total
        # Match the net pinned money in its month against whole unit claims before capping
        # the payer's own weight. Paying one whole levy must not consume two co-owner shares.
        aggregate = replace(payment, amount=abs(total), direction="IN" if total >= ZERO else "OUT")
        account = unit_account(charges, [aggregate], held_by_unit.get(unit, ()), as_of=p.value_date,
                               period=(p.value_date, p.value_date))
        for entry in account.items:
            item = entry.item
            if item.soll and owes_claim(entry.debtors, p.payer):
                weight.set_paid(item.due_date, item.ist)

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

    def allocate(p: OwnerPayment, share: UnitCredit, *, provisional: bool = False,
                 budget: _RefundBudget | None = None) -> list[UnitCredit]:
        unit = share.unit_id
        if unit not in walks:
            walks[unit] = _AllocationWalk(*pinned_account(unit, p.value_date))
        reserved = budget.reserve(p.value_date, share.amount) if budget else ZERO
        remainder = replace(share, amount=share.amount - reserved)
        result = walks[unit].allocate(p, remainder, consume=p.payment_id not in reversed_ids,
                                      refuse_ambiguous=not provisional)
        if reserved:
            if result and result[-1].claim is None:
                result[-1] = replace(result[-1], amount=result[-1].amount + reserved)
            else:
                result.append(UnitCredit(unit, reserved))
        if budget and result and result[-1].claim is None:
            budget.repay(result[-1].amount)
        return result

    def place(p: OwnerPayment, *, pinned: bool, placed: tuple[UnitCredit, ...] | None = None,
              provisional: bool = False, budgets: Mapping[RefundKey, _RefundBudget] | None = None) -> None:
        if placed is None:
            placed = split(p)
        if needs_allocation(p):
            placed = tuple(credit for share in placed for credit in allocate(
                p, share, provisional=provisional,
                budget=budgets[_refund_key(p, share, held_by_unit)] if budgets is not None and p.payment_id not in reversed_ids else None))
        credits[p.payment_id] = placed
        if p.payment_id in reversed_ids:
            return
        for share in placed:
            key = p.payer, share.unit_id
            if pinned:
                payment = credit_input(share, p.payment_id, p.payment_type, p.period_year, p.period_month, p.payer, p.value_date)
                pinned_history.setdefault(share.unit_id, []).append(payment)
                if payment.payment_type == PT_SONDERZAHLUNG:
                    update_pinned_levy(p, share.unit_id, payment)
            elif share.claim and share.claim[2] == PT_SONDERZAHLUNG and key in levy_weights:
                levy_weights[key].credit(share.claim_due_date, share.amount)

    originals = [p for p in ordered if p.reverses_id is None]
    for p in originals:
        if p.period_year is not None and p.period_month is not None:
            place(p, pinned=True)
    for weight in levy_weights.values():
        weight.reset()
    floating = [p for p in originals if p.period_year is None or p.period_month is None]
    refunds = [p for p in floating if p.period_year is None and p.direction == "OUT" and p.payment_type in CLAIM_TYPES
               and p.payment_id not in reversed_ids]
    if refunds:
        # A receipt may repay a later refund, so identify the refunds and known
        # future receipts before allocating. Only a refund needing open-levy
        # weights needs a provisional walk to determine its unit shares.
        refund_types = {p.payment_type for p in refunds}
        refund_ids = {p.payment_id for p in refunds}
        relevant = [p for p in floating if p.payment_id in refund_ids or (
            needs_allocation(p) and p.payment_type in refund_types and p.payment_id not in reversed_ids)]

        def dynamic(p: OwnerPayment) -> bool:
            return p.unit_id is None and p.payment_type == PT_SONDERZAHLUNG and not soll_in_month(
                p, KIND_LEVY, p.value_date.year, p.value_date.month)

        shares = {p.payment_id: split(p) for p in relevant if not dynamic(p)}
        fixed = [p for p in refunds if p.payment_id in shares]
        late_refunds = len(fixed) != len(refunds)
        budgets = _refund_budgets(relevant, shares, fixed, held_by_unit, pinned_account,
                                  pinned_history if late_refunds else ())
        if late_refunds:
            # An unnamed late refund is split by what was still open at its
            # value date. Apply known repayments before measuring those weights.
            # Only an uncovered refund can require reaching back into a claim.
            pinned_weights = deepcopy(levy_weights)
            affected = set()
        for p in floating:
            if p.payment_id in refund_ids and p.payment_id not in shares:
                shares[p.payment_id] = split(p)
                for share in shares[p.payment_id]:
                    key = _refund_key(p, share, held_by_unit)
                    affected.add(key)
                    budgets[key].remaining -= share.amount
            place(p, pinned=False, placed=shares.get(p.payment_id), provisional=late_refunds, budgets=budgets)
        if late_refunds and (any(budgets[key].remaining > ZERO for key in affected)
                             or any(walk.deferred_ambiguity for walk in walks.values())):
            # Keep the refund's unit split. Use actual receipt weights on the
            # replay, never a forecast of how a later receipt will split.
            walks.clear()
            levy_weights = pinned_weights
            budgets = _refund_budgets(relevant, shares, refunds, held_by_unit, pinned_account)
            for p in floating:
                place(p, pinned=False, placed=shares.get(p.payment_id), budgets=budgets)
    else:
        for p in floating:
            place(p, pinned=False)
    for p in ordered:
        if p.reverses_id is None:
            continue
        original = credits.get(p.reverses_id)
        if original is None:
            raise UnitCreditError("A Storno needs the credits of the payment it reverses")
        credits[p.payment_id] = tuple(UnitCredit(credit.unit_id, -credit.amount, credit.claim, credit.claim_due_date)
                                      for credit in original)
    return {p.payment_id: credits[p.payment_id] for p in payments}


RefundKey = tuple[uuid.UUID, frozenset[uuid.UUID], str]


def _refund_key(p: OwnerPayment, share: UnitCredit,
                held_by_unit: Mapping[uuid.UUID, Sequence[OwnerPeriodInput]]) -> RefundKey:
    return share.unit_id, _group_of_payer(held_by_unit.get(share.unit_id, ()), p.payer, p.value_date), p.payment_type


class _RefundBudget:
    """Outstanding yearless refunds and the later money known to be available."""

    def __init__(self, refunds: Sequence[tuple[date, Decimal]] = (), receipts: Sequence[tuple[date, Decimal]] = ()):
        self._refunds = deque(refunds)
        self._receipts = deque(receipts)
        self.remaining = sum((amount for _, amount in refunds), ZERO)
        self._future = self.remaining
        self._later = sum((amount for _, amount in receipts), ZERO)

    def repay(self, amount: Decimal) -> None:
        self.remaining -= amount

    def reserve(self, day: date, amount: Decimal) -> Decimal:
        while self._refunds and self._refunds[0][0] <= day:
            self._future -= self._refunds.popleft()[1]
        # Reserve outstanding refunds through today. A future refund also
        # needs earlier money to the extent later receipts cannot cover it.
        if self._refunds:
            due = self._refunds[0][0]
            while self._receipts and self._receipts[0][0] < due:
                self._later -= self._receipts.popleft()[1]
            return min(amount, max(ZERO, self.remaining - min(self._future, self._later)))
        return min(amount, max(ZERO, self.remaining - self._future))


def _refund_budgets(
    payments: Sequence[OwnerPayment], shares: Mapping[uuid.UUID, tuple[UnitCredit, ...]],
    refunds: Sequence[OwnerPayment],
    held_by_unit: Mapping[uuid.UUID, Sequence[OwnerPeriodInput]],
    pinned_account: Callable[[uuid.UUID, date], tuple[UnitAccount, list[UnitAccount]]],
    pinned_units: Collection[uuid.UUID] = (),
) -> dict[RefundKey, _RefundBudget]:
    """Match advance information by unit, exact debtor group and booked type."""
    due = {}
    for p in refunds:
        for share in shares[p.payment_id]:
            due.setdefault(_refund_key(p, share, held_by_unit), []).append((p.value_date, -share.amount))

    receipts = {}
    for p in payments:
        if needs_allocation(p):
            for share in shares.get(p.payment_id, ()):
                bucket = _refund_key(p, share, held_by_unit)
                if bucket in due:
                    receipts.setdefault(bucket, []).append((p.value_date, share.amount))
    budgets = defaultdict(_RefundBudget)
    for bucket, claims in due.items():
        budgets[bucket] = _RefundBudget(claims, receipts.get(bucket, ()))

    # Known assigned excess is also money for a refund (#1439).
    for unit in {unit for unit, _, _ in due}.union(pinned_units):
        account, _ = pinned_account(unit, payments[0].value_date)
        for entry in account.items:
            if entry.item.soll and entry.item.open_amount < ZERO:
                bucket = unit, entry.debtors, entry.item.payment_type
                budgets[bucket].repay(-entry.item.open_amount)
    return budgets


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


def _group_of_payer(holdings: Sequence[OwnerPeriodInput], payer: uuid.UUID, day: date) -> frozenset[uuid.UUID]:
    """The group the payer belonged to on `day`, else on the last day he held the unit before it, else on the first day he
    holds it after it; a payer who never held it is a group of his own."""
    here = _holders(holdings, day)
    if payer in here:
        return here
    mine = [h for h in holdings if h.owner_profile_id == payer]
    ended = [h.valid_to for h in mine if h.valid_to is not None and h.valid_to < day]
    if ended:
        return _holders(holdings, max(ended))
    started = [h.valid_from for h in mine if h.valid_from > day]
    return _holders(holdings, min(started)) if started else frozenset({payer})


def _due(charge: ExpectedCharge) -> date:
    return charge.due_date or date(charge.period_year, charge.period_month or 1, 1)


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
    # Index both exact and month-only matches so each credit need not scan every charge.
    by_debtor = {}
    for charge in sorted(charges, key=_due):
        due = _due(charge)
        debtors = _holders(holdings, due) or None
        groups.setdefault(debtors, ([], []))[0].append(charge)
        key = (charge.period_year, charge.period_month, charge.payment_type)
        for debtor in debtors or ():
            by_debtor[key, debtor, due] = debtors
            by_debtor.setdefault((key, debtor, None), debtors)

    for credit in credits:
        key = (credit.period_year, credit.period_month, credit.payment_type)
        due = credit.claim_due_date if isinstance(credit, _UnitPaymentInput) else None
        group = by_debtor.get((key, credit.owner_profile_id, due))
        if group is None:
            group = _group_of_payer(holdings, credit.owner_profile_id, credit.value_date)
        groups.setdefault(group, ([], []))[1].append(credit)

    entries: list[UnitItem] = []
    soll = ist = due_balance = not_yet_due = ZERO
    for group in sorted(groups, key=lambda g: (g is None, sorted(map(str, g or ())))):
        charges, payments = groups[group]
        if for_dunning:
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
