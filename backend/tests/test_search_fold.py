"""The search of the paged lists and pickers is generous with umlauts, ß, accents and capitals (#1401, #1538)."""
import random
import time
import uuid

import pytest
import sqlalchemy as sa

from app.core.db import set_tenant_context
from app.core.tenant import AuthContext
from app.models.person import Person
from app.repositories.pagination import PageQuery, page_rows
from app.repositories.search_fold import _folded, fold

pytestmark = pytest.mark.asyncio

LAST_NAMES = ["Ärmel", "Armbruster", "Oswaldstraße", "Strasse", "Straße", "Müller", "Muller", "Mueller", "Bauer", "Baum",
              "André", "Yılmaz", "100% Haus", "1000 Haus", "Haus_7", "Haus 7", "Haus\\8",
              "Bo\u0308hm",  # stored as o and a combining diaeresis
              "ΝΙΚΟΣ"]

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
    "boehm": {"Bo\u0308hm"},
    "Böhm": {"Bo\u0308hm"},
    "σ": {"ΝΙΚΟΣ"},  # lower() writes another sigma at the end of a word
    "\u0301": set(),  # nothing but an accent is nothing to search for, not everything
    "baue": {"Bauer"},  # a pair of letters is never read as one: not „Baum“
    "%": {"100% Haus"},
    "0%": {"100% Haus"},
    "_": {"Haus_7"},
    "\\": {"Haus\\8"},
    "m_ller": set(),
}


# Of these the random texts are made: plain and composed letters, the two characters a decomposed letter consists of, and
# the ones the fold or Unicode treats specially.
PIECES = [*"aouAOUemln 1-.%_\\", "ä", "ö", "ü", "Ä", "Ö", "Ü", "é", "ǟ", "й", "\u0308", "\u0301", "\u0327",
          "a\u0308", "o\u0308", "u\u0308", "A\u0308", "O\u0308", "U\u0308", "ß", "ẞ", "ø", "Ł", "đ", "ı", "İ",
          "Σ", "σ", "ς", "\u212a", "\u212b", "\u2126", "ﬁ", "각", "\u1100\u1161"]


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


async def test_a_column_is_folded_exactly_as_the_typed_text(migrator_session):
    pick = random.Random(1538)  # the same texts on every run
    texts = ["".join(pick.choices(PIECES, k=pick.randint(1, 8))) for _ in range(500)]
    samples = sa.values(sa.column("value", sa.String), name="samples").data([(text,) for text in texts])
    rows = await migrator_session.execute(
        sa.select(samples.c.value, _folded(samples.c.value, False), _folded(samples.c.value, True)))
    differing = {value: (plain, spelled) for value, plain, spelled in rows
                 if (plain, spelled) != (fold(value), fold(value, True))}
    assert not differing


async def test_search_over_3000_people_stays_fast(app_rw_session, seed_data):
    auth = AuthContext(seed_data["user_a_admin_id"], seed_data["org_a_id"], "OWNER_ADMIN")
    # As a request reads: the application's role under row security, with the two settings of the request.
    await set_tenant_context(app_rw_session, auth.organization_id)
    await app_rw_session.execute(sa.text("SELECT set_config('app.current_user_id', :actor, true)"),
                                 {"actor": str(auth.user_id)})
    marker = uuid.uuid4().hex
    savepoint = await app_rw_session.begin_nested()
    app_rw_session.add_all(Person(
        organization_id=auth.organization_id, first_name=f"Jürgen Maximilian {index:04}",
        last_name="Schäfer-Weißenböck", company_name=f"Großhändler Straßenbaugesellschaft {marker}",
    ) for index in range(3000))
    await app_rw_session.flush()
    columns = [Person.first_name, Person.last_name, Person.company_name]
    # The last one matches nobody, so every row is compared in every column and both spellings.
    for typed, rows_found in (("weissenboeck", 50), (marker, 50), ("strassenbau", 50), (f"xyz{marker}", 0)):
        started = time.perf_counter()
        rows, _ = await page_rows(app_rw_session, auth, Person, Person.last_name, columns, PageQuery(50, typed, None))
        elapsed = time.perf_counter() - started
        print(f"search over 3000 people, {typed[:12]!r}: {elapsed * 1000:.0f} ms")
        assert len(rows) == rows_found, typed
        assert elapsed < 2, (typed, elapsed)
    await savepoint.rollback()
