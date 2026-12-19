"""The retention plan keeps the rows an edge without a foreign key reads as long as the record that reads them (issue #1293).

`organization_retention_plan(org)` (0147) plans a few edges itself because no foreign key carries them: the legacy owner-name
fallback of a finalized WEG statement or economic plan through `ownership_history` (0147), the bank evidence of a retained cost
(0171), the owner profiles that a finalized asset report names as addressees in its snapshot (0162) and the owners frozen into an
issued unit dunning notice (0230). Up to 0245 it planned each of them once, before the loop that retains the ancestors of every
retained row, from the ends their reader had before that loop. The loop then raises a record to the end of the latest row that
requires it (a statement to its latest line, its link to the resolution and its computation receipts, a cost to its latest receipt
or link, a notice to its latest context), and the edges were not read again, so the rows a record reads ended earlier than the
record. A Jahresabrechnung 2024 made on 15.03.2025 (its own end 31.12.2032, its latest line 31.12.2033) was kept to 31.12.2033
while its ownership rows were kept to 31.12.2032; a cost of 2024 entered on 15.03.2025 (its own end 31.12.2032, its operation
receipt 31.12.2033) was kept to 31.12.2033 while its bank transaction was kept to 31.12.2032; an asset report 2024 computed on
15.03.2025 (own end 31.12.2032, receipt 31.12.2033) was kept to 31.12.2033 while the profiles of its addressees were kept to
31.12.2032. GoBD and ADR-0012: a record that a kept record still reads would have been erased while the record stayed.

This revision plans these four edges inside the loop, as the first steps of every pass, with the same statements and the same
joins. A pass reads the records as the earlier passes left them, so the pass after a record was raised raises the rows it reads,
and the foreign-key edges of the same pass then raise what those rows require (the unit and the owner profile of an ownership row,
the person of a profile). The update of an existing row is guarded like the update of the foreign-key edges (`WHERE` the end or
the person end would rise), so a pass counts a row only when it inserted or raised it and the loop still ends with the first pass
that changes nothing.

What bounds the loop: it is the loop of 0147, not a new one. Every change inserts a row once or raises a stored end; an end only
rises and only to an end the work table already holds (every edge takes `max`/`GREATEST` of ends of this organization), and a row
is inserted once, so there are at most as many passes as rows times distinct ends, and in practice as many as the dependency chain
is long (a receipt, its statement, the statement's rows, and what they require), which every pass walks in full. Each edge adds one
statement per pass over the rows of the one organization, answered by the primary key of the work table;
`test_retention_plan_cost.py` measures the large organization inside its bound.

What does not change: the rows the edges select. A row is planned by an edge only through the record it always needed (a finalized
`WEG_JAHRESABRECHNUNG` statement or finalized economic plan of its property; a confirmed cost, the only kind a bank line can be
assigned to; a finalized asset report that names the owner; an issued unit notice that froze the owner), and each of those records
is kept for good (a confirmed cost, a finalized statement, report or plan and an issued notice cannot change status), so no row
joins the plan that was not in it before. A row that no such record reads is not planned by an edge and is not kept longer than
before (a row another edge or the closure holds keeps the end it had); an organization in which no record is raised after the
edges were planned plans exactly as before. The person end of a row follows the same rule as before: an edge copies the person end
its record holds, which the loop raises only through the lines of a statement, so the person of a dunning addressee or an asset
report addressee is bound exactly as long as the person catalog binds it, while the record of the profile is kept as long as
the record that reads it.

The fifth edge, the frozen recipients of an Abrechnungsspitze (0218), stays where it is: a recipient row can only be written with
an uncorrected ownership row of the same unit and owner in the statement's property (`guard_settlement_run_recipient` raises
otherwise), the ownership edge above keeps every ownership row of the statement's property to the statement's end, and the
foreign key from `ownership_history` to `owner_profile` carries that end and the person end to the recipient's profile, so the
profile already follows the statement however far the loop raises it. The edge therefore has no raised reader to follow, and it
stays before the loop: it is the one statement that still plans a row of one entity from another outside the loop, and the guard in
`test_retention_edges_follow_reader.py` names it as covered by the ownership edge.

One label can differ. When two edges plan the same owner profile, the one that writes it first names its legal basis; the edge
of the statement recipients now stands before the report edge, where it stood after it, so a profile that is both an addressee of a
finalized asset report and a frozen recipient of a statement carries 'ADR-0012: frozen statement recipient' in the stored retention
record where it carried 'ADR-0012: frozen report recipient'. Its end and its person end are the same, and no code reads the label.

The function is patched in its present text with `CREATE OR REPLACE FUNCTION` (read back with `pg_get_functiondef`, so the owner,
`SECURITY DEFINER`, the pinned `search_path`, `row_security`, the volatility and the grants stay as they are); each replaced piece
must occur exactly once and the new text must not be there yet, otherwise the revision stops. No row, table, trigger, policy or
privilege changes, no DELETE trigger is added, so the retention catalog of 0147 is unchanged. `downgrade()` replaces the pieces
back and restores the text of 0245; no data is involved.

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

# The four edges as they stood before the loop (text of 0245): (name, legal basis, text before, what stands there now).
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
OWNERSHIP_MOVED = "      -- The ownership_history fallback edge of the legacy owner-name rendering is planned in each pass of the loop below (0246).\n"
REPORT_MOVED = "      -- The frozen report recipient edge is planned in each pass of the loop below (0246).\n"
DUNNING_MOVED = "      -- The frozen dunning addressee edge is planned in each pass of the loop below (0246).\n"

# The same statements as the first steps of every pass: indented one level deeper, the update guarded and counted like the one of
# the foreign-key edges. Each reads the work table as the earlier passes left it.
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
OWNERSHIP_IN_LOOP = """        -- The legacy WEG/plan rendering reads every historical owner of a property through ownership_history, a semantic
        -- edge without a run FK. It is planned in every pass, from the statements and plans as the earlier passes raised
        -- them, so the rows end no earlier than what reads them (#1293).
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
            person_until=GREATEST(existing.person_until,EXCLUDED.person_until)
            WHERE existing.retention_until<EXCLUDED.retention_until
              OR existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,EXCLUDED.person_until);
        GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;
"""
REPORT_IN_LOOP = """        -- Snapshot recipient edges share eligibility with the person catalog.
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
# (name, legal basis, text of 0245 before the loop, what stands there now, the statement in the loop), in the order of the loop.
EDGES = (
    ('bank', 'ADR-0012: bank evidence of retained cost', BANK_BEFORE, BANK_MOVED, BANK_IN_LOOP),
    ('ownership', 'ADR-0012: permanent legacy owner-name fallback', OWNERSHIP_BEFORE, OWNERSHIP_MOVED, OWNERSHIP_IN_LOOP),
    ('report', 'ADR-0012: frozen report recipient', REPORT_BEFORE, REPORT_MOVED, REPORT_IN_LOOP),
    ('dunning', 'ADR-0012: frozen dunning addressee', DUNNING_BEFORE, DUNNING_MOVED, DUNNING_IN_LOOP),
)
LOOP_HEAD = """      LOOP
        changes:=0;
"""
EDGES_IN_LOOP = """        -- The edges that no foreign key carries are planned first in every pass, from the rows as the earlier passes raised
        -- them, so that a row ends no earlier than the record that reads it (#1293).
""" + ''.join(in_loop for *_, in_loop in EDGES)
# (text of 0245, text of 0246). Each piece occurs exactly once and the pieces do not overlap.
CHANGES = [(before, moved) for _, _, before, moved, _ in EDGES] + [(LOOP_HEAD, LOOP_HEAD + EDGES_IN_LOOP)]


def patched(definition, *, reverse=False):
    """The function text with every piece replaced; stops when a piece is not there exactly once or, going forward, is done already."""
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
