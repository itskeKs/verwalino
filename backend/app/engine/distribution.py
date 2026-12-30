"""Per-key weight vectors (section 2) + time x key chaining (section 3.2).

For ONE cost position the engine builds, for every (unit, time-slice) cell of
the whole property, the exact unrounded share. Each pool is rounded once
via distribute_amount (ADR-0005). A manual amount forms its own pool per
unit from m3.11.0, while other keys use one pass per position. This module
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
cent of an exact tie is ranked by the Decimal weights engine m3.7.0 handed over (rank_weights, #1275).
The ranking within a pool is unchanged even where #1376 separates previously pooled manual amounts.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import groupby, product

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
    amount: Decimal  # final cent amount (after balancing its pool)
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
        raise DistributionError("Der Verteilerschlüssel dieser Kostenposition wird nicht unterstützt.")

    if val is None:
        raise DistributionError(
            f"Für die Einheit {unit.number} fehlt der Wert für den Verteilerschlüssel, zum Beispiel Wohnfläche, "
            "beheizte Fläche oder Verbrauch. Bitte ergänzen Sie ihn an der Einheit oder in der Abrechnung."
        )
    if val < 0:
        raise DistributionError(
            f"Die Einheit {unit.number} hat für den Verteilerschlüssel einen negativen Wert. Bitte korrigieren Sie die Angabe."
        )
    return val


def effective_total(position: CostPositionInput) -> Decimal:
    """The Mieter-relevant total to distribute for a position (section 6.2).

    - UMLAGEFAEHIG / MANUELL_PRUEFEN(bestaetigt) / EINHEIT etc: gross_amount.
    - GEMISCHT_PRUEFEN / TEILWEISE_PRUEFEN (CO2): apportionable_tenant_amount
      (the explicitly herausgerechnete Mieteranteil) -- REQUIRED, else escalate;
      and it is part of the cost, so it lies between zero and gross_amount (#1344).
    - UMLAGEFAEHIG_EXTERN_PRUEFEN: the apportionable_tenant_amount where one was determined, else gross_amount (#1367).
    - EXTERNE_ABRECHNUNG: sum of the per-unit external tenant amounts.
    - MANUELLER_BETRAG: sum of the per-unit manual amounts.
    """
    key = position.tenant_distribution_key

    if key == "EXTERNE_ABRECHNUNG":
        return sum((e.tenant_amount for e in position.external_amounts), Decimal(0))
    if key == "MANUELLER_BETRAG":
        return sum((m.amount for m in position.manual_amounts), Decimal(0))

    return tenant_pool(position)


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
    """The reserved inputs or rounded charges across tenant statements exceed the cost (#1357)."""

    code = "direct_amounts_across_statements_exceed_cost"

    def __init__(self, position: CostPositionInput, other_total: Decimal, own_total: Decimal, total: Decimal,
                 cost_total: Decimal, *, charged: bool = False) -> None:
        self.cost_entry_id = position.cost_entry_id
        self.other_total, self.own_total, self.total, self.cost_total = other_total, own_total, total, cost_total
        once = ("" if total == other_total + own_total else
                " Der Betrag einer Einheit, den mehrere Abrechnungen derselben Einheit tragen, zählt nur einmal.")
        action = "berechnet" if charged else "eingetragen"
        correction = "die Abrechnungen" if charged else "die Beträge je Einheit"
        super().__init__(
            f"Von der Kostenposition „{position.label}“ dürfen höchstens {_german_amount(cost_total)} € umgelegt "
            f"werden. In anderen Abrechnungen sind dafür schon {_german_amount(other_total)} € {action}, in dieser "
            f"Abrechnung {_german_amount(own_total)} €; zusammen sind das {_german_amount(total)} €.{once} "
            f"Bitte korrigieren Sie {correction}, damit die Summe über alle Abrechnungen diesen Betrag "
            f"nicht übersteigt."
        )

    def refusal(self) -> dict:
        return {
            "code": self.code, "cost_entry_id": str(self.cost_entry_id), "other_total": str(self.other_total),
            "own_total": str(self.own_total), "direct_total": str(self.total), "cost_total": str(self.cost_total),
            "message": str(self),
        }


DirectAmountFacts = dict[tuple, Decimal]


def direct_amount_facts(
    position: CostPositionInput, statement_id: uuid.UUID, *, external_charge: Decimal | None = None,
) -> DirectAmountFacts:
    """Amounts reserved by one statement, keyed by how the engine charges them (#1357).

    A manual amount is split across occupants and run windows of the unit over its service period. A change to that
    period changes the basis of the split. An external amount is billed in full in the statement that selects it.
    Use the selected external charge when calculated, or reserve the saved entries of a reset draft until recomputed.
    """
    key = position.tenant_distribution_key
    if key == "MANUELLER_BETRAG":
        return {
            ("unit", unit_id, position.service_period_from, position.service_period_to): amount
            for unit_id, amount in _direct_per_unit_amounts(position, key).items() if amount
        }
    if key == "EXTERNE_ABRECHNUNG":
        if external_charge is None:
            external_charge = effective_total(position)
        return {("run", statement_id): external_charge} if external_charge else {}
    raise DistributionError(f"Für die Kostenposition „{position.label}“ lassen sich die Beträge nicht über mehrere "
                            "Abrechnungen prüfen.")


# Check at most this many complete selections per coupled component. Larger components get linear bounds.
MAX_DIRECT_RESERVATION_SELECTIONS = 64


def _largest_direct_facts(versions: Iterable[DirectAmountFacts]) -> DirectAmountFacts:
    strongest: DirectAmountFacts = {}
    for version in versions:
        for fact, amount in version.items():
            strongest[fact] = max(strongest.get(fact, amount), amount)
    return strongest


@dataclass(frozen=True)
class _ReservationOption:
    facts: DirectAmountFacts
    deltas: DirectAmountFacts


def _coupled_reservations(
    groups: Sequence[Sequence[_ReservationOption]],
) -> Iterable[list[Sequence[_ReservationOption]]]:
    """Partition chains by shared facts so independent choices never multiply each other's work."""
    chains_by_fact: dict[tuple, set[int]] = {}
    for index, versions in enumerate(groups):
        for version in versions:
            for fact in version.deltas:
                chains_by_fact.setdefault(fact, set()).add(index)

    unseen = set(range(len(groups)))
    while unseen:
        pending = [unseen.pop()]
        component = []
        while pending:
            versions = groups[pending.pop()]
            component.append(versions)
            for version in versions:
                for fact in version.deltas:
                    for index in chains_by_fact.pop(fact, ()):
                        if index in unseen:
                            unseen.remove(index)
                            pending.append(index)
        yield component


def _reservation_component_bounds(
    groups: Sequence[Sequence[_ReservationOption]],
) -> tuple[Decimal, Decimal, Sequence[_ReservationOption]]:
    """Return one reachable selection and an upper bound, oriented toward the limit."""
    selections = 1
    for versions in groups:
        selections *= len(versions)
        if selections > MAX_DIRECT_RESERVATION_SELECTIONS:
            break
    else:
        exact, selected = max(
            ((sum(_largest_direct_facts(option.deltas for option in state).values(), Decimal(0)), state)
             for state in product(*groups)), key=lambda result: result[0],
        )
        return exact, exact, selected

    deltas = [[option.deltas for option in versions] for versions in groups]
    strongest = _largest_direct_facts(version for versions in deltas for version in versions)
    required: set[tuple] = set()
    for versions in deltas:
        required.update(set(versions[0]).intersection(*versions[1:]))
    # A missing fact contributes zero. Only facts present in every selection can lower the bound.
    by_fact = sum((amount if fact in required else max(Decimal(0), amount)
                   for fact, amount in strongest.items()), Decimal(0))
    by_chain = sum((max(sum((amount for amount in version.values() if amount > 0), Decimal(0))
                        for version in versions) for versions in deltas), Decimal(0))
    by_chain += sum((strongest[fact] for fact in required if strongest[fact] < 0), Decimal(0))

    # Pick one actual version per chain. This can prove excess and can coincide with the bound.
    selected = tuple(max(versions, key=lambda option: sum(option.deltas.values(), Decimal(0))) for versions in groups)
    reachable = sum(_largest_direct_facts(option.deltas for option in selected).values(), Decimal(0))
    return reachable, min(by_fact, by_chain), selected


def _standing_direct_bounds(
    groups: Sequence[Sequence[DirectAmountFacts]], cost_total: Decimal, *, own: DirectAmountFacts | None = None,
) -> tuple[Decimal, Decimal, list[DirectAmountFacts]]:
    """Bound the signed reservation and retain the selection that proves the reachable total."""
    sign = -1 if cost_total < 0 else 1
    selected = [versions[0] for versions in groups if len(versions) == 1]
    fixed = _largest_direct_facts(
        {fact: amount * sign for fact, amount in version.items() if amount} for version in (*selected, own or {})
    )
    choices = []
    for versions in groups:
        if len(versions) <= 1:
            continue
        options = []
        for version in versions:
            delta: DirectAmountFacts = {}
            for fact, amount in version.items():
                if not amount:
                    continue
                oriented = amount * sign
                if fact in fixed:
                    oriented = max(Decimal(0), oriented - fixed[fact])
                if oriented:
                    delta[fact] = oriented
            options.append(_ReservationOption(version, delta))
        choices.append(options)

    reachable = bound = sum(fixed.values(), Decimal(0))
    for component in _coupled_reservations(choices):
        component_reachable, component_bound, component_selection = _reservation_component_bounds(component)
        reachable += component_reachable
        bound += component_bound
        selected.extend(option.facts for option in component_selection)
    return reachable * sign, bound * sign, selected


def require_direct_total_across_statements(
    position: CostPositionInput, statement_id: uuid.UUID, own: DirectAmountFacts,
    others: Mapping[uuid.UUID, Sequence[DirectAmountFacts]], *, finalizing: bool = False, uncertain: bool = False,
) -> None:
    """Refuse direct amounts that would push the cost over its tenant limit (#1357).

    A recalculation drops its own saved amounts. A correction still has its finalized original in its group when
    previewed or computed; finalizing it replaces that original atomically. An unknown or zero amount adds nothing.
    """
    if not own or not others:
        return
    other_groups = [group for slot, group in others.items() if slot != statement_id]
    own_original = () if finalizing else others.get(statement_id, ())
    cost_total = direct_amounts_cap(position)
    total, bound, witness = _standing_direct_bounds(other_groups, cost_total, own=own)
    if not _beyond_cost(bound, cost_total):
        return

    if not uncertain:
        prior_groups = [*other_groups, own_original] if own_original else other_groups
        prior_total, prior_bound, _ = _standing_direct_bounds(prior_groups, cost_total)
        sign = -1 if cost_total < 0 else 1
        if not finalizing and (bound - prior_total) * sign <= 0:
            return  # The standing alternatives already reserve at least as much as the proposed version.
        if total == bound and prior_total == prior_bound:
            if total != prior_total:
                other_facts = _largest_direct_facts(
                    {fact: amount * sign for fact, amount in version.items() if amount} for version in witness
                )
                other_total = sum(other_facts.values(), Decimal(0)) * sign
                raise DirectAmountsAcrossStatementsExceedCostError(
                    position, other_total, sum(own.values(), Decimal(0)), total, cost_total)
            return

        if _beyond_cost(total, cost_total):
            raise DistributionError(
                f"Für die Kostenposition „{position.label}“ kann eine Kombination der Abrechnungen "
                f"{_german_amount(total)} € erreichen. Die Umlagegrenze beträgt {_german_amount(cost_total)} €. "
                "Bitte prüfen Sie die Beträge je Einheit und die offenen Korrekturabrechnungen."
            )
    raise DistributionError(
        f"Für die Kostenposition „{position.label}“ konnte nicht sicher geprüft werden, ob die Beträge "
        f"der Abrechnungen gemeinsam innerhalb der Umlagegrenze von {_german_amount(cost_total)} € bleiben. "
        "Bitte prüfen Sie die Beträge je Einheit und die offenen Korrekturabrechnungen."
    )


def require_charged_total_across_statements(
    position: CostPositionInput, statement_id: uuid.UUID, own: Decimal,
    others: Mapping[uuid.UUID, Sequence[Decimal | None]], *, finalizing: bool = False,
) -> None:
    """Check rounded charges, with None for a version outside this cost position."""
    cost_total = direct_amounts_cap(position)
    zero = Decimal(0)
    if cost_total == zero:
        # A zero limit leaves room for neither a charge nor a credit. Report the new charge's direction first.
        directions = (min, max) if own < zero else (max, min)
    else:
        directions = (min,) if cost_total < zero else (max,)
    own_original = tuple(amount for amount in others.get(statement_id, ()) if amount is not None)
    # A recorded line or a proven reservation makes the original part of the cost even at zero charge.
    replacing_participation = finalizing and bool(own_original)
    for furthest in directions:
        baseline = zero if finalizing else furthest((zero, *own_original))
        if not replacing_participation and furthest(baseline, own) == baseline:
            continue
        # At a zero limit, a credit in one statement cannot cover a charge in another.
        other_total = zero
        for key, versions in others.items():
            if key == statement_id:
                continue
            amounts = tuple(zero if amount is None else amount for amount in versions)
            other_total += furthest(amounts if cost_total else (zero, *amounts))
        total = other_total + own
        if furthest(total, cost_total) != cost_total:
            raise DirectAmountsAcrossStatementsExceedCostError(position, other_total, own, total, cost_total, charged=True)


class ManualAmountDiffersAcrossStatementsError(DistributionError):
    """The statements of successive tenants must use the same manual amount for the unit."""

    def __init__(self, position: CostPositionInput, previous: Decimal) -> None:
        self.cost_entry_id = position.cost_entry_id
        self.conflict_message = (
            f"Für die Kostenposition „{position.label}“ sind für diese Einheit und denselben Leistungszeitraum "
            f"bereits {_german_amount(previous)} € als manueller Betrag eingetragen."
        )
        super().__init__(f"{self.conflict_message} Bitte verwenden Sie denselben Betrag.")

    def refusal(self) -> dict:
        return {"code": "manual_amount_differs_across_statements", "cost_entry_id": str(self.cost_entry_id),
                "message": str(self)}


def require_same_manual_unit_amount(
    position: CostPositionInput, previous: CostPositionInput, unit_id: uuid.UUID,
) -> None:
    """Compare explicit amounts on the same unit and service period, including an explicit zero."""
    if (position.tenant_distribution_key != "MANUELLER_BETRAG"
            or previous.tenant_distribution_key != "MANUELLER_BETRAG"
            or position.service_period_from != previous.service_period_from
            or position.service_period_to != previous.service_period_to):
        return
    own_amount = _direct_per_unit_amounts(position, "MANUELLER_BETRAG").get(unit_id)
    previous_amount = _direct_per_unit_amounts(previous, "MANUELLER_BETRAG").get(unit_id)
    if own_amount is not None and previous_amount is not None and own_amount != previous_amount:
        raise ManualAmountDiffersAcrossStatementsError(position, previous_amount)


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
            f"Für die Kostenposition „{position.label}“ fehlt der umlagefähige Betrag. "
            "Bitte ergänzen Sie ihn an der Kostenposition."
        )
    require_share_within_cost(position, share)
    return share


def tenant_pool(position: CostPositionInput) -> Decimal:
    """The part of a cost that may be passed on to tenants: the one decision of every reader (#1367).

    A recoverable position uses its explicit tenant share when the class requires one or when one was determined for
    an external review (UMLAGEFAEHIG_EXTERN_PRUEFEN, whose per-unit external amounts are the share, so it need not be
    entered). The share is a part of the cost (require_share_within_cost). Otherwise the gross amount is the pool: an
    unknown share is not zero, and a stale share on any other class does not limit. Read by the weighted keys
    (effective_total), the internal heating pool and the limit of the direct keys (direct_amounts_cap).
    """
    if position.tenant_apportionable in APPORTIONABLE_AMOUNT_REQUIRED:
        return required_tenant_share(position)
    share = position.apportionable_tenant_amount
    if share is not None and position.tenant_apportionable in EXTERNAL_APPORTIONABLE:
        require_share_within_cost(position, share)
        return share
    return position.gross_amount


def direct_amounts_cap(position: CostPositionInput) -> Decimal:
    """The tenant limit for direct inputs and charges across a cost chain with a direct version.

    A non-recoverable version has a zero tenant limit, including when it replaces a chargeable version. A recoverable
    version is limited by the pool every key shares (tenant_pool).
    """
    if not is_billable_to_tenant(position):
        return Decimal("0.00")
    return tenant_pool(position)


def is_billable_to_tenant(position: CostPositionInput) -> bool:
    """Whether a position is apportioned to the tenant at all (section 6.2).

    NICHT_UMLAGEFAEHIG never appears in a Mieter-BK (invariant I-F). For
    MANUELL_PRUEFEN the position is only billed if it carries a positive
    effective amount that the clerk consciously set as apportionable; here we
    treat a missing/None gross with that flag as not-billable. All other
    apportionability flags map to a defined effective total via effective_total.
    """
    return position.tenant_apportionable != "NICHT_UMLAGEFAEHIG"


_CellSpec = tuple[uuid.UUID, CoverPeriod, Decimal, Decimal | None, Decimal | None, Fraction]


def _split_manual_amounts(cell_specs: list[_CellSpec]) -> list[Decimal]:
    """The unit loop appends each flat's complete service-period cover contiguously."""
    rounded = []
    for _, group in groupby(cell_specs, key=lambda spec: spec[0]):
        cells = list(group)
        amount = cells[0][3]
        assert amount is not None
        if amount == 0:
            # Explicit zero still supplies a cost line for each tenant.
            rounded.extend([Decimal("0.00")] * len(cells))
        else:
            rounded.extend(distribute_amount(
                amount, [cell[5] for cell in cells], rank_weights=[cell[2] for cell in cells],
            ))
    return rounded


def distribute_position(
    position: CostPositionInput,
    units: list[UnitInput],
    covers_by_unit: dict[uuid.UUID, list[CoverPeriod]],
    *,
    period_start: date | None = None,
    period_end: date | None = None,
    allocation_period: tuple[date, date] | None = None,
) -> list[Cell]:
    """Balance the full source cover before selecting each cell's inclusive run days.

    MANUELLER_BETRAG splits each unit's amount among its own tenant and vacancy
    slices. Weighted keys share one pool across units. EXTERNE_ABRECHNUNG assigns
    each provider amount to its matching slice without a further time split.
    """
    key = position.tenant_distribution_key
    if key is None:
        raise DistributionError(
            f"Für die Kostenposition „{position.label}“ fehlt ein Verteilerschlüssel für die Mieter. "
            "Bitte ergänzen Sie ihn an der Kostenposition."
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
    cell_specs: list[_CellSpec] = []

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
                    f"Ein Betrag der externen Abrechnung zur Kostenposition „{position.label}“ lässt sich im berechneten "
                    "Teil des Leistungszeitraums keinem Mietzeitraum der Einheit eindeutig zuordnen. "
                    "Bitte prüfen Sie den Betrag und seinen Zeitraum."
                )
            cell_specs.append((ext.unit_id, cover, ext.tenant_amount, ext.tenant_amount, None,
                               Fraction(ext.tenant_amount)))
    elif key == "MANUELLER_BETRAG":
        # A deliberately clerk-set per-unit amount (Sonderfall). Split it by
        # time across that unit's slices (single-tenant unit -> whole amount
        # to that tenant; a mid-period change splits proportionally by days).
        per_unit = _direct_per_unit_amounts(position, key)
        if per_unit.keys() - units_by_id.keys():
            raise DistributionError(
                f"Die manuellen Beträge der Kostenposition „{position.label}“ enthalten eine Einheit, "
                "die nicht zur Abrechnung gehört."
            )
        _check_direct_sum(position, key)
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
                f"Für die Kostenposition „{position.label}“ lassen sich die Kosten nicht verteilen, weil ein Wert "
                "größer als 0 für den Verteilerschlüssel für die Mieter fehlt. Bitte prüfen Sie die Werte der "
                "Einheiten, beim Vorwegabzug Gewerbe sowohl der Gewerbeeinheiten als auch der übrigen Einheiten."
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
        raise DistributionError("Der Verteilerschlüssel dieser Kostenposition wird nicht unterstützt.")

    if not cell_specs:
        return []

    # Exact weights set floors and spare cents (#1265), released weights rank ties (#1275).
    # Only manual amounts have independent pools per unit (#1376). Keep the common
    # zero-weight refusal when every manual amount is zero.
    if key == "MANUELLER_BETRAG" and any(spec[3] for spec in cell_specs):
        rounded = _split_manual_amounts(cell_specs)
    else:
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
        if key == "MANUELLER_BETRAG":
            raise DistributionError(
                f"Für die Kostenposition „{position.label}“ sind keine manuellen Beträge eingetragen. "
                "Bitte geben Sie die Beträge der betroffenen Einheiten unter „Strukturierte Eingaben“ ein."
            )
        raise DistributionError(
            f"Für die Kostenposition „{position.label}“ sind keine Beträge der externen Abrechnung eingetragen. "
            "Bitte geben Sie die Beträge der betroffenen Einheiten unter „Strukturierte Eingaben“ ein."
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
