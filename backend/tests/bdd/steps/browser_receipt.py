"""A new version of the receipt of a confirmed cost item, through the real receipt page (issue #436).

The receipt and its confirmed cost item are created through the API, the way an earlier session left them; the
manager's part runs in the browser. Expected values are the domain's: a confirmed cost item and its receipt are never
changed in place, so the new version lives with the correction and the original keeps its first version.
"""
import asyncio
import os
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.browser_common import browser_step, button
from tests.bdd.steps.browser_scope_forms import unique
from tests.bdd.steps.browser_setup import create, create_scope
from tests.declaration_fixtures import make_text_pdf

ROOT = Path(__file__).resolve().parents[4]
DESKTOP, PHONE = {"width": 1280, "height": 900}, {"width": 360, "height": 800}
HEADING = "Neue Version hochladen"


async def _capture(browser_world, name: str | None, *, card: bool, settled: bool = True):
    """With ``VERWALINO_CAPTURE_DESIGN=1``: the receipt page at both widths for the PR and DESIGN.md.

    The files are ``docs/assets/design/receipt-version/<name>-<state>-<width>.png``; ``VERWALINO_CAPTURE_STATE`` names the
    state (``after`` unless a run on the previous frontend says ``before``). ``card`` limits the picture to the card
    „Neue Version hochladen“; otherwise it is the whole page. A previous frontend is captured as well. ``settled`` is
    false while a request is held on purpose, which the page never finishes waiting for.
    """
    if name is None or os.environ.get("VERWALINO_CAPTURE_DESIGN") != "1":
        return
    page = browser_world.page
    directory = ROOT / "docs/assets/design/receipt-version"
    directory.mkdir(parents=True, exist_ok=True)
    state = os.environ.get("VERWALINO_CAPTURE_STATE", "after")
    if settled:
        await page.wait_for_load_state("networkidle")
    for viewport in (DESKTOP, PHONE):
        await page.set_viewport_size(viewport)
        file = str(directory / f"{name}-{state}-{viewport['width']}.png")
        if card:
            await _version_card(page).screenshot(path=file)
        else:
            await page.screenshot(path=file, full_page=True)
    await page.set_viewport_size(DESKTOP)


def _shot(world, name: str) -> str | None:
    """The picture name: the scenario with a confirmed first correction has pictures of its own; a scenario that only sets up has none."""
    if "quiet" in world.data:
        return None
    return f"two-corrections-{name}" if "last_correction" in world.data else name


def _version_card(page):
    return page.locator(".card").filter(has=page.get_by_role("heading", name=HEADING, exact=True))


async def _open_receipt(browser_world):
    page = browser_world.page
    await browser_world.visit(f"/belege/{browser_world.world.data['receipt']['id']}")
    await expect(page.get_by_role("heading", name=HEADING, exact=True)).to_be_visible()


def _receipt_with_cost(world, seed_data, amount):
    """An uploaded receipt and the draft cost item made from it (the property and the scope are made once per scenario)."""
    if "property" not in world.data:
        world.data["property"] = create(world, "/api/properties", {
            "name": unique(world, world.data.get("property_name", "Belegkorrektur")), "management_type": "MISCH", "street": "Test 1", "zip_code": "12345", "city": "Test",
        })
        world.data["scope"] = create_scope(world, str(seed_data["user_a_admin_id"]), unique(world, "Belegkorrektur Mietkreis"))
    filename = world.data.get("receipt_filename", "rechnung-v1.pdf")
    answer = world.act("POST", "/api/invoice-documents/upload",
                       files={"file": (filename, make_text_pdf(f"Rechnung {amount},00 EUR"), "application/pdf")})
    assert answer.status_code == 201, world.describe_response()
    receipt = answer.json()
    category = next(row for row in world.look(world.actor, "/api/cost-categories").json() if row["code"] == "GRUNDSTEUER")
    cost = create(world, "/api/cost-entries", {
        "property_id": world.data["property"]["id"], "accounting_scope_id": world.data["scope"]["id"],
        "cost_category_id": category["id"], "cost_category_plan_version": category["plan_version"],
        "invoice_date": "2026-03-01", "service_period_from": "2026-01-01", "service_period_to": "2026-12-31",
        "gross_amount": f"{amount}.00", "tenant_apportionable": "UMLAGEFAEHIG", "source": "PDF_IMPORT",
        "source_document_id": receipt["id"], **({"document_number": world.data["cost_document_number"]} if "cost_document_number" in world.data else {}),
    }, keyed=True)
    world.data.update(receipt=receipt, cost=cost, amount=amount)
    return cost


@given(parsers.parse("a confirmed {amount:d} euro cost item with its receipt exists"))
def confirmed_cost_with_receipt(world, seed_data, amount):
    cost = _receipt_with_cost(world, seed_data, amount)
    answer = world.act("POST", f"/api/cost-entries/{cost['id']}/confirm")
    assert answer.status_code == 200, world.describe_response()


@given(parsers.parse("a {amount:d} euro cost item with its receipt was rejected before it was ever confirmed"))
def rejected_cost_with_receipt(world, seed_data, amount):
    # The receipt of the confirmed item above stays as it is; this scenario is about the receipt of the rejected one.
    cost = _receipt_with_cost(world, seed_data, amount)
    answer = world.act("POST", f"/api/cost-entries/{cost['id']}/reject")
    assert answer.status_code == 200, world.describe_response()


@when("the manager opens the receipt")
@when("the manager opens the first version of the receipt")
@browser_step
async def open_receipt(browser_world):
    await _open_receipt(browser_world)


@then("the page says in German that a correction of the cost item is needed first")
@browser_step
async def correction_first(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "no-correction", card=True)
    await expect(card).to_contain_text("Die Kostenposition dieses Belegs ist bestätigt und unveränderbar")
    await expect(card).to_contain_text("Zuerst muss für die Kostenposition eine Korrektur erstellt werden")
    await expect(card.get_by_role("link", name="Korrektur der Kostenposition erstellen")).to_have_attribute(
        "href", f"/kosten/{browser_world.world.data['cost']['id']}")
    # Nothing to upload into until the correction exists.
    await expect(button(card, "Version erstellen")).to_have_count(0)


@when(parsers.parse("the manager creates a correction of the cost item over {amount:d} euro"))
def create_correction(world, amount):
    answer = world.act("POST", f"/api/cost-entries/{world.data['cost']['id']}/correction", json={"gross_amount": f"{amount}.00"})
    assert answer.status_code == 201, world.describe_response()
    world.data["correction"] = world.data["open_correction"] = answer.json()


@when("the manager confirms that correction")
def confirm_correction(world):
    # A manual correction needs no receipt to be confirmed: the receipt still hangs on the original.
    answer = world.act("POST", f"/api/cost-entries/{world.data['correction']['id']}/confirm")
    assert answer.status_code == 200, world.describe_response()


@then("the page says in German that the last correction is confirmed and another one is needed first")
@browser_step
async def another_correction_first(browser_world):
    world = browser_world.world
    card = _version_card(browser_world.page)
    await _capture(browser_world, "two-corrections-confirmed", card=True)
    await expect(card).to_contain_text("Die letzte Korrektur der Kostenposition dieses Belegs ist bestätigt und unveränderbar")
    await expect(card).to_contain_text("Zuerst muss für diese Korrektur eine weitere Korrektur erstellt werden")
    await expect(card.get_by_role("link", name="Weitere Korrektur der Kostenposition erstellen")).to_have_attribute(
        "href", f"/kosten/{world.data['correction']['id']}")
    await expect(button(card, "Version erstellen")).to_have_count(0)


@when("the manager rejects the correction of the cost item")
def reject_correction(world):
    answer = world.act("POST", f"/api/cost-entries/{world.data['correction']['id']}/reject")
    assert answer.status_code == 200, world.describe_response()
    world.data["quiet"] = True


@then("the page says in German that the last correction was rejected and a new one is needed first")
@browser_step
async def rejected_correction_first(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "last-rejected", card=True)
    await expect(card).to_contain_text("Die letzte Korrektur der Kostenposition dieses Belegs wurde verworfen")
    await expect(card).to_contain_text("Zuerst muss eine neue Korrektur erstellt werden")
    await expect(card.get_by_role("link", name="Neue Korrektur der Kostenposition erstellen")).to_have_attribute(
        "href", f"/kosten/{browser_world.world.data['correction']['id']}")
    await expect(button(card, "Version erstellen")).to_have_count(0)
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)


@when("a receipt of its own is attached to that correction")
def attach_own_receipt(world):
    # An open correction takes a receipt of its own at upload (a draft needs one to be confirmed); the first receipt stays on the original.
    answer = world.act("POST", "/api/invoice-documents/upload", data={"cost_entry_id": world.data["correction"]["id"]},
                       files={"file": ("anderer-beleg.pdf", make_text_pdf("Anderer Beleg"), "application/pdf")})
    assert answer.status_code == 201, world.describe_response()
    world.data["other_receipt"] = answer.json()


@then("the page says in German that the correction has a receipt of its own and offers no upload")
@browser_step
async def correction_has_receipt(browser_world):
    world = browser_world.world
    card = _version_card(browser_world.page)
    await _capture(browser_world, "own-receipt", card=True)
    await expect(card).to_contain_text("An der Korrektur der Kostenposition hängt bereits ein anderer Beleg")
    await expect(card.get_by_role("link", name="Zum anderen Beleg")).to_have_attribute("href", f"/belege/{world.data['other_receipt']['id']}")
    await expect(button(card, "Version erstellen")).to_have_count(0)
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)


@then("the page says in German that the cost item was rejected and the receipt has to be uploaded anew")
@browser_step
async def rejected_item(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "rejected-item", card=True)
    await expect(card).to_contain_text("Die Kostenposition dieses Belegs wurde verworfen und wird nicht gezählt")
    await expect(card).to_contain_text("Eine neue Version des Belegs lässt sich daran nicht anhängen")
    await expect(card).to_contain_text("muss er unter „Belege“ erneut hochgeladen")
    await expect(card.get_by_role("link", name="Zu den Belegen")).to_have_attribute("href", "/belege")
    # No correction is possible on this item, so none is named, and nothing is promised.
    await expect(card).not_to_contain_text("Korrektur")
    await expect(card).not_to_contain_text("wird an die")
    await expect(button(card, "Version erstellen")).to_have_count(0)
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)


@when("the receipts on the open correction are not answered")
@browser_step
async def receipts_not_answered(browser_world):
    # A request that nobody answers until the scenario has looked: the page keeps waiting for it.
    asked, release, answered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    browser_world.world.data.update(receipts_asked=asked, receipts_release=release, receipts_answered=answered)

    async def hold(route):
        asked.set()
        await release.wait()
        try:
            await route.abort()
        finally:
            answered.set()
    await browser_world.page.route(_receipts_of_a_cost_item, hold)


@when("the receipts on the open correction cannot be read")
@browser_step
async def receipts_unreadable(browser_world):
    async def refuse(route):
        await route.fulfill(status=500, content_type="application/json", body='{"detail":"Internal error"}')
    await browser_world.page.route(_receipts_of_a_cost_item, refuse)


def _receipts_of_a_cost_item(url: str) -> bool:
    return "/api/invoice-documents?cost_entry_id=" in url


@then("the card only says in German that it is loading and offers no upload")
@browser_step
async def card_is_loading(browser_world):
    card = _version_card(browser_world.page)
    # The read of the receipts is under way and stays unanswered.
    data = browser_world.world.data
    await asyncio.wait_for(data["receipts_asked"].wait(), timeout=10)
    try:
        await _capture(browser_world, "loading", card=True, settled=False)
        await expect(card.get_by_role("status")).to_have_text("Lade…")
        # Nothing is promised about the correction before it is known whether another receipt hangs on it.
        await expect(card).not_to_contain_text("wird an die")
        await expect(card).not_to_contain_text("angehängt")
        await expect(card.get_by_role("link")).to_have_count(0)
        await expect(button(card, "Version erstellen")).to_have_count(0)
        await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)
    finally:
        # The held request is let go, so that no handler is left running when the page closes.
        data["receipts_release"].set()
        await asyncio.wait_for(data["receipts_answered"].wait(), timeout=10)


@then("the card says in German that the state could not be loaded and names no target")
@browser_step
async def card_is_unreadable(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "unreadable", card=True)
    await expect(card.get_by_role("alert")).to_have_text(
        "Der Stand der Kostenposition dieses Belegs konnte nicht geladen werden. Bitte die Seite neu laden. "
        "Beim Hochladen prüft das System, ob und wo die neue Version angehängt werden kann, und nennt andernfalls den Grund.")
    await expect(card).not_to_contain_text("wird an die")
    await expect(card.get_by_role("link")).to_have_count(0)
    # The upload stays: the API decides and explains a refusal.
    await expect(button(card, "Version erstellen")).to_have_count(1)


@when("the manager follows the link to the other receipt")
@browser_step
async def follow_other_receipt(browser_world):
    page = browser_world.page
    await _version_card(page).get_by_role("link", name="Zum anderen Beleg").click()
    await expect(page.get_by_role("heading", name="Beleg: anderer-beleg.pdf")).to_be_visible()


@then("the page of the other receipt offers the upload of a new version")
@browser_step
async def other_receipt_takes_upload(browser_world):
    card = _version_card(browser_world.page)
    await expect(card).to_contain_text("Die bestehende Version bleibt erhalten")
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(1)
    await expect(button(card, "Version erstellen")).to_have_count(1)


@then("the correction lists only its own receipt")
@browser_step
async def correction_lists_own_receipt(browser_world):
    assert await _linked_receipts(browser_world, browser_world.world.data["correction"]["id"]) == [["anderer-beleg.pdf", "v1", "Aktiv"]]


@then("the confirmed cost item still lists its receipt as the active first version")
@browser_step
async def original_keeps_active_receipt(browser_world):
    assert await _linked_receipts(browser_world, browser_world.world.data["cost"]["id"]) == [["rechnung-v1.pdf", "v1", "Aktiv"]]


@then("the page says in German that this version was replaced and links the current version")
@browser_step
async def replaced_version(browser_world):
    world = browser_world.world
    card = _version_card(browser_world.page)
    await _capture(browser_world, "replaced", card=True)
    await expect(card).to_contain_text("Diese Version des Belegs wurde ersetzt")
    await expect(card.get_by_role("link", name="Zur aktuellen Version")).to_have_attribute("href", f"/belege/{world.data['new_version']['id']}")
    await expect(button(card, "Version erstellen")).to_have_count(0)
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)


@when("the manager presses the upload button without choosing a file")
@browser_step
async def press_upload_without_file(browser_world):
    await button(_version_card(browser_world.page), "Version erstellen").click()


@then("the card asks in German for the file of the new version")
@browser_step
async def asks_for_file(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "no-file", card=True)
    await expect(card.get_by_role("alert")).to_have_text("Bitte zuerst die Datei der neuen Version auswählen.")
    await expect(button(card, "Version erstellen")).to_be_enabled()


@when("the manager opens the current version of the receipt")
@browser_step
async def open_current_version(browser_world):
    page = browser_world.page
    await browser_world.visit(f"/belege/{browser_world.world.data['new_version']['id']}")
    await expect(page.get_by_role("heading", name=HEADING, exact=True)).to_be_visible()


@then("the page says in German that the correction of this receipt was rejected and a new one is needed first")
@browser_step
async def own_correction_rejected(browser_world):
    card = _version_card(browser_world.page)
    await _capture(browser_world, "own-correction-rejected", card=True)
    # The receipt hangs on the rejected correction itself: the sentence is about its cost item, which is no confirmed one.
    await expect(card).to_contain_text("Die Kostenposition dieses Belegs ist eine Korrektur und wurde verworfen")
    await expect(card).to_contain_text("Zuerst muss eine neue Korrektur erstellt werden")
    await expect(card).not_to_contain_text("bestätigt und unveränderbar")
    await expect(card.get_by_role("link", name="Neue Korrektur der Kostenposition erstellen")).to_have_attribute(
        "href", f"/kosten/{browser_world.world.data['correction']['id']}")
    await expect(button(card, "Version erstellen")).to_have_count(0)
    await expect(card.get_by_label("Datei der neuen Version", exact=True)).to_have_count(0)


@then("the page says in German that the new version goes to the correction made after the rejected one")
@browser_step
async def goes_past_own_rejected_correction(browser_world):
    world = browser_world.world
    card = _version_card(browser_world.page)
    await _capture(browser_world, "own-correction-rejected-followed", card=True)
    await expect(card).to_contain_text("Die neue Version wird an die Korrektur der Kostenposition angehängt; die bestehende Version bleibt an der verworfenen Kostenposition erhalten")
    await expect(card).not_to_contain_text("bestätigt")
    await expect(card.get_by_role("link", name="Zur Korrektur der Kostenposition")).to_have_attribute(
        "href", f"/kosten/{world.data['last_correction']['id']}")
    await expect(button(card, "Version erstellen")).to_be_visible()


@when("the manager uploads a new version on the page of the current receipt")
@browser_step
async def upload_on_current_version(browser_world):
    world, page = browser_world.world, browser_world.page
    await page.get_by_label("Datei der neuen Version", exact=True).set_input_files({
        "name": "rechnung-v3.pdf", "mimeType": "application/pdf",
        "buffer": make_text_pdf(f"Rechnung {world.data['open_correction']['gross_amount']} EUR (nochmals korrigiert)"),
    })
    async with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/version")) as pending:
        await button(_version_card(page), "Version erstellen").click()
    answer = await pending.value
    assert answer.status == 201, await answer.text()
    world.data["third_version"] = await answer.json()


@then("the correction made after the rejected one lists the newest version of the receipt")
@browser_step
async def newest_version_on_last_correction(browser_world):
    world = browser_world.world
    last = world.data["last_correction"]
    assert world.data["third_version"]["cost_entry_id"] == last["id"], world.data["third_version"]
    assert await _linked_receipts(browser_world, last["id"]) == [["rechnung-v3.pdf", "v3", "Aktiv"]]


@then("the rejected correction lists its version of the receipt as replaced")
@browser_step
async def rejected_correction_lists_replaced(browser_world):
    # The version that hung on the rejected correction is not moved: it stays there as the replaced second version.
    assert await _linked_receipts(browser_world, browser_world.world.data["correction"]["id"]) == [["rechnung-v2.pdf", "v2", "Ersetzt"]]


@when(parsers.parse("the manager creates a correction of the last correction over {amount:d} euro"))
def create_correction_of_correction(world, amount):
    answer = world.act("POST", f"/api/cost-entries/{world.data['open_correction']['id']}/correction", json={"gross_amount": f"{amount}.00"})
    assert answer.status_code == 201, world.describe_response()
    world.data["last_correction"] = world.data["open_correction"] = answer.json()


@when("the manager uploads a new version on the receipt page")
@browser_step
async def upload_new_version(browser_world):
    await _upload_new_version(browser_world)


@when("the manager replaces the first version by uploading a new one")
@browser_step
async def replace_first_version(browser_world):
    # Set-up of a scenario about the replaced version: the pictures of the upload are those of the scenarios above.
    browser_world.world.data["quiet"] = True
    await _upload_new_version(browser_world)


async def _upload_new_version(browser_world):
    world, page = browser_world.world, browser_world.page
    await _open_receipt(browser_world)
    card = _version_card(page)
    # With two corrections the page names the last one: the first is confirmed and cannot take the receipt.
    last = "last_correction" in world.data
    await expect(card).to_contain_text("wird an die letzte Korrektur der Kostenposition angehängt" if last else "wird an die Korrektur der Kostenposition angehängt")
    await expect(card.get_by_role("link", name="Zur letzten Korrektur der Kostenposition" if last else "Zur Korrektur der Kostenposition")).to_have_attribute(
        "href", f"/kosten/{world.data['open_correction']['id']}")
    await page.get_by_label("Datei der neuen Version", exact=True).set_input_files({
        "name": "rechnung-v2.pdf", "mimeType": "application/pdf",
        "buffer": make_text_pdf(f"Rechnung {world.data['open_correction']['gross_amount']} EUR (korrigiert)"),
    })
    await _capture(browser_world, _shot(world, "with-correction"), card=True)
    async with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/version")) as pending:
        await button(card, "Version erstellen").click()
    answer = await pending.value
    await _capture(browser_world, _shot(world, "uploaded"), card=False)
    assert answer.status == 201, await answer.text()
    world.data["new_version"] = await answer.json()


async def _linked_receipts(browser_world, cost_id: str):
    """The rows of „Verknüpfte Belege“ on the cost item: file name, version and status of each, as the page writes them („Aktiv“, „Ersetzt“)."""
    page = browser_world.page
    await browser_world.visit(f"/kosten/{cost_id}")
    card = page.locator(".card").filter(has=page.get_by_role("heading", name="Verknüpfte Belege", exact=True))
    rows = card.locator("tbody tr")
    await rows.first.wait_for()
    return [[(await cell.inner_text()).strip() for cell in await row.locator("td").all()][:3] for row in await rows.all()]


@then(parsers.re(r"the (?:open )?correction lists the new version of the receipt"))
@browser_step
async def correction_lists_new_version(browser_world):
    world = browser_world.world
    open_correction = world.data["open_correction"]
    assert world.data["new_version"]["cost_entry_id"] == open_correction["id"], world.data["new_version"]
    assert await _linked_receipts(browser_world, open_correction["id"]) == [["rechnung-v2.pdf", "v2", "Aktiv"]]


@then("the confirmed correction lists no receipt")
@then("the rejected correction lists no receipt")
@then("the correction lists no receipt")
def confirmed_correction_lists_none(world):
    answer = world.look(world.actor, f"/api/invoice-documents?cost_entry_id={world.data['correction']['id']}")
    assert (answer.status_code, answer.json()) == (200, []), answer.text


@then("the confirmed cost item lists only the first version of the receipt")
@browser_step
async def original_lists_first_version(browser_world):
    cost = browser_world.world.data["cost"]
    assert await _linked_receipts(browser_world, cost["id"]) == [["rechnung-v1.pdf", "v1", "Ersetzt"]]


@then("the confirmed cost item and its first version are unchanged")
def original_unchanged(world):
    cost = world.data["cost"]
    # The cost item is as it was confirmed, and its receipt is still the first version with the same content.
    kept = world.look(world.actor, f"/api/cost-entries/{cost['id']}").json()
    assert (kept["status"], kept["gross_amount"], kept["superseded_by_id"]) == ("confirmed", f"{world.data['amount']}.00", world.data["correction"]["id"]), kept
    first = world.look(world.actor, f"/api/invoice-documents/{world.data['receipt']['id']}").json()
    assert first["content_sha256"] == world.data["receipt"]["content_sha256"] and first["cost_entry_id"] == cost["id"], first
