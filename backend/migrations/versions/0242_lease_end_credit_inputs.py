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
      RETURNS TABLE(window_start date,window_end date,payment_type varchar,
                    period_year smallint,period_month smallint,amount numeric)
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    BEGIN
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR NOT COALESCE(public.scope_actor_role(org) IN ('OWNER_ADMIN','CLERK'),false) THEN
        RETURN;
      END IF;
      IF NOT EXISTS (
        SELECT 1 FROM public.lease_agreement l
        CROSS JOIN LATERAL (SELECT jsonb_build_object('organization_id',l.organization_id,'id',l.id,
            'unit_id',l.unit_id,'tenant_profile_id',l.tenant_profile_id) AS source) ctx
        WHERE l.organization_id=org AND l.id=lease AND l.valid_from<=last_day
          AND public.property_history_row_access(org,'lease_agreement',ctx.source,'read')
          AND public.property_history_row_access(org,'lease_agreement',ctx.source,'prepare')
      ) THEN
        RETURN;
      END IF;

      RETURN QUERY
        WITH windows AS (
          SELECT DISTINCT r.period_start,r.period_end,component.kind
          FROM public.settlement_run r
          CROSS JOIN LATERAL (VALUES
            ('NK_VORAUSZAHLUNG'::varchar,r.advance_payments_source),
            ('HK_VORAUSZAHLUNG'::varchar,r.heating_advance_payments_source)
          ) AS component(kind,source)
          WHERE r.organization_id=org AND r.lease_agreement_id=lease AND r.run_type='BK_MIETER'
            AND r.status='finalized' AND r.superseded_by_id IS NULL AND r.period_end>last_day
            AND component.source='DERIVED'
        )
        SELECT w.period_start,w.period_end,w.kind,b.year,b.month,b.net
        FROM windows w
        JOIN LATERAL (
          SELECT p.period_year AS year,p.period_month AS month,
                 sum(CASE WHEN p.direction='IN' THEN p.amount ELSE -p.amount END) AS net
          FROM public.payment p
          WHERE p.organization_id=org AND p.lease_agreement_id=lease AND p.payment_type=w.kind
            AND p.status='booked' AND p.reversed_by_id IS NULL AND p.reverses_id IS NULL
            AND p.period_year BETWEEN extract(year FROM w.period_start) AND extract(year FROM w.period_end)
          GROUP BY p.period_year,p.period_month
          HAVING sum(CASE WHEN p.direction='IN' THEN p.amount ELSE -p.amount END)<>0
        ) b ON true;
    END $$;

    REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION {SIGNATURE} TO app_rw;
    """)


def downgrade() -> None:
    op.execute(f'DROP FUNCTION {SIGNATURE}')
