# ADR 0018: A WEG statement freezes which payments and Stornos it counted

- Status: accepted
- Date: 2026-12-02
- Issues: [#1062](https://github.com/itskeKs/verwalino/issues/1062) (the record, engine `m4.18.0`), [#916](https://github.com/itskeKs/verwalino/issues/916) and [#1002](https://github.com/itskeKs/verwalino/issues/1002) (the take-backs and late bookings that build on it); the design is the comment „Design for way A“ on #916; builds on [ADR 0003](0003-gobd-immutability-mechanism.md)

## Context

A finalized WEG statement froze only the sums of the owner payments it counted (`inputs.paid_advances`,
`inputs.levy_paid`), not which payments and Stornos they were. Every later reader reconstructed that from the
statements in force at its own moment: the year after an assigned-month year (#907), the roster of a statement, the
reserve ledger, a correction. A correction supersedes its original when it is created, and a later booking changes what
"the payments the statement counted" means, so the same question was answered differently by readers at different times.
That is the cause of the wrong amounts of #916 and #1002.

## Decision

- **The record.** `snapshot_payload.inputs.payment_record` lists, per owner, one entry per movement the statement
  counts: a payment of the types Hausgeld (`HAUSGELD_VORSCHUSS`), Rücklagenanteil (`RUECKLAGENANTEIL`) or
  Sonderzahlung (`SONDERZAHLUNG`) or the Storno row of one. An entry holds `owner_profile_id`, `movement_id` (the
  payment row, null for a `rounding` entry), `type`, `role`, `cash` (the signed amount counted here) and the parts
  `paid` (into `paid_advances`) and `levy` (into `levy_paid`); the rest of a Rücklagenanteil is its reserve part.
  Ids are bare UUID strings, so the organization import remaps them with every other id of a payload.
- **Roles written by `m4.18.0`:** `received` (value date in the period, and after an assigned-month year what that year
  left of it), `carried` (a payment of the year before that the year before did not count in full: the catch-up of #907),
  `taken_back` (the Storno of a payment whose credit the year before froze: the withdrawn credits of #907), `netted` (a
  payment and its Storno that the statement would count, two entries of opposite sign, outside the cover) and `rounding`
  (no movement: the cents a month cut by a year end leaves, one entry per owner and type).
  An entry with a cash of zero is not stored; an owner without movements has no entry; a statement without any stores `[]`.
- **The figures are sums of the record.** `paid_advances[owner] = Σ paid`, `levy_paid[owner] = Σ levy`, exactly, in cents.
  The owners a statement names because they paid (its roster beyond the owners of units and plan lines) come from the
  same function.
- **Counting is today's, `m4.18.0` changes no amount.** A payment counts in the year of its value date (#904), with its
  sign; a payment reversed at any time is no payment of its period, so it and its Storno are `netted`; after an
  assigned-month year (#907) the credit of that year is left out of the payments received in the period, what it could
  not count is `carried` and what it credited of a payment reversed after its finalization is `taken_back`; a reserve
  share covers only the Soll the Hausgeld left unpaid (`covered_reserve`), distributed over the positive shares in the
  order value date, booking time, id, each at most its cash, and counts in full with its sign for a payer without a unit
  (#917). A Storno of an earlier year's credit is taken back only in a #907 transition year; the rest (take-backs by
  booking day, shares that stay with the year that credited them, late bookings carried into the next open year) is
  decided by later engines on top of this record, not here.
- **One function builds it, one reads for it.** `app.engine.payment_record.build_payment_record` is the only place that
  derives which payments a statement counts; `WegPaymentYearRepository.payment_record` loads the booked owner payments of
  a property in one read (a constant number of statements however many owners and payments there are) and calls it. The
  paid figures of the statement and of `/paid-advances-derived`, the levy figures, the statement roster and its coverage
  check read the output of that function. `backend/tests/test_weg_payment_record_guard.py` fails when one of them
  derives payments on its own again. The reserve ledger keeps its own reading until the engine that makes it read the record.
- **Why the payload and not a table.** The record is a fact of one statement and must be as immutable as the statement:
  inside the payload it is covered by `snapshot_sha256` and by the immutability trigger of ADR 0003 for free. A table
  would need a migration, row-level security, composite foreign keys, an immutability trigger and a retention-catalog
  entry for nothing the payload cannot serve; a reader loads the standing statements of one property, one row per period.
  The reserve ledger already freezes per-payment rows in the payload and reads them as its consumed set. The size is
  linear in the movements of the period plus those carried or taken back, independent of the number of years.
- **Older engines are read as before.** The payload of a statement of an engine before `m4.18.0` has no record and is
  never rewritten (ADR 0003): its figures, digest and PDF stay as they were, and a reader that needs what it counted
  reconstructs it by the fixed rule of its engine version from the payments as they stood at its `finalized_at`
  (`app.engine.payment_transition`: assigned month from `m4.4.0` to `m4.11.x`, value date from `m4.12.0`), as the year
  before an assigned-month year is read today. A statement of `m4.18.0` or later is a year counted by value date.

## Consequences

- Every `m4.18.0` draft and finalized WEG statement carries `inputs.payment_record` inside the digest. The only visible
  change is the engine version label on the statement page and in the PDF. No migration.
- A later reader of a frozen statement reads the record instead of the statements in force at its own moment; the
  engines that add take-backs by booking day and late bookings build on it and say which roles they add.
- The record is computed whenever a draft's compute, roster or ledger needs it, from the payments and the previous
  statement, under the organization's `financial-inputs` lock; the stored draft copy is the last output, and the
  finalization recomputes and freezes it.

## Amendment 2026-12-07: where a movement is counted (#1118; #916, #1002)

The record says what a statement counted. Which statement counts a movement is decided once, from what the finalized
statements of the reserve froze, never from the statements in force at the moment of a reader (`app.engine.payment_placement`,
`app.engine.payment_record.build_payment_record`). Owner decisions: a Storno counts in the year of its booking day in
Europe/Berlin (#916, 2026-11-30); a booking after the root of its period was finalized is credited once by the first later
period without a finalized statement (#1002, option (a)); a statement of an engine before m4.19.0 is closed and read, never
repaired, except a Storno an older engine did not take back and a late booking no older statement credited, and anything
m4.19.0 cannot compute exactly refuses and names the older year to correct (2026-12-02, 2026-12-03).

- **Facts, read without any amount.** A finalized statement counts a movement when its frozen record holds it (m4.18.0 and
  later); older: the movement was booked before its `finalized_at` and its engine dates it in its period: by the value date
  from m4.12.0, by the assigned month before. A statement of m4.12.0 to m4.17.x is a *transition year* exactly when its
  payload holds `inputs.payment_transition`; it read the member of the chain of that period that was the newest finalized
  at its `finalized_at` (before PR #1068 `previous_statement` kept only `superseded_by_id IS NULL`, so while the correction of
  that year was a draft it read none and wrote no key), leaves out what that member counts and adds what it left out (assigned
  month past its end, or booked after its finalization). Without the key a statement counts by value date alone, whatever the
  period before holds. A root before m4.10.0 has no levy block: it counts (closes) every Sonderzahlung dated in its period
  whenever booked and credits none. An assigned-month year credits only the owners its roster froze (`paid_advances`): it
  closes the payment of an owner it does not list without crediting it, so a take-back (target) and the leaving-out of a
  transition year (it holds that owner's payments whole) ask whether the year *credited* the payment, never only whether it
  counted it (review round 2 of #1145; the issue's rules 2 and 4 read "counts" there). A transition year carries a Sonderzahlung of the year before as it carries a payment, also
  after a year without levy block: `payment_transition.net_received_in_period` does not gate what it catches up on the levy
  block, and the facts follow the code that froze the statements (the design text names `payment_record.py:205`, which gates
  only what is left out).
- **Target.** A payment lands in the period of its value date; the Storno of a payment that a finalized statement credited,
  and whose period's standing statement still credits it, in the period of its Berlin booking day, else where its payment
  lands. If the root of that period is finalized and does not close the movement (an assigned-month year counts a payment
  assigned to months past its end only in part), it lands in the first later period whose root closes it or that has no
  finalized statement. A statement counts a movement when its period is the target, when a finalized m4.19.0 member of its
  chain holds it (a correction never drops a credit), or when an older member counts it by facts and another chain relied on
  that (a standing statement of another period counted the movement in its own period after that member was finalized).
- **Cash.** `cash = s - Σ` of what the standing statements of the other chains of the reserve hold of the movement; the
  Storno takes back `Σ` of what they and this statement hold of its payment, less what they hold of the Storno. Older amounts
  are read only for a movement the statement counts by facts: m4.18.0 and later by their record, m4.4.0 to m4.17.x by the
  rule of their engine (`reproduce_record`, the arithmetic of #907) over the payments as they stood at their finalization,
  accepted only where it gives the per-owner figures they froze (else `weg_previous_year_payments_mismatch`, before m4.4.0
  `weg_previous_year_payments_unknown`, messages unchanged). A remainder outside `[0, s]` refuses with the first code naming the
  older statement that holds the movement. A statement that does not count a movement holds it at 0, never unknown.
- **Roles.** `received` (value date in the period), `carried` (value date before it: a late booking, #1002, or the catch-up of
  #907), `taken_back` (a Storno whose payment another statement credited), `kept` (a payment whose Storno another standing
  statement counts, decided as a fact without an amount), `netted` (both halves here, nobody else holds either), `rounding` (as before).
- **A late Sonderzahlung of a year without levy block** is not carried: the statement it would land in refuses
  (`weg_older_statement_correction_required`) naming that year, until a correction of that year counts payment and levy.
- **The parts of an entry are still those of m4.18.0** (`_with_parts`) until they are frozen per entry (#1119), the reserve
  ledger still reads its own (#1120). The engine version stays `m4.18.0` until then: the statements finalized between these
  parts and the release would freeze half of the rule, so none is finalized on staging in between.
- **A test aid.** `exactly_once` (cash half) checks that the standing statements hold every movement an m4.19.0 statement
  counted exactly once, that a reversed pair nets to nothing and that each record sums to its figures; `backend/tests/
  weg_record_rows.py` holds the event orders with hand figures and `backend/tests/test_weg_record_property.py` replays random
  orders of every engine against it.

