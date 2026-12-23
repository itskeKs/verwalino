"""Settlement oracle frozen at 13d703c3 for #1128."""
from __future__ import annotations

import uuid
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from heapq import heappop, heappush
from uuid import UUID

from app.engine.payment_blocks import _Payment, RecordPart

from app.engine.unit_account import (
    CLAIM_TYPES, ZERO, UnitCredit, UnitItem, UnitAccount, claim_days, holders_on,
    credit_day, dunning_account, select_dunning_period, account_statement,
    LevyClaim, PaymentInput, ExpectedCharge, OwnerPeriodInput, credit_input,
)
from app.engine.unit_account import _AllocationWalk, _UnitPaymentInput, _day_of_payer, _due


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


@dataclass(frozen=True)
class _Target:
    """One claim, one refund or the share's unused credit."""
    kind: str
    claim: LevyClaim | None = None
    due: date | None = None
    group: frozenset[uuid.UUID] | None = None
    group_day: date | None = None
    refund: uuid.UUID | None = None


def _placement(account, shares, refunds, unit):
    """Walk twice with the same pinned balances, reserving repayments between walks."""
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
    for c in shares:
        parts = allocate(walk, c, c.amount)
        left = parts[-1].amount if parts and not parts[-1].claim else ZERO
        key = c.owner_profile_id, c.booked_type
        for amount, local, pool in ((left, local_free, free), (c.amount - left, local_used, used)):
            if amount:
                lot = _Lot(c, amount)
                local[c.group][key].append(lot)
                pool[key].append(lot)

    placement = {c.payment_id: defaultdict(Decimal) for c in shares}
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
                placement[c.payment_id][target] += amount
                needed -= amount

    walk = _AllocationWalk(account, ())
    for c in shares:
        targets = placement[c.payment_id]
        for part in allocate(walk, c, c.amount - sum(targets.values(), ZERO)):
            target = (_Target(part.claim_type, part.claim, part.claim_due_date) if part.claim
                      else _Target(c.booked_type, group=c.group, group_day=c.group_day))
            targets[target] += part.amount
    return placement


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
                continue
            before, after = previous[pid], current[pid]
            for target in before.keys() | after.keys():
                delta = after.get(target, ZERO) - before.get(target, ZERO)
                if delta:
                    moves.append((c, target, delta))
                    if delta > ZERO and not target.claim:
                        budget[target.group, target.kind] += delta
        # Apply departures in walk order, repayments before leftover credit.
        moves.sort(key=lambda m: (m[0].rank or 0, m[1].refund is None, m[1].refund))
        for c, target, delta in moves:
            history = entries[c.payment_id, target]
            if target.claim:
                history.append((day + timedelta(days=refund_phase), delta))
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


def settle_unit(credits: Sequence[_UnitPaymentInput], claims: Sequence[ExpectedCharge],
                holdings: Sequence[OwnerPeriodInput], *, as_of: date) -> Sequence[PaymentInput]:
    """Settle once against the full unit basis, independently of the reader's visible charges."""
    refunds = [c for c in credits if c.direction == "OUT" and c.period_year is None
               and c.payment_type in CLAIM_TYPES and c.value_date <= as_of]
    pinned = [c for c in credits if c.period_year is not None and c.period_month is not None and not c.floating]
    points = {(c.value_date, False) for c in pinned if c.direction == "OUT"} | {(r.value_date, True) for r in refunds}
    if not points or not holdings:
        return credits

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
    refund_days = {((r.group, r.payment_type), r.value_date) for r in refunds}

    def states():
        for day, phase in [(date.min, False), *sorted(points)]:
            active = [r for r in refunds if (r.value_date, True) <= (day, phase)]
            assigned = [c for c in pinned if c.direction == "IN" or c.value_date <= day]
            account = unit_account(claims, assigned, holdings, as_of=as_of, period=(as_of, as_of))
            yield day, phase, _placement(account, shares, active, holdings[0].unit_id)

    entries = _dated_parts(shares, states(), refund_days)
    result = [c for c in credits if not c.floating]
    for (pid, target), history in entries.items():
        year, month = target.claim or (None, None)
        for when, amount in history:
            if amount:
                result.append(replace(by_id[pid], payment_type=target.kind, period_year=year, period_month=month,
                                      group=target.group, group_day=target.group_day,
                                      claim_due_date=target.due, value_date=when,
                                      amount=abs(amount), direction="IN" if amount > ZERO else "OUT"))
    return result


def record_parts(payments: Mapping[UUID, _Payment], credits: Mapping[UUID, Sequence[UnitCredit]],
                 claims: Mapping[UUID, Sequence[ExpectedCharge]], history: Sequence[OwnerPeriodInput],
                 end: date) -> dict[UUID, tuple[RecordPart, ...]]:
    """Settle active receipts at the statement cutoff. Reversed pairs mirror the original allocation."""
    holdings = defaultdict(list)
    for row in history:
        holdings[row.unit_id].append(row)
    active = defaultdict(list)
    parts = {pid: [] for pid in payments}

    def append(unit, c):
        key = c.period_year, c.period_month, c.payment_type
        parts[c.payment_id].append(RecordPart(unit, c.signed_amount, key, c.claim_due_date,
                                              c.group_day, c.owner_profile_id, c.value_date))

    for pid, shares in credits.items():
        p = payments[pid]
        if p.reverses_id is not None:
            continue
        for share in shares:
            c = credit_input(share, pid, p.payment_type, p.period_year, p.period_month, p.owner_profile_id, p.value_date)
            if p.reversed_by_id is not None:
                append(share.unit_id, c)
            else:
                active[share.unit_id].append(c)
    for unit, inputs in active.items():
        for c in settle_unit(inputs, claims.get(unit, ()), holdings[unit], as_of=end):
            append(unit, c)
    for pid, p in payments.items():
        if p.reverses_id is not None:
            parts[pid] = [replace(s, amount=-s.amount) for s in parts[p.reverses_id]]
    return {pid: tuple(rows) for pid, rows in parts.items()}
