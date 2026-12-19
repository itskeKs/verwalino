"""A tenant share determined for an external review cost is the pool of a weighted key (#1367), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.direct_amounts_support import attest_statement, correct_cost, flats
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/settlement_external_review_share.feature"))

REVIEW = {"tenant_apportionable": "UMLAGEFAEHIG_EXTERN_PRUEFEN", "tenant_distribution_key": "WOHNFLAECHE"}
HOUSE = ("a rental property of two flats of 50 square metres, each let for the whole of 2025, with a cost of "
         "{total:d} euros for external review by living area")


def build(world, total, share):
    more = REVIEW if share is None else {**REVIEW, "apportionable_tenant_amount": f"{share}.00"}
    return {**world.run(flats(world.actor, total, (1, 1), more, name="Pruefhaus")), "total": total}


@given(parsers.parse(HOUSE + ", tenant share {share:d} euros"), target_fixture="house")
def house_with_share(world, period_data_cleanup, total, share):
    return build(world, total, share)


@given(parsers.parse(HOUSE + ", no tenant share"), target_fixture="house")
def house_without_share(world, period_data_cleanup, total):
    return build(world, total, None)


def compute(world, house, row, action="compute"):
    return world.act("POST", f"/api/settlements/{row['run']['id']}/{action}", json={})


@when("the manager calculates the statement of every tenant")
def calculate_every(world, house):
    house["results"] = []
    for row in house["rows"]:
        answer = compute(world, house, row)
        assert answer.status_code == 200, world.describe_response()
        house["results"].append(answer.json())


@when("the manager calculates the statement of the first tenant")
def calculate_first(world, house):
    house["answer"] = compute(world, house, house["rows"][0])


@when("the manager calculates the statement of the second tenant")
def calculate_second(world, house):
    house["answer"] = compute(world, house, house["rows"][1])
    assert house["answer"].status_code == 200, world.describe_response()


@given("the statement of the first tenant is finalized")
def finalize_first(world, house):
    answer = compute(world, house, house["rows"][0], "finalize")
    assert answer.status_code == 200, world.describe_response()


@given(parsers.parse("the tenant share of the cost is corrected to {share:d} euros"))
def correct_share(world, house, share):
    house["cost"] = world.run(correct_cost(world.actor, house["cost"], apportionable_tenant_amount=f"{share}.00"))
    world.run(attest_statement(world.actor, house["rows"][1]["run"]))


def cost_lines(result):
    return [Decimal(line["amount"]) for line in result["lines"] if line["line_type"] == "COST"]


@then(parsers.parse("each of the two tenants owes {each:d} euros for the cost"))
def each_owes(house, each):
    assert [Decimal(result["total_cost"]) for result in house["results"]] == [Decimal(each)] * 2
    for result in house["results"]:
        assert sum(cost_lines(result), Decimal(0)) == Decimal(each)


@then(parsers.parse("the two tenants owe {total:d} euros together"))
def together_owe(house, total):
    assert sum((Decimal(result["total_cost"]) for result in house["results"]), Decimal(0)) == Decimal(total)


@then(parsers.parse("the calculation is refused naming the tenant share of {share:d} euros against the cost of {total:d} euros"))
def share_refused(world, house, share, total):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "apportionable_amount_exceeds_cost"
    assert (Decimal(detail["apportionable_amount"]), Decimal(detail["cost_total"])) == (Decimal(share), Decimal(total))
    assert detail["message"] == (
        f"Der umzulegende Anteil der Kostenposition „{house['category']['label']}“ beträgt {share},00 €. Er muss "
        f"zwischen 0,00 € und dem Betrag der Position ({total},00 €) liegen. Bitte korrigieren Sie den umlagefähigen "
        f"Anteil der Kostenposition.")


@then("the statement of the first tenant has no cost line and no total")
def nothing_produced(world, house):
    run = world.look(world.actor, f"/api/settlements/{house['rows'][0]['run']['id']}").json()
    assert (run["status"], run["total_cost"], run["lines"]) == ("draft", None, [])


@then(parsers.parse("the first tenant's statement is finalized and owes {amount:d} euros for the cost"))
def first_stays_frozen(world, house, amount):
    run = world.look(world.actor, f"/api/settlements/{house['rows'][0]['run']['id']}").json()
    assert (run["status"], Decimal(run["total_cost"]), cost_lines(run)) == ("finalized", Decimal(amount), [Decimal(amount)])


@then(parsers.parse("the second tenant owes {amount:d} euros for the cost"))
def second_owes(house, amount):
    result = house["answer"].json()
    assert (Decimal(result["total_cost"]), cost_lines(result)) == (Decimal(amount), [Decimal(amount)])
