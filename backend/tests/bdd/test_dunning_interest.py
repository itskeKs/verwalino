"""Bind features/dunning_interest.feature to the shared steps."""
from pathlib import Path

from pytest_bdd import given, scenarios, then, when

from tests.bdd.test_dunning_owner_principal_recheck import book, prepared, refunded_without_a_period, unscoped_owner
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_interest.feature"))


@given("Anna pays 900 EUR on 1 March for 400 EUR March Hausgeld in 2026")
def march_surplus(world, period_data_cleanup):
    unscoped_owner(world)
    book(world, "900.00", "HAUSGELD_VORSCHUSS", "2026-03-01", 3)


@given("Anna receives a 500 EUR refund without a period on 10 March and another 500 EUR against March on 10 September")
def take_back(world):
    refunded_without_a_period(world, 500, 10, "March")
    book(world, "500.00", "HAUSGELD_VORSCHUSS", "2026-09-10", 3, direction="OUT")


@when("the manager creates Anna's March notice as of 1 October 2026")
def october_notice(world):
    prepared(world, 10, 1)


@then("the notice claims 500 EUR with 1.96 EUR interest from 10 September only")
def september_interest(world):
    notice = world.data["draft"]
    assert (notice["principal_amount"], notice["interest_amount"]) == ("500.00", "1.96")
    [item] = notice["interest_snapshot"]["items"]
    [segment] = item["segments"]
    assert (item["due_date"], segment["start"], segment["days"]) == ("2026-03-10", "2026-09-10", 22)
