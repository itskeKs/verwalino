"""Limit a raising take-back to funding just before the adjustment (#1167).

The guard records that amount on insert, including payments and earlier writes
in the same transaction. Existing rows stay untouched. For older adjustments
replay the chain at their creation time, including payments reversed later.
"""

from alembic import op
from sqlalchemy import text

revision = '0252'
down_revision = '0251'
branch_labels = None
depends_on = None

BEFORE = """          WITH RECURSIVE cost_chain AS (
            SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            WHERE c.organization_id=NEW.organization_id AND c.id=NEW.cost_entry_id
            UNION
            SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            JOIN cost_chain prior ON c.id=prior.superseded_by_id OR c.superseded_by_id=prior.id
            WHERE c.organization_id=NEW.organization_id
          ) SELECT min(c.gross_amount) INTO gross FROM public.cost_entry c
            WHERE c.organization_id=NEW.organization_id AND c.id IN (SELECT id FROM cost_chain) AND (c.status='confirmed' AND (c.superseded_by_id IS NULL OR NOT EXISTS (
              WITH RECURSIVE later(id,status,next_id) AS (
                SELECT n.id,n.status,n.superseded_by_id FROM public.cost_entry n
                 WHERE n.organization_id=c.organization_id AND n.id=c.superseded_by_id
                UNION
                SELECT n.id,n.status,n.superseded_by_id FROM later JOIN public.cost_entry n
                  ON n.organization_id=c.organization_id AND n.id=later.next_id)
              SELECT 1 FROM later WHERE later.status='confirmed')));
          -- The gross amount the entry was checked against: the item it names or the item that counts now, the larger of the two,
          -- so that a correction of the gross amount after the entry cannot trap it (a take-back restores what it was written under).
          IF gross IS NOT NULL AND funded+delta>GREATEST(gross,cost.gross_amount) THEN
            RAISE EXCEPTION 'Reserve take-back would exceed the confirmed cost amount'"""
AFTER = """          prior_funding:=public.reserve_funding_before(NEW.organization_id,original.id);
          IF prior_funding IS NULL OR funded+delta>prior_funding THEN
            RAISE EXCEPTION 'Reserve take-back would exceed funding before the adjustment'"""
CHECK = """          IF NEW.component='ADJUSTMENT' AND NEW.amount>0
            AND NEW.amount>public.reserve_funded_amount(NEW.organization_id,cost.id,NULL) THEN"""
CAPTURE = """          IF NEW.component='ADJUSTMENT' AND NEW.amount>0 THEN
            NEW.funding_before:=public.reserve_funded_amount(NEW.organization_id,cost.id,NULL);
          END IF;
          IF NEW.component='ADJUSTMENT' AND NEW.amount>0 AND NEW.amount>NEW.funding_before THEN"""


def patched(definition, reverse=False):
    for before, after in (('delta numeric; gross numeric;', 'delta numeric; prior_funding numeric;'),
                          (BEFORE, AFTER), (CHECK, CAPTURE)):
        if reverse:
            before, after = after, before
        if definition.count(before) != 1:
            raise RuntimeError(f'guard_reserve_ledger() does not hold the text that revision 0252 '
                               f'{"wrote" if reverse else "replaces"}; refusing to {"downgrade" if reverse else "upgrade"}')
        definition = definition.replace(before, after)
    return definition


def guard(reverse=False):
    op.execute('LOCK TABLE reserve_ledger_entry,settlement_run IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    definition = op.get_bind().scalar(text("SELECT pg_get_functiondef('public.guard_reserve_ledger()'::regprocedure)"))
    return patched(definition, reverse)


def upgrade():
    definition = guard()
    op.execute('ALTER TABLE public.reserve_ledger_entry ADD COLUMN funding_before numeric')
    # Invoker rights preserve RLS as in reserve_funded_amount (0149). For legacy rows
    # a tied timestamp has no reliable order. Never use a UUID to invent one.
    op.execute("""
    CREATE FUNCTION public.reserve_funding_before(org uuid,entry_id uuid) RETURNS numeric
    LANGUAGE sql VOLATILE SET search_path=pg_catalog,pg_temp AS $$
      SELECT COALESCE(original.funding_before, (
        WITH RECURSIVE cost_chain AS (
          SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            WHERE c.organization_id=org AND c.id=original.cost_entry_id
          UNION
          SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            JOIN cost_chain prior ON c.id=prior.superseded_by_id OR c.superseded_by_id=prior.id
            WHERE c.organization_id=org
        ), movements AS (
          SELECT e.created_at AS written, CASE WHEN e.component='ADJUSTMENT' THEN -e.amount ELSE e.amount END AS amount
          FROM public.reserve_ledger_entry e
          WHERE e.organization_id=org AND e.cost_entry_id IN (SELECT id FROM cost_chain)
            AND e.component IN ('WITHDRAWAL','ADJUSTMENT') AND e.id<>original.id
          UNION ALL
          SELECT CASE WHEN reversal.booked_at=original.created_at THEN NULL
                      WHEN p.reserve_cost_entry_id IS NULL THEN link.created_at ELSE p.booked_at END, p.amount
          FROM public.payment p
          LEFT JOIN public.reserve_ledger_entry link ON link.organization_id=org AND link.payment_id=p.id AND link.component='FUNDING'
          LEFT JOIN public.payment reversal ON reversal.organization_id=org AND reversal.id=p.reversed_by_id
          WHERE p.organization_id=org AND COALESCE(p.reserve_cost_entry_id,link.cost_entry_id) IN (SELECT id FROM cost_chain)
            AND p.status='booked' AND p.reverses_id IS NULL
            AND (p.reversed_by_id IS NULL OR reversal.booked_at>=original.created_at)
        )
        SELECT CASE WHEN bool_or(written IS NULL OR written=original.created_at) THEN NULL
                    ELSE COALESCE(sum(amount) FILTER (WHERE written<original.created_at),0) END FROM movements
      ))
      FROM public.reserve_ledger_entry original
      WHERE original.organization_id=org AND original.id=entry_id AND original.component='ADJUSTMENT'
        AND original.amount>0 AND original.reverses_entry_id IS NULL
    $$""")
    op.execute('REVOKE ALL ON FUNCTION public.reserve_funding_before(uuid,uuid) FROM PUBLIC')
    op.execute('GRANT EXECUTE ON FUNCTION public.reserve_funding_before(uuid,uuid) TO app_rw')
    op.execute(definition)


def downgrade():
    """Restore the 0227 guard before removing the derived limit and its reader."""
    op.execute(guard(reverse=True))
    op.execute('DROP FUNCTION public.reserve_funding_before(uuid,uuid)')
    op.execute('ALTER TABLE public.reserve_ledger_entry DROP COLUMN funding_before')
