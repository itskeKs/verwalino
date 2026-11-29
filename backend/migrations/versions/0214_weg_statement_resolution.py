"""The accepted resolution that resolved a finalized WEG annual statement's Abrechnungsspitze (issue #900).

A finalized Jahresabrechnung is frozen by ``trg_settlement_run_immutability`` (0012, patched in 0150): only
``superseded_by_id`` may still change, so a resolution reference cannot be a column of ``settlement_run``. The owners'
meeting resolves the statement after it was finalized (owner decision on #788, 2026-11-23, "Erst festschreiben"), so
the link is a row of its own, written once and never changed or removed (GoBD):

* ``settlement_run_resolution``: one row per statement (``settlement_run_id`` is the key), organization-scoped with
  composite foreign keys to ``settlement_run`` and ``resolution`` (which gains ``UNIQUE(organization_id,id)`` for it);
* ``resolution_date``: the day of the resolution, frozen when the row is written: the date of the resolution's entry in
  the Beschluss-Sammlung, the date of its meeting when it has none (owner decision on #900, 2026-11-28). The guard sets
  it; a caller's value is ignored;
* the guard refuses any row but one that names a finalized WEG_JAHRESABRECHNUNG and an adopted (``ANGENOMMEN``)
  resolution of a meeting of the statement's property in the same organization, the signed-in one, whose day is
  settled (the resolution is entered in the Beschluss-Sammlung or its meeting was held: a planned meeting's date can
  still change, and the day is frozen with the link), and refuses every UPDATE and DELETE. Every refusal is the same
  error, so the definer lookup answers nothing about other organizations' rows;
* row-level security: a link is visible with its statement; writing one needs an administrator or clerk with the
  ``approve`` capability of the statement's accounting scope (as finalizing does) who may read the resolution. The
  resolution check goes through ``settlement_run_resolution_readable()``, whose body calls 0066's
  ``property_meeting_access()``, so the policy does not depend on that function (as 0127's ``special_levy_sources()``)
  and the downgrade of 0066 can still drop it.

The guard refuses DELETE, so the retention catalog of 0147 classifies the new table as ``retain`` (its rows are
evidence of a finalized statement, which is retained); no existing table gains a DELETE trigger. The table has no text
column. ``downgrade()`` refuses while a link exists.

Revision ID: 0214
Revises: 0213
"""
from alembic import op

revision = '0214'
down_revision = '0213'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE resolution ADD CONSTRAINT uq_resolution_organization_id UNIQUE(organization_id,id);

    CREATE TABLE settlement_run_resolution (
      settlement_run_id uuid PRIMARY KEY,
      organization_id uuid NOT NULL REFERENCES organization(id),
      resolution_id uuid NOT NULL,
      resolution_date date NOT NULL,
      FOREIGN KEY(organization_id,settlement_run_id) REFERENCES settlement_run(organization_id,id),
      FOREIGN KEY(organization_id,resolution_id) REFERENCES resolution(organization_id,id)
    );
    CREATE INDEX ix_settlement_run_resolution_resolution ON settlement_run_resolution(organization_id,resolution_id);

    CREATE FUNCTION guard_settlement_run_resolution() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE day date;
    BEGIN
      IF TG_OP='INSERT' AND NEW.organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid THEN
        SELECT COALESCE((SELECT e.resolution_date FROM public.resolution_register_entry e
            WHERE e.organization_id=r.organization_id AND e.resolution_id=r.id
            ORDER BY e.sequence_number LIMIT 1), m.meeting_date)
          INTO day
          FROM public.settlement_run s
          JOIN public.resolution r ON r.organization_id=s.organization_id AND r.id=NEW.resolution_id
          JOIN public.owners_meeting m ON m.organization_id=r.organization_id AND m.id=r.meeting_id
          WHERE s.organization_id=NEW.organization_id AND s.id=NEW.settlement_run_id
            AND s.run_type='WEG_JAHRESABRECHNUNG' AND s.status='finalized'
            AND m.property_id=s.property_id AND r.result='ANGENOMMEN'
            AND (m.status='HELD' OR EXISTS(SELECT 1 FROM public.resolution_register_entry e
                 WHERE e.organization_id=r.organization_id AND e.resolution_id=r.id));
      END IF;
      IF day IS NULL THEN
        RAISE EXCEPTION 'A statement is linked once to an adopted resolution of its property after it is finalized, and the resolution is entered in the Beschluss-Sammlung or belongs to a held meeting'
          USING ERRCODE='23514';
      END IF;
      NEW.resolution_date:=day;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION guard_settlement_run_resolution() FROM PUBLIC;

    CREATE FUNCTION settlement_run_resolution_readable(org uuid, resolution uuid) RETURNS boolean
      LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,pg_temp AS $$
    BEGIN
      RETURN public.property_meeting_access(org,'resolution',resolution,'read');
    END $$;
    REVOKE ALL ON FUNCTION settlement_run_resolution_readable(uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION settlement_run_resolution_readable(uuid,uuid) TO app_rw;

    ALTER TABLE settlement_run_resolution ENABLE ROW LEVEL SECURITY;
    ALTER TABLE settlement_run_resolution FORCE ROW LEVEL SECURITY;
    GRANT SELECT,INSERT ON settlement_run_resolution TO app_rw;
    CREATE TRIGGER a_organization_lifecycle BEFORE INSERT OR UPDATE OR DELETE ON settlement_run_resolution
      FOR EACH ROW EXECUTE FUNCTION public.organization_lifecycle_guard();
    CREATE TRIGGER guard_settlement_run_resolution BEFORE INSERT OR UPDATE OR DELETE ON settlement_run_resolution
      FOR EACH ROW EXECUTE FUNCTION guard_settlement_run_resolution();
    CREATE POLICY settlement_run_resolution_read ON settlement_run_resolution FOR SELECT USING (
      organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid
      AND EXISTS(SELECT 1 FROM settlement_run s
        WHERE s.organization_id=settlement_run_resolution.organization_id AND s.id=settlement_run_id));
    CREATE POLICY settlement_run_resolution_insert ON settlement_run_resolution FOR INSERT WITH CHECK (
      organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid
      AND scope_actor_role(organization_id) IN ('OWNER_ADMIN','CLERK')
      AND EXISTS(SELECT 1 FROM settlement_run s
        WHERE s.organization_id=settlement_run_resolution.organization_id AND s.id=settlement_run_id)
      AND financial_scope_access(organization_id,'settlement_run',settlement_run_id,'approve')
      AND settlement_run_resolution_readable(organization_id,resolution_id));
    """)


def downgrade():
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM settlement_run_resolution)
      THEN RAISE EXCEPTION 'Cannot discard the resolution links of finalized statements'; END IF; END $$""")
    op.execute("""
    DROP TABLE settlement_run_resolution;
    DROP FUNCTION guard_settlement_run_resolution(),settlement_run_resolution_readable(uuid,uuid);
    ALTER TABLE resolution DROP CONSTRAINT uq_resolution_organization_id;
    """)
