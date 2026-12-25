"""A MEA share typed with a thousands dot is refused instead of read as a decimal point (#1037)."""
import os
from decimal import Decimal
from pathlib import Path

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError, expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, fill_date, german_share, value_cell
from tests.bdd.steps.browser_setup import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features/ownership_share_notation.feature"))
pytestmark = pytest.mark.usefixtures("period_data_cleanup")
REASON = "Synthetic MEA share notation"


def offered_readings(whole, decimal):
    """The two readings the refusal offers side by side, as the user reads them."""
    return f"Schreiben Sie {whole}, wenn der Punkt ein Tausenderpunkt ist, oder {decimal} mit Dezimalkomma, wenn er ein Dezimalpunkt ist."


@given(parsers.parse("a WEG unit of {mea:d} MEA and an owner who is not yet assigned to it"))
def unit_and_owner(world, seed_data, mea):
    user = str(seed_data["user_a_admin_id"])
    grant = {"user_id": user, "capabilities": ["read", "prepare", "approve", "export"], "reason": REASON}
    home = create(world, "/api/properties", {
        "name": "Sonnenhof", "management_type": "WEG", "mea_denominator": mea,
        "data_audience": {"label": "Sonnenhof", "reason": REASON, "grants": [grant]},
    }, keyed=True)
    unit = create(world, "/api/units", {"property_id": home["id"], "number": "1", "usage_type": "WOHNUNG",
                                        "area": "70", "mea": str(mea)})
    person = create(world, "/api/persons", {"first_name": "Anna", "last_name": "Eigentümerin"})
    domain = create(world, "/api/person-data-domains", {"person_id": person["id"], "reason_code": "INITIAL_SETUP"}, keyed=True)
    create(world, f"/api/person-data-domains/{domain['id']}/grants", {
        "user_id": user, "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS",
    }, keyed=True)
    owner = create(world, "/api/owner-profiles", {"person_id": person["id"]})
    world.data["share"] = {"property": home, "unit": unit, "owner": owner}


def ownership_body(world, typed):
    state = world.data["share"]
    return {"unit_id": state["unit"]["id"], "owner_profile_id": state["owner"]["id"],
            "valid_from": "2020-01-01", "mea_share": typed}


def entries(world):
    """The ownership rows of the unit as the API lists them, without replacing the remembered answer."""
    response = world.look(world.actor, f"/api/ownership?unit_id={world.data['share']['unit']['id']}")
    assert response.status_code == 200, response.text
    return response.json()


@given(parsers.parse("the owner is assigned to the unit from 1 January 2020 with a MEA share of {share}"))
def owner_assigned(world, share):
    world.data["share"]["entry"] = create(world, "/api/ownership", ownership_body(world, share))


@when(parsers.parse('the manager assigns the owner to the unit from 1 January 2020 with the MEA share "{typed}"'))
def assign(world, typed):
    world.data["share"]["typed"] = typed
    world.act("POST", "/api/ownership", json=ownership_body(world, typed))


@when(parsers.parse('the manager corrects the entry to the MEA share "{typed}"'))
def correct(world, typed):
    entry = world.data["share"]["entry"]
    world.data["share"]["typed"] = typed
    world.act("POST", f"/api/ownership/{entry['id']}/correction",
              json={"valid_from": entry["valid_from"], "mea_share": typed})


@then(parsers.parse('the manager is offered the whole number "{whole}" and the decimal "{decimal}" for the MEA share'))
def offered_both_readings(world, whole, decimal):
    assert world.response.status_code == 422, world.describe_response()
    detail = world.response.json()["detail"]
    code = "ownership_correction_share" if world.call.endswith("/correction") else "ownership_share"
    assert detail["code"] == code, world.describe_response()
    message = detail["message"]
    assert message.startswith(f"Der MEA-Anteil „{world.data['share']['typed']}“ ist nicht eindeutig. "), message
    assert offered_readings(whole, decimal) in message and "zum Beispiel" not in message, message


@then("the unit has no owner")
def no_owner(world):
    assert entries(world) == []


@then(parsers.parse("the owner's MEA share is stored as {stored}"))
def stored_as(world, stored):
    assert world.response.status_code == 201, world.describe_response()
    assert [Decimal(row["mea_share"]) for row in entries(world)] == [Decimal(stored)]


@then(parsers.parse("the owner's MEA share stays {share:d} and the entry is not corrected"))
def share_stays(world, share):
    rows = entries(world)
    assert [(row["id"], Decimal(row["mea_share"]), row["corrected_at"]) for row in rows] == [
        (world.data["share"]["entry"]["id"], Decimal(share), None)]


# -- the unit page ------------------------------------------------------------------------------------------


async def capture(page, name, width, anchor=None):
    """Pictures for the pull request: VERWALINO_CAPTURE_OWNERSHIP_SHARE=before on the old code, =after on the new."""
    phase = os.environ.get("VERWALINO_CAPTURE_OWNERSHIP_SHARE")
    if phase in ("before", "after"):
        try:
            await page.wait_for_load_state("networkidle", timeout=3000)  # the old code reloads the history after its save
        except PlaywrightTimeoutError:
            pass
        if anchor is not None:
            await anchor.evaluate("element => element.scrollIntoView({block: 'start'})")
        directory = ROOT / "docs/assets/design/ownership-share-notation"
        directory.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(directory / f"{phase}-{name}-{width}.png"))


async def open_unit(b, width):
    page, state = b.page, b.world.data["share"]
    await page.set_viewport_size({"width": width, "height": 900})
    await b.visit(f"/objekte/{state['property']['id']}/einheiten/{state['unit']['id']}")
    heading = page.get_by_role("heading", name="Eigentümer-Historie", exact=True)
    await expect(heading).to_be_visible()
    return heading


async def owner_form(b):
    page = b.page
    return page.locator("form").filter(has=page.get_by_role("combobox", name="Eigentümer *", exact=True))


async def save_owner(b, typed):
    form = await owner_form(b)
    await b.select("Eigentümer *", b.world.data["share"]["owner"]["id"], form)
    await fill_date(form.get_by_label("Gültig ab *", exact=True), "2020-01-01")
    await form.get_by_label("MEA-Anteil", exact=True).fill(typed)
    await button(form, "Speichern").click()


@when(parsers.parse('I assign the owner on the unit page with the MEA share "{typed}" at {width:d} px'))
@browser_step
async def assign_on_page(browser_world, typed, width):
    heading = await open_unit(browser_world, width)
    await button(browser_world.page, "+ Eigentum").click()
    await save_owner(browser_world, typed)
    # The old code saves the entry and closes the form; the new code keeps the form open with the refusal.
    await expect(browser_world.page.locator("[role=alert], [role=status]").first).to_be_visible()
    await capture(browser_world.page, "refusal", width, heading)


async def refusal_in_view(browser_world, whole, decimal):
    page = browser_world.page
    await expect(page.get_by_role("alert").filter(has_text=offered_readings(whole, decimal))).to_be_visible()
    await expect((await owner_form(browser_world)).get_by_label("MEA-Anteil", exact=True)).to_have_value("1.000")
    await expect(page.get_by_text("Keine Eigentumshistorie vorhanden.", exact=True)).to_be_visible()


@then(parsers.parse('the form refuses the share, offers the whole number "{whole}" and the decimal "{decimal}", and nothing is saved'))
def form_refuses(browser_world, whole, decimal):
    browser_world.run(refusal_in_view(browser_world, whole, decimal))
    assert entries(browser_world.world) == []  # the API is asked outside the browser's loop


@when(parsers.parse('I assign the owner with the MEA share "{typed}" instead'))
@browser_step
async def assign_instead(browser_world, typed):
    await save_owner(browser_world, typed)
    await expect(browser_world.page.get_by_role("status").filter(has_text="Eigentum gespeichert.")).to_be_visible()


@then(parsers.parse("the unit page lists the entry with the MEA share {share:d}"))
@browser_step
async def lists_entry(browser_world, share):
    row = browser_world.page.get_by_role("row").filter(has_text="Eigentümerin")
    await expect(row).to_have_count(1)
    await expect(value_cell(row, german_share(share))).to_be_visible()


@when(parsers.parse("I open the correction of the entry on the unit page at {width:d} px"))
@browser_step
async def open_correction(browser_world, width):
    await open_unit(browser_world, width)
    await button(browser_world.page, "Korrigieren").click()
    await expect(browser_world.page.get_by_role("dialog", name="Eintrag korrigieren", exact=True)).to_be_visible()
    await capture(browser_world.page, "correction", width)


@then(parsers.parse('the correction shows the MEA share "{shown}"'))
@browser_step
async def correction_shows(browser_world, shown):
    dialog = browser_world.page.get_by_role("dialog", name="Eintrag korrigieren", exact=True)
    await expect(dialog.get_by_label("MEA-Anteil", exact=True)).to_have_value(shown)


@when("I move the start of the entry to 1 February 2020 and save the correction")
@browser_step
async def save_correction(browser_world):
    dialog = browser_world.page.get_by_role("dialog", name="Eintrag korrigieren", exact=True)
    await fill_date(dialog.get_by_label("Eigentum ab", exact=True), "2020-02-01")
    await button(dialog, "Korrigierten Eintrag speichern").click()
    await expect(browser_world.page.get_by_role("status").filter(has_text="Eintrag korrigiert.")).to_be_visible()


async def corrected_row_in_view(browser_world, share):
    row = browser_world.page.get_by_role("row").filter(has_text="01.02.2020")
    await expect(row).to_have_count(1)
    await expect(value_cell(row, german_share(share))).to_be_visible()


@then(parsers.parse("the unit page lists the corrected entry from 01.02.2020 with the MEA share {share:g}"))
def lists_corrected(browser_world, share):
    share = Decimal(str(share))
    browser_world.run(corrected_row_in_view(browser_world, share))
    assert sorted((row["valid_from"], Decimal(row["mea_share"]), row["corrected_at"] is not None) for row in entries(browser_world.world)) == [
        ("2020-01-01", share, True), ("2020-02-01", share, False)]
