"""Let a draft take back its own withdrawal and adjustment corrections in the reserve ledger, also on a correction draft (#1143).

A correction draft of a finalized WEG statement could add entries of its own to the reserve ledger (a withdrawal or an adjustment
correction with a Kostenbeleg and a Beschluss, a unit contribution) but never take one back: `guard_reserve_ledger()` (0149, 0154)
accepted a counter-entry only for a unit contribution and refused every counter-entry in a period that has any finalized
statement, which is always true for a correction draft (the statement it corrects). Only the text of that one function changes, no
table, column, index, trigger, policy or privilege is added; the append-only branch stays, so the retention catalog of 0147 is
untouched. After this revision a counter-entry (`reverses_entry_id`) is accepted when:

* **one predicate holds**, the same as `ReserveLedgerRepository.takeable_entries` of the service: the run the original entry
  belongs to is a draft, and no finalized statement of the same period lists the entry's id in its frozen
  `reserve_ledger.entries`. For a period without a finalized statement that is the rule of before (the period check of the
  guard); for a correction draft it is exactly its own entries, not those of the statement it corrects nor of earlier members of
  its chain. It replaces the check "any finalized statement of the period" for counter-entries; the check that refuses every new
  row in a period whose statement still stands stays, and so does the check of a new OPENING.
* **a withdrawal or an adjustment** original (no counter-entry itself, no payment) is reversed by exactly one counter-entry of
  the same component, the negated remainder, the same Kostenbeleg and Beschluss (the evidence the original passed; a cost entry
  that was corrected since does not trap the entry, so the check that it is confirmed and current and the Beschluss accepted is
  skipped for such a row). A counter-entry of an entry that is taken back to zero is refused (`reserve_correction_already_zero`).
  The funding invariants of the cost chain stay, through `reserve_funded_amount()` (0149), which counts the entries of every run:
  the net funding of the chain does not fall below 0,00 EUR (`reserve_adjustment_exceeds_withdrawals`) and does not rise above the
  gross amount the entry was checked against (`reserve_payout_evidence_required`): the larger of the gross amount of the item the
  entry names and that of the chain's countable cost entry, its last confirmed item. A correction of the Kostenbeleg's gross
  amount that comes after the entries does not trap them. One case stays open: a positive adjustment written after the gross
  amount was lowered, against the lowered item, while the funding already exceeds that item's gross amount, names the lowered item
  and keeps the lower bound for its own take-back (item 1.000,00 EUR, withdrawal 100,00, item corrected to 80,00, adjustment +30,00:
  the take-back of the +30,00 is refused with at most 10,00 EUR, that of the withdrawal with 30,00 EUR). The guard cannot tell this
  from an out-of-order take-back without the funding the entry was written on top of, which the table does not keep. The ways out
  today: finalize the entries as a correction of their own, or raise the gross amount by a cost correction, take both back and
  correct the invoice down again.
* the **unit contribution** counter-entry is checked as before (cap, remaining amount, restoration).

The audit event of a take-back is `reserve.override_reversed`. Its `payload_diff.reason` is a copy of the entry's reason, like that of
`reserve.override_added`, so the person-erasure path that scrubs names out of a reason must find it: the action list of
`erase_person_reserve_reasons()` and of the exception in `guard_audit_event_payload()` (both 0161) gain the new action, nothing else
of either function changes.

Each text is replaced exactly once in the stored function; a function whose text differs (changed by hand, or by a later
revision) is refused before anything is written, on upgrade and on downgrade. `downgrade()` refuses while a counter-entry exists
that the guard of before refuses: one of a withdrawal or adjustment, or one written after a finalized statement of its period
(a statement of the same scope that was finalized before the counter-entry) existed.
"""
from alembic import op
from sqlalchemy import text

revision = '0227'
down_revision = '0226'
branch_labels = None
depends_on = None

TABLES = 'reserve_ledger_entry,settlement_run'

GUARD = 'guard_reserve_ledger()'
AUDIT_GUARD = 'guard_audit_event_payload()'
ERASURE = 'erase_person_reserve_reasons()'

ACTIONS = "('reserve.override_added','reserve.contribution_reduced','reserve.contribution_restored')"
ACTIONS_WITH_TAKE_BACK = "('reserve.override_added','reserve.contribution_reduced','reserve.contribution_restored','reserve.override_reversed')"

LISTED = """EXISTS(SELECT 1 FROM public.settlement_run r WHERE r.organization_id=NEW.organization_id
            AND r.property_id=original.property_id AND r.status='finalized'
            AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
            AND r.period_start=original_run.period_start AND r.period_end=original_run.period_end
            AND r.snapshot_payload->'reserve_ledger'->'entries' @> jsonb_build_array(jsonb_build_object('id',original.id::text)))"""

# The countable item of a cost chain: its last CONFIRMED item (app/repositories/cost_chain.py, issue #991; copied here as the
# revision's own frozen text). `c` is the cost item the condition is about.
COUNTABLE = """(c.status='confirmed' AND (c.superseded_by_id IS NULL OR NOT EXISTS (
              WITH RECURSIVE later(id,status,next_id) AS (
                SELECT n.id,n.status,n.superseded_by_id FROM public.cost_entry n
                 WHERE n.organization_id=c.organization_id AND n.id=c.superseded_by_id
                UNION
                SELECT n.id,n.status,n.superseded_by_id FROM later JOIN public.cost_entry n
                  ON n.organization_id=c.organization_id AND n.id=later.next_id)
              SELECT 1 FROM later WHERE later.status='confirmed')))"""

# Each text is replaced exactly once in the stored function text; `downgrade()` replaces it back.
REPLACEMENTS = {
    GUARD: [
        ("""remaining numeric; target numeric; allowed numeric;
""", """remaining numeric; target numeric; allowed numeric;
      funded numeric; delta numeric; gross numeric;
"""),
        # The refusal of a counter-entry in a period with a finalized statement moves into the predicate below.
        ("""      IF (NEW.component='OPENING' OR NEW.reverses_entry_id IS NOT NULL) AND EXISTS(SELECT 1 FROM public.settlement_run r
        WHERE r.organization_id=NEW.organization_id AND r.property_id=parent.property_id
""", """      IF NEW.component='OPENING' AND EXISTS(SELECT 1 FROM public.settlement_run r
        WHERE r.organization_id=NEW.organization_id AND r.property_id=parent.property_id
"""),
        ("""      IF NEW.reverses_entry_id IS NOT NULL THEN
        SELECT * INTO original FROM public.reserve_ledger_entry
""", f"""      IF NEW.reverses_entry_id IS NOT NULL THEN
        SELECT * INTO original FROM public.reserve_ledger_entry
          WHERE organization_id=NEW.organization_id AND id=NEW.reverses_entry_id;
        SELECT * INTO original_run FROM public.settlement_run
          WHERE organization_id=NEW.organization_id AND id=original.settlement_run_id;
        -- The one predicate of a take-back (#1143): the entry's own run is a draft and no finalized statement of its period
        -- lists it in its frozen reserve ledger. The same decision as ReserveLedgerRepository.takeable_entries. An original of
        -- another accounting scope is not judged here: the checks below refuse it for its scope.
        IF original.id IS NOT NULL
          AND public.financial_scope_id(NEW.organization_id,'settlement_run',original_run.id) IS NOT DISTINCT FROM sphere
          AND (original_run.status IS DISTINCT FROM 'draft' OR {LISTED}) THEN
          RAISE EXCEPTION 'GoBD: reserve correction belongs to a finalized statement'
            USING ERRCODE='23514',CONSTRAINT='reserve_correction_inherited'; END IF;
      END IF;
      IF NEW.reverses_entry_id IS NOT NULL AND NEW.component IN ('WITHDRAWAL','ADJUSTMENT') THEN
        IF original.id IS NULL OR original.reverses_entry_id IS NOT NULL OR original.component<>NEW.component
          OR original.payment_id IS NOT NULL OR original.unit_id IS NOT NULL
          OR NEW.unit_id IS NOT NULL OR NEW.payment_id IS NOT NULL
          OR NEW.cost_entry_id IS DISTINCT FROM original.cost_entry_id
          OR NEW.register_entry_id IS DISTINCT FROM original.register_entry_id
          OR original.property_id IS DISTINCT FROM NEW.property_id
          OR original_run.period_start IS DISTINCT FROM parent.period_start
          OR original_run.period_end IS DISTINCT FROM parent.period_end
          OR public.financial_scope_id(NEW.organization_id,'settlement_run',original_run.id) IS DISTINCT FROM sphere
          OR NOT public.financial_scope_access(NEW.organization_id,'settlement_run',original_run.id,'read') THEN
          RAISE EXCEPTION 'Only a withdrawal or adjustment correction in this period can be taken back'
            USING ERRCODE='23514',CONSTRAINT='reserve_contribution_reduction_invalid'; END IF;
        SELECT original.amount+COALESCE(sum(e.amount),0) INTO remaining FROM public.reserve_ledger_entry e
          WHERE e.organization_id=NEW.organization_id AND e.reverses_entry_id=original.id;
        IF remaining=0 THEN
          RAISE EXCEPTION 'Reserve correction has no remaining amount'
            USING ERRCODE='23514',CONSTRAINT='reserve_correction_already_zero'; END IF;
        IF NEW.amount IS DISTINCT FROM -remaining THEN
          RAISE EXCEPTION 'A take-back reverses exactly the remaining amount'
            USING ERRCODE='23514',CONSTRAINT='reserve_amount_invalid'; END IF;
        -- The evidence was checked when the entry was written; only the lock of every writer of the cost row is kept.
        SELECT * INTO cost FROM public.cost_entry WHERE organization_id=NEW.organization_id AND id=NEW.cost_entry_id FOR UPDATE;
        funded:=public.reserve_funded_amount(NEW.organization_id,NEW.cost_entry_id,NULL);
        delta:=CASE WHEN NEW.component='ADJUSTMENT' THEN -NEW.amount ELSE NEW.amount END;
        IF funded+delta<0 THEN
          RAISE EXCEPTION 'Reserve take-back would leave the receipt with negative net withdrawals'
            USING ERRCODE='23514',CONSTRAINT='reserve_adjustment_exceeds_withdrawals'; END IF;
        IF delta>0 THEN
          WITH RECURSIVE cost_chain AS (
            SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            WHERE c.organization_id=NEW.organization_id AND c.id=NEW.cost_entry_id
            UNION
            SELECT c.id,c.superseded_by_id FROM public.cost_entry c
            JOIN cost_chain prior ON c.id=prior.superseded_by_id OR c.superseded_by_id=prior.id
            WHERE c.organization_id=NEW.organization_id
          ) SELECT min(c.gross_amount) INTO gross FROM public.cost_entry c
            WHERE c.organization_id=NEW.organization_id AND c.id IN (SELECT id FROM cost_chain) AND {COUNTABLE};
          -- The gross amount the entry was checked against: the item it names or the item that counts now, the larger of the two,
          -- so that a correction of the gross amount after the entry cannot trap it (a take-back restores what it was written under).
          IF gross IS NOT NULL AND funded+delta>GREATEST(gross,cost.gross_amount) THEN
            RAISE EXCEPTION 'Reserve take-back would exceed the confirmed cost amount'
              USING ERRCODE='23514',CONSTRAINT='reserve_payout_evidence_required'; END IF;
        END IF;
      ELSIF NEW.reverses_entry_id IS NOT NULL THEN
        SELECT * INTO original FROM public.reserve_ledger_entry
"""),
        ("""      IF NEW.cost_entry_id IS NOT NULL OR NEW.component IN ('WITHDRAWAL','ADJUSTMENT') THEN
""", """      IF NEW.reverses_entry_id IS NULL AND (NEW.cost_entry_id IS NOT NULL OR NEW.component IN ('WITHDRAWAL','ADJUSTMENT')) THEN
"""),
    ],
    AUDIT_GUARD: [(f'AND OLD.action IN {ACTIONS}', f'AND OLD.action IN {ACTIONS_WITH_TAKE_BACK}')],
    ERASURE: [(f'AND a.action IN {ACTIONS}', f'AND a.action IN {ACTIONS_WITH_TAKE_BACK}')],
}

# Counts every organization, not the RLS-filtered subset the caller sees; the setting is put back at once.
PREFLIGHT = """
    DO $$ DECLARE held bigint; previous text := current_setting('row_security'); BEGIN
      PERFORM set_config('row_security', 'off', true);
      SELECT count(*) INTO held FROM public.reserve_ledger_entry e
        JOIN public.reserve_ledger_entry o ON o.organization_id=e.organization_id AND o.id=e.reverses_entry_id
        JOIN public.settlement_run p ON p.organization_id=e.organization_id AND p.id=e.settlement_run_id
        WHERE e.reverses_entry_id IS NOT NULL AND (o.component IN ('WITHDRAWAL','ADJUSTMENT')
          OR EXISTS(SELECT 1 FROM public.settlement_run r WHERE r.organization_id=e.organization_id AND r.property_id=p.property_id
            AND r.status='finalized' AND r.period_start=p.period_start AND r.period_end=p.period_end
            AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT') AND r.finalized_at<=e.created_at
            AND public.reserve_ledger_scope_matches(e.organization_id,
              public.financial_scope_id(r.organization_id,'settlement_run',r.id),
              public.financial_scope_id(e.organization_id,'settlement_run',p.id),
              r.management_mandate_id,p.management_mandate_id)));
      PERFORM set_config('row_security', previous, true);
      IF held > 0 THEN
        RAISE EXCEPTION 'Cannot downgrade 0227: % reserve ledger counter-entries of a withdrawal or adjustment correction, or written after a finalized statement of their period, exist; the older guard refuses them', held
          USING HINT = 'The ledger is append-only: they stay, and the schema keeps the guard of this revision';
      END IF;
    END $$
"""


def replace_bodies(reverse=False):
    """Replace the texts of this revision in the stored functions, or put the previous ones back.

    A function whose stored text is not exactly the one expected (changed by hand, or by a later revision) is refused
    before anything is written: the revision neither guesses nor repairs.
    """
    bind = op.get_bind()
    rewritten = {}
    for signature, replacements in REPLACEMENTS.items():
        definition = bind.scalar(text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))'),
                                 {'signature': f'public.{signature}'})
        for before, after in replacements:
            if reverse:
                before, after = after, before
            if definition.count(before) != 1:
                raise RuntimeError(f'{signature} does not hold the text that revision 0227 '
                                   f'{"wrote" if reverse else "replaces"}; refusing to {"downgrade" if reverse else "upgrade"}')
            definition = definition.replace(before, after)
        rewritten[signature] = definition
    for definition in rewritten.values():
        op.execute(definition)


def upgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    replace_bodies()


def downgrade():
    op.execute(f'LOCK TABLE {TABLES} IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    op.execute(PREFLIGHT)
    replace_bodies(reverse=True)
