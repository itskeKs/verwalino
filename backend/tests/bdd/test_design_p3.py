"""P3 exercises the same evidence chain as the inbox review journey."""
import asyncio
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


@given(parsers.parse("a {state} cost and its receipt for the design review"))
def cost_record(world, seed_data, state):
    create = {
        "draft": _receipt_with_cost,
        "confirmed": confirmed_cost_with_receipt,
        "rejected": rejected_cost_with_receipt,
    }[state]
    create(world, seed_data, 2400)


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

    upload(["Zweite Rechnung"], scope_hint_id=scope)
    partition = post(world, f"/api/document-refs/{data['ref']['id']}/partition", partition_command([data["logical"]]))
    command = assignment_command(partition, data["extraction"], data["other_scope"]["id"])
    post(world, f"/api/logical-documents/{data['logical']['id']}/assignment-proposals", command)
    data["case"], = get(world, "/api/exceptions")["items"]
    assert data["case"]["cause"] == "scope_hint_conflict"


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
