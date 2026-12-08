"""Reminder fees of owner notices are held per WEG property and level, with the date of the owners' resolution (issue #1054).

Until now an owner notice took the fee of the organization's dunning settings (0,00 / 2,50 / 2,50 EUR by default), although
nothing says on what basis an owner owes a reminder fee: in a WEG the owners decide it. The owner decision of 2026-12-01 on
#785 (question 8), a product rule subject to confirmation by a specialist, is that an owner notice carries the fee that the
owners of its property resolved for its level, with the date of the resolution, and no fee where none is held. The fees of
the settings stay what they are for tenants.

The new table `weg_dunning_fee` holds one row per property and level (`UNIQUE(organization_id, property_id, level)`): the
amount (not negative, two decimals; a row of 0,00 is a resolved fee of nothing and is told apart from no row only by its
date) and `resolved_on`, the date of the resolution. A composite foreign key binds the row to its property and its
organization, so no row can name a property of another organization. Row-level security is that of `dunning_settings`, the
neighbouring organization table: a row is read by every member of the organization and written by its administrator only. The
policies do not call `property_master_access`: a fee is configuration that every owner notice of the organization must read (a
reader that cannot see a row would read an unknown fee as 0,00 EUR), the API resolves the property in the organization and
checks its master-data right before it reads or writes (404 otherwise), and a function that 0061 drops stays free of a dependent
object. `app_rw` has DELETE as on `dunning_settings`, so that the organization's erasure removes the rows (the retention
catalog of 0147 classifies a table without a runtime DELETE as retained); no DELETE trigger is added besides the lifecycle
guard that every organization table carries and that the catalog exempts, so the catalog classifies the table as `delete`
and no existing table changes its disposition. The organization export and import carry the table like every other
table with an `organization_id`.

`upgrade()` creates no row: no property holds a fee, so from the release on an owner notice carries no fee until a fee is
held. Issued notices keep their stored amounts, and so do drafts made before (the stored amounts are frozen at creation and
not read again at the issue). The date of the resolution of a new notice is stored in its first frozen item (the internal key
`_dunning_fee_resolved_on`, next to the property key of #616), which the immutability trigger of the notice already freezes; no
column of `dunning_notice` changes.

`downgrade()` refuses while any fee is held, because the 0228 runtime cannot represent it and the rows would be lost, and
otherwise drops the table. The 0228 runtime keeps working on a 0229 database: it charges owners the fee of the settings as
before, and it shows the internal key of a notice made after this revision among that notice's items; 0228 stays an accepted
source.

Revision ID: 0229
Revises: 0228
Create Date: 2026-12-08
"""
from alembic import op

revision = '0229'
down_revision = '0228'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
      CREATE TABLE public.weg_dunning_fee (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        organization_id uuid NOT NULL REFERENCES public.organization(id) ON DELETE RESTRICT,
        property_id uuid NOT NULL,
        level smallint NOT NULL CONSTRAINT ck_weg_dunning_fee_level CHECK (level BETWEEN 1 AND 3),
        amount numeric(14,2) NOT NULL CONSTRAINT ck_weg_dunning_fee_amount CHECK (amount >= 0 AND amount <> 'NaN'),
        resolved_on date NOT NULL,
        CONSTRAINT uq_weg_dunning_fee_property_level UNIQUE (organization_id, property_id, level),
        CONSTRAINT fk_weg_dunning_fee_property FOREIGN KEY (organization_id, property_id)
          REFERENCES public.property(organization_id, id) ON DELETE RESTRICT
      );
      ALTER TABLE public.weg_dunning_fee ENABLE ROW LEVEL SECURITY;
      ALTER TABLE public.weg_dunning_fee FORCE ROW LEVEL SECURITY;
      CREATE POLICY weg_dunning_fee_read ON public.weg_dunning_fee FOR SELECT TO app_rw
        USING (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid);
      CREATE POLICY weg_dunning_fee_admin ON public.weg_dunning_fee FOR ALL TO app_rw
        USING (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid
          AND public.scope_actor_role(organization_id) = 'OWNER_ADMIN')
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid
          AND public.scope_actor_role(organization_id) = 'OWNER_ADMIN');
      REVOKE ALL ON public.weg_dunning_fee FROM PUBLIC, app_worker, app_review;
      GRANT SELECT, INSERT, UPDATE, DELETE ON public.weg_dunning_fee TO app_rw;
      CREATE TRIGGER a_organization_lifecycle BEFORE INSERT OR UPDATE OR DELETE ON public.weg_dunning_fee
        FOR EACH ROW EXECUTE FUNCTION public.organization_lifecycle_guard();
    """)


def downgrade():
    op.execute("""
      DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM public.weg_dunning_fee) THEN
          RAISE EXCEPTION 'Downgrade would discard held reminder fees of WEG properties';
        END IF;
      END $$;
      DROP TABLE public.weg_dunning_fee;
    """)
