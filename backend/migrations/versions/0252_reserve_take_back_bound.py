"""Bound raising reserve take-backs by the last confirmed gross amount (#1167).

After a cost reduction the named item's old gross amount could allow a take-back
to raise funding beyond the corrected cost. The ledger is append-only. Entries
already written under 0227 stay in place without rechecking or rewriting them.
"""

from alembic import op
from sqlalchemy import text

revision = '0252'
down_revision = '0251'
branch_labels = None
depends_on = None

BEFORE = """          -- The gross amount the entry was checked against: the item it names or the item that counts now, the larger of the two,
          -- so that a correction of the gross amount after the entry cannot trap it (a take-back restores what it was written under).
          IF gross IS NOT NULL AND funded+delta>GREATEST(gross,cost.gross_amount) THEN"""
AFTER = """          -- Only the countable cost limits a rise after a cost correction (#1167).
          IF gross IS NOT NULL AND funded+delta>gross THEN"""


def replace_bodies(reverse=False):
    bind = op.get_bind()
    definition = bind.scalar(text("SELECT pg_get_functiondef('public.guard_reserve_ledger()'::regprocedure)"))
    before, after = (AFTER, BEFORE) if reverse else (BEFORE, AFTER)
    if definition.count(before) != 1:
        raise RuntimeError(f'guard_reserve_ledger() does not hold the text that revision 0252 '
                           f'{"wrote" if reverse else "replaces"}; refusing to {"downgrade" if reverse else "upgrade"}')
    op.execute(definition.replace(before, after))


def upgrade():
    op.execute('LOCK TABLE reserve_ledger_entry,settlement_run IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_bodies()


def downgrade():
    """No preflight is needed. The wider 0227 guard accepts every row allowed by 0252 and no data is lost."""
    op.execute('LOCK TABLE reserve_ledger_entry,settlement_run IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_bodies(reverse=True)
