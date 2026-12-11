"""A correction draft of a Wirtschaftsplan starts with the positions of the plan it corrects (#1076, #1225), through the real API."""
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, then, when, scenarios

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_property
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / 'features/economic_plan_correction.feature'))

POSITIONS = [
    {'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege', 'planned_amount': '1200.00'},
    {'category_code': 'HAUSMEISTER', 'label': 'Hausmeister', 'planned_amount': '800.00'},
    {'category_code': 'WINTERDIENST', 'label': 'Winterdienst', 'planned_amount': '500.00'},
]


SHORT_POSITIONS = [
    {'category_code': 'GARTENPFLEGE', 'label': 'Gartenpflege', 'planned_amount': '1200.00'},
    {'category_code': 'HAUSMEISTER', 'label': 'Hausmeister', 'planned_amount': '600.00'},
]


def advances(plan):
    return sum((Decimal(line['planned_amount']) for line in plan['lines'] if line['line_type'] == 'OWNER_ADVANCE'), Decimal('0.00'))


@given('a finalized Wirtschaftsplan with the positions Gartenpflege 1200 euros, Hausmeister 800 euros and Winterdienst 500 euros')
def finalized_plan(world, period_data_cleanup):
    world.actor = world.administrator_of('Verwaltung Alpha')
    data = world.run(period_property(world.actor, month=1))
    plan = world.run(create(world.actor, '/api/economic-plans', {
        'property_id': data['property']['id'], 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}))
    inputs = {'planned_costs': POSITIONS, 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['plans'] = {'original': answer.json()}


@when('the manager creates a correction of the Wirtschaftsplan')
def create_correction(world):
    answer = world.act('POST', f"/api/economic-plans/{world.data['plans']['original']['id']}/correction")
    assert answer.status_code == 201, world.describe_response()
    shown = world.act('GET', f"/api/economic-plans/{answer.json()['id']}")
    assert shown.status_code == 200, world.describe_response()
    assert shown.json() == answer.json()
    world.data['plans']['draft'] = shown.json()


@when('the manager changes the first position of the correction to 1250 euros and finalizes it')
def finalize_changed_correction(world):
    draft = world.data['plans']['draft']
    rows = [{**row, 'planned_amount': '1250.00'} if index == 0 else row
            for index, row in enumerate(draft['draft_inputs']['planned_costs'])]
    inputs = {'planned_costs': rows, 'reserve_contribution_total': draft['draft_inputs']['reserve_contribution_total']}
    world.run(attest_fixture(world.actor, 'economic_plan', draft['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{draft['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['plans']['correction'] = answer.json()


@then('the correction draft shows Gartenpflege 1200 euros, Hausmeister 800 euros and Winterdienst 500 euros in that order')
def draft_shows_positions(world):
    draft = world.data['plans']['draft']
    assert draft['status'] == 'draft'
    # What the manager edits, and the lines of the plan it started from.
    assert [(row['label'], Decimal(row['planned_amount'])) for row in draft['draft_inputs']['planned_costs']] == [
        ('Gartenpflege', Decimal('1200')), ('Hausmeister', Decimal('800')), ('Winterdienst', Decimal('500'))]
    assert [(line['label'], line['planned_amount']) for line in draft['lines'] if line['line_type'] == 'PLANNED_COST'] == [
        ('Gartenpflege', '1200.00'), ('Hausmeister', '800.00'), ('Winterdienst', '500.00')]


@then('the Wirtschaftsplan it corrects is unchanged')
def original_unchanged(world):
    plans = world.data['plans']
    shown = world.act('GET', f"/api/economic-plans/{plans['original']['id']}")
    assert shown.status_code == 200, world.describe_response()
    # Lines, amounts and digest as they were; the pointer to the correction is the one new fact.
    assert shown.json() == {**plans['original'], 'superseded_by_id': plans['draft']['id']}


@then('the new plan totals 2550 euros')
def new_plan_total(world):
    correction = world.data['plans']['correction']
    assert correction['status'] == 'finalized' and advances(correction) == Decimal('2550.00')


@then('the old plan still totals 2500 euros and is marked as replaced by the correction')
def old_plan_total(world):
    plans = world.data['plans']
    shown = world.act('GET', f"/api/economic-plans/{plans['original']['id']}")
    assert shown.status_code == 200, world.describe_response()
    assert advances(shown.json()) == Decimal('2500.00')
    assert shown.json() == {**plans['original'], 'superseded_by_id': plans['correction']['id']}


@given('a finalized Wirtschaftsplan without a data basis with the positions Gartenpflege 1200 euros and Hausmeister 600 euros')
def finalized_plan_without_data_basis(world, period_data_cleanup):
    from sqlalchemy import text

    from tests.bdd.world import target_url
    from tests.test_scoped_account_statements import mutate

    if target_url():
        pytest.skip('A plan frozen without a data basis exists only as older data, which a direct database connection produces; an external installation offers none.')
    world.actor = world.administrator_of('Verwaltung Alpha')
    data = world.run(period_property(world.actor, month=1))
    plan = world.run(create(world.actor, '/api/economic-plans', {
        'property_id': data['property']['id'], 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}))
    inputs = {'planned_costs': SHORT_POSITIONS, 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/compute", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    # What the product finalized before the attestation existed: the lines, and no data basis in the snapshot.
    world.run(mutate(text("UPDATE economic_plan SET status='finalized',finalized_at=now(),"
        "snapshot_payload=snapshot_payload - 'financial_input_coverage',snapshot_sha256=:sha WHERE id=:id"),
        {'id': plan['id'], 'sha': 'd' * 64}))
    shown = world.act('GET', f"/api/economic-plans/{plan['id']}")
    assert shown.status_code == 200, world.describe_response()
    assert shown.json()['status'] == 'finalized' and shown.json()['draft_inputs'] is None
    world.data['plans'] = {'original': shown.json()}


def editor_request(draft, first=None):
    """What the page sends for the rows its editor shows, the first amount changed when `first` is given."""
    rows = [{**row, 'planned_amount': first} if first and index == 0 else row
            for index, row in enumerate(draft['draft_inputs']['planned_costs'])]
    return {'planned_costs': rows, 'reserve_contribution_total': draft['draft_inputs']['reserve_contribution_total']}


@when('the manager changes the first position of the correction to 1300 euros and calculates it')
def calculate_changed_correction(world):
    draft = world.data['plans']['draft']
    inputs = editor_request(draft, first='1300.00')
    world.run(attest_fixture(world.actor, 'economic_plan', draft['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{draft['id']}/compute", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['plans']['calculated'] = answer.json()


@when('the manager calculates the correction without any position')
def calculate_without_position(world):
    draft = world.data['plans']['draft']
    inputs = {'planned_costs': [], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', draft['id'], inputs))
    world.act('POST', f"/api/economic-plans/{draft['id']}/compute", json=inputs)


@then('the correction draft shows Gartenpflege 1200 euros and Hausmeister 600 euros in that order')
@then('the correction draft still shows Gartenpflege 1200 euros and Hausmeister 600 euros in that order')
def draft_shows_short_positions(world):
    shown = world.act('GET', f"/api/economic-plans/{world.data['plans']['draft']['id']}")
    assert shown.status_code == 200, world.describe_response()
    draft = shown.json()
    assert draft['status'] == 'draft'
    assert [(row['label'], Decimal(row['planned_amount'])) for row in draft['draft_inputs']['planned_costs']] == [
        ('Gartenpflege', Decimal('1200')), ('Hausmeister', Decimal('600'))]
    assert [(line['label'], line['planned_amount']) for line in draft['lines'] if line['line_type'] == 'PLANNED_COST'] == [
        ('Gartenpflege', '1200.00'), ('Hausmeister', '600.00')]


@then('the calculated correction totals 1900 euros')
def calculated_correction_total(world):
    calculated = world.data['plans']['calculated']
    assert calculated['status'] == 'draft' and advances(calculated) == Decimal('1900.00')
    assert [(line['label'], line['planned_amount']) for line in calculated['lines'] if line['line_type'] == 'PLANNED_COST'] == [
        ('Gartenpflege', '1300.00'), ('Hausmeister', '600.00')]


@then('the calculation is refused because the correction has no position')
def calculation_refused_without_position(world):
    assert world.response.status_code == 422, world.describe_response()
    detail = world.response.json()['detail']
    assert detail['code'] == 'plan_positions_missing' and detail['message'].startswith('Ohne Position'), detail
