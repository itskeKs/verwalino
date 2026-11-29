"""Refuse a scope binding that gives overlapping statements of one lease to two accounting scopes (issue #546).

0182 (issue #95) refuses a new or moved lease statement that overlaps an active statement of another accounting scope.
An administrator can still classify two existing, unclassified statements of one lease into two different scopes
afterwards (``POST /api/accounting-scopes/{scope_id}/bindings`` with ``resource_type`` ``settlement_run``): the guard of
0182 sits on ``settlement_run``, and the binding table had no period check, so two statements that overlap across scopes
came into being and the database never refused it.

This revision adds the trigger ``guard_binding_settlement_period_overlap`` on ``accounting_scope_binding``, after each
insert of a binding of a settlement run. It reads the statement the binding names and refuses the binding when another
active (non-superseded) statement of the same lease and run type overlaps its period without identical bounds and is
bound to a different scope. The test is the one of 0182, with row security off so that a statement of another scope that
the acting administrator cannot read counts, and it returns no row data: it raises SQLSTATE ``23P01`` with the
constraint name ``settlement_run_active_period``, which the application already answers with 409
``settlement_period_conflict`` and "Für diesen Mietvertrag existiert bereits eine Abrechnung mit überschneidendem
Zeitraum.". It takes the advisory lock of 0182 for the lease and run type, so concurrent classifications and concurrent
creations of one lease serialize, and the one that comes second sees the committed binding of the first.

What the trigger leaves alone, by design:

* a statement without a binding does not count: two unclassified statements may be classified one after the other, and
  the first classification has nothing to compare with. Only a statement that another scope holds refuses the second
  classification. The same rule keeps an archive restore independent of row order: the import inserts every statement
  before its bindings, so the intermediate states of a restore hold unclassified statements only until their bindings are
  inserted, and the final state of an archive of one scope holds no cross-scope pair, whichever binding comes first;
* a new statement is bound in the BEFORE INSERT trigger of ``settlement_run`` (0038), before its row exists; the trigger
  finds no statement and returns, and the guard of 0182 decides there;
* a superseded statement, a statement without a lease (WEG annual statements, asset reports), identical bounds and
  another lease or run type are not compared; a binding of another organization is left to the organization policy, and
  a session without an organization (a trusted migration) is not checked.

Existing rows are neither read nor rewritten, so an overlap that already exists across scopes stays as it is, readable
and usable; only a new binding is refused. No column, index or table is created or changed and no DELETE trigger is
added, so the retention catalog of 0147 sees the same tables. The function has no EXECUTE for PUBLIC, like the other
definer trigger functions. ``downgrade()`` drops the trigger and the function and needs no data check.

Revision ID: 0213
Revises: 0212
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0213"
down_revision: Union[str, None] = "0212"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("LOCK TABLE accounting_scope_binding IN SHARE ROW EXCLUSIVE MODE NOWAIT")
    op.execute("""
    CREATE FUNCTION guard_binding_settlement_period_overlap() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE lease uuid; kind text;
    BEGIN
      -- A binding of another organization is left to the organization policy, which refuses it without revealing
      -- anything about that organization.
      IF NEW.settlement_run_id IS NULL
        OR NEW.organization_id IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN RETURN NEW; END IF;
      SELECT r.lease_agreement_id,r.run_type INTO lease,kind FROM public.settlement_run r
        WHERE r.organization_id=NEW.organization_id AND r.id=NEW.settlement_run_id;
      -- A new run is bound by its own BEFORE INSERT trigger, before its row exists; guard_settlement_run_period_overlap
      -- (0182) decides there. A statement without a lease has no per-lease rule.
      IF lease IS NULL THEN RETURN NEW; END IF;
      -- The lock of 0182: concurrent creators and classifiers of one lease and type serialize here, and the check
      -- below then sees the committed binding of the other.
      PERFORM pg_advisory_xact_lock(hashtextextended('settlement-run-period:'||NEW.organization_id::text
        ||':'||lease::text||':'||kind,0));
      IF EXISTS(SELECT 1 FROM public.settlement_run mine
        JOIN public.settlement_run r ON r.organization_id=mine.organization_id
          AND r.lease_agreement_id=mine.lease_agreement_id AND r.run_type=mine.run_type AND r.id<>mine.id
        JOIN public.accounting_scope_binding b ON b.organization_id=r.organization_id AND b.settlement_run_id=r.id
        WHERE mine.organization_id=NEW.organization_id AND mine.id=NEW.settlement_run_id
          AND mine.superseded_by_id IS NULL AND r.superseded_by_id IS NULL
          AND r.period_start<=mine.period_end AND r.period_end>=mine.period_start
          AND (r.period_start<>mine.period_start OR r.period_end<>mine.period_end)
          AND b.scope_id<>NEW.scope_id) THEN
        RAISE EXCEPTION 'Settlement period overlaps an active run of this lease'
          USING ERRCODE='23P01',CONSTRAINT='settlement_run_active_period';
      END IF;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION guard_binding_settlement_period_overlap() FROM PUBLIC;
    CREATE TRIGGER guard_binding_settlement_period_overlap
      AFTER INSERT ON accounting_scope_binding
      FOR EACH ROW WHEN (NEW.settlement_run_id IS NOT NULL)
      EXECUTE FUNCTION guard_binding_settlement_period_overlap();
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE accounting_scope_binding IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute("""
    DROP TRIGGER guard_binding_settlement_period_overlap ON accounting_scope_binding;
    DROP FUNCTION guard_binding_settlement_period_overlap();
    """)
