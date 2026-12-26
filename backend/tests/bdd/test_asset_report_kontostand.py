"""The Kontostand of a Vermögensbericht draft after a reload, through the real browser and API (issue #1155).

Expected figures are the manager's own entries: 12.345,67 and -250,00 euros saved for 2025, 0,00 and 7,00 euros saved
for 2024, nothing saved for 2023. With ``VERWALINO_CAPTURE_DESIGN=1`` the form is captured after the reload at its width
for the PR and DESIGN.md; ``VERWALINO_CAPTURE_STATE`` names the state (``after`` unless a run on the previous frontend
says ``before``).
"""
from decimal import Decimal
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, then, when, parsers, scenarios

from tests.bdd.steps.browser_common import button, capture_amount_form as capture, field
from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features/asset_report_kontostand.feature"))

GIRO, RESERVE = "Kontostand · Girokonto", "Kontostand · Rücklagenkonto"


def balances(accounts, giro, reserve):
    return {"bank_balances": [
        {"bank_account_id": accounts["giro"], "label": "Girokonto", "account_type": "LAUFEND", "balance": giro},
        {"bank_account_id": accounts["reserve"], "label": "Rücklagenkonto", "account_type": "RUECKLAGE", "balance": reserve}],
        "receivables": [], "payables": []}


@given("a WEG property with two bank accounts and Vermögensbericht drafts for 2025, 2024 and 2023", target_fixture="reports")
def reports(world, seed_data):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user = str(seed_data["user_a_admin_id"])
    reason = "Synthetic Kontostand after a reload"
    home = create(world, "/api/properties", {
        "name": "WEG Kontostand", "management_type": "WEG", "mea_denominator": 1000,
        "data_audience": {"label": "Kontostand", "reason": reason,
                          "grants": [{"user_id": user, "capabilities": ["read", "prepare", "approve", "export"], "reason": reason}]},
    }, keyed=True)
    for number, mea, name in (("1", "600", "Anna Muster"), ("2", "400", "Bernd Beispiel")):
        unit = create(world, "/api/units", {"property_id": home["id"], "number": number, "usage_type": "WOHNUNG", "mea": mea, "area": "100"})
        owner = create(world, "/api/owner-profiles", {"person_id": create_person(world, "Verwaltung Alpha", name).id})
        create(world, "/api/ownership", {"unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"})
    scope = create(world, "/api/accounting-scopes", {"property_id": home["id"], "scope_type": "WEG", "label": "WEG Kontostand",
        "valid_from": "2020-01-01", "whole_property": True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {"user_id": user,
        "capabilities": ["read", "prepare", "approve", "confirm", "export"], "reason": reason}, keyed=True)
    basis = {"property_id": home["id"], "accounting_scope_id": scope["id"]}
    accounts = {key: create(world, "/api/bank-accounts", {**basis, "account_type": kind, "label": label, **extra})["id"]
                for key, kind, label, extra in (("giro", "LAUFEND", "Girokonto", {"iban": "DE89370400440532013000"}),
                                                ("reserve", "RUECKLAGE", "Rücklagenkonto", {}))}
    drafts = {str(year): create(world, "/api/weg-settlements/asset-reports", {
        **basis, "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})["id"] for year in (2025, 2024, 2023)}
    world.run(attest_fixture(world.actor, "settlement", drafts["2024"], balances(accounts, "0.00", "7.00")))
    return {"drafts": drafts, "accounts": accounts}


async def open_draft(b, reports, year, width=None):
    page = b.page
    if width:
        await page.set_viewport_size({"width": width, "height": 900})
    await b.visit(f"/vermoegensberichte/{reports['drafts'][year]}")
    await expect(field(page, GIRO)).to_be_visible()
    return page


@when(parsers.parse("the manager enters 12.345,67 and -250,00 euros for 2025, saves the Datengrundlage and reloads the page at {width:d} pixels"))
def save_and_reload(browser_world, reports, width):
    b = browser_world

    async def save():
        page = await open_draft(b, reports, "2025", width)
        await field(page, GIRO).fill("12.345,67")
        await field(page, RESERVE).fill("-250,00")
        await field(page, "Grundlage der Prüfung").fill("Synthetic fixture: bank statements checked")
        await page.get_by_role("checkbox").check()
        await button(page, "Datengrundlage speichern").click()
        await expect(page.get_by_role("region", name="Datengrundlage bestätigen").get_by_role("status")).to_contain_text("Prüfung gespeichert.")
        await page.reload()
        await expect(field(page, GIRO)).to_be_visible()
        form = page.locator(".card").filter(has=page.get_by_role("heading", name="Vermögenswerte erfassen", exact=True)).last
        await capture(page, "asset-report-balances", width, form)

    b.run(save())


@then("both accounts show 12.345,67 and -250,00 euros and the draft calculates")
def shown_and_calculated(browser_world, world, reports):
    b = browser_world

    async def check():
        page = b.page
        await expect(field(page, GIRO)).to_have_value("12.345,67")
        await expect(field(page, RESERVE)).to_have_value("-250,00")
        await button(page, "Berechnen").click()
        table = page.get_by_role("heading", name="Vermögensaufstellung", exact=True).locator("..")
        await expect(table).to_be_visible()
        await expect(table.get_by_role("row").filter(has_text="Girokonto")).to_contain_text("12.345,67 €")
        await expect(table.get_by_role("row").filter(has_text="Rücklagenkonto")).to_contain_text("-250,00 €")
        await expect(page.get_by_text("Fehler:")).to_have_count(0)

    b.run(check())
    run = world.act("GET", f"/api/weg-settlements/{reports['drafts']['2025']}")
    assert run.status_code == 200, run.text
    assert sorted(Decimal(line["amount"]) for line in run.json()["lines"] if line["line_type"] == "BANK_BALANCE") == [Decimal("-250.00"), Decimal("12345.67")]


@then("the 2024 draft, saved with 0,00 and 7,00 euros, shows its own balances")
def other_year(browser_world, reports):
    b = browser_world

    async def check():
        page = await open_draft(b, reports, "2024")
        await expect(field(page, GIRO)).to_have_value("0,00")
        await expect(field(page, RESERVE)).to_have_value("7,00")

    b.run(check())


@then("the 2023 draft without a saved balance shows both accounts empty and names the Girokonto when it is calculated")
def unsaved_year(browser_world, reports):
    b = browser_world

    async def check():
        page = await open_draft(b, reports, "2023")
        await expect(field(page, GIRO)).to_have_value("")
        await expect(field(page, RESERVE)).to_have_value("")
        await button(page, "Berechnen").click()
        message = page.get_by_text("Kontostand · Girokonto: Bitte den Kontostand zum Stichtag eingeben, bei einem leeren Konto 0,00.", exact=True)
        await expect(message).to_be_visible()
        await expect(field(page, GIRO)).to_have_attribute("aria-invalid", "true")
        await expect(page.get_by_role("heading", name="Vermögensaufstellung", exact=True)).to_have_count(0)
        form = page.locator(".card").filter(has=page.get_by_role("heading", name="Vermögenswerte erfassen", exact=True)).last
        await capture(page, "asset-report-balances-missing", page.viewport_size["width"], form)

    b.run(check())
