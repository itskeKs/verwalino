"""The SQL that works out a retention end decides the year and the day in German time (issue #1209, owner decision on #749).

The owner decided on 2026-12-01 that German time decides every booking year and every end of a retention period. The Python of
that decision is `app.engine.booking_day`; here it is the SQL that the retention rests on:

* `retention_base_until(item)` takes the year of a retained row without a business date from its `created_at` or
  `registered_at`, so a row stamped on 01.01. between 00:00 and 01:00 German time (which is still 31.12. in UTC) is retained to the
  end of the new year plus eight years, and a row without any date takes the German day of today;
* `organization_deletion_preview` counts the persons whose retention has not ended on the German day;
* `apply_person_privacy` refuses a person with a running lease or ownership, and one with a retention end that has not passed,
  on the German day.

The database session's time zone must not matter, so the figures are checked under zones that bracket Berlin: no clock time of
the day lets the UTC day, the day of Pago Pago (UTC-11) and the day of Kiritimati (UTC+14) all agree with the German day, so a
function that still reads `CURRENT_DATE` or `::timestamptz::date` is found whenever the test runs. Hand figures: Berlin is CET
(UTC+1) in winter, so 2026-12-31 22:59:59 UTC is 23:59:59 on 31.12.2026 and 23:00:00 UTC is 00:00:00 on 01.01.2027.
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from app.core.db import get_tenant_session
from app.engine.booking_day import booking_date, booking_year
from tests.conftest import MIGRATOR_SYNC_URL
# The world of the erasure tests: it removes the lifecycle rows that these tests make, which a whole-chain downgrade refuses to discard.
from tests.test_organization_deletion import isolate_erasure_decisions as isolate_erasure_decisions, rent_world as rent_world  # noqa: F401
from tests.test_organization_export import export_store as export_store  # noqa: F401
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as base_rent_world  # noqa: F401

ZONES = ("UTC", "Europe/Berlin", "Pacific/Pago_Pago", "Pacific/Kiritimati")
READERS = ("retention_base_until(jsonb)", "retention_source_until(text,jsonb)", "organization_retention_plan(uuid)",
           "organization_deletion_preview(uuid)", "apply_person_privacy(uuid,uuid,text)")
SESSION_DAY = re.compile(r"current_date|::\s*timestamptz\s*::\s*date|now\(\)\s*::\s*date|localtimestamp", re.IGNORECASE)


@contextmanager
def migrator(zone="UTC"):
    """A transaction of the migrator in the session time zone `zone`; it is rolled back."""
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL row_security=off"))
                connection.execute(text("SELECT set_config('TimeZone',:zone,true)"), {"zone": zone})
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def base_until(connection, item):
    return connection.scalar(text("SELECT public.retention_base_until(CAST(:item AS jsonb))"), {"item": json.dumps(item)})


# Each case: the dated fields of a retained row and the retention end the domain gives it.
CASES = [
    pytest.param({"created_at": "2026-12-31T22:59:59+00:00"}, date(2034, 12, 31), id="created-at-23:59:59-on-new-years-eve-in-berlin"),
    pytest.param({"created_at": "2026-12-31T23:00:00+00:00"}, date(2035, 12, 31), id="created-at-midnight-in-berlin"),
    pytest.param({"created_at": "2026-12-31T23:30:00+00:00"}, date(2035, 12, 31), id="created-at-half-past-midnight-in-berlin"),
    pytest.param({"created_at": "2027-01-01T00:30:00+01:00"}, date(2035, 12, 31), id="the-same-instant-written-in-berlin-time"),
    pytest.param({"created_at": "2026-12-31T18:30:00-05:00"}, date(2035, 12, 31), id="the-same-instant-written-in-new-york-time"),
    pytest.param({"created_at": "2027-12-31T22:59:59+00:00"}, date(2035, 12, 31), id="the-next-year-23:59:59-in-berlin"),
    pytest.param({"created_at": "2027-12-31T23:00:00+00:00"}, date(2036, 12, 31), id="the-next-year-midnight-in-berlin"),
    pytest.param({"registered_at": "2026-12-31T23:30:00+00:00"}, date(2035, 12, 31), id="registered-at-half-past-midnight-in-berlin"),
    pytest.param({"registered_at": "2026-12-31T22:59:59+00:00"}, date(2034, 12, 31), id="registered-at-23:59:59-in-berlin"),
    # The order of the evidence dates is unchanged: a business date beats the stamp, a stored end beats everything.
    pytest.param({"value_date": "2026-06-30", "created_at": "2026-12-31T23:30:00+00:00"}, date(2034, 12, 31), id="a-value-date-beats-the-stamp"),
    pytest.param({"period_end": "2020-12-31", "created_at": "2026-12-31T23:30:00+00:00"}, date(2028, 12, 31), id="a-period-end-beats-the-stamp"),
    pytest.param({"retention_until": "2040-05-05", "created_at": "2026-12-31T23:30:00+00:00"}, date(2040, 5, 5), id="a-stored-end-beats-all"),
]


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("item,until", CASES)
def test_the_year_of_a_stamp_is_the_german_year_in_every_session_zone(seed_data, zone, item, until):
    with migrator(zone) as connection:
        assert base_until(connection, item) == until


@pytest.mark.parametrize("zone", ZONES)
def test_a_row_without_any_date_takes_the_german_day_of_today(seed_data, zone):
    """By hand: the end is Dec 31 of the German year of this instant plus eight years. The two instants are read in one
    transaction, so they are the same instant."""
    with migrator(zone) as connection:
        instant = connection.scalar(text("SELECT now()"))
        assert instant.tzinfo is not None
        for item in ({}, {"created_at": None, "registered_at": ""}):
            assert base_until(connection, item) == date(booking_year(instant) + 8, 12, 31)


@pytest.mark.parametrize("signature", READERS)
def test_no_function_that_decides_a_retention_end_reads_the_day_of_the_session(seed_data, signature):
    """The guard of the SQL: the functions of the retention read no `CURRENT_DATE` and no `::timestamptz::date`, whose day is the
    database session's (UTC on the server) and not the German one."""
    with migrator() as connection:
        body = connection.scalar(text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": signature})
        assert not SESSION_DAY.search(body), SESSION_DAY.search(body).group(0)


@pytest.mark.parametrize("zone", ("UTC", "Pacific/Pago_Pago"))
def test_the_plan_gives_a_retained_row_without_a_business_date_the_german_year(seed_data, zone):
    """`letter_template` is retained and has no date but its stamp: 31.12.2026 23:30 UTC is 01.01.2027 00:30 in Berlin, so the row
    is kept to 2035-12-31; one second earlier is still 2026 in Berlin and ends 2034-12-31."""
    org = seed_data["org_a_id"]
    stamps = {"late": "2026-12-31 23:30:00+00", "early": "2026-12-31 22:59:59+00"}
    with migrator(zone) as connection:
        ids = {}
        for name, stamp in stamps.items():
            ids[name] = connection.scalar(text("""INSERT INTO letter_template(organization_id,name,subject,body,created_at)
                VALUES (:org,:name,'Subject','Body',CAST(:stamp AS timestamptz)) RETURNING id"""),
                {"org": org, "name": "Retention " + name, "stamp": stamp})
        plan = {row.identity["id"]: row.retention_until for row in connection.execute(text(
            "SELECT identity,retention_until FROM organization_retention_plan(:org) WHERE entity='letter_template'"), {"org": org})}
        assert plan[str(ids["late"])] == date(2035, 12, 31)
        assert plan[str(ids["early"])] == date(2034, 12, 31)


LATE = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)  # 01.01.2027 00:30 in Berlin


async def person_bound_by_a_line(api, rent_db, w, stamp):
    """A person whose only retention evidence is a settlement line without a business date, stamped `stamp`. The run of the line
    ended 2017 (retention to 2025-12-31). Returns the person and the run."""
    response = await api.post("/api/persons", json={"last_name": "Retained by a late line"})
    assert response.status_code == 201, response.text
    person = response.json()["id"]
    tenant = await api.post("/api/tenant-profiles", json={"person_id": person})
    assert tenant.status_code == 201, tenant.text
    run = await rent_db.scalar(text("""INSERT INTO settlement_run(organization_id,property_id,run_type,
        tenant_profile_id,period_start,period_end,status,engine_version)
        VALUES (:org,:property,'BK_MIETER',:tenant,'2017-01-01','2017-12-31','finalized','legacy') RETURNING id"""),
        {**w, "tenant": uuid.UUID(tenant.json()["id"])})
    await rent_db.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,created_at)
        VALUES (:org,:run,'SUBTOTAL','Retained total',99,:stamp)"""), {**w, "run": run, "stamp": stamp})
    await rent_db.commit()
    return person, run


@pytest.mark.asyncio
@pytest.mark.parametrize("stamp,until", [
    (LATE, "2035-12-31"),
    (datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc), "2035-12-31"),
    (datetime(2026, 12, 31, 22, 59, 59, tzinfo=timezone.utc), "2034-12-31")],
    ids=["half-past-midnight-in-berlin", "midnight-in-berlin", "one-second-before-midnight-in-berlin"])
async def test_a_person_bound_only_by_a_line_stamped_after_german_midnight_is_kept_to_the_end_of_the_german_year(
        rent_world, rent_db, export_store, stamp, until):
    """The user check of #1209: the only evidence that binds the person is a settlement line without a business date, stamped on
    01.01.2027 at 00:30 German time. The person is kept to 31.12.2035 and not 31.12.2034: the plan, the deletion preview, the status
    of the person and the privacy command name that day."""
    w = rent_world
    async with api_client(w) as api:
        person, run = await person_bound_by_a_line(api, rent_db, w, stamp)
        planned = (await rent_db.execute(text(
            "SELECT retention_until FROM organization_retention_plan(:org) WHERE entity='person' AND identity=CAST(:identity AS jsonb)"),
            {**w, "identity": json.dumps({"id": person})})).scalars().all()
        assert [value.isoformat() for value in planned] == [until]
        await rent_db.rollback()
        preview = await api.post("/api/organizations/deletion")
        assert preview.status_code == 200, preview.text
        assert preview.json()["retention"]["retained"]["person"]["until"] == until
        state = await api.get(f"/api/dsgvo/persons/{person}/status")
        assert state.status_code == 200, state.text
        assert state.json()["bindings"] == [{"kind": "SETTLEMENT_ADDRESSEE", "entity_type": "settlement_run",
                                             "entity_id": str(run), "retention_until": until}]
        erased = await api.post(f"/api/dsgvo/persons/{person}/request-deletion")
        assert erased.status_code == 200, erased.text
        assert erased.json()["applied"] == "RESTRICTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("run_at,kept", [
    (datetime(2035, 12, 31, 22, 59, 59, tzinfo=timezone.utc), True),
    (datetime(2035, 12, 31, 23, 0, tzinfo=timezone.utc), False)],
    ids=["last-second-of-the-last-day-in-berlin", "first-second-of-the-day-after-in-berlin"])
async def test_the_erasure_run_judges_the_end_the_plan_names_on_the_german_day(rent_world, rent_db, export_store, run_at, kept):
    """The person of the line stamped 2026-12-31 23:30 UTC is kept to 2035-12-31. By hand: 2035-12-31 22:59:59 UTC is 23:59:59 on
    31.12.2035 in Berlin, the last day of the retention, and the person is kept; one second later it is 01.01.2036 and the person is
    anonymized. Judged against the UTC year of the stamp (end 2034-12-31) the person would be anonymized at both instants."""
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    async with api_client(w) as api:
        person, _ = await person_bound_by_a_line(api, rent_db, w, LATE)
        assert (await api.post("/api/organizations/deletion")).status_code == 200
        assert (await api.post("/api/organizations/deletion/confirm", json={"organization_name": "T23 synthetic"})).status_code == 200
    await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id=:org"), w)
    await rent_db.commit()
    async with rent_db.begin():
        assert await run_deletion(rent_db, w["org"], now=run_at)
    name = await rent_db.scalar(text("SELECT last_name FROM person WHERE id=CAST(:person AS uuid)"), {"person": person})
    assert name == ("Retained by a late line" if kept else "Anonymisiert")
    await rent_db.rollback()


class Undo(Exception):
    """Ends a savepoint without keeping what the command inside it did."""


async def tenant_session_in(zone, w):
    """The runtime role as the organization's administrator, in the session time zone `zone`."""
    cm = get_tenant_session(w["org"])
    db = await cm.__aenter__()
    await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["admin"])})
    await db.execute(text("SELECT set_config('TimeZone',:zone,true)"), {"zone": zone})
    return cm, db


async def privacy_outcome(db, w, person):
    """What `apply_person_privacy` answers for an ANONYMIZE command, and nothing kept of what it did."""
    try:
        async with db.begin_nested():
            outcome = await db.scalar(text("SELECT apply_person_privacy(:org,:person,'ANONYMIZE')"), {"org": w["org"], "person": person})
            raise Undo
    except Undo:
        return outcome


@pytest.mark.asyncio
async def test_the_preview_the_privacy_command_and_the_erasure_run_name_the_same_day(rent_world, rent_db, export_store):
    """Two persons, each bound only by a booked payment whose stored retention end is a day: one ends today in Berlin and is
    still retained (the end day counts), the other ended yesterday. At any clock time, and whatever the session zone of the
    database, the preview counts one person as bound, the privacy command retains the one and anonymizes the other, and the
    erasure run of the same instant does the same."""
    from app.services.organization_deletion_service import run_deletion
    w = rent_world
    now = datetime.now(timezone.utc)
    today = booking_date(now)
    people = {}
    async with api_client(w) as api:
        bank = await api.post("/api/bank-accounts", json={"property_id": str(w["property"]), "account_type": "LAUFEND",
                                                         "label": "Retention day", "iban": "DE89370400440532013000"})
        assert bank.status_code == 201, bank.text
        for name, ends in (("kept", today), ("expired", today - timedelta(days=1))):
            person = await api.post("/api/persons", json={"last_name": f"Retention {name}"})
            assert person.status_code == 201, person.text
            tenant = await api.post("/api/tenant-profiles", json={"person_id": person.json()["id"]})
            assert tenant.status_code == 201, tenant.text
            await rent_db.execute(text("""INSERT INTO payment(id,organization_id,property_id,bank_account_id,tenant_profile_id,
                direction,amount,value_date,payment_type,status,retention_until) VALUES (gen_random_uuid(),:org,:property,
                CAST(:bank AS uuid),CAST(:tenant AS uuid),'IN',10,'2026-02-01','KALTMIETE','booked',:ends)"""),
                {**w, "bank": bank.json()["id"], "tenant": tenant.json()["id"], "ends": ends})
            await rent_db.commit()  # the next request waits for the locks of an open insert
            people[name] = uuid.UUID(person.json()["id"])
        count = await rent_db.scalar(text("SELECT count(*) FROM person WHERE organization_id=:org"), w)
        planned = {row.identity["id"]: row.retention_until for row in (await rent_db.execute(text(
            "SELECT identity,retention_until FROM organization_retention_plan(:org) WHERE entity='person'"), w)).all()}
        assert planned == {str(people["kept"]): today, str(people["expired"]): today - timedelta(days=1)}
        await rent_db.rollback()
        for zone in ZONES:
            cm, db = await tenant_session_in(zone, w)
            try:
                # The administrator's deletion request answers with the preview (0237 left app_rw no direct call); undone.
                request = await db.begin_nested()
                preview = await db.scalar(text("SELECT organization_request_deletion(:org)"), {"org": w["org"]})
                await request.rollback()
                assert preview["erased"]["person"] == count - 1, zone
                assert {name: await privacy_outcome(db, w, person) for name, person in people.items()} == {
                    "kept": "RETAINED", "expired": "ANONYMIZED"}, zone
            finally:
                await cm.__aexit__(None, None, None)
        preview = await api.post("/api/organizations/deletion")
        assert preview.status_code == 200, preview.text
        assert preview.json()["retention"]["erased"]["person"] == count - 1
        assert (await api.post("/api/organizations/deletion/confirm", json={"organization_name": "T23 synthetic"})).status_code == 200
    await rent_db.execute(text("UPDATE organization_deletion SET execute_after=now()-interval '1 day' WHERE organization_id=:org"), w)
    await rent_db.commit()
    async with rent_db.begin():
        assert await run_deletion(rent_db, w["org"], now=now)
    names = {row.id: row.last_name for row in (await rent_db.execute(text("SELECT id,last_name FROM person WHERE organization_id=:org"), w))}
    assert names[people["kept"]] == "Retention kept"
    assert names[people["expired"]] == "Anonymisiert"
    assert sum(name == "Anonymisiert" for name in names.values()) == count - 1
    await rent_db.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", ZONES)
async def test_a_lease_that_ends_today_in_berlin_is_over_and_one_that_ends_tomorrow_is_not(rent_world, rent_db, zone):
    """`valid_to` is exclusive (ADR 0006): a lease with `valid_to` today no longer holds today. The privacy command reads that on
    the German day: with the end today the tenant is anonymized (no retention binds the person), with the end tomorrow the
    command answers ACTIVE."""
    w = rent_world
    today = booking_date(datetime.now(timezone.utc))
    for ends, outcome in ((today, "ANONYMIZED"), (today + timedelta(days=1), "ACTIVE")):
        await rent_db.execute(text("UPDATE lease_agreement SET valid_to=:ends WHERE id=:lease"), {**w, "ends": ends})
        await rent_db.commit()
        cm, db = await tenant_session_in(zone, w)
        try:
            assert await privacy_outcome(db, w, w["person"]) == outcome, (zone, ends)
        finally:
            await cm.__aexit__(None, None, None)
