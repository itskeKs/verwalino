"""A refused calculation or finalize names its blocker in German (#553)."""
from uuid import uuid4

import pytest

from tests.settlement_period_support import create, period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.settlement_period_support import period_property, period_scope, statement
from tests.test_property_source_enforcement import change_mode, synthetic_enforcement

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("period_data_cleanup")]

ACCOUNT = "Periodenkonto"  # The bank account `period_property` saves without an Abrechnungskreis.


async def keyed(api, path, payload):
    answer = await api.post(path, json=payload, headers={"Idempotency-Key": str(uuid4())})
    assert answer.status_code == 201, answer.text
    return answer.json()


@pytest.fixture
async def blocked_draft(client_a_admin, seed_data):
    """A tenancy statement draft in a rental Abrechnungskreis whose property still has an unclassified account."""
    api = client_a_admin
    data = await period_property(api, month=1)
    scope = await keyed(api, "/api/accounting-scopes", {
        "property_id": data["property"]["id"], "scope_type": "MIET", "label": "Mietkreis",
        "valid_from": "2020-01-01", "whole_property": True})
    await keyed(api, f"/api/accounting-scopes/{scope['id']}/grants", {
        "user_id": str(seed_data["user_a_admin_id"]), "capabilities": ["read", "prepare", "approve", "confirm"],
        "reason": "Synthetic finalize fixture"})
    run = await create(api, "/api/settlements", {
        **statement(data, "2025-01-01", "2025-12-31"), "accounting_scope_id": scope["id"],
        "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
    return {**run, "accounting_scope_id": scope["id"]}  # The statement does not echo its Abrechnungskreis.


def assert_names_the_account(answer):
    assert answer.status_code == 409, answer.text
    detail = answer.json()["detail"]
    assert detail["code"] == "SCOPE_ACCOUNT_UNCLASSIFIED", detail
    assert f"„{ACCOUNT}“" in detail["message"] and "unter „Bankkonten“" in detail["message"], detail


@pytest.mark.parametrize("action", ["compute", "finalize"])
async def test_calculating_or_finalizing_names_the_account_without_an_abrechnungskreis(client_a_admin, blocked_draft, action):
    answer = await client_a_admin.post(f"/api/settlements/{blocked_draft['id']}/{action}", json={})
    assert_names_the_account(answer)
    draft = (await client_a_admin.get(f"/api/settlements/{blocked_draft['id']}")).json()
    assert draft["status"] == "draft" and draft["snapshot_sha256"] is None and draft["finalized_at"] is None


async def test_a_plan_calculation_in_such_a_scope_names_the_account_too(client_a_admin, seed_data):
    api = client_a_admin
    data = await period_property(api, month=1)
    scope = await period_scope(api, data, "2025-01-01", seed_data["user_a_admin_id"])
    plan = await create(api, "/api/economic-plans", {
        "property_id": data["property"]["id"], "plan_year": 2025, "accounting_scope_id": scope})
    answer = await api.post(f"/api/economic-plans/{plan['id']}/compute", json={
        "planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "1200.00"}],
        "reserve_contribution_total": "0.00"})
    assert_names_the_account(answer)


def assert_refused_without_the_account(answer):
    """Another refusal than the unclassified account keeps its status and gives out no account name."""
    assert answer.status_code == 404, answer.text
    assert ACCOUNT not in answer.text, answer.text


async def test_a_user_without_approve_does_not_learn_the_account_when_finalizing(
        client_a_admin, client_a_clerk, blocked_draft, seed_data):
    answer = await client_a_admin.post(f"/api/accounting-scopes/{blocked_draft['accounting_scope_id']}/grants",
        json={"user_id": str(seed_data["user_a_clerk_id"]), "capabilities": ["read", "prepare"],
              "reason": "Synthetic clerk without approve"}, headers={"Idempotency-Key": str(uuid4())})
    assert answer.status_code == 201, answer.text
    assert_refused_without_the_account(await client_a_clerk.post(f"/api/settlements/{blocked_draft['id']}/finalize", json={}))
    # Calculating needs `prepare` only, so the account is the one thing that refuses the clerk there.
    assert_names_the_account(await client_a_clerk.post(f"/api/settlements/{blocked_draft['id']}/compute", json={}))


@pytest.mark.parametrize("action", ["compute", "finalize"])
async def test_a_paused_organization_does_not_give_out_the_account(client_a_admin, blocked_draft, seed_data, action):
    async with synthetic_enforcement(seed_data):
        await change_mode(seed_data, "PAUSED")
        assert_refused_without_the_account(await client_a_admin.post(f"/api/settlements/{blocked_draft['id']}/{action}", json={}))


@pytest.mark.parametrize("action", ["compute", "finalize"])
async def test_a_user_without_access_to_the_property_sources_does_not_learn_the_account(
        client_a_admin, blocked_draft, seed_data, action):
    async with synthetic_enforcement(seed_data):
        assert_refused_without_the_account(await client_a_admin.post(f"/api/settlements/{blocked_draft['id']}/{action}", json={}))
