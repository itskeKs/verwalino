"""A Laufendes Konto needs an IBAN; Rücklage and Kaution accounts do not (#618)."""
import hashlib
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, field
from tests.bdd.steps.browser_setup import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "bank_account_iban.feature"))

REFUSAL = "Ein laufendes Konto braucht eine IBAN."
TYPES = {"Laufendes Konto": "LAUFEND", "Rücklage": "RUECKLAGE"}


def account_body(world, kind, label, iban=None):
    body = {"property_id": world.data["property"]["id"], "account_type": TYPES[kind], "label": label}
    return {**body, "iban": iban} if iban else body


def listed(world):
    answer = world.look(world.actor, f"/api/bank-accounts?property_id={world.data['property']['id']}")
    assert answer.status_code == 200, answer.text
    return answer.json()


@given("a rental property for bank accounts exists", target_fixture="bank_property")
def rental_property(world, period_data_cleanup):
    name = f"Mietobjekt Konten {hashlib.sha256(world.data['scenario'].encode()).hexdigest()[:8]}"
    world.data["property"] = create(world, "/api/properties", {
        "name": name, "management_type": "MIET", "street": "Sonnenweg 5", "zip_code": "12345", "city": "Teststadt",
    })


@when(parsers.parse('the manager saves the Laufendes Konto "{label}" without an IBAN'))
def save_laufend_without_iban(world, label):
    world.act("POST", "/api/bank-accounts", json=account_body(world, "Laufendes Konto", label))


@when(parsers.parse('the manager saves the Laufendes Konto "{label}" with the IBAN "{iban}"'))
def save_laufend_with_iban(world, label, iban):
    answer = world.act("POST", "/api/bank-accounts", json=account_body(world, "Laufendes Konto", label, iban))
    assert answer.status_code == 201, world.describe_response()


@when(parsers.parse('the manager saves the Rücklage account "{label}" without an IBAN'))
def save_reserve_without_iban(world, label):
    answer = world.act("POST", "/api/bank-accounts", json=account_body(world, "Rücklage", label))
    assert answer.status_code == 201, world.describe_response()


@when(parsers.parse('the manager saves the Rücklage account "{label}" with the IBAN "{iban}"'))
def save_reserve_with_iban(world, label, iban):
    answer = world.act("POST", "/api/bank-accounts", json=account_body(world, "Rücklage", label, iban))
    assert answer.status_code == 201, world.describe_response()


@when(parsers.parse('the manager empties the IBAN of the account "{label}"'))
def empty_the_iban(world, label):
    (account,) = [a for a in listed(world) if a["label"] == label]
    world.act("PATCH", f"/api/bank-accounts/{account['id']}", json={"iban": None})


@then("the edit is refused and the manager is told that a Laufendes Konto needs an IBAN")
def edit_refused(world):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()["detail"]["message"] == REFUSAL, world.describe_response()


@then("no account is saved and the manager is told that a Laufendes Konto needs an IBAN")
def laufend_refused(world):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()["detail"]["message"] == REFUSAL, world.describe_response()
    assert listed(world) == []


@then(parsers.parse('the property lists the account "{label}" with the IBAN "{iban}"'))
def lists_with_iban(world, label, iban):
    assert [(a["label"], a["iban"]) for a in listed(world)] == [(label, iban)]


@then(parsers.parse('the property lists the account "{label}" without an IBAN'))
def lists_without_iban(world, label):
    assert [(a["label"], a["iban"]) for a in listed(world)] == [(label, None)]


@when(parsers.parse('the manager saves a new Laufendes Konto "{label}" without an IBAN in the browser at {width:d} pixels'))
@browser_step
async def browser_save_without_iban(browser_world, label, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit("/bankkonten")
    await button(page, "+ Neues Bankkonto").click()
    group = page.get_by_role("group", name="Objekt *", exact=True)
    await group.get_by_label("Objekte durchsuchen").fill(browser_world.world.data["property"]["name"])
    await browser_world.select("Objekt *", browser_world.world.data["property"]["id"], scope=group)
    await field(page, "Bezeichnung *").fill(label)
    await field(page, "Bank").fill("Testbank")
    browser_world.world.data["account_label"] = label
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/bank-accounts")) as pending:
        await button(page, "Speichern").click()
    assert (await pending.value).status == 422


@then("the IBAN field says that a Laufendes Konto needs an IBAN and the other entries stay")
@browser_step
async def browser_iban_refusal(browser_world):
    page = browser_world.page
    iban = field(page, "IBAN *")
    await expect(iban).to_have_accessible_description(REFUSAL)
    await expect(iban).to_have_attribute("aria-invalid", "true")
    await expect(field(page, "Bezeichnung *")).to_have_value(browser_world.world.data["account_label"])
    await expect(field(page, "Bank")).to_have_value("Testbank")
    await expect(page.get_by_role("heading", name="Neues Bankkonto anlegen", exact=True)).to_be_visible()


@when(parsers.parse('the manager enters the IBAN "{iban}" in the browser and saves'))
@browser_step
async def browser_enter_iban(browser_world, iban):
    page = browser_world.page
    await field(page, "IBAN *").fill(iban)
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/bank-accounts")) as pending:
        await button(page, "Speichern").click()
    assert (await pending.value).status == 201


@then(parsers.parse('the Bankkonten list shows "{label}" with the IBAN "{iban}"'))
@browser_step
async def browser_listed(browser_world, label, iban):
    page = browser_world.page
    row = page.get_by_role("row").filter(has=page.get_by_role("cell", name=label, exact=True))
    await expect(row.get_by_role("cell", name=iban, exact=True)).to_be_visible()
