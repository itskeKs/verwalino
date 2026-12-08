"""Bind the finalization scenarios of issue #1117 through the HTTP API.

One owner holds the whole WEG, so a plan total is her Soll and the figures are the ones of the issue's user check, computed by
hand with the split-payer rule `R_c = min(max(R, 0), max(Soll - H, 0))` (the reserve takes `R_c + share(H) - planned reserve` out):
2025 with a Hausgeld of 11.000,00 € and a Rücklagenanteil of 1.000,00 € against a Soll of 12.000,00 € takes 1.000,00 € out and closes
at 0,00 €; corrected to a Soll of 11.500,00 € it takes 500,00 € out and closes at 500,00 €. 2026 has a Soll of 12.000,00 € and a
Hausgeld of 12.000,00 € and no reserve part, so it opens and closes with what 2025 closed with.

The take-back scenarios (#1143) add a confirmed Kostenbeleg K of 1.000,00 € without a payment and an accepted Beschluss. The
funding of K is what its withdrawals add and its adjustments take away: an Entnahmekorrektur of 100,00 € leaves a reserve closing of
-100,00 €, a Sonstige Korrektur of -50,00 € a further -50,00 €, one of 30,00 € gives 30,00 € back: -120,00 € in all. Taking the
Entnahmekorrektur back first would leave the receipt with -30,00 € withdrawals, so the positive correction goes first.
"""
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.test_weg_standing_statement import (
    book, coverage, draft_statement, finalize_statement, finalized_plan, one_owner_property, correction_of)
from tests.financial_coverage_helpers import attest_fixture, reserve_evidence
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.test_reserve_ledger import CORRECTION_LEDGER_REFUSAL

pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_finalize_prior_correction_draft.feature'))

STATEMENT_REFUSAL = ('Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
                     '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.')
REPORT_REFUSAL = ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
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


@given(parsers.parse('a statement for 2026 on a Soll of {soll:d} euros with {hausgeld:d} euros Hausgeld booked'))
def statement_2026(world, weg, soll, hausgeld):
    weg['plan_2026'] = finalized_plan(world, weg, 2026, costs=f'{soll}.00')
    book(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2026-02-01')
    weg['run_2026'] = draft_statement(world, weg, 2026, weg['plan_2026'])


@given('an asset report for 2026')
def report_2026(world, weg):
    response = world.act('POST', '/api/weg-settlements/asset-reports', json={
        **weg['basis'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert response.status_code == 201, world.describe_response()
    weg['report_2026'] = response.json()['id']


@given(parsers.parse('the correction of the 2025 statement is finalized with a closing balance of {closing:d} euros'))
def finalize_correction(world, weg, closing):
    finalize_statement(world, weg, weg['draft'])
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert ledger['closing_balance'] == f'{closing}.00'


def call(world, weg, run, action, values, path='weg-settlements'):
    weg['subject'] = run
    world.run(attest_fixture(world.actor, 'settlement', run, values))
    world.act('POST', f'/api/{path}/{run}/{action}', json=values)


def statement_values(weg):
    """The data basis; a Kostenbeleg without a payment (#1143) is declared „im Jahr nicht gezahlt“, so that no statement charges it."""
    if 'evidence' not in weg:
        return coverage(weg)
    return {**coverage(weg), 'cost_payments': [{'cost_entry_id': weg['evidence']['cost_entry_id']}]}


@when('I calculate the 2026 statement')
def calculate_2026(world, weg):
    call(world, weg, weg['run_2026'], 'compute', statement_values(weg))


@when('I finalize the 2026 statement')
def finalize_2026(world, weg):
    call(world, weg, weg['run_2026'], 'finalize', statement_values(weg))


@when('I calculate the 2026 asset report')
def calculate_report(world, weg):
    call(world, weg, weg['report_2026'], 'compute', report_values(weg), 'weg-settlements/asset-reports')


@when('I finalize the 2026 asset report')
def finalize_report(world, weg):
    call(world, weg, weg['report_2026'], 'finalize', report_values(weg), 'weg-settlements/asset-reports')


@then(parsers.parse('its reserve opens with {opening:d} euros and closes with {closing:d} euros'))
def reserve_figures(world, weg, opening, closing):
    assert world.response.status_code == 200, world.describe_response()
    ledger = world.act('GET', f"/api/weg-settlements/{weg['subject']}/reserve-ledger").json()
    assert (ledger['opening_balance'], ledger['closing_balance']) == (f'{opening}.00', f'{closing}.00')


def assert_refused(world, weg, message):
    assert world.response.status_code == 409, world.describe_response()
    weg['refusal'] = world.response.json()['detail']
    assert weg['refusal'] == {
        'code': 'weg_previous_year_correction_draft', 'message': message, 'previous_period_start': '2025-01-01',
        'previous_period_end': '2025-12-31', 'correction_draft_id': weg['draft']}


@then('it is refused until the correction draft of the 2025 statement is finalized or deleted')
def statement_refused(world, weg):
    assert_refused(world, weg, STATEMENT_REFUSAL)


@then('the asset report is refused until the correction draft of the 2025 statement is finalized or deleted')
def report_refused(world, weg):
    assert_refused(world, weg, REPORT_REFUSAL)


@then('the refusal leads to the correction draft of 2025')
def refusal_leads_to_the_draft(world, weg):
    draft = world.act('GET', f"/api/weg-settlements/{weg['refusal']['correction_draft_id']}")
    assert draft.status_code == 200, world.describe_response()
    assert (draft.json()['status'], draft.json()['period_start'], draft.json()['period_end']) == ('draft', '2025-01-01', '2025-12-31')


@then('it is finalized')
def finalized(world, weg):
    assert world.response.status_code == 200, world.describe_response()
    assert world.response.json()['status'] == 'finalized'


TAKE_BACK_REFUSAL = ('Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs (30,00 €) übersteigen die verbleibenden '
                     'Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.')


@given(parsers.parse('a correction draft of the 2025 statement is open without a corrected plan'))
def open_plain_correction_draft(world, weg):
    weg['draft'] = correction_of(world, weg['run_2025'])


@given(parsers.parse('a confirmed Kostenbeleg of {gross:d} euros without a payment and an accepted Beschluss'))
def kostenbeleg_and_beschluss(world, weg, gross):
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'INSTANDSETZUNG')
    cost = create(world, '/api/cost-entries', {**weg['basis'], 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': 'Dachrinne', 'invoice_date': '2025-02-01',
        'service_period_from': '2025-01-01', 'service_period_to': '2025-12-31', 'gross_amount': f'{gross}.00',
        'owner_distribution_key': 'MEA', 'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200, world.describe_response()
    evidence = world.run(reserve_evidence(world.actor, {'property': weg['basis']['property_id'], 'ce_garten': cost['id']}))
    weg['evidence'] = {'cost_entry_id': cost['id'], 'register_entry_id': evidence['reserve_register_entry_id']}
    weg['entries'] = {}


def record(world, weg, component, amount):
    response = world.act('POST', f"/api/weg-settlements/{weg['draft']}/reserve-ledger/overrides", json={
        'component': component, 'amount': f'{amount}.00', 'reason': 'Beleg geprüft', **weg['evidence']})
    assert response.status_code == 201, world.describe_response()
    weg['entries'][(component, amount)] = response.json()['id']


def take_back(world, weg, component, amount):
    weg['subject'] = weg['draft']
    entry = weg['entries'][(component, amount)]
    world.act('POST', f"/api/weg-settlements/{weg['draft']}/reserve-ledger/overrides/{entry}/delete", json={'reason': 'Versehentlich erfasst'})


@when(parsers.parse('the manager records an Entnahmekorrektur of {withdrawal:d} euros, a Sonstige Korrektur of {negative:d} euros '
                    'and a Sonstige Korrektur of {positive:d} euros on the draft'))
def record_three(world, weg, withdrawal, negative, positive):
    record(world, weg, 'WITHDRAWAL', withdrawal)
    record(world, weg, 'ADJUSTMENT', negative)
    record(world, weg, 'ADJUSTMENT', positive)


@when(parsers.parse('the manager records an Entnahmekorrektur of {withdrawal:d} euros on the draft'))
def record_withdrawal(world, weg, withdrawal):
    record(world, weg, 'WITHDRAWAL', withdrawal)


@when(parsers.parse('the manager takes back the Sonstige Korrektur of {amount:d} euros'))
def take_back_adjustment(world, weg, amount):
    take_back(world, weg, 'ADJUSTMENT', amount)


@when('the manager takes back the Entnahmekorrektur')
def take_back_withdrawal(world, weg):
    (_, amount), = [key for key in weg['entries'] if key[0] == 'WITHDRAWAL']
    take_back(world, weg, 'WITHDRAWAL', amount)


@when(parsers.parse('the manager takes back the Sonstige Korrektur of {amount:d} euros and then the Entnahmekorrektur'))
def take_back_adjustment_then_withdrawal(world, weg, amount):
    take_back_adjustment(world, weg, amount)
    assert world.response.status_code == 201, world.describe_response()
    take_back_withdrawal(world, weg)


@then(parsers.parse('the reserve of the draft closes with {closing:d} euros'))
@then(parsers.parse('the reserve of the draft still closes with {closing:d} euros'))
def draft_closing(world, weg, closing):
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert ledger['closing_balance'] == f'{closing}.00', ledger


@then('the take-back is refused because the positive corrections of the receipt of 30,00 € exceed the remaining withdrawals')
def take_back_refused(world):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()['detail'] == {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'message': TAKE_BACK_REFUSAL}


@then('the reserve of the draft closes with 0 euros and shows no Entnahmen and no Sonstige Korrekturen')
def draft_nets_to_zero(world, weg):
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert (ledger['closing_balance'], ledger['withdrawals_total'], ledger['overrides_total']) == ('0.00', '0.00', '0.00')


@then('the draft keeps its six entries and cannot be deleted, and the refusal says how to go on')
def draft_keeps_entries(world, weg):
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert len([row for row in ledger['entries'] if row['kind'] == 'OVERRIDE']) == 6
    refused = world.act('DELETE', f"/api/weg-settlements/{weg['draft']}")
    assert refused.status_code == 409, world.describe_response()
    assert refused.json()['detail'] == CORRECTION_LEDGER_REFUSAL


@when('the manager finalizes the correction draft')
def finalize_draft(world, weg):
    values = statement_values(weg)
    world.run(attest_fixture(world.actor, 'settlement', weg['draft'], values))
    world.act('POST', f"/api/weg-settlements/{weg['draft']}/finalize", json=values)


def paid_of(world, weg, run):
    shown = world.act('GET', f'/api/weg-settlements/{run}').json()
    return Decimal(str(next(row['paid'] for row in shown['owner_results'] if row['owner_profile_id'] == weg['owner'])))


@then(parsers.parse('the correction shows paid {paid:d} euros and a reserve closing balance of {closing:d} euros'))
def correction_figures(world, weg, paid, closing):
    assert world.response.status_code == 200, world.describe_response()
    assert paid_of(world, weg, weg['draft']) == Decimal(paid)
    ledger = world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()
    assert (ledger['closing_balance'], ledger['frozen']) == (f'{closing}.00', True)


@then('the statement it corrects shows the same figures')
def statement_it_corrects(world, weg):
    assert paid_of(world, weg, weg['run_2025']) == paid_of(world, weg, weg['draft'])
    ledger = world.act('GET', f"/api/weg-settlements/{weg['run_2025']}/reserve-ledger").json()
    assert ledger['closing_balance'] == world.act('GET', f"/api/weg-settlements/{weg['draft']}/reserve-ledger").json()['closing_balance']
