"""Keep the rows read through finalized statement snapshots (#1451).

Only the record deadline travels along these edges. Materialize organization-local
keys once, then read the current reader deadlines on every pass, including those
raised through older statements. Strict increases over a finite set of deadlines
and first insertions of units are the only changes counted towards another pass.
"""
from alembic import op
from sqlalchemy import text

revision = '0248'
down_revision = '0247'
branch_labels = None
depends_on = None

SIGNATURE = 'public.organization_retention_plan(uuid)'
BEFORE = """      LOOP
        changes:=0;
"""
UUID_PATTERN = '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'

# A credit has no amount filter. A refund reads only the Storno, never the
# periods in charged_by. A late booking prints either sign of nonzero cash.
# entries_payload writes fixed-point strings. Test for a nonzero digit in a
# decimal so even malformed legacy amounts cannot fail a numeric cast.
PREPARE = f"""      DROP TABLE IF EXISTS pg_temp.organization_retention_snapshot;
      CREATE TEMP TABLE organization_retention_snapshot ON COMMIT DROP AS
        WITH records AS (
          SELECT s.id reader_id,s.run_type,
            CASE s.run_type WHEN 'BK_MIETER' THEN s.snapshot_payload->'vacancy_attribution'
              ELSE s.snapshot_payload#>'{{inputs,payment_record}}' END AS items
          FROM public.settlement_run s
          WHERE s.organization_id=org AND s.status='finalized'
            AND s.run_type IN ('WEG_JAHRESABRECHNUNG','BK_MIETER')
        ), entries AS (
          SELECT reader_id,run_type,e,
            CASE WHEN e->>'type'='SONDERZAHLUNG' THEN e->>'levy' ELSE e->>'paid' END AS amount
          FROM records
          CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(items)='array' THEN items END) e
        ), movements AS (
          SELECT reader_id,e,
            e->>'role'='taken_back' AND jsonb_typeof(e->'credited_by')='array'
              AND e->'credited_by'<>'[]'::jsonb AS credit,
            e->>'role'='taken_back' AND jsonb_typeof(e->'charged_by')='array'
              AND e->'charged_by'<>'[]'::jsonb
              AND amount ~ '^[+-]?[0-9]+([.][0-9]+)?$' AND amount ~ '[1-9]' AS refund,
            e->>'role' IN ('carried','kept') AND coalesce(e->>'closed_by','')<>''
              AND (e->>'cash') ~ '^[+-]?[0-9]+([.][0-9]+)?$' AND (e->>'cash') ~ '[1-9]' AS late
          FROM entries WHERE run_type='WEG_JAHRESABRECHNUNG'
        ), named AS (
          SELECT reader_id,'payment' AS target,e->>'movement_id' AS raw_id
          FROM movements WHERE credit OR refund OR late
          UNION ALL
          SELECT reader_id,'settlement_run',credited_id FROM movements
          CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN credit THEN e->'credited_by' END) credited_id
          UNION ALL
          SELECT reader_id,'settlement_run',e->>'closed_by' FROM movements WHERE late
          UNION ALL
          SELECT reader_id,v.* FROM entries
          CROSS JOIN LATERAL (VALUES ('cost_entry',e->>'cost_entry_id'),('unit',e->>'unit_id')) v
          WHERE run_type='BK_MIETER' AND e->'person_days'<>'null'::jsonb
        ), ids AS (
          SELECT reader_id,target,CASE WHEN raw_id ~* '{UUID_PATTERN}' THEN raw_id::uuid END AS target_id FROM named
        )
        SELECT i.* FROM ids i JOIN public.payment p ON p.organization_id=org AND p.id=i.target_id
          WHERE i.target='payment'
        UNION
        SELECT i.* FROM ids i JOIN public.settlement_run s ON s.organization_id=org AND s.id=i.target_id
          WHERE i.target='settlement_run' AND s.run_type='WEG_JAHRESABRECHNUNG' AND s.status='finalized'
        UNION
        SELECT i.* FROM ids i JOIN public.cost_entry c ON c.organization_id=org AND c.id=i.target_id
          WHERE i.target='cost_entry'
        UNION
        SELECT i.* FROM ids i JOIN public.unit u ON u.organization_id=org AND u.id=i.target_id
          WHERE i.target='unit';
"""


def deadlines(target):
    return f"""SELECT jsonb_build_object('id',s.target_id) AS key,max(r.retention_until) AS deadline
            FROM pg_temp.organization_retention_snapshot s
            JOIN pg_temp.organization_retention_work r
              ON r.entity='settlement_run' AND r.identity=jsonb_build_object('id',s.reader_id)
            WHERE s.target='{target}' GROUP BY s.target_id"""


COUNT = """        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
RAISE = ''.join(f"""        UPDATE pg_temp.organization_retention_work AS existing
          SET retention_until=d.deadline
          FROM ({deadlines(target)}) d
          WHERE existing.entity='{target}' AND existing.identity=d.key
            AND existing.retention_until<d.deadline;
{COUNT}""" for target in ('payment', 'settlement_run', 'cost_entry')) + f"""        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'unit',d.key,d.deadline,'ADR-0012: vacancy share of retained statement',NULL::date
          FROM ({deadlines('unit')}) d
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=EXCLUDED.retention_until
            WHERE existing.retention_until<EXCLUDED.retention_until;
{COUNT}"""
AFTER = PREPARE + BEFORE + RAISE


def patched(definition, *, reverse=False):
    assert definition.count(BEFORE) == 1
    assert definition.count(AFTER) == int(reverse)
    return definition.replace(AFTER, BEFORE) if reverse else definition.replace(BEFORE, AFTER)


def _patch(*, reverse=False):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': SIGNATURE})
    op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
