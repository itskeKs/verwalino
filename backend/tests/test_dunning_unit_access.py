"""Who may read, prepare, issue, cancel and export a notice of a unit (issue #1127, design amendment on source access).

A unit notice concerns every owner of its unit: the owners the issue froze, the owners of the unit on the due days of the items for a
draft. A user needs the owner rule of the source access (`dunning_contact_access`) for EVERY owner it concerns, never for one of them:
`PREPARATION` admits as before, `PAUSED` refuses every write, `ENFORCED` needs the person access of both Bernd and Carla Brandt.

The legacy owner notices of Bernd and of Carla stand next to the notice of their unit as the reference: in each mode and for each
user, an action on the unit notice is allowed exactly when the same action is allowed on both legacy notices.

| mode        | admin (Bernd, Carla) | clerk (Bernd) | readonly (Carla) | nobody |
|-------------|----------------------|---------------|------------------|--------|
| PREPARATION | all                  | all           | all              | all    |
| ENFORCED    | read, prepare, export| none          | none             | none   |
| PAUSED      | read, export         | none          | none             | none   |

A notice without a scope context is hidden from every user under `ENFORCED` and `PAUSED` by the source access of the property
(`dunning_source_access`), whatever the person rule says; the person rule is therefore asked directly for those modes.
"""
import contextlib
import json
import uuid

import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import get_tenant_session
from tests.conftest import MIGRATOR_SYNC_URL
from tests.test_ownership_change import create_owner, ownership_client, ownership_world as ownership_world
from tests.test_property_source_enforcement import change_mode, synthetic_enforcement

pytestmark = pytest.mark.asyncio

ITEM = {"payment_type": "HAUSGELD_VORSCHUSS", "period_year": 2026, "period_month": 1, "soll": "40.00", "ist": "0.00",
        "open_amount": "40.00", "due_date": "2026-01-02"}
ACTIONS = ("read", "update", "issue", "cancel", "create")


async def audience(api, person, grants):
    """One data domain of a person and a grant of `read`, `prepare` and `export` to each of the given users."""
    domain = await api.post("/api/person-data-domains", json={"person_id": person, "reason_code": "INITIAL_SETUP"},
                            headers={"Idempotency-Key": str(uuid.uuid4())})
    assert domain.status_code == 201, domain.text
    for user in grants:
        granted = await api.post(f"/api/person-data-domains/{domain.json()['id']}/grants", headers={"Idempotency-Key": str(uuid.uuid4())},
                                 json={"user_id": str(user), "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS"})
        assert granted.status_code == 201, granted.text


@contextlib.contextmanager
def cursor():
    """A cursor of the migrator that commits when the block ends."""
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cur:
        yield cur


async def world(w):
    """Bernd and Carla Brandt co-own the unit; the legacy notices of each and the notice of the unit, all drafts."""
    api = ownership_client(w)
    ids = {"nobody": uuid.uuid4()}
    with cursor() as cur:
        cur.execute('INSERT INTO "user"(id,organization_id,email,password_hash,display_name) VALUES (%s,%s,%s,\'synthetic-unused-password\',\'nobody\')',
                    (str(ids["nobody"]), str(w["org_a_id"]), f"{ids['nobody']}@unit-access.invalid"))
        cur.execute("INSERT INTO membership(organization_id,user_id,role) VALUES (%s,%s,'CLERK')", (str(w["org_a_id"]), str(ids["nobody"])))
    async with api as admin:
        for name in ("bernd", "carla"):
            person = await admin.post("/api/persons", json={"first_name": name.title(), "last_name": "Brandt"})
            assert person.status_code == 201, person.text
            owner = await admin.post("/api/owner-profiles", json={"person_id": person.json()["id"]})
            assert owner.status_code == 201, owner.text
            ids[name], ids[name + "_person"] = owner.json()["id"], person.json()["id"]
            await create_owner(admin, {**w, name: ids[name]}, name, valid_from="2025-01-01")
    for kind, owner in (("bernd", ids["bernd"]), ("carla", ids["carla"])):
        ids["legacy_" + kind] = await add_notice(w, owner=owner)
    ids["unit_notice"] = await add_notice(w, unit=w["unit"])
    return ids


async def grant_access(w, ids):
    """The administrator holds both persons, the clerk Bernd alone, the reader Carla alone, a fourth user neither.

    Created while the source access is enforced, as the audiences of the other tests of it are (a domain made before has no
    effect on the enforced reads)."""
    async with ownership_client(w) as admin:
        await audience(admin, ids["bernd_person"], [w["user_a_admin_id"], w["user_a_clerk_id"]])
        await audience(admin, ids["carla_person"], [w["user_a_admin_id"], w["user_a_readonly_id"]])


async def add_notice(w, *, owner=None, unit=None, status="draft", frozen=None, user=None):
    notice_id = uuid.uuid4()
    issued = status == "issued"
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user or w["user_a_admin_id"])})
        await db.execute(text(
            "INSERT INTO dunning_notice(id,organization_id,owner_profile_id,unit_id,level,issue_date,due_date,principal_amount,fee_amount,"
            "total_amount,included_items,status" + (",issued_at,issued_by,frozen_display_names" if issued else "") + ") "
            "VALUES (:id,:org,:owner,:unit,1,'2026-02-01','2026-02-15',40,0,40,CAST(:items AS jsonb),:status"
            + (",now(),:user,CAST(:frozen AS jsonb)" if issued else "") + ")"),
            {"id": notice_id, "org": w["org_a_id"], "owner": uuid.UUID(owner) if owner else None, "unit": uuid.UUID(unit) if unit else None,
             "items": json.dumps([ITEM]), "status": status, "user": user or w["user_a_admin_id"], "frozen": json.dumps(frozen)})
    return notice_id


async def outcomes(w, ids, user):
    """What `user` can do with each of the three notices: read, update, issue, cancel and create, as the database decides it."""
    frozen = {"schema_version": 1, "values": {"person_name": "x", "owner_profile_ids": sorted([ids["bernd"], ids["carla"]])}}
    found = {}
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user)})
        for name, notice in (("unit", ids["unit_notice"]), ("bernd", ids["legacy_bernd"]), ("carla", ids["legacy_carla"])):
            found[("read", name)] = bool(await db.scalar(text("SELECT count(*) FROM dunning_notice WHERE id=:id"), {"id": notice}))
            issue_values = {"frozen": json.dumps(frozen if name == "unit" else {"schema_version": 1, "values": {"person_name": "x"}})}
            for action, statement in (
                    ("update", "UPDATE dunning_notice SET note='changed' WHERE id=:id RETURNING id"),
                    ("issue", "UPDATE dunning_notice SET status='issued',issued_at=now(),issued_by=:user,"
                              "frozen_display_names=CAST(:frozen AS jsonb) WHERE id=:id RETURNING id"),
                    ("cancel", "DELETE FROM dunning_notice WHERE id=:id RETURNING id")):
                point = await db.begin_nested()
                try:
                    answer = await db.execute(text(statement), {"id": notice, "user": user, **issue_values})
                    found[(action, name)] = answer.first() is not None
                except DBAPIError:
                    found[(action, name)] = False
                finally:
                    await point.rollback()
            point = await db.begin_nested()
            try:
                answer = await db.execute(text(
                    "INSERT INTO dunning_notice(organization_id,owner_profile_id,unit_id,level,issue_date,due_date,principal_amount,"
                    "fee_amount,total_amount,included_items) VALUES (:org,:owner,:unit,1,'2026-02-01','2026-02-15',40,0,40,"
                    "CAST(:items AS jsonb)) RETURNING id"),
                    {"org": w["org_a_id"], "items": json.dumps([ITEM]), "owner": uuid.UUID(ids[name]) if name != "unit" else None,
                     "unit": uuid.UUID(w["unit"]) if name == "unit" else None})
                found[("create", name)] = answer.first() is not None
            except DBAPIError:
                found[("create", name)] = False
            finally:
                await point.rollback()
    return found


def expected(mode, has):
    """The rule of the amendment: every owner's access in `ENFORCED`, no write in `PAUSED`, everything in `PREPARATION`."""
    both = all(has)
    if mode == "PREPARATION":
        return {action: True for action in ACTIONS}
    return {action: both and (action == "read" or mode == "ENFORCED") for action in ACTIONS}


async def check(w, ids, mode):
    users = {"admin": (w["user_a_admin_id"], (True, True)), "clerk": (w["user_a_clerk_id"], (True, False)),
             "readonly": (w["user_a_readonly_id"], (False, True)), "nobody": (ids["nobody"], (False, False))}
    for who, (user, (bernd, carla)) in users.items():
        found = await outcomes(w, ids, user)
        for action in ACTIONS:
            # The unit notice follows the legacy notices of both owners: allowed exactly when each of them is allowed.
            assert found[(action, "unit")] == (found[(action, "bernd")] and found[(action, "carla")]), (mode, who, action, found)
            assert found[(action, "bernd")] == expected(mode, (bernd,))[action], (mode, who, action, "bernd", found)
            assert found[(action, "carla")] == expected(mode, (carla,))[action], (mode, who, action, "carla", found)
            assert found[(action, "unit")] == expected(mode, (bernd, carla))[action], (mode, who, action, "unit", found)


async def test_a_unit_notice_follows_the_access_to_every_owner_in_preparation(ownership_world):
    w = ownership_world
    ids = await world(w)
    await check(w, ids, "PREPARATION")


async def contact_rule(w, ids, user, capability):
    """The person rule for the unit notice and for the two owners alone, as `user` asks the database: (unit, Bernd, Carla)."""
    frozen = {"schema_version": 1, "values": {"person_name": "x", "owner_profile_ids": sorted([ids["bernd"], ids["carla"]])}}
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user)})
        draft = await db.scalar(text(
            "SELECT dunning_notice_contact_access(:org,NULL,NULL,:unit,'draft',NULL,CAST(:items AS jsonb),:capability)"),
            {"org": w["org_a_id"], "unit": uuid.UUID(w["unit"]), "items": json.dumps([ITEM]), "capability": capability})
        issued = await db.scalar(text(
            "SELECT dunning_notice_contact_access(:org,NULL,NULL,:unit,'issued',CAST(:frozen AS jsonb),CAST(:items AS jsonb),:capability)"),
            {"org": w["org_a_id"], "unit": uuid.UUID(w["unit"]), "frozen": json.dumps(frozen), "items": json.dumps([ITEM]),
             "capability": capability})
        owners = [await db.scalar(text("SELECT dunning_contact_access(:org,NULL,:owner,:capability)"),
                                  {"org": w["org_a_id"], "owner": uuid.UUID(ids[name]), "capability": capability})
                  for name in ("bernd", "carla")]
    assert draft == issued, (user, capability)  # a draft reads the owners of the items' days, an issued notice its frozen ids
    return draft, *owners


async def test_a_unit_notice_needs_the_access_to_both_owners_when_enforced_and_refuses_writes_when_paused(ownership_world):
    """Under `ENFORCED` and `PAUSED` the source access (`dunning_source_access`) reads a notice without a scope context as one of
    no accounting scope and refuses it; the person rule that the policies `dunning_contact_*` add is the one of
    `dunning_notice_contact_access`, which this test asks for each user, mode and capability, next to what the database lets the
    user do with the three rows."""
    w = ownership_world
    ids = await world(w)
    users = {"admin": (w["user_a_admin_id"], (True, True)), "clerk": (w["user_a_clerk_id"], (True, False)),
             "readonly": (w["user_a_readonly_id"], (False, True)), "nobody": (ids["nobody"], (False, False))}
    async with synthetic_enforcement(w):
        await grant_access(w, ids)
        for mode in ("ENFORCED", "PAUSED"):
            if mode == "PAUSED":
                await change_mode(w, "PAUSED")
            for who, (user, has) in users.items():
                found = await outcomes(w, ids, user)
                for action in ACTIONS:
                    # Whatever the source access leaves visible, the unit notice is allowed only where both legacy notices are.
                    assert found[(action, "unit")] <= (found[(action, "bernd")] and found[(action, "carla")]), (mode, who, action, found)
                    assert not (mode == "PAUSED" and action in ("update", "issue", "cancel", "create") and found[(action, "unit")]), (mode, who, action)
                for capability in ("read", "prepare", "export"):
                    unit, bernd, carla = await contact_rule(w, ids, user, capability)
                    # The rule of the amendment: the unit notice is allowed exactly when both owners are.
                    assert unit == (bernd and carla), (mode, who, capability)
                    allowed = capability != "prepare" or mode == "ENFORCED"
                    assert (bernd, carla) == (has[0] and allowed, has[1] and allowed), (mode, who, capability)


async def scoped_notices(w, ids):
    """The three notices once more, each with a scope context of one scope of the property; every user may read the scope.

    The scope grants differ from nothing between the users, so that only the person rule and the sources of the property can
    tell them apart. The contexts are written as the owner of the tables with the guards off: a context of a unit notice would
    otherwise have to name a plan line of the unit, which this test does not need."""
    notices = {"unit": await add_notice(w, unit=w["unit"]), "bernd": await add_notice(w, owner=ids["bernd"]),
               "carla": await add_notice(w, owner=ids["carla"])}
    scope = uuid.uuid4()
    with cursor() as cur:
        cur.execute("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) "
                    "VALUES (%s,%s,%s,'WEG','Unit notice scope','2025-01-01',true,'REVIEWED',%s)",
                    (str(scope), str(w["org_a_id"]), w["property"], str(w["user_a_admin_id"])))
        cur.execute("ALTER TABLE public.dunning_scope_context DISABLE TRIGGER USER")
        for notice in notices.values():
            cur.execute("INSERT INTO dunning_scope_context(organization_id,dunning_notice_id,scope_id,special_levy_ids,period_start,period_end,"
                        "created_by,reason) VALUES (%s,%s,%s,ARRAY[%s]::uuid[],'2026-01-01','2026-01-31',%s,'Fixture')",
                        (str(w["org_a_id"]), str(notice), str(scope), str(uuid.uuid4()), str(w["user_a_admin_id"])))
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the deferred foreign key checks may not stay pending over the ALTER TABLE
        cur.execute("ALTER TABLE public.dunning_scope_context ENABLE TRIGGER USER")
        for user in (w["user_a_admin_id"], w["user_a_clerk_id"], w["user_a_readonly_id"], ids["nobody"]):
            cur.execute("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) "
                        "VALUES (%s,%s,%s,ARRAY['read'],%s,'Fixture')", (str(w["org_a_id"]), str(scope), str(user), str(w["user_a_admin_id"])))
    return notices


async def property_audience(w, ids):
    """One audience of the property with all four users: the sources of the property cannot tell them apart either."""
    async with ownership_client(w) as admin:
        domain = await admin.post("/api/property-data-domains", headers={"Idempotency-Key": str(uuid.uuid4())},
                                  json={"property_id": w["property"], "label": "Unit notice audience", "reason": "Explicit test audience"})
        assert domain.status_code == 201, domain.text
        for user in (w["user_a_admin_id"], w["user_a_clerk_id"], w["user_a_readonly_id"], ids["nobody"]):
            granted = await admin.post(f"/api/property-data-domains/{domain.json()['id']}/grants", headers={"Idempotency-Key": str(uuid.uuid4())},
                                       json={"user_id": str(user), "capabilities": ["read", "prepare", "approve", "export"],
                                             "reason": "Explicit source capabilities"})
            assert granted.status_code == 201, granted.text


async def listed(org, user, notices):
    """The names among `notices` that a plain SELECT on `dunning_notice` returns for `user` as the runtime role, row policies on."""
    async with get_tenant_session(org) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user)})
        found = set((await db.scalars(text("SELECT id FROM dunning_notice"))).all())
    return {name for name, notice in notices.items() if notice in found}


async def test_a_unit_notice_is_listed_exactly_when_the_notices_of_both_owners_are_scoped_or_not(ownership_world):
    """The unit-2 notice of a scope and the one without a context, next to a legacy owner notice of Bernd and one of Carla in the
    same situation, each read as the four users in `ENFORCED` and `PAUSED`.

    Observed (and asserted) table, the same in both modes: the notices without a scope context are hidden from every user, legacy
    notices included, by `dunning_source_access` (a notice of no scope reads the sources of no scope); the notices of the scope are
    listed only for the user who holds both owners, because the sources of the property name both of them (ownership history) and
    the unit notice concerns both. A user of another organization sees none."""
    w = ownership_world
    ids = await world(w)
    unscoped = {"unit": ids["unit_notice"], "bernd": ids["legacy_bernd"], "carla": ids["legacy_carla"]}
    scoped = await scoped_notices(w, ids)
    await property_audience(w, ids)
    users = {"admin": (w["user_a_admin_id"], {"unit", "bernd", "carla"}), "clerk": (w["user_a_clerk_id"], set()),
             "readonly": (w["user_a_readonly_id"], set()), "nobody": (ids["nobody"], set())}
    observed, expected_table = {}, {}
    async with synthetic_enforcement(w):
        await grant_access(w, ids)
        for mode in ("ENFORCED", "PAUSED"):
            if mode == "PAUSED":
                await change_mode(w, "PAUSED")
            for who, (user, seen_in_scope) in users.items():
                for kind, notices in (("without a scope context", unscoped), ("in a scope", scoped)):
                    got = await listed(w["org_a_id"], user, notices)
                    observed[(mode, who, kind)] = sorted(got)
                    expected_table[(mode, who, kind)] = sorted(seen_in_scope if kind == "in a scope" else set())
                    # The rule of the amendment: the unit notice is listed exactly when both owners' notices are.
                    assert ("unit" in got) == ({"bernd", "carla"} <= got), (mode, who, kind, got)
            # Another organization sees none of the six, whatever its user may do there.
            both = {**{"unscoped " + name: notice for name, notice in unscoped.items()},
                    **{"scoped " + name: notice for name, notice in scoped.items()}}
            assert await listed(w["org_b_id"], w["user_b_admin_id"], both) == set(), mode
    # The whole table at once, so that a deviation shows every cell.
    assert observed == expected_table
    async with ownership_client({**w, "org_a_id": w["org_b_id"]}, "user_b_admin_id") as foreign:
        assert (await foreign.get(f"/api/dunning/{scoped['unit']}")).status_code == 404
        assert (await foreign.get(f"/api/dunning/{unscoped['unit']}")).status_code == 404
        assert not {row["id"] for row in (await foreign.get("/api/dunning")).json()} & {str(n) for n in (*scoped.values(), *unscoped.values())}


async def test_the_projection_of_the_access_coverage_follows_the_same_rule(ownership_world):
    """`access_coverage_actor_access` asks `dunning_notice_contact_access_at_mode` for a notice with a scope context. The function
    is not granted to the runtime role (like `dunning_contact_access_at_mode`), so the migrator asks it for each actor."""
    w = ownership_world
    ids = await world(w)
    async with synthetic_enforcement(w):
        await grant_access(w, ids)
        with cursor() as cur:
            cur.execute("SELECT set_config('app.current_org_id',%s,true)", (str(w["org_a_id"]),))
            for who, user in (("admin", w["user_a_admin_id"]), ("clerk", w["user_a_clerk_id"]), ("readonly", w["user_a_readonly_id"]),
                              ("nobody", ids["nobody"])):
                allowed = {}
                for name, key in (("unit", "unit_notice"), ("bernd", "legacy_bernd"), ("carla", "legacy_carla")):
                    cur.execute("SELECT dunning_notice_contact_access_at_mode(%s,(SELECT to_jsonb(n) FROM dunning_notice n WHERE n.id=%s),"
                                "'read',%s,'ENFORCED')", (str(w["org_a_id"]), str(ids[key]), str(user)))
                    allowed[name] = cur.fetchone()[0]
                assert allowed == {"unit": who == "admin", "bernd": who in ("admin", "clerk"), "carla": who in ("admin", "readonly")}, who


async def test_the_counterparty_of_a_notice_cannot_move_to_or_from_a_unit_and_an_issued_unit_cannot_change(ownership_world):
    w = ownership_world
    ids = await world(w)
    issued = await add_notice(w, unit=w["unit"], status="issued", frozen={"schema_version": 1, "values": {
        "person_name": "x", "owner_profile_ids": sorted([ids["bernd"], ids["carla"]])}})
    connection = psycopg2.connect(MIGRATOR_SYNC_URL)
    try:
        cur = connection.cursor()
        scope, other_unit = uuid.uuid4(), uuid.uuid4()
        # The notices below get a context: their counterparty is then fixed (`authorize_dunning_write`). Rolled back below.
        cur.execute("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) "
                    "VALUES (%s,%s,%s,'WEG','Counterparty scope','2025-01-01',true,'REVIEWED',%s)",
                    (str(scope), str(w["org_a_id"]), w["property"], str(w["user_a_admin_id"])))
        for notice in (ids["unit_notice"], ids["legacy_bernd"]):
            cur.execute("INSERT INTO dunning_scope_context(organization_id,dunning_notice_id,scope_id,special_levy_ids,period_start,period_end,"
                        "created_by,reason) VALUES (%s,%s,%s,ARRAY[%s]::uuid[],'2026-01-01','2026-01-31',%s,'Fixture')",
                        (str(w["org_a_id"]), str(notice), str(scope), str(uuid.uuid4()), str(w["user_a_admin_id"])))
        cur.execute("INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea) "
                    "VALUES (%s,%s,%s,'2','WOHNUNG',70,70,1)", (str(other_unit), str(w["org_a_id"]), w["property"]))
        for notice, change, message in (
                (ids["unit_notice"], f"unit_id=NULL,owner_profile_id='{ids['bernd']}'", "Dunning scope and counterparty are immutable"),
                (ids["legacy_bernd"], f"owner_profile_id=NULL,unit_id='{w['unit']}'", "Dunning scope and counterparty are immutable"),
                (ids["unit_notice"], f"unit_id='{other_unit}'", "Dunning scope and counterparty are immutable"),
                (issued, f"unit_id='{other_unit}'", "Cannot change unit_id on issued dunning_notice")):
            cur.execute("SAVEPOINT attempt")
            with pytest.raises(psycopg2.Error, match=message):
                cur.execute(f"UPDATE dunning_notice SET {change} WHERE id=%s", (str(notice),))
            cur.execute("ROLLBACK TO SAVEPOINT attempt")
    finally:
        connection.rollback()
        connection.close()


async def test_an_unscoped_notice_of_a_unit_is_created_where_nothing_is_classified_and_refused_where_a_scope_binds_the_property(ownership_world):
    w = ownership_world
    ids = await world(w)
    # `INSERT ... RETURNING` of an unscoped unit notice of an unclassified property: created and read back.
    found = await outcomes(w, ids, w["user_a_admin_id"])
    assert found[("create", "unit")] is True
    # The same notice for a unit of a property that an accounting scope binds is refused without a context.
    bound_unit, bound_property, scope = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with cursor() as cur:
        cur.execute("INSERT INTO property(id,organization_id,name,management_type) VALUES (%s,%s,'Bound WEG','WEG')",
                       (str(bound_property), str(w["org_a_id"])))
        cur.execute("INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea) "
                       "VALUES (%s,%s,%s,'B1','WOHNUNG',70,70,1000)", (str(bound_unit), str(w["org_a_id"]), str(bound_property)))
        cur.execute("INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) "
                       "VALUES (%s,%s,%s,'WEG','Bound scope','2025-01-01',true,'REVIEWED',%s)",
                       (str(scope), str(w["org_a_id"]), str(bound_property), str(w["user_a_admin_id"])))
        bank = uuid.uuid4()
        cur.execute("INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban) "
                       "VALUES (%s,%s,%s,'LAUFEND','Bound','DE02200505501015871393')", (str(bank), str(w["org_a_id"]), str(bound_property)))
        cur.execute("INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by) "
                       "VALUES (%s,%s,%s,%s,'REVIEWED','Bind',%s)",
                       (str(w["org_a_id"]), str(bound_property), str(scope), str(bank), str(w["user_a_admin_id"])))
    with pytest.raises(DBAPIError):
        await add_notice(w, unit=str(bound_unit))
    # A unit of another organization is no unit of this one: a foreign key refuses it, and its notice is invisible.
    with pytest.raises(DBAPIError):
        await add_notice(w, unit=str(uuid.uuid4()))


async def test_the_export_of_a_unit_notice_needs_the_export_access_of_both_owners(ownership_world):
    """The export gate of the organization export asks `dunning_notice_contact_access(..., 'export')` for the row: the user who may
    export both owners' persons may export the issued notice of their unit, the user who holds one of them may not."""
    w = ownership_world
    ids = await world(w)
    frozen = {"schema_version": 1, "values": {"person_name": "x", "owner_profile_ids": sorted([ids["bernd"], ids["carla"]])}}
    issued = await add_notice(w, unit=w["unit"], status="issued", frozen=frozen)
    async with synthetic_enforcement(w):
        await grant_access(w, ids)
        for who, user in (("admin", w["user_a_admin_id"]), ("clerk", w["user_a_clerk_id"]), ("readonly", w["user_a_readonly_id"]),
                          ("nobody", ids["nobody"])):
            async with get_tenant_session(w["org_a_id"]) as db:
                await db.execute(text("SELECT set_config('app.current_user_id',:user,true)"), {"user": str(user)})
                allowed = await db.scalar(text(
                    "SELECT dunning_notice_contact_access(:org,NULL,NULL,:unit,'issued',CAST(:frozen AS jsonb),CAST(:items AS jsonb),'export')"),
                    {"org": w["org_a_id"], "unit": uuid.UUID(w["unit"]), "frozen": json.dumps(frozen), "items": json.dumps([ITEM])})
            assert allowed is (who == "admin"), who
    assert issued
