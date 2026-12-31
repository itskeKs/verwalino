"""Restore named reserve rows under the live guards (#1506).

Each labelled exception has a corresponding import invariant or proof:
frozen statement membership, take-back eligibility, first ledger period,
historical contribution limits, per-item funding and late cash eligibility.
The marker itself verifies the archived actor and that this transaction
inserted the statement or cost item the row belongs to.
"""

from alembic import op
from sqlalchemy import text

revision = '0256'
down_revision = '0255'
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
                    AND r.xmin=pg_current_xact_id()::xid AND r.updated_at IS DISTINCT FROM now())
      OR (named IS DISTINCT FROM NULLIF(current_setting('app.current_user_id',true),'')::uuid
          AND NOT EXISTS(SELECT FROM public."user" u WHERE u.organization_id=org AND u.id=named
                         AND NOT u.is_active AND u.password_hash='!')) THEN
      RETURN false;
    END IF;
  ELSIF kind='payout' THEN
    restored:=NULLIF(current_setting('app.organization_import_reserve_payout',true),'')::jsonb;
    IF restored IS DISTINCT FROM jsonb_build_object('payment_id',row_id,'cost_entry_id',named)
      OR NOT EXISTS(SELECT FROM public.cost_entry c WHERE c.organization_id=org AND c.id=named
                    AND c.xmin=pg_current_xact_id()::xid AND c.updated_at IS DISTINCT FROM now()) THEN
      RETURN false;
    END IF;
  ELSE
    RETURN false;
  END IF;
  RETURN COALESCE(public.scope_actor_role(org)='OWNER_ADMIN',false);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
"""

# xmin alone also fits a committed row that this transaction updated. Every
# UPDATE therefore leaves now() in updated_at, whatever the statement sets,
# while a restored row was inserted with its archived value.
STAMP = """
CREATE FUNCTION public.stamp_updated_row() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$
BEGIN
  NEW.updated_at:=now();
  RETURN NEW;
END $$;
"""
STAMPED = ('settlement_run', 'cost_entry')

# Leave the amount of this row in the comparison. Only the aggregate of its
# siblings waits until the import has restored the entire cost chain.
def gross_check(exclude, label):
    funded = f'public.reserve_funded_amount(NEW.organization_id,cost.id,{exclude})'
    return (f'+{funded}>cost.gross_amount',
            f'+(CASE WHEN archived/*restored:{label}*/ THEN 0 ELSE {funded} END)>cost.gross_amount', 1)


SUPERSEDED = 'cost.superseded_by_id IS NOT NULL'
OPENING_QUERY = """SELECT 1 FROM public.settlement_run r
        WHERE r.organization_id=NEW.organization_id AND r.property_id="""
PATCHES = {
    'guard_reserve_ledger()': [
        ('funded numeric; delta numeric; ceiling numeric;', 'funded numeric; delta numeric; ceiling numeric; archived boolean;', 1),
        ("IF parent.status='finalized' THEN", """archived:=public.import_restores_reserve_row(
        'entry',NEW.id,NEW.organization_id,NEW.created_by,NEW.settlement_run_id);
      IF parent.status='finalized' AND NOT archived/*restored:own_statement*/ THEN""", 1),
        ("OR parent.status<>'draft'", "OR parent.status NOT IN ('draft','finalized')", 1),
        ('OR NEW.created_by IS DISTINCT FROM', 'OR NOT archived/*restored:actor*/ AND NEW.created_by IS DISTINCT FROM', 1),
        ("IF NEW.component='OPENING' AND EXISTS(" + OPENING_QUERY + 'parent.property_id',
         "IF NOT archived/*restored:opening_finalized*/ AND NEW.component='OPENING' AND EXISTS(" + OPENING_QUERY + 'parent.property_id', 1),
        ("IF NEW.component='OPENING' AND EXISTS(" + OPENING_QUERY + 'NEW.property_id',
         "IF NOT archived/*restored:opening_first_year*/ AND NEW.component='OPENING' AND EXISTS(" + OPENING_QUERY + 'NEW.property_id', 1),
        ('IF EXISTS(SELECT 1 FROM public.settlement_run r WHERE',
         'IF NOT archived/*restored:period_finalized*/ AND EXISTS(SELECT 1 FROM public.settlement_run r WHERE', 1),
        ('IF original.id IS NOT NULL\n', 'IF NOT archived/*restored:inherited*/ AND original.id IS NOT NULL\n', 1),
        ('funded:=public.reserve_funded_amount(NEW.organization_id,NEW.cost_entry_id,NULL);',
         'IF NOT archived/*restored:take_back_floor*/ THEN funded:=public.reserve_funded_amount(NEW.organization_id,NEW.cost_entry_id,NULL); END IF;', 1),
        ('IF funded+delta<0 THEN', 'IF NOT archived/*restored:take_back_floor*/ AND funded+delta<0 THEN', 1),
        ('IF delta>0 THEN', 'IF NOT archived/*restored:take_back_ceiling*/ AND delta>0 THEN', 1),
        ('allowed:=LEAST(original.amount,public.reserve_contribution_headroom(NEW.organization_id,parent.id,NEW.unit_id)+remaining);',
         'IF NOT archived/*restored:contribution_restored*/ THEN allowed:=LEAST(original.amount,public.reserve_contribution_headroom(NEW.organization_id,parent.id,NEW.unit_id)+remaining); END IF;', 1),
        ('IF target>0 AND target>allowed THEN', 'IF NOT archived/*restored:contribution_restored*/ AND target>0 AND target>allowed THEN', 1),
        ('IF NEW.amount=0 OR target<0 THEN', 'IF NEW.amount=0 OR (target<0 AND NOT archived/*restored:contribution_remaining*/) THEN', 1),
        ('IF NEW.amount>public.reserve_contribution_headroom(', 'IF NOT archived/*restored:contribution_headroom*/ AND NEW.amount>public.reserve_contribution_headroom(', 1),
        (SUPERSEDED, f'({SUPERSEDED} AND NOT archived/*restored:cost_superseded*/)', 2),
        ('AND NEW.amount>public.reserve_funded_amount(', 'AND NOT archived/*restored:adjustment_funding*/ AND NEW.amount>public.reserve_funded_amount(', 1),
        gross_check('NULL', 'withdrawal_gross'),
        gross_check('cash.id', 'funding_gross'),
        ('AND r.superseded_by_id IS NULL\n              AND r.run_type',
         'AND (r.superseded_by_id IS NULL OR archived/*restored:late_cash*/)\n              AND r.run_type', 2),
    ],
    'guard_reserve_payment_evidence()': [
        ('DECLARE cost public.cost_entry;', 'DECLARE cost public.cost_entry; archived boolean:=false;', 1),
        ('AND NEW.reverses_id IS NULL THEN\n', """AND NEW.reverses_id IS NULL THEN
        IF TG_OP='INSERT' THEN
          archived:=public.import_restores_reserve_row(
            'payout',NEW.id,NEW.organization_id,NEW.reserve_cost_entry_id,NEW.reserve_cost_entry_id);
        END IF;
""", 1),
        (SUPERSEDED, f'({SUPERSEDED} AND NOT archived/*restored:cost_superseded*/)', 1),
        gross_check('NEW.id', 'payout_gross'),
    ],
}


def guards(reverse=False):
    op.execute('LOCK TABLE payment,reserve_ledger_entry,settlement_run,cost_entry IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    definitions = []
    for name, changes in PATCHES.items():
        definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'),
                                          {'name': f'public.{name}'})
        for before, after, count in changes:
            if reverse:
                before, after = after, before
            if definition.count(before) != count:
                raise RuntimeError(f'{name} does not hold the text that revision 0256 '
                                   f'{"wrote" if reverse else "replaces"}: {before!r}')
            definition = definition.replace(before, after)
        definitions.append(definition)
    return definitions


def upgrade():
    definitions = guards()
    op.execute(MARKER)
    op.execute(f'REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC,app_rw,app_worker,app_review')
    op.execute(STAMP)
    op.execute('REVOKE ALL ON FUNCTION public.stamp_updated_row() FROM PUBLIC,app_rw,app_worker,app_review')
    for table in STAMPED:
        # Triggers fire by name; no other one may write updated_at after this.
        op.execute(f'CREATE TRIGGER zzz_stamp_updated_row BEFORE UPDATE ON public.{table} '
                   'FOR EACH ROW EXECUTE FUNCTION public.stamp_updated_row()')
    for definition in definitions:
        op.execute(definition)


def downgrade():
    for definition in guards(reverse=True):
        op.execute(definition)
    op.execute(f'DROP FUNCTION {SIGNATURE}')
    for table in STAMPED:
        op.execute(f'DROP TRIGGER zzz_stamp_updated_row ON public.{table}')
    op.execute('DROP FUNCTION public.stamp_updated_row()')
