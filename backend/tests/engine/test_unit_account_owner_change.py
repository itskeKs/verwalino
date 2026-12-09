"""The day the owners of a unit changed: the day a notice for one group of debtors stops and another begins (#1127)."""
import uuid
from datetime import date

from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import holders_on, owner_change_day

ANNA, BERND, CARLA = (uuid.uuid4() for _ in range(3))
HELD = [OwnerPeriodInput(uuid.uuid4(), ANNA, date(2020, 1, 1), date(2026, 2, 28), None),
        OwnerPeriodInput(uuid.uuid4(), BERND, date(2026, 3, 1), date(2026, 8, 31), None),
        OwnerPeriodInput(uuid.uuid4(), CARLA, date(2026, 3, 1), None, None)]


def test_the_owners_change_on_the_first_day_of_a_row_and_the_day_after_one_ends():
    # Anna to 28.02. (inclusive), Bernd and Carla from 01.03.; Bernd to 31.08.
    assert owner_change_day(HELD, date(2026, 3, 2)) == date(2026, 3, 1)
    assert owner_change_day(HELD, date(2026, 8, 31)) == date(2026, 3, 1)
    assert owner_change_day(HELD, date(2026, 9, 1)) == date(2026, 9, 1)
    assert owner_change_day(HELD, date(2026, 12, 31)) == date(2026, 9, 1)
    # The first day of the history is a change from nobody; before it nothing changed.
    assert owner_change_day(HELD, date(2026, 2, 28)) == date(2020, 1, 1)
    assert owner_change_day(HELD, date(2019, 12, 31)) is None
    assert owner_change_day([], date(2026, 3, 1)) is None


def test_a_row_that_continues_the_same_owner_is_no_change():
    split = [OwnerPeriodInput(uuid.uuid4(), ANNA, date(2020, 1, 1), date(2026, 5, 31), None),
             OwnerPeriodInput(uuid.uuid4(), ANNA, date(2026, 6, 1), None, None)]
    assert owner_change_day(split, date(2026, 12, 1)) == date(2020, 1, 1)


def test_the_holders_on_a_day_are_the_owners_of_the_rows_that_cover_it():
    assert holders_on(HELD, date(2026, 2, 28)) == frozenset({ANNA})
    assert holders_on(HELD, date(2026, 3, 1)) == frozenset({BERND, CARLA})
    assert holders_on(HELD, date(2026, 9, 1)) == frozenset({CARLA})
    assert holders_on(HELD, date(2019, 1, 1)) == frozenset()
