"""OwnerProfile repository -- tenant-scoped."""

import uuid

from sqlalchemy import and_, or_, select

from app.models.owner_profile import OwnerProfile
from app.models.person import Person
from app.models.ownership_history import OwnershipHistory
from app.models.unit import Unit
from app.repositories.base import TenantRepository
from app.repositories.person_repo import person_name_order


class OwnerProfileRepository(TenantRepository[OwnerProfile]):
    model = OwnerProfile

    async def ids_in_name_order(self, ids) -> list[uuid.UUID]:
        """`ids` in the German order of the owners' names; one without a visible profile comes last.

        The page that lists these owners shows the contact's name, so a company stands under it.
        """
        wanted = {uuid.UUID(str(item)) for item in ids}
        statement = select(OwnerProfile.id).where(
            OwnerProfile.organization_id == self._org_id, OwnerProfile.id.in_(wanted),
        ).order_by(person_name_order(OwnerProfile.person_id, shows_company=False), OwnerProfile.id)
        found = list((await self._session.scalars(statement)).all())
        return found + sorted(wanted - set(found))

    async def matching_targets(self, property_id, period_start, period_end):
        statement = select(OwnerProfile, Person).join(Person, and_(
            Person.id == OwnerProfile.person_id, Person.organization_id == self._org_id,
        )).join(OwnershipHistory, and_(
            OwnershipHistory.owner_profile_id == OwnerProfile.id,
            OwnershipHistory.organization_id == self._org_id,
        )).join(Unit, and_(
            Unit.id == OwnershipHistory.unit_id, Unit.organization_id == self._org_id,
        )).where(
            OwnerProfile.organization_id == self._org_id, Unit.property_id == property_id,
            OwnershipHistory.corrected_at.is_(None), OwnershipHistory.valid_from <= period_end,
            or_(OwnershipHistory.valid_to.is_(None), OwnershipHistory.valid_to > period_start),
        ).distinct().order_by(OwnerProfile.id)
        return (await self._session.execute(statement)).all()
