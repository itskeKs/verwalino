"""OwnershipHistory repository -- tenant-scoped with temporal queries."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Sequence

from sqlalchemy import and_, or_, select

from app.models.ownership_history import OwnershipHistory
from app.repositories.base import TenantRepository


class OwnershipHistoryRepository(TenantRepository[OwnershipHistory]):
    model = OwnershipHistory

    async def list_by_unit(self, unit_id: uuid.UUID) -> Sequence[OwnershipHistory]:
        """The unit's whole history, corrected rows included (they stay visible, #668)."""
        stmt = self._base_query().where(
            OwnershipHistory.unit_id == unit_id
        ).order_by(OwnershipHistory.valid_from, OwnershipHistory.id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def ever_held(self, owner_profile_id: uuid.UUID, unit_id: uuid.UUID) -> bool:
        """Whether the owner holds or held the unit at any time: an uncorrected row of that owner and unit exists.

        A corrected row never counts (#668), and neither does its date: a seller may pay old arrears after the sale.
        """
        stmt = select(OwnershipHistory.id).where(
            OwnershipHistory.organization_id == self._org_id,
            OwnershipHistory.owner_profile_id == owner_profile_id,
            OwnershipHistory.unit_id == unit_id,
            OwnershipHistory.corrected_at.is_(None),
        ).limit(1)
        return await self._session.scalar(stmt) is not None

    async def owners_at_date(
        self, unit_id: uuid.UUID, target_date: date
    ) -> Sequence[OwnershipHistory]:
        """Point-in-time query: who owned the unit on target_date?

        Returns all uncorrected ownership records where target_date falls within
        [valid_from, valid_to).  If valid_to is NULL, ownership is open-ended.
        """
        stmt = self._base_query().where(
            and_(
                OwnershipHistory.unit_id == unit_id,
                OwnershipHistory.corrected_at.is_(None),
                OwnershipHistory.valid_from <= target_date,
                or_(
                    OwnershipHistory.valid_to.is_(None),
                    OwnershipHistory.valid_to > target_date,
                ),
            )
        ).order_by(OwnershipHistory.valid_from, OwnershipHistory.id)
        result = await self._session.execute(stmt)
        return result.scalars().all()
