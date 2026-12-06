"""Bind the standing-statement scenarios (issue #1067) through the HTTP API.

One owner holds the whole WEG, so a plan total is her Soll: 600 euros a month is 7200 euros a year, and the figures of the
third scenario are the ones of the issue's user check. Expected values are computed by hand (docs/m4-weg-abrechnung.md,
the split-payer rule: `R_c = min(max(R, 0), max(Soll - H, 0))`, and the reserve takes `R_c + share(H) - planned reserve` out).
"""
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

# Each scenario builds a WEG of its own; the records are released after every scenario like in the other WEG features.
pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_standing_statement.feature'))

CONFLICT = 'Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.'


def one_owner_property(world, seed_data):
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {'name': 'WEG Lindenweg 3', 'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Lindenweg', 'reason': 'Synthetic standing statement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic standing statement'}]}}, keyed=True)
    unit = create(world, '/api/units', {'property_id': home['id'], 'number': '1', 'usage_type': 'WOHNUNG',
                                        'mea': '1000', 'area': '100'})
    person = create_person(world, 'Verwaltung Alpha', 'Anna Berg')
    owner = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'], 'valid_from': '2020-01-01'})
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Lindenweg', 'valid_from': '2020-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic standing statement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000',
                                                   'label': 'WEG Giro'})
    return {'basis': basis, 'owner': owner['id'], 'bank': account['id']}


def finalized_plan(world, w, year, *, costs, reserve='0.00', correction_of=None):
    if correction_of:
        response = world.act('POST', f'/api/economic-plans/{correction_of}/correction')
        assert response.status_code == 201, world.describe_response()
        plan = response.json()
    else:
        plan = create(world, '/api/economic-plans', {**w['basis'], 'plan_year': year,
            'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung', 'planned_amount': costs,
                                 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': reserve}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
    response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, world.describe_response()
    return plan['id']


def draft_statement(world, w, year, plan):
    return create(world, '/api/weg-settlements', {**w['basis'], 'economic_plan_id': plan,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})['id']


def coverage(w):
    return {'paid_advances': [{'owner_profile_id': w['owner'], 'paid_total': '0.00'}]}


def finalize_statement(world, w, run):
    world.run(attest_fixture(world.actor, 'settlement', run, coverage(w)))
    response = world.act('POST', f'/api/weg-settlements/{run}/finalize', json=coverage(w))
    assert response.status_code == 200, world.describe_response()
    return response.json()


def book(world, w, kind, amount, value_date):
    payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN', 'owner_profile_id': w['owner'],
        'amount': amount, 'value_date': value_date, 'payment_type': kind,
        'period_year': int(value_date[:4]), 'period_month': int(value_date[5:7])})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, world.describe_response()


def correction_of(world, run):
    response = world.act('POST', f'/api/settlements/{run}/correction')
    assert response.status_code == 201, world.describe_response()
    return response.json()['id']


@given('a WEG with one owner whose annual statements for 2024 and 2025 are finalized', target_fixture='standing')
def two_finalized_years(world, seed_data):
    w = one_owner_property(world, seed_data)
    # 600 euros a month: 6000 euros of costs and 1200 euros of reserve make a Soll of 7200 euros a year.
    for year in (2024, 2025):
        w[f'plan_{year}'] = finalized_plan(world, w, year, costs='6000.00', reserve='1200.00')
        if year == 2025:
            # The whole Soll paid as Hausgeld carries 7200 x 1200 / 7200 = 1200 euros of reserve into 2025.
            book(world, w, 'HAUSGELD_VORSCHUSS', '7200.00', '2025-03-01')
        w[f'run_{year}'] = draft_statement(world, w, year, w[f'plan_{year}'])
        finalize_statement(world, w, w[f'run_{year}'])
    return w


@given('a correction of the 2025 statement is open as a draft')
def draft_correction_of_2025(world, standing):
    standing['draft'] = correction_of(world, standing['run_2025'])


@when('I create a second annual statement for 2025')
def second_statement(world, standing):
    world.act('POST', '/api/weg-settlements', json={**standing['basis'], 'economic_plan_id': standing['plan_2025'],
                                                    'period_start': '2025-01-01', 'period_end': '2025-12-31'})


@then('it is refused because the period overlaps a finalized WEG statement')
def second_statement_refused(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()['detail'] == {'code': 'settlement_period_conflict', 'message': CONFLICT}


@then('a correction of the finalized 2025 statement can still be created')
def correction_still_possible(world, standing):
    assert correction_of(world, standing['run_2025'])


@when('I calculate the annual statement for 2026', target_fixture='next_year')
def calculate_2026(world, standing):
    plan = finalized_plan(world, standing, 2026, costs='6000.00', reserve='1200.00')
    run = draft_statement(world, standing, 2026, plan)
    world.run(attest_fixture(world.actor, 'settlement', run, coverage(standing)))
    world.act('POST', f'/api/weg-settlements/{run}/compute', json=coverage(standing))
    return run


@then('it calculates and its reserve ledger opens with the closing balance of the finalized 2025')
def opens_with_closing_of_2025(world, next_year):
    assert world.response.status_code == 200, world.describe_response()
    ledger = world.act('GET', f'/api/weg-settlements/{next_year}/reserve-ledger')
    assert ledger.status_code == 200, world.describe_response()
    assert ledger.json()['opening_balance'] == '1200.00'


@given(parsers.parse('a WEG with one owner who paid {hausgeld:d} euros Hausgeld and {reserve:d} euros reserve share '
                     'against a Soll of {soll:d} euros'), target_fixture='standing')
def paid_against_soll(world, seed_data, hausgeld, reserve, soll):
    w = one_owner_property(world, seed_data)
    w['plan_2025'] = finalized_plan(world, w, 2025, costs=f'{soll}.00')
    book(world, w, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2025-02-01')
    book(world, w, 'RUECKLAGENANTEIL', f'{reserve}.00', '2025-02-01')
    w['run_2025'] = draft_statement(world, w, 2025, w['plan_2025'])
    finalize_statement(world, w, w['run_2025'])
    return w


@when(parsers.parse('the plan is corrected to a Soll of {soll:d} euros and the 2025 statement is corrected'), target_fixture='draft')
def plan_and_statement_corrected(world, standing, soll):
    corrected = finalized_plan(world, standing, 2025, costs=f'{soll}.00', correction_of=standing['plan_2025'])
    draft = correction_of(world, standing['run_2025'])
    response = world.act('PATCH', f'/api/weg-settlements/{draft}/economic-plan', json={
        'expected_plan_id': standing['plan_2025'], 'successor_id': corrected, 'confirmed': True,
        'reason': 'Reviewed corrected plan'})
    assert response.status_code == 200, world.describe_response()
    world.run(attest_fixture(world.actor, 'settlement', draft, coverage(standing)))
    world.act('POST', f'/api/weg-settlements/{draft}/compute', json=coverage(standing))
    return draft


@then(parsers.parse('the draft correction shows {paid:d} euros paid and a reserve ledger of plus {plus:d}, minus {minus:d} '
                    'and a closing balance of {closing:d} euros'))
def correction_books_its_own_share(world, standing, draft, paid, plus, minus, closing):
    assert world.response.status_code == 200, world.describe_response()
    owner = next(row for row in world.response.json()['owner_results'] if row['owner_profile_id'] == standing['owner'])
    assert owner['paid'] == f'{paid}.00'
    ledger = world.act('GET', f'/api/weg-settlements/{draft}/reserve-ledger').json()
    # The Hausgeld of the owner carries no reserve share (the plan has no reserve), so its row is 0,00 euros.
    amounts = [row['amount'] for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION' and row['amount'] != '0.00']
    assert amounts == [f'{plus}.00', f'-{minus}.00']
    assert (ledger['frozen'], ledger['closing_balance']) == (False, f'{closing}.00')
