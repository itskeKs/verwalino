"""A reserve share and its Storno held by two years, one or both by an older engine, in every order of corrections (#1119).

The guard of the reading of a pair one half of which an older statement holds (ADR 0018, `docs/m4-weg-abrechnung.md` §2.4).
Review rounds 1 to 4 of PR #1161 each found a wrong amount or a dead end of this one mechanism: R4 too narrow, R4 without a
way out, a deferred take-back that took the cover of the other shares, and a credit pinned to an older statement's own
reading of its take-back. This walk replaces the shape-by-shape guards by one grid.

The rule by hand (row 16, the domain rule; never read from the code): the year that holds a reserve share credits it by its
cover in that year (the Soll less the Hausgeld, over the shares of the owner in the order value date, booking time); the year
that takes it back lowers its own base by exactly that credit, and its own shares share what the lowered base leaves of the
Soll. Where the take-back lands is a fact of the engines, written out here as a table (`take_back_year`):
- a year of this engine, or an older #907 transition year (v0.5.1, or `main`'s m4.18.0 record) after a 2025 that counted by
  the assigned month, holds the Storno: it takes the credit back;
- an older value-date year after a value-date 2025 does not count the Storno (its value date is in 2025), so it lands in
  2027, the first year this engine computes (#1002);
- decided repair (a) (L01): where the older transition year holds the Storno alone among the owner's shares, its figure took
  back nothing (its cover floors at 0); 2027 takes the credit back when it is finalized while both halves still stand older;
- reliance (§3.6 (i) of the design of #916): a correction of 2025 keeps a share valued in 2026 that v0.5.0 credited by its
  assigned month only where a #907 transition year of 2026 (v0.5.1) left it out; otherwise the share and its Storno net in
  the period the share lands in (`relied`).

The grid (`CASES`): 2025 by v0.4.0 (no split), v0.5.0 readable, v0.5.0 with a typed-in figure, v0.5.0 crediting by the
assigned month a share valued in 2026, v0.5.1, `main`'s m4.18.0 or this engine; 2026 by v0.5.1, `main`'s m4.18.0 or this
engine (in release order); Hausgeld 2025 loose, partial or tight against the Soll of 12.000,00; another share in 2025, in 2026,
in both or in neither; 2026's Hausgeld loose or tight; with and without a plan reserve part of a tenth; corrections by m4.18.0
(the production engine) and by m4.19.0. Beside them: a netted pair in either year, the share booked again after its Storno (a
Storno itself cannot be reversed: „Eine Stornobuchung kann nicht selbst storniert werden. …“, `payment_service.py`), a second owner with a pair
of his own, a former owner credited in full (#917), and three years with a chained pair (2024 credits a share that 2025 takes
back beside the share 2026 takes back).

What the walk checks, for every order of the steps (each older year corrected, each year of this engine finalized, 2027
finalized) that the engine lets through:
- every step is either finalized or refused naming the standing statement of a year whose correction is still a step (an
  admissible correction that makes progress); from every state some order reaches the end (no dead end);
- at the end every year shows the figure by hand, per owner; a further correction of each year gives it again (a chain);
- the invariant (`exactly_once` with its parts half and the oracle) holds in every state;
- `main` (`pair_reading_grid_main.py`): wherever `origin/main`'s engine gives the figure by hand at the end of an
  order, this engine gives it too in that order.
"""
from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from tests.engine.pair_reading_grid_main import MAIN
from tests.weg_record_clock import at
from tests.weg_record_world import World

pytestmark = pytest.mark.no_db

D = Decimal
SOLL = 12000
CENT = D("0.01")
# The engine label each older engine freezes with (`World.finalize`); `main` is the record of m4.18.0 by `main`'s arithmetic.
LABEL = {"v0.4.0": "m4.4.0", "readable": "m4.10.0", "typed": "m4.10.0", "assigned": "m4.10.0", "v0.5.1": "m4.17.0",
         "main": "m4.18.0@main"}
ASSIGNED_MONTH = {"v0.4.0", "readable", "typed", "assigned"}
TRANSITION = {"v0.5.1", "main"}         # value-date engines; a #907 transition year after an assigned-month year
RELEASE = {"v0.4.0": 0, "readable": 1, "typed": 1, "assigned": 1, "v0.5.1": 2, "main": 3, "this": 4}


@dataclass(frozen=True)
class Case:
    a: str                  # the engine of 2025 (`LABEL`, or "this")
    b: str                  # the engine of 2026
    ha: int                 # Hausgeld 2025 of `o`
    x25: int                # another share of `o` in 2025 (15.03.2025, before `sh`), 0: none
    hb: int                 # Hausgeld 2026
    b26: int                # a share of `o` in 2026 (02.03.2026), 0: none
    plan: bool              # a plan reserve part of a tenth of the Hausgeld
    engine: str             # the engine of the corrections and of the years of this engine
    extra: str = ""         # "netted25", "netted26", "rebooked", "second", "former", "chain"
    z: str = ""             # "chain": the engine of 2024
    h24: int = 0            # "chain": Hausgeld 2024

    @property
    def years(self) -> tuple[int, ...]:
        return (2024, 2025, 2026) if self.extra == "chain" else (2025, 2026)

    def engine_of(self, year: int) -> str:
        return {2024: self.z, 2025: self.a, 2026: self.b}[year]

    def steps(self) -> tuple[str, ...]:
        """`c<year>`: correct an older year; `f<year>`: finalize a year of this engine as its root (2027 always)."""
        found = []
        for year in self.years:
            if self.engine_of(year) != "this":
                found.append(f"c{year}")
            elif year == 2026:
                found.append("f2026")
        return (*found, "f2027")

    def label(self) -> str:
        text = f"{self.a}>{self.b} hA{self.ha}{f'+x{self.x25}' if self.x25 else ''} hB{self.hb}{f'+b{self.b26}' if self.b26 else ''}"
        if self.extra == "chain":
            text = f"chain {self.z}>" + text + f" h24 {self.h24}"
        elif self.extra:
            text += f" {self.extra}"
        return text + (" plan" if self.plan else "") + f" @{self.engine}"


# ---------------------------------------------------------------------------------------------------------- the world
def world(case: Case, world_class=World) -> World:
    """The history up to the end of 2026 (the older years finalized at their time) and 2027's Hausgeld; no step done."""
    kwargs = {"soll": {y: {"o": SOLL, "b": SOLL} for y in range(2023, 2029)}}
    if case.plan:
        kwargs["plan"] = {y: Fraction(1, 10) for y in range(2023, 2029)}
    if case.extra == "former":
        kwargs["former"] = ("b",)
    w = world_class(**kwargs)
    if case.extra == "chain":
        w.book("hg24", "H", case.h24, "2024-06-01", "2024-06-01")
        if case.z == "assigned":            # one year earlier (#1120): v0.5.0 credits a share valued 2025 by its assigned month
            w.book("p0", "R", 600, "2025-01-05", "2025-01-05", assigned=(2024, 12))
        else:
            w.book("p0", "R", 600, "2024-11-10", "2024-11-10")
        _finalize_older(w, 2024, "2025-01-20", case.z)
        w.storno("p0", "2025-02-10T13:00", as_name="q0")
    w.book("hg", "H", case.ha, "2025-06-01", "2025-06-01")
    if case.x25:
        w.book("x25", "R", case.x25, "2025-03-15", "2025-06-02")
    if case.extra == "netted25":
        w.book("n", "R", 500, "2025-05-01", "2025-06-03")
    if case.a == "assigned":
        w.book("sh", "R", 1000, "2026-01-05", "2026-01-05", assigned=(2025, 12))
    else:
        w.book("sh", "R", 1000, "2025-11-20", "2025-11-20")
    if case.extra == "netted25":
        w.storno("n", "2026-01-10T10:00")           # reversed before 2025 is finalized: both halves in 2025
    if case.extra == "second":
        w.book("hgb", "H", 11600, "2025-06-01", "2026-01-06", owner="b")
        w.book("shb", "R", 1000, "2025-10-01", "2026-01-07", owner="b")
    if case.extra == "former":
        w.book("shb", "R", 400, "2025-07-01", "2026-01-07", owner="b")
    if case.a == "this":
        assert w.finalize(2025, "2026-01-20", engine=case.engine) is not None, w.refusals
    else:
        _finalize_older(w, 2025, "2026-01-20", case.a)
    w.storno("sh", "2026-02-10T13:00", as_name="q")
    if case.extra in ("second", "former"):
        w.storno("shb", "2026-02-11T13:00", as_name="qb")
    if case.extra == "rebooked":
        w.book("sh2", "R", 1000, "2025-11-20", "2026-02-20")
    w.book("hg26", "H", case.hb, "2026-03-01", "2026-03-01")
    if case.b26:
        w.book("sh26", "R", case.b26, "2026-03-02", "2026-03-02")
    if case.extra == "netted26":
        w.book("n6", "R", 500, "2026-04-01", "2026-04-01")
        w.storno("n6", "2026-05-01T10:00")
    if case.extra == "second":
        w.book("hgb26", "H", 12000, "2026-03-01", "2026-03-03", owner="b")
    if case.b != "this":
        _finalize_older(w, 2026, "2026-12-20", case.b)
    w.book("hg27", "H", SOLL, "2027-03-01", "2027-03-01")
    if case.extra == "second":
        w.book("hgb27", "H", SOLL, "2027-03-01", "2027-03-02", owner="b")
    return w


def _finalize_older(w: World, year: int, when: str, engine: str) -> None:
    if engine == "typed":
        w.typed_next = True
    assert w.finalize(year, when, engine=LABEL[engine]) is not None, (year, engine, w.refusals)


def apply(w: World, step: str, number: int, engine: str):
    """Do one step on the world; the refusal, or None where it was finalized (a refused correction draft is discarded)."""
    year = int(step[1:])
    moment = at("2027-04-01") + timedelta(days=2 * number)
    if step[0] == "c":
        w.correct(year, moment)
    member = w.finalize(year, moment + timedelta(hours=1), engine=engine)
    if member is None:
        refusal = w.refusals[-1][1]
        if w.draft(year) is not None and w.draft(year).index > 0:
            w.discard(year)
        return refusal
    return None


# ---------------------------------------------------------------------------------------------------------- by hand
def cover(base: int, shares: list[int]) -> tuple[int, list[int]]:
    """(the covered total, what each share covers) in their order: the Soll less the base, at most the positive shares."""
    room = max(SOLL - base, 0)
    total = min(max(sum(shares), 0), room)
    left, each = total, []
    for share in shares:
        got = min(share, left) if share > 0 else 0
        each.append(got)
        left -= got
    return total, each


def relied(case: Case) -> bool:
    """A correction of 2025 keeps the credit of `sh` (design of #916, §3.6 (i)): always where `sh` is dated in 2025; a share valued
    in 2026 that v0.5.0 credited by its assigned month only where another chain relied on it, a #907 transition year of 2026
    (m4.12.0 to m4.17.x) that left it out. Otherwise it goes to its value-date period and nets with its Storno there."""
    return case.a != "assigned" or case.b == "v0.5.1"


def take_back_year(case: Case, order: tuple[str, ...], *, owner: str = "o") -> int:
    """The year that takes the credit of `sh` (of `shb` for the second or former owner) back: see the module docstring."""
    holds = case.b == "this" or (case.b in TRANSITION and case.a in ASSIGNED_MONTH)
    if not holds:
        return 2027
    if case.extra == "chain":
        return 2026
    alone = owner != "o" or (case.b26 == 0 and case.extra != "rebooked")
    # both halves still older and 2025 readable for the owner (an older 2025 credited a former owner nothing, #917)
    both_older = case.b != "this" and case.a == "readable" and not (owner == "b" and case.extra == "former")
    first = order.index("f2027")
    if alone and both_older and first < order.index("c2026") and first < order.index("c2025"):
        return 2027
    return 2026


def by_hand(case: Case, order: tuple[str, ...]) -> dict[tuple[str, int], Decimal]:
    """What every year shows for each owner at the end of `order`, by the rule of row 16 (plain arithmetic)."""
    figures: dict[tuple[str, int], int] = {}
    hausgeld = {2025: case.ha, 2026: case.hb, 2027: SOLL}
    base_less = {2024: 0, 2025: 0, 2026: 0, 2027: 0}
    shares: dict[int, list[int]] = {2024: [], 2025: [], 2026: [], 2027: []}
    if case.extra == "chain":
        hausgeld[2024] = case.h24
        c0, _ = cover(case.h24, [600])
        figures[("o", 2024)] = case.h24 + c0
        base_less[2025] += c0               # 2025 (a #907 transition year) holds the Storno of `p0` beside `sh`
    if case.x25:
        shares[2025].append(case.x25)
    if relied(case):
        shares[2025].append(1000)
        _, each = cover(hausgeld[2025] - base_less[2025], shares[2025])
        c = each[-1]
        t = take_back_year(case, order)
        base_less[t] += c
    else:
        c, t = 0, 2027                      # `sh` and its Storno net where `sh` lands; nothing is credited or taken back
    landing = t if case.extra != "chain" else (2026 if case.b == "this" else 2027)
    if case.extra == "rebooked":
        shares[landing].append(1000)        # booked again after the Storno: a late booking of 2025, where the Storno lands
    if case.b26:
        shares[2026].append(case.b26)
    for year in (2025, 2026, 2027):
        base = hausgeld[year] - base_less[year]
        total, _ = cover(base, shares[year])
        figures[("o", year)] = base + total
    if case.extra == "second":
        cb, _ = cover(11600, [1000])
        tb = take_back_year(case, order, owner="b")
        figures.update({("b", 2025): 11600 + cb, ("b", 2026): SOLL - (cb if tb == 2026 else 0),
                        ("b", 2027): SOLL - (cb if tb == 2027 else 0)})
    if case.extra == "former":
        tb = take_back_year(case, order, owner="b")
        figures.update({("b", 2025): 400, ("b", 2026): -400 if tb == 2026 else 0, ("b", 2027): -400 if tb == 2027 else 0})
    return {key: D(value).quantize(CENT) for key, value in figures.items()}


# ---------------------------------------------------------------------------------------------------------- the walk
def _invariants(w: World) -> list[str]:
    from app.engine.payment_placement import Placement
    from app.engine.payment_record import exactly_once, reproduce_record, unreproduced_fields

    rows = list(w.rows.values())
    standing = [w.standing(y).statement for y in sorted(w.chains) if w.standing(y) is not None]
    members = [m.statement for chain in w.chains.values() for m in chain if m.final]
    reader = Placement(rows, members, (standing[0].period_start, standing[0].period_end), None, reproduce=reproduce_record,
                       unreproduced=unreproduced_fields, lam=w.lam_map())
    return exactly_once(rows, standing, holdings=lambda x: x.cash_of if x.has_record else reader.holdings(x)[0], reader=reader)


def _shown(w: World, owners) -> dict[tuple[str, int], Decimal]:
    found = {}
    for name in owners:
        owner = w.owner_ids[name]
        for year in sorted(w.chains):
            standing = w.standing(year)
            if standing is not None:
                found[(name, year)] = standing.statement.paid.get(owner, D("0.00"))
    return found


def outcomes(case: Case, *, invariants: bool = True, world_class=World) -> tuple[dict, list[str]]:
    """(the figures at the end of every order the engine lets through, keyed by the order; the problems found)."""
    steps = case.steps()
    owners = ("o", "b") if case.extra in ("second", "former") else ("o",)
    problems: list[str] = []
    ends: dict[tuple, dict] = {}
    states = {(): world(case, world_class)}
    edges: dict[tuple, list[tuple]] = {}
    queue = [()]
    while queue:
        done = queue.pop()
        w = states[done]
        if invariants:
            problems += [f"after {done}: {v}" for v in _invariants(w)]
        pending = [s for s in steps if s not in done]
        edges[done] = []
        for step in pending:
            if step == "f2027" and "f2026" in pending:
                continue                                # no 2027 before 2026 has a statement
            child = copy.deepcopy(w)
            refusal = apply(child, step, len(done), case.engine)
            if refusal is None:
                nxt = (*done, step)
                states[nxt] = child
                edges[done].append(nxt)
                queue.append(nxt)
                continue
            named = refusal.statement.period_start.year
            standing = w.standing(named)
            if f"c{named}" not in pending or standing is None or standing.statement.id != refusal.statement.id:
                problems.append(f"after {done}: {step} refused ({refusal.code}, {refusal.reason}) naming {named}, "
                                "which is no pending correction")
        if not pending:
            got = _shown(w, owners)
            ends[done] = got
            want = by_hand(case, done)
            for key, value in sorted(want.items()):
                if got.get(key, D("0.00")) != value:
                    problems.append(f"after {done}: {key[0]} {key[1]} paid {got.get(key)}, by hand {value}")
            for year in (*case.years, 2027):
                # A further correction of every year, for both engines (#1120): a credit of an older year that another chain
                # relied on stays, also once that chain's transition year is corrected by a record that took the Storno back
                # against it (`Placement.relied`); before #1120 the further correction of 2025 dropped `sh` (2025 assigned).
                again = copy.deepcopy(w)
                refusal = apply(again, f"c{year}", len(done), case.engine)
                if refusal is not None:
                    problems.append(f"after {done}: a further correction of {year} refused ({refusal.code}, {refusal.reason})")
                    continue
                for name in owners:
                    shown = again.standing(year).statement.paid.get(again.owner_ids[name], D("0.00"))
                    if (name, year) in want and shown != want[(name, year)]:
                        problems.append(f"after {done}: a further correction of {year} shows {name} {shown}, "
                                        f"by hand {want[(name, year)]}")
    reach, grew = set(ends), True
    while grew:
        grew = False
        for state, children in edges.items():
            if state not in reach and any(child in reach for child in children):
                reach.add(state)
                grew = True
    problems += [f"no way out after {state}" for state in sorted(set(edges) - reach)]
    return ends, problems


# ---------------------------------------------------------------------------------------------------------- the grid
def _pairs():
    older = ("v0.4.0", "readable", "typed", "assigned", "v0.5.1", "main", "this")
    for a in older:
        for b in ("v0.5.1", "main", "this"):
            if RELEASE[b] >= RELEASE[a] and (a != "this" or b == "this"):
                yield a, b


B_SIDES = ((10000, 0), (12000, 0), (10000, 400), (11800, 400), (12000, 1000), (10000, 1200))
CORE = [Case(a, b, ha, x25, hb, b26, plan, engine)
        for (a, b), ha, x25, (hb, b26), engine in itertools.product(
            _pairs(), (11000, 11600, 12000), (0, 300), B_SIDES, ("m4.18.0", "m4.19.0"))
        for plan in ((False, True) if ha == 11000 else (False,))]
SIDE = [replace(Case(a, b, ha, 0, hb, b26, False, engine), extra=extra)
        for extra in ("netted25", "netted26", "rebooked", "second", "former")
        for a, b in (("v0.4.0", "v0.5.1"), ("readable", "v0.5.1"), ("readable", "this"), ("v0.5.1", "v0.5.1"))
        for ha, (hb, b26) in itertools.product((11000, 11600), ((12000, 0), (10000, 400), (12000, 1000)))
        for engine in ("m4.18.0", "m4.19.0")]
CHAIN = [Case(a, b, ha, 0, hb, b26, plan, engine, extra="chain", z=z, h24=h24)
         for z, a, b, h24, ha, (hb, b26), plan, engine in itertools.product(
             ("v0.4.0", "readable", "assigned"), ("v0.5.1", "main"), ("v0.5.1", "this"), (11400, 11800), (11000, 11600),
             ((10000, 400), (12000, 0)), (False, True), ("m4.18.0", "m4.19.0"))
         # one year earlier (#1120, line `1161-m418-interim-one-year-earlier`): 2024 by its assigned month, 2025 by v0.5.1
         if z != "assigned" or a == "v0.5.1"]
CASES = CORE + SIDE + CHAIN


@pytest.mark.parametrize("case", CASES, ids=Case.label)
def test_a_pair_held_across_older_and_new_years_ends_at_the_hand_figures_in_every_order(case):
    ends, problems = outcomes(case)
    assert problems == [], problems[:6]
    if case.engine == "m4.18.0" and case.extra != "former":
        # where `main` shows the figure by hand at the end of an order, this engine shows it too (literals of `main`)
        code = {"c2024": "z", "c2025": "a", "c2026": "b", "f2026": "B", "f2027": "c"}
        owners = ("o", "b") if case.extra == "second" else ("o",)
        for part in filter(None, MAIN.get(case.label().replace(" plan", "").removesuffix(" @m4.18.0"), "").split("; ")):
            orders, figures = part.split("=")
            for order, got in ends.items():
                if "".join(code[s] for s in order) in orders.split():
                    shown = "/".join(str(int(got[(name, y)])) for name in owners for y in (*case.years, 2027))
                    assert shown == figures, (order, shown, figures)


def test_the_literals_of_main_hold_the_finding_of_review_round_4_at_the_hand_figures():
    """The finding of review round 4 is one of the orders `main` gets right (2025 readable by v0.5.0, 2026 by v0.5.1 with a share of
    its own of 1.000,00 €, 2025 corrected first: 12.000,00 € each year), and the table holds all 1.280 orders it was cut from."""
    assert MAIN["readable>v0.5.1 hA11000 hB12000+b1000"].startswith("abc acb")
    assert MAIN["readable>v0.5.1 hA11000 hB12000+b1000"].split("=")[1].split(";")[0] == "12000/12000/12000"
    assert sum(len(part.split("=")[0].split()) for text in MAIN.values() for part in text.split("; ")) == 1280


def test_the_invariant_names_a_take_back_that_a_statement_deferred_when_it_was_finalized(monkeypatch):
    """The parts half of `exactly_once` names a take-back that a correction deferred: the take-back of D1 (2025 by v0.4.0, which
    cannot be read) finalized by its own rule with `Placement.pin` deferring take-backs (the code of review round 3). Fails
    when the invariant's check of a deferred take-back is removed (the surviving mutant of review round 4)."""
    from app.engine.payment_placement import Placement

    case = Case("v0.4.0", "v0.5.1", 11000, 0, 10000, 400, False, "m4.19.0")
    w = world(case)
    pin = Placement.pin

    def deferring(self, owner, unit, *, storno=None, take_back=False):
        return pin(self, owner, unit, storno=storno)

    with monkeypatch.context() as patch:
        patch.setattr(Placement, "pin", deferring)
        assert apply(w, "c2026", 0, case.engine) is None
    names = w.names()
    deferred = [v for v in _invariants(w) if "is deferred (only a credit counts by its own rule)" in v]
    assert len(deferred) == 1 and names[w.rows["q"].id] == "q" and str(w.rows["q"].id) in deferred[0], deferred
