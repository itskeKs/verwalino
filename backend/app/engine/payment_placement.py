"""Which statement counts a movement, and how much of it (#1118, ADR 0018).

A movement is a booked owner payment of the type Hausgeld, Rücklagenanteil or Sonderzahlung, or its Storno. Every
movement lands in exactly one period (its *target*) and the standing statements of the reserve hold its signed amount
exactly once between them. This module decides the two facts the payment record freezes per entry, with no database and no
clock of its own:

- *Facts*: which movements a finalized statement counts (`Placement.counts`), read from its engine's rule and its booking
  time, never from an amount: its frozen record from m4.18.0, the value date from m4.12.0 (a transition year after a year
  counted by the assigned month also what that year left out), the assigned month before.
- *Target*: a payment lands in the period of its value date; the Storno of a credited payment in the period of its Berlin
  booking day, else where the payment lands; a movement booked after the root of its period was finalized, or left to a
  later period by that root's engine, or counted by an assigned-month root without crediting its owner (his roster does not name
  him, #1164), in the first later period whose root counts it or that has no finalized statement.
- *Cash*: `s(m)` minus what the standing statements of the other chains of the reserve hold of it (the Storno takes back
  what they and this statement hold of its payment). A remainder outside `[0, s]` refuses.

Amounts of older statements are read only for a movement they count by facts and only where their frozen figures are
reproduced: m4.18.0 and later by their stored record, m4.4.0 to m4.17.x by the rule of their engine as `reproduce_record`
(the transition arithmetic of `payment_transition`) gives it, a statement before m4.4.0 by the assigned month where that
gives the typed-in figure. A movement a statement does not count is held at 0, never unknown.

- *Parts* (#1119): what a statement holds of a movement besides its cash, `paid`, `levy` and `out` (what leaves the reserve
  for a reserve share). An m4.19.0 record freezes them per entry; an older statement is read (`Placement.held_parts`) only
  for the owners whose split it booked (`Ledger.split`, its own period) equals what the split rule gives over its holdings and
  who hold no take-back of a share beside another share there (*readable*); an older take-back is read only beside an older
  credit, never as the figure of a credit of this engine (the parts of a pair are those of its credit). Its late split rows
  (`Ledger.late`) belong to the unit (a movement, or a payment with its Storno) whose movements its ledger listed late in the
  period they correct. The parts of the other statements of the reserve that a
  statement reads of a unit are its *pin* (`Placement.pin`): where an older one cannot be read, a correction of an older
  chain counts its half by its own rule (*deferred*) and, while anything is deferred, every statement but a correction of a
  year an older engine finalized refuses, naming the first by period of the older statements a deferred part cannot be read
  of (R4); anything else refuses naming the older year (R1).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace
from typing import NamedTuple
from zoneinfo import ZoneInfo

from app.engine.payment_blocks import BlockFacts, spread
from app.engine.unit_account import Block
from app.engine.payment_transition import (
    HAUSGELD, LEVY, RESERVE, _reaches_past, assigned_to_period, credited_by_assigned_month,
)
from app.engine.reserve_ledger import covered_reserve, reserve_contribution_correction, reserve_credited_in_full

BERLIN = ZoneInfo("Europe/Berlin")
ZERO = Decimal("0.00")

# The first engine that counts owner payments by value date (#904).
BY_VALUE_DATE_FROM = (4, 12, 0)
# The first engine whose paid Hausgeld is the booked payments by their assigned month with the covered-reserve rule:
# before it the paid figure could be typed in by hand (m4.3.0 took the booked payments, m4.4.0 added the cover).
BY_ASSIGNED_MONTH_FROM = (4, 4, 0)
# The first engine whose statement credits special levy payments (#405): an earlier statement had no levy block.
LEVY_PAYMENTS_FROM = (4, 10, 0)
# The first engine that freezes the payment record (#1062) and the first that places movements by it (#1118).
RECORD_FROM = (4, 18, 0)
PLACED_FROM = (4, 19, 0)
BLOCKS_FROM = (4, 20, 0)

R1, R6, R7 = "weg_older_statement_correction_required", "weg_previous_year_payments_mismatch", "weg_previous_year_payments_unknown"
LEVY_WITHOUT_BLOCK = "levy"
REMAINDER = "remainder"
# Why an older statement cannot be built on for the parts (R1, #1119): its reserve bookings split a payment otherwise than
# its payment overview, or one late booking holds several payments in one amount; and R4, a pair that a correction of an
# older chain holds by its own rule while an older statement's part of it cannot be read.
PARTS, ROW, PENDING = "parts", "row", "pending"
# Why the reserve ledger of the record cannot be built on an older ledger (#1120): R2, a movement listed twice or not at all, and
# R3, an opening that does not meet the closing of the year before.
LISTED, OPENING = "listed", "opening"
NETTED, KEPT, TAKEN_BACK = "netted", "kept", "taken_back"

Period = tuple[date, "date | None"]    # (start, end); the end is None for a period that no statement names


def engine_version(text: str | None) -> tuple[int, ...] | None:
    """The three components of "m<major>.<minor>.<patch>"; a missing or unparseable version is unknown."""
    try:
        parts = tuple(int(part) for part in (text or "").removeprefix("m").split("."))
    except ValueError:
        return None
    return parts + (0,) * (3 - len(parts))


def at_least(text: str | None, floor: tuple[int, ...]) -> bool:
    version = engine_version(text)
    if version is None:
        return False
    width = max(len(version), len(floor))
    return version + (0,) * (width - len(version)) >= floor + (0,) * (width - len(floor))


class RecordRefusal(Exception):
    """A statement cannot be placed on top of an older one; `statement` is the one to correct first.

    `code` is R6 (an amount of an m4.4.0 to m4.17.x statement that its engine's rule does not reproduce, or a remainder
    outside `[0, s]`, `reason` REMAINDER), R7 (the same before m4.4.0) or R1 (`reason`: a late Sonderzahlung of a year without
    levy block, parts that cannot be read, a late booking of several payments in one amount, or R4, a pair whose part of an
    older statement is still open). `field` (`paid_advances` or `levy_paid`) and `owner_id` say which frozen figure R6 and R7 found
    unreproduced.
    """

    def __init__(self, code: str, statement: "Statement", *, field: str | None = None, owner_id=None, reason: str | None = None):
        super().__init__(code)
        self.code, self.statement, self.field, self.owner_id, self.reason = code, statement, field, owner_id, reason


@dataclass(frozen=True, eq=False)
class Ledger:
    """What the reserve ledger of a finalized statement booked, as far as the parts of a record are concerned (#1119).

    `lam` is the reserve cash of each payment its ledger lists (`CONTRIBUTION` rows and the late `CONTRIBUTION` rows with a
    `payment_id`, signed), `planned` the planned reserve contribution per owner (its `PLANNED` rows), `split` what the split
    correction rows of its own period took out of the reserve per owner (positive; the #917 catch-up row included), `late` the
    split rows dated the end of an earlier period, (owner, that day, what the row took out of the reserve: negative for a row that
    puts something back) and `late_listed` the payments it listed as late cash (`LATE_CASH` rows of a Hausgeld payment or a
    share).

    What the ledger of the record reads besides (#1120, `app.engine.reserve_ledger.record_ledger`): `cash`, the reserve effect of
    its rows naming a movement (`payment_id`; a withdrawal row lowers the reserve), summed per movement, withdrawals included;
    `pinned`, what its rows of pinned entries took out of the reserve per movement (an m4.19.0 ledger); `countered`, the late
    rows its counter-entries counter, each (owner, the day of the row, the payment of its unit, the end of the period of the
    statement whose ledger holds the row); `kept`, the late rows of an
    older member that an m4.19.0 correction kept because another chain counters them, (owner, day, the payment of the unit,
    what the row took out); `opening` and `closing`, its balances.
    """

    lam: Mapping[uuid.UUID, Decimal] = field(default_factory=dict)
    planned: Mapping[uuid.UUID, Decimal] = field(default_factory=dict)
    split: Mapping[uuid.UUID, Decimal] = field(default_factory=dict)
    late: tuple[tuple[uuid.UUID, date, Decimal], ...] = ()
    late_listed: frozenset[uuid.UUID] = frozenset()
    cash: Mapping[uuid.UUID, Decimal] = field(default_factory=dict)
    pinned: Mapping[uuid.UUID, Decimal] = field(default_factory=dict)
    countered: frozenset[tuple[uuid.UUID, date, uuid.UUID, date]] = frozenset()
    kept: tuple[tuple[uuid.UUID, date, uuid.UUID, Decimal], ...] = ()
    opening: Decimal = ZERO
    closing: Decimal = ZERO
    block_split: Mapping[Block, Decimal] = field(default_factory=dict)
    block_pinned: Mapping[tuple[uuid.UUID, Block], Decimal] = field(default_factory=dict)


@dataclass(frozen=True, eq=False)
class Statement:
    """A finalized WEG statement as the placement reads it: when, by which engine, and what it froze.

    `paid` (the paid Hausgeld including the covered reserve share), `plan_soll` (the Soll the cover is capped by) and
    `levy_paid` are what its payload froze per owner: an owner missing from `paid` was not on the statement, and one
    missing from `plan_soll` or `levy_paid` had none; `paid` is None when the payload froze none (nothing to compare).
    `entries` is its frozen payment record (m4.18.0 and later), `transition` the period of the year before that counted by
    the assigned month when its payload holds `inputs.payment_transition` (#907), `chain` the id of the root of its chain
    (a statement and its corrections), `unit_owners` what `CoverageDeclarationRepository.unit_owners` says of its period
    (read for an engine that counted by value date before m4.19.0) and `ledger` what its reserve ledger booked (`Ledger`).
    Compared by identity.
    """

    period_start: date
    period_end: date
    finalized_at: datetime
    engine_version: str | None
    paid: dict[uuid.UUID, Decimal] | None = None
    plan_soll: dict[uuid.UUID, Decimal] | None = None
    levy_paid: dict[uuid.UUID, Decimal] | None = None
    id: uuid.UUID | None = None
    chain: uuid.UUID | None = None
    entries: tuple | None = None
    transition: tuple[date, date] | None = None
    unit_owners: Mapping[uuid.UUID, bool] | None = None
    ledger: Ledger | None = None
    blocks: Mapping[Block, BlockFacts] | None = None

    @property
    def blocked(self) -> bool:
        return at_least(self.engine_version, BLOCKS_FROM)

    cash_of: dict[uuid.UUID, Decimal] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self):
        cash: dict[uuid.UUID, Decimal] = {}
        for entry in self.entries or ():
            if self.blocked != (entry.unit_id is not None) or self.blocked != (entry.since is not None):
                raise ValueError("Payment record keys disagree with the engine version")
            if entry.movement_id is not None:
                cash[entry.movement_id] = cash.get(entry.movement_id, ZERO) + entry.cash
        object.__setattr__(self, "cash_of", cash)

    @property
    def period(self) -> Period:
        return self.period_start, self.period_end

    @property
    def version(self) -> tuple[int, ...]:
        """The engine as a tuple; an unknown version sorts before every real one (its facts are the oldest rule)."""
        return engine_version(self.engine_version) or (0, 0, 0)

    @property
    def placed(self) -> bool:
        """It is an m4.19.0 statement: it places by target and never drops a credit (a correction keeps its entries)."""
        return self.version >= PLACED_FROM

    @property
    def has_record(self) -> bool:
        return self.version >= RECORD_FROM

    def lists(self, owner_id: uuid.UUID) -> bool:
        """The statement had a figure for the owner, so it credited him payments; unknown counts as listed."""
        return self.paid is None or owner_id in self.paid

    def credits(self, owner_id: uuid.UUID) -> bool:
        """The statement credits the owner what it counts of his payments: one that counted by the assigned month credited only
        the owners its roster froze (`lists`) and closed the payment of any other without crediting it; a statement that
        counts by value date or holds a record names every payer."""
        return self.version >= BY_VALUE_DATE_FROM or self.lists(owner_id)

    def soll_of(self, owner_id: uuid.UUID) -> Decimal | None:
        """The Soll the statement froze for the owner, which capped the cover of his reserve shares; None: he had none."""
        return (self.plan_soll or {}).get(owner_id)

    @property
    def by_value_date(self) -> bool:
        """It counted owner payments by value date, as a new statement does: nothing to carry over."""
        return self.version >= BY_VALUE_DATE_FROM

    @property
    def by_assigned_month(self) -> bool:
        """It counted owner payments by their assigned month and its credited payments can be told."""
        return BY_ASSIGNED_MONTH_FROM <= self.version < BY_VALUE_DATE_FROM

    @property
    def credited_levy_payments(self) -> bool:
        """It had a levy block, so it credited the levy payments of its period by their assigned month."""
        return self.version >= LEVY_PAYMENTS_FROM


def signed(payment) -> Decimal:
    return payment.amount if payment.direction == "IN" else -payment.amount


def order_key(payment) -> tuple:
    """The order of movements: value date, booking time (unknown first), id. A Storno follows its payment."""
    booked = payment.booked_at
    return payment.value_date, booked is not None, booked.timestamp() if booked is not None else 0.0, str(payment.id)


def cents(value: Fraction) -> Decimal:
    """An exact amount rounded once to the cent, half away from zero."""
    scaled = value * 100
    quotient = (abs(scaled.numerator) * 2 + scaled.denominator) // (2 * scaled.denominator)
    return Decimal(quotient if value >= 0 else -quotient).scaleb(-2)


class Part(NamedTuple):
    """What a statement holds of one movement: its role and cash, and the parts `paid`, `levy` and `out` (None where the
    parts of a reserve share cannot be read, #1119)."""

    role: str
    cash: Decimal
    paid: Decimal | None
    levy: Decimal
    out: Decimal | None


class Unknown(Exception):
    """A pin needs parts or amounts of an older statement that cannot be read; `refusal` is what it becomes without a deferral."""

    def __init__(self, refusal: "RecordRefusal"):
        super().__init__(refusal.code)
        self.refusal = refusal


def allocate_split(
    shares: Sequence[tuple], hausgeld: Decimal, soll: Decimal | None, in_full: bool, hausgeld_share: Decimal, planned: Decimal,
) -> tuple[dict, dict] | None:
    """What the reserve shares of one owner cover and what leaves the reserve for them (#1119, ADR 0018).

    `shares` are (key, cash) in the order value date, booking time, id, netted pairs and pinned entries left out; `hausgeld`
    the paid Hausgeld of the owner, the pinned entries included, `hausgeld_share` the reserve part of his Hausgeld rounded
    once to the cent and `planned` the planned reserve contribution. The positive shares share `covered_reserve`, each at
    most its cash; their `out` is `reserve_contribution_correction`, each at most its `paid` and any excess on the last. A
    payer credited in full (#917) has `paid = out = cash` with the sign of each share, and no Soll, no cover. Returns
    (paid by key, out by key), or None where the correction has no positive share to sit on.
    """
    if in_full:
        return {key: cash for key, cash in shares}, {key: cash for key, cash in shares if cash}
    paid: dict = {}
    out: dict = {}
    if soll is None:
        return {key: Decimal("0.00") for key, _ in shares}, out
    reserve = sum((cash for _, cash in shares), Decimal("0.00"))
    cover = covered_reserve(hausgeld, reserve, soll)
    for key, cash in shares:
        paid[key] = min(cash, cover) if cash > 0 else Decimal("0.00")
        cover -= paid[key]
    left, last = reserve_contribution_correction(hausgeld, reserve, soll, hausgeld_share, planned), None
    for key, cash in shares:
        if cash > 0:
            out[key] = min(paid[key], left)
            left -= out[key]
            last = key
    if left:
        if last is None:
            return None
        out[last] += left
    return paid, {key: value for key, value in out.items() if value}


def berlin_day(moment: datetime) -> date:
    """The calendar day of a booking in Europe/Berlin (a naive time is UTC)."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(BERLIN).date()


_FIELDS = ("id", "owner_profile_id", "payment_type", "direction", "amount", "period_year", "period_month", "value_date",
           "status", "booked_at", "reversed_by_id", "reverses_id")


def rows_as_of(rows: Iterable, at: datetime) -> list:
    """The payments as a statement finalized at `at` read them: booked by then, a payment reversed only later not reversed."""
    copies = []
    for row in rows:
        if row.booked_at is None or row.booked_at > at:
            continue
        copy = SimpleNamespace(**{name: getattr(row, name) for name in _FIELDS})
        copies.append(copy)
    storno_booked = {row.id: row.booked_at for row in copies if row.reverses_id is not None}
    for row in copies:
        if row.reversed_by_id is not None and row.reversed_by_id not in storno_booked:
            row.reversed_by_id = None
    return copies


class Placement:
    """The placement of the movements of one property for the statement of `period` (its draft is `chain`'s next member).

    `rows` are all booked owner movements; `statements` every finalized WEG statement of the reserve, any period and any
    member of a chain. `reproduce(rows, start, end, previous=, plan_soll=, unit_owners=)` returns the legacy record of a
    statement (entries with `movement_id` and `cash`, `paid_by_owner()`, `levy_by_owner()`) and
    `unreproduced(owner, rows, statement)` the frozen fields of an assigned-month statement that its payments do not make;
    both come from `payment_record` (which imports this module). `lam` is the reserve cash of each Hausgeld payment and
    Storno (the rows of the ledgers, the earliest finalized one first): the reserve part of the Hausgeld that the split rule
    of a statement reads (`hs`, #1119); a movement it does not name has none.
    """

    def __init__(
        self, rows: Sequence, statements: Iterable[Statement], period: Period, chain: uuid.UUID | None, *,
        reproduce: Callable, unreproduced: Callable, lam: Mapping[uuid.UUID, Decimal] | None = None,
    ):
        self.rows = {row.id: row for row in rows}
        self.period = period
        self.chain = chain
        self._reproduce, self._unreproduced = reproduce, unreproduced
        members: dict[Period, list[Statement]] = defaultdict(list)
        for statement in statements:
            members[statement.period].append(statement)
        for chain_members in members.values():
            chain_members.sort(key=lambda s: (s.finalized_at, str(s.id)))
        self.members = members
        self.periods = sorted(set(members) | {period})
        self._holdings_cache: dict[int, tuple[dict[uuid.UUID, Decimal], set[tuple[uuid.UUID, str]]]] = {}
        self._target_cache: dict[tuple, Period] = {}
        self._reads: dict[int, Statement | None] = {}
        self._lam = lam or {}
        self._records: dict[int, tuple] = {}
        self._block_parts_cache = {}
        self._parts_cache: dict[int, dict[uuid.UUID, Part]] = {}
        self._late_cache: dict[int, list] = {}
        self._counted_ids: set[uuid.UUID] = set()

    # ------------------------------------------------------------------ periods and statements
    def period_of(self, day: date) -> Period:
        for period in self.periods:
            if period[0] <= day <= period[1]:
                return period
        return day, None

    def next_period(self, period: Period) -> Period:
        """The period after a known one: the next statement's, or a period no statement names where there is a gap."""
        end = period[1]
        following = min((p for p in self.periods if p[0] > end), default=None)
        if following is None or following[0] != end + timedelta(days=1):
            return end + timedelta(days=1), None
        return following

    def root(self, period: Period, at: datetime | None = None) -> Statement | None:
        first = self.members.get(period, [None])[0]
        return first if first is not None and (at is None or first.finalized_at < at) else None

    def standing(self, period: Period, at: datetime | None = None) -> Statement | None:
        found = [s for s in self.members.get(period, []) if at is None or s.finalized_at < at]
        return found[-1] if found else None

    def all_statements(self) -> list[Statement]:
        return [s for members in self.members.values() for s in members]

    def others(self, period: Period | None = None) -> list[Statement]:
        """The standing statements of the other chains of the reserve: one per period but this statement's own (or `period`)."""
        own = self.period if period is None else period
        return [s for period in sorted(self.members) if period != own
                for s in [self.standing(period)] if s is not None]

    def read(self, statement: Statement) -> Statement | None:
        """The member of the year before that a transition year (m4.12.0 to m4.17.x) read: the newest finalized at its
        finalization, only where its payload holds `inputs.payment_transition` (before PR #1068 none while that year's
        correction was a draft, and the key was not written then)."""
        key = id(statement)
        if key not in self._reads:
            found = None
            if statement.transition is not None and BY_VALUE_DATE_FROM <= statement.version < RECORD_FROM:
                earlier = [s for s in self.members.get(tuple(statement.transition), []) if s.finalized_at <= statement.finalized_at]
                found = earlier[-1] if earlier else None
            self._reads[key] = found
        return self._reads[key]

    # ------------------------------------------------------------------ facts
    def counts(self, statement: Statement, movement, *, credit: bool = False) -> bool:
        """Whether the finalized `statement` counts the movement, by its engine's rule and the booking time, with no amount.

        m4.18.0 and later: its frozen record holds the movement. Before: booked by its finalization and dated in its
        period by its engine's rule; the value date from m4.12.0 (a transition year counts what the year it read leaves
        out, and leaves out what that year counts; it carries a Sonderzahlung of that year too whether or not that year had
        a levy block, as `payment_transition.net_received_in_period` does), the assigned month before. A root before m4.10.0 has no levy block: it
        counts every Sonderzahlung dated in its period whenever booked (it closes them) and credits none (`credit`); an assigned-month
        statement that does not list the payer counts his payment as well and credits it to nobody (`credit`, `Statement.lists`).

        `credit` asks whether the statement *credited* the movement, which is what a take-back (`credited_before`) and a transition
        year that leaves out what the year before credited (below, `left_out`) must read; without it the question is whether the
        statement counted the movement, which the late step (`closes`) reads and then asks `Statement.credits` as well (#1164).
        """
        version = statement.version
        if version >= RECORD_FROM:
            return movement.id in statement.cash_of
        if movement.payment_type == LEVY and version < LEVY_PAYMENTS_FROM:
            return not credit and statement.period_start <= movement.value_date <= statement.period_end
        if movement.booked_at is None or movement.booked_at > statement.finalized_at:
            return False
        if credit and not statement.credits(movement.owner_profile_id):
            return False
        if version < BY_VALUE_DATE_FROM:
            return assigned_to_period(movement, statement.period_start, statement.period_end)
        read = self.read(statement)
        if statement.period_start <= movement.value_date <= statement.period_end:
            return read is None or not self.counts(read, movement, credit=True)
        if read is None or not (read.period_start <= movement.value_date <= read.period_end):
            return False
        return _reaches_past(movement, movement.payment_type, read.period_end) or movement.booked_at > read.finalized_at

    def closes(self, statement: Statement, movement) -> bool:
        """The statement counts the movement and leaves nothing of it to a later period (a payment assigned to months
        past its period is counted in part by an assigned-month statement, and the rest belongs to the next period).

        A statement that counted the movement without crediting it (an assigned-month year closed the payment of an owner its roster
        does not name, `uncredited`; #1164) holds nothing of it: it leaves the movement to the first later period that has no
        finalized statement, as it does a payment booked after its finalization (#1002)."""
        if not self.counts(statement, movement) or self.uncredited(statement, movement):
            return False
        if statement.has_record or statement.version >= BY_VALUE_DATE_FROM or movement.payment_type == LEVY:
            return True
        return not _reaches_past(movement, movement.payment_type, statement.period_end)

    @staticmethod
    def uncredited(statement: Statement, movement) -> bool:
        """The statement, where it counts the movement, credits its owner nothing of it: an assigned-month year whose roster does not
        name him (`Statement.credits`). A year before m4.10.0 has no levy block and credits no Sonderzahlung of anyone, but it closes
        them all, so none of them is *un*credited in this sense (#1164)."""
        return not statement.credits(movement.owner_profile_id) and (
            movement.payment_type != LEVY or statement.credited_levy_payments)

    def credited_before(self, payment, storno, at: datetime | None = None) -> bool:
        """A statement finalized before the Storno was booked counts the payment, and the standing statement of its period
        still counts it (an m4.19.0 chain never drops a credit; the correction of an older chain may leave it to a later
        period)."""
        if storno.booked_at is None:
            return False
        for statement in self.all_statements():
            if statement.finalized_at < storno.booked_at and (at is None or statement.finalized_at < at) \
                    and self.counts(statement, payment, credit=True):
                standing = self.standing(statement.period, at)
                if standing is not None and self.counts(standing, payment, credit=True):
                    return True
        return False

    # ------------------------------------------------------------------ target
    def target(self, movement, at: datetime | None = None) -> Period:
        """The period the movement lands in, as it was just before `at` (statements finalized earlier only)."""
        key = (movement.id, at)
        if key not in self._target_cache:
            self._target_cache[key] = self._target(movement, at)
        return self._target_cache[key]

    def _target(self, movement, at: datetime | None) -> Period:
        if movement.reverses_id is None:
            home = self.period_of(movement.value_date)
        else:
            payment = self.rows.get(movement.reverses_id)
            if payment is None or not self.credited_before(payment, movement, at):
                return self.target(payment, at) if payment is not None else self.period_of(movement.value_date)
            home = self.period_of(berlin_day(movement.booked_at))
        root = self.root(home, at)
        if root is None:
            # An older statement standing for a later period that counts the movement holds it: it is closed there.
            for later in self.periods:
                if later[0] > home[0]:
                    standing = self.standing(later, at)
                    if standing is not None and not standing.placed and self.counts(standing, movement) \
                            and not self.uncredited(standing, movement):
                        return later
        if self._passed(root, movement):
            home = self.next_period(home)
            while True:
                root = self.root(home, at)
                if root is None or self.closes(root, movement):
                    return home
                home = self.next_period(home)
        return home

    def _passed(self, root: Statement | None, movement) -> bool:
        """The late step passes `root`: the statement of the period exists and leaves the movement out, so it lands later."""
        return root is not None and not self.closes(root, movement)

    def late_root(self, movement) -> Statement | None:
        """The root of the statement of the value-date period that the late step passed for a payment that lands after it (#1122):
        the first finalized statement of that period, which closed the year without the payment (booked after its finalization, or
        left to a later period by its engine, or held by it only in part: the rest is carried). The root, not a correction of it: a
        correction of the closed year never counts what the root left out, and the page names the statement that was closed, whichever
        member of its chain stands now. None where there is
        nothing to name: no statement of that period, or one that closes the payment; and for a Storno, which lands by its booking day."""
        if movement.reverses_id is not None:
            return None
        root = self.root(self.period_of(movement.value_date))
        return root if self._passed(root, movement) else None

    # ------------------------------------------------------------------ counting
    def counted(self, movement) -> bool:
        """This statement counts the movement: its period is the target, or a finalized member of its chain keeps it.

        A finalized m4.19.0 member holds it in its record (a correction never drops a credit); an older member's count is
        carried into the correction only where another chain relied on it, otherwise the movement goes to its target.
        """
        if self.target(movement) == self.period:
            return True
        for member in self.members.get(self.period, []):
            if self.chain is not None and member.chain != self.chain:
                continue
            if member.placed and movement.id in member.cash_of:
                return True
            if not member.placed and self.counts(member, movement) and self.relied(movement, member):
                return True
        return False

    def relied(self, movement, older: Statement) -> bool:
        """Another chain relied on the older member `older` counting the movement: a member of a standing chain of another
        period, finalized after it, counted the movement in its own period (m4.19.0: its target as of its finalization;
        older: the transition year that read `older` and left the movement out), and that chain's standing statement does not
        hold all of it itself: one that froze a record (m4.18.0 and later) holds less than all of it, an older one left it out
        as well (#1120: a record of m4.18.0 that took the Storno back against that credit relies on it as the transition year
        before it did)."""
        for period, chain_members in self.members.items():
            if period == older.period:
                continue
            standing = self.standing(period)
            if standing is None:
                continue
            if standing.has_record:
                if abs(standing.cash_of.get(movement.id, ZERO)) >= abs(signed(movement)):
                    continue
            elif not self.left_out(standing, older, movement):
                continue
            for member in chain_members:
                if member.finalized_at > older.finalized_at and (
                        self.target(movement, member.finalized_at) == period if member.placed
                        else self.left_out(member, older, movement)):
                    return True
        return False

    def left_out(self, statement: Statement, older: Statement, movement) -> bool:
        """The transition year `statement` read `older` and left the movement out of its own period, which `older` credited
        (an older chain relies on `older` by its rule; no amount is read)."""
        return (self.read(statement) is older and statement.period_start <= movement.value_date <= statement.period_end
                and movement.booked_at is not None and movement.booked_at < statement.finalized_at
                and self.counts(older, movement, credit=True))

    # ------------------------------------------------------------------ amounts of older statements
    def holdings(self, statement: Statement) -> tuple[dict[uuid.UUID, Decimal], set[tuple[uuid.UUID, str]]]:
        """(what the statement holds per movement, the (owner, field) pairs of its frozen figures that its engine's rule
        does not reproduce). Read only for a movement it counts by facts."""
        key = id(statement)
        if key not in self._holdings_cache:
            self._holdings_cache[key] = self._read_holdings(statement)
        return self._holdings_cache[key]

    def _read_holdings(self, statement: Statement):
        if statement.has_record:
            return statement.cash_of, set()
        if statement.version >= BY_VALUE_DATE_FROM:
            seen = rows_as_of(self.rows.values(), statement.finalized_at)
            record = self._reproduce(
                seen, statement.period_start, statement.period_end, previous=self.read(statement),
                plan_soll=statement.plan_soll or {}, unit_owners=statement.unit_owners or {})
            cash = {e.movement_id: e.cash for e in record.entries if e.movement_id is not None}
            self._records[id(statement)] = record.entries
            bad: set[tuple[uuid.UUID, str]] = set()
            for figures, frozen, name in ((record.paid_by_owner(), statement.paid, "paid_advances"),
                                          (record.levy_by_owner(), statement.levy_paid or {}, "levy_paid")):
                if frozen is None:
                    continue
                for owner in set(figures) | set(frozen):
                    if figures.get(owner, ZERO) != frozen.get(owner, ZERO):
                        bad.add((owner, name))
            return cash, bad
        cash = {}
        for row in self.rows.values():
            if row.reverses_id is None and self.counts(statement, row):
                cash[row.id] = self._share(statement, row)
        for row in self.rows.values():
            if row.reverses_id is not None and self.counts(statement, row):
                payment = self.rows.get(row.reverses_id)
                cash[row.id] = -self._share(statement, payment) if payment is not None else ZERO
        bad = set()
        if statement.paid is not None:
            by_owner: dict[uuid.UUID, list] = defaultdict(list)
            for row in self.rows.values():
                by_owner[row.owner_profile_id].append(row)
            for owner in sorted(statement.paid, key=str):
                for found in self._unreproduced(owner, by_owner.get(owner, []), statement):
                    bad.add(found)
        return cash, bad

    @staticmethod
    def _share(statement: Statement, payment) -> Decimal:
        """What an assigned-month statement credited of one payment: the share of the months it names that lie in its period."""
        if not statement.lists(payment.owner_profile_id) or (
                payment.payment_type == LEVY and not statement.credited_levy_payments):
            return ZERO
        return credited_by_assigned_month([payment], payment.payment_type, statement.period_start, statement.period_end)

    def amount(self, statement: Statement, movement) -> Decimal:
        """What the statement holds of the movement it counts; refuses where its frozen figure is not reproduced."""
        cash, bad = self.holdings(statement)
        field_name = "levy_paid" if movement.payment_type == LEVY else "paid_advances"
        if (movement.owner_profile_id, field_name) in bad:
            code = R6 if statement.version >= BY_ASSIGNED_MONTH_FROM else R7
            raise RecordRefusal(code, statement, field=field_name, owner_id=movement.owner_profile_id)
        return cash.get(movement.id, ZERO)

    def held_by_others(self, movement, others: Sequence[Statement]) -> Decimal:
        return sum((self.amount(x, movement) for x in others if self.counts(x, movement)), ZERO)

    def counted_by_others(self, movement) -> bool:
        """Another chain's standing statement counts the movement: a fact, no amount of that statement is read."""
        return any(self.counts(x, movement) for x in self.others())

    # ------------------------------------------------------------------ cash
    def cash(self) -> tuple[dict[uuid.UUID, Decimal], dict[uuid.UUID, Decimal]]:
        """(the cash of each movement this statement counts, what the other standing statements hold of each).

        A payment: `s` less what the others hold. A Storno: minus what the others and this statement hold of its payment,
        less what the others hold of the Storno itself. A zero is dropped. Payments are placed first, a Storno after its
        payment (UUIDs do not order them).
        """
        self._late_levy()
        self.pending()
        others = self.others()
        held: dict[uuid.UUID, Decimal] = {}
        cash: dict[uuid.UUID, Decimal] = {}
        ordered = sorted(self.rows.values(), key=lambda m: (m.reverses_id is not None, m.value_date, str(m.id)))
        self._counted_ids = set()
        for movement in ordered:
            if not self.counted(movement):
                continue
            self._counted_ids.add(movement.id)
            mine = signed(movement)
            held[movement.id] = self.held_by_others(movement, others)
            if movement.reverses_id is None:
                remainder = mine - held[movement.id]
            else:
                payment = self.rows.get(movement.reverses_id)
                payment_held = held.get(payment.id) if payment is not None and payment.id in held else (
                    self.held_by_others(payment, others) if payment is not None else ZERO)
                if payment is not None and (payment_held * signed(payment) < 0 or abs(payment_held) > abs(signed(payment))):
                    # R2 (#1120): older statements hold the payment more than once (an older correction counted again what a
                    # later year had carried); the take-back would net a double listing, so the older record is corrected first
                    raise RecordRefusal(R1, self._holder(payment, others), owner_id=movement.owner_profile_id, reason=LISTED)
                remainder = -(payment_held + cash.get(movement.reverses_id, ZERO)) - held[movement.id]
            if remainder != 0 and (remainder * mine < 0 or abs(remainder) > abs(mine)):
                raise RecordRefusal(R6, self._holder(movement, others), field=(
                    "levy_paid" if movement.payment_type == LEVY else "paid_advances"), owner_id=movement.owner_profile_id,
                    reason=REMAINDER)
            if remainder != 0:
                cash[movement.id] = remainder
        return cash, held

    @property
    def counted_ids(self) -> set[uuid.UUID]:
        """The movements this statement counts (`counted`), as `cash` found them, a zero remainder included."""
        return set(self._counted_ids)

    def _holder(self, movement, others: Sequence[Statement]) -> Statement:
        """The statement that holds the movement of a remainder outside `[0, s]`: the newest older one (any, if none is)."""
        ids = {movement.id} | ({movement.reverses_id} if movement.reverses_id is not None else set())
        holders = [x for x in others if any(self.counts(x, self.rows[i]) for i in ids if i in self.rows)]
        older = [x for x in holders if not x.placed] or holders or others
        return max(older, key=lambda x: (x.finalized_at, str(x.id)))

    def _late_levy(self) -> None:
        """A Sonderzahlung booked after a root without levy block was finalized is closed there; carrying it would credit a
        levy no statement charged. The statement that would place it refuses (R1) until a correction of that year counts
        payment and levy (the lean rule, comment 7379336664 on #916)."""
        for movement in self.rows.values():
            if movement.payment_type != LEVY or movement.reverses_id is not None or movement.booked_at is None:
                continue
            home = self.period_of(movement.value_date)
            root, standing = self.root(home), self.standing(home)
            if root is None or standing is None or root.version >= LEVY_PAYMENTS_FROM or standing.version >= LEVY_PAYMENTS_FROM \
                    or movement.booked_at < root.finalized_at:
                continue
            later = self.next_period(home)
            while (rr := self.root(later)) is not None and not self.counts(rr, movement):
                later = self.next_period(later)
            if later == self.period:
                raise RecordRefusal(R1, standing, reason=LEVY_WITHOUT_BLOCK)

    # ------------------------------------------------------------------ parts (#1119)
    def lam_of(self, movement_id: uuid.UUID) -> Decimal:
        return self._lam.get(movement_id, ZERO)

    def unit_of(self, movement) -> frozenset[uuid.UUID]:
        """The unit of a movement: a payment with its Storno, or the movement alone."""
        payment = movement if movement.reverses_id is None else self.rows.get(movement.reverses_id, movement)
        storno = payment.reversed_by_id
        return frozenset({payment.id} | ({storno} if storno in self.rows else set()))

    def correction_of_older_chain(self, statement: Statement | None) -> bool:
        """The statement is a correction (not a root) of a chain whose root an older engine froze. For the draft of this
        placement, pass None: its chain is `chain`."""
        chain, own = (self.chain, None) if statement is None else (statement.chain, statement.id)
        if chain is None or chain == own:
            return False
        root = next((m for m in self.members.get(self.period if statement is None else statement.period, []) if m.id == chain), None)
        return root is not None and not root.placed

    def _in_full(self, statement: Statement, owner: uuid.UUID) -> bool:
        owners = statement.unit_owners
        if owners is None:
            return False
        soll = statement.soll_of(owner)
        return reserve_credited_in_full(
            holds_unit=owners.get(owner, False), ever_owned=owner in owners, plan_soll=soll if soll is not None else ZERO)

    def _derived(self, statement: Statement) -> list[tuple]:
        """The entries of a statement that froze none, from what its engine's rule holds: (owner, movement, type, role, cash,
        paid, levy). An engine that counted by value date gives its own record (`reproduce_record`); the assigned-month engines
        hold a cash per movement, and a pair that both halves of which they hold nets (`netted`)."""
        cash, _ = self.holdings(statement)
        if id(statement) in self._records:
            return [(e.owner_profile_id, e.movement_id, e.type, e.role, e.cash, e.paid, e.levy)
                    for e in self._records[id(statement)]]
        found = []
        for movement_id, amount in cash.items():
            movement = self.rows.get(movement_id)
            if movement is None or amount == 0:
                continue
            other = movement.reversed_by_id if movement.reverses_id is None else movement.reverses_id
            netted = cash.get(other, ZERO) != 0 and cash.get(other, ZERO) + amount == 0
            role = NETTED if netted else TAKEN_BACK if movement.reverses_id is not None else "received"
            paid = amount if movement.payment_type == HAUSGELD else ZERO
            levy = amount if movement.payment_type == LEVY else ZERO
            found.append((movement.owner_profile_id, movement_id, movement.payment_type, role, amount, paid, levy))
        return found

    def _cover_key(self, item: tuple) -> tuple:
        """The order of the shares of an owner (value date, booking time, id; a Storno after its payment; a rounding last)."""
        movement = self.rows.get(item[1]) if item[1] is not None else None
        if movement is None:
            return (1,)
        original = movement if movement.reverses_id is None else self.rows.get(movement.reverses_id, movement)
        return (0, *order_key(original), 0 if movement.reverses_id is None else 1)

    def _split_rule(self, statement: Statement, owner: uuid.UUID, mine: list[tuple]):
        """(paid, out) per share of one owner over what the statement holds, by the split rule of an m4.19.0 record (rule 1):
        the key of a share is its movement, a rounding entry its place. None where the correction has no share to sit on."""
        hausgeld = sum((i[4] for i in mine if i[2] == HAUSGELD), ZERO)
        exact = Fraction(0)
        for i in mine:
            movement = self.rows.get(i[1]) if i[1] is not None and i[2] == HAUSGELD else None
            if movement is not None and signed(movement) != 0:
                exact += Fraction(self.lam_of(i[1])) * Fraction(i[4]) / Fraction(signed(movement))
        shares = sorted((i for i in mine if i[2] == RESERVE and i[3] != NETTED), key=self._cover_key)
        keyed = [((i[1] if i[1] is not None else ("rounding", n)), i[4]) for n, i in enumerate(shares)]
        planned = ZERO if statement.ledger is None else statement.ledger.planned.get(owner, ZERO)
        return allocate_split(keyed, hausgeld, statement.soll_of(owner), self._in_full(statement, owner), cents(exact), planned)

    def held_parts(self, statement: Statement) -> dict[uuid.UUID, Part]:
        """What the statement holds of each movement with its parts. A frozen record of m4.19.0 gives them as frozen. An older
        statement is *readable* for an owner when the split its ledger booked for its own period is what the split rule gives
        over its holdings; then a share's `paid` is its stored `paid` (m4.18.0) or the cover in cover order and its `out` the
        rule's allocation, else the parts of his shares are unknown (None)."""
        key = id(statement)
        if key not in self._parts_cache:
            self._parts_cache[key] = self._read_parts(statement)
        return self._parts_cache[key]

    def held_block_parts(self, statement: Statement) -> dict[tuple[uuid.UUID, Block], Part]:
        if statement not in self._block_parts_cache:
            self._block_parts_cache[statement] = {
                (e.movement_id, e.block): Part(e.role, e.cash, e.paid, e.levy, e.out)
                for e in statement.entries or () if e.movement_id is not None and e.block is not None}
        return self._block_parts_cache[statement]

    def block_parts(self, owner, unit, others, credits):
        """Separate the frozen contributions from the readable total, spreading only the older remainder."""
        totals = self.unit_parts(owner, unit, others)
        return self.split_parts(unit, others, credits, totals)

    def split_parts(self, unit, others, credits, totals):
        held = [self.held_block_parts(x) for x in others if x.blocked]
        result = {b: [] for b in credits}
        for field_name, total in zip(("paid", "levy", "out"), totals, strict=True):
            frozen = {b: sum((getattr(parts[m, b], field_name) for parts in held for m in unit if (m, b) in parts), ZERO)
                      for b in credits}
            older = spread(total - sum(frozen.values(), ZERO), credits)
            for b in credits:
                result[b].append(frozen[b] + older[b])
        return {b: tuple(values) for b, values in result.items()}

    def _read_parts(self, statement: Statement) -> dict[uuid.UUID, Part]:
        if statement.entries is not None:
            items = [(e.owner_profile_id, e.movement_id, e.type, e.role, e.cash, e.paid, e.levy, e.out) for e in statement.entries]
            stored_paid = True
        else:
            items = [(*item, None) for item in self._derived(statement)]
            stored_paid = id(statement) in self._records
        by_owner: dict[uuid.UUID, list[tuple]] = defaultdict(list)
        for item in items:
            by_owner[item[0]].append(item)
        parts: dict[uuid.UUID, Part] = {}
        for owner, mine in by_owner.items():
            rule, readable = None, False
            if any(i[7] is None for i in mine):
                rule = self._split_rule(statement, owner, mine)
                booked = ZERO if statement.ledger is None else statement.ledger.split.get(owner, ZERO)
                readable = rule is not None and sum(rule[1].values(), ZERO) == booked and not self._take_back_beside(mine)
            shares = sorted((i for i in mine if i[2] == RESERVE and i[3] != NETTED), key=self._cover_key)
            keys = {id(i): (i[1] if i[1] is not None else ("rounding", n)) for n, i in enumerate(shares)}
            for i in mine:
                owner_id, movement_id, kind, role, cash, paid, levy, out = i
                if movement_id is None:
                    continue
                if out is not None:
                    previous = parts.get(movement_id)
                    if previous is not None:
                        cash += previous.cash
                        paid += previous.paid
                        levy += previous.levy
                        out += previous.out
                    parts[movement_id] = Part(role, cash, paid, levy, out)
                elif kind == RESERVE and role != NETTED and cash != 0:
                    if readable:
                        share_paid = paid if stored_paid else rule[0].get(keys[id(i)], ZERO)
                        parts[movement_id] = Part(role, cash, share_paid, levy, rule[1].get(keys[id(i)], ZERO))
                    else:
                        parts[movement_id] = Part(role, cash, None, levy, None)
                else:
                    parts[movement_id] = Part(role, cash, paid, levy, ZERO)
        return parts

    def _take_back(self, movement_id, role: str, cash: Decimal) -> bool:
        """An entry takes back a reserve share: the Storno of a share held in cash and not netted with its payment there."""
        movement = self.rows.get(movement_id) if movement_id is not None else None
        return (movement is not None and movement.reverses_id is not None and movement.payment_type == RESERVE
                and role != NETTED and cash != 0)

    def _take_back_beside(self, mine: list[tuple]) -> bool:
        """An older statement holds a take-back of a reserve share beside another share of the owner (design of #916, §3.3: "a
        #907 take-back beside another share" is not readable): its own rule put the take-back's negative cash among the shares,
        so what their pooled cover gives each of them is no figure of the credit, whatever split its ledger booked."""
        shares = [i for i in mine if i[2] == RESERVE and i[3] != NETTED and i[4] != 0]
        return len(shares) > 1 and any(self._take_back(i[1], i[3], i[4]) for i in shares)

    def late_attribution(self, statement: Statement) -> list[tuple[uuid.UUID, frozenset, Decimal, Period]]:
        """The late split rows of an older ledger, each attributed to the late bookings of that owner dated in the period it
        corrects that the same ledger listed: (owner, the payments it listed, what the rows took out of the reserve, summed, that
        period)."""
        key = id(statement)
        if key not in self._late_cache:
            found: dict[tuple, Decimal] = {}
            if statement.ledger is not None:
                for owner, day, amount in statement.ledger.late:
                    period = next((p for p in self.periods if p[1] == day), (date.min, day))
                    found[(owner, period)] = found.get((owner, period), ZERO) + amount
            listed = statement.ledger.late_listed if statement.ledger is not None else frozenset()
            self._late_cache[key] = [
                (owner, frozenset(m.id for m in self.rows.values()
                                  if m.owner_profile_id == owner and m.payment_type in (HAUSGELD, RESERVE) and m.id in listed
                                  and period[0] <= m.value_date <= period[1]), amount, period)
                for (owner, period), amount in found.items()]
        return self._late_cache[key]

    @staticmethod
    def froze_parts(statement: Statement) -> bool:
        """The statement froze the parts of every entry (`out`): what its ledger booked as late split rows is then no part of
        what it holds, which is in its record (a record of m4.18.0 by an older engine froze none and is read through them).
        A record without entries froze nothing (`all` over no entry is true, which is no freezing): it is read like an older
        statement, through its ledger."""
        return bool(statement.entries) and all(entry.out is not None for entry in statement.entries)

    def anchored(self, statement: Statement, unit: frozenset[uuid.UUID]) -> bool:
        """A late row of an older ledger is part of the unit's `out` where its statement's record holds a half of the unit
        whose target is its own period (a #907 transition year counted the unit itself)."""
        cash, _ = self.holdings(statement)
        return any(cash.get(m, ZERO) != 0 and m in self.rows and self.target(self.rows[m]) == statement.period for m in unit)

    def unit_parts(
        self, owner: uuid.UUID, unit: frozenset[uuid.UUID], others: Sequence[Statement], *, rows: bool = True,
        credit: bool = False,
    ) -> tuple[Decimal, Decimal, Decimal]:
        """(paid, levy, out) that the statements `others` hold of a unit; an older statement is read as `held_parts` says, its
        amounts only where they are reproduced, its late split rows (`rows`; they decide `out` only) where they belong to exactly
        this unit and it counted the unit itself (anchored). Raises `Unknown` where an older statement's part cannot be read.

        The parts of a pair are those of its credit (row 16): an older statement's take-back of a share is what its own rule took
        back, which mirrors no credit of this engine. It is read only beside an older credit (both halves older: what decided
        repair (a) takes back); where the credit is this engine's (`credit`: the reader holds it, or a statement of `others`
        that froze its parts does), the take-back is unknown."""
        payment = next((m for m in unit if m in self.rows and self.rows[m].reverses_id is None), None)
        credit = credit or (payment is not None and any(
            self.froze_parts(y) and y.cash_of.get(payment, ZERO) != 0 for y in others))
        paid = levy = out = ZERO
        for x in others:
            if not x.placed:
                for m in unit:
                    movement = self.rows.get(m)
                    if movement is not None and self.counts(x, movement):
                        try:
                            self.amount(x, movement)
                        except RecordRefusal as refusal:
                            raise Unknown(refusal) from None
                for late_owner, listed, amount, _ in (self.late_attribution(x) if rows and not self.froze_parts(x) else ()):
                    if late_owner == owner and listed & unit:
                        if not listed <= unit:
                            raise Unknown(RecordRefusal(R1, x, owner_id=owner, reason=ROW))
                        if self.anchored(x, unit):
                            out += amount
            held = self.held_parts(x)
            for m in unit:
                part = held.get(m)
                if part is None:
                    continue
                if part.paid is None or (credit and not self.froze_parts(x) and self._take_back(m, part.role, part.cash)):
                    raise Unknown(RecordRefusal(R1, x, owner_id=owner, reason=PARTS))
                paid += part.paid
                levy += part.levy
                out += part.out
        return paid, levy, out

    def pin(
        self, owner: uuid.UUID, unit: frozenset[uuid.UUID], *, storno=None, take_back: bool = False,
    ) -> tuple[Decimal, Decimal, Decimal] | None | bool:
        """What the other standing statements hold of a unit (negate it for the entry that takes it back): None where an
        older statement cannot be read and this statement corrects an older chain and holds the credit of the unit (a `kept`
        payment, or a `netted` pair as one), which it counts by its own rule (*deferred*): that is what the year of the Storno
        credited it with, which that year's correction then pins against. A take-back (`take_back`: a `taken_back` Storno,
        also one held with a part of its payment) never defers: its parts are the mirror of the credit, which its own rule does
        not give (its negative cash would sit among the shares and take their cover, review round 3 of PR #1161); it refuses
        like any other statement, naming the older statement it cannot read, whose correction comes first. With a `storno`
        (the pin of a `kept` payment): False where the other statements hold no cash of it, which leaves nothing to pin."""
        try:
            if storno is not None and not self._held_by_others(storno):
                return False
            return self.unit_parts(owner, unit, self.others(), credit=not take_back)
        except Unknown as unknown:
            if not take_back and self.correction_of_older_chain(None):
                return None
            raise unknown.refusal from None

    def credited_by(self, unit: frozenset[uuid.UUID]) -> tuple[uuid.UUID, ...]:
        """The standing statements of the other chains that credited a unit, in period order (#1121): those whose `paid` or `levy`
        of its movements, summed, is positive like what all of them hold of it together, which is what the pin of a take-back
        negates. A `taken_back` entry freezes their ids as `credited_by` beside the parts it pins, so that page and PDF can say
        which year credited what it takes back; that cannot be derived later, because the standing statement of a period changes
        with corrections. Only a credit is named: where what the others hold together is negative, the Storno reverses a refund,
        which charged the owner, and giving that back takes no credit back (`charged_by` names those statements). A statement
        that holds nothing of the unit in `paid` and `levy` (an older engine's take-back of a share has a `paid` of 0), one
        that holds both halves of the pair and nets it, and one that took a part of the credit back (the opposite sign) credited
        nothing of it and are not named. Call it where the pin was read: the parts of the statements are then known
        (`held_parts`)."""
        return self._holding(unit, 1)

    def charged_by(self, unit: frozenset[uuid.UUID]) -> tuple[uuid.UUID, ...]:
        """The standing statements of the other chains that charged a unit, in period order (#1260): the mirror of `credited_by`, those
        whose `paid` or `levy` of its movements, summed, is negative like what all of them hold of it together. The Storno of a refund
        (an outgoing payment) gives back what the statements of the refund charged the owner, so the `taken_back` entry pins the
        negated, positive parts and freezes these ids as `charged_by`, which lets page and PDF say that it gives a refund back; the
        standing statement of a period changes with corrections, so that cannot be derived later. A refund whose `paid` and `levy`
        are nothing (a share the cover left at 0,00) charged nobody and names none, so no line of 0,00 appears. Call it where the pin was
        read, like `credited_by`."""
        return self._holding(unit, -1)

    def _holding(self, unit: frozenset[uuid.UUID], sign: int) -> tuple[uuid.UUID, ...]:
        """The standing statements of the other chains whose `paid` or `levy` of the unit has the sign of what all of them hold together."""
        held = []
        for x in self.others():
            parts = [part for m in unit if (part := self.held_parts(x).get(m)) is not None]
            held.append((x, sum((part.paid or ZERO for part in parts), ZERO) * sign, sum((part.levy for part in parts), ZERO) * sign))
        paid, levy = sum((h[1] for h in held), ZERO), sum((h[2] for h in held), ZERO)
        return tuple(x.id for x, x_paid, x_levy in held
                     if x.id is not None and ((paid > 0 and x_paid > 0) or (levy > 0 and x_levy > 0)))

    def _held_by_others(self, movement) -> bool:
        return self._held_by_others_of(self.others(), movement)

    def _held_by_others_of(self, others: Sequence[Statement], movement) -> bool:
        """One of the statements holds a cash of the movement; an older statement's amount that is not reproduced is unknown."""
        for x in others:
            if self.counts(x, movement):
                try:
                    if self.amount(x, movement) != 0:
                        return True
                except RecordRefusal as refusal:
                    raise Unknown(refusal) from None
        return False

    def pins_of(self, statement: Statement) -> tuple[set[uuid.UUID], dict[uuid.UUID, Statement]]:
        """(the movements an m4.19.0 statement holds as pinned, those it holds by its own rule because an older statement's part
        of their unit cannot be read, each with the first older statement that part cannot be read of): facts of its record and the
        older statements, recomputed and never frozen. A `kept` payment is pinned only where another statement holds cash of its
        Storno; the halves of a `netted` pair, and of a payment held in part whose Storno takes all of it back, are pinned (or
        deferred) as a pair. What `pin` lets a statement freeze deferred is a credit; a take-back found here is a statement
        finalized against that rule (the invariant names it)."""
        pinned: set[uuid.UUID] = set()
        deferred: dict[uuid.UUID, Statement] = {}
        if not statement.placed:
            return pinned, deferred
        older_chain = self.correction_of_older_chain(statement)
        others = self.others(statement.period)
        here = {e.movement_id for e in statement.entries or ()}
        for entry in statement.entries or ():
            movement = self.rows.get(entry.movement_id) if entry.movement_id is not None else None
            if movement is None or entry.role not in (KEPT, TAKEN_BACK, NETTED):
                continue
            if entry.role == NETTED:
                if movement.reverses_id is None:        # a pair this statement holds both halves of is pinned (or deferred) as one
                    unit = self.unit_of(movement)
                    try:
                        self.unit_parts(movement.owner_profile_id, unit, others, credit=True)
                        pinned |= unit
                    except Unknown as unknown:
                        deferred.update(dict.fromkeys(unit, unknown.refusal.statement))
                continue
            if movement.reverses_id is None and movement.reversed_by_id in here:
                continue                    # a payment whose Storno is here is pinned with it
            unit = self.unit_of(movement)
            mixed = entry.role == TAKEN_BACK and movement.reverses_id in here
            storno = self.rows.get(movement.reversed_by_id) if entry.role == KEPT else None
            try:
                if storno is not None and not self._held_by_others_of(others, storno):
                    continue
                self.unit_parts(movement.owner_profile_id, unit, others, credit=entry.role != TAKEN_BACK)
            except Unknown as unknown:
                deferred[movement.id] = unknown.refusal.statement
                continue
            pinned |= unit & here if mixed else {movement.id}
        return pinned, deferred

    def deferred_of(self, statement: Statement) -> set[uuid.UUID]:
        """The movements that an m4.19.0 correction of an older chain holds by its own rule (`pins_of`)."""
        return set(self.pins_of(statement)[1])

    def pending(self) -> None:
        """R4, one rule over every deferred unit of every standing statement: while an m4.19.0 correction of an older chain holds
        the credit of a unit by its own rule (deferred, `pin`, `pins_of`) because an older standing statement's part of it cannot
        be read (the other half, a split its ledger booked otherwise, a late row of several units, an amount not reproduced; both
        halves may be its own, a `netted` pair), every statement refuses except one that replaces a standing statement of an
        older engine: a correction of such a year is a step on the way out (it pins what it can read, defers a credit it cannot
        pin, and refuses a take-back it cannot pin, naming an older statement of an earlier period) and is never refused here. The refusal names, of all the older statements a deferred part cannot be read of, the first by period (one
        statement stands per period, so the order is total; its owner is the first by id among the owners of the units deferred for
        it). That statement is of an older engine, so its correction is one of those let through; once it stands, the deferrals are
        recomputed."""
        own = self.standing(self.period)
        if own is not None and not own.placed:
            return
        found = []
        for period in sorted(self.members):
            y = self.standing(period)
            if y is None or not y.placed or not self.correction_of_older_chain(y):
                continue
            for movement_id, unread in self.pins_of(y)[1].items():
                owner = self.rows[movement_id].owner_profile_id
                found.append((unread.period, str(owner), owner, unread))
        if found:
            _, _, owner, unread = min(found, key=lambda item: item[:2])
            raise RecordRefusal(R1, unread, owner_id=owner, reason=PENDING)

    def _t2(self, storno) -> Period:
        """The first period from the Storno's booking day on whose root is not of an older engine: none yet, or one that froze
        its parts (so a further correction of the root that took a pair back by decided repair (a) takes it back again)."""
        home = self.period_of(berlin_day(storno.booked_at))
        while True:
            root = self.root(home)
            if root is None or root.placed or self.froze_parts(root):
                return home
            home = self.next_period(home)

    def paid_only_take_backs(self, cash: Mapping[uuid.UUID, Decimal]) -> dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]]:
        """A Storno this statement holds no cash of that it takes back all the same (decided repair (a)): an older statement took
        it back in cash only, floored by its cover, and the paid and levy of the pair over the other statements are not nothing.
        Returns, per such Storno, the parts the others hold of its unit (the entry takes them negated).

        All of these hold: another standing statement counts the payment or its Storno; their cash of the pair nets to nothing and
        they do not both sit in one statement (a pair netted inside one statement credited nothing); the paid or levy of the pair
        over them is not nothing; and either this chain counts the Storno or this period is the first from its booking day whose
        root is not older while every statement holding the pair is older. Parts that cannot be read refuse (no deferral)."""
        others = self.others()
        found: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]] = {}
        for storno in sorted(self.rows.values(), key=lambda m: str(m.id)):
            payment = self.rows.get(storno.reverses_id) if storno.reverses_id is not None else None
            if payment is None or storno.id in cash or storno.booked_at is None:
                continue
            holders = [x for x in others if self.counts(x, payment) or self.counts(x, storno)]
            if not holders:
                continue
            if not (storno.id in self._counted_ids or (self._t2(storno) == self.period and all(not x.placed for x in holders))):
                continue
            held = [(self.amount(x, payment) if self.counts(x, payment) else ZERO,
                     self.amount(x, storno) if self.counts(x, storno) else ZERO) for x in holders]
            if sum((a + b for a, b in held), ZERO) != 0 or (len(held) == 1 and held[0][0] != 0 and held[0][1] != 0):
                continue
            try:
                parts = self.unit_parts(storno.owner_profile_id, self.unit_of(storno), others)
            except Unknown as unknown:
                raise unknown.refusal from None
            if parts[0] or parts[1]:
                found[storno.id] = parts
        return found

    # ------------------------------------------------------------------ counter-entries (#1120)
    def _period_ending(self, day: date) -> Period:
        return next((p for p in self.periods if p[1] == day), (date.min, day))

    def _late_rows(self, statement: Statement) -> list[tuple[uuid.UUID, frozenset, Decimal, Period]]:
        """The late split rows a statement's ledger holds, attributed to the movements they belong to: an older ledger's rows as
        `late_attribution` gives them, an m4.19.0 ledger's the rows of an older member it kept (`Ledger.kept`, one unit each)."""
        if not statement.placed:
            return self.late_attribution(statement)
        kept = statement.ledger.kept if statement.ledger is not None else ()
        return [(owner, self.unit_of(self.rows[payment]) if payment in self.rows else frozenset({payment}), taken,
                 self._period_ending(day)) for owner, day, payment, taken in kept]

    def _payment_of(self, unit: frozenset[uuid.UUID]) -> uuid.UUID:
        """The payment of a unit (the movement that reverses none); a unit of an unknown movement is named by its smallest id."""
        return next((m for m in sorted(unit, key=str) if m in self.rows and self.rows[m].reverses_id is None), min(unit, key=str))

    def _countered(self) -> set[tuple[uuid.UUID, date, uuid.UUID, date]]:
        """The late rows a standing m4.19.0 ledger of another chain has countered already, each (owner, the day of the row, the
        payment of its unit, the end of the period of the statement whose ledger holds it): two older ledgers may each hold a row
        of one unit for one period, and each is countered on its own."""
        return {key for x in self.others() if x.placed and x.ledger is not None for key in x.ledger.countered}

    def counters(self, entries: Iterable, pinned: set) -> list[tuple[uuid.UUID, Period, uuid.UUID, Decimal, date]]:
        """The counter-entries („Gegenbuchung“) the draft books (decided repairs, owner decisions of 2026-12-03 and 2026-12-06):
        a late split row of exactly one unit that another standing statement's ledger holds and that is not anchored there
        (`anchored`: a #907 transition year counted the unit itself, its row is part of the unit's `out`), where the draft holds a
        pinned (`pinned`) or `carried` entry of that unit and no standing m4.19.0 ledger of another chain counters it already.
        The pin and the split of the draft are computed as if the row did not exist (`unit_parts` does not read it), so the
        counter-entry takes it back out of the reserve: each is (owner, the period the row corrects, the payment of the unit,
        what the row took out of the reserve, which the counter-entry books back, and the end of the period of the statement whose
        ledger holds the row; a row is countered once, `_countered`). A row of several units that a `carried`
        entry meets refuses (R1, „mehrerer Zahlungen in einem Betrag“) naming its statement, whose m4.19.0 correction drops it; a
        pinned entry never meets one here (its pin reads the row and refuses or defers first)."""
        countered = self._countered()
        found: list[tuple[uuid.UUID, Period, uuid.UUID, Decimal, date]] = []
        seen: set = set()
        others = self.others()
        for entry in entries:
            if entry.movement_id is None or entry.movement_id not in self.rows:
                continue
            carried = entry.role == "carried"
            if not carried and entry.movement_id not in pinned:
                continue
            unit = self.unit_of(self.rows[entry.movement_id])
            for x in others:
                for owner, listed, taken, period in self._late_rows(x):
                    if owner != entry.owner_profile_id or not listed & unit:
                        continue
                    if not listed <= unit:
                        if carried and not x.placed:
                            raise RecordRefusal(R1, x, owner_id=owner, reason=ROW)
                        continue
                    if not x.placed and self.anchored(x, unit):
                        continue
                    key = (owner, period[1], self._payment_of(unit), x.period_end)
                    if key in countered or key in seen:
                        continue
                    seen.add(key)
                    found.append((owner, period, key[2], taken, x.period_end))
        return found

    def kept(self) -> list[tuple[uuid.UUID, Period, uuid.UUID, Decimal, date]]:
        """The late rows of the member a correction replaces that it keeps (continuity, like its cash rows): those of exactly one
        unit that a standing m4.19.0 ledger of another chain counters; a row nobody counters is dropped (the correction computes
        the unit by its own rule), and so is one of several units. Each as `counters` gives it; the row takes it out again."""
        replaced = self.standing(self.period) if self.chain is not None else None
        if replaced is None:
            return []
        countered = self._countered()
        found = []
        for owner, listed, taken, period in self._late_rows(replaced):
            if not listed:
                continue
            unit = self.unit_of(self.rows[next(iter(sorted(listed, key=str)))]) if any(m in self.rows for m in listed) else listed
            if not listed <= unit:
                continue
            key = (owner, period[1], self._payment_of(unit), replaced.period_end)
            if key in countered:
                found.append((owner, period, key[2], taken, replaced.period_end))
        return found

    def older_holders(self, movement) -> list[Statement]:
        """The standing older statements of the other chains that hold a cash of the movement (R2 of the ledger: an older record
        that holds a movement no standing ledger lists)."""
        found = []
        for x in self.others():
            if not x.placed and self.counts(x, movement):
                try:
                    if self.amount(x, movement) != 0:
                        found.append(x)
                except RecordRefusal:
                    found.append(x)
        return found

    def _split_unread(self, statement: Statement, owner: uuid.UUID) -> bool:
        """The split an older ledger booked for its own period is not what the split rule gives over what its statement holds of
        the owner (an assigned-month record beside its value-date ledger): what it took out of the reserve for a share it does
        not hold is unknown. A statement that froze its parts, or whose ledger is not known, is read by its record."""
        if statement.placed or self.froze_parts(statement) or statement.ledger is None:
            return False
        if statement.entries is not None:
            items = [(e.owner_profile_id, e.movement_id, e.type, e.role, e.cash, e.paid, e.levy) for e in statement.entries]
        else:
            items = self._derived(statement)
        mine = [item for item in items if item[0] == owner]
        rule = self._split_rule(statement, owner, mine)
        return rule is None or sum(rule[1].values(), ZERO) != statement.ledger.split.get(owner, ZERO)

    def unread_listings(self, entries: Iterable, pinned: set) -> None:
        """R1 (parts, #1120): a `carried` entry that this statement counts by its own rule (repair (b)) while an older ledger of
        another chain listed its reserve cash in its own period, whose statement does not hold it and whose split cannot be read
        for the owner (`_split_unread`): that split may have taken the movement out of the reserve already, which the split of
        this statement would do a second time. The statement refuses, naming the older statement; its correction computes the
        movement by the rule of the new engine."""
        others = [x for x in self.others() if not x.placed]
        for entry in entries:
            if entry.role != "carried" or entry.movement_id in pinned or entry.movement_id not in self.rows:
                continue
            movement = self.rows[entry.movement_id]
            if movement.payment_type == LEVY or (movement.payment_type == HAUSGELD and not self.lam_of(movement.id)):
                continue
            for x in others:
                if not (x.period_start <= movement.value_date <= x.period_end) or x.ledger is None \
                        or movement.id not in x.ledger.lam or self.holdings(x)[0].get(movement.id, ZERO) != 0:
                    continue
                if self._split_unread(x, entry.owner_profile_id):
                    raise RecordRefusal(R1, x, owner_id=entry.owner_profile_id, reason=PARTS)
