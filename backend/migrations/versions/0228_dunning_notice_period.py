"""A dunning draft without an Abrechnungskreis stores the period it was made for (issue #1070).

Issuing a draft reads the account again over the period the draft was made for. A draft in an Abrechnungskreis keeps its
period in ``dunning_scope_context`` (``scope_id`` is NOT NULL there, so a draft without a scope has no row in it); a
tenant draft without one kept none, and the recheck rebuilt the complete calendar years of its items, in which a month
the period had cut (it starts or ends inside the month) shows whole. Such a draft was refused at the issue although
nothing moved. Since #1065 an owner draft without an Abrechnungskreis keeps its period as the internal key
``_dunning_period`` in its first frozen item (written by 0227's code, never released).

This revision gives the fact one place. ``dunning_notice.period_start`` and ``period_end`` hold the period of every draft
without an Abrechnungskreis, tenant and owner (a draft in an Abrechnungskreis keeps null here and its context row as its
period). A CHECK holds both or neither and start <= end, so a malformed period cannot reach a reader. The immutability
trigger freezes both columns with the rest of the issued notice: the function text is read from the database and patched
in place, as 0129 did for the interest columns (``CREATE OR REPLACE`` keeps owner, privileges and attributes). No table, no
DELETE trigger and no policy is added, so the retention catalog of 0147 sees the same tables and the row policies of the
table cover the new columns.

``upgrade()`` moves the key of every existing draft into the columns and takes it out of the first item. A key that cannot
be a period (not an object, not two ISO dates, start after end) is removed without a move: nothing reads it, and the
draft is then one made before the period was stored. An issued notice is not touched (its items are frozen; the API keeps
leaving the key out of what it shows), and neither is a cancelled draft (it is immutable and cannot be issued).

``downgrade()`` writes the period of every open owner draft back as the key, which is what 0227's code reads, and drops
the columns. It refuses while any other notice holds a period: an issued notice (frozen, the period is part of what it
froze), a cancelled draft, and a tenant draft, which has no key to go back to (0227's code would read it over the years
of its items and refuse a part month); each would lose the period.

Revision ID: 0228
Revises: 0227
Create Date: 2026-12-08
"""
from datetime import date

from alembic import op
from sqlalchemy import text

revision = '0228'
down_revision = '0227'
branch_labels = None
depends_on = None

KEY = '_dunning_period'
FUNCTION = 'trg_dunning_notice_immutability()'
CONSTRAINT = 'ck_dunning_notice_period'

# Two guards, one per column, so the refusal names the column. Only an issued notice is frozen; a draft may change. They are
# placed before the interest guard of 0129, which that revision put directly before the final RETURN of the function: its
# own downgrade and upgrade (rehearsed by tests/test_m7_dunning.py) take the interest guard out and put it back in front of
# that RETURN, so the function text is the same afterwards only when this guard stays in front of it.
PERIOD_GUARD = """        IF OLD.status = 'issued' AND NEW.period_start IS DISTINCT FROM OLD.period_start THEN
            RAISE EXCEPTION 'Immutability: Cannot change period_start on issued dunning_notice (id=%)', OLD.id;
        END IF;
        IF OLD.status = 'issued' AND NEW.period_end IS DISTINCT FROM OLD.period_end THEN
            RAISE EXCEPTION 'Immutability: Cannot change period_end on issued dunning_notice (id=%)', OLD.id;
        END IF;
"""

# What a period can be restored to a draft for: the open drafts of an owner (the key was written for them only).
OPEN_OWNER_DRAFT = ("status = 'draft' AND cancelled_at IS NULL AND owner_profile_id IS NOT NULL "
                    "AND COALESCE(jsonb_typeof(included_items->0), '') = 'object'")


# The first lines of the interest guard of 0129, where the period guard goes.
INTEREST_GUARD_START = """        IF OLD.status = 'issued' AND (
            NEW.interest_amount IS DISTINCT FROM OLD.interest_amount OR
"""


def _patch_immutability(adding):
    connection = op.get_bind()
    definition = connection.scalar(text(f"SELECT pg_get_functiondef('{FUNCTION}'::regprocedure)"))
    if adding:
        if definition.count(INTEREST_GUARD_START) != 1 or PERIOD_GUARD in definition:
            raise RuntimeError(f'{FUNCTION} is not the function text that the release chain produced; refusing to rewrite it')
        definition = definition.replace(INTEREST_GUARD_START, PERIOD_GUARD + INTEREST_GUARD_START)
    else:
        if definition.count(PERIOD_GUARD) != 1:
            raise RuntimeError(f'{FUNCTION} lacks the guard of the period; refusing to rewrite it')
        definition = definition.replace(PERIOD_GUARD, '')
    connection.execute(text(definition))


def _as_period(stored):
    """The two dates of a stored key, or None when it cannot be a period."""
    if not isinstance(stored, dict):
        return None
    try:
        start, end = date.fromisoformat(stored['start']), date.fromisoformat(stored['end'])
    except (KeyError, TypeError, ValueError):
        return None
    return (start, end) if start <= end else None


def _without_row_security(connection, work):
    """Run `work` with row security off for this transaction (the rows of every organization), then put the setting back."""
    previous = connection.scalar(text("SELECT current_setting('row_security')"))
    connection.execute(text("SELECT set_config('row_security', 'off', true)"))
    try:
        return work()
    finally:
        connection.execute(text("SELECT set_config('row_security', :previous, true)"), {'previous': previous})


def move_period_keys(connection):
    """Move the key of every open draft into the columns and take it out of the first item (`upgrade()`)."""
    def work():
        rows = connection.execute(text(
            "SELECT id, included_items->0->'_dunning_period' FROM public.dunning_notice "
            "WHERE status = 'draft' AND cancelled_at IS NULL AND included_items->0->'_dunning_period' IS NOT NULL "
            "ORDER BY id")).all()
        for notice_id, stored in rows:
            period = _as_period(stored)
            connection.execute(text(
                "UPDATE public.dunning_notice SET period_start = :start, period_end = :end, "
                "included_items = included_items #- '{0,_dunning_period}' WHERE id = :id"),
                {'id': notice_id, 'start': period[0] if period else None, 'end': period[1] if period else None})
    _without_row_security(connection, work)


def restore_period_keys(connection):
    """Write the period of every open owner draft back as the key of its first item (`downgrade()`)."""
    _without_row_security(connection, lambda: connection.execute(text(
        "UPDATE public.dunning_notice SET included_items = jsonb_set(included_items, '{0,_dunning_period}', "
        "jsonb_build_object('start', period_start::text, 'end', period_end::text)) "
        f"WHERE period_start IS NOT NULL AND {OPEN_OWNER_DRAFT}")))


def upgrade():
    op.execute(f"""
        ALTER TABLE dunning_notice
          ADD COLUMN period_start date,
          ADD COLUMN period_end date;
        ALTER TABLE dunning_notice ADD CONSTRAINT {CONSTRAINT}
          CHECK ((period_start IS NULL) = (period_end IS NULL) AND (period_start IS NULL OR period_start <= period_end));
    """)
    _patch_immutability(True)
    move_period_keys(op.get_bind())


def downgrade():
    # The period of a notice that cannot get it back as a key would be lost: refuse, never drop it silently. The refusal
    # names how many notices of each kind block it (no row) and the way out: an issued notice can be neither changed nor
    # removed, a tenant draft can be deleted; a cancelled draft or another row that holds a period counts as "other".
    op.execute(f"""DO $$ DECLARE n_issued bigint; n_tenant bigint; n_blocking bigint; BEGIN
        SELECT count(*) FILTER (WHERE status = 'issued'),
               count(*) FILTER (WHERE status = 'draft' AND cancelled_at IS NULL AND owner_profile_id IS NULL),
               count(*)
          INTO n_issued, n_tenant, n_blocking
          FROM public.dunning_notice WHERE period_start IS NOT NULL AND NOT ({OPEN_OWNER_DRAFT});
        IF n_blocking > 0 THEN
            RAISE EXCEPTION 'Cannot downgrade 0228: stored periods would be lost (issued notices: %, tenant drafts: %, other: %); an issued notice can be neither changed nor removed, so the way below 0228 is a restore of a backup taken before it; tenant drafts alone can be deleted instead',
                n_issued, n_tenant, n_blocking - n_issued - n_tenant;
        END IF;
    END $$""")
    restore_period_keys(op.get_bind())
    _patch_immutability(False)
    op.execute(f"""
        ALTER TABLE dunning_notice DROP CONSTRAINT {CONSTRAINT};
        ALTER TABLE dunning_notice DROP COLUMN period_end, DROP COLUMN period_start;
    """)
