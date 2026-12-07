"""Let the correction draft of a WEG statement be deleted, and the statement it corrects stand again (#1116).

A correction of a finalized Jahresabrechnung or Vermögensbericht is a draft that the finalized statement names in
`superseded_by_id`. The delete rule of 0151 refused every such draft (`SETTLEMENT_DELETE_NOT_DRAFT`), so a correction begun by
mistake kept the year for good. The confirmation of the data basis (`coverage_declaration`), the computation receipts and
their attestations, the computed lines and the assignment to an Abrechnungskreis of a draft are working data (owner decision of
2026-11-30 on #556, which revision 0224 carried out for tenant statements and which applies to a WEG correction draft
unchanged). Only function bodies change, no table, column, trigger or privilege is added:

* `weg_draft_delete_reason(public.settlement_run)` (0151) no longer calls a draft `SETTLEMENT_DELETE_NOT_DRAFT` that a
  finalized statement of its own kind names as its successor. For such a draft the booked cash of its period is no reason (it
  belongs to the statement it corrects, which stays), nor are its assignment to an Abrechnungskreis, its confirmation and its
  receipts. A payment that names the draft, an entry of its own in the reserve ledger and an allocation correction that names it
  as affected still refuse as before, and a draft that anything else names, and every ordinary draft, are judged as before.
* `guard_weg_draft_delete()` (0151, 0224), the row trigger of every `settlement_run` DELETE, removes the working data of such a
  draft itself, children before parents, and clears the pointer of the statement it corrects: it can only do so here, because the
  rule above needs that pointer to know the draft is a correction. It names the run in the transaction-local marker of 0224.
* `tenant_draft_discarding(text,jsonb)` (0224), which `protect_scope_evidence()` asks, lets a DELETE of a binding, a receipt or an
  attestation pass for a WEG draft as it does for a tenant draft: nested in that trigger, for the run the marker names, while the
  rule above says the run is deletable. `protect_scope_evidence()` itself does not change.

Every other DELETE and every UPDATE of these rows is refused as before. The statement it corrects is not touched but for the one
column that the immutability trigger lets change on a finalized run. The retention catalog of 0147 reads
`weg_draft_delete_reason()` and so classifies a correction draft as deletable.
"""
from alembic import op
from sqlalchemy import text

revision = '0225'
down_revision = '0224'
branch_labels = None
depends_on = None

TABLES = 'settlement_run,accounting_scope_binding,financial_computation_receipt,financial_computation_attestation'

REASON = 'weg_draft_delete_reason(public.settlement_run)'
GUARD = 'guard_weg_draft_delete()'
DISCARDING = 'tenant_draft_discarding(text,jsonb)'

# Each text is replaced exactly once in the stored function text; `downgrade()` replaces it back.
REPLACEMENTS = {
    REASON: [
        ("""    BEGIN
      IF run.status<>'draft' OR run.superseded_by_id IS NOT NULL
        OR EXISTS(SELECT 1 FROM public.settlement_run r WHERE r.organization_id=run.organization_id AND r.superseded_by_id=run.id) THEN
        RETURN 'SETTLEMENT_DELETE_NOT_DRAFT';
      END IF;
""", """    DECLARE is_correction boolean;
    BEGIN
      IF run.status<>'draft' OR run.superseded_by_id IS NOT NULL
        -- Whatever names a draft as its successor must be a finalized statement of its own kind: the one it corrects.
        OR EXISTS(SELECT 1 FROM public.settlement_run r WHERE r.organization_id=run.organization_id
          AND r.superseded_by_id=run.id AND NOT (r.status='finalized' AND r.run_type=run.run_type)) THEN
        RETURN 'SETTLEMENT_DELETE_NOT_DRAFT';
      END IF;
      -- The draft of a correction (#1116). The statement it corrects stands as before and keeps the cash of the period;
      -- the confirmation, the results and the assignment of the draft are working data that go with it.
      is_correction:=EXISTS(SELECT 1 FROM public.settlement_run r
        WHERE r.organization_id=run.organization_id AND r.superseded_by_id=run.id);
"""),
        ("""      IF EXISTS(SELECT 1 FROM public.payment p WHERE p.organization_id=run.organization_id
        AND (p.settlement_run_id=run.id OR (p.status='booked' AND p.property_id=run.property_id
""", """      IF EXISTS(SELECT 1 FROM public.payment p WHERE p.organization_id=run.organization_id
        AND (p.settlement_run_id=run.id OR (NOT is_correction AND p.status='booked' AND p.property_id=run.property_id
"""),
        ("""      -- Scope bindings are immutable evidence; their deferred FK must survive.
      IF EXISTS(SELECT 1 FROM public.accounting_scope_binding b
""", """      -- Scope bindings are immutable evidence; their deferred FK must survive. The one of a correction draft is working data.
      IF NOT is_correction AND EXISTS(SELECT 1 FROM public.accounting_scope_binding b
"""),
        ("""      IF EXISTS(SELECT 1 FROM public.coverage_declaration d
          WHERE d.organization_id=run.organization_id AND d.settlement_run_id=run.id)
        OR EXISTS(SELECT 1 FROM public.financial_computation_receipt r
          WHERE r.organization_id=run.organization_id AND r.settlement_run_id=run.id)
        OR EXISTS(SELECT 1 FROM public.allocation_correction_impact i
""", """      IF (NOT is_correction AND (EXISTS(SELECT 1 FROM public.coverage_declaration d
          WHERE d.organization_id=run.organization_id AND d.settlement_run_id=run.id)
        OR EXISTS(SELECT 1 FROM public.financial_computation_receipt r
          WHERE r.organization_id=run.organization_id AND r.settlement_run_id=run.id)))
        OR EXISTS(SELECT 1 FROM public.allocation_correction_impact i
"""),
    ],
    GUARD: [
        ("""      DELETE FROM public.settlement_line WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
      RETURN OLD;
""", """      DELETE FROM public.settlement_line WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
      -- The draft of a correction, the only one the rule above lets pass with working data: it goes with it, children before
      -- parents, and the statement it corrects stands again. The marker names the one run whose rows may go (see 0224).
      PERFORM set_config('app.discarding_settlement_run',OLD.id::text,true);
      DELETE FROM public.financial_computation_receipt WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
      DELETE FROM public.financial_computation_attestation
        WHERE organization_id=OLD.organization_id AND subject_kind='settlement_run' AND subject_id=OLD.id;
      DELETE FROM public.coverage_declaration WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
      DELETE FROM public.accounting_scope_binding WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
      PERFORM set_config('app.discarding_settlement_run','',true);
      UPDATE public.settlement_run SET superseded_by_id=NULL WHERE organization_id=OLD.organization_id AND superseded_by_id=OLD.id;
      RETURN OLD;
"""),
    ],
    DISCARDING: [
        ("""        AND EXISTS(SELECT 1 FROM public.settlement_run r
          WHERE r.organization_id=(item->>'organization_id')::uuid AND r.id=run AND r.run_type='BK_MIETER'
            AND public.tenant_draft_delete_reason(r) IS NULL);
""", """        AND EXISTS(SELECT 1 FROM public.settlement_run r
          WHERE r.organization_id=(item->>'organization_id')::uuid AND r.id=run
            AND ((r.run_type='BK_MIETER' AND public.tenant_draft_delete_reason(r) IS NULL)
              OR (r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT') AND public.weg_draft_delete_reason(r) IS NULL)));
"""),
    ],
}


def replace_bodies(reverse=False):
    """Replace the texts of this revision in the stored functions, or put the previous ones back.

    A function whose stored text is not exactly the one expected (changed by hand, or by a later revision) is refused
    before anything is written: the revision neither guesses nor repairs.
    """
    bind = op.get_bind()
    rewritten = {}
    for signature, replacements in REPLACEMENTS.items():
        definition = bind.scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'), {'signature': signature})
        for before, after in replacements:
            if reverse:
                before, after = after, before
            if definition.count(before) != 1:
                raise RuntimeError(f'{signature} does not hold the text that revision 0225 '
                                   f'{"wrote" if reverse else "replaces"}; refusing to {"downgrade" if reverse else "upgrade"}')
            definition = definition.replace(before, after)
        rewritten[signature] = definition
    for definition in rewritten.values():
        op.execute(definition)


def upgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_bodies()


def downgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_bodies(reverse=True)
