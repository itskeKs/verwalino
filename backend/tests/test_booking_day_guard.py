"""No UTC or server-local calendar day decides a booking date, a booking year or a retention end (#749).

The owner decided on 2026-12-01: the booking calendar is German time. One helper, `app.engine.booking_day`, gives the
booking date and year of an instant in Europe/Berlin, and every default and every retention anchor reads it. This test
reads every module of ``app/`` and fails, naming file:line, for

* ``date.today()``, ``datetime.today()`` and ``datetime.utcnow()`` (a server-local or naive UTC day), also as a callable
  default (``default=date.today``);
* ``.date()``, ``.year``, ``.month`` and ``.day`` of ``datetime.now(...)``, and of a variable named ``now`` or ``instant``
  (the instant of a service call), which read the day or year of the UTC clock;
* ``CURRENT_DATE``, ``LOCALTIMESTAMP``, ``now()::date``, ``current_timestamp::date``, ``CAST(now() AS date)`` and
  ``extract(year FROM now())`` (also with ``current_timestamp``) in SQL text, and ``func.current_date()``, which read the day
  of the database session's time zone. The German day in SQL is ``(now() AT TIME ZONE 'Europe/Berlin')::date``.

A timestamp column or a UTC instant itself is fine; only the calendar day or year taken from it is the booking calendar.
The place that needs the day calls ``booking_date(at)`` or ``booking_year(at)`` with the instant it already has.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"
INSTANT_NAMES = {"now", "instant"}
_SQL_NOW = r"(?:now\(\)|current_timestamp)"
SQL_DAY = re.compile(
    r"\bCURRENT_DATE\b|\bLOCALTIMESTAMP\b"
    rf"|\b{_SQL_NOW}\s*::\s*date\b"
    rf"|\bCAST\s*\(\s*{_SQL_NOW}\s+AS\s+date\s*\)"
    rf"|\bextract\s*\(\s*(?:year|month|day)\s+FROM\s+{_SQL_NOW}\s*\)",
    re.IGNORECASE)

# A file that still holds a violation and may not be changed by this work. Each entry says why and when it ends; the test
# fails when the file no longer holds one, so an entry never outlives its cause.
EXEMPT = {
    "services/dunning_service.py": (
        "four `date.today()` defaults of the dunning reference day and year; the dunning notices of #1127 are in "
        "work in this file and move them to `booking_date` there"),
}


def _owner(node: ast.AST) -> str | None:
    """`date` of `date.today`, `datetime` of `datetime.now` and of `datetime.datetime.now`."""
    holder = node.value if isinstance(node, ast.Attribute) else None
    return holder.id if isinstance(holder, ast.Name) else holder.attr if isinstance(holder, ast.Attribute) else None


def _is_clock_call(node: ast.AST) -> bool:
    """`datetime.now(...)`, `datetime.utcnow()`, `datetime.today()`, `date.today()` (also `datetime.datetime.now(...)`)."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and _owner(node.func) in {"datetime", "date"} and node.func.attr in {"now", "utcnow", "today"})


def _is_sqlalchemy_func(node: ast.AST) -> bool:
    """`func`, `sa.func` and `sqlalchemy.func`: the namespace of the SQL functions that SQLAlchemy renders."""
    return (isinstance(node, ast.Name) and node.id == "func") or (isinstance(node, ast.Attribute) and node.attr == "func")


def violations(source: str) -> list[tuple[int, str]]:
    """The places in `source` that read a calendar day or year from the UTC or server clock, as (line, what)."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and _owner(node) in {"date", "datetime"} and node.attr in {"today", "utcnow"}:
            found.append((node.lineno, f"{_owner(node)}.{node.attr}"))
        if isinstance(node, ast.Attribute) and node.attr in {"year", "month", "day"}:
            holder = node.value
            if _is_clock_call(holder) or (isinstance(holder, ast.Name) and holder.id in INSTANT_NAMES):
                found.append((node.lineno, f".{node.attr} of the UTC clock"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "date" and not node.args:
            holder = node.func.value
            if _is_clock_call(holder) or (isinstance(holder, ast.Name) and holder.id in INSTANT_NAMES):
                found.append((node.lineno, ".date() of the UTC clock"))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL_DAY.search(node.value):
            found.append((node.lineno, "a database session day in SQL text"))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "current_date"
                and _is_sqlalchemy_func(node.func.value)):
            found.append((node.lineno, "func.current_date(), a database session day"))
    return sorted(set(found))


def app_violations() -> dict[str, list[tuple[int, str]]]:
    found = {}
    for path in sorted(APP.rglob("*.py")):
        places = violations(path.read_text(encoding="utf-8"))
        if places:
            found[path.relative_to(APP).as_posix()] = places
    return found


def test_no_booking_date_or_year_is_read_from_the_utc_or_server_clock():
    found = {name: places for name, places in app_violations().items() if name not in EXEMPT}
    assert not found, (
        "Use app.engine.booking_day.booking_date(at) / booking_year(at) with the instant at hand (#749); found: "
        + "; ".join(f"{name}:{line} {what}" for name, places in found.items() for line, what in places))


@pytest.mark.parametrize("name", sorted(EXEMPT))
def test_an_exempt_file_still_holds_what_its_reason_names(name):
    assert name in app_violations(), f"{name} no longer holds a violation: remove its entry from EXEMPT ({EXEMPT[name]})"


class TestTheScanSeesTheShapesItGuards:
    @pytest.mark.parametrize(
        "source",
        [
            "from datetime import date\nx = date.today()\n",
            "from datetime import date\nx = date.today().year\n",
            "from datetime import datetime\nx = datetime.today()\n",
            "from datetime import datetime\nx = datetime.utcnow()\n",
            "import datetime\nx = datetime.datetime.utcnow()\n",
            "from datetime import date\nclass M:\n    day = mapped_column(default=date.today)\n",
            "from datetime import datetime, timezone\nx = datetime.now(timezone.utc).date()\n",
            "from datetime import datetime, timezone\nx = datetime.now(timezone.utc).year\n",
            "def f(now):\n    return now.date()\n",
            "def f(now):\n    return now.year + 8\n",
            "def f(instant):\n    return instant.month\n",
            "SQL = 'SELECT 1 WHERE valid_to > CURRENT_DATE'\n",
            "SQL = 'SELECT now()::date'\n",
            "SQL = 'SELECT current_timestamp::date'\n",
            "SQL = 'SELECT CAST(now() AS date)'\n",
            "SQL = 'SELECT cast ( current_timestamp AS DATE )'\n",
            "SQL = 'SELECT extract(year FROM now())'\n",
            "SQL = 'SELECT EXTRACT ( YEAR FROM current_timestamp )'\n",
            "SQL = 'SELECT make_date(extract(year FROM now())::int + 8, 12, 31)'\n",
            "SQL = 'SELECT 1 WHERE valid_to > CAST(now()\\n      AS date)'\n",
            "from sqlalchemy import func\nx = func.current_date()\n",
            "import sqlalchemy as sa\nx = sa.func.current_date()\n",
            "import sqlalchemy\nx = select(sqlalchemy.func.current_date())\n",
        ],
    )
    def test_a_day_or_year_taken_from_the_utc_or_server_clock_is_found(self, source):
        assert violations(source)

    @pytest.mark.parametrize(
        "source",
        [
            "from datetime import datetime, timezone\nx = datetime.now(timezone.utc)\n",
            "from datetime import datetime, timezone\nx = datetime.now(timezone.utc) + timedelta(days=7)\n",
            "from app.engine.booking_day import booking_date\nx = booking_date(now)\n",
            "from app.engine.booking_day import booking_year\nx = booking_year(datetime.now(timezone.utc)) + 8\n",
            "x = booked_at.astimezone(BERLIN).date()\n",
            "x = value_date.year\n",
            "def utcnow():\n    return 1\nx = utcnow()\n",
            "SQL = 'SELECT valid_to FROM lease WHERE valid_to > :day'\n",
            "SQL = 'SELECT now()'\n",
            "SQL = 'SELECT extract(year FROM valid_from)'\n",
            "SQL = 'SELECT CAST(created_at AS date)'\n",
            "SQL = \"SELECT (now() AT TIME ZONE 'Europe/Berlin')::date\"\n",
            "from sqlalchemy import func\nx = func.count()\ny = func.now()\n",
            "x = other.current_date()\n",
        ],
    )
    def test_the_day_of_a_stored_date_and_the_helper_itself_pass(self, source):
        assert violations(source) == []
