"""Support for the WEG engine tests: the Soll per unit (#899)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from app.engine import weg as weg_engine
from app.engine.types import UnitPlanInput, WegResult, WegSettlementInput


def with_unit_plan(inp: WegSettlementInput) -> WegSettlementInput:
    """Fill `plan_units` from the Soll per owner of a scenario in which every owner has one unit.

    Most scenarios state the Hausgeld Soll and the planned reserve per owner. The engine subtracts
    them per unit, so an owner's amounts are the unit's when the owner holds exactly one unit in the
    scenario (a seller and a buyer of the same unit then add up to the unit). A scenario with an owner
    of several units states `plan_units` itself; an input that has them is returned as it is.
    """
    if inp.plan_units:
        return inp
    units_of: dict = defaultdict(set)
    for period in inp.owner_periods:
        units_of[period.owner_profile_id].add(period.unit_id)
    advance: dict = defaultdict(lambda: Decimal("0.00"))
    reserve: dict = defaultdict(lambda: Decimal("0.00"))
    for source, target in ((inp.plan_advances, advance), (inp.plan_reserve, reserve)):
        for item in source:
            units = units_of[item.owner_profile_id]
            assert len(units) == 1, f"state plan_units: owner {item.owner_profile_id} holds {len(units)} units"
            target[next(iter(units))] += item.plan_advance_total
    plan_units = tuple(
        UnitPlanInput(unit, advance[unit], reserve[unit])
        for unit in sorted(set(advance) | set(reserve), key=str)
        if advance[unit] or reserve[unit]
    )
    return type(inp)(**{**inp.__dict__, "plan_units": plan_units})


def compute_with_unit_plan(inp: WegSettlementInput) -> WegResult:
    """The engine on `inp` with the Soll per unit derived from the Soll per owner (see with_unit_plan)."""
    return weg_engine.compute_weg_jahresabrechnung(with_unit_plan(inp))
