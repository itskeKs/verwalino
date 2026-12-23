"""Bind features/dunning_owner_hausgeld_level.feature: one owner with a unit in each of two WEGs, no accounting scope."""
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

MONTHS = {"January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
          "July": 7, "August": 8, "September": 9, "October": 10, "November": 11, "December": 12}


def iso_date(text):
    """'12 March 2026' as 2026-03-12."""
    day, month, year = text.split()
    return f"{int(year):04d}-{MONTHS[month]:02d}-{int(day):02d}"


scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_owner_hausgeld_level.feature"))


@given(parsers.parse(
    "Anna owns a unit in Gartenstraße 5 with a Hausgeld of {first:d} euros a month "
    "and one in Lindenweg 2 with {second:d} euros a month"))
def two_wegs(world, period_data_cleanup, first, second):
    # Owner notices without an Abrechnungskreis exist only in an organization that has none; the records of
    # this scenario are released at its end for the features that follow.
    world.actor = world.administrator_of("Verwaltung Alpha")
    person = world.run(create(world.actor, "/api/persons", {"first_name": "Anna", "last_name": "Hausgeld"}))
    owner = world.run(create(world.actor, "/api/owner-profiles", {"person_id": person["id"]}))
    plans, properties, units = {}, {}, {}
    for name, monthly in (("Gartenstraße 5", first), ("Lindenweg 2", second)):
        prop = world.run(create(world.actor, "/api/properties", {
            "name": name, "management_type": "MISCH", "fiscal_year_start_month": 1, "mea_denominator": 1000}))
        unit = world.run(create(world.actor, "/api/units", {
            "property_id": prop["id"], "number": "1", "usage_type": "WOHNUNG", "area": "70", "mea": "1000"}))
        world.run(create(world.actor, "/api/ownership", {
            "unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"}))
        plan = world.run(create(world.actor, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026}))
        inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten",
                                     "planned_amount": f"{monthly * 12}.00"}], "reserve_contribution_total": "0.00"}
        world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
        answer = world.act("POST", f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
        assert answer.status_code == 200, world.describe_response()
        plans[name] = plan["id"]
        properties[name] = prop["id"]
        units[name] = unit["id"]
    world.data["hausgeld_wegs"] = {"owner": owner, "plans": plans, "properties": properties, "units": units}


def create_notice(world, name, reference_date):
    data = world.data["hausgeld_wegs"]
    response = world.act("POST", "/api/dunning/owner", json={
        "unit_id": data["units"][name], "economic_plan_id": data["plans"][name],
        "period_start": "2026-03-01", "period_end": "2026-03-31", "reference_date": reference_date})
    assert response.status_code == 201, world.describe_response()
    return response.json()


def hold_fee(world, name, amount, level, resolved):
    data = world.data["hausgeld_wegs"]
    return world.act("PUT", f"/api/properties/{data['properties'][name]}/dunning-fees", json={
        "fees": [{"level": level, "amount": amount, "resolved_on": iso_date(resolved)}]})


@given(parsers.parse("the owners of {name} resolved a fee of {amount} euros for level {level:d} on {resolved}"))
def resolved_fee(world, name, amount, level, resolved):
    answer = hold_fee(world, name, amount, level, resolved)
    assert answer.status_code == 200, world.describe_response()


@given(parsers.parse("Anna's unit in {name} was reminded about the Hausgeld of March 2026 as of {reference}"))
def reminded(world, name, reference):
    notice = create_notice(world, name, iso_date(reference))
    issued = world.act("POST", f"/api/dunning/{notice['id']}/issue")
    assert issued.status_code == 200, world.describe_response()


@given(parsers.parse("Anna paid {amount} euros of Hausgeld for March 2026 in {name}"))
def paid(world, name, amount):
    data = world.data["hausgeld_wegs"]
    account = world.run(create(world.actor, "/api/bank-accounts", {
        "property_id": data["properties"][name], "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": f"Hausgeld {name}"}))
    payment = world.run(create(world.actor, "/api/payments", {
        "bank_account_id": account["id"], "direction": "IN", "amount": amount, "value_date": "2026-03-05",
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": data["owner"]["id"],
        "period_year": 2026, "period_month": 3}))
    booked = world.act("POST", f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, world.describe_response()


@when(parsers.parse("the manager creates a notice for Anna's unit in {name} for the Hausgeld of March 2026 as of {reference}"))
def create_march_notice(world, name, reference):
    world.data["notice"] = create_notice(world, name, iso_date(reference))


@when(parsers.parse("the administrator holds a fee of {amount} euros for level {level:d} of {name} resolved on {resolved}"))
def hold_future_fee(world, name, amount, level, resolved):
    world.data["fee_response"] = hold_fee(world, name, amount, level, resolved)


@then(parsers.parse('the held fee is refused with "{message}"'))
def resolution_date_refused(world, message):
    response = world.data["fee_response"]
    assert response.status_code == 422, world.describe_response()
    assert response.json()["detail"] == {
        "code": "weg_dunning_fee_resolved_on",
        "message": message,
    }


@then(parsers.parse("{name} holds no reminder fee"))
def no_held_fee(world, name):
    property_id = world.data["hausgeld_wegs"]["properties"][name]
    response = world.act("GET", f"/api/properties/{property_id}/dunning-fees")
    assert response.status_code == 200, world.describe_response()
    assert response.json() == []


@then(parsers.parse("the notice is a level {level:d} {kind} with {fee} fee and {total} total"))
def notice_level_fee_total(world, level, kind, fee, total):
    notice = world.data["notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (level, fee, total), notice


@then(parsers.parse("the unit account of {name} for March 2026 shows {amount} open"))
def statement_open(world, name, amount):
    data = world.data["hausgeld_wegs"]
    response = world.act("GET", f"/api/payments/mietkonto/unit/{data['units'][name]}", params={
        "period_start": "2026-03-01", "period_end": "2026-03-31", "economic_plan_id": data["plans"][name]})
    assert response.status_code == 200, world.describe_response()
    assert response.json()["balance"] == amount, response.json()


@then("the notice names no fee resolution")
def notice_without_resolution(world):
    assert world.data["notice"]["fee_resolved_on"] is None, world.data["notice"]


@then(parsers.parse("the notice names the fee resolution of {resolved}"))
def notice_with_resolution(world, resolved):
    assert world.data["notice"]["fee_resolved_on"] == iso_date(resolved)
