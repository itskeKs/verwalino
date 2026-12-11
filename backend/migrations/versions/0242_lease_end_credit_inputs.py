"""Read the credit inputs needed to guard lease end edits across scopes (#977).

Revision ID: 0242
Revises: 0241
"""

from alembic import op

revision = '0242'
down_revision = '0241'
branch_labels = None
depends_on = None

SIGNATURE = 'public.lease_end_credit_inputs(uuid,uuid,date)'


def upgrade() -> None:
    op.execute(f"""
    CREATE FUNCTION public.lease_end_credit_inputs(org uuid,lease uuid,last_day date)
      RETURNS TABLE(window_number bigint,window_start date,window_end date,payment_type varchar,lease_start date,lease_end date,
                    period_year integer,period_month integer,credit jsonb,legacy_total numeric,
                    bookings jsonb,prior_credits jsonb,incomplete boolean,prior_incomplete boolean,span_incomplete boolean)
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
        WITH windows AS (
          SELECT row_number() OVER (ORDER BY r.period_start,r.period_end,r.id,component.kind) AS number,
            r.id,r.period_start,r.period_end,r.finalized_at,b.scope_id,component.kind,component.prefix,
            r.snapshot_payload->'inputs'->(component.prefix||'advance_payment_credits') AS credits,
            NULLIF(r.snapshot_payload->'result'->>(component.prefix||'advance_payments_total'),'')::numeric AS total,
            COALESCE(NULLIF(span.record->>'from','')::date,target.valid_from) AS start_day,
            NULLIF(span.record->>'to','')::date AS end_day,
            NULLIF(span.record->>'from','') IS NULL OR NOT COALESCE(span.record ? 'to',false) AS span_unknown
          FROM public.settlement_run r
          LEFT JOIN public.accounting_scope_binding b ON b.organization_id=org AND b.settlement_run_id=r.id
            AND b.created_at<=r.finalized_at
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
        ), buckets AS (
          SELECT w.*, (k.value->>'year')::integer AS year,(k.value->>'month')::integer AS month,k.value AS frozen
          FROM windows w
          CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(w.credits)='array' THEN w.credits ELSE '[]' END) AS k(value)
          UNION ALL
          SELECT w.*,p.period_year::integer,p.period_month::integer,NULL::jsonb
          FROM windows w
          JOIN LATERAL (
            SELECT DISTINCT a.period_year,a.period_month FROM public.payment a
            WHERE a.organization_id=org AND a.lease_agreement_id=lease AND a.payment_type=w.kind AND a.status='booked'
              AND a.period_year BETWEEN extract(year FROM w.period_start) AND extract(year FROM w.period_end)
              AND (a.period_month IS NULL OR (a.period_year,a.period_month) BETWEEN
                  (extract(year FROM w.period_start),extract(month FROM w.period_start)) AND
                  (extract(year FROM w.period_end),extract(month FROM w.period_end)))
          ) p ON true
          WHERE jsonb_typeof(w.credits) IS DISTINCT FROM 'array'
          UNION ALL
          SELECT w.*,NULL::integer,NULL::integer,NULL::jsonb
          FROM windows w WHERE jsonb_typeof(w.credits) IS DISTINCT FROM 'array'
        )
        SELECT w.number,w.period_start,w.period_end,w.kind,w.start_day,w.end_day,w.year,w.month,
               CASE WHEN w.frozen IS NOT NULL THEN jsonb_build_array(w.frozen->>'amount',
                    COALESCE(w.frozen->>'combined_amount','0'),COALESCE(w.frozen->>'unallocated_amount','0')) END,
               CASE WHEN w.frozen IS NULL THEN w.total END,
               COALESCE(history.bookings,'[]'),COALESCE(prior.credits,'[]'),
               w.finalized_at IS NULL OR COALESCE(history.unknown,false),COALESCE(prior.unknown,false),w.span_unknown
        FROM buckets w
        LEFT JOIN LATERAL (
          SELECT jsonb_agg(jsonb_build_array(q.direction,q.mode,q.amount::text)) AS bookings,bool_or(q.unknown) AS unknown
          FROM (
            SELECT p.direction,m.category AS mode,sum(p.amount) AS amount,
                   bool_or(timing.booked IS NULL OR (p.reversed_by_id IS NOT NULL AND timing.reversed IS NULL)) AS unknown
            FROM public.payment p
            LEFT JOIN public.payment reversal ON reversal.organization_id=org AND reversal.id=p.reversed_by_id
            LEFT JOIN public.accounting_scope_binding b ON b.organization_id=org AND b.payment_id=p.id
              AND b.created_at<=w.finalized_at
            LEFT JOIN LATERAL (
              SELECT a.occurred_at AS booked,
                CASE WHEN w.kind='NK_VORAUSZAHLUNG' AND b.scope_id IS NOT DISTINCT FROM w.scope_id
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
            CROSS JOIN LATERAL (SELECT COALESCE(p.booked_at,audited.booked) AS booked,
              COALESCE(reversal.booked_at,reversal_audit.occurred_at) AS reversed) timing
            LEFT JOIN LATERAL (
              -- The same occupied assignment and effective rate history used for a booking without an audit mode.
              SELECT GREATEST(w.start_day,make_date(w.year,COALESCE(w.month,1),1)) AS first_day,
                     LEAST(w.end_day,(make_date(w.year,COALESCE(w.month,1),1)
                         + CASE WHEN w.month IS NULL THEN interval '1 year' ELSE interval '1 month' END)::date-1) AS last_day
            ) span ON audited.value IS NULL AND w.kind='NK_VORAUSZAHLUNG' AND timing.booked IS NOT NULL
            LEFT JOIN LATERAL (
              SELECT jsonb_agg(DISTINCT modes.value) AS value FROM (
                SELECT COALESCE((SELECT jsonb_build_array(h.advance_mode) FROM public.lease_rent_change h
                    WHERE h.organization_id=org AND h.lease_agreement_id=lease AND h.created_at<=timing.booked
                      AND h.valid_from<=span.first_day ORDER BY h.valid_from DESC,h.id LIMIT 1),
                    jsonb_build_array(target.advance_mode))->>0 AS value
                UNION ALL
                SELECT h.advance_mode FROM public.lease_rent_change h
                  WHERE h.organization_id=org AND h.lease_agreement_id=lease AND h.created_at<=timing.booked
                    AND h.valid_from>span.first_day AND h.valid_from<=span.last_day
              ) modes
              WHERE span.first_day<=span.last_day
            ) inferred ON span.first_day IS NOT NULL
            CROSS JOIN LATERAL (
              SELECT CASE WHEN COALESCE(audited.value,inferred.value)='["COMBINED"]'::jsonb THEN 'combined'
                          WHEN COALESCE(audited.value,inferred.value) ? 'COMBINED' THEN 'unallocated'
                          ELSE 'operating' END AS category
            ) m
            WHERE p.organization_id=org AND p.lease_agreement_id=lease AND p.payment_type=w.kind
              AND p.period_year=w.year AND p.period_month IS NOT DISTINCT FROM w.month
              AND p.status='booked' AND p.reverses_id IS NULL
              AND (timing.booked<=w.finalized_at OR (timing.booked IS NULL AND p.created_at<=w.finalized_at))
              AND (timing.reversed IS NULL OR timing.reversed>w.finalized_at)
            GROUP BY p.direction,m.category
          ) q
        ) history ON w.year IS NOT NULL
        LEFT JOIN LATERAL (
          SELECT jsonb_agg(jsonb_build_array(s.period_start,s.period_end,
                     COALESCE(k.value->>'amount','0'),COALESCE(k.value->>'combined_amount','0'),
                     COALESCE(k.value->>'unallocated_amount','0')))
                   FILTER (WHERE jsonb_typeof(v.buckets)='array') AS credits,
                 bool_or(jsonb_typeof(v.buckets) IS DISTINCT FROM 'array' OR s.finalized_at=w.finalized_at) AS unknown
          FROM public.settlement_run s
          LEFT JOIN public.settlement_run successor ON successor.organization_id=org AND successor.id=s.superseded_by_id
          CROSS JOIN LATERAL (SELECT s.snapshot_payload->'inputs'->(w.prefix||'advance_payment_credits') AS buckets) v
          LEFT JOIN LATERAL (
            SELECT value FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.buckets)='array' THEN v.buckets ELSE '[]' END)
            WHERE (value->>'year')::integer=w.year AND (value->>'month')::integer IS NOT DISTINCT FROM w.month
          ) k ON true
          WHERE s.organization_id=org AND s.lease_agreement_id=lease AND s.run_type='BK_MIETER' AND s.status='finalized'
            AND s.id<>w.id AND s.finalized_at<=w.finalized_at AND (successor.id IS NULL OR successor.created_at>w.finalized_at)
            AND s.snapshot_payload->'inputs'->>(w.prefix||'advance_payments_source')='DERIVED'
            AND w.year BETWEEN extract(year FROM s.period_start) AND extract(year FROM s.period_end)
            AND (s.period_end<w.period_start OR s.period_start>w.period_end OR
                 (s.period_start,s.period_end)=(w.period_start,w.period_end))
            AND (w.month IS NULL OR (w.year,w.month) BETWEEN
                 (extract(year FROM s.period_start),extract(month FROM s.period_start)) AND
                 (extract(year FROM s.period_end),extract(month FROM s.period_end)) OR k.value IS NOT NULL)
        ) prior ON w.year IS NOT NULL
        WHERE w.frozen IS NULL OR w.span_unknown OR CASE WHEN w.month IS NULL THEN make_date(w.year,12,31)
              ELSE (make_date(w.year,w.month,1)+interval '1 month')::date-1 END
              > LEAST(COALESCE(w.end_day,last_day),last_day);
    END $$;

    REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION {SIGNATURE} TO app_rw;
    """)


def downgrade() -> None:
    op.execute(f'DROP FUNCTION {SIGNATURE}')
