"""The retention ends of a statement's link to its resolution and of its computation receipts follow their own dates (issue #1038).

`retention_base_until(item)` (0160, patched by 0232) is the one place that turns the dates of a retained row into its retention
end: `retention_until` if the row stores one, else the end of the eighth year after the year of the first date it finds among
`period_end`, the later of `invoice_date` and `service_period_to`, `issue_date`, `value_date`, `created_at` and `registered_at`,
else after the year of today in German time. `retention_source_until(entity, item)` (0160) starts from it and adds the dates of a
row's retained sources; `organization_retention_plan` reads every retained row through it and raises the ancestors of each row to
its end. Three retained tables of a finalized statement had no date it reads:

* `settlement_run_resolution` (0214), the link of a finalized WEG annual statement to the resolution that resolved its
  Abrechnungsspitze, whose only date is `resolution_date`, the frozen day of the resolution;
* `settlement_run_recipient` (0218), the owners of each unit on that day, frozen with the link in the same transaction, which has
  no date at all;
* `financial_computation_receipt` (0115), written by every computation and finalization of a statement or plan through the app,
  whose only date is the stamp `recorded_at`; it is the only table of the schema with a `recorded_at`.

So the plan gave all three the end of the year of the day it ran plus eight years, and the dependency loop raised the statement,
the resolution and the meeting to it: their retention end moved with the day on which the deletion preview, the erasure or a test
read the plan.

This revision makes them follow their own dates. `retention_base_until` reads `recorded_at` (in German time, like `created_at`
and `registered_at`) and then `resolution_date` after `registered_at` and before today. `retention_source_until` keeps the link
and each recipient to the later of the end of the resolution and the end of their statement (`period_end`), so a statement 2026
resolved on 20.11.2025 keeps both to 31.12.2034 and one resolved on 20.04.2027 to 31.12.2035; and it keeps a receipt to the later
of its recording and the end of the statement or plan it computed, so a receipt written in 2026 for a plan of 2030 is kept to
31.12.2038. The statement, the resolution and the meeting follow by the existing dependency rule (ADR-0012). The statement's end
is read with `retention_base_until` from its own row, not through the plan, so no function calls itself and nothing reads today.
The places in the precedence change no other row: the only other table with a `resolution_date`, `resolution_register_entry`
(0167), has a `created_at`, which is found first, so an entry keeps its present end; every row with one of the earlier dates keeps
its end; a row whose `resolution_date` and `recorded_at` are missing or empty, and a recipient without a link (which its foreign
key excludes), fall back to today as before.

Both functions are patched in their present text with `CREATE OR REPLACE FUNCTION` (read back with `pg_get_functiondef`, so the
owner, `SECURITY DEFINER`, the pinned settings, the volatility and the grants stay as they are); each replaced piece must occur
exactly once and the new text must not be there yet, otherwise the revision stops. `organization_retention_plan` is unchanged; a
link or recipient costs one lookup of the link and its statement by primary key, a receipt one lookup of its statement or plan.
No row is rewritten (none of the three tables stores an end), no table, trigger or policy is added and no DELETE trigger changes,
so the retention catalog of 0147 is unchanged.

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

ZONE = "'Europe/Berlin'"
TODAY = f"(now() AT TIME ZONE {ZONE})::date))::integer+8"
DATES = f"(NULLIF(item->>'recorded_at','')::timestamptz AT TIME ZONE {ZONE})::date,NULLIF(item->>'resolution_date','')::date,"
NEXT_SOURCE = "      ELSIF entity_type='economic_plan_line' THEN\n"
SOURCES = """      ELSIF entity_type IN ('settlement_run_resolution','settlement_run_recipient') THEN
        -- The link and the owners of the day of the resolution frozen with it (#901) are kept to the later of the end of the
        -- resolution and the end of their statement.
        deadline:=COALESCE((SELECT GREATEST(public.retention_base_until(to_jsonb(l)),public.retention_base_until(to_jsonb(s)))
          FROM public.settlement_run_resolution l JOIN public.settlement_run s ON s.organization_id=l.organization_id
            AND s.id=l.settlement_run_id
          WHERE l.organization_id=org AND l.settlement_run_id=(item->>'settlement_run_id')::uuid),deadline);
      ELSIF entity_type='financial_computation_receipt' THEN
        -- The evidence of a computation is kept at least as long as the statement or plan it computed.
        deadline:=GREATEST(deadline,
          (SELECT public.retention_base_until(to_jsonb(s)) FROM public.settlement_run s
            WHERE s.organization_id=org AND s.id=(item->>'settlement_run_id')::uuid),
          (SELECT public.retention_base_until(to_jsonb(p)) FROM public.economic_plan p
            WHERE p.organization_id=org AND p.id=(item->>'economic_plan_id')::uuid));
"""
# function -> (text of 0234, text of 0235); each new text contains its old one exactly once.
CHANGES = {
    'retention_base_until(jsonb)': (TODAY, DATES + TODAY),
    'retention_source_until(text,jsonb)': (NEXT_SOURCE, SOURCES + NEXT_SOURCE),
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
