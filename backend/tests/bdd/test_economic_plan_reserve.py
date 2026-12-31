"""Economic plan creation and finalization through the real browser and API."""
import re
from pathlib import Path

from playwright.async_api import Page, expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import choose, capture_amount_form, expect_date, confirm_in_app, value_cell
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup
from tests.settlement_period_support import finalized_plan, period_property

journeys = Path(__file__).resolve().parents[3] / "features/journeys"
scenarios(str(journeys / "economic_plan_reserve.feature"), str(journeys / "second_economic_plan.feature"))


@given("a property with one owner responsible for the full WEG costs", target_fixture="plan_property")
def plan_property(world, period_data_cleanup):
    world.actor = world.administrator_of("Verwaltung Alpha")
    data = world.run(period_property(world.actor, month=1))
    return data["property"]["id"]


@when(parsers.parse(
    "the manager creates a zero-reserve economic plan and calculates 7200 euros in annual costs at {width:d} pixels"
))
def compute_draft(browser_world, plan_property, width):
    b = browser_world

    async def run():
        page = b.page
        await open_form(b, plan_property, width)
        reserve = page.get_by_label("Rücklagenzuführung (Jahr)", exact=True)
        await capture_amount_form(page, "plan-create", width)
        await expect(reserve).to_have_value("0,00")
        await page.get_by_role("button", name="Anlegen", exact=True).click()
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Entwurf")).to_be_visible()
        await expect(page.get_by_role("row", name="Rücklagenzuführung 0,00 €", exact=True)).to_be_visible()
        await expect(reserve).to_have_value("0,00")
        await calculate_costs(page)

    b.run(run())


@then("the plan shows a 600 euro monthly advance and zero reserve")
def verify_advance(browser_world):
    b = browser_world

    async def run():
        page = b.page
        await expect(value_cell(page, "600,00 €")).to_be_visible()
        await expect(page.get_by_role("row", name="Rücklagenzuführung 0,00 €", exact=True)).to_be_visible()
        await expect(page.get_by_label("Rücklagenzuführung (Jahr)", exact=True)).to_have_value("0,00")

    b.run(run())


async def confirm_basis(page: Page):
    await page.get_by_label("Grundlage der Prüfung", exact=True).fill("Vollständige synthetische Jahresunterlagen geprüft")
    await page.get_by_role("checkbox", name=re.compile("^Alle angezeigten Beträge")).check()
    await page.get_by_role("button", name="Datengrundlage speichern", exact=True).click()
    await expect(page.get_by_text("Prüfung gespeichert.", exact=False)).to_be_visible()


@when("the manager cancels finalization and reopens the draft from the list")
def reopen_plan(browser_world):
    async def run():
        page = browser_world.page
        path = "/wirtschaftsplaene/" + page.url.rsplit("/", 1)[-1]
        await page.get_by_role("button", name="Finalisieren", exact=True).click()
        await confirm_in_app(page, "Finalisieren", accept=False)
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Entwurf")).to_be_visible()
        await page.get_by_role("link", name=re.compile("Alle Wirtschaftspläne")).click()
        await page.get_by_role("link", name="Details", exact=True).and_(page.locator(f'a[href="{path}"]')).click()

    browser_world.run(run())


async def expect_reopened_inputs(page: Page):
    await expect(value_cell(page, "600,00 €")).to_be_visible()
    await expect(page.get_by_role("textbox", name=re.compile(" – Jahresbetrag$"))).to_have_value("7.200,00")
    await expect(page.get_by_label("Rücklagenzuführung (Jahr)", exact=True)).to_have_value("0,00")


@then("the editable annual cost is still 7200 euros and the monthly advance is still 600 euros")
def verify_reopened_inputs(browser_world):
    browser_world.run(expect_reopened_inputs(browser_world.page))


@when("the manager confirms the data basis again and finalizes the plan")
def finalize_reopened_plan(browser_world):
    async def run():
        page = browser_world.page
        await confirm_basis(page)
        await page.get_by_role("button", name="Finalisieren", exact=True).click()
        await confirm_in_app(page, "Finalisieren")
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Finalisiert")).to_be_visible()

    browser_world.run(run())


@then("the saved plan shows a 7200 euro annual advance and a 600 euro monthly advance")
def verify_saved_plan(browser_world):
    async def run():
        page = browser_world.page
        await page.reload()
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Finalisiert")).to_be_visible()
        advance = page.get_by_role("row").filter(has=value_cell(page, "600,00 €"))
        await expect(value_cell(advance, "7.200,00 €")).to_be_visible()

    browser_world.run(run())


async def open_form(b, plan_property, width):
    page = b.page
    await page.set_viewport_size({"width": width, "height": 1000})
    await b.visit("/wirtschaftsplaene")
    await page.get_by_role("button", name="+ Neuer Wirtschaftsplan", exact=True).click()
    await b.select("WEG-Objekt *", plan_property)
    await page.get_by_label("Wirtschaftsjahr *", exact=True).fill("2026")
    await expect_date(page.get_by_label("Zeitraum von *", exact=True), "2026-01-01")


async def calculate_costs(page):
    await page.get_by_role("button", name="+ Position", exact=True).click()
    await choose(page.get_by_role("combobox", name="Kategorie 1", exact=True), "GARTENPFLEGE")
    await page.get_by_role("textbox", name=re.compile(" – Jahresbetrag$")).fill("7200.00")
    await confirm_basis(page)
    await page.get_by_role("button", name="Berechnen", exact=True).click()


@given("a finalized 2026 economic plan for that property", target_fixture="existing_plan")
def existing_plan(world, plan_property):
    return world.run(finalized_plan(world.actor, {"property": {"id": plan_property}}, "2026-01-01", "2026-12-31"))


@when(parsers.parse("the manager opens the 2026 economic plan form at {width:d} pixels"))
def open_second_form(browser_world, plan_property, width):
    browser_world.run(open_form(browser_world, plan_property, width))


@then("the form links the finalized plan and explains how to correct it")
def check_existing_plan(browser_world, existing_plan):
    async def run():
        page = browser_world.page
        await capture_amount_form(page, "existing-plan", page.viewport_size["width"], page.locator("form").filter(
            has=page.get_by_role("button", name="Anlegen", exact=True)))
        link = page.get_by_role("link", name="Wirtschaftsplan 2026 (Finalisiert)")
        await expect(link).to_be_visible()
        await expect(link).to_have_attribute("href", f"/wirtschaftsplaene/{existing_plan['id']}")
        guidance = page.get_by_text("Einen finalisierten Wirtschaftsplan ändern Sie nur über „Korrektur erstellen“.")
        await expect(guidance).to_be_visible()

    browser_world.run(run())


@when("the manager creates another plan anyway, confirms its basis, calculates and tries to finalize")
def try_second_plan(browser_world):
    async def run():
        page = browser_world.page
        await page.get_by_role("button", name="Anlegen", exact=True).click()
        await calculate_costs(page)
        await expect(value_cell(page, "600,00 €")).to_be_visible()
        await page.get_by_role("button", name="Finalisieren", exact=True).click()
        await confirm_in_app(page, "Finalisieren")

    browser_world.run(run())


PERIOD_REFUSAL = ("Fehler: Für diesen Zeitraum ist bereits der Wirtschaftsplan 2026 dieses Objekts finalisiert. "
                  "Änderungen sind nur über eine Korrektur dieses Plans möglich.")


@then("the period refusal names the finalized plan and links it")
def check_period_refusal(browser_world, existing_plan):
    async def run():
        refusal = browser_world.page.get_by_role("alert").filter(has_text=PERIOD_REFUSAL)
        await expect(refusal).to_be_visible()
        link = refusal.get_by_role("link", name="Wirtschaftsplan 2026", exact=True)
        await expect(link).to_have_attribute("href", f"/wirtschaftsplaene/{existing_plan['id']}")

    browser_world.run(run())


@when("the manager follows the link in the refusal")
def follow_refusal_link(browser_world):
    browser_world.run(
        browser_world.page.get_by_role("alert").get_by_role("link", name="Wirtschaftsplan 2026", exact=True).click())


@then("the finalized 2026 economic plan opens without the refusal")
def check_linked_plan(browser_world, existing_plan):
    async def run():
        page = browser_world.page
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Finalisiert")).to_be_visible()
        await expect(page).to_have_url(re.compile(f"/wirtschaftsplaene/{existing_plan['id']}$"))
        await expect(page.get_by_text("Für diesen Zeitraum ist bereits")).to_have_count(0)

    browser_world.run(run())


@then("the second economic plan is still a draft")
def check_second_draft(browser_world):
    async def run():
        page = browser_world.page
        await page.go_back()
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Entwurf")).to_be_visible()

    browser_world.run(run())
