"""Use the issue date of a dunning notice to determine its retention end (issue #1345)."""

from alembic import op
from sqlalchemy import text

revision = '0238'
down_revision = '0237'
branch_labels = None
depends_on = None

PERIOD = "NULLIF(item->>'period_end','')::date,"
INVOICE = "GREATEST(NULLIF(item->>'invoice_date','')::date,NULLIF(item->>'service_period_to','')::date),"
ISSUE = "NULLIF(item->>'issue_date','')::date,"
INDENT = "\n          "
BEFORE = INDENT.join((PERIOD, INVOICE, ISSUE))
AFTER = INDENT.join((ISSUE, PERIOD, INVOICE))


def _replace_date_order(before, after):
    definition = op.get_bind().scalar(text("SELECT pg_get_functiondef('public.retention_base_until(jsonb)'::regprocedure)"))
    assert definition.count(before) == 1 and after not in definition, 'Unexpected retention date order'
    op.execute(definition.replace(before, after))


def upgrade():
    # Only dunning_notice has issue_date. Both retention readers use this function.
    _replace_date_order(BEFORE, AFTER)


def downgrade():
    _replace_date_order(AFTER, BEFORE)
