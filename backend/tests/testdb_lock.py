"""A pytest run that needs the shared test database proves that it holds the database lock before anything runs (#782).

The session set-up (``run_migrations`` in ``tests/conftest.py``) migrates and resets the one test database that every
session of the project shares; a run without the lock destroys the data of whoever holds it (a running acceptance
instance included). ``scripts/testdb-lock.sh`` takes ``/tmp/verwalino-testdb.lock``, writes the line
``<label> <UTC time>`` to its ``info`` and exports the same line as ``VERWALINO_TESTDB_LOCK_INFO``. A run holds the lock
exactly when that variable equals the first line of the lock's ``info``.

The make targets source that script themselves, so CI and ``make test`` need no exemption. Not subject to the rule:
a run that selects only tests marked ``no_db``, a collection-only run (the CI shard check) and a run against an
external installation (``VERWALINO_TARGET_URL``), none of which touches the local database.

This module is a pytest plugin (registered in ``tests/conftest.py`` and loadable alone with ``-p tests.testdb_lock``);
it imports nothing of the app, so the refusal comes before any fixture and any database connection.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.bdd.world import target_url

LOCK_DIR = Path('/tmp/verwalino-testdb.lock')
HOLD_VARIABLE = 'VERWALINO_TESTDB_LOCK_INFO'
RECIPE = ('( . scripts/testdb-lock.sh <label> && . scripts/test-env.sh && cd backend '
          '&& uv run --locked --extra dev --extra ops pytest <selectors> )')


def needs_database(items) -> bool:
    """False when every selected test is marked ``no_db`` (``pytest -m no_db``): the run touches no database."""
    return any(not item.get_closest_marker('no_db') for item in items)


def _holder(lock_dir: Path) -> str | None:
    """What the lock's ``info`` says, ``''`` for a lock without a line, None when nobody holds the lock."""
    if not lock_dir.is_dir():
        return None
    try:
        lines = (lock_dir / 'info').read_text().splitlines()
    except OSError:
        return ''
    return lines[0].strip() if lines else ''


def refusal(environ=None, lock_dir: Path | None = None) -> str | None:
    """None when this run holds the lock, otherwise the one message that says why not and what to run instead."""
    environ = os.environ if environ is None else environ
    lock_dir = LOCK_DIR if lock_dir is None else lock_dir
    holder = _holder(lock_dir)
    carried = (environ.get(HOLD_VARIABLE) or '').strip()
    if holder and carried == holder:
        return None
    if holder is None:
        state = f'nobody holds {lock_dir}'
    elif holder:
        state = f'{lock_dir} is held by: {holder}'
    else:
        state = f'{lock_dir} is held by someone unknown (its info has no line: a crash remnant or an older recipe)'
    return (
        f'Refusing to run tests that need the shared test database: this run does not hold the lock ({state}).\n'
        'The suite migrates and resets that database; a run without the lock destroys the data of whoever holds it,\n'
        'an acceptance instance included. From the repository root take the lock with the helper and run inside that shell:\n'
        f'  {RECIPE}\n'
        'or use `make test-backend PYTEST_ARGS="-q tests/test_x.py -k name"`. Tests marked no_db '
        '(`pytest -m no_db`) need no lock.')


def pytest_collection_finish(session):
    """Refuse before the first fixture of a run that would reach the shared database without the lock."""
    if session.config.option.collectonly or target_url():
        return
    if not needs_database(session.items):
        return
    message = refusal()
    if message:
        raise pytest.UsageError(message)
