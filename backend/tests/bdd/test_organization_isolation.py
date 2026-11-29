"""Binds features/organization_isolation.feature; the steps live in tests/bdd/steps/."""

from pathlib import Path

from pytest_bdd import given, when, then, scenarios

FEATURE = Path(__file__).resolve().parents[3] / "features" / "organization_isolation.feature"

scenarios(str(FEATURE))


@given("a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha", target_fixture="financial_details")
def financial_details(world, seed_data):
    from tests.bdd.test_weg_settlement import create_balance_world
    from tests.bdd.steps.browser_setup import create

    records = create_balance_world(world, seed_data)
    world.data['isolated_owner_schedule'] = {'owner': records['owners'][0], 'plan': records['plan'], 'bank': records['bank']}
    payment = create(world, "/api/payments", {"bank_account_id": records["bank"],
        "owner_profile_id": records["owners"][0], "direction": "IN", "amount": "600.00",
        "value_date": "2026-01-05", "payment_type": "HAUSGELD_VORSCHUSS"})
    return [
        (f"/api/payments/{payment['id']}", "/api/payments/", "Zahlung nicht gefunden."),
        (f"/api/economic-plans/{records['plan']}", "/api/economic-plans/", "Wirtschaftsplan nicht gefunden."),
        (f"/api/weg-settlements/{records['run']}", "/api/weg-settlements/", "WEG-Abrechnung nicht gefunden."),
        (f"/api/weg-settlements/{records['run']}/input-owners", "/api/weg-settlements/", "WEG-Abrechnung nicht gefunden."),
    ]


@when("Verwaltung Beta opens those financial details and their input-owner list", target_fixture="foreign_financial_responses")
def foreign_financial_responses(world, financial_details):
    foreign = world.administrator_of("Verwaltung Beta")
    original = world.administrator_of("Verwaltung Alpha")
    responses = []
    for path, prefix, message in financial_details:
        missing = prefix + "00000000-0000-0000-0000-000000000000"
        if path.endswith("/input-owners"):
            missing += "/input-owners"
        assert world.look(original, path).status_code == 200
        responses.append((world.look(foreign, path), world.look(foreign, missing), message))
    return responses


@then("the foreign financial records have the same German explanation as missing records")
def foreign_financial_explanations(foreign_financial_responses):
    for foreign, missing, message in foreign_financial_responses:
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json() == {"detail": message}


@when("Verwaltung Beta requests Alpha's owner ledger at a selected due-date cutoff", target_fixture='foreign_owner_schedule')
def foreign_owner_schedule(world, financial_details):
    data = world.data['isolated_owner_schedule']
    query = '?period_start=2026-07-01&period_end=2026-07-31&as_of=2026-07-02&economic_plan_id='
    path = f"/api/payments/mietkonto/owner/{data['owner']}" + query + data['plan']
    own = world.look(world.administrator_of('Verwaltung Alpha'), path)
    assert own.status_code == 200, own.text
    assert own.json()['open_items'][0]['due_date'] == '2026-07-01'
    foreign = world.administrator_of('Verwaltung Beta')
    missing = '/api/payments/mietkonto/owner/00000000-0000-0000-0000-000000000000' + query + '00000000-0000-0000-0000-000000000000'
    return world.look(foreign, path), world.look(foreign, missing)


@then('the foreign owner schedule looks missing and exposes no financial amounts')
def missing_owner_schedule(foreign_owner_schedule):
    foreign, missing = foreign_owner_schedule
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert set(foreign.json()) == {'detail'}


@when("Verwaltung Beta tries to read and book the monthly Hausgeld of Alpha's plan", target_fixture='foreign_hausgeld')
def foreign_hausgeld(world, financial_details):
    data = world.data['isolated_owner_schedule']
    alpha = world.administrator_of('Verwaltung Alpha')
    beta = world.administrator_of('Verwaltung Beta')
    unknown = '00000000-0000-0000-0000-000000000000'
    booking = {'bank_account_id': data['bank'], 'rows': [{'owner_profile_id': data['owner'], 'period_year': 2026,
        'period_month': 1, 'amount': '600.00', 'value_date': '2026-01-05'}]}
    own = world.look(alpha, f"/api/economic-plans/{data['plan']}/hausgeld-booking")
    assert own.status_code == 200, own.text
    answers = []
    for plan in (data['plan'], unknown):
        path = f'/api/economic-plans/{plan}/hausgeld-booking'
        answers.append((world.look(beta, path), world.send(beta, 'POST', path, json=booking)))
    return answers


@then("the plan looks missing for both requests and Alpha has no booked Hausgeld month")
def foreign_hausgeld_missing(world, foreign_hausgeld):
    (foreign_read, foreign_book), (missing_read, missing_book) = foreign_hausgeld
    for foreign, missing in ((foreign_read, missing_read), (foreign_book, missing_book)):
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json()
    data = world.data['isolated_owner_schedule']
    alpha = world.administrator_of('Verwaltung Alpha')
    payments = world.look(alpha, f"/api/payments?owner_profile_id={data['owner']}&payment_type=HAUSGELD_VORSCHUSS").json()
    assert [p for p in payments if p['period_month'] is not None] == []


@given("Verwaltung Alpha has finalized an annual WEG statement and its owners' meeting accepted it",
       target_fixture="resolved_statement")
def resolved_statement(world, seed_data):
    from tests.bdd.test_weg_settlement import create_balance_world, held_meeting, meeting_resolution
    from tests.financial_coverage_helpers import attest_fixture

    records = create_balance_world(world, seed_data)
    values = {'paid_advances': [{'owner_profile_id': owner, 'paid_total': '0.00'} for owner in records['owners']]}
    world.run(attest_fixture(world.actor, 'settlement', records['run'], values))
    answer = world.act('POST', f"/api/weg-settlements/{records['run']}/finalize", json=values)
    assert answer.status_code == 200, world.describe_response()
    meeting = held_meeting(world, records['property'], '2027-04-20')
    records['accepted'] = meeting_resolution(world, meeting, 'ANGENOMMEN', 'Die Jahresabrechnung 2026 wird beschlossen.')
    return records


@when("Verwaltung Beta tries to link that resolution to the statement", target_fixture="foreign_resolution_links")
def foreign_resolution_links(world, resolved_statement):
    beta = world.administrator_of("Verwaltung Beta")
    body = {'resolution_id': resolved_statement['accepted']}
    return [world.send(beta, 'PUT', f"/api/weg-settlements/{run}/resolution", json=body)
            for run in (resolved_statement['run'], '00000000-0000-0000-0000-000000000000')]


@then("the statement looks missing to Verwaltung Beta and still has no resolution")
def foreign_resolution_link_refused(world, resolved_statement, foreign_resolution_links):
    foreign, missing = foreign_resolution_links
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {'detail': 'WEG-Abrechnung nicht gefunden.'}
    statement = world.look(world.administrator_of('Verwaltung Alpha'), f"/api/weg-settlements/{resolved_statement['run']}")
    assert statement.status_code == 200 and statement.json()['resolution_id'] is None


@when("Verwaltung Alpha saves its own dunning settings")
def alpha_dunning_settings(world, reset_dunning_settings):
    world.data["alpha_dunning_settings"] = {
        "fee_level_1": "0.00", "fee_level_2": "3.00", "fee_level_3": "4.00",
        "default_interest_enabled": True,
    }
    answer = world.act("PUT", "/api/dunning/settings", json=world.data["alpha_dunning_settings"])
    assert answer.status_code == 200, world.describe_response()


@when("Verwaltung Beta saves different dunning settings")
def beta_dunning_settings(world):
    beta = world.administrator_of("Verwaltung Beta")
    previous = world.look(beta, "/api/dunning/settings").json()
    body = {key: value for key, value in previous.items() if key != "base_rate_covered_until"}
    settings = {**body, "fee_level_2": "6.50", "default_interest_enabled": False}
    try:
        answer = world.send(beta, "PUT", "/api/dunning/settings", json=settings)
        assert answer.status_code == 200, world.describe_response()
        retained = world.look(beta, "/api/dunning/settings").json()
        assert {key: value for key, value in retained.items() if key != "base_rate_covered_until"} == settings
        alpha = world.act("GET", "/api/dunning/settings").json()
        assert {key: value for key, value in alpha.items() if key != "base_rate_covered_until"} == world.data["alpha_dunning_settings"]
    finally:
        answer = world.send(beta, "PUT", "/api/dunning/settings", json=body)
        assert answer.status_code == 200, world.describe_response()


@then("each administrator reads only their own dunning settings")
def alpha_settings_retained(world):
    retained = world.act("GET", "/api/dunning/settings").json()
    assert {key: value for key, value in retained.items() if key != "base_rate_covered_until"} == world.data["alpha_dunning_settings"]
