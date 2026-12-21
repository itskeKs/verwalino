"""DunningNotice -- a dunning letter per person for overdue open items.

M7 Mahnwesen; ADR-0003 trigger pattern (immutable once issued).
Tenant-behaftet (organization_id, RLS). Lifecycle: draft -> issued (frozen).
An issued dunning notice is never edited; the DB trigger (migration 0019)
enforces this -- same mechanic as cost_entry/payment/settlement_run.

The included_items JSONB column is a snapshot of the overdue open items at
creation time. Once issued, the snapshot is frozen and represents the
legally binding content of the dunning letter -- even if the underlying
payments change later (same snapshot philosophy as settlement_run).

Dunning levels (locked decision):
  1 = Zahlungserinnerung (payment reminder)
  2 = Mahnung (dunning)
  3 = letzte Mahnung (final dunning)

Fees and any interest are calculated at draft creation and frozen when issued.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, SmallInteger, String, select
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, column_property

from app.models.base import Base, UUIDPrimaryKeyMixin, TimestampMixin
from app.models.dunning_scope_context import DunningScopeContext


# Internal snapshot metadata for notices created without a scope context.
LEASE_SOURCE_KEY = "_dunning_lease_id"
# Internal snapshot metadata of an owner notice: the property (WEG) its items belong to. The next
# notice of the owner counts earlier demands only within the same property.
PROPERTY_SOURCE_KEY = "_dunning_property_id"
# Internal snapshot metadata of an owner notice whose fee is the one the owners of its WEG resolved (#1054): the ISO date of
# that resolution, in the first item. It is the one place of the date: the fee line of the notice and of its PDF read it, and a
# notice without it (a tenant notice, a free override fee, one made before revision 0229) names no resolution.
FEE_RESOLUTION_KEY = "_dunning_fee_resolved_on"
# Internal snapshot metadata that 0227's code wrote into the first item of an owner draft made without an accounting scope
# (#1065), {"start": ISO date, "end": ISO date}. Since revision 0228 (#1070) the period of every draft without an
# accounting scope, tenant and owner, is the columns `period_start` and `period_end`, and the revision moved the key of
# the drafts into them. The frozen items of a notice issued before it still hold the key; nothing reads it, and the API
# leaves it out of what it shows like the other internal keys.
PERIOD_SOURCE_KEY = "_dunning_period"


def fee_resolved_on(notice: "DunningNotice") -> date | None:
    """The day the owners resolved the fee of this notice, or None where the notice names no resolution."""
    items = notice.included_items
    stored = items[0].get(FEE_RESOLUTION_KEY) if items else None
    return date.fromisoformat(stored) if stored else None


class DunningNotice(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "dunning_notice"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organization.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # Counterparty: exactly one of tenant_profile_id / owner_profile_id / unit_id set (`ck_dunning_notice_one_counterparty`,
    # revision 0230). A notice made before the unit decision of #1051 names one owner; a new owner notice names its unit.
    tenant_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_profile.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    owner_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("owner_profile.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # The unit an owner notice is made for (#1127): its debtors are the owners of the unit on the due days of its items, frozen
    # into `frozen_display_names` at issue (`owner_profile_ids`). The composite foreign key and the index live in revision 0230.
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("unit.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Dunning level: 1 = Zahlungserinnerung, 2 = Mahnung, 3 = letzte Mahnung.
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    # Dates
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Amounts (Decimal, 14,2 -- money discipline)
    principal_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )  # Sum of overdue arrears
    fee_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )  # Dunning fee for this notice
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )  # principal + fee + interest

    interest_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0"
    )
    interest_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)

    # Frozen snapshot of included overdue open items (list of dicts).
    # Each item: {period_year, period_month, payment_type, soll, ist, open_amount}
    # Immutable once issued -- the legally binding arrears breakdown.
    included_items: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Eingefrorene Anzeige-Namen des Adressaten (ADR-0012). Beim Ausstellen
    # (issue) gefüllt: {"schema_version": 1, "values": {person_name,
    # person_address, organization_name}}; ein Einheiten-Mahnschreiben ergänzt owner_profile_ids,
    # unit_label und, bei Eigentümern mit verschiedenen Anschriften, address_copies (#1134). Danach vom Trigger (0019/0022)
    # unveränderbar. NULL bei Altbestand -> Renderer fällt auf Live-Auflösung
    # zurück. Verhindert, dass ein späteres DSGVO-Anonymisieren der Person das
    # bereits ausgestellte, aufbewahrungspflichtige Mahn-PDF verändert.
    frozen_display_names: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Lifecycle: draft -> issued (frozen via ADR-0003 trigger).
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="draft"
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    issued_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
    )

    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    # The period a draft without an accounting scope was made for (#1070), both set or both null, start <= end (CHECK).
    # Issuing the draft reads the account again over this period, so a month it cut is the day-accurate Soll the draft
    # froze. A notice in an accounting scope keeps its period in its scope context and leaves these null, like a draft made
    # before they existed. Frozen with the notice by the immutability trigger; read by the recheck and by nothing else.
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)

    # The plan an owner draft without an accounting scope read (#1439). Scoped drafts keep it in their context; the
    # composite foreign key and index live in revision 0249. Older drafts and drafts made without a plan keep null here.
    economic_plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # CHECK constraints + trigger live in migrations 0019, 0228 and 0249.


# Read-only canonical scope; never a mutable attribute of the frozen letter.
DunningNotice.accounting_scope_id = column_property(
    select(DunningScopeContext.scope_id).where(
        DunningScopeContext.organization_id == DunningNotice.organization_id,
        DunningScopeContext.dunning_notice_id == DunningNotice.id,
    ).correlate_except(DunningScopeContext).scalar_subquery(), expire_on_flush=False
)
