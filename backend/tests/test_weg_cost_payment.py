"""The WEG Jahresabrechnung charges a cost in the year it was paid (#903, engine m4.15.0).

Evidence of a cost is an assigned outgoing bank line on a community account; a cost without one blocks
the calculation until the manager assigns a line or declares the payment on the draft. Expected amounts
are computed by hand: the seed charges Gartenpflege 4.000,00 and Verwalter 3.000,00, each paid on
03.06.2025 from the Girokonto, so a statement of 2025 starts at 7.000,00.

At the transition from the day-share rule every cost is charged exactly once over all statements: what a
finalized statement froze counts as charged (a position by days makes its chain keep the day share), and a
payment of a year that is already finalized and was not charged there is caught up by the next statement.
"""
from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import psycopg2
import pytest
from sqlalchemy import text

from tests.cost_evidence import pay_cost_sync
from tests.financial_coverage_helpers import attest_fixture, weg_values
from tests.test_reserve_ledger import pdf_text
from tests.test_m4_weg import SYNC_URL, _create_and_finalize_plan, m4_seed as m4_seed  # noqa: F401

GIRO_PAID = Decimal("7000.00")


def add_cost(seed, gross, *, invoice, start, end, number, paid=None):
    """An extra confirmed Gartenpflege cost of the seed property; `paid` = [(amount, day)] assigns bank lines."""
    key = uuid.uuid4()
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,
            cost_category_plan_version,invoice_date,service_period_from,service_period_to,gross_amount,document_number,
            owner_distribution_key,tenant_distribution_key,tenant_apportionable,status,source,confirmed_at,confirmed_by)
            SELECT %s,organization_id,property_id,cost_category_id,cost_category_plan_version,%s,%s,%s,%s,%s,
              'MEA','MEA','NICHT_UMLAGEFAEHIG','confirmed','MANUAL',now(),confirmed_by
            FROM cost_entry WHERE id=%s""", (str(key), invoice, start, end, Decimal(gross), number, seed["ce_garten"]))
        for amount, day in paid or ():
            pay_cost_sync(cursor, key, day, Decimal(amount))
    return str(key)


def add_bank_line(seed, account, day, amount, status="NEU"):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        key = uuid.uuid4()
        cursor.execute("""INSERT INTO bank_transaction(id,organization_id,bank_account_id,booking_date,value_date,amount,
            counterparty_name,purpose,import_hash,status) VALUES (%s,%s,%s,%s,%s,%s,'Lieferant','offen',%s,%s)""",
                       (str(key), str(seed["org_a_id"]), str(account), day, day, Decimal(amount), key.hex, status))
    return str(key)


async def draft(client, seed, plan_id=None, year=2025):
    plan_id = plan_id or await _create_and_finalize_plan(client, seed, plan_year=year)
    run = await client.post("/api/weg-settlements", json={"property_id": seed["property"], "economic_plan_id": plan_id,
                                                          "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})
    assert run.status_code == 201, run.text
    return run.json()["id"]


def freeze_as_older_engine(run_id):
    """Rewrite a finalized statement as an engine before m4.15.0 froze it: the positions keep no payment-year keys.

    The test database cannot finalize with an older engine; this is the same frozen statement with the shape
    those engines wrote (a position without a charge basis was charged by its service period).
    """
    keys = ("charge_basis", "paid_in_period", "declared_in_period", "caught_up", "reserve_deducted", "evidence_dates",
            "declared_date", "charged_before", "reserve_deducted_before", "evidence_lines")
    stripped = " - ".join(["p"] + [f"'{key}'" for key in keys])
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute(
            "UPDATE settlement_run SET engine_version='m4.14.0', snapshot_payload=jsonb_set(snapshot_payload, "
            "'{inputs,cost_positions}', (SELECT COALESCE(jsonb_agg(" + stripped + "), '[]'::jsonb) "
            "FROM jsonb_array_elements(snapshot_payload->'inputs'->'cost_positions') p)) WHERE id=%s", (run_id,))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


def freeze_without_lines(run_id):
    """Rewrite a finalized statement as the code before #1343 froze it (release v0.5.1, and engine m4.19.0 before the merge): its
    payment-year positions list no bank lines. The test database cannot finalize with that code; this is the shape it wrote."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute(
            "UPDATE settlement_run SET snapshot_payload=jsonb_set(snapshot_payload, '{inputs,cost_positions}', "
            "(SELECT COALESCE(jsonb_agg(p - 'evidence_lines'), '[]'::jsonb) "
            "FROM jsonb_array_elements(snapshot_payload->'inputs'->'cost_positions') p)) WHERE id=%s", (run_id,))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


async def compute(client, seed, run_id, declarations=(), action="compute"):
    values = {**weg_values(seed), "cost_payments": list(declarations)}
    await attest_fixture(client, "settlement", run_id, values)
    return await client.post(f"/api/weg-settlements/{run_id}/{action}", json=values)


def declaration(cost, day, account):
    return {"cost_entry_id": cost, "paid_on": day, "bank_account_id": account}


async def read_as_app(session, seed):
    for name, value in (("app.current_org_id", seed["org_a_id"]), ("app.current_user_id", seed["user_a_admin_id"])):
        await session.execute(text("SELECT set_config(:name, :value, true)"), {"name": name, "value": str(value)})


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_costs_paid_in_the_year_are_charged_as_before(client_a_admin, m4_seed):
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed))
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID
    notes = {row["cost_category_code"]: row["note"] for row in response.json()["lines"] if row["line_type"] == "COST"}
    assert notes["GARTENPFLEGE"] == "gezahlt am 03.06.2025"


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["compute", "finalize"])
async def test_a_cost_without_a_payment_record_refuses_compute_and_finalize(client_a_admin, m4_seed, action):
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-1")
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed), action=action)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "financial_inputs_incomplete"
    assert [(b["code"], b["cost_entry_id"], b["remainder"]) for b in detail["blockers"]] == [
        ("cost_payment_missing", cost, "1200.00")]
    assert "Rechnung RE-HM-1 vom 10.12.2025 über 1.200,00 €" in detail["message"]
    assert "ordnen Sie einen ausgehenden Bankumsatz zu" in detail["message"] and "nicht gezahlt" in detail["message"]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_cost_invoiced_after_the_year_end_without_payment_is_no_blocker(client_a_admin, m4_seed):
    add_cost(m4_seed, "1200.00", invoice="2026-01-10", start="2026-01-10", end="2026-01-10", number="RE-2026")
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed))
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_an_outgoing_bank_line_of_the_year_that_is_still_new_refuses_the_calculation(client_a_admin, m4_seed):
    line = add_bank_line(m4_seed, m4_seed["bank_giro"], date(2025, 3, 5), "-80.00")
    run_id = await draft(client_a_admin, m4_seed)
    response = await compute(client_a_admin, m4_seed, run_id)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert [b["code"] for b in detail["blockers"]] == ["bank_transaction_unassigned"]
    assert "ausgehende Bankumsatz vom 05.03.2025 über 80,00 €" in detail["message"] and "„Neu“" in detail["message"]
    # Ignoring the line resolves it; an incoming line and a line of another year never block.
    add_bank_line(m4_seed, m4_seed["bank_giro"], date(2025, 3, 6), "80.00")
    add_bank_line(m4_seed, m4_seed["bank_giro"], date(2024, 3, 5), "-80.00")
    assert (await client_a_admin.post(f"/api/bank-transactions/{line}/ignore")).status_code == 200
    assert (await compute(client_a_admin, m4_seed, run_id)).status_code == 200


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("day,account_key,charged", [
    ("2025-12-20", "bank_giro", "1200.00"),       # inside the year: evidence of that date
    ("2025-12-31", "bank_ruecklage", "1200.00"),  # the reserve account counts as community money
    ("2026-01-15", "bank_giro", "0.00"),          # after the year: charges nothing this year
    (None, None, "0.00"),                         # „im Jahr nicht gezahlt“
])
async def test_a_declaration_resolves_the_blocker(client_a_admin, m4_seed, day, account_key, charged):
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-2")
    account = m4_seed[account_key] if account_key else None
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed),
                             [declaration(cost, day, account)])
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID + Decimal(charged)
    notes = [row["note"] for row in response.json()["lines"] if row["cost_category_code"] == "GARTENPFLEGE"
             and row["line_type"] == "COST" and row["total_amount"] == "1200.00"]
    # One line per owner of the unit that carries it: both owners of the seed bear a share.
    assert set(notes) == ({"laut Erklärung gezahlt am " + date.fromisoformat(day).strftime("%d.%m.%Y")}
                          if Decimal(charged) else set())


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_declaration_names_a_cost_that_is_open_and_a_community_account(client_a_admin, m4_seed):
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-3")
    run_id = await draft(client_a_admin, m4_seed)
    paid = await compute(client_a_admin, m4_seed, run_id, [declaration(m4_seed["ce_garten"], "2025-12-20", m4_seed["bank_giro"])])
    assert paid.status_code == 422 and paid.json()["detail"]["code"] == "weg_cost_payment_not_declarable"
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        kaution = uuid.uuid4()
        cursor.execute("INSERT INTO bank_account(id,organization_id,property_id,account_type,label) VALUES (%s,%s,%s,'KAUTION','Kaution')",
                       (str(kaution), str(m4_seed["org_a_id"]), m4_seed["property"]))
    foreign = await compute(client_a_admin, m4_seed, run_id, [declaration(cost, "2025-12-20", str(kaution))])
    assert foreign.status_code == 422 and foreign.json()["detail"]["code"] == "weg_cost_payment_account"
    both = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json={
        **weg_values(m4_seed), "cost_payments": [declaration(cost, "2025-12-20", m4_seed["bank_giro"]),
                                                declaration(cost, None, None)]})
    assert both.status_code == 422 and both.json()["detail"]["code"] == "weg_cost_payment_duplicate"
    half = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json={
        **weg_values(m4_seed), "cost_payments": [{"cost_entry_id": cost, "paid_on": "2025-12-20"}]})
    assert half.status_code == 422


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_part_payment_charges_the_paid_part_and_the_rest_needs_a_declaration(client_a_admin, m4_seed):
    # Hausmeister 1.200,00 invoiced 10.12.2025: 500,00 paid 20.12.2025, 700,00 not yet.
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-4",
                    paid=[("500.00", date(2025, 12, 20))])
    run_id = await draft(client_a_admin, m4_seed)
    refused = await compute(client_a_admin, m4_seed, run_id)
    assert [(b["cost_entry_id"], b["remainder"]) for b in refused.json()["detail"]["blockers"]] == [(cost, "700.00")]
    response = await compute(client_a_admin, m4_seed, run_id, [declaration(cost, None, None)])
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID + Decimal("500.00")
    note = next(row["note"] for row in response.json()["lines"]
                if row["line_type"] == "COST" and row["total_amount"] == "500.00")
    assert note == "gezahlt am 20.12.2025 (Zahlung 500,00 € von 1.200,00 €)"


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_evidence_of_a_corrected_cost_follows_its_correction_chain(client_a_admin, m4_seed):
    original = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10",
                        number="RE-HM-5", paid=[("500.00", date(2025, 12, 20))])
    created = await client_a_admin.post(f"/api/cost-entries/{original}/correction", json={"document_number": "RE-HM-5-K"})
    assert created.status_code == 201, created.text
    corrected = created.json()["id"]
    assert (await client_a_admin.post(f"/api/cost-entries/{corrected}/confirm")).status_code == 200
    refused = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed))
    # The 500,00 line stays assigned to the original and covers the correction: 700,00 are left open.
    assert [(b["cost_entry_id"], b["remainder"]) for b in refused.json()["detail"]["blockers"]] == [(corrected, "700.00")]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_finalized_statement_is_frozen_and_a_draft_follows_the_new_evidence(client_a_admin, m4_seed):
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-6")
    run_id = await draft(client_a_admin, m4_seed)
    first = await compute(client_a_admin, m4_seed, run_id, [declaration(cost, None, None)])
    assert Decimal(first.json()["total_cost"]) == GIRO_PAID
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, cost, date(2025, 12, 22), Decimal("1200.00"))
    # The draft is recomputed from the new line; the declaration of a now evidenced cost is refused.
    stale = await compute(client_a_admin, m4_seed, run_id, [declaration(cost, None, None)])
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "weg_cost_payment_not_declarable"
    second = await compute(client_a_admin, m4_seed, run_id)
    assert Decimal(second.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    finalized = await compute(client_a_admin, m4_seed, run_id, action="finalize")
    assert finalized.status_code == 200, finalized.text
    digest, pdf = finalized.json()["snapshot_sha256"], await client_a_admin.get(f"/api/weg-settlements/{run_id}/pdf")
    assert pdf.status_code == 200 and finalized.json()["engine_version"] == "m4.19.0"
    assert "gezahlt am 22.12.2025" in pdf_text(pdf.content)
    # A later bank line changes neither the frozen figures nor the rendered statement.
    add_bank_line(m4_seed, m4_seed["bank_giro"], date(2025, 4, 1), "-10.00")
    again = await client_a_admin.get(f"/api/weg-settlements/{run_id}")
    assert again.json()["snapshot_sha256"] == digest and Decimal(again.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    assert pdf_text((await client_a_admin.get(f"/api/weg-settlements/{run_id}/pdf")).content) == pdf_text(pdf.content)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_finalized_statements_freeze_the_charge_and_the_chain_reads_it(client_a_admin, m4_seed, app_rw_session):
    from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository

    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-7",
                    paid=[("500.00", date(2025, 12, 20))])
    run_id = await draft(client_a_admin, m4_seed)
    finalized = await compute(client_a_admin, m4_seed, run_id, [declaration(cost, "2025-12-30", m4_seed["bank_giro"])],
                              action="finalize")
    assert finalized.status_code == 200, finalized.text
    assert Decimal(finalized.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    await read_as_app(app_rw_session, m4_seed)
    repo = WegCostPaymentRepository(app_rw_session, m4_seed["org_a_id"])
    current = await repo.current_cost_of(uuid.UUID(m4_seed["property"]))
    # 2026 sees what 2025 charged: 500,00 evidence and 700,00 declared, 1.200,00 together and no legacy rule; the sums stay as
    # before (they are the reading of a chain that also holds a statement without a list), and 2025 lists its line (#1343).
    frozen = await repo.frozen_charges(uuid.UUID(m4_seed["property"]), None, date(2026, 1, 1), date(2026, 12, 31), current)
    charge = frozen.of(uuid.UUID(cost))
    line = uuid.UUID(position_of(run_id, cost)["evidence_lines"][0]["bank_transaction_id"])
    assert (charge.legacy, charge.charged, charge.declared, charge.reserve_deducted, charge.earlier_evidence, charge.lines) == (
        False, Decimal("1200.00"), Decimal("700.00"), Decimal("0.00"), Decimal("500.00"), ((line, Decimal("500.00")),))
    assert frozen.earlier_periods == ((date(2025, 1, 1), date(2025, 12, 31)),)
    # A statement of the same period is not "before" it.
    assert uuid.UUID(cost) not in (await repo.frozen_charges(
        uuid.UUID(m4_seed["property"]), None, date(2025, 6, 1), date(2026, 5, 31), current)).by_cost


@pytest.mark.asyncio
async def test_community_accounts_are_the_giro_and_reserve_accounts_of_the_scope_never_a_deposit_account(
        client_a_admin, m4_seed, app_rw_session):
    from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository

    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("INSERT INTO bank_account(id,organization_id,property_id,account_type,label) VALUES (%s,%s,%s,'KAUTION','Kaution')",
                       (str(uuid.uuid4()), str(m4_seed["org_a_id"]), m4_seed["property"]))
    await read_as_app(app_rw_session, m4_seed)
    accounts = await WegCostPaymentRepository(app_rw_session, m4_seed["org_a_id"]).community_accounts(
        uuid.UUID(m4_seed["property"]), None)
    assert accounts == {uuid.UUID(m4_seed["bank_giro"]): "LAUFEND", uuid.UUID(m4_seed["bank_ruecklage"]): "RUECKLAGE"}
    # An account bound to another accounting scope is not the run's.
    assert await WegCostPaymentRepository(app_rw_session, m4_seed["org_a_id"]).community_accounts(
        uuid.UUID(m4_seed["property"]), uuid.uuid4()) == {}


# ---------------------------------------------------------------------------------------------------------------
# The transition from the day-share rule: every cost is charged exactly once over all statements (#903)
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("older_engine", [True, False])
async def test_a_cost_paid_in_a_finalized_year_that_did_not_charge_it_is_charged_by_the_next_statement(
        client_a_admin, m4_seed, older_engine):
    """Insurance 1.200,00 for calendar 2025, paid 15.12.2024, left out of the finalized statement of 2024.

    By hand: the seed's 7.000,00 paid in 2025 plus the 1.200,00 nobody charged = 8.200,00, not 7.000,00.
    """
    run_2024 = await draft(client_a_admin, m4_seed, year=2024)
    finalized = await compute(client_a_admin, m4_seed, run_2024, action="finalize")
    assert finalized.status_code == 200, finalized.text
    assert Decimal(finalized.json()["total_cost"]) == Decimal("0.00")
    add_cost(m4_seed, "1200.00", invoice="2024-12-01", start="2025-01-01", end="2025-12-31", number="RE-VERS-2025",
             paid=[("1200.00", date(2024, 12, 15))])
    if older_engine:
        freeze_as_older_engine(run_2024)  # an engine before m4.15.0 left it out: its service period lies in 2025
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed, year=2025))
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    notes = {row["note"] for row in response.json()["lines"] if row["line_type"] == "COST" and row["total_amount"] == "1200.00"}
    assert notes == {"gezahlt am 15.12.2024"}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_cost_chain_that_a_finalized_statement_charged_by_days_keeps_the_day_share_in_every_later_computation(
        client_a_admin, m4_seed):
    """Insurance 3.650,00 for 01.07.2024-30.06.2025, paid 15.07.2024, charged by days in 2024.

    By hand at 10,00 € a day: 184 days in 2024 = 1.840,00 €, 181 days in 2025 = 1.810,00 €, 3.650,00 € in total. The
    2025 statement is finalized by this engine with the day-share position; correcting 2024 afterwards must not
    charge the whole 3.650,00 € again (3.650,00 + 1.810,00 = 5.460,00 for a cost of 3.650,00).
    """
    add_cost(m4_seed, "3650.00", invoice="2024-07-01", start="2024-07-01", end="2025-06-30", number="RE-VERS-2024",
             paid=[("3650.00", date(2024, 7, 15))])
    run_2024 = await draft(client_a_admin, m4_seed, year=2024)
    assert (await compute(client_a_admin, m4_seed, run_2024, action="finalize")).status_code == 200
    freeze_as_older_engine(run_2024)  # 1.840,00 by days in the engine that finalized it
    run_2025 = await draft(client_a_admin, m4_seed, year=2025)
    second = await compute(client_a_admin, m4_seed, run_2025)
    assert second.status_code == 200, second.text
    assert Decimal(second.json()["total_cost"]) == GIRO_PAID + Decimal("1810.00")
    assert (await compute(client_a_admin, m4_seed, run_2025, action="finalize")).status_code == 200
    correction = await client_a_admin.post(f"/api/settlements/{run_2024}/correction")
    assert correction.status_code == 201, correction.text
    redone = await compute(client_a_admin, m4_seed, correction.json()["id"])
    assert redone.status_code == 200, redone.text
    assert Decimal(redone.json()["total_cost"]) == Decimal("1840.00")


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["compute", "finalize"])
async def test_a_payment_declared_before_the_statement_year_is_refused(client_a_admin, m4_seed, action):
    cost = add_cost(m4_seed, "1200.00", invoice="2025-12-10", start="2025-12-10", end="2025-12-10", number="RE-HM-8")
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed),
                             [declaration(cost, "2024-06-30", m4_seed["bank_giro"])], action=action)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["cost_entry_id"]) == ("weg_cost_payment_before_period", cost)
    assert "30.06.2024 liegt vor dem 01.01.2025" in detail["message"]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_cost_covered_above_its_amount_is_refused_by_the_cap_never_with_a_negative_amount(client_a_admin, m4_seed):
    """480,00 declared as paid on 30.12.2024 in the finalized 2024 statement; the real bank line of 08.01.2025 comes later."""
    cost = add_cost(m4_seed, "480.00", invoice="2024-12-28", start="2024-12-28", end="2024-12-28", number="RE-GARTEN-2024")
    run_2024 = await draft(client_a_admin, m4_seed, year=2024)
    finalized = await compute(client_a_admin, m4_seed, run_2024, [declaration(cost, "2024-12-30", m4_seed["bank_giro"])],
                              action="finalize")
    assert finalized.status_code == 200, finalized.text
    assert Decimal(finalized.json()["total_cost"]) == Decimal("480.00")
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, cost, date(2025, 1, 8), Decimal("480.00"))
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed, year=2025))
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "weg_cost_payment_exceeds_cost"
    assert (detail["gross_amount"], detail["charged"], detail["charged_before"]) == ("480.00", "480.00", "480.00")
    assert "über 480,00 € soll in diesem Abrechnungszeitraum mit 480,00 € umgelegt werden" in detail["message"]
    assert "bereits 480,00 € davon umgelegt" in detail["message"] and "-" not in detail["message"]


# While a correction of the earlier year is a draft, that year still stands: the cap reads the statement that stands,
# never the pointer a correction sets when it is created (#1067, #1069).
def frozen_state(run_id):
    """What a finalized statement froze: its digest, its payload and its total, read from the database."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_sha256, snapshot_payload::text, total_cost FROM settlement_run WHERE id=%s", (run_id,))
        return cursor.fetchone()


async def prepare_2025(client, seed, setup, declarations_for):
    """2024 finalized (empty), the case's costs, and 2025 finalized with the case's declarations; returns (run, setup result)."""
    run_2024 = await draft(client, seed, year=2024)
    assert (await compute(client, seed, run_2024, action="finalize")).status_code == 200
    cost = setup(seed)
    run_2025 = await draft(client, seed, year=2025)
    finalized = await compute(client, seed, run_2025, declarations_for(cost), action="finalize")
    assert finalized.status_code == 200, finalized.text
    return run_2025, cost, finalized.json()


async def correct_2025(client, seed, run_2025, state, declarations=()):
    """No correction, or one left as a draft, or one recomputed with the same declarations and finalized."""
    if state == "none":
        return None
    created = await client.post(f"/api/settlements/{run_2025}/correction")
    assert created.status_code == 201, created.text
    if state == "finalized":
        done = await compute(client, seed, created.json()["id"], declarations, action="finalize")
        assert done.status_code == 200, done.text
    return created.json()["id"]


def garten_480(seed):
    return add_cost(seed, "480.00", invoice="2025-12-28", start="2025-12-28", end="2025-12-28", number="RE-GARTEN-2025")


def insurance_two_years(seed):
    """Insurance 1.200,00 for calendar 2025, 600,00 paid 15.12.2024 (2024 was finalized without it)."""
    return add_cost(seed, "1200.00", invoice="2024-12-01", start="2025-01-01", end="2025-12-31", number="RE-VERS-2025",
                    paid=[("600.00", date(2024, 12, 15))])


def credit_note(seed):
    return add_cost(seed, "-120.00", invoice="2025-12-15", start="2025-12-15", end="2025-12-15", number="GS-2025-1")


def paid_2026(amount):
    def pay(seed, cost):
        with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
            pay_cost_sync(cursor, cost, date(2026, 1, 8), Decimal(amount))
    return pay


def declared_in_2025(seed):
    return lambda cost: [declaration(cost, "2025-12-30", seed["bank_giro"])]


def declared_unpaid(seed):
    return lambda cost: [declaration(cost, None, None)]


def credit_declared(seed):
    return lambda cost: [declaration(cost, "2025-12-20", seed["bank_giro"])]


# name -> (cost, declarations in 2025, what is paid in 2026, 2025's total, what 2026 answers). By hand, for the seed's 7.000,00 of
# 2025: the Gartenpflege of 480,00 declared as paid on 30.12.2025 makes 7.480,00, and a real bank line of 08.01.2026 over 480,00
# would charge it again: refused. The insurance charged 600,00 by 2025 (the payment of 15.12.2024 that 2024 left out) has 600,00
# left for the line of 08.01.2026: 600,00, not 1.200,00. A cost declared as paid in 2025 without a bank line is charged by 2025 and
# nothing remains for 2026 (0,00). A cost declared "im Jahr nicht gezahlt" is still an unknown payment in 2026. A credit note of
# -120,00 declared in 2025 makes 6.880,00 and is not credited again in 2026 (0,00).
CASES = {
    "declared-in-2025-and-paid-in-2026": (garten_480, declared_in_2025, paid_2026("480.00"), "7480.00",
                                          ("refused", "weg_cost_payment_exceeds_cost")),
    "paid-over-two-years": (insurance_two_years, declared_unpaid, paid_2026("600.00"), "7600.00", ("total", "600.00")),
    "declared-without-a-bank-line": (garten_480, declared_in_2025, None, "7480.00", ("total", "0.00")),
    "declared-as-not-paid": (garten_480, declared_unpaid, None, "7000.00", ("refused", "financial_inputs_incomplete")),
    "credit-note": (credit_note, credit_declared, None, "6880.00", ("total", "0.00")),
}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["none", "draft", "finalized"])
@pytest.mark.parametrize("case", sorted(CASES))
async def test_the_next_year_reads_what_the_standing_year_charged_with_or_without_a_correction_of_it(
        client_a_admin, m4_seed, case, state):
    """The same answer without a correction, with one left as a draft and with one finalized that charges the same."""
    make_cost, declarations_for, later_payment, total_2025, (outcome, expected) = CASES[case]
    run_2025, cost, finalized = await prepare_2025(client_a_admin, m4_seed, make_cost, declarations_for(m4_seed))
    assert Decimal(finalized["total_cost"]) == Decimal(total_2025)
    await correct_2025(client_a_admin, m4_seed, run_2025, state, declarations_for(m4_seed)(cost))
    if later_payment:
        later_payment(m4_seed, cost)
    before = frozen_state(run_2025)
    run_2026 = await draft(client_a_admin, m4_seed, year=2026)
    for action in ("compute", "finalize"):
        response = await compute(client_a_admin, m4_seed, run_2026, action=action)
        if state == "draft" and action == "finalize":
            # Finalizing waits for the correction draft of the year before (#1117), before any cost is read; calculating,
            # which reads the same standing year, is the answer that is compared.
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "weg_previous_year_correction_draft"
            continue
        if outcome == "total":
            assert response.status_code == 200, response.text
            assert Decimal(response.json()["total_cost"]) == Decimal(expected)
        else:
            assert response.status_code == 422, response.text
            assert response.json()["detail"]["code"] == expected
        answered = response
    if case == "declared-in-2025-and-paid-in-2026":
        detail = answered.json()["detail"]
        assert (detail["gross_amount"], detail["charged"], detail["charged_before"]) == ("480.00", "480.00", "480.00")
    if case == "declared-as-not-paid":
        assert [(b["code"], b["cost_entry_id"], b["remainder"]) for b in answered.json()["detail"]["blockers"]] == [
            ("cost_payment_missing", cost, "480.00")]
    assert frozen_state(run_2025) == before  # a statement that is frozen stays as it was, whatever 2026 read


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_next_year_follows_a_finalized_correction_that_charges_the_cost_differently(client_a_admin, m4_seed):
    """480,00 declared as paid on 30.12.2025 in the original 2025, the real bank line of 08.01.2026 assigned afterwards.

    The original 2025 charged 7.000,00 + 480,00 = 7.480,00; calculating 2026 on it is refused (the cost is charged once). The
    correction of 2025 is finalized after the line exists: the cost is evidenced paid in 2026, so 2025 corrected charges the seed's
    7.000,00 only, and 2026 charges the 480,00: 0,00 + 480,00 on the corrected year, not a refusal.
    """
    run_2025, cost, original = await prepare_2025(client_a_admin, m4_seed, garten_480, declared_in_2025(m4_seed))
    assert Decimal(original["total_cost"]) == Decimal("7480.00")
    paid_2026("480.00")(m4_seed, cost)
    run_2026 = await draft(client_a_admin, m4_seed, year=2026)
    refused = await compute(client_a_admin, m4_seed, run_2026)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "weg_cost_payment_exceeds_cost"
    before = frozen_state(run_2025)
    created = await client_a_admin.post(f"/api/settlements/{run_2025}/correction")
    assert created.status_code == 201, created.text
    corrected = await compute(client_a_admin, m4_seed, created.json()["id"], action="finalize")
    assert corrected.status_code == 200, corrected.text
    assert Decimal(corrected.json()["total_cost"]) == GIRO_PAID
    response = await compute(client_a_admin, m4_seed, run_2026)
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == Decimal("480.00")
    assert frozen_state(run_2025) == before


# The folds of finalized statements: what is charged, what makes a chain legacy, what a closed year left over.
def _fold(statements, start=date(2025, 1, 1)):
    from app.repositories.weg_cost_payment_repo import fold_statements

    return fold_statements(statements, lambda cost: cost, start)


def _evidence(day, amount, line=None):
    from app.repositories.weg_cost_payment_repo import BankEvidence

    return BankEvidence(COST, day, Decimal(amount), uuid.UUID(int=9), line or uuid.uuid4())


COST = uuid.UUID(int=7)
YEAR_2023, YEAR_2024 = (date(2023, 1, 1), date(2023, 12, 31)), (date(2024, 1, 1), date(2024, 12, 31))
YEAR_2025 = (date(2025, 1, 1), date(2025, 12, 31))


def _paid_position(paid, *, declared="0.00", caught_up="0.00", deducted="0.00"):
    return {"cost_entry_id": str(COST), "charge_basis": "PAYMENT_YEAR", "paid_in_period": paid, "declared_in_period": declared,
            "caught_up": caught_up, "reserve_deducted": deducted}


@pytest.mark.no_db
@pytest.mark.parametrize("position", [
    {"cost_entry_id": str(COST), "category_code": "GEBAEUDEVERSICHERUNG"},  # a statement of an engine before m4.15.0
    {"cost_entry_id": str(COST), "category_code": "GEBAEUDEVERSICHERUNG", "service_period": {"from": "2025-01-01", "to": "2025-06-30"}},
])
def test_a_position_charged_by_days_in_any_finalized_statement_makes_its_chain_legacy(position):
    # The day-share position of 2025 is frozen by m4.15.0 itself, as the legacy chain of a statement of 2024.
    assert _fold([(*YEAR_2024, [position])]).of(COST).legacy
    assert _fold([(date(2025, 1, 1), date(2025, 12, 31), [position])], start=date(2024, 1, 1)).of(COST).legacy


@pytest.mark.no_db
def test_payment_year_positions_add_up_and_a_chain_without_a_position_is_unknown_to_the_fold():
    charges = _fold([(*YEAR_2023, [_paid_position("500.00")]),
                     (*YEAR_2024, [_paid_position("700.00", declared="200.00", caught_up="100.00", deducted="50.00")])])
    charge = charges.of(COST)
    assert (charge.legacy, charge.charged, charge.declared, charge.reserve_deducted) == (
        False, Decimal("1300.00"), Decimal("200.00"), Decimal("50.00"))
    # Evidence charged before the run: 500,00 + (700,00 + 100,00 - 200,00 declared).
    assert charge.earlier_evidence == Decimal("1100.00")
    assert charges.of(uuid.UUID(int=8)) == type(charge)() and charges.earlier_periods == (YEAR_2023, YEAR_2024)


@pytest.mark.no_db
def test_a_statement_after_the_run_counts_for_the_cap_but_not_for_the_evidence_of_closed_years():
    charges = _fold([(date(2026, 1, 1), date(2026, 12, 31), [_paid_position("700.00")])])
    charge = charges.of(COST)
    assert (charge.charged, charge.earlier_evidence, charges.earlier_periods) == (Decimal("700.00"), Decimal("0.00"), ())


@pytest.mark.no_db
@pytest.mark.parametrize("statements,lines,expected", [
    # 2024 finalized without the cost, paid 15.12.2024: nobody charged it, the next statement does.
    ([(*YEAR_2024, [])], [("2024-12-15", "1200.00")], ("1200.00", ["2024-12-15"])),
    # 2024 charged it: nothing is left.
    ([(*YEAR_2024, [_paid_position("1200.00")])], [("2024-12-15", "1200.00")], ("0.00", [])),
    # 2024 charged 500,00 of 500,00 + 700,00: the later line is the one left, oldest lines first.
    ([(*YEAR_2024, [_paid_position("500.00")])], [("2024-12-20", "500.00"), ("2024-12-28", "700.00")], ("700.00", ["2024-12-28"])),
    # 2024 charged 1.200,00 of which 700,00 on a declaration: only 500,00 was evidence, so the line of 500,00 counts as charged.
    ([(*YEAR_2024, [_paid_position("1200.00", declared="700.00")])], [("2024-12-20", "500.00")], ("0.00", [])),
    # A line of a year that no finalized statement closed is charged by the statement of that year, not caught up.
    ([(*YEAR_2024, [])], [("2023-12-15", "1200.00")], ("0.00", [])),
    # A line inside the run's own period is not caught up either.
    ([(*YEAR_2024, [])], [("2025-02-01", "1200.00")], ("0.00", [])),
    # Two closed years, the older one charged and the younger one not.
    ([(*YEAR_2023, [_paid_position("300.00")]), (*YEAR_2024, [])], [("2023-05-01", "300.00"), ("2024-05-01", "400.00")],
     ("400.00", ["2024-05-01"])),
])
def test_a_payment_of_a_closed_year_that_its_statement_did_not_charge_is_caught_up_once(statements, lines, expected):
    charges = _fold(statements)
    _, amount, dates, _ = charges.evidence(COST, [_evidence(date.fromisoformat(day), value) for day, value in lines], *YEAR_2025)
    assert (amount, [day.isoformat() for day in dates if day < YEAR_2025[0]]) == (Decimal(expected[0]), expected[1])


# ---------------------------------------------------------------------------------------------------------------
# A statement keeps what it caught up: the years before it stay correctable, and the cost is charged once (#1039)
# ---------------------------------------------------------------------------------------------------------------
# A later standing statement holds the lines it caught up (`caught_up`). A run before it takes of the cost's lines only what
# the other standing statements do not hold, so that the statements in force charge each line once, in any order of corrections.
LATE_LINE = _evidence(date(2023, 12, 28), "1200.00")  # the cost of 1.200,00 €, its one bank line, dated in 2023
KEPT_LINE = date(2023, 12, 28).isoformat()


def _taken(charges, lines, year):
    """What a run of `year` charges of the lines: (paid in its period, caught up, the dates of both)."""
    paid, caught_up, dates, _ = charges.evidence(COST, lines, *year)
    return paid, caught_up, [day.isoformat() for day in dates]


@pytest.mark.no_db
def test_a_run_takes_nothing_of_a_line_that_a_later_statement_caught_up():
    """2025 caught up the 1.200,00 € of 28.12.2023 that 2023 and 2024 left out: the correction of 2024 charges 0,00 €.

    By hand: the cap of the run reads 0,00 + the 1.200,00 € of 2025 = the cost of 1.200,00 €, once.
    """
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=YEAR_2024[0])
    assert _taken(charges, [LATE_LINE], YEAR_2024) == (Decimal("0.00"), Decimal("0.00"), [])
    assert charges.of(COST).charged == Decimal("1200.00")  # the cap counts what 2025 charges, as for every standing statement


@pytest.mark.no_db
def test_the_year_of_the_line_takes_nothing_of_it_either_while_the_later_statement_holds_it():
    charges = _fold([(*YEAR_2024, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=YEAR_2023[0])
    assert _taken(charges, [LATE_LINE], YEAR_2023) == (Decimal("0.00"), Decimal("0.00"), [])


@pytest.mark.no_db
@pytest.mark.parametrize("later", [
    [],                                                  # unknown: 2025 froze no position for the cost
    [_paid_position("0.00")],                            # 2025 froze a position of 0,00: it holds no line
    [_paid_position("300.00")],                          # 2025 paid 300,00 in its own period: that is another line
    [_paid_position("400.00", declared="400.00")],       # a declared payment is no bank line: it holds none
])
def test_a_run_takes_the_line_when_no_later_statement_caught_it_up(later):
    """Unknown is not zero in the fold, but a later statement that caught nothing up holds nothing: the run takes 1.200,00 €."""
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, later)], start=YEAR_2024[0])
    assert _taken(charges, [LATE_LINE], YEAR_2024) == (Decimal("0.00"), Decimal("1200.00"), [KEPT_LINE])


@pytest.mark.no_db
def test_a_run_keeps_the_line_that_its_own_statement_charged_whatever_a_later_statement_caught_up_of_another_line():
    """P = 100,00 (28.12.2023) was charged by 2023 itself; Q = 50,00 (04.03.2024) was assigned after 2024 and 2025 caught it up.

    By hand: the correction of 2023 charges P again, 100,00 € (not 50,00 €: the 50,00 € of 2025 are the line of 2024); the
    correction of 2024 finds P charged by 2023 and Q held by 2025: 0,00 €; the corrected 2025 takes Q, 50,00 €: 100,00 + 0,00 + 50,00.
    """
    p, q = _evidence(date(2023, 12, 28), "100.00"), _evidence(date(2024, 3, 4), "50.00")
    held = _paid_position("0.00", caught_up="50.00")
    assert _taken(_fold([(*YEAR_2024, []), (*YEAR_2025, [held])], start=YEAR_2023[0]), [p, q], YEAR_2023) == (
        Decimal("100.00"), Decimal("0.00"), [KEPT_LINE])
    assert _taken(_fold([(*YEAR_2023, [_paid_position("100.00")]), (*YEAR_2025, [held])], start=YEAR_2024[0]), [p, q], YEAR_2024) == (
        Decimal("0.00"), Decimal("0.00"), [])
    assert _taken(_fold([(*YEAR_2023, [_paid_position("100.00")]), (*YEAR_2024, [])], start=YEAR_2025[0]), [p, q], YEAR_2025) == (
        Decimal("0.00"), Decimal("50.00"), ["2024-03-04"])


@pytest.mark.no_db
def test_lines_of_two_closed_years_that_a_later_statement_caught_up_are_taken_by_none_of_the_years_before_it():
    """700,00 (28.12.2023) and 500,00 (04.03.2024), both assigned after 2023 and 2024 were finalized; 2025 caught up 1.200,00."""
    lines = [_evidence(date(2023, 12, 28), "700.00"), _evidence(date(2024, 3, 4), "500.00")]
    held = _paid_position("0.00", caught_up="1200.00")
    nothing = (Decimal("0.00"), Decimal("0.00"), [])
    assert _taken(_fold([(*YEAR_2023, []), (*YEAR_2025, [held])], start=YEAR_2024[0]), lines, YEAR_2024) == nothing
    assert _taken(_fold([(*YEAR_2024, []), (*YEAR_2025, [held])], start=YEAR_2023[0]), lines, YEAR_2023) == nothing
    # Corrected, 2025 catches both up again: nothing before it charged them.
    assert _taken(_fold([(*YEAR_2023, []), (*YEAR_2024, [])], start=YEAR_2025[0]), lines, YEAR_2025) == (
        Decimal("0.00"), Decimal("1200.00"), [KEPT_LINE, "2024-03-04"])


@pytest.mark.no_db
def test_a_statement_that_charged_the_lines_before_the_later_year_leaves_nothing_for_it():
    """The corrected 2024 charged 700,00 caught up and 500,00 paid: the corrected 2025 finds the 1.200,00 € charged."""
    lines = [_evidence(date(2023, 12, 28), "700.00"), _evidence(date(2024, 3, 4), "500.00")]
    charges = _fold([(*YEAR_2023, []), (*YEAR_2024, [_paid_position("500.00", caught_up="700.00")])], start=YEAR_2025[0])
    assert _taken(charges, lines, YEAR_2025) == (Decimal("0.00"), Decimal("0.00"), [])


@pytest.mark.no_db
def test_a_line_assigned_after_the_later_statement_was_finalized_is_taken_by_the_run_beside_the_held_one():
    """Cost 2.000,00 €: 1.200,00 € (28.12.2023) was caught up by 2025, 300,00 € (30.12.2023) was assigned after 2025.

    By hand: the correction of 2024 takes the 300,00 € that no standing statement charges, not the 1.200,00 € of 2025.
    """
    lines = [_evidence(date(2023, 12, 28), "1200.00"), _evidence(date(2023, 12, 30), "300.00")]
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=YEAR_2024[0])
    paid, caught_up, _ = _taken(charges, lines, YEAR_2024)
    assert (paid, caught_up) == (Decimal("0.00"), Decimal("300.00"))


@pytest.mark.no_db
def test_several_later_statements_each_hold_what_they_caught_up():
    """Lines P = 100,00 (2023) caught up by 2025, S = 40,00 (2024) caught up by 2026, T = 70,00 paid in 2025 by 2025 itself.

    By hand: the correction of 2024 finds all 140,00 € of 2023 and 2024 held (2025 holds P, 2026 holds S): 0,00 €.
    """
    lines = [_evidence(date(2023, 12, 28), "100.00"), _evidence(date(2024, 3, 4), "40.00"), _evidence(date(2025, 6, 3), "70.00")]
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("70.00", caught_up="100.00")]),
                     (date(2026, 1, 1), date(2026, 12, 31), [_paid_position("0.00", caught_up="40.00")])], start=YEAR_2024[0])
    assert _taken(charges, lines, YEAR_2024) == (Decimal("0.00"), Decimal("0.00"), [])


YEAR_2022 = (date(2022, 1, 1), date(2022, 12, 31))


@pytest.mark.no_db
def test_the_smallest_room_across_all_later_statements_counts_not_the_one_of_the_last():
    """Cost 600,00 €: A 50,00 (23.03.2022) was caught up by 2023, D 50,00 (01.08.2024) was assigned after 2024 and 2025 were
    finalized, 2025 paid C 500,00 (03.06.2025) itself, 2024 charged nothing of the cost.

    By hand: 2023 holds A, so the correction of 2022 charges 0,00 €: its room at 2023 is 50,00 - 50,00 - 0,00 = 0,00 €. The room at 2025
    alone would be (A + D) 100,00 - 0,00 - 50,00 charged before it = 50,00 €, and A would be charged a second time. The correction of 2024
    takes D, 50,00 €: 0,00 + 50,00 + 50,00 + 500,00 = 600,00 €, the cost once.
    """
    a, d, c = _evidence(date(2022, 3, 23), "50.00"), _evidence(date(2024, 8, 1), "50.00"), _evidence(date(2025, 6, 3), "500.00")
    holds_a, pays_c = _paid_position("0.00", caught_up="50.00"), _paid_position("500.00")
    charges = _fold([(*YEAR_2023, [holds_a]), (*YEAR_2024, []), (*YEAR_2025, [pays_c])], start=YEAR_2022[0])
    assert _taken(charges, [a, d, c], YEAR_2022) == (Decimal("0.00"), Decimal("0.00"), [])
    charges = _fold([(*YEAR_2022, [_paid_position("0.00")]), (*YEAR_2023, [holds_a]), (*YEAR_2025, [pays_c])], start=YEAR_2024[0])
    assert _taken(charges, [a, d, c], YEAR_2024) == (Decimal("50.00"), Decimal("0.00"), ["2024-08-01"])


@pytest.mark.no_db
def test_a_line_dated_on_the_first_day_of_the_later_period_is_not_a_line_before_it():
    """Cost 150,00 €: X 100,00 (10.05.2023) was assigned after 2023 was finalized, 2024 paid Y 50,00 (01.01.2024) and caught X up.

    By hand: 2024 charges 50,00 + 100,00 = 150,00 €, the whole cost. The correction of 2023 finds X held: 0,00 €. Y is dated in 2024 and
    no line before it: counting it would leave 150,00 - 100,00 = 50,00 € of room, charge X again and exceed the cost (50,00 + 150,00).
    """
    x, y = _evidence(date(2023, 5, 10), "100.00"), _evidence(date(2024, 1, 1), "50.00")
    charges = _fold([(*YEAR_2024, [_paid_position("50.00", caught_up="100.00")])], start=YEAR_2023[0])
    assert _taken(charges, [x, y], YEAR_2023) == (Decimal("0.00"), Decimal("0.00"), [])


@pytest.mark.no_db
def test_a_line_of_a_year_without_a_statement_leaves_no_room_beside_a_held_line_until_that_year_has_its_own():
    """Cost 140,00 €: Q 40,00 (15.11.2022) lies in a year with no statement, P 100,00 (10.05.2023) was caught up by 2025.

    By hand: nobody charges Q yet, so it makes no room for P: the correction of 2023 charges 0,00 € (100,00 - 100,00 held - 0,00),
    P stays with 2025. When 2022 gets its statement it charges Q, 40,00 €: 40,00 + 0,00 + 100,00 = 140,00 €, the cost once.
    """
    q, p = _evidence(date(2022, 11, 15), "40.00"), _evidence(date(2023, 5, 10), "100.00")
    holds_p = _paid_position("0.00", caught_up="100.00")
    charges = _fold([(*YEAR_2025, [holds_p])], start=YEAR_2023[0])
    assert _taken(charges, [q, p], YEAR_2023) == (Decimal("0.00"), Decimal("0.00"), [])
    charges = _fold([(*YEAR_2023, [_paid_position("0.00")]), (*YEAR_2025, [holds_p])], start=YEAR_2022[0])
    assert _taken(charges, [q, p], YEAR_2022) == (Decimal("40.00"), Decimal("0.00"), ["2022-11-15"])


@pytest.mark.no_db
def test_a_chain_of_cost_corrections_holds_what_any_of_its_versions_caught_up():
    from app.repositories.weg_cost_payment_repo import fold_statements

    first, second, current = uuid.UUID(int=21), uuid.UUID(int=22), uuid.UUID(int=23)

    def position(version, paid, caught):
        return {**_paid_position(paid, caught_up=caught), "cost_entry_id": str(version)}

    charges = fold_statements([
        (*YEAR_2023, [position(first, "300.00", "0.00")]),     # charged the first version
        (*YEAR_2025, [position(second, "100.00", "600.00")]),  # charged the second one, and caught 600,00 up
    ], {first: current, second: current, current: current}.get, YEAR_2024[0])
    lines = [_evidence(date(2023, 5, 1), "300.00"), _evidence(date(2023, 12, 28), "600.00")]
    assert charges.of(current).charged == Decimal("1000.00") and charges.of(first) == type(charges.of(current))()
    assert charges.evidence(current, lines, *YEAR_2024) == (Decimal("0.00"), Decimal("0.00"), (), None)  # by sums: no list


@pytest.mark.no_db
def test_a_credit_note_declared_in_a_later_statement_holds_no_line_and_keeps_its_sign():
    # -120,00 declared in 2025 counts for the cap as -120,00 and is no bank line, so the lines of the cost stay the run's own.
    charges = _fold([(*YEAR_2025, [_paid_position("-120.00", declared="-120.00")])], start=YEAR_2024[0])
    assert (charges.of(COST).charged, charges.of(COST).declared) == (Decimal("-120.00"), Decimal("-120.00"))
    assert _taken(charges, [_evidence(date(2024, 5, 1), "50.00")], YEAR_2024) == (Decimal("50.00"), Decimal("0.00"), ["2024-05-01"])


@pytest.mark.no_db
def test_a_day_share_chain_stays_legacy_and_a_position_of_it_holds_no_line():
    legacy = {"cost_entry_id": str(COST), "category_code": "GEBAEUDEVERSICHERUNG"}
    charges = _fold([(*YEAR_2025, [legacy]), (date(2026, 1, 1), date(2026, 12, 31), [_paid_position("0.00", caught_up="100.00")])],
                    start=YEAR_2024[0])
    assert charges.of(COST).legacy


@pytest.mark.no_db
def test_the_reserve_financing_is_deducted_once_by_the_statement_that_charges_the_line():
    """Gartenpflege 1.200,00 € of which 400,00 € came from the reserve; 2025 caught the line up and deducted the 400,00 €.

    By hand: 2025 charges 1.200,00 €, deducts 400,00 € and bears 800,00 € (1.200,00, 400,00, 800,00). The correction of 2024 takes no
    line and so deducts nothing. With a second line of 300,00 € (cost 1.500,00 €) the correction of 2024 charges 300,00 € and finds the 400,00 €
    deducted by 2025: it deducts 0,00 € and bears 300,00 €, so the reserve is relieved of 400,00 € once, not of 700,00 €.
    """
    from app.engine.weg import payment_year_charge
    from app.engine.types import WegCostPositionInput

    def position(gross, paid, caught_up, funded, deducted_before):
        return WegCostPositionInput(
            cost_entry_id=COST, category_id=uuid.UUID(int=99), category_code="GARTENPFLEGE", label="Gartenpflege",
            gross_amount=Decimal(gross), service_period_from=date(2023, 12, 1), service_period_to=date(2023, 12, 31),
            owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG", charge_basis="PAYMENT_YEAR",
            paid_in_period=Decimal(paid), caught_up=Decimal(caught_up), reserve_funded_amount=Decimal(funded),
            reserve_deducted_before=Decimal(deducted_before))

    assert payment_year_charge(position("1500.00", "0.00", "1200.00", "400.00", "0.00")) == (
        Decimal("1200.00"), Decimal("400.00"), Decimal("800.00"))
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00", deducted="400.00")])], start=YEAR_2024[0])
    assert charges.of(COST).reserve_deducted == Decimal("400.00")
    lines = [LATE_LINE, _evidence(date(2023, 12, 30), "300.00")]
    paid, caught_up, _ = _taken(charges, lines, YEAR_2024)
    assert payment_year_charge(position("1500.00", paid, caught_up, "400.00", charges.of(COST).reserve_deducted)) == (
        Decimal("300.00"), Decimal("0.00"), Decimal("300.00"))


# ---------------------------------------------------------------------------------------------------------------
# A statement holds the bank lines it froze, not what the lines assigned today leave over (#1343)
# ---------------------------------------------------------------------------------------------------------------
# The case of the issue: Gartenpflege of 200,00 €. A = 60,00 € dated 01.05.2023 was assigned after 2023 and 2024 were finalized
# without the cost, 2025 caught A up and froze it; B = 140,00 € dated 14.06.2024 was assigned after 2025 was finalized, so no
# statement saw it. By hand, whatever is corrected in whatever order: 2023 0,00 €, 2024 140,00 € (B, its own payment), 2025 60,00 €
# (A): 200,00 € once. Before, the room of 2025 was read from the lines assigned today (200,00 - 60,00 = 140,00), so the correction of
# 2023 charged A a second time and the correction of 2024 kept only 80,00 € of B.
A_ID, B_ID, C_ID = uuid.UUID(int=101), uuid.UUID(int=102), uuid.UUID(int=103)
LINE_A, LINE_B = _evidence(date(2023, 5, 1), "60.00", A_ID), _evidence(date(2024, 6, 14), "140.00", B_ID)


def _listed(paid, *, caught_up="0.00", lines=(), declared="0.00"):
    """A payment-year position frozen with the bank lines it charged, as `engine.snapshot` freezes it from #1343 on."""
    return {**_paid_position(paid, declared=declared, caught_up=caught_up),
            "evidence_lines": [{"bank_transaction_id": str(line), "amount": amount} for line, amount in lines]}


HOLDS_A = _listed("0.00", caught_up="60.00", lines=[(A_ID, "60.00")])  # 2025 as finalized: it caught A up
NOTHING = (Decimal("0.00"), Decimal("0.00"), [], [])
LINE_C = _evidence(date(2023, 11, 2), "30.00", C_ID)


def _charged(charges, lines, year):
    """What a run of `year` charges and freezes: (paid in its period, caught up, the dates, the lines with the part charged, or
    None where it freezes no list)."""
    paid, caught_up, dates, listed = charges.evidence(COST, lines, *year)
    return paid, caught_up, [day.isoformat() for day in dates], None if listed is None else list(listed)


def _frozen(charges, lines, year):
    """The position the run of `year` freezes, as the next run reads it: with its list, or without one where it froze none."""
    paid, caught_up, _, listed = charges.evidence(COST, lines, *year)
    position = _paid_position(str(paid), caught_up=str(caught_up))
    if listed is not None:
        position["evidence_lines"] = [{"bank_transaction_id": str(line), "amount": str(part)} for line, part in listed]
    return position


@pytest.mark.no_db
def test_the_correction_of_2023_and_then_of_2024_charges_each_line_once():
    # 2023 corrected: 2024 as finalized has no position of the cost, 2025 holds A. A is not 2023's again.
    charges = _fold([(*YEAR_2024, []), (*YEAR_2025, [HOLDS_A])], start=YEAR_2023[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2023) == NOTHING
    # 2024 corrected next: the corrected 2023 charged nothing, 2025 holds A, B is nobody's: 2024 pays B, 140,00 €, catches nothing.
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [HOLDS_A])], start=YEAR_2024[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2024) == (
        Decimal("140.00"), Decimal("0.00"), ["2024-06-14"], [(B_ID, Decimal("140.00"))])
    # The cap of that run: 0,00 + 60,00 charged by 2025 + 140,00 = 200,00 €, the cost.
    assert charges.of(COST).charged == Decimal("60.00")


@pytest.mark.no_db
def test_the_correction_of_2024_alone_pays_its_own_line_and_catches_up_nothing():
    """2023 as finalized (no position), 2025 holds A: 140,00 € paid (B), 0,00 € caught up. Before: 80,00 € of B and A again."""
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [HOLDS_A])], start=YEAR_2024[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2024) == (
        Decimal("140.00"), Decimal("0.00"), ["2024-06-14"], [(B_ID, Decimal("140.00"))])


@pytest.mark.no_db
def test_the_correction_of_2024_first_and_of_2023_after_it_charges_each_line_once():
    holds_b = _listed("140.00", lines=[(B_ID, "140.00")])  # the corrected 2024
    charges = _fold([(*YEAR_2024, [holds_b]), (*YEAR_2025, [HOLDS_A])], start=YEAR_2023[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2023) == NOTHING
    assert charges.of(COST).charged == Decimal("200.00")  # 140,00 + 60,00: nothing is left for 2023


@pytest.mark.no_db
def test_a_line_assigned_after_the_later_statement_is_the_runs_own_and_not_the_held_one():
    """C = 30,00 € dated 02.11.2023 was assigned after 2025 was finalized; cost 230,00 €.

    By hand: the correction of 2023 charges C, 30,00 €, its own payment, and freezes C, not 30,00 € of A, which 2025 holds:
    0,00 of A + 30,00 of C. Before, the room read from today's lines (A + C = 90,00 - 60,00) gave 2023 30,00 € of A.
    """
    charges = _fold([(*YEAR_2024, []), (*YEAR_2025, [HOLDS_A])], start=YEAR_2023[0])
    assert _charged(charges, [LINE_A, LINE_C, LINE_B], YEAR_2023) == (
        Decimal("30.00"), Decimal("0.00"), ["2023-11-02"], [(C_ID, Decimal("30.00"))])


@pytest.mark.no_db
def test_the_later_statement_corrected_catches_up_the_line_it_held_and_not_the_one_a_year_before_it_charged():
    """2023 and 2024 corrected (0,00 and B 140,00), then 2025 corrected: its original is replaced, so A is nobody's.

    By hand: the corrected 2025 catches A up again, 60,00 € „gezahlt am 01.05.2023“, and freezes A. Before, the 140,00 € the
    corrected 2024 charged were taken off the oldest line, A, and 2025 caught up 60,00 € of B, dated 14.06.2024.
    """
    holds_b = _listed("140.00", lines=[(B_ID, "140.00")])
    charges = _fold([(*YEAR_2023, []), (*YEAR_2024, [holds_b])], start=YEAR_2025[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2025) == (
        Decimal("0.00"), Decimal("60.00"), ["2023-05-01"], [(A_ID, Decimal("60.00"))])


@pytest.mark.no_db
@pytest.mark.parametrize("later", [
    [],                                                               # unknown: 2025 froze no position of the cost
    [_listed("0.00", declared="0.00")],                               # a list that is empty: it holds no line (zero)
    [_listed("500.00", lines=[(C_ID, "500.00")])],                    # 2025 paid its own line: that is another line
    [_listed("400.00", declared="400.00")],                           # a declared payment is no bank line: it holds none
])
def test_a_later_statement_whose_list_does_not_name_the_line_holds_nothing_of_it(later):
    charges = _fold([(*YEAR_2024, []), (*YEAR_2025, later)], start=YEAR_2023[0])
    assert _charged(charges, [LINE_A], YEAR_2023) == (
        Decimal("60.00"), Decimal("0.00"), ["2023-05-01"], [(A_ID, Decimal("60.00"))])


@pytest.mark.no_db
def test_a_statement_that_holds_part_of_a_line_leaves_the_rest_of_it():
    """2025 froze 40,00 € of A (60,00 €): the correction of 2023 charges the 20,00 € left of A, never the 40,00 € again."""
    charges = _fold([(*YEAR_2024, []), (*YEAR_2025, [_listed("0.00", caught_up="40.00", lines=[(A_ID, "40.00")])])],
                    start=YEAR_2023[0])
    assert _charged(charges, [LINE_A], YEAR_2023) == (
        Decimal("20.00"), Decimal("0.00"), ["2023-05-01"], [(A_ID, Decimal("20.00"))])


@pytest.mark.no_db
def test_a_statement_frozen_without_its_lines_is_read_by_its_sums_as_before_and_the_run_freezes_no_list():
    """The case of #1039 as a statement of before #1343 froze it (no `evidence_lines`): 2025 caught up 1.200,00 € of 28.12.2023.

    By hand, as on `main` before: the correction of 2024 finds the line held by the room of 2025 (1.200,00 - 1.200,00 - 0,00) and
    charges 0,00 €; a line of 300,00 € of 30.12.2023 assigned after 2025 leaves 300,00 € of room, which the run takes. Which of the
    two lines that is, the sums of 2025 do not say: the run freezes no list, and so stays a statement read by its sums.
    """
    late = _evidence(date(2023, 12, 28), "1200.00", A_ID)
    old = [_paid_position("0.00", caught_up="1200.00")]
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, old)], start=YEAR_2024[0])
    assert _charged(charges, [late], YEAR_2024) == (Decimal("0.00"), Decimal("0.00"), [], None)
    assert charges.of(COST).later == ((YEAR_2025[0], Decimal("1200.00"), Decimal("1200.00")),) and charges.of(COST).lines is None
    paid, caught_up, _, listed = _charged(charges, [late, _evidence(date(2023, 12, 30), "300.00", B_ID)], YEAR_2024)
    assert (paid, caught_up, listed) == (Decimal("0.00"), Decimal("300.00"), None)


@pytest.mark.no_db
def test_a_list_beside_a_statement_without_one_is_read_by_the_sums_of_both():
    """2025 frozen before #1343 (caught up A, 60,00 €, no list) beside a corrected 2024 that listed B (140,00 €), as a cost correction
    that joins two chains can bring together. The chain is read by its sums, the list's included, as on `main`, and freezes no list.

    By hand: the correction of 2023 charges 0,00 €: 2024 charged 140,00 € and 2025 caught up 60,00 € of the 200,00 € of lines before
    2025, so the room 2025 leaves is 200,00 - 60,00 - 140,00 = 0,00 €.
    """
    old = [_paid_position("0.00", caught_up="60.00")]
    charges = _fold([(*YEAR_2024, [_listed("140.00", lines=[(B_ID, "140.00")])]), (*YEAR_2025, old)], start=YEAR_2023[0])
    assert _charged(charges, [LINE_A, LINE_B], YEAR_2023) == (Decimal("0.00"), Decimal("0.00"), [], None)


# Review case A of PR #1354: Gartenpflege, A = 60,00 € of 01.05.2023 and B = 140,00 € of 14.06.2024; 2023 (paid A) and 2024 (paid B)
# finalized before #1343, so without a list; C = 30,00 € of 02.11.2023 assigned after 2023 was finalized. Every line once, by hand:
# 2023 A, 60,00 €; 2024 B, 140,00 €; C, which 2023 did not charge, caught up by 2025, 30,00 €: 230,00 €, the lines assigned.
PAID_A, PAID_B = _paid_position("60.00"), _paid_position("140.00")


@pytest.mark.no_db
def test_a_run_that_reads_statements_without_a_list_freezes_none_and_the_corrections_after_it_charge_each_line_once():
    """2025 finalized after the update: it catches up 30,00 € (230,00 € of lines of the closed years, 200,00 € charged) and cannot
    know whether that is C or a part of A or B, so it freezes no list. The correction of 2023 charges 60,00 € (A; C is 2025's),
    the correction of 2024 140,00 €. Before: 2025 froze 30,00 € of B, the correction of 2023 charged 90,00 € (A and C, C twice) and
    the correction of 2024 110,00 €, 30,00 € of B short.
    """
    lines = [LINE_A, LINE_C, LINE_B]
    charges = _fold([(*YEAR_2023, [PAID_A]), (*YEAR_2024, [PAID_B])])
    paid, caught_up, _, listed = _charged(charges, lines, YEAR_2025)
    assert (paid, caught_up, listed) == (Decimal("0.00"), Decimal("30.00"), None)
    held_c = _frozen(charges, lines, YEAR_2025)
    charges = _fold([(*YEAR_2024, [PAID_B]), (*YEAR_2025, [held_c])], start=YEAR_2023[0])
    paid, caught_up, _, listed = _charged(charges, lines, YEAR_2023)
    assert (paid, caught_up, listed) == (Decimal("60.00"), Decimal("0.00"), None)
    corrected_2023 = _frozen(charges, lines, YEAR_2023)
    charges = _fold([(*YEAR_2023, [corrected_2023]), (*YEAR_2025, [held_c])], start=YEAR_2024[0])
    paid, caught_up, _, listed = _charged(charges, lines, YEAR_2024)
    assert (paid + caught_up, listed) == (Decimal("140.00"), None)


@pytest.mark.no_db
def test_the_later_statement_of_before_the_update_corrected_first_freezes_no_guess_and_the_correction_of_2023_charges_a_once():
    """Review case B of PR #1354: 2025 too was finalized before the update, when A and B were held, and has no position of the cost.
    After C is assigned the manager corrects 2025 first: it catches up 30,00 € and freezes no list; the correction of 2023 then charges
    60,00 €: 60,00 + 140,00 + 30,00 = 230,00 €. Before: the correction of 2025 froze 30,00 € of B, the correction of 2023 charged 90,00 €
    and the statements in force 260,00 € against 230,00 € of lines.
    """
    lines = [LINE_A, LINE_C, LINE_B]
    charges = _fold([(*YEAR_2023, [PAID_A]), (*YEAR_2024, [PAID_B])])
    corrected_2025 = _frozen(charges, lines, YEAR_2025)
    assert (corrected_2025["caught_up"], "evidence_lines" in corrected_2025) == ("30.00", False)
    charges = _fold([(*YEAR_2024, [PAID_B]), (*YEAR_2025, [corrected_2025])], start=YEAR_2023[0])
    paid, caught_up, _, listed = _charged(charges, lines, YEAR_2023)
    assert (paid, caught_up, listed) == (Decimal("60.00"), Decimal("0.00"), None)


@pytest.mark.no_db
def test_a_line_a_version_of_a_corrected_cost_listed_is_held_for_the_current_cost():
    """The cost was corrected after 2025: 2025 froze A for the first version; the run of 2023 for the current version takes none."""
    from dataclasses import replace

    from app.repositories.weg_cost_payment_repo import fold_statements

    first, current = uuid.UUID(int=21), uuid.UUID(int=23)
    position = {**HOLDS_A, "cost_entry_id": str(first)}
    charges = fold_statements([(*YEAR_2024, []), (*YEAR_2025, [position])], {first: current, current: current}.get, YEAR_2023[0])
    lines = [replace(LINE_A, cost_entry_id=current), replace(LINE_B, cost_entry_id=current)]
    assert charges.evidence(current, lines, *YEAR_2023) == (Decimal("0.00"), Decimal("0.00"), (), ())


@pytest.mark.no_db
def test_a_credit_note_declared_in_a_later_statement_with_a_list_holds_no_line_and_keeps_its_sign():
    charges = _fold([(*YEAR_2025, [_listed("-120.00", declared="-120.00")])], start=YEAR_2024[0])
    assert (charges.of(COST).charged, charges.of(COST).declared) == (Decimal("-120.00"), Decimal("-120.00"))
    assert _charged(charges, [LINE_B], YEAR_2024) == (
        Decimal("140.00"), Decimal("0.00"), ["2024-06-14"], [(B_ID, Decimal("140.00"))])


# Guard (#1343): every order of the events "assign a line", "finalize a year" (in year order) and "correct a year" (once it was
# finalized) over three lines and three years, with the update to this reading landing before the first event, between two or after
# the last: 7.560 orders × 10 points. A statement finalized before the update froze what `main` froze, its sums and no list; one
# finalized after it is this reading's. Beside each history the guard walks the same events without the update: `main`'s history.
# Without any list this reading is `main`'s (`FrozenCharges._by_sums` unchanged; with no statement of the cost both charge every
# line), so a statement of `main` is a run of this reading frozen without its list. After every event the statements in force list
# no line beyond its amount and none that is not assigned, and charge no more than the lines assigned wherever `main`'s statements
# do not either. A run after the update that reads a statement without a list freezes no list: what a list names is known, not
# guessed. A run that reads only lists charges exactly what the rule by line ids says: its own lines and the lines of a closed year
# before it, less what the other statements list. A room read from today's lines, or a list frozen from a reading by sums, fails it.
GUARD_LINES = {
    uuid.UUID(int=201): (date(2023, 5, 1), Decimal("60.00")),
    uuid.UUID(int=202): (date(2024, 6, 14), Decimal("140.00")),
    uuid.UUID(int=203): (date(2023, 11, 2), Decimal("30.00")),
}
GUARD_YEARS = {2023: YEAR_2023, 2024: YEAR_2024, 2025: YEAR_2025}
GUARD_EVENTS = (*(("assign", line) for line in GUARD_LINES), *((kind, year) for kind in ("finalize", "correct") for year in GUARD_YEARS),
                ("update", None))


def _guard_lines(lines):
    return sorted(lines, key=lambda line: (GUARD_LINES[line][0], line))


def _guard_position(frozen):
    """The position a statement froze as (paid, caught up, its list or None); no position where it charged nothing."""
    if frozen is None:
        return []
    paid, caught_up, lines = (str(frozen[0]), str(frozen[1]), frozen[2])
    return [_paid_position(paid, caught_up=caught_up) if lines is None else _listed(paid, caught_up=caught_up, lines=lines)]


def _guard_charged(standing):
    return sum((frozen[0] + frozen[1] for _, frozen in standing if frozen is not None), Decimal("0.00"))


def _guard_runner():
    """The run of a year against the other statements in force, (year, what it froze) pairs; memoized."""
    from functools import cache

    from app.repositories.weg_cost_payment_repo import fold_statements

    @cache
    def run(year, standing, assigned):
        others = [(*GUARD_YEARS[other], _guard_position(frozen)) for other, frozen in standing if other != year]
        charges = fold_statements(others, lambda cost: cost, GUARD_YEARS[year][0])
        paid, caught_up, _, listed = charges.evidence(
            COST, [_evidence(*GUARD_LINES[line], line) for line in _guard_lines(assigned)], *GUARD_YEARS[year])
        return paid, caught_up, None if listed is None else tuple(listed)

    return run


def _guard_run_finding(year, standing, assigned, frozen):
    """What is wrong with the run of `year` after the update that froze `frozen`, or None."""
    paid, caught_up, listed = frozen
    others = [other for year_of, other in standing if year_of != year and other is not None]
    if any(other[2] is None for other in others):  # a run that charges nothing freezes no position at all
        return None if listed is None or not paid + caught_up else f"the run of {year} froze {listed} from a reading by sums"
    held: dict[uuid.UUID, Decimal] = {}
    for _, _, lines in others:
        for line, part in lines:
            held[line] = held.get(line, Decimal("0.00")) + part
    rule = tuple((line, GUARD_LINES[line][1] - held.get(line, Decimal("0.00"))) for line in _guard_lines(assigned)
                 if GUARD_LINES[line][0].year <= year and GUARD_LINES[line][1] > held.get(line, Decimal("0.00")))
    own = sum((part for line, part in rule if GUARD_LINES[line][0].year == year), Decimal("0.00"))
    expected = (own, sum((part for _, part in rule), Decimal("0.00")) - own, rule)
    return None if frozen == expected else f"the run of {year} charged {frozen}, the rule by line ids {expected}"


def _guard_state_finding(main, history, assigned):
    """What is wrong with the statements in force of the history beside `main`'s, or None."""
    parts: dict[uuid.UUID, Decimal] = {}
    for _, frozen in history:
        for line, part in frozen[2] or () if frozen is not None else ():
            parts[line] = parts.get(line, Decimal("0.00")) + part
    over = [line for line, part in parts.items() if line not in assigned or part > GUARD_LINES[line][1]]
    if over:
        return f"lines listed beyond their amount: {over}"
    lines = sum((GUARD_LINES[line][1] for line in assigned), Decimal("0.00"))
    if _guard_charged(history) > lines >= _guard_charged(main):
        return f"{_guard_charged(history)} charged of {lines} assigned, main {_guard_charged(main)}"
    return None


def _guard_put(standing, year, frozen):
    return tuple(sorted({**dict(standing), year: frozen if frozen[0] + frozen[1] else None}.items()))


def _guard_walk(run, done, main, history, assigned, updated, events, found, failures):
    """Walk every continuation of `done`; return the number of complete histories and add each failing one to `failures`."""
    found = found or _guard_state_finding(main, history, assigned)
    if not events:
        if found:
            failures.append(f"{found} ({[(kind, GUARD_LINES[x][0] if kind == 'assign' else x) for kind, x in done]})")
        return 1
    count = 0
    for event in events:
        kind, subject = event
        if kind == "finalize" and any(("finalize", year) in events for year in GUARD_YEARS if year < subject):
            continue
        if kind == "correct" and ("finalize", subject) in events:
            continue
        rest = tuple(other for other in events if other != event)
        after_main, after, more, finding = main, history, assigned, found
        if kind == "assign":
            more = assigned | {subject}
        elif kind != "update":
            paid, caught_up, _ = run(subject, main, assigned)
            after_main = after = _guard_put(main, subject, (paid, caught_up, None))
            if updated:
                frozen = run(subject, history, assigned)
                finding = finding or _guard_run_finding(subject, history, assigned, frozen)
                after = _guard_put(history, subject, frozen)
        count += _guard_walk(run, (*done, event), after_main, after, more, updated or kind == "update", rest, finding, failures)
    return count


@pytest.mark.no_db
def test_every_order_of_events_and_of_the_update_charges_each_line_once_and_never_more_than_main():
    failures: list[str] = []
    histories = _guard_walk(_guard_runner(), (), (), (), frozenset(), False, GUARD_EVENTS, None, failures)
    assert histories == 75600  # 7.560 orders of the nine events × 10 points at which the update lands
    assert not failures, f"{len(failures)} of {histories} histories fail; the first: {failures[0]}"


# ---------------------------------------------------------------------------------------------------------------
# A year whose payment a later statement caught up stays correctable: the statements in force charge the cost once (#1039)
# ---------------------------------------------------------------------------------------------------------------
LATE = date(2023, 12, 28)
MARCH_2024 = date(2024, 3, 4)


async def finalized_year(client, seed, year, declarations=()):
    run = await draft(client, seed, year=year)
    response = await compute(client, seed, run, declarations, action="finalize")
    assert response.status_code == 200, response.text
    return run, response.json()


async def three_years(client, seed, lines=(("1200.00", LATE),), gross="1200.00"):
    """2023 and 2024 finalized without the cost, its bank lines assigned afterwards, 2025 finalized (it catches them up).

    By hand with the seed's 7.000,00 € paid in 2025: 2023 charges 0,00 €, 2024 charges 0,00 €, 2025 charges 7.000,00 € + the
    cost's `gross`. Returns the runs by year, the cost and the finalized 2025.
    """
    runs = {year: (await finalized_year(client, seed, year))[0] for year in (2023, 2024)}
    cost = add_cost(seed, gross, invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023", paid=lines)
    runs[2025], finalized = await finalized_year(client, seed, 2025)
    return runs, cost, finalized


async def correct(client, run):
    created = await client.post(f"/api/settlements/{run}/correction")
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def finalize_correction(client, seed, run, expected_total, declarations=()):
    """Calculate the correction, check its total, and finalize it."""
    computed = await compute(client, seed, run, declarations)
    assert computed.status_code == 200, computed.text
    assert Decimal(computed.json()["total_cost"]) == Decimal(expected_total)
    assert (await compute(client, seed, run, declarations, action="finalize")).status_code == 200
    return computed.json()


def charged_by(run, cost):
    """What the frozen statement charged for the cost: paid in its period plus caught up, 0,00 without a position."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COALESCE(SUM((p->>'paid_in_period')::numeric + (p->>'caught_up')::numeric), 0.00) "
                       "FROM settlement_run r, jsonb_array_elements(r.snapshot_payload->'inputs'->'cost_positions') p "
                       "WHERE r.id=%s AND p->>'cost_entry_id'=%s", (run, cost))
        return cursor.fetchone()[0]


def standing_charges(cost, *runs):
    """What each of the statements in force charges for the cost, oldest year first."""
    return [charged_by(run, cost) for run in runs]


def position_of(run, cost):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT p::text FROM settlement_run r, jsonb_array_elements(r.snapshot_payload->'inputs'->'cost_positions') p "
                       "WHERE r.id=%s AND p->>'cost_entry_id'=%s", (run, cost))
        row = cursor.fetchone()
    return json.loads(row[0]) if row else None


async def frozen_bytes(client, runs):
    """Digest, payload and total of each statement, and the PDF it renders: what a correction elsewhere must not change."""
    return {run: (frozen_state(run), (await client.get(f"/api/weg-settlements/{run}/pdf")).content) for run in runs}


ONCE = [Decimal("0.00"), Decimal("0.00"), Decimal("1200.00")]  # 2023, 2024, 2025: the statement that caught the line up keeps it


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_year_that_a_later_statement_caught_a_payment_up_from_is_corrected_and_charges_nothing_for_it(
        client_a_admin, m4_seed):
    """2023 and 2024 finalized, the bank line of 28.12.2023 (1.200,00 €) assigned afterwards, 2025 finalized: it caught the line up.

    By hand: 2025 charges 7.000,00 + 1.200,00 = 8.200,00 €. The correction of 2024 finds the line charged by the statement in force
    of 2025 and charges 0,00 € for it, no refusal: 0,00 + 0,00 + 1.200,00 = 1.200,00 € for the cost of 1.200,00 €. 2025 is not corrected.
    """
    runs, cost, finalized_2025 = await three_years(client_a_admin, m4_seed)
    assert Decimal(finalized_2025["total_cost"]) == GIRO_PAID + Decimal("1200.00") and charged_by(runs[2025], cost) == Decimal("1200.00")
    frozen = await frozen_bytes(client_a_admin, runs.values())
    correction = await correct(client_a_admin, runs[2024])
    computed = await finalize_correction(client_a_admin, m4_seed, correction, "0.00")
    assert not [row for row in computed["lines"] if row["note"] and "28.12.2023" in row["note"]]
    assert position_of(correction, cost) is None
    assert standing_charges(cost, runs[2023], correction, runs[2025]) == ONCE
    # The statements that are frozen stay as they are, whatever was corrected beside them.
    assert await frozen_bytes(client_a_admin, runs.values()) == frozen


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_recomputing_the_later_year_keeps_the_caught_up_amount_while_and_after_the_earlier_year_is_corrected(
        client_a_admin, m4_seed):
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    correction_2024 = await correct(client_a_admin, runs[2024])
    assert (await compute(client_a_admin, m4_seed, correction_2024)).status_code == 200
    # The correction of 2024 is a draft: 2024 as finalized stands, and it left the line out. 2025 recomputed still charges it.
    correction_2025 = await correct(client_a_admin, runs[2025])
    open_year = await compute(client_a_admin, m4_seed, correction_2025)
    assert open_year.status_code == 200, open_year.text
    assert Decimal(open_year.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    # Finalizing 2025 waits for the correction of the year before; once 2024 is corrected it charges nothing, and 2025 keeps the line.
    assert (await compute(client_a_admin, m4_seed, correction_2025, action="finalize")).status_code == 409
    assert (await compute(client_a_admin, m4_seed, correction_2024, action="finalize")).status_code == 200
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("1200.00"))
    assert standing_charges(cost, runs[2023], correction_2024, correction_2025) == ONCE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_later_year_corrected_first_keeps_its_catch_up_and_the_correction_of_the_year_before_charges_nothing(
        client_a_admin, m4_seed):
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("1200.00"))
    assert position_of(correction_2025, cost)["caught_up"] == "1200.00"
    correction_2024 = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "0.00")
    assert standing_charges(cost, runs[2023], correction_2024, correction_2025) == ONCE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_year_of_the_line_corrected_charges_nothing_for_it_whether_2025_is_corrected_before_or_after(
        client_a_admin, m4_seed):
    """The line is dated 28.12.2023. A correction of 2023 left as a draft while 2025 is corrected, then finalized: 0,00 + 0,00 + 1.200,00."""
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    correction_2023 = await correct(client_a_admin, runs[2023])
    first = await compute(client_a_admin, m4_seed, correction_2023)
    assert first.status_code == 200 and Decimal(first.json()["total_cost"]) == Decimal("0.00"), first.text
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("1200.00"))
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "0.00")
    assert standing_charges(cost, correction_2023, runs[2024], correction_2025) == ONCE
    # The year of the line corrected once more while the corrected 2025 holds it.
    again = await correct(client_a_admin, correction_2023)
    await finalize_correction(client_a_admin, m4_seed, again, "0.00")
    assert standing_charges(cost, again, runs[2024], correction_2025) == ONCE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_correction_of_a_correction_of_that_year_charges_nothing_for_it_as_well(client_a_admin, m4_seed):
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    first = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, first, "0.00")
    second = await correct(client_a_admin, first)
    await finalize_correction(client_a_admin, m4_seed, second, "0.00")
    assert standing_charges(cost, runs[2023], second, runs[2025]) == ONCE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_lines_of_2023_and_2024_that_2025_caught_up_are_charged_once_in_every_order_of_corrections(client_a_admin, m4_seed):
    """700,00 € on 28.12.2023 and 500,00 € on 04.03.2024 of a cost of 1.200,00 €, both assigned after 2023 and 2024 were finalized.

    2025 caught both up (1.200,00 €). The corrections of 2024 and of 2023 charge 0,00 €; the corrected 2025 takes both lines again:
    0,00 + 0,00 + 1.200,00 = 1.200,00 €, never 2.400,00 €.
    """
    runs, cost, finalized = await three_years(client_a_admin, m4_seed, lines=(("700.00", LATE), ("500.00", MARCH_2024)))
    assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    correction_2024 = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "0.00")
    correction_2023 = await correct(client_a_admin, runs[2023])
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "0.00")
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("1200.00"))
    position = position_of(correction_2025, cost)
    assert (position["paid_in_period"], position["caught_up"], position["evidence_dates"]) == (
        "0.00", "1200.00", ["2023-12-28", "2024-03-04"])
    assert standing_charges(cost, correction_2023, correction_2024, correction_2025) == ONCE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_year_that_charged_its_own_line_keeps_it_when_2025_caught_up_only_a_later_line(client_a_admin, m4_seed):
    """Cost 150,00 €: P = 100,00 € (28.12.2023) was charged by 2023 itself, Q = 50,00 € (04.03.2024) was assigned after 2024 and 2025 caught it up.

    By hand: 100,00 + 0,00 + 50,00 = 150,00 €. The correction of 2023 charges P again, 100,00 € and not 50,00 €; the correction
    of 2024 finds P charged by 2023 and Q held by 2025: 0,00 €.
    """
    cost = add_cost(m4_seed, "150.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("100.00", LATE)])
    open_rest = [declaration(cost, None, None)]  # the 50,00 € left of the cost are not paid in 2023 and 2024
    run_2023, finalized_2023 = await finalized_year(client_a_admin, m4_seed, 2023, open_rest)
    run_2024, _ = await finalized_year(client_a_admin, m4_seed, 2024, open_rest)
    assert Decimal(finalized_2023["total_cost"]) == Decimal("100.00")
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, cost, MARCH_2024, Decimal("50.00"))
    run_2025, finalized_2025 = await finalized_year(client_a_admin, m4_seed, 2025)
    assert Decimal(finalized_2025["total_cost"]) == GIRO_PAID + Decimal("50.00")
    correction_2023 = await correct(client_a_admin, run_2023)
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "100.00")
    correction_2024 = await correct(client_a_admin, run_2024)
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "0.00")
    assert standing_charges(cost, correction_2023, correction_2024, run_2025) == [Decimal("100.00"), Decimal("0.00"), Decimal("50.00")]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_second_cost_of_the_year_that_its_statement_charged_is_not_charged_again_by_the_correction(client_a_admin, m4_seed):
    """Hausmeister 800,00 € paid 15.11.2023 and charged by 2023, beside the late 1.200,00 €: the corrected 2024 charges neither."""
    other = add_cost(m4_seed, "800.00", invoice="2023-11-01", start="2023-11-01", end="2023-11-30", number="RE-HM-2023",
                     paid=[("800.00", date(2023, 11, 15))])
    run_2023, finalized_2023 = await finalized_year(client_a_admin, m4_seed, 2023)
    assert Decimal(finalized_2023["total_cost"]) == Decimal("800.00")
    run_2024, _ = await finalized_year(client_a_admin, m4_seed, 2024)
    cost = add_cost(m4_seed, "1200.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("1200.00", LATE)])
    run_2025, finalized = await finalized_year(client_a_admin, m4_seed, 2025)
    assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    correction = await correct(client_a_admin, run_2024)
    await finalize_correction(client_a_admin, m4_seed, correction, "0.00")
    assert (charged_by(correction, other), charged_by(correction, cost)) == (Decimal("0.00"), Decimal("0.00"))
    assert (charged_by(run_2023, other), charged_by(run_2025, cost)) == (Decimal("800.00"), Decimal("1200.00"))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_line_assigned_after_the_later_year_was_finalized_is_taken_by_the_correction_and_not_again_by_the_corrected_later_year(
        client_a_admin, m4_seed):
    """No later statement charged the line (2025 was finalized before it was assigned): the correction of 2024 takes it, 1.200,00 €.

    The corrected 2025 finds it charged by the corrected 2024 and takes nothing: 0,00 + 1.200,00 + 0,00 = 1.200,00 € once.
    """
    runs = {year: (await finalized_year(client_a_admin, m4_seed, year))[0] for year in (2023, 2024, 2025)}
    cost = add_cost(m4_seed, "1200.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("1200.00", LATE)])
    correction_2024 = await correct(client_a_admin, runs[2024])
    computed = await finalize_correction(client_a_admin, m4_seed, correction_2024, "1200.00")
    assert {row["note"] for row in computed["lines"] if row["line_type"] == "COST" and row["total_amount"] == "1200.00"} == {
        "gezahlt am 28.12.2023"}
    position = position_of(correction_2024, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"]) == ("0.00", "1200.00", "0.00")
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID)
    assert standing_charges(cost, runs[2023], correction_2024, correction_2025) == [
        Decimal("0.00"), Decimal("1200.00"), Decimal("0.00")]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_year_of_the_line_corrected_charges_it_as_its_own_payment_when_no_later_statement_caught_it_up(client_a_admin, m4_seed):
    runs = {year: (await finalized_year(client_a_admin, m4_seed, year))[0] for year in (2023, 2024, 2025)}
    cost = add_cost(m4_seed, "1200.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("1200.00", LATE)])
    correction = await correct(client_a_admin, runs[2023])
    await finalize_correction(client_a_admin, m4_seed, correction, "1200.00")
    position = position_of(correction, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"]) == ("1200.00", "0.00", "0.00")


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_reserve_financing_of_a_caught_up_cost_is_deducted_once_in_every_order(client_a_admin, m4_seed, monkeypatch):
    """Gartenpflege 1.200,00 € of which 400,00 € came from the reserve; 2025 caught the line up and deducted the 400,00 €.

    The correction of 2024 charges nothing and deducts nothing; the corrected 2025 takes the line again and deducts the 400,00 €.
    """
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository

    financed = {}
    real = ReserveLedgerRepository.funded_amounts

    async def funded_amounts(self, cost_ids):
        return {**await real(self, cost_ids), **{cost: amount for cost, amount in financed.items() if cost in cost_ids}}

    monkeypatch.setattr(ReserveLedgerRepository, "funded_amounts", funded_amounts)
    runs = {year: (await finalized_year(client_a_admin, m4_seed, year))[0] for year in (2023, 2024)}
    cost = add_cost(m4_seed, "1200.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("1200.00", LATE)])
    financed[uuid.UUID(cost)] = Decimal("400.00")
    runs[2025], finalized = await finalized_year(client_a_admin, m4_seed, 2025)
    assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("800.00")  # the owners bear 1.200,00 - 400,00
    position = position_of(runs[2025], cost)
    assert (position["caught_up"], position["reserve_deducted"], position["reserve_deducted_before"]) == ("1200.00", "400.00", "0.00")
    correction_2024 = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "0.00")
    assert position_of(correction_2024, cost) is None
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("800.00"))
    position = position_of(correction_2025, cost)
    assert (position["caught_up"], position["reserve_deducted"], position["reserve_deducted_before"]) == ("1200.00", "400.00", "0.00")


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_statement_of_another_accounting_scope_holds_nothing_of_this_scopes_lines(client_a_admin, m4_seed, app_rw_session):
    """2025 caught the line up in the scope of the property; a read for a sibling scope finds no statement and no closed year."""
    from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository

    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    await read_as_app(app_rw_session, m4_seed)
    repo = WegCostPaymentRepository(app_rw_session, m4_seed["org_a_id"])
    current = await repo.current_cost_of(uuid.UUID(m4_seed["property"]))
    own = await repo.frozen_charges(uuid.UUID(m4_seed["property"]), None, date(2024, 1, 1), date(2024, 12, 31), current)
    line = uuid.UUID(position_of(runs[2025], cost)["evidence_lines"][0]["bank_transaction_id"])
    assert (own.of(uuid.UUID(cost)).lines, own.of(uuid.UUID(cost)).later) == (
        ((line, Decimal("1200.00")),), ((date(2025, 1, 1), Decimal("1200.00"), Decimal("1200.00")),))
    sibling = await repo.frozen_charges(uuid.UUID(m4_seed["property"]), uuid.uuid4(), date(2024, 1, 1), date(2024, 12, 31), current)
    assert sibling.by_cost == {} and sibling.earlier_periods == () and sibling.later_periods == ()


# ---------------------------------------------------------------------------------------------------------------
# The case of #1343 through the API: a statement holds the lines it froze, a line assigned after it is nobody's
# ---------------------------------------------------------------------------------------------------------------
A_DAY, B_DAY = date(2023, 5, 1), date(2024, 6, 14)
ISSUE_CASE = [Decimal("0.00"), Decimal("140.00"), Decimal("60.00")]  # 2023, 2024, 2025: each line once, 200,00 € in all


async def a_caught_up_and_b_assigned_after_2025(client, seed):
    """Gartenpflege 200,00 €. 2023 and 2024 finalized without it; A = 60,00 € of 01.05.2023 assigned; 2025 finalized with the
    rest declared as not paid in the year, so it catches A up (7.000,00 + 60,00 €); B = 140,00 € of 14.06.2024 assigned after."""
    runs = {year: (await finalized_year(client, seed, year))[0] for year in (2023, 2024)}
    cost = add_cost(seed, "200.00", invoice="2023-04-20", start="2023-04-01", end="2023-04-30", number="RE-GARTEN-2023-04",
                    paid=[("60.00", A_DAY)])
    runs[2025], finalized = await finalized_year(client, seed, 2025, [declaration(cost, None, None)])
    assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("60.00")
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, cost, B_DAY, Decimal("140.00"))
    return runs, cost


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_corrections_of_2023_and_then_2024_charge_each_line_once_and_the_corrected_2025_keeps_a(client_a_admin, m4_seed):
    """By hand: the correction of 2023 charges 0,00 € (A is held by 2025); the correction of 2024 pays B, 140,00 € in its year, and
    catches nothing up; 2025 keeps 60,00 €: 0,00 + 140,00 + 60,00 = 200,00 €. Before: 2023 60,00 € (A twice), 2024 80,00 € of B.
    The corrected 2025 (its original no longer stands) catches A up again, 60,00 €, never a part of B.
    """
    runs, cost = await a_caught_up_and_b_assigned_after_2025(client_a_admin, m4_seed)
    frozen_2025 = position_of(runs[2025], cost)
    assert (frozen_2025["caught_up"], frozen_2025["evidence_dates"], [line["amount"] for line in frozen_2025["evidence_lines"]]) == (
        "60.00", ["2023-05-01"], ["60.00"])
    frozen = await frozen_bytes(client_a_admin, runs.values())
    correction_2023 = await correct(client_a_admin, runs[2023])
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "0.00")
    assert position_of(correction_2023, cost) is None
    correction_2024 = await correct(client_a_admin, runs[2024])
    computed = await finalize_correction(client_a_admin, m4_seed, correction_2024, "140.00")
    assert {row["note"] for row in computed["lines"] if row["line_type"] == "COST"} == {
        "gezahlt am 14.06.2024 (Zahlung 140,00 € von 200,00 €)"}
    position = position_of(correction_2024, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"]) == ("140.00", "0.00", "60.00")
    assert standing_charges(cost, correction_2023, correction_2024, runs[2025]) == ISSUE_CASE
    correction_2025 = await correct(client_a_admin, runs[2025])
    await finalize_correction(client_a_admin, m4_seed, correction_2025, GIRO_PAID + Decimal("60.00"))
    position = position_of(correction_2025, cost)
    assert (position["caught_up"], position["evidence_dates"], position["evidence_lines"]) == (
        "60.00", ["2023-05-01"], frozen_2025["evidence_lines"])
    assert standing_charges(cost, correction_2023, correction_2024, correction_2025) == ISSUE_CASE
    assert await frozen_bytes(client_a_admin, runs.values()) == frozen


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_correction_of_2024_alone_pays_b_and_the_correction_of_2023_after_it_charges_nothing(client_a_admin, m4_seed):
    """By hand: the correction of 2024 without one of 2023 pays B, 140,00 €, and catches nothing up (before: A again, 60,00 €, plus
    80,00 € of B, also 140,00 € in total); the correction of 2023 afterwards finds A held by 2025 and B by 2024: 0,00 €."""
    runs, cost = await a_caught_up_and_b_assigned_after_2025(client_a_admin, m4_seed)
    correction_2024 = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "140.00")
    position = position_of(correction_2024, cost)
    assert (position["paid_in_period"], position["caught_up"], position["evidence_dates"]) == ("140.00", "0.00", ["2024-06-14"])
    assert [line["amount"] for line in position["evidence_lines"]] == ["140.00"]
    assert standing_charges(cost, runs[2023], correction_2024, runs[2025]) == ISSUE_CASE
    correction_2023 = await correct(client_a_admin, runs[2023])
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "0.00")
    assert standing_charges(cost, correction_2023, correction_2024, runs[2025]) == ISSUE_CASE


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize("finalized_2025_before_the_update", [False, True], ids=["2025-after", "2025-before-and-corrected"])
async def test_statements_frozen_without_a_list_are_read_by_their_sums_and_no_line_is_charged_twice(
        client_a_admin, m4_seed, finalized_2025_before_the_update):
    """Review cases A and B of PR #1354. Gartenpflege 230,00 €; A = 60,00 € of 01.05.2023 and B = 140,00 € of 14.06.2024 assigned;
    2023 (A) and 2024 (B) finalized with the rest declared as not paid in the year and frozen as before #1343, without a list.
    C = 30,00 € of 02.11.2023 is assigned late. 2025 is finalized after it (case A), or was finalized before the update without the
    cost and is corrected after C (case B, the later statement corrected first).

    By hand: 2025 catches C up, 7.000,00 + 30,00 €; the correction of 2023 charges 60,00 € (A), the correction of 2024 140,00 € (B):
    60,00 + 140,00 + 30,00 = 230,00 €, the lines assigned. Each of them read 2023 or 2024 by its sums, so none freezes a list. Before:
    2025 froze 30,00 € of B as its list, and the correction of 2023 charged 90,00 € (A and C), 260,00 € in all.
    """
    cost = add_cost(m4_seed, "230.00", invoice="2023-04-20", start="2023-04-01", end="2023-04-30", number="RE-GARTEN-2023-04",
                    paid=[("60.00", A_DAY), ("140.00", B_DAY)])
    runs = {}
    for year, charged in ((2023, "60.00"), (2024, "140.00")):
        runs[year], finalized = await finalized_year(client_a_admin, m4_seed, year, [declaration(cost, None, None)])
        assert Decimal(finalized["total_cost"]) == Decimal(charged)
        freeze_without_lines(runs[year])
    if finalized_2025_before_the_update:
        runs[2025], finalized = await finalized_year(client_a_admin, m4_seed, 2025, [declaration(cost, None, None)])
        assert Decimal(finalized["total_cost"]) == GIRO_PAID and position_of(runs[2025], cost) is None
        freeze_without_lines(runs[2025])
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, cost, date(2023, 11, 2), Decimal("30.00"))
    if finalized_2025_before_the_update:
        standing_2025 = await correct(client_a_admin, runs[2025])
        await finalize_correction(client_a_admin, m4_seed, standing_2025, GIRO_PAID + Decimal("30.00"))
    else:
        standing_2025, finalized = await finalized_year(client_a_admin, m4_seed, 2025)
        assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("30.00")
    correction_2023 = await correct(client_a_admin, runs[2023])
    await finalize_correction(client_a_admin, m4_seed, correction_2023, "60.00")
    correction_2024 = await correct(client_a_admin, runs[2024])
    await finalize_correction(client_a_admin, m4_seed, correction_2024, "140.00")
    standing = (correction_2023, correction_2024, standing_2025)
    assert standing_charges(cost, *standing) == [Decimal("60.00"), Decimal("140.00"), Decimal("30.00")]
    assert ["evidence_lines" in position_of(run, cost) for run in standing] == [False, False, False]
