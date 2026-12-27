"""A database refusal of user input answers a structured German 409 or 422, never a 500 (#642).

The classification (app/core/database_refusal.py) is by SQLSTATE and constraint name, and it is
enumerated here against every integrity and data-exception code the driver knows, so a code the
mapping would miss fails this file instead of a user. No database is needed.
"""

from __future__ import annotations

import inspect
import logging

import asyncpg.exceptions as postgres_errors
import httpx
import pytest
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.database_refusal import classify, database_refusal, violates
from app.main import app

pytestmark = pytest.mark.no_db


def database_error(sqlstate, constraint=None, cls=IntegrityError):
    """What SQLAlchemy raises for an asyncpg error: `.orig.sqlstate`, and the driver error as its cause."""
    orig = Exception("database detail: Key (email)=(anna@example.test) already exists")
    orig.sqlstate = sqlstate
    cause = Exception("driver error")
    cause.constraint_name = constraint
    orig.__cause__ = cause
    return cls("INSERT INTO t VALUES ($1)", {"a": "anna@example.test"}, orig)


def driver_codes(*classes):
    codes = {}
    for cls in vars(postgres_errors).values():
        if inspect.isclass(cls) and issubclass(cls, postgres_errors.PostgresError):
            code = getattr(cls, "sqlstate", None)
            if code and code[:2] in classes:
                codes[code] = cls.__name__
    return codes


# --- the classification ------------------------------------------------------------------
@pytest.mark.parametrize(("sqlstate", "constraint", "status", "code"), [
    ("23503", "fk_agenda_item_meeting_id_owners_meeting", 409, "database_reference_conflict"),
    ("23505", "uq_anything", 409, "database_duplicate"),
    ("23P01", "excl_other", 409, "database_overlap"),
    ("23514", "ck_anything", 422, "database_rule_violated"),
    ("22001", None, 422, "value_too_long"),
    ("22003", None, 422, "value_out_of_range"),
    ("22007", None, 422, "date_invalid"),
    ("22008", None, 422, "date_invalid"),
    ("22P02", None, 422, "value_invalid"),
    ("22000", None, 422, "value_invalid"),  # the driver's own refusal of an argument it cannot encode
    ("23001", "fk_restrict", 409, "database_conflict"),
    ("23000", "a_constraint", 409, "database_conflict"),
    # A rule the user can recognise is named by its constraint, whatever the code says.
    ("23P01", "excl_ownership_no_overlap", 409, "ownership_overlap"),
    ("23505", "uq_payment_booked_storno", 409, "payment_already_reversed"),
])
def test_a_refusal_is_classified_by_sqlstate_and_constraint_name(sqlstate, constraint, status, code):
    refusal = classify(database_error(sqlstate, constraint))
    assert (refusal.status, refusal.code) == (status, code)
    assert refusal.message.endswith(".") and " " in refusal.message


@pytest.mark.parametrize("sqlstate", sorted(driver_codes("22", "23")))
def test_every_integrity_and_data_exception_code_of_the_driver_is_refused_with_4xx(sqlstate):
    """The guard: a code of class 22 or 23 that no mapping row or class fallback covers answers 500.

    A constraint violation names its constraint; a data exception needs no name. 22023 is the one code
    that stays out: our own functions use it to refuse an invalid parameter.
    """
    refusal = classify(database_error(sqlstate, constraint="a_constraint"))
    if sqlstate == "22023":
        assert refusal is None
    else:
        assert refusal is not None and refusal.status in {409, 422}, sqlstate


@pytest.mark.parametrize("sqlstate", ["23000", "23001", "23503", "23505", "23514", "23P01", "22023"])
def test_a_refusal_of_one_of_our_own_functions_names_no_constraint_and_stays_a_defect(sqlstate):
    """RAISE ... USING ERRCODE='23514' in a trigger refuses an action from the inside: the route must translate it."""
    assert classify(database_error(sqlstate)) is None


def test_a_missing_value_is_the_one_integrity_error_without_a_constraint_that_is_refused():
    assert classify(database_error("23502")).code == "database_value_missing"


@pytest.mark.parametrize("sqlstate", [
    "40001",  # serialization failure: a retry, not the user's input
    "40P01",  # deadlock
    "42501",  # insufficient privilege: a definer function refused the caller
    "42P01",  # undefined table: a defect
    "55P03",  # lock timeout: the lock middleware answers it
    "P0001",  # raised by a function of ours
    "P0023",  # the organization lifecycle guard
    "53300", "08006", "57014", None,
])
def test_anything_else_is_a_defect_and_stays_unmapped(sqlstate):
    assert classify(database_error(sqlstate, cls=DBAPIError)) is None
    assert database_refusal(database_error(sqlstate, cls=DBAPIError)) is None


def test_the_refusal_names_no_value_field_or_table():
    """The driver text carries the offending key values; the answer must not repeat them."""
    error = database_refusal(database_error("23505", "uq_user_email"))
    text = str(error.detail)
    assert error.status_code == 409
    assert "anna@example.test" not in text and "uq_user_email" not in text and "email" not in text


def test_violates_reads_the_constraint_name_not_the_message():
    error = database_error("23P01", "excl_ownership_no_overlap")
    assert violates(error, "excl_ownership_no_overlap")
    assert not violates(error, "excl_other")
    assert not violates(database_error("23P01", None), "excl_ownership_no_overlap")
    # The message text mentions the name, the structured field does not: no match.
    orig = Exception('conflicting key value violates exclusion constraint "excl_ownership_no_overlap"')
    orig.sqlstate = "23P01"
    assert not violates(IntegrityError("x", {}, orig), "excl_ownership_no_overlap")


# --- the middleware, on the real application ---------------------------------------------
@pytest.fixture
def refusal_routes(monkeypatch):
    monkeypatch.setattr(app.router, "routes", list(app.router.routes))

    @app.get("/api/test-database-refusal/{sqlstate}")
    async def refuse(sqlstate: str, constraint: str | None = None):
        raise database_error(sqlstate, constraint)

    @app.get("/api/test-database-refusal-late/{sqlstate}")
    async def refuse_late(sqlstate: str):
        async def body():
            yield b"begun"
            raise database_error(sqlstate)
        return StreamingResponse(body())

    return "/api/test-database-refusal"


async def get(path, **kwargs):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                 base_url="http://test") as client:
        return await client.get(path, **kwargs)


async def test_a_refused_write_answers_the_structured_german_detail_with_the_request_id(refusal_routes, caplog):
    with caplog.at_level(logging.WARNING):
        response = await get(f"{refusal_routes}/23503?constraint=fk_agenda_item_meeting_id_owners_meeting",
                             headers={"X-Request-ID": "refusal-id-123"})
    assert response.status_code == 409
    assert response.headers["X-Request-ID"] == "refusal-id-123"
    detail = response.json()["detail"]
    assert detail["code"] == "database_reference_conflict" and "Bitte" in detail["message"]
    assert "request_id" not in response.json()
    logged = " ".join(record.getMessage() for record in caplog.records if record.name == "app.core.database_refusal")
    assert "sqlstate=23503" in logged and "constraint=fk_agenda_item" in logged and "anna@example.test" not in logged


async def test_a_named_constraint_answers_its_own_message(refusal_routes):
    response = await get(f"{refusal_routes}/23P01?constraint=excl_ownership_no_overlap")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "ownership_overlap"


@pytest.mark.parametrize("path", ["42501", "40001", "P0001", "23514", "22023"])
async def test_a_database_defect_still_answers_500(refusal_routes, path):
    """Including a guard of our own functions (23514 and 22023 without a constraint name)."""
    response = await get(f"{refusal_routes}/{path}")
    assert response.status_code == 500
    assert response.json()["detail"] == "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber."


async def test_the_lifecycle_guard_keeps_its_own_answer(refusal_routes):
    response = await get(f"{refusal_routes}/P0023")
    assert response.status_code == 409
    assert response.json()["detail"] == "Ihre Organisation ist während der Löschung schreibgeschützt."


async def test_a_failure_after_the_response_began_is_not_rewritten(refusal_routes):
    """The status line is out: the connection ends, as before, and nothing pretends it was a refusal."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        with pytest.raises(IntegrityError):
            await client.get("/api/test-database-refusal-late/23505")
