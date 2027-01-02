"""Bind features/dunning_interest_setting.feature: a notice holds interest only if the setting was on when its draft was made."""
import os
from decimal import Decimal
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step
from tests.bdd.steps.browser_dunning import _set_interest
from tests.bdd.steps.browser_setup import bank_account, rental
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features" / "dunning_interest_setting.feature"))


@given(parsers.parse("a rental agreement of {rent:d} EUR rent and {advance:d} EUR advance payment per month in 2026"))
def lease(world, seed_data, period_data_cleanup, rent, advance):
    # The records of the scenario are released at its end, after the dunning settings are restored (fixtures tear
    # down in reverse), like in the set-off scenarios.
    rental(world, seed_data, advance=f"{advance}.00")
    response = world.act("PATCH", f"/api/leases/{world.data['leases'][0]['id']}", json={"base_rent": f"{rent}.00"})
    assert response.status_code == 200, world.describe_response()
    bank_account(world)  # the account a notice is issued with


@given(parsers.parse("Anna owns a unit with a Hausgeld of {monthly:d} euros a month"))
def owner_with_hausgeld(world, period_data_cleanup, monthly):
    world.actor = world.administrator_of("Verwaltung Alpha")
    person = world.run(create(world.actor, "/api/persons", {"first_name": "Anna", "last_name": "Hausgeld"}))
    owner = world.run(create(world.actor, "/api/owner-profiles", {"person_id": person["id"]}))
    prop = world.run(create(world.actor, "/api/properties", {
        "name": "Gartenstraße 5", "management_type": "MISCH", "fiscal_year_start_month": 1, "mea_denominator": 1000}))
    unit = world.run(create(world.actor, "/api/units", {
        "property_id": prop["id"], "number": "1", "usage_type": "WOHNUNG", "area": "70", "mea": "1000"}))
    world.run(create(world.actor, "/api/ownership", {
        "unit_id": unit["id"], "owner_profile_id": owner["id"], "valid_from": "2020-01-01"}))
    plan = world.run(create(world.actor, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026}))
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten",
                                 "planned_amount": f"{monthly * 12}.00"}], "reserve_contribution_total": "0.00"}
    world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
    answer = world.act("POST", f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data["hausgeld"] = {"owner": owner, "unit": unit["id"], "plan": plan["id"]}


@when("the manager creates a notice for January 2026 as of 1 March 2026")
def create_tenant_notice(world):
    response = world.act("POST", "/api/dunning/tenant", json={
        "tenant_profile_id": world.data["tenants"][0]["id"], "lease_agreement_id": world.data["leases"][0]["id"],
        "accounting_scope_id": world.data["scope"]["id"], "period_start": "2026-01-01", "period_end": "2026-01-31",
        "reference_date": "2026-03-01"})
    assert response.status_code == 201, world.describe_response()
    world.data["notice"] = response.json()


@when("the manager creates a notice for Anna's Hausgeld of January 2026 as of 1 March 2026")
def create_owner_notice(world):
    hausgeld = world.data["hausgeld"]
    response = world.act("POST", "/api/dunning/owner", json={
        "unit_id": hausgeld["unit"], "economic_plan_id": hausgeld["plan"],
        "period_start": "2026-01-01", "period_end": "2026-01-31", "reference_date": "2026-03-01"})
    assert response.status_code == 201, world.describe_response()
    world.data["notice"] = response.json()


@when("the administrator switches on automatic dunning interest")
def switch_on_interest(world, reset_dunning_settings):
    _set_interest(world)


@when("the manager issues the notice")
def issue_notice(world):
    response = world.act("POST", f"/api/dunning/{world.data['notice']['id']}/issue")
    assert response.status_code == 200, world.describe_response()
    world.data["notice"] = response.json()


@then(parsers.parse("the notice demands {principal:d} EUR with {interest} EUR interest and {total} EUR in total"))
def notice_with_interest(world, principal, interest, total):
    notice = world.data["notice"]
    assert (Decimal(notice["principal_amount"]), notice["interest_amount"], notice["total_amount"]) == (
        Decimal(principal), interest, total), notice
    assert notice["interest_snapshot"] is not None, notice


@then(parsers.re(r"the (?P<kind>issued )?notice demands (?P<principal>\d+) EUR and holds no interest calculation"))
def notice_without_interest(world, kind, principal):
    notice = world.data["notice"]
    assert notice["status"] == ("issued" if kind else "draft"), notice
    assert (Decimal(notice["principal_amount"]), notice["interest_amount"], notice["total_amount"]) == (
        Decimal(principal), "0.00", f"{principal}.00"), notice
    assert notice["interest_snapshot"] is None, notice


@then(parsers.parse("the notice is a level {level:d} dunning with {interest} EUR interest and {total} EUR in total"))
def second_notice_with_interest(world, level, interest, total):
    notice = world.data["notice"]
    assert (notice["level"], notice["interest_amount"], notice["total_amount"]) == (level, interest, total), notice
    assert notice["interest_snapshot"] is not None, notice


# -- in the browser ------------------------------------------------------------------------------
REASON = ("Für diese Mahnung wurden keine Verzugszinsen berechnet. Sie werden nur berechnet, wenn „Verzugszinsen "
          "automatisch berechnen“ unter „Mahneinstellungen“ beim Anlegen des Entwurfs eingeschaltet ist; eine später "
          "eingeschaltete Einstellung ändert eine bestehende Mahnung nicht.")


async def capture(page, kind):
    """With VERWALINO_CAPTURE_DESIGN=1 the evidence of DESIGN.md; VERWALINO_CAPTURE_PHASE names the state (default after)."""
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") == "1":
        directory = ROOT / "docs/assets/design/dunning-no-interest"
        directory.mkdir(parents=True, exist_ok=True)
        phase = os.environ.get("VERWALINO_CAPTURE_PHASE", "after")
        await page.screenshot(path=directory / f"{phase}-{kind}-{page.viewport_size['width']}.png", full_page=True)


async def amounts_card(page):
    card = page.locator(".card").filter(has=page.get_by_role("heading", name="Beträge", exact=True))
    await expect(card).to_be_visible()
    return card


@when(parsers.parse("the manager opens the draft in the browser at {width:d} px"))
@browser_step
async def open_draft(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit(f"/mahnungen/{browser_world.world.data['notice']['id']}")
    await amounts_card(page)
    await capture(page, "draft")


async def shows_no_interest(browser_world, *sentences):
    page = browser_world.page
    card = await amounts_card(page)
    row = card.get_by_role("row").filter(has=page.get_by_role("rowheader", name="Verzugszinsen", exact=True))
    await expect(row).to_contain_text("nicht berechnet")
    await expect(row).not_to_contain_text("€")  # no figure, least of all 0,00 €
    await expect(card.get_by_role("row").filter(has=page.get_by_role("rowheader", name="Gesamtsumme"))).to_contain_text("400,00 €")
    await expect(card.get_by_text(REASON)).to_contain_text(" ".join(sentences) if sentences else REASON)
    await expect(page.get_by_role("heading", name="Eingefrorene Zinsberechnung")).to_have_count(0)


@then("the draft shows its interest as not calculated, says why and asks for a new draft")
@browser_step
async def draft_says_why(browser_world):
    await shows_no_interest(browser_world, REASON, "Sollen Verzugszinsen enthalten sein, löschen Sie diesen Entwurf "
                                                   "und erstellen Sie die Mahnung neu.")


@then("the issued notice shows its interest as not calculated, says why and that it is immutable")
@browser_step
async def issued_says_why(browser_world):
    await amounts_card(browser_world.page)
    await capture(browser_world.page, "issued")
    await shows_no_interest(browser_world, REASON, "Eine ausgestellte Mahnung ist unveränderbar.")
