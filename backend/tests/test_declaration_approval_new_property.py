"""Persistence contract for approved declaration facts and their provenance."""

from __future__ import annotations

import json
import os
import uuid
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import psycopg2
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint, delete, event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.models import Base
from app.models.approved_fact_source import ApprovedFactSource
from app.models.audit_event import AuditEvent
from app.models.declaration_candidate import (
    DeclarationCandidate,
    DeclarationCandidateEvidence,
    DeclarationCandidateIssue,
)
from app.models.declaration_import import DeclarationImport, DeclarationImportDocument
from app.models.property import Property
from app.models.property_assignment import PropertyAssignment
from app.models.property_document import PropertyDocument
from app.models.property_document_relation import PropertyDocumentRelation
from app.models.property_legal_reference import PropertyLegalReference
from app.models.property_rule import PropertyRule, PropertyRuleSource
from app.models.unit import Unit
from app.declarations.pipeline import _candidate_drafts
from app.declarations.schemas import (
    AdditionalFactPayload,
    DocumentInventoryOutput,
    ReconciliationOutput,
    RulePayload,
)


APPROVAL_TABLES = frozenset(
    {
        "property_legal_reference",
        "property_assignment",
        "property_document_relation",
        "property_rule",
        "property_rule_relation",
        "property_rule_source",
        "approved_fact_source",
    }
)

UPDATE_COLUMNS = {
    "property_legal_reference": {"status", "valid_to", "updated_at"},
    "property_assignment": {"status", "valid_to", "updated_at"},
    "property_document_relation": {"status", "updated_at"},
    "property_rule": {"status", "valid_to", "search_text", "updated_at"},
    "approved_fact_source": {"status", "valid_to", "updated_at"},
    "property_rule_relation": set(),
    "property_rule_source": set(),
}

EXPECTED_INDEXES = {
    "property_legal_reference": {"ix_property_legal_reference_org_property", "ix_property_legal_reference_source_import"},
    "property_assignment": {"ix_property_assignment_org_property", "ix_property_assignment_unit_property", "ix_property_assignment_source_import"},
    "property_document_relation": {"ix_property_document_relation_org_property", "ix_property_document_relation_source_document", "ix_property_document_relation_target_document", "ix_property_document_relation_source_import"},
    "property_rule": {"ix_property_rule_org_property", "ix_property_rule_source_import", "ix_property_rule_approved_by"},
    "property_rule_relation": {"ix_property_rule_relation_org_property", "ix_property_rule_relation_source_rule", "ix_property_rule_relation_target_rule", "ix_property_rule_relation_source_import"},
    "property_rule_source": {"ix_property_rule_source_org_property", "ix_property_rule_source_rule", "ix_property_rule_source_document"},
    "approved_fact_source": {"ix_approved_fact_source_org_property", "ix_approved_fact_source_subject_field", "ix_approved_fact_source_document", "ix_approved_fact_source_source_import"},
}

EXPECTED_CHECKS = {
    "property_legal_reference": {"ck_property_legal_reference_status", "ck_property_legal_reference_validity"},
    "property_assignment": {"ck_property_assignment_status", "ck_property_assignment_validity"},
    "property_document_relation": {
        "ck_property_document_relation_type",
        "ck_property_document_relation_status",
        "ck_property_document_relation_distinct_documents",
    },
    "property_rule": {"ck_property_rule_status", "ck_property_rule_validity"},
    "property_rule_relation": {"ck_property_rule_relation_type", "ck_property_rule_relation_distinct_rules"},
    "property_rule_source": {"ck_property_rule_source_positive_page", "ck_property_rule_source_nonblank_quote"},
    "approved_fact_source": {
        "ck_approved_fact_source_status",
        "ck_approved_fact_source_validity",
        "ck_approved_fact_source_lifecycle",
        "ck_approved_fact_source_positive_page",
        "ck_approved_fact_source_nonblank_quote",
        "ck_approved_fact_source_fingerprint",
    },
}


def _declaration_alembic_config() -> Config:
    config = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    config.set_main_option("sqlalchemy.url", os.environ["HV_DATABASE_URL_SYNC"])
    config.attributes["hv_declaration_test_database"] = True
    config.set_main_option(
        "script_location", os.path.join(os.path.dirname(__file__), "..", "migrations")
    )
    return config


async def _set_org(session, organization_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT set_config('app.current_org_id', :organization_id, true)"),
        {"organization_id": str(organization_id)},
    )


async def _insert_approval_graph(session, organization_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Insert a dependency-valid row for every 0025 table through app_rw."""
    ids = {name: uuid.uuid4() for name in (
        "property", "unit", "document_a", "document_b", "import", "legal",
        "assignment", "document_relation", "rule_a", "rule_b", "rule_relation",
        "rule_source", "fact_source",
    )}
    await session.execute(text("""
        INSERT INTO property (id, organization_id, name, management_type)
        VALUES (:id, :org, 'Approval graph', 'WEG')
    """), {"id": ids["property"], "org": organization_id})
    await session.execute(text("""
        INSERT INTO unit (id, organization_id, property_id, number, usage_type)
        VALUES (:id, :org, :property_id, '1', 'WOHNUNG')
    """), {"id": ids["unit"], "org": organization_id, "property_id": ids["property"]})
    for key, title in (("document_a", "Declaration"), ("document_b", "Amendment")):
        await session.execute(text("""
            INSERT INTO property_document (
                id, organization_id, property_id, doc_type, title, original_filename,
                mime_type, content_byte_size, content_sha256, storage_uri,
                storage_backend, page_count, uploaded_by
            ) VALUES (
                :id, :org, :property_id, 'DECLARATION', :title, :filename,
                'application/pdf', 1, :sha, :uri, 'LOCAL', 1, :user_id
            )
        """), {"id": ids[key], "org": organization_id, "property_id": ids["property"], "title": title,
                  "filename": f"{key}.pdf", "sha": "a" * 64 if key == "document_a" else "b" * 64,
                  "uri": f"documents/{ids[key]}", "user_id": user_id})
    await session.execute(text("""
        INSERT INTO declaration_import (
            id, organization_id, mode, target_property_id, status, initiated_by, max_cost_usd
        ) VALUES (:id, :org, 'EXISTING_PROPERTY', :property_id, 'DRAFT', :user_id, 1)
    """), {"id": ids["import"], "org": organization_id, "property_id": ids["property"], "user_id": user_id})
    common = {"org": organization_id, "property_id": ids["property"], "import_id": ids["import"], "unit_id": ids["unit"], "user_id": user_id}
    await session.execute(text("""
        INSERT INTO property_legal_reference (id, organization_id, property_id, reference_type, details_json, source_import_id)
        VALUES (:id, :org, :property_id, 'LAND_REGISTER', '{}'::jsonb, :import_id)
    """), {**common, "id": ids["legal"]})
    await session.execute(text("""
        INSERT INTO property_assignment (id, organization_id, property_id, unit_id, stable_key, assignment_type, designation, details_json, source_import_id)
        VALUES (:id, :org, :property_id, :unit_id, 'assignment:1', 'SPECIAL_USE', 'Parking', '{}'::jsonb, :import_id)
    """), {**common, "id": ids["assignment"]})
    await session.execute(text("""
        INSERT INTO property_document_relation (id, organization_id, property_id, source_document_id, target_document_id, relation_type, source_import_id)
        VALUES (:id, :org, :property_id, :source_document_id, :target_document_id, 'AMENDS', :import_id)
    """), {**common, "id": ids["document_relation"], "source_document_id": ids["document_b"], "target_document_id": ids["document_a"]})
    for key, stable_key in (("rule_a", "rule:heating-v1"), ("rule_b", "rule:heating-v2")):
        await session.execute(text("""
            INSERT INTO property_rule (
                id, organization_id, property_id, stable_key, topic, title, summary,
                scope_json, effect_json, source_import_id, approved_by, approved_at
            ) VALUES (
                :id, :org, :property_id, :stable_key, 'heating_costs', :title, 'Rule',
                '{}'::jsonb, '{}'::jsonb, :import_id, :user_id, now()
            )
        """), {**common, "id": ids[key], "stable_key": stable_key, "title": stable_key})
    await session.execute(text("""
        INSERT INTO property_rule_relation (id, organization_id, property_id, source_rule_id, target_rule_id, relation_type, source_import_id)
        VALUES (:id, :org, :property_id, :source_rule_id, :target_rule_id, 'SUPERSEDES', :import_id)
    """), {**common, "id": ids["rule_relation"], "source_rule_id": ids["rule_b"], "target_rule_id": ids["rule_a"]})
    await session.execute(text("""
        INSERT INTO property_rule_source (id, organization_id, property_id, property_rule_id, property_document_id, pdf_page, quote)
        VALUES (:id, :org, :property_id, :rule_id, :document_id, 1, '§ 8 Absatz 5')
    """), {**common, "id": ids["rule_source"], "rule_id": ids["rule_a"], "document_id": ids["document_a"]})
    await session.execute(text("""
        INSERT INTO approved_fact_source (
            id, organization_id, property_id, subject_kind, subject_id, field_key,
            approved_value_json, value_fingerprint, valid_from, property_document_id,
            pdf_page, quote, source_import_id
        ) VALUES (
            :id, :org, :property_id, 'PROPERTY', :property_id, 'street',
            CAST(:value AS jsonb), :fingerprint, now() - interval '1 day', :document_id,
            1, 'Hauptstraße 1', :import_id
        )
    """), {**common, "id": ids["fact_source"], "document_id": ids["document_a"],
              "value": json.dumps("Hauptstraße 1"), "fingerprint": "c" * 64})
    return ids


@pytest.mark.asyncio
async def test_approval_tables_have_tenant_and_property_columns(migrator_session) -> None:
    result = await migrator_session.execute(
        text(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = ANY(:tables)
              AND column_name IN ('organization_id', 'property_id')
            """
        ),
        {"tables": sorted(APPROVAL_TABLES)},
    )
    columns = {(row.table_name, row.column_name) for row in result}
    for table in APPROVAL_TABLES:
        assert (table, "organization_id") in columns
        assert (table, "property_id") in columns


@pytest.mark.asyncio
async def test_approval_tables_have_exact_app_rw_table_privileges(migrator_session) -> None:
    result = await migrator_session.execute(
        text(
            """
            SELECT table_name, privilege_type
            FROM information_schema.table_privileges
            WHERE table_schema = 'public'
              AND grantee = 'app_rw'
              AND table_name = ANY(:tables)
            """
        ),
        {"tables": sorted(APPROVAL_TABLES)},
    )
    grants: dict[str, set[str]] = {table: set() for table in APPROVAL_TABLES}
    for row in result:
        grants[row.table_name].add(row.privilege_type)
    for table, privileges in grants.items():
        assert {"SELECT", "INSERT"}.issubset(privileges), table
        assert not ({"UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"} & privileges), table


@pytest.mark.asyncio
async def test_approval_tables_have_exact_app_rw_update_columns(migrator_session) -> None:
    result = await migrator_session.execute(
        text(
            """
            SELECT table_name, column_name
            FROM information_schema.column_privileges
            WHERE table_schema = 'public'
              AND grantee = 'app_rw'
              AND privilege_type = 'UPDATE'
              AND table_name = ANY(:tables)
            """
        ),
        {"tables": sorted(APPROVAL_TABLES)},
    )
    actual: dict[str, set[str]] = {table: set() for table in APPROVAL_TABLES}
    for row in result:
        actual[row.table_name].add(row.column_name)
    assert actual == UPDATE_COLUMNS


@pytest.mark.asyncio
async def test_0025_database_metadata_matches_declared_indexes_and_checks(migrator_session) -> None:
    for table, expected_indexes in EXPECTED_INDEXES.items():
        result = await migrator_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = :table"),
            {"table": table},
        )
        database_indexes = {row.indexname for row in result}
        assert expected_indexes <= database_indexes
        model_indexes = {index.name for index in Base.metadata.tables[table].indexes}
        assert expected_indexes == model_indexes
    checks = await migrator_session.execute(text("""
        SELECT conname FROM pg_constraint
        WHERE conrelid IN ('declaration_import'::regclass, 'declaration_candidate'::regclass)
          AND contype = 'c'
    """))
    names = {row.conname for row in checks}
    assert {"ck_declaration_import_approval_result_fields", "ck_declaration_candidate_corrected_value"} <= names
    assert "ck_declaration_import_approval_result_fields" in {
        constraint.name for constraint in Base.metadata.tables["declaration_import"].constraints
    }
    assert "ck_declaration_candidate_corrected_value" in {
        constraint.name for constraint in Base.metadata.tables["declaration_candidate"].constraints
    }
    checks = await migrator_session.execute(text("""
        SELECT tables.relname AS table_name, constraints.conname
        FROM pg_constraint AS constraints
        JOIN pg_class AS tables ON tables.oid = constraints.conrelid
        WHERE tables.relname = ANY(:tables)
          AND constraints.contype = 'c'
    """), {"tables": sorted(APPROVAL_TABLES)})
    database_checks: dict[str, set[str]] = {table: set() for table in APPROVAL_TABLES}
    for row in checks:
        database_checks[row.table_name].add(row.conname)
    assert database_checks == EXPECTED_CHECKS
    for table, expected_checks in EXPECTED_CHECKS.items():
        model_checks = {
            constraint.name
            for constraint in Base.metadata.tables[table].constraints
            if isinstance(constraint, CheckConstraint)
        }
        assert model_checks == expected_checks


def test_0024_to_0025_backfills_legacy_applied_imports(seed_data) -> None:
    property_id = uuid.uuid4()
    applied_import_id = uuid.uuid4()
    draft_import_id = uuid.uuid4()
    corrected_candidate_id = uuid.uuid4()
    missing_value_candidate_id = uuid.uuid4()
    json_null_candidate_id = uuid.uuid4()
    legacy_corrected_value = {"kind": "TEXT", "value": "Talstraße 112"}
    post_0025_correction = {"kind": "TEXT", "value": "Kurfürstenstraße 7"}
    sync_url = os.environ["HV_DATABASE_URL_SYNC"]
    config = _declaration_alembic_config()
    database_at_head = True

    try:
        # This test already destroys later schemas. Clear synthetic source rows
        # before crossing the populated-origin rollback guard, not its trigger.
        from tests.conftest import clear_disposable_source_context
        with psycopg2.connect(sync_url) as connection, connection.cursor() as cursor:
            clear_disposable_source_context(cursor)
        command.downgrade(config, "0024")
        database_at_head = False
        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO property (
                        id, organization_id, name, street, zip_code, city, management_type
                    ) VALUES (%s, %s, 'Legacy approval property', '', '', '', 'WEG')
                    """,
                    (str(property_id), str(seed_data["org_a_id"])),
                )
                for import_id, status in (
                    (applied_import_id, "APPLIED"),
                    (draft_import_id, "DRAFT"),
                ):
                    cursor.execute(
                        """
                        INSERT INTO declaration_import (
                            id, organization_id, mode, target_property_id, status,
                            initiated_by, approved_by, approved_at, applied_property_id,
                            max_cost_usd
                        ) VALUES (
                            %s, %s, 'EXISTING_PROPERTY', %s, %s,
                            %s, %s, CASE WHEN %s = 'APPLIED' THEN now() END,
                            %s, 1
                        )
                        """,
                        (
                            str(import_id),
                            str(seed_data["org_a_id"]),
                            str(property_id),
                            status,
                            str(seed_data["user_a_admin_id"]),
                            str(seed_data["user_a_admin_id"]) if status == "APPLIED" else None,
                            status,
                            str(property_id) if status == "APPLIED" else None,
                        ),
                    )
                cursor.execute(
                    """
                    INSERT INTO declaration_candidate (
                        id, organization_id, import_id, stable_key, candidate_type,
                        subject_key, field_key, operation, proposed_value_json,
                        confidence, risk_class, requires_individual_review,
                        review_status, reviewed_by, reviewed_at
                    ) VALUES (
                        %s, %s, %s, 'legacy-corrected-street', 'PROPERTY_FIELD',
                        'property', 'street', 'UPDATE', %s::jsonb,
                        0.95, 'LOW', false,
                        'CORRECTED', %s, now()
                    )
                    """,
                    (
                        str(corrected_candidate_id),
                        str(seed_data["org_a_id"]),
                        str(applied_import_id),
                        json.dumps(legacy_corrected_value),
                        str(seed_data["user_a_admin_id"]),
                    ),
                )
                cursor.execute(
                    """
                    INSERT INTO declaration_candidate (
                        id, organization_id, import_id, stable_key, candidate_type,
                        subject_key, field_key, operation, proposed_value_json,
                        confidence, risk_class, requires_individual_review,
                        review_status, reviewed_by, reviewed_at
                    ) VALUES (
                        %s, %s, %s, 'legacy-corrected-json-null', 'PROPERTY_FIELD',
                        'property', 'zip_code', 'UPDATE', 'null'::jsonb,
                        0.95, 'LOW', false,
                        'CORRECTED', %s, now()
                    )
                    """,
                    (
                        str(json_null_candidate_id),
                        str(seed_data["org_a_id"]),
                        str(applied_import_id),
                        str(seed_data["user_a_admin_id"]),
                    ),
                )
                cursor.execute(
                    """
                    INSERT INTO declaration_candidate (
                        id, organization_id, import_id, stable_key, candidate_type,
                        subject_key, field_key, operation, proposed_value_json,
                        confidence, risk_class, requires_individual_review,
                        review_status, reviewed_by, reviewed_at
                    ) VALUES (
                        %s, %s, %s, 'legacy-corrected-without-value', 'PROPERTY_FIELD',
                        'property', 'city', 'UPDATE', NULL,
                        0.95, 'LOW', false,
                        'CORRECTED', %s, now()
                    )
                    """,
                    (
                        str(missing_value_candidate_id),
                        str(seed_data["org_a_id"]),
                        str(applied_import_id),
                        str(seed_data["user_a_admin_id"]),
                    ),
                )

        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT status, applied_property_id FROM declaration_import WHERE id = %s",
                    (str(applied_import_id),),
                )
                assert cursor.fetchone() == ("APPLIED", str(property_id))

        # Rehearse only the historical migration under test; later populated
        # security boundaries deliberately reject this backward round-trip.
        command.upgrade(config, "0025")
        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT status, applied_property_id, approval_idempotency_key,
                           approval_result_json
                    FROM declaration_import
                    WHERE id IN (%s, %s)
                    ORDER BY id = %s DESC
                    """,
                    (str(applied_import_id), str(draft_import_id), str(applied_import_id)),
                )
                applied_row, draft_row = cursor.fetchall()
                cursor.execute(
                    """
                    SELECT review_status, proposed_value_json, corrected_value_json
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(corrected_candidate_id),),
                )
                corrected_candidate_row = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT review_status, proposed_value_json, corrected_value_json
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(missing_value_candidate_id),),
                )
                missing_value_candidate_row = cursor.fetchone()
                cursor.execute(
                    """
                    SELECT review_status, proposed_value_json IS NULL,
                           jsonb_typeof(proposed_value_json),
                           corrected_value_json IS NULL
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(json_null_candidate_id),),
                )
                json_null_candidate_row = cursor.fetchone()

        assert applied_row[:3] == (
            "APPLIED",
            str(property_id),
            f"legacy-0025-{applied_import_id}",
        )
        assert applied_row[3] == {
            "legacy_migration": "0025_declaration_approval_backfill",
            "applied_property_id": str(property_id),
        }
        assert draft_row[0] == "DRAFT"
        assert draft_row[1:] == (None, None, None)
        assert corrected_candidate_row == (
            "CORRECTED",
            legacy_corrected_value,
            legacy_corrected_value,
        )
        assert missing_value_candidate_row == (
            "NEEDS_CLARIFICATION",
            None,
            None,
        )
        assert json_null_candidate_row == (
            "NEEDS_CLARIFICATION",
            False,
            "null",
            True,
        )

        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE declaration_candidate
                    SET corrected_value_json = %s::jsonb
                    WHERE id = %s
                    """,
                    (json.dumps(post_0025_correction), str(corrected_candidate_id)),
                )
                cursor.execute(
                    """
                    SELECT proposed_value_json, corrected_value_json
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(corrected_candidate_id),),
                )
                pre_downgrade_candidate_values = cursor.fetchone()

        assert pre_downgrade_candidate_values == (
            legacy_corrected_value,
            post_0025_correction,
        )

        command.downgrade(config, "0024")
        database_at_head = False
        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT review_status, proposed_value_json
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(corrected_candidate_id),),
                )
                downgraded_candidate_row = cursor.fetchone()

        assert downgraded_candidate_row == (
            "NEEDS_CLARIFICATION",
            legacy_corrected_value,
        )

        command.upgrade(config, "head")
        database_at_head = True
        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT review_status, proposed_value_json, corrected_value_json
                    FROM declaration_candidate
                    WHERE id = %s
                    """,
                    (str(corrected_candidate_id),),
                )
                reupgraded_candidate_row = cursor.fetchone()

        assert reupgraded_candidate_row == (
            "NEEDS_CLARIFICATION",
            legacy_corrected_value,
            None,
        )
    finally:
        if not database_at_head:
            command.upgrade(config, "head")
        with psycopg2.connect(sync_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM declaration_candidate WHERE id IN (%s, %s, %s)",
                    (
                        str(corrected_candidate_id),
                        str(missing_value_candidate_id),
                        str(json_null_candidate_id),
                    ),
                )
                cursor.execute(
                    "DELETE FROM declaration_import WHERE id IN (%s, %s)",
                    (str(applied_import_id), str(draft_import_id)),
                )
                cursor.execute("DELETE FROM property WHERE id = %s", (str(property_id),))


@pytest.mark.asyncio
async def test_approval_graph_is_tenant_isolated_and_composite_edges_are_enforced(app_rw_session, seed_data) -> None:
    await _set_org(app_rw_session, seed_data["org_a_id"])
    ids = await _insert_approval_graph(app_rw_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    await _set_org(app_rw_session, seed_data["org_b_id"])
    for table in APPROVAL_TABLES:
        result = await app_rw_session.execute(text(f'SELECT count(*) FROM "{table}"'))
        assert result.scalar_one() == 0
    # RLS is distinct from a missing INSERT grant: an org B context cannot claim org A.
    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""
                INSERT INTO property_legal_reference (organization_id, property_id, reference_type, details_json, source_import_id)
                VALUES (:org, :property_id, 'LAND_REGISTER', '{}'::jsonb, :import_id)
            """), {"org": seed_data["org_a_id"], "property_id": ids["property"], "import_id": ids["import"]})

    # A property-scoped composite FK rejects a same-org reference to a foreign-property unit.
    foreign_property = uuid.uuid4()
    foreign_unit = uuid.uuid4()
    await app_rw_session.execute(text("""
        INSERT INTO property (id, organization_id, name, management_type)
        VALUES (:property_id, :org, 'Foreign property', 'WEG')
    """), {"property_id": foreign_property, "org": seed_data["org_b_id"]})
    await app_rw_session.execute(text("""
        INSERT INTO unit (id, organization_id, property_id, number, usage_type)
        VALUES (:id, :org, :property_id, '2', 'WOHNUNG')
    """), {"id": foreign_unit, "org": seed_data["org_b_id"], "property_id": foreign_property})
    await _set_org(app_rw_session, seed_data["org_a_id"])
    with pytest.raises(DBAPIError, match="foreign key"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""
                INSERT INTO property_assignment (organization_id, property_id, unit_id, stable_key, assignment_type, designation, details_json, source_import_id)
                VALUES (:org, :property_id, :unit_id, 'cross-property', 'SPECIAL_USE', 'Nope', '{}'::jsonb, :import_id)
            """), {"org": seed_data["org_a_id"], "property_id": ids["property"], "unit_id": foreign_unit, "import_id": ids["import"]})


@pytest.mark.asyncio
async def test_approval_lifecycle_grants_allow_only_lifecycle_fields(app_rw_session, seed_data) -> None:
    await _set_org(app_rw_session, seed_data["org_a_id"])
    ids = await _insert_approval_graph(app_rw_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    # Each granted lifecycle/projection update is usable by app_rw.
    await app_rw_session.execute(text("UPDATE property_legal_reference SET updated_at=now() WHERE id=:id"), {"id": ids["legal"]})
    await app_rw_session.execute(text("UPDATE property_legal_reference SET status='SUPERSEDED', valid_to=now() WHERE id=:id"), {"id": ids["legal"]})
    await app_rw_session.execute(text("UPDATE property_assignment SET updated_at=now() WHERE id=:id"), {"id": ids["assignment"]})
    await app_rw_session.execute(text("UPDATE property_assignment SET status='SUPERSEDED', valid_to=now() WHERE id=:id"), {"id": ids["assignment"]})
    await app_rw_session.execute(text("UPDATE property_document_relation SET updated_at=now() WHERE id=:id"), {"id": ids["document_relation"]})
    await app_rw_session.execute(text("UPDATE property_document_relation SET status='SUPERSEDED' WHERE id=:id"), {"id": ids["document_relation"]})
    await app_rw_session.execute(text("UPDATE property_rule SET search_text=:text, updated_at=now(), valid_to=now(), status='NEEDS_CLARIFICATION' WHERE id=:id"), {"id": ids["rule_a"], "text": "x" * 100000})
    await app_rw_session.execute(text("UPDATE approved_fact_source SET updated_at=now() WHERE id=:id"), {"id": ids["fact_source"]})
    await app_rw_session.execute(text("UPDATE approved_fact_source SET status='SUPERSEDED', valid_to=now() WHERE id=:id"), {"id": ids["fact_source"]})
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("UPDATE property_rule SET title='Mutable?' WHERE id=:id"), {"id": ids["rule_b"]})
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("DELETE FROM property_rule_source WHERE id=:id"), {"id": ids["rule_source"]})
    with pytest.raises(DBAPIError, match="100000"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("UPDATE property_rule SET search_text=:text WHERE id=:id"), {"id": ids["rule_b"], "text": "x" * 100001})


@pytest.mark.asyncio
async def test_applied_import_requires_the_complete_idempotency_result_pair(app_rw_session, seed_data) -> None:
    await _set_org(app_rw_session, seed_data["org_a_id"])
    ids = await _insert_approval_graph(app_rw_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    with pytest.raises(DBAPIError, match="approval_result_fields"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""
                UPDATE declaration_import
                SET status = 'APPLIED', approved_by = :user_id, approved_at = now(),
                    applied_property_id = :property_id
                WHERE id = :import_id
            """), {"user_id": seed_data["user_a_admin_id"], "property_id": ids["property"], "import_id": ids["import"]})
    with pytest.raises(DBAPIError, match="approval_result_fields"):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text("""
                UPDATE declaration_import
                SET approval_idempotency_key = 'approval-result-test-0001'
                WHERE id = :import_id
            """), {"import_id": ids["import"]})


@pytest.mark.asyncio
async def test_migrator_triggers_freeze_omitted_authoritative_fields_and_enforce_lifecycles(migrator_session, seed_data) -> None:
    ids = await _insert_approval_graph(migrator_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    # app_migrator bypasses grants: these failures prove the triggers, not ACLs.
    for column, expression in (("id", "gen_random_uuid()"), ("created_at", "created_at + interval '1 second'"), ("valid_from", "valid_from + interval '1 second'"), ("quote", "'rewritten'")):
        with pytest.raises(DBAPIError):
            async with migrator_session.begin_nested():
                await migrator_session.execute(text(f"UPDATE approved_fact_source SET {column} = {expression} WHERE id = :id"), {"id": ids["fact_source"]})
    await migrator_session.execute(text("UPDATE approved_fact_source SET updated_at = now() WHERE id = :id"), {"id": ids["fact_source"]})
    await migrator_session.execute(text("UPDATE approved_fact_source SET status='SUPERSEDED', valid_to=now() WHERE id = :id"), {"id": ids["fact_source"]})
    with pytest.raises(DBAPIError):
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE approved_fact_source SET status='EFFECTIVE', valid_to=NULL WHERE id = :id"), {"id": ids["fact_source"]})
    for column, expression in (("id", "gen_random_uuid()"), ("created_at", "created_at + interval '1 second'"), ("valid_from", "now()"), ("title", "'rewritten'")):
        with pytest.raises(DBAPIError):
            async with migrator_session.begin_nested():
                await migrator_session.execute(text(f"UPDATE property_rule SET {column} = {expression} WHERE id = :id"), {"id": ids["rule_a"]})
    await migrator_session.execute(text("UPDATE property_rule SET updated_at=now(), search_text='projection', valid_to=now() WHERE id=:id"), {"id": ids["rule_a"]})
    await migrator_session.execute(text("UPDATE property_rule SET status='NEEDS_CLARIFICATION' WHERE id=:id"), {"id": ids["rule_a"]})
    await migrator_session.execute(text("UPDATE property_rule SET status='EFFECTIVE' WHERE id=:id"), {"id": ids["rule_a"]})
    await migrator_session.execute(text("UPDATE property_rule SET status='SUPERSEDED' WHERE id=:id"), {"id": ids["rule_a"]})
    with pytest.raises(DBAPIError):
        async with migrator_session.begin_nested():
            await migrator_session.execute(text("UPDATE property_rule SET status='EFFECTIVE' WHERE id=:id"), {"id": ids["rule_a"]})
    await migrator_session.execute(text("UPDATE property_rule SET status='RETRACTED' WHERE id=:id"), {"id": ids["rule_b"]})


@pytest.mark.asyncio
async def test_every_approval_table_rejects_cross_tenant_insert_delete_and_immutable_update(app_rw_session, seed_data) -> None:
    await _set_org(app_rw_session, seed_data["org_a_id"])
    ids = await _insert_approval_graph(app_rw_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    inserts = {
        "property_legal_reference": "(organization_id, property_id, reference_type, details_json, source_import_id) VALUES (:org, :property, 'LAND_REGISTER', '{}'::jsonb, :imp)",
        "property_assignment": "(organization_id, property_id, stable_key, assignment_type, designation, details_json, source_import_id) VALUES (:org, :property, 'rls-assignment', 'SPECIAL_USE', 'RLS', '{}'::jsonb, :imp)",
        "property_document_relation": "(organization_id, property_id, source_document_id, target_document_id, relation_type, source_import_id) VALUES (:org, :property, :doc_b, :doc_a, 'AMENDS', :imp)",
        "property_rule": "(organization_id, property_id, stable_key, topic, title, summary, scope_json, effect_json, source_import_id, approved_by, approved_at) VALUES (:org, :property, 'rls-rule', 'topic', 'RLS', 'RLS', '{}'::jsonb, '{}'::jsonb, :imp, :user_id, now())",
        "property_rule_relation": "(organization_id, property_id, source_rule_id, target_rule_id, relation_type, source_import_id) VALUES (:org, :property, :rule_b, :rule_a, 'SUPERSEDES', :imp)",
        "property_rule_source": "(organization_id, property_id, property_rule_id, property_document_id, pdf_page, quote) VALUES (:org, :property, :rule_a, :doc_a, 9, 'RLS')",
        "approved_fact_source": "(organization_id, property_id, subject_kind, subject_id, field_key, approved_value_json, value_fingerprint, valid_from, property_document_id, pdf_page, quote, source_import_id) VALUES (:org, :property, 'PROPERTY', :property, 'rls', '{}'::jsonb, 'dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd', now(), :doc_a, 9, 'RLS', :imp)",
    }
    row_ids = {
        "property_legal_reference": ids["legal"], "property_assignment": ids["assignment"],
        "property_document_relation": ids["document_relation"], "property_rule": ids["rule_a"],
        "property_rule_relation": ids["rule_relation"], "property_rule_source": ids["rule_source"],
        "approved_fact_source": ids["fact_source"],
    }
    immutable_columns = {
        "property_legal_reference": "reference_type='MUTABLE'", "property_assignment": "designation='MUTABLE'",
        "property_document_relation": "relation_type='REFERENCES'", "property_rule": "title='MUTABLE'",
        "property_rule_relation": "relation_type='CONFLICTS'", "property_rule_source": "quote='MUTABLE'",
        "approved_fact_source": "quote='MUTABLE'",
    }
    params = {"org": seed_data["org_a_id"], "property": ids["property"], "imp": ids["import"], "doc_a": ids["document_a"], "doc_b": ids["document_b"], "rule_a": ids["rule_a"], "rule_b": ids["rule_b"], "user_id": seed_data["user_a_admin_id"]}
    await _set_org(app_rw_session, seed_data["org_b_id"])
    for table, values in inserts.items():
        with pytest.raises(DBAPIError, match="row-level security"):
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text(f"INSERT INTO {table} {values}"), params)
    await _set_org(app_rw_session, seed_data["org_a_id"])
    for table, row_id in row_ids.items():
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text(f"DELETE FROM {table} WHERE id=:id"), {"id": row_id})
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(text(f"UPDATE {table} SET {immutable_columns[table]} WHERE id=:id"), {"id": row_id})


@pytest.mark.asyncio
async def test_all_0025_property_scoped_child_edges_reject_cross_property_and_cross_tenant_rows(migrator_session, seed_data) -> None:
    primary = await _insert_approval_graph(migrator_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    same_org_other_property = await _insert_approval_graph(migrator_session, seed_data["org_a_id"], seed_data["user_a_admin_id"])
    foreign = await _insert_approval_graph(migrator_session, seed_data["org_b_id"], seed_data["user_b_admin_id"])

    async def rejects_fk(statement: str, values: dict) -> None:
        with pytest.raises(DBAPIError, match="foreign key"):
            async with migrator_session.begin_nested():
                await migrator_session.execute(text(statement), values)

    common = {"org": seed_data["org_a_id"], "property": primary["property"], "imp": primary["import"], "user": seed_data["user_a_admin_id"], "doc_a": primary["document_a"], "doc_b": primary["document_b"], "rule_a": primary["rule_a"], "rule_b": primary["rule_b"]}
    await rejects_fk("""INSERT INTO property_assignment (organization_id, property_id, unit_id, stable_key, assignment_type, designation, details_json, source_import_id) VALUES (:org,:property,:unit,'cross-property-unit','SPECIAL_USE','x','{}'::jsonb,:imp)""", {**common, "unit": same_org_other_property["unit"]})
    await rejects_fk("""INSERT INTO property_document_relation (organization_id, property_id, source_document_id, target_document_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'AMENDS',:imp)""", {**common, "source": same_org_other_property["document_a"], "target": primary["document_b"]})
    await rejects_fk("""INSERT INTO property_document_relation (organization_id, property_id, source_document_id, target_document_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'SUPPLEMENTS',:imp)""", {**common, "source": primary["document_a"], "target": same_org_other_property["document_b"]})
    await rejects_fk("""INSERT INTO property_document_relation (organization_id, property_id, source_document_id, target_document_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'REFERENCES',:imp)""", {**common, "source": primary["document_a"], "target": primary["document_b"], "imp": foreign["import"]})
    await rejects_fk("""INSERT INTO property_legal_reference (organization_id, property_id, reference_type, details_json, source_import_id) VALUES (:org,:property,'LAND_REGISTER','{}'::jsonb,:imp)""", {**common, "imp": foreign["import"]})
    await rejects_fk("""INSERT INTO property_rule (organization_id, property_id, stable_key, topic, title, summary, scope_json, effect_json, source_import_id, approved_by, approved_at) VALUES (:org,:property,'foreign-import','t','t','s','{}'::jsonb,'{}'::jsonb,:imp,:user,now())""", {**common, "imp": foreign["import"]})
    await rejects_fk("""INSERT INTO property_rule (organization_id, property_id, stable_key, topic, title, summary, scope_json, effect_json, source_import_id, approved_by, approved_at) VALUES (:org,:property,'foreign-user','t','t','s','{}'::jsonb,'{}'::jsonb,:imp,:user,now())""", {**common, "user": seed_data["user_b_admin_id"]})
    await rejects_fk("""INSERT INTO property_rule_relation (organization_id, property_id, source_rule_id, target_rule_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'SUPERSEDES',:imp)""", {**common, "source": same_org_other_property["rule_a"], "target": primary["rule_b"]})
    await rejects_fk("""INSERT INTO property_rule_relation (organization_id, property_id, source_rule_id, target_rule_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'SUPPLEMENTS',:imp)""", {**common, "source": primary["rule_a"], "target": same_org_other_property["rule_b"]})
    await rejects_fk("""INSERT INTO property_rule_relation (organization_id, property_id, source_rule_id, target_rule_id, relation_type, source_import_id) VALUES (:org,:property,:source,:target,'CONFLICTS',:imp)""", {**common, "source": primary["rule_a"], "target": primary["rule_b"], "imp": foreign["import"]})
    await rejects_fk("""INSERT INTO property_rule_source (organization_id, property_id, property_rule_id, property_document_id, pdf_page, quote) VALUES (:org,:property,:rule,:document,12,'x')""", {**common, "rule": same_org_other_property["rule_a"], "document": primary["document_a"]})
    await rejects_fk("""INSERT INTO property_rule_source (organization_id, property_id, property_rule_id, property_document_id, pdf_page, quote) VALUES (:org,:property,:rule,:document,13,'x')""", {**common, "rule": primary["rule_a"], "document": same_org_other_property["document_a"]})
    await rejects_fk("""INSERT INTO approved_fact_source (organization_id, property_id, subject_kind, subject_id, field_key, approved_value_json, value_fingerprint, valid_from, property_document_id, pdf_page, quote, source_import_id) VALUES (:org,:property,'PROPERTY',:property,'document','{}'::jsonb,'eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee',now(),:document,12,'x',:imp)""", {**common, "document": same_org_other_property["document_a"]})
    await rejects_fk("""INSERT INTO approved_fact_source (organization_id, property_id, subject_kind, subject_id, field_key, approved_value_json, value_fingerprint, valid_from, property_document_id, pdf_page, quote, source_import_id) VALUES (:org,:property,'PROPERTY',:property,'import','{}'::jsonb,'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',now(),:document,13,'x',:imp)""", {**common, "document": primary["document_a"], "imp": foreign["import"]})


async def _set_tenant_context(session: AsyncSession, organization_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT set_config('app.current_org_id', :organization_id, false)"),
        {"organization_id": str(organization_id)},
    )


def _text(value: str) -> dict[str, object]:
    return {"kind": "TEXT", "value": value}


def _candidate(
    item: DeclarationImport,
    *,
    stable_key: str,
    candidate_type: str,
    subject_key: str,
    value: dict[str, object],
    field_key: str | None = None,
) -> DeclarationCandidate:
    return DeclarationCandidate(
        organization_id=item.organization_id,
        import_id=item.id,
        stable_key=stable_key,
        candidate_type=candidate_type,
        subject_key=subject_key,
        field_key=field_key,
        operation="CREATE",
        proposed_value_json=value,
        confidence=Decimal("0.99"),
        risk_class="LOW",
        requires_individual_review=False,
        review_status="ACCEPTED",
        reviewed_by=item.initiated_by,
        reviewed_at=datetime.now(timezone.utc),
    )


@pytest_asyncio.fixture
async def fully_reviewed_new_property_import(seed_data: dict, request) -> SimpleNamespace:
    """A committed, complete NEW_PROPERTY graph with FK-safe teardown."""
    from app.core.config import settings

    engine = create_async_engine(settings.database_url)
    item: DeclarationImport | None = None
    main: PropertyDocument | None = None
    amendment: PropertyDocument | None = None
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            item = DeclarationImport(
                organization_id=seed_data["org_a_id"],
                mode="NEW_PROPERTY",
                status="NEEDS_REVIEW",
                draft_revision=12,
                initiated_by=seed_data["user_a_admin_id"],
                max_cost_usd=Decimal("10"),
            )
            main = PropertyDocument(
                organization_id=item.organization_id,
                doc_type="DECLARATION",
                title="Teilungserklärung",
                original_filename="teilung.pdf",
                mime_type="application/pdf",
                content_byte_size=10,
                content_sha256="a" * 64,
                storage_uri="test/approval-main.pdf",
                storage_backend="LOCAL",
                page_count=3,
                uploaded_by=seed_data["user_a_admin_id"],
            )
            amendment = PropertyDocument(
                organization_id=item.organization_id,
                doc_type="AMENDMENT",
                title="Nachtrag",
                original_filename="nachtrag.pdf",
                mime_type="application/pdf",
                content_byte_size=10,
                content_sha256="b" * 64,
                storage_uri="test/approval-amendment.pdf",
                storage_backend="LOCAL",
                page_count=2,
                uploaded_by=seed_data["user_a_admin_id"],
            )
            session.add_all([item, main, amendment])
            await session.flush()
            session.add_all([
                DeclarationImportDocument(
                    organization_id=item.organization_id,
                    import_id=item.id,
                    document_id=main.id,
                    sequence_no=1,
                    document_role="DECLARATION",
                ),
                DeclarationImportDocument(
                    organization_id=item.organization_id,
                    import_id=item.id,
                    document_id=amendment.id,
                    sequence_no=2,
                    document_role="AMENDMENT",
                ),
            ])
            candidates = [
                _candidate(item, stable_key="property:name", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="name", value=_text("WEG Talstraße 111")),
                _candidate(item, stable_key="property:street", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="street", value=_text("Talstraße 111")),
                _candidate(item, stable_key="property:zip", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="zip_code", value=_text("40217")),
                _candidate(item, stable_key="property:city", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="city", value=_text("Düsseldorf")),
                _candidate(item, stable_key="property:type", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="management_type", value=_text("WEG")),
                _candidate(item, stable_key="property:mea-denominator", candidate_type="PROPERTY_FIELD", subject_key="property:new", field_key="mea_denominator", value={"kind": "INTEGER", "value": 1_000_000}),
                _candidate(item, stable_key="unit-create:unit:1", candidate_type="UNIT_CREATE", subject_key="unit:1", value={"number": _text("1"), "usage_type": _text("WOHNUNG"), "location": _text("EG links"), "mea": {"kind": "MEA", "numerator": 500_000, "denominator": 1_000_000}}),
                _candidate(item, stable_key="unit-create:unit:2", candidate_type="UNIT_CREATE", subject_key="unit:2", value={"number": _text("2"), "usage_type": _text("WOHNUNG"), "building_part": _text("Haus A"), "mea": {"kind": "MEA", "numerator": 500_000, "denominator": 1_000_000}}),
                _candidate(item, stable_key="legal:1", candidate_type="LEGAL_REFERENCE", subject_key="legal_reference:1", value={"reference_type": _text("LAND_REGISTER"), "district": _text("Düsseldorf"), "sheet": _text("1234")}),
                _candidate(item, stable_key="assignment:parking", candidate_type="ASSIGNMENT", subject_key="assignment:parking", value={"assignment_type": _text("SPECIAL_USE"), "designation": _text("Stellplatz 2"), "unit_subject_key": _text("unit:2")}),
                _candidate(item, stable_key="rule:heating", candidate_type="RULE", subject_key="rule:heating", value={"title": "Heizkosten", "topic": "heating_costs", "summary": "Verteilung nach Verbrauch und Fläche.", "scope": {"all_units": True}, "effect": {"allocation_formula": {"declared_complete": True, "parts": [{"label": "Verbrauch", "basis": "Verbrauch", "share": {"kind": "PERCENTAGE", "value": "70"}}, {"label": "Fläche", "basis": "Fläche", "share": {"kind": "PERCENTAGE", "value": "30"}}]}}, "proposed_status": "EFFECTIVE", "supersedes_subject_keys": [], "conflicts_with_subject_keys": [], "clarification_needed": False}),
                _candidate(item, stable_key="relation:amends", candidate_type="DOCUMENT_RELATION", subject_key=str(amendment.id), value={"relation_type": "AMENDS", "target_document_key": str(main.id)}),
            ]
            session.add_all(candidates)
            await session.flush()
            unit_evidence = []
            for candidate in candidates:
                source = amendment if candidate.candidate_type in {"RULE", "DOCUMENT_RELATION"} else main
                paths = [candidate.field_key]
                if getattr(request, "param", False) is True and candidate.candidate_type == "UNIT_CREATE":
                    paths = [f"facts[{index}].normalized_value" for index in range(len(candidate.proposed_value_json))]
                for field_path in paths:
                    citation = DeclarationCandidateEvidence(
                        organization_id=item.organization_id,
                        candidate_id=candidate.id,
                        document_id=source.id,
                        pdf_page=1,
                        printed_page="1",
                        section_ref="§ 1",
                        quote="Belegstelle der Teilungserklärung",
                        field_path=field_path,
                    )
                    session.add(citation)
                    if candidate.candidate_type == "UNIT_CREATE":
                        unit_evidence.append(citation)
                if getattr(request, "param", False) == "passages" and candidate.subject_key == "unit:1":
                    for page, quote in [(1, "Wohnung 1 im EG links"), (2, "Erdgeschoss links")]:
                        citation = DeclarationCandidateEvidence(
                            organization_id=item.organization_id, candidate_id=candidate.id,
                            document_id=main.id, pdf_page=page, quote=quote, field_path="location",
                        )
                        session.add(citation)
                        unit_evidence.append(citation)
            # The heating rule carries two independently traceable sources.
            heating = next(candidate for candidate in candidates if candidate.stable_key == "rule:heating")
            session.add(DeclarationCandidateEvidence(
                organization_id=item.organization_id,
                candidate_id=heating.id,
                document_id=main.id,
                pdf_page=2,
                printed_page="2",
                section_ref="§ 8",
                quote="Heizkosten werden verteilt.",
                field_path="effect.allocation_formula",
            ))
            await session.commit()
            yield SimpleNamespace(item=item, main=main, amendment=amendment,
                unit_evidence_snapshot={_citation_snapshot(citation) for citation in unit_evidence},
                field_path_aliases=getattr(request, "param", False) is True,
                passages=getattr(request, "param", False) == "passages")
    finally:
        await engine.dispose()
        if item is not None and main is not None and amendment is not None:
            cleanup_engine = create_async_engine(settings.database_url_migrator)
            try:
                factory = async_sessionmaker(cleanup_engine, class_=AsyncSession, expire_on_commit=False)
                async with factory() as cleanup:
                    async with cleanup.begin():
                        from tests.conftest import fixture_has_registered_documents

                        registered = await fixture_has_registered_documents(cleanup, [main.id, amendment.id])
                        published = await cleanup.scalar(text("SELECT publication_domain_id FROM declaration_import WHERE id=:id"), {"id": item.id})
                        # Published/registered originals remain until the guarded session reset.
                        if not registered and published is None:
                            from app.declarations.approval import deterministic_id
                            property_id = deterministic_id(item.organization_id, item.id, "property", "new")
                            await cleanup.execute(text("DELETE FROM approved_fact_source WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_rule_source WHERE property_rule_id IN (SELECT id FROM property_rule WHERE source_import_id = :import_id)"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_rule_relation WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_rule WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_document_relation WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_assignment WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_legal_reference WHERE source_import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM audit_event WHERE entity_id = :import_id AND action = 'declaration_import.applied'"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM declaration_candidate_evidence WHERE candidate_id IN (SELECT id FROM declaration_candidate WHERE import_id = :import_id)"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM declaration_candidate_issue WHERE import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM declaration_candidate WHERE import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM declaration_import_document WHERE import_id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM declaration_import WHERE id = :import_id"), {"import_id": item.id})
                            await cleanup.execute(text("DELETE FROM property_document WHERE id IN (:main_id, :amendment_id)"), {"main_id": main.id, "amendment_id": amendment.id})
                            await cleanup.execute(text("DELETE FROM unit WHERE property_id = :property_id"), {"property_id": property_id})
                            await cleanup.execute(text("DELETE FROM property WHERE id = :property_id"), {"property_id": property_id})
            finally:
                await cleanup_engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize('fully_reviewed_new_property_import', [False, True, "passages"], indirect=True,
                         ids=['legacy', 'opaque-field-paths', 'two-passages'])
async def test_new_property_approval_is_atomic_and_traceable(
    client_a_clerk,
    fully_reviewed_new_property_import,
    seed_data,
) -> None:
    item = fully_reviewed_new_property_import.item
    response = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision, "idempotency_key": "new-property-approval-0001"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "APPLIED"
    assert result["summary"] == {
        "properties_created": 1,
        "units_created": 2,
        "units_updated": 0,
        "rules_created": 1,
        "documents_bound": 2,
    }
    property_id = uuid.UUID(result["property_id"])

    from app.core.config import settings
    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            property_row = await session.scalar(select(Property).where(Property.id == property_id))
            units = (await session.scalars(select(Unit).where(Unit.property_id == property_id).order_by(Unit.number))).all()
            assignment = await session.scalar(select(PropertyAssignment).where(PropertyAssignment.property_id == property_id))
            rule = await session.scalar(select(PropertyRule).where(PropertyRule.property_id == property_id))
            sources = (await session.scalars(select(PropertyRuleSource).where(PropertyRuleSource.property_id == property_id))).all()
            relation = await session.scalar(select(PropertyDocumentRelation).where(PropertyDocumentRelation.property_id == property_id))
            facts = (await session.scalars(select(ApprovedFactSource).where(ApprovedFactSource.property_id == property_id))).all()
            legal = await session.scalar(select(PropertyLegalReference).where(PropertyLegalReference.property_id == property_id))
            audit = await session.scalar(select(AuditEvent).where(AuditEvent.entity_id == item.id, AuditEvent.action == "declaration_import.applied"))
            document_rows = await session.scalars(
                select(PropertyDocument).where(
                    PropertyDocument.id.in_(
                        [
                            fully_reviewed_new_property_import.main.id,
                            fully_reviewed_new_property_import.amendment.id,
                        ]
                    )
                )
            )
            documents = document_rows.all()
            assert property_row is not None
            assert property_row.mea_denominator == 1_000_000
            assert property_row.mea_scale_status == "CONFIRMED"
            assert [unit.mea for unit in units] == [Decimal("500000"), Decimal("500000")]
            assert assignment is not None and assignment.unit_id == units[1].id
            assert legal is not None and legal.reference_type == "LAND_REGISTER"
            assert rule is not None and rule.status == "EFFECTIVE"
            assert len(sources) == 2
            assert relation is not None and relation.relation_type == "AMENDS"
            assert facts and all(source.source_import_id == item.id for source in facts)
            unit_facts = [source for source in facts if source.subject_kind == "UNIT"]
            expected_count = 12 if fully_reviewed_new_property_import.passages else 8
            assert len(unit_facts) == expected_count
            assert len({(source.subject_id, source.field_key, source.property_document_id, source.pdf_page) for source in unit_facts}) == expected_count
            location = [source for source in unit_facts if source.field_key == "location"]
            if fully_reviewed_new_property_import.passages:
                assert [(source.pdf_page, source.quote) for source in sorted(location, key=lambda source: source.pdf_page)] == [
                    (1, "Wohnung 1 im EG links"), (2, "Erdgeschoss links"),
                ]
            else:
                from app.declarations.approval import deterministic_id, value_fingerprint

                assert len(location) == 1
                assert location[0].id == deterministic_id(item.organization_id, item.id, "fact_source",
                    f"unit-create:unit:1:location:{value_fingerprint(location[0].approved_value_json)}:{location[0].property_document_id}:1:0")
            preserved_evidence = (await session.scalars(select(DeclarationCandidateEvidence).join(
                DeclarationCandidate, DeclarationCandidate.id == DeclarationCandidateEvidence.candidate_id).where(
                    DeclarationCandidate.import_id == item.id, DeclarationCandidate.candidate_type == "UNIT_CREATE"))).all()
            assert {_citation_snapshot(citation) for citation in preserved_evidence} == fully_reviewed_new_property_import.unit_evidence_snapshot
            assert len(preserved_evidence) == (8 if fully_reviewed_new_property_import.field_path_aliases else 2 + 2 * fully_reviewed_new_property_import.passages)
            assert audit is not None
            assert {document.property_id for document in documents} == {property_id}
            assert audit.payload_diff == {"import_id": str(item.id), "property_id": str(property_id), "summary": result["summary"]}
            subject_ids = {property_id, assignment.id, legal.id, relation.id, rule.id}
            subject_ids.update(unit.id for unit in units)
            assert all(source.subject_id in subject_ids for source in facts)
    finally:
        await engine.dispose()

    replay = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": 0, "idempotency_key": "new-property-approval-0001"},
    )
    assert replay.status_code == 409
    replay = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision, "idempotency_key": "new-property-approval-0001"},
    )
    assert replay.status_code == 200
    assert replay.json() == result
    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            assert await session.scalar(select(func.count()).select_from(Property).where(Property.id == property_id)) == 1
            assert await session.scalar(select(func.count()).select_from(Unit).where(Unit.property_id == property_id)) == 2
            assert await session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.entity_id == item.id, AuditEvent.action == "declaration_import.applied")) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["units", "locations", "street", "name"])
async def test_approval_projects_same_page_passages_per_field_and_preserves_review_evidence(
    client_a_clerk, fully_reviewed_new_property_import, migrator_session, case,
):
    item = fully_reviewed_new_property_import.item
    document = fully_reviewed_new_property_import.main
    factory = async_sessionmaker(migrator_session.bind, expire_on_commit=False)
    candidates = {row.stable_key: row for row in await migrator_session.scalars(
        select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id)
    )}
    candidates["property:mea-denominator"].proposed_value_json = {"kind": "INTEGER", "value": 1000}
    passages = {}
    if case == "name":
        passages["property:name"] = [("name", "WEG Talstraße 111"), ("name", "Name der WEG Talstraße 111")]
    if case == "street":
        street = candidates["property:street"]
        street.proposed_value_json = {"alternatives": [_text("Talstraße 110"), _text("Talstraße 111")]}
        street.review_status = "CORRECTED"
        street.corrected_value_json = _text("Talstraße 111")
        passages["property:street"] = [("street", "Talstraße 110"), ("street", "Talstraße 111")]
    units = [("1", 450, "Erdgeschoss"), ("2", 450, "Obergeschoss links"), ("G1", 100, "Hof")]
    for number, share, location in units:
        key = f"unit-create:unit:{number}"
        values = {
            "number": _text(number), "location": _text(location),
            "usage_type": _text("STELLPLATZ" if number == "G1" else "WOHNUNG"),
            "mea": {"kind": "MEA", "numerator": share, "denominator": 1000},
        }
        if number == "G1":
            candidates[key] = _candidate(item, stable_key=key, candidate_type="UNIT_CREATE",
                                         subject_key="unit:G1", value=values)
            migrator_session.add(candidates[key])
        candidate = candidates[key]
        candidate.proposed_value_json = values
        passages[key] = [(None, f"Einheit {number}")]
        if case == "units":
            passages[key] = [
                ("number", f"Einheit {number}"), ("location", location),
                ("usage_type", "Garage" if number == "G1" else "Wohnung"), ("mea", f"{share} / 1.000"),
            ]
        if case == "locations" and number == "2":
            candidate.proposed_value_json = {
                **values, "location": {"alternatives": [_text(location), _text("Obergeschoss rechts")]},
            }
            candidate.review_status = "CORRECTED"
            candidate.corrected_value_json = values
            passages[key] = [("location", location), ("location", "Obergeschoss rechts")]
    await migrator_session.flush()
    ids = [candidates[key].id for key in passages]
    await migrator_session.execute(delete(DeclarationCandidateEvidence).where(
        DeclarationCandidateEvidence.candidate_id.in_(ids)
    ))
    for key, rows in passages.items():
        for field, quote in rows:
            migrator_session.add(DeclarationCandidateEvidence(
                organization_id=item.organization_id, candidate_id=candidates[key].id,
                document_id=document.id, pdf_page=1, field_path=field, quote=quote,
            ))
    await migrator_session.commit()

    base = f"/api/declaration-imports/{item.id}"
    preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
    assert preview["can_approve"], preview["issues"]
    response = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": item.draft_revision, "idempotency_key": "same-page-passages-0001",
    })
    assert response.status_code == 200 and response.json()["status"] == "APPLIED"
    property_id = uuid.UUID(response.json()["property_id"])
    async with factory() as session:
        property_row = await session.get(Property, property_id)
        assert property_row.street == "Talstraße 111" and property_row.mea_denominator == 1000
        stored = (await session.scalars(
            select(Unit).where(Unit.property_id == property_id).order_by(Unit.number)
        )).all()
        assert [(row.number, row.mea, row.location) for row in stored] == units
        facts = (await session.scalars(
            select(ApprovedFactSource).where(ApprovedFactSource.source_import_id == item.id)
        )).all()
        sources = {(row.subject_id, row.field_key): row.quote for row in facts}
        if case == "street":
            assert sources[property_id, "street"] == "Talstraße 111"
        if case == "name":
            assert sources[property_id, "name"] in {quote for _, quote in passages["property:name"]}
        if case == "locations":
            assert sources[stored[1].id, "location"] == "Obergeschoss links"
        if case == "units":
            for row in stored:
                for field, quote in passages[f"unit-create:unit:{row.number}"]:
                    assert sources[row.id, field] == quote
        evidence = (await session.scalars(select(DeclarationCandidateEvidence).where(
            DeclarationCandidateEvidence.candidate_id.in_(ids)
        ))).all()
        assert Counter((row.candidate_id, row.field_path, row.quote) for row in evidence) == Counter(
            (candidates[key].id, field, quote) for key, rows in passages.items() for field, quote in rows
        )


@pytest.mark.asyncio
async def test_approved_additional_management_fact_from_pipeline_persists_as_rule(
    client_a_clerk,
    fully_reviewed_new_property_import,
    seed_data,
) -> None:
    item = fully_reviewed_new_property_import.item
    generated, _issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{
            "document_key": "source",
            "document_type": "DECLARATION",
            "title": "Teilungserklärung",
        }]),
        ReconciliationOutput(
            facts=[],
            rules=[],
            additional_facts=[AdditionalFactPayload(
                subject_key="additional:heating-cost-allocation",
                label="Heizkostenverteilung",
                value="Die Heizkosten werden nach Verbrauch und Wohnfläche verteilt.",
                management_relevance="Bei Jahresabrechnungen und Wirtschaftsplänen berücksichtigen.",
                evidence=[{
                    "document_key": "source",
                    "pdf_page": 1,
                    "quote": "Heizkosten nach Verbrauch und Fläche.",
                }],
                confidence=0.91,
                clarification_needed=False,
            )],
        ),
        (),
        {"source": fully_reviewed_new_property_import.main.id},
        None,
        (),
    )
    generated_candidate = next(
        candidate
        for candidate in generated
        if candidate.stable_key == "additional-rule:additional:heating-cost-allocation"
    )

    from app.core.config import settings

    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            candidate = DeclarationCandidate(
                organization_id=item.organization_id,
                import_id=item.id,
                stable_key=generated_candidate.stable_key,
                candidate_type=generated_candidate.candidate_type,
                subject_key=generated_candidate.subject_key,
                field_key=generated_candidate.field_key,
                operation=generated_candidate.operation,
                proposed_value_json=generated_candidate.proposed_value_json,
                confidence=generated_candidate.confidence,
                risk_class=generated_candidate.risk_class,
                requires_individual_review=generated_candidate.requires_individual_review,
                review_status="ACCEPTED",
                reviewed_by=item.initiated_by,
                reviewed_at=datetime.now(timezone.utc),
            )
            session.add(candidate)
            await session.flush()
            session.add(DeclarationCandidateEvidence(
                organization_id=item.organization_id,
                candidate_id=candidate.id,
                document_id=fully_reviewed_new_property_import.main.id,
                pdf_page=1,
                printed_page="1",
                section_ref="§ 7",
                quote="Heizkosten nach Verbrauch und Fläche.",
            ))
            await session.commit()

        response = await client_a_clerk.post(
            f"/api/declaration-imports/{item.id}/approve",
            json={"draft_revision": item.draft_revision, "idempotency_key": "additional-fact-approval-0001"},
        )
        assert response.status_code == 200
        assert response.json()["summary"]["rules_created"] == 2
        property_id = uuid.UUID(response.json()["property_id"])
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            rule = await session.scalar(
                select(PropertyRule).where(
                    PropertyRule.property_id == property_id,
                    PropertyRule.source_import_id == item.id,
                    PropertyRule.title == "Heizkostenverteilung",
                )
            )
            assert rule is not None
            assert rule.scope_json == {"all_units": False, "unit_subject_keys": [], "building_parts": [], "participant_groups": [], "additional_scope": ["additional:heating-cost-allocation"]}
            assert rule.effect_json == {"obligation": None, "entitlement": None, "responsibility": [], "allocation_formula": None, "exceptions": [], "consequence": None, "administrative_note": "Bei Jahresabrechnungen und Wirtschaftsplänen berücksichtigen."}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_regular_rule_variants_keep_only_accepted_rule_provenance(
    client_a_clerk, fully_reviewed_new_property_import, seed_data
) -> None:
    """A rejected regular rule variant must never become canonical provenance."""
    item = fully_reviewed_new_property_import.item
    valid_rule = {
        "title": "Heizkosten",
        "topic": "heating_costs",
        "summary": "Heizkosten werden nach Verbrauch und Fläche verteilt.",
        "scope": {"all_units": True},
        "effect": {"administrative_note": "Für die Abrechnung berücksichtigen."},
        "proposed_status": "EFFECTIVE",
        "supersedes_subject_keys": [],
        "conflicts_with_subject_keys": [],
        "clarification_needed": False,
    }
    generated, _issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{
            "document_key": "main",
            "document_type": "DECLARATION",
            "title": "Teilungserklärung",
        }]),
        ReconciliationOutput(
            facts=[],
            rules=[
                RulePayload(
                    subject_key="rule:heating",
                    evidence=[{
                        "document_key": "main",
                        "pdf_page": 1,
                        "quote": "Heizkosten nach Verbrauch.",
                    }],
                    confidence=0.91,
                    **valid_rule,
                ),
                RulePayload(
                    subject_key="rule:heating",
                    topic="heating_costs",
                    title="Heizkosten nach Fläche",
                    summary="Heizkosten werden nach Fläche verteilt.",
                    scope={"all_units": True},
                    effect={"administrative_note": "Alternative für die Abrechnung."},
                    evidence=[{
                        "document_key": "main",
                        "pdf_page": 1,
                        "quote": "Heizkosten nach Fläche.",
                    }],
                    confidence=0.91,
                    clarification_needed=False,
                ),
            ],
            additional_facts=[],
        ),
        (),
        {"main": fully_reviewed_new_property_import.main.id},
        None,
        (),
    )
    generated_rules = [candidate for candidate in generated if candidate.candidate_type == "RULE"]
    assert len(generated_rules) == 2
    accepted_draft = next(
        candidate for candidate in generated_rules
        if candidate.proposed_value_json["title"] == "Heizkosten"
    )
    rejected_draft = next(
        candidate for candidate in generated_rules
        if candidate.proposed_value_json["title"] == "Heizkosten nach Fläche"
    )
    from app.core.config import settings

    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            heating = await session.scalar(
                select(DeclarationCandidate).where(
                    DeclarationCandidate.import_id == item.id,
                    DeclarationCandidate.stable_key == "rule:heating",
                )
            )
            assert heating is not None
            heating.stable_key = accepted_draft.stable_key
            heating.proposed_value_json = accepted_draft.proposed_value_json
            heating.confidence = accepted_draft.confidence
            heating.review_status = "PENDING"
            heating.reviewed_by = None
            heating.reviewed_at = None
            heating.corrected_value_json = None
            heating.review_comment = None
            await session.execute(
                delete(DeclarationCandidateEvidence).where(
                    DeclarationCandidateEvidence.candidate_id == heating.id
                )
            )
            for source in accepted_draft.evidence:
                session.add(DeclarationCandidateEvidence(
                    organization_id=item.organization_id,
                    candidate_id=heating.id,
                    document_id=source.document_id,
                    pdf_page=source.pdf_page,
                    printed_page=source.printed_page,
                    section_ref=source.section_ref,
                    quote=source.quote,
                    field_path=source.field_path,
                ))
            rejected_candidate = DeclarationCandidate(
                organization_id=item.organization_id,
                import_id=item.id,
                stable_key=rejected_draft.stable_key,
                candidate_type=rejected_draft.candidate_type,
                subject_key=rejected_draft.subject_key,
                field_key=rejected_draft.field_key,
                operation=rejected_draft.operation,
                proposed_value_json=rejected_draft.proposed_value_json,
                confidence=rejected_draft.confidence,
                risk_class=rejected_draft.risk_class,
                requires_individual_review=rejected_draft.requires_individual_review,
                review_status="PENDING",
            )
            session.add(rejected_candidate)
            await session.flush()
            for source in rejected_draft.evidence:
                session.add(DeclarationCandidateEvidence(
                    organization_id=item.organization_id,
                    candidate_id=rejected_candidate.id,
                    document_id=source.document_id,
                    pdf_page=source.pdf_page,
                    printed_page=source.printed_page,
                    section_ref=source.section_ref,
                    quote=source.quote,
                    field_path=source.field_path,
                ))
            session.add_all([
                DeclarationCandidateIssue(
                    organization_id=item.organization_id,
                    import_id=item.id,
                    candidate_id=candidate.id,
                    code="DUPLICATE_RULE_SUBJECT",
                    severity="BLOCKER",
                    message="Zwei Regelvorschläge betreffen denselben Gegenstand.",
                    resolution_status="OPEN",
                )
                for candidate in (heating, rejected_candidate)
            ])
            await session.commit()

        preview = await client_a_clerk.get(
            f"/api/declaration-imports/{item.id}/approval-preview"
        )
        assert preview.status_code == 200
        assert preview.json()["can_approve"] is False

        corrected = await client_a_clerk.patch(
            f"/api/declaration-imports/{item.id}/candidates/{heating.id}",
            json={
                "draft_revision": item.draft_revision,
                "decision": "CORRECTED",
                "corrected_value": valid_rule,
            },
        )
        assert corrected.status_code == 200
        rejected = await client_a_clerk.patch(
            f"/api/declaration-imports/{item.id}/candidates/{rejected_candidate.id}",
            json={
                "draft_revision": corrected.json()["draft_revision"],
                "decision": "REJECTED",
                "comment": "Doppelte Alternative verworfen.",
            },
        )
        assert rejected.status_code == 200
        resolved_preview = await client_a_clerk.get(
            f"/api/declaration-imports/{item.id}/approval-preview"
        )
        assert resolved_preview.status_code == 200
        assert resolved_preview.json()["can_approve"] is True
        assert "DUPLICATE_RULE_SUBJECT" not in {
            issue["code"] for issue in resolved_preview.json()["issues"]
        }

        approved = await client_a_clerk.post(
            f"/api/declaration-imports/{item.id}/approve",
            json={
                "draft_revision": rejected.json()["draft_revision"],
                "idempotency_key": "colliding-rule-approval-0001",
            },
        )
        assert approved.status_code == 200
        assert approved.json()["summary"]["rules_created"] == 1
        property_id = uuid.UUID(approved.json()["property_id"])
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            rules = (await session.scalars(
                select(PropertyRule).where(PropertyRule.property_id == property_id)
            )).all()
            sources = (await session.scalars(
                select(PropertyRuleSource).where(PropertyRuleSource.property_id == property_id)
            )).all()
            assert len(rules) == 1
            assert [source.quote for source in sources] == ["Heizkosten nach Verbrauch."]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_new_property_approval_rejects_different_key_after_apply(
    client_a_clerk, fully_reviewed_new_property_import
) -> None:
    item = fully_reviewed_new_property_import.item
    first = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision, "idempotency_key": "new-property-approval-0001"},
    )
    assert first.status_code == 200
    conflict = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision, "idempotency_key": "new-property-approval-different"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {"code": "ALREADY_APPLIED", "message": "Dieser Import wurde bereits übernommen."}


@pytest.mark.asyncio
async def test_new_property_approval_rejects_archived_document_without_writes(
    client_a_clerk, fully_reviewed_new_property_import, seed_data
) -> None:
    from app.core.config import settings
    from app.declarations.approval import deterministic_id

    item = fully_reviewed_new_property_import.item
    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            document = await session.scalar(
                select(PropertyDocument).where(PropertyDocument.id == fully_reviewed_new_property_import.main.id)
            )
            assert document is not None
            document.archived_at = datetime.now(timezone.utc)
            await session.commit()
    finally:
        await engine.dispose()

    response = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision, "idempotency_key": "archived-document"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "DOCUMENT_ARCHIVED", "message": (
        "Mindestens ein Dokument dieses Imports ist archiviert. Der Import kann deshalb nicht übernommen werden. Archiviert: teilung.pdf.")}

    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            assert await session.scalar(
                select(Property).where(
                    Property.id == deterministic_id(seed_data["org_a_id"], item.id, "property", "new")
                )
            ) is None
            import_row = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == item.id))
            assert import_row is not None and import_row.status == "NEEDS_REVIEW"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_new_property_approval_rejects_stale_revision(
    client_a_clerk, fully_reviewed_new_property_import
) -> None:
    item = fully_reviewed_new_property_import.item
    response = await client_a_clerk.post(
        f"/api/declaration-imports/{item.id}/approve",
        json={"draft_revision": item.draft_revision - 1, "idempotency_key": "new-property-approval-stale"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "STALE_DRAFT_REVISION",
                                         "message": "Der Entwurf wurde inzwischen geändert. Bitte prüfen Sie den aktuellen Stand erneut."}


@pytest.mark.asyncio
async def test_new_property_approval_rolls_back_canonical_graph_on_late_failure(
    client_a_clerk, fully_reviewed_new_property_import, monkeypatch, seed_data
) -> None:
    from app.repositories.property_knowledge_repo import PropertyKnowledgeRepository
    from app.declarations.approval import deterministic_id

    item = fully_reviewed_new_property_import.item
    original_apply = PropertyKnowledgeRepository.apply

    async def fail_after_canonical_flush(self, *args, **kwargs):
        await original_apply(self, *args, **kwargs)
        raise RuntimeError("forced-late-approval-failure")

    monkeypatch.setattr(PropertyKnowledgeRepository, "apply", fail_after_canonical_flush)
    with pytest.raises(RuntimeError, match="forced-late-approval-failure"):
        await client_a_clerk.post(
            f"/api/declaration-imports/{item.id}/approve",
            json={"draft_revision": item.draft_revision, "idempotency_key": "new-property-approval-rollback"},
        )

    from app.core.config import settings
    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, seed_data["org_a_id"])
            planned_property_id = deterministic_id(
                seed_data["org_a_id"], item.id, "property", "new"
            )
            assert await session.scalar(select(Property).where(Property.id == planned_property_id)) is None
            import_row = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == item.id))
            assert import_row is not None
            assert import_row.status == "NEEDS_REVIEW"
            assert import_row.approval_result_json is None
            document_rows = await session.scalars(
                select(PropertyDocument).where(
                    PropertyDocument.id.in_(
                        [
                            fully_reviewed_new_property_import.main.id,
                            fully_reviewed_new_property_import.amendment.id,
                        ]
                    )
                )
            )
            documents = document_rows.all()
            assert {document.property_id for document in documents} == {None}
            assert await session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.entity_id == item.id, AuditEvent.action == "declaration_import.applied")) == 0
    finally:
        await engine.dispose()


async def _approval_plan_inputs(item: DeclarationImport, organization_id: uuid.UUID):
    """Load a detached, complete draft graph for pure-plan negative cases."""
    from app.core.config import settings

    engine = create_async_engine(settings.database_url)
    try:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            await _set_tenant_context(session, organization_id)
            candidates = (await session.scalars(select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id))).all()
            evidence_rows = (await session.scalars(select(DeclarationCandidateEvidence).where(DeclarationCandidateEvidence.candidate_id.in_([candidate.id for candidate in candidates])))).all()
            documents = (await session.scalars(
                select(PropertyDocument)
                .join(DeclarationImportDocument, DeclarationImportDocument.document_id == PropertyDocument.id)
                .where(DeclarationImportDocument.import_id == item.id)
            )).all()
            return candidates, evidence_rows, documents
    finally:
        await engine.dispose()


def _evidence_by_candidate(rows: list[DeclarationCandidateEvidence]) -> dict[uuid.UUID, list[DeclarationCandidateEvidence]]:
    result: dict[uuid.UUID, list[DeclarationCandidateEvidence]] = {}
    for row in rows:
        result.setdefault(row.candidate_id, []).append(row)
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("property_subject", "AMBIGUOUS_PROPERTY_SUBJECT"),
        ("duplicate_unit_subject", "DUPLICATE_UNIT_SUBJECT"),
        ("duplicate_unit_number", "DUPLICATE_UNIT_NUMBER"),
        ("mea_mismatch", "OPEN_BLOCKER"),
        ("missing_evidence", "EVIDENCE_REQUIRED"),
        ("dangling_unit", "DANGLING_UNIT_REFERENCE"),
        ("dangling_document", "DANGLING_DOCUMENT_REFERENCE"),
        ("dangling_rule", "DANGLING_RULE_REFERENCE"),
        ("self_rule", "RULE_SELF_RELATION"),
        ("duplicate_rule_relation", "DUPLICATE_RULE_RELATION"),
        ("duplicate_document_relation", "DUPLICATE_DOCUMENT_RELATION"),
        ("invalid_allocation", "ALLOCATION_TOTAL_INVALID"),
        ("unsupported", "APPROVAL_SCHEMA_UNSUPPORTED"),
        ("long_property", "APPROVAL_VALUE_TOO_LONG"),
        ("long_unit", "APPROVAL_VALUE_TOO_LONG"),
        ("decimal_scale", "APPROVAL_DECIMAL_OUT_OF_RANGE"),
        ("decimal_long", "APPROVAL_DECIMAL_OUT_OF_RANGE"),
        ("area_unit", "APPROVAL_AREA_UNIT_INVALID"),
        ("archived_document", "DOCUMENT_ARCHIVED"),
        ("target_property", "TARGET_PROPERTY_NOT_ALLOWED"),
        ("rule_evidence_collision", "PROPERTY_RULE_SOURCE_COLLISION"),
        ("duplicate_property_field", "CONFLICTING_PROPERTY_FIELD"),
    ],
)
async def test_new_property_plan_blocks_invalid_graphs_before_writes(
    fully_reviewed_new_property_import, seed_data, case: str, expected: str
) -> None:
    from app.declarations.approval import ApprovalConflict, build_approval_plan

    item = fully_reviewed_new_property_import.item
    candidates, evidence_rows, documents = await _approval_plan_inputs(item, seed_data["org_a_id"])
    by_key = {candidate.stable_key: candidate for candidate in candidates}
    evidence = _evidence_by_candidate(evidence_rows)
    issues = []
    if case == "property_subject":
        by_key["property:city"].subject_key = "property:other"
    elif case == "duplicate_unit_subject":
        # A share of 0 keeps the total exact, so only the repeated subject is wrong.
        value = {**by_key["unit-create:unit:1"].proposed_value_json, "mea": {"kind": "MEA", "numerator": 0, "denominator": 1_000_000}}
        duplicate = _candidate(item, stable_key="unit-create:duplicate", candidate_type="UNIT_CREATE", subject_key="unit:1", value=value)
        duplicate.id = uuid.uuid4()
        candidates.append(duplicate)
        evidence[duplicate.id] = list(evidence[by_key["unit-create:unit:1"].id])
    elif case == "duplicate_unit_number":
        by_key["unit-create:unit:2"].proposed_value_json["number"] = _text(" 1 ")
    elif case == "mea_mismatch":
        by_key["unit-create:unit:2"].proposed_value_json["mea"] = {"kind": "MEA", "numerator": 500_000, "denominator": 999_999}
    elif case == "missing_evidence":
        evidence[by_key["property:name"].id] = []
    elif case == "dangling_unit":
        by_key["assignment:parking"].proposed_value_json["unit_subject_key"] = _text("unit:missing")
    elif case == "dangling_document":
        by_key["relation:amends"].proposed_value_json["target_document_key"] = str(uuid.uuid4())
    elif case == "dangling_rule":
        by_key["rule:heating"].proposed_value_json["supersedes_subject_keys"] = ["rule:missing"]
    elif case == "self_rule":
        by_key["rule:heating"].proposed_value_json["supersedes_subject_keys"] = ["rule:heating"]
    elif case == "duplicate_rule_relation":
        second = _candidate(
            item,
            stable_key="rule:second",
            candidate_type="RULE",
            subject_key="rule:second",
            value={
                "title": "Zweite Regel",
                "topic": "other",
                "summary": "Weitere Regel.",
                "scope": {"all_units": True},
                "effect": {},
                "proposed_status": "EFFECTIVE",
                "supersedes_subject_keys": [],
                "conflicts_with_subject_keys": [],
                "clarification_needed": False,
            },
        )
        second.id = uuid.uuid4()
        candidates.append(second)
        evidence[second.id] = list(evidence[by_key["rule:heating"].id])
        by_key["rule:heating"].proposed_value_json["supersedes_subject_keys"] = ["rule:second", "rule:second"]
    elif case == "duplicate_document_relation":
        duplicate = _candidate(item, stable_key="relation:amends:duplicate", candidate_type="DOCUMENT_RELATION", subject_key=by_key["relation:amends"].subject_key, value=by_key["relation:amends"].proposed_value_json or {})
        duplicate.id = uuid.uuid4()
        candidates.append(duplicate)
        evidence[duplicate.id] = list(evidence[by_key["relation:amends"].id])
    elif case == "invalid_allocation":
        by_key["rule:heating"].proposed_value_json["effect"]["allocation_formula"]["parts"][1]["share"]["value"] = "20"
    elif case == "unsupported":
        unknown = _candidate(item, stable_key="unknown", candidate_type="UNKNOWN", subject_key="unknown:1", value=_text("x"))
        unknown.id = uuid.uuid4()
        candidates.append(unknown)
        evidence[unknown.id] = list(evidence[by_key["property:name"].id])
    elif case == "long_property":
        by_key["property:name"].proposed_value_json = _text("x" * 256)
    elif case == "long_unit":
        by_key["unit-create:unit:1"].proposed_value_json["number"] = _text("x" * 51)
    elif case == "decimal_scale":
        by_key["unit-create:unit:1"].proposed_value_json["area"] = {"kind": "DECIMAL", "value": "1.001", "unit": "m²"}
    elif case == "decimal_long":
        by_key["unit-create:unit:1"].proposed_value_json["area"] = {"kind": "DECIMAL", "value": "0." + ("0" * 1_000) + "1", "unit": "m²"}
    elif case == "area_unit":
        by_key["unit-create:unit:1"].proposed_value_json["area"] = {"kind": "DECIMAL", "value": "1", "unit": "cm²"}
    elif case == "archived_document":
        documents[0].archived_at = datetime.now(timezone.utc)
    elif case == "target_property":
        item.target_property_id = uuid.uuid4()
    elif case == "rule_evidence_collision":
        heating = by_key["rule:heating"]
        collision = DeclarationCandidateEvidence(
            organization_id=item.organization_id,
            candidate_id=heating.id,
            document_id=evidence[heating.id][0].document_id,
            pdf_page=evidence[heating.id][0].pdf_page,
            printed_page=evidence[heating.id][0].printed_page,
            section_ref=evidence[heating.id][0].section_ref,
            quote="Andere Belegstelle",
            field_path=evidence[heating.id][0].field_path,
        )
        evidence[heating.id].append(collision)
    elif case == "duplicate_property_field":
        name = by_key["property:name"]
        duplicate = _candidate(item, stable_key="property:second-name", candidate_type="PROPERTY_FIELD",
                               subject_key=name.subject_key, field_key="name", value=name.proposed_value_json)
        duplicate.id = uuid.uuid4()
        candidates.append(duplicate)
        evidence[duplicate.id] = list(evidence[name.id])
    else:  # pragma: no cover - parameter list is the test contract.
        raise AssertionError(case)

    with pytest.raises(ApprovalConflict) as exc:
        build_approval_plan(item, candidates, evidence, issues, documents)
    assert exc.value.code == expected
    from app.services.declaration_approval_service import _conflict

    sentence = _conflict(expected).detail["message"]
    assert sentence.endswith(".") and expected not in sentence
    if case in {"dangling_rule", "self_rule", "duplicate_rule_relation", "invalid_allocation"}:
        assert exc.value.candidate_id == by_key["rule:heating"].id
    if case == "dangling_unit":
        assert exc.value.candidate_id == by_key["assignment:parking"].id
    if case in {"long_property", "missing_evidence"}:
        assert exc.value.candidate_id == by_key["property:name"].id
    if case == "duplicate_unit_number":
        assert exc.value.candidate_id == by_key["unit-create:unit:2"].id
        assert exc.value.values == "Mehrfach vorhanden: 1."
    if case == "mea_mismatch":
        assert exc.value.candidate_id == by_key["unit-create:unit:2"].id
        assert "Betroffen: Einheit 2. Nenner: 999.999 und 1.000.000. Bitte " in exc.value.values


@pytest.mark.asyncio
async def test_new_property_plan_preserves_rule_evidence_and_trims_required_text(
    fully_reviewed_new_property_import, seed_data
) -> None:
    from app.declarations.approval import build_approval_plan

    item = fully_reviewed_new_property_import.item
    candidates, evidence_rows, documents = await _approval_plan_inputs(item, seed_data["org_a_id"])
    by_key = {candidate.stable_key: candidate for candidate in candidates}
    by_key["legal:1"].proposed_value_json["reference_type"] = _text("  LAND_REGISTER  ")
    by_key["assignment:parking"].proposed_value_json["assignment_type"] = _text("  SPECIAL_USE  ")
    by_key["assignment:parking"].proposed_value_json["designation"] = _text("  Stellplatz 2  ")
    evidence = _evidence_by_candidate(evidence_rows)

    plan = build_approval_plan(item, candidates, evidence, [], documents)

    legal = plan.legal_references[0]
    assignment = plan.assignments[0]
    assert legal.values["reference_type"] == "LAND_REGISTER"
    assert assignment.values["assignment_type"] == "SPECIAL_USE"
    assert assignment.values["designation"] == "Stellplatz 2"
    heating = next(rule for rule in plan.rules if rule.source_stable_key == "rule:heating")
    assert len(heating.evidence) == 2
    assert len([source for source in plan.fact_sources if source.subject_kind == "RULE"]) == 1


@pytest.mark.asyncio
async def test_new_property_plan_blocks_open_blocker_before_writes(
    fully_reviewed_new_property_import, seed_data
) -> None:
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item = fully_reviewed_new_property_import.item
    candidates, evidence_rows, documents = await _approval_plan_inputs(item, seed_data["org_a_id"])
    issue = DeclarationCandidateIssue(
        organization_id=item.organization_id,
        import_id=item.id,
        candidate_id=candidates[0].id,
        code="TEST_OPEN_BLOCKER",
        severity="BLOCKER",
        message="must block",
        resolution_status="OPEN",
    )
    with pytest.raises(ApprovalConflict) as exc:
        build_approval_plan(item, candidates, _evidence_by_candidate(evidence_rows), [issue], documents)
    assert exc.value.code == "OPEN_BLOCKER"


def _same_page_field_path_graph():
    """Nine accepted proposals; unit row quotes are repeated per source field."""
    org, job, document_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    item = DeclarationImport(id=job, organization_id=org, mode='NEW_PROPERTY', status='NEEDS_REVIEW', draft_revision=11)
    document = PropertyDocument(id=document_id, organization_id=org, page_count=1, archived_at=None, property_id=None)
    candidates, evidence = [], {}

    def add(kind, subject, field, value):
        candidate = DeclarationCandidate(id=uuid.uuid4(), organization_id=org, import_id=job,
            stable_key=f'{kind}:{subject}:{field or "create"}', candidate_type=kind, subject_key=subject,
            field_key=field, operation='CREATE', proposed_value_json=value, confidence=1, review_status='ACCEPTED')
        candidates.append(candidate)
        fields = value if kind == 'UNIT_CREATE' else [field]
        quote = f'Synthetic source row for {subject}'
        evidence[candidate.id] = [DeclarationCandidateEvidence(id=uuid.uuid4(), organization_id=org, import_id=job,
            candidate_id=candidate.id, document_id=document_id, pdf_page=1, quote=quote, field_path=f'facts[{index}].normalized_value') for index, _key in enumerate(fields)]

    for field, value in {'name': 'Synthetic WEG', 'street': 'Synthetic Street 1', 'zip_code': '01234',
                         'city': 'Synthetic City', 'management_type': 'WEG'}.items():
        add('PROPERTY_FIELD', 'property:main', field, _text(value))
    add('PROPERTY_FIELD', 'property:main', 'mea_denominator', {'kind': 'INTEGER', 'value': 1000})
    for number, numerator, usage in [('1', 450, 'WOHNUNG'), ('2', 450, 'WOHNUNG'), ('G1', 100, 'STELLPLATZ')]:
        add('UNIT_CREATE', f'unit:{number}', None, {'number': _text(number), 'location': _text('Synthetic location'),
            'usage_type': _text(usage), 'mea': {'kind': 'MEA', 'numerator': numerator, 'denominator': 1000}})
    return item, candidates, evidence, [document]


def test_new_property_plan_accepts_same_quote_with_distinct_unit_field_paths_without_database(monkeypatch):
    from app.declarations.approval import build_approval_plan

    def forbidden_database(*args, **kwargs):
        raise AssertionError('pure approval planner must not connect to a database')

    monkeypatch.setattr(psycopg2, 'connect', forbidden_database)
    monkeypatch.setattr(AsyncSession, 'execute', forbidden_database)
    item, candidates, evidence, documents = _same_page_field_path_graph()
    original_evidence = {key: tuple(_citation_snapshot(row) for row in rows) for key, rows in evidence.items()}
    assert all(row.field_path not in candidate.proposed_value_json for candidate in candidates if candidate.candidate_type == 'UNIT_CREATE' for row in evidence[candidate.id])
    assert len(candidates) == 9 and sum(map(len, evidence.values())) == 18
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    unit_sources = [source for source in plan.fact_sources if source.subject_kind == 'UNIT']
    assert len(unit_sources) == 12
    assert len({(source.subject_ref, source.field_key, source.evidence.document_id, source.evidence.pdf_page) for source in unit_sources}) == 12
    assert {key: tuple(_citation_snapshot(row) for row in rows) for key, rows in evidence.items()} == original_evidence
    reordered = build_approval_plan(item, list(reversed(candidates)), {key: list(reversed(rows)) for key, rows in evidence.items()}, [], documents)
    assert [source.id for source in reordered.fact_sources] == [source.id for source in plan.fact_sources]
    assert all(source.evidence.quote == f'Synthetic source row for {source.subject_ref}' for source in unit_sources)


def _citation_snapshot(citation):
    return (citation.id, citation.candidate_id, citation.document_id, citation.pdf_page,
            citation.printed_page, citation.section_ref, citation.quote, citation.field_path)


@pytest.mark.no_db
def test_property_projection_chooses_first_same_page_passage_without_database():
    from app.declarations.approval import build_approval_plan

    item, candidates, evidence, documents = _same_page_field_path_graph()
    name = next(candidate for candidate in candidates if candidate.field_key == "name")
    evidence[name.id].append(DeclarationCandidateEvidence(
        candidate_id=name.id, document_id=documents[0].id, pdf_page=1,
        quote="Andere Belegstelle", field_path="name",
    ))
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    assert [source.evidence.quote for source in plan.fact_sources if source.field_key == "name"] == ["Andere Belegstelle"]
    assert len(evidence[name.id]) == 2


@pytest.mark.no_db
@pytest.mark.parametrize('changed', ['quote', 'printed_page', 'section_ref'])
def test_unit_projection_prefers_field_citation_with_its_metadata_without_database(changed):
    from app.declarations.approval import build_approval_plan, deterministic_id, value_fingerprint

    item, candidates, evidence, documents = _same_page_field_path_graph()
    unit = next(candidate for candidate in candidates if candidate.candidate_type == 'UNIT_CREATE')
    preferred = evidence[unit.id][-1]
    preferred.field_path = "location"
    setattr(preferred, changed, 'Distinct synthetic citation metadata')
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    sources = [source for source in plan.fact_sources if source.subject_ref == unit.subject_key]
    assert len(sources) == 4
    location = next(source for source in sources if source.field_key == "location")
    assert (location.evidence.quote, location.evidence.printed_page, location.evidence.section) == (
        preferred.quote, preferred.printed_page, preferred.section_ref,
    )
    assert location.id == deterministic_id(item.organization_id, item.id, "fact_source",
        f"{unit.stable_key}:location:{value_fingerprint(location.approved_value_json)}:{preferred.document_id}:1:3")
    assert all(source.evidence.field_path == "facts[0].normalized_value" for source in sources if source != location)


@pytest.mark.no_db
@pytest.mark.parametrize('changed', ['quote', 'printed_page', 'section_ref'])
def test_unit_projection_selects_one_passage_per_field_and_page_without_database(changed):
    from app.declarations.approval import build_approval_plan
    item, candidates, evidence, documents = _same_page_field_path_graph()
    unit = next(candidate for candidate in candidates if candidate.candidate_type == 'UNIT_CREATE')
    setattr(evidence[unit.id][-1], changed, 'Distinct synthetic citation metadata')
    original = [_citation_snapshot(row) for row in evidence[unit.id]]
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    reordered = build_approval_plan(item, candidates, {key: list(reversed(rows)) for key, rows in evidence.items()}, [], documents)
    assert plan.fact_sources == reordered.fact_sources
    sources = [source for source in plan.fact_sources if source.candidate_id == unit.id]
    assert len(sources) == 4
    assert [_citation_snapshot(row) for row in evidence[unit.id]] == original


def test_unit_projection_preserves_generic_legacy_citations_without_database():
    from app.declarations.approval import build_approval_plan
    item, candidates, evidence, documents = _same_page_field_path_graph()
    for candidate in candidates:
        if candidate.candidate_type == 'UNIT_CREATE':
            evidence[candidate.id] = evidence[candidate.id][:1]
            evidence[candidate.id][0].field_path = None
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    unit_sources = [source for source in plan.fact_sources if source.subject_kind == 'UNIT']
    assert len(unit_sources) == 12 and all(source.evidence.field_path is None for source in unit_sources)


@pytest.mark.parametrize('extra_source', ['page', 'document'])
def test_unit_projection_retains_multiple_sources_and_original_indexes_without_database(extra_source):
    from app.declarations.approval import build_approval_plan, deterministic_id, value_fingerprint
    item, candidates, evidence, documents = _same_page_field_path_graph()
    unit = next(candidate for candidate in candidates if candidate.candidate_type == 'UNIT_CREATE')
    if extra_source == 'page':
        documents[0].page_count = 2
        document_id, page = documents[0].id, 2
    else:
        document_id, page = uuid.UUID(int=2**128 - 1), 1
        documents.append(PropertyDocument(id=document_id, organization_id=item.organization_id,
            page_count=1, archived_at=None, property_id=None))
    evidence[unit.id].append(DeclarationCandidateEvidence(id=uuid.uuid4(), organization_id=item.organization_id,
        import_id=item.id, candidate_id=unit.id, document_id=document_id, pdf_page=page,
        quote=evidence[unit.id][0].quote, field_path='opaque.additional.source'))
    plan = build_approval_plan(item, candidates, evidence, [], documents)
    sources = [source for source in plan.fact_sources if source.subject_kind == 'UNIT']
    assert len(sources) == 16
    retained = [source for source in sources if source.evidence.document_id == document_id and source.evidence.pdf_page == page]
    assert len(retained) == 4
    for source in retained:
        assert source.id == deterministic_id(item.organization_id, item.id, 'fact_source',
            f'{unit.stable_key}:{source.field_key}:{value_fingerprint(source.approved_value_json)}:{document_id}:{page}:4')


@pytest.mark.no_db
@pytest.mark.parametrize('candidate_type,subject_kind', [('PROPERTY_FIELD', 'PROPERTY'), ('LEGAL_REFERENCE', 'LEGAL_REFERENCE'), ('ASSIGNMENT', 'ASSIGNMENT'), ('UNIT_FIELD', 'UNIT')])
def test_projection_collapses_aliases_but_blocks_distinct_proposals_without_database(candidate_type, subject_kind):
    from app.declarations.approval import ApprovalConflict, EvidencePlan, _fact_sources, _validate_fact_source_collisions
    item = SimpleNamespace(organization_id=uuid.uuid4(), id=uuid.uuid4())
    candidate = SimpleNamespace(id=uuid.uuid4(), candidate_type=candidate_type, stable_key='synthetic-source')
    document = uuid.uuid4()
    citations = [EvidencePlan(document, 1, None, None, 'Synthetic citation', path) for path in ('opaque.a', 'opaque.b')]
    sources = _fact_sources(item, candidate, subject_kind, 'synthetic', 'details', _text('Synthetic'), citations)
    assert [source.evidence for source in sources] == [citations[0]]
    _validate_fact_source_collisions(sources)
    other = SimpleNamespace(id=uuid.uuid4(), candidate_type=candidate_type, stable_key="another-proposal")
    sources.extend(_fact_sources(item, other, subject_kind, 'synthetic', 'details', _text('Synthetic'), citations))
    with pytest.raises(ApprovalConflict, match='APPROVED_FACT_SOURCE_COLLISION') as exc:
        _validate_fact_source_collisions(sources)
    assert exc.value.candidate_id == other.id


@pytest.mark.no_db
def test_new_property_plan_uses_current_settlement_and_reports_remaining_shares():
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item, candidates, evidence, documents = _same_page_field_path_graph()
    unit = next(row for row in candidates if row.subject_key == "unit:2")
    notice = DeclarationCandidateIssue(
        candidate_id=unit.id, code="EVIDENCE_QUOTE_NOT_FOUND", severity="BLOCKER", resolution_status="OPEN"
    )
    plan = build_approval_plan(item, candidates, evidence, [notice], documents)
    assert len(plan.units) == 3
    assert notice.resolution_status == "OPEN"
    unit.review_status = "REJECTED"
    with pytest.raises(ApprovalConflict, match="OPEN_BLOCKER") as exc:
        build_approval_plan(item, candidates, evidence, [notice], documents)
    assert exc.value.values == (
        "Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 550 von 1.000 Miteigentumsanteilen, 450 fehlen. "
        "Die Anteile ergeben 550 von 1.000. "
        "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder nehmen Sie eine abgelehnte Einheit wieder auf."
    )


@pytest.mark.no_db
@pytest.mark.parametrize(("management", "case", "total"), [
    ("SEV", "part", None), ("SEV", "all", None), ("SEV", "excess", "1.450"),
    ("WEG", "part", "550"), ("WEG", "all", None), ("WEG", "excess", "1.450"),
])
def test_new_property_needs_the_full_share_total_unless_it_is_sev(management, case, total):
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item, candidates, evidence, documents = _same_page_field_path_graph()
    kind = next(row for row in candidates if row.field_key == "management_type")
    # A deed names the owners' association. The reviewer corrects the management type.
    kind.review_status, kind.corrected_value_json = "CORRECTED", _text(management)
    unit = next(row for row in candidates if row.subject_key == "unit:2")
    if case == "part":
        unit.review_status = "REJECTED"
    elif case == "excess":
        share = {"kind": "MEA", "numerator": 900, "denominator": 1000}
        unit.review_status, unit.corrected_value_json = "CORRECTED", {**unit.proposed_value_json, "mea": share}
    notice = DeclarationCandidateIssue(
        code="MEA_TOTAL_INVALID", severity="BLOCKER", resolution_status="OPEN",
        details_json={"mea_set_status": "COMPLETE"},
    )
    for issues in ([], [notice]):
        if total:
            with pytest.raises(ApprovalConflict, match="OPEN_BLOCKER") as exc:
                build_approval_plan(item, candidates, evidence, issues, documents)
            assert f"Die Anteile ergeben {total} von 1.000. Bitte " in exc.value.values
        else:
            plan = build_approval_plan(item, candidates, evidence, issues, documents)
            assert [row.mea_numerator for row in plan.units] == ([450, 100] if case == "part" else [450, 450, 100])


@pytest.mark.asyncio
async def test_new_sev_property_takes_over_a_part_of_the_house(
    client_a_clerk, fully_reviewed_new_property_import, migrator_session,
):
    from app.core.db import get_worker_tenant_session
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item = fully_reviewed_new_property_import.item
    rows = {row.stable_key: row for row in await migrator_session.scalars(
        select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id)
    )}
    rows["property:type"].proposed_value_json = _text("SEV")
    rows["unit-create:unit:1"].review_status = "REJECTED"
    migrator_session.add(DeclarationCandidateIssue(
        organization_id=item.organization_id, import_id=item.id, code="MEA_TOTAL_INVALID",
        severity="BLOCKER", resolution_status="OPEN", message="Es fehlen Einheiten.",
        details_json={"mea_set_status": "COMPLETE"},
    ))
    await migrator_session.commit()
    base = f"/api/declaration-imports/{item.id}"
    preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
    assert preview["can_approve"], preview
    warning, = preview["issues"]
    assert warning["severity"] == "WARNING" and "500.000 fehlen." in warning["message"]
    approved = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": item.draft_revision, "idempotency_key": "new-sev-property-0001",
    })
    assert approved.status_code == 200, approved.text
    property_id = uuid.UUID(approved.json()["property_id"])
    async with get_worker_tenant_session(item.organization_id) as session:
        units = (await session.execute(select(Unit.number, Unit.mea).where(Unit.property_id == property_id))).all()
    assert [tuple(row) for row in units] == [("2", 500_000)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("case", "severity", "sentence"), [
    ("unreadable", "BLOCKER", (
        "Die Summe der Miteigentumsanteile lässt sich noch nicht prüfen, weil nicht für jede Einheit genau ein Anteil "
        "feststeht. Betroffen: Einheit 2. Bitte korrigieren Sie falsch gelesene oder fehlende Anteile."
    )),
    ("two_readings", "BLOCKER", (
        "Die Summe der Miteigentumsanteile lässt sich noch nicht prüfen, weil nicht für jede Einheit genau ein Anteil "
        "feststeht. Betroffen: Einheit 2. Bitte korrigieren Sie falsch gelesene oder fehlende Anteile."
    )),
    ("sev_rejected", "WARNING", (
        "Es fehlen Einheiten: Erfasst ist 1 Einheit mit 500.000 von 1.000.000 Miteigentumsanteilen, 500.000 fehlen."
    )),
    ("weg_rejected", "BLOCKER", (
        "Es fehlen Einheiten: Erfasst ist 1 Einheit mit 500.000 von 1.000.000 Miteigentumsanteilen, 500.000 fehlen. "
        "Die Anteile ergeben 500.000 von 1.000.000. "
        "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder nehmen Sie eine abgelehnte Einheit wieder auf."
    )),
    ("all_rejected", "BLOCKER", (
        "Es ist keine Einheit zur Übernahme vorgesehen. Bitte nehmen Sie die abgelehnten Einheiten wieder auf."
    )),
])
async def test_share_total_sentence_follows_the_final_state_without_a_stored_notice(
    client_a_clerk, fully_reviewed_new_property_import, migrator_session, case, severity, sentence,
):
    """The import read every share exactly, so it stored no notice. Only the decisions open the gap."""
    item = fully_reviewed_new_property_import.item
    rows = {row.stable_key: row for row in await migrator_session.scalars(
        select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id)
    )}
    first, second = rows["unit-create:unit:1"], rows["unit-create:unit:2"]
    # Nothing else in the import may refer to a rejected unit.
    rows["assignment:parking"].review_status = rows["rule:heating"].review_status = "REJECTED"
    value = second.proposed_value_json
    if case == "unreadable":
        second.proposed_value_json = {key: part for key, part in value.items() if key != "mea"}
    elif case == "two_readings":
        second.proposed_value_json = {**value, "mea": {"alternatives": [
            value["mea"], {**value["mea"], "numerator": 400_000},
        ]}}
    else:
        second.review_status = "REJECTED"
    if case == "all_rejected":
        first.review_status = "REJECTED"
    if case == "sev_rejected":
        rows["property:type"].proposed_value_json = _text("SEV")
    await migrator_session.commit()
    base = f"/api/declaration-imports/{item.id}"
    preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
    line, = [row for row in preview["issues"] if row["code"] != "INCOMPLETE_UNIT"]
    assert (line["severity"], line["message"]) == (severity, sentence)
    # A unit without a share says so on its own card as well.
    assert [row["candidate_id"] for row in preview["issues"] if row is not line] == [str(second.id)] * (case == "unreadable")
    assert preview["can_approve"] == (severity == "WARNING")
    approved = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": item.draft_revision, "idempotency_key": "share-total-new-property-0001",
    })
    if severity == "WARNING":
        assert approved.status_code == 200, approved.text
    else:
        assert approved.status_code == 409 and approved.json()["detail"]["code"] == "OPEN_BLOCKER"
        assert approved.json()["detail"]["message"].endswith(sentence)


@pytest.mark.no_db
@pytest.mark.parametrize("opposite_decision", ["REJECTED", "CORRECTED"])
def test_both_plans_keep_the_rule_value_but_drop_resolved_conflict_edges(opposite_decision):
    from app.declarations.approval import build_approval_plan, build_existing_approval_plan
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item, candidates, evidence, documents = _same_page_field_path_graph()
    rules = []
    for subject in ("rule:first", "rule:other"):
        rule = _candidate(item, stable_key=subject, candidate_type="RULE", subject_key=subject, value={
            "title": "Kosten", "topic": "costs", "summary": "Nach MEA", "scope": {}, "effect": {},
            "clarification_needed": False, "conflicts_with_subject_keys": ["rule:other"] if not rules else [],
        })
        rule.id = uuid.uuid4()
        rule.requires_individual_review = True
        evidence[rule.id] = [DeclarationCandidateEvidence(
            id=uuid.uuid4(), organization_id=item.organization_id, candidate_id=rule.id,
            document_id=documents[0].id, pdf_page=1, quote=subject,
        )]
        rules.append(rule)
    first, other = rules
    other.review_status = opposite_decision
    if opposite_decision == "CORRECTED":
        other.corrected_value_json = {**other.proposed_value_json, "title": "Andere Kosten"}
    issue = DeclarationCandidateIssue(
        candidate_id=first.id, code="EFFECTIVE_RULE_CONFLICT_UNRESOLVED", severity="BLOCKER",
        resolution_status="OPEN",
    )
    new = build_approval_plan(item, [*candidates, *rules], evidence, [issue], documents)
    assert not new.rule_relations
    item.mode = "EXISTING_PROPERTY"
    item.target_property_id = uuid.uuid4()
    prop = SimpleNamespace(
        id=item.target_property_id, organization_id=item.organization_id, name="WEG", street="Straße 1",
        zip_code="01234", city="Ort", management_type="WEG", mea_denominator=1000, mea_scale_status="CONFIRMED",
    )
    existing = build_existing_approval_plan(item, rules, evidence, [issue], documents, prop, [], [])
    for planned in (new.rules, existing.rules_created):
        rule = next(row for row in planned if row.source_stable_key == first.subject_key)
        assert not rule.conflicts_with_subject_keys
        assert rule.approved_value_json["conflicts_with_subject_keys"] == ["rule:other"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "stable_key", "message"), [
    ("INCOMPLETE_UNIT", "unit-create:unit:1", "Es fehlt die Nutzungsart. Bitte ergänzen Sie die Angabe als Korrektur oder lehnen Sie den Vorschlag ab."),
    ("INCOMPLETE_PROPERTY", "property:name", "Für das neue Objekt fehlt eine Pflichtangabe: Name, Straße, PLZ, Ort, Verwaltungsart oder MEA-Nenner."),
    ("MEA_TOTAL_INVALID", "unit-create:unit:1", "Die Anteile ergeben 500.000 von 1.000.000."),
    ("DUPLICATE_UNIT_NUMBER", "unit-create:unit:2", "Mehrfach vorhanden: 1."),
    ("DANGLING_UNIT_REFERENCE", "assignment:parking", "Der Vorschlag bezieht sich auf eine Einheit, die nicht übernommen wird."),
    ("DANGLING_RULE_REFERENCE", "rule:heating", "Die Regel bezieht sich auf eine Regel, die nicht übernommen wird."),
    ("EVIDENCE_REQUIRED", "property:name", "Für mindestens einen Vorschlag fehlt die erforderliche Fundstelle."),
    ("", "unit-create:unit:2", ""),
])
async def test_new_property_preview_and_approval_use_the_same_plan(
    client_a_clerk, fully_reviewed_new_property_import, migrator_session, code, stable_key, message,
):
    from app.core.db import get_engine

    item = fully_reviewed_new_property_import.item
    candidate = await migrator_session.scalar(select(DeclarationCandidate).where(
        DeclarationCandidate.organization_id == item.organization_id,
        DeclarationCandidate.import_id == item.id, DeclarationCandidate.stable_key == stable_key,
    ))
    if code in {"INCOMPLETE_PROPERTY", "MEA_TOTAL_INVALID"}:
        candidate.review_status = "REJECTED"
    elif code == "INCOMPLETE_UNIT":
        candidate.proposed_value_json = {k: v for k, v in candidate.proposed_value_json.items() if k != "usage_type"}
    elif code == "DUPLICATE_UNIT_NUMBER":
        candidate.proposed_value_json = {**candidate.proposed_value_json, "number": _text("1")}
    elif code == "DANGLING_UNIT_REFERENCE":
        candidate.proposed_value_json = {**candidate.proposed_value_json, "unit_subject_key": _text("unit:missing")}
    elif code == "DANGLING_RULE_REFERENCE":
        candidate.proposed_value_json = {**candidate.proposed_value_json, "supersedes_subject_keys": ["rule:missing"]}
    elif code == "EVIDENCE_REQUIRED":
        await migrator_session.execute(text("""DELETE FROM declaration_candidate_evidence
            WHERE organization_id=:org AND candidate_id=:candidate"""), {"org": item.organization_id, "candidate": candidate.id})
    else:
        migrator_session.add(DeclarationCandidateIssue(
            organization_id=item.organization_id, import_id=item.id, candidate_id=candidate.id,
            code="EVIDENCE_QUOTE_NOT_FOUND", severity="BLOCKER", resolution_status="OPEN", message="Beleg",
        ))
    candidate_id = str(candidate.id)
    await migrator_session.commit()
    base = f"/api/declaration-imports/{item.id}"
    writes = []

    def record_writes(_connection, _cursor, statement, _parameters, context, _executemany):
        if context.isinsert or context.isupdate or context.isdelete or statement.lstrip().split()[0].upper() in {
            "INSERT", "UPDATE", "DELETE", "TRUNCATE", "MERGE",
        }:
            writes.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", record_writes)
    try:
        preview = await client_a_clerk.get(f"{base}/approval-preview")
    finally:
        event.remove(engine, "before_cursor_execute", record_writes)
    assert not writes
    assert preview.status_code == 200
    body = preview.json()
    assert body["can_approve"] is (not code) and not body["pending_candidate_ids"]
    assert body["draft_revision"] == item.draft_revision
    if code == "INCOMPLETE_UNIT":
        cards = (await client_a_clerk.get(f"{base}/candidates")).json()
        assert {card["id"]: card["issues"] for card in cards if card["issues"]} == {candidate_id: body["issues"]}
    if code:
        line, = body["issues"]
        assert line["id"] == f"preview-approval:{code}" + (f":{candidate_id}" if code == "INCOMPLETE_UNIT" else "")
        assert line["code"] == code
        refusal = "OPEN_BLOCKER" if code == "MEA_TOTAL_INVALID" else code
        assert line["severity"] == "BLOCKER" and message in line["message"] and code not in line["message"]
        if code != "MEA_TOTAL_INVALID":
            assert line["candidate_id"] == candidate_id
    else:
        assert not body["issues"]
    approved = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": item.draft_revision, "idempotency_key": "preview-new-property-0001",
    })
    if code:
        assert approved.status_code == 409 and approved.json()["detail"]["code"] == refusal
        assert approved.json()["detail"]["message"].endswith(line["message"])
    else:
        assert approved.status_code == 200


@pytest.mark.no_db
def test_unreadable_numbers_on_two_floors_survive_through_approval():
    from dataclasses import asdict
    from app.declarations.approval import build_approval_plan
    from app.declarations.pipeline import _assemble_reconciliation
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer
    from app.declarations.validation import validate_reconciliation

    item, rows, evidence, documents = _same_page_field_path_graph()
    rows = [r for r in rows if r.candidate_type == "PROPERTY_FIELD"]
    source = [dict(document_key="source", pdf_page=1, quote="Miteigentumsanteile")]
    core = CoreExtractionOutput(units=[
        dict(number=number, usage_type=usage, location=location, share=share, confidence=1, evidence=source)
        for number, usage, location, share in [
            ("[unreadable]", "WOHNUNG", "Erdgeschoss", "450"),
            ("[unreadable]", "WOHNUNG", "Obergeschoss", "450"),
            ("G1", "STELLPLATZ", None, "100"),
        ]
    ], facts=[dict(subject_key="property", field="mea_denominator", raw_value="1.000",
                   normalized_value={"kind": "INTEGER", "value": 1000}, confidence=1, evidence=source)])
    output, _ = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), item.mode)
    inventory = DocumentInventoryOutput(documents=[dict(document_key="source", document_type="DECLARATION", title="Urkunde")])
    drafts, issues = _candidate_drafts(item, inventory, output, validate_reconciliation(output, {"source": 1}, 1000),
                                       {"source": documents[0].id}, None, [])
    creates = [d for d in drafts if d.candidate_type == "UNIT_CREATE"]
    assert len(creates) == 3
    assert not issues
    for i, draft in enumerate(creates):
        row = _candidate(item, stable_key=draft.stable_key, candidate_type=draft.candidate_type,
                         subject_key=draft.subject_key, value=draft.proposed_value_json)
        row.id = uuid.uuid4()
        evidence[row.id] = [DeclarationCandidateEvidence(id=uuid.uuid4(), candidate_id=row.id, **asdict(e))
                            for e in draft.evidence]
        if "number" not in row.proposed_value_json:
            row.review_status = "CORRECTED"
            row.corrected_value_json = {**row.proposed_value_json, "number": _text(str(i + 1))}
        rows.append(row)
    plan = build_approval_plan(item, rows, evidence, [], documents)
    assert sorted(u.mea_numerator for u in plan.units) == [100, 450, 450]


@pytest.mark.no_db
@pytest.mark.parametrize("management", ["WEG", "SEV"])
def test_units_without_a_number_lead_from_the_answers_to_the_approval(management):
    """Rows on far pages and on the page two requests share. The second look at that page reads the numbers of two rows."""
    from dataclasses import asdict
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.declarations.batching import PageBatcher
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core, _with_unit_reading
    from app.declarations.provider import PageInput
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput
    from app.declarations.settlement import EffectiveGraph, open_issues
    from app.declarations.validation import validate_reconciliation

    item, rows, evidence, documents = _same_page_field_path_graph()
    rows = [r for r in rows if r.candidate_type == "PROPERTY_FIELD"]
    next(r for r in rows if r.field_key == "management_type").proposed_value_json = _text(management)
    documents[0].page_count = 30
    pages = [PageInput(document_key="source", pdf_page=page, text="Text", quality=1.0) for page in range(1, 31)]

    def unit(page, number="[unreadable]", share="50/1.000", usage="STELLPLATZ"):
        return dict(number=number, usage_type=usage, share=share, confidence=1,
                    evidence=[dict(document_key="source", pdf_page=page, quote="Miteigentumsanteile")])

    def answer(kind, batch, units):
        given = {page.pdf_page for page in batch.pages}
        return _with_unit_reading(kind(units=[row for row in units if row["evidence"][0]["pdf_page"] in given]), batch)

    core = _merge_core([
        answer(lambda units: CoreExtractionOutput(units=units, facts=[]), batch, [
            unit(2, "1", "750/1.000", "WOHNUNG"), unit(3), unit(20), unit(20), unit(24), unit(25),
        ]) for batch in PageBatcher(20, 80_000).batch(pages)
    ])
    core.facts = CoreExtractionOutput(units=[], facts=[dict(
        subject_key="property", field="mea_denominator", raw_value="1.000", confidence=1,
        normalized_value={"kind": "INTEGER", "value": 1000}, evidence=unit(1)["evidence"],
    )]).facts
    again, = PageBatcher(20, 80_000, overlap=False).batch(pages[19:20])
    recheck = answer(lambda units: TargetedRecheckOutput(units=units), again, [unit(20, "G1"), unit(20, "G2")])
    output, notices = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), item.mode, recheck)
    inventory = DocumentInventoryOutput(documents=[dict(document_key="source", document_type="DECLARATION", title="Urkunde")])
    drafts, issues = _candidate_drafts(item, inventory, output, [*notices, *validate_reconciliation(output, {"source": 30}, 1000)],
                                       {"source": documents[0].id}, None, [])
    creates = [draft for draft in drafts if draft.candidate_type == "UNIT_CREATE"]
    # The import does not decide which row is G1: page 20 has four proposals for its two parking spaces, all with a notice.
    reread = {draft.stable_key for draft in creates if any(source.pdf_page == 20 for source in draft.evidence)}
    assert len(creates) == 8 and len(reread) == 4
    assert {issue.candidate_stable_key for issue in issues if issue.code == "UNIT_READINGS_DIFFER"} == reread
    for draft in creates:
        row = _candidate(item, stable_key=draft.stable_key, candidate_type=draft.candidate_type,
                         subject_key=draft.subject_key, value=draft.proposed_value_json)
        row.id = uuid.uuid4()
        evidence[row.id] = [DeclarationCandidateEvidence(id=uuid.uuid4(), candidate_id=row.id, **asdict(e))
                            for e in draft.evidence]
        rows.append(row)

    unnumbered = [row for row in rows if row.candidate_type == "UNIT_CREATE" and "number" not in row.proposed_value_json]
    assert len(unnumbered) == 5
    with pytest.raises(ApprovalConflict):
        build_approval_plan(item, rows, evidence, [], documents)
    for row in unnumbered:
        if row.stable_key in reread:
            row.review_status = "REJECTED"
    unnumbered = [row for row in unnumbered if row.review_status != "REJECTED"]
    lines = open_issues([], EffectiveGraph.from_candidates(rows, mode=item.mode, scale=None))
    assert {(line.code, line.severity, line.candidate_id) for line in lines} == {
        ("INCOMPLETE_UNIT", "BLOCKER", row.id) for row in unnumbered
    } and len(unnumbered) == 3
    with pytest.raises(ApprovalConflict, match="INCOMPLETE_UNIT") as refusal:
        build_approval_plan(item, rows, evidence, [], documents)
    assert refusal.value.candidate_id == unnumbered[0].id
    assert refusal.value.values.startswith("Einheit ohne lesbare Nummer: Es fehlt die Nummer.")
    for index, row in enumerate(unnumbered):
        row.review_status = "CORRECTED"
        row.corrected_value_json = {**row.proposed_value_json, "number": _text(f"S{index}")}
    plan = build_approval_plan(item, rows, evidence, [], documents)
    assert sorted(unit.number for unit in plan.units) == ["1", "G1", "G2", "S0", "S1", "S2"]
    assert sum(unit.mea_numerator for unit in plan.units) == 1000


@pytest.mark.no_db
@pytest.mark.parametrize("answers,decisions,expected", [
    # Three parking spaces: G1 on the ground floor, G2 and G3 above.
    ([
        [("Garage", 50, None), ("G3", 50, "OG"), ("Garage", 50, "OG")],
        [("[unreadable]", 50, None), ("G2", 50, None), ("Garage", 50, "OG")],
        [("G [unreadable]", 50, "OG"), ("G1", 50, "EG"), ("G2", 50, None)],
    ], {("Garage", 50, None): None, ("Garage", 50, "OG"): None, (None, 50, None): None, (None, 50, "OG"): None},
     {("G1", 50, "EG"), ("G2", 50, None), ("G3", 50, "OG")}),
    # Two parking spaces, one of them G2.
    ([
        [("[unreadable]", 50, None), ("[unreadable]", 50, "OG")],
        [("[unreadable]", 50, None), ("G2", 50, None)],
        [("Garage", 50, None), ("[unreadable]", 50, "OG")],
    ], {(None, 50, None): None, (None, 50, "OG"): None}, {("G2", 50, None), ("Garage", 50, None)}),
    # The ground floor belongs to G3. The first two answers alone would give it to G1.
    ([
        [("[unreadable]", 100, "EG")],
        [("G1", 100, None)],
        [("G3", 100, "EG"), ("G1", 100, None)],
    ], {(None, 100, "EG"): None}, {("G1", 100, None), ("G3", 100, "EG")}),
    # Two answers. 11 has 100 shares on the ground floor, 12 has 50 on the first floor.
    ([
        [("1 [unreadable]", None, "OG"), ("[unreadable]", None, None)],
        [("11", 100, None), ("Garage", 50, None)],
    ], {(None, None, "OG"): None, (None, None, None): None, ("Garage", 50, None): {"number": "12", "location": "OG"}},
     {("11", 100, None), ("12", 50, "OG")}),
    # The same with G1 and G2, whose number the second answer reads in part.
    ([
        [("G [unreadable]", None, "OG"), ("[unreadable]", None, None)],
        [("G1", 100, None), ("[unreadable]2", 50, None)],
    ], {(None, None, "OG"): None, (None, None, None): None, (None, 50, None): {"number": "G2", "location": "OG"}},
     {("G1", 100, None), ("G2", 50, "OG")}),
])
def test_differing_readings_of_a_page_reach_the_approval_only_with_a_notice(answers, decisions, expected):
    """Page 20 of 39 lies in two core requests, and a third answer is the recheck. Nothing wrong is stored in silence."""
    from dataclasses import asdict
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.declarations.batching import PageBatcher
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core, _with_unit_reading
    from app.declarations.provider import PageInput
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput
    from app.declarations.validation import validate_reconciliation

    item, graph, graph_evidence, documents = _same_page_field_path_graph()
    documents[0].page_count = 39
    pages = [PageInput(document_key="source", pdf_page=page, text="Text", quality=1.0) for page in range(1, 40)]
    batches = [*PageBatcher(20, 80_000).batch(pages), *PageBatcher(20, 80_000, overlap=False).batch(pages[19:20])]

    def unit(page, number, share, location, usage="STELLPLATZ"):
        return dict(number=number, usage_type=usage, share=f"{share}/1.000" if share else "[unreadable]", location=location,
                    confidence=1, evidence=[dict(document_key="source", pdf_page=page, quote="Miteigentumsanteile")])

    def accept_all(share):
        """What a user gets who accepts every proposal: the rows, their evidence and the notices by proposal."""
        listed = [[unit(20, *row) for row in answer] for answer in answers]
        listed[0].append(unit(2, "1", share, None, "WOHNUNG"))
        core = _merge_core([
            _with_unit_reading(CoreExtractionOutput(units=rows, facts=[]), batch) for rows, batch in zip(listed[:2], batches)
        ])
        core.facts = CoreExtractionOutput(units=[], facts=[dict(
            subject_key="property", field="mea_denominator", raw_value="1.000", confidence=1,
            normalized_value={"kind": "INTEGER", "value": 1000}, evidence=unit(1, "1", 1, None)["evidence"],
        )]).facts
        recheck = _with_unit_reading(TargetedRecheckOutput(units=listed[2]), batches[2]) if listed[2:] else None
        output, notices = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), item.mode, recheck)
        inventory = DocumentInventoryOutput(documents=[dict(document_key="source", document_type="DECLARATION", title="Urkunde")])
        drafts, issues = _candidate_drafts(
            item, inventory, output, [*notices, *validate_reconciliation(output, {"source": 39}, 1000)],
            {"source": documents[0].id}, None, [],
        )
        rows, evidence = [row for row in graph if row.candidate_type == "PROPERTY_FIELD"], dict(graph_evidence)
        for draft in drafts:
            if draft.candidate_type == "UNIT_CREATE":
                row = _candidate(item, stable_key=draft.stable_key, candidate_type=draft.candidate_type,
                                 subject_key=draft.subject_key, value=draft.proposed_value_json)
                row.id = uuid.uuid4()
                evidence[row.id] = [DeclarationCandidateEvidence(id=uuid.uuid4(), candidate_id=row.id, **asdict(source))
                                    for source in draft.evidence]
                rows.append(row)
        return rows, evidence, {issue.candidate_stable_key for issue in issues if issue.code == "UNIT_READINGS_DIFFER"}

    def shown(row):
        value = {field: row.proposed_value_json.get(field) or {} for field in ("number", "mea", "location")}
        return value["number"].get("value"), value["mea"].get("numerator"), value["location"].get("value")

    correct = 1000 - sum(share for _, share, _ in expected)
    rows, _, noticed = accept_all(correct)
    page = [row for row in rows if row.candidate_type == "UNIT_CREATE" and shown(row)[0] != "1"]
    assert noticed == {row.stable_key for row in page}
    # Accepting every proposal is refused, also when a wrong share of the flat makes the total fit.
    for share in (correct, 1000 - sum(shown(row)[1] or 0 for row in page)):
        rows, evidence, _ = accept_all(share)
        with pytest.raises(ApprovalConflict):
            build_approval_plan(item, rows, evidence, [], documents)

    rows, evidence, _ = accept_all(correct)
    decided = {shown(row): row for row in rows if row.candidate_type == "UNIT_CREATE"}
    for card, corrected in decisions.items():
        row = decided[card]
        row.review_status = "CORRECTED" if corrected else "REJECTED"
        row.corrected_value_json = corrected and row.proposed_value_json | {key: _text(value) for key, value in corrected.items()}
    plan = build_approval_plan(item, rows, evidence, [], documents)
    assert {(unit.number, unit.mea_numerator, unit.location or None) for unit in plan.units} == {("1", correct, None), *expected}


@pytest.mark.no_db
@pytest.mark.parametrize("heading", [[3], []])
@pytest.mark.parametrize("number", ["Garage", "-"])
def test_a_page_cited_only_as_a_heading_rules_no_row_out(number, heading):
    """Page 3 lists the units, page 4 gives their shares. No answer says whether the row without a number is 11 or 12."""
    from dataclasses import asdict
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.declarations.batching import PageBatcher
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core, _with_unit_reading
    from app.declarations.provider import PageInput
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput
    from app.declarations.validation import validate_reconciliation

    item, rows, evidence, documents = _same_page_field_path_graph()
    rows = [r for r in rows if r.candidate_type == "PROPERTY_FIELD"]
    next(r for r in rows if r.field_key == "management_type").proposed_value_json = _text("SEV")
    documents[0].page_count = 6
    pages = [PageInput(document_key="source", pdf_page=page, text="Text", quality=1.0) for page in range(1, 7)]

    def unit(number, *cited, share="50", usage="STELLPLATZ"):
        return dict(number=number, usage_type=usage, share=f"{share}/1.000", confidence=1,
                    evidence=[dict(document_key="source", pdf_page=page, quote="Miteigentumsanteile") for page in cited])

    table = [unit("11", *heading, 4), unit("12", *heading, 4)]
    batch, = PageBatcher(20, 80_000).batch(pages)
    again, = PageBatcher(20, 80_000, overlap=False).batch(pages[2:4])
    core = _merge_core([_with_unit_reading(CoreExtractionOutput(units=[
        unit("1", 2, share="700", usage="WOHNUNG"), unit("11", 3), unit(number, 3), *table,
    ], facts=[]), batch)])
    core.facts = CoreExtractionOutput(units=[], facts=[dict(
        subject_key="property", field="mea_denominator", raw_value="1.000", confidence=1,
        normalized_value={"kind": "INTEGER", "value": 1000}, evidence=unit("1", 2)["evidence"],
    )]).facts
    recheck = _with_unit_reading(TargetedRecheckOutput(units=[unit(number, 3), unit("12", 3), *table]), again)
    output, notices = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), item.mode, recheck)
    inventory = DocumentInventoryOutput(documents=[dict(document_key="source", document_type="DECLARATION", title="Urkunde")])
    drafts, issues = _candidate_drafts(item, inventory, output, [*notices, *validate_reconciliation(output, {"source": 6}, 1000)],
                                       {"source": documents[0].id}, None, [])
    for draft in drafts:
        if draft.candidate_type == "UNIT_CREATE":
            row = _candidate(item, stable_key=draft.stable_key, candidate_type=draft.candidate_type,
                             subject_key=draft.subject_key, value=draft.proposed_value_json)
            row.id = uuid.uuid4()
            evidence[row.id] = [DeclarationCandidateEvidence(id=uuid.uuid4(), candidate_id=row.id, **asdict(source))
                                for source in draft.evidence]
            rows.append(row)

    cards = {row.stable_key: (row.proposed_value_json.get("number") or {}).get("value")
             for row in rows if row.candidate_type == "UNIT_CREATE"}
    noticed = {issue.candidate_stable_key for issue in issues if issue.code == "UNIT_READINGS_DIFFER"}
    assert len(cards) == 4
    assert noticed == {key for key, shown in cards.items() if shown != "1"}
    # A named row still fits into the total of an SEV property, so only the notice on its card tells of the duplicate.
    if number == "Garage":
        plan = build_approval_plan(item, rows, evidence, [], documents)
        assert sum(unit.mea_numerator for unit in plan.units) == 850
    else:
        with pytest.raises(ApprovalConflict, match="INCOMPLETE_UNIT"):
            build_approval_plan(item, rows, evidence, [], documents)


@pytest.mark.no_db
@pytest.mark.parametrize("missing,sentence", [
    (["number"], "Es fehlt die Nummer. Bitte ergänzen Sie die Angabe als Korrektur oder lehnen Sie den Vorschlag ab."),
    (["number", "mea"], "Es fehlen die Nummer und der Miteigentumsanteil. "
                        "Bitte ergänzen Sie die Angaben als Korrektur oder lehnen Sie den Vorschlag ab."),
    (["number", "usage_type", "mea"], "Es fehlen die Nummer, die Nutzungsart und der Miteigentumsanteil. "
                                      "Bitte ergänzen Sie die Angaben als Korrektur oder lehnen Sie den Vorschlag ab."),
])
def test_an_incomplete_unit_names_what_is_missing_until_it_is_corrected_or_rejected(missing, sentence):
    from app.declarations.settlement import EffectiveGraph, open_issues
    from app.models.declaration_candidate import DeclarationCandidateIssue

    item, rows, _, _ = _same_page_field_path_graph()
    unit = next(row for row in rows if row.candidate_type == "UNIT_CREATE")
    complete = unit.proposed_value_json
    unit.proposed_value_json = {field: value for field, value in complete.items() if field not in missing}

    def incomplete(*stored):
        graph = EffectiveGraph.from_candidates(rows, mode=item.mode, scale=None)
        return [line for line in open_issues(stored, graph) if line.code == "INCOMPLETE_UNIT"]

    line, = incomplete()
    assert (line.candidate_id, line.message) == (unit.id, sentence)
    # The unread share has a notice of its own and is not named twice.
    share = DeclarationCandidateIssue(id=uuid.uuid4(), code="MEA_VALUE_TYPE_INVALID", severity="BLOCKER",
                                      resolution_status="OPEN", message="Anteil", candidate_id=unit.id)
    if "mea" in missing:
        line, = incomplete(share)
        assert "Miteigentumsanteil" not in line.message
    unit.review_status, unit.corrected_value_json = "CORRECTED", complete
    assert not incomplete()
    unit.corrected_value_json = {**complete, "number": {"kind": "TEXT", "value": " "}}
    line, = incomplete()
    assert line.message.startswith("Es fehlt die Nummer.")
    unit.review_status = "REJECTED"
    assert not incomplete()


@pytest.mark.no_db
@pytest.mark.parametrize("management", ["WEG", "SEV"])
@pytest.mark.parametrize("change,expected", [
    (None, "900 von 1.000 Miteigentumsanteilen, 100 fehlen."),
    (600, "Die Anteile ergeben 1.050 von 1.000."),
    (500, "950 von 1.000 Miteigentumsanteilen, 50 fehlen."),
    (550, ""),
    ("reject", "1 Einheit mit 450 von 1.000 Miteigentumsanteilen, 550 fehlen."),
    ("empty", "Es wurden keine Einheiten erkannt."),
])
def test_final_share_total_and_approval(management, change, expected):
    from app.declarations.approval import ApprovalConflict, build_approval_plan
    from app.declarations.settlement import EffectiveGraph, open_issues
    from app.models.declaration_candidate import DeclarationCandidateIssue
    from app.services.declaration_review_service import _evaluated_issue

    item, rows, evidence, documents = _same_page_field_path_graph()
    rows = rows[:-1] if change != "empty" else rows[:-3]
    next(r for r in rows if r.field_key == "management_type").proposed_value_json = _text(management)
    if change == "reject":
        rows[-1].review_status = "REJECTED"
    elif isinstance(change, int):
        value = rows[-1].proposed_value_json
        rows[-1].review_status = "CORRECTED"
        rows[-1].corrected_value_json = {**value, "mea": {**value["mea"], "numerator": change}}
    notice = DeclarationCandidateIssue(
        id=uuid.uuid4(), code="MEA_TOTAL_INVALID", severity="BLOCKER", resolution_status="OPEN",
        message=("Es wurden keine Einheiten erkannt. Von 1.000 Miteigentumsanteilen ist keiner zugeordnet."
                 if change == "empty" else
                 "Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 900 von 1.000 Miteigentumsanteilen, 100 fehlen."),
        details_json={"mea_set_status": "COMPLETE"},
    )
    graph = EffectiveGraph.from_candidates(rows, mode=item.mode, scale=None)
    current = open_issues([notice], graph)
    blocked = bool(expected) and (management == "WEG" or change in {"empty", 600})
    if expected:
        line, = [_evaluated_issue(i, graph, preview=True) for i in current]
        assert expected in line.message
        assert line.severity == ("BLOCKER" if blocked else "WARNING")
        if change == 600:
            assert "Es fehlen" not in line.message
        if change in {500, 600, "reject"}:
            assert "100 fehlen." not in line.message
        if change == "empty":
            assert "manuell" in line.message
    else:
        assert not current
    if blocked:
        with pytest.raises(ApprovalConflict, match="OPEN_BLOCKER") as exc:
            build_approval_plan(item, rows, evidence, [notice], documents)
        if change == "empty":
            assert expected in exc.value.values
    else:
        build_approval_plan(item, rows, evidence, [notice], documents)
