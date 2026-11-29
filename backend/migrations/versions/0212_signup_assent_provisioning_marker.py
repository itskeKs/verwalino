"""The signup assent trigger records assent only for the delete that provisioning names (issue #744).

Revision 0185's trigger ``record_signup_assent()`` fires before every DELETE of a ``signup_request`` row and took the
delete for the provisioning one when a user with the request's address had ``created_at >= transaction_timestamp()``.
``user.created_at`` is ``now()`` of the inserting transaction, so a user with the same address that another transaction
created and committed after a transaction started, and before it deleted an old request (the expiry cleanup of 0144,
run by the hosted worker), passed that test: the cleanup recorded the terms and AV-Vertrag versions of a request that
user never submitted as that user's assent.

``provision_organization()`` (0144) now names its delete: right before it deletes the request it sets the
transaction-local setting ``app.signup_provisioning`` to ``<request id>:<organization id>`` (the organization that
``bootstrap_organization_admin()`` has just created for it) and clears it right after. The trigger records assent only
when the setting names the request being deleted, and only for the user with the request's address in the named
organization; if that user is missing it refuses, so a provisioning never ends without its two assent rows. Every other
delete (expiry cleanup, rehearsals) passes without a row. The runtime roles can set the setting themselves, but they
cannot learn a request id: they hold no privilege on ``signup_request`` and no definer returns one.

Both bodies are patched in place (``CREATE OR REPLACE`` from ``pg_get_functiondef``), so owner, ``SECURITY DEFINER``,
``search_path``, ``row_security`` and ACL stay as they are, and no trigger is created or dropped: the retention catalog
of 0147 sees the same tables. Nothing is stored in a table; ``downgrade()`` restores both previous bodies exactly.

Revision ID: 0212
Revises: 0211
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0212"
down_revision: Union[str, None] = "0211"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (function signature, text before, text after); each anchor occurs exactly once in the body.
PATCHES = (
    ("public.provision_organization(text,text)",
     """DELETE FROM public.signup_request WHERE id=pending.id;""",
     """-- Names this delete for record_signup_assent() (0212).
      PERFORM set_config('app.signup_provisioning',pending.id::text||':'||org::text,true);
      DELETE FROM public.signup_request WHERE id=pending.id;
      PERFORM set_config('app.signup_provisioning','',true);"""),
    ("public.record_signup_assent()",
     """DECLARE admin_user public."user"%ROWTYPE;
    BEGIN
      SELECT * INTO admin_user FROM public."user" u
        WHERE u.email=OLD.email_normalized AND u.created_at>=transaction_timestamp()
        ORDER BY u.created_at DESC LIMIT 1;
      IF admin_user.id IS NULL THEN RETURN OLD; END IF;""",
     """DECLARE admin_user public."user"%ROWTYPE;
      provisioning text := COALESCE(current_setting('app.signup_provisioning',true),'');
    BEGIN
      -- Only the delete that provision_organization() names records assent:
      -- '<request id>:<organization id>'; every other delete passes (0212).
      IF split_part(provisioning,':',1)<>OLD.id::text THEN RETURN OLD; END IF;
      SELECT * INTO admin_user FROM public."user" u
        WHERE u.organization_id=split_part(provisioning,':',2)::uuid
          AND u.email=OLD.email_normalized;
      IF admin_user.id IS NULL THEN RAISE EXCEPTION 'Signup refused'; END IF;"""),
)


def patch_functions(reverse=False):
    for signature, before, after in PATCHES:
        definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))
        old, new = (after, before) if reverse else (before, after)
        assert definition.count(old) == 1, signature
        op.execute(definition.replace(old, new))


def upgrade() -> None:
    patch_functions()


def downgrade() -> None:
    # Restoring the previous bodies discards no state, so there is nothing to refuse.
    patch_functions(reverse=True)
