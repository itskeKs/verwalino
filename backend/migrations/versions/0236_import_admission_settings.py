"""Saved Mahneinstellungen or AI settings do not make an organization non-empty for archive import (issue #416).

`organization_import_admission(uuid,jsonb)` (0147) counts every public table with an `organization_id` except a list of
account and credential tables, and an import into an organization with any counted row is refused with 409
„Daten können nur in eine leere Organisation importiert werden.“. `dunning_settings` (0174) and
`organization_ai_settings` (0178) were not on that list, so an administrator who saved the Mahneinstellungen or the
organization's AI settings in a new organization could no longer restore an archive into it, and no screen removes
either row. Both are settings an administrator may save before importing, not records: the revision appends them to the
exclusion list. A property or any other record still makes the organization non-empty. The function keeps its
signature, owner, `SECURITY DEFINER`, pinned `search_path`, `row_security`, volatility, grants and its answer (the
boolean and the collisions of the administrator's own identities).

What the import does with the rows is application code: an archived `dunning_settings` row replaces the destination's
row in the import's transaction (the archive wins); without an archived row the saved policy stays. AI settings are
never exported, so an import leaves them as they are.

The 0147 body is replaced on its present text, as 0184, 0185, 0186, 0188 and 0215 did: the end of the exclusion list
that 0215 left must occur exactly once and the new names must not be there yet, otherwise the revision stops instead of
patching an unexpected text or applying itself twice. `downgrade()` restores the exact text of 0235 under the same
conditions. No row changes in either direction.

Revision ID: 0236
Revises: 0235
Create Date: 2026-12-10
"""
from alembic import op
from sqlalchemy import text

revision = "0236"
down_revision = "0235"
branch_labels = None
depends_on = None

EXCLUSIONS_0235 = "'user_second_factor','user_recovery_code','session_revocation')"
EXCLUSIONS_0236 = "'user_second_factor','user_recovery_code','session_revocation','dunning_settings','organization_ai_settings')"


def replace_exclusions(before, after):
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.organization_import_admission(uuid,jsonb)'::regprocedure)")
    )
    if definition.count(before) != 1 or after in definition:
        raise RuntimeError("organization_import_admission does not have the expected text; nothing was changed")
    op.execute(definition.replace(before, after))


def upgrade():
    replace_exclusions(EXCLUSIONS_0235, EXCLUSIONS_0236)


def downgrade():
    replace_exclusions(EXCLUSIONS_0236, EXCLUSIONS_0235)
