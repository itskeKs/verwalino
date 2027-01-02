"""The retention plan of a large organization ends well inside the timeout and plans what it planned before (issue #296).

`organization_retention_plan(org)` (0147) retains the ancestors of every retained row in a fixed-point loop over the foreign keys.
Up to revision 0232 it found the retained entry of a child row by JSON containment, `to_jsonb(c) @> w.identity`: no index answers
that, so every child row was compared with every retained entry of its table, and the time grew with the square of the retained
rows. Revision 0233 joins on equality with the object of the child's primary key, which the work table's primary key
`(entity, identity)` answers. The erasure preview `organization_deletion_preview(org)` reads the same plan.

The corpus is synthetic and written in SQL by the migrator: a WEG property whose owners each get, per year, a line per cost
category in a finalized Jahresabrechnung (made on 15.03. of the next year), an advance in a finalized Wirtschaftsplan (made on
20.11. of the year before) and twelve booked Hausgeld payments; confirmed costs paid from the bank; and a rented property with
tenants, leases, booked rents and finalized Betriebskostenabrechnungen. The large organization has 17 units, 15 cost categories
and the years 2021 to 2024: 1020 WEG lines plus 4 Betriebskosten lines, 840 booked payments.

Hand figures: a record is kept to the end of the eighth year after the year of its relevant date (period end, value date,
invoice date or, without one, the day it was made; ADR-0012). A Jahresabrechnung line of 2024 was made on 15.03.2025 and is kept
to 31.12.2033; a Hausgeld payment of 2024, a cost of 2024 and the Wirtschaftsplan of 2024 to 31.12.2032; a statement is kept as
long as its latest line (31.12.2033), and so are the owner its lines are addressed to and the ownership rows its legacy rendering
reads (31.12.2032 up to revision 0245, #1293).
"""
from __future__ import annotations

import hashlib
import importlib
import re
import uuid
from contextlib import contextmanager
from datetime import date

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.core.db import get_tenant_session
from tests.conftest import MIGRATOR_SYNC_URL
# The world of the erasure tests: two organizations with an administrator each.
from tests.test_organization_deletion import isolate_erasure_decisions as isolate_erasure_decisions, rent_world as rent_world  # noqa: F401
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as base_rent_world  # noqa: F401

MODULE = "migrations.versions.0233_retention_plan_equality_join"
YEARS = (2021, 2022, 2023, 2024)
CATEGORIES = 15
LARGE, SMALL = 17, 2  # units: 17 x 15 categories x 4 years = 1020 WEG lines; 2 units give 120
# Measured on the shared test database (#296): with the containment join one statement of the loop (the lines of 1024 retained
# settlement lines to their statement) took 11.7 s, and the whole plan of 6 units already 89 s; with the equality join the whole
# plan of 17 units takes about 4 s. The bound leaves a loaded runner room and is far below what the old join needs.
TIMEOUT = "30s"
PARENT = "pg_temp.organization_retention_plan_0232"
PLAN = "SELECT entity, identity, retention_until, legal_basis FROM {function}(CAST(:org AS uuid)) ORDER BY entity, identity::text"


def corpus(org, *, units, years=YEARS, categories=CATEGORIES, tenants=2, actor=None):
    """The statements that give organization `org` its synthetic history; ids are derived from `org`, so a test can name them."""
    years, last = list(years), max(years)
    p = {"org": str(org), "units": units, "years": years, "categories": categories, "tenants": tenants, "last": last,
         "actor": str(actor) if actor else None}
    key = "md5(CAST(:org AS text)||{})::uuid".format
    weg, rental, bank, rent_bank = key("'/weg'"), key("'/rental'"), key("'/bank'"), key("'/rent-bank'")
    unit, owner, owner_person_id = key("'/unit/'||n"), key("'/owner/'||n"), key("'/owner-person/'||n")
    run, plan_id = key("'/run/'||y"), key("'/plan/'||y")
    categories_sql = """(SELECT id, code, label, CAST(row_number() OVER (ORDER BY code) AS smallint) rank FROM cost_category
        WHERE plan_version=1 ORDER BY code LIMIT :categories) c"""
    statements = [
        f"""INSERT INTO property(id,organization_id,name,management_type) VALUES
            ({weg},CAST(:org AS uuid),'Plan cost WEG','WEG'),({rental},CAST(:org AS uuid),'Plan cost rental','MIET')""",
        f"""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            SELECT {unit},CAST(:org AS uuid),{weg},'W'||n,'WOHNUNG',80,80,100 FROM generate_series(1,:units) n""",
        f"""INSERT INTO person(id,organization_id,first_name,last_name)
            SELECT {owner_person_id},CAST(:org AS uuid),'Owner','Plan cost '||n FROM generate_series(1,:units) n""",
        f"""INSERT INTO owner_profile(id,organization_id,person_id)
            SELECT {owner},CAST(:org AS uuid),{owner_person_id} FROM generate_series(1,:units) n""",
        f"""INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from)
            SELECT CAST(:org AS uuid),{unit},{owner},'2020-01-01' FROM generate_series(1,:units) n""",
        f"""INSERT INTO bank_account(id,organization_id,property_id,account_type) VALUES
            ({bank},CAST(:org AS uuid),{weg},'LAUFEND'),({rent_bank},CAST(:org AS uuid),{rental},'LAUFEND')""",
        # One finalized Jahresabrechnung per year, made on 15.03. of the next year, with a cost line per unit and category.
        f"""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,engine_version,
              advance_payments_source,finalized_at,created_at)
            SELECT {run},CAST(:org AS uuid),{weg},'WEG_JAHRESABRECHNUNG',make_date(y,1,1),make_date(y,12,31),'finalized',
              'm4.0.0','MANUAL',make_timestamptz(y+1,3,15,12,0,0,'Europe/Berlin'),make_timestamptz(y+1,3,15,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y""",
        f"""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,cost_category_id,cost_category_code,label,
              amount,sort_order,addressee_owner_profile_id,created_at)
            SELECT CAST(:org AS uuid),{run},'COST',c.id,c.code,c.label,100,c.rank,{owner},
              make_timestamptz(y+1,3,15,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN generate_series(1,:units) n CROSS JOIN {categories_sql}""",
        # One finalized Wirtschaftsplan per year, made on 20.11. of the year before, with an advance per owner and a cost per
        # category.
        f"""INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,status,engine_version,
              created_at)
            SELECT {plan_id},CAST(:org AS uuid),{weg},y,make_date(y,1,1),make_date(y,12,31),'finalized','m4.0.0',
              make_timestamptz(y-1,11,20,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y""",
        f"""INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,owner_profile_id,unit_id,label,planned_amount,
              monthly_amount,sort_order,created_at)
            SELECT CAST(:org AS uuid),{plan_id},'OWNER_ADVANCE',{owner},{unit},'Hausgeld W'||n,3000,250,n,
              make_timestamptz(y-1,11,20,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN generate_series(1,:units) n""",
        f"""INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,cost_category_id,cost_category_code,label,
              planned_amount,sort_order,created_at)
            SELECT CAST(:org AS uuid),{plan_id},'PLANNED_COST',c.id,c.code,c.label,1200,c.rank,
              make_timestamptz(y-1,11,20,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN {categories_sql}""",
        # A booked Hausgeld payment per unit and month.
        f"""INSERT INTO payment(organization_id,bank_account_id,property_id,direction,amount,value_date,payment_type,
              owner_profile_id,unit_id,period_year,period_month,status,created_at)
            SELECT CAST(:org AS uuid),{bank},{weg},'IN',250,make_date(y,m,3),'HAUSGELD_VORSCHUSS',{owner},{unit},y,m,'booked',
              make_timestamptz(y,m,3,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN generate_series(1,12) m CROSS JOIN generate_series(1,:units) n""",
        # A confirmed cost per year and category, paid from the WEG account.
        f"""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,cost_category_plan_version,invoice_date,
              service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source,created_at)
            SELECT {key("'/cost/'||y||'/'||c.code")},CAST(:org AS uuid),{weg},c.id,1,make_date(y,6,30),make_date(y,1,1),
              make_date(y,12,31),1200,'UMLAGEFAEHIG','confirmed','MANUAL',make_timestamptz(y,7,1,12,0,0,'Europe/Berlin')
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN {categories_sql}""",
        f"""INSERT INTO bank_transaction(organization_id,bank_account_id,booking_date,value_date,amount,import_hash,status,
              cost_entry_id)
            SELECT CAST(:org AS uuid),{bank},make_date(y,7,15),make_date(y,7,15),-1200,md5(CAST(:org AS text)||y||c.code),
              'ZUGEORDNET',{key("'/cost/'||y||'/'||c.code")}
            FROM unnest(CAST(:years AS integer[])) y CROSS JOIN {categories_sql}""",
        # The rented property: a tenant per unit, a lease from 2021, a booked rent per month of the last year and a finalized
        # Betriebskostenabrechnung of the last year, made on 30.04. of the year after.
        f"""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            SELECT {key("'/rent-unit/'||n")},CAST(:org AS uuid),{rental},'M'||n,'WOHNUNG',60,60,100
            FROM generate_series(1,:tenants) n""",
        f"""INSERT INTO person(id,organization_id,first_name,last_name)
            SELECT {key("'/tenant-person/'||n")},CAST(:org AS uuid),'Tenant','Plan cost '||n FROM generate_series(1,:tenants) n""",
        f"""INSERT INTO tenant_profile(id,organization_id,person_id)
            SELECT {key("'/tenant/'||n")},CAST(:org AS uuid),{key("'/tenant-person/'||n")} FROM generate_series(1,:tenants) n""",
        f"""INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,base_rent,advance_payment)
            SELECT {key("'/lease/'||n")},CAST(:org AS uuid),{key("'/rent-unit/'||n")},{key("'/tenant/'||n")},'2021-01-01',700,150
            FROM generate_series(1,:tenants) n""",
        f"""INSERT INTO payment(organization_id,bank_account_id,property_id,direction,amount,value_date,payment_type,
              tenant_profile_id,lease_agreement_id,unit_id,period_year,period_month,status,created_at)
            SELECT CAST(:org AS uuid),{rent_bank},{rental},'IN',700,make_date(:last,m,3),'KALTMIETE',{key("'/tenant/'||n")},
              {key("'/lease/'||n")},{key("'/rent-unit/'||n")},:last,m,'booked',make_timestamptz(:last,m,3,12,0,0,'Europe/Berlin')
            FROM generate_series(1,12) m CROSS JOIN generate_series(1,:tenants) n""",
        f"""INSERT INTO settlement_run(id,organization_id,property_id,lease_agreement_id,tenant_profile_id,unit_id,run_type,
              period_start,period_end,advance_payments_total,advance_payments_source,total_cost,balance,status,engine_version,
              finalized_at,created_at)
            SELECT {key("'/bk/'||n")},CAST(:org AS uuid),{rental},{key("'/lease/'||n")},{key("'/tenant/'||n")},
              {key("'/rent-unit/'||n")},'BK_MIETER',make_date(:last,1,1),make_date(:last,12,31),1800,'MANUAL',1900,100,
              'finalized','m3.1.0',make_timestamptz(:last+1,4,30,12,0,0,'Europe/Berlin'),
              make_timestamptz(:last+1,4,30,12,0,0,'Europe/Berlin')
            FROM generate_series(1,:tenants) n""",
        f"""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,sort_order,created_at)
            SELECT CAST(:org AS uuid),{key("'/bk/'||n")},kind,label,amount,ord,make_timestamptz(:last+1,4,30,12,0,0,'Europe/Berlin')
            FROM generate_series(1,:tenants) n CROSS JOIN (VALUES (0,'ADVANCE_PAYMENT','Geleistete Vorauszahlungen',1800),
              (1,'BALANCE','Nachzahlung',100)) v(ord,kind,label,amount)""",
    ]
    if actor:
        # Receipts keyed by organization, actor and request: retained rows whose primary key has three columns.
        statements += [
            f"""INSERT INTO property_creation_receipt(organization_id,actor_user_id,request_key,request_digest,property_id)
                VALUES (CAST(:org AS uuid),CAST(:actor AS uuid),{key("'/receipt'")},repeat('a',64),{weg})""",
            f"""INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)
                VALUES (CAST(:org AS uuid),CAST(:actor AS uuid),{key("'/import'")},repeat('b',64),'{{}}')""",
        ]
    return [(statement, p) for statement in statements]


def owner_person(org, n):
    """The person of the owner of unit `n` of the corpus of `org`."""
    return uuid.UUID(hashlib.md5(f"{org}/owner-person/{n}".encode()).hexdigest())


@contextmanager
def migrator():
    """A transaction of the migrator; it is rolled back."""
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL row_security=off"))
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def organization(connection, *, units, years=YEARS, tenants=2):
    """A new organization with an administrator and its corpus, in the migrator's transaction."""
    org, actor = uuid.uuid4(), uuid.uuid4()
    connection.execute(text("INSERT INTO organization(id,name) VALUES (:id,'Plan cost synthetic')"), {"id": org})
    connection.execute(text('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name)
        VALUES (:id,:org,:email,'unused-synthetic-password','Plan cost')'''), {"id": actor, "org": org, "email": f"{actor}@plan-cost.invalid"})
    connection.execute(text("INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:id,'OWNER_ADMIN')"),
                       {"id": actor, "org": org})
    for statement, params in corpus(org, units=units, years=years, tenants=tenants, actor=actor):
        connection.execute(text(statement), params)
    return org


def definition(connection):
    return connection.scalar(text("SELECT pg_get_functiondef('public.organization_retention_plan(uuid)'::regprocedure)"))


def renamed(function_text, name):
    """The text of the plan function as a function `name` of its own."""
    header = "CREATE OR REPLACE FUNCTION public.organization_retention_plan(org uuid)"
    assert function_text.count(header) == 1
    return function_text.replace(header, f"CREATE FUNCTION {name}(org uuid)")


def plan(connection, org, function="public.organization_retention_plan"):
    return [tuple(row) for row in connection.execute(text(PLAN.format(function=function)), {"org": str(org)})]


def primary_keys(connection):
    """The sorted primary-key columns of every table of the public schema."""
    return dict(connection.execute(text("""SELECT c.relname::text, array_agg(a.attname::text ORDER BY a.attname)
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL unnest(k.conkey) u(num) JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=u.num
        WHERE k.contype='p' AND n.nspname='public' GROUP BY c.relname""")).all())


def plan_facts(rows):
    """Per entity: how many rows the plan retains and until when the latest of them is kept."""
    facts = {}
    for entity, _identity, until, _basis in rows:
        count, latest = facts.get(entity, (0, until))
        facts[entity] = (count + 1, max(latest, until))
    return facts


# ---------------------------------------------------------------------------
# The user check: a large organization against the smaller equivalent case
# ---------------------------------------------------------------------------
async def test_the_plan_and_the_preview_of_a_large_organization_end_inside_the_timeout_with_the_deadlines_of_a_small_one(
        rent_world, rent_db):  # noqa: F811
    w = rent_world
    for org, actor, units in ((w["org"], w["admin"], LARGE), (w["foreign_org"], w["foreign_admin"], SMALL)):
        for statement, params in corpus(org, units=units, actor=actor):
            await rent_db.execute(text(statement), params)
    await rent_db.commit()
    plans = {}
    for org in ("org", "foreign_org"):
        await rent_db.execute(text(f"SET LOCAL statement_timeout='{TIMEOUT}'"))
        plans[org] = [tuple(row) for row in (await rent_db.execute(
            text(PLAN.format(function="public.organization_retention_plan")), {"org": str(w[org])})).all()]
        await rent_db.rollback()
    large, small = plan_facts(plans["org"]), plan_facts(plans["foreign_org"])
    expected = {  # entity: (rows of 17 units, rows of 2 units, latest end)
        "settlement_line": (17 * 15 * 4 + 2 * 2, 2 * 15 * 4 + 2 * 2, date(2033, 12, 31)),
        "settlement_run": (4 + 2, 4 + 2, date(2033, 12, 31)),
        "economic_plan_line": ((17 + 15) * 4, (2 + 15) * 4, date(2032, 12, 31)),
        "economic_plan": (4, 4, date(2032, 12, 31)),
        "payment": (17 * 12 * 4 + 2 * 12, 2 * 12 * 4 + 2 * 12, date(2032, 12, 31)),
        "cost_entry": (15 * 4, 15 * 4, date(2032, 12, 31)),
        "bank_transaction": (15 * 4, 15 * 4, date(2032, 12, 31)),
        "owner_profile": (17, 2, date(2033, 12, 31)),
        "ownership_history": (17, 2, date(2033, 12, 31)),
    }
    assert {entity: large[entity] for entity in expected} == {
        entity: (rows, until) for entity, (rows, _, until) in expected.items()}
    assert {entity: small[entity] for entity in expected} == {
        entity: (rows, until) for entity, (_, rows, until) in expected.items()}
    # The same entities and the same latest end of each, only more rows; and no row of one organization in the other's plan.
    assert {entity: until for entity, (_, until) in large.items()} == {entity: until for entity, (_, until) in small.items()}
    assert not {(e, str(i)) for e, i, _, _ in plans["org"]} & {(e, str(i)) for e, i, _, _ in plans["foreign_org"]}
    # Owner 1 is bound in both organizations by exactly the same records and ends.
    persons = {org: {i["id"]: until for e, i, until, _ in plans[org] if e == "person"} for org in plans}
    assert persons["org"][str(owner_person(w["org"], 1))] == date(2033, 12, 31)
    assert persons["foreign_org"][str(owner_person(w["foreign_org"], 1))] == date(2033, 12, 31)
    # The erasure preview of the administrator reads the same plan, inside the same bound.
    previews = {}
    for org, admin in (("org", "admin"), ("foreign_org", "foreign_admin")):
        async with get_tenant_session(w[org]) as db:
            await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w[admin])})
            await db.execute(text(f"SET LOCAL statement_timeout='{TIMEOUT}'"))
            # The administrator's deletion request answers with the preview (0237 left app_rw no direct call); undone.
            request = await db.begin_nested()
            previews[org] = await db.scalar(text("SELECT organization_request_deletion(:org)"), {"org": w[org]})
            await request.rollback()
    for org, facts in (("org", large), ("foreign_org", small)):
        retained = previews[org]["retained"]
        assert {entity: (item["count"], date.fromisoformat(item["until"])) for entity, item in retained.items()} == facts
    # The privacy status of owner 1: the same decision, the same governing end and the same bindings in both organizations.
    statuses = {}
    for org, foreign in (("org", False), ("foreign_org", True)):
        async with api_client(w, foreign=foreign) as api:
            response = await api.get(f"/api/dsgvo/persons/{owner_person(w[org], 1)}/status")
        assert response.status_code == 200, response.text
        statuses[org] = response.json()
    for status in statuses.values():
        assert status["governing_retention_until"] == "2033-12-31"
        assert status["is_bound"] is True
    assert [{key: status[key] for key in ("decision", "is_bound", "purgeable_now", "governing_retention_until",
                                          "has_active_relationship", "erasable")} for status in statuses.values()] == [
        {key: statuses["org"][key] for key in ("decision", "is_bound", "purgeable_now", "governing_retention_until",
                                              "has_active_relationship", "erasable")}] * 2
    bindings = {org: sorted((b["kind"], b["entity_type"], b["retention_until"]) for b in status["bindings"])
                for org, status in statuses.items()}
    assert bindings["org"] == bindings["foreign_org"]
    assert ("FINALIZED_OWNERSHIP", "settlement_run", "2033-12-31") in bindings["org"]


# ---------------------------------------------------------------------------
# Equivalence: the equality join plans exactly what the containment join planned
# ---------------------------------------------------------------------------
def test_the_equality_join_plans_exactly_what_the_containment_join_planned():
    """The head's function with the containment join of 0232 put back by the revision's own reverse patch (the edges of 0246 stay in
    it, so both plan the same rows) is created under a temporary name in a transaction that is rolled back; both plan the same
    organizations, and every row (entity, identity, end, legal basis) is the same. Two shapes: two owners over two years, and
    three owners and one tenant over one year."""
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        connection.execute(text(renamed(migration.patched(definition(connection), reverse=True), PARENT)))
        for units, years, tenants in ((SMALL, (2023, 2024), 2), (3, (2024,), 1)):
            org = organization(connection, units=units, years=years, tenants=tenants)
            new, old = plan(connection, org), plan(connection, org, PARENT)
            assert new == old
            # Every edge of the plan is in the comparison: the voucher roots, the bank, ownership and FK-closure edges, the
            # personal roots and the receipts whose primary key has three columns.
            assert {"settlement_line", "settlement_run", "payment", "economic_plan_line", "cost_entry", "bank_transaction",
                    "ownership_history", "owner_profile", "tenant_profile", "lease_agreement", "person", "unit", "property",
                    "bank_account", "user", "property_creation_receipt", "master_import_batch"} <= {row[0] for row in new}
            assert len({row[3] for row in new}) >= 3  # legal bases of roots, of the bank edge and of dependencies


def test_every_identity_is_the_primary_key_of_its_table_so_equality_is_containment():
    """Why the two joins agree, as a guard for later schema changes: an identity of a table is always the object of its primary
    key, and no primary-key column holds an array, a composite, a range or JSON, for which containment is not equality."""
    with migrator() as connection:
        containers = connection.execute(text("""SELECT c.relname, a.attname FROM pg_constraint k
            JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            CROSS JOIN LATERAL unnest(k.conkey) u(num) JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=u.num
            JOIN pg_type t ON t.oid=a.atttypid
            WHERE k.contype='p' AND n.nspname='public' AND (t.typcategory IN ('A','C','R') OR t.typname IN ('json','jsonb'))""")).all()
        assert containers == []
        # Every child table the loop joins has a primary key, and is a plain table.
        keyless = connection.execute(text("""SELECT DISTINCT child.relname FROM pg_constraint f
            JOIN pg_class child ON child.oid=f.conrelid JOIN pg_class parent ON parent.oid=f.confrelid
            JOIN pg_namespace ns ON ns.oid=child.relnamespace
            WHERE f.contype='f' AND ns.nspname='public' AND parent.relname<>'organization'
              AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=parent.oid AND a.attname='organization_id')
              AND (child.relkind<>'r' OR NOT EXISTS(SELECT 1 FROM pg_constraint p WHERE p.conrelid=child.oid AND p.contype='p'))""")).all()
        assert keyless == []
        org = organization(connection, units=SMALL)
        keys = primary_keys(connection)
        rows = plan(connection, org)
        assert rows
        assert {(entity, tuple(sorted(identity))) for entity, identity, _, _ in rows} == {
            (entity, tuple(keys[entity])) for entity, _, _, _ in rows}
        assert {entity for entity, *_ in rows if len(keys[entity]) == 3} == {"property_creation_receipt", "master_import_batch"}


# ---------------------------------------------------------------------------
# The addressees of the asset reports are read once, not in every pass of the loop (#1293)
# ---------------------------------------------------------------------------
def test_the_addressees_of_the_asset_reports_are_read_once_not_in_every_pass_of_the_loop():
    """`report_retention_recipients(to_jsonb(t))` serializes the whole row of a statement, snapshot included, so the plan calls it
    once per statement kept before the loop, into a table that the loop reads, however many passes the loop takes. The call is
    counted by a stand-in that records each call and answers as the function does, the passes by a mark at the head of each pass.
    Two Jahresabrechnungen (2023, 2024) and a Betriebskostenabrechnung are three statements; the loop needs a pass that raises the
    statements by their lines, a pass in which the ownership rows read the raised statements and a pass that changes nothing."""
    with migrator() as connection:
        org = organization(connection, units=SMALL, years=(2023, 2024), tenants=1)
        head = definition(connection)
        call, mark = "public.report_retention_recipients(", "        changes:=0;\n"
        assert head.count(call) == 1 and head.count(mark) == 1
        connection.execute(text("CREATE TEMP TABLE report_recipient_calls(n integer)"))
        connection.execute(text("CREATE TEMP TABLE plan_passes(n integer)"))
        connection.execute(text("""CREATE FUNCTION pg_temp.counted_report_recipients(item jsonb)
            RETURNS TABLE(owner_profile_id uuid,unit_id uuid) LANGUAGE plpgsql AS $$
            #variable_conflict use_column
            BEGIN INSERT INTO pg_temp.report_recipient_calls VALUES (1);
              RETURN QUERY SELECT a.owner_profile_id,a.unit_id FROM public.report_retention_recipients(item) a; END $$"""))
        counted = head.replace(call, "pg_temp.counted_report_recipients(", 1).replace(
            mark, mark.replace("changes:=0;", "changes:=0; INSERT INTO pg_temp.plan_passes VALUES (1);"), 1)
        connection.execute(text(renamed(counted, "pg_temp.organization_retention_plan_counted")))
        rows = plan(connection, org, "pg_temp.organization_retention_plan_counted")
        assert rows == plan(connection, org)
        statements = sum(1 for row in rows if row[0] == "settlement_run")
        assert statements == 2 + 1
        assert {row[2] for row in rows if row[0] == "ownership_history"} == {date(2033, 12, 31)}
        passes = connection.scalar(text("SELECT count(*) FROM pg_temp.plan_passes"))
        calls = connection.scalar(text("SELECT count(*) FROM pg_temp.report_recipient_calls"))
        assert passes >= 3
        assert calls == statements


# ---------------------------------------------------------------------------
# The revision: one function text, round trip, nothing else
# ---------------------------------------------------------------------------
SIGNATURE = "public.organization_retention_plan(uuid)"


def function(connection):
    return tuple(connection.execute(text(
        "SELECT pg_get_functiondef(p.oid),p.prosecdef,p.provolatile,p.proconfig,p.proacl::text,p.proowner::regrole::text"
        " FROM pg_proc p WHERE p.oid=CAST(:signature AS regprocedure)"), {"signature": SIGNATURE}).one())


def shape(connection):
    """Counts that a revision of one function leaves alone, and the retention catalog of 0147."""
    return (connection.scalar(text("SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace")),
            connection.scalar(text("SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal")),
            connection.scalar(text("SELECT count(*) FROM pg_policies WHERE schemaname='public'")),
            connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")),
            [tuple(row) for row in connection.execute(text(
                "SELECT entity,disposition,retain_when FROM organization_retention_catalog() ORDER BY entity"))])


def test_the_revision_replaces_the_join_and_the_downgrade_restores_the_text_of_0232():
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        context = Operations.context(MigrationContext.configure(connection))
        context.__enter__()
        try:
            head, objects = function(connection), shape(connection)
            assert "to_jsonb(c) @> w.identity" not in head[0]
            assert "w.identity=%s" in head[0] and "child_key" in head[0]
            migration.downgrade()
            parent = function(connection)
            # The text of 0232: the containment join, without the child key; owner, SECURITY DEFINER, volatility, the pinned
            # settings and the grants are the same.
            assert "to_jsonb(c) @> w.identity" in parent[0] and "child_key" not in parent[0]
            assert parent[1:] == head[1:]
            assert head[1] is True and head[2] == "v"
            assert head[3] == ["search_path=pg_catalog, pg_temp", "row_security=off"]
            assert re.sub(r"\s+", " ", parent[0]).count("w.entity=%L AND") == 1
            assert shape(connection) == objects
            migration.upgrade()
            assert function(connection) == head and shape(connection) == objects
            migration.downgrade()
            assert function(connection) == parent
            migration.upgrade()
            assert function(connection) == head
        finally:
            context.__exit__(None, None, None)


def test_the_upgrade_stops_when_the_function_is_not_the_text_it_expects():
    """A plan function that was changed since 0232 is not patched blind."""
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        context = Operations.context(MigrationContext.configure(connection))
        context.__enter__()
        try:
            migration.downgrade()
            changed = definition(connection)
            connection.execute(text(changed.replace("to_jsonb(c) @> w.identity", "w.identity <@ to_jsonb(c)")))
            with pytest.raises(AssertionError):
                migration.upgrade()
        finally:
            context.__exit__(None, None, None)


def test_raised_statement_content_in_the_large_organization_stays_within_the_plan_bound():
    """A later payment raises all 255 lines of one annual statement in the four-year, 17-unit corpus."""
    from time import perf_counter

    with migrator() as connection:
        org = organization(connection, units=LARGE)
        run, prop = connection.execute(text("""SELECT id,property_id FROM settlement_run
            WHERE organization_id=:org AND run_type='WEG_JAHRESABRECHNUNG' AND period_end=DATE '2024-12-31'"""), {"org": org}).one()
        connection.execute(text("""INSERT INTO payment(organization_id,bank_account_id,property_id,settlement_run_id,
            direction,amount,value_date,payment_type,owner_profile_id,status,created_at)
            SELECT :org,b.id,:prop,:run,'IN',100,DATE '2026-01-10','NACHZAHLUNG',o.id,'booked',TIMESTAMPTZ '2026-01-10 12:00+01'
            FROM bank_account b CROSS JOIN LATERAL (SELECT id FROM owner_profile WHERE organization_id=:org ORDER BY id LIMIT 1) o
            WHERE b.organization_id=:org AND b.property_id=:prop"""), {"org": org, "prop": prop, "run": run})
        ids = set(connection.scalars(text("SELECT id::text FROM settlement_line WHERE settlement_run_id=:run"), {"run": run}))
        connection.execute(text(f"SET LOCAL statement_timeout='{TIMEOUT}'"))
        migration = importlib.import_module("migrations.versions.0247_retention_statement_content")
        head = definition(connection)
        mark, progress = "        changes:=0;\n", "GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;"
        assert head.count(mark) == 1 and head.count(migration.CONTENT_EDGES) == 1
        connection.execute(text("CREATE TEMP TABLE content_passes(n integer)"))
        connection.execute(text("CREATE TEMP TABLE content_updates(n integer)"))
        counted = head.replace(mark, mark + "        INSERT INTO pg_temp.content_passes VALUES (1);\n", 1).replace(
            migration.CONTENT_EDGES, migration.CONTENT_EDGES.replace(
                progress, progress + "\n        INSERT INTO pg_temp.content_updates VALUES (altered);"), 1)
        counted_name = "pg_temp.organization_retention_plan_counted_content"
        connection.execute(text(renamed(counted, counted_name)))
        start = perf_counter()
        rows = plan(connection, org, counted_name)
        elapsed = perf_counter() - start
        matching = [until for entity, identity, until, _ in rows if entity == "settlement_line" and identity["id"] in ids]
        assert len(matching) == len(ids) == LARGE * CATEGORIES
        assert set(matching) == {date(2034, 12, 31)}
        assert len([1 for entity, _, _, _ in rows if entity == "settlement_line"]) == LARGE * CATEGORIES * len(YEARS) + 4
        passes = connection.scalar(text("SELECT count(*) FROM pg_temp.content_passes"))
        updates, raised = connection.execute(text("SELECT count(*),sum(n) FROM pg_temp.content_updates")).one()
        assert 2 <= passes <= 8
        assert updates == passes * len(migration.EDGES)
        assert raised == len(matching)
        print(f"Raised content: {len(rows)} planned rows, {len(matching)} raised lines, {passes} passes, {updates} updates, {elapsed:.3f}s")


def test_snapshot_sources_are_read_once_and_only_record_ends_rise_in_the_loop():
    """Each pass reads the cached IDs and current deadlines, without revisiting source tables."""
    with migrator() as connection:
        head = definition(connection)
    head = importlib.import_module("migrations.versions.0251_settlement_line_unit").patched(head, reverse=True)
    head = importlib.import_module("migrations.versions.0250_retention_cost_links_follow_their_invoice").patched(head, reverse=True)
    before, loop = head.split("      LOOP\n        changes:=0;\n")
    assert before.count("CREATE TEMP TABLE organization_retention_snapshot ") == 1
    assert before.count("jsonb_array_elements(") == 1
    assert before.count("jsonb_array_elements_text(") == 1
    # The existing issued-notice pass expands its own frozen owner list.
    assert "jsonb_array_elements(" not in loop
    assert loop.count("jsonb_array_elements_text(") == 1 and "n.frozen_display_names" in loop
    assert "payment_record" not in loop and "vacancy_attribution" not in loop
    count = "GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;"
    writes = [sql for sql in loop.split(count) if "FROM pg_temp.organization_retention_snapshot " in sql]
    assert len(writes) == loop.count("FROM pg_temp.organization_retention_snapshot ") == 4
    for target, sql in zip(("payment", "settlement_run", "cost_entry", "unit"), writes, strict=True):
        assert "public." not in sql and "person_until" not in sql
        assert f"s.target='{target}' GROUP BY s.target_id" in sql
        assert "max(r.retention_until)" in sql and "r.entity='settlement_run'" in sql
        assert sql.count("pg_temp.organization_retention_work AS existing") == 1
        if target == "unit":
            assert "SELECT 'unit',d.key,d.deadline" in sql
            assert "ON CONFLICT(entity,identity) DO UPDATE SET retention_until=EXCLUDED.retention_until" in sql
            assert sql.strip().endswith("WHERE existing.retention_until<EXCLUDED.retention_until;")
        else:
            assert f"existing.entity='{target}' AND existing.identity=d.key" in sql
            assert "SET retention_until=d.deadline" in sql
            assert sql.strip().endswith("AND existing.retention_until<d.deadline;")
