"""Bind features/dunning_principal_recheck.feature: the paid amounts of a draft are read again when it is issued (#973)."""
from datetime import datetime
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import bank_account, rental
from tests.bdd.steps.records import create_bank_account
from tests.bdd.steps.special_levy import rental_without_scope  # noqa: F401
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

# Scopes, accounts and issued notices are immutable: the records of every scenario are released at its end.
pytestmark = pytest.mark.usefixtures("period_data_cleanup")

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_principal_recheck.feature"))

ASK_FOR_A_NEW_DRAFT = "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu."


@given("Sonnenweg 5 has a current account")
def plain_account(world):
    create_bank_account(world, "Verwaltung Alpha", "Mietkonto Sonnenweg", property_id=world.data["plain_property"]["id"])
    world.data["case"] = {"tenant": world.data["plain_tenant"]["id"], "lease": world.data["plain_lease"]["id"],
                          "scope": None, "account": None}


@given("a rental agreement of 700 euros rent in an accounting scope of 2026 with its current account")
def scoped_rental(world, seed_data):
    rental(world, seed_data, advance="0.00")
    account = bank_account(world)
    world.data["case"] = {"tenant": world.data["tenants"][0]["id"], "lease": world.data["leases"][0]["id"],
                          "scope": world.data["scope"]["id"], "account": account["id"]}


def make_draft(world, day, period=("2026-01-01", "2026-01-31")):
    case = world.data["case"]
    body = {"tenant_profile_id": case["tenant"], "lease_agreement_id": case["lease"],
            "period_start": period[0], "period_end": period[1], "reference_date": f"2026-03-{day:02d}"}
    if case["scope"]:
        body["accounting_scope_id"] = case["scope"]
    return world.act("POST", "/api/dunning/tenant", json=body)


@given(parsers.parse("the manager prepared a reminder for January 2026 as of {day:d} March 2026 and did not issue it"))
def prepared_reminder(world, day):
    answer = make_draft(world, day)
    assert answer.status_code == 201, world.describe_response()
    assert answer.json()["principal_amount"] == "700.00", world.describe_response()
    world.data["draft"] = answer.json()


def _day(text):
    return datetime.strptime(text, "%d %B %Y").date().isoformat()


@given(parsers.parse("the manager prepared a reminder from {start} to {end} as of {day:d} March 2026 and did not issue it"))
def prepared_part_month_reminder(world, start, end, day):
    answer = make_draft(world, day, (_day(start), _day(end)))
    assert answer.status_code == 201, world.describe_response()
    world.data["draft"] = answer.json()


@then(parsers.parse("the draft demands {amount} euros"))
def draft_demands(world, amount):
    assert world.data["draft"]["principal_amount"] == amount, world.data["draft"]


@when(parsers.parse("the tenant pays {paid:d} euros of the January rent on {day:d} March 2026"))
def tenant_pays(world, paid, day):
    case = world.data["case"]
    account = case["account"] or world.records[("Verwaltung Alpha", "bank account")].id
    body = {"bank_account_id": account, "tenant_profile_id": case["tenant"], "lease_agreement_id": case["lease"],
            "amount": f"{paid}.00", "direction": "IN", "value_date": f"2026-03-{day:02d}",
            "payment_type": "KALTMIETE", "period_year": 2026, "period_month": 1}
    if case["scope"]:
        body["accounting_scope_id"] = case["scope"]
    created = world.act("POST", "/api/payments", json=body)
    assert created.status_code == 201, world.describe_response()
    assert world.act("POST", f"/api/payments/{created.json()['id']}/book").status_code == 200, world.describe_response()


@when("the manager issues the draft")
def issue_draft(world):
    world.act("POST", f"/api/dunning/{world.data['draft']['id']}/issue")


@then(parsers.parse("the issue is refused because the draft demands {was} euros but only {now} euros of the January rent are open"))
def refused_for_the_paid_amount(world, was, now):
    was, now = (f"{amount.replace('.', ',')} €" for amount in (was, now))
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()["detail"]
    assert detail["code"] == "dunning_principal_changed", detail
    # A draft that stored its period, in a scope or without one, is told nothing about whole months.
    assert detail["message"] == (
        "Die Mahnung stimmt nicht mit dem Mietkonto überein: "
        f"Sie fordert für Kaltmiete 01/2026 {was}, im Mietkonto sind dafür {now} offen. {ASK_FOR_A_NEW_DRAFT}"), detail


@then("the draft is still a draft")
def still_a_draft(world):
    answer = world.look(world.actor, f"/api/dunning/{world.data['draft']['id']}")
    assert answer.json()["status"] == "draft", answer.text


@when(parsers.parse("the manager prepares the reminder again as of {day:d} March 2026"))
def prepare_again(world, day):
    world.data["draft"] = make_draft(world, day).json()


@then(parsers.parse("the new draft demands {amount} euros"))
def new_draft_demands(world, amount):
    assert world.response.status_code == 201, world.describe_response()
    assert world.response.json()["principal_amount"] == amount, world.describe_response()


@then(parsers.parse("the notice is issued with the {amount} euros the draft demanded"))
def issued_as_drafted(world, amount):
    assert world.response.status_code == 200, world.describe_response()
    issued = world.response.json()
    assert (issued["status"], issued["principal_amount"], issued["included_items"]) == (
        "issued", amount, world.data["draft"]["included_items"]), issued
