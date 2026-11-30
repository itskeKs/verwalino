"""The accepted resolution of the owners' meeting that resolved a finalized WEG annual statement (issue #900).

One row per statement, written once after the statement is finalized and never changed or removed (migration 0214):
a finalized ``settlement_run`` is frozen, so the link is a table of its own. ``resolution_date`` is the day of the
resolution, frozen when the row is written: the date of its entry in the Beschluss-Sammlung, else the date of its
meeting (owner decision on #900). The database guard sets it and refuses any other row.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SettlementRunResolution(Base):
    __tablename__ = "settlement_run_resolution"
    settlement_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organization.id"), nullable=False)
    resolution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resolution_date: Mapped[date] = mapped_column(Date, nullable=False)
    __table_args__ = (
        # The recipients frozen with the link (#901) point at the pair.
        UniqueConstraint("organization_id", "settlement_run_id", name="uq_settlement_run_resolution_organization_run"),
        ForeignKeyConstraint(["organization_id", "settlement_run_id"],
                             ["settlement_run.organization_id", "settlement_run.id"]),
        ForeignKeyConstraint(["organization_id", "resolution_id"], ["resolution.organization_id", "resolution.id"]),
    )
