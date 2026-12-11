"""A unit's MEA typed with a thousands dot is refused instead of stored a thousand times too small (#1058)."""
import os
from decimal import Decimal
from pathlib import Path

from playwright.async_api import TimeoutError as PlaywrightTimeoutError, expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button
from tests.bdd.steps.browser_setup import create

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features/unit_mea_notation.feature"))
REASON = "Synthetic unit MEA notation"
MEA_LABEL = "MEA (Miteigentumsanteil)"


def told_to_write(typed, whole):
    """The sentence the refusal says, as the user reads it."""
    return f"Der MEA-Anteil „{typed}“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl ohne Punkt: {whole}."


@given(parsers.parse("a WEG property with a confirmed MEA scale of {scale:d}"))
def weg_property(world, seed_data, scale):
    grant = {"user_id": str(seed_data["user_a_admin_id"]), "capabilities": ["read", "prepare", "approve", "export"], "reason": REASON}
    home = create(world, "/api/properties", {
        "name": "Sonnenhof", "management_type": "WEG", "mea_denominator": scale,
        "data_audience": {"label": "Sonnenhof", "reason": REASON, "grants": [grant]},
    }, keyed=True)
    world.data["unit_mea"] = {"property": home}


def unit_body(world, mea):
    return {"property_id": world.data["unit_mea"]["property"]["id"], "number": "1", "usage_type": "WOHNUNG", "mea": mea}


def units(world):
    """The units of the property as the API lists them, without replacing the remembered answer."""
    response = world.look(world.actor, f"/api/units?property_id={world.data['unit_mea']['property']['id']}")
    assert response.status_code == 200, response.text
    return response.json()


@given(parsers.parse("the property has a unit of {mea:d} MEA"))
def unit_of(world, mea):
    world.data["unit_mea"]["unit"] = create(world, "/api/units", unit_body(world, str(mea)))


@when(parsers.parse('the manager adds a unit with the MEA "{typed}"'))
def add_unit(world, typed):
    world.act("POST", "/api/units", json=unit_body(world, typed))


@when(parsers.parse('the manager changes the unit\'s MEA to "{typed}"'))
def change_mea(world, typed):
    world.act("PUT", f"/api/units/{world.data['unit_mea']['unit']['id']}", json={"mea": typed})


@then(parsers.parse('the manager is told to write the MEA "{typed}" as "{whole}"'))
def told(world, typed, whole):
    assert world.response.status_code == 422, world.describe_response()
    detail = world.response.json()["detail"]
    assert detail["code"] == "unit_mea_thousands_dot", world.describe_response()
    assert detail["message"] == told_to_write(typed, whole), detail["message"]


@then("the property has no unit")
def no_unit(world):
    assert units(world) == []


@then(parsers.parse("the unit is stored with the MEA {stored:d}"))
def stored_as(world, stored):
    assert world.response.status_code in (200, 201), world.describe_response()
    assert [Decimal(unit["mea"]) for unit in units(world)] == [Decimal(stored)]


@then(parsers.parse("the unit's MEA stays {mea:d}"))
def mea_stays(world, mea):
    assert [(unit["id"], Decimal(unit["mea"])) for unit in units(world)] == [(world.data["unit_mea"]["unit"]["id"], Decimal(mea))]


# -- the unit form on the property page -----------------------------------------------------------------------


async def capture(page, name, width, anchor=None):
    """Pictures for the pull request: VERWALINO_CAPTURE_UNIT_MEA=before on the old code, =after on the new."""
    phase = os.environ.get("VERWALINO_CAPTURE_UNIT_MEA")
    if phase in ("before", "after"):
        try:
            await page.wait_for_load_state("networkidle", timeout=3000)  # the old code reloads the units after its save
        except PlaywrightTimeoutError:
            pass
        if anchor is not None:
            await anchor.evaluate("element => element.scrollIntoView({block: 'center'})")
        directory = ROOT / "docs/assets/design/unit-mea-notation"
        directory.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(directory / f"{phase}-{name}-{width}.png"))


async def open_property(b, width):
    page, home = b.page, b.world.data["unit_mea"]["property"]
    await page.set_viewport_size({"width": width, "height": 900})
    await b.visit(f"/objekte/{home['id']}")
    await expect(page.get_by_role("heading", name=home["name"], exact=True)).to_be_visible()


def unit_form(b):
    page = b.page
    return page.locator("form").filter(has=page.get_by_label("Nummer *", exact=True))


def outcome(b):
    """What saving shows: the refusal under the MEA field, or, on the old code, the list with the saved unit."""
    return b.page.locator("#unit-mea-error, table.data-table").first


async def save_unit(b, typed):
    b.world.data["unit_mea"]["typed"] = typed
    form = unit_form(b)
    await form.get_by_label(MEA_LABEL, exact=True).fill(typed)
    await button(form, "Speichern").click()


@when(parsers.parse('I add a unit on the property page with the MEA "{typed}" at {width:d} px'))
@browser_step
async def add_on_page(browser_world, typed, width):
    await open_property(browser_world, width)
    await button(browser_world.page, "+ Neue Einheit").click()
    await unit_form(browser_world).get_by_label("Nummer *", exact=True).fill("1")
    await save_unit(browser_world, typed)
    # The old code saves the unit and closes the form; the new code keeps the form open with the refusal.
    await expect(browser_world.page.locator("p.error-text, [role=status]").first).to_be_visible()
    await capture(browser_world.page, "refusal", width, outcome(browser_world))


async def refusal_in_view(b, whole):
    page, typed = b.page, b.world.data["unit_mea"]["typed"]
    field = unit_form(b).get_by_label(MEA_LABEL, exact=True)
    alert = page.get_by_role("alert")
    await expect(alert).to_have_text(told_to_write(typed, whole))
    # The refusal sits with the field, which keeps the typed text; it is not the line above the page.
    await expect(field).to_have_value(typed)
    await expect(field).to_have_attribute("aria-invalid", "true")
    await expect(field).to_have_attribute("aria-describedby", await alert.get_attribute("id"))


@then(parsers.parse('the form refuses the MEA at its field, says to write "{whole}", and nothing is saved'))
def form_refuses_new(browser_world, whole):
    browser_world.run(refusal_in_view(browser_world, whole))
    browser_world.run(expect(browser_world.page.get_by_text("Keine Einheiten vorhanden.", exact=True)).to_be_visible())
    assert units(browser_world.world) == []  # the API is asked outside the browser's loop


@when(parsers.parse('I save the unit with the MEA "{typed}" instead'))
@browser_step
async def save_instead(browser_world, typed):
    await save_unit(browser_world, typed)
    await expect(browser_world.page.get_by_role("status").filter(has_text="Einheit gespeichert.")).to_be_visible()


@then(parsers.parse("the property page lists the unit with the MEA {mea:d}"))
@browser_step
async def lists_unit(browser_world, mea):
    row = browser_world.page.get_by_role("row").filter(has=browser_world.page.get_by_role("link", name="1", exact=True))
    await expect(row).to_have_count(1)
    await expect(row).to_contain_text(f"{mea:,}".replace(",", "."))  # the MEA in German notation, without the stored decimals


@when(parsers.parse("I open the edit form of the unit on the property page at {width:d} px"))
@browser_step
async def open_edit(browser_world, width):
    await open_property(browser_world, width)
    await button(browser_world.page, "Bearbeiten").click()
    field = unit_form(browser_world).get_by_label(MEA_LABEL, exact=True)
    await expect(field).to_be_visible()
    await capture(browser_world.page, "edit", width, field)


@then(parsers.parse('the form shows the MEA "{shown}"'))
@browser_step
async def form_shows(browser_world, shown):
    await expect(unit_form(browser_world).get_by_label(MEA_LABEL, exact=True)).to_have_value(shown)


@when(parsers.parse('I change the MEA to "{typed}" and save the unit'))
@browser_step
async def change_on_page(browser_world, typed):
    await save_unit(browser_world, typed)
    await expect(browser_world.page.locator("p.error-text, [role=status]").first).to_be_visible()
    width = browser_world.page.viewport_size["width"]
    await capture(browser_world.page, "edit-refusal", width, outcome(browser_world))


@then(parsers.parse('the form refuses the MEA at its field, says to write "{whole}", and the unit keeps the MEA {mea:d}'))
def form_refuses_edit(browser_world, whole, mea):
    browser_world.run(refusal_in_view(browser_world, whole))
    assert [Decimal(unit["mea"]) for unit in units(browser_world.world)] == [Decimal(mea)]
