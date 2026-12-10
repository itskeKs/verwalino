"""The retention end of a statement's link to its resolution follows the day of the resolution (issue #1038).

`retention_base_until(item)` (0160, patched by 0232) is the one place that turns the dates of a retained row into its retention
end: `retention_until` if the row stores one, else the end of the eighth year after the year of the first date it finds among
`period_end`, the later of `invoice_date` and `service_period_to`, `issue_date`, `value_date`, `created_at` and `registered_at`,
else after the year of today in German time. `retention_source_until(entity, item)` (0160) starts from it and adds the dates of a
row's retained sources; `organization_retention_plan` reads every retained row through it. Two rows of a statement's resolution
had no date it reads:

* `settlement_run_resolution` (0214), the link of a finalized WEG annual statement to the resolution that resolved its
  Abrechnungsspitze, whose only date is `resolution_date`, the frozen day of the resolution;
* `settlement_run_recipient` (0218), the owners of each unit on that day, frozen with the link in the same transaction, which has
  no date at all.

So the plan gave both the end of the year of the day it ran plus eight years, the recipients raised their link to it, and the
dependency loop raised the statement, the resolution and the meeting: their retention end moved with the day on which the deletion
preview, the erasure or a test read the plan.

This revision makes both follow the day of the resolution. `retention_base_until` reads `resolution_date` after `registered_at`
and before today, so the link is kept to the end of the year of its resolution plus eight years (a resolution of 20.04.2027 keeps
the link to 31.12.2035); `retention_source_until` gives a recipient the end of its link, the recipients being part of the link.
The statement, the resolution and the meeting follow by the existing dependency rule (ADR-0012). The place in the precedence
changes no other row: the only other table with a `resolution_date`, `resolution_register_entry` (0167), has a `created_at`,
which is found first, so an entry keeps its present end; every row with one of the earlier dates keeps its end; a row whose
`resolution_date` is missing or empty, and a recipient without a link (which its foreign key excludes), fall back to today as
before.

Both functions are patched in their present text with `CREATE OR REPLACE FUNCTION` (read back with `pg_get_functiondef`, so the
owner, `SECURITY DEFINER`, the pinned settings, the volatility and the grants stay as they are); each replaced piece must occur
exactly once and the new text must not be there yet, otherwise the revision stops. `organization_retention_plan` is unchanged;
a recipient costs one lookup of its link by primary key. No row is rewritten (neither table stores an end), no table, trigger or
policy is added and no DELETE trigger changes, so the retention catalog of 0147 is unchanged.

`downgrade()` replaces the pieces back, so both functions are the texts of 0234 again; no data is involved.

Revision ID: 0235
Revises: 0234
Create Date: 2026-12-10
"""
from alembic import op
from sqlalchemy import text

revision = '0235'
down_revision = '0234'
branch_labels = None
depends_on = None

TODAY = "(now() AT TIME ZONE 'Europe/Berlin')::date))::integer+8"
NEXT_SOURCE = "      ELSIF entity_type='economic_plan_line' THEN\n"
RECIPIENT = """      ELSIF entity_type='settlement_run_recipient' THEN
        -- The owners of the day of the resolution are frozen with the link (#901) and kept as long as it.
        deadline:=COALESCE((SELECT public.retention_base_until(to_jsonb(l)) FROM public.settlement_run_resolution l
          WHERE l.organization_id=org AND l.settlement_run_id=(item->>'settlement_run_id')::uuid),deadline);
"""
# function -> (text of 0234, text of 0235); each new text contains its old one exactly once.
CHANGES = {
    'retention_base_until(jsonb)': (TODAY, "NULLIF(item->>'resolution_date','')::date," + TODAY),
    'retention_source_until(text,jsonb)': (NEXT_SOURCE, RECIPIENT + NEXT_SOURCE),
}


def patched(definition, before, after, *, reverse=False):
    """The function text with the piece replaced; stops when the piece is not there exactly once or the revision is applied."""
    source, target = (after, before) if reverse else (before, after)
    assert definition.count(source) == 1, source
    assert reverse or after not in definition, after
    return definition.replace(source, target)


def _patch(*, reverse=False):
    for signature, (before, after) in CHANGES.items():
        definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                          {'signature': f'public.{signature}'})
        op.execute(patched(definition, before, after, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
