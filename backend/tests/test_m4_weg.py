"""M4 WEG tests -- persistence, RLS, immutability, atomic finalize, and the M4
exit (Wirtschaftsplan + WEG-Jahresabrechnung with hand-checked Abrechnungsspitze
+ Vermoegensbericht, all as PDF; amounts consistent).

Uses the same fixtures as M0-M3. The engine math itself is proven in
tests/engine/ (Golden + property-based); here we prove the DB invariants and the
full create->compute->finalize->PDF path through the real service + API.
"""

from __future__ import annotations

import os
import psycopg2
import uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal

from tests.weg_statement import statement_block
from tests.weg_record_clock import at, clock as clock
from tests.cost_evidence import pay_cost_sync
from tests.financial_coverage_helpers import attest_fixture, finalize_weg_fixture, weg_values, reserve_evidence
import pytest
from sqlalchemy import text

SYNC_URL = os.environ.get(
    "HV_DATABASE_URL_SYNC",
    "postgresql://app_migrator:migrator_secret@localhost:5433/hausverwaltung",
)


@pytest.mark.asyncio
@pytest.mark.parametrize('day', [0, 29, 30, 31])
async def test_new_plan_refuses_due_days_outside_one_through_twenty_eight(client_a_admin, m4_seed, day):
    response = await client_a_admin.post('/api/economic-plans', json={
        'property_id': m4_seed['property'], 'plan_year': 2026, 'monthly_due_day': day})
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('due_input', [{}, {'monthly_due_day': None}])
async def test_new_plan_defaults_an_omitted_or_null_due_day_to_one(client_a_admin, m4_seed, due_input):
    response = await client_a_admin.post('/api/economic-plans', json={
        'property_id': m4_seed['property'], 'plan_year': 2026, **due_input})
    assert response.status_code == 201, response.text
    assert response.json()['monthly_due_day'] == 1


@pytest.mark.parametrize('day', range(1, 29))
def test_new_plan_accepts_each_resolved_due_day(day):
    from app.api.economic_plans import EconomicPlanCreate

    assert EconomicPlanCreate(property_id=str(uuid.uuid4()), plan_year=2026,
        monthly_due_day=day).monthly_due_day == day


@pytest.mark.parametrize('day', [0, 29, 30, 31])
def test_plan_request_refuses_due_days_outside_one_through_twenty_eight(day):
    from pydantic import ValidationError
    from app.api.economic_plans import EconomicPlanCreate

    with pytest.raises(ValidationError):
        EconomicPlanCreate(property_id=str(uuid.uuid4()), plan_year=2026, monthly_due_day=day)


@pytest.mark.asyncio
async def test_historical_null_plan_keeps_its_frozen_payload_and_pdf_while_defaulting_to_first(
    client_a_admin, m4_seed,
):
    # NULL is the original API default and remains a valid frozen historical value.
    plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed, legacy_due_day=None)
    before = (await client_a_admin.get(f'/api/economic-plans/{plan_id}')).json()
    pdf_before = (await client_a_admin.get(f'/api/economic-plans/{plan_id}/pdf')).content
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT monthly_due_day, snapshot_payload, snapshot_sha256 FROM economic_plan WHERE id=%s', (plan_id,))
        frozen_before = cursor.fetchone()
    result = await client_a_admin.get(f"/api/payments/mietkonto/unit/{m4_seed['u1']}", params={
        'economic_plan_id': plan_id, 'period_start': '2025-03-01', 'period_end': '2025-03-31',
        'as_of': '2025-03-02'})
    assert result.status_code == 200, result.text
    assert result.json()['open_items'][0]['due_date'] == '2025-03-03'
    assert result.json()['due_balance'] == '0.00'
    assert (await client_a_admin.get(f'/api/economic-plans/{plan_id}')).json() == before
    assert (await client_a_admin.get(f'/api/economic-plans/{plan_id}/pdf')).content == pdf_before
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT monthly_due_day, snapshot_payload, snapshot_sha256 FROM economic_plan WHERE id=%s', (plan_id,))
        assert cursor.fetchone() == frozen_before


@pytest.mark.asyncio
@pytest.mark.parametrize('day', [29, 30, 31])
@pytest.mark.parametrize('year,month,last,cutoff,due', [
    (2025, '07', 31, '2025-07-28', None),
    (2025, '02', 28, '2025-02-27', '2025-02-28'),
    (2026, '02', 28, '2026-03-01', '2026-03-02'),
])
async def test_historical_explicit_due_days_remain_frozen_with_the_approved_month_end_rule(
    client_a_admin, m4_seed, day, year, month, last, cutoff, due,
):
    plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed, legacy_due_day=day, plan_year=year)
    before = (await client_a_admin.get(f'/api/economic-plans/{plan_id}')).json()
    pdf_before = (await client_a_admin.get(f'/api/economic-plans/{plan_id}/pdf')).content
    response = await client_a_admin.get(f"/api/payments/mietkonto/unit/{m4_seed['u1']}", params={
        'economic_plan_id': plan_id, 'period_start': f'{year}-{month}-01', 'period_end': f'{year}-{month}-{last}',
        'as_of': cutoff})
    assert response.status_code == 200, response.text
    assert response.json()['open_items'][0]['due_date'] == (due or f'{year}-{month}-{min(day, last)}')
    assert response.json()['due_balance'] == '0.00'
    assert (await client_a_admin.get(f'/api/economic-plans/{plan_id}')).json() == before
    assert before['monthly_due_day'] == day
    assert (await client_a_admin.get(f'/api/economic-plans/{plan_id}/pdf')).content == pdf_before


# ===========================================================================
# Seed: a WEG (org_a) -- 2 units MEA 600/400, two owners; cost entries from
# three spheres (umlagefaehig / nicht umlagefaehig / Erhaltungsruecklage).
# Mirrors engine Golden 2/3 so the Abrechnungsspitze is hand-checkable.
# ===========================================================================
def _add_cost(cur, org, property_id, user_id, code, gross, owner_key="MEA", *, paid=True):
    """One confirmed cost of 2025 in the category `code`; `paid` adds the outgoing bank line of the year."""
    ce = uuid.uuid4()
    cur.execute("SELECT id FROM cost_category WHERE code=%s AND plan_version=1", (code,))
    category = cur.fetchone()[0]
    cur.execute(
        "INSERT INTO cost_entry (id, organization_id, property_id, cost_category_id, cost_category_plan_version, "
        "invoice_date, service_period_from, service_period_to, gross_amount, owner_distribution_key, "
        "tenant_distribution_key, tenant_apportionable, status, source, confirmed_at, confirmed_by) "
        "VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,'confirmed','MANUAL',now(),%s)",
        (str(ce), str(org), str(property_id), str(category), date(2025, 6, 1), date(2025, 1, 1), date(2025, 12, 31),
         gross, owner_key, "MEA", "NICHT_UMLAGEFAEHIG", str(user_id)),
    )
    if paid:
        # The statement charges a cost in the year it was paid (#903).
        pay_cost_sync(cur, ce)
    return ce


def _seed_weg(seed_data, paid=True, iban=None):
    import psycopg2

    org = str(seed_data["org_a_id"])
    ids = {
        "property": uuid.uuid4(),
        "u1": uuid.uuid4(),
        "u2": uuid.uuid4(),
        "person_a": uuid.uuid4(),
        "person_b": uuid.uuid4(),
        "owner_a": uuid.uuid4(),
        "owner_b": uuid.uuid4(),
        "bank_giro": uuid.uuid4(),
        "bank_ruecklage": uuid.uuid4(),
    }

    conn = psycopg2.connect(SYNC_URL)
    conn.autocommit = False
    try:
        cur = conn.cursor()

        cur.execute(
            "INSERT INTO property (id, organization_id, name, management_type) VALUES (%s,%s,%s,%s)",
            (str(ids["property"]), org, "WEG Hauptstrasse 5", "WEG"),
        )
        # Units: U1 MEA 600, U2 MEA 400.
        for uid, num, mea in [(ids["u1"], "1", 600), (ids["u2"], "2", 400)]:
            cur.execute(
                "INSERT INTO unit (id, organization_id, property_id, number, usage_type, area, heated_area, mea) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (str(uid), org, str(ids["property"]), num, "WOHNUNG", mea, mea, mea),
            )
        # Two owners, one per unit, whole period.
        for pid, oid, first, uid in [
            (ids["person_a"], ids["owner_a"], "Anton", ids["u1"]),
            (ids["person_b"], ids["owner_b"], "Berta", ids["u2"]),
        ]:
            cur.execute(
                "INSERT INTO person (id, organization_id, first_name, last_name) VALUES (%s,%s,%s,%s)",
                (str(pid), org, first, "Eigentuemer"),
            )
            cur.execute(
                "INSERT INTO owner_profile (id, organization_id, person_id) VALUES (%s,%s,%s)",
                (str(oid), org, str(pid)),
            )
            cur.execute(
                "INSERT INTO ownership_history (id, organization_id, unit_id, owner_profile_id, valid_from, mea_share) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (str(uuid.uuid4()), org, str(uid), str(oid), date(2000, 1, 1), None),
            )

        # Bank accounts (model anchor; manual balances captured at report time). Only the Girokonto takes an `iban`: a
        # LAUFEND account needs one in an organization import, and it cannot be given later once a bank line uses it.
        for bid, atype, label, account_iban in [
            (ids["bank_giro"], "LAUFEND", "Girokonto", iban),
            (ids["bank_ruecklage"], "RUECKLAGE", "Ruecklagenkonto", None),
        ]:
            cur.execute(
                "INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (str(bid), org, str(ids["property"]), atype, label, account_iban),
            )

        # Cost entries (active chain) for 2025. Owner sphere reads
        # owner_distribution_key (here MEA for all). Three spheres:
        #   Gartenpflege 4000 UMLAGEFAEHIG ; Verwalter 3000 NICHT_UMLAGEFAEHIG ;
        #   Ruecklagen-Zufuehrung 6000 (ERHALTUNGSRUECKLAGE, reserve_relevant).
        def add_cost(code, gross, owner_key="MEA"):
            return _add_cost(cur, org, ids["property"], seed_data["user_a_admin_id"], code, gross, owner_key,
                             paid=paid and code != "ERHALTUNGSRUECKLAGE")

        ids["ce_garten"] = add_cost("GARTENPFLEGE", Decimal("4000.00"))
        ids["ce_verwalter"] = add_cost("WEG_VERWALTERKOSTEN", Decimal("3000.00"))
        ids["ce_ruecklage"] = add_cost("ERHALTUNGSRUECKLAGE", Decimal("6000.00"))

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {**seed_data, **{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in ids.items()}}


@pytest.fixture
def m4_seed(seed_data):
    return _seed_weg(seed_data)


@pytest.fixture
def m4_withdrawal_seed(m4_seed):
    # A reserve-classified receipt covers 8,000 without changing owner costs.
    receipt = previous_cost({**m4_seed, 'ce_garten': m4_seed['ce_ruecklage']}, '8000.00')
    return {**m4_seed, 'ce_garten': str(receipt)}


async def _create_and_finalize_plan(client, m4_seed, reserve="6000.00", *, legacy_due_day=..., plan_year=2025,
                                    administration="3000.00"):
    """Create + finalize a Wirtschaftsplan with the two owners' MEA shares."""
    resp = await client.post("/api/economic-plans", json={
        "property_id": m4_seed["property"],
        "plan_year": plan_year,
        "period_start": f"{plan_year}-01-01",
        "period_end": f"{plan_year}-12-31",
    })
    assert resp.status_code == 201, resp.text
    plan_id = resp.json()["id"]
    if legacy_due_day is not ...:
        with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute('UPDATE economic_plan SET monthly_due_day=%s WHERE id=%s', (legacy_due_day, plan_id))
    # Defaults: Gartenpflege 4000 + Verwalter 3000 = 7000 cost; reserve 6000.
    body = {
        "planned_costs": [
            {"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "4000.00", "cost_group": "UMLAGEFAEHIG"},
            {"category_code": "WEG_VERWALTERKOSTEN", "label": "Verwalter", "planned_amount": administration, "cost_group": "NICHT_UMLAGEFAEHIG"},
        ],
        "reserve_contribution_total": reserve,
    }
    await attest_fixture(client, "economic_plan", plan_id, body)
    resp = await client.post(f"/api/economic-plans/{plan_id}/finalize", json=body)
    assert resp.status_code == 200, resp.text
    return plan_id


@pytest.mark.asyncio
@pytest.mark.parametrize("route, table", [
    ("economic-plans", "economic_plan"),
    ("weg-settlements/asset-reports", "settlement_run"),
    ("weg-settlements", "settlement_run"),
])
@pytest.mark.parametrize("field", ["property_id", "management_mandate_id"])
async def test_foreign_and_unknown_parents_create_no_financial_draft(
    client_a_admin, client_b_admin, m4_seed, migrator_session, field, route, table,
):
    body = {"property_id": m4_seed["property"], "plan_year": 2025,
            "period_start": "2025-01-01", "period_end": "2025-12-31"}
    if route != "economic-plans":
        body.pop("plan_year")
    client = client_b_admin if field == "property_id" else client_a_admin
    foreign = m4_seed["property"] if field == "property_id" else m4_seed["mandate_b_id"]
    if route == "weg-settlements":
        plan = await client_a_admin.post("/api/economic-plans", json={
            "property_id": m4_seed["property"], "plan_year": 2025,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert plan.status_code == 201, plan.text
        body["economic_plan_id"] = plan.json()["id"]
        client = client_a_admin
        if field == "property_id":
            property_response = await client_b_admin.post("/api/properties", json={
                "name": "Foreign WEG parent", "management_type": "WEG",
            })
            assert property_response.status_code == 201, property_response.text
            foreign = property_response.json()["id"]
    before = await migrator_session.scalar(text(f"SELECT count(*) FROM {table}"))
    responses = []
    expected_status = 422 if route == "weg-settlements" and field == "property_id" else 404
    for parent in (foreign, uuid.uuid4()):
        response = await client.post(f"/api/{route}", json=body | {field: str(parent)})
        assert response.status_code == expected_status, response.text
        responses.append(response.json())
    assert responses[0] == responses[1]
    assert await migrator_session.scalar(text(f"SELECT count(*) FROM {table}")) == before


# T54: prior-year actuals are a proposal, never a computation or finalization.
@pytest.fixture
def previous_world(seed_data):
    return _seed_weg(seed_data)


def previous_request(world, **changes):
    return {"property_id": world["property"], "plan_year": 2026, **changes}


async def previous_preview(api, world, **changes):
    response = await api.post("/api/economic-plans/previous/preview", json=previous_request(world, **changes))
    assert response.status_code == 200, response.text
    return response.json()


def previous_adoption(world, preview, **changes):
    return {**previous_request(world), "expected_source_digest": preview["source_digest"],
            "planned_costs": preview["planned_costs"],
            "reserve_contribution_total": preview["reserve_contribution_total"], **changes}


@pytest.mark.asyncio
async def test_previous_preview_exact_categories_reserve_and_no_writes(client_a_admin, previous_world):
    api, w = client_a_admin, previous_world
    before = (await api.get("/api/economic-plans")).json()
    sources = (await api.get("/api/cost-entries")).json()
    preview = await previous_preview(api, w)
    assert preview["source_year"] == 2025 and preview["plan_year"] == 2026
    assert preview["period_start"] == "2025-01-01" and preview["period_end"] == "2025-12-31"
    rows = {r["category_code"]: r for r in preview["planned_costs"]}
    assert set(rows) == {"GARTENPFLEGE", "WEG_VERWALTERKOSTEN"}
    assert Decimal(rows["GARTENPFLEGE"]["planned_amount"]) == Decimal("4000.00")
    assert rows["GARTENPFLEGE"]["cost_group"] == "UMLAGEFAEHIG"
    assert Decimal(rows["WEG_VERWALTERKOSTEN"]["planned_amount"]) == Decimal("3000.00")
    assert rows["WEG_VERWALTERKOSTEN"]["cost_group"] == "NICHT_UMLAGEFAEHIG"
    assert all(r["category_id"] and r["distribution_key"] == "MEA" for r in rows.values())
    assert Decimal(preview["reserve_contribution_total"]) == Decimal("6000.00")
    assert len(preview["source_digest"]) == 64
    assert (await api.get("/api/economic-plans")).json() == before
    assert (await api.get("/api/cost-entries")).json() == sources


@pytest.mark.asyncio
async def test_previous_create_retains_editable_draft_inputs_and_reload(client_a_admin, previous_world):
    api, w = client_a_admin, previous_world
    preview = await previous_preview(api, w)
    body = previous_adoption(w, preview)
    body["planned_costs"][0]["planned_amount"] = "4123.45"
    body["reserve_contribution_total"] = "6500.00"
    created = await api.post("/api/economic-plans/previous", json=body)
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["status"] == "draft" and draft["snapshot_sha256"] is None
    assert draft["plan_year"] == 2026 and draft["period_start"] == "2026-01-01"
    assert draft["period_end"] == "2026-12-31" and not draft["lines"]
    assert draft["draft_inputs"]["planned_costs"] == body["planned_costs"]
    assert Decimal(draft["draft_inputs"]["reserve_contribution_total"]) == Decimal("6500.00")
    assert (await api.get(f"/api/economic-plans/{draft['id']}")).json() == draft
    assert (await api.get(f"/api/economic-plans/{draft['id']}/pdf")).status_code == 409


@pytest.mark.asyncio
async def test_previous_stale_basis_creates_no_draft(client_a_admin, previous_world):
    api, w = client_a_admin, previous_world
    preview = await previous_preview(api, w)
    before = (await api.get("/api/economic-plans")).json()
    response = await api.post("/api/economic-plans/previous", json=previous_adoption(
        w, preview, expected_source_digest="0" * 64))
    assert response.status_code == 409, response.text
    assert (await api.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
async def test_previous_foreign_property_is_not_disclosed(client_b_admin, previous_world):
    response = await client_b_admin.post("/api/economic-plans/previous/preview", json=previous_request(previous_world))
    assert response.status_code == 404, response.text


@pytest.mark.asyncio
async def test_previous_readonly_cannot_prepare_or_adopt(client_a_readonly, previous_world):
    body = previous_request(previous_world)
    assert (await client_a_readonly.post("/api/economic-plans/previous/preview", json=body)).status_code == 403
    body.update(expected_source_digest="0" * 64, planned_costs=[], reserve_contribution_total="0.00")
    assert (await client_a_readonly.post("/api/economic-plans/previous", json=body)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("year", [0, 1, 10000, 2026.5, "2026"])
async def test_previous_invalid_target_year_rejected(client_a_admin, previous_world, year):
    response = await client_a_admin.post("/api/economic-plans/previous/preview", json=previous_request(previous_world, plan_year=year))
    assert response.status_code == 422, response.text


def previous_cost(world, amount, *, status="confirmed", start="2025-01-01", end="2025-12-31", invoice="2025-06-01", category=None):
    import psycopg2
    key = uuid.uuid4()
    with psycopg2.connect(SYNC_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,
                cost_category_plan_version,invoice_date,service_period_from,service_period_to,gross_amount,
                owner_distribution_key,tenant_distribution_key,tenant_apportionable,status,source,confirmed_at,confirmed_by)
                SELECT %s,organization_id,property_id,COALESCE(%s::uuid,cost_category_id),cost_category_plan_version,%s,%s,%s,%s,
                'MEA','MEA','NICHT_UMLAGEFAEHIG',%s,'MANUAL',
                CASE WHEN %s='confirmed' THEN now() END,CASE WHEN %s='confirmed' THEN confirmed_by END
                FROM cost_entry WHERE id=%s""", (str(key), str(category) if category else None, invoice, start, end, Decimal(amount), status, status, status, world["ce_garten"]))
    return key


@pytest.mark.asyncio
async def test_previous_current_signed_and_period_prorated_sources(client_a_admin, previous_world):
    import psycopg2
    w = previous_world
    previous_cost(w, "-20.05")
    previous_cost(w, "365.00", start="2024-07-01", end="2025-06-30", invoice="2026-06-01")
    old = previous_cost(w, "111.11")
    replacement = previous_cost(w, "222.22")
    previous_cost(w, "999.00", status="needs_review")
    previous_cost(w, "777.00", start="2024-01-01", end="2024-12-31")
    previous_cost(w, "888.00", start="2026-01-01", end="2026-12-31")
    with psycopg2.connect(SYNC_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("UPDATE cost_entry SET superseded_by_id=%s WHERE id=%s", (str(replacement), str(old)))
    preview = await previous_preview(client_a_admin, w)
    rows = {r["category_code"]: r for r in preview["planned_costs"]}
    assert Decimal(rows["GARTENPFLEGE"]["planned_amount"]) == Decimal("4383.17")
    assert Decimal(rows["WEG_VERWALTERKOSTEN"]["planned_amount"]) == Decimal("3000.00")
    assert Decimal(preview["reserve_contribution_total"]) == Decimal("6000.00")


@pytest.mark.asyncio
async def test_previous_actual_source_change_invalidates_digest(client_a_admin, previous_world):
    api, w = client_a_admin, previous_world
    old = await previous_preview(api, w)
    before = (await api.get("/api/economic-plans")).json()
    previous_cost(w, "1.00")
    response = await api.post("/api/economic-plans/previous", json=previous_adoption(w, old))
    assert response.status_code == 409, response.text
    assert (await api.get("/api/economic-plans")).json() == before
    fresh = await previous_preview(api, w)
    assert fresh["source_digest"] != old["source_digest"]
    assert Decimal(next(r for r in fresh["planned_costs"] if r["category_code"] == "GARTENPFLEGE")["planned_amount"]) == Decimal("4001.00")


@pytest.mark.asyncio
@pytest.mark.parametrize("amount,expected", [("-4000.00", 200), ("-5000.00", 422)])
async def test_previous_zero_is_preserved_negative_net_is_not_clipped(client_a_admin, previous_world, amount, expected):
    previous_cost(previous_world, amount)
    response = await client_a_admin.post("/api/economic-plans/previous/preview", json=previous_request(previous_world))
    assert response.status_code == expected, response.text
    if expected == 200:
        row = next(row for row in response.json()["planned_costs"] if row["category_code"] == "GARTENPFLEGE")
        assert Decimal(row["planned_amount"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_previous_empty_source_does_not_manufacture_zero_plan(client_a_admin, previous_world):
    before = (await client_a_admin.get("/api/economic-plans")).json()
    response = await client_a_admin.post("/api/economic-plans/previous/preview", json=previous_request(previous_world, plan_year=2028))
    assert response.status_code == 422, response.text
    assert (await client_a_admin.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
async def test_previous_late_failure_rolls_back_new_draft(client_a_admin, previous_world, monkeypatch):
    from fastapi import HTTPException
    from app.repositories.audit_repo import AuditRepository
    api, w = client_a_admin, previous_world
    preview = await previous_preview(api, w)
    before = (await api.get("/api/economic-plans")).json()
    original = AuditRepository.create
    calls = []

    async def fail_after_insert(self, event):
        if event.entity_type == "economic_plan":
            calls.append(event.entity_id)
            raise HTTPException(422, "Im Test abgelehnt.")
        return await original(self, event)

    monkeypatch.setattr(AuditRepository, "create", fail_after_insert)
    response = await api.post("/api/economic-plans/previous", json=previous_adoption(w, preview))
    assert response.status_code == 422 and len(calls) == 1, response.text
    assert (await api.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
async def test_previous_edited_values_compute_without_changing_final_original(client_a_admin, previous_world):
    api, w = client_a_admin, previous_world
    old_id = await _create_and_finalize_plan(api, w)
    original = (await api.get(f"/api/economic-plans/{old_id}")).json()
    original_pdf = await api.get(f"/api/economic-plans/{old_id}/pdf")
    assert original_pdf.status_code == 200 and original_pdf.content.startswith(b"%PDF")
    preview = await previous_preview(api, w)
    adopted = previous_adoption(w, preview)
    next(row for row in adopted["planned_costs"] if row["category_code"] == "GARTENPFLEGE")["planned_amount"] = "4100.25"
    adopted["reserve_contribution_total"] = "6500.00"
    response = await api.post("/api/economic-plans/previous", json=adopted)
    assert response.status_code == 201, response.text
    draft = response.json()
    inputs = draft["draft_inputs"]
    assert (await api.post(f"/api/economic-plans/{draft['id']}/compute", json=inputs)).status_code == 422
    # The detail editor can submit more precision than the initial adoption form.
    next(row for row in inputs["planned_costs"] if row["category_code"] == "GARTENPFLEGE")["planned_amount"] = "4100.251"
    await attest_fixture(api, "economic_plan", draft["id"], inputs)
    computed = await api.post(f"/api/economic-plans/{draft['id']}/compute", json=inputs)
    assert computed.status_code == 200, computed.text
    reopened = await api.get(f"/api/economic-plans/{draft['id']}")
    assert reopened.status_code == 200, reopened.text
    for response in (computed, reopened):
        row = next(row for row in response.json()["draft_inputs"]["planned_costs"] if row["category_code"] == "GARTENPFLEGE")
        assert row["planned_amount"] == "4100.251"
    owner_lines = [line for line in computed.json()["lines"] if line["line_type"] == "OWNER_ADVANCE"]
    assert sorted(Decimal(line["planned_amount"]) for line in owner_lines) == [Decimal("5440.10"), Decimal("8160.15")]
    assert (await api.get(f"/api/economic-plans/{old_id}")).json() == original
    assert (await api.get(f"/api/economic-plans/{old_id}/pdf")).content == original_pdf.content


from tests.test_financial_scope_boundary import worker_tenant as worker_tenant, scope_seed as scope_seed  # noqa: E402,F401


def previous_plan_count(ids):
    import psycopg2
    with psycopg2.connect(SYNC_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM economic_plan WHERE organization_id=%s AND property_id=%s",
                           (str(ids["org"]), str(ids["property"])))
            return cursor.fetchone()[0]


async def previous_scoped_fixture(session, seed):
    from sqlalchemy import text
    from tests.test_property_year_report import fixture, cost, ready
    from tests.test_scoped_account_statements import mutate
    ids = await fixture(session, seed, management_type="WEG", scope_type="WEG",
                        start="2025-01-01", end="2025-12-31")
    await cost(session, ids, "100.00")
    await cost(session, ids, "25.00")
    await ready(session, ids)
    ids["target"] = uuid.uuid4()
    await mutate(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,
        label,valid_from,valid_to,whole_property,origin,created_by)
        VALUES (:target,:org,:property,'WEG','Next year plan','2026-01-01','2026-12-31',true,'REVIEWED',:actor)"""), ids)
    await mutate(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:target,:clerk,ARRAY['read','prepare'],:actor,'Explicit next-year plan preparation')"""), ids)
    return ids


def previous_scoped_request(ids):
    return {"property_id": str(ids["property"]), "plan_year": 2026,
            "source_accounting_scope_id": str(ids["scope"]), "accounting_scope_id": str(ids["target"])}


@pytest.mark.asyncio
async def test_previous_independent_read_and_prepare_year_scopes(migrator_session, scope_seed):
    from tests.test_property_year_report import client
    ids = await previous_scoped_fixture(migrator_session, scope_seed)
    body = previous_scoped_request(ids)
    async with client(ids) as api:
        response = await api.post("/api/economic-plans/previous/preview", json=body)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert len(preview["planned_costs"]) == 1
        assert Decimal(preview["planned_costs"][0]["planned_amount"]) == Decimal("125.00")
        response = await api.post("/api/economic-plans/previous", json={**body,
            "expected_source_digest": preview["source_digest"], "planned_costs": preview["planned_costs"],
            "reserve_contribution_total": "0.00"})
        assert response.status_code == 201, response.text
        assert response.json()["accounting_scope_id"] == str(ids["target"])
        assert (await api.get(f"/api/economic-plans/{response.json()['id']}")).json() == response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", ["scope", "target"])
async def test_previous_revoked_year_authority_creates_nothing(migrator_session, scope_seed, revoked):
    from sqlalchemy import text
    from tests.test_property_year_report import client
    from tests.test_scoped_account_statements import mutate
    ids = await previous_scoped_fixture(migrator_session, scope_seed)
    body = previous_scoped_request(ids)
    async with client(ids) as api:
        projected = await api.post("/api/economic-plans/previous/preview", json=body)
        assert projected.status_code == 200, projected.text
        preview = projected.json()
    await mutate(text("""UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor
        WHERE organization_id=:org AND scope_id=:revoked AND user_id=:clerk AND revoked_at IS NULL"""),
        {**ids, "revoked": ids[revoked]})
    async with client(ids) as api:
        response = await api.post("/api/economic-plans/previous", json={**body,
            "expected_source_digest": preview["source_digest"], "planned_costs": preview["planned_costs"],
            "reserve_contribution_total": "0.00"})
        assert response.status_code == 404, response.text
    async with client(ids, "actor") as api:
        # Admin has no implicit source grant either; use the actual table only in the test fixture below.
        assert (await api.post("/api/economic-plans/previous/preview", json=body)).status_code == 404
    assert previous_plan_count(ids) == 0


@pytest.mark.asyncio
async def test_previous_waits_for_financial_lock(client_a_admin, previous_world, migrator_session):
    import asyncio
    from sqlalchemy import text
    session, w = migrator_session, previous_world
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                          {"key": f"financial-inputs:{w['org_a_id']}"})
    blocker = await session.scalar(text("SELECT pg_backend_pid()"))
    task = asyncio.create_task(client_a_admin.post("/api/economic-plans/previous/preview", json=previous_request(w)))
    waiting = False
    try:
        for _ in range(200):
            waiting = await session.scalar(text("""SELECT EXISTS(SELECT 1 FROM pg_locks l
                WHERE l.locktype='advisory' AND NOT l.granted
                AND :blocker=ANY(pg_blocking_pids(l.pid)))"""), {"blocker": blocker})
            if waiting or task.done():
                break
            await asyncio.sleep(0.01)
    finally:
        await session.rollback()
    response = await asyncio.wait_for(task, timeout=15)
    assert waiting, "Prior-year proposal must wait for the existing financial-input boundary"
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_previous_parallel_previews_are_equal_and_nonwriting(client_a_admin, previous_world):
    import asyncio
    before = (await client_a_admin.get("/api/economic-plans")).json()
    responses = await asyncio.gather(*(client_a_admin.post("/api/economic-plans/previous/preview",
        json=previous_request(previous_world)) for _ in range(2)))
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    assert (await client_a_admin.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("amount", ["-1.00", "NaN", "1.001", "1000000000000.00"])
async def test_previous_invalid_edited_amount_rolls_back(client_a_admin, previous_world, amount):
    api, w = client_a_admin, previous_world
    preview = await previous_preview(api, w)
    body = previous_adoption(w, preview)
    body["planned_costs"][0]["planned_amount"] = amount
    before = (await api.get("/api/economic-plans")).json()
    response = await api.post("/api/economic-plans/previous", json=body)
    assert response.status_code == 422, response.text
    assert (await api.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("category_id", "00000000-0000-0000-0000-000000000001"),
    ("category_code", "GRUNDSTEUER"), ("cost_group", "NICHT_UMLAGEFAEHIG"), ("distribution_key", "AREA")])
async def test_previous_forged_category_metadata_cannot_be_adopted(client_a_admin, previous_world, field, value):
    api, w = client_a_admin, previous_world
    projected = await previous_preview(api, w)
    body = previous_adoption(w, projected)
    garden = next(row for row in body["planned_costs"] if row["category_code"] == "GARTENPFLEGE")
    garden[field] = value
    before = (await api.get("/api/economic-plans")).json()
    response = await api.post("/api/economic-plans/previous", json=body)
    assert response.status_code == 422, response.text
    assert (await api.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["drop", "duplicate"])
async def test_previous_incomplete_or_duplicate_categories_not_silently_changed(client_a_admin, previous_world, change):
    api, w = client_a_admin, previous_world
    projected = await previous_preview(api, w)
    body = previous_adoption(w, projected)
    if change == "drop":
        body["planned_costs"].pop()
    else:
        body["planned_costs"].append(dict(body["planned_costs"][0]))
    before = (await api.get("/api/economic-plans")).json()
    response = await api.post("/api/economic-plans/previous", json=body)
    assert response.status_code == 422, response.text
    assert (await api.get("/api/economic-plans")).json() == before


@pytest.mark.asyncio
async def test_previous_live_role_downgrade_blocks_stored_preview(migrator_session, scope_seed):
    from sqlalchemy import text
    from tests.test_property_year_report import client
    from tests.test_scoped_account_statements import mutate
    ids = await previous_scoped_fixture(migrator_session, scope_seed)
    body = previous_scoped_request(ids)
    async with client(ids) as api:
        response = await api.post("/api/economic-plans/previous/preview", json=body)
        assert response.status_code == 200, response.text
        projected = response.json()
        await mutate(text("UPDATE membership SET role='READ_ONLY' WHERE organization_id=:org AND user_id=:clerk"), ids)
        assert (await api.post("/api/economic-plans/previous/preview", json=body)).status_code == 403
        response = await api.post("/api/economic-plans/previous", json={**body,
            "expected_source_digest": projected["source_digest"], "planned_costs": projected["planned_costs"],
            "reserve_contribution_total": "0.00"})
        assert response.status_code == 403, response.text
    assert previous_plan_count(ids) == 0


@pytest.mark.asyncio
async def test_previous_inactive_category_fails_whole_proposal(client_a_admin, previous_world):
    import psycopg2
    category = uuid.uuid4()
    with psycopg2.connect(SYNC_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO cost_category(id,plan_version,code,label,cost_group,
                tenant_apportionability_default,owner_billing_relevant_default,
                owner_distribution_key_default,tenant_distribution_key_default,reserve_relevant,is_active)
                VALUES (%s,1,%s,'T54 inactive category','UMLAGEFAEHIG','UMLAGEFAEHIG',true,'MEA','MEA',false,false)""",
                (str(category), "T54_INACTIVE_" + uuid.uuid4().hex[:12]))
    previous_cost(previous_world, "100.00", category=category)
    before = (await client_a_admin.get("/api/economic-plans")).json()
    response = await client_a_admin.post("/api/economic-plans/previous/preview", json=previous_request(previous_world))
    assert response.status_code == 422, response.text
    assert (await client_a_admin.get("/api/economic-plans")).json() == before


# ===========================================================================
# RLS fail-closed + cross-org isolation for economic_plan / economic_plan_line
# ===========================================================================
class TestM4RLSFailClosed:
    @pytest.mark.asyncio
    async def test_no_context_zero_plans(self, app_rw_session):
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id', '', true)"))
        result = await app_rw_session.execute(text("SELECT * FROM economic_plan"))
        assert len(result.fetchall()) == 0

    @pytest.mark.asyncio
    async def test_no_context_zero_plan_lines(self, app_rw_session):
        await app_rw_session.execute(text("SELECT set_config('app.current_org_id', '', true)"))
        result = await app_rw_session.execute(text("SELECT * FROM economic_plan_line"))
        assert len(result.fetchall()) == 0

    @pytest.mark.asyncio
    async def test_insert_foreign_org_plan_rejected(self, app_rw_session, m4_seed):
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_seed["org_b_id"])},
        )
        with pytest.raises(Exception):
            await app_rw_session.execute(
                text(
                    "INSERT INTO economic_plan (id, organization_id, property_id, plan_year, "
                    "period_start, period_end, engine_version) "
                    "VALUES (:id, :org, :prop, 2025, '2025-01-01', '2025-12-31', 'm4.1.0')"
                ),
                {"id": str(uuid.uuid4()), "org": str(m4_seed["org_a_id"]), "prop": m4_seed["property"]},
            )

    @pytest.mark.asyncio
    async def test_cross_org_plan_invisible(self, client_a_admin, client_b_admin, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        # org_b cannot see org_a's plan.
        resp = await client_b_admin.get(f"/api/economic-plans/{plan_id}")
        assert resp.status_code == 404


# ===========================================================================
# RBAC -- READ_ONLY cannot create/finalize; can read.
# ===========================================================================
class TestM4Rbac:
    @pytest.mark.asyncio
    async def test_readonly_cannot_create_plan(self, client_a_readonly, m4_seed):
        resp = await client_a_readonly.post("/api/economic-plans", json={
            "property_id": m4_seed["property"], "plan_year": 2025,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_readonly_cannot_create_weg_run(self, client_a_admin, client_a_readonly, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_readonly.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert resp.status_code == 403


# ===========================================================================
# Immutability of economic_plan (ADR-0003 trigger)
# ===========================================================================
class TestM4PlanImmutability:
    @pytest.mark.asyncio
    @pytest.mark.parametrize('column', ['reserve_contribution_total', 'monthly_due_day'])
    async def test_update_finalized_plan_rejected(self, app_rw_session, m4_seed, client_a_admin, column):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_seed["org_a_id"])},
        )
        with pytest.raises(Exception, match="GoBD|finalized"):
            await app_rw_session.execute(
                text(f"UPDATE economic_plan SET {column} = 3 WHERE id = :id"),
                {"id": plan_id},
            )

    @pytest.mark.asyncio
    async def test_delete_finalized_plan_rejected(self, app_rw_session, m4_seed, client_a_admin):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_seed["org_a_id"])},
        )
        with pytest.raises(Exception, match="GoBD|finalized"):
            await app_rw_session.execute(
                text("DELETE FROM economic_plan WHERE id = :id"), {"id": plan_id}
            )

    @pytest.mark.asyncio
    async def test_finalized_plan_line_frozen(self, app_rw_session, m4_seed, client_a_admin):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_seed["org_a_id"])},
        )
        with pytest.raises(Exception, match="GoBD|finalized"):
            await app_rw_session.execute(
                text("UPDATE economic_plan_line SET planned_amount = 1 WHERE economic_plan_id = :id"),
                {"id": plan_id},
            )

    @pytest.mark.asyncio
    async def test_superseded_by_id_allowed_on_finalized_plan(self, app_rw_session, m4_seed, client_a_admin):
        # The ONLY allowed mutation: setting superseded_by_id (correction chain).
        resp = await client_a_admin.post(f"/api/economic-plans/{await _create_and_finalize_plan(client_a_admin, m4_seed)}/correction")
        assert resp.status_code == 201
        # The correction creates a new draft plan and links the original.
        assert resp.json()["status"] == "draft"


# ===========================================================================
# Wirtschaftsplan end-to-end (monthly rates)
# ===========================================================================
class TestM4WirtschaftsplanE2E:
    @pytest.mark.asyncio
    async def test_plan_monthly_rates(self, client_a_admin, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_admin.get(f"/api/economic-plans/{plan_id}")
        data = resp.json()
        # Total volume = 4000 + 3000 + 6000 = 13000. Owner A 600/1000 = 7800;
        # B 400/1000 = 5200. Monthly A 650.00 ; B 433.33 (Σ rates == annual).
        advances = {ln["owner_profile_id"]: ln for ln in data["lines"] if ln["line_type"] == "OWNER_ADVANCE"}
        a = advances[m4_seed["owner_a"]]
        b = advances[m4_seed["owner_b"]]
        assert a["planned_amount"] == "7800.00"
        # 7800/12 = 650.00 exactly.
        assert a["monthly_amount"] == "650.00"
        assert b["planned_amount"] == "5200.00"
        # 5200/12 = 433.3333... ; floor 433.33 * 12 = 5199.96 -> 4 extra cents go
        # to the first 4 rates (Largest-Remainder, ADR-0005): 4x 433.34 + 8x 433.33.
        # monthly_amount is the representative first rate (433.34); the exact 12
        # rates sum to 5200.00. Per-rate detail lives in the plan snapshot.
        assert b["monthly_amount"] == "433.34"

    @pytest.mark.asyncio
    async def test_plan_pdf_only_finalized(self, client_a_admin, m4_seed):
        resp = await client_a_admin.post("/api/economic-plans", json={
            "property_id": m4_seed["property"], "plan_year": 2026,
            "period_start": "2026-01-01", "period_end": "2026-12-31",
        })
        plan_id = resp.json()["id"]
        # Draft -> no PDF.
        resp = await client_a_admin.get(f"/api/economic-plans/{plan_id}/pdf")
        assert resp.status_code == 409


# ===========================================================================
# WEG-Jahresabrechnung end-to-end -- the hand-checked Abrechnungsspitze.
# ===========================================================================
class TestM4WegSettlementE2E:
    @pytest.mark.engine_m4_20
    @pytest.mark.asyncio
    @pytest.mark.parametrize('reserve,anna_reserve,anna_advance', [
        ('6000.00', '3600.00', '7800.00'), ('6000.01', '3600.01', '7800.01')])
    async def test_full_weg_settlement(self, client_a_admin, m4_withdrawal_seed, app_rw_session,
                                       reserve, anna_reserve, anna_advance):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_withdrawal_seed, reserve)
        # Create the WEG run linked to the plan.
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_withdrawal_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert resp.status_code == 201, resp.text
        run_id = resp.json()["id"]
        # Compute + finalize with reserve opening 20000, withdrawal 8000.
        resp = await finalize_weg_fixture(client_a_admin, run_id, m4_withdrawal_seed, "20000.00", "8000.00")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == "finalized"
        assert data["snapshot_sha256"] is not None

        # Ist costs (excl. reserve) = Gartenpflege 4000 + Verwalter 3000 = 7000.
        assert data["total_cost"] == "7000.00"

        lines = data["lines"]
        anna, bernd = (statement_block(data, m4_withdrawal_seed[key]) for key in ("owner_a", "owner_b"))
        assert (anna["owner_cost_total"], bernd["owner_cost_total"]) == ("4200.00", "2800.00")
        assert (anna["plan_soll"], bernd["plan_soll"]) == (anna_advance, "5200.00")
        assert anna["abrechnungsspitze"] == bernd["abrechnungsspitze"] == "0.00"
        reserve_soll = {m4_withdrawal_seed["owner_a"]: anna["plan_reserve_soll"],
                        m4_withdrawal_seed["owner_b"]: bernd["plan_reserve_soll"]}
        assert reserve_soll == {m4_withdrawal_seed["owner_a"]: anna_reserve,
                                m4_withdrawal_seed["owner_b"]: "2400.00"}
        assert sum(map(Decimal, reserve_soll.values())) == Decimal(reserve)
        # Each owner's Soll is the sum of that owner's PLANNED rows in the frozen reserve ledger.
        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_withdrawal_seed["org_a_id"])},
        )
        payload = (await app_rw_session.execute(
            text("SELECT snapshot_payload FROM settlement_run WHERE id = :id"), {"id": run_id}
        )).scalar_one()
        planned = {}
        for row in payload["reserve_ledger"]["entries"]:
            if row["kind"] == "PLANNED":
                planned[row["owner_profile_id"]] = planned.get(row["owner_profile_id"], Decimal("0.00")) + Decimal(row["amount"])
        assert planned
        assert reserve_soll == {owner: format(amount, ".2f") for owner, amount in planned.items()}
        # The same value is frozen as an engine input beside plan_advances (#449), sorted by owner,
        # and the payload alone rebuilds each Spitze: cost total + planned reserve - plan advance.
        frozen_reserve = payload["inputs"]["plan_reserve"]
        assert frozen_reserve == [{"owner_profile_id": owner, "plan_reserve_total": reserve_soll[owner]}
                                  for owner in sorted(reserve_soll)]
        assert sum(Decimal(row["plan_reserve_total"]) for row in frozen_reserve) == Decimal(reserve)
        frozen_advance = {row["owner_profile_id"]: Decimal(row["plan_advance_total"])
                          for row in payload["inputs"]["plan_advances"]}
        for frozen in payload["result"]["blocks"]:
            owner, = frozen["owner_profile_ids"]
            assert (Decimal(frozen["owner_cost_total"]) + Decimal(reserve_soll[owner]) - frozen_advance[owner]
                    == Decimal(frozen["abrechnungsspitze"]) == Decimal("0.00"))
        await app_rw_session.rollback()

        # A reserve cost position is not cash: no owner has paid a contribution.
        assert anna["subtotal_reserve"] == bernd["subtotal_reserve"] == "0.00"
        for block in (anna, bernd):
            amounts = {line["line_type"]: line["amount"] for line in lines
                       if (line.get("addressee_unit_id"), line.get("addressee_since")) == (block["unit_id"], block["since"])}
            assert amounts["OWNER_COST_TOTAL"] == block["owner_cost_total"]
            assert amounts["PLAN_ADVANCE"] == block["plan_soll"]
            assert amounts["RESERVE_SOLL"] == block["plan_reserve_soll"]
            assert amounts["ABRECHNUNGSSPITZE"] == block["abrechnungsspitze"]
            assert "RESERVE_CONTRIBUTION" not in amounts

        # Cash development: 20000 opening + 0 paid - 8000 override = 12000.
        closing = next(ln for ln in lines if ln["line_type"] == "RESERVE_CLOSING")
        assert closing["amount"] == "12000.00"
        opening = next(ln for ln in lines if ln["line_type"] == "RESERVE_OPENING")
        assert opening["amount"] == "20000.00"

    @pytest.mark.engine_m4_20
    @pytest.mark.asyncio
    async def test_sum_owner_cost_equals_total(self, client_a_admin, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        run_id = resp.json()["id"]
        resp = await finalize_weg_fixture(client_a_admin, run_id, m4_seed)
        lines = resp.json()["lines"]
        s = sum(Decimal(ln["amount"]) for ln in lines if ln["line_type"] == "OWNER_COST_TOTAL")
        assert s == Decimal("7000.00")

    @pytest.mark.asyncio
    async def test_weg_requires_plan(self, client_a_admin, m4_seed):
        # No economic_plan_id -> the create endpoint requires it (422 on missing).
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": str(uuid.uuid4()),
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        # Unknown plan id -> 404.
        assert resp.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan_id", [None, "None", "", "not-a-uuid"])
    async def test_weg_refuses_invalid_plan_with_structured_german_message(self, client_a_admin, m4_seed, plan_id):
        response = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == {
            "code": "WEG_PLAN_REQUIRED", "message": "Bitte wählen Sie einen gültigen Wirtschaftsplan.",
        }

    @pytest.mark.engine_m4_19
    @pytest.mark.asyncio
    async def test_weg_pdf_renders_for_finalized(self, client_a_admin, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        run_id = resp.json()["id"]
        await finalize_weg_fixture(client_a_admin, run_id, m4_seed)
        resp = await client_a_admin.get(f"/api/weg-settlements/{run_id}/pdf")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.content[:4] == b"%PDF"

    @pytest.mark.engine_m4_20
    @pytest.mark.asyncio
    async def test_finalized_weg_run_cannot_recompute(self, client_a_admin, m4_seed):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        run_id = resp.json()["id"]
        await finalize_weg_fixture(client_a_admin, run_id, m4_seed)
        resp = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json=weg_values(m4_seed))
        assert resp.status_code == 409

    @pytest.mark.engine_m4_20
    @pytest.mark.asyncio
    async def test_payload_consistent_with_lines(self, client_a_admin, m4_seed, app_rw_session):
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"], "economic_plan_id": plan_id,
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        run_id = resp.json()["id"]
        await finalize_weg_fixture(client_a_admin, run_id, m4_seed)

        await app_rw_session.execute(
            text("SELECT set_config('app.current_org_id', :oid, true)"),
            {"oid": str(m4_seed["org_a_id"])},
        )
        row = (await app_rw_session.execute(
            text("SELECT snapshot_payload FROM settlement_run WHERE id = :id"), {"id": run_id}
        )).first()
        payload = row[0]
        # Σ owner_cost_total in the payload result == total_cost.
        blocks = payload["result"]["blocks"]
        s = sum(Decimal(o["owner_cost_total"]) for o in blocks)
        assert s == Decimal(payload["result"]["cost_total"])
        # Σ spitze == cost_total - plan_advances_total (no drift).
        s_sp = sum(Decimal(o["abrechnungsspitze"]) for o in blocks)
        assert s_sp == Decimal(payload["result"]["abrechnungsspitze_total"])


# ===========================================================================
# Vermoegensbericht end-to-end.
# ===========================================================================
class TestM4VermoegensberichtE2E:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", ["compute", "finalize"])
    @pytest.mark.parametrize("invalid_inputs", [False, True])
    async def test_out_of_scope_and_unknown_report_bank_accounts_precede_validation(
        self, client_a_admin, client_b_admin, seed_data, migrator_session, action, invalid_inputs,
    ):
        banks = []
        for api, label in ((client_a_admin, "Report"), (client_a_admin, "Other property"), (client_b_admin, "Foreign")):
            property_response = await api.post("/api/properties", json={
                "name": label + " report bank", "management_type": "WEG",
            })
            assert property_response.status_code == 201, property_response.text
            bank = await api.post("/api/bank-accounts", json={
                "property_id": property_response.json()["id"], "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": label,
            })
            assert bank.status_code == 201, bank.text
            banks.append(bank.json())
        visible_bank, other_property_bank, foreign_bank = banks
        scope_id = uuid.uuid4()
        params = {"scope": str(scope_id), "org": str(seed_data["org_a_id"]),
                  "property": visible_bank["property_id"], "bank": visible_bank["id"],
                  "actor": str(seed_data["user_a_admin_id"])}
        with psycopg2.connect(SYNC_URL) as setup, setup.cursor() as cursor:
            cursor.execute("""INSERT INTO accounting_scope(
                id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
                VALUES(%(scope)s,%(org)s,%(property)s,'WEG','Report scope','2025-01-01',true,'REVIEWED',%(actor)s)""", params)
            cursor.execute("""INSERT INTO accounting_scope_binding(
                organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by)
                VALUES(%(org)s,%(property)s,%(scope)s,%(bank)s,'REVIEWED','Report bank',%(actor)s)""", params)
            cursor.execute("""INSERT INTO scope_grant(
                organization_id,scope_id,user_id,capabilities,granted_by,reason)
                VALUES(%(org)s,%(scope)s,%(actor)s,ARRAY['read','prepare'],%(actor)s,'Report preparation')""", params)
        report = await client_a_admin.post("/api/weg-settlements/asset-reports", json={
            "property_id": visible_bank["property_id"], "accounting_scope_id": str(scope_id),
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert report.status_code == 201, report.text
        run_id = report.json()["id"]
        before = await migrator_session.scalar(text("SELECT to_jsonb(r)::text FROM settlement_run r WHERE id=:id"), {"id": run_id})
        body = {"reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "0.00", "receivables": [], "payables": [], "bank_balances": [
                    {"bank_account_id": visible_bank["id"], "label": "Visible", "account_type": "LAUFEND", "balance": "0.00"},
                ]}
        if invalid_inputs:
            body["reserve_withdrawals_total"] = "1.00"
        responses = []
        for parent in (foreign_bank["id"], str(uuid.uuid4()), other_property_bank["id"]):
            balance = {"bank_account_id": parent, "label": "Unresolved", "account_type": "LAUFEND", "balance": "0.00"}
            response = await client_a_admin.post(f"/api/weg-settlements/asset-reports/{run_id}/{action}",
                json=body | {"bank_balances": body["bank_balances"] + [balance]})
            assert response.status_code == 404, response.text
            responses.append(response.json())
        assert responses == [{"detail": "Bankkonto nicht gefunden."}] * 3
        assert await migrator_session.scalar(text("SELECT to_jsonb(r)::text FROM settlement_run r WHERE id=:id"), {"id": run_id}) == before
        assert await migrator_session.scalar(text("SELECT count(*) FROM settlement_line WHERE settlement_run_id=:id"), {"id": run_id}) == 0

    @pytest.mark.asyncio
    async def test_full_asset_report(self, client_a_admin, m4_withdrawal_seed):
        resp = await client_a_admin.post("/api/weg-settlements/asset-reports", json={
            "property_id": m4_withdrawal_seed["property"],
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        assert resp.status_code == 201, resp.text
        run_id = resp.json()["id"]
        body = {
            "reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "20000.00",
            "bank_balances": [
                {"bank_account_id": m4_withdrawal_seed["bank_giro"], "label": "Girokonto", "account_type": "LAUFEND", "balance": "15000.00"},
                {"bank_account_id": m4_withdrawal_seed["bank_ruecklage"], "label": "Ruecklagenkonto", "account_type": "RUECKLAGE", "balance": "18000.00"},
            ],
            "receivables": [{"label": "Hausgeldrueckstand", "amount": "500.00"}],
            "payables": [{"label": "offene Rechnung", "amount": "1200.00"}],
        }
        evidence = {key.removeprefix('reserve_'): value for key, value in (await reserve_evidence(client_a_admin, m4_withdrawal_seed)).items()}
        for component, amount in [('WITHDRAWAL', '8000.00')]:
            correction = await client_a_admin.post(f"/api/weg-settlements/{run_id}/reserve-ledger/overrides", json={
                'component': component, 'amount': amount, 'reason': 'Documented synthetic correction', **evidence})
            assert correction.status_code == 201, correction.text
        from tests.test_reserve_ledger import payment
        await payment(client_a_admin, m4_withdrawal_seed, '6000.00')
        await attest_fixture(client_a_admin, "settlement", run_id, body)
        resp = await client_a_admin.post(f"/api/weg-settlements/asset-reports/{run_id}/finalize", json=body)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        lines = data["lines"]
        # Reserve closing 18000 (automatic).
        closing = next(ln for ln in lines if ln["line_type"] == "RESERVE_CLOSING")
        assert closing["amount"] == "18000.00"
        # Bank balances captured.
        bank = [ln for ln in lines if ln["line_type"] == "BANK_BALANCE"]
        assert len(bank) == 2
        recv = next(ln for ln in lines if ln["line_type"] == "RECEIVABLE")
        assert recv["amount"] == "500.00"

    @pytest.mark.asyncio
    async def test_asset_report_pdf(self, client_a_admin, m4_seed):
        resp = await client_a_admin.post("/api/weg-settlements/asset-reports", json={
            "property_id": m4_seed["property"],
            "period_start": "2025-01-01", "period_end": "2025-12-31",
        })
        run_id = resp.json()["id"]
        body = {
            "reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "1000.00", "receivables": [], "payables": [],
            "bank_balances": [
                {"bank_account_id": m4_seed["bank_giro"], "label": "Giro", "account_type": "LAUFEND", "balance": "500.00"},
                {"bank_account_id": m4_seed["bank_ruecklage"], "label": "Reserve", "account_type": "RUECKLAGE", "balance": "0.00"}],
        }
        await attest_fixture(client_a_admin, "settlement", run_id, body)
        finalized = await client_a_admin.post(f"/api/weg-settlements/asset-reports/{run_id}/finalize", json=body)
        assert finalized.status_code == 200, finalized.text
        resp = await client_a_admin.get(f"/api/weg-settlements/asset-reports/{run_id}/pdf")
        assert resp.status_code == 200
        assert resp.content[:4] == b"%PDF"


# ===========================================================================
# Snapshot/hash determinism through the service (m4 section 9.1 #9).
# ===========================================================================
class TestM4Determinism:
    @pytest.mark.engine_m4_20
    @pytest.mark.asyncio
    async def test_weg_results_stable_with_distinct_attestations(self, client_a_admin, m4_withdrawal_seed):
        # Identical arithmetic retains separate evidence for each attestation.
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_withdrawal_seed)

        async def finalize_once(correction_of=None):
            if correction_of is None:
                resp = await client_a_admin.post("/api/weg-settlements", json={
                    "property_id": m4_withdrawal_seed["property"], "economic_plan_id": plan_id,
                    "period_start": "2025-01-01", "period_end": "2025-12-31",
                })
            else:
                # A second statement of the period is refused (#1067): its correction is the second computation. It
                # computes its own ledger and reuses the opening and the withdrawal the period already holds.
                resp = await client_a_admin.post(f"/api/settlements/{correction_of}/correction")
            run_id = resp.json()["id"]
            resp = await finalize_weg_fixture(client_a_admin, run_id, m4_withdrawal_seed, "20000.00", "8000.00")
            return resp.json()

        first = await finalize_once()
        second = await finalize_once(first["id"])
        assert first["total_cost"] == second["total_cost"]
        assert [(l["line_type"], l["amount"]) for l in first["lines"]] == [(l["line_type"], l["amount"]) for l in second["lines"]]
        assert first["snapshot_sha256"] != second["snapshot_sha256"]
        reloaded = await client_a_admin.get(f"/api/weg-settlements/{first['id']}")
        assert reloaded.json()["snapshot_sha256"] == first["snapshot_sha256"]


# ===========================================================================

# ===========================================================================
# T09: derive_paid_advances – test paid-advances-derived route
# ===========================================================================
from datetime import datetime, timezone as _tz

_TZ_UTC = _tz.utc
_BOOKED_AT = datetime(2025, 6, 2, 10, 0, 0, tzinfo=_TZ_UTC)


def _insert_payment_sql() -> str:
    return """
        INSERT INTO payment (
            id, organization_id, bank_account_id, property_id,
            direction, amount, value_date, payment_type,
            tenant_profile_id, owner_profile_id, lease_agreement_id,
            period_year, period_month, status, booked_at, booked_by
        ) VALUES (
            %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s, %s
        )
    """


@pytest.fixture(scope="session")
def m4_t09_seed(seed_data):
    """Keep booked payments separate from the no-payments fixture."""
    m4_seed = _seed_weg(seed_data)
    import psycopg2

    org = str(m4_seed["org_a_id"])
    prop = str(m4_seed["property"])
    owner_a = str(m4_seed["owner_a"])
    owner_b = str(m4_seed["owner_b"])
    bank_giro = str(m4_seed["bank_giro"])

    conn = psycopg2.connect(SYNC_URL)
    conn.autocommit = False
    try:
        cur = conn.cursor()
        # 12 monthly payments per owner: 600.00 for owner A, 500.00 for owner B
        for month in range(1, 13):
            # Owner A: 12 x 600 = 7200
            cur.execute(
                _insert_payment_sql(),
                (
                    str(uuid.uuid4()),
                    org,
                    bank_giro,
                    prop,
                    "IN",
                    "600.00",
                    date(2025, month, 1),
                    "HAUSGELD_VORSCHUSS",
                    None,
                    owner_a,
                    None,
                    2025,
                    month,
                    "booked",
                    _BOOKED_AT,
                    str(m4_seed["user_a_admin_id"]),
                ),
            )
            # Owner B: 12 x 500 = 6000
            cur.execute(
                _insert_payment_sql(),
                (
                    str(uuid.uuid4()),
                    org,
                    bank_giro,
                    prop,
                    "IN",
                    "500.00",
                    date(2025, month, 1),
                    "HAUSGELD_VORSCHUSS",
                    None,
                    owner_b,
                    None,
                    2025,
                    month,
                    "booked",
                    _BOOKED_AT,
                    str(m4_seed["user_a_admin_id"]),
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return m4_seed


class TestM4PaidAdvancesDerived:
    @pytest.mark.asyncio
    async def test_derive_paid_advances_returns_correct_totals(self, client_a_admin, m4_t09_seed):
        """12 monthly payments per owner → correct paid totals."""
        # Create and finalize economic plan
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_t09_seed)

        # Create settlement run
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_t09_seed["property"],
            "economic_plan_id": plan_id,
            "period_start": "2025-01-01",
            "period_end": "2025-12-31",
        })
        assert resp.status_code == 201, resp.text
        run_id = resp.json()["id"]

        # Derive paid advances
        resp = await client_a_admin.post(f"/api/weg-settlements/{run_id}/paid-advances-derived")
        assert resp.status_code == 200, resp.text
        result = resp.json()

        # Should return 2 owners with correct totals
        assert len(result) == 2
        totals = {item["owner_profile_id"]: item["paid_total"] for item in result}
        # Owner A: 12 x 600 = 7200
        assert totals[str(m4_t09_seed["owner_a"])] == "7200.00"
        # Owner B: 12 x 500 = 6000
        assert totals[str(m4_t09_seed["owner_b"])] == "6000.00"

    @pytest.mark.asyncio
    async def test_derive_paid_advances_returns_zero_totals_when_no_payments(self, client_a_admin, m4_seed):
        """No payments → 2 owners with paid_total='0.00'."""
        # Create and finalize economic plan (no payments added)
        plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)

        # Create settlement run
        resp = await client_a_admin.post("/api/weg-settlements", json={
            "property_id": m4_seed["property"],
            "economic_plan_id": plan_id,
            "period_start": "2025-01-01",
            "period_end": "2025-12-31",
        })
        assert resp.status_code == 201, resp.text
        run_id = resp.json()["id"]

        # Derive paid advances → 2 owners with 0.00
        resp = await client_a_admin.post(f"/api/weg-settlements/{run_id}/paid-advances-derived")
        assert resp.status_code == 200, resp.text
        result = resp.json()
        assert len(result) == 2
        totals = {item["owner_profile_id"]: item["paid_total"] for item in result}
        assert totals[str(m4_seed["owner_a"])] == "0.00"
        assert totals[str(m4_seed["owner_b"])] == "0.00"


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_weg_balance_reads_booked_payments_and_freezes_them(client_a_admin, m4_seed, app_rw_session):
    from app.engine.canonical import canonical_json, sha256_hex
    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    async def payment(amount, year=2025, action='book', direction='IN', value_date='2025-12-01'):
        response = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'],
            'owner_profile_id': w['owner_a'], 'direction': direction, 'amount': amount,
            'value_date': value_date, 'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': year})
        assert response.status_code == 201, response.text
        row = response.json()
        if action != 'draft':
            response = await api.post(f"/api/payments/{row['id']}/book")
            assert response.status_code == 200, response.text
        if action == 'reverse':
            response = await api.post(f"/api/payments/{row['id']}/reverse", json={'note': 'Synthetic correction'})
            assert response.status_code == 201, response.text
        return row
    await payment('7500.00')
    await payment('100.00', direction='OUT')
    await payment('1000.00', action='draft')
    await payment('2000.00', action='reverse')
    # Received and assigned to the year before: the statement counts receipts of its own year only.
    await payment('3000.00', year=2024, value_date='2024-12-01')
    # The same owner can own another property; its bookings must not leak in.
    other = _seed_weg(w)
    response = await api.post('/api/units', json={'property_id': other['property'], 'number': '3',
        'usage_type': 'WOHNUNG'})
    assert response.status_code == 201, response.text
    response = await api.post('/api/ownership', json={'unit_id': response.json()['id'],
        'owner_profile_id': w['owner_a'], 'valid_from': '2020-01-01'})
    assert response.status_code == 201, response.text
    response = await api.post('/api/payments', json={'bank_account_id': other['bank_giro'],
        'owner_profile_id': w['owner_a'], 'direction': 'IN', 'amount': '888.00',
        'value_date': '2025-12-01', 'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2025})
    assert response.status_code == 201, response.text
    assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200
    before = (await api.get('/api/payments')).json()
    values = weg_values(w)
    values['paid_advances'][0]['paid_total'] = '99999.00'
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    result = response.json()
    owner = next(o for o in result['owner_results'] if o['owner_profile_id'] == w['owner_a'])
    assert (owner['plan_soll'], owner['paid'], owner['account_balance'], owner['payment_amount']) == (
        '7800.00', '7400.00', '400.00', '400.00')
    assert owner['abrechnungsspitze'] == '0.00'
    assert (await api.get('/api/payments')).json() == before
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {'org': str(w['org_a_id'])})
    payload = (await app_rw_session.execute(text('SELECT snapshot_payload FROM settlement_run WHERE id=:id'), {'id': run})).scalar_one()
    assert sha256_hex(canonical_json(payload)) == result['snapshot_sha256']
    await app_rw_session.rollback()
    frozen_pdf = (await api.get(f'/api/weg-settlements/{run}/pdf')).content
    await payment('500.00')
    await payment('8000.00', direction='OUT')
    # The 500,00 and the 8.000,00 outgoing, booked after the statement was finalized with a value date of its year, are
    # no part of it: the first period without a finalized statement credits them once (#1002), so the figure derived for the
    # finalized run stays what it froze.
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert next(row['paid_total'] for row in derived if row['owner_profile_id'] == w['owner_a']) == '7400.00'
    reloaded = (await api.get(f'/api/weg-settlements/{run}')).json()
    assert reloaded['owner_results'] == result['owner_results']
    assert reloaded['snapshot_sha256'] == result['snapshot_sha256']
    assert (await api.get(f'/api/weg-settlements/{run}/pdf')).content == frozen_pdf


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
# m4.10.0 is the newest payload shape without `inputs.plan_reserve` (#449): it has the planned reserve Soll
# in its result block, but not the engine input beside plan_advances.
@pytest.mark.parametrize('engine_version,has_balance,has_reserve_soll', [('m4.2.0', False, False),
    ('m4.3.0', True, False), ('m4.3.2', True, False), ('m4.4.0', True, False), ('m4.10.0', True, True),
    # m4.13.0 is the newest payload shape without the Soll per unit and the units' Spitzen (#899): the Spitze is the owner's own.
    ('m4.13.0', True, True)])
async def test_legacy_weg_pdf_and_digest_are_not_upgraded_on_read(client_a_admin, m4_seed, app_rw_session, monkeypatch, engine_version, has_balance, has_reserve_soll):
    from app.engine.canonical import canonical_json, sha256_hex
    from app.services import weg_settlement_service as service
    from tests.test_reserve_ledger import pdf_text
    original_builder = service.build_weg_snapshot_payload
    original_compute = service.compute_weg_jahresabrechnung
    def legacy_compute(inp):
        from dataclasses import replace
        if hasattr(inp, "plan_reserve") and not has_reserve_soll:
            inp = replace(inp, plan_reserve=(),
                          plan_units=tuple(replace(unit, plan_reserve_total=Decimal('0.00')) for unit in inp.plan_units))
        return original_compute(inp)
    monkeypatch.setattr(service, "compute_weg_jahresabrechnung", legacy_compute)
    def legacy_builder(inp, result):
        payload = original_builder(inp, result)
        payload['inputs'].pop('plan_reserve')
        payload['inputs'].pop('plan_units')
        payload['result'].pop('units')
        for owner in payload['result']['owners']:
            if not has_reserve_soll:
                owner.pop('plan_reserve_soll', None)
            if not has_balance:
                for key in ('plan_soll', 'paid', 'account_balance', 'payment_amount'):
                    owner.pop(key)
        return payload
    monkeypatch.setattr(service, 'ENGINE_VERSION', engine_version)
    monkeypatch.setattr(service, 'build_weg_snapshot_payload', legacy_builder)
    plan = await _create_and_finalize_plan(client_a_admin, m4_seed)
    response = await client_a_admin.post('/api/weg-settlements', json={'property_id': m4_seed['property'],
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    frozen = (await finalize_weg_fixture(client_a_admin, run, m4_seed)).json()
    assert any(ln['line_type'] == 'RESERVE_SOLL' for ln in frozen['lines']) == has_reserve_soll
    assert sorted(ln['amount'] for ln in frozen['lines'] if ln['line_type'] == 'ABRECHNUNGSSPITZE') == (
        ['0.00', '0.00'] if has_reserve_soll else ['-2400.00', '-3600.00'])
    original_pdf = (await client_a_admin.get(f'/api/weg-settlements/{run}/pdf')).content
    monkeypatch.undo()
    def refuse_recompute(*args, **kwargs):
        raise AssertionError('A finalized run must never be recomputed')
    monkeypatch.setattr(service, 'compute_weg_jahresabrechnung', refuse_recompute)
    assert (await client_a_admin.post(f'/api/weg-settlements/{run}/compute', json=weg_values(m4_seed))).status_code == 409
    response = await client_a_admin.get(f'/api/weg-settlements/{run}/pdf')
    assert response.status_code == 200 and response.content.startswith(b'%PDF')
    assert response.content == original_pdf
    assert ('Zahlbetrag' in pdf_text(response.content)) == has_balance
    reloaded = (await client_a_admin.get(f'/api/weg-settlements/{run}')).json()
    assert reloaded['owner_results'] == frozen['owner_results']
    # A statement of an older engine has no per-unit block: its Spitze stays the owner's own.
    assert all(owner.get('units') is None for owner in reloaded['owner_results'])
    assert 'Eigentümer am' not in pdf_text(response.content)
    assert reloaded['engine_version'] == engine_version
    assert reloaded['snapshot_sha256'] == frozen['snapshot_sha256']
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {'org': str(m4_seed['org_a_id'])})
    payload = (await app_rw_session.execute(text('SELECT snapshot_payload FROM settlement_run WHERE id=:id'), {'id': run})).scalar_one()
    assert sha256_hex(canonical_json(payload)) == frozen['snapshot_sha256']
    assert all(('payment_amount' in o) == has_balance for o in payload['result']['owners'])
    assert all(('plan_reserve_soll' in o) == has_reserve_soll for o in payload['result']['owners'])
    # A payload frozen before the input existed stays without it: unknown, never read as zero and
    # never backfilled from the plan or the ledger.
    assert 'plan_reserve' not in payload['inputs']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_correction_of_an_older_statement_computes_per_unit_and_leaves_the_original_as_it_was(
        client_a_admin, seed_data, monkeypatch):
    from app.services import weg_settlement_service as service
    api = client_a_admin
    original_builder = service.build_weg_snapshot_payload
    def m4_13_builder(inp, result):
        # The payload shape of engine m4.13.0: the Spitze is each owner's own, no Soll and no result per unit.
        payload = original_builder(inp, result)
        payload['inputs'].pop('plan_units')
        payload['result'].pop('units')
        return payload
    monkeypatch.setattr(service, 'ENGINE_VERSION', 'm4.13.0')
    monkeypatch.setattr(service, 'build_weg_snapshot_payload', m4_13_builder)
    w = await _single_unit_weg(api, seed_data, cost='13500.00')
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    frozen = await _finalize_single_run(api, w, [w['anna'], bernd])
    frozen_pdf = (await api.get(f"/api/weg-settlements/{frozen['id']}/pdf")).content
    monkeypatch.undo()
    assert frozen['engine_version'] == 'm4.13.0' and all(o.get('units') is None for o in frozen['owner_results'])
    correction = await api.post(f"/api/settlements/{frozen['id']}/correction")
    assert correction.status_code == 201, correction.text
    run = correction.json()['id']
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'} for oid in (w['anna'], bernd)]}
    await attest_fixture(api, 'settlement', run, values)
    computed = await api.post(f'/api/weg-settlements/{run}/compute', json=values)
    assert computed.status_code == 200, computed.text
    new = computed.json()
    assert new['engine_version'] == 'm4.20.0'
    seller = statement_block(new, w['anna'])
    assert seller['abrechnungsspitze'] == '0.00' and 'unit' not in seller
    unit = statement_block(new, bernd)['unit']
    assert (unit['unit_number'], unit['abrechnungsspitze']) == ('1', '1500.00')
    # The superseded run is as it was: figures, engine version, digest and PDF.
    reloaded = (await api.get(f"/api/weg-settlements/{frozen['id']}")).json()
    assert reloaded['owner_results'] == frozen['owner_results']
    assert (reloaded['engine_version'], reloaded['snapshot_sha256']) == ('m4.13.0', frozen['snapshot_sha256'])
    assert (await api.get(f"/api/weg-settlements/{frozen['id']}/pdf")).content == frozen_pdf


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_pdf', [
    pytest.param(True, marks=pytest.mark.engine_m4_19, id='legacy-pdf'),
    pytest.param(False, marks=pytest.mark.engine_m4_20, id='blocks'),
])
async def test_weg_owner_change_keeps_each_owners_own_bookings(client_a_admin, m4_seed, legacy_pdf):
    api, w = client_a_admin, m4_seed
    old = (await api.get('/api/ownership', params={'unit_id': w['u1']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2025-06-30'})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    successor = owner.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': w['u1'], 'owner_profile_id': successor,
        'valid_from': '2025-07-01'})
    assert response.status_code == 201, response.text
    plan = await _create_and_finalize_plan(api, w)
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    for oid, amount, month in ((w['owner_a'], '1600.00', 6), (successor, '1900.00', 7)):
        response = await api.post('/api/payments', json={'bank_account_id': w['bank_giro'],
            'owner_profile_id': oid, 'direction': 'IN', 'amount': amount, 'value_date': f'2025-{month:02d}-01',
            'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2025, 'period_month': month})
        assert response.status_code == 201, response.text
        assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert {r['owner_profile_id']: r['paid_total'] for r in derived} == {
        w['owner_a']: '1600.00', w['owner_b']: '0.00', successor: '1900.00'}
    values = {'paid_advances': derived}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    if not legacy_pdf:
        # One block per stretch of the unit's owners: the seller's until 30.06., the buyer's from 01.07. (the block carries its own
        # period where the owner statement carried the ownership periods), each with the payments of its owner.
        blocks = {oid: statement_block(response.json(), oid) for oid in (w['owner_a'], successor)}
        assert (blocks[w['owner_a']]['paid'], blocks[successor]['paid']) == ('1600.00', '1900.00')
        assert [(blocks[oid]['unit_number'], blocks[oid]['period']) for oid in (w['owner_a'], successor)] == [
            ('1', {'start': '2025-01-01', 'end': '2025-06-30'}), ('1', {'start': '2025-07-01', 'end': '2025-12-31'})]
        return
    results = {o['owner_profile_id']: o for o in response.json()['owner_results']}
    assert results[w['owner_a']]['paid'] == '1600.00'
    assert results[successor]['paid'] == '1900.00'
    assert results[w['owner_a']]['ownership_periods'] == [{'unit_number': '1', 'valid_from': '2025-01-01', 'valid_to': '2025-06-30'}]
    assert results[successor]['ownership_periods'] == [{'unit_number': '1', 'valid_from': '2025-07-01', 'valid_to': '2025-12-31'}]
    from tests.test_reserve_ledger import pdf_text
    content = pdf_text((await api.get(f'/api/weg-settlements/{run}/pdf')).content)
    assert '01.01.2025 bis 30.06.2025' in content and '01.07.2025 bis 31.12.2025' in content


async def _single_unit_weg(client, seed_data, *, period_start='2025-01-01', period_end='2025-12-31',
                           amount='12000.00', reserve='0.00', plan_year=2025, co_owner=False, cost=None):
    """One unit with MEA 1000, a plan (reserve contribution optional) and a cost entry of `cost`, the plan's amount by default.

    With `co_owner` the unit belongs to Anna and Carla (key `carla`) with a share of 50 each."""
    property_response = await client.post('/api/properties', json={
        'name': 'WEG Lindweg 1', 'management_type': 'WEG', 'mea_denominator': 1000})
    assert property_response.status_code == 201, property_response.text
    property_id = property_response.json()['id']
    unit_response = await client.post('/api/units', json={'property_id': property_id, 'number': '1',
        'usage_type': 'WOHNUNG', 'mea': '1000', 'area': '100'})
    assert unit_response.status_code == 201, unit_response.text
    unit_id = unit_response.json()['id']
    person = await client.post('/api/persons', json={'first_name': 'Anna', 'last_name': 'Alt'})
    assert person.status_code == 201, person.text
    owner = await client.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    anna = owner.json()['id']
    share = {'mea_share': '50'} if co_owner else {}
    response = await client.post('/api/ownership', json={'unit_id': unit_id, 'owner_profile_id': anna,
        'valid_from': '2020-01-01', **share})
    assert response.status_code == 201, response.text
    carla = None
    if co_owner:
        person = await client.post('/api/persons', json={'first_name': 'Carla', 'last_name': 'Clever'})
        assert person.status_code == 201, person.text
        owner = await client.post('/api/owner-profiles', json={'person_id': person.json()['id']})
        assert owner.status_code == 201, owner.text
        carla = owner.json()['id']
        response = await client.post('/api/ownership', json={'unit_id': unit_id, 'owner_profile_id': carla,
            'valid_from': '2020-01-01', **share})
        assert response.status_code == 201, response.text
    bank = await client.post('/api/bank-accounts', json={'property_id': property_id,
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Girokonto'})
    assert bank.status_code == 201, bank.text
    category = next(row for row in (await client.get('/api/cost-categories')).json()
                    if row['code'] == 'GARTENPFLEGE')
    entry = await client.post('/api/cost-entries', json={'property_id': property_id,
        'cost_category_id': category['id'], 'cost_category_plan_version': category['plan_version'],
        'document_number': 'RE-LINDWEG', 'invoice_date': period_start,
        'service_period_from': period_start, 'service_period_to': period_end,
        'gross_amount': cost or amount, 'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    assert entry.status_code == 201, entry.text
    assert (await client.post(f"/api/cost-entries/{entry.json()['id']}/confirm")).status_code == 200
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        pay_cost_sync(cursor, entry.json()['id'], date.fromisoformat(period_start))  # charged in the year it was paid (#903)
    plan = await client.post('/api/economic-plans', json={'property_id': property_id, 'plan_year': plan_year,
        'period_start': period_start, 'period_end': period_end})
    assert plan.status_code == 201, plan.text
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': amount, 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': reserve}
    await attest_fixture(client, 'economic_plan', plan.json()['id'], values)
    response = await client.post(f"/api/economic-plans/{plan.json()['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    return {'property': property_id, 'unit': unit_id, 'anna': anna, 'carla': carla, 'bank': bank.json()['id'],
            'plan': plan.json()['id'], 'period_start': period_start, 'period_end': period_end}


@pytest.mark.parametrize('legacy_pdf', [
    pytest.param(True, marks=pytest.mark.engine_m4_19, id='legacy-pdf'),
    pytest.param(False, marks=pytest.mark.engine_m4_20, id='blocks'),
])
@pytest.mark.asyncio
@pytest.mark.parametrize('valid_to,valid_from,cost,anna_figures,bernd_figures', [
    # The Spitze of the unit is one amount, 12,000.00 - 12,000.00 = 0.00, for the owner on 31.12. (#899, was
    # 5950.68 / 6049.32 of cost and -49.32 / 49.32 of Spitze by the days of each owner); Anna bears no cost.
    ('2025-06-30', '2025-07-01', '12000.00', ('0.00', '6000.00', '0.00'), ('12000.00', '6000.00', '0.00')),
    # June's installment is due on Monday 02.06.2025, when Anna still owns the unit: it is hers in full (#898).
    ('2025-06-15', '2025-06-16', '12000.00', ('0.00', '6000.00', '0.00'), ('12000.00', '6000.00', '0.00')),
    # Costs of 13,500.00: +1,500.00 Nachschuss, all of it Bernd's (before: +694.52 / +805.48).
    ('2025-06-30', '2025-07-01', '13500.00', ('0.00', '6000.00', '0.00'), ('13500.00', '6000.00', '1500.00')),
    # Costs of 10,800.00: -1,200.00 Guthaben, all of it Bernd's (before: -644.38 / -555.62).
    ('2025-06-30', '2025-07-01', '10800.00', ('0.00', '6000.00', '0.00'), ('10800.00', '6000.00', '-1200.00')),
])
async def test_mid_year_owner_change_charges_the_plan_soll_to_the_dated_owner_and_the_spitze_to_the_owner_on_the_key_date(
        client_a_admin, seed_data, legacy_pdf, valid_to, valid_from, cost, anna_figures, bernd_figures):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, cost=cost)
    old = (await api.get('/api/ownership', params={'unit_id': w['unit']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': valid_to})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Bernd', 'last_name': 'Neu'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    bernd = owner.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': w['unit'], 'owner_profile_id': bernd,
        'valid_from': valid_from})
    assert response.status_code == 201, response.text
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'}
                                for oid in (w['anna'], bernd)]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    result = response.json()
    if legacy_pdf:
        pdf = await api.get(f'/api/weg-settlements/{run}/pdf')
        assert pdf.status_code == 200
    else:
        owners = {oid: statement_block(result, oid) for oid in (w['anna'], bernd)}
        assert (owners[w['anna']]['owner_cost_total'], owners[w['anna']]['plan_soll'],
                owners[w['anna']]['abrechnungsspitze']) == anna_figures
        assert (owners[bernd]['owner_cost_total'], owners[bernd]['plan_soll'],
                owners[bernd]['abrechnungsspitze']) == bernd_figures
        # The unit's Spitze is one amount, frozen with its key date and its recipient (#899).
        assert 'unit' not in owners[w['anna']]
        assert owners[bernd]['unit'] == {
            'unit_id': w['unit'], 'since': valid_from,
            'unit_number': '1', 'key_date': '2025-12-31', 'cost_total': cost, 'plan_reserve_soll': '0.00',
            'plan_advance': '12000.00', 'levy_soll': '0.00', 'abrechnungsspitze': bernd_figures[2]}
    assert result['balance'] == bernd_figures[2]
    # A finalized run keeps its block figures and digest.
    payment = await api.post('/api/payments', json={'bank_account_id': w['bank'],
        'owner_profile_id': bernd, 'direction': 'IN', 'amount': '1000.00', 'value_date': '2026-01-05',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2025, 'period_month': 7})
    assert payment.status_code == 201, payment.text
    assert (await api.post(f"/api/payments/{payment.json()['id']}/book")).status_code == 200
    reloaded = (await api.get(f'/api/weg-settlements/{run}')).json()
    if legacy_pdf:
        assert reloaded['owner_results'] == result['owner_results']
        assert (await api.get(f'/api/weg-settlements/{run}/pdf')).content == pdf.content
    else:
        assert reloaded['block_results'] == result['block_results']
    assert reloaded['snapshot_sha256'] == result['snapshot_sha256']


async def _book_payment(api, w, oid, amount, payment_type, value_date, *, direction='IN'):
    response = await api.post('/api/payments', json={'bank_account_id': w['bank'],
        'owner_profile_id': oid, 'direction': direction, 'amount': amount,
        'value_date': value_date, 'payment_type': payment_type,
        'period_year': int(value_date[:4]), 'period_month': int(value_date[5:7])})
    assert response.status_code == 201, response.text
    assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200


async def _sell_unit(api, unit_id, valid_to, valid_from, first_name='Bernd', last_name='Neu'):
    for old in (await api.get('/api/ownership', params={'unit_id': unit_id})).json():
        response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': valid_to})
        assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': first_name, 'last_name': last_name})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    response = await api.post('/api/ownership', json={'unit_id': unit_id,
        'owner_profile_id': owner.json()['id'], 'valid_from': valid_from})
    assert response.status_code == 201, response.text
    return owner.json()['id']


async def _finalize_single_run(api, w, owners):
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'} for oid in owners]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_short_plan_keeps_its_full_planned_soll(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00')
    result = await _finalize_single_run(api, w, [w['anna']])
    owner = statement_block(result, w['anna'])
    assert (owner['plan_soll'], owner['abrechnungsspitze']) == ('3000.00', '0.00')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_short_plan_shows_one_monthly_hausgeld_on_every_output(client_a_admin, seed_data):
    # #602: planned costs 3,000.00 and a reserve contribution 1,200.00 over July..September 2025
    # are 4,200.00 = 3 x 1,400.00 (reserve 3 x 400.00), never 3 x 350.00.
    from tests.test_reserve_ledger import pdf_text

    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00', reserve='1200.00')
    page = (await api.get(f"/api/economic-plans/{w['plan']}")).json()
    advance = next(line for line in page['lines'] if line['line_type'] == 'OWNER_ADVANCE')
    assert (advance['planned_amount'], advance['monthly_amount']) == ('4200.00', '1400.00')
    pdf = await api.get(f"/api/economic-plans/{w['plan']}/pdf")
    assert pdf.status_code == 200, pdf.text
    text = pdf_text(pdf.content)
    assert '4.200,00 EUR 1.400,00 EUR' in text and '3 gleiche Monatsraten' in text
    # The unit account, the dunning basis, and the Hausgeld booking charge the same instalments.
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params={
        'period_start': '2025-07-01', 'period_end': '2025-09-30', 'economic_plan_id': w['plan']})
    assert ledger.status_code == 200, ledger.text
    assert ledger.json()['soll_total'] == '4200.00'
    assert [(i['period_month'], i['soll']) for i in ledger.json()['open_items']] == [
        (7, '1400.00'), (8, '1400.00'), (9, '1400.00')]
    offer = (await api.get(f"/api/economic-plans/{w['plan']}/hausgeld-booking")).json()
    assert [(row['unit_id'], row['period_month'], row['amount']) for row in offer] == [
        (w['unit'], 7, '1400.00'), (w['unit'], 8, '1400.00'), (w['unit'], 9, '1400.00')]
    # The statement of the same period shows the whole plan as Soll, the reserve part as 3 x 400.00.
    result = await _finalize_single_run(api, w, [w['anna']])
    owner = result['owner_results'][0]
    assert (owner['plan_soll'], owner['abrechnungsspitze']) == ('4200.00', '0.00')
    assert [ln['amount'] for ln in result['lines'] if ln['line_type'] == 'RESERVE_SOLL'] == ['1200.00']
    statement = await api.get(f"/api/weg-settlements/{result['id']}/pdf")
    assert statement.status_code == 200, statement.text
    assert '4.200,00' in pdf_text(statement.content)
    reserve = (await api.get(f"/api/weg-settlements/{result['id']}/reserve-ledger")).json()
    assert [(row['date'], row['amount']) for row in reserve['entries'] if row['kind'] == 'PLANNED'] == [
        ('2025-07-01', '400.00'), ('2025-08-01', '400.00'), ('2025-09-01', '400.00')]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_short_plan_charges_a_whole_instalment_to_the_owner_on_its_due_date(client_a_admin, seed_data):
    # Anna owns until 15 August, Bernd from 16 August: July and August (due on Friday 01.08.2025) are
    # Anna's in full, 2,000.00, September is Bernd's, 1,000.00 -- no day split, nothing of a twelfth.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00')
    bernd = await _sell_unit(api, w['unit'], '2025-08-15', '2025-08-16')
    result = await _finalize_single_run(api, w, [w['anna'], bernd])
    owners = {oid: statement_block(result, oid) for oid in (w['anna'], bernd)}
    assert owners[w['anna']]['plan_soll'] == '2000.00'
    assert owners[bernd]['plan_soll'] == '1000.00'
    # Computed results of the WEG engine changed (a cent moved back, #602; the edge months, #662;
    # co-owner shares as ratios within their unit, #404; special levies as owner Soll, #405; the planned
    # reserve input frozen beside plan_advances, #449; paid amounts by value date, #904; the owner on
    # the due date owes the whole installment, #898; the Spitze per unit, #899).
    assert result['engine_version'] == 'm4.20.0'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_later_sale_after_finalization_leaves_payload_digest_and_pdf_unchanged(client_a_admin, seed_data):
    # A second sale moves September's due date (01.09.2025) from Bernd to Carla: the owner account follows at
    # once, the finalized statement keeps the figures, digest and PDF it was finalized with (#898).
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00')
    bernd = await _sell_unit(api, w['unit'], '2025-08-15', '2025-08-16')
    result = await _finalize_single_run(api, w, [w['anna'], bernd])
    run = result['id']
    assert {o['owner_profile_id']: o['plan_soll'] for o in result['owner_results']} == {
        w['anna']: '2000.00', bernd: '1000.00'}
    frozen_pdf = (await api.get(f'/api/weg-settlements/{run}/pdf')).content
    rows = {row['owner_profile_id']: row for row in (await api.get('/api/ownership', params={'unit_id': w['unit']})).json()}
    moved = await api.patch(f"/api/ownership/{rows[bernd]['id']}", json={'valid_to': '2025-08-31'})
    assert moved.status_code == 200, moved.text
    person = await api.post('/api/persons', json={'first_name': 'Carla', 'last_name': 'Neu'})
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    carla = owner.json()['id']
    sold = await api.post('/api/ownership', json={'unit_id': w['unit'], 'owner_profile_id': carla,
                                                  'valid_from': '2025-09-01'})
    assert sold.status_code == 201, sold.text
    reloaded = (await api.get(f'/api/weg-settlements/{run}')).json()
    assert reloaded['owner_results'] == result['owner_results']
    assert reloaded['snapshot_sha256'] == result['snapshot_sha256']
    assert reloaded['engine_version'] == 'm4.19.1'
    assert (await api.get(f'/api/weg-settlements/{run}/pdf')).content == frozen_pdf
    params = {'period_start': '2025-07-01', 'period_end': '2025-09-30', 'economic_plan_id': w['plan']}
    # The unit account follows at once: the unit still owes its three installments of 1,000.00, and its owners are now
    # Anna until 15 August, Bernd until 31 August and Carla from 1 September (who owes which installment is the owner on
    # its due date; the account shows the owners with their dates).
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=params)
    assert ledger.status_code == 200, ledger.text
    assert [(i['period_month'], i['soll']) for i in ledger.json()['open_items']] == [
        (7, '1000.00'), (8, '1000.00'), (9, '1000.00')]
    assert [(o['owner_profile_id'], o['valid_to']) for o in ledger.json()['owners']] == [
        (w['anna'], '2025-08-15'), (bernd, '2025-08-31'), (carla, None)]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('sale_day,seller_amount,buyer_amount,seller_months,buyer_months', [
    # Plan 15.07.-10.09.2026, 3,000.00 = 3 x 1,000.00, due on the 1st: July is due on the plan's first day
    # 15.07., August on 03.08., September on 01.09. (#898). Sold 10.07., before the plan starts:
    # the buyer owes everything, the seller nothing.
    ('2026-07-10', '0.00', '3000.00', [], [7, 8, 9]),
    # Sold 20.07.: the seller owes July in full, the buyer August and September (was 294.12 / 2,705.88).
    ('2026-07-20', '1000.00', '2000.00', [7], [8, 9]),
    # Sold 03.08., the due date of August: the buyer owes August; sold 04.08. the seller does.
    ('2026-08-03', '1000.00', '2000.00', [7], [8, 9]),
    ('2026-08-04', '2000.00', '1000.00', [7, 8], [9]),
    # Sold 05.09. inside the last month, after September's due date 01.09.: the seller owes all three
    # (was 2,400.00 / 600.00 by the plan days).
    ('2026-09-05', '3000.00', '0.00', [7, 8, 9], []),
    # Sold 20.09., after the plan end: the seller owned the unit on every due date.
    ('2026-09-20', '3000.00', '0.00', [7, 8, 9], []),
])
async def test_the_owner_on_each_due_date_of_a_mid_month_plan_owes_the_whole_instalment(
        client_a_admin, seed_data, sale_day, seller_amount, buyer_amount, seller_months, buyer_months):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2026-07-15', period_end='2026-09-10',
                               amount='3000.00', plan_year=2026)
    seller = w['anna']
    buyer = await _sell_unit(api, w['unit'], str(date.fromordinal(date.fromisoformat(sale_day).toordinal() - 1)),
                             sale_day)
    expected = {seller: Decimal(seller_amount), buyer: Decimal(buyer_amount)}
    months = {seller: seller_months, buyer: buyer_months}
    period = {'period_start': w['period_start'], 'period_end': w['period_end'], 'economic_plan_id': w['plan']}
    offer = (await api.get(f"/api/economic-plans/{w['plan']}/hausgeld-booking")).json()
    # The statement's roster: the plan line's owner and everybody who owned a day of its period.
    result = await _finalize_single_run(api, w, [seller] + ([buyer] if sale_day <= w['period_end'] else []))
    soll = {oid: Decimal(o['plan_soll']) for o in result['block_results'] for oid in o['owner_profile_ids']}
    # The unit owes all three installments whoever owes which (#1125); who owes each is the owner on its due date,
    # which the Hausgeld offer, dunning and the settlement's plan Soll all give each owner the same way.
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    assert ledger.status_code == 200, ledger.text
    assert Decimal(ledger.json()['soll_total']) == Decimal('3000.00')
    assert [i['period_month'] for i in ledger.json()['open_items']] == [7, 8, 9]
    # The offer is one row per month of the unit with the unit's whole installment, 1,000.00 whoever owes it; the row
    # carries the owner on its due date as its one debtor.
    assert [(row['unit_id'], row['period_month'], row['amount']) for row in offer] == [
        (w['unit'], month, '1000.00') for month in (7, 8, 9)]
    for owner in (seller, buyer):
        offered = [(row['period_month'], Decimal(row['amount'])) for row in offer if row['debtor_ids'] == [owner]]
        assert [m for m, _ in offered] == months[owner]
        assert sum((a for _, a in offered), Decimal('0.00')) == expected[owner]
        if months[owner]:
            # One notice per group of owners (#788, #1127): the months this owner owed.
            first, last = months[owner][0], months[owner][-1]
            notice = await api.post('/api/dunning/owner', json={
                **period, 'period_start': f'2026-{first:02d}-01', 'period_end': f'2026-{last:02d}-{monthrange(2026, last)[1]:02d}',
                'unit_id': w['unit'], 'reference_date': '2027-01-15'})
            assert notice.status_code == 201, notice.text
            assert Decimal(notice.json()['principal_amount']) == expected[owner]
            assert [i['period_month'] for i in notice.json()['included_items']] == months[owner]
        assert soll.get(owner, Decimal('0.00')) == expected[owner]
    assert sum(soll.values()) == Decimal('3000.00')
    # A period over both groups is refused; over one group it is the unit's whole claim.
    whole = await api.post('/api/dunning/owner', json={**period, 'unit_id': w['unit'], 'reference_date': '2027-01-15'})
    if seller_months and buyer_months:
        assert whole.status_code == 422 and whole.json()['detail']['code'] == 'dunning_unit_owners_changed', whole.text
    else:
        assert whole.status_code == 201 and whole.json()['principal_amount'] == '3000.00', whole.text
    assert result['engine_version'] == 'm4.20.0'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_short_plan_splits_the_planned_soll_between_dated_owners(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00')
    bernd = await _sell_unit(api, w['unit'], '2025-07-31', '2025-08-01')
    result = await _finalize_single_run(api, w, [w['anna'], bernd])
    owners = {oid: statement_block(result, oid) for oid in (w['anna'], bernd)}
    assert owners[w['anna']]['plan_soll'] == '1000.00'
    assert owners[bernd]['plan_soll'] == '2000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_reserve_covers_only_the_unpaid_dated_soll(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    for oid, payments, month in ((w['anna'], (('6000.00', 'HAUSGELD_VORSCHUSS'),), 6),
                                 (bernd, (('5500.00', 'HAUSGELD_VORSCHUSS'), ('500.00', 'RUECKLAGENANTEIL')), 7)):
        for amount, payment_type in payments:
            response = await api.post('/api/payments', json={'bank_account_id': w['bank'],
                'owner_profile_id': oid, 'direction': 'IN', 'amount': amount,
                'value_date': f'2025-{month:02d}-01', 'payment_type': payment_type,
                'period_year': 2025, 'period_month': month})
            assert response.status_code == 201, response.text
            assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert {r['owner_profile_id']: r['paid_total'] for r in derived} == {
        w['anna']: '6000.00', bernd: '6000.00'}
    values = {'paid_advances': derived}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    owners = {oid: statement_block(response.json(), oid) for oid in (w['anna'], bernd)}
    # Costs equal the plan: the unit's Spitze is 0.00 and nobody owes a difference (#899; was -49.32 / 49.32 by days).
    assert (owners[w['anna']]['plan_soll'], owners[w['anna']]['payment_amount']) == ('6000.00', '0.00')
    assert (owners[bernd]['plan_soll'], owners[bernd]['payment_amount']) == ('6000.00', '0.00')
    # Bernd's covered 500.00 leaves the reserve: a SPLIT_RESERVE correction of -500.00.
    ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    corrections = [row for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE']
    assert [(row['unit_id'], row['since'], row.get('owner_profile_id'), row['amount']) for row in corrections] == [
        (w['unit'], '2025-07-01', None, '-500.00')]
    assert (ledger['contributions_total'], ledger['closing_balance']) == ('0.00', '0.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_covered_reserve_stays_in_the_reserve_ledger(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    for oid, payments, month in ((w['anna'], (('6000.00', 'HAUSGELD_VORSCHUSS'), ('500.00', 'RUECKLAGENANTEIL')), 6),
                                 (bernd, (('6000.00', 'HAUSGELD_VORSCHUSS'),), 7)):
        for amount, payment_type in payments:
            response = await api.post('/api/payments', json={'bank_account_id': w['bank'],
                'owner_profile_id': oid, 'direction': 'IN', 'amount': amount,
                'value_date': f'2025-{month:02d}-01', 'payment_type': payment_type,
                'period_year': 2025, 'period_month': month})
            assert response.status_code == 201, response.text
            assert (await api.post(f"/api/payments/{response.json()['id']}/book")).status_code == 200
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert {r['owner_profile_id']: r['paid_total'] for r in derived} == {
        w['anna']: '6000.00', bernd: '6000.00'}
    values = {'paid_advances': derived}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    owners = {oid: statement_block(response.json(), oid) for oid in (w['anna'], bernd)}
    assert (owners[w['anna']]['plan_soll'], owners[w['anna']]['payment_amount']) == ('6000.00', '0.00')
    # Anna's Soll is covered by her Hausgeld: her 500.00 reserve is not counted and stays.
    ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    assert [row for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE'] == []
    assert (ledger['contributions_total'], ledger['closing_balance']) == ('500.00', '500.00')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_late_cash_uses_the_frozen_m4_4_0_soll(client_a_admin, seed_data, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import weg_settlement_service as service
    from app.services.payment_service import PaymentService
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    # Simulate the m4.4.0 basis: the Soll is the frozen plan line, never divided.
    monkeypatch.setattr(PaymentService, 'owner_plan_charge_totals', AsyncMock(
        return_value={(uuid.UUID(w['unit']), uuid.UUID(w['anna'])): (Decimal('12000.00'), Decimal('12000.00'))}))
    monkeypatch.setattr(service, 'ENGINE_VERSION', 'm4.4.0')
    await _book_payment(api, w, w['anna'], '6000.00', 'HAUSGELD_VORSCHUSS', '2025-06-01')
    await _book_payment(api, w, bernd, '5500.00', 'HAUSGELD_VORSCHUSS', '2025-07-01')
    await _book_payment(api, w, bernd, '500.00', 'RUECKLAGENANTEIL', '2025-07-01')
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert {r['owner_profile_id']: r['paid_total'] for r in derived} == {
        w['anna']: '6000.00', bernd: '5500.00'}
    values = {'paid_advances': derived}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    # The m4.4.0 year keeps Bernd's 500.00 in the reserve; no correction was stored.
    frozen = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    assert frozen['contributions_total'] == '500.00'
    # From here the live derivation rules again: the late cash must not re-decide 2025.
    monkeypatch.undo()
    # A late 100.00 Hausgeld from Bernd dated 15.12.2025 must not re-decide 2025.
    await _book_payment(api, w, bernd, '100.00', 'HAUSGELD_VORSCHUSS', '2025-12-15')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    assert (ledger['late_cash_total'], ledger['closing_balance']) == ('0.00', '500.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_late_cash_of_a_finalized_year_survives_a_later_history_edit(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _book_payment(api, w, w['anna'], '6000.00', 'HAUSGELD_VORSCHUSS', '2025-06-01')
    await _book_payment(api, w, bernd, '5500.00', 'HAUSGELD_VORSCHUSS', '2025-07-01')
    await _book_payment(api, w, bernd, '500.00', 'RUECKLAGENANTEIL', '2025-07-01')
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    values = {'paid_advances': derived}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    # By hand: Bernd's Soll is 6.000,00 (six installments of 1.000,00), his Hausgeld 5.500,00 leaves 500,00 of it unpaid, which his
    # share of 500,00 covers; the plan has no reserve, so 500 + 0 - 0 = 500,00 leave the reserve and 2025 froze contributions 0,00.
    frozen = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    assert (frozen['contributions_total'], frozen['closing_balance']) == ('0.00', '0.00')
    # A late share of 100,00 dated 15.12.2025 is carried by 2026, which has no Soll to cover it with: it books 100,00 and recovers
    # nothing of 2025.
    await _book_payment(api, w, bernd, '100.00', 'RUECKLAGENANTEIL', '2025-12-15')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    ledger = (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()
    assert (ledger['late_cash_total'], ledger['closing_balance']) == ('100.00', '100.00')
    # A later correction of the 2025 history (Anna until 31.05., Bernd from 01.06.) must not move 2025.
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('UPDATE ownership_history SET valid_to=%s WHERE unit_id=%s AND owner_profile_id=%s',
            ('2025-06-01', w['unit'], w['anna']))
        cursor.execute('UPDATE ownership_history SET valid_from=%s WHERE unit_id=%s AND owner_profile_id=%s',
            ('2025-06-01', w['unit'], bernd))
    edited = (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()
    assert (edited['late_cash_total'], edited['closing_balance']) == ('100.00', '100.00')
    assert (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json() == frozen


@pytest.mark.asyncio
async def test_zero_dated_soll_is_no_soll_for_the_reserve_ledger(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    # Bernd buys on 20.12.2025, after the last due date of the plan: he holds the unit in 2025 with a dated Soll of 0.00 (no
    # entry). Before #917 this scenario was Anna's, who sold on 31.12.2024 and held no unit in 2025: she is a former owner,
    # whose reserve share the statement credits in full (test_weg_former_owner_reserve_share.py), so it moved to a holder.
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-19', '2025-12-20')
    # Bernd's 100.00 Hausgeld refund and his 500.00 reserve in 2025.
    await _book_payment(api, w, bernd, '100.00', 'HAUSGELD_VORSCHUSS', '2025-12-22', direction='OUT')
    await _book_payment(api, w, bernd, '500.00', 'RUECKLAGENANTEIL', '2025-12-22')
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = (await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')).json()
    assert {r['owner_profile_id'] for r in derived} == {anna, bernd}
    assert next(r['paid_total'] for r in derived if r['owner_profile_id'] == bernd) == '-100.00'
    # Without a Soll the reserve cannot cover negative Hausgeld: no correction, the 500.00 stays.
    ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    assert [row for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE'] == []
    assert ledger['contributions_total'] == '500.00'


async def _finalize_asset_report(api, w, year):
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    report = response.json()['id']
    values = {'bank_balances': [{'bank_account_id': w['bank'], 'label': 'Giro',
        'account_type': 'LAUFEND', 'balance': '0.00'}], 'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', report, values)
    response = await api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=values)
    assert response.status_code == 200, response.text
    return report


@pytest.mark.asyncio
async def test_a_late_hausgeld_payment_after_an_asset_report_without_a_statement_recovers_nothing_of_its_year(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _book_payment(api, w, w['anna'], '11500.00', 'HAUSGELD_VORSCHUSS', '2025-06-01')
    await _book_payment(api, w, w['anna'], '500.00', 'RUECKLAGENANTEIL', '2025-06-01')
    # Only the 2025 asset report is finalized; it computes its reserve from the record of its period. By hand: Soll 12.000,00, Hausgeld
    # 11.500,00, so the share of 500,00 is covered by min(500, 12.000 - 11.500) = 500 and, the plan having no reserve, 500 + 0 - 0 =
    # 500,00 leave the reserve: contributions 500 - 500 = 0,00.
    report = await _finalize_asset_report(api, w, 2025)
    frozen = (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()
    assert frozen['contributions_total'] == '0.00'
    # A late 100,00 Hausgeld from Anna dated 15.12.2025 brings no reserve (the plan has none) and the closed year is not covered
    # again: nothing returns to the reserve, 0,00.
    await _book_payment(api, w, w['anna'], '100.00', 'HAUSGELD_VORSCHUSS', '2025-12-15')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    assert (ledger['late_cash_total'], ledger['closing_balance']) == ('0.00', '0.00')
    assert (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json() == frozen


@pytest.mark.asyncio
async def test_late_cash_of_an_old_basis_asset_report_uses_the_undated_lines(
        client_a_admin, seed_data, monkeypatch):
    from app.services import weg_settlement_service as service
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _book_payment(api, w, w['anna'], '6000.00', 'HAUSGELD_VORSCHUSS', '2025-06-01')
    await _book_payment(api, w, bernd, '5500.00', 'HAUSGELD_VORSCHUSS', '2025-07-01')
    await _book_payment(api, w, bernd, '500.00', 'RUECKLAGENANTEIL', '2025-07-01')
    # The year is frozen without the Soll key, as asset reports were before #402.
    original_builder = service.build_asset_report_payload
    def legacy_builder(inp, result):
        payload = original_builder(inp, result)
        payload['inputs'].pop('plan_advances', None)
        return payload
    monkeypatch.setattr(service, 'build_asset_report_payload', legacy_builder)
    report = await _finalize_asset_report(api, w, 2025)
    monkeypatch.undo()
    frozen = (await api.get(f'/api/weg-settlements/{report}/reserve-ledger')).json()
    assert frozen['contributions_total'] == '0.00'
    # Main's basis for such a year is the plan's undated line totals: Bernd has
    # no line, so his late 100.00 Hausgeld dated 15.12.2025 books no correction.
    await _book_payment(api, w, bernd, '100.00', 'HAUSGELD_VORSCHUSS', '2025-12-15')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    assert (ledger['late_cash_total'], ledger['closing_balance']) == ('0.00', '0.00')


@pytest.mark.asyncio
async def test_a_year_without_a_plan_freezes_an_explicit_empty_soll(client_a_admin, seed_data):
    api = client_a_admin
    property_response = await api.post('/api/properties', json={
        'name': 'WEG Ohneplan 1', 'management_type': 'WEG', 'mea_denominator': 1000})
    assert property_response.status_code == 201, property_response.text
    property_id = property_response.json()['id']
    unit_response = await api.post('/api/units', json={'property_id': property_id, 'number': '1',
        'usage_type': 'WOHNUNG', 'mea': '1000', 'area': '100'})
    assert unit_response.status_code == 201, unit_response.text
    unit_id = unit_response.json()['id']
    person = await api.post('/api/persons', json={'first_name': 'Anna', 'last_name': 'Alt'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    anna = owner.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': unit_id, 'owner_profile_id': anna,
        'valid_from': '2020-01-01'})
    assert response.status_code == 201, response.text
    bank = await api.post('/api/bank-accounts', json={'property_id': property_id,
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Girokonto'})
    assert bank.status_code == 201, bank.text
    w = {'property': property_id, 'unit': unit_id, 'anna': anna, 'bank': bank.json()['id']}
    await _book_payment(api, w, anna, '500.00', 'RUECKLAGENANTEIL', '2025-06-01')
    report = await _finalize_asset_report(api, w, 2025)
    # The frozen Soll is an explicit empty list, never a silently missing key.
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT snapshot_payload FROM settlement_run WHERE id=%s', (report,))
        payload = cursor.fetchone()[0]
    assert payload['inputs']['plan_advances'] == []
    # A late 100.00 reserve from Anna dated 15.12.2025 books cash, no correction.
    await _book_payment(api, w, anna, '100.00', 'RUECKLAGENANTEIL', '2025-12-15')
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, response.text
    ledger = (await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")).json()
    assert [row for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE'] == []
    assert (ledger['late_cash_total'], ledger['closing_balance']) == ('100.00', '600.00')


@pytest.mark.parametrize('engine', [
    pytest.param('owner-walk', marks=pytest.mark.engine_m4_19),
    pytest.param('blocks', marks=pytest.mark.engine_m4_20),
])
@pytest.mark.asyncio
async def test_ended_ownership_without_successor_is_refused_by_the_statement_and_the_unit_account(
        client_a_admin, seed_data, engine):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    old = (await api.get('/api/ownership', params={'unit_id': w['unit']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2024-12-31'})
    assert response.status_code == 200, response.text
    params = {'economic_plan_id': w['plan'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    # The account of the unit needs no owner walk for its Soll: a unit nobody owns owes its installments to unknown debtors.
    unowned = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=params)
    assert unowned.status_code == 200, unowned.text
    assert (unowned.json()['soll_total'], unowned.json()['owners']) == ('12000.00', [])
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': w['plan'], 'period_start': w['period_start'], 'period_end': w['period_end']})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')
    assert derived.status_code == 422, derived.text
    values = {'paid_advances': [{'owner_profile_id': w['anna'], 'paid_total': '0.00'}]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/compute', json=values)
    assert response.status_code == 422, response.text
    assert response.json()['detail'] == derived.json()['detail']
    # A payment without a unit is weighed by the walk, and a history the frozen lines cannot follow refuses it with the
    # unit account error (#668). The owner walk of the statement said the same sentence; the block statement names the
    # unit and the due day nobody owned it on (#1128): the first instalment of the plan year is due on the 1st, which
    # New Year's Day moves to Thursday 02.01.2025.
    paid = await api.post('/api/payments', json={'bank_account_id': w['bank'], 'direction': 'IN', 'amount': '100.00',
        'value_date': '2025-03-05', 'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': w['anna'],
        'period_year': 2025, 'period_month': 3})
    assert paid.status_code == 201, paid.text
    assert (await api.post(f"/api/payments/{paid.json()['id']}/book")).status_code == 200
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=params)
    assert ledger.status_code == 422, ledger.text
    if engine == 'owner-walk':
        assert ledger.json()['detail'] == derived.json()['detail']
    else:
        assert ledger.json()['detail']['code'] == 'hausgeld_ownership_invalid'
        assert derived.json()['detail'] == {'code': 'weg_unit_owners_unknown',
                                            'message': 'Für Einheit 1 sind die Eigentümer am 02.01.2025 nicht bekannt.'}


def test_dated_plan_soll_divides_the_planned_amount_by_the_dated_charges():
    from app.services.payment_service import dated_plan_soll
    unit, anna, bernd = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    shares = {(unit, anna): (Decimal('3000.00'), Decimal('250.00')),
              (unit, bernd): (Decimal('0.00'), Decimal('500.00'))}
    assert dated_plan_soll(shares) == {anna: Decimal('1000.00'), bernd: Decimal('2000.00')}


def test_dated_plan_soll_keeps_the_planned_amount_without_dated_charges():
    from app.services.payment_service import dated_plan_soll
    unit, anna, bernd = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    shares = {(unit, anna): (Decimal('3000.00'), Decimal('0.00')),
              (unit, bernd): (Decimal('0.00'), Decimal('0.00'))}
    assert dated_plan_soll(shares) == {anna: Decimal('3000.00')}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_unit_without_owner_change_keeps_its_planned_soll(client_a_admin, m4_seed):
    api, w = client_a_admin, m4_seed
    old = (await api.get('/api/ownership', params={'unit_id': w['u1']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2025-06-15'})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    successor = owner.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': w['u1'], 'owner_profile_id': successor,
        'valid_from': '2025-06-16'})
    assert response.status_code == 201, response.text
    plan = await _create_and_finalize_plan(api, w)
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'}
                                for oid in (w['owner_a'], w['owner_b'], successor)]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    owners = {oid: statement_block(response.json(), oid) for oid in (w['owner_a'], successor, w['owner_b'])}
    # 650.00 a month, due on the 1st: June's installment is due on Monday 02.06.2025, when the seller still
    # owns the unit, so the seller owes six installments and the buyer six (#898; was 3575.00 / 4225.00).
    assert owners[w['owner_a']]['plan_soll'] == '3900.00'
    assert owners[successor]['plan_soll'] == '3900.00'
    # The unchanged unit keeps its Soll equal to the OWNER_ADVANCE planned_amount to the cent.
    assert owners[w['owner_b']]['plan_soll'] == '5200.00'


@pytest.mark.parametrize('engine', [
    pytest.param('owner-walk', marks=pytest.mark.engine_m4_19),
    pytest.param('blocks', marks=pytest.mark.engine_m4_20),
])
@pytest.mark.asyncio
async def test_invalid_ownership_history_is_refused_by_the_statement_and_the_unit_account(client_a_admin, m4_seed, engine):
    api, w = client_a_admin, m4_seed
    old = (await api.get('/api/ownership', params={'unit_id': w['u1']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2025-06-30'})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    successor = owner.json()['id']
    # A July gap: the ledger cannot identify the successors of the frozen advances.
    response = await api.post('/api/ownership', json={'unit_id': w['u1'], 'owner_profile_id': successor,
        'valid_from': '2025-08-01'})
    assert response.status_code == 201, response.text
    plan = await _create_and_finalize_plan(api, w)
    # The unit account needs no owner walk for its Soll: July of the unit has no known debtors, and the owners show the gap.
    unowned = await api.get(f"/api/payments/mietkonto/unit/{w['u1']}", params={
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert unowned.status_code == 200, unowned.text
    owners = unowned.json()['owners']
    assert '2025-06-30' in {o['valid_to'] for o in owners} and '2025-08-01' in {o['valid_from'] for o in owners}
    # A payment of the former owner without a unit is weighed by the walk, which the history refuses.
    paid = await api.post('/api/payments', json={'bank_account_id': str(w['bank_giro']), 'direction': 'IN', 'amount': '100.00',
        'value_date': '2025-03-05', 'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': str(w['owner_a']),
        'period_year': 2025, 'period_month': 3})
    assert paid.status_code == 201, paid.text
    assert (await api.post(f"/api/payments/{paid.json()['id']}/book")).status_code == 200
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['u1']}", params={
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert ledger.status_code == 422, ledger.text
    run = (await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})).json()['id']
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'}
                                for oid in (w['owner_a'], w['owner_b'], successor)]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/compute', json=values)
    assert response.status_code == 422, response.text
    if engine == 'owner-walk':
        assert response.json()['detail'] == ledger.json()['detail']
    else:
        # The block statement names the unit and the due day of the first instalment nobody owned the unit on: July's, due
        # on the 1st, a Tuesday (the seller's last day is 30.06., the successor's first 01.08.).
        assert ledger.json()['detail']['code'] == 'hausgeld_ownership_invalid'
        assert response.json()['detail'] == {'code': 'weg_unit_owners_unknown',
                                             'message': 'Für Einheit 1 sind die Eigentümer am 01.07.2025 nicht bekannt.'}


@pytest.mark.asyncio
@pytest.mark.parametrize('transfer', ['2025-01-01', '2025-12-31', '2025-07-01'])
async def test_documents_resolve_owners_on_their_key_date_and_freeze_them(
    client_a_admin, client_b_admin, m4_seed, migrator_session, transfer,
):
    from tests.test_reserve_ledger import pdf_text
    old, new, unit = m4_seed['owner_b'], m4_seed['owner_a'], m4_seed['u2']
    with psycopg2.connect(SYNC_URL) as conn:
        with conn.cursor() as cur:
            cur.execute('UPDATE ownership_history SET valid_to=%s WHERE unit_id=%s', (transfer, unit))
            cur.execute('INSERT INTO ownership_history (id, organization_id, unit_id, owner_profile_id, valid_from) '
                'VALUES (%s,%s,%s,%s,%s)', (str(uuid.uuid4()), str(m4_seed['org_a_id']), unit, new, transfer))
    plan_id = await _create_and_finalize_plan(client_a_admin, m4_seed)
    response = await client_a_admin.post('/api/weg-settlements/asset-reports', json={
        'property_id': m4_seed['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    report_id = response.json()['id']
    body = {'bank_balances': [{'bank_account_id': m4_seed['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': m4_seed['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'}],
        'receivables': [], 'payables': []}
    await attest_fixture(client_a_admin, 'settlement', report_id, body)
    response = await client_a_admin.post(f'/api/weg-settlements/asset-reports/{report_id}/finalize', json=body)
    assert response.status_code == 200, response.text
    frozen = []
    for path, expected, key in [(f'economic-plans/{plan_id}', new if transfer == '2025-01-01' else old, '2025-01-01'),
                                (f'weg-settlements/asset-reports/{report_id}', new, '2025-12-31')]:
        resource = path.replace('weg-settlements/asset-reports/', 'weg-settlements/')
        response = await client_a_admin.get('/api/' + resource)
        assert response.status_code == 200, response.text
        recipients = response.json()['addressees']
        assert len(recipients) == 2  # One per unit, including the unchanged unit 1.
        recipient = next(r for r in recipients if r['unit_id'] == unit)
        assert recipient['owner_profile_id'] == expected and recipient['key_date'] == key
        assert (await client_b_admin.get('/api/' + resource)).status_code == 404
        assert (await client_b_admin.get('/api/' + path + '/pdf')).status_code == 404
        pdf = (await client_a_admin.get('/api/' + path + '/pdf')).content
        assert 'Eigentümer am ' + '.'.join(reversed(key.split('-'))) in pdf_text(pdf)
        frozen.append((path, response.json(), pdf))
    # Later master-data changes must not change finalized recipients or PDFs.
    with psycopg2.connect(SYNC_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE person SET first_name='Changed' WHERE id=%s", (m4_seed['person_a'],))
    for path, data, pdf in frozen:
        assert (await client_a_admin.get('/api/' + path.replace('weg-settlements/asset-reports/', 'weg-settlements/'))).json() == data
        assert (await client_a_admin.get('/api/' + path + '/pdf')).content == pdf


@pytest.mark.asyncio
async def test_asset_report_recipients_have_authoritative_retention_bindings(worker_tenant, client_b_admin):
    # The whole-organization planner must use this report's bounded corpus,
    # independently of unrelated financial fixtures accumulated by the shard.
    client_a_admin, seed = worker_tenant
    m4_seed = _seed_weg(seed)
    response = await client_a_admin.post('/api/weg-settlements/asset-reports', json={
        'property_id': m4_seed['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    report_id = response.json()['id']
    body = {'bank_balances': [{'bank_account_id': m4_seed['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': '0.00'},
        {'bank_account_id': m4_seed['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': '0.00'}],
        'receivables': [], 'payables': []}
    await attest_fixture(client_a_admin, 'settlement', report_id, body)
    response = await client_a_admin.post(f'/api/weg-settlements/asset-reports/{report_id}/finalize', json=body)
    assert response.status_code == 200, response.text
    with psycopg2.connect(SYNC_URL) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT entity FROM privacy_retention_facts(%s,%s) WHERE kind=%s',
                (str(m4_seed['org_a_id']), m4_seed['person_b'], 'settlement_run'))
            assert report_id in {str(row[0]) for row in cur.fetchall()}
            # The report 2025 is written on the day of this run (German time), and its lines keep its recipients to the end of that
            # year plus eight, longer than its period alone (31.12.2033).
            cur.execute("SELECT (finalized_at AT TIME ZONE 'Europe/Berlin')::date FROM settlement_run WHERE id=%s", (report_id,))
            written = date(cur.fetchone()[0].year + 8, 12, 31)
            cur.execute("SELECT retention_until FROM organization_retention_plan(%s) WHERE entity='person' AND identity->>'id'=%s",
                (str(m4_seed['org_a_id']), m4_seed['person_b']))
            assert cur.fetchone()[0] == written

            cur.execute('UPDATE ownership_history SET valid_to=%s WHERE owner_profile_id=%s',
                ('2026-01-01', m4_seed['owner_b']))
    url = f"/api/dsgvo/persons/{m4_seed['person_b']}"
    before_pdf = (await client_a_admin.get(f'/api/weg-settlements/asset-reports/{report_id}/pdf')).content
    status = await client_a_admin.get(url + '/status')
    assert status.status_code == 200, status.text
    assert status.json()['decision'] == 'RESTRICT'
    assert status.json()['governing_retention_until'] == written.isoformat()
    assert any(b['entity_id'] == report_id for b in status.json()['bindings'])
    assert (await client_b_admin.get(url + '/status')).status_code == 404
    deletion = await client_a_admin.post(url + '/request-deletion')
    assert deletion.status_code == 200, deletion.text
    assert deletion.json()['applied'] == 'RESTRICTED'
    disclosure = await client_a_admin.get(url + '/export')
    assert disclosure.status_code == 200, disclosure.text
    assert disclosure.json()['person']['first_name'] == 'Berta'
    assert (await client_a_admin.get(f'/api/weg-settlements/asset-reports/{report_id}/pdf')).content == before_pdf
    from importlib import import_module
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    engine = create_engine(SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin(), Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match='Cannot remove retained'):
                import_module('migrations.versions.0162_report_recipient_retention').downgrade()
    finally:
        engine.dispose()


@pytest.mark.parametrize("path, message", [
    ("economic-plans", "Wirtschaftsplan nicht gefunden."),
    ("payments", "Zahlung nicht gefunden."),
    ("weg-settlements", "WEG-Abrechnung nicht gefunden."),
    ("weg-settlements/{id}/input-owners", "WEG-Abrechnung nicht gefunden."),
])
async def test_missing_detail_has_exact_german_message(client_a_admin, client_unauth, path, message):
    missing = "00000000-0000-0000-0000-000000000000"
    path = path.format(id=missing) if "{id}" in path else f"{path}/{missing}"
    response = await client_a_admin.get(f"/api/{path}")
    assert response.status_code == 404
    assert response.json() == {"detail": message}
    assert (await client_unauth.get(f"/api/{path}")).status_code == 401


@pytest.mark.asyncio
async def test_foreign_details_match_missing_german_responses(client_a_admin, client_b_admin, m4_seed):
    plan = await _create_and_finalize_plan(client_a_admin, m4_seed)
    payment = await client_a_admin.post("/api/payments", json={
        "bank_account_id": m4_seed["bank_giro"], "owner_profile_id": m4_seed["owner_a"],
        "direction": "IN", "amount": "600.00", "value_date": "2026-01-05",
        "payment_type": "HAUSGELD_VORSCHUSS"})
    assert payment.status_code == 201, payment.text
    run = await client_a_admin.post("/api/weg-settlements", json={
        "property_id": m4_seed["property"], "economic_plan_id": plan,
        "period_start": "2025-01-01", "period_end": "2025-12-31"})
    assert run.status_code == 201, run.text
    for path, record_id, message in [
        ("economic-plans/{id}", plan, "Wirtschaftsplan nicht gefunden."),
        ("payments/{id}", payment.json()["id"], "Zahlung nicht gefunden."),
        ("weg-settlements/{id}", run.json()["id"], "WEG-Abrechnung nicht gefunden."),
        ("weg-settlements/{id}/input-owners", run.json()["id"], "WEG-Abrechnung nicht gefunden."),
    ]:
        foreign = await client_b_admin.get("/api/" + path.format(id=record_id))
        missing = await client_b_admin.get("/api/" + path.format(id=uuid.UUID(int=0)))
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json() == {"detail": message}


# Resolution authority for special levies uses the existing frozen-levy fixtures.
from tests.test_special_levy import (  # noqa: E402
    levy_db as levy_db, levy_fixture as levy_fixture, client as levy_client,
    body as levy_body, create as create_levy,
)


@pytest.mark.asyncio
async def test_resolution_levy_missing_reference_creates_nothing(levy_db, levy_fixture):
    ids = levy_fixture
    async with levy_client(ids) as api:
        for supplied in (False, True):
            payload = levy_body(ids)
            if supplied:
                payload['resolution_id'] = None
            else:
                payload.pop('resolution_id')
            answer = await api.post('/api/special-levies', json=payload)
            assert answer.status_code == 422, answer.text
            assert answer.json()['detail'] == 'Eine Sonderumlage braucht einen Beschluss.'
    assert await levy_db.scalar(text('SELECT count(*) FROM special_levy WHERE organization_id=:org'), ids) == 0
    assert await levy_db.scalar(text("SELECT count(*) FROM audit_event WHERE organization_id=:org AND entity_type='special_levy'"), ids) == 0


async def legacy_levy(db, ids):
    """Synthetic historical row through the trusted migrator, never ordinary creation."""
    levy = uuid.uuid4()
    params = {**ids, 'levy': levy}
    await db.execute(text("INSERT INTO special_levy(id,organization_id,property_id,accounting_scope_id,amount,due_date) VALUES (:levy,:org,:property,:scope,1200,'2026-07-01')"), params)
    for unit, owner, history, mea in zip(ids['units'], ids['owners'], ids['histories'], ids.get('legacy_meas', [300, 300, 400]), strict=True):
        await db.execute(text("INSERT INTO special_levy_allocation(organization_id,property_id,special_levy_id,unit_id,owner_profile_id,ownership_history_id,mea,amount) VALUES (:org,:property,:levy,:unit,:owner,:history,:mea,:amount)"),
            {**params, 'unit': unit, 'owner': owner, 'history': history, 'mea': mea, 'amount': Decimal('1.20') * mea})
    await db.commit()
    return levy


@pytest.mark.asyncio
async def test_resolution_levy_links_once_and_preserves_all_frozen_evidence(levy_db, levy_fixture):
    ids = levy_fixture
    levy = await legacy_levy(levy_db, ids)
    params = {'levy': levy}
    before = await levy_db.scalar(text('SELECT to_jsonb(l) FROM special_levy l WHERE id=:levy'), params)
    allocations = (await levy_db.execute(text('SELECT to_jsonb(a) FROM special_levy_allocation a WHERE special_levy_id=:levy ORDER BY id'), params)).scalars().all()
    await levy_db.commit()
    async with levy_client(ids) as api:
        route = f'/api/special-levies/{levy}/resolution'
        for _ in range(2):
            answer = await api.put(route, json={'resolution_id': str(ids['resolution'])})
            assert answer.status_code == 200, answer.text
            assert answer.json()['resolution_id'] == str(ids['resolution'])
        for reference in (None, str(uuid.uuid4())):
            answer = await api.put(route, json={'resolution_id': reference})
            assert answer.status_code in (409, 422), answer.text
    after = await levy_db.scalar(text('SELECT to_jsonb(l) FROM special_levy l WHERE id=:levy'), params)
    assert {k: v for k, v in after.items() if k != 'resolution_id'} == {k: v for k, v in before.items() if k != 'resolution_id'}
    assert (await levy_db.execute(text('SELECT to_jsonb(a) FROM special_levy_allocation a WHERE special_levy_id=:levy ORDER BY id'), params)).scalars().all() == allocations
    assert await levy_db.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=:levy AND action='special_levy.resolution_linked'"), params) == 1


@pytest.mark.asyncio
async def test_resolution_levy_rejects_unadopted_sources_for_creation_and_link(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.execute(text("UPDATE resolution SET result='ABGELEHNT' WHERE id=:resolution"), ids)
    levy = await legacy_levy(levy_db, ids)
    async with levy_client(ids) as api:
        answer = await api.post('/api/special-levies', json=levy_body(ids))
        assert answer.status_code == 422, answer.text
        answer = await api.put(f'/api/special-levies/{levy}/resolution', json={'resolution_id': str(ids['resolution'])})
        assert answer.status_code == 422, answer.text
    assert await levy_db.scalar(text('SELECT resolution_id FROM special_levy WHERE id=:id'), {'id': levy}) is None


@pytest.mark.asyncio
async def test_resolution_levy_concurrent_link_is_atomic(levy_db, levy_fixture):
    import asyncio
    ids = levy_fixture
    levy = await legacy_levy(levy_db, ids)
    other = uuid.uuid4()
    await levy_db.execute(text("INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result) VALUES (:id,:org,:meeting,'Second authority',2,0,0,'ANGENOMMEN')"), {**ids, 'id': other})
    await levy_db.commit()
    async def link(reference):
        async with levy_client(ids) as api:
            return await api.put(f'/api/special-levies/{levy}/resolution', json={'resolution_id': str(reference)})
    answers = await asyncio.gather(link(ids['resolution']), link(other))
    assert sorted(a.status_code for a in answers) == [200, 409]
    winner = next(a.json()['resolution_id'] for a in answers if a.status_code == 200)
    answers = await asyncio.gather(link(winner), link(winner))
    assert [a.status_code for a in answers] == [200, 200]
    assert await levy_db.scalar(text('SELECT resolution_id::text FROM special_levy WHERE id=:id'), {'id': levy}) == winner


@pytest.mark.asyncio
async def test_resolution_levy_foreign_property_missing_and_readonly_links_are_refused(levy_db, levy_fixture, client_b_admin):
    ids = levy_fixture
    levy = await legacy_levy(levy_db, ids)
    foreign = uuid.uuid4()
    meeting = uuid.uuid4()
    await levy_db.execute(text("INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status) VALUES (:id,:org,:other_property,'2026-05-15','','ORDENTLICH','HELD')"), {**ids, 'id': meeting})
    await levy_db.execute(text("INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result) VALUES (:id,:org,:meeting,'Foreign roof',2,0,0,'ANGENOMMEN')"), {**ids, 'id': foreign, 'meeting': meeting})
    await levy_db.commit()
    route = f'/api/special-levies/{levy}/resolution'
    response = await client_b_admin.post('/api/properties', json={'name': 'Foreign authority', 'management_type': 'WEG'})
    assert response.status_code == 201, response.text
    response = await client_b_admin.post('/api/meetings', json={'property_id': response.json()['id'],
        'meeting_date': '2026-05-15', 'meeting_type': 'ORDENTLICH', 'location': 'Foreign meeting'})
    assert response.status_code == 201, response.text
    response = await client_b_admin.post('/api/meetings/resolutions', json={'meeting_id': response.json()['id'],
        'wording': 'Foreign authority', 'votes_yes': 1, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    assert response.status_code == 201, response.text
    foreign_org = uuid.UUID(response.json()['id'])
    async with levy_client(ids) as api:
        for reference in (foreign, foreign_org, uuid.uuid4()):
            response = await api.post('/api/special-levies', json=levy_body(ids, resolution_id=str(reference)))
            assert response.status_code == 404, response.text
            response = await api.put(route, json={'resolution_id': str(reference)})
            assert response.status_code == 404, response.text
    async with levy_client(ids, 'readonly') as api:
        assert (await api.put(route, json={'resolution_id': str(ids['resolution'])})).status_code == 403
    assert (await client_b_admin.put(route, json={'resolution_id': str(ids['resolution'])})).status_code == 404
    assert (await client_b_admin.post('/api/special-levies', json=levy_body(ids))).status_code == 404
    assert await levy_db.scalar(text('SELECT resolution_id FROM special_levy WHERE id=:id'), {'id': levy}) is None


@pytest.mark.asyncio
async def test_resolution_levy_register_does_not_disclose_without_financial_read(levy_db, levy_fixture):
    ids = levy_fixture
    async with levy_client(ids) as api:
        levy = await create_levy(api, ids)
        entry = await api.post(f"/api/meetings/resolutions/{ids['resolution']}/register")
        assert entry.status_code == 201, entry.text
        answer = await api.get(f"/api/meetings/register/{ids['property']}")
        assert answer.status_code == 200
        assert answer.json()[0]['special_levies'][0]['id'] == levy['id']
    await levy_db.execute(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE id=:grant'), ids)
    await levy_db.commit()
    async with levy_client(ids) as api:
        answer = await api.get(f"/api/meetings/register/{ids['property']}")
        assert answer.status_code == 200, answer.text
        assert answer.json()[0]['special_levies'] == []
        assert (await api.put(f"/api/special-levies/{levy['id']}/resolution", json={'resolution_id': str(ids['resolution'])})).status_code == 404


@pytest.mark.asyncio
async def test_resolution_levy_database_link_keeps_every_other_column_immutable(levy_db, levy_fixture):
    from tests.test_financial_scope_boundary import actor
    from sqlalchemy.exc import DBAPIError
    ids = levy_fixture
    levy = await legacy_levy(levy_db, ids)
    ids['levy'] = levy
    await actor(levy_db, ids)
    await levy_db.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(ids['scope'])})
    for statement in (
        'UPDATE special_levy SET resolution_id=:resolution,amount=1 WHERE id=:levy',
        'UPDATE special_levy SET resolution_id=NULL WHERE id=:levy',
        'UPDATE special_levy_allocation SET amount=1 WHERE special_levy_id=:levy',
    ):
        with pytest.raises(DBAPIError):
            async with levy_db.begin_nested():
                await levy_db.execute(text(statement), ids)
    await levy_db.execute(text('UPDATE special_levy SET resolution_id=:resolution WHERE id=:levy'), ids)
    for statement in ('UPDATE special_levy SET resolution_id=NULL WHERE id=:levy',
        'UPDATE special_levy SET resolution_id=:resolution WHERE id=:levy'):
        with pytest.raises(DBAPIError):
            async with levy_db.begin_nested():
                await levy_db.execute(text(statement), ids)
    await levy_db.rollback()


def test_resolution_levy_migration_roundtrip_restores_guard_and_column_grants(run_migrations):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL
    import importlib
    migration = importlib.import_module('migrations.versions.0168_special_levy_resolution')
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            point = db.begin_nested()
            try:
                before = db.scalar(text("SELECT pg_get_functiondef('guard_special_levy()'::regprocedure)"))
                assert db.scalar(text("SELECT has_column_privilege('app_rw','special_levy','resolution_id','UPDATE')"))
                migration.downgrade()
                assert not db.scalar(text("SELECT has_column_privilege('app_rw','special_levy','resolution_id','UPDATE')"))
                migration.upgrade()
                assert db.scalar(text("SELECT pg_get_functiondef('guard_special_levy()'::regprocedure)")) == before
                assert not db.scalar(text("SELECT has_column_privilege('app_rw','special_levy','amount','UPDATE')"))
            finally:
                point.rollback()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_resolution_levy_legacy_account_and_dunning_remain_frozen_after_link(levy_db, levy_fixture):
    ids = levy_fixture
    levy = await legacy_levy(levy_db, ids)
    params = {'accounting_scope_id': str(ids['scope']), 'period_start': '2026-07-01', 'period_end': '2026-07-31'}
    async with levy_client(ids) as api:
        path = f"/api/payments/mietkonto/unit/{ids['units'][0]}"
        before = await api.get(path, params=params)
        assert before.status_code == 200 and before.json()['balance'] == '360.00', before.text
        notice = await api.post('/api/dunning/owner', json={**params,
            'unit_id': str(ids['units'][0]), 'reference_date': '2026-07-02'})
        assert notice.status_code == 201, notice.text
        assert notice.json()['principal_amount'] == '360.00'
        frozen = await levy_db.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n WHERE id=:id'), {'id': uuid.UUID(notice.json()['id'])})
        await levy_db.commit()
        linked = await api.put(f'/api/special-levies/{levy}/resolution', json={'resolution_id': str(ids['resolution'])})
        assert linked.status_code == 200, linked.text
        after = await api.get(path, params=params)
        assert after.status_code == 200 and after.json() == before.json()
    assert await levy_db.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n WHERE id=:id'), {'id': uuid.UUID(notice.json()['id'])}) == frozen


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['compute', 'finalize', 'coverage'])
@pytest.mark.parametrize('value', ['', '   ', 'not-a-number', 'NaN', 'Infinity'])
async def test_paid_amount_errors_identify_the_owner_in_german(client_a_admin, client_b_admin, m4_seed, action, value):
    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    body = {'paid_advances': [{'owner_profile_id': w['owner_a'], 'paid_total': value},
                             {'owner_profile_id': w['owner_b'], 'paid_total': '0.00'}]}
    url = f'/api/weg-settlements/{run}/{action}'
    if action == 'coverage':
        url = '/api/financial-input-coverage'
        body = {'subject_kind': 'settlement', 'subject_id': run, 'values': body,
                'reason': 'Reviewed synthetic payments', 'source_document_ids': [], 'confirmed_complete': True}
    response = await api.post(url, json=body)
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert isinstance(detail, dict), detail
    assert detail['field'] == 'paid_total'
    assert detail['owner_profile_id'] == w['owner_a']
    assert 'Hausgeld' in detail['message'] and 'kein gültiger Betrag' not in detail['message']
    if not value.strip():
        assert detail['code'] == 'financial_inputs_incomplete'
        assert detail['blockers'][0]['code'] == 'owner_payment_coverage_missing'
    else:
        assert detail['code'] == 'invalid_decimal'
    foreign = await client_b_admin.post(url, json=body)
    assert foreign.status_code == 404, foreign.text


@pytest.mark.asyncio
async def test_input_roster_keeps_original_plan_owner_after_history_correction(client_a_admin, m4_seed, app_rw_session):
    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    history = (await api.get('/api/ownership', params={'unit_id': w['u2']})).json()[0]
    response = await api.patch(f"/api/ownership/{history['id']}", json={'valid_to': '2024-12-31'})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    successor = owner.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': w['u2'], 'owner_profile_id': successor,
        'valid_from': '2025-01-01'})
    assert response.status_code == 201, response.text
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'],
        'economic_plan_id': plan, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')
    assert derived.status_code == 200, derived.text
    roster = await api.get(f'/api/weg-settlements/{run}/input-owners')
    assert roster.status_code == 200, roster.text
    expected = {w['owner_a'], w['owner_b'], successor}
    assert set(roster.json()) == {row['owner_profile_id'] for row in derived.json()} == expected
    assert all(row['paid_total'] == '0.00' for row in derived.json())
    from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
    from app.repositories.economic_plan_repo import EconomicPlanRepository

    org = uuid.UUID(str(w['org_a_id']))
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {'org': str(org)})
    original = await EconomicPlanRepository(app_rw_session, org).get_by_id(uuid.UUID(plan))
    assert await CoverageDeclarationRepository(app_rw_session, org).owner_ids(original) == expected


@pytest.mark.no_db
@pytest.mark.parametrize('payload_version,shown', [(None, False), ('m4.2.0', False), ('m4.3.0', False),
    ('m4.3.2', False), ('m4.4.0', True), ('m4.5.0', True), ('m4.6.0', True), ('m4.7.0', True), ('m4.8.0', True), ('m4.9.0', True),
    ('m4.10.0', True), ('m4.11.0', True), ('m4.12.0', True), ('m4.13.0', True)])
def test_pdf_reserve_payment_source_uses_only_the_frozen_engine_version(payload_version, shown):
    from types import SimpleNamespace
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    owner_id = uuid.UUID(int=1)
    payload = {'run_type': 'WEG_JAHRESABRECHNUNG',
        'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'result': {'owners': [{'owner_profile_id': str(owner_id), 'owner_cost_total': '4200.00',
            'abrechnungsspitze': '0.00', 'plan_soll': '7800.00', 'paid': '7800.00',
            'account_balance': '0.00', 'payment_amount': '0.00'}]}}
    if payload_version is not None:
        payload['engine_version'] = payload_version
    # Deliberately disagree: the frozen payload governs historical rendering.
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None,
        engine_version='m4.3.2' if payload_version == 'm4.4.0' else 'm4.4.0',
        period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    line = SimpleNamespace(addressee_owner_profile_id=owner_id, line_type='OWNER_COST_TOTAL',
        label='Summe anteilige Kosten (Ist)', amount=Decimal('4200.00'), sort_order=1)
    html = build_weg_jahresabrechnung_html(run, [line])
    sentence = ('Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits '
                'durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage.')
    assert (sentence in html) == shown
    if not shown:
        assert '(Periodenzuordnung, einschließlich Erstattungen). Offene oder ungebuchte Zahlungen' in html


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('hausgeld,reserve_in,reserve_out,reverse,paid,balance', [
    ('7800.00', '1000.00', '0.00', False, '7800.00', '0.00'),
    ('7000.00', '1500.00', '0.00', False, '7800.00', '0.00'),
    ('4200.00', '3600.00', '600.00', False, '7200.00', '600.00'),
    ('7800.00', '0.00', '500.00', False, '7800.00', '0.00'),
    ('8000.00', '500.00', '0.00', False, '8000.00', '-200.00'),
    ('4200.00', '3600.00', '0.00', True, '4200.00', '3600.00'),
], ids=['full-hausgeld', 'partial-hausgeld', 'reserve-refund', 'negative-reserve', 'hausgeld-credit', 'reserve-storno'])
async def test_separate_reserve_only_covers_unpaid_plan_soll(
    client_a_admin, m4_seed, hausgeld, reserve_in, reserve_out, reverse, paid, balance,
):
    from tests.test_reserve_ledger import payment

    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    await payment(api, w, hausgeld, kind='HAUSGELD_VORSCHUSS')
    if Decimal(reserve_in):
        identifier = await payment(api, w, reserve_in)
        if reverse:
            response = await api.post(f'/api/payments/{identifier}/reverse', json={'note': 'Synthetic duplicate'})
            assert response.status_code == 201, response.text
    if Decimal(reserve_out):
        response = await api.post('/api/payments', json={
            'bank_account_id': w['bank_giro'], 'owner_profile_id': w['owner_a'],
            'direction': 'OUT', 'amount': reserve_out, 'value_date': '2025-02-01',
            'payment_type': 'RUECKLAGENANTEIL', 'period_year': 2025, 'period_month': 2})
        assert response.status_code == 201, response.text
        booked = await api.post(f"/api/payments/{response.json()['id']}/book")
        assert booked.status_code == 200, booked.text
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    result = (await finalize_weg_fixture(api, response.json()['id'], w)).json()
    owner = statement_block(result, w['owner_a'])
    assert (owner['paid'], owner['account_balance'], owner['payment_amount']) == (paid, balance, balance)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_separate_reserve_covers_negative_hausgeld_up_to_the_dated_soll(client_a_admin, m4_seed):
    from tests.test_reserve_ledger import payment

    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    old = (await api.get('/api/ownership', params={'unit_id': w['u1']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2025-06-30'})
    assert response.status_code == 200, response.text
    person = await api.post('/api/persons', json={'first_name': 'Clara', 'last_name': 'Successor'})
    assert person.status_code == 201, person.text
    successor = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert successor.status_code == 201, successor.text
    oid = successor.json()['id']
    response = await api.post('/api/ownership', json={'unit_id': w['u1'], 'owner_profile_id': oid,
        'valid_from': '2025-07-01'})
    assert response.status_code == 201, response.text
    await payment(api, {**w, 'owner_a': oid}, '100.00', kind='HAUSGELD_VORSCHUSS', direction='OUT', when='2025-08-01')
    await payment(api, {**w, 'owner_a': oid}, '500.00', when='2025-08-01')
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    derived = await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')
    assert derived.status_code == 200, derived.text
    values = {'paid_advances': derived.json()}
    await attest_fixture(api, 'settlement', run, values)
    result = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert result.status_code == 200, result.text
    owner = statement_block(result.json(), oid)
    # Decision 1(b) with the dated Soll: paid = -100.00 + min(500.00, 3900.00 + 100.00) = 400.00,
    # account_balance = 3900.00 - 400.00. Clara owns unit 1 on 31.12., so its Spitze is hers: costs 4200.00 + planned
    # reserve 3600.00 - Hausgeld Soll 7800.00 = 0.00 (#899; her day-weighted share was 2117.26 - 3900.00).
    assert (owner['plan_soll'], owner['account_balance'], owner['payment_amount']) == ('3900.00', '3500.00', '3500.00')
    assert (owner['abrechnungsspitze'], [owner['unit']['abrechnungsspitze']]) == ('0.00', ['0.00'])
    assert next(o['paid_total'] for o in derived.json() if o['owner_profile_id'] == oid) == '400.00'
    # July through December carry half the unit's 3600.00 planned reserve.
    # The 500.00 share less 100.00 * 3600 / 7800 stays below that 1800.00 cap.
    ledger = (await api.get(f'/api/weg-settlements/{run}/reserve-ledger')).json()
    assert not any(row.get('correction') == 'SPLIT_RESERVE' for row in ledger['entries'])
    assert ledger['contributions_total'] == owner['subtotal_reserve'] == '453.85'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_separate_reserve_cap_applies_to_each_of_the_owners_two_units(client_a_admin, m4_seed):
    from tests.test_reserve_ledger import payment

    api, w = client_a_admin, m4_seed
    old = (await api.get('/api/ownership', params={'unit_id': w['u2']})).json()[0]
    response = await api.patch(f"/api/ownership/{old['id']}", json={'valid_to': '2024-12-31'})
    assert response.status_code == 200, response.text
    response = await api.post('/api/ownership', json={'unit_id': w['u2'],
        'owner_profile_id': w['owner_a'], 'valid_from': '2025-01-01'})
    assert response.status_code == 201, response.text
    plan = await _create_and_finalize_plan(api, w)
    await payment(api, w, '7000.00', kind='HAUSGELD_VORSCHUSS')
    await payment(api, w, '6500.00')
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    values = {'paid_advances': [{'owner_profile_id': w['owner_a'], 'paid_total': '13000.00'}]}
    await attest_fixture(api, 'settlement', run, values)
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=values)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result['block_results']) == 2
    for unit, soll in ((w['u1'], '7800.00'), (w['u2'], '5200.00')):
        block = statement_block(result, w['owner_a'], unit)
        assert (block['plan_soll'], block['paid'], block['account_balance'], block['payment_amount']) == (
            soll, soll, '0.00', '0.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_separately_paid_reserve_settles_the_complete_plan(client_a_admin, m4_seed):
    from tests.test_reserve_ledger import payment

    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w)
    for key, costs, reserve in [('owner_a', '4200.00', '3600.00'), ('owner_b', '2800.00', '2400.00')]:
        owner_world = {**w, 'owner_a': w[key]}
        await payment(api, owner_world, costs, kind='HAUSGELD_VORSCHUSS')
        await payment(api, owner_world, reserve)
    # A reversed reserve receipt contributes zero to the signed payment total.
    reversed_id = await payment(api, w, '100.00')
    reversed_receipt = await api.post(f'/api/payments/{reversed_id}/reverse', json={'note': 'Synthetic duplicate'})
    assert reversed_receipt.status_code == 201, reversed_receipt.text
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    result = (await finalize_weg_fixture(api, response.json()['id'], w)).json()
    assert len(result['block_results']) == 2
    for owner in result['block_results']:
        assert (owner['abrechnungsspitze'], owner['account_balance'], owner['payment_amount']) == (
            '0.00', '0.00', '0.00')


async def _report_draft(api, w, year):
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def _kontostaende(w, giro, ruecklage):
    return {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Giro', 'account_type': 'LAUFEND', 'balance': giro},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Reserve', 'account_type': 'RUECKLAGE', 'balance': ruecklage}],
        'receivables': [], 'payables': []}


async def _saved_kontostaende(api, run_id):
    """The Kontostand of each account that the draft answers with, keyed by account; each is a decimal string, never a number."""
    response = await api.get(f'/api/weg-settlements/{run_id}')
    assert response.status_code == 200, response.text
    saved = response.json()['saved_bank_balances']
    assert all(isinstance(item['balance'], str) for item in saved)
    return {item['bank_account_id']: Decimal(item['balance']) for item in saved}


@pytest.mark.asyncio
async def test_a_report_draft_answers_with_the_saved_kontostand_of_each_account_and_only_its_own(
        client_a_admin, client_b_admin, m4_seed):
    api, w = client_a_admin, m4_seed
    giro, reserve = str(w['bank_giro']), str(w['bank_ruecklage'])
    run_2025, run_2024, run_2023 = [await _report_draft(api, w, year) for year in (2025, 2024, 2023)]
    # Nothing saved yet: no value at all, which is not a zero.
    assert await _saved_kontostaende(api, run_2025) == {}
    await attest_fixture(api, 'settlement', run_2025, _kontostaende(w, '12345.67', '-250.00'))
    await attest_fixture(api, 'settlement', run_2024, _kontostaende(w, '0.00', '123456789012.34'))
    # Hand figures: 12.345,67 and a negative balance of 250,00; a reviewed 0,00 is an entry, not a missing one.
    assert await _saved_kontostaende(api, run_2025) == {giro: Decimal('12345.67'), reserve: Decimal('-250.00')}
    assert (await api.get(f'/api/weg-settlements/{run_2025}')).json()['saved_bank_balances'][0]['balance'] == '12345.67'
    assert await _saved_kontostaende(api, run_2024) == {giro: Decimal('0.00'), reserve: Decimal('123456789012.34')}
    # A draft of another year that has no saved values keeps none of its siblings'.
    assert await _saved_kontostaende(api, run_2023) == {}
    # The last saved Datengrundlage counts.
    await attest_fixture(api, 'settlement', run_2025, _kontostaende(w, '12000.00', '-250.00'))
    assert await _saved_kontostaende(api, run_2025) == {giro: Decimal('12000.00'), reserve: Decimal('-250.00')}
    assert (await client_b_admin.get(f'/api/weg-settlements/{run_2025}')).status_code == 404


@pytest.mark.asyncio
async def test_a_finalized_report_answers_with_no_saved_kontostand(client_a_admin, m4_seed):
    api, w = client_a_admin, m4_seed
    run_id = await _report_draft(api, w, 2025)
    values = _kontostaende(w, '500.00', '0.00')
    await attest_fixture(api, 'settlement', run_id, values)
    assert (await api.post(f'/api/weg-settlements/asset-reports/{run_id}/finalize', json=values)).status_code == 200
    assert await _saved_kontostaende(api, run_id) == {}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('prior_plan_reserve', [None, '6000.00'])
async def test_settlement_reserve_soll_uses_linked_plan_after_frozen_report(
    client_a_admin, m4_seed, prior_plan_reserve,
):
    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w) if prior_plan_reserve else None
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert report.status_code == 201, report.text
    report_id = report.json()['id']
    values = {'bank_balances': [
        {'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
        for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]],
        'receivables': [], 'payables': []}
    await attest_fixture(api, 'settlement', report_id, values)
    frozen = await api.post(f'/api/weg-settlements/asset-reports/{report_id}/finalize', json=values)
    assert frozen.status_code == 200, frozen.text
    if plan:
        correction = await api.post(f'/api/economic-plans/{plan}/correction')
        assert correction.status_code == 201, correction.text
        plan = correction.json()['id']
        values = {'planned_costs': [
            {'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege', 'planned_amount': '4000.00', 'cost_group': 'UMLAGEFAEHIG'},
            {'category_code': 'WEG_VERWALTERKOSTEN', 'label': 'Verwalter', 'planned_amount': '3000.00', 'cost_group': 'NICHT_UMLAGEFAEHIG'}],
            'reserve_contribution_total': '8000.00'}
        await attest_fixture(api, 'economic_plan', plan, values)
        finalized = await api.post(f'/api/economic-plans/{plan}/finalize', json=values)
        assert finalized.status_code == 200, finalized.text
        expected = {w['owner_a']: '4800.00', w['owner_b']: '3200.00'}
    else:
        plan = await _create_and_finalize_plan(api, w)
        expected = {w['owner_a']: '3600.00', w['owner_b']: '2400.00'}
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    result = (await finalize_weg_fixture(api, response.json()['id'], w)).json()
    for oid, reserve in expected.items():
        block = statement_block(result, oid)
        assert block['abrechnungsspitze'] == '0.00'
        assert block['plan_reserve_soll'] == reserve
    reloaded = await api.get(f'/api/weg-settlements/{report_id}')
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json() == frozen.json()


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('reserve,frozen_owners', [
    # A plan without reserve is stored with 0.00, yet the reserve ledger still plans twelve 0.00 rows
    # for every owner: the frozen input is an empty list, like plan_advances for an owner without Soll.
    ('0.00', []),
    # 0.01 by MEA 600 / 400 goes to the first owner alone; the second owner's planned share is 0.00.
    ('0.01', ['owner_a']),
])
async def test_a_settlement_freezes_no_planned_reserve_entry_for_an_owner_without_planned_reserve(
    client_a_admin, m4_seed, app_rw_session, reserve, frozen_owners,
):
    api, w = client_a_admin, m4_seed
    plan = await _create_and_finalize_plan(api, w, reserve=reserve)
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    await finalize_weg_fixture(api, run, w)
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {'org': str(w['org_a_id'])})
    payload = (await app_rw_session.execute(
        text('SELECT snapshot_payload FROM settlement_run WHERE id=:id'), {'id': run})).scalar_one()
    await app_rw_session.rollback()
    assert payload['inputs']['plan_reserve'] == [
        {'owner_profile_id': w[owner], 'plan_reserve_total': reserve} for owner in frozen_owners]
    # The Hausgeld Soll keeps both owners, and an owner without an entry has no planned reserve Soll.
    assert sorted(row['owner_profile_id'] for row in payload['inputs']['plan_advances']) == sorted(
        [w['owner_a'], w['owner_b']])
    # Each owner holds one unit alone, so a block names one owner: the planned reserve Soll of each block is the owner's.
    assert {block['owner_profile_ids'][0]: block['plan_reserve_soll'] for block in payload['result']['blocks']} == {
        w['owner_a']: reserve, w['owner_b']: '0.00'}


def test_planned_reserve_sums_the_ledger_planned_rows_per_owner():
    from app.engine.types import OwnerAdvanceInput
    from app.services.weg_settlement_service import WegSettlementService

    owner_a, owner_b = uuid.UUID(int=1), uuid.UUID(int=2)
    owner_c = uuid.UUID(int=3)
    unit_1, unit_2, unit_3 = uuid.UUID(int=11), uuid.UUID(int=12), uuid.UUID(int=13)

    def planned(unit, owner, month, amount):
        return {'kind': 'PLANNED', 'date': f'2025-{month:02d}-01', 'unit_id': str(unit),
                'owner_profile_id': str(owner), 'amount': amount}

    entries = [
        # Owner b is listed first: the result is ordered by owner id, not by row order.
        *[planned(unit_2, owner_b, month, '200.00') for month in range(1, 13)],
        planned(unit_1, owner_a, 1, '200.01'),
        *[planned(unit_1, owner_a, month, '200.00') for month in range(2, 13)],
        *[planned(unit_2, owner_a, month, '100.00') for month in range(1, 13)],
        {'kind': 'CONTRIBUTION', 'date': '2025-03-01', 'owner_profile_id': str(owner_a), 'amount': '500.00'},
        {'kind': 'PLANNED', 'date': '2025-04-01', 'unit_id': str(unit_1), 'amount': '999.00'},
        # An owner whose planned rows sum to 0.00 has no entry, like an owner without planned reserve (#449).
        *[planned(unit_3, owner_c, month, '0.00') for month in range(1, 13)],
    ]
    service = WegSettlementService.__new__(WegSettlementService)
    assert service._plan_reserve_per_owner(entries) == (
        OwnerAdvanceInput(owner_a, Decimal('3600.01')), OwnerAdvanceInput(owner_b, Decimal('2400.00')))
    assert service._plan_reserve_per_owner([]) == ()


def test_a_levy_allocated_before_the_owner_rule_is_refused_naming_levy_unit_and_due_date_in_german():
    from app.engine.weg import WegLevyOwnerError
    from app.services.weg_settlement_service import _levy_owner_refusal
    levy, unit = uuid.uuid4(), uuid.uuid4()
    detail = _levy_owner_refusal(WegLevyOwnerError(levy, Decimal('5000.00'), unit, '2', date(2026, 10, 1)))
    assert {key: detail[key] for key in ('code', 'special_levy_id', 'unit_id', 'unit_number', 'due_date')} == {
        'code': 'weg_levy_owner_mismatch', 'special_levy_id': str(levy), 'unit_id': str(unit),
        'unit_number': '2', 'due_date': '2026-10-01'}
    for expected in ('5.000,00 €', 'Einheit 2', '01.10.2026', 'Eigentümer-Historie', 'wird nicht rückwirkend umgeschrieben'):
        assert expected in detail['message']


def test_a_sole_owner_with_a_stale_share_on_the_key_date_is_refused_naming_unit_owner_and_period_in_german():
    from app.engine.weg import WegSoleOwnerShareError
    from app.services.weg_settlement_service import _sole_owner_share_refusal
    unit, owner = uuid.uuid4(), uuid.uuid4()
    detail = _sole_owner_share_refusal(
        WegSoleOwnerShareError(unit, '2', owner, date(2026, 12, 1), date(2026, 12, 31), Decimal('50.000000')), 'Carla Clever')
    assert {key: detail[key] for key in ('code', 'unit_id', 'unit_number', 'owner_profile_id', 'span_start', 'span_end',
                                          'mea_share')} == {
        'code': 'weg_sole_owner_share_mismatch', 'unit_id': str(unit), 'unit_number': '2', 'owner_profile_id': str(owner),
        'span_start': '2026-12-01', 'span_end': '2026-12-31', 'mea_share': '50.000000'}
    for expected in ('Carla Clever', 'Einheit 2', '01.12.2026', '31.12.2026', 'mit 50 eingetragen statt leer, 1 oder 100',
                     'Eigentümer-Historie', '„Korrigieren“'):
        assert expected in detail['message']


def test_two_overlapping_rows_of_one_owner_are_refused_naming_unit_owner_and_days_in_german():
    from app.engine.weg import WegOwnerOverlapError
    from app.services.weg_settlement_service import _owner_overlap_refusal
    unit, owner = uuid.uuid4(), uuid.uuid4()
    detail = _owner_overlap_refusal(
        WegOwnerOverlapError(unit, '1', owner, date(2026, 3, 1), date(2026, 9, 30)), 'Anna Alt')
    assert {key: detail[key] for key in ('code', 'unit_id', 'unit_number', 'owner_profile_id', 'period_start',
                                          'period_end')} == {
        'code': 'weg_owner_rows_overlap', 'unit_id': str(unit), 'unit_number': '1', 'owner_profile_id': str(owner),
        'period_start': '2026-03-01', 'period_end': '2026-09-30'}
    for expected in ('Anna Alt', 'Einheit 1', '01.03.2026', '30.09.2026', 'mehrfach zugleich', 'Eigentümer-Historie'):
        assert expected in detail['message']
    assert 'Miteigentum' not in detail['message']


# ---------------------------------------------------------------------------
# #904: the Jahresabrechnung counts an owner's payment in the year it was received (value date)
# ---------------------------------------------------------------------------
async def _owner_payment(api, w, owner, amount, payment_type, value_date, *, direction='IN', assigned=None,
                         reverse=False):
    """Book one owner payment; `assigned` is the (year, month) it is assigned to, a missing month or year stays empty."""
    body = {'bank_account_id': w['bank'], 'owner_profile_id': owner, 'direction': direction, 'amount': amount,
            'value_date': value_date, 'payment_type': payment_type}
    if assigned:
        body.update(period_year=assigned[0], period_month=assigned[1])
    response = await api.post('/api/payments', json=body)
    assert response.status_code == 201, response.text
    payment = response.json()['id']
    assert (await api.post(f'/api/payments/{payment}/book')).status_code == 200
    if reverse:
        response = await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic duplicate'})
        assert response.status_code == 201, response.text
    return payment


async def _draft_run(api, w, plan, year):
    run = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert run.status_code == 201, run.text
    return run.json()['id']


async def _next_statement_run(api, w, year=2026, amount='12000.00'):
    """A finalized plan and a draft statement for the year after the one `_single_unit_weg` planned."""
    plan = await api.post('/api/economic-plans', json={'property_id': w['property'], 'plan_year': year,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert plan.status_code == 201, plan.text
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': amount, 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    await attest_fixture(api, 'economic_plan', plan.json()['id'], values)
    response = await api.post(f"/api/economic-plans/{plan.json()['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    return await _draft_run(api, w, plan.json()['id'], year)


async def _derived(api, run):
    response = await api.post(f'/api/weg-settlements/{run}/paid-advances-derived')
    assert response.status_code == 200, response.text
    return {row['owner_profile_id']: row['paid_total'] for row in response.json()}


HV, RN = 'HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL'
# (payments, paid in the 2025 statement, paid in the 2026 statement), worked out by hand from the value dates.
# A payment is (amount, type, direction, value date, (assigned year, month) or None, reversed).
VALUE_DATE_CASES = {
    'december-paid-in-january': ([('600.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '0.00', '600.00'),
    'january-paid-in-december': ([('600.00', HV, 'IN', '2025-12-28', (2026, 1), False)], '600.00', '0.00'),
    'assigned-month-in-the-year-before': ([('600.00', HV, 'IN', '2025-01-05', (2024, 12), False)], '600.00', '0.00'),
    'without-assignment': ([('600.00', HV, 'IN', '2025-12-31', None, False),
                            ('700.00', HV, 'IN', '2026-01-01', None, False)], '600.00', '700.00'),
    'assigned-year-without-month': ([('1200.00', HV, 'IN', '2026-02-01', (2025, None), False)], '0.00', '1200.00'),
    # 31.12. and 01.01. are the last and the first day of a year; 31.12.2024 belongs to neither statement.
    'day-boundaries': ([('100.00', HV, 'IN', '2025-01-01', (2024, 12), False),
                        ('200.00', HV, 'IN', '2025-12-31', (2026, 1), False),
                        ('400.00', HV, 'IN', '2024-12-31', (2025, 1), False),
                        ('800.00', HV, 'IN', '2026-01-01', (2025, 12), False)], '300.00', '800.00'),
    'refund-after-the-year-end': ([('600.00', HV, 'IN', '2025-03-05', (2025, 3), False),
                                   ('100.00', HV, 'OUT', '2026-01-10', (2025, 12), False)], '600.00', '-100.00'),
    'refund-in-the-year': ([('600.00', HV, 'IN', '2025-03-05', (2025, 3), False),
                            ('100.00', HV, 'OUT', '2025-11-10', (2025, 11), False)], '500.00', '0.00'),
    'reversed-payment-and-its-storno': ([('600.00', HV, 'IN', '2025-12-20', (2025, 12), True),
                                         ('300.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '0.00', '300.00'),
    'reserve-share-after-the-year-end': ([('11000.00', HV, 'IN', '2025-06-01', (2025, 6), False),
                                          ('1000.00', RN, 'IN', '2026-01-05', (2025, 12), False)], '11000.00', '1000.00'),
    'reserve-share-in-the-year-stays-capped': ([('11500.00', HV, 'IN', '2025-06-01', (2025, 6), False),
                                                ('2000.00', RN, 'IN', '2025-09-01', (2025, 9), False)], '12000.00', '0.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(VALUE_DATE_CASES))
async def test_the_statement_credits_the_owner_in_the_year_the_payment_was_received(client_a_admin, seed_data, case):
    api = client_a_admin
    payments, paid_2025, paid_2026 = VALUE_DATE_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    for amount, payment_type, direction, value_date, assigned, reverse in payments:
        await _owner_payment(api, w, w['anna'], amount, payment_type, value_date, direction=direction,
                             assigned=assigned, reverse=reverse)
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert (await _derived(api, run_2025), await _derived(api, run_2026)) == (
        {w['anna']: paid_2025}, {w['anna']: paid_2026})
    if all(payment_type == HV for _, payment_type, *_ in payments):
        # Two consecutive statements count exactly what was received in both years, never a payment twice.
        received = sum((Decimal(amount) * (1 if direction == 'IN' else -1)
                        for amount, _, direction, value_date, _, reverse in payments
                        if not reverse and '2025-01-01' <= value_date <= '2026-12-31'), Decimal('0.00'))
        assert Decimal(paid_2025) + Decimal(paid_2026) == received


@pytest.mark.asyncio
async def test_payments_stay_with_the_payer_when_the_unit_changes_owner_inside_the_year(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    # Anna, who sold on 30.06., still pays on her account in September; Bernd's December payment arrives in January.
    await _owner_payment(api, w, w['anna'], '3000.00', HV, '2025-06-20', assigned=(2025, 6))
    await _owner_payment(api, w, w['anna'], '400.00', HV, '2025-09-01', assigned=(2025, 9))
    await _owner_payment(api, w, bernd, '500.00', HV, '2026-01-05', assigned=(2025, 12))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _derived(api, run_2025) == {w['anna']: '3400.00', bernd: '0.00'}
    assert (await _derived(api, run_2026))[bernd] == '500.00'


@pytest.mark.asyncio
async def test_co_owners_are_credited_each_with_their_own_payments_by_value_date(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    await _owner_payment(api, w, anna, '2500.00', HV, '2025-12-31', assigned=(2025, 12))
    await _owner_payment(api, w, carla, '2500.00', HV, '2026-01-02', assigned=(2025, 12))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _derived(api, run_2025) == {anna: '2500.00', carla: '0.00'}
    assert await _derived(api, run_2026) == {anna: '0.00', carla: '2500.00'}


def _payment_row(payment_type, amount, value_date, *, direction='IN', status='booked', reversed_by=None, reverses=None,
                 assigned=(None, None)):
    from types import SimpleNamespace
    return SimpleNamespace(id=uuid.uuid4(), payment_type=payment_type, direction=direction, amount=Decimal(amount),
        period_year=assigned[0], period_month=assigned[1], lease_agreement_id=None, tenant_profile_id=None,
        owner_profile_id=uuid.uuid4(), status=status, reversed_by_id=reversed_by, reverses_id=reverses,
        value_date=date.fromisoformat(value_date))


@pytest.mark.parametrize('payment_type', ['HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL', 'SONDERZAHLUNG'])
def test_net_received_counts_booked_unreversed_payments_by_value_date_for_every_type(payment_type):
    from app.services.payment_service import PaymentService

    storno = uuid.uuid4()
    rows = [
        _payment_row(payment_type, '500.00', '2025-12-31', assigned=(2026, 1)),
        _payment_row(payment_type, '300.00', '2026-01-01', assigned=(2025, 12)),
        _payment_row(payment_type, '50.00', '2025-06-01', direction='OUT'),
        # A payment reversed after the year end: neither the original nor its Storno counts, in any year.
        _payment_row(payment_type, '999.00', '2025-05-01', reversed_by=storno),
        _payment_row(payment_type, '999.00', '2026-02-01', direction='OUT', reverses=uuid.uuid4()),
        _payment_row(payment_type, '777.00', '2025-07-01', status='draft'),
        _payment_row('KALTMIETE' if payment_type == 'HAUSGELD_VORSCHUSS' else 'HAUSGELD_VORSCHUSS', '555.00', '2025-07-01'),
    ]
    net = PaymentService.net_received_in_period
    assert net(rows, payment_type, date(2025, 1, 1), date(2025, 12, 31)) == Decimal('450.00')
    assert net(rows, payment_type, date(2026, 1, 1), date(2026, 12, 31)) == Decimal('300.00')
    assert net(rows, payment_type, date(2025, 1, 1), date(2026, 12, 31)) == Decimal('750.00')
    assert net(rows, payment_type, date(2025, 7, 1), date(2025, 12, 30)) == Decimal('0.00')


@pytest.mark.parametrize('version,basis', [(None, '(Periodenzuordnung, einschließlich Erstattungen)'),
    ('m4.4.0', '(Periodenzuordnung, einschließlich Erstattungen)'),
    ('m4.10.0', '(Periodenzuordnung, einschließlich Erstattungen)'),
    ('m4.11.0', '(Periodenzuordnung, einschließlich Erstattungen)'),
    ('m4.12.0', '(nach Wertstellung, einschließlich Erstattungen)'),
    ('m4.13.0', '(nach Wertstellung, einschließlich Erstattungen)')])
def test_pdf_names_the_basis_of_the_paid_hausgeld_by_the_frozen_engine_version(version, basis):
    from types import SimpleNamespace
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    owner_id = uuid.UUID(int=1)
    payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'result': {'owners': [{'owner_profile_id': str(owner_id), 'owner_cost_total': '4200.00',
            'abrechnungsspitze': '0.00', 'plan_soll': '7800.00', 'paid': '7800.00',
            'account_balance': '0.00', 'payment_amount': '0.00', 'levy_soll': '3000.00', 'levy_paid': '1000.00',
            'levy_balance': '2000.00'}]}}
    if version is not None:
        payload['engine_version'] = version
    # The frozen payload governs, whatever engine version the run row says.
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version='m4.12.0',
        period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    line = SimpleNamespace(addressee_owner_profile_id=owner_id, line_type='OWNER_COST_TOTAL',
        label='Summe anteilige Kosten (Ist)', amount=Decimal('4200.00'), sort_order=1)
    html = build_weg_jahresabrechnung_html(run, [line])
    by_value_date = 'Wertstellung' in basis
    assert basis in html
    assert ('Periodenzuordnung' in html) != by_value_date
    assert ('Sonderzahlungen dieses Eigentümers und Objekts mit Wertstellung im Abrechnungszeitraum' in html) == by_value_date


def _statement_html(version, *, units=None, levy=False, owner_periods=None, spitze='-800.00', resolution_date=None):
    """The PDF page of one owner of a hand-built frozen statement; `units` is the per-unit block of engine m4.14.0,
    `resolution_date` the day of a linked resolution (#900)."""
    import hashlib
    from types import SimpleNamespace
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    owner_id = uuid.UUID(int=1)
    owner = {'owner_profile_id': str(owner_id), 'owner_cost_total': '4200.00', 'abrechnungsspitze': spitze,
             'plan_soll': '7800.00', 'paid': '7800.00', 'account_balance': '0.00', 'payment_amount': spitze}
    if levy:
        owner.update({'levy_soll': '3000.00', 'levy_paid': '1000.00', 'levy_balance': '2000.00'})
    payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'inputs': {'units': [{'id': 'u1', 'number': '1'}], 'owner_periods': owner_periods if owner_periods is not None else [
            {'unit_id': 'u1', 'owner_profile_id': str(owner_id), 'from': '2025-01-01', 'to': '2025-06-30'}]},
        'result': {'owners': [owner]}}
    if version:
        payload['engine_version'] = version
    if units is not None:
        payload['result']['units'] = units
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256='ab' * 32, engine_version=version or 'm4.4.0',
        period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    lines = [SimpleNamespace(addressee_owner_profile_id=owner_id, line_type=kind, label=label, amount=Decimal(amount),
                             sort_order=order, total_amount=None, distribution_key=None, distribution_base_share=None,
                             distribution_base_total=None, time_share_days=None, time_share_total_days=None, note=None,
                             cost_category_code=None)
             for order, (kind, label, amount) in enumerate([
                 ('OWNER_COST_TOTAL', 'Summe anteilige Kosten (Ist)', '4200.00'),
                 ('RESERVE_SOLL', 'Ruecklagenzufuehrung laut Wirtschaftsplan (Soll)', '100.00'),
                 ('PLAN_ADVANCE', 'Soll', '7800.00'), ('ABRECHNUNGSSPITZE', 'Spitze', spitze)])]
    html = (build_weg_jahresabrechnung_html(run, lines, resolution_date=resolution_date) if resolution_date
            else build_weg_jahresabrechnung_html(run, lines))
    return html, hashlib.sha256(html.encode()).hexdigest()


@pytest.mark.no_db
@pytest.mark.parametrize('version,levy,digest', [
    # Pinned from the PDF page as engine m4.13.0 rendered it (#899). Without a linked resolution (#900) the page says
    # „vorläufig“ where it said „beschlossen“: it is that page to the byte except for exactly those two places.
    (None, False, '0cbbb51655de8299854889adf97df3f40544ea165dc43fe67e3ea99a4410b78b'),
    ('m4.4.0', True, '9c3afe714933d7324e1d0528409adb8d1f63ca39e6b5cdc29b5a48160e951eab'),
    ('m4.10.0', False, '625638a13c32a0e764426b01c6348317901d18ea39c6e71001e60c8541dfd3cb'),
    ('m4.12.0', True, 'c8461672f00b045475ac888aec36c3f9fccbb7fd2206f766a2ec7a7b963487b2'),
    ('m4.13.0', False, '5fde099aa1191825b93ce21f77178b43d473b94d4d379ddece8a398f5056361e'),
    ('m4.13.0', True, '52419450419a06507185112902f60e2ca2a3a957c871640e3219487d6c0509d7'),
])
def test_pdf_of_a_statement_without_unit_blocks_is_the_earlier_layout_but_never_says_beschlossen_without_a_link(
        version, levy, digest):
    import hashlib
    import re

    html, _ = _statement_html(version, levy=levy)
    assert 'Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)' in html and ': Eigentümer am' not in html
    assert not re.search(r'beschlossen\b', html)  # „beschlossenen Sonderumlagen“ is the levy's, not the Spitze's
    earlier = (html.replace('Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)', 'Abrechnungsspitze (beschlossen, § 28 Abs. 2 WEG)')
               .replace('Die Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist; Rückstände',
                        'Nur die Abrechnungsspitze ist beschlossen; Rückstände'))
    assert hashlib.sha256(earlier.encode()).hexdigest() == digest


@pytest.mark.no_db
def test_pdf_of_a_statement_with_unit_blocks_shows_the_unit_apart_from_the_hausgeld_block():
    # Unit 1 of a 900.00 Spitze that two co-owners share: this owner (id 1) receives 450.00 of it.
    unit = {'unit_id': 'u1', 'unit_number': '1', 'key_date': '2025-12-31', 'cost_total': '13500.00',
            'plan_reserve_soll': '2400.00', 'plan_advance': '12000.00', 'levy_soll': '3000.00', 'abrechnungsspitze': '900.00',
            'recipients': [{'owner_profile_id': str(uuid.UUID(int=1)), 'amount': '450.00'},
                           {'owner_profile_id': str(uuid.UUID(int=2)), 'amount': '450.00'}]}
    html, _ = _statement_html('m4.14.0', units=[unit], levy=True, spitze='450.00', owner_periods=[
        {'unit_id': 'u1', 'owner_profile_id': str(uuid.UUID(int=1)), 'from': '2025-07-01', 'to': None}])
    unit_block = html.split('Einheit 1: Eigentümer am 31.12.2025', 1)[1].split('Abrechnungsspitze erhalten', 1)[0]
    for label, value in [('Kosten der Einheit (Ist)', '13.500,00 EUR'),
                         ('zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)', '2.400,00 EUR'),
                         ('abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan', '12.000,00 EUR'),
                         ('abzüglich Sonderumlage-Soll der Einheit', '3.000,00 EUR'),
                         ('Abrechnungsspitze der Einheit (vorläufig)', '900,00 EUR'),
                         ('Ihr Anteil an der Abrechnungsspitze (vorläufig)', '450,00 EUR')]:
        assert f'<td>{label}</td><td class=\'num\'>{value}</td>' in unit_block
    # The owner's own block follows: the Spitze received, the own Hausgeld Soll and payments, the levy rows, the Zahlbetrag.
    hausgeld = html.split('Abrechnungsspitze erhalten', 1)[1]
    assert 'Abrechnungsspitze erhalten (vorläufig)</td><td class=\'num\'>450,00 EUR' in html
    for label in ('Hausgeld-Soll laut Wirtschaftsplan', 'Hausgeld gezahlt', 'Rückstand / Guthaben aus Hausgeld',
                  'Sonderumlage-Soll', 'Zahlbetrag'):
        assert f'<td>{label}</td>' in hausgeld
    assert 'beschlossen, § 28 Abs. 2 WEG' not in html and 'vorläufig, solange kein Beschluss' in html
    # The unit's reserve is in the unit block, not again as a line of the owner's table.
    assert 'zuzueglich Ruecklagenzufuehrung' not in html


@pytest.mark.no_db
def test_owner_balance_results_lists_the_units_each_owner_receives_a_spitze_of():
    from app.services.weg_owner_balance import owner_balance_results

    a, b, c = (str(uuid.UUID(int=i)) for i in (1, 2, 3))

    def owner(oid):
        return {'owner_profile_id': oid, 'owner_cost_total': '0.00', 'abrechnungsspitze': '0.00', 'plan_soll': '0.00',
                'paid': '0.00', 'account_balance': '0.00', 'payment_amount': '0.00'}

    def unit(number, spitze, *recipients):
        return {'unit_id': f'u{number}', 'unit_number': number, 'key_date': '2025-12-31', 'cost_total': '100.00',
                'plan_reserve_soll': '0.00', 'plan_advance': '40.00', 'levy_soll': '0.00', 'abrechnungsspitze': spitze,
                'recipients': [{'owner_profile_id': oid, 'amount': amount} for oid, amount in recipients]}

    payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'inputs': {'units': [{'id': 'u1', 'number': '1'}, {'id': 'u2', 'number': '2'}], 'owner_periods': []},
        'result': {'owners': [owner(a), owner(b), owner(c)],
                   'units': [unit('1', '60.00', (a, '60.00')), unit('2', '60.01', (a, '30.01'), (b, '30.00'))]}}
    by_owner = {row['owner_profile_id']: row for row in owner_balance_results(payload)}
    shown = {key: [(u['unit_number'], u['abrechnungsspitze'], u['amount']) for u in row['units']] for key, row in by_owner.items()}
    assert shown == {a: [('1', '60.00', '60.00'), ('2', '60.01', '30.01')], b: [('2', '60.01', '30.00')], c: []}
    # An empty list is a statement of the per-unit engine; a payload without the key is an older one and has none.
    del payload['result']['units']
    assert all('units' not in row for row in owner_balance_results(payload))


@pytest.mark.no_db
def test_pdf_of_a_former_owner_has_no_spitze_row_and_says_who_receives_it():
    html, _ = _statement_html('m4.14.0', units=[], spitze='0.00')
    assert 'Abrechnungsspitze erhalten' not in html and 'Abrechnungsspitze der Einheit' not in html
    assert 'Einheit 1: Am 31.12.2025 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.' in html
    # Nothing was charged to this owner: no table of zero totals above the Hausgeld block.
    assert 'Summe anteilige Kosten' not in html and '<th>Kostenart</th>' not in html
    assert '<td>Hausgeld-Soll laut Wirtschaftsplan</td>' in html and '<td>Zahlbetrag</td>' in html


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_payment_booked_after_finalization_leaves_payload_digest_and_pdf_unchanged(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _owner_payment(api, w, w['anna'], '6000.00', HV, '2025-03-05', assigned=(2025, 3))
    result = await _finalize_single_run(api, w, [w['anna']])
    assert result['owner_results'][0]['paid'] == '6000.00'
    run = result['id']
    frozen_pdf = (await api.get(f'/api/weg-settlements/{run}/pdf')).content
    # Booked after the finalization, received inside the period: the frozen statement does not move.
    await _owner_payment(api, w, w['anna'], '400.00', HV, '2025-04-01', assigned=(2025, 4))
    reloaded = (await api.get(f'/api/weg-settlements/{run}')).json()
    assert reloaded['owner_results'] == result['owner_results']
    assert reloaded['snapshot_sha256'] == result['snapshot_sha256']
    assert (await api.get(f'/api/weg-settlements/{run}/pdf')).content == frozen_pdf


# ---------------------------------------------------------------------------
# #904: an owner with a counted payment belongs to the statement of the period it was received in, also without
# a unit in that period (a seller paying after the year of the sale, a buyer paying before his first year)
# ---------------------------------------------------------------------------
async def _roster(api, run):
    response = await api.get(f'/api/weg-settlements/{run}/input-owners')
    assert response.status_code == 200, response.text
    return sorted(response.json())


async def _clear_unassigned_cash(api, run):
    """The reserve ledger asks for a plan reference of a Hausgeld payment by an owner without a unit on its value date."""
    path = f'/api/weg-settlements/{run}/reserve-ledger'
    # One assignment covers a payment and its Storno, so the ledger is read again after each one.
    while unlinked := (await api.get(path)).json()['unlinked_payment_ids']:
        response = await api.post(path + '/overrides', json={'component': 'CONTRIBUTION', 'payment_id': unlinked[0],
            'amount': '0.00', 'reason': 'Synthetic fixture: the payer holds no unit on the value date'})
        assert response.status_code == 201, response.text


async def _statement_values(api, run):
    """The coverage of the page: one entry per owner of the roster; the figures come from the booked payments."""
    await _clear_unassigned_cash(api, run)
    values = {'paid_advances': [{'owner_profile_id': owner, 'paid_total': '0.00'} for owner in await _roster(api, run)]}
    await attest_fixture(api, 'settlement', run, values)
    return values


async def _compute_statement(api, run):
    response = await api.post(f'/api/weg-settlements/{run}/compute', json=await _statement_values(api, run))
    assert response.status_code == 200, response.text
    result = response.json()
    if 'block_results' in result:
        # These fixtures have one unit. Joint owners point to the same block.
        return {oid: statement_block(result, oid) for block in result['block_results'] for oid in block['owner_profile_ids']}
    return {row['owner_profile_id']: row for row in result['owner_results']}


async def _finalize_statement(api, run):
    response = await api.post(f'/api/weg-settlements/{run}/finalize', json=await _statement_values(api, run))
    assert response.status_code == 200, response.text
    return response.json()


def _figures(statement, owner):
    """Hausgeld-Soll, Hausgeld gezahlt and Rückstand / Guthaben aus Hausgeld of one owner."""
    row = statement[owner]
    return row['plan_soll'], row['paid'], row['account_balance']


def _has_no_cost_share(statement, owner):
    """An owner without a unit in the period carries no cost, so the Spitze is 0,00 whatever was paid."""
    return (statement[owner]['owner_cost_total'], statement[owner]['abrechnungsspitze']) == ('0.00', '0.00')


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_pdf', [
    pytest.param(True, marks=pytest.mark.engine_m4_19, id='legacy-pdf'),
    pytest.param(False, marks=pytest.mark.engine_m4_20, id='blocks'),
])
async def test_a_seller_is_credited_in_the_year_of_each_payment_also_after_the_year_of_the_sale(client_a_admin, seed_data, legacy_pdf):
    from tests.test_reserve_ledger import pdf_text

    # Anna's Soll in 2025 is 6.000,00 (January to June of 12.000,00). She pays 3.000,00 on 20.06.2025 and 3.000,00 on
    # 10.01.2026, both for June 2025: each counts in the year it was received, together exactly once.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '3000.00', HV, '2025-06-20', assigned=(2025, 6))
    await _owner_payment(api, w, anna, '3000.00', HV, '2026-01-10', assigned=(2025, 6))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    # The page asks for the owners of the statement and prefills each one's payment from the same payments.
    assert await _roster(api, run_2025) == await _roster(api, run_2026) == sorted([anna, bernd])
    assert await _derived(api, run_2025) == {anna: '3000.00', bernd: '0.00'}
    assert await _derived(api, run_2026) == {anna: '3000.00', bernd: '0.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    # 2025: Rückstand 3.000,00 of Anna, nothing of her payments for the buyer.
    assert _figures(first, anna) == ('6000.00', '3000.00', '3000.00')
    assert _figures(first, bernd) == ('6000.00', '0.00', '6000.00')
    # 2026: Anna has no unit and no Soll, her 3.000,00 are a credit of 3.000,00; Bernd owes the whole plan year.
    assert _figures(second, anna) == ('0.00', '3000.00', '-3000.00')
    assert second[anna]['payment_amount'] == '-3000.00'
    # No stretch of hers in 2026: her owner statement has no ownership period, her block has no period of its own.
    assert (second[anna]['period'] is None) if not legacy_pdf else second[anna]['ownership_periods'] == []
    assert _has_no_cost_share(second, anna)
    assert _figures(second, bernd) == ('12000.00', '0.00', '12000.00')
    assert Decimal(first[anna]['paid']) + Decimal(second[anna]['paid']) == Decimal('6000.00')
    # The finalized page and the PDF list her too (the PDF of a block statement answers 409 until part F).
    statement = await _finalize_statement(api, run_2026)
    finalized = ({row['owner_profile_id']: row for row in statement['owner_results']} if legacy_pdf
                 else {oid: statement_block(statement, oid) for oid in (anna, bernd)})
    assert _figures(finalized, anna) == ('0.00', '3000.00', '-3000.00')
    assert _figures(finalized, bernd) == ('12000.00', '0.00', '12000.00')
    if not legacy_pdf:
        return
    text = pdf_text((await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content)
    assert 'Bernd Neu' in text and 'Anna Alt' in text
    assert ('Hausgeld-Soll laut Wirtschaftsplan 0,00 EUR\nHausgeld gezahlt 3.000,00 EUR\n'
            'Rückstand / Guthaben aus Hausgeld -3.000,00 EUR') in text[text.index('Anna Alt'):]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_buyer_is_credited_in_the_year_before_his_first_year_for_a_payment_made_then(client_a_admin, seed_data):
    # Bernd owns from 01.01.2026 and pays 1.000,00 for January on 28.12.2025: the 2025 statement credits it with
    # Soll 0,00, the 2026 statement credits him only what he paid with a value date in 2026.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    await _owner_payment(api, w, bernd, '1000.00', HV, '2025-12-28', assigned=(2026, 1))
    await _owner_payment(api, w, bernd, '500.00', HV, '2026-02-05', assigned=(2026, 2))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _roster(api, run_2025) == sorted([anna, bernd]) and await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '1000.00'}
    assert await _derived(api, run_2026) == {bernd: '500.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert _figures(first, anna) == ('12000.00', '0.00', '12000.00')
    assert _figures(first, bernd) == ('0.00', '1000.00', '-1000.00')
    assert first[bernd]['period'] is None and _has_no_cost_share(first, bernd)
    assert _figures(second, bernd) == ('12000.00', '500.00', '11500.00')


# A seller (Anna sold on 30.06.2025) pays in 2026, for June 2025: (payments, Hausgeld and reserve shares credited to her in the
# 2026 statement, None when she is no part of it, and her levy payments in it). She holds no unit in 2026 and has no Soll: a
# separately paid reserve share is credited in full beside her Hausgeld, as the cover has no Soll to cap it by (#917, owner
# decision; before it the cover credited her nothing, docs/m4-weg-abrechnung.md section 2.4).
SELLER_AFTER_THE_SALE_CASES = {
    'hausgeld': ([('3000.00', HV, 'IN', '2026-01-10', (2025, 6), False)], '3000.00', None),
    'refund-to-the-former-owner': ([('200.00', HV, 'OUT', '2026-02-01', (2025, 6), False)], '-200.00', None),
    'levy-payment': ([('600.00', 'SONDERZAHLUNG', 'IN', '2026-01-15', (2025, 5), False)], '0.00', '600.00'),
    'reserve-share': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', None),
    'reserve-share-beside-hausgeld': ([('500.00', HV, 'IN', '2026-01-05', (2025, 6), False),
                                       ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1500.00', None),
    'reversed-payment-and-its-storno': ([('300.00', HV, 'IN', '2026-01-10', (2025, 6), True)], None, None),
}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(SELLER_AFTER_THE_SALE_CASES))
async def test_a_former_owners_payment_after_the_sale_year_is_credited_in_the_year_it_was_received(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, hausgeld, levy = SELLER_AFTER_THE_SALE_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    for amount, payment_type, direction, value_date, assigned, reverse in payments:
        await _owner_payment(api, w, anna, amount, payment_type, value_date, direction=direction,
                             assigned=assigned, reverse=reverse)
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    # She owned until 30.06.2025, so she belongs to 2025 with nothing received in it; the buyer is credited nothing.
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '0.00'}
    expected = {bernd: '0.00'} if hausgeld is None else {anna: hausgeld, bernd: '0.00'}
    assert await _derived(api, run_2026) == expected
    assert await _roster(api, run_2026) == sorted(expected)
    statement = await _compute_statement(api, run_2026)
    # A netted pair still has a record block (B7), even when the input roster needs no paid figure.
    assert sorted(statement) == sorted([anna, bernd])
    if hausgeld is None:
        assert _figures(statement, anna) == ('0.00', '0.00', '0.00')
    else:
        # Soll 0,00: what she paid is her credit, nothing else of the statement moves.
        assert _figures(statement, anna) == ('0.00', hausgeld, format(Decimal('0.00') - Decimal(hausgeld), '.2f'))
        assert statement[anna].get('levy_paid') == levy and _has_no_cost_share(statement, anna)
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')


@pytest.mark.asyncio
async def test_a_co_owner_paying_after_the_sale_keeps_the_payment_and_the_other_co_owner_gets_none(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, carla, '1000.00', HV, '2025-06-01', assigned=(2025, 6))
    await _owner_payment(api, w, carla, '2000.00', HV, '2026-01-20', assigned=(2025, 6))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _derived(api, run_2025) == {anna: '0.00', carla: '1000.00', bernd: '0.00'}
    # Anna paid nothing and owns nothing in 2026: she is no part of it; Carla keeps her own payment.
    assert await _derived(api, run_2026) == {carla: '2000.00', bernd: '0.00'}


@pytest.mark.asyncio
async def test_an_owner_without_a_counted_payment_in_the_period_is_not_added_to_the_statement(
        client_a_admin, client_b_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    # Owners of another property of the organization and of another organization pay in the period; a draft of
    # the buyer and a payment of his received in 2026 are no counted payment of 2025.
    other, foreign = await _single_unit_weg(api, seed_data), await _single_unit_weg(client_b_admin, seed_data)
    await _owner_payment(api, w, bernd, '100.00', HV, '2026-02-05', assigned=(2026, 2))
    await _owner_payment(api, other, other['anna'], '700.00', HV, '2025-06-05', assigned=(2025, 6))
    await _owner_payment(client_b_admin, foreign, foreign['anna'], '800.00', HV, '2025-06-05', assigned=(2025, 6))
    draft = await api.post('/api/payments', json={'bank_account_id': w['bank'], 'owner_profile_id': bernd,
        'direction': 'IN', 'amount': '900.00', 'value_date': '2025-06-05', 'payment_type': HV})
    assert draft.status_code == 201, draft.text
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert await _roster(api, run_2025) == [anna]
    assert await _derived(api, run_2025) == {anna: '0.00'}


def _statement_blocks(run):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT snapshot_payload FROM settlement_run WHERE id=%s', (run,))
        payload = cursor.fetchone()[0]
        cursor.execute('''SELECT addressee_unit_id::text,addressee_since::text,addressee_owner_profile_id
                          FROM settlement_line WHERE settlement_run_id=%s ORDER BY sort_order''', (run,))
        lines = cursor.fetchall()
    blocks = payload['result']['blocks']
    assert 'owners' not in payload['result']
    assert all(owner is None and (unit is None) == (since is None) for unit, since, owner in lines)
    assert list(dict.fromkeys((u, s) for u, s, _ in lines if u)) == [(b['unit_id'], b['since']) for b in blocks]
    for unit in payload['inputs']['plan_units']:
        assert sum(Decimal(b['plan_soll']) for b in blocks if b['unit_id'] == unit['unit_id']) == Decimal(unit['plan_advance_total'])
    for fact in payload['inputs'].get('payment_record_blocks', []):
        block, = [b for b in blocks if (b['unit_id'], b['since']) == (fact['unit_id'], fact['since'])]
        assert block['plan_soll'] == fact['plan_soll']
    assert sum(Decimal(b['subtotal_reserve']) for b in blocks) == sum(
        Decimal(r['amount']) for r in payload['reserve_ledger']['entries'] if r['kind'] == 'CONTRIBUTION')
    return blocks


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['B2', 'B10', 'B14', 'B24'])
async def test_statement_blocks_soll_ledger_lines_and_corrected_owners(client_a_admin, monkeypatch, case, clock):
    from app.services import weg_settlement_service
    from tests.test_weg_block_record import world, pay, SHARE, create

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    api = client_a_admin
    clock(at("2026-12-30"))
    w = await world(api, case)
    if case == 'B14':
        response = await api.get(f"/api/weg-settlements/{w['run']}/reserve-ledger")
        assert response.status_code == 422
        assert response.json()['detail']['message'] == 'Für Einheit 2 sind die Eigentümer am 01.04.2026 nicht bekannt.'
        return
    if case == 'B2':
        await pay(api, w, 480)
        await pay(api, w, 120, '03-12', 'C', kind=SHARE)
    elif case == 'B10':
        await pay(api, w, 120, '02-10', 'C', kind=SHARE)
        await pay(api, w, 50, '01-10', month=(2025, 12))
    else:
        pid = await pay(api, w, Decimal('33.33'), unit=None, month=(2026, 3))
    await _finalize_statement(api, w['run'])

    blocks = _statement_blocks(w['run'])
    assert blocks[0]['paid'] == '0.00'
    assert blocks[1]['owner_profile_ids'] == sorted([w['B'], w['C']])
    if case != 'B24':
        assert (blocks[1]['paid'], blocks[1]['subtotal_reserve']) == (
            ('600.00', '120.00') if case == 'B2' else ('170.00', '10.00'))
        return
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT id FROM ownership_history WHERE unit_id=%s', (w['units'][2],))
        ids = cursor.fetchall()
    clock(at("2027-02-10"))
    for row, in ids:
        await create(api, f'ownership/{row}/correction', valid_from='2021-01-01', mea_share='50')
    await create(api, f'payments/{pid}/reverse', note='Doppelt gebucht')
    following = await _next_statement_run(api, w, 2027, '1200.00')
    await _finalize_statement(api, following)
    old, new = [b for b in _statement_blocks(following) if b['unit_number'] == '2']
    assert (old['since'], old['owner_profile_ids'], old['paid']) == ('2020-01-01', sorted([w['B'], w['C']]), '-16.67')
    assert new['since'] == '2021-01-01'


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_block_lines_match_payload_in_both_directions():
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    from app.engine.weg import compute_weg_jahresabrechnung
    from app.engine.snapshot import build_weg_snapshot_payload
    from app.services.weg_settlement_service import WegSettlementService
    from tests.engine.test_golden_weg import TestGolden17Blocks

    inp = TestGolden17Blocks().scenario(change=date(2026, 1, 1), reserve=True, paid=170)
    result = compute_weg_jahresabrechnung(inp)
    payload = build_weg_snapshot_payload(inp, result)
    lines = []
    service = WegSettlementService(SimpleNamespace(add=lines.append, flush=AsyncMock()), uuid.uuid4(), uuid.uuid4())
    await service._write_weg_lines(SimpleNamespace(id=uuid.uuid4()), result)
    assert all(line.addressee_owner_profile_id is None for line in lines)
    assert list(dict.fromkeys((str(line.addressee_unit_id), str(line.addressee_since))
                              for line in lines if line.addressee_unit_id)) == [
                                  (b['unit_id'], b['since']) for b in payload['result']['blocks']]
    assert any(line.label == 'Zuführung Erhaltungsrücklage der Einheit' and line.amount == 10 for line in lines)
    assert all(line.label == 'Summe Ist-Kosten der Einheit' for line in lines if line.line_type == 'OWNER_COST_TOTAL')


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_missing_stretch_needs_frozen_owners_even_when_paid_is_zero(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.engine.types import OwnerPeriodInput
    from app.engine.unit_account import Block
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from app.services.weg_settlement_service import WegSettlementService

    u, buyer, seller = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    old, current = Block(u, date(2020, 1, 1)), Block(u, date(2021, 1, 1))
    service = WegSettlementService(None, uuid.uuid4(), uuid.uuid4())
    run = SimpleNamespace(property_id=uuid.uuid4(), management_mandate_id=None)
    history = [OwnerPeriodInput(u, buyer, current.since, None)]
    frozen = AsyncMock(return_value={old: (seller,)})
    monkeypatch.setattr(WegPaymentYearRepository, 'frozen_block_owners', frozen)
    args = run, None, {u: history}, {u: '2'}, {old, current}
    assert await service.block_owners(*args) == {old: (seller,), current: (buyer,)}
    frozen.return_value = {}
    with pytest.raises(HTTPException) as error:
        await service.block_owners(*args)
    assert error.value.status_code == 422
    assert error.value.detail == {'code': 'weg_unit_owners_unknown',
                                  'message': 'Für Einheit 2 sind die Eigentümer am 01.01.2020 nicht bekannt.'}


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_sibling_scope_refuses_bernds_unnamed_payment_weighted_onto_unit_three():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from tests.weg_block_rows import Blocks, U1, U2, U3, NEW

    w = Blocks()
    w.scope = frozenset({U1, U2})
    pid = w.pay(100, None, month=(2026, 3))
    inputs = w.inputs(2026)
    assert {p.unit_id for p in inputs.parts[w.rows[pid].id]} == {U2, U3}
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: list(w.rows.values()))),
                         scalar=AsyncMock(return_value='Bernd Brandt'))
    repo = WegPaymentYearRepository(db, uuid.uuid4())
    repo.statements = AsyncMock(return_value=[])
    with pytest.raises(HTTPException) as error:
        await repo.payment_record(uuid.uuid4(), inputs.start, inputs.end, previous=None, unit_owners={}, plan_soll={},
                                  scope_id=uuid.uuid4(), mandate_id=None, run_id=None, engine=NEW, blocks=inputs)
    assert error.value.status_code == 422
    assert error.value.detail == {'code': 'weg_payment_unit_unknown', 'message':
        'Die Zahlung vom 10.03.2026 über 100,00 € von Bernd Brandt lässt sich keiner Einheit dieser Abrechnung '
        'zuordnen. Bitte stornieren Sie die Zahlung und buchen Sie sie mit ihrer Einheit neu.'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_sibling_statements_only_include_their_own_units(client_a_admin, seed_data, migrator_session, monkeypatch):
    from app.services import weg_settlement_service
    from tests.test_weg_block_record import create, finalize_plan

    api = client_a_admin
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    prop = await create(api, 'properties', name='Gartenweg', management_type='WEG', mea_denominator=1000)
    people = {}
    for name in ('Anna', 'Bernd', 'Carla'):
        person = await create(api, 'persons', first_name=name, last_name='Brandt')
        people[name] = await create(api, 'owner-profiles', person_id=person)
    units = []
    for i, group in enumerate([['Anna'], ['Bernd', 'Carla'], ['Bernd']], 1):
        unit = await create(api, 'units', property_id=prop, number=str(i), usage_type='WOHNUNG',
                            area='100', mea='400' if i < 3 else '200')
        units.append(unit)
        for owner in group:
            await create(api, 'ownership', unit_id=unit, owner_profile_id=people[owner],
                         valid_from='2020-01-01', mea_share=str(100 // len(group)))
    houses = [(str(uuid.uuid4()), units[:2], 'Haus A'), (str(uuid.uuid4()), units[2:], 'Haus B')]
    for scope, members, label in houses:
        ids = dict(org=seed_data['org_a_id'], actor=seed_data['user_a_admin_id'], prop=prop, scope=scope, label=label)
        await migrator_session.execute(text("""INSERT INTO accounting_scope
            (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
            VALUES (:scope,:org,:prop,'WEG',:label,'2020-01-01',false,'REVIEWED',:actor)"""), ids)
        for unit in members:
            await migrator_session.execute(text("""INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id)
                VALUES (:org,:scope,:prop,:unit)"""), {**ids, 'unit': unit})
        await migrator_session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','confirm','approve','export'],:actor,'Reviewed WEG access')"""), ids)
    await migrator_session.commit()
    for scope, members, label in houses:
        period = dict(property_id=prop, accounting_scope_id=scope, period_start='2026-01-01', period_end='2026-12-31')
        plan = await create(api, 'economic-plans', plan_year=2026, **period)
        await finalize_plan(api, plan, '0.00', '960.00' if label == 'Haus A' else '240.00')
        run = await create(api, 'weg-settlements', economic_plan_id=plan, **period)
        await _finalize_statement(api, run)
        assert [(b['unit_id'], b['plan_soll'], b['paid']) for b in _statement_blocks(run)] == [
            (unit, '480.00' if label == 'Haus A' else '240.00', '0.00') for unit in members]


@pytest.mark.asyncio
@pytest.mark.engine_m4_20
@pytest.mark.parametrize('engine', ['m4.19.0', 'm4.20.0'])
async def test_block_correction_keeps_the_root_and_recomputes_joint_reserve(client_a_admin, monkeypatch, clock, engine):
    from app.services import weg_settlement_service
    from tests.test_weg_block_record import world, pay, SHARE, create

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', engine)
    api = client_a_admin
    clock(at('2026-12-30'))
    w = await world(api, 'B2')
    await pay(api, w, 480)
    await pay(api, w, 120, '03-12', 'C', kind=SHARE)
    clock(at('2027-01-15'))
    await _finalize_statement(api, w['run'])

    def root():
        with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT snapshot_payload,snapshot_sha256 FROM settlement_run WHERE id=%s', (w['run'],))
            return cursor.fetchone()

    before = root()
    assert before[0]['reserve_ledger']['contributions_total'] == ('156.00' if engine == 'm4.19.0' else '120.00')
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    clock(at('2027-03-01'))
    correction = await create(api, f"settlements/{w['run']}/correction")
    await _finalize_statement(api, correction)
    assert root() == before
    assert _statement_blocks(correction)[1]['subtotal_reserve'] == '120.00'


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_mid_month_year_has_twelve_instalments_and_no_thirteenth(monkeypatch):
    """Use a frozen plan directly. The current creation endpoint requires a fiscal-year boundary."""
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.engine.mietkonto import OwnerAdvanceChargeInput
    from app.engine.payment_blocks import block_soll
    from app.engine.types import OwnerAdvanceInput, OwnerPeriodInput, WegBlockInput
    from app.engine.unit_account import Block
    from app.engine.weg import compute_weg_jahresabrechnung
    from app.services.payment_service import PaymentService
    from app.services.weg_settlement_service import WegSettlementService
    from tests.engine.test_golden_weg import TestGolden1MeaTrivial

    base = TestGolden1MeaTrivial()._scenario()
    unit = base.units[0].id
    seller, buyer = uuid.uuid4(), uuid.uuid4()
    start, end = date(2025, 1, 15), date(2026, 1, 14)
    history = (OwnerPeriodInput(unit, seller, start, date(2025, 12, 31)),
               OwnerPeriodInput(unit, buyer, date(2026, 1, 1), None))
    amount = Decimal('1200.01')
    plan = SimpleNamespace(id=uuid.uuid4(), period_start=start, period_end=end, monthly_due_day=1)
    service = PaymentService(None, uuid.uuid4(), uuid.uuid4())
    lines = [OwnerAdvanceChargeInput(seller, unit, amount)]
    monkeypatch.setattr(service, '_owner_plan_inputs', AsyncMock(return_value=(lines, history, SimpleNamespace(federal_state=None))))
    charges = await service.unit_plan_charges(plan, unit, start, end)
    assert len(charges) == 12 and charges[-1].period_month == 12
    shares = await service.owner_plan_charge_totals(plan, start, end)
    units = WegSettlementService(None, uuid.uuid4(), uuid.uuid4())._plan_units(shares, [])
    owners = {Block(unit, h.valid_from): (h.owner_profile_id,) for h in history}
    blocks = WegBlockInput(block_soll(history, {unit: charges}), {}, {}, {}, frozenset(), owners)
    inp = replace(base, units=base.units[:1], period_start=start, period_end=end, owner_periods=history,
                  plan_advances=(OwnerAdvanceInput(seller, amount),), plan_units=units, blocks=blocks,
                  cost_positions=(replace(base.cost_positions[0], service_period_from=start,
                                          service_period_to=end, gross_amount=amount),))
    result = compute_weg_jahresabrechnung(inp)
    assert [(b.plan_advance, b.owner_cost_total) for b in result.blocks] == [(amount, 0), (0, amount)]
    assert result.units[0].plan_advance == units[0].plan_advance_total == amount


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_successor_plan_soll_and_last_day_buyer(client_a_admin, seed_data, monkeypatch, clock):
    from app.services import weg_settlement_service
    from tests.test_weg_block_record import create, finalize_plan

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    api = client_a_admin
    clock(at('2025-06-15'))
    w = await _single_unit_weg(api, seed_data, amount='1200.00')
    run = await _draft_run(api, w, w['plan'], 2025)
    successor = await create(api, f"economic-plans/{w['plan']}/correction")
    await finalize_plan(api, successor, '0.00', '1500.01')
    response = await api.patch(f'/api/weg-settlements/{run}/economic-plan', json={
        'expected_plan_id': w['plan'], 'successor_id': successor, 'confirmed': True, 'reason': 'Reviewed corrected obligations'})
    assert response.status_code == 200, response.text
    await _owner_payment(api, w, w['anna'], '125.00', HV, '2025-03-01', assigned=(2025, 3))
    await _sell_unit(api, w['unit'], '2025-12-30', '2025-12-31')
    clock(at('2026-01-15'))
    await _finalize_statement(api, run)
    assert [(b['plan_soll'], b['paid'], b['abrechnungsspitze']) for b in _statement_blocks(run)] == [
        ('1500.01', '125.00', '0.00'), ('0.00', '0.00', '-300.01')]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_refund_reversal_returns_to_the_same_group_and_idle_unit_stays_absent(client_a_admin, monkeypatch, clock):
    from app.services import weg_settlement_service
    from tests.test_weg_block_record import create, pay, world

    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    api = client_a_admin
    clock(at('2026-12-30'))
    w = await world(api, 'B11')
    await pay(api, w, 480)
    refund = await pay(api, w, -50, '11-20', 'C')
    clock(at('2027-01-15'))
    await _finalize_statement(api, w['run'])
    assert _statement_blocks(w['run'])[1]['paid'] == '430.00'
    clock(at('2027-02-10'))
    await create(api, f'payments/{refund}/reverse', note='Doppelt gebucht')
    following = await _next_statement_run(api, w, 2027, '1200.00')
    idle = await create(api, 'units', property_id=w['property'], number='4', usage_type='WOHNUNG', area='100')
    await create(api, 'ownership', unit_id=idle, owner_profile_id=w['D'], valid_from='2027-01-01')
    await _finalize_statement(api, following)
    blocks = _statement_blocks(following)
    assert [b['unit_number'] for b in blocks] == ['1', '2', '3']
    assert (blocks[1]['paid'], blocks[1]['since']) == ('50.00', '2020-01-01')


def _add_insurance(seed, *, paid):
    # „Gebaeudeversicherung“ is the label the seeded category is stored with.
    import psycopg2

    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cur:
        _add_cost(cur, seed["org_a_id"], seed["property"], seed["user_a_admin_id"], "GEBAEUDEVERSICHERUNG",
                  Decimal("1000.00"), paid=paid)


async def _draft_statement(client, seed):
    plan_id = await _create_and_finalize_plan(client, seed)
    response = await client.post("/api/weg-settlements", json={
        "property_id": seed["property"], "economic_plan_id": plan_id,
        "period_start": "2025-01-01", "period_end": "2025-12-31",
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_statement_spells_a_seeded_category_and_a_finalized_one_keeps_its_wording(client_a_admin, m4_seed, monkeypatch):
    _add_insurance(m4_seed, paid=True)
    run_id = await _draft_statement(client_a_admin, m4_seed)
    await attest_fixture(client_a_admin, "settlement", run_id, weg_values(m4_seed))
    computed = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json=weg_values(m4_seed))
    assert computed.status_code == 200, computed.text
    labels = {line["label"] for line in computed.json()["lines"]}
    assert "Gebäudeversicherung" in labels and "Gebaeudeversicherung" not in labels

    # A statement finalized before the spelling was mapped froze the stored label; it and its hash stay as they are.
    with monkeypatch.context() as earlier:
        earlier.setattr("app.models.cost_category._SEEDED_LABEL_SPELLINGS", {})
        frozen = (await finalize_weg_fixture(client_a_admin, run_id, m4_seed)).json()
    assert "Gebaeudeversicherung" in {line["label"] for line in frozen["lines"]}
    again = (await client_a_admin.get(f"/api/weg-settlements/{run_id}")).json()
    assert (again["snapshot_sha256"], again["lines"]) == (frozen["snapshot_sha256"], frozen["lines"])
    refused = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json=weg_values(m4_seed))
    assert refused.status_code == 409, refused.text


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_refusal_of_an_unpaid_cost_spells_its_category(client_a_admin, m4_seed):
    _add_insurance(m4_seed, paid=False)
    run_id = await _draft_statement(client_a_admin, m4_seed)
    await attest_fixture(client_a_admin, "settlement", run_id, weg_values(m4_seed))
    response = await client_a_admin.post(f"/api/weg-settlements/{run_id}/compute", json=weg_values(m4_seed))
    assert response.status_code == 422, response.text
    assert "„Gebäudeversicherung“" in response.json()["detail"]["message"]
