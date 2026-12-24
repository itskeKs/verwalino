"""The Eigentümer-Historie shows a corrected entry at once, without a reload of the unit page (#1232)."""
from pathlib import Path

import pytest
from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, fill_date, german_share, value_cell
from tests.bdd.steps.browser_setup import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features/ownership_correction_list.feature"))
pytestmark = pytest.mark.usefixtures("period_data_cleanup")
REASON = "Synthetic ownership correction list"


def assign_owner(world, seed_data, share):
    user = str(seed_data["user_a_admin_id"])
    grant = {"user_id": user, "capabilities": ["read", "prepare", "approve", "export"], "reason": REASON}
    home = create(world, "/api/properties", {
        "name": "Sonnenhof", "management_type": "WEG", "mea_denominator": 1000,
        "data_audience": {"label": "Sonnenhof", "reason": REASON, "grants": [grant]},
    }, keyed=True)
    unit = create(world, "/api/units", {"property_id": home["id"], "number": "1", "usage_type": "WOHNUNG",
                                        "area": "70", "mea": "1000"})
    person = create(world, "/api/persons", {"first_name": "Anna", "last_name": "Eigentümerin"})
    domain = create(world, "/api/person-data-domains", {"person_id": person["id"], "reason_code": "INITIAL_SETUP"}, keyed=True)
    create(world, f"/api/person-data-domains/{domain['id']}/grants", {
        "user_id": user, "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS",
    }, keyed=True)
    owner = create(world, "/api/owner-profiles", {"person_id": person["id"]})
    body = {"unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"}
    create(world, "/api/ownership", {**body, "mea_share": share} if share else body)
    world.data["history"] = {"property": home, "unit": unit}


@given(parsers.parse("a WEG unit whose owner is assigned from 1 January 2020 with a MEA share of {share:d}"))
def unit_with_share(world, seed_data, share):
    assign_owner(world, seed_data, str(share))


@given("a WEG unit whose owner is assigned from 1 January 2020 without a MEA share")
def unit_without_share(world, seed_data):
    assign_owner(world, seed_data, None)


def history_rows(page):
    """The entries of the unit's history as the page lists them."""
    return page.get_by_role("row").filter(has_text="Eigentümerin")


def with_share(rows, share):
    """The rows whose MEA-Anteil cell reads the share as the history table writes it (`formatMeaShare`)."""
    return rows.filter(has=value_cell(rows.page, german_share(share)))


async def open_unit(b, width):
    page, state = b.page, b.world.data["history"]
    await page.set_viewport_size({"width": width, "height": 900})
    await b.visit(f"/objekte/{state['property']['id']}/einheiten/{state['unit']['id']}")
    await expect(history_rows(page)).to_have_count(1)
    await page.evaluate("window.keptPage = true")  # a reload or a new document would lose it


async def correct_entry(b, row, *, share=None, start=None):
    page = b.page
    await button(row, "Korrigieren").click()
    dialog = page.get_by_role("dialog", name="Eintrag korrigieren", exact=True)
    await expect(dialog).to_be_visible()
    if share is not None:
        await dialog.get_by_label("MEA-Anteil", exact=True).fill(str(share))
    if start is not None:
        await fill_date(dialog.get_by_label("Eigentum ab", exact=True), start)
    await button(dialog, "Korrigierten Eintrag speichern").click()
    await expect(dialog).to_be_hidden()


@when(parsers.parse("I correct the entry on the unit page to the MEA share {share:d} at {width:d} px"))
@browser_step
async def correct_share(browser_world, share, width):
    await open_unit(browser_world, width)
    await correct_entry(browser_world, history_rows(browser_world.page), share=share)


@when(parsers.parse("I correct the entry on the unit page to start on 1 February 2020 at {width:d} px"))
@browser_step
async def correct_start(browser_world, width):
    await open_unit(browser_world, width)
    await correct_entry(browser_world, history_rows(browser_world.page), start="2020-02-01")


@when(parsers.parse("I correct the entry with the MEA share {old:d} to the MEA share {new:d} without leaving the page"))
@browser_step
async def correct_again(browser_world, old, new):
    current = with_share(history_rows(browser_world.page), old).filter(has_not_text="Korrigiert")
    await correct_entry(browser_world, current, share=new)


async def no_reload(page):
    assert await page.evaluate("window.keptPage === true"), "the page was reloaded"


async def entries_in_view(b, corrected, current):
    """One row per entry: each of the corrected ones carries the badge, the current one does not."""
    rows = history_rows(b.page)
    await expect(rows).to_have_count(len(corrected) + 1)
    for share in corrected:
        row = with_share(rows, share)
        await expect(row).to_have_count(1)
        await expect(row).to_contain_text("Korrigiert")
    row = with_share(rows, current)
    await expect(row).to_have_count(1)
    await expect(row).not_to_contain_text("Korrigiert")
    await no_reload(b.page)


@then(parsers.parse("the unit page lists, without a reload, the entry with the MEA share {old:d} marked as corrected and the entry with the MEA share {new:d} unmarked"))
@browser_step
async def lists_both(browser_world, old, new):
    await entries_in_view(browser_world, [old], new)


@then(parsers.parse("the unit page lists, without a reload, the entries with the MEA shares {first:d} and {second:d} marked as corrected and the entry with the MEA share {new:d} unmarked"))
@browser_step
async def lists_three(browser_world, first, second, new):
    await entries_in_view(browser_world, [first, second], new)


@then(parsers.parse("the unit page lists, without a reload, the entry without a MEA share marked as corrected and the entry with the MEA share {new:d} unmarked"))
@browser_step
async def lists_from_nothing(browser_world, new):
    rows = history_rows(browser_world.page)
    await expect(rows).to_have_count(2)
    corrected = rows.filter(has_text="Korrigiert")
    await expect(corrected).to_have_count(1)
    await expect(with_share(corrected, new)).to_have_count(0)
    current = with_share(rows, new)
    await expect(current).to_have_count(1)
    await expect(current).not_to_contain_text("Korrigiert")
    await no_reload(browser_world.page)


@then("the unit page lists, without a reload, the entry from 01.01.2020 marked as corrected and the entry from 01.02.2020 unmarked")
@browser_step
async def lists_moved(browser_world):
    rows = history_rows(browser_world.page)
    await expect(rows).to_have_count(2)
    old = rows.filter(has_text="01.01.2020")
    await expect(old).to_have_count(1)
    await expect(old).to_contain_text("Korrigiert")
    new = rows.filter(has_text="01.02.2020")
    await expect(new).to_have_count(1)
    await expect(new).not_to_contain_text("Korrigiert")
    await no_reload(browser_world.page)
