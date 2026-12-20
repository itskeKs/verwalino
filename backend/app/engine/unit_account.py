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
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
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
KIND_HAUSGELD, KIND_LEVY = "HAUSGELD", "LEVY"


class UnitCreditError(ValueError):
    """The crediting rule has no weight it may use; the caller refuses instead of guessing one."""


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


LevyClaim = tuple[int, int]  # a levy claim as every account keys it: the (year, month) its due date falls in


@dataclass(frozen=True)
class UnitCredit:
    """What a payment credits to one unit, signed like the payment: a receipt is positive, a refund negative.

    `levy_claim` is the levy claim the payment was weighed by (step 3.4: the levy its payer still had open), None for every
    other credit. The credit is counted under that claim, not under the period of the payment (`credit_key`)."""

    unit_id: uuid.UUID
    amount: Decimal
    levy_claim: LevyClaim | None = None


def credit_key(credit: UnitCredit, period_year: int | None, period_month: int | None) -> tuple[int | None, int | None]:
    """The (year, month) an account counts a credit under, next to the payment type: the levy claim it was weighed by, else the
    period of its payment. The one place that says it; the walk of `credit_to_units` and the account both read it."""
    return credit.levy_claim or (period_year, period_month)


def levy_claim_to_settle(open_claims: frozenset[LevyClaim]) -> LevyClaim | None:
    """The levy claim a payment without a period settles on one unit, given the claims its payer has open on that unit when
    the payment is weighed; None: none.

    THE OWNER'S OPEN QUESTION (#1125, PR #1162): neither the issue nor the owner decision of 2026-12-07 say which claim is
    settled when claims of two or more different months are open on one unit at once, nor how a payment that covers more than
    one of them is split. Nothing is guessed: with exactly one claim open the payment settles it, otherwise it settles none and
    stays a position of its own (option B, as before). Option A (the oldest open claim first, the rest going on to the next) is
    a change of this function and of how `credit_to_units` splits the payment over the claims it returns. Two levies due in the
    same month are one claim here, as in every account (it keys by month and matches the oldest due first), never several.
    """
    return next(iter(open_claims)) if len(open_claims) == 1 else None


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


def _by_weight(
    amount: Decimal, weights: Mapping[uuid.UUID, Decimal], claims: Mapping[uuid.UUID, LevyClaim | None] | None = None,
) -> tuple[UnitCredit, ...]:
    """One `distribute_amount` over the weights, the units in the order of their ids so that a tie of remainders goes to the
    earlier unit id. A unit that gets 0,00 gets no credit. `claims` names the levy claim each unit's credit settles."""
    units = sorted(weights)
    shares = distribute_amount(amount, [weights[unit] for unit in units])
    return tuple(UnitCredit(unit, share, (claims or {}).get(unit)) for unit, share in zip(units, shares, strict=True)
                 if share != ZERO)


def credit_to_units(
    payments: Sequence[OwnerPayment],
    own_soll: Sequence[OwnSoll],
    holdings: Sequence[OwnerPeriodInput],
    unit_mea: Mapping[uuid.UUID, Decimal | None],
) -> dict[uuid.UUID, tuple[UnitCredit, ...]]:
    """The credits of every booked owner payment of one property, per payment id; `()` is no credit at all.

    1. Named: a payment that names a unit is credited in full to it.
    2. Storno: a Storno takes the credits of its original, negated unit for unit and cent for cent, and is never weighed.
    3. Derived, for a payment without a unit: M is its period year and month, without both the month of its value date.
       The weight of a unit is the payer's own Soll in M on it: for a `SONDERZAHLUNG` his levy due in M, for every other
       type his Hausgeld Soll of M. The units with a weight above 0,00 receive the payment, by `distribute_amount` over their
       weights. A `SONDERZAHLUNG` with no levy due in M is weighed by the levy the payer still has open on each unit on the
       value date (his levy due on or before it, less the credits his earlier payments of that type gave the unit, never
       below 0,00; owner decision of 2026-12-07). Without any weight the units the payer holds on the value date receive it
       by their MEA, else those he held on the last day he held any before it, else those he holds from the first day he holds
       any after it; a payer who never held a unit gets no credit.
    4. One `distribute_amount` per payment on its signed amount, the units in the order of their ids; no other step rounds.
    5. A receipt is positive, a refund negative, and a refund is weighed like a receipt of its key.

    The payments are walked in the order of their value dates (then of their booking, then of their ids), and what a payment
    finds open is what the payments before it left open. The credit of a unit that step 3 weighed by the open levy carries the
    one claim that was open on that unit (`levy_claim_to_settle`), and every earlier credit counts under the claim the account
    files it under (`credit_key`), so that the claim a payment finds open is the claim the account shows open. A payment that
    a Storno reversed and the Storno itself count for nothing in the walk (as in the account, where both drop out).
    Raises `UnitCreditError` where a rule has no weight to use: a Storno without its original, or several units with no MEA.
    """
    own: dict[tuple[uuid.UUID, uuid.UUID], list[OwnSoll]] = {}
    for row in own_soll:
        own.setdefault((row.owner_id, row.unit_id), []).append(row)
    units_of_soll: dict[uuid.UUID, set[uuid.UUID]] = {}
    for owner, unit in own:
        units_of_soll.setdefault(owner, set()).add(unit)
    reversed_ids = {p.reverses_id for p in payments if p.reverses_id is not None}
    ordered = sorted(payments, key=lambda p: (p.value_date, p.booked_at, p.payment_id))
    credits: dict[uuid.UUID, tuple[UnitCredit, ...]] = {}
    # (payer, unit): what the earlier payments of type SONDERZAHLUNG gave the unit, by the key the account counts it under.
    credited: dict[tuple[uuid.UUID, uuid.UUID], dict[tuple[int | None, int | None], Decimal]] = {}

    def soll_in_month(p: OwnerPayment, kind: str, year: int, month: int) -> dict[uuid.UUID, Decimal]:
        def due_in_month(row: OwnSoll) -> bool:
            if row.kind != kind:
                return False
            return (row.due_date.year, row.due_date.month) == (year, month) if kind == KIND_LEVY else (row.year, row.month) == (year, month)

        weights: dict[uuid.UUID, Decimal] = {}
        for unit in units_of_soll.get(p.payer, ()):
            amount = sum((row.amount for row in own[p.payer, unit] if due_in_month(row)), ZERO)
            if amount > 0:
                weights[unit] = amount
        return weights

    def open_levy(p: OwnerPayment) -> tuple[dict[uuid.UUID, Decimal], dict[uuid.UUID, LevyClaim | None]]:
        """The weight of each unit (his levy due by the value date less every credit of his earlier payments, pooled per unit)
        and, per unit, the one claim that is open on it, if there is one. A claim is open on a unit when what is due of it by
        the value date exceeds what the account counts under it."""
        weights: dict[uuid.UUID, Decimal] = {}
        claims: dict[uuid.UUID, LevyClaim | None] = {}
        for unit in units_of_soll.get(p.payer, ()):
            paid = credited.get((p.payer, unit), {})
            due: dict[LevyClaim, Decimal] = {}
            for row in own[p.payer, unit]:
                if row.kind == KIND_LEVY and row.due_date <= p.value_date:
                    claim = (row.due_date.year, row.due_date.month)
                    due[claim] = due.get(claim, ZERO) + row.amount
            still = sum(due.values(), ZERO) - sum(paid.values(), ZERO)
            if still > 0:
                weights[unit] = still
                claims[unit] = levy_claim_to_settle(
                    frozenset(claim for claim, amount in due.items() if amount > paid.get(claim, ZERO)))
        return weights, claims

    def by_mea(p: OwnerPayment) -> dict[uuid.UUID, Decimal]:
        units = sorted(set(_held_around(holdings, p.payer, p.value_date)))
        if len(units) <= 1:
            return {unit: Decimal(1) for unit in units}
        weights = {unit: unit_mea.get(unit) or ZERO for unit in units}
        if any(weight <= 0 for weight in weights.values()):
            raise UnitCreditError("A unit of the payer has no MEA to weigh a payment by")
        return weights

    for p in ordered:
        if p.reverses_id is not None:
            continue
        signed = p.signed_amount
        if p.unit_id is not None:
            placed = (UnitCredit(p.unit_id, signed),)
        else:
            month = (p.period_year, p.period_month) if p.period_year is not None and p.period_month is not None \
                else (p.value_date.year, p.value_date.month)
            weights = soll_in_month(p, KIND_LEVY if p.payment_type == PT_SONDERZAHLUNG else KIND_HAUSGELD, *month)
            claims: dict[uuid.UUID, LevyClaim | None] = {}
            if not weights and p.payment_type == PT_SONDERZAHLUNG:
                weights, claims = open_levy(p)
            weights = weights or by_mea(p)
            placed = _by_weight(signed, weights, claims) if weights else ()
        credits[p.payment_id] = placed
        if p.payment_type == PT_SONDERZAHLUNG and p.payment_id not in reversed_ids:
            for credit in placed:
                by_key = credited.setdefault((p.payer, credit.unit_id), {})
                key = credit_key(credit, p.period_year, p.period_month)
                by_key[key] = by_key.get(key, ZERO) + credit.amount
    for p in ordered:
        if p.reverses_id is None:
            continue
        original = credits.get(p.reverses_id)
        if original is None:
            raise UnitCreditError("A Storno needs the credits of the payment it reverses")
        credits[p.payment_id] = tuple(UnitCredit(credit.unit_id, -credit.amount, credit.levy_claim) for credit in original)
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

    The account never chooses which claim a credit settles: that is the key the credit carries (`credit_key`), which is the
    levy claim `credit_to_units` weighed a payment without a period by (owner decision of 2026-12-07) or else the payment's own
    period; a credit without any period is a position of its own. `include_payment_dates` is the one of `account_statement`: the
    items then carry the dated payment changes that the interest of a dunning notice is computed from (#1127).
    """
    claims = [(charge, _holders(holdings, _due(charge)) or None) for charge in charges]
    groups: dict[frozenset[uuid.UUID] | None, tuple[list[ExpectedCharge], list[PaymentInput]]] = {}
    for charge, debtors in claims:
        groups.setdefault(debtors, ([], []))[0].append(charge)

    for credit in credits:
        key = (credit.period_year, credit.period_month, credit.payment_type)
        owed = sorted(((_due(charge), debtors) for charge, debtors in claims
                       if (charge.period_year, charge.period_month, charge.payment_type) == key
                       and owes_claim(debtors, credit.owner_profile_id)),
                      key=lambda claim: (claim[0], sorted(map(str, claim[1]))))
        group = owed[0][1] if owed else _group_of_payer(holdings, credit.owner_profile_id, credit.value_date)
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
