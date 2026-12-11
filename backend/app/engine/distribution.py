"""Per-key weight vectors (section 2) + time x key chaining (section 3.2).

For ONE cost position the engine builds, for every (unit, time-slice) cell of
the whole property, the EXACT ungerounded share, then rounds the whole set
ONCE via distribute_amount (ADR-0005 reihenfolge-disziplin).  This module
produces those cells; settlement.py assembles them into the addressee's bill
and the vacancy attribution.

Distribution universe (section 3.2 "Reihenfolge der Verteilungs-Universen"):
  1. key-share of each UNIT over the whole property (universe = all
     participating units), exact: w_i / sum(w).
  2. time split of that unit-share across the unit's tenant/vacancy slices,
     exact: x time_factor(slice vs service period).
  -> cell exact factor f_{i,s} = (w_i / sum(w)) * time_factor_{i,s}.
The complete source cover is balanced independently of the selected statement.
Sources may cross settlement-period boundaries: each run selects only its share.
Consumption weights always describe the full property period; interim readings
split only that unit's share, with days used between missing interim boundaries.
Adjacent windows select cumulative cents, preserving tenant/vacancy reconciliation.

The cents are cut by EXACT weights: every cell hands distribute_amount a Fraction (the unit's weight times its
time or consumption factor, no quotient rounded to Decimal precision). A rounded quotient (1/18, say) made the
floors of the cells lose a cent each, so a building of equal units was refused for remainder cents (#1265). The
Decimal factors stay what Cell.exact shows. Only the floors and the number of spare cents are exact: who takes a spare
cent of an exact tie is ranked by the Decimal weights engine m3.7.0 handed over (rank_weights, #1275), so that every
statement of a cost over several periods, an earlier one finalized under an older engine version included, comes from
one split.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction

from app.engine.periods import (
    CoverPeriod,
    KIND_TENANT,
    KIND_VACANCY,
    exact_time_factor,
    overlap_days,
    time_factor,
)
from app.engine.rounding import DistributionError, distribute_amount, day_share_for_period, round_money
from app.engine.person_days import person_days, person_day_share
from app.engine.types import (
    APPORTIONABLE_AMOUNT_REQUIRED,
    CostPositionInput,
    DIRECT_KEYS,
    EXTERNAL_APPORTIONABLE,
    UnitInput,
    WEIGHTED_KEYS,
    WegCostPositionInput,
)


@dataclass(frozen=True)
class Cell:
    """One (unit, time-slice) result cell for a position after rounding."""

    unit_id: uuid.UUID
    cover: CoverPeriod
    exact: Decimal  # ungerounded share (key x time)
    amount: Decimal  # final cent amount (after the single Largest-Remainder pass)
    # The key-base numerator/denominator and time fraction for the rechenweg.
    key_base_share: Decimal | None
    key_base_total: Decimal | None
    time_days: int
    time_total_days: int


def _unit_weight(unit: UnitInput, key: str) -> Decimal:
    """The exact weight of `unit` for a weighted distribution key (section 2.2).

    Raises EngineValidationError-style DistributionError if the required base
    quantity is missing (NULL) -- NEVER a silent 0 (that would mis-distribute
    cost unnoticed, section 2.6 #2).
    """
    if key == "MEA":
        val = unit.mea
    elif key == "WOHNFLAECHE":
        val = unit.area
    elif key == "BEHEIZTE_FLAECHE":
        val = unit.heated_area
    elif key == "EINHEIT":
        return Decimal(1)
    elif key == "VERBRAUCH":
        val = unit.consumption
    else:
        raise DistributionError(f"Unknown weighted key: {key}")

    if val is None:
        raise DistributionError(
            f"Unit {unit.number} ({unit.id}) is missing the base quantity for "
            f"key {key}; cannot distribute (escalate -- no silent 0). "
            f"section 2.6"
        )
    if val < 0:
        raise DistributionError(
            f"Unit {unit.number} ({unit.id}) has negative base for key {key}: {val}"
        )
    return val


def effective_total(position: CostPositionInput) -> Decimal:
    """The Mieter-relevant total to distribute for a position (section 6.2).

    - UMLAGEFAEHIG / MANUELL_PRUEFEN(bestaetigt) / EINHEIT etc: gross_amount.
    - GEMISCHT_PRUEFEN / TEILWEISE_PRUEFEN (CO2): apportionable_tenant_amount
      (the explicitly herausgerechnete Mieteranteil) -- REQUIRED, else escalate;
      and it is part of the cost, so it lies between zero and gross_amount (#1344).
    - EXTERNE_ABRECHNUNG: sum of the per-unit external tenant amounts.
    - MANUELLER_BETRAG: sum of the per-unit manual amounts.
    """
    key = position.tenant_distribution_key
    appo = position.tenant_apportionable

    if key == "EXTERNE_ABRECHNUNG":
        return sum((e.tenant_amount for e in position.external_amounts), Decimal(0))
    if key == "MANUELLER_BETRAG":
        return sum((m.amount for m in position.manual_amounts), Decimal(0))

    if appo in APPORTIONABLE_AMOUNT_REQUIRED:
        return required_tenant_share(position)

    return position.gross_amount


def _german_amount(amount: Decimal) -> str:
    """1234.5 -> '1.234,50'; sub-cent digits are never rounded away, a refusal naming equal sums would contradict itself."""
    shown = round_money(amount)
    if shown != amount:
        shown = amount.normalize()
    return f"{shown:,f}".replace(",", "_").replace(".", ",").replace("_", ".")


class DirectAmountsExceedCostError(DistributionError):
    """The per-unit direct amounts of a position add up to more than the position may pass on (#1344).

    MANUELLER_BETRAG and EXTERNE_ABRECHNUNG charge the amounts a case worker typed; a sum above the cost would
    charge money that was never spent (§ 556 BGB). Raised by both engines (tenant and WEG). Structured so the
    service answers with a code and the cost, never by parsing the message: `str(exc)` is the German message,
    `refusal()` the structured 422 detail.
    """

    code = "direct_amounts_exceed_cost"

    def __init__(self, position: CostPositionInput | WegCostPositionInput, direct_total: Decimal, cost_total: Decimal) -> None:
        self.cost_entry_id = position.cost_entry_id
        self.direct_total = direct_total
        self.cost_total = cost_total
        super().__init__(
            f"Von der Kostenposition „{position.label}“ dürfen höchstens {_german_amount(cost_total)} € umgelegt "
            f"werden, die eingetragenen Beträge je Einheit ergeben aber zusammen {_german_amount(direct_total)} €. "
            f"Bitte korrigieren Sie die Beträge je Einheit, damit ihre Summe diesen Betrag nicht übersteigt."
        )

    def refusal(self) -> dict:
        return {
            "code": self.code, "cost_entry_id": str(self.cost_entry_id), "direct_total": str(self.direct_total),
            "cost_total": str(self.cost_total), "message": str(self),
        }


def require_direct_sum_within_cost(
    position: CostPositionInput | WegCostPositionInput, direct_total: Decimal, cost_total: Decimal
) -> None:
    """Refuse per-unit direct amounts that add up to more than the position may pass on (#1344).

    "More" is beyond the cost in the cost's own direction: above a positive or zero cost, below a credit note's
    negative one. A lower sum is not refused: a run may describe only a window of the cost (m3 section 5.2), a unit
    may carry no amount, and the landlord may pass on less than the cost.
    """
    if _beyond_cost(direct_total, cost_total):
        raise DirectAmountsExceedCostError(position, direct_total, cost_total)


def _beyond_cost(direct_total: Decimal, cost_total: Decimal) -> bool:
    """Whether a sum passes on more than the cost, in the cost's own direction (above a positive or zero cost, below a credit)."""
    return direct_total > cost_total if cost_total >= 0 else direct_total < cost_total


class DirectAmountsAcrossStatementsExceedCostError(DistributionError):
    """The per-unit direct amounts of one cost in all standing tenant statements add up to more than it may pass on (#1357).

    A statement carries only the amounts of its own unit, so the check of one statement (DirectAmountsExceedCostError)
    cannot see that two statements of 80,00 EUR each charge 160,00 EUR on a cost of 100,00 EUR. Structured like it:
    `str(exc)` is the German message, `refusal()` the structured 422 detail. `other_total` is what the other statements
    state, `own_total` what this one states, `total` what the cost would pass on in all (a unit's amount that several
    statements carry counts once, so it is not always their sum).
    """

    code = "direct_amounts_across_statements_exceed_cost"

    def __init__(self, position: CostPositionInput, other_total: Decimal, own_total: Decimal, total: Decimal,
                 cost_total: Decimal) -> None:
        self.cost_entry_id = position.cost_entry_id
        self.other_total, self.own_total, self.total, self.cost_total = other_total, own_total, total, cost_total
        once = ("" if total == other_total + own_total else
                " Der Betrag einer Einheit, den mehrere Abrechnungen derselben Einheit tragen, zählt nur einmal.")
        super().__init__(
            f"Von der Kostenposition „{position.label}“ dürfen höchstens {_german_amount(cost_total)} € umgelegt "
            f"werden. In anderen Abrechnungen sind dafür schon {_german_amount(other_total)} € eingetragen, in dieser "
            f"Abrechnung {_german_amount(own_total)} €; zusammen sind das {_german_amount(total)} €.{once} "
            f"Bitte korrigieren Sie die Beträge je Einheit, damit die Summe über alle Abrechnungen diesen Betrag "
            f"nicht übersteigt."
        )

    def refusal(self) -> dict:
        return {
            "code": self.code, "cost_entry_id": str(self.cost_entry_id), "other_total": str(self.other_total),
            "own_total": str(self.own_total), "direct_total": str(self.total), "cost_total": str(self.cost_total),
            "message": str(self),
        }


def direct_amount_facts(position: CostPositionInput, statement_id: uuid.UUID) -> dict[tuple, Decimal]:
    """The facts one statement states with the per-unit direct amounts of a position, one amount per fact (#1357).

    What counts as ONE fact, however many statements carry it, follows what the engine does with the amount:
    - MANUELLER_BETRAG: the amount of a unit for the whole service period. The engine splits it by days between the
      unit's tenants and the vacancy (m3 section 2.5), so the statements of the tenants of one unit each carry the same
      unit amount and it is passed on once. Key: the unit.
    - EXTERNE_ABRECHNUNG, dated: the amount of one occupancy period of a unit, charged to that slice (section 5.2).
      Key: unit and period.
    - EXTERNE_ABRECHNUNG, undated: it describes the selected run and is charged in full to its tenant (section 5.2:
      "entering the same undated amount again ... charges it again"), so every statement states its own. Key: the
      statement and the unit.
    Rows of one key inside a statement add up, as the engine adds them. A direct key without a definition here is
    refused, never read as "no amounts": the guard test names every key of DIRECT_KEYS.
    """
    key = position.tenant_distribution_key
    facts: dict[tuple, Decimal] = {}

    def state(fact: tuple, amount: Decimal) -> None:
        facts[fact] = facts.get(fact, Decimal(0)) + amount

    if key == "MANUELLER_BETRAG":
        for manual in position.manual_amounts:
            state(("unit", manual.unit_id), manual.amount)
    elif key == "EXTERNE_ABRECHNUNG":
        for external in position.external_amounts:
            if external.period_from is None or external.period_to is None:
                state(("run", statement_id, external.unit_id), external.tenant_amount)
            else:
                state(("period", external.unit_id, external.period_from, external.period_to), external.tenant_amount)
    else:
        raise DistributionError(f"Position {position.category_code} ({position.cost_entry_id}): key {key} has no "
                                f"definition of the amounts it states across statements (#1357)")
    return facts


def require_direct_total_across_statements(
    position: CostPositionInput, statement_id: uuid.UUID, others: Mapping[uuid.UUID, CostPositionInput]
) -> None:
    """Refuse a statement whose direct amounts, with those of the other standing statements of the cost, pass on more than it may (#1357).

    `position` carries the amounts of the statement `statement_id` that is being calculated; `others` maps every other
    standing statement of the cost to a copy of the position that carries ITS amounts. The limit is the one of
    direct_amounts_cap, and "more" is beyond it in the cost's direction (a credit note may not be credited beyond its
    amount), both as for a single statement. Each fact (direct_amount_facts) counts once; where several statements state
    the same one with different amounts, the one furthest in the cost's direction counts, which is the most that the
    statements can pass on in all, as each of them charges a part of the amount.

    Only an amount that this statement adds is refused: a statement without an amount for the cost contributes nothing
    (unknown is not zero, and not a reason to refuse what it does not state), neither does one whose facts the other
    statements state in full already. A lower sum is not refused, as for a single statement (m3 section 2.5).
    """
    own = direct_amount_facts(position, statement_id)
    if not own or not others:
        return
    cost_total = direct_amounts_cap(position)
    furthest = max if cost_total >= 0 else min
    elsewhere: dict[tuple, Decimal] = {}
    for other_id, other in others.items():
        for fact, amount in direct_amount_facts(other, other_id).items():
            elsewhere[fact] = furthest(elsewhere[fact], amount) if fact in elsewhere else amount
    together = dict(elsewhere)
    for fact, amount in own.items():
        together[fact] = furthest(together[fact], amount) if fact in together else amount
    other_total = sum(elsewhere.values(), Decimal(0))
    total = sum(together.values(), Decimal(0))
    if total != other_total and _beyond_cost(total, cost_total):
        raise DirectAmountsAcrossStatementsExceedCostError(
            position, other_total, sum(own.values(), Decimal(0)), total, cost_total)


class ApportionableAmountExceedsCostError(DistributionError):
    """The apportionable_tenant_amount of a position lies outside the position itself (#1344).

    The amount is the part of the cost that the case worker determined as the tenant's share (m3 section 6.2, m2
    section 2.1); a part is neither more than the cost nor of the opposite sign. Passing it on would charge money
    that was never spent. Refused rather than cut to the cost: M3 computes only with the values the user determined
    and decides nothing anew (section 6.1). Structured like DirectAmountsExceedCostError: `refusal()` is the 422.
    """

    code = "apportionable_amount_exceeds_cost"

    def __init__(self, position: CostPositionInput, apportionable_amount: Decimal) -> None:
        self.cost_entry_id = position.cost_entry_id
        self.apportionable_amount = apportionable_amount
        self.cost_total = position.gross_amount
        super().__init__(
            f"Der umzulegende Anteil der Kostenposition „{position.label}“ beträgt {_german_amount(apportionable_amount)} €. "
            f"Er muss zwischen 0,00 € und dem Betrag der Position ({_german_amount(position.gross_amount)} €) liegen. "
            f"Bitte korrigieren Sie den umlagefähigen Anteil der Kostenposition."
        )

    def refusal(self) -> dict:
        return {
            "code": self.code, "cost_entry_id": str(self.cost_entry_id),
            "apportionable_amount": str(self.apportionable_amount), "cost_total": str(self.cost_total),
            "message": str(self),
        }


def require_share_within_cost(position: CostPositionInput, share: Decimal) -> None:
    """Refuse a tenant share that is not between zero and the gross amount of its position (#1344)."""
    gross = position.gross_amount
    if not min(Decimal(0), gross) <= share <= max(Decimal(0), gross):
        raise ApportionableAmountExceedsCostError(position, share)


def required_tenant_share(position: CostPositionInput) -> Decimal:
    """The apportionable_tenant_amount of a GEMISCHT_PRUEFEN / TEILWEISE_PRUEFEN position (section 6.2).

    Required: unknown is neither zero nor the gross amount, so a position without it is refused, on a weighted and on
    a direct key alike. And it is a part of the cost, never beyond it (require_share_within_cost).
    """
    share = position.apportionable_tenant_amount
    if share is None:
        raise DistributionError(
            f"Position {position.category_code} ({position.cost_entry_id}) "
            f"has tenant_apportionable={position.tenant_apportionable} but no apportionable_tenant_amount; "
            f"the umzulegender Mieteranteil is undefined (escalate -- do not "
            f"silently apportion gross). section 6.2"
        )
    require_share_within_cost(position, share)
    return share


def direct_amounts_cap(position: CostPositionInput) -> Decimal:
    """The amount the per-unit direct amounts of a tenant position may add up to (#1344).

    The explicit apportionable_tenant_amount where the cost has one that counts: for the classes whose umzulegender
    Betrag it is (required, see required_tenant_share), and for the external heating statement when one was entered
    (m3 section 5.1, "the tenant-relevant part of the external statement"; its per-unit amounts are the share, so
    without one the gross amount limits). Otherwise the gross amount, as effective_total reads it for every other
    key; a stale amount on a fully apportionable cost does not limit.
    """
    if position.tenant_apportionable in APPORTIONABLE_AMOUNT_REQUIRED:
        return required_tenant_share(position)
    share = position.apportionable_tenant_amount
    if share is not None and position.tenant_apportionable in EXTERNAL_APPORTIONABLE:
        require_share_within_cost(position, share)
        return share
    return position.gross_amount


def is_billable_to_tenant(position: CostPositionInput) -> bool:
    """Whether a position is apportioned to the tenant at all (section 6.2).

    NICHT_UMLAGEFAEHIG never appears in a Mieter-BK (invariant I-F). For
    MANUELL_PRUEFEN the position is only billed if it carries a positive
    effective amount that the clerk consciously set as apportionable; here we
    treat a missing/None gross with that flag as not-billable. All other
    apportionability flags map to a defined effective total via effective_total.
    """
    return position.tenant_apportionable != "NICHT_UMLAGEFAEHIG"


def distribute_position(
    position: CostPositionInput,
    units: list[UnitInput],
    covers_by_unit: dict[uuid.UUID, list[CoverPeriod]],
    *,
    period_start: date | None = None,
    period_end: date | None = None,
    allocation_period: tuple[date, date] | None = None,
) -> list[Cell]:
    """Distribute one position over all (unit, slice) cells, rounded once.

    Returns one Cell per (participating unit, time-slice). Direct-amount keys
    (EXTERNE_ABRECHNUNG / MANUELLER_BETRAG) assign the per-unit amount and then
    split it by time across that unit's slices; weighted keys build the
    key-share x time factor for every cell. The single Largest-Remainder pass
    runs over the complete source cover so sum(amounts) == effective_total
    exactly. Optional inclusive run bounds then select each cell's day share.
    """
    key = position.tenant_distribution_key
    if key is None:
        raise DistributionError(
            f"Position {position.category_code} ({position.cost_entry_id}) has no "
            f"tenant_distribution_key; cannot distribute."
        )

    units_by_id = {unit.id: unit for unit in units}
    total = effective_total(position)
    sp_from = position.service_period_from
    sp_to = position.service_period_to
    if key == "VERBRAUCH" and allocation_period is not None:
        # Annual quantities set building-wide weights; the invoice alone
        # delimits its cost pool and the within-unit occupant split.
        total = day_share_for_period(total, sp_from, sp_to, *allocation_period)
        sp_from = max(sp_from, allocation_period[0])
        sp_to = min(sp_to, allocation_period[1])

    # Build (unit, cover, exact-weight, base_share, base_total, distribution-weight) per cell. The Decimal
    # exact-weight is the unrounded factor Cell.exact shows; the distribution weight is what distribute_amount
    # cuts the cents by: an exact Fraction (#1265).
    cell_specs: list[tuple[uuid.UUID, CoverPeriod, Decimal, Decimal | None, Decimal | None, Fraction]] = []

    if key == "EXTERNE_ABRECHNUNG":
        # The external statement (Messdienst) already delivers a per-(unit,
        # occupancy period) tenant share. Assign each value DIRECTLY to the
        # matching cover slice -- NO key distribution and NO time re-split
        # (that is the whole point of EXTERNE_ABRECHNUNG; section 2.5/5.2).
        _check_direct_sum(position, key)
        for ext in position.external_amounts:
            covers = covers_by_unit.get(ext.unit_id, [])
            if ext.period_from is None or ext.period_to is None:
                # Undated provider amounts describe the selected run. Later
                # tenancies outside it must not make that assignment ambiguous.
                covers = [c for c in covers if overlap_days(
                    c.start, c.end, period_start or sp_from, period_end or sp_to,
                )]
            cover = _match_slice(
                covers,
                ext.period_from,
                ext.period_to,
            )
            if cover is None:
                raise DistributionError(
                    f"Position {position.category_code} ({position.cost_entry_id}): "
                    f"external amount for unit {ext.unit_id} period "
                    f"[{ext.period_from}..{ext.period_to}] matches no occupancy "
                    f"slice -- escalate. section 5.2"
                )
            cell_specs.append((ext.unit_id, cover, ext.tenant_amount, ext.tenant_amount, None,
                               Fraction(ext.tenant_amount)))
    elif key == "MANUELLER_BETRAG":
        # A deliberately clerk-set per-unit amount (Sonderfall). Split it by
        # time across that unit's slices (single-tenant unit -> whole amount
        # to that tenant; a mid-period change splits proportionally by days).
        _check_direct_sum(position, key)
        per_unit = _direct_per_unit_amounts(position, key)
        for unit in units:
            amt = per_unit.get(unit.id)
            if amt is None:
                continue
            for cover in covers_by_unit.get(unit.id, []):
                f = time_factor(sp_from, sp_to, cover.start, cover.end)
                if f == 0:
                    continue
                weight = amt * f  # exact contribution of this cell
                cell_specs.append((unit.id, cover, weight, amt, None,
                                   Fraction(amt) * exact_time_factor(sp_from, sp_to, cover.start, cover.end)))
    elif key == "PERSONENZAHL":
        # Integrate each actual occupant/vacancy cell before rounding. A dated
        # change never becomes a uniform time split of a unit's annual share.
        weighted = [(u.id, c, Decimal(person_days(u, max(c.start, sp_from), min(c.end, sp_to),
                        is_vacancy=c.kind == KIND_VACANCY)))
                    for u in units for c in covers_by_unit.get(u.id, [])
                    if overlap_days(c.start, c.end, sp_from, sp_to)]
        weight_sum = sum((w for _, _, w in weighted), Decimal(0))
        if weight_sum == 0:
            raise DistributionError("Summe der Personentage ist null; keine Verteilung möglich.")
        cell_specs = [(uid, cover, w / weight_sum, w, weight_sum, Fraction(w)) for uid, cover, w in weighted]
    elif key in WEIGHTED_KEYS:
        participating = [u for u in units if _participates(u, key)]
        weights = {u.id: _unit_weight(u, key) for u in participating}
        weight_sum = sum(weights.values(), Decimal(0))
        if weight_sum == 0:
            raise DistributionError(
                f"Position {position.category_code} ({position.cost_entry_id}): "
                f"sum of weights for key {key} is zero (no participating unit "
                f"with a positive base) -- escalate. section 2.6"
            )
        for unit in participating:
            w = weights[unit.id]
            key_share = w / weight_sum
            unit_covers = covers_by_unit.get(unit.id, [])
            quantities = [sum((quantity * time_factor(a, b, max(c.start, sp_from), min(c.end, sp_to))
                              for a, b, quantity in unit.consumption_periods), Decimal(0))
                          for c in unit_covers] if key == "VERBRAUCH" else []
            quantity_total = sum(quantities, Decimal(0))
            # The same quantities as exact fractions: they alone reach distribute_amount (#1265).
            exact_quantities = [sum((Fraction(quantity) * exact_time_factor(a, b, max(c.start, sp_from), min(c.end, sp_to))
                                     for a, b, quantity in unit.consumption_periods), Fraction(0))
                                for c in unit_covers] if key == "VERBRAUCH" else []
            exact_quantity_total = sum(exact_quantities, Fraction(0))
            for index, cover in enumerate(unit_covers):
                f = time_factor(sp_from, sp_to, cover.start, cover.end)
                if f == 0:
                    continue
                exact_f = exact_time_factor(sp_from, sp_to, cover.start, cover.end)
                if key == "VERBRAUCH" and unit.consumption_periods and quantity_total:
                    f = quantities[index] / quantity_total
                if key == "VERBRAUCH" and unit.consumption_periods and exact_quantity_total:
                    exact_f = exact_quantities[index] / exact_quantity_total
                weight = key_share * f  # exact factor of this cell
                base_share = w * f if key == "VERBRAUCH" and unit.consumption_periods else w
                # The weight sum divides out inside distribute_amount: w * f alone is the cell's exact weight.
                cell_specs.append((unit.id, cover, weight, base_share, weight_sum, Fraction(w) * exact_f))
    else:
        raise DistributionError(f"Unsupported distribution key: {key}")

    if not cell_specs:
        return []

    # Single Largest-Remainder pass over all cells (ADR-0005). The floors and the number of spare cents come from the
    # exact weights: pre-normalized repeating decimals made the floors lose cents (#1265). WHO takes a spare cent is
    # ranked by the shares of the weights engine m3.7.0 handed over (the Decimal cell weights; the person-days of
    # PERSONENZAHL as fractions), so that an exact tie resolves as released up to m3.7.0 and every statement of one cost,
    # whatever the engine version it was computed under, comes from the same split (#1275, ADR-0005 amendment).
    rounded = distribute_amount(
        total,
        [spec[5] for spec in cell_specs],
        rank_weights=[Fraction(spec[3]) if key == "PERSONENZAHL" else spec[2] for spec in cell_specs],
    )

    sp_total = _sp_total_days(sp_from, sp_to)
    cells: list[Cell] = []
    for (unit_id, cover, exact_weight, base_share, base_total, _), amount in zip(
        cell_specs, rounded
    ):
        source_cover = cover
        start = max(cover.start, sp_from, period_start or sp_from)
        end = min(cover.end, sp_to, period_end or sp_to)
        if start > end:
            continue
        cover = replace(cover, start=start, end=end)
        if key != "EXTERNE_ABRECHNUNG":
            source_start, source_end = max(source_cover.start, sp_from), min(source_cover.end, sp_to)
            if key == "PERSONENZAHL":
                unit = units_by_id[unit_id]
                vacancy = cover.kind == KIND_VACANCY
                amount = person_day_share(amount, unit, source_start, source_end, start, end, is_vacancy=vacancy)
                selected = Decimal(person_days(unit, start, end, is_vacancy=vacancy))
                selection_factor = selected / base_share if base_share else Decimal(0)
                base_share = selected
            else:
                amount = day_share_for_period(amount, source_start, source_end, start, end)
                selection_factor = time_factor(source_start, source_end, start, end)
            exact_weight *= selection_factor
            unit = units_by_id[unit_id]
            if key == "VERBRAUCH" and unit.consumption_periods:
                base_share *= selection_factor
        # time_days is the days of the SERVICE PERIOD this slice covered (the
        # numerator of the time factor), NOT the full slice length -- so the
        # rechenweg reads "<billed days>/<service-period days>" (BGH; matters
        # when the service period is shorter than the slice, e.g. a Dezember-
        # Nachberechnung in a full-year tenancy).
        billed_days = overlap_days(sp_from, sp_to, cover.start, cover.end)
        cells.append(
            Cell(
                unit_id=unit_id,
                cover=cover,
                exact=exact_weight if key in DIRECT_KEYS else (total * exact_weight),
                amount=amount,
                key_base_share=base_share,
                key_base_total=base_total,
                time_days=billed_days,
                time_total_days=sp_total,
            )
        )
    return cells


def _sp_total_days(sp_from, sp_to) -> int:
    from app.engine.periods import day_count

    return day_count(sp_from, sp_to)


def _participates(unit: UnitInput, key: str) -> bool:
    """Whether a unit participates in a weighted key.

    A unit participates if it has the required base quantity. For area/heated
    keys a unit with NULL area (e.g. a Stellplatz with no Wohnflaeche) does NOT
    participate (weight 0 by absence), rather than triggering a hard error --
    EXCEPT we still escalate if NO unit participates (handled by the caller).
    For EINHEIT every unit participates. For MEA, a NULL mea means the unit is
    not in the MEA universe.

    Distinction vs _unit_weight's hard error: _unit_weight errors when a unit
    that we DECIDED participates lacks its base. Here we decide participation.
    A unit explicitly carrying the base participates; one lacking it is simply
    out of this key's universe (section 2.2 "Stellplaetze ... Gewicht 0").
    """
    if key == "EINHEIT":
        return True
    if key == "MEA":
        return unit.mea is not None and unit.mea > 0
    if key == "WOHNFLAECHE":
        return unit.area is not None and unit.area > 0
    if key == "BEHEIZTE_FLAECHE":
        return unit.heated_area is not None and unit.heated_area > 0
    if key == "VERBRAUCH":
        return unit.consumption is not None and unit.consumption > 0
    return False


def _direct_items(
    position: CostPositionInput, key: str
) -> list[tuple[uuid.UUID, Decimal]]:
    if key == "EXTERNE_ABRECHNUNG":
        return [(e.unit_id, e.tenant_amount) for e in position.external_amounts]
    return [(m.unit_id, m.amount) for m in position.manual_amounts]


def _direct_per_unit_amounts(
    position: CostPositionInput, key: str
) -> dict[uuid.UUID, Decimal]:
    """Aggregate the per-unit direct amounts (MANUELLER_BETRAG)."""
    per_unit: dict[uuid.UUID, Decimal] = {}
    for unit_id, amt in _direct_items(position, key):
        per_unit[unit_id] = per_unit.get(unit_id, Decimal(0)) + amt
    return per_unit


def _check_direct_sum(position: CostPositionInput, key: str) -> None:
    """Plausibility check for direct-amount keys (section 2.5, #1344).

    Escalates on an empty amount set, and on per-unit/per-slice amounts that add up to more than the position may
    pass on: the gross amount, or the explicit apportionable_tenant_amount (direct_amounts_cap). The effective total
    of a direct key is that very sum (effective_total), so comparing the sum with it can fail for nothing.
    """
    items = _direct_items(position, key)
    if not items:
        raise DistributionError(
            f"Position {position.category_code} ({position.cost_entry_id}) uses key "
            f"{key} but carries no per-unit amounts -- escalate. section 2.5"
        )
    require_direct_sum_within_cost(
        position, sum((amt for _, amt in items), Decimal(0)), direct_amounts_cap(position)
    )


def _match_slice(
    covers: list[CoverPeriod],
    period_from,
    period_to,
) -> CoverPeriod | None:
    """Find the tenant cover slice an external amount belongs to.

    If the external amount carries no occupancy period (period_from/_to None),
    it applies to the unit as a whole; we attach it to the single tenant slice
    (or escalate via None if the unit has multiple tenant slices and no period
    is given -- ambiguous). With a period given, the slice with the largest
    day-overlap wins (the Messdienst's Zwischenablesung aligns to the change).
    """
    tenant_slices = [c for c in covers if c.kind == KIND_TENANT]
    if not tenant_slices:
        return None
    if period_from is None or period_to is None:
        # No period -> only unambiguous if exactly one tenant slice.
        return tenant_slices[0] if len(tenant_slices) == 1 else None
    best = None
    best_ov = 0
    for c in tenant_slices:
        ov = overlap_days(c.start, c.end, period_from, period_to)
        if ov > best_ov:
            best_ov = ov
            best = c
    return best
