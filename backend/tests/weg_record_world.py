"""An in-memory property whose WEG statements are finalized by the record placement of `app.engine.payment_record` (#1118).

A `World` holds the booked owner movements of one property and the finalized statements of its reserve as the placement
reads them (`app.engine.payment_placement.Statement`): the guard rows of `weg_record_rows` replay their events on it, and
the property test (`test_weg_record_property.py`) drives it with random events. Time is a clock the events advance; a year
is a calendar year unless the world is given the `periods` of a short fiscal year (#1122). Nothing here knows an expected figure: it only finalizes statements the way the engines did.

The reserve ledger of an older engine is modelled as `main` books it (`older_ledger`): the cash row of every payment of its window,
the split correction of its own period and, for a period before it whose payments it lists late, a late split row; what the parts
of a record read of it (`app.engine.payment_placement.Ledger`) is frozen with each statement. A year has a plan reserve part
(`plan`, a fraction of the Hausgeld): the reserve cash of a Hausgeld payment (`lam`) is that part of it, and the planned
reserve contribution of an owner that part of his Soll.

The engine of a finalization is a label. `m4.19.0` and `m4.18.0` place by `build_payment_record` (the record is frozen with
the statement); an older engine freezes only figures, computed by the arithmetic of its own rule as `reproduce_record` gives
it (a value-date engine from m4.12.0 with the transition after a year counted by the assigned month, #907; an assigned-month
engine before; before m4.10.0 without a levy block; before m4.4.0 with a figure that is typed in, which `typed` makes
unreproducible). The statements of real older code come from `tests/weg_older` and are loaded by the database rows.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace


from app.engine.payment_placement import Ledger, RecordRefusal, Statement, cents, engine_version
from app.engine.payment_record import build_payment_record, covered_reserve, reproduce_record
from app.engine import reserve_ledger
from app.engine.reserve_ledger import Booked, reserve_contribution_correction
from app.repositories.weg_payment_year_repo import ledger_facts
from app.engine.payment_transition import credited_before
from tests.weg_record_clock import at

D = Decimal
HAUSGELD, RESERVE, LEVY, WITHDRAWAL = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG", "RUECKLAGENENTNAHME"
KIND = {"H": HAUSGELD, "R": RESERVE, "S": LEVY, "W": WITHDRAWAL}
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

    def __init__(self, *, soll=None, pr1: bool = True, owns_from=None, plan=None, former=(), soll_cor=None, periods=None):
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
        self.plan = plan or {}           # year -> the plan reserve part of the Hausgeld (a Fraction; default none)
        self.former = set(former)        # owners that hold no unit and have no Soll, whose shares are credited in full (#917)
        self.soll_cor = soll_cor or {}   # year -> the Soll that a correction of it has (the plan was corrected after the statement)
        self.periods = periods or {}     # year -> (start, end) of a statement whose period is not the calendar year of its name (#1122)
        self.ledgers: dict = {}          # statement id -> the rows its older ledger booked
        self.ledger_rows: dict = {}      # statement id -> the rows its m4.19.0 ledger booked (`record_ledger`)
        self.corrections: dict = {}      # statement id -> the `opening_corrections` of its m4.19.0 ledger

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
        """Book a payment; `assigned` is (year, month) (month may be None); by default the month of the value date. A withdrawal
        (`W`) is paid out of the reserve and names no owner."""
        moment = self.tick(when)
        day = date.fromisoformat(value_date)
        if assigned is ...:
            assigned = (day.year, day.month)
        year, month = assigned if assigned else (None, None)
        if kind == "W":
            direction = "OUT"
        row = SimpleNamespace(
            id=self._id(name), owner_profile_id=None if kind == "W" else self.owner_ids[owner], payment_type=KIND[kind],
            direction=direction,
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
        return self.periods.get(year) or (date(year, 1, 1), date(year, 12, 31))

    def members(self, year: int) -> list[Member]:
        return self.chains.setdefault(year, [])

    def listed(self, name: str, year: int) -> bool:
        """The roster of an assigned-month statement of `year` names the owner (a value-date engine names every payer)."""
        return self.owns_from.get(name, 0) <= year

    # ------------------------------------------------------------------ reserve cash and the ledger of an older engine
    def f(self, year: int) -> Fraction:
        return Fraction(self.plan.get(year, 0))

    def lam(self, row) -> Decimal:
        """The reserve cash of a Hausgeld payment or Storno (the negated share of its payment): the payment times the planned reserve
        contribution of its owner over his Soll, rounded to the cent (`reserve_hausgeld_share`); the planned reserve contribution
        is itself a cent amount (the plan part of the Soll rounded)."""
        if row.payment_type != HAUSGELD:
            return ZERO
        original = row if row.reverses_id is None else next(r for r in self.rows.values() if r.id == row.reverses_id)
        name = next(n for n, i in self.owner_ids.items() if i == original.owner_profile_id)
        year = original.value_date.year
        soll = self.soll_of(name, year)
        if soll == 0:
            return ZERO
        planned = cents(Fraction(soll) * self.f(year))
        share = cents(Fraction(original.amount) * Fraction(planned) / Fraction(soll))
        return share if row.reverses_id is None else -share

    def lam_map(self) -> dict:
        return {r.id: self.lam(r) for r in self.rows.values() if r.payment_type == HAUSGELD}

    def soll_of(self, name: str, year: int, index: int = 0) -> Decimal:
        if name in self.former:
            return ZERO
        return D(str(self.soll_cor[year] if index and year in self.soll_cor else self.soll.get(year, {}).get(name, 12000)))

    def unit_owners(self) -> dict:
        return {self.owner_ids[n]: n not in self.former for n in self.OWNERS}

    def planned(self, year: int, owners) -> dict:
        """The planned reserve contribution per owner of a year: the plan reserve part of his Soll."""
        return {o: cents(Fraction(plan) * self.f(year)) for o, plan in owners.items()}

    def _history(self, year: int, member) -> list:
        """The statements the ledger of `year` reads as its history, newest period first: the standing member of each earlier
        year since PR #1068, before it the newest member of a chain that no correction was created for."""
        found = []
        for y in sorted(self.chains, reverse=True):
            if y >= year:
                continue
            members = self.chains[y]
            if self.pr1:
                x = self.standing(y)
            else:
                x = members[-1] if members and members[-1].final else None
            if x is not None and x is not member:
                found.append(x)
        return found

    def older_ledger(self, year: int, version: tuple, plan: dict, member, credited=None) -> tuple[Ledger, list]:
        """What the reserve ledger of `year` books as `main` does (m4.10.0 and later with the split correction; v0.4.0 and before
        none): a cash row per payment of its window, the split correction of its own period, a late split row for each earlier
        period whose payments it lists late. `credited` is what a statement of m4.17.0 credits in full of the reserve shares of a payer
        without a unit (#917, per owner): what it credits beyond the shares of its own period it caught up from an earlier year, and
        the ledger takes it out of the reserve by one more row of the split (as far as the reserve still holds the payer's shares).
        Returns the facts a reader needs (`Ledger`) and the rows (for the ledgers after it)."""
        split_on = version >= (4, 10, 0)
        rows_all = list(self.rows.values())
        hist = self._history(year, member)
        frozen = {mid: (owner, amount) for x in hist for (mid, owner, amount, kind) in self.ledgers.get(x.statement.id, ())
                  if mid is not None}
        years = {x.year for x in hist}
        start = min(years, default=year)
        selected = [m for m in rows_all if m.payment_type in (HAUSGELD, RESERVE, WITHDRAWAL) and start <= m.value_date.year <= year
                    and (m.value_date.year == year or (m.id not in frozen and m.value_date.year in years))]
        rows, listed = [], set()
        hausgeld_cash, reserve_cash, contribution = defaultdict(lambda: ZERO), {}, defaultdict(lambda: ZERO)
        late_shares = {}
        for m in selected:
            actual = self.lam(m) if m.payment_type == HAUSGELD else (m.amount if m.direction == "IN" else -m.amount)
            amount = m.amount if m.direction == "IN" else -m.amount
            late = m.value_date.year < year
            if m.payment_type == WITHDRAWAL:
                rows.append((m.id, None, actual, "LATE_CASH" if late else "WITHDRAWAL"))
                continue
            if not late:
                if m.payment_type == RESERVE:
                    reserve_cash[m.owner_profile_id] = reserve_cash.get(m.owner_profile_id, ZERO) + amount
                else:
                    hausgeld_cash[m.owner_profile_id] += amount
                    contribution[m.owner_profile_id] += actual
            rows.append((m.id, m.owner_profile_id, actual, "LATE_CASH" if late else "CONTRIBUTION"))
            if late:
                late_shares[m.id] = actual
                listed.add(m.id)
        planned = self.planned(year, plan)
        if split_on:
            corrections = {}
            for owner, reserve in reserve_cash.items():
                if owner in self.former_ids() and version >= (4, 17, 0):
                    corrections[owner] = reserve       # a payer credited in full (#917): what he paid in the period leaves the reserve
                elif owner in plan:
                    corrections[owner] = reserve_contribution_correction(
                        hausgeld_cash[owner], reserve, plan[owner], contribution[owner], planned[owner])
            for owner in sorted(corrections, key=str):
                if corrections[owner]:
                    rows.append((None, owner, -corrections[owner], "CONTRIBUTION"))
            stored_rows = [(owner, amount, tag if isinstance(tag, int) else x.year) for x in hist
                           for (mid, owner, amount, tag) in self.ledgers.get(x.statement.id, ()) if mid is None]
            for x in hist:
                late_payments = [m for m in selected if m.value_date.year == x.year and m.payment_type != WITHDRAWAL]
                if not late_payments:
                    continue
                soll = {o: v for o, v in (x.statement.plan_soll or {}).items() if o not in self.former_ids()}
                states = {m.owner_profile_id: [ZERO, ZERO, ZERO] for m in late_payments if m.owner_profile_id in soll}
                for mid, (owner, amount) in frozen.items():
                    m = next((r for r in rows_all if r.id == mid), None)
                    if m is None or owner not in states or m.value_date.year != x.year:
                        continue
                    state = states[owner]
                    signed = m.amount if m.direction == "IN" else -m.amount
                    if m.payment_type == HAUSGELD:
                        state[0] += signed
                        state[2] += amount
                    else:
                        state[1] += signed
                new = {o: list(v) for o, v in states.items()}
                for m in late_payments:
                    if m.owner_profile_id in new:
                        state = new[m.owner_profile_id]
                        signed = m.amount if m.direction == "IN" else -m.amount
                        if m.payment_type == HAUSGELD:
                            state[0] += signed
                            state[2] += late_shares.get(m.id, ZERO)
                        else:
                            state[1] += signed
                for owner in sorted(states, key=str):
                    stored = -sum((a for (o, a, y) in stored_rows if o == owner and y == x.year), ZERO)
                    h, r, hs = new[owner]
                    wanted = reserve_contribution_correction(h, r, soll[owner], hs, self.planned(x.year, soll)[owner])
                    if stored - wanted:
                        rows.append((None, owner, stored - wanted, x.year))
            for owner, amount in sorted((credited or {}).items(), key=lambda item: str(item[0])):
                own = reserve_cash.get(owner, ZERO)
                caught_up = amount - own
                if caught_up > 0:
                    held = sum((m.amount if m.direction == "IN" else -m.amount for m in rows_all
                                if m.payment_type == RESERVE and m.owner_profile_id == owner and m.value_date.year < year), ZERO)
                    held += sum((a for x in hist for (mid, o, a, tag) in self.ledgers.get(x.statement.id, ())
                                 if mid is None and o == owner), ZERO)
                    deltas = sum((a for (mid, o, a, tag) in rows if mid is None and o == owner and isinstance(tag, int)), ZERO)
                    caught_up = min(caught_up, max(held + deltas, ZERO))
                    if caught_up:
                        rows.append((None, owner, -caught_up, "CATCH_UP"))
        opening = hist[0].statement.ledger.closing if hist else ZERO
        facts = Ledger(
            cash=self._cash_of(rows), opening=opening, closing=opening + sum((r[2] for r in rows), ZERO),
            planned=planned,
            split={o: -sum((a for (mid, owner, a, kind) in rows if mid is None and owner == o and kind in ("CONTRIBUTION", "CATCH_UP")),
                           ZERO)
                   for o in {owner for (mid, owner, _, kind) in rows if mid is None and kind in ("CONTRIBUTION", "CATCH_UP")}},
            late=tuple((owner, date(kind, 12, 31), -a) for (mid, owner, a, kind) in rows if mid is None and isinstance(kind, int)),
            late_listed=frozenset(listed))
        return facts, rows

    @staticmethod
    def _cash_of(rows) -> dict:
        """The reserve effect of the rows of an older ledger that name a movement, per movement."""
        cash: dict = {}
        for (mid, _, amount, _) in rows:
            if mid is not None:
                cash[mid] = cash.get(mid, ZERO) + amount
        return cash

    def booked(self, year: int, *, exclude=None) -> list:
        """The standing statements of the other years as the ledger of the record reads them (`Booked`)."""
        found = []
        for y in sorted(self.chains):
            if y == year:
                continue
            finals = [m for m in self.chains[y] if m.final and m is not exclude]
            if not finals:
                continue
            x = finals[-1].statement
            found.append(Booked(
                statement=x, ledger=x.ledger, placed=x.placed, finalized_at=x.finalized_at,
                root_finalized_at=finals[0].statement.finalized_at,
                members=tuple((m.statement.finalized_at, m.created_at or m.statement.finalized_at, m.statement.ledger.closing)
                              for m in finals)))
        return found

    def record_ledger(self, year: int, member, record, plan: dict) -> tuple[Ledger, list, Decimal]:
        """The reserve ledger of an m4.19.0 statement of `year` from its record (`record_ledger`): its facts, its rows and its
        `opening_corrections`."""
        start, end = self.period(year)
        own = [m.statement.ledger for m in self.chains.get(year, []) if m.final and m is not member]
        rows, opening, corrections = reserve_ledger.record_ledger(
            start=start, end=end, entries=record.entries, pinned=record.pinned, in_full=record.in_full,
            counters=record.counters, kept=record.kept, holders=record.holders, lam=self.lam_map(),
            movements=list(self.rows.values()), others=self.booked(year, exclude=member), members=own, counted=record.counted)
        planned = self.planned(year, plan)
        planned_rows = [{"kind": "PLANNED", "date": str(end), "amount": str(amount), "owner_profile_id": str(owner)}
                        for owner, amount in planned.items()]
        closing = opening + sum((D(r["amount"]) * (-1 if r["kind"] == "WITHDRAWAL" else 1) for r in rows
                                 if r["kind"] in ("CONTRIBUTION", "WITHDRAWAL", "LATE_CASH")), ZERO)
        return ledger_facts(planned_rows + rows, start, end, opening=opening, closing=closing), rows, corrections

    def compute_ledger(self, year: int) -> tuple[Ledger, list, Decimal]:
        """The reserve ledger of the statement of `year` as its draft would show it now (`compute`)."""
        members = self.members(year)
        draft = members[-1] if members and not members[-1].final else Member(year, len(members), None)
        plan = {self.owner_ids[o]: self.soll_of(o, year, draft.index) for o in self.OWNERS}
        return self.record_ledger(year, draft, self.compute(year), plan)

    def former_ids(self) -> set:
        return {self.owner_ids[n] for n in self.former}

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
        plan = {self.owner_ids[o]: self.soll_of(o, year, len(members) if draft is None else draft.index) for o in self.OWNERS}
        return build_payment_record(
            list(self.rows.values()), start, end, statements=self.statements(exclude=draft), chain=chain,
            previous=previous if engine not in ("m4.19.0", "m4.18.0") or previous is not None else None, plan_soll=plan,
            unit_owners=self.unit_owners(), lam=self.lam_map(), planned=self.planned(year, plan))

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
        plan = {self.owner_ids[o]: self.soll_of(o, year, member.index) for o in self.OWNERS}
        owners = self.unit_owners()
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
                    plan_soll=plan, unit_owners=owners, lam=self.lam_map(), planned=self.planned(year, plan))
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
        in_roster = {o: v for o, v in plan.items() if o in roster}
        member_id = uuid.uuid5(uuid.NAMESPACE_URL, f"run/{year}/{member.index}")
        if engine == "m4.19.0":
            try:
                ledger, rows_of_record, corrections = self.record_ledger(year, member, record, in_roster)
            except RecordRefusal as refusal:
                self.refusals.append((year, refusal))
                return None
            self.ledger_rows[member_id] = rows_of_record
            self.corrections[member_id] = corrections
            ledger_rows = []
        else:
            credited = None
            if version >= (4, 17, 0) and entries is not None:
                credited = {o: sum((e.paid for e in entries if e.owner_profile_id == o and e.type == RESERVE), ZERO)
                            for o in self.former_ids()}
            elif version >= (4, 17, 0) and record is not None:
                credited = {o: sum((e.paid for e in record.entries if e.owner_profile_id == o and e.type == RESERVE), ZERO)
                            for o in self.former_ids()}
            ledger, ledger_rows = self.older_ledger(year, version, in_roster, member, credited)
        self.ledgers[member_id] = ledger_rows
        statement = Statement(
            start, end, moment, engine, paid=roster, plan_soll={o: v for o, v in plan.items() if o in roster},
            levy_paid={o: v for o, v in levy.items() if v}, id=member_id,
            chain=(members[0].statement.chain if members and members[0].final
                   else uuid.uuid5(uuid.NAMESPACE_URL, f"run/{year}/0")),
            entries=entries, transition=transition, unit_owners=owners, ledger=ledger)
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

