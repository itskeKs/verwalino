"""Form interactions on seeded work and public screens."""
import os
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import scenarios, then

from tests.bdd.steps.browser_common import browser_step
from tests.bdd.steps.browser_design_audit import audit

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/own-controls.feature"))


@then("choices, uploads and refusals use application controls")
@browser_step
async def controls(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    failures = []

    async def capture(name):
        if os.getenv("VERWALINO_CAPTURE_DESIGN") != "1":
            return
        assets = Path(__file__).resolve().parents[3] / "docs/assets/design"
        width = page.viewport_size["width"]
        if name == "archive":
            path = assets / ("detail-upload-360.png" if width == 360 else "detail-upload-desktop.png")
        else:
            path = assets / "own-controls" / f"{name}-{width}.png"
        await page.screenshot(path=path)

    async def interaction(target, surface=None):
        if surface is None:
            surface = target
        await page.wait_for_load_state("networkidle")
        await target.evaluate("e => e.scrollIntoView({block:'center'})")
        await page.mouse.move(0, 0)
        background = await surface.evaluate("e => getComputedStyle(e).backgroundColor")
        await target.hover()
        hover = await surface.evaluate("e => getComputedStyle(e).backgroundColor")
        assert hover != background
        await page.mouse.down()
        try:
            assert await surface.evaluate("e => getComputedStyle(e).backgroundColor") != hover
        finally:
            await page.mouse.move(0, 0)
            await page.mouse.up()
            await page.evaluate("window.getSelection().removeAllRanges()")

    await browser_world.visit("/mahnungen")
    summary = page.locator("summary", has_text="Mahneinstellungen")
    await summary.wait_for()
    await expect(summary).to_have_css("display", "flex")
    await interaction(summary)
    await capture("disclosure")
    await summary.focus()
    await page.keyboard.press("Tab")
    await page.keyboard.press("Shift+Tab")
    closed = await summary.evaluate("e => getComputedStyle(e, '::after').transform")
    await summary.click()
    assert await summary.evaluate("e => getComputedStyle(e, '::after').transform") != closed
    await page.wait_for_load_state("networkidle")
    choice = page.get_by_role("checkbox", name="Verzugszinsen automatisch berechnen")
    await choice.wait_for()
    await interaction(choice.locator(".."))
    initial = await choice.is_checked()
    await choice.locator("..").click(position={"x": 55, "y": 15})
    assert await choice.is_checked() != initial
    await page.keyboard.press("Tab")
    await page.keyboard.press("Shift+Tab")
    await expect(choice.locator("..")).to_have_css("outline-style", "solid")
    await expect(choice.locator("..")).to_have_css("outline-width", "3px")
    await capture("checked")
    await expect(choice.locator("..")).to_have_css("column-gap", "8px")
    failures.extend(await audit(page, "ownControls"))
    await summary.click()

    await browser_world.visit("/seitenauszuege")
    radio = page.get_by_role("radio").nth(1)
    await radio.wait_for()
    await interaction(radio.locator(".."))
    await radio.check()
    await page.wait_for_load_state("networkidle")
    await page.keyboard.press("Tab")
    await page.keyboard.press("Shift+Tab")
    await expect(radio).to_be_checked()
    await expect(radio.locator("..")).to_have_css("outline-style", "solid")
    await expect(radio.locator("..")).to_have_css("outline-width", "3px")
    await radio.blur()
    await capture("radio-selected")
    failures.extend(await audit(page, "ownControls"))

    await browser_world.visit(f"/bankkonten/{data['account']['id']}/umsaetze?import=1")
    upload = page.get_by_label("Kontoauszug", exact=True)
    await upload.wait_for(state="attached")
    await interaction(upload, page.locator(".ui-file-button > .btn"))
    await upload.focus()
    await page.keyboard.press("Tab")
    await page.keyboard.press("Shift+Tab")
    await upload.set_input_files({"name": "Kontoauszug.csv", "mimeType": "text/csv", "buffer": b"Datum,Betrag"})
    await expect(page.get_by_text("Kontoauszug.csv", exact=True)).to_be_visible()
    await capture("selected")
    await upload.evaluate("e => e.disabled = true")
    await expect(upload).to_have_css("opacity", "0")
    failures.extend(await audit(page, "ownControls"))

    await browser_world.visit("/einstellungen")
    theme = page.locator(".theme-option :checked")
    await expect(theme).to_be_enabled()
    await theme.focus()
    await page.keyboard.press("Tab")
    await page.keyboard.press("Shift+Tab")
    await expect(theme).to_be_focused()
    await expect(page.locator(".theme-option:has(:checked)")).to_have_css("outline-style", "solid")
    await expect(page.locator(".theme-option:has(:checked)")).to_have_css("outline-width", "3px")
    await capture("theme-focus")

    await browser_world.visit("/posteingang")
    await page.get_by_label("Dokumente", exact=True).wait_for(state="attached")
    await page.wait_for_load_state("networkidle")
    failures.extend(await audit(page, "ownControls"))
    await capture("inbox")

    await browser_world.visit(f"/versammlungen/{data['register_meeting']}")
    await page.get_by_role("button", name="Bearbeiten", exact=True).first.click()
    area = page.locator("textarea").first
    await interaction(area)
    initial_height = (await area.bounding_box())["height"]
    await area.fill("Einladung zur Eigentümerversammlung\n" * 10)
    await area.evaluate("e => e.scrollIntoView({block:'center'})")
    if (await area.bounding_box())["height"] <= initial_height:
        failures.append("textarea did not grow")
    await capture("grown")
    failures.extend(await audit(page, "ownControls"))

    await browser_world.visit("/objekte")
    await page.get_by_role("button", name="+ Neues Objekt", exact=True).click()
    await page.get_by_label("Name *", exact=True).fill("Musterhof")
    year = page.get_by_label("Baujahr", exact=True)
    await interaction(year)
    await year.fill("2000")
    assert await year.evaluate("e => e.checkValidity()")
    for value, expected in (("0", "ab 1"), ("10000", "bis 9999"), ("2.5", "gültigen Wert")):
        await year.fill(value)
        assert not await year.evaluate("e => e.reportValidity()")
        if expected not in (await year.get_attribute("data-refusal") or ""):
            failures.append("number refusal " + value)
        if value == "0":
            await capture("number-0")
    failures.extend(await audit(page, "ownControls"))

    await browser_world.visit("/users")
    await page.get_by_role("button", name="Benutzer bearbeiten", exact=True).first.click()
    await page.get_by_role("dialog").wait_for()
    await expect(page.get_by_role("dialog").get_by_role("checkbox").first.locator("..")).to_have_css("height", "44px")
    await browser_world.visit("/bankkonten")
    await page.get_by_label("Nur Konten ohne Abrechnungskreis").wait_for()
    await page.wait_for_load_state("networkidle")
    await expect(page.get_by_label("Nur Konten ohne Abrechnungskreis").locator("..")).to_have_css("height", "44px")
    await capture("accounts")
    await browser_world.visit(f"/objekte/{data['property']['id']}")
    archived = page.get_by_label("Archivierte anzeigen").first
    await archived.wait_for()
    await page.wait_for_load_state("networkidle")
    await archived.evaluate("e => e.closest('section').scrollIntoView({block:'center'})")
    await expect(archived.locator("..")).to_have_css("height", "44px")
    await capture("archive")
    for path in ("/aufgaben", "/login"):
        if path == "/login":
            await page.context.clear_cookies()
        await browser_world.visit(path)
        if path == "/aufgaben":
            await page.get_by_role("button", name="Aufgabe anlegen").click()
        field = page.locator("input:required").first
        await field.wait_for()
        await page.evaluate("""() => {
          window.refusals = [];
          document.addEventListener('invalid', event => window.refusals.push(event), true);
        }""")
        await page.locator('button[type=submit]').last.click()
        if path == "/aufgaben":
            await capture("aufgaben-refused")
        if not await page.evaluate("refusals.length > 0 && refusals.every(e => e.defaultPrevented)"):
            failures.append(path + " native bubble")
        if await field.get_attribute("data-refusal") != "Bitte füllen Sie dieses Feld aus.":
            failures.append(path + " missing refusal")
        await expect(field).to_be_focused()
    assert not failures, failures
