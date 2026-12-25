"""Work overview and settlements design walk."""
from datetime import date
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, choose, confirm_in_app, fill_date
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_setup import create

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p4.feature"))


@given(parsers.parse("the overview contains {count:d} due tasks and letter templates"))
def overview_records(world, count):
    for index in range(count):
        world.data["letter_template"] = create(world, "/api/letters/templates", {
            "name": f"Anschreiben {index + 1}", "subject": "Abrechnung", "body": "Guten Tag {{mieter.name}}",
        })
        create(world, "/api/tasks", {
            "property_id": world.data["property"]["id"], "title": f"Zählerstand prüfen {index + 1}",
            "due_date": date.today().isoformat(),
        })


@then("the P4 confirmations pass the dialog and footer checks")
@browser_step
async def check_confirmations(browser_world):
    page = browser_world.page
    checks = ("frame font colour radius loaded height stretch fits equal groups apierror native overflow "
              "tablefit captions words bounds touching textsize codes decimals rhythm dialog footer")
    draft = browser_world.world.data["draft"]["id"]
    for path, actions in (("/aufgaben", ["Löschen"]),
                          (f"/abrechnungen/{draft}", ["Aus Zahlungen ableiten", "Finalisieren", "Entwurf löschen"])):
        await browser_world.visit(path)
        await page.wait_for_load_state("networkidle")
        for action in actions:
            await page.get_by_role("button", name=action, exact=True).first.click()
            dialog = page.get_by_role("dialog")
            await dialog.wait_for()
            failures = await audit(page, checks)
            assert not failures, (action, failures)
            # A title breaks at spaces only: „endgültig“ is never „end-gültig“ (hyphens are computed, not guessed from the width).
            assert await dialog.locator("h2").first.evaluate("e => getComputedStyle(e).hyphens") == "manual", action
            await confirm_in_app(page, action, accept=False)

    await browser_world.visit("/briefe")
    data = browser_world.world.data
    await choose(page.get_by_role("combobox", name="Objekt *", exact=True), data["property"]["id"])
    await choose(page.get_by_role("combobox", name="Vorlage *", exact=True), data["letter_template"]["id"])
    await fill_date(page.get_by_label("Stichtag *", exact=True), "2026-03-01")
    await page.get_by_role("button", name="Briefe erstellen", exact=True).click()
    await page.get_by_role("dialog").wait_for()
    failures = await audit(page, checks)
    assert not failures, failures
    await confirm_in_app(page, "Jetzt erstellen", accept=False)


@then("the P4 context rows and overview tiles keep their states apart")
@browser_step
async def check_states(browser_world):
    page = browser_world.page
    draft = browser_world.world.data["draft"]["id"]
    await browser_world.visit(f"/abrechnungen/{draft}")
    await page.wait_for_load_state("networkidle")
    # A row of the context list is as high as its text: the 44 px target of the „Objekt“ link is no part of its height.
    extra = await page.evaluate("""() => [...document.querySelectorAll('.settlement-context dd')].map(dd => {
      const range = document.createRange();
      range.selectNodeContents(dd);
      return [dd.textContent.trim(), dd.getBoundingClientRect().height - range.getBoundingClientRect().height];
    })""")
    assert extra and all(height <= 4 for _, height in extra), extra
    # The 44 px target of the „Objekt“ link never reaches the value of a neighbouring row: a press on the first or last pixel
    # of „Mieter“ or „Einheit“ is no press on the link.
    reached = await page.evaluate("""() => {
      const link = document.querySelector('.settlement-context dd a');
      if (!link) return 'no link';
      const x = link.getBoundingClientRect().left + 2;
      return [...document.querySelectorAll('.settlement-context dd')].filter(dd => !dd.contains(link)).flatMap(dd => {
        const box = dd.getBoundingClientRect();
        return [box.top + 1, box.bottom - 1].filter(y => document.elementFromPoint(x, y)?.closest('a') === link).map(() => dd.textContent.trim());
      });
    }""")
    assert reached == [], reached

    await browser_world.visit("/")
    await page.wait_for_load_state("networkidle")
    # Walk row U6: „Mietkennzahlen laden“ waits for an object (and an Abrechnungskreis where one is required) and says so.
    kpis = page.get_by_role("region", name="Mietkennzahlen", exact=True)
    await expect(kpis.get_by_role("button", name="Mietkennzahlen laden", exact=True)).to_be_disabled()
    await expect(kpis.get_by_text("Bitte ein Objekt für die Mietkennzahlen auswählen.", exact=True)).to_be_visible()
    tile = page.locator(".today-totals a").first
    fill = "e => getComputedStyle(e).backgroundColor"
    resting = await tile.evaluate(fill)
    await tile.hover()
    hovered = await tile.evaluate(fill)
    await page.mouse.down()
    pressed = await tile.evaluate(fill)
    await page.mouse.up()
    assert len({resting, hovered, pressed}) == 3, (resting, hovered, pressed)
