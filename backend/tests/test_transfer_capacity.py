"""The one capacity table of an organization archive: its two deployment branches and the comparison with it."""
from dataclasses import fields, replace

import pytest

from app.core import transfer_capacity
from app.core.config import settings
from app.core.transfer_capacity import (
    ExceededLimit, TransferCapacity, TransferFigures, exceeded_limits, format_count, get_transfer_capacity,
)

pytestmark = pytest.mark.no_db

MIB = 1024**2
# Today's values (#1332), written out: archive 25 MiB, expanded 512 MiB, metadata 32 MiB, decoded metadata 64 MiB,
# one original 64 MiB, 10,000 members, 20,000 rows, 2 MiB per row. Step 7 of #1295 raises them.
TODAYS_VALUES = {
    "archive_bytes": 26_214_400, "expanded_bytes": 536_870_912, "metadata_bytes": 33_554_432,
    "decoded_metadata_bytes": 67_108_864, "document_bytes": 67_108_864, "members": 10_000, "rows": 20_000,
    "row_bytes": 2_097_152,
}
NAMES = list(TODAYS_VALUES)


@pytest.mark.parametrize("mode", ["hosted", "selfhost"])
def test_each_deployment_branch_returns_todays_values(monkeypatch, mode):
    monkeypatch.setattr(settings, "deployment_mode", mode)
    assert {field.name: getattr(get_transfer_capacity(), field.name) for field in fields(TransferCapacity)} == TODAYS_VALUES


def test_the_branch_is_the_deployment_fact_of_the_quota_plan(monkeypatch):
    # Today both branches hold the same values, so the branch is told apart by patching the two tables differently.
    monkeypatch.setattr(transfer_capacity, "HOSTED_CAPACITY", replace(transfer_capacity.HOSTED_CAPACITY, rows=1))
    monkeypatch.setattr(transfer_capacity, "SELFHOST_CAPACITY", replace(transfer_capacity.SELFHOST_CAPACITY, rows=2))
    monkeypatch.setattr(settings, "deployment_mode", "hosted")
    assert get_transfer_capacity().rows == 1
    monkeypatch.setattr(settings, "deployment_mode", "selfhost")
    assert get_transfer_capacity().rows == 2


def test_figures_and_capacity_name_the_same_limits():
    assert [f.name for f in fields(TransferFigures)] == [f.name for f in fields(TransferCapacity)] == NAMES


def test_a_figure_at_the_limit_is_importable_and_one_more_is_not():
    capacity = TransferCapacity(**TODAYS_VALUES)
    assert exceeded_limits(TransferFigures(**TODAYS_VALUES), capacity) == ()
    for name in NAMES:
        figures = TransferFigures(**{**TODAYS_VALUES, name: TODAYS_VALUES[name] + 1})
        assert exceeded_limits(figures, capacity) == (ExceededLimit(name, TODAYS_VALUES[name] + 1, TODAYS_VALUES[name]),)


def test_several_exceeded_limits_come_in_the_order_of_the_table():
    capacity = TransferCapacity(**TODAYS_VALUES)
    figures = TransferFigures(**{**TODAYS_VALUES, "rows": 25_000, "archive_bytes": 36 * MIB, "members": 10_001})
    assert [(e.name, e.figure, e.limit) for e in exceeded_limits(figures, capacity)] == [
        ("archive_bytes", 36 * MIB, 25 * MIB), ("members", 10_001, 10_000), ("rows", 25_000, 20_000)]


def test_counts_are_written_with_the_german_thousands_point():
    assert [format_count(n) for n in (7, 999, 10_000, 1_234_567)] == ["7", "999", "10.000", "1.234.567"]
