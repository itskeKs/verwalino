"""Restore named reserve movements against their complete archived history (#1506)."""

from alembic import op
from sqlalchemy import text

revision = '0254'
down_revision = '0253'
branch_labels = None
depends_on = None

SIGNATURE = 'public.import_restores_reserve_row(text,uuid,uuid,uuid,uuid)'
MARKER = """
CREATE FUNCTION public.import_restores_reserve_row(kind text,row_id uuid,org uuid,named uuid,parent_id uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
DECLARE restored jsonb;
BEGIN
  IF row_id IS NULL OR named IS NULL OR org IS NULL THEN RETURN false; END IF;
  IF kind='entry' THEN
    restored:=NULLIF(current_setting('app.organization_import_reserve_ledger_entry',true),'')::jsonb;
    IF restored IS DISTINCT FROM jsonb_build_object('entry_id',row_id,'created_by',named)
      OR NOT EXISTS(SELECT FROM public.settlement_run r WHERE r.organization_id=org AND r.id=parent_id
                    AND r.xmin=pg_current_xact_id()::xid)
      OR (named IS DISTINCT FROM NULLIF(current_setting('app.current_user_id',true),'')::uuid
          AND NOT EXISTS(SELECT FROM public."user" u WHERE u.organization_id=org AND u.id=named
                         AND NOT u.is_active AND u.password_hash='!')) THEN
      RETURN false;
    END IF;
  ELSIF kind='payout' THEN
    restored:=NULLIF(current_setting('app.organization_import_reserve_payout',true),'')::jsonb;
    IF restored IS DISTINCT FROM jsonb_build_object('payment_id',row_id,'cost_entry_id',named)
      OR NOT EXISTS(SELECT FROM public.cost_entry c WHERE c.organization_id=org AND c.id=named
                    AND c.xmin=pg_current_xact_id()::xid) THEN
      RETURN false;
    END IF;
  ELSE
    RETURN false;
  END IF;
  RETURN COALESCE(public.scope_actor_role(org)='OWNER_ADMIN',false);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
"""

# Leave the amount of this row in the comparison. Only the aggregate of its
# siblings waits until the import has restored the entire cost chain.
def gross_check(exclude):
    funded = f'public.reserve_funded_amount(NEW.organization_id,cost.id,{exclude})'
    return (f'+{funded}>cost.gross_amount',
            f'+(CASE WHEN archived THEN 0 ELSE {funded} END)>cost.gross_amount', 1)


SUPERSEDED = 'cost.superseded_by_id IS NOT NULL'
PATCHES = {
    'guard_reserve_ledger()': [
        ('funded numeric; delta numeric; ceiling numeric;', 'funded numeric; delta numeric; ceiling numeric; archived boolean;', 1),
        ("IF parent.status='finalized' THEN", """archived:=public.import_restores_reserve_row(
        'entry',NEW.id,NEW.organization_id,NEW.created_by,NEW.settlement_run_id);
      IF parent.status='finalized' AND NOT archived THEN""", 1),
        ("OR parent.status<>'draft'", "OR parent.status NOT IN ('draft','finalized')", 1),
        ('OR NEW.created_by IS DISTINCT FROM', 'OR NOT archived AND NEW.created_by IS DISTINCT FROM', 1),
        ("IF NEW.component='OPENING' AND EXISTS(", "IF NOT archived AND NEW.component='OPENING' AND EXISTS(", 2),
        ('IF EXISTS(SELECT 1 FROM public.settlement_run r WHERE',
         'IF NOT archived AND EXISTS(SELECT 1 FROM public.settlement_run r WHERE', 1),
        ('IF original.id IS NOT NULL\n', 'IF NOT archived AND original.id IS NOT NULL\n', 1),
        ('funded:=public.reserve_funded_amount(NEW.organization_id,NEW.cost_entry_id,NULL);',
         'IF NOT archived THEN funded:=public.reserve_funded_amount(NEW.organization_id,NEW.cost_entry_id,NULL); END IF;', 1),
        ('IF funded+delta<0 THEN', 'IF NOT archived AND funded+delta<0 THEN', 1),
        ('IF delta>0 THEN', 'IF NOT archived AND delta>0 THEN', 1),
        ('allowed:=LEAST(original.amount,public.reserve_contribution_headroom(NEW.organization_id,parent.id,NEW.unit_id)+remaining);',
         'IF NOT archived THEN allowed:=LEAST(original.amount,public.reserve_contribution_headroom(NEW.organization_id,parent.id,NEW.unit_id)+remaining); END IF;', 1),
        ('IF target>0 AND target>allowed THEN', 'IF NOT archived AND target>0 AND target>allowed THEN', 1),
        ('IF NEW.amount=0 OR target<0 THEN', 'IF NEW.amount=0 OR (target<0 AND NOT archived) THEN', 1),
        ('IF NEW.amount>public.reserve_contribution_headroom(', 'IF NOT archived AND NEW.amount>public.reserve_contribution_headroom(', 1),
        (SUPERSEDED, f'({SUPERSEDED} AND NOT archived)', 2),
        ('AND NEW.amount>public.reserve_funded_amount(', 'AND NOT archived AND NEW.amount>public.reserve_funded_amount(', 1),
        gross_check('NULL'),
        gross_check('cash.id'),
        ('AND r.superseded_by_id IS NULL\n              AND r.run_type',
         'AND (r.superseded_by_id IS NULL OR archived)\n              AND r.run_type', 2),
    ],
    'guard_reserve_payment_evidence()': [
        ('DECLARE cost public.cost_entry;', 'DECLARE cost public.cost_entry; archived boolean:=false;', 1),
        ('AND NEW.reverses_id IS NULL THEN\n', """AND NEW.reverses_id IS NULL THEN
        IF TG_OP='INSERT' THEN
          archived:=public.import_restores_reserve_row(
            'payout',NEW.id,NEW.organization_id,NEW.reserve_cost_entry_id,NEW.reserve_cost_entry_id);
        END IF;
""", 1),
        (SUPERSEDED, f'({SUPERSEDED} AND NOT archived)', 1),
        gross_check('NEW.id'),
    ],
}


def guards(reverse=False):
    op.execute('LOCK TABLE payment,reserve_ledger_entry,settlement_run IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    definitions = []
    for name, changes in PATCHES.items():
        definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'),
                                          {'name': f'public.{name}'})
        for before, after, count in changes:
            if reverse:
                before, after = after, before
            if definition.count(before) != count:
                raise RuntimeError(f'{name} does not hold the text that revision 0254 '
                                   f'{"wrote" if reverse else "replaces"}: {before!r}')
            definition = definition.replace(before, after)
        definitions.append(definition)
    return definitions


def upgrade():
    definitions = guards()
    op.execute(MARKER)
    op.execute(f'REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC,app_rw,app_worker,app_review')
    for definition in definitions:
        op.execute(definition)


def downgrade():
    for definition in guards(reverse=True):
        op.execute(definition)
    op.execute(f'DROP FUNCTION {SIGNATURE}')
