"""WEG design checks on editable and frozen records, without committing dialog actions."""
import asyncio
from pathlib import Path
import re
from uuid import uuid4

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
    data["agenda"] = [
        create(world, f"/api/meetings/{meeting}/agenda", {"meeting_id": meeting, "title": title})["id"]
        for title in ("Begrüßung", "Bericht der Verwaltung", "Instandsetzung der Gemeinschaftsflächen")
    ]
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


def unbroken(stem, length=76, letter="x"):
    """A value of `length` characters without a space or a hyphen: the browser has no place to break it. A wide `letter`
    ("W") makes it as wide as a value of its length can be."""
    return (stem + letter * length)[:length]


@given("the WEG records carry names, places and notes of 76 characters without a space")
def long_values(world):
    """One long word of every kind of free text that a table or a list of group P5 shows: property, owner, e-mail address,
    unit number (50 characters at most), meeting place, agenda item, resolution wording and its note. `tablefit`,
    `bounds` and `fits` measure them at 1280, 1024 and 360 px."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    data = world.data
    weg = data["weg"]

    def put(path, body):
        response = world.act("PUT", path, json=body)
        assert response.status_code == 200, world.describe_response()

    for stem, property_id in (("Gartenstrasse", data["property"]["id"]), ("Hofstrasse", data["register_property"])):
        put(f"/api/properties/{property_id}", {"name": unbroken(stem)})
    for index, owner in enumerate(data["levy_owners"]):
        put(f"/api/persons/{owner['person_id']}", {
            "last_name": unbroken(f"Eigentuemer{index}"), "street": "Gartenstraße 5", "zip_code": "10115", "city": "Berlin",
            "email": f"{unbroken(f'eigentuemer{index}', 60)}@{unbroken('domain', 60)}.invalid"})
    for index, unit in enumerate(data["levy_units"]):
        put(f"/api/units/{unit['id']}", {"number": unbroken(f"E{index + 1}", 50)})
    planned = data["planned_meeting"]
    put(f"/api/meetings/{planned}", {"location": unbroken("Gemeinschaftsraum")})
    put(f"/api/meetings/agenda/{data['agenda'][2]}", {"title": unbroken("Instandsetzung")})
    # The planned meeting's resolution is replaced, so that its wording is long and the TOPs and buttons stay as they were.
    assert world.act("DELETE", f"/api/meetings/resolutions/{data['register_resolution']}").status_code == 204, world.describe_response()
    create(world, "/api/meetings/resolutions", {
        "meeting_id": planned, "wording": unbroken("Beschluss"), "votes_yes": 5, "votes_no": 0, "votes_abstain": 0, "result": "ANGENOMMEN"})
    # A held meeting of the levy's property with a registered resolution and a note on it: the register and the meeting list.
    meeting = create(world, "/api/meetings", {
        "property_id": data["property"]["id"], "meeting_date": "2026-05-16", "meeting_type": "ORDENTLICH", "location": unbroken("Versammlungsraum")})
    agenda = create(world, f"/api/meetings/{meeting['id']}/agenda", {"meeting_id": meeting["id"], "title": unbroken("Tagesordnung")})
    assert world.act("POST", f"/api/meetings/{meeting['id']}/hold").status_code == 200, world.describe_response()
    resolution = create(world, "/api/meetings/resolutions", {
        "meeting_id": meeting["id"], "agenda_item_id": agenda["id"], "wording": unbroken("Dachreparatur"),
        "votes_yes": 2, "votes_no": 0, "votes_abstain": 0, "result": "ANGENOMMEN"})
    entry = create(world, f"/api/meetings/resolutions/{resolution['id']}/register", {})
    put(f"/api/meetings/register/entry/{entry['id']}/challenge", {"annotation": unbroken("Vermerk")})
    # The SQL-seeded WEG: names that no API call is allowed to change.
    long_unit_numbers(world)
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE property SET name=%s WHERE id=%s", (unbroken("Hauptstrasse"), str(weg["property"])))
        for index, person in enumerate((weg["person_a"], weg["person_b"])):
            cursor.execute("UPDATE person SET last_name=%s WHERE id=%s", (unbroken(f"Eigentuemer{index + 2}"), str(person)))


def long_unit_numbers(world, letter="x"):
    """The units of the SQL-seeded WEG carry numbers of 50 characters without a space, the longest the API accepts."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    weg = world.data["weg"]
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        for index, unit in enumerate((weg["u1"], weg["u2"])):
            cursor.execute("UPDATE unit SET number=%s WHERE id=%s", (unbroken(f"W{index + 1}", 50, letter), str(unit)))


@given("the units of the WEG carry numbers of 50 wide characters without a space")
def long_wide_unit_numbers(world):
    long_unit_numbers(world, "W")


@given("an invitation to the meeting of the levy was sent by e-mail to its first owner")
def levy_invitation_sent(world):
    """One mail attempt, so the dispatch history of the meeting page is a table the audit measures at phone width."""
    data = world.data
    response = world.act("POST", f"/api/mail/invitation/{data['register_meeting']}", json={
        "person_id": data["levy_owners"][0]["person_id"], "request_id": str(uuid4())})
    assert response.status_code == 200 and response.json()["status"] == "accepted", world.describe_response()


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


@then(parsers.parse('the finalized plan of the WEG passes the design checks "{names}"'))
@browser_step
async def finalized_plan(browser_world, names):
    """The owners' advance table of the plan: its unit label has no place to break, and the table must still fit its card."""
    page = browser_world.page
    weg = browser_world.world.data["weg"]
    await browser_world.visit(f"/wirtschaftsplaene/{weg['plan']}")
    await expect(page.get_by_role("heading", name="Hausgeld-Vorschüsse je Eigentümer")).to_be_visible()
    await expect(page.get_by_text(unbroken("W1", 50, "W")).first).to_be_visible()
    await page.wait_for_load_state("networkidle")
    failures = await audit(page, names)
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
