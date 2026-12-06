"""Refuse a new special levy allocation on an ownership row that was corrected before the levy (issue #765).

An ownership row that is corrected (0190) stays in the history beside its replacement, and every
calculation reads the uncorrected rows. The levy service already allocates from the uncorrected
rows of the due date only, and a move of an allocation (0191) must name an uncorrected row. The
deferred check of ``validate_special_levy_total`` was lenient in one place: the counting rows of a
levy created in the same transaction could name a corrected row, so that an archive restores a
levy whose allocation still names the row it was calculated from (a correction that left the
owners and shares of the due date as they were does not move the allocation). Only the service
stopped a levy from being allocated to a corrected row.

The check now accepts a corrected row only when its correction came at or after the creation of
the levy: the row the levy was calculated from, corrected afterwards. A levy that is created now
cannot have been calculated from a row that was already corrected, so a counting row naming one
is refused at commit for every insert that leaves the levy's ``created_at`` to the database (a
direct write that dates the levy before the correction is not caught). The archived time of the
levy and the archived time of the correction keep a restore of an earlier state exact. A row that is superseded in the
transaction that creates it is still not checked (0191), and a moved allocation still needs an
uncorrected row.

Revision ID: 0219
Revises: 0218
"""
from alembic import op
from sqlalchemy import text

revision = '0219'
down_revision = '0218'
branch_labels = None
depends_on = None

CREATION_ACCEPTS_CORRECTED = "AND (created OR h.corrected_at IS NULL)"
ONLY_AFTER_THE_LEVY = "AND (h.corrected_at IS NULL OR (created AND h.corrected_at>=l.created_at))"


def patch_total_check(reverse=False):
    definition = op.get_bind().scalar(text("SELECT pg_get_functiondef('validate_special_levy_total()'::regprocedure)"))
    before, after = (ONLY_AFTER_THE_LEVY, CREATION_ACCEPTS_CORRECTED) if reverse else (CREATION_ACCEPTS_CORRECTED, ONLY_AFTER_THE_LEVY)
    if definition.count(before) != 1:
        raise RuntimeError('Unexpected special levy total check; repair forward')
    op.execute(definition.replace(before, after, 1))


def upgrade():
    patch_total_check()


def downgrade():
    patch_total_check(reverse=True)
