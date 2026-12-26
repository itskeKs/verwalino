"""Deleting a planned meeting together with what was prepared for it (#529)."""
import os
from pathlib import Path

import pytest
from playwright.async_api import expect
from pytest_bdd import given, parsers, scenario, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, confirm_in_app
from tests.bdd.world import target_url
from tests.meeting_helpers import enter_while_planned

ROOT = Path(__file__).resolve().parents[3]
FEATURE = str(ROOT / "features" / "meeting_deletion.feature")

# The register entry of a still planned meeting is older data that the API no longer writes (see
# `enter_while_planned`), so these three scenarios write it with a database connection of their own, which an
# installation reached by VERWALINO_TARGET_URL (the nightly's selfhost leg) does not offer. The others run there.
needs_database = pytest.mark.skipif(
    bool(target_url()),
    reason="needs direct database access for the register entry of a still planned meeting; an external installation offers none")


@needs_database
@scenario(FEATURE, "A meeting with a resolution in the Beschluss-Sammlung is not deleted")
def test_a_meeting_with_a_resolution_in_the_beschlusssammlung_is_not_deleted():
    pass


@needs_database
@scenario(FEATURE, "The page says why a meeting with a resolution in the Beschluss-Sammlung stays at <width> pixels")
def test_the_page_says_why_a_meeting_with_a_resolution_in_the_beschlusssammlung_stays_at_width_pixels():
    pass


scenarios(FEATURE)

ASK = "Versammlung löschen? Nur geplante Versammlungen können gelöscht werden."
REFUSAL_START = "Die Versammlung kann nicht gelöscht werden: Ein Beschluss steht bereits in der Beschluss-Sammlung"


def create(world, path, payload):
    response = world.act("POST", path, json=payload)
    assert response.status_code == 201, world.describe_response()
    return response.json()


def listed(world):
    response = world.act("GET", f"/api/meetings?property_id={world.data['meeting_property']['id']}")
    assert response.status_code == 200, world.describe_response()
    return [meeting["id"] for meeting in response.json()]


@given("Gartenstraße 5 has a planned meeting on 20 November 2027")
def planned_meeting(world):
    prop = create(world, "/api/properties", {"name": "Gartenstraße 5", "management_type": "WEG"})
    meeting = create(world, "/api/meetings", {
        "property_id": prop["id"], "meeting_date": "2027-11-20", "meeting_type": "ORDENTLICH",
        "location": "Gemeinschaftsraum Gartenstraße 5"})
    world.data.update(meeting_property=prop, meeting=meeting)


@given(parsers.parse('the meeting has the agenda item "{title}"'))
def meeting_has_top(world, title):
    meeting = world.data["meeting"]
    create(world, f"/api/meetings/{meeting['id']}/agenda", {"meeting_id": meeting["id"], "title": title})


@given(parsers.parse('the meeting has the resolution "{wording}"'))
def meeting_has_resolution(world, wording):
    world.data["resolution"] = create(world, "/api/meetings/resolutions", {
        "meeting_id": world.data["meeting"]["id"], "wording": wording,
        "votes_yes": 5, "votes_no": 0, "votes_abstain": 0, "result": "ANGENOMMEN"})


@given("that resolution was entered into the Beschluss-Sammlung while the meeting was still planned")
def resolution_registered(world):
    # Older data only: the API refuses the entry of a resolution of a planned meeting.
    enter_while_planned(world.data["resolution"]["id"])


@when("the manager deletes the meeting")
def delete_meeting(world):
    world.act("DELETE", f"/api/meetings/{world.data['meeting']['id']}")


@then("the meeting is no longer listed for Gartenstraße 5")
def meeting_gone(world):
    assert world.response.status_code == 204, world.describe_response()
    assert world.data["meeting"]["id"] not in listed(world)


@then("the manager is told that the meeting stays because a resolution is in the Beschluss-Sammlung")
def meeting_stays_told(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()["detail"]["message"].startswith(REFUSAL_START), world.describe_response()


@then("the meeting is still listed for Gartenstraße 5")
def meeting_still_listed(world):
    assert world.data["meeting"]["id"] in listed(world)


# -- in the browser ------------------------------------------------------------------------------
async def capture(page, width, phase):
    """With VERWALINO_CAPTURE_DESIGN=1 the evidence of DESIGN.md: the page as the manager sees it."""
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") == "1":
        directory = ROOT / "docs/assets/design/meeting-deletion"
        directory.mkdir(parents=True, exist_ok=True)
        # The red box sits at the top of the page, above the part the click scrolled to.
        box = page.get_by_role("alert")
        if await box.count():
            await box.first.scroll_into_view_if_needed()
        await page.screenshot(path=directory / f"{phase}-{width}.png")


@when(parsers.parse("the manager deletes the meeting in the browser at {width:d} pixels"))
@browser_step
async def browser_delete(browser_world, width):
    page = browser_world.page
    meeting = browser_world.world.data["meeting"]["id"]
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit(f"/versammlungen/{meeting}")
    await expect(button(page, "Versammlung löschen")).to_be_visible()
    async with page.expect_response(lambda r: r.request.method == "DELETE" and r.url.endswith(f"/api/meetings/{meeting}")) as pending:
        await button(page, "Versammlung löschen").click()
        dialog = page.get_by_role("dialog")
        asked = [f"{await dialog.get_by_role('heading').inner_text()} {await dialog.locator('p').inner_text()}"]
        await confirm_in_app(page, "Löschen bestätigen")
    browser_world.world.data.update(asked=asked, delete_status=(await pending.value).status, width=width)
    await page.wait_for_load_state("networkidle")


@then("the confirmation names the agenda item and the page shows the meeting list without the meeting")
def browser_deleted(browser_world):
    page, data = browser_world.page, browser_world.world.data

    async def look():
        await capture(page, data["width"], "deleted-" + ("after" if data["delete_status"] == 204 else "before"))
        assert data["asked"] == [f"{ASK} 1 TOP dieser Versammlung wird mit gelöscht."]
        assert data["delete_status"] == 204
        await expect(page).to_have_url(browser_world.session.base_url + "/versammlungen")

    browser_world.run(look())
    # The API calls of the World run their own loop: never from inside the browser's.
    assert browser_world.world.act("GET", f"/api/meetings/{data['meeting']['id']}").status_code == 404


@then("the confirmation names the resolution and the page says in German that the meeting stays")
def browser_refused(browser_world):
    page, data = browser_world.page, browser_world.world.data

    async def look():
        await capture(page, data["width"], "refused-" + ("after" if data["delete_status"] == 409 else "before"))
        assert data["asked"] == [f"{ASK} 1 Beschluss dieser Versammlung wird mit gelöscht."]
        assert data["delete_status"] == 409
        await expect(page.get_by_text(REFUSAL_START)).to_be_visible()

    browser_world.run(look())
    assert data["meeting"]["id"] in listed(browser_world.world)
