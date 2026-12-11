"""Keep a finalized economic plan's identifier fixed (#1379)."""

from alembic import op
from sqlalchemy import text

revision = "0241"
down_revision = "0240"
branch_labels = None
depends_on = None

FUNCTION = "public.trg_economic_plan_immutability()"
FINALIZED_UPDATE = "        IF OLD.status = 'finalized' THEN\n"
ORGANIZATION_CHECK = "            IF NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN\n"
ID_CHECK = """            IF NEW.id IS DISTINCT FROM OLD.id THEN
                RAISE EXCEPTION 'GoBD: Cannot change id on finalized economic_plan (id=%)', OLD.id;
            END IF;
"""
BEFORE = FINALIZED_UPDATE + ORGANIZATION_CHECK
AFTER = FINALIZED_UPDATE + ID_CHECK + ORGANIZATION_CHECK


def _replace_check(before, after):
    op.execute("LOCK TABLE public.economic_plan IN ACCESS EXCLUSIVE MODE NOWAIT")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": FUNCTION}
    )
    if definition.count(before) != 1 or after in definition:
        raise RuntimeError("Unexpected economic plan immutability definition")
    op.execute(definition.replace(before, after))


def upgrade():
    _replace_check(BEFORE, AFTER)


def downgrade():
    _replace_check(AFTER, BEFORE)
