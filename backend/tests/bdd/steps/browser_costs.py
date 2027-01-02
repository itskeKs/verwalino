"""Populated cost tables through real filters, stacking and keyboard navigation."""
import os
from pathlib import Path
from uuid import uuid4

import pytest_asyncio
from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from app.core.security import hash_password
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from tests.bdd.steps.browser_common import answer_second_factor, browser_step, button, sign_in_identity, value_cell
from tests.bdd.steps.browser_setup import create, create_scope
from tests.conftest import _api_test_client

ROOT = Path(__file__).resolve().parents[4]


@pytest_asyncio.fixture
async def isolated_cost_identity(migrator_session, confirmed_second_factor):
    """Keep unrelated long selector labels out of this table regression."""
    organization = Organization(id=uuid4(), name="Kostentabelle Testverwaltung")
    user = User(id=uuid4(), organization_id=organization.id,
                email=f"cost-table-{uuid4()}@example.test", display_name="Testverwaltung",
                password_hash=hash_password("testpass1234"))
    migrator_session.add(organization)
    await migrator_session.flush()
    migrator_session.add(user)
    await migrator_session.flush()
    migrator_session.add(Membership(organization_id=organization.id, user_id=user.id, role="OWNER_ADMIN"))
    await migrator_session.commit()
    async with _api_test_client() as client:
        await sign_in_identity(client, user.email, "testpass1234", organization.id, user.id, confirmed_second_factor)
        yield client, str(user.id), user.email


@given("an isolated cost list with Aprilhaus gardening and several additional costs")
def populated_costs(world, isolated_cost_identity):
    world.actor, user_id, email = isolated_cost_identity
    world.data.update(cost_email=email, cost_properties=[], costs=[])
    response = world.act("GET", "/api/cost-categories")
    assert response.status_code == 200, world.describe_response()
    category = next(row for row in response.json() if row["code"] == "GARTENPFLEGE")
    for name in ("Aprilhaus", "Maihaus"):
        home = create(world, "/api/properties", {
            "name": name, "management_type": "MIET",
            "data_audience": {"label": name, "reason": "Synthetic cost table journey", "grants": [{
                "user_id": user_id, "capabilities": ["read", "prepare", "approve", "export"],
                "reason": "Synthetic cost table journey",
            }]},
        }, keyed=True)
        world.data["property"] = home
        scope = create_scope(world, user_id, f"Mietkreis {name}")
        world.data["cost_properties"].append(home)
        for index, amount in enumerate(("1250.00", "2345.67", "9876.54")):
            cost = create(world, "/api/cost-entries", {
                "property_id": home["id"], "accounting_scope_id": scope["id"],
                "cost_category_id": category["id"], "cost_category_plan_version": category["plan_version"],
                "invoice_date": f"2026-12-{31 - index}", "service_period_from": "2026-01-01",
                "service_period_to": "2026-12-31", "gross_amount": amount,
                "tenant_distribution_key": "WOHNFLAECHE", "tenant_apportionable": "UMLAGEFAEHIG",
                "source": "MANUAL",
            })
            if index == 0:
                response = world.act("POST", f"/api/cost-entries/{cost['id']}/confirm")
                assert response.status_code == 200, world.describe_response()
            world.data["costs"].append(cost)


@when(parsers.parse("the manager opens the populated cost list at {width:d} pixels"))
@browser_step
async def open_costs(browser_world, width):
    b, page = browser_world, browser_world.page
    await page.set_viewport_size({"width": width, "height": 900})
    await b.context.clear_cookies()
    await b.visit("/kosten")
    await page.get_by_label("E-Mail", exact=True).fill(b.world.data["cost_email"])
    await page.get_by_label("Passwort", exact=True).fill("testpass1234")
    await button(page, "Anmelden").click()
    await answer_second_factor(page)
    await expect(page.get_by_role("heading", name="Kostenpositionen", exact=True)).to_be_visible()
    await expect(page.locator("tbody tr")).to_have_count(6)


async def assert_table_bounds(page):
    bounds = await page.get_by_role("table").evaluate("""table => {
        const card = table.parentElement;
        const rect = card.getBoundingClientRect();
        return {left: rect.left, right: rect.right, viewport: innerWidth,
                width: card.clientWidth, scroll: card.scrollWidth};
    }""")
    assert bounds["left"] >= 0 and bounds["right"] <= bounds["viewport"], bounds
    assert bounds["scroll"] <= bounds["width"], bounds
    if page.viewport_size["width"] == 360:
        await expect(page.locator("tbody tr").first).to_have_css("display", "block")
        await expect(page.locator("tbody td").first).to_have_attribute("data-header", "Datum")


async def assert_page_bounds(page):
    bounds = await page.locator("main").evaluate("""main => ({
        client: main.clientWidth, scroll: main.scrollWidth,
        document: document.documentElement.scrollWidth, viewport: innerWidth
    })""")
    assert bounds["scroll"] <= bounds["client"], bounds
    assert bounds["document"] <= bounds["viewport"], bounds


@then("the cost table stays inside the page and exposes every column")
@browser_step
async def contained_costs(browser_world, tmp_path):
    page = browser_world.page
    table = page.get_by_role("table")
    await expect(table.get_by_role("columnheader")).to_have_text([
        "Datum", "Kategorie", "Objekt", "Brutto", "Status", "Quelle", "",
    ])
    april = table.get_by_role("row").filter(has=value_cell(page, "Aprilhaus"))
    gardening = april.filter(has=value_cell(page, "31.12.2026"))
    await expect(gardening.get_by_role("cell")).to_have_text([
        "31.12.2026", "Gartenpflege", "Aprilhaus", "1.250,00 €", "Bestätigt", "Manuell", "Details",
    ])
    for amount in ("1.250,00 €", "2.345,67 €", "9.876,54 €"):
        await expect(value_cell(table, amount)).to_have_count(2)
    state = os.environ.get("VERWALINO_CAPTURE_STATE", "after")
    directory = ROOT / "docs/assets/design" if os.environ.get("VERWALINO_CAPTURE_DESIGN") == "1" else tmp_path
    await page.screenshot(path=str(directory / f"cost-table-{state}-{page.viewport_size['width']}.png"), full_page=True)
    await assert_table_bounds(page)
    await assert_page_bounds(page)
    await gardening.get_by_role("link", name="Details", exact=True).scroll_into_view_if_needed()
    await expect(gardening.get_by_role("link", name="Details", exact=True)).to_be_in_viewport()
    await assert_page_bounds(page)


@then("the cost filters and expanded creation form preserve the populated table")
@browser_step
async def cost_filters_and_form(browser_world):
    b, page = browser_world, browser_world.page
    april, may = b.world.data["cost_properties"]
    await b.select("Objektfilter", april["id"])
    await expect(page.locator("tbody tr")).to_have_count(3)
    await b.select("Statusfilter", "confirmed")
    await expect(page.locator("tbody tr")).to_have_count(1)
    await expect(value_cell(page, "Aprilhaus")).to_be_visible()
    await b.select("Objektfilter", may["id"])
    await expect(value_cell(page, "Maihaus")).to_be_visible()
    await b.select("Objektfilter", "")
    await expect(page.locator("tbody tr")).to_have_count(2)
    await b.select("Statusfilter", "")
    await expect(page.locator("tbody tr")).to_have_count(6)
    await button(page, "+ Neue Kostenposition").click()
    await expect(page.get_by_role("heading", name="Neue Kostenposition anlegen", exact=True)).to_be_visible()
    await b.select("Objekt *", april["id"])
    await assert_table_bounds(page)
    await expect(page.locator("tbody tr")).to_have_count(6)
    await button(page, "Abbrechen").click()
    await expect(page.get_by_role("heading", name="Neue Kostenposition anlegen", exact=True)).to_have_count(0)
    await assert_page_bounds(page)


@then("the manager opens the confirmed gardening cost details using the keyboard")
@browser_step
async def cost_keyboard_details(browser_world):
    b, page = browser_world, browser_world.page
    await b.select("Objektfilter", b.world.data["cost_properties"][0]["id"])
    await expect(page.locator("tbody tr")).to_have_count(3)
    await b.select("Statusfilter", "confirmed")
    await expect(page.locator("tbody tr")).to_have_count(1)
    details = page.get_by_role("link", name="Details", exact=True)
    await button(page, "CSV herunterladen").focus()
    await page.keyboard.press("Tab")
    await expect(details).to_be_focused()
    await expect(details).to_be_in_viewport()
    await assert_page_bounds(page)
    await page.keyboard.press("Enter")
    await expect(page).to_have_url(f"{b.session.base_url}/kosten/{b.world.data['costs'][0]['id']}")
    await expect(value_cell(page, "1.250,00 €")).to_be_visible()
