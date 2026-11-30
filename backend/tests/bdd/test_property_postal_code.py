"""The postal code of a property is five digits; the form refuses anything else at the field (#611)."""
import os
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, field

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features" / "property_postal_code.feature"))

REFUSAL = "PLZ ungültig: Eine Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115."


def listed(world):
    response = world.act("GET", "/api/properties")
    assert response.status_code == 200, world.describe_response()
    return {item["name"]: item["zip_code"] for item in response.json()}


@when(parsers.parse('the manager saves the property "{name}" with the PLZ "{zip_code}"'))
def save_property(world, name, zip_code):
    world.data["property_name"] = name
    world.act("POST", "/api/properties", json={"name": name, "management_type": "MIET", "zip_code": zip_code})


@then(parsers.parse('the property list shows "{name}" with the PLZ "{zip_code}"'))
def lists_with_zip_code(world, name, zip_code):
    assert world.response.status_code == 201, world.describe_response()
    assert listed(world)[name] == zip_code


@then("no property is saved and the manager is told that the PLZ is invalid")
def refused(world):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()["detail"]["message"] == REFUSAL, world.describe_response()
    assert world.data["property_name"] not in listed(world)


@when(parsers.parse('the manager saves a new property "{name}" with the PLZ "{zip_code}" in the browser at {width:d} pixels'))
@browser_step
async def browser_save_property(browser_world, name, zip_code, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit("/objekte")
    await button(page, "+ Neues Objekt").click()
    await field(page, "Name *").fill(name)
    await field(page, "Strasse").fill("Sonnenweg 5")
    await field(page, "PLZ").fill(zip_code)
    await field(page, "Stadt").fill("Teststadt")
    browser_world.world.data["property_name"] = name
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/properties")) as pending:
        await button(page, "Speichern").click()
    status = (await pending.value).status
    await page.wait_for_load_state("networkidle")
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") == "1":
        directory = ROOT / "docs/assets/design/property-postal-code"
        directory.mkdir(parents=True, exist_ok=True)
        if status == 422:
            # After: the open form, scrolled so that the PLZ field and its refusal are in the picture.
            await expect(page.get_by_role("alert").filter(has_text="PLZ ungültig")).to_be_visible()
            await page.get_by_role("heading", name="Neues Objekt anlegen", exact=True).scroll_into_view_if_needed()
            await page.screenshot(path=directory / f"after-{width}.png")
        else:
            # Before: the property was saved with the PLZ as typed; look it up in the paged list.
            await field(page, "Objekte suchen").fill(name)
            await button(page.get_by_role("search"), "Suchen").click()
            await expect(page.get_by_role("link", name=name, exact=True)).to_be_visible()
            await page.screenshot(path=directory / f"before-{width}.png")
    assert status == 422


@then("the PLZ field says that the PLZ is invalid and the other entries stay")
@browser_step
async def browser_refusal(browser_world):
    page = browser_world.page
    plz = field(page, "PLZ")
    await expect(plz).to_have_accessible_description(REFUSAL)
    await expect(plz).to_have_attribute("aria-invalid", "true")
    await expect(plz).to_have_value("abc")
    await expect(field(page, "Name *")).to_have_value(browser_world.world.data["property_name"])
    await expect(field(page, "Strasse")).to_have_value("Sonnenweg 5")
    await expect(field(page, "Stadt")).to_have_value("Teststadt")
    await expect(page.get_by_role("heading", name="Neues Objekt anlegen", exact=True)).to_be_visible()


@when(parsers.parse('the manager enters the PLZ "{zip_code}" in the browser and saves'))
@browser_step
async def browser_enter_zip_code(browser_world, zip_code):
    page = browser_world.page
    await field(page, "PLZ").fill(zip_code)
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/properties")) as pending:
        await button(page, "Speichern").click()
    assert (await pending.value).status == 201


@then(parsers.parse('the Objekte list shows "{name}" with the PLZ "{zip_code}"'))
def browser_listed(browser_world, name, zip_code):
    page = browser_world.page

    async def look():
        await expect(page.get_by_role("heading", name="Neues Objekt anlegen", exact=True)).to_have_count(0)
        # The list is paged by name and the shared database holds many properties: look the new one up.
        await field(page, "Objekte suchen").fill(name)
        await button(page.get_by_role("search"), "Suchen").click()
        await expect(page.get_by_text(f"Sonnenweg 5, {zip_code}, Teststadt").locator("visible=true").first).to_be_visible()

    browser_world.run(look())
    # The API calls of the World run their own loop: never from inside the browser's.
    assert listed(browser_world.world)[name] == zip_code
