"""Payment, bank and reminder states beyond the initial routes."""
import hashlib
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_bank import return_to_transactions, review_transaction, statement, transaction, unbroken_receipt_texts
from tests.bdd.steps.browser_common import browser_step, button, choose, confirm_in_app, field, fill_date, ledger
from tests.bdd.steps.browser_design_audit import audit, capture
from tests.bdd.steps.browser_dunning import confirm_batch, preview_batch
from tests.bdd.steps.browser_setup import create, unbroken

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p2.feature"))


@given(parsers.parse("the payment design walk has {count:d} payments and transactions"))
def payment_records(world, count):
    data = world.data
    for month in range(1, count + 1):
        data["payment"] = create(world, "/api/payments", {
            "accounting_scope_id": data["scope"]["id"], "bank_account_id": data["account"]["id"],
            "lease_agreement_id": data["leases"][0]["id"], "tenant_profile_id": data["tenants"][0]["id"],
            "payment_type": "KALTMIETE", "direction": "IN", "amount": "700.00",
            "value_date": f"2026-{month:02}-01", "period_year": 2026, "period_month": month,
            **({"note": unbroken("Notiz", hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8])} if data.get("unbroken") else {}),
        })
    csv = b"\n".join(statement(world).splitlines()[:count + 1]) + b"\n"
    response = world.act("POST", f"/api/bank-accounts/{data['account']['id']}/imports",
                         params={"dry_run": "false"}, files={"file": ("receipts.csv", csv, "text/csv")})
    assert response.status_code == 200, world.describe_response()


async def check(page, names, state):
    await page.wait_for_load_state("networkidle")
    checks = names + (" dialog footer" if await page.get_by_role("dialog").count() else "")
    failures = await audit(page, checks)
    assert not failures, f"{state}: " + "\n".join(failures)
    await capture(page, f"p2-{state}")


@then(parsers.parse('the payment actions and results pass "{names}"'))
@browser_step
async def payment_actions(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit("/zahlungen")
    await button(page, "SEPA-Lastschrift öffnen").click()
    await browser_world.select("SEPA-Bankkonto *", data["account"]["id"])
    await browser_world.scope()
    await button(page, "SEPA-Konfiguration laden").click()
    await expect(field(page, "Monat *")).to_contain_text("Bitte ausdrücklich wählen")
    await check(page, names, "sepa")
    await browser_world.visit("/zahlungen/" + data["payment"]["id"])
    for action in ("Entwurf verwerfen", "Buchen", "Stornieren"):
        await button(page, "Stornieren (Gegenbuchung)" if action == "Stornieren" else action).click()
        await page.get_by_role("dialog").wait_for()
        await check(page, names, action.split()[0].lower())
        await confirm_in_app(page, action, accept=action == "Buchen")
    await browser_world.row("Status", "Gebucht")
    await check(page, names, "booked")
    # As in the foundation walk, a read-only response supplies the imported draft.
    # Cancel its confirmation so this fixture can never submit a release.
    payout = {
        "id": "payout", "property_id": data["property"]["id"], "bank_account_id": data["account"]["id"],
        "bank_transaction_id": "import", "payment_type": "RUECKLAGENENTNAHME", "amount": "1250.00",
        "direction": "OUT", "value_date": "2026-03-02", "status": "draft",
    }
    await page.route("**/api/payments/payout", lambda route: route.fulfill(json=payout))
    await browser_world.visit("/zahlungen/payout")
    await button(page, "Zuordnung lösen").click()
    await page.get_by_role("dialog").wait_for()
    await check(page, names, "release")
    await confirm_in_app(page, "Zuordnung lösen", accept=False)
    await ledger(browser_world)
    await check(page, names, "rent")
    await browser_world.visit("/offene-posten")
    await browser_world.scope()
    await fill_date(field(page, "Zeitraum von *"), "2026-01-01")
    await fill_date(field(page, "Zeitraum bis *"), "2026-12-31")
    await button(page, "Offene Posten laden").click()
    await page.locator("tbody tr").first.wait_for()
    await check(page, names, "open-items")


@then(parsers.parse('the reminder selection and confirmation pass "{names}"'))
@browser_step
async def reminder_selection(browser_world, names):
    await preview_batch(browser_world)
    await check(browser_world.page, names, "batch")
    await confirm_batch(browser_world)
    await check(browser_world.page, names, "batch-dialog")


@then(parsers.parse('the draft confirmations pass "{names}"'))
@browser_step
async def reminder_confirmations(browser_world, names):
    page = browser_world.page
    recipient = {"person_id": str(browser_world.world.data["people"][0].id),
                 "name": "Erika Mustermann", "email": "erika@example.test"}
    attempts = [{**recipient, "id": str(i), "status": "failed", "created_at": f"2026-03-0{i}T10:00:00Z",
                 "completed_at": f"2026-03-0{i}T10:00:01Z"} for i in (2, 3)]
    await page.route("**/api/mail/dunning/*", lambda route: route.fulfill(
        json={"recipients": [recipient], "attempts": attempts, "blocker": None}))
    await browser_world.visit(browser_world.world.data["notice_url"])
    for action in ("Entwurf verwerfen", "Mahnung ausgeben"):
        await button(page, action).click()
        await page.get_by_role("dialog").wait_for()
        await check(page, names, "notice-" + action.split()[0].lower())
        await confirm_in_app(page, action, accept=action == "Mahnung ausgeben")
    await expect(page.get_by_role("region", name="E-Mail-Versand").locator("tbody tr")).to_have_count(2)


@then(parsers.parse('the issued reminder with dispatch history passes "{names}"'))
@browser_step
async def issued_reminder(browser_world, names):
    await check(browser_world.page, names, "issued")


@then(parsers.parse('the bank review and split dialog pass "{names}"'))
@browser_step
async def bank_review(browser_world, names):
    page = browser_world.page
    await browser_world.visit(f"/bankkonten/{browser_world.world.data['account']['id']}/umsaetze")
    await button(page, "Kontoauszug importieren").click()
    world = browser_world.world
    # A file name is a free text too: the chosen file shows it.
    name = unbroken("Auszug", "", length=70) + ".csv" if world.data.get("unbroken") else "receipts.csv"
    await field(page, "Kontoauszug").set_input_files({"name": name, "mimeType": "text/csv", "buffer": statement(world)})
    await button(page, "Vorschau erstellen").click()
    await button(page, "Übernehmen").wait_for()
    await check(page, names, "import-preview")
    await browser_world.visit(f"/bankkonten/{browser_world.world.data['account']['id']}/umsaetze")
    dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Februar 2026"))
    await check(page, names, "review")
    if browser_world.world.data.get("unbroken"):
        await return_to_transactions(page)
        purpose = unbroken_receipt_texts(browser_world.world)[1]
        dossier = await review_transaction(page, transaction(browser_world, purpose))
        await check(page, names, "review-unbroken")
        await return_to_transactions(page)
        dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Februar 2026"))
    await button(dossier, "Aufteilen").click()
    await page.get_by_role("dialog").wait_for()
    await check(page, names, "split")
    await page.keyboard.press("Escape")


@then(parsers.parse('the assigned and ignored transactions pass "{names}"'))
@browser_step
async def bank_results(browser_world, names):
    page = browser_world.page
    for status, purpose in (("ZUGEORDNET", "Warmmiete Januar 2026"), ("IGNORIERT", "Nichtmiete ignorieren")):
        await choose(field(page, "Status"), status)
        await transaction(browser_world, purpose).wait_for()
        await check(page, names, status.lower())
