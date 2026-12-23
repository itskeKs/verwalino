"""Revision 0230: an owner notice is made for a unit and concerns all its owners (issue #1127, part D of #1051).

The rehearsals run the revision's own `downgrade()` and `upgrade()` in a savepoint of the guarded disposable database and roll it
back, as the tests of 0229 do, so what earlier tests of the session committed is untouched.
"""
from __future__ import annotations

import importlib
import json
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.test_m7_dunning import (
    levy_db as levy_db, levy_fixture as levy_fixture, scope_seed as scope_seed, worker_tenant as worker_tenant)

MIGRATION = "migrations.versions.0230_dunning_notice_unit"
NEWER = "migrations.versions.0231_dunning_unit_frozen_owners"
RETENTION_EDGES = "migrations.versions.0246_retention_edges_follow_their_reader"
ITEM = {"payment_type": "SONDERZAHLUNG", "period_year": 2026, "period_month": 6, "soll": "3000.00", "ist": "0.00",
        "open_amount": "3000.00", "due_date": "2026-06-15"}
NOTICE = ("INSERT INTO dunning_notice(id,organization_id,{counterparty},level,issue_date,due_date,principal_amount,fee_amount,"
          "total_amount,included_items,status{issued}) VALUES (:id,:org,:counterparty,1,'2026-06-16','2026-06-30',3000,0,3000,"
          "CAST(:items AS jsonb),:status{issued_values})")
NEW_FUNCTIONS = ("dunning_notice_owner_ids(uuid,uuid,text,jsonb,jsonb)", "dunning_legacy_subject_clear(uuid,uuid,uuid,uuid)",
                 "dunning_scope_access(uuid,uuid,text,uuid,uuid,uuid)", "dunning_unit_history_complete(uuid,uuid,uuid[])",
                 "dunning_notice_contact_access(uuid,uuid,uuid,uuid,text,jsonb,jsonb,text)",
                 "dunning_notice_contact_access_at_mode(uuid,jsonb,text,uuid,text)")


class Rehearsal:
    """A connection of the migrator with the revision's operations, inside a transaction that is rolled back.

    `module` is the revision that is rehearsed. The rehearsal of 0230 starts on the schema before 0231: the trigger of 0231 is
    bound to `dunning_notice.unit_id`, which the downgrade of 0230 drops, so its own `downgrade()` peels it off first."""

    module = MIGRATION

    def __enter__(self):
        from tests.conftest import MIGRATOR_SYNC_URL

        self.engine = create_engine(MIGRATOR_SYNC_URL)
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        self.operations = Operations.context(MigrationContext.configure(self.connection))
        self.operations.__enter__()
        self.migration = importlib.import_module(self.module)
        # Notices of earlier tests of the session: the rehearsal looks at its own rows only.
        # Quarantine dispositions of earlier tests reference notices; the contexts and the dispositions go with them.
        for table in ("dunning_notice", "dunning_scope_context", "dunning_quarantine_disposition"):
            self.connection.execute(text(f"ALTER TABLE public.{table} DISABLE TRIGGER USER"))
        self.connection.execute(text("SET LOCAL row_security=off"))
        for table in ("dunning_quarantine_disposition", "dunning_scope_context", "dunning_notice"):
            self.connection.execute(text(f"DELETE FROM public.{table}"))
        # The deferred foreign key checks of the deletes may not stay pending over the ALTER TABLE below.
        self.connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in ("dunning_notice", "dunning_scope_context", "dunning_quarantine_disposition"):
            self.connection.execute(text(f"ALTER TABLE public.{table} ENABLE TRIGGER USER"))
        if self.module == MIGRATION:
            from tests.migration_rehearsal import project_legacy_settlement_block_addresses
            # The outer transaction always rolls back at __exit__.
            with self.connection.begin_nested():
                project_legacy_settlement_block_addresses(self.connection)
                importlib.import_module("migrations.versions.0251_settlement_line_unit").downgrade()
            importlib.import_module("migrations.versions.0250_retention_cost_links_follow_their_invoice").downgrade()
            # Newest first: 0249 depends on unit_id and must leave the empty notice table before 0230 drops it.
            importlib.import_module("migrations.versions.0249_dunning_notice_plan").downgrade()
            # 0246 moves the edge of the owners of a unit notice into the loop, and the downgrade of 0230 looks for
            # it where 0230 wrote it.
            importlib.import_module("migrations.versions.0248_retention_snapshot_rows").downgrade()
            importlib.import_module("migrations.versions.0247_retention_statement_content").downgrade()
            importlib.import_module(RETENTION_EDGES).downgrade()
            importlib.import_module(NEWER).downgrade()
        return self

    def __exit__(self, *exc):
        self.operations.__exit__(*exc)
        self.transaction.rollback()
        self.connection.close()
        self.engine.dispose()


def insert_notice(connection, ids, *, unit=None, owner=None, status="draft", frozen=None, notice_id=None):
    """A notice of a unit (or of an owner) as the migrator writes it: no organization setting, so no guard of the runtime."""
    notice_id = notice_id or uuid.uuid4()
    issued = status == "issued"
    statement = NOTICE.format(counterparty="unit_id" if unit else "owner_profile_id",
                              issued=",issued_at,issued_by,frozen_display_names" if issued else "",
                              issued_values=",now(),:actor,CAST(:frozen AS jsonb)" if issued else "")
    params = {"id": notice_id, "org": ids["org"], "counterparty": unit or owner, "items": json.dumps([ITEM]), "status": status}
    if issued:
        params.update(actor=ids["actor"], frozen=json.dumps(frozen))
    connection.execute(text(statement), params)
    # The deferred context guard of the insert has nothing to check without a scope, and may not stay pending over DDL.
    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return notice_id


def catalog(connection):
    return [tuple(row) for row in connection.execute(text(
        "SELECT entity,disposition FROM organization_retention_catalog() ORDER BY entity"))]


def counterparty_check(state):
    """The definition of the counterparty check, whatever prefix the naming convention gave its name."""
    found = [definition for name, definition in state["constraints"] if name.endswith("one_counterparty")]
    assert len(found) == 1
    return found[0]


def shape(connection):
    """What the revision changes, as the database holds it: bodies, policies, constraints, columns and the new functions."""
    migration = importlib.import_module(MIGRATION)
    signatures = sorted({signature for signature, _, _ in migration.PATCHES} | {
        "public.validate_dunning_context()", "public.person_retention_categories()", "public.organization_retention_plan(uuid)"})
    bodies = {signature: connection.scalar(text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
                                           {"signature": signature}) for signature in signatures}
    policies = [tuple(row) for row in connection.execute(text(
        "SELECT policyname,cmd,permissive,qual,with_check FROM pg_policies WHERE tablename='dunning_notice' ORDER BY policyname"))]
    constraints = [tuple(row) for row in connection.execute(text(
        "SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.dunning_notice'::regclass ORDER BY conname"))]
    columns = [row[0] for row in connection.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='dunning_notice' ORDER BY ordinal_position"))]
    functions = {name: connection.scalar(text("SELECT to_regprocedure(:name) IS NOT NULL"), {"name": name}) for name in NEW_FUNCTIONS}
    copies = {name: connection.scalar(text("SELECT to_regprocedure(:name) IS NOT NULL"), {"name": name}) for name in (
        "validate_dunning_context_before0230()", "person_retention_categories_before0230()")}
    return {"bodies": bodies, "policies": policies, "constraints": constraints, "columns": columns, "functions": functions,
            "copies": copies}


async def test_the_upgrade_changes_no_existing_row_and_adds_the_column_the_constraints_and_the_functions(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        rehearsal.migration.downgrade()
        assert "unit_id" not in shape(connection)["columns"]
        parent_catalog = catalog(connection)
        owner_notice = insert_notice(connection, ids, owner=ids["owners"][0])
        before = connection.execute(text("SELECT to_jsonb(n) FROM dunning_notice n ORDER BY id")).all()
        rehearsal.migration.upgrade()
        after = connection.execute(text("SELECT to_jsonb(n)-'unit_id' FROM dunning_notice n ORDER BY id")).all()
        assert [row[0] for row in before] == [row[0] for row in after]
        assert connection.scalar(text("SELECT unit_id FROM dunning_notice WHERE id=:id"), {"id": owner_notice}) is None
        current = shape(connection)
        assert "unit_id" in current["columns"] and all(current["functions"].values()) and all(current["copies"].values())
        constraints = dict(current["constraints"])
        assert "num_nonnulls(tenant_profile_id, owner_profile_id, unit_id) = 1" in counterparty_check(current)
        assert "ck_dunning_notice_unit_owners" in constraints and "fk_dunning_notice_unit" in constraints
        # No table and no trigger was added: the retention catalog of 0147 is the one of the parent revision.
        assert catalog(connection) == parent_catalog


async def test_the_counterparty_is_exactly_one_and_an_issued_unit_notice_names_its_frozen_owners(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    unit, owner = ids["units"][0], ids["owners"][0]
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        insert_notice(connection, ids, unit=unit)
        point = connection.begin_nested()
        try:
            with pytest.raises(IntegrityError, match="ck_dunning_notice_one_counterparty"):
                connection.execute(text(
                    "INSERT INTO dunning_notice(organization_id,unit_id,owner_profile_id,level,issue_date,due_date,principal_amount,"
                    "fee_amount,total_amount,included_items) VALUES (:org,:unit,:owner,1,'2026-06-16','2026-06-30',1,0,1,'[]')"),
                    {"org": ids["org"], "unit": unit, "owner": owner})
        finally:
            point.rollback()
        for frozen in (None, {"values": {}}, {"values": {"owner_profile_ids": []}}, {"values": {"owner_profile_ids": ["x"]}},
                       {"values": {"owner_profile_ids": [1]}}, {"values": {"owner_profile_ids": "no"}}):
            point = connection.begin_nested()
            try:
                with pytest.raises(IntegrityError, match="ck_dunning_notice_unit_owners"):
                    insert_notice(connection, ids, unit=unit, status="issued", frozen=frozen)
            finally:
                point.rollback()
        insert_notice(connection, ids, unit=unit, status="issued", frozen={"values": {"owner_profile_ids": [str(owner)]}})
        # An unknown unit of the organization is no unit of it.
        point = connection.begin_nested()
        try:
            with pytest.raises(IntegrityError, match="fk_dunning_notice_unit"):
                insert_notice(connection, ids, unit=uuid.uuid4())
        finally:
            point.rollback()


async def test_owner_ids_are_the_frozen_ones_once_issued_and_the_owners_of_the_items_days_for_a_draft(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    unit, owner = ids["units"][0], ids["owners"][0]
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {"org": str(ids["org"])})

        def owners(status, frozen, items):
            return connection.scalar(text(
                "SELECT dunning_notice_owner_ids(:org,:unit,:status,CAST(:frozen AS jsonb),CAST(:items AS jsonb))::text[]"),
                {"org": ids["org"], "unit": unit, "status": status, "frozen": json.dumps(frozen), "items": json.dumps(items)})

        # The owner of unit 1 holds it from 2024-01-01 (the fixture): a draft concerns him, an unknown day concerns nobody.
        assert owners("draft", None, [ITEM]) == [str(owner)]
        assert owners("draft", None, [{**ITEM, "due_date": "2023-06-15"}]) is None
        assert owners("draft", None, [{**ITEM, "due_date": None, "period_year": None}]) is None
        assert owners("draft", None, []) is None
        other = str(uuid.uuid4())
        assert owners("issued", {"values": {"owner_profile_ids": [other, str(owner)]}}, [ITEM]) == sorted([other, str(owner)])
        assert owners("issued", {"values": {"owner_profile_ids": []}}, [ITEM]) is None
        # Another organization's id answers nothing.
        assert connection.scalar(text("SELECT dunning_notice_owner_ids(:org,:unit,'draft',NULL,CAST(:items AS jsonb))::text[]"),
                                 {"org": uuid.uuid4(), "unit": unit, "items": json.dumps([ITEM])}) is None


async def test_the_downgrade_refuses_while_a_notice_names_a_unit(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        insert_notice(connection, ids, unit=ids["units"][0])
        point = connection.begin_nested()
        try:
            with pytest.raises((RuntimeError, DBAPIError), match="Cannot downgrade below 0230 while a dunning notice names a unit"):
                rehearsal.migration.downgrade()
        finally:
            point.rollback()
        assert connection.scalar(text("SELECT count(*) FROM dunning_notice WHERE unit_id IS NOT NULL")) == 1


async def test_a_clean_downgrade_restores_every_body_policy_and_check_and_the_upgrade_returns_them(levy_db, levy_fixture):
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        migration = rehearsal.migration
        head = shape(connection)
        migration.downgrade()
        parent = shape(connection)
        # The 0229 state: no column, none of the new functions, the old check and the four-argument policies.
        assert "unit_id" not in parent["columns"] and not any(parent["functions"].values()) and not any(parent["copies"].values())
        old_check = counterparty_check(parent)
        assert "unit_id" not in old_check and "num_nonnulls" not in old_check
        assert "ck_dunning_notice_unit_owners" not in dict(parent["constraints"])
        policies = {row[0]: row for row in parent["policies"]}
        for name in ("dunning_contact_read", "dunning_contact_insert", "dunning_contact_update", "dunning_contact_delete"):
            written = (policies[name][3] or "") + (policies[name][4] or "")
            assert "dunning_contact_access(" in written and "dunning_notice_contact_access" not in written
        assert "unit_id" not in policies["dunning_bound_read"][3]
        # Every body that 0230 replaced is the text of 0229 again: the patched text is gone and the original is back once.
        for signature, before, after in migration.PATCHES:
            body = parent["bodies"][signature]
            assert after not in body and body.count(before) == 1, signature
        for before, after in migration.VALIDATION_PATCHES:
            body = parent["bodies"]["public.validate_dunning_context()"]
            assert after not in body and body.count(before) == 1
        assert "dunning_notice_owner_ids" not in parent["bodies"]["public.organization_retention_plan(uuid)"]
        assert migration.PLAN_EDGE not in parent["bodies"]["public.organization_retention_plan(uuid)"]
        migration.upgrade()
        assert shape(connection) == head
        migration.downgrade()
        assert shape(connection) == parent
