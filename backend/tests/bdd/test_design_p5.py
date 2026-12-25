"""WEG design checks on editable and frozen records, without committing dialog actions."""
import asyncio
from pathlib import Path
import re

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, choose, confirm_in_app
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.meetings import register_meeting_with_resolution
from tests.bdd.steps.reports import recipient_asset_report
from tests.bdd.steps.special_levy import create_roof_levy, roof_repair

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p5.feature"))


@given("the WEG design records include plans, a levy, reports and meetings")
def design_records(world, seed_data):
    data = world.data
    register_meeting_with_resolution(world, held=False)
    data["planned_meeting"] = data["register_meeting"]
    meeting = data["planned_meeting"]
    for title in ("Begrüßung", "Bericht der Verwaltung", "Instandsetzung der Gemeinschaftsflächen"):
        create(world, f"/api/meetings/{meeting}/agenda", {"meeting_id": meeting, "title": title})
    data["plan"] = create(world, "/api/economic-plans", {
        "property_id": data["register_property"], "plan_year": 2027,
    })
    data["draft_report"] = create(world, "/api/weg-settlements/asset-reports", {
        "property_id": data["weg"]["property"], "period_start": "2025-01-01", "period_end": "2025-12-31",
    })
    roof_repair(world, seed_data)
    create_roof_levy(world)
    data["register_meeting"] = data["levy_resolution"]["meeting_id"]
    recipient_asset_report(world, seed_data)


@then(parsers.parse('the WEG editors and confirmations pass the design checks "{names}"'))
@browser_step
async def editors(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    weg = data["weg"]
    failures = []

    async def check(state, dialog=False):
        await page.wait_for_load_state("networkidle")
        checks = names if dialog else names.removesuffix(" dialog footer")
        failures.extend(f"{state}: {error}" for error in await audit(page, checks))

    async def visit(path):
        await browser_world.visit(path)
        await check(path)

    async def cancel(control):
        label = await control.inner_text()
        await control.click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        await check(label, dialog=True)
        await confirm_in_app(page, label, accept=False)

    levy = f"/sonderumlagen?property_id={data['property']['id']}&accounting_scope_id={data['scope']['id']}"
    register = f"/beschluss-sammlung?property_id={data['property']['id']}"
    await visit(levy)
    await expect(page.get_by_text("720,00 €", exact=True).first).to_be_visible()
    await visit(register)
    await expect(page.get_by_role("table").first).to_be_visible()
    await visit(f"/versammlungen/{data['planned_meeting']}")
    for label in ("Als durchgeführt markieren", "Versammlung löschen"):
        await cancel(button(page, label))
    # Three TOPs followed by the resolution without a TOP.
    delete = page.get_by_role("button", name="Löschen", exact=True)
    await expect(delete).to_have_count(4)
    await cancel(delete.first)
    await cancel(delete.last)
    for label in ("+ TOP hinzufügen", "+ Beschluss (ohne TOP)"):
        await button(page, label).click()
        await check(label)
        await button(page, "Abbrechen").click()

    await visit(f"/wirtschaftsplaene/{data['plan']['id']}")
    await button(page, "+ Position").click()
    await choose(page.get_by_role("combobox", name="Kategorie 1"), "GRUNDSTEUER")
    await page.get_by_label("Grundsteuer / öffentliche Lasten – Jahresbetrag", exact=True).fill("24.000,00")
    await check("Geplante Kosten")
    await cancel(button(page, "Finalisieren"))

    await visit(f"/wirtschaftsplaene/{weg['plan']}")
    await cancel(button(page, "Korrektur erstellen"))
    await button(page, "Hausgeld buchen").click()
    await choose(page.get_by_role("combobox", name="Bankkonto"), str(weg["bank_giro"]))
    await choose(page.get_by_role("combobox", name="Einheit", exact=True), str(weg["u1"]))
    await page.locator("#hausgeld-booking input[type=checkbox]:enabled").first.check()
    await check("Hausgeld buchen")
    await cancel(button(page, "Ausgewählte Monate buchen"))

    await visit(f"/weg-abrechnungen/{data['correction']['id']}")
    await cancel(button(page, "Entwurf löschen"))
    for field in await page.locator(".weg-paid-owner input").all():
        await field.fill("0,00")
    await cancel(button(page, "Finalisieren"))

    await visit(f"/vermoegensberichte/{data['draft_report']['id']}")
    # The fixture's payments are booked, so the draft report cannot be deleted and says why instead of offering the action.
    await expect(page.get_by_text("Entwürfe mit Buchungen können nicht gelöscht werden.", exact=True)).to_be_visible()
    for field in await page.get_by_role("textbox", name="Kontostand ·").all():
        await field.fill("0,00")
    await cancel(button(page, "Finalisieren"))
    # Exercise retry without changing the saved records. The failed request and
    # the succeeding empty list are confined to the list endpoint of each page.
    for path, endpoint in (
        ("/wirtschaftsplaene", "economic-plans"), (levy, "special-levies"),
        ("/weg-abrechnungen", "weg-settlements"), ("/vermoegensberichte", "weg-settlements"),
        ("/versammlungen", "meetings"), (register, f"meetings/register/{data['property']['id']}"),
    ):
        pattern = re.compile(rf"/api/{endpoint}(?:\?.*)?$")
        retry = asyncio.Event()
        release = asyncio.Event()

        async def reply(route):
            if retry.is_set():
                await release.wait()
                await route.fulfill(json=[])
            else:
                await route.fulfill(status=503, json={"detail": "Abruf fehlgeschlagen."})

        await page.route(pattern, reply)
        try:
            await visit(path)
            retry.set()
            await button(page, "Erneut laden").click()
            await expect(page.get_by_text("Wird geladen …", exact=True).first).to_be_visible()
            failures.extend(f"{path} loading: {item}" for item in await audit(page, names.removesuffix(" dialog footer")))
            release.set()
            await expect(page.locator("main .empty-hint").first).to_be_visible()
            await check(f"{path} empty")
        finally:
            release.set()
            await page.unroute(pattern, reply)

    assert not failures, "\n".join(failures)


@then(parsers.parse('the previous-year proposal passes the design checks "{names}"'))
@browser_step
async def previous_plan(browser_world, names):
    page = browser_world.page
    weg = browser_world.world.data["weg"]
    # The finalized statement of the fixture is attested, which classifies the organization's financial data and
    # makes the Fristen context ask for a scope; the proposal form is reviewed here in the mode without one.
    await page.route("**/api/fristen/context", lambda route: route.fulfill(json={"requires_accounting_scope": False}))
    await browser_world.visit("/wirtschaftsplaene")
    await button(page, "Plan aus Vorjahres-Ist").click()
    await choose(page.get_by_role("combobox", name="Objekt für Vorjahresplan"), str(weg["property"]))
    await page.get_by_label("Zieljahr", exact=True).fill("2026")
    await button(page, "Vorjahres-Ist prüfen").click()
    await expect(page.get_by_role("region", name="Vorjahresvorschlag")).to_be_visible()
    failures = await audit(page, names.removesuffix(" dialog footer"))
    await button(page, "Plan aus Vorjahr anlegen").click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    failures.extend(await audit(page, names))
    await confirm_in_app(page, "Plan aus Vorjahr anlegen", accept=False)
    assert not failures, "\n".join(failures)
