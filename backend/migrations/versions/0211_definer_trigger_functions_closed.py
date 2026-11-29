"""No role but the owner executes a SECURITY DEFINER trigger function (issue #719).

Three trigger functions in ``public`` run with their owner's rights and row security off, and the runtime role could
execute them:

* ``guard_reserve_ledger()`` and ``guard_reserve_payment_evidence()`` (0149) kept the default ACL of ``CREATE FUNCTION``,
  EXECUTE for PUBLIC, because the revision did not revoke it;
* ``sepa_identity_guard()`` (0133) was revoked from PUBLIC and then granted to ``app_rw`` by name, together with the
  access helpers that the row-level security policies of the SEPA tables call, which the runtime role does need.

The other 101 definer trigger functions had EXECUTE revoked from everyone but their owner when they were created. A
trigger fires without the caller holding EXECUTE, and a trigger function cannot be called directly ("trigger functions
can only be called as triggers"), so for these three the privilege bought nothing but a probe: ``app_rw`` has the TEMP
privilege, so it can create a temporary table with the columns the function reads, attach the function to it as a
trigger and insert rows that name another organization's ids. The function looks them up with its owner's rights and
row security off, and its pass or refusal tells the caller whether a guessed foreign row exists or matches. As
organization B, with a draft settlement run, a new bank movement and a tenant of organization A: the ledger guard
accepted an opening entry for A's draft run and refused one for a random run id, the evidence guard accepted the release
of a draft payout bound to A's new bank movement and refused a random one, the SEPA guard accepted a mandate of A's
tenant on A's account and refused a random tenant (one bit per guess, ids are UUIDs).

This revision revokes EXECUTE on the three functions from PUBLIC and from ``app_rw`` (so also from ``app_worker``, which
inherits it, and ``app_review``). Afterwards ``CREATE TRIGGER`` on a temporary table is refused for the runtime role with
SQLSTATE 42501 for a real row and a guess alike. The functions, their owner, definer rights, ``search_path``,
``row_security = off`` and bodies are untouched, and so are the triggers: nothing is created, dropped or replaced, in
particular no DELETE trigger, so the retention catalog of 0147 sees the same tables. ``CREATE OR REPLACE FUNCTION``
keeps an ACL (0154 and 0161 replaced the ledger guard that way), a ``DROP`` and ``CREATE`` resets it; the catalog tests
in ``backend/tests/test_definer_function_acl.py`` fail for any later revision that reopens one of them.

Nothing is stored or changed in a table, and no data can be lost. ``downgrade()`` grants what the function had before:
EXECUTE to PUBLIC for the two reserve guards (0149 left the default ACL), EXECUTE to ``app_rw`` for the SEPA guard (0133).
Postgres stores a granted default as an explicit ACL, not as NULL, so the stored ``proacl`` of the two reserve guards
reads ``{app_migrator=X/app_migrator,=X/app_migrator}`` afterwards instead of NULL; the grantees, which is what the
privilege is, are the same.

Revision ID: 0211
Revises: 0210
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0211"
down_revision: Union[str, None] = "0210"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Function and the grantees of EXECUTE that it has to lose (besides its owner) to be restored by downgrade().
CLOSED_FUNCTIONS = (
    ("public.guard_reserve_ledger()", "PUBLIC"),
    ("public.guard_reserve_payment_evidence()", "PUBLIC"),
    ("public.sepa_identity_guard()", "app_rw"),
)


def upgrade() -> None:
    for signature, _ in CLOSED_FUNCTIONS:
        # A trigger fires without EXECUTE; the owner keeps it.
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC, app_rw")


def downgrade() -> None:
    for signature, grantee in CLOSED_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {grantee}")
