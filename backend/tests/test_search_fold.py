"""The search of the paged lists and pickers is generous with umlauts, ß, accents and capitals (#1401, #1538)."""
import time
import uuid

import pytest

from app.core.tenant import AuthContext
from app.models.person import Person
from app.repositories.pagination import PageQuery, page_rows

pytestmark = pytest.mark.asyncio

LAST_NAMES = ["Ärmel", "Armbruster", "Oswaldstraße", "Strasse", "Straße", "Müller", "Muller", "Mueller", "Bauer", "Baum",
              "André", "Yılmaz", "100% Haus", "1000 Haus", "Haus_7", "Haus 7", "Haus\\8",
              "Bo\u0308hm"]  # stored as o and a combining diaeresis

# What is typed, and which of the last names above it finds.
SEARCHES = {
    "armel": {"Ärmel"},
    "aermel": {"Ärmel"},
    "ärmel": {"Ärmel"},
    "ÄRMEL": {"Ärmel"},
    "strasse": {"Oswaldstraße", "Strasse", "Straße"},
    "STRAẞE": {"Oswaldstraße", "Strasse", "Straße"},
    "straße": {"Oswaldstraße", "Strasse", "Straße"},
    "muller": {"Müller", "Muller"},
    "mueller": {"Müller", "Mueller"},
    "müller": {"Müller", "Muller", "Mueller"},
    "Mu\u0308ller": {"Müller", "Muller", "Mueller"},  # typed as u and a combining diaeresis
    "andre": {"André"},
    "yilmaz": {"Yılmaz"},
    "bohm": {"Bo\u0308hm"},
    "Böhm": {"Bo\u0308hm"},
    "baue": {"Bauer"},  # a pair of letters is never read as one: not „Baum“
    "%": {"100% Haus"},
    "0%": {"100% Haus"},
    "_": {"Haus_7"},
    "\\": {"Haus\\8"},
    "m_ller": set(),
}


async def _create(client, collection, body):
    response = await client.post(f"/api/{collection}", json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _search(client, collection, typed, ids, limit=200):
    """The ids among `ids` that the search returns, in the order of its pages."""
    found, cursor = [], None
    while True:
        params = {"q": typed, "limit": limit} | ({"cursor": cursor} if cursor else {})
        response = await client.get(f"/api/{collection}/page", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        found += [row["id"] for row in page["items"] if row["id"] in ids]
        cursor = page["next_cursor"]
        if not cursor:
            return found


async def test_person_search_is_generous_with_umlauts_sharp_s_accents_and_capitals(client_a_admin):
    names = {await _create(client_a_admin, "persons", {"first_name": "", "last_name": name}): name for name in LAST_NAMES}
    found = {typed: {names[i] for i in await _search(client_a_admin, "persons", typed, names)} for typed in SEARCHES}
    assert found == SEARCHES


async def test_person_search_reads_first_and_company_names_the_same_way(client_a_admin):
    ids = [await _create(client_a_admin, "persons", body) for body in (
        {"first_name": "Jürgen", "last_name": "Vogt"},
        {"first_name": "Kai", "last_name": "Lang", "company_name": "Jäger Straßenbau GmbH"},
    )]
    for typed, expected in (("juergen", ids[:1]), ("jurgen", ids[:1]), ("jaeger strassen", ids[1:]), ("jager", ids[1:])):
        assert await _search(client_a_admin, "persons", typed, ids) == expected, typed


async def test_property_search_is_generous_in_name_street_and_city(client_a_admin):
    created = await _create(client_a_admin, "properties", {
        "name": "Ärztehaus am Tor", "street": "Oswaldstraße 4", "city": "Görlitz", "management_type": "MIET"})
    for typed in ("arztehaus", "aerztehaus", "ÄRZTE", "strasse 4", "oswaldstr", "gorlitz", "goerlitz", "Görlitz"):
        assert await _search(client_a_admin, "properties", typed, {created}) == [created], typed
    assert await _search(client_a_admin, "properties", "gurlitz", {created}) == []


async def test_owner_picker_searches_the_joined_person_the_same_way(client_a_admin):
    person = await _create(client_a_admin, "persons", {"first_name": "Zoë", "last_name": "Groß-Müller"})
    owner = await _create(client_a_admin, "owner-profiles", {"person_id": person})
    for typed in ("gross-mueller", "gross-muller", "zoe"):
        assert await _search(client_a_admin, "owner-profiles", typed, {owner}) == [owner], typed


async def test_folded_search_keeps_the_page_order_and_continues_over_pages(client_a_admin):
    ids = {await _create(client_a_admin, "persons", {"first_name": first, "last_name": last}) for first, last in (
        ("Anna", "Pagemüller"), ("Berta", "Pagemuller"), ("Clara", "Pagemüller"), ("Dora", "Pagemüller"))}
    everyone = await _search(client_a_admin, "persons", "", ids)
    assert await _search(client_a_admin, "persons", "pagemuller", ids, limit=2) == everyone
    assert len(everyone) == 4


async def test_search_over_3000_people_stays_fast(migrator_session, seed_data):
    auth = AuthContext(seed_data["user_a_admin_id"], seed_data["org_a_id"], "OWNER_ADMIN")
    marker = uuid.uuid4().hex
    savepoint = await migrator_session.begin_nested()
    migrator_session.add_all(Person(
        organization_id=auth.organization_id, first_name=f"Jürgen Maximilian {index:04}",
        last_name="Schäfer-Weißenböck", company_name=f"Großhändler Straßenbaugesellschaft {marker}",
    ) for index in range(3000))
    await migrator_session.flush()
    columns = [Person.first_name, Person.last_name, Person.company_name]
    # The last one matches nobody, so every row is compared in every column and both spellings.
    for typed, rows_found in (("weissenboeck", 50), (marker, 50), ("strassenbau", 50), (f"xyz{marker}", 0)):
        started = time.perf_counter()
        rows, _ = await page_rows(migrator_session, auth, Person, Person.last_name, columns, PageQuery(50, typed, None))
        elapsed = time.perf_counter() - started
        print(f"search over 3000 people, {typed[:12]!r}: {elapsed * 1000:.0f} ms")
        assert len(rows) == rows_found, typed
        assert elapsed < 2, (typed, elapsed)
    await savepoint.rollback()
