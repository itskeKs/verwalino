"""The owners on the day of the resolution receive the unit's Abrechnungsspitze (#901) -- hand-computed.

Example of the issue: Anna owns unit 1 until 30.06.2026, Bernd from 01.07.2026 until 28.02.2027, Clara from
01.03.2027; the meeting of 20.04.2027 resolves the statement 2026 with a Spitze of 1,500.00 EUR for the unit.
Clara receives it. Co-owners share it by their shares of that day, the cent that cannot be split goes to the first
co-owner by owner id (ADR-0005, like the key date of #899). A sole owner of that day whose stored MEA-Anteil is neither
empty, 1 nor 100 is refused like on the key date of the statement (#747, #1219). Pure functions -- no DB.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.engine.types import OwnerPeriodInput, UnitInput
from app.engine.weg import WegShareSumError, WegSoleOwnerShareError, WegValidationError, spitze_recipients_on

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


@pytest.mark.parametrize("share", [None, "1", "1.000000", "100", "100.000000"])
@pytest.mark.parametrize("spitze", ["100.00", "-100.00", "0.00"])
def test_a_sole_owner_with_an_empty_1_or_100_share_bears_the_whole_spitze(share, spitze):
    # Whole unit = the whole Spitze, a credit as a credit, whichever of the three ways the owner's one share is written.
    assert received([owned(CLARA, date(2020, 1, 1), share=share)], spitze, date(2027, 4, 20)) == [
        (CLARA, Decimal(spitze))]


@pytest.mark.parametrize("share", ["50", "37.5", "0.5", "99.999999", "100.000001", "0", "-100"])
@pytest.mark.parametrize("spitze", ["1500.00", "-1200.00", "0.00"])
def test_a_sole_owner_of_the_day_with_any_other_share_is_refused_whatever_the_spitze(share, spitze):
    # Clara is alone on 20.04.2027 but the entry says 50: a co-owner list with a gap or a buy-out with a stale share
    # (#747); the engine cannot tell which, so it stops and names the unit, the owner and the day (#1219).
    day = date(2027, 4, 20)
    with pytest.raises(WegSoleOwnerShareError) as refusal:
        spitze_recipients_on(UNIT, [owned(CLARA, date(2020, 1, 1), share=share)], Decimal(spitze), day)
    error = refusal.value
    assert (error.unit_id, error.unit_number, error.owner_profile_id) == (UNIT_ID, "1", CLARA)
    assert (error.span_start, error.span_end, error.mea_share) == (day, day, Decimal(share))
    assert isinstance(error, WegValidationError) and not isinstance(error, WegShareSumError)


def test_a_co_owner_who_leaves_makes_the_remaining_share_stale_on_the_day_of_the_resolution():
    # Bernd 50 / Clara 50 until 28.02.2027: 750.00 each on 15.02. On 15.03. Clara is alone with her stored 50.
    history = [owned(BERND, date(2020, 1, 1), date(2027, 2, 28), share="50"), owned(CLARA, date(2020, 1, 1), share="50")]
    assert received(history, "1500.00", date(2027, 2, 15)) == [(BERND, Decimal("750.00")), (CLARA, Decimal("750.00"))]
    with pytest.raises(WegSoleOwnerShareError) as refusal:
        spitze_recipients_on(UNIT, history, Decimal("1500.00"), date(2027, 3, 15))
    assert (refusal.value.owner_profile_id, refusal.value.span_start, refusal.value.mea_share) == (
        CLARA, date(2027, 3, 15), Decimal("50"))


def test_co_owners_whose_shares_add_up_to_1_are_no_sole_owner_and_split_the_spitze():
    history = [owned(BERND, date(2020, 1, 1), share="0.6"), owned(CLARA, date(2020, 1, 1), share="0.4")]
    assert received(history, "1000.00", date(2027, 4, 20)) == [(BERND, Decimal("600.00")), (CLARA, Decimal("400.00"))]


def test_the_stale_share_of_the_buyer_counts_from_the_day_of_the_sale_and_not_a_day_before():
    # Bernd (no share) until 19.04.2027, Clara with a stale 50 from 20.04.2027: the sale day is Clara's.
    history = [owned(BERND, date(2026, 7, 1), date(2027, 4, 19)), owned(CLARA, date(2027, 4, 20), share="50")]
    assert received(history, "1500.00", date(2027, 4, 19)) == [(BERND, Decimal("1500.00"))]
    with pytest.raises(WegSoleOwnerShareError) as refusal:
        spitze_recipients_on(UNIT, history, Decimal("1500.00"), date(2027, 4, 20))
    assert refusal.value.owner_profile_id == CLARA


def test_the_stale_share_of_the_seller_counts_up_to_the_day_of_the_sale_and_not_after_it():
    # Bernd with a stale 50 until 20.04.2027 (inclusive), Clara from 21.04.2027: on 20.04. Bernd is the owner of the day.
    history = [owned(BERND, date(2026, 7, 1), date(2027, 4, 20), share="50"), owned(CLARA, date(2027, 4, 21))]
    with pytest.raises(WegSoleOwnerShareError) as refusal:
        spitze_recipients_on(UNIT, history, Decimal("1500.00"), date(2027, 4, 20))
    assert refusal.value.owner_profile_id == BERND
    assert received(history, "1500.00", date(2027, 4, 21)) == [(CLARA, Decimal("1500.00"))]


def test_a_stale_share_of_an_owner_before_the_day_is_not_looked_at():
    # Anna's 50 ended long before 20.04.2027 and Bernd's neither: only the owner of the day counts.
    history = [owned(ANNA, date(2020, 1, 1), date(2026, 6, 30), share="50"), owned(BERND, date(2026, 7, 1), share="100")]
    assert received(history, "1500.00", date(2027, 4, 20)) == [(BERND, Decimal("1500.00"))]


def test_a_unit_with_shares_that_do_not_add_up_is_refused():
    history = [owned(BERND, date(2020, 1, 1), share="50"), owned(CLARA, date(2020, 1, 1), share="40")]
    with pytest.raises(WegShareSumError) as refusal:
        spitze_recipients_on(UNIT, history, Decimal("100.00"), date(2027, 4, 20))
    assert (refusal.value.unit_number, refusal.value.share_sum) == ("1", Decimal("90"))


def test_a_day_without_an_owner_is_refused_not_invented():
    # Clara's start is not entered: nobody owns the unit on 20.04.2027.
    history = [owned(ANNA, date(2020, 1, 1), date(2026, 6, 30)), owned(BERND, date(2026, 7, 1), date(2027, 2, 28))]
    refusal = ("Bei Einheit 1: Vom 20.04.2027 bis 20.04.2027 ist kein Eigentümer erfasst. "
               "Bitte ergänzen Sie die Eigentümer-Historie der Einheit.")
    with pytest.raises(WegValidationError, match=re.escape(refusal)):
        spitze_recipients_on(UNIT, history, Decimal("1500.00"), date(2027, 4, 20))


def test_an_ownership_of_another_unit_is_no_owner_of_this_one():
    other = OwnerPeriodInput(unit_id=uuid.UUID(int=0x200), owner_profile_id=CLARA, valid_from=date(2020, 1, 1),
                             valid_to=None)
    with pytest.raises(WegValidationError):
        spitze_recipients_on(UNIT, [other], Decimal("1500.00"), date(2027, 4, 20))
