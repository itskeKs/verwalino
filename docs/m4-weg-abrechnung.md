# M4 Design: WEG Settlement — Economic Plan (Wirtschaftsplan), Annual Settlement with Settlement Balance (Abrechnungsspitze), Asset Report (Vermögensbericht)

Status as of: 2026-06-02 · Version 0.1 (design, before implementation)
Reference: [sdd-property-management-mvp.md](sdd-property-management-mvp.md) v0.2 §6.3, §6.9, §7.3, §8, §10, §11, §13, §14, §16, §17, §18 · [archived roadmap](archive/roadmap.md) M4 · [architecture.md](architecture.md) §3 (immutability), §5.1 (conventions), §5.3/§5.4 (entities) · [m3-abrechnungs-engine.md](m3-abrechnungs-engine.md) (engine, `run_type`, snapshot, golden tests)
ADRs for this document: [adr/0018-frozen-payment-record.md](adr/0018-frozen-payment-record.md) (the payment record of a statement, `m4.18.0`; where a movement is counted and the reserve ledger from the record, `m4.19.0`) · [adr/0003-…](adr/0003-gobd-immutability-mechanism.md) (reused) · [adr/0004-pro-rata-daily-allocation.md](adr/0004-pro-rata-daily-allocation.md) (reused, M4 resolves the plan basis left open there) · [adr/0005-rounding-largest-remainder.md](adr/0005-rounding-largest-remainder.md) (reused) · **[adr/0007-weg-settlement-balance-and-economic-plan.md](adr/0007-weg-settlement-balance-and-economic-plan.md) (new)** · **[adr/0008-asset-report-mvp-scope.md](adr/0008-asset-report-mvp-scope.md) (new)**
Status: **Draft for confirmation by the human — no application code, no migration, no commit**

> This document specifies the **WEG outputs** (M4): the **economic plan** (forward-looking Hausgeld advance payments; Hausgeld = monthly owner contribution), the **Hausgeld/annual settlement with settlement balance (WEMoG, § 28 II WEG)**, and the **asset report (§ 28 IV WEG)**. M4 is the **owner side** of the settlement core; M3 (operating cost statement for tenants, 227 tests, verified live including PDF) is the tenant side. **M4 does not reinvent the distribution engine — it extends it with an owner mode.**
>
> **Binding force:** The SDD (v0.2), roadmap, `architecture.md`, `m3-abrechnungs-engine.md`, and ADRs 0001–0006 are the source of truth and remain **untouched**. This document is additive (new doc + ADR-0007/0008). Decisions the human should confirm are marked **[DECISION]**; open SDD §18 / domain points are marked **[§18/domain]** (not decided unilaterally; provisional, clearly marked assumption; domain acceptance recommended).
>
> **No self-certification:** This design makes the economic plan, annual settlement, settlement balance, maintenance reserve (Erhaltungsrücklage) development, and asset report *transparent, recomputable, and auditable* and discloses every assumption. It **cannot** guarantee that a specific WEG settlement is court-proof, audit-proof, or resolution-proof. The domain correctness (in particular the settlement balance under WEMoG, the separation of allocable (umlagefähig)/non-allocable/reserve, the scope under § 28 IV, the § 35a EStG disclosure) must be accepted by a **tax advisor (Steuerberater) / specialist attorney for WEG law** before productive use.

---

## Property settlement periods (#68)

Paid month-assigned Hausgeld advances use the same day-prorated boundary-month
rule as NK advances (#136), through `engine/mietkonto.py` and `engine/rounding.py`.
For twelve 100-euro payments, January–14 March credits 245.16 euros and
15 March–December credits 954.84 euros. Differences of floored cumulative day
shares retain the remaining cents in the later window, so adjacent windows
credit exactly 1,200 euros. Whole months are unchanged. Year-only advances keep
their existing twelve-month split with the annual remainder in December.

Economic plans default to `property.fiscal_year_start_month` using the shared pure
period functions. `plan_year` identifies the start year: an April plan for 2025
runs from 1 April 2025 through 31 March 2026. Explicit `period_start` and
`period_end` are honoured, including short periods for a mid-year accounting scope.
Omitted dates default to the property period. The plan form prefills dates from
the property's period offers.

**Property access limitation:** a user without property read access must enter
the period; the period offer needs property access. Missing plan dates return
422 with "Abrechnungszeitraum angeben: Beginn und Ende", after pause, parent and
accounting-scope checks. Explicit dates need no access to the property's start
month; twelve-month and overlap validation still applies. The organization-bound
month getter is deferred to #95's migration. No migration is added here.

When the property is readable, explicit dates must fit within its period, or bridge exactly the gap
between the last finalized, non-superseded plan and the next property period.
For example, after finalizing 1 January–31 December 2025 and changing the start
month from January to April, a transition plan for 1 January–31 March 2026 closes
the gap before the regular 1 April 2026–31 March 2027 plan. The transition can be
finalized and used for a WEG settlement. Reversed periods, periods longer than
twelve months and dates outside these boundaries return 422.

For the same property and accounting scope, creating or finalizing a plan returns 409
if it shares even one day with an active finalized plan and the bounds differ.
Adjacent periods pass. Drafts never block. A plan under correction does not block
different bounds, so a wrong period can be replaced. A replaced plan never blocks.

For identical bounds, both creation forms link matching drafts and finalized plans
from the loaded list and still allow creation. Finalization refuses a second plan
while a finalized plan is in force, even if the new draft is a correction. While
a correction is open, its original blocks independent drafts only. This lets the
first correction succeed when older duplicates are both under correction.
The refusal is HTTP 409 `plan_period_conflict` with „Für diesen Zeitraum ist bereits der
Wirtschaftsplan 2026 dieses Objekts finalisiert. Änderungen sind nur über eine Korrektur
dieses Plans möglich.“ (the year is that of the plan in force). Its `detail` carries that plan
as `existing_plan_id` and `existing_plan_name`, and the plan page shows the name in the
sentence as a link to it. Dates alone determine the period, regardless of plan year, amounts
or payments (#1168).

WEG annual runs use the
same twelve-month validation (422); their overlap rule (409), at creation, at the creation of a correction and at
finalization, compares with the standing statements of the whole reserve, identical bounds included
([one standing statement per period](#which-statement-stands-for-a-period-of-a-reserve-1067)). Superseded documents do not block creation. Checks use normal
row-level security, with the same [cross-scope limitation (#95) as statement
runs](m3-abrechnungs-engine.md#property-settlement-periods-68): an inaccessible
finalized document in another scope can remain undetected. No migration or
privileged helper is added here.

Period-conflict responses use structured `detail` objects with an unchanged
German `message` and a stable `code`: `plan_period_conflict` for economic plans
and `settlement_period_conflict` for WEG annual runs.

The previous-actuals preview and adoption use the preceding property period, including
its scope boundaries, source digest and day-based cost proration. Paid Hausgeld is
the net booked Hausgeld whose value date lies within the settlement period (§2.4, engine `m4.12.0`,
#904), counted whole by `PaymentService.net_received_in_period`; a payment is never split by
days or months and never counted twice by adjacent periods (a payment of 1,200 euros received on
05.08. credits the period that contains that day and no other). Booked, active payments only are
included. Until engine `m4.11.0` the sum followed the payment's assigned months with the shared
`derive_advance_total_for_period` calculation, also used by NK, which still applies to the tenant
statements. Paid advances remain informational
and do not change the Abrechnungsspitze calculation. Changing the start month never
rewrites existing plans, settlement dates or finalized snapshots. The WEG statement
form initially adopts the selected plan's persisted dates, even if the property's
start month has changed since that plan was created.

**Deadline limitation:** the economic plan deadline in `fristen_service.py` still
uses calendar-year dates for non-January properties. Correcting it is a follow-up,
outside #68. The tenant-statement deadline already follows the property period.

## 0. Scope, Exit Criterion, Connection to M0–M3

**M4 exit (roadmap):** "Economic plan, annual settlement, and asset report for a WEG can be generated as PDF; **amounts are consistent**." This is the objective benchmark. "Consistent" is demonstrated by the **synthetic golden tests** (§9) with a **hand-calculated settlement balance** and by the **property invariants** (Σ owner shares == total costs; MEA (co-ownership share, Miteigentumsanteil) sums coherent; reserve development start + contribution − withdrawal == end).

**M4 builds on a verified foundation (M0–M3, 227 tests green) and adopts its conventions unchanged.** The most important finding from the code review: **the M3 foundation was already built to be M4-ready.** M4 is additive, not a rebuild.

| Existing foundation (M0–M3, live) | How M4 uses it |
| --- | --- |
| `settlement_run.run_type` **CHECK** already contains `WEG_JAHRESABRECHNUNG`, `WIRTSCHAFTSPLAN`, `VERMOEGENSBERICHT` (migration `0009`, reserved) | M4 implements these values; **no schema break, no new `run_type` migration**. |
| `settlement_run` columns `property_id`, `management_mandate_id`, `period_*`, `unit_id` (NULL for property-wide runs), `snapshot_payload`/`_sha256`, `status`, `superseded_by_id`, `engine_version` | M4 WEG runs are **property-wide** (`unit_id`/`lease_agreement_id`/`tenant_profile_id` = NULL); snapshot/hash/correction chain unchanged. |
| `settlement_line` with `line_type` **CHECK** (`COST`, `ADVANCE_PAYMENT`, `BALANCE`, `SUBTOTAL`), `distribution_key`, `total_amount`, `distribution_base_total/_share`, `amount`, `note` | M4 uses the same table; **the `line_type` vocabulary is extended additively** (§3.2, new migration only for CHECK + `addressee_*` columns). |
| `cost_entry.owner_distribution_key` (exists, unused in M3) | **M4 primary input** for the owner distribution per cost item. |
| `cost_category`: `owner_billing_relevant_default` (all `True`), `owner_distribution_key_default` (mostly `MEA`), `reserve_relevant` (**`True` only for `ERHALTUNGSRUECKLAGE`**), `cost_group` (`UMLAGEFAEHIG`/`GEMISCHT_PRUEFEN`/`NICHT_UMLAGEFAEHIG`) | The **separation of allocable/non-allocable/reserve** (§3, §6.3) follows directly from these already seeded fields. |
| `ownership_history` (temporal, EXCLUDE per `(unit, owner)`, `mea_share`, co-ownership + gaps allowed) | Owner addressee per day (day-accurate, ADR-0004); **co-ownership** via `mea_share` (§4). |
| Engine: `distribute_position` **already** distributes each position across **all (unit, time-slice) cells** of the whole property and **attributes vacancy cells to owners** (`vacancy_attribution`, `OwnerPeriodInput` are loaded) | M4 is the **mirrored addressee focus**: not "pick out one tenant cell" but **sum all owner cells per owner** (§4.3). The cell math (time × key, largest remainder) is **identical**. |
| `compute_bk_settlement` as a pure function; `SettlementService` with `create_draft`/`compute`/`preview`/`finalize`/`create_correction_run` (atomic, audit); `build_snapshot_payload` + `canonical_json` + `sha256_hex`; `render_settlement_pdf` (WeasyPrint, computes nothing) | M4 adds **`compute_weg_jahresabrechnung`**, **`compute_wirtschaftsplan`**, **`build_vermoegensbericht`** as pure functions and extends the service/PDF analogously (§10). |
| ADR-0003 trigger (`status='finalized'` → immutable), RLS (four policies, fail-closed), `TENANT_TABLES` coverage test | **Reused** — `settlement_run`/`settlement_line` already have the pattern; M4 adds **no new tables with trigger/RLS** except `economic_plan`/`economic_plan_line` (§1, same pattern). |
| `app/core/temporal.py` (`db_exclusive_to_engine_inclusive`, ADR-0006), day-accurate `periods.py`, `Decimal`/`NUMERIC(14,2)`/`NUMERIC(12,6)` | Adopted throughout, **same read boundary** for `ownership_history`. |

**Not in M4:** Real payments/tenant ledger (Mietkonto) (M6 — the owner's **actual advance payments (Ist-Vorschüsse)** are captured **manually** in M4, analogous to M3 `advance_payments_source='MANUAL'`, §2.4). Bank account balances with booking logic (M6 — in M4 the asset report uses a **manually captured key-date balance**, §6). Meeting/resolution register (Versammlung/Beschluss-Sammlung) (M8 — M4 produces **documents** for passing resolutions but does not pass resolutions itself, SDD §10). § 35a EStG disclosure (SDD §18, [§18/domain], §8.4).

**Architecture principle (SDD §16, strictly enforced here, as in M3):** The **calculation engine remains a layer of pure functions** (`Decimal` in/out, no DB/HTTP/I/O), separate from persistence (snapshot), API, and PDF layout. M4 logic goes into the same `app/engine/` package, not into services.

---

## 1. Data Model

### 1.1 [DECISION] Annual settlement + asset report as `settlement_run` `run_type` vs. separate entity — Recommendation: **same `settlement_run` envelope**

M3 §1.3 (E3-6) already recommended this and **reserved** it in the schema. M4 redeems it. Detailed reasoning:

**Recommendation: Annual settlement (`WEG_JAHRESABRECHNUNG`) and asset report (`VERMOEGENSBERICHT`) are `settlement_run` `run_type`s, not separate entities.**

- **Same immutability/snapshot/audit/correction mechanics.** Both are **finalized, legally binding documents that must be frozen** with exactly the same requirement as the operating cost settlement: immutable snapshot (`snapshot_payload` + `snapshot_sha256`), correction = new run (`superseded_by_id`), GoBD trigger (`status='finalized'`), RLS, audit trail. This is **done** (migrations `0009`–`0011`). A separate entity would have to duplicate the entire mechanism — exactly the anti-pattern that ADR-0003 §3 wanted to avoid.
- **The `run_type` vocabulary is already there** (CHECK in `0009`). No schema-break migration arises.
- **`settlement_line` carries both.** The annual settlement is structurally "total costs per cost category + MEA distribution + expected/actual (Soll/Ist) per owner" — the same line model as operating costs, plus a few new `line_type` values (§3.2). The asset report is a **statement of holdings** — it fits as a small set of `line_type` lines (reserve balance, bank account balance, …) plus a structured `snapshot_payload`; if `settlement_line` were too narrow for the report, the detail structure lives exclusively in the typed payload (the envelope stays the same).

**Accepted deliberately:** `settlement_run` thus carries three very different domain document types (expected/actual settlement, plan, holdings). This is acceptable because (a) `run_type` is the clean discriminator, (b) type-dependent validation lives in the service (not in the schema), (c) the common denominator — a *freezable, hashed, organization-isolated, correctable document* — is exactly what all three need. The alternative (three entities) triples triggers, RLS policies, coverage tests, and correction logic without any domain gain.

> **[DECISION E4-1]** Annual settlement + asset report as `run_type` of the same `settlement_run` envelope (recommended, M3-E3-6 line continued) vs. separate entities. Recommendation: **same envelope**. Confirm.

### 1.2 [DECISION] Economic plan as a separate entity `economic_plan` / `economic_plan_line` — Recommendation: **separate entity (SDD §11/§13 provides for `EconomicPlan`/`EconomicPlanLine`)**

The economic plan is domain-wise **something different** from a settlement and should **not** be forced into `settlement_run`:

- **Forward-looking, no expected/actual comparison.** It has **no** actual costs, **no** advance payment total, **no** balance, **no** `service_period` cost items. It has planned costs per category and, derived from them, **monthly Hausgeld advance payments per owner**. If it were placed in `settlement_run`, that table's core columns (`advance_payments_total`, `balance`, `lease_agreement_id`, …) would remain permanently NULL/meaningless — a sign of the wrong envelope.
- **SDD §11/§13 explicitly names `EconomicPlan`/`EconomicPlanLine` as separate entities.** The data model chapter lists them separately from `SettlementRun`/`SettlementLine`. M4 follows the SDD.
- **Different lifetime/relation to the settlement.** The plan of a year is the **expected-advance (Soll) source** for the settlement balance of the **same** year (§2). That is a clean FK relation `settlement_run.economic_plan_id → economic_plan.id`, not a mixture in one table.

**But: reuse the same cross-cutting mechanics.** `economic_plan`/`economic_plan_line` get the **same** pattern as `settlement_run`/`settlement_line`:
- `organization_id` + RLS (four policies, fail-closed, pattern `0010`),
- `status` (`draft`|`finalized`), `snapshot_payload` JSONB + `snapshot_sha256`, `engine_version`, `finalized_at/_by`, `superseded_by_id` (forward pointer, E-4),
- ADR-0003 trigger (an already finalized plan keeps its content and snapshot, and since revision `0241`
  its identifier, even without dependent rows). The trigger permits updates to `superseded_by_id`
  and `updated_at`.
- `TENANT_TABLES` coverage test extended.

This gives the plan the **same immutability guarantee** (a resolved economic plan is a document that must stay frozen) without being forced into the settlement envelope.

> **[DECISION E4-2]** Economic plan as a **separate entity** `economic_plan`/`economic_plan_line` (recommended, SDD §11/§13) vs. a further `settlement_run.run_type`. Recommendation: **separate entity**, same snapshot/trigger/RLS mechanics. Confirm. *(The reserved `run_type='WIRTSCHAFTSPLAN'` stays unused in the CHECK — no harm; alternatively remove it in an additive migration, not necessary.)*

### 1.3 Schema `economic_plan` (new table, organization-scoped, RLS, immutable from `finalized`)

| Column | Type | Meaning / rationale |
| --- | --- | --- |
| `id` | `UUID` PK | `gen_random_uuid()`. |
| `organization_id` | `UUID NOT NULL` FK→`organization` (`RESTRICT`) | I1, RLS. |
| `property_id` | `UUID NOT NULL` FK→`property` (`RESTRICT`) | the WEG. |
| `management_mandate_id` | `UUID NULL` FK→`management_mandate` (`RESTRICT`) | WEG mandate (segregation-of-funds anchor). |
| `plan_year` | `INTEGER NOT NULL` | Fiscal year (usually calendar year; SDD §12). |
| `period_start`/`period_end` | `DATE NOT NULL` | Plan period (usually 01.01.–31.12.). `CHECK (period_end >= period_start)`. |
| `monthly_due_day` | `SMALLINT NULL` | Resolved calendar day for monthly Hausgeld. New input accepts 1–28; omitted/null input defaults to 1. Historical NULL is read as 1; historical days 29–31 use month end if absent, followed by the working-day shift. Stored values and frozen snapshots/PDFs are unchanged. The field stays immutable after finalization. |
| `reserve_contribution_total` | `NUMERIC(14,2) NOT NULL DEFAULT 0` | planned **total reserve contribution** for the year (not a cost allocation, §3). |
| `status` | `String(12) NOT NULL DEFAULT 'draft'` | `draft`\|`finalized`. CHECK. Freeze condition `finalized`. |
| `snapshot_payload` | `JSONB NULL` | canonical, complete plan basis + result (§5.4). |
| `snapshot_sha256` | `String(64) NULL` | SHA-256 over canonical serialization (as in M3). |
| `engine_version` | `String(20) NOT NULL` | e.g., `m4.2.0`. |
| `finalized_at`/`finalized_by` | `TIMESTAMPTZ` / `UUID NULL` FK→`user` (`SET NULL`) | Audit. |
| `superseded_by_id` | `UUID NULL` FK self (`RESTRICT`) | Correction chain (E-4). |
| `created_at`/`updated_at` | `TIMESTAMPTZ` | as everywhere. |

Constraints: `CHECK (period_end >= period_start)`, `CHECK (status IN ('draft','finalized'))`. RLS four policies. Indexes: `organization_id`; `property_id`; `(property_id, plan_year)`; `superseded_by_id`. Grant: full CRUD (editable `draft`, trigger-only freeze — E3-5 line from M3).

### 1.4 Schema `economic_plan_line` (belongs to the plan's snapshot)

A line is **one planned item** — either a cost category plan, or the reserve contribution, or the per-owner split.

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | `UUID` PK | |
| `organization_id` | `UUID NOT NULL` FK→`organization` (`RESTRICT`) | I1, RLS. |
| `economic_plan_id` | `UUID NOT NULL` FK→`economic_plan` (`RESTRICT`) | Membership. |
| `line_type` | `String(24) NOT NULL` | `PLANNED_COST` (planned cost category) \| `RESERVE_CONTRIBUTION` (reserve contribution, **not** a cost allocation) \| `OWNER_ADVANCE` (per-owner annual/monthly advance) \| `SUBTOTAL`. CHECK. |
| `cost_category_id`/`cost_category_code` | `UUID NULL` / `String(50) NULL` | for `PLANNED_COST`: the planned cost category (code denormalized, audit-proof). |
| `owner_profile_id` | `UUID NULL` FK→`owner_profile` (`RESTRICT`) | for `OWNER_ADVANCE`: the owner. |
| `unit_id` | `UUID NULL` FK→`unit` (`RESTRICT`) | for `OWNER_ADVANCE`: the unit (an owner can have several units → several lines). |
| `label` | `String(255) NOT NULL` | Display name. |
| `distribution_key` | `String(20) NULL` | for `PLANNED_COST`/`OWNER_ADVANCE`: applied key (usually `MEA`). CHECK against the key vocabulary. |
| `distribution_base_total`/`_share` | `NUMERIC(12,6) NULL` | Denominator/numerator (e.g., total MEA / MEA of the unit) — calculation path. |
| `planned_amount` | `NUMERIC(14,2) NOT NULL` | planned annual amount of the line (cost category plan, reserve contribution, owner annual share). |
| `monthly_amount` | `NUMERIC(14,2) NULL` | for `OWNER_ADVANCE`: the first Hausgeld installment (§5.3, basis decision E4-3), not the monthly amount of every month; page and PDF show all installments derived from `planned_amount` (§5.3a). |
| `cost_group` | `String(20) NULL` | `UMLAGEFAEHIG`\|`GEMISCHT_PRUEFEN`\|`NICHT_UMLAGEFAEHIG` (denormalized from `cost_category`, for the plan separation). |
| `sort_order` | `SMALLINT NOT NULL DEFAULT 0` | fixed PDF order. |
| `note` | `String(500) NULL` | Note. |
| `created_at` | `TIMESTAMPTZ` | |

Constraints: `CHECK (line_type IN (...))`; `CHECK (distribution_key IS NULL OR distribution_key IN (...))`. RLS four policies. Indexes: `organization_id`; `economic_plan_id`; `(economic_plan_id, sort_order)`. Grant: full CRUD (trigger-only freeze via parent plan status, exactly like `settlement_line` in `0011`).

### 1.5 Link between annual settlement ↔ economic plan (for the settlement balance)

The settlement balance is `actual − expected`, and the **Soll** is the **resolved economic plan advance payments** of the same year (§2). So that the finalized settlement snapshot refers to its Soll source **audit-proof**:

- New column **`settlement_run.economic_plan_id`** `UUID NULL` FK→`economic_plan` (`RESTRICT`), set for `WEG_JAHRESABRECHNUNG` (NULL for `BK_MIETER`). Additive migration (§10.2). Rationale for `RESTRICT`: a plan that a finalized settlement refers to must not be deleted (GoBD chain).
- Additionally, the **expected advance payments per owner are frozen as a copy** into the settlement `snapshot_payload` (not just the plan ID), so that the settlement stays reproducible **without** recourse to the plan (snapshot philosophy, M3 §1.2). The plan reference (`economic_plan_id`) is the audit/display link; the frozen copy is the calculation/reproduction basis.

> **[F4-1, decided] Soll source when no plan was resolved.** There can be WEGs without a formally resolved economic plan for the settlement year (e.g., a new WEG, a late resolution). What is the "Soll" then? Options were: (a) Soll = the **actually paid** advance payments (then the "balance" = actual costs − payments made, which approaches a pure expected/actual settlement); (b) mandatory field — no annual settlement without a stored plan. **Decided (question 6 of #785, [2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968), confirmed 2026-12-09): (b).** Without a resolved plan for the year the Jahresabrechnung is refused: `economic_plan_id` is **required** for `WEG_JAHRESABRECHNUNG` and the expected advance payments per owner come from the plan. The administrator records the plan, or the continuing plan of the year before as this year's plan; there is no substitute Soll. See ADR-0007.

### 1.6 What M4 does **not** touch in the existing schema

`settlement_run`/`settlement_line` stay structurally as in M3; M4 adds **additively**: (a) `settlement_run.economic_plan_id` (§1.5), (b) extended `line_type` CHECK on `settlement_line` (§3.2), (c) optional `settlement_line.addressee_owner_profile_id` for the owner assignment (§4.4). Everything via **new** migrations (`0012`+), never by changing `0009`–`0011` (additive discipline, as established by M3).

---

## 2. Hausgeld/Annual Settlement with Settlement Balance (WEMoG) — Core Correctness

This is the most correctness-critical part of M4, analogous to the day-accurate tenant-change logic in M3. It is **legally specific** and easily done wrong (hence the dedicated ADR-0007).

### 2.1 What the Settlement Balance Is Legally (post-WEMoG, § 28 II WEG)

Before the 2020 WEG reform, the **entire annual settlement** was resolved. **Since the WEMoG (§ 28 para. 2 WEG, in force since 01.12.2020)**, **only the adjustment of the advance payments — the "settlement balance" (Abrechnungsspitze) — is the subject of the resolution:**

```
settlement balance (per UNIT, #899)
   = proportional ACTUAL costs of the unit    (per distribution key/MEA)
   + planned reserve Soll of the unit        (asset building, separate Soll position, #401)
   − resolved EXPECTED advances of the unit   (per economic plan of the same year, all its owners together)
   − special levy Soll of the unit            (resolved levies due in the period, #405)
```

**Since engine `m4.14.0` (#899) the settlement balance is one amount per unit**, and it is given to the owners of the unit on one **key date**, not split between seller and buyer by their days of ownership (owner decisions on #788 of 2026-11-22 and 2026-11-23): the key date is the last day of the settlement period (`period_end`), co-owners receive it by their shares on that day, and it is **provisional** until the accepted resolution of the owners' meeting is linked to the finalized statement (#900, §2.2); with the link the Spitze goes to the owners of the unit **on the day of the resolution** instead (#901, §2.2): in the example above, with Clara owning the unit from 01.03.2027 and the meeting on 20.04.2027, Clara receives the +1.500,00 EUR, and Bernd and Anna receive none of it. Example (plan 12.000,00 EUR, Anna owner until 30.06.2026 and Bernd from 01.07., each paid 6 × 1.000,00 EUR): costs 13.500,00 EUR give Bernd +1.500,00 EUR (Nachschuss) and Anna none (before: +694,52 EUR for Anna and +805,48 EUR for Bernd); costs 10.800,00 EUR give Bernd −1.200,00 EUR (Guthaben; before: −644,38 EUR and −555,62 EUR); costs of 12.000,00 EUR give 0,00 EUR. The sum over all units is the sum of the owners' balances of the earlier engine on the same inputs. Statements of engine `m4.13.0` and earlier keep the settlement balance per owner by days of ownership (§2.2, §4.3).

- **Settlement balance > 0 → additional payment (Nachschuss)** (the owner owes more than the plan provided for).
- **Settlement balance < 0 → adjustment credit / reduction** (the plan Soll budgeted more for the owner than the actual costs came to).

**Important domain distinction (the most common mistake):** The settlement balance is **`actual costs + planned reserve Soll − expected advance`**, **not** `actual − actually-paid advances`. What the owner has **actually** paid (or not paid) is a **separate** quantity (payment arrears/credit on the Hausgeld account), which M4 shows **for information only** but does **not** mix with the resolution-relevant settlement balance. The subject of the resolution is the balance against the **Soll**; the payment status is an enforcement/dunning matter (M6/M7).

> **[F4-2, decided]** The amended `actual costs + planned reserve Soll − expected advance − special levy Soll` formula follows the owner decisions recorded in ADR-0007, amendments 2026-11-08 (#401) and 2026-11-15 (#405). The owner, a certified property manager, confirmed it on 2026-12-09: the Spitze keeps the Soll of special levies and of the reserve (question 5 of #785, [superseding answer of 2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327854311)) and the refusal without a plan stands (F4-1, question 6). The exact presentation (what counts as "resolved", what as "for information") was not one of the nine questions and stays as built.

### 2.2 What the Annual Settlement Discloses per Owner

The settlement discloses, per owner, in a **structured** way (in `settlement_line`, not only in the PDF) — so that "consistent" (M4 exit) is machine-checkable:

| Disclosed item | Model representation | Remark |
| --- | --- | --- |
| **Total costs per cost category** (property-wide) | `settlement_line(line_type='COST').total_amount` | Total of the WEG per category. |
| **Applied key per item** | `settlement_line.distribution_key` (+ `_base_total`/`_share`) | Usually `MEA`; category-specific possible (§4). |
| **Owner's MEA share per cost category** | `settlement_line.amount` (rounded, ADR-0005) | the amount attributed to the owner. |
| **Sum of the owner's proportional actual costs** | `settlement_line(line_type='OWNER_COST_TOTAL')` (new, §3.2) + `settlement_run.owner_cost_total` (in the payload) | only **allocable + non-allocable** WEG costs; **excluding** reserve contribution (that is not a cost, §3). |
| **Rücklagenzuführung laut Wirtschaftsplan (Soll)** | `settlement_line(line_type='RESERVE_SOLL')` + payload `plan_reserve_soll` | planned reserve share from the linked plan; asset building, separate from costs; shown when nonzero (#401). |
| **Owner's expected advance payments** (per plan) | `settlement_line(line_type='PLAN_ADVANCE')` (new) | from `economic_plan` (§1.5), copied into the snapshot. |
| **Sonderumlage (Soll / gezahlt / Rückstand)** | payload `levy_soll`, `levy_paid`, `levy_balance` per owner and `inputs.special_levies`; no statement line | additional Soll of the owner (§2.4); present only when the run froze levy figures (#405). |
| **The year before counted payments by the assigned month (#907)** | payload `inputs.payment_transition.previous_period` (`start`, `end`); no statement line | the period of the finalized statement before this one when it counted owner payments by their assigned month (engine `m4.4.0` to `m4.11.0`); every statement from engine `m4.16.0` after such a year has the key, whether or not a payment was carried over, and no other statement has (§2.4). |
| **Settlement balance (additional payment/credit)** | `settlement_line(line_type='ABRECHNUNGSSPITZE')` (new) + payload `abrechnungsspitze` | = proportional actual costs + planned reserve Soll − expected advance payments − special levy Soll (§2.1, ADR-0007 amendments #401, #405). **The amount relevant for the resolution.** From engine `m4.14.0` it is computed per **unit** and the owner's `abrechnungsspitze` is the sum of the shares of the units the owner receives as owner on the key date (§2.4); 0,00 for an owner who receives none. |
| **Settlement balance per unit and its recipients (#899)** | payload `result.units` (+ `inputs.plan_units`); no statement line | per unit: `cost_total`, `plan_reserve_soll`, `plan_advance` (the unit's Hausgeld Soll, all owners together), `levy_soll`, `abrechnungsspitze`, the `key_date` and the `recipients` with their cent-exact amounts; only for engine `m4.14.0` and later. |
| **Owner's reserve contribution** | `settlement_line(line_type='RESERVE_CONTRIBUTION')` (new) | disclosed separately, **not a cost item** (§3). |
| **Resolution of the settlement balance (#900)** | table `settlement_run_resolution` (migration 0214): `resolution_id`, `resolution_date`; not in the payload | the accepted resolution of the owners' meeting that resolved the statement, linked once after finalization; the statement, its payload, digest and lines do not change. |
| **Recipients of the settlement balance on the day of the resolution (#901)** | table `settlement_run_recipient` (migration 0218): per statement, unit and owner the `owner_name` and the cent-exact `amount`; not in the payload | the owners of each unit on the day of the resolution, frozen with the link in the same transaction; only for a statement with a Spitze per unit (engine `m4.14.0` and later). |
| **Reserve development** (property-wide) | dedicated `RESERVE_*` lines (§3.3) | Opening/contribution/withdrawal/closing. |
| **(For information) advance payments actually made / payment status** | `settlement_line(line_type='ADVANCE_PAYMENT')` optional + payload | **separate** from the balance (§2.1); derived from booked Hausgeld (§2.4); older snapshots retain their captured values. |

**The resolution of the owners' meeting (#900) and the recipients on its day (#901).** The statement is finalized first and the resolution is linked
afterwards, there is no separate draft PDF for the invitation (owner decision on #788, 2026-11-23, „Erst
festschreiben“). `PUT /api/weg-settlements/{run_id}/resolution` with `resolution_id` links a finalized
Jahresabrechnung once to an accepted (`ANGENOMMEN`) resolution of a meeting of the same property: a draft is refused
with 422 („Ein Beschluss wird erst der finalisierten Jahresabrechnung zugeordnet.“), a rejected resolution with 422
(„Die Abrechnungsspitze braucht einen angenommenen Beschluss.“), an accepted resolution that is neither entered in
the Beschluss-Sammlung nor of a meeting that was held with 422 („Der Beschluss ist weder in die Beschluss-Sammlung
eingetragen noch gehört er zu einer abgehaltenen Versammlung.“: the date of a planned meeting can still change, so its
day is not settled), a resolution of another property or one the user may
not read with 404 („Beschluss in diesem Objekt nicht gefunden.“), a foreign or unknown statement with 404, a second
different resolution with 409 („Der Beschlussbezug ist bereits festgeschrieben.“); the identical request again answers
the same. Linking needs the `approve` capability of the statement's accounting scope, like finalizing, and writes the
audit event `settlement.weg.resolution_linked`. The day of the resolution („Tag des Beschlusses“) is the date of the
resolution's entry in the Beschluss-Sammlung, also for an Umlaufbeschluss, and the date of its meeting when it has no
entry (owner decision on #900, 2026-11-28); it is frozen in the link when the link is written. The statement read
(`GET`, list, the `PUT` answer) carries `resolution_id` and `resolution_date`. Only with a link do page and PDF say
„beschlossen am <Tag>“ (below), for every engine version; the link changes no amount, line, payload or digest. What
page and PDF call the Spitze is decided when they are rendered, not stored in the statement: a finalized statement
without a link, also one computed before #900, says „vorläufig“ and never „beschlossen“; its stored payload, digest and
lines stay as finalization left them, only the rendered words change.

*Recipients on the day of the resolution (#901).* The Spitze of a unit goes to the owners of the unit **on the day of
the resolution**, not to those of the last day of the statement year (owner decisions on #788, 2026-11-22 and
2026-11-23, and on #901, 2026-11-28: the day is the date of the Beschluss-Sammlung entry, else of the meeting). In the
same transaction as the link the service reads the live ownership history (uncorrected rows only, `owner_at`, inclusive
bounds, also days outside the statement period) and freezes, per unit of the statement (`result.units`), the owners of
that day: the owner, the owner's name and the owner's cent-exact share of the unit's frozen Spitze (a sole owner the whole
of it; co-owners by their shares of that day as ratios, cents by largest remainder in owner-id order, ADR-0005, the
rule of #899's key date) in the table `settlement_run_recipient` (migration 0218). A unit without an owner who has a
name on that day refuses the link (422, „Für Einheit 1 fehlt ein Eigentümer mit Namen am 20.04.2027. …“, nothing is
frozen, the statement is unchanged), as does one whose co-owner shares add up to neither 1 nor 100, and one whose ONE
owner on that day has a `mea_share` that is neither empty, 1 nor 100 (#1219): the key-date rule of #747 (§4.3.3) applied
to the day of the resolution, because an owner left alone by a buy-out or a gap in the co-owner list with a stale
share would receive the whole Spitze. The 422 carries the structured detail of §4.3.3 (`code:
weg_sole_owner_share_mismatch`, `unit_id`, `unit_number`, `owner_profile_id`, `span_start` and `span_end`, both the day
of the resolution, `mea_share`, `message`) with a message for the link, for example „Laut Eigentümer-Historie ist Anna
Alt am 15.03.2027 der einzige Eigentümer von Einheit 1, der MEA-Anteil ist aber mit 50 eingetragen statt leer, 1 oder
100. Damit erhielte Anna Alt die ganze Abrechnungsspitze der Einheit. … Ordnen Sie den Beschluss danach zu.“; only the
owners of that day are looked at, a stale share of a former owner or of one who owns from the next day is not, and a
corrected entry replaces its superseded row. Example: Anna until
30.06.2026, Bernd from 01.07.2026, Clara from 01.03.2027, meeting on 20.04.2027, Spitze 1.500,00 EUR: Clara receives
+1.500,00 EUR, Bernd and Anna none of it; a sale from 20.04.2027 gives it to Clara, a resolution on 15.02.2027 to Bernd,
one dated before the period end to the owner of that day; 1.500,01 EUR between two equal co-owners is 750,01 and
750,00 EUR; a credit goes to the owner of the day as a credit. A buyer who owned the unit on no day of the statement
period (Clara) becomes a recipient and has an Einzelabrechnung with the unit block and the Spitze received only: the
statement has no Hausgeld figure of the period for her, so none is shown (`plan_soll`, `paid` and `account_balance`
are `null` for her in the statement read). An owner of the period who is no recipient keeps their own blocks and
shows no Spitze; the Zahlbetrag read for page and PDF is the frozen Zahlbetrag minus the frozen Spitze plus the Spitze
received on the day. The unit blocks name the day („Einheit 1: Eigentümer am 20.04.2027“) and the Spitze reads
„beschlossen am 20.04.2027“; the explanation says the Spitze goes to the owners of the unit „am Tag des Beschlusses“.
Nothing stored in the statement changes: payload, digest, engine version, lines and totals are as finalization left
them, and the PDF of a statement without frozen recipients (a link written before migration 0218 or a statement of an
engine before `m4.14.0`, which has no Spitze per unit) is that statement's page to the byte. The recipients are frozen,
so an ownership correction after the link moves none of them, and closed with the link: the database refuses a recipient
that any other transaction than the link's writes, so a later transaction adds none, whoever owns the unit by then; a
correction run is a statement of its own, links its own resolution and freezes its own recipients. The cost lines of the frozen statement stay with the owners of its key date.

From engine `m4.14.0` the owner's cost lines, subtotals and `owner_cost_total` are the owner's shares of the
cost of the units the owner owns on the key date (a sole owner bears the whole unit, co-owners their shares of
that day, cent-exact per position); a former owner of a unit has none. The unit's own figures are in
`result.units`.

The frozen economic plan contains per-owner/unit `OWNER_ADVANCE` and property-wide
`PLANNED_COST` lines but no per-owner planned cost share, so #401 owner decision 2
uses fallback (a): canonical reserve plan cells. Independently rounded costs,
reserve Soll and Hausgeld Soll may leave an accepted ±0.01 Spitze per owner when
costs match the plan, while the aggregate remains exact.

### 2.3 Separation of Allocable / Non-Allocable / Reserve (SDD §6.3, §7.3, §11)

Unlike the operating cost tenant settlement (which shows only allocable costs (umlagefähig)), the **owner settlement discloses all three groups**, but **separately** — `cost_category.cost_group` supplies the group directly (already seeded):

- **Allocable (`cost_group='UMLAGEFAEHIG'`)** and **mixed (`GEMISCHT_PRUEFEN`)**: ongoing management costs. For the owner settlement, usually the **`gross_amount`** is distributed (the owner bears the total costs proportionally; the question "which part can be passed on to tenants" belongs to the **tenant** sphere M3, not the owner sphere). [§18/domain F4-3, §4.5]
- **Non-allocable (`NICHT_UMLAGEFAEHIG`)**: administration, maintenance/repair (Instandhaltung/Instandsetzung), legal advice, bank fees, etc. They appear in the **owner** settlement (proportionally), never in the tenant operating cost statement. `owner_billing_relevant_default=True` is seeded for all of them.
- **Reserve (`reserve_relevant=True`, only `ERHALTUNGSRUECKLAGE`)**: the contribution is **not a cost allocation** but **asset building** (§3). It is disclosed **separately** and **not** included in the "proportional actual costs" sum of the settlement balance (§3.2).

The engine sums **three subtotals** per owner (`SUBTOTAL` lines): Σ allocable, Σ non-allocable, Σ reserve contribution — exactly as SDD §11 requires for owner settlements.

### 2.4 Origin of Expected Advances, Booked Hausgeld and the Payment Amount

The block calculation in #1128 E3a is dormant. The service still runs `m4.19.1`.
With block inputs, each continuous ownership group has one account per unit.
Its payment amount is its Abrechnungsspitze plus Hausgeld Soll less paid Hausgeld
plus levy Soll less paid levies. Missing payments count as zero. Only the group
at period end receives the unit's costs and planned reserve, less the whole unit's
Hausgeld and levy Soll, as its Abrechnungsspitze. Other groups receive zero Spitze.
The record and statement share the instalment calculation. See
[ADR 0018](adr/0018-frozen-payment-record.md) for frozen groups and reserve payments.

Engine `m4.20.0` (activation planned for part E3c2 of #1128) keys payment record entries by unit and
the first day of a continuous ownership group. The payer stays on each entry. Earlier
versions keep their per-owner records. A rounding cent after an assigned-month year goes
to the payer’s lowest unit ID within the statement’s Abrechnungskreis at period start,
otherwise on the last day of ownership before it or the first day after it. A holding
in Haus B cannot receive the cent from Haus A’s statement. This placement leaves the
payer’s total in each statement unchanged. If the payer has no holding in that scope
or the unit has no matching ownership block, computation stops with HTTP 422
(`weg_payment_unit_unknown`).
The block record and reserve ledger use the final
net amount per receipt, unit and settlement target at the cutoff. The live account keeps
the dated changes. After allocation, more than 50,000 booked owner payments in the
property credit basis stop block computation with HTTP 422 (`weg_payment_record_too_large`).
This limit bounds synchronous work in the shared container. See [ADR 0018](adr/0018-frozen-payment-record.md).


- **Expected advance payments (resolution-relevant):** from the linked `economic_plan` (§1.5), per owner/unit, copied into the snapshot. This is the **authoritative** quantity for the settlement balance.
- **Planned reserve Soll (#401):** an owner's `plan_reserve_soll` is the sum of that owner's
  canonical `reserve_plan_cells` for the settlement's linked economic plan, read through
  `ReserveLedgerRepository.plan_rows` (migration 0149: MEA per unit and owner at plan start,
  Hamilton cents, stable unit and owner ties). An asset report's previously frozen cash
  ledger remains unchanged, even when it predates this plan or uses an older plan.
  It does not determine the settlement's reserve Soll. Σ equals the linked plan's
  `reserve_contribution_total`; there is no second distribution. It stays outside
  `owner_cost_total`: until `m4.13.0` `abrechnungsspitze = owner_cost_total + plan_reserve_soll − plan_advance − levy_soll`
  per owner. **Since `m4.14.0` (#899) the Spitze is per unit:** the unit's planned reserve is the sum of
  the unit's PLANNED rows (`planned_reserve_per_unit`), whoever owns it (`inputs.plan_units[].plan_reserve_total`),
  and its Hausgeld Soll is the unit's planned amount, the sum of what all its owners owe
  (`planned_soll_per_unit`, `inputs.plan_units[].plan_advance_total`; the engine refuses an input in which the
  units' Soll and the owners' Soll do not add up). `abrechnungsspitze(unit) = cost_total(unit) + plan_reserve_soll(unit)
  − plan_advance(unit) − levy_soll(unit)`, one cent-exact amount given to the owners of the unit on the key date
  (`result.units[].recipients`): a sole owner receives all of it, co-owners their shares of that day by the
  largest-remainder rule in the cover's order (start, owner id), e.g. 1.500,01 € for two equal co-owners is
  750,01 € / 750,00 €. An owner of several units receives one Spitze per unit (shown apart, added in the
  Zahlbetrag); a former owner receives none. The owner's `plan_reserve_soll` is the share of the planned reserve
  of the units received. The frozen `inputs.plan_reserve` (per owner, whole-year reserve to the owner at the plan's start,
  #449) is still frozen as evidence but no longer read by the engine, so the Spitze does not depend on who owned
  the unit when the plan began.
- **Special levy Soll (#405):** a special levy is an additional Soll of the owner (a resolved advance,
  § 28 Abs. 1 WEG; confirmed with ADR-0007, question 5 of #785). An owner's `levy_soll`
  is the sum of that owner's counting shares (`special_levy_allocation.amount`) of the levies of the
  run's property and accounting scope **whose due date lies within the settlement period** (both
  days inclusive; `SpecialLevyService.property_allocations`, which reads the counting rows only).
  The allocation says who owes it: the owner on the due date, the unit's co-owners by their relative
  shares, a corrected ownership row never receives one. It follows the ownership on the due date
  (#681): whenever a row of the unit's ownership history is created, ended or corrected
  (`POST /api/ownership`, `PATCH /api/ownership/{id}`, `POST /api/ownership/{id}/correction`),
  `SpecialLevyService.follow_ownership` compares, for every levy that names the unit, the counting
  allocation rows of the unit with the uncorrected ownership rows holding it on the due date. Where
  the owners or their relative shares differ (a sale, a start or end moved across the due date, 50/50
  corrected to 70/30), the unit's rows are **superseded**, never updated or deleted (GoBD): each gets a
  marker in `special_levy_allocation_supersession` (who and when) and new rows carry the unit's
  amount for the owners of the due date, in the same transaction with the audit entry
  `special_levy.allocation_moved`. The unit's amount is kept to the cent, co-owners split it by the
  same largest-remainder rule as at creation, so the levy total over the counting rows stays exact.
  The weight of an owner's cell is exact (#1265): the unit's MEA times the owner's share over the sum of the unit's shares,
  a `Fraction`, never a quotient rounded to Decimal precision (a levy among co-owners of 33,3333 each was refused for
  remainder cents when the rounded thirds did not add up); an exact tie of the remainders goes to the larger share, then to
  the earlier cell (units by id, owners by owner id). The `mea` written on the row and shown in the levy table is the decimal
  weight as before; frozen rows are never recalculated.
  A levy due before the change of ownership stays with the seller, a unit the levy has no row for
  is not touched, payments already booked stay with the owner who paid (the seller then shows a credit,
  the buyer the Soll), and an issued dunning notice stays as it is (a draft owner notice whose levy item no longer
  matches the unit's counting amount for that levy is refused at issue with 409 `dunning_levy_moved`). While the unit has no owner on the
  due date (the sale is recorded in two steps: end the seller, then add the buyer) or its co-owners
  lack positive shares, nothing moves and the rows stay. A change that would move a levy the actor
  cannot read or prepare (accounting scope capabilities) is refused with 409 `ownership_levy_access`;
  a change that moves nothing is accepted. Every write to the unit's ownership history runs the move,
  also a `PATCH` with an unchanged end date. The settlement still compares, per levy and unit it names, the counting
  allocated owners with the owners the ownership rows name on the due date (all co-owners named,
  nobody else; a unit added after the levy has no row, is not checked and bears no levy) and refuses the
  calculation with HTTP 422 `weg_levy_owner_mismatch` (levy, unit, due date, German message). That guard
  now triggers only for an allocation that predates this rule (existing data is not rewritten) or a
  write that bypassed the service; an ownership gap or missing co-owner shares are refused earlier
  by their own checks. A levy due
  outside the period is not read at all and the engine refuses one that is passed in. The costs stay
  distributed as before: there is no link from a cost entry to a levy, so a levy above or below the
  repair it financed leaves a credit (Guthaben) or an additional payment (Nachschuss) in the Spitze.
  The planned reserve Soll (#401) is unchanged. A run without levies computes exactly the figures it
  did before and its payload carries no levy key. Since `m4.14.0` (#899) the unit's Spitze subtracts the levy Soll of
  the whole unit (all owners allocated for it) while each owner's levy block (Soll, gezahlt, balance) stays the
  owner's own: the seller keeps the levy that fell due in the seller's time and pays it, the Spitze of the unit
  goes to the owner on the key date.
- **Special levy payments:** `levy_paid` is the owner's net booked `SONDERZAHLUNG` received in the
  period (the `levy` parts of the payment record below: every payment of the owner and
  property whose value date lies in the period, whatever month it is assigned to; booked, not
  reversed, not a reversal, OUT reducing it). From engine `m4.12.0` (#904) this is no longer the
  owner account's rule (assigned month, else value date), which the account and dunning keep, and
  which `m4.10.0` and `m4.11.0` statements used. A levy payment names a month, not a levy,
  so the total is compared with the owner's levy Soll as a whole. `levy_balance = levy_soll − levy_paid`
  (positive: still owed, negative: overpaid). Like the Hausgeld payments, they change only the
  payment amount and never the Spitze.
- **Actual payments:** let `H` be net booked `HAUSGELD_VORSCHUSS`, `R` net booked
  `RUECKLAGENANTEIL`, and `Soll` the owner's summed `OWNER_ADVANCE` amounts over all
  units. New annual settlements use `paid = H + min(max(R, 0), max(Soll − H, 0))`.
  An owner without plan Soll receives no reserve credit, even with negative `H`, **unless the owner holds no
  unit of the accounting scope in the period but owns or owned one of it at another time** (a seller after the
  sale, a buyer before the first day; engine `m4.17.0`, #917): such a payer has no Soll to cap the cover by, and
  `paid = H + R` in full, with the sign of each, so `R` counts also when it is negative. A person who never owned a
  unit of the scope stays as before, with no reserve credit. Hausgeld overpayments keep their full credit; negative
  net reserve adds nothing to an owner who holds a unit. Who holds a unit, and who owned one at another time, is read
  per accounting scope, the scope the payments and the Soll are read for: a unit of a sibling scope makes nobody a
  holder here.
  Excess reserve stays in the reserve ledger and cannot offset higher actual
  costs. Both net sums use the same owner, property and signed IN/OUT/Storno rules. Other Hausgeld derivations
  keep their existing payment-type selection. **Since engine `m4.12.0` (#904) the statement
  counts receipts in the year they were made:** a payment counts, whole, in the period that
  contains its value date (both days inclusive), whatever year and month it is assigned to. The
  assigned period no longer decides: December 2026 Hausgeld received on 05.01.2027 is no payment of
  2026 (arrears stay in full) and counts in the 2027 statement; December 2025 Hausgeld received on
  05.01.2026 counts in 2026 and not in 2025; a payment with no assigned year is read by its value
  date as before. A refund (OUT) reduces its type in the year of its value date, so a refund
  received after the year end is a negative payment of the next statement; drafts, reversed
  originals and reversal rows do not count in any year. **An owner with a counted payment belongs to
  the statement of that period even when the owner holds no unit in it:** a seller who pays an arrear
  after the year of the sale is credited in the year of the payment, with Soll 0,00 there, and the
  statement of the year of the sale keeps the arrears as they stood at its end; a buyer who pays before
  the first year of ownership is credited in the year of the payment, with Soll 0,00, and the first year
  of ownership shows that amount as not paid in it. A Hausgeld or levy payment is therefore credited in
  exactly one statement of the property, the one whose period contains its value date, and consecutive
  statements of `m4.12.0` or later add up to exactly what was received in their periods. A separately paid reserve
  share follows the same rule for such a payer (engine `m4.17.0`, owner decision on #917, option (a)): a seller who
  pays a reserve share after the year of the sale is credited it in full in the year of the payment, in the statement
  of the year of the sale it is not counted, and a buyer who pays one before his first year is credited it in full in
  the year of the payment. By hand: unit sold on 30.06.2025, Anna's Soll 2025 6.000,00 €, 1.000,00 € of reserve share
  for June 2025 received on 10.01.2026: 2025 credits her 0,00 € (arrears 6.000,00 € as they stood), 2026 credits her
  1.000,00 € against a Soll of 0,00 € (a credit of 1.000,00 €); together the 1.000,00 € of the bank statement, once
  (before `m4.17.0` 0,00 € in both years); with 400,00 € on 20.12.2025 and 600,00 € on 10.01.2026 the two years credit
  400,00 € (she owned the unit, the cover credits it against her unpaid Soll) and 600,00 €. A payer who holds a unit
  in the period keeps the cover above, also one whose dated Soll is 0,00 (a buyer of 20.12.2025, after the last due
  date, is credited no reserve share of that year). **The credited amount leaves the reserve:** the reserve ledger books
  the payment as a contribution of the year of its value date and takes exactly the credited amount out again with
  the split-payer correction (marker `SPLIT_RESERVE`, reason „Rücklagenanteil in der Abrechnung dem Eigentümer ohne
  Einheit gutgeschrieben“, dated the last day of the period, with the sign of the credit, so a refund is given back),
  so the payment and its correction net to 0,00: in the example the Rücklagenbuch of 2026 shows the payment of
  1.000,00 € and its correction of −1.000,00 €, „Zuführung“ 0,00 € and an unchanged balance, and the statement credits
  her 1.000,00 €, together the 1.000,00 € of the bank, once. The correction is the credited amount itself: from `m4.19.0`
  the `out` of the entries of his shares in the payment record, which is `paid` = cash with its sign for such a payer
  (below), the record that gives the paid Hausgeld (up to `m4.18.0` the same function as the paid Hausgeld,
  `PaymentService`), so it leaves out what the transition rule below leaves out
  (a reserve share the finalized year already counted is not credited again and so not taken out again, it stays in
  the reserve) and includes what that rule catches up; the statement's lines, the house totals, the Vermögensbericht of
  the period and the balance carried to the next year read the corrected rows. The line „Zuführung Erhaltungsrücklage
  (Ihr Anteil)“ of such an owner is then 0,00 and is not written, and the notice „Bitte prüfen Sie die
  Eigentümerzuordnung“ is not frozen for an owner whose contribution nets to 0,00; it stays for a person without any
  ownership, whose payment is a contribution of the reserve and who is credited nothing.
  **Where the money sits:** the shares received in the period itself leave by the contribution row above. What the
  transition rule catches up from a finalized year counted by the assigned month (a reserve share received in that year
  and booked after its finalization, or received in it for a month after it) sits in that year's frozen ledger, which
  cannot change. Up to `m4.18.0` it left by one row of the ledger of the period of kind `LATE_CASH` (component
  `CONTRIBUTION`, same marker and reason, dated the last day of the period, labelled „Nachträgliche Buchungen zum
  abgeschlossenen Jahr“ on the page): the catch-up row, which took no more out than the reserve still held of the payer's
  shares from before the period. From `m4.19.0` there is no catch-up row: the share is an entry of the record (`carried`, with
  `out` = its cash), it leaves by the split row of the statement that credits it (reason „Rücklagenanteil in der Abrechnung dem
  Eigentümer ohne Einheit gutgeschrieben“, dated the last day of the period), and the late booking itself is listed by that
  statement as `LATE_CASH` with its value date (below). By hand, Anna sold on 30.06.2025, paid her Soll of
  6.000,00 € as Hausgeld, 2025 was finalized by `m4.11.0`, the bank received 7.000,00 €: (a) 1.000,00 € of reserve share
  with value date 20.11.2025, booked after the finalization: 2025 credits 6.000,00 €, 2026 credits 1.000,00 €, the
  Rücklagenbuch of 2026 lists the late booking of +1.000,00 € and the correction row of −1.000,00 €, balance 0,00 €;
  (b) 1.000,00 € received on 20.12.2025 for January 2026: 2025 credits 6.000,00 €, 2026 catches it up and credits
  1.000,00 €, the frozen Rücklagenbuch of 2025 keeps it (closing balance 1.000,00 €, so the opening balance of 2026) and
  the Rücklagenbuch of 2026 shows the correction row of −1.000,00 €, closing balance 0,00 €; each 6.000,00 € + 1.000,00 €
  + 0,00 € = the 7.000,00 € of the bank, once. Nothing is taken out twice: where the cover of the finalized year or its late
  cash took the share out already (Soll 6.000,00 € paid by only 4.000,00 € of Hausgeld, the same reserve share), it is not
  taken out a second time, 4.000,00 € + 1.000,00 € + 0,00 € = the 5.000,00 € of the bank. Where the finalized year is of an
  engine before `m4.4.0`, the statement of the next year refuses where a payment of it needs what that year froze
  (`weg_previous_year_payments_unknown`, below), so there is no credit and no correction: up to `m4.18.0` the Rücklagenbuch alone
  answered with the rows it had before the rule, as did the Vermögensbericht and the ledger writes that read it, and did not
  refuse; from `m4.19.0` it is computed from the same record and refuses with the same message. The split row takes out what the statement credits of the shares it counts
  itself (the shares received in the period itself, less what the finalized year credited of them). What a credit of the
  finalized year that is taken back (below) took out of the reserve comes back by the row of the take-back: up to `m4.18.0`
  the Storno and the recomputed cover row of the ledger booked it, so the correction added no row for it; from `m4.19.0` the
  Storno lists its cash and the pinned row „Rücklagenanteil zurückgenommen“ (`correction` `PINNED`) is the negated `out` of the
  take-back, so the split row holds only what the statement itself credits. By hand, Hausgeld 5.000,00 € of the Soll 6.000,00 €,
  her share of 1.000,00 € of
  2025 reversed after the finalization and a new share of 400,00 € in 2026: 2026 credits −1.000,00 € + 400,00 € =
  −600,00 € and the correction row is −400,00 €, so the reserve closes at 0,00 € (6.000,00 € − 600,00 € + 0,00 € = the
  5.400,00 € of the bank); the share booked again as 1.000,00 €: 2026 credits 0,00 €, the correction row is −1.000,00 €,
  the reserve closes at 0,00 €. The one year
  end between a year finalized by `m4.11.0` or earlier and the first statement computed by value date after it
  follows the **transition rule** below, so that a payment around it counts once. Statements of `m4.11.0` and earlier followed the assigned
  month (annual amounts in calendar-month shares, monthly amounts prorated by days at period
  boundaries); finalized ones keep their figures, digest and PDF. The Hausgeld account of a unit
  (`PaymentService.unit_account`, §2.4b), owner dunning, the Fristenmonitor and „Hausgeld buchen" use the
  assigned month or the month of the claim settled by a receipt without a period, so the account of a unit can show a payment in December that the statement
  counts in the following year.
  The booked payment type also stays the basis of the statement. For example, a period-less `SONDERZAHLUNG`
  receipt of 100,00 € can settle 40,00 € of older Hausgeld and 60,00 € of a levy in the unit account.
  The statement counts the full 100,00 € under levy payments according to its booked type.
  **Transition rule (#907, engine `m4.16.0`, owner decision on #907).** Let *Y* be the finalized, not superseded
  statement of the same property and accounting scope whose period ends the day before the statement *P* starts, and
  let *Y* have been finalized by an engine from `m4.4.0` to `m4.11.0`, which credited a payment by its assigned
  month. At that one year end *P* counts every payment once together with *Y*, so that both years add up to what
  the bank statement shows, to the cent. *P* credits, per owner and payment type, what was received in its period by value date, **less
  what *Y* credited of those payments**, **plus what *Y* did not credit of the payments received in *Y*'s period**: the
  part for a month after *Y*, whichever month of whichever later period that is, and the whole of a payment booked after
  *Y*'s finalization, which *Y* never saw, whatever month it is assigned to, even a month of *Y* (the statements by value
  date that follow never see a payment received in *Y*'s period).
  What *Y* credited is what its engine credited of **the payments that existed at its `finalized_at`**: a payment booked
  later is no part of it, a Storno booked later does not undo it (a payment that is reversed afterwards and booked again
  is therefore left out once, as *Y* credited it, and the new booking counts: 600,00 € received once are 600,00 € in
  both years together), and a payment reversed before it never counted. A payment that *Y* credited and that is reversed
  afterwards, received in *P*'s period or in *Y*'s, is taken back by *P*: *P* leaves its credit out as a negative paid
  amount, and a payment booked again replaces it as any other payment (counted in *P* when received in *P*'s period,
  caught up whole when received in *Y*'s period, whatever its month), so that both years show what the bank shows: the
  amount once when it is booked again, nothing when it is not. The credit of *Y* is the old rule: the share of the months a payment names that lie in *Y*'s
  period for Hausgeld and reserve shares (a payment of a year without a month spread over the months of that year, a month
  cut by a period boundary split by its days; **rounded once for all payments of an assigned year, month and direction**, as
  *Y* froze it: two payments of 100,01 € for March 2026 with *Y* ending on 14.03.2026 credit 90,33 € in *Y*, not 2 x 45,16 €,
  and 109,69 € in *P*), the whole amount for a levy payment whose month or year lies in *Y*'s period (only a *Y* of
  `m4.10.0` or later had a levy block; an earlier one credited no levy payment), the whole amount by value date for a payment
  without an assigned year. Hausgeld and reserve shares go through the transition before the reserve cover is formed,
  levy payments before `levy_paid`.
  **Nothing is guessed.** What *Y* froze per owner (`inputs.paid_advances`, with the Soll it capped the reserve cover by,
  `inputs.plan_advances`, and `inputs.levy_paid`) is compared with what the payments make of it at its finalization; when
  they differ, the calculation is refused with 422 `weg_previous_year_payments_mismatch` (`field` `paid_advances` or
  `levy_paid`, the owner and the period of *Y*) and the German message asks to correct *Y* and to calculate again. That
  catches a *Y* of an engine that counted differently than modelled, such as an `m4.4.0` statement finalized before
  separately paid reserve shares were credited. An owner *Y* froze no figure for was not on it: it credited him nothing, so
  nothing is left out.
  By hand, *Y* = 2025 finalized 01.02.2026 by `m4.11.0`, *P* = 2026, Hausgeld 600,00 €: assigned to December 2025 and
  received on 05.01.2026, *Y* credited 600,00 € and *P* 0,00 € (without the rule 600,00 € again, 1.200,00 € for 600,00 €
  received); assigned to January 2026 and received on 28.12.2025, *Y* credited 0,00 € and *P* 600,00 € (without the rule
  0,00 € in both years); assigned to August 2026 and received on 28.12.2025 with *P* the first half of 2026, *Y* credited
  0,00 € and *P* 600,00 €, and the half year after *P* nothing; with 400,00 € on 30.12.2025 and 200,00 € on 05.01.2026
  both for December 2025, *Y* credited 600,00 € and *P* 0,00 €; a refund of 100,00 € assigned to December 2025 and received
  on 10.01.2026, *Y* credited −100,00 € and *P* 0,00 €; 600,00 € for December 2025 received on 15.12.2025 and booked
  before *Y* was finalized (*Y* credited 600,00 €) and reversed afterwards: *P* −600,00 €, and when it is booked again
  with the same value date for January 2026, August 2026 or December 2025 again, *P* 0,00 € (the new booking is caught
  up and the credit of the reversed one taken back; without the rule 600,00 €, 1.200,00 € for 600,00 € received, or for
  December 2025 −600,00 € with the new booking left out); 600,00 € for November 2025 received on 20.11.2025 and booked
  only after *Y* was finalized, *Y* credited 0,00 € and *P* 600,00 €, and the statement after *P* 0,00 €. Every other payment is counted as without the rule, and the year
  after *P* has the statement *P* of `m4.16.0` before it, which counted by value date, so nothing is carried over twice.
  A payer who holds no unit in *P* but owned one at another time is credited the reserve shares *P* counts in full
  (`m4.17.0`, #917), whatever the cover of *Y* did: *Y* froze what its cover credited, and what *P* leaves out is the share
  *Y* could count by the assigned month, so a reserve share *Y* counted above the Soll its Hausgeld had left unpaid is
  credited by neither year and stays in the reserve in both (a seller who paid her Soll of 6.000,00 € in full and
  1.000,00 € of reserve share on 10.01.2026 for June 2025, booked before *Y* was finalized: *Y* credited 6.000,00 €, *P*
  0,00 €, the reserve keeps the 1.000,00 €, together the 7.000,00 € the bank received); one booked after *Y*'s
  finalization, which *Y* never saw, is credited in full by *P* (1.000,00 € for 0,00 € of *Y*) and taken out of the
  reserve by the correction of §2.4 (1.000,00 € credited, 0,00 € kept), whether its value date lies in *P* (a
  contribution row) or in *Y* (a late-cash row of *P*: 20.11.2025, 6.000,00 € + 1.000,00 € + 0,00 € = 7.000,00 €); so is
  1.000,00 € received on 20.12.2025 for January 2026, which *Y* could not count and *P* catches up, although the frozen
  ledger of *Y* keeps it. The reserve ledger takes out what *P* credits, not what the payer paid: the correction is the `out` of the
  entries of the payment record, which is built after the transition.
  A reserve share that was reversed after *Y*'s finalization is taken back from such a payer by exactly what *Y* credited
  of it, which is what its cover took of it (`covered_reserve`: the share up to the Soll the Hausgeld left unpaid; nothing,
  a part or the whole of it), not by the share itself. By hand, *Y* = 2025 with Anna's Soll of 6.000,00 €, 1.000,00 € of
  reserve share on 10.06.2025 for June 2025, booked before *Y* was finalized and reversed after it, so the bank keeps
  only her Hausgeld: with 6.000,00 € of Hausgeld *Y* credited 6.000,00 € (the cover took nothing of the share) and *P*
  0,00 €, the frozen ledger of *Y* keeps the 1.000,00 € and the Storno alone takes it out (opening balance 1.000,00 €,
  closing balance 0,00 €); with 5.000,00 € *Y* credited 5.000,00 € + 1.000,00 € and *P* −1.000,00 €; with 5.400,00 € *Y*
  credited 5.400,00 € + 600,00 € and *P* −600,00 €. In the last two the Rücklagenbuch of *P* (opening balance 0,00 € and
  400,00 €) nets to 0,00 € through the Storno (−1.000,00 €) and the row of its take-back (+1.000,00 € and +600,00 €: the
  recomputed cover row up to `m4.18.0`, the pinned row „Rücklagenanteil zurückgenommen“ from `m4.19.0`).
  Credited by both statements plus the reserve is the net of the bank: 6.000,00 €, 5.000,00 € and 5.400,00 €, once.
  Where *Y* credited a reserve share by its cover and the payment was received in *P*'s period (1.000,00 € on 10.01.2026
  for June 2025, Soll 6.000,00 € unpaid), *Y* credited it, *P* credits nothing, and the ledger of *P* keeps the payment
  as a contribution: a year finalized by the assigned month cannot take a payment of the next year out of its own ledger
  (recorded on the findings inbox, #651, the same before #917).
  Limits of the rule: a reserve share whose value date lies in a year that was already finalized when it was booked is
  credited by no statement, as for Hausgeld (#1002), and the ledger of the next year lists it as late cash (up to
  `m4.18.0` the late-cash correction of the reserve ledger knew the owners of the frozen Soll only, so a refund or Storno
  booked into a finalized year in which a statement credited a payer without a unit in full was late cash without a
  recomputed correction; from `m4.19.0` it is the `taken_back` entry of the statement that counts it, with the negated parts of
  the credit and its own row); a payer who holds another unit of the same accounting scope keeps the cap for the reserve share of the unit
  he sold; a buyer of 20.12.2025 (a dated Soll of 0,00, holding the unit) is credited no reserve share paid in that year,
  while one of 01.01.2026 who pays on 28.12.2025 is credited in full, a step at the first day of ownership.
  The payer of a payment is on the roster of *P* whether or not the payer holds a unit in it (Soll 0,00) as long as a
  payment of the payer survives the transition: a payment *Y* credited and *P* leaves out, a payer whose only payment
  it is has nothing to settle and is not named (a seller who paid December's Hausgeld on 05.01.2026 is not on the statement
  of 2026), a caught-up payment, a payment *Y* never saw and a credit that is taken back keep the payer on it. The
  roster reads the figure the statement credits, with the same decision (`reserve_credited_in_full`) and the same Soll
  of *Y* that capped its cover (the payers of the payment record), so a payer the statement credits is always on it; a payer
  credited in full whose reserve share was reversed after *Y*'s finalization stays on it, with 0,00 where its cover
  credited nothing of it. By hand, Anna with Hausgeld 6.000,00 €, the share of 1.000,00 € of 10.06.2025 reversed after
  the finalization and a new share of 1.000,00 € on 15.01.2026: nothing is taken back (the cover took nothing), *P*
  credits her +1.000,00 € and names her, the reserve closes at 0,00 €: 6.000,00 € + 1.000,00 € + 0,00 € = the 7.000,00 €
  of the bank.
  A statement with no previous statement, with one finalized by `m4.12.0` or later, with a superseded one (the correction
  of *Y* is finalized and counts by value date; while it is a draft, *Y* is the standing statement and the transition
  applies, #1067), or with one of another accounting
  scope or property is computed exactly as before. Unknown is not zero: a previous statement of an engine before
  `m4.4.0` (its paid Hausgeld could be typed in) or without an engine version refuses the calculation with 422
  `weg_previous_year_payments_unknown` naming its period; correcting it and calculating again is the way out. Limits: a
  payment received before *Y* is not touched, whether it is booked late or reversed after *Y*'s finalization (a credit of *Y*
  for it is not taken back, and no replacing booking is caught up); correcting *Y* later by the current engine also
  asks for a correction of *P*. The same payment booked after the finalization of a year that was itself computed by
  value date is counted by no statement: that is the open question of #1002, and *P* does not decide it for the years
  after the transition. The payload of *P* freezes the period of *Y* as `inputs.payment_transition.previous_period`
  for **every** statement that follows such a *Y*, whether or not a payment was carried over, and the page and the PDF
  name it in one sentence in the source note; *Y* keeps payload, digest and PDF (ADR-0003). No migration.
  Payments stay with their assigned owner after an ownership change; there is no transfer
  of a predecessor's arrears. Manual coverage entries cannot create paid amounts.
  A successor with only booked payments is included even with no cost or plan lines:
  costs, plan Soll and Spitze remain zero, while net Hausgeld remains their own credit;
  separate reserve payments without plan Soll do not create a credit, except for the payer below. A payer
  outside the period's owners who owned a unit at another time is credited more: the engine lists the owner with plan
  Soll 0,00, Abrechnungsspitze 0,00 and the net Hausgeld plus the net separately paid reserve shares as `paid`
  (`m4.17.0`, #917; before it the Hausgeld alone), so `account_balance = −paid` (page and PDF: „Hausgeld-Soll
  laut Wirtschaftsplan“ 0,00, „Hausgeld gezahlt“ the amount, „Rückstand / Guthaben aus Hausgeld“ its
  negative), with no cost share and no ownership dates, and no line „Zuführung Erhaltungsrücklage (Ihr Anteil)“ for the
  reserve payment (the ledger's correction nets it to 0,00); a levy payment shows as „Sonderumlage
  gezahlt“ against a levy Soll of 0,00. A person who never owned a unit of the scope is listed with Soll 0,00 and the net
  Hausgeld, credited no reserve share: his reserve payment is the owner's line „Zuführung Erhaltungsrücklage (Ihr
  Anteil)“ with the notice „Bitte prüfen Sie die Eigentümerzuordnung“ (an assignment to check, not a credit). The PDF
  source note of an owner who owned a unit at another time, holds none in the period and has no plan Soll says: „Bei einem
  Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte Rücklagenzahlungen voll; kein Hausgeld-Soll
  begrenzt sie.“ instead of the sentence of the cover, and after a year counted by the assigned month „… voll, soweit die
  Abrechnung des vorherigen Zeitraums sie nicht bereits berücksichtigt hat; kein Hausgeld-Soll begrenzt sie.“ (from
  `m4.17.0`, decided from the frozen payload with the same function as the paid Hausgeld; a statement of an earlier
  engine, an owner who holds a unit and a person who never owned one keep the sentence of the cover and their PDF bytes).
- **Displayed account balance:** `account_balance = plan_soll − paid` (positive arrears,
  negative credit). `payment_amount = abrechnungsspitze + account_balance + levy_balance`, so what
  an owner still owes of a levy joins the payment and an unused levy credit leaves it. Since `m4.14.0` the
  `abrechnungsspitze` of the formula is what the owner receives of the Spitzen of the units (the owner's own
  Hausgeld Soll, payments, arrears and levy block are the owner's own, by the owner's time, whatever unit Spitze the
  owner receives). A seller's late payments therefore count in the seller's block only. These are
  informational amounts, not a new fee, claim, resolution or dunning action.
- **Unit results since `m4.14.0` (#899).** The page shows owner summaries until a unit is selected.
  Only the selected unit's block appears above the recipient's Hausgeld figures. The PDF remains unchanged
  and includes every unit whose Spitze the owner receives. Each unit block shows „Einheit 1: Eigentümer am 31.12.2026“ and the rows „Kosten der Einheit
  (Ist)“, „zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)“ (only when not zero), „abzüglich Hausgeld-Soll
  der Einheit laut Wirtschaftsplan“, „abzüglich Sonderumlage-Soll der Einheit“ (only when not zero), „Abrechnungsspitze
  der Einheit (vorläufig)“ and, for a co-owner whose share differs from it, „Ihr Anteil an der Abrechnungsspitze
  (vorläufig)“. The owner's block then shows „Abrechnungsspitze erhalten (vorläufig)“ (the sum of the shares, only for an
  owner who receives one), „Hausgeld-Soll laut Wirtschaftsplan“ (the owner's own), „Hausgeld gezahlt“, „Rückstand /
  Guthaben aus Hausgeld“, the levy rows and „Zahlbetrag“. A former owner has no Spitze row, and a sentence names each
  unit whose owner on the key date is someone else. The Spitze is called provisional (the copy is a proposal; the
  decisions name none) while no resolution is linked to the statement, for every engine version (below).
- **With a linked resolution (#900)** the three Spitze rows read „(beschlossen am 20.04.2027)“ instead of
  „(vorläufig)“, the explanation says the Spitze „ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG)“ instead of
  „vorläufig, solange kein Beschluss verknüpft ist“, and on a statement of an earlier engine the label reads
  „Abrechnungsspitze (beschlossen am 20.04.2027, § 28 Abs. 2 WEG)“ and the sentence „Nur die Abrechnungsspitze ist am
  20.04.2027 beschlossen“ instead of „Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)“ and „Die Abrechnungsspitze ist
  vorläufig, solange kein Beschluss verknüpft ist“ (a statement of an earlier engine without a link: the words
  „beschlossen, § 28 Abs. 2 WEG“ it printed unconditionally before #900 are gone, the layout is the same). The page
  shows a card „Beschluss der Eigentümerversammlung“ on a finalized statement: without
  a link „Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.“ and the one-time choice „Beschluss
  einmalig zuordnen“ among the property's accepted resolutions (date · TOP · wording, as on the special levy page) with
  the button „Beschluss zuordnen“ (only accepted resolutions that are entered in the Beschluss-Sammlung or belong to a
  held meeting are offered); with a link „Die Abrechnungsspitze ist am 20.04.2027 beschlossen.“
- The page and PDF of those earlier engines label the four financial figures “Abrechnungsspitze (vorläufig,
  § 28 Abs. 2 WEG)” (with a link “Abrechnungsspitze (beschlossen am 20.04.2027, § 28 Abs. 2 WEG)”),
  “Hausgeld-Soll laut Wirtschaftsplan”, “Hausgeld gezahlt”, “Rückstand / Guthaben aus Hausgeld”, followed by “Zahlbetrag”. With levy figures in the payload
  the Sonderumlage block “Sonderumlage-Soll”, “Sonderumlage gezahlt” and “Rückstand / Guthaben aus
  Sonderumlage” sits between the Hausgeld rows and the “Zahlbetrag”. They explain the plan
  and booked-payment sources, show the unit and ownership dates within the period,
  and state that only the Spitze is resolved (with a link; without one that it is provisional) and arrears arise from
  the plan.
- Example (#204): costs 6,400.00, plan 7,200.00, paid 6,600.00 → resolved Spitze
  −800.00, arrears +600.00, resulting payment −200.00 (credit to the owner).
- Example (#401): planned costs 7,000.00 plus reserve 6,000.00, with 600/400 MEA,
  produce Hausgeld Soll of 7,800.00/5,200.00. Actual costs of 7,000.00 produce owner
  costs of 4,200.00/2,800.00 plus reserve Soll of 3,600.00/2,400.00: both Spitzen
  are 0.00. The reserve is asset building, not cost consumption.
- Example (#405): plan costs 7,000.00 (Soll 4,200.00 / 2,800.00 at 600/400 MEA), actual costs
  7,000.00 plus a roof repair of 5,000.00 financed by a resolved levy of 5,000.00 (3,000.00 /
  2,000.00, due 01.03.). Costs 7,200.00 / 4,800.00; Spitze 7,200.00 − 4,200.00 − 3,000.00 = 0.00
  and 4,800.00 − 2,800.00 − 2,000.00 = 0.00 (before #405: +3,000.00 / +2,000.00, the owners
  paid the repair twice). A levy of 6,000.00 (3,600.00 / 2,400.00) on the same repair gives
  −600.00 / −400.00. A levy due on 15.01. of the following year is not part of this settlement.
  Engine `m4.10.0` introduced the rule; finalized runs keep their stored figures, digest and PDF.

- **Payment record (`m4.18.0`, #1062, [ADR 0018](adr/0018-frozen-payment-record.md)).** Every draft and finalized
  statement freezes which payments and Stornos it counted as `snapshot_payload.inputs.payment_record`, inside the
  digest: per owner one entry per movement (a payment of the types Hausgeld, Rücklagenanteil or Sonderzahlung, or its
  Storno row) with `owner_profile_id`, `movement_id` (the payment row), `type`, `role`, `cash` (the signed amount counted
  here) and the parts `paid` (into `paid_advances`), `levy` (into `levy_paid`) and `out` (what leaves the reserve for it,
  #1119; the rest of a reserve share is its reserve part). An entry with a cash of zero is not stored, except a `taken_back`
  entry with a non-zero `paid` or `levy` (below), an owner without movements has no entry, and a statement without any stores `[]`. The figures are sums of it, exactly, to the cent: `paid_advances[owner] = Σ paid`,
  `levy_paid[owner] = Σ levy`. One function (`app.engine.payment_record.build_payment_record`) says which payments a
  statement counts, fed by one read of the booked owner payments of the property
  (`WegPaymentYearRepository.payment_record`, a constant number of statements however many owners and payments there
  are); the paid Hausgeld of the statement and of `/paid-advances-derived`, the levy figures, the statement roster
  (`input-owners`, with the owners it names because they paid) and the coverage check that compares the roster with the
  figures read its output, and `backend/tests/test_weg_payment_record_guard.py` fails when one of them derives payments on
  its own again. `m4.18.0` introduced the record without changing an amount, roster or ledger row (it recorded the counting
  of `m4.17.0`; what the placement below changes is stated there), and the reserve ledger kept its own reading until `m4.19.0`
  (below). Roles, with one entry by hand each (Hausgeld 600,00 € unless named):
  `received` (value date in the period: 05.03.2026, cash 600,00, paid 600,00; after a year counted by the assigned
  month what that year left of the payment), `carried` (28.12.2025 for January 2026, which the assigned-month year 2025
  could not count: cash 600,00, paid 600,00), `taken_back` (the Storno row of a payment that year had credited 600,00 and
  that was reversed after its finalization: cash −600,00, paid −600,00; with a reserve share credited in full only what
  its cover took of it), `netted` (a payment and its Storno that the statement would count: two entries, +600,00 and
  −600,00, whenever the Storno was booked, so a pair reversed after the period is `netted` as it nets to nothing today,
  outside the cover of a reserve share) and `rounding` (no movement, `movement_id` null: the cent a month cut by a year
  end leaves when its payments are rounded once for all, −0,01 for two payments of 100,01 € for a month cut after 14 of 31
  days, one entry per owner and type). A separately paid reserve share is `paid` only as far as the Hausgeld left the Soll
  unpaid, distributed over the positive shares in the order value date, booking time, id, each at most its cash:
  Hausgeld 11.500,00 € against a Soll of 12.000,00 € and shares of 600,00 € (10.03.) and 400,00 € (10.09.) give `paid`
  500,00 € and 0,00 € (`paid_advances` 12.000,00 €); for a payer credited in full every share is its own `paid`, with its
  sign. The roster keeps today's rule: without a year counted by the assigned month an owner with a payment that counts
  (not `netted`) belongs to the statement; after it an owner whose payments net to nothing has nothing to settle and a
  payer credited in full whose reserve share was reversed after that year's finalization stays on it even where its cover
  credited nothing of it (no entry, `paid` 0,00). The refusals are unchanged (`weg_previous_year_payments_unknown`,
  `weg_previous_year_payments_mismatch`, now decided by the record function where an amount of an older statement is read,
  see the placement below). The payload of a statement of an older engine has no record and is never rewritten.

- **Placement of a returned payment and of a late booking (#1118, #916, #1002, [ADR 0018](adr/0018-frozen-payment-record.md)).**
  Which statement counts a payment or the Storno of one is decided from what the finalized statements of the reserve
  froze, never from the statements in force when a reader asks. A payment counts in the year of its value date. The Storno
  of a payment that a finalized statement counted (and whose year still counts it) counts in the year of its booking day in
  Europe/Berlin, as `taken_back`, with its whole cash: December payment of 600,00 € credited by 2025 (7.200,00 €), returned on
  10.02.2026 after 2025 was finalized, January and February 2026 paid: the draft 2026 shows 600,00 € (1.200,00 € − 600,00 €),
  the finalized 2025 keeps 7.200,00 €, together 7.800,00 € for 8.400,00 € received and 600,00 € returned. A Storno booked at
  23:30 UTC on 31.12.2025 is booked on 01.01.2026 in Berlin and counts in 2026. A statement of an engine before
  m4.12.0 that froze a roster (m4.4.0 to m4.11.x by the assigned month, just as m4.3.x and before, whose paid figure could be typed in, and
  one of unknown engine version, read as the oldest) credited only the owners of that roster: a payment of an owner it does not list (a
  buyer who holds the unit from 2026) it counted but credited to nobody, so it does not close it (#1164): the payment is carried like one booked after the
  year was finalized, once, by the first later period without a finalized statement, and the year after it, which holds the payments
  of that owner whole, is not left out of by a correction. By hand: Anna pays 600,00 € a month, Bernd holds the unit from 2026 and
  pays 600,00 € with value date 20.12.2025, booked before 2025 was finalized by m4.10.0 with Anna only (7.200,00 €): the draft 2026
  shows 600,00 € for Bernd and the line „Hausgeld, Zahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits
  abgeschlossen): 600,00 €“, 2025 and its corrections keep 0,00 € for him, and the sum over all statements is the bank's 600,00 €. A
  history finalized before this rule (2025 by m4.10.0 without him, 2026 by m4.19.0 under the earlier rule, without his payment) is the
  exception: no standing statement holds the payment, so the draft of the correction of 2025 and the draft of 2027 both show the
  600,00 €; whichever is finalized first keeps it and the other shows 0,00 €, so the sum over all statements is 600,00 € in either order. A
  year after it that was finalized without counting the payment (a transition year of m4.12.0 to m4.17.x, a statement finalized before
  this rule) is passed: the first period after it without a finalized statement carries it, and where a correction of 2025 already
  holds it the cash of the later statement is 0,00 € and nothing is counted twice. So are a refund to such an owner (an outgoing payment,
  −100,00 € named like any late refund), a Rücklagenanteil and a Sonderzahlung of a year with a levy block (m4.10.0 and later); a year
  before m4.10.0 has no levy block and closes every Sonderzahlung of its period, as before. The Storno of such a payment is no
  take-back: it counts where the payment does and the pair nets there (0,00 € for him; the bank kept 600,00 € − 600,00 €). An owner the
  roster names, also with 0,00 €, and a statement that froze no roster credit what they count and close it as before. A prepayment of
  20.12.2025 assigned to January 2026 that 2026 (an assigned-month year whose roster does not name him) counted before 2025 was finalized is
  credited by nobody there, and 2025 counts it by its value date. A payment booked after the root of its year
  was finalized (November 2025 with value date 20.11.2025, booked 01.03.2026 after 2025 was finalized with 6.600,00 €) is
  credited once by the first later period without a finalized statement, `carried`: January and February 2026 paid, the draft
  2026 shows 1.800,00 € (1.200,00 € + 600,00 €), 2025 keeps 6.600,00 € also in its corrections. The correction of a year keeps
  what the year counted (`kept` is a payment whose Storno another standing statement counts: a fact, decided without any amount of that
  statement, so that a correction waits for no statement it needs nothing of; the take-back stays where it was made). A
  payment and its Storno that this statement alone holds are `netted`. The cash of an entry is the signed amount less what
  the standing statements of the other chains of the reserve hold of it; for an older statement the amount is read from its
  record (m4.18.0) or by the rule of its engine over the payments as they stood at its finalization (m4.4.0 to m4.17.x) and
  only for a movement it counts, so that `weg_previous_year_payments_mismatch` and `weg_previous_year_payments_unknown` (messages
  unchanged) name an older statement only where a payment of this statement needs what it froze. A Sonderzahlung booked
  after the root of a year before m4.10.0 (no levy block) was finalized is not carried: the statement that would place it
  refuses with `weg_older_statement_correction_required`, naming that year (and the correction draft of it, `correction_draft_id`,
  where it has one), until a correction of that year counts payment and levy. The reserve ledger reads this placement from
  `m4.19.0` (#1120, below).

- **Parts of an entry (#1119, [ADR 0018](adr/0018-frozen-payment-record.md)).** Every entry freezes `paid`, `levy` and `out`.
  A Hausgeld payment is `paid` at its cash, a Sonderzahlung `levy` at its cash. A *pinned* entry (`kept`, `taken_back`, the Storno
  of a `netted` pair, and a payment this statement holds in part whose Storno takes all of it back) takes the negated sums of
  what the other standing statements of the reserve hold of its unit (the payment and its Storno): a take-back is the mirror
  image of what the credit froze, whatever this statement's own cover would give. The reserve shares that are not pinned share
  what the Hausgeld leaves of the Soll unpaid (`covered_reserve`; the Hausgeld counts what is `paid`, the pinned entries
  included), over the positive shares in the order value date, booking time, id, each at most its cash; what leaves the reserve
  for them (`out`) is `reserve_contribution_correction` (the cover plus the reserve part of the Hausgeld, summed exactly and
  rounded once to the cent, less the planned reserve contribution), each share at most its `paid` and any excess on the last; a
  payer credited in full (#917) has `paid = out = cash` on each share, with its sign. By hand, Soll 12.000,00 €: 2025 Hausgeld
  11.000,00 € and a share of 1.000,00 € (cover 1.000,00 €, `paid` 1.000,00, `out` 1.000,00, 12.000,00 € in all); the share
  is reversed on 10.02.2026; 2026 has Hausgeld 12.000,00 €: its take-back has `paid` −1.000,00 and `out` −1.000,00, so 2026
  shows 11.000,00 € and the finalized 2025 12.000,00 €. With Hausgeld 11.500,00 € and shares of 600,00 € and 400,00 € the cover
  is 500,00 €: `paid` and `out` of the first are 500,00 €, of the second 0,00 €, and the take-back of the first is −500,00 € in
  both; with a plan reserve part of a tenth (Hausgeld 10.800,00 € and a share of 1.200,00 €) the share has `paid` 1.200,00 and
  `out` 1.200,00 + 1.080,00 − 1.200,00 = 1.080,00, and its take-back −1.200,00 and −1.080,00.
  An older statement is read for these sums and never rewritten: a record of m4.18.0 without `out`, the rule of its engine
  for m4.4.0 to m4.17.x. The parts of a pair are those of its credit, what the cover of the year that credits the payment gives
  it, so an older statement's half of a pair is read only as a figure of that credit. It is *readable* for an owner when the
  split its reserve ledger booked for its own period (the rows with `correction` `SPLIT_RESERVE` dated the end of its period,
  the #917 catch-up rows included) is what the rule gives over what it holds of him, and it holds no take-back of a share (the
  Storno of a share in cash, not netted there) beside another share of his: its own rule put the take-back's negative cash
  among his shares, so their pooled cover is a figure of neither. Then a share's `paid` is its frozen `paid` or the cover in
  cover order and its `out` the rule's allocation. An older take-back is read only beside an older credit (both halves older:
  the take-back in cash only, below); beside a credit of this engine (held by the statement that pins, or by one that froze its
  parts) it is unknown, so a correction of the payment's year counts the credit by its own rule and the Storno's year mirrors it
  when it is corrected (2025 by v0.5.0 credits Hausgeld 11.000,00 € and a share of 1.000,00 €, reversed on 10.02.2026; 2026 by
  v0.5.1 holds the Storno beside Hausgeld 12.000,00 € and a share of its own of 1.000,00 €, which its rule covers with nothing
  together: 2025' 12.000,00 €, 2026' 12.000 − 1.000 + 1.000 = 12.000,00 €, in either order of the corrections).
  Otherwise his share parts in it are unknown (v0.4.0 booked no split, an assigned-month record against its value-date ledger):
  a pin that needs them refuses with `weg_older_statement_correction_required` („ihre Rücklagenbuchungen eine Zahlung anders
  aufteilen als ihre Zahlungsübersicht“) naming that statement, and so does a pin that meets a late split row of an older
  ledger that names several payments („sie eine nachträgliche Buchung mehrerer Zahlungen in einem Betrag über die Rücklage
  verrechnet hat“); a unit that the older statement holds nothing of, or only a Hausgeld payment of, has its parts at 0 and
  refuses nothing. A late split row (dated the end of an earlier period) is attributed to the late payments of that owner and
  period its ledger listed; it is part of the `out` of a unit when its statement itself counted a half of the unit whose
  target is its own period (a transition year, which booked it for what it took back), and is not read otherwise (the reserve
  ledger books its counter-entry, below). Only a statement whose record holds entries that all carry an `out` froze its parts and
  is read by its record alone; a record without entries froze nothing and is read like an older statement, through its ledger
  (its late rows, its split). A Storno that an older statement took back in cash only, floored by its cover (the
  pair nets in cash and not in `paid`; both halves held by older statements, the take-back the owner's only share in its
  statement), gets a `taken_back` entry with `cash` 0 and the negated parts in the first period from the Storno's booking day
  whose root does not exist yet or froze its parts (so a further correction of that statement takes it back again): 2025
  credited a share of 1.000,00 €, the transition year 2026 took the Storno back in cash with `paid` 0, so the first statement of
  this engine after it has `paid` −1.000,00 and `out` 0,00. A correction of an older chain whose pin needs a part that cannot be read counts the
  credit of that unit by its own rule (*deferred*: a `kept` payment, or a pair it holds both halves of as one). A take-back is
  never deferred: it refuses like any other statement, naming the older statement it cannot read, which lies in an earlier
  period, so the year of the credit is corrected first (2025 by v0.4.0 credits Hausgeld 11.000,00 € and a share of 1.000,00 €,
  the share is reversed on 10.02.2026, 2026 by v0.5.1 holds the Storno, Hausgeld 10.000,00 € and a share of 400,00 €: the
  correction of 2026 waits for 2025's; 2025' 12.000,00 €, 2026' 10.000 − 1.000 + 400 = 9.400,00 €). While any unit of any
  standing statement is deferred, every statement refuses (R4, `weg_older_statement_correction_required`, „ihr Teil einer stornierten Zahlung noch offen
  ist“) except a correction of a year an older engine finalized, which is never refused by R4. The refusal names, over all deferred
  units, the first by period of the older statements a part cannot be read of (the holder of the other half, a late row of several
  units, a split its ledger booked otherwise); its message asks for a correction of that statement, which is one of those let
  through and then pins against what the deferred one holds. Each such correction replaces an older statement, so the corrections
  end every wait, the earliest older year first where a take-back waits for it (ADR 0018). No finalized payload, digest or PDF
  changes; the parts are frozen from `m4.19.0` on, with the reserve ledger of #1120 (below).

- **The credits a Storno took back, named on the statement (`m4.19.0`, #1121, #916, [ADR 0018](adr/0018-frozen-payment-record.md)).**
  A `taken_back` entry that pins the parts of a unit also freezes which standing statements of the reserve credited it: `credited_by`,
  their ids (bare UUID strings, in period order). They are the other standing statements whose `paid` or `levy` of the payment and its
  Storno, summed, is positive like what all of them hold of the pair together (`Placement.credited_by`, which reads the very parts
  the pin negates): a statement that holds the Storno in cash only with a `paid` of 0,00 (an older engine's take-back of a share), one
  that holds both halves of the pair and nets it, and one that took a part of the credit back credited nothing of it and are not
  named. Only a credit is named: the Storno of a refund (an outgoing payment) gives back what the statement of the refund charged
  the owner, a debit, so what the others hold together is negative and the entry names none as `credited_by` (the line below is for the take-back of
  a credit, a reversed incoming payment, Hausgeld, reserve share or levy; a reversed refund has no such line and no `credited_by`, its
  `charged_by` and its own paragraph are the refund lines below (#1260), and its figures are what they were: Soll 7.200,00 €, 2025 paid 7.200,00 € and refunded 200,00 € on 05.12.2025, so 7.000,00 €, and 2026
  with 600,00 € received and the refund reversed on 11.02.2026 has paid 800,00 € and no line; 2025 charged the owner 200,00 € and
  2026 credits it back).
  The standing statement of a period changes with every correction, so the record freezes the statement that was read and the
  page cannot derive it later; a correction of the credited year afterwards changes nothing of what 2026 froze, and a correction of
  2026 names the standing member of 2025 then. The key exists only on a `taken_back` entry that names one: a record of `m4.18.0` or
  older, a take-back whose pinned `paid` and `levy` are 0,00 and every other role have the entries they had, and so the payload,
  the digest, the page, the API answer and the PDF of such a statement are what they were (a record of `m4.19.0` finalized before
  this key exists on staging only, and has no line). The organization import maps the ids with every other id of the payload.
  Whenever the page, the API or the PDF of the statement is drawn, each such entry is one line under „Zurückgenommene
  Gutschriften“ in the owner's „Hausgeld-Abgleich“ block (`owner_results[].takebacks`; `app.services.weg_takebacks`):
  „Hausgeld, Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am 10.02.2026,
  zurückgenommen 600,00 €“. The type is „Hausgeld“, „Rücklagenanteil“ or „Sonderumlage“; the date is the value date of the
  payment that was reversed; the periods are those of the statements named (two or more: „in den Abrechnungen A und B“, in
  period order; a statement the reader cannot read is left out); „storniert am“ is the Berlin day of the booking of the Storno
  (`booked_at`); the amount is what the entry takes back, its `paid` (for a Sonderzahlung its `levy`), a negative figure of the
  record (the credit taken back) shown as a magnitude, so never with a minus sign. Nothing is recalculated and nothing of the line is frozen but the ids; the payment, its Storno and the finalized
  statements named never change. By hand (Soll 7.200,00 € a year): the Hausgeld of every month of 2025 is paid (7.200,00 €, 2025
  finalized), the payment of 01.12.2025 is reversed on 10.02.2026, and 2026 has received Hausgeld of 1.200,00 €: 2026 shows
  „Hausgeld gezahlt“ 600,00 € and the line above, 2025 shows 7.200,00 € and none. With Soll 12.000,00 €, Hausgeld 11.500,00 € and
  shares of 600,00 € and 400,00 € in 2025 (the cover is 500,00 €) the first share is reversed on 10.02.2026: the line of 2026 says
  „Rücklagenanteil, Zahlung vom 10.09.2025: … zurückgenommen 500,00 €“, what 2025 credited of it, not its cash of 600,00 €. A
  Sonderumlage payment of 1.000,00 € credited by 2025 and reversed in 2026 is the line „Sonderumlage, … zurückgenommen 1.000,00 €“,
  its `levy`. When 2025 credited a share (1.000,00 €) and the transition year 2026 of an older engine took its Storno back in cash
  only (`paid` 0,00), 2027 names 2025 and 1.000,00 € and 2026, which credited nothing of it, shows none. Executable acceptance:
  [weg_storno_takeback.feature](../features/weg_storno_takeback.feature), the column `lines` of `backend/tests/weg_record_rows.py`
  (rows 1, 13, 14s, 15, 16, 24, 28, 29, L01 and C2; the take-back of row 45 in `test_weg_reserve_ledger_record.py`),
  `backend/tests/engine/test_takeback_credited_by.py` and `backend/tests/test_weg_takeback_lines.py`. The release rule of #916 holds:
  no release tag before #1122 (the part that names the payments a statement credits for a closed year), and no WEG statement is
  finalized on staging before that release.

- **The payments a statement credits for a year that was already closed, named on the statement (`m4.19.0`, #1122, #1002, [ADR 0018](adr/0018-frozen-payment-record.md)).**
  A `carried` entry that the late step placed (a payment booked after the statement of its value-date year was finalized, left
  to a later period by that statement's engine, above, or credited by it to nobody, the payment of an owner its assigned-month roster
  does not name (#1164), or held by that statement only in part, the rest being carried: an assigned-month
  statement counts of a payment assigned past its end the months that lie in its period) also freezes the statement that closed the year as `closed_by`, one bare
  UUID string (`Placement.late_root`): the root of the period of the payment's value date, the first finalized statement of that
  period, never a correction of it. So does a `kept` entry of such a payment outside its own period: when a later year holds the
  Storno of the payment, the correction of the year that carried it keeps the payment (role `kept`, the role of the pair wins over
  `carried`), and the key comes again from the late step (`late_root`) and not from the record of the root; a `kept` payment of the
  period itself has none. Of the six roles of an entry only `carried` and `kept` can carry the key: `received` lies in its own
  period, `netted` credits nothing, `taken_back` is a Storno (its line is `credited_by`) and `rounding` has no payment. A correction of the closed year does not count what its root left out either (of a payment the root holds in part it counts what
  the root counted, and its entry names no year), and the page names the
  statement that was closed whichever member of its chain stands now; where the payment passed several statements on the way (a
  prepayment of 20.12.2025 that neither 2025 nor 2026 counted, carried by 2027) it is the one of the year of its value date, 2025.
  The key is written for a credit (an entry with a positive cash) and for a refund booked late (an outgoing payment, cash −200,00 €,
  #1260): the refund counts negative in the statement that carries it, and its entry names the closed statement the same way (a refund
  of 200,00 € dated 05.12.2025 and booked on 10.02.2026 after 2025 was finalized makes the paid Hausgeld of 2026 400,00 €, 600,00 € of
  January less 200,00 €, which is the counting it always had). A pair that is booked late and reversed before the statement is finalized is
  `netted`, not `carried`, and has no line (November payment booked on 01.03.2026 and reversed on 10.03.2026: 2026 shows 1.200,00 €
  and nothing of it). So a record of `m4.18.0` or older (the `carried` entries of #907 included), a `carried` entry of a payment that no
  statement closed (its year had none) and every other role have the entries they had, and the payload, the digest, the page, the
  API answer and the PDF of such a statement are what they were (a record of `m4.19.0` finalized before this key exists on
  staging only, and has no line). The organization import maps the id with every other id of the payload.
  Whenever the page, the API or the PDF of the statement is drawn, each such entry is one line under „Nachträglich gebuchte Zahlungen“
  in the owner's „Hausgeld-Abgleich“ block (`owner_results[].late_bookings`; `app.services.weg_late_bookings`), after the take-backs
  of #1121: „Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €“. The type is
  „Hausgeld“, „Rücklagenanteil“ or „Sonderumlage“; the date is the value date of the payment; the period is that of the statement
  `closed_by` names (read when the statement is drawn, and left out, with its brackets, where the reader cannot read that statement;
  the line stays); the amount is what the statement counts of the payment, the `cash` of the entry, positive for a credit (a refund has its own line, below): all of the payment,
  or, where the closed statement holds it in part, the rest that statement lacks, never the amount of the whole payment (the paragraph
  above the lines is one sentence that says only that what the closed statement does not contain counts once in this one:
  „Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal
  in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.“). For Hausgeld
  and a Sonderumlage that is also what it credits (`paid`, `levy`). A Rücklagenanteil goes into the reserve in full, so its line
  shows its cash whatever its `paid`, the cover that the Hausgeld Soll leaves, credits: with Soll 12.000,00 € and Hausgeld 12.000,00 €
  in 2026 a share of 1.000,00 € (value date 20.11.2025, booked 01.03.2026 after 2025 was finalized with Hausgeld 11.000,00 €) is
  covered by nothing (`paid` 0,00 €) and its line is 1.000,00 €; with Hausgeld 11.500,00 € it covers 500,00 € (`paid` and `out` 500,00 €)
  and its line is 1.000,00 € all the same, while „Hausgeld gezahlt“ is 11.500,00 € + 500,00 €. A line of 0,00 € never appears. Nothing is
  recalculated and nothing of the line is frozen but the id; the payment and the finalized statement never change. By hand (Soll
  7.200,00 € a year): 2025 pays 600,00 € in every month but November (6.600,00 €) and is finalized on 15.02.2026, the November
  payment (value date 20.11.2025) is booked on 01.03.2026, 2026 has received Hausgeld of 1.200,00 € in January and February: 2026
  shows „Hausgeld gezahlt“ 1.800,00 € and the one line „Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits
  abgeschlossen): 600,00 €“, 2025 stays 6.600,00 € in its root and in a correction, and the PDF of 2025 is the one it was; if 2026
  is corrected, 2026' names the same root of 2025, also where the November payment was reversed on 10.02.2027 and 2027 took it back
  (2026' keeps the payment, „Hausgeld gezahlt“ stays 1.800,00 €, 2027 shows −600,00 €). A payment that the closed statement holds in
  part, by hand (row H1, a short fiscal year): 2025 is 01.01. to 30.06.2025 and finalized by `m4.10.0`, a Hausgeld payment of 1.200,00 €
  (value date 15.06.2025) is assigned to the whole year 2025, and the statement counts 6 of the 12 months, 600,00 €; it does not close the
  payment, so the next statement (01.07.2025 to 30.06.2026) carries the other 600,00 € and names 2025: its line is „Hausgeld, Zahlung vom
  15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits abgeschlossen): 600,00 €“, the two statements count 1.200,00 €, the payment
  once, and a correction of 2025 counts the 600,00 € the root counted and names no year. Where a Storno of that payment is held by a later
  year (row H1k), the corrections keep it, the correction of 2025 names no year (its value date lies in its period, on its first or last
  day as well) and the correction of the next statement names 2025. Executable acceptance: [weg_late_booking.feature](../features/weg_late_booking.feature),
  the column `late` of `backend/tests/weg_record_rows.py` (rows 4u-part, 4v, 4v-chain, 4v-kinds, 4v-live, 4v-refund, 4v-seller, 10, 15c, 21, 21c, 21k, 21r, 21s, 21t, 22, 30, 30p, 33, H1, H1b, H1k, L05,
  L07, L08, T1, T1' and U1), `backend/tests/engine/test_late_booking_closed_by.py` and `backend/tests/test_weg_late_booking_lines.py`. The release
  rule of #916 holds: #1118 to #1122 go into one release, and no WEG statement is finalized on staging before that release.

- **Refunds that touch a finalized year, named on the statement (`m4.19.0`, #1260, owner decision on #651, [ADR 0018](adr/0018-frozen-payment-record.md)).**
  A refund is an outgoing payment (Hausgeld, Rücklagenanteil or Sonderumlage) and counts negative, once, in the first statement that is
  not finalized: this counting is unchanged. Two cases got a line, and nothing else changed:
  1. *A refund booked after its year was finalized* is a `carried` entry (or `kept`, in the correction of the year that carried it) with a
     negative cash, and it freezes `closed_by` like a late credit does (above; the key is no longer written only for a positive cash). It is
     one more line under „Nachträglich gebuchte Zahlungen“, in the pattern of the late credits, with „Rückzahlung“ for „Zahlung“ and the
     amount negative, written with the minus sign (U+2212) in the PDF: „Hausgeld, Rückzahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis
     31.12.2025 bereits abgeschlossen): −100,00 EUR“; the page shows „…: 100,00 €“, because the word carries the direction (#1401). The date is the value date of the refund, like the date of a credit,
     so it lies in the closed year; the amount is the `cash` of the entry (a partial refund of 50,00 € is „50,00 €“ on the page, never the amount of
     the payment it refunds). The paragraph above the lines is the one of the late credits. By hand (Soll 7.200,00 €, twelve payments of
     600,00 € in 2025, finalized): a refund of 100,00 € dated 20.12.2025 is booked on 12.03.2026, 2026 has 1.200,00 € received: 2026 shows
     „Hausgeld gezahlt“ 1.100,00 € and the line above, 2025 stays 7.200,00 € and its PDF is the one it was, and 7.200,00 € + 1.100,00 € =
     8.300,00 € = 8.400,00 € received less 100,00 € refunded. A late refund and a late credit of one owner are two lines of one list in the
     order of the record, a refund that is reversed before the statement is finalized nets with its Storno (both `netted`) and has no line.
  2. *A refund that a finalized year charged and that is reversed afterwards* is given back by the Storno in the statement of the year of
     the Storno's Berlin booking day: the `taken_back` entry is positive (the debit given back), and where the other standing statements
     hold a negative `paid` or `levy` of the pair, it freezes their ids, in period order, as `charged_by` (`Placement.charged_by`, the
     mirror of `credited_by`: the others hold a credit when the sum is positive and a debit when it is negative, and a take-back names
     only one of the two). It is one line under its own paragraph „Zurückgenommene Rückzahlungen“, after the credits taken back and
     before the late payments: „Hausgeld, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 100,00 €“ (type,
     value date of the refund, Berlin day of the Storno, the amount the entry gives back, its `paid` or for a Sonderumlage its `levy`),
     under the sentence „Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach
     storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung
     bleibt unverändert.“ The decided line names no statement, so no period is read; the ids are frozen because the standing statement of a
     period changes with corrections and a line may name them later. A refund of a Rücklagenanteil that the cover charged with 0,00 € gives
     back 0,00 €, charged nobody and has no line, and a line of 0,00 € never appears. By hand (Soll 7.200,00 €): 2026 has twelve payments of
     600,00 € and a refund of 100,00 € dated 10.11.2026 (paid Hausgeld 7.100,00 €, finalized); the refund is reversed on 14.02.2027 and
     2027 has received 1.200,00 €: 2027 shows „Hausgeld gezahlt“ 1.300,00 € = 1.200,00 € + 100,00 € and the line above, 2026 stays
     7.100,00 €, and 7.100,00 € + 1.300,00 € = 8.400,00 € = 8.400,00 € received less 100,00 € refunded plus 100,00 € returned.
  The keys are one more key of an entry in `inputs.payment_record`, inside the digest, written by the code that finalizes after this
  change: a record of `m4.19.0` finalized before it (staging only), and every record of `m4.18.0` or older, has a late refund without
  `closed_by` and the Storno of a refund without `charged_by`, so it names none of them, and its payload, digest, page, API answer and PDF
  are what they were. The engine version stays `m4.19.0` (the release rule of #916, above: no release tag carries it yet); the
  organization import maps the ids with every other id of the payload. The lines read the value date of a payment and the booking time of
  a Storno of the organization, never a statement the reader may not see (no period is named). Executable acceptance:
  [weg_refund_lines.feature](../features/weg_refund_lines.feature), the rows 14s, 14c, 21r, 21p, 21q, 21n, 21o and 21kr of
  `backend/tests/weg_record_rows.py` (columns `late` and `refunded`), `backend/tests/engine/test_late_booking_closed_by.py`,
  `backend/tests/engine/test_takeback_credited_by.py`, `backend/tests/test_weg_refund_lines.py`, `backend/tests/test_weg_late_booking_lines.py`
  and the import round trip in `backend/tests/test_organization_import.py`.

- **The reserve ledger from the record (`m4.19.0`, #1120, #916, #1002, [ADR 0018](adr/0018-frozen-payment-record.md)).** The
  Rücklagenbuch of every new statement is computed from its frozen payment record, never from a window of value dates and booking
  times: one pure function (`app.engine.reserve_ledger.record_ledger`) over the record, the standing ledgers of the other periods of
  its reserve (one statement per period, the standing member, [below](#which-statement-stands-for-a-period-of-a-reserve-1067)) and the
  reserve cash `λ`, fed by the same record that gives the paid Hausgeld, the levy figures and the frozen snapshot
  (`ReserveLedgerService.read_with_record`; the statement's engine version is `m4.19.0`, since #466 `m4.19.1`). `λ` is what a movement brings into the
  reserve: a Rücklagenanteil and a withdrawal its signed amount, a Sonderzahlung 0,00 €, a Hausgeld payment the earliest row of a
  finalized ledger that lists it, else its reserve assignment, else its plan share, else it is `UNASSIGNED` and the calculation
  refuses until it is assigned (an assignment of 0,00 € books 0,00 €), a Storno the negated `λ` of its payment. `L` is what the standing
  ledgers of the other periods list of a movement: what another standing ledger lists is never listed again.
  1. *Cash rows.* One row for each movement the record counts (also one with a cash of zero) and for each one a finalized member of
     the statement's own chain listed (continuity: a correction lists again what the statement it replaces listed, and nothing it did
     not): a payment `λ − L`, a Storno `−(L[p] + S[p]) − L[q]` (`p` its payment, `q` the Storno, `S[p]` this ledger's row of `p`). A
     withdrawal is listed by the statement of its value-date period, or by a later one where it was booked after the root of its period
     was finalized, or by a correction whose chain listed it: row `λ − L`. The kind is `CONTRIBUTION` or `WITHDRAWAL` in the period of
     the value date, else `LATE_CASH` with that component and the value date, so a late booking keeps its value date. A Hausgeld
     payment without a reserve part keeps its row of 0,00 € where no other ledger lists it.
  2. *Out rows.* What leaves the reserve for a share is the `out` of its entry (#1119). Per owner the split, the negated sum of
     the `out` of his entries that are not pinned (dated the last day of the period, `correction` `SPLIT_RESERVE`, reason
     „Rücklagenanteil bereits im Hausgeld-Soll enthalten“): a `CONTRIBUTION` row for the entries of the period and a `LATE_CASH` row
     (component `CONTRIBUTION`) for the `carried` ones, beside their late cash, so that the owner's line „Zuführung
     Erhaltungsrücklage (Ihr Anteil)“ and the line of late bookings keep their meaning; per pinned entry one `LATE_CASH` row (component
     `CONTRIBUTION`), the negated `out`, with `correction` `PINNED`, the `movement_id` of the entry and the reason „Rücklagenanteil
     zurückgenommen (Zahlung vom 20.11.2025)“ (the value date of the payment). A payer credited in full (#917) has `out` = `paid` =
     cash on each of his shares (reason of his split row „Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit
     gutgeschrieben“), so he leaves the reserve through the record like everybody else.
  3. *Counter-entries* (owner decisions of 2026-12-03 and 2026-12-06 on #916). A ledger of an older engine books a late split row (dated
     the end of an earlier period) for what a late booking or a Storno changed in the split of that period. A late split row of exactly one
     unit, not anchored (a #907 transition year that counted the unit itself holds it in the unit's `out`), that a pinned or `carried`
     entry of that unit in this statement meets, is countered by the first m4.19.0 statement that holds such an entry, unless a standing
     m4.19.0 ledger of another chain counters it already: a `LATE_CASH` row (component `CONTRIBUTION`), the row negated, dated the end of
     the period the row corrects, `correction` `COUNTER`, `movement_id` the payment of the unit, `row_period_end` the end of the period
     of the statement whose ledger holds the row (each row of each older ledger is countered once), reason „Gegenbuchung der nachträglichen
     Rücklagenbuchung der Abrechnung 01.01.2025 bis 31.12.2025“ (the period the row corrects). The rule is the same for every
     component of the unit (a Rücklagenanteil Storno, a late Rücklagenanteil, a Hausgeld Storno, a late Hausgeld payment) and the user
     does nothing. An m4.19.0 correction of the
     year that holds the row keeps a countered row (`correction` `KEPT`, the row itself) and drops an uncountered one. A late row of several
     units that a `carried` entry meets refuses with R1 („… sie eine nachträgliche Buchung mehrerer Zahlungen in einem Betrag über die
     Rücklage verrechnet hat“) naming the statement that booked it. A `carried` entry whose reserve cash an older ledger listed in its own
     period while its statement does not hold it (an assigned-month record beside its value-date ledger) refuses with R1 (parts, „… ihre
     Rücklagenbuchungen eine Zahlung anders aufteilen als ihre Zahlungsübersicht“) naming that statement where its split cannot be read
     for the owner: that split may have taken the movement out of the reserve already. An owner payment of a period whose standing
     statement is an asset report, booked after the report was finalized, is counted by no payment record; the next ledger lists its
     reserve cash, as it lists a late withdrawal.
  4. *Opening.* `opening_balance` is the opening of the first standing statement of the reserve plus the sum of `closing − opening` of
     the standing statements before this one; `opening_corrections` (a field of the ledger) is that minus the closing of the prior. So a
     correction of an earlier year that was finalized after a later year changes nothing in the later year, and the next year opens with
     the difference (§3.3). `RESERVE_PERIOD_GAP` stays; the closing is computed as before.

  **Refusals.** R2 („eine Zahlung dort doppelt oder gar nicht in der Rücklage steht“, 422 `weg_older_statement_correction_required`)
  where the other standing ledgers list a movement this statement is responsible for other than 0 or `λ` once; where a Storno it counts
  finds its payment listed (its own rows included) other than 0 or `λ` once, or its Storno listed while none lists the payment; where
  another standing older record counts a movement of another period with `λ` ≠ 0 that no standing ledger lists, outside the continuity of
  its own chain; and where a Storno it counts finds its payment held more than once by the other standing statements (outside `[0, s]`: an
  older correction counted again what a later older year had carried, the double listing of PR #1145). It names the older ledger that lists
  the movement last, or the older statement that holds it, and the way out is the correction of that year. R3 („ihr Anfangsbestand nicht zum
  Endbestand des Vorjahres passt“) where two consecutive standing statements of older engines `a` and `b`, `b` the older, do not meet
  and the member of `a`'s chain that stood when `b` was finalized was since replaced by a correction, naming `b`; not where that correction
  was created before `b` was finalized and `b` opened at the closing of the member that stood (row Q3a, decision of 2026-12-03: left as it
  is, `opening_corrections` carries the difference), and never for a gap an m4.19.0 correction left. R3 also names `b`, whatever the
  engines and the periods, where `b`'s opening was typed in (a statement of v0.1.x, `reserve_opening_balance`, told by a payload without
  `reserve_ledger`; since the reserve ledger an opening is the closing of the year before and typed in the first year only,
  `RESERVE_OPENING_IMPORT_ONLY`) and is neither `a`'s closing nor the closing of the member of `a`'s chain that stood when `b` was
  finalized: the sum would show the typed difference as „Anpassung aus Korrekturen früherer Abrechnungen“. The first statement of a
  reserve keeps its typed opening, and so does one that met the year before. R3 is checked before the cash rows, the earliest pair first. A
  refusal names a Vermögensbericht as such („Der Vermögensbericht 01.01.2025 bis 31.12.2025 wurde mit einer älteren Programmversion
  finalisiert.“) and calls a refused Vermögensbericht „Dieser Vermögensbericht“ (the messages for a Jahresabrechnung, R6 and R7 are
  unchanged). **Reliance.** A correction keeps an older member's credit of a movement where another chain relied on it: a standing statement of another period that
  was finalized after that member counted the movement in its own period (or read the member as a transition year and left it out) and
  does not hold all of it itself. A statement that froze a record (`m4.18.0` and later) relies when it holds less than all of the
  movement; until #1120 the test applied to an m4.19.0 statement only, so a further correction of 2025 after a corrected transition year
  dropped a share that v0.5.0 had credited by its assigned month (lines `1161-m418-further-correction-short` and
  `1161-m418-interim-one-year-earlier` on #1120).

  **Removed** from the reserve ledger service: the selection by value-date window and `booked_at > finalized_at`, the consumed set, the
  Storno's read of its original's row, the late-delta loop that recomputed the split of a closed year, the #917 catch-up loop and
  `_reserve_credited_in_full`; assignments, plan share, `UNASSIGNED`, evidence links, overrides, opening imports and planned rows are
  kept. The reserve cash of the Hausgeld payments is asked per plan, not per payment: the plan's cells once and the shares of all its
  payments that are not exactly an instalment in one statement (`ReserveLedgerRepository.hausgeld_shares`), and the plans of the dates of
  a draft without a plan of its own in one more, so one read costs the same with ten payments and with ten thousand. **Asset reports**
  copy the standing WEG statement of their period; a Vermögensbericht of a period without one computes rules 1 to 4 over the record of
  its period, and its line „Erhaltungsrücklage Anfangsbestand“ names an adjustment of the opening as the statement's does (§3.3). **The history:** the ledger reads the standing statements of every period of its reserve, later ones too
  (a whole-property reserve asks the history guard `reserve_history_access` up to the last period, as the record already did; a user who
  may not read one of them gets `RESERVE_NOT_FOUND`). **GoBD:** an older statement is read and never rewritten; the repairs of the ledger are
  the two the owner decided, the take-back of a Storno an older engine missed and the credit of a late booking no older statement credited,
  each with the counter-entry above (the third, of 2026-12-10, credits a payment an older year counted without crediting its owner, §2.4, #1164). The ledger columns of `backend/tests/weg_record_rows.py` and the property test check every
  movement is listed once between the standing ledgers (`exactly_once`: Σ ledger cash = `λ` per movement, withdrawals included; per owner
  Σ booked = Σ `out` of his entries, counter-entries and kept rows are not `out`) and that the split row and the pinned rows are the
  `out` of the entries (`oracle`).

  By hand (one owner holds the whole property, Soll 12.000,00 €, the plan has no reserve part). *Taking a share back* (row 16): 2025
  Hausgeld 11.000,00 € and a share of 1.000,00 € on 20.11.2025 (cover 1.000,00 €, paid 12.000,00 €, ledger +1.000,00 € and −1.000,00 €,
  closing 0,00 €); the share is reversed on 10.02.2026, 2026 Hausgeld 12.000,00 €: 2026 lists the Storno −1.000,00 € and the row
  „Rücklagenanteil zurückgenommen (Zahlung vom 20.11.2025)“ +1.000,00 €, paid 11.000,00 €, closing 0,00 €, together 23.000,00 € for
  the 23.000,00 € of the bank. *The opening* (row Q3a, and the user check): 2025 Hausgeld 11.000,00 € and a share of 1.000,00 €
  (closing 0,00 €), 2026 Hausgeld 12.000,00 € (opens and closes 0,00 €); the plan of 2025 is corrected to a Soll of 11.500,00 € and the
  correction is finalized: paid 11.500,00 €, closing 500,00 €. 2027 (Hausgeld 12.000,00 €) opens at 500,00 € = 0,00 € + 500,00 € + 0,00 €,
  of which `opening_corrections` is +500,00 € (the Rücklagenbuch shows the line „Anpassung aus Korrekturen früherer Abrechnungen“
  +500,00 €), and closes at 500,00 €, while 2026 still shows 0,00 €. With 2025 and 2026 finalized by v0.5.0 instead (older engines),
  the same figures hold where the correction of 2025 was created before 2026 was finalized, so that 2026 opened at the closing of the
  member that stood (row Q3a: no refusal, `opening_corrections` +500,00 €); created after 2026 was finalized (row Q3b), 2027 refuses with
  R3 naming 2026, whose correction then opens at 500,00 €. *A typed opening* (v0.1.x, review round 1 of PR #1182): 2025 Hausgeld
  12.000,00 € and a share of 1.000,00 € (cover 0,00 €, closing 1.000,00 €), 2026 Hausgeld 12.000,00 € and a share of 500,00 €, its
  opening typed at 5.000,00 €, closing 5.500,00 €. Behind the 4.000,00 € between 1.000,00 € and 5.000,00 € stands no booking; 2027 refuses
  with R3 naming 2026 (the Rücklagenbuch, the calculation, the finalization and a Vermögensbericht 2027 alike) instead of opening at
  1.500,00 € with −4.000,00 € as an adjustment. The correction of 2026 opens at 1.000,00 €, lists the share +500,00 € and closes at
  1.500,00 €; 2027 then opens at 1.500,00 € with no adjustment, the 1.000,00 € + 500,00 € of the bank. *Counter-entries* (v0.5.0
  statements): C2, a share
  of 1.000,00 € of 2025 (Hausgeld 11.500,00 €: cover 500,00 €, closing 500,00 €) reversed on 10.02.2026 and not taken back by v0.5.0,
  whose 2026 closes at 0,00 € with a late split row of +500,00 € dated 31.12.2025: 2027 takes the share back (`paid` and `out`
  −500,00 €, the row „Rücklagenanteil zurückgenommen“ +500,00 €) and counters the late row with −500,00 €, opens and closes at 0,00 €,
  paid 11.500,00 € (12.000,00 € + 12.000,00 € + 11.500,00 € = the 35.500,00 € of the bank). L06, a Hausgeld payment of 600,00 € of
  10.12.2025 reversed on 10.02.2026 (2025 closes at 600,00 €, 2026 at 0,00 € with a late split row of −600,00 €): 2027 takes it back
  (`taken_back` −600,00 €, paid 11.400,00 €), counters with +600,00 € and closes at 600,00 €. L07, a Hausgeld payment of 600,00 € of
  15.12.2025 booked on 10.02.2026 (2026 closes at 600,00 € with a late split row of +600,00 €): 2027 carries it (`carried` +600,00 €,
  paid 12.600,00 €), counters with −600,00 €, opens at 600,00 € and closes at 0,00 €. L08, a share of 1.000,00 € of 20.11.2025 booked on
  10.02.2026 (2026 lists it and books a late split row of −1.000,00 € for 2025, closing 0,00 €): 2027 carries it at a cover of 0,00 € (`paid` and
  `out` 0,00 €), counters with +1.000,00 € and closes at 1.000,00 €, together 11.000,00 € + 12.000,00 € + 12.000,00 € + 1.000,00 € = the
  36.000,00 € of the bank. In C2 a correction of 2026 or of 2027 afterwards keeps these figures (continuity: the `KEPT` row and the
  cash rows).

  Executable acceptance: [weg_reserve_ledger_record.feature](../features/weg_reserve_ledger_record.feature) (the user checks: the
  take-back row of 2026 and the opening line of 2027), the ledger columns of `backend/tests/weg_record_rows.py` over the fixtures of
  `backend/tests/weg_older/`, `backend/tests/engine/test_reserve_ledger.py`, `backend/tests/engine/test_payment_pair_reading_grid.py` and
  the property test `backend/tests/test_weg_record_property.py`.

- **An asset report measures the Rücklagenanteile against whole plan years (`m4.19.1`, #466,
  [ADR 0018](adr/0018-frozen-payment-record.md)).** The split rule needs the Soll of a plan of exactly the statement's period, so a
  Vermögensbericht of a part of a year, or of a calendar year over a plan of another year, counted a split payment twice. By hand,
  plan 2025 with Soll 7.800,00 € and planned reserve 3.600,00 €, Hausgeld 4.200,00 € and Rücklagenanteil 3.600,00 € received in
  February: the Vermögensbericht 01.01.–30.06.2025 closed at 5.538,46 € and closes at 3.600,00 €; the one of 01.07.–31.12.2025
  after it opens and closes at 3.600,00 €.
  - Today's ledger (rules 1 to 4 above) is computed first and unchanged. The rule applies to a Vermögensbericht that computes its
    own ledger, with an engine before `m4.20.0`, where the history of the reserve is plain; an annual statement never takes it.
  - For each open plan year (the standing Wirtschaftsplan on each day of this report and of the standing asset reports) a payment
    record of the whole plan year, up to the end of the report, gives what leaves the reserve for each owner's shares (`out`). What
    exceeds the split rows of the period ledgers is one row „Rücklagenanteil bereits im Hausgeld-Soll enthalten“ per owner
    (`SPLIT_RESERVE`, marked `plan_year`), dated the last day of the report. A later report of the year books the change only, and
    opens lower by what the report before it held out.
  - The frozen ledger keeps the balances without these rows and what they hold out per owner (`period_only`). Every reserve history
    (`frozen_ledger`) reads the ledger without them, so a later Jahresabrechnung, correction or report computes from what the
    periods booked. Where its opening then differs from the closing a report printed, `opening_corrections` names the difference
    („Anpassung aus Korrekturen früherer Abrechnungen“): the Jahresabrechnung 2026 after the two reports above opens at
    5.538,46 € with +1.938,46 €.
  - When a report holds money out of its opening, only the displayed „Anfangsbestand“ counts as unchanged. Typing the
    opening before that deduction is a change. A report with a preceding ledger cannot import a different opening.
    Finalization checks the typed opening again against the ledger it will freeze and returns `coverage_stale` if they differ.
  - **A history is plain when all of this holds.** The standing statements of the other periods end before the report, follow each
    other without gap or overlap, and none was finalized after the one that follows it; no member of their chains or of this
    report's chain is older than `m4.19.0`. One standing Wirtschaftsplan covers each open day. Opening a correction draft
    immediately leaves those days without a standing plan because it sets `superseded_by_id` on the previous plan. No version
    of a plan was finalized after the first version of a ledger of its year. Neither this ledger nor a standing one holds a hand
    entry other than the typed opening (which counts as real money), and no Hausgeld reserve part was assigned by hand.
    No unreversed Rücklagenanteil refund or unreversed Rücklagenentnahme has a value date after the first open plan year.
    No owner payment dated on or before the end of a standing Jahresabrechnung was booked after its first version was finalized.
    Correcting the statement after a late booking does not make the history plain again. A reserve that begins inside a plan
    year has neither a typed opening nor an earlier payment of that year. Each payer of a Rücklagenanteil held his units
    through all of the plan year. His planned charges equal the dated instalments, and the plan's due amounts can be followed.
    A missing time counts as not plain. If any condition fails, the report shows today's ledger, even where that counts
    a split payment twice (for example, a unit sold inside the plan year, #492).
  - **Blocks.** A block ledger (`m4.20.0`) names its split by unit, which the rule does not read. The release that activates
    `m4.20.0` has to carry the rule to blocks first; otherwise every report whose period is not a plan year shows the old figure
    again. The test of the example runs on the released engine version and fails on that activation.

  Executable acceptance: [maintenance_reserve_ledger.feature](../features/maintenance_reserve_ledger.feature) (half-year report),
  `backend/tests/test_reserve_plan_year.py` (each condition, the review sequences and the comparison with today's ledger over
  random histories).

### 2.4a Booking the monthly Hausgeld from the finalized plan (#186, #1126)

On a finalized, not superseded plan, "Hausgeld buchen" books the Hausgeld that was paid in one
confirmation instead of one payment form per month. Under the owner decision of 2026-12-01 on #1051 a unit has **one
claim per month and the full amount comes from one of its owners** (§2.4b): the action offers one row per unit and
month and asks who paid. `GET /api/economic-plans/{id}/hausgeld-booking` lists those rows; `POST` on the same path
creates and books the chosen rows (`HAUSGELD_VORSCHUSS`, direction IN, `period_year`, `period_month` and `unit_id` set,
the payer as `owner_profile_id`), all or none.

- **Rows** are read from the Hausgeld account of every unit of the plan (`PaymentService.plan_unit_ids`, the units of
  its frozen `OWNER_ADVANCE` lines with an amount; the plan's Abrechnungskreis decides which they are) by
  `PaymentService.unit_account` over the plan period, one row per month of the unit's Soll. The amount of a row is the
  month's open amount in that account: the unit's Soll of the month less what `credit_to_units` credits to the unit for it
  from booked, not reversed Hausgeld payments (§2.4b); with nothing credited it is the unit's Soll, the sum of the
  largest-remainder installments of its lines, split no further. A month with a zero Soll is not offered. The value date is
  prefilled with the plan's due day of that month (clamped to the last day, without the § 193 BGB shift of the statement's
  due date) and stays editable, like the amount. A row carries `debtor_ids`: the debtors of the month's claim, the owners
  of the unit on its due date (uncorrected ownership rows, #788/#898).
- **Booked months.** A month is `booked` when its open amount is 0,00 or less; it is neither offered nor bookable again
  (409 `HAUSGELD_MONTH_BOOKED`). A month with a smaller credit is offered with its open amount: payments of Bernd (40,00 €)
  and Carla (20,00 €) for March booked per owner before the unit was named are credited by their own Soll (20,00 € and
  20,00 € of Bernd to units 2 and 3, 20,00 € of Carla to unit 2): March of unit 2 (40,00 − 20,00 − 20,00) and of unit 3
  (20,00 − 20,00) are booked, and with Bernd's payment alone unit 2's March is offered with 20,00 €. A Storno is credited
  back to the same unit, so the month is offered again with its open amount, and a month with a Storno and a new booking
  counts as booked by the new booking. A receipt without a complete period repays matching refunds before the oldest eligible claim (§2.4b).
  Its value-date month stays on offer if earlier claims took the whole receipt.
- **Owner change within the year.** The row of a month is the unit's, whoever owns it; its debtors follow the ownership
  history on the due date: the owner on an installment's due date owes it in full (#898), no month is split. Karl until
  15 July, Lena from 16 July, 400.00 a month, due on the 1st: one row of 400,00 € for every month, Karl the debtor of
  January to July (July is due on 01.07.), Lena of August to December (August is due on Monday 03.08.). A change on the
  due date itself gives the month to the buyer, one day later to the seller. A plan that starts or ends inside a month
  moves the due date of its first and last installment into the plan period (§5.3a). A month whose due date falls in a
  gap of the ownership history has `debtor_ids: null` (unknown, not an empty list and not 0,00): the row keeps its amount,
  the page marks it „Eigentümer unbekannt“, and nobody can pay it (the request is refused as below). The offer refuses
  with 422 `hausgeld_ownership_invalid` only where `credit_to_units` must weigh a payment that names no unit by a history
  the frozen lines cannot follow (§2.4b), as the account does.
- **Months with a draft.** A month is shown with `draft: true` (a booked month can carry both flags) when a Hausgeld
  payment received (IN) that is still a draft and was not discarded (`cancelled_at` empty) holds it. **One rule:** a draft
  holds a unit's month only where booking it would count for that month in the unit's account (§2.4b), that is, where its
  payer owes that month for that unit (is one of the month's debtors; `owes_claim` in `engine/unit_account.py`, the one test
  that the account files a credit in the claim's group by, that the request check below refuses a payer by, and that the draft
  hold reads), for a draft that names the unit and for one that names none alike. The month a draft stands for is
  `hausgeld_paid_month`: the month it names when year and month are both filled, else the month of its value date, within
  the plan period. A draft that names a unit holds that unit's month only; a draft that names none holds every unit its payer
  owes in that month (Bernd, who owns units 2 and 3, holds both), and a held month is held for every payer that is chosen:
  Bernd's draft also holds unit 2's month when Carla is the payer (co-owners are one party with one claim). **A draft whose
  payer does not owe the month holds nothing.** Karl owns unit 2 until 30.06.2026, Lena from 01.07.2026: Karl's standing
  order runs on and his 400,00 € of 05.09.2026 are entered under „Zahlungen“ naming unit 2 (the form there preselects the
  only unit a payer ever held). Booked, they are Karl's own position in the account, as §2.4b files them, and settle no month
  of Lena's; so September of unit 2 stays offered to Lena, and booking Karl's draft afterwards leaves September's Ist at
  400,00 € (it shows under Karl as 0,00 € Soll, 400,00 € Ist). The mirror holds the same way: Lena's advance for May, Karl's
  month, holds nothing and Karl's May stays bookable. `POST` refuses a month that a draft holds with 409
  `HAUSGELD_MONTH_DRAFT` until the draft is booked or discarded: the month would otherwise be booked twice once the draft is
  booked. A booked month is refused first (`HAUSGELD_MONTH_BOOKED`). The class guard `tests/test_hausgeld_draft_hold.py`
  walks the draft states (payer: owner of the month, former owner, future owner, co-owner with a share, owner of another
  unit only, owner of two units; the draft names the unit or none; period month and year, none, year only or month only,
  and a period month other than the value-date month), follows every way out the refusal names and asserts that the month
  is paid exactly once, and that a month a draft does not hold is bookable and is not changed by booking that draft.
  **A draft without a month** (either period field missing) holds the value-date month where its payer owes it.
  This guards against booking twice. Once booked, the receipt may settle an earlier claim. For example, a draft of
  600,00 € dated 02.03.2026 holds March, but January takes the full amount if 600,00 € is still due for January.
  The refusal uses the same status and code and explains the choice. „Für Einheit 1 gibt es zum Monat 03/2026 einen Zahlungsentwurf ohne Monat: Er wurde diesem Monat nur nach seiner Wertstellung zugeordnet, weil „Periode Jahr“ und „Periode Monat“ nicht beide ausgefüllt sind. Bei der Buchung gleicht die Zahlung zuerst aus, was der Eigentümer aus Rückzahlungen noch schuldet, und dann die älteste offene Forderung. Öffnen Sie den Entwurf unter „Zahlungen“, tragen Sie über „Bearbeiten“ Monat und Jahr ein und buchen Sie ihn dort, oder verwerfen Sie ihn und buchen Sie den Monat hier.“ The payment page of a draft offers exactly these ways (“Bearbeiten” with the fields “Monat” and “Jahr”
  and “Speichern”, then “Buchen”; “Entwurf verwerfen” or, for a draft bound to a bank transaction where the user may release
  it, “Zuordnung lösen”). A draft that names its month keeps the sentence „Für Einheit 1 gibt es zum Monat 02/2026 bereits einen Zahlungsentwurf. Bitte buchen oder verwerfen Sie ihn unter „Zahlungen“, bevor Sie den Monat hier buchen.“ The offer row and its `draft` flag are the same
  for both; the API carries no flag for a missing month, only this refusal tells them apart. The row on the page therefore says one
  sentence that is true for both and does not promise that booking alone settles the month: „Entwurf unter „Zahlungen“ mit Monat
  buchen oder verwerfen“ (`HausgeldBooking.tsx`). A draft naming another unit, another month or another property, a draft of a payer who does not owe the month, a refund
  (OUT), another payment type and a discarded draft hold nothing; a month without any payment has `draft: false`, not an
  unknown state (#566, part B). `POST` takes the organization-wide financial input lock before it reads that state, so
  two identical requests at the same moment book once (the second answers 409 `HAUSGELD_MONTH_BOOKED`).
- **Request:** one bank account of the plan's property (else 422) and at most 144 rows, each one an offered row of a unit
  (`unit_id`, `period_year`, `period_month`) with the payer (`owner_profile_id`), a positive decimal string amount of at
  most two places and a value date. A unit or month is named once: two rows for the same unit and month, even with two
  payers, are 422 `HAUSGELD_ROW_DUPLICATE`. The payer must be one of the debtors of that month's claim, else 422
  `hausgeld_payer_not_debtor` with „<Name> schuldet das Hausgeld der Einheit <Nummer> für <Monat> nicht.“ (for example „Anna
  Albers schuldet das Hausgeld der Einheit 2 für März 2026 nicht.“); a month of unknown debtors has no payer, so every payer
  is refused. A foreign plan, bank account, unit or payer answers 404, so does a unit of another WEG or outside the plan's
  Abrechnungskreis, like one that does not exist; a unit of the plan's property and Abrechnungskreis that the plan does not
  plan, or a month it does not have, is 422 `HAUSGELD_ROW_NOT_OFFERED`; a plan that is not finalized or is superseded
  answers 409. Each row goes through `PaymentService.create_draft` (with `unit_id`, #1124) and `book`, so account rules,
  accounting scope, audit events and retention are those of a single payment; any refusal rolls back every row.
- **Money.** Every row books exactly the amount entered, as one payment crediting its unit in full (§2.4b, rule 1): nothing
  is split by share, so the payments of a request add up to the amounts entered to the cent and no rounding cent arises
  here. The user may change amount and value date per row; a part payment leaves the rest of the month open to the cent
  (40,00 − 13,37 = 26,63, offered again) and an overpayment books the month.

- Engine `m4.4.0` stores `plan_reserve_soll` beside `plan_soll`, `paid`, `account_balance`
  and `payment_amount` in the existing hashed per-owner result. Migration `0181`
  allows the separate `RESERVE_SOLL` statement line. The API and PDF read frozen values;
  later bookings do not rewrite finalized results. Existing finalized snapshots without
  these fields retain their original PDF path and digest; reads never backfill them.
- Engine `m4.11.0` freezes the planned reserve the engine consumed as `inputs.plan_reserve`
  beside `inputs.plan_advances` (#449): one `{owner_profile_id, plan_reserve_total}` entry per
  owner that has planned reserve, sorted by owner id, money as two-place strings. An owner whose
  planned reserve is 0.00 has no entry, as an owner without Hausgeld Soll has none in
  `inputs.plan_advances`. The key is always present from that version (an empty list is a plan
  without reserve), so a statement's Spitze can be rebuilt from the frozen payload alone: `owner_cost_total + inputs.plan_reserve
  − inputs.plan_advances − Σ inputs.special_levies`, per owner and summed. A payload of an
  older engine has no `inputs.plan_reserve`; that means the value was not frozen, not that it
  was zero. Finalized runs are never rewritten or re-hashed, and no read derives the key from
  the plan or the reserve ledger. `reserve_paid_contributions` is not frozen as an input; its
  values remain recoverable from the frozen ledger's `CONTRIBUTION` rows.
- Engine `m4.12.0` counts the paid Hausgeld, the separately paid reserve shares and the paid
  levy by value date (#904, owner decision on #787, „Zahlungsjahr"). No key or shape of the payload
  changes, only the amounts under `inputs.paid_advances`, `inputs.levy_paid` and the owner results.
  Page and PDF name the basis of a statement of this version „nach Wertstellung" (Hausgeld) and
  „mit Wertstellung im Abrechnungszeitraum" (levy); a payload of an older engine keeps
  „Periodenzuordnung" and its old wording, chosen by the frozen `engine_version`. Drafts follow at their
  next computation, finalized runs are never recalculated. No migration.
- Engine `m4.13.0` moves the per-owner plan Soll to the due-date rule (#898): an installment is owed in
  full by the owner on its due date, nothing is split by days (§2.4a, §5.3a, M6 §2.2). No key or shape of the
  payload changes, only `inputs.plan_advances` and the owner results that follow it (`plan_soll`,
  `abrechnungsspitze`, `account_balance`, `payment_amount`). The version-gated sentences of page and PDF
  read "at least" a version and are unchanged; a statement of `m4.12.0` or earlier keeps its day-split
  figures, digest and PDF bytes, and a draft takes the new rule at its next computation. No migration.
- Engine `m4.16.0` adds the transition rule of §2.4 (#907): the first statement computed by value date after a year
  finalized by the assigned month leaves out what that year credited of the payments received in the statement's
  period and catches up what it could not count of the payments received in that year. A statement that follows such
  a year freezes `inputs.payment_transition.previous_period`, carried over or not; no other payload changes, so the
  digest of every other statement is built as before. Page and PDF of such a statement carry one sentence in the source note. A statement finalized by
  an earlier engine keeps figures, digest and PDF bytes, a draft takes the rule at its next computation. No migration.
- Engine `m4.17.0` credits a separately paid reserve share in full to a payer who holds no unit in the statement's
  period but owned one of the accounting scope at another time (#917, owner decision, option (a) of the issue): a seller
  after the year of the sale, a buyer before his first year, with Soll 0,00 and in the year of the value date (§2.4); the
  reserve ledger takes the credited amount out of the reserve (a correction row, the payment and its correction net to
  0,00; for what the transition rule catches up from a year counted by the assigned month a late-cash row of the period; engine `m4.19.0` books
  the credited amount from the payment record instead, below). A payer who holds a unit keeps the cover, a person who never owned one is credited nothing. No key or shape of
  the payload changes, only `inputs.paid_advances`, the owner results that follow it (`paid`, `account_balance`,
  `payment_amount`), the frozen reserve ledger (`reserve_ledger.entries`, `contributions_total`, `closing_balance`) and the
  notice `reserve_notice` (not frozen for an owner whose contribution nets to 0,00) of such a payer; the PDF source note of
  such an owner has one different sentence. The digest of a statement without a reserve share of such a payer is built as
  before, apart from the engine version. A statement of `m4.16.0` or earlier keeps figures, digest and PDF bytes, a draft
  takes the rule at its next computation. No migration.
- Engine `m4.19.0` computes the reserve ledger of a statement from its payment record (#1120, §2.4, [ADR 0018](adr/0018-frozen-payment-record.md)):
  one listing of every payment over all standing ledgers of the reserve, the `out` of every share (#1119) frozen in each entry of
  `inputs.payment_record`, the counter-entries of the late split rows of older statements, and an opening that is the sum of the standing
  statements before the year. The payload keeps its shape: the rows of `reserve_ledger.entries` gain `movement_id` and the `correction` values
  `PINNED`, `COUNTER` and `KEPT`, `reserve_ledger` gains `opening_corrections`, and the figures that follow (`reserve_ledger.entries`,
  `contributions_total`, `late_cash_total`, `opening_balance`, `closing_balance`, the note of the line `RESERVE_OPENING`) change where a
  Storno or a late booking was booked by the window of the old selection. A statement of `m4.18.0` or earlier keeps figures, digest and PDF bytes,
  a draft takes the rule at its next computation. No migration.

### 2.4b The Hausgeld account of a unit (#1125)

Owner decision of 2026-12-01 on #1051: the co-owners of a unit are one party with **one claim and one account per
unit**; nobody pays a share, every payment is credited to the unit's one claim, and a credit goes back to the account
the payment came from. „Mietkonto“ → „Einheit (Hausgeld)“ reads that account (`GET /api/payments/mietkonto/unit/{unit_id}`,
`PaymentService.unit_account`, engine `engine/unit_account.py`); it replaced the account per owner, a co-owner
having seen half of the unit's Soll and only his own payments. The Fristenmonitor and the payment suggestions
on „Umsätze“ read it too. Nothing is written: the account is a read, no payment is changed, and payments booked per owner
before are credited by the rule below with the per-owner weights they were made for. „Hausgeld buchen“ reads this account
since #1126 (§2.4a) and owner dunning since #1127 (§2.4c); the annual settlement still reads per owner (part E of #1051).

- **Soll of the unit.** The installments of the frozen `OWNER_ADVANCE` lines of the unit, summed per due date, whoever owes
  them (`unit_expected_charges`): a line's annual amount is split into largest-remainder installments, one per month of the
  plan (at most twelve, §5.3a), and the unit's lines are added per month. The due date is the owner Soll's (#898): a plan
  that begins after the due day moves it to its begin. A transfer of the unit changes nobody's amount, only the debtors. Only
  a finalized plan gives a Soll; the special levies of the accounting scope add one `SONDERZAHLUNG` claim per levy (the
  unit's non-superseded allocation rows added up), plan or not.
- **Debtors and groups.** A claim is owed by the owners of the unit on its due date (uncorrected ownership rows, #788); they
  are its *group*. A claim whose due date falls in a gap of the ownership history has unknown debtors, not none: it stays
  open, the page marks it „Eigentümer unbekannt“, no payment settles it, and it counts as overdue. The response adds
  `owners`, the owners of the unit in the period (and of every due date it lists) with their inclusive dates, which the
  page shows as „Eigentümer im Zeitraum: …“.
- **Placing a credit.** Split each payment once within its accounting scope, as described below.
  A Storno mirrors the original. Neither side of a reversed pair affects open amounts.
- Count complete periods first, in order of value date, booking time and id. A payment with a unit
  keeps its booked key. For an unnamed `SONDERZAHLUNG` without a levy weight in its month, use the
  payer's single open levy month on each unit at the value date if there is exactly one. Otherwise
  keep the booked month. This pass sees only earlier payments with complete periods.
- Walk incoming `HAUSGELD_VORSCHUSS` and `SONDERZAHLUNG` shares missing either period field in the same
  order, initially without refunds. Each pays up to the open amount of claims the payer owes that
  are due by the receipt's value date, across both types. Sort by due date, Hausgeld before levy,
  then year and month. This determines unused money and the weights for later payments.
- At the reader's reference date D, settle refunds without a year valued through D in payment order.
  A later refund takes nothing yet. The debtors are the payee's owners' group on the value date,
  otherwise the last group before it, the first after it or the payee alone, in that order. Refunds
  of one type, day and group form one claim. Each uses money of its booked type on this unit only.
  Count the group's assigned surplus once, using every claim on the unit across the scope's plans
  and levies. A month without a claim supplies no surplus. The money stays on its assigned key.
  Then take unused receipts from those debtors, followed by money already used on claims.
  In each step take the refund's own group first, then other groups, earliest money first within
  each category. A receipt can predate the refund or come from another year.
- Walk what remains again in the same claim order. Each part belongs to its claim's period and
  debtor group. A partial-month report includes levy parts only for due dates it covers. Any leftover
  appears once with negative „Offen“ in the payer's group by value date. The page shows yearless
  payments separately. Dunning also uses assigned surplus to cover refunds.
- All readers use this placement at D. Dunning can apply only the surplus on charges it carries.
  For example, March Hausgeld of 400,00 € paid with 450,00 € assigned to March covers a yearless
  Hausgeld refund of 50,00 €. A separate 200,00 € receipt that paid a levy stays on that levy.
  With the plan the refund is settled. Without the plan the levy is still paid, but the refund
  shows 50,00 € open. The account page shows the assigned surplus and refund separately.
- To date payments for interest, repeat the walk and refund allocation at each outgoing payment
  with a period and each eligible yearless refund. On the same day apply the assigned outgoing
  payment first. Include all assigned receipts from the start. An assigned outgoing payment affects
  principal even after D, but moves money in the history on its value date. Place a receipt on its
  value date using that day's result. Later refund moves affect claims the next day. On rows without
  a year, date arrivals on the day of the move. Date departures that day up to the amount arriving,
  or in full when the row has a refund that day. Cancel the rest against the latest arrivals first.
  No payment row or finalized annual statement changes.
- For example, January and February Hausgeld of 100,00 € each fall due on the sixth and are paid
  without a period on the tenth of each month. A yearless refund of 100,00 € on 01.12.2026 leaves
  January paid. February shows +100,00 € on 10.02. and −100,00 € on 02.12. At 31.12. it owes
  100,00 € with 0,57 € interest at 6,27 % for 07.–09.02. and 02.–31.12.
- In the 22 December decision, 400,00 € falls due on 6 March, a 50,00 € refund follows on 10 March
  and a receipt without a period on 18 March pays 50,00 €. At 9 March, March has 350,00 € open.
  At 20 March the refund is paid and March has 400,00 € open.
- For 400,00 € due on 6 December, paid on 10 December without a period, a 50,00 € refund on
  20 December takes nothing at 15 December. At 21 December, December has 50,00 € open from 21 December.
- The unit account, Fristenmonitor, bank suggestion, owner dunning and „Hausgeld buchen“ read this allocation.
  It uses live levy amounts and frozen unit lines across finalized, non-superseded plans in the selected scope.
  For overlapping months the requested plan wins if it covers the month, otherwise only a receipt reaching an open
  competing claim in the initial walk gives `hausgeld_plan_ambiguous`. At issue a dunning draft still overlays its frozen charges for the recheck.

**The one rule that credits a payment to units** (`credit_to_units`; a booked payment of an owner type or a `NACHZAHLUNG`
with an owner gets credits `(unit, amount)` that add up to its signed amount to the cent, or none at all):

1. *Named:* a payment that names a unit (#1124) is credited in full to it.
2. *Storno:* a Storno takes the credits of its original, negated unit for unit and cent for cent; it is never weighed.
3. *Derived*, for a payment without a unit. M is its period year and month, without both the month of its value date. The
   weight of a unit is the payer's own Soll in M on it: for a `SONDERZAHLUNG` his levy due in M, for every other type his Hausgeld
   Soll of M (the owner walk on that unit's lines alone, which includes the planned reserve). The units with a weight above 0,00
   receive the payment, one in full, several by `distribute_amount` over the weights. A `SONDERZAHLUNG` with no levy due in M
   uses the payer's own levies due by the value date, less earlier signed Sonderzahlung credits
   on that unit. Take only positive unit totals. Payments with a period keep the existing split,
   counting every earlier Sonderzahlung with a period. For payments missing either field, subtract
   only earlier credits that identify a levy. An assigned credit must count under a month of one
   of the payer's levies. For an unassigned receipt count only the part placed on a levy in the
   initial walk. Hausgeld, leftovers and yearless refunds have no weight. The split is independent of D.
   Where no unit has a weight (no finalized plan or levy covers M, which is unknown and never 0,00, or the payer owes nothing in
   M and has no open levy), the units he holds on the value date receive it by their MEA, else those he held on the last day he
   held any before it, else those he holds from the first day he holds any after it (a buyer paying ahead). A payer who never
   held a unit of the property gets no credit: the payment stays on „Zahlungen“ and no unit account counts it, neither as an
   amount nor as 0,00.
4. *Rounding,* once: one `distribute_amount` per payment on its signed amount (largest remainder, ADR-0005), the units in the
   order of their ids, so a tie of remainders goes to the earlier unit id; no other step rounds. A unit that would get 0,00 gets
   no credit.
5. *Sign:* a receipt is positive, a refund (OUT) negative, and a refund without a unit is weighed like a receipt of its key.
6. *Refusal:* where a weight needs the owner walk on a unit whose frozen plan lines the corrected ownership history no longer
   fits (#668), the account refuses with `hausgeld_ownership_invalid`; it never guesses a weight. Only a payment without a unit
   of a Hausgeld type needs the walk, so a unit account without such payments reads even a history with a gap. Several units
   with no MEA to weigh a payment by refuse with `unit_mea_missing`.

Worked from the domain (the example of #1051: unit 2 belongs to Bernd and Carla, 50 : 50, MEA 400, and owes 40,00 EUR a
month; unit 3, the Stellplatz, to Bernd alone, MEA 200, 20,00 EUR a month; the plan lines are per owner, so Bernd's own Soll is
20,00 EUR on each unit and Carla's 20,00 EUR on unit 2). Levy examples assume other due Hausgeld is paid.

| Payment | Credits |
|---|---|
| Bernd 40,00 EUR for March, no unit | 20,00 / 20,00 EUR (unit 2 / unit 3); Carla's 20,00 EUR go to unit 2, so unit 2 March is settled (20,00 + 20,00) |
| Bernd 40,00 EUR for March naming unit 2 | 40,00 EUR on unit 2; Carla's further 40,00 EUR naming unit 2 make March a credit of −40,00 EUR |
| Bernd 60,00 EUR for March, no unit | 30,00 / 30,00 EUR (the weight is the Soll, not the amount); with nothing from Carla unit 2 stays open 10,00 EUR and unit 3 is a credit of −10,00 EUR |
| Bernd 400,00 EUR Sonderzahlung for June, levy 200,00 EUR per unit | 200,00 / 200,00 EUR |
| the same 400,00 EUR on 15.07.2026, no period | 200,00 / 200,00 EUR (the levy of 01.06. is still open), counted under that levy: with Carla's 200,00 EUR both units' levies are settled (unit 2 400,00 of 400,00, unit 3 200,00 of 200,00) |
| a further 400,00 EUR on 15.08.2026, no levy open | 266,67 / 133,33 EUR (MEA 400 : 200), each a credit position of its own in the payer's group; the settled levies stay settled |
| Bernd 500,00 EUR on 15.07.2026, no period, open weight 200 : 200 | 250,00 EUR each. Unit 3 shows Ist 200,00 EUR on its levy and a separate credit of 50,00 EUR |
| Two levies of 200,00 EUR on 01.06. and 20.06.2026, receipts of 200,00 EUR on 25.07. and 15.08. | The first settles 01.06., the second settles 20.06. |
| (a) Bernd alone, two levies of 200,00 EUR due 01.06. and 01.07.2026, receipt of 400,00 EUR on 15.07. without a period | Each shows Ist 200,00 EUR and Offen 0,00 EUR. Neither is overdue or dunnable |
| (b) As above, 500,00 EUR | Both settled, one credit with Offen −100,00 EUR |
| (c) As above, 150,00 EUR | June still owes 50,00 EUR and July 200,00 EUR |
| (d) Hausgeld of 40,00 EUR each for March and April, two receipts of 40,00 EUR on 10.04., one naming March | The named receipt pays March, the other April, in either booking order |
| (e) Reverse (a) | Both levies reopen at 200,00 EUR each |
| (f) Hausgeld of 40,00 EUR due 01.06., levy of 200,00 EUR due 15.06., receipt of 100,00 EUR on 20.06. | Hausgeld settled, levy Ist 60,00 EUR and Offen 140,00 EUR |
| (g) Levy of 200,00 EUR due 01.12.2026 paid on 05.01.2027 without a period | December shows Offen 0,00 EUR, no row in 2027 |
| Bernd 30,00 EUR Rücklagenanteil for March | 15,00 / 15,00 EUR, each a credit under its own type |
| refund of 40,00 EUR for March (OUT) | −20,00 / −20,00 EUR |
| 1.234,57 EUR over own Soll 1.000,00 and 333,33 EUR | 925,93 / 308,64 EUR (exact 925,9298… and 308,6401…) |
| Bernd 40,00 EUR for January 2027, no plan | 26,67 / 13,33 EUR by MEA; the view shows no Hausgeld-Soll for 2027 |
| Bernd's half of unit 2 passes to Carla and unit 3 to Dora on 01.07.2026; Bernd 60,00 EUR on 15.08., no unit, no period | 40,00 / 20,00 EUR by MEA, each a credit of the January to June group of its unit; unit 2 July stays open 40,00 EUR, owed by Carla alone |

The route answers 404 for a unit of another organization and for one outside the selected accounting scope; a read without
an accounting scope of a property whose finance is classified into scopes is refused with 409 (the message asks for an Abrechnungskreis), because only a scope says which payments and levies are the unit's. A payment of another WEG never
counts here (it belongs to another property); in one WEG with two accounting scopes the account reads the plan and the levies
of the selected one.

### 2.4c Owner dunning per unit (#1127)

Owner decisions of 2026-12-01 and 2026-12-03 on #1051: the co-owners of a unit are one party with one claim, and there
is no notice per co-owner. An owner notice is therefore made **for a unit**, demands the unit's overdue months in full and
goes to all its owners together. `POST /api/dunning/owner` takes the `unit_id` of the unit instead of the id of one owner (revision 0230,
`dunning_notice.unit_id`); `DunningOut` gains `unit_id` and `addressee` („Bernd Brandt und Carla Brandt“: the owners' names as
the letter writes them, frozen once the notice is issued, read live for a draft; `null` for a tenant notice and for a notice
made per owner before). `DunningService.create_dunning_for_unit` is the one creation path of an owner notice; nothing else of the
request body changed. Example (the WEG of #1051): unit 2 of Bernd Brandt and Carla Brandt, Hausgeld 40,00 EUR a month, Bernd paid March
naming unit 2, nobody paid January and February. The notice for 01.01.–31.03.2026 as of 15.04.2026 demands January and
February, 40,00 EUR each, principal 80,00 EUR, addressed to „Bernd Brandt und Carla Brandt“; March is not in it. Before, Carla
alone could be dunned 20,00 EUR a month although Bernd had paid the unit's full 40,00 EUR.

- **Principal.** The open amount of each overdue item of the unit, in full, from `PaymentService.unit_account` (§2.4b, with the
  payment dates that interest needs). A credit of the owners (a negative open amount) is not dunned. The fee is the one the owners
  of the WEG resolved for the level (#1054), carried **once per notice** however many owners it names; interest runs on the
  unit's principal.
- **One group per notice.** A notice covers the overdue items of one group of debtors, the owners of the unit on the items' due
  days (#788). Items of different groups refuse creation with 422 `dunning_unit_owners_changed` („Im gewählten Zeitraum
  wechselten die Eigentümer der Einheit 2 am 01.07.2026. Bitte wählen Sie einen Zeitraum davor oder danach.“), an item whose
  owners are unknown (a due day in a gap of the ownership history) with 422 `dunning_unit_owners_unknown` („Für 03/2026 sind die
  Eigentümer der Einheit 2 nicht bekannt.“). Nothing is left out silently; the user chooses another period (Karl until June and
  Lena from July: one notice for January to June, one for July to December). At issue the same checks run again and refuse with
  409 and the same sentences.
- **Level per unit and item.** The count of an item is the number of issued, not discarded notices of the unit that named it
  (`item_key`, [escalation levels](m6-zahlungen-mietkonto.md#escalation-levels-m7)), plus the notices made per owner before: for each debtor of the item the number of his issued legacy
  notices of the property that named the item, and of these numbers the **highest**, never their sum. Bernd and Carla were each
  reminded once for January: the first unit notice for January is level 2, „1. Mahnung“, with the level-2 fee, not level 3.
  The level is capped at 3. Each levy counts separately even on the same due date. Older rows without
  a levy id count for every levy due that day, or that month if the due date is absent.
- **Issue.** The unit's account is read again, and a draft whose paid amounts moved is refused with 409
  `dunning_principal_changed` (#1065): a payment by **any** owner of the group refuses the issue of a draft that it settles.
  `dunning_hausgeld_moved` compares the unit's Hausgeld Soll. `dunning_levy_moved` compares its whole
  Soll for each named levy. An older row without an id compares the day's total first. If that still
  matches but several levies share the day, issue fails with `dunning_item_missing`. A draft made per owner before this change (it has
  no unit) is refused at issue with 409 `dunning_owner_draft_per_owner` („Dieser Entwurf mahnt einen Eigentümer statt der
  Einheit. Bitte verwerfen Sie ihn und legen Sie die Mahnung für die Einheit neu an.“) and can be discarded as before. Issued
  notices made per owner stay as they were issued (immutable) and keep counting for the level as above; no row is migrated.
- **Addressees.** Issuing freezes the owners' names, their owner ids (`frozen_display_names`, key `owner_profile_ids`, which the
  database reads for access, erasure and retention, never `ownership_history`, whose rows can be corrected after issue), their
  postal addresses and the unit label. The PDF names all owners in the salutation.
- **One letter per postal address (#1134, part K).** Owners at different postal addresses get one notice, not one per owner
  (owner decision of 2026-12-06 on #1051): its one PDF holds one copy of the letter for each distinct postal address, each on a
  page of its own. A copy is addressed („An“) to the owners who live at its address and shows only that address, and every copy
  names all owners in the salutation („Sehr geehrte/r Bernd Brandt und Carla Brandt,“). Every copy states the same level, dates,
  items, principal, fee, interest and total: the notice is one row, so the level counts once and the fee is held once, never
  once per copy. Addresses count as equal when they read the same apart from spacing and case. An owner without a stored address
  is an address of his own: he gets a copy addressed by name alone, never the address of another owner, and two owners
  without an address get two copies. The copies are frozen at issue with the notice (`frozen_display_names`, key
  `address_copies`: for each copy the owner ids, the names and the address; a notice whose owners share one address keeps the
  single `person_address` and has no such key), so a later change of an address never rewrites an issued notice; no column and no
  revision is needed. The PDF of a notice that has no copies renders as before. Mailing an issued unit notice offers every
  frozen owner as a recipient; the PDF that goes to an owner holds only the copy of the address he lives at (with the salutation
  naming all owners), never the address of a co-owner. The download from the notice page holds all copies.
- **Access.** A user may read, prepare, issue, cancel, export or mail a unit notice only with the access that the owner rule gives
  for **every** owner the notice concerns (the frozen owners once issued, the owners of the unit on the items' due days for a
  draft), never for one of them. A unit notice of a property with classified finance needs a scope context like an owner notice of
  a bound property; one of an unclassified property is legacy-clear. Organization export and import carry `unit_id` and apply
  the same rules.
- **Frozen owners (#1210, revision 0231).** The database holds the service to what it freezes: the trigger
  `dunning_unit_frozen_owners` refuses the issue of a unit notice (the `UPDATE` that turns a draft into an issued notice) whose
  `owner_profile_ids` are not exactly the owners of its unit on the due days of its items, each once, in any order. It asks
  `dunning_notice_owner_ids` for a draft, so the day rule is the service's: the due day of an item is its due date, else the first of
  its month; the owners of a day are the uncorrected ownership rows holding it (`valid_from` inclusive, `valid_to` exclusive);
  several days give the owners of all of them; a day without an owner, or no item, gives no owner and refuses every list. One of two
  owners, an extra or unknown id, an owner of another unit or of another organization, and an owner named twice are refused with
  SQLSTATE 23514 and the constraint name `dunning_unit_frozen_owners`. A notice inserted already issued is a restored original
  (the organization import; the service never does it): a correction of the ownership history after the issue must not make it
  unrestorable, so it is refused only for an owner named twice. Drafts, owner notices of one owner and tenant notices are not touched,
  and an issued notice never meets the rule again. A session without an organization setting (a role outside row security) is
  outside it, as it is outside `authorize_dunning_write`. Notices issued before the revision are neither examined nor changed.
- **Form.** On **Mahnungen** → „+ Neue Mahnung“ with „Empfängertyp *“ „Eigentümer“ the form asks for „WEG-Objekt *“ and then
  „Einheit *“ (formerly „Eigentümer *“): the units of the chosen property as „Einheit 2“ (with „ · <Lage>“ where the unit has a
  location), disabled until a property is chosen. The form offers no way to choose a single owner. The list and the notice page
  show the addressee where they showed the owner; tenant notices and notices made per owner before are shown as before.

### 2.5 Lifecycle, Snapshot, Correction — Identical to M3

`draft → finalize → finalized` (immutable, ADR-0003). Correction = new `WEG_JAHRESABRECHNUNG` run (`superseded_by_id`). `finalize` is **a single atomic transaction** (final engine calculation → freeze expected advance payments → `snapshot_payload` → `snapshot_sha256` → (re)write `settlement_line` → `status='finalized'`/`finalized_at/by` → `audit_event`). This is the **same** `SettlementService.finalize` structure as in M3, only with the WEG compute. Determinism/hash stability as in M3 (ADR-0005).

---

## 3. Maintenance Reserve — Contribution Is Not a Cost Allocation; Disclose Development

### 3.1 Principle: Asset Building, Not Consumption

The **contribution** to the maintenance reserve (formerly "Instandhaltungsrücklage") is **not a management/cost item** but a **saving of common assets**. It is **owner-only** (tenants never bear it — `tenant_apportionability_default='NICHT_UMLAGEFAEHIG'` is seeded for `ERHALTUNGSRUECKLAGE`) and is disclosed **separately** in the annual settlement. It must **not** flow into the "proportional actual costs" sum that enters the settlement balance — otherwise asset building would be counted as consumed costs (domain error).

> **Model consequence:** A `cost_entry` of category `ERHALTUNGSRUECKLAGE` (`reserve_relevant=True`) is treated by the WEG engine **as a reserve contribution** (dedicated `RESERVE_CONTRIBUTION` line), not as `COST`. The distribution to the owners still follows the key (usually MEA), so that each owner sees their contribution share — but it counts into a **different** sum.

### 3.2 New `line_type` Values (Additive CHECK Extension on `settlement_line`)

Migration `0012` extends the `line_type` CHECK additively (old values remain valid):

| new `line_type` | Meaning |
| --- | --- |
| `OWNER_COST_TOTAL` | Sum of the owner's proportional actual costs (allocable + non-allocable, **excluding** reserve) — the minuend of the balance. |
| `PLAN_ADVANCE` | Owner's expected advance payment per economic plan — the subtrahend of the balance. |
| `ABRECHNUNGSSPITZE` | `OWNER_COST_TOTAL + plan_reserve_soll − PLAN_ADVANCE` — the resolution-relevant additional payment/credit. |
| `RESERVE_CONTRIBUTION` | Owner's contribution share to the maintenance reserve (separate). |
| `RESERVE_OPENING` | Opening balance of the reserve (property-wide, holdings line). |
| `RESERVE_WITHDRAWAL` | Withdrawal from the reserve during the year (property-wide). |
| `RESERVE_CLOSING` | Closing balance of the reserve (property-wide). |

Existing `COST`/`ADVANCE_PAYMENT`/`BALANCE`/`SUBTOTAL` remain for operating costs (M3) and for subtotals. **No change** to M3 behavior (operating costs do not use the new types).

### 3.3 Reserve Development (Opening Balance → Contribution → Withdrawal → Closing Balance)

The annual settlement (and the asset report, §6) disclose the **development** of the maintenance reserve — a hard consistency invariant:

```
closing balance = opening balance + Σ contributions − Σ withdrawals
```

- **Opening balance** (`RESERVE_OPENING`): reserve balance at the start of the period. **[§18/domain F4-4]** Data source: manually captured key-date value (M4) or closing balance of the prior-year settlement (once prior-year runs exist). In M4 captured **manually** on the run, until M6 makes bank account balances real. Superseded by the reserve ledger (#36); since engine `m4.19.0` (#1120) the opening balance of a Jahresabrechnung is computed from the standing statements of the reserve (below).
- **Σ contributions**: sum of all `ERHALTUNGSRUECKLAGE` `cost_entry`s in the period (= Σ `RESERVE_CONTRIBUTION` across all owners).
- **Σ withdrawals**: withdrawals from the reserve (e.g., to finance a repair). **[§18/domain F4-5]** In M4 captured **manually** (there is no booking logic yet that automatically marks a repair `cost_entry` as a reserve withdrawal). Provisional: manual withdrawal entry on the run; domain clarification of the link between withdrawal and financed measure before production.
- **Closing balance** (`RESERVE_CLOSING`): computed; the engine **checks** the invariant and escalates on inconsistency (fail-loud, no silent netting).
- **Since engine `m4.19.0` (#1120) the opening balance of a Jahresabrechnung is the sum of the standing statements of the reserve before it**, not the closing of the year before alone: the opening of the first standing statement plus Σ (`closing − opening`) of the standing statements before this one. `opening_corrections`, a field of the ledger (`reserve_ledger.opening_corrections`, 0,00 where nothing was corrected), is that opening minus the closing of the prior. A correction of an earlier year that is finalized after the year before changes nothing in the year before, so the next year opens with the difference: 2025 closes at 0,00 €, 2026 opens and closes at 0,00 €, the finalized correction of 2025 closes at 500,00 €, and 2027 opens at 500,00 € (`opening_corrections` +500,00 €) and shows it as the line „Anpassung aus Korrekturen früherer Abrechnungen“ in its Rücklagenbuch; 2026 keeps 0,00 €. The statement shows the sum in the line `RESERVE_OPENING` („Erhaltungsrücklage Anfangsbestand“), whose note then reads „Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €“ (with the sign of the amount), and so does the same line of a Vermögensbericht (page and PDF) whose ledger holds the adjustment; a line type of its own would need a migration of the CHECK constraint of 3.2, which no change of this engine makes, and no note is added where the adjustment is 0,00 €. The closing is computed as before (`opening + contributions − withdrawals + overrides + late cash`), and a gap before the year still answers `RESERVE_PERIOD_GAP`. The rows between them are those of §2.4 („The reserve ledger from the record“): the payment rows `CONTRIBUTION` and `WITHDRAWAL` by value date, `LATE_CASH` rows (with `component`) for a movement outside the period, a late booking listed by value date, the take-back, the counter-entries and the kept rows, the split rows `correction` `SPLIT_RESERVE`, `PLANNED` rows that are no cash, `OVERRIDE` rows of the manager and `UNASSIGNED` rows that block computation.

The reserve is **owner-only**: it appears exclusively in WEG/owner documents, never in the tenant operating cost statement.

> **[§18/domain F4-6] Interest / multiple reserves.** Some WEGs maintain several reserves or interest-bearing accounts. M4 MVP: **one** maintenance reserve (`reserve_relevant`), no interest posting. Extension later; recorded here, not guessed away.

---

## 4. Owner Distribution — MEA Primary, Category-Specific Keys, Day-Accurate, Co-Ownership

### 4.1 MEA as the Primary Key

WEG costs are in principle distributed by **co-ownership share (MEA)** (§ 16 II WEG). The data source is `unit.mea` (weight per unit) or, for co-ownership, `ownership_history.mea_share` (split of the unit's MEA among several fractional owners, §4.3). This is exactly the `MEA` key that the M3 engine already implements (`_unit_weight(unit, "MEA")` = `unit.mea`).

### 4.2 Category-Specific Keys (`cost_entry.owner_distribution_key`)

The WEG can set a **different** key than MEA for individual cost categories **by resolution/declaration of division** (Teilungserklärung) (§ 16 II 2 WEG permits deviating distribution). The model already carries this: **`cost_entry.owner_distribution_key`** (per item) and `cost_category.owner_distribution_key_default` (default per category, mostly `MEA`, for consumption costs `VERBRAUCH`/`EXTERNE_ABRECHNUNG` — seeded). For the WEG settlement, M4 uses the **`owner_distribution_key`** (analogous to M3, which uses `tenant_distribution_key`). The same key vocabulary (`MEA`, `WOHNFLAECHE`, `BEHEIZTE_FLAECHE`, `EINHEIT`, `PERSONENZAHL`, `VERBRAUCH`, `EXTERNE_ABRECHNUNG`, `MANUELLER_BETRAG`) — **the engine can already do all of them.**

### 4.3 Day-Accurate Owner Change + Co-Ownership

- **Owner change within the year** (sale): until engine `m4.13.0` day-accurate via `ownership_history` (ADR-0004): the seller bore their days, the buyer theirs (the **mirrored** tenant-change logic from M3 §3, the same `time_factor`/cover math over `OwnerPeriodInput`). **Since `m4.14.0` (#899) nothing is split by days:** the costs are distributed over the **units** only, and the unit's costs and its Abrechnungsspitze belong to the owners of the unit on the **key date**, the last day of the settlement period (§2.1); once the accepted resolution is linked, the Abrechnungsspitze belongs to the owners of the unit on the day of the resolution instead (#901, §2.2). The seller keeps their own Hausgeld block (§2.4), the Hausgeld Soll of their time, payments and levy, but no cost and no Spitze of the unit; with two changes in a year only the last owner receives the Spitze. The Hausgeld Soll of the owners follows the due date (#898, §5.3a). **[DECISION E4-4, §4.6]** whether, on an owner change during the year, **one** run per owner period or **one** run with both addressee lines arises (analogous to M3-E3-3).
- **Co-ownership (several `owner_profile`s per unit simultaneously):** `ownership_history` allows several simultaneous owners per unit with `mea_share` (model comment confirms: "Multiple co-owners per unit at the same time ARE allowed"). The MEA share of the **unit** is first used as the weight in the property-wide distribution; the unit's share is then **further distributed by `mea_share`** among the fractional owners (second, exact stage, then largest remainder). This is the **one** additional stage compared to M3 (which could ignore fractional ownership for the tenant operating costs, M3 §2.2).

> **[§18/domain F4-7] `mea_share` sum.** The model does **not** strictly enforce that `Σ mea_share` per unit/point in time is 1 or 100 (soft validation, co-owners are entered one by one). The settlement therefore reads the shares as **ratios** and **refuses** a unit whose active shares add up to neither 1 nor 100 (owner decision of 2026-11-14, #404, §4.3.3).

### 4.3.1 Operating Flow Since Phase 2 (T26)

In the unit, "Eigentum beenden" (end ownership) ends the selected open history row.
`PATCH /api/ownership/{id}` accepts only `valid_to` as the inclusive last day; internally
the upper bound stays exclusive. The follow-up entry receives the next day and the previous
MEA share, but no automatically selected owner. Only its deliberate selection and saving
creates a new row. The write role, existing prepare/source permissions, and the
financial-input lock apply; co-ownership is not banned across the board. Historical master
data and booked payments are not overwritten, finalized settlements remain frozen.

**Typing a share (#1037).** `POST /api/ownership` and the correction read the typed „MEA-Anteil“ in the
form's German notation: a decimal comma (`0,5`, `12,125`) or the decimal dot of the API (`30.0`,
`0.333`, `300.000000`), at most six decimals once rounded. A dot that can be a German thousands dot is
**refused, never guessed**: one to three digits before it (the first not a zero), exactly three after it and no
comma, so `1.000`, `12.500` and `999.999` answer 422 with a German sentence that offers both readings of the
typed text, each derived from it („Schreiben Sie 12125, wenn der Punkt ein Tausenderpunkt ist, oder 12,125 mit
Dezimalkomma, wenn er ein Dezimalpunkt ist.“ for `12.125`; `ownership_share` when an owner is assigned,
`ownership_correction_share` when an entry is corrected;
nothing is stored), because `1.000` read as a decimal would store 1 instead of one thousand. The six
decimals the API returns (`12.125000`) are no thousands dot and still round-trip. `1,000` (a comma, then three
digits) stays a decimal comma and means 1. The dialog „Eintrag korrigieren“ pre-fills the stored share with the
decimal comma (`12,125`, never `12.125`), so its own pre-fill is not refused. Shares stored before this
change are not rewritten.

**Typing a unit's MEA (#1058).** `POST /api/units` and `PUT /api/units/{id}` read the typed MEA as a whole number
written in ASCII digits; surrounding spaces are trimmed. A text that looks like a German thousands notation (one to
three digits, the first not a zero, then one or more groups of a dot and exactly three digits: `1.000`, `10.000`,
`1.000.000`) is **refused, never guessed**: 422 `unit_mea_thousands_dot` with a German sentence that names the number
without dots („Der MEA-Anteil „1.000“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl ohne Punkt: 1000.“), because
`1.000` read as a decimal would store 1 instead of one thousand. Every other text that is not plain digits (a comma,
any other dot, a sign, an exponent, an underscore, other digits, an inner space, an empty text) answers 422
`MEA_MUST_BE_INTEGER`. The pattern is the one the ownership share above reads (`app/core/mea_notation.py`); only the
wording differs, because a whole number has no decimal reading to offer. The API lists a stored MEA with six decimals
(`250.000000`), which is no typed MEA any more, so the unit form opens it as the whole number (`250`). The CSV master
import has no MEA column, so no import row carries a MEA. MEA values stored before this change are not rewritten.

**Correcting a mistaken row (#668).** A „MEA-Anteil“ or start date typed wrongly cannot be
repaired by ending the row, so „Korrigieren“ replaces it: `POST /api/ownership/{id}/correction`
takes the corrected `valid_from` and `mea_share` (both in full; a blank share clears it) and
answers 201 with the replacement row, which keeps the unit, the person and the end of the
corrected row. The corrected row keeps its values untouched and gets `corrected_at` and
`corrected_by` (the history shows „Korrigiert am … von …“); it is no longer shown by the point-in-time
query (`at_date`) and no calculation reads it: plan, Hausgeld Soll, annual settlement, special levy,
document recipients, letters and the reserve ledger all use the uncorrected rows only. Results that
were frozen (finalized settlements and plans, their PDFs) are not
recalculated, because they carry their own snapshot or amounts; a special levy allocation is
superseded, not rewritten, when the correction changes the owners or shares of its due date (§2.4); the correction applies to drafts and
later calculations, and a draft recomputed afterwards needs its input confirmation again like after
any change of the sources. A corrected row cannot be corrected or ended again (409
`ownership_already_corrected` / `ownership_corrected`); its replacement can be. A correction is
refused with a German `message` and a `code` when nothing changes (422 `ownership_correction_unchanged`),
the share is not a positive number or has a dot that can be a thousands dot (422 `ownership_correction_share`), the new start is not before the
end of the row (422 `ownership_correction_period`) or the replacement would overlap another uncorrected
row of the same person and unit (409 `ownership_correction_overlap`); a refusal changes nothing. The
no-overlap constraint is partial over uncorrected rows (migration 0190). The annual settlement's refusal
for shares that do not add up (§4.3.3) names „Korrigieren“ as the way out.

**Under a finalized plan.** A plan freezes its owner advances from the owners at its start, and the
Hausgeld Soll walks the live history. A start corrected after the finalization can therefore leave the
history unfollowable for the frozen lines (a frozen line without an owner at its dates, or an owner
without a line). The Hausgeld account, the dunning, the Hausgeld offer
(`GET /api/economic-plans/{id}/hausgeld-booking`, only where a payment without a unit needs the walk, §2.4a) and the annual settlement then answer 422
`hausgeld_ownership_invalid` with `unit_id`, `unit_number` and a German `message` that names the unit and
the way out: open the finalized plan, „Korrektur erstellen“, and finalize the correction plan, which is
computed from the corrected history. The correction dialog says so before saving. Frozen figures and PDFs
do not change, and the engine's successor rule (a change of owners must replace a departing owner) is not
relaxed: a co-owner who joins after the plan start stays refused whatever the plan says, so correct such a
start to the plan start (or the transfer) instead. Example: Bernd 50 and Carla 30 of one unit of a 4.800,00 €
plan; Carla entered from 01.03. by mistake. The frozen plan carries only Bernd and the Soll is refused; after
the start is corrected to 01.01. it is refused until the correction plan is finalized, which then gives
3.000,00 € and 1.800,00 € a year (250,00 € and 150,00 € a month).

For drafts, `GET /api/weg-settlements/{id}/input-owners` returns the complete authorized
owner set of the settlement period, with READ scope and disclosure checks. The UI uses the
same set as coverage validation and paid-Hausgeld derivation: owners whose ownership
overlaps the period plus the original owners of the linked plan's OWNER_ADVANCE lines,
plus, from engine `m4.12.0` (#904), every owner with a booked, not reversed payment of the
property of type `HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL` or `SONDERZAHLUNG` whose value date lies in the
period, also without a unit in it (a seller paying after the sale, a buyer paying before his first
year; §2.4). The plan owners retain their frozen plan obligations even after a history correction. The shared
roster comes from `CoverageDeclarationRepository.owner_ids`; the plan Soll allocation stays
unchanged. Derivation returns `0.00` for an owner without booked payments and retains the
net booked/reversed payment rules and the property's settlement period. The roster reads the payment placement of §2.4 and
refuses like the calculation (`weg_older_statement_correction_required`, `weg_previous_year_payments_mismatch`,
`weg_previous_year_payments_unknown`, #1118): the draft page still opens, shows the refusal where the calculation's refusal is
shown (told by the `code`, never by the text) and, for `weg_older_statement_correction_required` with a `correction_draft_id`,
„Korrekturentwurf öffnen“; „Entwurf löschen“ and the Datengrundlage stay reachable.

An empty or whitespace-only paid amount is an unentered value, refused with the existing
`owner_payment_coverage_missing` blocker in `financial_inputs_incomplete`. Invalid or non-finite
amounts use `invalid_decimal`. Both responses include `field: paid_total`, `owner_profile_id`
and a German message naming the owner and the Hausgeld amount to enter. Names are resolved
only after checking the draft's financial source authority and roster membership. The page
shows this message through the existing structured-error client.
Payment details start as unknown; zero amounts require an explicit entry and completeness
confirmation. A seller until 30.06.2026 and a buyer from 01.07. receive 181/184 EUR for
actual annual costs of 365 EUR. This flow is verified in the browser, including voucher
release, finalization, reload, and an opened PDF; the plan is not subsequently changed in
the process.

### 4.3.2 Service Periods Crossing the Settlement Year (#403) and Costs by Payment (#903)

**Since engine `m4.15.0` (#903) a cost belongs to the year in which it was paid; only heating and hot water follow their
consumption period** (owner decisions on #787 of 2026-11-22 and 2026-11-23, and of 2026-11-28 on #903). The service-period
rule below, windowed by days, stays in force for exactly two kinds of positions: the codes `HEIZUNG_ZENTRAL` and
`WARMWASSER_ZENTRAL` (the metering service `MESSDIENST` and `CO2_KOSTEN` follow the year of payment) and a cost chain that a
finalized statement charged by days (*legacy chain*: every statement of an engine before `m4.15.0`, and the day-share position
that `m4.15.0` itself froze for such a chain; it keeps the day share for its remaining days, so 2024 finalized at 1.840,00 €
means 2025 charges 1.810,00 € — never 0,00 € and never 3.650,00 € twice, and correcting 2024 afterwards charges 1.840,00 €
again, not 3.650,00 €). Whatever a standing statement of the scope froze counts as charged ([a finalized statement stands while its
correction is a draft](#which-statement-stands-for-a-period-of-a-reserve-1067)), whichever side of the run's period it lies on; what none of them charged is charged by the next statement (*transition*, below).

*Evidence.* The payment of a cost is its assigned outgoing bank lines (`bank_transaction.cost_entry_id`) on a **community
account** of the run's accounting scope: type `LAUFEND` or `RUECKLAGE`, never `KAUTION`, never an account of another scope.
The amount is minus the bank amount and the year is the line's value date. The evidence follows the correction chain of the
cost (`superseded_by_id`, and `bank_coverage_successor_id` for a reviewed regrouping, by the rule of `bank_cost_next` of
migration 0172, walked in Python by `WegCostPaymentRepository.current_cost_of`, which ends at the last CONFIRMED item it passes so that a correction that is open or was rejected does not take what an earlier statement charged for the confirmed item before it, #991; no migration). A reserve payout of type
`RUECKLAGENENTNAHME` is a **transfer that tops up the current account, not an expense** (owner decision of 2026-11-28): it is
never evidence; the expense is the payment to the supplier from the current account. A refund or credit note cannot be linked to
a cost and does not reduce it.

*Charged amount.* A payment-year position is charged with the evidence inside the settlement period (plus a declared payment,
below, and what the transition adds), capped at its gross amount minus what the standing WEG statements of the
scope already charged for the chain (`inputs.cost_positions[].paid_in_period` plus `caught_up` of their snapshots); above the cap
the run is refused with 422 `weg_cost_payment_exceeds_cost` naming the cost, the amount to charge and the amount charged before
(for example 480,00 € declared as paid in the finalized 2024 statement and the real bank line of 08.01.2025 assigned later: 2025
is refused with „… über 480,00 € soll in diesem Abrechnungszeitraum mit 480,00 € umgelegt werden, und frühere finalisierte
Abrechnungen haben bereits 480,00 € davon umgelegt …“, never as an unknown payment of −480,00 €). Reserve financing (ADR-0013) is deducted from the amount charged, at most that
amount; a rest is deducted in the next year that charges the cost (`reserve_deducted`). Examples (hand-computed, §9.1 item
13): insurance 3.650,00 € for 01.07.2024–30.06.2025 paid 15.07.2024 → **3.650,00 € in 2024 and 0,00 € in 2025**; Hausmeister
1.200,00 € invoiced 10.12.2024, 500,00 € paid 20.12.2024 and 700,00 € paid 15.01.2025 → 500,00 € and 700,00 €; Gartenpflege
480,00 € invoiced 28.12.2024, paid 08.01.2025 → 0,00 € and 480,00 €; repair 3.000,00 € of which 1.000,00 € from the reserve,
1.000,00 € paid 10.11.2024 and 2.000,00 € paid 10.02.2025 → owners 0,00 € and 2.000,00 €; heating 7.665,00 € for
01.10.2024–30.09.2025 → 92/365 = 1.932,00 € in 2024 and 273/365 = 5.733,00 € in 2025. For every non-heating cost the charged
amounts of two consecutive years add up to its evidence in both years.

*Unknown is not zero.* Compute and finalize refuse with 422 `financial_inputs_incomplete` (blocker codes in `blockers[]`)
(a) while an outgoing bank line of the period on a community account is still „Neu“ (`bank_transaction_unassigned`) and
(b) for every non-heating, non-legacy cost with an invoice date up to the period end whose remainder (gross − all assigned bank
lines − what finalized statements charged on a declaration) is positive and has neither bank line nor declaration
(`cost_payment_missing`, with the invoice and the open amount). A cost already covered above its gross amount has no open
amount: it is no unknown payment and the message never names a negative amount; the cap refuses it when it would be charged
twice. The German message names the invoice and both ways out: assign a bank line, or declare on the
draft one payment date and one community account for the whole remainder, or „im Jahr nicht gezahlt“. The declaration is
`cost_payments[]` of the compute request (`{cost_entry_id, paid_on, bank_account_id}`; `paid_on` and `bank_account_id` both
null for „not paid in the year“) and part of the attested coverage values, like `paid_advances`. A declared date inside the
year is evidence of that date; a declared date after the year charges nothing this year. A declared date before the
year is refused (`weg_cost_payment_before_period`: a payment of an earlier year belongs to the statement of that year, and an
assigned bank line is caught up by the transition below). A declaration for a cost that has nothing left to declare, for an
account that is no community account of the scope, or twice for one cost is refused (`weg_cost_payment_not_declarable`,
`weg_cost_payment_account`, `weg_cost_payment_duplicate`).

*Transition: every cost is charged exactly once over all statements.* Two reads of the standing statements of the scope
(`weg_cost_payment_repo.fold_statements`) decide it. (1) A chain with a position charged by days in any of them is *legacy*: it
stays by days, so a cost is never charged by days in one year and in full in another. (2) A payment-year chain charges, in the
first statement after a year that a finalized statement closed, the bank lines dated in that closed year which that statement
did not charge (`caught_up`, oldest lines first, a declared part is no evidence): insurance 1.200,00 € for calendar 2025, paid
15.12.2024 while 2024 was finalized without it, gives 7.000,00 € + 1.200,00 € = **8.200,00 €** in 2025, and the line says „gezahlt
am 15.12.2024“; the 2026 statement then finds it charged. A bank line dated in a year that no finalized statement closed is not
caught up: the statement of that year charges it. (3) *A statement keeps what it caught up* (#1039). Every standing statement of the scope counts for the cap, as before
(`fold_statements`: `paid_in_period + caught_up`, the declared part, the reserve financing deducted), and what a statement
after the run caught up is not the run's to charge again. `FrozenCharges.evidence` reads the lines the run charges: those
dated in its period and those of a closed year that the statements before it left uncharged ((2)), then, for each standing
statement after the run that charged the cost, only what that statement leaves: the cost's lines before its period in the
closed years (the run's own period included) less what it caught up less what the other statements before it charged as
evidence is all that the run and the years before that statement may charge; the run keeps the oldest lines up to it. A
statement after the run that caught nothing up, or froze no position of the cost, holds no line. (4) *A statement holds the
lines it froze* (#1343). A payment-year position freezes the bank lines it charged and the part of each (`evidence_lines`:
`bank_transaction_id`, `amount`); where every standing statement of the chain froze its list, a run takes of each line only what
no list holds, before or after it, and freezes its own list, so a line assigned after a statement was finalized is in no list of
it and makes no room for a line it holds. The room of (3) read from the lines assigned today did: Gartenpflege 200,00 €,
A = 60,00 € of 01.05.2023 caught up by 2025, B = 140,00 € of 14.06.2024 assigned after 2025 was finalized; the correction of
2023 charged A a second time (60,00 €) and the
correction of 2024 kept 80,00 € of B. With the lists, in either order: 2023 0,00 €, 2024 140,00 € („gezahlt am 14.06.2024
(Zahlung 140,00 € von 200,00 €)“), 2025 60,00 €, 200,00 € once; a corrected 2025 catches A up again, never a part of B.
*Mixed chains.* Where a standing statement of the chain froze a payment-year position without the list (engines `m4.15.0` to
`m4.17.0`, and `m4.19.0` statements finalized before #1343), which lines it holds is unknown: the whole chain is read by its
sums as in (2) and (3), the sums of listed positions included, exactly as before #1343, and the run freezes no list
(`FrozenCharge.lines` is None, the position has no `evidence_lines`), because the lines that reading takes (oldest first) are a
guess and a list states only what a run knew. A guessed list read later as fact charged a line twice (review of PR #1354: 2023
and 2024 frozen without lists, A and B charged, C = 30,00 € of 02.11.2023 assigned late; 2025 froze „30,00 € of B“ and the
correction of 2023 then charged A and C, 90,00 € instead of 60,00 €, 260,00 € against 230,00 € of lines). By sums: 2025 30,00 €,
the corrections of 2023 60,00 € and of 2024 140,00 €. A chain starts its lists with the first run that reads no position
without a list: every cost first charged by a statement of #1343 or later, and an older cost whose only standing position is
the statement being corrected. On a chain read by its sums the defect of (4) remains as before #1343: with 2025 frozen without a
list holding A, the correction of 2023 after B was assigned charges A again (60,00 €), and `evidence_dates` name the oldest
lines; open question on #1343. Case of (3): Gartenpflege
1.200,00 €, paid 28.12.2023, its bank line assigned after 2023 and 2024 were finalized, 2025 caught it up (7.000,00 € +
1.200,00 €). The correction of 2024 finds the line held by 2025 and charges 0,00 € (no position; cap 0,00 charged by itself
+ 1.200,00 charged by 2025 against 1.200,00), as does the correction of 2023, the year of the line, and a correction of
either again; the corrected 2025 takes the line again, 1.200,00 €, as long as no statement before it charges it. In every
order the statements in force charge 0,00 + 0,00 + 1.200,00 = 1.200,00 € once, and 2025 need not be corrected for it. A
line assigned after 2025 was finalized is held by none: the correction of 2024 takes it (1.200,00 €, „gezahlt am
28.12.2023“) and the corrected 2025 finds it charged. Of a cost with two lines the run charges what is not held (the
year that charged its own 100,00 € keeps them when 2025 caught up a later 50,00 €). The reserve financing counts for
every standing statement: 2025 deducted the 400,00 € of the 1.200,00 €, so a run that charges another line of the cost
deducts nothing more, and the financing is deducted once. A declared payment of a later statement stays known to the run
(`declared`), so it neither asks for it again nor charges it; it is no bank line and holds none. The later statement keeps
its figures, digest and PDF until it is corrected in turn. Hand figures: 2024 finalized by an engine before `m4.15.0` at 1.840,00 €,
2025 1.810,00 €, and 2024 corrected afterwards 1.840,00 € again, 3.650,00 € in total.

*Statement.* A payment-year line has no time share (`time_share_days` is empty) and its note names the payment: „gezahlt am
15.07.2024“ (the date of a caught-up payment too), „laut Erklärung gezahlt am 30.12.2024“, and for a part payment „(Zahlung
500,00 € von 1.200,00 €)“. Page and PDF of a
statement from `m4.15.0` on carry one sentence on the rule; a statement of an earlier engine renders as before, byte for byte.
Finalized statements keep figures, hash and PDF (ADR-0003); a draft follows the new rule at its next compute.

**Service-period rule (#403), still the rule for heating, hot water and legacy chains.** A cost entry whose **Leistungszeitraum crosses the settlement-year boundary** is charged
in **each** settlement year only for its days inside that year (ADR-0004), exactly as the
M3 tenant side has windowed such sources since #122. Before the cell distribution, the
position's **effective total** — i.e. after evidenced reserve financing (§4.5, ADR-0013) —
is windowed to the settlement period with the cumulative-cent day share
(`day_share_for_period`): the inclusive day share rounded down per cumulative boundary, so
the **last day of the source period carries the remaining cents** and adjacent years
**telescope exactly** back to the effective total. Building insurance 3.650,00 € for
01.07.2024–30.06.2025 therefore charges **1.840,00 €** (184/365) in the 2024 settlement and
**1.810,00 €** (181/365) in the 2025 settlement — never 3.650,00 € twice. The windowed
amount is also the line's `total_amount` and what `cost_total` accumulates, so the
statement's "Gesamtkosten (Ist)" matches the days billed; `time_share_days`/
`time_share_total_days` already show 184/365. A service period fully inside the year is
unchanged (the window covers the whole source). **Direct-amount keys** (`EXTERNE_ABRECHNUNG`,
`MANUELLER_BETRAG`) keep their explicit per-unit amounts unwindowed, as in M3. Because the
windowed total makes shares straddle cents, the weighted-key cell weights are exact
rational numbers (distribute_amount's rational mode), so the largest-remainder guarantee
Σ rounded == windowed total holds for any input. Finalized runs stay frozen; drafts and
corrections recompute (ENGINE_VERSION m4.6.0).

The exact rational weights also remove 28-digit Decimal noise from the share computation, so a
draft recomputed under m4.6.0 can land one cent higher or lower per owner than the m4.5.0
result in rare cases — even when no cost crosses the year; the head values match an independent
exact largest-remainder calculation, and the totals per position are unchanged.

Switchover: a year finalized before m4.6.0 charged a cross-year cost in full, and the following
year computed under m4.6.0 adds its day share on top; finalized years are not corrected.

### 4.3.3 Co-Owner Shares Are Ratios Inside Their Unit (#404)

The unit's ownership timeline is **split at every ownership boundary**. On each span a **sole
owner** bears the whole unit share, whatever `mea_share` says (or whether it is set at all);
**co-owners** bear `mea_share / Σ mea_share` of the owners active on the same days, so a share is
a ratio of any scale: 50 / 50 is 0.5 / 0.5. Until engine `m4.13.0` a cell's weight was the unit's key share times, over
the spans inside the owner's slice, the days of the span inside the service period over the service
period's days times the owner's fraction in that span (exact rational numbers, one
largest-remainder pass per position, §4.3.2); over all slices of a unit the owner time weights
added up to exactly the unit's share: no day was lost and none was charged twice. **Since `m4.14.0` (#899)
a cell is a unit** (weight: the unit's key share, one largest-remainder pass per position over the units) **and the
owners' fractions of the span that holds the key date** (the last day of the settlement period) divide the unit's amount
among its owners on that day, cent-exact per position (`_key_date_recipients`); the other spans still must add up
to 1 or 100 (refusal below), but weigh nothing.

| Case (cost 1.000,00 € by MEA, 2025) | Owners | Before m4.9.0 | Since m4.9.0 |
|---|---|---|---|
| Two units of 500 MEA; Anna alone in unit 1, Bernd 50 / Carla 50 in unit 2 | Anna / Bernd / Carla | 9,90 / 495,05 / 495,05 | 500,00 / 250,00 / 250,00 |
| One unit; Anna 0,5 all year, Bernd 0,5 from 01.07. | Anna / Bernd | 664,85 / 335,15 | 747,95 / 252,05 (`m4.9.0` to `m4.13.0`); 500,00 / 500,00 since `m4.14.0` |

The second row until `m4.13.0`: 01.01.–30.06. (181 days) Anna is the sole owner and bears the whole unit, 01.07.–31.12.
(184 days) she and Bernd bear half each, so Anna weighs 181/365 + 184/365 · ½ = 273/365 and Bernd
92/365; 1.000,00 € · 273/365 = 747,9452 and · 92/365 = 252,0548 round to 747,95 and 252,05 (the
remaining cent goes to the larger remainder, Anna). Since `m4.14.0` both own the unit on 31.12. with half
each: 500,00 € / 500,00 €, whatever their days were; with shares of 0,7 / 0,3 on that day 700,00 € / 300,00 €.

**Refusal.** A calculation (compute and finalize) of a settlement whose units have a span of the
settlement period in which two or more owners are active and their `mea_share` add up to
**neither 1 nor 100** is refused with HTTP 422 and the structured detail
`code: weg_co_owner_shares_mismatch`, `unit_id`, `unit_number`, `span_start`, `span_end`, `share_sum`
and a German `message`, for example „Die Miteigentumsanteile der Eigentümer von Einheit 2 ergeben
vom 01.01.2026 bis 31.12.2026 zusammen 0,9 statt 1 oder 100. Bitte korrigieren Sie die MEA-Anteile mit
„Korrigieren“ in der Eigentümer-Historie der Einheit und berechnen Sie die Abrechnung erneut.“. Normalising such a sum would hide
an incomplete co-owner list. The annual settlement page shows the message in its „Fehler“ banner like
its other calculation refusals; classification uses the code, never the text.

- The tolerance is the rounding of the stored shares: `mea_share` is `NUMERIC(12,6)`, so a stored
  share is off by at most 0,0000005; `n` shares may deviate from 1 or 100 by `n` times that. Thirds
  stored as 0,333333 / 0,666667 or 3 × 0,333333 (= 0,999999) or 3 × 33,333333 are accepted; 3 × 33,33
  (= 99,99), 0,6 / 0,3 and 60 / 30 are refused.
- A sole owner weighs 1 whatever value `mea_share` carries, and in every span but the one that holds the key
  date that is all that is looked at: a gap in the co-owner list inside the year (Bernd 50 until 30.06., Dora 50
  from 01.08., Carla 50 all year) is accepted by the engine and moves no amount, because only the owners of the
  key date are charged (`m4.14.0`, #899); the product refuses such a history earlier, in the dated Hausgeld Soll
  of the frozen plan (a transfer must replace a previous owner, `hausgeld_ownership_invalid`, §5.3a, M6 §2.2).
  **The one exception is the key date (#747, owner decision, option B; also the day of the resolution when it is linked, §2.2, #1219):** a unit
  whose ONE owner on the key date has a `mea_share` that is neither empty, 1 nor 100 refuses the calculation
  with HTTP 422 and the structured detail `code: weg_sole_owner_share_mismatch`, `unit_id`, `unit_number`,
  `owner_profile_id`, `span_start`, `span_end` (the days up to the key date on which the owner is alone),
  `mea_share` and a German `message`, for example „Laut Eigentümer-Historie ist Carla Clever vom 01.12.2026 bis
  zum Stichtag 31.12.2026 der einzige Eigentümer von Einheit 2, der MEA-Anteil ist aber mit 50 eingetragen statt
  leer, 1 oder 100. Damit trüge Carla Clever die ganze Einheit. Bitte prüfen Sie die Eigentümer-Historie der
  Einheit: Tragen Sie einen fehlenden Miteigentümer ein, oder beenden Sie den Eintrag von Carla Clever am Tag vor
  dem Wechsel und tragen Sie Carla Clever ab dem Wechsel ohne Anteil oder mit 100 neu ein; war der Anteil von
  Anfang an falsch, korrigieren Sie ihn mit „Korrigieren“. Berechnen Sie die Abrechnung danach erneut.“. It is
  the one place where an amount would be wrong: Dora's row ends 30.11., and Carla, alone with her stored 50,
  would bear all 500,00 € of a unit of which she and Dora bore 250,00 € each a day earlier. The same data is a
  buy-out whose share was never changed; the engine cannot tell the two apart, so the manager decides. Setting
  Carla's one entry to 100 with „Korrigieren“ would also change the days before the buy-out, where Dora's 50
  and Carla's 100 add up to 150 and the calculation is refused by the sum check. An empty share, 1 (also
  1,000000) and 100 are accepted, 0 and a negative share are not. The Wirtschaftsplan does not check this (§5.1a). A missing or non-positive `mea_share` of a co-owner
  keeps its own refusal („WEG-Berechnung nicht möglich: …“), checked first.
- **One owner twice on the same days (#747).** A unit whose ownership rows hold one owner twice on the same
  days is refused with `code: weg_owner_rows_overlap`, `unit_id`, `unit_number`, `owner_profile_id`,
  `period_start`, `period_end` (the days both rows cover) and a German `message` naming the owner, the unit and
  the days; it is no co-ownership, so it is checked before the co-owner rules and never reports a missing share
  or a wrong sum. The database already forbids such rows (`excl_ownership_no_overlap`, migration 0190), so this
  guards input that bypassed it. Consecutive rows of one owner are no overlap.
- **Several rows of one owner are never rounded one by one.** The unit's amount is divided once among the owners
  of the key date, in the order of the cover (start, owner id), the cents by largest remainder (ADR 0005); an
  owner of several units adds up cent-exact cells. Anna 0,7 / Bernd 0,3 until 30.06. and Anna 30 / Bernd 70
  from 01.07. on a unit that bears 1.000,00 € give 300,00 € / 700,00 € (1.000,01 € gives 300,00 € / 700,01 €,
  the cent to the larger remainder); the day amounts 498,356 € / 501,644 € that the rows would have given before
  `m4.14.0` count no more. The guard tests are `TestGolden16OwnershipRows` and `TestI4J_UnitOwnersBearTheUnitShare`
  (several rows per owner, owner changes on the key date, credits, an owner of two units: the owners' amounts add
  up to the position and, unit by unit, to the unit's amount to the cent).
- Neither refusal changes a figure that a calculation produced before, so the engine version stays `m4.19.0`;
  finalized statements are never recalculated.
- The check runs per span, over all units of the property and every day of the settlement period,
  independently of the days the costs fall on; shares before or after the period do not count, and
  the message names the first span in which they do not add up.
- The plan refuses the same sums (§5.1a). The Hausgeld Soll (dated walk, §5.3a) and the special levy
  (shares on the due date) normalise by the same ratio with their own code and do **not** refuse: for
  shares of 0,6 / 0,3 they still compute 2/3 : 1/3, while the annual settlement refuses until the
  shares are corrected. Within the settlement the planned reserve Soll and the paid reserve
  contributions come from the frozen plan and the reserve ledger, not from these weights.

Drafts recomputed under `m4.9.0` can differ from `m4.8.0` wherever shares did not add up to 1 or
overlapped for part of the year; finalized runs stay frozen (since engine `m4.9.0`, the
version-gated PDF sentences read „at least“ a version and are unchanged).

The direct-amount keys (`EXTERNE_ABRECHNUNG`, `MANUELLER_BETRAG`) now use the same exact rational
cell weights as the weighted keys instead of 28-digit Decimals, so a draft can also differ where two
exact shares tie at half a cent and the time factor is not 1, even for an owner change without
co-owners: the remainder cent then follows the engine's rule (the larger exact share wins) and may land
on the other owner than under `m4.8.0`. Example: `MANUELLER_BETRAG` 108,29 € on one unit, owner B until
14.06.2025 and owner C from 15.06.2025, service period 09.09.2024–29.07.2025: exact 85,085 / 23,205,
`m4.8.0` 85,08 / 23,21, `m4.9.0` 85,09 / 23,20; the sum stays 108,29.

### 4.4 Addressee Model for the Owner Distribution (Engine Mirror of M3)

The key insight: `distribute_position` **already today** generates, for each item, all (unit, time-slice) cells across the entire property and knows **owner cells** (vacancy → `vacancy_attribution` with `owner_profile_id`). For M4 the **addressee focus** shifts:

- **M3 (tenant operating costs):** "Pick out the cells of the **target lease**; attribute vacancy cells to owners."
- **M4 (WEG annual settlement):** "Distribute each item across all **owner** periods (`ownership_history` cover per unit) by `owner_distribution_key`; sum per `owner_profile`."

This requires **no** new distribution algorithm but a **second cover function** and a **second orchestrator**:
- `build_owner_cover(unit, period, ownership_history)` — analogous to `build_unit_cover`, but the slices are **owner periods** (no tenant/vacancy split; for co-ownership several simultaneous slices with `mea_share`). Day-accurate, gapless (a unit in the WEG always has an owner — a true ownership "gap" would be a data error → escalation).
- `compute_weg_jahresabrechnung(inp)` — distributes, sums per owner, forms subtotals (allocable/non-allocable/reserve), subtracts the expected advance payment → settlement balance; builds the reserve development.

A new optional column `settlement_line.addressee_owner_profile_id` `UUID NULL` FK→`owner_profile` (`RESTRICT`) marks the owner affiliation of a line (NULL for property-wide lines and for operating costs).

### 4.5 [§18/domain F4-3] Owner Sphere: gross_amount vs. Tenant Share

For allocable/mixed cost categories, the **owner** settlement usually distributes the **`gross_amount`** (the owner bears the total costs proportionally by MEA; whether/how much they can pass on to their tenant as landlord is the separate tenant sphere M3). M4 does **not** use `apportionable_tenant_amount` for the owner distribution. For `GEMISCHT_PRUEFEN` (caretaker, Hausmeister), the WEG bears the total costs; the split into allocable/non-allocable is relevant for the **tenant** operating cost statement, not for the WEG-internal MEA distribution. **This assumption must be domain-accepted** (special cases: agreed deviating cost bearing, § 16 II WEG).

**Reserve-financed costs (#191):** Before owner distribution, deduct the receipt's
net evidenced reserve financing from its owner-relevant total. With 7,000.00 EUR
of costs including a 1,000.00 EUR repair paid from reserves, the distributable
cost is 6,000.00 EUR: 3,600.00 / 2,400.00 EUR at 600/400 MEA. The reserve ledger
still records the 1,000.00 EUR withdrawal. The linked economic plan's Soll stays
unchanged; the lower actual cost flows into the settlement balance and PDF.
The existing receipt-chain financing rule sums booked, unreversed payouts
(including legacy `FUNDING` links) and signed evidenced withdrawal/adjustment
corrections. Draft payments do not finance costs. A corrected cost retains the
financing of its predecessors, without rewriting booked evidence references.
This is the financing known when computing the cost, independently of the cash
period in which the reserve ledger reports the payout.

The snapshot retains the original gross amount and the deducted
`reserve_funded_amount` for financed positions; unfinanced positions retain their
existing snapshot shape. Fully financed positions have zero owner cost, while
simple partial financing distributes only the remainder with the existing key
and cent rounding. Finalized statements, hashes, lines and PDFs are never
recomputed by this fix. See [ADR-0013](adr/0013-reserve-financed-owner-costs.md).

**Direct per-unit amounts (#1344).** For the keys `EXTERNE_ABRECHNUNG` and `MANUELLER_BETRAG` the owner
statement charges the amounts entered per unit, and the engine refuses amounts that add up to more than the
cost: the sum of the entered amounts (the gross share of every unit, before reserve financing) against the
position's `gross_amount`, with the same structured error and German message as the tenant engine
([M3 §2.5](m3-abrechnungs-engine.md#25-externe_abrechnung-and-manueller_betrag-direct-per-unit-amounts):
„Von der Kostenposition „…“ dürfen höchstens 100,00 € umgelegt werden, die eingetragenen Beträge je Einheit
ergeben aber zusammen 150,00 €. …“). The limit is the gross amount, not what remains for the owners after reserve
financing: 700,00 € and 300,00 € on a cost of 1.000,00 € with 400,00 € financed from the reserve charge the owners
420,00 € and 180,00 €, whereas 700,00 € and 400,00 € are refused. A credit note may not be credited beyond its
amount, and a sum below the cost is not refused. The WEG service does not yet supply per-unit amounts: a WEG cost on
a direct key is refused today („… weil für ihren Verteilerschlüssel keine Beträge je Einheit vorliegen. …“), so
the check is an engine guard until an input path exists. The amounts of one cost across several statements are not added up for the owners: the tenant statements
do ([M3 §2.5](m3-abrechnungs-engine.md#25-externe_abrechnung-and-manueller_betrag-direct-per-unit-amounts), #1357), and a
test fails the day the WEG service supplies per-unit amounts, so that this gap is closed first. The check only refuses an
input that charged a wrong amount before, so the engine stays `m4.19.0` and no figure of an accepted statement changes.

### 4.6 [DECISION E4-4] One Run per Owner vs. One Run with All Owners

**Recommendation: one `WEG_JAHRESABRECHNUNG` run per WEG (property-wide), with per-owner lines** (`addressee_owner_profile_id`). Rationale: The WEG annual settlement is, domain-wise, **one** overall document for the community (total costs, total distribution, reserve development), from which the **individual settlement** per owner is generated as a view/PDF. This deliberately differs from M3 (there: one run **per tenant**, because each tenant receives a separate document to be delivered to them and there is no "overall operating cost document"). On an **owner change during the year**, the unit gets two owner line groups (seller/buyer) in the same run: until `m4.13.0` each with the costs and the Spitze of their days, since `m4.14.0` (#899) the seller with their own Hausgeld block only and the buyer, the owner on the key date, with the unit's costs and its Spitze (the unit block, §2.4); after the link the Spitze block moves to the owners on the day of the resolution, who may have no line group in the run (§2.2, #901). The per-owner PDF filters on `addressee_owner_profile_id`. **Confirm.**

> Schema consequence: `settlement_run` for `WEG_JAHRESABRECHNUNG` has `unit_id`/`lease_agreement_id`/`tenant_profile_id` = NULL (property-wide); the owner assignment lives in `settlement_line.addressee_owner_profile_id`.

---

### Dated document addressees after an ownership change (#207)

The economic plan uses the first day of its plan period; the asset report uses
its report date (`period_end`). Each unit's addressed copy names the owner and
“Eigentümer am DD.MM.YYYY”. The existing property-wide download combines these
individual copies. The asset figures cover the complete report period, without
splitting them at the transfer. Concurrent co-owners remain separate recipients;
a missing dated owner or name refuses computation instead of inventing a recipient.

The shared `engine.periods.owner_at` reads inclusive engine bounds after the
existing exclusive-to-inclusive storage conversion. Newly computed documents
store their unit, owner, name and key date in the existing snapshot; finalization
hashes and freezes those values. The page and PDF use that frozen list. Old
finalized snapshots without it keep their original rendering and digest; reads
do not backfill new recipients. Migration 0162 adds new report recipients to
both individual and organization retention through the existing shared catalog,
recipient extractor and source deadlines. Report-line evidence dates extend the
same deadline in both paths. An ended ownership alone does not permit erasing a
retained report recipient; frozen names and documents remain unchanged.

The live Hausgeld account follows dated ownership using only the unit's frozen
plan advances. Continuing co-owners keep their original rounded monthly amounts;
only departing owners' advances pass to dated successors. Each installment is
charged to the owner on its due date in full (#898), the departing owner's frozen
advance passing to the successor from the transfer; an
ambiguous transfer refuses calculation rather than shifting unrelated shares.
For unit 2, Karl Weiß through 30 June 2026 and Lena Roth from 1 July, a monthly
400.00 EUR produces 2,400.00 EUR for each. The 2026 plan names Karl and the
31 December report names Lena. Annual-settlement ownership periods stay as they
are; since #402 the settlement's plan Soll follows the same dated ownership
instead of charging the whole advance to the plan-start owner, while the plan
lines themselves remain frozen. This does not decide contractual
liability between seller and buyer.

The recipients of a statement's Abrechnungsspitze (#901) are dated addressees too, on the day of the resolution
instead of a fixed key date. They are not part of the snapshot (a statement is finalized before its resolution): the
link freezes them in `settlement_run_recipient` with unit, owner, name and share, page and PDF name them
„Eigentümer am 20.04.2027“ and use the frozen name, and a statement without them keeps its rendering. Migration
0218 binds them to person and organization retention like the report recipients above: a second
`FINALIZED_OWNERSHIP` row of the shared person catalog whose recipient join is the new table, with the statement's
source deadline, and a recipient edge in the organization retention plan that carries each recipient's owner profile
with the statement's deadline. The recipient table is classified `retain` (its guard refuses DELETE); an ended
ownership alone does not permit erasing a recipient, and the frozen names stay unchanged.

---

## 5. Economic Plan — Forward-Looking

### 5.1 Inputs (SDD §10)

- **Planned costs per category**: either **prior-year actuals** (sum of the category's `cost_entry`s in the prior year, as a suggestion) or a **manual plan value**. M4 offers both; the authoritative value is the confirmed plan value per `economic_plan_line(line_type='PLANNED_COST')`.
- **Planned reserve contribution** (`economic_plan.reserve_contribution_total`) — separate, not a cost allocation (§3).
- **Distribution key per cost category** (usually MEA; category-specific possible, §4.2).

T54 refines the prior-year template: the currently confirmed full WEG gross amount by
service period, multi-year items by inclusive days per item, HALF_UP to the exact cent;
credits netted, superseded/unconfirmed items excluded. Reserve-relevant categories yield
only a separately confirmable reserve proposal. Negative net categories, inactive or
ambiguous versions are not silently omitted. Existing M4 plans distribute exclusively by
MEA; historical cost distribution keys are not adopted automatically. Prior-year read and
target-year prepare are separate, complete permission checks. The confirmed prefill is
persisted in the uncomputed draft and remains editable after reload; the source digest and
original IDs are retained as provenance in the later normal computation. No automatic
data-basis attestation, cost change, finalization, or resolution.

After a manual draft is calculated, reopening restores the cost rows and reserve used for
that result. Changes made in the editor require another calculation before finalizing a
previously calculated draft. The existing data-basis confirmation still applies.

### 5.1a Co-owner shares at the plan start (#678)

The plan splits a unit by the owners active on `period_start` (§5.3). Several owners on that day
are co-owners and bear `mea_share / Σ mea_share`; the plan accepts a sum only under the settlement's
rule (§4.3.3): the shares add up to **1 or 100** within the stored rounding. The scales and the
tolerance are one definition, `SHARE_SUM_SCALES` and `SHARE_ROUNDING_NOISE` in `engine/weg.py`
(`share_sum_is_accepted`), read by both engines.

- A sole owner is not checked, whatever `mea_share` carries. Owners whose row ended before
  `period_start` or starts after it are not counted: the plan does not split by them.
- A missing or non-positive `mea_share` of a co-owner keeps its own refusal („Plan-Berechnung nicht
  möglich: …“), checked first; the sum is checked once every share is positive.
- „Berechnen“ and „Finalisieren“ both refuse with HTTP 422 and the structured detail
  `code: weg_co_owner_shares_mismatch`, `unit_id`, `unit_number`, `date` (the plan start), `share_sum`
  and a German `message` („Die Miteigentumsanteile der Eigentümer von Einheit 2 ergeben zum
  Planbeginn am 01.01.2026 zusammen 80 statt 1 oder 100. Bitte korrigieren Sie die MEA-Anteile mit
  „Korrigieren“ in der Eigentümer-Historie der Einheit und berechnen Sie den Wirtschaftsplan erneut.“).
  The plan page shows the message in its „Fehler“ banner; classification uses the code, never the text.
- A refusal by the engine (the sum above, a missing or non-positive co-owner share, a unit without an
  owner on the plan start, a distribution or period error) leaves the draft with no result of an
  earlier calculation: `EconomicPlanService._compute_engine` deletes the draft's `economic_plan_line`
  rows and the `addressees` of its `snapshot_payload`, and the endpoint answers 422 through
  `PlanCalculationRefused` so that the request commits that removal (#683). `GET` then returns no
  lines and no addressees, also on every later load, while `draft_inputs` still carries the attested
  inputs of the last calculation for the editor. Refusals before the engine runs (incomplete data
  basis, period conflict) and a finalized plan (409) are not touched.
- „Finalisieren“ does not rely on the stored result: it loads the current ownership history and runs
  the same engine (`EconomicPlanService.finalize` -> `_compute_engine`), so shares that were
  changed or corrected after the last „Berechnen“ are refused there, and nothing is frozen.
- The plan engine version is `m4.4.0`. Plans finalized under `m4.1.0` stay frozen as they are; a
  draft recomputed under `m4.2.0` or later can be refused where `m4.1.0` normalised the shares. `m4.3.0`
  changes no figure: it only marks the plans whose PDF sentence under the owner table names an uneven
  installment split (§5.3a, #978). `m4.4.0` weighs the owner cells exactly (§5.1b, #1254): a plan that
  was refused for remainder cents is calculated, and a draft recomputed under it can move one cent
  between two owners where remainders tie exactly; a plan finalized under an earlier version is
  frozen and does not change.

### 5.1b Weights of the owner cells: exact, never a rounded quotient (#1254)

The plan cuts its volume (all planned costs plus the reserve contribution) over the owner cells of the
property in one `distribute_amount` pass (ADR-0005); a cell is an owner of a unit on the plan start (§5.1a).
Its weight is an exact fraction (`fractions.Fraction`): the unit's MEA for a sole owner, and for a co-owner
the unit's MEA times `mea_share / Σ mea_share` of the owners on that day. No weight is a quotient rounded to
the decimal precision, and the weights are not divided by the property's MEA total beforehand:
`distribute_amount` divides by the exact sum of the weights. Each cell's exact share is floored to the cent,
and the spare cents go to the cells with the largest remainder below one cent. Where remainders tie
exactly, the cell with the larger exact share takes the cent, then the earlier cell: units in the order of
their number (as text) and id, co-owners by owner id. There is no second path and no fallback.

Equal units therefore divide evenly whenever the total does: 18 units of MEA 100 and a plan of 21.600,00 €
give 1.200,00 € to each. Until `m4.3.0` the rounded quotient (1/18 as a 28-digit decimal) made the floors of
the cells lose a cent each, more than the cells that could receive one, and „Berechnen“ and „Finalisieren“
were refused with „Plan-Berechnung nicht moeglich: distribute_amount: remainder cents out of range …“. Of the
equal-MEA plans of 1 to 80 units 21 were refused (18, 19, 24, 26, 35, 36, 38, 55, 56, 58, 60, 62, 63, 65 to 67,
69 to 72 and 77 units). The same noise decided exact ties: MEA 1/1/3/7 and 100,00 € gave 8,34 / 8,33 / 25,00 /
58,33 under `m4.3.0` and gives 8,33 / 8,33 / 25,00 / 58,34 under `m4.4.0` (the remainders of 1/12 and 7/12 are
both 1/300 of a euro; the larger exact share, 7/12, takes the cent). A plan without such a tie keeps its
figures, and the sum of the advances is the plan's volume in both. The monthly rates of an owner are
unchanged: they split the annual advance over the plan's installments (§5.3a).

### 5.2 Outputs (SDD §10)

- **Plan amount per category** (`PLANNED_COST` lines, + subtotals allocable/non-allocable/reserve).
- **Share per unit/owner** (`OWNER_ADVANCE` lines, by MEA).
- **Monthly Hausgeld proposal** per owner (`monthly_amount`, §5.3).
- **Share of allocable/non-allocable costs** and **reserve share separately** (via `cost_group` + `RESERVE_CONTRIBUTION`).

The calculated and finalized detail views keep the owner advances and calculated
costs in separate horizontal scroll containers on narrow screens. Monetary values
remain unbroken, descriptive labels wrap, and the finalized snapshot hash wraps
inside its card. This affects presentation only; calculated and frozen values are
unchanged. See the [responsive design contract](../DESIGN.md#responsive-behaviour-down-to-360-px).

The economic plan is **not** a WEG resolution — it produces proposals/documents for passing a resolution (SDD §10); the resolution is documented in M8 (resolution register, Beschluss-Sammlung).

### 5.3 [DECISION E4-3] Basis of the Advance Payments — Month-Based vs. Day-Accurate

**ADR-0004 explicitly left this open:** "For **planned** monthly Hausgeld advance payments (not actual cost distribution), a month-based basis may be domain-wise desired (12 equal monthly installments). This is a **different** quantity than the actual cost distribution and is decided separately in M4." M4 now decides it:

**Recommendation: month-based for the plan (12 equal monthly installments); day-accurate remains the basis for actual costs.**

```
annual_advance_owner    = (Σ planned costs + planned reserve contribution) * MEA share
monthly Hausgeld amount = annual_advance_owner / n    (largest remainder, to the cent;
                                                        n = 12 for a full year, fewer for a short plan, §5.3a)
```

Rationale: Hausgeld is a **monthly constant installment payable in advance** — the practical and domain-wise expected basis is **12 equal monthly installments**, not day-accurate daily amounts (unlike the retrospective actual costs of the annual settlement, which follow the year of payment, heating and hot water their consumption period in days — ADR-0007, question 1 of #785). An owner change during the year does not change the amounts of the **plan** (the plan plans for the unit); who owes an installment is decided by its due date (ADR-0007, question 2 of #785). The **12-installment rounding** runs through the same `distribute_amount` discipline (largest remainder over 12 installments, so that Σ monthly installments == annual advance exactly — no cent drift over the year).

> **[E4-3, decided]** Plan advance payments **month-based** (12 equal installments) vs. day-accurate: month-based, confirmed 2026-12-09. ADR-0007 records the decision + rationale + the explicit separation "plan = month-based / actual costs by the year of payment".

### 5.3a Plans Shorter Than Twelve Months (#602)

A plan period may be as short as one day (`validate_settlement_period`, up to twelve months; see "Property settlement periods" above).
The plan has **one installment per calendar month its period touches, at most twelve**:
`plan_instalment_count(period_start, period_end)` in `engine/periods.py`. The plan engine, the
Hausgeld ledger (unit account, owner dunning, "Hausgeld buchen"), the settlement's plan Soll and
the planned reserve schedule of the reserve ledger all read that one function, so the installments
of a unit sum to its `planned_amount` to the cent for every accepted period. The annual advance
(the owner's whole share of the plan, whatever its length) is split by the central
`distribute_amount` into exactly that many installments; the spare cents go to the first ones.

| Plan period | Planned amount | Installments |
|---|---|---|
| 01.01.–31.12.2025 | 12.000,00 € | 12 × 1.000,00 € (a twelve-month plan keeps its installments) |
| 01.07.–31.07.2025 | 3.000,00 € | 1 × 3.000,00 € |
| 01.07.–30.09.2025 | 3.000,00 € | 3 × 1.000,00 € on the plan page, in the PDF, in the owner account and as the statement's Soll |
| 01.07.–30.09.2025 | 1.000,00 € | 333,34 € / 333,33 € / 333,33 € |
| 01.01.–31.05.2025 | 1.000,01 € | 200,01 € / 4 × 200,00 € |
| 01.11.2025–31.01.2026 | 2.500,00 € | 833,34 € / 833,33 € / 833,33 € (a year end inside the plan) |

"Its months" are **calendar months**: a plan that starts or ends inside a month charges that month
as a whole installment (15.07.–10.09. has three), because day-accurate installments are not
planned. Twelve months from the 15th touch thirteen calendar months and have twelve installments;
the thirteenth month has none. The count belongs to the plan, not to the reporting window: the
owner account for August alone shows August's 1.000,00 €, and a window running past the plan end
adds no installment. A caller that cannot name the plan end gets the twelve installments of a full
year; it is never read as a short plan.

**Plan page and PDF show the installments (#461).** The stored `monthly_amount` is only the first
installment, so the "monatlich" column of the owner-advance table and the PDF column "Monatlich
(Hausgeld)" do not print it alone. They derive the installments from the line's `planned_amount` and
the plan period, the same split the ledger charges (page: `lib/hausgeldInstallments.ts`, PDF:
`services/wirtschaftsplan_pdf.py`; both tested against the amounts above), and name the months counted
from the plan's first calendar month, where a run of equal installments is one entry:

| Plan period | Planned amount | Page and PDF "monthly" |
|---|---|---|
| 01.01.–31.12.2026 | 1.000,00 € | 83,34 € (Jan–Apr) and 83,33 € (Mai–Dez), together 1.000,00 € |
| 01.01.–31.12.2026 | 1.200,00 € | 100,00 € (one amount, no months) |
| 01.07.2026–30.06.2027 | 1.000,00 € | 83,34 € (Jul–Okt) and 83,33 € (Nov–Jun) |
| 01.07.–30.09.2025 | 1.000,00 € | 333,34 € (Jul) and 333,33 € (Aug–Sep) |

Nothing stored changes: the lines, `monthly_amount`, the frozen snapshot and its SHA-256 stay as they
are. The PDF is rendered on demand from the stored lines (it is not stored as a file), so a finalized
plan downloaded again shows the installments; a PDF that was handed out earlier is not touched. The
sentence under the table is described next; the advance it names follows the next paragraph.

**The sentence under the owner table names an uneven split (#978).** It used to say "… gleiche
Monatsraten umgelegt …" whatever the installments were. It still says that when every installment of
every owner in the copy is equal (1.200,00 € is 12 × 100,00 €; so is a plan with nothing to pay). When
an owner's installments are not equal it says that the plan is split into `n` installments
(`n = plan_instalment_count`, the number of the column) and that, where the advance does not divide
without a remainder of cents, the installments differ by one cent and the first months carry the extra
cent, followed by one entry per owner with an uneven split, in table order, with the figures of that
owner's table cell and an „ / “ between the runs: „Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR
(Mai–Dez)“. The installments are those of the column (`_installment_runs` in
`services/wirtschaftsplan_pdf.py`, the split the ledger charges), never a second computation. A credit
carries its spare cents last (-83,33 € for eight months, -83,34 € for four); then the sentence names
the months of the larger amount instead of „die ersten Monate“. A copy addressed to one owner lists
only that owner.

The new sentence applies to plans whose snapshot froze plan engine `m4.3.0` or later
(`snapshot_payload.engine_version`, set when the plan is finalized, not the column of the draft). A plan
finalized under an earlier engine keeps its old sentence and layout, also with uneven installments; a reprint
spells its words with umlauts since #637 (owner decisions named under the next heading), which is the only
difference to the html rendered before #978. `test_a_plan_finalized_before_the_change_renders_its_old_text_and_layout`
pins the digest of its HTML.
The PDF is rendered from the stored plan on every download (`GET /api/economic-plans/{id}/pdf`), so
no stored document changes.

**Headings of a plan shorter than a year (#751).** „Jahr“ names the amounts of a twelve-month plan
only. Page (advance column) and PDF (plan-amount and advance columns, and the sentence under the
table) read `is_twelve_month_period(period_start, period_end)` in `engine/periods.py` (page:
`lib/planPeriod.ts`, tested against the same periods): a period whose last day is the day before the
next anniversary of its first day, the longest period a plan may have, is a year, and a twelve-month
plan keeps its original wording; a reprint renders today's spelling of that boilerplate (owner decisions on #50 of
2026-11-11 and #619 of 2026-11-13), while the stored lines, the frozen snapshot and a PDF that was handed out earlier
stay as they were.

| Plan period | Plan amount heading | Advance heading |
|---|---|---|
| 01.01.–31.12.2026, 01.07.2026–30.06.2027, 15.07.2026–14.07.2027 | `Planbetrag (Jahr)` | `Jahresvorschuss` |
| 01.07.–30.09.2026 (3.000,00 €) | `Planbetrag (Zeitraum)` | `Vorschuss im Zeitraum` |
| 15.03.2026–28.02.2027 (twelve calendar months touched, twelve installments, not a year) | `Planbetrag (Zeitraum)` | `Vorschuss im Zeitraum` |

The draft editor's `Geplant (Jahr)`, `Jahresbetrag` and `Rücklagenzuführung (Jahr)` are not part of
this rule. A finalized short plan downloaded again shows the new headings; its stored lines and
frozen snapshot are unchanged.

The short-plan count and the owners' share are separate factors, never multiplied twice: the
installment keeps its amount and goes whole to the owner on its due date (M6 §2.2, #898). Karl until
15.08., Lena from 16.08. on a plan of 3.000,00 € for July–September, due on the 1st: July (due
01.07.) and August (due on Friday 01.08.2025) are Karl's, 2.000,00 €, September (due on Monday
01.09.) is Lena's, 1.000,00 € (before #898: 1.483,87 € and 1.516,13 € by owner days). Continuing co-owners
keep the cents of their plan line: with lines of 1.500,01 € and 1.499,99 € on one unit and the first
co-owner selling on 16.08., the second owes exactly 1.499,99 €, because the dated charges the
settlement divides the line by now sum to the line itself.

**First and last month of a mid-month plan (#662, #898).** The installment of a month the plan starts or
ends in keeps its amount and goes whole to the owner on its due date, and that due date lies inside
the plan period (owner decision of 2026-11-28 on #898; M6 §2.2): the due date of the first installment
moves to the plan's first day when the regular one lies before it, and on to the next working day when
that day is a Saturday, a Sunday or a public holiday of the property's state (§ 193 BGB); the due date
of the last installment moves to the plan's last day when the regular one lies after it (not
shifted). Plan 15.07.–10.09.2026, 3.000,00 € (3 × 1.000,00 €), due on the 1st: July is due on
Wednesday 15.07., August on Monday 03.08., September on 01.09. Unit sold with effect from 10.07. or
15.07.: the seller owned no due date and owes nothing, the buyer owes 3.000,00 € in the owner
account, in dunning, as the only debtor of the three rows of „Hausgeld buchen“ and as the settlement's plan Soll (before #662 the seller
was charged 290,32 € of July). Sold with effect from 20.07.: the seller owns July's due date and owes
July, 1.000,00 € (before #898 the 17 plan days of July were shared, 294,12 € and 705,88 €), the
buyer owes August and September, 2.000,00 €. Sold with effect from 05.09., after September's due
date 01.09.: the seller owes all three, 3.000,00 € (before: 2.400,00 € / 600,00 €). With due day 25
September's regular due date 25.09. lies after the plan end, so it is due on 10.09.: the owner on
10.09. owes it, a unit sold with effect from 20.09. leaves it to the seller, one sold with effect
from 10.09. gives it to the buyer. A plan that begins on Saturday 15.08.2026 has its first
installment due on Monday 17.08. A plan inside one month has one installment, due on the plan's first
day (or its last day when the due day lies after it) and owed whole by the owner on that day. The
planned reserve schedule and the planned reserve Soll (#401) are not affected: both follow the plan's
frozen owner cells, not a dated walk.

A finalized plan keeps its frozen lines, its stored `monthly_amount` and its snapshot, and
finalized settlements are not corrected (GoBD). The owner account and the Hausgeld offer are
derived (ADR-0009) and read the frozen `planned_amount`, so a short plan finalized before #602
shows its full planned amount there; no organization held such a plan (owner decision of
2026-11-12), so nothing is corrected. The settlement engine is `m4.8.0`: a draft recomputed under
`m4.7.0` or later over a short plan can differ by one cent per owner from `m4.6.0`, where the
proportional division moved a cent away from a continuing co-owner, and a draft recomputed under
`m4.8.0` over a plan that starts or ends mid-month moves the plan Soll of an owner who sold before
the plan start or buys after the plan end (#662); a draft recomputed under `m4.13.0` gives each
installment whole to the owner on its due date (#898, §5.3a); the version-gated PDF sentences read "at least"
a version and are unchanged.

### 5.4 Economic Plan Snapshot

`economic_plan.snapshot_payload` is canonical like the M3 payload: frozen plan inputs (planned costs per category, reserve contribution, keys, MEA basis per unit) + result (per-owner annual/monthly advance). Hashed (`snapshot_sha256`) → a resolved/finalized plan is reproducible and immutable (same mechanics as M3 §1.8).

### 5.5 A correction plan starts as the plan it corrects (#1076, #1225)

`POST /api/economic-plans/{id}/correction` (`EconomicPlanService.create_correction_run`) creates the draft with the
header of the finalized plan (property, mandate, period, due day, reserve) and, in the same transaction, a copy of every
`economic_plan_line` of it: all columns but the id, the plan and the creation time, in the same `sort_order`. The draft
therefore shows the same positions, keys, amounts and owner advances as the plan it corrects, and a copy that fails
leaves no draft and no `superseded_by_id`. What the editor of the page shows is not the lines but the inputs the plan
was calculated from: the draft starts with `snapshot_payload.draft_inputs` (the key the prior-year adoption uses
already), the `planned_costs` and `reserve_contribution_total` of the attested data basis of the finalized plan
(`financial_input_coverage.values`: category ids, cost groups and amounts as confirmed, in the order they were typed).
A plan that was frozen without such a data basis (older data; the product no longer finalizes one) has lines and no
`financial_input_coverage`: its draft gets the same `draft_inputs`, rebuilt from the lines it copied, so that the
editor never opens empty over a draft that holds positions. Every `PLANNED_COST` line is one position (category id and
code, label, key, the amount as `1200.00`, in `sort_order`); a position of 0,00 € is a position and is kept; the cost
group is `NICHT_UMLAGEFAEHIG` where the line says so (its `cost_group`, or its note „nicht umlagefaehig“, which is all a
calculated line keeps of it) and `UMLAGEFAEHIG` otherwise; the reserve is the amount of the `RESERVE_CONTRIBUTION`
line. A plan without any line was never calculated: its positions are unknown, not none, so its draft gets no inputs
and an empty editor. The data basis is not copied: the draft needs its own „Datengrundlage bestätigen“, and „Berechnen“
and „Finalisieren“ calculate the lines again from the inputs, so a changed ownership history shows in the corrected
plan, not in the advances that the draft carried over. The plan it corrects changes in one column, `superseded_by_id`
(ADR-0003): its lines, snapshot, digest, PDF and Hausgeld Soll stay, also after the correction is finalized. A draft
charges no Soll whatever lines it holds: only a finalized plan has one (`PaymentService.unit_account`).

„Berechnen“ never replaces the positions of a correction draft with none. A correction draft is a draft that a
finalized plan names in its `superseded_by_id`; `POST /api/economic-plans/{id}/compute` of such a draft that holds
`PLANNED_COST` lines (copied from the plan it corrects, or calculated since), asked for no position at all, answers 422
`plan_positions_missing` („Ohne Position kann der Wirtschaftsplan nicht berechnet werden. …“) before anything is
written: the lines, the inputs and the status stay. A silent result would be wrong there: it would replace every
position of the plan it corrects with none and show advances of 0,00 €, and an editor that lost its rows cannot be
told from a manager who means a plan of the reserve alone. Every other draft calculates as asked: a new draft, a plain
draft that was calculated with positions and is switched to the reserve alone (7.200,00 € of positions calculated, then
none and a reserve of 1.200,00 €: 100,00 € a month on one unit with 1000/1000 MEA), and a correction draft that holds no
position line (the plan it corrects had none). `finalize` takes the inputs it is given as before; the page offers
„Finalisieren“ only for a calculated editor.

Example: three positions of 1.200,00 €, 800,00 € and 500,00 € (2.500,00 €, one owner: 4 × 208,34 € and 8 × 208,33 € a
month); the correction draft shows the same three; the first changed to 1.250,00 € and finalized gives 2.550,00 € (12 ×
212,50 €), and the first plan still totals 2.500,00 € and is „Ersetzt durch Korrektur“. The same holds for a plan frozen
without a data basis: 1.200,00 € and 6.000,00 € (7.200,00 €, 600,00 € a month) is opened and calculated without an edit
at 600,00 € a month; the first changed to 2.400,00 € gives 8.400,00 €, 700,00 € a month. No migration, no new column or
field; the response of the route lists the copied lines.

---

## 6. Asset Report (§ 28 IV WEG) — MVP Scope [§18/domain, not unilateral]

### 6.1 What § 28 IV WEG Requires

Since the WEG reform, the administrator (Verwalter) must, **after the end of the calendar year**, prepare an **asset report** containing:
1. the **status of the maintenance reserve**, and
2. a **statement of the essential common assets** (essentially: bank account balances, receivables, and liabilities of the community).

SDD §11 confirms: "The asset report contains **at least** the status of the maintenance reserve and a statement of the essential common assets (receivables/liabilities of the community)."

### 6.2 What M4 Can Deliver Cleanly Now vs. What Stays Manual/Later

A **strict delimitation** is called for here — the current data state (M0–M3) determines what works automatically. The domain scope is the owner's decision, confirmed on 2026-12-09 (SDD §18, ADR-0008); the table shows the data state of M4 and the handling that follows:

| Component (§ 28 IV) | Data situation today | M4 MVP handling |
| --- | --- | --- |
| **Status of the maintenance reserve** | **Available/derivable** (§3.3: opening balance + contributions − withdrawals = closing balance; contributions from `ERHALTUNGSRUECKLAGE` `cost_entry`s). | **Works now** — from the reserve development (§3.3). Opening balance/withdrawals manual in M4 (F4-4/F4-5). |
| **Bank account balances** | **`bank_account` exists as an M1 anchor but has NO balance/booking columns** (model comment: "model anchor: schema + FK only; full implementation in M6"). No bank statement import (SDD non-goal). | **Manual key-date balance per account** in M4 (input path §6.3); real balances with booking logic only in **M6**. **[F4-8, decided]** |
| **Receivables** (e.g., Hausgeld arrears) | **Not modeled** (open items = `OpenItem` is M6/M7). | **Manual entry** in M4, to be replaced by proposals from the bookings (§6.4). **[F4-9, decided]** |
| **Liabilities** (e.g., outstanding supplier invoices) | **Not directly modeled** (a `cost_entry` is a cost item, not a payment status; payments M6). | **Manual entry** in M4, to be replaced by proposals from the bookings (§6.4). **[F4-9, decided]** |

### 6.3 Input Path for Bank Account Balances in M4

`bank_account` has no balance column. Two clean options, **without** anticipating M6:

- **(A) Key-date balance in the asset report snapshot (recommended for the M4 MVP):** When creating the `VERMOEGENSBERICHT` run, the clerk (Sachbearbeiter) captures a **manual key-date balance** (as of period end) per `bank_account`. This is frozen into the `snapshot_payload` and disclosed as a `BANK_BALANCE` line. **No** schema addition to `bank_account` (that belongs to the M6 booking logic). Advantage: does not anticipate M6; the report remains a frozen key-date voucher.
- **(B) Balance column/movement table on `bank_account`:** premature — that is M6 scope (payments/tenant ledger (Mietkonto)). **Not** in M4.

> **[F4-8, decided]** Input path for bank account balances: (A) manual key-date balance in the report snapshot, confirmed 2026-12-09 with ADR-0008 (it is an administrator statement without automatic account reconciliation — bank import is explicitly a non-goal of phase 1, SDD §3).

### 6.4 Receivables/Liabilities in M4

**[F4-9, decided] — question 7 of #785.** Since neither open items (`OpenItem`, M6/M7) nor the payment status of supplier invoices (M6) were modeled when M4 was designed, M4 could not determine receivables/liabilities automatically. The options were:
- **(a) Manual capture** as free items in the asset report run (`RECEIVABLE`/`PAYABLE` lines, frozen into the snapshot) — the MVP-pragmatic way.
- **(b) Deliberately postpone to later (M6/M7)** and show in the asset report a **clearly marked placeholder** („Forderungen/Verbindlichkeiten: in dieser Ausbaustufe manuell zu ergänzen / folgt mit M6" — receivables/liabilities: to be added manually at this stage / follows with M6) instead of feigning an incomplete automatism.

**Decided (owner decision of [2026-12-01](https://github.com/itskeKs/verwalino/issues/785#issuecomment-7327296968), confirmed 2026-12-09, ADR-0008 decision 3):** neither option alone. The Vermögensbericht proposes receivables (open Hausgeld and open special-levy amounts) and liabilities (unpaid costs) from the bookings and the administrator confirms them; manual entry alone is not the target. **Not built yet (#1053):** until it lands, (a) applies, with a clear note in the PDF that these values are **administrator statements** and not an automatic receivable/liability balance derived from bookings.

### 6.5 Asset Report Data Model

As `settlement_run` `run_type='VERMOEGENSBERICHT'` (§1.1), property-wide (`unit_id` etc. NULL), with holdings `settlement_line`s (additive `line_type` values, §3.2/§6): `RESERVE_OPENING`/`RESERVE_CONTRIBUTION`(Σ)/`RESERVE_WITHDRAWAL`/`RESERVE_CLOSING`, and for the report: `BANK_BALANCE`, `RECEIVABLE`, `PAYABLE` (in the same CHECK extension). The `snapshot_payload` carries the complete, frozen statement. **No** expected/actual (Soll/Ist) logic (no `balance`).

> **[§18/domain F4-10] Key date/period of the asset report.** § 28 IV: "after the end of the calendar year". M4 takes the **key date = `period_end`** (usually 31.12.). Whether a deviating fiscal year is permissible/customary must be domain-accepted.

---

## 7. Mixed Property — Cleanly Separate Owner Side (M4) and Tenant Side (M3)

A mixed property (`property.management_type='MISCH'`) remains **one** property; the same unit produces **both** settlements **independently** (SDD §5):

- **Tenant side (M3, done):** per rented unit one `BK_MIETER` run per lease (allocable costs only, `tenant_distribution_key`, `apportionable_tenant_amount`). Vacancy → owner residual item (M3 `vacancy_attribution`).
- **Owner side (M4):** **one** `WEG_JAHRESABRECHNUNG` run for the whole property (all cost groups, `owner_distribution_key`/MEA, settlement balance, reserve), per-owner lines.

**Separation discipline (invariant I4-M):** The same `cost_entry` flows into **both** spheres, but via **separate** fields and **separate** engine modes:
- The tenant sphere reads `tenant_distribution_key` + `tenant_apportionable` (+ possibly `apportionable_tenant_amount`) → M3 engine.
- The owner sphere reads `owner_distribution_key` (+ `cost_group`/`reserve_relevant`) → M4 engine.
- A `NICHT_UMLAGEFAEHIG` item (e.g., administrator costs) appears in the WEG settlement (owner), **never** in the tenant operating cost statement — this is already M3 invariant I-F and is mirrored in M4: reserve contribution and non-allocable costs **never** in `BK_MIETER` lines.

There is **no** artificial splitting of the property; the two runs are independent `settlement_run`s with different `run_type`, both from the same property, both from the same `cost_entry`s, but via disjoint fields.

---

## 8. PDF Outputs (WeasyPrint Pipeline)

Three new PDFs via the **WeasyPrint** pipeline created in M0 and proven in M3 (`app/core/pdf.py`, `render_pdf`). **Strictly separate from the engine** (SDD §16): the PDF layer reads only the **finalized** result (lines + snapshot/display names), recomputes **nothing** (test: PDF values == line values, like M3 `settlement_pdf`).

Recipient wording in these PDFs, dunning letters, meeting minutes and resolution-register
extracts explains the document rather than referring to development specifications or layout
approval. The economic plan remains a proposal for a resolution, not a resolution itself;
manually declared asset values remain marked as “Verwalter-Angabe”, not booking balances.
New reserve opening/withdrawal notes refer to the reserve ledger. When rendering historical
asset reports, the two exact former “in dieser Ausbaustufe manuell erfasst” notes are displayed
as administrator statements. Stored lines, finalized snapshots, checksums and retained original
files are never rewritten for this wording change.

### 8.1 Hausgeld/Annual Settlement (per Owner)
Formal WEG requirements (SDD §11): property + settlement period; owner + unit(s); **total costs per cost category** (property-wide); **applied key** per item; owner's **MEA share** per cost category; **separate subtotals** allocable/non-allocable/reserve; **expected advance payments** (plan); **settlement balance** (additional payment/credit, resolution-relevant, highlighted); **reserve development**; snapshot checksum/engine version (as in M3). Note that the subject of the resolution is the settlement balance (WEMoG).

### 8.2 Economic Plan
Plan amount per category (+ subtotals allocable/non-allocable/reserve); per-owner annual advance + the **monthly Hausgeld installments** (one amount, or the two amounts of a largest-remainder split with their months, §5.3a, which the sentence under the table names as well, #978); reserve contribution separate; note „Vorschlag/Unterlage für die Beschlussfassung, kein Beschluss" (proposal/document for passing a resolution, not a resolution) (SDD §10). The plan-amount and advance headings follow the plan period (§5.3a).

### 8.3 Asset Report
Status of the maintenance reserve (with development); bank account balances (key date); receivables/liabilities (manual, with origin note, §6.4); key date = `period_end`. **Clearly marked note** on which values are manual administrator statements (no automatic derivation from bookings) — transparency instead of feigned correctness.

### 8.4 [§18/domain F4-11] Exact Layouts + § 35a EStG
As in M3 (O3-4): the **exact PDF layouts** for all three WEG documents are a [§18/domain]/product question (SDD §18 names "exact PDF structure … Hausgeld settlement and asset report"). M4 provides **all data** in structured form; the final layout (including a possible **§ 35a EStG disclosure** of household-related services/craftsman services per owner — SDD §18 explicitly open) must be agreed on the domain side. **Provisionally** a functional, WEG-complete standard layout without § 35a disclosure; the § 35a disclosure is a delimited add-on module that requires domain acceptance.

---

## 9. Synthetic Golden Tests (Objective M4 Benchmark)

There are **no** real WEG sample settlements. Test cases are **synthetic**, derived from the legal rules + **hand-calculated** expected results (every cent), exactly like M3 §9. Both test types are binding for M4 acceptance; they run against the **pure engine** (highest test density) and against the service/PDF.

### 9.1 Golden Tests (Hand-Calculated Expected Results)

1. **Trivial MEA distribution:** WEG, 3 units (MEA 500/300/200 of 1000), 1 non-allocable cost category (administrator costs 3000,00 €/year, MEA), full year, no change. Expected: 1500/900/600 €. Tests the owner MEA key + Σ == total.
2. **Settlement balance (core, hand-calculated):** WEG, 2 units (MEA 600/400), actual costs total 10.000,00 € (MEA → 6000/4000); economic plan expected advance payments 5500/4200. Expected: balance owner A = 6000 − 5500 = **+500,00 € additional payment**; B = 4000 − 4200 = **−200,00 € credit**. Tests §2.1 exactly (actual − expected, **not** actual − paid).
3. **Separation of allocable/non-allocable/reserve:** WEG with one cost category from each group (garden maintenance `UMLAGEFAEHIG`, administrator `NICHT_UMLAGEFAEHIG`, maintenance reserve contribution `reserve_relevant`). Expected: three separate subtotals per owner; reserve contribution **not** in `OWNER_COST_TOTAL`/balance. Tests §3.
4. **Reserve development:** opening balance 20.000,00 €, contribution 6.000,00 €, withdrawal 8.000,00 € (repair) → closing balance 18.000,00 €. Tests the invariant start + contribution − withdrawal == end; escalation on an artificially inconsistent closing balance.
5. **Owner change within the year (day-accurate):** unit sold 30.06.→01.07. (2025, not a leap year), one MEA cost category for the full year. Expected: seller 181/365, buyer 184/365 of the unit share; Σ = unit share (no phantom day, ADR-0004/0006 mirror). Tests §4.3.
6. **Co-ownership:** unit with two fractional owners (`mea_share` 0,6 / 0,4), MEA cost category. Expected: unit share further distributed exactly by 0,6/0,4, largest remainder sum-exact. Tests §4.3 second stage.
7. **Mixed property dual disclosure (close to exit):** mixed property; the same `cost_entry` set **independently** produces a `BK_MIETER` run (rented unit, allocable only) **and** a `WEG_JAHRESABRECHNUNG` run (all units/owners, all groups, balance, reserve). Tests §7: administrator costs **only** in WEG, never in operating costs; Σ consistency of both spheres.
8. **Economic plan → monthly installments:** planned costs 11.999,00 € + reserve contribution 1,00 € = 12.000,00 €, MEA 600/400 → annual advance 7200/4800 → monthly installments 600,00/400,00 €; and an "uneven" case (annual advance 7201,00 € → 12 installments via largest remainder, Σ installments == 7201,00 €). Tests §5.3 + ADR-0007 basis.
9. **Snapshot/hash determinism:** scenarios 2 + 7 finalized twice (identical inputs) → identical `snapshot_sha256`. Tests the M3 §1.8 mechanics for M4 payloads.
10. **Service period crossing the year (#403), engine `m4.6.0` to `m4.14.0`, and since `m4.15.0` for heating, hot water and legacy chains:** building insurance 3.650,00 € for 01.07.2024–30.06.2025, one unit/owner. Expected: 1.840,00 € (184/365) in the 2024 settlement and 1.810,00 € (181/365) in 2025; also 1.200,00 € for 01.07.2025–30.06.2026 → 604,93 €/595,07 €, and two units with an owner change at the year boundary summing exactly per unit across the years (§4.3.2).
11. **Short plan (#602):** 3.000,00 € for 01.07.–30.09.2025, one unit/owner → 3 × 1.000,00 € on plan, ledger and statement; 1.000,00 € over three months 333,34/333,33/333,33; one month 3.000,00 €; a year end inside the plan; first and last month partly covered; thirteen touched months → twelve; a transfer on 16.08. (Karl 1.483,87 €, Lena 1.516,13 €); co-owner lines 1.500,01 €/1.499,99 € keep their cents (§5.3a).
12. **Co-owner shares (#404):** two units of 500 MEA, Anna alone in unit 1, Bernd 50 / Carla 50 in unit 2 → 500,00 / 250,00 / 250,00 (0,5 / 0,5 and 60 / 40 equal 0,6 / 0,4); a July joiner (Anna 0,5 all year, Bernd 0,5 from 01.07.) → 747,95 / 252,05; 0,7 / 0,3 from July → 848,77 / 151,23; a sole owner weighs 1 for any stored share in a span before the key date, on the key date only an empty share, 1 and 100 are accepted (#747); 0,6 / 0,3, 60 / 30, 1 / 1, 33,33 × 3 are refused naming the unit and the first wrong span, thirds as stored are accepted (§4.3.3).
12. **Mid-month plan edges (#662):** 3.000,00 € for 15.07.–10.09.2026 → 3 × 1.000,00 €; sold 10.07. seller 0,00 €/buyer 3.000,00 €; sold 20.07. seller 294,12 €/buyer 2.705,88 €; sold 05.09. seller 2.400,00 €/buyer 600,00 €; sold 20.09. seller 3.000,00 €/buyer 0,00 €; ledger, dunning, Hausgeld offer and settlement Soll agree (§5.3a).
13. **Costs by payment (#903, engine `m4.15.0`):** `backend/tests/engine/test_golden_weg.py` class `TestGolden11PaymentYear`: insurance 3.650,00 € for 01.07.2024–30.06.2025 paid 15.07.2024 → 3.650,00 € / 0,00 €; Hausmeister 500,00 € / 700,00 €; Gartenpflege 0,00 € / 480,00 €; cap, also with a declared payment and a later bank line (480,00 € + 480,00 € refused); reserve financing 0,00 € / 2.000,00 € and the rest of a financing above the first payment; heating 1.932,00 € / 5.733,00 € with the insurance in the same run (Gesamtkosten 5.582,00 € / 5.733,00 €); two consecutive years add up to the payments; uneven split over units to the cent; legacy chain 1.840,00 € / 1.810,00 €; a payment of a closed year caught up: 7.000,00 € + 1.200,00 € = 8.200,00 € (§4.3.2). The transition across finalized statements: `backend/tests/test_weg_cost_payment.py` (insurance 1.200,00 € paid 15.12.2024 → 8.200,00 € in 2025; insurance 3.650,00 € by days 1.840,00 € / 1.810,00 € and 2024 corrected → 1.840,00 €; a declaration before the year refused; the cap message for 480,00 € and 480,00 €) and its folds without a database.

Each golden test checks **not only the final total** but the **individual line amounts, key base values, subtotals, balance, and reserve development** against the hand calculation (otherwise a compensating double error slips through — M3 discipline).

### 9.2 Property-Based Invariants (Hypothesis, over Random Inputs)

- **I4-A "Σ owner shares == total costs":** per item `Σ over owners distribute_amount(...) == G − net reserve financing` exactly (ADR-0005, mirrored to owners; §4.5).
- **I4-B "MEA sums coherent":** Σ of the MEA weights used == total MEA basis; for co-ownership, the `mea_share` of a unit's co-owners add up to 1 or 100 within the rounding of the stored shares, else the calculation is refused (F4-7, §4.3.3).
- **I4-C "Settlement balance == costs + planned reserve − expected advances":** for random actual costs, planned reserve and plan advances, per owner `settlement balance == owner_cost_total + plan_reserve_soll − plan_advance` exactly; **and** `Σ settlement balances == Σ actual costs + Σ planned reserve Soll − Σ expected advances` (no drift across owners).
- **I4-D "Reserve development consistent":** `closing balance == opening balance + Σ contribution − Σ withdrawal` exactly; reserve contribution **never** appears in `OWNER_COST_TOTAL`. Evidenced reserve financing is also excluded from owner costs (§4.5), without removing the withdrawal from the ledger.
- **I4-E "Owner time shares == 1":** for random `ownership_history` decompositions of a unit, the owner time factors sum exactly to 1 over the period (ADR-0004, mirrored).
- **I4-J "A unit's owners bear exactly the unit's share" (#404):** for random co-owner timelines with any positive share scale, the fractions of the owners active in each span add up to exactly 1, and over a unit's slices the owner time weights add up exactly to the service-period days inside the settlement period; for accepted scales each owner is charged within one cent of its exact share and Σ owners == cost (§4.3.3).
- **I4-F "Reserve/non-allocable never in tenant operating costs":** in no `BK_MIETER` run does a `RESERVE_*` or `NICHT_UMLAGEFAEHIG` item appear (mirror of M3 I-F, secures the sphere separation §7).
- **I4-G "Plan monthly installments sum-exact":** `Σ over the monthly installments == annual advance` exactly per owner; for every accepted plan period their count is `plan_instalment_count`, the Hausgeld ledger charges the same amounts, and Σ over all owners and months == the planned volume (§5.3a).
- **I4-H "Determinism" + "Consistency payload ↔ lines":** same input twice → identical canonical payload + hash; Σ/values of `snapshot_payload.result` == Σ/values of `settlement_line`.
- **I4-I "Adjacent year windows telescope":** for a service period crossing a year boundary and random gross amounts/unit mixes, the two adjacent yearly settlements' `cost_total`s sum **exactly** to the gross amount, and within each settlement Σ owner shares == windowed total (§4.3.2).

These invariants hold for **any** valid input (not only the examples) and are the objective, model-independent benchmark.

---

## 10. Implementation checklist

> M4 is built as a correctness-critical step, because the settlement balance and the owner distribution are correctness-critical. Order as in M3: **engine first (pure functions + tests), then persistence/snapshot, then service, then API, PDF last.** **Prerequisite:** the human has confirmed the [DECISION]s (§11) and ADR-0007/0008. No commit before that. **All 227 existing tests stay green** (additive).

### 10.1 Engine as Pure Functions (First, Highest Test Density)
- [ ] Extend `app/engine/types.py`: `OwnerCover`/`build_owner_cover` inputs; `WegSettlementInput` (property-wide, `cost_positions` with `owner_distribution_key`, `reserve_relevant`/`cost_group` per item, `owner_periods` with `mea_share`, plan expected advance payments (Soll) per owner, reserve opening balance/withdrawals); `WirtschaftsplanInput`; `VermoegensberichtInput`. **Reuse**, do not duplicate: `UnitInput`, `OwnerPeriodInput`, `distribute_amount`, `time_factor`, `CoverPeriod` concept.
- [ ] `app/engine/periods.py`: `build_owner_cover(unit_id, period, ownership_history)` — day-accurate owner slices (co-ownership: several simultaneous slices with `mea_share`), gapless (ownership gap → escalation, no vacancy concept here). Tests I4-E + day-inclusive changes (mirror of the M3 edge cases).
- [ ] `app/engine/weg.py` (new): `compute_weg_jahresabrechnung(inp) -> WegResult` — distributes each item across the owner cover by `owner_distribution_key` (two stages for co-ownership), sums per owner, forms subtotals (`cost_group`), treats `reserve_relevant` as reserve contribution (not costs), subtracts the plan Soll → **settlement balance**, builds the reserve development. **Fail-loud validation** (ownership gap, missing MEA, inconsistent reserve, missing plan Soll). Uses `distribute_amount` (ADR-0005).
- [ ] `app/engine/wirtschaftsplan.py` (new): `compute_wirtschaftsplan(inp) -> PlanResult` — planned costs + reserve contribution → per-owner annual advance (MEA) → **12 monthly installments** (largest remainder, E4-3). Tests I4-G.
- [ ] `app/engine/vermoegensbericht.py` (new): `build_vermoegensbericht(inp) -> AssetReportResult` — reserve development + (manual) bank account balances + (manual) receivables/liabilities into holdings lines. No distribution math; only aggregation + invariant check (reserve).
- [ ] Extend `app/engine/snapshot.py`: `build_weg_snapshot_payload`, `build_plan_snapshot_payload`, `build_asset_report_payload` (canonical, money/ratios as strings, sorted — **reuse** `_m`/`_q` + `canonical_json`/`sha256_hex`). `run_type`/document type in the payload.
- [ ] Golden tests (§9.1) `tests/engine/test_golden_weg_*.py` (hand-calculated); property-based (§9.2) `tests/engine/test_invariants_weg.py` (Hypothesis).

### 10.2 Persistence & Snapshot (Afterwards)
- [ ] Models `app/models/economic_plan.py`, `economic_plan_line.py` (style of `settlement_run.py`/`settlement_line.py`: mixins, `Numeric`, `Mapped`, String+CHECK). Money as `Decimal`.
- [ ] **Migration `0012_m4_settlement_line_types`:** additive extension of the `settlement_line.line_type` CHECK by the new values (§3.2/§6.5); **new columns** `settlement_line.addressee_owner_profile_id` (FK→`owner_profile`, `RESTRICT`, NULL) and `settlement_run.economic_plan_id` (FK→`economic_plan`, `RESTRICT`, NULL). **The `run_type` CHECK stays unchanged** (values already in `0009`). `downgrade()` resets CHECK/columns.
- [ ] **Migration `0013_economic_plan_tables`:** `economic_plan` + `economic_plan_line` (CHECKs, FKs `RESTRICT` to `organization`, indexes §1.3/§1.4, `superseded_by_id` forward). Full CRUD grant for `app_rw` (trigger-only freeze, E3-5 line).
- [ ] **Migration `0014_m4_rls_policies`:** four policies per new table exactly in the pattern of `0010` (`NULLIF(current_setting('app.current_org_id', true),'')::uuid`, fail-closed).
- [ ] **Migration `0015_m4_immutability_triggers`:** ADR-0003 trigger (pattern `0011`) for `economic_plan` (freeze condition `status='finalized'`, only permitted change `superseded_by_id`) and `economic_plan_line` (parent plan `finalized` → every mutation forbidden). Trigger source text commented in detail; `downgrade()` drops trigger + function. *(For `settlement_run`/`settlement_line` the trigger is already in `0011` — the new columns `economic_plan_id`/`addressee_owner_profile_id` may need to be added to the "content-bearing, frozen from finalized" column list of the existing trigger: **update the trigger function in `0012` via `CREATE OR REPLACE`**, additive.)*
- [ ] Extend `TENANT_TABLES` in `tests/test_rls_coverage.py` by `economic_plan`, `economic_plan_line`.
- [ ] Repository `app/repositories/economic_plan_repo.py` (style of `settlement_repo.py`): active query (`superseded_by_id IS NULL`), read aggregation (prior-year actuals per category as plan suggestion). Extend `SettlementRunRepository` by the WEG read aggregation (owner/MEA data per property — `ownership_for_property` already exists; add `owner_profiles_for_property` if needed).

### 10.3 Service (Snapshot/Finalize Atomic)
- [ ] `app/services/weg_settlement_service.py` (or extend `SettlementService` by WEG paths, style of `settlement_service.py`): `create_weg_draft`, `compute` (WEG engine; load + freeze the plan expected advance payments (Soll) from `economic_plan`), `set_reserve_inputs` (opening balance/withdrawals, F4-4/F4-5), `finalize` (atomic, analogous to M3), `create_correction_run` (reversal/new). **Read boundary `db_exclusive_to_engine_inclusive` for `ownership_history` as in M3** (ADR-0006 — the helper exists).
- [ ] `app/services/economic_plan_service.py`: `create_draft`, `compute` (plan engine), `finalize` (atomic), `create_correction_run`.
- [ ] `app/services/asset_report_service.py` (or within the WEG service): `create_draft`, `set_balances`/`set_receivables_payables` (manual, F4-8/F4-9), `compute`, `finalize`.
- [ ] `audit_event` actions: `settlement.weg.*`, `economic_plan.*`, `asset_report.*` (via the existing `AuditRepository`).

### 10.4 API (API-First, RBAC as in M0/M2/M3)
- [ ] `app/api/economic_plans.py`: `POST` (create plan, `require_write`), `POST /{id}/compute`, `POST /{id}/finalize`, `POST /{id}/correction`, `GET` (list/detail), `GET /{id}/pdf`. READ_ONLY: GET only. Foreign ID → **404**.
- [ ] WEG annual settlement + asset report: integrate into `app/api/settlements.py` (same `settlement_run` envelope) — new endpoints/parameters for `run_type=WEG_JAHRESABRECHNUNG`/`VERMOEGENSBERICHT`, or a dedicated router `app/api/weg_settlements.py`. Register the router in `app/main.py`.

### 10.5 PDF (Last, Strictly Separate)
- [ ] `app/templates/weg_jahresabrechnung.{html,css}` + `app/templates/wirtschaftsplan.{html,css}` + `app/templates/vermoegensbericht.{html,css}` and `app/services/*_pdf.py` (style of `settlement_pdf.py`) that render **only** from the finalized run/plan + lines (`render_pdf`, WeasyPrint). **No** recomputation. Tests: PDF values == line values.

### 10.6 Definition of Done for M4 (Handover to M5/M9)
- [ ] Engine extension pure (no DB/HTTP imports); `distribute_amount`/`time_factor` **reused**, not duplicated; `Decimal` throughout.
- [ ] **Golden tests §9.1 green** (hand-calculated, incl. settlement balance scenario 2, mixed-property dual disclosure scenario 7).
- [ ] **Property-based invariants §9.2 green** (I4-A to I4-H), esp. "Σ owner shares == total costs", "balance == actual − expected", "reserve development consistent", "reserve/non-allocable never in tenant operating costs".
- [ ] `economic_plan`/`economic_plan_line` with RLS (four policies, fail-closed) + ADR-0003 trigger (`finalized` immutable) + snapshot hash; existing `settlement_*` trigger additively extended by the new columns.
- [ ] `finalize` atomic (all three document types); `audit_event` for all operations; correction = new run (never mutation).
- [ ] WEG/plan/asset report PDF recomputes nothing; formal mandatory WEG information complete.
- [ ] RLS coverage test + `test_tenant_isolation` extended by the M4 tables; **all 227 existing tests stay green** (M3 operating costs unchanged).
- [ ] M4 exit objectively met: economic plan, annual settlement (with hand-calculated settlement balance), and asset report for a WEG can be generated as PDF; amounts **consistent** (golden + invariants).
- [ ] No **[DECISION]**/**[§18/domain]** item "guessed away" unmarked; provisional assumptions clearly labeled; domain acceptance (tax advisor/specialist attorney for WEG law) recommended.

---

## 11. Summary of Open Decisions (for the Human)

| # | Item | Type | Recommendation | When |
| --- | --- | --- | --- | --- |
| **E4-1** | Annual settlement + asset report as `run_type` of the same `settlement_run` envelope | [DECISION] | **same envelope** (M3-E3-6 line; mechanics done) | before M4 impl |
| **E4-2** | Economic plan as separate entity `economic_plan`/`economic_plan_line` | [DECISION] | **separate entity** (SDD §11/§13), same snapshot/trigger/RLS mechanics | before M4 impl |
| **E4-3** | Basis for plan advance payments: month-based (12 installments) vs. day-accurate | [DECIDED] | **month-based**; actual costs follow the year of payment (#787) | done, confirmed 2026-12-09 (ADR-0007) |
| **E4-4** | WEG annual settlement: one run per WEG (per-owner lines) vs. one run per owner | [DECISION] | **one run per WEG**, property-wide, `addressee_owner_profile_id` | at impl |
| **F4-1** | Soll source when no plan was resolved | [DECIDED 2026-12-09, #785 question 6] | plan required; the administrator records the plan or the continuing plan of the year before | done (ADR-0007) |
| **F4-2** | Settlement balance == actual − expected advance payment (not − paid) | [DECIDED 2026-12-09, #785 question 5] | so (prevailing opinion on WEMoG); the Spitze keeps the Soll of levies and reserve | done, confirmed 2026-12-09 (ADR-0007) |
| **F4-3** | Owner sphere distributes `gross_amount` (not tenant share) | [§18/domain] | so; accept special cases § 16 II WEG | before production |
| **F4-4/5** | Data source for reserve opening balance + withdrawals | [§18/domain] | M4 manual; M6/booking later | before production |
| **F4-7** | `mea_share` sum tolerance for co-ownership | [DECIDED 2026-11-14, #404] | shares are ratios; the calculation is refused when the active shares add up to neither 1 nor 100 (tolerance: the rounding of the stored shares, §4.3.3) | done |
| **F4-8** | Input path for bank account balances (asset report) | [DECIDED 2026-12-09] | manual key-date balance in the snapshot (no M6 anticipation) | done (ADR-0008) |
| **F4-9** | Receivables/liabilities in the asset report | [DECIDED 2026-12-09, #785 question 7] | proposed from the bookings, confirmed by the administrator; manual entry alone is not the target | decided; to be built by #1053 (ADR-0008) |
| **F4-10/11** | Key date/layout/§ 35a EStG disclosure | [§18/domain] | data ready; layout + § 35a domain/product | before production |

> **No self-certification (stance):** This design makes the economic plan, annual settlement, settlement balance, reserve development, and asset report **transparent, deterministic, and recomputable** (golden tests + property-based invariants as the objective benchmark). It **cannot** guarantee that a specific WEG settlement is court-proof, audit-proof, or resolution-proof in an individual case. The domain correctness (esp. the WEMoG settlement balance, separation of allocable/non-allocable/reserve, the scope under § 28 IV, § 35a EStG) must be accepted by a **tax advisor/specialist attorney for WEG law** before productive use.

---

## 12. What This Document Deliberately Does NOT Decide

- **Real payments/tenant ledger (Mietkonto) / Hausgeld account balances (actual advance payments `DERIVED`, bank account booking balances):** M6 (§2.4, §6.2).
- **Open items / receivables-liabilities automatism:** M6/M7 (§6.4 — in M4 only manual/open, to be accepted domain-wise).
- **Meeting / resolution register** (the economic plan is a document, not a resolution): M8 (SDD §10/§6.10).
- **§ 35a EStG disclosure** in owner settlements: SDD §18, delimited add-on module requiring acceptance (§8.4).
- **Exact PDF layouts / mandatory WEG texts:** SDD §18 (§8.4).
- **CO2 10-tier self-calculation, commercial-use pre-deduction (Gewerbe-Vorwegabzug):** M3 legacy items (M3 §5/§6), the owner side distributes `gross_amount` (§4.5).
- **Final legal acceptance:** tax advisor/specialist attorney for WEG law — cannot be replaced by this document.

## Maintenance reserve ledger (#36)

The reserve development now comes from a property ledger in the run's accounting
context, shared by WEG annual settlements and asset reports. The earlier manual
M4 source assumptions F4-4/F4-5 are superseded by this section. Investment of
reserve funds remains outside scope.

**Booking basis: cash by `payment.value_date`.** Planned reserve amounts are
obligations, not cash holdings. Confirmed reserve cost positions therefore no
longer count as reserve receipts. This is separate from the existing cost
allocation and WEMoG settlement-balance calculation; it changes neither.

- A current finalized plan supplies frozen MEA/co-owner weights. The central
  largest-remainder module distributes its reserve total to owner/unit cells,
  then the plan's monthly rates (twelve for a full year, one per plan month for a shorter plan, §5.3a),
  with stable ID ties and exact annual reconciliation.
  The ledger shows these as `PLANNED` entries, dated on the plan's start day in each plan month
  (clamped to the month's length and to the plan end), and a separate planned total.
- Booked `RUECKLAGENANTEIL` payments contribute their signed cash amount.
  `HAUSGELD_VORSCHUSS` represents combined Hausgeld: its reserve component is
  the payment multiplied by the UNIT's frozen annual reserve share divided
  by its total annual Hausgeld (all co-owner plan lines combined), rounded
  `ROUND_HALF_UP` once per movement, a deliberate ADR-0005 exception, unless the payment
  is exactly one instalment of the plan: a payment of the Hausgeld instalment of the month it
  pays (the month it names, else the month of its value date; the payer's own plan lines in
  the units, else all plan lines of the units) carries exactly the plan's reserve instalment of
  that month. The plan cuts its yearly reserve into instalments by the central largest-remainder
  split, so 1,000.00 euros of reserve are 83.34 euros for January to April and 83.33 euros for May
  to December, and the twelve bookings of „Hausgeld buchen“ carry exactly 1,000.00 euros, per
  owner (#1156, ADR-0005 amendment of 2026-12-07; the year ratio had rounded each month alone to
  83.33 euros, 999.96 euros together). A Storno or a refund of exactly an instalment carries its
  reserve instalment with the opposite sign. A part of an instalment, several, a lump sum, a
  refund of another amount and a payment of a month that is no instalment of the plan (before
  it, after its last one) use the year ratio. Historical
  ownership at the payment's value date maps the payer to the unit, including
  buyers and former owners paying with a value date in their ownership period.
  Only units owned on that date have their plan volumes combined. Nothing booked is rewritten
  and no frozen ledger changes (below). The cap of a unit correction
  (`reserve_contribution_headroom`, migration 0149) still reads the year ratio for every payment,
  so it can differ from these shares by up to one cent per booked month.
  For `n` payments at the year ratio, rounding differs from the sum of exact components by at most
  `n × 0.005 €`, strictly less without exact half-cent ties (HALF_UP
  attains the bound at ties). At a ratio of `6000/13000`, `12 × 433.33 €` gives
  `2,400.00 €` versus `2,399.98 €` when summed before rounding; `100 × 0.01 €` gives
  `0.00 €` versus `0.46 €`. Fractions are not redistributed between receipts.
  A separate reserve booking may cover the reserve part of the Hausgeld Soll.
  For each owner in a draft, let `H` and `R` be signed net Hausgeld and separate
  reserve cash by value date inside the run period, and `Soll` the sum of that
  owner's `OWNER_ADVANCE` lines in the run's plan. Soll and planned reserve use
  the run's `economic_plan_id`, or, without it, the single current finalized plan
  with exactly the same period. The shared paid-side formula is
  `R_c = min(max(R, 0), max(Soll − H, 0))`. Planned reserve is the sum
  of that owner's `PLANNED` rows from this plan. If the owner has Soll and `R_c > 0`, the ledger
  calculates `correction = max(0, R_c + Σ share(H) − planned reserve)`. Only a
  positive correction is subtracted as one negative `CONTRIBUTION` row dated at
  period end, with owner and reason; the payment rows remain intact.
  `Σ share(H)` includes actual manual payment assignments.
  Thus covered reserve fills the planned reserve first; only the remaining
  planned share is filled by Hausgeld-derived reserve. Excess means `R − R_c`
  and stays in full: H 4,200.00 + R 3,600.00 gives 3,600.00; H 7,800.00 + R 1,000.00
  gives 4,600.00; R 3,600.00 alone gives 3,600.00; H 4,200.00 + R 1,000.00 gives
  2,938.46; R 6,000.00 alone gives 3,600.00 because its covered part is capped
  at planned reserve (Soll 7,800.00, planned reserve 3,600.00).
  No such plan, missing owner Soll or `R_c = 0` means no correction, including
  Hausgeld-only overpayments and negative net reserve. A Vermögensbericht also measures
  the Rücklagenanteile against whole plan years where its history is plain (§2.4, #466). Frozen ledgers retain
  their stored amounts, including historical overcounts. Up to `m4.18.0`, late cash against a
  frozen period with a plan added `stored correction − correction(N)` as a separate
  `LATE_CASH` contribution at that period's end. The stored correction was the
  negative sum of that period's correction rows, including earlier late correction
  rows in later snapshots; only the first history snapshot per distinct run period
  counted. `N` combined frozen payment rows with current late cash and its actual
  credited Hausgeld share, using the frozen period's plan Soll and planned reserve.
  Late cash thus corrected legacy totals that lack a correction row; issued
  snapshots remain unchanged. From `m4.19.0` (§2.4, „The reserve ledger from the record“) no
  closed year is recomputed: what leaves the reserve for a share is the `out` of its entry in the
  payment record of the statement that counts it, booked in that statement's split row or in the
  pinned row of a take-back, and the old statements' late rows are countered, never changed.
  The ledger uses cash value dates, and since engine `m4.12.0` so does the paid side (§2.4):
  arrears assigned to an earlier year but paid in this period count as this period's Hausgeld cash
  in both.
  Without a determinable
  ratio (no usable finalized plan, no dated unit assignment or no positive annual
  Hausgeld denominator) at booking,
  the payment is accepted with `reserve_plan_unresolved` in its booking audit.
  Unresolved cash appears as “Ohne Planbezug” with its full signed payment amount,
  is excluded from reserve totals and blocks computation. Finalizing a covering
  plan resolves it only if the payer has a dated unit assignment and a positive
  annual Hausgeld denominator. Otherwise staff must use “Korrektur erfassen” →
  “Gebuchte Zuführung”, select “Zahlung ohne Planbezug”, and enter the reviewed
  reserve component and reason. This append-only, payment-linked correction
  resolves that booking; an unrelated total adjustment cannot clear it.
  The property/account and selected financial scope
  filter the source payments.
- `RUECKLAGENENTNAHME` is a counterparty-neutral payout type; it cannot be
  assigned to a tenant, owner or lease. Every booked payout reduces cash.
  Before booking, attach BOTH a confirmed funded cost receipt and an accepted
  resolution-register entry to the payment draft (`reserve_cost_entry_id` and
  `reserve_register_entry_id`). Missing either reference returns
  `RESERVE_PAYOUT_EVIDENCE_REQUIRED` and leaves the payment editable. The payment
  form requires both selections. Bank assignment without both references creates
  a draft and displays a German hint to complete its evidence on the payment.
  Imported drafts retain their bank amount, direction, value date and account
  while their evidence stays editable. An unbooked imported payout draft with
  incomplete evidence (none or one reference) and without a ledger entry can be released with “Zuordnung
  lösen”. The existing draft-discard endpoint retains scoped drafts as cancelled
  (legacy unscoped drafts are deleted) and resets the bank line to `NEU`, so it
  can be retyped or ignored. The retained cancelled draft keeps its bank reference.
  The confirmation returns to that account's bank transactions. A booked payout,
  a draft with both evidence references or a ledger entry, or a bank split with
  other active payments stays bound (`RESERVE_IMPORTED_DRAFT_BOUND`). Release and
  assignment serialize under the organization’s `financial-inputs` lock; the
  database guard also requires no booking stamps and the bank reset in the same
  transaction, and permits no other payment changes during cancellation. Release
  audits the payment and bank line, including the payment reference and previous
  bank status. The operator-only organization-erasure DELETE path bypasses the
  imported-draft guard for released and still-bound drafts; runtime roles cannot
  use the erasure setting to bypass it. Migration 0149 exempts the reserve guard
  from the retention catalog, so unbooked payments keep their "delete unless
  booked" rule; scope-bound drafts follow the existing immutable-binding
  retention and FK closure (0032/0147).
  Both references freeze with the booking; Storno retains them. Computing and
  finalizing retain the evidence guard as a second line for historical payouts. The link records
  the complete payout, never a resolution's authorized budget. Several active
  linked payouts and evidenced withdrawal/adjustment corrections share one cap
  across every predecessor and successor of a corrected cost receipt. The cap
  uses the current, non-superseded receipt's gross amount. A lower corrected
  amount retains existing bookings and their frozen references but prevents
  further funding beyond that amount. Unlinked payouts remain visible
  and block computation. No wording parsing or inferred payment date is used. Excluding funded costs
  from owner cost distribution remains follow-up #191; this change does not
  alter that distribution.
  A positive `ADJUSTMENT` only reduces this receipt chain's active net withdrawals
  (booked payouts plus withdrawal corrections and negative adjustments, minus
  earlier positive adjustments); it cannot create a contribution. Excess returns
  `RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS` with the allowed reduction in German.
  Zero adjustments are refused with `RESERVE_AMOUNT_INVALID` by the service and
  database. Negative adjustments add withdrawals within the existing gross receipt cap.
  A Storno that would leave the receipt chain with negative net withdrawals is
  refused with `RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS`; the German message names
  the excess positive corrections and asks the manager to reconcile them first.
  The reverse API maps a database-trigger refusal to the same 422 response and
  message as the service. The payment trigger locks the cost row with `FOR UPDATE`
  before checking the remaining withdrawals, as do the ledger and booking guards.
  The service and database guards use the same signed SQL total. Withdrawal and
  payout cap refusals also name the remaining amount in German.
- Cash refunds and reversal rows have their own signed value-date entries.
  Original bookings remain in their original cash period, even when reversed
  later. The existing Storno operation keeps the original value date; a real
  later refund is a new outgoing booking. Reversing a funded payout permits its
  corrected replacement to be linked. Combined receipts use the cash period's
  UNIT plan ratio; assigned arrears months do not select a different plan. Cash
  booked after a value year was frozen, including Storno with its original value
  date, enters the next open period as `LATE_CASH`, labelled “Nachträgliche
  Buchungen zum abgeschlossenen Jahr”. Each row retains its original value date.
  Its signed net amount is separate from current contributions, withdrawals and
  manual adjustments. Up to `m4.18.0` frozen payment IDs prevented repeated carry-over and legacy
  snapshots used their finalization cutoff; from `m4.19.0` the payment record decides which
  statement counts a movement, and a movement that the standing ledgers of the reserve list is never listed
  again (`λ − L`, §2.4: a late payment is listed by the first period without a finalized statement,
  a Storno by the period of its booking day, a withdrawal booked after the root of its year was
  finalized by a later period, and a ledger without entries lists nothing). Late Hausgeld uses the original value
  period’s frozen plan reference, including a superseded plan, not the next year’s
  ratio. A Storno of frozen Hausgeld negates the recorded original contribution
  exactly, even after later acquisitions or plan corrections. Late payouts still require funding
  evidence before computation.
  **Legacy cutoff limitation (statements up to `m4.18.0`):** a year finalized before this feature has no
  frozen payment IDs or reserve allocation for its receipts. Original cash booked
  on or before that year's `finalized_at` is excluded from automatic late cash;
  a Storno booked afterwards retains the old value date and is included once in
  the first open ledger. Its original is not added alongside it, and a Hausgeld
  Storno uses the available value-period plan rather than an unavailable frozen
  cash component. Operators must compare the imported closing balance, original
  booking and Storno against the bank evidence before attesting inputs. If the
  imported balance already includes the reversal, append an opposite signed
  “Sonstige Korrektur” in the open year for the automatically counted component,
  naming both payment IDs and the bank evidence in the mandatory reason. If it
  does not, retain the signed late component and correct only any documented
  allocation difference. Never edit the historical snapshot or book the original
  a second time. Automatic exclusion/manual queuing of these legacy Storni is
  not implemented.
- Opening comes from the immediately preceding finalized reserve snapshot (from `m4.19.0`
  the sum of the standing statements before the run, which differs from its closing by
  `opening_corrections`, §3.3, named in the note of the report's line „Erhaltungsrücklage
  Anfangsbestand“ as on the statement); a gap blocks automatic carry-over. Same-period report/settlement reuse requires
  the exact accounting scope. Prior-year scopes must be readable and either the
  same scope or whole-property WEG scopes with the same mandate. First-period
  opening starts at zero; an imported balance is an explicit reasoned opening
  adjustment only in the earliest period (`RESERVE_OPENING_IMPORT_ONLY`
  otherwise). While this first-year ledger is a draft, re-attesting the corrected
  total appends another audited `OPENING` entry for the difference, including a
  negative difference, with a reason and the current user. Each entry and its
  reason remain visible; the opening is their sum. For example, 5,000 → 5,500 →
  5,200 retains entries of 5,000, +500 and −300. Re-attesting an unchanged opening
  adds no entry and can refresh stale coverage; an explicit zero opening adjustment
  is refused with `RESERVE_AMOUNT_INVALID`. A missing reason returns
  `RESERVE_CORRECTION_REASON_REQUIRED`. The override API uses `amount` only for a
  signed difference. The alternative opening-total path sends `corrected_opening_balance` together with
  `expected_opening_balance`, without `amount`: the service first checks opening
  eligibility, compares the seen opening with the current ledger under the
  financial-input lock, then computes and stores the difference.
  A stale opening returns 409 `RESERVE_OPENING_CONFLICT` and asks the manager to
  reload; it never appends a second correction from a stale browser delta.
  The attestation forms show the current
  opening beside the corrected-total input and reason. Finalization freezes this
  import history (`RESERVE_PERIOD_FINALIZED`); later years cannot import another
  opening. Once any run of the same property and exact period in a compatible scope
  (the same scope or whole-property WEG scopes with the same mandate) has been finalized,
  including a superseded run, correction drafts refuse further opening imports
  while evidence-backed withdrawal and adjustment corrections remain available.
  A draft that reads a finalized sibling's ledger can still compute, re-attest
  the unchanged opening and attest non-reserve inputs. Only an actual opening
  difference is refused; these operations never append to the frozen ledger.
  The earliest period is
  the smallest `period_start` among non-superseded WEG annual settlement and
  asset-report runs for the property in the same scope, including whole-property
  WEG scopes with the same mandate. Drafts count too. An overlapping, non-identical
  non-superseded reserve period in a matching scope also blocks opening imports
  (`RESERVE_OPENING_IMPORT_ONLY`). Once an opening is imported,
  creating an earlier period or an overlapping, non-identical period in a compatible
  scope is refused (`RESERVE_OPENING_IMPORT_EXISTS`). Identical periods remain allowed
  for correction runs and the sibling run type. If no plan exists, an asset report shows planning as unknown,
  while dedicated reserve receipts and reasoned opening/other adjustments remain
  available; Hausgeld uses any finalized plan covering its cash date.
- `reserve_ledger_entry` retains append-only adjustments and funding evidence.
  `OPENING`, `CONTRIBUTION` and `WITHDRAWAL` corrections change those components;
  `ADJUSTMENT` adds a signed amount directly. Every entry requires a reason.
  Withdrawal and adjustment corrections require BOTH a confirmed cost receipt
  and an accepted registered resolution. Positive withdrawals and absolute signed
  adjustments share the confirmed cost's gross-amount cap with active booked payouts.
  Booked evidence references stay frozen after cost corrections or resolution challenges.
- A contribution correction requires `unit_id` belonging to the same property,
  a positive amount and a mandatory reason, with no payment, cost or resolution
  references. Its cap derives from the reserve share of booked net Hausgeld for that
  unit in the exact run period (IN receipts minus OUT refunds, net of Storno) and
  from what is already credited to the unit, summed with signs: automatic rows
  (including negative refund rows), earlier unit corrections and payment-specific
  assignments of that unit's Hausgeld. The zero floors below apply only to the
  first term of the formula; the second term keeps the signed difference.
  Raw headroom is `LEAST(GREATEST(0, S) - GREATEST(0, D + C), S - D - C)`,
  where `S` is the signed booked Hausgeld reserve share, `D` is its signed derived
  credit (using a payment-specific assignment when present), and `C` is the unit's
  contribution corrections. The API displays `GREATEST(0, raw)`, the amount accepted
  right now: IN 1,300 with 100 assigned followed by OUT 650 shows 300 even though
  500 can be corrected in two steps; the service and database guard refuse any
  correction above raw headroom. Direct reserve payments enter neither aggregate,
  with one limit on `S` for a split payer (since revision 0222): the headroom may not bring back
  the euros that the ledger's split-payer correction above removes. For a payer with
  `R_c > 0` in the run's own plan, her Hausgeld part (assigned or automatic shares plus manual
  corrections) is at most `planned reserve − R_c`. The room that is left,
  `max(0, planned reserve − R_c − Σ share(H))`, is distributed to her units by the planned
  reserve cells, and `S` of each unit is at most `D + room` (the difference `S − D` is what a hand
  assignment left open): Soll 7,800.00, planned reserve 3,600.00, 4,200.00 Hausgeld with
  1,000.00 assigned and 3,600.00 reserve leaves 0.00 (938.46 without the reserve payment);
  6,000.00 Hausgeld with 0.00 assigned and 1,800.00 reserve leaves 1,800.00 of the 2,769.23
  share. `R_c`, Soll and planned reserve are those of the ledger's rule above (net cash by
  value date in the run's period, the Soll of the plan's owner lines, no correction for a run
  without a plan of exactly its period, for an owner without Soll or with `R_c = 0`), so a
  Storno or refund of the reserve payment gives the Hausgeld-only headroom back. The correction of a payer without a unit
  and without Soll (§2.4, #917) has no unit and no `R_c` in the run's plan, so it enters neither aggregate: the headroom
  of a unit is what it was. A unit that
  changed hands inside the period is not dated here (#492). Frozen plan cells and the cash ratio use the same SQL helpers for automatic
  contributions, displayed headroom and the definer ledger guard. Plan selection is
  shared too: use the exact current plan or, for a partial-period asset report,
  the finalized plan covering each cash date. Multi-unit cash
  is allocated in cent-exact unit shares. Excess returns
  `RESERVE_CONTRIBUTION_EXCEEDS_BOOKED`; nonpositive corrections return
  `RESERVE_AMOUNT_INVALID`. If a later Storno removes the backing for an existing
  unit correction, draft computation/finalization refuses the unsupported contribution
  with the same cap code and a message naming the unit. The reversal and retained
  correction history remain intact. Before any compatible run of that exact period
  has been finalized (since #1143: while the run of the correction is a draft that no finalized statement lists it in; see
  below), the manager can reduce or delete the unit correction with a
  mandatory reason (owner decision 2, 2026-11-02). This appends a negative
  `CONTRIBUTION` referencing the original through `reverses_entry_id`; it never
  changes or deletes a retained row. Success returns 201 and an audit event with
  actor, reason, old and new remaining amounts. Repeated changes use the
  original amount plus all its retained counter-entries. Owner decision #223
  also permits restoring a reduced correction, including from zero, with a new
  positive, reasoned counter-entry. A positive remainder must be at most the
  original amount and at most raw headroom plus the current amount, from the
  same headroom function (`RESERVE_CONTRIBUTION_EXCEEDS_BOOKED`, naming a positive
  limit). When no positive remainder is possible, the same response on the service
  and database-guard paths says “Für diese Korrektur ist kein positiver Restbetrag
  mehr möglich. Bitte verwenden Sie „Korrektur löschen“.” The named action is
  available in the reduction dialog and retains the reason and counter-entry.
  Thus 300.00 → 100.00 → 300.00 keeps the original 300.00, the -200.00
  reduction and a new +200.00 with reason “Versehentlich verringert”; 400.00
  is refused even when raw headroom would cover it. If current booked backing
  allows only 200.00, restoration stops at 200.00 instead. The existing financial
  lock serializes changes with Hausgeld bookings/reversals, including direct
  inserts protected by the guard. Migration 0154 changes no retained rows or
  audit evidence; its downgrade refuses existing positive counter-entries.
  Deleting releases the entire remainder even if other corrections still lack
  backing; this lets each unsupported correction be reconciled in turn. Once all
  are reconciled, raw headroom returns to zero and finalization is possible.
  `POST .../reserve-ledger/overrides/{entry_id}/reduce` accepts `reduced_to` and
  `reason`; `POST .../reserve-ledger/overrides/{entry_id}/delete` accepts `reason` and
  creates the full reversal with status 201, without relying on a DELETE body.
  Both use `ReserveLedgerService.reduce_contribution`:
  deleting a 300.00 EUR correction appends -300.00 EUR and records exactly one
  `reserve.contribution_reduced` event with old amount 300.00, new amount 0.00,
  actor, reason and both entry references. Increases instead record one
  `reserve.contribution_restored` event with the same reference/payload structure;
  earlier reduction events remain unchanged. A direct SQL counter-entry is outside
  the supported application path and creates no such event; the guard still
  enforces ledger integrity. See the [audit boundary](architecture.md#contribution-reduction-audit-path).
  Both reject payment assignments (422, since #1143 with the sentence about the link of a booked payment), reversal rows and
  other components (422), missing reasons (`RESERVE_CORRECTION_REASON_REQUIRED`),
  foreign IDs (404) and finalized periods (409 `RESERVE_PERIOD_FINALIZED`). The
  reduction handler preserves that finalization response for the database guard
  too, with “Die Rücklage dieses Zeitraums ist finalisiert.” A database refusal
  named `reserve_amount_invalid` returns 422 `RESERVE_AMOUNT_INVALID` and asks
  for a different nonnegative amount. Deleting at zero uses
  `reserve_correction_already_zero` and the same API code with “Diese Korrektur
  ist bereits vollständig aufgehoben. Es ist kein Restbetrag mehr vorhanden.”
  Both messages also apply to service validation.
  The definer guard mirrors the limits; direct UPDATE/DELETE still fail with 23514
  `reserve_ledger_append_only`. Counter-entries must use the original's exact
  accounting scope, so a different draft scope cannot release a frozen original.
  The separate payout Storno rule stays: first reconcile positive receipt
  adjustments, then reverse the payout.
  **Taking back a draft's own corrections (#1143).** A draft takes back the corrections of its own, also the correction draft of a
  finalized Jahresabrechnung or Vermögensbericht (owner decision of 2026-12-07 on #1137: the user can take back a correction
  draft's own entries while it is a draft; reserve-ledger entries are never deleted, decision of 2026-12-07 on #916, so a take-back
  is a counter-entry). The one predicate, decided by the service (`ReserveLedgerRepository.takeable_entries`) and by
  `guard_reserve_ledger()` (migration 0227) alike: an entry can be taken back from a draft when the run it belongs to is a draft and no
  finalized statement of the same period lists its id in its frozen `reserve_ledger.entries`. For a period without a finalized
  statement that is every entry of a draft, as before; for a correction draft it is exactly its own entries, not those of the
  statement it corrects, nor of earlier members of its chain, nor the opening (the closing balance of the year before, no entry),
  nor the links of a booked payment (they carry no amount of their own: a FUNDING is 0,00 € and repeats the payment's Kostenbeleg
  and Beschluss, an assignment is what calculating needs for a payment the corrected statement did not count). A Vermögensbericht
  correction draft that computes its own ledger follows the same rule; one whose period has a standing Jahresabrechnung copies
  that frozen ledger and takes no entries. In a Teil-Abrechnungskreis with its own reserve the rule is the same, per run (owner
  decision of 2026-12-06 on #916). An entry that a finalized Vermögensbericht of the period lists while the Jahresabrechnung of
  that period is still a draft is not the draft's to take back either.
  `POST .../reserve-ledger/overrides/{entry_id}/delete` (reason required, 201 `{id}`, shape unchanged) takes back an
  Entnahmekorrektur or a Sonstige Korrektur by one counter-entry: the same component, the negated remainder, `reverses_entry_id`
  naming the entry, and its Kostenbeleg and Beschluss. The counter-entry keeps the original evidence.
  The service and `guard_reserve_ledger()` (revision 0252, #1167) check net funding across all runs and scopes.
  `reserve_funded_amount` counts booked, unreversed payouts and withdrawal corrections less adjustments.
  A take-back that would leave funding below 0,00 € fails with 422 `RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS`,
  for example „Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs (30,00 €) übersteigen die
  verbleibenden Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.“

  For a positive Sonstige Korrektur, the service and guard use `reserve_take_back_ceiling`.
  The owner chose the largest of three amounts as the limit for funding after the take-back (#1167).

  - **G** is the gross amount of the last confirmed Kostenbeleg in the chain, or zero if none counts.
  - **H** is what the chain held. At each earlier moment, cap the funding then at the sum of withdrawals,
    negative corrections and payouts already present then that still stand today. Take the largest result.
    An entry taken back or a payout reversed since then no longer supports that amount.
  - **Z** is what the settled books hold: funding without any row that a draft still holds. A draft still holds a
    row while its run is a draft and no finalized statement of its period lists the row; this covers every draft,
    with its counter-entries and its funding links. Z counts the rows of finalized statements and the booked,
    unreversed payouts that name the Kostenbeleg or that a finalized statement links. Z counts only while it does
    not exceed the larger of G and the gross amount of the item the adjustment names; a larger Z counts as zero.

  A Z above that amount is no room. Example: a finalized statement holds an
  Entnahmekorrektur of 600,00 € on a Kostenbeleg of 1.000,00 €, its correction draft adds +600,00 € and a payout of
  900,00 € is booked. Taking back the +600,00 € would give 1.500,00 €; Z would be 1.500,00 €, above 1.000,00 €, so
  it counts as zero and the take-back fails with „Die Rücknahme ist nicht möglich: Sie würde die Entnahmen dieses
  Kostenbelegs um 600,00 € erhöhen; zulässig sind noch höchstens 100,00 €.“ Another draft is not part of the
  settled books either: after 600,00 € withdrawn in the draft of 2026, +600,00 € in the correction draft of 2025,
  another 400,00 € in the draft of 2026 and a reduction of the Kostenbeleg to 100,00 €, take back the 400,00 €
  first; then the +600,00 € restores 600,00 €.

  Equal timestamps count as one step. The history uses ledger creation, payment booking (creation for legacy
  payments without a booking time), funding links and reversals. Overlapping requests can appear in a different
  order from their commits because ledger timestamps use transaction start and bookings use the application clock.
  The cost row lock covers the named item only.

  For example, after a withdrawal of 100,00 € and two adjustments of +10,00 € each, either adjustment
  can go first. Funding rises from 80,00 € to 90,00 €, then to 100,00 €. Undo the withdrawal last.
  Taking back a withdrawal or a negative adjustment can lower funding to zero even if it starts above the corrected cost.

  For a Kostenbeleg of 1.000,00 €, enter an Entnahmekorrektur of 500,00 €, a Sonstige Korrektur of +400,00 €
  and another Entnahmekorrektur of 400,00 €. Confirm a reduction of the Kostenbeleg to 100,00 €. Taking back
  the +400,00 € first would raise funding from 500,00 € to 900,00 €. It fails with 422
  `RESERVE_PAYOUT_EVIDENCE_REQUIRED` and „Die Rücknahme ist nicht möglich: Sie würde die Entnahmen dieses Kostenbelegs um 400,00 € erhöhen; zulässig sind noch höchstens 0,00 €.“ The Endbestand stays at −500,00 € from a zero opening.
  The adjustment was written against 500,00 €. Take back the second withdrawal first and funding falls
  to 100,00 €. The adjustment can then restore 500,00 € and the first withdrawal can bring funding to zero.
  Entering both withdrawals before the adjustment would instead set its limit at 900,00 €.

  With a withdrawal of 100,00 € and an adjustment of +30,00 €, funding is 70,00 €. After a reduction of the
  Kostenbeleg to 80,00 €, taking back the adjustment restores 100,00 € and taking back the withdrawal restores
  0,00 €. This also works when the +30,00 € was written against the lowered item (#1159). The draft retains
  its entries and counter-entries. Finalize it at zero funding. Deletion still returns 409.

  Class X stays blocked pending the group take-back in #1159. After an Entnahmekorrektur of 400,00 €,
  a Sonstige Korrektur of +400,00 €, a payout of 300,00 € and a reduction of the Kostenbeleg to 100,00 €,
  funding is 300,00 €. Undoing the withdrawal would leave −100,00 €. Undoing the adjustment would give
  700,00 €, above the ceiling of 400,00 € (G 100,00 €, H 400,00 €, Z 300,00 €). Both actions are refused.


  Three more shapes refuse each other in the same way and wait for #1159: the same without a payout once an earlier
  withdrawal was taken back first (withdrawals of 400,00 € and 400,00 €, +600,00 €, another 400,00 €, reduction to
  100,00 €, then the first 400,00 € taken back: the +600,00 € would give 800,00 € above the ceiling of 600,00 €,
  each withdrawal would leave −200,00 €; take back the last withdrawal first to avoid it); the withdrawal and the
  adjustment in two drafts; and a payout that a draft linked after its adjustment.

  These are classes Y, X′ and L respectively. Class L assumes a legacy payout without its own Kostenbeleg.
  The validated CHECK in migration 0149 requires both references on every booked, non-reversal reserve payout,
  so this schema cannot hold such a payout. A payout with its own Kostenbeleg stays in Z even when a draft links it.

  A Zuführungskorrektur relies on nothing and nothing relies on it: its take-back is the full reduction above, and
  `.../reduce` stays the partial change and the restoration of a Zuführungskorrektur alone. The service refuses before the guard,
  with the same codes: an entry that is not the draft's (409 `RESERVE_PERIOD_FINALIZED`: “Diese Korrektur gehört zu einer
  finalisierten Abrechnung und kann hier nicht zurückgenommen werden.”; the guard's constraint is `reserve_correction_inherited`),
  the link of a booked payment (422 `RESERVE_INPUT_INVALID`: “Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen
  werden.”), and, with the sentences of today, a counter-entry, an entry already taken back (`reserve_correction_already_zero`), a
  missing reason, a finalized run and a partial `.../reduce` of an Entnahmekorrektur or Sonstige Korrektur. A take-back writes exactly
  one audit event `reserve.override_reversed` (entry id, `reverses_entry_id`, component, amount, Kostenbeleg, reason, actor; the
  erasure path of migration 0161 scrubs its reason copy like that of `reserve.override_added`) and invalidates the computation as
  before; a Zuführungskorrektur keeps `reserve.contribution_reduced`. The right is the one that adding an entry asked for (PREPARE
  on the draft's Abrechnungskreis); take-back, finalizing and deleting take the same financial-inputs lock, so exactly one of two
  racing requests wins and an entry is never taken back twice. `GET .../reserve-ledger` marks each correction row with
  `can_take_back` (the predicate and the kind), never in a frozen payload. No finalized payload, digest or PDF changes and
  `ENGINE_VERSION` stays: the ledger already sums counter-entries per component. Migration 0227's downgrade refuses while a
  counter-entry exists that the older guard refuses.
  Contribution refusal messages name the remaining amount from the same SQL
  headroom function as “Noch zuordenbar”; this does not change its formula.
  A composite organization/property/unit foreign key (`fk_reserve_entry_unit`) and the
  trigger protect direct writes. Free contribution corrections, including the
  former cost-and-resolution path, are refused. Legacy balances enter only through
  the existing first-year opening import.
- Corrections apply only to their exact start/end period. Funding links remain
  payment-specific across periods so later reversals retain their evidence.
  Live ledger rows use the entry/value date, creation timestamp and ID as their
  stable order. The display preserves that order; retained snapshots are unchanged.
  Only `reserve_opening_balance` is an attestable reserve target total, accompanied
  by `reserve_override_reason`. Attestation appends its signed difference from the
  ledger opening; repeating it adds no second adjustment. Both WEG annual runs
  and asset reports refuse non-null `reserve_contributions_total` or
  `reserve_withdrawals_total`, including zero or an unchanged total, with
  `RESERVE_DERIVED_TOTAL_READ_ONLY`: “Zuführungen und Entnahmen werden aus Buchungen
  abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch.” A subsequent
  source or ledger change invalidates coverage.
  A payment-specific contribution assignment may range from zero to its signed
  cash amount; the database and service reject a wrong sign or excess amount.
  The unique payment assignment prevents adding further allocations in another
  draft. Refusals expose stable `RESERVE_*` codes with German display messages.
  Reserve history affects coverage only for reserve-consuming settlements;
  finalizing a tenant statement does not stale another statement or a plan.

`closing = opening + actual contributions − withdrawals + other adjustments + late cash`.
An overdrawn balance is retained and explicitly flagged in the UI and both
PDFs, never clipped to zero. PDF reserve rows use structured line types,
including `RESERVE_LATE_CASH` and `RESERVE_ADJUSTMENT`; translated notes do not
determine inclusion. Closing-balance explanations in WEG statements and the asset
report PDF explicitly include late cash in that equation. Reserve payers without cost or plan positions retain their
contributions and receive an explicit owner-assignment review notice.
Staff must review financing; this ledger does not authorize an overdraft.

`GET /api/weg-settlements/{run_id}/reserve-ledger` reads the live draft or the
frozen ledger. `POST .../reserve-ledger/overrides` appends a reasoned adjustment
or `FUNDING` link. Organization roles, complete source access, the existing
financial-scope capabilities and tenant-bound foreign keys apply. Hidden reserve
history returns the same generic 404 as a missing ledger; the database helper
refuses hidden and nonexistent properties with the same permission error. New ledger
writes cannot modify an already finalized reserve period. Corrections are
additional entries in an open period, not edits of historical evidence.

Finalization stores the complete ordered ledger, plan hash, source references,
carry-over run and all totals in the existing canonical settlement snapshot.
Later bookings, reversals, plan corrections and overrides do not change an
issued year's ledger or the opening carried from it. Late cash changes the next
open closing balance through its separate component. Historical snapshots
without a ledger are displayed from their existing frozen reserve development,
marked as legacy, without rewriting them.

The WEG and asset-report detail pages show planned/actual totals, dated ledger
rows, overdrawn/missing-link feedback and a reasoned correction dialog. Manual
bank key-date balances, receivables and payables remain administrator inputs.
In the asset report's displayed holdings table, the four reserve development rows
are grouped under “Erhaltungsrücklage”: “Anfangsbestand”, “Zuführungen”, “Entnahmen”
and “Endbestand”. All holdings amounts use the reserve ledger's shared German
currency formatter, such as `3.000,00 €` and `-50,00 €`, including bank balances,
receivables, payables and signed reserve adjustments.
Stored internal reserve labels are not repeated. The closing explanation remains
visible; labels, notes, order and values of other positions and the PDF are unchanged.
Reserve notes display legacy `Zufuehrungen` as `Zuführungen` while preserving the
rest of their stored wording, including historical closing formulas.
Ledger reads add current, access-controlled owner names, payment notes, cost
document numbers and resolution register numbers for links to the source records;
the retained snapshot and its amounts remain unchanged. Typed withdrawal
adjustments appear as “Entnahmekorrektur”, distinct from funded cash withdrawals.
The opening correction dialog accepts a corrected total, prefills the current
opening and previews the signed difference. It submits the corrected total and
the opening it saw; only the server-computed difference is stored. A correction clears the active draft's stored computation so both
detail pages refetch its run and ledger without displaying old result lines;
the manager reviews the inputs and computes again.
Finalized correction controls remain visible and disabled with a German reason.
An uncomputed correction draft inherits its superseded run's engine version;
computation replaces it with the engine version actually used (M3 for
Betriebskosten, M4 for WEG and asset reports). Betriebskosten compute and finalize
take the version from the same engine input used by their snapshot.
Migration **0149**, based on **0148**, supplies the append-only ledger, RLS,
source locks, computation-source checks and payout constraints after the
organization-deletion and retention migrations.

Executable acceptance: [maintenance_reserve_ledger.feature](../features/maintenance_reserve_ledger.feature),
`backend/tests/test_reserve_ledger.py`, `backend/tests/engine/test_reserve_ledger.py`
and the existing WEG, isolation and upgrade tests. The reference files named
`fachreferenz.md` / `domain-reference.md` are absent from this checkout; the cash
allocation, first-period import and negative-balance decisions above need owner
review alongside the existing M4/ADR domain assumptions.


## Which statement stands for a period of a reserve (#1067)

A correction of a finalized WEG statement is a new run that the corrected one points at (`superseded_by_id`). The pointer
is set when the correction is created, as a draft, so it does not say which statement is in force: it names none from that
moment until the correction is finalized. The one definition is `backend/app/repositories/weg_statement_chain.py`.

- **The standing member of a chain** is the finalized run (annual statement or asset report) that has no finalized
  successor. A finalized statement stands while its correction is a draft; once the correction is finalized the correction
  stands; a correction of a correction moves it again. A chain none of whose members is finalized has none.
- **Its readers**: the history of the reserve ledger (`ReserveLedgerRepository.finalized`: the next year opens with the
  closing balance of the standing statement, so it calculates while a correction of the year before is a draft, instead of
  refusing with `RESERVE_PERIOD_GAP` or opening with 0,00 €), the statement that closes the day before a run
  (`WegPaymentYearRepository.previous_statement`: the paid figure and the roster of the next year), the period check
  (`SettlementRunRepository.has_conflicting_period` for WEG runs) and, in the database, `reserve_history_access`
  (migration 0223): a user who may not read a standing statement of the history gets `RESERVE_NOT_FOUND`, never an opening
  balance of 0,00 €. The fourth reader is the cost cap (`WegCostPaymentRepository.frozen_charges`, #1069): what the standing
  statements of the other periods of the scope charged is what the run may not charge again, so while a correction of the
  year before is a draft the year before still counts. Example: Gartenpflege 480,00 € declared as paid on 30.12.2025 in the
  finalized 2025 statement, the real bank line of 08.01.2026 assigned later; with a correction of 2025 that is only a draft,
  2026 is refused exactly as without it (`weg_cost_payment_exceeds_cost`, 480,00 € charged before), and once a correction
  that no longer charges the cost is finalized, 2026 charges the 480,00 €.
- **A WEG statement never copies the ledger of its own chain.** A draft correction computes its own ledger from its own
  figures (from `m4.19.0` from its own payment record, where it lists again every movement that the
  members of its own chain listed, §2.4): with a Hausgeld of 11.000,00 € and a Rücklagenanteil of 1.000,00 € against a Soll of 12.000,00 € the finalized
  statement booked −1.000,00 € and closed at 0,00 €; the plan corrected to a Soll of 11.500,00 € gives the draft correction
  +1.000,00 €, −500,00 € and a closing balance of 500,00 €, and a paid Hausgeld of 11.500,00 €. Only an asset report copies
  a ledger: that of the standing WEG statement of its period.
- **One statement per period.** Creating or finalizing a WEG statement, and creating or finalizing a correction, answers 409
  `settlement_period_conflict` „Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.“ when
  another chain of its reserve (its accounting scope and the other whole-property WEG scopes of its mandate) has a standing
  statement that overlaps its period, identical bounds included. A correction of the counting chain never meets its own
  chain; „Korrektur erstellen“ on the existing statement stays possible.
- **Older data.** Before this rule a second statement of a period was not refused. Of two chains of one period in one
  accounting scope the chain whose root was finalized first counts (ties by run id): the ledger history, the previous
  statement, the period check, the cost cap and the asset report read its standing member and no other; a correction of the other chain
  is refused. Standing statements of one period from two whole-property WEG scopes of one mandate make every computation
  whose reserve history holds them answer 409 `RESERVE_PERIOD_CONFLICT` with `previous_period_start` and
  `previous_period_end` and „Für den Zeitraum {Beginn} bis {Ende} gibt es finalisierte WEG-Abrechnungen zweier
  Abrechnungskreise dieses Objekts. Die Rücklagenentwicklung lässt sich darauf nicht berechnen.“ No correction leads out of
  that state (owner decision of 2026-12-03 on #916).
- **Nothing frozen changes.** The engine stays `m4.18.0`; the payload, digest, PDF and API response of a finalized statement
  are those it was finalized with. Migration 0223 replaces one condition of the stored guard `reserve_history_access` and
  nothing else.

Executable acceptance: [weg_standing_statement.feature](../features/weg_standing_statement.feature),
`backend/tests/test_weg_standing_statement.py`, `backend/tests/test_weg_standing_statement_definition.py` and, for the
cost cap, `backend/tests/test_weg_cost_payment.py`.


## Finalizing waits for the correction draft of the year before (#1117)

A finalized year stands while its correction is a draft (above), so the next year calculates on the figures the year was
finalized with. Finalized then, it would keep an opening balance and carried-over payments that the correction changes when
it is finalized afterwards. Owner decisions of 2026-12-03 and 2026-12-06 on #916:

- **The refusal.** „Finalisieren“ of a Jahresabrechnung (a root or a correction) and of a Vermögensbericht answers 409 with
  the code `weg_previous_year_correction_draft` while the year before has a correction draft, and finalizes nothing. The body
  carries `message`, `previous_period_start` and `previous_period_end` (ISO dates of the year before) and
  `correction_draft_id`, which the page reads to offer „Korrekturentwurf öffnen“. The message names the year before:
  „Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis 31.12.2025
  finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.“ For a Vermögensbericht as the year
  before it says „des Vermögensberichts 01.01.2025 bis 31.12.2025“ instead of „der Abrechnung …“, and the refused
  Vermögensbericht reads „Dieser Vermögensbericht kann erst finalisiert werden, … Berechnen können Sie diesen
  Vermögensbericht schon jetzt.“ Calculating is not refused, and neither is the creation of a statement or of a correction.
- **The ways out.** The refusal ends when the correction draft is finalized or when it is deleted
  ([„Entwurf löschen“, #1116](#deleting-the-correction-draft-of-a-weg-statement-1116)). A draft that stays (entries of its own in the
  reserve ledger, `SETTLEMENT_DELETE_HAS_LEDGER`; a payment that names it, `SETTLEMENT_DELETE_HAS_BOOKINGS`; an allocation correction
  that names it as affected, `SETTLEMENT_DELETE_HAS_EVIDENCE`) is not deleted, so for it finalizing the correction is the only way out
  and the next year stays refused until then. For the entries of the reserve ledger the refusal says so
  ([#1137](#deleting-the-correction-draft-of-a-weg-statement-1116)): take the entries back with the buttons the Rücklagenbuch offers
  on them, then finalize (#1178).
- **The year before is the statement whose closing balance the reserve starts with**: the one `ReserveLedgerService` takes
  as the prior of the reserve history (`source_correction_draft`, the same selection that `read` uses for the opening
  balance, never a second rule), that is the standing statement ([above](#which-statement-stands-for-a-period-of-a-reserve-1067))
  whose period ends the day before the statement starts, a Jahresabrechnung or a Vermögensbericht, in whichever
  whole-property Abrechnungskreis of the reserve it lies. A Teil-Abrechnungskreis with its own reserve reads only its own
  reserve: a draft of another reserve does not refuse it, and a draft in its own reserve refuses its next year. The draft
  is the newest member of that chain when it is a draft (`weg_statement_chain.correction_draft_sql`); for a correction of a
  correction it is the second correction, and the statement named is the first.
- **Not refused**: a year before without a correction, or whose correction is finalized; a draft that was never finalized; a
  correction draft two years before (the year before is the statement that the reserve starts with); a gap before the year
  before (the ledger answers `RESERVE_PERIOD_GAP` as before); no statement at all before it; a draft of another Abrechnungskreis
  that does not feed the reserve, of another property or of another organization. A Vermögensbericht of a period that a
  standing WEG statement of its scope covers copies that statement's ledger and reads no year before, so this rule does not
  refuse it; it waits for the correction draft of the statement it copies instead ([below](#a-vermögensbericht-waits-for-the-correction-draft-of-its-own-period-1139)).
  Statements that already stand in the shape (finalized between PR #1068 and this rule) are neither refused nor changed.
- **Under the lock.** The check runs under the financial-inputs lock that the creation of a correction takes too, so of a
  correction created and a finalization of the next year that wait for it, the one that gets the lock first decides: a
  correction first is seen by the finalization, which is refused naming it; a finalization first is finalized on the
  statement as it stood, and the correction is created after it.
- **Nothing frozen changes.** The refusal writes nothing: the statement stays a draft, and the payload, digest, PDF and API
  response of every finalized statement are as before. No migration, no engine version.

Example by hand (Anton holds 60 % of the property; the plan has no reserve part): Wirtschaftsplan 2025 of 20.000,00 € is a
Hausgeld-Soll of 12.000,00 €; Hausgeld 11.000,00 € and Rücklagenanteil 1.000,00 € cover it: paid 12.000,00 €, the reserve
takes −1.000,00 € out and closes at 0,00 €. The plan corrected to 19.000,00 € is a Soll of 11.400,00 €: the correction
shows paid 11.400,00 €, −400,00 € and a closing balance of 600,00 €. 2026 (Soll 12.000,00 €, Hausgeld 12.000,00 €) opens and
closes at 0,00 € while the correction is a draft, but cannot be finalized then; once the correction is finalized it opens
and closes at 600,00 €, and with the correction deleted instead („Entwurf löschen“) it finalizes at 0,00 € and 2025 still shows paid 12.000,00 €.

Executable acceptance: [weg_finalize_prior_correction_draft.feature](../features/weg_finalize_prior_correction_draft.feature),
`backend/tests/test_weg_finalize_previous_correction_draft.py` (guard rows: a Jahresabrechnung and a Vermögensbericht after a
Jahresabrechnung or a Vermögensbericht, two Abrechnungskreise, a Teil-Abrechnungskreis with its own reserve, a chain of
three, the rows that are not refused, the concurrency of a correction and a finalization; the next year after the real deletion
of the draft, and after the refused deletion of a draft with ledger entries of its own) and
`backend/tests/test_weg_standing_statement_definition.py` for the one definition.


## A Vermögensbericht waits for the correction draft of its own period (#1139)

A Vermögensbericht computes no reserve of its own: it copies the ledger of the Jahresabrechnung that stands for its period and
Abrechnungskreis (`ReserveLedgerService._opening_source`, the same selection as above). That Jahresabrechnung stands while its
correction is a draft, so a Vermögensbericht finalized then would freeze the reserve of the statement that is about to be
corrected and keep it after the correction is finalized. Owner decision of 2026-12-07 on #1139, by the rule of
2026-12-06 on #916 that the year before already follows:

- **The refusal.** „Finalisieren“ of a Vermögensbericht (a root or a correction of it) answers 409 with the code
  `weg_period_correction_draft` while the Jahresabrechnung it copies has a correction draft, and finalizes nothing. The body carries
  `message`, `period_start` and `period_end` (ISO dates of that Jahresabrechnung, which are the Vermögensbericht's own) and
  `correction_draft_id`, which the page reads to offer „Korrekturentwurf öffnen“. The message is the one of the year before,
  naming the period of the Jahresabrechnung: „Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der
  Abrechnung 01.01.2025 bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.“
  Calculating is not refused: it shows the ledger of the statement that stands. A Jahresabrechnung is not touched by this rule
  (`finalize_weg` asks the same function and gets no copy): it computes its own ledger.
- **One function decides for both cases.** `ReserveLedgerService.source_correction_draft` answers „the correction draft of the
  statement this reserve is taken from“: the copied statement of the same period for a Vermögensbericht that copies, otherwise the
  year before ([above](#finalizing-waits-for-the-correction-draft-of-the-year-before-1117)). `WegSettlementService` calls it once
  per finalization, under the financial-inputs lock, and builds the 409 in one place; the code and the names of the period fields
  tell the two cases apart (the code of the year before names `previous_period_start` and `previous_period_end`, which would be
  wrong for a period that is the statement's own).
- **The ways out.** The refusal ends when the correction draft is finalized (the Vermögensbericht then copies the correction and
  shows its closing balance) or deleted ([„Entwurf löschen“, #1116](#deleting-the-correction-draft-of-a-weg-statement-1116):
  it copies the statement that stands again). A draft that stays (entries of its own in the reserve
  ledger, a payment or an allocation correction that names it) is not deleted (`SETTLEMENT_DELETE_HAS_LEDGER`, `…_HAS_BOOKINGS`,
  `…_HAS_EVIDENCE`), so there finalizing the correction is the only way.
- **Not refused**: a Jahresabrechnung of the period without a correction draft or whose correction is finalized; a draft that was
  never finalized; no Jahresabrechnung of the period (then the reserve starts with the year before, and only a draft of that
  year refuses, with the code of #1117); a draft of another period; of another property or organization; or in another
  Abrechnungskreis than the Vermögensbericht's (a statement of another scope is not copied). A Vermögensbericht that was finalized
  before the correction draft existed is neither refused nor changed.
- **Under the lock.** The check runs under the financial-inputs lock that the creation of a correction takes too: of a correction
  created and a finalization of the Vermögensbericht that wait for it, the one that gets the lock first decides.
- **Nothing frozen changes.** The refusal writes nothing; the payload, digest, PDF and API response of every finalized statement
  are as before. No migration, no engine version.

Example by hand, the figures of #1117 (one owner holds the whole property): Hausgeld-Soll 12.000,00 €; Hausgeld 11.000,00 € and
Rücklagenanteil 1.000,00 € cover it: paid 12.000,00 €, 1.000,00 € in and 1.000,00 € out, closing 0,00 €. The Wirtschaftsplan is
corrected to 11.500,00 € and the correction draft will show paid 11.500,00 €, 500,00 € out and closing 500,00 €. A Vermögensbericht 2025
calculated now shows Endbestand 0,00 €, and finalized now it would keep that although the reserve holds 500,00 € once the correction is
finalized. It is refused instead. With the correction finalized it calculates and finalizes with Endbestand 500,00 €; with the
correction deleted it finalizes with Endbestand 0,00 € and the Jahresabrechnung 2025 still shows paid 12.000,00 €.

Executable acceptance: [weg_finalize_period_correction_draft.feature](../features/weg_finalize_period_correction_draft.feature),
`backend/tests/test_weg_finalize_period_correction_draft.py` (the user checks with the figures of #1117's test file, guard rows by
Abrechnungskreis and period, the Vermögensbericht finalized before the draft existed, the concurrency of a correction and the
finalization) and `backend/tests/test_weg_standing_statement_definition.py` for the one function.

## Empty WEG draft deletion (#199)

Both WEG annual settlements and asset reports offer “Entwurf löschen” on the
run detail page, with confirmation, only while the authoritative deletion check
finds no dependency. Deleting an empty accidental 2020 asset-report draft removes
it from the property's list; a 2025 draft can then import the reserve opening of
12,500.00 euros with a reason under the unchanged earliest-period rule (#36).

`DELETE /api/weg-settlements/{run_id}` serves both WEG run types;
`DELETE /api/weg-settlements/asset-reports/{run_id}` serves asset reports only.
Success returns an empty 204. Foreign/inaccessible runs return 404; read-only
users cannot delete. Tenant statement (BK) drafts are deleted by `DELETE /api/settlements/{run_id}`
([statements](operations/statements.md#deleting-a-tenant-statement-draft)); the WEG routes answer 404 for them.

The detail response's `delete_restriction` is either null or a structured code
and German message, also returned with a 409 refusal. Booked payments in the
property and period (including retained reversals/cancellations), explicit
payment references, reserve-ledger rows, immutable accounting-scope bindings,
coverage declarations, computation receipts and allocation-correction evidence
prevent deletion. Existing scope bindings remain immutable; their dependent FK
is preserved even when the draft has no cash entries. Finalized runs and superseded
runs cannot be deleted, and neither can a draft that something other than a finalized
statement of its own kind names as its successor. The draft of a correction is the one
exception, [below](#deleting-the-correction-draft-of-a-weg-statement-1116); for it the
rules in this paragraph about booked payments of the period, bindings, coverage
declarations and receipts do not apply.

The API and direct SQL use the same authoritative database dependency check,
including rows hidden by source RLS. Deletion takes the existing financial-inputs
lock before row/FK locks; a concurrent booking or reserve entry commits before
the dependency check can allow deletion. The database also protects direct
writes. Replacement draft lines may be removed with an eligible run; retained
financial evidence is never removed to make deletion succeed. Deletion records
an audit event. Migration 0151 keeps the retention catalog conditional for draft
runs and retains drafts carrying these financial dependencies.


Migration 0152 confines runtime deletion locks to the authenticated organization;
missing or invalid runtime organization/user context is refused before locking.
The existing operator erasure context requires an explicit target organization,
the `app_migrator` login and `app.organization_erasure=on`; it takes the same
target-only locks before deleting rows, without requiring a runtime user.
A scope-visible draft remains creatable and readable without complete property
or contact-source access. Its deletion metadata then reports only the generic
German access restriction, without disclosing hidden bookings or other evidence.
Saving a reserve opening through the input-coverage declaration refreshes both
the ledger and the draft's deletion eligibility immediately on both pages.


## Deleting the correction draft of a WEG statement (#1116)

A correction of a finalized Jahresabrechnung or Vermögensbericht is a draft that the finalized statement names in
`superseded_by_id` (`POST /api/settlements/{id}/correction`). It can be deleted for good, with the same routes, the same
button „Entwurf löschen“ and the same audit event `settlement.draft.deleted` as any WEG draft, and the finalized statement
stands as it did before the correction was begun: a root stands while its correction is a draft
([standing statement](#which-statement-stands-for-a-period-of-a-reserve-1067)), so nothing about the period, the reserve
or the next year's opening balance moves. This matters because a WEG statement is not finalized while the year before has a
correction draft (owner decision of 2026-12-03 on #916): a correction begun by mistake would otherwise block the next year
for good.

What the deletion does, in one transaction under the financial-inputs lock (`WegSettlementService.delete_draft`):

- the draft's computed lines go first (the application deletes them), then the row itself; the delete trigger of
  `settlement_run` (`guard_weg_draft_delete`, migration 0225) removes the draft's working data, children before parents:
  the receipts and attestations of its calculations, the confirmation of its data basis (`coverage_declaration`) and its
  assignment to an Abrechnungskreis (`accounting_scope_binding`). They are working data (owner decision of 2026-11-30 on #556),
  not booked evidence; the circle itself, its grants and the assignment of the finalized statement stay;
- the same trigger clears `superseded_by_id` of the finalized statement, the one column that the immutability trigger lets
  change on a finalized run. Its payload, `snapshot_sha256`, lines, evidence and PDF are not touched, and
  `create_correction_run` works for it again. It is the trigger, not the service, that does this, because the delete rule
  needs the pointer to know that the draft is a correction when the row goes;
- one audit event `settlement.draft.deleted` names the draft, and `payload_diff` holds `run_type`, `property_id`, the period
  and `corrected_run_id`, the statement it corrected. In a chain of corrections only the newest member, a draft, goes; the
  finalized correction before it stands again.

The rule is `weg_draft_delete_reason()` (migration 0225 replaces the body of 0151): a draft that a finalized statement of its own
kind names as its successor is a correction draft. For it the booked cash of its period is no reason (it belongs to the
statement it corrects), nor are its Abrechnungskreis assignment, its confirmation and its receipts. These still refuse, with the
codes and German sentences of every WEG draft: a payment that names the draft or any other booking
(`SETTLEMENT_DELETE_HAS_BOOKINGS`, „Entwürfe mit Buchungen können nicht gelöscht werden.“), entries of its own in the reserve ledger
(`SETTLEMENT_DELETE_HAS_LEDGER`; a reversal does not
lift the refusal, because it is another entry of the same draft, and neither does taking an entry back with „Korrektur
zurücknehmen“ ([#1143](#maintenance-reserve-ledger-36)): the counter-entry is one more row of the draft, so the draft that took
its entries back is finalized with the figures of the statement it corrects, not deleted. The sentence is the one of the code and of the
draft (#1137): `WegSettlementService.delete_restriction` asks `corrected_run` (the finalized statement that names the draft as its
successor, the `corrected_run_id` of the page) only for this code. A correction draft says „Dieser Korrekturentwurf hat eigene Einträge im
Rücklagenbuch und kann nicht gelöscht werden.“ and then only what its entries offer (#1178): `ReserveLedgerService.correction_entries`
reads the entries the draft holds of its own and asks `_mark_take_backs`, the rule that shows or hides the button on the page, so that the
labels come from the kinds of the entries and never from a message text. An Entnahmekorrektur and a Sonstige Korrektur offer „Korrektur
zurücknehmen“, a Zuführungskorrektur that is not reduced to zero „Korrektur ändern / löschen“; `correction_draft_ledger_message` writes „Wenn
die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit „Korrektur zurücknehmen“ [oder „Korrektur ändern / löschen“] auf
und finalisieren Sie danach den Korrekturentwurf.“, and „Finalisieren Sie den Korrekturentwurf.“ alone once no entry offers a button (every
one taken back, or an opening of an older draft, which no button handles). An entry that links a booked payment (`FUNDING`, or the assignment of
a payment without plan) cannot be taken back (`PAYMENT_LINK_STAYS`, „Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen
werden.“), so such a draft only finalizes: its sentence says „… Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden; der
Korrekturentwurf kann nur mit ihr finalisiert werden.“, after „Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im
Rücklagenbuch mit … auf.“ where other entries still offer a button. The labels are the ones of the panel
(`TAKE_BACK_LABEL`, `REDUCE_LABEL`); `tests/test_correction_draft_ledger_message.py` pins them in the sentence and in `ReserveLedgerPanel.tsx`,
whose own test pins them as button names. An ordinary draft keeps „Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.“; the
code, the rule of the database function and the 409 of `DELETE` are the same for both) and an allocation correction that names it as affected (`SETTLEMENT_DELETE_HAS_EVIDENCE`). A finalized correction, a
finalized statement and a statement that a run replaces answer `SETTLEMENT_DELETE_NOT_DRAFT` („Nur nicht ersetzte Entwürfe können
gelöscht werden.“). An ordinary draft of a first statement keeps today's rule: its confirmation, receipts and Abrechnungskreis
assignment keep it (`SETTLEMENT_DELETE_HAS_EVIDENCE`, `SETTLEMENT_DELETE_SCOPE_DEPENDENCY`); only the draft of a correction
carries working data that goes with it.

Deleting a correction draft asks for what beginning it asked for: the draft's `prepare` capability and, in an Abrechnungskreis,
the `approve` capability on the statement it corrects (it changes that statement's pointer). A caller without it gets 403 or 404 as
for the correction itself; nothing is deleted. A foreign organization's draft, a tenant statement and a run of the other WEG kind
through `DELETE /api/weg-settlements/asset-reports/{id}` answer 404.

The delete trigger names the run in the transaction-local marker `app.discarding_settlement_run` while it removes the rows, and
`protect_scope_evidence()` (through `tenant_draft_discarding()` of migration 0224, which now judges a WEG draft by this rule too) lets
a DELETE of a binding, a receipt or an attestation pass only nested in that trigger, for that run, while the run is still deletable.
Evidence of any other run, of the finalized statement and of a draft that stays is refused as before, also with the marker set by
hand and also in one statement together with a deletable draft. No trigger is added, so the retention catalog of 0147 reads the same
function and classifies a correction draft as deletable; an organization erasure retains it anyway as the required ancestor of the
finalized statement that names it.

`GET /api/weg-settlements/{id}` of a draft and every answer of an action on it (compute, finalize and the like, which the page takes over as
its run) carry `corrected_run_id`, the statement it corrects (null otherwise, and in the lists), which the page needs to ask about it and
to open it afterwards. The page asks „Den Korrekturentwurf der Abrechnung {P} löschen? Die finalisierte
Abrechnung {P} bleibt unverändert.“ (Vermögensbericht: „Den Korrekturentwurf des Vermögensberichts {P} löschen? Der finalisierte
Vermögensbericht {P} bleibt unverändert.“), `{P}` = „01.01.2025 bis 31.12.2025“, and afterwards opens the corrected statement with
„Der Korrekturentwurf wurde gelöscht.“; its card „Korrektur“ offers „Korrekturentwurf anlegen“ again. See
[DESIGN.md](../DESIGN.md#weg-correction-draft-deleting-it-1116).


## The Kontostand of a Vermögensbericht draft after a reload (#1155)

The Kontostand a manager types for each bank account is kept before the first calculation only in the `values` of the draft's
`coverage_declaration` (one revision per „Datengrundlage speichern“): no column and no table hold it, so none was
added. `GET /api/weg-settlements/{id}` of a Vermögensbericht draft answers `saved_bank_balances`, one `{bank_account_id, balance}` per
account of the last declaration of that run (`CoverageDeclarationRepository.latest(run_id, "settlement")`: the run's own key, never a
sibling's of another year or Abrechnungskreis; row-level security reads it like the draft's lines). `balance` is the stored decimal
string, exact and without a number round trip, in the form the declaration keeps it (`normalize_values`: `-250` for a typed -250,00,
`0` for 0,00); a draft without a declaration, a finalized report, a Jahresabrechnung and every list answer `[]`. An action answer
(compute, finalize) does not carry the field; the page reads it once, when it loads the draft.

The page fills „Kontostand · <Konto>“ from it with `amountInputValue` (`12.345,67`, `0,00`, `-250,00`), so a reload shows what was
saved, and leaves an account that has no entry empty (placeholder „Unbekannt“): an empty field means nothing was entered, never 0,00.
Because the API takes no unknown balance (`BankBalanceIn.balance` is a required decimal), „Berechnen“, „Finalisieren“ and
„Datengrundlage speichern“ refuse an empty Kontostand in the page and name the account at its field instead of sending `""`, which
the API refused with a text that named no account (German since #643: „Der Wert „“ ist kein gültiger Betrag.“). The other typed values of the form are not
returned and are entered again after a reload (#606).

## Special-levy resolution authority (#203)

New special levies require a recorded `ANGENOMMEN` resolution from the same
property and organization. The service checks that recorded result without
adjudicating votes or quorum. Missing/null references return 422 with
“Eine Sonderumlage braucht einen Beschluss.” and save nothing; inaccessible or
foreign references return 404. The existing whole-property WEG scope, due-date
ownership basis, MEA rounding and source permissions remain authoritative.

Historical unlinked levies continue to feed owner accounts and dunning. The page
labels them “ohne Beschlussbezug”; a writer with the scope's prepare capability
can assign an adopted resolution once with `PUT /api/special-levies/{id}/resolution`.
The database permits only the first reference update and preserves every other
header column and frozen allocation. Identical retries return the same result;
competing different links have one winner, with 409 for the other. A successful
first link records `special_levy.resolution_linked` once. Native archive import
and operator restore retain historical INSERT compatibility, including null
references; import selects the archived scope for each header’s native RLS checks
and restores the prior context afterwards. It does not use ordinary new-creation
validation.

The register's API/page shows only levy summaries permitted by their native RLS
and financial/source disclosure grants. A levy links back to the resolution's
meeting date and TOP, using the frozen register meeting date when available.
A 1,200 EUR levy on 600/400 MEA yields 720/480 EUR due 1 July 2026; the API/browser
scenario in [special_levy.feature](../features/special_levy.feature) uses the
adopted roof repair of 15 May 2026, TOP 3. See [operation](operations/weg.md).
