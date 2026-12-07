"""An in-memory property whose WEG statements are finalized by the record placement of `app.engine.payment_record` (#1118).

A `World` holds the booked owner movements of one property and the finalized statements of its reserve as the placement
reads them (`app.engine.payment_placement.Statement`): the guard rows of `weg_record_rows` replay their events on it, and
the property test (`test_weg_record_property.py`) drives it with random events. Time is a clock the events advance; a year
is a calendar year. Nothing here knows an expected figure: it only finalizes statements the way the engines did.

The engine of a finalization is a label. `m4.19.0` and `m4.18.0` place by `build_payment_record` (the record is frozen with
the statement); an older engine freezes only figures, computed by the arithmetic of its own rule as `reproduce_record` gives
it (a value-date engine from m4.12.0 with the transition after a year counted by the assigned month, #907; an assigned-month
engine before; before m4.10.0 without a levy block; before m4.4.0 with a figure that is typed in, which `typed` makes
unreproducible). The statements of real older code come from `tests/weg_older` and are loaded by the database rows.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace


from app.engine.payment_placement import RecordRefusal, Statement, engine_version
from app.engine.payment_record import build_payment_record, covered_reserve, reproduce_record
from app.engine.payment_transition import credited_before
from tests.weg_record_clock import at

D = Decimal
HAUSGELD, RESERVE, LEVY = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"
KIND = {"H": HAUSGELD, "R": RESERVE, "S": LEVY}
# The engine labels: m4.19.0 (placement, never drops a credit), m4.18.0 (placement, a record), m4.17.0 (value date, a
# transition after an assigned-month year, no record), m4.10.0 (assigned month with levy block), m4.4.0 (assigned month, no
# levy block), m4.3.0 (figure typed in).
LABELS = ("m4.19.0", "m4.18.0", "m4.17.0", "m4.10.0", "m4.4.0", "m4.3.0")
ZERO = D("0.00")


@dataclass
class Member:
    """One run of a chain: a draft or a finalized statement, in the order the chain was made."""

    year: int
    index: int                       # 0 = root, 1 = first correction, ...
    created_at: datetime | None
    statement: Statement | None = None
    figures: dict = field(default_factory=dict)

    @property
    def final(self) -> bool:
        return self.statement is not None


class World:
    OWNERS = ("o", "b")

    def __init__(self, *, soll=None, pr1: bool = True, owns_from=None):
        self.rows: dict[str, SimpleNamespace] = {}
        self.chains: dict[int, list[Member]] = {}
        self.soll = soll or {}           # year -> {owner: Soll} (default 12.000, or the `soll` of the world)
        self.owner_ids = {name: uuid.UUID(int=0xABC0 + i) for i, name in enumerate(self.OWNERS)}
        self.clock = at("2020-01-01")
        self._counter = 0
        self.pr1 = pr1                   # from PR #1068 on the transition year reads the standing member of the year before
        self.owns_from = owns_from or {}  # owner -> first year he holds a unit: an assigned-month statement of an earlier year
                                          # does not list him (no Soll, no figure), so it credits him nothing of what he paid
        self.typed_next = False          # the next older finalization freezes a figure its rule does not give
        self.refusals: list[tuple[int, RecordRefusal]] = []
        self.typed_ids: set = set()      # the older statements whose frozen figure is typed in (their rule does not give it)

    # ------------------------------------------------------------------ bookings
    def _id(self, tag: str) -> uuid.UUID:
        self._counter += 1
        return uuid.uuid5(uuid.NAMESPACE_URL, f"{tag}/{self._counter}")

    def tick(self, when: str | datetime | None) -> datetime:
        moment = when if isinstance(when, datetime) else at(when) if when else self.clock + timedelta(minutes=1)
        assert moment >= self.clock, f"time goes forward: {moment} < {self.clock}"
        self.clock = moment
        return moment

    def book(self, name: str, kind: str, amount, value_date: str, when: str | datetime | None = None, *,
             owner: str = "o", direction: str = "IN", assigned: tuple | None = ...):
        """Book a payment; `assigned` is (year, month) (month may be None); by default the month of the value date."""
        moment = self.tick(when)
        day = date.fromisoformat(value_date)
        if assigned is ...:
            assigned = (day.year, day.month)
        year, month = assigned if assigned else (None, None)
        row = SimpleNamespace(
            id=self._id(name), owner_profile_id=self.owner_ids[owner], payment_type=KIND[kind], direction=direction,
            amount=D(str(amount)).quantize(D('0.01')), period_year=year, period_month=month, value_date=day, status="booked", booked_at=moment,
            reversed_by_id=None, reverses_id=None)
        assert name not in self.rows, name
        self.rows[name] = row
        return row

    def storno(self, name: str, when: str | datetime | None = None, *, as_name: str | None = None):
        original = self.rows[name]
        moment = self.tick(when)
        row = SimpleNamespace(
            id=self._id("storno-" + name), owner_profile_id=original.owner_profile_id, payment_type=original.payment_type,
            direction="OUT" if original.direction == "IN" else "IN", amount=original.amount, period_year=original.period_year,
            period_month=original.period_month, value_date=original.value_date, status="booked", booked_at=moment,
            reversed_by_id=None, reverses_id=original.id)
        original.reversed_by_id = row.id
        self.rows[as_name or name + "'"] = row
        return row

    def names(self) -> dict[uuid.UUID, str]:
        return {row.id: name for name, row in self.rows.items()}

    # ------------------------------------------------------------------ statements
    def period(self, year: int) -> tuple[date, date]:
        return date(year, 1, 1), date(year, 12, 31)

    def members(self, year: int) -> list[Member]:
        return self.chains.setdefault(year, [])

    def listed(self, name: str, year: int) -> bool:
        """The roster of an assigned-month statement of `year` names the owner (a value-date engine names every payer)."""
        return self.owns_from.get(name, 0) <= year

    def standing(self, year: int) -> Member | None:
        finals = [m for m in self.chains.get(year, []) if m.final]
        return finals[-1] if finals else None

    def draft(self, year: int) -> Member | None:
        members = self.chains.get(year, [])
        return members[-1] if members and not members[-1].final else None

    def correct(self, year: int, when=None) -> Member:
        """Create the correction draft of the standing statement of `year` (the pointer of the corrected run is set now)."""
        assert self.draft(year) is None and self.standing(year) is not None, year
        member = Member(year, len(self.members(year)), self.tick(when))
        self.members(year).append(member)
        return member

    def discard(self, year: int) -> None:
        draft = self.draft(year)
        assert draft is not None and draft.index > 0
        self.members(year).pop()

    def statements(self, *, exclude: Member | None = None) -> list[Statement]:
        return [m.statement for members in self.chains.values() for m in members if m.final and m is not exclude]

    def _previous(self, year: int) -> Statement | None:
        """The statement of the year before that a value-date engine reads as its predecessor (it counted by the assigned
        month): the standing member since PR #1068, before it the member no correction draft points at."""
        members = [m for m in self.chains.get(year - 1, []) if m.final]
        if not members:
            return None
        if not self.pr1 and self.draft(year - 1) is not None:
            return None
        found = members[-1].statement
        return found if found.by_assigned_month else None

    def compute(self, year: int, *, engine: str = "m4.19.0", when=None):
        """The record of the statement of `year` as its draft would show it now (a root, or the next member of its chain)."""
        members = self.members(year)
        draft = members[-1] if members and not members[-1].final else None
        chain = members[0].statement.chain if members and members[0].final else None
        previous = self._previous(year)
        start, end = self.period(year)
        plan = {self.owner_ids[o]: D(str(self.soll.get(year, {}).get(o, 12000))) for o in self.OWNERS}
        return build_payment_record(
            list(self.rows.values()), start, end, statements=self.statements(exclude=draft), chain=chain,
            previous=previous if engine not in ("m4.19.0", "m4.18.0") or previous is not None else None, plan_soll=plan,
            unit_owners={self.owner_ids[o]: True for o in self.OWNERS})

    def finalize(self, year: int, when=None, *, engine: str = "m4.19.0") -> Member | None:
        """Finalize the draft statement of `year` (made now if there is none) with an engine; None where it refuses."""
        main = engine.startswith("m4.18.0@")      # a statement frozen by `main` (the record of m4.18.0 by the arithmetic of #907)
        engine = "m4.18.0" if main else engine
        assert engine in LABELS, engine
        moment = self.tick(when)
        members = self.members(year)
        member = members[-1] if members and not members[-1].final else None
        if member is None:
            assert not members, f"{year} is finalized: correct it first"
            member = Member(year, 0, None)
        start, end = self.period(year)
        previous = self._previous(year)
        plan = {self.owner_ids[o]: D(str(self.soll.get(year, {}).get(o, 12000))) for o in self.OWNERS}
        owners = {self.owner_ids[o]: True for o in self.OWNERS}
        version = engine_version(engine)
        chain = members[0].statement.chain if members and members[0].final else None
        rows = list(self.rows.values())
        try:
            if main:
                record = reproduce_record(rows, start, end, previous=previous, plan_soll=plan, unit_owners=owners)
                entries, paid, levy = record.entries, record.paid_by_owner(), record.levy_by_owner()
                transition = (previous.period_start, previous.period_end) if previous is not None else None
            elif version >= (4, 18, 0):
                record = build_payment_record(
                    rows, start, end, statements=self.statements(exclude=member), chain=chain, previous=previous,
                    plan_soll=plan, unit_owners=owners)
                entries = record.entries
                paid, levy = record.paid_by_owner(), record.levy_by_owner()
                transition = (previous.period_start, previous.period_end) if previous is not None else None
            elif version >= (4, 12, 0):
                record = reproduce_record(rows, start, end, previous=previous, plan_soll=plan, unit_owners=owners)
                entries, paid, levy = None, record.paid_by_owner(), record.levy_by_owner()
                transition = (previous.period_start, previous.period_end) if previous is not None else None
            else:
                entries, transition = None, None
                paid, levy = {}, {}
                probe = SimpleNamespace(period_start=start, period_end=end, finalized_at=moment,
                                        credited_levy_payments=version >= (4, 10, 0))
                for name in self.OWNERS:
                    owner = self.owner_ids[name]
                    if not self.listed(name, year):
                        continue
                    mine = [r for r in rows if r.owner_profile_id == owner]
                    hausgeld, reserve = credited_before(mine, HAUSGELD, probe), credited_before(mine, RESERVE, probe)
                    paid[owner] = hausgeld + covered_reserve(hausgeld, reserve, plan[owner])
                    levy[owner] = credited_before(mine, LEVY, probe)
        except RecordRefusal as refusal:
            self.refusals.append((year, refusal))
            return None
        typed = version < (4, 18, 0) and self.typed_next
        if typed:
            first = next(iter(owners))
            paid[first] = paid.get(first, ZERO) + D("1.00")
            self.typed_next = False
        roster = {o: paid.get(o, ZERO) for n, o in self.owner_ids.items() if version >= (4, 12, 0) or self.listed(n, year)}
        statement = Statement(
            start, end, moment, engine, paid=roster, plan_soll={o: v for o, v in plan.items() if o in roster},
            levy_paid={o: v for o, v in levy.items() if v}, id=uuid.uuid5(uuid.NAMESPACE_URL, f"run/{year}/{member.index}"),
            chain=(members[0].statement.chain if members and members[0].final
                   else uuid.uuid5(uuid.NAMESPACE_URL, f"run/{year}/0")),
            entries=entries, transition=transition, unit_owners=owners if (4, 12, 0) <= version < (4, 18, 0) else None)
        if typed:
            self.typed_ids.add(statement.id)
        member.statement = statement
        if not members or member is not members[-1]:
            members.append(member)
        return member

    # ------------------------------------------------------------------ reading
    def shown(self, year: int, index: int | None = None):
        """(entries by payment name as (role, cash), paid, levy) of the standing statement of a year, or the member `index`."""
        members = self.chains[year]
        member = members[index] if index is not None else self.standing(year)
        names = self.names()
        entries = {names.get(e.movement_id, "rounding"): (e.role, e.cash) for e in member.statement.entries}
        owner = self.owner_ids["o"]
        return entries, member.statement.paid[owner], member.statement.levy_paid.get(owner, ZERO)

