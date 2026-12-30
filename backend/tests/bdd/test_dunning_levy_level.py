"""Bind features/dunning_levy_level.feature to the shared special levy steps."""
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import bank_account, create
from tests.bdd.steps.special_levy import levy_payload
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_levy_level.feature"))


@given("two roof repair levies of 5000 euros fall due on 5 June and on 25 June 2026")
def two_levies_in_june(world, period_data_cleanup):
    # An organization with special levies answers no unscoped statement read, so the records of
    # this scenario are released at its end for the features that run after it.
    for due_date in ("2026-06-05", "2026-06-25"):
        create(world, "/api/special-levies", {
            **levy_payload(world), "amount": "5000.00", "due_date": due_date,
            "resolution_id": world.data["levy_resolution"]["id"]})


def create_notice(world, reference_date, unit=0, period=("2026-06-01", "2026-06-30")):
    response = world.act("POST", "/api/dunning/owner", json={
        "unit_id": world.data["levy_units"][unit]["id"], "period_start": period[0],
        "period_end": period[1], "reference_date": reference_date,
        "accounting_scope_id": world.data["scope"]["id"]})
    assert response.status_code == 201, world.describe_response()
    return response.json()


@given("a roof repair levy of 1000 euros falls due on 1 June 2026")
def levy_of_one_thousand(world, period_data_cleanup):
    # Unit 1 holds 600 and unit 2 holds 400 of the 1000 MEA: the levy is 600.00 for unit 1 and 400.00 for unit 2.
    create(world, "/api/special-levies", {
        **levy_payload(world), "amount": "1000.00", "due_date": "2026-06-01",
        "resolution_id": world.data["levy_resolution"]["id"]})


@when("the manager creates a notice for unit 2 for the levy due on 1 June 2026 as of 15 June 2026")
def create_notice_of_unit_two(world):
    world.data["notice"] = create_notice(world, "2026-06-15", unit=1, period=("2026-06-01", "2026-06-01"))


@given("Anna's unit was reminded about the first levy on 10 June and again on 12 June 2026")
def reminded_twice(world):
    second = (2, "2.50", "3002.50") if world.data.get("fees_held") else (2, "0.00", "3000.00")
    for reference_date, expected in (("2026-06-10", (1, "0.00", "3000.00")), ("2026-06-12", second)):
        notice = create_notice(world, reference_date, period=("2026-06-01", "2026-06-05"))
        assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == expected, notice
        issued = world.act("POST", f"/api/dunning/{notice['id']}/issue")
        assert issued.status_code == 200, world.describe_response()


@when("Anna paid her 3000 euro share of the first levy on 20 June 2026")
@given("Anna paid her 3000 euro share of the first levy on 20 June 2026")
def paid_first_levy(world):
    account = bank_account(world)
    payment = create(world, "/api/payments", {
        "bank_account_id": account["id"], "direction": "IN", "amount": "3000.00", "value_date": "2026-06-20",
        "payment_type": "SONDERZAHLUNG", "owner_profile_id": world.data["levy_owners"][0]["id"],
        "period_year": 2026, "period_month": 6})
    booked = world.act("POST", f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, world.describe_response()


@when(parsers.parse("the manager creates a notice for Anna's unit for its June levy arrears as of {day:d} June 2026"))
def create_june_notice(world, day):
    world.data["notice"] = create_notice(world, f"2026-06-{day:02d}")


@then(parsers.parse("the notice is a level {level:d} {kind} with {fee} fee and {total} total"))
def notice_level_fee_total(world, level, kind, fee, total):
    notice = world.data["notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (level, fee, total), notice


@then("the notice is for unit 2 and lists the levy as one item of 400.00 euros due on 1 June 2026")
def one_item_for_the_unit(world):
    notice = world.data["notice"]
    assert notice["unit_id"] == world.data["levy_units"][1]["id"] and notice["owner_profile_id"] is None, notice
    assert [(item["open_amount"], item["due_date"]) for item in notice["included_items"]] == [("400.00", "2026-06-01")], notice
    assert notice["principal_amount"] == "400.00", notice


@then(parsers.parse('the notice is addressed to "{names}"'))
def addressed_to(world, names):
    assert world.data["notice"]["addressee"] == names, world.data["notice"]


@given("the owners resolved a fee of 2.50 euros for levels 2 and 3")
def resolved_fees(world):
    response = world.act("PUT", f"/api/properties/{world.data['property']['id']}/dunning-fees", json={
        "fees": [{"level": level, "amount": "2.50", "resolved_on": "2026-03-12"} for level in (2, 3)]})
    assert response.status_code == 200, world.describe_response()
    world.data["fees_held"] = True


@given("a further roof repair levy of 5000 euros was recorded for 5 June 2026")
def further_levy(world):
    create(world, "/api/special-levies", {
        **levy_payload(world), "amount": "5000.00", "due_date": "2026-06-05",
        "resolution_id": world.data["levy_resolution"]["id"]})


@when(parsers.parse("the manager creates a notice for Anna's unit for 1 to 5 June as of {day:d} June 2026"))
def early_june_notice(world, day):
    world.data["notice"] = create_notice(world, f"2026-06-{day:02d}", period=("2026-06-01", "2026-06-05"))


@then("it lists two levies of 3000.00 euros due on 5 June")
def both_levies(world):
    rows = world.data["notice"]["included_items"]
    assert [(row["due_date"], row["open_amount"]) for row in rows] == [("2026-06-05", "3000.00")] * 2


@when("the manager issues that notice")
def issue_both(world):
    assert world.act("POST", f"/api/dunning/{world.data['notice']['id']}/issue").status_code == 200, world.describe_response()
