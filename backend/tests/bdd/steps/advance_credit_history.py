from decimal import Decimal

from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.settlement_period import finalize_derived_statement
from tests.settlement_period_support import booked, create, period_property, statement


@given("a calendar-year tenancy with twelve booked advances of 100 euros")
def twelve_advances(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    data["advances"] = {month: world.run(booked(world.actor, data, 2025, month)) for month in range(1, 13)}
    world.data["advance_credit_history"] = data


def finalize_second_half(world):
    data = world.data["advance_credit_history"]
    world.data["second_half"] = finalize_derived_statement(world, data, "2025-07-01", "2025-12-31")


@given("the statement for July through December is finalized")
def finalized_second_half(world):
    finalize_second_half(world)


@given("the statement for July through December was finalized before breakdowns were recorded")
def finalized_second_half_without_breakdown(world, monkeypatch):
    from app.services.settlement_service import SettlementService

    build = SettlementService._snapshot_with_meter_sources

    def as_older_releases_froze_it(service, inp, result):
        payload = build(service, inp, result)
        payload["inputs"].pop("advance_payment_credits", None)
        return payload

    # The statement itself is the product's: only what it froze is the way the releases before breakdowns froze it.
    with monkeypatch.context() as older_release:
        older_release.setattr(SettlementService, "_snapshot_with_meter_sources", as_older_releases_froze_it)
        finalize_second_half(world)


@when("the manager reverses the advance of July")
def reverse_july(world):
    july = world.data["advance_credit_history"]["advances"][7]
    answer = world.act("POST", f"/api/payments/{july['id']}/reverse")
    assert answer.status_code in (200, 201), world.describe_response()


@when("the manager derives the advances of the statement for January through June")
def derive_first_half(world):
    data = world.data["advance_credit_history"]
    run = world.run(create(world.actor, "/api/settlements", statement(data, "2025-01-01", "2025-06-30")))
    world.act("PATCH", f"/api/settlements/{run['id']}/advance-payments-derived", params={"period_year": 2025})


@then("the statement for January through June credits 500 euros")
def first_half_credit(world):
    assert world.response.status_code == 200, world.describe_response()
    world.data["first_half_credit"] = Decimal(world.response.json()["advance_payments_total"])
    assert world.data["first_half_credit"] == Decimal("500.00")


@then("the two statements together credit 1100 euros")
def both_credit(world):
    second_half = Decimal(world.data["second_half"]["advance_payments_total"])
    assert second_half == Decimal("600.00")
    # 12 x 100 euros were paid and July's was reversed.
    assert second_half + world.data["first_half_credit"] == Decimal("1100.00")


@then("the derivation is refused and names the statement from 01.07.2025 to 31.12.2025")
def refused_naming_statement(world):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()["detail"]
    assert detail["code"] == "advance_credit_history_missing"
    assert "Abrechnung vom 01.07.2025 bis 31.12.2025" in detail["message"]


@then("the finalized statement for July through December still credits 600 euros")
def finalized_statement_unchanged(world):
    second_half = world.data["second_half"]
    shown = world.act("GET", f"/api/settlements/{second_half['id']}")
    assert shown.status_code == 200, world.describe_response()
    assert shown.json() == second_half
    assert Decimal(shown.json()["advance_payments_total"]) == Decimal("600.00")


@given("a calendar-year lease ending on 31 December 2025")
def credit_edit_lease(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    response = world.act("PATCH", f"/api/leases/{data['lease']['id']}", json={"valid_to": "2025-12-31"})
    assert response.status_code == 200, world.describe_response()
    world.data["advance_credit_history"] = data


@given(parsers.parse("the annual statement was finalized with an October advance of {frozen:d} euros"))
def finalize_october_credit(world, frozen):
    data = world.data["advance_credit_history"]
    if frozen:
        data["october"] = world.run(booked(world.actor, data, 2025, 10))
    data["before_edit"] = finalize_derived_statement(world, data, "2025-01-01", "2025-12-31")
    assert Decimal(data["before_edit"]["advance_payments_total"]) == frozen


@when(parsers.parse("the manager {booking_change} the October advance"))
def change_october_credit(world, booking_change):
    data = world.data["advance_credit_history"]
    if booking_change == "reverses":
        answer = world.act("POST", f"/api/payments/{data['october']['id']}/reverse")
        assert answer.status_code == 201, world.describe_response()
    else:
        assert booking_change == "books"
        world.run(booked(world.actor, data, 2025, 10))


@when("the manager tries to shorten that lease to 30 September 2025")
def shorten_credit_lease(world):
    lease = world.data["advance_credit_history"]["lease"]
    world.act("PATCH", f"/api/leases/{lease['id']}", json={"valid_to": "2025-09-30"})


@then(parsers.parse("the lease end change is {outcome}"))
def confirm_credit_lease_end(world, outcome):
    data = world.data["advance_credit_history"]
    if outcome == "refused":
        assert world.response.status_code == 409, world.describe_response()
        assert world.response.json()["detail"] == {
            "code": "lease_end_conflicts_finalized_statement",
            "message": "Das Mietende würde Vorauszahlungen der finalisierten Abrechnung vom 01.01.2025 bis 31.12.2025 ändern.",
        }
        stored_end = "2025-12-31"
    else:
        assert outcome == "accepted"
        assert world.response.status_code == 200, world.describe_response()
        stored_end = "2025-09-30"
    leases = world.act("GET", "/api/leases", params={"unit_id": data["unit"]["id"]})
    assert leases.status_code == 200, world.describe_response()
    lease, = leases.json()
    assert lease["valid_to"] == stored_end
    statement = world.act("GET", f"/api/settlements/{data['before_edit']['id']}")
    assert statement.json() == data["before_edit"]
