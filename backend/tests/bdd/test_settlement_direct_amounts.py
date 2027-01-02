"""Direct amounts stay within the cost in one statement and across statements (#1344, #1357)."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.direct_amounts_support import amounts_body, attest_statement, correct_cost, flats, flats_for_periods, statement_for
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/settlement_direct_amounts.feature"))


async def two_flats(api, total, cost_more=None):
    return await flats(api, total, (1, 1), cost_more)


@given(parsers.parse("a rental property of two flats, each let for the whole of 2025, "
                     "with a cost of {total:d} euros on the key manueller Betrag"), target_fixture="house")
def house(world, period_data_cleanup, total):
    return {**world.run(two_flats(world.actor, total)), "total": total}


@given(parsers.parse('a rental property of two flats, each let for the whole of 2025, with a cost of {total:d} euros '
                     'of the class "{kind}" with a tenant share of {share:d} euros on the key manueller Betrag'),
       target_fixture="house")
def house_with_share(world, period_data_cleanup, total, kind, share):
    more = {"tenant_apportionable": kind, "apportionable_tenant_amount": f"{share}.00"}
    return {**world.run(two_flats(world.actor, total, more)), "total": total}


@given(parsers.parse('a rental property of two flats, each let for the whole of 2025, with a cost of {total:d} euros '
                     'of the class "{kind}" without a tenant share on the key manueller Betrag'),
       target_fixture="house")
def house_without_share(world, period_data_cleanup, total, kind):
    return {**world.run(two_flats(world.actor, total, {"tenant_apportionable": kind})), "total": total}


def compute(world, house, row, amounts):
    body = {"manual_amounts": [{"cost_entry_id": house["cost"]["id"], "unit_id": house["rows"][index]["unit"]["id"],
                                "amount": f"{amount}.00"} for index, amount in amounts]}
    return world.act("POST", f"/api/settlements/{row['run']['id']}/compute", json=body)


@when(parsers.parse("the manager calculates the statement of the first tenant with {amount:d} euros for the first flat"))
def calculate_first_with(world, house, amount):
    house["answer"] = compute(world, house, house["rows"][0], [(0, amount)])


@when(parsers.parse("the manager calculates the statement of every tenant with {first:d} euros for the first flat "
                    "and {second:d} euros for the second"))
def calculate_every_with(world, house, first, second):
    house["results"] = []
    for row in house["rows"]:
        answer = compute(world, house, row, [(0, first), (1, second)])
        assert answer.status_code == 200, world.describe_response()
        house["results"].append(answer.json())


@then(parsers.parse("the calculation is refused naming the cost and the amounts of {amount:d} euros "
                    "against {total:d} euros"))
def refused(world, house, amount, total):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "direct_amounts_exceed_cost"
    label = house["category"]["label"]
    assert detail["message"] == (
        f"Von der Kostenposition „{label}“ dürfen höchstens {total},00 € umgelegt werden, die eingetragenen Beträge "
        f"je Einheit ergeben aber zusammen {amount},00 €. Bitte korrigieren Sie die Beträge je Einheit, damit ihre "
        f"Summe diesen Betrag nicht übersteigt.")
    assert (Decimal(detail["direct_total"]), Decimal(detail["cost_total"])) == (Decimal(amount), Decimal(total))


@then("the statement of the first tenant has no cost line and no total")
def nothing_produced(world, house):
    run = world.look(world.actor, f"/api/settlements/{house['rows'][0]['run']['id']}").json()
    assert (run["status"], run["total_cost"], run["lines"]) == ("draft", None, [])


@then(parsers.parse("the first tenant owes {first:d} euros for the cost and the second tenant {second:d} euros"))
def owe_as_entered(house, first, second):
    assert [Decimal(result["total_cost"]) for result in house["results"]] == [Decimal(first), Decimal(second)]
    for result, amount in zip(house["results"], (first, second)):
        assert [Decimal(line["amount"]) for line in result["lines"] if line["line_type"] == "COST"] == [Decimal(amount)]


@when(parsers.parse('the manager calculates the statement of the first tenant with the amount "{text}" for the first flat'))
def calculate_first_with_text(world, house, text):
    body = {"manual_amounts": [{"cost_entry_id": house["cost"]["id"], "unit_id": house["rows"][0]["unit"]["id"],
                                "amount": text}]}
    house["answer"] = world.act("POST", f"/api/settlements/{house['rows'][0]['run']['id']}/compute", json=body)


def euros(amount):
    """1200 -> '1.200,00' (the German figure of the refusal)."""
    return f"{amount:,}".replace(",", ".") + ",00"


@then(parsers.parse("the calculation is refused naming the tenant share of {share:d} euros against the cost of {total:d} euros"))
def share_refused(world, house, share, total):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "apportionable_amount_exceeds_cost"
    label = house["category"]["label"]
    assert detail["message"] == (
        f"Der umzulegende Anteil der Kostenposition „{label}“ beträgt {euros(share)} €. Er muss zwischen 0,00 € und "
        f"dem Betrag der Position ({euros(total)} €) liegen. Bitte korrigieren Sie den umlagefähigen Anteil der "
        f"Kostenposition.")
    assert (Decimal(detail["apportionable_amount"]), Decimal(detail["cost_total"])) == (Decimal(share), Decimal(total))


@then("the calculation is refused because the tenant share is not determined")
def share_unknown(world, house):
    assert house["answer"].status_code == 422, world.describe_response()
    label = house["category"]["label"]
    assert house["answer"].json()["detail"] == (
        f"Berechnung nicht möglich: Für die Kostenposition „{label}“ fehlt der umlagefähige Betrag. "
        "Bitte ergänzen Sie ihn an der Kostenposition.")


@then("the request is refused as invalid input naming the amount")
def invalid_amount(world, house):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert isinstance(detail, list) and detail[0]["loc"][-1] == "amount", detail


# ---------------------------------------------------------------------------
# The amounts of one cost in all statements together (#1357)
# ---------------------------------------------------------------------------
@given(parsers.parse('a rental property of two flats, each let for the whole of 2025, with a cost of {total:d} euros '
                     'on the key externe Abrechnung'), target_fixture="house")
def house_external(world, period_data_cleanup, total):
    more = {"tenant_distribution_key": "EXTERNE_ABRECHNUNG"}
    return {**world.run(two_flats(world.actor, total, more)), "total": total, "key": "EXTERNE_ABRECHNUNG"}


@given(parsers.parse("a rental property of two flats with a cost of {total:d} euros on the key manueller Betrag, "
                     "the first flat let to two tenants in 2025"), target_fixture="house")
def house_tenant_change(world, period_data_cleanup, total):
    return {**world.run(flats(world.actor, total, (2, 1))), "total": total}


def calculate(world, house, tenant, flat, amount, action="compute"):
    body = amounts_body(house, [(flat - 1, f"{amount}.00")], house.get("key", "MANUELLER_BETRAG"))
    return world.act("POST", f"/api/settlements/{house['rows'][tenant - 1]['run']['id']}/{action}", json=body)


@given(parsers.parse("the statement of tenant {tenant:d} is calculated with {amount:d} euros for flat {flat:d}"))
def calculated(world, house, tenant, amount, flat):
    answer = calculate(world, house, tenant, flat, amount)
    assert answer.status_code == 200, world.describe_response()


@given(parsers.parse("the statement of tenant {tenant:d} is finalized with {amount:d} euros for flat {flat:d}"))
def finalized(world, house, tenant, amount, flat):
    answer = calculate(world, house, tenant, flat, amount, "finalize")
    assert answer.status_code == 200, world.describe_response()


@when(parsers.parse("the manager calculates the statement of tenant {tenant:d} with {amount:d} euros for flat {flat:d}"))
def calculate_tenant(world, house, tenant, amount, flat):
    house["answer"] = calculate(world, house, tenant, flat, amount)


def refusal_message(label, cost, others, own, total):
    return (
        f"Von der Kostenposition „{label}“ dürfen höchstens {cost},00 € umgelegt werden. In anderen Abrechnungen sind "
        f"dafür schon {others},00 € berechnet, in dieser Abrechnung {own},00 €; zusammen sind das {total},00 €. "
        "Bitte korrigieren Sie die Abrechnungen, damit die Summe über alle Abrechnungen diesen Betrag nicht übersteigt.")


@then(parsers.parse("the calculation is refused: {others:d} euros in other statements and {own:d} euros in this one are "
                    "{total:d} euros against {cost:d} euros"))
def refused_across(world, house, others, own, total, cost):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "direct_amounts_across_statements_exceed_cost"
    assert detail["message"] == refusal_message(house["category"]["label"], cost, others, own, total)
    assert [Decimal(detail[key]) for key in ("other_total", "own_total", "direct_total", "cost_total")] == [
        Decimal(others), Decimal(own), Decimal(total), Decimal(cost)]


@then(parsers.parse("the calculation is refused and shows the previous amount of {amount:d} euros for the flat"))
def different_manual_amount(world, house, amount):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "manual_amount_differs_across_statements"
    assert detail["message"] == (
        f"Für die Kostenposition „{house['category']['label']}“ sind für diese Einheit und denselben Leistungszeitraum "
        f"bereits {amount},00 € als manueller Betrag eingetragen. Bitte verwenden Sie denselben Betrag."
    )


@then(parsers.parse("the statement of tenant {tenant:d} has no cost line and no total"))
def tenant_has_nothing(world, house, tenant):
    run = world.look(world.actor, f"/api/settlements/{house['rows'][tenant - 1]['run']['id']}").json()
    assert (run["status"], run["total_cost"], run["lines"]) == ("draft", None, [])


def costs_of(world, house, tenant):
    run = world.look(world.actor, f"/api/settlements/{house['rows'][tenant - 1]['run']['id']}").json()
    return run, [Decimal(line["amount"]) for line in run["lines"] if line["line_type"] == "COST"]


@then(parsers.parse("the statement of tenant {tenant:d} owes {amount:d} euros for the cost"))
def tenant_owes(world, house, tenant, amount):
    assert costs_of(world, house, tenant)[1] == [Decimal(amount)]


@then(parsers.parse("the statement of tenant {first:d} owes {first_amount:d} euros for the cost and the statement of "
                    "tenant {second:d} owes {second_amount:d} euros"))
def tenants_owe(world, house, first, first_amount, second, second_amount):
    assert costs_of(world, house, first)[1] == [Decimal(first_amount)]
    assert costs_of(world, house, second)[1] == [Decimal(second_amount)]


@then(parsers.parse("the statement of tenant {tenant:d} is finalized and owes {amount:d} euros for the cost"))
def tenant_finalized_owes(world, house, tenant, amount):
    run, costs = costs_of(world, house, tenant)
    assert (run["status"], run["total_cost"], costs) == ("finalized", f"{amount}.00", [Decimal(amount)])


@then(parsers.parse("the two tenants of the first flat owe {total:d} euros together for the cost, "
                    "{first} euros and {second} euros"))
def two_tenants_owe(world, house, total, first, second):
    # 2025 has 365 days: 60,00 x 181/365 = 29,75 for 1 January to 30 June, 60,00 x 184/365 = 30,25 for 1 July to 31 December.
    assert house["answer"].status_code == 200, world.describe_response()
    owed = [costs_of(world, house, tenant)[1] for tenant in (1, 2)]
    assert owed == [[Decimal(first)], [Decimal(second)]]
    assert sum(sum(costs) for costs in owed) == Decimal(total)


@given("the cost is corrected to the key externe Abrechnung")
def cost_key_changed(world, house):
    house["cost"] = world.run(correct_cost(world.actor, house["cost"], tenant_distribution_key="EXTERNE_ABRECHNUNG"))
    house["key"] = "EXTERNE_ABRECHNUNG"
    world.run(attest_statement(world.actor, house["rows"][1]["run"]))


@given(parsers.parse("a correction of the first statement is calculated at {amount:d} euros"))
def correction_draft(world, house, amount):
    created = world.act("POST", f"/api/settlements/{house['rows'][0]['run']['id']}/correction")
    assert created.status_code == 201, world.describe_response()
    run = created.json()
    world.run(attest_statement(world.actor, run))
    body = amounts_body(house, [(0, f"{amount}.00")])
    result = world.act("POST", f"/api/settlements/{run['id']}/compute", json=body)
    assert result.status_code == 200, world.describe_response()


@when(parsers.parse("the manager finalizes the statement of tenant {tenant:d} with {amount:d} euros for flat {flat:d}"))
def finalize_tenant(world, house, tenant, amount, flat):
    house["answer"] = calculate(world, house, tenant, flat, amount, "finalize")


@given("a separate statement of tenant 1 is created for the same period")
def separate_statement(world, house):
    first = house["rows"][0]
    first["run"] = world.run(statement_for(world.actor, house["home"], first["lease"]))


@given("the two finalized statements charge 49.59 euros and 50.41 euros for the cost")
def charges_before_reclassification(world, house):
    # The 2025 tenancy split is 181/365 and 184/365 of 100 euros.
    for tenant, amount in ((1, "49.59"), (2, "50.41")):
        run, amounts = costs_of(world, house, tenant)
        assert (run["status"], amounts) == ("finalized", [Decimal(amount)])


@given("the cost is corrected to be non-recoverable")
def non_recoverable_cost(world, house):
    house["cost"] = world.run(correct_cost(world.actor, house["cost"], tenant_apportionable="NICHT_UMLAGEFAEHIG"))


@when("the manager finalizes a correction of the first statement without any amounts")
def finalize_empty_correction(world, house):
    created = world.act("POST", f"/api/settlements/{house['rows'][0]['run']['id']}/correction")
    assert created.status_code == 201, world.describe_response()
    replacement = created.json()
    world.run(attest_statement(world.actor, replacement))
    house["replacement"] = replacement["id"]
    house["originals"] = [costs_of(world, house, tenant)[0] for tenant in (1, 2)]
    house["answer"] = world.act("POST", f"/api/settlements/{replacement['id']}/finalize", json={})


@then("finalization is refused because the other tenant's 50.41 euros exceed the zero tenant limit")
def reclassification_refusal(world, house):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert detail["code"] == "direct_amounts_across_statements_exceed_cost"
    assert detail["cost_entry_id"] == house["cost"]["id"]
    assert [Decimal(detail[key]) for key in ("other_total", "own_total", "direct_total", "cost_total")] == [
        Decimal("50.41"), Decimal("0.00"), Decimal("50.41"), Decimal("0.00")]
    assert detail["message"] == (
        f"Von der Kostenposition „{house['category']['label']}“ dürfen höchstens 0,00 € umgelegt werden. "
        "In anderen Abrechnungen sind dafür schon 50,41 € berechnet, in dieser Abrechnung 0,00 €; zusammen sind "
        "das 50,41 €. Bitte korrigieren Sie die Abrechnungen, damit die Summe über alle Abrechnungen diesen Betrag "
        "nicht übersteigt."
    )


@then("the correction remains a draft and both finalized statements keep their amounts")
def unchanged_after_reclassification_refusal(world, house):
    replacement = world.look(world.actor, f"/api/settlements/{house['replacement']}").json()
    assert (replacement["status"], replacement["total_cost"], replacement["lines"]) == ("draft", None, [])
    assert [costs_of(world, house, tenant)[0] for tenant in (1, 2)] == house["originals"]


@given(parsers.parse("the cost is corrected to {amount:d} euros"))
def reduce_cost(world, house, amount):
    house["latest"] = world.run(correct_cost(world.actor, house["cost"], gross_amount=f"{amount}.00"))


@given("corrections of both statements are created")
def prepare_linked_corrections(world, house):
    house["members"] = []
    for row in house["rows"][:2]:
        answer = world.act("POST", f"/api/settlements/{row['run']['id']}/correction")
        assert answer.status_code == 201, world.describe_response()
        run = answer.json()
        world.run(attest_statement(world.actor, run))
        house["members"].append({"run_id": run["id"], **amounts_body(house, [(0, "80.00")], cost=house["latest"])})
    house["originals"] = [costs_of(world, house, tenant)[0] for tenant in (1, 2)]


@when("the manager attempts to finalize each correction separately")
def finalize_separately(world, house):
    house["refusals"] = [world.act("POST", f"/api/settlements/{member['run_id']}/finalize",
                                  json={"manual_amounts": member["manual_amounts"]})
                         for member in house["members"]]


@then("both separate finalizations are refused and show the previous amount of 100 euros for the flat")
def both_refused(world, house):
    for answer in house["refusals"]:
        assert answer.status_code == 422, world.describe_response()
        detail = answer.json()["detail"]
        assert detail["code"] == "manual_amount_differs_across_statements"
        assert "100,00 €" in detail["message"]
        assert "Erstellen oder öffnen Sie auch die Korrekturabrechnung" in detail["message"]
        assert "„Korrekturen gemeinsam finalisieren“" in detail["message"]
        assert "Bitte verwenden Sie denselben Betrag." not in detail["message"]


@when("the manager reviews and finalizes both corrections together")
def finalize_group(world, house):
    body = {"members": house["members"]}
    preview = world.act("POST", "/api/settlements/correction-group/preview", json=body)
    assert preview.status_code == 200, world.describe_response()
    house["answer"] = world.act("POST", "/api/settlements/correction-group/finalize",
                               json={**body, "preview_digest": preview.json()["preview_digest"]})


@then("the replacements are finalized at 39.67 euros and 40.33 euros and both originals remain frozen")
def group_finalized(world, house):
    assert house["answer"].status_code == 200, world.describe_response()
    for member, amount in zip(house["members"], ("39.67", "40.33")):
        run = world.look(world.actor, f"/api/settlements/{member['run_id']}").json()
        assert (run["status"], Decimal(run["total_cost"])) == ("finalized", Decimal(amount))
    assert [costs_of(world, house, tenant)[0] for tenant in (1, 2)] == house["originals"]


@given("the manager reviews the group of corrections")
def review_correction_group(world, house):
    preview = world.act("POST", "/api/settlements/correction-group/preview", json={"members": house["members"]})
    assert preview.status_code == 200, world.describe_response()
    house["preview_digest"] = preview.json()["preview_digest"]


@when("the second correction's advance payments change before confirmation")
def group_advance_changes(world, house):
    from tests.financial_coverage_helpers import attest_fixture

    run_id = house["members"][1]["run_id"]
    changed = world.act("PATCH", f"/api/settlements/{run_id}/advance-payments",
                        json={"advance_payments_total": "10.00"})
    assert changed.status_code == 200, world.describe_response()
    world.run(attest_fixture(world.actor, "settlement", run_id, {"advance_payments_total": "10.00",
        "advance_payments_source": "MANUAL", "heating_advance_payments_total": "0.00",
        "heating_advance_payments_source": "MANUAL"}))


@when("the manager confirms the earlier group preview")
def confirm_stale_group(world, house):
    house["answer"] = world.act("POST", "/api/settlements/correction-group/finalize",
                                json={"members": house["members"], "preview_digest": house["preview_digest"]})


@then("the confirmation is refused as stale and both corrections remain drafts")
def stale_group_refused(world, house):
    assert house["answer"].status_code == 409, world.describe_response()
    assert house["answer"].json()["detail"]["code"] == "correction_group_stale"
    for member in house["members"]:
        run = world.look(world.actor, f"/api/settlements/{member['run_id']}").json()
        assert (run["status"], run["total_cost"], run["lines"]) == ("draft", None, [])


@then("both originals retain their frozen amounts")
def group_originals_frozen(world, house):
    assert [costs_of(world, house, tenant)[0] for tenant in (1, 2)] == house["originals"]


@given("a manual cost of 100 euros in 2024 with two 183-day tenants in A and three 122-day tenants in B",
       target_fixture="house")
def equal_periods(world, period_data_cleanup):
    periods = [
        [{"valid_from": "2024-01-01", "valid_to": "2024-07-01"}, {"valid_from": "2024-07-02"}],
        [{"valid_from": "2024-01-01", "valid_to": "2024-05-01"},
         {"valid_from": "2024-05-02", "valid_to": "2024-08-31"}, {"valid_from": "2024-09-01"}],
    ]
    return world.run(flats_for_periods(world.actor, 100, periods, None, "Schaltjahr", year=2024))


def finalize_amounts(world, house, tenant, amounts):
    run_id = house["rows"][tenant - 1]["run"]["id"]
    answer = world.act("POST", f"/api/settlements/{run_id}/finalize", json=amounts_body(house, amounts))
    assert answer.status_code == 200, world.describe_response()


@given("the first tenant of A has a finalized statement with 60.01 euros for A alone")
def first_alone(world, house):
    finalize_amounts(world, house, 1, [(0, "60.01")])
    house["first"] = costs_of(world, house, 1)[0]
    assert house["first"]["snapshot_sha256"]


@when("the manager finalizes the second statement of A with 60.01 euros for A and 0.01 euros for B")
def second_with_b(world, house):
    finalize_amounts(world, house, 2, [(0, "60.01"), (1, "0.01")])


@then("A owes 60.01 euros in total, split into 30.01 and 30.00, with the first snapshot unchanged under m3.11.0")
def conserved_flat(world, house):
    first, a = costs_of(world, house, 1)
    second, b = costs_of(world, house, 2)
    assert first == house["first"]
    assert sum(a + b) == Decimal("60.01")
    assert (a, b) == ([Decimal("30.01")], [Decimal("30.00")])
    for run in (first, second):
        assert (run["status"], run["engine_version"]) == ("finalized", "m3.11.0")
