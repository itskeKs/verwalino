"""A seeded property test of the placement of the payment record over random event orders (#1118).

Sequences of bookings, Stornos, re-bookings, late bookings, prepayments, finalizations in any order, corrections, deleted
drafts and engine switches run on the in-memory property of `weg_record_world`, whose statements are finalized by the real
placement (`app.engine.payment_record.build_payment_record`) and, for the older engines, by the arithmetic of `main`
(`reproduce_record`). Two paths: `N` (every statement by the new engine) and `AN` (the older engines P, A0, AM, A in that
order, with PR #1068 landing inside the m4.18.0 era, then the new engine). After every event that leaves every movement with
a standing statement of its home, the cash half of the invariant holds (`exactly_once`): everything the new engine wrote is
held once by the standing statements, a reversed pair nets to nothing, each record sums to its figures. On `N` nothing is
refused; on `AN` a refusal names an older year, and correcting it with the new engine, in the order the refusals name them,
lets the refused statement compute (the way out). What a statement froze never changes (GoBD).

The home of a movement (`home`) is read here from the owner decisions alone, by years and the engine rules written out
again, never from `Placement`. The mutants at the end change one rule of the placement (the late step reading holdings
instead of facts, the take-back test ignoring the standing credit, the facts of a transition year taking the standing member
although it read none) and the same sequences must find each of them.

`SEQUENCES` per path: 20.000 in CI; `WEG_RECORD_SEQUENCES=150000 WEG_RECORD_SEED=...` runs the long version once.
"""
from __future__ import annotations

import os
import random
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from dataclasses import replace

from app.engine import payment_record
from app.engine.payment_placement import (
    BY_VALUE_DATE_FROM, PENDING, R1, R6, R7, RECORD_FROM, Placement, RecordRefusal, Statement, engine_version, signed,
)
from app.engine.payment_record import exactly_once, reproduce_record, unreproduced_fields
from tests.weg_record_world import World

pytestmark = pytest.mark.no_db

SEQUENCES = int(os.environ.get("WEG_RECORD_SEQUENCES", "20000"))
SEED = int(os.environ.get("WEG_RECORD_SEED", "1118"))
LAST = 5                      # the years 2021..2025; the calendar ends there
FIRST = 2021
ENGINES = ("m4.3.0", "m4.4.0", "m4.10.0", "m4.17.0")     # P, A0, AM, A; then the new one
NEW = "m4.19.0"
NO_LEVY = ("m4.3.0", "m4.4.0")
D = Decimal
FIRST_DAY = date(FIRST, 1, 1)


class Sim:
    """One sequence: the world, the engine in force, the calendar."""

    def __init__(self, seed: int, path: str):
        self.rnd = random.Random(seed)
        self.path = path
        # In about two sequences of five the plan has a reserve part of a tenth of the Hausgeld (a stream of its own keeps every
        # other draw as it was): what leaves the reserve for a share then depends on it (`out`, #1119).
        plan = Fraction(1, 10) if random.Random(seed * 15485863 + 11).random() < 0.4 else Fraction(0)
        # A Soll that the Hausgeld of a year can use up makes the cover of a share bind (a share is paid in part, or not at all),
        # which is what the parts of a reversed share are about; the placement does not read it.
        soll = random.Random(seed * 32452843 + 5).choice((12000, 12000, 1800, 1200))
        self.world = World(soll={y: {"o": soll, "b": soll} for y in range(FIRST, FIRST + LAST)}, pr1=path == "N",
                           plan={y: plan for y in range(FIRST, FIRST + LAST)})
        self.engine = NEW if path == "N" else self.rnd.choice(("m4.3.0", "m4.4.0", "m4.10.0", "m4.10.0", "m4.17.0", "m4.17.0"))
        self.cal = FIRST
        self.minute = 0
        self.world.clock = datetime(FIRST, 1, 20, tzinfo=timezone.utc)
        self.snapshots: dict[int, tuple] = {}       # statement id -> what it froze
        self.failures: list[str] = []
        self.refused_older = False
        self.doubled: set = set()                   # the payments that two older standing statements held at once, ever

    # -------------------------------------------------------------------------------------------------- events
    def now(self) -> datetime:
        self.minute += 1
        return max(self.world.clock + timedelta(minutes=1), datetime(self.cal, 6, 1, tzinfo=timezone.utc) + timedelta(minutes=self.minute))

    def apply(self, event) -> None:
        w, kind = self.world, event[0]
        if kind == "book":
            _, owner, payment_type, amount, back, slot, shift = event
            year = self.cal - back
            if year < FIRST:
                return
            month = (2, 7, 12)[slot]
            assigned = (year + shift, 1 if shift > 0 else 12) if shift else (year, month)
            direction = "OUT" if amount < 0 else "IN"
            name = f"m{len(w.rows)}"
            w.book(name, payment_type, abs(amount), f"{year}-{month:02d}-10", self.now(), owner=owner, direction=direction,
                   assigned=assigned)
        elif kind == "storno":
            payments = [n for n, r in w.rows.items() if r.reverses_id is None and r.reversed_by_id is None]
            if payments:
                w.storno(payments[event[1] % len(payments)], self.now(), as_name=f"s{len(w.rows)}")
        elif kind == "rebook":
            reversed_ = [r for r in w.rows.values() if r.reverses_id is None and r.reversed_by_id is not None]
            if reversed_:
                r = reversed_[event[1] % len(reversed_)]
                kinds = {"HAUSGELD_VORSCHUSS": "H", "RUECKLAGENANTEIL": "R", "SONDERZAHLUNG": "S"}
                owner = next(n for n, i in w.owner_ids.items() if i == r.owner_profile_id)
                w.book(f"m{len(w.rows)}", kinds[r.payment_type], r.amount, r.value_date.isoformat(), self.now(), owner=owner,
                       direction=r.direction, assigned=(r.period_year, r.period_month))
        elif kind == "buyer":
            w.owns_from["b"] = event[1]       # Bernd holds a unit from this year on: an assigned-month statement of an earlier
                                              # year does not list him and credits him nothing of what he paid
        elif kind == "fin":
            self.finalize(event[1])
        elif kind == "corr":
            year = event[1]
            if w.standing(year) is not None and w.draft(year) is None:
                w.correct(year, self.now())
        elif kind == "discard":
            draft = w.draft(event[1])
            if draft is not None and draft.index > 0:
                w.discard(event[1])
        elif kind == "year":
            if self.cal < FIRST + LAST - 1:
                self.cal += 1
                w.clock = max(w.clock, datetime(self.cal, 1, 20, tzinfo=timezone.utc))
                self.minute = 0
        elif kind == "upgrade":
            if self.engine in ENGINES and self.engine != ENGINES[-1]:
                self.engine = ENGINES[ENGINES.index(self.engine) + 1]
        elif kind == "engine":
            if self.path == "AN":
                self.engine = event[1]
        elif kind == "typed":
            if self.engine != NEW:
                w.typed_next = True
        elif kind == "pr1":
            if self.engine == ENGINES[-1]:
                w.pr1 = True
        elif kind == "switch":
            if self.engine != NEW:
                self.engine = NEW
                w.pr1 = True
        else:
            raise ValueError(event)

    def allowed(self, year: int) -> bool:
        """The finalizations the application lets through: not beyond the calendar, no gap in the history (the reserve ledger
        refuses it, `RESERVE_PERIOD_GAP`), and `main` counted a year by the assigned month only before the next year existed."""
        w = self.world
        if year > self.cal:
            return False
        members = w.chains.get(year, [])
        if members and members[-1].final:
            return False
        earlier = [y for y in w.chains if y < year and w.standing(y) is not None]
        if earlier and max(earlier) != year - 1:
            return False
        nxt = w.standing(year + 1)
        v = engine_version(self.engine)
        if nxt is not None and ((v < (4, 12, 0)) or (self.engine == "m4.17.0" and engine_version(nxt.statement.engine_version) < (4, 12, 0))):
            return False
        return True

    def finalize(self, year: int, engine: str | None = None) -> bool:
        """Finalize `year`; a refusal that names an older year is followed by its way out."""
        w = self.world
        engine = engine or self.engine
        if not self.allowed(year):
            return False
        if engine == NEW and w.draft(year - 1) is not None and w.draft(year - 1).index > 0:
            return self.way_out(year)         # the owner decision of 2026-12-03 (finalize the draft before, or delete it)
        before = len(w.refusals)
        member = w.finalize(year, self.now(), engine=engine)
        if member is not None:
            self.snapshots[id(member)] = freeze(member)
            return True
        if len(w.refusals) > before:
            named = w.refusals[-1][1]
            self.check_refusal(named)
            if engine == NEW and not self.mixed():
                self.failures.append(f"a statement of the new engine alone was refused: {named.code} naming {named.statement.period_start.year}")
                return False
            return self.way_out(year)
        return False

    def check_refusal(self, refusal) -> None:
        """A refusal for a figure the rule of an older engine does not reproduce is right only where the figure was typed in."""
        if refusal.code in (R6, R7) and refusal.reason is None and refusal.statement.id not in self.world.typed_ids:
            self.failures.append(f"{refusal.code} names {refusal.statement.period_start.year}, whose figure is reproduced")

    def mixed(self) -> bool:
        return any(m.statement.engine_version != NEW for chain in self.world.chains.values() for m in chain if m.final)

    def way_out(self, year: int) -> bool:
        """The way out of a refusal: correct the year it names with the new engine; where that correction is refused in turn,
        correct the year it names first; a finalization refused because the year before has a correction draft finalizes that
        draft first, or deletes it where it waits for this year and corrects the year again afterwards."""
        w = self.world
        stack, redo = [year], set()
        for _ in range(8 * LAST):
            y = stack[-1]
            if y in redo and w.standing(y) is not None and w.draft(y) is None:
                w.correct(y, self.now())
                redo.discard(y)
            earlier = w.draft(y - 1)
            if earlier is not None and earlier.index > 0:
                if y - 1 in stack:
                    w.discard(y - 1)
                    redo.add(y - 1)
                else:
                    stack.append(y - 1)
                continue
            before = len(w.refusals)
            member = w.finalize(y, self.now(), engine=NEW)
            if member is not None:
                self.snapshots[id(member)] = freeze(member)
                stack.pop()
                if not stack:
                    return True
                continue
            if len(w.refusals) == before:
                break
            self.check_refusal(w.refusals[-1][1])
            named = w.refusals[-1][1].statement.period_start.year
            if named in stack or named == y:
                break
            if w.standing(named) is not None and w.draft(named) is None:
                w.correct(named, self.now())
            stack.append(named)
        self.failures.append(f"no way out of the refusal of {year} (stack {stack})")
        return False


def freeze(member) -> tuple:
    statement = member.statement
    return (statement.engine_version, statement.finalized_at, tuple(statement.entries or ()),
            tuple(sorted((statement.paid or {}).items(), key=str)), tuple(sorted((statement.levy_paid or {}).items(), key=str)))


# ---------------------------------------------------------------------------------------------------- the owner decisions
def v_of(statement) -> tuple:
    return engine_version(statement.engine_version) or (0, 0, 0)


def counts(world: World, statement, m, *, credit: bool = False) -> bool:
    """The facts, written out for calendar years (never `Placement.counts`)."""
    v = v_of(statement)
    year = statement.period_start.year
    if v >= (4, 18, 0):
        return any(e.movement_id == m.id for e in statement.entries)
    if m.payment_type == "SONDERZAHLUNG" and v < (4, 10, 0):
        return (not credit) and m.value_date.year == year
    if m.booked_at > statement.finalized_at:
        return False
    if credit and v < (4, 12, 0) and m.owner_profile_id not in statement.paid:
        return False      # an assigned-month year closes the payment of an owner its roster did not name and credits it to nobody
    if v < (4, 12, 0):
        return (m.period_year if m.period_year is not None else m.value_date.year) == year
    read = None
    if statement.transition is not None:
        earlier = [x.statement for x in world.chains.get(year - 1, []) if x.final and x.statement.finalized_at <= statement.finalized_at]
        read = earlier[-1] if earlier else None
    if m.value_date.year == year:
        return read is None or not counts(world, read, m, credit=True)      # it leaves out what that year credited
    if read is None or m.value_date.year != year - 1:
        return False
    return (m.period_year or m.value_date.year) > m.value_date.year or m.booked_at > read.finalized_at


def credited(world: World, p, q) -> bool:
    for chain in world.chains.values():
        for member in chain:
            if member.final and member.statement.finalized_at < q.booked_at and counts(world, member.statement, p, credit=True):
                standing = world.standing(member.statement.period_start.year)
                if counts(world, standing.statement, p, credit=True):
                    return True
    return False


def home(world: World, m) -> int:
    """The year a movement belongs to by the owner decisions: its value date, or for the Storno of a credited payment its
    booking day; a root finalized before the booking is passed (#1002), as is one that does not count the movement."""
    p = world.by_id[m.reverses_id] if m.reverses_id is not None else None
    if p is not None and not credited(world, p, m):
        return home(world, p)
    year = m.value_date.year if p is None else m.booked_at.year
    if world.chains.get(year) and world.chains[year][0].final is False or not world.chains.get(year):
        later = [y for y in sorted(world.chains) if y > year and world.standing(y) is not None
                 and v_of(world.standing(y).statement) < (4, 19, 0) and counts(world, world.standing(y).statement, m)]
        if later:
            return later[0]
    while True:
        root = world.chains.get(year, [None])[0]
        if root is None or not root.final:
            return year
        v = v_of(root.statement)
        if v < (4, 19, 0):
            if counts(world, root.statement, m) and (v >= (4, 12, 0) or (m.period_year or m.value_date.year) <= year):
                return year
        elif root.statement.finalized_at > m.booked_at and (
                not any(v_of(x.statement) < (4, 19, 0) and counts(world, x.statement, m) for c in world.chains.values() for x in c if x.final)
                or any(e.movement_id == m.id for e in root.statement.entries)):
            return year
        year += 1


def checked(world: World, standing, holdings) -> set:
    """What m4.19.0 wrote and what it owes: the movements of a standing m4.19.0 statement whose home has a standing statement
    finalized after the booking, and every movement whose home is such a statement while the older statements do not hold it
    in full (it must be held there)."""
    ok = set()
    wrote = {e.movement_id for x in standing if v_of(x) >= (4, 19, 0) for e in x.entries or ()}
    for m in world.rows.values():
        statement = world.standing(home(world, m))
        if statement is None:
            continue
        statement = statement.statement
        signed = m.amount if m.direction == "IN" else -m.amount
        older = sum((holdings(x).get(m.id, D("0")) for x in standing if v_of(x) < (4, 19, 0)), D("0"))
        if v_of(statement) >= (4, 19, 0) and statement.finalized_at > m.booked_at and older != signed:
            ok.add(m.id)
        elif m.id in wrote and (statement.finalized_at > m.booked_at or counts(world, statement, m)):
            ok.add(m.id)
    return ok


def double_held(rows, standing, holdings) -> set:
    """The payments that two older standing statements hold at once: an older double listing (a correction of an assigned-month
    year by m4.17.0 lists by value date what the transition year after it carried)."""
    older = [x for x in standing if not x.has_record]
    return {r.id for r in rows if sum(1 for x in older if holdings(x).get(r.id, D("0")) != 0) >= 2}


def relisted_pairs(rows, standing, holdings, settled, doubled) -> tuple[set, list[str]]:
    """The pairs that an older statement lists netted although two older statements held the payment, and the check that stays.

    A correction of an assigned-month year by m4.17.0 (`main`) lists by value date a payment and its Storno that the transition
    year after that year (also m4.17.0, finalized before the Storno) carried: the older double listing, which R2 of part E
    refuses when that year is read. The new engine takes the Storno back in a later year, as the sum needs at that moment
    (without it the owner is credited a payment he got back), so each half is held twice by the standing statements. Later
    the carrying year may be corrected by the new engine, which no longer holds the payment (the older correction does), and
    the take-back stays frozen: the pair then holds that take-back more than the bank kept, the one surplus of the older
    double listing (the correction of the carrying year is built on it, which R2 refuses as well). For these two halves the per-movement check of `exactly_once` does not
    apply; the one on the bank does: the standing statements hold the pair at nothing, or at nothing but that take-back.
    A pair is looked at only when its payment was `doubled` at some moment (two older statements held it), its Storno is
    `settled` (the statement it lands in stands), an older value-date statement lists both halves in full and a statement of
    the new engine holds the Storno; every other movement is checked per movement as before.
    """
    by_id = {r.id: r for r in rows}
    older = [x for x in standing if not x.has_record]
    placed = [x for x in standing if x.placed]
    skipped, found = set(), []
    for storno in rows:
        payment = by_id.get(storno.reverses_id)
        if payment is None or storno.id not in settled or payment.id not in doubled:
            continue
        listers = [x for x in older if BY_VALUE_DATE_FROM <= x.version < RECORD_FROM
                   and holdings(x).get(payment.id) == signed(payment) and holdings(x).get(storno.id) == signed(storno)]
        taken_back = sum((holdings(x).get(storno.id, D("0")) for x in placed), D("0"))
        if not listers or taken_back == 0:
            continue
        skipped |= {payment.id, storno.id}
        total = sum((holdings(x).get(payment.id, D("0")) + holdings(x).get(storno.id, D("0")) for x in standing), D("0"))
        if total not in (D("0"), taken_back):
            found.append(f"pair {payment.id} / {storno.id} is listed twice by older statements and does not net to nothing: {total}")
    return skipped, found


def late_out(w: World, standing, holdings, owner, unit):
    """What the anchored late split rows of the older ledgers add to the `out` of a unit, written out again from the rows the
    world's older ledgers booked (never `Placement.late_attribution`): a late split row (dated the end of an earlier year) is
    attributed to the late payments of that owner and year its ledger listed; it is part of the unit's `out` where those are
    movements of this unit and the statement holds one of them in the year the owner decisions put it in (anchored); a row that
    names several units gives None."""
    total = D("0.00")
    for x in standing:
        if x.placed:
            continue
        rows = w.ledgers.get(x.id, ())
        for year in sorted({tag for (mid, o, a, tag) in rows if mid is None and isinstance(tag, int) and o == owner}):
            taken = -sum((a for (mid, o, a, tag) in rows if mid is None and tag == year and o == owner), D("0.00"))
            listed = {mid for (mid, o, a, kind) in rows if mid is not None and kind == "LATE_CASH" and o == owner
                      and w.by_id[mid].value_date.year == year and w.by_id[mid].payment_type in ("HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL")}
            if listed & unit:
                if not listed <= unit:
                    return None
                if any(holdings(x).get(m, D("0")) != 0 and home(w, w.by_id[m]) == x.period_start.year for m in unit):
                    total += taken
    return total


def violations(sim: Sim) -> list[str]:
    w = sim.world
    rows = list(w.rows.values())
    w.by_id = {r.id: r for r in rows}
    members = [m.statement for chain in w.chains.values() for m in chain if m.final]
    standing = [w.standing(y).statement for y in sorted(w.chains) if w.standing(y) is not None]
    reader = Placement(rows, members, (members[0].period_start, members[0].period_end) if members else (FIRST_DAY, FIRST_DAY),
                       None, reproduce=reproduce_record, unreproduced=unreproduced_fields, lam=w.lam_map())

    def holdings(statement):
        return statement.cash_of if statement.has_record else reader.holdings(statement)[0]

    settled = checked(w, standing, holdings)
    sim.doubled |= double_held(rows, standing, holdings)
    skipped, pair_found = relisted_pairs(rows, standing, holdings, settled, sim.doubled)
    found = list(exactly_once(rows, standing, settled=settled - skipped, holdings=holdings, reader=reader,
                              late_out=lambda owner, unit: late_out(w, standing, holdings, owner, unit))) + pair_found
    for x in members:
        # what the rule of an older engine holds of the payments must give the figure that engine froze, unless it was typed in
        if not x.has_record and x.id not in w.typed_ids and reader.holdings(x)[1]:
            found.append(f"the figure of {x.period_start.year} ({x.engine_version}) is not what its rule gives")
    for m in rows:
        # C5: a Sonderzahlung of a year whose standing statement has no levy block stays closed there; only an older engine
        # may have carried one (a transition year does), and the Storno of such a credit is taken back where it is booked
        if m.payment_type == "SONDERZAHLUNG" and m.reverses_id is None:
            year = w.standing(m.value_date.year)
            if year is not None and v_of(year.statement) < (4, 10, 0):
                for x in standing:
                    if x.period_start.year != m.value_date.year and v_of(x) >= (4, 19, 0) and any(
                            e.movement_id == m.id for e in x.entries or ()):
                        found.append(f"a Sonderzahlung of {m.value_date.year} is held by {x.period_start.year}")
    for chain in w.chains.values():
        for member in chain:
            if member.final and sim.snapshots.get(id(member)) not in (None, freeze(member)):
                found.append(f"statement {member.statement.period_start.year}.{member.index} changed after its finalization")
    return found


# -------------------------------------------------------------------------------------------------------- the generator
def generate(seed: int, path: str):
    rnd = random.Random(seed * 7919 + 17)

    def event(late_bias: bool):
        r = rnd.random()
        if r < 0.32:
            payment_type = rnd.choices(("H", "R", "S"), (10, 8, 3))[0]
            back = rnd.choice((0, 1, 1, 2)) if late_bias else rnd.choice((0, 0, 1, 1, 2))
            amount = rnd.choice((600, 1200, 200)) if payment_type == "H" else rnd.choice((500, 1000)) if payment_type == "S" else rnd.choice((200, 400, 1000))
            if rnd.random() < 0.1:
                amount = -amount
            slot = rnd.randint(0, 2)
            shift = (1 if slot == 2 else -1) if rnd.random() < 0.4 and slot != 1 and payment_type != "S" else 0
            return ("book", rnd.choice(("o", "b")), payment_type, amount, back, slot, shift)
        if r < 0.44:
            return ("storno", rnd.randrange(1000))
        if r < 0.48:
            return ("rebook", rnd.randrange(1000))
        if r < 0.70:
            return ("fin", rnd.randint(1, LAST) + FIRST - 1)
        if r < 0.80:
            return ("corr", rnd.randint(1, LAST) + FIRST - 1)
        if r < 0.90:
            return ("year",)
        if r < 0.93:
            return ("upgrade",)
        if r < 0.95:
            return ("typed",)
        if r < 0.965:
            return ("pr1",)
        if r < 0.985:
            return ("discard", rnd.randint(1, LAST) + FIRST - 1)
        return ("switch",)

    plain = ("switch", "upgrade", "typed", "pr1")
    # On `AN`, in about a third of the sequences Bernd holds a unit only from a later year on (a stream of its own keeps every
    # other sequence as it was).
    buyer = random.Random(seed * 104729 + 3)
    owns = [("buyer", FIRST + buyer.randint(1, LAST - 2))] if path == "AN" and buyer.random() < 0.35 else []
    if path == "AN" and rnd.random() < 0.18:
        # a quarter of the templates is the split pair (a stream of its own keeps every other sequence as it was)
        return template(rnd, owns, split=random.Random(seed * 49999 + 7).random() < 0.25)
    if path == "N":
        events = [e for e in (event(False) for _ in range(rnd.randint(8, 26))) if e[0] not in plain]
    else:
        events = [e for e in (event(True) for _ in range(rnd.randint(12, 28))) if e[0] != "switch"]
        events.append(("switch",))
        events += [e for e in (event(False) for _ in range(rnd.randint(2, 10))) if e[0] not in plain]
    if rnd.random() < 0.6:
        events += [("year",)] * LAST + [("fin", y) for y in range(FIRST, FIRST + LAST)]
        if rnd.random() < 0.5:
            y = rnd.randint(FIRST, FIRST + LAST - 2)
            events += [("corr", y), ("fin", y), ("corr", FIRST + LAST - 1), ("fin", FIRST + LAST - 1)]
    return owns + events


def template(rnd: random.Random, owns=(), split: bool = False):
    """A short order of events that makes one rule matter, with random bookings around it: a levy a year without levy block
    closes (the late step reads facts), a credit a correction of the year drops (the take-back test reads the standing
    statement), a transition year that read nothing (its facts take no predecessor), a pair split over two older years that
    are corrected in either order (`split`: a take-back never defers, a credit is never pinned to an older take-back)."""
    y = FIRST
    extra = [("book", rnd.choice(("o", "b")), "H", rnd.choice((200, 600)), 0, rnd.randint(0, 2), 0) for _ in range(rnd.randint(0, 2))]
    kind = "split" if split else rnd.choice(("levy", "dropped", "transition", "returned", "late", "share", "share", "deferral"))
    if kind in ("returned", "late"):
        owns = [("buyer", y + 1)]
    if kind == "returned":
        # Bernd's December payment of 2021, which 2021 (assigned month) closes without crediting him, is returned in 2022; the
        # transition year 2022 reads that year; 2021 is then corrected by the new engine
        events = [("engine", "m4.10.0"), ("book", "b", "H", 600, 0, 2, 0), ("fin", y), ("year",), ("storno", 0), ("upgrade",),
                  ("fin", y + 1), ("switch",), ("corr", y), ("fin", y), ("year",), ("fin", y + 2)]
    elif kind == "late":
        # a payment of February 2022 assigned to December 2021, booked before 2021 is finalized: the year closes it without
        # crediting Bernd, the transition year 2022 holds it whole, and the correction of 2021 must not count it too
        events = [("engine", "m4.10.0"), ("year",), ("book", "b", "H", 600, 0, 0, -1), ("fin", y), ("upgrade",), ("fin", y + 1),
                  ("switch",), ("corr", y), ("fin", y), ("year",), ("fin", y + 2)]
    elif kind == "share":
        # an assigned-month year credits a reserve share, its Storno is booked in the next year, which `main` finalizes as a
        # transition year (it takes the share back in cash only, floored by the cover: row L01), then the new engine
        owner = rnd.choice(("o", "b"))
        events = [("engine", "m4.10.0"), ("book", owner, "R", rnd.choice((400, 1000)), 0, rnd.randint(0, 2), 0),
                  ("book", owner, "H", rnd.choice((200, 600, 1200)), 0, 0, 0), ("fin", y), ("year",), ("storno", 0), ("upgrade",),
                  ("fin", y + 1), ("switch",), ("year",), ("fin", y + 2)]
    elif kind == "deferral":
        # a reserve share is credited by an assigned-month year whose ledger split it otherwise than its payment overview (a
        # Hausgeld payment of the year that it assigned to the next one), and returned in the next year, which `main` finalizes
        # with a figure its rule does not reproduce (typed in); the new engine corrects the first year, whose `kept` share
        # cannot be pinned against that figure and is counted by its own rule (deferred), and every later statement waits (R4)
        # until the second year is corrected too, which pins against it (rows D1, D2)
        events = [("engine", "m4.10.0"), ("book", "o", "R", 1000, 0, 0, 0), ("book", "o", "H", rnd.choice((200, 600)), 0, 2, 1),
                  ("fin", y), ("year",), ("storno", 0), ("upgrade",), ("typed",), ("fin", y + 1), ("switch",), ("corr", y),
                  ("fin", y), ("year",), ("fin", y + 2)]
    elif kind == "split":
        # review rounds 3 and 4 of PR #1161: an older year credits a reserve share (v0.4.0 books no split; v0.5.0 assigns a share
        # valued in the next year to its December; or v0.5.0 readable), the share is reversed in the next year, which `main`
        # finalizes, with or without a share of its own beside the take-back (beside it, its own rule pools them: it cannot be
        # read). The new engine corrects the two years in either order: a take-back that cannot be read against the first year
        # never defers, and a credit is never pinned to an older year's own reading of its take-back (rows D1, D1r; the order
        # walk of `tests/engine/test_payment_pair_reading_grid.py`)
        first = [("book", "o", "H", rnd.choice((200, 600, 1200)), 0, 1, 0)]
        older = rnd.choice(("m4.4.0", "assigned", "readable"))
        if older == "assigned":
            first = [("engine", "m4.10.0"), *first, ("year",), ("book", "o", "R", rnd.choice((400, 1000)), 0, 0, -1), ("fin", y)]
        else:
            first = [("engine", "m4.4.0" if older == "m4.4.0" else "m4.10.0"), *first,
                     ("book", "o", "R", rnd.choice((400, 1000)), 0, 1, 0), ("fin", y), ("year",)]
        own = [("book", "o", "R", rnd.choice((200, 400, 1000)), 0, 1, 0)] if rnd.random() < 0.75 else []
        corrections = [y + 1, y] if rnd.random() < 0.5 else [y, y + 1]
        events = [*first, ("storno", 1), ("engine", "m4.17.0"), ("book", "o", "H", rnd.choice((200, 600, 1200)), 0, 1, 0),
                  *own, ("fin", y + 1), ("switch",), *(e for year in corrections for e in (("corr", year), ("fin", year))),
                  ("year",), ("fin", y + 2)]
    elif kind == "levy":
        events = [("engine", rnd.choice(("m4.3.0", "m4.4.0"))), ("book", "o", "S", 1000, 0, 1, 0), ("book", "o", "H", 600, 0, 1, 0),
                  ("fin", y), ("switch",), ("year",), ("book", "o", "H", 600, 0, 1, 0), ("fin", y + 1)]
    elif kind == "dropped":
        events = [("engine", "m4.10.0"), ("book", "o", "H", 600, 0, 1, 0), ("year",), ("book", "o", "H", 600, 0, 0, -1),
                  ("fin", y), ("switch",), ("corr", y), ("fin", y), ("year",), ("storno", 1), ("fin", y + 1)]
    else:
        events = [("engine", "m4.10.0"), ("book", "o", "H", 600, 0, 1, 0), ("book", "o", "H", 600, 0, 2, 1), ("fin", y),
                  ("corr", y), ("year",), ("book", "o", "H", 600, 0, 1, 0), ("upgrade",), ("fin", y + 1), ("switch",),
                  ("year",), ("fin", y + 2)]
    tail = [("year",)] * LAST + [("fin", yy) for yy in range(FIRST, FIRST + LAST)] if rnd.random() < 0.5 else []
    return list(owns) + events + extra + tail


def run(seed: int, path: str, *, stop: bool = True):
    sim = Sim(seed, path)
    for number, event in enumerate(generate(seed, path)):
        if path == "AN" and sim.engine == NEW and event[0] == "typed":
            continue
        if event[0] == "fin":
            sim.finalize(event[1])
        else:
            sim.apply(event)
        if sim.failures:
            return sim, [f"event {number} {event}: {text}" for text in sim.failures]
        found = violations(sim)
        if found:
            return sim, [f"event {number} {event}: {text}" for text in found]
    return sim, []


def sweep(path: str, count: int, seed: int = SEED):
    failing = []
    for number in range(count):
        _, found = run(seed + number, path)
        if found:
            failing.append((seed + number, found[0]))
    return failing


@pytest.mark.parametrize("path", ["N", "AN"])
def test_the_placement_holds_the_cash_invariant_over_random_event_orders(path):
    failing = sweep(path, SEQUENCES)
    assert not failing, failing[:3]


# ------------------------------------------------------------------------------------------- the older double listing
@pytest.mark.parametrize("seed", [8041515, 8130590, 8134522, 9637661])
def test_an_older_double_listing_of_a_pair_is_no_violation_while_the_bank_amount_holds(seed):
    """Review round 2 of #1145: three sequences on `AN` (fresh seeds of the review's 200.000 sweep from 8000001) in which one history ends
    with a Storno held twice by the standing statements. By hand (seed 8134522, Anna's Sonderzahlung `m1` of 500 and its Storno
    `s3`): the root 2021 (m4.10.0) was finalized before `m1` was booked, the transition year 2022 (m4.17.0) carried `m1` (+500,
    levy), `s3` was booked after it, a correction 2021' by m4.17.0 then listed the pair by value date (`m1` +500, `s3` -500), and
    2024 by the new engine takes `s3` back (-500): the levy of the owner over the standing statements is 0 (2021') + 500 (2022)
    - 500 (2024) = 0, what the bank kept (500 in, 500 out). `m1` is held 1.000 and `s3` -1.000, each twice, by the older double
    listing that R2 of part E refuses (an older Rücklagenanteil of the same history is listed twice too, which the new engine
    neither reads nor changes); the amounts of the pair are right. The other two seeds are the same history (a Rücklagenanteil
    1.000 / Hausgeld 200 of Bernd). Seed 9637661 (found by the fresh sweep of review round 2, from 9500001, after the first
    push) is the same history one step on: the carrying year 2022 was corrected by the new engine (2022'), which no longer
    holds `m3` (the older correction 2021' holds it by value date), while 2023 had taken `s5` back (-1000) over the double
    listing: the pair now holds 1.000 - 2.000 = -1.000 against the bank's 0, and the one surplus is that frozen take-back."""
    assert run(seed, "AN")[1] == []


@pytest.mark.parametrize("seed", [14930908])
def test_a_netted_pair_that_a_correction_of_an_older_chain_could_not_pin_is_a_deferred_one(seed):
    """Found by the fresh sweep of #1119 (seeds 14.900.001 to 15.100.000, path `AN`, one failing sequence in 200.000): the correction 2022' of an
    assigned-month year nets a pair (a Rücklagenanteil of 1.000 and its Storno, booked in 2022 after the root was finalized) that the late split
    row of the assigned-month year 2023 names together with another payment (`main`'s late row of several units). The pin of the pair is unknown,
    so 2022' counts it by its own rule: the pair is deferred, which the invariant has to know (it asked only for `kept` and `taken_back` entries)."""
    assert run(seed, "AN")[1] == []


def _after(seed: int, path: str, last: int):
    """The sequence of a seed up to and including event `last`, every checkpoint clean."""
    sim = Sim(seed, path)
    for number, event in enumerate(generate(seed, path)[: last + 1]):
        if path == "AN" and sim.engine == NEW and event[0] == "typed":
            continue
        sim.finalize(event[1]) if event[0] == "fin" else sim.apply(event)
        assert not sim.failures and not violations(sim), (number, event)
    return sim


@pytest.mark.parametrize("seed, last", [(14930908, 39)])
def test_a_new_year_waits_for_the_year_whose_late_row_leaves_a_netted_pair_deferred(seed, last):
    """Review round 1 of #1119, on the sequence above stopped after event 39: the correction 2022' of an assigned-month year nets the
    pair (`m0` +1.000 and its Storno `s1`, a Rücklagenanteil booked in 2022 for December 2021) and counts it by its own rule (deferred),
    because 2023, still the assigned-month root, books one late split row for 2021 that names the pair together with another payment
    (`m9`; several units, so the part of the pair is unknown). Both halves are held by 2022' itself and no older statement holds cash of
    the pair, yet R4 holds back every statement that does not replace one of an older engine until 2023 is corrected: the further
    correction 2022'' (a draft since event 32) and the root of 2024 are refused, naming 2023, the year the part cannot be read of. An R4
    that asked only for the holder of the other half let them through. The correction of 2021, still the assigned-month root, replaces a
    statement of an older engine and is let through (review round 2 of PR #1161: R4 never refuses a step on the way out); every
    checkpoint stays clean, and 2022'' and 2024 finalize once 2023 is corrected."""
    sim = _after(seed, "AN", last)
    w = sim.world
    for year in (2022, 2024):
        with pytest.raises(RecordRefusal) as refused:
            w.compute(year)
        assert (refused.value.code, refused.value.reason, refused.value.statement.period_start.year) == (R1, PENDING, 2023)
    del w.chains[2024]                  # computing the root of 2024 left an empty chain behind; nothing was finalized
    refusals = len(w.refusals)
    sim.apply(("corr", 2021))
    assert sim.finalize(2021) and len(w.refusals) == refusals
    assert sim.failures == [] and violations(sim) == []
    # 2022'' still waits for 2023: its way out deletes the draft, corrects 2023 (the draft of the year before would hold that back,
    # #1117), and makes and finalizes 2022'' again; then 2024 computes at once
    assert sim.finalize(2022) and sim.finalize(2024)
    assert {(r.reason, r.statement.period_start.year) for _, r in w.refusals[refusals:]} == {(PENDING, 2023)}
    assert w.standing(2023).statement.placed and sim.failures == [] and violations(sim) == []


def _pair():
    payment = SimpleNamespace(id=uuid.UUID(int=10), amount=D("500.00"), direction="IN", reverses_id=None)
    storno = SimpleNamespace(id=uuid.UUID(int=11), amount=D("500.00"), direction="OUT", reverses_id=payment.id)
    year = lambda y, version, at: Statement(date(y, 1, 1), date(y, 12, 31), datetime(at, 6, 1, tzinfo=timezone.utc), version)
    return payment, storno, year(2021, "m4.17.0", 2024), year(2022, "m4.17.0", 2023), year(2024, "m4.19.0", 2025)


def test_the_exemption_of_the_double_listing_still_checks_the_pair_on_the_bank():
    payment, storno, lister, carrier, taker = _pair()
    held = {id(lister): {payment.id: D("500.00"), storno.id: D("-500.00")}, id(carrier): {payment.id: D("500.00")},
            id(taker): {storno.id: D("-500.00")}}
    rows, doubled, settled = [payment, storno], {payment.id}, {storno.id}
    check = lambda standing: relisted_pairs(rows, standing, lambda x: held[id(x)], settled, doubled)
    assert double_held(rows, [lister, carrier, taker], lambda x: held[id(x)]) == {payment.id}
    assert check([lister, carrier, taker]) == ({payment.id, storno.id}, [])            # the pair nets
    # the carrying year was corrected away: the take-back, frozen, is the one surplus (500 listed, 500 returned, 500 taken back)
    assert check([lister, taker]) == ({payment.id, storno.id}, [])
    # the take-back is held too much, or the take-back is missing: the sum is neither nothing nor the take-back
    held[id(taker)] = {storno.id: D("-1000.00")}
    assert len(check([lister, carrier, taker])[1]) == 1
    held[id(taker)] = {}
    assert check([lister, carrier, taker]) == (set(), [])                                 # no take-back: checked per movement


def test_a_pair_that_no_older_statement_lists_twice_is_checked_per_movement():
    payment, storno, lister, carrier, taker = _pair()
    held = {id(lister): {payment.id: D("500.00"), storno.id: D("-500.00")}, id(carrier): {payment.id: D("500.00")},
            id(taker): {storno.id: D("-500.00")}}
    rows, standing = [payment, storno], [lister, carrier, taker]
    check = lambda settled, doubled: relisted_pairs(rows, standing, lambda x: held[id(x)], settled, doubled)
    assert check({storno.id}, set()) == (set(), [])                                      # no older double listing ever
    assert check(set(), {payment.id}) == (set(), [])                                     # the Storno does not stand yet
    held[id(lister)] = {payment.id: D("500.00")}                                         # no statement lists both halves
    assert check({storno.id}, {payment.id}) == (set(), [])
    assert double_held(rows, standing, lambda x: held[id(x)]) == {payment.id}


# ------------------------------------------------------------------------------------------------------------ mutants
def _closes_by_holdings(self, statement, movement):
    """The late step read from what the root holds instead of from the facts (the error the rule exists to prevent)."""
    from app.engine.payment_placement import signed

    return abs(self.holdings(statement)[0].get(movement.id, D("0.00"))) >= abs(signed(movement))


def _credited_without_the_standing_statement(self, payment, storno, at=None):
    """The take-back test that ignores whether the standing statement of the period still counts the payment."""
    return storno.booked_at is not None and any(
        s.finalized_at < storno.booked_at and (at is None or s.finalized_at < at) and self.counts(s, payment, credit=True)
        for s in self.all_statements())


def _read_the_standing_member(self, statement):
    """The facts of a transition year that take the newest member of the year before although its payload names none."""
    from app.engine.payment_placement import BY_VALUE_DATE_FROM, RECORD_FROM

    if not (BY_VALUE_DATE_FROM <= statement.version < RECORD_FROM):
        return None
    year_before = (statement.period_start.replace(year=statement.period_start.year - 1),
                   statement.period_end.replace(year=statement.period_end.year - 1))
    earlier = [s for s in self.members.get(year_before, []) if s.finalized_at <= statement.finalized_at and s.by_assigned_month]
    return earlier[-1] if earlier else None


def _credited_by_a_year_that_did_not_list_the_owner(self, payment, storno, at=None):
    """The take-back test that reads an assigned-month year as having credited the payment of an owner it did not list."""
    from unittest.mock import patch

    with patch.object(Statement, "credits", lambda statement, owner: True):
        return _CREDITED_BEFORE(self, payment, storno, at)


def _leaves_out_what_a_year_that_did_not_list_the_owner_closed(self, statement, movement, *, credit=False):
    """The transition year that leaves out of its own period what the year before closed, credited or not (the take-back test,
    which asks `credit`, is left as it is)."""
    from unittest.mock import patch

    if credit:
        return _COUNTS(self, statement, movement, credit=True)
    with patch.object(Statement, "credits", lambda x, owner: True):
        return _COUNTS(self, statement, movement)


_CREDITED_BEFORE, _COUNTS = Placement.credited_before, Placement.counts
_WITH_SPLIT = payment_record._with_split


# The mutants of the parts (#1119): each changes one rule of the parts of the record, and the same sequences must find it.
def _out_never_frozen(*args):
    return [replace(e, out=D("0.00")) for e in _WITH_SPLIT(*args)]


def _paid_uncapped(keyed, pins, marks, *rest):
    """A share that is not pinned is paid its whole cash, whatever the Hausgeld left of the Soll unpaid."""
    return [replace(e, paid=e.cash) if e.type == "RUECKLAGENANTEIL" and e.role not in ("netted", "kept", "taken_back")
            and e.cash > 0 and e.movement_id not in marks else e for e in _WITH_SPLIT(keyed, pins, marks, *rest)]


def _plan_part_left_out(keyed, pins, marks, soll, in_full, planned, lam, by_id):
    return _WITH_SPLIT(keyed, pins, marks, soll, in_full, D("0.00"), {}, by_id)


def _taken_back_or_kept_out_zero(*args):
    return [replace(e, out=D("0.00")) if e.role in ("taken_back", "kept") else e for e in _WITH_SPLIT(*args)]


def _pinned_out_is_its_paid(keyed, pins, marks, *rest):
    return [replace(e, out=e.paid) if e.movement_id in marks and e.type == "RUECKLAGENANTEIL" else e
            for e in _WITH_SPLIT(keyed, pins, marks, *rest)]


_PIN = Placement.pin


def _take_back_defers(self, owner, unit, *, storno=None, take_back=False):
    """The rule of review round 3 of PR #1161: a take-back that cannot be pinned is deferred like a credit."""
    return _PIN(self, owner, unit, storno=storno)


MUTANTS = {
    "the late step reads holdings instead of facts": (Placement, "closes", _closes_by_holdings),
    "the take-back test ignores the standing credit": (Placement, "credited_before", _credited_without_the_standing_statement),
    "the facts take the standing member for a transition year that read none": (Placement, "read", _read_the_standing_member),
    "the take-back test reads a year that did not list the owner as having credited him": (
        Placement, "credited_before", _credited_by_a_year_that_did_not_list_the_owner),
    "a transition year leaves out what a year that did not list the owner closed, though it credited him nothing": (
        Placement, "counts", _leaves_out_what_a_year_that_did_not_list_the_owner_closed),
    "out is never frozen": (payment_record, "_with_split", _out_never_frozen),
    "the paid of a share is not capped by what the Hausgeld leaves of the Soll": (payment_record, "_with_split", _paid_uncapped),
    "the plan part is left out of out": (payment_record, "_with_split", _plan_part_left_out),
    "the out of a taken-back or kept entry is 0": (payment_record, "_with_split", _taken_back_or_kept_out_zero),
    "the out of a pinned entry is its paid": (payment_record, "_with_split", _pinned_out_is_its_paid),
    "the paid-only take-back is removed": (Placement, "paid_only_take_backs", lambda self, cash: {}),
    "the late split rows of an older ledger are attributed to no unit": (Placement, "late_attribution", lambda self, statement: []),
    "a correction of an older chain never defers": (Placement, "correction_of_older_chain", lambda self, statement: False),
    "R4 is removed: a deferred pair makes no other year wait": (Placement, "pending", lambda self: None),
    "a take-back defers like a credit": (Placement, "pin", _take_back_defers),
}


@pytest.mark.parametrize("mutant", list(MUTANTS))
def test_the_property_test_finds_a_placement_that_breaks_one_rule(mutant, monkeypatch):
    target, name, replacement = MUTANTS[mutant]
    monkeypatch.setattr(target, name, replacement)
    for path in ("AN", "N"):
        for number in range(SEQUENCES):
            if run(SEED + number, path)[1]:
                return
    pytest.fail(f"{mutant}: no sequence of {SEQUENCES} found it")
