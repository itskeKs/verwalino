"""The retention plan finds the retained entry of a child row by equality, not by JSON containment (issue #296).

`organization_retention_plan(org)` (0147) keeps the ancestors of every retained row: in a loop that runs until nothing changes it
takes every foreign key whose parent table has an `organization_id`, joins the child rows of the organization to the retained
entries of the child table and retains the parent rows with the latest deadline. Up to 0232 the child row met its entry through
`to_jsonb(c) @> w.identity`. No index answers a containment with the row on the left, so every child row was compared with every
retained entry of its table, and the time grew with the square of the retained rows: measured on #296, 340 settlement lines of one
organization took 6 s and 1020 took 43 to 54 s, and the erasure and its preview of a large WEG organization did not finish.

Every identity the plan writes for a table is the object of that table's primary key: the first loop builds it from the
catalog's primary key, the foreign-key loop from the parent's primary key, and the bank, ownership and recipient edges build
`{"id": ...}` for `bank_transaction`, `ownership_history` and `owner_profile`, whose primary key is `id`. No primary-key column
of an organization table is an array, a composite, a range or JSON, so a key value contains another exactly when it equals it.
A child row therefore contains the identity of its entry exactly when the object of its own primary key equals that identity.
This revision builds that object for the child table, as the loop already does for the parent, and joins
`w.identity=jsonb_build_object(<child primary key>)`, which the work table's primary key `(entity, identity)` answers. The plan
lists the same entities, identities, deadlines and legal bases as before (`backend/tests/test_retention_plan_cost.py` compares
the two texts on synthetic organizations and checks the primary-key facts above).

The function is patched in its present text with `CREATE OR REPLACE FUNCTION` (read back with `pg_get_functiondef`, so the
owner, `SECURITY DEFINER`, the pinned `search_path`, `row_security`, the volatility and the grants stay as they are); every
replaced piece must occur exactly once, otherwise the revision stops. No row, table, trigger, policy or privilege changes, no
DELETE trigger is added, so the retention catalog of 0147 is unchanged. `downgrade()` replaces the pieces back and restores the
text of 0232; no data is involved.

Revision ID: 0233
Revises: 0232
Create Date: 2026-12-10
"""
from alembic import op
from sqlalchemy import text

revision = '0233'
down_revision = '0232'
branch_labels = None
depends_on = None

SIGNATURE = 'public.organization_retention_plan(uuid)'
PARENT_KEY_END = "            WHERE c.conrelid=format('public.%I',fk.parent)::regclass AND c.contype='p';\n"
CHILD_KEY = """          SELECT 'jsonb_build_object('||string_agg(format('%L,c.%I',a.attname,a.attname),',' ORDER BY k.pos)||')'
            INTO child_key FROM pg_constraint c CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(num,pos)
            JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.num
            WHERE c.conrelid=format('public.%I',fk.child)::regclass AND c.contype='p';
"""
# (text of 0232, text of 0233). Each piece occurs exactly once and the pieces do not overlap.
CHANGES = [
    ('DECLARE tab record; fk record; key_sql text; parent_key text; join_sql text;',
     'DECLARE tab record; fk record; key_sql text; parent_key text; child_key text; join_sql text;'),
    (PARENT_KEY_END, PARENT_KEY_END + CHILD_KEY),
    ('JOIN pg_temp.organization_retention_work w ON w.entity=%L AND to_jsonb(c) @> w.identity',
     'JOIN pg_temp.organization_retention_work w ON w.entity=%L AND w.identity=%s'),
    ('fk.child,fk.child,fk.parent,join_sql,fk.parent,parent_key) USING org;',
     'fk.child,fk.child,child_key,fk.parent,join_sql,fk.parent,parent_key) USING org;'),
]


def patched(definition, *, reverse=False):
    """The function text with every piece replaced; stops when a piece is not there exactly once."""
    for before, after in CHANGES:
        source, target = (after, before) if reverse else (before, after)
        assert definition.count(source) == 1, source
        definition = definition.replace(source, target)
    return definition


def _patch(*, reverse=False):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': SIGNATURE})
    op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
