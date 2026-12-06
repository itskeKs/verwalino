"""Let a tenant statement draft be deleted with the working data that hangs on it (#556).

The confirmation of the data basis (`coverage_declaration`), the computation receipts and their attestations, the
assignment to an Abrechnungskreis (`accounting_scope_binding`) and the computed lines of a draft are working data,
not booked evidence (owner decision of 2026-11-30 on #556). Only function bodies change, no trigger is added:

* `guard_weg_draft_delete()`, the row trigger of every `settlement_run` DELETE, gets a branch for `BK_MIETER`: it asks
  `tenant_draft_delete_reason()` and refuses a draft that a payment or an allocation correction names, that is the
  draft of a correction run, or whose confirmation or result the caller lacks the source authority to delete in a
  strict organization; otherwise it removes that working data itself, in foreign-key order, and the run follows
  (the computed lines are deleted by the caller first, as before).
  A finalized run is left to `trg_settlement_run_immutability`, which refuses it as before.
* `protect_scope_evidence()` lets a DELETE of a binding, a receipt or an attestation pass when it is nested in that
  branch (trigger depth above one, the run named by the transaction-local marker `app.discarding_settlement_run`, and
  the run still a deletable tenant draft). Every other DELETE and every UPDATE is refused as before; the append-only
  coverage table stays closed to the runtime role by its privileges.
"""
from alembic import op
from sqlalchemy import text

revision = '0224'
down_revision = '0223'
branch_labels = None
depends_on = None

TABLES = 'settlement_run,accounting_scope_binding,financial_computation_receipt,financial_computation_attestation'

GUARD_BEFORE = """      IF OLD.run_type NOT IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT') THEN RETURN OLD; END IF;
"""
GUARD_AFTER = """      IF OLD.run_type='BK_MIETER' THEN
        PERFORM pg_advisory_xact_lock_shared(hashtextextended('scope-acl:'||OLD.organization_id::text,0));
        PERFORM pg_advisory_xact_lock(hashtextextended('financial-inputs:'||OLD.organization_id::text,0));
        -- A finalized statement is refused by trg_settlement_run_immutability; nothing of it is touched here.
        IF OLD.status<>'draft' THEN RETURN OLD; END IF;
        reason:=public.tenant_draft_delete_reason(OLD);
        IF reason IS NOT NULL THEN
          RAISE EXCEPTION 'Tenant statement draft deletion refused' USING ERRCODE='23514',CONSTRAINT=lower(reason);
        END IF;
        -- Working data of the draft, children before parents; the marker names the one run whose rows may go.
        -- The computed lines are the caller's: the line guard reads settlement_run unqualified, which this
        -- function's search_path cannot resolve, and the foreign key still refuses a run that has lines.
        PERFORM set_config('app.discarding_settlement_run',OLD.id::text,true);
        DELETE FROM public.financial_computation_receipt WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
        DELETE FROM public.financial_computation_attestation
          WHERE organization_id=OLD.organization_id AND subject_kind='settlement_run' AND subject_id=OLD.id;
        DELETE FROM public.coverage_declaration WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
        DELETE FROM public.accounting_scope_binding WHERE organization_id=OLD.organization_id AND settlement_run_id=OLD.id;
        PERFORM set_config('app.discarding_settlement_run','',true);
        RETURN OLD;
      END IF;
""" + GUARD_BEFORE

EVIDENCE_BEFORE = """      RAISE EXCEPTION 'Accounting scope evidence is immutable; create a reviewed successor' USING ERRCODE='23514';
"""
EVIDENCE_AFTER = """      IF TG_OP='DELETE' AND pg_trigger_depth()>1 AND TG_TABLE_SCHEMA='public'
        AND public.tenant_draft_discarding(TG_TABLE_NAME,to_jsonb(OLD)) THEN
        RETURN OLD;
      END IF;
""" + EVIDENCE_BEFORE


def replace_body(signature, before, after):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': signature})
    assert definition.count(before) == 1, signature
    op.execute(definition.replace(before, after))


def upgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    op.execute("""
    CREATE FUNCTION tenant_draft_delete_reason(run public.settlement_run) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    BEGIN
      IF run.status<>'draft' OR run.superseded_by_id IS NOT NULL THEN RETURN 'SETTLEMENT_DELETE_NOT_DRAFT'; END IF;
      -- The draft of a correction run: a finalized run names it as its successor.
      IF EXISTS(SELECT 1 FROM public.settlement_run r
        WHERE r.organization_id=run.organization_id AND r.superseded_by_id=run.id) THEN
        RETURN 'SETTLEMENT_DELETE_CORRECTION';
      END IF;
      -- In a strict organization the guards of the confirmation and of a calculated result ask for the complete
      -- financial source authority of the property; whoever lacks it is told so instead of meeting SQLSTATE 42501.
      IF (run.snapshot_payload IS NOT NULL OR EXISTS(SELECT 1 FROM public.coverage_declaration d
            WHERE d.organization_id=run.organization_id AND d.settlement_run_id=run.id))
        AND public.property_source_security_mode(run.organization_id) IS DISTINCT FROM 'PREPARATION'
        AND NOT (COALESCE(public.property_source_actor_role(run.organization_id,
              NULLIF(current_setting('app.current_user_id',true),'')::uuid) IN ('OWNER_ADMIN','CLERK'),false)
          AND public.property_financial_source_access(run.organization_id,run.property_id)) THEN
        RETURN 'SETTLEMENT_DELETE_SOURCE_ACCESS_REQUIRED';
      END IF;
      -- A payment that names the draft is its own record, booked or not; it is never changed or deleted here.
      IF EXISTS(SELECT 1 FROM public.payment p
        WHERE p.organization_id=run.organization_id AND p.settlement_run_id=run.id) THEN
        RETURN 'SETTLEMENT_DELETE_HAS_PAYMENT';
      END IF;
      -- The receipt of an allocation correction keeps the statements it affected.
      IF EXISTS(SELECT 1 FROM public.allocation_correction_impact i
        WHERE i.organization_id=run.organization_id AND i.settlement_run_id=run.id) THEN
        RETURN 'SETTLEMENT_DELETE_ALLOCATION_CORRECTION';
      END IF;
      RETURN NULL;
    END $$;
    REVOKE ALL ON FUNCTION tenant_draft_delete_reason(public.settlement_run) FROM PUBLIC,app_rw,app_worker,app_review;

    CREATE FUNCTION tenant_draft_delete_reason(org uuid,target uuid) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE run public.settlement_run;
    BEGIN
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR public.scope_actor_role(org) IS NULL THEN RETURN 'NOT_FOUND'; END IF;
      SELECT * INTO run FROM public.settlement_run r WHERE r.organization_id=org AND r.id=target AND r.run_type='BK_MIETER';
      IF run.id IS NULL OR NOT public.financial_scope_access(org,'settlement_run',target,'read') THEN
        RETURN 'NOT_FOUND';
      END IF;
      RETURN public.tenant_draft_delete_reason(run);
    END $$;
    REVOKE ALL ON FUNCTION tenant_draft_delete_reason(uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION tenant_draft_delete_reason(uuid,uuid) TO app_rw;

    CREATE FUNCTION tenant_draft_discarding(entity text,item jsonb) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE run uuid;
    BEGIN
      run:=CASE entity
        WHEN 'accounting_scope_binding' THEN (item->>'settlement_run_id')::uuid
        WHEN 'financial_computation_receipt' THEN (item->>'settlement_run_id')::uuid
        WHEN 'financial_computation_attestation' THEN CASE WHEN item->>'subject_kind'='settlement_run'
          THEN (item->>'subject_id')::uuid END
      END;
      RETURN run IS NOT NULL
        AND current_setting('app.discarding_settlement_run',true)=run::text
        AND EXISTS(SELECT 1 FROM public.settlement_run r
          WHERE r.organization_id=(item->>'organization_id')::uuid AND r.id=run AND r.run_type='BK_MIETER'
            AND public.tenant_draft_delete_reason(r) IS NULL);
    END $$;
    REVOKE ALL ON FUNCTION tenant_draft_discarding(text,jsonb) FROM PUBLIC,app_rw,app_worker,app_review;
    """)
    replace_body('guard_weg_draft_delete()', GUARD_BEFORE, GUARD_AFTER)
    replace_body('protect_scope_evidence()', EVIDENCE_BEFORE, EVIDENCE_AFTER)


def downgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_body('protect_scope_evidence()', EVIDENCE_AFTER, EVIDENCE_BEFORE)
    replace_body('guard_weg_draft_delete()', GUARD_AFTER, GUARD_BEFORE)
    op.execute("""DROP FUNCTION tenant_draft_discarding(text,jsonb),tenant_draft_delete_reason(uuid,uuid),
      tenant_draft_delete_reason(public.settlement_run)""")
