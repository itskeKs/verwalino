"""The retention plan keeps the rows an edge without a foreign key reads as long as the record that reads them (issue #1293).

`organization_retention_plan(org)` (0147) plans a few edges itself because no foreign key carries them: the legacy owner-name
fallback of a finalized WEG statement or economic plan through `ownership_history` (0147), the bank evidence of a retained cost
(0171), the owner profiles that a finalized asset report names as addressees in its snapshot (0162), the frozen recipients of an
Abrechnungsspitze (0218) and the owners frozen into an issued unit dunning notice (0230). Up to 0245 it planned each of them once,
before the loop that retains the ancestors of every retained row, from the ends their reader had before that loop. The loop then
raises a record to the end of the latest row that requires it (a statement to its latest line, its link to the resolution and its
computation receipts, a cost to its latest receipt or link, a notice to its latest context), and the edges were not read again,
so the rows a record reads ended earlier than the record. A Jahresabrechnung 2024 made on 15.03.2025 (its own end 31.12.2032, its
latest line 31.12.2033) was kept to 31.12.2033 while its ownership rows were kept to 31.12.2032; a cost of 2024 entered on
15.03.2025 (its own end 31.12.2032, its operation receipt 31.12.2033) was kept to 31.12.2033 while its bank transaction was kept to
31.12.2032; an asset report 2024 computed on 15.03.2025 (own end 31.12.2032, receipt 31.12.2033) was kept to 31.12.2033 while the
profiles of its addressees were kept to 31.12.2032. GoBD and ADR-0012: a record that a kept record still reads would have been
erased while the record stayed.

This revision plans the edges inside the loop, as the first steps of every pass. A pass reads the records as the earlier passes
left them, so the pass after a record was raised raises the rows it reads, and the foreign-key edges of the same pass then raise
what those rows require (the unit and the owner profile of an ownership row, the person of a profile). The update of an existing
row is guarded like the update of the foreign-key edges (`WHERE` the end or the person end would rise), so a pass counts a row only
when it inserted or raised it and the loop still ends with the first pass that changes nothing. The bank edge, the edge of the
statement recipients and the edge of the dunning addressees move into the loop with the same statements and joins. Two edges
differ:

* The unchanged 0147 edge gives every ownership row of the property the pre-loop deadline. The loop raises only rows
  that supply legacy names (owner decision #1293, 2026-12-20). For finalized readers, backend/app/services/render_names.py:216-220
  and :263-267 use the frozen values when snapshot_payload.display_names is a block with schema_version equal to 1 and
  object-valued values (:58-95). Even an empty object counts. Python equality accepts true as 1. The shared SQL predicate
  mirrors that comparison and treats missing, unknown or malformed blocks as legacy.
  backend/app/services/weg_jahresabrechnung_pdf.py:223-245 keys owner blocks by settlement_line.addressee_owner_profile_id,
  and backend/app/services/wirtschaftsplan_pdf.py:165-178 reads economic_plan_line.owner_profile_id for OWNER_ADVANCE.
  backend/app/services/render_names.py:128-137 and backend/app/repositories/settlement_repo.py:399-418 resolve each profile
  through any unit of the property, including corrected and retroactively ended rows. Neither dates nor the particular unit
  of an advance restrict the map. Each matching row follows the latest applicable reader. Frozen names add no ownership
  deadline, and an unnamed seller of 2015 keeps the 2028 baseline when the 2020 statement rises to 2034.
* The asset report edge reads `report_retention_recipients(to_jsonb(t))`, which serializes the whole row of a statement, snapshot
  included, so the loop does not call it in every pass. The addressees are read once before the loop, from the statements kept
  there (the statements 0245 read), into a temporary table of (statement, profile) pairs; every pass raises the profiles from that
  table with the end their statement has by then. One call per kept statement, however many passes the loop needs
  (`test_retention_plan_cost.py` counts the calls and the passes).

What bounds the loop: it is the loop of 0147, not a new one. Every change inserts a row once or raises a stored end; an end only
rises and only to an end the work table already holds (every edge takes `max`/`GREATEST` of ends of this organization), and a row
is inserted once, so there are at most as many passes as rows times distinct ends, and in practice as many as the dependency chain
is long (a receipt, its statement, the statement's rows, and what they require), which every pass walks in full. Each edge adds one
statement per pass over the rows of the one organization, answered by the primary key of the work table;
`test_retention_plan_cost.py` measures the large organization inside its bound.

What does not change: the rows the edges select. A row is planned by an edge only through the record it always needed (a finalized
`WEG_JAHRESABRECHNUNG` statement or finalized economic plan of its property; a confirmed cost, the only kind a bank line can be
assigned to; a finalized asset report that names the owner; a statement that froze the recipient; an issued unit notice that froze
the owner), and each of those records is kept for good (a confirmed cost, a finalized statement, report or plan and an issued
notice cannot change status), so no row joins the plan that was not in it before. A row that no such record reads is not planned
by an edge and is not kept longer than before (a row another edge or the closure holds keeps the end it had); an organization in
which no record is raised after the edges were planned plans exactly as before; the legal basis of every row is the one 0245
gave it, because the edges that can plan the same owner profile (report, statement recipient, dunning) stand in the order they had.
A person's end follows the person end of the record that reads the row: an edge copies it, and the loop raises it only by the rule
of its foreign-key step, which gives a record the latest person end of the rows that reference it and carry one (the lines of a
statement or plan, the payments that reference a statement), never through a receipt, a link or a disposition, which carry none.
So the person of an asset report or dunning addressee keeps the person end of its report or notice, while the persons of the
ownership rows named by a legacy statement raised by a line, and of the recipients of its Abrechnungsspitze, take the
statement's person end with it.

The recipients of an Abrechnungsspitze (0218) cannot be carried by the ownership edge, which is why their edge moves into the loop
too: a recipient row is written with an uncorrected ownership row of the same unit and owner that holds on the day of the
resolution (`guard_settlement_run_recipient` raises otherwise), and that day can lie after the period of the statement, so the
owner who bought in March 2021 receives the Abrechnungsspitze of the statement 2020 resolved in May 2021 although the row of
that owner need not be named by any statement line. The edge of the recipients
raises the profile with the statement.

The function is patched in its present text with `CREATE OR REPLACE FUNCTION` (read back with `pg_get_functiondef`, so the owner,
`SECURITY DEFINER`, the pinned `search_path`, `row_security`, the volatility and the grants stay as they are); each replaced piece
must occur exactly once and the new text must not be there yet, otherwise the revision stops. No row, table, trigger, policy or
privilege changes (the table of the report addressees is a temporary table of the function call, like its work table), no DELETE
trigger is added, so the retention catalog of 0147 is unchanged. `downgrade()` replaces the pieces back and restores the text of
0245; no data is involved.

Revision ID: 0246
Revises: 0245
Create Date: 2026-12-19
"""
from alembic import op
from sqlalchemy import text

revision = '0246'
down_revision = '0245'
branch_labels = None
depends_on = None

SIGNATURE = 'public.organization_retention_plan(uuid)'

# The edges as they stood before the loop (text of 0245).
BANK_BEFORE = """      -- Bank evidence inherits the cost deadline without becoming a personal root.
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'bank_transaction',jsonb_build_object('id',b.id),w.retention_until,
          'ADR-0012: bank evidence of retained cost',NULL::date
        FROM public.bank_transaction b JOIN pg_temp.organization_retention_work w
          ON w.entity='cost_entry' AND w.identity=jsonb_build_object('id',b.cost_entry_id)
        WHERE b.organization_id=org
        ON CONFLICT(entity,identity) DO UPDATE SET
          retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until);
"""
# This edge stays where it is; the loop gets a second statement for profiles named on legacy lines.
OWNERSHIP_BEFORE = """      -- Legacy WEG/plan rendering resolves every historical owner of the
      -- property through ownership_history, a semantic edge without a run FK.
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'ownership_history',jsonb_build_object('id',h.id),max(w.retention_until),
          'ADR-0012: permanent legacy owner-name fallback',max(w.person_until)
        FROM public.ownership_history h JOIN public.unit u ON u.id=h.unit_id AND u.organization_id=h.organization_id
        JOIN (SELECT organization_id,id,property_id FROM public.settlement_run WHERE status='finalized' AND run_type='WEG_JAHRESABRECHNUNG'
          UNION ALL SELECT organization_id,id,property_id FROM public.economic_plan WHERE status='finalized') r
          ON r.organization_id=u.organization_id AND r.property_id=u.property_id
        JOIN pg_temp.organization_retention_work w ON w.entity IN ('settlement_run','economic_plan')
          AND w.identity=jsonb_build_object('id',r.id)
        WHERE h.organization_id=org GROUP BY h.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
"""
REPORT_BEFORE = """      -- Snapshot recipient edges share eligibility with the person catalog.
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
          'ADR-0012: frozen report recipient',max(w.person_until)
        FROM public.settlement_run t JOIN pg_temp.organization_retention_work w
          ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',t.id)
        JOIN LATERAL public.report_retention_recipients(to_jsonb(t)) a ON true
        JOIN public.owner_profile p ON p.id=a.owner_profile_id AND p.organization_id=t.organization_id
        JOIN public.unit u ON u.id=a.unit_id AND u.organization_id=t.organization_id AND u.property_id=t.property_id
        WHERE t.organization_id=org GROUP BY p.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
"""
RECIPIENT_BEFORE = """      -- Frozen recipients of an Abrechnungsspitze share eligibility with the person catalog (#901).
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
          'ADR-0012: frozen statement recipient',max(w.person_until)
        FROM public.settlement_run_recipient r JOIN pg_temp.organization_retention_work w
          ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',r.settlement_run_id)
        JOIN public.owner_profile p ON p.id=r.owner_profile_id AND p.organization_id=r.organization_id
        WHERE r.organization_id=org GROUP BY p.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
"""
DUNNING_BEFORE = """      -- The frozen owners of an issued unit notice share eligibility with the person catalog (#1127).
      INSERT INTO pg_temp.organization_retention_work AS existing
        SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
          'ADR-0012: frozen dunning addressee',max(w.person_until)
        FROM public.dunning_notice n JOIN pg_temp.organization_retention_work w
          ON w.entity='dunning_notice' AND w.identity=jsonb_build_object('id',n.id)
        CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN n.unit_id IS NOT NULL AND n.status='issued'
          THEN n.frozen_display_names->'values'->'owner_profile_ids' END) f(owner)
        JOIN public.owner_profile p ON p.id=f.owner::uuid AND p.organization_id=n.organization_id
        WHERE n.organization_id=org GROUP BY p.id
        ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
          person_until=GREATEST(existing.person_until,EXCLUDED.person_until);
"""
# What stands in their place before the loop.
BANK_MOVED = "      -- The bank evidence edge of the cost deadline is planned in each pass of the loop below (0246).\n"
REPORT_MOVED = """      -- The owners that a finalized asset report names as addressees are read once, from the statements kept so far; each pass of
      -- the loop below raises their profiles with their report (0246).
      DROP TABLE IF EXISTS pg_temp.organization_retention_recipients;
      CREATE TEMP TABLE organization_retention_recipients ON COMMIT DROP AS
        SELECT t.id settlement_run_id,p.id owner_profile_id
        FROM public.settlement_run t JOIN pg_temp.organization_retention_work w
          ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',t.id)
        JOIN LATERAL public.report_retention_recipients(to_jsonb(t)) a ON true
        JOIN public.owner_profile p ON p.id=a.owner_profile_id AND p.organization_id=t.organization_id
        JOIN public.unit u ON u.id=a.unit_id AND u.organization_id=t.organization_id AND u.property_id=t.property_id
        WHERE t.organization_id=org GROUP BY t.id,p.id;
"""
RECIPIENT_MOVED = "      -- The frozen statement recipient edge is planned in each pass of the loop below (0246).\n"
DUNNING_MOVED = "      -- The frozen dunning addressee edge is planned in each pass of the loop below (0246).\n"

# The statements as the first steps of every pass: indented one level deeper, the update guarded and counted like the one of the
# foreign-key edges. Each reads the work table as the earlier passes left it.
BANK_IN_LOOP = """        -- Bank evidence inherits the cost deadline without becoming a personal root.
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'bank_transaction',jsonb_build_object('id',b.id),w.retention_until,
            'ADR-0012: bank evidence of retained cost',NULL::date
          FROM public.bank_transaction b JOIN pg_temp.organization_retention_work w
            ON w.entity='cost_entry' AND w.identity=jsonb_build_object('id',b.cost_entry_id)
          WHERE b.organization_id=org
          ON CONFLICT(entity,identity) DO UPDATE SET
            retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until)
            WHERE existing.retention_until<EXCLUDED.retention_until;
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
OWNERSHIP_IN_LOOP = """        -- Only legacy lines need the property-wide owner map. Both readers use the same frozen-block test.
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'ownership_history',jsonb_build_object('id',h.id),max(w.retention_until),
            'ADR-0012: permanent legacy owner-name fallback',max(w.person_until)
          FROM public.ownership_history h JOIN public.unit u ON u.id=h.unit_id AND u.organization_id=h.organization_id
          JOIN (
            SELECT 'settlement_run' AS entity,t.organization_id,t.id,t.property_id,t.snapshot_payload,
              l.addressee_owner_profile_id AS owner_profile_id
            FROM public.settlement_run t JOIN public.settlement_line l
              ON l.organization_id=t.organization_id AND l.settlement_run_id=t.id
            WHERE t.organization_id=org AND t.status='finalized' AND t.run_type='WEG_JAHRESABRECHNUNG'
            UNION ALL
            SELECT 'economic_plan',p.organization_id,p.id,p.property_id,p.snapshot_payload,l.owner_profile_id
            FROM public.economic_plan p JOIN public.economic_plan_line l
              ON l.organization_id=p.organization_id AND l.economic_plan_id=p.id
            WHERE p.organization_id=org AND p.status='finalized' AND l.line_type='OWNER_ADVANCE'
          ) r ON r.organization_id=u.organization_id AND r.property_id=u.property_id AND r.owner_profile_id=h.owner_profile_id
          JOIN pg_temp.organization_retention_work w ON w.entity=r.entity AND w.identity=jsonb_build_object('id',r.id)
          WHERE h.organization_id=org AND (
            r.snapshot_payload->'display_names'->'schema_version' IN ('1'::jsonb,'true'::jsonb)
            AND jsonb_typeof(r.snapshot_payload->'display_names'->'values')='object'
          ) IS NOT TRUE
          GROUP BY h.id
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
REPORT_IN_LOOP = """        -- Snapshot recipient edges share eligibility with the person catalog; the addressees were read before the loop.
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'owner_profile',jsonb_build_object('id',a.owner_profile_id),max(w.retention_until),
            'ADR-0012: frozen report recipient',max(w.person_until)
          FROM pg_temp.organization_retention_recipients a JOIN pg_temp.organization_retention_work w
            ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',a.settlement_run_id)
          GROUP BY a.owner_profile_id
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
RECIPIENT_IN_LOOP = """        -- Frozen recipients of an Abrechnungsspitze share eligibility with the person catalog (#901).
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
            'ADR-0012: frozen statement recipient',max(w.person_until)
          FROM public.settlement_run_recipient r JOIN pg_temp.organization_retention_work w
            ON w.entity='settlement_run' AND w.identity=jsonb_build_object('id',r.settlement_run_id)
          JOIN public.owner_profile p ON p.id=r.owner_profile_id AND p.organization_id=r.organization_id
          WHERE r.organization_id=org GROUP BY p.id
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
DUNNING_IN_LOOP = """        -- The frozen owners of an issued unit notice share eligibility with the person catalog (#1127).
        INSERT INTO pg_temp.organization_retention_work AS existing
          SELECT 'owner_profile',jsonb_build_object('id',p.id),max(w.retention_until),
            'ADR-0012: frozen dunning addressee',max(w.person_until)
          FROM public.dunning_notice n JOIN pg_temp.organization_retention_work w
            ON w.entity='dunning_notice' AND w.identity=jsonb_build_object('id',n.id)
          CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN n.unit_id IS NOT NULL AND n.status='issued'
            THEN n.frozen_display_names->'values'->'owner_profile_ids' END) f(owner)
          JOIN public.owner_profile p ON p.id=f.owner::uuid AND p.organization_id=n.organization_id
          WHERE n.organization_id=org GROUP BY p.id
          ON CONFLICT(entity,identity) DO UPDATE SET retention_until=GREATEST(existing.retention_until,EXCLUDED.retention_until),
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
# The edges that move out of their place before the loop: (name, legal basis, text of 0245 before the loop, what stands there now,
# the statement in the loop). The ownership edge does not move; the loop gets its second statement.
EDGES = (
    ('bank', 'ADR-0012: bank evidence of retained cost', BANK_BEFORE, BANK_MOVED, BANK_IN_LOOP),
    ('report', 'ADR-0012: frozen report recipient', REPORT_BEFORE, REPORT_MOVED, REPORT_IN_LOOP),
    ('recipient', 'ADR-0012: frozen statement recipient', RECIPIENT_BEFORE, RECIPIENT_MOVED, RECIPIENT_IN_LOOP),
    ('dunning', 'ADR-0012: frozen dunning addressee', DUNNING_BEFORE, DUNNING_MOVED, DUNNING_IN_LOOP),
)
LOOP_HEAD = """      LOOP
        changes:=0;
"""
EDGES_IN_LOOP = """        -- The edges that no foreign key carries are planned first in every pass, from the rows as the earlier passes raised
        -- them, so that a row ends no earlier than the record that reads it (#1293).
""" + BANK_IN_LOOP + OWNERSHIP_IN_LOOP + REPORT_IN_LOOP + RECIPIENT_IN_LOOP + DUNNING_IN_LOOP
# (text of 0245, text of 0246). Each piece occurs exactly once and the pieces do not overlap.
CHANGES = [(before, moved) for _, _, before, moved, _ in EDGES] + [(LOOP_HEAD, LOOP_HEAD + EDGES_IN_LOOP)]


def patched(definition, *, reverse=False):
    """The function text with every piece replaced; stops when a piece is not there exactly once or, going forward, is done already."""
    # The edge before the loop that the loop's second statement builds on is in both texts.
    assert definition.count(OWNERSHIP_BEFORE) == 1
    for before, after in CHANGES:
        source, target = (after, before) if reverse else (before, after)
        assert definition.count(source) == 1, source
        # The new text of the last piece contains its old text, so only the way forward can tell that it was applied.
        assert reverse or target not in definition, target
        definition = definition.replace(source, target)
    return definition


def _patch(*, reverse=False):
    definition = op.get_bind().scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                      {'signature': SIGNATURE})
    op.execute(patched(definition, reverse=reverse))


def upgrade():
    _patch()


def downgrade():
    _patch(reverse=True)
