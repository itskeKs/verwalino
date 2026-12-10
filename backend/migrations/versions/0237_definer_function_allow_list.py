"""The runtime roles execute only the SECURITY DEFINER functions the runtime calls (issue #972).

A definer function runs with its owner's rights and, in this schema, with row security off. ``app_rw`` (and
``app_worker``, which inherits it) could execute 225 of them, so organization isolation rested on each one checking its
own arguments, and no list said which of them the application calls. The allow-list in
``backend/tests/test_definer_function_acl.py`` now names, per runtime role, every definer function that role may
execute, the file of the runtime or the row-level security policy that calls it, and how the function binds the
caller's organization; the test fails for a definer function a runtime role can execute without an entry.

Thirteen definer functions that ``app_rw`` could execute are called by no file of the runtime, no row-level security
policy, view, constraint, default, index or trigger condition, and no invoker function (all of those run with the
caller's rights and need its EXECUTE). They are called only by other definer functions, which run with the owner's
rights, or by nothing:

* ``app_auth_lookup(text)`` and ``app_validate_session(uuid,uuid)`` (0027): the sign-in and every request call their
  successors ``app_auth_lookup_versioned(text)`` and ``app_validate_session_versioned(uuid,uuid,integer)`` (0138),
  which call them inside;
* ``classified_finance_before_special_levy(uuid,uuid)`` (0127): the kept body of ``property_has_classified_finance``,
  which calls it;
* both overloads of ``dunning_legacy_subject_clear`` (0039, 0230): called by ``dunning_scope_access``,
  ``dunning_history_complete``, ``dunning_unit_history_complete`` and the trigger ``authorize_dunning_write``;
* ``intake_actor_access(uuid,uuid,uuid,boolean)`` and ``intake_batch_access(uuid,uuid,boolean)`` (0093): called by the
  intake definers (``create_intake_batch``, ``intake_original_access``, ``source_partition_access``, ...);
* ``organization_deletion_preview(uuid)`` (0147): called by ``organization_request_deletion`` and
  ``organization_confirm_deletion``, which return its answer;
* ``report_scope_source_access(uuid,uuid,text)`` (0127): the runtime calls its six-argument overload (0199;
  ``DunningScopeService``, ``FinancialScopeService``), which keeps its grant, and that overload and
  ``special_levy_list_scopes`` call the three-argument function inside;
* ``scoped_effects_enabled(uuid)`` (0041): called by ``has_scope_capability_at_mode``;
* ``financial_property_settlement_start_month(uuid,uuid)`` (0182) and ``property_source_classification_access(uuid,uuid)``
  and ``property_source_classification_content_access(uuid,uuid)`` (0056): called by nothing.

This revision revokes EXECUTE on the thirteen from ``app_rw``; afterwards a call as ``app_rw`` (or ``app_worker``) is
refused with SQLSTATE 42501 for an organization's real ids and for guesses alike. Their owner, definer rights,
``search_path``, ``row_security``, bodies and the definer functions that call them are untouched: nothing is created,
replaced or dropped, in particular no trigger (so the retention catalog of 0147 sees the same tables), and no row
changes. ``app_rw`` was the only grantee besides the owner of each; ``downgrade()`` grants EXECUTE to ``app_rw`` again.

Revision ID: 0237
Revises: 0236
Create Date: 2026-12-10
"""
from alembic import op

revision = "0237"
down_revision = "0236"
branch_labels = None
depends_on = None

REVOKED = (
    "public.app_auth_lookup(text)",
    "public.app_validate_session(uuid,uuid)",
    "public.classified_finance_before_special_levy(uuid,uuid)",
    "public.dunning_legacy_subject_clear(uuid,uuid,uuid)",
    "public.dunning_legacy_subject_clear(uuid,uuid,uuid,uuid)",
    "public.financial_property_settlement_start_month(uuid,uuid)",
    "public.intake_actor_access(uuid,uuid,uuid,boolean)",
    "public.intake_batch_access(uuid,uuid,boolean)",
    "public.organization_deletion_preview(uuid)",
    "public.property_source_classification_access(uuid,uuid)",
    "public.property_source_classification_content_access(uuid,uuid)",
    "public.report_scope_source_access(uuid,uuid,text)",
    "public.scoped_effects_enabled(uuid)",
)


def upgrade():
    for signature in REVOKED:
        op.execute(f"REVOKE EXECUTE ON FUNCTION {signature} FROM app_rw")


def downgrade():
    for signature in REVOKED:
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_rw")
