"""Work overview and settlements design walk."""
from datetime import date
from pathlib import Path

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
