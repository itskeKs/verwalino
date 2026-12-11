"""Keep a finalized settlement run's identifier fixed (#1378)."""

from alembic import op
from sqlalchemy import text

revision = "0240"
down_revision = "0239"
branch_labels = None
depends_on = None

FUNCTION = "public.trg_settlement_run_immutability()"
FINALIZED_UPDATE = "    IF OLD.status = 'finalized' THEN\n"
HEATING_CHECK = "        IF NEW.heating_advance_payments_total IS DISTINCT FROM OLD.heating_advance_payments_total\n"
ID_CHECK = """        IF NEW.id IS DISTINCT FROM OLD.id THEN
            RAISE EXCEPTION 'GoBD: Cannot change id on finalized settlement_run (id=%)', OLD.id;
        END IF;
"""
BEFORE = FINALIZED_UPDATE + HEATING_CHECK
AFTER = FINALIZED_UPDATE + ID_CHECK + HEATING_CHECK


def _replace_check(before, after):
    op.execute("LOCK TABLE public.settlement_run IN ACCESS EXCLUSIVE MODE NOWAIT")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": FUNCTION}
    )
    if definition.count(before) != 1 or after in definition:
        raise RuntimeError("Unexpected settlement run immutability definition")
    op.execute(definition.replace(before, after))


def upgrade():
    _replace_check(BEFORE, AFTER)


def downgrade():
    _replace_check(AFTER, BEFORE)
