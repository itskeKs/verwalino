"""Pure calculation aid for §557b BGB; no notice or delivery is performed."""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext


@dataclass(frozen=True)
class IndexRentResult:
    valid_from: date
    previous_valid_from: date
    previous_base_rent: Decimal
    base_rent: Decimal
    advance_payment: Decimal
    heating_advance_payment: Decimal = Decimal("0.00")


def _decimal(value: Decimal, name: str, places: int, *, positive: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"Der Wert „{name}“ muss eine gültige Zahl sein.")
    if value < 0 or (positive and value == 0) or value >= Decimal("1000000000000"):
        raise ValueError(f"Der Wert „{name}“ liegt außerhalb des unterstützten Bereichs. Bitte prüfen Sie Beträge und Indexwerte.")
    if value != value.quantize(Decimal(1).scaleb(-places)):
        raise ValueError(f"Der Wert „{name}“ hat zu viele Nachkommastellen.")


def index_effective_date(declaration_received_on: date) -> date:
    if not isinstance(declaration_received_on, date):
        raise ValueError("Bitte geben Sie ein gültiges Datum an.")
    absolute_month = declaration_received_on.year * 12 + declaration_received_on.month - 1 + 2
    year, month = divmod(absolute_month, 12)
    try:
        return date(year, month + 1, 1)
    except ValueError as exc:
        raise ValueError("Der Termin der Indexmiete liegt außerhalb des unterstützten Kalenderbereichs. Bitte prüfen Sie das Datum.") from exc


def calculate_index_rent(*, base_rent: Decimal, advance_payment: Decimal,
                         old_index: Decimal, new_index: Decimal,
                         previous_valid_from: date, declaration_received_on: date,
                         heating_advance_payment: Decimal = Decimal("0.00")) -> IndexRentResult:
    _decimal(base_rent, "Kaltmiete", 2)
    _decimal(advance_payment, "Betriebskosten-Vorauszahlung", 2)
    _decimal(heating_advance_payment, "Heizkosten-Vorauszahlung", 2)
    _decimal(old_index, "VPI alt", 6, positive=True)
    _decimal(new_index, "VPI neu", 6, positive=True)
    if old_index == new_index:
        raise ValueError("VPI alt und VPI neu müssen sich unterscheiden.")
    if not isinstance(previous_valid_from, date) or not isinstance(declaration_received_on, date):
        raise ValueError("Bitte geben Sie gültige Datumsangaben an.")
    try:
        effective = index_effective_date(declaration_received_on)
        anniversary = previous_valid_from.replace(
            year=previous_valid_from.year + 1,
            day=min(previous_valid_from.day, monthrange(previous_valid_from.year + 1, previous_valid_from.month)[1]),
        )
    except ValueError as exc:
        raise ValueError("Der Termin der Indexmiete liegt außerhalb des unterstützten Kalenderbereichs. Bitte prüfen Sie das Datum.") from exc
    if effective < anniversary:
        raise ValueError("Die Miete muss vor der Indexanpassung mindestens ein Jahr unverändert geblieben sein. Mit diesem Zugang der Erklärung würde die neue Miete zu früh gelten.")
    with localcontext() as context:
        context.prec = 50
        new_rent = (base_rent * new_index / old_index).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    _decimal(new_rent, "neue Kaltmiete", 2)
    return IndexRentResult(effective, previous_valid_from, base_rent, new_rent, advance_payment, heating_advance_payment)
