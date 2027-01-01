"""Run a test session on another day: the clocks of Python and of the test database both read `VERWALINO_TEST_DAY` (#1614).

On 1 January 2027 38 tests failed on unchanged code: they named a year and let the product stamp a booking or a row with the
day of the run. `make test-clock TEST_DAY=2028-02-29` runs the files they are in on that day, and CI runs them one and two years
ahead, so such a test fails on the pull request that writes it and not on the next 1 January.

* Python: `datetime.now`, `.utcnow` and `.today` and `date.today` in every module of `app`, `tests` and `jwt` that imported the
  class (`jwt` compares the session token with its own clock). A fixture that sets a service's clock (`weg_record_clock`)
  replaces the name again and wins. `time.time()` is not moved.
* Database: `now()`, `clock_timestamp()` and `statement_timestamp()` in the column defaults and functions of the migrated schema
  and in SQL sent through SQLAlchemy. SQL that a test sends through psycopg2 itself keeps the real clock.
* Files: the time of an export artifact, which the limit of one export a minute and the expiry compare with now.

All clocks move by the same whole number of seconds: a booking is stamped by Python and a ledger row by the database, and their
order decides amounts. The schema no longer matches its migrations then, so its origin note is replaced before the change (an
interrupted run is reset by the next session, and an acceptance instance refuses the database) and the schema is emptied at the
end. A test that rehearses a downgrade reads the function texts and cannot run here.
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import re
import sys
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg2
from sqlalchemy import event
from sqlalchemy.engine import Engine

DAY = os.environ.get("VERWALINO_TEST_DAY")
CLOCK = r"\b(now|clock_timestamp|statement_timestamp)\(\)(?! \+ make_interval)"  # never one that is shifted already
_schema_shifted = False


def _seconds_ahead(day: str) -> int:
    """From now to the same time of day on `day`, in German time."""
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    target = datetime.combine(date.fromisoformat(day), now.time(), now.tzinfo)
    return round((target - now.astimezone(timezone.utc)).total_seconds())


AHEAD = _seconds_ahead(DAY) if DAY else 0


class _LikeTheReal(type):
    """A value of the driver is an instance of the real class: it must be one of the class that replaced the name too."""

    def __instancecheck__(cls, value):
        return isinstance(value, cls.real)


class ShiftedDatetime(datetime, metaclass=_LikeTheReal):
    real = datetime

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + timedelta(seconds=AHEAD)

    @classmethod
    def utcnow(cls):
        return cls.now(timezone.utc).replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        return handler(cls.real)


class ShiftedDate(date, metaclass=_LikeTheReal):
    real = date

    @classmethod
    def today(cls):
        return ShiftedDatetime.now().date()

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        return handler(cls.real)


def _shift_modules():
    for name, module in list(sys.modules.items()):
        if name.split(".")[0] not in ("app", "tests", "jwt") or name == __name__:
            continue
        for key, value in list(vars(module).items()):
            if value is datetime:
                setattr(module, key, ShiftedDatetime)
            elif value is date:
                setattr(module, key, ShiftedDate)


def _shift_export_times():
    from app.services import organization_export_service as service

    unpublished_artifact = service.unpublished_artifact

    @contextmanager
    def shifted_artifact(store, organization_id):
        with unpublished_artifact(store, organization_id) as (export_id, path, output):
            yield export_id, path, output
        written = path.stat().st_mtime + AHEAD
        os.utime(path, (written, written))

    service.unpublished_artifact = shifted_artifact


def _shift_sql(sql: str) -> str:
    return re.sub(CLOCK, rf"(\1() + make_interval(secs => {AHEAD}))", sql)


def _shift_schema():
    global _schema_shifted
    with closing(psycopg2.connect(os.environ["HV_DATABASE_URL_SYNC"])) as connection, connection, connection.cursor() as cursor:
        cursor.execute("COMMENT ON TABLE public.organization IS 'test schema with a shifted clock (tests/shifted_clock.py)'")
        connection.commit()
        _schema_shifted = True
        cursor.execute("""SELECT d.adrelid::regclass::text,quote_ident(a.attname),pg_get_expr(d.adbin,d.adrelid) FROM pg_attrdef d
            JOIN pg_class c ON c.oid=d.adrelid JOIN pg_attribute a ON a.attrelid=d.adrelid AND a.attnum=d.adnum
            WHERE c.relnamespace='public'::regnamespace""")
        for table, column, default in cursor.fetchall():
            if re.search(CLOCK, default):
                cursor.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT {_shift_sql(default)}")
        cursor.execute("SELECT pg_get_functiondef(oid) FROM pg_proc WHERE pronamespace='public'::regnamespace AND prokind='f'")
        for (definition,) in cursor.fetchall():
            if re.search(CLOCK, definition):
                cursor.execute(_shift_sql(definition))
        # Both clocks are on the day, or the run proves nothing: a row without any date is kept from today (0160).
        cursor.execute("SELECT public.retention_base_until('{}')")
        kept_until = cursor.fetchone()[0]
    from app.services import payment_service
    assert payment_service.datetime.now(ZoneInfo("Europe/Berlin")).date() == date.fromisoformat(DAY)
    assert kept_until == date(int(DAY[:4]) + 8, 12, 31)


if DAY:
    @event.listens_for(Engine, "before_cursor_execute", retval=True)
    def _shift_statement(connection, cursor, statement, parameters, context, executemany):
        return _shift_sql(statement) if _schema_shifted else statement, parameters

    def pytest_collection_finish(session):
        import app
        from tests import conftest

        for module in pkgutil.walk_packages(app.__path__, "app."):  # one that a service imports later must be shifted too
            importlib.import_module(module.name)
        _shift_modules()
        _shift_export_times()
        migrate = conftest._migrate_test_database

        def migrate_then_shift(request):
            result = migrate(request)
            _shift_schema()
            return result

        conftest._migrate_test_database = migrate_then_shift

    def pytest_unconfigure(config):
        if _schema_shifted:
            from app.core.declaration_test_database import reset_foreign_test_database
            reset_foreign_test_database(os.environ["HV_DATABASE_URL_SYNC"])
