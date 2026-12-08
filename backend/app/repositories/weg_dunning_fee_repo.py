"""The reminder fees that the owners of a WEG property resolved, per property and level (#1054)."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.weg_dunning_fee import WegDunningFee


class WegDunningFeeRepository:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID):
        self._session = session
        self._org_id = org_id

    async def list_for_property(self, property_id: uuid.UUID) -> list[WegDunningFee]:
        """The held fees of one property by level; a level without a row holds none."""
        result = await self._session.scalars(
            select(WegDunningFee)
            .where(WegDunningFee.organization_id == self._org_id, WegDunningFee.property_id == property_id)
            .order_by(WegDunningFee.level, WegDunningFee.id))
        return list(result)

    async def get_for_update(self, property_id: uuid.UUID, level: int) -> WegDunningFee | None:
        return await self._session.scalar(
            select(WegDunningFee)
            .where(WegDunningFee.organization_id == self._org_id, WegDunningFee.property_id == property_id,
                   WegDunningFee.level == level)
            .with_for_update())

    async def save(self, property_id: uuid.UUID, level: int, amount: Decimal, resolved_on: date) -> WegDunningFee:
        """Hold the fee of a level, replacing the row that is there."""
        values = {"amount": amount, "resolved_on": resolved_on}
        statement = insert(WegDunningFee).values(
            organization_id=self._org_id, property_id=property_id, level=level, **values,
        ).on_conflict_do_update(constraint="uq_weg_dunning_fee_property_level", set_=values)
        return (await self._session.scalars(
            statement.returning(WegDunningFee), execution_options={"populate_existing": True})).one()
