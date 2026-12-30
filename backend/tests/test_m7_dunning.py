"""M7 tests -- dunning notice lifecycle, immutability, RLS, escalation,
overdue detection, fee calculation, PDF smoke, and the golden test.

Uses the same fixtures as M0-M6 (seed_data, app_rw_session, migrator_session,
client_a_admin/clerk/readonly, client_b_admin). The M6 seed (m6_seed) is
reused since dunning builds on the same tenant/owner/lease/payment setup.

The pure engine tests (overdue detection, escalation, fee) run without DB.
The integration tests prove the DB invariants (immutability, RLS, CHECK)
and the full create -> issue -> PDF path.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone as _tz
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text


SYNC_URL = os.environ.get(
    "HV_DATABASE_URL_SYNC",
    "postgresql://app_migrator:migrator_secret@localhost:5433/hausverwaltung",
)


# ===========================================================================
# Seed: reuse m6_seed but add payments that create arrears for dunning tests.
# ===========================================================================
@pytest.fixture(scope="session")
def m7_seed(seed_data):
    """Set up properties, accounts, persons, leases, and partial payments
    to create overdue open items for the M7 dunning tests."""
    import psycopg2

    org_a = str(seed_data["org_a_id"])
    org_b = str(seed_data["org_b_id"])
    ids = {
        "prop_m7": uuid.uuid4(),
        "acct_m7": uuid.uuid4(),
        "unit_m7": uuid.uuid4(),
        "person_m7": uuid.uuid4(),
        "tenant_m7": uuid.uuid4(),
        "lease_m7": uuid.uuid4(),
        # Owner for owner-dunning test
        "person_o_m7": uuid.uuid4(),
        "owner_m7": uuid.uuid4(),
        # org_b for cross-tenant
        "prop_b_m7": uuid.uuid4(),
        "acct_b_m7": uuid.uuid4(),
    }

    conn = psycopg2.connect(SYNC_URL)
    conn.autocommit = False
    try:
        cur = conn.cursor()

        # Property + account
        cur.execute(
            "INSERT INTO property (id, organization_id, name, management_type) VALUES (%s,%s,%s,%s)",
            (str(ids["prop_m7"]), org_a, "Mahnhaus", "MIET"),
        )
        cur.execute(
            "INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (str(ids["acct_m7"]), org_a, str(ids["prop_m7"]), "LAUFEND", "Konto M7",
             "DE02200505501015871393"),
        )

        # Unit
        cur.execute(
            "INSERT INTO unit (id, organization_id, property_id, number, usage_type, area, heated_area, mea) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["unit_m7"]), org_a, str(ids["prop_m7"]), "M7-1", "WOHNUNG", 80, 80, 500),
        )

        # Tenant person + profile
        cur.execute(
            "INSERT INTO person (id, organization_id, first_name, last_name, street, zip_code, city) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["person_m7"]), org_a, "Max", "Mahner", "Schuldenstr. 1", "12345", "Mahnstadt"),
        )
        cur.execute(
            "INSERT INTO tenant_profile (id, organization_id, person_id) VALUES (%s,%s,%s)",
            (str(ids["tenant_m7"]), org_a, str(ids["person_m7"])),
        )

        # Lease: base_rent 500, NK advance 100. Full year 2025, open-ended.
        cur.execute(
            "INSERT INTO lease_agreement (id, organization_id, unit_id, tenant_profile_id, "
            "valid_from, valid_to, base_rent, advance_payment) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (str(ids["lease_m7"]), org_a, str(ids["unit_m7"]), str(ids["tenant_m7"]),
             date(2025, 1, 1), None, Decimal("500.00"), Decimal("100.00")),
        )

        # Payments: pay only Jan, Feb fully (600 each = 500 rent + 100 NK).
        # March to June NOT paid -> 4 months with 600 arrears each.
        for month_i in [1, 2]:
            for ptype, amt in [("KALTMIETE", "500.00"), ("NK_VORAUSZAHLUNG", "100.00")]:
                pid = uuid.uuid4()
                cur.execute(
                    "INSERT INTO payment (id, organization_id, bank_account_id, property_id, "
                    "direction, amount, value_date, payment_type, tenant_profile_id, "
                    "lease_agreement_id, period_year, period_month, status, booked_at, booked_by) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (str(pid), org_a, str(ids["acct_m7"]), str(ids["prop_m7"]),
                     "IN", amt, date(2025, month_i, 5), ptype, str(ids["tenant_m7"]),
                     str(ids["lease_m7"]), 2025, month_i, "booked",
                     datetime(2025, month_i, 5, 10, 0, tzinfo=_tz.utc),
                     str(seed_data["user_a_admin_id"])),
                )

        # Owner person + profile (for owner dunning test)
        cur.execute(
            "INSERT INTO person (id, organization_id, first_name, last_name) VALUES (%s,%s,%s,%s)",
            (str(ids["person_o_m7"]), org_a, "Olaf", "Ownerzeiger"),
        )
        cur.execute(
            "INSERT INTO owner_profile (id, organization_id, person_id) VALUES (%s,%s,%s)",
            (str(ids["owner_m7"]), org_a, str(ids["person_o_m7"])),
        )

        # org_b for isolation test
        cur.execute(
            "INSERT INTO property (id, organization_id, name, management_type) VALUES (%s,%s,%s,%s)",
            (str(ids["prop_b_m7"]), org_b, "Betahaus M7", "WEG"),
        )
        cur.execute(
            "INSERT INTO bank_account (id, organization_id, property_id, account_type, label) "
            "VALUES (%s,%s,%s,%s,%s)",
            (str(ids["acct_b_m7"]), org_b, str(ids["prop_b_m7"]), "LAUFEND", "Konto B M7"),
        )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {**seed_data, **ids}


async def _set_org(session, org_id):
    await session.execute(
        text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(org_id)}
    )


_ISSUE_DATE = date(2025, 7, 1)
_DUE_DATE = date(2025, 7, 15)
_ISSUED_AT = datetime(2025, 7, 1, 10, 0, 0, tzinfo=_tz.utc)


def _insert_dunning_sql() -> str:
    return """
        INSERT INTO dunning_notice (
            id, organization_id, tenant_profile_id, owner_profile_id,
            level, issue_date, due_date,
            principal_amount, fee_amount, total_amount,
            included_items, status, issued_at, issued_by
        ) VALUES (
            :id, :org, :tenant, :owner,
            :level, :issue_date, :due_date,
            :principal, :fee, :total,
            CAST(:items AS jsonb), :status, :issued_at, :issued_by
        )
    """


# ===========================================================================
# T53 batch dunning
# ===========================================================================
@pytest_asyncio.fixture
async def isolated_batch_seed(rent_world, seed_data):
    # An organization-wide preview must not enumerate other modules' retained
    # scoped portfolios. Reuse the exact original EUR 2,400 seed in its own org.
    seed = {**seed_data, "org_a_id": rent_world["org"],
            "user_a_admin_id": rent_world["admin"],
            "org_b_id": rent_world["foreign_org"]}
    rows = m7_seed.__wrapped__(seed)
    async with api_client(rent_world) as client:
        yield client, rows


def batch_request(**changes):
    return {
        "period_start": "2025-01-01", "period_end": "2025-06-30",
        "reference_date": "2025-07-01", "threshold": "2399.99",
        "grace_days": 0, **changes,
    }


async def batch_preview(client, body=None):
    response = await client.post("/api/dunning/batch/preview", json=body or batch_request())
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_batch_preview_exact_threshold_and_no_writes(isolated_batch_seed):
    client_a_admin, m7_seed = isolated_batch_seed
    before = (await client_a_admin.get("/api/dunning")).json()
    result = await batch_preview(client_a_admin)
    row = next(r for r in result["candidates"] if r["lease_agreement_id"] == str(m7_seed["lease_m7"]))
    assert Decimal(row["principal_amount"]) == Decimal("2400.00")
    assert row["tenant_profile_id"] == str(m7_seed["tenant_m7"])
    assert len(result["source_digest"]) == 64
    equal = await batch_preview(client_a_admin, batch_request(threshold="2400.00"))
    assert str(m7_seed["lease_m7"]) not in [r["lease_agreement_id"] for r in equal["candidates"]]
    assert (await client_a_admin.get("/api/dunning")).json() == before


@pytest.mark.asyncio
async def test_batch_selected_draft_and_same_request_replay(isolated_batch_seed):
    client_a_admin, m7_seed = isolated_batch_seed
    body = batch_request()
    preview = await batch_preview(client_a_admin, body)
    request = {**body, "expected_source_digest": preview["source_digest"],
               "request_id": str(uuid.uuid4()), "lease_agreement_ids": [str(m7_seed["lease_m7"])]}
    before = {r["id"] for r in (await client_a_admin.get("/api/dunning")).json()}
    response = await client_a_admin.post("/api/dunning/batch", json=request)
    assert response.status_code == 201, response.text
    rows = response.json()
    assert len(rows) == 1 and rows[0]["status"] == "draft"
    assert Decimal(rows[0]["principal_amount"]) == Decimal("2400.00")
    assert rows[0]["issued_at"] is None and rows[0]["interest_amount"] in ("0.00", "0")
    replay = await client_a_admin.post("/api/dunning/batch", json=request)
    assert replay.status_code == 201, replay.text
    assert replay.json() == rows
    after = {r["id"] for r in (await client_a_admin.get("/api/dunning")).json()}
    assert after - before == {rows[0]["id"]}
    changed = await client_a_admin.post("/api/dunning/batch", json={**request, "threshold": "0.00"})
    assert changed.status_code == 409


@pytest.mark.asyncio
async def test_batch_stale_and_unknown_selection_are_atomic(isolated_batch_seed):
    client_a_admin, m7_seed = isolated_batch_seed
    preview = await batch_preview(client_a_admin)
    before = (await client_a_admin.get("/api/dunning")).json()
    body = {**batch_request(), "expected_source_digest": "0" * 64,
            "request_id": str(uuid.uuid4()), "lease_agreement_ids": [str(m7_seed["lease_m7"])]}
    response = await client_a_admin.post("/api/dunning/batch", json=body)
    assert response.status_code == 409, response.text
    body["expected_source_digest"] = preview["source_digest"]
    body["lease_agreement_ids"].append(str(uuid.uuid4()))
    response = await client_a_admin.post("/api/dunning/batch", json=body)
    assert response.status_code in (404, 422), response.text
    assert (await client_a_admin.get("/api/dunning")).json() == before


@pytest.mark.asyncio
async def test_batch_policy_change_requires_refresh_and_same_policy_is_saved(isolated_batch_seed):
    client, seed = isolated_batch_seed
    body = batch_request()
    old = await batch_preview(client, body)
    path = "/api/dunning/settings"
    settings = _mutable_settings((await client.get(path)).json())
    answer = await client.put(path, json={**settings, "fee_level_1": "3.00", "default_interest_enabled": True})
    assert answer.status_code == 200, answer.text

    request = selected_batch(body, old, [seed["lease_m7"]])
    before = (await client.get("/api/dunning")).json()
    stale = await client.post("/api/dunning/batch", json=request)
    assert stale.status_code == 409, stale.text
    assert (await client.get("/api/dunning")).json() == before

    preview = await batch_preview(client, body)
    candidate = next(row for row in preview["candidates"] if row["lease_agreement_id"] == str(seed["lease_m7"]))
    assert candidate["fee_amount"] == "3.00"
    assert Decimal(candidate["interest_amount"]) > 0
    created = await client.post("/api/dunning/batch", json={**request, "expected_source_digest": preview["source_digest"]})
    assert created.status_code == 201, created.text
    assert {key: created.json()[0][key] for key in ("fee_amount", "interest_amount", "total_amount")} == {
        key: candidate[key] for key in ("fee_amount", "interest_amount", "total_amount")
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("threshold", ["-1.00", "NaN", "Infinity", "1.001"])
async def test_batch_invalid_threshold(client_a_admin, m7_seed, threshold):
    response = await client_a_admin.post("/api/dunning/batch/preview", json=batch_request(threshold=threshold))
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_batch_readonly_cannot_prepare(client_a_readonly, m7_seed):
    response = await client_a_readonly.post("/api/dunning/batch/preview", json=batch_request())
    assert response.status_code == 403, response.text
    response = await client_a_readonly.post("/api/dunning/batch", json={**batch_request(),
        "expected_source_digest": "0" * 64, "request_id": str(uuid.uuid4()),
        "lease_agreement_ids": [str(m7_seed["lease_m7"])]})
    assert response.status_code == 403, response.text


# Fresh organizations isolate concurrency and history from session-shared M7 data.
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client, post_change  # noqa: E402,F401


def fresh_batch_request(**changes):
    return batch_request(period_start="2026-01-01", period_end="2026-01-31",
                         reference_date="2026-02-15", threshold="100.00", **changes)


def selected_batch(body, preview, leases, request_id=None):
    return {**body, "expected_source_digest": preview["source_digest"],
            "lease_agreement_ids": [str(value) for value in leases],
            "request_id": str(request_id or uuid.uuid4())}


@pytest.mark.asyncio
async def test_batch_real_history_invalidates_preview_and_single_draft_agrees(rent_world):
    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        old = await batch_preview(api, body)
        await post_change(api, w, valid_from="2026-01-16", base_rent="760.00")
        response = await api.post("/api/dunning/batch", json=selected_batch(body, old, [w["lease"]]))
        assert response.status_code == 409, response.text
        assert (await api.get("/api/dunning")).json() == []
        current = await batch_preview(api, body)
        row = next(r for r in current["candidates"] if r["lease_agreement_id"] == str(w["lease"]))
        assert Decimal(row["principal_amount"]) == Decimal("880.97")
        single = await api.post("/api/dunning/tenant", json={
            "tenant_profile_id": str(w["tenant"]), "lease_agreement_id": str(w["lease"]),
            "period_start": body["period_start"], "period_end": body["period_end"],
            "reference_date": body["reference_date"]})
        assert single.status_code == 201, single.text
        assert Decimal(single.json()["principal_amount"]) == Decimal("880.97")


@pytest.mark.asyncio
async def test_batch_parallel_replay_and_replay_after_changed_rent(rent_world):
    import asyncio
    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        preview = await batch_preview(api, body)
        request = selected_batch(body, preview, [w["lease"], w["hidden_lease"]])
    async with api_client(w) as first, api_client(w) as second:
        a, b = await asyncio.gather(first.post("/api/dunning/batch", json=request),
                                    second.post("/api/dunning/batch", json=request))
        assert a.status_code == b.status_code == 201, (a.text, b.text)
        assert a.json() == b.json()
        assert len(a.json()) == 2
        assert [Decimal(row["principal_amount"]) for row in a.json()] == [Decimal("850.00")] * 2
        originals = a.json()
        await post_change(first, w, valid_from="2026-01-16", base_rent="760.00")
        replay = await second.post("/api/dunning/batch", json=request)
        assert replay.status_code == 201, replay.text
        assert replay.json() == originals
        assert {row["id"] for row in (await second.get("/api/dunning")).json()} == {row["id"] for row in originals}


@pytest.mark.asyncio
async def test_batch_second_draft_failure_rolls_back_every_result(rent_world, monkeypatch):
    from fastapi import HTTPException
    from app.repositories.dunning_notice_repo import DunningNoticeRepository
    original = DunningNoticeRepository.create
    calls = 0

    async def fail_second(repo, notice):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise HTTPException(422, "Im Test abgelehnt.")
        return await original(repo, notice)

    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        preview = await batch_preview(api, body)
        request = selected_batch(body, preview, [w["lease"], w["hidden_lease"]])
        monkeypatch.setattr(DunningNoticeRepository, "create", fail_second)
        response = await api.post("/api/dunning/batch", json=request)
        assert response.status_code == 422, response.text
        assert calls == 2
        assert (await api.get("/api/dunning")).json() == []
        monkeypatch.setattr(DunningNoticeRepository, "create", original)
        retry = await api.post("/api/dunning/batch", json=request)
        assert retry.status_code == 201, retry.text
        assert len(retry.json()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", [[], ["duplicate", "duplicate"]])
async def test_batch_empty_or_duplicate_selection_rejected(rent_world, selection):
    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        preview = await batch_preview(api, body)
        ids = [] if not selection else [w["lease"], w["lease"]]
        response = await api.post("/api/dunning/batch", json=selected_batch(body, preview, ids))
        assert response.status_code == 422, response.text
        assert (await api.get("/api/dunning")).json() == []


@pytest.mark.asyncio
async def test_batch_foreign_selection_cannot_create_partial_result(rent_world):
    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        preview = await batch_preview(api, body)
        response = await api.post("/api/dunning/batch", json=selected_batch(body, preview, [w["lease"], w["foreign_lease"]]))
        assert response.status_code in (404, 422), response.text
        assert (await api.get("/api/dunning")).json() == []


from tests.test_financial_scope_boundary import worker_tenant, scope_seed as scope_seed  # noqa: E402,F401


@pytest.mark.asyncio
async def test_batch_scope_members_and_revoked_replay_fail_closed(migrator_session, scope_seed):
    from sqlalchemy import text
    from tests.test_scoped_account_statements import statement_fixture, client, mutate
    from tests.test_scoped_dunning import grant
    ids = await statement_fixture(migrator_session, scope_seed, "lease")
    await grant(ids, ["read", "prepare"])
    body = batch_request(period_end="2025-12-31", reference_date="2026-01-15",
                         threshold="6000.00", accounting_scope_id=str(ids["scope"]))
    async with client(ids) as api:
        preview = await batch_preview(api, body)
        assert [r["lease_agreement_id"] for r in preview["candidates"]] == [str(ids["lease"])]
        # 12 x (500.00 rent + 100.00 advance) = 7200.00 owed in 2025; 1000.00 were paid for June's rent (100.00 + 900.00
        # into the accounts of two scopes). The 500.00 it did not need settle the oldest due open rent of 2025, January's
        # (#806): 7200.00 - 1000.00 = 6200.00, below the threshold of 6500.00 of the main branch's test, so the threshold
        # is 6000.00 here. (A surplus is set off within its calendar year: the lease's 2024 takes none of it.)
        assert Decimal(preview["candidates"][0]["principal_amount"]) == Decimal("6200.00")
        request = selected_batch(body, preview, [ids["lease"]])
        created = await api.post("/api/dunning/batch", json=request)
        assert created.status_code == 201, created.text
        assert created.json()[0]["accounting_scope_id"] == str(ids["scope"])
    await grant(ids, ["read"])
    async with client(ids) as api:
        replay = await api.post("/api/dunning/batch", json=request)
        assert replay.status_code == 404, replay.text
        assert len((await api.get("/api/dunning")).json()) == 1
    await mutate(text("UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND scope_id=:scope AND user_id=:clerk AND revoked_at IS NULL"), ids)
    async with client(ids) as api:
        assert (await api.post("/api/dunning/batch/preview", json=body)).status_code == 404
        assert (await api.post("/api/dunning/batch", json=request)).status_code == 404


@pytest.mark.asyncio
async def test_batch_waits_for_existing_financial_input_lock(rent_world, rent_db):
    import asyncio
    from sqlalchemy import text
    w = rent_world
    await rent_db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                          {"key": f"financial-inputs:{w['org']}"})
    blocker = await rent_db.scalar(text("SELECT pg_backend_pid()"))
    async with api_client(w) as api:
        task = asyncio.create_task(api.post("/api/dunning/batch/preview", json=fresh_batch_request()))
        waiting = False
        try:
            for _ in range(200):
                waiting = await rent_db.scalar(text("""SELECT EXISTS(SELECT 1 FROM pg_locks l
                    WHERE l.locktype='advisory' AND NOT l.granted
                    AND :blocker=ANY(pg_blocking_pids(l.pid)))"""), {"blocker": blocker})
                if waiting or task.done():
                    break
                await asyncio.sleep(0.01)
        finally:
            await rent_db.rollback()
        response = await asyncio.wait_for(task, timeout=15)
        assert waiting, "Batch dunning must wait for the shared financial-input boundary"
        assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_batch_migration_preserves_data_security_and_issued_original(rent_world):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import DBAPIError
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_letters import create_template, issue_body
    w = rent_world
    body = fresh_batch_request()
    async with api_client(w) as api:
        preview = await batch_preview(api, body)
        request = selected_batch(body, preview, [w["lease"]])
        created = await api.post("/api/dunning/batch", json=request)
        assert created.status_code == 201, created.text
        template = await create_template(api)
        issued = await api.post("/api/letters/issue", json=issue_body(w, template))
        assert issued.status_code == 201, issued.text
        pdf_url = issued.json()[0]["pdf_url"]
        original_pdf = (await api.get(pdf_url)).content
        assert original_pdf.startswith(b"%PDF")
    paths = list((Path(__file__).parents[1] / "migrations/versions").glob("0135_*.py"))
    assert len(paths) == 1
    spec = importlib.util.spec_from_file_location("dunning_batch_migration", paths[0])
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == "0135" and migration.down_revision == "0134"
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()

            def snapshot():
                tables = connection.execute(text("""SELECT c.relname FROM pg_class c
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='public' AND c.relkind IN ('r','p')
                    AND c.relname <> 'dunning_batch'
                    AND NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
                        AND d.objid=c.oid AND d.deptype='e') ORDER BY c.relname""")).scalars().all()
                rows = {name: connection.execute(text(
                    f'SELECT to_jsonb(t)::text FROM "{name}" t ORDER BY to_jsonb(t)::text'
                )).scalars().all() for name in tables}
                security = [connection.execute(text(query)).all() for query in (
                    "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,c.relacl::text,pg_get_userbyid(c.relowner) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname <> 'dunning_batch' ORDER BY c.relname",
                    "SELECT tablename,policyname,permissive,roles::text,cmd,qual,with_check FROM pg_policies WHERE schemaname='public' AND tablename <> 'dunning_batch' ORDER BY tablename,policyname",
                    "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal AND c.relname <> 'dunning_batch' ORDER BY pg_get_triggerdef(t.oid)",
                    "SELECT pg_get_functiondef(p.oid),p.proacl::text,pg_get_userbyid(p.proowner) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prokind='f' AND p.proname <> 'protect_dunning_batch' ORDER BY p.proname,p.oid",
                )]
                return rows, security

            try:
                before = snapshot()
                assert before[0]["lease_agreement"] and before[0]["letter_document"] and before[0]["dunning_notice"]
                with Operations.context(MigrationContext.configure(connection)):
                    with pytest.raises(DBAPIError):
                        with connection.begin_nested():
                            migration.downgrade()
                    assert snapshot() == before
                    connection.execute(text("TRUNCATE dunning_batch"))
                    migration.downgrade()
                    assert connection.scalar(text("SELECT to_regclass('public.dunning_batch')")) is None
                    assert snapshot() == before
                    migration.upgrade()
                    assert snapshot() == before
                    assert connection.scalar(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='dunning_batch'::regclass"))
                    assert connection.scalar(text("SELECT count(*) FROM pg_policies WHERE tablename='dunning_batch'")) >= 2
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
    async with api_client(w) as api:
        replay = await api.post("/api/dunning/batch", json=request)
        assert replay.status_code == 201 and replay.json() == created.json()
        assert (await api.get(pdf_url)).content == original_pdf


@pytest.mark.asyncio
async def test_batch_receipt_is_actor_scoped_and_immutable(rent_world):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from app.core.db import get_tenant_session
    w = rent_world
    async with api_client(w) as api:
        body = fresh_batch_request()
        preview = await batch_preview(api, body)
        created = await api.post("/api/dunning/batch", json=selected_batch(body, preview, [w["lease"]]))
        assert created.status_code == 201, created.text
    async with get_tenant_session(w["org"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["admin"])})
        assert await db.scalar(text("SELECT count(*) FROM dunning_batch")) == 1
        for statement in ("UPDATE dunning_batch SET request_digest=request_digest", "DELETE FROM dunning_batch"):
            with pytest.raises(DBAPIError):
                async with db.begin_nested():
                    await db.execute(text(statement))
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["clerk"])})
        assert await db.scalar(text("SELECT count(*) FROM dunning_batch")) == 0


@pytest.mark.asyncio
async def test_batch_escalation_change_invalidates_basis_and_preserves_issued_notice(rent_world, rent_db):
    w = rent_world
    # Issuance freezes the payment destination: one eligible account.
    await _set_org(rent_db, w["org"])
    await rent_db.execute(
        text("INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
             "VALUES (:id, :org, :property, 'LAUFEND', 'T23 Mietkonto', 'DE22302501010002042407')"),
        {"id": uuid.uuid4(), "org": w["org"], "property": w["property"]},
    )
    await rent_db.commit()
    body = fresh_batch_request()
    async with api_client(w) as api:
        old = await batch_preview(api, body)
        created = await api.post("/api/dunning/tenant", json={
            "tenant_profile_id": str(w["tenant"]), "lease_agreement_id": str(w["lease"]),
            "period_start": body["period_start"], "period_end": body["period_end"],
            "reference_date": body["reference_date"]})
        assert created.status_code == 201, created.text
        issued = await api.post(f"/api/dunning/{created.json()['id']}/issue")
        assert issued.status_code == 200, issued.text
        original = issued.json()
        original_pdf = await api.get(f"/api/dunning/{original['id']}/pdf")
        assert original_pdf.status_code == 200 and original_pdf.content.startswith(b"%PDF")
        response = await api.post("/api/dunning/batch", json=selected_batch(body, old, [w["lease"]]))
        assert response.status_code == 409, response.text
        current = await batch_preview(api, body)
        row = next(row for row in current["candidates"] if row["lease_agreement_id"] == str(w["lease"]))
        assert row["level"] == 2
        assert Decimal(row["principal_amount"]) == Decimal("850.00")
        assert Decimal(row["fee_amount"]) == Decimal("2.50")
        assert Decimal(row["total_amount"]) == Decimal("852.50")
        created = await api.post("/api/dunning/batch", json=selected_batch(body, current, [w["lease"]]))
        assert created.status_code == 201, created.text
        assert (await api.get(f"/api/dunning/{original['id']}")).json() == original
        assert (await api.get(f"/api/dunning/{original['id']}/pdf")).content == original_pdf.content


@pytest.mark.asyncio
async def test_batch_live_role_downgrade_blocks_existing_cookie_and_replay(rent_world, rent_db):
    from sqlalchemy import text
    w = rent_world
    async with api_client(w) as api:
        body = fresh_batch_request()
        preview = await batch_preview(api, body)
        request = selected_batch(body, preview, [w["lease"]])
        created = await api.post("/api/dunning/batch", json=request)
        assert created.status_code == 201, created.text
        await rent_db.execute(text("UPDATE membership SET role='READ_ONLY' WHERE organization_id=:org AND user_id=:admin"), w)
        await rent_db.commit()
        assert (await api.post("/api/dunning/batch/preview", json=body)).status_code == 403
        assert (await api.post("/api/dunning/batch", json=request)).status_code == 403
        assert {row["id"] for row in (await api.get("/api/dunning")).json()} == {row["id"] for row in created.json()}


# ===========================================================================
# Pure engine tests (no DB)
# ===========================================================================
class TestDunningEngine:
    """Test the pure dunning engine functions."""

    def test_find_overdue_items_filters_arrears(self):
        from app.engine.mietkonto import OpenItem
        from app.engine.dunning import find_overdue_items

        items = [
            OpenItem(period_year=2025, period_month=3, payment_type="KALTMIETE",
                     soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
            OpenItem(period_year=2025, period_month=3, payment_type="NK_VORAUSZAHLUNG",
                     soll=Decimal("100.00"), ist=Decimal("0.00"), open_amount=Decimal("100.00")),
            # Balanced -- should NOT be included
            OpenItem(period_year=2025, period_month=1, payment_type="KALTMIETE",
                     soll=Decimal("500.00"), ist=Decimal("500.00"), open_amount=Decimal("0.00")),
            # Credit -- should NOT be included
            OpenItem(period_year=2025, period_month=2, payment_type="KALTMIETE",
                     soll=Decimal("500.00"), ist=Decimal("600.00"), open_amount=Decimal("-100.00")),
        ]

        ref_date = date(2025, 7, 1)
        overdue = find_overdue_items(items, ref_date, grace_days=0)
        assert len(overdue) == 2
        assert all(it.open_amount > 0 for it in overdue)
        assert overdue[0].payment_type == "KALTMIETE"
        assert overdue[1].payment_type == "NK_VORAUSZAHLUNG"

    def test_find_overdue_items_respects_grace_period(self):
        from app.engine.mietkonto import OpenItem
        from app.engine.dunning import find_overdue_items

        items = [
            OpenItem(period_year=2025, period_month=6, payment_type="KALTMIETE",
                     soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
        ]
        # June 2025 due date is June 1; ref_date June 2 with 5 days grace
        # -> deadline June 6, ref June 2 is NOT past deadline.
        overdue = find_overdue_items(items, date(2025, 6, 2), grace_days=5)
        assert len(overdue) == 0

        # But with ref_date July 1 (past June 6) it IS overdue.
        overdue = find_overdue_items(items, date(2025, 7, 1), grace_days=5)
        assert len(overdue) == 1

    def test_escalation_levels(self):
        from app.engine.dunning import next_dunning_level, MAX_LEVEL

        assert next_dunning_level(0) == 1  # no prior notices -> level 1
        assert next_dunning_level(1) == 2  # 1 prior -> level 2
        assert next_dunning_level(2) == 3  # 2 prior -> level 3
        assert next_dunning_level(3) == MAX_LEVEL  # capped at max
        assert next_dunning_level(10) == MAX_LEVEL  # stays capped

    def test_dunning_fee_defaults(self):
        from app.engine.dunning import dunning_fee

        assert dunning_fee(1) == Decimal("0.00")
        assert dunning_fee(2) == Decimal("2.50")
        assert dunning_fee(3) == Decimal("2.50")

    def test_dunning_fee_custom(self):
        from app.engine.dunning import dunning_fee

        custom = {1: Decimal("2.50"), 2: Decimal("7.00"), 3: Decimal("15.00")}
        assert dunning_fee(1, custom) == Decimal("2.50")
        assert dunning_fee(2, custom) == Decimal("7.00")
        assert dunning_fee(3, custom) == Decimal("15.00")

    def test_assemble_dunning_golden(self):
        """Golden test: arrears -> dunning with correct principal + fee + total."""
        from app.engine.dunning import OverdueItem, assemble_dunning

        items = [
            OverdueItem(period_year=2025, period_month=3, payment_type="KALTMIETE",
                        soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
            OverdueItem(period_year=2025, period_month=3, payment_type="NK_VORAUSZAHLUNG",
                        soll=Decimal("100.00"), ist=Decimal("0.00"), open_amount=Decimal("100.00")),
            OverdueItem(period_year=2025, period_month=4, payment_type="KALTMIETE",
                        soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
            OverdueItem(period_year=2025, period_month=4, payment_type="NK_VORAUSZAHLUNG",
                        soll=Decimal("100.00"), ist=Decimal("0.00"), open_amount=Decimal("100.00")),
        ]

        # First dunning (0 prior issued notices) -> level 1, fee 0.00
        result = assemble_dunning(items, existing_notice_count=0,
                                   issue_date=date(2025, 7, 1))
        assert result is not None
        assert result.level == 1
        assert result.principal_amount == Decimal("1200.00")
        assert result.fee_amount == Decimal("0.00")
        assert result.total_amount == Decimal("1200.00")
        assert result.due_date == date(2025, 7, 15)
        assert len(result.overdue_items) == 4
        # Snapshot is serializable
        snapshot = result.items_snapshot()
        assert len(snapshot) == 4
        assert snapshot[0]["open_amount"] == "500.00"

    def test_assemble_dunning_level2_with_fee(self):
        from app.engine.dunning import OverdueItem, assemble_dunning

        items = [
            OverdueItem(period_year=2025, period_month=3, payment_type="KALTMIETE",
                        soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
        ]
        # 1 prior issued -> level 2, fee 2.50
        result = assemble_dunning(items, existing_notice_count=1,
                                   issue_date=date(2025, 7, 15))
        assert result is not None
        assert result.level == 2
        assert result.fee_amount == Decimal("2.50")
        assert result.total_amount == Decimal("502.50")

    def test_assemble_dunning_level3_with_fee(self):
        from app.engine.dunning import OverdueItem, assemble_dunning

        items = [
            OverdueItem(period_year=2025, period_month=3, payment_type="KALTMIETE",
                        soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
        ]
        # 2 prior issued -> level 3, fee 2.50
        result = assemble_dunning(items, existing_notice_count=2,
                                   issue_date=date(2025, 8, 1))
        assert result is not None
        assert result.level == 3
        assert result.fee_amount == Decimal("2.50")
        assert result.total_amount == Decimal("502.50")

    def test_assemble_dunning_no_overdue_returns_none(self):
        from app.engine.dunning import assemble_dunning

        result = assemble_dunning([], existing_notice_count=0,
                                   issue_date=date(2025, 7, 1))
        assert result is None

    def test_assemble_dunning_override_fee(self):
        from app.engine.dunning import OverdueItem, assemble_dunning

        items = [
            OverdueItem(period_year=2025, period_month=3, payment_type="KALTMIETE",
                        soll=Decimal("500.00"), ist=Decimal("0.00"), open_amount=Decimal("500.00")),
        ]
        result = assemble_dunning(items, existing_notice_count=0,
                                   issue_date=date(2025, 7, 1),
                                   override_fee=Decimal("3.00"))
        assert result is not None
        assert result.fee_amount == Decimal("3.00")
        assert result.total_amount == Decimal("503.00")


# ===========================================================================
# DB-level: Immutability trigger (issued dunning_notice is frozen)
# ===========================================================================
class TestDunningImmutability:
    async def _insert_issued(self, session, m7_seed) -> uuid.UUID:
        did = uuid.uuid4()
        import json
        items = json.dumps([{
            "period_year": 2025, "period_month": 3,
            "payment_type": "KALTMIETE",
            "soll": "500.00", "ist": "0.00", "open_amount": "500.00",
        }])
        await session.execute(
            text(_insert_dunning_sql()),
            {
                "id": str(did), "org": str(m7_seed["org_a_id"]),
                "tenant": str(m7_seed["tenant_m7"]), "owner": None,
                "level": 1, "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                "principal": "500.00", "fee": "0.00", "total": "500.00",
                "items": items, "status": "issued",
                "issued_at": _ISSUED_AT, "issued_by": str(m7_seed["user_a_admin_id"]),
            },
        )
        return did

    @pytest.mark.asyncio
    async def test_update_amount_on_issued_rejected(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = await self._insert_issued(session, m7_seed)
        with pytest.raises(Exception, match="Immutability.*principal_amount.*issued"):
            await session.execute(
                text("UPDATE dunning_notice SET principal_amount = '999.00' WHERE id = :id"),
                {"id": str(did)},
            )

    @pytest.mark.asyncio
    async def test_update_level_on_issued_rejected(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = await self._insert_issued(session, m7_seed)
        with pytest.raises(Exception, match="Immutability.*level.*issued"):
            await session.execute(
                text("UPDATE dunning_notice SET level = 2 WHERE id = :id"),
                {"id": str(did)},
            )

    @pytest.mark.asyncio
    async def test_update_status_on_issued_rejected(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = await self._insert_issued(session, m7_seed)
        with pytest.raises(Exception, match="Immutability.*status.*issued"):
            await session.execute(
                text("UPDATE dunning_notice SET status = 'draft' WHERE id = :id"),
                {"id": str(did)},
            )

    @pytest.mark.asyncio
    async def test_delete_issued_forbidden(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = await self._insert_issued(session, m7_seed)
        with pytest.raises(Exception, match="Immutability.*DELETE.*issued"):
            await session.execute(
                text("DELETE FROM dunning_notice WHERE id = :id"), {"id": str(did)}
            )

    @pytest.mark.asyncio
    async def test_delete_draft_allowed(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = uuid.uuid4()
        import json
        items = json.dumps([])
        await session.execute(
            text(_insert_dunning_sql()),
            {
                "id": str(did), "org": str(m7_seed["org_a_id"]),
                "tenant": str(m7_seed["tenant_m7"]), "owner": None,
                "level": 1, "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                "principal": "100.00", "fee": "0.00", "total": "100.00",
                "items": items, "status": "draft",
                "issued_at": None, "issued_by": None,
            },
        )
        await session.execute(
            text("DELETE FROM dunning_notice WHERE id = :id"), {"id": str(did)}
        )
        row = await session.execute(
            text("SELECT id FROM dunning_notice WHERE id = :id"), {"id": str(did)}
        )
        assert row.first() is None

    @pytest.mark.asyncio
    async def test_update_draft_allowed(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = uuid.uuid4()
        import json
        items = json.dumps([])
        await session.execute(
            text(_insert_dunning_sql()),
            {
                "id": str(did), "org": str(m7_seed["org_a_id"]),
                "tenant": str(m7_seed["tenant_m7"]), "owner": None,
                "level": 1, "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                "principal": "100.00", "fee": "0.00", "total": "100.00",
                "items": items, "status": "draft",
                "issued_at": None, "issued_by": None,
            },
        )
        # Should NOT raise
        await session.execute(
            text("UPDATE dunning_notice SET principal_amount = '200.00' WHERE id = :id"),
            {"id": str(did)},
        )
        row = await session.execute(
            text("SELECT principal_amount FROM dunning_notice WHERE id = :id"), {"id": str(did)}
        )
        assert row.scalar_one() == Decimal("200.00")


# ===========================================================================
# RLS: org-isolated, fail-closed
# ===========================================================================
class TestDunningRLS:
    @pytest.mark.asyncio
    async def test_org_b_cannot_see_org_a_dunning(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        did = uuid.uuid4()
        import json
        items = json.dumps([])
        await session.execute(
            text(_insert_dunning_sql()),
            {
                "id": str(did), "org": str(m7_seed["org_a_id"]),
                "tenant": str(m7_seed["tenant_m7"]), "owner": None,
                "level": 1, "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                "principal": "100.00", "fee": "0.00", "total": "100.00",
                "items": items, "status": "draft",
                "issued_at": None, "issued_by": None,
            },
        )
        # Switch to org_b
        await _set_org(session, m7_seed["org_b_id"])
        row = await session.execute(
            text("SELECT id FROM dunning_notice WHERE id = :id"), {"id": str(did)}
        )
        assert row.first() is None

    @pytest.mark.asyncio
    async def test_no_org_context_returns_nothing(self, app_rw_session, m7_seed):
        session = app_rw_session
        await session.execute(text("SELECT set_config('app.current_org_id', '', true)"))
        row = await session.execute(text("SELECT count(*) FROM dunning_notice"))
        assert row.scalar_one() == 0


# ===========================================================================
# CHECK constraints
# ===========================================================================
class TestDunningChecks:
    @pytest.mark.asyncio
    async def test_both_counterparties_rejected(self, app_rw_session, m7_seed):
        """Both tenant and owner set -> CHECK violation."""
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        import json
        with pytest.raises(Exception, match="ck_dunning_notice_one_counterparty|check constraint"):
            await session.execute(
                text(_insert_dunning_sql()),
                {
                    "id": str(uuid.uuid4()), "org": str(m7_seed["org_a_id"]),
                    "tenant": str(m7_seed["tenant_m7"]),
                    "owner": str(m7_seed["owner_m7"]),  # BOTH set
                    "level": 1, "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                    "principal": "100.00", "fee": "0.00", "total": "100.00",
                    "items": json.dumps([]), "status": "draft",
                    "issued_at": None, "issued_by": None,
                },
            )

    @pytest.mark.asyncio
    async def test_level_out_of_range_rejected(self, app_rw_session, m7_seed):
        session = app_rw_session
        await _set_org(session, m7_seed["org_a_id"])
        import json
        with pytest.raises(Exception, match="ck_dunning_notice_level|check constraint"):
            await session.execute(
                text(_insert_dunning_sql()),
                {
                    "id": str(uuid.uuid4()), "org": str(m7_seed["org_a_id"]),
                    "tenant": str(m7_seed["tenant_m7"]), "owner": None,
                    "level": 0,  # out of range
                    "issue_date": _ISSUE_DATE, "due_date": _DUE_DATE,
                    "principal": "100.00", "fee": "0.00", "total": "100.00",
                    "items": json.dumps([]), "status": "draft",
                    "issued_at": None, "issued_by": None,
                },
            )


# ===========================================================================
# API: create / issue / list / delete / PDF + RBAC
# ===========================================================================
class TestDunningAPI:
    @pytest.mark.parametrize('dated', [False, True])
    def test_owner_notice_names_snapshot_due_day_and_preserves_legacy_html(self, dated):
        from hashlib import sha256
        from types import SimpleNamespace
        from app.services.dunning_pdf import build_dunning_html

        monthly = {'period_year': 2026, 'period_month': 7, 'payment_type': 'HAUSGELD_VORSCHUSS',
            'soll': '600.00', 'ist': '0.00', 'open_amount': '600.00'}
        if dated:
            monthly['due_date'] = '2026-07-03'
        notice = SimpleNamespace(level=1, principal_amount=Decimal('650.00'), fee_amount=Decimal('0.00'),
            interest_amount=Decimal('0.00'), interest_snapshot=None, total_amount=Decimal('650.00'),
            issue_date=date(2026, 7, 4), due_date=date(2026, 7, 18), included_items=[monthly,
                {'period_year': 2026, 'period_month': 7, 'payment_type': 'SONDERZAHLUNG',
                 'soll': '50.00', 'ist': '0.00', 'open_amount': '50.00', 'due_date': '2026-07-01'}])
        html = build_dunning_html(notice)
        if dated:
            assert 'Fällig am 03.07.2026' in html
        else:
            # Fingerprint of the pre-date-rendering template, including an old dated levy; spelled with umlauts since #637.
            assert sha256(html.encode()).hexdigest() == '4522f79c7af80f12fb4a4d4a5ea9e92e5f8484ca4236a0483586584bd325d7ab'

    @pytest.mark.no_db
    def test_owner_notice_omits_the_fallback_date_for_a_payment_without_a_period(self):
        """A notice issued before #1187 stored a refund without a year as the year 0 and the first of January of the year it was made
        in as its due date. It is a document: re-rendered it reads as it was issued, the period cell "0" and no date nobody booked,
        byte for byte (the fingerprint is the letter as the renderer of main made it)."""
        from hashlib import sha256
        from types import SimpleNamespace
        from app.engine.dunning import OverdueItem, assemble_dunning
        from app.services.dunning_pdf import build_dunning_html

        issue_date = date(2026, 7, 4)
        overdue = [OverdueItem(period_year=0, period_month=None, payment_type='HAUSGELD_VORSCHUSS', soll=Decimal('0.00'),
            ist=Decimal('-600.00'), open_amount=Decimal('600.00'), due_date=date(2026, 1, 1))]
        draft = assemble_dunning(overdue, 0, issue_date)
        items = draft.items_snapshot()
        assert items == [{'period_year': 0, 'period_month': None, 'payment_type': 'HAUSGELD_VORSCHUSS',
            'soll': '0.00', 'ist': '-600.00', 'open_amount': '600.00', 'due_date': '2026-01-01',
            '_dunning_format': 2}]

        issued = SimpleNamespace(**vars(draft), included_items=items, status='issued')
        html = build_dunning_html(issued)
        assert 'Fällig am 01.01.2026' not in html
        assert '<td>0</td>' in html
        assert sha256(html.encode()).hexdigest() == '2bfdba5e44469749acf965d501095537e938e150bded2a619dc78046f3da7d9a'

    @pytest.mark.no_db
    def test_owner_notice_dates_a_payment_without_a_period_by_its_value_date_and_names_it_in_the_letter(self, monkeypatch):
        from types import SimpleNamespace
        from app.engine.dunning import assemble_dunning, find_overdue_items
        from app.engine.mietkonto import PaymentInput, account_statement
        from app.services import dunning_pdf
        from app.services.dunning_pdf import build_dunning_html

        issue_date = date(2026, 7, 4)
        payment = PaymentInput(uuid.uuid4(), 'HAUSGELD_VORSCHUSS', 'OUT', Decimal('600.00'),
            period_year=None, period_month=None, value_date=date(2026, 6, 15))
        statement = account_statement([], [payment])
        overdue = find_overdue_items(list(statement.open_items), issue_date)
        draft = assemble_dunning(overdue, 0, issue_date)
        items = draft.items_snapshot()
        # Due on its value date (#1187), the day nobody can read from the clock. The item stores no year at all (null), which is
        # what tells it from a row of the old rule (the year 0 with the first of January); the letter names the date in the period
        # cell of the row.
        assert items == [{'period_year': None, 'period_month': None, 'payment_type': 'HAUSGELD_VORSCHUSS',
            'soll': '0.00', 'ist': '-600.00', 'open_amount': '600.00', 'due_date': '2026-06-15',
            '_dunning_format': 2}]

        issued = SimpleNamespace(**vars(draft), included_items=items, status='issued')
        assert '<td>Fällig am 15.06.2026</td>' in build_dunning_html(issued)

        # Rendered again later it reads the same: the letter is a function of the stored rows, no day of the year decides it.
        class NoClock(date):
            @classmethod
            def today(cls):
                raise AssertionError('the letter read the clock')

        first = build_dunning_html(issued)
        monkeypatch.setattr(dunning_pdf, 'date', NoClock)
        assert build_dunning_html(issued) == first

    @pytest.mark.parametrize("issued_at", [None, datetime(2026, 11, 1, 12, 26, 4, 611054, tzinfo=_tz.utc)])
    def test_issue_time_serializes_as_iso_with_timezone(self, issued_at):
        from app.api.dunning import _to_out
        from app.models.dunning_notice import DunningNotice

        notice = DunningNotice(
            id=uuid.uuid4(), organization_id=uuid.uuid4(), level=1,
            issue_date=date(2026, 11, 1), due_date=date(2026, 11, 15),
            principal_amount=Decimal("1234.56"), fee_amount=Decimal("0.00"),
            interest_amount=Decimal("15.22"), total_amount=Decimal("1249.78"),
            included_items=[], status="issued" if issued_at else "draft", issued_at=issued_at,
        )
        output = _to_out(notice)
        assert output.issued_at == ("2026-11-01T12:26:04.611054+00:00" if issued_at else None)

    @pytest.mark.asyncio
    async def test_create_issue_list_flow(self, client_a_admin, m7_seed):
        """Golden: tenant with arrears -> dunning level 1 with correct amounts."""
        # Create dunning for tenant
        r = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
                "grace_days": 0,
            },
        )
        assert r.status_code == 201, r.text
        data = r.json()
        dunning_id = data["id"]
        assert data["status"] == "draft"
        assert data["level"] == 1
        # 4 months unpaid (Mar-Jun): each 500 rent + 100 NK = 600/month = 2400 total
        assert data["principal_amount"] == "2400.00"
        assert data["fee_amount"] == "0.00"  # Level 1 default fee
        assert data["total_amount"] == "2400.00"
        assert data["tenant_profile_id"] == str(m7_seed["tenant_m7"])
        assert data["included_items"] is not None
        assert len(data["included_items"]) == 8  # 4 months * 2 types

        # Issue it
        r = await client_a_admin.post(f"/api/dunning/{dunning_id}/issue")
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["status"] == "issued"
        assert data["issued_at"] is not None

        # List all
        r = await client_a_admin.get("/api/dunning")
        assert r.status_code == 200
        notices = r.json()
        assert any(n["id"] == dunning_id for n in notices)

        # Detail
        r = await client_a_admin.get(f"/api/dunning/{dunning_id}")
        assert r.status_code == 200
        assert r.json()["id"] == dunning_id

    @pytest.mark.asyncio
    async def test_escalation_1_to_2(self, isolated_batch_seed):
        """After one issued notice, the next should be level 2."""
        client_a_admin, m7_seed = isolated_batch_seed
        first = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
            },
        )
        assert first.status_code == 201, first.text
        assert first.json()["level"] == 1
        issued = await client_a_admin.post(f"/api/dunning/{first.json()['id']}/issue")
        assert issued.status_code == 200, issued.text
        r = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-15",
            },
        )
        assert r.status_code == 201
        data = r.json()
        assert data["level"] == 2

    @pytest.mark.asyncio
    async def test_pdf_only_for_issued(self, client_a_admin, m7_seed):
        """PDF endpoint returns 409 for draft, works for issued."""
        # Create a draft
        r = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
            },
        )
        assert r.status_code == 201
        dunning_id = r.json()["id"]

        # PDF for draft -> 409
        r = await client_a_admin.get(f"/api/dunning/{dunning_id}/pdf")
        assert r.status_code == 409

        # Issue it
        r = await client_a_admin.post(f"/api/dunning/{dunning_id}/issue")
        assert r.status_code == 200

        # PDF for issued -> 200 + %PDF
        r = await client_a_admin.get(f"/api/dunning/{dunning_id}/pdf")
        assert r.status_code == 200
        assert r.content[:5] == b"%PDF-"

    @pytest.mark.asyncio
    async def test_delete_draft_succeeds(self, client_a_admin, m7_seed):
        r = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
            },
        )
        assert r.status_code == 201
        dunning_id = r.json()["id"]

        r = await client_a_admin.delete(f"/api/dunning/{dunning_id}")
        assert r.status_code == 204

        # Verify gone
        r = await client_a_admin.get(f"/api/dunning/{dunning_id}")
        assert r.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_issued_rejected(self, client_a_admin, m7_seed):
        r = await client_a_admin.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
            },
        )
        assert r.status_code == 201
        dunning_id = r.json()["id"]

        # Issue
        r = await client_a_admin.post(f"/api/dunning/{dunning_id}/issue")
        assert r.status_code == 200

        # Delete -> 409
        r = await client_a_admin.delete(f"/api/dunning/{dunning_id}")
        assert r.status_code == 409

    @pytest.mark.asyncio
    async def test_readonly_cannot_create(self, client_a_readonly, m7_seed):
        r = await client_a_readonly.post(
            "/api/dunning/tenant",
            json={
                "tenant_profile_id": str(m7_seed["tenant_m7"]),
                "lease_agreement_id": str(m7_seed["lease_m7"]),
                "period_start": "2025-01-01",
                "period_end": "2025-06-30",
                "reference_date": "2025-07-01",
            },
        )
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_readonly_can_list(self, client_a_readonly, m7_seed):
        r = await client_a_readonly.get("/api/dunning")
        assert r.status_code == 200

    @pytest.mark.asyncio
    async def test_foreign_id_returns_404(self, client_a_admin, m7_seed):
        r = await client_a_admin.get(f"/api/dunning/{uuid.uuid4()}")
        assert r.status_code == 404

    @pytest.mark.asyncio
    async def test_cross_org_returns_empty(self, client_b_admin, m7_seed):
        """Org B should not see org A's dunning notices."""
        r = await client_b_admin.get("/api/dunning")
        assert r.status_code == 200
        # Should have no notices (org B has none)
        assert len(r.json()) == 0

    @pytest.mark.asyncio
    async def test_filter_by_status(self, client_a_admin, m7_seed):
        r = await client_a_admin.get("/api/dunning", params={"status": "issued"})
        assert r.status_code == 200
        for n in r.json():
            assert n["status"] == "issued"

    @pytest.mark.asyncio
    async def test_filter_by_tenant(self, client_a_admin, m7_seed):
        r = await client_a_admin.get(
            "/api/dunning",
            params={"tenant_profile_id": str(m7_seed["tenant_m7"])},
        )
        assert r.status_code == 200
        for n in r.json():
            assert n["tenant_profile_id"] == str(m7_seed["tenant_m7"])


@pytest.mark.asyncio
async def test_t35_migration_roundtrip_preserves_old_letters(migrator_session, m7_seed):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL
    await _set_org(migrator_session, m7_seed["org_a_id"])
    legacy_id = await TestDunningImmutability()._insert_issued(migrator_session, m7_seed)
    await migrator_session.commit()
    migration = importlib.import_module("migrations.versions.0129_dunning_interest")
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            point = connection.begin_nested()
            try:
                # Rehearse 0129 with a pre-interest notice. Other tests may
                # have issued interest-bearing notices in this disposable DB.
                # The savepoint restores them and their dependencies.
                connection.execute(text("""
                    CREATE TEMP TABLE dunning_0129_fixture AS
                    SELECT * FROM dunning_notice WHERE id=:legacy
                """), {"legacy": legacy_id})
                connection.execute(text("TRUNCATE public.dunning_notice CASCADE"))
                connection.execute(text("INSERT INTO dunning_notice SELECT * FROM dunning_0129_fixture"))
                connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                before = connection.execute(text("SELECT to_jsonb(n) - 'interest_amount' - 'interest_snapshot' FROM dunning_notice n WHERE status='issued' ORDER BY id")).scalars().all()
                assert before, "Roundtrip must cover existing issued letters"
                function = connection.scalar(text("SELECT pg_get_functiondef('trg_dunning_notice_immutability()'::regprocedure)"))
                migration.downgrade()
                assert not connection.scalar(text("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_name='dunning_notice' AND column_name='interest_amount')"))
                assert connection.execute(text("SELECT to_jsonb(n) FROM dunning_notice n WHERE status='issued' ORDER BY id")).scalars().all() == before
                migration.upgrade()
                assert connection.scalar(text("SELECT pg_get_functiondef('trg_dunning_notice_immutability()'::regprocedure)")) == function
                assert connection.execute(text("SELECT to_jsonb(n) - 'interest_amount' - 'interest_snapshot' FROM dunning_notice n WHERE status='issued' ORDER BY id")).scalars().all() == before
                assert connection.scalar(text("SELECT count(*) FROM dunning_notice WHERE interest_snapshot IS NOT NULL OR interest_amount <> 0")) == 0
            finally:
                point.rollback()
    finally:
        engine.dispose()


class TestT35Interest:
    @staticmethod
    def tenant_body(seed, **extra):
        return {
            "tenant_profile_id": str(seed["tenant_m7"]),
            "lease_agreement_id": str(seed["lease_m7"]),
            "period_start": "2025-03-01", "period_end": "2025-03-31",
            "reference_date": "2025-04-30", "override_fee": "0.00", **extra,
        }

    @pytest.mark.asyncio
    async def test_removed_manual_rate_is_rejected(self, client_a_admin, m7_seed):
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(
            m7_seed, base_interest_rate="2.50"))
        assert response.status_code == 422, response.text

    @pytest.mark.asyncio
    async def test_t35_api_and_pdf_snapshot(self, client_a_admin, m7_seed, enabled_dunning_interest):
        import io
        import pdfplumber
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(
            m7_seed))
        assert response.status_code == 201, response.text
        notice = response.json()
        assert notice["principal_amount"] == "600.00"
        assert notice["interest_amount"] == "6.70"
        assert notice["total_amount"] == "606.70"
        assert [item["days"] for item in notice["interest_snapshot"]["items"]] == [56, 56]
        assert (notice["interest_snapshot"]["premium"], notice["interest_snapshot"]["premium_rule"]) == (5, "unit_usage")
        response = await client_a_admin.post(f'/api/dunning/{notice["id"]}/issue')
        assert response.status_code == 200, response.text
        response = await client_a_admin.get(f'/api/dunning/{notice["id"]}/pdf')
        assert response.status_code == 200, response.text
        with pdfplumber.open(io.BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() for page in pdf.pages)
        for value in ("Basiszinssatz", "2,27", "7,27", "30.04.2025", "56", "6,70", "606,70"):
            assert value in text
        assert "deshalb wurden 5 Prozentpunkte angewendet" in " ".join(text.split())

    @pytest.mark.asyncio
    async def test_january_2027_interest_on_april_arrears(
        self, client_a_admin, m7_seed, enabled_dunning_interest,
    ):
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(
            m7_seed, period_start="2026-04-01", period_end="2026-04-30", reference_date="2027-01-15"))
        assert response.status_code == 201, response.text
        notice = response.json()
        assert notice["principal_amount"] == "600.00"
        january = [item["segments"][-1] for item in notice["interest_snapshot"]["items"]]
        assert {(row["start"], row["days"], row["base_interest_rate"], row["annual_rate"])
                for row in january} == {("2027-01-01", 15, "2.02", "7.02")}
        # 600 x 7.02 x 15 / 36500 = 1.73095... EUR across rent and advance.
        assert sum(Decimal(row["interest"]) for row in january) == Decimal("1.73")

    @pytest.mark.asyncio
    async def test_missing_rate_returns_conflict_without_creating_a_draft(
        self, client_a_admin, m7_seed, enabled_dunning_interest,
    ):
        before = (await client_a_admin.get("/api/dunning")).json()
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(
            m7_seed, reference_date="2027-07-01"))
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "base_interest_rate_missing"
        assert "01.07.2027" in response.json()["detail"]["message"]
        assert (await client_a_admin.get("/api/dunning")).json() == before

    @pytest.mark.asyncio
    @pytest.mark.parametrize("extra", [
        {"override_fee": "1000000000000"}, {"override_fee": "NaN"},
    ])
    async def test_t35_overflow_returns_422(self, client_a_admin, m7_seed, extra):
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(m7_seed, **extra))
        assert response.status_code == 422, response.text

    @pytest.mark.asyncio
    async def test_t35_settings_authenticated(self, client_a_admin, client_a_readonly):
        from httpx import ASGITransport, AsyncClient
        from app.main import app
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anonymous:
            assert (await anonymous.get("/api/dunning/settings")).status_code == 401
        assert (await client_a_readonly.get("/api/dunning/settings")).status_code == 200

    @pytest.mark.asyncio
    async def test_t35_issued_interest_sql_immutable_and_downgrade_guard(self, client_a_admin, m7_seed, app_rw_session, enabled_dunning_interest):
        import importlib
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import create_engine
        from sqlalchemy.exc import DBAPIError
        from tests.conftest import MIGRATOR_SYNC_URL
        response = await client_a_admin.post("/api/dunning/tenant", json=self.tenant_body(m7_seed))
        assert response.status_code == 201, response.text
        notice = response.json()
        assert (await client_a_admin.post(f'/api/dunning/{notice["id"]}/issue')).status_code == 200
        await _set_org(app_rw_session, m7_seed["org_a_id"])
        for sql in ["UPDATE dunning_notice SET interest_amount=0 WHERE id=:id",
                    "UPDATE dunning_notice SET interest_snapshot=NULL WHERE id=:id",
                    "UPDATE dunning_notice SET interest_snapshot='{}' WHERE id=:id"]:
            with pytest.raises(DBAPIError, match="Immutability.*interest"):
                async with app_rw_session.begin_nested():
                    await app_rw_session.execute(text(sql), {"id": uuid.UUID(notice["id"])})
        await app_rw_session.rollback()
        engine = create_engine(MIGRATOR_SYNC_URL)
        migration = importlib.import_module("migrations.versions.0129_dunning_interest")
        try:
            with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Cannot downgrade while interest-backed"):
                    with connection.begin_nested():
                        migration.downgrade()
                assert connection.scalar(text("SELECT interest_amount FROM dunning_notice WHERE id=:id"), {"id": notice["id"]}) == Decimal("6.70")
        finally:
            engine.dispose()


M7_IBAN = "DE02200505501015871393"


def _pdf_text(content: bytes) -> str:
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO(content)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _m7_draft_body(seed, **extra):
    return {
        "tenant_profile_id": str(seed["tenant_m7"]),
        "lease_agreement_id": str(seed["lease_m7"]),
        "period_start": "2025-03-01", "period_end": "2025-03-31",
        "reference_date": "2025-04-30", "override_fee": "0.00", **extra,
    }


@pytest.mark.asyncio
async def test_issue_autoselects_single_eligible_account_and_freezes_destination(
    client_a_admin, m7_seed, rent_db,
):
    created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
    assert created.status_code == 201, created.text
    notice_id = created.json()["id"]

    issued = await client_a_admin.post(f"/api/dunning/{notice_id}/issue")
    assert issued.status_code == 200, issued.text

    await _set_org(rent_db, m7_seed["org_a_id"])
    values = await rent_db.scalar(
        text("SELECT frozen_display_names->'values' FROM dunning_notice WHERE id=:id"),
        {"id": uuid.UUID(notice_id)},
    )
    assert values["bank_iban"] == M7_IBAN
    assert values["property_name"] == "Mahnhaus"
    assert values["unit_label"] == "M7-1"

    pdf = await client_a_admin.get(f"/api/dunning/{notice_id}/pdf")
    assert pdf.status_code == 200
    page_text = _pdf_text(pdf.content)
    assert "Mahnhaus" in page_text and "M7-1" in page_text and M7_IBAN in page_text


@pytest.mark.asyncio
async def test_issue_requires_explicit_selection_with_several_eligible_accounts(
    client_a_admin, m7_seed, rent_db,
):
    second = uuid.uuid4()
    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
             "VALUES (:id, :org, :property, 'LAUFEND', 'Zweites Mietkonto', 'DE44120300000000202052')"),
        {"id": second, "org": m7_seed["org_a_id"], "property": m7_seed["prop_m7"]},
    )
    # A foreign-organization account with an IBAN must never be offered.
    await rent_db.execute(
        text("UPDATE bank_account SET iban='DE89370400440532013000' WHERE id=:id"),
        {"id": m7_seed["acct_b_m7"]},
    )
    await rent_db.commit()

    # The seed organization is session-scoped; remove the extra account again
    # so tests after this one keep exactly one eligible account.
    try:
        created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
        assert created.status_code == 201, created.text
        notice_id = created.json()["id"]

        refused = await client_a_admin.post(f"/api/dunning/{notice_id}/issue")
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "dunning_bank_selection_required"
        offered = {row["id"]: row for row in detail["bank_accounts"]}
        assert set(offered) == {str(m7_seed["acct_m7"]), str(second)}
        assert offered[str(second)]["iban"] == "DE44120300000000202052"

        chosen = await client_a_admin.post(
            f"/api/dunning/{notice_id}/issue", json={"bank_account_id": str(second)},
        )
        assert chosen.status_code == 200, chosen.text
        page_text = _pdf_text((await client_a_admin.get(f"/api/dunning/{notice_id}/pdf")).content)
        assert "DE44120300000000202052" in page_text and M7_IBAN not in page_text
    finally:
        await _set_org(rent_db, m7_seed["org_a_id"])
        await rent_db.execute(
            text("DELETE FROM bank_account WHERE id=:id"), {"id": second},
        )
        await rent_db.execute(
            text("UPDATE bank_account SET iban=NULL WHERE id=:id"),
            {"id": m7_seed["acct_b_m7"]},
        )
        await rent_db.commit()


@pytest.mark.asyncio
async def test_issue_refused_without_eligible_account_and_recovers(
    client_a_admin, m7_seed, rent_db,
):
    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("UPDATE bank_account SET is_active=false WHERE id=:id"),
        {"id": m7_seed["acct_m7"]},
    )
    await rent_db.commit()

    created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
    assert created.status_code == 201, created.text
    notice_id = created.json()["id"]

    refused = await client_a_admin.post(f"/api/dunning/{notice_id}/issue")
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "dunning_bank_account_missing"
    assert "Konto" in detail["message"]
    current = await client_a_admin.get(f"/api/dunning/{notice_id}")
    assert current.json()["status"] == "draft"

    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("UPDATE bank_account SET is_active=true WHERE id=:id"),
        {"id": m7_seed["acct_m7"]},
    )
    await rent_db.commit()
    assert (await client_a_admin.post(f"/api/dunning/{notice_id}/issue")).status_code == 200


@pytest.mark.asyncio
async def test_issue_rejects_unknown_or_ineligible_selected_account(
    client_a_admin, m7_seed, rent_db,
):
    reserve = uuid.uuid4()
    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
             "VALUES (:id, :org, :property, 'RUECKLAGE', 'Ruecklage', 'DE89370400440532013000')"),
        {"id": reserve, "org": m7_seed["org_a_id"], "property": m7_seed["prop_m7"]},
    )
    await rent_db.commit()

    created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
    assert created.status_code == 201, created.text
    notice_id = created.json()["id"]

    ineligible = await client_a_admin.post(
        f"/api/dunning/{notice_id}/issue", json={"bank_account_id": str(reserve)},
    )
    assert ineligible.status_code == 409, ineligible.text
    assert ineligible.json()["detail"]["code"] == "dunning_bank_account_ineligible"
    assert (await client_a_admin.post(
        f"/api/dunning/{notice_id}/issue", json={"bank_account_id": str(m7_seed["acct_b_m7"])},
    )).status_code == 404
    assert (await client_a_admin.post(
        f"/api/dunning/{notice_id}/issue", json={"bank_account_id": str(uuid.uuid4())},
    )).status_code == 404
    # The refused notice is untouched and issues with the auto-selected account.
    assert (await client_a_admin.post(f"/api/dunning/{notice_id}/issue")).status_code == 200


@pytest.mark.asyncio
async def test_issue_treats_whitespace_iban_as_no_eligible_account(
    client_a_admin, m7_seed, rent_db,
):
    """A whitespace-only IBAN is not "an IBAN": the account is not eligible,
    and with no other eligible account issuance stops with guidance."""
    blank = uuid.uuid4()
    await _set_org(rent_db, m7_seed["org_a_id"])
    # The used seed account cannot be rewritten (trigger), so it is deactivated
    # (allowed) and a fresh account with a blank IBAN takes its place.
    await rent_db.execute(
        text("UPDATE bank_account SET is_active=false WHERE id=:id"),
        {"id": m7_seed["acct_m7"]},
    )
    await rent_db.execute(
        text("INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
             "VALUES (:id, :org, :property, 'LAUFEND', 'Blankes Konto', '   ')"),
        {"id": blank, "org": m7_seed["org_a_id"], "property": m7_seed["prop_m7"]},
    )
    await rent_db.commit()
    try:
        created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
        assert created.status_code == 201, created.text
        notice_id = created.json()["id"]

        refused = await client_a_admin.post(f"/api/dunning/{notice_id}/issue")
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "dunning_bank_account_missing"
        assert (await client_a_admin.get(f"/api/dunning/{notice_id}")).json()["status"] == "draft"
    finally:
        await _set_org(rent_db, m7_seed["org_a_id"])
        await rent_db.execute(text("DELETE FROM bank_account WHERE id=:id"), {"id": blank})
        await rent_db.execute(
            text("UPDATE bank_account SET is_active=true WHERE id=:id"),
            {"id": m7_seed["acct_m7"]},
        )
        await rent_db.commit()


@pytest.mark.asyncio
async def test_issued_notice_keeps_frozen_destination_after_master_data_changes(
    client_a_admin, m7_seed, rent_db,
):
    """The frozen notice is self-supporting: later Stammdaten changes and even
    deactivating or re-IBANing the destination account must not change the
    issued PDF. The destination is a fresh unused account, so its IBAN may be
    rewritten (the used-account trigger does not apply)."""
    chosen = uuid.uuid4()
    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("INSERT INTO bank_account (id, organization_id, property_id, account_type, label, iban) "
             "VALUES (:id, :org, :property, 'LAUFEND', 'Zweites Konto', 'DE44120300000000202052')"),
        {"id": chosen, "org": m7_seed["org_a_id"], "property": m7_seed["prop_m7"]},
    )
    await rent_db.commit()

    created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
    assert created.status_code == 201, created.text
    notice_id = created.json()["id"]
    # Two eligible accounts: pick the fresh one explicitly.
    issued = await client_a_admin.post(
        f"/api/dunning/{notice_id}/issue", json={"bank_account_id": str(chosen)},
    )
    assert issued.status_code == 200, issued.text
    original = (await client_a_admin.get(f"/api/dunning/{notice_id}/pdf")).content
    assert "DE44120300000000202052" in _pdf_text(original)

    await _set_org(rent_db, m7_seed["org_a_id"])
    await rent_db.execute(
        text("UPDATE bank_account SET iban='DE89370400440532013000', is_active=false "
             "WHERE id=:id"),
        {"id": chosen},
    )
    await rent_db.execute(
        text("UPDATE property SET name='Umbenannt' WHERE id=:id"),
        {"id": m7_seed["prop_m7"]},
    )
    await rent_db.execute(
        text("UPDATE unit SET number='M7-99' WHERE id=:id"),
        {"id": m7_seed["unit_m7"]},
    )
    await rent_db.execute(
        text("UPDATE person SET last_name='Ungenannt' WHERE id=:id"),
        {"id": m7_seed["person_m7"]},
    )
    await rent_db.commit()
    try:
        current = await client_a_admin.get(f"/api/dunning/{notice_id}/pdf")
        assert current.status_code == 200
        assert current.content == original
        text_after = _pdf_text(current.content)
        assert "Mahnhaus" in text_after and "M7-1" in text_after
        assert "DE44120300000000202052" in text_after
        assert "Max Mahner" in text_after
        assert "Umbenannt" not in text_after
        assert "M7-99" not in text_after
        assert "Ungenannt" not in text_after
    finally:
        await _set_org(rent_db, m7_seed["org_a_id"])
        await rent_db.execute(
            text("DELETE FROM bank_account WHERE id=:id"), {"id": chosen},
        )
        await rent_db.execute(
            text("UPDATE property SET name='Mahnhaus' WHERE id=:id"),
            {"id": m7_seed["prop_m7"]},
        )
        await rent_db.execute(
            text("UPDATE unit SET number='M7-1' WHERE id=:id"),
            {"id": m7_seed["unit_m7"]},
        )
        await rent_db.execute(
            text("UPDATE person SET last_name='Mahner' WHERE id=:id"),
            {"id": m7_seed["person_m7"]},
        )
        await rent_db.commit()


@pytest.mark.asyncio
async def test_draft_without_interest_stays_interest_free_after_enabling(client_a_admin, m7_seed):
    import io
    import pdfplumber
    response = await client_a_admin.post('/api/dunning/tenant', json=TestT35Interest.tenant_body(m7_seed))
    assert response.status_code == 201, response.text
    notice = response.json()
    assert notice['interest_amount'] == '0.00'
    assert notice['interest_snapshot'] is None
    path = "/api/dunning/settings"
    assert (await client_a_admin.put(path, json={**DUNNING_DEFAULT_SETTINGS, "default_interest_enabled": True})).status_code == 200
    try:
        assert (await client_a_admin.post(f'/api/dunning/{notice["id"]}/issue')).status_code == 200
        response = await client_a_admin.get(f'/api/dunning/{notice["id"]}/pdf')
        assert response.status_code == 200
        with pdfplumber.open(io.BytesIO(response.content)) as pdf:
            text = '\n'.join(page.extract_text() for page in pdf.pages)
        assert 'Basiszinssatz' not in text
        assert 'Mahngebühr (Stufe' in text and '0,00 EUR' in text
        assert 'vertraglich vereinbart' not in text
        assert '600,00' in text
        assert (await client_a_admin.get(f'/api/dunning/{notice["id"]}')).json()['interest_snapshot'] is None
    finally:
        assert (await client_a_admin.put(path, json=DUNNING_DEFAULT_SETTINGS)).status_code == 200


@pytest.mark.asyncio
async def test_t35_raw_sql_draft_total_and_provenance_consistency(client_a_admin, m7_seed, app_rw_session, enabled_dunning_interest):
    from sqlalchemy.exc import DBAPIError
    response = await client_a_admin.post('/api/dunning/tenant', json=TestT35Interest.tenant_body(m7_seed))
    assert response.status_code == 201, response.text
    notice = response.json()
    await _set_org(app_rw_session, m7_seed['org_a_id'])
    for sql in ["UPDATE dunning_notice SET total_amount=600 WHERE id=:id",
                "UPDATE dunning_notice SET interest_snapshot=NULL WHERE id=:id"]:
        with pytest.raises(DBAPIError, match='ck_dunning_notice_(total_sum|interest_provenance)'):
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text(sql), {'id': uuid.UUID(notice['id'])})
    assert await app_rw_session.scalar(text('SELECT interest_amount FROM dunning_notice WHERE id=:id'), {'id': uuid.UUID(notice['id'])}) == Decimal('6.70')


@pytest.mark.asyncio
async def test_t35_aggregated_open_item_overflow_returns_422(client_a_admin, m7_seed, monkeypatch):
    from dataclasses import replace
    from app.engine.mietkonto import OpenItem
    from app.services import payment_service
    allocate = payment_service.dunning_account
    item = OpenItem(2025, 3, 'KALTMIETE', Decimal('1000000000000.00'), Decimal('0'), Decimal('1000000000000.00'))
    calls = []

    def overflowing_statement(*args, **kwargs):
        calls.append(args)
        return replace(allocate(*args, **kwargs), open_items=(item,))

    monkeypatch.setattr(payment_service, 'dunning_account', overflowing_statement)
    response = await client_a_admin.post('/api/dunning/tenant', json=TestT35Interest.tenant_body(m7_seed))
    assert len(calls) == 1, 'Overflow must be injected into the canonical tenant statement'
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_property_state_reaches_normal_tenant_dunning(client_a_admin, m7_seed, enabled_dunning_interest):
    body = TestT35Interest.tenant_body(m7_seed, period_start='2026-01-01', period_end='2026-01-31',
        reference_date='2026-01-07')
    # Nationwide third working day is 6 January; Bavaria excludes Epiphany.
    response = await client_a_admin.post('/api/dunning/tenant', json=body)
    assert response.status_code == 201, response.text
    assert {item['due_date'] for item in response.json()['interest_snapshot']['items']} == {'2026-01-06'}
    original = response.json()
    issued = await client_a_admin.post(f"/api/dunning/{original['id']}/issue")
    assert issued.status_code == 200, issued.text
    frozen_pdf = (await client_a_admin.get(f"/api/dunning/{original['id']}/pdf")).content
    changed = await client_a_admin.put(f"/api/properties/{m7_seed['prop_m7']}", json={'federal_state': 'BY'})
    assert changed.status_code == 200, changed.text
    response = await client_a_admin.post('/api/dunning/tenant', json=body)
    assert response.status_code == 422, response.text
    response = await client_a_admin.post('/api/dunning/tenant', json={**body, 'reference_date':'2026-01-08'})
    assert response.status_code == 201, response.text
    assert {item['due_date'] for item in response.json()['interest_snapshot']['items']} == {'2026-01-07'}
    reloaded = (await client_a_admin.get(f"/api/dunning/{original['id']}")).json()
    assert reloaded['interest_snapshot'] == original['interest_snapshot']
    assert (await client_a_admin.get(f"/api/dunning/{original['id']}/pdf")).content == frozen_pdf


DUNNING_DEFAULT_SETTINGS = {
    "fee_level_1": "0.00", "fee_level_2": "2.50", "fee_level_3": "2.50",
    "default_interest_enabled": False,
}

# Read-only on the GET response; the PUT body forbids it (extra=forbid).
BASE_RATE_COVERED_UNTIL = "base_rate_covered_until"


def _mutable_settings(response_json):
    return {key: value for key, value in response_json.items()
            if key != BASE_RATE_COVERED_UNTIL}


@pytest.mark.asyncio
async def test_dunning_settings_report_base_rate_coverage(client_a_admin):
    response = await client_a_admin.get("/api/dunning/settings")
    assert response.status_code == 200, response.text
    assert response.json()[BASE_RATE_COVERED_UNTIL] == "2027-06-30"
    assert (await client_a_admin.put("/api/dunning/settings", json=response.json())).status_code == 422


@pytest.mark.asyncio
async def test_organization_dunning_settings_require_a_live_admin(
    client_a_admin, client_a_clerk, client_a_readonly, client_b_admin, seed_data,
):
    path = "/api/dunning/settings"
    assert _mutable_settings((await client_a_readonly.get(path)).json()) == DUNNING_DEFAULT_SETTINGS
    updated = {**DUNNING_DEFAULT_SETTINGS, "fee_level_2": "3.00",
               "fee_level_3": "4.00", "default_interest_enabled": True}
    for client in (client_a_clerk, client_a_readonly):
        assert (await client.put(path, json=updated)).status_code == 403
    assert (await client_a_admin.put(path, json={**updated, "fee_level_1": "-0.01"})).status_code == 422
    assert (await client_a_admin.put(path, json={**updated, "organization_id": str(seed_data["org_b_id"])})).status_code == 422
    try:
        response = await client_a_admin.put(path, json=updated)
        assert response.status_code == 200, response.text
        assert _mutable_settings((await client_a_readonly.get(path)).json()) == updated
        assert _mutable_settings((await client_b_admin.get(path)).json()) == DUNNING_DEFAULT_SETTINGS
    finally:
        await client_a_admin.put(path, json=DUNNING_DEFAULT_SETTINGS)



@pytest_asyncio.fixture
async def enabled_dunning_interest(client_a_admin):
    path = "/api/dunning/settings"
    original = _mutable_settings((await client_a_admin.get(path)).json())
    response = await client_a_admin.put(path, json={**original, "default_interest_enabled": True})
    assert response.status_code == 200, response.text
    try:
        yield
    finally:
        response = await client_a_admin.put(path, json=original)
        assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_0174_downgrade_refuses_default_policy_notice_without_interest(isolated_batch_seed, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    import sqlalchemy
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError
    from tests.migration_rehearsal import (
        project_dunning_periods, project_legacy_advance_modes, project_payment_units, project_reserve_take_backs,
        project_superseded_levy_allocations, project_weg_dunning_fees, project_dunning_units,
        project_legacy_settlement_block_addresses, project_legacy_declaration_passes)

    client, seed = isolated_batch_seed
    payload = TestT35Interest.tenant_body(seed)
    del payload["override_fee"]
    draft = await client.post("/api/dunning/tenant", json=payload)
    assert draft.status_code == 201, draft.text
    notice = draft.json()
    assert notice["fee_amount"] == "0.00"
    assert notice["interest_snapshot"] is None
    issued = await client.post(f"/api/dunning/{notice['id']}/issue")
    assert issued.status_code == 200, issued.text

    cfg = Config("alembic.ini")
    cfg.attributes["hv_declaration_test_database"] = True
    engine = sqlalchemy.create_engine(SYNC_URL)
    try:
        with engine.connect() as connection:
            params = {"id": notice["id"], "org": notice["organization_id"]}
            assert connection.scalar(text("SELECT count(*) FROM dunning_settings WHERE organization_id=:org"), params) == 0
            assert connection.scalar(text("""
                SELECT status='issued' AND interest_snapshot IS NULL AND included_items->0->>'_dunning_format'='2'
                FROM dunning_notice WHERE id=:id
            """), params)
            with monkeypatch.context() as patch:
                patch.setattr(sqlalchemy, "engine_from_config",
                              lambda *args, **kwargs: SimpleNamespace(connect=lambda: nullcontext(connection)))
                with connection.begin_nested() as historical:
                    connection.execute(text("LOCK TABLE public.lease_agreement, public.lease_rent_change, "
                                            "public.audit_event IN ACCESS EXCLUSIVE MODE"))
                    # Only this rollback-only historical schema projection omits the new line type.
                    connection.execute(text('ALTER TABLE public.settlement_line DISABLE TRIGGER USER'))
                    connection.execute(text("DELETE FROM public.settlement_line WHERE line_type='RESERVE_SOLL'"))
                    connection.execute(text('ALTER TABLE public.settlement_line ENABLE TRIGGER USER'))
                    project_superseded_levy_allocations(connection)
                    # Nor can they name the unit of a payment (#1124), which earlier tests of the session committed.
                    project_payment_units(connection)
                    # Nor can they hold the take-back of a withdrawal or adjustment correction (#1143).
                    project_reserve_take_backs(connection)
                    # Nor the period of an issued notice, a cancelled draft or a tenant draft (#1070).
                    project_dunning_periods(connection)
                    # Nor the reminder fees that WEG properties hold (#1054).
                    project_weg_dunning_fees(connection)
                    # Nor the notices of a unit (#1127).
                    project_dunning_units(connection)
                    project_legacy_settlement_block_addresses(connection)
                    project_legacy_declaration_passes(connection)
                    # Schemas before 0190 cannot represent a corrected ownership row (#668). Earlier tests of the session
                    # leave some (frozen evidence); they go after the levy allocations that name them.
                    connection.execute(text('DELETE FROM public.ownership_history WHERE corrected_at IS NOT NULL'))
                    command.downgrade(cfg, "0176")
                    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                    project_legacy_advance_modes(connection)
                    # Isolate the one default-policy notice from other test evidence.
                    connection.execute(text("CREATE TEMP TABLE default_policy_notice AS SELECT * FROM dunning_notice WHERE id=:id"), params)
                    connection.execute(text("TRUNCATE public.dunning_settings, public.dunning_notice CASCADE"))
                    connection.execute(text("INSERT INTO dunning_notice SELECT * FROM default_policy_notice"))
                    with pytest.raises(DBAPIError, match="Previous releases cannot render retained organization-policy notices"):
                        with connection.begin_nested():
                            command.downgrade(cfg, "0173")
                    historical.rollback()
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0255"
            assert connection.scalar(text("SELECT to_regclass('public.dunning_settings')")) is not None
            assert connection.scalar(text("SELECT count(*) FROM dunning_notice WHERE id=:id"), params) == 1
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_yearless_owner_payout_is_due_on_its_value_date_and_not_before(isolated_batch_seed, rent_db):
    """A payout of 100.00 without a year, valued 15.05.2025, is a claim due on its value date (#1187): not overdue on 15.05., the
    day after it is. No clock gives it a due date, so the answer depends on the reference date alone."""
    client, seed = isolated_batch_seed
    # A payer who never held a unit gets no credit, so the owner holds the unit from 2020.
    await rent_db.execute(text("""
        INSERT INTO ownership_history (organization_id, unit_id, owner_profile_id, valid_from, mea_share)
        VALUES (:org, :unit, :owner, '2020-01-01', 1)
    """), {"org": seed["org_a_id"], "unit": seed["unit_m7"], "owner": seed["owner_m7"]})
    await rent_db.execute(text("""
        INSERT INTO payment (organization_id, bank_account_id, property_id,
            direction, amount, value_date, payment_type, owner_profile_id,
            status, booked_at, booked_by)
        VALUES (:org, :account, :property, 'OUT', 100, '2025-05-15', 'SONDERZAHLUNG',
            :owner, 'booked', '2025-05-15 10:00+00', :actor)
    """), {"org": seed["org_a_id"], "account": seed["acct_m7"],
           "property": seed["prop_m7"], "owner": seed["owner_m7"], "actor": seed["user_a_admin_id"]})
    await rent_db.commit()

    def body(reference_date):
        return {"unit_id": str(seed["unit_m7"]), "period_start": "2025-05-01", "period_end": "2025-05-31",
                "reference_date": reference_date}

    on_its_day = await client.post("/api/dunning/owner", json=body("2025-05-15"))
    assert on_its_day.status_code == 422, on_its_day.text
    assert (await client.get("/api/dunning")).json() == []
    next_day = await client.post("/api/dunning/owner", json=body("2025-05-16"))
    assert next_day.status_code == 201, next_day.text
    assert next_day.json()["principal_amount"] == "100.00"
    assert [(row["period_year"], row["due_date"], row["open_amount"]) for row in next_day.json()["included_items"]] == [
        (None, "2025-05-15", "100.00")]


@pytest.mark.asyncio
@pytest.mark.parametrize("sent, rate", [(False, None), (True, None), (True, "-0.8800")])
async def test_exact_legacy_batch_receipt_replay(isolated_batch_seed, rent_db, rent_world, sent, rate):
    import hashlib
    import json

    from app.models.dunning_batch import DunningBatch

    client, seed = isolated_batch_seed
    created = await client.post("/api/dunning/tenant", json=TestT35Interest.tenant_body(seed))
    assert created.status_code == 201, created.text
    notice = created.json()

    # The pre-upgrade request digest included the raw rate text and whether it
    # was present. Seed the receipt shape independently of the new serializer.
    body = batch_request(
        lease_agreement_ids=[str(seed["lease_m7"])],
        expected_source_digest="a" * 64, request_id=str(uuid.uuid4()),
    )
    old = dict(body, accounting_scope_id=None, override_fee=None,
               base_interest_rate=rate, base_interest_rate_supplied=sent)
    digest = hashlib.sha256(json.dumps(old, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    rent_db.add(DunningBatch(
        organization_id=seed["org_a_id"], actor_user_id=seed["user_a_admin_id"],
        request_id=uuid.UUID(body["request_id"]), request_digest=digest,
        result=[{"lease_agreement_id": str(seed["lease_m7"]), "notice_id": notice["id"]}],
    ))
    await rent_db.commit()

    exact = {**body, "base_interest_rate": rate} if sent else body
    replay = await client.post("/api/dunning/batch", json=exact)
    assert replay.status_code == 201, replay.text
    assert replay.json() == [notice]
    changed = {**body, "base_interest_rate": "0.00"} if not sent else body
    assert (await client.post("/api/dunning/batch", json=changed)).status_code == 409
    if sent and rate is not None:
        assert (await client.post("/api/dunning/batch", json={**body, "base_interest_rate": "-0.88"})).status_code == 409
    for actor in (api_client(rent_world, "clerk"), api_client(rent_world, foreign=True)):
        async with actor:
            assert (await actor.post("/api/dunning/batch", json={**body, "base_interest_rate": rate})).status_code == 422
    fresh = {**body, "request_id": str(uuid.uuid4()), "base_interest_rate": rate}
    assert (await client.post("/api/dunning/batch", json=fresh)).status_code == 422
    assert (await client.post("/api/dunning/batch/preview", json=batch_request(base_interest_rate=rate))).status_code == 422
    assert (await client.get("/api/dunning")).json() == [notice]


@pytest.mark.asyncio
async def test_unscoped_ledger_requires_exact_lease_provenance(isolated_batch_seed, rent_db):
    client, seed = isolated_batch_seed
    unit = await client.post("/api/units", json={
        "property_id": str(seed["prop_m7"]), "number": "M7-2", "usage_type": "WOHNUNG",
    })
    assert unit.status_code == 201, unit.text
    lease = await client.post("/api/leases", json={
        "unit_id": unit.json()["id"], "tenant_profile_id": str(seed["tenant_m7"]),
        "valid_from": "2025-01-01", "base_rent": "550.00", "advance_payment": "50.00",
    })
    assert lease.status_code == 201, lease.text
    other_lease = lease.json()["id"]
    await _set_org(rent_db, seed["org_a_id"])
    legacy_id = await TestDunningImmutability()._insert_issued(rent_db, seed)
    await rent_db.commit()
    legacy_path = f"/api/dunning/{legacy_id}"
    legacy = await client.get(legacy_path)
    assert legacy.status_code == 200, legacy.text
    legacy_pdf = await client.get(f"{legacy_path}/pdf")
    assert legacy_pdf.status_code == 200
    draft = await client.post("/api/dunning/tenant", json=TestT35Interest.tenant_body(seed))
    assert draft.status_code == 201, draft.text
    notice_id = draft.json()["id"]
    issued = await client.post(f"/api/dunning/{notice_id}/issue")
    assert issued.status_code == 200, issued.text

    for lease_id, expected_ids in ((seed["lease_m7"], [notice_id]), (other_lease, [])):
        ledger = await client.get(f"/api/payments/mietkonto/lease/{lease_id}", params={
            "period_start": "2025-03-01", "period_end": "2025-03-31",
        })
        assert ledger.status_code == 200, ledger.text
        assert [row["id"] for row in ledger.json()["dunning_notices"]] == expected_ids
    history = await client.get("/api/dunning", params={"tenant_profile_id": str(seed["tenant_m7"])})
    assert history.status_code == 200, history.text
    assert {row["id"] for row in history.json()} == {notice_id, str(legacy_id)}
    assert (await client.get(legacy_path)).json() == legacy.json()
    assert (await client.get(f"{legacy_path}/pdf")).content == legacy_pdf.content

# ===========================================================================
# Escalation anchors on the currently overdue items (#407)
# ===========================================================================
from tests.test_special_levy import levy_db as levy_db, levy_fixture as levy_fixture  # noqa: E402,F401
from tests.test_ownership_change import ownership_world as ownership_world  # noqa: E402,F401


async def _escalation_lease(api, w, property_key, number):
    unit = await api.post("/api/units", json={
        "property_id": str(w[property_key]), "number": number, "usage_type": "WOHNUNG"})
    assert unit.status_code == 201, unit.text
    response = await api.post("/api/leases", json={
        "unit_id": unit.json()["id"], "tenant_profile_id": str(w["tenant"]),
        "valid_from": "2026-01-01", "base_rent": "700.00", "advance_payment": "0.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _escalation_account(api, w, property_key):
    response = await api.post("/api/bank-accounts", json={
        "property_id": str(w[property_key]), "account_type": "LAUFEND",
        "label": "Mahnkonto", "iban": "DE22302501010002042407"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _tenant_notice(api, w, lease_id, period_start, period_end, reference_date):
    response = await api.post("/api/dunning/tenant", json={
        "tenant_profile_id": str(w["tenant"]), "lease_agreement_id": str(lease_id),
        "period_start": period_start, "period_end": period_end, "reference_date": reference_date})
    assert response.status_code == 201, response.text
    return response.json()


async def _issue_notice(api, notice_id):
    response = await api.post(f"/api/dunning/{notice_id}/issue")
    assert response.status_code == 200, response.text


async def _pay_rent(api, w, lease_id, account_id, period_month, value_date, amount="700.00"):
    response = await api.post("/api/payments", json={
        "bank_account_id": str(account_id), "direction": "IN", "amount": amount,
        "value_date": value_date, "payment_type": "KALTMIETE",
        "tenant_profile_id": str(w["tenant"]), "lease_agreement_id": str(lease_id),
        "period_year": 2026, "period_month": period_month})
    assert response.status_code == 201, response.text
    payment_id = response.json()["id"]
    response = await api.post(f"/api/payments/{payment_id}/book")
    assert response.status_code == 200, response.text
    return payment_id


@pytest.mark.asyncio
async def test_paid_earlier_arrears_do_not_raise_new_notice_level(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        account = await _escalation_account(api, w, "hidden_property")
        first = await _tenant_notice(api, w, lease, "2026-01-01", "2026-01-31", "2026-02-20")
        assert (first["level"], first["fee_amount"], first["total_amount"]) == (1, "0.00", "700.00")
        await _issue_notice(api, first["id"])
        await _pay_rent(api, w, lease, account, 1, "2026-02-21")
        second = await _tenant_notice(api, w, lease, "2026-03-01", "2026-03-31", "2026-04-20")
        assert (second["level"], second["fee_amount"], second["total_amount"]) == (1, "0.00", "700.00")


@pytest.mark.asyncio
async def test_notice_for_second_lease_starts_at_level_one(rent_world):
    w = rent_world
    async with api_client(w) as api:
        first_lease = await _escalation_lease(api, w, "property", "Esc 1")
        second_lease = await _escalation_lease(api, w, "property", "Esc 2")
        await _escalation_account(api, w, "property")
        first = await _tenant_notice(api, w, first_lease, "2026-01-01", "2026-01-31", "2026-02-20")
        assert first["level"] == 1
        await _issue_notice(api, first["id"])
        second = await _tenant_notice(api, w, second_lease, "2026-01-01", "2026-01-31", "2026-02-20")
        assert (second["level"], second["fee_amount"], second["total_amount"]) == (1, "0.00", "700.00")


@pytest.mark.asyncio
async def test_same_arrears_escalate_levels_one_two_three(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        account = await _escalation_account(api, w, "hidden_property")
        first = await _tenant_notice(api, w, lease, "2026-03-01", "2026-03-31", "2026-04-20")
        assert (first["level"], first["fee_amount"]) == (1, "0.00")
        await _issue_notice(api, first["id"])
        second = await _tenant_notice(api, w, lease, "2026-03-01", "2026-03-31", "2026-05-05")
        assert (second["level"], second["fee_amount"], second["total_amount"]) == (2, "2.50", "702.50")
        await _issue_notice(api, second["id"])
        third = await _tenant_notice(api, w, lease, "2026-03-01", "2026-03-31", "2026-05-20")
        assert (third["level"], third["fee_amount"], third["total_amount"]) == (3, "2.50", "702.50")


# The level counts per item (#615): one more than the number of earlier issued notices that
# demanded the most-demanded item of the new notice, capped at MAX_LEVEL; the whole notice
# carries that level and its fee. Rent 700.00 per month, so every total is written by hand.
JANUARY = ("2026-01-01", "2026-01-31", "2026-02-20")
JANUARY_AGAIN = ("2026-01-01", "2026-01-31", "2026-03-05")
JANUARY_THIRD = ("2026-01-01", "2026-01-31", "2026-03-20")
JANUARY_FOURTH = ("2026-01-01", "2026-01-31", "2026-04-05")
FEBRUARY = ("2026-02-01", "2026-02-28", "2026-03-20")
MARCH = ("2026-03-01", "2026-03-31", "2026-04-20")
JANUARY_TO_FEBRUARY = ("2026-01-01", "2026-02-28", "2026-03-25")
JANUARY_TO_MARCH = ("2026-01-01", "2026-03-31", "2026-04-25")
# Level 2 and 3 fees that differ from each other and from the 2.50 defaults, so a wrong level
# shows in the amount as well.
FEES_5_AND_10 = ("5.00", "10.00")


async def _set_dunning_fees(api, level_2, level_3):
    response = await api.put("/api/dunning/settings", json={
        **DUNNING_DEFAULT_SETTINGS, "fee_level_2": level_2, "fee_level_3": level_3})
    assert response.status_code == 200, response.text


async def _hold_fees(api, property_id, level_2, level_3):
    """The fees the owners of a WEG property resolved for the levels 2 and 3 (#1054): an owner notice reads these, not the organization's."""
    response = await api.put(f"/api/properties/{property_id}/dunning-fees", json={"fees": [
        {"level": 2, "amount": level_2, "resolved_on": "2026-03-12"},
        {"level": 3, "amount": level_3, "resolved_on": "2026-03-12"}]})
    assert response.status_code == 200, response.text


async def _notice(api, w, lease, period, expected, *, issue=True):
    """Create a tenant notice, compare (level, fee, total) with the hand-written values, issue it."""
    notice = await _tenant_notice(api, w, lease, *period)
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == expected, notice
    if issue:
        await _issue_notice(api, notice["id"])
    return notice


@pytest.mark.asyncio
async def test_two_single_month_notices_raise_a_combined_notice_by_one_level(rent_world):
    """Issue #615: January and February were each demanded once; together they are level 2."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, FEBRUARY, (1, "0.00", "700.00"))
        # Default fees: level 2 costs 2.50, so 1400.00 + 2.50. (Level 3 costs 2.50 as well, which is
        # why the next test makes the fees differ; here the level is what the old rule got wrong.)
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (2, "2.50", "1402.50"), issue=False)


@pytest.mark.asyncio
async def test_combined_notice_takes_the_fee_of_its_level_in_every_output(rent_world):
    """Preview, draft, issued notice, list and letter all show level 2 with the level-2 fee."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, FEBRUARY, (1, "0.00", "700.00"))

        period_start, period_end, reference_date = JANUARY_TO_FEBRUARY
        body = batch_request(period_start=period_start, period_end=period_end,
                             reference_date=reference_date, threshold="100.00")
        preview = await batch_preview(api, body)
        row = next(row for row in preview["candidates"] if row["lease_agreement_id"] == lease)
        assert (row["level"], row["principal_amount"], row["fee_amount"], row["total_amount"]) == (
            2, "1400.00", "5.00", "1405.00")
        created = await api.post("/api/dunning/batch", json=selected_batch(body, preview, [lease]))
        assert created.status_code == 201, created.text
        draft = created.json()[0]
        assert (draft["level"], draft["fee_amount"], draft["total_amount"]) == (2, "5.00", "1405.00")
        await _issue_notice(api, draft["id"])

        detail = (await api.get(f"/api/dunning/{draft['id']}")).json()
        assert (detail["level"], detail["fee_amount"], detail["total_amount"]) == (2, "5.00", "1405.00")
        listed = (await api.get("/api/dunning", params={"tenant_profile_id": str(w["tenant"])})).json()
        assert sorted((r["level"], r["fee_amount"]) for r in listed) == [(1, "0.00"), (1, "0.00"), (2, "5.00")]
        pdf = await api.get(f"/api/dunning/{draft['id']}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    from types import SimpleNamespace
    from app.services.dunning_pdf import build_dunning_html

    html = build_dunning_html(SimpleNamespace(
        level=detail["level"], principal_amount=Decimal(detail["principal_amount"]),
        fee_amount=Decimal(detail["fee_amount"]), interest_amount=Decimal(detail["interest_amount"]),
        interest_snapshot=detail["interest_snapshot"], total_amount=Decimal(detail["total_amount"]),
        issue_date=date.fromisoformat(detail["issue_date"]), due_date=date.fromisoformat(detail["due_date"]),
        included_items=detail["included_items"]))
    assert "1. Mahnung" in html and "(Stufe 2)" in html


@pytest.mark.asyncio
async def test_three_single_month_notices_make_a_level_two_combined_notice(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        for period in (JANUARY, FEBRUARY, MARCH):
            await _notice(api, w, lease, period, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_TO_MARCH, (2, "5.00", "2105.00"), issue=False)


@pytest.mark.asyncio
async def test_same_item_chain_escalates_one_two_three_and_stops_at_the_cap(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_AGAIN, (2, "5.00", "705.00"))
        await _notice(api, w, lease, JANUARY_THIRD, (3, "10.00", "710.00"))
        # The fourth demand of the same item stays at the highest level that exists.
        await _notice(api, w, lease, JANUARY_FOURTH, (3, "10.00", "710.00"))


@pytest.mark.asyncio
async def test_notice_takes_the_highest_level_among_its_items_and_never_counts_drafts(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_AGAIN, (2, "5.00", "705.00"))
        # February was never demanded; a draft for it is not a demand either.
        await _notice(api, w, lease, FEBRUARY, (1, "0.00", "700.00"), issue=False)
        # January twice demanded + February never: the whole notice is level 3 with the level-3 fee.
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (3, "10.00", "1410.00"), issue=False)


@pytest.mark.asyncio
async def test_an_item_first_demanded_in_a_combined_notice_counts_one_demand(rent_world):
    """February's first demand was the level-2 notice: its next notice is its second demand."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (2, "5.00", "1405.00"))
        await _notice(api, w, lease, FEBRUARY, (2, "5.00", "705.00"))
        # Now January was demanded twice and February twice: level 3.
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (3, "10.00", "1410.00"), issue=False)


@pytest.mark.asyncio
async def test_partly_paid_item_stays_the_same_item(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        account = await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _pay_rent(api, w, lease, account, 1, "2026-02-25", amount="300.00")
        # January (400.00 still open) was demanded once, February never: 400.00 + 700.00 + 5.00.
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (2, "5.00", "1105.00"), issue=False)


@pytest.mark.asyncio
async def test_reopened_item_after_a_reversed_payment_keeps_its_demand_history(rent_world):
    """Paid in full, then the payment is reversed: the same month is open again and was demanded once."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        account = await _escalation_account(api, w, "hidden_property")
        await _set_dunning_fees(api, *FEES_5_AND_10)
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        payment_id = await _pay_rent(api, w, lease, account, 1, "2026-02-25")
        reversal = await api.post(f"/api/payments/{payment_id}/reverse", json={"note": "returned debit"})
        assert reversal.status_code == 201, reversal.text
        await _notice(api, w, lease, JANUARY_AGAIN, (2, "5.00", "705.00"), issue=False)


@pytest.mark.asyncio
async def test_other_leases_tenants_and_organizations_never_count_as_an_earlier_demand(rent_world):
    w = rent_world
    async with api_client(w) as api, api_client(w, foreign=True) as foreign:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        other_lease = await _escalation_lease(api, w, "hidden_property", "Esc 2")
        await _escalation_account(api, w, "hidden_property")
        await _escalation_account(foreign, w, "foreign_property")
        # Same tenant, other lease: its January and February are level 1.
        await _notice(api, w, other_lease, JANUARY_TO_FEBRUARY, (1, "0.00", "1400.00"))
        # Another tenant on the same property demanded the same months, rent and advance.
        period_start, period_end, reference_date = JANUARY_TO_FEBRUARY
        hidden = await api.post("/api/dunning/tenant", json={
            "tenant_profile_id": str(w["hidden_tenant"]), "lease_agreement_id": str(w["hidden_lease"]),
            "period_start": period_start, "period_end": period_end, "reference_date": reference_date})
        assert hidden.status_code == 201, hidden.text
        await _issue_notice(api, hidden.json()["id"])
        # The same months in another organization.
        other_org = await foreign.post("/api/dunning/tenant", json={
            "tenant_profile_id": str(w["foreign_tenant"]), "lease_agreement_id": str(w["foreign_lease"]),
            "period_start": period_start, "period_end": period_end, "reference_date": reference_date})
        assert other_org.status_code == 201, other_org.text
        await _issue_notice(foreign, other_org.json()["id"])
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (1, "0.00", "1400.00"), issue=False)


@pytest.mark.asyncio
async def test_notice_issued_under_the_former_rule_keeps_its_level_and_letter(rent_world, rent_db):
    """Issued notices are frozen: only new notices use the per-item rule."""
    import json
    from app.models.dunning_notice import LEASE_SOURCE_KEY

    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        # The former rule gave a notice for January and February level 3 after one notice per month.
        items = [{"period_year": 2026, "period_month": month, "payment_type": "KALTMIETE",
                  "soll": "700.00", "ist": "0.00", "open_amount": "700.00"} for month in (1, 2)]
        items[0][LEASE_SOURCE_KEY] = lease
        legacy_id = uuid.uuid4()
        await _set_org(rent_db, w["org"])
        await rent_db.execute(text(_insert_dunning_sql()), {
            "id": str(legacy_id), "org": str(w["org"]), "tenant": str(w["tenant"]), "owner": None,
            "level": 3, "issue_date": date(2026, 3, 25), "due_date": date(2026, 4, 8),
            "principal": "1400.00", "fee": "2.50", "total": "1402.50", "items": json.dumps(items),
            "status": "issued", "issued_at": datetime(2026, 3, 25, 10, 0, tzinfo=_tz.utc),
            "issued_by": str(w["admin"])})
        await rent_db.commit()
        legacy = await api.get(f"/api/dunning/{legacy_id}")
        assert legacy.status_code == 200, legacy.text
        assert (legacy.json()["level"], legacy.json()["fee_amount"]) == (3, "2.50")
        legacy_pdf = await api.get(f"/api/dunning/{legacy_id}/pdf")
        assert legacy_pdf.status_code == 200 and legacy_pdf.content.startswith(b"%PDF")
        # It demanded each month once; the new rule makes the next notice level 2.
        await _notice(api, w, lease, JANUARY_TO_FEBRUARY, (2, "2.50", "1402.50"))
        assert (await api.get(f"/api/dunning/{legacy_id}")).json() == legacy.json()
        assert (await api.get(f"/api/dunning/{legacy_id}/pdf")).content == legacy_pdf.content


@pytest.mark.asyncio
async def test_an_issued_notice_is_not_recomputed_when_a_later_payment_changes_what_a_new_notice_demands(rent_world):
    """Issued notices are frozen (GoBD): the set-off of a surplus (#806) reaches new notices only."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Set-off 1")
        account = await _escalation_account(api, w, "hidden_property")
        # January and February are unpaid on 20 March: 2 x 700.00 demanded and issued.
        first = await _tenant_notice(api, w, lease, "2026-01-01", "2026-02-28", "2026-03-20")
        assert (first["level"], first["principal_amount"]) == (1, "1400.00")
        await _issue_notice(api, first["id"])
        issued = await api.get(f"/api/dunning/{first['id']}")
        letter = await api.get(f"/api/dunning/{first['id']}/pdf")
        assert issued.status_code == letter.status_code == 200
        # March is paid 1000.00 for 700.00 owed: the 300.00 left settle part of January. A new notice for the same
        # months demands 3 x 700.00 owed - 1000.00 paid = 1100.00, January with 400.00 and February with 700.00.
        await _pay_rent(api, w, lease, account, 3, "2026-03-25", amount="1000.00")
        second = await _tenant_notice(api, w, lease, "2026-01-01", "2026-03-31", "2026-04-20")
        assert [(row["period_month"], row["open_amount"]) for row in second["included_items"]] == [
            (1, "400.00"), (2, "700.00")]
        assert (second["level"], second["principal_amount"], second["total_amount"]) == (2, "1100.00", "1102.50")
        # The issued notice and its letter stay as they were issued.
        assert (await api.get(f"/api/dunning/{first['id']}")).json() == issued.json()
        assert (await api.get(f"/api/dunning/{first['id']}/pdf")).content == letter.content


@pytest.mark.asyncio
async def test_highest_item_demand_count_with_many_items_none_and_no_demand(rent_world):
    from app.core.db import get_tenant_session
    from app.repositories.dunning_notice_repo import DunningNoticeRepository

    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_AGAIN, (2, "2.50", "702.50"))
    # More keys than one statement may select columns for; only January 2026 was demanded (twice).
    keys = [{"payment_type": "KALTMIETE", "period_year": year, "period_month": month}
            for year in range(1990, 2100) for month in range(1, 13)]
    scope = {"tenant_profile_id": w["tenant"], "lease_id": uuid.UUID(lease), "scope_id": None}
    async with get_tenant_session(w["org"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["admin"])})
        repo = DunningNoticeRepository(db, w["org"])
        assert len(keys) > 1000
        assert await repo.highest_item_demand_count(item_keys=keys, **scope) == 2
        assert await repo.highest_item_demand_count(item_keys=keys[:12], **scope) == 0
        assert await repo.highest_item_demand_count(item_keys=[], **scope) == 0


async def _grant_levy_actor(levy_db, ids):
    await levy_db.execute(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) "
        "VALUES (:org,:scope,:actor,ARRAY['read','prepare','approve','confirm','export'],:actor,'Levy escalation lifecycle test')"), ids)
    await levy_db.commit()


@pytest.mark.asyncio
async def test_owner_notices_for_two_levies_raise_a_combined_notice_by_one_level(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, ids, due_date="2026-07-15")

        async def notice(period_start, period_end, reference_date, expected, *, issue=True):
            response = await api.post("/api/dunning/owner", json={
                "unit_id": str(ids["units"][0]), "period_start": period_start,
                "period_end": period_end, "reference_date": reference_date,
                "accounting_scope_id": str(ids["scope"])})
            assert response.status_code == 201, response.text
            created = response.json()
            assert (created["level"], created["fee_amount"], created["total_amount"]) == expected, created
            if issue:
                assert (await api.post(f"/api/dunning/{created['id']}/issue")).status_code == 200

        await notice("2026-06-01", "2026-06-30", "2026-06-16", (1, "0.00", "3000.00"))
        await notice("2026-07-01", "2026-07-31", "2026-07-16", (1, "0.00", "3000.00"))
        await notice("2026-06-01", "2026-07-31", "2026-07-20", (2, "0.00", "6000.00"), issue=False)


@pytest.mark.asyncio
async def test_paid_levy_notice_does_not_raise_later_levy_notice_level(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")

        def body(period_start, period_end, reference_date):
            return {"unit_id": str(ids["units"][0]), "period_start": period_start,
                    "period_end": period_end, "reference_date": reference_date,
                    "accounting_scope_id": str(ids["scope"])}

        first = await api.post("/api/dunning/owner", json=body("2026-06-01", "2026-06-30", "2026-06-16"))
        assert first.status_code == 201, first.text
        first = first.json()
        assert (first["level"], first["fee_amount"], first["total_amount"]) == (1, "0.00", "3000.00")
        issued = await api.post(f"/api/dunning/{first['id']}/issue")
        assert issued.status_code == 200, issued.text
        payment = await api.post("/api/payments", json={
            "bank_account_id": str(ids["bank"]), "direction": "IN", "amount": "3000.00",
            "value_date": "2026-06-20", "payment_type": "SONDERZAHLUNG",
            "owner_profile_id": str(ids["owners"][0]), "period_year": 2026, "period_month": 6})
        assert payment.status_code == 201, payment.text
        assert (await api.post(f"/api/payments/{payment.json()['id']}/book")).status_code == 200
        await create(api, ids, due_date="2026-09-15")
        second = await api.post("/api/dunning/owner", json=body("2026-09-01", "2026-09-30", "2026-09-16"))
        assert second.status_code == 201, second.text
        second = second.json()
        assert (second["level"], second["fee_amount"], second["total_amount"]) == (1, "0.00", "3000.00")


# Two special levies of one owner that fall due in the same month are two items (#666): the item
# key carries the due date. Property 1000 MEA, owner 1 holds 300 of it, so a levy of 10000.00 is
# a share of 3000.00; owner 3 holds 400 (4000.00). Every expected value is written by hand.
LEVY_JUNE = ("2026-06-01", "2026-06-30")


def _unit_of(ids, owner):
    """The unit a levy world's owner notice is made for: the owner's own unit of the fixture, or the one unit of a second WEG."""
    return str(ids["units"][owner]) if "units" in ids else str(ids["unit"])


async def _levy_notice(api, ids, owner, reference_date, expected, *, issue=True):
    """Create an owner notice for the levies, compare (level, fee, total) with the hand-written values."""
    response = await api.post("/api/dunning/owner", json={
        "unit_id": _unit_of(ids, owner), "period_start": LEVY_JUNE[0], "period_end": LEVY_JUNE[1],
        "reference_date": reference_date, "accounting_scope_id": str(ids["scope"])})
    assert response.status_code == 201, response.text
    notice = response.json()
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == expected, notice
    if issue:
        issued = await api.post(f"/api/dunning/{notice['id']}/issue")
        assert issued.status_code == 200, issued.text
    return notice


async def _pay_levy_share(api, ids, owner, amount, value_date, **extra):
    payment = await api.post("/api/payments", json={
        "bank_account_id": str(ids["bank"]), "direction": "IN", "amount": amount, "value_date": value_date,
        "payment_type": "SONDERZAHLUNG", "owner_profile_id": str(ids["owners"][owner]),
        "period_year": 2026, "period_month": 6, **extra})
    assert payment.status_code == 201, payment.text
    assert (await api.post(f"/api/payments/{payment.json()['id']}/book")).status_code == 200
    return payment.json()["id"]


async def _demand_first_levy_twice(api, ids):
    from tests.test_special_levy import create

    await _hold_fees(api, ids["property"], "2.50", "2.50")
    await create(api, ids, due_date="2026-06-05")
    await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
    return await _levy_notice(api, ids, 0, "2026-06-12", (2, "2.50", "3002.50"))


@pytest.mark.asyncio
@pytest.mark.parametrize("payer", [0, 1, 2])
async def test_a_new_levy_due_on_the_paid_levys_day_starts_at_level_one(levy_db, levy_fixture, payer):
    from tests.test_special_levy import client, create

    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    if payer:
        await _make_unit_one_co_owned(levy_db, ids)
    async with client(ids, "actor") as api:
        second = await _demand_first_levy_twice(api, ids)
        frozen = await _issued_letter(api, second)
        assert "_dunning_special_levy_id" not in str(frozen[0])
        await _pay_levy_share(api, ids, payer, "3000.00", "2026-06-20", unit_id=str(ids["units"][0]))
        await create(api, ids, due_date="2026-06-05")
        notice = await _levy_notice(api, ids, 0, "2026-06-28", (1, "0.00", "3000.00"))
        assert [row["open_amount"] for row in notice["included_items"]] == ["3000.00"]
        assert await _issued_letter(api, second) == frozen


@pytest.mark.asyncio
async def test_the_first_levy_keeps_its_level_and_a_combined_notice_counts_once_for_the_second(levy_db, levy_fixture):
    from tests.test_special_levy import client, create

    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await _demand_first_levy_twice(api, ids)
        await _levy_notice(api, ids, 0, "2026-06-13", (3, "2.50", "3002.50"), issue=False)
        await create(api, ids, due_date="2026-06-05")
        combined = await _levy_notice(api, ids, 0, "2026-06-14", (3, "2.50", "6002.50"))
        assert [row["open_amount"] for row in combined["included_items"]] == ["3000.00", "3000.00"]
        await _pay_levy_share(api, ids, 0, "3000.00", "2026-06-20")
        await _levy_notice(api, ids, 0, "2026-06-28", (2, "2.50", "3002.50"))
        await _levy_notice(api, ids, 0, "2026-06-29", (3, "2.50", "3002.50"), issue=False)


@pytest.mark.asyncio
async def test_a_partial_payment_reduces_the_first_of_two_levies_demanded_together(levy_db, levy_fixture):
    from tests.test_special_levy import client, create

    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await _hold_fees(api, ids["property"], "2.50", "2.50")
        for _ in range(2):
            await create(api, ids, due_date="2026-06-05")
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "6000.00"))
        await _pay_levy_share(api, ids, 0, "1000.00", "2026-06-20")
        notice = await _levy_notice(api, ids, 0, "2026-06-28", (2, "2.50", "5002.50"), issue=False)
        assert [row["open_amount"] for row in notice["included_items"]] == ["2000.00", "3000.00"]


@pytest.mark.asyncio
@pytest.mark.parametrize("paid, change, expected, amounts", [
    ("4000.00", None, (1, "0.00", "2000.00"), ["2000.00"]),
    ("4000.00", "unassigned", (1, "0.00", "2000.00"), ["2000.00"]),
    ("3000.00", "floating_refund", (1, "0.00", "3500.00"), ["500.00", "3000.00"]),
    ("3000.00", "refund", (3, "2.50", "3502.50"), ["500.00", "3000.00"]),
    ("3000.00", "reverse", (3, "2.50", "6002.50"), ["3000.00", "3000.00"]),
])
async def test_a_payment_spills_into_the_second_levy_and_a_refund_reopens_the_first(
        levy_db, levy_fixture, paid, change, expected, amounts):
    from tests.test_special_levy import client, create

    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await _demand_first_levy_twice(api, ids)
        await create(api, ids, due_date="2026-06-05")
        no_period = {"period_year": None, "period_month": None}
        payment = await _pay_levy_share(api, ids, 0, paid, "2026-06-20",
                                        **(no_period if change == "unassigned" else {}))
        if change in {"refund", "floating_refund"}:
            await _pay_levy_share(api, ids, 0, "500.00", "2026-06-24", direction="OUT",
                                  **(no_period if change == "floating_refund" else {}))
        if change == "reverse":
            reversal = await api.post(f"/api/payments/{payment}/reverse", json={"note": "returned debit"})
            assert reversal.status_code == 201, reversal.text
        notice = await _levy_notice(api, ids, 0, "2026-06-28", expected, issue=False)
        assert [row["open_amount"] for row in notice["included_items"]] == amounts


@pytest.mark.asyncio
async def test_a_levy_never_demanded_does_not_inherit_the_demands_of_the_other_levy_of_the_month(
        levy_db, levy_fixture):
    """The issue's example: A due 5 June and B due 25 June, 3000.00 each; A reminded twice, then paid."""
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-05")
        await create(api, ids, due_date="2026-06-25")
        # Another owner's two notices for the same levy A are not owner 1's demands.
        await _levy_notice(api, ids, 2, "2026-06-10", (1, "0.00", "4000.00"))
        await _levy_notice(api, ids, 2, "2026-06-12", (2, "0.00", "4000.00"))
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        second = await _levy_notice(api, ids, 0, "2026-06-12", (2, "0.00", "3000.00"))
        frozen = (await api.get(f"/api/dunning/{second['id']}")).json()
        frozen_pdf = (await api.get(f"/api/dunning/{second['id']}/pdf")).content
        await _pay_levy_share(api, ids, 0, "3000.00", "2026-06-20")

        # B was never demanded: level 1, no fee (the old key made it level 3, total 3000.00).
        await _levy_notice(api, ids, 0, "2026-06-28", (1, "0.00", "3000.00"))
        # Now B was demanded once.
        await _levy_notice(api, ids, 0, "2026-06-29", (2, "0.00", "3000.00"), issue=False)

        assert (await api.get(f"/api/dunning/{second['id']}")).json() == frozen
        assert (await api.get(f"/api/dunning/{second['id']}/pdf")).content == frozen_pdf


@pytest.mark.asyncio
async def test_a_levy_demanded_twice_is_level_three_and_a_discarded_draft_counts_nothing(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-05")
        await create(api, ids, due_date="2026-06-25")
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        draft = await _levy_notice(api, ids, 0, "2026-06-11", (2, "0.00", "3000.00"), issue=False)
        assert (await api.delete(f"/api/dunning/{draft['id']}")).status_code == 204
        await _levy_notice(api, ids, 0, "2026-06-12", (2, "0.00", "3000.00"))
        await _levy_notice(api, ids, 0, "2026-06-14", (3, "0.00", "3000.00"))


@pytest.mark.asyncio
async def test_each_levy_keeps_its_own_count_across_reminders_and_a_combined_notice(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await _hold_fees(api, ids["property"], *FEES_5_AND_10)
        for due in ("2026-06-05", "2026-06-25", "2026-06-29"):
            await create(api, ids, due_date=due)
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        await _levy_notice(api, ids, 0, "2026-06-12", (2, "5.00", "3005.00"))
        # A was demanded twice and B never: the combined notice takes A's level 3 and its fee.
        await _levy_notice(api, ids, 0, "2026-06-28", (3, "10.00", "6010.00"))
        await _pay_levy_share(api, ids, 0, "3000.00", "2026-06-29")
        # B was demanded once (in the combined notice, whatever its level), C never: level 2.
        await _levy_notice(api, ids, 0, "2026-06-30", (2, "5.00", "6005.00"))
        # B twice now, C once.
        await _levy_notice(api, ids, 0, "2026-07-01", (3, "10.00", "6010.00"), issue=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("paid, expected", [
    # A keeps 2000.00 open and was demanded once, B never: level 2, 2000.00 + 3000.00 + 5.00.
    ("1000.00", (2, "5.00", "5005.00")),
    # 3000.00 settle A, the remaining 1000.00 reduce B to 2000.00; B was never demanded.
    ("4000.00", (1, "0.00", "2000.00")),
])
async def test_a_part_payment_keeps_the_identity_of_the_levy_it_reduces(levy_db, levy_fixture, paid, expected):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await _hold_fees(api, ids["property"], *FEES_5_AND_10)
        await create(api, ids, due_date="2026-06-05")
        await create(api, ids, due_date="2026-06-25")
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        await _pay_levy_share(api, ids, 0, paid, "2026-06-20")
        await _levy_notice(api, ids, 0, "2026-06-28", expected, issue=False)


@pytest.mark.asyncio
async def test_two_units_of_one_owner_are_two_notices_with_a_level_each(levy_db, levy_fixture):
    """A notice is made for a unit (#1127): the demands of one unit are not the demands of another, whoever holds both."""
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    # Owner 1 holds units 1 and 2 (300 + 300 MEA) from 1 February: every levy of 10000.00 allocates 3000.00 to each unit.
    await levy_db.execute(text("UPDATE ownership_history SET valid_to='2026-02-01' WHERE id=:history"),
                          {"history": ids["histories"][1]})
    await levy_db.execute(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) "
                               "VALUES (:org,:unit,:owner,'2026-02-01')"),
                          {"org": ids["org"], "unit": ids["units"][1], "owner": ids["owners"][0]})
    await levy_db.commit()
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-05")
        await create(api, ids, due_date="2026-06-25")
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        await _levy_notice(api, ids, 0, "2026-06-12", (2, "0.00", "3000.00"))
        # Unit 2 was never demanded although the same owner holds it: level 1, its own 3000.00 and not their 6000.00.
        await _levy_notice(api, ids, 1, "2026-06-12", (1, "0.00", "3000.00"))


async def _make_unit_one_co_owned(levy_db, ids):
    # From 1 February owners 2 and 3 co-own unit 1 (300 MEA) in the ratio 1 : 3 and write to one address.
    await levy_db.execute(text("UPDATE ownership_history SET valid_to='2026-02-01' WHERE id=:history"),
                          {"history": ids["histories"][0]})
    for owner, share in ((ids["owners"][1], 1), (ids["owners"][2], 3)):
        await levy_db.execute(text(
            "INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,mea_share) "
            "VALUES (:org,:unit,:owner,'2026-02-01',:share)"),
            {"org": ids["org"], "unit": ids["units"][0], "owner": owner, "share": share})
    await levy_db.execute(text("UPDATE person SET street='Dachweg 1',zip_code='10115',city='Berlin' WHERE id IN "
                               "(SELECT person_id FROM owner_profile WHERE id=ANY(:owners))"),
                          {"owners": [ids["owners"][1], ids["owners"][2]]})
    await levy_db.commit()


@pytest.mark.asyncio
async def test_co_owners_of_a_levy_are_one_notice_with_one_level(levy_db, levy_fixture):
    """Nobody owes a share (#1051): the unit owes the 3000.00 of its levy once, whoever of the two co-owners pays it, and its
    notice and its level are the unit's."""
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    await _make_unit_one_co_owned(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-05")
        await create(api, ids, due_date="2026-06-25")
        await _levy_notice(api, ids, 0, "2026-06-10", (1, "0.00", "3000.00"))
        await _levy_notice(api, ids, 0, "2026-06-12", (2, "0.00", "3000.00"))
        # Owner 2 also holds unit 2 alone: that unit was never demanded, whatever the co-owned unit 1 was.
        await _levy_notice(api, ids, 1, "2026-06-12", (1, "0.00", "3000.00"))


@pytest.mark.asyncio
async def test_rent_level_survives_a_moved_due_date(rent_world):
    """January rent falls due on 6 January; once the property is in Bavaria (Epiphany) it falls due on 7 January."""
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
        await _escalation_account(api, w, "hidden_property")
        await _notice(api, w, lease, JANUARY, (1, "0.00", "700.00"))
        await _notice(api, w, lease, JANUARY_AGAIN, (2, "2.50", "702.50"))
        moved = await api.put(f"/api/properties/{w['hidden_property']}", json={"federal_state": "BY"})
        assert moved.status_code == 200, moved.text
        # The same January rent, demanded twice: level 3, not a first demand because its due date moved.
        await _notice(api, w, lease, JANUARY_THIRD, (3, "2.50", "702.50"), issue=False)


@pytest.mark.asyncio
async def test_hausgeld_level_survives_a_moved_due_date(ownership_world):
    """Hausgeld of 400.00 per month, due on the 6th: 6 January, 7 January once the property is in Bavaria."""
    from tests.financial_coverage_helpers import attest_fixture
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    async with ownership_client(w) as api:
        await create_owner(api, w)
        plan = await api.post("/api/economic-plans", json={
            "property_id": w["property"], "plan_year": 2026, "period_start": "2026-01-01",
            "period_end": "2026-12-31", "monthly_due_day": 6})
        assert plan.status_code == 201, plan.text
        plan = plan.json()["id"]
        values = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
                  "planned_amount": "4800.00", "cost_group": "NICHT_UMLAGEFAEHIG"}],
                  "reserve_contribution_total": "0.00"}
        await attest_fixture(api, "economic_plan", plan, values)
        finalized = await api.post(f"/api/economic-plans/{plan}/finalize", json=values)
        assert finalized.status_code == 200, finalized.text

        async def notice(reference_date, expected, *, issue=True):
            response = await api.post("/api/dunning/owner", json={
                "unit_id": w["unit"], "economic_plan_id": plan, "period_start": "2026-01-01",
                "period_end": "2026-01-31", "reference_date": reference_date})
            assert response.status_code == 201, response.text
            created = response.json()
            assert (created["level"], created["fee_amount"], created["total_amount"]) == expected, created
            assert [(row["period_month"], row["due_date"]) for row in created["included_items"]] == [
                (1, expected_due[0])]
            if issue:
                assert (await api.post(f"/api/dunning/{created['id']}/issue")).status_code == 200

        expected_due = ["2026-01-06"]
        await notice("2026-02-20", (1, "0.00", "400.00"))
        await notice("2026-03-05", (2, "0.00", "400.00"))
        moved = await api.put(f"/api/properties/{w['property']}", json={"federal_state": "BY"})
        assert moved.status_code == 200, moved.text
        expected_due[0] = "2026-01-07"
        await notice("2026-03-20", (3, "0.00", "400.00"), issue=False)


async def _insert_issued_notice(db, w, lease, items, *, level=1):
    import json
    from app.models.dunning_notice import LEASE_SOURCE_KEY

    items = [dict(item) for item in items]
    items[0][LEASE_SOURCE_KEY] = lease
    await db.execute(text(_insert_dunning_sql()), {
        "id": str(uuid.uuid4()), "org": str(w["org"]), "tenant": str(w["tenant"]), "owner": None,
        "level": level, "issue_date": date(2026, 6, 30), "due_date": date(2026, 7, 14),
        "principal": "1.00", "fee": "0.00", "total": "1.00", "items": json.dumps(items), "status": "issued",
        "issued_at": datetime(2026, 6, 30, 10, 0, tzinfo=_tz.utc), "issued_by": str(w["admin"])})


def _stored(payment_type, month, due=None, *, year=2026, **extra):
    row = {"period_year": year, "period_month": month, "payment_type": payment_type,
           "soll": "1.00", "ist": "0.00", "open_amount": "1.00", **extra}
    if due is not None:
        row["due_date"] = due
    return row


def _key(payment_type, month, due=None, *, year=2026, **extra):
    """The key the engine builds for an overdue item of this type, period and due date."""
    from app.engine.dunning import OverdueItem, item_key

    return item_key(OverdueItem(year, month, payment_type, Decimal("1.00"), Decimal("0.00"), Decimal("1.00"),
                                due_date=date.fromisoformat(due) if due is not None else None, **extra))


@pytest.mark.asyncio
async def test_demands_count_per_due_date_and_an_old_item_without_one_counts_for_its_whole_month(
        rent_world, rent_db):
    from app.core.db import get_tenant_session
    from app.repositories.dunning_notice_repo import DunningNoticeRepository

    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
    await _set_org(rent_db, w["org"])
    first, second = uuid.uuid4(), uuid.uuid4()
    due = "2026-08-05"
    a = _stored("SONDERZAHLUNG", 8, due, _dunning_special_levy_id=str(first))
    b = _stored("SONDERZAHLUNG", 8, due, _dunning_special_levy_id=str(second))
    # Levy A (due 5 June) demanded in two notices, levy B (due 25 June) with a Hausgeld instalment in a
    # third, and a July item stored before items carried a due date.
    for items in (
        [_stored("SONDERZAHLUNG", 6, "2026-06-05")],
        [_stored("SONDERZAHLUNG", 6, "2026-06-05")],
        [_stored("SONDERZAHLUNG", 6, "2026-06-25"), _stored("HAUSGELD_VORSCHUSS", 6, "2026-06-03")],
        [_stored("SONDERZAHLUNG", 7)],
        [_stored("SONDERZAHLUNG", 8, due)],
        [_stored("SONDERZAHLUNG", 8)],
        [_stored("SONDERZAHLUNG", 8, "2026-08-25")],
        [a],
        [a, b],
        [_stored("SONDERZAHLUNG", None, "2026-01-01", year=0)],
        [_stored("SONDERZAHLUNG", None, "2026-03-10", year=None)],
        [_stored("KALTMIETE", 1, "2026-01-06")],
    ):
        await _insert_issued_notice(rent_db, w, lease, items)
    await rent_db.commit()

    scope = {"tenant_profile_id": w["tenant"], "lease_id": uuid.UUID(lease), "scope_id": None}
    async with get_tenant_session(w["org"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["admin"])})
        repo = DunningNoticeRepository(db, w["org"])

        async def count(*keys):
            return await repo.highest_item_demand_count(item_keys=list(keys), **scope)

        assert await count(_key("SONDERZAHLUNG", 6, "2026-06-05")) == 2
        assert await count(_key("SONDERZAHLUNG", 6, "2026-06-25")) == 1
        assert await count(_key("SONDERZAHLUNG", 6, "2026-06-15")) == 0
        assert await count(_key("SONDERZAHLUNG", 6, "2026-06-05"), _key("SONDERZAHLUNG", 6, "2026-06-25")) == 2
        # An item without a due date of its own matches every item of its month and type, as before.
        assert await count(_key("SONDERZAHLUNG", 6)) == 3
        # An old item without a due date counts for each due date of its month.
        assert await count(_key("SONDERZAHLUNG", 7, "2026-07-10")) == 1
        assert await count(_key("SONDERZAHLUNG", 7, "2026-07-20")) == 1
        # Both levies inherit the two unreferenced notices. The combined notice counts once for each.
        key_a = _key("SONDERZAHLUNG", 8, due, special_levy_id=first)
        key_b = _key("SONDERZAHLUNG", 8, due, special_levy_id=second)
        assert key_a["_dunning_special_levy_id"] == str(first)
        assert await count(key_a) == 4
        assert await count(key_b) == 3
        assert await count(key_a, key_b) == 4
        assert await count(_key("SONDERZAHLUNG", 8, due, special_levy_id=uuid.uuid4())) == 2
        assert await count(_key("SONDERZAHLUNG", 8, due)) == 4
        # An item without a year or month and without a due date is matched on its null month, whatever date it stored.
        assert await count(_key("SONDERZAHLUNG", None, year=0)) == 1
        assert await count(_key("SONDERZAHLUNG", None, year=0), _key("SONDERZAHLUNG", 7, "2026-07-10")) == 1
        # An item without a year is due on its value date (#1187): a notice that demands it for that day counts what was demanded
        # for that day, never the refund of another day. The row of the old rule stored the year 0 with the first of the year it
        # was made in as its date; a refund of the new rule (no year at all) never matches it, not even one valued on that very
        # day, so a refund the old rule demanded starts again at the first level. A row of the new rule matches only its own day.
        assert await count(_key("SONDERZAHLUNG", None, "2026-01-01", year=None)) == 0
        assert await count(_key("SONDERZAHLUNG", None, "2026-03-10", year=None)) == 1
        assert await count(_key("SONDERZAHLUNG", None, "2026-03-11", year=None)) == 0
        # Another payment type of the same month is another item. A monthly obligation has one item per
        # month and type: it counts whatever due date it was stored with, and a moved due date changes nothing.
        assert await count(_key("HAUSGELD_VORSCHUSS", 6, "2026-06-03")) == 1
        assert await count(_key("HAUSGELD_VORSCHUSS", 6, "2026-06-04")) == 1
        assert await count(_key("KALTMIETE", 1, "2026-01-07")) == 1
        assert await count(_key("KALTMIETE", 6, "2026-06-03")) == 0


@pytest.mark.asyncio
async def test_the_heating_advance_counts_a_demand_made_inside_the_joint_advance_item(rent_world, rent_db):
    from app.core.db import get_tenant_session
    from app.repositories.dunning_notice_repo import DunningNoticeRepository

    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, "hidden_property", "Esc 1")
    await _set_org(rent_db, w["org"])
    # April: operating and heating advance demanded as one joint item. May: the operating advance alone.
    await _insert_issued_notice(rent_db, w, lease, [
        _stored("NK_VORAUSZAHLUNG", 4, "2026-04-07", combined_advance=True, soll="240.00")])
    await _insert_issued_notice(rent_db, w, lease, [_stored("NK_VORAUSZAHLUNG", 5, "2026-05-07")])
    await rent_db.commit()

    scope = {"tenant_profile_id": w["tenant"], "lease_id": uuid.UUID(lease), "scope_id": None}
    async with get_tenant_session(w["org"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["admin"])})
        repo = DunningNoticeRepository(db, w["org"])

        async def count(*keys):
            return await repo.highest_item_demand_count(item_keys=list(keys), **scope)

        # After the joint receipt is reversed, the heating advance of April is its own item again, demanded once.
        assert await count(_key("HK_VORAUSZAHLUNG", 4, "2026-04-07")) == 1
        assert await count(_key("NK_VORAUSZAHLUNG", 4, "2026-04-07")) == 1
        # Not another month, and an operating advance demanded alone is no heating demand.
        assert await count(_key("HK_VORAUSZAHLUNG", 5, "2026-05-07")) == 0
        assert await count(_key("NK_VORAUSZAHLUNG", 5, "2026-05-07")) == 1


@pytest.mark.asyncio
async def test_notice_without_lease_link_still_escalates_the_same_arrears(isolated_batch_seed, rent_db):
    client, seed = isolated_batch_seed
    await _set_org(rent_db, seed["org_a_id"])
    await TestDunningImmutability()._insert_issued(rent_db, seed)
    await rent_db.commit()
    body = TestT35Interest.tenant_body(seed)
    del body["override_fee"]
    response = await client.post("/api/dunning/tenant", json=body)
    assert response.status_code == 201, response.text
    notice = response.json()
    assert (notice["level"], notice["fee_amount"]) == (2, "2.50")


@pytest.mark.asyncio
async def test_notice_without_lease_link_does_not_escalate_other_months_of_another_lease(
        isolated_batch_seed, rent_db):
    client, seed = isolated_batch_seed
    unit = await client.post("/api/units", json={
        "property_id": str(seed["prop_m7"]), "number": "M7-3", "usage_type": "WOHNUNG"})
    assert unit.status_code == 201, unit.text
    lease = await client.post("/api/leases", json={
        "unit_id": unit.json()["id"], "tenant_profile_id": str(seed["tenant_m7"]),
        "valid_from": "2025-01-01", "base_rent": "550.00", "advance_payment": "50.00"})
    assert lease.status_code == 201, lease.text
    await _set_org(rent_db, seed["org_a_id"])
    await TestDunningImmutability()._insert_issued(rent_db, seed)
    await rent_db.commit()
    body = TestT35Interest.tenant_body(
        seed, lease_agreement_id=lease.json()["id"],
        period_start="2025-04-01", period_end="2025-04-30", reference_date="2025-05-31")
    del body["override_fee"]
    response = await client.post("/api/dunning/tenant", json=body)
    assert response.status_code == 201, response.text
    notice = response.json()
    assert (notice["level"], notice["fee_amount"]) == (1, "0.00")


# ===========================================================================
# An owner's notice in one WEG never counts in another WEG (#616)
# ===========================================================================
# Owner 1 of the levy fixture holds 300 of the 1000 MEA of WEG A, so a levy of 10000.00 there is a
# share of 3000.00. The second WEG B has one unit of 1000 MEA, so a levy of 7000.00 there is
# 7000.00 for its only owner. Both levies fall due on 15 June, so the item key (type, month, due date)
# is the same in both WEGs. The organization's fees are the tenants'; these WEGs hold no fee, so every owner notice
# carries 0.00 and its total is its principal (#1054).
async def _second_weg(levy_db, ids, holders):
    """A second WEG of the organization: own property, scope, bank account and levy resolution, with one
    unit of 1000 MEA held by the (owner index, share) pairs of holders."""
    from tests.test_scope_grants import scope_fixture, bind

    other = await scope_fixture(levy_db, {
        "org_a_id": ids["org"], "user_a_admin_id": ids["actor"], "user_a_clerk_id": ids["clerk"]})
    await bind(levy_db, other)
    other.update(owners=ids["owners"], unit=uuid.uuid4(), meeting=uuid.uuid4(), resolution=uuid.uuid4())
    await levy_db.execute(text(
        "INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status) "
        "VALUES (:meeting,:org,:property,'2026-05-15','','ORDENTLICH','HELD')"), other)
    await levy_db.execute(text(
        "INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result) "
        "VALUES (:resolution,:org,:meeting,'Second WEG levy',1,0,0,'ANGENOMMEN')"), other)
    await levy_db.execute(text(
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) "
        "VALUES (:unit,:org,:property,'B1','WOHNUNG',1000)"), other)
    for owner, share in holders:
        await levy_db.execute(text(
            "INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,mea_share) "
            "VALUES (:org,:unit,:owner,'2024-01-01',:share)"),
            {"org": other["org"], "unit": other["unit"], "owner": ids["owners"][owner], "share": share})
    await levy_db.commit()
    await _grant_levy_actor(levy_db, other)
    return other


async def _weg_notice(api, ids, owner, reference_date, expected, *, period=LEVY_JUNE, issue=True):
    """Create an owner notice for the levies of one WEG, compare (level, fee, total) with the hand-written values."""
    response = await api.post("/api/dunning/owner", json={
        "unit_id": _unit_of(ids, owner), "period_start": period[0], "period_end": period[1],
        "reference_date": reference_date, "accounting_scope_id": str(ids["scope"])})
    assert response.status_code == 201, response.text
    notice = response.json()
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == expected, notice
    if issue:
        issued = await api.post(f"/api/dunning/{notice['id']}/issue")
        assert issued.status_code == 200, issued.text
    return notice


def _stored_property(notice):
    """The property a stored owner notice belongs to: the one of its unit (#1127). It stores no property in its items."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    assert not [key for row in notice["included_items"] for key in row if key.startswith("_dunning")]
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT u.property_id::text, n.included_items->0->>'_dunning_property_id' FROM dunning_notice n "
                    "JOIN unit u ON u.id=n.unit_id AND u.organization_id=n.organization_id WHERE n.id=%s",
                    (notice["id"],))
        property_id, stored = cur.fetchone()
        assert stored is None
        return property_id


async def _issued_letter(api, notice):
    """The stored notice and its PDF bytes: what an issued notice must keep forever."""
    return ((await api.get(f"/api/dunning/{notice['id']}")).json(),
            (await api.get(f"/api/dunning/{notice['id']}/pdf")).content)


@pytest.mark.asyncio
async def test_an_owner_notice_in_one_weg_never_raises_the_level_of_a_notice_in_another_weg(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    other = await _second_weg(levy_db, ids, [(0, 1)])
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, other, due_date="2026-06-15", amount="7000.00")
        first_a = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        # B was never demanded: level 1 without a fee (level 2 with 2.50 before: A's notice counted for B).
        first_b = await _weg_notice(api, other, 0, "2026-06-16", (1, "0.00", "7000.00"))
        assert (_stored_property(first_a), _stored_property(first_b)) == (str(ids["property"]), str(other["property"]))
        letters = [await _issued_letter(api, first_a), await _issued_letter(api, first_b)]
        # A was demanded once, whatever happened in B (level 3 before: B's notice counted for A) ...
        await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"))
        # ... and B was demanded once (A's two notices do not count).
        await _weg_notice(api, other, 0, "2026-06-18", (2, "0.00", "7000.00"), issue=False)
        assert [await _issued_letter(api, first_a), await _issued_letter(api, first_b)] == letters


@pytest.mark.asyncio
async def test_a_paid_levy_in_one_weg_and_a_part_payment_in_the_other_keep_their_own_levels(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    other = await _second_weg(levy_db, ids, [(0, 1)])
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, other, due_date="2026-06-15", amount="7000.00")
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"))
        await _pay_levy_share(api, ids, 0, "3000.00", "2026-06-20")
        # A is paid; its two demands are not B's: level 1, the whole 7000.00 (level 3 with 7002.50 before).
        await _weg_notice(api, other, 0, "2026-06-28", (1, "0.00", "7000.00"))
        # 2000.00 of B are paid: the remaining 5000.00 are the same item, demanded once.
        await _pay_levy_share(api, other, 0, "2000.00", "2026-06-29")
        await _weg_notice(api, other, 0, "2026-06-30", (2, "0.00", "5000.00"), issue=False)


@pytest.mark.asyncio
async def test_a_combined_notice_counts_only_the_demands_of_its_own_weg(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    other = await _second_weg(levy_db, ids, [(0, 1)])
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, ids, due_date="2026-07-15")
        await create(api, other, due_date="2026-06-15", amount="7000.00")
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        await _weg_notice(api, other, 0, "2026-06-16", (1, "0.00", "7000.00"))
        # June of A was demanded once, July never: level 2 for both (level 3 before: B's June notice counted).
        await _weg_notice(api, ids, 0, "2026-07-20", (2, "0.00", "6000.00"),
                          period=("2026-06-01", "2026-07-31"), issue=False)


@pytest.mark.asyncio
async def test_two_units_of_an_owner_in_one_weg_are_two_notices_next_to_another_weg(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    # Owner 1 holds units 1 and 2 (300 + 300 MEA) of WEG A from 1 February: a levy of 10000.00 is 3000.00 for each unit.
    await levy_db.execute(text("UPDATE ownership_history SET valid_to='2026-02-01' WHERE id=:history"),
                          {"history": ids["histories"][1]})
    await levy_db.execute(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) "
                               "VALUES (:org,:unit,:owner,'2026-02-01')"),
                          {"org": ids["org"], "unit": ids["units"][1], "owner": ids["owners"][0]})
    await levy_db.commit()
    other = await _second_weg(levy_db, ids, [(0, 1)])
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, other, due_date="2026-06-15", amount="7000.00")
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        await _weg_notice(api, ids, 1, "2026-06-16", (1, "0.00", "3000.00"))
        await _weg_notice(api, other, 0, "2026-06-16", (1, "0.00", "7000.00"))
        await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"), issue=False)


@pytest.mark.asyncio
async def test_co_owners_of_a_unit_are_one_notice_with_one_level_in_each_weg(levy_db, levy_fixture):
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    # Owners 0 and 1 co-own the unit of WEG B in the ratio 1 : 3 and write to one address; the unit owes the whole levy of
    # 8000.00 once. Owner 1 also holds unit 2 (300 of 1000 MEA) of WEG A: 3000.00 of a levy of 10000.00.
    other = await _second_weg(levy_db, ids, [(0, 1), (1, 3)])
    await levy_db.execute(text("UPDATE person SET street='Dachweg 1',zip_code='10115',city='Berlin' WHERE id IN "
                               "(SELECT person_id FROM owner_profile WHERE id=ANY(:owners))"),
                          {"owners": [ids["owners"][0], ids["owners"][1]]})
    await levy_db.commit()
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, other, due_date="2026-06-15", amount="8000.00")
        await _weg_notice(api, ids, 1, "2026-06-16", (1, "0.00", "3000.00"))
        await _weg_notice(api, ids, 1, "2026-06-17", (2, "0.00", "3000.00"))
        # Unit 2 of A was demanded twice, the co-owned unit of B never: level 1 over the whole 8000.00, then level 2.
        await _weg_notice(api, other, 1, "2026-06-18", (1, "0.00", "8000.00"))
        await _weg_notice(api, other, 0, "2026-06-19", (2, "0.00", "8000.00"), issue=False)


def _add_second_weg(w):
    """A second WEG property with one unit of 1000 MEA in the organization of ownership_world."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    ids = {"property_b": str(uuid.uuid4()), "unit_b": str(uuid.uuid4())}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO property(id,organization_id,name,management_type) VALUES (%s,%s,'T26 second WEG','WEG')",
                    (ids["property_b"], str(w["org_a_id"])))
        cur.execute("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            VALUES (%s,%s,%s,'1','WOHNUNG',100,100,1000)""", (ids["unit_b"], str(w["org_a_id"]), ids["property_b"]))
    return ids


async def _finalized_hausgeld_plan(api, property_id, yearly):
    """A finalized 2026 plan whose only owner pays yearly / 12 a month, due on the 6th."""
    from tests.financial_coverage_helpers import attest_fixture

    plan = await api.post("/api/economic-plans", json={
        "property_id": property_id, "plan_year": 2026, "period_start": "2026-01-01",
        "period_end": "2026-12-31", "monthly_due_day": 6})
    assert plan.status_code == 201, plan.text
    plan = plan.json()["id"]
    values = {"planned_costs": [{"category_code": "WEG_VERWALTERKOSTEN", "label": "Annual cost",
              "planned_amount": yearly, "cost_group": "NICHT_UMLAGEFAEHIG"}],
              "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", plan, values)
    finalized = await api.post(f"/api/economic-plans/{plan}/finalize", json=values)
    assert finalized.status_code == 200, finalized.text
    return plan


IBAN_A, IBAN_B = "DE02200505501015871393", "DE22302501010002042407"


def _insert_account(w, property_id, iban):
    """A current account of the property in the organization of ownership_world."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    account = str(uuid.uuid4())
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban)
            VALUES (%s,%s,%s,'LAUFEND','T26 account',%s)""", (account, str(w["org_a_id"]), property_id, iban))
    return account


def _insert_owner_payment(w, account, property_id, direction, amount):
    """A booked payment (IN = receipt, OUT = refund) on the Hausgeld of March 2026 of the owner, on an account of
    the property; returns its id."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    payment = str(uuid.uuid4())
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO payment(id,organization_id,bank_account_id,property_id,direction,amount,value_date,
            payment_type,owner_profile_id,period_year,period_month,status,booked_at,booked_by)
            VALUES (%s,%s,%s,%s,%s,%s,'2026-03-10','HAUSGELD_VORSCHUSS',%s,2026,3,'booked',now(),%s)""",
                    (payment, str(w["org_a_id"]), account, property_id, direction, amount, w["seller"],
                     str(w["user_a_admin_id"])))
    return payment


def _insert_owner_refund(w, property_id, iban):
    """A booked refund (OUT) of 100.00 on the Hausgeld of March 2026 of the owner, on a new account of the property.
    Without a charge the statement shows it as an open item of 100.00."""
    _insert_owner_payment(w, _insert_account(w, property_id, iban), property_id, "OUT", "100.00")


MARCH_NOTICE = {"period_start": "2026-03-01", "period_end": "2026-03-31", "reference_date": "2026-03-20"}


@pytest.mark.asyncio
async def test_a_notice_without_scope_and_plan_takes_the_property_of_the_payments_it_consists_of(ownership_world):
    """No plan and no scope: the only open item is a refund of 100.00 booked in WEG A. The notice takes WEG A from
    that payment, so the first notice of WEG B for the same month is level 1 (level 2 with 2.50 before: the refund's
    notice stored no property and counted for every property)."""
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    _insert_owner_refund(w, w["property"], "DE02200505501015871393")
    async with ownership_client(w) as api:
        await create_owner(api, w)
        await create_owner(api, {**w, "unit": second["unit_b"]})
        plan_b = await _finalized_hausgeld_plan(api, second["property_b"], "2400.00")
        refund = await api.post("/api/dunning/owner", json={"unit_id": w["unit"], **MARCH_NOTICE})
        assert refund.status_code == 201, refund.text
        refund = refund.json()
        assert (refund["level"], refund["fee_amount"], refund["total_amount"]) == (1, "0.00", "100.00"), refund
        assert _stored_property(refund) == w["property"]
        assert (await api.post(f"/api/dunning/{refund['id']}/issue")).status_code == 200
        other = await api.post("/api/dunning/owner", json={
            "unit_id": second["unit_b"], "economic_plan_id": plan_b, **MARCH_NOTICE})
        assert other.status_code == 201, other.text
        # The refund of WEG A is not part of the notice of WEG B: its Hausgeld of March is demanded as it is, 200.00
        # (300.00 before #675: the refund lowered the Ist of WEG B).
        assert (other.json()["level"], other.json()["fee_amount"], other.json()["total_amount"]) == (
            1, "0.00", "200.00"), other.json()
        assert _stored_property(other.json()) == second["property_b"]


@pytest.mark.asyncio
async def test_a_hausgeld_notice_in_one_weg_never_raises_the_level_of_a_notice_in_another_weg(ownership_world):
    """The issue's case: one owner, a unit and a finalized plan in each of two WEGs, March 2026 unpaid in both."""
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    async with ownership_client(w) as api:
        await create_owner(api, w)
        await create_owner(api, {**w, "unit": second["unit_b"]})
        # Hausgeld of March: 4800.00 / 12 = 400.00 in WEG A, 2400.00 / 12 = 200.00 in WEG B.
        plans = {"a": await _finalized_hausgeld_plan(api, w["property"], "4800.00"),
                 "b": await _finalized_hausgeld_plan(api, second["property_b"], "2400.00")}

        async def notice(weg, reference_date, expected, *, issue=True):
            response = await api.post("/api/dunning/owner", json={
                "unit_id": {"a": w["unit"], "b": second["unit_b"]}[weg], "economic_plan_id": plans[weg],
                "period_start": "2026-03-01",
                "period_end": "2026-03-31", "reference_date": reference_date})
            assert response.status_code == 201, response.text
            created = response.json()
            assert (created["level"], created["fee_amount"], created["total_amount"]) == expected, created
            if issue:
                assert (await api.post(f"/api/dunning/{created['id']}/issue")).status_code == 200
            return created

        first_a = await notice("a", "2026-03-20", (1, "0.00", "400.00"))
        # The first notice of WEG B is a Zahlungserinnerung without a fee (level 2 with 2.50 before).
        first_b = await notice("b", "2026-03-20", (1, "0.00", "200.00"))
        assert (_stored_property(first_a), _stored_property(first_b)) == (w["property"], second["property_b"])
        letters = [await _issued_letter(api, first_a), await _issued_letter(api, first_b)]
        # The same arrears in the same WEG still escalate, and B's notice does not count for A (level 3 before).
        await notice("a", "2026-03-25", (2, "0.00", "400.00"))
        await notice("b", "2026-03-26", (2, "0.00", "200.00"), issue=False)
        assert [await _issued_letter(api, first_a), await _issued_letter(api, first_b)] == letters


@pytest.mark.asyncio
async def test_demands_count_per_property_and_an_old_notice_without_one_counts_for_every_property(
        ownership_world, rent_db):
    import json
    from app.core.db import get_tenant_session
    from app.models.dunning_notice import PROPERTY_SOURCE_KEY
    from app.repositories.dunning_notice_repo import DunningNoticeRepository

    w = ownership_world
    property_a, property_b, property_c = w["property"], str(uuid.uuid4()), str(uuid.uuid4())
    await _set_org(rent_db, w["org_a_id"])
    # The Hausgeld of March demanded in three issued notices: one stored before notices carried their property,
    # one of WEG A and one of WEG B.
    for linked in (None, property_a, property_b):
        items = [_stored("HAUSGELD_VORSCHUSS", 3, "2026-03-06")]
        if linked is not None:
            items[0][PROPERTY_SOURCE_KEY] = linked
        await rent_db.execute(text(_insert_dunning_sql()), {
            "id": str(uuid.uuid4()), "org": str(w["org_a_id"]), "tenant": None, "owner": w["seller"],
            "level": 1, "issue_date": date(2026, 3, 20), "due_date": date(2026, 4, 3),
            "principal": "1.00", "fee": "0.00", "total": "1.00", "items": json.dumps(items),
            "status": "issued", "issued_at": datetime(2026, 3, 20, 10, 0, tzinfo=_tz.utc),
            "issued_by": str(w["user_a_admin_id"])})
    await rent_db.commit()

    key = _key("HAUSGELD_VORSCHUSS", 3, "2026-03-06")
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
                         {"actor": str(w["user_a_admin_id"])})
        repo = DunningNoticeRepository(db, w["org_a_id"])

        async def count(property_id):
            return await repo.highest_item_demand_count(
                item_keys=[key], owner_profile_id=uuid.UUID(w["seller"]),
                property_id=uuid.UUID(property_id) if property_id is not None else None)

        # A property sees the notices of its own WEG and the old one: two each; a third WEG only the old one.
        assert await count(property_a) == 2
        assert await count(property_b) == 2
        assert await count(property_c) == 1
        # Without a property (a notice whose items belong to several WEGs) everything counts, as before.
        assert await count(None) == 3
        # Another owner of the same organization has none of them.
        assert await repo.highest_item_demand_count(
            item_keys=[key], owner_profile_id=uuid.UUID(w["buyer"]), property_id=uuid.UUID(property_a)) == 0
    # Another organization never counts the notices of this one, whatever owner and property it names.
    async with get_tenant_session(w["org_b_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"),
                         {"actor": str(w["user_b_admin_id"])})
        repo = DunningNoticeRepository(db, w["org_b_id"])
        assert await repo.highest_item_demand_count(
            item_keys=[key], owner_profile_id=uuid.UUID(w["seller"]), property_id=uuid.UUID(property_a)) == 0


async def _march_statement(api, w, plan, *units):
    """The Hausgeld accounts of March 2026 of the seller's units under a plan: their summed balance and the open amount
    of each item (the unit account is one claim per unit, #1125)."""
    balance, opened = Decimal("0.00"), []
    for unit in units:
        response = await api.get(f"/api/payments/mietkonto/unit/{unit}", params={
            "period_start": "2026-03-01", "period_end": "2026-03-31", "economic_plan_id": plan})
        assert response.status_code == 200, response.text
        balance += Decimal(response.json()["balance"])
        opened += [row["open_amount"] for row in response.json()["open_items"]]
    return str(balance), opened


async def _march_notice(api, w, plan, unit=None):
    return await api.post("/api/dunning/owner", json={
        "unit_id": unit or w["unit"], "economic_plan_id": plan, **MARCH_NOTICE})


@pytest.mark.asyncio
async def test_a_payment_for_one_weg_never_reduces_the_hausgeld_demanded_in_another_weg(ownership_world):
    """The issue's case: Hausgeld of March 400.00 in WEG A and 200.00 in WEG B, no Abrechnungskreis, and a receipt of
    400.00 booked for WEG A. The notice of WEG B demands its own 200.00 and so does the owner statement of WEG B (the
    receipt made WEG B overpaid, -200.00, and the notice refused, before #675)."""
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    _insert_owner_payment(w, _insert_account(w, w["property"], IBAN_A), w["property"], "IN", "400.00")
    async with ownership_client(w) as api:
        await create_owner(api, w)
        await create_owner(api, {**w, "unit": second["unit_b"]})
        plans = {"a": await _finalized_hausgeld_plan(api, w["property"], "4800.00"),
                 "b": await _finalized_hausgeld_plan(api, second["property_b"], "2400.00")}
        assert await _march_statement(api, w, plans["b"], second["unit_b"]) == ("200.00", ["200.00"])
        notice = await _march_notice(api, w, plans["b"], second["unit_b"])
        assert notice.status_code == 201, notice.text
        created = notice.json()
        assert (created["level"], created["fee_amount"], created["principal_amount"],
                created["total_amount"]) == (1, "0.00", "200.00", "200.00"), created
        assert _stored_property(created) == second["property_b"]
        # WEG A is paid in full: nothing open in its statement, nothing to demand.
        assert await _march_statement(api, w, plans["a"], w["unit"]) == ("0.00", ["0.00"])
        paid = await _march_notice(api, w, plans["a"])
        assert paid.status_code == 422, paid.text
        assert paid.json()["detail"] == (
            "Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen Beträge.")


@pytest.mark.asyncio
async def test_a_notice_counts_only_the_booked_payments_of_its_own_weg(ownership_world):
    """Part payment, refund and reversal around the issue's case. WEG A: receipt 400.00 and refund 100.00. WEG B
    (Hausgeld 200.00): a part payment of 150.00 and a receipt of 200.00 that is reversed (its Storno is a payment of
    WEG B as well). Only the 150.00 of WEG B count, so 50.00 are open there."""
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    account_a = _insert_account(w, w["property"], IBAN_A)
    account_b = _insert_account(w, second["property_b"], IBAN_B)
    _insert_owner_payment(w, account_a, w["property"], "IN", "400.00")
    _insert_owner_payment(w, account_a, w["property"], "OUT", "100.00")
    _insert_owner_payment(w, account_b, second["property_b"], "IN", "150.00")
    reversed_receipt = _insert_owner_payment(w, account_b, second["property_b"], "IN", "200.00")
    async with ownership_client(w) as api:
        await create_owner(api, w)
        await create_owner(api, {**w, "unit": second["unit_b"]})
        plan_b = await _finalized_hausgeld_plan(api, second["property_b"], "2400.00")
        reversal = await api.post(f"/api/payments/{reversed_receipt}/reverse", json={"note": "returned debit"})
        assert reversal.status_code == 201, reversal.text
        assert await _march_statement(api, w, plan_b, second["unit_b"]) == ("50.00", ["50.00"])
        notice = await _march_notice(api, w, plan_b, second["unit_b"])
        assert notice.status_code == 201, notice.text
        created = notice.json()
        assert (created["level"], created["fee_amount"], created["total_amount"]) == (1, "0.00", "50.00"), created
        assert _stored_property(created) == second["property_b"]


@pytest.mark.asyncio
async def test_two_units_of_the_owner_in_one_weg_are_two_notices_whatever_was_paid_in_another_weg(ownership_world):
    """The owner holds both units of WEG B (Hausgeld 2400.00 a year, so 100.00 a month per unit over the two lines) and has
    paid 400.00 for WEG A: one account and one notice per unit (#1127), each demanding the 100.00 of its own unit."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    unit_b2 = str(uuid.uuid4())
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            VALUES (%s,%s,%s,'2','WOHNUNG',100,100,1000)""", (unit_b2, str(w["org_a_id"]), second["property_b"]))
    _insert_owner_payment(w, _insert_account(w, w["property"], IBAN_A), w["property"], "IN", "400.00")
    async with ownership_client(w) as api:
        for unit in (second["unit_b"], unit_b2):
            await create_owner(api, {**w, "unit": unit})
        plan_b = await _finalized_hausgeld_plan(api, second["property_b"], "2400.00")
        # Each of the two units owes 100.00 a month: two accounts, two notices, never their 200.00 as one demand.
        assert await _march_statement(api, w, plan_b, second["unit_b"], unit_b2) == ("200.00", ["100.00", "100.00"])
        for unit in (second["unit_b"], unit_b2):
            notice = await _march_notice(api, w, plan_b, unit)
            assert notice.status_code == 201, notice.text
            created = notice.json()
            assert (created["level"], created["fee_amount"], created["total_amount"]) == (1, "0.00", "100.00"), created
            assert created["unit_id"] == unit


@pytest.mark.asyncio
async def test_a_refund_booked_in_another_weg_is_not_part_of_a_notice_with_a_plan_of_this_weg(ownership_world):
    """The case of review round 2 of #674: no scope, a draft plan of WEG A for 2027, a refund of 100.00 on the Hausgeld
    of March 2026 booked for WEG B, and one earlier issued notice of March in A. A notice with the plan of A has no
    item of A: it is refused (level 2 with 2.50 and 102.50, attributed to A, before #675). The notice for B is the
    first one there: level 1 without a fee over 100.00."""
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    second = _add_second_weg(w)
    async with ownership_client(w) as api:
        await create_owner(api, w)
        await create_owner(api, {**w, "unit": second["unit_b"]})
        plan_2026 = await _finalized_hausgeld_plan(api, w["property"], "4800.00")
        earlier = await _march_notice(api, w, plan_2026)
        assert earlier.status_code == 201, earlier.text
        assert (earlier.json()["level"], earlier.json()["total_amount"]) == (1, "400.00"), earlier.json()
        assert (await api.post(f"/api/dunning/{earlier.json()['id']}/issue")).status_code == 200
        draft_2027 = await api.post("/api/economic-plans", json={
            "property_id": w["property"], "plan_year": 2027, "period_start": "2027-01-01",
            "period_end": "2027-12-31", "monthly_due_day": 6})
        assert draft_2027.status_code == 201, draft_2027.text
        _insert_owner_refund(w, second["property_b"], IBAN_B)

        refused = await _march_notice(api, w, draft_2027.json()["id"], w["unit"])
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == (
            "Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen Beträge.")

        other = await api.post("/api/dunning/owner", json={"unit_id": second["unit_b"], **MARCH_NOTICE})
        assert other.status_code == 201, other.text
        created = other.json()
        assert (created["level"], created["fee_amount"], created["total_amount"]) == (1, "0.00", "100.00"), created
        assert _stored_property(created) == second["property_b"]


@pytest.mark.asyncio
async def test_the_scoped_notice_and_the_unit_statement_of_a_weg_show_the_same_open_amount(levy_db, levy_fixture):
    """With an Abrechnungskreis per WEG: levy 3000.00 in A paid in full, levy 7000.00 in B part-paid with 2000.00."""
    from tests.test_special_levy import client, create
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    other = await _second_weg(levy_db, ids, [(0, 1)])
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await create(api, other, due_date="2026-06-15", amount="7000.00")
        await _pay_levy_share(api, ids, 0, "3000.00", "2026-06-20")
        await _pay_levy_share(api, other, 0, "2000.00", "2026-06-29")
        balances = []
        for weg in (ids, other):
            unit = ids["units"][0] if weg is ids else weg["unit"]
            statement = await api.get(f"/api/payments/mietkonto/unit/{unit}", params={
                "accounting_scope_id": str(weg["scope"]), "period_start": LEVY_JUNE[0], "period_end": LEVY_JUNE[1]})
            assert statement.status_code == 200, statement.text
            balances.append(statement.json()["balance"])
        assert balances == ["0.00", "5000.00"]
        notice = await _weg_notice(api, other, 0, "2026-06-30", (1, "0.00", "5000.00"), issue=False)
        assert notice["principal_amount"] == balances[1]


@pytest.mark.no_db
def test_the_property_an_owner_account_reads_payments_for_comes_from_the_request_then_the_scope_then_the_plan():
    from types import SimpleNamespace
    from app.services.payment_service import PaymentService

    asked, scope, plan = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    read = PaymentService.owner_payments_property
    # A property asked for is read when the scope and the plan name the same one, or when they name none.
    assert read(SimpleNamespace(property_id=asked), SimpleNamespace(property_id=asked), asked) == asked
    assert read(SimpleNamespace(property_id=asked), None, asked) == asked
    assert read(None, SimpleNamespace(property_id=asked), asked) == asked
    assert read(None, None, asked) == asked
    assert read(SimpleNamespace(property_id=scope), SimpleNamespace(property_id=plan)) == scope
    assert read(None, SimpleNamespace(property_id=plan)) == plan
    # Without a property, a scope and a plan the account is the owner's over every property.
    assert read(None, None) is None


@pytest.mark.no_db
def test_an_owner_account_refuses_a_property_that_differs_from_its_scope_or_its_plan():
    from fastapi import HTTPException
    from types import SimpleNamespace
    from app.services.payment_service import PaymentService

    asked, other = uuid.uuid4(), uuid.uuid4()
    read = PaymentService.owner_payments_property
    for sphere, plan, detail in (
        (SimpleNamespace(property_id=other), None, "Das Objekt passt nicht zum gewählten Abrechnungskreis."),
        (SimpleNamespace(property_id=other), SimpleNamespace(property_id=asked), "Das Objekt passt nicht zum gewählten Abrechnungskreis."),
        (None, SimpleNamespace(property_id=other), "Der Wirtschaftsplan gehört nicht zum gewählten Objekt. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört."),
        (SimpleNamespace(property_id=asked), SimpleNamespace(property_id=other), "Der Wirtschaftsplan gehört nicht zum gewählten Objekt. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört."),
    ):
        with pytest.raises(HTTPException) as refused:
            read(sphere, plan, asked)
        assert (refused.value.status_code, refused.value.detail) == (422, detail)


# ===========================================================================
# An owner notice names its creditor and the administrator who writes for it (#799)
# ===========================================================================
async def _owner_creditor_letter(api, levy_db, ids):
    """An issued owner notice of the levy fixture's WEG in Gartenstraße 5 (owner Erika Meier) and its PDF text."""
    from tests.test_special_levy import create

    await levy_db.execute(text("UPDATE property SET name='Gartenstraße 5', street='Gartenstraße 5', "
                               "zip_code='10115', city='Berlin' WHERE id=:property"), ids)
    await levy_db.execute(text("UPDATE person SET first_name='Erika', last_name='Meier' "
                               "WHERE id=(SELECT person_id FROM owner_profile WHERE id=:owner)"),
                          {"owner": ids["owners"][0]})
    await levy_db.commit()
    await create(api, ids, due_date="2026-06-15")
    notice = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
    pdf = await api.get(f"/api/dunning/{notice['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    return notice, " ".join(_pdf_text(pdf.content).split())


@pytest.mark.asyncio
async def test_an_issued_owner_notice_names_the_community_and_the_organization_that_represents_it(levy_db, levy_fixture):
    from tests.test_special_levy import client
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    organization = await levy_db.scalar(text("SELECT name FROM organization WHERE id=:org"), ids)
    assert organization
    async with client(ids, "actor") as api:
        notice, letter = await _owner_creditor_letter(api, levy_db, ids)
    # The community is the property; the administrator who writes for it is the organization that issued.
    assert "Gemeinschaft der Wohnungseigentümer Gartenstraße 5, 10115 Berlin" in letter
    assert f"vertreten durch {organization}" in letter
    assert "Erika Meier" in letter


@pytest.mark.asyncio
async def test_an_issued_owner_notice_keeps_its_creditor_when_the_property_or_the_organization_is_renamed(
        levy_db, levy_fixture):
    from tests.test_special_levy import client
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    organization = await levy_db.scalar(text("SELECT name FROM organization WHERE id=:org"), ids)
    try:
        async with client(ids, "actor") as api:
            notice, letter = await _owner_creditor_letter(api, levy_db, ids)
            assert "Gemeinschaft der Wohnungseigentümer Gartenstraße 5, 10115 Berlin" in letter
            assert f"vertreten durch {organization}" in letter
            await levy_db.execute(text("UPDATE property SET name='Birkenweg 1', street='Birkenweg 1', "
                                       "zip_code='80331', city='München' WHERE id=:property"), ids)
            await levy_db.execute(text("UPDATE organization SET name='Neue Verwaltung KG' WHERE id=:org"), ids)
            await levy_db.commit()
            again = await api.get(f"/api/dunning/{notice['id']}/pdf")
        assert " ".join(_pdf_text(again.content).split()) == letter
        assert "Birkenweg" not in letter and "Neue Verwaltung" not in letter
    finally:
        await levy_db.execute(text("UPDATE organization SET name=:name WHERE id=:org"), {**ids, "name": organization})
        await levy_db.commit()


@pytest.mark.asyncio
async def test_an_issued_tenant_notice_names_neither_a_community_nor_a_representative(client_a_admin, m7_seed, rent_db):
    created = await client_a_admin.post("/api/dunning/tenant", json=_m7_draft_body(m7_seed))
    assert created.status_code == 201, created.text
    notice_id = created.json()["id"]
    assert (await client_a_admin.post(f"/api/dunning/{notice_id}/issue")).status_code == 200

    await _set_org(rent_db, m7_seed["org_a_id"])
    values = await rent_db.scalar(
        text("SELECT frozen_display_names->'values' FROM dunning_notice WHERE id=:id"), {"id": uuid.UUID(notice_id)})
    assert not values.get("weg_property") and not values.get("organization_name")
    letter = " ".join(_pdf_text((await client_a_admin.get(f"/api/dunning/{notice_id}/pdf")).content).split())
    assert "Gemeinschaft der Wohnungseigentümer" not in letter and "vertreten durch" not in letter
    assert "auf das folgende Konto" in letter and M7_IBAN in letter


@pytest.mark.asyncio
@pytest.mark.parametrize("management_type,has_community", [
    ("WEG", True), ("MISCH", True), ("SEV", False), ("MIET", False)])
async def test_an_owner_notice_names_a_community_only_for_a_property_managed_as_one(
        ownership_world, management_type, has_community):
    """Owner payments can be booked on any property, so an owner notice can belong to a rental or a single-owner
    (SEV) property: only a WEG or a mixed property has a community of owners to name as creditor."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_ownership_change import create_owner, ownership_client

    w = ownership_world
    async with ownership_client(w) as api:
        await create_owner(api, w)
        with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
            cur.execute("UPDATE property SET management_type=%s, name='Haus Birke', street='Gartenstraße 5', "
                        "zip_code='10115', city='Berlin' WHERE id=%s", (management_type, w["property"]))
        _insert_owner_refund(w, w["property"], IBAN_A)
        created = await api.post("/api/dunning/owner", json={"unit_id": w["unit"], **MARCH_NOTICE})
        assert created.status_code == 201, created.text
        notice = created.json()
        assert _stored_property(notice) == w["property"]
        assert (await api.post(f"/api/dunning/{notice['id']}/issue")).status_code == 200
        pdf = await api.get(f"/api/dunning/{notice['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    letter = " ".join(_pdf_text(pdf.content).split())
    assert "seller T26 synthetic" in letter and "100,00" in letter
    if has_community:
        assert "Gemeinschaft der Wohnungseigentümer Haus Birke, Gartenstraße 5, 10115 Berlin" in letter
        assert "vertreten durch T26 synthetic" in letter
    else:
        assert "Gemeinschaft der Wohnungseigentümer" not in letter
        assert "vertreten durch" not in letter and "Gläubiger" not in letter


@pytest.mark.no_db
@pytest.mark.asyncio
@pytest.mark.parametrize("frozen", [
    # Issued before the creditor was frozen: the block holds the addressee only.
    {"schema_version": 1, "values": {"person_name": "Erika Meier", "person_address": "", "organization_name": ""}},
    # Issued before names were frozen at all: they are read live, and the live values never name a creditor.
    None,
])
async def test_an_owner_notice_issued_before_the_creditor_was_frozen_renders_without_one(frozen):
    from types import SimpleNamespace
    from app.services.dunning_service import DunningService

    service = DunningService(None, uuid.uuid4(), uuid.uuid4())

    async def name(notice):
        return "Erika Meier"

    async def address(notice):
        return ""

    service.resolve_person_name, service.resolve_person_address = name, address
    names = await service.render_display_names(SimpleNamespace(status="issued", frozen_display_names=frozen))
    assert (names.person_name, names.weg_property, names.organization_name) == ("Erika Meier", "", "")


@pytest.mark.no_db
@pytest.mark.parametrize("name,street,zip_code,city,expected", [
    ("Birkenhof", "Gartenstraße 5", "10115", "Berlin", "Birkenhof, Gartenstraße 5, 10115 Berlin"),
    # A property named after its street is not said twice.
    ("Gartenstraße 5", "Gartenstraße 5", "10115", "Berlin", "Gartenstraße 5, 10115 Berlin"),
    ("Gartenstraße 5", "Gartenstraße 5", "", "", "Gartenstraße 5"),
    # A name that only begins like the street keeps its place: it names the property, not the street.
    ("Garten", "Gartenstraße 5", "10115", "Berlin", "Garten, Gartenstraße 5, 10115 Berlin"),
    ("Gartenstraße", "Gartenstraße 5", "", "", "Gartenstraße, Gartenstraße 5"),
    ("Birkenhof", "", "10115", "Berlin", "Birkenhof, 10115 Berlin"),
    ("Birkenhof", "", "", "", "Birkenhof"),
])
def test_the_community_is_designated_by_the_name_and_the_address_of_its_property(name, street, zip_code, city, expected):
    from types import SimpleNamespace
    from app.services.dunning_service import DunningService

    prop = SimpleNamespace(name=name, street=street, zip_code=zip_code, city=city)
    assert DunningService._weg_designation(prop) == expected
