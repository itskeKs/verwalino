"""No UTC or server-local calendar day decides a booking date, a booking year or a retention end (#749).

The owner decided on 2026-12-01: the booking calendar is German time. One helper, `app.engine.booking_day`, gives the
booking date and year of an instant in Europe/Berlin, and every default and every retention anchor reads it. This test
reads every module of ``app/`` and fails, naming file:line, for

* ``date.today()``, ``datetime.today()`` and ``datetime.utcnow()`` (a server-local or naive UTC day), also as a callable
  default (``default=date.today``);
* ``.date()``, ``.year``, ``.month`` and ``.day`` of an instant that is read in UTC or stored as a timestamp: of
  ``datetime.now(...)`` or a ``utcnow()`` helper (also plus or minus a timedelta), of ``.astimezone(timezone.utc)``, of a name
  that holds such an instant (``now``, ``instant``, a name assigned from one in the same function, a parameter annotated
  ``datetime``) and of a timestamp column or attribute, which this code base names ``*_at`` (a date ends in ``_on`` or
  ``_date``);
* ``.date()`` of anything else that is not first moved to a zone with ``.astimezone(zone)``: a timestamp becomes a day in
  one way, the helper's. The few places that read the day a document states are in ``ALLOWED`` with their reason;
* in SQL text, ``CURRENT_DATE``, ``LOCALTIMESTAMP``, ``now()::date``, ``current_timestamp::date``, ``CAST(now() AS date)`` and
  ``extract(year FROM now())``, and the same of a ``*_at`` column (``created_at::date``, ``date(created_at)``), which read
  the day of the database session's time zone. The German day in SQL is ``(now() AT TIME ZONE 'Europe/Berlin')::date``;
* ``func.current_date()`` and ``func.localtimestamp()``, ``func.date(...)`` and ``func.date_trunc(...)`` of a bare timestamp,
  ``cast(<timestamp>, Date)`` and ``extract(...)`` of a timestamp.

A timestamp column or a UTC instant itself is fine; only the calendar day or year taken from it is the booking calendar.
The place that needs the day calls ``booking_date(at)`` or ``booking_year(at)`` with the instant it already has.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"
INSTANT_NAMES = {"now", "instant"}  # the instant of a service call
CLOCK_HELPERS = {"utcnow", "utc_now"}  # functions that return the UTC clock
DAY_PARTS = {"year", "month", "day"}
STAMP_FUNCS = {"now", "clock_timestamp", "statement_timestamp", "transaction_timestamp", "current_timestamp"}
SESSION_DAY_FUNCS = {"current_date", "localtimestamp"}
_SQL_NOW = r"(?:now\(\)|current_timestamp)"
SQL_DAY = re.compile(
    r"\bCURRENT_DATE\b|\bLOCALTIMESTAMP\b"
    rf"|\b{_SQL_NOW}\s*::\s*date\b"
    rf"|\bCAST\s*\(\s*{_SQL_NOW}\s+AS\s+date\s*\)"
    rf"|\bextract\s*\(\s*(?:year|month|day)\s+FROM\s+{_SQL_NOW}\s*\)"
    r"|\b\w+_at\s*::\s*(?:timestamptz\s*::\s*)?date\b"
    r"|\bCAST\s*\(\s*\w+_at\s+AS\s+date\s*\)"
    r"|\bdate\s*\(\s*\w+_at\s*\)"
    r"|\bextract\s*\(\s*(?:year|month|day)\s+FROM\s+\w+_at\s*\)",
    re.IGNORECASE)

DATE_OF_STAMP = ".date() of a timestamp that is not moved to a zone first"
# A place that reads a calendar day from a timestamp and decides no booking date, year or retention end:
# (file, what) -> (how often, why). The test fails when the place is no longer there exactly that often, so an entry never
# outlives its cause.
ALLOWED = {
    ("engine/bank_import.py", DATE_OF_STAMP): (
        2, "`_parse_date` reads the day a bank file writes as TT.MM.JJJJ and `_camt_date` the day of a CAMT `DtTm` as the bank "
           "wrote it, with its own offset: the day a document states is the document's, no clock is read"),
}


def _last_name(node: ast.AST) -> str | None:
    """`booked_at` of `booked_at`, `row.booked_at` and `self.row.booked_at`; `date` of `date`, `datetime.date`."""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def _owner(node: ast.AST) -> str | None:
    """`date` of `date.today`, `datetime` of `datetime.now` and of `datetime.datetime.now`."""
    return _last_name(node.value) if isinstance(node, ast.Attribute) else None


def _is_clock_call(node: ast.AST) -> bool:
    """`datetime.now(...)`, `datetime.utcnow()`, `datetime.today()`, `date.today()` (also `datetime.datetime.now(...)`) and
    the helpers `utcnow()` and `utc_now()`."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute):
        return _owner(node.func) in {"datetime", "date"} and node.func.attr in {"now", "utcnow", "today"}
    return isinstance(node.func, ast.Name) and node.func.id in CLOCK_HELPERS


def _is_instant(node: ast.AST, names: set[str]) -> bool:
    """An expression that holds an instant read in UTC or stored as a timestamp: the clock, a name known to hold one, a
    `*_at` name or attribute, `.astimezone(utc)`, and such an instant plus or minus a timedelta or `x or <instant>`."""
    if _is_clock_call(node):
        return True
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = _last_name(node)
        return name in INSTANT_NAMES or (isinstance(node, ast.Name) and name in names) or name.endswith("_at")
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        return _is_instant(node.left, names)
    if isinstance(node, ast.BoolOp):
        return any(_is_instant(value, names) for value in node.values)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "astimezone":
        return bool(node.args) and _last_name(node.args[0]) in {"utc", "UTC"}
    return False


def _is_astimezone(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "astimezone"


def _is_sqlalchemy_func(node: ast.AST) -> bool:
    """`func`, `sa.func` and `sqlalchemy.func`: the namespace of the SQL functions that SQLAlchemy renders."""
    return (isinstance(node, ast.Name) and node.id == "func") or (isinstance(node, ast.Attribute) and node.attr == "func")


def _is_stamp(node: ast.AST, names: set[str]) -> bool:
    """An instant, or the database's own clock: `func.now()`, `func.clock_timestamp()`, ..."""
    return _is_instant(node, names) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in STAMP_FUNCS
        and _is_sqlalchemy_func(node.func.value))


def _cast_to_date(node: ast.Call) -> ast.AST | None:
    """The `x` of `cast(x, Date)` and `x.cast(Date)`."""
    if _last_name(node.func) != "cast":
        return None
    if len(node.args) >= 2 and _last_name(node.args[1]) == "Date":
        return node.args[0]
    if len(node.args) == 1 and _last_name(node.args[0]) == "Date" and isinstance(node.func, ast.Attribute):
        return node.func.value
    return None


def _is_function(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a module or function without those of the functions defined inside it (they are scopes of their own)."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not _is_function(node):
            todo.extend(ast.iter_child_nodes(node))


def _mentions_datetime(annotation: ast.AST) -> bool:
    return any(_last_name(part) == "datetime" for part in ast.walk(annotation))


def _instant_names(scope: ast.AST) -> set[str]:
    """The names of a scope that hold an instant: parameters and variables annotated `datetime`, and names assigned from an
    instant (`stamp = datetime.now(timezone.utc)`, `moment = now or datetime.now(timezone.utc)`, `at = row.booked_at`)."""
    names: set[str] = set()
    if _is_function(scope):
        arguments = scope.args
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
            if argument.annotation is not None and _mentions_datetime(argument.annotation):
                names.add(argument.arg)
    nodes = list(_own_nodes(scope))
    for node in nodes:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and _mentions_datetime(node.annotation):
            names.add(node.target.id)
    grown = True
    while grown:
        grown = False
        for node in nodes:
            targets = (node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.NamedExpr)
                       else [node.target] if isinstance(node, ast.AnnAssign) and node.value is not None else [])
            value = node.value if targets else None
            if value is not None and _is_instant(value, names):
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in names:
                        names.add(target.id)
                        grown = True
    return names


def violations(source: str) -> list[tuple[int, str]]:
    """The places in `source` that read a calendar day or year from the UTC or server clock, as (line, what)."""
    tree = ast.parse(source)
    found: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _owner(node) in {"date", "datetime"} and node.attr in {"today", "utcnow"}:
            found.add((node.lineno, f"{_owner(node)}.{node.attr}"))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL_DAY.search(node.value):
            found.add((node.lineno, "a database session day in SQL text"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and _is_sqlalchemy_func(node.func.value) \
                and node.func.attr in SESSION_DAY_FUNCS:
            found.add((node.lineno, f"func.{node.func.attr}(), a database session day"))
    for scope in [tree, *(node for node in ast.walk(tree) if _is_function(node))]:
        names = _instant_names(scope)
        for node in _own_nodes(scope):
            if isinstance(node, ast.Attribute) and node.attr in DAY_PARTS and _is_instant(node.value, names):
                found.add((node.lineno, f".{node.attr} of a UTC or stored timestamp"))
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            if isinstance(function, ast.Attribute) and function.attr == "date" and not node.args and not node.keywords:
                if _is_instant(function.value, names):
                    found.add((node.lineno, ".date() of a UTC or stored timestamp"))
                elif not _is_astimezone(function.value):
                    found.add((node.lineno, DATE_OF_STAMP))
            subject = _cast_to_date(node)
            if subject is not None and _is_stamp(subject, names):
                found.add((node.lineno, "a cast of a timestamp to a date, in the database session's zone"))
            if isinstance(function, ast.Attribute) and _is_sqlalchemy_func(function.value) \
                    and function.attr in {"date", "date_trunc", "extract"} and node.args and _is_stamp(node.args[-1], names):
                found.add((node.lineno, f"func.{function.attr}() of a bare timestamp, in the database session's zone"))
            if (_last_name(function) == "extract" and (isinstance(function, ast.Name) or _last_name(function.value) in {"sa", "sqlalchemy"})
                    and len(node.args) >= 2 and _is_stamp(node.args[1], names)):
                found.add((node.lineno, "extract() of a bare timestamp, in the database session's zone"))
    return sorted(found)


def app_violations() -> dict[str, list[tuple[int, str]]]:
    found = {}
    for path in sorted(APP.rglob("*.py")):
        places = violations(path.read_text(encoding="utf-8"))
        if places:
            found[path.relative_to(APP).as_posix()] = places
    return found


def test_no_booking_date_or_year_is_read_from_the_utc_or_server_clock():
    found = {}
    for name, places in app_violations().items():
        unexplained = [(line, what) for line, what in places if (name, what) not in ALLOWED]
        if unexplained:
            found[name] = unexplained
    assert not found, (
        "Use app.engine.booking_day.booking_date(at) / booking_year(at) with the instant at hand (#749); found: "
        + "; ".join(f"{name}:{line} {what}" for name, places in found.items() for line, what in places))


@pytest.mark.parametrize("place", [pytest.param(place, id=place[0]) for place in sorted(ALLOWED)])
def test_an_allowed_place_is_still_there_exactly_as_often_as_its_reason_says(place):
    name, what = place
    count, why = ALLOWED[place]
    held = sum(found == what for _, found in app_violations().get(name, []))
    assert held == count, f"{name} holds {held} x {what!r}, its entry in ALLOWED says {count}: change the entry ({why})"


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
            "def f(when: datetime):\n    return when.date()\n",
            "def f(when: datetime | None):\n    return when.year\n",
            "from datetime import datetime, timezone\nstamp = datetime.now(timezone.utc)\nx = stamp.year\n",
            "def f(now=None):\n    moment = now or datetime.now(timezone.utc)\n    return moment.date()\n",
            "from datetime import datetime, timezone\nx = (datetime.now(timezone.utc) + timedelta(days=7)).date()\n",
            "x = row.booked_at.year\n",
            "x = created_at.date()\n",
            "x = booked_at.astimezone(timezone.utc).date()\n",
            "x = stamp.astimezone(UTC).year\n",
            "x = parsed.date()\n",
            "x = utcnow().year\n",
            "SQL = 'SELECT created_at::date FROM payment'\n",
            "SQL = 'SELECT booked_at::timestamptz::date'\n",
            "SQL = 'SELECT CAST(created_at AS date)'\n",
            "SQL = 'SELECT date(registered_at)'\n",
            "SQL = 'SELECT extract(year FROM booked_at)'\n",
            "from sqlalchemy import func\nx = func.date(Payment.booked_at)\n",
            "from sqlalchemy import func\nx = func.date_trunc('day', Payment.booked_at)\n",
            "from sqlalchemy import Date, cast\nx = cast(Payment.booked_at, Date)\n",
            "from sqlalchemy import Date, func\nx = func.now().cast(Date)\n",
            "from sqlalchemy import extract\nx = extract('year', Payment.booked_at)\n",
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
            "SQL = \"SELECT (now() AT TIME ZONE 'Europe/Berlin')::date\"\n",
            "SQL = \"SELECT (created_at AT TIME ZONE 'Europe/Berlin')::date\"\n",
            "x = booked_at.astimezone(BERLIN).year\n",
            "x = payment.value_date.year\n",
            "def f(day: date):\n    return day.year\n",
            "x = booking_date(datetime.now(timezone.utc)).year\n",
            "def f(now):\n    return booking_year(now)\n",
            "def f(now):\n    return now - timedelta(days=1)\n",
            "stamp = datetime.now(timezone.utc)\nx = booking_date(stamp)\n",
            "def f():\n    stamp = datetime.now(timezone.utc)\n\n\ndef g(stamp):\n    return stamp.year\n",
            "x = datetime.fromisoformat(text)\n",
            "from sqlalchemy import Date, cast\nx = cast(Payment.value_date, Date)\n",
            "from sqlalchemy import String, cast\nx = cast(Payment.booked_at, String)\n",
            "from sqlalchemy import extract\nx = extract('year', Payment.value_date)\n",
            "from sqlalchemy import func\nx = func.count(Payment.booked_at)\n",
            "from sqlalchemy import func\nx = func.count()\ny = func.now()\n",
            "x = other.current_date()\n",
        ],
    )
    def test_the_day_of_a_stored_date_and_the_helper_itself_pass(self, source):
        assert violations(source) == []
