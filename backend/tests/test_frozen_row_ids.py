"""Runtime primary-key probes for GoBD immutability (#920)."""

import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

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
        values["property"] = db.scalar(text("""
            INSERT INTO property (organization_id, name, management_type)
            VALUES (:org, 'Frozen ID probe', 'WEG') RETURNING id
        """), values)
    return values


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
        assert original["updated_at"] == "2026-12-01T00:00:00+00:00"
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


def _payment(db, values):
    bank = db.scalar(text("""
        INSERT INTO bank_account (organization_id, property_id, account_type, label)
        VALUES (:org, :property, 'LAUFEND', 'ID probe account') RETURNING id
    """), values)
    return db.scalar(text("""
        INSERT INTO payment (organization_id, property_id, bank_account_id, direction, amount,
            value_date, payment_type, tenant_profile_id, status, booked_at, booked_by, retention_until)
        VALUES (:org, :property, :bank, 'IN', 100, '2026-01-01', 'KALTMIETE', :tenant,
            'booked', now(), :user_id, '2034-12-31') RETURNING id
    """), {**values, "bank": bank, "tenant": _tenant(db, values)})


def _settlement_run(db, values):
    return db.scalar(text("""
        INSERT INTO settlement_run (organization_id, property_id, run_type,
            period_start, period_end, status, engine_version)
        VALUES (:org, :property, 'WEG_JAHRESABRECHNUNG', '2026-01-01', '2026-12-31',
            'finalized', 'ID probe') RETURNING id
    """), values)


def _settlement_line(db, values):
    return db.scalar(text("""
        INSERT INTO settlement_line (organization_id, settlement_run_id, line_type, label, amount)
        VALUES (:org, :parent, 'SUBTOTAL', 'ID probe', 100) RETURNING id
    """), {**values, "parent": _settlement_run(db, values)})


def _economic_plan(db, values):
    return db.scalar(text("""
        INSERT INTO economic_plan (organization_id, property_id, plan_year, period_start, period_end,
            reserve_contribution_total, status, engine_version)
        VALUES (:org, :property, 2026, '2026-01-01', '2026-12-31', 0,
            'finalized', 'ID probe') RETURNING id
    """), values)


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


# All rows are frozen before the probe. Parents of the line probes are finalized.
# The final three entries have guards outside their named immutability trigger.
FROZEN_ID_PROBES = {
    "cost_entry": (_cost, "P0001"),
    "payment": (_payment, "P0001"),
    "settlement_line": (_settlement_line, "P0001"),
    "economic_plan_line": (_economic_plan_line, "P0001"),
    "invoice_document": (_invoice_document, "23514"),  # guard_invoice_custody
    "resolution_register_entry": (_register_entry, "23514"),  # protect_meeting_source_context
    "dunning_notice": (_issued_notice, "42501"),  # dunning_bound_update
}

# Keep these two explicit until their migrations land. Each fixture leaves the
# finalized row unreferenced so a foreign key cannot give a false pass.
PENDING_FROZEN_ID_PROBES = {
    "settlement_run": (_settlement_run, 1378),
    "economic_plan": (_economic_plan, 1379),
}


@pytest.mark.parametrize("table", sorted(FROZEN_ID_PROBES.keys() - {"cost_entry"}))
def test_frozen_rows_keep_their_ids(probe_db, cost_values, table):
    db = probe_db
    create, refusal = FROZEN_ID_PROBES[table]
    original, replacement = create(db, cost_values), uuid4()
    with _runtime(db, cost_values["org"], cost_values["user_id"]):
        before = _snapshot(db, table, original)
        assert before is not None, f"app_rw cannot see the {table} fixture"
        outcome = _id_change(db, table, original, replacement)
        assert outcome == (refusal, None), f"{table} ID update outcome: {outcome}"
        assert _snapshot(db, table, original) == before
        assert _snapshot(db, table, replacement) is None


@pytest.mark.parametrize("table", PENDING_FROZEN_ID_PROBES)
def test_pending_frozen_rows_are_still_writable_until_their_revision(probe_db, cost_values, table):
    db = probe_db
    create, issue = PENDING_FROZEN_ID_PROBES[table]
    original, replacement = create(db, cost_values), uuid4()
    with _runtime(db, cost_values["org"], cost_values["user_id"]):
        before = _snapshot(db, table, original)
        assert before["status"] == "finalized"
        outcome = _id_change(db, table, original, replacement)
        assert outcome == (1, None), f"{table} no longer matches the pending gap in #{issue}: {outcome}"
        assert _snapshot(db, table, original) is None
        assert _snapshot(db, table, replacement) == {**before, "id": str(replacement)}


# The catalog recognizes the immutability naming convention and historical guards
# from the #920 sweep with different names. Limit the inventory to UPDATE triggers
# that fire in a normal runtime session.
HISTORICAL_GUARDS = (
    "protect_scope_evidence", "protect_scope_grant", "protect_lease_rent_change",
    "guard_special_levy", "guard_special_levy_supersession", "guard_reserve_ledger",
    "guard_organization_ai_confirmation", "protect_person_data_setup", "protect_property_data_setup",
    "protect_property_source_admission", "guard_property_source_admission_review",
    "guard_property_source_classification", "protect_dunning_batch", "protect_master_import_batch",
    "protect_property_creation_receipt", "guard_settlement_run_resolution",
    "guard_settlement_run_recipient", "guard_invoice_model_call",
)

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
    property_source_classification scope_grant
""".split())
NO_ID_COLUMN = set("""
    accounting_scope_unit invoice_upload_admission mandate_legacy_observation
    scope_payment_reconciliation_item dunning_batch dunning_scope_context master_import_batch
    property_creation_receipt special_levy_allocation_supersession settlement_run_resolution
    settlement_run_recipient
""".split())


def _assert_catalog_coverage(db):
    rows = db.execute(text("""
        SELECT DISTINCT c.relname,
               CASE WHEN a.attnum IS NULL THEN 'no id'
                    WHEN has_column_privilege('app_rw', c.oid, a.attnum, 'UPDATE') THEN 'writable'
                    ELSE 'no update' END
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_proc f ON f.oid = t.tgfoid
        LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'id' AND NOT a.attisdropped
        WHERE n.nspname = 'public' AND NOT t.tgisinternal AND t.tgenabled IN ('O', 'A')
          AND t.tgtype & 16 = 16
          AND (t.tgname ~* 'immutab|append_only'
               OR f.proname ~* 'immutab|append_only'
               OR f.proname = ANY(CAST(:historical AS text[])))
    """), {"historical": list(HISTORICAL_GUARDS)})
    actual = dict(rows.all())
    # The model metering ledger has an app_worker-only UPDATE policy and a
    # whole-row reservation guard. An app_rw login cannot UPDATE any of its rows.
    expected = {
        **dict.fromkeys(FROZEN_ID_PROBES.keys() | PENDING_FROZEN_ID_PROBES.keys(), "writable"),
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


def test_catalog_guard_fails_when_an_immutable_table_has_no_probe(probe_db):
    db = probe_db
    db.execute(text("CREATE TABLE public.frozen_id_test_probe (id uuid PRIMARY KEY)"))
    db.execute(text("GRANT UPDATE ON public.frozen_id_test_probe TO app_rw"))
    db.execute(text("""
        CREATE TRIGGER frozen_id_test_immutability BEFORE UPDATE ON public.frozen_id_test_probe
        FOR EACH ROW EXECUTE FUNCTION public.trg_cost_entry_immutability()
    """))
    with pytest.raises(AssertionError, match="Immutable tables without a probe or exclusion:.*frozen_id_test_probe"):
        _assert_catalog_coverage(db)
