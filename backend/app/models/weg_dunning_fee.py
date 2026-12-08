"""WegDunningFee -- the reminder fee that the owners of a WEG property resolved for one dunning level (#1054).

One row per property and level. An owner notice takes the fee of its property and level from here and charges 0,00 EUR
where no row is held; a row of 0,00 EUR is a resolved fee of nothing. Tenant notices never read it. Tenant-behaftet
(organization_id, RLS, composite foreign key to the property); the migration is 0229.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, ForeignKeyConstraint, Numeric, SmallInteger, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WegDunningFee(Base):
    __tablename__ = "weg_dunning_fee"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organization.id", ondelete="RESTRICT"), nullable=False)
    property_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # Dunning level 1 (Zahlungserinnerung), 2 (Mahnung) or 3 (letzte Mahnung).
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    # The day the owners resolved this fee; named on the fee line of every notice that uses the row.
    resolved_on: Mapped[date] = mapped_column(Date, nullable=False)

    __table_args__ = (
        UniqueConstraint("organization_id", "property_id", "level", name="uq_weg_dunning_fee_property_level"),
        ForeignKeyConstraint(
            ["organization_id", "property_id"], ["property.organization_id", "property.id"],
            name="fk_weg_dunning_fee_property", ondelete="RESTRICT"),
        CheckConstraint("level BETWEEN 1 AND 3", name="level"),
        CheckConstraint("amount >= 0", name="amount"),
    )
