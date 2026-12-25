"""A cost item whose correction was rejected is still counted (issue #991): the statement through the API, the page in the browser.

Expected values are the domain's: a confirmed cost item keeps counting until a later correction is confirmed, a
rejected correction counts for nothing and can itself be corrected, and a finalized statement keeps what it froze.
"""
import os
from decimal import Decimal
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.browser_common import browser_step, button
from tests.bdd.steps.settlement_period import finalize_zero_advance_statement
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_property, statement
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

ROOT = Path(__file__).resolve().parents[4]
DESKTOP_HEIGHT = 900
ADVANCES = {"heating_advance_payments_total": "0.00", "heating_advance_payments_source": "MANUAL",
            "advance_payments_total": "0.00", "advance_payments_source": "MANUAL"}


def euro(amount) -> str:
    """The amount as the cost item page shows it: 1.234,56 €."""
    whole, cents = f"{Decimal(amount):.2f}".split(".")
    return f"{int(whole):,}".replace(",", ".") + f",{cents} €"


async def _capture(browser_world, name: str, width: int):
    """With ``VERWALINO_CAPTURE_DESIGN=1``: the whole page for the PR and DESIGN.md.

    The file is ``docs/assets/design/rejected-correction/<name>-<state>-<width>.png``; ``VERWALINO_CAPTURE_STATE`` names
    the state (``after`` unless a run on the previous frontend says ``before``).
    """
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") != "1":
        return
    page = browser_world.page
    directory = ROOT / "docs/assets/design/rejected-correction"
    directory.mkdir(parents=True, exist_ok=True)
    await page.wait_for_load_state("networkidle")
    state = os.environ.get("VERWALINO_CAPTURE_STATE", "after")
    await page.screenshot(path=str(directory / f"{name}-{state}-{width}.png"), full_page=True)


def _state(world):
    return world.data["rejection"]


# --- the data, through the API -------------------------------------------------------------------------------------

@given(parsers.parse("a tenancy with a confirmed cost item of {amount:d} euro for 2026"))
def tenancy_with_confirmed_cost(world, period_data_cleanup, amount):
    data = world.run(period_property(world.actor, month=1))
    category = next(row for row in world.act("GET", "/api/cost-categories").json() if row["code"] == "GARTENPFLEGE")
    cost = world.run(create(world.actor, "/api/cost-entries", {
        "property_id": data["property"]["id"], "cost_category_id": category["id"], "cost_category_plan_version": category["plan_version"],
        "invoice_date": "2026-12-15", "service_period_from": "2026-01-01", "service_period_to": "2026-12-31",
        "gross_amount": f"{amount}.00", "document_number": "R-100", "tenant_distribution_key": "WOHNFLAECHE",
        "tenant_apportionable": "UMLAGEFAEHIG", "source": "MANUAL",
    }))
    assert world.act("POST", f"/api/cost-entries/{cost['id']}/confirm").status_code == 200, world.describe_response()
    world.data["rejection"] = {"property": data, "cost": cost, "counted": cost["id"], "amount": amount}


@given("a draft statement for 2026")
def draft_statement(world):
    data = _state(world)["property"]
    _state(world)["run"] = world.run(create(world.actor, "/api/settlements", {
        **statement(data, "2026-01-01", "2026-12-31"), "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"}))


def _correct(world, source, amount):
    answer = world.act("POST", f"/api/cost-entries/{source}/correction", json={"gross_amount": f"{amount}.00"})
    assert answer.status_code == 201, world.describe_response()
    _state(world)["latest"] = answer.json()
    return answer.json()


def _start(world, amount):
    _state(world)["correction"] = _correct(world, _state(world)["cost"]["id"], amount)


def _reject(world):
    answer = world.act("POST", f"/api/cost-entries/{_state(world)['correction']['id']}/reject")
    assert answer.status_code == 200, world.describe_response()


@when(parsers.parse("the manager starts a correction of the cost item to {amount:d} euro"))
def start_correction(world, amount):
    _start(world, amount)


@when("the manager rejects that correction")
def reject_correction(world):
    _reject(world)


@when(parsers.parse("the manager starts a new correction of the rejected one to {amount:d} euro"))
def start_new_correction(world, amount):
    _state(world)["new"] = _correct(world, _state(world)["correction"]["id"], amount)


@when("the manager confirms the new correction")
def confirm_new_correction(world):
    answer = world.act("POST", f"/api/cost-entries/{_state(world)['new']['id']}/confirm")
    assert answer.status_code == 200, world.describe_response()
    _state(world)["counted"] = _state(world)["new"]["id"]


# --- what the statement counts ---------------------------------------------------------------------------------------

@then(parsers.parse("the statement counts {amount:d} euro of costs"))
def statement_counts(world, amount):
    run = _state(world)["run"]
    # A computation needs the inputs of the period attested again whenever a cost item changed.
    world.run(attest_fixture(world.actor, "settlement", run["id"], ADVANCES))
    answer = world.act("POST", f"/api/settlements/{run['id']}/preview", json={})
    assert answer.status_code == 200, world.describe_response()
    result = answer.json()
    # Once, and as the item that counts: the confirmed item, or the correction that was confirmed after it.
    assert [line["cost_entry_id"] for line in result["lines"] if line["line_type"] == "COST"] == [_state(world)["counted"]], result["lines"]
    assert Decimal(result["total_cost"]) == Decimal(amount), result["total_cost"]


@then("the confirmed cost item is as it was confirmed")
def confirmed_cost_unchanged(world):
    cost = _state(world)["cost"]
    kept = world.look(world.actor, f"/api/cost-entries/{cost['id']}").json()
    assert (kept["status"], kept["gross_amount"], kept["document_number"], kept["superseded_by_id"]) == (
        "confirmed", f"{_state(world)['amount']}.00", "R-100", _state(world)["correction"]["id"]), kept


@when("the manager finalizes the draft statement for 2026")
def finalize(world):
    finalize_zero_advance_statement(world, _state(world)["run"]["id"])
    _state(world)["frozen"] = world.response.json()


def _frozen_costs(run):
    return [(line["cost_entry_id"], line["total_amount"]) for line in run["lines"] if line["line_type"] == "COST"]


@then(parsers.parse("the finalized statement counts {amount:d} euro of costs"))
def finalized_counts(world, amount):
    frozen = _state(world)["frozen"]
    assert Decimal(frozen["total_cost"]) == Decimal(amount) and len(_frozen_costs(frozen)) == 1, frozen["lines"]


@then(parsers.parse("the finalized statement still counts {amount:d} euro of costs with the same digest"))
def finalized_unchanged(world, amount):
    frozen = _state(world)["frozen"]
    again = world.look(world.actor, f"/api/settlements/{_state(world)['run']['id']}").json()
    assert Decimal(again["total_cost"]) == Decimal(amount), again
    assert (again["snapshot_sha256"], _frozen_costs(again)) == (frozen["snapshot_sha256"], _frozen_costs(frozen))


# --- the cost item page ------------------------------------------------------------------------------------------------

@given(parsers.parse("a rejected correction of the cost item to {amount:d} euro"))
def rejected_correction(world, amount):
    _start(world, amount)
    _reject(world)


@when(parsers.parse("I open the rejected correction at {width:d} px"))
@browser_step
async def open_rejected(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": DESKTOP_HEIGHT})
    await browser_world.visit(f"/kosten/{_state(browser_world.world)['correction']['id']}")
    await expect(page.get_by_role("heading", name="Details", exact=True)).to_be_visible()


@then(parsers.parse("the page says that the confirmed version of {amount:d} euro counts and offers a new correction"))
@browser_step
async def rejected_page(browser_world, amount):
    page = browser_world.page
    await _capture(browser_world, "rejected-page", page.viewport_size["width"])  # before the assertions: the previous frontend is captured too
    notice = page.get_by_role("note").filter(has_text="Diese Korrektur wurde verworfen")
    await expect(notice).to_contain_text(f"Diese Korrektur wurde verworfen und wird nicht gezählt. Gezählt wird die bestätigte Version über {euro(amount)}")
    await expect(notice.get_by_role("link", name="Zur bestätigten Version", exact=True)).to_have_attribute(
        "href", f"/kosten/{_state(browser_world.world)['cost']['id']}")
    await expect(button(page, "Neue Korrektur erstellen")).to_be_visible()
    await expect(button(page, "Bestätigen")).to_have_count(0)


@when(parsers.parse("I open the confirmed cost item at {width:d} px"))
@browser_step
async def open_confirmed(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": DESKTOP_HEIGHT})
    await browser_world.visit(f"/kosten/{_state(browser_world.world)['cost']['id']}")
    await expect(page.get_by_role("heading", name="Details", exact=True)).to_be_visible()


@then("the page says that this version still counts and that its later correction is not confirmed")
@browser_step
async def confirmed_page(browser_world):
    page = browser_world.page
    await _capture(browser_world, "confirmed-page", page.viewport_size["width"])
    notice = page.get_by_role("note").filter(has_text="Diese Version gilt weiterhin")
    await expect(notice).to_contain_text("Diese Version gilt weiterhin und wird in Abrechnungen, Exporten und Berichten gezählt. Die spätere Korrekturversion ist nicht bestätigt.")
    await expect(notice.get_by_role("link", name="Korrekturversion", exact=True)).to_have_attribute(
        "href", f"/kosten/{_state(browser_world.world)['correction']['id']}")
    await expect(page.get_by_text("wurde ersetzt durch")).to_have_count(0)


@when(parsers.parse("I start a new correction on the rejected correction at {width:d} px and change the amount to {amount:d} euro"))
@browser_step
async def new_correction_in_page(browser_world, width, amount):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": DESKTOP_HEIGHT})
    await browser_world.visit(f"/kosten/{_state(browser_world.world)['correction']['id']}")
    await button(page, "Neue Korrektur erstellen").click()
    form = page.locator(".card").filter(has=page.get_by_role("heading", name="Korrekturversion erstellen", exact=True))
    # The form starts from the confirmed version, not from what was rejected.
    await expect(form).to_contain_text(f"Die neue Korrektur geht von der bestätigten Version über {euro(_state(browser_world.world)['amount'])} aus")
    await expect(form.get_by_label("Bruttobetrag", exact=True)).to_have_value(f"{_state(browser_world.world)['amount']},00")
    await expect(form.get_by_label("Belegnummer", exact=True)).to_have_value("R-100")
    await _capture(browser_world, "new-correction-form", width)
    await form.get_by_label("Bruttobetrag", exact=True).fill(f"{amount}.00")
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/correction")) as pending:
        await button(form, "Korrektur erstellen").click()
    answer = await pending.value
    assert answer.status == 201, await answer.text()
    _state(browser_world.world)["new"] = await answer.json()


@then(parsers.parse("the new correction is open and the page says that the confirmed version of {amount:d} euro counts"))
@browser_step
async def new_correction_page(browser_world, amount):
    page = browser_world.page
    new = _state(browser_world.world)["new"]
    await expect(page).to_have_url(f"{browser_world.session.base_url}/kosten/{new['id']}")
    notice = page.get_by_role("note").filter(has_text="Diese Korrektur ist noch nicht bestätigt")
    await expect(notice).to_contain_text(f"Diese Korrektur ist noch nicht bestätigt und wird nicht gezählt. Gezählt wird die bestätigte Version über {euro(amount)}")
    await expect(button(page, "Bestätigen")).to_be_visible()
    await _capture(browser_world, "new-correction-page", page.viewport_size["width"])
    # It was made from the confirmed content; nothing confirmed was rewritten.
    assert (new["status"], new["gross_amount"], new["document_number"]) == ("needs_review", "90.00", "R-100"), new
