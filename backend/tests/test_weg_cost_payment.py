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
            "declared_date", "charged_before", "reserve_deducted_before")
    stripped = " - ".join(["p"] + [f"'{key}'" for key in keys])
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute(
            "UPDATE settlement_run SET engine_version='m4.14.0', snapshot_payload=jsonb_set(snapshot_payload, "
            "'{inputs,cost_positions}', (SELECT COALESCE(jsonb_agg(" + stripped + "), '[]'::jsonb) "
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


@pytest.mark.asyncio
async def test_costs_paid_in_the_year_are_charged_as_before(client_a_admin, m4_seed):
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed))
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID
    notes = {row["cost_category_code"]: row["note"] for row in response.json()["lines"] if row["line_type"] == "COST"}
    assert notes["GARTENPFLEGE"] == "gezahlt am 03.06.2025"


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


@pytest.mark.asyncio
async def test_a_cost_invoiced_after_the_year_end_without_payment_is_no_blocker(client_a_admin, m4_seed):
    add_cost(m4_seed, "1200.00", invoice="2026-01-10", start="2026-01-10", end="2026-01-10", number="RE-2026")
    response = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed))
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["total_cost"]) == GIRO_PAID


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
    # 2026 sees what 2025 charged: 500,00 evidence and 700,00 declared, 1.200,00 together and no legacy rule.
    frozen = await repo.frozen_charges(uuid.UUID(m4_seed["property"]), None, date(2026, 1, 1), date(2026, 12, 31), current)
    charge = frozen.of(uuid.UUID(cost))
    assert (charge.legacy, charge.charged, charge.declared, charge.reserve_deducted, charge.earlier_evidence) == (
        False, Decimal("1200.00"), Decimal("700.00"), Decimal("0.00"), Decimal("500.00"))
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


def _evidence(day, amount):
    from app.repositories.weg_cost_payment_repo import BankEvidence

    return BankEvidence(COST, day, Decimal(amount), uuid.UUID(int=9))


COST = uuid.UUID(int=7)
YEAR_2023, YEAR_2024 = (date(2023, 1, 1), date(2023, 12, 31)), (date(2024, 1, 1), date(2024, 12, 31))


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
    amount, dates = charges.caught_up(COST, [_evidence(date.fromisoformat(day), value) for day, value in lines], date(2025, 1, 1))
    assert (amount, [day.isoformat() for day in dates]) == (Decimal(expected[0]), expected[1])


# ---------------------------------------------------------------------------------------------------------------
# What counts as charged before a run: the statements before it, and what later ones charged for payments after it (#1039)
# ---------------------------------------------------------------------------------------------------------------
YEAR_2025 = (date(2025, 1, 1), date(2025, 12, 31))
LINE_2023 = _evidence(date(2023, 12, 28), "1200.00")  # the cost of 1.200,00 €, its one bank line, dated in 2023


@pytest.mark.no_db
def test_what_a_later_statement_caught_up_does_not_count_as_charged_before_a_run_that_takes_it_itself():
    """2025 caught up the 2023 line of 1.200,00 € that 2023 and 2024 left out: a correction of 2024 takes it, once.

    By hand: 2024 corrected charges 1.200,00 € (the line is in a closed year that nothing before it charged), and nothing
    before the run was charged, so the cost of 1.200,00 € is charged 1.200,00 € in all, not 1.200,00 + 1.200,00.
    """
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=date(2024, 1, 1))
    caught_up, dates = charges.caught_up(COST, [LINE_2023], date(2024, 1, 1))
    assert (caught_up, dates) == (Decimal("1200.00"), (date(2023, 12, 28),))
    assert charges.of(COST).charged == Decimal("0.00")
    assert caught_up + charges.of(COST).charged <= Decimal("1200.00")


@pytest.mark.no_db
def test_a_later_statement_counts_what_it_paid_in_its_own_period_but_not_what_it_caught_up():
    # 2025 charged 100,00 paid in 2025 and caught up 1.200,00 of earlier years; 2023 charged 500,00 before the run of 2024.
    charges = _fold([(*YEAR_2023, [_paid_position("500.00")]),
                     (*YEAR_2025, [_paid_position("100.00", caught_up="1200.00")])], start=date(2024, 1, 1))
    charge = charges.of(COST)
    assert (charge.charged, charge.earlier_evidence) == (Decimal("600.00"), Decimal("500.00"))
    assert charges.earlier_periods == (YEAR_2023,)


@pytest.mark.no_db
def test_a_statement_before_the_run_counts_what_it_paid_and_what_it_caught_up():
    # 2024 charged 700,00 paid in 2024 and caught up 300,00 from 2023: the run of 2025 sees 1.000,00 charged, all of it evidence.
    charge = _fold([(*YEAR_2024, [_paid_position("700.00", caught_up="300.00")])]).of(COST)
    assert (charge.charged, charge.earlier_evidence) == (Decimal("1000.00"), Decimal("1000.00"))


@pytest.mark.no_db
def test_a_payment_declared_in_a_later_statement_stays_known_to_the_run_before_it():
    # 2025 declared 400,00 as paid on 30.12.2025 (without a bank line): a run of 2024 neither asks for it again nor charges it.
    charge = _fold([(*YEAR_2025, [_paid_position("400.00", declared="400.00", caught_up="900.00")])], start=date(2024, 1, 1)).of(COST)
    assert (charge.declared, charge.charged) == (Decimal("400.00"), Decimal("400.00"))


@pytest.mark.no_db
def test_the_reserve_financing_a_later_statement_deducted_is_not_deducted_before_the_run_again():
    """The financing of 300,00 that 2025 deducted from the caught-up line is deducted by the run that takes the line.

    A run of 2024 that took the line and found the 300,00 deducted already would deduct nothing, and the corrected 2025,
    which no longer catches the line up, would deduct nothing either: the owners would bear the 300,00 the reserve paid.
    """
    charges = _fold([(*YEAR_2023, [_paid_position("500.00", deducted="50.00")]),
                     (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00", deducted="300.00")])], start=date(2024, 1, 1))
    assert charges.of(COST).reserve_deducted == Decimal("50.00")


@pytest.mark.no_db
def test_a_refund_signed_cost_counts_by_the_same_rule_with_its_sign():
    # A credit note of -120,00 declared in 2025 counts for the cap of a run of 2024 as -120,00; one declared in 2023 as well.
    later = _fold([(*YEAR_2025, [_paid_position("-120.00", declared="-120.00")])], start=date(2024, 1, 1)).of(COST)
    assert (later.charged, later.declared, later.earlier_evidence) == (Decimal("-120.00"), Decimal("-120.00"), Decimal("0.00"))
    earlier = _fold([(*YEAR_2023, [_paid_position("-120.00", declared="-120.00")])], start=date(2024, 1, 1)).of(COST)
    assert (earlier.charged, earlier.earlier_evidence) == (Decimal("-120.00"), Decimal("0.00"))


@pytest.mark.no_db
def test_a_chain_of_cost_corrections_collects_the_charges_of_all_its_versions_by_the_same_rule():
    from app.repositories.weg_cost_payment_repo import fold_statements

    first, second, current = uuid.UUID(int=21), uuid.UUID(int=22), uuid.UUID(int=23)

    def position(version, paid, caught):
        return {**_paid_position(paid, caught_up=caught), "cost_entry_id": str(version)}

    charges = fold_statements([
        (*YEAR_2023, [position(first, "300.00", "0.00")]),    # charged the first version
        (*YEAR_2025, [position(second, "100.00", "600.00")]),  # charged the second one, and caught 600,00 up
    ], {first: current, second: current, current: current}.get, date(2024, 1, 1))
    assert charges.of(current).charged == Decimal("400.00") and charges.of(first) == type(charges.of(current))()


@pytest.mark.no_db
def test_no_later_statement_and_a_later_one_with_nothing_charged_leave_the_run_the_same_cost():
    """Unknown is not zero in the fold: a statement without a position for the cost is no charge, one with 0,00 is a charge of 0,00.

    The run of 2024 reads the same either way: nothing charged before it, the line of closed 2023 is its own. Only a later
    statement that caught the line up is read differently from the two, and the run still takes the line once.
    """
    start, closed = date(2024, 1, 1), (*YEAR_2023, [])
    unknown = _fold([closed, (*YEAR_2025, [])], start=start)
    zero = _fold([closed, (*YEAR_2025, [_paid_position("0.00")])], start=start)
    caught = _fold([closed, (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=start)
    assert COST not in unknown.by_cost and COST in zero.by_cost and not zero.of(COST).legacy
    for charges in (unknown, zero, caught):
        assert charges.of(COST).charged == Decimal("0.00")
        assert charges.caught_up(COST, [LINE_2023], start) == (Decimal("1200.00"), (date(2023, 12, 28),))


@pytest.mark.no_db
def test_a_part_payment_split_over_two_years_is_taken_by_the_run_of_the_earlier_one():
    """Lines of 700,00 (28.12.2023) and 500,00 (04.03.2024), both assigned after 2023 and 2024 were finalized; 2025 caught up
    1.200,00. A correction of 2024 finds the 700,00 of closed 2023 uncharged: it catches it up and pays the 500,00 itself."""
    lines = [_evidence(date(2023, 12, 28), "700.00"), _evidence(date(2024, 3, 4), "500.00")]
    charges = _fold([(*YEAR_2023, []), (*YEAR_2025, [_paid_position("0.00", caught_up="1200.00")])], start=date(2024, 1, 1))
    assert charges.caught_up(COST, lines, date(2024, 1, 1)) == (Decimal("700.00"), (date(2023, 12, 28),))
    assert charges.of(COST).charged == Decimal("0.00")  # 700,00 + 500,00 = 1.200,00 against a cost of 1.200,00


# ---------------------------------------------------------------------------------------------------------------
# A year whose payment a later statement caught up stays correctable (#1039)
# ---------------------------------------------------------------------------------------------------------------
LATE = date(2023, 12, 28)


async def finalized_year(client, seed, year, declarations=()):
    run = await draft(client, seed, year=year)
    response = await compute(client, seed, run, declarations, action="finalize")
    assert response.status_code == 200, response.text
    return run, response.json()


async def three_years(client, seed, lines=(("1200.00", LATE),), gross="1200.00", declarations=()):
    """2023 and 2024 finalized without the cost, its bank lines assigned afterwards, 2025 finalized (it catches them up).

    By hand with the seed's 7.000,00 € paid in 2025: 2023 charges 0,00 €, 2024 charges 0,00 €, 2025 charges 7.000,00 € + the
    cost's `gross`. Returns the runs by year, the cost and the finalized 2025.
    """
    runs = {year: (await finalized_year(client, seed, year, declarations))[0] for year in (2023, 2024)}
    cost = add_cost(seed, gross, invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023", paid=lines)
    runs[2025], finalized = await finalized_year(client, seed, 2025, [{**d, "cost_entry_id": cost} for d in declarations])
    return runs, cost, finalized


async def correct(client, run):
    created = await client.post(f"/api/settlements/{run}/correction")
    assert created.status_code == 201, created.text
    return created.json()["id"]


def charged_by(run, cost):
    """What the frozen statement charged for the cost: paid in its period plus caught up, 0,00 without a position."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COALESCE(SUM((p->>'paid_in_period')::numeric + (p->>'caught_up')::numeric), 0.00) "
                       "FROM settlement_run r, jsonb_array_elements(r.snapshot_payload->'inputs'->'cost_positions') p "
                       "WHERE r.id=%s AND p->>'cost_entry_id'=%s", (run, cost))
        return cursor.fetchone()[0]


def position_of(run, cost):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT p::text FROM settlement_run r, jsonb_array_elements(r.snapshot_payload->'inputs'->'cost_positions') p "
                       "WHERE r.id=%s AND p->>'cost_entry_id'=%s", (run, cost))
        row = cursor.fetchone()
    return json.loads(row[0]) if row else None


async def frozen_bytes(client, runs):
    """Digest, payload and total of each statement, and the PDF it renders: what a correction elsewhere must not change."""
    return {run: (frozen_state(run), (await client.get(f"/api/weg-settlements/{run}/pdf")).content) for run in runs}


@pytest.mark.asyncio
async def test_a_year_that_a_later_statement_caught_a_payment_up_from_is_corrected_and_the_cost_is_charged_once(
        client_a_admin, m4_seed):
    """2023 and 2024 finalized, the bank line of 28.12.2023 (1.200,00 €) assigned afterwards, 2025 finalized: it caught the line up.

    By hand: 2025 charges 7.000,00 + 1.200,00 = 8.200,00 €. The correction of 2024 finds 2023 closed without the line and nothing
    before it charged: it charges 1.200,00 € (the 8.200,00 € of 2025, after it, are not charged before it). Corrected, 2025 finds
    the line charged by 2024 and charges 7.000,00 €: 0,00 + 1.200,00 + 0,00 = 1.200,00 € for the cost of 1.200,00 €.
    """
    runs, cost, finalized_2025 = await three_years(client_a_admin, m4_seed)
    assert Decimal(finalized_2025["total_cost"]) == GIRO_PAID + Decimal("1200.00") and charged_by(runs[2025], cost) == Decimal("1200.00")
    frozen = await frozen_bytes(client_a_admin, runs.values())
    correction = await correct(client_a_admin, runs[2024])
    computed = await compute(client_a_admin, m4_seed, correction)
    assert computed.status_code == 200, computed.text
    assert Decimal(computed.json()["total_cost"]) == Decimal("1200.00")
    # The units hold 600 and 400 of 1.000 MEA: 720,00 € and 480,00 € of the 1.200,00 €.
    shares = {owner["owner_profile_id"]: Decimal(owner["owner_cost_total"]) for owner in computed.json()["owner_results"]}
    assert shares == {str(m4_seed["owner_a"]): Decimal("720.00"), str(m4_seed["owner_b"]): Decimal("480.00")}
    notes = {row["note"] for row in computed.json()["lines"] if row["line_type"] == "COST" and row["total_amount"] == "1200.00"}
    assert notes == {"gezahlt am 28.12.2023"}
    finalized = await compute(client_a_admin, m4_seed, correction, action="finalize")
    assert finalized.status_code == 200, finalized.text
    position = position_of(correction, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"], position["evidence_dates"]) == (
        "0.00", "1200.00", "0.00", ["2023-12-28"])
    # The statements that are frozen stay as they are, whatever was corrected beside them.
    assert await frozen_bytes(client_a_admin, runs.values()) == frozen
    # Corrected, 2025 finds the line charged by 2024 and no longer charges it: once in 2023 to 2025.
    correction_2025 = await correct(client_a_admin, runs[2025])
    recomputed = await compute(client_a_admin, m4_seed, correction_2025)
    assert recomputed.status_code == 200, recomputed.text
    assert Decimal(recomputed.json()["total_cost"]) == GIRO_PAID
    assert (await compute(client_a_admin, m4_seed, correction_2025, action="finalize")).status_code == 200
    assert [charged_by(run, cost) for run in (runs[2023], correction, correction_2025)] == [
        Decimal("0.00"), Decimal("1200.00"), Decimal("0.00")]
    assert await frozen_bytes(client_a_admin, runs.values()) == frozen


@pytest.mark.asyncio
async def test_recomputing_the_later_year_keeps_the_caught_up_amount_until_the_correction_of_the_earlier_one_is_finalized(
        client_a_admin, m4_seed):
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    correction_2024 = await correct(client_a_admin, runs[2024])
    assert (await compute(client_a_admin, m4_seed, correction_2024)).status_code == 200
    # The correction of 2024 is a draft: 2024 as finalized stands, and it left the line out. 2025 recomputed still charges it.
    correction_2025 = await correct(client_a_admin, runs[2025])
    open_year = await compute(client_a_admin, m4_seed, correction_2025)
    assert open_year.status_code == 200, open_year.text
    assert Decimal(open_year.json()["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    # Finalizing 2025 waits for the correction of the year before; once 2024 is corrected the line is its own.
    assert (await compute(client_a_admin, m4_seed, correction_2025, action="finalize")).status_code == 409
    assert (await compute(client_a_admin, m4_seed, correction_2024, action="finalize")).status_code == 200
    settled = await compute(client_a_admin, m4_seed, correction_2025)
    assert Decimal(settled.json()["total_cost"]) == GIRO_PAID


@pytest.mark.asyncio
async def test_a_correction_of_a_correction_of_that_year_takes_the_line_once_as_well(client_a_admin, m4_seed):
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    first = await correct(client_a_admin, runs[2024])
    assert (await compute(client_a_admin, m4_seed, first, action="finalize")).status_code == 200
    second = await correct(client_a_admin, first)
    redone = await compute(client_a_admin, m4_seed, second)
    assert redone.status_code == 200, redone.text
    assert Decimal(redone.json()["total_cost"]) == Decimal("1200.00")
    assert (await compute(client_a_admin, m4_seed, second, action="finalize")).status_code == 200
    assert (charged_by(first, cost), charged_by(second, cost)) == (Decimal("1200.00"), Decimal("1200.00"))


@pytest.mark.asyncio
async def test_the_year_of_the_line_corrected_charges_it_as_its_own_payment(client_a_admin, m4_seed):
    """The line is dated 28.12.2023: the corrected 2023 charges it as paid in 2023 (nothing is before it), 1.200,00 €."""
    runs, cost, _ = await three_years(client_a_admin, m4_seed)
    correction = await correct(client_a_admin, runs[2023])
    computed = await compute(client_a_admin, m4_seed, correction)
    assert computed.status_code == 200, computed.text
    assert Decimal(computed.json()["total_cost"]) == Decimal("1200.00")
    assert (await compute(client_a_admin, m4_seed, correction, action="finalize")).status_code == 200
    position = position_of(correction, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"]) == ("1200.00", "0.00", "0.00")


@pytest.mark.asyncio
async def test_part_payments_of_two_closed_years_are_charged_once_by_the_corrected_year(client_a_admin, m4_seed):
    """700,00 € on 28.12.2023 and 500,00 € on 04.03.2024 of a cost of 1.200,00 €, both assigned after 2023 and 2024 were finalized.

    2025 caught both up (1.200,00 €). The correction of 2024 catches the 700,00 € of closed 2023 up and pays the 500,00 € of its
    own period: 1.200,00 €, not 2.400,00 €.
    """
    runs, cost, finalized = await three_years(client_a_admin, m4_seed, lines=(("700.00", LATE), ("500.00", date(2024, 3, 4))))
    assert Decimal(finalized["total_cost"]) == GIRO_PAID + Decimal("1200.00")
    correction = await correct(client_a_admin, runs[2024])
    computed = await compute(client_a_admin, m4_seed, correction)
    assert computed.status_code == 200, computed.text
    assert Decimal(computed.json()["total_cost"]) == Decimal("1200.00")
    assert (await compute(client_a_admin, m4_seed, correction, action="finalize")).status_code == 200
    position = position_of(correction, cost)
    assert (position["paid_in_period"], position["caught_up"], position["charged_before"]) == ("500.00", "700.00", "0.00")


@pytest.mark.asyncio
async def test_a_second_cost_of_the_year_that_its_statement_charged_is_not_charged_again_by_the_correction(client_a_admin, m4_seed):
    """Hausmeister 800,00 € paid 15.11.2023 and charged by 2023, beside the late 1.200,00 €: the corrected 2024 charges 1.200,00 €."""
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
    computed = await compute(client_a_admin, m4_seed, correction)
    assert computed.status_code == 200, computed.text
    assert Decimal(computed.json()["total_cost"]) == Decimal("1200.00")
    assert (await compute(client_a_admin, m4_seed, correction, action="finalize")).status_code == 200
    assert (charged_by(correction, other), charged_by(correction, cost)) == (Decimal("0.00"), Decimal("1200.00"))
    assert charged_by(run_2023, other) == Decimal("800.00")


@pytest.mark.asyncio
async def test_a_line_assigned_after_the_later_year_was_finalized_is_taken_by_the_correction_and_not_again_by_the_year_after(
        client_a_admin, m4_seed):
    """No later statement charged the line (2025 was finalized before it was assigned): the correction of 2024 takes it, and
    the statement of 2026, which finds it charged by the corrected 2024, takes nothing: 1.200,00 € once."""
    runs = {year: (await finalized_year(client_a_admin, m4_seed, year))[0] for year in (2023, 2024, 2025)}
    cost = add_cost(m4_seed, "1200.00", invoice="2023-12-01", start="2023-12-01", end="2023-12-31", number="RE-GARTEN-2023",
                    paid=[("1200.00", LATE)])
    correction = await correct(client_a_admin, runs[2024])
    computed = await compute(client_a_admin, m4_seed, correction)
    assert computed.status_code == 200 and Decimal(computed.json()["total_cost"]) == Decimal("1200.00"), computed.text
    assert (await compute(client_a_admin, m4_seed, correction, action="finalize")).status_code == 200
    next_year = await compute(client_a_admin, m4_seed, await draft(client_a_admin, m4_seed, year=2026))
    assert next_year.status_code == 200, next_year.text
    assert Decimal(next_year.json()["total_cost"]) == Decimal("0.00") and cost
