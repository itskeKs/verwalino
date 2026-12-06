"""Which WEG statement stands for a period of a reserve, defined once (issue #1067).

A correction of a finalized statement is a NEW run that the corrected one points at (``superseded_by_id``, a forward
pointer; the ADR-0003 trigger lets that one column change on a frozen run). The pointer is set when the correction is
CREATED, as a draft, so ``superseded_by_id IS NULL`` stops naming the statement in force the moment a user asks for a
correction and names nothing until the correction is finalized. A reader that asks it loses the year: the next year
finds no predecessor and a second statement of the period is not refused.

The rule, for every reader of the statements of a reserve (the reserve ledger's history, the statement that closes the day
before a run, the period check, the cost cap): **the standing member of a chain is the finalized run that has no finalized successor.**
A finalized statement stands while its correction is a draft and until the correction is finalized, then the correction
stands; a correction of a correction moves it again. A chain none of whose members is finalized has none. The rule is read
off the rows as they are, never off the order of events that led to them, and it needs no chain walk: one step to the
successor decides it, because a draft cannot be corrected, so every member before the last finalized one has a finalized
successor.

Two chains of one period in one accounting scope exist in older data (the period check skipped identical bounds and a
statement whose correction was a draft). The **counting chain** is the one whose ROOT was finalized first, ties by run
id; the others are read by none of the readers. :func:`counting_sql` decides that, for the standing member of a chain,
and :func:`chain_root_sql` is the one walk to the root that it and the period check share.

Readers must not copy ``status = 'finalized' AND superseded_by_id IS NULL`` for the WEG statements of a reserve;
``test_weg_standing_statement_definition`` names the readers that use the fragments. The one other definition is the
stored function ``reserve_history_access`` (migration 0223), whose test proves that it and :func:`standing_sql` agree on
the same rows.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause

WEG_RUN = "WEG_JAHRESABRECHNUNG"
RESERVE_RUNS = (WEG_RUN, "VERMOEGENSBERICHT")

# `{a}` is the alias of the run the condition is about. Every inner alias starts with `w_`, so an outer alias of a reader
# cannot be captured by it.
_STANDING = """({a}.status = 'finalized' AND {a}.run_type IN ('WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT')
    AND NOT EXISTS (SELECT 1 FROM settlement_run w_s
        WHERE w_s.organization_id = {a}.organization_id AND w_s.id = {a}.superseded_by_id AND w_s.status = 'finalized'))"""

# The id of the draft that the pointer of the run `{a}` names: its correction draft, NULL where it has none. For a standing member that is
# the complement of the finalized successor that ends it (`_STANDING`): the pointer names nothing, a draft or a finalized run.
_CORRECTION_DRAFT = """(SELECT w_d.id FROM settlement_run w_d
    WHERE w_d.organization_id = {a}.organization_id AND w_d.id = {a}.superseded_by_id AND w_d.status = 'draft')"""

# The accounting scope a run is bound to (NULL: a run of before the scopes).
_SCOPE = """(SELECT w_b.scope_id FROM accounting_scope_binding w_b
    WHERE w_b.organization_id = {a}.organization_id AND w_b.settlement_run_id = {a}.id)"""

# The first run of the chain that `{run_id}` belongs to, from the pointers that lead to it: the run that nothing points
# at. A run nothing points at is its own root, an id that is NULL gives NULL, and a cycle (no database rule forbids one)
# ends the walk because UNION drops a repeated row.
_ROOT = """(WITH RECURSIVE w_up(id) AS (
        SELECT CAST({run_id} AS uuid)
        UNION
        SELECT w_p.id FROM w_up JOIN settlement_run w_p
            ON w_p.organization_id = {org} AND w_p.superseded_by_id = w_up.id)
    SELECT w_u.id FROM w_up w_u WHERE NOT EXISTS (
        SELECT 1 FROM settlement_run w_q WHERE w_q.organization_id = {org} AND w_q.superseded_by_id = w_u.id)
    LIMIT 1)"""

# True for everything but a WEG statement; for a WEG statement `{a}` unless a standing statement of the same property,
# accounting scope and bounds belongs to a chain whose root was finalized first.
_COUNTING = """({a}.run_type <> 'WEG_JAHRESABRECHNUNG' OR NOT EXISTS (
    SELECT 1 FROM settlement_run w_o
        JOIN settlement_run w_ro ON w_ro.organization_id = w_o.organization_id AND w_ro.id = {root_o}
        JOIN settlement_run w_rm ON w_rm.organization_id = {a}.organization_id AND w_rm.id = {root_a}
    WHERE w_o.organization_id = {a}.organization_id AND w_o.property_id = {a}.property_id
        AND w_o.run_type = 'WEG_JAHRESABRECHNUNG' AND {standing_o}
        AND w_o.period_start = {a}.period_start AND w_o.period_end = {a}.period_end
        AND {scope_o} IS NOT DISTINCT FROM {scope_a}
        AND (w_ro.finalized_at, w_ro.id) < (w_rm.finalized_at, w_rm.id)))"""


def standing_sql(alias: str = "settlement_run") -> str:
    """The condition "this run is the standing member of its chain" as SQL text, for a query that names the run ``alias``."""
    return _STANDING.format(a=alias)


def correction_draft_sql(alias: str = "settlement_run") -> str:
    """The id of the correction draft of the standing statement named ``alias`` as a scalar subquery, NULL where it has none (#1117)."""
    return _CORRECTION_DRAFT.format(a=alias)


def scope_sql(alias: str = "settlement_run") -> str:
    """The accounting scope of the run named ``alias`` as a scalar subquery."""
    return _SCOPE.format(a=alias)


def chain_root_sql(run_id: str, org: str) -> str:
    """The root of the chain of the run with id expression ``run_id`` in the organization expression ``org``, as a scalar."""
    return _ROOT.format(run_id=run_id, org=org)


def counting_sql(alias: str = "settlement_run") -> str:
    """The condition "the chain of this standing statement is the counting chain of its period and scope" as SQL text."""
    return _COUNTING.format(
        a=alias, standing_o=standing_sql("w_o"), scope_o=scope_sql("w_o"), scope_a=scope_sql(alias),
        root_o=chain_root_sql("w_o.id", "w_o.organization_id"), root_a=chain_root_sql(f"{alias}.id", f"{alias}.organization_id"))


def standing(alias: str = "settlement_run") -> TextClause:
    """:func:`standing_sql` for a SQLAlchemy ``.where(...)`` over ``SettlementRun`` (or its alias, named ``alias``)."""
    return text(standing_sql(alias))


def counting(alias: str = "settlement_run") -> TextClause:
    """:func:`counting_sql` for a SQLAlchemy ``.where(...)`` over ``SettlementRun`` (or its alias, named ``alias``)."""
    return text(counting_sql(alias))
