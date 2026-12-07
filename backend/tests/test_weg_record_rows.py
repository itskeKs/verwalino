"""The guard table of the frozen payment record, replayed on an in-memory property and on the real services (#1118).

`weg_record_rows` holds every event order of #916 and #1002 with the figures worked out by hand. Each row runs here twice:
on the `weg_record_world` (the pure placement over statements held in memory, fast and exact on the clock) and, for the rows
that the application can produce on its own, through the API with a fixed clock (`test_the_guard_rows_through_the_api`).
"""
from __future__ import annotations

import pytest

import json
from pathlib import Path

import psycopg2
from psycopg2.extras import Json

from tests.test_m4_weg import (
    SYNC_URL, _compute_statement, _draft_run, _finalize_statement, _owner_payment, _single_unit_weg,
)
from tests.weg_record_rows import ROWS, Show
from tests.weg_record_clock import at, clock as clock  # noqa: F401

D = __import__("decimal").Decimal
CASES = [row for row in ROWS if row.c]
OLDER = Path(__file__).with_name("weg_older")
# The rows the application can run through its API: one owner (a second one needs a sale of the unit, which these rows do not
# make); a statement of an older engine is loaded from the fixture that the code that froze it generated (`tests/weg_older`).
API_ROWS = [row for row in CASES if not any(
    event[0] == "pay" and (event[6].get("owner") == "b") for event in row.events)
    and (not row.older or (OLDER / f"{row.id}.json").exists())]


def play(row, events=None):
    from tests.weg_record_world import World

    world = World(soll={year: {"o": row.soll, "b": row.soll} for year in range(2020, 2031)}, pr1=row.pr1,
                  owns_from={"b": row.buyer} if row.buyer else {})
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


def replay(world, event) -> None:
    kind = event[0]
    if kind == "pay":
        _, name, payment_type, amount, value_date, booked, extra = event
        world.book(name, payment_type, amount, value_date, booked, **extra)
    elif kind == "storno":
        world.storno(event[1], event[2], as_name=event[3])
    elif kind == "fin":
        assert world.finalize(event[1], event[2], engine=event[3]) is not None, (event, world.refusals[-1:])
    elif kind == "cor":
        world.correct(event[1], event[2])
    elif kind == "discard":
        world.discard(event[1])
    elif kind == "typed":
        world.typed_next = True
    else:
        raise AssertionError(event)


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


@pytest.mark.no_db
@pytest.mark.parametrize("row", CASES, ids=[row.id for row in CASES])
def test_the_guard_row_on_the_in_memory_property(row):
    world = play(row)
    check(world, row.shows)
    for year, code, named in row.refuses:
        from app.engine.payment_placement import RecordRefusal

        with pytest.raises(RecordRefusal) as refusal:
            world.compute(year)
        assert (refusal.value.code, refusal.value.statement.period_start.year) == (code, named)
        for event in row.way_out:
            replay(world, event)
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


async def _plan(api, w, year, amount):
    from tests.financial_coverage_helpers import attest_fixture

    response = await api.post("/api/economic-plans", json={
        "property_id": w["property"], "plan_year": year, "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})
    assert response.status_code == 201, response.text
    plan = response.json()["id"]
    values = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Bewirtschaftung", "planned_amount": amount,
                                 "cost_group": "UMLAGEFAEHIG"}], "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plan, values)
    assert (await api.post(f"/api/economic-plans/{plan}/finalize", json=values)).status_code == 200
    return plan


def load_older(run, fixture, anna, payments):
    """Write what an older engine froze into the statement finalized now, as older data holds it: its version, its figures, the
    record only where that engine froze one, the key of the transition (the immutability trigger of ADR 0003 is off for the
    write, as for any frozen run)."""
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
        inputs.pop("payment_transition", None)
        inputs.pop("levy_paid", None)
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
        statements = json.loads((OLDER / f"{self.row.id}.json").read_text())
        return next(s for s in statements if s["year"] == year and s["index"] == index)

    async def freeze(self, run):
        """The payload, digest and API response of a finalized statement, and its PDF for the rows that look at it."""
        response = (await self.api.get(f"/api/weg-settlements/{run}")).json()
        frozen = {"api": {key: value for key, value in response.items() if key != "superseded_by_id"},
                  "payload": _payload(run)}
        if self.row.id in ("1", "3", "21"):
            frozen["pdf"] = (await self.api.get(f"/api/weg-settlements/{run}/pdf")).content
        return frozen

    async def plan(self, year):
        if year not in self.plans:
            self.plans[year] = self.w["plan"] if year == 2025 else await _plan(self.api, self.w, year, f"{self.row.soll}.00")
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
            payment = await _owner_payment(self.api, self.w, anna, f"{float(amount):.2f}", KINDS[payment_type], value_date,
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
                load_older(run, self.fixture(event[1], len(self.finalized.get(event[1], []))), anna, self.payments)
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
        anna = self.w["anna"]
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
        return entries, paid, levy


@pytest.mark.asyncio
@pytest.mark.parametrize("row", API_ROWS, ids=[row.id for row in API_ROWS])
async def test_the_guard_rows_through_the_api(client_a_admin, seed_data, clock, row):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount=f"{row.soll}.00")
    house = Property(api, w, row)
    for event in chronological(row.events):
        await house.replay(event, clock)
    for year, code, named in row.refuses:        # a statement that cannot be built on an older one refuses, naming it
        run = await house.draft(year)
        response = await api.post(f"/api/weg-settlements/{run}/compute", json={"paid_advances": []})
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail["previous_period_start"]) == (code, f"{named}-01-01")
        chain = house.runs.get(named, [])
        draft = chain[-1] if chain and chain[-1] not in house.finalized.get(named, []) else None
        assert detail.get("correction_draft_id") == draft      # a correction draft of the named statement is named, with its link
        for event in chronological(row.way_out):
            await house.replay(event, clock)
        for show in row.shows_after:
            await check_show(house, show)
    for run, frozen in house.frozen.items():     # GoBD: what a statement froze never changes, whatever was booked after it
        assert await house.freeze(run) == frozen, f"{run} changed after its finalization"
    for show in row.shows:
        await check_show(house, show)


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
    decembers = {}
    for w in (first, second):
        for month in range(1, 13):
            clock(at(f"2025-{month:02d}-10"))
            payment = await _owner_payment(api, w, w["anna"], "600.00", "HAUSGELD_VORSCHUSS", f"2025-{month:02d}-10",
                                           assigned=(2025, month))
            decembers[w["property"]] = payment
        clock(at("2026-01-05"))
        await _finalize_statement(api, await _draft_run(api, w, w["plan"], 2025))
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
    assert [row["paid_total"] for row in figures["first"]["paid_advances"]] == ["600.00"]
    assert [row["paid_total"] for row in figures["second"]["paid_advances"]] == ["-600.00"]
