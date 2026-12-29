"""Inventory of snapshot references used by retained records (#1451).

Only shapes produced by these fixtures and IDs of real organization rows are
visible. This cannot tell when a link-only field acquires a live reader.
"""
from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy import text

from app.engine.payment_record import RecordEntry
from app.engine.snapshot import build_plan_snapshot_payload, build_weg_snapshot_payload
from app.engine.wirtschaftsplan import compute_wirtschaftsplan
from app.services.render_names import freeze_block
from tests.engine import test_golden_plan, test_golden_weg
from tests.engine.weg_support import compute_with_unit_plan, with_unit_plan
from tests.test_frozen_row_ids import _register_entry
from tests.test_retention_edges_follow_reader import add_plan, add_statement, dunning_case, report_case, run_id
from tests import test_retention_snapshot_rows as rows, test_retention_edges_follow_reader as edges
from tests.test_retention_plan_cost import migrator, organization, plan, primary_keys

RUN = "settlement_run.snapshot_payload."
PLAN = "economic_plan.snapshot_payload."
ENTRY = RUN + "inputs.payment_record[]."
TAKEBACK = rows.test_takeback_keeps_storno_original_bank_line_crediting_statement_and_its_content
REFUND = rows.test_a_refund_storno_keeps_the_payments_but_does_not_read_the_charging_statement
LATE = rows.test_late_payment_and_closed_year_follow_the_reader_through_the_chain
VACANCY = rows.test_tenant_statement_keeps_the_vacancy_cost_and_the_other_unit
EDGES = {
    ENTRY + "movement_id": (TAKEBACK, REFUND, LATE),  # P1, P3, P4
    ENTRY + "credited_by[]": (TAKEBACK,),  # P2
    ENTRY + "closed_by": (LATE,),  # P5
    RUN + "vacancy_attribution[].cost_entry_id": (VACANCY,),  # P6
    RUN + "vacancy_attribution[].unit_id": (VACANCY,),  # P7
    RUN + "addressees[].owner_profile_id": (
        edges.test_the_profile_of_the_addressee_of_an_asset_report_raised_by_the_receipt_of_its_computation_is_kept_as_long_as_the_report,),
    "dunning_notice.frozen_display_names.values.owner_profile_ids[]": (
        edges.test_the_profile_of_the_owner_frozen_into_a_unit_notice_raised_by_a_disposition_is_kept_as_long_as_the_notice,),
}
# The refund line reads no charging period. Other IDs identify frozen values,
# or link the reader to data already represented in its own record.
LINKS = {
    RUN + "addressee.lease_agreement_id", RUN + "addressee.tenant_profile_id", RUN + "addressee.unit_id",
    RUN + "inputs.lease_periods[].lease_agreement_id", RUN + "inputs.lease_periods[].tenant_profile_id",
    RUN + "inputs.lease_periods[].unit_id",
    ENTRY + "charged_by[]", ENTRY + "owner_profile_id",
    RUN + "addressees[].unit_id", RUN + "inputs.cost_positions[].cost_entry_id",
    RUN + "inputs.plan_advances[].owner_profile_id", RUN + "inputs.plan_units[].unit_id",
    RUN + "result.blocks[].unit_id", RUN + "result.blocks[].owner_profile_ids[]",
    RUN + "result.blocks[].cost_lines[].cost_entry_id", RUN + "computation[].unit_id",
    RUN + "computation[].cost_entry_id", RUN + "computation[].owner_profile_id",
    RUN + "result.owners[].cost_lines[].cost_entry_id", RUN + "result.units[].unit_id",
    RUN + "result.units[].recipients[].owner_profile_id", PLAN + "result.owners[].unit_id",
} | {prefix + path for prefix in (RUN, PLAN) for path in (
    "display_names.values.owner_names{key}", "property.id", "inputs.units[].id", "inputs.owner_periods[].unit_id",
    "inputs.owner_periods[].owner_profile_id", "result.owners[].owner_profile_id",
)}
EXEMPT = {
    RUN + "reserve_ledger." + path: "P8: optional labels only, owner decision 2026-12-20"
    for path in ("entries[].payment_id", "entries[].cost_entry_id", "entries[].register_entry_id",
                 "entries[].unit_id", "entries[].owner_profile_id", "period_only.taken{key}")
}


def paths(value, path, ids):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ids:
                yield path + "{key}"
                yield from paths(child, path + "{value}", ids)
            else:
                yield from paths(child, f"{path}.{key}", ids)
    elif isinstance(value, list):
        for child in value:
            yield from paths(child, path + "[]", ids)
    elif str(value) in ids:
        yield path


def retained_paths(db, org):
    # Collect target keys even for rows absent from the plan. Restrict the
    # readers themselves to exact plan identities (including composite keys).
    keys = primary_keys(db)
    columns = db.execute(text("""SELECT table_name,column_name,udt_name FROM information_schema.columns
        WHERE table_schema='public' AND (udt_name IN ('json','jsonb','_uuid','uuid') OR column_name='organization_id')
        ORDER BY table_name,column_name""")).all()
    owned = {table for table, column, _ in columns if column == "organization_id"}
    queries = [f'SELECT "{column}"::text FROM public."{table}" WHERE organization_id=:org'
               for table, column, kind in columns
               if table in owned and kind == "uuid" and column in keys.get(table, ())]
    ids = set(db.scalars(text(" UNION ALL ".join(queries)), {"org": org}))
    retained = {row[0] for row in plan(db, org)}
    for table, column, kind in columns:
        if table not in retained or kind not in ("json", "jsonb", "_uuid"):
            continue
        identity = ",".join(f"""'{key}',t."{key}" """ for key in keys[table])
        for value in db.scalars(text(f"""SELECT to_jsonb(t."{column}") FROM public."{table}" t
                JOIN pg_temp.organization_retention_work w ON w.entity=:table
                  AND w.identity=jsonb_build_object({identity})
                WHERE t.organization_id=:org"""), {"org": org, "table": table}):
            yield from paths(value, f"{table}.{column}", ids)


def statement_fixtures(db):
    org = organization(db, units=2, years=(2024,), tenants=1)
    args = {"org": org}
    payments = db.execute(text("""SELECT id,property_id,unit_id,owner_profile_id FROM payment
        WHERE organization_id=:org AND owner_profile_id IS NOT NULL ORDER BY value_date,id"""), args).all()
    first = payments[0]
    prop, owner = first.property_id, first.owner_profile_id
    cost = db.scalar(text("SELECT id FROM cost_entry WHERE organization_id=:org ORDER BY id LIMIT 1"), args)
    register = _register_entry(db, {**args, "property": prop})
    previous = run_id(org, 2024)
    ledger = {"period_only": {"opening_balance": "0.00", "closing_balance": "10.00", "taken": {str(owner): "10.00"}},
              "entries": [{"payment_id": str(first.id), "unit_id": str(first.unit_id),
                           "owner_profile_id": str(owner), "cost_entry_id": str(cost), "register_entry_id": str(register)}]}
    records = (
        RecordEntry(owner, first.id, "HAUSGELD_VORSCHUSS", "taken_back", Decimal(-10), Decimal(-10), credited_by=(previous,)),
        RecordEntry(owner, payments[1].id, "HAUSGELD_VORSCHUSS", "taken_back", Decimal(10), Decimal(10), charged_by=(previous,)),
        RecordEntry(owner, payments[2].id, "HAUSGELD_VORSCHUSS", "carried", Decimal(10), Decimal(10), closed_by=previous),
    )
    # Use the engine's actual snapshot writers with the two owners of the corpus.
    base = test_golden_weg.TestGolden2Abrechnungsspitze()._scenario()
    owners = payments[:2]
    common = dict(property=replace(base.property, id=prop),
                  units=tuple(replace(u, id=p.unit_id) for u, p in zip(base.units, owners, strict=True)),
                  owner_periods=tuple(replace(o, owner_profile_id=p.owner_profile_id, unit_id=p.unit_id)
                                      for o, p in zip(base.owner_periods, owners, strict=True)))
    annual = replace(base, **common, cost_positions=(replace(base.cost_positions[0], cost_entry_id=cost),),
                     plan_advances=tuple(replace(a, owner_profile_id=p.owner_profile_id)
                                         for a, p in zip(base.plan_advances, owners, strict=True)),
                     reserve_ledger=ledger, payment_record=records)
    names = freeze_block({"owner_names": {str(p.owner_profile_id): "Owner" for p in owners}})
    payload = build_weg_snapshot_payload(with_unit_plan(annual), compute_with_unit_plan(annual))
    add_statement(db, org, prop, 2025, payload={**payload, "display_names": names})
    from app.engine.types import WegBlockInput
    from app.engine.unit_account import Block
    grouped = {Block(o.unit_id, o.valid_from): (o.owner_profile_id,) for o in annual.owner_periods}
    amounts = {b: a.plan_advance_total for b, a in zip(grouped, annual.plan_advances, strict=True)}
    blocked = replace(with_unit_plan(annual), engine_version="m4.20.0",
                      blocks=WegBlockInput(amounts, {}, {}, {}, frozenset(), grouped))
    add_statement(db, org, prop, 2026, payload=build_weg_snapshot_payload(blocked, compute_with_unit_plan(blocked)))
    budget = replace(test_golden_plan.TestGolden8PlanMonthlyClean()._scenario(), **common)
    add_plan(db, org, prop, 2025, line_made=date(2024, 12, 1),
             payload={**build_plan_snapshot_payload(budget, compute_wirtschaftsplan(budget)), "display_names": names})
    db.execute(text("""INSERT INTO dunning_notice(organization_id,tenant_profile_id,level,issue_date,due_date,
          principal_amount,fee_amount,total_amount,status,issued_at,issued_by)
        SELECT :org,t.id,1,'2025-01-01','2025-02-01',99,0,99,'issued',now(),u.id
        FROM tenant_profile t JOIN public."user" u ON u.organization_id=t.organization_id
        WHERE t.organization_id=:org"""), args)
    rows.vacancy_case(db, org)
    return org


def test_every_organization_key_in_retained_json_or_uuid_arrays_is_reviewed():
    with migrator() as db:
        orgs = [statement_fixtures(db), report_case(db).org, dunning_case(db, raised=False).org]
        found = {path for org in orgs for path in retained_paths(db, org)}
    reviewed = set(EDGES) | LINKS | set(EXEMPT)
    assert not found - reviewed, sorted(found - reviewed)
    assert not reviewed - found, sorted(reviewed - found)
