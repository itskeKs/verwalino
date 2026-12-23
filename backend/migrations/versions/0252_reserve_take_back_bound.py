"""Limit raising take-backs to the largest of three amounts (#1167).

G is the current countable gross or zero. H is the highest historical funding
after capping each step at withdrawals, negative adjustments and payouts
from that step or earlier that still stand. Z excludes every row of this draft.

Equal times form one step. Legacy bookings fall back to creation time and
a reversal cannot precede its payout. Transaction start and the application
clock can order overlapping requests differently from commit order. The
existing lock covers only the named cost item.

Import replay is unchanged. For archives admitted by 0227, originals name
the final countable item and G covers its gross. Finalized rows, superseded
items and payouts replayed before ledger rows remain import limitations.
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
AFTER = """          ceiling:=public.reserve_take_back_ceiling(NEW.organization_id,NEW.cost_entry_id,original.settlement_run_id);
          IF funded+delta>ceiling THEN
            RAISE EXCEPTION 'Reserve take-back would exceed the funding ceiling of the cost chain'"""


def patched(definition, reverse=False):
    for before, after in (('delta numeric; gross numeric;', 'delta numeric; ceiling numeric;'),
                          (BEFORE, AFTER)):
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
    op.execute("""
    CREATE FUNCTION public.reserve_take_back_ceiling(org uuid, cost uuid, run uuid) RETURNS numeric
    LANGUAGE sql VOLATILE SET search_path=pg_catalog,pg_temp AS $$
      WITH RECURSIVE cost_chain AS (
        SELECT c.id,c.superseded_by_id FROM public.cost_entry c
        WHERE c.organization_id=org AND c.id=cost
        UNION
        SELECT c.id,c.superseded_by_id FROM public.cost_entry c
        JOIN cost_chain prior ON c.id=prior.superseded_by_id OR c.superseded_by_id=prior.id
        WHERE c.organization_id=org
      ),
      ledger AS (   -- W and A rows incl. counter-entries; payment-linked rows excluded as in reserve_funded_amount
        SELECT e.created_at AS at, e.settlement_run_id,
               CASE WHEN e.component='ADJUSTMENT' THEN -e.amount ELSE e.amount END AS delta,
               CASE WHEN e.reverses_entry_id IS NULL AND (e.component='WITHDRAWAL' OR e.amount<0)
                     AND NOT EXISTS (SELECT 1 FROM public.reserve_ledger_entry b
                                     WHERE b.organization_id=org AND b.reverses_entry_id=e.id)
                    THEN CASE WHEN e.component='ADJUSTMENT' THEN -e.amount ELSE e.amount END ELSE 0 END AS standing
        FROM public.reserve_ledger_entry e
        WHERE e.organization_id=org AND e.cost_entry_id IN (SELECT id FROM cost_chain)
          AND e.payment_id IS NULL AND e.component IN ('WITHDRAWAL','ADJUSTMENT')),
      payouts AS (
        SELECT CASE WHEN p.reserve_cost_entry_id IS NULL THEN link.created_at ELSE COALESCE(p.booked_at,p.created_at) END AS at,
               p.amount, p.reversed_by_id, COALESCE(storno.booked_at,storno.created_at) AS reversed_at
        FROM public.payment p
        LEFT JOIN public.reserve_ledger_entry link ON link.organization_id=org AND link.payment_id=p.id AND link.component='FUNDING'
        LEFT JOIN public.payment storno ON storno.organization_id=org AND storno.id=p.reversed_by_id
        WHERE p.organization_id=org AND COALESCE(p.reserve_cost_entry_id,link.cost_entry_id) IN (SELECT id FROM cost_chain)
          AND p.status='booked' AND p.reverses_id IS NULL),
      movements AS (
        SELECT at, delta, standing FROM ledger
        UNION ALL SELECT at, amount, CASE WHEN reversed_by_id IS NULL THEN amount ELSE 0 END FROM payouts
        UNION ALL SELECT GREATEST(at, COALESCE(reversed_at, at)), -amount, 0 FROM payouts WHERE reversed_by_id IS NOT NULL),
      steps AS (    -- RANGE frame: rows with the same time form one step (one transaction is atomic)
        SELECT sum(delta) OVER w AS funded, sum(standing) OVER w AS standing FROM movements
        WINDOW w AS (ORDER BY at RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW))
      SELECT GREATEST(0,
        COALESCE((SELECT min(c.gross_amount) FROM public.cost_entry c
                  WHERE c.organization_id=org AND c.id IN (SELECT id FROM cost_chain) AND (c.status='confirmed' AND (c.superseded_by_id IS NULL OR NOT EXISTS (
                    WITH RECURSIVE later(id,status,next_id) AS (
                      SELECT n.id,n.status,n.superseded_by_id FROM public.cost_entry n
                       WHERE n.organization_id=c.organization_id AND n.id=c.superseded_by_id
                      UNION
                      SELECT n.id,n.status,n.superseded_by_id FROM later JOIN public.cost_entry n
                        ON n.organization_id=c.organization_id AND n.id=later.next_id)
                    SELECT 1 FROM later WHERE later.status='confirmed')))),0),
        COALESCE((SELECT max(LEAST(funded,standing)) FROM steps),0),
        public.reserve_funded_amount(org,cost,NULL) - COALESCE((SELECT sum(delta) FROM ledger WHERE settlement_run_id=run),0))
    $$""")
    op.execute('REVOKE ALL ON FUNCTION public.reserve_take_back_ceiling(uuid,uuid,uuid) FROM PUBLIC')
    op.execute('GRANT EXECUTE ON FUNCTION public.reserve_take_back_ceiling(uuid,uuid,uuid) TO app_rw')
    op.execute(definition)


def downgrade():
    """Restore the 0227 guard before removing the historical reader."""
    op.execute(guard(reverse=True))
    op.execute('DROP FUNCTION public.reserve_take_back_ceiling(uuid,uuid,uuid)')
