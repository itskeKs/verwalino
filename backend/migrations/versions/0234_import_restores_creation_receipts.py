"""The organization export carries every creation receipt and CSV import batch, and the import restores them for their actor (#750, ADR 0016).

A property created in the property form keeps a ``property_creation_receipt`` and a CSV master-data import keeps a
``master_import_batch`` (and a receipt for every property it created). ``master_delete_reference_kind`` (0137) refuses to
delete a property, unit or person that one of them names with "An immutable creation or import receipt retains this
record.". The import left both tables out, so the restored records could be deleted. Their insert policies
``property_creation_insert`` (0061) and ``master_import_insert`` (0134) bind ``actor_user_id`` to the signed-in user, and the
archived actor is an inactive placeholder after an import whenever the importing administrator does not carry the archived
actor's sign-in address (the source organization lives on, or its address was taken), so the restore of such a row was
refused (sqlstate 42501). The actor stays the archived actor: the row is restored with the placeholder as ``actor_user_id``,
never with the importing administrator, who made neither request.

The condition ``actor_user_id = signed-in user`` of each policy gets exactly one alternative: the import is restoring this
very row. The import says so in one transaction-local setting per table, the pattern of
``app.organization_import_scope_binding`` (0200): ``app.organization_import_property_creation_receipt`` and
``app.organization_import_master_import_batch``, each a JSON object with the ``actor_user_id`` and the ``request_key`` of the
row, set around that one insert and reset after it. Neither table has an ``id`` column; within the organization the actor
and the request key are the primary key, so the setting names exactly one row. The alternative is the function
``import_restores_receipt(receipt, organization, actor, request_key)``; each policy passes its own table name, so a table's
guard reads only its own setting. It accepts only when the setting names this actor and this request key, the actor is a
placeholder of this organization (an inactive account whose password is the unusable ``!`` the import and an organization's
deletion write; a colleague deactivated in the user list keeps their password and is no placeholder) and the signed-in user
is an active administrator of it. A missing, empty or malformed setting, one of another shape and an unknown table name
answer false and never raise, so the policy refuses with its own error. Every other condition of each policy is unchanged
and still holds for the signed-in user: the organization, the role administrator or clerk, and for a creation receipt the
``prepare`` right on its property. The function reads ``user`` with definer rights (like ``scope_actor_role``); only the
runtime role may execute it.

The import can only restore what the archive holds, and the read policies ``property_creation_read`` (0061) and
``master_import_read`` (0134) show a row to its own actor only, while the export reads under the exporting administrator's
row-level security. So the condition ``actor_user_id = signed-in user`` of each read policy gets exactly one alternative
too: ``organization_export_reads(organization)``, true only while the transaction-local setting ``app.organization_export``
names this organization and the signed-in user is an active administrator of it (``scope_actor_role``, which also requires
the session's organization). Only the organization export sets it, around its one snapshot statement, and resets it right
after. Every other condition of each read policy is unchanged; a clerk, a reader, a deactivated administrator and a session
of another organization read what they read before, with or without the setting, and so does an administrator outside the
export. The function runs with the caller's rights and only the runtime role may execute it.

No table, trigger or column is added and no DELETE trigger changes, so the retention catalog of 0147 is unchanged. No row is
read or rewritten by the migration and no data can be lost: ``downgrade()`` restores the policies of 0061 and 0134 and drops
both functions, and needs no data check (a restored receipt stays a valid row of its table); an import then refuses a
receipt of another actor again, and an export carries the exporting administrator's own receipts only. Existing receipts
are unchanged.

Revision ID: 0234
Revises: 0233
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0234"
down_revision: Union[str, None] = "0233"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FUNCTION = """
CREATE FUNCTION import_restores_receipt(receipt text, org uuid, actor uuid, request uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE restored jsonb;
BEGIN
  IF receipt='property_creation_receipt' THEN
    restored:=NULLIF(current_setting('app.organization_import_property_creation_receipt',true),'')::jsonb;
  ELSIF receipt='master_import_batch' THEN
    restored:=NULLIF(current_setting('app.organization_import_master_import_batch',true),'')::jsonb;
  ELSE
    RETURN false;
  END IF;
  RETURN COALESCE(restored->>'actor_user_id'=actor::text AND restored->>'request_key'=request::text
    AND public.scope_actor_role(org)='OWNER_ADMIN'
    AND EXISTS(SELECT 1 FROM public."user" u WHERE u.organization_id=org AND u.id=actor
      AND NOT u.is_active AND u.password_hash='!'),false);
EXCEPTION WHEN data_exception THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION import_restores_receipt(text,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION import_restores_receipt(text,uuid,uuid,uuid) TO app_rw;
"""

# The organization export reads every creation receipt and CSV import batch of its organization: the setting names the
# organization, and the signed-in user is its active administrator.
EXPORT_FUNCTION = """
CREATE FUNCTION organization_export_reads(org uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
  SELECT COALESCE(current_setting('app.organization_export',true)=org::text
    AND public.scope_actor_role(org)='OWNER_ADMIN',false)
$$;
REVOKE ALL ON FUNCTION organization_export_reads(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION organization_export_reads(uuid) TO app_rw;
"""

TENANT = "organization_id=NULLIF(current_setting('app.current_org_id',true),'')::uuid"
ACTOR = "actor_user_id=NULLIF(current_setting('app.current_user_id',true),'')::uuid"
# (table, policy, the conditions after the actor's as 0061 and 0134 wrote them)
POLICIES = (
    ('property_creation_receipt', 'property_creation_insert',
     "scope_actor_role(organization_id) IN ('OWNER_ADMIN','CLERK') AND property_master_access(organization_id,property_id,'prepare')"),
    ('master_import_batch', 'master_import_insert', "scope_actor_role(organization_id) IN ('OWNER_ADMIN','CLERK')"),
)
READ_POLICIES = (
    ('property_creation_receipt', 'property_creation_read', 'scope_actor_role(organization_id) IS NOT NULL'),
    ('master_import_batch', 'master_import_read', "scope_actor_role(organization_id) IN ('OWNER_ADMIN','CLERK')"),
)


def upgrade() -> None:
    op.execute(FUNCTION)
    op.execute(EXPORT_FUNCTION)
    for table, policy, rest in POLICIES:
        op.execute(f"""ALTER POLICY {policy} ON {table} WITH CHECK ({TENANT}
          AND ({ACTOR} OR import_restores_receipt('{table}',organization_id,actor_user_id,request_key)) AND {rest})""")
    for table, policy, rest in READ_POLICIES:
        op.execute(f"ALTER POLICY {policy} ON {table} USING ({TENANT} AND ({ACTOR} OR organization_export_reads(organization_id)) AND {rest})")


def downgrade() -> None:
    # The texts of 0061 and 0134.
    for table, policy, rest in POLICIES:
        op.execute(f"ALTER POLICY {policy} ON {table} WITH CHECK ({TENANT} AND {ACTOR} AND {rest})")
    for table, policy, rest in READ_POLICIES:
        op.execute(f"ALTER POLICY {policy} ON {table} USING ({TENANT} AND {ACTOR} AND {rest})")
    op.execute("DROP FUNCTION organization_export_reads(uuid)")
    op.execute("DROP FUNCTION import_restores_receipt(text,uuid,uuid,uuid)")
