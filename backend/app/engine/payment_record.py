"""The payment record of a WEG statement: which payments and Stornos it counted (#1062, #1118, ADR 0018).

One pure function, `build_payment_record`, reads the booked owner payments of a property and gives, per owner, one entry
per movement the statement counts: a payment of the types Hausgeld, Rücklagenanteil or Sonderzahlung, or the Storno row
of one. Everything the statement shows of those payments is a sum of the entries (`paid_by_owner`, `levy_by_owner`),
and the owners the statement names because they paid are `payers`: no other function derives them.

Which statement counts a movement, and with how much cash, is decided by `app.engine.payment_placement` from what the
finalized statements of the reserve froze (#1118): a payment lands in the year of its value date and a Storno of a payment
that a finalized statement credited in the year of its Berlin booking day; a payment booked after its year was finalized
lands, `carried`, in the first later period without a finalized statement; the cash of an entry is the signed amount less
what the other standing statements hold of the movement. `received` is a payment dated in the period, `carried` one dated
before it, `taken_back` the Storno of a credit another statement gave, `kept` a payment whose Storno another chain holds,
`netted` a pair both halves of which are here and nobody else holds either, and `rounding` a cent that no payment holds
(below).

The *parts* of an entry (#1119) are frozen with it: `paid` goes into the paid Hausgeld, `levy` into the paid levies, `out` is
what leaves the reserve for a reserve share. A Hausgeld payment is `paid` at its cash, a Sonderzahlung `levy`. A *pinned* entry
(`kept`, `taken_back`, the Storno of a `netted` share) takes the negated sums of what the other standing statements hold of its
unit (the payment and its Storno), so that the unit nets over the statements of the reserve; the reserve shares that are not
pinned share what the Hausgeld leaves of the Soll unpaid (`covered_reserve` over the paid Hausgeld, the pinned entries
included), each at most its cash, and their `out` is `reserve_contribution_correction`, each at most its `paid` and any excess
on the last. A payer credited in full (#917) has `paid = out = cash` on each share. What an older statement holds of a unit is
read by `Placement.pin` (`app.engine.payment_placement`). A pinned `taken_back` entry also freezes which standing statements held
that credit, their ids in period order, as `credited_by` (#1121; `Placement.credited_by`): the standing statement of a period
changes with corrections, so page and PDF could not tell later which year credited what a Storno took back. The key exists only
on such an entry that names one (the Storno of a refund gives a debit back and takes no credit back: it names none), so a record of
m4.18.0 and every other entry has the payload it always had. The Storno of a refund gives a debit back, and its `taken_back` entry freezes
the statements that charged the refund the same way as `charged_by` (#1260; `Placement.charged_by`, the mirror of `credited_by`: the others
hold a negative `paid` or `levy` of the unit), so that page and PDF can say that the statement gives a refund back; the key exists only on
such an entry that names one, so no other entry changes. A `carried` entry placed by the late step (`Placement.late_root`) freezes
the root of the statement of the value-date period that closed the year without the payment as `closed_by` (#1122), the same way and
for the same reason: the statement a payment counts for a closed year is named on page and PDF, and which statement that was cannot be
derived later. It is written for a credit and for a late refund (#1260: an entry whose cash is negative, which counts negative in the
statement that carries it), so no other entry changes either. So is a
`kept` entry that lies outside its period: the correction of the year that carried the payment keeps it when another chain holds its Storno
(the role of the pair wins over `carried`, `_roles`), and the statement the root named still names it there; the key comes from the same
predicate (`Placement.late_root`), never from the record of the root. A `kept` payment of the period itself is no late one and has none.

`reproduce_record` is the rule of the engines m4.12.0 to m4.18.0, which counted by value date and after a year counted by
the assigned month (#907, `previous`) the payments around the year end once; the placement reads the amounts of such
statements from it, and the new record takes from it the cent a month cut by the year end leaves (`rounding`):

- a payment and its Storno that the statement would count net to nothing and are two `netted` entries, whenever the
  Storno was booked;
- after a year counted by the assigned month (#907, `previous`) the payments around the year end count once: what that
  year credited of a payment received in the period is left out of it, what it could not count of a payment received in
  its own period is `carried` here, and what it credited of a payment reversed after its finalization is `taken_back`
  by the Storno. A month cut by the year end is rounded once for all its payments, which leaves at most a cent that no
  payment holds: one `rounding` entry per owner and type;
- a separately paid reserve share covers only the Soll that the Hausgeld leaves unpaid (`covered_reserve`), distributed
  over the positive shares in the order value date, booking time, id, each at most its cash; for a payer credited in
  full (#917) every share is its own `paid`, with its sign.

`cash` is the signed amount counted here. `paid` goes into the paid Hausgeld of the statement (`paid_advances`), `levy`
into the paid levies (`levy_paid`); the rest of a reserve share is its reserve part. Zero cash is retained for paid-only
take-backs and complete block decisions. Rows are objects with the attributes of a payment (`id`,
`owner_profile_id`, `payment_type`, `direction`, `amount`, `period_year`, `period_month`, `value_date`, `status`,
`booked_at`, `reversed_by_id`, `reverses_id`); the repository loads them for the whole property in one read.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction

from app.engine.payment_blocks import BlockFacts, BlockInputs, PaymentUnitUnknown, UnitOwnersUnknown, block_soll, spread
from app.engine.unit_account import Block, _held_around, block_of, claim_days, credit_block
from app.engine.payment_placement import (
    BLOCKS_FROM, at_least, R6, REMAINDER, RecordRefusal,
    KEPT, NETTED, TAKEN_BACK, Placement, Statement, allocate_split, cents, order_key as _key, rows_as_of, signed as _signed,
)
from app.engine.payment_transition import (
    HAUSGELD, LEVY, RESERVE, TYPES, carried, credited_before, credited_by_assigned_month, held_at, received_before,
    unseen, withdrawn,
)
from app.engine.reserve_ledger import block_reserve, covered_reserve, money, reserve_credited_in_full, reserve_parts_by_block

RECEIVED, CARRIED, ROUNDING = "received", "carried", "rounding"
ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_TYPE_ORDER = {HAUSGELD: 0, RESERVE: 1, LEVY: 2}


@dataclass(frozen=True)
class RecordEntry:
    """One movement a statement counts for one owner; `movement_id` is None for a `rounding` entry (no movement)."""

    owner_profile_id: uuid.UUID
    movement_id: uuid.UUID | None
    type: str
    role: str
    cash: Decimal
    paid: Decimal = ZERO
    levy: Decimal = ZERO
    out: Decimal | None = ZERO      # what leaves the reserve for it (#1119); None: a record of m4.18.0 that froze none
    credited_by: tuple[uuid.UUID, ...] = ()     # the statements that credited what a `taken_back` entry takes back, by period (#1121)
    charged_by: tuple[uuid.UUID, ...] = ()      # the statements that charged the refund a `taken_back` entry gives back, by period (#1260)
    closed_by: uuid.UUID | None = None          # the root of the closed year a `carried` or `kept` entry counts a late payment for (#1122, #1260)
    unit_id: uuid.UUID | None = None
    since: date | None = None
    credit: Decimal | None = None
    reserve: Decimal | None = None

    @property
    def block(self) -> Block | None:
        return Block(self.unit_id, self.since) if self.unit_id is not None else None


@dataclass(frozen=True)
class PaymentRecord:
    """The entries in a fixed order (owner, type, value date, booking time, id; rounding last) and who paid.

    `payers` are the owners a statement names because of their payments (the roster of a statement).

    What the reserve ledger of the statement reads besides (#1120, `app.engine.reserve_ledger.record_ledger`), never frozen as
    such (the ledger rows freeze what it books): `pinned`, the movements whose entries take the parts of their unit from the other
    statements (their `out` is booked by a row of its own); `counters`, the late rows of older ledgers it counters, and `kept`,
    those of the member it replaces that it keeps (`Placement.counters`, `Placement.kept`); `holders`, the standing older
    statements that hold a movement it counts, or the payment of a Storno it counts; `in_full`, the owners credited in full (#917);
    `counted`, every movement it counts (its period is the target, or its chain keeps it), with a cash or without one; `lam`, the
    reserve cash of each Hausgeld payment and Storno that its `out` was computed with (None: unassigned), set by the reader of the
    database (`WegPaymentYearRepository.payment_record`).
    """

    entries: tuple[RecordEntry, ...] = ()
    payers: frozenset[uuid.UUID] = frozenset()
    pinned: frozenset[uuid.UUID] = frozenset()
    counters: tuple = ()
    kept: tuple = ()
    holders: Mapping = field(default_factory=dict)
    in_full: frozenset[uuid.UUID | Block] = frozenset()
    counted: frozenset[uuid.UUID] = frozenset()
    lam: Mapping = field(default_factory=dict)
    blocks: Mapping[Block, BlockFacts] = field(default_factory=dict)
    reserve_blocks: Mapping[uuid.UUID, Mapping[Block, Decimal]] = field(default_factory=dict)

    def _by_block(self, part: str) -> dict[Block, Decimal]:
        totals = defaultdict(Decimal)
        for e in self.entries:
            if e.block is not None:
                totals[e.block] += getattr(e, part)
        return dict(totals)

    def paid_by_block(self) -> dict[Block, Decimal]:
        return self._by_block("paid")

    def levy_by_block(self) -> dict[Block, Decimal]:
        return self._by_block("levy")

    def blocks_payload(self) -> list[dict]:
        return [dict(unit_id=str(b.unit_id), since=b.since.isoformat(), plan_soll=_text(f.plan_soll),
                     planned_reserve=_text(f.planned_reserve), hausgeld_share=_text(f.hausgeld_share), in_full=f.in_full)
                for b, f in sorted(self.blocks.items())]

    def paid_by_owner(self) -> dict[uuid.UUID, Decimal]:
        return _sum_by_owner(self.entries, "paid")

    def levy_by_owner(self) -> dict[uuid.UUID, Decimal]:
        return _sum_by_owner(self.entries, "levy")

    def paid(self, owner_id: uuid.UUID) -> Decimal:
        return self.paid_by_owner().get(owner_id, ZERO)

    def levy(self, owner_id: uuid.UUID) -> Decimal:
        return self.levy_by_owner().get(owner_id, ZERO)

    def payload(self) -> list[dict]:
        return entries_payload(self.entries)


def _text(amount: Decimal) -> str:
    return format(amount.quantize(_CENT), "f")


def entries_payload(entries: Iterable[RecordEntry]) -> list[dict]:
    """The entries as the snapshot freezes them: ids and amounts as strings, `[]` for a record without entries."""
    return [{
        "owner_profile_id": str(e.owner_profile_id),
        "movement_id": str(e.movement_id) if e.movement_id is not None else None,
        "type": e.type, "role": e.role, "cash": _text(e.cash), "paid": _text(e.paid), "levy": _text(e.levy),
        "out": _text(e.out if e.out is not None else ZERO),
        **({"unit_id": str(e.unit_id), "since": e.since.isoformat()} if e.block else {}),
        **({"credit": _text(e.credit)} if e.credit is not None else {}),
        **({"reserve": _text(e.reserve)} if e.reserve is not None else {}),
        **({"credited_by": [str(statement) for statement in e.credited_by]} if e.role == TAKEN_BACK and e.credited_by else {}),
        **({"charged_by": [str(statement) for statement in e.charged_by]} if e.role == TAKEN_BACK and e.charged_by else {}),
        **({"closed_by": str(e.closed_by)} if e.role in (CARRIED, KEPT) and e.closed_by is not None else {}),
    } for e in entries]


def _sum_by_owner(entries: Iterable[RecordEntry], part: str) -> dict[uuid.UUID, Decimal]:
    totals: dict[uuid.UUID, Decimal] = {}
    for entry in entries:
        totals[entry.owner_profile_id] = totals.get(entry.owner_profile_id, ZERO) + getattr(entry, part)
    return {owner: total.quantize(_CENT) for owner, total in totals.items()}


def reproduce_record(
    payments: Iterable, start: date, end: date, *, previous=None, plan_soll: Mapping[uuid.UUID, Decimal] | None = None,
    unit_owners: Mapping[uuid.UUID, bool] | None = None,
) -> PaymentRecord:
    """The record of the statement of [start, end] as the engines m4.12.0 to m4.18.0 counted it, over the booked owner
    payments of its property.

    `previous` is the finalized statement that closes the day before and counted by the assigned month (#907), else
    None; it has `period_start`, `period_end`, `finalized_at`, `credited_levy_payments`, `lists(owner)`, `soll_of(owner)`
    and what it froze per owner (`paid`, `plan_soll`, `levy_paid`). `plan_soll` is the dated Hausgeld Soll per owner that
    caps the cover of a reserve share (an owner without one: none), `unit_owners` the owners of a unit of the scope at
    any time, mapped to whether they hold one in the period: with them `reserve_credited_in_full` decides who is
    credited in full (#917).
    """
    plan_soll = plan_soll or {}
    unit_owners = unit_owners or {}
    rows: dict[uuid.UUID, list] = defaultdict(list)
    for payment in payments:
        if payment.owner_profile_id is not None and payment.status == "booked" and payment.payment_type in TYPES:
            rows[payment.owner_profile_id].append(payment)

    entries: list[RecordEntry] = []
    payers: set[uuid.UUID] = set()
    for owner_id in sorted(rows, key=str):
        soll = plan_soll.get(owner_id)
        in_full = reserve_credited_in_full(
            holds_unit=unit_owners.get(owner_id, False), ever_owned=owner_id in unit_owners,
            plan_soll=soll if soll is not None else ZERO)
        found, settles = _owner(owner_id, rows[owner_id], start, end, previous, soll, in_full)
        entries.extend(found)
        if settles:
            payers.add(owner_id)

    return PaymentRecord(tuple(entries), frozenset(payers))


def _owner(owner_id, rows, start, end, previous, soll, in_full) -> tuple[list[RecordEntry], bool]:
    """The entries of one owner and whether the statement names him as a payer."""
    listed = previous is None or previous.lists(owner_id)
    cover_soll = None if previous is None else previous.soll_of(owner_id)
    keyed: list[tuple[tuple, RecordEntry]] = []
    assigned_reserve = ZERO
    for payment_type in TYPES:
        found, assigned = _of_type(owner_id, rows, payment_type, start, end, previous, listed, in_full, cover_soll)
        keyed.extend(((_TYPE_ORDER[payment_type], *key), entry) for key, entry in found)
        if payment_type == RESERVE:
            assigned_reserve = assigned
    keyed.sort(key=lambda item: item[0])
    entries = _with_parts(keyed, soll, in_full)
    if previous is None:
        settles = any(entry.role != NETTED for entry in entries)
    else:
        # After a year counted by the assigned month a payer whose payments net to nothing has nothing to settle; a payer
        # credited in full whose reserve shares net to nothing by the cover is named all the same when the reading by
        # the assigned month leaves something (#917), with 0,00 where the cover credited nothing of it.
        nets = _sum_by_type(entries)
        settles = any(nets.get(t, ZERO) != 0 for t in TYPES) or (in_full and assigned_reserve != 0)
    return entries, settles


def _sum_by_type(entries: Iterable[RecordEntry]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for entry in entries:
        totals[entry.type] = totals.get(entry.type, ZERO) + entry.cash
    return totals


def _of_type(owner_id, rows, payment_type, start, end, previous, listed, in_full, cover_soll):
    """((sort key, entry) ..., the net of the type by the assigned-month reading of the cover) of one payment type.

    The sum of the entries is what `payment_transition.net_received_in_period` gives; the transition leaves out per
    payment what the year before credited of it (its `share`), and what no payment holds, the cent of a month cut by a
    year end that is rounded once for all its payments, is the one `rounding` entry.
    """
    mine = [p for p in rows if p.payment_type == payment_type]

    def in_period(p) -> bool:
        return start <= p.value_date <= end

    held = []
    if previous is not None and listed and (payment_type != LEVY or previous.credited_levy_payments):
        held = held_at(mine, previous.finalized_at)
    touched = [p for p in held if in_period(p) or carried(p, payment_type, previous) or withdrawn(p, previous)]

    shares: dict[uuid.UUID, Decimal] = {}
    left_out, gap = ZERO, ZERO
    if held:
        def credit(selection) -> Decimal:
            return credited_by_assigned_month(selection, payment_type, previous.period_start, previous.period_end)

        touched_ids = {p.id for p in touched}
        left_out = credit(held) - credit([p for p in held if p.id not in touched_ids])
        # A payer credited in full: what the cover of the year before took of a reserve share reversed after its
        # finalization is taken back, not the share (`net_received_in_period`), one marginal step per share in order.
        taken = [p for p in touched if p.reversed_by_id is not None] if in_full and payment_type == RESERVE else []
        taken_ids = {p.id for p in taken}
        for p in touched:
            if p.id not in taken_ids:
                shares[p.id] = credit([p])
        if taken:
            remaining = [p for p in held if p.id not in taken_ids]
            hausgeld = credited_before(rows, HAUSGELD, previous)

            def cover(reserve: Decimal) -> Decimal:
                return ZERO if cover_soll is None else covered_reserve(hausgeld, reserve, cover_soll)

            marginal = cover(credit(held)) - cover(credit(remaining))
            gap = marginal - (credit(held) - credit(remaining))
            left_out += gap
            grown, before = list(remaining), cover(credit(remaining))
            for p in sorted(taken, key=_key):
                grown.append(p)
                after = cover(credit(grown))
                shares[p.id] = after - before
                before = after

    found: list[tuple[tuple, RecordEntry]] = []

    def add(movement_id, role: str, cash: Decimal, key: tuple) -> None:
        if cash != 0:
            found.append((key, RecordEntry(owner_id, movement_id, payment_type, role, cash)))

    for p in mine:
        if p.reverses_id is not None:
            continue
        signed = _signed(p)
        if p.reversed_by_id is None:
            if in_period(p):
                role = RECEIVED
            elif previous is not None and received_before(p, previous) and (
                    carried(p, payment_type, previous) or unseen(p, previous)):
                role = CARRIED
            else:
                continue
            add(p.id, role, signed - shares.get(p.id, ZERO), (0, *_key(p), 0))
            continue
        storno_key = (0, *_key(p), 1)
        share = shares.get(p.id, ZERO)
        if share != 0:
            add(p.reversed_by_id, TAKEN_BACK, -share, storno_key)
        elif in_period(p):
            add(p.id, NETTED, signed, (0, *_key(p), 0))
            add(p.reversed_by_id, NETTED, -signed, storno_key)
    rounding = -(left_out - sum(shares.values(), ZERO))
    if rounding != 0:
        found.append(((1,), RecordEntry(owner_id, None, payment_type, ROUNDING, rounding)))
    net = sum((entry.cash for _, entry in found), ZERO)
    return found, net + gap


def _with_parts(keyed: list[tuple[tuple, RecordEntry]], soll: Decimal | None, in_full: bool) -> list[RecordEntry]:
    """Fill in `paid` and `levy` as the engines m4.12.0 to m4.18.0 did (`reproduce_record`): Hausgeld and levy at cash, the cover
    of the reserve shares in cover order, no `out` (the record of m4.18.0 froze none). The new record has `_with_split`."""
    entries = [entry for _, entry in keyed]
    hausgeld = sum((e.cash for e in entries if e.type == HAUSGELD), ZERO)
    shares = [i for i, e in enumerate(entries) if e.type == RESERVE and e.role != NETTED]
    paid_of_share: dict[int, Decimal] = {}
    if in_full:
        paid_of_share = {i: entries[i].cash for i in shares}
    else:
        cover = ZERO if soll is None else covered_reserve(hausgeld, sum((entries[i].cash for i in shares), ZERO), soll)
        for i in shares:    # `keyed` is sorted: value date, booking time, id, the rounding entry last
            if entries[i].cash > 0:
                paid_of_share[i] = min(entries[i].cash, cover)
                cover -= paid_of_share[i]
    result = []
    for i, entry in enumerate(entries):
        if entry.type == HAUSGELD:
            result.append(replace(entry, paid=entry.cash, out=None))
        elif entry.type == LEVY:
            result.append(replace(entry, levy=entry.cash, out=None))
        else:
            result.append(replace(entry, paid=paid_of_share.get(i, ZERO), out=None))
    return result


def unreproduced_fields(owner_id, rows, previous) -> list[tuple[uuid.UUID, str]]:
    """The fields of one owner for which what an assigned-month statement froze is not what its payments make (#907).

    What it credited is derived from the immutable payments as they were at its finalization. When that differs from
    the figure it froze (a statement of an engine that counted differently than the rule models, such as an m4.4.0
    statement before separate reserve shares were credited), carrying a figure over would be a guess.
    """
    hausgeld = credited_before(rows, HAUSGELD, previous)
    reserve = credited_before(rows, RESERVE, previous)
    plan = (previous.plan_soll or {}).get(owner_id)
    derived = hausgeld if plan is None else hausgeld + covered_reserve(hausgeld, reserve, plan)
    found = []
    if derived != previous.paid[owner_id]:
        found.append((owner_id, "paid_advances"))
    if credited_before(rows, LEVY, previous) != (previous.levy_paid or {}).get(owner_id, ZERO):
        found.append((owner_id, "levy_paid"))
    return found


def build_payment_record(
    payments: Iterable, start: date, end: date, *, statements: Iterable[Statement] = (), chain: uuid.UUID | None = None,
    previous: Statement | None = None, plan_soll: Mapping[uuid.UUID, Decimal] | None = None,
    unit_owners: Mapping[uuid.UUID, bool] | None = None, lam: Mapping[uuid.UUID, Decimal] | None = None,
    planned: Mapping[uuid.UUID, Decimal] | None = None,
    engine: str = "m4.19.0", blocks: BlockInputs | None = None,
    listed: frozenset[uuid.UUID] = frozenset(),
) -> PaymentRecord:
    """The record of the statement of [start, end] over the booked owner payments of its property (#1118, #1119).

    `statements` are the finalized WEG statements of the reserve, every member of every chain, and `chain` the root of the
    chain this statement belongs to (None for a first statement of its period): the placement counts a movement here when
    this period is its target or this chain keeps it, and takes from its cash what the standing statements of the other
    chains hold (`app.engine.payment_placement`). It refuses (`RecordRefusal`) where an older statement it must read an
    amount or a part of does not reproduce its frozen figures.

    `previous` is the finalized statement that closes the day before if it counted by the assigned month (#907): the cent a
    month cut by the year end leaves in the arithmetic of that year is one `rounding` entry per owner and type, and a payer
    whose payments it credited is named by the net of his entries. `plan_soll` is the dated Hausgeld Soll per owner that caps
    the cover of a reserve share (an owner without one: none), `unit_owners` the owners of a unit of the scope at any time,
    mapped to whether they hold one in the period: with them `reserve_credited_in_full` decides who is credited in full (#917).
    `lam` is the reserve cash of each Hausgeld payment and Storno (the rows of the ledgers, the earliest finalized one first)
    and `planned` the planned reserve contribution per owner: they decide what leaves the reserve for the shares (`out`). A
    caller that reads only the paid and levy figures and the payers passes none.

    With block inputs from m4.20.0, pass only frozen or explicitly assigned totals in lam for new decisions.
    The exact unit parts supply every other total. The ledger reads the resulting PaymentRecord.lam.
    """
    plan_soll = plan_soll or {}
    unit_owners = unit_owners or {}
    planned = planned or {}
    lam = lam or {}
    rows = [p for p in payments if p.owner_profile_id is not None and p.status == "booked" and p.payment_type in TYPES]
    placement = Placement(rows, statements, (start, end), chain, reproduce=reproduce_record, unreproduced=unreproduced_fields,
                          lam=lam)
    cash, held = placement.cash()
    take_backs = placement.paid_only_take_backs(cash)
    by_id = {p.id: p for p in rows}
    roles = _roles(by_id, cash, held, placement, start, end)
    amounts = {**cash, **{storno: ZERO for storno in take_backs}}
    roles.update({storno: TAKEN_BACK for storno in take_backs})
    legacy = None if previous is None else reproduce_record(
        rows, start, end, previous=previous, plan_soll=plan_soll, unit_owners=unit_owners)

    keyed_by_owner: dict[uuid.UUID, list[tuple[tuple, RecordEntry]]] = defaultdict(list)
    for movement_id, amount in amounts.items():
        movement = by_id[movement_id]
        original = movement if movement.reverses_id is None else by_id.get(movement.reverses_id, movement)
        key = (_TYPE_ORDER[movement.payment_type], 0, *_key(original), 0 if movement.reverses_id is None else 1)
        keyed_by_owner[movement.owner_profile_id].append((key, RecordEntry(
            movement.owner_profile_id, movement_id, movement.payment_type, roles[movement_id], amount)))
    if legacy is not None:
        for entry in legacy.entries:
            if entry.role == ROUNDING:
                keyed_by_owner[entry.owner_profile_id].append(((_TYPE_ORDER[entry.type], 1), entry))

    entries: list[RecordEntry] = []
    payers: set[uuid.UUID] = set()
    pinned: set[uuid.UUID] = set()
    block_inputs = blocks if blocks is not None and at_least(engine, BLOCKS_FROM) else None
    movement_pins = {}
    credited_in_full: set[uuid.UUID | Block] = set()
    for owner_id in sorted(set(keyed_by_owner) | (legacy.payers if legacy is not None else set()), key=str):
        soll = plan_soll.get(owner_id)
        in_full = reserve_credited_in_full(
            holds_unit=unit_owners.get(owner_id, False), ever_owned=owner_id in unit_owners,
            plan_soll=soll if soll is not None else ZERO)
        if in_full:
            credited_in_full.add(owner_id)
        keyed = sorted(keyed_by_owner.get(owner_id, []), key=lambda item: item[0])
        pins, marks = _pins(placement, [entry for _, entry in keyed], by_id, take_backs)
        pinned |= marks
        if block_inputs is not None:
            movement_pins.update(pins)
        # Only the assigned-month transition needs the old split to reproduce its payer roster.
        if block_inputs is not None and previous is None:
            mine = [entry for _, entry in keyed]
        else:
            mine = _with_split(keyed, pins, marks, soll, in_full, planned.get(owner_id, ZERO), lam, by_id)
        mine = [replace(e, credited_by=placement.credited_by(unit), charged_by=placement.charged_by(unit))
                if e.role == TAKEN_BACK and e.movement_id in pins and (unit := placement.unit_of(by_id[e.movement_id])) else e
                for e in mine]
        mine = [replace(e, closed_by=root.id) if e.role in (CARRIED, KEPT) and e.cash != 0
                and _lies_outside(by_id[e.movement_id], start, end)
                and (root := placement.late_root(by_id[e.movement_id])) is not None else e for e in mine]
        entries.extend(mine)
        if previous is None:
            settles = any(entry.role != NETTED for entry in mine)
        else:
            # After a year counted by the assigned month a payer whose payments net to nothing has nothing to settle; a
            # payer credited in full whom that year's reading names (#917) is named all the same, with 0,00 where the
            # cover credited nothing of it.
            nets = _sum_by_type(mine)
            settles = (any(nets.get(t, ZERO) != 0 for t in TYPES) or sum((e.paid for e in mine), ZERO) != 0
                       or sum((e.levy for e in mine), ZERO) != 0 or (in_full and owner_id in legacy.payers))
        if settles:
            payers.add(owner_id)
    facts, reserve_cash, reserve_blocks = {}, {}, {}
    if block_inputs is not None:
        entries, facts, reserve_cash, reserve_blocks = _block_entries(
            placement, block_inputs, entries, movement_pins, pinned, lam, listed)
        credited_in_full = {b for b, f in facts.items() if f.in_full}
    placement.unread_listings(entries, pinned)
    counted = placement.counted_ids | {e.movement_id for e in entries if e.movement_id is not None}
    looked_at = counted | {by_id[m].reverses_id for m in counted if by_id[m].reverses_id in by_id}
    holders = {m: tuple(found) for m in looked_at if (found := placement.older_holders(by_id[m]))}
    return PaymentRecord(tuple(entries), frozenset(payers), frozenset(pinned), tuple(placement.counters(entries, pinned)),
                         tuple(placement.kept()), holders, frozenset(credited_in_full), frozenset(counted), reserve_cash, facts,
                         reserve_blocks)


def _lies_outside(movement, start: date, end: date) -> bool:
    """The value date of the movement is not in [start, end]: the payment was placed here by the late step, not received here. A `kept`
    entry (below) loses `carried` to the role of its pair but not this fact (`_roles`)."""
    return not start <= movement.value_date <= end


def _pins(placement: Placement, entries: list[RecordEntry], by_id, take_backs) -> tuple[dict, set]:
    """(the parts that the other standing statements hold of the unit of each pinned entry of one owner, per movement; the
    movements that count as pinned). A pin is None where an older statement cannot be read and this statement counts the credit
    of the unit by its own rule (*deferred*, a `kept` payment or a `netted` pair): the entry is then no pinned one. A take-back
    never defers (`Placement.pin`).

    A `kept` or `taken_back` entry takes the parts of its unit, and a pair this statement holds both halves of (a `netted` pair,
    or a payment it holds in part whose Storno takes all of it back, the rest being another statement's) is pinned as a pair:
    its Storno takes them for a share, its payment only counts as pinned (what a Hausgeld or levy Storno takes is its own cash,
    which is what keeps the pair at nothing over the statements). Each value is (parts, whether it takes for every type)."""
    pins: dict = {}
    marks: set = set()
    here = {e.movement_id for e in entries}
    for entry in entries:
        if entry.movement_id is None:
            continue
        movement = by_id[entry.movement_id]
        if entry.movement_id in take_backs:
            pins[entry.movement_id] = (take_backs[entry.movement_id], True)
            marks.add(entry.movement_id)
            continue
        if entry.role == NETTED:
            if movement.reverses_id is not None:
                continue                # the Storno of a netted pair is pinned with its payment
        elif movement.reverses_id is None and movement.reversed_by_id in here:
            continue                    # a payment whose Storno is here is pinned with it
        elif entry.role == TAKEN_BACK and movement.reverses_id in here:
            pass
        else:
            if entry.role in (KEPT, TAKEN_BACK):
                parts = placement.pin(entry.owner_profile_id, placement.unit_of(movement),
                                      storno=by_id.get(movement.reversed_by_id) if entry.role == KEPT else None,
                                      take_back=entry.role == TAKEN_BACK)
                if parts:
                    pins[entry.movement_id] = (parts, True)
                    marks.add(entry.movement_id)
            continue
        parts = placement.pin(entry.owner_profile_id, placement.unit_of(movement), take_back=entry.role == TAKEN_BACK)
        if parts:
            storno = movement.reversed_by_id if movement.reverses_id is None else movement.id
            pins[storno] = (parts, False)
            marks |= placement.unit_of(movement)
    return pins, marks


def _with_split(
    keyed, pins: dict, marks: set, soll: Decimal | None, in_full: bool, planned: Decimal, lam: Mapping, by_id, hs=None,
) -> list[RecordEntry]:
    """Fill in `paid`, `levy` and `out` of the entries of one owner (in order): Hausgeld and levy at their cash, the pinned
    entries at the negated parts of their unit, the shares that are not pinned by the split rule (`allocate_split`)."""
    entries = [entry for _, entry in keyed]
    paid: dict[int, Decimal] = {}
    levy: dict[int, Decimal] = {}
    out: dict[int, Decimal] = {}
    for i, entry in enumerate(entries):
        pin = pins.get(entry.movement_id)
        if pin is not None and (pin[1] or entry.type == RESERVE):
            paid[i], levy[i], out[i] = -pin[0][0], -pin[0][1], -pin[0][2]
        elif entry.type == HAUSGELD:
            paid[i] = entry.cash
        elif entry.type == LEVY:
            levy[i] = entry.cash
    hausgeld = sum((paid.get(i, ZERO) for i, e in enumerate(entries) if e.type == HAUSGELD or e.movement_id in marks), ZERO)
    if hs is None:
        exact = Fraction(0)
        for entry in entries:
            movement = by_id.get(entry.movement_id) if entry.type == HAUSGELD and entry.movement_id is not None else None
            if movement is not None and _signed(movement) != 0:
                exact += Fraction(lam.get(entry.movement_id, ZERO)) * Fraction(entry.cash) / Fraction(_signed(movement))
        hs = cents(exact)
    shares = [(i, e.cash) for i, e in enumerate(entries)
              if e.type == RESERVE and e.role != NETTED and e.movement_id not in marks]
    split = allocate_split(shares, hausgeld, soll, in_full, hs, planned)
    assert split is not None, "a correction of the reserve without a share to sit on"
    paid.update(split[0])
    out.update(split[1])
    return [replace(entry, paid=paid.get(i, ZERO), levy=levy.get(i, ZERO), out=out.get(i, ZERO)) for i, entry in enumerate(entries)]


def _roles(by_id, cash, held, placement, start: date, end: date) -> dict[uuid.UUID, str]:
    """The role of every movement the statement counts: where it lies, and how its pair stands among the statements.

    `kept` is a payment whose Storno another chain counts (a fact; no amount of that chain is read, so a correction does not
    wait for a statement whose figure it needs nothing of)."""
    roles: dict[uuid.UUID, str] = {}
    for movement_id in cash:
        movement = by_id[movement_id]
        if movement.reverses_id is not None:
            roles[movement_id] = TAKEN_BACK
        else:
            roles[movement_id] = RECEIVED if start <= movement.value_date <= end else CARRIED
    for movement_id in cash:
        movement = by_id[movement_id]
        if movement.reverses_id is None and movement.reversed_by_id in cash and held[movement_id] == 0 \
                and held[movement.reversed_by_id] == 0:
            roles[movement_id] = roles[movement.reversed_by_id] = NETTED
    for movement_id in cash:
        movement = by_id[movement_id]
        if movement.reverses_id is None and roles[movement_id] != NETTED and movement.reversed_by_id in by_id \
                and placement.counted_by_others(by_id[movement.reversed_by_id]):
            roles[movement_id] = KEPT
    return roles


def exactly_once(
    movements: Iterable, standing: Iterable[Statement], settled: Iterable[uuid.UUID] | None = None, holdings=None,
    reader: Placement | None = None, late_out=None,
) -> list[str]:
    """The invariant of the placement, over the standing statements of a reserve (a test aid, #1118, #1119).

    On every movement that an m4.19.0 statement counts: the standing statements hold its signed amount exactly once between
    them (their `cash` adds up to `s`), a reversed pair nets to nothing, and each record sums to the figures its statement
    froze (`paid` to `paid_advances`, `levy` to `levy_paid`). `settled` names the movements checked, those whose target
    statement already stands (a movement booked after the last finalization is held by none yet); None checks the movements
    that an m4.19.0 statement counts.
    `holdings(statement)` gives what a statement holds per movement (default: its frozen record; an older statement has
    none and is read by `Placement.holdings`). With a `reader` (a `Placement` over the same movements and statements) the parts
    half is checked as well: a reversed pair nets to nothing in `paid`, `levy` and `out` (an older statement read as
    `Placement.unit_parts` does, its anchored late rows included), the pair that only older statements hold and one of them
    took back in cash only is taken back once the period it belongs to stands (`missed take-back`), a pair whose parts cannot
    be read is a deferred one that no statement of the new engine finalized after it has overtaken unless that statement
    replaced one of an older engine (R4 lets only such a correction through while a pair is open), what a statement deferred
    when it was finalized is a credit and never a take-back, and an unreversed share holds a `paid` of at most its amount and
    the sign of it; every statement of the new engine passes `oracle`. `late_out(owner, unit)` gives what
    the anchored late split rows of the older ledgers add to the `out` of a unit, written out again by the caller (None where a
    row names several units); without it the placement's own reading is used. Returns the violations as text, empty where there
    is none. Nothing in the application calls it.
    """
    held = holdings or (lambda x: x.cash_of)
    standing = list(standing)
    every = [m for m in movements if m.status == "booked"]
    movements = [m for m in every if m.payment_type in TYPES and m.owner_profile_id is not None]
    by_id = {m.id: m for m in movements}
    touched = {e.movement_id for x in standing if x.placed for e in x.entries or () if e.movement_id is not None}
    checked = touched if settled is None else set(settled) & {m.id for m in movements}
    total = {m.id: sum((held(x).get(m.id, ZERO) for x in standing), ZERO) for m in movements}
    violations = []
    for movement_id in sorted(checked, key=str):
        movement = by_id.get(movement_id)
        if movement is not None and total[movement_id] != _signed(movement):
            violations.append(f"movement {movement_id} is held {total[movement_id]} by the standing statements, not {_signed(movement)}")
    for storno in movements:
        if storno.reverses_id in by_id and {storno.id, storno.reverses_id} <= checked \
                and total[storno.id] + total[storno.reverses_id] != 0:
            violations.append(f"pair {storno.reverses_id} / {storno.id} does not net to nothing: "
                              f"{total[storno.reverses_id]} + {total[storno.id]}")
    for x in standing:
        if x.entries is None:
            continue
        for part, frozen, name in (("paid", x.paid, "paid_advances"), ("levy", x.levy_paid or {}, "levy_paid")):
            if frozen is None:
                continue
            sums = _sum_by_owner(x.entries, part)
            for owner in set(sums) | set(frozen):
                if sums.get(owner, ZERO) != frozen.get(owner, ZERO) and (sums.get(owner, ZERO) or frozen.get(owner)):
                    violations.append(f"statement {x.period_start} to {x.period_end}: {name} of {owner} is "
                                      f"{frozen.get(owner, ZERO)}, its record sums to {sums.get(owner, ZERO)}")
    if any(x.blocked for x in standing):
        violations += _block_violations(by_id, standing, checked, held, reader)
    if reader is not None:
        violations += _parts_violations(movements, standing, checked, held, reader, late_out)
        violations += _ledger_violations(every, standing, checked, reader)
    return violations


def _ledger_violations(movements, standing, checked, reader: Placement) -> list[str]:
    """The ledger half of `exactly_once` (#1120): on every movement that a statement of the new engine counts, holds or lists in
    its ledger, the standing ledgers list its reserve cash `λ` once between them (a withdrawal its amount, a share its amount, a
    Hausgeld payment its reserve part, a Sonderzahlung nothing, a Storno the negated `λ` of its payment); per owner what the
    ledgers of the new engine took out of the reserve for his shares (the split rows and the rows of pinned entries; not the
    counter-entries and the kept rows) is the `out` of his entries there."""
    violations = []
    placed = [x for x in standing if x.placed and x.ledger is not None]
    by_id = {m.id: m for m in movements}
    listed = {m for x in placed for m, amount in x.ledger.cash.items() if amount}
    if any(x.placed and x.ledger is None for x in standing):
        # a statement of the new engine without its ledger (a test of the record alone): only what a ledger touched is checked
        checked = {e.movement_id for x in placed for e in x.entries or ()} & set(checked)

    def lam(movement) -> Decimal:
        if movement.payment_type == HAUSGELD:
            return reader.lam_of(movement.id) or ZERO
        return ZERO if movement.payment_type == LEVY else _signed(movement)

    for movement_id in sorted((set(checked) | listed) & set(by_id), key=str):
        total = sum((x.ledger.cash.get(movement_id, ZERO) for x in standing if x.ledger is not None), ZERO)
        if total != lam(by_id[movement_id]):
            violations.append(f"movement {movement_id} is listed {total} by the standing ledgers, not its reserve cash "
                              f"{lam(by_id[movement_id])}")
    booked: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    outs: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for x in placed:
        if x.blocked:
            for b, taken in x.ledger.block_split.items():
                booked[b] += taken
            for (_, b), taken in x.ledger.block_pinned.items():
                booked[b] += taken
            for entry in x.entries or ():
                outs[entry.block] += entry.out or ZERO
            continue
        for owner, taken in x.ledger.split.items():
            booked[owner] += taken
        for movement_id, taken in x.ledger.pinned.items():
            if movement_id in by_id:
                booked[by_id[movement_id].owner_profile_id] += taken
        for entry in x.entries or ():
            outs[entry.owner_profile_id] += entry.out or ZERO
    for owner in sorted(set(booked) | set(outs), key=str):
        if booked[owner] != outs[owner]:
            violations.append(f"owner {owner}: the ledgers of the new engine took {booked[owner]} out of the reserve, the entries "
                              f"say {outs[owner]}")
    return violations


def _parts_violations(movements, standing, checked, held, reader: Placement, late_out=None) -> list[str]:
    """The parts half of `exactly_once` (#1119)."""
    from app.engine.payment_placement import Unknown

    violations = []
    by_id = {m.id: m for m in movements}
    deferred = {x.id: reader.deferred_of(x) for x in standing if x.placed}
    for payment in movements:
        if payment.reverses_id is not None:
            continue
        owner = payment.owner_profile_id
        if payment.reversed_by_id is None:
            if payment.payment_type != RESERVE or payment.id not in checked:
                continue
            try:
                paid, _, _ = reader.unit_parts(owner, frozenset({payment.id}), standing, rows=False)
            except Unknown:
                violations.append(f"share {payment.id}: its parts cannot be read")
                continue
            amount = _signed(payment)
            if not min(ZERO, amount) <= paid <= max(ZERO, amount):
                violations.append(f"share {payment.id}: paid {paid} is outside [0, {amount}]")
            continue
        storno = by_id.get(payment.reversed_by_id)
        if storno is None:
            continue
        unit = frozenset({payment.id, storno.id})
        total = sum((held(x).get(payment.id, ZERO) + held(x).get(storno.id, ZERO) for x in standing), ZERO)
        if total != 0:
            continue
        try:
            paid, levy, out = reader.unit_parts(owner, unit, standing, rows=late_out is None)
            parts = (paid, levy, out)
            if late_out is not None:
                late = late_out(owner, unit)
                parts = (paid, levy, out + late) if late is not None else None
        except Unknown:
            parts = None
        if payment.id in checked or storno.id in checked:
            if parts is None:
                holders = [x for x in standing if x.placed and deferred[x.id] & unit]
                if not holders:
                    violations.append(f"pair {payment.id} / {storno.id}: its parts cannot be read and no statement defers it")
                else:
                    first = min(holders, key=lambda x: x.finalized_at)
                    over = [x for x in standing if x.placed and x.finalized_at > first.finalized_at
                            and not _replaced_an_older_one(reader, x)]
                    if over:
                        violations.append(f"pair {payment.id} / {storno.id}: deferred by {first.period_start.year} while "
                                          f"{over[0].period_start.year}, a later statement of the new engine that replaced none of "
                                          "an older engine, stands")
            elif any(parts):
                violations.append(f"pair {payment.id} / {storno.id} does not net in its parts: paid {parts[0]}, levy {parts[1]}, "
                                  f"out {parts[2]}")
            continue
        holders = [x for x in standing if held(x).get(payment.id, ZERO) or held(x).get(storno.id, ZERO)]
        if len(holders) == 1 and held(holders[0]).get(payment.id, ZERO) and held(holders[0]).get(storno.id, ZERO):
            continue            # netted inside one statement: nothing was credited
        later = reader.standing(reader._t2(storno))
        if holders and later is not None and later.placed and (parts is None or parts[0] or parts[1]):
            violations.append(f"pair {payment.id} / {storno.id} is held by older statements only and not taken back by "
                              f"{later.period_start.year}: {parts}")
    for x in standing:
        if x.placed and x.entries is not None:
            roles = {e.movement_id: e.role for e in x.entries}
            violations += [f"statement {x.period_start.year}: the take-back {m} is deferred (only a credit counts by its own rule)"
                           for m in sorted(_then(reader, x).deferred_of(x), key=str) if roles.get(m) == TAKEN_BACK]
            violations += oracle(x, reader)
    return violations


def _then(reader: Placement, statement: Statement) -> Placement:
    """The reader as it stood when the statement was finalized: what it pinned and deferred is what it could read then (a
    later correction of another year can make a pinned part unreadable for a recomputation, or a deferred one readable)."""
    return Placement(rows_as_of(reader.rows.values(), statement.finalized_at),
                     [x for x in reader.all_statements() if x.finalized_at <= statement.finalized_at], statement.period, None,
                     reproduce=reader._reproduce, unreproduced=reader._unreproduced, lam=reader._lam)


def _replaced_an_older_one(reader: Placement, statement: Statement) -> bool:
    """The statement replaced a standing statement of an older engine when it was finalized: the only finalization R4 lets
    through while a pair is deferred (written out again from the rule, not read from `Placement.pending`)."""
    before = reader.standing(statement.period, at=statement.finalized_at)
    return before is not None and not before.placed


def oracle(statement: Statement, reader: Placement) -> list[str]:
    """What the split of an m4.19.0 statement is, recomputed from its record alone and written out again (a test aid, #1119).

    Per owner: `base` is the cash of the Hausgeld that no pin took the place of plus the `paid` of the pinned entries, `R` the
    cash of the shares that are not pinned (netted pairs apart; a `kept` entry whose pin was deferred is a share like any
    other, `Placement.pins_of` over what stood when the statement was finalized: a deferral is what the statement could not
    read then, which the later correction of the year it named makes readable), `Soll` what the statement froze, `hs` the
    reserve part of the Hausgeld entries rounded once. Their `paid` adds up to `min(max(R, 0), max(Soll - base, 0))` and their `out` to the correction of that cover
    (`max(0, cover + hs - planned)` where there is one); a payer credited in full has `paid = out = R`; no Soll: nothing.
    """
    found = []
    by_owner: dict = defaultdict(list)
    for entry in statement.entries or ():
        by_owner[entry.block or entry.owner_profile_id].append(entry)
    pinned = _then(reader, statement).pins_of(statement)[0]
    for owner, mine in by_owner.items():
        shares = [e for e in mine if e.type == RESERVE and e.role != NETTED and e.movement_id not in pinned]
        base = sum((e.cash for e in mine if e.type == HAUSGELD and e.movement_id not in pinned), ZERO) + sum(
            (e.paid for e in mine if e.movement_id in pinned), ZERO)
        reserve = sum((e.cash for e in shares), ZERO)
        if statement.blocked:
            facts = statement.blocks[owner]
            soll, planned, hs, full = facts.plan_soll, facts.planned_reserve, facts.hausgeld_share, facts.in_full
        else:
            soll = statement.plan_soll.get(owner) if statement.plan_soll else None
            exact = Fraction(0)
            for e in mine:
                row = reader.rows.get(e.movement_id) if e.type == HAUSGELD and e.movement_id is not None else None
                if row is not None:
                    exact += Fraction(reader.lam_of(e.movement_id)) * Fraction(e.cash) / Fraction(_signed(row))
            hs = cents(exact)
            planned = ZERO if statement.ledger is None else statement.ledger.planned.get(owner, ZERO)
            full = reader._in_full(statement, owner)
        if full:
            paid_expected = out_expected = reserve
        elif soll is None:
            paid_expected = out_expected = ZERO
        else:
            cover = min(max(reserve, ZERO), max(soll - base, ZERO))
            paid_expected = cover
            out_expected = ZERO if cover <= 0 else max(ZERO, cover + hs - planned)
        paid_got = sum((e.paid for e in shares), ZERO)
        out_got = sum((e.out for e in shares), ZERO)
        year = statement.period_start.year
        if statement.ledger is not None:
            # the ledger books that `out` as the owner's own split row, and each pinned entry's `out` as a row of its own (#1120)
            splits = statement.ledger.block_split if statement.blocked else statement.ledger.split
            split = splits.get(owner, ZERO)
            if split != out_expected:
                found.append(f"statement {year} owner {owner}: the split row takes {split} out of the reserve, the split rule "
                             f"gives {out_expected}")
            for e in mine:
                taken = (statement.ledger.block_pinned.get((e.movement_id, owner), ZERO) if statement.blocked
                         else statement.ledger.pinned.get(e.movement_id, ZERO))
                if e.movement_id in pinned and taken != e.out:
                    found.append(f"statement {year} owner {owner}: the row of the pinned entry {e.movement_id} takes "
                                 f"{taken} out of the reserve, its out is {e.out}")
        if paid_got != paid_expected:
            found.append(f"statement {year} owner {owner}: the shares are paid {paid_got}, the split rule gives {paid_expected}")
        if out_got != out_expected:
            found.append(f"statement {year} owner {owner}: the shares leave {out_got} of the reserve, the split rule gives {out_expected}")
        for e in shares:
            if e.cash > 0 and not ZERO <= e.paid <= e.cash:
                found.append(f"statement {year} owner {owner}: share {e.movement_id} paid {e.paid} is outside [0, {e.cash}]")
    return found


def _decisions(statements, rows):
    """First freeze of either half, in payment orientation. Superseded members still decide."""
    decisions = {}
    for x in sorted(statements, key=lambda x: (x.finalized_at, str(x.id))):
        if not x.blocked:
            continue
        grouped = defaultdict(dict)
        for e in x.entries or ():
            if e.movement_id in rows:
                grouped[e.movement_id][e.block] = e
        for mid, entries in grouped.items():
            original = rows[mid].reverses_id
            sign = -1 if original else 1
            decisions.setdefault(original or mid, (
                {b: sign * e.credit for b, e in entries.items()},
                {b: sign * e.reserve for b, e in entries.items() if e.reserve is not None}))
    return decisions


def _block_entries(placement, inputs, movements, pins, marks, lam, listed=frozenset()):
    """Keep movement placement and pin readability, then settle the independent block pools."""
    rows = placement.rows
    history = defaultdict(list)
    for h in inputs.history:
        history[h.unit_id].append(h)
    days = {u: claim_days(history[u], inputs.claims.get(u, ())) for u in inputs.scope_units}
    months, planned = {}, defaultdict(Decimal)
    soll = block_soll(inputs.history, inputs.soll, months=months)
    for row in inputs.planned:
        u, day, amount = row.unit_id, row.day, row.amount
        month = day.year, day.month
        if u not in inputs.scope_units or not (inputs.start.year, inputs.start.month) <= month <= (inputs.end.year, inputs.end.month):
            raise UnitOwnersUnknown(u, day)
        b = months.get((u, *month))
        if b is None:
            due = row.due or day
            b = block_of(history[u], u, due)
            if b is None:
                raise UnitOwnersUnknown(u, due)
        planned[b] += amount

    others = placement.others()
    older_statements = [x for x in others if not x.blocked]
    decisions = _decisions(placement.all_statements(), rows)
    frozen = defaultdict(lambda: defaultdict(Decimal))
    for x in others:
        if x.blocked:
            for (mid, b), part in placement.held_block_parts(x).items():
                frozen[mid][b] += part.cash
    # The ledger also lists late cash after an asset report and cash listed by its
    # own chain, even when the payment record has no entry for the movement.
    # Sum unrounded unit parts once, preserving finalized totals and assignments.
    exact_cash = defaultdict(list)
    for (pid, _), part in inputs.reserve_parts.items():
        if part is not None:
            exact_cash[pid].append(part)
    reserve_cash = dict(lam)
    for pid, row in rows.items():
        if row.payment_type != HAUSGELD or row.reverses_id is not None:
            continue
        if pid in decisions:
            _, reserves = decisions[pid]
            reserve_cash[pid] = sum(reserves.values(), ZERO) if reserves else None
        elif pid not in reserve_cash:
            reserve_cash[pid] = money(sum(exact_cash[pid], ZERO)) if exact_cash[pid] else None
        if row.reversed_by_id is not None:
            amount = reserve_cash[pid]
            reserve_cash[row.reversed_by_id] = -amount if amount is not None else None
    own, pools, block_pins = {}, defaultdict(list), defaultdict(dict)
    has_cash = {e.movement_id for e in movements if e.cash}

    def decide(pid):
        if pid not in decisions:
            credits = defaultdict(Decimal)
            for part in inputs.parts.get(pid, ()):
                u = part.unit_id
                if u not in inputs.scope_units:
                    raise PaymentUnitUnknown(pid)
                b = credit_block(history[u], u, days[u], part.key, part.due, part.payer, part.value_date, part.group_day)
                if b is None:
                    raise PaymentUnitUnknown(pid)
                credits[b] += part.amount
            credits = {b: v for b, v in credits.items() if v}
            if not credits or sum(credits.values(), ZERO) != _signed(rows[pid]):
                raise PaymentUnitUnknown(pid)
            reserves = {}
            if rows[pid].payment_type == HAUSGELD:
                parts = {b.unit_id: inputs.reserve_parts.get((pid, b.unit_id)) for b in credits}
                _, reserves = block_reserve(reserve_parts_by_block(parts, credits), reserve_cash.get(pid), credits)
            decisions[pid] = credits, reserves
        credits, reserves = decisions[pid]
        if any(b.unit_id not in inputs.scope_units for b in credits):
            raise PaymentUnitUnknown(pid)
        if rows[pid].payment_type == HAUSGELD:
            reserve_cash[pid] = sum(reserves.values(), ZERO) if reserves else None
            if (q := rows[pid].reversed_by_id) is not None:
                reserve_cash[q] = -reserve_cash[pid] if reserves else None
        return credits, reserves

    def held(mid, credits):
        older = placement.held_by_others(rows[mid], older_statements)
        return {b: value + frozen[mid][b] for b, value in spread(older, credits).items()}

    def remainder(mid, pid, credits, expected):
        held_cash = held(mid, credits)
        if pid == mid:
            own[pid] = cash = {b: v - held_cash[b] for b, v in credits.items()}
        else:
            cash = {b: -v - own.get(pid, {}).get(b, ZERO) - held_cash[b] for b, v in held(pid, credits).items()}
        sign = 1 if pid == mid else -1
        if sum(cash.values(), ZERO) != expected or any(
                amount * sign * credits[b] < 0 or abs(amount) > abs(credits[b]) for b, amount in cash.items()):
            block_holders = [x for x in others if x.blocked and (mid in x.cash_of or pid in x.cash_of)]
            holder = (max(block_holders, key=lambda x: (x.finalized_at, str(x.id))) if block_holders
                      else placement._holder(rows[mid], others))
            raise RecordRefusal(R6, holder, owner_id=rows[mid].owner_profile_id, reason=REMAINDER,
                                field="levy_paid" if rows[mid].payment_type == LEVY else "paid_advances")
        return cash

    # A zero movement remainder can hide two contradictory block remainders.
    for mid in sorted(placement.counted_ids - {e.movement_id for e in movements}, key=str):
        pid = rows[mid].reverses_id or mid
        if pid in decisions and (mid in frozen or pid in frozen) and pid not in has_cash:
            remainder(mid, pid, decide(pid)[0], ZERO)

    # Payments precede their Storno even when the display order is different.
    for e in sorted(movements, key=lambda e: bool(e.movement_id and rows[e.movement_id].reverses_id)):
        mid = e.movement_id
        if mid is None:
            scoped = [h for h in inputs.history if h.unit_id in inputs.scope_units]
            units = _held_around(scoped, e.owner_profile_id, inputs.start)
            if not units:
                raise PaymentUnitUnknown(None, owner_id=e.owner_profile_id)
            u = min(units, key=str)
            b = credit_block(history[u], u, days[u], (None, None, e.type), None, e.owner_profile_id, inputs.start)
            if b is None:
                raise PaymentUnitUnknown(None, owner_id=e.owner_profile_id)
            pools[b].append(((_TYPE_ORDER[e.type], 1), replace(e, unit_id=u, since=b.since)))
            continue
        movement = rows[mid]
        pid = movement.reverses_id or mid
        credits, reserves = decide(pid)
        sign = 1 if pid == mid else -1
        cash = remainder(mid, pid, credits, e.cash)
        if mid in pins:
            parts, all_types = pins[mid]
            for b, values in placement.split_parts(placement.unit_of(movement), others, credits, parts).items():
                block_pins[b][mid] = values, all_types
        key = (_TYPE_ORDER[e.type], 0, *_key(rows[pid]), pid != mid)
        for b, amount in cash.items():
            credit = sign * credits[b]
            pools[b].append((key, replace(e, cash=amount, unit_id=b.unit_id, since=b.since, credit=credit,
                                          reserve=sign * reserves[b] if b in reserves else None)))

    weighed = placement.counted_ids | {e.movement_id for e in movements if e.movement_id is not None} | listed
    for mid in sorted(weighed, key=str):
        row = rows.get(mid)
        if row is None or not inputs.start <= row.value_date <= inputs.end:
            continue
        pid = row.reverses_id or mid
        if rows[pid].payment_type == RESERVE or (rows[pid].payment_type == HAUSGELD and reserve_cash.get(pid)):
            decide(pid)
    reserve_blocks = {}
    for pid, (credits, reserves) in decisions.items():
        if pid not in rows:
            continue
        weights = reserves if rows[pid].payment_type == HAUSGELD else credits if rows[pid].payment_type == RESERVE else None
        if weights:
            reserve_blocks[pid] = dict(weights)
            if (q := rows[pid].reversed_by_id) is not None:
                reserve_blocks[q] = {b: -v for b, v in weights.items()}

    entries, facts = [], {}
    for b, keyed in sorted(pools.items()):
        keyed.sort(key=lambda pair: pair[0])
        holds = b.since <= inputs.end and block_of(history[b.unit_id], b.unit_id, max(inputs.start, b.since)) == b
        full = reserve_credited_in_full(holds_unit=holds, ever_owned=True, plan_soll=soll[b])
        hs = cents(sum((Fraction(e.reserve) * Fraction(e.cash) / Fraction(e.credit)
                        for _, e in keyed if e.reserve), Fraction()))
        split = _with_split(keyed, block_pins[b], marks, soll[b], full, planned[b], lam, rows, hs)
        ordered = sorted(zip(keyed, split, strict=True), key=lambda pair: (str(pair[1].owner_profile_id), pair[0][0]))
        kept = [e for _, e in ordered if e.cash or e.paid or e.levy or e.out or e.movement_id in has_cash]
        if kept:
            facts[b] = BlockFacts(soll[b], planned[b], hs, full)
            entries.extend(kept)
    entries.sort(key=lambda e: e.role == ROUNDING)
    return entries, facts, reserve_cash, reserve_blocks


def _block_violations(rows, standing, checked, held, reader):
    """Check decisions across all members and balances only across standing statements."""
    from app.engine.payment_placement import Unknown

    members = reader.all_statements() if reader else standing
    decisions = _decisions(members, rows)
    found = []
    for x in members:
        if not x.blocked:
            continue
        for e in x.entries or ():
            if e.movement_id not in rows:
                continue
            m = rows[e.movement_id]
            credits, reserves = decisions[m.reverses_id or m.id]
            sign = -1 if m.reverses_id else 1
            if (credits.get(e.block) != sign * e.credit or
                    reserves.get(e.block) != (sign * e.reserve if e.reserve is not None else None)):
                found.append(f"movement {m.id} changed its frozen decision on {e.block}")

    older = [x for x in standing if not x.blocked]
    entries = defaultdict(list)
    for x in standing:
        if x.blocked:
            for e in x.entries or ():
                entries[e.movement_id].append(e)
    for pid, (credits, _) in decisions.items():
        payment = rows[pid]
        if sum(credits.values(), ZERO) != _signed(payment):
            found.append(f"movement {pid} has an incomplete block decision")
        unit = {pid, payment.reversed_by_id} & rows.keys()
        if not unit & checked:
            continue
        balances = defaultdict(Decimal)
        for mid in unit:
            cash = spread(sum((held(x).get(mid, ZERO) for x in older), ZERO), credits)
            for e in entries[mid]:
                cash[e.block] = cash.get(e.block, ZERO) + e.cash
            for b, value in cash.items():
                balances[b] += value
                if mid in checked and value != (1 if mid == pid else -1) * credits.get(b, ZERO):
                    found.append(f"movement {mid} held {value} on {b}, inconsistent with its credit")
        if len(unit) == 2 and sum(balances.values(), ZERO) == 0:
            if any(balances.values()):
                found.append(f"pair {pid} does not net in cash per block")
            if reader is not None:
                try:
                    parts = reader.block_parts(payment.owner_profile_id, unit, standing, credits)
                except Unknown:
                    continue  # The movement check verifies deferral.
                for b, amounts in parts.items():
                    if any(amounts):
                        found.append(f"pair {pid} does not net on {b}: {amounts}")
    return found
