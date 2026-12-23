"""Issue #1446: a retained statement's and plan's content and receipts follow its final retention end."""
from datetime import date
from importlib import import_module
import re
import uuid

import pytest
from sqlalchemy import text

from tests.test_retention_edges_follow_reader import (
    add_owner, add_plan, add_receipt, add_statement, new_actor, new_organization, new_property,
)
from tests.test_retention_plan_cost import definition, migrator, organization, plan, renamed

END_2032 = date(2032, 12, 31)
END_2033 = date(2033, 12, 31)
END_2034 = date(2034, 12, 31)


def add_payment(connection, org, run, property_id, bank, *, owner=None, tenant=None):
    connection.execute(text("""INSERT INTO payment(organization_id,bank_account_id,property_id,settlement_run_id,
        direction,amount,value_date,payment_type,owner_profile_id,tenant_profile_id,status,created_at)
        VALUES (:org,:bank,:property,:run,'IN',100,DATE '2026-01-10','NACHZAHLUNG',:owner,:tenant,'booked',
          TIMESTAMPTZ '2026-01-10 12:00+01')"""),
        {"org": org, "bank": bank, "property": property_id, "run": run, "owner": owner, "tenant": tenant})


def weg(connection):
    org = new_organization(connection)
    prop = new_property(connection, org, "Statement content")
    owner = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Owner")
    run = add_statement(connection, org, prop, 2024, line_made=date(2025, 3, 15), payload={
        "display_names": {"schema_version": 1, "values": {}},
        "result": {"units": [{"unit_id": str(owner["unit"]), "abrechnungsspitze": "100.00"}]}})
    other = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Another owner")
    connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,
        sort_order,created_at,addressee_owner_profile_id)
        VALUES (:org,:run,'BALANCE','Another owner line',100,2,TIMESTAMPTZ '2025-03-15 12:00+01',:owner)"""), {"org": org, "run": run, "owner": other["owner"]})
    bank, meeting, resolution = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ids = {**owner, "run": run, "bank": bank, "meeting": meeting, "resolution": resolution}
    connection.execute(text("""INSERT INTO bank_account(id,organization_id,property_id,account_type)
        VALUES (:bank,:org,:property,'LAUFEND')"""), ids)
    connection.execute(text("""INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status,created_at)
        VALUES (:meeting,:org,:property,DATE '2025-05-12','Room','ORDENTLICH','HELD',TIMESTAMPTZ '2025-05-12 18:00+02')"""), ids)
    connection.execute(text("""INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result,created_at)
        VALUES (:resolution,:org,:meeting,'Statement approved',1,0,0,'ANGENOMMEN',TIMESTAMPTZ '2025-05-12 18:00+02')"""), ids)
    connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {"org": str(org)})
    connection.execute(text("""INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id)
        VALUES (:run,:org,:resolution)"""), ids)
    connection.execute(text("""INSERT INTO settlement_run_recipient(settlement_run_id,organization_id,unit_id,owner_profile_id,owner_name,amount)
        VALUES (:run,:org,:unit,:owner,'Owner',100)"""), ids)
    actor = new_actor(connection, org)
    add_receipt(connection, org, actor, run, prop, "2025-03-15T12:00:00+01:00")
    return org, run, actor, lambda: add_payment(connection, org, run, prop, bank, owner=owner["owner"])


def tenant(connection):
    org = organization(connection, units=1, years=(2024,), tenants=1)
    run, prop, tenant_id = connection.execute(text("""SELECT id,property_id,tenant_profile_id
        FROM settlement_run WHERE organization_id=:org AND run_type='BK_MIETER'"""), {"org": org}).one()
    bank = connection.scalar(text("SELECT id FROM bank_account WHERE organization_id=:org AND property_id=:prop"), {"org": org, "prop": prop})
    return org, run, None, lambda: add_payment(connection, org, run, prop, bank, tenant=tenant_id)


def report(connection):
    org = new_organization(connection)
    prop = new_property(connection, org, "Report content")
    run = uuid.uuid4()
    connection.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,
        engine_version,advance_payments_source,finalized_at,created_at)
        VALUES (:run,:org,:prop,'VERMOEGENSBERICHT','2024-01-01','2024-12-31','finalized','m4.0.0','MANUAL',
          TIMESTAMPTZ '2025-03-15 12:00+01',TIMESTAMPTZ '2025-03-15 12:00+01')"""), {"run": run, "org": org, "prop": prop})
    connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,sort_order,created_at)
        VALUES (:org,:run,'BALANCE','Balance',100,1,TIMESTAMPTZ '2025-03-15 12:00+01')"""), {"org": org, "run": run})
    actor = new_actor(connection, org)
    return org, run, None, lambda: add_receipt(connection, org, actor, run, prop, "2026-01-10T12:00:00+01:00")


def economic_plan(connection):
    org = new_organization(connection)
    prop = new_property(connection, org, "Plan content")
    owner = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Owner")
    plan_id = add_plan(connection, org, prop, 2024, line_made=date(2023, 12, 15))
    actor = new_actor(connection, org)
    add_receipt(connection, org, actor, plan_id, prop, "2023-12-15T12:00:00+01:00", subject="economic_plan")
    bank = uuid.uuid4()
    connection.execute(text("""INSERT INTO bank_account(id,organization_id,property_id,account_type)
        VALUES (:bank,:org,:prop,'LAUFEND')"""), {"bank": bank, "org": org, "prop": prop})

    def raise_plan():
        run = add_statement(connection, org, prop, 2024, line_made=date(2025, 3, 15), economic_plan_id=plan_id)
        add_payment(connection, org, run, prop, bank, owner=owner["owner"])

    return org, plan_id, actor, raise_plan


# Each reviewed content/evidence pair has a case, including all three readers of statement lines.
CASES = (
    (weg, "settlement_run", "settlement_line", END_2033),
    (tenant, "settlement_run", "settlement_line", END_2033),
    (report, "settlement_run", "settlement_line", END_2033),
    (weg, "settlement_run", "settlement_run_resolution", END_2033),
    (weg, "settlement_run", "settlement_run_recipient", END_2033),
    (weg, "settlement_run", "financial_computation_receipt", END_2033),
    (economic_plan, "economic_plan", "economic_plan_line", END_2032),
    (economic_plan, "economic_plan", "financial_computation_receipt", END_2032),
)


def content_ends(connection, org, root, root_table, child):
    rows = plan(connection, org)
    table_ids = connection.execute(text(f"""SELECT to_jsonb(t) FROM {child} t
        WHERE organization_id=:org AND {root_table}_id=:root"""), {"org": org, "root": root}).scalars().all()
    root_ends = {until for entity, identity, until, _ in rows if entity == root_table and identity["id"] == str(root)}
    child_ends = [until for entity, identity, until, _ in rows if entity == child
                  and any(all(row[k] == v for k, v in identity.items()) for row in table_ids)]
    assert len(child_ends) == len(table_ids) > 0
    return root_ends, set(child_ends)


@pytest.mark.parametrize("fixture,root_table,child,baseline", CASES, ids=[
    f"{fixture.__name__}-{child}" for fixture, _, child, _ in CASES])
def test_content_and_evidence_follow_the_raised_root(fixture, root_table, child, baseline):
    """The receipt's actor follows the statement from 2033 or the plan from 2032 to 2034 via its receipt."""
    with migrator() as connection:
        org, root, actor, raise_root = fixture(connection)
        assert content_ends(connection, org, root, root_table, child) == ({baseline}, {baseline})
        if child == "financial_computation_receipt":
            assert {until for entity, identity, until, _ in plan(connection, org)
                    if entity == "user" and identity["id"] == str(actor)} == {baseline}
        raise_root()
        assert content_ends(connection, org, root, root_table, child) == ({END_2034}, {END_2034})
        if child == "financial_computation_receipt":
            assert {until for entity, identity, until, _ in plan(connection, org)
                    if entity == "user" and identity["id"] == str(actor)} == {END_2034}


# The guard covers foreign-key content and evidence only: a row a statement reads by an ID stored in its snapshot
# is invisible to it (#1451). Reviewed from the live branches of retention_source_until. The excluded cost edge concerns
# two independent roots through invoice/allocation evidence; upward maxima already have FK closure.
REVIEWED_SOURCES = {
    "entity_type='cost_entry'": ({"invoice_document", "document_cost_link"}, {}, "Own invoice dates seed costs; allocation costs follow final invoice ends in 0250"),
    "entity_type='settlement_run' AND item->>'run_type' IN ('BK_MIETER','VERMOEGENSBERICHT')":
        ({"settlement_line"}, {}, "Upward maximum through settlement_line's foreign key"),
    "entity_type='settlement_line'": ({"settlement_run"}, {"settlement_line": {"settlement_run"}}, "Content"),
    "entity_type IN ('settlement_run_resolution','settlement_run_recipient')": (
        {"settlement_run_resolution", "settlement_run"}, {
            "settlement_run_resolution": {"settlement_run"}, "settlement_run_recipient": {"settlement_run"}}, "Content"),
    "entity_type='financial_computation_receipt'": ({"settlement_run", "economic_plan"},
        {"financial_computation_receipt": {"settlement_run", "economic_plan"}}, "Evidence"),
    "entity_type='economic_plan_line'": ({"economic_plan"}, {"economic_plan_line": {"economic_plan"}}, "Content"),
}


def test_every_cross_table_date_seed_is_reviewed_and_each_content_or_evidence_pair_has_a_raised_case():
    with migrator() as connection:
        live_plan = definition(connection)
        source = connection.scalar(text("SELECT pg_get_functiondef('public.retention_source_until(text,jsonb)'::regprocedure)"))
    # Split the actual function at each branch, including any branch added by a later migration.
    branches = re.findall(r"^\s*(?:IF|ELSIF) (.*?) THEN\n(.*?)(?=^\s*(?:ELSIF |ELSE\b|END IF;))",
                          source, flags=re.MULTILINE | re.DOTALL)
    live = {condition: set(re.findall(r"\b(?:FROM|JOIN) public\.(\w+)", body)) for condition, body in branches}
    # Also reject a branch written in a shape the splitter did not recognize.
    assert not re.search(r"\bELSE\b", source, re.I)
    assert len(live) == len(branches) == len(re.findall(r"(?<!END )\b(?:IF|ELSIF)\b", source, re.I))
    assert live == {condition: tables for condition, (tables, _, _) in REVIEWED_SOURCES.items()}
    reviewed_pairs = {(child, root) for _, pairs, _ in REVIEWED_SOURCES.values() for child, roots in pairs.items() for root in roots}
    assert reviewed_pairs == {(child, root) for _, root, child, _ in CASES}
    live_plan = import_module("migrations.versions.0251_settlement_line_unit").patched(live_plan, reverse=True)
    live_plan = import_module("migrations.versions.0250_retention_cost_links_follow_their_invoice").patched(live_plan, reverse=True)
    live_plan = import_module("migrations.versions.0248_retention_snapshot_rows").patched(live_plan, reverse=True)
    inside = live_plan.split("      LOOP\n        changes:=0;", 1)[1].split("EXIT WHEN changes=0;", 1)[0]
    statements = re.findall(r"UPDATE pg_temp\.organization_retention_work AS existing\n(.*?changes:=changes\+altered;)",
                            inside, flags=re.DOTALL)
    pairs = set()
    for statement in statements:
        child = re.search(r"FROM public\.(\w+) c", statement).group(1)
        reader = re.search(r"reader.entity='(\w+)'", statement).group(1)
        assert f"JOIN public.{reader} r" in statement and f"r.id=c.{reader}_id" in statement
        assert "r.organization_id=c.organization_id" in statement and "r.status='finalized'" in statement
        assert "c.organization_id=org" in statement
        assert f"existing.entity='{child}'" in statement
        assert "SET retention_until=reader.retention_until" in statement
        assert "person_until" not in statement
        assert "existing.retention_until<reader.retention_until" in statement
        assert "GET DIAGNOSTICS altered=ROW_COUNT;" in statement
        pairs.add((child, reader))
    assert pairs == reviewed_pairs and len(statements) == len(pairs)


def test_other_readers_and_organizations_keep_their_ends():
    with migrator() as connection:
        org, root, _, raise_root = weg(connection)
        prop = connection.scalar(text("SELECT property_id FROM settlement_run WHERE id=:root"), {"root": root})
        sibling = add_statement(connection, org, prop, 2023, line_made=date(2024, 3, 15))
        unrelated = add_statement(connection, org, new_property(connection, org, "Other property"), 2024,
                                  line_made=date(2025, 3, 15))
        foreign, foreign_root, _, _ = weg(connection)

        def unrelated_ends():
            return [content_ends(connection, tenant_org, reader, "settlement_run", "settlement_line")
                    for tenant_org, reader in [(org, sibling), (org, unrelated), (foreign, foreign_root)]]

        expected = [({END_2032}, {END_2032}), ({END_2033}, {END_2033}), ({END_2033}, {END_2033})]
        assert unrelated_ends() == expected
        raise_root()
        assert unrelated_ends() == expected
        assert not {(kind, str(identity)) for kind, identity, _, _ in plan(connection, org)} & {
            (kind, str(identity)) for kind, identity, _, _ in plan(connection, foreign)}


def test_record_ends_rise_without_spreading_person_deadlines_or_changing_planned_rows():
    migration = import_module("migrations.versions.0247_retention_statement_content")
    with migrator() as connection:
        org, _, _, raise_root = weg(connection)
        raise_root()
        parent = "pg_temp.organization_retention_plan_0246"
        previous = import_module("migrations.versions.0251_settlement_line_unit").patched(
            definition(connection), reverse=True)
        previous = import_module("migrations.versions.0250_retention_cost_links_follow_their_invoice").patched(previous, reverse=True)
        previous = import_module("migrations.versions.0248_retention_snapshot_rows").patched(previous, reverse=True)
        connection.execute(text(renamed(migration.patched(previous, reverse=True), parent)))

        def work(function):
            plan(connection, org, function)
            return {(entity, str(identity)): (until, person_until, legal_basis)
                    for entity, identity, until, person_until, legal_basis in connection.execute(text(
                        "SELECT entity,identity,retention_until,person_until,legal_basis FROM pg_temp.organization_retention_work"))}

        before, after = work(parent), work("public.organization_retention_plan")
        assert before.keys() == after.keys()
        assert {key: facts[1:] for key, facts in before.items()} == {key: facts[1:] for key, facts in after.items()}
        assert all(before[key][0] <= after[key][0] for key in before)
        lines = [key for key in before if key[0] == "settlement_line"]
        assert len(lines) == 2
        assert {before[key][:2] for key in lines} == {(END_2033, END_2033)}
        assert {after[key][:2] for key in lines} == {(END_2034, END_2033)}


@pytest.mark.parametrize("subject", ["settlement_run", "economic_plan"])
def test_a_draft_raised_by_later_evidence_keeps_its_earlier_receipt_end(subject):
    with migrator() as connection:
        org = new_organization(connection)
        prop = new_property(connection, org, "Draft reader")
        root = uuid.uuid4()
        params = {"root": root, "org": org, "prop": prop}
        if subject == "settlement_run":
            connection.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,
                status,engine_version,advance_payments_source)
                VALUES (:root,:org,:prop,'WEG_JAHRESABRECHNUNG','2024-01-01','2024-12-31','draft','m4.0.0','MANUAL')"""), params)
        else:
            connection.execute(text("""INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,
                status,engine_version) VALUES (:root,:org,:prop,2024,'2024-01-01','2024-12-31','draft','m4.0.0')"""), params)
        first_actor, second_actor = new_actor(connection, org), new_actor(connection, org)
        add_receipt(connection, org, first_actor, root, prop, "2024-12-15T12:00:00+01:00", subject=subject)
        add_receipt(connection, org, second_actor, root, prop, "2026-01-10T12:00:00+01:00", subject=subject, revision=2)
        assert content_ends(connection, org, root, subject, "financial_computation_receipt") == (
            {END_2034}, {END_2032, END_2034})
