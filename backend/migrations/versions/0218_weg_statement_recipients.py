"""The owners on the day of the resolution who receive the Abrechnungsspitze of a unit (issue #901).

A finalized WEG annual statement is frozen (0012, 0150) and names the owners of each unit on its key date, the last
day of the statement year, as the provisional recipients of the unit's Abrechnungsspitze (#899). When the accepted
resolution is linked (0214, #900), the Spitze goes to the owners of the unit on the day of the resolution instead
(owner decisions on #788, 2026-11-22 and 2026-11-23). Those owners are frozen beside the link, in the same
transaction, in the new organization-scoped table `settlement_run_recipient`, one row per statement, unit and owner:

* the owner's name as it reads on that day and the owner's cent-exact share of the unit's Spitze, so that page and PDF
  name the recipients of the day without reading the live ownership history again; an ownership correction after the
  link moves no recipient. A statement of an engine before m4.14.0 has no Spitze per unit (`result.units`) and freezes
  no recipients; nothing is backfilled for a link written before this revision;
* composite foreign keys to the link (`settlement_run_resolution`, which gains `UNIQUE(organization_id,
  settlement_run_id)` for it, as `resolution` did in 0214), `unit` and `owner_profile`, so a recipient exists only with
  the link of its statement and every key carries the organization;
* the guard `guard_settlement_run_recipient()` (definer, EXECUTE revoked from PUBLIC) accepts only an INSERT of the
  signed-in organization that names a unit of the linked, finalized WEG_JAHRESABRECHNUNG (a unit of the frozen
  `result.units`) and an owner who owns that unit on the day of the resolution (an uncorrected `ownership_history` row;
  its `valid_to` is exclusive), and refuses every UPDATE and DELETE. Every refusal is the same error, so the definer
  lookup answers nothing about other organizations' rows;
* the deferred constraint trigger `settlement_run_recipients_complete`, on both tables, fails the transaction unless
  every unit of a linked statement of that shape has recipients whose shares add up to exactly the unit's frozen
  Abrechnungsspitze, so a link cannot be committed without the recipients (the link and its recipients are one write),
  and unless every recipient of the statement was written by the same transaction as its link (the same `xmin`), so the
  recipients are complete and closed once the link exists: a later transaction adds none, whatever the owners of the day
  are by then. The link transaction itself and the organization import, which writes link and recipients in one
  transaction, pass;
* row-level security: recipients are visible with their statement; writing one needs the roles and the `approve`
  capability of the statement's accounting scope that writing the link needs (as 0214), and the link of its statement;
* the retention catalog of 0147 classifies the new table as `retain` (the guard refuses DELETE; no existing table gains
  a DELETE trigger), and the recipients are bound like the addressees of a dated document (#207, 0162): the shared
  person catalog gets a second `FINALIZED_OWNERSHIP` row for `settlement_run` whose recipient join is this table (the
  source deadline is the statement's), and the organization retention plan carries each recipient's owner profile with the
  statement's deadline, so the person of a recipient is retained as long as the statement is. The frozen names stay.

`downgrade()` refuses while a recipient exists and drops the table, its two functions, the trigger on the link and the
unique constraint of the link. No existing row changes.

Revision ID: 0218
Revises: 0217
"""
from importlib import import_module

from alembic import op
from sqlalchemy import text

revision = '0218'
down_revision = '0217'
branch_labels = None
depends_on = None

PLAN_MARKER = '      -- Retain required ancestors'
PLAN_EDGE = '''      -- Frozen recipients of an Abrechnungsspitze share eligibility with the person catalog (#901).
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
          'ADR-0012: frozen statement recipient',max(w.person_until)
        FROM public.settlement_run_recipient r JOIN pg_temp.organization_retention_work w
          ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',r.settlement_run_id)
        JOIN public.owner_profile p ON p.id=r.owner_profile_id AND p.organization_id=r.organization_id
        WHERE r.organization_id=org GROUP BY p.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
'''


def retention(reverse=False):
    """The two retention function bodies this revision changes; `reverse` projects them back (as 0171's helper does)."""
    previous = import_module('migrations.versions.0159_person_retention_bindings')
    plan = op.get_bind().scalar(text("SELECT pg_get_functiondef('organization_retention_plan(uuid)'::regprocedure)"))
    if reverse:
        assert plan.count(PLAN_EDGE) == 1
        op.execute(plan.replace(PLAN_EDGE, '', 1))
        previous._copy_function('person_retention_categories_before0218()', 'person_retention_categories_before0218',
                                'person_retention_categories')
        op.execute('DROP FUNCTION person_retention_categories_before0218()')
        return
    previous._copy_function('person_retention_categories()', 'person_retention_categories',
                            'person_retention_categories_before0218')
    op.execute('REVOKE ALL ON FUNCTION person_retention_categories_before0218() FROM PUBLIC,app_rw,app_worker,app_review')
    op.execute(r'''
    CREATE OR REPLACE FUNCTION public.person_retention_categories() RETURNS TABLE(
      entity_type text,kind text,retain_when text,recipient_join text,until_sql text,coherent_sql text,access_sql text)
      LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $catalog$
      SELECT * FROM public.person_retention_categories_before0218()
      UNION ALL SELECT 'settlement_run','FINALIZED_OWNERSHIP',
        $q$t.status='finalized' AND t.run_type='WEG_JAHRESABRECHNUNG'$q$,
        $q$JOIN public.settlement_run_recipient r ON r.settlement_run_id=t.id
          JOIN public.owner_profile p ON p.id=r.owner_profile_id AND p.person_id=$2$q$,
        $q$public.retention_source_until('settlement_run',to_jsonb(t))$q$,
        $q$t.organization_id=$1 AND r.organization_id=$1 AND p.organization_id=$1$q$,
        $q$public.financial_scope_access($1,'settlement_run',t.id,$3)$q$;
    $catalog$;
    ''')
    assert plan.count(PLAN_MARKER) == 1
    op.execute(plan.replace(PLAN_MARKER, PLAN_EDGE + PLAN_MARKER))


def upgrade():
    op.execute(r'''
    ALTER TABLE settlement_run_resolution
      ADD CONSTRAINT uq_settlement_run_resolution_organization_run UNIQUE(organization_id,settlement_run_id);

    CREATE TABLE settlement_run_recipient (
      settlement_run_id uuid NOT NULL,
      organization_id uuid NOT NULL REFERENCES organization(id),
      unit_id uuid NOT NULL,
      owner_profile_id uuid NOT NULL,
      owner_name text NOT NULL CHECK (btrim(owner_name)<>''),
      amount numeric(14,2) NOT NULL,
      PRIMARY KEY(settlement_run_id,unit_id,owner_profile_id),
      FOREIGN KEY(organization_id,settlement_run_id)
        REFERENCES settlement_run_resolution(organization_id,settlement_run_id),
      FOREIGN KEY(organization_id,unit_id) REFERENCES unit(organization_id,id),
      FOREIGN KEY(organization_id,owner_profile_id) REFERENCES owner_profile(organization_id,id)
    );
    CREATE INDEX ix_settlement_run_recipient_owner ON settlement_run_recipient(organization_id,owner_profile_id);

    CREATE FUNCTION guard_settlement_run_recipient() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE ok boolean;
    BEGIN
      IF TG_OP='INSERT' AND NEW.organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN
        SELECT true INTO ok
          FROM public.settlement_run_resolution l
          JOIN public.settlement_run s ON s.organization_id=l.organization_id AND s.id=l.settlement_run_id
          JOIN public.unit u ON u.organization_id=s.organization_id AND u.property_id=s.property_id AND u.id=NEW.unit_id
          WHERE l.organization_id=NEW.organization_id AND l.settlement_run_id=NEW.settlement_run_id
            AND s.run_type='WEG_JAHRESABRECHNUNG' AND s.status='finalized'
            AND EXISTS(SELECT 1 FROM jsonb_array_elements(s.snapshot_payload->'result'->'units') pu
                WHERE pu->>'unit_id'=NEW.unit_id::text)
            AND EXISTS(SELECT 1 FROM public.ownership_history h
                WHERE h.organization_id=l.organization_id AND h.unit_id=NEW.unit_id
                  AND h.owner_profile_id=NEW.owner_profile_id AND h.corrected_at IS NULL
                  AND h.valid_from<=l.resolution_date AND (h.valid_to IS NULL OR l.resolution_date<h.valid_to));
      END IF;
      IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'A recipient of the Abrechnungsspitze is written once with the resolution link of a finalized statement: an owner of one of its units on the day of the resolution'
          USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION guard_settlement_run_recipient() FROM PUBLIC;

    CREATE FUNCTION check_settlement_run_recipients() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    BEGIN
      IF EXISTS(SELECT 1 FROM public.settlement_run s
          CROSS JOIN LATERAL jsonb_array_elements(s.snapshot_payload->'result'->'units') pu
          WHERE s.organization_id=NEW.organization_id AND s.id=NEW.settlement_run_id
            AND (NOT EXISTS(SELECT 1 FROM public.settlement_run_recipient r
                  WHERE r.settlement_run_id=s.id AND r.unit_id=(pu->>'unit_id')::uuid)
              OR (SELECT sum(r.amount) FROM public.settlement_run_recipient r
                  WHERE r.settlement_run_id=s.id AND r.unit_id=(pu->>'unit_id')::uuid)
                 IS DISTINCT FROM (pu->>'abrechnungsspitze')::numeric)) THEN
        RAISE EXCEPTION 'The recipients of a linked statement are the owners of every unit on the day of the resolution, their shares adding up to the Abrechnungsspitze of the unit'
          USING ERRCODE='23514';
      END IF;
      IF EXISTS(SELECT 1 FROM public.settlement_run_recipient r
          JOIN public.settlement_run_resolution l
            ON l.organization_id=r.organization_id AND l.settlement_run_id=r.settlement_run_id
          WHERE r.organization_id=NEW.organization_id AND r.settlement_run_id=NEW.settlement_run_id
            AND r.xmin::text<>l.xmin::text) THEN
        RAISE EXCEPTION 'A recipient of the Abrechnungsspitze is written once, in the transaction of the resolution link of its statement'
          USING ERRCODE='23514';
      END IF;
      RETURN NULL;
    END $$;
    REVOKE ALL ON FUNCTION check_settlement_run_recipients() FROM PUBLIC;

    ALTER TABLE settlement_run_recipient ENABLE ROW LEVEL SECURITY;
    ALTER TABLE settlement_run_recipient FORCE ROW LEVEL SECURITY;
    GRANT SELECT,INSERT ON settlement_run_recipient TO app_rw;
    CREATE TRIGGER a_organization_lifecycle BEFORE INSERT OR UPDATE OR DELETE ON settlement_run_recipient
      FOR EACH ROW EXECUTE FUNCTION public.organization_lifecycle_guard();
    CREATE TRIGGER guard_settlement_run_recipient BEFORE INSERT OR UPDATE OR DELETE ON settlement_run_recipient
      FOR EACH ROW EXECUTE FUNCTION guard_settlement_run_recipient();
    CREATE CONSTRAINT TRIGGER settlement_run_recipients_complete AFTER INSERT ON settlement_run_recipient
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_settlement_run_recipients();
    CREATE CONSTRAINT TRIGGER settlement_run_recipients_complete AFTER INSERT ON settlement_run_resolution
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_settlement_run_recipients();
    CREATE POLICY settlement_run_recipient_read ON settlement_run_recipient FOR SELECT USING (
      organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid
      AND EXISTS(SELECT 1 FROM settlement_run s
        WHERE s.organization_id=settlement_run_recipient.organization_id
          AND s.id=settlement_run_recipient.settlement_run_id));
    CREATE POLICY settlement_run_recipient_insert ON settlement_run_recipient FOR INSERT WITH CHECK (
      organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid
      AND scope_actor_role(organization_id) IN ('OWNER_ADMIN','CLERK')
      AND EXISTS(SELECT 1 FROM settlement_run_resolution l
        WHERE l.organization_id=settlement_run_recipient.organization_id
          AND l.settlement_run_id=settlement_run_recipient.settlement_run_id)
      AND financial_scope_access(organization_id,'settlement_run',settlement_run_id,'approve'));
    ''')
    retention()


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM settlement_run_recipient)
      THEN RAISE EXCEPTION 'Cannot discard the recipients of resolved statements'; END IF; END $$""")
    retention(reverse=True)
    op.execute("""
    DROP TRIGGER settlement_run_recipients_complete ON settlement_run_resolution;
    DROP TABLE settlement_run_recipient;
    DROP FUNCTION guard_settlement_run_recipient(),check_settlement_run_recipients();
    ALTER TABLE settlement_run_resolution DROP CONSTRAINT uq_settlement_run_resolution_organization_run;
    """)
