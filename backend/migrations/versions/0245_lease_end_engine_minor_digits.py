"""Read an engine minor of any number of digits in the lease end credit reader (#1367).

`lease_end_credit_inputs` (0242) takes the minor of a finalized statement's engine version with the pattern
`^m3[.]([1-9])[.]0$`, which matches one digit. A statement finalized under m3.10.0 gave no minor, the reader answered
it as incomplete booking history and every lease end edit after it was refused. The pattern now reads
`[1-9][0-9]*`: every version of one digit yields the same minor as before, so no statement of m3.9.0 or earlier is
classified differently and nothing is recomputed; only versions of two or more digits, which read as unknown, are read.

Replace the live function in place to preserve its owner, grants and security settings, as 0243 does. Downgrade
restores the one-digit pattern, which reads m3.10.0 and later as unknown again; it loses no data.

Revision ID: 0245
Revises: 0244
"""
from alembic import op
from sqlalchemy import text

revision = '0245'
down_revision = '0244'
branch_labels = None
depends_on = None

SIGNATURE = 'public.lease_end_credit_inputs(uuid,uuid,date,bigint,text[])'
ONE_DIGIT_MINOR = "substring(r.engine_version FROM '^m3[.]([1-9])[.]0$')::integer AS minor"
ANY_DIGIT_MINOR = "substring(r.engine_version FROM '^m3[.]([1-9][0-9]*)[.]0$')::integer AS minor"


def replace_minor_pattern(before, after):
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{SIGNATURE}'::regprocedure)"))
    if definition.count(before) != 1 or after in definition:
        raise RuntimeError('lease_end_credit_inputs does not have the expected text')
    op.execute(definition.replace(before, after))


def upgrade():
    replace_minor_pattern(ONE_DIGIT_MINOR, ANY_DIGIT_MINOR)


def downgrade():
    replace_minor_pattern(ANY_DIGIT_MINOR, ONE_DIGIT_MINOR)
