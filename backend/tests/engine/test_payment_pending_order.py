"""R4 over every deferred unit at once: who waits, which statement is named, and that the corrections always end the wait (#1119).

The rule (ADR 0018, `docs/m4-weg-abrechnung.md` §2.4): while a correction of an older chain holds a unit by its own rule because an
older statement's part of it cannot be read (*deferred*), every statement refuses with R4 except one that replaces a standing
statement of an older engine; the refusal names, of all the older statements that a deferred part cannot be read of, the first by
period. Review round 2 of PR #1161 found the rule before it in a dead end: it let through only the correction of the year a
deferral named and refused it for every other deferral, so two pairs that two different years cannot be read for made each of those
years wait for the other.

The shapes are enumerated, not drawn: netted pairs (a Rücklagenanteil of December 2024, assigned to January of the year that holds
it, with its Storno on the same day), held by 2025, whose correction 2025' of this engine is finalized first and defers them, or by
the root of the first later year, which defers them only once it is corrected; each pair is listed by the late split row for 2024 of
any of the later older roots, together with a payment of that root's own (a row of several units, so the part of the pair cannot be
told). From every state, every year is computed: a correction that replaces an older statement must compute, everything else must
compute when nothing is open and be refused naming the expected year when something is; the corrections that compute are followed
in every order, the invariant (`exactly_once` with its parts half) holds in every state, and every state reaches one in which nothing
is refused. The expected name comes from the rule alone (`_expected_name`), never from the placement. 2024' holds nothing of the
pairs: it is computed in every state and not followed. The property test draws none of these shapes (its world never books two
late rows of several units that name pairs one correction holds), so this enumeration is their guard. From #1120 the first year
without a statement also carries the payment of its own that each such late year listed in its row, and refuses (R1, row) naming
the first of these years that still stands as an older one, until its correction drops the row (`_expected_row`).
"""
from __future__ import annotations

import itertools
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.engine.payment_placement import (
    LEVY_WITHOUT_BLOCK, PENDING, R1, ROW, Ledger, Placement, RecordRefusal, Statement,
)
from app.engine.payment_record import build_payment_record, exactly_once, reproduce_record, unreproduced_fields

pytestmark = pytest.mark.no_db

D = Decimal
OWNER = uuid.UUID(int=7)
RN, LEVY = "RUECKLAGENANTEIL", "SONDERZAHLUNG"
PLAN = {OWNER: D("12000.00")}
AMOUNTS = ("1000.00", "200.00", "600.00")
LATE = (2026, 2027, 2028)


def period(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def when(text: str) -> datetime:
    return datetime.fromisoformat(text if "T" in text else text + "T12:00").replace(tzinfo=timezone.utc)


def pay(value_date, booked, amount, assigned, *, kind=RN, direction="IN"):
    return SimpleNamespace(
        id=uuid.uuid4(), owner_profile_id=OWNER, payment_type=kind, direction=direction, amount=D(amount),
        period_year=assigned[0], period_month=assigned[1], value_date=date.fromisoformat(value_date), status="booked",
        booked_at=when(booked), reversed_by_id=None, reverses_id=None)


def storno(original, booked):
    row = SimpleNamespace(**{**vars(original), "id": uuid.uuid4(), "direction": "OUT" if original.direction == "IN" else "IN",
                             "booked_at": when(booked), "reversed_by_id": None, "reverses_id": original.id})
    original.reversed_by_id = row.id
    return row


def older(year: int, finalized: str, version: str = "m4.10.0", ledger: Ledger | None = None) -> Statement:
    ident = uuid.uuid4()
    return Statement(*period(year), when(finalized), version, plan_soll=PLAN, id=ident, chain=ident, ledger=ledger)


@dataclass(frozen=True)
class Pair:
    holder: int                      # 2025, or the first late year: the year whose statement holds both halves
    listed: frozenset = frozenset()  # the late years whose late split row for 2024 lists the pair with a payment of their own
    direction: str = "IN"            # OUT: a refund and its Storno


class History:
    """The movements and the finalized statements of one shape: the roots of 2024 and 2025 and of each late year by m4.10.0,
    in the order of their years; `next` is the first year without a statement. `levy`: a Sonderzahlung of 2024 that the root of
    that year counts, with 2024 finalized by v0.4.0 (no levy block)."""

    def __init__(self, pairs, late=LATE, levy=None):
        self.pairs, self.late, self.next = tuple(pairs), tuple(late), late[-1] + 1
        self.rows, self.units = [], []
        for number, pair in enumerate(self.pairs):
            booked = "2025-06-01" if pair.holder == 2025 else f"{pair.holder}-01-15"
            payment = pay(f"2024-12-{10 + number}", booked, AMOUNTS[number], (pair.holder, 1), direction=pair.direction)
            self.units.append((payment, storno(payment, booked + "T13:00")))
            self.rows += self.units[-1]
        root24 = older(2024, "2025-02-01", "m4.4.0" if levy else "m4.10.0")
        self.members = {2024: [root24], 2025: [older(2025, "2025-06-02")]}
        self.own: dict[int, SimpleNamespace] = {}
        for year in self.late:
            listed = {payment.id for (payment, _), pair in zip(self.units, self.pairs) if year in pair.listed}
            ledger = Ledger()
            if listed:
                self.own[year] = pay("2024-07-10", f"{year}-01-10", "400.00", (2024, 7))
                self.rows.append(self.own[year])
                ledger = Ledger(late=((OWNER, date(2024, 12, 31), D("400.00")),),
                                late_listed=frozenset(listed | {self.own[year].id}))
            self.members[year] = [older(year, f"{year}-02-01", ledger=ledger)]
        if levy:
            self.levy = pay("2024-12-05", f"{levy}-01-20", "500.00", (levy, 1), kind=LEVY)
            self.rows.append(self.levy)
        self.clock = when(f"{self.late[-1]}-03-01")
        self.ticks = 0

    def at(self) -> datetime:
        self.ticks += 1
        return self.clock + timedelta(days=self.ticks)


def statements(members) -> list[Statement]:
    return [s for chain in members.values() for s in chain]


def standing(members) -> list[Statement]:
    return [members[year][-1] for year in sorted(members)]


def placed(members, year: int) -> bool:
    return year in members and members[year][-1].placed


def record(history: History, members, year: int, chain=None):
    """The record of the draft of `year`: a correction of its chain (the root's, unless `chain` names one), or a root."""
    chain = chain or (members[year][0].chain if year in members else None)
    return build_payment_record(history.rows, *period(year), statements=statements(members), chain=chain, plan_soll=PLAN,
                                unit_owners={OWNER: True})


def refusal(history: History, members, year: int, chain=None):
    try:
        record(history, members, year, chain)
    except RecordRefusal as refused:
        return refused
    return None


def finalize(history: History, members, year: int, chain=None):
    """The members after the draft of `year` is finalized by this engine with what its record froze."""
    chain = chain or (members[year][0].chain if year in members else None)
    frozen = record(history, members, year, chain)
    ident = uuid.uuid4()
    statement = Statement(*period(year), history.at(), "m4.19.0", paid=frozen.paid_by_owner(), plan_soll=PLAN, id=ident,
                          chain=chain or ident, entries=frozen.entries, levy_paid=frozen.levy_by_owner(),
                          unit_owners={OWNER: True}, ledger=None)     # a record alone: this walk computes no reserve ledger
    after = {y: list(chain_members) for y, chain_members in members.items()}
    after.setdefault(year, []).append(statement)
    after[year].sort(key=lambda s: s.finalized_at)
    return after


def reader(history: History, members) -> Placement:
    return Placement(history.rows, statements(members), period(2024), None, reproduce=reproduce_record,
                     unreproduced=unreproduced_fields)


def _expected_name(history: History, members) -> int | None:
    """The rule by hand: a pair is open while a statement of this engine holds it and a year whose late row lists it still
    stands as an older one (the first of them by period is the one its part cannot be read of); R4 names the first by period of
    these years over all open pairs."""
    named = []
    for pair in history.pairs:
        if placed(members, pair.holder):
            unread = sorted(year for year in pair.listed if not placed(members, year))
            if unread:
                named.append(unread[0])
    return min(named, default=None)


def _expected_row(history: History, members) -> int | None:
    """The rule by hand for the first year without a statement (#1120): it carries the payment of its own that a late year booked
    after 2024 was finalized (`own`), which that year's late split row for 2024 names together with a pair (a row of several units);
    while that year stands as an older one the statement refuses (R1, row) naming it, the first by period; the correction of the
    year drops the row."""
    return min((year for year in history.own if not placed(members, year)), default=None)


def walk(history: History) -> list[str]:
    """Every order of the corrections that compute, from 2025' on; the problems found (empty when the rule holds)."""
    problems: list[str] = []
    first = finalize(history, history.members, 2025)
    stack, seen, edges, settled = [(first, ())], set(), defaultdict(list), set()
    while stack:
        members, path = stack.pop()
        if path in seen:
            continue
        seen.add(path)
        problems += [f"after {path}: {v}" for v in exactly_once(history.rows, standing(members), reader=reader(history, members))]
        name = _expected_name(history, members)
        waiting = False
        for year in (2024, 2025, *history.late, history.next):
            replaces = year in members and not placed(members, year)
            refused = refusal(history, members, year)
            got = None if refused is None else (refused.code, refused.reason, refused.statement.period_start.year)
            want = None if replaces or name is None else (R1, PENDING, name)
            if want is None and year == history.next and (row := _expected_row(history, members)) is not None:
                want = (R1, ROW, row)
            if got != want:
                problems.append(f"after {path}: {year} ({'replaces an older statement' if replaces else 'no older one'}) "
                                f"refused {got}, expected {want}")
            waiting |= refused is not None
            if refused is None and replaces and year != 2024:
                edges[path].append(path + (year,))
                stack.append((finalize(history, members, year), path + (year,)))
        if not waiting:
            settled.add(path)
    reach, grew = set(settled), True
    while grew:
        grew = False
        for state, children in edges.items():
            if state not in reach and any(child in reach for child in children):
                reach.add(state)
                grew = True
    problems += [f"no way out after {state}" for state in sorted(seen - reach)]
    return problems


def _options(late=LATE):
    """Every (holder, listed) of one pair: held by 2025 or by the first late year, listed by any late years but its holder."""
    for holder in (2025, late[0]):
        others = [year for year in late if year != holder]
        for size in range(len(others) + 1):
            for listed in itertools.combinations(others, size):
                yield holder, frozenset(listed)


def shapes(count: int, refund: bool = False):
    options = list(_options())
    for combination in itertools.combinations_with_replacement(options, count):
        yield tuple(Pair(holder, listed, "OUT" if refund and number == 0 else "IN")
                    for number, (holder, listed) in enumerate(combination))


SHAPES = [*shapes(1), *shapes(1, refund=True), *shapes(2), *shapes(2, refund=True)]


def _describe(pairs) -> str:
    return "; ".join(f"{p.holder} holds, {sorted(p.listed)} list{' (refund)' if p.direction == 'OUT' else ''}" for p in pairs)


def test_every_shape_of_one_or_two_pairs_ends_with_nothing_refused_in_every_order():
    failing = [(_describe(pairs), found[:3]) for pairs in SHAPES if (found := walk(History(pairs)))]
    assert failing == [], failing[:3]


def test_every_shape_of_three_pairs_held_by_2025_ends_with_nothing_refused_in_every_order():
    options = [(2025, listed) for holder, listed in _options() if holder == 2025 and listed]
    triples = [tuple(Pair(h, listed) for h, listed in combination)
               for combination in itertools.combinations(options, 3)]
    failing = [(_describe(pairs), found[:3]) for pairs in triples if (found := walk(History(pairs)))]
    assert failing == [], failing[:3]


def test_two_pairs_that_two_different_years_cannot_be_read_for_are_corrected_one_year_after_the_other():
    # Review round 2 of PR #1161, by hand: 2025' (this engine) nets P1 (1.000,00) and P2 (200,00); the root of 2026 books one late split
    # row of 400,00 for 2024 that lists P1 together with o26, the root of 2027 one that lists P2 together with o27: the part of P1
    # cannot be read in 2026, that of P2 in 2027, so 2025' counts both by its own rule. R4 names 2026, the first by period. The rule
    # before named 2027 for the correction of 2026 and 2026 for that of 2027, for ever.
    history = History((Pair(2025, frozenset({2026})), Pair(2025, frozenset({2027}))), late=(2026, 2027))
    (p1, q1), (p2, q2) = history.units
    members = finalize(history, history.members, 2025)
    assert {(e.movement_id, e.role, str(e.cash), str(e.paid), str(e.out)) for e in members[2025][-1].entries} == {
        (p1.id, "netted", "1000.00", "0.00", "0.00"), (q1.id, "netted", "-1000.00", "0.00", "0.00"),
        (p2.id, "netted", "200.00", "0.00", "0.00"), (q2.id, "netted", "-200.00", "0.00", "0.00")}
    by_year = {m: s.period_start.year for m, s in reader(history, members).pins_of(members[2025][-1])[1].items()}
    assert by_year == {p1.id: 2026, q1.id: 2026, p2.id: 2027, q2.id: 2027}
    for year in (2028, 2025):                       # a new year and a further correction of 2025' wait, naming 2026
        refused = refusal(history, members, year)
        assert (refused.code, refused.reason, refused.statement, refused.owner_id) == (R1, PENDING, members[2026][0], OWNER)
    for year in (2024, 2026, 2027):                 # a correction of a statement of an older engine never waits for R4
        assert refusal(history, members, year) is None
    for order in ((2026, 2027), (2027, 2026)):
        after = members
        for number, year in enumerate(order):
            after = finalize(history, after, year)
            if number == 0:
                left = order[1]                     # the pair of the other year is still open and named
                assert refusal(history, after, 2028).statement is after[left][0]
                assert refusal(history, after, year).statement is after[left][0]     # so is a further correction of this one
                assert refusal(history, after, left) is None
                assert exactly_once(history.rows, standing(after), reader=reader(history, after)) == []
        assert reader(history, after).pins_of(after[2025][-1]) == ({p1.id, q1.id, p2.id, q2.id}, {})
        # 2028 carries o26 and o27, paid 400,00 and out 400,00 each (no Hausgeld, a Soll of 12.000,00): Σ credited 800,00 = the bank's
        # 1.000,00 - 1.000,00 + 200,00 - 200,00 + 400,00 + 400,00
        frozen = record(history, after, 2028)
        assert sorted((e.movement_id == history.own[2026].id, e.role, str(e.cash), str(e.paid), str(e.out))
                      for e in frozen.entries) == [(False, "carried", "400.00", "400.00", "400.00"),
                                                   (True, "carried", "400.00", "400.00", "400.00")]
        final = finalize(history, after, 2028)
        assert exactly_once(history.rows, standing(final), reader=reader(history, final)) == []


def test_a_correction_that_defers_a_pair_itself_names_the_next_year_and_that_correction_ends_the_wait():
    # P1 of 2025 waits for 2026; P2 is held by the root of 2026 and listed by 2027: the correction 2026' ends the wait for P1 and
    # defers P2 itself (its own netted pair, unreadable in 2027), so R4 now names 2027, whose correction ends it
    history = History((Pair(2025, frozenset({2026})), Pair(2026, frozenset({2027}))), late=(2026, 2027))
    members = finalize(history, history.members, 2025)
    assert refusal(history, members, 2028).statement is members[2026][0]
    members = finalize(history, members, 2026)
    assert refusal(history, members, 2028).statement is members[2027][0]
    assert set(reader(history, members).pins_of(members[2026][-1])[1]) == {m.id for m in history.units[1]}
    members = finalize(history, members, 2027)
    assert refusal(history, members, 2028) is None


def test_the_named_year_is_the_first_by_period_whatever_the_order_of_the_entries():
    # the pair booked first (value date 10.12.2024) waits for 2027, the second (11.12.2024) for 2026: R4 names 2026
    history = History((Pair(2025, frozenset({2027})), Pair(2025, frozenset({2026}))), late=(2026, 2027))
    members = finalize(history, history.members, 2025)
    assert refusal(history, members, 2028).statement is members[2026][0]


def test_a_correction_refused_for_another_reason_finds_its_way_out_because_r4_never_refuses_a_correction_of_an_older_year():
    # 2024 by v0.4.0 has no levy block; a Sonderzahlung of 2024 booked after it (500,00, assigned January 2026) is counted by the root
    # of 2026, so the correction of 2026 refuses until 2024 is corrected (R1 levy), while 2025' waits for 2026 (R4). A rule that let
    # only the named year's correction through refused the correction of 2024 naming 2026: neither could ever be corrected.
    history = History((Pair(2025, frozenset({2026})),), late=(2026, 2027), levy=2026)
    members = finalize(history, history.members, 2025)
    assert (refusal(history, members, 2028).reason, refusal(history, members, 2028).statement) == (PENDING, members[2026][0])
    assert (refusal(history, members, 2026).reason, refusal(history, members, 2026).statement) == (LEVY_WITHOUT_BLOCK, members[2024][0])
    assert refusal(history, members, 2024) is None
    members = finalize(history, members, 2024)
    assert refusal(history, members, 2026) is None
    members = finalize(history, members, 2026)
    # 2026' carries the Sonderzahlung of 2024 (the first later year whose root counts it), levy = its cash, 500,00
    assert [(e.role, str(e.cash), str(e.levy)) for e in members[2026][-1].entries if e.movement_id == history.levy.id] == [
        ("carried", "500.00", "500.00")]
    assert refusal(history, members, 2028) is None


def test_a_correction_of_either_sibling_scope_of_the_named_period_is_a_way_out():
    # two whole-property scopes of one reserve finalized 2026 by m4.10.0; the later one (the standing statement of the period) books
    # the late row: R4 names it, and a correction of either chain of 2026 replaces it and is not refused
    history = History((Pair(2025, frozenset({2026})),), late=(2026, 2027))
    named = history.members[2026][0]
    sibling = older(2026, "2026-01-31")
    history.members[2026] = [sibling, named]
    members = finalize(history, history.members, 2025)
    assert refusal(history, members, 2028).statement is named
    assert refusal(history, members, 2026, chain=named.chain) is None
    assert refusal(history, members, 2026, chain=sibling.chain) is None
    members = finalize(history, members, 2026, chain=sibling.chain)
    assert refusal(history, members, 2028) is None


# -------------------------------------------------------------------------------------------- the enumeration finds a wrong rule
def _deferrals(self: Placement):
    found = []
    for year_period in sorted(self.members):
        y = self.standing(year_period)
        if y is not None and y.placed and self.correction_of_older_chain(y):
            for movement_id, unread in self.pins_of(y)[1].items():
                found.append((unread, self.rows[movement_id]))
    return found


def _refuse(unread, movement):
    raise RecordRefusal(R1, unread, owner_id=movement.owner_profile_id, reason=PENDING)


def _replaces(self: Placement) -> bool:
    own = self.standing(self.period)
    return own is not None and not own.placed


def _inverted(self):
    found = _deferrals(self)
    if found and _replaces(self):
        _refuse(*min(found, key=lambda f: f[0].period))


def _entry_order(self):
    found = [f for y in [s for s in (self.standing(p) for p in sorted(self.members)) if s is not None and s.placed]
             for f in sorted(((u, self.rows[m]) for m, u in self.pins_of(y)[1].items()), key=lambda f: f[1].value_date)]
    if found and not _replaces(self):
        _refuse(*found[0])


def _last_by_period(self):
    found = _deferrals(self)
    if found and not _replaces(self):
        _refuse(*max(found, key=lambda f: f[0].period))


def _the_deferring_statement(self):
    for y in [s for s in (self.standing(p) for p in sorted(self.members)) if s is not None and s.placed]:
        found = self.pins_of(y)[1]
        if found and not _replaces(self):
            movement_id = min(found, key=str)
            raise RecordRefusal(R1, y, owner_id=self.rows[movement_id].owner_profile_id, reason=PENDING)


def _only_the_named(self):
    found = _deferrals(self)
    if found:
        unread, movement = min(found, key=lambda f: f[0].period)
        if unread.period != self.period:
            _refuse(unread, movement)


def _each_named_year_but_its_own(self):
    """The rule of review round 2: exempt the deferrals that name the draft's own period, refuse on the first other one."""
    for y in self.others():
        if y.placed and self.correction_of_older_chain(y):
            for movement_id, unread in self.pins_of(y)[1].items():
                if any(unread is x for x in self.others()):
                    _refuse(unread, self.rows[movement_id])


MUTANTS = {
    "R4 is removed": lambda self: None,
    "the exemption is inverted": _inverted,
    "the first deferral in entry order is named": _entry_order,
    "the last older statement by period is named": _last_by_period,
    "the statement that defers is named": _the_deferring_statement,
    "only the correction of the named statement passes": _only_the_named,
    "each deferral exempts only the year it names (review round 2)": _each_named_year_but_its_own,
}


@pytest.mark.parametrize("mutant", list(MUTANTS))
def test_the_enumeration_finds_a_rule_that_breaks_r4(mutant, monkeypatch):
    monkeypatch.setattr(Placement, "pending", MUTANTS[mutant])
    levy = History((Pair(2025, frozenset({2026})),), late=(2026, 2027), levy=2026)
    members = finalize(levy, levy.members, 2025)
    if refusal(levy, members, 2024) is not None:
        return
    for pairs in SHAPES:
        if walk(History(pairs)):
            return
    pytest.fail(f"{mutant}: no shape found it")
