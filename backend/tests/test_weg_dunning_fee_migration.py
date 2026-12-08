"""Revision 0229: the table of the reminder fees that the owners of a WEG property resolved (issue #1054).

The rehearsals run the revision's own `downgrade()` and `upgrade()` in a savepoint of the guarded disposable database and
roll it back, as the tests of 0228 do, so what earlier tests of the session committed is untouched.
"""
from __future__ import annotations

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.db import get_tenant_session
from tests.test_m7_dunning import (
    levy_db as levy_db, levy_fixture as levy_fixture, scope_seed as scope_seed, worker_tenant as worker_tenant)

MIGRATION = "migrations.versions.0229_weg_dunning_fee"
INSERT = ("INSERT INTO weg_dunning_fee(organization_id,property_id,level,amount,resolved_on) "
          "VALUES (:org,:property,:level,:amount,'2026-03-12')")


class Rehearsal:
    """A connection of the migrator with the revision's operations, inside a savepoint that is rolled back."""

    def __enter__(self):
        from tests.conftest import MIGRATOR_SYNC_URL

        self.engine = create_engine(MIGRATOR_SYNC_URL)
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        self.operations = Operations.context(MigrationContext.configure(self.connection))
        self.operations.__enter__()
        self.migration = importlib.import_module(MIGRATION)
        self.connection.execute(text("TRUNCATE public.weg_dunning_fee"))
        return self

    def __exit__(self, *exc):
        self.operations.__exit__(*exc)
        self.transaction.rollback()
        self.connection.close()
        self.engine.dispose()


def refused(connection, statement, params, match):
    point = connection.begin_nested()
    try:
        with pytest.raises(DBAPIError, match=match):
            connection.execute(text(statement), params)
    finally:
        point.rollback()


async def test_the_upgrade_creates_the_table_without_a_row_although_properties_exist(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        rehearsal.migration.downgrade()
        assert connection.scalar(text("SELECT to_regclass('public.weg_dunning_fee')")) is None
        rehearsal.migration.upgrade()
        assert connection.scalar(text("SELECT count(*) FROM property WHERE organization_id=:org"), {"org": ids["org"]}) >= 2
        assert connection.scalar(text("SELECT count(*) FROM weg_dunning_fee")) == 0


async def test_the_table_has_the_columns_keys_policies_and_privileges_of_an_organization_table(levy_db, levy_fixture):
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        columns = connection.execute(text(
            "SELECT column_name, data_type, is_nullable, numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='weg_dunning_fee' ORDER BY column_name")).all()
        assert columns == [
            ("amount", "numeric", "NO", 14, 2), ("id", "uuid", "NO", None, None), ("level", "smallint", "NO", 16, 0),
            ("organization_id", "uuid", "NO", None, None), ("property_id", "uuid", "NO", None, None),
            ("resolved_on", "date", "NO", None, None)]
        constraints = dict(connection.execute(text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='public.weg_dunning_fee'::regclass")).all())
        assert constraints["uq_weg_dunning_fee_property_level"] == "UNIQUE (organization_id, property_id, level)"
        assert constraints["fk_weg_dunning_fee_property"] == (
            "FOREIGN KEY (organization_id, property_id) REFERENCES property(organization_id, id) ON DELETE RESTRICT")
        flags = connection.execute(text(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid='public.weg_dunning_fee'::regclass")).one()
        assert tuple(flags) == (True, True)
        assert {row[0] for row in connection.execute(text(
            "SELECT polname FROM pg_policy WHERE polrelid='public.weg_dunning_fee'::regclass"))} == {
                "weg_dunning_fee_read", "weg_dunning_fee_admin"}
        # No policy depends on the function that revision 0061 drops on its downgrade (tests/test_property_master_access.py).
        assert connection.scalar(text(
            "SELECT count(*) FROM pg_policy p JOIN pg_depend d ON d.classid='pg_policy'::regclass AND d.objid=p.oid "
            "JOIN pg_proc f ON d.refclassid='pg_proc'::regclass AND f.oid=d.refobjid "
            "WHERE p.polrelid='public.weg_dunning_fee'::regclass AND f.proname='property_master_access'")) == 0
        privileges = {role: [p for p in ("SELECT", "INSERT", "UPDATE", "DELETE") if connection.scalar(
            text("SELECT has_table_privilege(:role, 'public.weg_dunning_fee', :privilege)"), {"role": role, "privilege": p})]
            for role in ("app_rw", "app_review")}
        # app_worker reaches the table only through its membership of app_rw, as on every table (infra/db/init.sql).
        assert privileges == {"app_rw": ["SELECT", "INSERT", "UPDATE", "DELETE"], "app_review": []}
        # Only the lifecycle guard every organization table carries: no DELETE trigger that flips the retention catalog.
        assert [row[0] for row in connection.execute(text(
            "SELECT tgname FROM pg_trigger WHERE tgrelid='public.weg_dunning_fee'::regclass AND NOT tgisinternal"))] == [
                "a_organization_lifecycle"]
        assert connection.scalar(text("SELECT disposition FROM organization_retention_catalog() "
                                      "WHERE entity='weg_dunning_fee'")) == "delete"


@pytest.mark.parametrize("params, match", [
    ({"level": 2, "amount": "-0.01"}, "ck_weg_dunning_fee_amount"),
    ({"level": 2, "amount": "NaN"}, "ck_weg_dunning_fee_amount"),
    ({"level": 0, "amount": "5.00"}, "ck_weg_dunning_fee_level"),
    ({"level": 4, "amount": "5.00"}, "ck_weg_dunning_fee_level"),
])
async def test_a_negative_amount_and_a_level_outside_one_to_three_cannot_be_stored(levy_db, levy_fixture, params, match):
    ids = levy_fixture
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        refused(rehearsal.connection, INSERT, {"org": ids["org"], "property": ids["property"], **params}, match)


async def test_one_row_per_property_and_level_and_a_property_of_another_organization_cannot_be_named(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    other_org = (await levy_db.execute(text("SELECT id FROM organization WHERE id<>:org ORDER BY id LIMIT 1"), ids)).scalar_one()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        row = {"org": ids["org"], "property": ids["property"], "level": 2, "amount": "5.00"}
        connection.execute(text(INSERT), row)
        refused(connection, INSERT, {**row, "amount": "6.00"}, "uq_weg_dunning_fee_property_level")
        # The same property under the key of another organization is no property of it.
        refused(connection, INSERT, {**row, "org": other_org}, "fk_weg_dunning_fee_property")
        # Another level of the same property is another row.
        connection.execute(text(INSERT), {**row, "level": 3})
        # A property that holds a fee cannot be deleted from under it.
        lone = {"org": ids["org"], "property": uuid.uuid4(), "level": 1, "amount": "0.00"}
        connection.execute(text("INSERT INTO property(id,organization_id,name,street,zip_code,city,management_type) "
                                "VALUES (:property,:org,'Lone','','','','WEG')"), lone)
        connection.execute(text(INSERT), lone)
        refused(connection, "DELETE FROM property WHERE id=:property", lone, "fk_weg_dunning_fee_property")


async def test_the_downgrade_refuses_while_a_fee_is_held_and_drops_the_table_otherwise(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.commit()
    with Rehearsal() as rehearsal:
        connection = rehearsal.connection
        connection.execute(text(INSERT), {"org": ids["org"], "property": ids["property"], "level": 1, "amount": "0.00"})
        point = connection.begin_nested()
        try:
            with pytest.raises(DBAPIError, match="Downgrade would discard held reminder fees of WEG properties"):
                rehearsal.migration.downgrade()
        finally:
            point.rollback()
        assert connection.scalar(text("SELECT count(*) FROM weg_dunning_fee")) == 1
        connection.execute(text("TRUNCATE public.weg_dunning_fee"))
        rehearsal.migration.downgrade()
        assert connection.scalar(text("SELECT to_regclass('public.weg_dunning_fee')")) is None


async def tenant_count(org, user, statement="SELECT count(*) FROM weg_dunning_fee", params=None):
    async with get_tenant_session(org) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user)})
        return (await db.execute(text(statement), params or {})).scalar_one()


async def test_row_security_shows_a_fee_to_its_organization_only_and_lets_only_the_administrator_write(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.execute(text(INSERT), {"org": ids["org"], "property": ids["property"], "level": 2, "amount": "5.00"})
    await levy_db.commit()
    other_org, other_admin = (await levy_db.execute(text(
        "SELECT organization_id, user_id FROM membership WHERE organization_id<>:org AND role='OWNER_ADMIN' "
        "ORDER BY user_id LIMIT 1"), ids)).one()
    mine = ("SELECT count(*) FROM weg_dunning_fee WHERE property_id=:property", {"property": ids["property"]})
    assert await tenant_count(ids["org"], ids["actor"], *mine) == 1
    # A clerk reads the fee, the administrator of another organization finds none (rows of its own do not matter).
    assert await tenant_count(ids["org"], ids["clerk"], *mine) == 1
    assert await tenant_count(other_org, other_admin, *mine) == 0
    write = INSERT.replace(":level", "3")
    for org, user, who in ((ids["org"], ids["clerk"], "a clerk"), (other_org, other_admin, "another organization")):
        with pytest.raises(DBAPIError, match="row-level security|violates"):
            await tenant_count(org, user, write + " RETURNING 1", {
                "org": ids["org"], "property": ids["property"], "amount": "5.00"})
    assert await tenant_count(ids["org"], ids["actor"], write + " RETURNING 1", {
        "org": ids["org"], "property": ids["property"], "amount": "5.00"}) == 1
    await levy_db.execute(text("DELETE FROM weg_dunning_fee WHERE property_id=:property"), ids)
    await levy_db.commit()
