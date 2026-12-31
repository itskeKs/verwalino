"""Runtime primary-key probes for GoBD immutability (#920)."""

import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tests.conftest import APP_RW_URL
from tests.frozen_id_trigger_inventory import FROZEN_UPDATE_TRIGGERS, OTHER_UPDATE_TRIGGERS
from tests.migration_rehearsal import lock_for_rehearsal


@pytest.fixture
def probe_db(seed_data):
    """Keep the synthetic rows and any trigger DDL inside a rolled-back transaction."""
    engine = create_engine(os.environ["HV_DATABASE_URL_SYNC"])
    try:
        with engine.connect() as db:
            transaction = db.begin()
            try:
                yield db
            finally:
                if transaction.is_active:
                    transaction.rollback()
    finally:
        engine.dispose()


@contextmanager
def _runtime(db, organization_id, user_id=None):
    with db.begin_nested():
        db.execute(text("SET LOCAL ROLE app_rw"))
        db.execute(text("SELECT set_config('app.current_org_id', :org, true)"),
                   {"org": str(organization_id)})
        db.execute(text("SELECT set_config('app.current_user_id', :actor, true)"),
                   {"actor": str(user_id) if user_id else ""})
        yield
        db.execute(text("RESET ROLE"))
        db.execute(text("SET LOCAL app.current_org_id TO DEFAULT"))
        db.execute(text("SET LOCAL app.current_user_id TO DEFAULT"))


@pytest.fixture
def cost_values(probe_db, seed_data):
    db = probe_db
    values = {"org": seed_data["org_a_id"], "user_id": seed_data["user_a_admin_id"]}
    with _runtime(db, values["org"]):
        values["property"] = _probe_property(db, values)
    return values


def _probe_property(db, values):
    return db.scalar(text("""
        INSERT INTO property (organization_id, name, management_type)
        VALUES (:org, 'Frozen ID probe', 'WEG') RETURNING id
    """), values)


def _cost(db, values, status="confirmed"):
    return db.scalar(text("""
        INSERT INTO cost_entry (organization_id, property_id, cost_category_id,
            cost_category_plan_version, invoice_date, service_period_from, service_period_to,
            gross_amount, tenant_apportionable, status, source, confirmed_at, confirmed_by)
        VALUES (:org, :property,
            (SELECT id FROM cost_category WHERE code = 'GRUNDSTEUER' AND plan_version = 1),
            1, '2026-01-01', '2026-01-01', '2026-12-31', 100, 'UMLAGEFAEHIG',
            :status, 'MANUAL', CASE WHEN :status = 'confirmed' THEN now() END,
            CASE WHEN :status = 'confirmed' THEN CAST(:user_id AS uuid) END)
        RETURNING id
    """), {**values, "status": status})


def _snapshot(db, table, row_id):
    return db.scalar(text(f"SELECT to_jsonb(row) FROM public.{table} AS row WHERE id = :id"), {"id": row_id})


def _id_change(db, table, old, new):
    """Return the SQLSTATE and constraint name, or the number of updated rows."""
    try:
        with db.begin_nested():
            return db.execute(text(f"UPDATE public.{table} SET id = :new WHERE id = :old"),
                              {"old": old, "new": new}).rowcount, None
    except DBAPIError as error:
        return error.orig.pgcode, error.orig.diag.constraint_name


def test_confirmed_cost_keeps_its_id_and_content(probe_db, cost_values):
    db = probe_db
    with _runtime(db, cost_values["org"]):
        assert db.scalar(text("SELECT current_user")) == "app_rw"
        # A fresh entry with no dependent row. A foreign key must not hide a missing guard.
        original, replacement = _cost(db, cost_values), uuid4()
        before = _snapshot(db, "cost_entry", original)
        assert before["status"] == "confirmed"
        outcome = _id_change(db, "cost_entry", original, replacement)
        assert outcome == ("P0001", None), f"Confirmed cost ID update outcome: {outcome}"
        assert _snapshot(db, "cost_entry", original) == before
        assert _snapshot(db, "cost_entry", replacement) is None


def test_cost_still_allows_correction_link_and_draft_edits(probe_db, cost_values):
    db = probe_db
    with _runtime(db, cost_values["org"]):
        confirmed = _cost(db, cost_values)
        draft = _cost(db, cost_values, status="needs_review")
        renamed = uuid4()
        assert _id_change(db, "cost_entry", draft, renamed) == (1, None)
        assert db.execute(text("""
            UPDATE cost_entry SET gross_amount = 125 WHERE id = :draft
        """), {"draft": renamed}).rowcount == 1
        assert db.execute(text("""
            UPDATE cost_entry SET id = id, superseded_by_id = :draft, updated_at = '2026-12-01T00:00:00Z'
            WHERE id = :confirmed
        """), {"confirmed": confirmed, "draft": renamed}).rowcount == 1
        original = _snapshot(db, "cost_entry", confirmed)
        assert original["status"] == "confirmed"
        assert original["gross_amount"] == 100
        assert original["superseded_by_id"] == str(renamed)
        # Revision 0256 stamps every update, whatever the statement sets.
        assert original["updated_at"] == db.scalar(text("SELECT to_jsonb(now())#>>'{}'"))
        assert _snapshot(db, "cost_entry", renamed)["gross_amount"] == 125


def test_another_organization_cannot_address_the_frozen_cost(probe_db, cost_values, seed_data):
    db = probe_db
    with _runtime(db, cost_values["org"]):
        original = _cost(db, cost_values)
        before = _snapshot(db, "cost_entry", original)
    with _runtime(db, seed_data["org_b_id"]):
        assert _snapshot(db, "cost_entry", original) is None
        assert _id_change(db, "cost_entry", original, uuid4()) == (0, None)
    with _runtime(db, cost_values["org"]):
        assert _snapshot(db, "cost_entry", original) == before


def _cost_guard_definition(db):
    return db.execute(text("""
        SELECT pg_get_functiondef(p.oid), p.proowner, p.proacl, p.prosecdef, p.proconfig,
               pg_get_triggerdef(t.oid), t.tgenabled
        FROM pg_proc p JOIN pg_trigger t ON t.tgfoid = p.oid
        WHERE p.oid = 'public.trg_cost_entry_immutability()'::regprocedure
          AND t.tgrelid = 'public.cost_entry'::regclass
    """)).one()


def test_cost_revision_round_trip_restores_the_prior_guard(probe_db, cost_values):
    db = probe_db
    lock_for_rehearsal(db, "cost_entry")
    migration = ScriptDirectory("migrations").get_revision("0239").module
    head = _cost_guard_definition(db)
    with _runtime(db, cost_values["org"]):
        original, replacement = _cost(db, cost_values), uuid4()
        assert _id_change(db, "cost_entry", original, replacement) == ("P0001", None)

    with Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        previous = _cost_guard_definition(db)
        assert previous[0] == head[0].replace(migration.AFTER, migration.BEFORE).replace(
            migration.FROZEN_COLUMNS_WITH_ID, migration.FROZEN_COLUMNS
        )
        assert "NEW.id IS DISTINCT FROM OLD.id" not in previous[0]
        assert previous[1:] == head[1:]
        with _runtime(db, cost_values["org"]):
            assert _id_change(db, "cost_entry", original, replacement) == (1, None)

        migration.upgrade()
        assert _cost_guard_definition(db) == head
        with _runtime(db, cost_values["org"]):
            assert _id_change(db, "cost_entry", replacement, original) == ("P0001", None)


def _bank_account(db, values):
    return db.scalar(text("""
        INSERT INTO bank_account (organization_id, property_id, account_type, label)
        VALUES (:org, :property, 'LAUFEND', 'ID probe account') RETURNING id
    """), values)


def _payment(db, values):
    bank = _bank_account(db, values)
    return db.scalar(text("""
        INSERT INTO payment (organization_id, property_id, bank_account_id, direction, amount,
            value_date, payment_type, tenant_profile_id, status, booked_at, booked_by, retention_until)
        VALUES (:org, :property, :bank, 'IN', 100, '2026-01-01', 'KALTMIETE', :tenant,
            'booked', now(), :user_id, '2034-12-31') RETURNING id
    """), {**values, "bank": bank, "tenant": _tenant(db, values)})


def _settlement_run(db, values, status="finalized"):
    return db.scalar(text("""
        INSERT INTO settlement_run (organization_id, property_id, run_type,
            period_start, period_end, status, engine_version)
        VALUES (:org, :property, 'WEG_JAHRESABRECHNUNG', '2026-01-01', '2026-12-31',
            :status, 'ID probe') RETURNING id
    """), {**values, "status": status})


@pytest.fixture
def runtime_probe(seed_data):
    """Log in as the runtime role and roll back the property and all probe rows."""
    engine = create_engine(make_url(APP_RW_URL).set(drivername="postgresql+psycopg2"))
    try:
        with engine.connect() as db:
            assert db.execute(text("SELECT current_user, session_user")).one() == ("app_rw", "app_rw")
            values = {"org": seed_data["org_a_id"], "user_id": seed_data["user_a_admin_id"]}
            with _runtime(db, values["org"], values["user_id"]):
                values["property"] = _probe_property(db, values)
            yield db, values
    finally:
        engine.dispose()


def test_finalized_run_keeps_its_id_in_a_runtime_login(runtime_probe):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        original, replacement = _settlement_run(db, values), uuid4()
        before = _snapshot(db, "settlement_run", original)
        assert before["status"] == "finalized"
        # This fresh run has no dependent lines, bindings, or correction links.
        with pytest.raises(DBAPIError, match="GoBD: Cannot change id on finalized settlement_run") as error:
            with db.begin_nested():
                db.execute(text("UPDATE settlement_run SET id = :new WHERE id = :old"),
                           {"old": original, "new": replacement})
        assert error.value.orig.pgcode == "P0001"
        assert _snapshot(db, "settlement_run", original) == before
        assert _snapshot(db, "settlement_run", replacement) is None


def test_settlement_run_still_allows_draft_edits_and_correction_links(runtime_probe):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        finalized = _settlement_run(db, values)
        draft = _settlement_run(db, values, status="draft")
        renamed = uuid4()
        assert _id_change(db, "settlement_run", draft, renamed) == (1, None)
        assert db.execute(text("UPDATE settlement_run SET total_cost = 125 WHERE id = :id"),
                          {"id": renamed}).rowcount == 1
        before = _snapshot(db, "settlement_run", finalized)
        assert db.execute(text("""
            UPDATE settlement_run SET id = id, superseded_by_id = :draft, updated_at = '2026-12-01T00:00:00Z'
            WHERE id = :finalized
        """), {"draft": renamed, "finalized": finalized}).rowcount == 1
        assert _snapshot(db, "settlement_run", finalized) == {
            **before, "superseded_by_id": str(renamed), "updated_at": db.scalar(text("SELECT to_jsonb(now())#>>'{}'")),
        }
        assert _snapshot(db, "settlement_run", renamed)["total_cost"] == 125


def test_another_organization_cannot_address_the_finalized_run(runtime_probe, seed_data):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        original = _settlement_run(db, values)
        before = _snapshot(db, "settlement_run", original)
    with _runtime(db, seed_data["org_b_id"], seed_data["user_b_admin_id"]):
        assert _snapshot(db, "settlement_run", original) is None
        assert _id_change(db, "settlement_run", original, uuid4()) == (0, None)
    with _runtime(db, values["org"], values["user_id"]):
        assert _snapshot(db, "settlement_run", original) == before


def _settlement_line(db, values):
    return db.scalar(text("""
        INSERT INTO settlement_line (organization_id, settlement_run_id, line_type, label, amount)
        VALUES (:org, :parent, 'SUBTOTAL', 'ID probe', 100) RETURNING id
    """), {**values, "parent": _settlement_run(db, values)})


def _economic_plan(db, values, status="finalized"):
    return db.scalar(text("""
        INSERT INTO economic_plan (organization_id, property_id, plan_year, period_start, period_end,
            reserve_contribution_total, status, engine_version)
        VALUES (:org, :property, 2026, '2026-01-01', '2026-12-31', 0,
            :status, 'ID probe') RETURNING id
    """), {**values, "status": status})


def test_finalized_plan_keeps_its_id_in_a_runtime_login(runtime_probe):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        # A fresh plan with no dependent rows, so no foreign key can mask a missing guard.
        original = _economic_plan(db, values)
        assert _snapshot(db, "economic_plan", original)["status"] == "finalized"
        _assert_frozen_id(db, "economic_plan", original, "P0001")


def test_economic_plan_still_allows_draft_edits_and_correction_links(runtime_probe):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        original = _economic_plan(db, values)
        draft = _economic_plan(db, values, status="draft")
        renamed = uuid4()
        assert _id_change(db, "economic_plan", draft, renamed) == (1, None)
        assert db.execute(text("""
            UPDATE economic_plan SET reserve_contribution_total = 125, status = 'finalized' WHERE id = :id
        """), {"id": renamed}).rowcount == 1
        before = _snapshot(db, "economic_plan", original)
        assert db.execute(text("""
            UPDATE economic_plan SET id = id, superseded_by_id = :successor, updated_at = '2026-12-01T00:00:00Z'
            WHERE id = :original
        """), {"successor": renamed, "original": original}).rowcount == 1
        assert _snapshot(db, "economic_plan", original) == {
            **before, "superseded_by_id": str(renamed), "updated_at": "2026-12-01T00:00:00+00:00",
        }
        successor = _snapshot(db, "economic_plan", renamed)
        assert successor["reserve_contribution_total"] == 125
        assert successor["status"] == "finalized"
        deletable = _economic_plan(db, values, status="draft")
        assert db.execute(text("DELETE FROM economic_plan WHERE id = :id"), {"id": deletable}).rowcount == 1


@pytest.mark.parametrize("mutation", [
    "DELETE FROM economic_plan",
    "UPDATE economic_plan SET reserve_contribution_total = 125",
    "UPDATE economic_plan SET status = 'draft'",
    "UPDATE economic_plan SET snapshot_payload = '{}'::jsonb",
    "UPDATE economic_plan SET snapshot_sha256 = repeat('0', 64)",
])
def test_finalized_plan_still_refuses_delete_and_content_edits(runtime_probe, mutation):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        original = _economic_plan(db, values)
        before = _snapshot(db, "economic_plan", original)
        with pytest.raises(DBAPIError) as error, db.begin_nested():
            db.execute(text(f"{mutation} WHERE id = :id"), {"id": original})
        assert error.value.orig.pgcode == "P0001"
        assert _snapshot(db, "economic_plan", original) == before


def test_another_organization_cannot_address_the_finalized_plan(runtime_probe, seed_data):
    db, values = runtime_probe
    with _runtime(db, values["org"], values["user_id"]):
        original = _economic_plan(db, values)
        before = _snapshot(db, "economic_plan", original)
    with _runtime(db, seed_data["org_b_id"], seed_data["user_b_admin_id"]):
        assert _snapshot(db, "economic_plan", original) is None
        assert _id_change(db, "economic_plan", original, uuid4()) == (0, None)
        assert db.execute(text("DELETE FROM economic_plan WHERE id = :id"), {"id": original}).rowcount == 0
    with _runtime(db, values["org"], values["user_id"]):
        assert _snapshot(db, "economic_plan", original) == before


def _economic_plan_line(db, values):
    return db.scalar(text("""
        INSERT INTO economic_plan_line (organization_id, economic_plan_id, line_type, label, planned_amount)
        VALUES (:org, :parent, 'SUBTOTAL', 'ID probe', 100) RETURNING id
    """), {**values, "parent": _economic_plan(db, values)})


def _invoice_document(db, values):
    document = uuid4()
    return db.scalar(text("""
        INSERT INTO invoice_document (id, organization_id, cost_entry_id, uploaded_by, storage_backend,
            storage_uri, mime_type, content_byte_size, content_sha256, version, chain_root_id,
            status, released_at, retention_until)
        VALUES (:doc, :org, :cost, :user_id, 'LOCAL_FS', 'synthetic/id-probe.pdf', 'application/pdf',
            4, repeat('d', 64), 1, :doc, 'active', now(), '2034-12-31') RETURNING id
    """), {**values, "doc": document, "cost": _cost(db, values)})


def _register_entry(db, values):
    meeting = db.scalar(text("""
        INSERT INTO owners_meeting (organization_id, property_id, meeting_date, meeting_type, status, location)
        VALUES (:org, :property, '2026-01-01', 'ORDENTLICH', 'HELD', 'ID probe') RETURNING id
    """), values)
    resolution = db.scalar(text("""
        INSERT INTO resolution (organization_id, meeting_id, wording, votes_yes, votes_no, votes_abstain, result)
        VALUES (:org, :meeting, 'ID probe resolution', 5, 0, 0, 'ANGENOMMEN') RETURNING id
    """), {**values, "meeting": meeting})
    return db.scalar(text("""
        INSERT INTO resolution_register_entry (organization_id, property_id, sequence_number,
            resolution_date, entry_date, location, wording, resolution_id)
        VALUES (:org, :property, 1, '2026-01-01', '2026-01-01', 'ID probe', 'ID probe resolution',
            :resolution) RETURNING id
    """), {**values, "resolution": resolution})


def _tenant(db, values):
    person = db.scalar(text("""
        INSERT INTO person (organization_id, last_name) VALUES (:org, 'ID probe recipient') RETURNING id
    """), values)
    return db.scalar(text("""
        INSERT INTO tenant_profile (organization_id, person_id) VALUES (:org, :person) RETURNING id
    """), {**values, "person": person})


def _issued_notice(db, values):
    return db.scalar(text("""
        INSERT INTO dunning_notice (organization_id, tenant_profile_id, level, issue_date, due_date,
            principal_amount, fee_amount, total_amount, status, issued_at, issued_by)
        VALUES (:org, :tenant, 1, '2026-01-01', '2026-02-01', 100, 0, 100, 'issued', now(),
            :user_id) RETURNING id
    """), {**values, "tenant": _tenant(db, values)})


def _attachment(db, values):
    return db.scalar(text("""
        INSERT INTO attachment (organization_id, property_id, original_filename, mime_type,
            content_byte_size, content_sha256, storage_backend, storage_uri, uploaded_by,
            archived_at, archived_by, archive_reason)
        VALUES (:org, :property, 'test.pdf', 'application/pdf', 4, repeat('d', 64), 'LOCAL_FS',
            CAST(:org AS text) || '/dd/' || repeat('d', 64) || '.bin', :user_id,
            now(), :user_id, 'ID probe') RETURNING id
    """), values)


def _assigned_bank_transaction(db, values):
    return db.scalar(text("""
        INSERT INTO bank_transaction (organization_id, bank_account_id, booking_date,
            value_date, amount, import_hash, status, cost_entry_id)
        VALUES (:org, :bank, '2026-01-01', '2026-01-01', -100, repeat('d', 64),
            'ZUGEORDNET', :cost) RETURNING id
    """), {**values, "bank": _bank_account(db, values), "cost": _cost(db, values)})


def _leased_tenant(db, values):
    tenant = _tenant(db, values)
    unit = db.scalar(text("""
        INSERT INTO unit (organization_id, property_id, number, usage_type, area, heated_area, mea)
        VALUES (:org, :property, '1', 'WOHNUNG', 100, 100, 1000) RETURNING id
    """), values)
    lease = db.scalar(text("""
        INSERT INTO lease_agreement (organization_id, unit_id, tenant_profile_id,
            valid_from, base_rent, advance_payment)
        VALUES (:org, :unit, :tenant, '2026-01-01', 700, 100) RETURNING id
    """), {**values, "unit": unit, "tenant": tenant})
    return {"tenant": tenant, "unit": unit, "lease": lease}


def _commercial_preallocation(db, values):
    values = {**values, **_leased_tenant(db, values), "cost": _cost(db, values)}
    rule = db.scalar(text("""
        INSERT INTO commercial_preallocation (organization_id, property_id, cost_entry_id,
            commercial_amount, commercial_reason)
        VALUES (:org, :property, :cost, 20, 'ID probe') RETURNING id
    """), values)
    consumption = db.execute(text("""
        INSERT INTO settlement_run (organization_id, property_id, run_type,
            period_start, period_end, unit_id, lease_agreement_id, tenant_profile_id,
            status, engine_version, snapshot_payload)
        VALUES (:org, :property, 'BK_MIETER', '2026-01-01', '2026-12-31', :unit, :lease,
            :tenant, 'finalized', 'ID probe', jsonb_build_object('inputs',
                jsonb_build_object('cost_positions',
                    jsonb_build_array(jsonb_build_object('cost_entry_id', CAST(:cost AS text))))))
        RETURNING status, correction_snapshot_cost_ids(snapshot_payload) ? CAST(:cost AS text)
    """), values).one()
    assert consumption == ("finalized", True)
    return rule


def _property_document(db, values):
    return db.scalar(text("""
        INSERT INTO property_document (organization_id, property_id, doc_type, original_filename,
            mime_type, content_byte_size, content_sha256, storage_uri, storage_backend, page_count, uploaded_by)
        VALUES (:org, :property, 'DECLARATION', 'test.pdf', 'application/pdf', 4, repeat('d', 64),
            'synthetic/id-probe.pdf', 'LOCAL_FS', 1, :user_id) RETURNING id
    """), values)


def _applied_declaration(db, values):
    # Keep the import unreferenced so the context trigger is decisive.
    with _runtime(db, values["org"], values["user_id"]):
        return db.scalar(text("""
            INSERT INTO declaration_import (organization_id, mode, status, target_property_id,
                applied_property_id, initiated_by, approved_by, approved_at, approval_idempotency_key,
                approval_result_json, approval_request_digest, max_cost_usd)
            VALUES (:org, 'EXISTING_PROPERTY', 'APPLIED', :property, :property, :user_id,
                :user_id, now(), 'id-probe', jsonb_build_object('property_id', CAST(:property AS uuid)),
                repeat('d', 64), 1) RETURNING id
        """), values)


def _declaration_source_link(db, values, *, published):
    with _runtime(db, values["org"], values["user_id"]):
        domain = db.scalar(text("""
            INSERT INTO property_data_domain (organization_id, property_id, label, reason, created_by, request_key)
            VALUES (:org, :property, 'ID probe audience', 'ID probe', :user_id, gen_random_uuid()) RETURNING id
        """), values)
        grant = db.scalar(text("""
            INSERT INTO property_data_grant (organization_id, domain_id, user_id, capabilities,
                reason, granted_by, request_key)
            VALUES (:org, :domain, :user_id, ARRAY['read','prepare','approve'], 'ID probe', :user_id,
                gen_random_uuid()) RETURNING id
        """), {**values, "domain": domain})
        document = _property_document(db, {**values, "property": None})
        declaration = db.scalar(text("""
            INSERT INTO declaration_import (organization_id, mode, status, initiated_by, max_cost_usd)
            VALUES (:org, 'NEW_PROPERTY', 'NEEDS_REVIEW', :user_id, 1) RETURNING id
        """), values)
        values = {**values, "declaration": declaration, "document": document}
        link = db.scalar(text("""
            INSERT INTO declaration_import_document (organization_id, import_id, document_id,
                sequence_no, document_role)
            VALUES (:org, :declaration, :document, 1, 'DECLARATION') RETURNING id
        """), values)
        assert _id_change(db, "declaration_import_document", link, link) == (1, None)
        approval = db.execute(text("""
            UPDATE declaration_import SET status = 'APPLIED', current_stage = 'applied',
                applied_property_id = :property, approved_by = :user_id, approved_at = now(),
                approval_idempotency_key = 'id-probe', approval_request_digest = repeat('d', 64),
                approval_result_json = jsonb_build_object('property_id', CAST(:property AS uuid)),
                publication_domain_id = :domain, publication_grant_id = :grant
            WHERE id = :declaration
        """), {**values, "domain": domain if published else None, "grant": grant if published else None})
        assert approval.rowcount == 1
        assert db.execute(text("""
            UPDATE property_document SET property_id = :property WHERE id = :document
        """), values).rowcount == 1
        if not published:
            assert db.execute(text("""
                INSERT INTO property_source_classification (organization_id, document_id, property_id,
                    domain_id, grant_id, reviewed_by, decision, content_sha256, source_context_digest, reason,
                    request_key)
                SELECT :org, :document, context.property_id, context.domain_id, context.grant_id,
                    :user_id, 'ADMITTED', context.content_sha256, context.source_context_digest, 'ID probe',
                    gen_random_uuid()
                FROM property_source_classification_context(:org, :document, false) AS context
            """), values).rowcount == 1
        return link


def _mandate_document(db, values):
    mandate = db.scalar(text("""
        INSERT INTO management_mandate (organization_id, mandate_type, label, start_date)
        VALUES (:org, 'WEG', 'ID probe mandate', '2026-01-01') RETURNING id
    """), values)
    scope = db.scalar(text("""
        INSERT INTO accounting_scope (organization_id, property_id, management_mandate_id,
            scope_type, label, valid_from, origin, created_by)
        VALUES (:org, :property, :mandate, 'WEG', 'ID probe scope', '2026-01-01', 'REVIEWED', :user_id)
        RETURNING id
    """), {**values, "mandate": mandate})
    scope_values = {**values, "mandate": mandate, "scope": scope}
    db.execute(text("""
        INSERT INTO scope_grant (organization_id, scope_id, user_id, capabilities, granted_by, reason)
        VALUES (:org, :scope, :user_id, ARRAY['read','prepare'], :user_id, 'ID probe')
    """), scope_values)
    with _runtime(db, values["org"], values["user_id"]):
        return db.scalar(text("""
            INSERT INTO mandate_document (organization_id, management_mandate_id, accounting_scope_id,
                scope_reason, doc_type, title, original_filename, mime_type,
                content_byte_size, content_sha256, storage_uri, storage_backend, uploaded_by)
            VALUES (:org, :mandate, :scope, 'ID probe', 'VERWALTERVERTRAG', 'Test', 'test.pdf',
                'application/pdf', 4, repeat('d', 64), CAST(:org AS text) || '/dd/' || repeat('d', 64) || '.bin',
                'LOCAL_FS', :user_id) RETURNING id
        """), scope_values)


def _finalized_knowledge_run(db, values):
    with _runtime(db, values["org"], values["user_id"]):
        reservation = db.scalar(text("""
            INSERT INTO property_knowledge_query_run (organization_id, property_id, initiated_by,
                budget_window_start, provider, model, reserved_cost_usd, reservation_expires_at)
            VALUES (:org, :property, :user_id, now(), 'fake', 'test', 0.01, now() + interval '1 hour')
            RETURNING id
        """), values)
        status = db.scalar(text("""
            UPDATE property_knowledge_query_run SET status = 'FINALIZED', finalized_at = now(),
                outcome = 'ANSWER', input_tokens = 1 WHERE id = :id
            RETURNING status
        """), {"id": reservation})
        assert status == "FINALIZED"
    return reservation


def _sepa_records(db, values, active):
    values = {**values, **_leased_tenant(db, values), "bank": _bank_account(db, values), "active": active}
    creditor = db.scalar(text("""
        INSERT INTO sepa_creditor (organization_id, bank_account_id, creditor_id, name, country, town,
            bank_fingerprint, bank_authorized)
        VALUES (:org, :bank, 'DE98ZZZ09999999999', 'Test', 'DE', 'Berlin', repeat('d', 64), true)
        RETURNING id
    """), values)
    mandate = db.scalar(text("""
        INSERT INTO sepa_mandate (organization_id, bank_account_id, tenant_profile_id, creditor_id, reference,
            signed_on, sequence_type, debtor_country, source_fingerprint, original_reference, revoked_at)
        VALUES (:org, :bank, :tenant, 'DE98ZZZ09999999999', 'ID-PROBE', '2026-01-01', 'FRST', 'DE',
            repeat('d', 64), 'ID-PROBE', CASE WHEN NOT :active THEN now() END)
        RETURNING id
    """), values)
    return creditor, mandate


def _sepa_creditor_with_active_mandate(db, values):
    creditor, _ = _sepa_records(db, values, active=True)
    return creditor


def _revoked_sepa_mandate(db, values):
    _, mandate = _sepa_records(db, values, active=False)
    return mandate


# All rows are frozen before the probe. Parents of the line probes are finalized.
FROZEN_ID_PROBES = {
    "cost_entry": (_cost, "P0001"),
    "payment": (_payment, "P0001"),
    "settlement_run": (_settlement_run, "P0001"),
    "settlement_line": (_settlement_line, "P0001"),
    "economic_plan": (_economic_plan, "P0001"),
    "economic_plan_line": (_economic_plan_line, "P0001"),
    "invoice_document": (_invoice_document, "23514"),  # guard_invoice_custody
    "resolution_register_entry": (_register_entry, "23514"),  # protect_meeting_source_context
    "dunning_notice": (_issued_notice, "42501"),  # dunning_bound_update
    "attachment": (_attachment, "P0001"),
    "bank_transaction": (_assigned_bank_transaction, "23514"),
    "commercial_preallocation": (_commercial_preallocation, "23514"),
    "declaration_import": (_applied_declaration, "P0001"),  # origin-context guard
    "property_document": (_property_document, "P0001"),  # source-context guard
    "mandate_document": (_mandate_document, "23514"),
    "property_knowledge_query_run": (_finalized_knowledge_run, "P0001"),
    "sepa_creditor": (_sepa_creditor_with_active_mandate, "23514"),
    "sepa_mandate": (_revoked_sepa_mandate, "23514"),
}

def _assert_frozen_id(db, table, original, refusal):
    replacement = uuid4()
    before = _snapshot(db, table, original)
    assert before is not None, f"app_rw cannot see the {table} fixture"
    outcome = _id_change(db, table, original, replacement)
    assert outcome == (refusal, None), f"{table} ID update outcome: {outcome}"
    assert _snapshot(db, table, original) == before
    assert _snapshot(db, table, replacement) is None


@pytest.mark.parametrize("table", sorted(FROZEN_ID_PROBES.keys() - {"cost_entry"}))
def test_frozen_rows_keep_their_ids(probe_db, cost_values, table):
    create, refusal = FROZEN_ID_PROBES[table]
    original = create(probe_db, cost_values)
    with _runtime(probe_db, cost_values["org"], cost_values["user_id"]):
        _assert_frozen_id(probe_db, table, original, refusal)


@pytest.mark.parametrize("published", [True, False], ids=["published", "classified"])
def test_frozen_declaration_source_links_keep_their_ids(probe_db, cost_values, published):
    table = "declaration_import_document"
    original = _declaration_source_link(probe_db, cost_values, published=published)
    with _runtime(probe_db, cost_values["org"], cost_values["user_id"]):
        _assert_frozen_id(probe_db, table, original, "P0001")
        # An unchanged ID passes the origin-context comparison, so the active
        # link freeze must still refuse it in both states.
        assert _id_change(probe_db, table, original, original) == ("P0001", None)


# #920 sweep. An exception stops being valid if app_rw receives ID UPDATE or
# a table currently without an ID gains one. Every new table needs classification.
NO_ID_UPDATE = set("""
    access_coverage_review access_coverage_snapshot access_disposition_acceptance
    access_grant_acceptance access_grant_proposal accounting_scope accounting_scope_binding
    allocation_correction allocation_correction_completion allocation_correction_context
    allocation_correction_impact allocation_integrity_attestation allocation_proposal
    allocation_proposal_line allocation_set allocation_source_claim allocation_source_member
    allocation_treatment_line allocation_treatment_review assignment_proposal context_decision
    declaration_queue_request document_cost_link document_ref dunning_quarantine_disposition
    duplicate_comparison duplicate_exception_dependency exception_case exception_case_event
    exception_completion exception_completion_member exception_dependency extraction_revision
    field_evidence financial_computation_attestation financial_computation_receipt intake_batch
    intake_extraction_retry intake_item intake_original intake_retry_receipt intake_upload_admission
    invoice_review_revision logical_document mandate_quarantine_disposition mapping_version
    outbox_event runtime_budget_attestation runtime_budget_review scope_control_event
    scope_migration_exception scope_payment_reconciliation source_partition_member
    source_partition_revision source_security_transition visual_disclosure_attestation
    visual_disclosure_event visual_extract_artifact visual_extract_attestation
    audit_event letter_document lease_rent_change special_levy special_levy_allocation
    reserve_ledger_entry organization_ai_confirmation person_data_domain person_data_grant
    property_data_domain property_data_grant property_source_admission property_source_admission_review
    property_source_classification scope_grant approved_fact_source property_rule person
""".split())
NO_ID_COLUMN = set("""
    accounting_scope_unit invoice_upload_admission mandate_legacy_observation
    scope_payment_reconciliation_item dunning_batch dunning_scope_context master_import_batch
    property_creation_receipt special_levy_allocation_supersession settlement_run_resolution
    settlement_run_recipient organization_deletion
""".split())


def _assert_catalog_coverage(db):
    rows = db.execute(text("""
        SELECT c.relname, t.tgname,
               CASE WHEN fns.nspname = 'public' THEN f.proname::text
                    ELSE fns.nspname || '.' || f.proname END,
               CASE WHEN a.attnum IS NULL THEN 'no id'
                    WHEN has_column_privilege('app_rw', c.oid, a.attnum, 'UPDATE') THEN 'writable'
                    ELSE 'no update' END
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_proc f ON f.oid = t.tgfoid
        JOIN pg_namespace fns ON fns.oid = f.pronamespace
        LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'id' AND NOT a.attisdropped
        WHERE n.nspname = 'public' AND NOT t.tgisinternal
          AND t.tgenabled <> 'D' AND t.tgtype & 16 = 16
    """)).all()
    assert FROZEN_UPDATE_TRIGGERS.isdisjoint(OTHER_UPDATE_TRIGGERS)
    classified = FROZEN_UPDATE_TRIGGERS | OTHER_UPDATE_TRIGGERS
    registered = {(table, trigger, function) for table, trigger, function, _ in rows}
    assert registered == classified, (
        f"Unclassified UPDATE trigger registrations: {sorted(registered - classified)}; "
        f"classifications without enabled registrations: {sorted(classified - registered)}"
    )
    actual = {
        table: privilege for table, trigger, function, privilege in rows
        if (table, trigger, function) in FROZEN_UPDATE_TRIGGERS
    }
    # The model metering ledger has an app_worker-only UPDATE policy and a
    # whole-row reservation guard. An app_rw login cannot UPDATE any of its rows.
    expected = {
        **dict.fromkeys(FROZEN_ID_PROBES, "writable"),
        "declaration_import_document": "writable",  # published and classified link probes
        "invoice_model_call": "writable",
        **dict.fromkeys(NO_ID_UPDATE, "no update"),
        **dict.fromkeys(NO_ID_COLUMN, "no id"),
    }
    assert actual == expected, (
        f"Immutable tables without a probe or exclusion: {sorted(actual.keys() - expected.keys())}; "
        f"missing catalog entries: {sorted(expected.keys() - actual.keys())}; "
        f"changed ID privileges: {sorted(name for name in actual.keys() & expected.keys() if actual[name] != expected[name])}"
    )
    assert db.scalar(text("""
        SELECT pg_get_expr(polqual, polrelid) ~ 'SESSION_USER = .app_worker.'
        FROM pg_policy
        WHERE polrelid = 'public.invoice_model_call'::regclass
          AND polname = 'invoice_model_call_update' AND polcmd = 'w'
    """))


def test_catalog_requires_a_probe_or_checked_exclusion_for_every_immutable_table(probe_db):
    _assert_catalog_coverage(probe_db)


@pytest.mark.parametrize("table", ["approved_fact_source", "property_rule"])
def test_catalog_rejects_a_new_id_grant_for_read_only_evidence(probe_db, table):
    probe_db.execute(text(f"GRANT UPDATE (id) ON public.{table} TO app_rw"))
    with pytest.raises(AssertionError, match=f"changed ID privileges:.*{table}"):
        _assert_catalog_coverage(probe_db)


def test_catalog_rejects_an_id_column_on_deletion_evidence(probe_db):
    probe_db.execute(text("ALTER TABLE public.organization_deletion ADD COLUMN id uuid"))
    with pytest.raises(AssertionError, match="changed ID privileges:.*organization_deletion"):
        _assert_catalog_coverage(probe_db)


def test_catalog_guard_fails_when_an_unfamiliar_guard_has_no_classification(probe_db):
    db = probe_db
    db.execute(text("""
        CREATE TABLE public.frozen_id_test_probe (
            id uuid PRIMARY KEY, confirmed boolean NOT NULL, amount numeric NOT NULL
        )
    """))
    db.execute(text("GRANT UPDATE ON public.frozen_id_test_probe TO app_rw"))
    db.execute(text("""
        CREATE FUNCTION public.protect_review_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.confirmed AND (NOT NEW.confirmed OR NEW.amount IS DISTINCT FROM OLD.amount) THEN
                RAISE EXCEPTION 'Confirmed review content cannot change';
            END IF;
            RETURN NEW;
        END;
        $$
    """))
    db.execute(text("""
        CREATE TRIGGER check_review_record BEFORE UPDATE ON public.frozen_id_test_probe
        FOR EACH ROW EXECUTE FUNCTION public.protect_review_record()
    """))
    with pytest.raises(AssertionError, match="Unclassified UPDATE trigger registrations:.*check_review_record"):
        _assert_catalog_coverage(db)


def test_catalog_guard_fails_when_a_classified_table_gets_an_extra_registration(probe_db):
    db = probe_db
    db.execute(text("""
        CREATE TRIGGER check_extra_cost_update BEFORE UPDATE ON public.cost_entry
        FOR EACH ROW EXECUTE FUNCTION public.trg_cost_entry_immutability()
    """))
    with pytest.raises(AssertionError, match="Unclassified UPDATE trigger registrations:.*check_extra_cost_update"):
        _assert_catalog_coverage(db)
