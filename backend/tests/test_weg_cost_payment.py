"""The WEG Jahresabrechnung charges a cost in the year it was paid (#903, engine m4.15.0).

Evidence of a cost is an assigned outgoing bank line on a community account; a cost without one blocks
the calculation until the manager assigns a line or declares the payment on the draft. Expected amounts
are computed by hand: the seed charges Gartenpflege 4.000,00 and Verwalter 3.000,00, each paid on
03.06.2025 from the Girokonto, so a statement of 2025 starts at 7.000,00.
"""
from __future__ import annotations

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


async def draft(client, seed, plan_id=None):
    plan_id = plan_id or await _create_and_finalize_plan(client, seed)
    run = await client.post("/api/weg-settlements", json={"property_id": seed["property"], "economic_plan_id": plan_id,
                                                          "period_start": "2025-01-01", "period_end": "2025-12-31"})
    assert run.status_code == 201, run.text
    return run.json()["id"]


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
    assert pdf.status_code == 200 and finalized.json()["engine_version"] == "m4.15.0"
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
    charge = frozen[uuid.UUID(cost)]
    assert (charge.legacy, charge.charged, charge.declared, charge.reserve_deducted) == (
        False, Decimal("1200.00"), Decimal("700.00"), Decimal("0.00"))
    # A statement of the same period is not "before" it.
    assert uuid.UUID(cost) not in await repo.frozen_charges(
        uuid.UUID(m4_seed["property"]), None, date(2025, 6, 1), date(2026, 5, 31), current)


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


@pytest.mark.no_db
def test_a_statement_is_legacy_when_its_engine_is_older_than_the_payment_year_rule():
    from app.repositories.weg_cost_payment_repo import engine_before_payment_year as older

    assert [older(v) for v in ("m4.14.0", "m4.1.0", "m3.9.0", "m4.14", None, "", "x")] == [True] * 7
    assert [older(v) for v in ("m4.15.0", "m4.15", "m4.15.1", "m4.16.0", "m5.0.0")] == [False] * 5
