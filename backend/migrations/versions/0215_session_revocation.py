"""Signing out ends the presented session on the server (issue #741).

The session cookie is a signed token that stays valid until its maximum age. Sign-out only cleared the browser's
cookie, so a copy of the token (a stolen cookie, a second tab, a proxy log) kept its access. Advancing the user's
``session_version`` would end the sign-out's session but also every other session of the user and would reset what
the cooling-off rules and the password-change flow read it for, so the sign-out records the one session instead.

``session_revocation`` holds one row per signed-out session: the SHA-256 digest of the token's random id (never the
token), the user it belonged to and the moment the token stops verifying anyway (``expires_at``, the token's own
expiry plus a fixed clock margin), after which the row has no effect and is deleted by the next sign-out of the
organization. ``get_current_user`` refuses a token whose digest is present, in the statement that already reads the
deletion state and the second factor, so a request costs one more primary-key lookup and no round trip. Tokens issued
before this revision carry no id; the application identifies such a token by the digest of its signed part (payload
and timestamp), which is the same for every text of the cookie that verifies as that token (the signature is decoded
leniently: extra padding and the last character's ignored bits give other texts). It stays valid until its own
expiry and is revocable like any other.

Tenant data like the neighbouring auth tables: ``organization_id``, a composite key to the user (deleted with it),
row-level security with the organization policy, and the lifecycle guard trigger. The runtime role reads the
organization's rows (the check needs them and the cleanup must see them), inserts a row only for the current user and
deletes a row only after it has expired, so no request path can sign a revoked token back in. The 0189 exemption of
the lifecycle guard is extended to this table while the organization is in the cooling-off period of its deletion:
signing out must stay possible, and the revocation must be recorded, or a copy of the token would work in the one
period where the account is most exposed. After the erasure the table is refused like every other (and the
application records nothing then: the session is unusable by then). The retention catalog classifies the table as
``delete`` (the runtime role may delete under a permissive policy and no DELETE trigger other than the lifecycle guard
exists), so organization erasure removes the rows; the import admission ignores them (everyone who ever signed out
has one) and the organization export leaves the table out (the exclusion list of ``inventory()``, credential
infrastructure like the second-factor tables), so an archive never names it.

The 0147 guard and import-admission bodies are replaced, not edited, as 0184, 0185, 0188 and 0189 did. The downgrade
refuses while a revocation is live: dropping the table would make a signed-out token valid again. Expired rows are no
loss and are discarded with the table.

Revision ID: 0215
Revises: 0214
Create Date: 2026-11-29
"""
from alembic import op
from sqlalchemy import text

revision = "0215"
down_revision = "0214"
branch_labels = None
depends_on = None


def patch_import_admission(reverse=False):
    """Revocation rows are account state, not data: they must not make an organization non-empty for archive
    import (like invitations, assents, confirmations and factors). The 0147-owned body is replaced here, not edited."""
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.organization_import_admission(uuid,jsonb)'::regprocedure)")
    )
    before = "'user_second_factor','user_recovery_code'"
    after = "'user_second_factor','user_recovery_code','session_revocation'"
    if reverse:
        before, after = after, before
        if before not in definition and after in definition:
            return
    assert definition.count(before) == 1
    op.execute(definition.replace(before, after))


def patch_lifecycle_guard(reverse=False):
    """While the deletion is in cooling-off, writes to this table pass: sign-out records a revocation and removes
    expired ones. The clause stands before the state list, so the text of 0189 stays contiguous for its own
    downgrade. The 0147-owned body is replaced here, not edited."""
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.organization_lifecycle_guard()'::regprocedure)")
    )
    anchor = "          AND d.status IN ('cooling_off','deleted_pending_retention')\n"
    before = "WHERE d.organization_id=org\n" + anchor
    after = (
        "WHERE d.organization_id=org\n"
        "          AND NOT (d.status='cooling_off' AND TG_TABLE_NAME='session_revocation')\n" + anchor
    )
    if reverse:
        before, after = after, before
        if before not in definition and after in definition:
            return
    assert definition.count(before) == 1
    op.execute(definition.replace(before, after))


def upgrade():
    op.execute("""
    CREATE TABLE public.session_revocation (
      organization_id uuid NOT NULL REFERENCES public.organization(id) ON DELETE RESTRICT,
      user_id uuid NOT NULL,
      token_digest bytea NOT NULL CHECK (octet_length(token_digest)=32),
      expires_at timestamptz NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      PRIMARY KEY (organization_id,token_digest),
      FOREIGN KEY (organization_id,user_id) REFERENCES public."user"(organization_id,id) ON DELETE CASCADE
    );
    CREATE INDEX ix_session_revocation_expiry ON public.session_revocation(organization_id,expires_at);
    ALTER TABLE public.session_revocation ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.session_revocation FORCE ROW LEVEL SECURITY;
    -- The check at every request and the cleanup read the organization's rows (digests of random ids).
    CREATE POLICY session_revocation_read ON public.session_revocation FOR SELECT TO app_rw
      USING (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid);
    -- A session is ended by its own user (the sign-out names the user of the signed cookie).
    CREATE POLICY session_revocation_insert ON public.session_revocation FOR INSERT TO app_rw
      WITH CHECK (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid
        AND user_id = NULLIF(current_setting('app.current_user_id',true),'')::uuid);
    -- Only an expired revocation can go: no request path can make a signed-out token valid again.
    CREATE POLICY session_revocation_delete ON public.session_revocation FOR DELETE TO app_rw
      USING (organization_id = NULLIF(current_setting('app.current_org_id',true),'')::uuid
        AND expires_at < now());
    REVOKE ALL ON public.session_revocation FROM PUBLIC,app_rw,app_worker,app_review;
    GRANT SELECT, INSERT, DELETE ON public.session_revocation TO app_rw;
    CREATE TRIGGER a_organization_lifecycle BEFORE INSERT OR UPDATE OR DELETE ON public.session_revocation
      FOR EACH ROW EXECUTE FUNCTION public.organization_lifecycle_guard();
    """)
    patch_lifecycle_guard()
    patch_import_admission()


def downgrade():
    op.execute("""
    LOCK TABLE public.session_revocation IN ACCESS EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS(SELECT 1 FROM public.session_revocation WHERE expires_at > now()) THEN
        RAISE EXCEPTION '0215 downgrade would resurrect signed-out sessions';
      END IF;
    END $$;
    """)
    patch_import_admission(reverse=True)
    patch_lifecycle_guard(reverse=True)
    op.execute("DROP TABLE public.session_revocation;")
