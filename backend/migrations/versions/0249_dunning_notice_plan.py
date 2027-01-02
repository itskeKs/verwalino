"""Keep the chosen economic plan on owner drafts without an accounting scope (#1439).

The account read at issue needs the same plan for credit weights and for the Soll of months outside the frozen items.
Scoped drafts keep the plan in their scope context; unscoped ones keep it on the notice. A plan-less or pre-0249 draft
has a null plan. No backfill can infer the plan that an existing draft was made with. The plan is frozen with the issued
notice and kept through the existing foreign-key retention closure.

Revision ID: 0249
Revises: 0248
Create Date: 2026-12-21
"""
from alembic import op
from sqlalchemy import text

revision = '0249'
down_revision = '0248'
branch_labels = None
depends_on = None

FUNCTION = 'trg_dunning_notice_immutability()'
PLAN_GUARD = """        IF OLD.status = 'issued' AND NEW.economic_plan_id IS DISTINCT FROM OLD.economic_plan_id THEN
            RAISE EXCEPTION 'Immutability: Cannot change economic_plan_id on issued dunning_notice (id=%)', OLD.id;
        END IF;
"""
# Keep this guard before the 0129 interest guard, which that revision's rehearsal removes and reinserts before RETURN.
INTEREST_GUARD_START = """        IF OLD.status = 'issued' AND (
            NEW.interest_amount IS DISTINCT FROM OLD.interest_amount OR
"""


def _patch_immutability(adding):
    connection = op.get_bind()
    definition = connection.scalar(text(f"SELECT pg_get_functiondef('{FUNCTION}'::regprocedure)"))
    if adding:
        if definition.count(INTEREST_GUARD_START) != 1 or PLAN_GUARD in definition:
            raise RuntimeError(f'{FUNCTION} is not the function text that the release chain produced; refusing to rewrite it')
        definition = definition.replace(INTEREST_GUARD_START, PLAN_GUARD + INTEREST_GUARD_START)
    else:
        if definition.count(PLAN_GUARD) != 1:
            raise RuntimeError(f'{FUNCTION} lacks the guard of the plan; refusing to rewrite it')
        definition = definition.replace(PLAN_GUARD, '')
    connection.execute(text(definition))


def upgrade():
    op.execute('LOCK TABLE public.dunning_notice IN ACCESS EXCLUSIVE MODE')
    op.execute("""
        ALTER TABLE dunning_notice ADD COLUMN economic_plan_id uuid;
        ALTER TABLE dunning_notice ADD CONSTRAINT fk_dunning_notice_economic_plan
          FOREIGN KEY(organization_id,economic_plan_id) REFERENCES economic_plan(organization_id,id);
        CREATE INDEX ix_dunning_notice_economic_plan ON dunning_notice(organization_id,economic_plan_id);
        ALTER TABLE dunning_notice ADD CONSTRAINT ck_dunning_notice_plan_unit
          CHECK(economic_plan_id IS NULL OR unit_id IS NOT NULL);
    """)
    _patch_immutability(True)


def downgrade():
    op.execute('LOCK TABLE public.dunning_notice IN ACCESS EXCLUSIVE MODE')
    op.execute("""DO $$ DECLARE n_blocking bigint; BEGIN
        SELECT count(*) INTO n_blocking FROM public.dunning_notice
          WHERE economic_plan_id IS NOT NULL AND (status = 'issued' OR cancelled_at IS NOT NULL);
        IF n_blocking > 0 THEN
            RAISE EXCEPTION 'Cannot downgrade 0249: stored plans of % issued or cancelled notices would be lost', n_blocking;
        END IF;
    END $$""")
    _patch_immutability(False)
    op.execute("""
        DROP INDEX ix_dunning_notice_economic_plan;
        ALTER TABLE dunning_notice DROP CONSTRAINT ck_dunning_notice_plan_unit;
        ALTER TABLE dunning_notice DROP CONSTRAINT fk_dunning_notice_economic_plan;
        ALTER TABLE dunning_notice DROP COLUMN economic_plan_id;
    """)
