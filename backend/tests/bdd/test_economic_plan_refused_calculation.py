"""A refused calculation leaves no Hausgeld on the Wirtschaftsplan: the real page at desktop width and 360 px."""
import os
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import choose, confirm_in_app
from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person

scenarios(str(Path(__file__).resolve().parents[3] / "features/economic_plan_refused_calculation.feature"))

OWNER_TABLE = "Hausgeld-Vorschüsse je Eigentümer"
COST_TABLE = "Geplante Kosten (berechnet)"
REASON = "Synthetic fixture: complete period records checked"


@given("Bernd and Carla own unit 1 with shares of 50 and 50 and Anna owns unit 2, both of 500 MEA, "
       "with a draft Wirtschaftsplan of 12000 euros", target_fixture="refused_plan")
def refused_plan(world, seed_data):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user = str(seed_data["user_a_admin_id"])
    grants = [{"user_id": user, "capabilities": ["read", "prepare", "approve", "export"],
               "reason": "Synthetic economic plan"}]
    home = create(world, "/api/properties", {
        "name": "WEG Birkenweg 7", "management_type": "WEG", "mea_denominator": 1000,
        "data_audience": {"label": "Birkenweg", "reason": "Synthetic economic plan", "grants": grants},
    }, keyed=True)
    units = {number: create(world, "/api/units", {"property_id": home["id"], "number": number,
        "usage_type": "WOHNUNG", "mea": "500", "area": "100"}) for number in ("1", "2")}
    owners, entries = {}, {}
    for name, number, share in (("Anna Alt", "2", None), ("Bernd Bunt", "1", "50"), ("Carla Clever", "1", "50")):
        person = create_person(world, "Verwaltung Alpha", name)
        owner = create(world, "/api/owner-profiles", {"person_id": person.id})
        body = {"unit_id": units[number]["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"}
        entries[name.split()[0]] = create(world, "/api/ownership", {**body, "mea_share": share} if share else body)
        owners[name.split()[0]] = owner["id"]
    scope = create(world, "/api/accounting-scopes", {"property_id": home["id"], "scope_type": "WEG",
        "label": "WEG Birkenweg", "valid_from": "2026-01-01", "whole_property": True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {"user_id": user,
        "capabilities": ["read", "prepare", "approve", "confirm", "export"], "reason": "Synthetic economic plan"}, keyed=True)
    plan = create(world, "/api/economic-plans", {"property_id": home["id"], "accounting_scope_id": scope["id"],
        "plan_year": 2026, "period_start": "2026-01-01", "period_end": "2026-12-31"})
    category = next(row for row in world.act("GET", "/api/cost-categories").json() if row["code"] == "GRUNDSTEUER")
    return {"id": plan["id"], "category": category, "entries": entries, "owners": owners, "opened": False}


async def attest(page):
    """Confirm the data basis on the page: a reload empties the form, and a corrected share asks for a new check."""
    # Not by label: once filled, the label's name includes the text of its field.
    await page.locator("section[aria-label='Datengrundlage bestätigen'] textarea").fill(REASON)
    await page.get_by_role("checkbox").check()
    async with page.expect_response(lambda r: r.url.endswith("/api/financial-input-coverage") and r.request.method == "POST") as saved:
        await page.get_by_role("button", name="Datengrundlage speichern", exact=True).click()
    assert (await saved.value).status == 201
    await expect(page.get_by_role("status").filter(has_text="Prüfung gespeichert.")).to_be_visible()


async def calculate(b, w):
    page = b.page
    if not w["opened"]:
        await page.set_viewport_size({"width": 1280, "height": 720})
        await b.visit(f"/wirtschaftsplaene/{w['id']}")
        await page.get_by_role("button", name="+ Position", exact=True).click()
        await choose(page.get_by_role("combobox", name="Kategorie 1", exact=True), w["category"]["code"])
        await page.get_by_label(f"{w['category']['label']} – Jahresbetrag", exact=True).fill("12000.00")
        await page.get_by_label("Rücklagenzuführung (Jahr)", exact=True).fill("0.00")
        w["opened"] = True
    await attest(page)
    await page.get_by_role("button", name="Berechnen", exact=True).click()


@when("I calculate the Wirtschaftsplan in the browser")
def calculate_plan(browser_world, refused_plan):
    browser_world.run(calculate(browser_world, refused_plan))


@when(parsers.parse("Carla's share of unit 1 is corrected to {share} and I calculate the Wirtschaftsplan in the browser"))
def correct_share_and_calculate(browser_world, world, refused_plan, share):
    entry = refused_plan["entries"]["Carla"]
    response = world.act("POST", f"/api/ownership/{entry['id']}/correction",
                         json={"valid_from": entry["valid_from"], "mea_share": share})
    assert response.status_code == 201, response.text
    refused_plan["entries"]["Carla"] = response.json()
    browser_world.run(calculate(browser_world, refused_plan))


@then("Bernd and Carla show a monthly Hausgeld of 250,00 euros each")
def monthly_hausgeld(browser_world, refused_plan):
    page = browser_world.page

    async def check():
        table = page.get_by_role("heading", name=OWNER_TABLE, exact=True).locator("..").locator("table")
        await expect(table).to_be_visible()
        for name in ("Bernd Bunt", "Carla Clever"):
            row = table.locator("tbody tr").filter(has_text=name)
            await expect(row).to_have_count(1)
            await expect(row).to_contain_text("250,00 €")
        await expect(page.get_by_role("alert").filter(has_text="Einheit 1")).to_have_count(0)

    browser_world.run(check())


async def capture(page, name, width):
    """Screenshots for the pull request and DESIGN.md: VERWALINO_CAPTURE_REFUSED_PLAN=before|after."""
    phase = os.environ.get("VERWALINO_CAPTURE_REFUSED_PLAN")
    if phase in ("before", "after"):
        directory = Path(__file__).resolve().parents[3] / "docs/assets/design/economic-plan-refused-calculation"
        directory.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(directory / f"{name}-{phase}-{width}.png"), animations="disabled")


@then("the refusal naming unit 1 and the sum 80 is in view and no Hausgeld is shown, "
      "also after loading the page again, on desktop and phone")
def refusal_in_view_and_no_hausgeld(browser_world, refused_plan):
    b, w = browser_world, refused_plan
    page = b.page
    failures, console_errors = [], []

    async def banner_state():
        banner = page.get_by_role("alert").filter(has_text="Einheit 1").first
        await expect(banner).to_contain_text("Einheit 1")
        await expect(banner).to_contain_text("zusammen 80 statt 1 oder 100")
        return await banner.evaluate("""el => {
            const box = el.getBoundingClientRect(), main = document.querySelector('main').getBoundingClientRect();
            return {inView: box.height > 0 && box.top >= main.top - 1 && box.bottom <= main.bottom + 1
                && box.bottom <= innerHeight, top: box.top, bottom: box.bottom, main: [main.top, main.bottom]};
        }""")

    async def amounts_shown():
        return (await page.get_by_role("heading", name=OWNER_TABLE, exact=True).count()
                + await page.get_by_role("heading", name=COST_TABLE, exact=True).count()
                + await page.get_by_text("250,00 €").count())

    async def check(width):
        await page.set_viewport_size({"width": width, "height": 720})
        if width == 360:
            await page.wait_for_function("() => { const aside = document.querySelector('aside'); return !aside || aside.getBoundingClientRect().right <= 0; }")
            await attest(page)
            await page.get_by_role("button", name="Berechnen", exact=True).click()
        state = await banner_state()
        # The button that raised the refusal sits below the message; the page has to bring the message into view.
        await capture(page, "refused", width)
        if not state["inView"]:
            failures.append(f"{width}: the refusal is out of view: {state}")
        if await amounts_shown():
            failures.append(f"{width}: Hausgeld of the earlier calculation is still shown under the refusal")
        # The earlier amounts, if any, sit below the buttons.
        await page.locator("main").evaluate("el => { el.scrollTop = el.scrollHeight; }")
        await capture(page, "refused-below", width)
        await page.reload()
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026", exact=False)).to_be_visible()
        # The stored amount is pre-filled in German notation (#635), not as the API decimal 12000.00.
        await expect(page.get_by_label(f"{w['category']['label']} – Jahresbetrag", exact=True)).to_have_value("12.000,00")
        await capture(page, "reloaded", width)
        if await amounts_shown():
            failures.append(f"{width}: Hausgeld of the earlier calculation is shown after loading the page again")
        geometry = await page.locator("main").evaluate("el => ({width: el.clientWidth, content: el.scrollWidth})")
        if geometry["content"] > geometry["width"]:
            failures.append(f"{width}: main content overflows: {geometry}")
        # "Finalisieren" runs the same calculation: its refusal is in view too and freezes nothing.
        await page.get_by_role("button", name="Finalisieren", exact=True).click()
        await confirm_in_app(page, "Finalisieren")
        state = await banner_state()
        if not state["inView"]:
            failures.append(f"{width}: the refusal of Finalisieren is out of view: {state}")
        if await amounts_shown():
            failures.append(f"{width}: Hausgeld is shown under the refusal of Finalisieren")
        await expect(page.get_by_role("heading", name="Wirtschaftsplan 2026 Entwurf", exact=True)).to_be_visible()

    async def run_all():
        # The browser logs every refused request (HTTP 422) as an error; any other one is a failure.
        page.on("console", lambda message: console_errors.append(message.text)
                if message.type == "error" and "status of 422" not in message.text else None)
        for width in (1280, 360):
            await check(width)

    b.run(run_all())
    assert not failures, "\n".join(failures)
    assert not console_errors and not b.errors, (console_errors, b.errors)
