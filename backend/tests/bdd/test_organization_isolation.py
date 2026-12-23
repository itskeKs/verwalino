"""Binds features/organization_isolation.feature; the steps live in tests/bdd/steps/."""

from pathlib import Path

from pytest_bdd import given, when, then, scenarios

from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

FEATURE = Path(__file__).resolve().parents[3] / "features" / "organization_isolation.feature"

scenarios(str(FEATURE))


@given("a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha", target_fixture="financial_details")
def financial_details(world, seed_data):
    from tests.bdd.test_weg_settlement import create_balance_world
    from tests.bdd.steps.browser_setup import create

    records = create_balance_world(world, seed_data)
    world.data['isolated_owner_schedule'] = {'owner': records['owners'][0], 'unit': records['units'][0], 'plan': records['plan'], 'bank': records['bank']}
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


@when("Verwaltung Beta requests Alpha's unit ledger at a selected due-date cutoff", target_fixture='foreign_owner_schedule')
def foreign_owner_schedule(world, financial_details):
    data = world.data['isolated_owner_schedule']
    query = '?period_start=2026-07-01&period_end=2026-07-31&as_of=2026-07-02&economic_plan_id='
    path = f"/api/payments/mietkonto/unit/{data['unit']}" + query + data['plan']
    own = world.look(world.administrator_of('Verwaltung Alpha'), path)
    assert own.status_code == 200, own.text
    assert own.json()['open_items'][0]['due_date'] == '2026-07-01'
    foreign = world.administrator_of('Verwaltung Beta')
    missing = '/api/payments/mietkonto/unit/00000000-0000-0000-0000-000000000000' + query + '00000000-0000-0000-0000-000000000000'
    return world.look(foreign, path), world.look(foreign, missing)


@then('the foreign unit schedule looks missing and exposes no financial amounts')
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
    booking = {'bank_account_id': data['bank'], 'rows': [{'unit_id': data['unit'], 'owner_profile_id': data['owner'],
        'period_year': 2026, 'period_month': 1, 'amount': '600.00', 'value_date': '2026-01-05'}]}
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


@given("Verwaltung Beta has a unit and an owner of its own")
def beta_unit_and_owner(world, financial_details):
    from tests.bdd.steps.records import create_person, create_property, create_unit

    beta = world.administrator_of("Verwaltung Beta")
    home = create_property(world, "Verwaltung Beta", "Beta WEG")
    unit = create_unit(world, "Verwaltung Beta", "1", property_id=home.id)
    person = create_person(world, "Verwaltung Beta", "Beta Eigentümer")
    owner = world.send(beta, "POST", "/api/owner-profiles", json={"person_id": person.id})
    assert owner.status_code == 201, owner.text
    world.data["isolated_beta"] = {"unit": unit.id, "owner": owner.json()["id"]}


@when("Verwaltung Alpha tries to book the Hausgeld of its own plan naming Beta's unit and then Beta's owner as the payer",
      target_fixture="foreign_booking_answers")
def alpha_names_beta_records(world, financial_details):
    data, beta = world.data["isolated_owner_schedule"], world.data["isolated_beta"]
    alpha = world.administrator_of("Verwaltung Alpha")
    unknown = "00000000-0000-0000-0000-000000000000"
    path = f"/api/economic-plans/{data['plan']}/hausgeld-booking"

    def booking(unit, payer):
        return {"bank_account_id": data["bank"], "rows": [{"unit_id": unit, "owner_profile_id": payer, "period_year": 2026,
            "period_month": 1, "amount": "600.00", "value_date": "2026-01-05"}]}

    answers = []
    for foreign, missing in ((booking(beta["unit"], data["owner"]), booking(unknown, data["owner"])),
                             (booking(data["unit"], beta["owner"]), booking(data["unit"], unknown))):
        answers.append((world.send(alpha, "POST", path, json=foreign), world.send(alpha, "POST", path, json=missing)))
    return answers


@then("both bookings are answered like a booking that names a record that does not exist")
def foreign_booking_looks_missing(foreign_booking_answers):
    for foreign, missing in foreign_booking_answers:
        assert foreign.status_code == missing.status_code == 404, (foreign.text, missing.text)
        assert foreign.json() == missing.json()


@then("Alpha has no booked Hausgeld month")
def alpha_has_no_booked_month(world, foreign_booking_answers):
    data = world.data["isolated_owner_schedule"]
    alpha = world.administrator_of("Verwaltung Alpha")
    payments = world.look(alpha, f"/api/payments?owner_profile_id={data['owner']}&payment_type=HAUSGELD_VORSCHUSS").json()
    assert [p for p in payments if p["period_month"] is not None] == []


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


@given("Verwaltung Alpha holds a reminder fee for its WEG property", target_fixture="alpha_weg_fee")
def alpha_weg_fee(world):
    prop = world.act("POST", "/api/properties", json={"name": "Alpha WEG der Gebühren", "management_type": "WEG"})
    assert prop.status_code == 201, world.describe_response()
    path = f"/api/properties/{prop.json()['id']}/dunning-fees"
    held = {"level": 2, "amount": "5.00", "resolved_on": "2026-03-12"}
    answer = world.act("PUT", path, json={"fees": [held]})
    assert answer.status_code == 200, world.describe_response()
    return path, held


@when("Verwaltung Beta tries to read and change the reminder fees of that property", target_fixture="beta_fee_answers")
def beta_fee_answers(world, alpha_weg_fee):
    from uuid import uuid4

    path, _ = alpha_weg_fee
    beta = world.administrator_of("Verwaltung Beta")
    change = {"fees": [{"level": 2, "amount": "9.00", "resolved_on": "2026-04-01"}]}
    foreign = (world.send(beta, "GET", path), world.send(beta, "PUT", path, json=change))
    unknown_path = f"/api/properties/{uuid4()}/dunning-fees"
    unknown = (world.send(beta, "GET", unknown_path), world.send(beta, "PUT", unknown_path, json=change))
    return foreign, unknown


@then("the property is reported as missing like an unknown property and Alpha keeps its fee")
def beta_fee_refused(world, alpha_weg_fee, beta_fee_answers):
    path, held = alpha_weg_fee
    foreign, unknown = beta_fee_answers
    assert [answer.status_code for answer in foreign] == [404, 404]
    assert [answer.json() for answer in foreign] == [answer.json() for answer in unknown]
    assert world.act("GET", path).json() == [held]


@given("Verwaltung Alpha has a unit of a WEG property", target_fixture="alpha_weg_unit")
def alpha_weg_unit(world):
    prop = world.act("POST", "/api/properties", json={"name": "Alpha WEG der Mahnung", "management_type": "WEG"})
    assert prop.status_code == 201, world.describe_response()
    unit = world.act("POST", "/api/units", json={"property_id": prop.json()["id"], "number": "A1", "usage_type": "WOHNUNG"})
    assert unit.status_code == 201, world.describe_response()
    return unit.json()["id"]


@when("Verwaltung Beta tries to make an owner notice for that unit", target_fixture="beta_notice_answers")
def beta_notice_answers(world, alpha_weg_unit):
    from uuid import uuid4

    beta = world.administrator_of("Verwaltung Beta")
    body = {"period_start": "2026-01-01", "period_end": "2026-03-31", "reference_date": "2026-04-15"}
    return (world.send(beta, "POST", "/api/dunning/owner", json={**body, "unit_id": alpha_weg_unit}),
            world.send(beta, "POST", "/api/dunning/owner", json={**body, "unit_id": str(uuid4())}))


@then("the unit is reported as missing like an unknown unit and Alpha has no notice for it")
def beta_notice_refused(world, alpha_weg_unit, beta_notice_answers):
    foreign, unknown = beta_notice_answers
    assert (foreign.status_code, unknown.status_code) == (404, 404), (foreign.text, unknown.text)
    assert foreign.json() == unknown.json()
    assert [row for row in world.act("GET", "/api/dunning").json() if row["unit_id"] == alpha_weg_unit] == []


@given("an owner of a unit and a pending Hausgeld bank line belong to Verwaltung Alpha", target_fixture="unit_payment_records")
def alpha_unit_payment_records(world):
    from tests.bdd.steps.records import create_unit

    organization = "Verwaltung Alpha"
    client = world.administrator_of(organization)
    home, person = world.records[(organization, "property")], world.records[(organization, "person")]
    account = world.records[(organization, "bank account")]
    unit = create_unit(world, organization, "Zahlungseinheit", property_id=home.id)
    owner = world.send(client, "POST", "/api/owner-profiles", json={"person_id": person.id})
    assert owner.status_code == 201, world.describe_response()
    owner = owner.json()["id"]
    ownership = world.send(client, "POST", "/api/ownership", json={
        "unit_id": unit.id, "owner_profile_id": owner, "valid_from": "2026-01-01"})
    assert ownership.status_code == 201, world.describe_response()
    content = ("Buchungstag;Wertstellung;Betrag;Name;Verwendungszweck\n"
               "02.03.2026;02.03.2026;60,00;Zahlungseinheit;Hausgeld März Isolation\n").encode()
    imported = world.send(client, "POST", f"/api/bank-accounts/{account.id}/imports", params={"dry_run": "false"},
                          files={"file": ("isolation.csv", content, "text/csv")})
    assert imported.status_code == 200, world.describe_response()
    rows = world.look(client, f"/api/bank-accounts/{account.id}/transactions").json()["items"]
    line = next(row["id"] for row in rows if row["purpose"] == "Hausgeld März Isolation")
    payment = {"bank_account_id": account.id, "direction": "IN", "amount": "60.00", "value_date": "2026-03-02",
               "payment_type": "HAUSGELD_VORSCHUSS", "period_year": 2026, "period_month": 3, "owner_profile_id": owner}
    draft = world.send(client, "POST", "/api/payments", json={**payment, "unit_id": unit.id})
    assert draft.status_code == 201 and draft.json()["unit_id"] == unit.id, world.describe_response()
    return {"payment": payment, "owner": owner, "unit": unit.id, "line": line, "draft": draft.json()["id"],
            "account": account.id}


@when("Verwaltung Alpha names the foreign unit and an unknown unit on a new payment, on a draft payment and on the bank line",
      target_fixture="unit_payment_answers")
def unit_payment_answers(world, unit_payment_records):
    from uuid import uuid4

    records = unit_payment_records
    foreign = world.records[("Verwaltung Beta", "unit")].id
    answers = []
    for unit in (foreign, str(uuid4())):
        created = world.act("POST", "/api/payments", json={**records["payment"], "unit_id": unit})
        edited = world.act("PATCH", f"/api/payments/{records['draft']}", json={"unit_id": unit})
        assigned = world.act("POST", f"/api/bank-transactions/{records['line']}/assign", json={"lines": [{
            "payment_type": "HAUSGELD_VORSCHUSS", "amount": "60.00", "period_year": 2026, "period_month": 3,
            "owner_profile_id": records["owner"], "unit_id": unit}]})
        answers.append((created, edited, assigned))
    return answers


@then("all three routes report the units as equally missing")
def unit_payment_units_look_missing(unit_payment_answers):
    foreign, unknown = unit_payment_answers
    for named_foreign, named_unknown in zip(foreign, unknown):
        assert named_foreign.status_code == named_unknown.status_code == 404, (named_foreign.text, named_unknown.text)
        assert named_foreign.json() == named_unknown.json()


@then("the bank line remains pending and the draft payment keeps its own unit")
def unit_payment_records_unchanged(world, unit_payment_records):
    records = unit_payment_records
    client = world.administrator_of("Verwaltung Alpha")
    line = next(row for row in world.look(client, f"/api/bank-accounts/{records['account']}/transactions").json()["items"]
                if row["id"] == records["line"])
    assert line["status"] == "NEU"
    payments = world.look(client, f"/api/payments?bank_account_id={records['account']}").json()
    assert [(row["id"], row["unit_id"]) for row in payments] == [(records["draft"], records["unit"])]


@given("two tenant correction drafts belong to Verwaltung Alpha", target_fixture="correction_group")
def alpha_correction_group(world, period_data_cleanup):
    from tests.test_settlement_direct_amounts_across_statements import group_case, group_runs

    _, members = world.run(group_case(world.actor))
    return members, world.run(group_runs(world.actor, members))


@when("Verwaltung Beta tries to preview and finalize the group of corrections", target_fixture="foreign_groups")
def foreign_groups(world, correction_group):
    import uuid

    beta = world.administrator_of("Verwaltung Beta")
    members, _ = correction_group
    missing = [{"run_id": str(uuid.uuid4())} for _ in members]
    return [
        (world.send(beta, "POST", f"/api/settlements/correction-group/{action}", json={"members": members, **extra}),
         world.send(beta, "POST", f"/api/settlements/correction-group/{action}", json={"members": missing, **extra}))
        for action, extra in (("preview", {}), ("finalize", {"preview_digest": "0" * 64}))
    ]


@then("the corrections look missing and both Alpha drafts are unchanged")
def foreign_groups_unchanged(world, correction_group, foreign_groups):
    from tests.test_settlement_direct_amounts_across_statements import group_runs

    for foreign, missing in foreign_groups:
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json()
    members, drafts = correction_group
    assert world.run(group_runs(world.administrator_of("Verwaltung Alpha"), members)) == drafts
