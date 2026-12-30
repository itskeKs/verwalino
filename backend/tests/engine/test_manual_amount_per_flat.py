"""Each flat keeps its own cents under MANUELLER_BETRAG (#1376)."""

from __future__ import annotations

import random
import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.engine.distribution import distribute_position
from app.engine.periods import KIND_TENANT, KIND_VACANCY, build_unit_cover
from app.engine.rounding import DistributionError, day_share_for_period
from app.engine.settlement import compute_bk_settlement
from app.engine.types import (
    CostPositionInput,
    LeasePeriodInput,
    ManualAmountInput,
    OwnerPeriodInput,
    PropertyInput,
    SettlementInput,
    UnitInput,
)

pytestmark = pytest.mark.no_db

START, END = date(2024, 1, 1), date(2024, 12, 31)
DAY = timedelta(days=1)
A_SPLIT = [Decimal("30.01"), Decimal("30.00")]


def _units(count):
    return [UnitInput(id=uuid.UUID(int=100 + i), number=chr(65 + i), usage_type="WOHNUNG") for i in range(count)]


def _lease(unit, index, start, end):
    return LeasePeriodInput(lease_agreement_id=uuid.UUID(int=10 * unit.id.int + index), unit_id=unit.id,
                            tenant_profile_id=uuid.UUID(int=20 * unit.id.int + index), valid_from=start, valid_to=end)


def _owners(units):
    return [OwnerPeriodInput(unit_id=u.id, owner_profile_id=uuid.UUID(int=9000), valid_from=date(2000, 1, 1),
                             valid_to=None) for u in units]


def _position(units, amounts, start=START, end=END, gross="100.00"):
    return CostPositionInput(
        cost_entry_id=uuid.UUID(int=50), category_id=uuid.UUID(int=99), category_code="X", label="Kosten",
        gross_amount=Decimal(gross), service_period_from=start, service_period_to=end,
        tenant_distribution_key="MANUELLER_BETRAG", tenant_apportionable="UMLAGEFAEHIG",
        manual_amounts=tuple(ManualAmountInput(unit_id=u.id, amount=Decimal(a)) for u, a in zip(units, amounts)),
    )


def _covers(units, leases, start=START, end=END):
    owners = _owners(units)
    return {u.id: build_unit_cover(u.id, start, end, leases, owners) for u in units}


def _building(b_amount="0.01"):
    units = _units(2)
    leases = []
    for unit, days in zip(units, (183, 122)):
        for i in range(366 // days):
            leases.append(_lease(unit, i, START + i * days * DAY, START + ((i + 1) * days - 1) * DAY))
    return _position(units, ("60.01", b_amount)), units, leases


def _by_flat(cells, units):
    return {u.id: [cell for cell in cells if cell.unit_id == u.id] for u in units}


def test_each_flat_awards_its_own_spare_cent_to_the_first_of_equal_slices():
    position, units, leases = _building()
    a, b = units
    covers = _covers(units, leases)
    cells = _by_flat(distribute_position(position, units, covers), units)
    assert [c.amount for c in cells[a.id]] == A_SPLIT
    assert [c.amount for c in cells[b.id]] == [Decimal("0.01"), Decimal("0.00"), Decimal("0.00")]

    alone = replace(position, manual_amounts=position.manual_amounts[:1])
    assert distribute_position(alone, [a], {a.id: covers[a.id]}) == cells[a.id]
    reversed_position = replace(position, manual_amounts=position.manual_amounts[::-1])
    assert _by_flat(distribute_position(reversed_position, units[::-1], covers), units) == cells


def test_first_half_vacancy_receives_the_spare_cent_for_the_owner():
    position, units, leases = _building()
    del leases[0]
    result = compute_bk_settlement(SettlementInput(
        period_start=START, period_end=END,
        property=PropertyInput(id=uuid.UUID(int=1), name="Haus", management_type="MIET"),
        target_lease_agreement_id=leases[0].lease_agreement_id, units=tuple(units),
        lease_periods=tuple(leases), owner_periods=tuple(_owners(units)),
        cost_positions=(position,), advance_payments_total=Decimal("0.00"),
    ))
    vacancy, = result.vacancy_attribution
    assert (vacancy.unit_id, vacancy.owner_profile_id, vacancy.amount) == (units[0].id, uuid.UUID(int=9000), A_SPLIT[0])
    assert result.total_cost == A_SPLIT[1]


def test_the_second_half_of_a_can_be_vacant():
    position, units, leases = _building()
    del leases[1]
    cells = distribute_position(position, units, _covers(units, leases))
    a_cells = [c for c in cells if c.unit_id == units[0].id]
    assert [c.cover.kind for c in a_cells] == [KIND_TENANT, KIND_VACANCY]
    assert [c.amount for c in a_cells] == A_SPLIT


@pytest.mark.parametrize("b_amount", ["0.01", "0.00"])
def test_each_tenant_statement_has_the_flat_share_even_for_an_explicit_zero(b_amount):
    position, units, leases = _building(b_amount)
    if b_amount == "0.00":
        cells = distribute_position(position, units, _covers(units, leases))
        assert [c.amount for c in cells if c.unit_id == units[0].id] == A_SPLIT
        assert [c.amount for c in cells if c.unit_id == units[1].id] == [Decimal("0.00")] * 3

    totals = []
    for lease in leases:
        result = compute_bk_settlement(SettlementInput(
            period_start=lease.valid_from, period_end=lease.valid_to,
            property=PropertyInput(id=uuid.UUID(int=1), name="Haus", management_type="MIET"),
            target_lease_agreement_id=lease.lease_agreement_id, units=tuple(units),
            lease_periods=tuple(leases), owner_periods=tuple(_owners(units)),
            cost_positions=(position,), advance_payments_total=Decimal("0.00"),
        ))
        assert [line.amount for line in result.lines if line.line_type == "COST"] == [result.total_cost]
        totals.append(result.total_cost)
    assert totals == A_SPLIT + [Decimal(b_amount), Decimal("0.00"), Decimal("0.00")]
    assert sum(totals[:2]) == Decimal("60.01")
    assert sum(totals) == Decimal("60.01") + Decimal(b_amount)


ZERO = ("Die Verteilungswerte oder eingetragenen Beträge ergeben zusammen 0, deshalb lässt sich der Betrag nicht "
        "verteilen.")
NEGATIVE = ("Ein Verteilungswert oder ein eingetragener Betrag ist negativ, deshalb lässt sich der Betrag nicht "
            "verteilen.")


@pytest.mark.parametrize("amounts,message", [
    ((0, 0), ZERO), ((5, -1), NEGATIVE), ((0, -1), NEGATIVE), ((-3, -1), NEGATIVE), ((5, -5), NEGATIVE),
])
def test_invalid_amounts_keep_the_exact_refusal(amounts, message):
    units = _units(2)
    leases = [_lease(unit, 0, START, END) for unit in units]
    position = _position(units, amounts, gross="-100.00" if max(amounts) < 0 else "100.00")
    with pytest.raises(DistributionError) as caught:
        distribute_position(position, units, _covers(units, leases))
    assert str(caught.value) == message


def _random_leases(rng, units, start, days):
    leases = []
    for unit in units:
        # Pair distinct day boundaries to leave gaps between tenancies.
        count = rng.randint(0, min(4, (days + 1) // 2))
        boundaries = sorted(rng.sample(range(days + 1), 2 * count))
        for i in range(count):
            first, after = boundaries[2 * i:2 * i + 2]
            leases.append(_lease(unit, i, start + first * DAY, start + (after - 1) * DAY))
    return leases


def test_each_flat_is_independent_across_1500_seeded_buildings():
    rng = random.Random(1376)
    for case in range(1500):
        units = _units(rng.randint(1, 5))
        amounts = [Decimal(rng.choice([0, 1, 2, rng.randint(0, 99999)])).scaleb(-2) for _ in units]
        if not any(amounts):
            amounts[0] = Decimal("0.01")
        start = START + rng.randrange(730) * DAY
        days = rng.randint(1, 700)
        end = start + (days - 1) * DAY
        covers = _covers(units, _random_leases(rng, units, start, days), start, end)
        position = _position(units, amounts, start, end, gross=sum(amounts))
        cells = distribute_position(position, units, covers)
        by_flat = _by_flat(cells, units)
        assert sum(c.amount for c in cells) == sum(amounts), case
        for unit, row in zip(units, position.manual_amounts):
            own = by_flat[unit.id]
            assert [c.cover for c in own] == covers[unit.id], case
            assert sum(c.amount for c in own) == row.amount, case
            if row.amount:
                alone = replace(position, manual_amounts=(row,))
                assert own == distribute_position(alone, [unit], {unit.id: covers[unit.id]}), case
            else:
                assert all(c.amount == 0 for c in own), case

        shuffled = replace(position, manual_amounts=tuple(rng.sample(position.manual_amounts, len(units))))
        reordered = distribute_position(shuffled, rng.sample(units, len(units)), covers)
        assert _by_flat(reordered, units) == by_flat, case

        removable = [u for u, amount in zip(units, amounts) if sum(amounts) > amount]
        if removable:
            removed = rng.choice(removable)
            remaining = [u for u in units if u != removed]
            reduced = replace(position, manual_amounts=tuple(m for m in position.manual_amounts if m.unit_id != removed.id))
            assert _by_flat(distribute_position(reduced, remaining, covers), remaining) == {
                u.id: by_flat[u.id] for u in remaining
            }, case

        if days > 1:
            cut = start + rng.randrange(1, days) * DAY
            windows = [(start, cut - DAY), (cut, end)]
            for cell in cells:
                shares = [day_share_for_period(cell.amount, cell.cover.start, cell.cover.end, a, b) for a, b in windows]
                assert sum(shares) == cell.amount, case
