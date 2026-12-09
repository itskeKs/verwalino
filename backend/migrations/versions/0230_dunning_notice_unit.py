"""An owner notice is made for a unit and concerns all its owners (issue #1127, part D of #1051).

Owner decisions of 2026-12-01 and 2026-12-03 on #1051: the co-owners of a unit are one party with one claim, and there is
no notice per co-owner. A new owner notice therefore names its unit in the new column `dunning_notice.unit_id` (composite
foreign key to the unit of the same organization) and no owner; the counterparty check becomes
`num_nonnulls(tenant_profile_id, owner_profile_id, unit_id) = 1`. Its owners are the owners of the unit on the due days
of its items while it is a draft, and the owners whose ids the issue froze into
`frozen_display_names->'values'->'owner_profile_ids'` once it is issued (a CHECK requires a non-empty list of ids on an
issued unit notice). `dunning_notice_owner_ids()` is the one answer to "which owners does a unit notice concern"; every
object of the database that decided about a notice by its tenant or owner reads a unit notice through it or through its
unit (design amendment on #1127):

* `dunning_legacy_subject_clear(org,tenant,owner,unit)`: a unit notice is legacy-clear only when the unit's property has
  no classified finance (`property_has_classified_finance`: an accounting scope binding or a special levy);
* `dunning_scope_access`: the found-row branch passes the unit; a new six-argument form, called by `dunning_bound_read`,
  answers `INSERT ... RETURNING` of an unscoped unit notice by the unit;
* `dunning_unit_history_complete(org,unit,owners)`: the history check of a unit and of the owners of its group;
* `dunning_notice_contact_access` (policies `dunning_contact_*`) and its projection
  `dunning_notice_contact_access_at_mode` (`access_coverage_actor_access`): a user needs the owner rule of
  `dunning_contact_access` for every owner the notice concerns, never for one of them;
* `validate_dunning_context()`: a plan line and the levy allocations of the unit, the unit inside the scope;
* `authorize_dunning_write()`: the counterparty lock covers `unit_id`, the legacy checks pass the unit;
* `trg_dunning_notice_immutability()`: `unit_id` is frozen with the issued notice;
* `privacy_context_before_source` and `privacy_source_context_complete`: an issued unit notice concerns each person of a
  frozen owner;
* `person_retention_categories()` binds an issued unit notice to its frozen owners, and `organization_retention_plan()`
  retains their owner profiles with the notice's deadline (as 0162 and 0218 do for frozen recipients).

Every replaced body is read from the database and patched in place (each patch is asserted to occur once), or copied
first where a later restore must be verbatim (`validate_dunning_context`, `person_retention_categories`, as 0163 and
0218). No existing row changes, no table and no DELETE trigger is added, so the retention catalog of 0147 is unchanged.

`downgrade()` refuses while any notice names a unit: the 0229 runtime cannot read it and the column would be lost.
Otherwise it restores every body, policy and check of 0229 and drops the column.

Revision ID: 0230
Revises: 0229
Create Date: 2026-12-08
"""
from importlib import import_module

from alembic import op
from sqlalchemy import text

revision = '0230'
down_revision = '0229'
branch_labels = None
depends_on = None

UUID_PATTERN = '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
FROZEN_OWNERS = "frozen_display_names->'values'->'owner_profile_ids'"
ONE_COUNTERPARTY_BEFORE = ("(tenant_profile_id IS NOT NULL AND owner_profile_id IS NULL) OR "
                           "(tenant_profile_id IS NULL AND owner_profile_id IS NOT NULL)")

# A unit inside the notice's accounting scope (`sphere`): the scope's property and the whole property or its units.
UNIT_IN_SCOPE = """EXISTS(SELECT 1 FROM public.unit nu WHERE nu.organization_id=org AND nu.id=notice.unit_id
              AND nu.property_id=sphere.property_id AND (sphere.whole_property OR EXISTS(SELECT 1 FROM public.accounting_scope_unit nsu
                WHERE nsu.organization_id=org AND nsu.scope_id=sphere.id AND nsu.unit_id=nu.id)))"""

# (function, text today, text after); each text occurs exactly once in the function today.
PATCHES = (
    ('public.authorize_dunning_write()',
     'OR NEW.tenant_profile_id IS DISTINCT FROM OLD.tenant_profile_id OR NEW.owner_profile_id IS DISTINCT FROM OLD.owner_profile_id) THEN',
     'OR NEW.tenant_profile_id IS DISTINCT FROM OLD.tenant_profile_id OR NEW.owner_profile_id IS DISTINCT FROM OLD.owner_profile_id'
     ' OR NEW.unit_id IS DISTINCT FROM OLD.unit_id) THEN'),
    ('public.authorize_dunning_write()',
     'public.dunning_legacy_subject_clear(org,NEW.tenant_profile_id,NEW.owner_profile_id)',
     'public.dunning_legacy_subject_clear(org,NEW.tenant_profile_id,NEW.owner_profile_id,NEW.unit_id)'),
    ('public.authorize_dunning_write()',
     "public.dunning_legacy_subject_clear(org,(replacement->>'tenant_profile_id')::uuid,(replacement->>'owner_profile_id')::uuid)",
     "public.dunning_legacy_subject_clear(org,(replacement->>'tenant_profile_id')::uuid,(replacement->>'owner_profile_id')::uuid,"
     "(replacement->>'unit_id')::uuid)"),
    ('public.dunning_scope_access(uuid,uuid,text,uuid,uuid)',
     'public.dunning_legacy_subject_clear(org,recipient.tenant_profile_id,recipient.owner_profile_id)',
     'public.dunning_legacy_subject_clear(org,recipient.tenant_profile_id,recipient.owner_profile_id,recipient.unit_id)'),
    ('public.trg_dunning_notice_immutability()',
     """            IF NEW.owner_profile_id IS DISTINCT FROM OLD.owner_profile_id THEN
                RAISE EXCEPTION 'Immutability: Cannot change owner_profile_id on issued dunning_notice (id=%)', OLD.id;
            END IF;
""",
     """            IF NEW.owner_profile_id IS DISTINCT FROM OLD.owner_profile_id THEN
                RAISE EXCEPTION 'Immutability: Cannot change owner_profile_id on issued dunning_notice (id=%)', OLD.id;
            END IF;
            IF NEW.unit_id IS DISTINCT FROM OLD.unit_id THEN
                RAISE EXCEPTION 'Immutability: Cannot change unit_id on issued dunning_notice (id=%)', OLD.id;
            END IF;
"""),
    ('public.privacy_context_before_source(uuid,uuid,text)',
     'o.id=n.owner_profile_id AND o.person_id=person',
     '(o.id=n.owner_profile_id OR o.id=ANY(public.dunning_notice_owner_ids(org,n.unit_id,n.status,n.frozen_display_names,'
     'n.included_items))) AND o.person_id=person'),
    ('public.privacy_source_context_complete(uuid,uuid,text)',
     'p.id=n.owner_profile_id AND p.person_id=person',
     '(p.id=n.owner_profile_id OR p.id=ANY(public.dunning_notice_owner_ids(org,n.unit_id,n.status,n.frozen_display_names,'
     'n.included_items))) AND p.person_id=person'),
    ('public.access_coverage_actor_access(uuid,uuid,text,uuid,text)',
     "public.dunning_contact_access_at_mode(org,(context->>'tenant_profile_id')::uuid,(context->>'owner_profile_id')::uuid,",
     'public.dunning_notice_contact_access_at_mode(org,context,'),
)

# The unit branch of the context guard: the plan line of an owner notice's owner (0039, 0128, 0163) or one of the unit,
# and a levy allocation of the owner (0128) or of the unit, the unit inside the scope.
VALIDATION_PATCHES = (
    ("ln.owner_profile_id=notice.owner_profile_id AND ln.line_type='OWNER_ADVANCE')",
     "(ln.owner_profile_id=notice.owner_profile_id OR (notice.unit_id IS NOT NULL AND ln.unit_id=notice.unit_id"
     " AND " + UNIT_IN_SCOPE + ")) AND ln.line_type='OWNER_ADVANCE')"),
    ('AND a.owner_profile_id=notice.owner_profile_id)) THEN',
     'AND (a.owner_profile_id=notice.owner_profile_id OR (notice.unit_id IS NOT NULL AND a.unit_id=notice.unit_id'
     ' AND ' + UNIT_IN_SCOPE + ')))) THEN'),
)

PLAN_MARKER = '      -- Retain required ancestors'
PLAN_EDGE = '''      -- The frozen owners of an issued unit notice share eligibility with the person catalog (#1127).
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
          'ADR-0012: frozen dunning addressee',max(w.person_until)
        FROM public.dunning_notice n JOIN pg_temp.organization_retention_work w
          ON w.entity='dunning_notice' AND w.identity=jsonb_build_object('id',n.id)
        CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN n.unit_id IS NOT NULL AND n.status='issued'
          THEN n.frozen_display_names->'values'->'owner_profile_ids' END) f(owner)
        JOIN public.owner_profile p ON p.id=f.owner::uuid AND p.organization_id=n.organization_id
        WHERE n.organization_id=org GROUP BY p.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
'''

CONTACT_POLICIES = (
    ('read', 'SELECT', 'USING', "'read'"),
    ('insert', 'INSERT', 'WITH CHECK', "'prepare'"),
    ('update', 'UPDATE', 'USING', "'prepare'"),
    ('delete', 'DELETE', 'USING', "'prepare'"),
)
NEW_FUNCTIONS = ('dunning_notice_contact_access_at_mode(uuid,jsonb,text,uuid,text)',
                 'dunning_notice_contact_access(uuid,uuid,uuid,uuid,text,jsonb,jsonb,text)',
                 'dunning_unit_history_complete(uuid,uuid,uuid[])',
                 'dunning_scope_access(uuid,uuid,text,uuid,uuid,uuid)',
                 'dunning_legacy_subject_clear(uuid,uuid,uuid,uuid)',
                 'dunning_notice_owner_ids(uuid,uuid,text,jsonb,jsonb)')


def _definition(signature):
    return op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                {'signature': signature})


def _counterparty_check():
    """The name the counterparty check has in the database: 0019 created it through Alembic, whose naming convention prefixes it."""
    names = op.get_bind().execute(text(
        "SELECT conname FROM pg_constraint WHERE conrelid='public.dunning_notice'::regclass AND contype='c' "
        "AND conname LIKE '%one_counterparty'")).scalars().all()
    if len(names) != 1:
        raise RuntimeError('dunning_notice does not hold exactly one counterparty check; refusing to rewrite it')
    return names[0]


def _patch(signature, before, after):
    definition = _definition(signature)
    if definition.count(before) != 1:
        raise RuntimeError(f'{signature} is not the function text that the release chain produced; refusing to rewrite it')
    op.get_bind().execute(text(definition.replace(before, after)))


def _contact_policies(unit_aware):
    for name, command, clause, capability in CONTACT_POLICIES:
        op.execute(f'DROP POLICY dunning_contact_{name} ON dunning_notice')
        call = (f'dunning_notice_contact_access(organization_id,tenant_profile_id,owner_profile_id,unit_id,status,'
                f'frozen_display_names,included_items,{capability})' if unit_aware else
                f'dunning_contact_access(organization_id,tenant_profile_id,owner_profile_id,{capability})')
        check = f' WITH CHECK({call})' if command == 'UPDATE' else ''
        op.execute(f'CREATE POLICY dunning_contact_{name} ON dunning_notice AS RESTRICTIVE FOR {command} '
                   f'{clause}({call}){check}')
    op.execute('DROP POLICY dunning_bound_read ON dunning_notice')
    unit = ',unit_id' if unit_aware else ''
    op.execute('CREATE POLICY dunning_bound_read ON dunning_notice AS RESTRICTIVE FOR SELECT '
               f"USING(dunning_scope_access(organization_id,id,'read',tenant_profile_id,owner_profile_id{unit}))")


def retention(reverse=False):
    """The two retention function bodies this revision changes; `reverse` projects them back (as 0218's helper does)."""
    previous = import_module('migrations.versions.0159_person_retention_bindings')
    if reverse:
        plan = _definition('organization_retention_plan(uuid)')
        if plan.count(PLAN_EDGE) != 1:
            raise RuntimeError('organization_retention_plan lacks the edge of 0230; refusing to rewrite it')
        op.get_bind().execute(text(plan.replace(PLAN_EDGE, '', 1)))
        previous._copy_function('person_retention_categories_before0230()', 'person_retention_categories_before0230',
                                'person_retention_categories')
        op.execute('DROP FUNCTION person_retention_categories_before0230()')
        return
    previous._copy_function('person_retention_categories()', 'person_retention_categories',
                            'person_retention_categories_before0230')
    op.execute('REVOKE ALL ON FUNCTION person_retention_categories_before0230() FROM PUBLIC,app_rw,app_worker,app_review')
    op.get_bind().execute(text(r'''
    CREATE OR REPLACE FUNCTION public.person_retention_categories() RETURNS TABLE(
      entity_type text,kind text,retain_when text,recipient_join text,until_sql text,coherent_sql text,access_sql text)
      LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $catalog$
      SELECT * FROM public.person_retention_categories_before0230()
      UNION ALL SELECT 'dunning_notice','DUNNING',
        $q$t.status='issued' AND t.unit_id IS NOT NULL$q$,
        $q$JOIN LATERAL jsonb_array_elements_text(CASE WHEN t.unit_id IS NOT NULL AND t.status='issued'
            THEN t.frozen_display_names->'values'->'owner_profile_ids' END) f(owner) ON true
          JOIN public.owner_profile o ON o.id=f.owner::uuid AND o.person_id=$2$q$,
        $q$public.retention_source_until('dunning_notice',to_jsonb(t))$q$,
        $q$t.organization_id=$1 AND o.organization_id=$1$q$,'true';
    $catalog$;
    '''))
    plan = _definition('organization_retention_plan(uuid)')
    if plan.count(PLAN_MARKER) != 1:
        raise RuntimeError('organization_retention_plan is not the function text that the release chain produced')
    op.get_bind().execute(text(plan.replace(PLAN_MARKER, PLAN_EDGE + PLAN_MARKER)))


def upgrade():
    op.execute('LOCK TABLE public.dunning_notice, public.dunning_scope_context IN ACCESS EXCLUSIVE MODE')
    check = _counterparty_check()
    op.execute(f"""
    ALTER TABLE dunning_notice ADD COLUMN unit_id uuid;
    ALTER TABLE dunning_notice ADD CONSTRAINT fk_dunning_notice_unit
      FOREIGN KEY(organization_id,unit_id) REFERENCES unit(organization_id,id);
    CREATE INDEX ix_dunning_notice_unit ON dunning_notice(organization_id,unit_id);
    ALTER TABLE dunning_notice DROP CONSTRAINT {check};
    ALTER TABLE dunning_notice ADD CONSTRAINT {check}
      CHECK(num_nonnulls(tenant_profile_id,owner_profile_id,unit_id)=1);
    ALTER TABLE dunning_notice ADD CONSTRAINT ck_dunning_notice_unit_owners CHECK(CASE
      WHEN unit_id IS NULL OR status<>'issued' THEN true
      WHEN jsonb_typeof({FROZEN_OWNERS}) IS DISTINCT FROM 'array' THEN false
      ELSE jsonb_array_length({FROZEN_OWNERS})>0
        AND NOT jsonb_path_exists({FROZEN_OWNERS},'$[*] ? (@.type() != "string" || !(@ like_regex "{UUID_PATTERN}"))') END);
    """)
    op.get_bind().execute(text(r"""
    -- The owners a unit notice concerns: the frozen ones once issued, else the owners of the unit (uncorrected rows,
    -- valid_to exclusive) on the due day of every item (its due date, else the first of its month, as unit_account
    -- reads a claim). NULL when that is not known: an item without a day, a day without an owner, no ids.
    CREATE FUNCTION public.dunning_notice_owner_ids(org uuid,unit uuid,status text,frozen jsonb,items jsonb) RETURNS uuid[]
      LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE owners uuid[]; ids jsonb;
    BEGIN
      IF unit IS NULL OR org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN RETURN NULL; END IF;
      IF status='issued' THEN
        ids:=frozen->'values'->'owner_profile_ids';
        IF jsonb_typeof(ids) IS DISTINCT FROM 'array' OR jsonb_array_length(ids)=0 OR EXISTS(
            SELECT 1 FROM jsonb_array_elements(ids) e
            WHERE jsonb_typeof(e)<>'string' OR e#>>'{}' !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') THEN
          RETURN NULL;
        END IF;
        SELECT array_agg(DISTINCT e::uuid ORDER BY e::uuid) INTO owners FROM jsonb_array_elements_text(ids) e;
        RETURN owners;
      END IF;
      IF jsonb_typeof(items) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
      WITH days AS (
        SELECT DISTINCT CASE
          WHEN item->>'due_date' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' THEN (item->>'due_date')::date
          WHEN jsonb_typeof(item->'period_year')='number'
            THEN make_date((item->>'period_year')::int,COALESCE((item->>'period_month')::int,1),1) END AS day
        FROM jsonb_array_elements(items) item WHERE jsonb_typeof(item)='object' AND item ? 'payment_type'),
      held AS (
        SELECT d.day,h.owner_profile_id FROM days d LEFT JOIN public.ownership_history h
          ON h.organization_id=org AND h.unit_id=unit AND h.corrected_at IS NULL
          AND h.valid_from<=d.day AND (h.valid_to IS NULL OR d.day<h.valid_to))
      SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM days)
          OR EXISTS(SELECT 1 FROM held WHERE held.day IS NULL OR held.owner_profile_id IS NULL) THEN NULL
        ELSE (SELECT array_agg(DISTINCT held.owner_profile_id ORDER BY held.owner_profile_id) FROM held) END INTO owners;
      RETURN owners;
    END $$;
    REVOKE ALL ON FUNCTION public.dunning_notice_owner_ids(uuid,uuid,text,jsonb,jsonb) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.dunning_notice_owner_ids(uuid,uuid,text,jsonb,jsonb) TO app_rw;

    -- A unit notice is legacy-clear only when the unit's property has no classified finance (binding or special levy).
    CREATE FUNCTION public.dunning_legacy_subject_clear(org uuid,tenant uuid,owner uuid,unit uuid) RETURNS boolean
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
      SELECT CASE WHEN unit IS NULL THEN public.dunning_legacy_subject_clear(org,tenant,owner)
        ELSE COALESCE(tenant IS NULL AND owner IS NULL AND org=NULLIF(current_setting('app.current_org_id',true),'')::uuid
          AND EXISTS(SELECT 1 FROM public.unit u WHERE u.organization_id=org AND u.id=unit
            AND NOT public.property_has_classified_finance(org,u.property_id)),false) END
    $$;
    REVOKE ALL ON FUNCTION public.dunning_legacy_subject_clear(uuid,uuid,uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.dunning_legacy_subject_clear(uuid,uuid,uuid,uuid) TO app_rw;

    -- dunning_bound_read: INSERT ... RETURNING evaluates the SELECT policy before the new row is visible to a lookup
    -- (0039). A tenant or owner notice, and any row that is visible or has a context, is the five-argument function's.
    CREATE FUNCTION public.dunning_scope_access(org uuid,resource uuid,capability text,tenant uuid,owner uuid,unit uuid) RETURNS boolean
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    BEGIN
      IF unit IS NULL OR EXISTS(SELECT 1 FROM public.dunning_notice WHERE organization_id=org AND id=resource)
        OR EXISTS(SELECT 1 FROM public.dunning_scope_context WHERE organization_id=org AND dunning_notice_id=resource) THEN
        RETURN public.dunning_scope_access(org,resource,capability,tenant,owner);
      END IF;
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR capability NOT IN ('read','prepare','approve','export') THEN RETURN false; END IF;
      PERFORM pg_advisory_xact_lock_shared(hashtextextended('scope-acl:'||org::text,0));
      RETURN NULLIF(current_setting('app.current_scope_id',true),'') IS NULL AND tenant IS NULL AND owner IS NULL
        AND public.dunning_legacy_subject_clear(org,NULL,NULL,unit);
    END $$;
    REVOKE ALL ON FUNCTION public.dunning_scope_access(uuid,uuid,text,uuid,uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.dunning_scope_access(uuid,uuid,text,uuid,uuid,uuid) TO app_rw;

    -- The history a unit notice's level counts: the unit's notices and the legacy notices of the owners of its group.
    CREATE FUNCTION public.dunning_unit_history_complete(org uuid,unit uuid,owners uuid[]) RETURNS boolean
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    DECLARE selected uuid;
    BEGIN
      IF unit IS NULL OR org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN RETURN false; END IF;
      PERFORM pg_advisory_xact_lock_shared(hashtextextended('scope-acl:'||org::text,0));
      PERFORM pg_advisory_xact_lock(hashtextextended('financial-inputs:'||org::text,0));
      selected:=NULLIF(current_setting('app.current_scope_id',true),'')::uuid;
      IF selected IS NULL THEN RETURN public.dunning_legacy_subject_clear(org,NULL,NULL,unit); END IF;
      RETURN public.has_scope_capability(org,selected,'prepare') AND NOT EXISTS(
        SELECT 1 FROM public.dunning_notice n WHERE n.organization_id=org AND n.status='issued'
          AND (n.unit_id=unit OR n.owner_profile_id=ANY(COALESCE(owners,'{}'::uuid[])))
          AND NOT EXISTS(SELECT 1 FROM public.dunning_scope_context c WHERE c.organization_id=org AND c.dunning_notice_id=n.id));
    END $$;
    REVOKE ALL ON FUNCTION public.dunning_unit_history_complete(uuid,uuid,uuid[]) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.dunning_unit_history_complete(uuid,uuid,uuid[]) TO app_rw;

    -- The person source access of a notice: the owner rule for every owner a unit notice concerns, never for one of them.
    CREATE FUNCTION public.dunning_notice_contact_access(org uuid,tenant uuid,owner uuid,unit uuid,status text,frozen jsonb,
        items jsonb,capability text) RETURNS boolean
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE owners uuid[]; profile uuid;
    BEGIN
      IF unit IS NULL THEN RETURN public.dunning_contact_access(org,tenant,owner,capability); END IF;
      IF tenant IS NOT NULL OR owner IS NOT NULL THEN RETURN false; END IF;
      owners:=public.dunning_notice_owner_ids(org,unit,status,frozen,items);
      IF owners IS NULL THEN RETURN public.dunning_contact_access(org,NULL,NULL,capability); END IF;
      FOREACH profile IN ARRAY owners LOOP
        IF NOT COALESCE(public.dunning_contact_access(org,NULL,profile,capability),false) THEN RETURN false; END IF;
      END LOOP;
      RETURN true;
    END $$;
    REVOKE ALL ON FUNCTION public.dunning_notice_contact_access(uuid,uuid,uuid,uuid,text,jsonb,jsonb,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.dunning_notice_contact_access(uuid,uuid,uuid,uuid,text,jsonb,jsonb,text) TO app_rw;

    -- The same rule for the access coverage, over the strict projection of the owner rule (0086).
    CREATE FUNCTION public.dunning_notice_contact_access_at_mode(org uuid,notice jsonb,capability text,
        evaluation_actor uuid,security_mode text) RETURNS boolean
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE unit uuid:=(notice->>'unit_id')::uuid; owners uuid[]; profile uuid;
    BEGIN
      IF unit IS NULL THEN
        RETURN public.dunning_contact_access_at_mode(org,(notice->>'tenant_profile_id')::uuid,(notice->>'owner_profile_id')::uuid,
          capability,evaluation_actor,security_mode);
      END IF;
      IF notice->>'tenant_profile_id' IS NOT NULL OR notice->>'owner_profile_id' IS NOT NULL THEN RETURN false; END IF;
      owners:=public.dunning_notice_owner_ids(org,unit,notice->>'status',notice->'frozen_display_names',notice->'included_items');
      IF owners IS NULL THEN
        RETURN public.dunning_contact_access_at_mode(org,NULL,NULL,capability,evaluation_actor,security_mode);
      END IF;
      FOREACH profile IN ARRAY owners LOOP
        IF NOT COALESCE(public.dunning_contact_access_at_mode(org,NULL,profile,capability,evaluation_actor,security_mode),false)
          THEN RETURN false; END IF;
      END LOOP;
      RETURN true;
    END $$;
    REVOKE ALL ON FUNCTION public.dunning_notice_contact_access_at_mode(uuid,jsonb,text,uuid,text) FROM PUBLIC,app_rw,app_worker,app_review;
    """))

    for signature, before, after in PATCHES:
        _patch(signature, before, after)

    previous = import_module('migrations.versions.0159_person_retention_bindings')
    previous._copy_function('validate_dunning_context()', 'validate_dunning_context', 'validate_dunning_context_before0230')
    op.execute('REVOKE ALL ON FUNCTION validate_dunning_context_before0230() FROM PUBLIC,app_rw,app_worker,app_review')
    for before, after in VALIDATION_PATCHES:
        _patch('public.validate_dunning_context()', before, after)

    retention()

    _contact_policies(unit_aware=True)


def downgrade():
    op.execute('LOCK TABLE public.dunning_notice, public.dunning_scope_context IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(text('SELECT EXISTS(SELECT 1 FROM public.dunning_notice WHERE unit_id IS NOT NULL)')):
        raise RuntimeError('Cannot downgrade below 0230 while a dunning notice names a unit: '
                           'the 0229 runtime cannot read it and the column would be lost')
    _contact_policies(unit_aware=False)

    retention(reverse=True)
    previous = import_module('migrations.versions.0159_person_retention_bindings')
    previous._copy_function('validate_dunning_context_before0230()', 'validate_dunning_context_before0230',
                            'validate_dunning_context')
    op.execute('DROP FUNCTION validate_dunning_context_before0230()')

    for signature, before, after in reversed(PATCHES):
        _patch(signature, after, before)
    for signature in NEW_FUNCTIONS:
        op.execute(f'DROP FUNCTION public.{signature}')
    check = _counterparty_check()
    op.execute(f"""
    ALTER TABLE dunning_notice DROP CONSTRAINT ck_dunning_notice_unit_owners;
    ALTER TABLE dunning_notice DROP CONSTRAINT {check};
    ALTER TABLE dunning_notice ADD CONSTRAINT {check} CHECK({ONE_COUNTERPARTY_BEFORE});
    DROP INDEX ix_dunning_notice_unit;
    ALTER TABLE dunning_notice DROP CONSTRAINT fk_dunning_notice_unit;
    ALTER TABLE dunning_notice DROP COLUMN unit_id;
    """)
