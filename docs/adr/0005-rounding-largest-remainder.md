# ADR-0005: Rounding of the distribution — commercial rounding to the cent + largest remainder against cent drift

Status: **Proposed** (confirmation by the human pending — no code/commit yet)
Date: 2026-06-01 · Context: M3 · Reference: [../m3-abrechnungs-engine.md](../m3-abrechnungs-engine.md) §4 · [../architecture.md](../architecture.md) §5.1 (I4) · SDD §6.9, §10, §18

> This ADR decides the point explicitly left open in SDD §18, "Which rounding rules apply per settlement", for the **distribution engine** (M3/M4). It is a **[DECISION]** for the human. The ADR fixes the *technical* rounding mechanics that guarantee the core invariant "sum of the shares = total costs, no cent is lost". The *domain* question whether a different rule is prescribed for a particular type of settlement remains to be signed off on the domain side.

## Context

Money is held exactly as `NUMERIC(14,2)` / `Decimal` (I4, architecture.md §5.1). A cost item (total amount) is distributed across several recipients via a distribution key (MEA, area, …) and, where applicable, a time share (ADR-0004). The exact, unrounded individual shares are in general **not** round cent amounts (e.g. 1000,00 € ÷ 3 = 333,3333… €). Rounding each share to the cent produces a **rounding remainder** (3 × 333,33 € = 999,99 € ≠ 1000,00 €). This "cent drift" is a classic, audit-relevant settlement error: The sum of the stated tenant/owner shares must **exactly** equal the stated total costs of the cost category — otherwise the settlement is formally open to challenge and arithmetically wrong.

Two sub-questions:
1. **Rounding mode** per individual value (commercial / banker's / truncate).
2. **Remainder handling**, so that Σ shares == total amount holds **exactly**.

## Options

**Part 1 — rounding mode:**

| Option | Mechanism | Assessment |
| --- | --- | --- |
| **Commercial (HALF_UP)** | 0,5 rounds up. | The expected, common commercial rounding in Germany; the obvious choice for settlements. **Recommended.** |
| Banker's (HALF_EVEN) | 0,5 rounds to the even digit. | Statistically bias-free, but unexpected for laypeople/auditors in monetary settlements; no advantage worth the explanation effort. |
| Truncate (DOWN) | always round down. | Systematic bias, unusual in the domain. Rejected. |

**Part 2 — remainder handling (critical):**

| Option | Mechanism | Strength | Weakness |
| --- | --- | --- | --- |
| **A — Largest remainder (Hare/Hamilton)** | **Round down** each share (floor to the cent); the difference `total − Σ round-downs` is an integer number `k` of cents; distribute `k` extra cents to the `k` shares with the **largest fractional remainder** (deterministic tie-break). | Σ == total **exactly**, guaranteed. Distributes the remainder *fairly* (to those that were closest to rounding up). Mathematically clean, easily testable, common in distribution arithmetic. | Somewhat more logic than "one gets everything". |
| **B — Difference to the largest/last share** | Round everything commercially; add the remaining difference entirely to the largest (or last) share. | Very simple. | The remainder can be > 1 cent and concentrates arbitrarily on **one** recipient; with many units unfair and in need of explanation; the choice "largest vs. last" is arbitrary. |
| **C — No balancing** | Round each share independently, commercially. | Trivial. | **Σ ≠ total** possible (cent drift). **Unacceptable** — violates the core invariant. Rejected. |

## Decision

**Commercial mode for the display rounding + largest remainder (option A) for the remainder handling — as the binding, project-wide rounding mechanics of the distribution engine.** *(Recommendation, [DECISION])*

Precise algorithm (for **every** split of a total amount `G` (cent-exact) across `n` recipients with exact weights `wᵢ`):

```
1. Exact share:           eᵢ = G * wᵢ / Σw            (Decimal, unrounded, high precision)
2. Round down to cent:    fᵢ = floor(eᵢ, 2)            (always round down)
3. Remainder in cents:    k  = round((G − Σfᵢ) * 100)  (integer, 0 ≤ k < n)
4. Rank by fraction:      rᵢ = eᵢ − fᵢ  (the "lost" sub-cent remainder per addressee)
5. Award +0,01 € to the k addressees with the largest rᵢ.
   Tie-break on equal rᵢ: deterministic by (largest eᵢ, then stable
   sorting by unit/addressee ID) — reproducible, not random.
6. Result cᵢ = fᵢ (+0,01 if awarded).   IT HOLDS: Σcᵢ == G  (exact).
```

This mechanic is implemented **once** as a pure function (`distribute_amount(total, weights) -> list[Decimal]`, m3 doc §4/§10) and is used by **every** distribution key and by the time-share split. The separate rule for year-only advance payments is documented in the amendment below.

**Order for combined distribution (time × key):** First multiply the **exact** (unrounded) weights across all stages, **then round+balance once** over the complete source cover. A statement that cuts an already balanced cell selects cumulative day shares using the separate rule in the amendment below; it never rebalances the source.

**Rationale:** Largest remainder is the only one of the three remainder options that *guarantees* the core invariant `Σ == G` **and** distributes the remainder *fairly and deterministically*. "Determinism" is not cosmetic here: A finalized settlement is frozen as a snapshot and hashed (ADR-0003 §3); computing the same inputs twice must yield bit-identically the same snapshot, otherwise the hash integrity is worthless. Commercial display rounding matches the German expectation. Option C is ruled out because it produces exactly the error that settlement reliability forbids.

## Consequences

**Positive:**
- **Correctness by construction:** `Σ shares == total costs` is not "hopefully" but a property of the function — provable as a property-based test over random amounts/weights (m3 doc §9, "no cent is lost").
- **Determinism → stable snapshot hash** (ADR-0003 linkage).
- One largest-remainder pass per source, followed only by stable selection of balanced cell cents for shorter statements.
- Fair: The remainder goes to those that were arithmetically closest to rounding up.

**Negative / to note:**
- With very small amounts and many recipients, a recipient may receive 1 cent more/less than their "naively commercially rounded" value — this is **correct** and intended (it is the price for the sum being exact), but must be explained in the procedural documentation (Verfahrensdokumentation).
- The algorithm must handle **negative amounts** (credits) and `Σw = 0` (no valid weight → defined error, not a silent 0 distribution) cleanly (m3 doc §4.4).
- **Order discipline** (exact combined weights, one balancing pass, then cumulative cell selection) is an implementation rule that code review and targeted tests must safeguard.

**Non-negotiable (consequence of this ADR):**
1. A `float` is **never** used for money or weights (I4); the distribution calculates in `Decimal`.
2. There is **one** central distribution/rounding function; every cost distribution runs through it.
3. `Σ rounded shares == total amount` holds exactly after every distribution — evidenced by a test.
4. The remainder allocation is **deterministic** (reproducible tie-break), so that snapshots are stable/hashable.

> **[OPEN/§18]:** Whether a particular type of settlement or a lease prescribes a **deviating** rounding rule (e.g. commercial per item without remainder balancing, with a difference knowingly accepted) must be examined from the domain side. The default of this ADR is the arithmetically exact variant (largest remainder); deviations would be a deliberate domain determination. **No self-certification.**

## Amendment — 2026-10-31: cost-cell selection and advance months (#122, #136)

Costs first balance the complete source cover using largest remainder. A shorter
statement then selects an already rounded cell of amount `C` and `D` days using
`floor_cent(C × through / D) − floor_cent(C × before / D)`. This is a second
rounding step, not another distribution. Adjacent selections telescope: every
internal cumulative term cancels, leaving `C − 0`. Summing the complete cells
therefore still recovers the source total exactly, including negative credits
and owner vacancy shares, independently of statement order. Individual property
period totals across several cells can differ by cents from a single day share
of the source total; the complete source still reconciles.

Month-assigned operating and heating advances use the same cumulative rule, with the denominator
restricted to the lease's occupied days in the assigned month. One statement
covering all those days credits the full booked payment, even if the lease begins
or ends mid-month. Day proration applies only between statements of the same
lease that split those days (#136). It does not prorate an already prorated
payment again: ten 100-euro payments for a lease starting 15 March credit
1,000 euros; two statements of a full-year lease split at 14/15 March credit
245.16 and 954.84 euros from twelve 100-euro payments.

Year-only advances divide equally over calendar months the lease actually covers
in that assigned year, including its partial first/last month. Round each monthly
share's magnitude down to cents and give the signed remainder to the last covered
month. Split a month between statements using its occupied lease days as above. A July-start lease's
only July–December statement therefore credits its full 600-euro annual payment.
Without a lease span (Hausgeld), all twelve calendar months apply, and December
retains the remainder: 1,000 euros becomes eleven shares of 83.33 and one of 83.37.
The shared helpers live in `backend/app/engine/rounding.py`; lifecycle, payment
type and addressee filters remain in `derive_advance_total_for_period`.

The independence from other statements holds while lease dates and booked payments stay fixed. If a
lease end is entered later, each assigned year/month bucket substitutes the
credits in already finalized snapshots for those windows' currently calculated
shares. The current statement receives its occupied-month/day share plus that
difference. Ordinary buckets retain the zero floor. A bucket with an active
standalone tenant refund or a negative frozen credit uses the signed difference,
even when its booked net is zero. A bucket omitted from a known breakdown is
treated as zero for this refund reconciliation. Several open drafts may each include the same
outstanding difference; finalizing one makes the others stale until re-derived.
The last open statement receives the remainder, subject to the bucket's floor.
A late refund assigned to a finalized month enters another statement in the same
assigned year through this difference. A statement in a later calendar window
that was finalized first also counts, so corrections and reordered finalization
cannot apply the same difference again. Already credited amounts come
from frozen snapshot buckets, never a recalculation of the finalized result.
Thus a 1,200-euro year-only advance with 300 euros finalized through March still
credits 900 euros after an end on 30 September is entered. With January–14 March
already crediting 245.16 euros of three 100-euro payments, an end on 20 March leaves
54.84 euros, exactly 300 euros together. Identical finalized periods count once;
superseded statements do not count again. A changed lease end is refused with a
structured German HTTP 409 only when it falls before an active finalized
DERIVED statement's last day and changes one of its credit buckets, including an
end on or before that statement's start. MANUAL statements do
not block date edits, and an end on the statement's last day is allowed.
Legacy derived snapshots without per-year/month credits remain usable when their
covered buckets are unaffected. A changed credit bucket after a date edit or a
refund-related bucket in the legacy span requires correction or a confirmed
manual total (`advance_credit_history_missing`, HTTP 409 on derivation). The
original snapshot remains immutable.

Active booked advances assigned entirely outside the lease remain credited at
zero (including an assigned year before the lease begins). Their total appears
as a non-financial notice line in draft and frozen statement lines, the API and
the PDF: “Nicht angerechnet: Zahlungen außerhalb des Mietverhältnisses: X €”.
Before-start months (and wholly before-start assigned years) appear on the statement
containing the lease start; after-end months (and wholly after-end assigned years)
appear on the statement containing the lease end. Each side appears once, including
when the statements are clipped to the lease or split within a month. A statement
containing both boundaries combines both totals. Other statements do not repeat
the notice. It does not alter statement costs, credited advances or the balance.

## Amendment — 2026-12-10: the spare cents of a tenant statement are ranked as released up to m3.7.0 (#1275)

Step 5 ranks the addressees by the remainder `rᵢ`, then by the larger exact share `eᵢ`. #1265 (engine `m3.8.0`, never
released) made the cells of a tenant statement hand `distribute_amount` exact fractions. That settled the floors, no
refusal for remainder cents any more, and it also moved the spare cents of every exact tie of the remainders: the
ranking by the Decimal shares that the engine had handed over since v0.3.0 was replaced by the order above. A cost that
spans two statement periods is balanced once over its whole service period, and each statement then selects the day
shares of its cells (amendment of 2026-10-31). A statement finalized under `m3.7.0` keeps its figures, so the next
period computed under `m3.8.0` came from another split of the same cost and could total it plus or minus 0,01 euro: for
3,65 euros over 01.07.2025 to 30.06.2026 by living area, two flats of equal size, tenant A, then tenant B until
28.03.2026, the flat empty to 16.04.2026 and tenant C, the sub-cent remainders of A, B, the vacancy and C all are exactly
0,005 and two cents are spare. `m3.7.0` gave them to A and C (statement 2025: A 0,92, B 0,91; 2026: A 0,91, B 0,44, C 0,38,
vacancy 0,09), `m3.8.0` to A and B (C 0,37 in 2026, the total 3,64).

Exception, for the split of a cost among the cells of a tenant statement only (`distribute_position`): the floors `fᵢ` and
the number `k` of spare cents come from the exact weights, as since #1265, and who takes a spare cent is ranked by the
shares of the weights that `m3.7.0` handed over (`rank_weights` of `distribute_amount`: the Decimal cell weights, for
`PERSONENZAHL` the person-days): the larger remainder of such a share over the exact floor, then the larger share, then
the cell order. An exact tie of this split therefore resolves as released up to `m3.7.0`, and all statements of one cost
come from one split whatever engine version computed them: no statement needs the figures of another to add up. The
sum stays exact, the floors and `k` being exact, and no cell receives a cent that its exact floor already holds. The
economic plan, the special levy, the WEG settlement and every other caller of `distribute_amount` keep the order of the
decision above.

The price: an exact tie of this split is ranked by the rounding of a quotient, not by the rule in step 5. It is kept
because those figures are released and finalized (GoBD): ranking them anew would need a Korrekturabrechnung for every
statement it touches. A later change of the rule that moves a released figure beyond an exact tie is an owner decision,
and the affected statements get a Korrekturabrechnung; the pinned cells of
`backend/tests/engine/test_released_tie_ranking.py` and the digest of the 963 runs in
`backend/tests/engine/test_settlement_windows.py` fail on any change that moves one.

## Amendment — 2026-12-30: a manual amount is split per flat (#1376)

For a 100,00 € cost in 2024, flat A has 60,01 € and two tenants of 183 days each. Flat B has 0,01 € and
three tenants of 122 days each. Ranking all five cells together gave both spare cents to A, charging its
tenants 30,01 € each and leaving B at zero. Entering A alone gave its second tenant 30,00 €.

From `m3.11.0`, add the manual rows of each flat and balance that amount over its own tenancies and vacancies
in the service period. Within the flat, floors and the number of spare cents still use exact weights, and
ranking still uses the Decimal weights, in both cases the amount times the day fraction. A now pays 30,01 €
and 30,00 € either way. B's first tenant pays 0,01 €. Every key with a shared pool keeps one pass over it.
External amounts still go to their provider slices and WEG keeps one cell per flat.

The owner decision of 2026-12-30 authorizes the change to released multi-flat figures required by the
2026-12-10 amendment. Finalized statements remain frozen. An affected statement gets a Korrekturabrechnung
where needed. Of the 963 snapshot records, 36 change. The full digest moves from
`cd5e399ff80869d9b04d527eaa253f51e3a7192833bdce7cec1893fb78aeb7df` to
`9677c7c4bfdb780809998fc77eafa36e443d11470aff21ac7271c9efa30fff93`.
A second pin excludes manual positions and stays
`d5e6e26d73287aa9e80105b5230025e1f9d254e9dda927b3fab4600ae0305bea` on both versions.

## Amendment — 2026-10-31: reserve cash within combined Hausgeld

A deliberate exception applies to the reserve component of each booked Hausgeld
payment: multiply the signed cash amount by the unit's frozen annual reserve
share divided by its total annual Hausgeld, then round that single component
commercially to cents (`ROUND_HALF_UP`). This is not a distribution of a fixed
reserve total across receipts: cash arrives independently and a reversal must
cancel its original component exactly. Do not redistribute fractions across
payments with `distribute_amount`. Planning still uses largest remainder for
owner/unit shares and monthly rates. See [M4](../m4-weg-abrechnung.md#maintenance-reserve-ledger-36).

For `n` payments, the property sum can differ from the sum of their exact ratio
components by up to `n × 0.005 €` (strictly less when no component is exactly a
half-cent; HALF_UP can attain the bound at ties). At a reserve/Hausgeld ratio
of `6000/13000`, twelve payments of 433.33 € produce 2,400.00 € of rounded reserve
components, versus 2,399.98 € when their exact components are summed and rounded
once. One hundred payments of 0.01 € produce 0.00 €, versus 0.46 € when summed
before rounding. These differences are retained, not silently redistributed.

## Amendment — 2026-12-07: a payment of one instalment carries the plan's reserve instalment (#1156)

The exception above keeps its mechanics: one commercial rounding per movement, no fraction carried from
one receipt to the next, a reversal that cancels its original exactly, and no use of `distribute_amount` across
receipts. It had one consequence that a plan paid in full could not accept: twelve payments of the twelve
Hausgeld instalments of 1,000.00 euros, of a plan with a reserve of 1,000.00 euros, rounded each month's
`1,000.00 × 1,000.00 / 12,000.00 = 83.3333…` alone to 83.33 euros and put 999.96 euros into the reserve, 0.04 euros
less than the plan's Soll of its owner.

The plan has already cut its yearly reserve into instalments with `distribute_amount`, the cents of the remainder to the
first months: 83.34 euros for January to April and 83.33 euros for May to December, per owner and unit cell. A payment
that is exactly the Hausgeld instalment of the month it pays therefore carries exactly that month's reserve instalment,
no further rounding: the payer's own plan lines of the units owned on its value date decide (co-owners pay their own
shares), or else all plan lines of those units (a buyer pays the instalment of the unit). The month is the one the
payment names, else the month of its value date. The twelve instalments carry the yearly reserve to the cent, per owner;
a Storno or a refund of exactly an instalment carries its reserve instalment with the opposite sign, so a reversal still
cancels its original exactly.

Every other payment, a part of an instalment, several, a lump sum, a refund of another amount, and a payment of a month that is
no instalment of the plan (before it, after its last one), keeps the ratio of the whole year of the amendment of 2026-10-31,
rounded once, with its retained rounding difference; the figures of that amendment describe it. A month-by-month ratio for
every amount was rejected: the instalments' cents are not exactly proportional, so it would have put 0.08 euros too much into
the reserve for a lump sum of the whole year.

Nothing booked is rewritten. The share of a payment is derived when the ledger of a draft is read; a finalized statement
keeps the ledger frozen with it, and so does the closing balance that the next period opened with.

