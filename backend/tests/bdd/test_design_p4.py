"""Work overview and settlements design walk."""
import re
from datetime import date
from pathlib import Path
from uuid import uuid4

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, choose, confirm_in_app, field, fill_date
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_setup import create

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p4.feature"))


def long_text(kind, length):
    """Free text without a place to break (no space, no hyphen), as long as a careless entry gets: the kind says where it shows."""
    text = (kind + "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 5)[:length]
    assert len(text) == length and length >= 50
    return text


# One long value for every kind of free text of the group: the tenant (80), property (95), unit (50 and 80), task title (90) and note
# (120), letter template (90) and its subject (90), message (90), cost label (85) and its note (100), file name (70), report category (85).
LONG = {
    "tenant": long_text("MIETER", 80), "property": long_text("OBJEKT", 95), "unit": long_text("WOHNUNG", 50), "location": long_text("LAGE", 80),
    "task": long_text("AUFGABE", 90), "note": long_text("NOTIZ", 120), "template": long_text("VORLAGE", 90), "subject": long_text("BETREFF", 90),
    "message": long_text("MELDUNG", 90), "label": long_text("KOSTENART", 85), "line note": long_text("HINWEIS", 100),
    "file": long_text("BELEG", 66) + ".PDF", "category": long_text("KATEGORIE", 85),
}


# Ordinary German words of 15 to 30 characters: they never break inside the word, however long the text of the other columns is.
WORDS = ("Mietkautionskonto", "Instandhaltungsrücklage", "Betriebskostennachzahlung", "Wohngebäudeversicherungsprämie", "Schwarzenberger")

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


@given("a due task without property and assignee")
def bare_task(world):
    create(world, "/api/tasks", {"title": "Ablage ohne Objekt", "due_date": date.today().isoformat()})


@given("the records of the work pages carry long unbreakable texts")
def long_records(world):
    data = world.data
    property_id = data["property"]["id"]

    def put(path, body):
        response = world.act("PUT", path, json=body)
        assert response.status_code == 200, world.describe_response()

    put(f"/api/persons/{data['people'][0].id}", {"last_name": LONG["tenant"]})
    put(f"/api/units/{data['units'][0]['id']}", {"number": LONG["unit"], "location": LONG["location"]})
    put(f"/api/properties/{property_id}", {"name": LONG["property"]})
    create(world, "/api/tasks", {
        "property_id": property_id, "unit_id": data["units"][0]["id"], "lease_agreement_id": data["leases"][0]["id"], "title": LONG["task"], "note": LONG["note"],
        "due_date": date.today().isoformat(),
    })
    template = create(world, "/api/letters/templates", {"name": LONG["template"], "subject": LONG["subject"], "body": "Guten Tag {{mieter.name}}"})
    data["long_template"] = template
    create(world, "/api/letters/issue", {"request_id": str(uuid4()), "as_of": "2026-03-01", "property_id": property_id, "template_id": template["id"]})
    # Ordinary long words beside the unbreakable texts: in the overview and the task list, and as the subject of an issued letter.
    for word in WORDS:
        create(world, "/api/tasks", {"property_id": property_id, "unit_id": data["units"][0]["id"], "title": word, "note": word, "due_date": date.today().isoformat()})
    words_template = create(world, "/api/letters/templates", {"name": WORDS[0], "subject": WORDS[2], "body": "Guten Tag {{mieter.name}}"})
    create(world, "/api/letters/issue", {"request_id": str(uuid4()), "as_of": "2026-03-01", "property_id": property_id, "template_id": words_template["id"]})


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


COST_ENTRY = "00000000-0000-4000-8000-0000000000c1"


def statement_lines():
    """A calculated statement: cost lines with a long label and note, ordinary long German words and the summary lines as the engine writes them."""
    def line(kind, **fields):
        return {"id": str(uuid4()), "cost_entry_id": None, "line_type": kind, "cost_category_code": None, "label": "", "distribution_key": None,
                "total_amount": None, "distribution_base_total": None, "distribution_base_share": None, "time_share_days": None,
                "time_share_total_days": None, "amount": "0.00", "sort_order": 0, "note": None, **fields}
    def cost(order, label, note):
        return line("COST", cost_entry_id=COST_ENTRY, cost_category_code="GRUNDSTEUER", label=label, note=note, distribution_key="WOHNFLAECHE",
                    total_amount="1200.00", distribution_base_total="70.00", distribution_base_share="70.00", time_share_days=365,
                    time_share_total_days=365, amount="1200.00", sort_order=order)
    last = len(WORDS) + 1
    return [
        cost(1, LONG["label"], LONG["line note"]),
        # A word of up to 30 characters stays whole beside a long note: its column grows instead.
        *(cost(2 + index, word, LONG["line note"]) for index, word in enumerate(WORDS)),
        line("ADVANCE_PAYMENT", label=LONG["label"], amount="1800.00", sort_order=last + 1, note="Quelle: manual"),
        line("SUBTOTAL", label="Betriebskosten abzüglich Vorauszahlungen", amount="-600.00", sort_order=last + 2, note="Quelle: manual"),
        line("BALANCE", label="Guthaben", amount="-144.60", sort_order=last + 3, note="Guthaben (Mieter erhält zurück)"),
    ]


@then(parsers.parse('the long texts of the work pages pass the design checks "{names}"'))
@browser_step
async def long_texts_fit(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    failures = []

    async def check(where):
        failures.extend(f"{where}: {item}" for item in await audit(page, names))

    # Letters: the history of the issued letters (recipient and subject) and the saved template of the chosen name.
    await browser_world.visit("/briefe")
    await choose(page.get_by_role("combobox", name="Objekt *", exact=True), data["property"]["id"])
    await expect(page.locator("td").filter(has_text=LONG["tenant"]).first).to_be_visible()
    await choose(page.get_by_role("combobox", name="Vorlage *", exact=True), data["long_template"]["id"])
    await expect(page.get_by_role("region", name="Gespeicherte Vorlage", exact=True)).to_be_visible()
    await check("/briefe")

    # Reports: the year overview with a long property and category, and the Anlage V with a long label.
    report = {
        "property_id": data["property"]["id"], "property_name": LONG["property"], "year": 2026, "period_start": "2026-01-01", "period_end": "2026-12-31",
        "accounting_scope_id": None, "income_date_basis": "value_date", "expense_date_basis": "invoice_date",
        "income": [{"payment_type": "KALTMIETE", "amount": "8400.00"}],
        "expenses": [{"category_id": str(uuid4()), "category_code": "GRUNDSTEUER", "category_name": LONG["category"],
                      "tenant_apportionability": "FULL", "amount": "1200.00"},
                     *({"category_id": str(uuid4()), "category_code": "SONSTIGE", "category_name": word,
                        "tenant_apportionability": "FULL", "amount": "100.00"} for word in WORDS)],
        "income_total": "8400.00", "expense_total": "1200.00", "balance": "7200.00", "footnote": "Stichtag 31.12.2026.",
    }
    anlage_v = {
        "property_id": data["property"]["id"], "property_name": LONG["property"], "year": 2026, "accounting_scope_id": None,
        "lines": [{"key": "rent", "label": LONG["label"], "section": "Einnahmen", "amount": "8400.00", "note": LONG["line note"]},
                  {"key": "tax", "label": LONG["category"], "section": "Werbungskosten", "amount": "1200.00", "note": LONG["line note"]},
                  *({"key": f"word-{index}", "label": word, "section": "Werbungskosten", "amount": "100.00", "note": LONG["line note"]}
                    for index, word in enumerate(WORDS))],
        "unmapped": [{"code": "X", "label": LONG["category"], "section": "Werbungskosten", "amount": "10.00", "note": LONG["line note"]}],
        "reconciliation": [{"section": "Einnahmen", "mapped_total": "8400.00", "unmapped_total": "0.00", "report_total": "8400.00", "difference": "0.00"},
                           {"section": "Werbungskosten", "mapped_total": "1200.00", "unmapped_total": "10.00", "report_total": "1210.00", "difference": "0.00"}],
        "footnote": "Zuordnungshilfe.",
    }
    year_report = re.compile(r"/api/reports/property-year\?")
    anlage_report = re.compile(r"/api/reports/property-year/anlage-v\?")
    await page.route(year_report, lambda route: route.fulfill(json=report))
    await page.route(anlage_report, lambda route: route.fulfill(json=anlage_v))
    try:
        await browser_world.visit("/berichte")
        await browser_world.select("Objekt *", data["property"]["id"])
        await field(page, "Jahr *").fill("2026")
        await browser_world.scope()
        await button(page, "Übersicht anzeigen").click()
        await expect(page.get_by_role("region", name="Jahresübersicht", exact=True)).to_be_visible()
        await expect(page.get_by_role("region", name="Anlage V", exact=True)).to_be_visible()
        await check("/berichte")
    finally:
        await page.unroute(year_report)
        await page.unroute(anlage_report)

    # Tasks of a property and a unit (the link of their pages): the fixed context names both in the sentence above the list.
    await browser_world.visit(f"/aufgaben?property_id={data['property']['id']}&unit_id={data['units'][0]['id']}")
    await expect(page.get_by_text("Fester Kontext:", exact=False)).to_be_visible()
    await check("/aufgaben")

    # The key figures of the work overview: the line above the figures names the property.
    year, month = date.today().year, date.today().month
    figures = {"property_id": data["property"]["id"], "property_name": LONG["property"], "year": year, "month": month,
               "period_start": f"{year}-{month:02d}-01", "period_end": f"{year}-{month:02d}-28", "accounting_scope_id": None,
               "occupancy_date": f"{year}-{month:02d}-28", "payment_basis": "assigned_rent_period", "expected_rent": "1000.00",
               "received_rent": "900.00", "arrears": "100.00", "arrears_count": 1, "unit_count": 1, "occupied_units": 1, "vacant_units": 0,
               "unassigned_rent_count": 0, "unassigned_rent_amount": "0.00", "footnote": "Stichtag."}
    kpis = re.compile(r"/api/reports/dashboard-kpis\?")
    context = re.compile(r"/api/fristen/context$")
    await page.route(kpis, lambda route: route.fulfill(json=figures))
    await page.route(context, lambda route: route.fulfill(json={"requires_accounting_scope": False}))
    try:
        await browser_world.visit("/")
        region = page.get_by_role("region", name="Mietkennzahlen", exact=True)
        await browser_world.select("Objekt für Mietkennzahlen", data["property"]["id"], region)
        await region.get_by_role("button", name="Mietkennzahlen laden", exact=True).click()
        await expect(region.get_by_text("Mietzeitraum", exact=False)).to_be_visible()
        await check("/ (Mietkennzahlen)")
    finally:
        await page.unroute(kpis)
        await page.unroute(context)

    # Deadlines: the reference and the note of a deadline have no place to break either.
    deadlines = [{"kind": "BK_ABRECHNUNG", "reference": LONG["subject"], "due_date": "2026-03-01", "status": "DUE", "is_statutory": True,
                  "is_provisional": False, "property_id": data["property"]["id"], "detail": f"section 556 {LONG['line note']}"},
                 *({"kind": "BK_ABRECHNUNG", "reference": word, "due_date": "2026-03-01", "status": "DUE", "is_statutory": True,
                    "is_provisional": False, "property_id": data["property"]["id"], "detail": f"Frist nach {word}"} for word in WORDS)]
    fristen = re.compile(r"/api/fristen\?")
    await page.route(fristen, lambda route: route.fulfill(json=deadlines))
    try:
        await browser_world.visit("/fristen")
        await expect(page.get_by_text(LONG["subject"], exact=True)).to_be_visible()
        # A stored text that says „section 556“ reads as the paragraph sign on the page.
        await expect(page.locator("td").filter(has_text=f"§ 556 {LONG['line note']}")).to_have_count(1)
        await check("/fristen")
    finally:
        await page.unroute(fristen)

    # Messages: an upload and an import whose title and subject have no place to break.
    meldungen = [
        {"kind": "INTAKE_BATCH", "id": str(uuid4()), "title": LONG["message"], "subject": LONG["file"], "state": "REVIEW",
         "state_label": "Prüfung nötig", "at": "2026-03-01T08:00:00+00:00", "target": "/posteingang", "stage": None},
        {"kind": "DECLARATION_IMPORT", "id": str(uuid4()), "title": "Teilungserklärung einlesen", "subject": f"Neues Objekt: {LONG['file']}",
         "state": "WAITING", "state_label": "Wartet auf Verarbeitung", "at": None, "target": "/teilungserklaerung/import", "stage": None},
        {"kind": "INTAKE_BATCH", "id": str(uuid4()), "title": WORDS[3], "subject": WORDS[4], "state": "REVIEW",
         "state_label": "Prüfung nötig", "at": "2026-03-01T08:00:00+00:00", "target": "/posteingang", "stage": None},
    ]
    notices = re.compile(r"/api/meldungen$")
    await page.route(notices, lambda route: route.fulfill(json={"items": meldungen}))
    try:
        await browser_world.visit("/meldungen")
        await expect(page.locator(".meldung-row")).to_have_count(3)
        await check("/meldungen")
    finally:
        await page.unroute(notices)

    # The calculated statement: the cost line, its note and the summary lines, then the evidence with a long file name and number.
    run_id = data["draft"]["id"]

    async def with_lines(route):
        response = await route.fetch()
        body = await response.json()
        await route.fulfill(response=response, json={**body, "lines": statement_lines()})

    async def entry(route):
        await route.fulfill(json={"id": COST_ENTRY, "gross_amount": "1200.00", "service_period_from": "2026-01-01",
                                  "service_period_to": "2026-12-31", "document_number": LONG["subject"]})

    async def documents(route):
        await route.fulfill(json=[{"id": str(uuid4()), "original_filename": LONG["file"], "version": 1}])

    patterns = {re.compile(rf"/api/settlements/{run_id}$"): with_lines, re.compile(rf"/api/cost-entries/{COST_ENTRY}$"): entry,
                re.compile(r"/api/invoice-documents\?cost_entry_id="): documents}
    for pattern, handler in patterns.items():
        await page.route(pattern, handler)
    try:
        await browser_world.visit(f"/abrechnungen/{run_id}")
        await page.get_by_role("button", name="Kostenposition und Beleg ansehen", exact=True).first.click()
        await expect(page.get_by_role("region", name="Kostenposition und Beleg", exact=True)).to_be_visible()
        # A file name keeps its end together in an element of its own (`FileName`), so the link is found by its whole text.
        await expect(page.get_by_role("region", name="Kostenposition und Beleg", exact=True).locator("a").filter(has_text=LONG["file"])).to_be_visible()
        await check("/abrechnungen/:runId")
    finally:
        for pattern, handler in patterns.items():
            await page.unroute(pattern, handler)
    assert not failures, "\n".join(failures)


@then(parsers.parse('the statement list shows the result "{result}" and passes the design checks "{names}"'))
@browser_step
async def list_with_result(browser_world, result, names):
    page = browser_world.page

    async def with_result(route):
        response = await route.fetch()
        runs = await response.json()
        await route.fulfill(response=response, json=[{**run, "total_cost": "4000.00", "balance": "2730.00"} for run in runs])

    listing = re.compile(r"/api/settlements(\?[^/]*)?$")
    await page.route(listing, with_result)
    try:
        await browser_world.visit("/abrechnungen")
        await expect(page.get_by_text(result, exact=True).first).to_be_visible()
        failures = await audit(page, names)
    finally:
        await page.unroute(listing, with_result)
    # The long property and lease text of the row and the result with its word fit one table at every width.
    assert not failures, failures


@then(parsers.parse('the Hausgeld of a unit in the work overview passes the design checks "{names}"'))
@browser_step
async def hausgeld_of_a_unit(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    year = date.today().year
    statement = {
        "open_items": [{"period_year": year, "period_month": month, "payment_type": "HAUSGELD_VORSCHUSS", "soll": "1500.00", "ist": "1000.00",
                        "open_amount": "500.00", "is_due": True, "due_date": f"{year}-{month:02d}-03"} for month in (1, 2)],
        "owners": [], "soll_total": "3000.00", "ist_total": "2000.00", "balance": "1000.00", "due_balance": "1000.00", "not_yet_due_balance": "0.00",
    }
    plans = [{"id": str(uuid4()), "property_id": data["property"]["id"], "status": "finalized", "superseded_by_id": None,
              "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"}]

    async def weg_property(route):
        response = await route.fetch()
        await route.fulfill(response=response, json=[{**item, "management_type": "WEG"} for item in await response.json()])

    routes = {re.compile(r"/api/properties$"): weg_property,
              re.compile(r"/api/fristen/context$"): lambda route: route.fulfill(json={"requires_accounting_scope": False}),
              re.compile(r"/api/economic-plans\?"): lambda route: route.fulfill(json=plans),
              re.compile(r"/api/payments/mietkonto/unit/"): lambda route: route.fulfill(json=statement)}
    for pattern, handler in routes.items():
        await page.route(pattern, handler)
    try:
        await browser_world.visit("/")
        await page.get_by_role("button", name=re.compile(f"Akte öffnen: {LONG['task']}")).click()
        amounts = page.get_by_role("region", name="Hausgeldbeträge", exact=True)
        await expect(amounts).to_be_visible()
        failures = await audit(page, names)
        # A balance that is owed reads „Rückstand“, not a bare amount.
        owed = amounts.get_by_role("row", name="Saldo der Einheit (inkl. Sonderzahlungen) Rückstand 1.000,00 €", exact=True)
        if not await owed.count():
            failures.append("the owed balance does not read „Rückstand 1.000,00 €“: " + await amounts.locator("tfoot").inner_text())
    finally:
        for pattern, handler in routes.items():
            await page.unroute(pattern, handler)
    assert not failures, failures


# Only the link of a row opens its target (#1401); in the work list the link is the arrow square at the end of the row.
@then("the work list opens a record by its arrow only")
@browser_step
async def arrow_only(browser_world):
    page = browser_world.page
    mobile = page.viewport_size["width"] == 360
    await browser_world.visit("/")
    await page.wait_for_load_state("networkidle")
    row = page.locator(".today-record").last
    link, arrow = row.locator("button.today-row"), row.locator(".today-row-arrow")
    await row.scroll_into_view_if_needed()
    await expect(link).not_to_have_attribute("aria-current", "true")
    fill = "e => getComputedStyle(e).backgroundColor"
    title = row.locator(".today-record-fields > span strong")
    await page.mouse.move(0, 0)
    resting = [await arrow.evaluate(fill), await row.locator(".today-record-fields").evaluate(fill)]
    box = await title.bounding_box()
    centre = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    await page.mouse.move(*centre)
    assert [await arrow.evaluate(fill), await row.locator(".today-record-fields").evaluate(fill)] == resting
    await page.mouse.click(*centre)
    await expect(link).not_to_have_attribute("aria-current", "true")
    await expect(page.get_by_role("button", name="Zurück zur Arbeitsübersicht")).to_have_count(0)

    await link.hover()
    hovered = await arrow.evaluate(fill)
    assert hovered != resting[0]
    assert await row.locator(".today-record-fields").evaluate(fill) == resting[1]
    square, target, record = await arrow.bounding_box(), await link.bounding_box(), await row.bounding_box()
    assert (square["width"], square["height"]) == (44, 44), square
    assert all(abs(square[side] - target[side]) <= 0.1 for side in ("x", "y", "width", "height")), (square, target)
    assert abs((square["y"] + square["height"] / 2) - (record["y"] + record["height"] / 2)) <= 1, (square, record)
    assert abs(record["x"] + record["width"] - square["x"] - square["width"] - (8 if mobile else 12)) <= 1, (square, record)
    await page.mouse.click(square["x"] + 22, square["y"] + 22)
    if mobile:
        await button(page, "Zurück zur Arbeitsübersicht").click()
        await expect(row).to_be_visible()
    else:
        await expect(link).to_have_attribute("aria-current", "true")
        # The square of the open record stays dark under the pointer, so its white arrow stays visible.
        await link.hover()
        assert await arrow.evaluate(fill) not in [*resting, hovered]


@then("a stacked work row shows no field that holds only a dash")
@browser_step
async def no_lone_dash(browser_world):
    page = browser_world.page
    await browser_world.visit("/")
    await page.wait_for_load_state("networkidle")
    await expect(page.locator(".today-record").filter(has_text="Ablage ohne Objekt")).to_be_visible()
    dashes = await page.evaluate("""() => [...document.querySelectorAll('.today-record-fields *')]
      .filter(e => e.textContent.trim() === '—' && e.checkVisibility()).length""")
    # Under its column heading a field without a value reads „—“; a stacked row has no headings and leaves it out.
    assert dashes == 0 if page.viewport_size["width"] == 360 else dashes > 0, dashes


@then("the cells of a deadline row start on one line")
@browser_step
async def deadline_row(browser_world):
    page = browser_world.page
    deadline = {"kind": "OFFENE_POSTEN", "reference": "Mietkonto", "due_date": "2026-03-01", "status": "INFO", "is_statutory": False,
                "is_provisional": False, "property_id": browser_world.world.data["property"]["id"], "detail": "section 556 III BGB"}
    fristen = re.compile(r"/api/fristen\?")
    await page.route(fristen, lambda route: route.fulfill(json=[deadline]))
    try:
        await browser_world.visit("/fristen")
        await expect(page.locator("td").filter(has_text="§ 556 Abs. 3 BGB")).to_have_count(1)
        await expect(page.get_by_text("(§ 556 Abs. 3 BGB)", exact=False)).to_be_visible()
        # A stacked card puts one cell under the other.
        if page.viewport_size["width"] > 360:
            tops = await page.evaluate("""() => [...document.querySelectorAll('tbody tr td')].slice(1).map(cell => {
              const text = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT).nextNode();
              const range = document.createRange();
              range.selectNodeContents(text);
              return range.getClientRects()[0].top;
            })""")
            assert max(tops) - min(tops) <= 1, tops
    finally:
        await page.unroute(fristen)


@then("a new letter template opens in view with its name focused")
@browser_step
async def letter_editor(browser_world):
    page = browser_world.page
    await browser_world.visit("/briefe")
    opener = button(page, "Neue Vorlage")
    await expect(opener).to_be_enabled()
    await opener.click()
    name = page.get_by_label("Vorlagenname *", exact=True)
    await expect(name).to_be_focused()
    await expect(name).to_be_in_viewport(ratio=1)
    await button(page, "Abbrechen").click()
    await expect(opener).to_be_focused()


@then("the DATEV export asks for the period before anything else")
@browser_step
async def datev_export(browser_world):
    page = browser_world.page
    width = page.viewport_size["width"]
    sources = {"banks": [{"id": str(uuid4()), "label": "Girokonto " + LONG["subject"]}], "payment_types": ["KALTMIETE"],
               "categories": [{"id": str(uuid4()), "code": "GRUNDSTEUER", "label": "Grundsteuer"}], "payment_total": "0.00", "cost_total": "0.00"}
    pattern = re.compile(r"/api/reports/datev/sources\?")
    await page.route(pattern, lambda route: route.fulfill(json=sources))
    try:
        await browser_world.visit("/berichte")
        await expect(field(page, "Jahr *")).to_have_value(str(date.today().year))
        await button(page, "DATEV-Export öffnen").click()
        card = page.get_by_role("region", name="DATEV-Export", exact=True)
        await expect(card).to_be_visible()
        await expect(card.get_by_role("checkbox")).to_have_count(0)
        await expect(card.get_by_label("Beraternummer *", exact=True)).to_have_count(0)
        if width > 360:
            assert (await card.bounding_box())["height"] < 500, await card.bounding_box()
        await browser_world.select("DATEV-Objekt *", browser_world.world.data["property"]["id"], card)
        await fill_date(card.get_by_label("Zeitraum von *", exact=True), "2026-01-01")
        await fill_date(card.get_by_label("Zeitraum bis *", exact=True), "2026-12-31")
        await browser_world.scope()
        await button(card, "DATEV-Quellen laden").click()
        choice = card.locator("label").filter(has=page.get_by_role("checkbox"))
        await expect(choice).to_be_visible()
        gap, lefts = await choice.evaluate("""label => {
          const box = label.querySelector('input').getBoundingClientRect();
          const range = document.createRange();
          range.selectNodeContents(label.querySelector('span'));
          const lines = [...range.getClientRects()];
          return [lines[0].left - box.right, lines.map(line => line.left)];
        }""")
        assert abs(gap - 8) <= 1 and max(lefts) - min(lefts) <= 1, (gap, lefts)
        failures = await audit(page, "frame font colour radius height stretch fits equal native overflow captions words bounds touching textsize rhythm")
        assert not failures, failures
    finally:
        await page.unroute(pattern)


@then("the footer of the task editor stays in view on a low screen")
@browser_step
async def task_editor(browser_world):
    page = browser_world.page
    await page.set_viewport_size({"width": page.viewport_size["width"], "height": 600})
    await browser_world.visit("/aufgaben")
    await page.get_by_role("button", name="Bearbeiten", exact=True).first.click()
    dialog = page.get_by_role("dialog")
    await expect(dialog.get_by_role("button", name="Speichern", exact=True)).to_be_in_viewport(ratio=1)
    await expect(dialog.get_by_text("ohne Objektbindung angelegt", exact=False)).to_have_count(0)
    await dialog.locator(".dialog-body").evaluate("body => { body.scrollTop = body.scrollHeight; }")
    await expect(dialog.get_by_role("button", name="Abbrechen", exact=True)).to_be_in_viewport(ratio=1)
    await expect(dialog.get_by_label("Titel *", exact=True)).to_be_attached()
    failures = await audit(page, "frame font colour radius stretch fits equal native overflow captions words bounds touching textsize rhythm dialog footer")
    assert not failures, failures
