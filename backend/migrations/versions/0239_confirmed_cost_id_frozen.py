"""Keep a confirmed cost entry's identifier fixed (#1377)."""

from alembic import op
from sqlalchemy import text

revision = "0239"
down_revision = "0238"
branch_labels = None
depends_on = None

FUNCTION = "public.trg_cost_entry_immutability()"
FROZEN_COLUMNS = "    --   gross_amount, vat_amount, vat_rate, invoice_date,"
FROZEN_COLUMNS_WITH_ID = "    --   id, gross_amount, vat_amount, vat_rate, invoice_date,"
CONFIRMED_UPDATE = """        IF OLD.status = 'confirmed' THEN
            -- Check each content-bearing column for changes
"""
AMOUNT_CHECK = "            IF NEW.gross_amount IS DISTINCT FROM OLD.gross_amount THEN"
ID_CHECK = """            IF NEW.id IS DISTINCT FROM OLD.id THEN
                RAISE EXCEPTION 'GoBD: Cannot change id on confirmed cost_entry (id=%)', OLD.id;
            END IF;
"""
BEFORE = CONFIRMED_UPDATE + AMOUNT_CHECK
AFTER = CONFIRMED_UPDATE + ID_CHECK + AMOUNT_CHECK


def _replace_checks(patches):
    op.execute("LOCK TABLE public.cost_entry IN ACCESS EXCLUSIVE MODE NOWAIT")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": FUNCTION}
    )
    for before, after in patches:
        if definition.count(before) != 1 or after in definition:
            raise RuntimeError("Unexpected cost entry immutability definition")
        definition = definition.replace(before, after)
    op.execute(definition)


def upgrade():
    _replace_checks(((FROZEN_COLUMNS, FROZEN_COLUMNS_WITH_ID), (BEFORE, AFTER)))


def downgrade():
    _replace_checks(((FROZEN_COLUMNS_WITH_ID, FROZEN_COLUMNS), (AFTER, BEFORE)))
