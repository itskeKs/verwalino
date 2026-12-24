"""A test that computes a WEG annual statement names its engine, and names only one (#1128, E3c1).

The pins are the markers (and Gherkin tags) `engine_m4_19` and `engine_m4_20` (`tests/conftest.py`): a test with none fails
where the application reads the engine version of a statement, a test with both fails alone and the session goes on.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import conftest as harness

pytest_plugins = ['pytester']
pytestmark = pytest.mark.no_db


def item(*pins):
    return SimpleNamespace(nodeid='tests/test_probe.py::test_probe', get_closest_marker=lambda name: name in pins or None)


def test_a_test_with_both_pins_fails_that_test_and_names_both():
    both = item('engine_m4_19', 'engine_m4_20')
    with pytest.raises(pytest.fail.Exception, match='engine_m4_19 and engine_m4_20'):
        harness.pytest_runtest_setup(both)
    # The protocol hook enters the engine context for it without an exception: it could only stop the session.
    with harness.statement_engine(both):
        pass


@pytest.mark.parametrize('pins', [(), ('engine_m4_19',), ('engine_m4_20',)])
def test_no_pin_and_one_pin_pass_the_set_up(pins):
    harness.pytest_runtest_setup(item(*pins))


def test_a_pin_selects_its_version():
    from app.engine.payment_placement import BLOCKS_FROM, at_least
    from app.services import weg_settlement_service as service

    real = service.ENGINE_VERSION
    for pin, expected in (('engine_m4_19', False), ('engine_m4_20', True)):
        with harness.statement_engine(item(pin)):
            assert at_least(service.ENGINE_VERSION, BLOCKS_FROM) is expected
    assert service.ENGINE_VERSION == real


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_no_pin_fails_at_every_read_of_the_version_that_decides_figures():
    from app.services import weg_settlement_service as service
    from app.services.payment_service import PaymentService
    from app.services.reserve_ledger_service import ReserveLedgerService

    real = service.ENGINE_VERSION
    message = 'requires engine_m4_19 or engine_m4_20'
    with harness.statement_engine(item()):
        assert service.ENGINE_VERSION == real        # storing it, comparing it or showing it needs no pin
        # The draft ledger, the derived paid Hausgeld, the asset reports and the finalization read the record service.
        with pytest.raises(pytest.fail.Exception, match=message):
            ReserveLedgerService(None, None, None).record_service()
        with pytest.raises(pytest.fail.Exception, match=message):
            await PaymentService(None, None, None).record_blocks(None, None, None, None, None)
        # The statement computation, a correction and the finalization enter the engine.
        with pytest.raises(pytest.fail.Exception, match=message):
            await service.WegSettlementService(None, None, None)._compute_weg_engine()
    assert service.ENGINE_VERSION == real


CONFTEST = '''
from tests.conftest import pytest_configure, pytest_runtest_protocol, pytest_runtest_setup
'''

PROBES = '''
import pytest
from app.engine.payment_placement import BLOCKS_FROM, at_least
from app.services import weg_settlement_service as service
from app.services.reserve_ledger_service import ReserveLedgerService


@pytest.mark.engine_m4_19
@pytest.mark.engine_m4_20
def test_with_both():
    pass


@pytest.mark.engine_m4_20
def test_with_one():
    assert at_least(service.ENGINE_VERSION, BLOCKS_FROM)


def test_without():
    ReserveLedgerService(None, None, None).record_service()
'''


def test_a_session_with_a_test_of_both_pins_runs_every_other_test(pytester, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', str(Path(__file__).resolve().parents[1]))
    monkeypatch.delenv('VERWALINO_TARGET_URL', raising=False)
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile(test_probes=PROBES)
    result = pytester.runpytest_subprocess('-p', 'no:cacheprovider', '-q', timeout=60)
    output = result.stdout.str() + result.stderr.str()
    assert 'INTERNALERROR' not in output
    assert 'carries engine_m4_19 and engine_m4_20' in output and 'WEG statement requires engine_m4_19 or engine_m4_20' in output
    assert result.ret == 1
    outcomes = result.parseoutcomes()
    assert (outcomes.get('passed'), outcomes.get('failed'), outcomes.get('errors')) == (1, 1, 1)
