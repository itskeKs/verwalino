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
