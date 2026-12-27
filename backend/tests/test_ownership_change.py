"""T26: end ownership through the API and settle both owners by calendar days."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal

import httpx
import psycopg2
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.core.config import settings
from app.core.db import get_tenant_session
from app.core.security import create_session_token
from app.main import app
from app.models.ownership_history import OwnershipHistory
from app.repositories.ownership_history_repo import OwnershipHistoryRepository
from tests.weg_statement import statement_block
from tests.conftest import MIGRATOR_SYNC_URL
from tests.cost_evidence import pay_cost_sync
from tests.financial_coverage_helpers import attest_fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture
def ownership_world(seed_data):
    ids = {key: str(uuid.uuid4()) for key in (
        "property", "unit", "seller_person", "buyer_person", "seller", "buyer", "bank", "cost",
    )}
    actors = {key: uuid.uuid4() for key in (
        "org_a_id", "user_a_admin_id", "user_a_clerk_id", "user_a_readonly_id",
    )}
    params = {**ids, "org": str(actors["org_a_id"]), "actor": str(actors["user_a_admin_id"])}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO organization(id,name) VALUES (%s,'T26 synthetic')", (params["org"],))
        for key, role in (("user_a_admin_id", "OWNER_ADMIN"), ("user_a_clerk_id", "CLERK"),
                          ("user_a_readonly_id", "READ_ONLY")):
            actor = str(actors[key])
            cur.execute('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name)
                VALUES (%s,%s,%s,'synthetic-unused-password','T26')''',
                        (actor, params["org"], f"{actor}@ownership-change.invalid"))
            cur.execute("INSERT INTO membership(organization_id,user_id,role) VALUES (%s,%s,%s)",
                        (params["org"], actor, role))
        cur.execute("""INSERT INTO property(id,organization_id,name,management_type)
            VALUES (%(property)s,%(org)s,'T26 synthetic WEG','WEG')""", params)
        cur.execute("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            VALUES (%(unit)s,%(org)s,%(property)s,'1','WOHNUNG',100,100,1000)""", params)
        for owner in ("seller", "buyer"):
            cur.execute("""INSERT INTO person(id,organization_id,first_name,last_name)
                VALUES (%s,%s,%s,'T26 synthetic')""", (ids[owner + "_person"], params["org"], owner))
            cur.execute("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (%s,%s,%s)",
                        (ids[owner], params["org"], ids[owner + "_person"]))
    return {**seed_data, **actors, **ids}


def seed_financial_inputs(world):
    params = {**world, "org": str(world["org_a_id"]), "actor": str(world["user_a_admin_id"])}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO bank_account(id,organization_id,property_id,account_type,label)
            VALUES (%(bank)s,%(org)s,%(property)s,'LAUFEND','T26 synthetic')""", params)
        cur.execute("""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,
            cost_category_plan_version,invoice_date,service_period_from,service_period_to,
            gross_amount,owner_distribution_key,tenant_distribution_key,tenant_apportionable,
            status,source,confirmed_at,confirmed_by)
            SELECT %(cost)s,%(org)s,%(property)s,id,1,'2026-06-01','2026-01-01','2026-12-31',
                365,'MEA','MEA','NICHT_UMLAGEFAEHIG','confirmed','MANUAL',now(),%(actor)s
            FROM cost_category WHERE code='WEG_VERWALTERKOSTEN' AND plan_version=1""", params)
        assert cur.rowcount == 1
        pay_cost_sync(cur, world["cost"], date(2026, 6, 3))  # charged in the year it was paid (#903)


def ownership_client(world, actor="user_a_admin_id"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        cookies={settings.session_cookie_name: create_session_token(world[actor], world["org_a_id"])},
    )


@pytest_asyncio.fixture
async def client_a_admin(ownership_world):
    async with ownership_client(ownership_world) as api:
        yield api


async def create_owner(api, world, owner="seller", **changes):
    body = {"unit_id": world["unit"], "owner_profile_id": world[owner],
            "valid_from": "2026-01-01", "mea_share": "1"}
    body.update(changes)
    response = await api.post("/api/ownership", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def url(row):
    return f"/api/ownership/{row['id']}"


async def pay_without_unit(api, world, owner, *, month=1):
    """A booked Hausgeld payment of the owner without a unit: the unit account weighs it by the owner walk (#1125)."""
    seed_financial_inputs(world)  # the bank account of the property
    created = await api.post("/api/payments", json={
        "bank_account_id": world["bank"], "direction": "IN", "amount": "100.00", "value_date": f"2026-{month:02d}-05",
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": world[owner], "period_year": 2026, "period_month": month})
    assert created.status_code == 201, created.text
    booked = await api.post(f"/api/payments/{created.json()['id']}/book")
    assert booked.status_code == 200, booked.text


async def end_owner(api, row, end="2026-06-30"):
    response = await api.patch(url(row), json={"valid_to": end})
    assert response.status_code == 200, response.text
    actual = response.json()
    assert Decimal(actual["mea_share"]) == Decimal(row["mea_share"])
    assert actual == {**row, "valid_to": end, "mea_share": actual["mea_share"]}
    return actual


async def test_patch_end_persists_exclusive_bound_and_successor(client_a_admin, ownership_world):
    w = ownership_world
    seller = await create_owner(client_a_admin, w)
    seller = await end_owner(client_a_admin, seller)
    await end_owner(client_a_admin, seller)  # same request is idempotent
    buyer = await create_owner(client_a_admin, w, "buyer", valid_from="2026-07-01", mea_share="1.000000")
    async with get_tenant_session(w["org_a_id"]) as db:
        stored = await db.scalar(text("SELECT valid_to FROM ownership_history WHERE id=:id"),
                                 {"id": uuid.UUID(seller["id"])})
        assert stored == date(2026, 7, 1)
        repo = OwnershipHistoryRepository(db, w["org_a_id"])
        assert [str(o.id) for o in await repo.owners_at_date(uuid.UUID(w["unit"]), date(2026, 6, 30))] == [seller["id"]]
        assert [str(o.id) for o in await repo.owners_at_date(uuid.UUID(w["unit"]), date(2026, 7, 1))] == [buyer["id"]]
    response = await client_a_admin.get("/api/ownership", params={"unit_id": w["unit"]})
    assert response.status_code == 200, response.text
    assert response.json() == [{**seller, "valid_to": "2026-06-30"}, buyer]


async def test_co_owners_of_one_start_date_come_back_by_ascending_id(ownership_world):
    w = ownership_world
    keys = sorted((uuid.uuid4(), uuid.uuid4()), reverse=True)  # inserted largest first
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        for key, owner in zip(keys, ("seller", "buyer")):
            cur.execute("""INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from,mea_share)
                VALUES (%s,%s,%s,%s,'2026-01-01',0.5)""", (str(key), str(w["org_a_id"]), w["unit"], w[owner]))
    async with get_tenant_session(w["org_a_id"]) as db:
        history = await OwnershipHistoryRepository(db, w["org_a_id"]).list_by_unit(uuid.UUID(w["unit"]))
    assert [row.id for row in history] == sorted(keys)


async def finalize_plan(api, w, *, planned_amount="365.00"):
    response = await api.post("/api/economic-plans", json={
        "property_id": w["property"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31",
    })
    assert response.status_code == 201, response.text
    plan = response.json()["id"]
    values = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
               "planned_amount": planned_amount, "cost_group": "NICHT_UMLAGEFAEHIG"}],
              "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plan, values)
    response = await api.post(f"/api/economic-plans/{plan}/finalize", json=values)
    assert response.status_code == 200, response.text
    return plan


@pytest.mark.parametrize('start,end,months,changed', [
    # The owners changed on 1 July 2026 (the buyer's first day): one notice never spans both groups (#788, #1127).
    ('2025-01-01', '2027-12-31', None, '01.07.2026'),
    ('2026-01-01', '2026-06-30', list(range(1, 7)), None),
    ('2026-07-01', '2026-12-31', list(range(7, 13)), None),
    ('2026-09-01', '2026-12-31', list(range(9, 13)), None),
])
async def test_unit_dunning_uses_the_same_plan_window_and_transfers_as_the_account(
    client_a_admin, ownership_world, start, end, months, changed,
):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, valid_to='2026-06-30')
    await create_owner(api, w, 'buyer', valid_from='2026-07-01')
    plan = await finalize_plan(api, w, planned_amount='4800.00')
    period = {'period_start': start, 'period_end': end, 'economic_plan_id': plan}
    # The unit account owes the whole window whoever owns the unit on each due date; the notice takes one group of owners.
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    assert ledger.status_code == 200, ledger.text
    notice = await api.post('/api/dunning/owner', json={**period, 'unit_id': w['unit'], 'reference_date': '2028-01-15'})
    if months is None:
        assert notice.status_code == 422, notice.text
        assert notice.json()['detail'] == {'code': 'dunning_unit_owners_changed', 'message': (
            f'Im gewählten Zeitraum wechselten die Eigentümer der Einheit 1 am {changed}. '
            'Bitte wählen Sie einen Zeitraum davor oder danach.')}
        return
    assert notice.status_code == 201, notice.text
    assert Decimal(notice.json()['principal_amount']) == Decimal('400.00') * len(months)
    assert [r['period_month'] for r in notice.json()['included_items']] == months
    assert notice.json()['unit_id'] == w['unit'] and notice.json()['owner_profile_id'] is None


async def test_unit_dunning_refuses_the_same_history_gap_as_the_account(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, valid_to='2026-06-30')
    plan = await finalize_plan(api, w, planned_amount='4800.00')
    period = {'period_start': '2026-01-01', 'period_end': '2026-12-31', 'economic_plan_id': plan}
    # A unit with a gap in its history owes to unknown debtors; only a payment that the owner walk must weigh is refused.
    unowned = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    assert unowned.status_code == 200, unowned.text
    assert unowned.json()['soll_total'] == '4800.00'
    await pay_without_unit(api, w, 'seller')
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    notice = await api.post('/api/dunning/owner', json={**period,
        'unit_id': w['unit'], 'reference_date': '2027-01-15'})
    for response in (ledger, notice):
        assert response.status_code == 422, response.text
        assert response.json()['detail']['code'] == 'hausgeld_ownership_invalid'
    assert ledger.json()['detail'] == notice.json()['detail']
    assert [row for row in (await api.get('/api/dunning')).json() if row['unit_id'] == w['unit']] == []


async def test_unit_dunning_cannot_use_a_foreign_plan_or_a_foreign_unit(
    client_a_admin, client_b_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w)
    plan = await finalize_plan(api, w, planned_amount='4800.00')
    property_b = await client_b_admin.post('/api/properties', json={'name': 'Synthetic Beta', 'management_type': 'WEG'})
    assert property_b.status_code == 201, property_b.text
    unit_b = await client_b_admin.post('/api/units', json={
        'property_id': property_b.json()['id'], 'number': '1', 'usage_type': 'WOHNUNG'})
    assert unit_b.status_code == 201, unit_b.text
    body = {'unit_id': unit_b.json()['id'], 'economic_plan_id': plan,
        'period_start': '2026-01-01', 'period_end': '2026-12-31', 'reference_date': '2027-01-15'}
    for plan_id in (plan, str(uuid.uuid4())):
        response = await client_b_admin.post('/api/dunning/owner', json={**body, 'economic_plan_id': plan_id})
        assert response.status_code == 404, response.text
    # A unit of another organization is not found either.
    response = await client_b_admin.post('/api/dunning/owner', json={**body, 'unit_id': w['unit']})
    assert response.status_code == 404, response.text


@pytest.mark.parametrize('legacy_pdf', [
    pytest.param(True, marks=pytest.mark.engine_m4_19, id='legacy-pdf'),
    pytest.param(False, marks=pytest.mark.engine_m4_20, id='blocks'),
])
async def test_real_annual_weg_settlement_gives_the_whole_year_to_the_owner_on_the_key_date(
        client_a_admin, ownership_world, legacy_pdf):
    w, api = ownership_world, client_a_admin
    seed_financial_inputs(w)
    seller = await create_owner(api, w)
    await end_owner(api, seller)
    await create_owner(api, w, "buyer", valid_from="2026-07-01")
    plan = await finalize_plan(api, w)
    response = await api.post("/api/weg-settlements", json={
        "property_id": w["property"], "economic_plan_id": plan,
        "period_start": "2026-01-01", "period_end": "2026-12-31",
    })
    assert response.status_code == 201, response.text
    run = response.json()["id"]
    values = {"reserve_override_reason": "Reviewed synthetic opening balance", "reserve_opening_balance": "0.00",
              "paid_advances": [{"owner_profile_id": w[owner], "paid_total": "0.00"}
                                for owner in ("seller", "buyer")]}
    await attest_fixture(api, "settlement", run, values)
    response = await api.post(f"/api/weg-settlements/{run}/compute", json=values)
    assert response.status_code == 200, response.text
    data = response.json()
    if legacy_pdf:
        totals = {line["addressee_owner_profile_id"]: Decimal(line["amount"])
                  for line in data["lines"] if line["line_type"] == "OWNER_COST_TOTAL"}
        # The buyer owns the unit on 31.12.: the 365.00 of the year are the unit's and his, not split 181 / 184 by days (#899);
        # the seller keeps her Hausgeld block of the plan, with no cost.
        assert totals == {w["seller"]: Decimal("0.00"), w["buyer"]: Decimal("365.00")}
        cost_lines = {line["addressee_owner_profile_id"]: line for line in data["lines"]
                      if line["cost_category_code"] == "WEG_VERWALTERKOSTEN"}
        assert set(cost_lines) == {w["buyer"]}
        cost_line = cost_lines[w["buyer"]]
    else:
        # The same figures per block: the seller's block (until 30.06.) carries no cost, the block of the owner on the key date
        # (the buyer since 01.07.) the 365.00 of the year, and the cost line is addressed to that block.
        totals = {owner: Decimal(statement_block(data, w[owner])["owner_cost_total"]) for owner in ("seller", "buyer")}
        assert totals == {"seller": Decimal("0.00"), "buyer": Decimal("365.00")}
        cost_lines = [line for line in data["lines"] if line["cost_category_code"] == "WEG_VERWALTERKOSTEN"]
        assert [(line["addressee_unit_id"], line["addressee_since"]) for line in cost_lines] == [(w["unit"], "2026-07-01")]
        cost_line = cost_lines[0]
    # The cost is charged in the year it was paid (#903): no days, the note names the payment.
    assert cost_line["time_share_days"] is None
    assert "gezahlt am 03.06.2026" in cost_line["note"]
    response = await api.post(f"/api/weg-settlements/{run}/finalize", json=values)
    assert response.status_code == 200, response.text
    frozen = response.json()
    assert frozen["status"] == "finalized" and frozen["snapshot_sha256"]
    if legacy_pdf:
        pdf = await api.get(f"/api/weg-settlements/{run}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # Ending history later must not rewrite an already released statement/document.
    await end_owner(api, seller, "2026-06-29")
    assert (await api.get(f"/api/weg-settlements/{run}")).json() == frozen
    if legacy_pdf:
        assert (await api.get(f"/api/weg-settlements/{run}/pdf")).content == pdf.content


@pytest.mark.parametrize("body", [
    {}, {"valid_to": None}, {"valid_to": "not-a-date"},
    {"valid_to": "2025-12-31"}, {"valid_to": "9999-12-31"},
    *[{"valid_to": "2026-06-30", field: value} for field, value in (
        ("unit_id", str(uuid.uuid4())), ("owner_profile_id", str(uuid.uuid4())),
        ("organization_id", str(uuid.uuid4())), ("valid_from", "2025-01-01"),
        ("mea_share", "0.5"), ("notes", "not editable"), ("id", str(uuid.uuid4())),
    )],
])
async def test_only_required_representable_end_is_accepted(client_a_admin, ownership_world, body):
    row = await create_owner(client_a_admin, ownership_world)
    response = await client_a_admin.patch(url(row), json=body)
    assert response.status_code == 422, response.text
    response = await client_a_admin.get("/api/ownership", params={"unit_id": ownership_world["unit"]})
    assert len(response.json()) == 1 and response.json()[0]["valid_to"] is None


@pytest.mark.parametrize("start,end", [
    ("1990-01-01", "1990-01-01"), ("2090-01-01", "2090-12-31"),
    ("2024-02-28", "2024-02-29"), ("9999-12-30", "9999-12-30"),
])
async def test_calendar_end_has_no_today_only_policy(client_a_admin, ownership_world, start, end):
    row = await create_owner(client_a_admin, ownership_world, valid_from=start)
    await end_owner(client_a_admin, row, end)


async def test_authentication_roles_and_tenant_isolation(client_a_admin, client_b_admin, ownership_world):
    w = ownership_world
    row = await create_owner(client_a_admin, w)
    async with ownership_client(w, "user_a_readonly_id") as reader:
        response = await reader.patch(url(row), json={"valid_to": "2026-06-30"})
        assert response.status_code == 403, response.text
    response = await client_b_admin.patch(url(row), json={"valid_to": "2026-06-30"})
    assert response.status_code == 404, response.text
    async with get_tenant_session(w["org_b_id"]) as db:
        assert await db.scalar(text("SELECT count(*) FROM ownership_history WHERE id=:id"),
                               {"id": uuid.UUID(row["id"])}) == 0
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        response = await anon.patch(url(row), json={"valid_to": "2026-06-30"})
        assert response.status_code == 401, response.text
    assert (await client_a_admin.patch(f"/api/ownership/{uuid.uuid4()}", json={"valid_to": "2026-06-30"})).status_code == 404
    assert (await client_a_admin.patch("/api/ownership/not-a-uuid", json={"valid_to": "2026-06-30"})).status_code == 422
    async with ownership_client(w, "user_a_clerk_id") as clerk:
        await end_owner(clerk, row)


async def test_same_owner_overlap_rolls_back_but_coowners_are_legal(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    seller = await create_owner(api, w, valid_to="2026-06-30")
    later = await create_owner(api, w, valid_from="2026-07-01")
    # Different profiles may own concurrently; do not invent a one-owner rule.
    buyer = await create_owner(api, w, "buyer", valid_from="2026-01-01", mea_share="0.5")
    await end_owner(api, buyer)
    conflict = await api.patch(url(seller), json={"valid_to": "2026-07-01"})
    assert conflict.status_code == 409, conflict.text
    listing = (await api.get("/api/ownership", params={"unit_id": w["unit"]})).json()
    by_id = {row["id"]: row for row in listing}
    assert len(by_id) == 3
    assert by_id[seller["id"]]["valid_to"] == "2026-06-30"
    assert by_id[later["id"]]["valid_to"] is None
    await end_owner(api, seller, "2026-06-29")  # healthy next transaction after conflict


async def test_concurrent_identical_ends_are_idempotent(client_a_admin, ownership_world):
    row = await create_owner(client_a_admin, ownership_world)
    async with ownership_client(ownership_world) as second:
        responses = await asyncio.wait_for(asyncio.gather(
            client_a_admin.patch(url(row), json={"valid_to": "2026-06-30"}),
            second.patch(url(row), json={"valid_to": "2026-06-30"}),
        ), timeout=15)
    assert [response.status_code for response in responses] == [200, 200], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    async with get_tenant_session(ownership_world["org_a_id"]) as db:
        assert await db.scalar(text("SELECT count(*) FROM ownership_history WHERE unit_id=:unit"),
                               {"unit": uuid.UUID(ownership_world["unit"])}) == 1


async def test_patch_uses_financial_lock_before_parent_lock_and_ambient_rollback(
    client_a_admin, ownership_world, monkeypatch,
):
    from app.repositories.ownership_history_repo import OwnershipHistoryRepository
    from app.services.financial_scope_service import FinancialScopeService
    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import AsyncSession

    row = await create_owner(client_a_admin, ownership_world)
    calls = []
    original_inputs = FinancialScopeService.lock_inputs
    original_parent = OwnershipHistoryRepository.get_by_id_for_update
    original_flush = AsyncSession.flush

    async def inputs(service):
        calls.append("financial-inputs")
        return await original_inputs(service)

    async def parent(repo, entity_id):
        assert calls == ["financial-inputs"]
        calls.append("parent")
        return await original_parent(repo, entity_id)

    async def fail_after_flush(db, *args, **kwargs):
        await original_flush(db, *args, **kwargs)
        if any(isinstance(entity, OwnershipHistory)
               for entity in db.identity_map.values()):
            raise HTTPException(409, "Synthetic failure after flush")

    with monkeypatch.context() as patch:
        patch.setattr(FinancialScopeService, "lock_inputs", inputs)
        patch.setattr(OwnershipHistoryRepository, "get_by_id_for_update", parent)
        patch.setattr(AsyncSession, "flush", fail_after_flush)
        response = await client_a_admin.patch(url(row), json={"valid_to": "2026-06-30"})
        assert response.status_code == 409, response.text
    assert calls == ["financial-inputs", "parent"]
    async with get_tenant_session(ownership_world["org_a_id"]) as db:
        assert await db.scalar(text("SELECT valid_to FROM ownership_history WHERE id=:id"),
                               {"id": uuid.UUID(row["id"])}) is None
    await end_owner(client_a_admin, row)


async def test_live_source_prepare_contact_revocation_and_pause_without_bypasses(
    client_a_admin, ownership_world,
):
    from tests.contact_source_fixtures import grant_contact
    from tests.test_property_source_access import grant
    from tests.test_source_security_lifecycle import accepted, status, transition, transition_body

    w, api = ownership_world, client_a_admin
    row = await create_owner(api, w)
    domain, initial_receipt = await grant(api, w, w["property"], caps=["read", "prepare", "export"])
    person_domain, contact_receipt = await grant_contact(api, w, w["seller_person"], caps=["read"])
    await grant_contact(api, w, w["buyer_person"], caps=["read"])
    decision = await accepted(api)
    response = await transition(api, transition_body(await status(api), "ENFORCED", decision))
    assert response.status_code == 201, response.text
    response = await api.post(f"/api/property-data-domains/{domain}/grants/{initial_receipt}/revoke")
    assert response.status_code == 204, response.text
    response = await api.post(f"/api/property-data-domains/{domain}/grants", json={
        "user_id": str(w["user_a_admin_id"]), "capabilities": ["read", "export"],
        "reason": "T26 read without preparation",
    }, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 201, response.text
    read_receipt = response.json()["id"]
    visible = await api.get("/api/ownership", params={"unit_id": w["unit"]})
    assert visible.status_code == 200 and len(visible.json()) == 1, visible.text
    response = await api.patch(url(row), json={"valid_to": "2026-06-30"})
    assert response.status_code == 404, response.text  # read is not prepare

    async def prepare():
        response = await api.post(f"/api/property-data-domains/{domain}/grants", json={
            "user_id": str(w["user_a_admin_id"]), "capabilities": ["read", "prepare"],
            "reason": "T26 explicit preparation",
        }, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    response = await api.post(f"/api/property-data-domains/{domain}/grants/{read_receipt}/revoke")
    assert response.status_code == 204, response.text
    receipt = await prepare()
    row = await end_owner(api, row)
    response = await api.post(f"/api/property-data-domains/{domain}/grants/{receipt}/revoke")
    assert response.status_code == 204, response.text
    response = await api.patch(url(row), json={"valid_to": "2026-06-29"})
    assert response.status_code == 404, response.text
    # Even an idempotent request must still authorize preparation.
    assert (await api.patch(url(row), json={"valid_to": "2026-06-30"})).status_code == 404
    await prepare()
    response = await api.post(f"/api/person-data-domains/{person_domain}/grants/{contact_receipt}/revoke")
    assert response.status_code == 204, response.text
    response = await api.patch(url(row), json={"valid_to": "2026-06-29"})
    assert response.status_code == 404, response.text
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
                         {"actor": str(w["user_a_admin_id"])})
        # Retained history can remain readable; revoked contact effect authority
        # must nevertheless prevent any end-date mutation.
        assert await db.scalar(text("SELECT valid_to FROM ownership_history WHERE id=:id"),
                               {"id": uuid.UUID(row["id"])}) == date(2026, 7, 1)
    response = await api.post(f"/api/person-data-domains/{person_domain}/grants", json={
        "user_id": str(w["user_a_admin_id"]), "capabilities": ["read"], "reason_code": "TEAM_ACCESS",
    }, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 201, response.text
    response = await transition(api, transition_body(await status(api), "PAUSED"))
    assert response.status_code == 201, response.text
    response = await api.patch(url(row), json={"valid_to": "2026-06-29"})
    assert response.status_code == 404, response.text
    # Inspect retained originals as the fixture migrator, not by relaxing source RLS.
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT valid_to FROM ownership_history WHERE id=%s", (row["id"],))
        assert cur.fetchone() == (date(2026, 7, 1),)


async def test_booked_hausgeld_and_old_history_are_retained(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    seed_financial_inputs(w)
    row = await create_owner(api, w)
    response = await api.post("/api/payments", json={
        "bank_account_id": w["bank"], "property_id": w["property"], "direction": "IN",
        "amount": "30.00", "value_date": "2026-01-05", "payment_type": "HAUSGELD_VORSCHUSS",
        "owner_profile_id": w["seller"], "period_year": 2026, "period_month": 1,
    })
    assert response.status_code == 201, response.text
    payment = response.json()["id"]
    response = await api.post(f"/api/payments/{payment}/book")
    assert response.status_code == 200, response.text
    async with get_tenant_session(w["org_a_id"]) as db:
        before = await db.scalar(text("SELECT to_jsonb(p) FROM payment p WHERE id=:id"),
                                 {"id": uuid.UUID(payment)})
        old = await db.scalar(text("SELECT to_jsonb(h) FROM ownership_history h WHERE id=:id"),
                              {"id": uuid.UUID(row["id"])})
    await end_owner(api, row)
    async with get_tenant_session(w["org_a_id"]) as db:
        assert await db.scalar(text("SELECT to_jsonb(p) FROM payment p WHERE id=:id"),
                               {"id": uuid.UUID(payment)}) == before
        after = await db.scalar(text("SELECT to_jsonb(h) FROM ownership_history h WHERE id=:id"),
                                {"id": uuid.UUID(row["id"])})
    assert before["status"] == "booked"
    assert {key: value for key, value in after.items() if key not in {"valid_to", "updated_at"}} == {
        key: value for key, value in old.items() if key not in {"valid_to", "updated_at"}}
    assert after["valid_to"] == "2026-07-01"


async def input_owner_draft(api, world):
    seed_financial_inputs(world)
    seller = await create_owner(api, world)
    plan = await finalize_plan(api, world)
    response = await api.get(f"/api/economic-plans/{plan}")
    assert response.status_code == 200, response.text
    assert {line["owner_profile_id"] for line in response.json()["lines"]
            if line["owner_profile_id"]} == {world["seller"]}
    await end_owner(api, seller)
    await create_owner(api, world, "buyer", valid_from="2026-07-01", valid_to="2026-12-31")
    response = await api.post("/api/weg-settlements", json={
        "property_id": world["property"], "economic_plan_id": plan,
        "period_start": "2026-01-01", "period_end": "2026-12-31",
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.engine_m4_20
async def test_input_owners_include_buyer_missing_from_frozen_plan(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    run = await input_owner_draft(api, w)
    response = await api.get(f"/api/weg-settlements/{run}/input-owners")
    assert response.status_code == 200, response.text
    assert response.json() == [w["buyer"], w["seller"]]  # by first name, not by id
    values = {"reserve_override_reason": "Reviewed synthetic opening balance", "reserve_opening_balance": "0.00",
              "paid_advances": [{"owner_profile_id": w["seller"], "paid_total": "0.00"}]}
    incomplete = await api.post("/api/financial-input-coverage", json={
        "subject_kind": "settlement", "subject_id": run, "values": values,
        "confirmed_complete": True, "reason": "T26 incomplete owner coverage must stay rejected",
        "source_document_ids": [],
    })
    assert incomplete.status_code == 422, incomplete.text
    assert incomplete.json()["detail"]["blockers"][0]["code"] == "owner_payment_coverage_missing"
    values["paid_advances"] = [{"owner_profile_id": owner, "paid_total": "0.00"}
                               for owner in response.json()]
    await attest_fixture(api, "settlement", run, values)
    finalized = await api.post(f"/api/weg-settlements/{run}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    totals = {w[key]: Decimal(statement_block(finalized.json(), w[key])['owner_cost_total'])
              for key in ('seller', 'buyer')}
    # The buyer, missing from the frozen plan, owns the unit on 31.12.: the year's cost is his; the seller keeps her
    # Hausgeld block of the plan and no cost (#899; was 181.00 / 184.00 by days).
    assert totals == {w["seller"]: Decimal("0.00"), w["buyer"]: Decimal("365.00")}
    before = finalized.json()
    assert (await api.get(f"/api/weg-settlements/{run}/input-owners")).json() == response.json()
    assert (await api.get(f"/api/weg-settlements/{run}")).json() == before


def input_owner_state(world):
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        result = {}
        for table in ("settlement_run", "settlement_line", "coverage_declaration", "audit_event",
                      "economic_plan", "economic_plan_line", "ownership_history"):
            cur.execute(f"SELECT to_jsonb(t) FROM {table} t WHERE organization_id=%s ORDER BY id",
                        (str(world["org_a_id"]),))
            result[table] = cur.fetchall()
        return result


async def test_input_owners_read_auth_type_isolation_and_no_effects(
    client_a_admin, client_b_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    run = await input_owner_draft(api, w)
    path = f"/api/weg-settlements/{run}/input-owners"
    asset = await api.post("/api/weg-settlements/asset-reports", json={
        "property_id": w["property"], "period_start": "2026-01-01", "period_end": "2026-12-31",
    })
    assert asset.status_code == 201, asset.text
    before = input_owner_state(w)
    async with ownership_client(w, "user_a_readonly_id") as reader:
        response = await reader.get(path)
        assert response.status_code == 200, response.text
        assert response.json() == [w["buyer"], w["seller"]]  # by first name, not by id
    assert (await client_b_admin.get(path)).status_code == 404
    assert (await api.get(f"/api/weg-settlements/{uuid.uuid4()}/input-owners")).status_code == 404
    assert (await api.get(f"/api/weg-settlements/{asset.json()['id']}/input-owners")).status_code == 404
    assert (await api.get("/api/weg-settlements/not-a-uuid/input-owners")).status_code == 422
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get(path)).status_code == 401
    assert input_owner_state(w) == before


def bind_input_owner_scope(world, run, *, whole_property):
    scope, grant = str(uuid.uuid4()), str(uuid.uuid4())
    params = {**world, "scope": scope, "grant": grant, "run": run,
              "org": str(world["org_a_id"]), "actor": str(world["user_a_admin_id"]),
              "reader": str(world["user_a_readonly_id"]), "whole": whole_property}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO accounting_scope
            (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
            VALUES (%(scope)s,%(org)s,%(property)s,'WEG','T26 input owner scope','2026-01-01',
                    %(whole)s,'REVIEWED',%(actor)s)""", params)
        if not whole_property:
            cur.execute("""INSERT INTO accounting_scope_unit(organization_id,property_id,scope_id,unit_id)
                VALUES (%(org)s,%(property)s,%(scope)s,%(unit)s)""", params)
        # Bind every existing financial source, as the normal reviewed-scope setup does.
        for table, key in (("bank_account", "bank"), ("cost_entry", "cost"),
                           ("settlement_run", "run"), ("economic_plan", "plan")):
            if key == "plan":
                cur.execute("SELECT economic_plan_id FROM settlement_run WHERE id=%(run)s", params)
                params["plan"] = str(cur.fetchone()[0])
            cur.execute(f"""INSERT INTO accounting_scope_binding
                (organization_id,property_id,scope_id,{table}_id,origin,reason,reviewed_by)
                VALUES (%(org)s,%(property)s,%(scope)s,%({key})s,'REVIEWED',
                        'T26 complete synthetic inputs',%(actor)s)""", params)
        cur.execute("""INSERT INTO scope_grant
            (id,organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (%(grant)s,%(org)s,%(scope)s,%(reader)s,ARRAY['read'],%(actor)s,'T26 explicit read')""", params)
    return scope, grant


async def test_input_owners_exact_partial_scope_period_and_live_grant(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    run = await input_owner_draft(api, w)
    extra = {key: str(uuid.uuid4()) for key in ("old_person", "old", "outside_person", "outside", "outside_unit")}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        for owner in ("old", "outside"):
            cur.execute("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (%s,%s,'T26','Excluded')",
                        (extra[owner + "_person"], str(w["org_a_id"])))
            cur.execute("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (%s,%s,%s)",
                        (extra[owner], str(w["org_a_id"]), extra[owner + "_person"]))
        cur.execute("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,mea)
            VALUES (%s,%s,%s,'outside','WOHNUNG',100,1000)""",
                    (extra["outside_unit"], str(w["org_a_id"]), w["property"]))
    w.update(extra)
    await create_owner(api, w, "old", valid_from="2025-01-01", valid_to="2025-12-31")
    await create_owner(api, w, "old", valid_from="2027-01-01", valid_to="2027-12-31")
    await create_owner(api, w, "outside", unit_id=w["outside_unit"])
    _, grant = bind_input_owner_scope(w, run, whole_property=False)
    path = f"/api/weg-settlements/{run}/input-owners"
    # Organization admin is not an implicit financial-scope reader.
    assert (await api.get(path)).status_code == 404
    async with ownership_client(w, "user_a_readonly_id") as reader:
        response = await reader.get(path)
        assert response.status_code == 200, response.text
        assert response.json() == [w["buyer"], w["seller"]]  # by first name, not by id
        with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
            cur.execute("UPDATE scope_grant SET revoked_at=clock_timestamp(),revoked_by=%s WHERE id=%s",
                        (str(w["user_a_admin_id"]), grant))
        assert (await reader.get(path)).status_code == 404


async def test_input_owners_requires_complete_live_property_and_contact_sources(client_a_admin, ownership_world):
    from tests.contact_source_fixtures import grant_contact
    from tests.test_property_source_access import grant
    from tests.test_source_security_lifecycle import accepted, status, transition, transition_body

    w, api = ownership_world, client_a_admin
    run = await input_owner_draft(api, w)
    scope, _ = bind_input_owner_scope(w, run, whole_property=True)
    response = await api.post(f"/api/accounting-scopes/{scope}/grants", json={
        "user_id": str(w["user_a_admin_id"]), "capabilities": ["read", "prepare", "confirm", "approve", "export"],
        "reason": "T26 explicit synthetic finance administration",
    }, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 201, response.text
    domain, _ = await grant(api, w, w["property"], caps=["read", "prepare", "export"])

    async def reader_property():
        response = await api.post(f"/api/property-data-domains/{domain}/grants", json={
            "user_id": str(w["user_a_readonly_id"]), "capabilities": ["read"],
            "reason": "T26 explicit input source read",
        }, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    property_receipt = await reader_property()
    contact_grants = {}
    for owner in ("seller", "buyer"):
        contact_domain, _ = await grant_contact(api, w, w[owner + "_person"], caps=["read"])
        response = await api.post(f"/api/person-data-domains/{contact_domain}/grants", json={
            "user_id": str(w["user_a_readonly_id"]), "capabilities": ["read"], "reason_code": "TEAM_ACCESS",
        }, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert response.status_code == 201, response.text
        contact_grants[owner] = (contact_domain, response.json()["id"])
    decision = await accepted(api)
    response = await transition(api, transition_body(await status(api), "ENFORCED", decision))
    assert response.status_code == 201, response.text
    path = f"/api/weg-settlements/{run}/input-owners"
    async with ownership_client(w, "user_a_readonly_id") as reader:
        response = await reader.get(path)
        assert response.status_code == 200, response.text
        assert response.json() == [w["buyer"], w["seller"]]  # by first name, not by id
        revoked = await api.post(f"/api/property-data-domains/{domain}/grants/{property_receipt}/revoke")
        assert revoked.status_code == 204, revoked.text
        # A visible draft is not authority to leak a shortened list of input owners.
        assert (await reader.get(f"/api/weg-settlements/{run}")).status_code == 200
        assert (await reader.get(path)).status_code == 404
        await reader_property()
        assert (await reader.get(path)).status_code == 200
        contact_domain, receipt = contact_grants["buyer"]
        revoked = await api.post(f"/api/person-data-domains/{contact_domain}/grants/{receipt}/revoke")
        assert revoked.status_code == 204, revoked.text
        assert (await reader.get(path)).status_code == 404


# -- #668: a mistaken share or start date is corrected, never rewritten ---------------------

async def correct(api, row, **changes):
    body = {"valid_from": row["valid_from"], "mea_share": row["mea_share"], **changes}
    return await api.post(f"{url(row)}/correction", json=body)


async def history(api, w):
    response = await api.get("/api/ownership", params={"unit_id": w["unit"]})
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()}


async def test_correcting_a_share_keeps_the_mistaken_row_visible_and_out_of_the_present(
    client_a_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    mistaken = await create_owner(api, w, "buyer", mea_share="30")
    response = await correct(api, mistaken, mea_share="50")
    assert response.status_code == 201, response.text
    replacement = response.json()
    assert replacement["id"] != mistaken["id"]
    assert replacement["corrected_at"] is None and replacement["corrected_by_name"] is None
    assert [replacement[k] for k in ("unit_id", "owner_profile_id", "valid_from", "valid_to")] == [
        mistaken[k] for k in ("unit_id", "owner_profile_id", "valid_from", "valid_to")]
    assert Decimal(replacement["mea_share"]) == 50
    rows = await history(api, w)
    assert set(rows) == {mistaken["id"], replacement["id"]}
    old = rows[mistaken["id"]]
    assert (old["valid_from"], old["valid_to"], Decimal(old["mea_share"])) == ("2026-01-01", None, 30)
    assert old["corrected_at"] is not None and old["corrected_by_name"] == "T26"
    at = await api.get("/api/ownership", params={"unit_id": w["unit"], "at_date": "2026-03-01"})
    assert [row["id"] for row in at.json()] == [replacement["id"]]
    async with get_tenant_session(w["org_a_id"]) as db:
        author = await db.scalar(text("SELECT corrected_by FROM ownership_history WHERE id=:id"),
                                 {"id": uuid.UUID(mistaken["id"])})
        assert author == w["user_a_admin_id"]


async def test_correcting_a_start_date_keeps_the_end_of_an_ended_row(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    ended = await create_owner(api, w, valid_to="2026-06-30")
    response = await correct(api, ended, valid_from="2026-03-15")
    assert response.status_code == 201, response.text
    assert (response.json()["valid_from"], response.json()["valid_to"]) == ("2026-03-15", "2026-06-30")
    assert Decimal(response.json()["mea_share"]) == 1
    async with get_tenant_session(w["org_a_id"]) as db:
        stored = await db.scalar(text("SELECT valid_to FROM ownership_history WHERE id=:id"),
                                 {"id": uuid.UUID(response.json()["id"])})
        assert stored == date(2026, 7, 1)  # the exclusive bound is carried over unchanged
    one_day = await correct(api, response.json(), valid_from="2026-06-30")
    assert one_day.status_code == 201, one_day.text


async def test_a_row_can_be_corrected_twice_through_its_replacement(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    first = await create_owner(api, w, "buyer", mea_share="30")
    second = (await correct(api, first, mea_share="40")).json()
    third = await correct(api, second, mea_share="50", valid_from="2026-02-01")
    assert third.status_code == 201, third.text
    rows = await history(api, w)
    assert sorted(r["id"] for r in rows.values() if r["corrected_at"] is None) == [third.json()["id"]]
    assert {rows[first["id"]]["mea_share"], rows[second["id"]]["mea_share"]} == {"30.000000", "40.000000"}
    assert rows[first["id"]]["corrected_at"] and rows[second["id"]]["corrected_at"]
    again = await correct(api, first, mea_share="60")
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == "ownership_already_corrected"
    assert again.json()["detail"]["message"].startswith("Dieser Eintrag wurde bereits korrigiert.")
    assert await history(api, w) == rows


@pytest.mark.parametrize("changes,status,code", [
    ({}, 422, "ownership_correction_unchanged"),
    ({"mea_share": "30.0"}, 422, "ownership_correction_unchanged"),
    ({"valid_from": "2026-07-01"}, 422, "ownership_correction_period"),
    ({"valid_from": "2027-01-01"}, 422, "ownership_correction_period"),
    *[({"mea_share": share}, 422, "ownership_correction_share")
      for share in ("abc", "0", "-5", "1000000", "NaN", "Infinity", "1,2,3", "999999,9999999", "0,0000001",
                    "1.000", "12.500", "999.999")],  # #1037: a dot that can be a thousands dot
])
async def test_a_refused_correction_names_its_reason_and_changes_nothing(
    client_a_admin, ownership_world, changes, status, code,
):
    w, api = ownership_world, client_a_admin
    row = await create_owner(api, w, mea_share="30", valid_to="2026-06-30")
    before = await history(api, w)
    response = await correct(api, row, **changes)
    assert response.status_code == status, response.text
    detail = response.json()["detail"]
    assert detail["code"] == code and detail["message"].endswith(".")
    assert await history(api, w) == before


async def test_a_share_that_rounds_to_the_stored_one_is_unchanged_not_a_new_row(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    row = await create_owner(api, w, "buyer", mea_share="50")
    before = await history(api, w)
    response = await correct(api, row, mea_share="50,0000001")  # stored as 50.000000 either way
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "ownership_correction_unchanged"
    assert await history(api, w) == before


async def test_a_share_as_the_api_returns_it_is_accepted_back_in_a_correction(client_a_admin, ownership_world):
    """The six decimals the API returns ("12.125000", "300.000000") stay decimals, so a client may send them back (#1037)."""
    w, api = ownership_world, client_a_admin
    row = await create_owner(api, w, "buyer", mea_share="12,125")
    assert row["mea_share"] == "12.125000"
    again = await correct(api, row, mea_share=row["mea_share"], valid_from="2026-02-01")
    assert again.status_code == 201, again.text
    assert again.json()["mea_share"] == "12.125000"
    big = await correct(api, again.json(), mea_share="300.000000", valid_from="2026-03-01")
    assert big.status_code == 201, big.text
    assert big.json()["mea_share"] == "300.000000"


async def test_a_blank_share_and_a_decimal_comma_are_accepted(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    row = await create_owner(api, w, "buyer", mea_share="30")
    comma = await correct(api, row, mea_share="0,5")
    assert comma.status_code == 201, comma.text
    assert Decimal(comma.json()["mea_share"]) == Decimal("0.5")
    blank = await correct(api, comma.json(), mea_share=None)
    assert blank.status_code == 201, blank.text
    assert blank.json()["mea_share"] is None


async def test_a_correction_that_overlaps_the_same_person_is_refused_in_german_and_rolled_back(
    client_a_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    earlier = await create_owner(api, w, valid_to="2026-06-30")
    later = await create_owner(api, w, valid_from="2026-07-01")
    before = await history(api, w)
    response = await correct(api, later, valid_from="2026-06-30")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ownership_correction_overlap"
    assert "überschneidet sich" in detail["message"]
    assert await history(api, w) == before  # the mistaken row was not marked either
    ok = await correct(api, later, valid_from="2026-07-02")  # a healthy next transaction
    assert ok.status_code == 201, ok.text
    assert (await history(api, w))[earlier["id"]]["corrected_at"] is None


async def test_a_corrected_row_cannot_be_ended_and_its_replacement_can(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    mistaken = await create_owner(api, w, mea_share="30")
    replacement = (await correct(api, mistaken, mea_share="50")).json()
    response = await client_a_admin.patch(url(mistaken), json={"valid_to": "2026-06-30"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "ownership_corrected"
    assert (await history(api, w))[mistaken["id"]]["valid_to"] is None
    await end_owner(api, replacement)


async def test_correction_roles_and_organization_isolation(client_a_admin, client_b_admin, ownership_world):
    w = ownership_world
    row = await create_owner(client_a_admin, w, mea_share="30")
    body = {"valid_from": "2026-01-01", "mea_share": "50"}
    async with ownership_client(w, "user_a_readonly_id") as reader:
        assert (await reader.post(f"{url(row)}/correction", json=body)).status_code == 403
    assert (await client_b_admin.post(f"{url(row)}/correction", json=body)).status_code == 404
    assert (await client_a_admin.post(f"/api/ownership/{uuid.uuid4()}/correction", json=body)).status_code == 404
    assert (await client_a_admin.post("/api/ownership/not-a-uuid/correction", json=body)).status_code == 422
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.post(f"{url(row)}/correction", json=body)).status_code == 401
    assert (await client_a_admin.post(f"{url(row)}/correction", json={**body, "valid_to": "2026-06-30"})).status_code == 422
    assert (await history(client_a_admin, w))[row["id"]]["corrected_at"] is None
    async with ownership_client(w, "user_a_clerk_id") as clerk:
        assert (await correct(clerk, row, mea_share="50")).status_code == 201
    async with get_tenant_session(w["org_b_id"]) as db:
        assert await db.scalar(text("SELECT count(*) FROM ownership_history")) == 0


def settlement_values(w):
    return {"reserve_override_reason": "Reviewed synthetic opening balance", "reserve_opening_balance": "0.00",
            "paid_advances": [{"owner_profile_id": w[owner], "paid_total": "0.00"} for owner in ("seller", "buyer")]}


async def new_settlement(api, w, plan):
    response = await api.post("/api/weg-settlements", json={
        "property_id": w["property"], "economic_plan_id": plan,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def run_settlement(api, w, run, action="compute"):
    values = settlement_values(w)
    await attest_fixture(api, "settlement", run, values)
    return await api.post(f"/api/weg-settlements/{run}/{action}", json=values)


def assert_joint_cost(statement, w):
    block, = statement['block_results']
    assert set(block['owner_profile_ids']) == {w['seller'], w['buyer']}
    assert block['owner_cost_total'] == '365.00'


@pytest.mark.parametrize('legacy_pdf', [
    pytest.param(True, marks=pytest.mark.engine_m4_19, id='legacy-pdf'),
    pytest.param(False, marks=pytest.mark.engine_m4_20, id='blocks'),
])
async def test_corrections_apply_to_the_next_settlement_and_never_change_a_finalized_one(
    client_a_admin, ownership_world, legacy_pdf,
):
    w, api = ownership_world, client_a_admin
    seed_financial_inputs(w)
    seller = await create_owner(api, w, mea_share="50")
    buyer = await create_owner(api, w, "buyer", mea_share="50")
    plan = await finalize_plan(api, w)
    buyer = (await correct(api, buyer, mea_share="30")).json()
    run = await new_settlement(api, w, plan)
    refused = await run_settlement(api, w, run)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "weg_co_owner_shares_mismatch"
    assert "„Korrigieren“" in refused.json()["detail"]["message"]
    buyer = (await correct(api, buyer, mea_share="50")).json()
    computed = await run_settlement(api, w, run)
    assert computed.status_code == 200, computed.text
    if legacy_pdf:
        assert sorted(row['owner_cost_total'] for row in computed.json()['owner_results']) == ['182.50', '182.50']
    else:
        assert_joint_cost(computed.json(), w)
    finalized = await run_settlement(api, w, run, "finalize")
    assert finalized.status_code == 200, finalized.text
    frozen = finalized.json()
    if legacy_pdf:
        pdf = await api.get(f"/api/weg-settlements/{run}/pdf")
        assert pdf.status_code == 200
    # The real shares were 75 and 25: correct both after the settlement was finalized.
    assert (await correct(api, seller, mea_share="75")).status_code == 201
    assert (await correct(api, buyer, mea_share="25")).status_code == 201
    assert (await api.get(f"/api/weg-settlements/{run}")).json() == frozen
    if legacy_pdf:
        assert (await api.get(f"/api/weg-settlements/{run}/pdf")).content == pdf.content
    # A second statement of the period is refused (#1067); the correction of the finalized one is the next computation.
    corrected = await api.post(f"/api/settlements/{run}/correction")
    assert corrected.status_code == 201, corrected.text
    second = corrected.json()["id"]
    statement = await run_settlement(api, w, second)
    assert statement.status_code == 200, statement.text
    if legacy_pdf:
        costs = {row['owner_profile_id']: row['owner_cost_total'] for row in statement.json()['owner_results']}
        assert costs == {w['seller']: '273.75', w['buyer']: '91.25'}
    else:
        assert_joint_cost(statement.json(), w)


@pytest.mark.engine_m4_20
async def test_a_corrected_start_date_closes_the_ownership_gap_of_the_settlement(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    seed_financial_inputs(w)
    await create_owner(api, w, valid_to="2026-06-30")
    buyer = await create_owner(api, w, "buyer", valid_from="2026-09-01")  # the real start was 1 July
    plan = await finalize_plan(api, w)
    run = await new_settlement(api, w, plan)
    refused = await run_settlement(api, w, run)
    assert refused.status_code == 422, refused.text
    assert (await correct(api, buyer, valid_from="2026-07-01")).status_code == 201
    statement = await run_settlement(api, w, run)
    assert statement.status_code == 200, statement.text
    # The buyer owns the unit on 31.12.: the whole cost of 365.00 is his, the seller's days no longer split it (#899;
    # was 181.00 / 184.00 by the days of each).
    assert statement_block(statement.json(), w["seller"])["owner_cost_total"] == "0.00"
    assert statement_block(statement.json(), w["buyer"])["owner_cost_total"] == "365.00"


async def draft_plan_advances(api, w, year):
    response = await api.post("/api/economic-plans", json={
        "property_id": w["property"], "plan_year": year,
        "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})
    assert response.status_code == 201, response.text
    plan = response.json()["id"]
    values = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
               "planned_amount": "4800.00", "cost_group": "NICHT_UMLAGEFAEHIG"}],
              "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plan, values)
    response = await api.post(f"/api/economic-plans/{plan}/compute", json=values)
    assert response.status_code == 200, response.text
    return {line["owner_profile_id"]: Decimal(line["planned_amount"])
            for line in response.json()["lines"] if line["line_type"] == "OWNER_ADVANCE"}


async def test_a_corrected_share_applies_to_the_next_plan_and_not_to_a_finalized_one(
    client_a_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    seller = await create_owner(api, w, mea_share="60")
    buyer = await create_owner(api, w, "buyer", mea_share="40")
    plan = await finalize_plan(api, w, planned_amount="4800.00")
    frozen = (await api.get(f"/api/economic-plans/{plan}")).json()
    advances = {line["owner_profile_id"]: Decimal(line["planned_amount"])
                for line in frozen["lines"] if line["line_type"] == "OWNER_ADVANCE"}
    assert advances == {w["seller"]: Decimal("2880.00"), w["buyer"]: Decimal("1920.00")}
    # The real shares were 50 and 50.
    assert (await correct(api, seller, mea_share="50")).status_code == 201
    assert (await correct(api, buyer, mea_share="50")).status_code == 201
    assert (await api.get(f"/api/economic-plans/{plan}")).json() == frozen
    assert await draft_plan_advances(api, w, 2027) == {w["seller"]: Decimal("2400.00"), w["buyer"]: Decimal("2400.00")}


PLAN_VALUES = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
                                  "planned_amount": "4800.00", "cost_group": "NICHT_UMLAGEFAEHIG"}],
               "reserve_contribution_total": "0.00"}


async def draft_plan(api, w):
    response = await api.post("/api/economic-plans", json={
        "property_id": w["property"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def plan_action(api, plan, action):
    await attest_fixture(api, "economic_plan", plan, PLAN_VALUES)
    return await api.post(f"/api/economic-plans/{plan}/{action}", json=PLAN_VALUES)


def owner_advances(page):
    return {line["owner_profile_id"]: Decimal(line["planned_amount"])
            for line in page["lines"] if line["line_type"] == "OWNER_ADVANCE"}


@pytest.mark.parametrize("action", ["compute", "finalize"])
@pytest.mark.parametrize("change,is_refusal", [
    ({"mea_share": "30"}, lambda detail: detail["code"] == "weg_co_owner_shares_mismatch"),  # 50 + 30 is neither 1 nor 100
    ({"mea_share": None}, lambda detail: detail.startswith("Plan-Berechnung nicht möglich")),  # another reason
], ids=["shares-do-not-add-up", "share-missing"])
async def test_a_refused_calculation_leaves_no_result_of_the_earlier_one(
    client_a_admin, ownership_world, action, change, is_refusal,
):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, mea_share="50")
    buyer = await create_owner(api, w, "buyer", mea_share="50")
    plan = await draft_plan(api, w)
    computed = await plan_action(api, plan, "compute")
    assert computed.status_code == 200, computed.text
    assert owner_advances(computed.json()) == {w["seller"]: Decimal("2400.00"), w["buyer"]: Decimal("2400.00")}
    assert computed.json()["addressees"]
    buyer = (await correct(api, buyer, **change)).json()
    refused = await plan_action(api, plan, action)
    assert refused.status_code == 422, refused.text
    assert is_refusal(refused.json()["detail"]), refused.text
    for _reload in range(2):
        page = (await api.get(f"/api/economic-plans/{plan}")).json()
        assert (page["status"], page["lines"], page["addressees"]) == ("draft", [], [])
        # The clerk's inputs stay editable; only the result of the earlier calculation is gone.
        assert Decimal(page["draft_inputs"]["planned_costs"][0]["planned_amount"]) == Decimal("4800.00")
    assert (await correct(api, buyer, mea_share="50")).status_code == 201
    again = await plan_action(api, plan, "compute")
    assert again.status_code == 200, again.text
    assert owner_advances(again.json()) == {w["seller"]: Decimal("2400.00"), w["buyer"]: Decimal("2400.00")}


async def test_a_finalized_plan_keeps_its_lines_whatever_happens_to_the_shares(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, mea_share="50")
    buyer = await create_owner(api, w, "buyer", mea_share="50")
    plan = await finalize_plan(api, w, planned_amount="4800.00")
    frozen = (await api.get(f"/api/economic-plans/{plan}")).json()
    assert owner_advances(frozen) == {w["seller"]: Decimal("2400.00"), w["buyer"]: Decimal("2400.00")}
    assert (await correct(api, buyer, mea_share="30")).status_code == 201
    for action in ("compute", "finalize"):
        refused = await api.post(f"/api/economic-plans/{plan}/{action}", json=PLAN_VALUES)
        assert refused.status_code == 409, refused.text
    assert (await api.get(f"/api/economic-plans/{plan}")).json() == frozen


async def test_hausgeld_soll_follows_the_corrected_start_date(client_a_admin, ownership_world):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, valid_to="2026-06-30")
    buyer = await create_owner(api, w, "buyer", valid_from="2026-09-01")  # the real start was 1 July
    plan = await finalize_plan(api, w, planned_amount="4800.00")
    period = {"period_start": "2026-01-01", "period_end": "2026-12-31", "economic_plan_id": plan}
    await pay_without_unit(api, w, "seller")
    gap = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    assert gap.status_code == 422, gap.text
    assert gap.json()["detail"]["code"] == "hausgeld_ownership_invalid"
    assert (await correct(api, buyer, valid_from="2026-07-01")).status_code == 201
    ledger = await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params=period)
    assert ledger.status_code == 200, ledger.text
    assert Decimal(ledger.json()["soll_total"]) == Decimal("4800.00")
    assert [r["period_month"] for r in ledger.json()["open_items"]] == list(range(1, 13))
    assert [(o["owner_profile_id"], o["valid_from"], o["valid_to"]) for o in ledger.json()["owners"]] == [
        (w["seller"], "2026-01-01", "2026-06-30"), (w["buyer"], "2026-07-01", None)]


# SQL functions that decide on the dates of an ownership row skip corrected rows (migration 0190); the
# others follow only the relation, the evidence or the retention of a row, which must also resolve a
# corrected row that a levy allocation or a snapshot points to. A new function that reads the table
# has to be put in one of the two sets, which is the review of that choice.
# guard_settlement_run_recipient (migration 0218) takes the owners of a unit on the day of a resolution from uncorrected rows.
# guard_special_levy and validate_special_levy_total (migrations 0191, 0219) accept a corrected row only for the rows
# of a levy's creation or import whose correction came at or after the levy, which point at the row the levy was
# calculated from, and refuse it for a moved allocation. report_scope_source_access (migration 0193) names the properties an owner holds units of now; a levy
# whose share a corrected row still carries is found through the owner's allocation.
# dunning_notice_owner_ids (migration 0230) takes the owners of a unit on the due days of a draft's items from uncorrected rows
# (an issued notice reads its frozen ids); validate_dunning_context_before0230 is the kept copy of the guard before 0230.
SKIPS_CORRECTED_ROWS = {"dunning_notice_owner_ids", "guard_settlement_run_recipient", "guard_special_levy",
                        "payment_computation_context_valid", "report_scope_source_access", "reserve_contribution_headroom",
                        "validate_dunning_context", "validate_dunning_context_before0230", "validate_sev_owner",
                        "validate_special_levy_total"}
FOLLOWS_THE_ROW_ITSELF = {
    "access_coverage_actor_access", "access_coverage_manifest_pre_intake", "access_coverage_manifest_v1",
    "access_item_disposition_pre_intake", "apply_person_privacy", "dunning_legacy_subject_clear",
    "financial_computation_source_digest", "history_source_before_contacts_at_mode",
    "organization_retention_plan", "organization_retention_plan_before0160", "organization_retention_plan_before0162",
    "privacy_sources_before_contacts", "property_audit_before_contact_setup",
    "property_financial_contact_access_at_mode", "property_history_graph_valid", "special_levy_sources",
    "special_levy_unit_allocations",
}


async def test_every_sql_function_reading_ownership_rows_is_classified_for_corrected_rows():
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""SELECT p.proname, p.prosrc ILIKE '%corrected_at%' FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='public' AND p.prosrc ILIKE '%ownership_history%'""")
        rows = cur.fetchall()
    assert {name for name, skips in rows if skips} == SKIPS_CORRECTED_ROWS
    assert {name for name, skips in rows if not skips} == FOLLOWS_THE_ROW_ITSELF


async def finalize_correction_plan(api, plan, planned_amount="4800.00"):
    """The plan correction run of the UI's „Korrektur erstellen“, then computed and finalized anew."""
    response = await api.post(f"/api/economic-plans/{plan}/correction")
    assert response.status_code == 201, response.text
    renewed = response.json()["id"]
    values = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
               "planned_amount": planned_amount, "cost_group": "NICHT_UMLAGEFAEHIG"}],
              "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", renewed, values)
    response = await api.post(f"/api/economic-plans/{renewed}/finalize", json=values)
    assert response.status_code == 200, response.text
    return renewed


async def test_a_start_corrected_under_a_finalized_plan_names_the_unit_and_the_plan_correction(
    client_a_admin, ownership_world,
):
    w, api = ownership_world, client_a_admin
    await create_owner(api, w, mea_share="60")
    carla = await create_owner(api, w, "buyer", mea_share="40", valid_from="2026-03-01")  # the real start was 1 January
    plan = await finalize_plan(api, w, planned_amount="4800.00")  # frozen: only the seller owns at the plan start
    period = {"period_start": "2026-01-01", "period_end": "2026-12-31"}

    await pay_without_unit(api, w, "seller")  # the unit account refuses only a payment its owner walk must weigh

    async def ledger(owner, economic_plan):
        return await api.get(f"/api/payments/mietkonto/unit/{w['unit']}", params={**period, "economic_plan_id": economic_plan})

    def assert_names_the_way_out(response):
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail["unit_number"]) == ("hausgeld_ownership_invalid", "1")
        assert "Einheit 1" in detail["message"] and "Wirtschaftsplan 2026" in detail["message"]
        assert "„Korrektur erstellen“" in detail["message"]

    assert_names_the_way_out(await ledger("seller", plan))
    assert (await correct(api, carla, valid_from="2026-01-01")).status_code == 201
    assert_names_the_way_out(await ledger("seller", plan))  # the frozen plan lines still miss Carla
    assert_names_the_way_out(await ledger("buyer", plan))
    hausgeld = await api.get(f"/api/economic-plans/{plan}/hausgeld-booking")
    assert hausgeld.status_code == 422 and hausgeld.json()["detail"]["code"] == "hausgeld_ownership_invalid", hausgeld.text
    renewed = await finalize_correction_plan(api, plan)
    # By hand: 4.800,00 split 60 : 40 gives 2.880,00 and 1.920,00 a year, 240,00 and 160,00 a month: the unit owes 400,00 a month.
    answer = await ledger("seller", renewed)
    assert answer.status_code == 200, answer.text
    assert Decimal(answer.json()["soll_total"]) == Decimal("4800.00")
    assert [(r["period_month"], Decimal(r["soll"])) for r in answer.json()["open_items"]] == [
        (month, Decimal("400.00")) for month in range(1, 13)]


async def test_after_a_co_owners_half_passes_on_the_first_of_july_the_month_is_offered_to_the_remaining_owner(
    client_a_admin, ownership_world,
):
    """Bernd (`seller`) and Carla (`buyer`) own the unit 50 : 50 and its plan 4.800,00 EUR a year: 400,00 EUR a month, 200,00 EUR each.

    On 01.07.2026 Bernd's half passes to Carla (his row ends on 30.06., hers goes on). The unit still owes 400,00 EUR in
    every month, once: January to June are owed by Bernd and Carla together, July to December by Carla alone (#1126).
    July is offered to Carla, not to Bernd: he is refused with the sentence, she books it naming the unit."""
    w, api = ownership_world, client_a_admin
    bernd = await create_owner(api, w, mea_share="50")
    await create_owner(api, w, "buyer", mea_share="50")
    plan = await finalize_plan(api, w, planned_amount="4800.00")
    seed_financial_inputs(w)
    await end_owner(api, bernd)

    path = f"/api/economic-plans/{plan}/hausgeld-booking"
    offer = (await api.get(path)).json()
    assert [(row["unit_id"], row["period_month"], row["amount"]) for row in offer] == [
        (w["unit"], month, "400.00") for month in range(1, 13)]
    both = sorted([w["seller"], w["buyer"]])
    assert [sorted(row["debtor_ids"]) for row in offer] == [both] * 6 + [[w["buyer"]]] * 6

    def july(payer):
        return {"bank_account_id": w["bank"], "rows": [{"unit_id": w["unit"], "owner_profile_id": w[payer], "period_year": 2026,
                "period_month": 7, "amount": "400.00", "value_date": "2026-07-01"}]}

    refused = await api.post(path, json=july("seller"))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {"code": "hausgeld_payer_not_debtor",
                                        "message": "seller T26 synthetic schuldet das Hausgeld der Einheit 1 für Juli 2026 nicht."}
    booked = await api.post(path, json=july("buyer"))
    assert booked.status_code == 201, booked.text
    assert [(p["owner_profile_id"], p["unit_id"], p["amount"]) for p in booked.json()] == [(w["buyer"], w["unit"], "400.00")]
    offer = (await api.get(path)).json()
    assert [row["period_month"] for row in offer if row["booked"]] == [7]
