"""The cell weights of a tenant cost position are exact (#1265): a cell's weight is the unit's weight
times its time or consumption factor, as a fraction, never a quotient rounded to Decimal precision.

A rounded quotient (1/18, say) made the floors of the cells lose a cent each, so "Berechnen" of a building of
18, 24 or 60 equal units was refused with "distribute_amount: remainder cents out of range", and rounding noise
decided exact ties of the remainders. Hand figures, 2025 (365 days: Jan-Jun 181 days, Jul-Dec 184 days).

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import math
import random
import re
import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from app.engine.distribution import distribute_position
from app.engine.periods import KIND_TENANT, KIND_VACANCY, build_unit_cover
from app.engine.rounding import DistributionError
from app.engine.settlement import compute_bk_settlement
from app.engine.types import (
    CostPositionInput,
    HouseholdInput,
    LeasePeriodInput,
    ManualAmountInput,
    OwnerPeriodInput,
    PropertyInput,
    SettlementInput,
    UnitInput,
)

pytestmark = pytest.mark.no_db

YEAR_START, YEAR_END = date(2025, 1, 1), date(2025, 12, 31)
JUNE_END, JULY_START = date(2025, 6, 30), date(2025, 7, 1)
OWNER = uuid.UUID(int=9000)
BASE_KEYS = ("MEA", "WOHNFLAECHE", "BEHEIZTE_FLAECHE", "EINHEIT", "VERBRAUCH")


def _id(base: int, index: int = 0) -> uuid.UUID:
    return uuid.UUID(int=base + index)


def _units(count, **base):
    """Unit i has id _id(1000, i) and number i + 1; `base` are the quantities every unit carries."""
    return [UnitInput(id=_id(1000, i), number=str(i + 1), usage_type="WOHNUNG", **base) for i in range(count)]


def _lease(unit_index, number, start, end):
    return LeasePeriodInput(lease_agreement_id=_id(2000 * (number + 1), unit_index), unit_id=_id(1000, unit_index),
                            tenant_profile_id=_id(5000 * (number + 1), unit_index), valid_from=start, valid_to=end)


def _whole_year(units):
    return [_lease(i, 0, YEAR_START, YEAR_END) for i in range(len(units))]


def _owners(units):
    return [OwnerPeriodInput(unit_id=u.id, owner_profile_id=OWNER, valid_from=date(2000, 1, 1), valid_to=None)
            for u in units]


def _position(key, total, *, start=YEAR_START, end=YEAR_END, **more):
    return CostPositionInput(cost_entry_id=_id(50), category_id=_id(99), category_code="X", label="Kosten",
                             gross_amount=Decimal(total), service_period_from=start, service_period_to=end,
                             tenant_distribution_key=key, tenant_apportionable="UMLAGEFAEHIG", **more)


def _cells(position, units, leases):
    covers = {u.id: build_unit_cover(u.id, YEAR_START, YEAR_END, leases, _owners(units)) for u in units}
    return distribute_position(position, units, covers)


def _amounts(cells, unit_index=None, kind=None):
    return [c.amount for c in cells
            if (unit_index is None or c.unit_id == _id(1000, unit_index)) and (kind is None or c.cover.kind == kind)]


# ===========================================================================
# Equal units: the cents of an evenly divisible total, whatever the number of units.
# ===========================================================================
@pytest.mark.parametrize("count", range(1, 81))
def test_equal_units_share_a_total_that_divides_evenly_without_a_remainder_cent(count):
    # `count` equal units carry 1,200.00 and 1,234.56 each (to the cent), under every key whose weight is
    # the same for all units: no unit gets a cent more or less than another and the cost is never refused.
    units = _units(count, area=Decimal("50"), heated_area=Decimal("50"), mea=Decimal("100"), consumption=Decimal("10"))
    for key in BASE_KEYS:
        for per_unit in ("1200.00", "1234.56"):
            total = Decimal(per_unit) * count
            cells = _cells(_position(key, total), units, _whole_year(units))
            assert _amounts(cells) == [Decimal(per_unit)] * count, (count, key, per_unit)
            assert sum(_amounts(cells), Decimal("0.00")) == total


@pytest.mark.parametrize("count", [18, 24, 60])
@pytest.mark.parametrize("key", ["MEA", "WOHNFLAECHE", "EINHEIT"])
def test_a_credit_of_equal_units_is_shared_evenly_too(count, key):
    # A credit (negative total) takes the same path: -1,200.00 each, and the sum is the credit.
    units = _units(count, area=Decimal("50"), mea=Decimal("100"))
    total = Decimal("-1200.00") * count
    cells = _cells(_position(key, total), units, _whole_year(units))
    assert _amounts(cells) == [Decimal("-1200.00")] * count
    assert sum(_amounts(cells), Decimal("0.00")) == total


def test_a_credit_of_three_equal_units_leaves_the_spare_cents_to_the_earlier_units():
    # -1,000.00 / 3 = -333.333..: the floors toward -inf are -333.34 each (-1,000.02), two cents are spare and every
    # sub-cent remainder (.00666..) is equal, as is every exact share: ADR-0005 breaks the tie by the cell order.
    units = _units(3, area=Decimal("50"))
    cells = _cells(_position("WOHNFLAECHE", "-1000.00"), units, _whole_year(units))
    assert _amounts(cells) == [Decimal("-333.33"), Decimal("-333.33"), Decimal("-333.34")]


# ===========================================================================
# Part-year cells: the time factor is exact too.
# ===========================================================================
@pytest.mark.parametrize("count", [18, 24, 60])
@pytest.mark.parametrize("second", [KIND_TENANT, KIND_VACANCY])
def test_a_tenant_change_or_a_vacancy_in_every_unit_of_equal_units_is_shared_to_the_cent(count, second):
    """Every unit has a tenant from 1 January to 30 June (181 days) and then a second tenant or a vacancy (184 days).

    A unit's annual share is 1,200.00: 1,200.00 * 181/365 = 595.0684.. and 1,200.00 * 184/365 = 604.9315..; the floors
    595.06 and 604.93 leave one cent per unit and the remainders are .8493 and .1507 of a cent, so the first cell of every unit
    takes the cent: 595.07 and 604.93 (together 1,200.00), whatever the number of units.
    """
    units = _units(count, area=Decimal("50"))
    leases = [_lease(i, 0, YEAR_START, JUNE_END) for i in range(count)]
    if second == KIND_TENANT:
        leases += [_lease(i, 1, JULY_START, YEAR_END) for i in range(count)]
    cells = _cells(_position("WOHNFLAECHE", Decimal("1200.00") * count), units, leases)
    assert len(cells) == 2 * count
    for i in range(count):
        assert _amounts(cells, i) == [Decimal("595.07"), Decimal("604.93")], i
        assert [c.cover.kind for c in cells if c.unit_id == _id(1000, i)] == [KIND_TENANT, second]
    assert sum(_amounts(cells), Decimal("0.00")) == Decimal("1200.00") * count


# ===========================================================================
# Unknown versus zero: a unit without the base quantity is outside the key's universe, never a silent 0 weight.
# ===========================================================================
@pytest.mark.parametrize("key,base", [("MEA", "mea"), ("WOHNFLAECHE", "area"), ("BEHEIZTE_FLAECHE", "heated_area"),
                                      ("VERBRAUCH", "consumption")])
def test_units_with_an_unknown_or_a_zero_base_stay_outside_the_universe(key, base):
    # 18 units carry the quantity, 2 have none (unknown) and 2 carry 0: the 18 share 21,600.00 at 1,200.00 each,
    # the other four have no cell and no cent.
    units = [replace(u, **{base: Decimal("50")}) for u in _units(18)]
    units += [replace(u, **{base: value}) for u, value in zip(_units(22)[18:], (None, None, Decimal("0"), Decimal("0")))]
    cells = _cells(_position(key, "21600.00"), units, _whole_year(units))
    assert [c.unit_id for c in cells] == [_id(1000, i) for i in range(18)]
    assert _amounts(cells) == [Decimal("1200.00")] * 18


@pytest.mark.parametrize("value", [None, Decimal("0")])
def test_a_key_that_no_unit_carries_is_refused_not_split_by_a_silent_zero(value):
    units = _units(18, area=value)
    refusal = ("Für die Kostenposition „Kosten“ lassen sich die Kosten nicht verteilen, weil ein Wert größer als 0 für "
               "den Verteilerschlüssel für die Mieter fehlt. Bitte prüfen Sie die Werte der Einheiten, beim "
               "Vorwegabzug Gewerbe sowohl der Gewerbeeinheiten als auch der übrigen Einheiten.")
    with pytest.raises(DistributionError, match=re.escape(refusal)):
        _cells(_position("WOHNFLAECHE", "21600.00"), units, _whole_year(units))


# ===========================================================================
# VERBRAUCH with consumption factors, and PERSONENZAHL.
# ===========================================================================
def _consumption_units(count, periods):
    return _units(count, consumption=Decimal("100"), consumption_periods=periods)


@pytest.mark.parametrize("count", [18, 24, 60])
def test_consumption_factors_of_the_tenants_of_equal_units_are_exact(count):
    """Each unit consumed 100: 25 while the first tenant lived there (to 30 June) and 75 under the second.

    The unit's annual share of 1,200.00 splits 25 % / 75 %: 300.00 and 900.00 in every one of the equal units.
    """
    periods = ((YEAR_START, JUNE_END, Decimal("25")), (JULY_START, YEAR_END, Decimal("75")))
    units = _consumption_units(count, periods)
    leases = [_lease(i, 0, YEAR_START, JUNE_END) for i in range(count)] + [
        _lease(i, 1, JULY_START, YEAR_END) for i in range(count)]
    cells = _cells(_position("VERBRAUCH", Decimal("1200.00") * count), units, leases)
    assert [_amounts(cells, i) for i in range(count)] == [[Decimal("300.00"), Decimal("900.00")]] * count


@pytest.mark.parametrize("count", [18, 24, 60])
def test_consumption_periods_that_straddle_the_tenant_change_are_split_by_exact_day_fractions(count):
    """Consumption 40 from 1 January to 31 March (90 days) and 60 from 1 April to 31 December (275 days).

    The first tenant lived there until 30 June: 40 + 60 * 91/275 = 59.8545.. (the 91 days of April to June), the
    second 60 * 184/275 = 40.1454..; the factors are 823/1375 and 552/1375. 1,200.00 gives 718.2545.. and
    481.7454..; the floors 718.25 and 481.74 leave one cent per unit and the second cell's remainder (.5454 of a
    cent) beats the first's (.4545): 718.25 and 481.75 in every unit.
    """
    periods = ((YEAR_START, date(2025, 3, 31), Decimal("40")), (date(2025, 4, 1), YEAR_END, Decimal("60")))
    units = _consumption_units(count, periods)
    leases = [_lease(i, 0, YEAR_START, JUNE_END) for i in range(count)] + [
        _lease(i, 1, JULY_START, YEAR_END) for i in range(count)]
    cells = _cells(_position("VERBRAUCH", Decimal("1200.00") * count), units, leases)
    assert [_amounts(cells, i) for i in range(count)] == [[Decimal("718.25"), Decimal("481.75")]] * count


@pytest.mark.parametrize("count", [1, 18, 24, 60, 80])
def test_person_days_of_equal_units_stay_exact(count):
    # Two persons in every unit all year: 730 person-days each; PERSONENZAHL already weighed exactly, this keeps it.
    household = (HouseholdInput(valid_from=date(2000, 1, 1), persons=2),)
    units = _units(count, household=household)
    cells = _cells(_position("PERSONENZAHL", Decimal("1200.00") * count), units, _whole_year(units))
    assert _amounts(cells) == [Decimal("1200.00")] * count


# ===========================================================================
# MANUELLER_BETRAG: the time split of a unit's own amount.
# ===========================================================================
def test_a_manual_amount_split_over_nine_equal_slices_is_not_refused():
    """900.00 for a unit that had nine tenants of ten days each in a service period of 90 days: 100.00 each."""
    start, end = date(2025, 1, 1), date(2025, 3, 31)
    units = _units(1, area=Decimal("50"))
    leases = [_lease(0, n, start + timedelta(days=10 * n), start + timedelta(days=10 * n + 9)) for n in range(9)]
    position = _position("MANUELLER_BETRAG", "900.00", start=start, end=end,
                         manual_amounts=(ManualAmountInput(unit_id=units[0].id, amount=Decimal("900.00")),))
    covers = {units[0].id: build_unit_cover(units[0].id, start, end, leases, _owners(units))}
    cells = distribute_position(position, units, covers)
    assert _amounts(cells) == [Decimal("100.00")] * 9


# ===========================================================================
# An exact tie of the remainders resolves as released up to m3.7.0 (#1275), the floors and the count stay exact.
# ===========================================================================
@pytest.mark.parametrize("key,base", [("MEA", "mea"), ("WOHNFLAECHE", "area")])
def test_an_exact_tie_of_the_remainders_goes_as_released_up_to_m3_7_0(key, base):
    """Weights 1, 1, 3 and 7 and 100.00 give 8.34 / 8.33 / 25.00 / 58.33, as released up to engine m3.7.0.

    The exact shares are 100.00 * 1/12, 1/12, 3/12 and 7/12 = 8.3333.., 8.3333.., 25.00 and 58.3333..; the floors
    8.33, 8.33, 25.00 and 58.33 add up to 99.99, so one cent is left. The sub-cent remainders are 1/300 of a euro for
    units 1, 2 and 4 and 0 for unit 3: they tie exactly. The floors and the one spare cent are exact (#1265). Who takes
    it is ranked by the shares of the Decimal cell weights, 1/12 and 7/12 rounded to 28 digits as the engine did since
    v0.3.0: the remainder of unit 1 is a hair above the others, so unit 1 takes the cent (#1275, ADR-0005 amendment of
    2026-12-10). The exact order of #1265 (engine m3.8.0, never released) gave it to unit 4, the larger exact share:
    8.33 / 8.33 / 25.00 / 58.34. Every statement of a cost over several periods must come from the same split.
    """
    units = [replace(u, **{base: Decimal(w)}) for u, w in zip(_units(4), ("1", "1", "3", "7"))]
    cells = _cells(_position(key, "100.00"), units, _whole_year(units))
    assert _amounts(cells) == [Decimal("8.34"), Decimal("8.33"), Decimal("25.00"), Decimal("58.33")]


# ===========================================================================
# The whole statement: the tenant's share of a cost in a building of equal units.
# ===========================================================================
@pytest.mark.parametrize("count,total", [(18, "21600.00"), (24, "28800.00"), (60, "72000.00")])
def test_the_statement_of_a_tenant_in_a_building_of_equal_flats_computes(count, total):
    # The user check: `count` flats of 50.00 m2, each let for the whole of 2025, one cost by Wohnflaeche: 1,200.00 each.
    units = _units(count, area=Decimal("50"))
    leases = _whole_year(units)
    inp = SettlementInput(period_start=YEAR_START, period_end=YEAR_END,
                          property=PropertyInput(id=_id(1), name="Haus", management_type="MIET"),
                          target_lease_agreement_id=leases[count // 2].lease_agreement_id, units=tuple(units),
                          lease_periods=tuple(leases), owner_periods=tuple(_owners(units)),
                          cost_positions=(_position("WOHNFLAECHE", total),), advance_payments_total=Decimal("0.00"))
    result = compute_bk_settlement(inp)
    assert result.total_cost == Decimal("1200.00")
    assert [ln.amount for ln in result.lines if ln.line_type == "COST"] == [Decimal("1200.00")]


# ===========================================================================
# A reference of the largest remainder over exact fractions, coded apart from distribute_amount.
# ===========================================================================
def _largest_remainder(total_cents, weights):
    """The cents of ADR-0005 over exact fractions.

    Whole cents as integers: the floor of each exact share, the spare cents to the largest sub-cent remainder, on a
    tie to the larger exact share, then to the earlier cell. Also says whether the last spare cent was decided
    between exactly equal remainders, and which cells have a remainder above and which below the last one awarded:
    the first must take a spare cent and the second must not, however the exact ties are ranked.
    """
    weight_sum = sum(weights)
    exact = [Fraction(total_cents) * weight / weight_sum for weight in weights]
    cents = [math.floor(share) for share in exact]
    floors = list(cents)
    remainders = [share - whole for share, whole in zip(exact, cents)]
    spare = total_cents - sum(cents)
    ranking = sorted(range(len(weights)), key=lambda i: (remainders[i], exact[i], -i), reverse=True)
    for i in ranking[:spare]:
        cents[i] += 1
    tied = 0 < spare < len(weights) and remainders[ranking[spare - 1]] == remainders[ranking[spare]]
    cut = remainders[ranking[spare - 1]] if spare else None
    above = [spare > 0 and r > cut for r in remainders]
    below = [spare == 0 or r < cut for r in remainders]
    return cents, tied, floors, above, below


_QUANTITIES = ("1", "2", "3", "5", "7", "11", "33.3", "50", "50", "100", "100", "250")
_SPLITS = (None, date(2025, 3, 15), date(2025, 7, 1), date(2025, 10, 31))
_SECONDS = (KIND_TENANT, KIND_VACANCY)
_KEY_BASES = {"MEA": "mea", "WOHNFLAECHE": "area", "BEHEIZTE_FLAECHE": "heated_area", "EINHEIT": None, "VERBRAUCH": "consumption"}


def test_the_cells_match_a_reference_of_the_largest_remainder_over_exact_fractions():
    """600 seeded buildings of 1 to 30 units, keys MEA, WOHNFLAECHE, BEHEIZTE_FLAECHE, EINHEIT and VERBRAUCH, weights
    often equal or in small ratios, units let all year, with a tenant change, a vacancy after the tenant or empty
    all year, and totals of either sign.

    The reference weighs a cell by the unit's weight times the days of the cell over the days of the service period,
    as exact fractions, and splits the total in whole cents. Every building adds up to its total and gives each cell
    its exact floor plus at most one cent, the number of spare cents exact. A building whose last spare cent is not
    decided between exactly equal remainders is equal to the reference to the cent. Where it is, the cents go as
    released up to m3.7.0 (#1275): every cell above the last awarded remainder takes one, every cell below takes none,
    and the choice among the equal ones is the released ranking, not the exact order of this reference.
    """
    rng = random.Random(1265)
    ties = 0
    for _ in range(600):
        count = rng.randint(1, 30)
        key = rng.choice(list(_KEY_BASES))
        base = _KEY_BASES[key]
        quantities = [rng.choice(_QUANTITIES) for _ in range(count)]
        units = _units(count)
        if base:
            units = [replace(u, **{base: Decimal(q)}) for u, q in zip(units, quantities)]
        leases, expected_weights, expected_kinds = [], [], []
        for i in range(count):
            split, second = rng.choice(_SPLITS), rng.choice(_SECONDS)
            weight = Fraction(quantities[i]) if base else Fraction(1)
            if split is None:
                shape = rng.choice(["tenant", "vacant"])
                if shape == "tenant":
                    leases.append(_lease(i, 0, YEAR_START, YEAR_END))
                expected = [(365, KIND_TENANT if shape == "tenant" else KIND_VACANCY)]
            else:
                leases.append(_lease(i, 0, YEAR_START, split - timedelta(days=1)))
                if second == KIND_TENANT:
                    leases.append(_lease(i, 1, split, YEAR_END))
                first_days = (split - YEAR_START).days
                expected = [(first_days, KIND_TENANT), (365 - first_days, second)]
            for days, kind in expected:
                expected_weights.append(weight * Fraction(days, 365))
                expected_kinds.append(kind)
        total_cents = rng.randint(-3_000_000, 3_000_000)
        total = Decimal(total_cents).scaleb(-2)
        cents, tied, floors, above, below = _largest_remainder(total_cents, expected_weights)
        ties += tied

        cells = _cells(_position(key, total), units, leases)
        amounts = [int(c.amount.scaleb(2)) for c in cells]

        assert [c.cover.kind for c in cells] == expected_kinds, (key, quantities)
        assert sum((c.amount for c in cells), Decimal("0.00")) == total
        where = (key, quantities, total_cents)
        assert all(a - f in (0, 1) for a, f in zip(amounts, floors)), where
        assert all(a - f == 1 for a, f, up in zip(amounts, floors, above) if up), where
        assert all(a - f == 0 for a, f, down in zip(amounts, floors, below) if down), where
        if not tied:
            assert amounts == cents, where
    assert ties >= 100, ties  # not vacuous: many of these buildings end in such a tie
