"""Answer a database refusal of user input with a structured German 409 or 422, never a 500.

One classification for every route (DESIGN.md rule 6): by SQLSTATE and, where the message
should name the rule, by constraint name; never by message text. The mapping covers the
integrity class (23xxx: foreign key, unique, check, not null, exclusion) and the data
exceptions (22xxx: a value too long, out of range or malformed). Anything else, a lost
connection or a failed internal function for example, is a defect and still answers 500.

Two kinds of refusal are not the user's input and stay defects: an integrity error that names
no constraint (our own trigger functions raise 23514 or 23505 to refuse an action from the
inside, so a route that lets one escape lacks its own translation and should surface in the
error tracker), and 22023, the code those functions use for invalid parameters.

What the error tracker sees follows from that. A refusal answered here is a 4xx, which is not
reported, and its warning in the log (SQLSTATE and constraint name only) is not an event: the
tracker runs with `LoggingIntegration(event_level=None)` (`error_tracking.py`). So a defect of
our own SQL that raises one of these codes, a foreign-key error from a wrong deletion order, a
division by zero (22012) or a bad cast of stored JSON (22P02), is answered 4xx and reaches the
tracker no more; only the warning shows it. Errors without a constraint name and every other
class still answer 500 and reach it.

The refusal carries no field, row value or table name: the database error text names the
offending key values, and a 409 must not tell a caller more than a 404 would.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging

from fastapi import HTTPException, Request
from sqlalchemy.exc import DBAPIError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.request_id import http_error

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Refusal:
    status: int
    code: str
    message: str


# A rule the user can recognise gets its own message; the constraint name is the database's.
CONSTRAINT_REFUSALS = {
    "excl_ownership_no_overlap": Refusal(
        409, "ownership_overlap",
        "Der Zeitraum überschneidet sich mit einem anderen Eigentumseintrag derselben Person in dieser Einheit."),
    "uq_payment_booked_storno": Refusal(
        409, "payment_already_reversed", "Zu dieser Zahlung gibt es bereits eine Stornobuchung."),
    # A reversed pair of dates that no earlier check refuses (tests/test_user_input_refusals.py holds the list).
    "ck_cost_entry_ck_cost_entry_service_period": Refusal(
        422, "cost_service_period_reversed", "„Leistungszeitraum bis“ darf nicht vor „Leistungszeitraum von“ liegen."),
    "ck_management_mandate_ck_mandate_dates": Refusal(
        422, "mandate_end_before_start", "Das Ende darf nicht vor dem Beginn liegen."),
    "ck_lease_agreement_ck_lease_agreement_dates": Refusal(
        422, "lease_end_before_start", "Das Vertragsende darf nicht vor dem Vertragsbeginn liegen."),
    "ck_ownership_history_ck_ownership_history_dates": Refusal(
        422, "ownership_end_before_start", "Das Ende des Eigentums darf nicht vor dem Beginn liegen."),
}

SQLSTATE_REFUSALS = {
    "23503": Refusal(409, "database_reference_conflict",
                     "Der Vorgang ist nicht möglich: Der Datensatz hängt mit anderen Daten zusammen "
                     "oder ein angegebener Bezug existiert nicht mehr. Bitte laden Sie die Seite neu "
                     "und prüfen Sie Ihre Eingaben."),
    "23505": Refusal(409, "database_duplicate", "Ein Eintrag mit diesen Angaben existiert bereits."),
    "23P01": Refusal(409, "database_overlap", "Die Angaben überschneiden sich mit einem vorhandenen Eintrag."),
    "23514": Refusal(422, "database_rule_violated",
                     "Die Eingabe verstößt gegen eine Regel der Daten. Bitte prüfen Sie Ihre Angaben."),
    "23502": Refusal(422, "database_value_missing",
                     "Eine Pflichtangabe fehlt oder ist leer. Bitte prüfen Sie Ihre Angaben."),
    "22001": Refusal(422, "value_too_long", "Eine Eingabe ist zu lang. Bitte kürzen Sie sie."),
    "22003": Refusal(422, "value_out_of_range", "Eine Zahl liegt außerhalb des zulässigen Bereichs."),
    "22007": Refusal(422, "date_invalid", "Ein Datum ist ungültig oder liegt außerhalb des zulässigen Bereichs."),
    "22008": Refusal(422, "date_invalid", "Ein Datum ist ungültig oder liegt außerhalb des zulässigen Bereichs."),
}

# Any other code of the class: 23001 (restrict) and 23000 (generic) are conflicts with existing
# data, every other data exception is a value the database cannot read.
CLASS_REFUSALS = {
    "23": Refusal(409, "database_conflict",
                  "Der Vorgang steht im Widerspruch zu vorhandenen Daten. Bitte laden Sie die Seite neu "
                  "und prüfen Sie Ihre Angaben."),
    "22": Refusal(422, "value_invalid", "Eine Eingabe hat ein ungültiges Format. Bitte prüfen Sie Ihre Angaben."),
}


def sqlstate_of(error: BaseException) -> str | None:
    return getattr(getattr(error, "orig", error), "sqlstate", None)


def constraint_of(error: BaseException) -> str | None:
    """The violated constraint's name as the database reports it, when it reports one."""
    return getattr(getattr(getattr(error, "orig", None), "__cause__", None), "constraint_name", None)


def violates(error: BaseException, constraint: str) -> bool:
    return constraint_of(error) == constraint


# The code our own trigger and definer functions use to refuse an invalid parameter (147 raises in the migrations).
OWN_GUARD_CODE = "22023"
# The one integrity error whose column, not a constraint, is what the database names.
NOT_NULL = "23502"


def classify(error: BaseException) -> Refusal | None:
    """The refusal a database error stands for, or None when it is not a refusal of the user's input."""
    code = sqlstate_of(error)
    if not isinstance(code, str):
        return None
    name = constraint_of(error)
    if name in CONSTRAINT_REFUSALS:
        return CONSTRAINT_REFUSALS[name]
    if code[:2] == "22" and code != OWN_GUARD_CODE:
        return SQLSTATE_REFUSALS.get(code) or CLASS_REFUSALS["22"]
    if code[:2] == "23" and (name or code == NOT_NULL):
        return SQLSTATE_REFUSALS.get(code) or CLASS_REFUSALS["23"]
    return None


def database_refusal(error: BaseException) -> HTTPException | None:
    refusal = classify(error)
    if refusal is None:
        return None
    return HTTPException(refusal.status, {"code": refusal.code, "message": refusal.message})


class DatabaseRefusalMiddleware:
    """Translate a refused write into the response the user can act on.

    A handled DBAPIError would make Starlette wrap unrelated deferred commit failures after the
    response has started, so, like the lifecycle middleware, this one answers only before that point.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def track_start(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track_start)
        except DBAPIError as exc:
            refusal = database_refusal(exc)
            if started or refusal is None:
                raise
            # Codes only: the database error text carries the offending values.
            logger.warning("Database refused a request sqlstate=%s constraint=%s status=%s",
                           sqlstate_of(exc), constraint_of(exc), refusal.status_code)
            response = await http_error(Request(scope), refusal)
            await response(scope, receive, send)
