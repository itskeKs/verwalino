"""A person is edited from its detail page with the form and refusals of the person list (#1544)."""
import hashlib
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.report import artifact_directory, attach_artifact
from tests.bdd.steps.browser_common import browser_step, button, field, list_until_visible, value_cell
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_setup import create

scenarios(str(Path(__file__).resolve().parents[3] / "features/person_detail_edit.feature"))

# The checks of the master data walk (features/design/p1.feature) on the three states of the page.
CHECKS = ("frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words "
          "bounds touching textsize codes decimals rhythm keyvalue")
FIRST_NAME, STREET = "Maximiliane-Charlotte", "Straße des siebzehnten Juni am Hohenzollerndamm 123"


@given("a person with a long name and an address that the administrator may edit")
def editable_person(world, seed_data):
    suffix = hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8]
    last_name = f"Hohenlohe-Schillingsfürst-Wartenberg {suffix}"
    person = create(world, "/api/persons", {"first_name": FIRST_NAME, "last_name": last_name, "street": STREET,
                                            "zip_code": "10115", "city": "Berlin"})
    domain = create(world, "/api/person-data-domains", {"person_id": person["id"], "reason_code": "INITIAL_SETUP"}, keyed=True)
    create(world, f"/api/person-data-domains/{domain['id']}/grants", {
        "user_id": str(seed_data["user_a_admin_id"]), "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS",
    }, keyed=True)
    world.data["person"] = person
    world.data["person_name"] = f"{FIRST_NAME} {last_name}"


async def shoot(browser_world, request, name):
    directory = artifact_directory(request.node)
    if directory:
        image = directory / f"{name}-{browser_world.page.viewport_size['width']}.png"
        await browser_world.page.screenshot(path=str(image), full_page=True)
        attach_artifact(request.node, image)


async def passes_design_checks(page):
    failures = await audit(page, CHECKS)
    assert not failures, f"{page.url}\n" + "\n".join(failures)


@when(parsers.parse("the manager opens the person from the list at {width:d} pixels"))
@browser_step
async def open_person(browser_world, width):
    page, name = browser_world.page, browser_world.world.data["person_name"]
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit("/personen")
    link = page.get_by_role("link", name=name, exact=True)
    await list_until_visible(page, link)
    await link.click()
    await expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()


def header_row(page, name):
    return page.get_by_role("heading", name=name, exact=True).locator("xpath=..")


@then(parsers.parse('the header row of the person offers "{label}" and passes the design checks'))
@browser_step
async def header_offers_edit(browser_world, request, label):
    page, name = browser_world.page, browser_world.world.data["person_name"]
    row = header_row(page, name)
    # „Bearbeiten“ comes first, then „Person löschen“, both in the one row with the heading.
    await expect(row.get_by_role("button")).to_have_text([label, "Person löschen"])
    await expect(button(row, label)).to_be_in_viewport()
    await passes_design_checks(page)
    await shoot(browser_world, request, "header")


@when(parsers.parse('the manager changes the street to "{street}" and saves'))
@browser_step
async def change_street(browser_world, request, street):
    page, name = browser_world.page, browser_world.world.data["person_name"]
    await button(header_row(page, name), "Bearbeiten").click()
    await expect(page.get_by_role("heading", name="Person bearbeiten", exact=True)).to_be_visible()
    await expect(field(page, "Straße")).to_have_value(STREET)
    await shoot(browser_world, request, "form")
    await passes_design_checks(page)
    # A low window (a phone, a small laptop): the top of the page alone does not reach down to the saved row.
    width = page.viewport_size["width"]
    await page.set_viewport_size({"width": width, "height": 780 if width < 900 else 640})
    await field(page, "Straße").fill(street)
    async with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith(f"/api/persons/{browser_world.world.data['person']['id']}")) as sent:
        await button(page, "Speichern").click()
    assert (await sent.value).status == 200


@then(parsers.parse('the page shows the street "{street}" and the confirmation with "{close}" and passes the design checks'))
@browser_step
async def street_saved(browser_world, request, street, close):
    page = browser_world.page
    confirmation = page.get_by_role("status").filter(has_text="Person gespeichert.")
    await expect(confirmation).to_be_visible()
    await expect(button(confirmation, close)).to_be_visible()
    await expect(page.get_by_role("heading", name="Person bearbeiten", exact=True)).to_have_count(0)
    # The form was tall: the page is back at the saved values, with the confirmation in view above them.
    await expect(confirmation).to_be_in_viewport(ratio=1)
    row = value_cell(page, street)
    await expect(row).to_be_in_viewport(ratio=1)
    assert await row.evaluate("""cell => {
        const r = cell.getBoundingClientRect();
        return [[r.left + 2, r.top + 2], [r.right - 2, r.bottom - 2]].every(([x, y]) => cell.contains(document.elementFromPoint(x, y)));
    }"""), "the confirmation covers the saved street"
    # The confirmation stands in the content and scrolls with it; the whole card of the saved values starts below it.
    assert await confirmation.evaluate("message => getComputedStyle(message).position") == "static"
    card = page.get_by_role("heading", name="Kontaktdaten", exact=True).locator("xpath=..")
    await page.wait_for_function("([card, message]) => card.getBoundingClientRect().top >= message.getBoundingClientRect().bottom",
                                 arg=[await card.element_handle(), await confirmation.element_handle()])
    await passes_design_checks(page)
    await shoot(browser_world, request, "saved")


@when("the manager opens the form again, empties the last name and saves")
@browser_step
async def empty_last_name(browser_world):
    page, name = browser_world.page, browser_world.world.data["person_name"]
    saved = []
    page.on("request", lambda r: saved.append(r) if r.method == "PUT" else None)
    browser_world.world.data["puts"] = saved
    await button(header_row(page, name), "Bearbeiten").click()
    await field(page, "Nachname *").fill("")
    await button(page, "Speichern").click()


@then("the refusal appears at the last name field and the form passes the design checks")
@browser_step
async def refused(browser_world, request):
    page, data = browser_world.page, browser_world.world.data
    last_name = field(page, "Nachname *")
    await expect(last_name).to_have_attribute("aria-invalid", "true")
    await expect(last_name).to_have_attribute("data-refusal", "Bitte füllen Sie dieses Feld aus.")
    await expect(page.get_by_role("alert").filter(has_text="Bitte füllen Sie dieses Feld aus.")).to_have_count(1)
    await expect(last_name).to_be_focused()
    assert data["puts"] == [], "an empty last name was sent"
    await expect(page.get_by_role("heading", name="Person bearbeiten", exact=True)).to_be_visible()
    # The page still shows the saved person, not the empty entry.
    await expect(value_cell(page, data["person_name"].split(" ", 1)[1])).to_be_visible()
    await expect(last_name).to_have_value("")
    await shoot(browser_world, request, "refused")
    await passes_design_checks(page)


@then("nothing is saved")
def nothing_saved(world):
    response = world.act("GET", f"/api/persons/{world.data['person']['id']}")
    assert response.status_code == 200, world.describe_response()
    assert response.json()["last_name"] == world.data["person_name"].split(" ", 1)[1], response.text
    assert response.json()["street"] == "Lindenweg 12", response.text
