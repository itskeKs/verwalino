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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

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


@dataclass(frozen=True)
class UnitCredit:
    """What a payment credits to one unit, signed like the payment: a receipt is positive, a refund negative.
    `by_open_levy` marks a credit that was weighed by the levy its payer still has open (step 3.4): the account counts it
    under the claim of that levy (`unit_account`)."""

    unit_id: uuid.UUID
    amount: Decimal
    by_open_levy: bool = False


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


def _by_weight(amount: Decimal, weights: Mapping[uuid.UUID, Decimal], by_open_levy: bool = False) -> tuple[UnitCredit, ...]:
    """One `distribute_amount` over the weights, the units in the order of their ids so that a tie of remainders goes to the
    earlier unit id. A unit that gets 0,00 gets no credit."""
    units = sorted(weights)
    shares = distribute_amount(amount, [weights[unit] for unit in units])
    return tuple(UnitCredit(unit, share, by_open_levy) for unit, share in zip(units, shares, strict=True) if share != ZERO)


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
       below 0,00; owner decision of 2026-12-07), and its credits say so (`UnitCredit.by_open_levy`). Without any weight the
       units the payer holds on the value date receive it by their MEA, else those he held on the last day he held any before
       it, else those he holds from the first day he holds any after it; a payer who never held a unit gets no credit.
    4. One `distribute_amount` per payment on its signed amount, the units in the order of their ids; no other step rounds.
    5. A receipt is positive, a refund negative, and a refund is weighed like a receipt of its key.

    "Earlier" is by value date and, on one date, by booking time (then id). A payment that a Storno reversed and the Storno
    itself count for nothing in the open levy of a later payment (as in the account, where both drop out).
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
    credited_levy: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = {}  # (payer, unit): what earlier levy payments gave it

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

    def open_levy(p: OwnerPayment) -> dict[uuid.UUID, Decimal]:
        weights: dict[uuid.UUID, Decimal] = {}
        for unit in units_of_soll.get(p.payer, ()):
            due = sum((row.amount for row in own[p.payer, unit] if row.kind == KIND_LEVY and row.due_date <= p.value_date), ZERO)
            still = due - credited_levy.get((p.payer, unit), ZERO)
            if still > 0:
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
            by_levy = False
            if not weights and p.payment_type == PT_SONDERZAHLUNG:
                weights = open_levy(p)
                by_levy = bool(weights)
            weights = weights or by_mea(p)
            placed = _by_weight(signed, weights, by_levy) if weights else ()
        credits[p.payment_id] = placed
        if p.payment_type == PT_SONDERZAHLUNG and p.payment_id not in reversed_ids:
            for credit in placed:
                key = (p.payer, credit.unit_id)
                credited_levy[key] = credited_levy.get(key, ZERO) + credit.amount
    for p in ordered:
        if p.reverses_id is None:
            continue
        original = credits.get(p.reverses_id)
        if original is None:
            raise UnitCreditError("A Storno needs the credits of the payment it reverses")
        credits[p.payment_id] = tuple(UnitCredit(credit.unit_id, -credit.amount, credit.by_open_levy) for credit in original)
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
    *, as_of: date, period: tuple[date, date], open_levy_credits: frozenset[uuid.UUID] = frozenset(),
) -> UnitAccount:
    """The account of one unit: `charges` are its claims (due dates set), `credits` what `credit_to_units` credited to it
    (booked payments carrying the payer), `holdings` its uncorrected ownership rows.

    A claim is owed by the owners of the unit on its due date; those owners are its group. A credit counts in the group of its
    key's claim (period year, month and type) when the payer is one of that claim's debtors, otherwise in the group the payer
    belonged to on the value date, else on the last day he held the unit before it. Inside a group the matching is the existing
    one (`account_statement`: the same key, the oldest due first); a surplus is never set off, so nothing crosses a group, and
    a claim whose due date falls in a gap of the ownership history is a group of unknown debtors that no payment settles.

    `open_levy_credits` are the payment ids of the credits that `credit_to_units` weighed by the levy their payer still had
    open (`UnitCredit.by_open_levy`; owner decision of 2026-12-07). They carry no period, and are counted under the claim of
    that levy: the one levy claim, due on or before the value date and owed by the payer, that the other credits leave open.
    With no such claim, or with several levies open at once (which of them a payment settles is no rule yet), they are placed
    like any credit, by their own key.
    """
    claims = [(charge, _holders(holdings, _due(charge)) or None) for charge in charges]
    groups: dict[frozenset[uuid.UUID] | None, tuple[list[ExpectedCharge], list[PaymentInput]]] = {}
    for charge, debtors in claims:
        groups.setdefault(debtors, ([], []))[0].append(charge)

    def place(credit: PaymentInput) -> None:
        key = (credit.period_year, credit.period_month, credit.payment_type)
        owed = sorted(((_due(charge), debtors) for charge, debtors in claims
                       if (charge.period_year, charge.period_month, charge.payment_type) == key
                       and debtors is not None and credit.owner_profile_id in debtors),
                      key=lambda claim: (claim[0], sorted(map(str, claim[1]))))
        group = owed[0][1] if owed else _group_of_payer(holdings, credit.owner_profile_id, credit.value_date)
        groups.setdefault(group, ([], []))[1].append(credit)

    for credit in credits:
        if credit.payment_id not in open_levy_credits:
            place(credit)
    if open_levy_credits:
        still_open = [(debtors, item) for debtors, (group_charges, group_credits) in groups.items() if debtors is not None
                      for item in account_statement(group_charges, group_credits, as_of=as_of).open_items
                      if item.payment_type == PT_SONDERZAHLUNG and item.open_amount > 0 and item.due_date is not None]
        for credit in credits:
            if credit.payment_id in open_levy_credits:
                keys = {(item.period_year, item.period_month) for debtors, item in still_open
                        if credit.owner_profile_id in debtors and item.due_date <= credit.value_date}
                if len(keys) == 1:
                    (year, month), = keys
                    credit = replace(credit, period_year=year, period_month=month)
                place(credit)
    entries: list[UnitItem] = []
    soll = ist = due_balance = not_yet_due = ZERO
    for group in sorted(groups, key=lambda g: (g is None, sorted(map(str, g or ())))):
        result = account_statement(groups[group][0], groups[group][1], as_of=as_of)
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
