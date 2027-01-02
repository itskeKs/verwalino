"""Bind the finalization scenarios of issue #1139 through the HTTP API.

One owner holds the whole WEG, so a plan total is her Soll and the figures are the ones of the issue, computed by hand with the
split-payer rule `R_c = min(max(R, 0), max(Soll - H, 0))` (the reserve takes `R_c + share(H) - planned reserve` out): 2025 with a
Hausgeld of 11.000,00 € and a Rücklagenanteil of 1.000,00 € against a Soll of 12.000,00 € takes 1.000,00 € out and closes at 0,00 €;
corrected to a Soll of 11.500,00 € it takes 500,00 € out and closes at 500,00 €. A Vermögensbericht of 2025 copies the ledger of the
statement that stands: 0,00 € while the correction is a draft, 500,00 € once it is finalized; the 500,00 € is what finalizing it in
between would have frozen wrongly.
"""
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.weg_statement import statement_block
from tests.bdd.test_weg_standing_statement import (
    book, draft_statement, finalize_statement, finalized_plan, one_owner_property, correction_of)
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_finalize_period_correction_draft.feature'))

REFUSAL = ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
           '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.')


def report_values(weg):
    return {'bank_balances': [{'bank_account_id': weg['bank'], 'label': 'WEG Giro', 'account_type': 'LAUFEND', 'balance': '0.00'}],
            'receivables': [], 'payables': []}


@given(parsers.parse('a WEG with one owner whose 2025 statement is finalized after {hausgeld:d} euros Hausgeld and {reserve:d} euros '
                     'reserve share against a Soll of {soll:d} euros'), target_fixture='weg')
def finalized_2025(world, seed_data, hausgeld, reserve, soll):
    weg = one_owner_property(world, seed_data)
    weg['plan_2025'] = finalized_plan(world, weg, 2025, costs=f'{soll}.00')
    book(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2025-02-01')
    book(world, weg, 'RUECKLAGENANTEIL', f'{reserve}.00', '2025-02-01')
    weg['run_2025'] = draft_statement(world, weg, 2025, weg['plan_2025'])
    finalize_statement(world, weg, weg['run_2025'])
    return weg


@given(parsers.parse('the plan of 2025 is corrected to a Soll of {soll:d} euros and a correction draft of the 2025 statement is open'))
def open_correction_draft(world, weg, soll):
    corrected = finalized_plan(world, weg, 2025, costs=f'{soll}.00', correction_of=weg['plan_2025'])
    weg['draft'] = correction_of(world, weg['run_2025'])
    response = world.act('PATCH', f"/api/weg-settlements/{weg['draft']}/economic-plan", json={
        'expected_plan_id': weg['plan_2025'], 'successor_id': corrected, 'confirmed': True, 'reason': 'Reviewed corrected plan'})
    assert response.status_code == 200, world.describe_response()


@given('an asset report for 2025')
def report_2025(world, weg):
    response = world.act('POST', '/api/weg-settlements/asset-reports', json={
        **weg['basis'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, world.describe_response()
    weg['report'] = response.json()['id']


@given(parsers.parse('the correction of the 2025 statement is finalized with a closing balance of {closing:d} euros'))
def finalize_correction(world, weg, closing):
    finalize_statement(world, weg, weg['draft'])
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert ledger['closing_balance'] == f'{closing}.00'


@given('the correction draft of the 2025 statement is deleted')
def delete_correction_draft(world, weg):
    response = world.act('DELETE', f"/api/weg-settlements/{weg['draft']}")
    assert response.status_code == 204, world.describe_response()


def call(world, weg, action):
    values = report_values(weg)
    world.run(attest_fixture(world.actor, 'settlement', weg['report'], values))
    world.act('POST', f"/api/weg-settlements/asset-reports/{weg['report']}/{action}", json=values)


@when('I calculate the 2025 asset report')
def calculate_report(world, weg):
    call(world, weg, 'compute')


@when('I finalize the 2025 asset report')
def finalize_report(world, weg):
    call(world, weg, 'finalize')


@then(parsers.parse('its reserve opens with {opening:d} euros and closes with {closing:d} euros'))
def reserve_figures(world, weg, opening, closing):
    assert world.response.status_code == 200, world.describe_response()
    ledger = world.act('GET', f"/api/weg-settlements/{weg['report']}/reserve-ledger").json()
    assert (ledger['opening_balance'], ledger['closing_balance']) == (f'{opening}.00', f'{closing}.00')


@then('the asset report is refused until the correction draft of the 2025 statement is finalized or deleted')
def report_refused(world, weg):
    assert world.response.status_code == 409, world.describe_response()
    weg['refusal'] = world.response.json()['detail']
    assert weg['refusal'] == {
        'code': 'weg_period_correction_draft', 'message': REFUSAL, 'period_start': '2025-01-01', 'period_end': '2025-12-31',
        'correction_draft_id': weg['draft']}


@then('the refusal leads to the correction draft of 2025')
def refusal_leads_to_the_draft(world, weg):
    draft = world.act('GET', f"/api/weg-settlements/{weg['refusal']['correction_draft_id']}")
    assert draft.status_code == 200, world.describe_response()
    assert (draft.json()['status'], draft.json()['period_start'], draft.json()['period_end']) == ('draft', '2025-01-01', '2025-12-31')


@then('it is finalized')
def finalized(world, weg):
    assert world.response.status_code == 200, world.describe_response()
    assert world.response.json()['status'] == 'finalized'


@then(parsers.parse('the 2025 statement still shows {paid:d} euros paid'))
def statement_still_paid(world, weg, paid):
    run = world.act('GET', f"/api/weg-settlements/{weg['run_2025']}").json()
    assert statement_block(run, weg['owner'])['paid'] == f'{paid}.00'
