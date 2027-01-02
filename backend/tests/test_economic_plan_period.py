"""Property periods in economic plans, WEG payments and immutable originals."""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant
from tests.settlement_period_support import period_data_cleanup  # noqa: F401
from tests.settlement_period_support import period_property, create, statement, booked, finalized_plan, period_scope
from tests.financial_coverage_helpers import attest_fixture


pytestmark = pytest.mark.usefixtures("period_data_cleanup")


RECHECK_PERIODS = [
    (("2025-01-01", "2025-12-31"), ("2025-07-01", "2026-06-30"), 409),
    (("2025-07-01", "2025-09-30"), ("2025-08-01", "2025-08-31"), 409),
    (("2025-07-01", "2025-09-30"), ("2025-04-01", "2025-12-31"), 409),
    (("2025-07-01", "2025-09-30"), ("2025-07-01", "2025-09-30"), 409),
]

PLANS = "/api/economic-plans"
OVERLAP_CONFLICT = {
    "code": "plan_period_conflict",
    "message": "Der Zeitraum überschneidet einen finalisierten Wirtschaftsplan dieses Objekts.",
}


async def plan_pair(api, data):
    body = {"property_id": data["property"]["id"], "plan_year": 2026, "monthly_due_day": 1}
    return await create(api, PLANS, body), await create(api, PLANS, body)


def plan_values(amount):
    return {
        "planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": amount}],
        "reserve_contribution_total": "0.00",
    }


async def finalize(api, plan, amount="1200.00"):
    values = plan_values(amount)
    await attest_fixture(api, "economic_plan", plan["id"], values)
    response = await api.post(f"{PLANS}/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    return response.json()


def exact_conflict(existing):
    """The refusal of a second plan of a period names the plan in force and carries it."""
    name = f"Wirtschaftsplan {existing['plan_year']}"
    return {
        "code": "plan_period_conflict",
        "message": (
            f"Für diesen Zeitraum ist bereits der {name} dieses Objekts finalisiert. "
            "Änderungen sind nur über eine Korrektur dieses Plans möglich."
        ),
        "existing_plan_id": existing["id"],
        "existing_plan_name": name,
    }


async def refuse_duplicate(api, plan, existing, amount="1800.00"):
    values = plan_values(amount)
    await attest_fixture(api, "economic_plan", plan["id"], values)
    response = await api.post(f"{PLANS}/{plan['id']}/finalize", json=values)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == exact_conflict(existing)


async def correction(api, plan):
    return await create(api, f"{PLANS}/{plan['id']}/correction", {})


async def period_draft_plans(api, data, first_period, second_period):
    first = await create(api, "/api/economic-plans", {
        "property_id": data["property"]["id"], "plan_year": 2025,
        "period_start": first_period[0], "period_end": first_period[1],
    })
    changed = await api.put(f"/api/properties/{data['property']['id']}", json={"fiscal_year_start_month": int(second_period[0][5:7])})
    assert changed.status_code == 200, changed.text
    second = await create(api, "/api/economic-plans", {
        "property_id": data["property"]["id"], "plan_year": 2025,
        "period_start": second_period[0], "period_end": second_period[1],
    })
    return first, second


@pytest.mark.parametrize("first_period,second_period,status", RECHECK_PERIODS)
async def test_plan_finalization_rechecks_drafts_against_newly_finalized_period(client_a_admin, first_period, second_period, status):
    api = client_a_admin
    data = await period_property(api, month=1)
    plans = await period_draft_plans(api, data, first_period, second_period)
    values = {"planned_costs": [], "reserve_contribution_total": "0.00"}
    for plan in plans:
        await attest_fixture(api, "economic_plan", plan["id"], values)
    first = await api.post(f"/api/economic-plans/{plans[0]['id']}/finalize", json=values)
    assert first.status_code == 200, first.text
    second = await api.post(f"/api/economic-plans/{plans[1]['id']}/finalize", json=values)
    assert second.status_code == status, second.text
    assert second.json()["detail"] == (exact_conflict(plans[0]) if first_period == second_period else OVERLAP_CONFLICT)
    assert (await api.get(f"/api/economic-plans/{plans[1]['id']}")).json()["status"] == "draft"


@pytest.mark.engine_m4_20
@pytest.mark.parametrize("first_period,second_period,status", RECHECK_PERIODS)
async def test_weg_finalization_rechecks_drafts_against_newly_finalized_period(client_a_admin, first_period, second_period, status):
    api = client_a_admin
    data = await period_property(api, month=1)
    if first_period == second_period:
        plan = await create(api, PLANS, {
            "property_id": data["property"]["id"], "plan_year": 2025,
            "period_start": first_period[0], "period_end": first_period[1],
        })
        plans = (plan, plan)
    else:
        plans = await period_draft_plans(api, data, first_period, second_period)
    plan_values = {"planned_costs": [], "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plans[0]["id"], plan_values)
    first_plan = await api.post(f"/api/economic-plans/{plans[0]['id']}/finalize", json=plan_values)
    assert first_plan.status_code == 200, first_plan.text
    runs = [await create(api, "/api/weg-settlements", {
        "property_id": data["property"]["id"], "economic_plan_id": plan["id"],
        "period_start": plan["period_start"], "period_end": plan["period_end"],
    }) for plan in plans]
    values = {"reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "0.00",
        "paid_advances": [{"owner_profile_id": data["owner"]["id"], "paid_total": "0.00"}]}
    await attest_fixture(api, "settlement", runs[0]["id"], values)
    first = await api.post(f"/api/weg-settlements/{runs[0]['id']}/finalize", json=values)
    assert first.status_code == 200, first.text
    if first_period != second_period:
        # Retire the old plan so the second draft can use its own current finalized plan.
        await correction(api, plans[0])
        await attest_fixture(api, "economic_plan", plans[1]["id"], plan_values)
        second_plan = await api.post(f"/api/economic-plans/{plans[1]['id']}/finalize", json=plan_values)
        assert second_plan.status_code == 200, second_plan.text
    await attest_fixture(api, "settlement", runs[1]["id"], values)
    second = await api.post(f"/api/weg-settlements/{runs[1]['id']}/finalize", json=values)
    # A second statement of exactly the same period is refused too (#1067): one statement stands for a period.
    assert second.status_code == status, second.text
    assert second.json()["detail"] == {
        "code": "settlement_period_conflict",
        "message": "Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.",
    }
    assert (await api.get(f"/api/weg-settlements/{runs[1]['id']}")).json()["status"] == "draft"


@pytest.fixture
async def april(client_a_admin):
    return await period_property(client_a_admin)


async def test_admin_without_plan_dates_keeps_property_period(client_a_admin, april):
    plan = await create(client_a_admin, "/api/economic-plans", {
        "property_id": april["property"]["id"], "plan_year": 2025,
    })
    assert (plan["plan_year"], plan["period_start"], plan["period_end"]) == (2025, "2025-04-01", "2026-03-31")


@pytest.mark.engine_m4_20
async def test_plan_transition_closes_gap_after_start_month_change(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, "2025-01-01", "2025-12-31")
    changed = await api.put(f"/api/properties/{data['property']['id']}", json={"fiscal_year_start_month": 4})
    assert changed.status_code == 200, changed.text
    transition = await finalized_plan(api, data, "2026-01-01", "2026-03-31")
    assert (transition["period_start"], transition["period_end"]) == ("2026-01-01", "2026-03-31")
    # Recreating the identical finalized transition remains possible too.
    await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-03-31"})
    next_plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026})
    assert (next_plan["period_start"], next_plan["period_end"]) == ("2026-04-01", "2027-03-31")
    # The gap plan can supply the actual WEG settlement for precisely those days.
    run = await create(api, "/api/weg-settlements", {"property_id": data["property"]["id"],
        "economic_plan_id": transition["id"], "period_start": "2026-01-01", "period_end": "2026-03-31"})
    values = {"reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "0.00",
        "paid_advances": [{"owner_profile_id": data["owner"]["id"], "paid_total": "0.00"}]}
    await attest_fixture(api, "settlement", run["id"], values)
    result = await api.post(f"/api/weg-settlements/{run['id']}/finalize", json=values)
    assert result.status_code == 200, result.text
    assert (result.json()["period_start"], result.json()["period_end"]) == ("2026-01-01", "2026-03-31")
    persisted = (await api.get(f"/api/economic-plans/{original['id']}")).json()
    assert persisted["snapshot_sha256"] == original["snapshot_sha256"]


async def test_transition_plan_must_close_entire_gap(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    await finalized_plan(api, data, "2025-01-01", "2025-12-31")
    response = await api.put(f"/api/properties/{data['property']['id']}", json={"fiscal_year_start_month": 4})
    assert response.status_code == 200, response.text
    for start, end in (("2026-01-02", "2026-03-31"), ("2026-01-01", "2026-03-30")):
        invalid = await api.post("/api/economic-plans", json={"property_id": data["property"]["id"],
            "plan_year": 2026, "period_start": start, "period_end": end})
        assert invalid.status_code == 422, invalid.text


async def test_overlapping_plan_drafts_are_allowed(client_a_admin, april):
    body = {"property_id": april["property"]["id"], "plan_year": 2025,
        "period_start": "2025-07-01", "period_end": "2025-09-30"}
    await create(client_a_admin, "/api/economic-plans", body)
    short = await create(client_a_admin, "/api/economic-plans", {
        **body, "period_start": "2025-08-01", "period_end": "2025-12-31"})
    assert short["period_end"] == "2025-12-31"


async def test_nonidentical_overlaps_with_finalized_plans_are_rejected(client_a_admin, april):
    api = client_a_admin
    await finalized_plan(api, april, "2025-07-01", "2025-09-30")
    body = {"property_id": april["property"]["id"], "plan_year": 2025,
        "period_start": "2025-07-01", "period_end": "2025-09-30"}
    for start, end, status in (
        ("2025-04-01", "2025-08-31", 409),
        ("2025-08-01", "2025-12-31", 409),
        ("2025-04-01", "2025-07-01", 409),
        ("2025-09-30", "2025-12-31", 409),
        ("2025-08-01", "2025-08-31", 409),
        ("2025-07-01", "2025-08-31", 409),
        ("2025-08-01", "2025-09-30", 409),
        ("2025-04-01", "2025-12-31", 409),
        ("2025-07-01", "2025-12-31", 409),
        ("2025-04-01", "2025-09-30", 409),
        ("2025-07-01", "2025-09-30", 201),
        ("2025-04-01", "2025-06-30", 201),
        ("2025-10-01", "2025-12-31", 201),
    ):
        answer = await api.post("/api/economic-plans", json={**body, "period_start": start, "period_end": end})
        assert answer.status_code == status, answer.text
        if status == 409:
            assert answer.json()["detail"] == {
                "code": "plan_period_conflict",
                "message": "Der Zeitraum überschneidet einen finalisierten Wirtschaftsplan dieses Objekts.",
            }


@pytest.mark.parametrize("start,end", [("2025-04-01", "2026-04-01"),
    ("2025-01-01", "2025-12-31"), ("2025-07-01", "2025-06-30")])
async def test_invalid_explicit_plan_period_is_rejected(client_a_admin, april, start, end):
    answer = await client_a_admin.post("/api/economic-plans", json={"property_id": april["property"]["id"],
        "plan_year": 2025, "period_start": start, "period_end": end})
    assert answer.status_code == 422, answer.text


async def test_midyear_scope_accepts_explicit_short_plan(client_a_admin, seed_data):
    api = client_a_admin
    data = await period_property(api, month=1)
    scope_id = await period_scope(api, data, "2025-07-01", seed_data["user_a_admin_id"])
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"],
        "accounting_scope_id": scope_id, "plan_year": 2025,
        "period_start": "2025-07-01", "period_end": "2025-12-31"})
    assert (plan["period_start"], plan["period_end"]) == ("2025-07-01", "2025-12-31")


async def test_previous_proposal_uses_previous_property_period(client_a_admin, april):
    api = client_a_admin
    categories = (await api.get("/api/cost-categories")).json()
    category = next(c for c in categories if c["code"] == "GARTENPFLEGE")
    # Invoice date deliberately differs from the service period.
    for start, end, amount in (("2024-04-01", "2025-03-31", "1234.56"), ("2024-01-01", "2024-03-31", "9999.00")):
        cost = await create(api, "/api/cost-entries", {
            "property_id": april["property"]["id"], "cost_category_id": category["id"],
            "invoice_date": "2025-07-01", "service_period_from": start, "service_period_to": end,
            "gross_amount": amount, "owner_distribution_key": "MEA", "tenant_distribution_key": "WOHNFLAECHE",
            "tenant_apportionable": "UMLAGEFAEHIG",
        })
        answer = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
        assert answer.status_code == 200, answer.text
    body = {"property_id": april["property"]["id"], "plan_year": 2025}
    answer = await api.post("/api/economic-plans/previous/preview", json=body)
    assert answer.status_code == 200, answer.text
    preview = answer.json()
    assert (preview["period_start"], preview["period_end"]) == ("2024-04-01", "2025-03-31")
    assert preview["planned_costs"][0]["planned_amount"] == "1234.56"
    existing = await finalized_plan(api, april, "2025-04-01", "2026-03-31")
    plan = await create(api, "/api/economic-plans/previous", {**body,
        "expected_source_digest": preview["source_digest"], "planned_costs": preview["planned_costs"],
        "reserve_contribution_total": preview["reserve_contribution_total"]})
    assert (plan["period_start"], plan["period_end"]) == ("2025-04-01", "2026-03-31")
    values = plan["draft_inputs"]
    await attest_fixture(api, "economic_plan", plan["id"], values)
    rejected = await api.post(f"{PLANS}/{plan['id']}/finalize", json=values)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"] == exact_conflict(existing)


async def test_paid_hausgeld_and_finalized_periods_survive_property_change(client_a_admin, april):
    api = client_a_admin
    plan = await create(api, "/api/economic-plans", {"property_id": april["property"]["id"],
        "plan_year": 2025, "period_start": "2025-04-01", "period_end": "2026-03-31"})
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "1200.00"}],
        "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plan["id"], inputs)
    answer = await api.post(f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, answer.text
    frozen_plan = answer.json()
    run = await create(api, "/api/weg-settlements", {"property_id": april["property"]["id"],
        "economic_plan_id": plan["id"], "period_start": "2025-04-01", "period_end": "2026-03-31"})
    # Each payment is received in the month it is assigned to, so the statement counts April 2025 to March 2026.
    for year, month in ((2025, 3), (2025, 4), (2025, 12), (2026, 1), (2026, 3), (2026, 4)):
        await booked(api, april, year, month, hausgeld=True, value_date=f"{year}-{month:02d}-05")
    # Draft and reversed payments must not enter the derived total.
    payment = await booked(api, april, 2026, 2, hausgeld=True, amount="999.00", value_date="2026-02-05")
    answer = await api.post(f"/api/payments/{payment['id']}/reverse", json={"note": "Test reversal"})
    assert answer.status_code == 201, answer.text
    answer = await api.post(f"/api/weg-settlements/{run['id']}/paid-advances-derived")
    assert answer.status_code == 200, answer.text
    assert Decimal(answer.json()[0]["paid_total"]) == Decimal("400.00")
    # Finalize a tenant run as well and prove no historical dates/hash are rewritten.
    bk = await create(api, "/api/settlements", {**statement(april), 'heating_advance_payments_total': '0.00', "advance_payments_total": "0.00"})
    await attest_fixture(api, "settlement", bk["id"], {'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "MANUAL", "advance_payments_total": "0.00", "advance_payments_source": "MANUAL"})
    answer = await api.post(f"/api/settlements/{bk['id']}/finalize", json={})
    assert answer.status_code == 200, answer.text
    frozen_bk = answer.json()
    answer = await api.put(f"/api/properties/{april['property']['id']}", json={"fiscal_year_start_month": 10})
    assert answer.status_code == 200, answer.text
    for path, frozen in ((f"/api/economic-plans/{plan['id']}", frozen_plan), (f"/api/settlements/{bk['id']}", frozen_bk)):
        current = (await api.get(path)).json()
        for field in ("period_start", "period_end", "snapshot_sha256", "lines"):
            assert current[field] == frozen[field]


async def test_identical_plan_period_stays_allowed(client_a_admin, april):
    body = {"property_id": april["property"]["id"], "plan_year": 2025,
        "period_start": "2025-04-01", "period_end": "2026-03-31"}
    first = await create(client_a_admin, "/api/economic-plans", body)
    second = await create(client_a_admin, "/api/economic-plans", body)
    assert first["id"] != second["id"]
    assert (second["period_start"], second["period_end"]) == (first["period_start"], first["period_end"])


async def test_rejected_plan_preserves_both_records_and_the_single_finalization_event(client_a_admin, migrator_session):
    api = client_a_admin
    data = await period_property(api, month=1)
    first = await finalized_plan(api, data, "2026-01-01", "2026-12-31")
    second = await create(api, PLANS, {"property_id": data["property"]["id"], "plan_year": 2026})
    values = plan_values("1800.00")
    await attest_fixture(api, "economic_plan", second["id"], values)
    computed = await api.post(f"{PLANS}/{second['id']}/compute", json=values)
    assert computed.status_code == 200, computed.text

    async def records():
        return [(await api.get(f"{PLANS}/{plan['id']}")).json() for plan in (first, second)]

    before = await records()
    assert [row["status"] for row in before] == ["finalized", "draft"]
    assert all(row["lines"] for row in before)
    rejected = await api.post(f"{PLANS}/{second['id']}/finalize", json=values)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"] == exact_conflict(first)
    assert await records() == before
    events = await migrator_session.scalars(text("""
        SELECT entity_id FROM audit_event WHERE organization_id=:org AND action='economic_plan.finalized'
          AND entity_id IN (:first, :second)
    """), {"org": first["organization_id"], "first": first["id"], "second": second["id"]})
    assert [str(entity) for entity in events] == [first["id"]]


async def test_concurrent_finalizations_have_one_winner(client_a_admin):
    api = client_a_admin
    plans = await plan_pair(api, await period_property(api, month=1))
    values = plan_values("1200.00")
    for plan in plans:
        await attest_fixture(api, "economic_plan", plan["id"], values)
    results = await asyncio.gather(*(api.post(f"{PLANS}/{plan['id']}/finalize", json=values) for plan in plans))
    assert sorted(result.status_code for result in results) == [200, 409]
    winner, loser = sorted(results, key=lambda result: result.status_code)
    assert loser.json()["detail"] == exact_conflict(winner.json())
    rows = (await api.get(PLANS, params={"property_id": plans[0]["property_id"]})).json()
    assert sorted(row["status"] for row in rows) == ["draft", "finalized"]


async def test_zero_plan_reserves_its_period(client_a_admin):
    api = client_a_admin
    first, second = await plan_pair(api, await period_property(api, month=1))
    values = {"planned_costs": [], "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", first["id"], values)
    response = await api.post(f"{PLANS}/{first['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    await refuse_duplicate(api, second, first)


@pytest.mark.parametrize("first_end,second_start,second_end", [
    ("2026-06-30", "2026-07-01", "2026-12-31"),
    ("2026-12-31", "2027-01-01", "2027-12-31"),
])
async def test_adjacent_plans_both_finalize(client_a_admin, first_end, second_start, second_end):
    api = client_a_admin
    data = await period_property(api, month=1)
    await finalized_plan(api, data, "2026-01-01", first_end)
    await finalized_plan(api, data, second_start, second_end)


async def test_open_correction_reserves_the_period_for_its_successor(client_a_admin):
    api = client_a_admin
    first, second = await plan_pair(api, await period_property(api, month=1))
    await finalize(api, first)
    replacement = await correction(api, first)
    await refuse_duplicate(api, second, first)
    await finalize(api, replacement)


async def test_only_the_correction_chain_can_replace_an_exact_period(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    first, second = await plan_pair(api, data)

    async def check_soll(plan, total, rates):
        advance = next(line for line in plan["lines"] if line["line_type"] == "OWNER_ADVANCE")
        assert advance["planned_amount"] == total
        ledger = await api.get(f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
            "period_start": plan["period_start"], "period_end": plan["period_end"], "economic_plan_id": plan["id"],
        })
        assert ledger.status_code == 200, ledger.text
        assert ledger.json()["soll_total"] == total
        assert [(row["period_month"], row["soll"]) for row in ledger.json()["open_items"]] == list(enumerate(rates, 1))
        response = await api.get(f"{PLANS}/{plan['id']}/hausgeld-booking")
        assert response.status_code == 200, response.text
        assert [(row["period_month"], row["amount"]) for row in response.json()] == list(enumerate(rates, 1))

    original = await finalize(api, first)
    await refuse_duplicate(api, second, original)
    await check_soll(original, "1200.00", ["100.00"] * 12)
    replacement = await correction(api, first)
    await refuse_duplicate(api, second, original)
    corrected = await finalize(api, replacement, "1500.00")
    await refuse_duplicate(api, second, corrected)
    await check_soll(corrected, "1500.00", ["125.00"] * 12)
    successor = await finalize(api, await correction(api, corrected), "1000.00")
    await check_soll(successor, "1000.00", ["83.34"] * 4 + ["83.33"] * 8)


async def test_a_different_overlap_is_available_while_the_original_is_under_correction(client_a_admin, april):
    api = client_a_admin
    original = await finalized_plan(api, april, "2025-07-01", "2025-09-30")
    body = {"property_id": original["property_id"], "plan_year": 2025,
            "period_start": "2025-08-01", "period_end": "2025-12-31"}
    blocked = await api.post(PLANS, json=body)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == OVERLAP_CONFLICT
    await correction(api, original)
    await finalize(api, await create(api, PLANS, body))


async def test_legacy_duplicates_cannot_both_be_replaced(client_a_admin, migrator_session):
    api = client_a_admin
    first, second = await plan_pair(api, await period_property(api, month=1))
    await finalize(api, first)
    # Reproduce the old state without going through the new finalization guard.
    await migrator_session.execute(text("""
        UPDATE economic_plan AS b SET status='finalized', finalized_at=a.finalized_at,
            finalized_by=a.finalized_by, snapshot_payload=a.snapshot_payload, snapshot_sha256=a.snapshot_sha256
        FROM economic_plan AS a WHERE a.id=:first AND b.id=:second AND a.organization_id=b.organization_id
    """), {"first": first["id"], "second": second["id"]})
    await migrator_session.commit()
    second_correction = await correction(api, second)
    await refuse_duplicate(api, second_correction, first)
    first_correction = await correction(api, first)
    await finalize(api, first_correction)
    await refuse_duplicate(api, second_correction, first_correction)


async def test_fristen_counts_one_plan_through_payment_reversal_and_retry(worker_tenant):
    api, _ = worker_tenant
    data = await period_property(api, month=1)
    first, second = await plan_pair(api, data)

    async def overdue():
        response = await api.get("/api/fristen", params={"reference_date": "2026-03-10"})
        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["kind"] == "OFFENE_POSTEN")
        return 0 if row["status"] == "OK" else int(row["detail"].split()[0])

    baseline = await overdue()
    await finalize(api, first)
    assert await overdue() == baseline + 3
    await refuse_duplicate(api, second, first)
    assert await overdue() == baseline + 3
    payment = await booked(api, data, 2026, 1, hausgeld=True, value_date="2026-01-05")
    assert await overdue() == baseline + 2
    reversal = await api.post(f"/api/payments/{payment['id']}/reverse", json={"note": "Test reversal"})
    assert reversal.status_code == 201, reversal.text
    assert await overdue() == baseline + 3
    await refuse_duplicate(api, second, first)
    assert await overdue() == baseline + 3


async def test_sibling_scopes_and_another_property_keep_independent_plans(worker_tenant, client_b_admin, migrator_session):
    api, seed = worker_tenant
    other = await period_property(api, month=1)
    unbound = await finalized_plan(api, other, "2026-01-01", "2026-12-31")
    assert unbound["accounting_scope_id"] is None
    prop = await create(api, "/api/properties", {"name": "Gartenweg", "management_type": "WEG", "mea_denominator": 1000})
    person = await create(api, "/api/persons", {"first_name": "Anna", "last_name": "Brandt"})
    owner = await create(api, "/api/owner-profiles", {"person_id": person["id"]})
    houses = []
    for number, label in enumerate(("Haus A", "Haus B"), 1):
        unit = await create(api, "/api/units", {
            "property_id": prop["id"], "number": str(number), "usage_type": "WOHNUNG", "area": "100", "mea": "500",
        })
        await create(api, "/api/ownership", {
            "unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01",
        })
        houses.append((str(uuid4()), unit["id"], label))
    for scope, unit, label in houses:
        ids = dict(org=seed["org_a_id"], actor=seed["user_a_admin_id"], prop=prop["id"], scope=scope, unit=unit, label=label)
        await migrator_session.execute(text("""INSERT INTO accounting_scope
            (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
            VALUES (:scope,:org,:prop,'WEG',:label,'2020-01-01',false,'REVIEWED',:actor)"""), ids)
        await migrator_session.execute(text("""INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id)
            VALUES (:org,:scope,:prop,:unit)"""), ids)
        await migrator_session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','confirm','approve','export'],:actor,'Reviewed WEG access')"""), ids)
    await migrator_session.commit()

    expected = {unbound["id"]: None}
    for scope, _, _ in houses:
        body = {"property_id": prop["id"], "plan_year": 2026, "accounting_scope_id": scope}
        plan = await create(api, PLANS, body)
        assert plan["accounting_scope_id"] == scope
        assert (await finalize(api, plan))["accounting_scope_id"] == scope
        expected[plan["id"]] = scope
    duplicate = await create(api, PLANS, body)
    expected[duplicate["id"]] = body["accounting_scope_id"]
    # `plan` is the finalized plan of the same scope, not one of the sibling scope or of the other property.
    await refuse_duplicate(api, duplicate, plan)
    for plan_id, scope in expected.items():
        assert (await api.get(f"{PLANS}/{plan_id}")).json()["accounting_scope_id"] == scope
        assert (await client_b_admin.get(f"{PLANS}/{plan_id}")).status_code == 404

    def count_bindings(conn, cursor, statement, *args):
        if "accounting_scope_binding" in statement.lower():
            queries.append(statement)

    for params in ({}, {"property_id": prop["id"]}):
        queries = []
        event.listen(Engine, "before_cursor_execute", count_bindings)
        try:
            response = await api.get(PLANS, params=params)
        finally:
            event.remove(Engine, "before_cursor_execute", count_bindings)
        assert response.status_code == 200, response.text
        assert len(queries) == 1
        listed = {row["id"]: row["accounting_scope_id"] for row in response.json()}
        assert listed == {key: value for key, value in expected.items() if not params or value is not None}
        beta = await client_b_admin.get(PLANS, params=params)
        assert beta.status_code == 200, beta.text
        assert not any(row["id"] in expected for row in beta.json())


@pytest.mark.parametrize("month", [1, 4])
async def test_year_only_hausgeld_is_credited_whole_in_the_period_of_its_value_date(client_a_admin, month):
    api = client_a_admin
    data = await period_property(api, month=month)
    # Assigned to the year 2025 as a whole, received on 05.08.2025: no split by days, whatever the period start.
    await booked(api, data, 2025, None, hausgeld=True, value_date="2025-08-05")
    totals = []
    for year in (2024, 2025):
        start = f"{year}-{month:02d}-01"
        end = f"{year}-12-31" if month == 1 else f"{year + 1}-03-31"
        plan = await finalized_plan(api, data, start, end)
        run = await create(api, "/api/weg-settlements", {"property_id": data["property"]["id"],
            "economic_plan_id": plan["id"], "period_start": start, "period_end": end})
        answer = await api.post(f"/api/weg-settlements/{run['id']}/paid-advances-derived")
        assert answer.status_code == 200, answer.text
        totals.append(Decimal(answer.json()[0]["paid_total"]))
    assert totals == [Decimal("0.00"), Decimal("100.00")]


async def test_weg_rejects_overlong_period(client_a_admin, april):
    plan = await finalized_plan(client_a_admin, april, "2025-04-01", "2026-03-31")
    answer = await client_a_admin.post("/api/weg-settlements", json={"property_id": april["property"]["id"],
        "economic_plan_id": plan["id"], "period_start": "2025-04-01", "period_end": "2028-03-31"})
    assert answer.status_code == 422, answer.text


@pytest.mark.engine_m4_20
async def test_weg_overlap_checks_only_finalized_runs_for_same_property(client_a_admin, april):
    api = client_a_admin
    plan = await finalized_plan(api, april, "2025-07-01", "2025-09-30")
    body = {"property_id": april["property"]["id"], "economic_plan_id": plan["id"],
        "period_start": "2025-07-01", "period_end": "2025-09-30"}
    run = await create(api, "/api/weg-settlements", body)
    await create(api, "/api/weg-settlements", {
        **body, "period_start": "2025-08-01", "period_end": "2025-12-31"})
    other = await period_property(api)
    other_plan = await finalized_plan(api, other, "2025-04-01", "2026-03-31")
    values = {"reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "0.00",
        "paid_advances": [{"owner_profile_id": april["owner"]["id"], "paid_total": "0.00"}]}
    await attest_fixture(api, "settlement", run["id"], values)
    result = await api.post(f"/api/weg-settlements/{run['id']}/finalize", json=values)
    assert result.status_code == 200, result.text
    for start, end, status in (
        ("2025-04-01", "2025-08-31", 409),
        ("2025-08-01", "2025-12-31", 409),
        ("2025-04-01", "2025-07-01", 409),
        ("2025-09-30", "2025-12-31", 409),
        ("2025-08-01", "2025-08-31", 409),
        ("2025-07-01", "2025-08-31", 409),
        ("2025-08-01", "2025-09-30", 409),
        ("2025-04-01", "2025-12-31", 409),
        ("2025-07-01", "2025-12-31", 409),
        ("2025-04-01", "2025-09-30", 409),
        ("2025-07-01", "2025-09-30", 409),  # Identical bounds: the period has its statement already (#1067).
        ("2025-04-01", "2025-06-30", 201),
        ("2025-10-01", "2025-12-31", 201),
    ):
        answer = await api.post("/api/weg-settlements", json={**body, "period_start": start, "period_end": end})
        assert answer.status_code == status, answer.text
        if status == 409:
            assert answer.json()["detail"] == {
                "code": "settlement_period_conflict",
                "message": "Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.",
            }
    await create(api, "/api/weg-settlements", {**body, "property_id": other["property"]["id"],
        "economic_plan_id": other_plan["id"], "period_start": "2025-08-01", "period_end": "2025-12-31"})


@pytest.mark.engine_m4_20
async def test_weg_overlap_does_not_cross_accounting_contexts(client_a_admin, april, seed_data):
    api = client_a_admin
    plan = await finalized_plan(api, april, "2025-04-01", "2026-03-31")
    body = {"property_id": april["property"]["id"], "economic_plan_id": plan["id"],
        "period_start": "2025-04-01", "period_end": "2026-03-31"}
    run = await create(api, "/api/weg-settlements", body)
    values = {"reserve_override_reason": "Reviewed synthetic reserve totals", "reserve_opening_balance": "0.00",
        "paid_advances": [{"owner_profile_id": april["owner"]["id"], "paid_total": "0.00"}]}
    await attest_fixture(api, "settlement", run["id"], values)
    response = await api.post(f"/api/weg-settlements/{run['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    scope_id = await period_scope(api, april, "2025-04-01", seed_data["user_a_admin_id"])
    scoped_plan = await create(api, "/api/economic-plans", {"property_id": april["property"]["id"],
        "plan_year": 2025, "period_start": "2025-04-01", "period_end": "2026-03-31",
        "accounting_scope_id": scope_id})
    await create(api, "/api/weg-settlements", {**body, "economic_plan_id": scoped_plan["id"],
        "accounting_scope_id": scope_id, "period_start": "2026-01-01", "period_end": "2026-12-31"})


@pytest.mark.parametrize("month,year,start,end,scope_start", [
    (1, 2025, "2025-07-01", "2025-12-31", "2025-07-01"),
    (4, 2026, "2026-01-01", "2026-03-31", "2026-01-01"),
])
async def test_requested_dates_reach_scope_validation_unchanged(monkeypatch, month, year, start, end, scope_start):
    from datetime import date
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from fastapi import HTTPException
    from app.services import economic_plan_service as module

    async def prepare(plan, scope_id):
        if plan.period_start < date.fromisoformat(scope_start):
            raise HTTPException(422, "Der Zeitraum liegt nicht vollständig im Zeitraum des Abrechnungskreises.")

    scope = SimpleNamespace(lock_inputs=AsyncMock(), prepare_new=AsyncMock(side_effect=prepare))
    monkeypatch.setattr(module, "FinancialScopeService", lambda *args: scope)
    prop = SimpleNamespace(fiscal_year_start_month=month)
    monkeypatch.setattr(module, "PropertyRepository", lambda *args:
        SimpleNamespace(get_by_id=AsyncMock(return_value=prop)))
    service = module.EconomicPlanService(AsyncMock(), uuid4(), uuid4())
    service._plans = AsyncMock()
    service._plans.conflicting_plan.return_value = None
    service._plans.last_finalized_before.return_value = SimpleNamespace(period_end=date(2025, 12, 31))
    service._plans.create.side_effect = lambda plan: plan
    service._audit = AsyncMock()
    result = await service.create_draft(uuid4(), year, date.fromisoformat(start), date.fromisoformat(end))
    assert (result.period_start.isoformat(), result.period_end.isoformat()) == (start, end)


async def test_year_only_hausgeld_is_not_credited_twice_across_adjacent_periods(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    await booked(api, data, 2025, None, hausgeld=True, amount="1200.00", value_date="2025-08-05")
    totals = []
    for start, end in (("2025-01-01", "2025-06-30"), ("2025-07-01", "2025-12-31")):
        plan = await finalized_plan(api, data, start, end)
        run = await create(api, "/api/weg-settlements", {"property_id": data["property"]["id"],
            "economic_plan_id": plan["id"], "period_start": start, "period_end": end})
        answer = await api.post(f"/api/weg-settlements/{run['id']}/paid-advances-derived")
        assert answer.status_code == 200, answer.text
        totals.append(Decimal(answer.json()[0]["paid_total"]))
    # The payment counts once, in the period that contains its value date.
    assert totals == [Decimal("0.00"), Decimal("1200.00")]
    assert sum(totals) == Decimal("1200.00")


async def test_month_assigned_hausgeld_reconciles_adjacent_march_cut(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    for month in range(1, 13):
        await booked(api, data, 2025, month, hausgeld=True, value_date=f"2025-{month:02d}-05")
    totals = []
    # January, February and March (received 05.03.) precede the cut of 14.03.; the other nine months follow it.
    for start, end, expected in (("2025-01-01", "2025-03-14", "300.00"), ("2025-03-15", "2025-12-31", "900.00")):
        plan = await finalized_plan(api, data, start, end)
        run = await create(api, "/api/weg-settlements", {"property_id": data["property"]["id"],
            "economic_plan_id": plan["id"], "period_start": start, "period_end": end})
        answer = await api.post(f"/api/weg-settlements/{run['id']}/paid-advances-derived")
        assert answer.status_code == 200, answer.text
        totals.append(Decimal(answer.json()[0]["paid_total"]))
        assert totals[-1] == Decimal(expected)
    assert sum(totals) == Decimal("1200.00")
