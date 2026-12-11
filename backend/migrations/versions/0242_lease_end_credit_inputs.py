"""Read the credit inputs needed to guard lease end edits across scopes (#977).

Revision ID: 0242
Revises: 0241
"""

from alembic import op

revision = '0242'
down_revision = '0241'
branch_labels = None
depends_on = None

SIGNATURE = 'public.lease_end_credit_inputs(uuid,uuid,date,bigint,text[])'


def upgrade() -> None:
    op.execute(f"""
    CREATE FUNCTION public.lease_end_credit_inputs(org uuid,lease uuid,last_day date,
      proof_window bigint DEFAULT NULL,formats text[] DEFAULT NULL)
      RETURNS TABLE(window_number bigint,window_start date,window_end date,payment_type varchar,lease_start date,lease_end date,
                    period_year integer,period_month integer,credit jsonb,legacy_total numeric,
                    bookings jsonb,prior_credits jsonb,incomplete boolean,prior_incomplete boolean,span_incomplete boolean,
                    withdrawn boolean,engine_minor integer,scoped_basis boolean,attribution_recorded boolean,
                    mode_incomplete boolean,incompatible_formats text[])
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE target public.lease_agreement;
    BEGIN
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR NOT COALESCE(public.scope_actor_role(org) IN ('OWNER_ADMIN','CLERK'),false) THEN
        RETURN;
      END IF;
      SELECT l.* INTO target FROM public.lease_agreement l
        CROSS JOIN LATERAL (SELECT jsonb_build_object('organization_id',l.organization_id,'id',l.id,
            'unit_id',l.unit_id,'tenant_profile_id',l.tenant_profile_id) AS source) ctx
        WHERE l.organization_id=org AND l.id=lease AND l.valid_from<=last_day
          AND public.property_history_row_access(org,'lease_agreement',ctx.source,'read')
          AND public.property_history_row_access(org,'lease_agreement',ctx.source,'prepare');
      IF NOT FOUND THEN
        RETURN;
      END IF;

      RETURN QUERY
        WITH finalized AS (
          SELECT dense_rank() OVER (ORDER BY r.period_start,r.period_end,r.id) AS number,
            r.id,r.period_start,r.period_end,r.finalized_at,
            substring(r.engine_version FROM '^m3[.]([1-9])[.]0$')::integer AS minor,
            COALESCE(r.snapshot_payload->'inputs' ? 'advance_layout',false) AS attribution_recorded,
            CASE WHEN receipt.present THEN receipt.scope_id ELSE b.scope_id END AS scope_id,
            receipt.present IS NOT TRUE AND b.id IS NOT NULL AND b.created_at<>r.created_at AS scope_unknown,
            component.kind,component.prefix,
            r.snapshot_payload->'inputs'->(component.prefix||'advance_payment_credits') AS credits,
            NULLIF(r.snapshot_payload->'result'->>(component.prefix||'advance_payments_total'),'')::numeric AS total,
            COALESCE(NULLIF(span.record->>'from','')::date,target.valid_from) AS start_day,
            NULLIF(span.record->>'to','')::date AS end_day,
            NULLIF(span.record->>'from','') IS NULL OR NOT COALESCE(span.record ? 'to',false) AS span_unknown
          FROM public.settlement_run r
          LEFT JOIN public.accounting_scope_binding b ON b.organization_id=org AND b.settlement_run_id=r.id
            AND b.created_at<=r.finalized_at
          LEFT JOIN LATERAL (
            SELECT c.state ? 'scope_id' AS present,(c.state->>'scope_id')::uuid AS scope_id
            FROM public.financial_computation_receipt c
            WHERE c.organization_id=org AND c.settlement_run_id=r.id AND c.operation='finalize'
            ORDER BY c.receipt_number DESC LIMIT 1
          ) receipt ON true
          CROSS JOIN LATERAL (VALUES
            ('NK_VORAUSZAHLUNG'::varchar,r.advance_payments_source,''),
            ('HK_VORAUSZAHLUNG'::varchar,r.heating_advance_payments_source,'heating_')
          ) AS component(kind,source,prefix)
          LEFT JOIN LATERAL (
            SELECT s.record FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.snapshot_payload->'inputs'->'lease_periods')='array'
                THEN r.snapshot_payload->'inputs'->'lease_periods' ELSE '[]' END) AS s(record)
              WHERE s.record->>'lease_agreement_id'=lease::text LIMIT 1
          ) span ON true
          WHERE r.organization_id=org AND r.lease_agreement_id=lease AND r.run_type='BK_MIETER'
            AND r.status='finalized' AND r.superseded_by_id IS NULL AND r.period_end>last_day
            AND component.source='DERIVED'
        ), windows AS (
          -- #805 changed selected-scope inputs to all scopes without bumping m3.5.0.
          SELECT w.*,basis.scoped
          FROM finalized w CROSS JOIN (VALUES (true),(false)) AS basis(scoped)
          WHERE (w.minor IS NULL OR w.minor=5 OR basis.scoped=(w.minor<5))
            -- m3.1 began storing bucket arrays in the same release that made shares depend on lease dates.
            AND (w.minor IS DISTINCT FROM 1 OR jsonb_typeof(w.credits)='array')
        ), buckets AS (
          SELECT w.*, (k.value->>'year')::integer AS year,(k.value->>'month')::integer AS month,k.value AS frozen
          FROM windows w
          CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(w.credits)='array' THEN w.credits ELSE '[]' END) AS k(value)
          UNION ALL
          SELECT w.*,p.period_year::integer,p.period_month::integer,NULL::jsonb
          FROM windows w
          JOIN LATERAL (
            SELECT DISTINCT a.period_year,a.period_month FROM public.payment a
            LEFT JOIN public.accounting_scope_binding b ON b.organization_id=org AND b.payment_id=a.id
              AND b.created_at<=w.finalized_at
            WHERE a.organization_id=org AND a.lease_agreement_id=lease AND a.payment_type=w.kind AND a.status='booked'
              AND (NOT w.scoped OR w.scope_id IS NULL OR w.scope_unknown OR b.scope_id=w.scope_id)
              AND a.period_year BETWEEN extract(year FROM w.period_start) AND extract(year FROM w.period_end)
              AND (a.period_month IS NULL OR (a.period_year,a.period_month) BETWEEN
                  (extract(year FROM w.period_start),extract(month FROM w.period_start)) AND
                  (extract(year FROM w.period_end),extract(month FROM w.period_end)))
          ) p ON true
          WHERE jsonb_typeof(w.credits) IS DISTINCT FROM 'array'
          UNION ALL
          SELECT w.*,NULL::integer,NULL::integer,NULL::jsonb
          FROM windows w WHERE jsonb_typeof(w.credits) IS DISTINCT FROM 'array'
        ), spans AS (
          SELECT w.*,count(w.year) OVER (PARTITION BY w.number,w.kind,w.scoped) AS retained_keys,
                 daterange(w.period_start,w.period_end,'[]') AS statement_span,
                 CASE WHEN slot.first_day<=slot.last_assigned_day THEN daterange(slot.first_day,slot.last_assigned_day,'[]')
                      ELSE 'empty'::daterange END AS possible_span,
                 CASE WHEN slot.first_day<=LEAST(w.end_day,slot.last_assigned_day)
                      THEN daterange(slot.first_day,LEAST(w.end_day,slot.last_assigned_day),'[]')
                      ELSE 'empty'::daterange END AS frozen_span,
                 CASE WHEN slot.first_day<=LEAST(last_day,slot.last_assigned_day)
                      THEN daterange(slot.first_day,LEAST(last_day,slot.last_assigned_day),'[]')
                      ELSE 'empty'::daterange END AS proposed_span
          FROM buckets w
          LEFT JOIN LATERAL (
            SELECT GREATEST(w.start_day,make_date(w.year,COALESCE(w.month,1),1)) AS first_day,
                   (make_date(w.year,COALESCE(w.month,1),1)
                       + CASE WHEN w.month IS NULL THEN interval '1 year' ELSE interval '1 month' END)::date-1 AS last_assigned_day
          ) slot ON w.year IS NOT NULL
        ), shapes AS (
          SELECT w.*,
                 CASE WHEN w.month IS NULL AND date_trunc('month',upper(w.frozen_span)-1)=date_trunc('month',upper(w.proposed_span)-1)
                   THEN daterange(GREATEST(lower(w.frozen_span),date_trunc('month',upper(w.frozen_span)-1)::date),
                                  GREATEST(upper(w.frozen_span),upper(w.proposed_span)),'[)') END AS stable_tail
          FROM spans w
        ), evaluated AS MATERIALIZED (
          SELECT w.*,COALESCE(prior.credits,'[]') AS prior_credits,COALESCE(prior.unknown,false) AS prior_unknown,
                 prior.present AS has_prior,
                 prior.present AND prior.unknown AS uncertain_prior,
                 NOT prior.present AND NOT (w.statement_span && w.proposed_span) AS withdrawn,
                 ((COALESCE(prior.may_change,false) OR CASE WHEN w.span_unknown THEN w.statement_span && w.possible_span
                    ELSE w.frozen_span<>w.proposed_span AND (w.statement_span && w.frozen_span OR w.statement_span && w.proposed_span)
                      AND NOT (NOT isempty(w.frozen_span) AND NOT isempty(w.proposed_span)
                          AND w.statement_span @> w.frozen_span AND w.statement_span @> w.proposed_span)
                      AND NOT COALESCE(w.statement_span @> w.stable_tail OR NOT (w.statement_span && w.stable_tail),false) END)
                  AND NOT (w.span_unknown AND NOT prior.present AND NOT isempty(w.proposed_span)
                      AND w.statement_span @> w.possible_span AND
                        (COALESCE((w.frozen->>'amount')::numeric,0)<>0 OR COALESCE((w.frozen->>'combined_amount')::numeric,0)<>0
                         OR COALESCE((w.frozen->>'unallocated_amount')::numeric,0)<>0
                         OR (w.frozen IS NULL AND w.retained_keys=1 AND COALESCE(w.total,0)<>0)))) AS may_change
          FROM shapes w
          LEFT JOIN LATERAL (
            SELECT jsonb_agg(jsonb_build_array(s.period_start,s.period_end,
                       COALESCE(k.value->>'amount','0'),COALESCE(k.value->>'combined_amount','0'),
                       COALESCE(k.value->>'unallocated_amount','0'),k.value IS NOT NULL))
                     FILTER (WHERE jsonb_typeof(v.buckets)='array') AS credits,
                   count(*)>0 AS present,
                   bool_or(jsonb_typeof(v.buckets) IS DISTINCT FROM 'array' OR NOT COALESCE(chronology.certain,false)
                       OR (w.scoped AND w.scope_id IS NOT NULL AND source_binding.created_at<>s.created_at)) AS unknown,
                   bool_or(CASE WHEN w.span_unknown THEN v.span && w.possible_span
                       ELSE w.frozen_span<>w.proposed_span AND (v.span && w.frozen_span OR v.span && w.proposed_span)
                         AND NOT (NOT isempty(w.frozen_span) AND NOT isempty(w.proposed_span)
                             AND v.span @> w.frozen_span AND v.span @> w.proposed_span)
                         AND NOT COALESCE(v.span @> w.stable_tail OR NOT (v.span && w.stable_tail),false) END) AS may_change
            FROM public.settlement_run s
            LEFT JOIN public.settlement_run successor ON successor.organization_id=org AND successor.id=s.superseded_by_id
            LEFT JOIN public.accounting_scope_binding source_binding ON source_binding.organization_id=org
              AND source_binding.settlement_run_id=s.id AND source_binding.created_at<=w.finalized_at
            LEFT JOIN LATERAL (
              SELECT (a.payload_diff->>'superseded_after_lock_at')::timestamptz AS effective_at
              FROM public.audit_event a
              WHERE s.superseded_by_id IS NOT NULL AND a.organization_id=org AND a.entity_type='settlement_run'
                AND a.entity_id=s.id AND a.action='settlement.superseded'
                AND a.payload_diff->>'superseded_by_id'=s.superseded_by_id::text
              ORDER BY a.occurred_at,a.id LIMIT 1
            ) superseded ON true
            CROSS JOIN LATERAL (
              SELECT s.finalized_at<w.finalized_at AND
                        (s.superseded_by_id IS NULL OR COALESCE(superseded.effective_at,successor.created_at)>w.finalized_at)
                       AS certain,
                     COALESCE(superseded.effective_at,successor.finalized_at)<w.finalized_at AS ended_before
            ) chronology
            CROSS JOIN LATERAL (SELECT s.snapshot_payload->'inputs'->(w.prefix||'advance_payment_credits') AS buckets,
                                       daterange(s.period_start,s.period_end,'[]') AS span) v
            LEFT JOIN LATERAL (
              SELECT value FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.buckets)='array' THEN v.buckets ELSE '[]' END)
              WHERE (value->>'year')::integer=w.year AND (value->>'month')::integer IS NOT DISTINCT FROM w.month
            ) k ON true
            WHERE s.organization_id=org AND s.lease_agreement_id=lease AND s.run_type='BK_MIETER' AND s.status='finalized'
              AND s.id<>w.id AND (s.finalized_at<=w.finalized_at OR s.finalized_at IS NULL OR w.finalized_at IS NULL)
              AND NOT COALESCE(chronology.ended_before,false)
              AND s.snapshot_payload->'inputs'->>(w.prefix||'advance_payments_source')='DERIVED'
              AND (NOT w.scoped OR w.scope_id IS NULL OR w.scope_unknown OR source_binding.scope_id=w.scope_id)
              AND w.year BETWEEN extract(year FROM s.period_start) AND extract(year FROM s.period_end)
              AND (NOT (v.span && w.statement_span) OR (NOT w.scoped AND v.span=w.statement_span))
              AND (w.month IS NULL OR v.span && w.possible_span OR k.value IS NOT NULL)
          ) prior ON w.year IS NOT NULL
        ), relevant AS MATERIALIZED (
          -- If only a legacy total survives, unchanged keys corroborate the old total when another key may change.
          -- With no retained key, zero and no earlier window establish that there was no credit to reallocate.
          SELECT w.* FROM evaluated w
          WHERE w.may_change OR (w.frozen IS NULL AND (
            EXISTS(SELECT 1 FROM evaluated e WHERE e.number=w.number AND e.kind=w.kind AND e.scoped=w.scoped AND e.may_change)
            OR (w.year IS NULL AND w.retained_keys=0 AND (w.total IS DISTINCT FROM 0 OR EXISTS(
              SELECT 1 FROM public.settlement_run s WHERE s.organization_id=org AND s.lease_agreement_id=lease
                AND s.id<>w.id AND s.status='finalized' AND s.run_type='BK_MIETER'
                AND (s.finalized_at<=w.finalized_at OR s.finalized_at IS NULL OR w.finalized_at IS NULL)
                AND s.period_start<=make_date(extract(year FROM w.period_end)::integer,12,31)
                AND s.period_end>=make_date(extract(year FROM w.period_start)::integer,1,1)
                AND s.snapshot_payload->'inputs'->>(w.prefix||'advance_payments_source')='DERIVED'
            )))
          ))
        ), selected AS (
          SELECT w.* FROM relevant w WHERE proof_window IS NULL
          UNION ALL
          -- Only the requested statement can supply a compatibility witness. A whole occupied assignment
          -- without an earlier contribution credits the booked total in full, independent of its attribution.
          SELECT w.* FROM evaluated w JOIN (
            SELECT number,row_number() OVER (ORDER BY number) AS output_number FROM (SELECT DISTINCT number FROM relevant) runs
          ) target_window ON target_window.number=w.number AND target_window.output_number=proof_window
          WHERE w.minor=5 AND NOT w.may_change AND w.frozen IS NOT NULL AND NOT w.has_prior AND w.finalized_at IS NOT NULL
            AND NOT w.span_unknown AND NOT isempty(w.frozen_span) AND w.statement_span @> w.frozen_span
            AND (NOT w.scoped AND 'all:attributed'=ANY(formats) OR w.scoped AND
                 formats && ARRAY['scoped:gross','scoped:signed','scoped:attributed'])
        ), evidence AS MATERIALIZED (
          SELECT w.*,history.bookings,history.unknown AS booking_unknown,history.mode_unknown,
                 history.gross,history.net
          FROM selected w
          LEFT JOIN LATERAL (
          SELECT jsonb_agg(jsonb_build_array(q.direction,q.mode,q.amount::text)) FILTER (WHERE proof_window IS NULL) AS bookings,
                 bool_or(q.unknown) AS unknown,bool_or(q.mode_unknown) AS mode_unknown,
                 sum(q.amount) FILTER (WHERE proof_window IS NOT NULL) AS gross,
                 sum(CASE WHEN q.direction='OUT' THEN -q.amount ELSE q.amount END)
                   FILTER (WHERE proof_window IS NOT NULL) AS net
          FROM (
            SELECT p.direction,m.category AS mode,sum(p.amount) AS amount,
                   bool_or(p.booked_at IS NULL OR p.booked_at=w.finalized_at
                      OR (p.reversed_by_id IS NOT NULL AND reversal.booked_at IS NULL
                          AND (reversal_audit.occurred_at IS NULL OR reversal_audit.occurred_at<=w.finalized_at))
                      OR reversal.booked_at=w.finalized_at
                      OR (w.scoped AND w.scope_id IS NOT NULL AND (w.scope_unknown OR b.created_at<>p.created_at))) AS unknown,
                   bool_or((modes.audited IS DISTINCT FROM modes.inferred AND modes.audited IS NOT NULL
                          AND (w.scope_unknown OR (b.id IS NOT NULL AND b.created_at<>p.created_at)))
                      OR (w.span_unknown AND m.category='unallocated'
                          AND (modes.audited IS NULL OR b.scope_id IS DISTINCT FROM w.scope_id))) AS mode_unknown
            FROM public.payment p
            LEFT JOIN public.payment reversal ON reversal.organization_id=org AND reversal.id=p.reversed_by_id
            LEFT JOIN public.accounting_scope_binding b ON b.organization_id=org AND b.payment_id=p.id
              AND b.created_at<=w.finalized_at
            LEFT JOIN LATERAL (
              SELECT a.occurred_at AS booked,
                CASE WHEN proof_window IS NULL AND w.kind='NK_VORAUSZAHLUNG'
                     AND jsonb_typeof(a.payload_diff->'assigned_advance_modes')='array'
                     THEN a.payload_diff->'assigned_advance_modes' END AS value
              FROM public.audit_event a
              WHERE a.organization_id=org AND a.entity_type='payment' AND a.entity_id=p.id AND a.action='payment.booked'
              ORDER BY a.occurred_at,a.id LIMIT 1
            ) audited ON true
            LEFT JOIN LATERAL (
              SELECT a.occurred_at FROM public.audit_event a
              WHERE reversal.id IS NOT NULL AND reversal.booked_at IS NULL AND a.organization_id=org
                AND a.entity_type='payment' AND a.entity_id=p.id AND a.action='payment.reversed'
                AND a.payload_diff->>'reversed_by_id'=reversal.id::text
              ORDER BY a.occurred_at,a.id LIMIT 1
            ) reversal_audit ON true
            LEFT JOIN LATERAL (
              -- The same occupied assignment and effective rate history used for a booking without an audit mode.
              SELECT GREATEST(w.start_day,make_date(w.year,COALESCE(w.month,1),1)) AS first_day,
                     LEAST(w.end_day,(make_date(w.year,COALESCE(w.month,1),1)
                         + CASE WHEN w.month IS NULL THEN interval '1 year' ELSE interval '1 month' END)::date-1) AS last_day
            ) span ON proof_window IS NULL AND w.kind='NK_VORAUSZAHLUNG' AND p.booked_at IS NOT NULL
            LEFT JOIN LATERAL (
              SELECT jsonb_agg(DISTINCT modes.value) AS value FROM (
                SELECT COALESCE((SELECT jsonb_build_array(h.advance_mode) FROM public.lease_rent_change h
                    WHERE h.organization_id=org AND h.lease_agreement_id=lease AND h.created_at<=p.booked_at
                      AND h.valid_from<=span.first_day ORDER BY h.valid_from DESC,h.id LIMIT 1),
                    jsonb_build_array(target.advance_mode))->>0 AS value
                UNION ALL
                SELECT h.advance_mode FROM public.lease_rent_change h
                  WHERE h.organization_id=org AND h.lease_agreement_id=lease AND h.created_at<=p.booked_at
                    AND h.valid_from>span.first_day AND h.valid_from<=span.last_day
              ) modes
              WHERE span.first_day<=span.last_day
            ) inferred ON span.first_day IS NOT NULL
            CROSS JOIN LATERAL (
              SELECT CASE WHEN audited.value='["COMBINED"]'::jsonb THEN 'combined'
                          WHEN audited.value ? 'COMBINED' THEN 'unallocated'
                          WHEN audited.value IS NOT NULL THEN 'operating' END AS audited,
                     CASE WHEN inferred.value='["COMBINED"]'::jsonb THEN 'combined'
                          WHEN inferred.value ? 'COMBINED' THEN 'unallocated' ELSE 'operating' END AS inferred
            ) modes
            CROSS JOIN LATERAL (
              SELECT CASE WHEN b.scope_id IS NOT DISTINCT FROM w.scope_id
                          THEN COALESCE(modes.audited,modes.inferred) ELSE modes.inferred END AS category
            ) m
            WHERE p.organization_id=org AND p.lease_agreement_id=lease AND p.payment_type=w.kind
              AND p.period_year=w.year AND p.period_month IS NOT DISTINCT FROM w.month
              AND p.status='booked' AND p.reverses_id IS NULL
              AND (NOT w.scoped OR w.scope_id IS NULL OR w.scope_unknown OR b.scope_id=w.scope_id)
              -- The transaction-start audit timestamps can rule out earlier acts, but cannot prove they had happened.
              AND (p.booked_at<=w.finalized_at OR (p.booked_at IS NULL AND GREATEST(p.created_at,audited.booked)<=w.finalized_at))
              AND (reversal.booked_at IS NULL OR reversal.booked_at>=w.finalized_at)
            GROUP BY p.direction,m.category
          ) q
          ) history ON w.year IS NOT NULL AND NOT w.uncertain_prior AND (w.frozen IS NULL OR NOT w.withdrawn)
        ), incompatible AS (
          SELECT array_agg(DISTINCT candidate.key ORDER BY candidate.key) AS keys
          FROM evidence w
          CROSS JOIN LATERAL (SELECT (w.frozen->>'amount')::numeric AS amount,
            COALESCE((w.frozen->>'combined_amount')::numeric,0) AS combined,
            COALESCE((w.frozen->>'unallocated_amount')::numeric,0) AS unallocated) frozen
          CROSS JOIN LATERAL (VALUES
            ('scoped:gross',w.scoped AND (frozen.amount<>COALESCE(w.gross,0) OR frozen.combined<>0 OR frozen.unallocated<>0)),
            ('scoped:signed',w.scoped AND (frozen.amount<>COALESCE(w.net,0) OR frozen.combined<>0 OR frozen.unallocated<>0)),
            (CASE WHEN w.scoped THEN 'scoped:attributed' ELSE 'all:attributed' END,
                frozen.amount<>COALESCE(w.net,0))
          ) candidate(key,contradicted)
          WHERE proof_window IS NOT NULL AND NOT COALESCE(w.booking_unknown,false)
            AND candidate.contradicted AND candidate.key=ANY(formats)
        )
        SELECT dense_rank() OVER (ORDER BY w.number),w.period_start,w.period_end,w.kind,w.start_day,w.end_day,w.year,w.month,
               CASE WHEN w.frozen IS NOT NULL THEN jsonb_build_array(w.frozen->>'amount',
                    COALESCE(w.frozen->>'combined_amount','0'),COALESCE(w.frozen->>'unallocated_amount','0')) END,
               CASE WHEN w.frozen IS NULL THEN w.total END,
               COALESCE(w.bookings,'[]'),CASE WHEN w.prior_unknown THEN '[]' ELSE w.prior_credits END,
               w.finalized_at IS NULL OR COALESCE(w.booking_unknown,false)
                 OR (w.year IS NULL AND w.retained_keys=0),w.prior_unknown,w.span_unknown,w.withdrawn,w.minor,w.scoped,
               w.attribution_recorded,COALESCE(w.mode_unknown,false),NULL::text[]
        FROM evidence w WHERE proof_window IS NULL
        UNION ALL
        SELECT proof_window,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,keys
        FROM incompatible WHERE keys IS NOT NULL;
    END $$;

    REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION {SIGNATURE} TO app_rw;
    """)


def downgrade() -> None:
    op.execute(f'DROP FUNCTION {SIGNATURE}')
