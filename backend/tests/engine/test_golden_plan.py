"""Golden tests for the M4 Wirtschaftsplan + Vermoegensbericht engines.

m4-weg-abrechnung.md section 9.1 #8 (plan -> monthly rates) and section 6
(Vermoegensbericht). Hand-computed, exact cents.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import math
import random
import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from app.engine import weg as weg_engine
from app.engine.types import (
    AssetItemInput,
    BankBalanceInput,
    OwnerPeriodInput,
    PlannedCostInput,
    PropertyInput,
    ReserveInput,
    UnitInput,
    VermoegensberichtInput,
    WirtschaftsplanInput,
)
from app.engine.vermoegensbericht import build_vermoegensbericht
from app.engine.weg import WegValidationError
from app.engine.wirtschaftsplan import compute_wirtschaftsplan

pytestmark = pytest.mark.no_db

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def _plan_owner(result, owner_id):
    return next(o for o in result.owners if o.owner_profile_id == owner_id)


# ===========================================================================
# Golden 8: Wirtschaftsplan -> 12 monthly rates (m4 section 9.1 #8)
#   geplante Kosten 11.999,00 + Ruecklagenzufuehrung 1,00 = 12.000,00;
#   MEA 600/400 -> Jahresvorschuss 7200/4800 -> Monatsraten 600,00/400,00.
# ===========================================================================
class TestGolden8PlanMonthlyClean:
    def _scenario(self):
        u1, u2 = _U(11), _U(12)
        oa, ob = _U(21), _U(22)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("600")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("400")),
        )
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=oa, valid_from=date(2000, 1, 1), valid_to=None),
            OwnerPeriodInput(unit_id=u2, owner_profile_id=ob, valid_from=date(2000, 1, 1), valid_to=None),
        )
        planned = (
            PlannedCostInput(
                category_id=_U(91), category_code="HEIZUNG", label="Bewirtschaftung",
                planned_amount=Decimal("11999.00"), distribution_key="MEA",
                cost_group="UMLAGEFAEHIG",
            ),
        )
        return WirtschaftsplanInput(
            plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, planned_costs=planned,
            reserve_contribution_total=Decimal("1.00"),
        )

    def test_annual_and_monthly(self):
        r = compute_wirtschaftsplan(self._scenario())
        # Total volume 12000. Owner A 600/1000 = 7200; B 400/1000 = 4800.
        assert r.total_advance_volume == Decimal("12000.00")
        a = _plan_owner(r, _U(21))
        b = _plan_owner(r, _U(22))
        assert a.annual_advance == Decimal("7200.00")
        assert b.annual_advance == Decimal("4800.00")
        # Monthly: 7200/12 = 600.00 ; 4800/12 = 400.00.
        assert a.monthly_amount == Decimal("600.00")
        assert b.monthly_amount == Decimal("400.00")
        assert sum(a.monthly_rates, Decimal("0.00")) == Decimal("7200.00")
        assert sum(b.monthly_rates, Decimal("0.00")) == Decimal("4800.00")
        assert len(a.monthly_rates) == 12

    def test_subtotals(self):
        r = compute_wirtschaftsplan(self._scenario())
        assert r.subtotal_umlagefaehig == Decimal("11999.00")
        assert r.subtotal_nicht_umlagefaehig == Decimal("0.00")
        assert r.reserve_contribution_total == Decimal("1.00")


# ===========================================================================
# Golden 8b: "krummer" Jahresvorschuss 7201.00 -> 12 rates summengenau.
#   7201/12 = 600.0833... -> 600.08 * 12 = 7200.96, remainder 4 cents to the
#   first 4 months -> 4x 600.09 + 8x 600.08, Σ = 7201.00.
# ===========================================================================
class TestGolden8bPlanMonthlyOdd:
    def _scenario(self):
        u1 = _U(11)
        oa = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=oa, valid_from=date(2000, 1, 1), valid_to=None),
        )
        planned = (
            PlannedCostInput(
                category_id=_U(91), category_code="HEIZUNG", label="x",
                planned_amount=Decimal("7201.00"), distribution_key="MEA",
                cost_group="UMLAGEFAEHIG",
            ),
        )
        return WirtschaftsplanInput(
            plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, planned_costs=planned,
        )

    def test_rates_sum_exact(self):
        r = compute_wirtschaftsplan(self._scenario())
        a = _plan_owner(r, _U(21))
        assert a.annual_advance == Decimal("7201.00")
        assert sum(a.monthly_rates, Decimal("0.00")) == Decimal("7201.00")
        # 4 months get the extra cent (600.09), 8 months 600.08.
        rates = sorted(a.monthly_rates)
        assert rates.count(Decimal("600.08")) == 8
        assert rates.count(Decimal("600.09")) == 4


# ===========================================================================
# Golden 8c: a plan shorter than twelve months charges ITS WHOLE amount (#602).
#   One instalment per calendar month the period touches (at most twelve); the
#   largest-remainder cents go to the first instalments; the instalments sum to
#   the annual advance. Expected values are hand-computed from the domain:
#   a plan of 3,000.00 over July..September is 3 x 1,000.00, never 3 x 250.00.
# ===========================================================================
def _short_plan(start, end, amount, *, reserve="0.00"):
    unit, owner = _U(11), _U(21)
    return WirtschaftsplanInput(
        plan_year=start.year, period_start=start, period_end=end,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=(UnitInput(id=unit, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),),
        owner_periods=(OwnerPeriodInput(unit_id=unit, owner_profile_id=owner,
                                        valid_from=date(2000, 1, 1), valid_to=None),),
        planned_costs=(PlannedCostInput(category_id=_U(91), category_code="HEIZUNG", label="x",
                                        planned_amount=Decimal(amount), distribution_key="MEA",
                                        cost_group="UMLAGEFAEHIG"),),
        reserve_contribution_total=Decimal(reserve),
    )


def _rates(*parts):
    """('142.86', 5), ('142.85', 2) -> five and two instalments."""
    return tuple(Decimal(amount) for amount, count in parts for _ in range(count))


@pytest.mark.parametrize("start,end,amount,rates", [
    # twelve months keep today's instalments
    (date(2025, 1, 1), date(2025, 12, 31), "12000.00", _rates(("1000.00", 12))),
    (date(2025, 1, 1), date(2025, 12, 31), "1000.00", _rates(("83.34", 4), ("83.33", 8))),
    # one month charges the whole amount at once
    (date(2025, 7, 1), date(2025, 7, 31), "3000.00", _rates(("3000.00", 1))),
    # the issue: three months of 3,000.00
    (date(2025, 7, 1), date(2025, 9, 30), "3000.00", _rates(("1000.00", 3))),
    # cents of an uneven amount go to the first instalments
    (date(2025, 7, 1), date(2025, 9, 30), "1000.00", _rates(("333.34", 1), ("333.33", 2))),
    (date(2025, 1, 1), date(2025, 5, 31), "1000.01", _rates(("200.01", 1), ("200.00", 4))),
    (date(2025, 1, 1), date(2025, 7, 31), "1000.00", _rates(("142.86", 5), ("142.85", 2))),
    (date(2025, 1, 1), date(2025, 11, 30), "1000.00", _rates(("90.91", 10), ("90.90", 1))),
    # a year end inside the plan
    (date(2025, 11, 1), date(2026, 1, 31), "2500.00", _rates(("833.34", 1), ("833.33", 2))),
    # a first and a last month that are only partly covered still count as whole months
    (date(2025, 7, 15), date(2025, 9, 10), "3000.00", _rates(("1000.00", 3))),
    # twelve months from the 15th touch thirteen calendar months: twelve instalments
    (date(2025, 7, 15), date(2026, 7, 14), "12000.00", _rates(("1000.00", 12))),
    # a zero plan is zero in every instalment, not an error and not a missing plan
    (date(2025, 7, 1), date(2025, 9, 30), "0.00", _rates(("0.00", 3))),
])
def test_a_short_plan_spreads_its_whole_amount_over_its_months(start, end, amount, rates):
    owner = compute_wirtschaftsplan(_short_plan(start, end, amount)).owners[0]
    assert owner.annual_advance == Decimal(amount)
    assert owner.monthly_rates == rates
    assert owner.monthly_amount == rates[0]
    assert sum(owner.monthly_rates, Decimal("0.00")) == Decimal(amount)


def test_a_short_plan_with_several_positions_units_and_a_reserve_loses_no_cent():
    # Planned costs 5,000.00 + 2,500.00 and reserve 1,500.01 = 9,000.01 over four months
    # (September..December), MEA 600/400: 5,400.006 and 3,600.004 -> the one spare cent goes
    # to the larger remainder (owner A); 5,400.01 / 4 = 1,350.0025 -> the cent to the first month.
    units = (UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("600")),
             UnitInput(id=_U(12), number="2", usage_type="WOHNUNG", mea=Decimal("400")))
    owners = (OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None),
              OwnerPeriodInput(unit_id=_U(12), owner_profile_id=_U(22), valid_from=date(2000, 1, 1), valid_to=None))
    planned = (
        PlannedCostInput(category_id=_U(91), category_code="HEIZUNG", label="Heizung",
                         planned_amount=Decimal("5000.00"), distribution_key="MEA", cost_group="UMLAGEFAEHIG"),
        PlannedCostInput(category_id=_U(92), category_code="VERWALTUNG", label="Verwaltung",
                         planned_amount=Decimal("2500.00"), distribution_key="MEA",
                         cost_group="NICHT_UMLAGEFAEHIG"),
    )
    result = compute_wirtschaftsplan(WirtschaftsplanInput(
        plan_year=2025, period_start=date(2025, 9, 1), period_end=date(2025, 12, 31),
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=units, owner_periods=owners, planned_costs=planned,
        reserve_contribution_total=Decimal("1500.01")))
    a, b = _plan_owner(result, _U(21)), _plan_owner(result, _U(22))
    assert result.total_advance_volume == Decimal("9000.01")
    assert (a.annual_advance, b.annual_advance) == (Decimal("5400.01"), Decimal("3600.00"))
    assert a.monthly_rates == _rates(("1350.01", 1), ("1350.00", 3))
    assert b.monthly_rates == _rates(("900.00", 4))
    assert sum((r for o in result.owners for r in o.monthly_rates), Decimal("0.00")) == Decimal("9000.01")


def test_the_plan_engine_still_refuses_a_negative_planned_amount_in_a_short_plan():
    with pytest.raises(WegValidationError):
        compute_wirtschaftsplan(_short_plan(date(2025, 7, 1), date(2025, 9, 30), "-3000.00"))


# ===========================================================================
# Co-owner shares (#678): the plan splits a unit by the shares of the owners active at
# period_start, so it refuses them under the settlement's rule (#404): the sum is 1 or 100
# within the stored rounding. Hand values, 2025: unit 1 (500 MEA) belongs to Anna alone,
# unit 2 (500 MEA) to `unit2_owners`; a plan of 1,000.00 gives each unit 500.00.
# ===========================================================================
BERND, CARLA, DORA = _U(31), _U(32), _U(33)


def _co_owned_plan(unit2_owners, *, start=YEAR_START):
    """Two units of 500 MEA: unit 1 owned by Anna alone, unit 2 by `unit2_owners`.

    `unit2_owners` is a list of (owner id, share, valid_from, valid_to); shares are
    strings or None, as they are stored in ownership_history.mea_share.
    """
    u1, u2 = _U(11), _U(12)
    owners = [OwnerPeriodInput(unit_id=u1, owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None)]
    for owner, share, valid_from, valid_to in unit2_owners:
        owners.append(OwnerPeriodInput(unit_id=u2, owner_profile_id=owner, valid_from=valid_from,
                                       valid_to=valid_to, mea_share=None if share is None else Decimal(share)))
    return WirtschaftsplanInput(
        plan_year=start.year, period_start=start, period_end=YEAR_END,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=(UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("500")),
               UnitInput(id=u2, number="2", usage_type="WOHNUNG", mea=Decimal("500"))),
        owner_periods=tuple(owners),
        planned_costs=(PlannedCostInput(category_id=_U(91), category_code="HEIZUNG", label="x",
                                        planned_amount=Decimal("1000.00"), distribution_key="MEA",
                                        cost_group="UMLAGEFAEHIG"),),
    )


def _whole_year(owner, share):
    return (owner, share, date(2000, 1, 1), None)


def _advances(result):
    return {o.owner_profile_id: (o.annual_advance, o.monthly_rates) for o in result.owners}


class TestPlanCoOwnerShares:
    @pytest.mark.parametrize("shares,total", [
        (("50", "30"), "80"),
        (("33.33", "33.33", "33.33"), "99.99"),
        (("1", "1"), "2"),
        (("0.6", "0.3"), "0.9"),
        (("50", "60"), "110"),
    ])
    def test_shares_adding_up_to_neither_one_nor_hundred_are_refused(self, shares, total):
        owners = [_whole_year(o, s) for o, s in zip((BERND, CARLA, DORA), shares)]
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_wirtschaftsplan(_co_owned_plan(owners))
        exc = caught.value
        assert isinstance(exc, WegValidationError)
        assert (exc.unit_id, exc.unit_number) == (_U(12), "2")
        assert (exc.span_start, exc.span_end) == (YEAR_START, YEAR_START)
        assert exc.share_sum == Decimal(total)

    @pytest.mark.parametrize("shares", [
        ("60", "40"), ("0.6", "0.4"), ("50", "50"), ("0.5", "0.5"),
        ("0.333333", "0.666667"), ("33.333333", "66.666667"),
        ("0.333333", "0.333333", "0.333333"), ("33.333333", "33.333333", "33.333333"),
        ("20", "30", "50"),
    ])
    def test_shares_adding_up_to_one_or_hundred_within_stored_rounding_are_accepted(self, shares):
        owners = [_whole_year(o, s) for o, s in zip((BERND, CARLA, DORA), shares)]
        r = compute_wirtschaftsplan(_co_owned_plan(owners))
        advances = _advances(r)
        assert sum((a for a, _ in advances.values()), Decimal("0.00")) == Decimal("1000.00")
        assert advances[_U(21)][0] == Decimal("500.00")
        total_share = sum((Decimal(s) for s in shares), Decimal(0))
        for owner, share in zip((BERND, CARLA, DORA), shares):
            exact = Fraction(500) * Fraction(Decimal(share)) / Fraction(total_share)
            assert abs(Fraction(advances[owner][0]) - exact) < Fraction(1, 100)

    def test_percent_and_fractions_give_the_same_split(self):
        halves = compute_wirtschaftsplan(_co_owned_plan([_whole_year(BERND, "0.5"), _whole_year(CARLA, "0.5")]))
        percent = compute_wirtschaftsplan(_co_owned_plan([_whole_year(BERND, "50"), _whole_year(CARLA, "50")]))
        assert _advances(halves) == _advances(percent)
        assert _advances(percent)[BERND][0] == _advances(percent)[CARLA][0] == Decimal("250.00")

    @pytest.mark.parametrize("share", [None, "1", "100", "80", "0.3", "0"])
    def test_a_sole_owner_is_not_checked_whatever_the_share(self, share):
        r = compute_wirtschaftsplan(_co_owned_plan([_whole_year(BERND, share)]))
        assert _advances(r)[BERND][0] == Decimal("500.00")

    def test_only_the_owners_active_at_period_start_are_counted(self):
        # Carla (0.3) ended before the plan started; Dora (0.3) starts after it. At 01.01.2025
        # Bernd 0.5 and Eva 0.5 are the co-owners: they add up to 1, Carla and Dora are not looked at.
        eva = _U(34)
        r = compute_wirtschaftsplan(_co_owned_plan([
            _whole_year(BERND, "0.5"),
            (CARLA, "0.3", date(2000, 1, 1), date(2024, 12, 31)),
            (eva, "0.5", date(2024, 6, 1), None),
            (DORA, "0.3", date(2025, 7, 1), None),
        ]))
        assert set(_advances(r)) == {_U(21), BERND, eva}
        assert _advances(r)[BERND][0] == _advances(r)[eva][0] == Decimal("250.00")

    def test_the_owners_of_the_day_the_plan_starts_are_the_ones_counted(self):
        # A plan starting 01.07.2025: Carla (0.5 until 30.06.) is gone, Bernd 0.5 and Dora 0.3 from 01.07.
        with pytest.raises(weg_engine.WegShareSumError) as caught:
            compute_wirtschaftsplan(_co_owned_plan([
                _whole_year(BERND, "0.5"),
                (CARLA, "0.5", date(2000, 1, 1), date(2025, 6, 30)),
                (DORA, "0.3", date(2025, 7, 1), None),
            ], start=date(2025, 7, 1)))
        assert (caught.value.span_start, caught.value.span_end, caught.value.share_sum) == (
            date(2025, 7, 1), date(2025, 7, 1), Decimal("0.8"))

    NO_POSITIVE_SHARE = ("Bei Einheit 2 fehlt zum Planbeginn für einen Miteigentümer ein MEA-Anteil größer als 0. "
                         "Bitte ergänzen Sie ihn in der Eigentümer-Historie der Einheit.")
    NO_POSITIVE_SUM = ("Einheit 2 hat zum Planbeginn mehrere Eigentümer, aber die Summe ihrer MEA-Anteile ist nicht "
                       "größer als 0. Bitte ergänzen oder korrigieren Sie die Anteile in der Eigentümer-Historie "
                       "der Einheit.")

    @pytest.mark.parametrize("shares,message", [
        ((None, "0.5"), NO_POSITIVE_SHARE),
        (("0.5", None), NO_POSITIVE_SHARE),
        (("0.5", "0"), NO_POSITIVE_SHARE),
        (("1.5", "-0.5"), NO_POSITIVE_SHARE),
        ((None, None), NO_POSITIVE_SUM),
    ])
    def test_missing_or_non_positive_shares_keep_their_own_error(self, shares, message):
        with pytest.raises(WegValidationError, match=re.escape(message)) as caught:
            compute_wirtschaftsplan(_co_owned_plan([_whole_year(BERND, shares[0]), _whole_year(CARLA, shares[1])]))
        assert not isinstance(caught.value, weg_engine.WegShareSumError)

    def test_the_plan_reads_the_scales_and_the_tolerance_of_the_settlement(self, monkeypatch):
        owners = [_whole_year(BERND, "500"), _whole_year(CARLA, "500")]
        with pytest.raises(weg_engine.WegShareSumError):
            compute_wirtschaftsplan(_co_owned_plan(owners))
        monkeypatch.setattr(weg_engine, "SHARE_SUM_SCALES", (Decimal(1), Decimal(100), Decimal(1000)))
        assert _advances(compute_wirtschaftsplan(_co_owned_plan(owners)))[BERND][0] == Decimal("250.00")
        near = [_whole_year(BERND, "0.5"), _whole_year(CARLA, "0.50001")]
        with pytest.raises(weg_engine.WegShareSumError):
            compute_wirtschaftsplan(_co_owned_plan(near))
        monkeypatch.setattr(weg_engine, "SHARE_ROUNDING_NOISE", Decimal("0.00001"))
        assert BERND in _advances(compute_wirtschaftsplan(_co_owned_plan(near)))


# ===========================================================================
# Plan rounding: every amount of the plan is rounded commercially (HALF_UP,
# ADR-0005) once, to the cent, through the central round_money.
# ===========================================================================
class TestPlanRoundsCommercially:
    def _plan(self, umlagefaehig, nicht_umlagefaehig, reserve):
        unit = UnitInput(id=_U(11), number="1", usage_type="WOHNUNG", mea=Decimal("1000"))
        owner = OwnerPeriodInput(unit_id=_U(11), owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None)
        planned = tuple(
            PlannedCostInput(category_id=_U(90 + i), category_code=code, label=code.title(), planned_amount=Decimal(amount),
                             distribution_key="MEA", cost_group=group)
            for i, (code, amount, group) in enumerate([("HEIZUNG", umlagefaehig, "UMLAGEFAEHIG"),
                                                       ("VERWALTUNG", nicht_umlagefaehig, "NICHT_UMLAGEFAEHIG")]))
        return WirtschaftsplanInput(
            plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=(unit,), owner_periods=(owner,), planned_costs=planned, reserve_contribution_total=Decimal(reserve))

    def test_cent_amounts_keep_every_total(self):
        # 1234.56 + 78.90 + 321.00 = 1634.46; 1634.46 / 12 = 136.205 -> 136.20 * 12 = 1634.40, 6 cents go to 6 months.
        r = compute_wirtschaftsplan(self._plan("1234.56", "78.90", "321.00"))
        assert [(ln.line_type, ln.amount) for ln in r.planned_lines] == [
            ("PLANNED_COST", Decimal("1234.56")), ("PLANNED_COST", Decimal("78.90")),
            ("RESERVE_CONTRIBUTION", Decimal("321.00"))]
        assert (r.subtotal_umlagefaehig, r.subtotal_nicht_umlagefaehig, r.reserve_contribution_total) == (
            Decimal("1234.56"), Decimal("78.90"), Decimal("321.00"))
        assert r.total_advance_volume == Decimal("1634.46")
        (owner,) = r.owners
        assert owner.annual_advance == Decimal("1634.46")
        assert owner.monthly_rates == (Decimal("136.21"),) * 6 + (Decimal("136.20"),) * 6
        assert sum(owner.monthly_rates, Decimal("0.00")) == owner.annual_advance

    def test_a_half_cent_after_an_even_digit_rounds_up(self):
        # 100.125 -> 100.13, 50.125 -> 50.13, 0.125 -> 0.13 (half-even would give .12 for each). The lines are what the
        # document shows, so the volume is their sum: 100.13 + 50.13 + 0.13 = 150.39; 150.39 / 12 = 12.5325 ->
        # 12.53 * 12 = 150.36, 3 cents go to 3 months.
        r = compute_wirtschaftsplan(self._plan("100.125", "50.125", "0.125"))
        assert [ln.amount for ln in r.planned_lines] == [Decimal("100.13"), Decimal("50.13"), Decimal("0.13")]
        assert (r.subtotal_umlagefaehig, r.subtotal_nicht_umlagefaehig, r.reserve_contribution_total) == (
            Decimal("100.13"), Decimal("50.13"), Decimal("0.13"))
        assert r.total_advance_volume == sum((ln.amount for ln in r.planned_lines), Decimal("0.00")) == Decimal("150.39")
        (owner,) = r.owners
        assert owner.annual_advance == Decimal("150.39")
        assert owner.monthly_rates == (Decimal("12.54"),) * 3 + (Decimal("12.53"),) * 9
        assert sum(owner.monthly_rates, Decimal("0.00")) == owner.annual_advance

    def test_a_negative_planned_amount_is_refused_so_no_negative_half_cent_is_rounded(self):
        refusal = ("Die Position „Heizung“ hat mit -0,125 € einen negativen Betrag. "
                   "Bitte geben Sie einen Betrag ab 0,00 € an.")
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_wirtschaftsplan(self._plan("-0.125", "0.00", "0.00"))


# ===========================================================================
# MEA shares of the plan (#1254): the cents are distributed by the exact MEA of the units (and the
# exact shares of their co-owners), never by a rounded quotient of them. Hand figures, 2025.
# ===========================================================================
def _mea_plan(meas, total, *, co_owned=None):
    """One unit per entry of `meas` (unit i: _U(100 + i), sole owner _U(200 + i)) and a plan of `total`.

    `co_owned` maps a unit index to [(owner id, share)], which replaces its sole owner.
    """
    units = tuple(UnitInput(id=_U(100 + i), number=str(i + 1), usage_type="WOHNUNG", mea=Decimal(mea))
                  for i, mea in enumerate(meas))
    owners = []
    for i in range(len(meas)):
        for owner, share in (co_owned or {}).get(i, [(_U(200 + i), None)]):
            owners.append(OwnerPeriodInput(unit_id=_U(100 + i), owner_profile_id=owner, valid_from=date(2000, 1, 1),
                                           valid_to=None, mea_share=None if share is None else Decimal(share)))
    return WirtschaftsplanInput(
        plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
        units=units, owner_periods=tuple(owners),
        planned_costs=(PlannedCostInput(category_id=_U(91), category_code="HEIZUNG", label="x",
                                        planned_amount=Decimal(total), distribution_key="MEA",
                                        cost_group="UMLAGEFAEHIG"),),
    )


@pytest.mark.parametrize("count", range(1, 81))
def test_equal_units_share_a_total_that_divides_evenly_without_a_remainder_cent(count):
    # `count` units of the same MEA each carry per_unit: 1,200.00 / 12 = 100.00 and 1,234.56 / 12 = 102.88
    # to the cent, so no unit gets a cent more or less than another, whatever the number of units.
    for per_unit, monthly in (("1200.00", "100.00"), ("1234.56", "102.88")):
        total = Decimal(per_unit) * count
        result = compute_wirtschaftsplan(_mea_plan(["100"] * count, str(total)))
        assert result.total_advance_volume == total
        assert [o.annual_advance for o in result.owners] == [Decimal(per_unit)] * count, (count, per_unit)
        assert all(o.monthly_rates == (Decimal(monthly),) * 12 for o in result.owners), (count, per_unit)


@pytest.mark.parametrize("count", [18, 24, 60])
def test_a_co_owned_unit_among_equal_units_splits_only_its_own_share(count):
    # The first unit belongs to Bernd and Carla, 50 and 50: 1,200.00 / 2 = 600.00 each; every other unit
    # of the same MEA carries 1,200.00 alone.
    plan = _mea_plan(["100"] * count, str(Decimal("1200.00") * count),
                     co_owned={0: [(BERND, "50"), (CARLA, "50")]})
    result = compute_wirtschaftsplan(plan)
    advances = _advances(result)
    assert advances[BERND] == advances[CARLA] == (Decimal("600.00"), (Decimal("50.00"),) * 12)
    assert all(advances[_U(200 + i)] == (Decimal("1200.00"), (Decimal("100.00"),) * 12) for i in range(1, count))
    assert sum((a for a, _ in advances.values()), Decimal("0.00")) == Decimal("1200.00") * count


def test_three_equal_units_give_the_spare_cent_to_the_first_unit():
    # 1,000.00 / 3 = 333.33 and a spare cent: ADR-0005 breaks the tie of the equal remainders by the unit order.
    result = compute_wirtschaftsplan(_mea_plan(["100", "100", "100"], "1000.00"))
    assert [_plan_owner(result, _U(200 + i)).annual_advance for i in range(3)] == [
        Decimal("333.34"), Decimal("333.33"), Decimal("333.33")]
    assert all(sum(o.monthly_rates, Decimal("0.00")) == o.annual_advance for o in result.owners)


def test_unequal_units_keep_their_figures():
    # 333/333/334 MEA of 12,345.67: 4,111.10811, 4,111.10811 and 4,123.45378; the floors add up to
    # 12,345.65, the two spare cents go to the two largest remainders (.00811 and .00811).
    result = compute_wirtschaftsplan(_mea_plan(["333", "333", "334"], "12345.67"))
    assert [_plan_owner(result, _U(200 + i)).annual_advance for i in range(3)] == [
        Decimal("4111.11"), Decimal("4111.11"), Decimal("4123.45")]
    # 100/200/300 MEA of 1,000.00: 166.666.., 333.333.. and 500.00; the one spare cent goes to the
    # largest remainder (.666..).
    result = compute_wirtschaftsplan(_mea_plan(["100", "200", "300"], "1000.00"))
    assert [_plan_owner(result, _U(200 + i)).annual_advance for i in range(3)] == [
        Decimal("166.67"), Decimal("333.33"), Decimal("500.00")]


def test_co_owned_units_keep_their_figures():
    # Unit 1 (600 MEA) belongs to Bernd and Carla, 50 and 50, unit 2 (400 MEA) to Anna; 1,000.01 gives
    # 300.003 + 300.003 + 400.004: the spare cent goes to Anna (.004 beats .003).
    result = compute_wirtschaftsplan(_mea_plan(["600", "400"], "1000.01", co_owned={0: [(BERND, "50"), (CARLA, "50")]}))
    assert {owner: advance for owner, (advance, _) in _advances(result).items()} == {
        BERND: Decimal("300.00"), CARLA: Decimal("300.00"), _U(201): Decimal("400.01")}
    # Unit 1 (300 MEA) belongs to Bernd and Carla, 33.33 and 66.67, unit 2 (700 MEA) to Anna; 1,000.01 gives
    # 99.9909999, 200.0120001 and 700.007: the floors leave one cent, to Anna (.007 is the largest).
    result = compute_wirtschaftsplan(_mea_plan(["300", "700"], "1000.01", co_owned={0: [(BERND, "33.33"), (CARLA, "66.67")]}))
    assert {owner: advance for owner, (advance, _) in _advances(result).items()} == {
        BERND: Decimal("99.99"), CARLA: Decimal("200.01"), _U(201): Decimal("700.01")}


def test_an_exact_tie_of_the_remainders_goes_to_the_larger_exact_share():
    """MEA 1/1/3/7 and 100.00 give 8.33 / 8.33 / 25.00 / 58.34, worked out by hand from ADR-0005.

    The exact shares are 100.00 * 1/12, 1/12, 3/12 and 7/12 = 8.3333.., 8.3333.., 25.00 and 58.3333..; the floors
    8.33, 8.33, 25.00 and 58.33 add up to 99.99, so one cent is left. The sub-cent remainders are 1/300 of a euro
    for units 1, 2 and 4 and 0 for unit 3: units 1, 2 and 4 tie exactly. ADR-0005 breaks the tie by the larger
    exact share, then by the unit order: unit 4 (58.33..) takes the cent. A quotient rounded to the decimal context
    made the remainders of 1/12 and 7/12 differ in the last digit and gave the cent to unit 1
    (8.34 / 8.33 / 25.00 / 58.33).
    """
    result = compute_wirtschaftsplan(_mea_plan(["1", "1", "3", "7"], "100.00"))
    assert [_plan_owner(result, _U(200 + i)).annual_advance for i in range(4)] == [
        Decimal("8.33"), Decimal("8.33"), Decimal("25.00"), Decimal("58.34")]
    assert result.total_advance_volume == Decimal("100.00")


def _largest_remainder(total_cents, weights):
    """The cents of ADR-0005 over exact fractions, coded apart from distribute_amount.

    Whole cents as integers: the floor of each exact share, the spare cents to the largest sub-cent remainder, on a
    tie to the larger exact share, then to the earlier cell. Also says whether the last spare cent was decided
    between exactly equal remainders.
    """
    weight_sum = sum(weights)
    exact = [Fraction(total_cents) * weight / weight_sum for weight in weights]
    cents = [math.floor(share) for share in exact]
    remainders = [share - whole for share, whole in zip(exact, cents)]
    spare = total_cents - sum(cents)
    ranking = sorted(range(len(weights)), key=lambda i: (remainders[i], exact[i], -i), reverse=True)
    for i in ranking[:spare]:
        cents[i] += 1
    tied = 0 < spare < len(weights) and remainders[ranking[spare - 1]] == remainders[ranking[spare]]
    return cents, tied


_MEA_CHOICES = ("1", "2", "3", "5", "7", "11", "33.3", "100", "100", "250")
_SHARE_SETS = (("50", "50"), ("60", "40"), ("20", "30", "50"), ("33.33", "33.33", "33.34"), ("0.25", "0.75"),
               ("0.333333", "0.333333", "0.333333"))


def test_the_plan_matches_a_reference_of_the_largest_remainder_over_exact_fractions():
    """400 seeded plans of 1 to 30 units, a third of the units co-owned, MEA often equal or in small ratios.

    The reference weighs a cell by the unit's MEA times the owner's share over the sum of the unit's shares, as
    exact fractions, and splits the total in whole cents. Every plan is equal to it to the cent and adds up to its total,
    among them the plans whose last spare cent is decided between exactly equal remainders.
    """
    rng = random.Random(1254)
    ties = 0
    for _ in range(400):
        count = rng.randint(1, 30)
        meas = [rng.choice(_MEA_CHOICES) for _ in range(count)]
        co_owned = {i: [(_U(400 + 3 * i + j), share) for j, share in enumerate(rng.choice(_SHARE_SETS))]
                    for i in range(count) if rng.random() < 0.3}
        total_cents = rng.randint(0, 3_000_000)
        weights, owners = [], []
        for i, mea in enumerate(meas):
            cells = co_owned.get(i, [(_U(200 + i), None)])
            share_sum = sum((Fraction(share) for _, share in cells if share is not None), Fraction(0))
            for owner, share in cells:
                weights.append(Fraction(mea) if share is None else Fraction(mea) * Fraction(share) / share_sum)
                owners.append(owner)
        expected, tied = _largest_remainder(total_cents, weights)
        ties += tied

        result = compute_wirtschaftsplan(_mea_plan(meas, str(Decimal(total_cents).scaleb(-2)), co_owned=co_owned))

        assert {o.owner_profile_id: o.annual_advance for o in result.owners} == {
            owner: Decimal(cents).scaleb(-2) for owner, cents in zip(owners, expected)}, (meas, co_owned, total_cents)
        assert sum((o.annual_advance for o in result.owners), Decimal("0.00")) == Decimal(total_cents).scaleb(-2)
    assert ties >= 100, ties  # not vacuous: 165 of these 400 plans end in such a tie


# ===========================================================================
# Vermoegensbericht (m4 section 6): reserve development automatic + manual.
# ===========================================================================
class TestVermoegensbericht:
    def _scenario(self):
        return VermoegensberichtInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            reserve=ReserveInput(
                opening_balance=Decimal("20000.00"),
                withdrawals_total=Decimal("8000.00"),
            ),
            reserve_contributions_total=Decimal("6000.00"),
            bank_balances=(
                BankBalanceInput(
                    bank_account_id=_U(31), label="Girokonto",
                    account_type="LAUFEND", balance=Decimal("15000.00"),
                ),
                BankBalanceInput(
                    bank_account_id=_U(32), label="Ruecklagenkonto",
                    account_type="RUECKLAGE", balance=Decimal("18000.00"),
                ),
            ),
            receivables=(
                AssetItemInput(label="Hausgeldrueckstand Mueller", amount=Decimal("500.00")),
            ),
            payables=(
                AssetItemInput(label="offene Handwerkerrechnung", amount=Decimal("1200.00")),
            ),
        )

    def test_reserve_development_automatic(self):
        r = build_vermoegensbericht(self._scenario())
        dev = r.reserve
        assert dev.opening_balance == Decimal("20000.00")
        assert dev.contributions_total == Decimal("6000.00")
        assert dev.withdrawals_total == Decimal("8000.00")
        assert dev.closing_balance == Decimal("18000.00")

    def test_reserve_notes_describe_the_ledger_without_stage_wording(self):
        lines = {line.line_type: line for line in build_vermoegensbericht(self._scenario()).lines}
        assert lines["RESERVE_OPENING"].note == "Anfangsbestand laut Rücklagenbuch"
        assert lines["RESERVE_WITHDRAWAL"].note == "Entnahmen laut Rücklagenbuch"

    def test_manual_lines_flagged(self):
        r = build_vermoegensbericht(self._scenario())
        bank = [ln for ln in r.lines if ln.line_type == "BANK_BALANCE"]
        assert len(bank) == 2
        assert all(ln.is_manual for ln in bank)
        recv = [ln for ln in r.lines if ln.line_type == "RECEIVABLE"]
        pay = [ln for ln in r.lines if ln.line_type == "PAYABLE"]
        assert recv[0].is_manual and pay[0].is_manual
        # Reserve closing is NOT manual (it is derived).
        closing = next(ln for ln in r.lines if ln.line_type == "RESERVE_CLOSING")
        assert closing.is_manual is False
        assert closing.amount == Decimal("18000.00")

    def test_totals(self):
        r = build_vermoegensbericht(self._scenario())
        assert r.bank_balance_total == Decimal("33000.00")
        assert r.receivables_total == Decimal("500.00")
        assert r.payables_total == Decimal("1200.00")

    def test_half_cents_after_an_even_digit_round_up(self):
        # Every manual and ledger figure ends on x.xx5 after an even digit, where half-even would give .12;
        # commercial rounding gives .13, and the sums are those of the rounded lines.
        inp = replace(
            self._scenario(),
            reserve=ReserveInput(opening_balance=Decimal("20000.125"), withdrawals_total=Decimal("8000.125")),
            reserve_contributions_total=Decimal("6000.125"),
            bank_balances=tuple(replace(b, balance=b.balance + Decimal("0.125")) for b in self._scenario().bank_balances),
            receivables=(AssetItemInput(label="Hausgeldrueckstand Mueller", amount=Decimal("500.125")),),
            payables=(AssetItemInput(label="offene Handwerkerrechnung", amount=Decimal("1200.125")),),
        )
        r = build_vermoegensbericht(inp)
        dev = r.reserve
        # Closing = 20000.13 + 6000.13 - 8000.13 = 18000.13.
        assert (dev.opening_balance, dev.contributions_total, dev.withdrawals_total, dev.closing_balance) == (
            Decimal("20000.13"), Decimal("6000.13"), Decimal("8000.13"), Decimal("18000.13"))
        assert dev.closing_balance == dev.opening_balance + dev.contributions_total - dev.withdrawals_total
        banks = [ln.amount for ln in r.lines if ln.line_type == "BANK_BALANCE"]
        assert banks == [Decimal("15000.13"), Decimal("18000.13")]
        assert r.bank_balance_total == sum(banks, Decimal("0.00")) == Decimal("33000.26")
        assert (r.receivables_total, r.payables_total) == (Decimal("500.13"), Decimal("1200.13"))

    def test_negative_half_cents_round_away_from_zero(self):
        # A deficit, an overdrawn account and a credit balance: -0.125 is -0.13 (the tie goes to the larger
        # magnitude, as for positive values). Closing = -20000.13 + 6000.00 - 8000.00 = -22000.13.
        inp = replace(
            self._scenario(),
            reserve=ReserveInput(opening_balance=Decimal("-20000.125"), withdrawals_total=Decimal("8000.00")),
            bank_balances=(BankBalanceInput(bank_account_id=_U(31), label="Girokonto", account_type="LAUFEND",
                                            balance=Decimal("-15000.125")),),
            receivables=(AssetItemInput(label="Guthaben Mueller", amount=Decimal("-500.125")),),
            payables=(),
        )
        r = build_vermoegensbericht(inp)
        assert r.reserve.opening_balance == Decimal("-20000.13")
        assert r.reserve.closing_balance == Decimal("-22000.13")
        assert r.bank_balance_total == Decimal("-15000.13")
        assert r.receivables_total == Decimal("-500.13")


class TestPlanFailLoud:
    def test_negative_reserve_escalates(self):
        u1 = _U(11)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=_U(21), valid_from=date(2000, 1, 1), valid_to=None),
        )
        inp = WirtschaftsplanInput(
            plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, planned_costs=(),
            reserve_contribution_total=Decimal("-1.00"),
        )
        refusal = "Die Rücklagenzuführung darf nicht negativ sein, angegeben sind -1,00 €."
        with pytest.raises(WegValidationError, match=re.escape(refusal)):
            compute_wirtschaftsplan(inp)

    @pytest.mark.parametrize("amount,shown", [
        ("-9999999999999999999999999.995", "-9.999.999.999.999.999.999.999.999,995"),
        ("-1" + "0" * 30, "-1" + "0" * 30),
        ("-1.5E+30", "-1,5E+30"),
        ("-1E+999999999", "-1E+999999999"),
        ("-1E-999999999", "-1E-999999999"),
    ])
    def test_an_absurd_negative_amount_is_a_refusal_and_not_a_server_error(self, amount, shown):
        plan = TestPlanRoundsCommercially()._plan
        with pytest.raises(WegValidationError) as caught:
            compute_wirtschaftsplan(replace(plan("0.00", "0.00", "0.00"), reserve_contribution_total=Decimal(amount)))
        assert str(caught.value) == f"Die Rücklagenzuführung darf nicht negativ sein, angegeben sind {shown} €."
        with pytest.raises(WegValidationError) as caught:
            compute_wirtschaftsplan(plan(amount, "0.00", "0.00"))
        assert str(caught.value) == (f"Die Position „Heizung“ hat mit {shown} € einen negativen Betrag. "
                                     "Bitte geben Sie einen Betrag ab 0,00 € an.")
