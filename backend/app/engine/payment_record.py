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
(below). The parts of an entry (`_with_parts`) are those of m4.18.0 until the parts are frozen per entry (#1119).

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
into the paid levies (`levy_paid`); the rest of a reserve share is its reserve part. An entry whose cash is zero is not
stored, and an owner without movements has no entry. Rows are objects with the attributes of a payment (`id`,
`owner_profile_id`, `payment_type`, `direction`, `amount`, `period_year`, `period_month`, `value_date`, `status`,
`booked_at`, `reversed_by_id`, `reverses_id`); the repository loads them for the whole property in one read.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from app.engine.payment_placement import Placement, Statement, signed as _signed
from app.engine.payment_transition import (
    HAUSGELD, LEVY, RESERVE, TYPES, carried, credited_before, credited_by_assigned_month, held_at, received_before,
    unseen, withdrawn,
)
from app.engine.reserve_ledger import covered_reserve, reserve_credited_in_full

RECEIVED, CARRIED, TAKEN_BACK, KEPT, NETTED, ROUNDING = "received", "carried", "taken_back", "kept", "netted", "rounding"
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


@dataclass(frozen=True)
class PaymentRecord:
    """The entries in a fixed order (owner, type, value date, booking time, id; rounding last) and who paid.

    `payers` are the owners a statement names because of their payments (the roster of a statement).
    """

    entries: tuple[RecordEntry, ...] = ()
    payers: frozenset[uuid.UUID] = frozenset()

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
    } for e in entries]


def _sum_by_owner(entries: Iterable[RecordEntry], part: str) -> dict[uuid.UUID, Decimal]:
    totals: dict[uuid.UUID, Decimal] = {}
    for entry in entries:
        totals[entry.owner_profile_id] = totals.get(entry.owner_profile_id, ZERO) + getattr(entry, part)
    return {owner: total.quantize(_CENT) for owner, total in totals.items()}


def _key(payment) -> tuple:
    """The order of movements: value date, booking time (unknown first), id. A Storno follows its payment."""
    booked = payment.booked_at
    return payment.value_date, booked is not None, booked.timestamp() if booked is not None else 0.0, str(payment.id)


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
    """Fill in `paid` and `levy`: Hausgeld and levy at cash, the cover of the reserve shares as the module says."""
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
            result.append(replace(entry, paid=entry.cash))
        elif entry.type == LEVY:
            result.append(replace(entry, levy=entry.cash))
        else:
            result.append(replace(entry, paid=paid_of_share.get(i, ZERO)))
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
    unit_owners: Mapping[uuid.UUID, bool] | None = None,
) -> PaymentRecord:
    """The record of the statement of [start, end] over the booked owner payments of its property (#1118).

    `statements` are the finalized WEG statements of the reserve, every member of every chain, and `chain` the root of the
    chain this statement belongs to (None for a first statement of its period): the placement counts a movement here when
    this period is its target or this chain keeps it, and takes from its cash what the standing statements of the other
    chains hold (`app.engine.payment_placement`). It refuses (`RecordRefusal`) where an older statement it must read an
    amount of does not reproduce its frozen figures.

    `previous` is the finalized statement that closes the day before if it counted by the assigned month (#907), else None:
    the cent a month cut by the year end leaves in the arithmetic of that year is one `rounding` entry per owner and type,
    and a payer whose payments it credited is named by the net of his entries. `plan_soll` is the dated Hausgeld Soll per
    owner that caps the cover of a reserve share (an owner without one: none), `unit_owners` the owners of a unit of the
    scope at any time, mapped to whether they hold one in the period: with them `reserve_credited_in_full` decides who is
    credited in full (#917).
    """
    plan_soll = plan_soll or {}
    unit_owners = unit_owners or {}
    rows = [p for p in payments if p.owner_profile_id is not None and p.status == "booked" and p.payment_type in TYPES]
    placement = Placement(rows, statements, (start, end), chain, reproduce=reproduce_record, unreproduced=unreproduced_fields)
    cash, held = placement.cash()
    by_id = {p.id: p for p in rows}
    roles = _roles(by_id, cash, held, placement, start, end)
    legacy = None if previous is None else reproduce_record(
        rows, start, end, previous=previous, plan_soll=plan_soll, unit_owners=unit_owners)

    keyed_by_owner: dict[uuid.UUID, list[tuple[tuple, RecordEntry]]] = defaultdict(list)
    for movement_id, amount in cash.items():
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
    for owner_id in sorted(set(keyed_by_owner) | (legacy.payers if legacy is not None else set()), key=str):
        soll = plan_soll.get(owner_id)
        in_full = reserve_credited_in_full(
            holds_unit=unit_owners.get(owner_id, False), ever_owned=owner_id in unit_owners,
            plan_soll=soll if soll is not None else ZERO)
        keyed = sorted(keyed_by_owner.get(owner_id, []), key=lambda item: item[0])
        mine = _with_parts(keyed, soll, in_full)
        if in_full and legacy is not None:
            # What a statement after a year counted by the assigned month takes back of a reserve share of a payer credited
            # in full is what the cover of that year credited of it, not the share (until the parts are frozen per entry).
            credited = {e.movement_id: e.paid for e in legacy.entries if e.owner_profile_id == owner_id and e.role == TAKEN_BACK}
            mine = [replace(e, paid=credited.get(e.movement_id, ZERO))
                    if e.type == RESERVE and e.role == TAKEN_BACK and by_id[e.movement_id].reverses_id not in cash else e
                    for e in mine]
        entries.extend(mine)
        if previous is None:
            settles = any(entry.role != NETTED for entry in mine)
        else:
            # After a year counted by the assigned month a payer whose payments net to nothing has nothing to settle; a
            # payer credited in full whom that year's reading names (#917) is named all the same, with 0,00 where the
            # cover credited nothing of it.
            nets = _sum_by_type(mine)
            settles = any(nets.get(t, ZERO) != 0 for t in TYPES) or (in_full and owner_id in legacy.payers)
        if settles:
            payers.add(owner_id)
    return PaymentRecord(tuple(entries), frozenset(payers))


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
) -> list[str]:
    """The cash half of the invariant of the placement, over the standing statements of a reserve (a test aid, #1118).

    On every movement that an m4.19.0 statement counts: the standing statements hold its signed amount exactly once between
    them (their `cash` adds up to `s`), a reversed pair nets to nothing, and each record sums to the figures its statement
    froze (`paid` to `paid_advances`, `levy` to `levy_paid`). `settled` names the movements checked, those whose target
    statement already stands (a movement booked after the last finalization is held by none yet); None checks the movements
    that an m4.19.0 statement counts.
    `holdings(statement)` gives what a statement holds per movement (default: its frozen record; an older statement has
    none and is read by `Placement.holdings`). Returns the violations as text, empty where there is none. Nothing in the
    application calls it.
    """
    held = holdings or (lambda x: x.cash_of)
    standing = list(standing)
    movements = [m for m in movements if m.status == "booked" and m.payment_type in TYPES and m.owner_profile_id is not None]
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
    return violations
