"""Check the read access to the reserve history by the standing statement of each period (issue #1067).

``reserve_history_access`` (0149) is the guard of every reserve ledger computation: it refuses with 42501 when the
caller cannot read one of the finalized statements that the history is made of, so that a period the caller may not see
is never read as an opening balance of zero. It listed the statements by ``superseded_by_id IS NULL``. A correction sets
that pointer on the statement it corrects when it is CREATED, as a draft, so a statement whose correction is only a
draft dropped out of the check, while the ledger (now) reads it as the standing statement of its period
(`app.repositories.weg_statement_chain`): a user without read access to it would get an opening balance of zero
instead of ``RESERVE_NOT_FOUND``.

The revision replaces the one condition by the one the application reads: a finalized statement stands unless a
FINALIZED run follows it (``NOT EXISTS (SELECT 1 FROM public.settlement_run s WHERE s.organization_id=r.organization_id
AND s.id=r.superseded_by_id AND s.status='finalized')``). It patches the stored function text in place, as 0190 and 0222
did, and ``CREATE OR REPLACE`` keeps the owner, the privileges, the signature, the volatility, ``SECURITY DEFINER``, the
``search_path`` and ``row_security = off``. No table, column, index, trigger or row is read or changed, so the retention
catalog of 0147 sees the same tables. The function holds no data, so nothing can be lost: ``downgrade()`` puts the body of
0149 back verbatim and refuses when the stored text is not the one this revision wrote.

Revision ID: 0223
Revises: 0222
Create Date: 2026-12-03
"""
from alembic import op
from sqlalchemy import text

revision = '0223'
down_revision = '0222'
branch_labels = None
depends_on = None

SIGNATURE = 'public.reserve_history_access(uuid,uuid,date)'

# The line of the stored body that names the statements to check: 0149 asked for no correction pointer at all.
BEFORE = "AND r.superseded_by_id IS NULL AND r.period_end<=reserve_history_access.period_end"
AFTER = ("AND NOT EXISTS(SELECT 1 FROM public.settlement_run s WHERE s.organization_id=r.organization_id "
         "AND s.id=r.superseded_by_id AND s.status='finalized') AND r.period_end<=reserve_history_access.period_end")


def patch_function(reverse=False):
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{SIGNATURE}'::regprocedure)"))
    old, new = (AFTER, BEFORE) if reverse else (BEFORE, AFTER)
    if definition.count(old) != 1:
        raise RuntimeError(f'{SIGNATURE} is not the function text that the release chain produced; refusing to rewrite it')
    # CREATE OR REPLACE keeps the owner, the privileges and the attributes of the function.
    op.execute(definition.replace(old, new))


def upgrade():
    patch_function()


def downgrade():
    patch_function(reverse=True)
