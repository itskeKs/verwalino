# ADR 0018: A WEG statement freezes which payments and Stornos it counted

- Status: accepted
- Date: 2026-12-02
- Issues: [#1062](https://github.com/itskeKs/verwalino/issues/1062) (the record, engine `m4.18.0`), [#916](https://github.com/itskeKs/verwalino/issues/916) and [#1002](https://github.com/itskeKs/verwalino/issues/1002) (the take-backs and late bookings that build on it), [#1120](https://github.com/itskeKs/verwalino/issues/1120) (the reserve ledger from the record, engine `m4.19.0`), [#1121](https://github.com/itskeKs/verwalino/issues/1121) (the statements that credited a take-back, named on the statement), [#1122](https://github.com/itskeKs/verwalino/issues/1122) (the statement that closed the year of a late payment, named on the statement), [#1260](https://github.com/itskeKs/verwalino/issues/1260) (the refunds that touch a finalized year, named on the statement), [#1343](https://github.com/itskeKs/verwalino/issues/1343) (the bank lines a cost position charged); the design is the comment „Design for way A“ on #916; builds on [ADR 0003](0003-gobd-immutability-mechanism.md)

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
  a property in one read (a constant number of statements however many owners and payments there are) and calls it. `plan_year_record` of the same
  repository builds the record of a whole plan year for the reserve (#466); no other module calls the builder. The
  paid figures of the statement and of `/paid-advances-derived`, the levy figures, the statement roster and its coverage
  check read the output of that function. `backend/tests/test_weg_payment_record_guard.py` fails when one of them
  derives payments on its own again. The reserve ledger kept its own reading until the engine that makes it read the record
  (`m4.19.0`, the amendment of 2026-12-08).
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

- Every draft and finalized WEG statement of `m4.18.0` and later carries `inputs.payment_record` inside the digest. The only visible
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
repaired, except a Storno an older engine did not take back, a late booking no older statement credited and a payment an older
year counted without crediting its owner (the third, 2026-12-10, below), and anything m4.19.0 cannot compute exactly refuses and
names the older year to correct (2026-12-02, 2026-12-03).

- **Facts, read without any amount.** A finalized statement counts a movement when its frozen record holds it (m4.18.0 and
  later); older: the movement was booked before its `finalized_at` and its engine dates it in its period: by the value date
  from m4.12.0, by the assigned month before. A statement of m4.12.0 to m4.17.x is a *transition year* exactly when its
  payload holds `inputs.payment_transition`; it read the member of the chain of that period that was the newest finalized
  at its `finalized_at` (before PR #1068 `previous_statement` kept only `superseded_by_id IS NULL`, so while the correction of
  that year was a draft it read none and wrote no key), leaves out what that member counts and adds what it left out (assigned
  month past its end, or booked after its finalization). Without the key a statement counts by value date alone, whatever the
  period before holds. A root before m4.10.0 has no levy block: it counts (closes) every Sonderzahlung dated in its period
  whenever booked and credits none. An assigned-month year credits only the owners its roster froze (`paid_advances`): it
  closes the payment of an owner it does not list without crediting it, so a take-back (target), the leaving-out of a
  transition year (it holds that owner's payments whole) and the late step (the next sentence's target rule, #1164) ask whether
  the year *credited* the payment, never only whether it counted it (review round 2 of #1145; the issue's rules 2 and 4 read
  "counts" there). A transition year carries a Sonderzahlung of the year before as it carries a payment, also
  after a year without levy block: `payment_transition.net_received_in_period` does not gate what it catches up on the levy
  block, and the facts follow the code that froze the statements (the design text names `payment_record.py:205`, which gates
  only what is left out).
- **Target.** A payment lands in the period of its value date; the Storno of a payment that a finalized statement credited,
  and whose period's standing statement still credits it, in the period of its Berlin booking day, else where its payment
  lands. If the root of that period is finalized and does not close the movement (an assigned-month year counts a payment
  assigned to months past its end only in part, and credits nothing of a payment of an owner its roster does not name, #1164),
  it lands in the first later period whose root closes it or that has no finalized statement. A statement counts a movement when its period is the target, when a finalized m4.19.0 member of its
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
- **The parts of an entry are those of m4.18.0 until #1119, the reserve ledger reads its own until #1120.** The engine version
  stays `m4.18.0` until then: the statements finalized between these parts and the release would freeze half of the rule, so
  none is finalized on staging in between.
- **A test aid.** `exactly_once` (cash half) checks that the standing statements hold every movement an m4.19.0 statement
  counted exactly once, that a reversed pair nets to nothing and that each record sums to its figures; `backend/tests/
  weg_record_rows.py` holds the event orders with hand figures and `backend/tests/test_weg_record_property.py` replays random
  orders of every engine against it.

## Amendment 2026-12-07: the parts of every entry (#1119; #916, #1002)

An entry freezes what the statement holds of a movement beyond its cash: `paid`, `levy` and, new, `out` (what leaves the
reserve for it). No migration, no table: `out` is one more key of each entry of `inputs.payment_record`, inside the digest, and
the organization import copies the entries as they are. The engine version stays `m4.18.0` until #1120; no finalized payload,
digest, PDF or API response changes, and a record of m4.18.0 that froze no `out` is read by the rule below.

- **Own parts.** Hausgeld `paid = cash`, Sonderzahlung `levy = cash`. The shares that are not pinned share
  `covered_reserve(H, R, Soll)` (`H` the `paid` of the Hausgeld and of the pinned entries, `R` the cash of those shares) over
  the positive shares in the order value date, booking time, id, each at most its cash; their `out` is
  `reserve_contribution_correction(H, R, Soll, hs, planned)` (`hs` the reserve cash of the Hausgeld entries, `λ(m)·cash/s(m)`
  summed exactly and rounded once to the cent, `planned` the planned reserve contribution of the owner), each at most its `paid`
  and any excess on the last; a payer credited in full has `paid = out = cash`. `λ` and `planned` are the rows of the reserve
  ledger (the earliest finalized row of a payment first, then the draft's).
- **Pins.** A `kept` or `taken_back` entry, and the Storno of a `netted` pair, takes the negated sums of what the other
  standing statements hold of its unit, so that a reversed pair nets to nothing in `paid`, `levy` and `out` over the standing
  statements. A payment this statement holds in part whose Storno takes all of it back is pinned as a pair (its Storno takes
  the parts of the others, the payment counts as pinned); a `kept` payment is pinned only where another statement holds cash of
  its Storno. A `taken_back` entry with `cash` 0 is stored when its `paid` or `levy` is not 0 (the paid-only take-back below).
- **Older statements.** The parts of a pair are those of its credit: what the cover of the year that credits the payment
  gives it (row 16 of #916), which a take-back mirrors. An older statement (one that froze no parts: every engine before this
  one, and a record of m4.18.0 without `out`) is therefore read only as a figure of a credit. It is *readable* for an owner
  when the split its ledger booked for its own period (rows with `correction` `SPLIT_RESERVE` dated the end of its period, the
  #917 catch-up rows included) is what the rule gives over its holdings and it holds no take-back of a share (the Storno of a
  share in cash, not netted there) beside another share of his (the design's "a #907 take-back beside another share": its own
  rule put the take-back's negative cash among his shares, so their pooled cover is a figure of neither); then a share's `paid`
  is its frozen `paid` or the cover in cover order, its `out` the rule's allocation. An older take-back is read only beside an
  older credit, where both halves of the pair are older (what its figure took back, floored by its cover, which the paid-only
  take-back below completes); beside a credit of this engine (the statement that pins holds it, or one of the others that froze
  its parts does) it is unknown. Every other share part of his in an older statement is unknown, and a pin that needs it
  refuses (`weg_older_statement_correction_required`, naming it) or, in a correction of an older chain, defers a credit (below). A late
  split row (dated the end of an earlier period) is attributed to the late payments of that owner and period that the same
  ledger listed: of one unit, and its statement counted a half of that unit in its own period, it is part of the unit's `out`;
  of one unit otherwise, not read (the ledger part books its counter-entry); of several units, a pin that meets it refuses.
- **Paid-only take-back.** A Storno that this statement holds no cash of gets a `taken_back` entry with `cash` 0 and the pinned
  parts when another standing statement holds the payment or the Storno, their cash of the pair nets to nothing, they are not
  both in one statement, the pair's `paid` or `levy` over the others is not 0, and either this statement's chain counts the
  Storno or this period is the first from its booking day whose root does not exist yet or froze its parts (so a further
  correction of that root takes the pair back again) while every statement holding the pair is older (before m4.19.0). Its
  parts are read as above: both halves older, the take-back the owner's only share in its statement; otherwise it refuses.
- **Deferral and R4.** A correction of an older chain whose pin needs a part that cannot be read counts the credit of that unit
  by its own rule (*deferred*): a `kept` payment, or a pair that it holds both halves of (`netted`), as one. A take-back never
  defers: a `taken_back` Storno (also one it holds with a part of its payment) whose pin needs a part that cannot be read refuses
  in a correction as in any other statement (R1, or R6/R7 for an amount not reproduced), naming that older statement. R4 is
  one rule over every deferred unit of every standing statement: while anything is deferred, every statement refuses except
  one that replaces a standing statement of an older engine (a correction of a year an older engine finalized, which pins
  what it can read and defers a credit it cannot pin). The refusal names, of all the older statements a deferred part cannot
  be read of (the holder of the other half, a split its ledger booked otherwise, a late row of several units, an amount that
  is not reproduced), the first by period; one statement stands per period, so the order is total, and the named statement
  is of an older engine, so its correction is never refused by R4. When it stands, the correction pins against what the
  deferred one holds. Which entries are deferred, and by which older statement, is recomputed
  from the record and the older statements, never frozen.
  - *Sound*: what is deferred is a credit, and its own rule is what the year of the payment credits by its cover (rule 1),
    which is the figure the take-back of the Storno's year mirrors once that year is corrected. The own rule of a take-back is
    no such figure: its negative cash sits among the shares of its year and takes their cover, so a credit pinned to it would
    freeze that year's pooled arithmetic as the credit. A take-back of this engine is therefore only ever pinned, to a credit
    of this engine or of a readable older statement; an older statement's take-back is read only beside an older credit and
    only where it is the owner's only share there, where what its figure took back is its floored cover and nothing else (the
    case the paid-only take-back completes); beside a credit of this engine it is unknown, so the correction of the payment's
    year counts the credit by its own rule (deferred) and the correction of the Storno's year pins against it. Which
    statement deferred or pinned what is read as of its finalization by the test aids (`oracle`, `exactly_once`): a later
    correction of another year can make a deferred part readable or a pinned one unreadable. A statement finalized while a unit is deferred is a
    correction of an older year, which reads every part it pins or defers it itself; no new year and no further correction of
    a statement of this engine is finalized on top of an open unit.
  - *Ends*: let μ be the number of periods whose standing statement an older engine finalized. Every finalization R4 lets
    through while something is deferred replaces such a statement by one of this engine, so μ falls by one, and no finalization
    raises it. A deferred part is always one of an older standing statement, so at μ = 0 nothing is deferred and R4 refuses
    nothing. The refusal of a take-back names an older statement of an earlier period: a Storno lands in the period of its
    booking day or a later one, after the statement that credited its payment (a correction that drops the credit sends the
    Storno after the payment), and an older ledger lists a movement as late only at or before the statement that counts it
    (#916 §3.6). So the correction of the earliest older statement is refused neither by R4 nor by that rule, and at most μ
    corrections end every wait; a take-back waits for the year of its credit, which is corrected first. A credit of this
    engine beside an older take-back defers in a correction of an older chain, and any other statement that reads it (a new
    year's paid-only take-back) refuses naming the take-back's year, an older statement whose correction is let through and
    reads that credit. R1, R6, R7 and the levy refusal also name older statements, so R4 never refuses the way out of another
    refusal. The order walk `tests/engine/test_payment_pair_reading_grid.py` checks it over every order of its grid.
  - *Amends the design of #916*: its R4 (§3.5, §3.6 iii) let only the named year's correction through, per deferral, and across
    deferrals named the one it met first. Two units that cannot be read in two different years then made each year's correction
    wait for the other (review round 2 of PR #1161), and a correction of the named year that another rule refuses (a late
    Sonderzahlung of a year without levy block, which names that year) waited for a year whose correction waited for R4. Its
    trigger was also narrower, only an older statement holding cash of the other half; netted pairs and late rows came with
    review round 1. Its deferral (§3.6 iii, "counts its own half by its own rule"; rule 4 of #1119) took in the take-back as
    well (review round 3 of PR #1161): row D1 corrected from 2026 first let 2026' count the Storno of 1.000,00 € among its
    shares, which took the cover of its share of 400,00 € (2026' 10.000,00 € instead of 9.400,00 €), and 2025' then pinned
    its credit to that (11.000,00 € instead of 12.000,00 €): the owner was credited 21.000,00 € of the 21.400,00 € the bank
    holds against an unpaid Soll of 24.000,00 €. Now the correction of 2026 waits for 2025's and the figures are D1's. Its
    reading of older statements (§3.3; rule 2 of #1119) read a take-back in an older year by that year's own rule wherever its
    ledger's split matched the rule over its holdings, which a pooled cover of 0 always does (review round 4 of PR #1161: 2025
    by v0.5.0 credits 11.000,00 € and a share of 1.000,00 €; 2026 by v0.5.1 holds the Storno beside Hausgeld 12.000,00 € and a
    share of 1.000,00 €; 2025 corrected first pinned its credit to that take-back's `paid` 0: 2025' 11.000,00 €, 2026'
    12.000,00 €, 1.000,00 € short of the bank). Now a take-back beside another share is not readable, as §3.3 lists it, and an
    older take-back is never read beside a credit of this engine: 2025' 12.000,00 €, 2026' 12.000,00 € in either order.
- **A test aid.** `exactly_once` gains the parts half (a reversed pair nets in `paid`, `levy` and `out`, an unreversed share holds a
  `paid` between 0 and its amount, a pair held by older statements only is taken back once its period stands, a statement
  deferred no take-back when it was finalized) and `oracle` recomputes the split of an m4.19.0 statement from its record alone,
  with its pinned entries as they were when it was finalized.

## Amendment 2026-12-08: the reserve ledger from the record (#1120; #916, #1002)

The Rücklagenbuch of a statement is computed from its payment record. Engine `m4.19.0`; no migration, no table and no new
`settlement_line.line_type`. The payload keeps its shape: the rows of `reserve_ledger.entries` gain the key `movement_id` and the
values `PINNED`, `COUNTER` and `KEPT` of `correction`, and `reserve_ledger` gains `opening_corrections`; the organization import
remaps `movement_id` with every other id. A statement of an older engine is read and never rewritten (ADR 0003); the repairs
of the ledger are the two the owner decided (2026-12-02, 2026-12-03, 2026-12-06): the take-back of a Storno an older engine did not
make, and the credit of a late booking no older statement credited, each with the counter-entry of the older statement's row (the
third repair, of 2026-12-10, #1164, is the amendment of that day).

- **One function.** `app.engine.reserve_ledger.record_ledger` takes the record of the statement (`PaymentRecord`: its entries, the
  `pinned` movements, the owners `in_full`, the `counters` and `kept` rows, the `holders` of older statements, the movements it
  `counted`, a zero cash included, and the reserve cash `lam`), the standing ledgers of the other periods of the reserve (`Booked`:
  one statement per period, the standing WEG statement, else the standing asset report, as #1067 defines them
  (`weg_statement_chain`), with the finalized members of its chain), the ledgers of the finalized members of its own chain and
  the booked movements, and returns the rows, the opening balance and `opening_corrections`. It selects nothing by value-date window or
  booking time: the selection of `ReserveLedgerService` (`booked_at > finalized_at`, the consumed set, the late-delta loop that
  re-covered the split of a closed year, the #917 catch-up loop, `_reserve_credited_in_full`, the Storno's read of its
  original's row) is gone. `ReserveLedgerService.read_with_record` builds the record once; the ledger, the paid Hausgeld, the levy
  figures and the frozen snapshot read that one record.
- **The reserve cash `λ`.** A Rücklagenanteil and a withdrawal its signed amount, a Sonderzahlung 0,00, a Hausgeld payment the
  earliest row of a finalized ledger that lists it, else its reserve assignment, else its plan share, else `UNASSIGNED` (the
  calculation refuses until it is assigned, an assignment of 0,00 books 0,00), a Storno the negated `λ` of its payment.
  `L[m]` is what the standing ledgers of the other periods list of a movement `m`.
- **Rule 1, cash rows.** For each movement the record counts and each one a finalized member of the own chain listed
  (continuity: a correction lists again what the statement it replaces listed, and nothing it did not): a payment `λ − L`, a Storno
  `−(L[p] + S[p]) − L[q]` (`p` its payment, `S[p]` this ledger's row of `p`). A withdrawal is listed by the statement of its
  value-date period, by a later one where it was booked after the root of its period was finalized, or by a correction of a
  chain that listed it: `λ − L`. Kind `CONTRIBUTION` or `WITHDRAWAL` in the period of the value date, else `LATE_CASH` with that
  component and the value date. A Hausgeld payment without a reserve part keeps its row of 0,00 where no other ledger lists it.
  What another ledger lists is never listed again, so no movement is listed twice or, among the standing ledgers, not at all.
- **Rule 2, out rows.** What leaves the reserve for a share is the `out` of its entry (#1119). Per owner the split, the
  negated sum of the `out` of his entries that are not pinned (dated the last day of the period, `correction` `SPLIT_RESERVE`): a
  `CONTRIBUTION` row for the entries of the period and a `LATE_CASH` row (component `CONTRIBUTION`) for the `carried` ones, beside
  their late cash, so that the statement's line of the owner's contribution and its line of late bookings keep their meaning
  (both rows are the owner's own split, `Ledger.split`); per pinned entry one `LATE_CASH` row (component `CONTRIBUTION`), the negated `out`, with `correction` `PINNED`,
  the `movement_id` of the entry and the reason „Rücklagenanteil zurückgenommen (Zahlung vom TT.MM.JJJJ)“. A payer credited in
  full (#917) has `out = paid = cash` on each of his shares and so leaves the reserve through his split row (reason „Rücklagenanteil
  in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben“); there is no catch-up row.
- **Rule 3, counter-entries** (owner decisions of 2026-12-03 and 2026-12-06 on #916). An older ledger books a *late split row*
  (dated the end of an earlier period) for what a late booking or a Storno changed in the split of that period. Such a row of
  exactly one unit, not anchored (a #907 transition year that counted the unit itself holds it in the unit's `out`), that meets a
  pinned or `carried` entry of that unit in the draft, is countered by the first m4.19.0 statement holding such an entry, unless a
  standing m4.19.0 ledger of another chain counters it already: a `LATE_CASH` row (component `CONTRIBUTION`), the row negated,
  dated the end of the period the row corrects, `correction` `COUNTER`, `movement_id` the payment of the unit, `row_period_end` the
  end of the period of the statement whose ledger holds the row (two older ledgers may each hold a row of one unit for one period,
  and each is countered once), reason
  „Gegenbuchung der nachträglichen Rücklagenbuchung der Abrechnung {Zeitraum}“ (the period the row corrects). The pin and the split of the draft are computed as
  if the row did not exist, so the counter-entry takes it back out of the reserve. One rule for every component of the unit: a
  Rücklagenanteil Storno (C2), a late Rücklagenanteil (L08), a Hausgeld Storno (L06), a late Hausgeld payment (L07); none is
  refused and the user does nothing. An m4.19.0 correction of the year that holds the row keeps a countered row (`correction`
  `KEPT`, the row itself, so that it still nets with the counter-entry of the other chain) and drops an uncountered one (the
  correction computes the unit by its own rule). A row of several units that a `carried` entry meets refuses with R1 („… eine
  nachträgliche Buchung mehrerer Zahlungen in einem Betrag über die Rücklage verrechnet hat“) naming the statement that booked it,
  whose m4.19.0 correction drops it. A `carried` entry whose reserve cash an older ledger listed in its own period while its
  statement does not hold it (an assigned-month record beside its value-date ledger) refuses with R1 (parts) naming that statement
  where its split cannot be read for the owner (§ readability of #1119): that split may have taken the movement out of the reserve
  already, and the draft would take it out a second time.
- **Rule 4, the opening.** `opening_balance` is the opening of the first standing statement of the reserve plus the sum of
  `closing − opening` of the standing statements before this one; `opening_corrections` is that minus the closing of the prior, so a
  correction of an earlier year that was finalized after the later year changes nothing in the later year and the next year opens
  with the difference. The closing is computed as before; `RESERVE_PERIOD_GAP` stays.
- **R2** („eine Zahlung dort doppelt oder gar nicht in der Rücklage steht“, `weg_older_statement_correction_required`, as R1 with
  the reason `listed`) refuses the ledger where (1) the other standing ledgers list a movement this statement is responsible for
  other than 0 or `λ` once; (2) a Storno it counts finds its payment listed, with its own rows, other than 0 or `λ` once, or its
  Storno listed while none lists the payment; (3) another standing older record counts a movement of another period with
  `λ ≠ 0` that no standing ledger lists, outside the continuity of its own chain; and (decision (a) below) (4) a Storno it counts
  finds its payment held more than once by the other standing statements. It names the older ledger that lists the movement last,
  or the older record that holds it. **R3** („ihr Anfangsbestand nicht zum Endbestand des Vorjahres passt“) refuses where two
  consecutive standing statements `a` and `b`, `b` the older one, are both of an older engine, `b` opened otherwise than `a`
  closes, and the member of `a`'s chain that stood when `b` was finalized was since replaced by a correction (an older engine's,
  as `a` is one of an older engine): not where that correction was created before `b` was finalized and `b` opened at the closing
  of the member that stood (owner decision of 2026-12-03: left as it is, row Q3a, `opening_corrections` carries the difference),
  and never for a gap an m4.19.0 correction left; it names `b`. R3 refuses as well, whatever the engines and the periods, where `b`'s
  opening was typed in by the manager — a statement of before the reserve ledger (v0.1.x, `reserve_opening_balance`), told by its
  payload, which holds no `reserve_ledger`; a statement with a ledger opened at the closing of the year before and typed an opening
  in the first year of a reserve only (`RESERVE_OPENING_IMPORT_ONLY`, since migration 0149) — and that opening is neither `a`'s
  closing nor the closing of the member of `a`'s chain that stood when `b` was finalized (where none stood, `a`'s closing alone):
  the standing sum cannot tell such a gap from money and would show it as „Anpassung aus Korrekturen früherer Abrechnungen“, and
  older data is not repaired (owner decision of 2026-12-02; review round 1 of PR #1182). The first statement of a reserve keeps its
  typed opening, and so does a typed opening that met the year before; one that met the member that stood is read like a derived
  one (R3 above, or the sum where an m4.19.0 correction replaced that member). R3 is checked before the cash rows, the earliest pair
  that does not meet first, so a draft that meets R3 and R2 at once names the year of R3. The way out of both is the way of every
  R1: a correction of the named statement, finalized, then calculating again; the correction of a typed year opens at the closing
  of the year before and books its year from the payments, so a typed difference without bookings is carried nowhere. A refusal names a Vermögensbericht as such („Der Vermögensbericht … wurde mit
  einer älteren Programmversion finalisiert“) and calls a refused Vermögensbericht „Dieser Vermögensbericht“.
- **Asset reports and the history.** A Vermögensbericht of a period that a standing WEG statement of its scope covers copies that
  statement's ledger; otherwise it computes rules 1 to 4 over the record of its period. No payment record reads an asset report, so
  an owner payment of such a period booked after the report was finalized is counted by no record: the next ledger lists its
  reserve cash, as it lists a late withdrawal. The ledger reads the standing statements of
  every period of its reserve, later ones too (they list what they list): a whole-property reserve asks the history guard
  `reserve_history_access` up to the last period, as the record already did, so a user who may not read one of them gets the
  generic `RESERVE_NOT_FOUND`; a Teil-Abrechnungskreis with its own reserve reads its own statements.
- **Test aids.** `exactly_once` gains the ledger half: on every movement a statement of the new engine counts, holds or lists the
  standing ledgers list `λ` once between them (withdrawals included), and per owner what the ledgers of the new engine took out of
  the reserve (split rows and pinned rows, not counter-entries and kept rows) is the `out` of his entries; `oracle` gains the row
  half (the split row is the negated unpinned `out`, each pinned row the negated `out` of its entry). The ledger columns of
  `backend/tests/weg_record_rows.py` (rows 16, 31, 42, C2, L06 to L10, Q3a, Q3b, Q3m; the fixtures of `backend/tests/weg_older/` now
  capture the ledger that the older tree's own `ReserveLedgerService.read` booked) and the property test of
  `backend/tests/test_weg_record_property.py` run both paths, the older engines and then m4.19.0; its exemption for a pair listed
  twice by older statements is gone, the four seeds that needed it (8041515, 8130590, 8134522, 9637661) are the refusals of R2
  clause 4.

### Decisions of this amendment that the issue does not settle

(a) **R2 on the record, clause 4.** The double listing of PR #1145: a correction of an older engine counts a payment by its value
date that the transition year after it had already carried, its Storno booked after that year; each half of the pair is then held
twice by older statements. The statement that takes the Storno back would net the double listing instead of taking back what was
credited once. The placement refuses (`Placement.cash`): a Storno the statement counts whose payment the other standing statements
hold with the opposite sign or beyond its amount (outside `[0, s]`) refuses with R2, naming the older statement that holds the
payment last (the newest by `finalized_at`, then id). The way out is the correction of that older year by this engine, which counts the
payment where it belongs; the second step of the same history (the carrying year corrected by this engine first, seed 9637661) is
refused alike. This is what the lines of PR #1145 on #1120 asked of R2, and it is why the property test needs no exemption.

(b) **Reliance on a record of m4.18.0 and later.** A correction of an older chain keeps an older member's credit of a movement where
another chain *relied* on it (`Placement.relied`): a standing statement of another period, finalized after that member, counted the
movement in its own period (m4.19.0: its target as of its finalization) or read the older member and left the movement out (a
transition year), and that statement does not hold all of the movement itself. Until this amendment only a standing statement of
m4.19.0 could rely by holding less than all of it; now every standing statement that froze a record (m4.18.0 and later) does, and a
statement without a record keeps the transition year's test. Reason: 2025 by v0.5.0 credited by its assigned month a share valued
2026, and 2026's transition year was corrected at m4.18.0, a record that holds the take-back of that credit. A further correction of
2025 then found nothing relying on its credit and dropped the share (2025 11.000,00 € instead of 12.000,00 €), and with #1119 the
take-back in 2026 stood, so the owner was 1.000,00 € short until 2026 was corrected again (line `1161-m418-further-correction-short`
on #1120); the same state arises one year earlier, 2024 by its assigned month and 2025, 2026 by v0.5.1
(`1161-m418-interim-one-year-earlier`). `backend/tests/engine/test_payment_pair_reading_grid.py` runs the further correction of every
year for both engines and draws the assigned-month year one year earlier.

(c) **The opening adjustment is a note, not a line type.** `opening_corrections` is a field of the ledger and the Rücklagenbuch shows
it as the line „Anpassung aus Korrekturen früherer Abrechnungen“. On the statement its sum would be a line of its own, which needs a
new value of `settlement_line.line_type` (a migration of its CHECK constraint), and the issue allows none. The line `RESERVE_OPENING`
(„Erhaltungsrücklage Anfangsbestand“) therefore keeps its amount, the opening balance of the ledger, and its note names the
adjustment where it is not zero: „Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €“
(the amount with its sign). The payload carries `opening_corrections` in `reserve_ledger`. The same note, from one function
(`app.engine.reserve_ledger.opening_note`), stands on the line „Erhaltungsrücklage Anfangsbestand“ of a Vermögensbericht, whose
ledger, computed for a period without Jahresabrechnung or copied from the Jahresabrechnung of its period, holds the same field:
its page and its PDF say what its opening holds, as the statement does.

## Consequences of the amendment of 2026-12-08

- From `m4.19.0` a payment is listed once over all standing ledgers of a reserve and what leaves the reserve for it is what the
  record says; a Storno or a late booking moves nothing between closed years. A correction of an earlier year changes the next
  statements' opening only through `opening_corrections`, never a later year's figures.
- A statement of an older engine that cannot carry the new one refuses naming the year to correct, one correction at a time, the
  earliest older year first (R1, R4, R6 and R7 as before; R2 and R3 are two more reasons of the R1 refusal, with the same status
  and the same way out).
- Every finalized payload, digest, PDF and API response of an older statement is unchanged.

## Amendment 2026-12-09: which statements credited a take-back (#1121; #916)

A `taken_back` entry freezes which standing statements credited what it takes back, so that the page, the API and the PDF of the
statement of the Storno can name the year that credited the payment. The standing statement of a period changes with every
correction, so the answer cannot be derived later. No migration, no table: `credited_by` is one more key of such an entry in
`inputs.payment_record`, inside the digest, and the organization import remaps its ids with every other id of a payload. The engine
version stays `m4.19.0`.

- **What it holds.** The ids of the other standing statements of the reserve (bare UUID strings, in period order) whose `paid` or
  `levy` of the payment and its Storno, summed, is positive like what all of them hold of the pair together (`Placement.credited_by`,
  which reads the very parts the pin of the entry negates), the standing member as it stood when the statement was read: a later
  correction of the credited year changes nothing of it. Not named: a statement that holds the Storno in cash only with a `paid` of
  0,00 (an older engine's take-back of a share), one that holds both halves of the pair and nets it, and one that took a part of the
  credit back.
- **When it is written.** Only on a `taken_back` entry that pins parts and names at least one statement, and only for a credit:
  the Storno of a refund (an outgoing payment) gives back what the refund of the earlier statement charged the owner, what the other
  statements hold together is negative, so the entry names none and its statement shows no line; its `paid`, `levy` and `out` are what
  the rule gives them (a refund of 200,00 € inside a finalized year, reversed in the next, raises that year's paid Hausgeld by
  200,00 €). A record without a `credited_by` on any entry keeps the payload it had: every statement of `m4.18.0` or older, every
  other role, a take-back whose pinned `paid` and `levy` are 0,00. A finalized payload is never given the key afterwards (ADR 0003).
- **Who reads it.** Not the placement: `RecordEntry.credited_by` is written into the payload by `entries_payload` and not read back
  from an older statement (`_entries`), because nothing that reads an older statement uses it. The lines of a statement are built
  whenever page, API and PDF are drawn, from the frozen payload and from facts that never change after booking and finalization
  (the value date of the reversed payment, the booking time of its Storno, the period of each statement named;
  `app.services.weg_takebacks`); nothing is recalculated and a statement that cannot be read is left out of the line.

## Amendment 2026-12-09: which statement closed the year of a late payment (#1122; #1002)

A `carried` entry that the late step of the placement placed (a payment booked after the statement of its value-date year was
finalized, left to a later period by that statement's engine, or held by that statement only in part, the rest being carried), and the `kept` entry of the same payment in the correction of the
year that carried it, freezes the statement that closed the year without the payment as `closed_by`, so that the page, the API and
the PDF of the statement that credits it can name the payment and the year that was already closed. As for `credited_by` no
migration and no table: `closed_by` is one more key of such an entry in `inputs.payment_record`, inside the digest, and the
organization import remaps its id with every other id of a payload. The engine version stays `m4.19.0`.

- **What it holds.** One bare UUID string: the root, the first finalized statement, of the period of the payment's value date
  (`Placement.late_root`, the statement the late step passed). A correction of the closed year never counts what the root left out
  (of a payment the root holds in part it counts what the root counted), and the
  page says which statement was closed, so it is the root and not the member of the chain that stands now. Where the payment passed
  several statements (a year that closed without it and a later one that left it out as well), it is the one of its value-date year.
  Not named: a payment whose year has no finalized statement (nothing was closed), a Storno (it lands by its booking day and is a
  `taken_back` entry), a payment that nets with its Storno in the statement (`netted`).
- **A payment the closed statement holds in part.** An assigned-month statement (`m4.4.0` to `m4.11.0`) counts of a payment that is
  assigned past its end only the months that lie in its period, and the late step passes it (`Placement.closes` is false): the payment
  lands in the next period with what is left, and the key names the root although the root holds a part of it. A Hausgeld payment of
  1.200,00 € (value date 15.06.2025) assigned to the whole year 2025, in a statement of 01.01. to 30.06.2025 finalized by `m4.10.0`, is
  counted for 600,00 € by it and carried for 600,00 € by the next statement, which names the root: the key therefore means what the
  closed statement does not contain, not that it contains none of the payment. The amount of the line is the `cash` of the entry (600,00 €),
  never the amount of the whole payment, and the paragraph above the lines says only that: „Soweit eine Zahlung in der abgeschlossenen
  Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.“
  The correction of the closed year counts what the root counted (`received`, 600,00 €) and names no year; where a later year holds the
  Storno, it keeps the payment (`kept`) and still names no year, because the value date lies in its own period (`_lies_outside`),
  whichever day of the period it is (guard rows H1, H1k, H1b).
- **When it is written.** Only on a `carried` entry placed by the late step (or its `kept` entry, next item) and only for a credit,
  an entry whose cash is positive:
  a refund booked late (an outgoing payment) counts negative in the statement that carries it, and the key and the line are for what
  the statement gives to the owner for a closed year; the copy for a late refund is not decided and is recorded as a question of the
  owner on #651, so such an entry has the payload it had. A record without a `closed_by` on any entry keeps the payload it had: every
  statement of `m4.18.0` or older (the `carried` entries of the #907 transition included), every other role, and a late payment whose
  year was closed by no statement. A finalized payload is never given the key afterwards (ADR 0003).
- **The `kept` entry of a late payment.** A `kept` payment is one whose Storno another chain holds. Once a later year has taken the
  Storno of a late payment back, the correction of the year that carried it keeps the payment: the role of the pair wins over
  `carried` (`_roles`), the correction still counts the cash (the paid Hausgeld of the year does not change) and still names the
  closed year. The key is written on that entry too, from the same predicate as for `carried` (`Placement.late_root`) and only
  where the value date lies outside the period of the entry (a `kept` payment of the period itself was not placed by the late
  step), never read back from the frozen record of the root: the page of the correction says what the page of the root said.
- **The roles of an entry** (`RECEIVED`, `CARRIED`, `KEPT`, `NETTED`, `TAKEN_BACK`, `ROUNDING` in `app.engine.payment_record` and
  `app.engine.payment_placement`), whether a payment placed by the late step can have each in a correction or a successor record, and
  whether it then needs the key:

  | Role | Can a late-step payment have it? | Key |
  | --- | --- | --- |
  | `received` | No. The late step lands a payment in a period after its value-date period, so its value date lies outside the period of the entry. | none |
  | `carried` | Yes: in the first statement that counts it and in every correction of that statement (it keeps what the root counted). | yes (guard rows 21, 21c, 21s, 30, 30p, T1, L05, H1, H1b and others) |
  | `kept` | Yes: the correction of the year that carried it, where another chain (a later year) holds its Storno. | yes (guard rows 21k and H1k; the control: a `kept` payment of its own period has none, engine test and row H1k) |
  | `netted` | Yes: carried and reversed before the statement is finalized, both halves here. | none: the pair credits nothing (rows 22, 22b) |
  | `taken_back` | No. It is the entry of a Storno, which lands by its booking day or follows its payment into the draft (`netted`), and `late_root` is none for a Storno. | none (its line is `credited_by`, #1121; row 21t) |
  | `rounding` | No. It has no payment. | none |
- **Who reads it.** Not the placement: `RecordEntry.closed_by` is written into the payload by `entries_payload` and not read back
  from an older statement (`_entries`), because nothing that reads an older statement uses it. The lines of a statement are built
  whenever page, API and PDF are drawn, from the frozen payload and from facts that never change after booking and finalization
  (the value date of the payment, the period of the statement named; `app.services.weg_late_bookings`); nothing is recalculated, a
  statement that cannot be read leaves its period out of the line, and the amount of the line is the `cash` of the entry.

## Amendment 2026-12-09: the refunds that touch a finalized year (#1260; owner decision on #651)

A refund (an outgoing payment) that touches a finalized year is named on the statement that counts it, in two cases, and the counting
stays as it is (a refund counts once, in the first statement that is not finalized). No migration, no table, and the engine version
stays `m4.19.0` (no release tag carries it yet, the release rule of #916): both facts are keys of an entry in `inputs.payment_record`,
inside the digest, and the organization import remaps their ids with every other id of a payload.

- **A refund booked after its year was finalized** is a `carried` entry (or `kept`, in the correction of the year that carried it) with a
  negative cash. It freezes `closed_by` like a late credit does (the amendment above): the key is written for an entry whose cash is
  not zero, where #1122 wrote it only for a positive one, and the same predicate (`Placement.late_root`) decides it. A credit's cash is
  in `[0, s]` and a refund's in `[s, 0]`, so the sign of the cash tells which of the two a line is, and the line needs no field of its
  own. The line is one more of „Nachträglich gebuchte Zahlungen“: „Hausgeld, Rückzahlung vom {Wertstellung} (Abrechnung {Zeitraum}
  bereits abgeschlossen): −{Betrag}“, the amount the `cash` of the entry with the minus sign (U+2212), „Zahlung“ replaced by „Rückzahlung“.
  A refund that is reversed before the statement is finalized is `netted` with its Storno and names nothing.
- **The Storno of a refund** gives a debit back. Its `taken_back` entry pins the negated, positive parts that the other standing statements
  hold of the pair; where their `paid` or `levy` sum is negative it freezes those statements, in period order, as `charged_by`
  (`Placement.charged_by`, which shares `credited_by`'s reading of the held parts and mirrors its sign: `credited_by` names the statements
  of a positive sum, `charged_by` those of a negative one, so a take-back names at most one of the two keys). The key exists only on a
  `taken_back` entry that names a statement: a refund whose `paid` and `levy` are nothing (a share the cover left at 0,00) names none
  and has no line, and a line of 0,00 never appears. The line is under its own paragraph „Zurückgenommene Rückzahlungen“, after the
  credits taken back: „Hausgeld, Rückzahlung vom {Wertstellung}, storniert am {Tag des Stornos}, wieder gutgeschrieben {Betrag}“, the
  amount the `paid` of the entry (for a Sonderzahlung its `levy`). The decided line names no statement, so no period is read; the ids are
  frozen because the standing statement of a period changes with corrections and could not be told later.
- **Nothing before the keys changes.** A line exists only where the frozen entry carries its key, so a statement finalized before this
  change (every statement of `m4.18.0` or older, and a record of `m4.19.0` frozen on staging before the keys) names neither refund, and
  its payload, digest, page, API answer and PDF are what they were (ADR 0003): the key is never given to a finalized payload afterwards.
  The facts the lines read besides the record are the value date of a payment and the booking time of a Storno (rows that never change);
  nothing is recalculated.
- **Who reads it.** Not the placement: like `credited_by` and `closed_by`, `charged_by` is written by `entries_payload` and not read back
  from an older statement (`_entries`).

## Amendment 2026-12-10: a payment of an owner the year before did not list (#1164; #1002, #916)

A statement of an engine before m4.12.0 that froze a roster (`paid_advances`) credits only the owners of that roster
(`Statement.credits`): m4.4.0 to m4.11.x by the assigned month, and just as m4.3.x and before, whose paid figure could be typed in,
and a statement of an unknown engine version, which is read as the oldest. It still counts and closes the payment of any other
owner that was booked before it was finalized, for example a buyer who holds the unit from the next year and paid on 20.12.2025: the
late step asked only whether the statement *counted* the payment, so the payment landed in 2025, which credited it to nobody, and no
later statement carried it (Σ 0,00 € over all statements against the bank's 600,00 €).
`exactly_once` did not see it: it checks the movements an m4.19.0 statement holds, and none held this one. No migration, no table,
no new refusal code, and the engine version stays `m4.19.0` (no release tag carries it yet, the release rule of #916).

- **Decision: carried, not refused; the third automatic repair of older data.** Owner decision of 2026-12-10 on #1164: carry, not
  refuse. A payment of an owner whom an older finalized statement (an engine before m4.12.0) counted but did not list is credited
  once by the first later period without a finalized statement, named with the year that closed it, with no action by the manager.
  The lean rule of 2026-12-02 repairs older data in two cases (the take-back of a Storno an older engine did not make, #916, and the
  credit of a late booking no older statement credited, #1002); this is the third, and the older statement stays as it is.
  `Placement.closes` (the late step) asks the question the take-back test asks (`credited_before`, `Statement.credits`): a statement
  that counted a movement without crediting its owner holds nothing of it, so it does not close it.
  The movement lands in the first later period whose root closes it or that has no finalized statement, exactly like a payment booked
  after its year was finalized (#1002): `carried`, once, and its line names the root of the year it was counted in
  (`Placement.late_root`, #1122): 2026 shows 600,00 € and „Hausgeld, Zahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025
  bereits abgeschlossen): 600,00 €“, 2025 and every correction of it hold nothing of the payment (the history below is the exception).
  Where the next year is finalized already and did not count it (a transition year leaves what the year before closed to that year, a
  year of this engine finalized before this amendment holds no entry of it), the first period after it without a finalized statement
  carries it: the cash of an entry is `s` less what the standing statements hold, so a correction that already holds the payment (a
  record of this engine finalized before this amendment) makes the later statement's cash 0,00 and nothing is counted twice. The same holds for a
  refund to such an owner (an outgoing payment: negative, named like any late refund, #1260) and for a Rücklagenanteil and a
  Sonderzahlung of a year with a levy block (m4.10.0 and later), whose cash and parts are the late ones of #1119.
- **A history finalized before this amendment.** 2025 finalized by an old engine without the owner (m4.10.0, Anna only), and 2026
  finalized by m4.19.0 under the rule of `main` before this amendment, which held no entry of his payment (a staging instance, for
  example): no standing statement holds the 600,00 €. After this amendment the draft of the correction of 2025 (it keeps what its
  root counted where a later statement relied on it, `Placement.relied`: `received`, 600,00 €) and the draft of 2027 (`carried`,
  naming 2025) *both* show it. Whichever is finalized first keeps
  it, and the other then shows 0,00 € (its entry is gone), so the standing statements hold the 600,00 € once and `exactly_once` finds
  nothing in either order; until one of them is finalized a reader sees the amount in both drafts. The unit test
  `test_a_payment_no_standing_statement_holds_is_shown_by_two_drafts_and_kept_by_the_one_finalized_first` builds this history in both
  orders; it fails when both keep the amount.
- **The same question at the other site.** A later period's older assigned-month statement that counts a payment dated in an earlier
  period with no finalized root (a December prepayment of 20.12.2025 assigned to January 2026, counted by 2026 before 2025 was
  finalized) holds it ("closed there") only where it credited its owner; where its roster does not name him the payment lands in its
  own period, 2025 (row 4v-early). Both sites ask `Placement.uncredited`.
- **Not changed.** An owner the roster names, also with 0,00, and a statement that froze no roster (`paid` unknown) credit what they
  count, so they close it as before; a statement of m4.12.0 or later names every payer; a year before m4.10.0 has no levy block, credits
  no Sonderzahlung of anyone and closes them all, also those of an owner off its roster (rows C5 and 4v-nolevy). A refusal where carrying cannot be done exactly stays what it was (R1
  parts and ledger, #1119, #1120), naming the older year.
- **The Storno of such a payment** is no take-back (no statement credited it): it lands where the payment does and the pair nets
  there, 0,00 € for the owner. That is the one visible change of a documented case: rows 4u, 4u-new and 4u-part of the guard table
  moved the netting from the correction of 2025 to the first later period without a finalized statement; the bank's money
  (600,00 € in, 600,00 € out) and the owner's figure (0,00 €) are the same.
- **A finalized statement is never rewritten.** `closes` reads only the frozen facts of older statements (their roster, their record),
  so no payload, digest, page, API answer or PDF of a finalized statement changes.

## Amendment 2026-12-11: the bank lines a cost position charged (#1343; #1039, #903)

The cost side had the gap this ADR closed for owner payments. A payment-year cost position (#903) froze only sums (`paid_in_period`,
`caught_up`, `declared_in_period`), not which bank lines they were, and `FrozenCharges.evidence` matched those sums to the lines
assigned at the moment of the read: the room a later statement leaves (#1039) was today's lines before its period less what it
caught up. A line assigned after that statement was finalized enlarged the room and let a correction charge the line the statement
held a second time (Gartenpflege 200,00 €, A = 60,00 € of 01.05.2023 caught up by 2025, B = 140,00 € of 14.06.2024 assigned after
2025: the corrections charged A in 2023 again and only 80,00 € of B in 2024), and what an earlier statement charged was taken off
the oldest lines, not off the lines it charged. The sum stayed within the gross amount, so the cost cap did not see it.

- **Decision: a cost position freezes its bank lines.** `inputs.cost_positions[].evidence_lines` lists, for a position of the
  payment-year basis whose run read no position without a list, every bank line charged in `paid_in_period` and `caught_up`
  with the part charged (`bank_transaction_id`, `amount`), oldest first; `[]` when it charged no line (a declared payment only).
  Ids are bare UUID strings, so the organization import remaps them like every other id of a payload.
- **Where every standing position of the chain lists its lines, a run takes of each line only what no list holds**, before or
  after it; a line assigned after a statement was finalized is in no list of it. In the case above, in either order of the
  corrections: 2023 0,00 €, 2024 140,00 € (B, paid in its year), 2025 60,00 € (A), and a corrected 2025 catches A up again, never
  a part of B.
- **A chain with a position frozen without the list is read by its sums, and its runs freeze no list.** Statements of `m4.15.0` to
  `m4.17.0` (v0.5.1 and earlier) and `m4.19.0` statements finalized before this amendment recorded only sums. Where one of them
  stands with a payment-year position of a cost chain, the chain is read by the sums of all its standing positions
  (`earlier_evidence`, `later`), exactly as before, and a run freezes no `evidence_lines`: the lines a sums reading takes are a
  guess, and a guess frozen as a list and later read as fact charged a line twice (review of PR #1354). The other designs fail:
  freezing only the lines that are certain plus a remainder by sums leaves every line of the old years, where the defect lives,
  to the sums, gains only lines dated after every such statement and needs a second reading rule inside one position; a list marked as dependent on named statements
  is still a guess in the payload and needs a field whose readers fall back to the sums anyway. Lists start for a chain with the
  first run that reads no position without one: every cost first charged from this amendment on, and an older cost whose only
  standing position is the one being corrected. On a chain read by its sums the gap described above remains, as before; whether
  the statements already finalized need more than that is an open question on #1343. Finalized statements are never rewritten.
- **No migration, no new refusal, the engine stays `m4.19.0`.** No finalized statement changes (payload, digest, page, API answer,
  PDF), and no statement of a released engine is read differently; the key is added within `m4.19.0`, which no release tag carries
  (the release rule of #916). The guard `test_every_order_of_events_and_of_the_update_charges_each_line_once_and_never_more_than_main`
  (`backend/tests/test_weg_cost_payment.py`) walks every order of assigning three lines, finalizing and correcting three years, with
  this rule taking over before, between or after any of those events (statements before it frozen by the reading of `main`, without
  a list), beside the same events under `main` alone. It checks that no line is listed beyond its amount, that the statements in
  force never charge more than the lines assigned where `main`'s do not, that a run which read a position without a list freezes
  none, and that a run which read only lists charges what the rule by line ids says; it fails when a room is read from the lines
  assigned today and when a list is frozen from a reading by sums.

## Block-keyed record (engine m4.20.0, #1128)

Parts E2 and E3a prepare this format. It remains dormant at `m4.19.0` until E3c2. The numeric version gate leaves earlier
records, snapshots and their hashes unchanged. The coverage roster still reads payers.

- A block identifies a unit and the first day of one continuous stretch of the same owners.
  The record settles the scope's unit credits at period end. A part follows its explicit
  settlement group day, then its claim's due date, then the earliest matching claim owed by
  the payer for a booked month without a due date. Otherwise it follows the payer on the
  value date, the last day held before it or the first day held afterwards. A repayment
  follows the refund's group. Reversed pairs use the original allocation and its negative.
- The first finalized block record holding either half of a pair fixes the credits and
  Hausgeld reserve parts, including across corrections. Each entry freezes `unit_id`,
  `since`, the payer and the existing cash and payment figures. A movement freezes its
  whole `credit` in each block, even where its remaining cash is zero, and its Hausgeld
  `reserve` where assigned. A rounding entry has neither amount field. Within the statement's
  Abrechnungskreis, choose the payer's lowest unit ID on the first day of the period,
  falling back to the last holding day before it, then the first after it. The WEG
  service enters the bound scope of the draft, or of the plan where advances are derived from a plan, through
  `FinancialScopeService.enter`.
  `PaymentService.record_blocks` reads the organization’s property units through
  `unit_in_financial_context` in that transaction. Filter the ownership history to
  those units before choosing a day. Whole-property and unscoped statements retain
  the property’s units. A missing holding or block means HTTP 422
  (`weg_payment_unit_unknown`).
- Placement still decides which statement counts a movement. Subtract other standing
  block holdings exactly and distribute older owner holdings by absolute credit, with
  largest remainders in unit and start-date order. A reversal mirrors held amounts.
  Pins and paid-only take-backs read older paid, levy and out separately. Deferral and
  mismatched remainders retain the existing movement rules.
- Each unit's due-day blocks receive its instalments and planned reserve. Compute exact
  reserve parts on whole unit credits, using the instalment rule or the annual unit ratio.
  Prorate across the unit's blocks before rounding the movement once. Distribute that
  total, an assignment or the earliest frozen ledger total by exact parts, falling back
  to absolute credits when all weights vanish. A movement without a plan share or
  assignment remains unassigned.
- Pool Hausgeld and reserve shares within each block. Freeze the Soll, planned reserve,
  actual Hausgeld reserve share and full-credit decision in `inputs.payment_record_blocks`
  for blocks with entries. Omit the key when empty. Split rows carry the block without
  an owner. Pinned rows keep the payer and add the block. Cash, counter and kept rows
  retain their previous keys. The invariants check the frozen decisions, cash, reversal
  and ledger sums and reproduce the split at the statement's original granularity.
- A missing owner on an instalment date refuses computation with `weg_unit_owners_unknown`.
  A payment without a block or with a credit outside the scope refuses computation with
  `weg_payment_unit_unknown`. A property with more than `MAX_RECORD_PAYMENTS` (50,000) booked
  owner payments refuses computation with `weg_payment_record_too_large`. All three return
  HTTP 422. Import remaps the unit UUIDs and
  preserves the dates when recomputing the snapshot digest.

### Statement results by unit and ownership group (#1128 E3a, dormant)

With block inputs the engine freezes `result.blocks` in unit number, unit ID and start
date order. Each block contains the sorted owner IDs. Its lines address the unit and
start date together, so retention can identify the group even after an ownership
correction. For a start absent from current history, use the earliest finalized block
statement in the same reserve that names it. Refuse an unknown group with
`weg_unit_owners_unknown`. Object-wide lines have no addressee.

The record and statement assign each Hausgeld instalment to the group on its due
date through `block_soll`. Each levy allocation follows its due date. Only the group
at period end receives the unit's cost lines, planned reserve and Abrechnungsspitze.
The unit result freezes that group's start and no recipients. The key-date group with the full Abrechnungsspitze is the block of that start, because no amount is divided among co-owners (owner decision of 2026-12-01 on #1051).
Co-owner shares still undergo validation. They divide no statement amount.

For reserve paid, count only in-period `CONTRIBUTION` rows. A split row belongs to the block it names. A cash row of 0,00 adds nothing. Any other cash row is the whole reserve cash of its movement, because the ledger lists a movement's reserve cash once or not at all. Each block of the movement's decided credits then receives the movement's decided reserve there: the reserve per block of a Hausgeld payment, the credit per block of a Rücklagenanteil, negated for a Storno. This holds with or without a record entry. The ledger also lists cash that a finalized member of the statement's own chain listed, and cash of a movement the record counts without an entry. Such cash lands where the movement's credits are decided, in a group that includes the payer. A movement whose credits no unit of the statement can take refuses with `weg_payment_unit_unknown`. A cash row that differs from its movement's decided reserve is an internal error. The block figures equal the ledger rows to the cent by construction. Earlier statements retain their per-owner snapshots and hashes.

## Amendment 2026-12-29: an asset report against whole plan years (engine m4.19.1, #466)

A Vermögensbericht whose period is not the period of a plan found no Soll and counted a split payment twice. Owner decision of
2026-12-29 on #466: correct it only where the history of the reserve is plain, and keep today's figures everywhere else.

- **Overlay, not a new computation.** The ledger of rules 1 to 4 is computed first. The rule only adds `SPLIT_RESERVE` rows
  marked `plan_year`, from a payment record of the whole plan year up to the report's end.
- **Histories read the periods.** A frozen ledger with such rows keeps `period_only` (opening and closing without them, the
  amount held out per owner). `frozen_ledger`, the one reader every history goes through, drops the rows and reads those
  balances. No statement, correction or later report computes from the rule of an earlier one.
- **Plain history.** The conditions are in [M4 §2.4](../m4-weg-abrechnung.md#24-origin-of-expected-advances-booked-hausgeld-and-the-payment-amount).
  A condition that cannot be judged (a missing time, a plan whose dues cannot be followed) means not plain. The typed opening
  counts as real money, since it cannot be changed once the first ledger is final; every other hand entry means not plain.
- **Binding on block ledgers.** The rule reads the split per owner. The release that activates `m4.20.0` has to carry it to the
  split per block first.
- **Alternatives.** Measuring against the dues up to the report's last day was rejected: a report of January to June counts
  the split payment twice again. Correcting every history was tried and refuted in review, because the split of one plan year
  is spread over several ledgers.
