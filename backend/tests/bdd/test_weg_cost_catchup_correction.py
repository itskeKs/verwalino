"""Bind the scenarios of issue #1039 (a WEG year stays correctable after a later statement caught its payment up).

One owner holds the whole WEG. The Gartenpflege of 1.200,00 € is invoiced on 01.12.2023 and paid on 28.12.2023, but its bank line is
assigned only after the statements of 2023 and 2024 were finalized, so neither charged it and the statement of 2025 caught it up.
By hand: 2025 charges 1.200,00 €; the corrected 2024 charges 1.200,00 € (the line is in the closed year 2023, which nothing before the
corrected year charged); the corrected 2025 finds it charged and charges 0,00 €: 0,00 + 1.200,00 + 0,00 = 1.200,00 € once.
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


@given('the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards')
def late_payment(world, weg):
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**weg['basis'], 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': 'RE-GARTEN-2023',
        'invoice_date': '2023-12-01', 'service_period_from': '2023-12-01', 'service_period_to': '2023-12-31',
        'gross_amount': '1200.00', 'owner_distribution_key': 'MEA', 'tenant_apportionable': 'NICHT_UMLAGEFAEHIG',
        'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    pay_cost(world, weg['bank'], cost['id'], '1200.00', '2023-12-28')


@given('the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros')
def year_2025_finalized(world, weg):
    weg['plan_2025'] = finalized_plan(world, weg, 2025, costs='6000.00')
    weg['run_2025'] = draft_statement(world, weg, 2025, weg['plan_2025'])
    finalized = finalize_statement(world, weg, weg['run_2025'])
    assert Decimal(finalized['total_cost']) == GARTEN
    # What the finalized statements look like now: nothing that is corrected beside them may change it.
    weg['frozen'] = {year: (statement(world, weg[f'run_{year}']).json(), pdf(world, weg[f'run_{year}']))
                     for year in (2023, 2024, 2025)}


@given('a correction of the 2024 annual statement is open as a draft')
def open_correction_2024(world, weg):
    weg['draft_2024'] = correction_of(world, weg['run_2024'])
    assert calculate(world, weg, weg['draft_2024']).status_code == 200, world.describe_response()


@when('I correct the 2024 annual statement and calculate it', target_fixture='calculated')
def correct_2024(world, weg):
    weg['draft_2024'] = correction_of(world, weg['run_2024'])
    return calculate(world, weg, weg['draft_2024'])


@when('I finalize the correction of the 2024 annual statement')
def finalize_correction_2024(world, weg):
    world.run(attest_fixture(world.actor, 'settlement', weg['draft_2024'], coverage(weg)))
    response = world.act('POST', f"/api/weg-settlements/{weg['draft_2024']}/finalize", json=coverage(weg))
    assert response.status_code == 200, world.describe_response()


@when('I correct the 2025 annual statement and calculate it', target_fixture='calculated')
def correct_2025(world, weg):
    weg['draft_2025'] = correction_of(world, weg['run_2025'])
    return calculate(world, weg, weg['draft_2025'])


@then('it calculates and charges the Gartenpflege of 1200 euros, naming the payment of 28.12.2023')
def charges_garten_once(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert {total for total, _ in gartenpflege(calculated)} == {GARTEN}
    assert {note for _, note in gartenpflege(calculated)} == {'gezahlt am 28.12.2023'}
    assert Decimal(calculated.json()['total_cost']) == GARTEN


@then('the finalized annual statements of 2023, 2024 and 2025 keep their digest, figures and PDF')
def frozen_statements_unchanged(world, weg):
    for year, (before, before_pdf) in weg['frozen'].items():
        run = weg[f'run_{year}']
        after = statement(world, run).json()
        assert after['snapshot_sha256'] == before['snapshot_sha256'] and after['owner_results'] == before['owner_results']
        assert pdf(world, run) == before_pdf


@then('it charges no Gartenpflege')
def charges_nothing(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert gartenpflege(calculated) == [] and Decimal(calculated.json()['total_cost']) == Decimal('0.00')


@then('the three years together charge the Gartenpflege of 1200 euros once')
def once_over_the_three_years(world, weg):
    totals = [Decimal(statement(world, weg['run_2023']).json()['total_cost']),
              Decimal(statement(world, weg['draft_2024']).json()['total_cost']),
              Decimal(statement(world, weg['draft_2025']).json()['total_cost'])]
    assert totals == [Decimal('0.00'), GARTEN, Decimal('0.00')] and sum(totals) == GARTEN


@then('it still charges the Gartenpflege of 1200 euros')
def still_charges(world, calculated):
    assert calculated.status_code == 200, world.describe_response()
    assert {total for total, _ in gartenpflege(calculated)} == {GARTEN}
    assert Decimal(calculated.json()['total_cost']) == GARTEN
