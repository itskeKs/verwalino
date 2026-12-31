"""Restore named reserve rows under the live guards (#1506).

Each labelled exception has a corresponding import invariant or proof:
frozen statement membership, take-back eligibility, first ledger period,
historical contribution limits, per-item funding and late cash eligibility.
The marker itself verifies the archived actor and that this transaction
inserted the property of the row and of every cost item its funding counts.
"""

from alembic import op
from sqlalchemy import text

revision = '0256'
down_revision = '0255'
branch_labels = None
depends_on = None

SIGNATURE = 'public.import_restores_reserve_row(text,uuid,uuid,uuid,uuid,uuid)'
# The waived checks judge a row against the rest of its property: statements,
# payments, ledger entries and cost items. A confirmed cost item, a booked
# payment and a finalized statement are never deleted, never change their
# property and hold it ON DELETE RESTRICT, so a property that this transaction
# inserted holds none that was committed before. Ledger entries do not hold it
# that way: with its movable rows moved away, a property with entries can be
# deleted and inserted again, and passes here (ADR 0016). Only a cost chain can
# lead into another property, so each property of the chain needs the same proof.
MARKER = """
CREATE FUNCTION public.import_restores_reserve_row(kind text,row_id uuid,org uuid,named uuid,home uuid,cost uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
DECLARE restored jsonb;
BEGIN
  IF row_id IS NULL OR named IS NULL OR org IS NULL THEN RETURN false; END IF;
  IF kind='entry' THEN
    restored:=NULLIF(current_setting('app.organization_import_reserve_ledger_entry',true),'')::jsonb;
    IF restored IS DISTINCT FROM jsonb_build_object('entry_id',row_id,'created_by',named)
      OR (named IS DISTINCT FROM NULLIF(current_setting('app.current_user_id',true),'')::uuid
          AND NOT EXISTS(SELECT FROM public."user" u WHERE u.organization_id=org AND u.id=named
                         AND NOT u.is_active AND u.password_hash='!')) THEN
      RETURN false;
    END IF;
  ELSIF kind='payout' THEN
    restored:=NULLIF(current_setting('app.organization_import_reserve_payout',true),'')::jsonb;
    IF restored IS DISTINCT FROM jsonb_build_object('payment_id',row_id,'cost_entry_id',named) THEN
      RETURN false;
    END IF;
  ELSE
    RETURN false;
  END IF;
  IF EXISTS(
    WITH RECURSIVE cost_chain AS (
      SELECT c.id,c.superseded_by_id,c.property_id FROM public.cost_entry c
      WHERE c.organization_id=org AND c.id=cost
      UNION
      SELECT c.id,c.superseded_by_id,c.property_id FROM public.cost_entry c
      JOIN cost_chain prior ON c.id=prior.superseded_by_id OR c.superseded_by_id=prior.id
      WHERE c.organization_id=org
    )
    SELECT FROM (SELECT home AS id UNION SELECT property_id FROM cost_chain) used
    WHERE NOT EXISTS(SELECT FROM public.property p WHERE p.organization_id=org AND p.id=used.id
                     AND p.xmin=pg_current_xact_id()::xid AND p.updated_at IS DISTINCT FROM now())
  ) THEN RETURN false; END IF;
  RETURN COALESCE(public.scope_actor_role(org)='OWNER_ADMIN',false);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
"""

# xmin alone also fits a committed property that this transaction updated. Every
# UPDATE therefore leaves now() in updated_at, whatever the statement sets,
# while a restored property was inserted with its archived value.
STAMP = """
CREATE FUNCTION public.stamp_updated_row() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$
BEGIN
  NEW.updated_at:=now();
  RETURN NEW;
END $$;
"""

# The live rules keep the funding of every cost chain at zero or above. A marked
# row can take it below, and a link made after it would hand that room to a
# committed cost item. So no cost item is written while it, the successor it
# names or an item that names it stands in such a chain. Every write counts, not
# only one of the link: with a new ID an unconfirmed item takes over the links
# that name it. The guard judges whole chains as they stand before the write, so
# it bounds neither a split nor one item inside a chain (ADR 0016). The import
# inserts every cost item with its link before the first ledger row.
CHAIN = """
CREATE FUNCTION public.guard_cost_chain_funding() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
BEGIN
  IF EXISTS(SELECT FROM public.cost_entry c WHERE c.organization_id=NEW.organization_id
            AND (c.id IN (NEW.id,NEW.superseded_by_id) OR c.superseded_by_id=NEW.id)
            AND public.reserve_funded_amount(c.organization_id,c.id,NULL)<0) THEN
    RAISE EXCEPTION 'A cost chain with negative reserve funding cannot be changed'
      USING ERRCODE='23514',CONSTRAINT='reserve_cost_chain_negative'; END IF;
  RETURN NEW;
END $$;
"""
# Triggers fire by name; no other one may write updated_at after the stamp.
TRIGGERS = {
    'stamp_updated_row': 'zzz_stamp_updated_row BEFORE UPDATE ON public.property',
    'guard_cost_chain_funding':
        'guard_cost_chain_funding BEFORE INSERT OR UPDATE ON public.cost_entry',
}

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
        'entry',NEW.id,NEW.organization_id,NEW.created_by,NEW.property_id,NEW.cost_entry_id);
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
            'payout',NEW.id,NEW.organization_id,NEW.reserve_cost_entry_id,NEW.property_id,NEW.reserve_cost_entry_id);
        END IF;
""", 1),
        (SUPERSEDED, f'({SUPERSEDED} AND NOT archived/*restored:cost_superseded*/)', 1),
        gross_check('NEW.id', 'payout_gross'),
    ],
}


def guards(reverse=False):
    op.execute('LOCK TABLE payment,reserve_ledger_entry,settlement_run,cost_entry,property IN SHARE ROW EXCLUSIVE MODE NOWAIT')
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
    for body in (MARKER, STAMP, CHAIN):
        op.execute(body)
    for signature in (SIGNATURE, *(f'public.{name}()' for name in TRIGGERS)):
        op.execute(f'REVOKE ALL ON FUNCTION {signature} FROM PUBLIC,app_rw,app_worker,app_review')
    for function, trigger in TRIGGERS.items():
        op.execute(f'CREATE TRIGGER {trigger} FOR EACH ROW EXECUTE FUNCTION public.{function}()')
    for definition in definitions:
        op.execute(definition)


def downgrade():
    for definition in guards(reverse=True):
        op.execute(definition)
    op.execute(f'DROP FUNCTION {SIGNATURE}')
    for function, trigger in TRIGGERS.items():
        name, *_, table = trigger.split()
        op.execute(f'DROP TRIGGER {name} ON {table}')
        op.execute(f'DROP FUNCTION public.{function}()')
