"""Cap a split payer's manual reserve contribution by what the corrected ledger leaves (issue #463).

An owner whose Hausgeld-Soll is covered by two bookings, ``HAUSGELD_VORSCHUSS`` for the costs and
``RUECKLAGENANTEIL`` for the reserve, is credited by the ledger with ``R_c + min(share(H), planned reserve - R_c)
+ (R - R_c)`` (#447, owner decision A): the separate reserve payment fills her planned reserve share first, and
only what is left of that share may come from her Hausgeld. ``reserve_contribution_headroom`` (0149), which bounds
a manual ``CONTRIBUTION`` entry of a unit, did not know this. It measured the reserve share of the unit's Hausgeld
(``booked``) against what is already credited (``credited``: assigned or automatic shares plus earlier manual
entries). A payment booked before the plan whose reserve part the manager assigned by hand (``credited`` below the
plan share, even zero) therefore still allowed the difference as a manual entry, which counted the same euros twice
again although the ledger corrects the automatic share.

The revision keeps the function and its two aggregates and limits ``booked`` per payer and unit for a payer
with ``R_c > 0`` in the run's own plan (the one finalized plan of exactly the run's period, as the ledger takes
it): her Hausgeld part, assigned shares plus manual entries, may not exceed ``planned reserve - R_c``. The room that is
left, ``max(0, planned - R_c - credited shares)``, is distributed to her units by the plan's cell weights and caps
``booked`` at ``credited + room``. ``R_c = min(max(R, 0), max(Soll - H, 0))`` uses the payer's net cash by value
date in the run's period (receipts minus refunds, Storno rows included) and her Soll from the plan's frozen
owner lines. A payer without such a Soll, without reserve cash, with ``R_c = 0``, or a run without a plan of exactly
its period keeps the uncapped headroom, exactly as the ledger makes no correction there. Nothing else changes:
the signature, the volatility, the privileges, the guard trigger and the two callers (the service and the guard)
stay, and no row is read or written that the function did not read before.

``upgrade()`` and ``downgrade()`` replace the two aggregates of the stored function text, as 0190 did for the
ownership correction, and refuse to run when the text is not the one this chain produced. The function holds no data,
so nothing can be lost; ``downgrade()`` restores the body of 0149 as patched by 0190.

Revision ID: 0222
Revises: 0221
Create Date: 2026-11-29
"""
from alembic import op
from sqlalchemy import text

revision = '0222'
down_revision = '0221'
branch_labels = None
depends_on = None

SIGNATURE = 'public.reserve_contribution_headroom(uuid,uuid,uuid)'

# The two aggregates of the stored body: the plan share of the unit's Hausgeld and what is credited to it.
BEFORE = """      ), totals AS (SELECT
        COALESCE((SELECT sum(s.amount) FROM movements p CROSS JOIN LATERAL
          public.reserve_unit_cash(p.signed,p.units,p.planned,p.owners) s
          WHERE s.unit_id=unit::text),0) booked,
        COALESCE((SELECT sum(s.amount) FROM movements p CROSS JOIN LATERAL public.reserve_unit_cash(
          COALESCE(p.assigned,p.signed),p.units,p.planned,
          CASE WHEN p.assigned IS NOT NULL THEN p.reserve_owners ELSE p.owners END) s WHERE s.unit_id=unit::text),0)"""

AFTER = """      ), shares AS (
        SELECT p.owner_profile_id::text payer,s.unit_id,s.amount booked,NULL::numeric credited
        FROM movements p CROSS JOIN LATERAL public.reserve_unit_cash(p.signed,p.units,p.planned,p.owners) s
        UNION ALL
        SELECT p.owner_profile_id::text,s.unit_id,NULL,s.amount
        FROM movements p CROSS JOIN LATERAL public.reserve_unit_cash(
          COALESCE(p.assigned,p.signed),p.units,p.planned,
          CASE WHEN p.assigned IS NOT NULL THEN p.reserve_owners ELSE p.owners END) s
      ), per_payer AS (
        SELECT payer,unit_id,COALESCE(sum(booked),0) booked,COALESCE(sum(credited),0) credited
        FROM shares GROUP BY payer,unit_id
      ), run_plan AS (
        SELECT s.snapshot_payload,s.reserve_contribution_total,s.period_start
        FROM parent r JOIN public.economic_plan s ON s.organization_id=org
          AND s.id=public.reserve_cash_plan(org,r.property_id,r.period_start,r.period_end,r.economic_plan_id,r.period_end)
        WHERE s.period_start=r.period_start AND s.period_end=r.period_end
      ), plan_payers AS (
        SELECT a.payer,a.soll,COALESCE(g.planned,0) planned,g.units,g.cells,g.shares
        FROM (SELECT o->>'owner_profile_id' payer,sum((o->>'annual_advance')::numeric) soll
            FROM run_plan s CROSS JOIN LATERAL jsonb_array_elements(s.snapshot_payload->'result'->'owners') o
            GROUP BY 1) a
          LEFT JOIN (SELECT cell->>'owner_profile_id' payer,sum((cell->>'amount')::numeric) planned,
              array_agg(DISTINCT cell->>'unit_id') units,jsonb_agg(cell) cells,
              jsonb_agg(jsonb_build_object('unit_id',cell->>'unit_id','annual_advance',cell->>'amount')) shares
            FROM run_plan s CROSS JOIN LATERAL jsonb_array_elements(
              public.reserve_plan_cells(s.snapshot_payload,s.reserve_contribution_total,s.period_start)) cell
            GROUP BY 1) g ON g.payer=a.payer
        WHERE a.soll>0
      ), payer_cash AS (
        SELECT p.owner_profile_id::text payer,
          COALESCE(sum(CASE WHEN p.direction='IN' THEN p.amount ELSE -p.amount END)
            FILTER (WHERE p.payment_type='HAUSGELD_VORSCHUSS'),0) hausgeld,
          COALESCE(sum(CASE WHEN p.direction='IN' THEN p.amount ELSE -p.amount END)
            FILTER (WHERE p.payment_type='RUECKLAGENANTEIL'),0) reserve
        FROM public.payment p CROSS JOIN parent r
        WHERE p.organization_id=org AND p.property_id=r.property_id AND p.status='booked' AND p.cancelled_at IS NULL
          AND p.value_date BETWEEN r.period_start AND r.period_end
          AND p.payment_type IN ('HAUSGELD_VORSCHUSS','RUECKLAGENANTEIL')
        GROUP BY 1
      ), split_payers AS (
        SELECT o.payer,o.units,o.cells,o.shares,
          GREATEST(0,o.planned-LEAST(GREATEST(c.reserve,0),GREATEST(o.soll-c.hausgeld,0))
            -COALESCE((SELECT sum(d.credited) FROM per_payer d WHERE d.payer=o.payer),0)) room
        FROM plan_payers o JOIN payer_cash c ON c.payer=o.payer
        WHERE LEAST(GREATEST(c.reserve,0),GREATEST(o.soll-c.hausgeld,0))>0
      ), payer_room AS (
        SELECT s.payer,r.unit_id,r.amount room
        FROM split_payers s CROSS JOIN LATERAL public.reserve_unit_cash(s.room,s.units,s.cells,s.shares) r
      ), limited AS (
        SELECT b.unit_id,b.credited,
          CASE WHEN r.room IS NULL THEN b.booked ELSE LEAST(b.booked,b.credited+r.room) END booked
        FROM per_payer b LEFT JOIN payer_room r ON r.payer=b.payer AND r.unit_id=b.unit_id
      ), totals AS (SELECT
        COALESCE((SELECT sum(booked) FROM limited WHERE unit_id=unit::text),0) booked,
        COALESCE((SELECT sum(credited) FROM limited WHERE unit_id=unit::text),0)"""


def patch_function(reverse=False):
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{SIGNATURE}'::regprocedure)"))
    old, new = (AFTER, BEFORE) if reverse else (BEFORE, AFTER)
    assert definition.count(old) == 1, SIGNATURE
    # CREATE OR REPLACE keeps the owner, the privileges and the attributes of the function.
    op.execute(definition.replace(old, new))


def upgrade():
    patch_function()


def downgrade():
    patch_function(reverse=True)
