"""DunningNotice repository -- tenant-scoped.

Extends TenantRepository with queries for the Mahnwesen (M7).
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Mapping, Sequence

from sqlalchemy import Boolean, and_, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH

from app.engine.dunning import SPECIAL_LEVY_KEY
from app.engine.mietkonto import PT_HK_VORAUSZAHLUNG, PT_NK_VORAUSZAHLUNG
from app.models.dunning_notice import LEASE_SOURCE_KEY, PROPERTY_SOURCE_KEY, DunningNotice
from app.models.dunning_scope_context import DunningScopeContext
from app.models.lease_agreement import LeaseAgreement
from app.repositories.base import TenantRepository


# Item count columns per statement; PostgreSQL allows 1664 select-list entries.
ITEM_KEYS_PER_STATEMENT = 500

# A stored item of an issued notice demands the item with the given key when its period is the
# same, its payment type is the same (or it is the joint operating advance that also demanded
# the heating advance, $joint_advance) and, when the key has a due date (item_key adds it only
# for special levies and for an item without a year, whose value date it is), its due date is the
# same. When both sides name a levy, the ids must agree. Otherwise match by date alone.
# An item stored without a due date matches every due date of its month and type; so does
# a key without one. An item without a year stores no year at all (null, `is_dated_yearless`), so
# the year decides first: a row of an earlier notice (the year 0 and the first of January of the
# year it was made in) is never demanded by it, and null equals null only for its own kind (#1187).
_DEMANDED_ITEM = cast(
    "$[*] ? (@.period_year == $period_year && @.period_month == $period_month"
    " && (@.payment_type == $payment_type"
    " || (@.payment_type == $joint_advance && @.combined_advance == true))"
    f" && ($levy == null || !exists(@.{SPECIAL_LEVY_KEY}) || @.{SPECIAL_LEVY_KEY} == $levy)"
    " && ($due_date == null || !exists(@.due_date) || @.due_date == $due_date))",
    JSONPATH,
)


def _item_vars(key: Mapping[str, Any]) -> dict[str, Any]:
    """The variables of `_DEMANDED_ITEM` for one item key; `lease_item_demand_count` (0203) reads the same ones."""
    return {
        "payment_type": key["payment_type"], "period_year": key["period_year"],
        "period_month": key["period_month"], "due_date": key.get("due_date"),
        "levy": key.get(SPECIAL_LEVY_KEY),
        "joint_advance": PT_NK_VORAUSZAHLUNG if key["payment_type"] == PT_HK_VORAUSZAHLUNG else None,
    }


class DunningNoticeRepository(TenantRepository[DunningNotice]):
    model = DunningNotice

    async def list_all_ordered(self) -> Sequence[DunningNotice]:
        stmt = self._base_query().order_by(
            DunningNotice.issue_date.desc(), DunningNotice.created_at.desc(), DunningNotice.id
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_filters(
        self,
        *,
        tenant_profile_id: uuid.UUID | None = None,
        owner_profile_id: uuid.UUID | None = None,
        level: int | None = None,
        status: str | None = None,
    ) -> Sequence[DunningNotice]:
        stmt = self._base_query()
        if tenant_profile_id is not None:
            stmt = stmt.where(DunningNotice.tenant_profile_id == tenant_profile_id)
        if owner_profile_id is not None:
            stmt = stmt.where(DunningNotice.owner_profile_id == owner_profile_id)
        if level is not None:
            stmt = stmt.where(DunningNotice.level == level)
        if status == 'cancelled':
            stmt = stmt.where(DunningNotice.cancelled_at.is_not(None))
        elif status is not None:
            stmt = stmt.where(DunningNotice.status == status, DunningNotice.cancelled_at.is_(None))
        stmt = stmt.order_by(
            DunningNotice.issue_date.desc(), DunningNotice.created_at.desc(), DunningNotice.id
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def issued_for_lease(self, lease_id: uuid.UUID, scope_id: uuid.UUID | None):
        tenant_id = select(LeaseAgreement.tenant_profile_id).where(
            LeaseAgreement.organization_id == self._org_id, LeaseAgreement.id == lease_id,
        ).scalar_subquery()
        context = DunningScopeContext
        stmt = select(
            DunningNotice.id, DunningNotice.issue_date, DunningNotice.level,
            DunningNotice.fee_amount, DunningNotice.interest_amount,
        ).outerjoin(context, and_(
            context.organization_id == DunningNotice.organization_id,
            context.dunning_notice_id == DunningNotice.id,
        )).where(
            DunningNotice.organization_id == self._org_id,
            DunningNotice.tenant_profile_id == tenant_id,
            DunningNotice.status == "issued",
            DunningNotice.cancelled_at.is_(None),
            context.scope_id == scope_id,
            (context.lease_agreement_id == lease_id if scope_id is not None
             else DunningNotice.included_items[0][LEASE_SOURCE_KEY].astext == str(lease_id)),
        ).order_by(DunningNotice.issue_date.desc(), DunningNotice.id)
        return (await self._session.execute(stmt)).mappings().all()

    async def highest_item_demand_count(
        self,
        *,
        item_keys: Sequence[Mapping[str, Any]],
        tenant_profile_id: uuid.UUID | None = None,
        owner_profile_id: uuid.UUID | None = None,
        lease_id: uuid.UUID | None = None,
        scope_id: uuid.UUID | None = None,
        property_id: uuid.UUID | None = None,
    ) -> int:
        """How often the most often demanded of the given items was already demanded.

        An item was demanded once per already-issued notice of the same person (the
        same lease for tenants, in every accounting scope of it, see below; the same property for owners)
        whose frozen included_items contain it -- identity is the engine's item_key (payment_type + period_year +
        period_month, plus the due date and id of a special levy when known), so part payments, corrected or
        reversed postings and a moved due date stay the same item while two levies of one
        month stay apart. An item stored without a due date matches every item of its
        month and type. The
        heating advance also counts a demand made inside the joint operating advance
        (combined_advance) of its month, because it reappears as its own item once the
        joint receipt is reversed. Drafts count nothing; an item without earlier notices
        counts 0. The level of a new notice is one more than this number
        (next_dunning_level). An unscoped tenant notice without any lease link (issued
        before the link existed) matches on the tenant and the item alone.

        An owner holds units in several WEGs, and one month of the same payment type (a Hausgeld
        instalment, a levy due on the same day) exists once per WEG: with a property_id only the
        owner's notices of that property count (PROPERTY_SOURCE_KEY in the first stored item). A
        notice issued before the key existed stores no property and counts for every property;
        without a property_id every notice of the owner counts.

        A tenant notice of an accounting scope counts the demands of the lease in every scope (#818): the debt
        belongs to the lease, and the other scopes' notices are hidden from this session by row security, so
        `lease_item_demand_count` (0203) counts them all, the selected scope's included, and returns the number only.
        """
        if not item_keys:
            return 0
        if lease_id is not None and scope_id is not None:
            return await self._session.scalar(text(
                'SELECT lease_item_demand_count(:org, :lease, CAST(:items AS jsonb))'),
                {'org': self._org_id, 'lease': lease_id,
                 'items': json.dumps([_item_vars(key) for key in item_keys])})
        if len(item_keys) > ITEM_KEYS_PER_STATEMENT:
            return max([await self.highest_item_demand_count(
                item_keys=item_keys[start:start + ITEM_KEYS_PER_STATEMENT],
                tenant_profile_id=tenant_profile_id, owner_profile_id=owner_profile_id,
                lease_id=lease_id, scope_id=scope_id, property_id=property_id,
            ) for start in range(0, len(item_keys), ITEM_KEYS_PER_STATEMENT)])
        demanded = [func.jsonb_path_exists(DunningNotice.included_items, _DEMANDED_ITEM, cast(
            _item_vars(key), JSONB), type_=Boolean) for key in item_keys]
        # One pass over the person's issued notices, one count column per item.
        stmt = select(*(func.count().filter(item) for item in demanded)).select_from(DunningNotice)
        if lease_id is not None:
            context = DunningScopeContext
            stmt = stmt.outerjoin(context, and_(
                context.organization_id == DunningNotice.organization_id,
                context.dunning_notice_id == DunningNotice.id,
            ))
        stmt = stmt.where(
            DunningNotice.organization_id == self._org_id,
            DunningNotice.status == "issued",
            DunningNotice.cancelled_at.is_(None),
            or_(*demanded),
        )
        if tenant_profile_id is not None:
            stmt = stmt.where(DunningNotice.tenant_profile_id == tenant_profile_id)
        else:
            stmt = stmt.where(DunningNotice.owner_profile_id == owner_profile_id)
            if property_id is not None:
                linked_property = DunningNotice.included_items[0][PROPERTY_SOURCE_KEY].astext
                stmt = stmt.where(or_(linked_property.is_(None), linked_property == str(property_id)))
        if lease_id is not None:
            # An unscoped notice issued before the lease link existed carries neither
            # the link nor a scope context; it counts for the tenant as it always did.
            linked_lease = DunningNotice.included_items[0][LEASE_SOURCE_KEY].astext
            stmt = stmt.where(
                context.scope_id.is_(None), or_(linked_lease == str(lease_id), linked_lease.is_(None)))
        return max((await self._session.execute(stmt)).one())

    async def highest_unit_item_demand_count(
        self,
        *,
        item_keys: Sequence[Mapping[str, Any]],
        unit_id: uuid.UUID,
        owner_ids: Sequence[uuid.UUID],
        property_id: uuid.UUID,
    ) -> int:
        """How often the most often demanded of the given items of a unit was already demanded (#1127).

        An item is demanded once per issued, non-cancelled notice of the unit that names it (`_DEMANDED_ITEM`, as
        `highest_item_demand_count`), and once more for the issued legacy owner notices of the debtors that named it, those
        made before the unit decision (`owner_profile_id` set, no unit): per item the highest of the debtors' counts, not
        their sum, because the co-owners of a unit are one party and a notice to each of them was one demand. An owner
        notice counts for its WEG only: its first item stores the property, a notice issued before the key existed stores
        none and counts for every property. The answer is the highest of `unit + legacy` over the items, 0 without items;
        the level of a new notice is one more than this number (`next_dunning_level`).
        """
        if not item_keys:
            return 0
        if len(item_keys) > ITEM_KEYS_PER_STATEMENT:
            return max([await self.highest_unit_item_demand_count(
                item_keys=item_keys[start:start + ITEM_KEYS_PER_STATEMENT],
                unit_id=unit_id, owner_ids=owner_ids, property_id=property_id,
            ) for start in range(0, len(item_keys), ITEM_KEYS_PER_STATEMENT)])
        demanded = [func.jsonb_path_exists(DunningNotice.included_items, _DEMANDED_ITEM, cast(
            _item_vars(key), JSONB), type_=Boolean) for key in item_keys]
        linked_property = DunningNotice.included_items[0][PROPERTY_SOURCE_KEY].astext
        # One pass over the unit's notices and the debtors' legacy notices: one row per owner (the unit's own notices
        # have none), one count column per item.
        stmt = select(DunningNotice.owner_profile_id, *(func.count().filter(item) for item in demanded)).where(
            DunningNotice.organization_id == self._org_id,
            DunningNotice.status == "issued",
            DunningNotice.cancelled_at.is_(None),
            or_(*demanded),
            or_(DunningNotice.unit_id == unit_id,
                and_(DunningNotice.owner_profile_id.in_(list(owner_ids)),
                     or_(linked_property.is_(None), linked_property == str(property_id)))),
        ).group_by(DunningNotice.owner_profile_id)
        unit_counts = [0] * len(item_keys)
        legacy_counts = [0] * len(item_keys)
        for owner, *counts in (await self._session.execute(stmt)).all():
            if owner is None:
                unit_counts = list(counts)
            else:
                legacy_counts = [max(old, new) for old, new in zip(legacy_counts, counts)]
        return max(unit + legacy for unit, legacy in zip(unit_counts, legacy_counts))

    async def update(self, entity: DunningNotice) -> DunningNotice:
        """Flush changes on an already-tracked entity (trigger blocks issued)."""
        await self._session.flush()
        return entity

    async def delete(self, entity: DunningNotice) -> None:
        """Delete a draft dunning notice. Trigger blocks issued rows."""
        await self._session.delete(entity)
        await self._session.flush()
