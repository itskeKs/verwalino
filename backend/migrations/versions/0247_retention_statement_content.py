"""Keep a statement's or plan's content and computation evidence for its final retention end (#1446).

The existing source dates seed the children, but dependency closure can later raise their statement
or plan (for example a later booked payment). Raise only rows already in the plan, through the
specific finalized reader's key in the same organization. This leaves eligibility and legal basis unchanged. Only the record's end
follows the reader; the person end stays with the original recipient, so an owner's personal
deadline cannot spread through another owner's line. The receipt's required ancestors, including
its actor, are raised by the existing foreign-key closure in the next pass.

The six edges run inside the existing monotone loop and count only strictly increasing updates.
The same definition and attributes are restored on downgrade; no persistent rows are changed.

Revision ID: 0247
Revises: 0246
"""
from alembic import op
from sqlalchemy import text

revision = '0247'
down_revision = '0246'
branch_labels = None
depends_on = None

SIGNATURE = 'public.organization_retention_plan(uuid)'

# The existing work table contains the exact primary-key identities of the retained rows.
# The receipt can name a statement or a plan, never both.
EDGES = (
    ('settlement_line', 'settlement_run', ('id',)),
    ('economic_plan_line', 'economic_plan', ('id',)),
    ('settlement_run_resolution', 'settlement_run', ('settlement_run_id',)),
    ('settlement_run_recipient', 'settlement_run', ('settlement_run_id', 'unit_id', 'owner_profile_id')),
    ('financial_computation_receipt', 'settlement_run', ('id',)),
    ('financial_computation_receipt', 'economic_plan', ('id',)),
)


def raise_content(child, reader, keys):
    identity = ','.join(f"'{key}',c.{key}" for key in keys)
    return f"""        UPDATE pg_temp.organization_retention_work AS existing
          SET retention_until=reader.retention_until
          FROM public.{child} c JOIN public.{reader} r
            ON r.organization_id=c.organization_id AND r.id=c.{reader}_id AND r.status='finalized'
          JOIN pg_temp.organization_retention_work reader
            ON reader.entity='{reader}' AND reader.identity=jsonb_build_object('id',r.id)
          WHERE c.organization_id=org AND existing.entity='{child}'
            AND existing.identity=jsonb_build_object({identity})
            AND existing.retention_until<reader.retention_until;
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""


BEFORE = """        END LOOP;
        EXIT WHEN changes=0;
"""
CONTENT_EDGES = """        -- Already retained content and computation evidence follow their reader's record end (#1446).
""" + ''.join(raise_content(child, reader, keys) for child, reader, keys in EDGES)
AFTER = "        END LOOP;\n" + CONTENT_EDGES + "        EXIT WHEN changes=0;\n"


def patched(definition, *, reverse=False):
    source, target = (AFTER, BEFORE) if reverse else (BEFORE, AFTER)
    assert definition.count(source) == 1, source
    assert target not in definition, target
    return definition.replace(source, target)


def _patch(*, reverse=False):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': SIGNATURE})
    op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
