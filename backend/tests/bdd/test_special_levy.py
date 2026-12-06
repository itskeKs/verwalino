from pathlib import Path

import pytest
from pytest_bdd import scenarios

from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

# Every scenario creates a property of its own (four a second one); together they exceed the hosted
# allowance of 20 once the browser scenarios run, so the records are released after every scenario
# instead of once per feature.
pytestmark = pytest.mark.usefixtures('period_data_cleanup')

scenarios(str(Path(__file__).resolve().parents[3] / 'features' / 'special_levy.feature'))
