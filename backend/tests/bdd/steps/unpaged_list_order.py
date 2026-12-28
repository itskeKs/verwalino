import uuid

from pytest_bdd import given, parsers, then, when

PATHS = {
    "persons": "/api/persons",
    "tenant profiles": "/api/tenant-profiles",
    "owner profiles": "/api/owner-profiles",
    "vendors": "/api/vendors",
    "leases": "/api/leases",
}


def _create(world, path, body):
    response = world.act("POST", path, json=body)
    assert response.status_code == 201, world.describe_response()
    return response.json()["id"]


@given(parsers.parse('the manager has people named "{names}" with their roles'))
def create_people(world, names):
    people = {}
    for name in names.split(", "):
        # „Firma (Nachname Vorname)“ is a company with its contact.
        company, contact = name.rstrip(")").split(" (") if "(" in name else (None, name)
        last, first = contact.split(" ")
        person = _create(world, PATHS["persons"], {"first_name": first, "last_name": last, "company_name": company})
        people[name] = {"persons": person, **{role: _create(world, PATHS[role], {"person_id": person})
                                              for role in ("tenant profiles", "owner profiles", "vendors")}}
    world.data["people"] = people


@given("each of them rents a unit of one property")
def rent_units(world):
    home = _create(world, "/api/properties", {"name": f"Haus {uuid.uuid4().hex}", "management_type": "MIET"})
    for number, ids in enumerate(world.data["people"].values(), 1):
        unit = _create(world, "/api/units", {"property_id": home, "number": str(number), "usage_type": "WOHNUNG"})
        ids["leases"] = _create(world, PATHS["leases"], {
            "unit_id": unit, "tenant_profile_id": ids["tenant profiles"], "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00"})


@when(parsers.parse("the manager reads the {listing} twice"))
def read_twice(world, listing):
    wanted = {ids[listing]: name for name, ids in world.data["people"].items()}
    reads = []
    for _ in range(2):
        response = world.act("GET", PATHS[listing])
        assert response.status_code == 200, world.describe_response()
        reads.append([wanted[row["id"]] for row in response.json() if row["id"] in wanted])
    world.data["reads"] = reads


@then(parsers.parse('both times those people come as "{names}"'))
def check_order(world, names):
    assert world.data["reads"] == [names.split(", ")] * 2
