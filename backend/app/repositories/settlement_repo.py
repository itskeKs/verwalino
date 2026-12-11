"""SettlementRun / SettlementLine repositories -- tenant-scoped.

Also provides the read-aggregation that feeds the engine: the active+confirmed
cost_entry chain overlapping the settlement period, plus the units / leases /
ownership of a property (m3-abrechnungs-engine.md section 10.2).

The repo returns ORM rows; the service maps them to the engine's frozen
dataclasses (keeps the engine free of ORM, SDD section 16).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Sequence

from sqlalchemy import and_, case, exists, func, or_, select, text
from sqlalchemy.orm import aliased

from app.models.accounting_scope import AccountingScopeBinding
from app.models.cost_category import CostCategory
from app.models.cost_entry import CostEntry
from app.repositories.cost_chain import countable
from app.models.lease_agreement import LeaseAgreement
from app.models.owner_profile import OwnerProfile
from app.models.ownership_history import OwnershipHistory
from app.models.person import Person
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.models.unit import Unit
from app.repositories.base import TenantRepository
from app.repositories.weg_statement_chain import WEG_RUN, chain_root_sql, counting_sql, scope_sql, standing_sql


@dataclass(frozen=True)
class FrozenAdvanceBucket:
    """One assigned year and month a finalized statement credited."""

    year: int
    month: int | None
    amount: Decimal
    combined_amount: Decimal
    unallocated_amount: Decimal


@dataclass(frozen=True)
class FrozenAdvanceWindow:
    """The advance a finalized statement of a lease credited: its period and the credit it froze.

    `credits` is None for a snapshot that froze no breakdown (before the statements recorded one); `lease_end` and
    `total` then hold the last day of the lease and the total it froze. They are None for a snapshot with a breakdown.
    """

    start: date
    end: date
    credits: tuple[FrozenAdvanceBucket, ...] | None
    lease_end: date | None
    total: Decimal | None


@dataclass(frozen=True)
class StandingDirectAmounts:
    """Saved direct inputs and frozen result lines for one version of a tenant statement."""

    statement_id: uuid.UUID
    unit_id: uuid.UUID | None
    lease_agreement_id: uuid.UUID | None
    finalized: bool
    period_start: date
    period_end: date
    manual_amounts: list[dict]
    external_amounts: list[dict]
    result_lines: list[dict] | None
    cost_positions: list[dict] | None
    reset_computation: list[dict] | None


class SettlementRunRepository(TenantRepository[SettlementRun]):
    model = SettlementRun

    async def weg_delete_reason(self, run_id: uuid.UUID) -> str | None:
        """Authoritative dependency check, including evidence hidden by RLS."""
        return await self._session.scalar(select(func.weg_draft_delete_reason(self._org_id, run_id)))

    async def corrected_run(self, run_id: uuid.UUID) -> SettlementRun | None:
        """The finalized statement that this draft corrects: the run that names it as its successor."""
        return await self._session.scalar(select(SettlementRun).where(
            SettlementRun.organization_id == self._org_id, SettlementRun.superseded_by_id == run_id).limit(1))

    async def tenant_delete_reason(self, run_id: uuid.UUID) -> str | None:
        """Why a tenant statement draft cannot be deleted: the authoritative check, including rows hidden by RLS."""
        return await self._session.scalar(select(func.tenant_draft_delete_reason(self._org_id, run_id)))

    async def list_active(self) -> Sequence[SettlementRun]:
        """Runs that have not been superseded by a correction (E-4)."""
        stmt = (
            self._base_query()
            .where(SettlementRun.superseded_by_id.is_(None))
            .order_by(SettlementRun.created_at.desc(), SettlementRun.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_property(self, property_id: uuid.UUID) -> Sequence[SettlementRun]:
        stmt = (
            self._base_query()
            .where(SettlementRun.property_id == property_id)
            .order_by(SettlementRun.created_at.desc(), SettlementRun.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def update(self, entity: SettlementRun) -> SettlementRun:
        await self._session.flush()
        return entity

    async def frozen_advance_windows(
        self, lease_id: uuid.UUID, advance_type: str, period_start: date, period_end: date,
    ) -> list[FrozenAdvanceWindow]:
        """What the finalized statements of the lease credited of one advance type, in every accounting scope (#805).

        The active finalized tenant statements whose period shares a calendar year with `period_start`..`period_end`,
        the ones of the selected scope and of the others alike, from `lease_frozen_advance_credits` (0216): row
        security shows a session its own scope's runs only, and a credit has to be reconciled with what every
        statement of the lease froze. Only the frozen credits come back (period, credit per year and month, and for
        a snapshot without a breakdown its lease end and total), never a run, its scope or anything else of it. One
        query. A statement of the same bounds counts like any other: whatever it froze is credited already.
        """
        rows = await self._session.execute(text(
            'SELECT window_start, window_end, credits, legacy_lease_end, legacy_total '
            'FROM lease_frozen_advance_credits(:org, CAST(:leases AS uuid[]), :advance_type, :start, :end)'),
            {'org': self._org_id, 'leases': [lease_id], 'advance_type': advance_type,
             'start': period_start, 'end': period_end})
        return [FrozenAdvanceWindow(
            start=row.window_start, end=row.window_end,
            credits=None if row.credits is None else tuple(
                FrozenAdvanceBucket(year=bucket['year'], month=bucket['month'], amount=Decimal(bucket['amount']),
                                    combined_amount=Decimal(bucket['combined_amount']),
                                    unallocated_amount=Decimal(bucket['unallocated_amount']))
                for bucket in row.credits),
            lease_end=row.legacy_lease_end, total=row.legacy_total) for row in rows]

    async def finalized_persons_key_runs(self, property_id: uuid.UUID) -> Sequence[SettlementRun]:
        """Frozen BK runs of the property whose snapshot holds a PERSONENZAHL position.

        Their positions lock the household history the person-day shares were
        computed from; a correction run supersedes and releases the lock. A
        statement spanning two property years keeps the first year's positions
        at the top level and every year's under inputs.property_periods.
        """
        persons_key = [{'tenant_distribution_key': 'PERSONENZAHL'}]
        stmt = (self._base_query().where(
            SettlementRun.property_id == property_id,
            SettlementRun.run_type == "BK_MIETER", SettlementRun.status == "finalized",
            SettlementRun.superseded_by_id.is_(None),
            or_(
                SettlementRun.snapshot_payload['inputs']['cost_positions'].contains(persons_key),
                SettlementRun.snapshot_payload['inputs']['property_periods'].contains(
                    [{'inputs': {'cost_positions': persons_key}}]),
            ),
        ).order_by(SettlementRun.period_start, SettlementRun.id))
        return (await self._session.execute(stmt)).scalars().all()

    async def delete(self, entity: SettlementRun) -> None:
        """Delete a draft run. Trigger blocks finalized runs."""
        await self._session.delete(entity)
        await self._session.flush()

    # ------------------------------------------------------------------
    # Engine input aggregation (read-only)
    # ------------------------------------------------------------------
    async def active_cost_entries_for_period(
        self,
        property_id: uuid.UUID,
        period_start: date,
        period_end: date,
    ) -> Sequence[tuple[CostEntry, CostCategory | None]]:
        """Countable cost entries of a property overlapping the period.

        Countable = the last confirmed item of a correction chain (m2 section 3.4,
        `repositories/cost_chain.py`). Overlap = service_period intersects the settlement
        period. Joined to cost_category (for the prueffest code/label).
        """
        stmt = (
            select(CostEntry, CostCategory)
            .outerjoin(
                CostCategory,
                and_(
                    CostCategory.id == CostEntry.cost_category_id,
                ),
            )
            .where(CostEntry.organization_id == self._org_id)
            .where(CostEntry.property_id == property_id)
            .where(countable())
            # overlap: service_period_from <= period_end AND service_period_to >= period_start
            .where(CostEntry.service_period_from <= period_end)
            .where(CostEntry.service_period_to >= period_start)
            .order_by(CostEntry.service_period_from, CostEntry.id)
        )
        result = await self._session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]

    async def weg_cost_entries(
        self,
        property_id: uuid.UUID,
        period_start: date,
        period_end: date,
        evidenced_ids: Sequence[uuid.UUID],
    ) -> Sequence[tuple[CostEntry, CostCategory | None]]:
        """Countable costs of a property that a WEG statement of the period may charge (#903).

        A WEG cost belongs to the year it was paid, so the candidates are not those whose service
        period overlaps the year (`active_cost_entries_for_period` stays the tenant side's read): every
        active cost invoiced up to the end of the period (it may have been paid in it, or be a payment
        that is still unknown), every cost whose service period overlaps the period (heating and hot
        water follow it, and an invoice may come after the year) and every cost with a bank line in the
        period (`evidenced_ids`, paid before its invoice date). The service decides per cost.
        """
        stmt = (
            select(CostEntry, CostCategory)
            .outerjoin(CostCategory, CostCategory.id == CostEntry.cost_category_id)
            .where(CostEntry.organization_id == self._org_id)
            .where(CostEntry.property_id == property_id)
            .where(countable())
            .where(or_(
                CostEntry.invoice_date <= period_end,
                and_(CostEntry.service_period_from <= period_end, CostEntry.service_period_to >= period_start),
                CostEntry.id.in_(list(evidenced_ids)),
            ))
            .order_by(CostEntry.service_period_from, CostEntry.id)
        )
        result = await self._session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]

    async def standing_direct_amounts(
        self, property_id: uuid.UUID, run_id: uuid.UUID, span_start: date, span_end: date,
    ) -> list[StandingDirectAmounts]:
        """Saved amounts of visible tenant statements, grouped by the current end of each correction chain.

        A finalized original and its pending correction share a statement ID. Only a finalized successor removes
        the original. The run being calculated is omitted so its saved amounts cannot be counted twice.
        """
        replacement = aliased(SettlementRun)
        replaced = exists().where(
            replacement.organization_id == SettlementRun.organization_id,
            replacement.id == SettlementRun.superseded_by_id,
            replacement.status == "finalized")
        snapshot = SettlementRun.snapshot_payload
        has_extras = snapshot.has_key("extra_inputs")
        extras = snapshot["extra_inputs"]
        result = snapshot["result"]
        inputs = snapshot["inputs"]
        period_positions = func.jsonb_path_query_array(
            inputs, text("'$.property_periods[*].inputs.cost_positions[*]'::jsonpath"))
        cost_positions = inputs["cost_positions"].op("||")(period_positions)
        reset_computation = case((result.has_key("lines"), None), else_=snapshot["computation"])
        stmt = (
            select(func.coalesce(SettlementRun.superseded_by_id, SettlementRun.id),
                   SettlementRun.unit_id, SettlementRun.lease_agreement_id, SettlementRun.status == "finalized",
                   SettlementRun.period_start, SettlementRun.period_end, extras["manual_amounts"],
                   extras["external_amounts"], result["lines"], cost_positions, reset_computation)
            .where(SettlementRun.organization_id == self._org_id, SettlementRun.property_id == property_id,
                   SettlementRun.run_type == "BK_MIETER", SettlementRun.id != run_id,
                   SettlementRun.period_start <= span_end, SettlementRun.period_end >= span_start,
                   or_(has_extras, result.has_key("lines")),
                   or_(SettlementRun.status == "draft", and_(SettlementRun.status == "finalized", ~replaced)))
            .order_by(SettlementRun.period_start, SettlementRun.id)
        )
        return [
            StandingDirectAmounts(chain_id, unit_id, lease_id, finalized, start, end,
                                  manual or [], external or [], lines, positions, computation)
            for chain_id, unit_id, lease_id, finalized, start, end, manual, external, lines, positions, computation in
            (await self._session.execute(stmt)).all()
        ]

    async def units_for_property(self, property_id: uuid.UUID) -> Sequence[Unit]:
        stmt = (
            self._base_query_for(Unit)
            .where(Unit.property_id == property_id)
            .order_by(Unit.number, Unit.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def leases_for_property(self, property_id: uuid.UUID) -> Sequence[LeaseAgreement]:
        stmt = (
            select(LeaseAgreement)
            .join(Unit, Unit.id == LeaseAgreement.unit_id)
            .where(LeaseAgreement.organization_id == self._org_id)
            .where(Unit.property_id == property_id)
            .order_by(LeaseAgreement.valid_from, LeaseAgreement.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def leases_for_period(
        self, property_id: uuid.UUID, period_start: date, period_end: date,
    ) -> Sequence[LeaseAgreement]:
        """DB [valid_from, valid_to) overlaps an inclusive settlement period."""
        stmt = (
            select(LeaseAgreement)
            .join(Unit, Unit.id == LeaseAgreement.unit_id)
            .where(LeaseAgreement.organization_id == self._org_id)
            .where(Unit.organization_id == self._org_id, Unit.property_id == property_id)
            .where(LeaseAgreement.valid_from <= period_end)
            .where(or_(LeaseAgreement.valid_to.is_(None), LeaseAgreement.valid_to > period_start))
            .where(func.unit_in_financial_context(self._org_id, Unit.id))
            .order_by(LeaseAgreement.valid_from, LeaseAgreement.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def active_bk_for_period(
        self, property_id: uuid.UUID, period_start: date, period_end: date,
        scope_id: uuid.UUID | None,
    ) -> Sequence[SettlementRun]:
        """Active intersecting runs; the caller matches each lease's clipped dates."""
        binding = select(AccountingScopeBinding.id).where(
            AccountingScopeBinding.organization_id == self._org_id,
            AccountingScopeBinding.settlement_run_id == SettlementRun.id,
        )
        context = (~binding.exists() if scope_id is None else
            binding.where(AccountingScopeBinding.scope_id == scope_id).exists())
        stmt = (
            self._base_query()
            .where(SettlementRun.property_id == property_id, SettlementRun.run_type == "BK_MIETER")
            .where(SettlementRun.period_start <= period_end, SettlementRun.period_end >= period_start)
            .where(SettlementRun.superseded_by_id.is_(None), context)
            .order_by(SettlementRun.created_at, SettlementRun.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def has_conflicting_period(self, run: SettlementRun, scope_id: uuid.UUID | None = None) -> bool:
        """A visible finalized period overlaps this run with different bounds.

        A WEG statement is compared with the standing statements of its whole reserve instead
        (`_has_conflicting_weg_period`); `scope_id` is the accounting scope of that run.
        """
        if run.run_type == WEG_RUN:
            return await self._has_conflicting_weg_period(run, scope_id)
        stmt = (self._base_query()
            .where(SettlementRun.property_id == run.property_id,
                SettlementRun.lease_agreement_id == run.lease_agreement_id,
                SettlementRun.run_type == run.run_type,
                SettlementRun.status == "finalized",
                SettlementRun.superseded_by_id.is_(None),
                SettlementRun.period_start <= run.period_end,
                SettlementRun.period_end >= run.period_start,
                or_(SettlementRun.period_start != run.period_start,
                    SettlementRun.period_end != run.period_end)))
        return (await self._session.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def _has_conflicting_weg_period(self, run: SettlementRun, scope_id: uuid.UUID | None) -> bool:
        """Another chain of the run's reserve has a standing WEG statement that overlaps its period (#1067).

        The reserve is the run's accounting scope and the other whole-property WEG scopes of its mandate
        (`reserve_ledger_scope_matches`); a standing statement is the one `weg_statement_chain.standing_sql` names, so a
        statement whose correction is only a draft still stands, and identical bounds conflict too. Two kinds of statement
        do not conflict: the run's own chain (a correction never meets the statement it corrects, however deep its chain
        is) and, in older data that holds two chains of one period in one scope, a statement of the run's own scope and
        bounds that is not the counting chain (`counting_sql`): the chain that counts is not refused by the one that
        does not, while the one that does not count is refused by the one that does. The selected scope hides the other
        scopes of the reserve, so they are read with it cleared and it is restored, as the reserve ledger does.
        `run` may not be stored yet (creation): it then has no chain of its own.
        """
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        found = await self._session.scalar(text(f"""SELECT 1 FROM settlement_run o
            WHERE o.organization_id = :org AND o.property_id = :property AND o.run_type = 'WEG_JAHRESABRECHNUNG'
              AND {standing_sql('o')} AND o.period_start <= :end AND o.period_end >= :start
              AND reserve_ledger_scope_matches(:org, {scope_sql('o')}, CAST(:scope AS uuid),
                  o.management_mandate_id, CAST(:mandate AS uuid))
              AND {chain_root_sql('o.id', 'o.organization_id')} IS DISTINCT FROM {chain_root_sql('CAST(:own AS uuid)', ':org')}
              AND NOT ({scope_sql('o')} IS NOT DISTINCT FROM CAST(:scope AS uuid)
                  AND o.period_start = :start AND o.period_end = :end AND NOT {counting_sql('o')})
            LIMIT 1"""),
            {'org': self._org_id, 'property': run.property_id, 'start': run.period_start, 'end': run.period_end,
             'scope': scope_id, 'mandate': run.management_mandate_id, 'own': run.id})
        await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})
        return found is not None

    async def ownership_for_property(
        self, property_id: uuid.UUID
    ) -> Sequence[OwnershipHistory]:
        stmt = (
            select(OwnershipHistory)
            .join(Unit, Unit.id == OwnershipHistory.unit_id)
            .where(OwnershipHistory.organization_id == self._org_id)
            .where(OwnershipHistory.corrected_at.is_(None))
            .where(Unit.property_id == property_id)
            .order_by(OwnershipHistory.valid_from, OwnershipHistory.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def owner_profiles_for_property(
        self, property_id: uuid.UUID
    ) -> Sequence[tuple[OwnerProfile, Person | None]]:
        """Distinct owner_profiles owning a unit of a property + their person.

        M4 (m4 section 10.2): for resolving per-owner display names in the WEG
        PDF (names, not UUIDs). Joins ownership_history (any record) -> the owner
        profile -> the person. DISTINCT on owner profile id.
        """
        stmt = (
            select(OwnerProfile, Person)
            .join(OwnershipHistory, OwnershipHistory.owner_profile_id == OwnerProfile.id)
            .join(Unit, Unit.id == OwnershipHistory.unit_id)
            .outerjoin(Person, Person.id == OwnerProfile.person_id)
            .where(OwnerProfile.organization_id == self._org_id)
            .where(Unit.property_id == property_id)
            .distinct(OwnerProfile.id)
        )
        result = await self._session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]

    def _base_query_for(self, model):
        return select(model).where(model.organization_id == self._org_id)


class SettlementLineRepository(TenantRepository[SettlementLine]):
    model = SettlementLine

    async def list_for_run(
        self, settlement_run_id: uuid.UUID
    ) -> Sequence[SettlementLine]:
        stmt = (
            self._base_query()
            .where(SettlementLine.settlement_run_id == settlement_run_id)
            .order_by(SettlementLine.sort_order, SettlementLine.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def delete_for_run(self, settlement_run_id: uuid.UUID) -> None:
        """Delete all lines of a (draft) run -- used before recompute."""
        lines = await self.list_for_run(settlement_run_id)
        for line in lines:
            await self._session.delete(line)
        await self._session.flush()
