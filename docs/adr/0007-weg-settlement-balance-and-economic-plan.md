# ADR-0007: WEG settlement balance (Abrechnungsspitze, WEMoG) as actual − expected (Ist − Soll) · economic plan (Wirtschaftsplan) advances on a monthly basis

Status: **Accepted** on 2026-12-09 (the owner, a certified property manager, confirmed the recorded answers to the nine questions of [#785](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7547712130) as the specialist confirmation; what is decided but not built is named in "Confirmation of 2026-12-09" below)
Date: 2026-06-02 · Context: M4 · Reference: [../m4-weg-abrechnung.md](../m4-weg-abrechnung.md) §2, §5 · [0004-pro-rata-daily-allocation.md](0004-pro-rata-daily-allocation.md) (resolves the plan basis left open there) · [0005-rounding-largest-remainder.md](0005-rounding-largest-remainder.md) · [../sdd-property-management-mvp.md](../sdd-property-management-mvp.md) §6.9, §10, §17 · SDD §18 (indirectly)

> This ADR decides two correctness-critical M4 questions: (1) **how the settlement balance is defined under WEMoG (§ 28 II WEG)** (subject of the resolution), and (2) **which basis applies to the economic plan advances** — which ADR-0004 explicitly left open for M4. Both are decided; the domain points that were marked **[§18/domain]** are answered in "Confirmation of 2026-12-09" below.

## Confirmation of 2026-12-09 (#785)

The rules of this ADR were product decisions of the owner that waited for a specialist's confirmation, collected as nine questions on [#785](https://github.com/itskeKs/verwalino/issues/785). On 2026-12-09 the owner, a certified property manager (zertifizierter Verwalter), [confirmed the recorded answers](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7547712130) to questions 1 to 9 as that confirmation; for each question the latest recorded answer applies. ADR-0007, [ADR-0008](0008-asset-report-mvp-scope.md) and [ADR-0010](0010-segregation-of-funds-payments.md) are accepted. An answer that is decided but not built is the rule, with its open issue; code that still implements an older value is debt with that issue and does not describe the rule.

1. **Costs follow the payment.** The Jahresabrechnung assigns a cost to the year in which it was paid; only heating and hot water (`HEIZUNG_ZENTRAL`, `WARMWASSER_ZENTRAL`) follow their consumption period, by days. The day split of #403 is gone. Decision: [#787, 2026-11-22](https://github.com/itskeKs/verwalino/issues/787#issuecomment-7081224155) and [2026-11-23](https://github.com/itskeKs/verwalino/issues/787#issuecomment-7105591481), recorded on [#785](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7081224693). Built: amendment of 2026-11-30 (#903), engine `m4.15.0`.
2. **Owner change.** An installment is owed in full by whoever owns the unit on its due date; the Abrechnungsspitze concerns the owner at the time of the resolution (the owner of the last day of the year until a resolution is linked). The split by days is gone. Decision: [#788, 2026-11-22](https://github.com/itskeKs/verwalino/issues/788#issuecomment-7081224420) and [2026-11-23](https://github.com/itskeKs/verwalino/issues/788#issuecomment-7105590838), recorded on [#785](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7081224693). Built: amendments #898, #899, #900, #901.
3. **Co-owners of one unit are jointly liable.** One claim and one account per unit; every co-owner is addressed for the full amount (statement, Hausgeld, special levy, dunning); nobody pays a share, every payment credits the unit's one claim, and no amount is split by share anywhere; the refusals that the shares of a unit add up to 100 % (#404, #678) stay. Decision: [#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968) and, for the cut, [#1051](https://github.com/itskeKs/verwalino/issues/1051#issuecomment-7327770644). Built so far: the parts A to D of #1051 (#1124 an owner payment names its unit, #1125 the Hausgeld account per unit, #1126 Hausgeld booked in one step per unit, #1127 one owner notice per unit). Not built: #1128 (one account block per unit in the Jahresabrechnung), #1129 (the PDF prints one block per unit), #1130 (the Spitze of a unit goes to the owners of the resolution day together), #1131 (the headroom of a manual reserve contribution counts per unit), #1132 (a special levy is allocated once per unit), #1133 (the Wirtschaftsplan plans one Hausgeld per unit), #1134 (a unit notice reaches co-owners at different postal addresses). Until they land, the statement, the plan, the Hausgeld Soll and the levy still divide the amount of a unit among its co-owners by their shares, as the amendments below describe (#402, #405, #899, #901); that is the code, not the rule. Once the rule is built the per-owner sums of a unit no longer add up to its claim, and no check may assume they do.
4. **The plan uses the keys of the settlement.** The per-owner amounts of the Wirtschaftsplan use the same distribution keys as the Jahresabrechnung. Decision: [#789, 2026-12-01](https://github.com/itskeKs/verwalino/issues/789#issuecomment-7327502886). Not built: #789. Until then the plan engine distributes by MEA only and refuses another key (`backend/app/engine/wirtschaftsplan.py`), so the plan formula of decision (2) is the MEA case.
5. **The Spitze keeps the Soll of special levies and of the reserve.** A special levy is a resolved advance: with a Hausgeld Soll of 3.000,00 €, a levy of 2.500,00 €, both paid, and a cost share of 5.400,00 €, the Spitze is a credit of 100,00 €, not an additional charge of 2.400,00 € that the levy has already paid. Decision: [#785, 2026-12-01 (superseding)](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327854311), which replaces the answer given earlier that day (levy Soll kept apart); nothing was built for the replaced answer (#1052 is closed). Built as is: amendments #401 and #405.
6. **No resolved plan, no Jahresabrechnung.** Unchanged: without a resolved plan for the year the Jahresabrechnung is refused; the administrator records the plan, or the continuing plan of the year before as this year's plan. There is no substitute Soll such as the payments made. Decision: [#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968). Built: `economic_plan_id` is required for a `WEG_JAHRESABRECHNUNG` (`WegSettlementService.create_weg_draft`).
7. **The Vermögensbericht proposes receivables and liabilities from the bookings.** See [ADR-0008](0008-asset-report-mvp-scope.md). Decision: [#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968). Not built: #1053.
8. **Reminder fees of owners.** No flat reminder fee to owners by default; a WEG property can hold a fee per dunning level that its owners resolved, with the date of the resolution; the organization-wide fees no longer apply to owners. Decision: [#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968); the free override fee of an owner notice stays ([#1054](https://github.com/itskeKs/verwalino/issues/1054#issuecomment-7327771461)). Built: amendment of 2026-12-08 (#1054).
9. **Segregation of funds.** The separation of ADR-0010 is sufficient; a database per community is not built. See [ADR-0010](0010-segregation-of-funds-payments.md). Decision: [#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968).

A tenth item came from the triage of #651 and was decided with them ([#785, 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968), [#1055](https://github.com/itskeKs/verwalino/issues/1055#issuecomment-7327856552)): after an owner change the cost table follows the Abrechnungsspitze to the owner at the time of the resolution; the former owner keeps the unit block only, with a notice that the statement of this unit goes to the new owner and no amounts; finalized statements stay unchanged. Not built: #1055; until then amendment #901 moves only the Spitze and the cost table stays with the owners of the key date.

## Context

**(1) Settlement balance.** Before the 2020 WEG reform, the **entire** annual settlement was resolved. Since the **WEMoG (§ 28 para. 2 WEG, in force since 2020-12-01)**, **the only subject of the resolution is the adjustment of the advances — the "settlement balance" (Abrechnungsspitze)** (additional payment (Nachschuss) or adjustment/reduction). SDD §6.9 requires this verbatim: "The WEG annual settlement shows the difference between the **expected advances** resolved in the economic plan and the actual costs as the settlement balance. The subject of the resolution is the adjustment (additional payment/credit), not the entire settlement." The correctness-critical question is the **precise definition** of the balance and the distinction between two easily confused quantities:
- **Expected advance** (per the resolved economic plan) vs.
- **payment actually made** (what the owner really transferred).

**(2) Economic plan basis.** ADR-0004 (day-accurate actual cost distribution) explicitly states: *"For planned monthly Hausgeld (monthly owner contribution) advances (not actual cost distribution), a month-based basis (12 equal monthly installments) may be desired from a domain perspective. That is a different quantity than the actual cost distribution and will be decided separately in M4."* This ADR resolves that.

## Options

**(1) Definition of the settlement balance:**

| Option | Mechanics | Assessment |
| --- | --- | --- |
| **A — actual − expected advance** | Balance = the owner's pro rata actual costs − resolved expected advances per the economic plan. | Matches the WEMoG system (subject of the resolution = **adjustment of the expected amount**); prevailing view in the WEG literature. **Recommended.** |
| **B — actual − advances actually paid** | Balance = actual costs − payments actually made. | Mixes the **resolution-relevant** adjustment with the **payment status** (arrears/credits). A defaulting owner would have a different "balance" than a paying one with the same expected amount — that is wrong from a domain perspective for the subject of the resolution (arrears are an enforcement/dunning matter, not a settlement adjustment). Rejected as the definition of the balance. |

**(2) Economic plan basis:**

| Option | Mechanics | Assessment |
| --- | --- | --- |
| **M — month-based (12 equal installments)** | Annual advance / 12, to the cent (largest remainder over 12 installments). | Hausgeld is a prepayment that stays constant each month; the practical and domain-expected basis. **Recommended.** |
| **T — day-accurate** | Pro rata daily advances. | Unusual/impractical for a forward-looking plan; day-accurate is the **actual** basis (ADR-0004), not the plan basis. Rejected for the plan. |

## Decision

**(1) Settlement balance = pro rata actual costs − resolved expected advances (option A).** *(Decided and confirmed 2026-12-09, [DECISION E4-3a])*

```
settlement balance (per owner)
   = OWNER_COST_TOTAL           (proportional actual costs: apportionable + non-apportionable,
                                 WITHOUT reserve contribution — that is asset formation, m4 §3)
   − PLAN_ADVANCE               (expected advances of the owner per the resolved economic plan)
   > 0  → additional payment
   < 0  → adjustment credit/reduction
```

The formula is per owner until engine `m4.13.0`; from `m4.14.0` it is one amount per unit (amendment #899). `actual − expected` holds in both.

- The **maintenance reserve contribution** (Rücklagenzuführung) does **not** go into `OWNER_COST_TOTAL` (it is not consumed costs but savings — m4 §3); it is shown separately.
- The **payments actually made** (payment status) are shown **for information** and **separately** in M4 (manual, `advance_payments_source='MANUAL'`; M6 `DERIVED`), but do **not** flow into the resolution-relevant balance.
- The balance and its two components are stored **in structured form** in `settlement_line` (`OWNER_COST_TOTAL`, `PLAN_ADVANCE`, `ABRECHNUNGSSPITZE`) and in the hashed `snapshot_payload` — machine-checkable and immutable.

**(2) Economic plan advances on a monthly basis: 12 equal monthly installments (option M).** *(Decided and confirmed 2026-12-09, [DECISION E4-3b])*

```
annual_advance_owner    = (Σ planned costs + planned reserve contribution) * MEA share
monthly Hausgeld amount = distribute_amount(annual_advance, [1]*12) -> 12 cent installments
                          (largest remainder, ADR-0005 -> Σ installments == annual_advance exactly)
```

`* MEA share` is the MEA case. The rule is that the per-owner amounts of the plan use the same distribution keys as the Jahresabrechnung (question 4 of #785, Confirmation above); #789 builds it, and until then the plan engine distributes by MEA only.

*Amendment (#602):* the number of installments is the number of calendar months the plan period touches, at most twelve (`plan_instalment_count`), so a plan shorter than twelve months charges its whole amount; `[1]*12` above is the twelve-month case. The plan engine and the Hausgeld ledger read the count from that one function.

- **Plan = month-based; actual costs = by the year of payment.** This separation is the core statement: the retrospective actual costs of the annual settlement are assigned to the year in which they were paid, only heating and hot water by their consumption period in days (ADR-0004; question 1 of #785, amendment #903), and they are distributed over the units, not split by ownership days at a mid-year owner change (question 2, amendment #899); the forward-looking plan calculates in 12 equal monthly installments.
- The **12-installment rounding** runs through the same central `distribute_amount` function (ADR-0005), so that `Σ monthly installments == annual advance` holds exactly (no cent drift over the year).

**Rationale.** (1) The WEMoG system makes the **adjustment of the expected amount** the subject of the resolution; only `actual − expected` represents this correctly and cleanly decouples the settlement from payment behavior (which is tracked separately). (2) Hausgeld is in practice a constant monthly installment; the month-based plan is the expected, easily communicated basis, without touching how actual costs are assigned to the year (question 1, amendment #903). Both decisions adhere to the project-wide rounding discipline (ADR-0005).

## Consequences

**Positive:**
- The resolution-relevant settlement balance is **one unambiguous, recomputable quantity** (`actual − expected`), machine-checkable (property invariant I4-C: `Σ settlement balances == Σ actual − Σ expected`) and hand-calculable (golden test §9.1 scenario 2).
- **Clean separation** of adjustment (balance) ↔ payment status (dunning M6/M7) ↔ asset building (reserve).
- **Method separation:** actual costs follow the year of payment (heating and hot water their consumption days, ADR-0004), the plan is month-based — explicitly separated, not silently mixed (exactly the trap ADR-0004 wanted to avoid).
- Reuse of the central `distribute_amount` (ADR-0005) for the 12-installment split as well → no second rounding location.
- The owner account and dunning derive installment `k` from each frozen `OWNER_ADVANCE.planned_amount` with `distribute_amount(annual_amount, [Decimal(1)] * n)[k]`, where `n = plan_instalment_count(period_start, period_end)` is the number of calendar months the plan period touches, at most twelve (#602: a plan shorter than twelve months is charged in full, not by `months / 12`; the plan engine splits with the same `n`). Index zero is the plan's first calendar month, retained across later reporting windows. At most twelve installments exist: a thirteenth calendar month touched by a mid-month plan start gets no installment. Thus 1000.00 EUR over twelve months is charged as four installments of 83.34 EUR and eight of 83.33 EUR, totaling exactly 1000.00 EUR, and 3000.00 EUR over July to September as three of 1000.00 EUR. Finalized plans, their stored `monthly_amount` and finalized snapshots are preserved.
- Dated ownership transitions are applied in one walk from the plan's beginning to all installments of each line; month `k` charges installment `k`, bounded to twelve calendar months per unit. Continuing co-owners keep their own cents; departed shares pass only to unambiguous successors, and positive MEA weights for concurrent successors. Constant installments retain the existing successor behavior and ambiguous transfers remain refused. *Amendment (#662, replaced by #898):* in the month a plan starts and in the month it ends the walk covered only the days of that month inside the plan period. *Amendment (#898):* an installment is owed in full by the owner on its due date; a transfer month is no longer split by days (amendment of 2026-11-28 below).

**Negative / to note:**
- The balance presupposes a **stored economic plan** (source of the expected amount). **Decided (F4-1, question 6 of #785, unchanged):** without a resolved plan for the settlement year the Jahresabrechnung is refused; `economic_plan_id` is **required** for `WEG_JAHRESABRECHNUNG` and the expected amount comes from the plan. The administrator records the plan, or the continuing plan of the year before as this year's plan; there is no substitute expected amount such as the payments made.
- The month-based plan abstracts from a mid-year owner change in its amounts; who owes an installment is decided by its due date (question 2 of #785, amendment #898): whoever owns the unit on the due date owes it in full.

**Non-negotiable (consequences of this ADR):**
1. The resolution-relevant settlement balance is `pro rata actual costs − expected advance`, **never** `− actually paid`; the payment status is a separate quantity shown for information.
2. The reserve contribution does **not** count as actual costs of the balance (it is asset building).
3. Plan advances are month-based (12 equal installments); actual costs follow the year of payment, heating and hot water their consumption period in days (ADR-0004, question 1 of #785); the two bases are kept separate.
4. Every cent split (MEA distribution (co-ownership share, Miteigentumsanteil) **and** 12 monthly installments) runs through the central `distribute_amount` (ADR-0005); `Σ == total` exactly.

> **Scope of the confirmation:** The `actual − expected` definition of the balance and the month-based plan basis are the transparent and recomputable choice customary under the prevailing view on the WEMoG, and the owner, a certified property manager, confirmed the product rules (2026-12-09). This ADR fixes the *technical* definition and its recomputable implementation. A deviating declaration of division or resolution, or a special cost bearing under § 16 II WEG, is a case for the administrator's own legal check and is not decided here.

## Display clarification (#204)

New annual statements also show the owner's plan Soll, net booked Hausgeld,
`account_balance = plan_soll − paid` and `payment_amount = abrechnungsspitze + account_balance`.
The page and PDF explain their sources and ownership periods. Only the Spitze is the
resolution amount; plan arrears remain owed under the plan. The display creates no new
claim and changes neither ledger nor dunning. Versioned snapshots freeze the additional
figures without rewriting older finalized statements or their digests.


## Amendment 2026-11-08 (#401)

The owner's decision makes the linked economic plan's planned reserve contribution
an owner Soll position in the annual statement. Decision (1) and non-negotiable
point 2 continue to apply to the cost side: `OWNER_COST_TOTAL` excludes reserves.
The reserve remains asset building, not consumed costs.

The per-owner formula is now
`abrechnungsspitze = owner_cost_total + plan_reserve_soll − plan_advance`.
An owner's `plan_reserve_soll` is the sum of that owner's canonical `reserve_plan_cells`
for the settlement's linked economic plan (`ReserveLedgerRepository.plan_rows`, migration
0149: MEA per unit and owner at plan start, Hamilton cents, stable unit and owner ties).
The shares sum exactly to that plan's reserve total, with no second distribution. A
previously finalized asset report can freeze a cash ledger before this plan exists or
with an older plan; that retained ledger remains unchanged and does not supply reserve Soll. The statement stores and displays a
separate `RESERVE_SOLL` line when the share is nonzero.

For costs of 7,000.00 and planned reserve of 6,000.00, owners with 600/400 MEA
have costs of 4,200.00/2,800.00, reserve Soll of 3,600.00/2,400.00 and plan advances
of 7,800.00/5,200.00. Both Spitzen are zero when actual costs equal planned costs.
Booked payments remain separate. Under owner decision 1(b), 2026-11-09, let `H`
be net booked `HAUSGELD_VORSCHUSS`, `R` net booked `RUECKLAGENANTEIL`, and `Soll`
the owner's summed `OWNER_ADVANCE` over all units. WEG paid is
`H + min(max(R, 0), max(Soll − H, 0))`; without plan Soll, reserve adds nothing,
even when `H` is negative. Both nets use identical owner, property, period and signed
IN/OUT/Storno rules. Hausgeld overpayments retain their full credit; negative net
reserve adds nothing. Excess separate reserve stays in the uncapped reserve ledger
and cannot offset higher actual costs. Other Hausgeld and rental/BK derivations retain
their existing selection. Payments change only account balance and payment amount,
never the Spitze.

The frozen plan has per-owner/unit `OWNER_ADVANCE` and property-wide `PLANNED_COST`
lines but no per-owner planned cost share, so owner decision 2 uses fallback (a):
canonical `reserve_plan_cells`. Independent rounding of costs, reserve Soll and
Hausgeld Soll can leave an accepted ±0.01 Spitze per owner when costs match the
plan, while the aggregate remains exact. Finalized runs are never recalculated;
historical payloads, digests and PDF bytes remain unchanged.


## Amendment 2026-11-12 (#402)

The annual settlement's plan Soll follows dated ownership. The seller no longer
carries the whole annual advance: each roster owner's `plan_advance_total` is
derived from the same month rule the Hausgeld ledger and dunning already apply
(`PaymentService.owner_plan_charge_totals` over the settlement period), so a
owner on an installment's due date owes it in full (amendment of 2026-11-28, #898) and the settlement and the
owner account agree on who owes which month. The owners' Soll of a unit always
sums to the unit's OWNER_ADVANCE `planned_amount` to the cent — the dated
charges only divide it (central largest-remainder, remainder exactly once), so
a plan period shorter than twelve months keeps its full planned amount — and a
unit whose dated charges are all zero keeps its plan-line amounts. The plan
itself stays month-based (12 largest-remainder installments, option M) and its
OWNER_ADVANCE lines remain frozen at the plan-start owner; only the
settlement's Soll derivation changed (engine input, `ENGINE_VERSION` m4.5.0).
The reserve-coverage cap of decision 1(b) and the reserve ledger's
SPLIT_RESERVE correction (current and late-cash branches) read the same dated
Soll, so booked reserve counts only against the dated unpaid Soll everywhere.
An owner whose dated Soll is 0.00 is without Soll for the cap and the reserve
ledger alike. A finalized year's late cash is decided from the Soll frozen in
that year's snapshot (`inputs.plan_advances`) — for a run stored as m4.4.0 the
undated basis it was decided with — never from ownership edits after the fact.
An asset report freezes the Soll its reserve ledger was decided with in its own
snapshot in the same shape; a year frozen before that carries no key, and its
late cash uses the finalized plan's undated line totals, which cannot change.
A history the owner ledger refuses (`hausgeld_ownership_invalid`) refuses the
calculation, the derived paid advances and the reserve ledger with the same
German 422; the plan-line fallback of the division applies only where the
ledger accepts the history. The planned reserve Soll stays on the frozen reserve-ledger
cells at plan start (amendment #401). Liability between seller and buyer
remains out of scope.


## Amendment 2026-11-15 (#405)

The owner decided how a special levy (Sonderumlage) enters the annual statement. A levy is an
**additional Soll of the owner**, a resolved advance (§ 28 Abs. 1 WEG), not a second distribution of
the cost it financed. Decision (1) and non-negotiable point 2 continue to apply: the costs stay
distributed as before, `OWNER_COST_TOTAL` excludes reserves, and the Spitze is the amount of
the resolution. The rule is confirmed (question 5 of #785, Confirmation of 2026-12-09: the Spitze keeps the Soll
of special levies). Alternatives such as netting levy-financed costs like reserve-financed
ones, ADR-0013, were rejected because they need a link from a cost entry to a levy and a cap
per cost.

The per-owner formula is now
`abrechnungsspitze = owner_cost_total + plan_reserve_soll − plan_advance − levy_soll`.
An owner's `levy_soll` is the sum of that owner's counting levy allocations
(`SpecialLevyService.property_allocations`) of the settlement's property and accounting scope
whose **due date lies within the settlement period**, both days inclusive. The allocation
already decides who owes a levy (the owner on the due date, co-owners by their relative
shares) and in which cents; the settlement adds shares up and rounds nothing. The allocation follows
the ownership on the due date (#681): a sale, a start or end moved across the due date or a corrected
share supersedes the unit's allocation rows (a marker, no row is changed or deleted) and writes new rows
for the owners of the due date with the unit's amount to the cent, in the transaction of the ownership
change. The settlement still refuses (HTTP 422, `weg_levy_owner_mismatch`) a levy whose counting
allocated owners per unit differ from the owners the ownership rows name on its due date, which now
happens only for an allocation that predates this rule or a write that bypassed the service. A levy due
outside the period belongs to the settlement that contains its due date. The planned reserve
Soll of amendment #401 is unchanged.

The booked `SONDERZAHLUNG` payments appear as their own block, “Sonderumlage gezahlt”: the
owner's net booked `SONDERZAHLUNG` of the period counted exactly as the owner account's Ist
(assigned month, else value date; booked, not reversed, OUT reducing it; counted by value date from
engine `m4.12.0`, see the amendment of 2026-11-22). They change only the
payment amount: `levy_balance = levy_soll − levy_paid` and
`payment_amount = abrechnungsspitze + account_balance + levy_balance`, so an unpaid levy is owed
and not a credit of the Spitze, and an unused paid levy is a credit.

For plan costs of 7,000.00 (Soll 4,200.00 / 2,800.00 at 600/400 MEA), actual costs of 7,000.00
plus a roof repair of 5,000.00 and a levy of 5,000.00 (3,000.00 / 2,000.00, due within the
period), costs are 7,200.00 / 4,800.00 and both Spitzen are 0.00 (before: +3,000.00 / +2,000.00,
the owners paid the repair twice). A levy of 6,000.00 on the same repair gives −600.00 / −400.00.
No cost-to-levy link exists; an excess or shortfall appears as Guthaben or Nachschuss.

The engine input gains the levy shares and the levy payments, the payload freezes them
(`inputs.special_levies`, `inputs.levy_paid`, and per owner `levy_soll`, `levy_paid`,
`levy_balance`) only for a run that has levy figures, so statements without levies keep
their digest. Engine `m4.10.0` introduced them; finalized runs are never recalculated and keep
their figures, digest and PDF bytes. Liability between seller and buyer for a levy remains out
of scope.

## Amendment 2026-11-22 (#904)

The owner decided on #787 („Zahlungsjahr, Heizung nach Verbrauch") that the WEG Jahresabrechnung works
by the receipts and payments of the year. This amendment applies the principle to the owner's side
of the statement. The paid Hausgeld, the separately paid reserve shares (decision 1(b) of #401
continues to cap them at the unpaid Soll) and the paid levy payments are the owner's net booked
amounts, booked, not reversed, not a reversal and OUT reducing them, **whose value date lies within the
settlement period**, for every payment, whether it is assigned to a year and month or not. The assigned
month no longer decides which statement a payment belongs to, and nothing is prorated by days. A
payment of December 2026 received on 05.01.2027 is no payment of 2026: the 2026 statement shows
„Hausgeld gezahlt" 0,00 and the arrears of the whole Soll, and the 2027 statement credits it. Payments
stay with the payer; nothing moves between owners.

Because a payment stays with its payer and counts in the year it was received, an owner with a counted
payment in the period belongs to that period's statement even when the owner holds no unit in it. A seller
who pays an arrear after the year of the sale is credited in the year of the value date with Soll 0,00
there, and the statement of the year of the sale keeps the arrears as they stood at its end; a buyer who
pays before his first year of ownership is credited in the year of the value date with Soll 0,00, and the
first year of ownership shows that amount as not paid in it. This is the picture a continuing owner already
had for a payment around the year end. The owner roster of the statement (`owner_ids`) therefore adds the
owners with a booked, not reversed Hausgeld, reserve-share or levy payment whose value date lies in the period;
a Hausgeld or levy payment is credited in exactly one statement, and consecutive statements computed by
`m4.12.0` add up to what was received. The switch from a year finalized by assigned month (`m4.11.0` and
earlier) to the next year computed by value date is not part of this amendment; the amendment of 2026-11-30 (#907) decides it.

The owner account (the ledger by month), owner dunning, the Fristenmonitor and „Hausgeld buchen" are
not part of the statement and keep the assigned month; the reserve ledger already counted cash by value
date. Engine `m4.12.0` carries the rule, page and PDF name the basis „Wertstellung" only for a
statement of that version, and finalized statements keep payload, digest and PDF bytes (ADR-0003). The change needs no migration.

## Amendment 2026-11-28 (#898)

The owner decided on #788 („Fälligkeit entscheidet", 2026-11-22) that the day split of a transfer month goes:
**an installment is owed in full by whoever owns the unit on its due date.** This replaces the provisional
rule of #402 (a transfer month split by inclusive ownership days) and the plan-day sharing of #662 for the
plan installments; the due date decides in the owner account, owner dunning, the Fristenmonitor, „Hausgeld
buchen“ and the settlement's plan Soll alike, because all of them read `owner_expected_charges`.

The due date is the one the account shows, and it lies inside the plan's period (decisions of 2026-11-23 and
2026-11-28): the regular due date of the month (`owner_due_date`: the plan's due day, clamped to the month's
last day, shifted to the next working day, § 193 BGB), moved to the plan's first day when it lies before the
plan begins (a plan beginning after the due day of its first month: the buyer owes every installment of a
plan that began after the sale, the seller nothing), and on to the next working day when that day is a
Saturday, a Sunday or a public holiday of the property's state; moved to the plan's last day when it lies
after the plan ends (the last installment, not shifted). Each holder still carries one rate per installment
and the walk from the plan's beginning still applies every transfer to all installments, so continuing
co-owners keep their cents and a departed owner's share passes to the unambiguous successor; installment `k` is
read from the holders on its due date. A unit without an owner on any day of the plan months and an ambiguous
transfer stay refused. Per installment the sum over the owners is the installment, per unit the sum is the
planned amount. Payments stay with the payer; nothing moves between owners.

A draft owner notice of a scoped plan whose Hausgeld items no longer equal the owner's charge of that month is
refused at issue (409, `dunning_hausgeld_moved`) like the levy guard of #681; issued notices stay documents.
The owner's liability towards the seller or buyer under their contract is out of scope. Engine `m4.13.0` carries
the rule; payload shape, version-gated wording and finalized statements, plans and asset reports (payload,
digest, PDF bytes) are unchanged, and the change needs no migration. The Abrechnungsspitze per unit and the
costs of the statement are not part of this amendment.

## Amendment 2026-11-29 (#899)

The owner decided on #788 („Fälligkeit entscheidet", 2026-11-22) that the Abrechnungsspitze concerns the owner at
the time of the resolution on the statement, and that the split by days (Anna −49,32 €, Bernd +49,32 € on a plan of
12.000,00 € with costs of 12.000,00 €) goes; and on 2026-11-23, point 2 („Letzter Tag des Jahres"), that as long as no
resolution is linked to the statement the Abrechnungsspitze falls to the owners on the last day of the statement year
and is marked as provisional. **The Abrechnungsspitze is one amount per unit:** the unit's costs plus its planned
reserve Soll minus its Hausgeld Soll (the planned amount of the unit, all owners together) minus its levy Soll. The
costs are distributed over the units only; nothing of the cost is split by ownership days. The amount is given to the
owners of the unit on the key date, which is the last day of the settlement period, co-owners by their shares on that
day (cent-exact, largest remainder). Two changes in a year give it to the last owner; the owners before receive none of it.
It supersedes the per-owner formula of this ADR (`owner_cost_total + plan_reserve_soll − plan_advance − levy_soll`),
which stays the formula of statements finalized by engine `m4.13.0` and earlier.

Every owner of the period keeps a block of their own from their own charges: the Hausgeld Soll of their time (the due
date decides, #898), what they paid, arrears or credit, and their levy block. `Zahlbetrag = Spitzen received + own
arrears or credit from Hausgeld + own levy balance`, so a seller's late payments count in the seller's block only and
nothing moves between owners. An owner of several units receives one Spitze per unit, shown apart. Example (plan 12.000,00 €,
Anna until 30.06., Bernd from 01.07., each paid 6.000,00 €): costs 13.500,00 € give Bernd +1.500,00 € (before: +694,52 € and
+805,48 €), costs 10.800,00 € give him −1.200,00 € (before: −644,38 € and −555,62 €), costs of 12.000,00 € give 0,00 €. The
sum over the units equals the sum over the owners of the earlier formula on the same inputs.

The day of the resolution as key date and the link between statement and resolution are separate issues (#900, #901);
until they land the key date is the last day of the statement year, and page and PDF name it („Eigentümer am 31.12.2026")
and call the Spitze provisional. Engine `m4.14.0` carries the rule: the snapshot freezes the Soll per unit
(`inputs.plan_units`) and each unit's figures and recipients (`result.units`); the owner's `abrechnungsspitze` is the sum
of their shares; the per-owner planned reserve input of #449 is still frozen, but the Spitze no longer depends on who owned
the unit when the plan began. Finalized statements keep payload, digest and PDF bytes, including their split Spitzen,
and the page shows them as before; a correction run computes per unit and leaves the superseded run unchanged. The change
needs no migration. The liability of co-owners is decided (question 3 of #785: jointly liable, one claim per unit); the share split of a unit's Spitze that this amendment describes is the code until #1130 lands.

## Amendment 2026-11-29 (#900)

The statement links the accepted resolution of the owners' meeting that resolved its Abrechnungsspitze, and says
„beschlossen" only with that link, whatever its engine version. The owner decided on #788 (2026-11-23, point 3,
„Erst festschreiben") that the statement is finalized first and the resolution is linked afterwards; there is no
separate draft PDF for the invitation. A finalized statement is frozen (ADR 0003), so the link is a row of its own
(`settlement_run_resolution`, migration 0214): one per statement, written once, never changed or removed, for a
finalized Jahresabrechnung and an accepted resolution of a meeting of the same property only, and only for a
resolution that is entered in the Beschluss-Sammlung or belongs to a meeting that was held: the date of a planned
meeting can still change, and the day of the resolution is frozen with the link. The day of the resolution is the date
of its entry in the Beschluss-Sammlung, also for an Umlaufbeschluss, and the date of its meeting when it has none
(owner decision on #900, 2026-11-28).

With a link the Spitze rows read „beschlossen am <Tag>" instead of „vorläufig", and a statement of an engine before
`m4.14.0` reads „Abrechnungsspitze (beschlossen am <Tag>, § 28 Abs. 2 WEG)". Without a link no statement says
„beschlossen": from `m4.14.0` on it is provisional as before, and a statement of an earlier engine, which printed
„Abrechnungsspitze (beschlossen, § 28 Abs. 2 WEG)" and „Nur die Abrechnungsspitze ist beschlossen" unconditionally
because no link existed, now reads „Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)" and „Die Abrechnungsspitze ist
vorläufig, solange kein Beschluss verknüpft ist". The word was wrong before; this corrects what is rendered, not what
is stored. What the amendments above say about finalized statements keeping their PDF bytes holds for payload, digest and
lines only; the PDF of a statement of an earlier engine without a link changes by exactly those words (a
test pins the rest of the page to the bytes of the earlier layout). The link changes no amount, line, payload or digest and needs no
engine change. Moving the Spitze to the owners on the day of the resolution is #901 (below).

## Amendment 2026-11-29 (#901)

With the link the Abrechnungsspitze of each unit goes to the owners of the unit **on the day of the resolution**, not to
the owners of the last day of the statement year (owner decisions on #788, 2026-11-22 and 2026-11-23: the Spitze
concerns the owner at the time of the resolution; while no resolution is linked it falls to the owners of the key date
and is provisional; and on #901, 2026-11-28: the day is the date of the resolution's Beschluss-Sammlung entry, else of
its meeting). The statement stays frozen (ADR 0003): the owners of the day are frozen beside the link, in the same
transaction, in the new table `settlement_run_recipient` (migration 0218), per statement, unit and owner with the
owner's name on that day and the owner's cent-exact share of the unit's Spitze, computed with the rule of the key date
(a sole owner the whole of it, co-owners by their shares of that day as ratios, cents by largest remainder, ADR-0005,
shares adding up to neither 1 nor 100 refused). Example: Anna owns unit 1 until 30.06.2026, Bernd from 01.07.2026 and
sells to Clara from 01.03.2027; the meeting of 20.04.2027 resolves the statement 2026 with a Spitze of 1.500,00 EUR for
the unit: Clara receives it, Bernd and Anna do not and keep their own Hausgeld blocks. A unit without an owner on that
day refuses the link; a buyer who owned the unit on no day of the period becomes a recipient with the Spitze only. Only
a statement with a Spitze per unit (engine `m4.14.0` or later) freezes recipients; earlier statements and links written
before migration 0218 keep their layout and digest. Engine and payload do not change, so the engine version stays
`m4.14.0`: a draft shows the Spitze of its key date as before, because only a finalized statement can be linked. The
recipients are frozen, so an ownership correction after the link moves none of them, and closed with the link: the
database refuses a recipient that another transaction than the link's writes (the deferred check compares the writing
transaction of every recipient with that of the link), so a later transaction adds none; a correction run links its own
resolution. The recipient table is retained and its persons are bound like the addressees of a dated document (#207).
The liability of co-owners is decided (question 3 of #785: jointly liable, one claim per unit); the share split of the
Spitze among the owners of the day that this amendment describes is the code until #1130 lands. The transfer of the Spitze
to the owner's current account (#903) is not decided here.

## Amendment 2026-11-30 (#903)

The costs of the Abrechnungsspitze belong to the year in which they were paid, not to the year of their service period
(owner decisions on #787, 2026-11-22 and 2026-11-23, which replace the provisional day-share rule of #403, and on #903,
2026-11-28). Only heating and hot water (`HEIZUNG_ZENTRAL`, `WARMWASSER_ZENTRAL`) follow their consumption period, by days as
before; the metering service follows the year of payment. A payment is an assigned outgoing bank line on a community account
(`LAUFEND` or `RUECKLAGE`) of the statement's accounting scope, dated by its value date; a `RUECKLAGENENTNAHME` is a transfer
that tops up the current account and never a payment of a cost, so reserve financing (ADR 0013) is deducted from the amount
paid to the supplier and never counted a second time. A cost without a bank line is not guessed: the calculation is refused
until the manager assigns a line or declares one payment date and one community account for the remainder, or that it was not
paid in the year (the declaration is part of the attested coverage, like the paid advances). What finalized statements charged
caps what a later statement may charge for the same cost chain; a chain that any finalized statement charged by days (every
statement of an engine before `m4.15.0`, and the day-share position that `m4.15.0` froze for such a chain) keeps the day share
for its remaining days; a payment of a year that a finalized statement closed and did not charge is charged once by the next
statement, so that over all statements every cost is charged exactly once. A declared payment date before the statement year is
refused. Engine `m4.15.0`; finalized statements keep figures, hash and PDF
(ADR 0003), drafts follow the new rule at their next computation. Details and examples:
[../m4-weg-abrechnung.md](../m4-weg-abrechnung.md) §4.3.2.

## Amendment 2026-11-30 (#907)

Statements of the engines `m4.4.0` to `m4.11.0` credit an owner's payment in the year of its assigned month and stay as they
were finalized (ADR 0003). The owner decided on #907 (2026-11-28, option „transition rule“): in the first year computed by value
date after such a year, **the payments the finalized year already counted are left out and the payments it did not count are
caught up once, so both years together match the bank statement.** At that one year end the statement leaves out of a
payment received in its own period what the finalized year credited of it, and catches up of a payment received in the
finalized year what that year did not credit of it: the part for a month after that year, whichever month of whichever later
period, and the whole of a payment booked after its finalization, which it never saw, whatever month it is assigned to. What the finalized year credited is what the assigned-month rule of its engine credited of the
payments that existed at its `finalized_at`: a payment booked later is no part of it and a Storno booked later does not undo
it, and a month cut by a year end was rounded once for all its payments, so both years add up to the cent. Hausgeld,
separately paid reserve shares (before the reserve cover is formed) and special levy payments follow the same rule; the payer
of a payment belongs to the statement without a unit in it, with Soll 0,00, as long as a payment of the payer survives the
transition (a payer whose only payments the finalized year credited has nothing to settle and is not named). Hand figures: 2025
finalized by `m4.11.0`, Hausgeld 600,00 € for December 2025 received on 05.01.2026 is credited 600,00 € in 2025 and 0,00 € in
2026; 600,00 € for January 2026 received on 28.12.2025 is 0,00 € in 2025 and 600,00 € in 2026; a payment of 600,00 € for
December 2025 received on 05.01.2026, reversed after 2025 was finalized and booked again for January 2026, is 600,00 € in 2025
and 0,00 € in 2026; the same payment received on 15.12.2025, reversed after 2025 was finalized and booked again for January
or August 2026 with the same value date, is 600,00 € in 2025 and 0,00 € in 2026 (the credit of the reversed payment is taken
back, the new booking caught up), and −600,00 € in 2026 when it is not booked again; Hausgeld of 600,00 € for November 2025
received on 20.11.2025 and booked after 2025 was finalized is 0,00 € in 2025 and 600,00 € in 2026, and 0,00 € in 2027.

The evidence of what the finalized year counted is not in its payload per payment. It is what the immutable payments tell
(assigned year and month, amount, value date, `booked_at`, and the `booked_at` of a Storno; ADR 0003) and the period,
`finalized_at` and engine version of that year. Unknown is not zero, and nothing is guessed: a finalized year of an engine before
`m4.4.0`, whose paid Hausgeld could be typed in, or without an engine version, refuses the calculation (422
`weg_previous_year_payments_unknown`), and so does a finalized year whose frozen `paid_advances` (with the Soll in
`plan_advances`) or `levy_paid` of an owner differ from what the payments make of them at its finalization (422
`weg_previous_year_payments_mismatch`, for an engine that counted differently than modelled); correcting that year is the way
out. Only the statement of the same property and accounting scope that ends the day before counts, and one whose correction is
finalized does not (while the correction is a draft, the finalized year stands, #1067). The statement freezes the period of that year as `inputs.payment_transition.previous_period`, whether or not a payment was
carried over, and page and PDF say so in one sentence; the year after it has a statement of `m4.12.0` or later before it and
carries nothing over. Limits: a payment received before the finalized year is not touched (booked late or reversed after the
finalization, no credit of that year is taken back and no booking is caught up). The years after the transition count by value
date alone, where a payment booked after the finalization of its year is credited by no statement: the open question of #1002.
Engine `m4.16.0`; finalized statements keep payload, digest and PDF, drafts follow the rule
at their next computation. No migration. Details and examples: [../m4-weg-abrechnung.md](../m4-weg-abrechnung.md) §2.4.

## Amendment 2026-12-07 (#1124)

The co-owners of a unit are one party with one claim and one account per unit, and a payment names the unit it pays (owner
decisions of 2026-12-01 and 2026-12-03 on #1051). Nobody pays a share: the full amount comes from one of the co-owners (how
they settle among themselves is their matter), every payment is credited to the unit's one claim, a credit is returned to the
account the payment came from, and no amount is split by share anywhere. The refusals that the shares of a unit must add up to
100 % (#404, #678) stay. The payer decides which debt a payment settles with the purpose of the transfer (§ 366 Abs. 1 BGB), so
the administrator records that choice when booking the payment or assigning a bank line. Decided as a product rule (question 3
of #785) and confirmed on 2026-12-09, like the rest of #1051.

This amendment is the first part (A, #1124) of the cut of #1051 and only captures the choice. `payment.unit_id` (migration
0226) is nullable and bound to the payment's property and organization by a composite key. An owner payment (`OWNER_TYPES`, and
a `NACHZAHLUNG` that has an owner) may name a unit; a payment without a unit keeps its meaning, and "no unit stated" is never read
as a unit or as zero (part B derives it from the payer's ownership). The service refuses before the insert: a type without an owner
claim (422 `payment_unit_not_allowed`), a unit of another property of the organization (422 `payment_unit_wrong_property`), a unit
the payer never held, that is without an uncorrected ownership row of that unit at any time (422 `payment_unit_not_owned`; a
seller may pay old arrears after the sale), and a unit of another organization looks like one that does not exist (404). Amount,
direction (a refund is an OUT payment naming the unit whose credit it returns), type and period stay as booked. A booked row's
`unit_id` is frozen like every content column, and a Storno names the unit of its original at every link of a chain
(`REVERSAL_COPIED_COLUMNS`, the mirror rule of `trg_payment_immutability()`); a new booking after a Storno names its own unit. Booked
payments keep NULL: they are never backfilled (GoBD).

Hand figures (the WEG of #1051: unit 1 Anna Albers, unit 2 Bernd and Carla Brandt 50/50, unit 3, a Stellplatz, Bernd alone): the bank
line „Bernd Brandt, 60,00 EUR, 02.03.2026, Hausgeld März Whg 2 und Stellplatz“ is assigned in two Hausgeld lines for March 2026,
40,00 EUR for unit 2 and 20,00 EUR for unit 3; the Storno of the first names unit 2 and returns 40,00 EUR; a payment of Bernd naming
unit 1 is refused. The one reader in this change is the reserve ledger: for a payment that names a unit it credits that unit alone
instead of the units the payer held on the value date (`ReserveLedgerRepository.owner_units`). Everything else still reads a payer
per owner until the later parts of #1051 (B to K); the headroom guard of a manual reserve contribution derives the units as before
(part H).

## Amendment 2026-12-08 (#1054)

Owner dunning: the reminder fee follows the resolution of the WEG. Nothing says on what basis an owner owes a fee, so an owner
notice no longer takes the organization's fee of the dunning settings (0,00 / 2,50 / 2,50 EUR by default), which stays what it is
for tenants. A WEG property (management type WEG, or MISCH) holds the fee that its owners resolved per dunning level, with the date
of the resolution, in the table `weg_dunning_fee` (migration 0229; one row per property and level, entered by the administrator on
the property page, every change audited). A new owner notice charges the fee of its property and level and 0,00 EUR where none is
held; the fee line of the notice and of its PDF names the date („Mahngebühr (Beschluss vom 12.03.2026)“) exactly when a row was used,
so a held 0,00 EUR is told apart from no row. Interest is unchanged, the free override fee of an owner notice stays (owner decision
of 2026-12-01), and issued notices and drafts keep the amounts they were made with. Decided as a product rule on #785 (question 8)
and confirmed on 2026-12-09; the basis of an owner's fee is the owners' resolution, which the notice names by its date. Details and hand figures:
[../m6-zahlungen-mietkonto.md](../m6-zahlungen-mietkonto.md#reminder-fees-of-owner-notices-held-per-weg-property-with-the-resolution-date-1054).
