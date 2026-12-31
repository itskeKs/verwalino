"""Synthetic rental property for the per-unit direct amounts of one cost (#1344, #1357), built through the real API.

A property of flats of 50 m², each let from 2020-01-01. A flat with a tenant change has a second tenant from 2025-07-01
(the first one leaves on 2025-06-30). Every tenant has its own statement for 2025; the cost is confirmed, 2025-01-01 to
2025-12-31, on the key `MANUELLER_BETRAG` unless `cost_more` says otherwise.
"""
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create


async def attest_statement(api, run):
    """The coverage declaration a statement needs before it is calculated (and again after its inputs changed)."""
    await attest_fixture(api, "settlement", run["id"], {"advance_payments_total": "0.00",
        "advance_payments_source": "MANUAL", "heating_advance_payments_total": "0.00",
        "heating_advance_payments_source": "MANUAL"})


async def statement_for(api, home, lease, start="2025-01-01", end="2025-12-31"):
    run = await create(api, "/api/settlements", {"property_id": home["id"], "lease_agreement_id": lease["id"],
        "period_start": start, "period_end": end,
        "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
    await attest_statement(api, run)
    return run


async def confirmed_cost(api, home, category, total, cost_more=None):
    cost = await create(api, "/api/cost-entries", {"property_id": home["id"], "cost_category_id": category["id"],
        "invoice_date": "2025-12-31", "service_period_from": "2025-01-01", "service_period_to": "2025-12-31",
        "gross_amount": f"{total}.00", "tenant_apportionable": "UMLAGEFAEHIG", "tenant_distribution_key": "MANUELLER_BETRAG",
        **(cost_more or {})})
    confirmed = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return cost


async def flats(api, total, tenants=(1, 1), cost_more=None, name="Direktbetragshaus"):
    """The house: `rows` is one entry per tenant (flat by flat, the first tenant of a flat first) with its unit, lease and
    statement; `units` the flats; `tenants[i]` is 0, 1 or 2, the number of tenants of flat i in 2025."""
    schedules = {
        0: [],
        1: [{"valid_from": "2020-01-01"}],
        2: [{"valid_from": "2020-01-01", "valid_to": "2025-06-30"}, {"valid_from": "2025-07-01"}],
    }
    periods = [schedules[count] for count in tenants]
    return await flats_for_periods(api, total, periods, cost_more, name)


async def flats_for_periods(api, total, periods, cost_more, name, year=2025):
    """Build statements for the given year and each flat's list of lease dates."""
    home = await create(api, "/api/properties", {"name": name, "management_type": "MIET"})
    units, rows = [], []
    for number, leases in enumerate(periods, 1):
        unit = await create(api, "/api/units", {"property_id": home["id"], "number": f"{number:02}",
                                                "usage_type": "WOHNUNG", "area": "50"})
        units.append(unit)
        for tenant, dates in enumerate(leases):
            person = await create(api, "/api/persons", {"last_name": f"Direkt-Mieter-{number:02}-{tenant + 1}"})
            profile = await create(api, "/api/tenant-profiles", {"person_id": person["id"]})
            lease = await create(api, "/api/leases", {"unit_id": unit["id"], "tenant_profile_id": profile["id"],
                "base_rent": "500.00", "advance_payment": "0.00", "heating_advance_payment": "0.00", **dates})
            rows.append({"unit": unit, "lease": lease, "flat": number - 1})
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GARTENPFLEGE")
    start, end = f"{year}-01-01", f"{year}-12-31"
    cost = await confirmed_cost(api, home, category, total, {
        "invoice_date": end, "service_period_from": start, "service_period_to": end, **(cost_more or {})})
    for row in rows:
        row["run"] = await statement_for(api, home, row["lease"], start, end)
    return {"home": home, "units": units, "rows": rows, "cost": cost, "category": category}


def amounts_body(house, amounts, key="MANUELLER_BETRAG", cost=None):
    """The compute request that states `amounts`, a list of (flat index, amount text), for the cost of the house."""
    cost_id = (cost or house["cost"])["id"]
    if key == "EXTERNE_ABRECHNUNG":
        return {"external_amounts": [{"cost_entry_id": cost_id, "unit_id": house["units"][flat]["id"],
                                      "tenant_amount": amount} for flat, amount in amounts]}
    if key == "MANUELLER_BETRAG":
        return {"manual_amounts": [{"cost_entry_id": cost_id, "unit_id": house["units"][flat]["id"], "amount": amount}
                                   for flat, amount in amounts]}
    raise ValueError(f"No request body for the direct key {key}: give it a case in the tests of #1357")


async def correct_cost(api, cost, **changes):
    corrected = await create(api, f"/api/cost-entries/{cost['id']}/correction", changes)
    confirmed = await api.post(f"/api/cost-entries/{corrected['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return corrected
