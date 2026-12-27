"""Unpaged lists answer names in German order and unit numbers in natural order (#1538)."""
import uuid

import pytest
from sqlalchemy import select

from app.models.person import Person
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.person_repo import PersonRepository
from tests.test_rent_changes import rent_db  # noqa: F401
from tests.test_reserve_ledger import ledger_of, reserve_world

# Byte order would give Adler, Oswald, Zimmermann, Ärmel, Özdemir.
SORTED = ["Adler", "Ärmel", "Oswald", "Özdemir", "Zimmermann"]
MIXED = ["Zimmermann", "Özdemir", "Oswald", "Ärmel", "Adler"]
# Last names that differ only in case, in an umlaut or in ß and ss are one name, and the first name decides:
# adler = Adler, Schafer = Schäfer = SCHÄFER, Strasse = Straße. „ae“, „oe“ and „ue“ are two letters: Mueller and
# Schaefer are names of their own. People who tie on both names come by the plain spelling first.
PEOPLE = [("anton", "Adler"), ("Bernd", "Adler"), ("clara", "adler"), ("Doris", "ADLER"), ("Otto", "Ärmel"),
          ("Karl", "Mueller"), ("Anna", "Müller"), ("zoe", "Müller"), ("Paul", "Ober"), ("Emre", "Öztürk"),
          ("Tom", "Schaefer"), ("Anna", "Schafer"), ("Anna", "Schäfer"), ("Ute", "Schafer"), ("Vera", "SCHÄFER"),
          ("Ida", "Straße"), ("Jan", "Strasse"), ("Anna", "Zimmermann")]


async def _post(client, path, body):
    response = await client.post(path, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _listed(client, path, ids, **params):
    """The names of the rows of `ids`, in the order the list answers them."""
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    rows = body if isinstance(body, list) else body["items"]
    return [ids[row["id"]] for row in rows if row["id"] in ids]


async def _property(client, name="Sortierhaus", management_type="MIET"):
    return (await _post(client, "/api/properties", {"name": name, "management_type": management_type}))["id"]


@pytest.mark.asyncio
async def test_properties_mandates_bank_accounts_and_meters_come_in_german_order(client_a_admin):
    marker = uuid.uuid4().hex[:8]
    home = await _property(client_a_admin)
    properties, mandates, accounts, meters = {}, {}, {}, {}
    for name in MIXED:
        label = f"{name} {marker}"
        properties[await _property(client_a_admin, label)] = name
        mandates[(await _post(client_a_admin, "/api/mandates", {
            "mandate_type": "MIET", "label": label, "start_date": "2026-01-01"}))["id"]] = name
        accounts[(await _post(client_a_admin, "/api/bank-accounts", {
            "property_id": home, "account_type": "RUECKLAGE", "label": label}))["id"]] = name
        meters[(await _post(client_a_admin, "/api/meters", {
            "property_id": home, "meter_number": label, "meter_type": "Kaltwasser"}))["id"]] = name

    assert await _listed(client_a_admin, "/api/properties", properties) == SORTED
    assert await _listed(client_a_admin, "/api/mandates", mandates) == SORTED
    assert await _listed(client_a_admin, "/api/bank-accounts", accounts) == SORTED
    assert await _listed(client_a_admin, "/api/meters", meters) == SORTED
    assert await _listed(client_a_admin, "/api/meters", meters, property_id=home) == SORTED


@pytest.mark.asyncio
async def test_last_names_that_differ_only_in_case_umlauts_or_sharp_s_are_ordered_by_first_name(client_a_admin):
    home = await _property(client_a_admin)
    people, tenants, leases = {}, {}, {}
    for number, (first, last) in enumerate(PEOPLE[1::2][::-1] + PEOPLE[::2], 1):
        person = (await _post(client_a_admin, "/api/persons", {"first_name": first, "last_name": last}))["id"]
        tenant = (await _post(client_a_admin, "/api/tenant-profiles", {"person_id": person}))["id"]
        unit = (await _post(client_a_admin, "/api/units", {
            "property_id": home, "number": str(number), "usage_type": "WOHNUNG"}))["id"]
        lease = (await _post(client_a_admin, "/api/leases", {
            "unit_id": unit, "tenant_profile_id": tenant, "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00"}))["id"]
        people[person] = tenants[tenant] = leases[lease] = (first, last)

    assert await _listed(client_a_admin, "/api/persons", people) == PEOPLE
    assert await _listed(client_a_admin, "/api/tenant-profiles", tenants) == PEOPLE
    assert await _listed(client_a_admin, "/api/leases", leases) == PEOPLE


@pytest.mark.asyncio
async def test_units_of_the_whole_organization_come_in_natural_order(client_a_admin):
    home = await _property(client_a_admin)
    units = {(await _post(client_a_admin, "/api/units", {
        "property_id": home, "number": number, "usage_type": "WOHNUNG"}))["id"]: number
        for number in ("10", "2", "1")}

    assert await _listed(client_a_admin, "/api/units", units) == ["1", "2", "10"]


@pytest.mark.asyncio
async def test_units_of_the_reserve_correction_come_in_natural_order(client_a_admin, seed_data):
    world = await reserve_world(client_a_admin, seed_data)
    units = {(await _post(client_a_admin, "/api/units", {
        "property_id": world["property"], "number": number, "usage_type": "WOHNUNG"}))["id"]: number
        for number in ("110", "102", "21")}

    options = (await ledger_of(client_a_admin, world["run"]))["contribution_headroom"]
    assert [units[row["unit_id"]] for row in options if row["unit_id"] in units] == ["21", "102", "110"]


@pytest.mark.asyncio
async def test_lease_lists_of_the_payment_views_follow_the_tenants_names(client_a_admin):
    home = await _property(client_a_admin)
    leases = {}
    for number, name in enumerate(MIXED, 1):
        person = (await _post(client_a_admin, "/api/persons", {"last_name": name}))["id"]
        profile = (await _post(client_a_admin, "/api/tenant-profiles", {"person_id": person}))["id"]
        unit = (await _post(client_a_admin, "/api/units", {
            "property_id": home, "number": str(number), "usage_type": "WOHNUNG"}))["id"]
        lease = (await _post(client_a_admin, "/api/leases", {
            "unit_id": unit, "tenant_profile_id": profile, "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00", "deposit": "300.00"}))["id"]
        leases[lease] = name

    year = {"period_start": "2026-01-01", "period_end": "2026-12-31"}
    for path, params in (("/api/payments/deposits", {}), ("/api/payments/open-items", year)):
        response = await client_a_admin.get(path, params=params)
        assert response.status_code == 200, response.text
        rows = response.json()
        assert [leases[row["lease_agreement_id"]] for row in rows if row["lease_agreement_id"] in leases] == SORTED, path


@pytest.mark.asyncio
async def test_owners_and_mail_recipients_are_ordered_by_name(client_a_admin, rent_db, seed_data):  # noqa: F811
    people = {}
    for name in MIXED:
        people[uuid.UUID((await _post(client_a_admin, "/api/persons", {"last_name": name}))["id"])] = name
    owners = {uuid.UUID((await _post(client_a_admin, "/api/owner-profiles", {"person_id": str(person)}))["id"]): name
              for person, name in people.items()}
    org = seed_data["org_a_id"]

    found = await OwnerProfileRepository(rent_db, org).ids_in_name_order(list(owners))
    assert [owners[owner] for owner in found] == SORTED

    rows = (await rent_db.scalars(select(Person).where(Person.id.in_(people)))).all()
    ordered = await PersonRepository(rent_db, org).in_name_order(rows)
    assert [people[person.id] for person in ordered] == SORTED
