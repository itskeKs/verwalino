"""Bind features/dunning_owner_principal_recheck.feature: the paid amounts of an owner draft are read again when it is issued (#1065)."""
from datetime import date
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from app.services import dunning_service
from tests.bdd.steps.browser_setup import bank_account, create
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create as create_as_actor
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

# Scopes, levies, plans and issued notices are immutable: the records of every scenario are released at its end.
pytestmark = pytest.mark.usefixtures("period_data_cleanup")

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_owner_principal_recheck.feature"))

ASK_FOR_A_NEW_DRAFT = "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu."


def euros(amount):
    """1234.5 as the German sentences write it: 1.234,50 (the amounts of these scenarios have two decimals)."""
    whole, cents = amount.split(".")
    return f"{int(whole):,}".replace(",", ".") + "," + cents


@given(parsers.parse("today is {day:d} March 2026"))
def today_is(monkeypatch, day):
    # A booking without a year is due on 1 January of the year the draft is made in: the scenario needs that year to be 2026.
    class Today(date):
        @classmethod
        def today(cls):
            return date(2026, 3, day)

    monkeypatch.setattr(dunning_service, "date", Today)


@given("Anna owns a unit in Gartenstraße 5 with a Hausgeld of 400 euros a month and no accounting scope")
def unscoped_owner(world):
    # An owner notice without an accounting scope exists only in an organization that has none.
    person = world.run(create_as_actor(world.actor, "/api/persons", {"first_name": "Anna", "last_name": "Hausgeld"}))
    owner = world.run(create_as_actor(world.actor, "/api/owner-profiles", {"person_id": person["id"]}))
    prop = world.run(create_as_actor(world.actor, "/api/properties", {
        "name": "Gartenstraße 5", "management_type": "MISCH", "fiscal_year_start_month": 1, "mea_denominator": 1000}))
    unit = world.run(create_as_actor(world.actor, "/api/units", {
        "property_id": prop["id"], "number": "1", "usage_type": "WOHNUNG", "area": "70", "mea": "1000"}))
    world.run(create_as_actor(world.actor, "/api/ownership", {
        "unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"}))
    plan = world.run(create_as_actor(world.actor, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026}))
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "4800.00"}],
              "reserve_contribution_total": "0.00"}
    world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
    answer = world.act("POST", f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    account = world.run(create_as_actor(world.actor, "/api/bank-accounts", {
        "property_id": prop["id"], "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": "Hausgeld"}))
    world.data["case"] = {"kind": "hausgeld", "owner": owner["id"], "unit": unit["id"], "plan": plan["id"], "account": account["id"],
                          "period": ("2026-03-01", "2026-03-31"), "scope": None}


@given("two roof repair levies of 5000 euros fall due on 5 June and on 25 June 2026")
def two_levies(world):
    for due_date in ("2026-06-05", "2026-06-25"):
        create(world, "/api/special-levies", {
            "property_id": world.data["property"]["id"], "accounting_scope_id": world.data["scope"]["id"],
            "amount": "5000.00", "due_date": due_date, "resolution_id": world.data["levy_resolution"]["id"]})
    world.data["case"] = {"kind": "levy", "owner": world.data["levy_owners"][0]["id"], "unit": world.data["levy_units"][0]["id"],
                          "plan": None,
                          "account": bank_account(world)["id"], "period": ("2026-06-01", "2026-06-30"),
                          "scope": world.data["scope"]["id"]}


def make_draft(world, month, day):
    case = world.data["case"]
    body = {"unit_id": case["unit"], "period_start": case["period"][0], "period_end": case["period"][1],
            "reference_date": f"2026-{month:02d}-{day:02d}"}
    if case["plan"]:
        body["economic_plan_id"] = case["plan"]
    if case["scope"]:
        body["accounting_scope_id"] = case["scope"]
    return world.act("POST", "/api/dunning/owner", json=body)


def prepared(world, month, day):
    answer = make_draft(world, month, day)
    assert answer.status_code == 201, world.describe_response()
    world.data["draft"] = answer.json()


@given(parsers.parse("the manager prepared a notice for Anna's Hausgeld of March 2026 as of {day:d} March 2026 and did not issue it"))
def prepared_hausgeld_notice(world, day):
    prepared(world, 3, day)


@given(parsers.parse("the manager prepared a notice for Anna's June levy arrears as of {day:d} June 2026 and did not issue it"))
def prepared_levy_notice(world, day):
    prepared(world, 6, day)


def book(world, amount, payment_type, value_date, month):
    case = world.data["case"]
    payment = create(world, "/api/payments", {
        "bank_account_id": case["account"], "direction": "IN", "amount": amount, "value_date": value_date,
        "payment_type": payment_type, "owner_profile_id": case["owner"], "period_year": 2026, "period_month": month})
    assert world.act("POST", f"/api/payments/{payment['id']}/book").status_code == 200, world.describe_response()


MONTHS = {"March": 3, "June": 6}


@given(parsers.parse("Anna was refunded {amount:d} euros of the Hausgeld without a period on {day:d} {month} 2026"))
def refunded_without_a_period(world, amount, day, month):
    case = world.data["case"]
    payment = create(world, "/api/payments", {
        "bank_account_id": case["account"], "direction": "OUT", "amount": f"{amount}.00",
        "value_date": f"2026-{MONTHS[month]:02d}-{day:02d}", "payment_type": "HAUSGELD_VORSCHUSS",
        "owner_profile_id": case["owner"]})
    assert world.act("POST", f"/api/payments/{payment['id']}/book").status_code == 200, world.describe_response()


@when(parsers.parse("Anna pays {amount:d} euros of the Hausgeld of March 2026 on {day:d} March 2026"))
def pays_hausgeld(world, amount, day):
    book(world, f"{amount}.00", "HAUSGELD_VORSCHUSS", f"2026-03-{day:02d}", 3)


@when(parsers.parse("Anna pays her {amount:d} euro share of the first levy on {day:d} June 2026"))
def pays_levy(world, amount, day):
    book(world, f"{amount}.00", "SONDERZAHLUNG", f"2026-06-{day:02d}", 6)


@when("the manager issues the draft")
def issue_draft(world):
    world.act("POST", f"/api/dunning/{world.data['draft']['id']}/issue")


def refused_with(world, item, was, now):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()["detail"]
    assert detail["code"] == "dunning_principal_changed", detail
    assert detail["message"] == (
        "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: "
        f"Sie fordert für {item} {euros(was)} €, im Eigentümerkonto sind dafür {euros(now)} € offen. "
        f"{ASK_FOR_A_NEW_DRAFT}"), detail


@then(parsers.parse("the issue is refused because the draft demands {was} euros for the Hausgeld of March 2026 but only {now} euros of it are open"))
def refused_for_hausgeld(world, was, now):
    refused_with(world, "Hausgeldvorschuss 03/2026", was, now)


@then(parsers.parse("the issue is refused because the draft demands {was} euros for the levy due on 5 June 2026 but only {now} euros of it are open"))
def refused_for_levy(world, was, now):
    refused_with(world, "Sonderzahlung 06/2026 (fällig am 05.06.2026)", was, now)


@then("the draft is still a draft")
def still_a_draft(world):
    answer = world.look(world.actor, f"/api/dunning/{world.data['draft']['id']}")
    assert answer.json()["status"] == "draft", answer.text


@when(parsers.parse("the manager prepares the notice again as of {day:d} March 2026"))
def prepare_again_in_march(world, day):
    world.data["draft"] = make_draft(world, 3, day).json()


@when(parsers.parse("the manager prepares the notice again as of {day:d} June 2026"))
def prepare_again_in_june(world, day):
    world.data["draft"] = make_draft(world, 6, day).json()


@then(parsers.parse("the draft demands {amount} euros"))
@then(parsers.parse("the new draft demands {amount} euros"))
def new_draft_demands(world, amount):
    assert world.data["draft"]["principal_amount"] == amount, world.data["draft"]


@then(parsers.parse("the notice is issued with the {amount} euros the draft demanded"))
def issued_as_drafted(world, amount):
    assert world.response.status_code == 200, world.describe_response()
    issued = world.response.json()
    assert (issued["status"], issued["principal_amount"], issued["included_items"]) == (
        "issued", amount, world.data["draft"]["included_items"]), issued
