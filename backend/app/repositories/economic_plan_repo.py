"""EconomicPlan / EconomicPlanLine repositories -- tenant-scoped.

m4-weg-abrechnung.md section 10.2. Mirrors settlement_repo: active-query
(superseded_by_id IS NULL), per-property listing, and the read-aggregation that
feeds the plan engine (prior-year Ist per category as a plan proposal).

Returns ORM rows; the service maps them to the engine's frozen dataclasses
(keeps the engine free of ORM, SDD section 16).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Sequence

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import aliased

from app.models.accounting_scope import AccountingScopeBinding

from app.models.cost_category import CostCategory
from app.models.cost_entry import CostEntry
from app.repositories.cost_chain import countable
from app.models.economic_plan import EconomicPlan
from app.models.economic_plan_line import EconomicPlanLine
from app.repositories.base import TenantRepository


class EconomicPlanRepository(TenantRepository[EconomicPlan]):
    model = EconomicPlan

    async def list_active(self) -> Sequence[EconomicPlan]:
        """Plans that have not been superseded by a correction (E-4)."""
        stmt = (
            self._base_query()
            .where(EconomicPlan.superseded_by_id.is_(None))
            .order_by(EconomicPlan.created_at.desc(), EconomicPlan.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_property(self, property_id: uuid.UUID) -> Sequence[EconomicPlan]:
        stmt = (
            self._base_query()
            .where(EconomicPlan.property_id == property_id)
            .order_by(EconomicPlan.created_at.desc(), EconomicPlan.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def scope_ids(self, plan_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not plan_ids:
            return {}
        rows = await self._session.execute(
            select(AccountingScopeBinding.economic_plan_id, AccountingScopeBinding.scope_id).where(
                AccountingScopeBinding.organization_id == self._org_id,
                AccountingScopeBinding.economic_plan_id.in_(plan_ids),
            ).order_by(AccountingScopeBinding.created_at, AccountingScopeBinding.id)
        )
        return {plan_id: str(scope_id) for plan_id, scope_id in rows}

    async def conflicting_plan(self, plan: EconomicPlan, *, same_bounds: bool = False) -> EconomicPlan | None:
        """The finalized plan that stands in the way of this period, the one in force first.
        Different bounds conflict only with an active finalized plan sharing a day.
        For equal bounds an active plan always blocks. While its correction is open
        it also blocks independent drafts, but lets corrections compete so older
        duplicates can be resolved. A finalized successor stands on its own.
        """
        stmt = self._base_query().where(
            EconomicPlan.property_id == plan.property_id,
            EconomicPlan.status == "finalized",
        )
        active = EconomicPlan.superseded_by_id.is_(None)
        if same_bounds:
            related = aliased(EconomicPlan)
            visible = select(related.id).where(related.organization_id == self._org_id)
            correction = visible.where(related.superseded_by_id == plan.id).exists()
            pending = visible.where(
                related.id == EconomicPlan.superseded_by_id, related.status == "draft"
            ).exists()
            stmt = stmt.where(
                EconomicPlan.id != plan.id,
                EconomicPlan.period_start == plan.period_start,
                EconomicPlan.period_end == plan.period_end,
                or_(active, and_(pending, ~correction)),
            )
        else:
            stmt = stmt.where(
                active,
                EconomicPlan.period_start <= plan.period_end,
                EconomicPlan.period_end >= plan.period_start,
                or_(EconomicPlan.period_start != plan.period_start, EconomicPlan.period_end != plan.period_end),
            )
        stmt = stmt.order_by(EconomicPlan.superseded_by_id.is_not(None), EconomicPlan.created_at.desc(), EconomicPlan.id)
        return (await self._session.execute(stmt.limit(1))).scalar_one_or_none()

    async def last_finalized_before(self, property_id: uuid.UUID, day: date) -> EconomicPlan | None:
        stmt = (self._base_query()
            .where(EconomicPlan.property_id == property_id,
                EconomicPlan.status == "finalized",
                EconomicPlan.superseded_by_id.is_(None),
                EconomicPlan.period_end < day)
            .order_by(EconomicPlan.period_end.desc(), EconomicPlan.id)
            .limit(1))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def update(self, entity: EconomicPlan) -> EconomicPlan:
        await self._session.flush()
        return entity

    async def delete(self, entity: EconomicPlan) -> None:
        """Delete a draft plan. Trigger blocks finalized plans."""
        await self._session.delete(entity)
        await self._session.flush()

    async def prior_year_sources(
        self, property_id: uuid.UUID, period_start: date, period_end: date,
    ) -> Sequence[tuple[CostEntry, CostCategory | None]]:
        """Complete current confirmed sources; admission must precede this query.

        Keep missing categories visible for fail-closed validation. Proration and
        reserve separation belong to the service, not an SQL gross sum.
        """
        result = await self._session.execute(
            select(CostEntry, CostCategory)
            .outerjoin(CostCategory, CostCategory.id == CostEntry.cost_category_id)
            .where(CostEntry.organization_id == self._org_id)
            .where(CostEntry.property_id == property_id)
            .where(countable())
            .where(CostEntry.service_period_from <= period_end)
            .where(CostEntry.service_period_to >= period_start)
            .order_by(CostEntry.id)
            .execution_options(populate_existing=True)
        )
        return [(row[0], row[1]) for row in result.all()]


class EconomicPlanLineRepository(TenantRepository[EconomicPlanLine]):
    model = EconomicPlanLine

    async def advance_totals_per_owner(self, economic_plan_id: uuid.UUID) -> dict[uuid.UUID, Decimal]:
        """The owner's Soll sums OWNER_ADVANCE lines over all of their units.

        The undated basis of snapshots frozen before the dated Soll existed (#402).
        """
        totals = {}
        for line in await self.list_for_plan(economic_plan_id):
            if line.line_type == 'OWNER_ADVANCE' and line.owner_profile_id is not None:
                owner = line.owner_profile_id
                totals[owner] = totals.get(owner, Decimal('0.00')) + line.planned_amount
        return totals

    async def list_for_plan(
        self, economic_plan_id: uuid.UUID
    ) -> Sequence[EconomicPlanLine]:
        stmt = (
            self._base_query()
            .where(EconomicPlanLine.economic_plan_id == economic_plan_id)
            .order_by(EconomicPlanLine.sort_order, EconomicPlanLine.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def delete_for_plan(self, economic_plan_id: uuid.UUID) -> None:
        """Delete all lines of a (draft) plan -- used before recompute."""
        lines = await self.list_for_plan(economic_plan_id)
        for line in lines:
            await self._session.delete(line)
        await self._session.flush()
