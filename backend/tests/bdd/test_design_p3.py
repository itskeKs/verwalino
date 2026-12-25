"""P3 exercises the same evidence chain as the inbox review journey."""
import asyncio
import hashlib
import re
import uuid
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import answer_second_factor, browser_step, button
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

# What an extraction attempt proposes for a receipt: every row of the card „Extrahierte Felder“, one of them not recognised.
PROPOSAL = {
    "vendor_name": "Stadtwerke Beispielstadt GmbH & Co. KG", "invoice_date": "2026-01-15", "document_number": "RE-2026-0042",
    "gross_amount": "312.00", "vat_amount": "49.82", "vat_rate": "19.00", "service_period_from": "2026-01-01", "service_period_to": None,
    "suggested_category_code": "GRUNDSTEUER", "vendor_iban": "DE02120300000000202051", "confidence": 0.84,
    "field_confidences": {"vendor_name": 0.97, "invoice_date": 0.95, "document_number": 0.9, "gross_amount": 0.98, "vat_amount": 0.62,
                          "vat_rate": 0.4, "vendor_iban": 0.9},
    "raw_text": "Rechnung", "is_einvoice": True, "source_format": "ZUGFERD", "attempt_id": "00000000-0000-4000-8000-000000000001",
}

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
    world.data["receipt_filename"] = LONG_NAME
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

    pattern = re.compile(rf"/api/invoice-documents/{receipt}(\?.*)?$")
    await page.route(pattern, propose)
    try:
        await browser_world.visit(f"/belege/{receipt}")
        card = page.get_by_role("table", name="Extrahierte Felder", exact=True)
        await expect(card).to_be_visible()
        await expect(card.get_by_text("nicht erkannt", exact=True)).to_have_count(1)
        await page.wait_for_load_state("networkidle")
        assert not (issues := await audit(page, names)), issues
    finally:
        await page.unroute(pattern, propose)


@then("the full value of every shortened hash covers neither its focus ring nor the actions of its row")
@browser_step
async def hash_tooltip(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    for path in ("/belege", f"/kosten/{data['cost']['id']}", f"/belege/{data['receipt']['id']}"):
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
