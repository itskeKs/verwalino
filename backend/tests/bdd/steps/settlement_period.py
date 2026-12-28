from decimal import Decimal
from urllib.parse import urlsplit

from playwright.async_api import expect
from pytest_bdd import given, when, then, parsers
from tests.settlement_period_support import period_property, booked, statement, create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup
from tests.financial_coverage_helpers import attest_fixture
from tests.bdd.steps.browser_common import browser_step, confirm_in_app, choose, expect_date, fill_date, hung_table, pressed_box, submit, value_cell
from tests.bdd.steps.browser_setup import bank_account, create_scope, rental
from tests.declaration_fixtures import make_text_pdf


@given("a mixed property with a tenancy and an April settlement start")
def april_property(world, period_data_cleanup):
    world.data["period_property"] = world.run(period_property(world.actor))


@given("advances booked for December 2025 and January 2026")
def cross_year_advances(world):
    for year, month in ((2025, 12), (2026, 1)):
        world.run(booked(world.actor, world.data["period_property"], year, month))


@when("the manager chooses the offered statement period 2025/2026")
def choose_period(world):
    data = world.data["period_property"]
    answer = world.act("GET", f"/api/properties/{data['property']['id']}/settlement-periods", params={"year": 2025})
    assert answer.status_code == 200, world.describe_response()
    offer = next(p for p in answer.json() if p["label"] == "2025/2026")
    answer = world.act("POST", "/api/settlements", json=statement(data, offer["period_start"], offer["period_end"]))
    assert answer.status_code == 201, world.describe_response()
    world.data["period_run"] = answer.json()


@then("the draft covers 1 April 2025 through 31 March 2026")
def draft_period(world):
    run = world.data["period_run"]
    assert (run["period_start"], run["period_end"]) == ("2025-04-01", "2026-03-31")


@then("both booked advances are credited")
def credited(world):
    answer = world.act("PATCH", f"/api/settlements/{world.data['period_run']['id']}/advance-payments-derived", params={"period_year": 2026})
    assert answer.status_code == 200, world.describe_response()
    assert Decimal(answer.json()["advance_payments_total"]) == Decimal("200.00")


@when("the manager finalizes the statement")
def finalize_statement(world):
    run_id = world.data["period_run"]["id"]
    world.run(attest_fixture(world.actor, "settlement", run_id,
        {'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "DERIVED", "advance_payments_total": "200.00", "advance_payments_source": "DERIVED"}))
    answer = world.act("POST", f"/api/settlements/{run_id}/finalize", json={})
    assert answer.status_code == 200, world.describe_response()


@when("the manager tries to create an overlapping statement for that tenancy")
def overlapping_statement(world):
    world.act("POST", "/api/settlements", json=statement(world.data["period_property"], "2026-01-01", "2026-12-31"))


@then("the overlapping statement is refused")
def refused(world):
    assert world.response.status_code == 409, world.describe_response()


@when("the manager creates the property's economic plan for 2025")
def create_plan(world):
    world.act("POST", "/api/economic-plans", json={"property_id": world.data["period_property"]["property"]["id"],
        "plan_year": 2025})


@then("the plan covers 1 April 2025 through 31 March 2026")
def plan_period(world):
    assert world.response.status_code == 201, world.describe_response()
    plan = world.response.json()
    assert (plan["plan_year"], plan["period_start"], plan["period_end"]) == (2025, "2025-04-01", "2026-03-31")


@given("a calendar-year property where tenant A leaves on 30 September and tenant B moves in on 1 October")
def successive_tenants(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    changed = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_to": "2025-09-30"})
    assert changed.status_code == 200, world.describe_response()
    person = world.run(create(world.actor, "/api/persons", {"last_name": "Nachmieter B"}))
    tenant = world.run(create(world.actor, "/api/tenant-profiles", {"person_id": person["id"]}))
    lease = world.run(create(world.actor, "/api/leases", {
        "unit_id": data["unit"]["id"], "tenant_profile_id": tenant["id"],
        "valid_from": "2025-10-01", "base_rent": "700.00", "advance_payment": "100.00",
    }))
    world.data["successive_tenants"] = {"A": data, "B": {**data, "tenant": tenant, "lease": lease}}


def finalize_tenant_statement(world, data, start, end):
    run = world.run(create(world.actor, "/api/settlements", {
        **statement(data, start, end), 'heating_advance_payments_total': '0.00', "advance_payments_total": "0.00",
    }))
    finalize_zero_advance_statement(world, run["id"])
    return world.response.json()


def finalize_zero_advance_statement(world, run_id):
    world.run(attest_fixture(world.actor, "settlement", run_id, {
        'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "MANUAL", "advance_payments_total": "0.00", "advance_payments_source": "MANUAL",
    }))
    answer = world.act("POST", f"/api/settlements/{run_id}/finalize", json={})
    assert answer.status_code == 200, world.describe_response()


@when("the manager finalizes statements for each tenant's occupied months")
def finalize_occupied_months(world):
    tenants = world.data["successive_tenants"]
    world.data["tenant_statements"] = {
        "A": finalize_tenant_statement(world, tenants["A"], "2025-01-01", "2025-09-30"),
        "B": finalize_tenant_statement(world, tenants["B"], "2025-10-01", "2025-12-31"),
    }


@then("A's statement covers January through September and B's covers October through December")
def occupied_statement_dates(world):
    runs = world.data["tenant_statements"]
    assert (runs["A"]["period_start"], runs["A"]["period_end"]) == ("2025-01-01", "2025-09-30")
    assert (runs["B"]["period_start"], runs["B"]["period_end"]) == ("2025-10-01", "2025-12-31")


@when("the manager tries to create a calendar-year statement for tenant A")
def former_tenant_calendar_statement(world):
    world.act("POST", "/api/settlements", json=statement(world.data["successive_tenants"]["A"], "2025-01-01", "2025-12-31"))


@when("the manager creates a property-period statement for tenant A")
def clipped_property_statement(world):
    former_tenant_calendar_statement(world)


@then("the created statement ends on 30 September")
def clipped_property_dates(world):
    assert world.response.status_code == 201, world.describe_response()
    assert (world.response.json()["period_start"], world.response.json()["period_end"]) == ("2025-01-01", "2025-09-30")


@when("the manager tries to create a free statement extending beyond tenant A's lease")
def outside_lease_statement(world):
    world.act("POST", "/api/settlements", json=statement(world.data["successive_tenants"]["A"], "2025-01-01", "2025-10-01"))


@then("the statement is refused with a German lease-period error")
def outside_lease_error(world):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()["detail"] == {
        "code": "settlement_period_outside_lease",
        "message": "Der Abrechnungszeitraum muss innerhalb der Mietdauer liegen.",
    }


REVIEW_PROPERTY = ("Wohnanlage am alten Botanischen Garten mit Vorderhaus und Seitenflügel in der Lindenstraße "
                   + "Wohnanlage" * 8)
REVIEW_RECEIPT = "W" * 80 + ".pdf"


@given("the property has a long name for draft review")
def name_review_property(world):
    prop = world.data["successive_tenants"]["A"]["property"]
    answer = world.act("PUT", f"/api/properties/{prop['id']}", json={"name": REVIEW_PROPERTY})
    assert answer.status_code == 200, world.describe_response()
    world.data["review_receipt"] = REVIEW_RECEIPT


@when("the manager opens the statement picker for tenant A")
@browser_step
async def open_lease_picker(browser_world):
    data = browser_world.world.data["successive_tenants"]["A"]
    browser_world.page.on("console", lambda message: browser_world.errors.append(message.text)
                          if message.type == "error" else None)
    await browser_world.visit("/abrechnungen")
    await browser_world.page.get_by_role("button", name="+ Neue Abrechnung", exact=True).click()
    await browser_world.select("Objekt *", data["property"]["id"])
    await browser_world.select("Mietvertrag *", data["lease"]["id"])


async def check_review_layout(page):
    problems = await page.locator("main").evaluate("""main => [...main.querySelectorAll('*')]
        .filter(el => !el.matches('.ui-select-carrier, .ui-date-carrier') || getComputedStyle(el).visibility !== 'hidden')
        .filter(el => !el.closest('thead') || getComputedStyle(el.closest('thead')).clipPath === 'none')
        .filter(el => !el.matches('.ui-select-value') || getComputedStyle(el).textOverflow !== 'ellipsis'
            || getComputedStyle(el).overflowX !== 'hidden' || el.title !== el.textContent)
        .filter(el => !el.matches('.sr-only'))
        .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1 && !HUNG ||
            el.matches('button, a, select, textarea, input:not([type=hidden]), summary') &&
            PRESSED.height > 0 && PRESSED.height < 44)
        .map(el => [el.tagName, el.className, el.clientWidth, el.scrollWidth, el.offsetHeight])""".replace("PRESSED", pressed_box()).replace("HUNG", hung_table()))
    assert not problems, problems


@then("the offered and selected statement period ends on 30 September at desktop and mobile widths")
@browser_step
async def clipped_picker_widths(browser_world, request):
    from tests.bdd.report import artifact_directory, attach_artifact

    page = browser_world.page
    assert page.url.endswith("/abrechnungen")
    assert await page.title() == "Verwalino"
    await expect_date(page.get_by_label("Abrechnungszeitraum von *", exact=True), "2025-01-01")
    await expect_date(page.get_by_label("Abrechnungszeitraum bis *", exact=True), "2025-09-30")
    picker = page.get_by_role("combobox", name="Abrechnungszeitraum", exact=True)
    await expect(picker).to_contain_text("2025 · 01.01.2025 – 30.09.2025")
    # Explicit selection restores the clipped offer after a free edit.
    await fill_date(page.get_by_label("Abrechnungszeitraum bis *", exact=True), "2025-08-31")
    await choose(picker, "2025-01-01")
    await expect_date(page.get_by_label("Abrechnungszeitraum bis *", exact=True), "2025-09-30")
    directory = artifact_directory(request.node)
    for width in (1440, 1024, 360):
        await page.set_viewport_size({"width": width, "height": 1000})
        if width == 360:
            await expect(page.locator("aside")).to_have_count(0)
        await picker.scroll_into_view_if_needed()
        await check_tenant_context(page)
        columns = await picker.evaluate("el => getComputedStyle(el.closest('form')).gridTemplateColumns.split(' ').length")
        assert columns == (2 if width >= 1024 else 1)
        await check_review_layout(page)
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if directory:
            capture = directory / f"statement-after-{width}.png"
            await page.screenshot(path=str(capture), full_page=True, animations="disabled")
            attach_artifact(request.node, capture)


@when("the manager saves tenant A's statement")
@browser_step
async def save_statement_from_picker(browser_world):
    for label in ("Betriebskosten-Vorauszahlung (EUR)", "Heizkosten-Vorauszahlung (EUR)"):
        await browser_world.page.get_by_label(label, exact=True).fill("0,00")
    path = "/api/settlements"
    async with browser_world.page.expect_response(
        lambda response: response.request.method == "GET" and urlsplit(response.url).path.rsplit("/", 1)[0] == path
    ) as first_detail:
        created = await submit(browser_world, "Anlegen", path)
    browser_world.world.data["saved_statement"] = (created["id"], await first_detail.value)


@then("the draft opens immediately for tenant A from 1 January through 30 September 2025")
@browser_step
async def saved_statement_opens(browser_world):

    run_id, first_detail = browser_world.world.data["saved_statement"]
    assert first_detail.status == 200, f"First draft detail read: {first_detail.status} {await first_detail.text()}"
    detail = await first_detail.json()
    assert detail["id"] == run_id
    assert detail["status"] == "draft"
    await expect(browser_world.page).to_have_url(f"{browser_world.session.base_url}/abrechnungen/{run_id}")
    await check_tenant_context(browser_world.page)


async def check_tenant_context(page):
    context = page.get_by_role("region", name="Abrechnungskontext", exact=True)
    for value in (REVIEW_PROPERTY, "Periodentest", "01.01.2020", "01.01.2025", "30.09.2025"):
        await expect(context).to_contain_text(value)
    await expect(context.locator("dt:text-is('Einheit') + dd")).to_have_text("1")
    await expect(context).not_to_contain_text("Nachmieter B")


def evidence_button(page):
    return page.get_by_role("button", name="Kostenposition und Beleg ansehen", exact=True)


async def check_charge(page):
    await check_tenant_context(page)
    row = page.locator("tr").filter(has=evidence_button(page))
    for value in ("Grundsteuer", "3.650,00 €", "Fläche", "273 / 365 Tage", "2.730,00 €"):
        await expect(row).to_contain_text(value)
    await check_review_layout(page)


@when("the manager confirms the basis, previews and calculates the draft and follows the property tax to its evidence")
@browser_step
async def inspect_charge(browser_world):
    page = browser_world.page
    review = page.get_by_role("region", name="Datengrundlage bestätigen")
    await review.get_by_label("Grundlage der Prüfung").fill("Grundsteuer und beide Nullbeträge geprüft")
    await review.get_by_role("checkbox").check()
    async with page.expect_response("**/api/financial-input-coverage") as attestation:
        await review.get_by_role("button", name="Datengrundlage speichern").click()
    response = await attestation.value
    assert response.status == 201, await response.text()
    await expect(review.get_by_role("status")).to_contain_text("Prüfung gespeichert")
    await page.get_by_role("button", name="Vorschau", exact=True).click()
    await expect(page.get_by_role("heading", name="Vorschau (nicht gespeichert)")).to_be_visible()
    await check_charge(page)
    await page.get_by_role("button", name="Vorschau schließen").click()
    await page.get_by_role("button", name="Berechnen", exact=True).click()
    for width in (1440, 1024, 360):
        await page.set_viewport_size({"width": width, "height": 900})
        await check_charge(page)
    await evidence_button(page).press("Enter")
    evidence = page.get_by_role("region", name="Kostenposition und Beleg", exact=True)
    await expect(evidence.get_by_role("heading", name="Kostenposition und Beleg", exact=True)).to_be_focused()
    for value in ("01.01.2025 bis 31.12.2025", "3.650,00 €", "273 / 365 Tage", "2.730,00 €"):
        await expect(evidence).to_contain_text(value)
    await expect(evidence.get_by_role("link", name=REVIEW_RECEIPT, exact=True)).to_be_visible()
    await check_tenant_context(page)
    await check_review_layout(page)


@then("returning by keyboard restores tenant A's charge of 2730 euros for 273 of 365 days")
@browser_step
async def return_to_charge(browser_world):
    page = browser_world.page
    await page.get_by_role("button", name="Zurück zur Kostenaufstellung").press("Enter")
    await expect(evidence_button(page)).to_be_focused()
    await expect(page).to_have_url(f"{browser_world.session.base_url}/abrechnungen/{browser_world.world.data['saved_statement'][0]}")
    await check_charge(page)


@when("the manager cancels finalization")
@browser_step
async def cancel_finalization(browser_world):
    page = browser_world.page
    await page.get_by_role("button", name="Finalisieren", exact=True).click()
    await expect(page.get_by_role("dialog")).to_contain_text("unveränderbar")
    await confirm_in_app(page, "Finalisieren", accept=False)
    await check_charge(page)


@then("the saved draft still shows the same charge after reloading")
@browser_step
async def reload_draft(browser_world):
    page = browser_world.page
    await page.reload()
    await expect(page.get_by_role("heading", level=1)).to_contain_text("Entwurf")
    await check_charge(page)


@when("the manager confirms finalization in the browser")
@browser_step
async def confirm_statement(browser_world):
    page = browser_world.page
    await page.get_by_role("button", name="Finalisieren", exact=True).click()
    await confirm_in_app(page, "Finalisieren")
    await expect(page.get_by_role("heading", name="Abrechnungsergebnis")).to_be_visible()


@then("the final statement still shows tenant A's charge after reloading")
@browser_step
async def reload_final_statement(browser_world):
    page = browser_world.page
    await page.reload()
    await expect(page.get_by_role("heading", name="Abrechnungsergebnis")).to_be_visible()
    await expect(page.get_by_role("button", name="Finalisieren", exact=True)).to_have_count(0)
    await check_charge(page)
    await page.get_by_role("link", name="Alle Abrechnungen").click()
    row = page.locator("tbody tr").filter(has_text=REVIEW_PROPERTY)
    await expect(row).to_contain_text("Periodentest")
    await expect(value_cell(row, "Nachzahlung 2.730,00 €")).to_be_visible()
    await check_review_layout(page)
    assert not browser_world.errors


@when("the manager repeats A's January through September statement")
def repeat_former_tenant_statement(world):
    world.data["repeated_tenant_statement"] = world.run(create(world.actor, "/api/settlements", {
        **statement(world.data["successive_tenants"]["A"], "2025-01-01", "2025-09-30"),
        'heating_advance_payments_total': '0.00', "advance_payments_total": "0.00",
    }))


@then("the identical statement can be finalized again")
def finalize_repeated_statement(world):
    run = world.data["repeated_tenant_statement"]
    assert run["id"] != world.data["tenant_statements"]["A"]["id"]
    finalize_zero_advance_statement(world, run["id"])


@given("annual operating costs of 3650 euros for that unit")
def annual_operating_cost(world):
    categories = world.act("GET", "/api/cost-categories")
    assert categories.status_code == 200, world.describe_response()
    category = next(c for c in categories.json() if c["code"] == "GRUNDSTEUER")
    prop = world.data["successive_tenants"]["A"]["property"]
    entry = world.run(create(world.actor, "/api/cost-entries", {
        "property_id": prop["id"],
        "cost_category_id": category["id"], "invoice_date": "2025-01-01",
        "service_period_from": "2025-01-01", "service_period_to": "2025-12-31",
        "gross_amount": "3650.00", "tenant_distribution_key": "WOHNFLAECHE",
        "tenant_apportionable": "UMLAGEFAEHIG",
    }))
    if filename := world.data.get("review_receipt"):
        answer = world.act("POST", "/api/invoice-documents/upload", data={"cost_entry_id": entry["id"]},
                           files={"file": (filename, make_text_pdf("Grundsteuer 3650,00 EUR"), "application/pdf")})
        assert answer.status_code == 201, world.describe_response()
    answer = world.act("POST", f"/api/cost-entries/{entry['id']}/confirm")
    assert answer.status_code == 200, world.describe_response()


@when("the manager finalizes clipped property-period calculations for both tenants")
def finalize_calendar_calculations(world):
    world.data["tenant_statements"] = {
        tenant: finalize_tenant_statement(world, data, "2025-01-01", "2025-12-31")
        for tenant, data in world.data["successive_tenants"].items()
    }


@then("A pays 2730 euros for January through September and B pays 920 euros for October through December")
def successive_tenant_shares(world):
    for tenant, amount, days in (("A", "2730.00", 273), ("B", "920.00", 92)):
        run = world.data["tenant_statements"][tenant]
        assert Decimal(run["total_cost"]) == Decimal(amount)
        line, = [line for line in run["lines"] if line["line_type"] == "COST"]
        assert line["time_share_days"] == days
        assert line["time_share_total_days"] == 365


@given("a calendar-year tenancy with a booked yearly advance of 1200 euros")
def yearly_advance(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    world.run(booked(world.actor, data, 2025, None, amount="1200.00"))
    world.data["yearly_advance_property"] = data


@when("the manager finalizes statements for January through June and July through December")
def adjacent_yearly_advance_statements(world):
    data = world.data["yearly_advance_property"]
    runs = []
    for start, end in (("2025-01-01", "2025-06-30"), ("2025-07-01", "2025-12-31")):
        run = world.run(create(world.actor, "/api/settlements", statement(data, start, end)))
        derived = world.act("PATCH", f"/api/settlements/{run['id']}/advance-payments-derived", params={"period_year": 2025})
        assert derived.status_code == 200, world.describe_response()
        world.run(attest_fixture(world.actor, "settlement", run["id"], {
            'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "DERIVED", "advance_payments_total": derived.json()["advance_payments_total"], "advance_payments_source": "DERIVED",
        }))
        final = world.act("POST", f"/api/settlements/{run['id']}/finalize", json={})
        assert final.status_code == 200, world.describe_response()
        runs.append(final.json())
    world.data["yearly_advance_statements"] = runs


@then("each statement credits 600 euros of the yearly advance")
def yearly_advance_is_shared(world):
    totals = [Decimal(run["advance_payments_total"]) for run in world.data["yearly_advance_statements"]]
    assert totals == [Decimal("600.00"), Decimal("600.00")]
    assert sum(totals) == Decimal("1200.00")


def finalize_derived_statement(world, data, start, end):
    run = world.run(create(world.actor, "/api/settlements", statement(data, start, end)))
    derived = world.act("PATCH", f"/api/settlements/{run['id']}/advance-payments-derived", params={"period_year": 2025})
    assert derived.status_code == 200, world.describe_response()
    world.run(attest_fixture(world.actor, "settlement", run["id"], {
        'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "DERIVED", "advance_payments_total": derived.json()["advance_payments_total"], "advance_payments_source": "DERIVED"}))
    final = world.act("POST", f"/api/settlements/{run['id']}/finalize", json={})
    assert final.status_code == 200, world.describe_response()
    return final.json()


@given(parsers.parse("an open tenancy with {kind} payments and a finalized first statement"))
def first_advance_statement(world, period_data_cleanup, kind):
    data = world.run(period_property(world.actor))
    monthly = kind == "monthly"
    for month in ([1, 2, 3] if monthly else [None]):
        world.run(booked(world.actor, data, 2025, month, amount="100.00" if monthly else "1200.00"))
    first = finalize_derived_statement(world, data, "2025-01-01" if monthly else "2024-04-01",
        "2025-03-14" if monthly else "2025-03-31")
    assert Decimal(first["advance_payments_total"]) == Decimal("245.16" if monthly else "300.00")
    world.data.update(period_property=data, late_monthly=monthly, late_first=first)


@when("the manager enters the late lease end and finalizes the remaining statement")
def late_lease_end(world):
    data, monthly = world.data["period_property"], world.data["late_monthly"]
    end = "2025-03-20" if monthly else "2025-09-30"
    answer = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_to": end})
    assert answer.status_code == 200, world.describe_response()
    world.data["late_second"] = finalize_derived_statement(world, data,
        "2025-03-15" if monthly else "2025-04-01", end)


@then(parsers.parse("the two frozen statements credit {total} euros in total"))
def late_credit_total(world, total):
    first, second = world.data["late_first"], world.data["late_second"]
    assert Decimal(first["advance_payments_total"]) + Decimal(second["advance_payments_total"]) == Decimal(total)
    assert world.act("GET", f"/api/settlements/{first['id']}").json() == first


@given("a computed draft with a July advance and an open tenancy")
def open_lease_notice_draft(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    world.run(booked(world.actor, data, 2025, 7, amount="1234.56"))
    run = world.run(create(world.actor, "/api/settlements", statement(data, "2025-01-01", "2025-12-31")))
    world.data.update(period_property=data, notice_run=run)
    compute_notice_draft(world)


def compute_notice_draft(world):
    run = world.data["notice_run"]
    answer = world.act("PATCH", f"/api/settlements/{run['id']}/advance-payments-derived", params={"period_year": 2025})
    assert answer.status_code == 200, world.describe_response()
    world.run(attest_fixture(world.actor, "settlement", run["id"], {
        'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "DERIVED", "advance_payments_total": answer.json()["advance_payments_total"], "advance_payments_source": "DERIVED"}))
    answer = world.act("POST", f"/api/settlements/{run['id']}/compute", json={})
    assert answer.status_code == 200, world.describe_response()


async def capture_notice(browser, request, stage):
    from tests.bdd.report import artifact_directory, attach_artifact

    await browser.visit(f"/abrechnungen/{browser.world.data['notice_run']['id']}")
    page = browser.page
    await expect(page.get_by_role("heading", name="Gespeicherte Berechnung")).to_be_visible()
    directory = artifact_directory(request.node)
    for width in (1280, 360):
        await page.set_viewport_size({"width": width, "height": 1000})
        if width == 360:
            await expect(page.locator("aside")).to_have_count(0)
        notice = page.get_by_text("Nicht angerechnet: Zahlungen außerhalb des Mietverhältnisses: 1.234,56 €", exact=True)
        await page.get_by_role("heading", name="Gespeicherte Berechnung").locator("..").scroll_into_view_if_needed()
        if stage == "after":
            await expect(notice).to_have_count(1)
            await expect(notice).to_be_visible()
            await notice.scroll_into_view_if_needed()
        else:
            await expect(notice).to_have_count(0)
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if directory:
            capture = directory / f"statement-notice-{stage}-{width}.png"
            await page.screenshot(path=str(capture), full_page=True, animations="disabled")
            attach_artifact(request.node, capture)
    assert not browser.errors


@when("the manager shortens the tenancy to June and creates a clipped statement")
def shorten_notice_lease(world, browser_world, request):
    browser_world.run(capture_notice(browser_world, request, "before"))
    data = world.data["period_property"]
    answer = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_to": "2025-06-30"})
    assert answer.status_code == 200, world.describe_response()
    run = world.run(create(world.actor, "/api/settlements", statement(data, "2025-01-01", "2025-12-31")))
    assert (run["period_start"], run["period_end"]) == ("2025-01-01", "2025-06-30")
    world.data["notice_run"] = run
    compute_notice_draft(world)


@then("the uncredited payment notice is visible on desktop and mobile")
def notice_visible(browser_world, request):
    browser_world.run(capture_notice(browser_world, request, "after"))


@given(parsers.parse("a calendar-year tenancy starting on {start} with {kind} advances"))
def lease_bounded_advances(world, period_data_cleanup, start, kind):
    data = world.run(period_property(world.actor, month=1))
    response = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_from": start})
    assert response.status_code == 200, world.describe_response()
    assert kind in {"ten monthly 100", "one year-only 600"}
    for month in (range(3, 13) if kind == "ten monthly 100" else [None]):
        world.run(booked(world.actor, data, 2025, month, amount="100.00" if month else "600.00"))
    world.data["period_property"] = data


@when(parsers.parse("the manager finalizes the lease's clipped statement with derived advances of {total} euros"))
def finalize_lease_bounded_advances(world, total):
    run = world.run(create(world.actor, "/api/settlements", statement(world.data["period_property"], "2025-01-01", "2025-12-31")))
    answer = world.act("PATCH", f"/api/settlements/{run['id']}/advance-payments-derived", params={"period_year": 2025})
    assert answer.status_code == 200, world.describe_response()
    assert Decimal(answer.json()["advance_payments_total"]) == Decimal(total)
    world.run(attest_fixture(world.actor, "settlement", run["id"], {
        'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': "DERIVED", "advance_payments_total": total, "advance_payments_source": "DERIVED"}))
    answer = world.act("POST", f"/api/settlements/{run['id']}/finalize", json={})
    assert answer.status_code == 200, world.describe_response()


@then(parsers.parse("the finalized clipped statement credits {total} euros"))
def lease_bounded_advance_total(world, total):
    assert Decimal(world.response.json()["advance_payments_total"]) == Decimal(total)


def confirmed_period_cost(world, data, code, amount, start, end, key):
    categories = world.act("GET", "/api/cost-categories")
    assert categories.status_code == 200, world.describe_response()
    category = next(c for c in categories.json() if c["code"] == code)
    entry = world.run(create(world.actor, "/api/cost-entries", {
        "property_id": data["property"]["id"], "cost_category_id": category["id"],
        "invoice_date": end, "service_period_from": start, "service_period_to": end,
        "gross_amount": amount, "tenant_distribution_key": key, "tenant_apportionable": "UMLAGEFAEHIG",
    }))
    answer = world.act("POST", f"/api/cost-entries/{entry['id']}/confirm")
    assert answer.status_code == 200, world.describe_response()


@given(parsers.parse("two units with annual water quantities of 1000 each and a {invoice} invoice of {amount:d} euros"))
def metered_successive_tenants(world, invoice, amount):
    data = world.data["successive_tenants"]["A"]
    unit = world.run(create(world.actor, "/api/units", {
        "property_id": data["property"]["id"], "number": "2", "usage_type": "WOHNUNG", "area": "70", "mea": "0",
    }))
    world.data["water_meters"] = []
    for item in (data["unit"], unit):
        meter = world.run(create(world.actor, "/api/meters", {
            "property_id": data["property"]["id"], "unit_id": item["id"],
            "meter_number": f"Water-{item['number']}", "meter_type": "KALTWASSER",
        }))
        for day, value in (("2025-01-01", "0"), ("2025-12-31", "1000")):
            world.run(create(world.actor, f"/api/meters/{meter['id']}/readings", {"reading_date": day, "value": value}))
        world.data["water_meters"].append(meter)
    assert invoice in {"water", "December water"}
    confirmed_period_cost(world, data, "KALTWASSER", str(amount),
                          "2025-12-01" if invoice == "December water" else "2025-01-01", "2025-12-31", "VERBRAUCH")


@given(parsers.parse("an interim water reading of 600 on {day}"))
def interim_water(world, day):
    meter = world.data["water_meters"][0]
    world.run(create(world.actor, f"/api/meters/{meter['id']}/readings", {"reading_date": day, "value": "600"}))


@when("the manager requests water suggestions for tenant A")
def water_suggestions(world):
    data = world.data["successive_tenants"]["A"]
    run = world.run(create(world.actor, "/api/settlements", statement(data, "2025-01-01", "2025-12-31")))
    world.act("GET", f"/api/settlements/{run['id']}/consumption-suggestions")


@then("the suggestion explains the day fallback")
def water_fallback_reason(world):
    assert world.response.status_code == 200, world.describe_response()
    unit = world.data["successive_tenants"]["A"]["unit"]["id"]
    row = next(r for r in world.response.json() if r["unit_id"] == unit)
    assert row["consumption"] == "1000.0000"
    assert "Tagen" in (row["reason"] or "")


@then(parsers.parse("A pays {a} euros and B pays {b} euros for water"))
def water_shares(world, a, b):
    assert [Decimal(world.data["tenant_statements"][tenant]["total_cost"]) for tenant in ("A", "B")] == [Decimal(a), Decimal(b)]


@given("a calendar-year tenancy with insurance of 3650 euros for July 2024 through June 2025")
def cross_boundary_insurance(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    world.data["period_property"] = data
    confirmed_period_cost(world, data, "GEBAEUDEVERSICHERUNG", "3650.00", "2024-07-01", "2025-06-30", "WOHNFLAECHE")


@when("the manager finalizes property statements for 2024 and 2025")
def cross_boundary_statements(world):
    world.data["cross_boundary_statements"] = [finalize_tenant_statement(
        world, world.data["period_property"], f"{year}-01-01", f"{year}-12-31") for year in (2024, 2025)]


@then("the insurance shares are 1840.00 and 1810.00 euros")
def insurance_shares(world):
    assert [Decimal(run["total_cost"]) for run in world.data["cross_boundary_statements"]] == [Decimal("1840.00"), Decimal("1810.00")]


@given(parsers.parse("a calendar-year tenancy with a {status} legacy statement and a subsequently shortened lease"))
def legacy_statement(world, period_data_cleanup, status):
    data = world.run(period_property(world.actor, month=1))
    run = world.run(create(world.actor, "/api/settlements", {
        **statement(data, "2025-01-01", "2025-12-31"), "advance_payments_total": "0.00",
        "heating_advance_payments_total": "0.00",
    }))
    # Seed the historical oversized span before freezing; the edit guard now
    # prevents constructing this legacy state by shortening after finalization.
    answer = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_to": "2025-09-30"})
    assert answer.status_code == 200, world.describe_response()
    if status == "finalized":
        finalize_zero_advance_statement(world, run["id"])
    else:
        assert status == "draft"
    world.data.update(period_property=data, legacy_run=run)


@when("the manager creates a calendar-year batch for that property")
def calendar_batch(world):
    world.act("POST", "/api/settlements/batch", json={
        "property_id": world.data["period_property"]["property"]["id"],
        "period_start": "2025-01-01", "period_end": "2025-12-31",
    })


@then("the finalized legacy statement is skipped with the clipped-period reason")
def legacy_skipped(world):
    assert world.response.status_code == 200, world.describe_response()
    result = world.response.json()
    assert result["created"] == result.get("errors", []) == []
    skipped, = result["skipped"]
    assert skipped["settlement_run_id"] == world.data["legacy_run"]["id"]
    assert skipped["reason"] == "Eine finalisierte Abrechnung deckt den gekürzten Mietzeitraum bereits ab."


@then("the draft legacy statement causes an overlap error")
def legacy_draft_error(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()["detail"]["code"] == "settlement_period_conflict"


@given("a person-based cost source and dated households for that property")
def person_based_cost(world):
    data = world.data["successive_tenants"]["A"]
    confirmed_period_cost(world, data, "MUELLBESEITIGUNG", "1234.56",
                          "2025-01-01", "2025-12-31", "PERSONENZAHL")
    world.data["household_units"] = [meter["unit_id"] for meter in world.data["water_meters"]]
    for unit_id in world.data["household_units"]:
        answer = world.act("PUT", f"/api/units/{unit_id}/household", json=[
            {"valid_from": "2025-01-01", "persons": 2, "is_vacancy": False},
        ])
        assert answer.status_code == 200, world.describe_response()
    world.data["manual_run"] = world.run(create(world.actor, "/api/settlements", statement(data, "2025-01-01", "2025-12-31")))


@when("the manager opens the structured inputs of tenant A's clipped statement")
@browser_step
async def open_manual_inputs(browser_world):
    world = browser_world.world
    run = world.data["manual_run"]
    page = browser_world.page
    page.on("console", lambda message: browser_world.errors.append(message.text) if message.type == "error" else None)
    await browser_world.visit(f"/abrechnungen/{run['id']}")
    await page.get_by_role("button", name="Strukturierte Eingaben anzeigen", exact=True).click()


@then("annual consumption and saved household history are accessible on desktop and mobile")
@browser_step
async def manual_input_hints(browser_world, request):
    import re

    from tests.bdd.report import artifact_directory, attach_artifact

    page = browser_world.page
    assert "/abrechnungen/" in page.url
    assert await page.title() == "Verwalino"
    await expect(page.get_by_role("heading", name="Verbrauch", exact=True)).to_be_visible()
    directory = artifact_directory(request.node)
    for width in (1280, 360):
        await page.set_viewport_size({"width": width, "height": 1000})
        if width == 360:
            await expect(page.locator("aside")).to_have_count(0)
        await page.get_by_role("heading", name="Verbrauch", exact=True).scroll_into_view_if_needed()
        await expect(page.get_by_text("Verbrauch der Einheit im gesamten Objekt-Abrechnungsjahr eingeben, auch bei gekürztem Mietzeitraum.", exact=True)).to_be_visible()
        await expect(page.get_by_role("heading", name="Personenzahl", exact=True)).to_be_visible()
        await expect(page.get_by_text("Personenzahlen und Leerstand in der Haushaltshistorie jeder Einheit pflegen. Die Abrechnung verwendet die gespeicherten Personentage.", exact=True)).to_be_visible()
        await expect(page.get_by_label(re.compile(r"^Personenzahl \("))).to_have_count(0)
        await expect(page.get_by_role("link", name=re.compile(r"^Haushalt für Einheit .* bearbeiten$"))).to_have_count(2)
        field = page.get_by_role("textbox", name="Verbrauch (1)", exact=True)
        await field.fill("1000")
        await expect(field).to_have_value("1000")
        if directory:
            capture = directory / f"settlement-inputs-{width}.png"
            await page.screenshot(path=str(capture), full_page=True, animations="disabled")
            attach_artifact(request.node, capture)
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        property_id = browser_world.world.data["successive_tenants"]["A"]["property"]["id"]
        for number, unit_id in enumerate(browser_world.world.data["household_units"], start=1):
            link = page.get_by_role("link", name=f"Haushalt für Einheit {number} bearbeiten", exact=True)
            path = f"/objekte/{property_id}/einheiten/{unit_id}"
            await expect(link).to_have_attribute("href", path)
            await link.click()
            await expect(page).to_have_url(re.compile(re.escape(path) + "$"))
            await expect(page.get_by_role("heading", name="Personen im Haushalt", exact=True)).to_be_visible()
            await expect(page.get_by_text("2 Personen ab 01.01.2025", exact=True)).to_be_visible()
            await page.go_back()
            await page.get_by_role("button", name="Strukturierte Eingaben anzeigen", exact=True).click()
    assert not browser_world.errors


def scoped_statement(world, scope, start, end):
    return world.act("POST", "/api/settlements", json={
        "property_id": world.data["property"]["id"], "lease_agreement_id": world.data["leases"][0]["id"],
        "accounting_scope_id": scope["id"], "period_start": start, "period_end": end})


@given("a tenancy whose statements are kept in two accounting scopes")
def two_scope_tenancy(world, seed_data, period_data_cleanup):
    rental(world, seed_data)
    world.data["scopes"] = [world.data["scope"], create_scope(world, world.data["user_id"], "Zweiter Mietkreis")]


@given("twelve monthly advances of 100 euros were booked in the first scope")
def scoped_monthly_advances(world):
    lease, = world.data["leases"]
    answer = world.act("PATCH", f"/api/leases/{lease['id']}", json={"valid_to": "2026-12-31"})
    assert answer.status_code == 200, world.describe_response()
    data = {"lease": lease, "tenant": world.data["tenants"][0], "account": bank_account(world)}
    for month in range(1, 13):
        world.run(booked(world.actor, data, 2026, month, value_date=f"2026-{month:02d}-05"))


@given(parsers.parse("the annual derived statement was finalized in the {scope} scope"))
def finalized_scoped_annual_statement(world, scope):
    index = {"first": 0, "second": 1}[scope]
    answer = scoped_statement(world, world.data["scopes"][index], "2026-01-01", "2026-12-31")
    assert answer.status_code == 201, world.describe_response()
    run_id = answer.json()["id"]
    url = f"/api/settlements/{run_id}"
    derived = world.act("PATCH", url + "/advance-payments-derived", params={"period_year": 2026})
    assert derived.status_code == 200, world.describe_response()
    values = {"advance_payments_total": "1200.00", "heating_advance_payments_total": "0.00"}
    world.run(attest_fixture(world.actor, "settlement", run_id, {
        **values, "advance_payments_source": "DERIVED", "heating_advance_payments_source": "DERIVED",
    }))
    answer = world.act("POST", url + "/finalize", json={})
    assert answer.status_code == 200, world.describe_response()
    assert Decimal(answer.json()["advance_payments_total"]) == Decimal("1200.00")


LEASE_END_REFUSAL = "Das Mietende würde Vorauszahlungen der finalisierten Abrechnung vom 01.01.2026 bis 31.12.2026 ändern."


@when("the manager moves the lease end to 30 September 2026")
def shorten_scoped_lease(world):
    lease, = world.data["leases"]
    world.act("PATCH", f"/api/leases/{lease['id']}", json={"valid_to": "2026-09-30"})


@then("the refusal names the finalized statement's period and the lease still ends on 31 December 2026")
def scoped_lease_end_refusal(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()["detail"] == {
        "code": "lease_end_conflicts_finalized_statement", "message": LEASE_END_REFUSAL,
    }
    answer = world.act("GET", "/api/leases", params={"unit_id": world.data["units"][0]["id"]})
    assert answer.status_code == 200, world.describe_response()
    lease, = answer.json()
    assert lease["valid_to"] == "2026-12-31"


@when("the manager enters 30 September 2026 as the lease end in the unit page")
@browser_step
async def shorten_lease_in_browser(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await page.goto(f"/objekte/{data['property']['id']}/einheiten/{data['units'][0]['id']}")
    await page.get_by_role("button", name="Bearbeiten / beenden", exact=True).click()
    await fill_date(page.get_by_label("Vertragsende", exact=True), "2026-09-30")
    await page.get_by_role("button", name="Speichern", exact=True).click()


@then("the lease form shows the finalized statement's period at desktop and mobile widths")
@browser_step
async def lease_end_refusal_in_browser(browser_world, request):
    from tests.bdd.report import artifact_directory, attach_artifact

    page = browser_world.page
    alert = page.locator("#lease-form-error")
    await expect(alert).to_be_visible()
    directory = artifact_directory(request.node)
    for width in (1280, 360):
        await page.set_viewport_size({"width": width, "height": 860})
        await alert.evaluate("element => element.scrollIntoView({block: 'center'})")
        if directory:
            capture = directory / f"lease-end-refusal-{width}.png"
            await page.screenshot(path=str(capture), animations="disabled")
            attach_artifact(request.node, capture)
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    await expect(alert).to_have_text(LEASE_END_REFUSAL)
    await expect_date(page.get_by_label("Vertragsende", exact=True), "2026-09-30")
    await page.reload()
    await page.get_by_role("button", name="Bearbeiten / beenden", exact=True).click()
    await expect_date(page.get_by_label("Vertragsende", exact=True), "2026-12-31")
    assert not browser_world.errors


@given("the first scope holds the January through June 2026 statement")
def first_scope_statement(world):
    answer = scoped_statement(world, world.data["scopes"][0], "2026-01-01", "2026-06-30")
    assert answer.status_code == 201, world.describe_response()


@when("the manager tries to create the April through December 2026 statement in the second scope")
def overlapping_other_scope(world):
    world.data["before"] = len(world.act("GET", "/api/settlements", params={"property_id": world.data["property"]["id"]}).json())
    world.response = scoped_statement(world, world.data["scopes"][1], "2026-04-01", "2026-12-31")


@then("the statement is refused because the tenancy already has an overlapping statement")
def refused_by_other_scope(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()["detail"] == {
        "code": "settlement_period_conflict",
        "message": "Für diesen Mietvertrag existiert bereits eine Abrechnung mit überschneidendem Zeitraum."}
    count = len(world.act("GET", "/api/settlements", params={"property_id": world.data["property"]["id"]}).json())
    assert count == world.data["before"]


@given("the tenancy has unclassified drafts for January through June 2026 and April through December 2026")
def unclassified_overlapping_drafts(world):
    world.data["drafts"] = []
    for start, end in (("2026-01-01", "2026-06-30"), ("2026-04-01", "2026-12-31")):
        answer = world.act("POST", "/api/settlements", json={
            "property_id": world.data["property"]["id"], "lease_agreement_id": world.data["leases"][0]["id"],
            "period_start": start, "period_end": end})
        assert answer.status_code == 201, world.describe_response()
        world.data["drafts"].append(answer.json())


def classify_draft(world, draft, scope):
    return world.act("POST", f"/api/accounting-scopes/{world.data['scopes'][scope]['id']}/bindings", json={
        "resource_type": "settlement_run", "resource_id": world.data["drafts"][draft]["id"], "reason": "Bestehende Abrechnung zuordnen"})


@when("the manager classifies the January through June 2026 draft into the first scope")
def classify_first_draft(world):
    answer = classify_draft(world, 0, 0)
    assert answer.status_code == 201, world.describe_response()


@when("the manager tries to classify the April through December 2026 draft into the second scope")
def classify_second_draft(world):
    world.data["before"] = len(world.act("GET", "/api/settlements", params={"property_id": world.data["property"]["id"]}).json())
    world.response = classify_draft(world, 1, 1)


@then("the April through December 2026 draft can still be classified into the first scope")
def second_draft_still_unclassified(world):
    answer = classify_draft(world, 1, 0)
    assert answer.status_code == 201, world.describe_response()


@when("the manager creates the January through June 2026 statement in the second scope")
def identical_other_scope(world):
    world.response = scoped_statement(world, world.data["scopes"][1], "2026-01-01", "2026-06-30")


@then("the second scope holds its own January through June 2026 statement")
def second_scope_statement(world):
    assert world.response.status_code == 201, world.describe_response()
    assert (world.response.json()["period_start"], world.response.json()["period_end"]) == ("2026-01-01", "2026-06-30")
