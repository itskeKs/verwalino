"""A tenant statement of equal flats is computed to the cent (#1265), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/settlement_equal_shares.feature"))


async def equal_flats(api, flats, total):
    home = await create(api, "/api/properties", {"name": "Gleichstandhaus", "management_type": "MIET"})
    rows = []
    for number in range(1, flats + 1):
        unit = await create(api, "/api/units", {"property_id": home["id"], "number": f"{number:02}",
                                                "usage_type": "WOHNUNG", "area": "50"})
        person = await create(api, "/api/persons", {"last_name": f"Gleich-Mieter-{number:02}"})
        tenant = await create(api, "/api/tenant-profiles", {"person_id": person["id"]})
        lease = await create(api, "/api/leases", {"unit_id": unit["id"], "tenant_profile_id": tenant["id"],
            "valid_from": "2020-01-01", "base_rent": "500.00", "advance_payment": "0.00", "heating_advance_payment": "0.00"})
        rows.append({"unit": unit, "lease": lease})
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GARTENPFLEGE")
    cost = await create(api, "/api/cost-entries", {"property_id": home["id"], "cost_category_id": category["id"],
        "invoice_date": "2025-12-31", "service_period_from": "2025-01-01", "service_period_to": "2025-12-31",
        "gross_amount": f"{total}.00", "tenant_apportionable": "UMLAGEFAEHIG", "tenant_distribution_key": "WOHNFLAECHE"})
    confirmed = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    for row in rows:
        row["run"] = await create(api, "/api/settlements", {"property_id": home["id"], "lease_agreement_id": row["lease"]["id"],
            "period_start": "2025-01-01", "period_end": "2025-12-31",
            "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
        await attest_fixture(api, "settlement", row["run"]["id"], {"advance_payments_total": "0.00",
            "advance_payments_source": "MANUAL", "heating_advance_payments_total": "0.00",
            "heating_advance_payments_source": "MANUAL"})
    return rows


@given(parsers.parse("a rental property of {flats:d} flats of 50 square metres, each let for the whole of 2025, "
                     "with a cost of {total:d} euros by living area"), target_fixture="building")
def building(world, period_data_cleanup, flats, total):
    return {"rows": world.run(equal_flats(world.actor, flats, total)), "total": total}


@when("the manager calculates the statement of every tenant")
def calculate_every_statement(world, building):
    building["results"] = []
    for row in building["rows"]:
        answer = world.act("POST", f"/api/settlements/{row['run']['id']}/compute", json={})
        assert answer.status_code == 200, world.describe_response()
        building["results"].append(answer.json())


@then("every tenant owes 1200 euros for the cost")
def every_tenant_owes(building):
    assert [Decimal(result["total_cost"]) for result in building["results"]] == [Decimal("1200.00")] * len(building["rows"])
    for result in building["results"]:
        assert [Decimal(line["amount"]) for line in result["lines"] if line["line_type"] == "COST"] == [Decimal("1200.00")]


@then(parsers.parse("the statements add up to the cost of {total:d} euros"))
def statements_add_up(building, total):
    assert sum((Decimal(result["total_cost"]) for result in building["results"]), Decimal("0.00")) == Decimal(total)


@then("every statement records the settlement engine version m3.10.0")
def statements_record_the_version(building):
    assert {result["engine_version"] for result in building["results"]} == {"m3.10.0"}
