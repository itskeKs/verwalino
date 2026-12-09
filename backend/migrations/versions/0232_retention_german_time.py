"""The SQL that works out a retention end decides the year and the day in German time (issue #1209, owner decision on #749).

The owner decided on 2026-12-01 that German time decides every booking year and every end of a retention period; the Python
side reads `app.engine.booking_day` since PR #1203. Three SQL functions still read the database session's day, which is UTC on
the server:

* `retention_base_until(item)` (0160, the one place that turns the dates of a retained row into its retention end) took the year
  of a row without a business date from `created_at::timestamptz::date` or `registered_at::timestamptz::date`, and of a row
  without any date from `CURRENT_DATE`. A retained row stamped on 01.01. between 00:00 and 01:00 German time (still 31.12. in
  UTC) got the end of the old year plus eight years, one year short. `organization_retention_plan` and
  `person_retention_categories` read the end of every retained row and of every person it binds through this function
  (`retention_source_until`, 0160), so the plan, the deletion preview, the status of a person and the erasure run all inherited
  the short end.
* `organization_deletion_preview(org)` (0147, patched by 0148) counted the persons whose retention end is `>= CURRENT_DATE`.
* `apply_person_privacy(org,person,command)` (0069, patched by 0161) compared a lease or ownership end `valid_to > CURRENT_DATE`
  and a retention end `until_date >= CURRENT_DATE`.

The erasure run itself compares on `booking_date(now)` in Python, so for the hour after German midnight the preview, the privacy
command and the run named different days.

This revision changes the three functions and nothing else. The year and the day are taken in `Europe/Berlin`:
`(<timestamptz> AT TIME ZONE 'Europe/Berlin')::date` for a stamp, `(now() AT TIME ZONE 'Europe/Berlin')::date` for today. `now()`
is the transaction start, as `CURRENT_DATE` was, so a function that runs several comparisons sees one day. Each function is
patched in its present text with `CREATE OR REPLACE FUNCTION` (the text is read back with `pg_get_functiondef`, so the owner,
`SECURITY DEFINER`, the pinned `search_path`, `row_security`, the volatility and the grants stay exactly as they are) and every
replaced piece must occur as often as expected, otherwise the revision stops. `organization_retention_plan` needs no change: after
0160 it holds no day of its own.

No stored retention date is rewritten (owner decision on #749): the revision changes functions, no row. A row stamped in the
first hour of a year is judged again by the new functions the next time a plan, a preview or a command reads it; what an
earlier erasure already did is not undone. No table, trigger or policy is added, no DELETE trigger changes, so the retention
catalog of 0147 is unchanged.

`downgrade()` replaces the three pieces back, so the three functions are the texts of 0231 again; no data is involved.

Revision ID: 0232
Revises: 0231
Create Date: 2026-12-09
"""
from alembic import op
from sqlalchemy import text

revision = '0232'
down_revision = '0231'
branch_labels = None
depends_on = None

ZONE = "'Europe/Berlin'"
BERLIN_DAY = f"(now() AT TIME ZONE {ZONE})::date"

# function -> (text before, text after, how often it occurs). The pieces do not overlap.
CHANGES = {
    'retention_base_until(jsonb)': [
        ("NULLIF(item->>'created_at','')::timestamptz::date",
         f"(NULLIF(item->>'created_at','')::timestamptz AT TIME ZONE {ZONE})::date", 1),
        ("NULLIF(item->>'registered_at','')::timestamptz::date",
         f"(NULLIF(item->>'registered_at','')::timestamptz AT TIME ZONE {ZONE})::date", 1),
        (',CURRENT_DATE))::integer+8', f',{BERLIN_DAY}))::integer+8', 1),
    ],
    'organization_deletion_preview(uuid)': [
        ("AND retention_until>=CURRENT_DATE;", f"AND retention_until>={BERLIN_DAY};", 1),
    ],
    'apply_person_privacy(uuid,uuid,text)': [
        ('h.valid_to>CURRENT_DATE', f'h.valid_to>{BERLIN_DAY}', 2),
        ('f.until_date>=CURRENT_DATE', f'f.until_date>={BERLIN_DAY}', 1),
    ],
}


def _patch(*, reverse=False):
    for signature, changes in CHANGES.items():
        definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                          {'signature': f'public.{signature}'})
        for before, after, count in changes:
            source, target = (after, before) if reverse else (before, after)
            assert definition.count(source) == count, (signature, source)
            definition = definition.replace(source, target)
        op.execute(definition)


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
