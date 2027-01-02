"""Unit repository -- tenant-scoped."""

import uuid
from typing import Sequence

from sqlalchemy import func, select

from app.models.unit import UNIT_NUMBER_MAX_LENGTH, Unit
from app.repositories.base import TenantRepository


def natural_order(value):
    """ORDER BY key of a text that compares its digit runs by value: 1, 2, 10, G1, `WE 2` before `WE 10`.

    Each digit run is left-padded to the longest a unit number can hold, so the order holds under any
    collation and needs no ICU collation or migration.
    """
    padded = func.regexp_replace(value, r'(\d+)', '0' * UNIT_NUMBER_MAX_LENGTH + r'\1', 'g')
    return func.regexp_replace(padded, rf'\d*(\d{{{UNIT_NUMBER_MAX_LENGTH}}})(?!\d)', r'\1', 'g')


def unit_number_order():
    """ORDER BY key of `Unit.number` in natural order (`natural_order`)."""
    return natural_order(Unit.number)


class UnitRepository(TenantRepository[Unit]):
    model = Unit

    async def list_by_property(self, property_id: uuid.UUID) -> Sequence[Unit]:
        """The property's units by number in natural order; the id ends the order."""
        stmt = self._base_query().where(Unit.property_id == property_id).order_by(unit_number_order(), Unit.id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_ids(self, unit_ids: Sequence[uuid.UUID]) -> Sequence[Unit]:
        """The organization's units among `unit_ids`, in one read; the id of a unit of another organization is not among them."""
        result = await self._session.execute(self._base_query().where(Unit.id.in_(unit_ids)))
        return result.scalars().all()

    async def list_numbers_by_property(
        self, property_id: uuid.UUID, *, exclude_unit_id: uuid.UUID | None = None
    ) -> Sequence[str]:
        stmt = select(Unit.number).where(
            Unit.organization_id == self._org_id, Unit.property_id == property_id
        )
        if exclude_unit_id is not None:
            stmt = stmt.where(Unit.id != exclude_unit_id)
        return (await self._session.scalars(stmt)).all()

    async def list_by_property_for_update(
        self, property_id: uuid.UUID
    ) -> Sequence[Unit]:
        stmt = (
            self._base_query()
            .where(Unit.property_id == property_id)
            .order_by(Unit.id)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()
