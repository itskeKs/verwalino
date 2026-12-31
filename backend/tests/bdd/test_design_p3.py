"""P3 exercises the same evidence chain as the inbox review journey."""
import asyncio
import hashlib
import re
import uuid
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from app.declarations.schemas import EvidencePayload, RuleEffect, RuleExtractionOutput, RulePayload, RuleScope
from tests import offline_declaration_import
from tests.bdd.steps.browser_common import answer_second_factor, browser_step, button, choose
from tests.bdd.steps.browser_declaration import extract_declaration
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_inbox import _open_source
from tests.bdd.steps.browser_receipt import _receipt_with_cost, confirmed_cost_with_receipt, rejected_cost_with_receipt
from tests.bdd.steps.inbox import (
    assignment_command, confirm_invoice, get, partition_command, post, prepare_reviewer,
)
from tests.bdd.steps.inbox_model_processing import _process, _revision, _sole_document
from tests.test_context_candidates import document
from tests.test_context_mappings import activation
from tests.test_intake_batches import receive

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p3.feature"))

# 61 uppercase characters without a place to break: the file name of a receipt that makes a table column as wide as the name.
LONG_NAME = "VERSICHERUNGSBEITRAGSRECHNUNGGEBAEUDEHAFTPFLICHT20262027X.PDF"
assert len(LONG_NAME) == 61

# Free text without a place to break, as long as a careless name gets: the name of a property (95 characters), the number a cost
# item carries as its purpose (80), and the supplier an extraction proposes (90). No cell of a table may grow with them. Each ends in an
# ordinary long word, which no column may take apart (`BreakableText` keeps a word of up to 30 characters whole).
LONG_PROPERTY = "LIEGENSCHAFTSVERWALTUNGSGESELLSCHAFTBEISPIELSTADTWOHNANLAGEMUSTERSTRASSEHAUSNUMMERZWEIUNDDREISSIG"[:77] + " Mietkautionskonto"
LONG_PURPOSE = "VERWENDUNGSZWECKGRUNDSTEUERBESCHEIDERSTESHALBJAHR2026ZAHLUNGSAUFFORDERUNGMITLANGERKENNUNG"[:64] + " Schwarzenberger"
LONG_SUPPLIER = "STADTWERKEBEISPIELSTADTVERSORGUNGSUNDENTSORGUNGSBETRIEBEGESELLSCHAFTMITBESCHRAENKTERHAFTUNGUNDCOKG"[:64] + " Betriebskostennachzahlung"
assert (len(LONG_PROPERTY), len(LONG_PURPOSE), len(LONG_SUPPLIER)) == (95, 80, 90)

# What an extraction attempt proposes for a receipt: every row of the card „Extrahierte Felder“, one of them not recognised.
PROPOSAL = {
    "vendor_name": LONG_SUPPLIER, "invoice_date": "2026-01-15", "document_number": LONG_PURPOSE,
    "gross_amount": "312.00", "vat_amount": "49.82", "vat_rate": "19.00", "service_period_from": "2026-01-01", "service_period_to": None,
    "suggested_category_code": "GRUNDSTEUER", "vendor_iban": "DE02120300000000202051", "confidence": 0.84,
    "field_confidences": {"vendor_name": 0.97, "invoice_date": 0.95, "document_number": 0.9, "gross_amount": 0.98, "vat_amount": 0.62,
                          "vat_rate": 0.4, "vendor_iban": 0.9},
    "raw_text": "Rechnung", "is_einvoice": True, "source_format": "ZUGFERD", "attempt_id": "00000000-0000-4000-8000-000000000001",
}

# What the model-assisted processing of the receipt has cost: the card „Verbrauch der KI-Verarbeitung“ has to sit like the cards above it.
USAGE = {
    "stages": [{"stage": "READING", "model": "gpt-5.4-mini", "calls": 1, "usage_status": "REPORTED", "reported_input_tokens": 1000,
                "reported_output_tokens": 200, "input_tokens": 1000, "output_tokens": 200, "estimated_cost_usd": "0.00165"}],
    "total": {"usage_status": "REPORTED", "reported_input_tokens": 1000, "reported_output_tokens": 200, "input_tokens": 1000,
              "output_tokens": 200, "estimated_cost_usd": "0.00165"},
}

# The end of a file name (the last three characters of its stem and its extension) is on one line: the box of the name is measured
# from the first of these characters to the last. Returns the number of lines it occupies, or 0 when the name is not in the box.
END_LINES = r"""(root, end) => {
  const nodes = [], walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let text = '';
  while (walker.nextNode()) { nodes.push([walker.currentNode, text.length]); text += walker.currentNode.textContent; }
  const at = text.lastIndexOf(end);
  if (at < 0) return 0;
  const locate = offset => { for (let i = nodes.length - 1; i >= 0; i--) if (offset >= nodes[i][1]) return [nodes[i][0], offset - nodes[i][1]]; };
  const range = document.createRange();
  range.setStart(...locate(at));
  const [node, offset] = locate(at + end.length - 1);
  range.setEnd(node, offset + 1);
  return new Set([...range.getClientRects()].map(rect => Math.round(rect.top / 4))).size;
}"""

# The chip of a shortened hash is focused: its full value covers neither the ring around the chip (3 px wide, 3 px off it) nor
# any action of its row. A point on the tooltip belongs to the chip (the tooltip is its pseudo-element).
HASH_COVER = r"""index => {
  const chip = document.querySelectorAll('.short-hash')[index];
  chip.focus();
  const box = chip.getBoundingClientRect(), covered = [];
  const x = (box.left + box.right) / 2, y = (box.top + box.bottom) / 2;
  for (const [edge, px, py] of [['top', x, box.top - 4.5], ['bottom', x, box.bottom + 4.5], ['left', box.left - 4.5, y], ['right', box.right + 4.5, y]]) {
    const hit = document.elementFromPoint(px, py);
    if (hit && chip.contains(hit)) covered.push('ring ' + edge);
  }
  for (const action of chip.closest('tr')?.querySelectorAll('a, button') ?? []) {
    const r = action.getBoundingClientRect();
    const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    if (!hit || !action.contains(hit)) covered.push('action ' + action.innerText.trim());
  }
  return covered;
}"""
# The tooltip of a hovered chip is told apart from the tinted row it floats over.
HASH_SURFACE = """chip => {
  const tip = getComputedStyle(chip, '::after'), row = getComputedStyle(chip.closest('tr'));
  return {tip: tip.backgroundColor, text: tip.color, row: row.backgroundColor};
}"""


@given(parsers.parse("a {state} cost and its receipt for the design review"))
def cost_record(world, seed_data, state):
    create = {
        "draft": _receipt_with_cost,
        "confirmed": confirmed_cost_with_receipt,
        "rejected": rejected_cost_with_receipt,
    }[state]
    world.data.update(receipt_filename=LONG_NAME, property_name=LONG_PROPERTY, cost_document_number=LONG_PURPOSE)
    # Earlier drafts, so that every list shows several rows and the rhythm between rows is measured; the last record is the one of the scenario.
    for amount in (1200, 1800):
        _receipt_with_cost(world, seed_data, amount)
    create(world, seed_data, 2400)


async def several_files(api):
    """A batch of three received files, which no worker has inspected."""
    files = [document([f"Beleg {number}"]) for number in (1, 2, 3)]
    items = [{"client_item_key": f"document-{number}", "filename": f"beleg-{number}.pdf", "mime_type": "application/pdf",
              "content_sha256": hashlib.sha256(data).hexdigest(), "content_byte_size": len(data)}
             for number, data in enumerate(files, 1)]
    created = await api.post("/api/intake-batches", json={"items": items}, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert created.status_code == 201, created.text
    batch = created.json()
    for number, data in enumerate(files, 1):
        sent = await api.post(f"/api/intake-batches/{batch['id']}/items", data={"client_item_key": f"document-{number}"},
                              files={"file": (f"beleg-{number}.pdf", data, "application/pdf")})
        assert sent.status_code == 202, sent.text
    return batch


@given("an isolated inbox administrator with two accounting scopes")
def reviewer(world, isolated_cost_identity):
    world.actor, user_id, email = isolated_cost_identity
    prepare_reviewer(world, user_id)
    world.data.update(reviewer_email=email, other_scope=world.data["scope"])
    prepare_reviewer(world, user_id)


@given("a saved mapping and an assignment with a conflicting scope hint")
def review_records(world, monkeypatch):
    data = world.data
    scope = data["scope"]["id"]

    def upload(lines, **hints):
        batch, original = world.run(receive(world.actor, document(lines), **hints))
        data.update(batch=batch, original=original)
        _process(world, monkeypatch, pages=1, reader=None, extractor=None)
        logical = _sole_document(world)
        data.update(logical=logical, extraction=_revision(world, logical))

    upload(["Stadtwerke Test GmbH", "Objekt-ID: " + data["property"]["id"]])
    confirm_invoice(world, "119.00")
    adoption = data["adoption"]
    data["adopted_ref"], data["adopted_review"] = data["ref"], data["review"]
    option, = get(world, f"/api/allocation-sets/{adoption['id']}/mapping-options")["options"]
    data["mapping"] = post(world, "/api/context-mappings", activation(adoption, option, valid_to="2026-12-31"))

    for title in ("Zweite Rechnung", "Dritte Rechnung"):
        upload([title], scope_hint_id=scope)
        partition = post(world, f"/api/document-refs/{data['ref']['id']}/partition", partition_command([data["logical"]]))
        command = assignment_command(partition, data["extraction"], data["other_scope"]["id"])
        post(world, f"/api/logical-documents/{data['logical']['id']}/assignment-proposals", command)
    cases = get(world, "/api/exceptions")["items"]
    assert len(cases) == 2 and {case["cause"] for case in cases} == {"scope_hint_conflict"}
    data["case"] = cases[0]
    # The batch page shows several files, so the rows of one batch are measured too.
    data["batch"] = world.run(several_files(world.actor))


@when("the inbox administrator signs in to the browser")
@browser_step
async def sign_in_reviewer(browser_world):
    page = browser_world.page
    await browser_world.context.clear_cookies()
    await browser_world.visit("/posteingang")
    await page.get_by_label("E-Mail", exact=True).fill(browser_world.world.data["reviewer_email"])
    await page.get_by_label("Passwort", exact=True).fill("testpass1234")
    await button(page, "Anmelden").click()
    await answer_second_factor(page)
    await expect(page.locator(".app-topbar")).to_be_visible()


@then(parsers.parse('the cost, receipt, inbox and case list states pass the design checks "{names}"'))
@browser_step
async def list_states(browser_world, names):
    page = browser_world.page
    empty_page = {"items": [], "next_cursor": None}
    for path, endpoint, empty in (
        ("/kosten", "cost-entries", []),
        ("/belege", "invoice-documents", []),
        ("/posteingang", "intake-batches", empty_page),
        ("/klaerungsfaelle", "exceptions", empty_page),
    ):
        release = asyncio.Event()
        retry = False

        async def respond(route):
            if retry:
                await route.fulfill(json=empty)
            else:
                await release.wait()
                await route.fulfill(status=503, json={"detail": "Liste derzeit nicht verfügbar."})

        pattern = f"{browser_world.session.base_url}/api/{endpoint}*"
        await page.route(pattern, respond)
        try:
            await browser_world.visit(path)
            main = page.locator(".app-main")
            await expect(main.get_by_text("Wird geladen …", exact=True)).to_be_visible()
            assert not (issues := await audit(page, names)), (path, "loading", issues)
            release.set()
            reload_list = main.get_by_role("button", name="Erneut laden", exact=True)
            await expect(reload_list).to_be_visible()
            assert not (issues := await audit(page, names)), (path, "error", issues)
            retry = True
            await reload_list.click()
            await expect(main.locator(".empty-hint")).to_be_visible()
            await expect(reload_list).to_have_count(0)
            assert not (issues := await audit(page, names)), (path, "empty", issues)
        finally:
            release.set()
            await page.unroute(pattern, respond)


@then(parsers.parse('the failed extraction offers a retry and passes the design checks "{names}"'))
@browser_step
async def failed_source(browser_world, names):
    section = await _open_source(browser_world)
    await expect(section.get_by_role("alert")).to_have_count(1)
    await expect(section.get_by_role("button", name="Auswertung erneut anfordern")).to_be_visible()
    await browser_world.page.wait_for_load_state("networkidle")
    assert not (issues := await audit(browser_world.page, names)), issues


@then(parsers.parse('the receipt with an extraction proposal passes the design checks "{names}"'))
@browser_step
async def proposal_card(browser_world, names):
    """The card „Extrahierte Felder“ appears only for a receipt an attempt has filled: the answer of the receipt carries a proposal."""
    page = browser_world.page
    receipt = browser_world.world.data["receipt"]["id"]

    async def propose(route):
        response = await route.fetch()
        await route.fulfill(response=response, json={**await response.json(), "extraction_payload": PROPOSAL})

    async def usage(route):
        await route.fulfill(json=USAGE)

    pattern = re.compile(rf"/api/invoice-documents/{receipt}(\?.*)?$")
    await page.route(pattern, propose)
    await page.route(f"**/api/invoice-documents/{receipt}/model-usage", usage)
    try:
        await browser_world.visit(f"/belege/{receipt}")
        card = page.get_by_role("table", name="Extrahierte Felder", exact=True)
        await expect(card).to_be_visible()
        await expect(card.get_by_text("nicht erkannt", exact=True)).to_have_count(1)
        await expect(page.get_by_role("heading", name="Verbrauch der KI-Verarbeitung", exact=True)).to_be_visible()
        await page.wait_for_load_state("networkidle")
        assert not (issues := await audit(page, names)), issues
    finally:
        await page.unroute(pattern, propose)
        await page.unroute(f"**/api/invoice-documents/{receipt}/model-usage", usage)


@then("the full value of every shortened hash covers neither its focus ring nor the actions of its row")
@browser_step
async def hash_tooltip(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    for path in (f"/kosten/{data['cost']['id']}", f"/belege/{data['receipt']['id']}"):
        await browser_world.visit(path)
        chips = page.locator(".short-hash")
        await expect(chips.first).to_be_visible()
        await page.wait_for_load_state("networkidle")
        for index in range(await chips.count()):
            assert await page.evaluate(HASH_COVER, index) == [], (path, index)
            await chips.nth(index).hover()
            surface = await chips.nth(index).evaluate(HASH_SURFACE)
            assert surface["tip"] != surface["row"] and surface["tip"] != surface["text"], (path, index, surface)
            assert surface["tip"] != "rgba(0, 0, 0, 0)", (path, index, surface)


@then("a failed action is reported next to its button")
@browser_step
async def failed_action(browser_world):
    """The refusal of „Integrität prüfen“ on the receipt and of „Bestätigen“ on the cost item is an alert under the buttons, not a line above the first card."""
    page = browser_world.page
    data = browser_world.world.data
    receipt, cost = data["receipt"]["id"], data["cost"]["id"]
    for path, endpoint, trigger in (
        (f"/belege/{receipt}", f"invoice-documents/{receipt}/verify", "Integrität prüfen"),
        (f"/kosten/{cost}", f"cost-entries/{cost}/confirm", "Bestätigen"),
    ):
        async def refuse(route):
            await route.fulfill(status=409, json={"detail": "Die Aktion konnte nicht ausgeführt werden."})

        await page.route(f"**/api/{endpoint}", refuse)
        try:
            await browser_world.visit(path)
            main = page.locator(".app-main")
            clicked = main.get_by_role("button", name=trigger, exact=True)
            await expect(clicked).to_be_visible()
            await clicked.click()
            alert = main.get_by_role("alert").filter(has_text="Die Aktion konnte nicht ausgeführt werden.")
            await expect(alert).to_have_count(1)
            button, notice, title = await clicked.bounding_box(), await alert.bounding_box(), await main.locator("h1").bounding_box()
            gap = notice["y"] - (button["y"] + button["height"])
            assert notice["y"] > title["y"] + title["height"] and 0 <= gap <= 140, (path, button, notice, title)
        finally:
            await page.unroute(f"**/api/{endpoint}", refuse)


@then(parsers.parse('a failed load keeps the way back and the title and passes the design checks "{names}"'))
@browser_step
async def failed_load(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    receipt, cost = data["receipt"]["id"], data["cost"]["id"]
    for path, endpoint, back, title in (
        (f"/belege/{receipt}", f"invoice-documents/{receipt}", "← Alle Belege", "Beleg"),
        (f"/kosten/{cost}", f"cost-entries/{cost}", "← Alle Kostenpositionen", "Kostenposition"),
    ):
        async def fail(route):
            await route.fulfill(status=503, json={"detail": "Derzeit nicht verfügbar."})

        pattern = re.compile(rf"/api/{endpoint}(\?.*)?$")
        await page.route(pattern, fail)
        try:
            await browser_world.visit(path)
            main = page.locator(".app-main")
            await expect(main.get_by_role("button", name="Erneut laden", exact=True)).to_be_visible()
            await expect(main.get_by_role("link", name=back, exact=True)).to_be_visible()
            await expect(main.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
            await page.wait_for_load_state("networkidle")
            assert not (issues := await audit(page, names)), (path, issues)
        finally:
            await page.unroute(pattern, fail)


@then(parsers.parse('the property list with the long name passes the design checks "{names}"'))
@browser_step
async def property_list(browser_world, names):
    """The property of the cost is a link in the list of properties, which holds the name in one cell like every other long name."""
    page = browser_world.page
    await browser_world.visit("/objekte")
    # Every scenario of the session adds a property with this name (its own suffix), so the list holds several.
    await expect(page.locator(".app-main td a", has_text=LONG_PROPERTY).first).to_be_visible()
    await page.wait_for_load_state("networkidle")
    assert not (issues := await audit(page, names)), (page.url, issues)


@then("the end of a long file name stays in one piece at every width")
@browser_step
async def file_name_end(browser_world):
    """At every width from a small phone to the table breakpoint the name breaks somewhere, but never inside „27X.PDF“."""
    page = browser_world.page
    receipt = browser_world.world.data["receipt"]["id"]
    end = LONG_NAME[-7:]
    for path, selector in (("/belege", 'td[data-label="Dateiname"]'), (f"/belege/{receipt}", "h1")):
        await browser_world.visit(path)
        # The list is ordered oldest first and keeps what earlier scenarios left: the measured box is one with this file name.
        box = page.locator(".app-main " + selector, has_text=LONG_NAME).first
        await expect(box).to_be_visible()
        await page.wait_for_load_state("networkidle")
        # A heading hyphenates (`hyphens: auto`), but a hyphen the browser adds to a file name is no part of the name („Hausverwaltun-g_2026“).
        modes = await page.locator(".app-main " + selector + " .file-name").evaluate_all("nodes => nodes.map(node => getComputedStyle(node).hyphens)")
        assert modes and set(modes) == {"manual"}, (path, modes)
        for width in (*range(320, 481, 8), *range(1024, 1151, 18)):
            await page.set_viewport_size({"width": width, "height": 900})
            lines = await box.evaluate(END_LINES, end)
            assert lines == 1, (path, width, lines)


# A choice is one row: the box, 8 px, the text, at least 44 px high; a text of several lines starts each line at the same place. Among
# the text of a card its box starts where that text starts (`choice-hang` takes the label's padding back); only a form, a dialog, a
# table and a row of actions keep the padding. Returns every visible choice that breaks this.
CHOICE_LABELS = r"""() => {
  const off = [];
  for (const label of document.querySelectorAll('label')) {
    const box = label.querySelector(':scope > input[type=checkbox], :scope > input[type=radio]');
    if (!box || !box.getClientRects().length) continue;
    const lines = new Map(), walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      for (const rect of range.getClientRects()) {
        const line = Math.round((rect.top + rect.bottom) / 16);
        lines.set(line, Math.min(rect.left, lines.get(line) ?? Infinity));
      }
    }
    if (!lines.size) continue;
    const lefts = [...lines.values()], gap = Math.min(...lefts) - box.getBoundingClientRect().right;
    const height = label.getBoundingClientRect().height;
    const name = `choice "${label.textContent.trim().slice(0, 60)}"`;
    if (height < 43.5 || Math.abs(gap - 8) > 0.5 || Math.max(...lefts) - Math.min(...lefts) > 1)
      off.push(`${name}: height ${height}, gap ${gap}, line starts ${lefts.map(Math.round)}`);
    if (label.closest('form, dialog, [role=dialog], table, .actions')) continue;
    const holder = label.parentElement, inner = getComputedStyle(holder);
    const edge = holder.getBoundingClientRect().left + parseFloat(inner.borderLeftWidth) + parseFloat(inner.paddingLeft);
    const inset = box.getBoundingClientRect().left - edge;
    if (Math.abs(inset) > 0.5) off.push(`${name}: its box stands ${inset} px off the text edge`);
  }
  return off;
}"""


async def own_checks(page):
    """The checks of this package beside the shared audit."""
    return await page.evaluate(CHOICE_LABELS)


# The free text of the inbox pages by its field, 95 characters without a place to break.
LONG_TOKEN = "LIEGENSCHAFTSVERWALTUNGSGESELLSCHAFTBEISPIELSTADTWOHNANLAGEMUSTERSTRASSEHAUSNUMMERZWEIUNDDREISSIG"[:95]
FREE_TEXT = ("scope_label", "property_name", "seller_name", "document_number", "reason", "quotation", "comparison_note", "documentary_basis",
             "description", "street", "city", "name")


def lengthened(value):
    """An answer of the server as it reads after careless entries: every free text is long, everything else is untouched."""
    if isinstance(value, list):
        return [lengthened(item) for item in value]
    if not isinstance(value, dict):
        return value
    changed = {key: LONG_TOKEN if key in FREE_TEXT and isinstance(item, str) else lengthened(item) for key, item in value.items()}
    # The label of a scope and the identifier of a saved mapping are free text; the label of a cost category is not.
    for key, kind in (("label", "scope_type"), ("value", "quotation")):
        if kind in value and isinstance(value.get(key), str) and "field_name" not in value:
            changed[key] = LONG_TOKEN
    return changed


@then(parsers.parse('the long texts of the inbox pages pass the design checks "{names}"'))
@browser_step
async def long_inbox_texts(browser_world, names):
    """The review of a document with an adopted invoice, every folded section open, and the form of a new batch with its scope hint."""
    page = browser_world.page
    data = browser_world.world.data
    review = data["adopted_review"]
    failures = []

    async def lengthen(route):
        if route.request.method != "GET":
            return await route.fallback()
        response = await route.fetch()
        if "json" not in response.headers.get("content-type", ""):
            return await route.fulfill(response=response)
        await route.fulfill(response=response, json=lengthened(await response.json()))

    async def candidates(route):
        place = {"content_sha256": "0" * 64, "page_start": 1, "page_end": 1}
        await route.fulfill(json={"scope_id": data["scope"]["id"], "next_cursor": None, "financial_state": "evidence_only", "items": [{
            "review_id": str(uuid.uuid4()), "logical_document_id": str(uuid.uuid4()), "document_ref_id": str(uuid.uuid4()),
            "seller_name": LONG_TOKEN, "document_number": LONG_TOKEN, "document_kind": "invoice", "gross_amount": "119.00", "currency": "EUR",
            "can_compare": True, "latest_comparison": None, "evidence": {
                "normalization_version": "1", "match_reasons": ["same_reviewed_identity"], "kind_conflict": False, "subject": place,
                "reference": place, "field_disagreements": []}}]})

    async def check(where):
        await page.wait_for_load_state("networkidle")
        failures.extend(f"{where}: {item}" for item in await audit(page, names))
        failures.extend(f"{where}: {item}" for item in await own_checks(page))

    api = re.compile(r"/api/(?!auth/)")
    duplicates = re.compile(rf"/api/invoice-reviews/{review['id']}/duplicate-candidates")
    await page.route(api, lengthen)
    await page.route(duplicates, candidates)
    try:
        await browser_world.visit(f"/posteingang/belege/{data['adopted_ref']['id']}")
        # The buttons that name a record, each at the end of its panel's loading.
        for label in ("Als manuelle Auswahl übernehmen", "Belege gegenüberstellen", "Kennung auswählen"):
            await expect(page.get_by_role("button", name=re.compile(label)).first).to_contain_text(LONG_TOKEN)
        await page.locator(".app-main details").evaluate_all("nodes => nodes.forEach(node => { node.open = true })")
        treatment = page.get_by_role("region", name="Behandlung der Kosten prüfen", exact=True)
        await expect(treatment.locator("li", has_text=LONG_TOKEN).first).to_be_visible()
        await check("/posteingang/belege/:documentRefId")

        await browser_world.visit("/posteingang")
        form = page.get_by_role("region", name="Neuer Eingang", exact=True)
        await choose(form.get_by_role("combobox", name="Abrechnungskreis als Hinweis (optional)", exact=True), data["scope"]["id"])
        await expect(form.locator("p", has_text=LONG_TOKEN)).to_be_visible()
        await check("/posteingang")
    finally:
        await page.unroute(api, lengthen)
        await page.unroute(duplicates, candidates)
    assert not failures, "\n".join(failures)


async def one_main(page):
    """The app shell owns the one `<main>` landmark; a page inside it renders none."""
    assert await page.evaluate("document.querySelectorAll('main').length") == 1, page.url


@then("the new declaration import page has one main landmark")
@browser_step
async def new_import_landmark(browser_world):
    page = browser_world.page
    await browser_world.visit("/teilungserklaerung/import")
    await expect(page.get_by_role("heading", name="Teilungserklärung einlesen", exact=True)).to_be_visible()
    await one_main(page)


@then("the declaration review has one main landmark and a decision keeps the focus on its card")
@browser_step
async def decision_focus(browser_world):
    """The decided button turns disabled, so the browser drops the focus to the body; the card's heading of the decision takes it,
    with a ring for the keyboard and none for the pointer."""
    page = browser_world.page
    await expect(page.get_by_role("heading", name="Teilungserklärung prüfen", exact=True)).to_be_visible(timeout=30_000)
    await one_main(page)
    pending = page.locator("article.declaration-candidate").filter(has=page.locator('[aria-label="Prüfstatus: Offen"]'))
    await expect(pending.first).to_be_visible()
    focused = """() => {
        const active = document.activeElement;
        return {tag: active.tagName, text: active.textContent, card: active.closest('article')?.querySelector('h3')?.textContent ?? null,
            ring: getComputedStyle(active).outlineStyle !== 'none' && parseFloat(getComputedStyle(active).outlineWidth) > 0};
    }"""
    for how in ("keyboard", "pointer"):
        card = pending.first
        title = await card.locator("h3").first.text_content()
        accept = card.get_by_role("button", name="Akzeptieren", exact=True)
        count = await pending.count()
        if how == "keyboard":
            await accept.focus()
            await page.keyboard.press("Enter")
        else:
            await accept.click()
        await expect(pending).to_have_count(count - 1)
        await expect(page.locator("legend:focus")).to_have_text("Entscheidung")
        state = await page.evaluate(focused)
        assert (state["tag"], state["card"]) == ("LEGEND", title), (how, title, state)
        assert state["ring"] == (how == "keyboard"), (how, state)


@when("the offline worker finishes processing the scan, which leaves one rule unclear")
def extract_unclear_rule(world, browser_storage, monkeypatch):
    provider_of = offline_declaration_import.fictional_provider

    def with_unclear_rule(document_id, *args):
        provider = provider_of(document_id, *args)
        rules = [RulePayload(subject_key="rule:pets", title="Tierhaltung", topic="Nutzung", summary="Die Tierhaltung ist unklar geregelt.",
                             scope=RuleScope(all_units=True), effect=RuleEffect(), proposed_status="NEEDS_CLARIFICATION",
                             evidence=[EvidencePayload(document_key=document_id, pdf_page=1, quote="WEG Lindenallee 12")],
                             confidence=.9, clarification_needed=True)]
        provider._rules_output = RuleExtractionOutput(rules=rules)
        provider._reconciliation_output = provider._reconciliation_output.model_copy(update={"rules": rules})
        return provider

    monkeypatch.setattr(offline_declaration_import, "fictional_provider", with_unclear_rule)
    extract_declaration(world, browser_storage)


@then("the approval names the unclear rule once while it is open and no longer after its rejection")
@browser_step
async def unclear_rule(browser_world):
    """The server sends two warnings for an unclear rule: the preview's own one, which closes the approval, and the one the reading
    stored, which stays open for good. Only the first is a reason why the approval is closed."""
    page = browser_world.page
    reasons = page.get_by_role("region", name="Übernahme", exact=True).get_by_role("listitem")
    closing = "Die Regel ist als klärungsbedürftig markiert und kann nicht freigegeben werden."
    await expect(reasons).to_have_text([f"Regel: Tierhaltung: {closing}"])
    card = page.locator("article.declaration-candidate", has=page.get_by_role("heading", name="Tierhaltung"))
    await card.get_by_label("Kommentar", exact=True).fill("Nicht übernehmen.")
    await card.get_by_role("button", name="Ablehnen", exact=True).click()
    await expect(card.locator('[aria-label="Prüfstatus: Abgelehnt"]')).to_be_visible()
    await expect(reasons).to_have_count(0)

