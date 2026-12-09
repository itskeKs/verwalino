"""The database refuses an issued unit notice frozen to other owners than those of its unit (issue #1210, follow-up of #1127).

Revision 0230 lets an owner notice concern a unit and all its owners. Once issued, the owners are the ids frozen into
`frozen_display_names->'values'->'owner_profile_ids'`: access (`dunning_notice_contact_access`), erasure and retention
(`person_retention_categories`, `organization_retention_plan`) and the mailing follow that list and not the ownership
history. Its CHECK `ck_dunning_notice_unit_owners` asserts only the shape (a non-empty list of uuid strings), so a list
that names one of two owners, an unknown id, a profile of another unit or of another organization was accepted, and the
every-owner rule rested on the service alone.

This revision adds the rule to the database. The AFTER trigger `dunning_unit_frozen_owners` runs for a row that is issued
and names a unit:

* At the issue, the UPDATE that turns a draft into an issued notice, the frozen list must be exactly the answer of
  `dunning_notice_owner_ids(org,unit,'draft',NULL,items)`, the one function that reads "the owners of the unit on the due
  days of the items" for a draft (0230). The day rule is that function's, and so the service's, which freezes that answer:
  the due day of an item is its due date, else the first of its month; the owners of a day are the uncorrected ownership
  rows holding it (`valid_from` inclusive, `valid_to` exclusive, ADR 0006); several days give the union of their owners, and
  a day without an owner, an item without a day or a list of no items give no owners at all and refuse every list. A list
  that names one of two owners, an extra or unknown id, an owner of another unit or a profile of another organization is
  refused (the function reads the ownership rows of the notice's organization only, and their owner profiles are bound to
  it by composite keys, 0140).
* A row INSERTed already issued is a restored original: the service never inserts one, the organization import does. It is
  not judged against the ownership history of today, because a correction made after the issue supersedes rows, and the
  original of a notice that was right then would look wrong now and could not be restored. It is refused only for what
  no history can explain: an owner named twice.
* The refusal is SQLSTATE 23514 with the constraint name `dunning_unit_frozen_owners`. A draft, a tenant notice and an
  owner notice of one owner (no unit) are not touched, and an issued notice never meets the rule again.

The trigger function is SECURITY INVOKER: it reads no table itself. The ownership rows are read by
`dunning_notice_owner_ids`, a SECURITY DEFINER function with row security off that filters by the organization, so the
answer does not depend on which user issues or on what that user may see. Like `authorize_dunning_write` the rule does
not apply without an organization setting (`app.current_org_id`): only a role that bypasses row security works there,
and the function answers nothing for another organization anyway.

Existing rows: the upgrade neither examines nor changes any row, for the reason above: the owners at the day of an old
issue cannot be derived from today's ownership history, and an issued notice is GoBD-immutable, so a refusal of the upgrade
would have no way out. The rule starts with the next issue; what is issued stays as it is.

No table, no DELETE trigger and no policy is added, so the retention catalog of 0147 is unchanged (a trigger on INSERT or
UPDATE does not protect a DELETE).

`downgrade()` drops the trigger and its function; no data is involved.

Revision ID: 0231
Revises: 0230
Create Date: 2026-12-09
"""
from alembic import op

revision = '0231'
down_revision = '0230'
branch_labels = None
depends_on = None

SIGNATURE = 'public.trg_dunning_unit_frozen_owners()'
TRIGGER = 'dunning_unit_frozen_owners'


def upgrade():
    op.execute(rf"""
    CREATE FUNCTION {SIGNATURE} RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
    DECLARE owners uuid[]; frozen uuid[];
    BEGIN
      -- An issued notice meets the rule once, when it becomes issued.
      IF TG_OP='UPDATE' AND OLD.status='issued' THEN RETURN NEW; END IF;
      -- As authorize_dunning_write: no organization setting means a role outside row security, not the runtime.
      IF NULLIF(current_setting('app.current_org_id',true),'') IS NULL THEN RETURN NEW; END IF;
      -- The shape (a non-empty list of uuid strings) is the CHECK ck_dunning_notice_unit_owners', which ran before this trigger.
      SELECT array_agg(f::uuid ORDER BY f::uuid) INTO frozen
        FROM jsonb_array_elements_text(NEW.frozen_display_names->'values'->'owner_profile_ids') f;
      -- The owners of the unit at the issue; a row inserted already issued is a restored original and is not compared with them.
      IF TG_OP='UPDATE' THEN
        owners:=public.dunning_notice_owner_ids(NEW.organization_id,NEW.unit_id,'draft',NULL,NEW.included_items);
      END IF;
      IF cardinality(frozen) IS DISTINCT FROM (SELECT count(DISTINCT o) FROM unnest(frozen) o)
        OR (TG_OP='UPDATE' AND (owners IS NULL OR frozen IS DISTINCT FROM owners)) THEN
        RAISE EXCEPTION 'The frozen owners of an issued unit dunning notice are not the owners of its unit (id=%)', NEW.id
          USING ERRCODE='23514',CONSTRAINT='{TRIGGER}';
      END IF;
      RETURN NEW;
    END $$;
    REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;
    CREATE TRIGGER {TRIGGER} AFTER INSERT OR UPDATE ON public.dunning_notice FOR EACH ROW
      WHEN (NEW.unit_id IS NOT NULL AND NEW.status='issued') EXECUTE FUNCTION {SIGNATURE};
    """)


def downgrade():
    op.execute(f"""
    DROP TRIGGER {TRIGGER} ON public.dunning_notice;
    DROP FUNCTION {SIGNATURE};
    """)
