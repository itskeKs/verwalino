"""A cost on the key manueller Betrag is never charged above the cost (#1344), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/settlement_direct_amounts.feature"))


async def two_flats(api, total, cost_more=None):
    home = await create(api, "/api/properties", {"name": "Direktbetragshaus", "management_type": "MIET"})
    rows = []
    for number in (1, 2):
        unit = await create(api, "/api/units", {"property_id": home["id"], "number": f"{number:02}",
                                                "usage_type": "WOHNUNG", "area": "50"})
        person = await create(api, "/api/persons", {"last_name": f"Direkt-Mieter-{number:02}"})
        tenant = await create(api, "/api/tenant-profiles", {"person_id": person["id"]})
        lease = await create(api, "/api/leases", {"unit_id": unit["id"], "tenant_profile_id": tenant["id"],
            "valid_from": "2020-01-01", "base_rent": "500.00", "advance_payment": "0.00", "heating_advance_payment": "0.00"})
        rows.append({"unit": unit, "lease": lease})
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GARTENPFLEGE")
    cost = await create(api, "/api/cost-entries", {"property_id": home["id"], "cost_category_id": category["id"],
        "invoice_date": "2025-12-31", "service_period_from": "2025-01-01", "service_period_to": "2025-12-31",
        "gross_amount": f"{total}.00", "tenant_apportionable": "UMLAGEFAEHIG", "tenant_distribution_key": "MANUELLER_BETRAG",
        **(cost_more or {})})
    confirmed = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    for row in rows:
        row["run"] = await create(api, "/api/settlements", {"property_id": home["id"], "lease_agreement_id": row["lease"]["id"],
            "period_start": "2025-01-01", "period_end": "2025-12-31",
            "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
        await attest_fixture(api, "settlement", row["run"]["id"], {"advance_payments_total": "0.00",
            "advance_payments_source": "MANUAL", "heating_advance_payments_total": "0.00",
            "heating_advance_payments_source": "MANUAL"})
    return {"rows": rows, "cost": cost, "category": category}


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
    assert "no apportionable_tenant_amount" in house["answer"].json()["detail"]


@then("the request is refused as invalid input naming the amount")
def invalid_amount(world, house):
    assert house["answer"].status_code == 422, world.describe_response()
    detail = house["answer"].json()["detail"]
    assert isinstance(detail, list) and detail[0]["loc"][-1] == "amount", detail
