"""Automated twin of the Sparkasse import and transaction review in journey 2."""
from decimal import Decimal
from pathlib import Path
import os

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_bank import anna_april_receipt, open_transactions, return_to_transactions, review_transaction
from tests.bdd.steps.browser_common import button, choose, field, native

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "journeys" / "sparkasse_statement.feature"))


@given("Anna's dwelling has a long descriptive name")
def long_dwelling(world):
    response = world.act("PUT", f"/api/units/{world.data['units'][0]['id']}", json={
        "number": "Wohnung 1 mit Wintergarten am langen Sonnenhof",
    })
    assert response.status_code == 200, world.describe_response()


@when(parsers.parse("the manager opens Anna's April split at {width:d} px"))
def open_split(browser_world, width):
    async def run():
        page = browser_world.page
        await page.set_viewport_size({"width": width, "height": 900})
        await open_transactions(browser_world)
        row = anna_april_receipt(browser_world)
        review = row.get_by_role("button", name="Umsatz prüfen", exact=False)
        await review.focus()
        await review.press("Enter")
        dossier = page.get_by_role("region", name="Umsatzakte", exact=True)
        await expect(dossier).to_contain_text("Vorgeschlagene Zuordnung")
        await expect(dossier).to_contain_text("Buchung: 07.04.2026")
        await expect(dossier).to_contain_text("Umsatz: 800,00 €")
        await expect(dossier).to_contain_text("Bankkonto: " + browser_world.world.data["account"]["label"])
        assert await page.locator("main").evaluate("e => e.scrollWidth <= e.clientWidth")
        if width < 900:
            await expect(review).not_to_be_visible()
            await expect(dossier.get_by_role("heading", name="Umsatzakte")).to_be_focused()
            await return_to_transactions(page)
            await expect(review).to_be_focused()
            await review_transaction(page, row)
        else:
            await expect(row).to_be_visible()
        await button(dossier, "Aufteilen").click()
        dialog = page.get_by_role("dialog", name="Umsatz aufteilen")
        await expect((await native(field(dialog, "Mietvertrag").first)).locator("option:checked")).to_contain_text("Wintergarten")
        await field(dialog, "Notiz").first.fill("Nur zur Prüfung")
        await button(dialog, "Abbrechen").click()
        await expect(dossier).to_contain_text("Neu")
        await expect(dossier).to_contain_text("Vorgeschlagene Zuordnung")
        await button(dossier, "Aufteilen").click()
        await expect(field(dialog, "Notiz").first).to_have_value("")
    browser_world.run(run())


@then("the split explanation and labelled fields fit the dialog")
def split_layout(browser_world, tmp_path):
    async def run():
        page = browser_world.page
        dialog = page.get_by_role("dialog", name="Umsatz aufteilen", exact=True)
        width = page.viewport_size["width"]
        directory = Path(__file__).resolve().parents[3] / "docs/assets/design/split-dialog" if os.getenv("VERWALINO_CAPTURE_DESIGN") == "1" else tmp_path
        directory.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(directory / f"after-{width}.png"), animations="disabled")
        bounds = await dialog.bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
        assert await dialog.evaluate("e => e.scrollWidth <= e.clientWidth"), "split content overflows horizontally"
        description = page.locator(f'#{await dialog.get_attribute("aria-describedby")}')
        await expect(description).to_have_text(
            "Anna Beispiel · 800,00 € · Eingang. Splitbeträge immer positiv, z. B. 700,00."
        )
        await expect(dialog.locator(".bank-selected-target").first).to_have_text(
            "Anna Beispiel · Einheit Wohnung 1 mit Wintergarten am langen Sonnenhof · ab 01.01.2026 (laufend)"
        )
        assert await description.evaluate("e => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight")
        for row in await dialog.get_by_role("group", name="Splitzeile").all():
            for control in await row.locator("input, [role=combobox]").all():
                assert await control.evaluate("""e => {
                    const caption = document.createRange();
                    caption.selectNodeContents(e.closest('label').firstChild);
                    const text = caption.getBoundingClientRect(), box = e.getBoundingClientRect();
                    return Math.abs(box.top - text.bottom - 6) <= .5 && Math.abs(box.left - text.left) <= .5;
                }"""), "label does not sit above its field"
                assert await control.evaluate("e => { const r = e.getBoundingClientRect(), d = e.closest('[role=dialog]').getBoundingClientRect(); return r.left >= d.left && r.right <= d.right; }")
            for label in ("Mietvertrag", "Notiz"):
                assert await field(row, label).evaluate("e => Math.abs(e.getBoundingClientRect().width - e.closest('fieldset').clientWidth + parseFloat(getComputedStyle(e.closest('fieldset')).paddingLeft) + parseFloat(getComputedStyle(e.closest('fieldset')).paddingRight)) < 3"), f"{label} does not span the row"
    browser_world.run(run())


@when("the manager corrects the split to 650 EUR rent and 150 EUR advance with a note")
def correct_split(browser_world, tmp_path):
    async def run():
        page = browser_world.page
        dialog = page.get_by_role("dialog", name="Umsatz aufteilen", exact=True)
        await field(dialog, "Notiz").first.fill("April geprüft: Teilzahlung")
        await field(dialog, "Betrag (EUR)").first.fill("650,01")
        await field(dialog, "Betrag (EUR)").nth(1).fill("150,00")
        await button(dialog, "Zuordnung buchen").click()
        await expect(dialog.get_by_role("alert")).to_have_text("Die Summe der positiven Splitbeträge muss den Umsatz vollständig abdecken.")
        await expect(field(dialog, "Notiz").first).to_have_value("April geprüft: Teilzahlung")
        await expect(field(dialog, "Betrag (EUR)").first).to_have_value("650,01")
        await expect(field(dialog, "Betrag (EUR)").nth(1)).to_have_value("150,00")
        await expect(dialog.get_by_text("Restbetrag: -0,01 €", exact=True)).to_be_visible()
        await field(dialog, "Betrag (EUR)").first.fill("650,00")
        await expect(dialog.get_by_text("Restbetrag: 0,00 €", exact=True)).to_be_visible()
        submit = button(dialog, "Zuordnung buchen")
        cancel = button(dialog, "Abbrechen")
        await submit.scroll_into_view_if_needed()
        await expect(submit).to_be_in_viewport()
        await expect(cancel).to_be_in_viewport()
        a, b = await submit.bounding_box(), await cancel.bounding_box()
        if page.viewport_size["width"] < 900:
            assert abs(b["y"] - a["y"] - a["height"] - 8) <= 0.5, (a, b)
            assert abs(a["x"] - b["x"]) <= 0.5 and abs(a["width"] - b["width"]) <= 0.5, (a, b)
        else:
            assert abs(a["y"] - b["y"]) < 2 and b["x"] >= a["x"] + a["width"], "actions are not in one bottom row"
        directory = Path(__file__).resolve().parents[3] / "docs/assets/design/split-dialog" if os.getenv("VERWALINO_CAPTURE_DESIGN") == "1" else tmp_path
        await page.screenshot(path=str(directory / f"after-actions-{page.viewport_size['width']}.png"), animations="disabled")
        await submit.click()
        await expect(dialog).not_to_be_visible()
        await expect(await native(field(page, "Status"))).to_have_value("NEU")
        await expect(page.get_by_role("status")).to_contain_text("Umsatz zugeordnet.")
        await expect(page.get_by_role("status")).to_contain_text("Anna Beispiel")
        await expect(page.get_by_role("status").get_by_role("link", name="Kaltmiete · 650,00 €")).to_be_visible()
        await expect(page.get_by_role("status").get_by_role("link", name="Betriebskosten-Vorauszahlung · 150,00 €")).to_be_visible()
        await expect(anna_april_receipt(browser_world)).to_have_count(0)
    browser_world.run(run())


@then("Anna's April receipt remains assigned after reload")
def split_persisted(browser_world):
    async def run():
        await browser_world.page.reload()
        await choose(field(browser_world.page, "Status"), "ZUGEORDNET")
        row = anna_april_receipt(browser_world)
        await expect(row).to_contain_text("Zugeordnet")
        dossier = await review_transaction(browser_world.page, row)
        await expect(dossier).to_contain_text("Zuordnung gespeichert")
        await expect(button(dossier, "Aufteilen")).to_have_count(0)
        await expect(dossier.get_by_text("Vorgeschlagene Zuordnung", exact=True)).to_have_count(0)
        account_id = browser_world.world.data["account"]["id"]
        response = await browser_world.context.request.get("/api/bank-transactions", params={
            "bank_account_id": account_id, "status": "ZUGEORDNET",
        })
        assert response.ok, await response.text()
        receipt, = [item for item in (await response.json())["items"] if
                    item["booking_date"] == "2026-04-07" and item["counterparty_name"] == "Anna Beispiel"]
        response = await browser_world.context.request.get("/api/payments", params={"bank_account_id": account_id})
        assert response.ok, await response.text()
        linked = [payment for payment in await response.json() if payment["bank_transaction_id"] == receipt["id"]]
        assert sorted((payment["payment_type"], Decimal(payment["amount"])) for payment in linked) == [
            ("KALTMIETE", Decimal("650.00")), ("NK_VORAUSZAHLUNG", Decimal("150.00")),
        ]
        assert all(payment["status"] == "booked" and payment["lease_agreement_id"] == browser_world.world.data["leases"][0]["id"]
                   for payment in linked)
    browser_world.run(run())
