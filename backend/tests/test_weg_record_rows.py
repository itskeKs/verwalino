"""The guard table of the frozen payment record, replayed on an in-memory property and on the real services (#1118).

`weg_record_rows` holds every event order of #916 and #1002 with the figures worked out by hand. Each row runs here twice:
on the `weg_record_world` (the pure placement over statements held in memory, fast and exact on the clock) and, for the rows
that the application can produce on its own, through the API with a fixed clock (`test_the_guard_rows_through_the_api`).
"""
from __future__ import annotations

import pytest

import json
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import Json

from tests.test_m4_weg import (
    SYNC_URL, _compute_statement, _draft_run, _finalize_statement, _owner_payment, _single_unit_weg,
)
from tests.test_reserve_ledger import pdf_text
from tests.weg_record_rows import ROWS, Show
from tests.weg_record_clock import at, clock as clock  # noqa: F401

D = __import__("decimal").Decimal
CASES = [row for row in ROWS if row.c]
OLDER = Path(__file__).with_name("weg_older")
# The rows the application can run through its API: one owner (a second one needs a sale of the unit, which these rows do not
# make) who holds the unit, no withdrawal (it needs a Kostenbeleg and a Beschluss; `test_reserve_ledger.py` books them), and a
# plan that is not corrected afterwards; a statement of an older engine is loaded from the
# fixture that the code that froze it generated (`tests/weg_older`).
API_ROWS = [row for row in CASES if not any(
    event[0] == "pay" and (event[6].get("owner") == "b" or event[2] == "W") for event in row.events)
    and not row.soll_cor and not row.former and not row.periods and (not row.older or (OLDER / f"{row.id}.json").exists())]


def play(row, events=None):
    from tests.weg_record_world import World

    world = World(soll={year: {"o": row.soll, "b": row.soll} for year in range(2020, 2031)}, pr1=row.pr1,
                  owns_from={"b": row.buyer} if row.buyer else {},
                  plan={year: Fraction(*row.plan) for year in range(2020, 2031)} if row.plan else None, former=row.former,
                  soll_cor={year: row.soll_cor for year in range(2020, 2031)} if row.soll_cor else None,
                  periods={year: (start, end) for year, start, end in row.periods})
    for event in chronological(row.events if events is None else events):
        replay(world, event)
    return world


def chronological(events):
    """The events in the order of their clock (a stable sort; an event without a time keeps its place after the one before)."""
    keyed, last = [], at("2000-01-01")
    for event in events:
        when = {"pay": 5, "storno": 2, "fin": 2, "cor": 2}.get(event[0])
        if when is not None:
            last = at(event[when])
        keyed.append((last, event))
    return [event for _, event in sorted(keyed, key=lambda item: item[0])]


def invariants(world, settled=None) -> list[str]:
    """`exactly_once` over the standing statements of the world, its parts half and the oracle included (#1119): what the new
    engine wrote is held once, a reversed pair nets in paid, levy and out, every share is paid within its amount and the split of
    every statement of the new engine is what the rule gives over its record. `settled` (the ids of movements) checks those
    movements too, which no statement of the new engine need hold yet: a payment that no statement credits is found only so (#1164)."""
    from app.engine.payment_placement import Placement
    from app.engine.payment_record import exactly_once, reproduce_record, unreproduced_fields

    rows = list(world.rows.values())
    standing = [world.standing(year).statement for year in sorted(world.chains) if world.standing(year) is not None]
    members = [m.statement for members in world.chains.values() for m in members if m.final]
    reader = Placement(rows, members, (standing[0].period_start, standing[0].period_end), None, reproduce=reproduce_record,
                       unreproduced=unreproduced_fields, lam=world.lam_map())
    holdings = lambda x: x.cash_of if x.has_record else reader.holdings(x)[0]  # noqa: E731
    return exactly_once(rows, standing, settled=settled, holdings=holdings, reader=reader)


def replay(world, event) -> None:
    kind = event[0]
    if kind == "pay":
        _, name, payment_type, amount, value_date, booked, extra = event
        world.book(name, payment_type, amount, value_date, booked, **extra)
    elif kind == "storno":
        world.storno(event[1], event[2], as_name=event[3])
    elif kind == "fin":
        assert world.finalize(event[1], event[2], engine=event[3]) is not None, (event, world.refusals[-1:])
        assert invariants(world) == [], event
    elif kind == "cor":
        world.correct(event[1], event[2])
    elif kind == "discard":
        world.discard(event[1])
    elif kind == "typed":
        world.typed_next = True
    else:
        raise AssertionError(event)


def way_out_stages(row) -> list:
    """The events that follow each refusal of a row (`("then",)` ends the events of one refusal)."""
    stages, current = [], []
    for event in row.way_out:
        if event == ("then",):
            stages.append(current)
            current = []
        else:
            current.append(event)
    return stages + [current]


def entries_of(world, show: Show):
    """(entries by name, paid, levy) of what the show names: the standing statement, a member of its chain or a calculation."""
    owner = world.owner_ids[show.owner]
    names = world.names()
    if show.live:
        record = world.compute(show.year)
        return ({names[e.movement_id]: e for e in record.entries if e.movement_id in names}, record.paid(owner),
                record.levy(owner))
    members = world.chains[show.year]
    member = members[show.idx] if show.idx is not None else world.standing(show.year)
    statement = member.statement
    entries = {names[e.movement_id]: e for e in statement.entries or () if e.movement_id in names}
    return entries, statement.paid.get(owner, D("0.00")), statement.levy_paid.get(owner, D("0.00"))


def check(world, shows) -> None:
    for show in shows:
        entries, paid, levy = entries_of(world, show)
        owner = world.owner_ids[show.owner]
        mine = {name: e for name, e in entries.items() if e.owner_profile_id == owner}
        for name, (role, cash) in show.lands.items():
            assert name in mine, f"{show.year}{show.idx or ''}: no entry for {name}; has {sorted(mine)}"
            assert (mine[name].role, str(mine[name].cash)) == (role, cash), (show.year, show.idx, name)
        for name in show.absent:
            assert name not in mine, f"{show.year}{show.idx or ''}: {name} is counted ({mine[name].role}, {mine[name].cash})"
        if show.paid is not None:
            assert str(paid) == show.paid, (show.year, show.idx, "paid")
        if show.levy is not None:
            assert str(levy) == show.levy, (show.year, show.idx, "levy")
        for name, e in mine.items():
            expected = parts_of(show, name, e.type, str(e.cash))
            # a record that `main` froze (m4.18.0) holds no `out`
            got = (str(e.paid), str(e.levy), str(e.out) if e.out is not None else expected[2])
            assert expected == got, (show.year, show.idx, name, "paid, levy, out")
        if show.lines is not None:
            check_lines_in_memory(world, show, mine)
        if show.late is not None:
            check_late_in_memory(world, show, mine)
        if show.refunded is not None:
            check_refunded_in_memory(world, show, mine)
        if show.ledger is not None or show.opening is not None or show.closing is not None or show.corrections is not None:
            rows, opening, closing, corrections = ledger_in_memory(world, show)
            assert rows is not None or show.ledger is None, (show.year, show.idx, "an older ledger has no rows of the new engine")
            check_ledger(show, rows or [], {str(k): v for k, v in world.names().items()}, owner, opening, closing, corrections)


def check_lines_in_memory(world, show, mine) -> None:
    """The take-backs of the owner that name the statements that credited them (#1121): by Storno name, those statements as (year,
    n-th member of its chain) in period order and the amount of the line, the magnitude of the `paid` (of the `levy` of a Sonderzahlung)
    the entry takes back; every other entry names none."""
    members = {m.statement.id: (year, m.index) for year, chain in world.chains.items() for m in chain if m.final}
    got = {name: (tuple(members[i] for i in e.credited_by), str(abs(e.levy if e.type == "SONDERZAHLUNG" else e.paid)))
           for name, e in mine.items() if e.credited_by}
    assert got == show.lines, (show.year, show.idx, "the statements that credited the take-backs")
    assert all(e.role == "taken_back" for name, e in mine.items() if name in got), (show.year, show.idx, "only a take-back names any")


def check_late_in_memory(world, show, mine) -> None:
    """The entries of the owner that name the statement that closed the year of a payment carried after it (#1122): by payment name
    that statement as (year, n-th member of its chain), the root, and the cash of the entry, which is the amount of the line; every
    other entry names none, and only a `carried` entry, or a `kept` one in the correction of the year that carried it, names one."""
    members = {m.statement.id: (year, m.index) for year, chain in world.chains.items() for m in chain if m.final}
    got = {name: (members[e.closed_by], str(e.cash)) for name, e in mine.items() if e.closed_by}
    assert got == show.late, (show.year, show.idx, "the statements that closed the years of the late payments")
    assert all(e.role in ("carried", "kept") for name, e in mine.items() if name in got), (
        show.year, show.idx, "only a carried entry, or a kept one that the late step placed, names one")


def check_refunded_in_memory(world, show, mine) -> None:
    """The Stornos of the owner that give back a refund a finalized statement charged (#1260): by Storno name the statements that
    charged it as (year, n-th member of its chain) in period order and the amount of the line, the magnitude of the `paid` (of the
    `levy` of a Sonderzahlung) the entry gives back; every other entry names none, and only a `taken_back` entry does."""
    members = {m.statement.id: (year, m.index) for year, chain in world.chains.items() for m in chain if m.final}
    got = {name: (tuple(members[i] for i in e.charged_by), str(abs(e.levy if e.type == "SONDERZAHLUNG" else e.paid)))
           for name, e in mine.items() if e.charged_by}
    assert got == show.refunded, (show.year, show.idx, "the statements that charged the refunds a Storno gives back")
    assert all(e.role == "taken_back" for name, e in mine.items() if name in got), (show.year, show.idx, "only a take-back names any")
    assert not any(e.charged_by and e.credited_by for e in mine.values()), (show.year, show.idx, "a take-back is of a credit or of a debit")


def ledger_tags(rows, names, owner) -> dict:
    """The rows of a reserve ledger of the new engine as the table writes them (`Show.ledger`): the owner's rows and the
    withdrawals, by tag, each with its effect on the reserve; rows of 0,00 and the planned rows left out."""
    # the structured markers of the rows, written out (the table names them, the code under test does not decide them)
    SPLIT_RESERVE, PINNED, COUNTER, KEPT = "SPLIT_RESERVE", "PINNED", "COUNTER", "KEPT"
    found: dict = {}
    for row in rows:
        if row["kind"] in ("PLANNED", "OVERRIDE") or row.get("owner_profile_id") not in (None, str(owner)):
            continue
        amount = D(row["amount"]) * (-1 if row["kind"] == "WITHDRAWAL" else 1)
        if row.get("payment_id"):
            tag = ("unassigned:" if row["kind"] == "UNASSIGNED" else "") + names.get(row["payment_id"], row["payment_id"])
        else:
            prefix = {SPLIT_RESERVE: "split", PINNED: "pinned:", COUNTER: "counter:", KEPT: "kept:"}.get(row.get("correction"), "other:")
            tag = prefix + (names.get(row["movement_id"], row["movement_id"]) if row.get("movement_id") else "")
        found[tag] = found.get(tag, D("0.00")) + amount
    return {tag: str(amount) for tag, amount in found.items() if amount}


def check_ledger(show, rows, names, owner, opening, closing, corrections) -> None:
    where = f"{show.year}{show.idx or ''}"
    if show.ledger is not None:
        assert ledger_tags(rows, names, owner) == show.ledger, (where, "ledger")
    for name, got, want in (("opening", opening, show.opening), ("closing", closing, show.closing),
                            ("opening_corrections", corrections, show.corrections)):
        if want is not None:
            assert str(got) == want, (where, name, str(got))


def ledger_in_memory(world, show):
    """(rows, opening, closing, opening_corrections) of the reserve ledger of what the show names; rows None for an older ledger."""
    if show.live:
        ledger, rows, corrections = world.compute_ledger(show.year)
        return rows, ledger.opening, ledger.closing, corrections
    members = world.chains[show.year]
    statement = (members[show.idx] if show.idx is not None else world.standing(show.year)).statement
    return (world.ledger_rows.get(statement.id), statement.ledger.opening, statement.ledger.closing,
            world.corrections.get(statement.id))


def parts_of(show, name, kind, cash):
    """The (paid, levy, out) the table has for an entry: the hand figures of `parts`, else those of its cash for a Hausgeld
    payment and a Sonderzahlung; a reserve share must be in the table."""
    if name in show.parts:
        return show.parts[name]
    assert kind != "RUECKLAGENANTEIL", f"{show.year}{show.idx or ''}: the table has no parts for the share {name}"
    zero = "0.00"
    return (cash, zero, zero) if kind == "HAUSGELD_VORSCHUSS" else (zero, cash, zero)


@pytest.mark.no_db
@pytest.mark.parametrize("row", CASES, ids=[row.id for row in CASES])
def test_the_guard_row_on_the_in_memory_property(row):
    world = play(row)
    check(world, row.shows)
    if row.once:
        assert invariants(world, settled={world.rows[name].id for name in row.once}) == [], row.once
    stages = way_out_stages(row)
    for number, (year, code, named, *reason) in enumerate(row.refuses):
        from app.engine.payment_placement import RecordRefusal

        with pytest.raises(RecordRefusal) as refusal:
            world.compute_ledger(year)
        assert (refusal.value.code, refusal.value.statement.period_start.year) == (code, named)
        assert not reason or refusal.value.reason == reason[0], (refusal.value.reason, reason)
        for event in stages[number]:
            replay(world, event)
    if row.refuses:
        check(world, row.shows_after)


# ------------------------------------------------------------------------------------------------------ through the API
KINDS = {"H": "HAUSGELD_VORSCHUSS", "R": "RUECKLAGENANTEIL", "S": "SONDERZAHLUNG"}


def _payload(run):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=%s", (run,))
        return cursor.fetchone()


def _inputs(run):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload->'inputs' FROM settlement_run WHERE id=%s", (run,))
        return cursor.fetchone()[0]


def plan_amounts(row):
    """(costs, reserve contribution) of the plan of a row: the Soll, of which the plan reserve part is the reserve contribution."""
    if not row.plan:
        return f"{row.soll}.00", "0.00"
    reserve = (D(row.soll) * D(row.plan[0]) / D(row.plan[1])).quantize(D("0.01"), rounding="ROUND_HALF_UP")
    return f"{D(row.soll) - reserve:.2f}", f"{reserve:.2f}"


async def _plan(api, w, year, amount, reserve="0.00"):
    from tests.financial_coverage_helpers import attest_fixture

    response = await api.post("/api/economic-plans", json={
        "property_id": w["property"], "plan_year": year, "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})
    assert response.status_code == 201, response.text
    plan = response.json()["id"]
    values = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Bewirtschaftung", "planned_amount": amount,
                                 "cost_group": "UMLAGEFAEHIG"}], "reserve_contribution_total": reserve}
    await attest_fixture(api, "economic_plan", plan, values)
    assert (await api.post(f"/api/economic-plans/{plan}/finalize", json=values)).status_code == 200
    return plan


def load_older(run, fixture, anna, payments, unlisted=()):
    """Write what an older engine froze into the statement finalized now, as older data holds it: its version, its figures, the
    record only where that engine froze one, the reserve ledger that its own tree booked (rows and balances), the key of the
    transition (the immutability trigger of ADR 0003 is off for the write, as for any frozen run). `unlisted` are owners the
    statement of today lists as payers without a unit and that an assigned-month engine did not list (#1164): its roster named the
    owners of a unit only, so they leave `paid_advances` and the owner results."""
    paid, levy = fixture["payload"]["paid"]["o"], fixture["payload"].get("levy_paid", {}).get("o")
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("SELECT snapshot_payload FROM settlement_run WHERE id=%s", (run,))
        payload = cursor.fetchone()[0]
        payload["engine_version"] = fixture["engine_version"]
        inputs = payload["inputs"]
        inputs.pop("payment_record", None)
        if "record" in fixture["payload"]:     # a statement of m4.18.0 by `main` froze one: its entries name the payments
            inputs["payment_record"] = [
                {"owner_profile_id": anna, "movement_id": payments[e["payment"]] if e["payment"] else None, "type": e["type"],
                 "role": e["role"], "cash": e["cash"], "paid": e["paid"], "levy": e["levy"]} for e in fixture["payload"]["record"]]
        if "ledger" in fixture["payload"]:     # what the ledger of that engine booked, its rows and its balances (#1119, #1120)
            rows = [{**{k: v for k, v in e.items() if k not in ("owner", "owner_profile_id", "payment", "bank_account_id")},
                     **({"payment_id": payments[e["payment"]]} if e.get("payment") else {}),
                     **({"owner_profile_id": anna} if e.get("owner") else {})}
                    for e in fixture["payload"]["ledger"]]
            balances = fixture["payload"]["ledger_balances"]
            payload["reserve_ledger"].update(
                entries=rows, opening_balance=balances["opening"], closing_balance=balances["closing"],
                contributions_total=balances["contributions_total"], withdrawals_total=balances["withdrawals_total"],
                late_cash_total=balances["late_cash_total"])
        inputs.pop("payment_transition", None)
        inputs.pop("levy_paid", None)
        inputs["paid_advances"] = [row for row in inputs["paid_advances"] if row["owner_profile_id"] not in unlisted]
        payload["result"]["owners"] = [row for row in payload["result"]["owners"] if row["owner_profile_id"] not in unlisted]
        for row in inputs["paid_advances"]:
            row["paid_total"] = paid
        for row in payload["result"]["owners"]:
            for key in ("paid", "paid_advances"):
                row[key] = paid
        if levy is not None:
            inputs["levy_paid"] = [{"owner_profile_id": anna, "paid_total": levy}]
        if fixture["payload"].get("transition"):
            start, end = fixture["payload"]["transition"]
            inputs["payment_transition"] = {"previous_period": {"start": start, "end": end}}
        cursor.execute("UPDATE settlement_run SET engine_version=%s, snapshot_payload=%s WHERE id=%s",
                       (fixture["engine_version"], Json(payload), run))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


def label_new_engine(run):
    """Label a statement of this engine as the next engine (m4.19.0) will: the rule that it never drops a credit follows."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("UPDATE settlement_run SET engine_version='m4.19.0', "
                       "snapshot_payload=jsonb_set(snapshot_payload,'{engine_version}','\"m4.19.0\"') WHERE id=%s", (run,))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


class Property:
    """A WEG replayed through the API: the same events as the in-memory world, on the real services."""

    def __init__(self, api, world, row):
        self.api, self.w, self.row = api, world, row
        self.payers = {"o": world["anna"]}         # the owner of the table (`o`, `b`) -> his profile; `b` needs a second owner (#1164)
        self.owner = world["anna"]                 # whose entries, roster figure and lines a show reads
        self.unlisted: tuple[str, ...] = ()        # owners an older statement of the row did not list (`load_older`)
        self.older = row.id                        # the fixture of the older engine: `tests/weg_older/<this>.json`
        self.payments: dict[str, str] = {}
        self.names: dict[str, str] = {}
        self.runs: dict[int, list[str]] = {}       # year -> the runs of its chain, root first
        self.finalized: dict[int, list[str]] = {}  # year -> the finalized runs of its chain, root first
        self.plans: dict[int, str] = {}
        self.frozen: dict[str, dict] = {}          # run -> what it froze, right after its finalization (GoBD)

    async def park_correction_draft(self, year):
        """Delete the correction draft of `year` (the statement it corrects stands again); the year it was parked for."""
        chain = self.runs.get(year, [])
        if len(chain) > 1 and chain[-1] not in self.finalized.get(year, []):
            response = await self.api.delete(f"/api/weg-settlements/{chain.pop()}")
            assert response.status_code == 204, response.text
            return year
        return None

    def fixture(self, year, index):
        """What the older engine froze, as the code of its commit generated it (`tests/weg_older/generate.py`)."""
        statements = json.loads((OLDER / f"{self.older}.json").read_text())
        return next(s for s in statements if s["year"] == year and s["index"] == index)

    async def freeze(self, run):
        """The payload, digest and API response of a finalized statement, and its PDF for the rows that look at it."""
        response = (await self.api.get(f"/api/weg-settlements/{run}")).json()
        frozen = {"api": {key: value for key, value in response.items() if key != "superseded_by_id"},
                  "payload": _payload(run)}
        if self.row.id in ("1", "3", "21", "21c", "21t", "L05", "L07", "T1"):
            frozen["pdf"] = (await self.api.get(f"/api/weg-settlements/{run}/pdf")).content
        return frozen

    async def plan(self, year):
        if year not in self.plans:
            self.plans[year] = self.w["plan"] if year == 2025 else await _plan(self.api, self.w, year, *plan_amounts(self.row))
        return self.plans[year]

    async def draft(self, year):
        runs = self.runs.setdefault(year, [])
        if not runs:
            runs.append(await _draft_run(self.api, self.w, await self.plan(year), year))
        return runs[-1]

    async def replay(self, event, clock):
        kind = event[0]
        anna = self.w["anna"]
        if kind == "pay":
            _, name, payment_type, amount, value_date, booked, extra = event
            clock(at(booked))
            assigned = extra.get("assigned", ...)
            year, month = (int(value_date[:4]), int(value_date[5:7])) if assigned is ... else assigned
            payment = await _owner_payment(self.api, self.w, self.payers[extra.get("owner", "o")], f"{float(amount):.2f}", KINDS[payment_type], value_date,
                                           direction=extra.get("direction", "IN"), assigned=(year, month))
            self.payments[name] = payment
            self.names[payment] = name
        elif kind == "storno":
            clock(at(event[2]))
            response = await self.api.post(f"/api/payments/{self.payments[event[1]]}/reverse", json={"note": "Synthetic"})
            assert response.status_code == 201, response.text
            self.payments[event[3]] = response.json()["id"]
            self.names[response.json()["id"]] = event[3]
        elif kind == "typed":
            pass                              # the figure typed in is data of the fixture
        elif kind == "fin":
            clock(at(event[2]))
            # The application refuses to finalize a year while the year before has a correction draft (#1117); data of an older
            # engine holds that shape (rows T1, Q3m), so the draft waits out the finalization of the older statement.
            parked = await self.park_correction_draft(event[1] - 1) if event[3] != "m4.19.0" else None
            run = await self.draft(event[1])
            await _finalize_statement(self.api, run)
            if event[3] != "m4.19.0":
                load_older(run, self.fixture(event[1], len(self.finalized.get(event[1], []))), anna, self.payments, self.unlisted)
            elif self.row.new_engine:
                label_new_engine(run)
            self.finalized.setdefault(event[1], []).append(run)
            self.frozen[run] = await self.freeze(run)
            if parked is not None:
                response = await self.api.post(f"/api/settlements/{self.finalized[parked][-1]}/correction")
                assert response.status_code == 201, response.text
                self.runs[parked].append(response.json()["id"])
        elif kind == "cor":
            clock(at(event[2]))
            response = await self.api.post(f"/api/settlements/{self.runs[event[1]][-1]}/correction")
            assert response.status_code == 201, response.text
            self.runs[event[1]].append(response.json()["id"])
        else:
            raise AssertionError(event)

    async def shows(self, show):
        """(entries by name, paid, levy) of what the show names, from the frozen payload or a calculation."""
        anna = self.owner
        if show.live:
            run = await self.draft(show.year)
            await _compute_statement(self.api, run)
        else:
            chain = self.finalized[show.year]
            run = chain[show.idx] if show.idx is not None else chain[-1]
        inputs = _inputs(run)
        entries = {self.names[e["movement_id"]]: e for e in inputs.get("payment_record", [])
                   if e["movement_id"] in self.names and e["owner_profile_id"] == anna}
        paid = next((row["paid_total"] for row in inputs["paid_advances"] if row["owner_profile_id"] == anna), "0.00")
        levy = next((row["paid_total"] for row in inputs.get("levy_paid", []) if row["owner_profile_id"] == anna), "0.00")
        self.shown_run = run
        return entries, paid, levy


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize("row", API_ROWS, ids=[row.id for row in API_ROWS])
async def test_the_guard_rows_through_the_api(client_a_admin, seed_data, clock, row):
    api = client_a_admin
    costs, reserve = plan_amounts(row)
    w = await _single_unit_weg(api, seed_data, amount=costs, reserve=reserve)
    house = Property(api, w, row)
    for event in chronological(row.events):
        await house.replay(event, clock)
    stages = way_out_stages(row)
    for number, (year, code, named, *reason) in enumerate(row.refuses):   # a statement that cannot be built on an older one refuses, naming it
        run = await house.draft(year)
        response = await api.post(f"/api/weg-settlements/{run}/compute", json={"paid_advances": []})
        if response.status_code == 422 and response.json()["detail"].get("code") == "financial_inputs_incomplete":
            # the record computes and asks for the coverage first; its reserve ledger refuses (R2, R3 of #1120)
            response = await api.get(f"/api/weg-settlements/{run}/reserve-ledger")
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail.get("previous_period_start")) == (code, f"{named}-01-01"), detail
        if reason:
            from app.engine.payment_refusals import REASONS

            assert REASONS[reason[0]] in detail["message"], detail["message"]
        chain = house.runs.get(named, [])
        draft = chain[-1] if chain and chain[-1] not in house.finalized.get(named, []) else None
        assert detail.get("correction_draft_id") == draft      # a correction draft of the named statement is named, with its link
        for event in chronological(stages[number]):
            await house.replay(event, clock)
    if row.refuses:
        for show in row.shows_after:
            await check_show(house, show)
    for run, frozen in house.frozen.items():     # GoBD: what a statement froze never changes, whatever was booked after it
        assert await house.freeze(run) == frozen, f"{run} changed after its finalization"
    for show in row.shows:
        await check_show(house, show)


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_k1_a_payer_credited_in_full_through_the_catch_up_row_of_the_year_before(client_a_admin, seed_data, clock):
    """K1 (#917, #1119) on the real services: Anna sold the unit before 2025 and pays a share of 400,00 € on 15.12.2025 for January
    2026. The statement 2025 (v0.4.0) does not credit it (it is assigned to 2026), 2026 (v0.5.1, a transition year) carries it and
    credits it in full, 400,00 €, and the ledger of 2026 takes it out of the reserve by the catch-up row. The Storno booked on
    10.02.2027 is taken back by 2027 with the negated parts of what 2026 holds: paid -400,00 and out -400,00, so that Anna is
    credited 400,00 in 2026 and -400,00 in 2027 (Σ 0 = the bank, 400,00 in and 400,00 out)."""
    from tests.test_m4_weg import _sell_unit

    row = next(r for r in ROWS if r.id == "K1")
    api = client_a_admin
    # Anna owned the unit until 31.12.2024; the plans of 2025 and later name Bernd, so that Anna has no Soll in the years of the row
    w = await _single_unit_weg(api, seed_data, period_start="2024-01-01", period_end="2024-12-31", plan_year=2024)
    await _sell_unit(api, w["unit"], "2024-12-31", "2025-01-01")
    w["plan"] = await _plan(api, w, 2025, f"{row.soll}.00")
    house = Property(api, w, row)
    for event in chronological(row.events):
        await house.replay(event, clock)
    for run, frozen in house.frozen.items():     # GoBD: what a statement froze never changes, whatever was booked after it
        assert await house.freeze(run) == frozen, f"{run} changed after its finalization"
    for show in row.shows:
        await check_show(house, show)


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_4v_the_payment_of_a_buyer_that_2025_of_an_older_engine_did_not_credit_is_carried_by_2026_through_the_api(
        client_a_admin, seed_data, clock):
    """Row 4v, the user check of #1164, on the real services: Anna holds the unit until 31.12.2025 and pays 600,00 € on the 10th of
    each month of 2025; Bernd holds it from 01.01.2026 and pays 600,00 € with value date 20.12.2025 (booked the same day). 2025 is
    finalized on 20.01.2026 by an engine of m4.10.0 whose roster names Anna only (7.200,00 €, the statement row 6 holds: its fixture
    is what that tree froze over the same twelve payments), then 2026 on 20.02.2026.

    By hand: 2025 shows nothing of Bernd (he is not on its roster, 0,00 €); 2026 shows his 600,00 € as `carried`, lists him with
    600,00 €, freezes the id of the root of 2025 as `closed_by` and says it in a line, on the API and the PDF: „Hausgeld, Zahlung vom
    20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 EUR“; 2027 shows 0,00 €. Σ 0,00 + 600,00 + 0,00 =
    600,00 €, the bank's. The statements are never rewritten: what 2025 and 2026 froze is the same after the later calls."""
    from dataclasses import replace

    from tests.test_m4_weg import _sell_unit

    row = next(r for r in ROWS if r.id == "4v")
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount=plan_amounts(row)[0])
    bernd = await _sell_unit(api, w["unit"], "2025-12-31", "2026-01-01")
    house = Property(api, w, row)
    house.payers["b"], house.owner, house.unlisted, house.older = bernd, bernd, (bernd,), "6"    # row 6: the same 2025 of m4.10.0
    for event in chronological(row.events):
        await house.replay(event, clock)
    root, carrying = house.finalized[2025][0], house.finalized[2026][0]
    assert {e["owner_profile_id"] for e in _inputs(root)["paid_advances"]} == {w["anna"]}                    # Bernd is not on its roster
    shows = [replace(show, late=None) if show.year == 2025 else show for show in row.shows]               # 2025 lists him in no result
    total = D("0.00")
    for show in shows:
        await check_show(house, show)
        total += D((await house.shows(show))[1])
    assert total == D("600.00")                                                                          # Σ over all years = the bank's
    roster = {e["owner_profile_id"]: e["paid_total"] for e in _inputs(carrying)["paid_advances"]}
    assert roster[bernd] == "600.00"                                                                     # the payer is on the roster of 2026
    [owner] = [o for o in (await api.get(f"/api/weg-settlements/{carrying}")).json()["owner_results"] if o["owner_profile_id"] == bernd]
    assert [(line["closed"], line["amount"]) for line in owner["late_bookings"]] == [
        ({"start": "2025-01-01", "end": "2025-12-31"}, "600.00")]
    for run, frozen in house.frozen.items():     # GoBD: what a statement froze never changes, whatever was booked after it
        assert await house.freeze(run) == frozen, f"{run} changed after its finalization"


def german(amount: str) -> str:
    """1000.00 -> 1.000,00"""
    whole, cents = amount.split(".")
    return f"{int(whole):,}".replace(",", ".") + "," + cents


def expected_lines(row, show) -> list[dict]:
    """The lines of the take-backs a show names, as the table has them by hand: the type and the value date of the payment, the Berlin
    day of its Storno, the years that credited it, the amount."""
    pays = {event[1]: event for event in row.events if event[0] == "pay"}
    stornos = {event[3]: event for event in row.events if event[0] == "storno"}
    found = []
    for name, (credited, amount) in show.lines.items():
        _, original, booked, _ = stornos[name]
        payment = pays[original]
        found.append({"payment_type": KINDS[payment[2]], "value_date": payment[4],
                      "reversed_on": at(booked).astimezone(ZoneInfo("Europe/Berlin")).date().isoformat(),
                      "credited": [{"start": f"{year}-01-01", "end": f"{year}-12-31"} for year, _ in credited], "amount": amount})
    return sorted(found, key=lambda line: json.dumps(line, sort_keys=True))


async def check_lines_through_the_api(house, show, entries) -> None:
    """The take-backs of the owner as the record froze them name the run of the statement that credited them, and the API and the
    PDF of the statement say it (#1121): one line per take-back, a statement without any has no key."""
    anna = house.owner
    expected = {name: [house.finalized[year][index] for year, index in credited] for name, (credited, _) in show.lines.items()}
    assert {name: e["credited_by"] for name, e in entries.items() if e.get("credited_by")} == expected, (show.year, show.idx)
    response = (await house.api.get(f"/api/weg-settlements/{house.shown_run}")).json()
    owner = next(result for result in response["owner_results"] if result["owner_profile_id"] == anna)
    if not show.lines:
        assert "takebacks" not in owner, (show.year, show.idx, owner.get("takebacks"))
        return
    assert sorted(owner["takebacks"], key=lambda line: json.dumps(line, sort_keys=True)) == expected_lines(house.row, show)
    if show.live:
        return                              # a draft has no PDF
    text = " ".join(pdf_text((await house.api.get(f"/api/weg-settlements/{house.shown_run}/pdf")).content).split())
    assert text.count("Zurückgenommene Gutschriften") == 1
    for line in expected_lines(house.row, show):
        kind = {"HAUSGELD_VORSCHUSS": "Hausgeld", "RUECKLAGENANTEIL": "Rücklagenanteil", "SONDERZAHLUNG": "Sonderumlage"}[line["payment_type"]]
        years = " und ".join(f"01.01.{c['start'][:4]} bis 31.12.{c['end'][:4]}" for c in line["credited"])
        date = lambda iso: ".".join(reversed(iso.split("-")))  # noqa: E731
        assert (f"{kind}, Zahlung vom {date(line['value_date'])}: gutgeschrieben in {'der Abrechnung' if len(line['credited']) == 1 else 'den Abrechnungen'} "
                f"{years}, storniert am {date(line['reversed_on'])}, zurückgenommen {german(line['amount'])} EUR") in text


def expected_late_lines(row, show) -> list[dict]:
    """The lines of the late payments a show names, as the table has them by hand: the type and the value date of the payment, the
    year that was closed (the whole calendar year of the statement), the amount."""
    pays = {event[1]: event for event in row.events if event[0] == "pay"}
    return sorted(({"payment_type": KINDS[pays[name][2]], "value_date": pays[name][4],
                    "closed": {"start": f"{year}-01-01", "end": f"{year}-12-31"}, "amount": amount}
                   for name, ((year, _), amount) in show.late.items()), key=lambda line: json.dumps(line, sort_keys=True))


# One sentence that holds for every line of every row: it states only what the frozen key means, that what the closed statement does not
# contain counts once in this one. It says nothing of when the payment was booked (rows L12 and T1: booked before its year was finalized,
# left to a later one) and nothing of how much of it the closed statement holds (row H1: half of it).
LATE_PARAGRAPH = ("Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, "
                  "zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.")


async def check_late_through_the_api(house, show, entries) -> None:
    """The entries of the owner that name the year a payment was carried for freeze the id of the statement that closed it, and the
    API and the PDF of the statement say it (#1122): one line per late payment, a statement without any has no key and no block."""
    anna = house.owner
    expected = {name: house.finalized[year][index] for name, ((year, index), _) in show.late.items()}
    assert {name: e["closed_by"] for name, e in entries.items() if e.get("closed_by")} == expected, (show.year, show.idx)
    response = (await house.api.get(f"/api/weg-settlements/{house.shown_run}")).json()
    owner = next(result for result in response["owner_results"] if result["owner_profile_id"] == anna)
    text = None if show.live else " ".join(pdf_text((await house.api.get(f"/api/weg-settlements/{house.shown_run}/pdf")).content).split())
    if not show.late:
        assert "late_bookings" not in owner, (show.year, show.idx, owner.get("late_bookings"))
        assert text is None or "Nachträglich gebuchte Zahlungen" not in text
        return
    assert sorted(owner["late_bookings"], key=lambda line: json.dumps(line, sort_keys=True)) == expected_late_lines(house.row, show)
    if text is None:
        return                              # a draft has no PDF
    assert text.count("Nachträglich gebuchte Zahlungen") == 1 and text.count(LATE_PARAGRAPH) == 1
    date = lambda iso: ".".join(reversed(iso.split("-")))  # noqa: E731
    for line in expected_late_lines(house.row, show):
        kind = {"HAUSGELD_VORSCHUSS": "Hausgeld", "RUECKLAGENANTEIL": "Rücklagenanteil", "SONDERZAHLUNG": "Sonderumlage"}[line["payment_type"]]
        refund = line["amount"].startswith("-")          # a late refund (#1260): „Rückzahlung vom …“ and the amount with its minus sign
        amount = ("\u2212" if refund else "") + german(line["amount"].lstrip("-"))
        assert (f"{kind}, {'Rückzahlung' if refund else 'Zahlung'} vom {date(line['value_date'])} (Abrechnung "
                f"{date(line['closed']['start'])} bis {date(line['closed']['end'])} bereits abgeschlossen): {amount} EUR") in text


def expected_refund_lines(row, show) -> list[dict]:
    """The lines of the refunds a show gives back, as the table has them by hand: the type and the value date of the refund, the Berlin
    day of its Storno, the amount given back."""
    pays = {event[1]: event for event in row.events if event[0] == "pay"}
    stornos = {event[3]: event for event in row.events if event[0] == "storno"}
    found = []
    for name, (_, amount) in show.refunded.items():
        _, original, booked, _ = stornos[name]
        found.append({"payment_type": KINDS[pays[original][2]], "value_date": pays[original][4],
                      "reversed_on": at(booked).astimezone(ZoneInfo("Europe/Berlin")).date().isoformat(), "amount": amount})
    return sorted(found, key=lambda line: json.dumps(line, sort_keys=True))


REFUND_PARAGRAPH = ("Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach storniert "
                    "wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene "
                    "Abrechnung bleibt unverändert.")


async def check_refunded_through_the_api(house, show, entries) -> None:
    """The Storno of a refund a finalized year charged freezes the ids of the statements that charged it, and the API and the PDF of the
    statement say it (#1260): one line per refund given back, a statement without any has no key and no paragraph."""
    anna = house.owner
    expected = {name: [house.finalized[year][index] for year, index in charged] for name, (charged, _) in show.refunded.items()}
    assert {name: e["charged_by"] for name, e in entries.items() if e.get("charged_by")} == expected, (show.year, show.idx)
    response = (await house.api.get(f"/api/weg-settlements/{house.shown_run}")).json()
    owner = next(result for result in response["owner_results"] if result["owner_profile_id"] == anna)
    text = None if show.live else " ".join(pdf_text((await house.api.get(f"/api/weg-settlements/{house.shown_run}/pdf")).content).split())
    if not show.refunded:
        assert "refund_takebacks" not in owner, (show.year, show.idx, owner.get("refund_takebacks"))
        assert text is None or "Zurückgenommene Rückzahlungen" not in text
        return
    assert sorted(owner["refund_takebacks"], key=lambda line: json.dumps(line, sort_keys=True)) == expected_refund_lines(house.row, show)
    if text is None:
        return                              # a draft has no PDF
    assert text.count("Zurückgenommene Rückzahlungen") == 1 and text.count(REFUND_PARAGRAPH) == 1
    date = lambda iso: ".".join(reversed(iso.split("-")))  # noqa: E731
    for line in expected_refund_lines(house.row, show):
        kind = {"HAUSGELD_VORSCHUSS": "Hausgeld", "RUECKLAGENANTEIL": "Rücklagenanteil", "SONDERZAHLUNG": "Sonderumlage"}[line["payment_type"]]
        assert (f"{kind}, Rückzahlung vom {date(line['value_date'])}, storniert am {date(line['reversed_on'])}, "
                f"wieder gutgeschrieben {german(line['amount'])} EUR") in text


@pytest.mark.no_db
def test_a_payment_the_closed_statement_holds_in_part_is_one_line_of_the_part_it_lacks_on_the_api_and_the_pdf():
    """#1122, review round 2 (row H1): the short fiscal year 01.01. to 30.06.2025 is finalized by `m4.10.0`, and a Hausgeld payment of
    1.200,00 € (value date 15.06.2025) is assigned to the whole year 2025.

    By hand: the statement counts the months of the payment that lie in its period, 6 of 12, so 600,00 € of 1.200,00 €. The statement
    after it (01.07.2025 to 30.06.2026) carries the other 600,00 € and names the first as the one that closed the year, so the two
    count 1.200,00 € = the payment, once. Its line is „Hausgeld, Zahlung vom 15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits
    abgeschlossen): 600,00 €“ and no figure of 1.200,00 €; the paragraph above it says „Soweit“ and states nothing of how much of the
    payment the closed statement holds."""
    from app.api.weg_settlements import OwnerBalanceOut
    from app.engine.payment_record import entries_payload
    from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
    from app.services.weg_late_bookings import late_booking_entries, late_booking_lines
    from app.services.weg_owner_balance import owner_balance_results
    from tests.test_weg_late_booking_lines import LINE_OF_COST, payload_of, run_of

    world = play(next(row for row in ROWS if row.id == "H1"))
    payment, owner = world.rows["hg"], world.owner_ids["o"]
    root, carrying = world.chains[2025][0].statement, world.standing(2026).statement      # the root, never its correction
    assert payment.amount == D("1200.00") and (payment.period_year, payment.period_month) == (2025, None)
    assert (root.period_start.isoformat(), root.period_end.isoformat()) == ("2025-01-01", "2025-06-30")
    assert root.paid[owner] == D("600.00") and carrying.paid[owner] == D("600.00")             # 6/12 of 1.200,00 and what is left
    assert root.paid[owner] + carrying.paid[owner] == payment.amount                           # the payment, once
    [entry] = [e for e in carrying.entries if e.movement_id == payment.id]
    assert (entry.role, str(entry.cash), entry.closed_by) == ("carried", "600.00", root.id)

    payload = payload_of(str(owner), record=entries_payload(carrying.entries))
    lines = late_booking_lines(late_booking_entries(payload), {str(payment.id): payment.value_date},
                               {str(root.id): (root.period_start, root.period_end)})
    line = {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-06-15", "closed": {"start": "2025-01-01", "end": "2025-06-30"},
            "amount": "600.00"}
    assert lines == {str(owner): [line]}

    result = owner_balance_results(payload, None, None, None, lines)[0]            # the API answer
    assert result["late_bookings"] == [line]
    assert OwnerBalanceOut(**result).model_dump(mode="json")["late_bookings"] == [line]
    assert "1200.00" not in json.dumps(result["late_bookings"])

    cost = SimpleNamespace(**{**vars(LINE_OF_COST), "addressee_owner_profile_id": owner})     # the owner's cost line
    pdf = render_weg_jahresabrechnung_pdf(run_of(payload), [cost], late_bookings=lines)       # the PDF
    text = " ".join(pdf_text(pdf).split())
    assert text.count(LATE_PARAGRAPH) == 1
    assert text.count("Hausgeld, Zahlung vom 15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits abgeschlossen): 600,00 EUR") == 1
    assert "1.200,00" not in text and "Eine Zahlung, die in der abgeschlossenen" not in text


async def check_show(house, show):
    entries, paid, levy = await house.shows(show)
    for name, (role, cash) in show.lands.items():
        assert name in entries, f"{show.year}{show.idx or ''}: no entry for {name}; has {sorted(entries)}"
        assert (entries[name]["role"], entries[name]["cash"]) == (role, cash), (show.year, show.idx, name)
    for name in show.absent:
        assert name not in entries, (show.year, show.idx, name, entries[name])
    if show.paid is not None:
        assert paid == show.paid, (show.year, show.idx, "paid")
    if show.levy is not None:
        assert levy == show.levy, (show.year, show.idx, "levy")
    for name, e in entries.items():
        expected = parts_of(show, name, e["type"], e["cash"])
        assert expected == (e["paid"], e["levy"], e.get("out", expected[2])), (show.year, show.idx, name, "paid, levy, out")
    if show.lines is not None:
        await check_lines_through_the_api(house, show, entries)
    if show.late is not None:
        await check_late_through_the_api(house, show, entries)
    if show.refunded is not None:
        await check_refunded_through_the_api(house, show, entries)
    if show.ledger is not None or show.opening is not None or show.closing is not None or show.corrections is not None:
        ledger = _payload(house.shown_run)[0]["reserve_ledger"]      # what the statement froze, or the draft computed (#1120)
        check_ledger(show, ledger["entries"], house.names, house.w["anna"], ledger["opening_balance"], ledger["closing_balance"],
                     ledger.get("opening_corrections", "0.00"))


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_statement_of_another_property_is_never_read(client_a_admin, seed_data, clock):
    """Row 17: the placement reads the payments and the statements of its own property and reserve only (#1118).

    Two properties of one organization each finalize 2025 with the twelve payments of 600,00 €. In the second the December
    payment is returned on 10.02.2026. Its statement 2026 takes the 600,00 € back; the statement 2026 of the first, which
    shares the period, the plan year and the owner's name pattern, shows neither the Storno nor a credit of the other
    property's 2025 (by hand: one payment of 600,00 € in January 2026, so 600,00 €).
    """
    from tests.test_m4_weg import _next_statement_run

    api = client_a_admin
    first = await _single_unit_weg(api, seed_data, amount="7200.00")
    second = await _single_unit_weg(api, seed_data, amount="7200.00")
    decembers, finalized_2025 = {}, {}
    for w in (first, second):
        for month in range(1, 13):
            clock(at(f"2025-{month:02d}-10"))
            payment = await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", f"2025-{month:02d}-10",
                                           assigned=(2025, month))
            decembers[w["property"]] = payment
        clock(at("2026-01-05"))
        finalized_2025[w["property"]] = (await _finalize_statement(api, await _draft_run(api, w, w["plan"], 2025)))["id"]
    clock(at("2026-01-10"))
    await _owner_payment(api, first, first["anna"], "600.00", "HAUSGELD_VORSCHUSS", "2026-01-10", assigned=(2026, 1))
    clock(at("2026-02-10T13:00"))
    response = await api.post(f"/api/payments/{decembers[second['property']]}/reverse", json={"note": "Synthetic return"})
    assert response.status_code == 201, response.text
    storno = response.json()["id"]
    figures = {}
    for key, w in (("first", first), ("second", second)):
        run = await _next_statement_run(api, w, amount="7200.00")
        await _compute_statement(api, run)
        figures[key] = _inputs(run)
    assert [(e["role"], e["cash"]) for e in figures["first"]["payment_record"]] == [("received", "600.00")]
    assert [(e["movement_id"], e["role"], e["cash"]) for e in figures["second"]["payment_record"]] == [
        (storno, "taken_back", "-600.00")]
    # the take-back names the 2025 of its own property (#1121), never the 2025 of the other one, which has the same period
    assert [e.get("credited_by") for e in figures["second"]["payment_record"]] == [[finalized_2025[second["property"]]]]
    assert finalized_2025[first["property"]] != finalized_2025[second["property"]]
    assert all("credited_by" not in e for e in figures["first"]["payment_record"])
    assert [row["paid_total"] for row in figures["first"]["paid_advances"]] == ["600.00"]
    assert [row["paid_total"] for row in figures["second"]["paid_advances"]] == ["-600.00"]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_late_payment_names_the_year_of_its_own_property_never_the_one_beside_it(client_a_admin, seed_data, clock):
    """Row 17 for #1122: two properties of one organization each finalize 2025 with eleven payments of 600,00 € (no November) on
    15.02.2026. The November payment (value date 20.11.2025) is booked on 01.03.2026 into the second one only, and each has received
    600,00 € in January 2026.

    By hand: the statement 2026 of the second carries the 600,00 € once, 1.200,00 € = 600,00 € + 600,00 €, and its entry names the
    2025 of the second property, never the 2025 of the first, which has the same period; the statement 2026 of the first holds only its
    own January, 600,00 €, carries nothing and shows no line.
    """
    from tests.test_m4_weg import _next_statement_run

    api = client_a_admin
    first = await _single_unit_weg(api, seed_data, amount="7200.00")
    second = await _single_unit_weg(api, seed_data, amount="7200.00")
    finalized_2025 = {}
    for w in (first, second):
        for month in (m for m in range(1, 13) if m != 11):
            clock(at(f"2025-{month:02d}-10"))
            await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", f"2025-{month:02d}-10", assigned=(2025, month))
        clock(at("2026-01-10"))
        await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", "2026-01-10", assigned=(2026, 1))
        clock(at("2026-02-15"))
        finalized_2025[w["property"]] = (await _finalize_statement(api, await _draft_run(api, w, w["plan"], 2025)))["id"]
    clock(at("2026-03-01"))
    november = await _owner_payment(api, second, second["anna"], "600.00", "HAUSGELD_VORSCHUSS", "2025-11-20", assigned=(2025, 11))
    figures, runs = {}, {}
    for key, w in (("first", first), ("second", second)):
        runs[key] = await _next_statement_run(api, w, amount="7200.00")
        await _compute_statement(api, runs[key])
        figures[key] = _inputs(runs[key])
    assert [(e["role"], e["cash"], e.get("closed_by")) for e in figures["first"]["payment_record"]] == [("received", "600.00", None)]
    assert sorted((e["movement_id"] == november, e["role"], e["cash"], e.get("closed_by")) for e in figures["second"]["payment_record"]) == [
        (False, "received", "600.00", None), (True, "carried", "600.00", finalized_2025[second["property"]])]
    assert finalized_2025[first["property"]] != finalized_2025[second["property"]]
    assert [row["paid_total"] for row in figures["first"]["paid_advances"]] == ["600.00"]
    assert [row["paid_total"] for row in figures["second"]["paid_advances"]] == ["1200.00"]
    shown = {key: (await api.get(f"/api/weg-settlements/{run}")).json()["owner_results"][0] for key, run in runs.items()}
    assert "late_bookings" not in shown["first"]
    assert shown["second"]["late_bookings"] == [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20",
                                                  "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "600.00"}]


async def a_circle_apart(seed, w, closed_run) -> None:
    """Put `closed_run` and its plan into a reviewed WEG circle that no user has a grant for, and everything else the property has (banks, payments,
    costs, plans and the other statements) into a whole-property circle that the administrator may read, as `classified_circle` of
    `test_weg_correction_draft_deletion` does for all of it: from then on the administrator reads one Abrechnungskreis, not the other."""
    import uuid

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from tests.conftest import MIGRATOR_URL

    ids = {"org": seed["org_a_id"], "actor": seed["user_a_admin_id"], "property": uuid.UUID(w["property"]),
           "unit": uuid.UUID(w["unit"]), "owner": uuid.UUID(w["anna"]), "apart": uuid.uuid4(), "mine": uuid.uuid4(), "run": uuid.UUID(closed_run),
           "plan": uuid.UUID(w["plan"])}
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as db:
            for scope, whole in (("apart", False), ("mine", True)):
                await db.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
                    VALUES(:scope,:org,:property,'WEG',:label,'1900-01-01',:whole,'REVIEWED',:actor)"""),
                                 {**ids, "scope": ids[scope], "whole": whole, "label": f"Reviewed WEG circle {scope}"})
            await db.execute(text("""INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id,owner_profile_id)
                VALUES(:org,:apart,:property,:unit,:owner)"""), ids)
            for column in ("economic_plan_id", "settlement_run_id"):      # a statement shares the circle of the plan it is linked to
                await db.execute(text(f"""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,{column},origin,reason,reviewed_by)
                    VALUES(:org,:property,:apart,:{'plan' if column == 'economic_plan_id' else 'run'},'REVIEWED','Reviewed assignment',:actor)"""), ids)
            for table in ["bank_account", "payment", "cost_entry", "economic_plan", "settlement_run"]:
                extra, value = (",payment_bank_account_id", ",r.bank_account_id") if table == "payment" else ("", "")
                await db.execute(text(f"""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,{table}_id,origin,reason,reviewed_by{extra})
                    SELECT :org,:property,:mine,r.id,'REVIEWED','Reviewed assignment',:actor{value}
                    FROM {table} r WHERE r.organization_id=:org AND r.property_id=:property
                    AND NOT EXISTS(SELECT 1 FROM accounting_scope_binding b WHERE b.organization_id=:org AND b.{table}_id=r.id)"""), ids)
            await db.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
                VALUES(:org,:mine,:actor,ARRAY['read','prepare','confirm','approve','export'],:actor,'Reviewed WEG access')"""), ids)
    finally:
        await engine.dispose()


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_reader_of_one_abrechnungskreis_sees_the_late_line_without_the_period_of_a_statement_of_another(client_a_admin, seed_data, clock):
    """#1122, review round 1: the line of a late payment names the period of the statement that closed its year, read when the page is
    drawn, and a reader who has no grant for the Abrechnungskreis of that statement must not learn of it (RLS, `financial_scope_access`).

    By hand (Soll 7.200,00 €): 2025 has eleven payments of 600,00 € (no November) and is finalized on 15.02.2026, the November payment
    (value date 20.11.2025) is booked on 01.03.2026, 2026 has 1.200,00 € of January and February and is finalized on 20.03.2026: its
    one line is „Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €“. Then the 2025
    statement is put into a circle that the administrator holds no grant for and the 2026 statement into one he holds: API and PDF show
    the line „Hausgeld, Zahlung vom 20.11.2025: 600,00 €“ without the bracket, 1.800,00 € paid as before, and nothing of the 2025
    statement, neither its id nor its period."""
    from tests.test_m4_weg import _next_statement_run

    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount="7200.00")
    for month in (m for m in range(1, 13) if m != 11):
        clock(at(f"2025-{month:02d}-10"))
        await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", f"2025-{month:02d}-10", assigned=(2025, month))
    for month in (1, 2):
        clock(at(f"2026-{month:02d}-10"))
        await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", f"2026-{month:02d}-10", assigned=(2026, month))
    clock(at("2026-02-15"))
    run_2025 = (await _finalize_statement(api, await _draft_run(api, w, w["plan"], 2025)))["id"]
    clock(at("2026-03-01"))
    await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", "2025-11-20", assigned=(2025, 11))
    run_2026 = await _next_statement_run(api, w, amount="7200.00")
    clock(at("2026-03-20"))
    await _finalize_statement(api, run_2026)

    async def read():
        shown = await api.get(f"/api/weg-settlements/{run_2026}")
        assert shown.status_code == 200, shown.text
        pdf = await api.get(f"/api/weg-settlements/{run_2026}/pdf")
        assert pdf.status_code == 200, pdf.text[:300]
        return shown, " ".join(pdf_text(pdf.content).split())

    line = {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20", "amount": "600.00"}
    shown, text = await read()
    assert shown.json()["owner_results"][0]["late_bookings"] == [{**line, "closed": {"start": "2025-01-01", "end": "2025-12-31"}}]
    assert "Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 EUR" in text

    await a_circle_apart(seed_data, w, run_2025)
    shown, text = await read()
    owner = shown.json()["owner_results"][0]
    assert owner["late_bookings"] == [{**line, "closed": None}] and owner["paid"] == "1800.00"
    # nothing of the statement of 2025 in the whole answer, not only in the lines: neither its id nor its period (round 2 of the review)
    answer = json.dumps(shown.json(), sort_keys=True)
    assert shown.text.count(run_2025) == 0 and answer.count(run_2025) == 0
    assert "2025-01-01" not in answer and "2025-12-31" not in answer
    assert "Hausgeld, Zahlung vom 20.11.2025: 600,00 EUR" in text
    assert "bereits abgeschlossen" not in text and run_2025 not in text
    assert "01.01.2025" not in text and "31.12.2025" not in text
