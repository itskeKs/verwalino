"""The retention end of a statement's link to its resolution follows the day of the resolution (issue #1038, revision 0235).

A finalized WEG annual statement is linked once to the adopted resolution that resolved its Abrechnungsspitze
(`settlement_run_resolution`, #900); the link stores the frozen day of the resolution, `resolution_date`, and no other date. A
retained record is kept to the end of the eighth year after the year of its relevant date (ADR-0012), so the link is kept to the end
of the year of its resolution plus eight years, and the statement, the resolution and the meeting it requires are kept at least as
long by the dependency rule of the plan. A statement of the current engine also freezes the owners of each unit on the day of the
resolution with the link (`settlement_run_recipient`, #901), rows without any date of their own: they are kept as long as their
link. Up to revision 0234 `retention_base_until` did not read `resolution_date` and the recipients had no date to read, so link and
recipients took the year of the day the plan was read.

Hand figures (eight years after the end of the year of the date):
* resolution of 20.04.2027: link to 31.12.2035; statement 2026 (own end 31.12.2034) and statement 2025 (own end 31.12.2033) raised to
  31.12.2035; resolution and meeting made on 01.12.2026 (own end 31.12.2034) raised to 31.12.2035;
* resolution of 20.04.2019: link to 31.12.2027; statement 2018 (own end 31.12.2026) raised to 31.12.2027; resolution and meeting made
  on 20.04.2019 (own end 31.12.2027);
* resolution of 12.05.2021 in another organization: link, statement 2020 (own end 31.12.2028), resolution and meeting to 31.12.2029;
* statement 2020 of the current engine resolved on 20.04.2021: link and its frozen recipient to 31.12.2029.
Every end is the same whatever day the plan is read; the plan of a day in 2026 gave each link 31.12.2034 before the change.

The rows are written in SQL by the migrator in a transaction that is rolled back, or, for the deletion preview and the erasure, in
the organization of the erasure tests.
"""
from __future__ import annotations

import importlib
import json
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from tests.conftest import MIGRATOR_SYNC_URL
# The world of the erasure tests: two organizations with an administrator each, and a local document store for the erasure.
from tests.test_organization_deletion import (  # noqa: F401
    isolate_erasure_decisions as isolate_erasure_decisions, reserve_erasure_db as reserve_erasure_db, rent_world as rent_world)
from tests.test_organization_export import export_store as export_store  # noqa: F401
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as base_rent_world  # noqa: F401
from tests.test_retention_german_time_migration import shape

MODULE = "migrations.versions.0235_retention_resolution_date"
SIGNATURES = ("retention_base_until(jsonb)", "retention_source_until(text,jsonb)")
LINKED = ("settlement_run_resolution", "settlement_run", "resolution", "owners_meeting")
END_2035, END_2027, END_2029 = date(2035, 12, 31), date(2027, 12, 31), date(2029, 12, 31)
# A meeting of 20.04.2027 whose invitation and resolutions were prepared on 01.12.2026, resolving the statements 2026 and 2025
# (the year of the resolution and the two years before it); a meeting of 20.04.2019 resolving the statement 2018.
MEETINGS = {"2027": (date(2027, 4, 20), datetime(2026, 12, 1, 9, tzinfo=timezone.utc)),
            "2019": (date(2019, 4, 20), datetime(2019, 4, 20, 16, tzinfo=timezone.utc))}
STATEMENTS = {"2026": ("2027", 2026, datetime(2027, 3, 15, 11, tzinfo=timezone.utc)),
              "2025": ("2027", 2025, datetime(2026, 3, 15, 11, tzinfo=timezone.utc)),
              "2018": ("2019", 2018, datetime(2019, 3, 15, 11, tzinfo=timezone.utc))}
OTHER_MEETINGS = {"2021": (date(2021, 5, 12), datetime(2021, 5, 12, 16, tzinfo=timezone.utc))}
OTHER_STATEMENTS = {"2020": ("2021", 2020, datetime(2021, 3, 15, 11, tzinfo=timezone.utc))}
MANY = 300
VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def corpus(org, meetings, statements):
    """The statements that write a held meeting in a WEG property of its own per entry of `meetings` (day, made at) and, per entry
    of `statements` (meeting, year, finalized at), a finalized annual statement of that year in the meeting's property, an adopted
    resolution of that meeting made with the meeting, and the link of the two; and the ids of what they write."""
    ids, sql = {}, []
    for name, (day, made) in meetings.items():
        ids["property", name], ids["owners_meeting", name] = uuid.uuid4(), uuid.uuid4()
        sql += [("INSERT INTO property(id,organization_id,name,management_type) VALUES (:id,:org,'WEG Beschlussweg','WEG')",
                 {"id": ids["property", name], "org": org}),
                ("""INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status,created_at)
                    VALUES (:id,:org,:property,:day,'Gemeinschaftsraum','ORDENTLICH','HELD',:made)""",
                 {"id": ids["owners_meeting", name], "org": org, "property": ids["property", name], "day": day, "made": made})]
    for name, (meeting, year, finalized) in statements.items():
        ids["settlement_run", name], ids["resolution", name] = uuid.uuid4(), uuid.uuid4()
        sql += [("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,engine_version,
                      advance_payments_source,finalized_at,created_at)
                    VALUES (:id,:org,:property,'WEG_JAHRESABRECHNUNG',make_date(:year,1,1),make_date(:year,12,31),'finalized',
                      'm4.0.0','MANUAL',:finalized,:finalized)""",
                 {"id": ids["settlement_run", name], "org": org, "property": ids["property", meeting], "year": year,
                  "finalized": finalized}),
                ("""INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result,created_at)
                    VALUES (:id,:org,:meeting,:wording,1,0,0,'ANGENOMMEN',:made)""",
                 {"id": ids["resolution", name], "org": org, "meeting": ids["owners_meeting", meeting],
                  "wording": f"Die Jahresabrechnung {year} wird beschlossen.", "made": meetings[meeting][1]}),
                # The guard of the link (0214) admits a row of the signed-in organization only and sets its day itself.
                ("SELECT set_config('app.current_org_id',:org,true)", {"org": str(org)}),
                ("INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id) VALUES (:run,:org,:resolution)",
                 {"run": ids["settlement_run", name], "org": org, "resolution": ids["resolution", name]})]
        ids["rows", name] = {"settlement_run_resolution": ids["settlement_run", name], "settlement_run": ids["settlement_run", name],
                             "resolution": ids["resolution", name], "owners_meeting": ids["owners_meeting", meeting]}
    return sql, ids


@contextmanager
def migrator():
    """A transaction of the migrator; it is rolled back."""
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL row_security=off"))
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def organization(connection, meetings, statements):
    org = uuid.uuid4()
    connection.execute(text("INSERT INTO organization(id,name) VALUES (:id,'Resolution retention synthetic')"), {"id": org})
    sql, ids = corpus(org, meetings, statements)
    for statement, params in sql:
        connection.execute(text(statement), params)
    return org, ids


def plan(connection, org):
    """Each row of the organization's plan: (entity, id of the row) -> retention end; a link's id is its statement's."""
    rows = connection.execute(text("SELECT entity,identity,retention_until FROM organization_retention_plan(CAST(:org AS uuid))"),
                              {"org": str(org)}).all()
    return {(entity, identity.get("id") or identity.get("settlement_run_id")): until for entity, identity, until in rows}


def ends(rows, ids, names):
    """The ends of the link, the statement, the resolution and the meeting of each statement in `names`."""
    return {name: tuple(rows.get((entity, str(ids["rows", name][entity]))) for entity in LINKED) for name in names}


def base_until(connection, item):
    return connection.scalar(text("SELECT public.retention_base_until(CAST(:item AS jsonb))"), {"item": json.dumps(item)})


# ---------------------------------------------------------------------------
# The end of one row: the resolution date, after every date that already decided an end
# ---------------------------------------------------------------------------
def test_a_row_whose_only_date_is_its_resolution_date_is_kept_eight_years_after_that_year():
    with migrator() as connection:
        assert base_until(connection, {"resolution_date": "2027-04-20"}) == END_2035
        assert base_until(connection, {"resolution_date": "2019-04-20"}) == END_2027
        assert base_until(connection, {"resolution_date": "2027-12-31"}) == END_2035


def test_a_missing_or_empty_resolution_date_falls_back_to_today_as_before():
    with migrator() as connection:
        today = base_until(connection, {})
        assert base_until(connection, {"resolution_date": None}) == today
        assert base_until(connection, {"resolution_date": ""}) == today


@pytest.mark.parametrize("item,until", [
    # A Beschluss-Sammlung entry of a meeting of 20.12.2026 entered on 05.01.2027 keeps the end of its entry, not one year less.
    ({"created_at": "2027-01-05T09:00:00+01:00", "resolution_date": "2026-12-20"}, END_2035),
    ({"registered_at": "2027-01-05T09:00:00+01:00", "resolution_date": "2026-12-20"}, END_2035),
    ({"period_end": "2026-12-31", "resolution_date": "2027-04-20"}, date(2034, 12, 31)),
    ({"value_date": "2024-05-02", "resolution_date": "2027-04-20"}, date(2032, 12, 31)),
    ({"retention_until": "2040-06-30", "resolution_date": "2027-04-20"}, date(2040, 6, 30)),
], ids=["created-at", "registered-at", "period-end", "value-date", "stored-end"])
def test_a_row_with_an_earlier_date_keeps_the_end_it_had(item, until):
    with migrator() as connection:
        assert base_until(connection, item) == until


# ---------------------------------------------------------------------------
# The plan: the link, and the statement, resolution and meeting it requires
# ---------------------------------------------------------------------------
def test_the_link_is_kept_to_the_end_of_the_eighth_year_after_its_resolution_and_what_it_requires_follows():
    with migrator() as connection:
        org, ids = organization(connection, MEETINGS, STATEMENTS)
        rows = plan(connection, org)
        # (link, statement, resolution, meeting)
        assert ends(rows, ids, STATEMENTS) == {
            "2026": (END_2035, END_2035, END_2035, END_2035),
            "2025": (END_2035, END_2035, END_2035, END_2035),
            "2018": (END_2027, END_2027, END_2027, END_2027),
        }
        # The guard froze the day of the meeting in each link; the end is read from it.
        assert dict(connection.execute(text("SELECT settlement_run_id,resolution_date FROM settlement_run_resolution "
                                            "WHERE organization_id=:org"), {"org": org}).all()) == {
            ids["settlement_run", "2026"]: date(2027, 4, 20), ids["settlement_run", "2025"]: date(2027, 4, 20),
            ids["settlement_run", "2018"]: date(2019, 4, 20)}


def test_another_organization_has_its_own_ends_and_none_of_its_rows_is_in_the_plan():
    with migrator() as connection:
        org, ids = organization(connection, MEETINGS, STATEMENTS)
        other, other_ids = organization(connection, OTHER_MEETINGS, OTHER_STATEMENTS)
        rows, other_rows = plan(connection, org), plan(connection, other)
        assert ends(other_rows, other_ids, OTHER_STATEMENTS) == {"2020": (END_2029, END_2029, END_2029, END_2029)}
        assert ends(rows, ids, STATEMENTS)["2026"] == (END_2035,) * 4
        assert not rows.keys() & other_rows.keys()
        assert {key[1] for key in rows if key[0] == "settlement_run_resolution"} == {str(ids["settlement_run", n]) for n in STATEMENTS}


def test_the_plan_of_many_linked_statements_ends_inside_the_bound_with_the_same_end_for_each():
    meetings = {f"m{n}": MEETINGS["2027"] for n in range(MANY)}
    statements = {f"s{n}": (f"m{n}", 2026, STATEMENTS["2026"][2]) for n in range(MANY)}
    with migrator() as connection:
        org, ids = organization(connection, meetings, statements)
        # The plan of 17 WEG units over four years takes about 4 s (#296); this one has 300 statements, resolutions and meetings.
        connection.execute(text("SET LOCAL statement_timeout='30s'"))
        rows = plan(connection, org)
        for entity in LINKED:
            assert sorted(until for (kind, _), until in rows.items() if kind == entity) == [END_2035] * MANY, entity


# ---------------------------------------------------------------------------
# The deletion preview and the erasure read the same ends
# ---------------------------------------------------------------------------
async def test_the_deletion_preview_and_the_erasure_keep_the_link_and_what_it_requires_to_the_same_end(
        rent_world, reserve_erasure_db):
    from app.services.organization_deletion_service import run_deletion
    db, w = reserve_erasure_db, rent_world
    sql, ids = corpus(w["org"], {"2027": MEETINGS["2027"]}, {"2026": STATEMENTS["2026"]})
    for statement, params in sql:
        await db.execute(text(statement), params)
    await db.commit()
    async with api_client(w) as api:
        preview = await api.post("/api/organizations/deletion")
        assert preview.status_code == 200, preview.text
        retained = preview.json()["retention"]["retained"]
        assert {entity: (retained[entity]["count"], retained[entity]["until"]) for entity in LINKED} == {
            entity: (1, "2035-12-31") for entity in LINKED}
        confirmed = await api.post("/api/organizations/deletion/confirm", json={"organization_name": "T23 synthetic"})
        assert confirmed.status_code == 200, confirmed.text
    await db.rollback()
    async with db.begin():
        assert await run_deletion(db, w["org"], now=datetime.now(timezone.utc) + timedelta(days=8))
    stored = (await db.scalar(text("SELECT retention FROM organization_deletion WHERE organization_id=:org"), w))["retained"]
    assert {entity: [item["until"] for item in stored[entity]] for entity in LINKED} == {entity: ["2035-12-31"] for entity in LINKED}
    # The link outlives the erasure as it was written.
    assert (await db.execute(text("SELECT resolution_id,resolution_date FROM settlement_run_resolution WHERE settlement_run_id=:run"),
                             {"run": ids["settlement_run", "2026"]})).one() == (ids["resolution", "2026"], date(2027, 4, 20))
    await db.rollback()


# ---------------------------------------------------------------------------
# The owners of the day of the resolution, frozen with the link, are kept as long as the link
# ---------------------------------------------------------------------------
async def test_the_owners_frozen_with_the_link_are_kept_as_long_as_the_link_and_not_to_the_year_of_reading(rent_world, rent_db):
    """A statement of the current engine freezes the owners of each unit on the day of the resolution with its link (#901), in
    `settlement_run_recipient`, which has no date of its own. The statement 2020 is resolved on 20.04.2021: link and recipient are
    kept to 31.12.2029. With the resolution date alone the recipient took the year of reading and raised its link to it."""
    from tests.test_m4_weg import _finalize_single_run, _single_unit_weg
    from tests.test_weg_statement_resolution import _link, _meeting, _resolution
    w = rent_world
    async with api_client(w) as api:
        weg = await _single_unit_weg(api, None, period_start="2020-01-01", period_end="2020-12-31", plan_year=2020)
        run = (await _finalize_single_run(api, weg, [weg["anna"]]))["id"]
        resolution = await _resolution(api, await _meeting(api, weg["property"], "2021-04-20"),
                                       wording="Die Jahresabrechnung 2020 wird beschlossen.")
        linked = await _link(api, run, resolution)
        assert linked.status_code == 200, linked.text
        assert linked.json()["resolution_date"] == "2021-04-20"
    assert await rent_db.scalar(text("SELECT count(*) FROM settlement_run_recipient WHERE settlement_run_id=:run"), {"run": run}) == 1
    await rent_db.rollback()
    frozen = ("settlement_run_resolution", "settlement_run_recipient")
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        ends_now = {kind: until for (kind, key), until in plan(connection, w["org"]).items() if key == run and kind in frozen}
        assert ends_now == {kind: END_2029 for kind in frozen}
        # The resolution date alone (the revision without its recipient piece) leaves both to the year of reading.
        migration.downgrade()
        base = migration.CHANGES["retention_base_until(jsonb)"]
        definition = connection.scalar(text("SELECT pg_get_functiondef('public.retention_base_until(jsonb)'::regprocedure)"))
        connection.execute(text(migration.patched(definition, *base)))
        reading = base_until(connection, {})
        assert reading > END_2029
        assert {kind: until for (kind, key), until in plan(connection, w["org"]).items() if key == run and kind in frozen} == {
            kind: reading for kind in frozen}


# ---------------------------------------------------------------------------
# Revision 0235: one piece in each of two functions, and a downgrade that gives the texts of 0234 back
# ---------------------------------------------------------------------------
class Rehearsal:
    """A connection of the migrator with the revision's operations, inside a transaction that is rolled back."""

    def __enter__(self):
        self.engine = create_engine(MIGRATOR_SYNC_URL)
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        self.operations = Operations.context(MigrationContext.configure(self.connection))
        self.operations.__enter__()
        self.migration = importlib.import_module(MODULE)
        self.connection.execute(text("SET LOCAL row_security=off"))
        return self

    def __exit__(self, *exc):
        self.operations.__exit__(*exc)
        self.transaction.rollback()
        self.connection.close()
        self.engine.dispose()


def functions(connection):
    """The text and the attributes of each patched function, as the database holds them."""
    return {signature: tuple(connection.execute(text(
        "SELECT p.prosrc,p.prosecdef,p.provolatile,p.proconfig,p.proacl::text,p.proowner::regrole::text "
        "FROM pg_proc p WHERE p.oid=CAST(:signature AS regprocedure)"), {"signature": f"public.{signature}"}).one())
        for signature in SIGNATURES}


def written_by_0160(name, arguments):
    """The body of a function as revision 0160 wrote it."""
    source = (VERSIONS / "0160_shared_retention_deadlines.py").read_text(encoding="utf-8")
    return re.search(rf"CREATE FUNCTION public\.{name}\({re.escape(arguments)}\).*?AS \$\$(.*?)\$\$;", source, re.DOTALL).group(1)


def evidence(connection):
    return connection.scalar(text("""SELECT md5(COALESCE(string_agg(row,',' ORDER BY row),'')) FROM (
        SELECT to_jsonb(t)::text AS row FROM settlement_run_resolution t
        UNION ALL SELECT to_jsonb(t)::text FROM settlement_run_recipient t) rows"""))


def test_the_revision_patches_two_pieces_and_the_downgrade_restores_the_texts_of_0234():
    german_time = importlib.import_module("migrations.versions.0232_retention_german_time")
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        head = functions(connection)
        assert ("(NULLIF(item->>'registered_at','')::timestamptz AT TIME ZONE 'Europe/Berlin')::date,"
                "NULLIF(item->>'resolution_date','')::date,(now() AT TIME ZONE 'Europe/Berlin')::date))::integer+8"
                ) in head["retention_base_until(jsonb)"][0]
        assert head["retention_source_until(text,jsonb)"][0].count("entity_type='settlement_run_recipient'") == 1
        migration.downgrade()
        parent = functions(connection)
        # Owner, SECURITY DEFINER, STABLE, the pinned settings and the grants are as before.
        assert {signature: values[1:] for signature, values in parent.items()} == {
            signature: values[1:] for signature, values in head.items()}
        # The texts of 0234: 0160's with the German-time pieces of 0232, and 0160's with the asset report of 0162, byte for byte.
        base = written_by_0160("retention_base_until", "item jsonb")
        for before, after, _ in german_time.CHANGES["retention_base_until(jsonb)"]:
            base = base.replace(before, after)
        assert parent["retention_base_until(jsonb)"][0] == base
        source = written_by_0160("retention_source_until", "entity_type text,item jsonb").replace(
            "item->>'run_type'='BK_MIETER'", "item->>'run_type' IN ('BK_MIETER','VERMOEGENSBERICHT')")
        assert parent["retention_source_until(text,jsonb)"][0] == source
        migration.upgrade()
        assert functions(connection) == head
        migration.downgrade()
        assert functions(connection) == parent


def test_the_downgrade_gives_back_the_year_of_the_day_of_reading_and_the_upgrade_the_year_of_the_resolution():
    item = {"resolution_date": "2027-04-20"}
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        assert base_until(connection, item) == END_2035
        migration.downgrade()
        assert base_until(connection, item) == base_until(connection, {})
        migration.upgrade()
        assert base_until(connection, item) == END_2035


def test_the_revision_rewrites_no_row_and_adds_no_object():
    """Neither the link nor a recipient stores an end, so no row changes; no table, trigger, policy or function is added and the
    retention catalog of 0147 is the one before."""
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        organization(connection, MEETINGS, STATEMENTS)
        rows, objects = evidence(connection), shape(connection)
        migration.downgrade()
        assert (evidence(connection), shape(connection)) == (rows, objects)
        migration.upgrade()
        assert (evidence(connection), shape(connection)) == (rows, objects)


@pytest.mark.parametrize("signature,before,after", [
    ("retention_base_until(jsonb)", "(now() AT TIME ZONE 'Europe/Berlin')", "(statement_timestamp() AT TIME ZONE 'Europe/Berlin')"),
    ("retention_source_until(text,jsonb)", "ELSIF entity_type='economic_plan_line'", "ELSIF entity_type IN ('economic_plan_line')"),
], ids=["base", "source"])
def test_the_revision_stops_when_a_function_is_not_the_text_it_expects(signature, before, after):
    with Rehearsal() as rehearsal:
        connection, migration = rehearsal.connection, rehearsal.migration
        # Applied twice, a piece would be inserted twice.
        with pytest.raises(AssertionError):
            migration.upgrade()
        migration.downgrade()
        changed = connection.scalar(text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
                                    {"signature": f"public.{signature}"})
        assert changed.count(before) == 1
        connection.execute(text(changed.replace(before, after)))
        with pytest.raises(AssertionError):
            migration.upgrade()
