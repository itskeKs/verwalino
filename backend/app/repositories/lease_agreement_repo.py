"""LeaseAgreement repository -- tenant-scoped with temporal queries."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Sequence

from sqlalchemy import select, and_, or_, text

from app.models.lease_agreement import LeaseAgreement
from app.models.unit import Unit
from app.models.person import Person
from app.models.tenant_profile import TenantProfile
from app.repositories.base import TenantRepository
from app.repositories.person_repo import person_name_order


def tenant_name_order(*, shows_company=True):
    """ORDER BY key for leases: the name of the tenant's person (`person_name_order`)."""
    # One lookup inside the other: a join of the two tables scans both per lease while their statistics are outdated.
    return person_name_order(select(TenantProfile.person_id).where(
        TenantProfile.id == LeaseAgreement.tenant_profile_id).correlate(LeaseAgreement).scalar_subquery(),
        shows_company=shows_company)


class LeaseAgreementRepository(TenantRepository[LeaseAgreement]):
    model = LeaseAgreement

    async def list_by_unit(self, unit_id: uuid.UUID) -> Sequence[LeaseAgreement]:
        stmt = self._base_query().where(
            LeaseAgreement.unit_id == unit_id
        ).order_by(LeaseAgreement.valid_from, LeaseAgreement.id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def tenant_at_date(
        self, unit_id: uuid.UUID, target_date: date
    ) -> LeaseAgreement | None:
        """Point-in-time query: who was the tenant of the unit on target_date?

        Returns the lease agreement where target_date falls within
        [valid_from, valid_to).  If valid_to is NULL, lease is open-ended.
        At most one result (enforced by EXCLUDE constraint).
        """
        stmt = self._base_query().where(
            and_(
                LeaseAgreement.unit_id == unit_id,
                LeaseAgreement.valid_from <= target_date,
                or_(
                    LeaseAgreement.valid_to.is_(None),
                    LeaseAgreement.valid_to > target_date,
                ),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(self, lease_id: uuid.UUID) -> LeaseAgreement | None:
        """Get a single lease agreement by ID."""
        stmt = self._base_query().where(LeaseAgreement.id == lease_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def has_booked_payments(self, lease_id: uuid.UUID) -> bool:
        """Check if lease has any booked payments."""
        from app.models.payment import Payment
        stmt = select(Payment.id).where(
            Payment.organization_id == self._org_id,
            Payment.lease_agreement_id == lease_id,
            Payment.status == "booked",
        ).limit(1)
        return await self._session.scalar(stmt) is not None

    async def has_finalized_settlement(self, lease_id: uuid.UUID) -> bool:
        """Check if lease has a finalized settlement."""
        from app.models.settlement_run import SettlementRun
        stmt = select(SettlementRun.id).where(
            SettlementRun.organization_id == self._org_id,
            SettlementRun.lease_agreement_id == lease_id,
            SettlementRun.status == "finalized",
        ).limit(1)
        return await self._session.scalar(stmt) is not None

    async def end_credit_inputs(self, lease_id: uuid.UUID, last_day: date):
        """Finalized credit evidence for the proposed edit, including historical booking aggregates."""
        rows = await self._session.execute(text(
            'SELECT * FROM public.lease_end_credit_inputs(:org,:lease,:last_day)'),
            {'org': self._org_id, 'lease': lease_id, 'last_day': last_day})
        return rows.all()

    async def incompatible_end_credit_bases(self, lease_id: uuid.UUID, last_day: date, window: int, candidates):
        """Read format contradictions for a single window without fetching corroborating amounts."""
        keys = {f"{'scoped' if scoped else 'all'}:{style}": (scoped, style) for scoped, style in candidates}
        incompatible = await self._session.scalar(text(
            'SELECT incompatible_formats FROM public.lease_end_credit_inputs(:org,:lease,:last_day,:window,:formats)'),
            {'org': self._org_id, 'lease': lease_id, 'last_day': last_day, 'window': window, 'formats': list(keys)})
        return {keys[key] for key in incompatible or ()}

    async def matching_targets(self, property_id, period_start, period_end, order):
        """Leases of the property in the period with their tenants, by `order` and then by lease id."""
        statement = select(LeaseAgreement, Person).join(Unit, and_(
            Unit.id == LeaseAgreement.unit_id, Unit.organization_id == self._org_id,
        )).join(TenantProfile, and_(
            TenantProfile.id == LeaseAgreement.tenant_profile_id,
            TenantProfile.organization_id == self._org_id,
        )).join(Person, and_(
            Person.id == TenantProfile.person_id, Person.organization_id == self._org_id,
        )).where(
            LeaseAgreement.organization_id == self._org_id, Unit.property_id == property_id,
            LeaseAgreement.valid_from <= period_end,
            or_(LeaseAgreement.valid_to.is_(None), LeaseAgreement.valid_to > period_start),
        ).order_by(order, LeaseAgreement.id)
        return (await self._session.execute(statement)).all()
