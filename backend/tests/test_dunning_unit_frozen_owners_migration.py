"""Revision 0231: the database refuses an issued unit notice frozen to the wrong owners (issue #1210, follow-up of #1127).

The rehearsals run the revision's own `downgrade()` and `upgrade()` in a transaction of the guarded disposable database and roll it
back, as the tests of 0230 do. How the rule treats each kind of owner list is `test_dunning_unit_access.py`'s, as the runtime role;
here the migrator, with an organization setting, shows what the revision adds and removes and what it leaves alone.
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_dunning_unit_access import ITEM
from tests.test_dunning_unit_migration import Rehearsal, catalog
from tests.test_ownership_change import ownership_world as ownership_world

pytestmark = pytest.mark.asyncio

TRIGGER = "dunning_unit_frozen_owners"
FUNCTION = "public.trg_dunning_unit_frozen_owners()"


class Rehearsal0231(Rehearsal):
    module = "migrations.versions.0231_dunning_unit_frozen_owners"


def block(owners):
    """The block an issue freezes, naming `owners` as often as given."""
    return json.dumps({"schema_version": 1, "values": {"person_name": "x", "owner_profile_ids": [str(owner) for owner in owners]}})


def issue(connection, w, owners):
    """An issued notice of unit 1 frozen to `owners`, inserted as the migrator under the session's setting: a restored original."""
    notice = uuid.uuid4()
    connection.execute(text(
        "INSERT INTO dunning_notice(id,organization_id,unit_id,level,issue_date,due_date,principal_amount,fee_amount,total_amount,"
        "included_items,status,issued_at,issued_by,frozen_display_names) VALUES (:id,:org,:unit,1,'2026-02-01','2026-02-15',40,0,40,"
        "CAST(:items AS jsonb),'issued',now(),:actor,CAST(:frozen AS jsonb))"),
        {"id": notice, "org": w["org_a_id"], "unit": w["unit"], "items": json.dumps([ITEM]), "actor": w["user_a_admin_id"],
         "frozen": block(owners)})
    # The deferred context guard of the insert has nothing to check without a scope, and may not stay pending over DDL.
    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return notice


def draft(connection, w):
    """A draft of unit 1, the notice that the one UPDATE of the service issues."""
    notice = uuid.uuid4()
    connection.execute(text(
        "INSERT INTO dunning_notice(id,organization_id,unit_id,level,issue_date,due_date,principal_amount,fee_amount,total_amount,"
        "included_items,status) VALUES (:id,:org,:unit,1,'2026-02-01','2026-02-15',40,0,40,CAST(:items AS jsonb),'draft')"),
        {"id": notice, "org": w["org_a_id"], "unit": w["unit"], "items": json.dumps([ITEM])})
    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return notice


def become_issued(connection, w, notice, owners):
    """The issue: one UPDATE that sets status, who and when, and the frozen block."""
    connection.execute(text("UPDATE dunning_notice SET status='issued',issued_at=now(),issued_by=:actor,"
                            "frozen_display_names=CAST(:frozen AS jsonb) WHERE id=:id"),
                       {"id": notice, "actor": w["user_a_admin_id"], "frozen": block(owners)})
    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def refused(connection, attempt):
    """`attempt()` is refused with SQLSTATE 23514 and the constraint name of the rule, and leaves nothing behind."""
    point = connection.begin_nested()
    try:
        with pytest.raises(IntegrityError) as caught:
            attempt()
        assert caught.value.orig.pgcode == "23514"
        assert caught.value.orig.diag.constraint_name == TRIGGER
    finally:
        point.rollback()


def hold(connection, w):
    """Unit 1 is held by the seller from 1 January 2025 (the item of `ITEM` is due on 2 January 2026), and the session selects the
    organization of `w`, as the runtime does."""
    connection.execute(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) "
                            "VALUES (:org,:unit,:owner,'2025-01-01')"), {"org": w["org_a_id"], "unit": w["unit"], "owner": w["seller"]})
    connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {"org": str(w["org_a_id"])})
    connection.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(w["user_a_admin_id"])})


def revision_state(connection):
    """What the revision adds, as the database holds it: the function (text, definer flag, settings) and the trigger; None if absent."""
    function = connection.execute(text(
        "SELECT pg_get_functiondef(p.oid),p.prosecdef,p.proconfig FROM pg_proc p WHERE p.oid=to_regprocedure(:name)"),
        {"name": FUNCTION}).first()
    trigger = connection.scalar(text("SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                                     "WHERE tgrelid='public.dunning_notice'::regclass AND tgname=:name"), {"name": TRIGGER})
    return None if function is None and trigger is None else (tuple(function) if function else None, trigger)


async def test_the_revision_adds_one_invoker_trigger_for_the_moment_of_issue_and_the_downgrade_removes_it(ownership_world):
    w = ownership_world
    with Rehearsal0231() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        head = revision_state(connection)
        (_, definer, settings), trigger = head
        assert definer is False  # SECURITY INVOKER: it reads no table itself; `dunning_notice_owner_ids` reads the ownership rows
        assert any(setting.startswith("search_path=") for setting in settings)
        assert "AFTER INSERT OR UPDATE ON public.dunning_notice FOR EACH ROW" in trigger
        assert "WHEN (" in trigger and "new.unit_id IS NOT NULL" in trigger and "'issued'" in trigger
        assert " DELETE" not in trigger  # an event on INSERT and UPDATE only
        parent_catalog = catalog(connection)
        migration.downgrade()
        assert revision_state(connection) is None
        # Without the revision any list is accepted again.
        hold(connection, w)
        issue(connection, w, [w["buyer"]])
        migration.upgrade()
        assert revision_state(connection) == head
        # No table and no DELETE trigger came with it: the retention catalog of 0147 is the one before the revision.
        assert catalog(connection) == parent_catalog


async def test_the_rule_applies_with_an_organization_setting_and_not_without_one(ownership_world):
    w = ownership_world
    with Rehearsal0231() as rehearsal:
        connection = rehearsal.connection
        hold(connection, w)
        # The issue of a draft is judged against the owners of the unit: the seller alone holds it on 2 January 2026.
        for owners in ([w["buyer"]], [w["seller"], w["buyer"]], [w["seller"], w["seller"]], [uuid.uuid4()]):
            notice = draft(connection, w)
            refused(connection, lambda: become_issued(connection, w, notice, owners))
        become_issued(connection, w, draft(connection, w), [w["seller"]])
        # A row inserted already issued is a restored original: the buyer never held the unit, and it is accepted; it names each
        # owner once.
        issue(connection, w, [w["buyer"]])
        refused(connection, lambda: issue(connection, w, [w["seller"], w["seller"]]))
        # Without an organization setting the session is one of a role outside row security, as for `authorize_dunning_write`.
        connection.execute(text("SELECT set_config('app.current_org_id','',true)"))
        issue(connection, w, [w["seller"], w["seller"]])
        become_issued(connection, w, draft(connection, w), [w["buyer"]])


async def test_the_upgrade_leaves_an_issued_unit_notice_that_exists_as_it_is(ownership_world):
    """The owners of an old issue cannot be derived from today's ownership history, and an issued notice is immutable: the
    upgrade neither refuses nor changes a notice whose list is not the owners of the unit today; the rule starts with the next issue."""
    w = ownership_world
    with Rehearsal0231() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        migration.downgrade()
        hold(connection, w)
        existing = [issue(connection, w, owners) for owners in ([w["seller"]], [w["buyer"]], [w["seller"], w["buyer"]], [uuid.uuid4()])]
        rows = text("SELECT to_jsonb(n) FROM dunning_notice n WHERE id=ANY(:ids) ORDER BY id")
        before = connection.execute(rows, {"ids": existing}).all()
        assert len(before) == 4
        migration.upgrade()
        assert connection.execute(rows, {"ids": existing}).all() == before
        # From here on the rule holds.
        notice = draft(connection, w)
        refused(connection, lambda: become_issued(connection, w, notice, [w["buyer"]]))
        become_issued(connection, w, notice, [w["seller"]])
