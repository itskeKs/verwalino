"""The statements of one cost add up to the cost whatever engine version computed an earlier one (#1275).

A cost that spans two statement periods is split once among the cells of its whole service period (tenants and
vacancies, ADR-0005); every statement selects the day shares of its own cells. An earlier statement stays frozen with
the cents of the engine version that finalized it, a later one is computed now: so the figures of both must come from
one and the same split. Engine m3.8.0 (#1265) cut the cents by exact weights, which settled the floors but also
re-decided every exact tie of the sub-cent remainders, and the two statements of a cost could total it plus or minus
0,01 EUR. From m3.9.0 the floors and the number of spare cents are exact, and who takes a spare cent is ranked by the
shares engine m3.7.0 handed over, so that an exact tie resolves as released since v0.3.0.

The pinned cells below are what engine m3.7.0 computed (the engine of `f4f09864^`), written down once; every source
is an exact tie that the exact order of #1265 resolves differently. A change that moves one of them moves a released
figure: that is an owner decision with a Korrekturabrechnung for the statements it touches, never a side effect.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import pytest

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

WINDOWS = {year: (date(int(year), 1, 1), date(int(year), 12, 31)) for year in ("2024", "2025", "2026")}


def _id(base: int, index: int = 0) -> uuid.UUID:
    return uuid.UUID(int=base + index)


@dataclass(frozen=True)
class Case:
    """One cost source and the cells engine m3.7.0 gave for each statement window (calendar years).

    `units` are (living and heated area, MEA[, consumption]); `leases` are (unit index, from, to or None); `released` maps
    a window to the total cost of every lease overlapping it (in the order of `leases`) and the vacancy shares (owner
    attribution, in the order of the cells).
    """

    name: str
    key: str
    total: str
    service: tuple[str, str]
    units: tuple[tuple[int, ...], ...]
    leases: tuple[tuple[int, str, str | None], ...]
    released: dict[str, tuple[tuple[str, ...], tuple[str, ...]]]
    manual: tuple[str, ...] = field(default=())


CASES = (
    # Credit over three windows: the unit stands empty in 2024 and until April 2025, the tenant takes the rest.
    Case("credit_over_three_windows", "MEA", "-10.95", ("2024-07-01", "2026-06-30"),
         units=((75, 100),), leases=((0, "2025-04-04", None),),
         released={"2024": ((), ("-2.77",)), "2025": (("-4.08",), ("-1.39",)), "2026": (("-2.71",), ())}),
    # A tenant who is only in the first window (05.02.-26.07.2025), a second one in both, an empty flat.
    Case("tenant_only_in_the_first_window", "WOHNFLAECHE", "7.85", ("2025-07-01", "2026-06-30"),
         units=((50, 100), (50, 100), (50, 100)),
         leases=((2, "2025-02-05", "2025-07-26"), (2, "2025-08-06", "2026-04-07")),
         released={"2025": (("0.19", "1.05"), ("1.32", "1.32", "0.07")), "2026": (("0.70",), ("1.30", "1.30", "0.60"))}),
    Case("consumption_key", "VERBRAUCH", "899.33", ("2025-07-01", "2026-06-30"),
         units=((113, 17, 194),), leases=((0, "2025-10-10", "2025-10-18"), (0, "2025-11-11", None)),
         released={"2025": (("22.18", "125.66"), ("248.85", "56.67")), "2026": (("445.97",), ())}),
    Case("per_unit_key", "EINHEIT", "32.85", ("2025-07-01", "2026-06-30"),
         units=((40, 100), (40, 100)), leases=((0, "2025-09-16", "2026-02-18"), (1, "2024-12-26", None)),
         released={"2025": (("4.81", "8.27"), ("3.47",)), "2026": (("2.21", "8.15"), ("5.94",))}),
    Case("credit_by_heated_area", "BEHEIZTE_FLAECHE", "-32.85", ("2024-07-01", "2026-06-30"),
         units=((50, 100),), leases=((0, "2024-10-05", "2025-06-19"), (0, "2025-09-19", "2026-07-16")),
         released={"2024": (("-3.96",), ("-4.32",)), "2025": (("-7.65", "-4.68"), ("-4.10",)),
                   "2026": (("-8.14",), ())}),
    Case("manual_amount", "MANUELLER_BETRAG", "126.25", ("2025-07-01", "2026-06-30"),
         units=((52, 131),), leases=((0, "2025-07-04", "2025-10-19"), (0, "2025-10-20", None)), manual=("126.25",),
         released={"2025": (("37.36", "25.24"), ("1.04",)), "2026": (("62.61",), ())}),
    # Two flats, one let from August 2025 and one empty throughout: the tie is between two vacancy cells and a tenant.
    Case("two_flats_by_mea_one_empty", "MEA", "3.65", ("2025-07-01", "2026-06-30"),
         units=((50, 100), (50, 100)), leases=((1, "2025-08-27", None),),
         released={"2025": (("0.63",), ("0.91", "0.29")), "2026": (("0.91",), ("0.91",))}),
    Case("large_amount_three_windows", "WOHNFLAECHE", "30351.94", ("2024-07-01", "2026-06-30"),
         units=((40, 100),), leases=((0, "2024-09-20", "2024-10-06"),),
         released={"2024": (("706.83",), ("3367.82", "3575.70")), "2025": ((), ("15175.97",)),
                   "2026": ((), ("7525.62",))}),
    # The reproduction of #1275, worked out in `test_the_reproduction_of_1275_adds_up_to_the_cost`.
    Case("reproduction_of_1275", "WOHNFLAECHE", "3.65", ("2025-07-01", "2026-06-30"),
         units=((50, 100), (50, 100)),
         leases=((0, "2024-12-18", None), (1, "2024-12-18", "2026-03-28"), (1, "2026-04-17", None)),
         released={"2025": (("0.92", "0.91"), ()), "2026": (("0.91", "0.44", "0.38"), ("0.09",))}),
)
BY_NAME = {case.name: case for case in CASES}


def _statements(case: Case) -> dict[str, tuple[list[Decimal], list[Decimal]]]:
    """What the engine computes now for every window of the case: (total cost per overlapping lease, vacancy shares)."""
    units = tuple(UnitInput(id=_id(10, i), number=str(i + 1), usage_type="WOHNUNG", area=Decimal(u[0]),
                            heated_area=Decimal(u[0]), mea=Decimal(u[1]),
                            consumption=Decimal(u[2]) if len(u) > 2 else None) for i, u in enumerate(case.units))
    leases = tuple(LeasePeriodInput(lease_agreement_id=_id(100, n), unit_id=units[unit].id,
                                    tenant_profile_id=_id(1100, n), valid_from=date.fromisoformat(start),
                                    valid_to=date.fromisoformat(end) if end else None)
                   for n, (unit, start, end) in enumerate(case.leases))
    owners = tuple(OwnerPeriodInput(unit_id=u.id, owner_profile_id=_id(900), valid_from=date(2000, 1, 1), valid_to=None)
                   for u in units)
    manual = tuple(ManualAmountInput(unit_id=u.id, amount=Decimal(amount)) for u, amount in zip(units, case.manual))
    position = CostPositionInput(cost_entry_id=_id(50), category_id=_id(99), category_code="X", label="Kosten",
                                 gross_amount=Decimal(case.total), service_period_from=date.fromisoformat(case.service[0]),
                                 service_period_to=date.fromisoformat(case.service[1]), tenant_distribution_key=case.key,
                                 tenant_apportionable="UMLAGEFAEHIG", manual_amounts=manual)
    computed = {}
    for window in case.released:
        start, end = WINDOWS[window]
        overlapping = [lease for lease in leases
                       if lease.valid_from <= end and (lease.valid_to is None or lease.valid_to >= start)]
        results = [compute_bk_settlement(SettlementInput(
            period_start=start, period_end=end, property=PropertyInput(id=_id(1), name="Haus", management_type="MIET"),
            target_lease_agreement_id=lease.lease_agreement_id, units=units, lease_periods=leases, owner_periods=owners,
            cost_positions=(position,), advance_payments_total=Decimal("0.00")))
            # The vacancy shares do not depend on the billed lease: a window without a lease reads them off any.
            for lease in (overlapping or leases[:1])]
        computed[window] = ([result.total_cost for result in results] if overlapping else [],
                            [share.amount for share in results[0].vacancy_attribution])
    return computed


def _released(case: Case) -> dict[str, tuple[list[Decimal], list[Decimal]]]:
    return {window: ([Decimal(a) for a in tenants], [Decimal(a) for a in vacancy])
            for window, (tenants, vacancy) in case.released.items()}


def _sum(cells: dict[str, tuple[list[Decimal], list[Decimal]]], windows) -> Decimal:
    return sum((amount for window in windows for part in cells[window] for amount in part), Decimal("0.00"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_the_cells_of_a_pinned_source_are_the_ones_released_up_to_m3_7_0(case):
    # The pinned cells themselves add up to the cost (credits included): the sums are the cost to the cent.
    assert _sum(_released(case), case.released) == Decimal(case.total)
    assert _statements(case) == _released(case)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_the_windows_of_a_pinned_source_add_up_to_the_cost_with_any_window_frozen_from_m3_7_0(case):
    # An earlier statement stays as engine m3.7.0 finalized it, the later ones are computed now: whichever windows are
    # the frozen ones (none, the first, the first two, ..., all), the statements and the vacancy shares total the cost.
    frozen, live, windows = _released(case), _statements(case), list(case.released)
    for count in range(len(windows) + 1):
        total = _sum(frozen, windows[:count]) + _sum(live, windows[count:])
        assert total == Decimal(case.total), (case.name, "frozen windows", windows[:count], "total", total)


def test_the_reproduction_of_1275_adds_up_to_the_cost():
    """3,65 EUR for 01.07.2025 to 30.06.2026 (365 days) by Wohnflaeche over two flats of 50 m2, statements 2025 and 2026.

    Flat 1: tenant A from 18.12.2024. Flat 2: tenant B until 28.03.2026, empty 29.03. to 16.04.2026 (19 days), tenant C
    from 17.04.2026 (75 days). Each flat weighs 1/2, a day 1/730 of the cost = 0,005 EUR: A 365 days 1,825, B 271 days
    1,355, the vacancy 19 days 0,095, C 75 days 0,375. The floors 1,82 / 1,35 / 0,09 / 0,37 total 3,63: two cents are
    spare and the four sub-cent remainders all are exactly 0,005. As released up to m3.7.0 they go to A and C: A 1,83,
    B 1,35, vacancy 0,09, C 0,38 (the exact order of #1265 gave them to A and B, C 0,37).

    The statements select the day shares of these cells by cumulative cents: 2025 is 184 of A's 365 days and 184 of B's
    271, A 1,83 * 184/365 = 0,9225 -> 0,92, B 1,35 * 184/271 = 0,9166 -> 0,91; 2026 is the rest, A 1,83 - 0,92 = 0,91, B
    1,35 - 0,91 = 0,44, C 0,38, the vacancy 0,09. Together 1,83 + 1,73 + 0,09 = 3,65.
    """
    case = BY_NAME["reproduction_of_1275"]
    frozen_2025 = [Decimal("0.92"), Decimal("0.91")]  # as engine m3.7.0 finalized the statements of A and B for 2025
    live = _statements(case)
    assert live["2025"] == (frozen_2025, [])
    assert live["2026"] == ([Decimal("0.91"), Decimal("0.44"), Decimal("0.38")], [Decimal("0.09")])
    assert sum(frozen_2025) + sum(live["2026"][0]) + sum(live["2026"][1]) == Decimal("3.65")
