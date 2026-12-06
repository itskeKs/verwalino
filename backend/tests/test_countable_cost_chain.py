"""A cost item whose correction was rejected still counts (issue #991).

The rule (``app/repositories/cost_chain.py``): the countable item of a correction chain is its LAST CONFIRMED item. A
correction that is open or rejected counts for nothing, and the confirmed item before it keeps counting until a later
correction is confirmed; a rejected correction can be corrected again from the last confirmed content; no confirmed row
is rewritten. Every figure below is worked out by hand from that sentence, per order of events.

``ORDERS`` is the guard: each order of events is replayed through the real routes, then EVERY reader of countable cost
items is asked and must name the same item with the same amount. A reader that copies the old filter
(``confirmed AND superseded_by_id IS NULL``) fails the orders in which a correction is open or was rejected.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app.core.db import set_tenant_context
from app.repositories.cost_chain import countable_sql
from app.repositories.cost_entry_repo import CostEntryRepository
from app.repositories.datev_export_repo import DatevExportRepository
from app.repositories.economic_plan_repo import EconomicPlanRepository
from app.repositories.fristen_repo import FristenRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository

YEAR = (date(2025, 1, 1), date(2025, 12, 31))
D = Decimal


@dataclass(frozen=True)
class Order:
    """One order of events and what the domain says counts afterwards: the amount and the item that carries it."""

    name: str
    steps: tuple
    amount: str
    counted: str | None


def draft(name, amount): return ("draft", name, amount)
def confirm(name): return ("confirm", name)
def reject(name): return ("reject", name)
def correct(name, source, amount): return ("correct", name, source, amount)


ORIGINAL = (draft("a", "100.00"), confirm("a"))
ONCE = ORIGINAL + (correct("b", "a", "120.00"),)
REJECTED_ONCE = ONCE + (reject("b"),)
AGAIN = REJECTED_ONCE + (correct("c", "b", "130.00"),)
REJECTED_TWICE = AGAIN + (reject("c"),)
TWO_CONFIRMED = ORIGINAL + (correct("b", "a", "120.00"), confirm("b"), correct("c", "b", "150.00"), confirm("c"))

# Hand-computed: the sentence of the rule applied to the chain after the last step.
ORDERS = [
    Order("confirmed original", ORIGINAL, "100.00", "a"),
    Order("a draft that was never confirmed counts for nothing", (draft("a", "100.00"),), "0.00", None),
    Order("a first entry that was rejected counts for nothing", (draft("a", "100.00"), reject("a")), "0.00", None),
    # 100 stays while the correction waits: the confirmed item counts until a later correction is confirmed.
    Order("correction open", ONCE, "100.00", "a"),
    Order("correction confirmed", ONCE + (confirm("b"),), "120.00", "b"),
    # The defect of the issue: both items dropped out, 0,00 was counted.
    Order("correction rejected", REJECTED_ONCE, "100.00", "a"),
    Order("rejected, corrected again from the rejected item, open", AGAIN, "100.00", "a"),
    Order("rejected, corrected again from the rejected item, confirmed", AGAIN + (confirm("c"),), "130.00", "c"),
    Order("rejected, corrected again, rejected again", REJECTED_TWICE, "100.00", "a"),
    Order("rejected, corrected again from the original, open",
          REJECTED_ONCE + (correct("c", "a", "130.00"),), "100.00", "a"),
    Order("rejected, corrected again from the original, confirmed",
          REJECTED_ONCE + (correct("c", "a", "130.00"), confirm("c")), "130.00", "c"),
    Order("rejected three times in a row, then corrected and confirmed",
          REJECTED_TWICE + (correct("d", "c", "140.00"), reject("d"), correct("e", "d", "150.00"), confirm("e")),
          "150.00", "e"),
    Order("two confirmed corrections", TWO_CONFIRMED, "150.00", "c"),
    Order("a third correction open after two confirmed ones",
          TWO_CONFIRMED + (correct("d", "c", "160.00"),), "150.00", "c"),
    Order("a third correction rejected after two confirmed ones",
          TWO_CONFIRMED + (correct("d", "c", "160.00"), reject("d")), "150.00", "c"),
    Order("a rejected third correction corrected again and confirmed",
          TWO_CONFIRMED + (correct("d", "c", "160.00"), reject("d"), correct("e", "d", "170.00"), confirm("e")),
          "170.00", "e"),
    Order("a correction confirmed after a rejected one is itself corrected and rejected",
          AGAIN + (confirm("c"), correct("d", "c", "140.00"), reject("d")), "130.00", "c"),
]


async def new_property(client):
    response = await client.post("/api/properties", json={
        "name": f"Korrekturkette {uuid.uuid4().hex[:8]}", "management_type": "MISCH", "fiscal_year_start_month": 1})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def cost_category(client):
    return (await client.get("/api/cost-categories")).json()[0]


def cost_body(prop, cat, amount, **extra):
    return {"property_id": prop, "cost_category_id": cat["id"], "invoice_date": "2025-06-01",
            "service_period_from": "2025-01-01", "service_period_to": "2025-12-31", "gross_amount": amount,
            "tenant_apportionable": "UMLAGEFAEHIG", "source": "MANUAL", **extra}


async def replay(client, prop, steps):
    """Run the steps through the real routes; every step must succeed. Returns ``{name: id}``."""
    cat, ids = await cost_category(client), {}
    for step in steps:
        match step:
            case ("draft", name, amount):
                answer = await client.post("/api/cost-entries", json=cost_body(prop, cat, amount))
            case ("confirm", name):
                answer = await client.post(f"/api/cost-entries/{ids[name]}/confirm")
            case ("reject", name):
                answer = await client.post(f"/api/cost-entries/{ids[name]}/reject")
            case ("correct", name, source, amount):
                answer = await client.post(f"/api/cost-entries/{ids[source]}/correction", json={"gross_amount": amount})
        assert answer.status_code in (200, 201), (step, answer.status_code, answer.text)
        if step[0] in ("draft", "correct"):
            ids[step[1]] = answer.json()["id"]
    return ids


async def tenant(session, seed):
    await set_tenant_context(session, seed["org_a_id"])
    await session.execute(text("SELECT set_config('app.current_user_id', :actor, true)"), {"actor": str(seed["user_a_admin_id"])})
    return seed["org_a_id"]


async def readings(session, seed, prop, period=YEAR):
    """What each reader of countable cost items answers for one property: ``{reader: (ids or None, amount or None)}``."""
    org, prop_id, (start, end) = await tenant(session, seed), uuid.UUID(prop), period
    costs, runs = CostEntryRepository(session, org), SettlementRunRepository(session, org)

    def counted(rows):
        return ({row.id for row in rows}, sum((row.gross_amount for row in rows), D("0.00")))

    answers = {
        "list of active entries": counted([row for row in await costs.list_active() if row.property_id == prop_id]),
        "settlement input (Betriebskosten)": counted([row for row, _ in await runs.active_cost_entries_for_period(prop_id, start, end)]),
        "WEG statement candidates": counted([row for row, _ in await runs.weg_cost_entries(prop_id, start, end, [])]),
        "economic plan, prior year": counted([row for row, _ in await EconomicPlanRepository(session, org).prior_year_sources(prop_id, start, end)]),
        "DATEV export": counted(list((await DatevExportRepository(session, org).rows(prop_id, start, end))[1])),
        "report, totals of the year": (None, sum((row.amount for row in await costs.property_year_totals(prop_id, start, end)), D("0.00"))),
    }
    fragment = (await session.execute(text(
        "SELECT c.id, c.gross_amount FROM cost_entry c WHERE c.organization_id=:org AND c.property_id=:prop AND " + countable_sql("c")),
        {"org": org, "prop": prop_id})).all()
    answers["source options (the raw SQL fragment)"] = ({row.id for row in fragment}, sum((row.gross_amount for row in fragment), D("0.00")))
    # One service period per countable item.
    answers["deadlines (service periods)"] = (len(await FristenRepository(session, org).confirmed_cost_periods(prop_id)), None)
    return answers


def assert_readers(answers, counted_ids, amount, label):
    for reader, (ids, total) in answers.items():
        if reader == "deadlines (service periods)":
            assert ids == len(counted_ids), (label, reader, ids)
            continue
        if ids is not None:
            assert ids == counted_ids, (label, reader, ids)
        assert total == D(amount), (label, reader, total)


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ORDERS, ids=[order.name for order in ORDERS])
async def test_every_reader_counts_the_last_confirmed_item_of_a_chain(client_a_admin, app_rw_session, seed_data, order):
    prop = await new_property(client_a_admin)
    ids = await replay(client_a_admin, prop, order.steps)
    counted = {uuid.UUID(ids[order.counted])} if order.counted else set()
    assert_readers(await readings(app_rw_session, seed_data, prop), counted, order.amount, order.name)
    # The mapping from an item to the cost its earlier evidence belongs to ends at the item that counts, from every
    # confirmed item of the chain (a WEG statement charged the first one, the later one counts).
    current = await WegCostPaymentRepository(app_rw_session, seed_data["org_a_id"]).current_cost_of(uuid.UUID(prop))
    for step in order.steps:
        if step[0] == "confirm":
            assert current(uuid.UUID(ids[step[1]])) in counted, (order.name, step)
    # Every route that returns an item says which version of its chain counts, the same for the whole chain.
    singles = {item: (await client_a_admin.get(f"/api/cost-entries/{item}")).json()["counted_entry_id"] for item in ids.values()}
    listed = {row["id"]: row["counted_entry_id"] for row in (await client_a_admin.get("/api/cost-entries", params={"property_id": prop})).json()}
    assert listed == singles, order.name
    assert set(singles.values()) == ({str(next(iter(counted)))} if counted else {None}), (order.name, singles)


@pytest.mark.asyncio
async def test_several_chains_are_each_counted_once_in_every_reader(client_a_admin, app_rw_session, seed_data):
    prop = await new_property(client_a_admin)
    # (steps, the item that counts, its amount), worked out per chain: a plain confirmed item 100, an open correction
    # leaves 100, two confirmed corrections end at 150, a rejected one leaves 100, twice rejected leaves 100, a draft
    # counts nothing, a rejected and then confirmed correction counts 130: 100 + 100 + 150 + 100 + 100 + 0 + 130 = 680.
    chains = [(ORIGINAL, "a", "100.00"), (ONCE, "a", "100.00"), (TWO_CONFIRMED, "c", "150.00"), (REJECTED_ONCE, "a", "100.00"),
              (REJECTED_TWICE, "a", "100.00"), ((draft("a", "40.00"),), None, "0.00"), (AGAIN + (confirm("c"),), "c", "130.00")]
    counted = set()
    for steps, winner, _ in chains:
        ids = await replay(client_a_admin, prop, steps)
        if winner:
            counted.add(uuid.UUID(ids[winner]))
    assert sum(D(amount) for *_, amount in chains) == D("680.00") and len(counted) == 6
    assert_readers(await readings(app_rw_session, seed_data, prop), counted, "680.00", "several chains")


@pytest.mark.asyncio
async def test_a_correction_into_the_next_year_counts_in_its_own_year_only_once_confirmed(client_a_admin, app_rw_session, seed_data):
    """The year boundary: the rejected correction moved the cost to 2026; 2025 keeps the confirmed 100,00."""
    prop = await new_property(client_a_admin)
    ids = await replay(client_a_admin, prop, ORIGINAL)
    moved = {"gross_amount": "120.00", "invoice_date": "2026-01-15", "service_period_from": "2026-01-01", "service_period_to": "2026-12-31"}
    correction = await client_a_admin.post(f"/api/cost-entries/{ids['a']}/correction", json=moved)
    assert correction.status_code == 201, correction.text
    next_year = (date(2026, 1, 1), date(2026, 12, 31))
    for step_state, in_2025, in_2026 in (("open", "100.00", "0.00"), ("rejected", "100.00", "0.00"), ("confirmed", "0.00", "120.00")):
        if step_state == "rejected":
            assert (await client_a_admin.post(f"/api/cost-entries/{correction.json()['id']}/reject")).status_code == 200
        if step_state == "confirmed":
            again = await client_a_admin.post(f"/api/cost-entries/{correction.json()['id']}/correction", json=moved)
            assert again.status_code == 201, again.text
            assert (await client_a_admin.post(f"/api/cost-entries/{again.json()['id']}/confirm")).status_code == 200
        for period, amount in ((YEAR, in_2025), (next_year, in_2026)):
            answers = await readings(app_rw_session, seed_data, prop, period)
            for reader in ("settlement input (Betriebskosten)", "DATEV export", "report, totals of the year"):
                assert answers[reader][1] == D(amount), (step_state, period, reader, answers[reader])


async def insert_chain(session, seed, prop, items):
    """Rows straight into the table, for what the routes refuse (a credit note) and for many chains at once.

    ``items`` is ``[(gross, status)]`` in chain order; every item but the last points at the next one.
    """
    category = (await session.execute(text("SELECT id FROM cost_category WHERE code='GRUNDSTEUER' AND plan_version=1"))).scalar_one()
    ids = []
    for gross, status in items:
        ids.append(uuid.uuid4())
        await session.execute(text("""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,cost_category_plan_version,invoice_date,
            service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source,confirmed_at,confirmed_by)
            VALUES (:id,:org,:prop,:category,1,'2025-06-01','2025-01-01','2025-12-31',:gross,'UMLAGEFAEHIG',CAST(:status AS varchar),'MANUAL',
              CASE WHEN CAST(:status AS varchar)='confirmed' THEN now() END,
              CASE WHEN CAST(:status AS varchar)='confirmed' THEN CAST(:actor AS uuid) END)"""),
            {"id": ids[-1], "org": seed["org_a_id"], "prop": uuid.UUID(prop), "category": category, "gross": D(gross),
             "status": status, "actor": seed["user_a_admin_id"]})
    for before, after in zip(ids, ids[1:]):
        await session.execute(text("UPDATE cost_entry SET superseded_by_id=:after WHERE id=:before"), {"before": before, "after": after})
    return ids


@pytest.mark.asyncio
async def test_a_credit_note_keeps_its_sign_whichever_item_of_its_chain_counts(client_a_admin, migrator_session, app_rw_session, seed_data):
    """Negative costs (a credit note) cannot be entered through the routes; the rule does not look at the sign."""
    # Every property is created before the first row is inserted or read: a confirmed row inserted by the migrator and a read
    # of the app role each hold a lock of the financial inputs to the end of their transaction, and creating a property
    # waits for it.
    shapes = (("rejected", 0, "-100.00"), ("confirmed", 1, "-80.00"))
    properties = [await new_property(client_a_admin) for _ in shapes]
    cases = []
    for prop, (second, counted, amount) in zip(properties, shapes):
        cases.append((prop, await insert_chain(migrator_session, seed_data, prop, [("-100.00", "confirmed"), ("-80.00", second)]), counted, amount))
    await migrator_session.commit()
    for prop, ids, counted, amount in cases:
        assert_readers(await readings(app_rw_session, seed_data, prop), {ids[counted]}, amount, f"credit note, item {counted} counts")


@pytest.mark.asyncio
async def test_a_reader_stays_one_query_however_many_chains_there_are(client_a_admin, migrator_session, app_rw_session, seed_data):
    """Design rule 8: the count of SQL statements of every reader is the same for 3 chains and for 60 chains."""
    properties = {chains: await new_property(client_a_admin) for chains in (3, 60)}  # before any row or read, see the credit note test
    for chains in properties:
        for index in range(chains):
            shape = [("100.00", "confirmed"), ("80.00", "rejected")] if index % 2 else [("100.00", "confirmed"), ("120.00", "confirmed"), ("90.00", "needs_review")]
            await insert_chain(migrator_session, seed_data, properties[chains], shape)
    await migrator_session.commit()
    # The first call of a connection asks the database for the types of its parameters; that is not a reader's query.
    await readings(app_rw_session, seed_data, properties[3])
    statements, results = [], {}
    for chains, prop in properties.items():
        statements.clear()
        listener = lambda conn, cursor, statement, *rest: statements.append(statement)  # noqa: E731
        event.listen(app_rw_session.bind.sync_engine, "before_cursor_execute", listener)
        try:
            answers = await readings(app_rw_session, seed_data, prop)
        finally:
            event.remove(app_rw_session.bind.sync_engine, "before_cursor_execute", listener)
        results[chains] = len(statements)
        # Odd chains count 100 (the correction was rejected), even chains 120 (the last confirmed of two).
        expected = D(100) * (chains // 2) + D(120) * (chains - chains // 2)
        for reader, (ids, total) in answers.items():
            if reader == "deadlines (service periods)":
                assert ids == chains
            elif ids is not None:
                assert len(ids) == chains and total == expected, (chains, reader)
            else:
                assert total == expected, (chains, reader)
    assert results[3] == results[60], results


@pytest.mark.asyncio
async def test_a_rejected_correction_cannot_be_deleted_out_of_its_chain(client_a_admin, migrator_session, seed_data):
    """The pointer of the confirmed item is a foreign key: a rejected item at the end of a chain cannot go away."""
    prop = await new_property(client_a_admin)
    ids = await insert_chain(migrator_session, seed_data, prop, [("100.00", "confirmed"), ("80.00", "rejected")])
    with pytest.raises(IntegrityError):
        await migrator_session.execute(text("DELETE FROM cost_entry WHERE id=:id"), {"id": ids[1]})
    await migrator_session.rollback()
