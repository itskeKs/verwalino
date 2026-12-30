# M6 design: payments, tenant ledger (Mietkonto) & open items

Browser acceptance journeys for bank import/assignment, rent changes, deposits and dunning now live in the `@browser` features; see [the feature runner](../features/README.md#browser-features).

The property, person and unit detail pages and the persons/bank account lists keep their
loaded content during save refreshes and confirm successful writes with inline status text.
Changed list values appear without a manual reload; errors retain useful input and loaded data.
Bank assignment/ignore finish their database transaction before the success response, using
the same function-scoped dependency as the existing writer guards. Their table stays visible
during the subsequent refresh and reflects the confirmed status immediately.
A later account edit starts from the canonical successful response, including while its list read
is pending. Confirmed contact/transaction access loss removes open private editors and invalidates
late completions; transient failures retain useful input. Assignment feedback remains page-level
and visible after importing a long statement without leaving the import page. See the
[save lifecycle design and screenshots](../DESIGN.md#master-data-save-lifecycle) and
[executable browser journey](../features/save_lifecycle.feature).


As of: 2026-06-02 · Version 0.1 (design, before implementation)
Reference: [sdd-property-management-mvp.md](sdd-property-management-mvp.md) v0.2 §3 (non-goal: bank import), §5.4 (incoming payments — *note: the SDD numbers them §6.3/§6.7*), §6.3 (bank accounts), §6.7 (rent/payment management), §11 (PDF), §13 (`Payment`/`OpenItem`), §14 (chronology), §16, §17, §18 · [archived roadmap](archive/roadmap.md) M6 · [architecture.md](architecture.md) §2.6 (segregation of funds (Vermögenstrennung)), §5.1 (conventions), §5.3 (`bank_account` anchor), assumption A-4 · [m3-abrechnungs-engine.md](m3-abrechnungs-engine.md) §7 (`advance_payments_source` MANUAL→DERIVED) · [m4-weg-abrechnung.md](m4-weg-abrechnung.md) §2.4 (paid_advances, settlement balance (Abrechnungsspitze)) · ADRs: [0003](adr/0003-gobd-immutability-mechanism.md) (reused), [0005](adr/0005-rounding-largest-remainder.md) (reused), [0006](adr/0006-valid-to-convention.md) (reused), [0007](adr/0007-weg-settlement-balance-and-economic-plan.md) (monthly basis, balance) · **[0009-expected-actual-and-payment-receipt.md](adr/0009-expected-actual-and-payment-receipt.md) (new)** · **[0010-segregation-of-funds-payments.md](adr/0010-segregation-of-funds-payments.md) (new)**
Status: **Draft for confirmation by the human — no application code, no migration, no commit**

> This document specifies **M6** (payments, tenant ledger, open items) down to the arithmetic. M6 is the point where the **flow of money** becomes real and the bridge `advance_payments_source: MANUAL → DERIVED` prepared in M3/M4 is closed: settlements are to be able to **derive the advance payment total from recorded payments** instead of maintaining it manually. **Manual remains as a fallback.**
>
> **Binding status:** SDD (v0.2), roadmap, `architecture.md`, `m3-abrechnungs-engine.md`, `m4-weg-abrechnung.md` and ADRs 0001–0008 are the source of truth and remain **untouched**. This document is additive (new doc + ADR-0009/0010). Decisions the human is to confirm are marked **[DECISION]** (decision); open SDD §18 / domain-expertise points are marked **[§18/domain]** (not decided unilaterally; provisional, clearly marked assumption; domain sign-off recommended).
>
> **Manual recording — no bank import.** SDD §3 is explicit: "No bank import (CAMT/MT940) and no automatic payment reconciliation." M6 records payments **exclusively manually**; the only "automation" is the **deterministic, pure derivation** of recorded payments into settlement figures (§6) — no bank parsing, no matching against bank statements.
>
> **No self-certification:** This design makes expected amounts (Soll), actual amounts (Ist), open items and the settlement integration *transparent, deterministic and reproducible* and discloses every assumption. It **cannot** guarantee that the tenant ledger / Hausgeld (monthly owner contribution) account is accounting-sound or audit-proof in a concrete case (M6 is explicitly **not** financial accounting, SDD §1/§3). Before productive use, the domain correctness (ledger depth, security deposit, GoBD voucher (Beleg) quality of manual payments, trust account segregation) must be signed off by a **tax advisor / specialist lawyer**.

---

## 0. Scope, exit criterion, connection to M0–M5

**M6 exit (roadmap):** "Expected/actual (Soll/Ist) per person is correct; **a settlement pulls recorded payments automatically**." This is the objective yardstick. "Soll/Ist is correct" is demonstrated by the **synthetic golden tests** (§7) with hand-calculated expected/actual/balance values; "settlement pulls payments automatically" by a golden test that checks a **DERIVED** advance payment in an operating cost statement (Betriebskostenabrechnung) against the **manual** variant (bit-identical result, §7.3).

**M6 builds on a verified foundation (M0–M5, 291 tests green) and adopts its conventions unchanged.** M6 is **additive**: it adds `payment` + expected-amount calculation + assignment and closes a prepared connection in M3/M4. The key finding from the code review: **the M3/M4 foundation is already built to be M6-capable.**

| Existing foundation (M0–M5, live) | How M6 uses it |
| --- | --- |
| `bank_account` (M1 anchor): `organization_id`, `property_id`, `account_type` (`LAUFEND`/`RUECKLAGE`/`KAUTION`), IBAN/BIC/bank — **no** balance/booking columns (model comment: "model anchor: schema + FK only; full implementation in M6") | **Pivot of the segregation of funds** (ADR-0010). M6 adds **no** balance field to `bank_account` — balances stay **derived** from `payment` (§1.1). |
| `settlement_run.advance_payments_total` (`NUMERIC(14,2)`) + `advance_payments_source` (`String(12)`, `MANUAL`\|`DERIVED`, listed as a frozen column in the immutability trigger, migration `0011`) | **The prepared bridge.** M6 sets `DERIVED` and fills `advance_payments_total` from payments (§6). **No schema break** — the columns exist and are frozen from `finalized` on. |
| `lease_agreement` (temporal, EXCLUDE per unit, `base_rent`, `advance_payment`, `valid_from`/`valid_to`) | **Expected-amount source for tenants** (base rent + operating cost advance payment), monthly basis, day-accurate partial months (§2). |
| `economic_plan_line(line_type='OWNER_ADVANCE')` with `owner_profile_id`, `unit_id`, `planned_amount` (annual), `monthly_amount` (monthly, ADR-0007 E4-3b) | **Expected-amount source for owners** (Hausgeld advance (Hausgeld-Vorschuss)) from the **finalized** economic plan (Wirtschaftsplan): annual `planned_amount` split into one installment per plan month, at most twelve (§2.2); `monthly_amount` remains a stored plan value, not the expected-amount source. |
| WEG service: `WegComputeExtras.paid_advances: list[ManualOwnerAdvance]` (per owner, **informational**, MANUAL) and `OwnerAdvanceInput(plan_advance_total)` (expected amount from plan); balance = `actual − expected(plan)` (ADR-0007), `paid_advances` **separate** | M6 replaces the **MANUAL** `paid_advances` with **DERIVED** ones from payments (§6.3). **The settlement balance remains `actual−expected(plan)` — payments do NOT flow into it** (informational payment status only). |
| `cost_entry` pattern: `status` (`draft`→`confirmed`) + `superseded_by_id` (forward pointer) + ADR-0003 trigger (`status='confirmed'` freezes) + reversal as a new version | **1:1 template for `payment`**: `status` (`draft`→`booked`), `reversed_by_id`, ADR-0003 trigger (`status='booked'` freezes), correction = reversal + rebooking (ADR-0009). |
| RLS pattern (`ENABLE`+`FORCE`, four policies, `NULLIF(current_setting('app.current_org_id', true),'')::uuid`, fail-closed, migration `0010`/`0014`) | `payment` gets exactly this pattern (analogous migration). |
| `TenantRepository`/`base.py`, atomic service transaction (`*_service.confirm`/`finalize`), `AuditRepository`, `app/core/temporal.py` (`db_exclusive_to_engine_inclusive`, ADR-0006), `app/engine/rounding.py` (`distribute_amount`), `app/engine/periods.py` (day-accurate) | Templates/building blocks 1:1 for `PaymentRepository`, `payment_service`, `app/engine/mietkonto.py` (pure expected/actual functions). |
| Money `NUMERIC(14,2)`/`Decimal`, ratios `NUMERIC(12,6)`, UUID PK, `TIMESTAMPTZ`, string+CHECK instead of DB enum, FK `ondelete=RESTRICT` to `organization` | Adopted throughout. |
| Migrations `0001`–`0015` present | M6 adds **`0016`–`0019`** additively (order in §8). |

**Not in M6:** dunning / dunning levels / `DunningNotice` (M7 — M6 supplies the *computed* overdue items as input; the dunning persistence is decided by **M7**, not M6, ADR-0009 §1/F6-1). Bank import/matching (SDD §3 non-goal, permanent). Full security deposit accounting with interest (§3.4, [§18/domain]). Bank statement reconciliation.

**Architecture principle (SDD §16, strict here, as in M3/M4):** The **expected/actual/balance arithmetic is a layer of pure functions** (`Decimal`/`date` in/out, no DB/HTTP/I/O), separated from persistence, API and PDF. This is the prerequisite for the testable, deterministic derivation into the settlement (§6) and for the golden tests (§7). M6 logic goes into the same `app/engine/` package, not into services.

---

## 1. Data model

### 1.1 `bank_account` — expand now or leave unchanged?

> **[DECISION E6-5]: Leave `bank_account` structurally unchanged — add NO balance/booking columns.** *(Recommendation)*

Today the anchor has `organization_id`, `property_id`, `account_type` (`LAUFEND`/`RUECKLAGE`/`KAUTION`), IBAN/BIC/bank — and deliberately **no** balance column. That is correct and stays so:

- **The account balance is a derived quantity**, not a stored value: `balance(account) = Σ inflows − Σ outflows` over the `payment` rows of this account (analogous to the derived-expected-amount philosophy, ADR-0009). A stored balance would drift from the bookings (the same two-sources-of-truth trap as with the expected amount) and would be a second state that needs maintenance.
- **M4 (§6.2) already anticipated exactly this:** Today the asset report (Vermögensbericht) uses a **manually recorded reference-date balance** per account (ADR-0008), precisely *because* `bank_account` has no balance column. From M6 on, the same report can **optionally derive the balance from `payment`** (§6.5) — without restructuring `bank_account`.
- **One additive hardening** is needed (not for balances, but for segregation-of-funds coherence, ADR-0010): a **UNIQUE index `(organization_id, id, property_id)`** on `bank_account`, so that `payment` is guaranteed to be bound to the right property via a composite FK (§4). This is not an "expansion" of the account but the prerequisite of trust-safe assignment.

**Optional, additive fields (not mandatory for M6):** `opening_balance NUMERIC(14,2)` + `opening_balance_date DATE` as an **opening balance anchor** (account balance at a reference date from which `payment` movements are carried forward). Rationale: without an opening balance, the derived account balance is only relative to the payments *recorded in the system*, not the real bank balance (payments before the system was introduced are missing). **[DECISION E6-6]** whether M6 introduces this opening balance anchor (recommended: yes, small and additive) or defers it to after M9. It is **not** a booking entry but a property manager's reference-date statement (like the asset report reference-date balance, ADR-0008).

**T55 – Lifecycle without new balances:** `is_active=false` ends use for new payments,
bank imports and SEPA suggestions; historical references remain preserved and
readable. Reactivation is explicitly possible. Metadata is changed under the
live/source prepare permission and the financial lock. A rename leaves SEPA
mandates/fingerprints unchanged; IBAN/BIC that are in use are also protected against
rewriting on the SQL side. A booked reversal that matches the original exactly may
still be created, but not an arbitrary new payment on the inactive account. Service
providers use the same active status for new cost references. Management mandates are
separate from this and keep their existing bound-period protection.

### 1.2 `payment` (new table, tenant-scoped, RLS, immutable from `booked` on)

A `payment` row is **one recorded money movement** (inflow or outflow) against an account, assigned to a counterparty and a purpose/type. It is a **booking voucher (Buchungsbeleg)** (GoBD, ADR-0009): immutable from status `booked` on; correction = reversal + rebooking.

| Column | Type | Meaning / rationale |
| --- | --- | --- |
| `id` | `UUID` PK | `gen_random_uuid()`, as everywhere. |
| `organization_id` | `UUID NOT NULL` FK→`organization` (`RESTRICT`) | I1, RLS. |
| `bank_account_id` | `UUID NOT NULL` FK→`bank_account` (`RESTRICT`) | **Mandatory pivot** (ADR-0010): every payment runs against exactly one account. |
| `property_id` | `UUID NOT NULL` FK→`property` (`RESTRICT`) | Property reference (segregation of funds). **Mirrored from the account**, bound to the account by composite FK (§4) — not freely selectable. |
| `management_mandate_id` | `UUID NULL` FK→`management_mandate` (`RESTRICT`) | Mandate reference (segregation-of-funds anchor, architecture.md §2.6). Derived from the account/property. |
| **Money movement (I4):** | | |
| `direction` | `String(3) NOT NULL` | `IN` (inflow) \| `OUT` (outflow). CHECK. |
| `amount` | `NUMERIC(14,2) NOT NULL` | **Amount, always positive**; the sign is carried by `direction` (clearer than signed amounts; a reversal is its own `IN`/`OUT` row, not a negative amount). `CHECK (amount > 0)`. |
| `value_date` | `DATE NOT NULL` | Value/booking date of the payment (authoritative for period assignment, §6). |
| **Counterparty (exactly one role):** | | |
| `tenant_profile_id` | `UUID NULL` FK→`tenant_profile` (`RESTRICT`) | for a tenant payment. |
| `owner_profile_id` | `UUID NULL` FK→`owner_profile` (`RESTRICT`) | for an owner payment. *(exactly **one** of the two set for person-related types; CHECK §1.4.)* |
| `unit_id` | `UUID NULL` composite FK `(organization_id, property_id, unit_id)` → `unit(organization_id, property_id, id)` (`RESTRICT`, migration 0226) | the unit an **owner payment** pays (issue #1124): the co-owners of a unit are one party with one claim and one account per unit, and the payer decides with the purpose of the transfer which unit a payment is for (ADR-0007, amendment 2026-12-07). NULL = no unit stated, never read as a unit or as zero. The service accepts a unit for `HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL`, `SONDERZAHLUNG` and a `NACHZAHLUNG` that has an owner (422 `payment_unit_not_allowed` otherwise), of the payment's property (422 `payment_unit_wrong_property`; another organization's unit is 404), which the payer holds or held at any time (an uncorrected `ownership_history` row, 422 `payment_unit_not_owned`; a seller may pay old arrears). The one rule (`payment_unit_refusal`) runs on create, edit, bank assignment and again when a draft is booked (#1154: the same 422 codes, nothing is booked, the draft stays), and the organization import applies it to every archived payment that names a unit before it inserts any row (422 `IMPORT_PAYMENT_UNIT_REFUSED`, nothing is written). No date decides: the day an ownership row starts or ends is not part of it. A booked payment's `unit_id` is frozen and a Storno names the unit of its original, also when its payer did not hold that unit; booked payments of earlier releases keep NULL. |
| **Purpose/type (controlled vocabulary, §1.3):** | | |
| `payment_type` | `String(24) NOT NULL` | `NK_VORAUSZAHLUNG` \| `HK_VORAUSZAHLUNG` \| `HAUSGELD_VORSCHUSS` \| `RUECKLAGENANTEIL` \| `KALTMIETE` \| `SONDERZAHLUNG` \| `NACHZAHLUNG` \| optionally `KAUTION`. CHECK. **The type controls the settlement integration (§6) — it is correctness-critical.** |
| **Assignment (what the payment settles):** | | |
| `lease_agreement_id` | `UUID NULL` FK→`lease_agreement` (`RESTRICT`) | for tenant-related types: the lease whose expected amount the payment serves. |
| `period_year` | `SMALLINT NULL` | Settlement/expected-amount year to which the payment is assigned (for the DERIVED aggregation, §6). |
| `period_month` | `SMALLINT NULL` | optional month reference (1–12) for monthly expected-amount posting; NULL = whole period/lump-sum payment. CHECK 1–12. |
| `settlement_run_id` | `UUID NULL` FK→`settlement_run` (`RESTRICT`) | optional: payment against a specific finalized additional payment/credit (e.g. `payment_type=NACHZAHLUNG` settles the `balance` of an operating cost run). |
| **GoBD/immutability (ADR-0003/0009):** | | |
| `status` | `String(12) NOT NULL DEFAULT 'draft'` | `draft` (recording, editable) \| `booked` (booked, frozen). CHECK. Freeze condition: `booked`. |
| `booked_at` | `TIMESTAMPTZ NULL` | Time of booking. |
| `booked_by` | `UUID NULL` FK→`user` (`SET NULL`) | Who booked (audit). |
| `reverses_id` | `UUID NULL` composite FK self `(organization_id, reverses_id)` → `payment(organization_id, id)` (`RESTRICT`, migration 0206) | for a **reversal payment**: points to the reversed original payment of the same organization. |
| `reversed_by_id` | `UUID NULL` composite FK self `(organization_id, reversed_by_id)` → `payment(organization_id, id)` (`RESTRICT`, migration 0206) | for the **reversed** payment: points to the reversal row of the same organization (forward pointer, E-4 convention like `superseded_by_id`). |
| `retention_until` | `DATE NULL` | Retention anchor (8 years, architecture.md §3.3 / ADR-0003 #3) — booking voucher retention; GDPR (DSGVO) interlocking (§5). Set once when the row becomes `booked`: 31 December of the anchor year + 8 years. The anchor of a booked payment is its `value_date`; the anchor of a reversal row is the later of the original's `value_date` and its own booking date (the day of `booked_at` in Europe/Berlin), see §5. |
| `note` | `String(500) NULL` | Payment reference/note (e.g. original transfer text, where entered manually). |
| `created_at`/`updated_at` | `TIMESTAMPTZ` | as everywhere. |

Constraints: `CHECK (direction IN ('IN','OUT'))`; `CHECK (amount > 0)`; `CHECK (payment_type IN (...))`; `CHECK (status IN ('draft','booked'))`; `CHECK (period_month IS NULL OR period_month BETWEEN 1 AND 12)`; counterparty/type consistency CHECKs (§1.4); **composite FK** `(organization_id, bank_account_id, property_id)` → `bank_account(organization_id, id, property_id)` (§4, ADR-0010). **RLS** four policies (pattern `0010`). Indexes: `organization_id`; `bank_account_id`; `(property_id, period_year)`; `lease_agreement_id`; `(tenant_profile_id, period_year)`; `(owner_profile_id, period_year)`; `payment_type`; `settlement_run_id`; `reverses_id`/`reversed_by_id`.

### 1.3 `payment_type` — controlled vocabulary [§18/domain, not decided unilaterally as final]

The type is the **control key** for the settlement integration (§6) — hence strictly a CHECK vocabulary, not free text. SDD §6.7 lists the assignment purposes; the M6 vocabulary is derived from them:

| `payment_type` | Counterparty | SDD §6.7 | flows into (§6) |
| --- | --- | --- | --- |
| `KALTMIETE` | Tenant | "Tenant: base rent" | Tenant ledger expected/actual (rent); **not** into the operating cost statement. |
| `HK_VORAUSZAHLUNG` | Tenant | "Tenant: heating advance payment" | **Heating statement `heating_advance_payments_total` (DERIVED)** (§6.2). |
| `NK_VORAUSZAHLUNG` | Tenant | "Tenant: operating cost advance payment" | **Operating cost statement `advance_payments_total` (DERIVED)** (§6.2). |
| `HAUSGELD_VORSCHUSS` | Owner | "Owner: Hausgeld advance payment" | Net Hausgeld `H` feeds the displayed account balance and payment amount (§6.3); never the resolution-relevant Spitze. |
| `RUECKLAGENANTEIL` | Owner | "Owner: reserve share (Rücklagenanteil)" | Net reserve `R` covers only uncovered Hausgeld Soll in the displayed paid total (§6.3); covered reserve fills planned reserve first in the draft ledger, excess reserve stays in full (§6.4), the Spitze unchanged. |
| `SONDERZAHLUNG` | Owner | "Owner: special assessment/special payment" | Special expected/actual (informational); settlement-neutral unless recorded as a cost item. |
| `NACHZAHLUNG` | Tenant or owner | "… / additional payment" | settles the `balance` of a **finalized** settlement (`settlement_run_id`); settlement-neutral for the *next* period. |
| `KAUTION` *(optional)* | Tenant | "Tenant: security deposit" | Security deposit account holdings; **settlement-neutral** (§3.4). |

Direct payment creation and bank assignment use the same counterparty rule.
Tenant types require a tenant and reject an owner. Owner types require an owner
and reject a tenant. A mismatch returns HTTP 422 with the code
`PAYMENT_COUNTERPARTY_TYPE_MISMATCH`. The rent message is “Dieser Zahlungstyp
gehört zu einem Mietverhältnis, nicht zu einem Eigentümer.” when an owner was given, and “Bitte wählen Sie einen
Mieter. Dieser Zahlungstyp gehört zu einem Mietverhältnis.” when nobody was. The payment form asks for the
counterparty before it sends: „Mieter *“ or „Eigentümer *“ by the payment type, and „Mietvertrag *“ for a
deposit, are required and refused at the field. The owner message is
“Dieser Zahlungstyp erfordert einen Eigentümer als Gegenpartei.” An invalid split
leaves the bank receipt pending and creates no payments; correct the target and
submit again.

> **[§18/domain F6-3] Scope of payment types.** SDD §18 explicitly lists the depth of the tenant ledger and the treatment of security deposits as open. Whether `KAUTION` is already maintained in M6 (a dedicated account type exists: `bank_account.account_type='KAUTION'`) or deferred to after M9, and whether further types are needed (e.g. rent reduction, refund of credit as its own `OUT` type), has **not** been decided unilaterally. **Provisional assumption:** the vocabulary above; `KAUTION` carried as an optional type, but settlement-neutral. Requires domain sign-off.

### 1.4 `open_item` — derived (computed), not persisted [DECISION]

> **[DECISION E6-1]: `open_item` is a derived (computed) object, NOT a persisted table.** *(Recommendation; full rationale in ADR-0009.)*

An open item is the **computed balance view** per (person, period, type):

```
open_item(person, period, type) = expected(person, period, type)  −  Σ assigned actual(person, period, type)
   open > 0  → arrears (person still owes)
   open < 0  → overpayment / credit
   open = 0  → settled
```

- **Soll** (expected amount) is itself derived (§2): from `lease_agreement`/`economic_plan`, monthly basis. **Ist** (actual) is `Σ amount` of the `booked`, **non-reversed** `payment` rows with the same type/period/person.
- **Accounting scopes and a lease's Ist (#803):** a rent statement (`PaymentService.tenant_statement_in_current_scope`, which the lease statement, open items, tenant dunning, bank matching and the deadline monitor all call) counts **every** booked payment of the lease for the period, whichever accounting scope's account received it (the payments of the complete calendar years the period touches take part in the set-off of a surplus, see the next point). The selected scope still decides whether the caller may open the lease and the period; it does not decide what the lease owes. The payments the caller cannot read through the scope come from the database function `lease_payments_outside_scope` (0194) as amounts with their type, direction, assigned month and value date, never with id, account, counterparty or text, and are shown as one summed amount (`other_scope_ist`, “davon Zahlungen aus anderen Abrechnungskreisen” in Mietkonto, absent when none counts). They follow the same rules as any payment of the lease: booked, not reversed and not a reversal, no deposit (`KAUTION`), assigned to a month of a calendar year the requested period touches, `OUT` reducing. A booked payment of the lease that belongs to no scope counts the same way. Hausgeld payments belong to owners and never reach a lease. Overlapping rental scopes are not refused. Owner accounts and WEG statements keep their own property's payments (#675). The same rule holds for the other two places that compute an amount of a lease (#805): the **cumulative arrears of the dashboard** (`DashboardKpiService`, which reads the payments of other scopes for all its leases in one query through `PaymentRepository.list_outside_scope_for_leases`, the same function) equal the open items of the same scope and date, and the **advance credit of a Nebenkosten statement** (`PaymentService._nk_advance_inputs`, NK and HK advances) credits an advance booked into another scope's account by the month it is assigned to and is reconciled with what every finalized statement of the lease froze, whichever scope it belongs to (`PaymentService.nk_advance_credits_for_period`, which reads the frozen credits through `lease_frozen_advance_credits`, 0216, as amounts per year and month only), so no advance is credited twice across scopes or left uncredited: not by statements of disjoint periods after a refund, a reversal, a payment booked after the statement froze its month at 0.00 (#995) or a changed lease end, and not by statements of identical bounds, where the second credits only what the first did not freeze (a database guard refuses overlapping, non-identical periods across scopes, 0182). The dashboard's receipts of the month and its unassigned amount remain what the selected scope itself received. A test (`test_every_lease_amount_of_the_services_counts_the_payments_of_every_scope`) fails when a service reads a lease's payments through the selected scope only and does not also ask for those of other scopes. A second test (`test_no_other_code_reads_the_frozen_advance_credits_of_the_snapshots`) fails when code other than the statement that writes the frozen breakdown reads it, which would reconcile a credit with the statements of one scope only.
- **Set-off of a surplus on a lease (#806):** what a position was paid beyond its Soll settles the oldest due open position **of the same calendar year and the same payment type** (owner decision of 2026-11-23, „Je Jahr und Art“; it narrows the one of 2026-11-22). The deadline monitor and tenant notices allocate refunds and rent together across the lease (#1439), so the remaining positions can differ from the ordinary statement. A surplus of rent settles the oldest due open rent of that year, a surplus of an operating advance the oldest due open operating advance of that year, a surplus of a heating advance the oldest due open heating advance of that year. The pure engine does it in `account_statement(…, set_off_surplus=True, period=…)` after the allocation per month and type. For notices, `dunning_account` reserves annual amounts for rent and advances while allocating refunds across years. The operating-cost settlement does not read the statement (it sums the booked advance payments per type) and is untouched: the money a surplus moves stays within its type and year, so the settlement's advance sums and this set-off never count the same money differently.
  - **Which types take part:** only the payment types that have a Soll in the tenant statement, the lease's periodic rent and advance payments: `KALTMIETE`, `NK_VORAUSZAHLUNG` and `HK_VORAUSZAHLUNG` (`TENANT_SOLL_TYPES` in `engine/mietkonto.py`, next to `tenant_expected_charges` that charges exactly these; a test fails when the two differ), each type within itself. A payment of any other type on a lease, a `NACHZAHLUNG` (the balance of a settlement) or a `KAUTION`, has no Soll in the statement: it is no money paid beyond a charge, so it never feeds a surplus, and a refund of such a type is no charge a surplus was meant for, so it is never settled by one. A `NACHZAHLUNG` stays a position of its own (a credit of what was paid); a deposit is not part of the statement at all.
  - **Which year:** the year of a position is the calendar year of its month. A payment without an assigned year counts in the year of its value date (one without a value date in no year and settles nothing). A payment assigned to a year without a month is a credit of that year. A statement reads the complete calendar years its period touches, the positions of the lease as the lease defines them (a lease that begins or ends inside a month shortens it, the edge of the requested period does not), and every booked payment assigned to those years. It computes no other year: the Soll and the payments it works on are those of the years of the period, so the work of a statement grows with the years the period names and not with the age of the lease (the payments of the lease are loaded by the one query they always were, and only filtered in memory).
  - **What is not set off, and what the manager does:** nothing is set off across the year end, between rent and advance payments, or between operating and heating advances. A surplus that is larger than the due debt of its year and type, or that finds no due open position of its type in its year, stays visible as a credit (negative open amount) of the position that holds it, and no position goes below zero by a set-off. Example: December 2025 rent unpaid and 1.000,00 EUR paid for January 2026 (500,00 EUR owed): the 500,00 EUR over stay a credit of January 2026 and a notice over 2025 still demands December's 500,00 EUR; the manager rebooks the payment if it was meant for December (a booked payment is reversed and booked again for the month and type it was meant for), or refunds the credit (a payment with direction `OUT`). The sentence that a notice never demands more than the lease owes therefore holds per calendar year and payment type, not over the lease.
  - **Which positions:** the open positions of that year and type that are due at the reference date of the calculation (`as_of`: the cutoff of the rent account, the reference date of a notice or of the deadline monitor, otherwise today), the oldest due date first. A position that is not yet due is not settled early and does not become arrears earlier. Every reader passes its own reference date; a reading at today's date instead of the reference date settles nothing that is due only between the two (tests: `test_dunning_lease_set_off.py`).
  - **Which surplus:** a negative open amount of a position of a type that takes part, the oldest money first, by the value date of the payment that produced it. A refund (`OUT`) reduces what was paid on its position and with it the surplus, the latest money first; a surplus that a refund takes back settles nothing. A refund booked for a month where nothing is owed is itself an open position (soll 0,00, open > 0) that a surplus of its type and year can settle; a refund without an assigned year is outside this annual set-off. Dunning settles it separately (#1439).
  - **What the statement period shows:** the requested period only selects which of the positions are listed: the months it names, and the positions it lists are the ones left open after the set-off. The set-off reads every month in full, so a payment of a whole month is never taken for a surplus because the period ends or starts inside that month; the row of such an edge month shows the Soll of the period itself, day-accurate as a statement over a part of a month always showed it (§2.1), against the Ist the set-off left on the month. Soll stays; Ist and the open amount move from the position that was paid too much to the position it settles, so `open = Soll − Ist` holds on every listed row. The totals of the statement (`soll_total`, `ist_total`, `balance`) and the due and not yet due balance add up the listed rows, so the rows, „Saldo“ and „Rückstand“ always agree; for the whole of the years touched they are what was charged and paid. A view of one calendar year depends on no month of another year. For 500,00 EUR rent and 100,00 EUR advance a month in 2025 and 1.000,00 EUR booked as Kaltmiete for June, the open items of 2025 show 6.200,00 EUR (12 × 600,00 − 1.000,00): January's rent and June's rent read „ausgeglichen“, January's advance and the other months stay open; the notices over January to May (2.500,00 EUR) and June to December (3.700,00 EUR) add up to the notice over the year. With 850,00 EUR rent and no advance they show 9.200,00 EUR; January stays open with 700,00 EUR. The same lease since January 2024 with nothing paid for 2024 shows the same 6.200,00 EUR for 2025: 2024 takes nothing of it. The dashboard and the owner statements (Hausgeld, special levies) do not set off: the dashboard reads totals only, and an owner's credit stays on its position. In an ordinary statement, a payment without an assigned year counts in the set-off in the year of its value date, and is listed only with a period that holds its value date: the payments of one year that the period holds are one position, those it does not hold and those of another year are positions of their own. Dunning allocates the whole account independently of the notice period and selects whole claims by their due dates afterwards (see §M7 below).
  - **Interest** runs on what is left after the set-off. A position that a surplus settled bears interest on the settled part only until the value date of the payment that produced the surplus, as on a partial payment on that day; a surplus that was there before the due date causes no interest at all. Notices over parts of a year bear together the interest of one notice over the year.
  - **Issued notices** keep their stored amounts, positions and PDF; only notices and previews made afterwards use the set-off.
- `open_item` is computed as a **pure function** (`app/engine/mietkonto.py`) and delivered via a **read-only API endpoint** (list per person/property). No row is materialized per month, there is no generation job, and no second truth that could drift.
- **M7 delimitation (no anticipation):** Dunning levels/history (M7) need a per-item anchor (a dunning status "sticks" to a specific overdue item). M6 supplies the *computed* overdue items as input; whether M7 materializes a small persisted dunning/status record from them (referencing person/period/type) is **[§18/domain F6-1]** and M7's concern. **M6 does not decide the dunning persistence.**

**Counterparty/type consistency (CHECK on `payment`):** tenant-related types (`KALTMIETE`, `NK_VORAUSZAHLUNG`, `HK_VORAUSZAHLUNG`, `KAUTION`) require `tenant_profile_id NOT NULL` and `owner_profile_id NULL`; owner-related ones (`HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL`, `SONDERZAHLUNG`) the reverse; `NACHZAHLUNG` allows both (depending on the addressee), but requires that **exactly one** person is set. These CHECKs prevent a payment from being recorded type-inconsistently (basis of the unambiguous DERIVED assignment, §6).

---

## 2. Expected-amount generation (Soll) — monthly basis (consistent with ADR-0007)

The expected amount (Soll) is **derived** (ADR-0009) and computed per (person, period) as a pure function. **Monthly** basis — consistent with ADR-0007 E4-3b (Hausgeld as 12 equal monthly installments) and with SDD §6.7 ("expected-amount posting per period").

### 2.1 Tenant expected amount (per lease)

```
monthly expected without rate change = valid base rent + valid operating and heating advances
                                       (lease_agreement + lease_rent_change)
```

- **Effective-date changes (Phase 2, T23):** `lease_rent_change` adds complete base rent/operating/heating rates without overwriting the original contract amounts. Each rate applies from its effective date inclusive; the last previous rate also continues to apply when a query begins later. Several daily segments are summed exactly per month/component and only then rounded to the cent, commercially (a half cent rounds up, `round_money`, ADR-0005); constant rates keep the existing largest-remainder partial-month logic. Example March 2026: 700 EUR through March 14, 750 EUR from March 15 yields 727.42 EUR base rent, operating costs 150 EUR unchanged. Example February 2026: 650.00 EUR through February 14 and 700.01 EUR from February 15 gives (14 × 650.00 + 14 × 700.01) / 28 = 675.005, so the Soll is 675.01 EUR. The Soll is derived on every read (ADR-0009), so a statement shows the rounded value for every month at once; stored documents (dunning notices, finalized settlements) keep the figures they were issued with. History append-only, effective dates unique per lease; organization/parent RLS and prepare permissions apply, financial lock before lease lock. Existing bookings/final snapshots remain unchanged.
- **Operation (Phase 2, T24):** Every lease history in the unit shows original rates and changes with their source; "Miete ändern ab …" ("Change rent from …") records the full valid base rent/operating/heating rate. The date must lie within the contract limits displayed inclusively, cent-exact strings up to `Numeric(14,2)`, no floating-point arithmetic. Write roles can add entries, READ_ONLY can only read; load/server errors are visible, inputs are kept and the dialog is locked against double actions/closing during the POST. The browser acceptance run demonstrates unchanged original data after reload and 24 tenant ledger items with an annual expected amount of 10,650 EUR for +50 EUR from April 1, 2026.
- **Letters and lease documents (#219):** The shared `rate_on` resolver supplies the base rent and both advances valid on the document date, inclusive of that day's change. The built-in contract and `vertrag.mietaufstellung` show separate **Betriebskosten-Vorauszahlung** and **Heizkosten-Vorauszahlung** lines for explicit separate rates or legacy rates with positive heating, plus **Monatliche Gesamtmiete** (750 + 150 + 90 = 990 EUR). Existing `vertrag.vorauszahlung` templates also expand to those advance/total lines for positive heating. A legacy rate with zero heating keeps its single-amount text; unchanged leases preserve their previous contract text and rendered PDF bytes. A changed rate is dated rather than called “Originalvertrag”. Issued originals and request replays remain stored bytes; source/contact/export checks are unchanged. See [document usage](operations/tasks-and-documents.md#lease-contracts-and-handovers-37).
  A document at the end of a tenancy uses the last inclusive tenancy day as the latest rate date.
  The summary shows that “Stand DD.MM.YYYY” and includes the total even at zero heating. A contract
  dated later still carries its selected document date. A historical circular uses the last tenancy
  day as its existing **Stichtag**, which determines its letter date and recipient set. The
  historical rule leaves the original single-advance rendering in place for unchanged rates
  before the last tenancy day and for open leases.
- **Advance mode (#311):** “Vorauszahlungsart” records the choice on the original lease or the full effective-dated rate. “Gemeinsam inkl. Heizkosten” uses one `NK_VORAUSZAHLUNG` amount, displayed as including heating in the account and contract. “Betriebs- und Heizkosten getrennt” uses `NK_VORAUSZAHLUNG` for operating costs and `HK_VORAUSZAHLUNG` for a positive heating charge. Omitted mode on a dated change inherits the effective rate's mode. A missing mode on an existing rate keeps its legacy interpretation, including zero heating. The original mode can be corrected before bookings or finalization. Later changes go into the rent history.
- **Prepayment across a mode change:** The immutable booking audit captures the advance modes in effect over the assigned period at booking. Later tenancy end edits preserve that booking-time evidence. If that month later has separate charges, the account and dunning reconcile the two advance obligations against the joint payment under their common due date. Named payments stay on their original component, including any overpayment. If a named overpayment leaves only the other component due, the joint receipt credits that remaining obligation. Otherwise any unresolved joint balance stays joint, and bank matching leaves a new payment's component assignment to the manager. The recorded payment types and amounts stay frozen. What a named overpayment then still holds as a surplus settles the oldest due open position of its calendar year and type like any surplus (§1.4, #806): a surplus of the operating advance settles an earlier operating advance of the year and never the heating advance or the rent.
- **Mid-year start/end (day-accurate partial months):** If the lease begins/ends in the middle of a month, the expected amount of the partial month is **pro rata**. Basis: monthly, the partial month computed day-accurately via the same `app/engine/periods.py` arithmetic as M3 (day-inclusive, ADR-0004/0006). **[§18/domain F6-4]** whether a partial month is computed day-accurately (`days_occupied_in_month / days_in_month`) or as a flat full/half month — handled differently under leases/in practice. **Provisional assumption:** day-accurate partial month (consistent with M3); clearly marked, requires domain sign-off.
- **Read boundary:** `lease_agreement.valid_to` is stored half-open; the expected-amount function reads via `db_exclusive_to_engine_inclusive` (ADR-0006) — the **same** read boundary as M3, **one** definition. This way the last rental month counts correctly (no off-by-one at lease end).
- **Due date:** `KALTMIETE` and both advance types use the statutory third working day (§ 556b(1) BGB), excluding Saturdays, Sundays and the property's statewide holidays. A missing federal state means nationwide holidays only. Count inclusively from the actual rental interval's start: the later of month start and lease start, including holidays across month/year boundaries. Reporting-period clipping and rent changes never restart the count. Day-exact amounts are unchanged. See [holiday coverage](operations/bank-and-payments.md#rent-due-dates-and-holiday-coverage).

### 2.2 Owner expected amount (per owner, from the finalized economic plan)

```
n = plan_instalment_count(plan.period_start, plan.period_end)   # calendar months, at most 12
installments(line) = distribute_amount(line.planned_amount, [Decimal(1)] * n)
monthly expected(owner, month k) = sum of the owner's line installments[k]
                                  (from the FINALIZED economic_plan)
```

- The source is each `OWNER_ADVANCE.planned_amount`, the annual advance from the finalized plan. The central largest-remainder split (ADR-0005/0007 E4-3b) yields `n` cent installments whose sum equals that annual advance exactly, for every accepted plan period (#602): a twelve-month plan of 1000.00 EUR becomes four installments of 83.34 EUR followed by eight of 83.33 EUR; a plan of 3000.00 EUR from 01.07. to 30.09. becomes three of 1000.00 EUR. `n` is the number of calendar months the plan period touches, at most twelve, and comes from the same function the Wirtschaftsplan engine splits with, so the plan page, the PDF and this ledger show the same amount; a month the plan covers only partly is a whole installment, and the count belongs to the plan, not to the reporting window. Index `k = 0` is the plan's first calendar month, including a mid-month start; a later reporting window retains this index. Months with `k >= n` have no installment, even when a mid-month plan touches thirteen calendar months. Without a plan end the engine assumes the twelve installments of a full year. Finalized plans, their stored `monthly_amount`, finalized snapshots and finalized settlements are not recomputed. See [M4 §5.3a](m4-weg-abrechnung.md#53a-plans-shorter-than-twelve-months-602).
- **Only finalized plans** yield a binding monthly Hausgeld expected amount (a `draft` plan is not a resolved expected amount). Without a finalized plan, no Hausgeld advance is invented. Since Phase 2 (T32), explicitly created, frozen special levies (Sonderumlagen) can be added independently of this as a one-time owner expected amount.
- **Multiple units per owner:** The plan has one `OWNER_ADVANCE` row per (owner, unit); the owner's expected amount per month is the **sum** of installment `k` over their units (exact, no further rounding — cent + cent = cent, m3 §4.3).
- **Resolved due date (#206):** The finalized plan's `monthly_due_day` selects a calendar day, default 1. `engine.fristen.owner_due_date` shifts Saturday, Sunday or a public holiday forward to the next working day, using the property's state or nationwide holidays when it has no state. This selects a calendar day; it does not count the tenant's third working day. Day 3 gives 03.07.2026 and 05.10.2026; the default gives 02.03.2026. Owner charges, ledger rows, dunning and the deadline monitor share that date. It lies inside the plan's period (#898, owner decision of 2026-11-28): a plan that begins after the due day of its first month (plan 15.07.–10.09.2026, due day 1) has its first installment due on the plan's first day, moved to the next working day when that day is a Saturday, a Sunday or a holiday (a plan beginning on Saturday 15.08.2026 gives Monday 17.08.2026); the last installment of a plan whose regular due date lies after the plan's last day (due day 25, plan ending 10.09.2026) is due on that last day, which is not shifted. One-off levy dates remain unchanged.
- **Cutoff and full balance:** The Hausgeld account of a unit (#1125, [M4 §2.4b](m4-weg-abrechnung.md#24b-the-hausgeld-account-of-a-unit-1125)) accepts `as_of` independently of the full reporting period and defaults it to the current date. `due_balance` and `not_yet_due_balance` partition signed open amounts, including credits, using the existing #170 classification. Due dates at the cutoff are due; dunning includes unpaid amounts only after their due date. The full Soll, Ist, Saldo and payment allocation do not change. New owner notices name the monthly due date; old included-item snapshots and issued output are not recomputed from the current plan.
- **Historical compatibility:** Existing explicit days 29–31 remain stored and visible as resolved. If the day is absent from a month, the derived date first clamps to that month's final calendar day, then shifts to the next working day. A historical day 31 therefore gives 02.03.2026 for February 2026 (28 February is a Saturday). Historical NULL is read as day 1. No frozen column, snapshot or issued PDF is rewritten; new input still accepts only 1–28.
- **Deadline monitor:** Owner arrears use the unit accounts and the overdue filter within the selected WEG scope (or the complete unclassified organization); a unit's overdue item counts once, not once per co-owner (#1125). The scoped monitor counts frozen levies for each unit, including levies outside any active finalized plan. Levies for the same unit and month share the existing payment allocation, even when a plan starts or ends that month. If active finalized plans for the same property share a billing month, the monitor returns a conflict (`hausgeld_plan_ambiguous`). This can still occur with older duplicate plans or with disjoint periods sharing a month, for example one ending on 14 March and another starting on 15 March. The monitor still refuses both cases even though finalization now prevents new duplicates (#1168).
- **Dated ownership and dunning:** Owner dunning (per unit since #1127, [M4 §2.4c](m4-weg-abrechnung.md#24c-owner-dunning-per-unit-1127)) and the per-owner calculation below are limited to the finalized plan's period; the Hausgeld account of a unit (#1125) owes each installment as one claim of the unit to the owners of its due date, so what follows says who owes which installment, not what the account shows. **An installment is owed in full by whoever is the owner of its unit on its due date** (#898, owner decisions on #788 of 2026-11-22 and 2026-11-23): month `k` charges installment `k` (at most twelve calendar months per unit) to the owners on the due date of month `k` above, and nothing is split by days; the owner on that date owes the whole installment, the other owner nothing of it. The due date is also the `due_date` of the row. Karl until 15.07.2026 and Lena from 16.07.2026 at 400 EUR per month (due day 1): Karl owes January to July (July is due on 01.07.), Lena August to December (August is due on Monday 03.08., the 1st is a Saturday); 2800 EUR and 2000 EUR for the year, 4800 EUR with the unit. Karl until 01.07. and Lena from 02.07. leaves July with Karl (400 EUR; the day split gave 12.90 EUR and 387.10 EUR), Lena from 01.07. gives it to Lena. A plan that begins after the due day of its first month moves that due date to its first working day, so the buyer owes every installment of plan 15.07.–10.09.2026 of 3000 EUR when the unit was sold with effect from 10.07. or 15.07. (3 × 1000 EUR, the first due 15.07.), and the seller owes July when it was sold with effect from 20.07. (1000 EUR; the day split gave 294.12 EUR); see [M4 §5.3a](m4-weg-abrechnung.md#53a-plans-shorter-than-twelve-months-602). Ownership transitions are still applied in one walk from the plan's beginning to all installments of each line, so a later reporting window replays them. Continuing co-owners retain their own installment cents; a full departing share passes to its unambiguous successor, including a sole remaining co-owner; concurrent successors split a passed share by positive MEA shares. Zero-rate shares stay zero. Ambiguous transfers are refused, and so is a unit without an owner on any day of the plan months, whether a due date falls on it or not (`hausgeld_ownership_invalid`). Payments stay with the payer's group: Lena paying 400 EUR for July is, in the account of the unit, a credit of her own group, Karl's July stays open, and nothing moves between the two. A draft owner notice of a scoped plan whose Hausgeld months no longer equal the unit's charges (a correction of the plan lines or of the due day recorded after the draft) is refused at issue with 409 `dunning_hausgeld_moved`, like the levy guard of #681; issued notices are documents and stay. The paid amounts of any owner draft are read again at issue against the Soll the draft froze, and a difference refuses the issue with 409 `dunning_principal_changed` (#1065, [issuing a dunning draft](operations/bank-and-payments.md#issuing-a-dunning-draft)). For Karl through June and Lena from July at 400 EUR per month, each account and dunning principal is 2400 EUR for the year: a unit notice covers one group of owners, so there is one notice for January to June (Karl) and one for July to December (Lena), and a period across the change is refused with 422 `dunning_unit_owners_changed` (#1127). The annual settlement's frozen plan basis remains unchanged.
- **Payments per property (#675):** The Hausgeld account of a unit reads the payments of the unit's property only (it has one); a unit notice (#1127) reads that account, so it subtracts the payments of the unit's property only; an owner notice made per owner before it subtracted the owner's booked payments of one property only: the one asked for (`property_id`, which the deadline monitor and the bank assignment pass), otherwise the property of the selected accounting scope, otherwise the property of the selected economic plan (`PaymentService.owner_payments_property`, one function for both). A receipt booked for WEG A therefore never reduces what WEG B shows as open: with a Hausgeld of March of 400,00 EUR in A and 200,00 EUR in B and a receipt of 400,00 EUR for A, the unit account and the notice of B both show 200,00 EUR open and A shows 0,00 EUR. Without scope and plan a notice is the owner's over every property, as before (a notice then belongs to the one property of the payments that make up its items, see "Escalation levels"). Rent and the other tenant accounts are not affected.
- **Unit view without a plan, and one wording for the due date (#753, #1125):** In **Mietkonto** → “Einheit (Hausgeld)” (the select “Einheit *” lists “<WEG-Objekt> · Einheit <Nummer>”, a header names “Eigentümer im Zeitraum: …” with dates where the owners change, and a claim whose due date falls in a gap of the ownership history is marked “Eigentümer unbekannt”) the option without a plan reads “Ohne Wirtschaftsplan (nur Sonderumlagen und Ist)”. Such an account has no Hausgeld Soll: only frozen special levies are Soll, and every booked payment of the owners of the property that is credited to the unit is Ist. A note says so, under the form until “Abrufen” loads the account and then under “Kontoauszug”: “Ohne Wirtschaftsplan wird kein Hausgeld-Soll gezeigt, nur Sonderumlagen. „Hausgeld buchen“ bucht Zahlungen, nicht das Soll. Als Ist zählen die Zahlungen der Eigentümer des Objekts, soweit sie dieser Einheit zugerechnet werden.” A property asked for in a service call of the owner dunning that differs from the property of the selected scope or plan is refused with 422 („Das Objekt passt nicht zum gewählten Abrechnungskreis.“, „Der Wirtschaftsplan gehört nicht zum gewählten Objekt. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört.“) by `PaymentService.owner_payments_property`, instead of being read over them; the unit account refuses a plan of another property with 422 „Der Wirtschaftsplan gehört nicht zum Objekt der Einheit. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört.“. With a plan chosen the plan page and the account word the due date alike: “Fälligkeit: jeweils zum N. des Monats. Fällt der Termin auf einen Samstag, Sonntag oder Feiertag, gilt der nächste Werktag. Liegt er vor dem Beginn des Plans, gilt der erste Werktag des Plans; liegt er nach dem Ende des Plans, gilt der letzte Tag des Plans.” (the plan page shows the due day and the rule in two lines, the account as one note under the form), and a Hausgeld row whose due date is not the plan's due day of that month adds “Verschoben vom DD.MM.YYYY” below “Fällig am DD.MM.YYYY”; a levy row never does. Due day 1 in 2026: January is moved off New Year's Day to “Fällig am 02.01.2026” (“Verschoben vom 01.01.2026”), February and March from the Sundays 01.02. and 01.03. to 02.02. and 02.03., May from Friday the 1st (a holiday) to 04.05.; April stays 01.04. and has no such line. The words are those of [DESIGN.md](../DESIGN.md#rent-and-owner-account-due-date-split).

#### Special levies since Phase 2 (T32)

`GET/POST /api/special-levies` extends the existing account with explicitly created
special levies. Required are the property, the complete WEG scope, a positive
cent-exact total amount and a due date; a resolution may optionally be referenced and
must belong to the same property and the same organization. Partial scopes are not
treated as a complete property-wide levy. All units need a positive MEA (co-ownership
share, Miteigentumsanteil) and owners valid on the due date; multiple owners need
positive shares, which are normalized within their unit. The existing remainder
distribution preserves the total cent-exactly.

The creation freezes owner, unit, history row, effective MEA and amount per share.
Header and shares are append-only; later MEA/history changes do not alter this
obligation. The owner account takes it over exactly once as `SONDERZAHLUNG` in the due
month, only if the due date falls within the selected reporting period. An economic
plan is not required for this. Existing booked `SONDERZAHLUNG` inflows are credited
via the same expected/actual path; payments, reversals and old settlement snapshots
are not changed in the process. READ, prepare, source and organization boundaries also
apply to the new source. Since T33, `/sonderumlagen` shows the frozen shares with
names and separate READ/prepare scope selections. The existing account and dunning
forms support special levies without an invented economic plan; for such a dunning
notice the WEG property is selected explicitly. The dunning calculation receives the
actual due date: a levy due June 15 is not yet overdue on June 14/15. With several due
dates in the same month, the combined monthly payment is credited exactly once, oldest
due date first; Hausgeld and other payment types remain separate. Previous undated
monthly items keep their previous rules.

The immutable dunning context records the levy IDs used as well as the scope, owner
and reporting period. For this, migration 0128 extends the existing provenance check;
it refuses a downgrade as soon as levy provenance that is already in use would
otherwise be lost. A downgrade-and-upgrade run without such contexts and the refusal
when provenance is already recorded are tested. Issued letters, snapshots and shares
are not changed retrospectively.

### Accounting scope for tenant dunning notices

In **Mahnungen → Neue Mahnung anlegen**, selecting the tenant and lease leaves
the accounting scope for the manager to choose. If scoped payments require a
scope, submitting without one returns HTTP 409 and creates no draft. The form
explains in German that an exact accounting scope and review of unclassified
inputs are required. Select an eligible **Abrechnungskreis** and submit again
to calculate the notice for that scope.

### Default interest on dunning notices

An administrator sets the three fees and enables interest under **Mahnungen → Mahneinstellungen**.
All organization members can read the settings. Without saved settings, fees are 0.00 / 2.50 /
2.50 EUR and interest is off. The fees apply to **tenant** notices only; the settings say so and
point to the property for owners. A per-notice fee override takes precedence. In individual
tenant and owner drafts, a blank override uses the configured fee (the fee of the owners' resolution
for an owner notice, see below) and `0,00` explicitly sets the fee to zero. An invalid override leaves
the form open for correction. Individual and batch drafts use the same organization policy for interest
and for tenant fees.

### Reminder fees of owner notices: held per WEG property with the resolution date (#1054)

Nothing in the law or the contract says on what basis an owner owes a reminder fee; in a WEG the owners
decide it. A WEG property (management type WEG, or MISCH, whose owners are the same owners of a
community) therefore holds the fee per dunning level that its owners resolved, with the date of the
resolution, in the table `weg_dunning_fee` (migration 0229): `property_id`, `level` (1 to 3), `amount`
(not negative, two decimals) and `resolved_on`, one row per property and level. An administrator
enters them on the property page under **Mahngebühren für Eigentümer** (three levels, the date of the
resolution next to each amount). A saved row is replaced by a later save of the same level; every change
is written to the audit log (`weg_dunning_fee.saved`, with the previous amount and date).
An unchanged row is not written again.

A new owner notice takes the fee of **its property and its level** from there and charges **0,00 EUR where
no row is held**: the organization fees of the settings never apply to an owner. A row of 0,00 EUR is a
resolved fee of nothing and is told apart from no row only by the date: the fee line of the notice and
of its PDF reads „Mahngebühr (Beschluss vom 12.03.2026)“ exactly when a row was used, and „Mahngebühr
(Stufe 2)“ otherwise. The fee of another property or of another level is never used, nor is a fee resolved
after the notice's Stichtag. Interest still runs on the principal only. The total is principal plus
interest plus fee, to the cent.
The free override fee of an owner notice stays and wins over the held fee; a notice with an override names
no resolution, because its fee is not the resolved one. A notice for a unit (#1127) carries the held fee of its
WEG once, however many owners it names.

A held fee applies from its resolution date, including that day (#1191). If the Stichtag precedes
the resolution, the notice charges 0,00 EUR and names no resolution, even for a held fee of 0,00 EUR.
Each level keeps only its latest saved resolution. A backdated notice therefore charges no held fee
even if a resolution since replaced was in force on that day. Saving a date after today in Germany
is refused. For level 1 the message reads
„Beschluss vom (Stufe 1): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen.“

For example, Gartenstraße 5 holds 5,00 EUR for level 1, resolved on 01.12.2026. For Anna's March
Hausgeld of 400,00 EUR without interest, a level 1 notice with Stichtag 16.06.2026 demands 400,00 EUR
with a fee of 0,00 EUR and no resolution. With Stichtag 05.12.2026 it shows
„Mahngebühr (Beschluss vom 01.12.2026)“ 5,00 EUR and a total of 405,00 EUR.

The fee and the date are frozen with the draft (the date as an internal key of the first frozen item,
next to the property). A draft made before revision 0229 keeps the fee it stored, and so does a draft
whose held fee is changed afterwards: issuing recomputes nothing of fee and interest, as before. The
tenant path and `DunningSettings` are unchanged (a tenant's level 2 notice still carries 2,50 EUR by
default). The decision is a product rule (question 8 of #785), confirmed on 2026-12-09, see
ADR-0007.

Hand figures (Gartenstraße 5, Anna's March Hausgeld of 400,00 EUR, reminded once): without a held
fee the level 2 notice demands 400,00 EUR principal and a fee of 0,00 EUR, total 400,00 EUR (until
now 402,50 EUR). With 5,00 EUR held for level 2 resolved on 12.03.2026, the level 2 notice shows
„Mahngebühr (Beschluss vom 12.03.2026)“ 5,00 EUR and a total of 405,00 EUR; the notice of Lindenweg 2,
which holds none, shows 0,00 EUR, and a tenant's notice still shows 2,50 EUR.

The setting is read when a draft is made (`DunningService.terms`): a draft made while interest was off holds none and
keeps none when the setting is switched on later or the draft is issued; the next notice for the same arrears is made
with interest. Only a notice with a stored calculation (`interest_snapshot`) shows a figure; one without it shows
„nicht berechnet“ and the reason ([usage](operations/bank-and-payments.md#default-interest-on-dunning-notices-verzugszinsen)).

With interest enabled, each overdue item accrues simple interest from the day after its due
date through the notice date. The item is split at base-rate changes and on the booked value
date of each partial payment. That date uses the reduced principal. The existing period
assignment, payment allocation, open balances and notice eligibility still apply.
The annual rate is the statutory base rate plus 5 percentage points for residential leases and
owners, or 9 for a unit with usage type `GEWERBE`. Each segment accrues
`principal × annual rate × calendar days / 36500`. Round the sum per item to cents with
`ROUND_HALF_UP`, then sum the rounded items. Displayed segment amounts use differences between
rounded running totals so they reconcile to the frozen item amount. Interest accrues on the
overdue principal only, the principal that is left after a surplus of its calendar year and payment type was set off (§1.4): 600,00 EUR rent due 4 March 2026 and an April rent paid with 1.000,00 EUR on 10 April 2026 leave 200,00 EUR open and accrue 600,00 EUR for 36 days and 200,00 EUR for 22 days to 1 May at 6.27%, 4,47 EUR.

For owners and tenants, a refund without a period is due on its value date. For that refund
and the positions of the same type on the same debtor account, each day's cover follows the
notice allocation with all assigned outgoing payments valued after that day removed.
Every booked receipt counts in each allocation whatever its date, but covers the claim only
from its value date (always if undated). The full ledger still decides which claims appear
and their principal. Existing drafts and issued notices keep their stored amounts.

- A payment of 900,00 EUR on 1 March 2026 against March Hausgeld of 400,00 EUR covers a
  refund of 500,00 EUR on 10 March. Taking back 500,00 EUR against March on 10 September
  leaves 500,00 EUR open. Through 1 October the interest is 500,00 × 6,52 % × 22 / 365 = 1,96 EUR.
- With the same March payment and September withdrawal for rent, unpaid April rent of
  400,00 EUR due on 3 April takes priority over a refund of 500,00 EUR on 10 April.
  Only 100,00 EUR covers the refund until 10 September. The refund bears interest on
  400,00 EUR for 81 days at 6,27 % and 71 days at 6,52 %, then on 500,00 EUR for 22 days
  at 6,52 %. April rent bears interest for those last 22 days. Through 1 October the
  amounts are 12,60 EUR and 1,57 EUR, totalling 14,17 EUR.

The premium follows from the usage of the unit, not from the tenant. Decision #30 allows 9 points
only for a debtor who is not a consumer, and the software takes a unit of usage `GEWERBE` to mean
exactly that; every other unit gets 5 points (owner decision of 2026-11-22 on #815). There is no
consumer flag on tenants, so a consumer who rents a commercial unit is charged 9 points. A tenant
notice stores the rule beside the premium (`interest_snapshot.premium_rule` is `unit_usage`), and
its detail page and its PDF state it: for a commercial unit "Die Einheit wird gewerblich genutzt,
deshalb wurden 9 Prozentpunkte angewendet (Annahme: kein Verbraucher)", for any other unit
"Die Einheit wird nicht gewerblich genutzt, deshalb wurden 5 Prozentpunkte angewendet", each with
the other premium as the alternative. Owner notices always use 5 points and state no rule. The PDF
is rendered again from the frozen notice on every download and mail dispatch, so a notice issued
before the rule was stored has no `premium_rule` and is rendered exactly as before, without the
sentence.

Migration 0174 seeds the global `base_interest_rate` catalog with the January and July rates
from 2002 through July 2026; revision 0254 adds the rate from January 2027. Verify future entries against the
[Bundesbank rate history](https://www.bundesbank.de/de/bundesbank/organisation/agb-und-regelungen/basiszinssatz-607820)
and publish each new half-year through a release migration. The first half-year comes from the
[Bundesbank's December 2001 announcement](https://www.bundesbank.de/resource/blob/680962/59e9f594e1d5c41d967c8b810a7f3d19/472B63F073F071307366337C94F8C870/2001-12-28-basiszinssatz-46382-download.pdf).
When a required half-year is missing, the API returns 409 and the user sees which rate is missing.

For 400 EUR January rent unpaid on 1 March 2026 the residential notice records 54 days at 6.27 % (the rent is due on
the third working day, 6 January, so interest runs from 7 January): 400,00 EUR x 6.27 x 54 / 36500 = 3,71 EUR, total
403,71 EUR. That holds for a property outside Baden-Württemberg, Bavaria and Saxony-Anhalt or without a federal state;
there 6 January is a holiday, the rent is due on 7 January, and the notice records 53 days and 3,64 EUR. In every state the Hausgeld of an owner is due on 2 January (§ 193 BGB, 1 January is a holiday), 58 days, 3,99 EUR.

For 100 EUR due 7 April 2026, the residential notice through 31 October records 84 days
at 6.27% (1.44 EUR) and 123 days at 6.52% (2.20 EUR), totaling 3.64 EUR in interest.
The stored snapshot supplies the detail and PDF with dates, principal, days, base and annual
rates, premium, the rule of the premium, and interest amounts. Existing issued notices retain their stored fees,
interest and single-rate snapshots. The tenant ledger displays the fees and interest of
issued notices for the selected lease separately from Soll, Ist and Saldo. For an unscoped
notice, the frozen snapshot records its source lease. Historical tenant notices without a
verified lease assignment remain in **Mahnungen**. The calculation creates no expected charges.

The notice detail shows principal and interest first in the frozen calculation,
and the open amount first in the arrears table, so these values are readable at
360 px without scrolling sideways. Other table columns remain scrollable within
their card. `Ausgestellt am` shows the stored issue instant as `TT.MM.JJJJ, HH:MM`
in German time (`Europe/Berlin`); API responses carry ISO timestamps with timezone.

Since T53, individual and selected tenant dunning notices use the same
history-sensitive tenant ledger path. The non-writing dunning-run preview filters
principal claims strictly greater than the explicitly chosen threshold. Confirmation
creates the chosen drafts atomically; changes to sources/escalation make a new preview
necessary. Repeating a request whose outcome was unclear returns the same original
drafts after renewed prepare/source admission. This includes an exact retry of a committed
legacy request that used the former rate field. New applies and all previews use the saved
policy. No M6 payments are added, old issued
letters/PDFs are not changed and nothing is sent.

### Escalation levels (M7)

Notices, draft checks and the deadline monitor use the same allocation (#1439). A lease includes payments
from every accounting scope (#803). Each WEG unit stays separate by accounting scope and debtor group.

Allocate each payment type separately. Assigned payments cover their own positions first. A position
claims its shortfall if due by the reference date. Net bookings without a year by month key and value
date. A net payout is a refund due that day. A later refund takes nothing until its value date.

Count every booked receipt, even one valued after the reference date. A net receipt without a year
belongs to its value date's year. An assigned overpayment supplies only the excess, in the position's
year. Rent and lease advances can use money of their own year and type only (#806). This includes
payments assigned to a year without a month or to a month with no charge in the calculation,
such as a month before the lease starts or after it ends. These payments never settle a refund.
WEG positions and other types keep only their assigned payments. A refund can use net yearless
receipts and the surplus above a known positive charge of its type, across years and
month keys, before or after its value date.

Leave the least possible total open. Pay the oldest claim first, with a position before a refund on
the same day. Once each share is fixed, give each claim the oldest eligible money in that order,
preserving the shares of younger claims that need a particular year. Select overdue items by due date
within the notice period or plan. Interest follows each item's dated payments through the reference
date. A later payment reduces principal but leaves the interest balance intact through that date.
With a refund, the notice can name a different item from the account page. Without refunds the
ordinary allocation and interest are unchanged.

Examples with all other charges paid and annual interest of 6.27% where shown

- **Earlier credit (4).** With all 2026 rent paid by assigned payments, a receipt of 100,00 EUR on
  28.12.2026 clears a refund of 100,00 EUR on 10.01.2027.
- **Year end (6).** December rent of 500,00 EUR arrives on 28.12.2026. A refund of 50,00 EUR on
  20.12.2026 is repaid on 30.12.2026 or 05.01.2027. Either way nothing remains open.
- **Younger refund (7).** March rent of 500,00 EUR is paid without a year on 03.03.2026. An unpaid
  refund of 100,00 EUR on 15.05.2026 owes 2,39 EUR interest through 01.10.2026. The same holds if
  March receives 400,00 EUR on 03.03.2026 and the last 100,00 EUR on 15.08.2026.
- **Assigned surplus (8).** A payment of 600,00 EUR assigned to December 2026 covers rent of 500,00 EUR
  and clears the refund of 100,00 EUR on 10.01.2027.
- **Older refund (9).** A receipt without a year of 500,00 EUR on 05.01.2027 first pays the refund of
  50,00 EUR from 20.12.2026. January rent of 500,00 EUR due 03.01.2027 remains 50,00 EUR short with
  0,14 EUR interest through 10.01.2027.

The level counts per item. For each item that is overdue now, the service counts the
already-issued notices of the same person -- for tenants restricted to the same lease, whichever
accounting scope made them (below) -- whose frozen `included_items` contain that item; item identity is
`payment_type + period_year + period_month` (the engine's `item_key`, which a notice stores in
its items and the next notice counts with), plus the due date and levy id for a special levy
(`SONDERZAHLUNG`). The id identifies the levy even when an ownership correction replaces its allocations.
For an item without a year (a refund or payout booked without a period, #1187), the key adds
its value date as the due date. Two refunds on different days are two items and are counted
apart, and none of them is the item that a notice of the old rule stored with the year 0. A corrected or reversed payment, a part payment, and a moved due date of rent, an
advance or Hausgeld (it follows the property's federal state and holidays) do not make a new
item. The level of the new notice is one more than the highest of these counts, capped at the
highest level (3).
The whole notice carries that level and that level's fee (a tenant notice: from the organization's fee table;
an owner notice: the fee that the owners of its property resolved for that level, 0,00 EUR where none is held);
items are not levelled separately. Drafts count nothing, and notices for paid-off or
unrelated arrears do not raise the level of a later notice.

Examples with a monthly rent: a notice for January only and a notice for February only
(both issued) make a combined January and February notice level 2, because each month was
demanded once. If January was demanded twice and February never, the combined notice is
level 3; a notice for February alone is still level 1. A further notice for the same
single item escalates 1 -> 2 -> 3 and then stays at 3. An item first demanded inside a
combined notice has been demanded once, whatever level that notice had. The batch preview
and individual creation use the same count. The level and fee are frozen with the notice;
issued notices and their PDFs keep what they were issued with.

A tenant notice counts the demands of its lease across all the accounting scopes that cover the lease
(#818). The debt belongs to the lease, not to a scope (§2.2, accounting scopes and a lease's Ist, #803), so a
notice for months that another scope already demanded escalates exactly like a second notice inside one
scope; only the count crosses the scopes, while amounts, interest and the months a scope may demand stay
with the scope of the notice. Two rental scopes of 2025 cover one lease with a rent of 600,00 EUR and June is
open in both: the first scope issues a Zahlungserinnerung for June (level 1, no fee), and the second scope's
notice for the same June is level 2 with the level-2 fee of the organization (2,50 EUR by default), with a
principal of 600,00 EUR in both. A draft, a discarded draft, a demand for other months and a demand for
another lease of the same tenant raise nothing, as inside one scope, and a notice of the selected scope is
counted once. A member with a grant for one scope still sees no notice of the other: its notices are hidden by
row security, so the count comes from the database function `lease_item_demand_count` (0203, 0217), which answers
for the caller's own organization and returns one number, never a notice id, scope, date or text. It reads issued
notices, not money, so it does not depend on whether the inputs of the lease's property are classified: while a bank
account, a payment or another input of the property has no accounting scope, a new draft is refused, and the issue of
an existing tenant draft is refused too, because the paid amounts it demands cannot be read (the sentence names the
account to assign, #973); the count of earlier demands does not depend on it and finds a level that moved first
(#755, 0217).
The second scope's notice, list, PDF and rent account therefore show nothing of the first scope's notice, only
a level that counts it. Owner notices count per unit as described below.

Each special levy is one item for the unit, including the shares of all its co-owners.
The notice and Fristenmonitor distinguish levies due on the same day. The unit statement
and settlement still combine that day's amounts. The net payment for the month settles the
earliest due levy first. On one day the levy recorded first wins (creation time, then id).
Each takes up to its Soll and any excess stays as credit on the last position.
Interest rounds separately for each item before the notice adds the amounts.

Suppose levy A is due on 5 June. After reminders on 10 and 12 June the unit pays its
3.000,00 EUR on 20 June. Levy B is then recorded for the same date and amount.
On 28 June B starts at level 1 with no fee and a total of 3.000,00 EUR. If both were
still open, one notice would list both and charge the level 3 fee once.

An issued row without a levy reference counts for every levy of its due date, or of its
month and type if it has no due date. Issued notices keep their rows, amounts, level and PDF.
An older draft without a reference needs exactly one levy on that day to issue.
A joint operating
advance (`combined_advance`) demands the heating advance of its month too: after the joint
receipt is reversed, `HK_VORAUSZAHLUNG` is an item of its own again and counts the demand made
in the joint item.

**The level of a notice for a unit (#1127).** An owner notice is made for a unit and counts per unit and item: the
issued, not discarded notices of the unit that named the item, whoever paid. The notices made per owner before count
once per item, not once per debtor: for each debtor of the item the number of his issued notices of the unit's property
that named it, and of these numbers the highest, never their sum, is added to the unit's notices. Bernd Brandt and Carla
Brandt were each reminded once for the Hausgeld of January: the first notice of unit 2 for January is level 2
(„1. Mahnung“) with the level-2 fee (2,50 EUR by default), not level 3 („Letzte Mahnung“); the cap stays 3. The rest of
this section describes the notices made per owner, which keep counting this way.

An owner's notices count only within the same property (the WEG the notice belongs to): an
owner with a unit in WEG A and one in WEG B who was reminded about the Hausgeld of March in A
gets a Zahlungserinnerung (level 1) without a fee for the Hausgeld of March in B, and the next
notice for A is level 2, not level 3, because both WEGs have the same payment type and month.
Owner notices of a selected accounting scope are already kept apart by that scope (while a scope is
selected, only its own notices are visible, so special levies, which are always scoped, never
collide across WEGs); the property separates the notices of an organization without scopes. A new owner
notice stores its property in the first row of its frozen items as `_dunning_property_id`, hidden
from the API like `_dunning_lease_id`, and the next notice of the owner counts earlier demands of
that property only. The property is the one whose payments the notice reads (§2.2, payments per
property): the selected accounting scope, otherwise the economic plan; without both, the items are
booked payments of the owner of every property (a refund without a charge is an open item) and the
property is the one of the payments that make up the overdue items. If those payments belong to
several properties the notice is refused (422, choose a plan or an Abrechnungskreis), so every new
owner notice carries a property. An owner
notice issued before this rule carries none and counts for every property, as it always did.
Issued notices are not changed. Rent and the other tenant notices are not affected.

**Creditor of an owner notice (#799):** the letter of an owner notice whose property is managed as a community
of owners (`management_type` WEG or MISCH) names who demands the Hausgeld in a row
**Gläubigerin**: „Gemeinschaft der Wohnungseigentümer“ followed by the name and the address of the
notice's property (`Birkenhof, Gartenstraße 5, 10115 Berlin`; a property named after its street, `Gartenstraße 5`
at `Gartenstraße 5, 10115 Berlin`, shows the address once) and, below it, „vertreten durch“ and the name of the
organization that issued the notice. Issuing freezes both next to the addressee's name in
`frozen_display_names` (`weg_property`, `organization_name`; ADR-0012), so a later rename of the property or the
organization does not change an issued PDF. The property is the one the notice stores in its first frozen item
(`_dunning_property_id`, above). An owner notice of a rental (MIET) or single-owner (SEV) property has no
community of owners to name and issues without the row, as does a tenant notice (owner payments can be booked on any
property, so such a notice exists). A notice issued before, and a draft created before the
notice stored its property, has no creditor values: it renders without the row, as it always did, and the mail
copies already sent keep their stored PDF. The payment destination of an owner notice is a separate decision
(#578); the letter still says „auf unser Konto“.

Notices issued before the lease link was stored carry neither `_dunning_lease_id` in
their frozen items nor a scope context. When a new unscoped tenant notice is created, such
an old notice counts for the tenant, whichever lease it was for, as long as its frozen
items contain the item. A notice that carries a lease link keeps the
same-lease rule, and scoped tenant notices are matched on their lease in every scope. Issued
notices are not changed.

### 2.3 Expected-amount engine as a pure function

`app/engine/mietkonto.py`:
- `tenant_expected_charges(lease, period) -> list[ExpectedCharge]` — monthly expected-amount items (KALTMIETE/NK_VORAUSZAHLUNG/HK_VORAUSZAHLUNG separately), day-accurate partial months.
- `owner_expected_charges(owner_advance_lines, period) -> list[ExpectedCharge]` — monthly Hausgeld expected-amount items per owner.
- Both take **frozen inputs** (dataclasses) and return a deterministic expected-amount list; no DB. Owner installments are split in `owner_expected_charges` from annual `planned_amount` via `distribute_amount` (ADR-0005/0007); for the tenant expected amount, `base_rent+advance_payment` is already cent-exact, × a day-accurate partial month if applicable via `distribute_amount` (ADR-0005, if a partial month yields several partial expected amounts).

---

## 3. Actual (Ist) / assignment — assigning payments to expected-amount items

### 3.1 Balance & open items per person (pure arithmetic, Decimal)

`app/engine/mietkonto.py`:
```
account_statement(expected_charges, payments, as_of=None) -> MietkontoResult
```
- Groups the **expected amount** (from §2) and the **actual** (`booked`, non-reversed `payment`) per (period, type).
- Returns, per expected-amount period, the **open item** (expected − assigned actual) and the **running balance** over the period.
- **Pure Decimal arithmetic**, no float, deterministic — golden-tested (§7). Summation without rounding (all amounts already cent-exact).

The tenant statement `GET /api/payments/mietkonto/lease/{lease_agreement_id}` accepts
optional `as_of` (ISO date, default: today). Its `due_balance` and
`not_yet_due_balance` partition the existing signed open amounts; their sum is
`balance`. An item is due on and after its existing due date. Undated monthly
items retain the first-of-month fallback (including heating advances); annual
buckets use January 1, and bookings without a period are included in the due part.
Each tenant statement row includes `is_due`, computed by the same engine
classification used for the aggregate. Owner statements also expose the signed
balance split and per-row `is_due` for their cutoff (see §2.2). The separate
open-items endpoint retains its existing response. Credits and partial payments
retain their existing period and type allocation, except that a lease's surplus is
set off as §1.4 says. The engine computes the split with an explicit cutoff.

The cutoff never clips `period_end`: full-year `soll_total`, `ist_total` and `balance`
stay unchanged, including at a mid-month cutoff. So do the individual open amounts of an owner statement; on a
lease the cutoff is the reference date of the set-off (§1.4): a surplus settles only the positions of its year and
type that are due on or before it.
All currently booked payments assigned to the reporting period count, even when
their value/booking date is later than the cutoff. This is a due-date view of
the current statement, not a reconstruction of the historical ledger.

In **Mietkonto**, select the lease and reporting period, choose **“Fällig am”**
(today by default) and click **“Abrufen”**. “Saldo” remains the period balance and,
because it also holds what is not yet due, reads “Offen 1.900,00 €” when positive, never
“Rückstand”; “davon fällig” alone carries “Rückstand 100,00 €” when positive, and
“noch nicht fällig” shows the remaining part (plain when positive, its label names the
direction). Detail rows identify nonzero amounts as “fällig”
or “noch nicht fällig” and zero amounts as “ausgeglichen”, including on narrow
screens. A credit reads as the word and the unsigned amount (“Guthaben 50,00 €”), never
with a minus, in “Saldo”, both parts and the “Offen” column, and carries no arrears
label. For 2026 with 900 EUR
monthly rent, January–October paid except 100 EUR in April, the 01.11.2026 cutoff shows 1,900 EUR Saldo,
100 EUR due and 1,800 EUR not yet due. On 04.11.2026 November is due:
1,000 EUR due and 900 EUR not yet due, with the same 1,900 EUR Saldo.
See §2.2 for the owner statement, owner dunning and the deadline monitor.

### 3.2 Partial payment → open item

If the tenant pays less than the expected amount (e.g. expected 850.00 €, payment 600.00 €), an **open item** of 250.00 € remains (open > 0). Several partial payments add up (Σ actual). No automatic "offsetting order" across periods in the MVP — the assignment follows the **explicit** `period_year`/`period_month`/`lease_agreement_id` of the payment (assigned manually), not a guessed order of application. What a payment was paid beyond its month and type is a surplus and is set off against the oldest due open position of the same calendar year and type, see §1.4 and §3.3; there is no order of application across the year end or between types.

> **[§18/domain F6-6] Order of application / offsetting.** With several open periods and a payment without an exact month reference, the offsetting order (oldest debt first? § 366 BGB?) is a domain question. **Provisional assumption:** Payments carry their period reference **explicitly** (assigned manually when recorded); no automatic order of application in the MVP. Whether a § 366 BGB offsetting is needed requires domain sign-off.

### 3.3 Overpayment → credit balance

If the person pays more than the expected amount (e.g. expected 850.00 €, payment 1000.00 €), the open item is **negative** (−150.00 €) = **credit balance**. On a lease the surplus of rent or advance payments does not stay on its position while a due position of its calendar year and type is open: it settles the oldest due open positions of that year and type first (§1.4, #806), and only what no due position of that year and type can take stays a negative open item; the manager rebooks a payment that was meant for another year or type. A payment of another type (`NACHZAHLUNG`, `KAUTION`) has no Soll and takes no part. Owner accounts keep a credit on its position. The credit balance appears as a negative open item/balance; a **refund** to the person is its own `payment` row with `direction='OUT'` (no negative `amount`).

### 3.4 Security deposit / deposit account [§18/domain]

`bank_account.account_type='KAUTION'` exists. Security deposit payments (`payment_type='KAUTION'`) are **settlement-neutral** and stay outside the rent balance. **Phase 2, T25:** `lease.deposit` supplies the separate agreed expected amount; the pure `deposit_statement` sums booked active inflows and genuine outflows separately, holdings = inflow − repayment. Drafts, reversed originals and reversal rows do not count. `/kautionen` or `GET /api/payments/deposits` show the complete authorized lease view with labels, also before the first payment and for past leases; within an explicitly chosen MIET scope without year/account-type filter. Without a scope only the complete legacy context is permitted; missing permissions/sources, unclassified inputs or incoherent legacy deposits are rejected instead of yielding a partial/zero report. New/changed/to-be-booked deposits check the account's property, lease and tenant; the existing reversal path for legacy data is preserved. Example: expected amount 1,800, two IN installments of 900, genuine OUT repayment of 300 → paid 1,800, returned 300, holdings 1,500 EUR; base rent/operating cost tenant ledger unchanged. Recording/booking/repayment happen via the existing payment interface, READ_ONLY only reads. No new migration or change to finalized snapshots. Interest, form of investment and legal repayment conditions remain **[§18/domain]** — no automatic interest/repayment rule, no invented holdings cap; negative holdings with incomplete history remain transparent.

---

## 4. Segregation of funds — DB hardening (constraint) now [DECISION]

> **[DECISION E6-4]: DB constraint hardening of the segregation-of-funds coherence now (composite FK), NO second RLS axis.** *(Decided, confirmed 2026-12-09; full rationale + rejected options in ADR-0010.)*

M0 explicitly **deferred this decision to M6** (architecture.md A-4, ADR-0001 §Abgrenzung (delimitation): "DB hardening of the segregation of funds at the earliest with M6"). M6 decides it:

- **The risk is concrete and trust-relevant:** Money of WEG A must never end up on the account/in the sphere of WEG B — **even within the same organization**. RLS does **not** catch this (both WEGs are the same org). Pure app-layer discipline is too weak here (the same weakness that ADR-0001 explicitly did not accept for organization isolation).
- **Mechanism (strict, without a second RLS axis):** Every `payment` runs against exactly one `bank_account` (`bank_account_id NOT NULL`). Property/mandate of the payment **follow from the account** and are bound to the account by **composite FK** `payment(organization_id, bank_account_id, property_id) → bank_account(organization_id, id, property_id)`. "Payment on account X claims property Y although account X belongs to property Z" is thereby **impossible at DB level** — not merely a convention. Prerequisite: UNIQUE index `(organization_id, id, property_id)` on `bank_account` (§1.1, §8).
- **Why not the full second RLS axis (option C):** It would be the strongest isolation, but is overshooting for an MVP and would stand in the way of the **cross-mandate management views** (deadline monitor across all WEGs, total open items) that ADR-0001 names as an intended advantage of the shared DB. The composite-FK coherence secures the concretely endangered scenario (cross-posting of money) **strictly** and leaves the later upgrade to C open.
- **Account type ↔ payment type consistency (plausibility):** Security deposit to the deposit account, reserve share to the reserve account — in the MVP as a **warning/plausibility check**, not as a hard CHECK (real-world data is messy). **[F6-2, decided]**, confirmed with ADR-0010 on 2026-12-09. The property↔account coherence remains **strict**.

---

## 5. GoBD — payments immutable (reversal instead of edit) [DECISION]

> **[DECISION E6-2]: A booked payment is an immutable booking voucher; correction = reversal + rebooking.** *(Recommendation; full rationale in ADR-0009.)*

Payments are **booking vouchers** (GoBD, SDD §6.6/§17, 8-year retention). M6 applies the **existing ADR-0003 pattern** — **nothing is reinvented**:

- **`draft` → `booked` two-step** (analogous to `cost_entry.draft→confirmed`): In status `draft` the payment is freely editable/deletable (pure recording correction, not a GoBD event). With the deliberate **booking** (`booked`) it is frozen. **[DECISION E6-3]** whether the two-step is used (recommended) or a payment is `booked` immediately — recommendation: two-step, because it mirrors the established pattern and does not force typo corrections into reversals.
- **Status-aware `BEFORE UPDATE/DELETE` trigger** (freeze condition `status='booked'`, pattern `0011`/`trg_settlement_run_immutability`): Content-bearing columns (`amount`, `direction`, `value_date`, `bank_account_id`, `property_id`, `management_mandate_id`, `tenant_profile_id`, `owner_profile_id`, `unit_id` (migration `0226`), `payment_type`, `lease_agreement_id`, `period_year`, `period_month`, `settlement_run_id`, `status`) are locked after `booked` via `IS DISTINCT FROM`; the **only permitted** mutation of a `booked` row: setting `reversed_by_id` (reversal chain) + `updated_at`; `reversed_by_id` may change only from NULL to the id of a booked payment of the same organization whose `reverses_id` is the row's id (migration `0192`), so a set link is never re-pointed or cleared and a payment that does not reverse the row is refused. The same rule holds for every way a row becomes booked (migration `0207`, which also fires the trigger function on `INSERT`): a payment inserted as `booked`, a `draft` booked while it already carries the link and a `draft` booked by an UPDATE that sets the link are refused unless `reversed_by_id` is NULL or names the booked Storno of the same organization whose `reverses_id` is the row's id; a draft may carry any link its keys allow until it is booked. The application and the import insert the original without a link and set it afterwards, because a row cannot become booked with a link: its Storno would have to be booked first, and a booked Storno needs a booked original. A booked payment that names an original (`reverses_id`) is that original's Storno and must mirror it (migration `0208`): the original is another booked payment of the same organization, the Storno has the opposite `direction` and the same value in every column `reverse_payment` copies (`REVERSAL_COPIED_COLUMNS`; NULL equals NULL), and only the mandate may differ, by being set on the Storno when the original has none (the database derives it from the account's scope when a payment is inserted). The rule is checked on INSERT as `booked` and on the booking of a draft, refused with `GoBD: a booked Storno must mirror the payment it reverses`; a draft Storno is checked when it is booked. Only one booked payment may name an original: the unique index `uq_payment_booked_storno` on `(organization_id, reverses_id)` for booked rows refuses a second one with SQLSTATE `23505`, and a second reversal through the application answers **409** before it. The original must not be a Storno itself (migration `0209`): a booked payment whose original has `reverses_id` set is refused with the same message, so a Storno of a Storno cannot be booked, on INSERT as `booked` or on the booking of a draft, and `reverse_payment` answers **409** for a Storno before it. A `booked` payment keeps its `id` (migration `0210`): an UPDATE that changes it is refused with `GoBD: Cannot change id on booked payment` (SQLSTATE `P0001`), also for a payment that other rows reference and for a statement that moves the ids of several payments; a `draft`'s `id` is not checked. DELETE of a `booked` row → always an exception. `draft` rows are free (the trigger lets them through). Full CRUD grant + trigger as the sole status-dependent lock (E3-5 line like `cost_entry`/`settlement_*`, because an editable `draft` state exists).
- **Correction = reversal + rebooking:** Reversal = new `payment` row with opposite `direction`, `reverses_id` → original; the original is pointed to via `reversed_by_id` and stays unchanged (GoBD, SDD §14). The correct booking is another new row. In the service as a guided `reverse_payment(...)` operation (analogous to `create_correction_run`, settlement_service).
- **Interlocking with finalized settlements (the actual reason):** A finalized settlement freezes its `advance_payments_total`/actual as a **copy** in the snapshot (M3 §1.2, M4 §1.5). A later reversal does **not** change the **finalized** settlement (snapshot stays immutable); it only affects a new (reversal/correction) settlement. This keeps the chain consistent: immutable payment → immutable settlement snapshot → correction always as a new version.
- **Audit trail:** `payment.created`, `payment.booked`, `payment.reversed` via the existing `AuditRepository` (append-only `audit_event`, M0).
- **Retention/GDPR:** `payment.retention_until` is the retention anchor (8 years, architecture.md §3.3); a payment as a booking voucher falls under statutory retention — a GDPR erasure request leads (as with vouchers) to **blocking/restriction of processing**, not hard delete, as long as `retention_until` is running (M9 mechanics, only the anchor here).
- **Retention anchor of a reversal:** the reversal row is a new booking record, so its retention counts from its own booking, not from the older `value_date` it copies from the original for the accounting period. `reverse_payment` stores `retention_until` = 31 December of the year of `max(original.value_date, reversal booking date)` + 8 years (booking date = the day of `booked_at` in Europe/Berlin, #749); a future value date therefore keeps the reversal no earlier than its original. Example: a payment with value date 15.03.2016 reversed on 08.11.2026 gives the reversal `value_date` 2016-03-15 and `retention_until` 2034-12-31, while the original keeps its own stored 2024-12-31. A reversal booked on 01.01.2027 at 00:30 German time (2026-12-31 23:30 UTC) is retained from 2027, not from 2026; at 23:30 on 31.12.2026 German time it is retained from 2026. Both dates stay frozen by the `trg_payment_immutability` trigger. Reversals stored before this rule keep their stored date (booked rows are not rewritten); the same question for `book()` on a draft with an old value date is open in ADR-0012 §2.

---

## 6. Settlement integration (core) — which payment → which settlement quantity

This is the most correctness-critical place in M6 and the reason why it is designed as a correctness-critical design step. The bridge `advance_payments_source: MANUAL → DERIVED` is prepared in M3/M4; M6 defines **precisely** which payments flow into which settlement quantity — **without double counting, clearly delimited, manual as a fallback**.

### 6.1 Basic principle: a pure derivation function, no matching

```
derive_advance_total(payments, filter) -> Decimal
   = Σ contribution  over all payments with:
       status = 'booked'  AND  reversed_by_id IS NULL
       AND reverses_id IS NULL
       AND payment_type ∈ filter.types
       AND period_year  = filter.year
       AND (filter.lease_agreement_id IS NULL OR lease_agreement_id = filter.lease_agreement_id)
       AND (filter.owner_profile_id  IS NULL OR owner_profile_id  = filter.owner_profile_id)
```

The contribution is signed for tenant advances: incoming payments add their
amount and standalone refunds subtract it. Other payment types use their gross
amount here. The Hausgeld period derivation applies direction separately.

- **Pure function** (`app/engine/mietkonto.py`), `Decimal` in/out, no DB — testable, deterministic. The service loads the matching `payment` rows (repository query with exactly this filter) and passes them to the function; the function sums. **No bank matching, no parsing** (SDD §3).
- **No double counting — guaranteed by three properties:** (1) every payment has **exactly one** `payment_type` and **exactly one** period reference (`period_year`) and addressee; (2) **reversed** payments (`reversed_by_id IS NOT NULL`) and reversal rows are treated consistently (either both out, or both in — net zero; see §6.6); (3) the settlement filters are **disjoint** per quantity (operating cost advance payment ≠ Hausgeld advance ≠ base rent). A payment can thus flow into **at most one** settlement quantity.

### 6.2 Operating and heating statement advances

The existing payment types carry the booked amounts. A combined advance uses
`NK_VORAUSZAHLUNG`; a separate heating advance uses `HK_VORAUSZAHLUNG`.
Bank suggestions use the expected charges of the assigned period. Recording a
heating-only line against a wholly combined period is refused. “Warmmiete”
can cover rent and all advances in the bank assignment. SEPA collects their
sum in either mode.

The statement retains `advance_payments_total` / `advance_payments_source`
and adds `heating_advance_payments_total` / `heating_advance_payments_source`.
Each source is MANUAL or DERIVED independently. The existing derivation action
fills both from their matching active booked payment types. A 50-euro receipt
and a 70-euro standalone refund assigned to the same period give a derived
total of −20 euros for that component (#216). Year/month buckets, lease bounds,
reversals and frozen credits apply separately to each type. A later derivation
uses the signed difference for buckets with active standalone refunds or negative
frozen credits, and for buckets whose booked net fell below what finalized
statements credited for them because an advance was reversed afterwards (#966),
including when the booked net is zero: twelve 100-euro advances with July to
December finalized at 600 euros and July reversed afterwards credit 500 euros to
January to June, so the statements never credit more than was paid. Finalization records
zero refund credits so a later reversal can reconcile them. Previously omitted
buckets in known breakdowns count as zero when reconciling refunds and advances
booked afterwards (#995): a breakdown lists a month only when it held a booked
advance, so a statement that credited 0.00 for a month has no entry for it, and
that month counts as frozen with 0.00 for the days the statement covered. With
11 advances of 100 euros paid and the statement for February finalized at 0.00,
the February advance of 100 euros booked afterwards is credited by the statement
derived next: January credits 200 euros (its own month and the late one), the
finalized February statement still shows 0.00, and the statement derived after
January credits nothing of February again. A late payment that is reversed
afterwards nets to nothing; a month no finalized statement covered, a month
before the lease began or after it ended, and a statement of MANUAL advances
behave as before.
A finalized statement that froze no breakdown (a snapshot from before they were
recorded) cannot be reconciled this way. When a standalone refund or a reversed
advance (the payment and its Storno, in either direction; a corrected booking is
a new payment, so a chain of corrections is one bucket) falls in a month that
statement covered, derivation returns 409 `advance_credit_history_missing`, in
whichever Abrechnungskreis the statement was finalized. Its German message names
the earlier statement by its period („Die Abrechnung vom 01.07.2025 bis
31.12.2025 …“) and asks for a Korrekturabrechnung; a total cannot tell whether
the reversal came before or after the statement froze its month, so the refusal
holds when the month nets as before and when the statement froze 0.00. A
statement with a breakdown is reconciled and never refused for this. The
derivation does not see a payment reversed on the account of another
Abrechnungskreis (the outside-scope reader returns neither the reversed row nor
its Storno), so there only a statement with a breakdown reconciles it. Finalized
snapshots retain their amounts.
Both totals default to unknown; missing totals block computation, coverage and
finalization. Finalization freezes both totals and sources.
For a wholly combined period, entering the manual combined total supplies heating
zero when there is no existing separate heating total.
Manual heating totals use the same signed numeric carrier as operating totals;
monthly lease and rent-change rates remain non-negative. An older rent-change
request that omits heating preserves the effective heating rate.

**Precise assignment:**

| Settlement quantity | M3 field | payments fed (type + period + addressee) |
| --- | --- | --- |
| Heating advance payment total | `settlement_run.heating_advance_payments_total` (`source='DERIVED'`) | Active booked `HK_VORAUSZAHLUNG` payments of the same lease, assigned period and lease-covered months/days, independently of operating advances. |
| Operating or combined advance payment total | `settlement_run.advance_payments_total` (`source='DERIVED'`) | Active booked `NK_VORAUSZAHLUNG` payments of the same lease and assigned period. |

- **Advance attribution:** A booking assigned to a wholly combined rate at booking time credits the overall statement once. Separate operating and heating payments retain their component attribution. A dated change preserves the meaning of earlier bookings, even if their payment date differs from their assigned month. Base rent stays in the rent account. A bank transfer for rent and an advance becomes one row for rent and one row for each assigned advance.
- **Payments spanning both modes:** An NK booking assigned to a year or month with combined and non-combined rates contributes once to the overall balance under “Vorauszahlungen ohne Aufteilung”. The booking audit supplies the mode evidence. The statement snapshot records the signed amount within its existing period credit buckets so later periods reconcile the credit already given.
- **Addressee-exact:** On a mid-year tenant change, each tenant has their **own** `lease_agreement_id`; the DERIVED sum per run pulls only the payments of **this** lease (consistent with M3 §3.5: one `settlement_run` per lease).
- **Period-exact:** The recorded `period_year` and optional `period_month` assign an advance to the statement period; a cross-year statement can include both years. Lease-covered days determine partial-period credits. The bank `value_date` does not replace this assignment: a December advance paid in January still belongs to its recorded December period (M3 §3.4).

### 6.3 WEG settlement (M4): booked payments, account balance and payment amount

The resolution-relevant `abrechnungsspitze = owner_cost_total + plan_reserve_soll − plan_advance`
(ADR-0007 amendment #401) is independent of payments. A defaulting owner and a paying
owner have the same Spitze when their costs and plan shares match.

New WEG statements derive payments from booked, non-reversed receipts and refunds
for the same owner, property and settlement period. `H` is the signed net
`HAUSGELD_VORSCHUSS`, `R` the signed net `RUECKLAGENANTEIL`, and `Soll` the owner's
summed `OWNER_ADVANCE` amounts over all units in the linked plan. The paid total is:

`paid = H + min(max(R, 0), max(Soll − H, 0))`

The covered reserve `R_c = min(max(R, 0), max(Soll − H, 0))` uses one shared
formula with the draft reserve ledger (§6.4). Only the formula is shared: this
paid total retains assigned-period attribution; the ledger uses in-period cash
value dates.

An owner without a plan Soll receives no reserve credit, including when `H` is negative; the WEG annual
statement credits the reserve share in full to a payer who holds no unit in its period but owned one at another time
(m4 §2.4, #917), and the reserve ledger takes that credit out of the reserve.
Hausgeld overpayments keep their full credit; a negative reserve net adds nothing.
Assigned years/months use the existing calendar-month and boundary-day allocation;
yearless payments use their value date. OUT refunds reduce the corresponding net;
drafts, reversed originals and reversal rows do not count. Payment ownership is never
transferred at an ownership change. Manual coverage entries cannot replace bookings.

`account_balance = Soll − paid` and `payment_amount = abrechnungsspitze + account_balance`
are displayed separately from the resolution amount. A split payment of 4,200.00 Hausgeld
and 3,600.00 reserve covers a 7,800.00 Soll. With 7,800.00 Hausgeld plus 1,000.00 reserve,
paid remains 7,800.00 and the extra reserve creates no payment credit. Higher actual
costs still produce a Nachzahlung; excess reserve cannot offset them.

### 6.4 Reserve share ← `RUECKLAGENANTEIL`

The draft ledger retains the full signed reserve payment rows. Per owner and run
period, covered reserve `R_c` fills planned reserve first. Soll and planned reserve
come from the run's `economic_plan_id`, or, without it, the single current finalized
plan with exactly the same period. With an owner Soll in that plan and `R_c > 0`, it calculates
`correction = max(0, R_c + Σ share(H) − planned reserve)`. Only a positive
correction creates one negative `CONTRIBUTION` row, dated at period end with
owner and reason. `H` and `R` are signed net in-period cash by value date;
`Σ share(H)` sums the actual credited Hausgeld reserve rows, including manual
payment assignments. Soll sums the owner's `OWNER_ADVANCE` plan lines over all
units, and planned reserve sums the same canonical `PLANNED` rows used by the
settlement. The original payment rows remain traceable.
With Soll 7,800.00 and planned reserve 3,600.00, H 4,200.00 + R 3,600.00 gives
3,600.00 reserve; H 7,800.00 + R 1,000.00 gives 4,600.00; R 3,600.00 alone gives
3,600.00; H 4,200.00 + R 1,000.00 gives 2,938.46; R 6,000.00 alone gives
3,600.00 because its covered part is capped at planned reserve. Excess means
`R − R_c` and stays in full. No such plan, missing owner Soll or `R_c = 0` means
no correction. An asset report also measures the reserve payments against whole plan
years where its history is plain ([M4 §2.4](m4-weg-abrechnung.md#24-origin-of-expected-advances-booked-hausgeld-and-the-payment-amount), #466). Cash uses value dates, while §6.3 uses assigned periods: arrears
assigned to an earlier year but paid in this period count as current Hausgeld cash.
Frozen ledgers keep their stored amounts, including historical overcounts.
For late cash against a frozen period with a plan, book
`stored correction − correction(N)` as a separate `LATE_CASH` contribution at that
period's end. The stored correction is the negative sum of that period's correction
rows, including earlier late correction rows in later snapshots; only the first
history snapshot per distinct run period counts. `N` combines frozen payment rows
with current late cash and its actual credited Hausgeld share, using the frozen
period's plan Soll and planned reserve. Late cash thus corrects legacy totals that
lack a correction row; issued snapshots remain unchanged.
Reserve cash is asset formation, not consumed cost, and never changes the Spitze.
The planned reserve Soll comes from the linked plan's canonical reserve plan cells
(M4 §2.2/§2.4), independently of actual payments. Rental/BK derivations and other
Hausgeld derivations retain their existing payment-type selection.

### 6.5 Asset report (M4, §28 IV) ← optionally DERIVED account balance

M4 currently uses manually recorded reference-date balances (ADR-0008). From M6 on, the asset report **can** derive the account balance per `bank_account` **from `payment`** (`Σ IN − Σ OUT` up to the reference date, + optionally `opening_balance`, §1.1) instead of manually. **[DECISION E6-7]** whether M6 offers the DERIVED account balance for the asset report (recommended: yes, as an option alongside the manual reference-date balance) or leaves M4's manual path unchanged. Recommendation: **offer** DERIVED, MANUAL as a fallback — exactly the `source` pattern. Receivables/liabilities (M4 §6.4) remain manual (M6 models no vendor payment statuses beyond what is necessary).

### 6.6 Reversal handling in the derivation (no double/zero counting)

The DERIVED sum must be correct **net** when reversals exist:
- **Variant A (recommended):** The derivation counts only payments with `reversed_by_id IS NULL` (non-reversed originals) **and** excludes reversal rows (`reverses_id IS NOT NULL`). A reversed payment + its reversal thus both drop out → net zero. Clear and simple.
- **Variant B:** count all `booked`, reversals with the opposite sign — also net zero, but more error-prone (sign logic). **Recommendation: variant A.** Golden-tested (§7): "reversed payment does not flow into the DERIVED sum".

### 6.7 Manual remains as a fallback (the `source` discriminator pattern)

- `advance_payments_source='MANUAL'` (M3/M4 default) remains fully functional: the case handler sets the advance payment total by hand (e.g. when payments are not recorded in the system). **M6 does not enforce DERIVED.**
- `advance_payments_source='DERIVED'` is chosen **optionally** when creating/computing a run: the service then pulls the sum via the §6.1 function and sets `advance_payments_total` from the payments. On **finalizing**, the value determined this way (like every value) is frozen as a **copy** in the snapshot — from then on it is immutable, even if payments are reversed later (§5, ADR-0009 #3).
- **Transition without schema break:** The columns already exist and are listed in the immutability trigger (`0011`). M6 changes **no** settlement schema; it only fills the `DERIVED` path in the service.

> **[DECISION E6-8] Time of derivation.** Pull the DERIVED value freshly **on every `compute`** (always current, until `finalize` freezes it) — recommended — vs. fixing it once on creation. Recommendation: fresh on every `compute` (the `draft` mirrors the current payment status); `finalize` freezes the then-current value. Please confirm.

---

### 6.8 Bank transactions and file import (Phase 2, T15–T19)

Imported `bank_transaction` rows are initially **NEU** (new), not booked
`payment` rows, and therefore not yet actual (Ist) in the tenant or owner account. They carry
signed EUR decimal amounts; RLS and composite FKs secure organization and account.
A later payment link must belong to the same account and is immutable
once booked. Existing payments and finalized settlements are not changed
by the import.

`POST /api/bank-accounts/{id}/imports` accepts a file (`file`, CSV/XML/ZIP).
`dry_run=true` is the safe default: count, total sum, new sum,
booking period, duplicates and at most 100 preview rows, **no persistence**.
With `dry_run=false` the takeover happens atomically under an account lock and additional
unique-conflict protection; the same statement again produces zero rows, even with
concurrent imports. Foreign accounts return 404; READ_ONLY may not import.
Known source IBANs must match a stored target IBAN.
Parser/format errors return 422, oversized uploads 413, in each case without partial takeover.
Formats, limits and boundaries for missing bank-side transaction IDs: README.
The UI `/bankkonten/{id}/umsaetze` offers status filter, pagination and,
for write roles, file → preview → apply. Changing the file discards the
old release; feedback also reports zero new transactions. The real local
T19 browser run checks CSV, reload, repeated import and the same bookings
as CAMT XML/ZIP without duplicates. Account-related list via
`GET /api/bank-accounts/{id}/transactions`, paginated (50, at most 100 rows).
The import itself does not book; the separate API assignment is described in §6.10,
its user interface follows in T22.

### 6.9 Assignment suggestions (Phase 2, T20)

`suggest_matches` works purely on one bank transaction and already aggregated
`OpenItem` values from `account_statement` (expected amount from lease/economic plan,
minus booked actual). It loads no data and writes no payments.
The assignment service restricts the targets to organization, account and property.
A known deviating IBAN prevents a match; names are compared only on the basis of
normalized whole words, not as a fuzzy substring.
An explicit month in the payment reference is authoritative. The value date month is only a
fallback requiring review; several contradictory months are not guessed.

A gross rent (Warmmiete) of 850 EUR is split exactly with 700 EUR open base rent and 150 EUR open
operating costs. Components already paid are not suggested again.
Hausgeld uses the existing owner expected amount. A partial payment on a single unambiguous
component is cent-exact; with an unclear gross rent split, the split amounts remain
`None`, `unallocated_amount` contains the full receipt and `requires_review` is
true. **No invented order of application and no automatically bookable
split** for this case. Several matching targets, a deviating name or
an unknown month lower the confidence or require review. Security deposit, reversal,
chargeback, mixed rent/Hausgeld reference, unknown identity and overpayment
are not reinterpreted as a safe regular expected-amount assignment; they remain
manually editable. The API validates again (§6.10); the user interface follows in T22.

### 6.10 Atomic transaction assignment (Phase 2, T21)

`GET /api/bank-transactions` returns paginated transactions with real suggestions
(default status `NEU`, explicitly `ALL` for all states, account filter,
limit 50/maximum 100). Even without suggestions,
the account RLS and current scope grants remain authoritative. Within one page
request, receipts for the same account and month reuse the authorized matching
targets. The leases of the property are read once per scope and year, and the statement of a
lease, which covers the whole calendar year, once for all months of that year, in the scope the
account admitted, and only for a lease whose tenant meets the IBAN or the name of a receipt
of the page (the same decision the matching starts with, `identities_meet`): the number of
statement reads is bounded by the page, not by the number of leases. The lease list of the
property is still read in full and filtered for each month. A Hausgeld target reads the unit
accounts of the plan's units once per plan and year of the page, in one batch
(`PaymentService.unit_accounts`, the same accounts `unit_account` gives each unit alone): the plan, the
accounting scope, the frozen lines with the ownership history, the credits of the property's
booked payments and the readability of the owners are read once, and only the pure account of
each unit is computed per unit. The number of statements of those reads does not grow with the
units of the plan or the months of the page. A Hausgeld target is built only for an owner whose
IBAN or name meets a receipt of the month (`identities_meet`), as a lease target is. Each receipt is evaluated
against those targets with its own amount and purpose. Before returning the page, the service rechecks live account, scope
and source access for every account used in matching. Hausgeld uses the matching
finalized, non-superseded plan. The owner actual filter additionally restricts to
the bank property, even if the person owns several properties.

`POST /{id}/assign` validates all rows before the first payment. Positive,
cent-exact decimal amounts must together cover `abs(bank_transaction.amount)`;
target, payment type and period are checked. Account, property, direction and
value date cannot be set by the client. The existing payment service creates
drafts with the bank link **before** booking and sets audit/retention data.
The bank transaction stays locked until the end of the transaction. Only after all
bookings does it become `ZUGEORDNET`; any error rolls back payments, audit and status
completely. `POST /{id}/ignore` sets `IGNORIERT` without a payment.
Only `NEU` is editable; concurrent or repeated processing returns 409.
Foreign/invisible IDs return 404, READ_ONLY 403, missing login 401,
invalid content 422. With account scope, the existing `prepare` and
`confirm` permissions apply, not the economic plan `approve` permission. No change
to booked histories, finalized plans or existing scope rules.

### 6.11 Transaction assignment in the user interface (Phase 2, T22)

Write roles can explicitly accept complete unambiguous suggestions,
split manually in the dialog by lease/owner, payment type and month,
or ignore a receipt without a payment. Suggestions requiring review or incomplete
suggestions are not booked automatically. The positive split amounts must
cover the absolute bank amount cent-exactly. A split amount accepts German grouping
with a decimal comma, such as `2.250,00`, and is validated without floating-point
arithmetic. An invalid amount identifies the affected split row without booking it.
The dialog scrolls the validation message into view on submission.
Errors keep the inputs, 409 becomes visible, reload
follows only on success. READ_ONLY gets no mutation actions. "Alle" ("All") also keeps
processed rows; account filter and pagination remain server-side.
The split dialog aligns labels above fields in a responsive form grid. Lease/owner
targets and notes use the full row width; long lease labels cannot widen the dialog.
The explanation stays readable, and booking/cancellation share the bottom action row,
reachable by scrolling on a narrow screen. The Sparkasse journey checks this with
synthetic transactions at 1280, 800 and 360 px.
The browser scenarios in `features/bank_assignment.feature` set up master data and
import receipts through the API, then accept suggestions, split and ignore receipts
through the UI. They assert January's 850=700+150 is fully paid and its receipt appears
under "Zugeordnet"; February's 600=500+100 leaves 250 EUR open. After processing all
receipts, the reloaded filters separate assigned and ignored receipts, retain all
three under "Alle", and show none under "Neu"; ignoring the 25 EUR receipt creates
no rent payment.

### 6.12 Property annual overview (Phase 2, T38)

`GET /api/reports/property-year` sums active booked payments by `value_date` and type
(`IN` positive, `OUT` negative); reversed originals, reversal rows, cancelled drafts
and raw bank transactions remain excluded. Confirmed, non-superseded costs count with
their gross amount by `invoice_date`, grouped by category and the unchanged
allocability flag. Allocability that is partly still to be reviewed is not
automatically treated as fully allocable. Balance = income total − cost total; all
amounts remain Decimal-exact, even with large sums and a low outer precision context.

The date basis used deliberately differs from the expected-amount period/service
period. Security deposits and reserve payouts (`RUECKLAGENENTNAHME`) remain separately
visible as pass-through funds and do not affect income or balance. A reserve payout
finances a cost that is an expense by its invoice date, possibly in another year;
counting its negative amount as income would deduct the cost twice. Its overview CSV
section is `Durchlaufend`; Anlage V keeps it under `Nicht zugeordnet` but excludes it
from reconciliation totals. Tenant backpayments (`NACHZAHLUNG`) count as income and
map to Umlagen. `HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL` and `SONDERZAHLUNG` count as
income only for WEG properties, not MIET, SEV or MISCH. These rules live in the
existing Anlage V category mapping and are shared by year totals and reconciliation.
The existing SEV report admission restriction remains in force. The overview does not replace a complete Anlage V (rental income tax form)
or EÜR (cash-basis profit statement). Complete source read permissions and, where
applicable, an explicit whole-property/whole-year scope are required; partial access
or unresolved classification does not yield seemingly complete totals. Existing
bookings and snapshots remain unchanged.

The `/berichte` interface (T39) queries property/year/scope explicitly; changing the
selection removes old results. On narrow screens, scroll the annual expense
table sideways to see the category, code, allocability and amount. The report
controls and totals stay within the page width.
The CSV download at `/api/reports/property-year.csv`
computes the same basis afresh and additionally requires scope/source export
permissions, checked again before output. UTF-8 BOM, semicolon, CRLF and decimal comma
are fixed for spreadsheet programs. Texts prone to formula injection receive an
apostrophe prefix, genuine negative amounts remain unchanged numerically. CSV and
display do not change bookings, costs or histories; they do not replace a tax review.

#### Anlage V mapping aid (#34)

`GET /api/reports/property-year/anlage-v` applies the immutable default table in
`engine/anlage_v.py` to that same authorized report. Its query is `property_id`,
`year`, and the existing optional `accounting_scope_id`; it reuses the report
dependency, complete-source checks, date basis and scope limitations. The response
contains property/year/scope context, `lines` (key, German label, section, amount,
judgement note), `unmapped` (source code, German label, section, amount, note),
and `reconciliation` for income and expenses (mapped, unassigned, original total,
difference). Money is always a decimal string with two places. The `/berichte`
panel shows the server amounts as `1.234,56 €`, including zero lines, exclusions
and unknown categories. An unassigned payment type carries its German name (`INCOME_LABELS`, the words of the overview's own income table:
„Kaution (durchlaufend)“), an unassigned cost the name of its category; the code stays in `code` and in the CSV behind the name. The notes
are plain German text without a review marker. A changed selection removes the old panel and download;
loading, retry and export failures are shown inline without discarding the overview.

Anlage V is the tax form of an owner who lets a unit, not of the community (owner
decision on #472, implemented in #579): `offers_anlage_v` in `engine/anlage_v.py` is the
one place that says which management types get it, every type but WEG. Both endpoints
(`/property-year/anlage-v` and `.csv`) depend on the year report and then refuse a WEG
property with 422 and the German reason „Die Anlage V ist das Steuerformular eines
Eigentümers, der seine Einheit vermietet, nicht der Gemeinschaft. Für ein WEG-Objekt wird
sie nicht angeboten.“; unknown or foreign properties, scopes and missing rights answer as
before (the refusal comes last). `/berichte` shows no panel for a WEG property and does
not request the summary; the year overview, its tables and its CSV are unchanged. An
Anlage V per owner share is deferred to the owner portal.

The separate `GET /api/reports/property-year/anlage-v.csv` keeps the existing year
CSV contract unchanged. It requires the same additional scope and source export
permissions, rechecked after rendering. Its seven German columns are `Objekt`,
`Jahr`, `Bereich`, `Zuordnung`, `Bezeichnung`, `Hinweis`, `Betrag (EUR)`. It includes
mapped and unassigned rows, four reconciliation rows per section and the caveat.
It uses the existing UTF-8 BOM, semicolon, CRLF, decimal comma and spreadsheet
formula protection. Neither endpoint writes financial data.

This is a **mapping aid, not tax advice**: the software says
"Zuordnungshilfe, keine Steuerberatung" and "Zeilennummern je Formularjahr prüfen".
The [official ELSTER 2025 instructions](https://www.elster.de/eportal/helpGlobal?themaGlobal=help_est_ufa_10_2025)
group operating expenses under "Umgelegte Kosten" and "Nicht umgelegte Kosten",
with a separate "Sonstige Kosten" group. The detailed water, lighting, caretaker,
administration and similar rows below are mapping-aid detail labels, **not separate
official numbered fields**. In particular, administration and bank fees must be
reviewed within the official non-recovered operating-cost group rather than
automatically copied into "Sonstige Kosten". The source allocability flag is not
evidence of what was actually recovered from tenants. No automatic split between
those official groups is made; no form-year line numbers are asserted.

Rent is provisionally placed under residential rent; the report does not distinguish
commercial/garage use, relatives, earlier-year receipts or advance rent. Those
require review of the underlying records. Operating-cost advances remain income;
recoverable expenses remain gross expenses. They are not netted or treated as
non-taxable pass-through amounts. VAT is not extracted from gross costs or rent.
AfA, interest, financing costs, separate VAT, other rental uses and earlier-year
rent have no unambiguous source in this report: their zero rows mean **no mapped
report amount**, not evidence of zero tax amounts. Invoice-date expenses do not
establish tax-year cash outflow; maintenance may require capitalization or spreading.
An aggregate WEG property overview is not an individual owner's return: ownership
shares, private use and deductibility are not inferred. Existing SEV/scope guards
remain in force; management types do not change.

Booked deposits, Hausgeld advances, reserve receipts, owner special payments,
reserve contributions recorded as costs and special levies are never assigned as
rent or deductible expenses merely because they appear in the overview. They stay
visible under "Nicht zugeordnet" with an exclusion/review note. Metering services,
legal advice and unknown/historical payment types also stay unassigned when their
category does not establish a sensible line. A later deposit appropriation or
actual spending from reserves requires separate evidence, not reinterpretation of
the deposit/contribution itself.

The overview's existing exclusions remain unchanged: unbooked/draft payments,
reversed originals and reversal rows, cancelled payments, raw bank transactions,
unconfirmed and superseded costs, and records outside the selected property,
calendar year and complete authorized scope do not enter the mapping. Every amount
eligible for the section total is counted once: **mapped + unassigned = report total**.
The visible unassigned list also retains deposits and non-WEG owner receipts with
their original amounts; those non-income rows are excluded from the income
reconciliation's unassigned total. WEG owner receipts count as income of the year
overview only; no Anlage V is offered for a WEG property. Excluded expense categories
still count in expense reconciliation. Refunds/credits keep
their signs. No redistribution or sub-cent rounding is needed; the source is already
cent-exact. An inconsistent input total is refused. Tables are validated at import
(duplicate categories cannot silently overwrite each other); organization-specific
overrides and ELSTER submission remain follow-ups, with no migration in this change.

##### Anlage V line catalog

<!-- anlage-v-lines:start -->
| Key | German detail label | Section |
| --- | --- | --- |
| `rent` | Mieteinnahmen für Wohnungen (ohne Umlagen) | Einnahmen |
| `levies` | Einnahmen aus umgelegten Neben-/Betriebskosten (Umlagen) | Einnahmen |
| `other_rent` | Einnahmen aus Vermietung von Garagen, Werbeflächen und anderen Räumen | Einnahmen |
| `prior_rent` | Vereinnahmte Mieten für frühere Jahre / Vorauszahlungen | Einnahmen |
| `vat` | Vereinnahmte Umsatzsteuer | Einnahmen |
| `depreciation` | Absetzung für Abnutzung (AfA) | Werbungskosten |
| `interest` | Schuldzinsen | Werbungskosten |
| `financing` | Geldbeschaffungskosten | Werbungskosten |
| `maintenance` | Erhaltungsaufwendungen | Werbungskosten |
| `property_tax` | Grundsteuer | Werbungskosten |
| `waste` | Straßenreinigung / Müllabfuhr | Werbungskosten |
| `water` | Wasserversorgung / Entwässerung | Werbungskosten |
| `lighting` | Hausbeleuchtung | Werbungskosten |
| `heating` | Heizung / Warmwasser | Werbungskosten |
| `chimney` | Schornsteinreinigung | Werbungskosten |
| `insurance` | Hausversicherungen | Werbungskosten |
| `caretaker` | Hauswart | Werbungskosten |
| `cleaning` | Treppenreinigung | Werbungskosten |
| `lift` | Fahrstuhl | Werbungskosten |
| `administration` | Verwaltungskosten | Werbungskosten |
| `other` | Sonstige Kosten | Werbungskosten |
<!-- anlage-v-lines:end -->

Both operating-cost and heating advances map to the Umlagen income line in the Anlage V aid.

##### Default Anlage V category mapping

`NACHZAHLUNG` uses the existing unassigned fallback rather than an entry in the
default code table:

| Income code | German detail label | Reason for review |
| --- | --- | --- |
| `NACHZAHLUNG` | Nicht zugeordnet | A Nachzahlung can come from a tenant or an owner; review its origin and supporting voucher separately. |

The judgement notes in the default table below quote the German software text.
A test renders the line catalog and default table from the code constants and
compares this documentation exactly.

<!-- anlage-v-mapping:start -->
| Category / income code | German detail label | Judgement note |
| --- | --- | --- |
| `KALTMIETE` | Mieteinnahmen für Wohnungen (ohne Umlagen) | Wohnraummiete als Vorschlag; andere Nutzungen, Angehörige und Vorjahresmieten gesondert prüfen. |
| `NK_VORAUSZAHLUNG` | Einnahmen aus umgelegten Neben-/Betriebskosten (Umlagen) | Laufende Umlagen; Abrechnungserstattungen und Nachzahlungen gesondert prüfen. |
| `HK_VORAUSZAHLUNG` | Einnahmen aus umgelegten Neben-/Betriebskosten (Umlagen) | Laufende Umlagen; Abrechnungserstattungen und Nachzahlungen gesondert prüfen. |
| `NACHZAHLUNG` | Einnahmen aus umgelegten Neben-/Betriebskosten (Umlagen) | Nachzahlung des Mieters aus der Betriebskostenabrechnung als Umlage; Zufluss prüfen. |
| `KAUTION` | Nicht zugeordnet | Durchlaufend: verwahrte Kaution, keine Einnahme; im Abgleich nicht mitgezählt. Eine spätere Verrechnung ist gesondert zu prüfen. |
| `RUECKLAGENENTNAHME` | Nicht zugeordnet | Durchlaufend: Finanzierung aus der Rücklage, keine Einnahme; der Aufwand steht bereits in den Kosten. |
| `HAUSGELD_VORSCHUSS` | Nicht zugeordnet | Einnahme nur bei WEG-Verwaltung; kein Vermietungsertrag. Sonst im Abgleich nicht mitgezählt. |
| `RUECKLAGENANTEIL` | Nicht zugeordnet | Einnahme nur bei WEG-Verwaltung; Rücklagenzuführung ist kein Vermietungsertrag. Sonst im Abgleich nicht mitgezählt. |
| `SONDERZAHLUNG` | Nicht zugeordnet | Einnahme nur bei WEG-Verwaltung; Eigentümer-Sonderzahlung, keine Miete. Sonst im Abgleich nicht mitgezählt. |
| `GRUNDSTEUER` | Grundsteuer | Nur vermietungsbezogene Grundsteuer; andere öffentliche Lasten prüfen. |
| `KALTWASSER` | Wasserversorgung / Entwässerung | Vermietungsbezogene Wasserkosten; Abfluss und Umlage prüfen. |
| `ENTWAESSERUNG` | Wasserversorgung / Entwässerung | Vermietungsbezogene Abwasserkosten; Abfluss und Umlage prüfen. |
| `HEIZUNG_ZENTRAL` | Heizung / Warmwasser | Laufender Heizungsbetrieb; Investitionen und doppelte Erfassung ausschließen. |
| `WARMWASSER_ZENTRAL` | Heizung / Warmwasser | Laufende Warmwasserkosten; doppelte Erfassung mit Heizung ausschließen. |
| `MUELLBESEITIGUNG` | Straßenreinigung / Müllabfuhr | Laufende Müllabfuhr; Abfluss und Umlage prüfen. |
| `STRASSENREINIGUNG` | Straßenreinigung / Müllabfuhr | Laufende Straßenreinigung; Abfluss und Umlage prüfen. |
| `WINTERDIENST` | Straßenreinigung / Müllabfuhr | Winterdienst der Straßenreinigung zugeordnet; Leistungsumfang prüfen. |
| `GEBAEUDEREINIGUNG` | Treppenreinigung | Treppenreinigung als Vorschlag; sonstige Gebäudereinigung gesondert prüfen. |
| `GARTENPFLEGE` | Sonstige Kosten | Laufende Gartenpflege als sonstige Kosten; Neuanlage nicht automatisch abziehbar. |
| `ALLGEMEINSTROM` | Hausbeleuchtung | Hausbeleuchtung als Vorschlag; andere Stromnutzung gesondert prüfen. |
| `SCHORNSTEINREINIGUNG` | Schornsteinreinigung | Laufende Schornsteinreinigung; Abfluss und Umlage prüfen. |
| `GEBAEUDEVERSICHERUNG` | Hausversicherungen | Gebäudeversicherung mit Vermietungsbezug; private Anteile prüfen. |
| `HAFTPFLICHTVERSICHERUNG` | Hausversicherungen | Nur Haus- und Grundbesitzerhaftpflicht mit Vermietungsbezug. |
| `AUFZUG` | Fahrstuhl | Betrieb und Wartung des Fahrstuhls; Ersatzinvestitionen gesondert prüfen. |
| `WASCHRAUM` | Sonstige Kosten | Laufender Betrieb als sonstige Kosten; Anschaffungen gesondert prüfen. |
| `HAUSMEISTER` | Hauswart | Hauswart als Vorschlag; Verwaltungs- und Reparaturanteile gesondert prüfen. |
| `SONSTIGE_BK` | Sonstige Kosten | Sonstige laufende Kosten; Beleg, Vermietungsbezug und Umlage prüfen. |
| `KABEL_BREITBAND` | Sonstige Kosten | Vermietungsbezogene Kosten; Vertragsgrundlage und Umlage gesondert prüfen. |
| `MESSDIENST` | Nicht zugeordnet | Keine eindeutige Zuordnung: Wasser, Heizung oder Abrechnung; Doppelansatz vermeiden. |
| `CO2_KOSTEN` | Heizung / Warmwasser | Heizungsbezogene CO₂-Kosten; Aufteilung und Doppelansatz mit Brennstoffkosten prüfen. |
| `WEG_VERWALTERKOSTEN` | Verwaltungskosten | Verwaltung statt sonstige Kosten als Detailvorschlag; nur vermietungsbezogener Eigentümeranteil. |
| `BUCHHALTUNG` | Verwaltungskosten | Vermietungsbezogene Buchhaltung als Verwaltung; private Steuerberatung nicht eingeschlossen. |
| `EIGENTUEMERVERSAMMLUNG` | Verwaltungskosten | Verwaltungsbezug als Vorschlag; Vermietungsbezug und Eigentümeranteil prüfen. |
| `BANKGEBUEHREN` | Verwaltungskosten | Laufende Kontoführung als Verwaltung; keine Geldbeschaffungskosten ohne Finanzierungsnachweis. |
| `RECHTSBERATUNG` | Nicht zugeordnet | Keine eindeutige Zuordnung: Mietstreit, Erwerb oder privater Anlass; Beleg prüfen. |
| `INSTANDHALTUNG` | Erhaltungsaufwendungen | Erhaltungsaufwand als Vorschlag; Herstellungskosten, 15-%-Grenze und Verteilung prüfen. |
| `INSTANDSETZUNG` | Erhaltungsaufwendungen | Reparatur als Vorschlag; Herstellungskosten, 15-%-Grenze und Verteilung prüfen. |
| `ERHALTUNGSRUECKLAGE` | Nicht zugeordnet | Ausgeschlossen: Rücklagenzuführung ist kein abziehbarer Erhaltungsaufwand; tatsächliche Verwendung zählt. |
| `SONDERUMLAGE` | Nicht zugeordnet | Keine eindeutige Zuordnung: Mittelzuführung ohne Nachweis der tatsächlichen Verwendung. |
<!-- anlage-v-mapping:end -->

### 6.13 List export (Phase 2, T40)

The payment and cost lists export their complete filtered READ row set via
`/api/payments/export.csv` and `/api/cost-entries/export.csv` respectively. All seven
payment filters apply unchanged; status and property of the cost list are combined.
Each selected record additionally needs its source and scope export permissions.
Before the fully buffered output, a renewed check is made; a binding that has
meanwhile expired and become invisible is not a legacy fallback.

The CSV contains IDs, statuses and original codes, UTF-8 BOM, semicolon, CRLF and
exact decimal-comma values with text formula protection. The separate balance amount
is positive for IN, negative for OUT. List balance and cost gross total cover exactly
the statuses shown, including drafts or reversal/correction rows per filter; they are
neither an automatic actual (Ist) nor an account balance. Selecting an identical
filter is a no-op; load/error/context changes block stale downloads. The export
changes no financial, voucher, audit or history data.

### 6.14 DATEV current-state output (Phase 3, T49)

`GET /api/reports/datev/sources`, `POST /preview` under the same DATEV prefix and
`POST /api/reports/datev.csv` use complete property/financial-scope and source export
permissions, including contacts. The financial lock and live check remain effective
until the final export check. Time basis: value date of active booked payments and
invoice date of current confirmed costs. No additional raw bank transactions, reversal
pairs, superseded revisions or zero postings.

SKR03/SKR04 and all real accounts are configured explicitly per file; no default
accounts or global change to the category plan. Account/debit for bank IN,
account/credit for bank OUT; costs positive in debit, credit notes in credit. Bank
offset accounts must be set explicitly per payment type, cost accounts and clearing
accounts per category. Security deposit/reserve are not reinterpreted as revenue; an
invoice payment and the cost source must not appear twice as expense through wrong
account assignment. Deliberately reviewed gross accounts **without automatic tax
handling** are supported, no VAT split or BU keys (DATEV posting keys).

Primary format:
[DATEV format](https://developer.datev.de/de/file-format/details/datev-format/getting-started),
the publicly provided official format description, with header 700, posting batch
(Buchungsstapel) 13, 125 fields, DDMM, positive turnover with debit/credit indicator
and UTF-8 BOM. The preview binds source rows and configuration by fingerprint; a
deviation before download leads to 409. No sending to DATEV and no proven import. **No
delta/journal history:** The output is a complete current state; reconcile
repetition/overlap and later corrections in the target system, do not import multiple
times. Existing bookings/snapshots remain unchanged.

### 6.15 SEPA CORE monthly file (Phase 3, T50)

An explicit creditor/bank agreement and an externally signed tenant mandate are
prerequisites, not a consent derived from a contact IBAN. Persistent reference,
signature, FRST/RCUR, the last actual bank submission and the original reference are
recorded manually; references are unique per creditor. Name/IBAN changes, revocation,
a data-protection block or outdated consent each block the collection. The
conservative 36-month check counts from the last submission, for unused mandates from
the signature; when in doubt, obtain new consent. Rejected, returned and refunded
submissions must likewise be counted as actual use.

Monthly amount = the existing `tenant_expected_charges` over all overlapping leases:
base rent plus operating costs, rent history and separate cent rounding per
partial-month component; several leases of one tenant are combined. No deduction of
payments already booked and no automatic collection of arrears. Complete
property/financial-scope/contact export permissions and financial locks also apply to
read-only exports. A missing mandate is an error, not a filtered subset. The preview
and the digest-bound download book nothing and change no history.

Profile: CORE, EUR, pain.008.001.08, FRST/RCUR, SLEV; original EPC XSD in the runtime
package, additional independent ISO XSD validation in tests and browser download. Bank
acceptance, the mandate original and the actual pre-notification (14 days, unless a
shorter period is agreed) remain to be checked externally. No transmission, no
OOFF/FNAL automation, no mandate amendment message or bank/clearing-calendar
commitment. Do not submit the same file to the bank several times without checking; a
preview is not an execution receipt.

Primary sources:
[EPC CORE C2PSP Guidelines](https://www.europeanpaymentscouncil.eu/document-library/implementation-guidelines/sepa-direct-debit-core-customer-psp-implementation-1),
[EPC CORE Rulebook 2025 v1.2](https://www.europeanpaymentscouncil.eu/document-library/rulebooks/2025-sepa-direct-debit-core-rulebook-version-1-2),
[Bundesbank creditor ID](https://www.bundesbank.de/de/aufgaben/unbarer-zahlungsverkehr/serviceangebot/sepa/glaeubiger-identifikationsnummer).
The EPC notice of September 30, 2026 postpones the previously announced fixed
unstructured-address shutdown to a date not yet determined; do not treat the old
November deadline as a continuing assurance. Allocation of a creditor ID alone does
not confer a collection authorization. Confirm the bank profile explicitly.

## 7. Synthetic golden tests (objective M6 yardstick)

There are **no** real sample data. Test cases are **synthetic** from the rules + **hand-calculated** expected/actual/balance values (every cent), exactly like M3/M4 §9. Both kinds of tests are binding for M6 acceptance; they run against the **pure engine** (highest test density) and against service/DB.

### 7.1 Golden tests (hand-calculated)

1. **Expected/actual per lease, fully paid:** Lease, base rent 700.00 € + operating cost advance payment 150.00 € = 850.00 €/month, 12 months, 12 payments of 850.00 € each. Expected result: annual expected amount 10,200.00 €, actual 10,200.00 €, **balance 0**; open items empty. Tests expected-amount generation (§2) + separate components.
2. **Partial payment → open item:** one month with expected amount 850.00 €, payment 600.00 €. Expected result: open item 250.00 € (open > 0). Tests §3.2.
3. **Overpayment → credit balance:** one month with expected amount 850.00 €, payment 1000.00 €. Expected result: open item −150.00 € (credit balance). Tests §3.3.
4. **Mid-year lease start (day-accurate partial month):** Lease from March 15, operating cost advance payment 150.00 €/month; March pro rata (17/31 days). Expected result: March operating cost expected amount = `distribute`-exact share; full months from April in full. Tests §2.1 + read boundary (ADR-0006).
5. **DERIVED operating cost advance payment in an operating cost statement == MANUAL (exit core):** Tenant pays monthly 700.00 € `KALTMIETE` + 150.00 € `NK_VORAUSZAHLUNG` (12×), `period_year=2025`, one lease. (a) Operating cost statement with `advance_payments_source='MANUAL'`, `advance_payments_total=1800,00` (12×150). (b) Operating cost statement with `advance_payments_source='DERIVED'`. Expected result: **both yield exactly `advance_payments_total=1800,00`** and an **identical** `balance`; the `KALTMIETE` payments (8400.00 €) flow into **neither**. **This is the direct image of the M6 exit criterion** ("a settlement pulls recorded payments automatically") and the sharpest delimitation test (base rent ≠ operating costs).
6. **Hausgeld expected/actual + settlement balance untouched:** WEG, owner A: plan expected advance (Soll-Vorschuss) 5500.00 € (from finalized plan, §2.2), actual-cost share 6000.00 €, paid `HAUSGELD_VORSCHUSS` = 5000.00 € (arrears 500.00 € vs. expected amount). Expected result: **settlement balance = 6000 − 5500 = +500.00 € (unchanged vs. M4 golden test 2)**; the payment status (actual 5000.00 €, arrears against expected amount 500.00 €) appears **informationally**, does **NOT** flow into the balance. Tests §6.3 — the core delimitation "payments not into the balance".
7. **Reversal does not flow into DERIVED:** Tenant pays operating cost advance 150.00 €, then reversal (opposite direction), then the correct 160.00 €. Expected result: DERIVED operating cost sum = 160.00 € (original + reversal net zero). Tests §6.6 + GoBD reversal (§5).
8. **Segregation of funds — cross-posting fails (DB negative test):** Attempt to write a `payment` with the `bank_account` of WEG A but the `property_id` of WEG B (same org) → **rejected** by the composite FK. Tests §4 / ADR-0010.
9. **GoBD — `booked` payment immutable (DB negative test):** UPDATE of `amount`/assignment of a `booked` payment → trigger exception; DELETE → exception; only `reversed_by_id` can be set. Tests §5 / ADR-0003 pattern.

Each golden test checks **not only the final total**, but the **individual open items, balances and (for §6) the exact DERIVED sum** against the hand calculation (otherwise a compensating double error slips through — M3/M4 discipline).

### 7.2 Property-based invariants (Hypothesis, over random inputs)

- **I6-A "balance == Σ expected − Σ actual":** for random expected-amount/payment lists, the computed balance holds exactly (Decimal, no float drift).
- **I6-B "DERIVED sum == Σ matching, non-reversed payments":** for random payment sets, the derivation (§6.1) is exactly the sum of the `booked` non-reversed payments with the same type/period/addressee; reversals net zero.
- **I6-C "no double counting / disjointness":** no single payment flows into more than one settlement quantity (operating costs ⊥ Hausgeld ⊥ base rent ⊥ reserve).
- **I6-D "balance independent of payments":** for random actual costs + plan expected amount + arbitrary `HAUSGELD_VORSCHUSS` payments, the WEG settlement balance is **invariant** with respect to the payments (== `actual − expected(plan)`, ADR-0007). **The central M6 safety invariant.**
- **I6-E "DERIVED == MANUAL at equal value":** if `advance_payments_total` (MANUAL) is set = the DERIVED sum, the settlement result is bit-identical (same snapshot hash). Tests the bridge.
- **I6-F "segregation-of-funds coherence":** no `booked` payment has a `property_id` that deviates from the `property_id` of its `bank_account` (composite-FK invariant).

### 7.3 The exit test (DERIVED == MANUAL)

Golden test 5 + invariant I6-E together are the objective proof of the M6 exit: an operating cost statement that **derives** its advance payment from recorded `NK_VORAUSZAHLUNG` payments yields **exactly the same** (to the cent, to the snapshot hash) as the manual variant with the same sum. This provides **reproducible** proof that "a settlement pulls recorded payments automatically" — while preserving the verified cost-allocation calculations.

---

## 8. Implementation checklist

> Recording the flow of money in M6 is predominantly bulk engineering. **But:** the **settlement integration (§6) is correctness-critical** and is to be built as a **pure, tested derivation function**; in case of ambiguity in the DERIVED logic, the segregation-of-funds coherence or the GoBD mechanics, **escalate for a correctness review**. Order as in M3/M4: **engine first (pure functions + tests), then persistence/trigger, then service, then API, finally PDF/display.** **Prerequisite:** the human has confirmed the [DECISION] items (§10) and ADR-0009/0010. No commit before that. **All 291 existing tests stay green** (additive).

### 8.1 Engine as pure functions (first, highest test density)
- [ ] `app/engine/mietkonto.py` (new, **deliberately separated** from `services`/`api`/`models` — SDD §16): no DB/HTTP/ORM imports; `Decimal`/`date`/dataclasses in/out.
  - [ ] `tenant_expected_charges(...)`, `owner_expected_charges(...)` — expected-amount generation, monthly basis, day-accurate partial months (§2). **Reuse:** `app/engine/periods.py` (day-accurate), `app/engine/rounding.py::distribute_amount` (partial-month/installment rounding, ADR-0005). **Do not duplicate.**
  - [ ] `account_statement(...)` — expected/actual/balance/open items (§3), pure Decimal arithmetic.
  - [ ] `derive_advance_total(payments, filter) -> Decimal` — the DERIVED derivation (§6.1), incl. reversal handling variant A (§6.6).
- [ ] Golden tests (§7.1) `tests/engine/test_golden_mietkonto.py` (hand-calculated); property-based (§7.2) `tests/engine/test_invariants_mietkonto.py` (Hypothesis), esp. I6-D (balance independent of payments) and I6-E (DERIVED==MANUAL).

### 8.2 Persistence & trigger (afterwards)
- [ ] Model `app/models/payment.py` (style of `cost_entry.py`/`settlement_run.py`: mixins, `Numeric`, `Mapped`, string+CHECK, FK `RESTRICT` to `organization`). Money `Decimal`. `reverses_id`/`reversed_by_id` (reversal chain).
- [ ] **Migration `0016_payment_table`:** `payment` with all CHECK constraints (§1.2/§1.4), FKs, **composite FK** `(organization_id, bank_account_id, property_id) → bank_account(organization_id, id, property_id)` (ADR-0010) — **requires beforehand** the UNIQUE index `(organization_id, id, property_id)` on `bank_account` (additive, in this migration). Indexes (§1.2). Optional: `bank_account.opening_balance`/`opening_balance_date` (E6-6, if confirmed). `downgrade()` reverts everything.
- [ ] **Migration `0017_payment_rls_policies`:** four policies for `payment` exactly in the pattern of `0010`/`0014` (`NULLIF(current_setting('app.current_org_id', true),'')::uuid`, fail-closed). Full CRUD grant (editable `draft` → trigger-only freeze, E3-5 line).
- [ ] **Migration `0018_payment_immutability_trigger`** (ADR-0003 pattern of `0011`): `BEFORE UPDATE/DELETE` trigger for `payment` (freeze condition `status='booked'`; content-bearing columns locked via `IS DISTINCT FROM`; only permitted mutation `reversed_by_id` + `updated_at`; DELETE of a `booked` row → exception; `draft` free). Trigger source extensively commented; `downgrade()` drops trigger + function.
- [ ] Extend `TENANT_TABLES` in `tests/test_rls_coverage.py` by `payment` (one line).
- [ ] Repository `app/repositories/payment_repo.py` (style of `cost_entry_repo.py`): active/booked query (`status='booked' AND reversed_by_id IS NULL`); the **DERIVED filter queries** (§6.1) per quantity (operating costs per lease/year; Hausgeld per owner/year; account balance per account up to the reference date).

### 8.3 Service (recording, booking, reversal — atomic)
- [ ] `app/services/payment_service.py` (style of `cost_entry_service.py`): `create_draft`, `update_draft`, `book` (`draft→booked`, atomic, audit), `reverse_payment` (reversal = new `booked` row + set `reversed_by_id` — the **only** permitted mutation of the `booked` original row, analogous to `create_correction_run`), `account_statement_for(person/lease)` (loads expected-amount inputs + payments, calls the pure engine), `open_items_for(...)`.
- [ ] **Settlement integration (pure, tested derivation):**
  - [ ] `settlement_service.py` (M3): add a `DERIVED` path — on `compute`/`finalize` of a run with `advance_payments_source='DERIVED'`, pull the operating cost sum via `payment_repo` + `derive_advance_total` (§6.2), set `advance_payments_total`. **MANUAL path unchanged.** The engine receives the two separately derived component totals; its cost-allocation calculations are unchanged.
  - [ ] `weg_settlement_service.py` (M4): optionally derive `WegComputeExtras.paid_advances` from payments (`HAUSGELD_VORSCHUSS` per owner/year, §6.3) instead of manually. **The balance (`actual−expected(plan)`) is NOT touched** — only the informational `paid_advances` disclosure. Engine (`compute_weg_jahresabrechnung`) unchanged.
  - [ ] optionally `asset_report` (M4): offer DERIVED account balance per `bank_account` (§6.5, E6-7), MANUAL as a fallback.
- [ ] `audit_event` actions: `payment.created`, `payment.booked`, `payment.reversed`.

### 8.4 API (API-first, RBAC as in M0–M4)
- [ ] `app/api/payments.py`: `POST` (create payment, `require_write`), `PATCH /{id}` (`draft` only), `POST /{id}/book`, `POST /{id}/reverse`, `GET` (list/detail, all roles read, filter by account/person/period/type), `DELETE /{id}` (`draft` only). READ_ONLY: GET only. Foreign ID → **404** (as in M0–M4).
- [ ] `app/api/mietkonto.py` (or in `payments.py`): `GET /accounts/{lease|owner}/statement` (computed tenant ledger/expected-actual), `GET /open-items` (computed open items per person/property). Read-only, all roles.
- [ ] Register router in `app/main.py`.

### 8.5 Display/PDF (last, strictly separated)
- [ ] No **new** settlement PDFs in M6 (the operating cost/WEG PDFs from M3/M4 already show the advance payment deduction; they render the now possibly DERIVED value unchanged — **the PDF recalculates nothing**, test: PDF values == `settlement_line` values stays green). Optional: a simple **tenant ledger / open items view** (list, read-only) as preparation for M7 dunning letters.

### 8.6 Definition of Done for M6 (handover to M7)
- [ ] Engine package pure (no DB/HTTP imports); `distribute_amount`/`periods` **reused**, not duplicated; `Decimal` throughout.
- [ ] **Golden tests §7.1 green** (hand-calculated), esp. test 5 (DERIVED operating costs == MANUAL, base rent does not flow in), test 6 (balance untouched), test 7 (reversal net zero).
- [ ] **Property-based invariants §7.2 green** (I6-A to I6-F), esp. **I6-D (balance independent of payments)** and **I6-E (DERIVED==MANUAL)**.
- [ ] `payment` with RLS (four policies, fail-closed) + ADR-0003 trigger (`booked` immutable) + composite-FK segregation-of-funds coherence (ADR-0010).
- [ ] `book`/`reverse` atomic; `audit_event` for all operations; correction = reversal + rebooking (never mutation).
- [ ] DERIVED path in the M3 **and** M4 service as a **pure derivation**; **M3/M4 engine unchanged**; MANUAL remains a fallback. No double counting (disjointness of the filters demonstrated, I6-C).
- [ ] DB negative tests green: cross-posting fails (§7.1 #8), `booked` payment immutable (§7.1 #9).
- [ ] RLS coverage test + `test_tenant_isolation` extended by `payment`; **all 291 existing tests stay green** (M3/M4 settlement unchanged; in particular the snapshot hash of existing golden tests must not change).
- [ ] M6 exit objectively met: expected/actual per person is correct (golden 1–4); an operating cost statement pulls recorded operating cost advance payments automatically and yields **the same** as manual (golden 5 / I6-E).
- [ ] No **[DECISION]**/**[§18/domain]** is silently "guessed away" without marking; provisional assumptions clearly marked; domain sign-off (tax advisor/specialist lawyer) recommended.

---

## 9. Assumptions made (M6)

| # | Assumption | Impact if wrong | Clarify with |
| --- | --- | --- | --- |
| **M6-A1** | Expected amount (Soll) **derived** (not persisted), monthly basis (ADR-0009/0007). | A persisted expected amount would need a materialization job + a second truth; model/service rework. | Human (ADR-0009) |
| **M6-A2** | Payment **immutable from `booked`**; correction = reversal + rebooking (ADR-0003 pattern). | An editable payment violates GoBD + can make finalized settlements contradictory. | Human/tax advisor (ADR-0009) |
| **M6-A3** | Segregation of funds via **composite-FK coherence**, no second RLS axis (ADR-0010). | Full mandate-bound DB isolation would need a second GUC/policy axis. | Human (ADR-0010) |
| **M6-A4** | **Operating cost advance payment → operating cost statement** (DERIVED), **base rent NOT**; **Hausgeld advance → WEG informational, NOT into the balance** (balance stays `actual−expected(plan)`, ADR-0007). | A wrong integration would distort settlements / the balance. | Human/tax advisor/specialist lawyer (§6) |
| **M6-A5** | Payment carries an **explicit** period reference (`period_year`); no automatic order of application (§ 366 BGB). | Automatic offsetting would be a separate domain building block. | Tax advisor/specialist lawyer (§3.2/F6-6) |
| **M6-A6** | `bank_account` **without** balance column; account balance **derived** (optionally + opening balance anchor). | A stored balance drifts from the bookings. | Human (§1.1) |
| **M6-A7** | Dunning persistence (open-item status) is **M7**, not M6. | Anticipating M7 avoided; open items in M6 only computed. | (Roadmap M7) |
| **M6-A8** | Authoritative for period assignment is the **recorded `period_year`**, not the `value_date` (year boundary). | Different assignment at year end. | Tax advisor (§6.2/F6-7) |
| **M6-A9** | Security deposit only **holdings tracking**, no interest in the MVP. | Interest/form of investment would be an additional building block. | Tax advisor/specialist lawyer (§3.4/F6-3) |

---

## 10. Summary of open decisions (for the human)

| # | Item | Type | Recommendation | When |
| --- | --- | --- | --- | --- |
| **E6-1** | `open_item` derived vs. persisted | [DECISION] | **derived** (computed), no materialization (ADR-0009) | before M6 impl. |
| **E6-2** | Payment immutable (reversal) vs. editable | [DECISION] | **immutable from `booked`**, reversal + rebooking (ADR-0003 pattern, ADR-0009) | before M6 impl. |
| **E6-3** | `draft`→`booked` two-step vs. immediately `booked` | [DECISION] | **two-step** (mirrors `cost_entry`; typo correction ≠ reversal) | during impl. |
| **E6-4** | Segregation of funds: DB constraint now vs. app layer | [DECISION] | **DB composite-FK coherence now**, no second RLS axis (ADR-0010; resolves M0-A4) | before M6 impl. |
| **E6-5** | Expand `bank_account` vs. unchanged | [DECISION] | **unchanged** (no balance column; balance derived) + UNIQUE index for composite FK | before M6 impl. |
| **E6-6** | Opening balance anchor on `bank_account` | [DECISION] | **yes** (small, additive: `opening_balance`/`_date`) | during impl. |
| **E6-7** | Offer asset report account balance as DERIVED | [DECISION] | **yes**, DERIVED as an option, MANUAL fallback (ADR-0008 line) | during impl. |
| **E6-8** | Time of the DERIVED derivation | [DECISION] | **fresh on every `compute`**; `finalize` freezes | during impl. |
| **F6-1** | Dunning persistence (open-item status) | [§18/domain] | **not M6** — M7's concern | M7 |
| **F6-2** | Account type ↔ payment type | [DECIDED 2026-12-09] | Draft creation, booking and bank assignment show an advisory warning for deposits outside a deposit account and reserve shares or withdrawals outside a reserve account. Each affected split payment carries its warning code. The response includes `account_type_warning` only for a mismatch. Property and account coherence remains a required validation. | Implemented (#1347, [ADR-0010](adr/0010-segregation-of-funds-payments.md)) |
| **F6-3** | Scope of payment types (security deposit? further types?) | [§18/domain] | provisional vocabulary; `KAUTION` optional/settlement-neutral | before production |
| **F6-4** | Partial month day-accurate vs. flat | [§18/domain] | provisionally **day-accurate** (consistent with M3) | before production |
| **F6-5** | Owner expected amount without a finalized plan | [§18/domain] | provisional: no expected amount without a finalized plan (analogous to M4 F4-1) | before production |
| **F6-6** | Order of application / § 366 BGB offsetting | [§18/domain] | provisional: explicit period reference, no automatic offsetting | before production |
| **F6-7** | Period assignment at the year boundary | [§18/domain] | provisional: recorded `period_year` authoritative | before production |

> **No self-certification (stance):** This design makes expected amounts (Soll), actual amounts (Ist), open items, the segregation of funds and the settlement integration **transparent, deterministic and reproducible** (golden tests + property-based invariants as the objective yardstick, esp. "balance independent of payments" and "DERIVED == MANUAL"). It **cannot** guarantee that the tenant ledger / Hausgeld account is accounting-sound or audit-proof in an individual case (M6 is not financial accounting). Before productive use, the domain correctness (ledger depth, security deposit, GoBD voucher quality of manual payments, trust/third-party funds segregation, offsetting rules) must be signed off by a **tax advisor / specialist lawyer**.

---

### Erroneous entries and financial history (T56)

An unreferenced property, unit, person or lease can be deleted after explicit
confirmation and a current source prepare. Even a single profile, rent history,
payment, voucher, source release, import receipt, audit identity or stored snapshot
reference prevents this with 409 and a reason. Drafts and RLS-hidden references also
count; no link is removed for the purpose of deletion. Issued letters and financial
originals remain byte-identical. This is not GDPR anonymization and not a
reversal/correction function.

## 11. What this document deliberately does NOT decide

- **Dunning / dunning levels / `DunningNotice` / dunning persistence:** M7 (§0, ADR-0009 §1/F6-1) — M6 only supplies the *computed* overdue items.
- **Bank import / payment reconciliation:** was a non-goal of the original M6. Phase 2 of the former MVP task list (`docs/mvp.md`, now in git history) extended this with CSV/CAMT import (T15–T19) and verified assignment (T20–T22); for the finished parser/API state see §6.8. MT940 remains unsupported.
- **Full security deposit accounting** (interest, form of investment, refund on move-out): [§18/domain] (§3.4, F6-3).
- **Order of application / § 366 BGB offsetting:** [§18/domain] (§3.2, F6-6).
- **Exact due-date rules** (§ 556b BGB, Hausgeld due date): [§18/domain] (§2.1).
- **Second RLS axis (full mandate-bound DB isolation):** deliberately not in the MVP (ADR-0010 option C) — door left open, not blocked.
- **Final legal sign-off:** tax advisor/specialist lawyer — cannot be replaced by this document.

Migration 0163 admits dated Hausgeld successors in the database dunning-context
guard only through a unit represented in the linked finalized plan and the same
organization and bound WEG scope. Ownership must overlap the claim period.
Original plan recipients remain admissible for earlier claims. Existing notices,
plan snapshots and amounts are not rewritten; a downgrade cannot discard an
existing successor-backed context.
