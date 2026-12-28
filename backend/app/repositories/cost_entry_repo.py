"""CostEntry repository -- tenant-scoped.

Extends TenantRepository with active-chain query and status-filtered queries.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Sequence

from sqlalchemy import func

from app.models.cost_category import CostCategory
from app.models.cost_entry import CostEntry
from app.repositories.base import TenantRepository
from app.repositories.cost_chain import countable, counted_statement, members_statement, predecessor_for_update
from app.repositories.pagination import german_order


@dataclass(frozen=True)
class CostChainMember:
    id: uuid.UUID
    tenant_distribution_key: str | None
    service_period_from: date
    service_period_to: date


class CostEntryRepository(TenantRepository[CostEntry]):
    model = CostEntry

    async def bank_open_amounts(self, ids):
        if not ids:
            return {}
        statement = self._base_query().where(CostEntry.id.in_(ids)).with_only_columns(
            CostEntry.id, func.bank_cost_open_amount(self._org_id, CostEntry.id))
        return dict((await self._session.execute(statement)).all())

    async def readable_ids(self, entry_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        """Batch current source visibility through the ordinary cost-entry RLS."""
        if not entry_ids:
            return set()
        stmt = self._base_query().where(CostEntry.id.in_(entry_ids)).with_only_columns(CostEntry.id)
        return set((await self._session.execute(stmt)).scalars())

    async def predecessor_for_update(self, entry_id: uuid.UUID) -> CostEntry | None:
        """The item that points at `entry_id` (the one it corrects), locked; None for the first item of a chain."""
        return await predecessor_for_update(self._session, self._org_id, entry_id)

    async def counted_entry_ids(self, entry_ids) -> dict[uuid.UUID, uuid.UUID | None]:
        """For each visible item the countable item of its correction chain (``cost_chain``); None: nothing counts."""
        if not entry_ids:
            return {}
        rows = await self._session.execute(counted_statement(), {"org": self._org_id, "ids": list(entry_ids)})
        return {row.id: row.counted_id for row in rows}

    async def cost_entries_with_categories(
        self, property_id: uuid.UUID, entry_ids: set[uuid.UUID],
    ) -> list[tuple[CostEntry, CostCategory | None]]:
        """Visible versions of the property's costs, including versions outside the statement's period."""
        if not entry_ids:
            return []
        stmt = (self._base_query().outerjoin(CostCategory, CostCategory.id == CostEntry.cost_category_id)
                .add_columns(CostCategory).where(CostEntry.property_id == property_id, CostEntry.id.in_(entry_ids))
                .order_by(CostEntry.id))
        return [(entry, category) for entry, category in (await self._session.execute(stmt)).all()]

    async def confirmed_chain_members(self, entry_ids) -> dict[uuid.UUID, list[CostChainMember]]:
        """The confirmed versions of each visible cost, with their own distribution key and service period."""
        rows = await self._session.execute(members_statement(), {"org": self._org_id, "ids": list(entry_ids)})
        members: dict[uuid.UUID, list[CostChainMember]] = {}
        for row in rows:
            members.setdefault(row.id, []).append(CostChainMember(
                row.member_id, row.tenant_distribution_key, row.service_period_from, row.service_period_to))
        return members

    async def list_by_filters(self, *, status: str | None = None,
                              property_id: uuid.UUID | None = None) -> Sequence[CostEntry]:
        stmt = self._base_query()
        if status is not None:
            stmt = stmt.where(CostEntry.status == status)
        if property_id is not None:
            stmt = stmt.where(CostEntry.property_id == property_id)
        if status is None and property_id is not None:
            stmt = stmt.order_by(CostEntry.invoice_date.desc(), CostEntry.id)
        else:
            stmt = stmt.order_by(CostEntry.created_at.desc(), CostEntry.id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_active(self) -> Sequence[CostEntry]:
        """List the countable entries: the last confirmed item of each correction chain (``cost_chain``)."""
        stmt = (
            self._base_query()
            .where(countable())
            .order_by(CostEntry.invoice_date.desc(), CostEntry.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_status(self, status: str) -> Sequence[CostEntry]:
        stmt = (
            self._base_query()
            .where(CostEntry.status == status)
            .order_by(CostEntry.created_at.desc(), CostEntry.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_property(self, property_id: uuid.UUID) -> Sequence[CostEntry]:
        stmt = (
            self._base_query()
            .where(CostEntry.property_id == property_id)
            .order_by(CostEntry.invoice_date.desc(), CostEntry.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def property_year_totals(self, property_id: uuid.UUID, start: date, end: date):
        """Each countable invoice (the last confirmed item of its correction chain) contributes its gross amount exactly once."""
        stmt = (self._base_query()
            .join(CostCategory, (CostCategory.id == CostEntry.cost_category_id)
                  & (CostCategory.plan_version == CostEntry.cost_category_plan_version))
            .where(CostEntry.property_id == property_id, countable(),
                   CostEntry.invoice_date >= start, CostEntry.invoice_date <= end)
            .with_only_columns(CostCategory.id.label('category_id'),
                CostCategory.code.label('category_code'), CostCategory.label.label('category_name'),
                CostEntry.tenant_apportionable.label('tenant_apportionability'),
                func.sum(CostEntry.gross_amount).label('amount'))
            .group_by(CostCategory.id, CostCategory.code, CostCategory.label, CostEntry.tenant_apportionable)
            .order_by(german_order(CostCategory.label), CostCategory.id, CostEntry.tenant_apportionable))
        return (await self._session.execute(stmt)).all()

    async def update(self, entity: CostEntry) -> CostEntry:
        """Flush changes on an already-tracked entity."""
        await self._session.flush()
        return entity

    async def delete(self, entity: CostEntry) -> None:
        """Delete a draft/rejected entry. Trigger blocks confirmed rows."""
        await self._session.delete(entity)
        await self._session.flush()
