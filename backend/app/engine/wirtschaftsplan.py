"""Orchestrates one Wirtschaftsplan computation -> PlanResult (pure).

m4-weg-abrechnung.md section 5, ADR-0007 (decision E4-3b).

Forward-looking; NO Ist costs, NO Soll-Ist. Planned costs per category + the
planned reserve contribution are distributed to owners by MEA, then turned into
EQUAL MONTHLY rates, one per calendar month of the plan period and at most twelve
(the monatsbasierte Maßstab, ADR-0007; #602):

    Jahresvorschuss_owner = (Σ planned costs + reserve contribution) * MEA-share
    n                      = plan_instalment_count(period_start, period_end)
    monthly rates          = distribute_amount(Jahresvorschuss, [1]*n)
                             (Largest-Remainder, ADR-0005 -> Σ n rates ==
                              Jahresvorschuss exactly; no cent drift over the plan)

DISTINCT from the Ist-Abrechnung (which stays tag-exact, ADR-0004): the plan
abstracts from an unterjaehriger Eigentuemerwechsel (the plan plans for the unit;
who pays in which month is a payment/transition question M6). We take the owner
as of `period_start` (co-owners there split the unit by mea_share, m4 §4.3; shares that add
up to neither 1 nor 100 are refused like the annual settlement refuses them, #678).

EVERY cent split -- the MEA distribution AND the monthly rates -- runs through
the single central distribute_amount (ADR-0005). No second rounding place.

The MEA split weighs every owner cell EXACTLY: the unit's MEA, times the co-owner's mea_share over
the sum of the unit's shares, as Fractions -- never a quotient rounded to Decimal precision. A rounded
quotient (1/18, say) makes the floors of the cells lose a cent each, so a plan of equal units was
refused for remainder cents (#1254), and rounding noise decided exact ties of the remainders.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from fractions import Fraction

from app.engine.periods import owner_at, plan_instalment_count
from app.engine.rounding import DistributionError, distribute_amount, round_money as _money
from app.engine.types import (
    COST_GROUP_NICHT_UMLAGEFAEHIG,
    PlanOwnerResult,
    PlanResult,
    ResultLine,
    WirtschaftsplanInput,
)
from app.engine.weg import (
    WegShareSumError,
    WegValidationError,
    _participates,
    _refused_amount,
    _unit_weight,
    share_sum_is_accepted,
)


def _validate(inp: WirtschaftsplanInput) -> None:
    if inp.period_end < inp.period_start:
        raise WegValidationError(
            f"Das Ende des Abrechnungszeitraums darf nicht vor dem Beginn liegen (Beginn {inp.period_start:%d.%m.%Y}, Ende {inp.period_end:%d.%m.%Y})."
        )
    if not inp.units:
        raise WegValidationError("Das Objekt hat keine Einheiten. Bitte legen Sie zuerst Einheiten an.")
    if inp.reserve_contribution_total < 0:
        raise WegValidationError(
            f"Die Rücklagenzuführung darf nicht negativ sein, angegeben sind "
            f"{_refused_amount(inp.reserve_contribution_total)} €."
        )
    for pc in inp.planned_costs:
        if pc.planned_amount < 0:
            raise WegValidationError(
                f"Die Position „{pc.label}“ hat mit {_refused_amount(pc.planned_amount)} € einen negativen Betrag. "
                f"Bitte geben Sie einen Betrag ab 0,00 € an."
            )
        if pc.distribution_key != "MEA":
            # M4 plan uses MEA (the WEG default). Other keys for the plan are a
            # later extension; escalate rather than silently mis-plan.
            raise WegValidationError(
                f"Die Position „{pc.label}“ hat einen anderen Verteilerschlüssel als MEA, der Wirtschaftsplan "
                f"verteilt aber nur nach MEA."
            )


def compute_wirtschaftsplan(inp: WirtschaftsplanInput) -> PlanResult:
    """Compute the Wirtschaftsplan (m4 section 5, ADR-0007 E4-3b)."""
    _validate(inp)

    units = list(inp.units)
    owner_periods = list(inp.owner_periods)

    # Sum the planned cost volume per sphere + the reserve contribution.
    subtotal_uml = Decimal("0.00")
    subtotal_nicht = Decimal("0.00")
    planned_lines: list[ResultLine] = []

    positions = sorted(inp.planned_costs, key=lambda p: (p.category_code, p.label))
    for pc in positions:
        amt = _money(pc.planned_amount)
        if pc.cost_group == COST_GROUP_NICHT_UMLAGEFAEHIG:
            subtotal_nicht += amt
        else:
            subtotal_uml += amt

    reserve_contribution = _money(inp.reserve_contribution_total)
    # The total advance volume = planned costs (all spheres) + reserve.
    total_volume = _money(subtotal_uml + subtotal_nicht + reserve_contribution)

    # ----- MEA distribution of the total volume over the units -----
    # Participating units = those with a positive MEA (the WEG universe).
    participating = [u for u in units if _participates(u, "MEA")]
    if not participating:
        raise WegValidationError(
            "Keine Einheit hat einen MEA-Anteil größer als 0. Bitte tragen Sie den MEA der Einheiten "
            "auf der Seite des Objekts ein."
        )
    weights = {u.id: _unit_weight(u, "MEA") for u in participating}
    weight_sum = sum(weights.values(), Decimal(0))
    if weight_sum == 0:
        raise DistributionError("Die Summe der MEA-Anteile ist 0, deshalb kann der Wirtschaftsplan nicht verteilt werden.")

    # Build the per-unit -> per-owner cell list (co-owner split at period_start),
    # then ONE distribute_amount pass over all owner cells so Σ == total_volume.
    # Cell weight = unit_MEA * (co_owner_mea_share / Σ co_owner_mea_share), exact (#1254);
    # distribute_amount divides by the sum of the weights itself.
    cell_specs: list[tuple[uuid.UUID, uuid.UUID, Fraction, Decimal, Decimal]] = []
    # (unit_id, owner_id, exact_weight, unit_mea, co_owner_mea_or_full)
    for unit in participating:
        unit_mea = weights[unit.id]
        owners_here = owner_at(owner_periods, unit.id, inp.period_start)
        if not owners_here:
            raise WegValidationError(
                f"Einheit {unit.number} hat zum Planbeginn am {inp.period_start:%d.%m.%Y} keinen Eigentümer. "
                f"Bitte tragen Sie den Eigentümer in der Eigentümer-Historie der Einheit ein."
            )
        if len(owners_here) == 1:
            o = owners_here[0]
            cell_specs.append((unit.id, o.owner_profile_id, Fraction(unit_mea), unit_mea, unit_mea))
        else:
            # Co-ownership at plan start: split the unit share by mea_share.
            co_sum = sum(
                (o.mea_share for o in owners_here if o.mea_share is not None),
                Decimal(0),
            )
            if co_sum <= 0:
                raise WegValidationError(
                    f"Einheit {unit.number} hat zum Planbeginn mehrere Eigentümer, aber die Summe ihrer MEA-Anteile "
                    f"ist nicht größer als 0. Bitte ergänzen oder korrigieren Sie die Anteile in der Eigentümer-Historie "
                    f"der Einheit."
                )
            for o in owners_here:
                if o.mea_share is None or o.mea_share <= 0:
                    raise WegValidationError(
                        f"Bei Einheit {unit.number} fehlt zum Planbeginn für einen Miteigentümer ein MEA-Anteil größer "
                        f"als 0. Bitte ergänzen Sie ihn in der Eigentümer-Historie der Einheit."
                    )
                cell_specs.append(
                    (unit.id, o.owner_profile_id,
                     Fraction(unit_mea) * Fraction(o.mea_share) / Fraction(co_sum),
                     unit_mea, o.mea_share)
                )
            # Every share is positive here. A sum that is neither 1 nor 100 is an incomplete
            # co-owner list; dividing by it would hide that (#678, the settlement's #404 rule).
            if not share_sum_is_accepted(co_sum, len(owners_here)):
                raise WegShareSumError(
                    unit.id, unit.number, inp.period_start, inp.period_start, co_sum
                )

    cell_weights = [c[2] for c in cell_specs]
    annual_shares = distribute_amount(total_volume, cell_weights)

    # The Hausgeld ledger reads the same number from the same function (#602).
    instalments = plan_instalment_count(inp.period_start, inp.period_end)
    owners_out: list[PlanOwnerResult] = []
    for (unit_id, owner_id, _w, unit_mea, co_mea), annual in zip(cell_specs, annual_shares):
        annual = _money(annual)
        # Equal monthly rates via the single central rounding (ADR-0005).
        monthly_rates = tuple(distribute_amount(annual, [Decimal(1)] * instalments))
        owners_out.append(
            PlanOwnerResult(
                owner_profile_id=owner_id,
                unit_id=unit_id,
                annual_advance=annual,
                monthly_rates=monthly_rates,
                monthly_amount=monthly_rates[0],
                distribution_base_share=unit_mea,
                distribution_base_total=weight_sum,
            )
        )

    # Build the planned-cost lines (per category + the reserve contribution),
    # each with its MEA basis -- the property-wide planned amount, not per owner.
    sort_order = 0
    for pc in positions:
        amt = _money(pc.planned_amount)
        planned_lines.append(
            ResultLine(
                line_type="PLANNED_COST",
                label=pc.label,
                amount=amt,
                sort_order=sort_order,
                category_id=pc.category_id,
                category_code=pc.category_code,
                distribution_key=pc.distribution_key,
                total_amount=amt,
                distribution_base_total=weight_sum,
                note=(
                    "nicht umlagefähig"
                    if pc.cost_group == COST_GROUP_NICHT_UMLAGEFAEHIG
                    else ""
                ),
            )
        )
        sort_order += 1
    if reserve_contribution != Decimal("0.00") or True:
        # Always emit the reserve-contribution line (even if 0) so the document
        # explicitly shows the Vermoegensbildung sphere (m4 section 3/5.2).
        planned_lines.append(
            ResultLine(
                line_type="RESERVE_CONTRIBUTION",
                label="Zuführung Erhaltungsrücklage",
                amount=reserve_contribution,
                sort_order=sort_order,
                distribution_key="MEA",
                total_amount=reserve_contribution,
                distribution_base_total=weight_sum,
                note="Vermögensbildung (keine Kostenumlage)",
            )
        )

    # Sort owners deterministically (by owner id, then unit id).
    owners_out.sort(key=lambda o: (str(o.owner_profile_id), str(o.unit_id)))

    return PlanResult(
        planned_lines=tuple(planned_lines),
        subtotal_umlagefaehig=_money(subtotal_uml),
        subtotal_nicht_umlagefaehig=_money(subtotal_nicht),
        reserve_contribution_total=reserve_contribution,
        total_advance_volume=total_volume,
        owners=tuple(owners_out),
    )
