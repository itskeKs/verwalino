"""German amounts in the money forms, through the real browser and API (issue #635).

Expected amounts are the domain's: 4.000,00 and 3.000,00 euros of costs and a reserve of 6.000,00 euros are
13.000 euros, shared 600/1000 and 400/1000 between the two owners. With ``VERWALINO_CAPTURE_DESIGN=1`` each form is
captured at its width for the PR and DESIGN.md; ``VERWALINO_CAPTURE_STATE`` names the state (``after`` unless a run on
the previous frontend says ``before``).
"""
import os
import re
from decimal import Decimal
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import button, field
from tests.bdd.steps.browser_scope_forms import unique
from tests.bdd.steps.browser_setup import create, create_scope, rental
from tests.bdd.steps.records import create_person
from tests.declaration_fixtures import make_text_pdf

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features/german_amount_forms.feature"))


async def capture(page, form, width, card=None):
    """The form at its width: ``card`` limits the picture to one card, otherwise the whole page on a tall viewport."""
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") != "1":
        return
    directory = ROOT / "docs/assets/design/german-amount-forms"
    directory.mkdir(parents=True, exist_ok=True)
    await page.wait_for_load_state("networkidle")
    file = str(directory / f"{form}-{os.environ.get('VERWALINO_CAPTURE_STATE', 'after')}-{width}.png")
    if card is not None:
        await card.screenshot(path=file)
        return
    await page.set_viewport_size({"width": width, "height": 3200})
    try:
        await page.evaluate("() => { window.scrollTo(0, 0); document.querySelectorAll('main').forEach(el => el.scrollTo(0, 0)); }")
        await page.screenshot(path=file)
    finally:
        await page.set_viewport_size({"width": width, "height": 900})


@given("a WEG property whose two owners hold 600 and 400 of 1000 shares", target_fixture="plan")
def two_owner_plan(world, seed_data):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user = str(seed_data["user_a_admin_id"])
    grants = [{"user_id": user, "capabilities": ["read", "prepare", "approve", "export"], "reason": "Synthetic German amounts"}]
    home = create(world, "/api/properties", {
        "name": "WEG Musterweg", "management_type": "WEG", "mea_denominator": 1000,
        "data_audience": {"label": "Musterweg", "reason": "Synthetic German amounts", "grants": grants},
    }, keyed=True)
    for number, mea, name in (("1", "600", "Anna Muster"), ("2", "400", "Bernd Beispiel")):
        unit = create(world, "/api/units", {"property_id": home["id"], "number": number, "usage_type": "WOHNUNG", "mea": mea, "area": "100"})
        owner = create(world, "/api/owner-profiles", {"person_id": create_person(world, "Verwaltung Alpha", name).id})
        create(world, "/api/ownership", {"unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"})
    scope = create(world, "/api/accounting-scopes", {"property_id": home["id"], "scope_type": "WEG", "label": "WEG Musterweg",
        "valid_from": "2025-01-01", "whole_property": True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {"user_id": user,
        "capabilities": ["read", "prepare", "approve", "confirm", "export"], "reason": "Synthetic German amounts"}, keyed=True)
    plan = create(world, "/api/economic-plans", {"property_id": home["id"], "accounting_scope_id": scope["id"],
        "plan_year": 2025, "period_start": "2025-01-01", "period_end": "2025-12-31"})
    categories = {row["code"]: row for row in world.act("GET", "/api/cost-categories").json()}
    return {"id": plan["id"], "categories": [categories["GARTENPFLEGE"], categories["WEG_VERWALTERKOSTEN"]]}


@when(parsers.parse("the manager enters 4.000,00 and 3.000,00 euros of costs and a reserve of 6.000,00 euros and calculates at {width:d} pixels"))
def calculate_plan(browser_world, plan, width):
    b = browser_world

    async def calculate():
        page = b.page
        await page.set_viewport_size({"width": width, "height": 900})
        await b.visit(f"/wirtschaftsplaene/{plan['id']}")
        for number, (category, amount) in enumerate(zip(plan["categories"], ("4.000,00", "3.000,00")), start=1):
            await button(page, "+ Position").click()
            await page.get_by_role("combobox", name=f"Kategorie {number}", exact=True).select_option(category["code"])
            await field(page, f"{category['label']} – Jahresbetrag").fill(amount)
        await field(page, "Rücklagenzuführung (Jahr)").fill("6.000,00")
        await field(page, "Grundlage der Prüfung").fill("Synthetic fixture: complete period records checked")
        await page.get_by_role("checkbox").check()
        try:
            await button(page, "Datengrundlage speichern").click()
            await expect(page.get_by_role("status")).to_contain_text("Prüfung gespeichert.")
            await button(page, "Berechnen").click()
            await expect(page.get_by_role("heading", name="Hausgeld-Vorschüsse je Eigentümer", exact=True)).to_be_visible()
        finally:
            await capture(page, "plan", width)

    b.run(calculate())


@then("the owners' Hausgeld is 7.800,00 and 5.200,00 euros, together the planned 13.000,00 euros")
def plan_hausgeld(browser_world, world, plan):
    b = browser_world

    async def check():
        heading = b.page.get_by_role("heading", name="Hausgeld-Vorschüsse je Eigentümer", exact=True)
        await expect(heading).to_be_visible()
        table = heading.locator("..").locator("table")
        for amount in ("7.800,00 €", "5.200,00 €"):
            await expect(table.get_by_role("cell", name=amount, exact=True)).to_be_visible()
        await expect(field(b.page, "Rücklagenzuführung (Jahr)")).to_have_value("6.000,00")

    b.run(check())
    saved = world.act("GET", f"/api/economic-plans/{plan['id']}")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert sorted(Decimal(line["planned_amount"]) for line in body["lines"] if line["owner_profile_id"]) == [Decimal("5200"), Decimal("7800")]
    assert Decimal(body["reserve_contribution_total"]) == Decimal("6000")


@given("a receipt without a cost item exists", target_fixture="receipt")
def receipt_without_cost(world, seed_data):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user = str(seed_data["user_a_admin_id"])
    home = create(world, "/api/properties", {
        "name": unique(world, "Belegbetrag"), "management_type": "MISCH", "street": "Test 1", "zip_code": "12345", "city": "Test",
    })
    world.data["property"] = home
    world.data["scope"] = create_scope(world, user, unique(world, "Belegbetrag Mietkreis"))
    answer = world.act("POST", "/api/invoice-documents/upload",
                       files={"file": ("rechnung.pdf", make_text_pdf("Rechnung 238,00 EUR"), "application/pdf")})
    assert answer.status_code == 201, world.describe_response()
    category = next(row for row in world.act("GET", "/api/cost-categories").json() if row["code"] == "GRUNDSTEUER")
    return {"id": answer.json()["id"], "category": category}


@when(parsers.parse("the manager creates the cost item from the receipt with a gross amount of 238,00 euros at {width:d} pixels"))
def create_cost_from_receipt(browser_world, receipt, width):
    b = browser_world

    async def create_cost():
        page = b.page
        await page.set_viewport_size({"width": width, "height": 900})
        await b.visit(f"/belege/{receipt['id']}")
        await button(page, "Kostenposition erstellen").click()
        await b.select("Objekt *", b.world.data["property"]["id"])
        await b.select("Kategorie *", receipt["category"]["id"])
        for label, value in (("Rechnungsdatum *", "2026-03-01"), ("Leistungszeitraum von *", "2026-01-01"),
                             ("Leistungszeitraum bis *", "2026-12-31"), ("Bruttobetrag *", "238,00"), ("USt-Satz (%)", "19")):
            await field(page, label).fill(value)
        await b.scope()
        await button(page, "Entwurf erstellen").click()
        await page.wait_for_load_state("networkidle")
        await capture(page, "receipt", width)

    b.run(create_cost())


@then("the cost item is saved with a gross amount of 238 euros and a VAT rate of 19 percent")
def cost_from_receipt(browser_world, world, receipt):
    b = browser_world
    b.run(expect(b.page).to_have_url(re.compile(r"/kosten/[0-9a-f-]+$")))
    cost = world.act("GET", f"/api/cost-entries/{b.page.url.rsplit('/', 1)[-1]}")
    assert cost.status_code == 200, cost.text
    assert (Decimal(cost.json()["gross_amount"]), Decimal(cost.json()["vat_rate"])) == (Decimal("238"), Decimal("19"))


@given(parsers.parse("a rental property with a tenancy of 700 euros rent and 150 euros operating advance"))
def rental_tenancy(world, seed_data):
    rental(world, seed_data)


@when(parsers.parse("the manager opens the tenancy for editing at {width:d} pixels"))
def open_tenancy(browser_world, width):
    b = browser_world

    async def open_form():
        data = b.world.data
        await b.page.set_viewport_size({"width": width, "height": 900})
        await b.visit(f"/objekte/{data['property']['id']}/einheiten/{data['units'][0]['id']}")
        await button(b.page, "Bearbeiten / beenden").click()
        await expect(b.page.get_by_role("heading", name="Mietvertrag bearbeiten / beenden", exact=True)).to_be_visible()
        card = b.page.locator(".card").filter(has=b.page.get_by_role("heading", name="Mietvertrag bearbeiten / beenden", exact=True)).last
        await capture(b.page, "tenancy", width, card)

    b.run(open_form())


@then("the form shows 700,00 and 150,00 euros and saving it without a change leaves the tenancy as it was")
def tenancy_in_german(browser_world, world):
    b = browser_world
    unit_id = world.data["units"][0]["id"]

    async def check():
        for label, value in (("Kaltmiete (EUR) *", "700,00"), ("Betriebskosten-Vorauszahlung (EUR) *", "150,00"),
                             ("Heizkosten-Vorauszahlung (EUR) *", "0,00"), ("Kaution (EUR)", "")):
            await expect(field(b.page, label)).to_have_value(value)
        await button(b.page, "Speichern").click()
        await expect(b.page.get_by_text("Mietvertrag gespeichert.", exact=True)).to_be_visible()

    b.run(check())
    saved = world.act("GET", "/api/leases", params={"unit_id": unit_id})
    assert saved.status_code == 200, saved.text
    (body,) = saved.json()
    assert (Decimal(body["base_rent"]), Decimal(body["advance_payment"]), Decimal(body["heating_advance_payment"]), body["deposit"]) == (
        Decimal("700"), Decimal("150"), Decimal("0"), None)
