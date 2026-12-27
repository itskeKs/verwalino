"""Pure HeizkostenV allocation for separately established §7/§8 cost pools.

A missing reading is an error. Only explicit non-consumption accounting selects
an area/base fallback and §12(1)'s 15% tenant reduction. This is not a §9a
estimate, an exception assessment, or certification of a lawful cost pool.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from uuid import UUID

from app.engine.rounding import CENT, distribute_amount
from app.engine.types import (
    HeatingCostPoolInput,
    HeatingCostResult,
    HeatingPoolResult,
    HeatingUnitInput,
    HeatingUnitResult,
)

ZERO = Decimal("0.00")
REDUCTION = Decimal("0.15")

# Published VDI 2067 degree-day table, selected in issue #200:
# https://www.ista.com/de/kontakt-service/fachwissen/gradtagszahlentabelle/
# Each entry is (per mille, denominator in days). None uses the actual month
# length, including leap February. June–August share ONE 40-per-mille block.
DEGREE_DAY_TABLE = (
    (170, None), (150, None), (130, None), (80, None), (40, None),
    (40, 92), (40, 92), (40, 92), (30, None), (80, None),
    (120, None), (160, None),
)


def degree_day_weight(start: date, end: date) -> Fraction:
    """Inclusive calendar weight in per mille; never round daily weights."""
    weight = Fraction(0)
    while start <= end:
        days_in_month = monthrange(start.year, start.month)[1]
        through = min(end, date(start.year, start.month, days_in_month))
        per_mille, denominator = DEGREE_DAY_TABLE[start.month - 1]
        weight += Fraction(per_mille * ((through - start).days + 1), denominator or days_in_month)
        if through == end:
            break
        start = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return weight


def _quantity(value: Decimal, name: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"Heizkosten: Der Wert für „{name}“ muss eine Zahl ab 0 sein.")
    if value >= Decimal("1000000000000000000"):
        raise ValueError(f"Heizkosten: Der Wert für „{name}“ ist zu groß. Bitte prüfen Sie die Eingabe.")


def _validate_pool(pool: HeatingCostPoolInput) -> tuple[HeatingUnitInput, ...]:
    if pool.kind not in {"HEATING", "HOT_WATER"}:
        raise ValueError("Heizkosten: Heizung und Warmwasser müssen getrennt abgerechnet werden.")
    if pool.base_key not in {"AREA", "HEATED_AREA", "VOLUME"}:
        raise ValueError("Heizkosten: Der Grundkostenschlüssel wird nicht unterstützt.")
    if pool.kind == "HOT_WATER" and pool.base_key != "AREA":
        raise ValueError("Heizkosten: Die Grundkosten für Warmwasser werden nach der Wohn- oder Nutzfläche verteilt (§ 8 HeizkostenV). Bitte wählen Sie als Grundkostenschlüssel die Wohnfläche.")
    _quantity(pool.total_amount, "Gesamtkosten")
    if pool.total_amount >= Decimal("1000000000000") or pool.total_amount.quantize(CENT) != pool.total_amount:
        raise ValueError("Heizkosten: Die Gesamtkosten müssen ein centgenauer Betrag im zulässigen Bereich sein.")
    _quantity(pool.consumption_fraction, "Verbrauchsanteil")
    if not Decimal("0.50") <= pool.consumption_fraction <= Decimal("0.70"):
        raise ValueError("Heizkosten: Der Verbrauchsanteil muss 50–70 % und der Grundkostenanteil 30–50 % betragen.")
    if type(pool.consumption_recorded) is not bool or type(pool.mandatory_seventy_percent) is not bool:
        raise ValueError("Heizkosten: Bitte geben Sie an, ob der Verbrauch erfasst wurde und ob der Sonderfall nach § 7 HeizkostenV vorliegt.")
    if pool.mandatory_seventy_percent and (pool.kind != "HEATING" or pool.consumption_fraction != Decimal("0.70")):
        raise ValueError("Heizkosten: Der Sonderfall nach § 7 HeizkostenV gilt nur für die Heizung und verlangt einen Verbrauchsanteil von 70 %.")
    if not isinstance(pool.units, tuple) or not pool.units:
        raise ValueError("Heizkosten: Mindestens eine Einheit ist erforderlich.")
    identities = set()
    for unit in pool.units:
        if not isinstance(unit, HeatingUnitInput) or not isinstance(unit.unit_id, UUID) or unit.unit_id in identities:
            raise ValueError("Heizkosten: Jeder Nutzungsabschnitt muss eindeutig bestimmt sein.")
        identities.add(unit.unit_id)
        _quantity(unit.base_quantity, "Grundmenge")
        if pool.consumption_recorded:
            _quantity(unit.consumption, "Verbrauch")
            if unit.consumption_weight is not None and (
                not isinstance(unit.consumption_weight, Fraction)
                or not 0 <= unit.consumption_weight < 10**18
            ):
                raise ValueError("Heizkosten: Der Verbrauchswert eines Nutzungsabschnitts ist ungültig.")
        elif unit.consumption is not None:
            raise ValueError("Heizkosten: Ohne Verbrauchserfassung darf kein Verbrauch eingetragen sein.")
    if sum((u.base_quantity for u in pool.units), ZERO) == 0:
        raise ValueError("Heizkosten: Die Summe der Grundmengen muss größer als 0 sein. Bitte prüfen Sie die Flächen oder Volumen.")
    if pool.consumption_recorded and pool.total_amount > 0 and sum((u.consumption for u in pool.units), ZERO) == 0:
        raise ValueError("Heizkosten: Der erfasste Verbrauch ist bei allen Einheiten 0, deshalb lassen sich die Kosten nicht nach Verbrauch verteilen. Bitte prüfen Sie die Zählerstände oder die Verbrauchswerte.")
    return tuple(sorted(pool.units, key=lambda unit: unit.unit_id.int))


def _allocate_pool(pool: HeatingCostPoolInput, context: str) -> HeatingPoolResult:
    units = _validate_pool(pool)
    bases = [u.base_quantity for u in units]
    if pool.consumption_recorded:
        base_total, consumption_total = distribute_amount(
            pool.total_amount, [1 - pool.consumption_fraction, pool.consumption_fraction],
        )
        base_amounts = distribute_amount(base_total, bases)
        # A zero-cost pool may legitimately have recorded zero usage everywhere.
        consumption_amounts = (distribute_amount(consumption_total, [
            u.consumption_weight if u.consumption_weight is not None else u.consumption for u in units])
                               if pool.total_amount else [ZERO] * len(units))
    else:
        base_total, consumption_total = pool.total_amount, ZERO
        base_amounts = distribute_amount(base_total, bases)
        consumption_amounts = [ZERO] * len(units)
    reduced = not pool.consumption_recorded and context == "TENANT"
    rows = []
    for unit, base, consumption in zip(units, base_amounts, consumption_amounts, strict=True):
        gross = base + consumption
        # §12 is an individual user's right, not a cost redistributed to others.
        deduction = (gross * REDUCTION).quantize(CENT, rounding=ROUND_HALF_UP) if reduced else ZERO
        rows.append(HeatingUnitResult(
            unit.unit_id, unit.base_quantity, unit.consumption, base, consumption,
            gross, deduction, gross - deduction,
            "HeizkostenV §12(1): 15%" if reduced else None,
        ))
    return HeatingPoolResult(
        pool.kind, pool.base_key, pool.consumption_fraction, pool.consumption_recorded,
        "CONSUMPTION" if pool.consumption_recorded else "NON_CONSUMPTION",
        pool.total_amount, base_total, consumption_total,
        sum((r.reduction_amount for r in rows), ZERO), sum((r.amount_due for r in rows), ZERO), tuple(rows),
    )


def calculate_heating_costs(pools: tuple[HeatingCostPoolInput, ...], *, context: str) -> HeatingCostResult:
    """Allocate already separated costs; context must explicitly select TENANT/WEG_OWNER.

    The caller assesses applicable exceptions and supplies correct pool totals,
    base quantities and comparable consumption units. No meter estimation,
    fuel conversion, combined-plant separation or additional 3% rights occurs.
    """
    if context not in {"TENANT", "WEG_OWNER"}:
        raise ValueError("Heizkosten: Es fehlt die Angabe, ob für Mieter oder Eigentümer abgerechnet wird.")
    if not isinstance(pools, tuple) or not pools or any(not isinstance(p, HeatingCostPoolInput) for p in pools):
        raise ValueError("Heizkosten: Mindestens eine Kostenposition für Heizung oder Warmwasser ist erforderlich.")
    if len({p.kind for p in pools}) != len(pools):
        raise ValueError("Heizkosten: Dieselbe Kostenart würde doppelt abgerechnet.")
    with localcontext() as decimal_context:
        decimal_context.prec = 50
        results = tuple(_allocate_pool(p, context) for p in sorted(pools, key=lambda p: p.kind))
        return HeatingCostResult(
            results, sum((p.total_amount for p in results), ZERO),
            sum((p.reduction_total for p in results), ZERO), sum((p.amount_due for p in results), ZERO),
        )
