"""Orchestrates one BK_MIETER computation -> EngineResult (pure).

Flow (m3-abrechnungs-engine.md section 3.2 / section 7):
  1. validate inputs fail-loud (section 2.6) -- escalate rather than emit a
     plausible-but-wrong bill.
  2. build each unit's tenant/vacancy time cover over the settlement period.
  3. for every billable position: distribute over all (unit, slice) cells;
     pick the target lease's cell(s) as the tenant's COST line; record vacancy
     cells as owner attribution (so no cent disappears, section 3.3 / I-D).
  4. total_cost = sum of the tenant's rounded position shares (already cent-
     exact per position -> add without re-rounding, section 4.3).
  5. balance = total_cost - operating advances - heating advances.
  6. assemble result lines + full computation trace + canonical snapshot payload.

The output is a pure data structure; the service layer persists it (settlement_
line + snapshot_payload + hash) in one finalize transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

from app.engine.distribution import (
    distribute_position,
    effective_total,
    is_billable_to_tenant,
)
from app.engine.periods import (
    CoverPeriod,
    KIND_TENANT,
    KIND_VACANCY,
    build_unit_cover,
    day_count,
    period_for_date,
    property_period_windows,
    time_factor,
)
from app.engine.heating_settlement import distribute_heating_position
from app.engine.rounding import CENT, day_share_for_period, distribute_amount, round_money as _money
from app.engine.types import (
    ALL_KEYS,
    HEATING_CATEGORY_CODES,
    ComputationStep,
    CostPositionInput,
    EngineResult,
    LeasePeriodInput,
    OwnerPeriodInput,
    PeriodOverlapError,
    ResultLine,
    SettlementInput,
    UnitInput,
    VacancyShare,
)


class EngineValidationError(ValueError):
    """A fail-loud validation error before/while computing (section 2.6).

    Carries a structured message with position/unit context so the caller can
    surface exactly what is wrong instead of producing a partial snapshot.
    """


def _unit_cover(
    unit: UnitInput, start: date, end: date, leases: list[LeasePeriodInput], owner_periods: list[OwnerPeriodInput],
) -> list[CoverPeriod]:
    """The cover of one unit; the refusal of overlapping leases names the unit."""
    try:
        return build_unit_cover(unit.id, start, end, leases, owner_periods)
    except PeriodOverlapError as exc:
        raise PeriodOverlapError(f"Bei Einheit {unit.number}: {exc}") from exc


def commercial_preallocation_amount(pos: CostPositionInput, total: Decimal) -> Decimal | None:
    """Validate explicit manager intent and balance the two group pools in cents."""
    percent, amount, reason = pos.commercial_share_percent, pos.commercial_amount, pos.commercial_reason
    if percent is None and amount is None and reason is None:
        return None
    if (percent is None) == (amount is None):
        raise EngineValidationError('Vorwegabzug Gewerbe: genau einen Prozentsatz oder Festbetrag angeben.')
    if not reason or not reason.strip() or len(reason) > 2000:
        raise EngineValidationError('Vorwegabzug Gewerbe: eine Begründung mit höchstens 2.000 Zeichen ist erforderlich.')
    if pos.heating is not None or pos.tenant_distribution_key not in ALL_KEYS - {'MANUELLER_BETRAG', 'EXTERNE_ABRECHNUNG'}:
        raise EngineValidationError('Vorwegabzug Gewerbe benötigt einen Verteilungsschlüssel; direkte Beträge und interne Heizkosten sind nicht kombinierbar.')
    if not is_billable_to_tenant(pos):
        raise EngineValidationError('Vorwegabzug Gewerbe: die Position ist nicht umlagefähig.')
    value = percent if percent is not None else amount
    if not value.is_finite() or value < 0 or value != value.quantize(CENT):
        raise EngineValidationError('Vorwegabzug Gewerbe: einen endlichen, nichtnegativen Wert mit höchstens zwei Nachkommastellen angeben.')
    if percent is not None:
        if percent > 100:
            raise EngineValidationError('Vorwegabzug Gewerbe: der Prozentsatz muss zwischen 0 und 100 liegen.')
        return distribute_amount(total, [percent, Decimal(100) - percent])[0]
    if amount > total:
        raise EngineValidationError('Vorwegabzug Gewerbe: der Festbetrag überschreitet den umlagefähigen Betrag.')
    return amount


def _validate(inp: SettlementInput) -> None:
    """Pre-computation validation (section 2.6). Escalate, never guess."""
    if inp.period_end < inp.period_start:
        raise EngineValidationError(
            f"Das Ende des Abrechnungszeitraums darf nicht vor dem Beginn liegen (Beginn {inp.period_start:%d.%m.%Y}, Ende {inp.period_end:%d.%m.%Y})."
        )

    leases_by_id = {l.lease_agreement_id: l for l in inp.lease_periods}
    if inp.target_lease_agreement_id not in leases_by_id:
        raise EngineValidationError(
            "Der Mietvertrag dieser Abrechnung gehört nicht zu diesem Objekt. "
            "Bitte legen Sie die Abrechnung mit dem passenden Objekt und Mietvertrag neu an."
        )

    unit_ids = {u.id for u in inp.units}
    target = leases_by_id[inp.target_lease_agreement_id]
    if target.unit_id not in unit_ids:
        raise EngineValidationError(
            "Die Einheit des Mietvertrags gehört nicht zu diesem Objekt. "
            "Bitte legen Sie die Abrechnung mit dem passenden Objekt und Mietvertrag neu an."
        )

    for pos in inp.cost_positions:
        if commercial_preallocation_amount(pos, effective_total(pos)) is not None and not any(u.usage_type == 'GEWERBE' for u in inp.units):
            raise EngineValidationError('Vorwegabzug Gewerbe: das Objekt hat keine Gewerbeeinheit.')
        # Position must overlap the settlement period (else it does not belong
        # here -- section 2.6 #1).
        start, end = ((period_for_date(inp.property.fiscal_year_start_month, inp.period_start)[0],
                       period_for_date(inp.property.fiscal_year_start_month, inp.period_end)[1])
                      if pos.tenant_distribution_key == "VERBRAUCH" or pos.heating is not None
                      else (inp.period_start, inp.period_end))
        if day_count(
            max(pos.service_period_from, start),
            min(pos.service_period_to, end),
        ) == 0:
            raise EngineValidationError(
                f"Der Leistungszeitraum der Kostenposition „{pos.label}“ ({pos.service_period_from:%d.%m.%Y} bis {pos.service_period_to:%d.%m.%Y}) liegt außerhalb des Abrechnungszeitraums ({inp.period_start:%d.%m.%Y} bis {inp.period_end:%d.%m.%Y})."
            )
        if is_billable_to_tenant(pos):
            key = pos.tenant_distribution_key
            if key is None or key not in ALL_KEYS:
                raise EngineValidationError(
                    f"Für die Kostenposition „{pos.label}“ fehlt ein gültiger Verteilerschlüssel für die Mieter. "
                    "Bitte ergänzen Sie ihn an der Kostenposition."
                )


def compute_bk_settlement(inp: SettlementInput) -> EngineResult:
    """Compute the BK_MIETER result for the target lease."""
    _validate(inp)
    windows = property_period_windows(inp.period_start, inp.period_end, inp.property.fiscal_year_start_month)
    if len(windows) > 1 and not inp.allocation_inputs:
        parts = []
        for start, end in windows:
            year_start, year_end = period_for_date(inp.property.fiscal_year_start_month, start)
            positions = []
            for pos in inp.cost_positions:
                a, b = ((year_start, year_end) if pos.tenant_distribution_key == "VERBRAUCH" or pos.heating
                        else (start, end))
                if max(a, pos.service_period_from) > min(b, pos.service_period_to):
                    continue
                if pos.heating:
                    slices = tuple(replace(s, period_from=max(s.period_from, year_start),
                        period_to=min(s.period_to, year_end), consumption=(s.consumption * time_factor(
                            s.period_from, s.period_to, year_start, year_end) if s.consumption is not None else None))
                        for s in pos.heating.slices if max(s.period_from, year_start) <= min(s.period_to, year_end))
                    pos = replace(pos, heating=replace(pos.heating, slices=slices))
                positions.append(pos)
            parts.append(replace(inp, period_start=start, period_end=end,
                cost_positions=tuple(positions), advance_payments_total=Decimal(0), heating_advance_payments_total=Decimal(0),
                combined_advance_payments_total=Decimal(0), unallocated_advance_payments_total=Decimal(0)))
        inp = replace(inp, allocation_inputs=tuple(parts))
    if inp.allocation_inputs:
        # Provider amounts describe this selected statement, so crossing a
        # fiscal boundary must not replay the same external amount twice.
        parts, external_seen = [], set()
        for part in inp.allocation_inputs:
            positions = []
            for pos in part.cost_positions:
                if pos.tenant_distribution_key == "EXTERNE_ABRECHNUNG" and pos.heating is None:
                    if pos.cost_entry_id in external_seen:
                        continue
                    external_seen.add(pos.cost_entry_id)
                positions.append(pos)
            parts.append(replace(part, cost_positions=tuple(positions)))
        inp = replace(inp, allocation_inputs=tuple(parts))
        results = tuple(compute_bk_settlement(part) for part in inp.allocation_inputs)
        cost_lines = [replace(line, sort_order=i) for i, line in enumerate(
            line for result in results for line in result.lines if line.line_type == "COST")]
        return _finish_result(inp, cost_lines,
            [step for result in results for step in result.computation],
            [cell for result in results for cell in result.vacancy_attribution],
            [pool for result in results for pool in result.heating_costs],
            sum((result.total_cost for result in results), Decimal(0)), results)

    leases_by_id = {l.lease_agreement_id: l for l in inp.lease_periods}
    target_lease = leases_by_id[inp.target_lease_agreement_id]

    leases = list(inp.lease_periods)
    owner_periods = list(inp.owner_periods)
    units = list(inp.units)

    # 2. Build every unit's tenant/vacancy cover (the full distribution
    #    universe must be consistent even though we only bill one lease).
    covers_by_unit: dict[uuid.UUID, list[CoverPeriod]] = {}
    for unit in units:
        covers_by_unit[unit.id] = _unit_cover(unit, inp.period_start, inp.period_end, leases, owner_periods)

    cost_lines: list[ResultLine] = []
    computation: list[ComputationStep] = []
    vacancy_attr: list[VacancyShare] = []
    total_cost = Decimal("0.00")
    heating_costs = []

    # Process positions in a deterministic order (by category_code then id) so
    # the snapshot and sort_order are reproducible.
    positions = sorted(
        inp.cost_positions, key=lambda p: (p.category_code, str(p.cost_entry_id))
    )

    sort_order = 0
    for pos in positions:
        if not is_billable_to_tenant(pos):
            # NICHT_UMLAGEFAEHIG never appears in a Mieter-BK (invariant I-F).
            continue

        commercial_total = None
        if pos.heating is not None:
            cells, heating_result = distribute_heating_position(pos, period_start=inp.period_start, period_end=inp.period_end)
            heating_costs.append(heating_result)
        else:
            # Balance the complete source once, independent of the run window.
            # Keep all lease/vacancy boundaries so short runs select the same
            # cent allocation as a full-service-period calculation.
            allocation_period = (period_for_date(inp.property.fiscal_year_start_month, inp.period_start)
                                 if pos.tenant_distribution_key == "VERBRAUCH" else None)
            cover_start, cover_end = pos.service_period_from, pos.service_period_to
            if allocation_period is not None:
                cover_start = max(cover_start, allocation_period[0])
                cover_end = min(cover_end, allocation_period[1])
            source_covers = {u.id: _unit_cover(u, cover_start, cover_end, leases, owner_periods) for u in units}
            pool_total = effective_total(pos)
            commercial_total = commercial_preallocation_amount(pos, pool_total)
            split_pos = pos
            if allocation_period is not None:
                if commercial_total is not None:
                    # Balance source group cents once. Apportion commerce over
                    # the existing property-year cent pools, so every period
                    # retains its original total and neither group overspends
                    # even a tiny pool. Equal fixed/percentage rules agree.
                    source_windows = property_period_windows(pos.service_period_from, pos.service_period_to,
                        inp.property.fiscal_year_start_month)
                    pools = [day_share_for_period(pool_total, pos.service_period_from, pos.service_period_to, a, b)
                        for a, b in source_windows]
                    commercial_pools = distribute_amount(commercial_total, [abs(p) for p in pools]) if pool_total else [Decimal(0)] * len(pools)
                    index = source_windows.index((cover_start, cover_end))
                    pool_total, commercial_total = pools[index], commercial_pools[index]
                else:
                    pool_total = day_share_for_period(pool_total, pos.service_period_from, pos.service_period_to, *allocation_period)
                # The pool is already restricted to this property year, exactly
                # as in distribute_position's consumption path. Do not clip twice.
                split_pos = replace(pos, service_period_from=cover_start, service_period_to=cover_end)
            if commercial_total is None:
                cells = distribute_position(pos, units, source_covers,
                    period_start=inp.period_start, period_end=inp.period_end, allocation_period=allocation_period)
            else:
                cells = []
                for commercial, group_total in ((True, commercial_total), (False, pool_total - commercial_total)):
                    group_units = [u for u in units if (u.usage_type == 'GEWERBE') == commercial]
                    if not group_units:
                        raise EngineValidationError('Vorwegabzug Gewerbe benötigt Gewerbe und weitere teilnehmende Einheiten.')
                    # Keep the existing key eligibility, complete occupant cover,
                    # person-days, vacancy attribution and window selection in
                    # each group. Only the already apportionable pool changes.
                    group_pos = replace(split_pos, gross_amount=group_total, apportionable_tenant_amount=group_total)
                    cells.extend(distribute_position(group_pos, group_units, source_covers,
                        period_start=inp.period_start, period_end=inp.period_end))
        if not cells:
            continue

        eff_total = heating_result.pool.total_amount if pos.heating is not None else effective_total(pos)
        if pos.heating is None and pos.tenant_distribution_key == "VERBRAUCH":
            eff_total = day_share_for_period(eff_total, pos.service_period_from, pos.service_period_to,
                *period_for_date(inp.property.fiscal_year_start_month, inp.period_start))

        # Tenant's own cells (target lease) -> the COST line for this position.
        target_cells = [
            c
            for c in cells
            if c.cover.kind == KIND_TENANT
            and c.cover.lease_agreement_id == inp.target_lease_agreement_id
        ]
        # Vacancy cells -> owner attribution (no cent disappears).
        for c in cells:
            if c.cover.kind == KIND_VACANCY:
                vacancy_attr.append(
                    VacancyShare(
                        cost_entry_id=pos.cost_entry_id,
                        unit_id=c.unit_id,
                        owner_profile_id=c.cover.owner_profile_id,
                        days=c.time_days,
                        amount=c.amount,
                        person_days=int(c.key_base_share) if pos.tenant_distribution_key == 'PERSONENZAHL' else None,
                    )
                )

        if not target_cells:
            # The position does not touch the target tenant (other unit or
            # other tenant period). Not an error -- just no line for this run.
            continue

        amount = sum((c.amount for c in target_cells), Decimal("0.00"))
        amount = _money(amount)
        total_cost += amount

        # The rechenweg uses the representative target cell (single tenant slice
        # is the normal case; if multiple, days are summed, share is the sum).
        rep = target_cells[0]
        tenant_days = sum(c.time_days for c in target_cells)
        persons_split = pos.tenant_distribution_key == "PERSONENZAHL"
        measured_split = persons_split or (pos.tenant_distribution_key == "VERBRAUCH" and any(
            u.id == rep.unit_id and u.consumption_periods for u in units))
        base_share = sum((c.key_base_share for c in target_cells), Decimal(0)) if measured_split else rep.key_base_share
        time_days = None if measured_split else tenant_days
        time_total = None if measured_split else rep.time_total_days
        note = "Verbrauchsaufteilung innerhalb der Einheit: Zwischenablesungen, sonst Tage" if measured_split else _position_note(pos)
        if persons_split:
            own_days = format(int(base_share), ',').replace(',', '.')
            total_days = format(int(rep.key_base_total), ',').replace(',', '.')
            note = f"Personentage für Einheit {next(u.number for u in units if u.id == rep.unit_id)}: {own_days} von {total_days}"
        if commercial_total is not None:
            commercial_unit = next(u for u in units if u.id == rep.unit_id).usage_type == 'GEWERBE'
            group_total = commercial_total if commercial_unit else eff_total - commercial_total
            euros = lambda value: format(value, ',.2f').translate(str.maketrans(',.', '.,'))
            deduction = f'Vorwegabzug Gewerbe {euros(commercial_total)} € – {pos.commercial_reason}'
            group = 'Gewerbe' if commercial_unit else 'übrige Einheiten'
            note = f'{deduction}. Verteilungsbetrag {group}: {euros(group_total)} €.' + (f' {note}' if note else '')

        cost_lines.append(
            ResultLine(
                line_type="COST",
                label=pos.label,
                amount=amount,
                sort_order=sort_order,
                cost_entry_id=pos.cost_entry_id,
                category_id=pos.category_id,
                category_code=pos.category_code,
                distribution_key=pos.tenant_distribution_key,
                total_amount=_money(eff_total),
                distribution_base_total=rep.key_base_total,
                distribution_base_share=base_share,
                time_share_days=time_days,
                time_share_total_days=time_total,
                note=note,
            )
        )
        computation.append(
            ComputationStep(
                cost_entry_id=pos.cost_entry_id,
                category_code=pos.category_code,
                distribution_key=pos.tenant_distribution_key or "",
                total_amount=_money(eff_total),
                key_base_total=rep.key_base_total,
                key_base_share=base_share,
                time_share_days=time_days,
                time_share_total_days=time_total,
                exact_share=sum((c.exact for c in target_cells), Decimal(0)),
                rounded_amount=amount,
                note=note,
            )
        )
        sort_order += 1

    return _finish_result(inp, cost_lines, computation, vacancy_attr, heating_costs, total_cost)


def _finish_result(inp, cost_lines, computation, vacancy_attr, heating_costs, total_cost, period_results=()):
    # 4./5. Soll - Vorauszahlung -> Saldo (section 7), once per statement.
    sort_order = len(cost_lines)
    advance = _money(inp.advance_payments_total)
    heating_advance = _money(inp.heating_advance_payments_total)
    allocated_ids = {line.cost_entry_id for line in cost_lines}
    heating_ids = {pos.cost_entry_id for window in (inp.allocation_inputs or (inp,))
        for pos in window.cost_positions
        if pos.cost_entry_id in allocated_ids
        and (pos.heating is not None or pos.category_code in HEATING_CATEGORY_CODES)}
    heating_cost = (sum((result.heating_cost_total for result in period_results), Decimal('0.00'))
        if period_results else sum((line.amount for line in cost_lines if line.cost_entry_id in heating_ids), Decimal('0.00')))
    balance = _money(total_cost - advance - heating_advance)

    layout = inp.advance_layout
    combined = advance if layout == "COMBINED" else _money(inp.combined_advance_payments_total)
    unallocated = _money(inp.unallocated_advance_payments_total)
    operating_advance = advance - combined - unallocated
    split_advances = not unallocated and (
        layout == "SEPARATE" or (layout is None and (bool(heating_ids) or heating_advance != 0)))
    advance_note = f"Quelle: {inp.advance_payments_source}"
    heating_note = f"Quelle: {inp.heating_advance_payments_source}"

    lines: list[ResultLine] = list(cost_lines)
    if layout == "COMBINED" or combined:
        lines.append(ResultLine(line_type="ADVANCE_PAYMENT", label="Betriebskosten-Vorauszahlungen inkl. Heizkosten",
            amount=combined, sort_order=sort_order, note=advance_note))
        sort_order += 1
    if unallocated:
        lines.append(ResultLine(line_type="ADVANCE_PAYMENT", label="Vorauszahlungen ohne Aufteilung",
            amount=unallocated, sort_order=sort_order, note=advance_note))
        sort_order += 1
    if layout != "COMBINED" and (operating_advance or not unallocated):
        lines.append(ResultLine(line_type="ADVANCE_PAYMENT",
            label="Betriebskosten-Vorauszahlungen" if split_advances or layout == "MIXED" else "Geleistete Vorauszahlungen",
            amount=operating_advance, sort_order=sort_order, note=advance_note))
        sort_order += 1
    if split_advances:
        lines.append(ResultLine(line_type="SUBTOTAL", label="Betriebskosten abzüglich Vorauszahlungen",
            amount=_money(total_cost - heating_cost - advance), sort_order=sort_order, note=advance_note))
        sort_order += 1
    if split_advances or heating_advance or (layout == "MIXED" and not unallocated):
        lines.append(ResultLine(line_type="ADVANCE_PAYMENT", label="Heizkosten-Vorauszahlungen",
            amount=heating_advance, sort_order=sort_order, note=heating_note))
        sort_order += 1
    if split_advances:
        lines.append(ResultLine(line_type="SUBTOTAL", label="Heizkosten abzüglich Vorauszahlungen",
            amount=_money(heating_cost - heating_advance), sort_order=sort_order, note=heating_note))
        sort_order += 1
    lines.append(
        ResultLine(
            line_type="BALANCE",
            label="Nachzahlung" if balance > 0 else "Guthaben",
            amount=balance,
            sort_order=sort_order,
            note=(
                "Nachzahlung (Mieter zahlt)"
                if balance > 0
                else "Guthaben (Mieter erhält zurück)"
                if balance < 0
                else "ausgeglichen"
            ),
        )
    )

    if inp.uncredited_advance_payments_total:
        amount = format(inp.uncredited_advance_payments_total, ",.2f").translate(str.maketrans(",.", ".,"))
        lines.append(ResultLine(line_type="SUBTOTAL", amount=Decimal("0.00"), sort_order=sort_order + 1,
            label=f"Nicht angerechnet: Zahlungen außerhalb des Mietverhältnisses: {amount} €"))

    return EngineResult(
        lines=tuple(lines),
        computation=tuple(computation),
        total_cost=_money(total_cost),
        advance_payments_total=advance,
        heating_advance_payments_total=heating_advance,
        heating_cost_total=_money(heating_cost),
        balance=balance,
        vacancy_attribution=tuple(vacancy_attr),
        heating_costs=tuple(heating_costs),
        period_results=period_results,
        period_inputs=inp.allocation_inputs,
    )


def _position_note(pos: CostPositionInput) -> str:
    """A short, prueffest note for a position's line (section 5/8)."""
    if pos.heating is not None:
        return "HeizkostenV intern: Grund-/Verbrauchsanteil; Grundkosten zeitanteilig (§9b), keine Verbrauchsschätzung"
    if pos.tenant_distribution_key == "EXTERNE_ABRECHNUNG":
        return "extern abgerechnet (Messdienst)"
    if pos.tenant_apportionable == "TEILWEISE_PRUEFEN":
        return "nur Mieteranteil (CO2)"
    if pos.tenant_apportionable == "GEMISCHT_PRUEFEN":
        return "nur umlagefähiger Anteil"
    return ""
