"""Revision 0232: the SQL that decides a retention end takes the year and the day in German time (issue #1209, owner decision on #749).

The rehearsals run the revision's own `downgrade()` and `upgrade()` in a transaction of the guarded disposable database and roll it
back. What the functions then do with a stamp or a day is `test_retention_german_time.py`'s; here it is what the revision changes
and what it leaves as it is: the three function texts, their owner, `SECURITY DEFINER` flag, volatility, pinned settings and
grants, every row, the number of functions and triggers, and the retention catalog of 0147.
"""
from __future__ import annotations

import importlib
import json
import re
from datetime import date
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

MODULE = "migrations.versions.0232_retention_german_time"
SIGNATURES = ("public.retention_base_until(jsonb)", "public.organization_deletion_preview(uuid)",
              "public.apply_person_privacy(uuid,uuid,text)")
ROW_TABLES = ("payment", "invoice_document", "cost_entry", "settlement_run", "settlement_line", "organization_deletion", "person")
VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


class Rehearsal:
    """A connection of the migrator with the revision's operations, inside a transaction that is rolled back."""

    def __enter__(self):
        from tests.conftest import MIGRATOR_SYNC_URL

        self.engine = create_engine(MIGRATOR_SYNC_URL)
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        self.operations = Operations.context(MigrationContext.configure(self.connection))
        self.operations.__enter__()
        self.migration = importlib.import_module(MODULE)
        self.connection.execute(text("SET LOCAL row_security=off"))
        # Rehearse the original 0232 functions before the subsequent date changes.
        importlib.import_module("migrations.versions.0238_dunning_retention_anchor").downgrade()
        importlib.import_module("migrations.versions.0235_retention_resolution_date").downgrade()
        return self

    def __exit__(self, *exc):
        self.operations.__exit__(*exc)
        self.transaction.rollback()
        self.connection.close()
        self.engine.dispose()


def functions(connection):
    """Text and attributes of each replaced function, as the database holds them."""
    return {signature: tuple(connection.execute(text(
        "SELECT pg_get_functiondef(p.oid),p.prosecdef,p.provolatile,p.proconfig,p.proacl::text,p.proowner::regrole::text,"
        "p.prosrc FROM pg_proc p WHERE p.oid=CAST(:signature AS regprocedure)"), {"signature": signature}).one())
        for signature in SIGNATURES}


def attributes(state):
    return {signature: values[1:6] for signature, values in state.items()}


def base_until(connection, item):
    return connection.scalar(text("SELECT public.retention_base_until(CAST(:item AS jsonb))"), {"item": json.dumps(item)})


def fingerprint(connection):
    return {table: connection.scalar(text(
        f"SELECT md5(COALESCE(string_agg(to_jsonb(t)::text,',' ORDER BY to_jsonb(t)::text),'')) FROM public.{table} t"))
        for table in ROW_TABLES}


def shape(connection):
    """Counts that a revision of functions only leaves alone, and the retention catalog of 0147."""
    return (connection.scalar(text("SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace")),
            connection.scalar(text("SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal")),
            connection.scalar(text("SELECT count(*) FROM pg_policies WHERE schemaname='public'")),
            connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")),
            [tuple(row) for row in connection.execute(text(
                "SELECT entity,disposition FROM organization_retention_catalog() ORDER BY entity"))])


def test_the_revision_replaces_three_functions_and_the_downgrade_restores_their_texts():
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        head = functions(connection)
        for signature, values in head.items():
            assert "'Europe/Berlin'" in values[0], signature
            assert not re.search(r"current_date", values[0], re.IGNORECASE), signature
        migration.downgrade()
        parent = functions(connection)
        # The three texts are the ones that read the session day, and nothing else of them or of their settings changed.
        for signature, values in parent.items():
            assert re.search(r"CURRENT_DATE", values[0]), signature
            assert "Europe/Berlin" not in values[0], signature
        assert attributes(parent) == attributes(head)
        assert all(values[1] is True for values in head.values())  # SECURITY DEFINER, as before
        assert head["public.retention_base_until(jsonb)"][2] == "s"  # STABLE, as before
        assert {values[3] and tuple(values[3]) for values in head.values()} == {
            ("search_path=pg_catalog, pg_temp",), ("search_path=pg_catalog, pg_temp", "row_security=off")}
        # The restored text of `retention_base_until` is the text that 0160 wrote, byte for byte.
        written = re.search(r"CREATE FUNCTION public\.retention_base_until\(item jsonb\).*?AS \$\$(.*?)\$\$;",
                            (VERSIONS / "0160_shared_retention_deadlines.py").read_text(encoding="utf-8"), re.DOTALL).group(1)
        assert parent["public.retention_base_until(jsonb)"][6] == written
        # Round trip: the upgrade makes the texts of the head again, a second downgrade the texts of the parent again.
        migration.upgrade()
        assert functions(connection) == head
        migration.downgrade()
        assert functions(connection) == parent
        migration.upgrade()
        assert functions(connection) == head


def test_the_downgrade_gives_back_the_utc_year_and_the_upgrade_the_german_one():
    """By hand: 2026-12-31 23:30 UTC is 01.01.2027 00:30 in Berlin. Read in a UTC session the parent's function gives the old year
    and 2034-12-31, the revision's gives 2035-12-31."""
    item = {"created_at": "2026-12-31T23:30:00+00:00"}
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        connection.execute(text("SELECT set_config('TimeZone','UTC',true)"))
        assert base_until(connection, item) == date(2035, 12, 31)
        migration.downgrade()
        assert base_until(connection, item) == date(2034, 12, 31)
        migration.upgrade()
        assert base_until(connection, item) == date(2035, 12, 31)


def test_the_revision_rewrites_no_row_and_adds_no_object():
    """No stored retention date is rewritten (owner decision on #749), and no table, trigger, policy or function is added, so the
    retention catalog of 0147 is the one before."""
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        rows, objects = fingerprint(connection), shape(connection)
        migration.downgrade()
        assert fingerprint(connection) == rows
        assert shape(connection) == objects
        migration.upgrade()
        assert fingerprint(connection) == rows
        assert shape(connection) == objects


def test_the_upgrade_stops_when_a_function_is_not_the_text_it_expects():
    """A function that was changed since 0231 (here: `retention_base_until` reads another stamp column) is not patched blind."""
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        migration.downgrade()
        changed = connection.scalar(text("SELECT pg_get_functiondef('public.retention_base_until(jsonb)'::regprocedure)"))
        assert changed.count("'registered_at'") == 1
        connection.execute(text(changed.replace("'registered_at'", "'registered_on'")))
        with pytest.raises(AssertionError):
            migration.upgrade()
