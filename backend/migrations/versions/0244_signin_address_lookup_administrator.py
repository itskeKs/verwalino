"""Bind the sign-in address lookup of the runtime to the organization's current administrator (#1362).

`signup_email_registered(text)` (0144) answers for any address whether it is the sign-in address of a user of any
organization, with row security off. Revision 0183 granted it to `app_rw` (`app_worker` inherits the grant), so every
runtime role could ask it for any address outside the throttle of the invitation form and outside an import. The two
runtime callers, the invitation (`POST /api/users/invitations`) and the organization import, now ask
`signin_address_taken(org, address)`. It answers like the lookup, but only the current administrator of the organization
it is called for, in an `app_rw` session: every other call is refused with SQLSTATE 42501 and one constant message,
whatever the address. The definer functions that use the lookup (signup, invitation acceptance, provisioning) run with
their owner's rights and need no grant. The downgrade drops the function and restores the 0183 grant.

Revision ID: 0244
Revises: 0243
"""
from alembic import op

revision = '0244'
down_revision = '0243'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE FUNCTION public.signin_address_taken(org uuid, address text) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    BEGIN
      IF session_user<>'app_rw' OR org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR public.scope_actor_role(org) IS DISTINCT FROM 'OWNER_ADMIN' THEN
        RAISE EXCEPTION 'Current administrator required' USING ERRCODE='42501'; END IF;
      RETURN public.signup_email_registered(address);
    END $$;
    REVOKE ALL ON FUNCTION public.signin_address_taken(uuid,text) FROM PUBLIC,app_rw,app_worker,app_review;
    GRANT EXECUTE ON FUNCTION public.signin_address_taken(uuid,text) TO app_rw;
    REVOKE ALL ON FUNCTION public.signup_email_registered(text) FROM PUBLIC,app_rw,app_worker,app_review;
    """)


def downgrade():
    op.execute("""
    GRANT EXECUTE ON FUNCTION public.signup_email_registered(text) TO app_rw;
    DROP FUNCTION public.signin_address_taken(uuid,text);
    """)
