"""Bind features/dunning_owner_unit.feature: one owner notice per unit, addressed to all its owners (#1127)."""
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_owner_unit.feature"))

MONTHS = {"January": 1, "February": 2, "March": 3, "April": 4}
ADDRESS = {"street": "Dachweg 1", "zip_code": "10115", "city": "Berlin"}


def iso(day, month, year):
    return f"{int(year):04d}-{MONTHS[month]:02d}-{int(day):02d}"


@given(
    "a WEG with the units 1, 2 and 3 of the owners Anna Albers, Bernd Brandt with Carla Brandt, and Bernd Brandt, "
    "with a Hausgeld of 40.00, 40.00 and 20.00 euros a month in 2026")
def weg(world, period_data_cleanup):
    world.actor = world.administrator_of("Verwaltung Alpha")
    prop = world.run(create(world.actor, "/api/properties", {
        "name": "Gartenstraße 7", "management_type": "WEG", "fiscal_year_start_month": 1, "mea_denominator": 1000}))
    owners = {}
    for first, last in (("Anna", "Albers"), ("Bernd", "Brandt"), ("Carla", "Brandt")):
        person = world.run(create(world.actor, "/api/persons", {"first_name": first, "last_name": last, **ADDRESS}))
        owners[first] = world.run(create(world.actor, "/api/owner-profiles", {"person_id": person["id"]}))
    units = {}
    for number, mea, holders in (("1", "400", ("Anna",)), ("2", "400", ("Bernd", "Carla")), ("3", "200", ("Bernd",))):
        unit = world.run(create(world.actor, "/api/units", {
            "property_id": prop["id"], "number": number, "usage_type": "WOHNUNG", "area": "70", "mea": mea}))
        for holder in holders:
            world.run(create(world.actor, "/api/ownership", {
                "unit_id": unit["id"], "owner_profile_id": owners[holder]["id"], "valid_from": "2020-01-01",
                "mea_share": "50" if len(holders) > 1 else "1"}))
        units[number] = unit["id"]
    plan = world.run(create(world.actor, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026}))
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "1200.00"}],
              "reserve_contribution_total": "0.00"}
    world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
    answer = world.act("POST", f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    account = world.run(create(world.actor, "/api/bank-accounts", {
        "property_id": prop["id"], "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": "Hausgeld"}))
    world.data["unit_weg"] = {"owners": owners, "units": units, "plan": plan["id"], "account": account["id"]}


def pay(world, owner, amount, month):
    data = world.data["unit_weg"]
    payment = world.run(create(world.actor, "/api/payments", {
        "bank_account_id": data["account"], "direction": "IN", "amount": amount, "value_date": f"2026-{month:02d}-05",
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": data["owners"][owner]["id"],
        "unit_id": data["units"]["2"], "period_year": 2026, "period_month": month}))
    booked = world.act("POST", f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, world.describe_response()


@given("Bernd paid 40.00 euros of Hausgeld for March 2026 naming unit 2")
def bernd_paid_march(world):
    pay(world, "Bernd", "40.00", 3)


@when("Carla paid 40.00 euros of Hausgeld for January 2026 and 40.00 euros for February 2026 naming unit 2")
def carla_paid(world):
    pay(world, "Carla", "40.00", 1)
    pay(world, "Carla", "40.00", 2)


def make_notice(world, unit, start, end, reference):
    data = world.data["unit_weg"]
    return world.act("POST", "/api/dunning/owner", json={
        "unit_id": data["units"][unit], "economic_plan_id": data["plan"], "period_start": start, "period_end": end,
        "reference_date": reference})


NOTICE = parsers.parse(
    "the manager creates a notice for unit {unit} from {d1:d} {m1} to {d2:d} {m2} {year:d} as of {day:d} {month} {year2:d}")


@when(NOTICE)
def create_notice(world, unit, d1, m1, d2, m2, year, day, month, year2):
    answer = make_notice(world, unit, iso(d1, m1, year), iso(d2, m2, year), iso(day, month, year2))
    assert answer.status_code == 201, world.describe_response()
    world.data["notice"] = answer.json()


@given(parsers.parse(
    "the notice for unit {unit} from {d1:d} {m1} to {d2:d} {m2} {year:d} as of {day:d} {month} {year2:d} was issued"))
def issued_notice(world, unit, d1, m1, d2, m2, year, day, month, year2):
    answer = make_notice(world, unit, iso(d1, m1, year), iso(d2, m2, year), iso(day, month, year2))
    assert answer.status_code == 201, world.describe_response()
    issued = world.act("POST", f"/api/dunning/{answer.json()['id']}/issue")
    assert issued.status_code == 200, world.describe_response()
    assert (issued.json()["level"], issued.json()["principal_amount"]) == (1, "80.00"), issued.json()


@when("the manager issues the notice")
def issue(world):
    world.act("POST", f"/api/dunning/{world.data['notice']['id']}/issue")


@then(parsers.parse("the notice is a level {level:d} {kind} with {fee} fee and {total} total"))
def level_fee_total(world, level, kind, fee, total):
    notice = world.data["notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (level, fee, total), notice


@then(parsers.parse('the notice is addressed to "{names}"'))
def addressee(world, names):
    notice = world.data["notice"]
    assert notice["addressee"] == names and notice["owner_profile_id"] is None, notice


@then("the notice lists the Hausgeld of January and February only")
def lists_january_and_february(world):
    items = world.data["notice"]["included_items"]
    assert [(item["payment_type"], item["period_month"], item["open_amount"]) for item in items] == [
        ("HAUSGELD_VORSCHUSS", 1, "40.00"), ("HAUSGELD_VORSCHUSS", 2, "40.00")], items
    assert world.data["notice"]["principal_amount"] == "80.00"


@then(parsers.parse(
    "the issue is refused because the notice demands {was} euros for the Hausgeld of January 2026 but {now} euros are open"))
def refused(world, was, now):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()["detail"]
    amount = lambda value: value.replace(".", ",")  # noqa: E731
    assert detail == {"code": "dunning_principal_changed", "message": (
        "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: "
        f"Sie fordert für Hausgeldvorschuss 01/2026 {amount(was)} €, im Eigentümerkonto sind dafür {amount(now)} € offen. "
        "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.")}, detail


@then("the notice is still a draft")
def still_a_draft(world):
    answer = world.act("GET", f"/api/dunning/{world.data['notice']['id']}")
    assert answer.json()["status"] == "draft", answer.text
