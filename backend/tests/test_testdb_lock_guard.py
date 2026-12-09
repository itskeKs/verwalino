"""A database-bound pytest run refuses to start unless it holds the shared test database lock (#782).

Nothing here touches the shared database or the real lock: the guard reads its lock directory from
``tests.testdb_lock.LOCK_DIR``, which every test points at a sandbox, and the inner runs replace the session
fixture ``run_migrations`` with a stand-in that only records that it was entered.
"""
from pathlib import Path

import pytest

from tests import conftest as harness
from tests import testdb_lock as guard

pytest_plugins = ['pytester']
pytestmark = pytest.mark.no_db

HOLDER = 'issue-1 2026-12-08T10:00:00Z'
OTHER = 'acceptance 2026-12-08T09:00:00Z acceptance-env'


@pytest.fixture
def lock_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'LOCK_DIR', tmp_path / 'testdb.lock')
    monkeypatch.delenv(guard.HOLD_VARIABLE, raising=False)
    return guard.LOCK_DIR


def take(lock_dir, info=HOLDER):
    lock_dir.mkdir()
    if info is not None:
        (lock_dir / 'info').write_text(info + '\n')


def test_a_run_that_carries_the_line_of_the_lock_holds_it(lock_dir, monkeypatch):
    take(lock_dir)
    monkeypatch.setenv(guard.HOLD_VARIABLE, HOLDER)
    assert guard.refusal() is None


def test_nobody_holding_the_lock_refuses_and_names_the_recipe(lock_dir):
    message = guard.refusal()
    assert 'nobody holds' in message
    assert '. scripts/testdb-lock.sh' in message and 'make test-backend' in message and 'no_db' in message


@pytest.mark.parametrize('carried', [None, '', 'issue-9 2026-12-08T08:00:00Z'])
def test_a_lock_held_by_another_run_refuses_and_names_the_holder(lock_dir, monkeypatch, carried):
    take(lock_dir, OTHER)
    if carried is not None:
        monkeypatch.setenv(guard.HOLD_VARIABLE, carried)
    message = guard.refusal()
    assert f'held by: {OTHER}' in message and 'acceptance-env' in message


def test_a_line_that_no_longer_matches_the_lock_refuses(lock_dir, monkeypatch):
    # This run held the lock once; it was released and taken again by another run.
    take(lock_dir, 'issue-2 2026-12-08T11:00:00Z')
    monkeypatch.setenv(guard.HOLD_VARIABLE, HOLDER)
    assert 'held by: issue-2 2026-12-08T11:00:00Z' in guard.refusal()


def test_a_lock_without_an_info_line_is_held_by_someone_unknown(lock_dir, monkeypatch):
    take(lock_dir, None)
    monkeypatch.setenv(guard.HOLD_VARIABLE, HOLDER)
    assert 'info has no line' in guard.refusal()


def test_the_selection_decides_whether_a_run_needs_the_database():
    class Item:
        def __init__(self, marked):
            self.marked = marked

        def get_closest_marker(self, name):
            return object() if self.marked and name == 'no_db' else None

    assert guard.needs_database([Item(True), Item(False)])
    assert not guard.needs_database([Item(True), Item(True)])
    assert not guard.needs_database([])


def test_the_session_set_up_registers_the_guard():
    assert 'tests.testdb_lock' in harness.pytest_plugins


# ---- inner runs: the order of the refusal and the session fixture ---------------------------------------------

CONFTEST = '''
from pathlib import Path
import pytest
import tests.testdb_lock as guard

guard.LOCK_DIR = Path({lock!r})

@pytest.fixture(scope='session', autouse=True)
def run_migrations():
    Path({entered!r}).write_text('entered')
    yield
'''

PROBES = '''
import pytest

def test_that_needs_the_database():
    pass

@pytest.mark.no_db
def test_that_is_pure():
    pass
'''


@pytest.fixture
def inner(pytester, tmp_path, lock_dir, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', str(Path(__file__).resolve().parents[1]))
    monkeypatch.delenv('VERWALINO_TARGET_URL', raising=False)
    entered = tmp_path / 'entered'
    pytester.makeconftest(CONFTEST.format(lock=str(lock_dir), entered=str(entered)))
    pytester.makepyfile(test_probes=PROBES)

    def run(*arguments):
        return pytester.runpytest_subprocess('-p', 'tests.testdb_lock', '-p', 'no:cacheprovider', '-q', *arguments, timeout=60)
    run.entered = entered
    return run


def test_an_unlocked_run_of_database_tests_refuses_before_the_session_fixture(inner, lock_dir):
    take(lock_dir, OTHER)
    result = inner('test_probes.py')
    assert result.ret == 4
    output = result.stdout.str() + result.stderr.str()
    assert f'held by: {OTHER}' in output and '. scripts/testdb-lock.sh' in output
    assert not inner.entered.exists()
    assert 'passed' not in output


def test_a_run_that_holds_the_lock_starts(inner, lock_dir, monkeypatch):
    take(lock_dir)
    monkeypatch.setenv(guard.HOLD_VARIABLE, HOLDER)
    result = inner('test_probes.py')
    assert result.ret == 0
    result.assert_outcomes(passed=2)
    assert inner.entered.exists()


def test_a_run_of_pure_tests_needs_no_lock(inner):
    result = inner('test_probes.py', '-m', 'no_db')
    assert result.ret == 0
    result.assert_outcomes(passed=1, deselected=1)


def test_collecting_database_tests_needs_no_lock(inner):
    # CI counts the shards with --collect-only before any lock exists.
    result = inner('test_probes.py', '--collect-only')
    assert result.ret == 0
    assert not inner.entered.exists()


def test_a_run_against_an_external_target_needs_no_lock(inner, monkeypatch):
    # The nightly self-host scenarios use their own installation and no local database.
    monkeypatch.setenv('VERWALINO_TARGET_URL', 'http://127.0.0.1:1')
    result = inner('test_probes.py')
    assert result.ret == 0
