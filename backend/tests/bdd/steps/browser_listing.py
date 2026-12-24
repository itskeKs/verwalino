"""Property list paging and bounded filters through the real UI."""
import re

from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.browser_common import assert_fits_mobile, button, choose, field, native, resize_window
from tests.bdd.steps.browser_setup import create

SHARED_NAME = "Paging-selector-acceptance"


@given(parsers.parse('55 properties named "{name}" exist'))
def same_name_properties(world, name, request):
    create_properties(world, request, [name] * 55)


RETURN_NAMES = ["000-Hof Nord", "000-Hof Ost", "000-Hof Süd", "000-Hof West"]


@given("four properties for the return search exist")
def return_properties(world, request):
    create_properties(world, request, RETURN_NAMES)


def create_properties(world, request, names):
    ids = [create(world, "/api/properties", {"name": name, "management_type": "MIET"})["id"] for name in names]

    def remove_them():
        # The organization is shared by every browser feature: a long property list would
        # slow the property pickers and dashboards of the scenarios that run after this one.
        for property_id in ids:
            answer = world.act("DELETE", f"/api/properties/{property_id}")
            assert answer.status_code == 204, world.describe_response()

    request.addfinalizer(remove_them)


@when(parsers.parse('the manager searches properties for "{text}"'))
def search_properties(browser_world, text):
    async def run():
        page = browser_world.page
        await browser_world.visit("/objekte")
        await field(page, "Objekte suchen").fill(text)
        await button(page.get_by_role("search"), "Suchen").click()
    browser_world.run(run())


@when(parsers.parse('the manager opens "{name}" and returns to all properties'))
def open_and_return(browser_world, name):
    async def run():
        page = browser_world.page
        await page.get_by_role("link", name=name, exact=True).click()
        back = page.get_by_role("link", name="← Alle Objekte", exact=True)
        await expect(back).to_have_attribute("href", "/objekte")
        await back.click()
    browser_world.run(run())


@then(parsers.parse('the property search shows "{name}" as its only match'))
def restored_search(browser_world, name):
    async def run():
        page = browser_world.page
        await expect(field(page, "Objekte suchen")).to_have_value(name)
        await expect(page.locator("tbody tr")).to_have_count(1)
        await expect(page).to_have_url(re.compile(r"/objekte$"))
        row = page.get_by_role("link", name=name, exact=True)
        await expect(row).to_have_attribute("href", re.compile(r"^/objekte/[^/?#]+$"))
        await expect(row).to_be_visible()
    browser_world.run(run())


@when("the manager switches to the mobile property list")
def mobile_property_list(browser_world):
    browser_world.run(resize_window(browser_world.page, 360, 800))


@when("the manager empties the property search without submitting")
def clear_search(browser_world):
    async def run():
        page = browser_world.page
        await field(page, "Objekte suchen").fill("")
    browser_world.run(run())


@then("all four return search properties are visible")
def all_return_properties(browser_world):
    async def run():
        # Other scenarios share this organization, so count only our four rows.
        for name in RETURN_NAMES:
            await expect(browser_world.page.get_by_role("link", name=name, exact=True)).to_be_visible()
    browser_world.run(run())


@then(parsers.parse("the property list shows {count:d} rows"))
def property_rows(browser_world, count):
    async def run():
        await browser_world.page.wait_for_function(
            f"() => document.querySelectorAll('tbody tr').length === {count}")
    browser_world.run(run())


@when("the manager loads the next properties")
def load_more(browser_world):
    async def run():
        await button(browser_world.page, "Weitere laden").click()
    browser_world.run(run())


@then(parsers.parse("the property list shows {count:d} unique property links"))
def unique_property_links(browser_world, count):
    async def run():
        page = browser_world.page
        await page.wait_for_function(f"() => document.querySelectorAll('tbody tr').length === {count}")
        links = await page.locator("tbody a").evaluate_all("nodes => nodes.map(node => node.getAttribute('href'))")
        assert len(set(links)) == count, f"{len(links)} links, {len(set(links))} unique"
    browser_world.run(run())


@then("the page fits a 390 pixel wide viewport")
def fits_mobile(browser_world):
    browser_world.run(assert_fits_mobile(browser_world.page))


@when("the manager opens the bank accounts")
def open_bank_accounts(browser_world):
    async def run():
        await browser_world.visit("/bankkonten")
        await (await native(browser_world.page.get_by_role("combobox", name="Nach Objekt filtern", exact=True))).locator("option").nth(1).wait_for(state="attached")
    browser_world.run(run())


@then("the property filter offers at most 51 entries")
def bounded_filter(browser_world):
    async def run():
        options = await (await native(browser_world.page.get_by_role("combobox", name="Nach Objekt filtern", exact=True))).locator("option").count()
        assert options <= 51, f"unbounded filter with {options} entries"
    browser_world.run(run())


@when("the manager selects the first property in the filter")
def select_first_property(browser_world):
    async def run():
        page = browser_world.page
        selector = page.get_by_role("combobox", name="Nach Objekt filtern", exact=True)
        chosen = await (await native(selector)).locator("option").nth(1).get_attribute("value")
        assert chosen
        browser_world.world.data["filter_property"] = chosen
        await choose(selector, chosen)
    browser_world.run(run())


@when(parsers.parse('the manager searches the property filter for "{text}"'))
def search_property_filter(browser_world, text):
    async def run():
        await field(browser_world.page, "Objekte durchsuchen").fill(text)
    browser_world.run(run())


@then("the property filter still holds the selected property")
def filter_retains_selection(browser_world):
    async def run():
        page = browser_world.page
        selector = page.get_by_role("combobox", name="Nach Objekt filtern", exact=True)
        await (await native(selector)).locator("option").nth(2).wait_for(state="detached")
        await expect(await native(selector)).to_have_value(browser_world.world.data["filter_property"])
    browser_world.run(run())


@when(parsers.parse('the manager searches persons for "{text}"'))
def search_persons(browser_world, text):
    async def run():
        page = browser_world.page
        await browser_world.visit("/personen")
        await field(page, "Personen suchen").fill(text)
        await button(page.get_by_role("search"), "Suchen").click()
    browser_world.run(run())


@then("the page reports that no persons exist")
def no_persons(browser_world):
    async def run():
        # A search that finds nothing says so; „Keine Personen vorhanden.“ is the message of an empty list without a search.
        await expect(browser_world.page.get_by_text("Keine Personen für diese Suche gefunden.", exact=True)).to_be_visible()
    browser_world.run(run())
