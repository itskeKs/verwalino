"""A manager who marked a person as owner finds the unit's ownership form through real pages (#610)."""
import os
from pathlib import Path
from uuid import uuid4

import pytest_asyncio
from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from app.core.security import hash_password
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from tests.bdd.steps.browser_common import answer_second_factor, browser_step, button, choose, expect_date, fill_date, native, sign_in_identity
from tests.bdd.steps.browser_setup import create
from tests.conftest import _api_test_client
from tests.financial_coverage_helpers import attest_fixture

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / 'features/unit_ownership_entry.feature'))
PASSWORD = 'testpass1234'


@pytest_asyncio.fixture
async def entry_identity(migrator_session, confirmed_second_factor):
    """An isolated organization with its own manager, committed so that the UI sees it."""
    organization = Organization(id=uuid4(), name='Eigentümerzuordnung Testverwaltung')
    user = User(id=uuid4(), organization_id=organization.id, email=f'owner-entry-{uuid4()}@example.test',
                display_name='Testverwaltung', password_hash=hash_password(PASSWORD))
    migrator_session.add(organization)
    await migrator_session.flush()
    migrator_session.add(user)
    await migrator_session.flush()
    migrator_session.add(Membership(organization_id=organization.id, user_id=user.id, role='OWNER_ADMIN'))
    await migrator_session.commit()
    async with _api_test_client() as client:
        await sign_in_identity(client, user.email, PASSWORD, organization.id, user.id, confirmed_second_factor)
        yield client, user


def seed(world, identity, property_name, unit_number, marked):
    world.actor, user = identity
    world.data['entry_email'] = user.email
    grant = {'user_id': str(user.id), 'capabilities': ['read', 'prepare', 'approve', 'export'], 'reason': 'Synthetic browser journey'}
    home = create(world, '/api/properties', {
        'name': property_name, 'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': property_name, 'reason': 'Synthetic browser journey', 'grants': [grant]},
    }, keyed=True)
    world.data['entry_property'] = home
    create(world, '/api/units', {'property_id': home['id'], 'number': unit_number, 'usage_type': 'WOHNUNG',
                                 'area': '70', 'mea': '1000'})
    person = create(world, '/api/persons', {'first_name': 'Anna', 'last_name': 'Beispiel'})
    domain = create(world, '/api/person-data-domains', {'person_id': person['id'], 'reason_code': 'INITIAL_SETUP'}, keyed=True)
    create(world, f"/api/person-data-domains/{domain['id']}/grants", {
        'user_id': str(user.id), 'capabilities': ['read', 'prepare', 'export'], 'reason_code': 'TEAM_ACCESS',
    }, keyed=True)
    world.data['entry_person'] = person
    if marked:
        create(world, '/api/owner-profiles', {'person_id': person['id']})


@given(parsers.parse('the WEG object "{name}" has the unit "{number}" and Anna Beispiel is not marked as owner'))
def anna_unmarked(world, entry_identity, name, number):
    seed(world, entry_identity, name, number, marked=False)


@given(parsers.parse('the WEG object "{name}" has the unit "{number}" and Anna Beispiel is marked as owner'))
def anna_marked(world, entry_identity, name, number):
    seed(world, entry_identity, name, number, marked=True)


async def sign_in(b, width):
    page = b.page
    await page.set_viewport_size({'width': width, 'height': 900})
    await b.context.clear_cookies()
    await b.visit('/objekte')
    await page.get_by_label('E-Mail', exact=True).fill(b.world.data['entry_email'])
    await page.get_by_label('Passwort', exact=True).fill(PASSWORD)
    await button(page, 'Anmelden').click()
    await answer_second_factor(page)
    await expect(page.get_by_role('heading', name='Objekte', exact=True)).to_be_visible()


async def capture(page, name, width, present, state=None, anchor=None):
    """Before/after pictures for the PR and DESIGN.md: taken on the old pages when the entry is missing."""
    if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
        state = state or ('after' if await present.count() else 'before')
        if anchor is not None:
            # Below the sticky receipt line, which would otherwise hide the heading.
            await anchor.evaluate("element => { element.style.scrollMarginTop = '56px'; element.scrollIntoView({block: 'start'}); }")
        await page.screenshot(path=str(ROOT / f'docs/assets/design/unit-ownership-entry/{state}-{name}-{width}.png'))


async def save_ownership(b, owner, valid_from, shot):
    """The unit page's own form: the entry has opened it, so only the date is left to the user."""
    page = b.page
    await expect(page.get_by_role('heading', name='Neues Eigentum anlegen', exact=True)).to_be_in_viewport()
    selection = page.get_by_role('combobox', name='Eigentümer *', exact=True)
    date_field = page.get_by_label('Gültig ab *', exact=True)
    # The form starts at what is still open: the owner when the person page chose it, the date otherwise.
    await expect(date_field if not owner else selection).to_be_focused()
    await capture(page, shot, page.viewport_size['width'], None, state='after')  # the form, as the entry left it
    if owner:
        await choose(selection, label=owner)
    await expect((await native(selection)).locator('option:checked')).to_have_text('Anna Beispiel')
    await expect_date(date_field, '')
    await fill_date(date_field, valid_from)
    await button(page, 'Speichern').click()
    await expect(page.get_by_role('status').filter(has_text='Eigentum gespeichert.')).to_be_visible()


@when(parsers.parse('I mark Anna as owner and assign her the unit "{number}" from 1 January 2020 on her page at {width:d} px'))
@browser_step
async def from_person_page(browser_world, number, width):
    b, page = browser_world, browser_world.page
    await sign_in(b, width)
    await b.visit('/personen')
    await page.get_by_role('link', name='Anna Beispiel', exact=True).click()
    await button(page, 'Als Eigentümer kennzeichnen').click()
    await expect(page.get_by_role('status').filter(has_text='Eigentümerprofil gespeichert.')).to_be_visible()
    card = page.get_by_role('region', name='Eigentümer von Einheiten', exact=True)
    hint = card.get_by_text('Für Sie ist keine Einheit sichtbar, die dieser Person als Eigentümer zugeordnet ist.')
    if await card.count():
        await expect(hint).to_be_visible()  # loaded: the picture shows the card, not its loading line
    await capture(page, 'person', width, card, anchor=page.get_by_role('heading', name='Rollen / Profile', exact=True))
    await expect(hint).to_be_visible()
    # The option names the property after the unit, like the person page's own table does.
    await choose(card.get_by_role('combobox', name='Einheit *', exact=True), label=f"Einheit {number} · {b.world.data['entry_property']['name']}")
    await button(card, 'Eigentum zuordnen').click()
    await save_ownership(b, None, '2020-01-01', 'form-from-person')


@when(parsers.parse('I assign Anna the unit "{number}" from 1 January 2020 starting at the unit list of "{name}" at {width:d} px'))
@browser_step
async def from_unit_list(browser_world, number, name, width):
    b, page = browser_world, browser_world.page
    await sign_in(b, width)
    await b.visit(f"/objekte/{b.world.data['entry_property']['id']}")
    await expect(page.get_by_role('heading', name=name, exact=True)).to_be_visible()
    entry = page.get_by_role('link', name=f'Eigentümer zuweisen, Einheit {number}', exact=True)
    await capture(page, 'units', width, entry, anchor=page.get_by_role('heading', name='Einheiten', exact=True))
    await entry.click()
    await expect(page.get_by_role('heading', name=f'Einheit {number}', exact=True)).to_be_visible()
    await save_ownership(b, 'Anna Beispiel', '2020-01-01', 'form-from-units')


@then(parsers.parse('Anna\'s page lists the unit "{number}" of "{name}" from 01.01.2020'))
@browser_step
async def person_lists_unit(browser_world, number, name):
    b, page = browser_world, browser_world.page
    await b.visit(f"/personen/{b.world.data['entry_person']['id']}")
    card = page.get_by_role('region', name='Eigentümer von Einheiten', exact=True)
    await capture(page, 'person-assigned', page.viewport_size['width'], card, state='after', anchor=card)
    row = card.get_by_role('row').filter(has=page.get_by_role('link', name=f'Einheit {number} · {name}', exact=True))
    await expect(row).to_contain_text('01.01.2020')
    await expect(row).to_contain_text('offen')


@then(parsers.parse('the Hausgeld plan of "{name}" for {year:d} can be calculated'))
def plan_computes(world, name, year):
    """Without an owner of every unit the plan stops with "Einheit ... hat zum Planbeginn am ... keinen Eigentümer"."""
    plan = create(world, '/api/economic-plans', {'property_id': world.data['entry_property']['id'], 'plan_year': year})
    inputs = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Garten', 'planned_amount': '1200.00'}],
              'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/compute", json=inputs)
    assert answer.status_code == 200, world.describe_response()
