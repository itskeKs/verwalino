"""A Wirtschaftsplan of units with equal MEA is calculated and finalized to the cent (#1254), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/economic_plan_equal_shares.feature"))

INPUTS = {"reserve_contribution_total": "0.00"}


@given(parsers.parse("a WEG of {units:d} units of 100 MEA, each with its own owner, and a draft Wirtschaftsplan of {total:d} euros"),
       target_fixture="equal_plan")
def equal_plan(world, seed_data, period_data_cleanup, units, total):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user = str(seed_data["user_a_admin_id"])
    grants = [{"user_id": user, "capabilities": ["read", "prepare", "approve", "export"], "reason": "Synthetic economic plan"}]
    home = create(world, "/api/properties", {
        "name": "WEG Gleichstand", "management_type": "WEG", "mea_denominator": 100 * units,
        "data_audience": {"label": "Gleichstand", "reason": "Synthetic economic plan", "grants": grants},
    }, keyed=True)
    for number in range(1, units + 1):
        unit = create(world, "/api/units", {"property_id": home["id"], "number": f"{number:02}", "usage_type": "WOHNUNG",
                                            "mea": "100", "area": "70"})
        person = create_person(world, "Verwaltung Alpha", f"Gleich-Eigentuemer-{number:02}")
        owner = create(world, "/api/owner-profiles", {"person_id": person.id})
        create(world, "/api/ownership", {"unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"})
    scope = create(world, "/api/accounting-scopes", {"property_id": home["id"], "scope_type": "WEG",
        "label": "WEG Gleichstand", "valid_from": "2026-01-01", "whole_property": True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {"user_id": user,
        "capabilities": ["read", "prepare", "approve", "confirm", "export"], "reason": "Synthetic economic plan"}, keyed=True)
    plan = create(world, "/api/economic-plans", {"property_id": home["id"], "accounting_scope_id": scope["id"],
        "plan_year": 2026, "period_start": "2026-01-01", "period_end": "2026-12-31"})
    inputs = {**INPUTS, "planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": f"{total}.00"}]}
    world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
    return {"id": plan["id"], "inputs": inputs, "units": units}


@when("the manager calculates the Wirtschaftsplan")
def calculate(world, equal_plan):
    answer = world.act("POST", f"/api/economic-plans/{equal_plan['id']}/compute", json=equal_plan["inputs"])
    assert answer.status_code == 200, world.describe_response()
    equal_plan["calculated"] = answer.json()


@when("the manager finalizes the Wirtschaftsplan")
def finalize(world, equal_plan):
    answer = world.act("POST", f"/api/economic-plans/{equal_plan['id']}/finalize", json=equal_plan["inputs"])
    assert answer.status_code == 200, world.describe_response()
    equal_plan["finalized"] = answer.json()


def assert_every_unit_carries(plan, units):
    owners = [line for line in plan["lines"] if line["owner_profile_id"]]
    assert len({line["unit_id"] for line in owners}) == len(owners) == units
    assert [(Decimal(line["planned_amount"]), Decimal(line["monthly_amount"])) for line in owners] == [
        (Decimal("1200.00"), Decimal("100.00"))] * units


@then("every unit carries 1200 euros a year and 100 euros a month")
def calculated_shares(equal_plan):
    assert equal_plan["calculated"]["status"] == "draft"
    assert_every_unit_carries(equal_plan["calculated"], equal_plan["units"])


@then("the finalized Wirtschaftsplan shows every unit with 1200 euros a year and 100 euros a month")
def finalized_shares(world, equal_plan):
    assert equal_plan["finalized"]["status"] == "finalized"
    shown = world.act("GET", f"/api/economic-plans/{equal_plan['id']}")
    assert shown.status_code == 200, world.describe_response()
    assert_every_unit_carries(shown.json(), equal_plan["units"])
