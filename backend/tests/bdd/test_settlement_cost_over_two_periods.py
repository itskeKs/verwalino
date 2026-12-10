"""The statements of a cost over two statement periods come from one split (#1275), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/settlement_cost_over_two_periods.feature"))


def iso(german: str) -> str:
    """The German date of the feature text as the API takes it."""
    day, month, year = german.split(".")
    return f"{year}-{month}-{day}"


def euros(text: str) -> Decimal:
    """The amount with a decimal comma of the feature text."""
    return Decimal(text.replace(",", "."))


async def two_flats(api, total, service_from, service_to):
    home = await create(api, "/api/properties", {"name": "Zweijahreshaus", "management_type": "MIET"})
    flats = [await create(api, "/api/units", {"property_id": home["id"], "number": f"0{number}", "usage_type": "WOHNUNG",
                                              "area": "50"}) for number in (1, 2)]
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GARTENPFLEGE")
    cost = await create(api, "/api/cost-entries", {"property_id": home["id"], "cost_category_id": category["id"],
        "invoice_date": service_to, "service_period_from": service_from, "service_period_to": service_to,
        "gross_amount": f"{total:.2f}", "tenant_apportionable": "UMLAGEFAEHIG", "tenant_distribution_key": "WOHNFLAECHE"})
    confirmed = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return {"property": home, "flats": flats, "total": total, "tenants": {}}


async def let(api, building, name, flat, valid_from, valid_to):
    person = await create(api, "/api/persons", {"last_name": f"Zweijahres-Mieter-{name}"})
    tenant = await create(api, "/api/tenant-profiles", {"person_id": person["id"]})
    payload = {"unit_id": building["flats"][flat - 1]["id"], "tenant_profile_id": tenant["id"], "valid_from": valid_from,
               "base_rent": "500.00", "advance_payment": "0.00", "heating_advance_payment": "0.00"}
    if valid_to:
        payload["valid_to"] = valid_to
    building["tenants"][name] = await create(api, "/api/leases", payload)


@given(parsers.parse("a rental property of two flats of 50 square metres with a cost of {total} euros by living area "
                     "from {service_from} to {service_to}"), target_fixture="building")
def building(world, period_data_cleanup, total, service_from, service_to):
    return world.run(two_flats(world.actor, euros(total), iso(service_from), iso(service_to)))


@given(parsers.parse("tenant A rents flat 1 from {a_from}, tenant B rents flat 2 from {b_from} to {b_to} "
                     "and tenant C rents flat 2 from {c_from}"))
def tenants(world, building, a_from, b_from, b_to, c_from):
    world.run(let(world.actor, building, "A", 1, iso(a_from), None))
    world.run(let(world.actor, building, "B", 2, iso(b_from), iso(b_to)))
    world.run(let(world.actor, building, "C", 2, iso(c_from), None))


async def statement(api, building, name, year):
    run = await create(api, "/api/settlements", {"property_id": building["property"]["id"],
        "lease_agreement_id": building["tenants"][name]["id"], "period_start": f"{year}-01-01", "period_end": f"{year}-12-31",
        "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
    await attest_fixture(api, "settlement", run["id"], {"advance_payments_total": "0.00", "advance_payments_source": "MANUAL",
        "heating_advance_payments_total": "0.00", "heating_advance_payments_source": "MANUAL"})
    return run


@when("the manager calculates the statements of 2025 and of 2026 of every tenant")
def calculate(world, building):
    building["owed"] = {}
    for year, names in ((2025, "AB"), (2026, "ABC")):
        for name in names:
            run = world.run(statement(world.actor, building, name, year))
            answer = world.act("POST", f"/api/settlements/{run['id']}/compute", json={})
            assert answer.status_code == 200, world.describe_response()
            building["owed"][name, year] = Decimal(answer.json()["total_cost"])


@then(parsers.parse("the statement of 2025 shows {a} euros for tenant A and {b} euros for tenant B"))
def statement_2025(building, a, b):
    assert (building["owed"]["A", 2025], building["owed"]["B", 2025]) == (euros(a), euros(b))


@then(parsers.parse("the statement of 2026 shows {a} euros for tenant A, {b} euros for tenant B and {c} euros for tenant C"))
def statement_2026(building, a, b, c):
    assert (building["owed"]["A", 2026], building["owed"]["B", 2026], building["owed"]["C", 2026]) == (euros(a), euros(b), euros(c))


@then(parsers.parse("the statements of the tenants and the vacancy of {vacancy} euros add up to the cost of {total} euros"))
def statements_add_up(building, vacancy, total):
    assert sum(building["owed"].values(), Decimal("0.00")) + euros(vacancy) == euros(total)
