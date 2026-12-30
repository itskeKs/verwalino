"""Allow review decisions to settle and reopen all declaration blockers (#1593).

Extend only the two managed code lists. The review transaction, actor and
resolution metadata checks stay in place. Downgrade restores the exact former
definitions and preserves recorded resolutions.
"""
from alembic import op
from sqlalchemy import text

revision = '0255'
down_revision = '0254'
branch_labels = None
depends_on = None

SIGNATURES = (
    'public.apply_declaration_issue_revalidation(uuid,uuid,integer,jsonb)',
    'public.apply_declaration_review_before_context(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)',
)
ANCHOR = "'DUPLICATE_RULE_SUBJECT',"
CODES = (
    'EVIDENCE_QUOTE_NOT_FOUND',
    'EVIDENCE_PAGE_OUT_OF_RANGE',
    'UNKNOWN_RULE_RELATION_TARGET',
    'EFFECTIVE_RULE_CONFLICT_UNRESOLVED',
    'ASSIGNMENT_UNIT_REFERENCE_INVALID',
    'AMBIGUOUS_UNIT_MATCH',
    'MEA_CANONICAL_SCALE_UNCONFIRMED',
    'VISION_RENDER_UNAVAILABLE',
)
ADDITION = ''.join(f"'{code}'," for code in CODES)


def patched(definition, *, reverse=False):
    if definition.count(ANCHOR) != 1 or any(definition.count(f"'{code}'") != int(reverse) for code in CODES):
        raise RuntimeError('Unexpected managed declaration blocker list')
    if reverse:
        if definition.count(ANCHOR + ADDITION) != 1:
            raise RuntimeError('Unexpected order of managed declaration blockers')
        return definition.replace(ANCHOR + ADDITION, ANCHOR)
    return definition.replace(ANCHOR, ANCHOR + ADDITION)


def _patch(*, reverse=False):
    for signature in SIGNATURES:
        definition = op.get_bind().scalar(
            text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'), {'signature': signature}
        )
        op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
