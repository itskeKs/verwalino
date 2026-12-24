"""The retention plan keeps the rows an edge without a foreign key reads as long as the record that reads them (issue #1293).

`organization_retention_plan(org)` plans a few edges itself because no foreign key carries them: the legacy owner-name fallback of a
finalized WEG annual statement or economic plan through `ownership_history` (0147), the bank evidence of a retained cost (0171), the
owner profiles that a finalized asset report names as addressees in its snapshot (0162), the frozen recipients of an
Abrechnungsspitze (0218) and the owners frozen into an issued unit dunning notice (0230). Up to revision 0245 it planned each of
them once, before the loop that raises a record to the end of the latest row that requires it (a statement to its latest line, its
link to the resolution and its computation receipts, a cost to its latest receipt, a notice to its latest disposition), so the rows
a record reads ended before the record did. Revision 0246 plans the five edges in every pass of that loop. The ownership edge is
planned twice: the edge of 0147 stays before the loop and gives every ownership row of the property the end its statements and
plans had then. Inside the loop only owners named on legacy statement lines or plan advances follow the reader.
The unnamed seller of 2015 keeps the original deadline. A resolution recipient can have no line, so the profile needs its own edge
(`test_the_profile_of_a_recipient_whose_ownership_row_does_not_touch_the_statement_is_kept_as_long_as_the_statement`). The asset
report addressees are read once before the loop (`test_the_addressees_of_the_asset_reports_are_read_once_not_in_every_pass_of_the_loop`
in `test_retention_plan_cost.py`).

A record is kept to the end of the eighth year after the year of its relevant date (period end, else the day it was made; ADR-0012),
and a record is kept as long as the latest record it requires, so every row it reads is kept at least as long. Hand figures:
* the Jahresabrechnung 2024 made on 15.03.2025: its own end is 31.12.2032, its lines (made on 15.03.2025) end 31.12.2033, so the
  statement is kept to 31.12.2033 and so are the ownership rows of the owners its lines name (they ended 31.12.2032 up to 0245); the
  Wirtschaftsplan 2024 (made on 20.11.2023, own end 31.12.2032) is the earlier reader and does not shorten them;
* the statement 2020 resolved at a meeting of 12.05.2021: the link ends 31.12.2029, the statement (own end 31.12.2028) and the
  rows follow to 31.12.2029;
* the statement 2020 (finalized on 15.03.2021, own end 31.12.2028) with a line made on 15.03.2026 is kept to 31.12.2034: the rows of
  the owners named on its legacy lines are kept to 31.12.2034 with their profiles and persons, the row of the owner who
  sold in 2015 stays at 31.12.2028; the owner who bought on 01.03.2021 and received the Abrechnungsspitze of the statement
  resolved on 12.05.2021 (link and recipient end 31.12.2029) is a recipient whose row does not touch 2020 and whose profile is
  kept to 31.12.2034 all the same;
* the statement 2020 written through the app on the day the test runs: its lines and receipts carry that day, so they end the end
  of that year plus eight (31.12.2034 in 2026), the statement with them, while frozen names leave ownership at 31.12.2028;
* the Wirtschaftsplan 2020 (own end 31.12.2028) with a line made on 15.03.2026 is kept to 31.12.2034, and so are the rows;
* the cost of 2024 (invoice 30.06.2024, service period to 31.12.2024: end 31.12.2032) with the receipt of its entry made on
  15.03.2026 (end 31.12.2034) is kept to 31.12.2034, and so is the bank line paid for it; a cost without a later record and its
  bank line stay at 31.12.2032, and a bank line without a cost is not planned;
* the asset report 2024 finalized on 15.03.2025 (own end 31.12.2032) with the receipt of its computation of 15.03.2025 (end
  31.12.2033) is kept to 31.12.2033, and so is the profile of the owner its snapshot names; the profile of an owner it does not name
  and the addressees of a draft report are not planned, and the person of the addressee stays bound to 31.12.2032 (the end the
  person catalog gives the report);
* the unit notice issued on 16.06.2024 (own end 31.12.2032) with a disposition read on 01.06.2031 (a row without a date of its own
  is kept to the end of the eighth year after the year of the day the plan is read: 31.12.2039) is kept to 31.12.2039, and so is the
  profile of the owner frozen into it; the owner of the neighbouring unit and the owners of a draft notice are not planned, and the
  person of the owner stays bound to 31.12.2032 (the end the person catalog gives the notice).

The rows are written in SQL by the migrator in a transaction that is rolled back, or through the API in the organization of the rent
tests.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import re
import uuid
from datetime import date
from types import SimpleNamespace

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import text

from app.services.render_names import DISPLAY_NAMES_KEY, freeze_block, read_frozen_values

# The world of the erasure tests: two organizations with an administrator each.
from tests.test_organization_deletion import isolate_erasure_decisions as isolate_erasure_decisions, rent_world as rent_world  # noqa: F401
from tests.test_rent_changes import rent_db as rent_db, rent_world as base_rent_world  # noqa: F401
from tests.test_retention_plan_cost import (
    definition, function, migrator, organization as cost_organization, plan as plan_rows, renamed, shape)
from tests.test_retention_resolution_date import (
    OTHER_MEETINGS, OTHER_STATEMENTS, corpus as resolution_corpus, read_on, statement_through_the_api)

MODULE = "migrations.versions.0246_retention_edges_follow_their_reader"
COST_LINK_MODULE = "migrations.versions.0250_retention_cost_links_follow_their_invoice"
SNAPSHOT_MODULE = "migrations.versions.0248_retention_snapshot_rows"
CONTENT_MODULE = "migrations.versions.0247_retention_statement_content"
HEAD = "public.organization_retention_plan"
PREVIOUS = "pg_temp.organization_retention_plan_0245"
END_2027, END_2028, END_2029, END_2032 = date(2027, 12, 31), date(2028, 12, 31), date(2029, 12, 31), date(2032, 12, 31)
END_2033, END_2034, END_2039 = date(2033, 12, 31), date(2034, 12, 31), date(2039, 12, 31)
STATEMENT_RECIPIENT = "ADR-0012: frozen statement recipient"
LEGACY_OWNER_NAME = "ADR-0012: permanent legacy owner-name fallback"


def run_id(org, year):
    """The id the corpus of `test_retention_plan_cost` gives the Jahresabrechnung of `year` of `org`."""
    return uuid.UUID(hashlib.md5(f"{org}/run/{year}".encode()).hexdigest())


def ends(rows, entity):
    """Row id -> retention end of the rows of `entity` in a plan."""
    return {identity["id"]: until for kind, identity, until, _basis in rows if kind == entity}


def add_owner(connection, org, property_id, *, start, end=None, label, unit=None, corrected_by=None):
    """An owner (person, profile and ownership row) of `unit` (a new unit of the property when none is given) from `start` to `end`
    (the first day without the owner; open without one); the row is a corrected row when `corrected_by` names a user. One dict with
    the ids of what it wrote."""
    row = {"org": org, "property": property_id, "unit": unit or uuid.uuid4(), "person": uuid.uuid4(), "owner": uuid.uuid4(),
           "number": label, "last": f"{label} owner", "start": start, "end": end, "corrector": corrected_by}
    if unit is None:
        connection.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            VALUES (:unit,:org,:property,:number,'WOHNUNG',80,80,100)"""), row)
    connection.execute(text("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Owner',:last)"), row)
    connection.execute(text("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)"), row)
    row["history"] = str(connection.scalar(text("""INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,
          valid_to,corrected_at,corrected_by)
        VALUES (:org,:unit,:owner,:start,:end,CASE WHEN CAST(:corrector AS uuid) IS NULL THEN NULL ELSE TIMESTAMPTZ '2021-02-01 12:00+01' END,
          CAST(:corrector AS uuid)) RETURNING id"""), row))
    return row


def add_owners(connection, org, property_id, *, units=2, label="Edge"):
    """`units` units of the property, each with an owner since 01.01.2018; one dict per unit with the ids of what it wrote."""
    return [add_owner(connection, org, property_id, start=date(2018, 1, 1), label=f"{label}{n}") for n in range(1, units + 1)]


def new_organization(connection):
    org = uuid.uuid4()
    connection.execute(text("INSERT INTO organization(id,name) VALUES (:id,'Plan edge synthetic')"), {"id": org})
    return org


def new_actor(connection, org):
    """An administrator of `org`, the user that attests, reviews and records."""
    actor = uuid.uuid4()
    connection.execute(text('''INSERT INTO "user"(id,organization_id,email,password_hash,display_name)
        VALUES (:id,:org,:email,'unused-synthetic-password','Plan edge')'''), {"id": actor, "org": org, "email": f"{actor}@plan-edge.invalid"})
    connection.execute(text("INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:id,'OWNER_ADMIN')"),
                       {"id": actor, "org": org})
    return actor


def new_property(connection, org, name):
    property_id = uuid.uuid4()
    connection.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:id,:org,:name,'WEG')"),
                       {"id": property_id, "org": org, "name": name})
    return property_id


def add_statement(connection, org, property_id, year, *, line_made=None, payload=None, economic_plan_id=None):
    """A finalized Jahresabrechnung of `year`, finalized on 15.03. of the next year (kept to 31.12. of `year` + 8), and its id. A line
    made on the day `line_made` is kept to the end of the eighth year after that year and takes the statement with it."""
    run = uuid.uuid4()
    connection.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,
          engine_version,advance_payments_source,snapshot_payload,finalized_at,created_at,economic_plan_id)
        VALUES (:id,:org,:property,'WEG_JAHRESABRECHNUNG',make_date(:year,1,1),make_date(:year,12,31),'finalized','m4.0.0','MANUAL',
          CAST(:payload AS jsonb),make_timestamptz(:year+1,3,15,12,0,0,'Europe/Berlin'),
          make_timestamptz(:year+1,3,15,12,0,0,'Europe/Berlin'),:economic_plan_id)"""),
                       {"economic_plan_id": economic_plan_id, "id": run, "org": org, "property": property_id, "year": year,
                        "payload": json.dumps(payload) if payload else None})
    if line_made:
        connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,sort_order,created_at)
            VALUES (:org,:run,'BALANCE','Nachzahlung',100,1,CAST(:made AS timestamptz))"""),
                           {"org": org, "run": run, "made": f"{line_made.isoformat()}T12:00:00+01:00"})
    return run


def add_plan(connection, org, property_id, year, *, line_made, payload=None):
    """A finalized Wirtschaftsplan of `year`, made on 20.11. of the year before (kept to 31.12. of `year` + 8), with a line made on
    the day `line_made`, which takes the plan to the end of the eighth year after that year; the plan's id."""
    plan_id = uuid.uuid4()
    connection.execute(text("""INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,status,
          engine_version,snapshot_payload,created_at)
        VALUES (:id,:org,:property,:year,make_date(:year,1,1),make_date(:year,12,31),'finalized','m4.0.0',CAST(:payload AS jsonb),
          make_timestamptz(:year-1,11,20,12,0,0,'Europe/Berlin'))"""),
                       {"id": plan_id, "org": org, "property": property_id, "year": year, "payload": json.dumps(payload)})
    category = connection.execute(text("SELECT id,code FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1")).one()
    connection.execute(text("""INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,cost_category_id,
          cost_category_code,label,planned_amount,sort_order,created_at)
        VALUES (:org,:plan,'PLANNED_COST',:category,:code,'Kosten',1200,1,CAST(:made AS timestamptz))"""),
                       {"org": org, "plan": plan_id, "category": category.id, "code": category.code,
                        "made": f"{line_made.isoformat()}T12:00:00+01:00"})
    return plan_id


def add_receipt(connection, org, actor, run, property_id, recorded_at, *, subject='settlement_run', revision=1):
    """The receipt of a computation of the statement or report `run` recorded at `recorded_at` (a German-time stamp), with the
    coverage declaration and the attestation it names; what the app writes for every computation."""
    ids = {"org": org, "actor": actor, "run": run, "property": property_id, "recorded": recorded_at, "subject": subject, "revision": revision,
           "coverage": uuid.uuid4(), "attestation": uuid.uuid4()}
    # The declaration and the attestation are retained rows of their own and a declaration is a child of its statement: they carry
    # the stamp of the computation, not the day the test runs, so the statement is raised to the receipt's end and no further.
    connection.execute(text(f"""INSERT INTO coverage_declaration(id,organization_id,{subject}_id,property_id,period_start,period_end,
          component,revision,state,"values",source_document_ids,source_revision,reason,attestor_id,created_at)
        VALUES (:coverage,:org,:run,:property,DATE '2024-01-01',DATE '2024-12-31','VERMOEGENSBERICHT',:revision,'known','{{}}','[]',
          repeat('0',64),'Plan edge fixture',:actor,CAST(:recorded AS timestamptz))"""), ids)
    connection.execute(text("""INSERT INTO financial_computation_attestation(id,organization_id,actor_id,backend_pid,transaction_id,
          subject_kind,subject_id,operation,state,created_at)
        VALUES (:attestation,:org,:actor,pg_backend_pid(),pg_current_xact_id(),:subject,:run,'compute','{}',
          CAST(:recorded AS timestamptz))"""), ids)
    connection.execute(text(f"""INSERT INTO financial_computation_receipt(organization_id,attestation_id,actor_id,{subject}_id,
          coverage_id,operation,state,recorded_at)
        VALUES (:org,:attestation,:actor,:run,:coverage,'compute','{{}}',CAST(:recorded AS timestamptz))"""), ids)


def plan_0246(live):
    live = importlib.import_module("migrations.versions.0251_settlement_line_unit").patched(live, reverse=True)
    parent = importlib.import_module(COST_LINK_MODULE).patched(live, reverse=True)
    parent = importlib.import_module(SNAPSHOT_MODULE).patched(parent, reverse=True)
    return importlib.import_module(CONTENT_MODULE).patched(parent, reverse=True)


def previous_plan(connection):
    """Restore the actual 0245 plan under a name of its own."""
    migration = importlib.import_module(MODULE)
    parent = plan_0246(definition(connection))
    connection.execute(text(renamed(migration.patched(parent, reverse=True), PREVIOUS)))


def edge_before_the_loop(head, name):
    """The head's text with the edge `name` put back before the loop and taken out of it, all other edges in the loop. The ownership
    edge of 0147 stands before the loop in both texts: taking the statement out of the loop leaves the state of 0245."""
    migration = importlib.import_module(MODULE)
    if name == "ownership":
        assert head.count(migration.OWNERSHIP_IN_LOOP) == 1
        return head.replace(migration.OWNERSHIP_IN_LOOP, "", 1)
    (_, _, before, moved, in_loop), = [edge for edge in migration.EDGES if edge[0] == name]
    assert head.count(in_loop) == 1 and head.count(moved) == 1
    return head.replace(in_loop, "", 1).replace(moved, before, 1)


def variants(connection):
    """The plan function of 0246 with one edge put back before the loop, per edge name (the ownership edge: without the
    statement of the loop), and the function of 0245."""
    migration = importlib.import_module(MODULE)
    # Isolate the 0246 edges. From 0247 the recipient FK can also raise the profile via the recipient row.
    head = plan_0246(definition(connection))
    made = {"0246": "pg_temp.organization_retention_plan_0246"}
    connection.execute(text(renamed(head, made["0246"])))
    for name in ["ownership"] + [edge[0] for edge in migration.EDGES]:
        made[name] = f"pg_temp.organization_retention_plan_{name}_before"
        connection.execute(text(renamed(edge_before_the_loop(head, name), made[name])))
    previous_plan(connection)
    made["0245"] = PREVIOUS
    return made


def row_key(row):
    """(entity, id) of a plan row; a row without an id of its own is named by its whole identity."""
    return row[0], row[1].get("id") or json.dumps(row[1], sort_keys=True)


def changed(new_rows, old_rows):
    """(entity, id) -> (end of the old plan, end of the new plan) of each row whose end differs; both plans name the same rows with
    the same legal basis."""
    assert [row_key(row) for row in new_rows] == [row_key(row) for row in old_rows]
    assert [row[3] for row in new_rows] == [row[3] for row in old_rows]
    return {row_key(a): (b[2], a[2]) for a, b in zip(new_rows, old_rows) if a != b}


# ---------------------------------------------------------------------------
# One case per edge: the record that reads the rows is raised by the closure after the edge was planned
# ---------------------------------------------------------------------------
def ownership_case(connection, raised=True):
    """The Jahresabrechnung 2024 made on 15.03.2025 with two owners: its lines raise it from 31.12.2032 to 31.12.2033."""
    org = cost_organization(connection, units=2, years=(2024,), tenants=1)
    reader = str(run_id(org, 2024))
    rows = {row: None for row in connection.scalars(text("SELECT id::text FROM ownership_history WHERE organization_id=:org"),
                                                    {"org": org})}
    assert len(rows) == 2
    return SimpleNamespace(
        name="ownership", org=org, entity="ownership_history", reader=("settlement_run", reader, END_2033),
        ends={row: END_2033 for row in rows}, lag=END_2032, absent=[], person={},
        # What the rows require by the dependency rule follows them.
        family={"ownership_history", "unit", "owner_profile", "person"})


def bank_case(connection, raised=True):
    """Two costs of 2024 (own end 31.12.2032) paid from the account of their property, and a bank line without a cost; the receipt
    of the entry of the first cost, made on 15.03.2026, raises it to 31.12.2034."""
    org = new_organization(connection)
    actor = new_actor(connection, org)
    property_id = new_property(connection, org, "Bank evidence")
    account, category = uuid.uuid4(), connection.scalar(text("SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1"))
    connection.execute(text("INSERT INTO bank_account(id,organization_id,property_id,account_type) VALUES (:id,:org,:property,'LAUFEND')"),
                       {"id": account, "org": org, "property": property_id})
    costs, lines = [uuid.uuid4(), uuid.uuid4()], []
    for n, cost in enumerate(costs):
        connection.execute(text("""INSERT INTO cost_entry(id,organization_id,property_id,cost_category_id,cost_category_plan_version,
              invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source,created_at)
            VALUES (:id,:org,:property,:category,1,DATE '2024-06-30',DATE '2024-01-01',DATE '2024-12-31',1200,'UMLAGEFAEHIG','confirmed',
              'MANUAL',make_timestamptz(2024,7,1,12,0,0,'Europe/Berlin'))"""),
                           {"id": cost, "org": org, "property": property_id, "category": category})
        lines.append(str(connection.scalar(text("""INSERT INTO bank_transaction(organization_id,bank_account_id,booking_date,value_date,amount,
              import_hash,status,cost_entry_id)
            VALUES (:org,:account,DATE '2024-07-15',DATE '2024-07-15',-1200,md5(:hash),'ZUGEORDNET',:cost) RETURNING id"""),
                                           {"org": org, "account": account, "hash": f"{org}/{n}", "cost": cost})))
    unassigned = str(connection.scalar(text("""INSERT INTO bank_transaction(organization_id,bank_account_id,booking_date,value_date,amount,
          import_hash,status) VALUES (:org,:account,DATE '2024-07-20',DATE '2024-07-20',500,md5(:hash),'NEU') RETURNING id"""),
                                       {"org": org, "account": account, "hash": f"{org}/in"}))
    if raised:
        connection.execute(text("""INSERT INTO operation_receipt(organization_id,actor_user_id,operation,key,request_digest,result_id,
              created_at)
            VALUES (:org,:actor,'cost.create','plan-edge',repeat('a',64),:cost,make_timestamptz(2026,3,15,12,0,0,'Europe/Berlin'))"""),
                           {"org": org, "actor": actor, "cost": costs[0]})
    first = END_2034 if raised else END_2032
    return SimpleNamespace(
        name="bank", org=org, entity="bank_transaction", reader=("cost_entry", str(costs[0]), first),
        ends={lines[0]: first, lines[1]: END_2032}, lag=END_2032, absent=[("bank_transaction", unassigned)], person={},
        family={"bank_transaction", "bank_account"})


def report_case(connection, raised=True):
    """The asset report 2024 finalized on 15.03.2025 that names the owner of the first unit; the receipt of its computation of the
    same day raises it from 31.12.2032 to 31.12.2033. A draft report of 2023 names the owner of the second unit."""
    org = new_organization(connection)
    actor = new_actor(connection, org)
    property_id = new_property(connection, org, "Asset report")
    addressee, bystander = add_owners(connection, org, property_id, units=2, label="Report")
    report, draft = uuid.uuid4(), uuid.uuid4()
    insert = text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,engine_version,
          advance_payments_source,snapshot_payload,finalized_at,created_at)
        VALUES (:id,:org,:property,'VERMOEGENSBERICHT',make_date(:year,1,1),make_date(:year,12,31),:status,'m4.0.0','MANUAL',
          CAST(:payload AS jsonb),CASE WHEN :status='finalized' THEN make_timestamptz(:year+1,3,15,12,0,0,'Europe/Berlin') END,
          make_timestamptz(:year+1,3,15,12,0,0,'Europe/Berlin'))""")
    for run, year, status, owner in ((report, 2024, "finalized", addressee), (draft, 2023, "draft", bystander)):
        connection.execute(insert, {"id": run, "org": org, "property": property_id, "year": year, "status": status,
                                    "payload": json.dumps({"addressees": [{"owner_profile_id": str(owner["owner"]),
                                                                           "unit_id": str(owner["unit"])}]})})
    if raised:
        add_receipt(connection, org, actor, report, property_id, "2025-03-15T12:00:00+01:00")
    first = END_2033 if raised else END_2032
    return SimpleNamespace(
        name="report", org=org, entity="owner_profile", reader=("settlement_run", str(report), first),
        ends={str(addressee["owner"]): first}, lag=END_2032, absent=[("owner_profile", str(bystander["owner"]))],
        person={str(addressee["person"]): END_2032}, family={"owner_profile"})


def dunning_case(connection, raised=True):
    """The unit notice issued on 16.06.2024 to the owner of the first unit, and a draft notice of the second unit; a quarantine
    disposition (a row without a date of its own, read on 01.06.2031) raises the issued notice from 31.12.2032 to 31.12.2039."""
    org = new_organization(connection)
    actor = new_actor(connection, org)
    property_id = new_property(connection, org, "Unit notice")
    addressee, bystander = add_owners(connection, org, property_id, units=2, label="Notice")
    notice, draft = uuid.uuid4(), uuid.uuid4()
    connection.execute(text("""INSERT INTO dunning_notice(id,organization_id,unit_id,level,issue_date,due_date,principal_amount,fee_amount,
          total_amount,included_items,status,issued_at,issued_by,frozen_display_names)
        VALUES (:id,:org,:unit,1,DATE '2024-06-16',DATE '2024-06-30',3000,0,3000,'[]','issued',
          make_timestamptz(2024,6,16,12,0,0,'Europe/Berlin'),:actor,CAST(:frozen AS jsonb))"""),
                       {"id": notice, "org": org, "unit": addressee["unit"], "actor": actor,
                        "frozen": json.dumps({"values": {"owner_profile_ids": [str(addressee["owner"])]}})})
    connection.execute(text("""INSERT INTO dunning_notice(id,organization_id,unit_id,level,issue_date,due_date,principal_amount,fee_amount,
          total_amount,included_items,status) VALUES (:id,:org,:unit,1,DATE '2024-06-16',DATE '2024-06-30',3000,0,3000,'[]','draft')"""),
                       {"id": draft, "org": org, "unit": bystander["unit"]})
    if raised:
        read_on(connection, date(2031, 6, 1))
        connection.execute(text("""INSERT INTO dunning_quarantine_disposition(organization_id,notice_id,snapshot_digest,reason,
              reviewed_by,request_key) VALUES (:org,:notice,repeat('a',64),'SOURCE_CONTEXT_UNVERIFIED',:actor,:key)"""),
                           {"org": org, "notice": notice, "actor": actor, "key": uuid.uuid4()})
    first = END_2039 if raised else END_2032
    return SimpleNamespace(
        name="dunning", org=org, entity="owner_profile", reader=("dunning_notice", str(notice), first),
        ends={str(addressee["owner"]): first}, lag=END_2032, absent=[("owner_profile", str(bystander["owner"]))],
        person={str(addressee["person"]): END_2032}, family={"owner_profile"})


def recipient_case(connection):
    """The statement 2020 (finalized on 15.03.2021, own end 31.12.2028) of a unit that was sold on 01.03.2021 and is resolved at a
    meeting of 12.05.2021: the link and the recipient end 31.12.2029. The recipient is the buyer, who owns the unit on the day of the
    resolution (the guard of the recipient table asks for exactly that) and whose row starts after the period 2020; the statement
    names only the seller. A line made on 15.03.2026 raises the statement to 31.12.2034."""
    org = new_organization(connection)
    actor = new_actor(connection, org)
    property_id = new_property(connection, org, "Statement recipient")
    seller = add_owner(connection, org, property_id, start=date(2018, 1, 1), end=date(2021, 3, 1), label="Seller")
    buyer = add_owner(connection, org, property_id, start=date(2021, 3, 1), label="Buyer", unit=seller["unit"])
    run = add_statement(connection, org, property_id, 2020, line_made=date(2026, 3, 15), payload={
        "result": {"units": [{"unit_id": str(seller["unit"]), "abrechnungsspitze": "100.00"}]}})
    name_owner(connection, run, seller)
    meeting, resolution = uuid.uuid4(), uuid.uuid4()
    connection.execute(text("""INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status,created_at)
        VALUES (:id,:org,:property,DATE '2021-05-12','Gemeinschaftsraum','ORDENTLICH','HELD',make_timestamptz(2021,5,12,18,0,0,'Europe/Berlin'))"""),
                       {"id": meeting, "org": org, "property": property_id})
    connection.execute(text("""INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result,created_at)
        VALUES (:id,:org,:meeting,'Die Jahresabrechnung 2020 wird beschlossen.',1,0,0,'ANGENOMMEN',
          make_timestamptz(2021,5,12,18,0,0,'Europe/Berlin'))"""), {"id": resolution, "org": org, "meeting": meeting})
    # The guards of the link and of the recipient admit rows of the signed-in organization only; the recipient guard is the one of
    # the app, so the row exists only because the buyer owns the unit on 12.05.2021.
    connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {"org": str(org)})
    connection.execute(text("INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id) VALUES (:run,:org,:resolution)"),
                       {"run": run, "org": org, "resolution": resolution})
    connection.execute(text("""INSERT INTO settlement_run_recipient(settlement_run_id,organization_id,unit_id,owner_profile_id,owner_name,amount)
        VALUES (:run,:org,:unit,:owner,'Buyer owner',100)"""), {"run": run, "org": org, "unit": buyer["unit"], "owner": buyer["owner"]})
    return SimpleNamespace(
        name="recipient", org=org, entity="owner_profile", reader=("settlement_run", str(run), END_2034),
        ends={str(buyer["owner"]): END_2034}, lag=END_2029, absent=[],
        person={str(buyer["person"]): END_2034}, person_before={str(buyer["person"]): END_2028},
        # The legacy line names the seller, whose row follows the statement.
        family={"ownership_history", "unit", "owner_profile", "person"}, seller=seller, buyer=buyer, run=str(run))


# The edge (by its legal basis in the plan) -> the case that raises the record that reads its rows.
RAISED_READER_CASES = {
    LEGACY_OWNER_NAME: ownership_case,
    "ADR-0012: bank evidence of retained cost": bank_case,
    "ADR-0012: frozen report recipient": report_case,
    STATEMENT_RECIPIENT: recipient_case,
    "ADR-0012: frozen dunning addressee": dunning_case,
}
# The edge that is planned before the loop as well, and the test that shows what it alone gives: the unnamed seller.
PLANNED_ONCE = {
    LEGACY_OWNER_NAME: "test_the_unnamed_seller_of_2015_keeps_the_end_0245_gave_him"}


def check_edge(connection, case, made=None):
    """The rows of the edge end exactly when the record that reads them ends, which the closure raised after the edge was planned:
    the plan of the head names them at the end of the raised reader, the plan with the edge before the loop at the earlier end, and
    no row falls or joins the plan against 0245. A person end is the one the case names, which 0245 gave the person too unless the
    case names an earlier one."""
    made = made or variants(connection)
    entity, reader_id, reader_end = case.reader[0], case.reader[1], case.reader[2]
    head, before_loop, previous = (plan_rows(connection, case.org, made_name)
                                   for made_name in (made["0246"], made[case.name], made["0245"]))
    assert ends(head, entity)[reader_id] == reader_end
    for identity, end in case.ends.items():
        assert ends(head, case.entity)[identity] == end, (case.name, identity)
        # Raised, the reader ends later than the edge planned it; exactly as long as the reader, never longer.
        assert end <= reader_end
    for kind, identity in case.absent:
        assert identity not in ends(head, kind) and identity not in ends(previous, kind), (kind, identity)
    for identity, end in case.person.items():
        assert ends(head, "person")[identity] == end
        assert ends(previous, "person")[identity] == getattr(case, "person_before", case.person)[identity]
    # With the edge before the loop the reader is raised all the same and the rows keep the end of the first pass.
    assert ends(before_loop, entity)[reader_id] == reader_end
    lagging = [identity for identity, end in case.ends.items() if end > case.lag]
    assert lagging, "the case raises nothing"
    for identity in lagging:
        assert ends(before_loop, case.entity)[identity] == case.lag < case.ends[identity]
    # Against 0245 no row joins or falls, no end falls, and what rises is the edge's rows and what they require.
    differing = changed(head, previous)
    assert all(old < new for old, new in differing.values())
    assert {entity for entity, _ in differing} <= case.family
    assert {identity for kind, identity in differing if kind == case.entity} >= set(lagging)
    return differing


def test_the_ownership_rows_of_a_statement_raised_by_its_lines_are_kept_as_long_as_the_statement():
    with migrator() as connection:
        check_edge(connection, ownership_case(connection))


def test_the_bank_line_of_a_cost_raised_by_the_receipt_of_its_entry_is_kept_as_long_as_the_cost():
    with migrator() as connection:
        differing = check_edge(connection, bank_case(connection))
        assert {entity for entity, _ in differing} == {"bank_transaction", "bank_account"}


def test_the_profile_of_the_addressee_of_an_asset_report_raised_by_the_receipt_of_its_computation_is_kept_as_long_as_the_report():
    with migrator() as connection:
        differing = check_edge(connection, report_case(connection))
        assert {entity for entity, _ in differing} == {"owner_profile"}


def test_the_profile_of_the_owner_frozen_into_a_unit_notice_raised_by_a_disposition_is_kept_as_long_as_the_notice():
    with migrator() as connection:
        differing = check_edge(connection, dunning_case(connection))
        assert {entity for entity, _ in differing} == {"owner_profile"}


def test_the_profile_of_a_recipient_whose_ownership_row_does_not_touch_the_statement_is_kept_as_long_as_the_statement():
    """The recipient of the Abrechnungsspitze is the owner on the day of the resolution, which lies after the period of the statement
    when the unit was sold in between. No line names her, so the ownership statement of the loop does not raise it and
    the profile follows the statement only through the edge of the recipients: with that edge before the loop the profile ends with
    the link (31.12.2029), with it in the loop with the statement (31.12.2034), and so does the person (31.12.2028 up to 0245)."""
    with migrator() as connection:
        case = recipient_case(connection)
        buyer, seller = case.buyer, case.seller
        made = variants(connection)
        head, previous = plan_rows(connection, case.org, made["0246"]), plan_rows(connection, case.org, made["0245"])
        assert ends(head, "settlement_run")[case.run] == END_2034
        assert ends(head, "owner_profile")[str(buyer["owner"])] == END_2034
        assert ends(previous, "owner_profile")[str(buyer["owner"])] == END_2029
        assert ends(head, "person")[str(buyer["person"])] == END_2034 and ends(previous, "person")[str(buyer["person"])] == END_2028
        # The buyer's own row is not read by the statement of 2020 (only the seller has a line): the ownership edge
        # leaves it at the end of the edge before the loop, which is no later than the statement had then. The seller's row is read.
        assert ends(head, "ownership_history")[buyer["history"]] == END_2028 == ends(previous, "ownership_history")[buyer["history"]]
        assert ends(head, "ownership_history")[seller["history"]] == END_2034
        assert ends(previous, "ownership_history")[seller["history"]] == END_2028
        check_edge(connection, case, made)


@pytest.mark.parametrize("case", [bank_case, report_case, dunning_case], ids=lambda case: case.__name__)
def test_an_organization_in_which_no_record_is_raised_after_its_edges_were_planned_plans_exactly_as_before(case):
    """The same organization without the record that raises the reader: the plan of the head is the plan of 0245, row for row."""
    with migrator() as connection:
        built = case(connection, raised=False)
        made = variants(connection)
        head, previous = plan_rows(connection, built.org, HEAD), plan_rows(connection, built.org, made["0245"])
        assert head == previous
        assert ends(head, built.reader[0])[built.reader[1]] == built.reader[2]
        for identity, end in built.ends.items():
            assert ends(head, built.entity)[identity] == end


# ---------------------------------------------------------------------------
# Unnamed ownership rows keep the end 0245 gave them (owner decision on #1293)
# ---------------------------------------------------------------------------
def test_the_unnamed_seller_of_2015_keeps_the_end_0245_gave_him():
    """The owner who sold in 2015 is no owner of 2020: with the statement 2020 (own end 31.12.2028) raised by a line of 2026 to
    31.12.2034 his row, his profile and his person end as on 0245 (31.12.2028), and the row, profile and person of the owner of
    2020 follow the statement."""
    with migrator() as connection:
        org = new_organization(connection)
        property_id = new_property(connection, org, "Owner who left")
        gone = add_owner(connection, org, property_id, start=date(2010, 1, 1), end=date(2015, 6, 1), label="Gone")
        holds = add_owner(connection, org, property_id, start=date(2015, 6, 1), label="Holds", unit=gone["unit"])
        run = str(add_statement(connection, org, property_id, 2020, line_made=date(2026, 3, 15)))
        name_owner(connection, run, holds)
        previous_plan(connection)
        new, old = plan_rows(connection, org), plan_rows(connection, org, PREVIOUS)
        assert ends(new, "settlement_run")[run] == END_2034 == ends(old, "settlement_run")[run]
        for entity, key in (("ownership_history", "history"), ("owner_profile", "owner"), ("person", "person")):
            assert ends(new, entity)[str(gone[key])] == END_2028 == ends(old, entity)[str(gone[key])], entity
            assert ends(new, entity)[str(holds[key])] == END_2034, entity
            assert ends(old, entity)[str(holds[key])] == END_2028, entity
        # Nothing but what the owner of 2020 requires rises against 0245, and nothing falls.
        raised = changed(new, old)
        assert all(before < after for before, after in raised.values())
        assert {identity for (entity, identity) in raised if entity == "ownership_history"} == {holds["history"]}


def name_owner(connection, reader, row, *, plan=False, order=2):
    """An early line names the owner. A separate, later line raises the reader independently."""
    params = {**row, "reader": reader, "position": order}
    if plan:
        connection.execute(text("""INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,owner_profile_id,unit_id,
              label,planned_amount,monthly_amount,sort_order,created_at)
            VALUES (:org,:reader,'OWNER_ADVANCE',:owner,:unit,'Hausgeld',3000,250,:position,'2019-03-15')"""), params)
    else:
        connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,addressee_owner_profile_id,
              label,amount,sort_order,created_at)
            VALUES (:org,:reader,'BALANCE',:owner,'Nachzahlung',100,:position,'2020-03-15')"""), params)


@pytest.mark.parametrize("case", ["corrected", "added", "ended", "frozen", "legacy", "plan", "frozen-plan"])
def test_only_owners_named_by_legacy_lines_follow_the_reader(case):
    with migrator() as connection:
        org = new_organization(connection)
        prop = new_property(connection, org, "Legacy names")
        actor = new_actor(connection, org)
        named = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Named")
        if case == "corrected":
            other = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Wrong",
                              unit=named["unit"], corrected_by=actor)
        plan = case.endswith("plan")
        block = freeze_block({}) if case.startswith("frozen") else None
        if case == "legacy":
            block = {"schema_version": 2, "values": {}}
        if case == "plan":
            block = {"schema_version": 1, "values": []}
        reader = (add_plan if plan else add_statement)(
            connection, org, prop, 2020, line_made=date(2026, 3, 15), payload={DISPLAY_NAMES_KEY: block})
        name_owner(connection, reader, named, plan=plan)
        if plan:
            # The map keys by profile across the property, even on a different unit from the advance.
            another = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Another")
            same_profile = connection.scalar(text("""INSERT INTO ownership_history(
                  organization_id,unit_id,owner_profile_id,valid_from,valid_to)
                VALUES (:org,:unit,:owner,'2010-01-01','2015-01-01') RETURNING id::text"""),
                {**named, "unit": another["unit"]})
        if case == "added":
            other = add_owner(connection, org, prop, start=date(2020, 5, 1), label="Later")
        if case in ("ended", "legacy", "plan"):
            connection.execute(text("UPDATE ownership_history SET valid_to='2019-01-01' WHERE id=:history"), named)
        if case in ("legacy", "plan"):
            connection.execute(text("UPDATE ownership_history SET corrected_at=now(),corrected_by=:actor WHERE id=:history"),
                               {**named, "actor": actor})
        previous_plan(connection)
        new, old = plan_rows(connection, org), plan_rows(connection, org, PREVIOUS)
        assert ends(new, "economic_plan" if plan else "settlement_run")[str(reader)] == END_2034
        if case in ("corrected", "added"):
            for entity, key in (("ownership_history", "history"), ("owner_profile", "owner"), ("person", "person")):
                assert ends(new, entity)[str(other[key])] == END_2028 == ends(old, entity)[str(other[key])]
        expected = END_2034 if read_frozen_values(block) is None else END_2028
        assert ends(old, "ownership_history")[named["history"]] == END_2028
        assert ends(new, "ownership_history")[named["history"]] == expected
        if plan:
            assert ends(new, "ownership_history")[same_profile] == expected
            assert ends(new, "ownership_history")[another["history"]] == END_2028
        if expected == END_2028:
            assert ends(new, "person") == ends(old, "person")
        else:
            assert ends(new, "person")[str(named["person"])] == END_2034


def test_the_ownership_rows_take_the_end_of_the_statement_or_plan_that_names_them_and_the_latest_of_both():
    """The Wirtschaftsplan 2019 (made on 20.11.2018, own end 31.12.2027) with a line of 2026 is kept to 31.12.2034, the statement
    2020 (own end 31.12.2028) stays. The row that ended on 31.12.2019 is read by the plan only (31.12.2034), the row that began on
    01.06.2020 by the statement only (31.12.2028, not by the plan's later end), both readers name the third owner, whose row takes the later end."""
    with migrator() as connection:
        org = new_organization(connection)
        property_id = new_property(connection, org, "Plan and statement")
        early = add_owner(connection, org, property_id, start=date(2010, 1, 1), end=date(2020, 1, 1), label="Early")
        late = add_owner(connection, org, property_id, start=date(2020, 6, 1), label="Late")
        both = add_owner(connection, org, property_id, start=date(2018, 1, 1), label="Both")
        statement = str(add_statement(connection, org, property_id, 2020))
        plan_id = str(add_plan(connection, org, property_id, 2019, line_made=date(2026, 3, 15)))
        for order, owner in enumerate((early, both), 2):
            name_owner(connection, plan_id, owner, plan=True, order=order)
        for order, owner in enumerate((late, both), 2):
            name_owner(connection, statement, owner, order=order)
        previous_plan(connection)
        new, old = plan_rows(connection, org), plan_rows(connection, org, PREVIOUS)
        assert (ends(new, "settlement_run")[statement], ends(new, "economic_plan")[plan_id]) == (END_2028, END_2034)
        # 0245 planned all three rows at the end of the statement, the later of the two before the loop.
        assert {ends(old, "ownership_history")[owner["history"]] for owner in (early, late, both)} == {END_2028}
        assert {name: ends(new, "ownership_history")[owner["history"]] for name, owner in
                (("early", early), ("late", late), ("both", both))} == {"early": END_2034, "late": END_2028, "both": END_2034}
        assert {name: ends(new, "person")[str(owner["person"])] for name, owner in
                (("early", early), ("late", late), ("both", both))} == {"early": END_2034, "late": END_2028, "both": END_2034}


# ---------------------------------------------------------------------------
# The guard of the class: no edge without a foreign key is planned outside the loop unless it is named, and every edge has its case
# ---------------------------------------------------------------------------
EDGE_STATEMENT = re.compile(
    r"INSERT INTO pg_temp\.organization_retention_work AS existing\s+SELECT '(?P<entity>[a-z_]+)',jsonb_build_object\([^\n]*\n\s+"
    r"'(?P<basis>[^']+)'")
ROW_COUNT = "GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;"


def loop_parts(function_text):
    """The text of the plan function outside the closure loop, and the text of the closure loop."""
    migration = importlib.import_module(MODULE)
    start, end = function_text.index(migration.LOOP_HEAD), function_text.index("EXIT WHEN changes=0;")
    assert function_text.count(migration.LOOP_HEAD) == 1 and function_text.count("EXIT WHEN changes=0;") == 1
    return function_text[:start] + function_text[end:], function_text[start:end]


def test_every_edge_without_a_foreign_key_is_planned_inside_the_closure_loop_and_has_its_case():
    """The edges are read from the text of the live function: every static statement that plans a row of one entity from another
    (`INSERT INTO pg_temp.organization_retention_work AS existing SELECT '<entity>',...,'<legal basis>'`). A statement outside the
    loop is a defect of the class of #1293 unless the edge is named in `PLANNED_ONCE` with the test that shows what it alone gives
    (the unnamed seller); every edge of the function has a statement in the loop and a case. The table is
    kept by hand because a case needs the rows that raise the record the edge reads, which no text can tell."""
    with migrator() as connection:
        live = definition(connection)
    # The raises of 0247, 0248 and 0250 have their own guards. Remove exactly those reviewed blocks; all other writes are checked here.
    live = plan_0246(live)
    outside, inside = loop_parts(live)
    assert edges_outside_the_loop(live) == set()
    outside_bases = [match["basis"] for match in EDGE_STATEMENT.finditer(outside)]
    inside_bases = [match["basis"] for match in EDGE_STATEMENT.finditer(inside)]
    assert sorted(outside_bases) == sorted(PLANNED_ONCE)
    assert sorted(inside_bases) == sorted(RAISED_READER_CASES) and len(inside_bases) == 5
    assert set(PLANNED_ONCE) <= set(RAISED_READER_CASES)
    for name in PLANNED_ONCE.values():
        assert callable(globals()[name]) and name.startswith("test_")
    # Nothing but the roots (one dynamic statement) and the named edges writes to the work table before the loop, and nothing
    # ever updates or deletes in it outside an `ON CONFLICT` of an insert.
    assert outside.count("INSERT INTO pg_temp.organization_retention_work") == 1 + len(PLANNED_ONCE)
    assert not re.search(r"(UPDATE|DELETE\s+FROM)\s+pg_temp\.organization_retention_work", live)
    # Inside, each edge and the foreign-key step insert once and count what they inserted or raised: the pass that changes nothing
    # is the end of the loop, so every pass either ends it or adds a row or raises an end.
    writes = inside.split("INSERT INTO pg_temp.organization_retention_work")[1:]
    assert len(writes) == len(RAISED_READER_CASES) + 1
    for write in writes:
        assert write.count(ROW_COUNT) == 1
        assert "WHERE existing.retention_until<EXCLUDED.retention_until" in write
        if "person_until=GREATEST" in write:
            assert "existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until)" in write
    assert inside.count(ROW_COUNT) == len(writes)
    # The asset report addressees are read once, before the loop (one call of the function per kept statement, however many passes
    # the loop takes), into a table the loop reads; the loop never serializes a statement.
    assert outside.count("report_retention_recipients(") == 1 and "report_retention_recipients" not in inside
    assert outside.count("CREATE TEMP TABLE") == 2 and "CREATE TEMP TABLE" not in inside and "to_jsonb(t)" not in inside


def edges_outside_the_loop(function_text):
    """Only the exact property-wide statement of 0147 may precede the closure loop."""
    outside, _ = loop_parts(function_text)
    baseline = importlib.import_module(MODULE).OWNERSHIP_BEFORE
    return {match["basis"] for match in EDGE_STATEMENT.finditer(outside.replace(baseline, "", 1))}


def test_the_guard_rejects_moving_the_second_ownership_statement_before_the_loop():
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        live = definition(connection)
    moved = edge_before_the_loop(live, "ownership").replace(
        migration.LOOP_HEAD, migration.OWNERSHIP_IN_LOOP + migration.LOOP_HEAD)
    assert edges_outside_the_loop(moved) == {LEGACY_OWNER_NAME}


@pytest.mark.parametrize("name", [edge[0] for edge in importlib.import_module(MODULE).EDGES])
def test_the_guard_finds_each_edge_that_is_planned_before_the_loop_again(name):
    """An edge put back before the loop (the state of 0245) is an edge outside the loop that the table does not name: the guard
    names exactly that one, and none of the edges in the head."""
    migration = importlib.import_module(MODULE)
    (_, basis, *_), = [edge for edge in migration.EDGES if edge[0] == name]
    with migrator() as connection:
        live = definition(connection)
    assert edges_outside_the_loop(live) == set()
    assert edges_outside_the_loop(edge_before_the_loop(live, name)) == {basis}


def test_the_guard_finds_a_new_edge_of_the_shape_of_the_others_that_stands_before_the_loop():
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        live = definition(connection)
    bank = next(edge for edge in migration.EDGES if edge[0] == "bank")
    stray = bank[2].replace("bank_transaction", "stray_entity").replace("ADR-0012: bank evidence of retained cost", "ADR-0012: stray")
    assert edges_outside_the_loop(live.replace(migration.LOOP_HEAD, stray + migration.LOOP_HEAD, 1)) == {"ADR-0012: stray"}


# ---------------------------------------------------------------------------
# Hand figures of the ownership edge through the corpus, the app and a plan line
# ---------------------------------------------------------------------------
def test_the_ownership_rows_of_a_jahresabrechnung_made_in_2025_are_kept_to_the_end_of_its_latest_line():
    with migrator() as connection:
        org = cost_organization(connection, units=2, years=(2024,), tenants=1)
        rows = plan_rows(connection, org)
        assert ends(rows, "settlement_run")[str(run_id(org, 2024))] == END_2033
        assert set(ends(rows, "economic_plan").values()) == {END_2032}
        history = ends(rows, "ownership_history")
        assert len(history) == 2
        assert set(history.values()) == {END_2033}


def test_the_ownership_rows_of_a_statement_raised_by_its_resolution_link_are_kept_as_long_as_the_statement():
    with migrator() as connection:
        org = new_organization(connection)
        sql, ids = resolution_corpus(org, OTHER_MEETINGS, OTHER_STATEMENTS)
        for statement, params in sql:
            connection.execute(text(statement), params)
        owners = add_owners(connection, org, ids["property", "2021"])
        for order, owner in enumerate(owners, 2):
            name_owner(connection, ids["settlement_run", "2020"], owner, order=order)
        rows = plan_rows(connection, org)
        # The statement 2020 ends 31.12.2028 by itself; the link to the resolution of 12.05.2021 raises it to 31.12.2029.
        assert ends(rows, "settlement_run")[str(ids["settlement_run", "2020"])] == END_2029
        history = ends(rows, "ownership_history")
        assert history == {owner["history"]: END_2029 for owner in owners}


@pytest.mark.engine_m4_19       # the statement is linked to a resolution: a legacy subject, a block run refuses the link
async def test_the_app_freezes_names_so_ownership_rows_keep_their_original_end(
        rent_world, rent_db):  # noqa: F811
    w = rent_world
    run = await statement_through_the_api(w, rent_db, 2020, "2021-04-20")
    with migrator() as connection:
        finalized, property_id, payload = connection.execute(text(
            "SELECT (finalized_at AT TIME ZONE 'Europe/Berlin')::date,property_id,snapshot_payload FROM settlement_run WHERE id=:run"),
            {"run": run}).one()
        assert read_frozen_values(payload[DISPLAY_NAMES_KEY]) is not None
        written = date(finalized.year + 8, 12, 31)
        rows = plan_rows(connection, w["org"])
        assert ends(rows, "settlement_run")[run] == written
        mine = set(connection.scalars(text("""SELECT h.id::text FROM ownership_history h
            JOIN unit u ON u.id=h.unit_id AND u.organization_id=h.organization_id
            WHERE h.organization_id=:org AND u.property_id=:property"""), {"org": w["org"], "property": property_id}))
        assert mine
        history = ends(rows, "ownership_history")
        assert {history[row] for row in mine} == {END_2028}


def test_the_ownership_rows_of_an_economic_plan_raised_by_its_latest_line_are_kept_as_long_as_the_plan():
    with migrator() as connection:
        org = new_organization(connection)
        property_id = new_property(connection, org, "Plan reader")
        owners = add_owners(connection, org, property_id, units=1)
        plan_id = uuid.uuid4()
        connection.execute(text("""INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,status,
              engine_version,created_at)
            VALUES (:id,:org,:property,2020,DATE '2020-01-01',DATE '2020-12-31','finalized','m4.0.0',
              make_timestamptz(2019,11,20,12,0,0,'Europe/Berlin'))"""), {"id": plan_id, "org": org, "property": property_id})
        rows = plan_rows(connection, org)
        assert ends(rows, "economic_plan")[str(plan_id)] == END_2028
        assert ends(rows, "ownership_history") == {owners[0]["history"]: END_2028}
        # A line made on 15.03.2026 is kept to 31.12.2034 and takes the plan, and the rows its plan is read through, with it.
        connection.execute(text("""INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,owner_profile_id,unit_id,
              label,planned_amount,monthly_amount,sort_order,created_at)
            VALUES (:org,:plan,'OWNER_ADVANCE',:owner,:unit,'Hausgeld',3000,250,1,make_timestamptz(2026,3,15,12,0,0,'Europe/Berlin'))"""),
            {"org": org, "plan": plan_id, "owner": owners[0]["owner"], "unit": owners[0]["unit"]})
        rows = plan_rows(connection, org)
        assert ends(rows, "economic_plan")[str(plan_id)] == END_2034
        assert ends(rows, "ownership_history") == {owners[0]["history"]: END_2034}


# ---------------------------------------------------------------------------
# What the change leaves alone
# ---------------------------------------------------------------------------
def test_ownership_rows_that_no_finalized_statement_or_plan_reads_are_not_planned_and_nothing_else_falls():
    """A property whose only statement and plan are drafts and a property without any are not read by the edge, as before; the
    plan of 0245 and the plan of 0246 name the same rows, and every row that differs is later, never earlier."""
    with migrator() as connection:
        org = cost_organization(connection, units=2, years=(2023, 2024), tenants=1)
        drafts = new_property(connection, org, "Drafts only")
        bare = new_property(connection, org, "Without statements")
        unread = add_owners(connection, org, drafts, label="Draft") + add_owners(connection, org, bare, label="Bare")
        connection.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,
              engine_version,advance_payments_source)
            VALUES (:id,:org,:property,'WEG_JAHRESABRECHNUNG',DATE '2024-01-01',DATE '2024-12-31','draft','m4.0.0','MANUAL')"""),
            {"id": uuid.uuid4(), "org": org, "property": drafts})
        connection.execute(text("""INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,status,
              engine_version) VALUES (:id,:org,:property,2024,DATE '2024-01-01',DATE '2024-12-31','draft','m4.0.0')"""),
            {"id": uuid.uuid4(), "org": org, "property": drafts})
        previous_plan(connection)
        new, old = plan_rows(connection, org), plan_rows(connection, org, PREVIOUS)
        raised = changed(new, old)
        assert raised
        assert all(before < after for before, after in raised.values())
        # What changes is the rows the statements and plans read, and what they require by the dependency rule.
        read = {entity for entity, _ in raised}
        assert "ownership_history" in read and read <= {"ownership_history", "unit", "owner_profile", "person"}
        in_plan = ends(new, "ownership_history")
        assert not {owner["history"] for owner in unread} & set(in_plan)
        assert len(in_plan) == 2 and set(in_plan.values()) == {END_2033}
        assert {before for (entity, _), (before, _after) in raised.items() if entity == "ownership_history"} == {END_2032}


def test_an_organization_without_a_statement_or_plan_plans_exactly_as_before():
    with migrator() as connection:
        org = new_organization(connection)
        add_owners(connection, org, new_property(connection, org, "Owners only"))
        # `letter_template` is retained on its own, so the plan is not empty.
        connection.execute(text("""INSERT INTO letter_template(organization_id,name,subject,body,created_at)
            VALUES (:org,'Retained','Subject','Body',make_timestamptz(2020,5,1,12,0,0,'Europe/Berlin'))"""), {"org": org})
        previous_plan(connection)
        new, old = plan_rows(connection, org), plan_rows(connection, org, PREVIOUS)
        assert new == old
        assert {row[0] for row in new} >= {"letter_template"}
        assert ends(new, "ownership_history") == {}


# ---------------------------------------------------------------------------
# The revision: one function, five pieces, a round trip, nothing else
# ---------------------------------------------------------------------------
def test_the_revision_moves_the_edges_into_the_loop_and_the_downgrade_restores_the_text_of_0245():
    """Four edges move into the loop (the report edge leaves the table of its addressees before it), the ownership edge gets a
    second statement there, and the downgrade restores the text of 0245 exactly, as often as it is applied."""
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        context = Operations.context(MigrationContext.configure(connection))
        context.__enter__()
        try:
            connection.execute(text(importlib.import_module("migrations.versions.0251_settlement_line_unit").patched(
                definition(connection), reverse=True)))
            importlib.import_module(COST_LINK_MODULE).downgrade()
            importlib.import_module(SNAPSHOT_MODULE).downgrade()
            importlib.import_module(CONTENT_MODULE).downgrade()
            head, objects = function(connection), shape(connection)
            assert migration.EDGES_IN_LOOP in head[0]
            assert migration.LOOP_HEAD + migration.EDGES_IN_LOOP in head[0]
            for name, basis, before, moved, in_loop in migration.EDGES:
                assert in_loop in head[0] and before not in head[0] and moved in head[0], name
                # The edge is one statement of the loop that counts what it inserts or raises.
                assert head[0].count(f"'{basis}'") == 1, name
            # The ownership edge of 0147 stays before the loop and the loop has a second statement for it.
            assert migration.OWNERSHIP_BEFORE in head[0] and migration.OWNERSHIP_IN_LOOP in head[0]
            assert head[0].count(f"'{LEGACY_OWNER_NAME}'") == 2
            migration.downgrade()
            parent = function(connection)
            # The text of 0245: every edge before the loop, no second copy; owner, SECURITY DEFINER, volatility, the pinned
            # settings and the grants are the same.
            for name, basis, before, moved, in_loop in migration.EDGES:
                assert before in parent[0] and in_loop not in parent[0] and moved not in parent[0], name
                assert parent[0].count(f"'{basis}'") == 1, name
            assert migration.OWNERSHIP_BEFORE in parent[0] and migration.OWNERSHIP_IN_LOOP not in parent[0]
            assert parent[0].count(f"'{LEGACY_OWNER_NAME}'") == 1
            assert migration.EDGES_IN_LOOP not in parent[0]
            assert parent[1:] == head[1:]
            assert head[1] is True and head[2] == "v"
            assert head[3] == ["search_path=pg_catalog, pg_temp", "row_security=off"]
            assert migration.patched(parent[0]) == head[0]
            assert shape(connection) == objects
            migration.upgrade()
            assert function(connection) == head and shape(connection) == objects
            migration.downgrade()
            assert function(connection) == parent
            migration.upgrade()
            assert function(connection) == head
        finally:
            context.__exit__(None, None, None)


def test_the_upgrade_stops_when_the_function_is_not_the_text_it_expects_or_is_done_already():
    """A plan function that was changed since 0245 is not patched blind, and the upgrade is not applied twice."""
    migration = importlib.import_module(MODULE)
    with migrator() as connection:
        context = Operations.context(MigrationContext.configure(connection))
        context.__enter__()
        try:
            connection.execute(text(importlib.import_module("migrations.versions.0251_settlement_line_unit").patched(
                definition(connection), reverse=True)))
            importlib.import_module(COST_LINK_MODULE).downgrade()
            importlib.import_module(SNAPSHOT_MODULE).downgrade()
            importlib.import_module(CONTENT_MODULE).downgrade()
            with pytest.raises(AssertionError):
                migration.upgrade()
            migration.downgrade()
            changed_text = definition(connection)
            connection.execute(text(changed_text.replace("a semantic edge without a run FK.", "an edge without a run FK.")))
            with pytest.raises(AssertionError):
                migration.upgrade()
            connection.execute(text(changed_text))
            connection.execute(text(changed_text.replace("'ADR-0012: bank evidence of retained cost'", "'ADR-0012: bank evidence'")))
            with pytest.raises(AssertionError):
                migration.upgrade()
            connection.execute(text(changed_text))
            with pytest.raises(AssertionError):
                migration.downgrade()
        finally:
            context.__exit__(None, None, None)
