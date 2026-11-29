"""The owners on the day of the resolution who receive the Abrechnungsspitze of a unit (issue #901).

Written once with the resolution link of a finalized WEG annual statement (``settlement_run_resolution``, #900), in the
same transaction, and never changed or removed (migration 0216): one row per statement, unit and owner, with the owner's
name as it reads on the day of the resolution and the owner's cent-exact share of the unit's Abrechnungsspitze
(``amount``, the unit's amounts add up to its frozen Spitze). A statement of an engine before m4.14.0 has none.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SettlementRunRecipient(Base):
    __tablename__ = "settlement_run_recipient"
    settlement_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organization.id"), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_name: Mapped[str] = mapped_column(String, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "settlement_run_id"],
                             ["settlement_run_resolution.organization_id", "settlement_run_resolution.settlement_run_id"]),
        ForeignKeyConstraint(["organization_id", "unit_id"], ["unit.organization_id", "unit.id"]),
        ForeignKeyConstraint(["organization_id", "owner_profile_id"],
                             ["owner_profile.organization_id", "owner_profile.id"]),
    )
