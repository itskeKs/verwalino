"""Person repository -- tenant-scoped."""

from typing import Sequence

from sqlalchemy import select

from app.models.person import Person
from app.repositories.base import TenantRepository
from app.repositories.pagination import german_order


def person_name_order(person_id=None):
    """ORDER BY keys for people: last name, then first name, both in German order.

    With `person_id`, a column of another table that points to a person, the names are read from that person.
    """
    columns = (Person.last_name, Person.first_name)
    if person_id is not None:
        columns = tuple(select(column).where(Person.id == person_id).scalar_subquery() for column in columns)
    return tuple(german_order(column) for column in columns)


class PersonRepository(TenantRepository[Person]):
    model = Person

    async def in_name_order(self, people: Sequence[Person]) -> list[Person]:
        """`people` in the German order of their names."""
        stmt = select(Person.id).where(
            Person.organization_id == self._org_id, Person.id.in_([person.id for person in people])
        ).order_by(*person_name_order(), Person.id)
        rank = {person_id: index for index, person_id in enumerate((await self._session.scalars(stmt)).all())}
        return sorted(people, key=lambda person: rank[person.id])
