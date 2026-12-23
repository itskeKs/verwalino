"""Pure inputs to the block-keyed WEG payment record."""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import NamedTuple, Protocol
from uuid import UUID

from app.engine.mietkonto import ExpectedCharge
from app.engine.rounding import distribute_amount
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import Block, CreditKey, UnitCredit, block_of, credit_input, settled_totals

# Bound synchronous block computation per request: about 110 MiB (roughly
# 2 KiB per booked owner payment) and, measured on 60 units, 3 to 6 CPU
# seconds at the limit depending on the shape (co-owners cost most).
MAX_RECORD_PAYMENTS = 50_000


class UnitOwnersUnknown(ValueError):
    def __init__(self, unit_id: UUID, day: date):
        self.unit_id, self.day = unit_id, day
        super().__init__(unit_id, day)


class PaymentUnitUnknown(ValueError):
    def __init__(self, payment_id: UUID | None, *, owner_id: UUID | None = None):
        self.payment_id = payment_id
        self.owner_id = owner_id
        super().__init__(payment_id, owner_id)


@dataclass(frozen=True)
class BlockFacts:
    plan_soll: Decimal
    planned_reserve: Decimal
    hausgeld_share: Decimal
    in_full: bool


@dataclass(frozen=True, slots=True)
class RecordPart:
    unit_id: UUID
    amount: Decimal
    key: CreditKey
    due: date | None
    group_day: date | None
    payer: UUID
    value_date: date


class Planned(NamedTuple):
    unit_id: UUID
    day: date
    amount: Decimal
    due: date | None = None


@dataclass(frozen=True)
class BlockInputs:
    history: Sequence[OwnerPeriodInput]
    parts: Mapping[UUID, Sequence[RecordPart]]
    claims: Mapping[UUID, Sequence[ExpectedCharge]]
    soll: Mapping[UUID, Sequence[ExpectedCharge]]
    planned: Sequence[Planned]
    reserve_parts: Mapping[tuple[UUID, UUID], Decimal | None]
    scope_units: frozenset[UUID]
    start: date
    end: date


class _Payment(Protocol):
    owner_profile_id: UUID
    payment_type: str
    period_year: int | None
    period_month: int | None
    value_date: date
    reverses_id: UUID | None
    reversed_by_id: UUID | None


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
        unchanged, receipts, totals = settled_totals(inputs, claims.get(unit, ()), holdings[unit], as_of=end)
        for c in unchanged:
            append(unit, c)
        for (pid, target), amount in totals.items():
            key = (*(target.claim or (None, None)), target.kind)
            receipt = receipts[pid]
            parts[pid].append(RecordPart(unit, amount, key, target.due, target.group_day,
                                         receipt.owner_profile_id, receipt.value_date))
    for pid, p in payments.items():
        if p.reverses_id is not None:
            parts[pid] = [replace(s, amount=-s.amount) for s in parts[p.reverses_id]]
    return {pid: tuple(rows) for pid, rows in parts.items()}


def spread(amount: Decimal, weights: Mapping[Block, Decimal]) -> dict[Block, Decimal]:
    blocks = sorted(weights)
    return dict(zip(blocks, distribute_amount(amount, [abs(weights[b]) for b in blocks]), strict=True))


def block_of_month(history: Sequence[OwnerPeriodInput], unit_id: UUID, instalment: ExpectedCharge) -> Block:
    """Use the unit's own history and the instalment's actual due day for both Soll and reserve."""
    day = instalment.due_date
    assert day is not None
    block = block_of([h for h in history if h.unit_id == unit_id], unit_id, day)
    if block is None:
        raise UnitOwnersUnknown(unit_id, day)
    return block


def block_soll(history: Sequence[OwnerPeriodInput], charges: Mapping[UUID, Sequence[ExpectedCharge]],
               *, months: dict | None = None) -> dict[Block, Decimal]:
    """The record also needs the same month assignments for planned reserve."""
    holdings = defaultdict(list)
    for h in history:
        holdings[h.unit_id].append(h)
    soll = defaultdict(Decimal)
    for unit, instalments in charges.items():
        for charge in instalments:
            block = block_of_month(holdings[unit], unit, charge)
            if months is not None:
                months[unit, charge.period_year, charge.period_month] = block
            soll[block] += charge.amount
    return soll


def reserve_paid_by_block(ledger_rows, entries) -> dict[Block, Decimal]:
    """Attribute only in-period contributions, keeping the ledger's signed cash cents."""
    movements = defaultdict(list)
    for entry in entries:
        if entry.movement_id is not None and entry.block is not None:
            movements[entry.movement_id].append(entry)
    paid = defaultdict(Decimal)
    total = Decimal('0.00')
    for row in ledger_rows:
        if row['kind'] != 'CONTRIBUTION':
            continue
        amount = Decimal(row['amount'])
        total += amount
        if row.get('unit_id'):
            paid[Block(UUID(row['unit_id']), date.fromisoformat(row['since']))] += amount
            continue
        parts = movements[UUID(row['payment_id'])]
        if not parts:
            raise RuntimeError('Reserve contribution without a payment record block')
        weights = {e.block: e.reserve or Decimal(0) for e in parts}
        if not any(weights.values()):
            weights = {e.block: abs(e.credit) for e in parts}
        for block, share in spread(amount, weights).items():
            paid[block] += share
    assert sum(paid.values()) == total
    return dict(paid)
