"""Fristen service -- assembles the M9 Fristenmonitor from DB state.

Boundary discipline (SDD section 16): this service loads ORM rows, maps them to
the pure ``app.engine.fristen`` inputs, and returns the engine's DeadlineItems.
It never re-implements the date rules (those live in the engine) and the engine
never sees the DB.

Fiscal-year bucketing [section 18/fachlich]: candidate settlement years are
derived from the service periods of a property's confirmed cost entries, bucketed
by the property's ``fiscal_year_start_month`` (1 = calendar year). A cost is
assigned to the fiscal year of its ``service_period_to``. The precise legal year
mapping (stray costs across a year boundary etc.) is a fachlich question; the
monitor's value is the deadline arithmetic, which is exact (§556 III) or clearly
marked provisional (WEG).
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import HTTPException
from app.services.financial_scope_service import FinancialScopeService, ScopeRequired
from app.core.temporal import db_exclusive_to_engine_inclusive
from app.engine.periods import period_for_date, period_label
from app.engine.dunning import UnknownDueDate, find_overdue_items
from app.engine.fristen import (
    DeadlineItem,
    FiscalYearObligationInput,
    OverdueItemsInput,
    RetentionAnchorInput,
    WirtschaftsplanObligationInput,
    build_fristenmonitor,
)
from app.engine.mietkonto import PT_SONDERZAHLUNG
from app.repositories.fristen_repo import FristenRepository, MonitorScopeRequired
from app.services.payment_service import PaymentService


def _lease_overlaps(lease, period_start: date, period_end: date) -> bool:
    """True iff a lease [valid_from, inclusive_to] intersects [start, end]."""
    if lease.valid_from > period_end:
        return False
    inc_to = db_exclusive_to_engine_inclusive(lease.valid_to)
    if inc_to is not None and inc_to < period_start:
        return False
    return True


def _run_overlaps(run, period_start: date, period_end: date) -> bool:
    return run.period_start <= period_end and run.period_end >= period_start


def _overdue_in(items, reference_date: date) -> int:
    """How many items a dunning notice would demand as of `reference_date`, by the engine's one rule (`find_overdue_items`).

    A refund without a year is one item per value date, as in the notice. Money booked without a year and without a
    value date has no due date, so no notice can demand it (the notice is refused with `dunning_value_date_missing`); it is
    still money someone owes, and the monitor is a reminder that counts rather than misses, so it counts it too. The answer is
    never a 409 for the whole organization because one booking lacks a date.
    """
    try:
        return len(find_overdue_items(list(items), reference_date, grace_days=0))
    except UnknownDueDate as unknown:
        return len(unknown.overdue) + len(unknown.undated)


class FristenService:
    def __init__(self, session, org_id: uuid.UUID, user_id: uuid.UUID | None = None):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._repo = FristenRepository(session, org_id)
        self._payments = PaymentService(session, org_id, user_id)

    async def requires_accounting_scope(self) -> bool:
        """Check monitor admission only, without loading financial report rows."""
        try:
            sphere = await FinancialScopeService(
                self._session, self._org_id, self._user_id
            ).select_read_scope(None)
        except ScopeRequired:
            return True
        # An inherited database context is never an organization-wide legacy view.
        if sphere is not None:
            return True
        try:
            await self._repo.require_complete_overview()
        except MonitorScopeRequired:
            return True
        return False

    async def build_monitor(self, reference_date: date, accounting_scope_id=None) -> list[DeadlineItem]:
        try:
            sphere = await FinancialScopeService(self._session, self._org_id, self._user_id).select_read_scope(accounting_scope_id)
        except ScopeRequired:
            # The refusal of a special levy is the classified refusal: the monitor words it itself.
            await self._repo.require_complete_overview()
            raise
        if sphere is None:
            await self._repo.require_complete_overview()
        elif sphere.scope_type not in ('MIET', 'WEG'):
            raise HTTPException(422, 'Der Fristenmonitor unterstützt diese Art von Abrechnungskreis nicht. Bitte wählen Sie einen Abrechnungskreis der Mietverwaltung oder der WEG.')
        elif reference_date < sphere.valid_from:
            raise HTTPException(422, 'Der Stichtag liegt vor dem Beginn des Abrechnungskreises. Bitte wählen Sie einen späteren Stichtag oder einen anderen Abrechnungskreis.')
        properties = await self._repo.list_properties(sphere.property_id if sphere else None)
        fiscal_obligations: list[FiscalYearObligationInput] = []
        wp_obligations: list[WirtschaftsplanObligationInput] = []

        for prop in properties:
            await self._collect_property(prop, fiscal_obligations, wp_obligations, reference_date, sphere)

        overdue = None
        if sphere is None or sphere.scope_type == 'MIET':
            overdue = OverdueItemsInput(overdue_item_count=await self._overdue_count(reference_date, sphere))
        if sphere is None or sphere.scope_type == 'WEG':
            owner_count = await self._owner_overdue_count(reference_date, sphere)
            overdue = OverdueItemsInput(overdue_item_count=(overdue.overdue_item_count if overdue else 0) + owner_count)
        # Upload-first sources have no complete accounting-scope classification
        # yet. Do not turn their RLS invisibility into a zero/partial retention count.
        earliest, doc_count = await self._repo.retention_anchor() if sphere is None else (None, 0)
        retention_anchors = [
            RetentionAnchorInput(
                label="Belege (Rechnungsdokumente)" if sphere is None else f"Belege im Abrechnungskreis {sphere.label}",
                earliest_retention_until=earliest,
                document_count=doc_count,
                coverage_complete=sphere is None,
            )
        ]

        return build_fristenmonitor(
            fiscal_obligations=fiscal_obligations,
            wirtschaftsplan_obligations=wp_obligations,
            overdue=overdue,
            retention_anchors=retention_anchors,
            reference_date=reference_date,
        )

    # ------------------------------------------------------------------
    async def _collect_property(
        self,
        prop,
        fiscal_obligations: list,
        wp_obligations: list,
        reference_date: date,
        sphere=None,
    ) -> None:
        management_type = sphere.scope_type if sphere else prop.management_type
        periods = await self._repo.confirmed_cost_periods(prop.id)
        fy_map: dict[str, tuple[date, date]] = {}
        for _from, _to in periods:
            ps, pe = period_for_date(prop.fiscal_year_start_month, _to)
            label = period_label(ps, pe)
            if sphere and (ps < sphere.valid_from or sphere.valid_to is not None and pe > sphere.valid_to):
                raise HTTPException(409, 'Der Abrechnungskreis deckt ein Abrechnungsjahr des Objekts nur teilweise ab. Die Fristenübersicht ist dafür nicht verfügbar.')
            fy_map[label] = (ps, pe)

        if fy_map:
            leases = await self._repo.leases_for_property(prop.id)
            bk_runs = await self._repo.finalized_runs(prop.id, "BK_MIETER")
            weg_runs = await self._repo.finalized_runs(prop.id, "WEG_JAHRESABRECHNUNG")
            vb_runs = await self._repo.finalized_runs(prop.id, "VERMOEGENSBERICHT")

            for label, (ps, pe) in fy_map.items():
                overlapping = [l for l in leases if _lease_overlaps(l, ps, pe)]
                has_tenant_lease = len(overlapping) > 0
                # BK done only if EVERY overlapping lease has a finalized BK run
                # overlapping the year (conservative -> reminds rather than misses).
                covered = {
                    r.lease_agreement_id
                    for r in bk_runs
                    if r.lease_agreement_id and _run_overlaps(r, ps, pe)
                    and (sphere is None or r.period_start <= ps and r.period_end >= pe)
                }
                has_finalized_bk = has_tenant_lease and all(
                    l.id in covered for l in overlapping
                )
                fiscal_obligations.append(
                    FiscalYearObligationInput(
                        property_id=prop.id,
                        property_name=prop.name,
                        management_type=management_type,
                        fiscal_year_label=label,
                        period_start=ps,
                        period_end=pe,
                        has_confirmed_costs=True,
                        has_tenant_lease=has_tenant_lease,
                        has_finalized_bk=has_finalized_bk,
                        has_finalized_weg_abrechnung=any(
                            (_run_overlaps(r, ps, pe) if sphere is None else r.period_start <= ps and r.period_end >= pe) for r in weg_runs
                        ),
                        has_finalized_vermoegensbericht=any(
                            (_run_overlaps(r, ps, pe) if sphere is None else r.period_start <= ps and r.period_end >= pe) for r in vb_runs
                        ),
                    )
                )

        if management_type in ("WEG", "MISCH"):
            plan_year = reference_date.year + 1
            if sphere is not None:
                start, end = date(plan_year, 1, 1), date(plan_year, 12, 31)
                if sphere.valid_to is not None and start > sphere.valid_to:
                    return
                if start < sphere.valid_from or sphere.valid_to is not None and end > sphere.valid_to:
                    raise HTTPException(409, 'Der Abrechnungskreis deckt das Wirtschaftsjahr nach dem Jahr des Stichtags nur teilweise ab. Die Fristenübersicht ist dafür nicht verfügbar.')
            finalized_years = await self._repo.finalized_plan_years(prop.id)
            wp_obligations.append(
                WirtschaftsplanObligationInput(
                    property_id=prop.id,
                    property_name=prop.name,
                    plan_year=plan_year,
                    has_finalized_plan=(plan_year in finalized_years),
                )
            )

    # ------------------------------------------------------------------
    # Org-wide overdue open-item count (one overdue row from one item on; reuses the M6 engine).
    # Tenant and owner paths both reuse the ledger's dates and dunning filter.
    # ------------------------------------------------------------------
    async def _overdue_count(self, reference_date: date, sphere=None) -> int:
        leases = await self._repo.all_leases()
        total = 0
        for lease in leases:
            try:
                inc_to = db_exclusive_to_engine_inclusive(lease.valid_to)
                period_start = max(lease.valid_from, sphere.valid_from) if sphere else lease.valid_from
                period_end = min(reference_date, sphere.valid_to) if sphere and sphere.valid_to else reference_date
                # A lease ending within this scope can have a final claim due after it ends.
                if period_start > period_end or (inc_to is not None and inc_to < period_start):
                    continue
                result = await self._payments.tenant_statement_in_current_scope(
                    lease, period_start, period_end, as_of=reference_date, for_dunning=True)
                total += _overdue_in(result.open_items, reference_date)
            except HTTPException:
                # Missing access is unknown, never a zero overdue count.
                raise
            except Exception as error:
                # A malformed input cannot be silently omitted from a total.
                raise HTTPException(409, 'Die Fristenübersicht kann nicht berechnet werden, weil mindestens ein Mietvertrag nicht ausgewertet werden konnte. Bitte prüfen Sie die Mietverträge und Zahlungen. Besteht das Problem weiter, informieren Sie den Betreiber der Installation.') from error
        return total

    async def _owner_overdue_count(self, reference_date: date, sphere=None) -> int:
        from app.services.payment_service import PaymentService

        total = 0
        payments = PaymentService(self._session, self._org_id, self._user_id)
        plans = await self._repo.finalized_plans(reference_date, sphere.property_id if sphere else None)
        period_ends = {}
        for plan in sorted(plans, key=lambda p: (str(p.property_id), p.period_start, p.period_end)):
            previous_end = period_ends.get(plan.property_id)
            # Payments and Hausgeld charges are matched by month, even for partial plans.
            if previous_end is not None and plan.period_start.replace(day=1) <= previous_end:
                raise HTTPException(409, {'code': 'hausgeld_plan_ambiguous',
                    'message': 'Mehrere finalisierte Wirtschaftspläne gelten im selben Abrechnungsmonat. Bitte klären Sie den gültigen Plan über eine Korrektur.'})
            period_ends[plan.property_id] = plan.period_end

        # Frozen levies can exist only in a WEG scope. Evaluate all levy dates
        # together per unit so a monthly payment is applied oldest due first.
        # A unit is one account whoever owes it (#1125): a co-owned unit's overdue
        # month counts once, not once per co-owner.
        levy_positions = {}
        if sphere is not None:
            end = min(reference_date, sphere.valid_to) if sphere.valid_to else reference_date
            levy_starts = await self._repo.levy_unit_starts(
                sphere.id, sphere.property_id, sphere.valid_from, end)
            for unit in levy_starts:
                # A refund may precede the first levy due date. Read all claims within the scope.
                result = await payments.unit_account(unit, None, sphere.valid_from, end, sphere.id,
                                                     as_of=reference_date, for_dunning=True)
                items = [item for item in result.open_items
                         if item.payment_type == PT_SONDERZAHLUNG and item.due_date is not None]
                levy_positions[unit] = {(item.period_year, item.period_month, item.due_date) for item in items}
                total += _overdue_in(items, reference_date)

        # Each plan selects claims after the unit account settles yearless money within each debtor group (#1439).
        for plan in plans:
            for unit in await payments.plan_unit_ids(plan):
                result = await payments.unit_account(unit, plan.id,
                    plan.period_start, min(reference_date, plan.period_end),
                    sphere.id if sphere else None, as_of=reference_date, for_dunning=True)
                # A plan statement can also include levies or their payments.
                # Those buckets already use the complete levy allocation above.
                counted_levies = levy_positions.get(unit, ())
                items = []
                for entry in result.items:
                    item = entry.item
                    if item.payment_type == PT_SONDERZAHLUNG and (item.period_year, item.period_month, item.due_date) in counted_levies:
                        continue
                    items.append(item)
                total += _overdue_in(items, reference_date)
        return total
