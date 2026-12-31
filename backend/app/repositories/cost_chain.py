"""The countable item of a cost correction chain, defined once (issue #991).

A confirmed cost item is never rewritten. A correction is a NEW cost item that the corrected one points at
(``superseded_by_id``, a forward pointer): the chain runs from the first item to its end. A correction starts as
``needs_review`` and is then confirmed or rejected; a rejected correction can itself be corrected again (the new item is
linked from the rejected one, so no confirmed row changes). Every pointer therefore leads from an item to the next one
of the chain, whatever the status of the next one is.

The rule, for every reader of cost items that count (settlement, WEG statement, DATEV export, reports, deadlines,
economic plan, receipts offered as sources): **the countable item of a chain is its last CONFIRMED item.** A confirmed
item counts unless a confirmed item follows it on the chain; a correction that is open (``needs_review``), rejected or
only a draft counts for nothing, and the confirmed item before it keeps counting until a later correction is confirmed.
A chain none of whose items was confirmed counts for nothing.

The rule is computed from the rows as they are, never from the order of events that led to them: a reader asks
:func:`countable` of a row and gets the same answer for a chain of any length, with any number of rejected corrections
in it. Readers must not copy ``status = 'confirmed' AND superseded_by_id IS NULL``; ``test_countable_cost_single_definition``
fails for a reader that does.

The fragment is one correlated condition, not a join and not a loop per row: for an item without a pointer (nearly every
row) it is decided by the pointer alone; only an item that was corrected walks the later items of its own chain.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

from app.models.cost_entry import CostEntry

# `{a}` is the alias of the cost item the condition is about. The walk follows the pointer inside the organization
# (the same filter the rows get from row-level security; stated again for the index) and ends at a cycle, which no
# database rule forbids, because UNION drops a repeated row.
_COUNTABLE = """({a}.status = 'confirmed' AND ({a}.superseded_by_id IS NULL OR NOT EXISTS (
    WITH RECURSIVE later(id, status, next_id) AS (
        SELECT n.id, n.status, n.superseded_by_id FROM cost_entry n
         WHERE n.organization_id = {a}.organization_id AND n.id = {a}.superseded_by_id
        UNION
        SELECT n.id, n.status, n.superseded_by_id FROM later JOIN cost_entry n
            ON n.organization_id = {a}.organization_id AND n.id = later.next_id)
    SELECT 1 FROM later WHERE later.status = 'confirmed')))"""

# For one item `e`: the countable item of the chain it belongs to. An item that is neither corrected nor a correction is
# its own chain; otherwise the chain is `e`, everything it points at and everything that points at it, and the countable
# item is the one of them that :func:`countable_sql` selects (one: a chain ends in one confirmed item). NULL: no item of
# the chain is confirmed.
_COUNTED = """SELECT e.id AS id, CASE
    WHEN e.superseded_by_id IS NULL AND NOT EXISTS (
        SELECT 1 FROM cost_entry p WHERE p.organization_id = e.organization_id AND p.superseded_by_id = e.id)
        THEN CASE WHEN e.status = 'confirmed' THEN e.id END
    ELSE (SELECT c.id FROM (
            WITH RECURSIVE
              forward(id) AS (
                SELECT e.id
                UNION
                SELECT n.superseded_by_id FROM forward JOIN cost_entry n
                    ON n.organization_id = e.organization_id AND n.id = forward.id
                 WHERE n.superseded_by_id IS NOT NULL),
              backward(id) AS (
                SELECT e.id
                UNION
                SELECT p.id FROM backward JOIN cost_entry p
                    ON p.organization_id = e.organization_id AND p.superseded_by_id = backward.id)
            SELECT id FROM forward UNION SELECT id FROM backward) m
          JOIN cost_entry c ON c.organization_id = e.organization_id AND c.id = m.id
         WHERE """ + _COUNTABLE.format(a="c") + """
         LIMIT 1)
    END AS counted_id
  FROM cost_entry e
 WHERE e.organization_id = :org AND e.id = ANY(CAST(:ids AS uuid[]))"""


# For one item `e`: every item of the chain it belongs to, the walk of `_COUNTED` (everything it points at and everything
# that points at it), whatever the status of the item is. One row per (item, member); an item that is neither corrected nor
# a correction is its own chain.
_MEMBERS = """SELECT e.id AS id, v.id AS member_id, v.tenant_distribution_key,
        v.service_period_from, v.service_period_to
  FROM cost_entry e CROSS JOIN LATERAL (
    WITH RECURSIVE
      forward(id) AS (
        SELECT e.id
        UNION
        SELECT n.superseded_by_id FROM forward JOIN cost_entry n
            ON n.organization_id = e.organization_id AND n.id = forward.id
         WHERE n.superseded_by_id IS NOT NULL),
      backward(id) AS (
        SELECT e.id
        UNION
        SELECT p.id FROM backward JOIN cost_entry p
            ON p.organization_id = e.organization_id AND p.superseded_by_id = backward.id)
    SELECT id FROM forward UNION SELECT id FROM backward) m
  JOIN cost_entry v ON v.organization_id = e.organization_id AND v.id = m.id
 WHERE v.status = 'confirmed' AND e.organization_id = :org AND e.id = ANY(CAST(:ids AS uuid[]))"""


def countable_sql(alias: str = "cost_entry") -> str:
    """The condition as SQL text, for a raw query that names the cost table as ``alias``."""
    return _COUNTABLE.format(a=alias)


def countable(alias: str = "cost_entry") -> TextClause:
    """The condition for a SQLAlchemy ``.where(...)`` over ``CostEntry`` (or its alias, named ``alias``)."""
    return text(countable_sql(alias))


def items_statement() -> TextClause:
    """Return every visible item for :org, including corrected and rejected items and their pointers.
    Readers that need only the item that counts use :func:`countable`.
    """
    return text("SELECT id, superseded_by_id, status, gross_amount FROM cost_entry WHERE organization_id = :org")


def counted_statement() -> TextClause:
    """``:org`` and ``:ids`` (uuid list) in, one ``(id, counted_id)`` row per visible item out."""
    return text(_COUNTED)


def members_statement() -> TextClause:
    """``:org`` and ``:ids`` (uuid list) in, the visible confirmed versions and their direct allocation bases out."""
    return text(_MEMBERS)


async def predecessor_for_update(session: AsyncSession, org_id: uuid.UUID, entry_id: uuid.UUID) -> CostEntry | None:
    """The item that points at ``entry_id`` (the one it corrects), locked; None for the first item of a chain."""
    stmt = (select(CostEntry).where(CostEntry.organization_id == org_id, CostEntry.superseded_by_id == entry_id)
            .order_by(CostEntry.created_at, CostEntry.id).limit(1).with_for_update())
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()
