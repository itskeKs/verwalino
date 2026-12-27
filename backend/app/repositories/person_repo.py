"""Person repository -- tenant-scoped."""

from typing import Sequence

from sqlalchemy import func, select

from app.models.person import Person
from app.repositories.base import TenantRepository
from app.repositories.pagination import german_order


# U+FFFE sorts before every character (Unicode's merge separator, UTS #10 1.6.4). Between two texts of one key it makes the
# collation compare the letters of both texts before umlauts, ß and case, which two keys would decide after the first text.
MERGE_SEPARATOR = "\ufffe"


def person_name_order(person_id=None):
    """The one ORDER BY key for people: last name, then first name, in German order.

    Last names with the same base letters are equal and the first name decides: „adler“ and „Adler“, „Schäfer“ and
    „Schafer“, „Straße“ and „Strasse“. „Schaefer“ is another spelling and sorts before all of them. Only people whose first
    names are equal too are ordered by umlauts, ß and case. The id that makes the order total is added by the caller.

    With `person_id`, a column of another table that points to a person, the names are read from that person.
    """
    person = Person.__table__.c  # not the model's attributes, so that a statement without models can use the key
    names = func.coalesce(person.last_name, "") + MERGE_SEPARATOR + func.coalesce(person.first_name, "")
    if person_id is not None:
        names = select(names).where(person.id == person_id).scalar_subquery()
    return german_order(names)


class PersonRepository(TenantRepository[Person]):
    model = Person

    async def in_name_order(self, people: Sequence[Person]) -> list[Person]:
        """`people` in the German order of their names."""
        stmt = select(Person.id).where(
            Person.organization_id == self._org_id, Person.id.in_([person.id for person in people])
        ).order_by(person_name_order(), Person.id)
        rank = {person_id: index for index, person_id in enumerate((await self._session.scalars(stmt)).all())}
        return sorted(people, key=lambda person: rank[person.id])
