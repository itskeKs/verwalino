"""Bind the scenarios of issue #1039 (a WEG year stays correctable after a later statement caught its payment up).

One owner holds the whole WEG. The Gartenpflege of 1.200,00 € is invoiced on 01.12.2023 and paid on 28.12.2023, but its bank line is
assigned only after the statements of 2023 and 2024 were finalized, so neither charged it and the statement of 2025 caught it up and
keeps it. By hand: 2025 charges 1.200,00 €; the corrected 2024 finds the line charged by the statement in force of 2025 and charges
0,00 € (no refusal); the corrected 2025 keeps the line, because no statement before it charges it: 0,00 + 0,00 + 1.200,00 = 1.200,00 €
once, in either order of the two corrections.

The last scenario splits a Gartenpflege of 200,00 € (invoice 20.04.2023) over two bank lines assigned after 2023 and 2024 were finalized:
60,00 € on 01.05.2023 and 140,00 € on 14.06.2024. The statement of 2025, with the open 140,00 € declared as not paid in the year,
catches up the first line (60,00 €); the line assigned later belongs to 2024 alone. By hand: the corrected 2023 charges 0,00 € (its line
is held by 2025), the corrected 2024 charges 140,00 € and 2025 keeps 60,00 €: 0,00 + 140,00 + 60,00 = 200,00 € once, each line in one year.
"""
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.cost_payment import pay_cost
from tests.bdd.test_weg_standing_statement import (
    coverage, draft_statement, finalize_statement, finalized_plan, one_owner_property)
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_cost_catchup_correction.feature'))

GARTEN = Decimal('1200.00')
PAID_1_MAY_2023 = 'gezahlt am 01.05.2023 (Zahlung 60,00 € von 200,00 €)'
PAID_14_JUNE_2024 = 'gezahlt am 14.06.2024 (Zahlung 140,00 € von 200,00 €)'


def statement(world, run):
    return world.look(world.actor, f'/api/weg-settlements/{run}')


def pdf(world, run):
    return world.look(world.actor, f'/api/weg-settlements/{run}/pdf').content


def correction_of(world, run):
    response = world.act('POST', f'/api/settlements/{run}/correction')
    assert response.status_code == 201, world.describe_response()
    return response.json()['id']


def calculate(world, w, run):
    world.run(attest_fixture(world.actor, 'settlement', run, coverage(w)))
    return world.act('POST', f'/api/weg-settlements/{run}/compute', json=coverage(w))


def gartenpflege(response):
    """The Gartenpflege lines of a calculated statement: (total, note) of each cost line."""
    return [(Decimal(line['total_amount']), line['note']) for line in response.json()['lines']
            if line['line_type'] == 'COST' and line['cost_category_code'] == 'GARTENPFLEGE']


@given('a WEG with one owner whose annual statements for 2023 and 2024 are finalized', target_fixture='weg')
def two_closed_years(world, seed_data):
    w = one_owner_property(world, seed_data)
    for year in (2023, 2024):
        w[f'plan_{year}'] = finalized_plan(world, w, year, costs='6000.00')
        w[f'run_{year}'] = draft_statement(world, w, year, w[f'plan_{year}'])
        finalize_statement(world, w, w[f'run_{year}'])
    return w


def confirmed_gartenpflege(world, weg, **fields):
    """Create and confirm a Gartenpflege cost entry with the given document, dates and gross amount; returns its id."""
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**weg['basis'], 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL', **fields})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    return cost['id']


@given('the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards')
def late_payment(world, weg):
    cost_id = confirmed_gartenpflege(world, weg, document_number='RE-GARTEN-2023', invoice_date='2023-12-01',
        service_period_from='2023-12-01', service_period_to='2023-12-31', gross_amount='1200.00')
    pay_cost(world, weg['bank'], cost_id, '1200.00', '2023-12-28')


@given('the bank payment of 1 May 2023 of 60 euros for a Gartenpflege of 200 euros is assigned afterwards')
def first_part_payment(world, weg):
    weg['cost'] = confirmed_gartenpflege(world, weg, document_number='RE-GARTEN-2023-04', invoice_date='2023-04-20',
        service_period_from='2023-04-01', service_period_to='2023-04-30', gross_amount='200.00')
    pay_cost(world, weg['bank'], weg['cost'], '60.00', '2023-05-01')


def freeze_statements(world, weg):
    """What the finalized statements look like now: nothing that is corrected beside them may change it."""
    weg['frozen'] = {year: (statement(world, weg[f'run_{year}']).json(), pdf(world, weg[f'run_{year}']))
                     for year in (2023, 2024, 2025)}
    weg['in_force'] = {year: weg[f'run_{year}'] for year in (2023, 2024, 2025)}


@given('the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros')
def year_2025_finalized(world, weg):
    weg['plan_2025'] = finalized_plan(world, weg, 2025, costs='6000.00')
    weg['run_2025'] = draft_statement(world, weg, 2025, weg['plan_2025'])
    finalized = finalize_statement(world, weg, weg['run_2025'])
    assert Decimal(finalized['total_cost']) == GARTEN
    freeze_statements(world, weg)


@given('the annual statement for 2025 is finalized with the rest declared as not paid in the year '
       'and charges 60 euros of that Gartenpflege')
def year_2025_finalized_with_rest_declared(world, weg):
    weg['plan_2025'] = finalized_plan(world, weg, 2025, costs='6000.00')
    weg['run_2025'] = draft_statement(world, weg, 2025, weg['plan_2025'])
    # 140,00 euros of the cost are open and its invoice date is before the year end: the statement names them as not paid.
    values = {**coverage(weg), 'cost_payments': [{'cost_entry_id': weg['cost'], 'paid_on': None, 'bank_account_id': None}]}
    world.run(attest_fixture(world.actor, 'settlement', weg['run_2025'], values))
    response = world.act('POST', f"/api/weg-settlements/{weg['run_2025']}/finalize", json=values)
    assert response.status_code == 200, world.describe_response()
    assert Decimal(response.json()['total_cost']) == Decimal('60.00')
    freeze_statements(world, weg)


@given('a second bank payment of 14 June 2024 of 140 euros for that Gartenpflege is assigned afterwards')
def second_part_payment(world, weg):
    pay_cost(world, weg['bank'], weg['cost'], '140.00', '2024-06-14')


@given('a correction of the 2024 annual statement is open as a draft')
def open_correction_2024(world, weg):
    weg['draft_2024'] = correction_of(world, weg['run_2024'])
    assert calculate(world, weg, weg['draft_2024']).status_code == 200, world.describe_response()


@when('I correct the 2023 annual statement and calculate it', target_fixture='calculated')
def correct_2023(world, weg):
    weg['draft_2023'] = correction_of(world, weg['run_2023'])
    return calculate(world, weg, weg['draft_2023'])


@when('I finalize the correction of the 2023 annual statement')
def finalize_correction_2023(world, weg):
    finalize_statement(world, weg, weg['draft_2023'])
    weg['in_force'][2023] = weg['draft_2023']


@when('I correct the 2024 annual statement and calculate it', target_fixture='calculated')
def correct_2024(world, weg):
    weg['draft_2024'] = correction_of(world, weg['run_2024'])
    return calculate(world, weg, weg['draft_2024'])


@when('I finalize the correction of the 2024 annual statement')
def finalize_correction_2024(world, weg):
    finalize_statement(world, weg, weg['draft_2024'])
    weg['in_force'][2024] = weg['draft_2024']


@when('I correct the 2025 annual statement and calculate it', target_fixture='calculated')
def correct_2025(world, weg):
    weg['draft_2025'] = correction_of(world, weg['run_2025'])
    return calculate(world, weg, weg['draft_2025'])


@when('I correct the 2025 annual statement and finalize it')
def correct_and_finalize_2025(world, weg):
    weg['draft_2025'] = correction_of(world, weg['run_2025'])
    assert calculate(world, weg, weg['draft_2025']).status_code == 200, world.describe_response()
    finalize_statement(world, weg, weg['draft_2025'])
    weg['in_force'][2025] = weg['draft_2025']


@then('the finalized annual statements of 2023, 2024 and 2025 keep their digest, figures and PDF')
def frozen_statements_unchanged(world, weg):
    for year, (before, before_pdf) in weg['frozen'].items():
        run = weg[f'run_{year}']
        after = statement(world, run).json()
        assert after['snapshot_sha256'] == before['snapshot_sha256'] and after['owner_results'] == before['owner_results']
        assert pdf(world, run) == before_pdf


@then('it calculates and charges no Gartenpflege')
def charges_nothing(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert gartenpflege(calculated) == [] and Decimal(calculated.json()['total_cost']) == Decimal('0.00')


@then('the statements in force charge the Gartenpflege of 1200 euros once')
def once_over_the_three_years(world, weg):
    totals = [Decimal(statement(world, weg['in_force'][year]).json()['total_cost']) for year in (2023, 2024, 2025)]
    assert totals == [Decimal('0.00'), Decimal('0.00'), GARTEN] and sum(totals) == GARTEN


@then('it still charges the Gartenpflege of 1200 euros')
def still_charges(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert {total for total, _ in gartenpflege(calculated)} == {GARTEN}
    assert Decimal(calculated.json()['total_cost']) == GARTEN


@then('it charges the Gartenpflege payment of 140 euros of 14 June 2024')
def charges_second_payment(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert gartenpflege(calculated) == [(Decimal('140.00'), PAID_14_JUNE_2024)]
    assert Decimal(calculated.json()['total_cost']) == Decimal('140.00')


@then('the statements in force of 2023, 2024 and 2025 charge 0, 140 and 60 euros of the Gartenpflege, each bank line once')
def each_bank_line_once(world, weg):
    in_force = {year: statement(world, weg['in_force'][year]) for year in (2023, 2024, 2025)}
    totals = [Decimal(in_force[year].json()['total_cost']) for year in in_force]
    assert totals == [Decimal('0.00'), Decimal('140.00'), Decimal('60.00')] and sum(totals) == Decimal('200.00')
    assert {year: gartenpflege(response) for year, response in in_force.items()} == {
        2023: [], 2024: [(Decimal('140.00'), PAID_14_JUNE_2024)], 2025: [(Decimal('60.00'), PAID_1_MAY_2023)]}
