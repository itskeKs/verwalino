"""The owners on the day of the resolution receive the unit's Abrechnungsspitze (#901) -- hand-computed.

Example of the issue: Anna owns unit 1 until 30.06.2026, Bernd from 01.07.2026 until 28.02.2027, Clara from
01.03.2027; the meeting of 20.04.2027 resolves the statement 2026 with a Spitze of 1,500.00 EUR for the unit.
Clara receives it. Co-owners share it by their shares of that day, the cent that cannot be split goes to the first
co-owner by owner id (ADR-0005, like the key date of #899). Pure functions -- no DB.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.engine.types import OwnerPeriodInput, UnitInput
from app.engine.weg import WegShareSumError, WegValidationError, spitze_recipients_on

pytestmark = pytest.mark.no_db

UNIT_ID = uuid.UUID(int=0x100)
UNIT = UnitInput(id=UNIT_ID, number="1", usage_type="WOHNUNG")
ANNA, BERND, CLARA = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)


def owned(owner, start, end=None, share=None):
    return OwnerPeriodInput(unit_id=UNIT_ID, owner_profile_id=owner, valid_from=start, valid_to=end,
                            mea_share=Decimal(share) if share else None)


# Anna until 30.06.2026, Bernd from 01.07.2026 until 28.02.2027, Clara from 01.03.2027 (inclusive bounds).
SALES = [owned(ANNA, date(2020, 1, 1), date(2026, 6, 30)), owned(BERND, date(2026, 7, 1), date(2027, 2, 28)),
         owned(CLARA, date(2027, 3, 1))]


def received(history, spitze, day):
    return [(r.owner_profile_id, r.amount) for r in spitze_recipients_on(UNIT, history, Decimal(spitze), day)]


def test_the_owner_on_the_day_of_the_resolution_receives_the_whole_spitze_not_the_owner_of_the_year_end():
    # The statement year ended on 31.12.2026 with Bernd as owner; the meeting is on 20.04.2027: Clara.
    assert received(SALES, "1500.00", date(2027, 4, 20)) == [(CLARA, Decimal("1500.00"))]


@pytest.mark.parametrize("day,owner", [
    (date(2026, 6, 30), ANNA),    # the last day of Anna
    (date(2026, 7, 1), BERND),    # the first day of Bernd
    (date(2027, 2, 28), BERND),   # the last day of Bernd
    (date(2027, 3, 1), CLARA),    # the first day of Clara, who owned the unit on no day of the statement period
])
def test_the_bounds_of_an_ownership_are_inclusive_on_both_days(day, owner):
    assert received(SALES, "1500.00", day) == [(owner, Decimal("1500.00"))]


def test_a_sale_from_the_day_of_the_resolution_gives_the_spitze_to_the_buyer():
    history = [owned(BERND, date(2026, 7, 1), date(2027, 4, 19)), owned(CLARA, date(2027, 4, 20))]
    assert received(history, "1500.00", date(2027, 4, 20)) == [(CLARA, Decimal("1500.00"))]
    # The day before, Bernd still owns it.
    assert received(history, "1500.00", date(2027, 4, 19)) == [(BERND, Decimal("1500.00"))]


def test_a_resolution_before_the_sale_gives_the_spitze_to_the_seller():
    # 15.02.2027: Bernd owns the unit for two more weeks; Clara is no recipient yet.
    assert received(SALES, "1500.00", date(2027, 2, 15)) == [(BERND, Decimal("1500.00"))]


def test_a_resolution_dated_before_the_end_of_the_period_gives_it_to_the_owner_of_that_day():
    # A resolution of 15.03.2026 on a statement 2026 (its day lies inside the period): Anna, not the owner of 31.12.
    assert received(SALES, "1500.00", date(2026, 3, 15)) == [(ANNA, Decimal("1500.00"))]


def test_a_credit_goes_to_the_owner_of_the_day_as_a_credit():
    assert received(SALES, "-1200.00", date(2027, 4, 20)) == [(CLARA, Decimal("-1200.00"))]


def test_a_spitze_of_zero_still_names_the_owner_of_the_day():
    assert received(SALES, "0.00", date(2027, 4, 20)) == [(CLARA, Decimal("0.00"))]


@pytest.mark.parametrize("spitze,halves", [
    ("1500.01", ("750.01", "750.00")),   # the cent goes to the first co-owner by owner id
    ("1500.00", ("750.00", "750.00")),
    # -750.005 each: the floors -750.01 add up to -1,500.02, one cent goes back to the first of the equal remainders.
    ("-1500.01", ("-750.00", "-750.01")),
    ("0.01", ("0.01", "0.00")),
])
def test_co_owners_of_the_day_split_the_spitze_to_the_cent(spitze, halves):
    history = [owned(BERND, date(2020, 1, 1), share="50"), owned(CLARA, date(2020, 1, 1), share="50")]
    got = received(history, spitze, date(2027, 4, 20))
    assert [owner for owner, _ in got] == [BERND, CLARA]
    assert [amount for _, amount in got] == list(map(Decimal, halves))
    assert sum((amount for _, amount in got), Decimal("0.00")) == Decimal(spitze)


def test_co_owners_with_unequal_shares_split_a_credit_by_largest_remainder():
    # -1,000.01 at 60 / 40: exact shares -600.006 and -400.004; the floors -600.01 and -400.01 add up to
    # -1,000.02, so one cent goes back to the larger remainder: Bernd -600.01, Clara -400.00.
    history = [owned(BERND, date(2020, 1, 1), share="60"), owned(CLARA, date(2020, 1, 1), share="40")]
    assert received(history, "-1000.01", date(2027, 4, 20)) == [(BERND, Decimal("-600.01")), (CLARA, Decimal("-400.00"))]


def test_only_the_co_owners_of_that_day_share_the_spitze():
    # Bernd and Clara co-own from 2020; on 20.04.2027 Clara has left (until 31.03.2027) and Dora has joined.
    dora = uuid.UUID(int=4)
    history = [owned(BERND, date(2020, 1, 1), share="50"), owned(CLARA, date(2020, 1, 1), date(2027, 3, 31), share="50"),
               owned(dora, date(2027, 4, 1), share="50")]
    assert received(history, "1000.00", date(2027, 4, 20)) == [(BERND, Decimal("500.00")), (dora, Decimal("500.00"))]
    assert received(history, "1000.00", date(2027, 3, 31)) == [(BERND, Decimal("500.00")), (CLARA, Decimal("500.00"))]


def test_a_sole_owner_bears_the_whole_spitze_whatever_his_share_says():
    assert received([owned(CLARA, date(2020, 1, 1), share="37.5")], "100.00", date(2027, 4, 20)) == [
        (CLARA, Decimal("100.00"))]


def test_a_unit_with_shares_that_do_not_add_up_is_refused():
    history = [owned(BERND, date(2020, 1, 1), share="50"), owned(CLARA, date(2020, 1, 1), share="40")]
    with pytest.raises(WegShareSumError) as refusal:
        spitze_recipients_on(UNIT, history, Decimal("100.00"), date(2027, 4, 20))
    assert (refusal.value.unit_number, refusal.value.share_sum) == ("1", Decimal("90"))


def test_a_day_without_an_owner_is_refused_not_invented():
    # Clara's start is not entered: nobody owns the unit on 20.04.2027.
    history = [owned(ANNA, date(2020, 1, 1), date(2026, 6, 30)), owned(BERND, date(2026, 7, 1), date(2027, 2, 28))]
    with pytest.raises(WegValidationError, match="No ownership record covers unit"):
        spitze_recipients_on(UNIT, history, Decimal("1500.00"), date(2027, 4, 20))


def test_an_ownership_of_another_unit_is_no_owner_of_this_one():
    other = OwnerPeriodInput(unit_id=uuid.UUID(int=0x200), owner_profile_id=CLARA, valid_from=date(2020, 1, 1),
                             valid_to=None)
    with pytest.raises(WegValidationError):
        spitze_recipients_on(UNIT, [other], Decimal("1500.00"), date(2027, 4, 20))
