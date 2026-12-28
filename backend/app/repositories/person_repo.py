"""Person repository -- tenant-scoped -- and the one definition of what a person row is called and ordered by."""

from typing import Any, NamedTuple, Sequence

from sqlalchemy import String, case, func, select

from app.models.person import Person
from app.repositories.base import TenantRepository
from app.repositories.pagination import german_order


# U+FFFE sorts before every character (Unicode's merge separator, UTS #10 1.6.4). Between two texts of one key it makes the
# collation compare the letters of both texts before umlauts, ß and case, which two keys would decide after the first text.
MERGE_SEPARATOR = "\ufffe"
# What `trim()` of the pages removes, so that both sides agree on which name is blank (frontend/src/lib/personName.ts).
BLANKS = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

# The `context` of a page ordered by `person_name_key`: a cursor holds the key of its last row, and one from before this key
# is refused. A change of the key changes this value.
NAME_CURSOR = "person-name"


class PersonName(NamedTuple):
    label: Any
    key: Any


def _trimmed(value):
    if value is None or isinstance(value, str):
        return (value or "").strip(BLANKS)
    return func.btrim(func.coalesce(value, ""), BLANKS, type_=String)


def _choose(condition, then, otherwise):
    return (then if condition else otherwise) if isinstance(condition, bool) else case((condition, then), else_=otherwise)


def person_name(person) -> PersonName:
    """What a person is called in every list and picker, and the key that orders it there: the two always go together.

    `person` is a loaded row, which gives two texts, or the columns of `person`, which give two SQL expressions.

    The label is „Vorname Nachname“; a person with a company name is a company and is called by it, with the contact after
    it: „Müller Hausbau GmbH (Zacharias Zimmer)“. A company name of blanks only is none. The pages that build the label
    themselves use `personName` of frontend/src/lib/personName.ts; tests/person_names.json holds both to one result.

    The key is the company name of a company, then the last name, then the first name, without the blank ones. Companies of
    one name follow each other by their contacts. Last names with the same base letters are equal and the first name
    decides: „adler“ and „Adler“, „Schäfer“ and „Schafer“, „Straße“ and „Strasse“. „Schaefer“ is another spelling and
    sorts before all of them. Only people whose first names are equal too are ordered by umlauts, ß and case. The id that
    makes the order total is added by the caller.
    """
    company, first, last = _trimmed(person.company_name), _trimmed(person.first_name), _trimmed(person.last_name)
    contact = _trimmed(first + " " + last)
    return PersonName(
        label=_choose(company == "", contact, _choose(contact == "", company, company + " (" + contact + ")")),
        key=_choose(company == "", "", company + MERGE_SEPARATOR) + _choose(last == "", "", last + MERGE_SEPARATOR) + first)


def person_addressee(person) -> str:
    """Whom a letter or document is addressed to: the company of a company, without its contact, else the person."""
    return _trimmed(person.company_name) or _trimmed(f"{_trimmed(person.first_name)} {_trimmed(person.last_name)}")


def person_name_key(person_id=None):
    """The key of `person_name` as SQL; with `person_id`, a column of another table that points to a person, that person's."""
    person = Person.__table__.c  # not the model's attributes, so that a statement without models can use the key
    key = person_name(person).key
    return key if person_id is None else select(key).where(person.id == person_id).scalar_subquery()


def person_name_order(person_id=None):
    """The one ORDER BY key for people: `person_name_key` in German order."""
    return german_order(person_name_key(person_id))


class PersonRepository(TenantRepository[Person]):
    model = Person

    async def in_name_order(self, people: Sequence[Person]) -> list[Person]:
        """`people` in the German order of their names (`person_name`)."""
        stmt = select(Person.id).where(
            Person.organization_id == self._org_id, Person.id.in_([person.id for person in people])
        ).order_by(person_name_order(), Person.id)
        rank = {person_id: index for index, person_id in enumerate((await self._session.scalars(stmt)).all())}
        return sorted(people, key=lambda person: rank[person.id])
