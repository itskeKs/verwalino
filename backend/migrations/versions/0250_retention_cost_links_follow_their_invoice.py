"""Keep every allocation cost through its invoice's final retention end (#1465).

An invoice follows each invoice that supersedes it and raises the primary cost through its foreign
key. Other costs of the allocation have no such foreign key: document_cost_link is a child of both the cost and
the allocation set, and the set is a child of the invoice. The foreign keys therefore do not carry
the invoice deadline back to those costs. The source deadline seeds the cost from the invoice's own date, before closure.
An invoice of 2019 ends in 2027, its replacement of 2021 ends in 2029; when the plan is read in 2020,
the undated link has an end of 2028 (#1340), which can conceal the missing edge on later reading days.

The edge raises the record and person ends of already retained costs to the invoice's respective
ends, just as the foreign key to the primary cost does. Each pass counts strictly increasing updates;
only finitely many deadlines exist, and closure can propagate them through the existing dependencies.
No row is added to the plan, no legal basis or eligibility is changed, and the COST_ENTRY_VENDOR
category stays unchanged (reviewed allocation costs carry no vendor). No stored rows, tables, triggers,
policies or privileges change. No DELETE trigger is added, so the 0147 retention catalog stays
unchanged. Downgrade restores the exact function text of 0249.

Revision ID: 0250
Revises: 0249
"""
from alembic import op
from sqlalchemy import text

revision = '0250'
down_revision = '0249'
branch_labels = None
depends_on = None

SIGNATURE = 'public.organization_retention_plan(uuid)'
ANCHOR = '        FOR fk IN SELECT child.relname child,parent.relname parent,\n'
EDGE = """        -- Every cost an allocation set links to its source invoice is kept, with its person end, as long as that invoice, as the
        -- cost the invoice names by its foreign key is; the invoice follows each invoice that replaced it (#1465).
        UPDATE pg_temp.organization_retention_work AS existing
          SET retention_until=GREATEST(existing.retention_until,d.record_end),
            person_until=GREATEST(existing.person_until,d.person_end)
          FROM (SELECT jsonb_build_object('id',l.cost_entry_id) AS key,max(w.retention_until) AS record_end,
              max(w.person_until) AS person_end
            FROM public.document_cost_link l JOIN pg_temp.organization_retention_work w
              ON w.entity='invoice_document' AND w.identity=jsonb_build_object('id',l.source_document_id)
            WHERE l.organization_id=org GROUP BY l.cost_entry_id) d
          WHERE existing.entity='cost_entry' AND existing.identity=d.key
            AND (existing.retention_until<d.record_end
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,d.person_end));
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""


def _require(condition, fragment):
    # A plain assert would vanish under `python -O` and record the revision without changing the function.
    if not condition:
        raise RuntimeError(f'organization_retention_plan does not have the expected text around: {fragment[:80]!r}')


def patched(definition, *, reverse=False):
    _require(definition.count(ANCHOR) == 1, ANCHOR)
    _require(definition.count(EDGE) == int(reverse), EDGE)
    if reverse:
        _require(definition.count(EDGE + ANCHOR) == 1, EDGE)
        return definition.replace(EDGE + ANCHOR, ANCHOR)
    return definition.replace(ANCHOR, EDGE + ANCHOR)


def _patch(*, reverse=False):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': SIGNATURE})
    op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
