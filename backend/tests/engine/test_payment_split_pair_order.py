"""A reserve share credited by one older year and reversed in the next older year, corrected in every order (#1119).

Review round 3 of PR #1161: the correction of the Storno's year was let through first (nothing was deferred yet) and deferred its
take-back, which then counted by its own rule: its negative cash sat among the shares of that year and took their cover. The
correction of the payment's year then pinned the credit to that take-back. Row D1 in that order: 2026' 10.000,00, 2025' 11.000,00,
400,00 € short of the 21.400,00 € the bank holds against an unpaid Soll of 24.000,00 €. The rule since (ADR 0018,
`docs/m4-weg-abrechnung.md` §2.4): only the credit defers (a `kept` payment, or a `netted` pair as one); a take-back never does. It
refuses, naming the older statement it cannot read (here the payment's year, which lies before it), so that year is corrected first.

The shapes (one owner `o`, a Soll of 12.000,00 € each year; with or without a plan reserve part of a tenth):
- 2025 by an older engine: v0.4.0 (`m4.4.0`, its ledger books no split), v0.5.0 (`m4.10.0`) with a figure typed in (its amounts are
  not reproduced), or v0.5.0 crediting by the assigned month a share valued in 2026 that its value-date ledger books no split for:
  each cannot be read for the owner; or v0.5.0 whose split is what the rule gives (`readable`), so that both orders are let through;
  the owner pays a Hausgeld `hA` and a Rücklagenanteil `sh` of 1.000,00 €;
- `sh` is reversed on 10.02.2026 (`q`); 2026 by v0.5.1 (`m4.17.0`) holds `q` in cash, a Hausgeld `hB` and a share `sh26` of `b`; its
  ledger books the split of `sh26` alone, which the rule over what 2026 holds (`q` among it) does not give, so 2026 cannot be read
  either (a 2026 whose room is smaller than what `sh26` exceeds the Storno by reads alike both ways and is readable: no deferral,
  not drawn here);
- 2027: a Hausgeld of 12.000,00 €, no statement.

By hand (the year that holds the payment credits it by its own cover, the year of the Storno takes back exactly that, row 16; the
other shares of that year share what its Hausgeld less the take-back leaves of the Soll):
    c = min(1.000, max(12.000 - hA, 0));   2025' = hA + c;   2026' = hB - c + min(b, max(12.000 - (hB - c), 0));   2027 = 12.000.
- D1 (hA 11.000, hB 10.000, b 400): c 1.000; 2025' 12.000,00; 2026' 9.000 + 400 = 9.400,00; Σ 21.400,00 = the bank's
  11.000 + 1.000 - 1.000 + 10.000 + 400.
- 2026 tight (hB 11.800): 2026' 10.800 + min(400, 1.200) = 11.200,00; Σ 2025-2026 23.200,00 = the bank's.
- 2025 partial (hA 11.600): c 400; 2025' 12.000,00; 2026' (hB 10.000) 9.600 + 400 = 10.000,00; Σ 22.000,00 = the bank's.
- A share larger than the take-back (b 1.200, hB 10.000): 2026' 9.000 + 1.200 = 10.200,00; Σ 22.200,00 = the bank's.

What the walk checks, in every state reached by finalizing corrections in every order that the rule lets through: every year is
computed, and refused or not as the rule says by hand (`_expected`: the correction of 2026 waits for a 2025 that cannot be read
until 2025 is corrected; the correction of 2025 is never refused before 2026 is corrected; while 2025' holds its credit by its own
rule, a new year and a further correction of 2025' wait for 2026, R4); the invariant (`exactly_once` with its parts half and the oracle) holds;
every state reaches the end, in which nothing is refused, 2025' and 2026' show the figures above, a further correction of either
year gives them again (a correction chain) and 2027 computes 12.000,00. The figures by hand never come from the placement. The
property test draws this shape too (`template` "split" in `test_weg_record_property.py`); the netted pairs of one statement are in
`test_payment_pending_order.py`.
"""
from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from app.engine.payment_placement import PENDING, Placement, RecordRefusal
from app.engine.payment_record import exactly_once, reproduce_record, unreproduced_fields
from tests.weg_record_clock import at
from tests.weg_record_world import World

pytestmark = pytest.mark.no_db

D = Decimal
SOLL = 12000
YEARS = (2025, 2026)


@dataclass(frozen=True)
class Shape:
    older: str          # "v0.4.0", "typed" or "assigned": why 2025 cannot be read; "readable": it can
    ha: int
    hb: int
    b: int
    plan: bool          # a plan reserve part of a tenth of the Hausgeld

    def by_hand(self) -> dict[int, Decimal]:
        c = min(1000, max(SOLL - self.ha, 0))
        hb = self.hb - c
        cents = D("0.01")
        return {2025: D(self.ha + c).quantize(cents), 2026: D(hb + min(self.b, max(SOLL - hb, 0))).quantize(cents),
                2027: D(SOLL).quantize(cents)}

    def world(self) -> World:
        plan = {y: Fraction(1, 10) for y in range(2024, 2029)} if self.plan else None
        w = World(soll={y: {"o": SOLL, "b": SOLL} for y in range(2024, 2029)}, plan=plan)
        w.book("hg", "H", self.ha, "2025-06-01", "2025-06-01")
        if self.older == "assigned":
            w.book("sh", "R", 1000, "2026-01-05", "2026-01-05", assigned=(2025, 12))
        else:
            w.book("sh", "R", 1000, "2025-11-20", "2025-11-20")
        if self.older == "typed":
            w.typed_next = True
        assert w.finalize(2025, "2026-01-20", engine="m4.4.0" if self.older == "v0.4.0" else "m4.10.0") is not None
        # a typed-in figure froze one euro more than the rule gives (`World.finalize`)
        assert (self.older == "typed") == bool(w.typed_ids)
        w.storno("sh", "2026-02-10T13:00", as_name="q")
        w.book("hg26", "H", self.hb, "2026-03-01", "2026-03-01")
        w.book("sh26", "R", self.b, "2026-03-02", "2026-03-02")
        assert w.finalize(2026, "2026-12-20", engine="m4.17.0") is not None
        w.book("hg27", "H", SOLL, "2027-03-01", "2027-03-01")
        return w


SHAPES = [Shape(older, ha, hb, b, plan) for older, ha, (hb, b), plan in itertools.product(
    ("v0.4.0", "typed", "assigned", "readable"), (11000, 11600), ((10000, 400), (11800, 400), (10000, 1200)), (False, True))]


def _describe(shape: Shape) -> str:
    return f"{shape.older} hA {shape.ha} hB {shape.hb} b {shape.b}{' plan 1/10' if shape.plan else ''}"


def _state(shape: Shape, steps: tuple) -> World:
    """The world after the corrections `steps` (years, in order) were made and finalized by this engine."""
    w = shape.world()
    for number, year in enumerate(steps):
        w.correct(year, at("2027-04-01") + timedelta(days=2 * number))
        assert w.finalize(year, at("2027-04-01") + timedelta(days=2 * number + 1)) is not None, (steps, w.refusals[-1:])
    return w


def _compute(w: World, year: int):
    """(the refusal or None, the record) of the draft of `year` as it would compute now: a correction of the standing statement,
    or the root of a year without one. The world is not changed."""
    w = copy.deepcopy(w)
    if w.standing(year) is not None and w.draft(year) is None:
        w.correct(year, w.clock + timedelta(minutes=1))
    try:
        return None, w.compute(year)
    except RecordRefusal as refusal:
        return refusal, None


def _corrected(w: World, year: int) -> bool:
    standing = w.standing(year)
    return standing is not None and standing.statement.placed


def _expected(shape: Shape, w: World, year: int):
    """The rule by hand: (the year a refusal names, whether it is R4), or None where the year computes. Before 2025 is corrected,
    2027 cannot take the Storno back (2025 or, where 2025 can be read, 2026 cannot be read); 2025' counts its credit by its own rule
    while 2026 stands uncorrected, so a new year and a further correction of 2025' wait for 2026 (R4)."""
    a, b = _corrected(w, 2025), _corrected(w, 2026)
    readable = shape.older == "readable"
    if year == 2025:
        return (2026, True) if a and not b else None
    if year == 2026:
        return None if a or readable else (2025, False)
    if not a:
        return None if b else (2026 if readable else 2025, False)
    return None if b else (2026, True)


def _invariants(w: World) -> list[str]:
    rows = list(w.rows.values())
    standing = [w.standing(y).statement for y in sorted(w.chains) if w.standing(y) is not None]
    members = [m.statement for chain in w.chains.values() for m in chain if m.final]
    reader = Placement(rows, members, (standing[0].period_start, standing[0].period_end), None, reproduce=reproduce_record,
                       unreproduced=unreproduced_fields, lam=w.lam_map())
    return exactly_once(rows, standing, holdings=lambda x: x.cash_of if x.has_record else reader.holdings(x)[0], reader=reader)


def walk(shape: Shape) -> list[str]:
    """Every order of the corrections of 2025 and 2026 that the rule lets through; the problems found (empty when it holds)."""
    owner = None
    problems: list[str] = []
    want = shape.by_hand()
    stack, seen, ends = [()], set(), set()
    while stack:
        steps = stack.pop()
        if steps in seen:
            continue
        seen.add(steps)
        w = _state(shape, steps)
        owner = w.owner_ids["o"]
        problems += [f"after {steps}: {v}" for v in _invariants(w)]
        refused_any = False
        for year in (*YEARS, 2027):
            refused, record = _compute(w, year)
            got = None if refused is None else (refused.statement.period_start.year, refused.reason == PENDING)
            expected = _expected(shape, w, year)
            if got != expected:
                problems.append(f"after {steps}: {year} refused {got and (refused.code, refused.reason, got[0])}, "
                                f"expected {expected}")
            refused_any |= refused is not None
            if refused is None and year == 2027 and record.paid(owner) != want[2027]:
                problems.append(f"after {steps}: 2027 paid {record.paid(owner)}, by hand {want[2027]}")
            if refused is None and year in YEARS:
                if _corrected(w, year):         # a further correction of a corrected year gives its figure again
                    if record.paid(owner) != want[year]:
                        problems.append(f"after {steps}: a further correction of {year} paid {record.paid(owner)}, by hand {want[year]}")
                elif year not in steps:
                    stack.append((*steps, year))
        if not refused_any:
            ends.add(steps)
            for year in YEARS:
                paid = w.standing(year).statement.paid.get(owner, D("0.00"))
                if paid != want[year]:
                    problems.append(f"after {steps}: {year}' paid {paid}, by hand {want[year]}")
    reach, grew = set(ends), True
    while grew:
        grew = False
        for state in seen - reach:
            if any(state + (year,) in reach for year in YEARS):
                reach.add(state)
                grew = True
    problems += [f"no way out after {state}" for state in sorted(seen - reach)]
    if not ends:
        problems.append("no order ends with nothing refused")
    return problems


@pytest.mark.parametrize("shape", SHAPES, ids=_describe)
def test_a_share_credited_by_one_older_year_and_reversed_in_the_next_ends_at_the_hand_figures_in_every_order(shape):
    assert walk(shape) == []


def test_row_d1_corrected_from_the_storno_year_first_waits_for_the_payment_year_and_ends_at_the_figures_by_hand():
    # The order of review round 3, by hand: the correction of 2026 is refused while 2025 (v0.4.0, no split) cannot be read, naming
    # 2025; 2025' holds `sh` kept by its own rule (deferred: 2026 cannot be read either): 1.000,00 / 1.000,00, 12.000,00; 2027 waits
    # for 2026 (R4); 2026' takes back -1.000,00 / -1.000,00 and covers `sh26` with what 10.000 - 1.000 leaves of 12.000: 400,00;
    # 9.400,00. Σ 21.400,00 = the bank's 11.000 + 1.000 - 1.000 + 10.000 + 400.
    shape = Shape("v0.4.0", 11000, 10000, 400, False)
    w = shape.world()
    refused, _ = _compute(w, 2026)
    assert (refused.code, refused.reason, refused.statement.period_start.year) == (
        "weg_older_statement_correction_required", "parts", 2025)
    w = _state(shape, (2025,))
    names, owner = w.names(), w.owner_ids["o"]
    kept = {names[e.movement_id]: (e.role, str(e.paid), str(e.out)) for e in w.standing(2025).statement.entries}
    assert kept["sh"] == ("kept", "1000.00", "1000.00") and w.standing(2025).statement.paid[owner] == D("12000.00")
    assert _compute(w, 2027)[0].reason == PENDING
    w = _state(shape, (2025, 2026))
    taken = {names[e.movement_id]: (e.role, str(e.paid), str(e.out)) for e in w.standing(2026).statement.entries}
    assert taken["q"] == ("taken_back", "-1000.00", "-1000.00") and taken["sh26"] == ("received", "400.00", "400.00")
    assert w.standing(2026).statement.paid[owner] == D("9400.00")
    assert _invariants(w) == []


def test_the_walk_finds_a_take_back_that_defers(monkeypatch):
    """The mutant of the rule: a take-back defers like a credit (the code of review round 3). The walk finds it on row D1."""
    pin = Placement.pin

    def deferring(self, owner, unit, *, storno=None, take_back=False):
        return pin(self, owner, unit, storno=storno)

    monkeypatch.setattr(Placement, "pin", deferring)
    found = walk(Shape("v0.4.0", 11000, 10000, 400, False))
    assert "after (2026, 2025): 2025' paid 11000.00, by hand 12000.00" in found, found[:5]
