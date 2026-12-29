"""The account settings, reached through the real frame and navigation."""
import re

from playwright.async_api import expect
from pytest_bdd import parsers, then, when

from tests.bdd.steps.browser_common import browser_step, navigation_bar_width, sign_in_context


async def open_settings(browser_world, page, width):
    browser_world.world.data["settings_page"] = page
    await page.set_viewport_size({"width": width, "height": 900})
    await page.locator(".topbar-settings").click()
    await expect(page.get_by_role("heading", name="Einstellungen", exact=True)).to_be_visible()


@when(parsers.parse("the administrator opens the settings from the top bar on a {width:d} pixel screen"))
@browser_step
async def administrator_opens_settings(browser_world, width):
    if browser_world.page.url == "about:blank":
        await browser_world.visit("/")
    await open_settings(browser_world, browser_world.page, width)


@when(parsers.parse("a read-only user opens the settings from the top bar on a {width:d} pixel screen"))
def read_only_user_opens_settings(browser_world, request, width):
    context, page = browser_world.run(sign_in_context(browser_world, "reader@alpha.de", "testpass1234"))
    request.addfinalizer(lambda: browser_world.run(context.close()))
    browser_world.run(open_settings(browser_world, page, width))


@then("the settings offer no design choice")
@browser_step
async def no_design_choice(browser_world):
    page = browser_world.world.data["settings_page"]
    await expect(page.get_by_role("heading", name="Zweiter Faktor", exact=True)).to_be_visible()
    for absent in (page.get_by_role("radio"), page.get_by_role("button", name="Design speichern", exact=True),
                   page.get_by_text(re.compile(r"Persönliches Design|Ihr Design|Design konnte nicht")),
                   page.get_by_text(re.compile(r"\b(Klar|Warm)\b"))):
        await expect(absent).to_have_count(0)


@then("the further areas open inside the screen and lead to the bank accounts")
@browser_step
async def further_areas(browser_world):
    page = browser_world.page
    await page.get_by_role("link", name="Bestand", exact=True).click()
    await expect(page.get_by_role("heading", name="Objekte", exact=True)).to_be_visible()
    nav = page.get_by_role("navigation", name="Hauptnavigation")
    more = nav.get_by_text("Weitere Bereiche", exact=True)
    panel = nav.locator(".navigation-groups")
    for width in (navigation_bar_width(), 1280):
        await page.set_viewport_size({"width": width, "height": 900})
        await more.click()
        await expect(panel).to_be_in_viewport(ratio=1)
        await more.click()
    await more.click()
    await nav.locator(".navigation-group > summary").filter(has_text="Zahlungen").click()
    await nav.get_by_role("link", name="Bankkonten", exact=True).click()
    await expect(page.get_by_role("heading", name="Bankkonten", exact=True)).to_be_visible()


@then("the password dialog has touch targets and the drawer leads to the bank accounts")
@browser_step
async def phone_frame(browser_world):
    page = browser_world.page
    await page.get_by_role("button", name="Passwort ändern", exact=True).click()
    dialog = page.get_by_role("dialog")
    await expect(dialog).to_be_visible()
    for button in await dialog.get_by_role("button").all():
        bounds = await button.bounding_box()
        assert bounds and bounds["width"] >= 44 and bounds["height"] >= 44
    await dialog.get_by_role("button", name="Schließen", exact=True).click()
    await page.get_by_role("button", name="Navigation umschalten", exact=True).click()
    await expect(dialog).to_be_visible()
    if await dialog.locator(".navigation-more").get_attribute("open") is None:
        await dialog.get_by_text("Weitere Bereiche", exact=True).click()
    await dialog.locator(".navigation-group > summary").filter(has_text="Zahlungen").click()
    await dialog.get_by_role("link", name="Bankkonten", exact=True).click()
    await expect(dialog).not_to_be_visible()
    await expect(page.get_by_role("heading", name="Bankkonten", exact=True)).to_be_visible()
