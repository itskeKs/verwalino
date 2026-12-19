"""Bind visual extract content reads to the caller's organization before lookup (#1342).

Replace the live function in place to preserve its owner, grants and security
settings. Downgrade restores the lookup from revision 0117.

Revision ID: 0243
Revises: 0242
"""
from alembic import op
from sqlalchemy import text

revision = '0243'
down_revision = '0242'
branch_labels = None
depends_on = None

UNCHECKED_LOOKUP = """BEGIN
  SELECT * INTO artifact FROM public.visual_extract_artifact WHERE organization_id=org AND id=target;"""
CHECKED_LOOKUP = """BEGIN
  IF session_user <> 'app_rw' THEN
    RAISE EXCEPTION 'Interactive runtime required' USING ERRCODE='42501';
  END IF;
  PERFORM public.lock_intake(org);
  SELECT * INTO artifact FROM public.visual_extract_artifact WHERE organization_id=org AND id=target;"""


def replace_lookup(before, after):
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.visual_extract_content(uuid,uuid)'::regprocedure)")
    )
    if definition.count(before) != 1 or after in definition:
        raise RuntimeError('visual_extract_content does not have the expected text')
    op.execute(definition.replace(before, after))


def upgrade():
    replace_lookup(UNCHECKED_LOOKUP, CHECKED_LOOKUP)


def downgrade():
    replace_lookup(CHECKED_LOOKUP, UNCHECKED_LOOKUP)
