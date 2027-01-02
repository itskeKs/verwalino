"""Add the unit and start of the owner group to statement lines (#1128 E1).

The new address is dormant until block-keyed statements are computed. Legacy
lines keep their owner and their individual retention deadline. The owners of
new blocks come from the finalized payload, even after an ownership correction.
No stored row is rewritten. The blanket finalized-line guard covers both columns.

Revision ID: 0251
Revises: 0250
"""
from alembic import op
from sqlalchemy import text

revision = '0251'
down_revision = '0250'
branch_labels = None
depends_on = None

SIGNATURE = 'public.settlement_run_owner_ids(uuid,uuid,text,text,jsonb)'
HELPER = '''
CREATE FUNCTION public.settlement_run_owner_ids(run uuid,org uuid,run_type text,status text,payload jsonb)
RETURNS TABLE(owner_profile_id uuid,organization_id uuid,line_id uuid,block_unit text,block_since text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
  SELECT l.addressee_owner_profile_id,l.organization_id,l.id,NULL::text,NULL::text FROM public.settlement_line l
    WHERE l.settlement_run_id=run AND l.addressee_owner_profile_id IS NOT NULL
  UNION ALL
  SELECT DISTINCT (f.owner)::uuid,org,NULL::uuid,b.block->>'unit_id',b.block->>'since'
    FROM jsonb_array_elements(CASE WHEN status='finalized' AND run_type='WEG_JAHRESABRECHNUNG'
      AND jsonb_typeof(payload->'result'->'blocks')='array' THEN payload->'result'->'blocks' END) b(block)
    CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN jsonb_typeof(b.block->'owner_profile_ids')='array'
      THEN b.block->'owner_profile_ids' END) f(owner)
    WHERE f.owner ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
$$;
'''


def owners(alias):
    return (f'public.settlement_run_owner_ids({alias}.id,{alias}.organization_id,{alias}.run_type,'
            f'{alias}.status,{alias}.snapshot_payload)')


ORIGINAL_COMPLETENESS = '''OR EXISTS(SELECT 1 FROM public.settlement_line ln JOIN public.owner_profile o ON o.organization_id=ln.organization_id AND o.id=ln.addressee_owner_profile_id
              WHERE ln.organization_id=org AND ln.settlement_run_id=r.id AND o.person_id=person))'''
BLOCK_COMPLETENESS = f'''OR EXISTS(SELECT 1 FROM {owners('r')} a JOIN public.owner_profile o ON o.organization_id=a.organization_id AND o.id=a.owner_profile_id
              WHERE a.organization_id=org AND o.person_id=person))'''
ORIGINAL_PROPERTY = '''UNION ALL SELECT 'owner_profile',ln.addressee_owner_profile_id,ln.organization_id
          FROM public.settlement_line ln JOIN public.settlement_run r ON r.id=ln.settlement_run_id
          WHERE r.property_id=property AND ln.addressee_owner_profile_id IS NOT NULL'''
BLOCK_PROPERTY = f'''UNION ALL SELECT 'owner_profile',a.owner_profile_id,a.organization_id
          FROM public.settlement_run r CROSS JOIN LATERAL {owners('r')} a
          WHERE r.property_id=property'''
ORIGINAL_CATALOG = '''JOIN public.settlement_line ln ON ln.settlement_run_id=t.id
          JOIN public.owner_profile p ON p.id=ln.addressee_owner_profile_id AND p.person_id=$2'''
BLOCK_CATALOG = f'''JOIN LATERAL {owners('t')} a ON a.line_id IS NOT NULL
          JOIN public.settlement_line ln ON ln.id=a.line_id
          JOIN public.owner_profile p ON p.id=a.owner_profile_id AND p.person_id=$2'''


# Line deadlines are scoped to the owner's own blocks, as legacy line deadlines
# are scoped to each owner. A block without a line still binds by the run.
def block_deadline(run, address):
    return f"""GREATEST(public.retention_source_until('settlement_run',jsonb_build_object('organization_id',{run}.organization_id,
          'id',{run}.id,'run_type',{run}.run_type,'period_end',{run}.period_end)),
        (SELECT max(public.retention_source_until('settlement_line',to_jsonb(l))) FROM public.settlement_line l
          WHERE l.organization_id={run}.organization_id AND l.settlement_run_id={run}.id
            AND l.addressee_unit_id::text={address}.block_unit AND to_char(l.addressee_since,'YYYY-MM-DD')={address}.block_since))"""


CATALOG_ANCHOR = 'SELECT * FROM public.person_retention_categories_before0230()'
CATALOG_BRANCH = f'''{CATALOG_ANCHOR}
      UNION ALL SELECT 'settlement_run','FINALIZED_OWNERSHIP',
        $q$t.status='finalized' AND t.run_type='WEG_JAHRESABRECHNUNG'
          AND jsonb_typeof(t.snapshot_payload->'result'->'blocks')='array'$q$,
        $q$JOIN LATERAL {owners('t')} a ON a.line_id IS NULL
          JOIN public.owner_profile p ON p.id=a.owner_profile_id AND p.person_id=$2$q$,
        $q${block_deadline('t', 'a')}$q$,
        $q$t.organization_id=$1 AND a.organization_id=$1 AND p.organization_id=$1$q$,'true' '''.rstrip()
COVERAGE_OLD = "'addressee_owner_profile_id',r.addressee_owner_profile_id)"
# Preserve prior evidence for legacy lines, including a NULL legacy address.
COVERAGE_NEW = (COVERAGE_OLD + " || CASE WHEN r.addressee_unit_id IS NULL THEN '{}'::jsonb ELSE "
                "jsonb_build_object('addressee_unit_id',r.addressee_unit_id,'addressee_since',r.addressee_since) END")
COVERAGE_RUN_OLD = ("SELECT 'settlement_run'::text kind,r.id resource_id,"
                    "jsonb_build_object('property_id',r.property_id,'scope_id',b.scope_id,'binding_id',b.id)")
COVERAGE_RUN_NEW = COVERAGE_RUN_OLD + f""" || CASE WHEN r.status='finalized' AND r.run_type='WEG_JAHRESABRECHNUNG'
        AND jsonb_typeof(r.snapshot_payload->'result'->'blocks')='array' THEN COALESCE((SELECT jsonb_build_object('block_owner_profile_ids',
        jsonb_agg(DISTINCT a.owner_profile_id ORDER BY a.owner_profile_id)) FROM {owners('r')} a
        WHERE a.line_id IS NULL HAVING count(*)>0),'{{}}'::jsonb) ELSE '{{}}'::jsonb END"""
# Read the snapshots and the per-recipient evidence dates once. The fixed point
# only joins the cached owner ids to the statement's changing record deadline.
PREPARE_ANCHOR = '      -- The frozen dunning addressee edge is planned in each pass of the loop below (0246).\n'
PREPARE = f'''      DROP TABLE IF EXISTS pg_temp.organization_retention_block_owners;
      CREATE TEMP TABLE organization_retention_block_owners ON COMMIT DROP AS
        SELECT t.id settlement_run_id,p.id owner_profile_id,max({block_deadline('t', 'a')}) person_until
        FROM public.settlement_run t JOIN pg_temp.organization_retention_work w
          ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',t.id)
        JOIN LATERAL {owners('t')} a ON a.line_id IS NULL
        JOIN public.owner_profile p ON p.id=a.owner_profile_id AND p.organization_id=a.organization_id
        WHERE t.organization_id=org AND t.status='finalized' AND t.run_type='WEG_JAHRESABRECHNUNG'
          AND jsonb_typeof(t.snapshot_payload->'result'->'blocks')='array'
        GROUP BY t.id,p.id;
'''
PLAN_ANCHOR = '        -- Frozen recipients of an Abrechnungsspitze share eligibility with the person catalog (#901).'
PLAN_EDGE = '''        -- Every owner frozen in a statement block follows the retained statement (#1128).
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'owner_profile',jsonb_build_object('id',a.owner_profile_id),max(w.retention_until),
            'ADR-0012: frozen statement block owner',max(a.person_until)
          FROM pg_temp.organization_retention_block_owners a JOIN pg_temp.organization_retention_work w
            ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',a.settlement_run_id)
          GROUP BY a.owner_profile_id
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
'''
PLAN_PATCHES = ((PREPARE_ANCHOR, PREPARE + PREPARE_ANCHOR), (PLAN_ANCHOR, PLAN_EDGE + PLAN_ANCHOR))

# 0069's privacy_retention_facts_before0159 is a private rollback copy, not a
# live reader. The 0246 legacy name fallback only reads legacy owner lines;
# block statements freeze display_names and do not need that ownership edge.
PATCHES = (
    ('public.privacy_context_before_dunning(uuid,uuid,text)', ORIGINAL_COMPLETENESS, BLOCK_COMPLETENESS),
    ('public.privacy_output_source_complete(uuid,uuid,text)', ORIGINAL_COMPLETENESS, BLOCK_COMPLETENESS),
    ('public.privacy_sources_before_reports(uuid,uuid,text)',
     'OR EXISTS(SELECT 1 FROM public.settlement_line ln JOIN public.owner_profile p ON p.id=ln.addressee_owner_profile_id WHERE ln.settlement_run_id=r.id AND p.person_id=person))',
     f'OR EXISTS(SELECT 1 FROM {owners("r")} a JOIN public.owner_profile p ON p.id=a.owner_profile_id WHERE p.person_id=person))'),
    ('public.property_financial_contact_access_at_mode(uuid,uuid,text,uuid,text)', ORIGINAL_PROPERTY, BLOCK_PROPERTY),
    ('public.person_retention_categories_before0160()', ORIGINAL_CATALOG, BLOCK_CATALOG),
    ('public.person_retention_categories()', CATALOG_ANCHOR, CATALOG_BRANCH),
    ('public.access_coverage_manifest_v1(uuid,jsonb)', COVERAGE_OLD, COVERAGE_NEW),
    ('public.access_coverage_manifest_v1(uuid,jsonb)', COVERAGE_RUN_OLD, COVERAGE_RUN_NEW),
    *(("public.organization_retention_plan(uuid)", before, after) for before, after in PLAN_PATCHES),
)


def _definition(signature):
    return op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'), {'signature': signature})


def _replace(definition, before, after):
    if definition.count(before) != 1 or (before in after and after in definition):
        raise RuntimeError(f'Unexpected function definition at {before[:80]!r}; refusing to rewrite it')
    return definition.replace(before, after)


def patched(definition, *, reverse=False):
    """Project just the retention plan change for earlier migration rehearsals."""
    for before, after in reversed(PLAN_PATCHES) if reverse else PLAN_PATCHES:
        definition = _replace(definition, after, before) if reverse else _replace(definition, before, after)
    return definition


def upgrade():
    op.execute('''ALTER TABLE settlement_line ADD COLUMN addressee_unit_id uuid,
      ADD COLUMN addressee_since date,
      ADD CONSTRAINT fk_settlement_line_addressee_unit FOREIGN KEY(organization_id,addressee_unit_id)
        REFERENCES unit(organization_id,id) ON DELETE RESTRICT,
      ADD CONSTRAINT ck_settlement_line_block_addressee CHECK(
        (addressee_unit_id IS NULL AND addressee_since IS NULL) OR
        (addressee_unit_id IS NOT NULL AND addressee_since IS NOT NULL AND addressee_owner_profile_id IS NULL));''')
    op.execute(HELPER)
    op.execute(f'REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC,app_rw,app_worker,app_review')
    for signature, before, after in PATCHES:
        op.execute(_replace(_definition(signature), before, after))


def downgrade():
    op.execute('LOCK TABLE settlement_line IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(text('SELECT EXISTS(SELECT 1 FROM settlement_line WHERE addressee_unit_id IS NOT NULL)')):
        raise RuntimeError('Cannot downgrade below 0251 while a settlement line names a unit')
    for signature, before, after in reversed(PATCHES):
        op.execute(_replace(_definition(signature), after, before))
    op.execute(f'DROP FUNCTION {SIGNATURE}')
    op.execute('''ALTER TABLE settlement_line DROP CONSTRAINT ck_settlement_line_block_addressee,
      DROP CONSTRAINT fk_settlement_line_addressee_unit, DROP COLUMN addressee_unit_id, DROP COLUMN addressee_since''')
