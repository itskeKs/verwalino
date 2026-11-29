"""The advance credit of a statement takes the frozen credits of the lease's finalized statements in every scope into account (issue #805).

Since #805 a Nebenkosten statement credits the advances of the lease whichever accounting scope's account received them.
A statement of one scope therefore shares each advance with the statements of the other scopes, and the credit it gives
is only right against what those statements froze. Row security (0010, 0034) shows a session the finalized runs of the
selected scope only, so a run bound to another scope never reached the substitution of the statement being computed:
a refund after the other scope finalized, a lease end shortened after it and two statements of identical bounds in two
scopes (which 0182 allows) credited the same advance twice.

``lease_frozen_advance_credits(org, leases, advance_type, from_day, to_day)`` is the one reader of what the finalized
statements of the leases credited, for the visible runs and the others alike. It answers, per lease and finalized,
active (not superseded) tenant statement of the organization whose period shares a calendar year with
``from_day``..``to_day`` and whose advance of ``advance_type`` (``NK_VORAUSZAHLUNG`` or ``HK_VORAUSZAHLUNG``) was
derived, one row: the period, the frozen credit per assigned year and month (``credits``: year, month, amount,
combined and unallocated amount, as the snapshot froze them) and, for a snapshot that froze no breakdown, the lease end
and the total it froze. It returns no run id, scope, statement result, cost position, tenant or text, so a caller
without a grant for the scope of a run can neither name nor open it, and learns only the figures a credit has to be
reconciled with.

It answers only where the statement itself is admitted: for the caller's organization and, per lease, where
``payment_computation_context_valid`` (0036) accepts the lease, which for a selected scope also asks for the caller's
live ``read`` grant, a scope whose financial inputs are all classified and a lease whose unit the scope covers. An
unknown id, a lease of another organization, a lease outside the selected scope and a caller without a grant get no
rows.

The function has the attributes of the other reach functions (definer rights, fixed search path, row security off,
EXECUTE for the runtime role only). No row is read or rewritten by the migration and no data can be lost:
``downgrade()`` drops the function.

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
    op.execute("""
    CREATE FUNCTION lease_frozen_advance_credits(org uuid,leases uuid[],advance_type varchar,from_day date,to_day date)
      RETURNS TABLE(lease_id uuid,window_start date,window_end date,credits jsonb,legacy_lease_end date,legacy_total numeric)
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE prefix text;
    BEGIN
      prefix := CASE advance_type WHEN 'NK_VORAUSZAHLUNG' THEN '' WHEN 'HK_VORAUSZAHLUNG' THEN 'heating_' END;
      IF prefix IS NULL OR from_day IS NULL OR to_day IS NULL
        OR org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN
        RETURN;
      END IF;
      RETURN QUERY
      SELECT r.lease_agreement_id, r.period_start, r.period_end,
        CASE WHEN jsonb_typeof(r.snapshot_payload->'inputs'->(prefix||'advance_payment_credits'))='array' THEN
          (SELECT COALESCE(jsonb_agg(jsonb_build_object('year',b->'year','month',b->'month','amount',b->'amount',
              'combined_amount',COALESCE(b->'combined_amount',to_jsonb('0.00'::text)),
              'unallocated_amount',COALESCE(b->'unallocated_amount',to_jsonb('0.00'::text))) ORDER BY e.ord),'[]'::jsonb)
            FROM jsonb_array_elements(r.snapshot_payload->'inputs'->(prefix||'advance_payment_credits'))
              WITH ORDINALITY AS e(b,ord))
        END,
        CASE WHEN jsonb_typeof(r.snapshot_payload->'inputs'->(prefix||'advance_payment_credits')) IS DISTINCT FROM 'array'
             AND jsonb_typeof(r.snapshot_payload->'inputs'->'lease_periods')='array' THEN
          (SELECT NULLIF(p->>'to','')::date
            FROM jsonb_array_elements(r.snapshot_payload->'inputs'->'lease_periods') AS p
            WHERE p->>'lease_agreement_id'=r.lease_agreement_id::text LIMIT 1)
        END,
        CASE WHEN jsonb_typeof(r.snapshot_payload->'inputs'->(prefix||'advance_payment_credits')) IS DISTINCT FROM 'array' THEN
          COALESCE(NULLIF(r.snapshot_payload->'result'->>(prefix||'advance_payments_total'),'')::numeric,0.00)
        END
      FROM (SELECT DISTINCT l.id FROM unnest(leases) AS l(id)
              WHERE public.payment_computation_context_valid(org,l.id,NULL)) AS admitted
        JOIN public.settlement_run r ON r.organization_id=org AND r.lease_agreement_id=admitted.id
      WHERE r.run_type='BK_MIETER' AND r.status='finalized' AND r.superseded_by_id IS NULL
        AND r.snapshot_payload->'inputs'->>(prefix||'advance_payments_source')='DERIVED'
        AND r.period_end>=make_date(date_part('year',from_day)::integer,1,1)
        AND r.period_start<=make_date(date_part('year',to_day)::integer,12,31)
      ORDER BY admitted.id,r.period_start,r.period_end,r.created_at,r.id;
    END $$;
    REVOKE ALL ON FUNCTION lease_frozen_advance_credits(uuid,uuid[],varchar,date,date) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION lease_frozen_advance_credits(uuid,uuid[],varchar,date,date) TO app_rw;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION lease_frozen_advance_credits(uuid,uuid[],varchar,date,date)")
