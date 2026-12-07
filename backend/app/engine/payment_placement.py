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
  later period by that root's engine, in the first later period whose root counts it or that has no finalized statement.
- *Cash*: `s(m)` minus what the standing statements of the other chains of the reserve hold of it (the Storno takes back
  what they and this statement hold of its payment). A remainder outside `[0, s]` refuses.

Amounts of older statements are read only for a movement they count by facts and only where their frozen figures are
reproduced: m4.18.0 and later by their stored record, m4.4.0 to m4.17.x by the rule of their engine as `reproduce_record`
(the transition arithmetic of `payment_transition`) gives it, a statement before m4.4.0 by the assigned month where that
gives the typed-in figure. A movement a statement does not count is held at 0, never unknown.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.engine.payment_transition import (
    LEVY, _reaches_past, assigned_to_period, credited_by_assigned_month,
)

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

R1, R6, R7 = "weg_older_statement_correction_required", "weg_previous_year_payments_mismatch", "weg_previous_year_payments_unknown"
LEVY_WITHOUT_BLOCK = "levy"
REMAINDER = "remainder"

Period = tuple[date, "date | None"]    # (start, end); the end is None for a period that no statement names


def engine_version(text: str | None) -> tuple[int, ...] | None:
    """The three components of "m<major>.<minor>.<patch>"; a missing or unparseable version is unknown."""
    try:
        parts = tuple(int(part) for part in (text or "").removeprefix("m").split("."))
    except ValueError:
        return None
    return parts + (0,) * (3 - len(parts))


class RecordRefusal(Exception):
    """A statement cannot be placed on top of an older one; `statement` is the one to correct first.

    `code` is R6 (an amount of an m4.4.0 to m4.17.x statement that its engine's rule does not reproduce, or a remainder
    outside `[0, s]`, `reason` REMAINDER), R7 (the same before m4.4.0) or R1 (a late Sonderzahlung of a year without levy
    block, `reason`). `field` (`paid_advances` or `levy_paid`) and `owner_id` say which frozen figure R6 and R7 found
    unreproduced.
    """

    def __init__(self, code: str, statement: "Statement", *, field: str | None = None, owner_id=None, reason: str | None = None):
        super().__init__(code)
        self.code, self.statement, self.field, self.owner_id, self.reason = code, statement, field, owner_id, reason


@dataclass(frozen=True, eq=False)
class Statement:
    """A finalized WEG statement as the placement reads it: when, by which engine, and what it froze.

    `paid` (the paid Hausgeld including the covered reserve share), `plan_soll` (the Soll the cover is capped by) and
    `levy_paid` are what its payload froze per owner: an owner missing from `paid` was not on the statement, and one
    missing from `plan_soll` or `levy_paid` had none; `paid` is None when the payload froze none (nothing to compare).
    `entries` is its frozen payment record (m4.18.0 and later), `transition` the period of the year before that counted by
    the assigned month when its payload holds `inputs.payment_transition` (#907), `chain` the id of the root of its chain
    (a statement and its corrections) and `unit_owners` what `CoverageDeclarationRepository.unit_owners` says of its period
    (read only for an engine that counted by value date before m4.18.0). Compared by identity.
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
    cash_of: dict[uuid.UUID, Decimal] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self):
        cash: dict[uuid.UUID, Decimal] = {}
        for entry in self.entries or ():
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
    both come from `payment_record` (which imports this module).
    """

    def __init__(
        self, rows: Sequence, statements: Iterable[Statement], period: Period, chain: uuid.UUID | None, *,
        reproduce: Callable, unreproduced: Callable,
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

    def others(self) -> list[Statement]:
        """The standing statements of the other chains of the reserve: one per period but this statement's own."""
        return [s for period in sorted(self.members) if period != self.period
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
        statement that does not list the payer closes his payment as well and credits it to nobody (`credit`, `Statement.lists`).

        `credit` asks whether the statement *credited* the movement, which is what a take-back (`credited_before`) and a transition
        year that leaves out what the year before credited (below, `left_out`) must read; without it the question is whether the
        statement closed the movement, which is what the late step (`closes`) reads.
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
        past its period is counted in part by an assigned-month statement, and the rest belongs to the next period)."""
        if not self.counts(statement, movement):
            return False
        if statement.has_record or statement.version >= BY_VALUE_DATE_FROM or movement.payment_type == LEVY:
            return True
        return not _reaches_past(movement, movement.payment_type, statement.period_end)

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
                    if standing is not None and not standing.placed and self.counts(standing, movement):
                        return later
        if root is not None and not self.closes(root, movement):
            home = self.next_period(home)
            while True:
                root = self.root(home, at)
                if root is None or self.closes(root, movement):
                    return home
                home = self.next_period(home)
        return home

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
        period, finalized after it, counted the movement in its own period (m4.19.0: its target as of its finalization, and
        that chain's standing statement holds less than all of it; older: the transition year that read `older` and left
        the movement out)."""
        for period, chain_members in self.members.items():
            if period == older.period:
                continue
            standing = self.standing(period)
            if standing is None:
                continue
            if standing.placed:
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
        others = self.others()
        held: dict[uuid.UUID, Decimal] = {}
        cash: dict[uuid.UUID, Decimal] = {}
        ordered = sorted(self.rows.values(), key=lambda m: (m.reverses_id is not None, m.value_date, str(m.id)))
        for movement in ordered:
            if not self.counted(movement):
                continue
            mine = signed(movement)
            held[movement.id] = self.held_by_others(movement, others)
            if movement.reverses_id is None:
                remainder = mine - held[movement.id]
            else:
                payment = self.rows.get(movement.reverses_id)
                payment_held = held.get(payment.id) if payment is not None and payment.id in held else (
                    self.held_by_others(payment, others) if payment is not None else ZERO)
                remainder = -(payment_held + cash.get(movement.reverses_id, ZERO)) - held[movement.id]
            if remainder != 0 and (remainder * mine < 0 or abs(remainder) > abs(mine)):
                raise RecordRefusal(R6, self._holder(movement, others), field=(
                    "levy_paid" if movement.payment_type == LEVY else "paid_advances"), owner_id=movement.owner_profile_id,
                    reason=REMAINDER)
            if remainder != 0:
                cash[movement.id] = remainder
        return cash, held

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
