"""Domain examples for #1128 §5. Blocks.fin checks the freeze, ledger and both invariants."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
import random

import pytest

from app.engine import unit_account as ua
from app.engine.payment_blocks import PaymentUnitUnknown, UnitOwnersUnknown, BlockFacts
from app.engine.payment_placement import RecordRefusal
from app.engine.reserve_ledger import FORMER_OWNER_CORRECTION_REASON
from app.engine.types import OwnerPeriodInput
from tests.engine.test_payment_blocks import FC, BD, END, LEVIES
from tests.engine.test_unit_account import (
    CARLA,
    DORA,
    START,
    U2,
    U3,
    credit_inputs,
)
from tests.weg_block_rows import Blocks, BC, B3, A1, U1, FR, FR2, F0
from tests.test_weg_record_rows import invariants

pytestmark = pytest.mark.no_db
OLD = "m4.19.0"


def march(w, amount="33.33", year=2026):
    return w.pay(amount, None, day=f"{year}-03-10", month=(year, 3))


def test_b1():
    w = Blocks()
    for m in range(1, 13):
        w.pay(50, U1, "a", day=f"2026-{m:02}-10", month=(2026, m))
    x = w.fin()
    assert x.blocks == {A1: BlockFacts(600, 120, 120, False)}
    assert [(e.role, e.cash, e.paid, e.levy, e.out, e.reserve) for e in x.entries] == [
        ("received", 50, 50, 0, 0, 10)
    ] * 12
    assert list(x.ledger.cash.values()) == [10] * 12 and not x.ledger.block_split


@pytest.mark.parametrize("case", ["B2", "B18", "B23"])
def test_pool(case):
    w = Blocks()
    w.pay(480)
    w.pay(120, U2, "c", "R", "2026-03-12")
    if case == "B18":
        old = w.fin(engine=OLD)
        assert old.ledger.split[CARLA] == 60 and old.ledger.closing == 156
        x = w.cor()
        assert old.ledger.closing == 156
    else:
        x = w.fin(report=case == "B23")
    assert w.record.paid_by_block() == {BC: 600}
    assert [e.out for e in x.entries] == [0, 96]
    assert x.ledger.block_split == {BC: 96} and x.ledger.closing == 120
    assert sorted(x.ledger.cash.values()) == [96, 120]
    if case == "B18":
        assert w.fin(2027).ledger.opening == 120


def test_b3():
    w = Blocks()
    w.pay(480)
    w.pay(200, U3)
    w.pay(100, U3, kind="R")
    x = w.fin()
    assert w.record.paid_by_block() == {BC: 480, B3: 300}
    assert x.ledger.block_split == {B3: 80} and x.ledger.closing == 156
    assert [e.reserve for e in x.entries] == [96, 40, None]


@pytest.mark.parametrize("case", ["B4", "B4b", "B5", "B7", "B8", "B24"])
def test_march(case):
    w = Blocks(FR2 if case == "B4b" else FR)
    p = march(w, "100" if case == "B4b" else "33.33")
    if case == "B7":
        w.reverse(p, "2026-05-01")
    if case == "B4b":
        w.pay(480)
    x = w.fin()
    if case == "B4b":
        assert [(e.cash, e.reserve) for e in w.entries(p)] == [
            (D("56.76"), D("13.51")),
            (D("43.24"), 0),
        ]
        assert sorted(x.ledger.cash.values()) == [D("13.51"), D("114.29")]
        return
    assert [(e.block, e.cash, e.reserve) for e in w.entries(p)] == [
        (BC, D("16.67"), D("3.34")),
        (B3, D("16.66"), D("3.33")),
    ]
    assert x.ledger.cash[w.rows[p].id] == D("6.67")
    from app.engine.payment_placement import Placement
    from app.engine.payment_record import reproduce_record, unreproduced_fields

    reader = Placement(
        w.rows.values(),
        [x],
        x.period,
        None,
        reproduce=reproduce_record,
        unreproduced=unreproduced_fields,
    )
    assert reader.held_parts(x)[w.rows[p].id].paid == D("33.33")
    assert len(reader.held_block_parts(x)) == len(x.entries)
    with pytest.raises(ValueError):
        replace(x, engine_version=OLD)
    if case == "B7":
        assert [e.role for e in x.entries] == ["netted"] * 4
        assert w.record.paid_by_block() == {BC: 0, B3: 0}
        return
    if case == "B24":
        w.history = [replace(h, valid_from=date(2021, 1, 1)) if h.unit_id == U2 else h for h in w.history]
    else:
        w.annual[U2] = D(1200)
    if case == "B8":
        assert w.cor().entries == x.entries
    elif case in ("B5", "B24"):
        w.reverse(p)
        y = w.fin(2027)
        assert [(e.block, e.role, e.cash, e.paid, e.reserve, e.credited_by) for e in y.entries] == [
            (e.block, "taken_back", -e.cash, -e.paid, -e.reserve, (x.id,)) for e in x.entries
        ]
        assert list(y.ledger.cash.values()) == [D("-6.67")]


@pytest.mark.parametrize("year", [2026, 2027], ids=["B6", "B19"])
def test_legacy(year):
    w = Blocks()
    p = march(w, year=2025)
    c = w.pay(120, U2, "c", "R", "2025-03-12")
    tiny = march(w, ".01", 2025)
    w.fin(2025, engine=OLD)
    if year == 2027:
        w.fin()
    for name in (p, c, tiny):
        w.reverse(name, f"{year}-02-10")
    x = w.fin(year)
    assert [e.paid for e in w.entries(p + "'")] == [D("-16.67"), D("-16.66")]
    assert [(e.block, e.cash) for e in w.entries(tiny + "'")] == [(BC, D("-.01"))]
    (e,) = w.entries(c + "'")
    assert (e.cash, e.paid, e.out) == (-120, -120, -60)
    assert x.ledger.block_pinned == {(e.movement_id, BC): -60}


@pytest.mark.parametrize("case", ["B9", "B9-FR", "B10", "B14"])
def test_change(case):
    w = Blocks(FR if case in ("B10", "B9-FR") else F0)
    start, last = {
        "B10": ("2026-01-01", "2025-12-31"),
        "B14": ("2026-05-01", "2026-03-31"),
    }.get(case, ("2026-07-01", "2026-06-30"))
    day = date.fromisoformat(start)
    w.history = [replace(h, valid_to=date.fromisoformat(last)) if h.unit_id == U2 else h for h in w.history]
    w.history.append(OwnerPeriodInput(U2, DORA, day, None))
    if case == "B14":
        with pytest.raises(UnitOwnersUnknown) as exc:
            w.fin()
        assert exc.value.day == date(2026, 4, 1)
    elif case == "B10":
        w.pay(120, U2, "c", "R", "2026-02-10")
        w.pay(50, day="2026-01-10", month=(2025, 12))
        x = w.fin()
        assert w.record.paid_by_block() == {BC: 170} and x.blocks[BC].in_full
        assert x.ledger.block_split == {BC: 120} and w.lines[-1]["reason"] == FORMER_OWNER_CORRECTION_REASON
    else:
        for amount, owner, d in [
            (240, "b", "01-15"),
            (240, "d", "07-15"),
            (40, "b", "07-05"),
            (40, "c", "07-20"),
            (50, "d", "06-20"),
        ]:
            w.pay(
                amount,
                U2,
                owner,
                day="2026-" + d,
                month=(2026, 6) if d == "07-05" else None,
            )
        x = w.fin()
        assert w.record.paid_by_block() == {BC: 320, ua.Block(U2, day): 290}
        assert all(b.planned_reserve == (60 if case == "B9-FR" else 0) for b in x.blocks.values())


def test_b11_b12():
    w = Blocks(F0)
    p = w.pay(-50, U2, "c", day="2026-11-20")
    x = w.fin()
    assert w.record.paid_by_block() == {BC: -50}
    w.reverse(p)
    (e,) = w.fin(2027).entries
    assert (e.block, e.role, e.paid, e.charged_by) == (BC, "taken_back", 50, (x.id,))


def test_b13():
    w = Blocks(F0)
    w.levies = {U2: [replace(LEVIES[0], amount=D(400))], U3: LEVIES[:1]}
    w.pay(400, None, kind="S", day="2026-06-10")
    w.fin()
    assert w.record.levy_by_block() == {BC: 200, B3: 200}


@pytest.mark.parametrize("owner", ["b", "d"])
def test_b15(owner):
    w = Blocks()
    w.scope = frozenset({U2})
    p = w.pay(100, None, owner)
    with pytest.raises(PaymentUnitUnknown) as exc:
        w.fin()
    assert exc.value.payment_id == w.rows[p].id


def test_b16():
    w = Blocks()
    p = march(w, year=2025)
    w.typed_next = True
    old = w.fin(2025, engine="m4.17.0")
    w.reverse(p, "2026-02-10")
    with pytest.raises(RecordRefusal) as exc:
        w.fin()
    assert exc.value.statement == old and exc.value.code == "weg_previous_year_payments_mismatch"


def test_b17():
    w = Blocks()
    for y, v in enumerate(("m4.9.0", "m4.18.0", OLD), 2023):
        march(w, year=y)
        assert not w.fin(y, engine=v).blocked
    march(w)
    assert w.fin().blocked


@pytest.mark.parametrize("case", ["B20", "B21", "B22"])
def test_cut(case):
    cut = 14 if case == "B20" else 15
    month = 3 if case == "B20" else 4
    w = Blocks(
        F0,
        periods={
            2025: (date(2025, month, cut + 1), date(2026, month, cut)),
            2026: (date(2026, month, cut + 1), date(2027, month, cut)),
        },
    )
    for _ in range(2 if case == "B20" else 1):
        w.pay(
            {"B20": "100.01", "B21": 1200, "B22": ".02"}[case],
            None,
            day=f"2026-{month:02}-05",
            month=(2026, month),
        )
    w.fin(2025, "2026-05-01", "m4.10.0")
    x = w.fin(2026, "2027-05-01")
    if case == "B20":
        (e,) = [e for e in x.entries if e.role == "rounding"]
        assert (e.block, e.cash, e.credit, e.reserve) == (BC, D("-.01"), None, None)
        assert x.entries[-1] == e
    elif case == "B21":
        assert w.record.paid_by_block() == {BC: 300, B3: 300}
        w.cor(2025, "2027-06-01")
        assert w.record.paid_by_block() == {BC: 300, B3: 300}
    else:
        assert [(e.block, e.cash, e.credit) for e in x.entries] == [
            (BC, 0, D(".01")),
            (B3, D(".01"), D(".01")),
        ]


def test_b25():
    w = Blocks(F0)
    w.pay(480)
    w.fin()
    assert w.record.paid_by_block() == {BC: 480}


@pytest.mark.parametrize("seed", range(12))
def test_b26(seed):
    rng = random.Random(seed)
    w = Blocks()
    for year, version in enumerate(("m4.10.0", OLD, "m4.20.0"), 2024):
        p = march(w, str(rng.randrange(1, 10000)), year)
        w.fin(year, engine=version)
    w.reverse(p)
    x = w.fin(2027)
    a, b = x.entries
    object.__setattr__(x, "entries", (replace(a, paid=a.paid + 1), replace(b, paid=b.paid - 1)))
    assert invariants(w)


@pytest.mark.parametrize("case", ["B27", "B27a", "B27b", "B27c", "B28", "B29"])
def test_fc(case):
    w = Blocks(F0)
    w.history = [h for h in w.history if h.unit_id != U2] + FC
    if case != "B28":
        w.levies = {U2: LEVIES}
    for m in range(1, 13):
        if m == 7 and case == "B28" or m == 6 and case == "B29":
            continue
        w.pay(
            40,
            U2,
            "c" if m == 6 and case == "B28" else "b" if m <= 6 else "d",
            day=f"2026-{m:02}-01",
            month=(2026, m),
        )
    if case == "B28":
        q = w.pay(-30, day="2026-06-05")
        p = w.pay(70, day="2026-07-03")
        x = w.fin()
        assert w.record.paid_by_block() == {BC: 240, BD: 240}
        assert [e.paid for e in w.entries(p)] == [30, 40]
        w.reverse(q)
        (e,) = w.fin(2027).entries
        assert (e.block, e.paid, e.charged_by) == (BC, 30, (x.id,))
    elif case == "B29":
        for owner, kind, amount, day in [
            ("b", "H", 40, 25),
            ("d", "H", 40, 22),
            ("b", "S", 200, 5),
        ]:
            w.pay(amount, U2, owner, kind, f"2026-06-{day:02}", (2026, 6))
        from copy import deepcopy

        second = deepcopy(w)
        w.fin()
        assert w.record.paid_by_block() == {
            BC: 240,
            BD: 280,
        } and w.record.levy_by_block() == {BC: 200, BD: 0}
        w = second
        w.pay(200, U2, "b", "S", "2026-06-26", (2026, 6))
        w.fin()
        payments, credits, claims = w.account
        account = ua.unit_account(
            claims[U2],
            credit_inputs(U2, payments, credits),
            FC,
            as_of=END,
            period=(START, END),
        )
        for b in (BC, BD):
            assert sum(e.paid + e.levy for e in w.record.entries if e.block == b) == sum(
                i.item.ist for i in account.items if i.debtors == ua.holders_on(FC, b.since)
            )
    else:
        p = w.pay(450, kind="S", day="2026-06-25")
        if case == "B27a":
            w.pay(-50, kind="S", day="2026-06-30")
        if case == "B27c":
            w.reverse(p, "2026-07-01")
        x = w.fin()
        assert [e.levy for e in w.entries(p)] == [200, 250]
        assert w.record.paid_by_block() == {BC: 240, BD: 240}
        if case == "B27c":
            assert [e.role for e in x.entries if e.levy] == ["netted"] * 4
        else:
            assert w.record.levy_by_block() == {
                BC: 200,
                BD: 200 if case == "B27a" else 250,
            }
        if case == "B27b":
            w.reverse(p)
            assert [(e.levy, e.credited_by) for e in w.fin(2027).entries] == [
                (-200, (x.id,)),
                (-250, (x.id,)),
            ]


def test_guard_payload_bytes():
    import json
    from hashlib import sha256
    from tests.test_weg_record_rows import CASES, play
    from app.engine.payment_record import entries_payload

    digest = sha256()
    for row in CASES:
        for x in play(row).statements():
            if x.entries is None:
                continue
            payload = entries_payload(x.entries)
            raw = json.dumps(payload).encode()
            digest.update(raw)
    assert digest.hexdigest() == "a42285771993363d42782c53000e0334bf29a19197896f35deeed7c68b7d93f0"


def test_b5_contradictory_holder_refuses_the_newest_block_statement():
    w = Blocks()
    p = march(w)
    x = w.fin()
    a, b = x.entries
    broken = replace(x, entries=(replace(a, cash=a.cash + 1), replace(b, cash=b.cash - 1)))
    w.standing(2026).statement = broken
    w.reverse(p)
    with pytest.raises(RecordRefusal) as exc:
        w.fin(2027)
    assert exc.value.statement is broken and exc.value.reason == "remainder"


def test_b26_credit_decision_must_cover_the_whole_payment():
    w = Blocks()
    march(w)
    x = w.fin()
    a, b = x.entries
    w.standing(2026).statement = replace(x, entries=(replace(a, credit=a.credit + 1), b))
    assert invariants(w)


def test_b4b_assignment_and_zero_weight_fallback():
    w = Blocks(F0)
    p = march(w)
    w.cash[w.rows[p].id] = D("6.67")
    x = w.fin()
    assert [e.reserve for e in x.entries] == [D("3.34"), D("3.33")]


def test_b26_unassigned_stays_unknown():
    w = Blocks()
    w.pay(50)
    inputs = w.inputs(2026)
    w.inputs = lambda year: replace(inputs, reserve_parts={})
    x = w.fin()
    assert x.entries[0].reserve is None
    assert w.lines[0]["kind"] == "UNASSIGNED"


@pytest.mark.parametrize("seed", [1118, 1119, 1120, 1128, 5567, 8041515, 8130590, 8134522, 9637661])
def test_b26_property_bookings(seed):
    """Reuse the property generator's payment streams with a fixed, increasing sequence of engines."""
    from tests.test_weg_record_property import generate

    w = Blocks()
    pending = []
    events = [event for event in generate(seed, "AN") if event[0] in ("book", "storno")]
    for index, engine in enumerate(("m4.10.0", OLD, "m4.20.0")):
        year = 2024 + index
        for event in events[len(events) * index // 3 : len(events) * (index + 1) // 3]:
            if event[0] == "storno":
                if pending:
                    w.reverse(pending.pop(event[1] % len(pending)), None)
                continue
            _, owner, kind, amount, back, slot, shift = event
            value_year = max(2024, year - back)
            month = (2, 7, 12)[slot]
            assigned = (value_year + shift, 1 if shift > 0 else 12) if shift else (value_year, month)
            pending.append(
                w.pay(amount, None, "a" if owner == "o" else "b", kind, f"{value_year}-{month:02}-10", assigned)
            )
        w.fin(year, engine=engine)
    for name in pending:
        w.reverse(name, None)
    w.fin(2027)


def test_b26_paid_only_take_back_of_guard_row_l01():
    w = Blocks(F0)
    for plan in w.soll.values():
        plan["b"] = 12000
    w.pay(11000, None, day="2025-06-01", month=(2025, 6))
    p = w.pay(1000, None, kind="R", day="2025-11-20", month=(2025, 11))
    x = w.fin(2025, "2026-01-20", "m4.10.0")
    w.reverse(p, "2026-02-10")
    w.pay(12000, None, day="2026-03-01", month=(2026, 3))
    w.fin(2026, "2026-12-20", "m4.17.0")
    w.pay(12000, None, day="2027-03-01", month=(2027, 3))
    w.fin(2027)
    assert [(e.block, e.cash, e.paid, e.out, e.credited_by) for e in w.entries(p + "'")] == [
        (BC, 0, -500, 0, (x.id,)),
        (B3, 0, -500, 0, (x.id,)),
    ]



def test_planned_rows_outside_the_period_or_scope_have_no_block():
    from app.services.reserve_ledger_service import _planned_for_blocks
    from types import SimpleNamespace
    w = Blocks()
    w.pay(50)
    inputs = w.inputs(2026)
    plan = SimpleNamespace(period_start=date(2026, 1, 1), period_end=date(2027, 1, 1), monthly_due_day=5)
    rows = [dict(unit_id=str(U2), date="2026-01-01", amount="10.00"),
            dict(unit_id=str(U2), date="2027-01-01", amount="10.00"),
            dict(unit_id=str(ua.uuid.UUID(int=42)), date="2026-01-01", amount="10.00")]
    result = _planned_for_blocks(rows, inputs, plan, None)
    assert [(p.unit_id, p.day, p.due, p.amount) for p in result] == [(U2, date(2026, 1, 1), date(2026, 1, 5), D(10))]
    w.inputs = lambda year: replace(inputs, planned=result, soll={})
    assert w.fin().blocks[BC].planned_reserve == 10
    from app.engine.payment_blocks import Planned
    invalid = Planned(U2, date(2027, 1, 1), D(10))
    w.inputs = lambda year: replace(inputs, planned=(invalid,))
    with pytest.raises(UnitOwnersUnknown) as exc:
        w.fin()
    assert (exc.value.unit_id, exc.value.day) == (invalid.unit_id, invalid.day)


def test_rounding_refuses_with_the_owner_when_no_movement_identifies_it():
    from app.engine.payment_record import RecordEntry, _block_entries
    from app.engine.payment_placement import Placement
    from tests.weg_block_rows import BERND
    inputs = Blocks().inputs(2026)
    inputs = replace(inputs, history=(), soll={}, planned=(), scope_units=frozenset())
    placement = Placement([], [], (inputs.start, inputs.end), None, reproduce=None, unreproduced=None)
    entry = RecordEntry(BERND, None, "HAUSGELD_VORSCHUSS", "rounding", D(".01"))
    with pytest.raises(PaymentUnitUnknown) as exc:
        _block_entries(placement, inputs, [entry], {}, set(), {})
    assert exc.value.payment_id is None and exc.value.owner_id == BERND



def test_remainder_with_only_older_holders_names_the_older_statement():
    from app.engine.payment_blocks import RecordPart
    from app.engine.payment_record import RecordEntry, _block_entries
    from app.engine.payment_placement import Placement, Statement
    from tests.weg_block_rows import BERND
    w = Blocks()
    name = w.pay(".07", None, day="2026-01-01")
    w.reverse(name)
    p, q = w.rows[name], w.rows[name + "'"]
    # Hamilton allocation with weights 1:3:3 gives (0,2,2) on 4 cents and
    # (1,1,1) on 3 cents, a block remainder of +1 cent on the Storno.
    inputs = w.inputs(2027)
    holdings = [OwnerPeriodInput(u, BERND, START, None) for u in (U1, U2, U3)]
    pieces = tuple(RecordPart(u, D(a), (None, None, p.payment_type), None, None, BERND, p.value_date)
                   for u, a in zip((U1, U2, U3), (".01", ".03", ".03")))
    inputs = replace(inputs, history=holdings, parts={p.id: pieces}, soll={}, planned=(), claims={})
    older = Statement(date(2026, 1, 1), date(2026, 12, 31), p.booked_at, OLD,
                      entries=(RecordEntry(BERND, p.id, p.payment_type, "received", D(".04")),
                               RecordEntry(BERND, q.id, q.payment_type, "taken_back", D("-.03"))))
    reader = Placement([p, q], [older], (inputs.start, inputs.end), None, reproduce=None, unreproduced=None)
    entry = RecordEntry(BERND, q.id, q.payment_type, "taken_back", D("-.01"))
    with pytest.raises(RecordRefusal) as exc:
        _block_entries(reader, inputs, [entry], {}, set(), {})
    assert exc.value.statement is older and exc.value.reason == "remainder"
