# Architecture and Data Model Design: M0 (Foundation & Multi-Organization Capability)

As of: 2026-06-01 · Version 0.1 (design, before implementation)
Reference: [sdd-property-management-mvp.md](sdd-property-management-mvp.md) v0.2 · [archived roadmap](archive/roadmap.md)
Status: **Draft for confirmation by the human — no code yet, no commit**

> **Historical note:** The following sections document the
> M0 design state of 2026-06-01. They are not the status of today's
> implementation. The current, bounded declaration-of-division workflow (Teilungserklärung) is added in the
> following section; its operating contract is in the
> [Runbook](operations/declaration-imports.md).

---

## Local Invoice Worker (T10)

Invoice extraction runs as its own process (`docker-compose.prod.yml`: `invoice-worker`) or, where a stack
starts no invoice worker (the portable stack, staging, the hosted server), as a step in the loop of the
declaration-of-division worker; one process per installation claims invoices
(`core/invoice_claimant.py`, [invoice extraction](operations/invoice-extraction.md#worker-and-deployment)).
The API stores the original and durably enqueues the job;
`invoice_extraction` by default determines the organization IDs in every round and
processes them serially under the isolated `app_worker` role. `--organization`
restricts the selection. Claim and result completion remain short, separate
transactions with the existing principal/source RLS, lease and fencing checks;
parsing and page rendering run outside the DB transaction in the time-limited child process.
Proposals change neither costs nor manual inputs or approvals.

The worker first inspects the original locally (`core/invoice_pdf.py`). A valid structured invoice
(XRechnung, or a PDF with embedded ZUGFeRD/Factur-X data) goes to the deterministic parser and never
to a model. An unstructured PDF goes to the organization's two models (ADR 0017, `declarations/invoice_pipeline.py`):
pages without a text layer are rendered with Poppler and read by the document reading model, then the
extraction model fills the ten invoice fields (the vendor's IBAN among them, kept only when valid) and proposes one cost category. There is no Tesseract step
or fallback in this path. The path is opt-in per organization (AI import switch, key, models and a provider
confirmation that names invoices). Each request is reserved before it leaves and settled in the ledger
`invoice_model_call` (0197), outside any transaction, within documented per-invoice bounds (10 pages, 60,000
characters, 300,000 input and 64,000 output tokens, 0.25 USD); the monthly organization limit counts both
stages. Details and outcomes: [invoice extraction](operations/invoice-extraction.md).

The inbox reads on the same shared core (ADR 0017, issue #501; `workers/intake_extraction.py`, `declarations/intake_pipeline.py`
on `InvoiceModelPipeline`, processor `intake-model-v1`, versions `invoice-v2`/`invoice-2`). The isolated local stage
(`core/intake_extraction.py`) parses a structured original (XRechnung XML, a PDF with valid ZUGFeRD/Factur-X data), which
never reaches a model, and hands the page texts and sizes of an unstructured PDF, PNG or JPEG to the worker. Only the selected
pages of that logical document are sent, with the original's page numbers, under the same opt-in and bounds, and only after a
confirmation that names inbox documents; a value counts as located only if its page is one of the document's pages, its
quotation occurs in the text read from that page and the quotation shows the value. A PNG or JPEG is decoded for the
reading model in a killable child with an address-space limit (`core/image_reading.py`), never in the worker. Requests are reserved and settled in `invoice_model_call` (0198, column
`intake_attempt_id`) and count towards the monthly limit. Without opt-in, model, key or budget, or on a provider failure, the
original is retained with a structured reason in the state the established manual and retry workflow expects; Tesseract is not
used (it is no longer in the image, #502). Which confirmation text versions name which kinds of document is one table
(`CONFIRMATION_TEXTS` in `services/ai_settings_service.py`: 1 declarations, 2 declarations and invoices, 3 all three, 4
declarations and the inbox), which the settings card, a new confirmation and every path read. In every stack the declaration
worker runs this stage in its loop and no other process does (`core/invoice_claimant.py` is the one place that says which worker
kind runs which model work; the inbox worker keeps inspection and delivery and has neither the session secret nor a route to a
provider). A document of an original of more than one page is sent only after a person has confirmed how the original divides
(the source partition, one of its documents or the whole as one document): until then its job waits as `awaiting_split` and
nothing is requested; a single page is processed at once, a structured original needs no decision. See the
[inbox flow](operations/inbox-review-chain.md).

The dedicated healthcheck verifies storage, the worker role, queue access and the PDF renderer
(`pdftoppm`; no Tesseract) without queue consumption
or a provider call. SIGTERM lets a running bounded extraction run out, without
adopting results after an abort; the existing lease recovery applies.
The local launcher manages API, UI and worker with a shared, isolated
`/tmp` document storage and exclusively the test DB `:55432`. The owner's local
production Compose service reads originals from a read-only volume and, to reach the organization's
provider, joins the same `backend` and `egress` networks as the declaration worker and takes the session
secret that decrypts the organization's key; it has no web, review or migrator credentials. The portable and hosted
stack does not start this worker and disables automatic extraction.
Operating details and release boundaries: [DEPLOY.md](../DEPLOY.md).
No schema/RLS change.

## Maintenance reserve ledger privileges

Both “Korrektur erfassen” and “Korrektur ändern / löschen” show the hint
“Bitte keine personenbezogenen Daten eintragen.” immediately below the
“Begründung *” field, linked as its accessible description. This is guidance
when entering free text. Individual erasure follows the accepted retained-recipient
and incidental-name boundary described below and in
[ADR-0012](adr/0012-gdpr-erasure-vs-gobd-retention.md); the hint changes none of it.

`reserve_ledger_entry` is append-only. Migration `0149` revokes all table
privileges from `PUBLIC`, `app_rw`, `app_worker` and `app_review`, then grants
`SELECT`, `INSERT`, `UPDATE` and `DELETE` to `app_rw`. Migration `0070` grants
`app_rw` to `app_worker` with `INHERIT TRUE`, so the worker has the same table
privileges. `app_review` has none. The update and delete grants let attempts
that pass row-level security (RLS) reach the `guard_reserve_ledger` trigger.
For each such row, the trigger rejects the change with SQLSTATE `23514` and
constraint `reserve_ledger_append_only`.

Migration `0161` revokes runtime UPDATE on the ledger (also inherited by the
worker), retaining SELECT/INSERT and the DELETE guard. Runtime UPDATE fails with
`42501`; the guard remains `ENABLE ALWAYS`. Its only reason-update exception is
the existing individual privacy command's actual anonymization branch. The
authoritative shared retention facts from `0159`/`0160` still decide eligibility:
a retained booked repayment to Anna Beispiel restricts her instead of erasing
her identity or evidence. An unbound Eva Muster mentioned incidentally as
“Abstimmung mit Eva Muster” can be anonymized, replacing the name with `Gelöscht`
in the live reason and its exact corresponding audit copy. This follows the
[owner clarification](https://github.com/itskeKs/verwalino/issues/222#issuecomment-6625055904).

Only complete names/company names are matched, literally and case-insensitively,
with normalized whitespace and word/hyphen boundaries. Known longer identities
in the same organization (for example Maria Eva Muster) protect their original
spans. If `Gelöscht` would exceed the 2,000-character reason limit, only the
identifying spans use `*`; surrounding text is not truncated. Audit selection
requires the same organization, settlement-run entity, entry ID and original
reason for `reserve.override_added`, `reserve.contribution_reduced`,
`reserve.contribution_restored` and, since revision 0227, `reserve.override_reversed`. Other JSON fields, metadata and historical
`prev_event_hash` remain unchanged; the old hash does not certify modified bytes.

Private person context is established/restored only around actual anonymization.
A separate person statement trigger acquires the existing tenant financial lock
after the existing shared ACL trigger, before tuple locks. It adds synchronization
without a new contact policy: actorless PREPARATION writes remain permitted;
strict-mode RLS/revocation and the special privacy checks remain authoritative.
An unwritable strict context takes no financial lock. Known overlapping identities
are prepared once per erasure, then cached/restored for canonical guard checks.
Forged flags or runtime-owned nested triggers receive no UPDATE authority.

Amounts, rows, references and frozen snapshots/digests are untouched. A finalized
statement can retain the original frozen reason; exports show those unchanged
snapshots alongside the cleaned live rows. This is no general free-text scrub.

All nine foreign keys on `reserve_ledger_entry` use PostgreSQL's default
`NO ACTION` deletion rule, as created by migration `0149`; the ORM leaves
`ondelete` unset to match. The reserve ledger tests compare every foreign key's
ordered source and target columns and `pg_constraint.confdeltype` with the model,
including the organization, property and unit scope columns.

Before `0161` revokes runtime UPDATE, `SELECT … FOR UPDATE` can lock rows that pass
both the `reserve_read` and `reserve_no_update` policies. They require a match
on the current organization, settlement scope access for `read` and `prepare`,
and property financial disclosure access for `read`. A row that passes only
`reserve_read` is visible to an ordinary `SELECT` and is filtered out of the
locking query. A lock on a qualifying row can delay a competing lock, update
or delete without changing any ledger values.

### Contribution reduction audit path

The supported application paths for changing a unit contribution correction are
`POST /api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry_id}/reduce`
(with `reduced_to` and `reason`) and
`POST /api/weg-settlements/{run_id}/reserve-ledger/overrides/{entry_id}/delete`
(with `reason`, reducing the remainder to zero). Both return 201 for the new
counter-entry. The delete action uses a POST body so intermediaries that discard
DELETE bodies cannot lose the reason. An absent or blank reason returns 422
`RESERVE_CORRECTION_REASON_REQUIRED`; the former DELETE route is not registered.
The shared reserve panel on
annual settlements and asset reports uses these endpoints. Both call
`ReserveLedgerService.reduce_contribution`, which appends the counter-entry,
writes exactly one `reserve.contribution_reduced` event for a reduction/deletion
or `reserve.contribution_restored` for an increase, and invalidates the
draft computation in the same transaction. The event retains the actor, reason,
original and counter-entry IDs, and old/new remaining amounts; no retained
ledger row is updated or deleted.

Owner decision #223 permits restoration, including from zero, through a new
reasoned counter-entry. The remaining amount may not exceed the original amount
or raw `reserve_contribution_headroom` plus the current remainder. The headroom formula
is unchanged except for the split-payer limit of revision 0222 (the reserve share of a payer
whose separate reserve payment covers her Soll is capped at what the ledger correction leaves,
see `docs/m4-weg-abrechnung.md`). Service validation and migration `0154`'s guard
apply this same cap under the organization financial-input lock; a concurrent
Hausgeld booking/reversal cannot make the check and insert observe different
backing. For example, 300.00 → 100.00 → 300.00 retains -200.00 and +200.00;
400.00 is refused even with additional headroom. Lost backing can still cap the
result at 200.00. Deleting an already-zero correction returns 422
`RESERVE_AMOUNT_INVALID`: “Diese Korrektur ist bereits vollständig aufgehoben.
Es ist kein Restbetrag mehr vorhanden.” The named database constraint is
`reserve_correction_already_zero`. Existing reduction events, references and
payloads remain unchanged; restoration never reassigns their audit evidence.

The same `.../delete` route takes back an Entnahmekorrektur or a Sonstige Korrektur of a draft, also of the correction draft of a
finalized statement (#1143, revision 0227): `ReserveLedgerService.take_back` appends one counter-entry of the same component with the
negated remainder, the original's Kostenbeleg and Beschluss, writes exactly one `reserve.override_reversed` event (entry id,
`reverses_entry_id`, component, amount, cost entry, reason, actor) and invalidates the draft computation in the same transaction. Which
entries a draft can take back is one predicate, decided by `ReserveLedgerRepository.takeable_entries` and by `guard_reserve_ledger()`
alike (the entry's own run is a draft and no finalized statement of its period lists it in its frozen ledger); a Zuführungskorrektur
keeps the full reduction and its `reserve.contribution_reduced` event. See the
[reserve correction rules](m4-weg-abrechnung.md#maintenance-reserve-ledger-36).

Direct SQL INSERT is not a supported application path for these corrections.
The `app_rw` INSERT privilege lets the service persist ledger entries; it does
not make arbitrary SQL equivalent to an application operation. A direct
counter-entry of -300.00 against a 300.00 correction leaves 0.00 and retains its
reason and original reference, but `guard_reserve_ledger` does not emit
`reserve.contribution_reduced` or invalidate a draft computation. RLS,
tenant-bound foreign keys, reason/amount/scope/finalization checks and append-only
protection still apply. Use the service-backed endpoints for audited product
corrections. See the [reserve correction rules](m4-weg-abrechnung.md#maintenance-reserve-ledger-36).

## Portable Operation (2026-10-23)

`scripts/self-host.sh` and `infra/docker-compose.yml` provide the portable
first-installation path (project `verwalino`), with PostgreSQL and documents bound
to the host's [portable data directory](../DEPLOY.md#portable-data-directory). The
hosted instance on the Contabo server uses the managed HTTPS Compose overlay,
which keeps the existing named volumes. `scripts/deploy-server.sh` and
`.github/workflows/deploy.yaml` deploy published release images with a backup
before migration. Web app, private PostgreSQL DB and one-off migration/admin jobs
use the existing image; only Ops receives migrator rights. The default is
loopback HTTP; optionally Caddy takes over HTTPS on a separate proxy network.
Secrets are generated locally and not loaded as shell code. AI, SMTP and
automatic invoice processing are disabled here. The explicit `update` command stops app writers,
one-off migration/admin jobs and any existing optional inbox worker,
backs up database/documents, migrates and checks readiness, automatically restoring
the previous image and backup on failure. See
[portable update and recovery](../DEPLOY.md#portable-update-and-recovery).
The development/test database remains exclusively `infra-postgres-1`:55432.
A real portable first installation and TLS acceptance are still pending; details in
[DEPLOY.md](../DEPLOY.md#portable-docker-first-installation).

## Deployment modes

One image supports `HV_DEPLOYMENT_MODE=selfhost|hosted`, defaulting to `selfhost`.
`Settings` validates the enum when the process imports its configuration; any other
value prevents startup and lists the allowed values. All backend decisions read
the frozen `DeploymentPolicy` in `backend/app/core/deployment_policy.py`.
The complete table below is checked against the dataclass by
`backend/tests/test_deployment_policy.py`, alongside explicit snapshots of both modes.

| Policy field | selfhost | hosted |
| --- | --- | --- |
| `deployment_mode` | `selfhost` | `hosted` |
| `first_run_setup_enabled` | `true` | `false` |
| `self_service_signup_enabled` | `false` | `true` |
| `rate_limit_profile` | `relaxed` | `strict` |
| `quota_enforcement` | `false` | `true` |
| `rate_limit_rules.ip_failures` | `20` | `10` |
| `rate_limit_rules.email_failures` | `10` | `5` |
| `rate_limit_rules.window_minutes` | `15` | `15` |
| `rate_limit_rules.lockout_minutes` | `15` | `30` |
| `rate_limit_rules.lockout_multiplier` | `1` | `2` |
| `rate_limit_rules.max_lockout_minutes` | `15` | `1440` |
| `rate_limit_rules.lockout_decay_minutes` | `15` | `1440` |
| `rate_limit_rules.cleanup_every` | `100` | `100` |
| `rate_limit_rules.cleanup_batch_size` | `1000` | `1000` |

Current readers are `/api/meta` (`deployment_mode`), setup's `setup_required()`
(`first_run_setup_enabled`), signup (`self_service_signup_enabled`) and login
(`rate_limit_profile` and its frozen `RateLimitRules`, included in the drift check above).
Quota services read `quota_enforcement` to select the shared hosted free plan or
the unlimited selfhost plan.
`GET /api/setup` returns `{"required": false}` in hosted mode even with no
organizations, without opening a database connection. Every non-GET setup method
returns the same 404 as a closed installation, before parsing its body. Hosted
organization creation uses mailbox-confirmed signup; the admin CLI remains
available in both modes.

Other fields reserve decisions for their named consumers, not implemented features:
error tracking #16, the doctor's organization-count warning #11,
support links #17 and hosted legal links #24/#26.
The error-tracking environment setting and doctor are absent at this revision.
`multi_organization_expected` describes an operational expectation, never an
organization limit or an isolation bypass: the same RLS, scoped API queries and
[route sweep](#74a-route-sweep-backendteststest_route_isolation_sweeppy) apply in both modes.

Unauthenticated `GET /api/meta` returns `deployment_mode`, the FastAPI application
`version`, `mail_available` and the integer `max_upload_bytes` from
`core/document_limits.py:MAX_UPLOAD_BYTES`, with `Cache-Control: no-store`. It reads no tenant data or
secrets, so the route sweep explicitly exempts it. The frontend's
`useDeploymentMode()` reads it for login and signup (reusing the request during
StrictMode replay), after the initial setup check. Setup depends only on
`GET /api/setup`; required setup takes precedence without requesting metadata.
If the setup check fails, login and signed-in pages remain available; reload
after recovery to detect setup. Hosted login offers “Konto erstellen”; `/signup`
and `/signup/confirm` require confirmed hosted metadata and otherwise redirect to login.
The self-host installer and token issuance remain unchanged: the portable manifest
uses the default self-hosted policy and does not forward an arbitrary caller's environment.


## Organization quotas

`core/quotas.py` is the single source of plan limits and the pure inclusive
`check_quota(usage, plan, kind, delta)` decision. Hosted uses the free plan:
2 GiB retained storage, 25 MiB per file, 20 properties, 200 units. Model calls
are not capped by the plan but by each organization's optional monthly USD limit
(see AI admission below). Selfhost selects unlimited through `quota_enforcement`.
One shared plan applies to all hosted organizations; individual overrides and
paid plans are deferred. `core/document_limits.py:MAX_UPLOAD_BYTES` supplies
the shared file safety cap to plans, upload readers, declaration defaults, intake
inspection and visual input/output bounds. Existing upload/body safety caps remain
in both modes. Declaration, intake and attachment file checks read the safety cap
from public `/api/meta` through `useUploadLimit()`, in both modes, with a 25 MiB
fallback while metadata is loading, unavailable or lacks a valid positive integer
cap. This cap is independent of selfhost's unlimited quota metadata.

Services enforce quotas before writes. `put_document` guards attachments,
invoices and versions, mandate originals, declaration sources, intake uploads,
visual extracts and retained generated PDFs. In hosted mode it serializes writes, queries stored
document sizes in the database (deduplicated by storage URI), and cleans up only newly
created originals when the owning database transaction rolls back. A filesystem
lock remains held through rollback cleanup so a concurrent writer cannot reuse
bytes being removed. Selfhost skips quota advisory and all filesystem locks, retaining atomic writes
and leaving failed-upload bytes for offline reconciliation. Hosted writes flock
the shared organization directory inode through transaction cleanup. Web and
worker containers coordinate on the same document volume without creating
lock files that accumulate or enter backups. Mail originals are retained before their independently
committed dispatch receipt, so a request rollback cannot remove a referenced PDF.
Archived and source-restricted files still consume space. Current original deletion
is unreachable: classified mandates return 409, revision 0078 freezes unclassified
mandates, attachment/invoice/letter retention triggers and `RESTRICT` foreign keys
retain their originals, and no path deletes property documents or intake originals.
The cleanup rule guards future accepted deletion paths (for example #23).
Only hosted deletion holding both the organization quota and directory locks can
queue unlink. The guarded `organization_document_reference_count(org, storage_key)`
counts referencing rows across all document tables and retained mail/recount and
visual-attestation receipts, including references with NULL sizes. Zero references
permits unlink after the outer commit; byte aggregates never prove liveness.
Selfhost removes the row only, without usage/reference queries or unlink.
Rollback cancels removal; unlink failures log a warning and may leave an orphan
for `quota-recount`. See [operations](../DEPLOY.md#hosted-organization-quotas).
Hosted quota admission limits transaction lock waits and document directory waits
to 30 seconds, preserving stricter database limits. Lock contention returns HTTP
409 with `detail.code=LOCK_TIMEOUT` and a German retry message; ordinary sessions
keep the database's waiting policy. `quota-recount` exits with code 1 and the same
operator retry message for database and directory contention. Invoice and intake
extraction workers retain completed output while retrying a fresh completion
transaction; the existing lease and authority checks still fence stale results.
The declaration pipeline marks a run hit by a lock timeout `RETRY_WAIT` (usage kept)
and re-runs it after five minutes instead of failing it permanently.
The request-body middleware remains the first upload boundary and reports the
route's actual raw-body cap (1.75 MiB for master import; 26 MiB for uploads,
including the multipart envelope). File-content and upload-storage refusals
return 413 with “Datei zu groß (maximal 25 MiB). …” or
“Speicherkontingent erschöpft (2 GiB). …”. Visual-extract storage admission
returns 409 with the same structured storage code and message.

Canonical property/unit creation, atomic master import and declaration approval
check complete organization counts under a transaction lock. Count refusals use
409, matching existing write conflicts, with “Objektkontingent erschöpft (20
Objekte). …” or “Einheitenkontingent erschöpft (200 Einheiten). …”. An import
checks its whole delta before creating any destination rows. Retry receipts are
resolved before quota checks, so successful replays remain idempotent.

Revision 0146 adds `organization_quota_usage` and
`organization_document_reference_count`: guarded SECURITY DEFINER functions
using the session organization and a live member. They return usage totals or
a reference count, never source identities/content. Ordinary source RLS may hide
rows even within an organization, so application-side COUNT queries would be
incorrect. Six document tables (including private visual artifacts) carry
`content_byte_size`; issued letters gain nullable, nonnegative `size_bytes`,
prepared mail uses `bytes` in its existing audit JSON, and visual attestations
retain their payload sizes. Archived originals and all versions count; duplicate references share
one charge. Both upload admission and quota GET use this aggregate without filesystem
enumeration. Legacy letters/mail and interrupted-write originals are reconciled
once with the migrator's `quota-recount` CLI, which appends URI/byte audit metadata
without changing retained originals. Already sized live references are skipped
so a subsequent unprotected deletion can still release its bytes. No table, quota counter, override, or privileged
application connection is introduced. Downgrade removes only the two functions
and reconstructible size column. The functions also support the existing isolated
worker role.

AI admission reuses `property_knowledge_query_run` and
`declaration_extraction_run`. Each running extraction reserves its existing
per-import ceiling before any provider call; Q&A reserves its bounded worst case
before its provider call. Both acquire the same monthly organization lock, across
properties and processes, in addition to existing per-call controls. Finalized
costs and conservative unresolved reservations count against the calendar month;
expired Q&A reservations are not free credit. A Q&A request that provably never
left the host (the name did not resolve, the endpoint guard refused the address or
the connection could not be made: `ProviderUnavailable.not_sent`, decided by the
knowledge providers from the phase of the request and never from message text, with
the same test as `ProviderFailure.not_sent`) is finalized at zero, so repeated
questions at an unreachable provider do not use up the limit; the ledger row still
records the failed question as `PROVIDER_UNAVAILABLE`. A timeout and every failure
after the request may have been written keep the reservation. Missing usage is no
excess: an unreachable provider, a late answer and every answer without readable
usage end with 503 `QA_TEMPORARILY_UNAVAILABLE`. An answer that cannot be used but
reported its usage, also one whose usage disagrees with the ledger, is shown as
unverified. The Q&A budget refusal is kept for the limits and for whatever can be
read above the reservation. Work crossing a month
boundary is included. Abandoned reservations from earlier months with expired
leases do not consume the new month's allowance. The cap is the organization's optional
monthly limit (`require_organization_ai_budget` in `services/ai_settings_service.py`);
with no limit, or with a model whose price is unknown, nothing is capped. A
Q&A or declaration provider call whose reservation would exceed the limit, or
that finds it already reached, is refused with “Das monatliche KI-Budget Ihrer
Organisation ist ausgeschöpft. Bitte passen Sie das Limit in den Einstellungen
an.” HTTP admission uses 409; workers record
`ORGANIZATION_AI_BUDGET_EXCEEDED`. Existing feature switches and reviewed Q&A
budgets remain additional requirements, not overrides of the limit.

Any authenticated member can read `GET /api/organizations/quota`, including
source-restricted and read-only members. It accepts no organization identifier.
The dashboard renders storage/property/unit usage and limits, warns at 90%, and
hides unlimited usage. Its isolation probe and executable scenarios cover the
session boundary; quota tests cover exact limits, refusals and rollback.

### Organization portability

The owner-administrator export API creates the documented
[version-one product archive](operations/organization-export.md). It reads one
statement snapshot through ordinary administrator RLS and column privileges,
applies source export capabilities, and omits dependents whose required parent
is not exported. It does not use the deployment backup format or a privileged
read bypass. Creation commits its audit before streaming bytes; downloads
revalidate visibility and the private artifacts have a 24-hour lifetime.

Import and organization deletion remain pending #23. Transfer must resolve
globally unique IDs, hidden private provenance and generated immutable document
references. Deletion must follow
[ADR-0012](adr/0012-gdpr-erasure-vs-gobd-retention.md): restrict bound people,
anonymize only without a current retention binding, preserve originals and frozen
records. This export increment changes no retention mechanism or schema.

## Current Declaration-of-Division Workflow (2026-08-29)

For declarations of division, the application uses a **fixed,
deterministic manager**, not a freely autonomous agent. The
`DeclarationPipeline` owns the fixed pass order, budgets, deadlines,
reservations, retry limits, local validation, and publication. A
model receives no tools, no hand-offs, and no action sink. PDF text,
page transcripts, and image pages are untrusted data: they may propose facts, but
may not determine the flow, permissions, or canonical data.

An organization chooses two models of its one provider (ADR 0017): the reading model
(„Dokumente einlesen“, `document_model`) and the extraction model („Informationen
extrahieren“, `model`). Both are required for the import; neither is ever chosen for
the organization, and there is no Tesseract step or fallback in this path.

```text
approved PDF -> local pre-check (text layer, limits)
  -> pages without a text layer: render locally, one page at a time
     -> reading model -> page transcript (text, tables, [unreadable])
  -> extraction model structured outputs on text-layer text and transcripts
  -> exact local evidence-quote validation + domain checks
  -> deterministic RouterDecision
  -> optional: render selected page locally as PNG -> recheck with the extraction model
  -> validate again -> NEEDS_REVIEW -> Human Approval
```

The extraction passes run with the organization's extraction model, which also does the
recheck, exclusively on router-selected pages. Reading and extraction are metered in one
ledger by the model that made each call (reserve before, settle after, usage of failed calls
kept), count together against the import and monthly budgets, and are shown apart per run
in the cost view. A finished page transcript is saved per import (`declaration_page_reading`; kept as long as the
import's documents and not exported, see the runbook)
so that a resumed job does not read or pay for it again; a job keeps the two model identities
of its first run. Luna `low`, Terra, and the variant with a
mini router are eval configurations, not productive auto-promotion. Each
pass is independent: there is no `previous_response_id` and no
carried-over reasoning state. The provider uses Responses API Structured
Outputs, not freely parsed JSON text.

The evidence boundary is local and page-bound: A quote is only
accepted if, after canonical normalization, it occurs as contiguous
text on exactly the claimed page. Unknown or non-renderable pages remain
with human review. The pure `RouterDecision`
decides only from local error codes, page inventory, renderability, and
local quality measurement; neither document text nor model confidence is
factored in. There is no learned/online router as long as no representative,
labeled gold set backs its change.

Vision escalation is a transient local data transfer: Only after
`VISION_RECHECK` is the exactly selected page rendered to PNG within the existing
pixel, byte, and deadline limits. If rendering fails,
no substitute image and no other page is transferred. After that, all
evidence and domain gates apply again. A successful run ends exclusively
in `NEEDS_REVIEW`; **Human Approval** remains the only path into canonical
building or knowledge data.

The technical pass ledger is separate from the domain data: an append-only,
RLS-protected row per SDK attempt, bound to
`declaration_extraction_run_id`, contains exclusively allowlist-validated
technical metadata. The cache key for Luna consists exclusively of
static model/pass/prompt/schema/harness identity; the static
developer block comes before dynamic document data. Luna uses explicit
caching with 30 minutes, Mini no explicit caching. Cost and
usage partitions are validated fail closed before persistence.

These boundaries are modeled on [Harness Engineering](https://openai.com/index/harness-engineering/)
(repo legibility, enforceable boundaries, and evals instead of autonomy), on the
[model guidelines](https://developers.openai.com/api/docs/guides/latest-model),
[vision guidance](https://developers.openai.com/api/docs/guides/images-vision),
[Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs),
and [prompt-injection resistance](https://openai.com/index/designing-agents-to-resist-prompt-injection/).
Routing research such as [RouteLLM](https://proceedings.iclr.cc/paper_files/paper/2025/file/5503a7c69d48a2f86fc00b3dc09de686-Paper-Conference.pdf)
and [RouterEval](https://aclanthology.org/2025.findings-emnlp.208.pdf) supports
the decision to measure and compare variants; it does not replace
representative domain labels.

### Meldungen: what a user is asked to look at (issues #871, #872)

`GET /api/meldungen` (`api/meldungen.py`, `services/meldungen_service.py`) returns the signed-in user's Meldungen as `{items}`:
kind, text parts, state, time and the path of the page they lead to. It reads rows that already exist and stores nothing (no table, no
read state; the count in the application frame is the number of items). Each kind has one source in the service and its rows join the
same answer, newest first, at most 50 in all. The first kind is the Teilungserklärung import: a started import that has not ended, waits
for the starter's review or failed, belonging to the user who started it (`initiated_by`) and to nobody else. Isolation is explicit and
tested at three levels: the organization (row-level security, which the route sweep probe in `tests/route_isolation/access.py` exercises,
and the repository's own `organization_id` filter, which `tests/test_meldungen.py` exercises on a session the policies do not apply to),
the user (`initiated_by` is part of the query, so another user of the same organization, an administrator included, gets nothing) and the
import's own read access (`property_import_runtime_access`, the check of the import page); the same-organization cases are in
`tests/test_meldungen.py`. The import query is served by `ix_declaration_import_org_initiator_status` (migration 0204;
`tests/test_declaration_import_open_index.py` asserts the plan on thousands of imports). Which import status is a Meldung, and the words it
says, are one table in `declarations/progress.py` ([runbook](operations/declaration-imports.md)).

The second kind is the Posteingang batch: one with a file that is received and waits for the inspection, is being processed or has failed,
belonging to the user who uploaded it (`intake_batch.initiated_by`) and to nobody else; a batch whose files are all at rest (their documents
wait for review, a file is still missing, they wait for the decision how an original divides, or the extraction waits for the organization's
AI setup, which may never come: nothing runs and nothing failed) is none, and a batch that only failed is one for 14 days from its latest
failure (`FAILED_LISTED_FOR`, owner decision on #872) and then leaves the list and stays on its batch page. The intake tables are private to `app_rw` (a restrictive policy refuses every read; the commands check the actor), so the
source is a database function: `intake_batch_progress(org, take)` (migration 0205, `repositories/intake_batch_repo.py`) states the
caller's newest `take` batches in one statement, per batch the number of its files in each state, the state being the `status` and `stage`
that `intake_batch_status` (the batch page) gives a file. It takes the organization and the user from the session's tenant context and raises for
another organization, returns only batches the caller uploaded and may read (the Posteingang list's own rule: a batch of a scope the
caller may no longer read is left out), and names no file, error text or document. It reads the keys the batch page's function reads and no
table scan, however many batches an organization holds (`tests/test_meldungen_intake.py` asserts the scans of a database with thousands of a
colleague's batches); the batches considered are the newest 50 of the user. Which state of a file is a Meldung (`INTAKE_FILE_STATES`, one
decision for every status and stage the database names, and `EXTRACTION_STOPS`, one for every reason the inbox's extraction stores, each with a
guard test) and how long a failure is listed are decided in the service, not in SQL (the function returns, per state of files, when a file of it
last failed: the latest `updated_at` of its failed job, `finished_at` of its delivery); the batch is in the most urgent state of its files that
count (a file at rest does not) and names the least advanced stage in it. The words of the stages and statuses are the batch page's own
table, `frontend/src/lib/intakeStages.ts`, which the batch page and the row of the Meldung both read, so that the route sends the stage as a
key (`stage`) and the badge's state word only. Isolation is tested in `tests/test_meldungen_intake.py` (the uploader alone, another user of
the organization, another organization, a scope the uploader may no longer read, a call that names another organization). The frame asks on
navigation and, while a Meldung waits or runs, every 20 seconds until a request fails or the answer has not changed for 15 minutes
([runbook](operations/inbox-review-chain.md#meldungen-of-a-batch)).

> This document covers M0 (and the preparatory data model for M1). It makes the load-bearing architecture decisions that can hardly be retrofitted later (organization isolation, GoBD immutability). It contains **no** application code and **no** migration implementation — only design, rationale, and an actionable scaffolding plan for the implementer.
>
> **Binding status:** The SDD (v0.2) and the roadmap are the source of domain truth and remain untouched. Where this document goes beyond the SDD, this is marked as an *assumption* or *open item*. Points the human must decide are marked **[DECISION]**. The associated Architecture Decision Records are in [adr/](adr/).

---

## 0. Guiding principle and scope

**Domain claim (SDD §1):** Settlement reliability — recomputable, audit-proof, immutable results. The data model carries this claim from day 1, long before the settlement engine (M3/M4) exists.

**M0 exit criterion (roadmap):** “Two organizations can be created and are guaranteed not to see any of each other's data; roles take effect.” This criterion is the yardstick for every decision in this document.

**Four project-wide invariants** (SDD §4, §6.6, §14, §16; roadmap cross-cutting concerns), anchored in the data model from M0 and finally hardened in M9:

| Invariant | Meaning | Where anchored in M0 |
| --- | --- | --- |
| **I1 Organization isolation** | No cross-organization data access, strictly enforced. | RLS + tenant context (Section 2) |
| **I2 GoBD immutability** | Approved vouchers (Belege)/settlements are never overwritten; correction = new version; checksum + audit trail. | Append-only tables, SHA-256, version chains (Section 3) |
| **I3 Chronological integrity** | Histories (ownership, rent) are never overwritten; pro rata periods remain possible. | Temporal tables with `valid_from`/`valid_to` (Section 5) |
| **I4 Monetary exactness** | Monetary amounts are exact, never floating point. | `NUMERIC(14,2)` / `NUMERIC` for shares (Section 5.1) |

A fifth axis, distinct in domain terms, is the **segregation of funds** (SDD §4, §6.3): Funds/vouchers of different mandates or homeowners' associations (WEGs) *within* an organization are never commingled. It must be distinguished from organization isolation (Section 2.6) and is implemented in M0 as model preparation, but not yet as a second RLS axis.

---

## 1. Architecture overview

### 1.1 System boundaries (M0)

`website/` contains the independent static Astro public website, with German and English routes and no application backend dependency.

```
            ┌──────────────────────────────────────────────────────────┐
            │                  Responsive web app (React/TS)            │
            │         Desktop-first, mobile-friendly (browser)          │
            └───────────────────────────┬──────────────────────────────┘
                                         │  HTTPS / JSON (API-first)
                                         ▼
   ┌───────────────────────────────────────────────────────────────────────┐
   │                          Backend (API-first)                           │
   │                                                                         │
   │  ┌───────────────┐   ┌────────────────────┐   ┌──────────────────────┐ │
   │  │ Auth /        │   │  Tenant-Context-    │   │  Domain-Services     │ │
   │  │ Session-Layer │──▶│  Middleware         │──▶│  (M0: Org, User,     │ │
   │  │ (Login, RBAC) │   │  (sets org_id in    │   │   Mandates)          │ │
   │  └───────────────┘   │   DB session GUC)   │   └──────────┬───────────┘ │
   │                      └────────────────────┘              │             │
   │                                                          ▼             │
   │  ┌──────────────────────────────────────────────────────────────────┐ │
   │  │  Persistence layer (Repository/ORM)                               │ │
   │  │  - All tenant queries run through an org-bound                    │ │
   │  │    DB connection context                                          │ │
   │  └──────────────────────────────────────────────────────────────────┘ │
   └───────────────────────────────────┬───────────────────────────────────┘
                                        │
                       ┌────────────────┴───────────────┐
                       ▼                                 ▼
        ┌──────────────────────────┐      ┌──────────────────────────────┐
        │ PostgreSQL                │      │ Object storage (vouchers)     │
        │ - Shared DB               │      │ - M0: local FS with           │
        │ - Row-Level Security      │      │   checksums                   │
        │ - org_id on every         │      │ - later: S3 with Object Lock  │
        │   tenant table            │      │   (WORM) + versioning         │
        └──────────────────────────┘      └──────────────────────────────┘
```

In M0 only the left core is relevant (auth, tenant context, org/user/mandates, RLS foundation). The PDF rendering pipeline and object storage are set up as an **infrastructure skeleton** (roadmap M0), but filled with domain content only from M2/M3. This document describes the voucher storage and snapshot concept (Section 3) completely in advance, because it is an invariant and shapes the data model — the actual voucher implementation is M2 (the in-depth GoBD voucher storage design is delivered there as a correctness-critical design step).

### 1.2 Architecture principles (from SDD §16, made concrete here)

- **API-first:** The backend API is cleanly separated from the web UI; it serves integrations (later bank import, DATEV export), not native clients.
- **Layers:** Auth → tenant context → domain service → repository → DB. Organization isolation is enforced in **two** of these layers (repository *and* DB RLS), see Section 2.
- **Settlement logic separated** from UI and PDF layout (only takes effect from M3, but the layer model sets it up from M0).
- **Immutable snapshots** for finalized settlements and approved vouchers (Section 3).
- **Cost categories as versioned system data** (relevant from M2; model preparation in Section 5.4).

### 1.3 Request correlation and error tracking

The outermost application middleware validates `X-Request-ID` against
`[A-Za-z0-9._-]{8,128}` or generates a UUID, stores it in request state and a
resettable `ContextVar`, and echoes it on all HTTP responses, including perimeter
errors and SPA/API fallback responses. Service, database and Uvicorn logs use
the same `request_id` field; worker processing uses its durable job/import ID.
Generic exceptions produce a safe JSON `detail` plus `request_id`; HTTP 5xx
exceptions retain their detail and headers and add the ID. HTTP 4xx bodies stay
unchanged. The existing API-client error message includes the header ID for 5xx.
Starlette's server-error handler restores the request context and adds the ID
header after the request middleware unwinds. Unhandled exceptions still propagate
to the server or test transport after Starlette produces the error response.

The `detail` of a refusal is a German sentence, or an object whose `message` is one, written where the refusal is raised;
there is no catalogue of texts (#643). A code without a sentence is sent only where the client words it
(`financial_inputs_incomplete`). The list of a request validation (422) stays the framework's, because the client shows its
own sentence for it, and a page that does not exist answers the framework's `Not Found` or `Method Not Allowed`.
`backend/tests/test_copy_hygiene.py` reads the refusals in the source, `backend/tests/german_answers.py` the whole body of
those the app sends to a backend test; an English one fails the test.

Explicit diagnostics use `app.diagnostics.build_bundle`: six fixed tar members with
allowlisted metadata, configuration shapes, RLS-visible numeric counts and scrubbed
structural error records. `POST /api/admin/diagnostics` requires `OWNER_ADMIN`, returns
an uncached attachment and logs a correlated INFO audit line; `GET` supplies the support
URL. A bounded transient logging handler retains no free text or LogRecord, partitions
records by the validated organization, and reads a shared per-host JSONL buffer across
web workers. The latest 500 records overall and at least the latest 50 per organization
are retained; dead workers' files are pruned on read. Multi-host aggregation is out of scope.
The API sets authenticated organization/user context for read-only app_rw counts;
the CLI aggregates RLS-visible installation counts through the same role. Counts also
use explicit organization filters alongside transaction-local RLS context. Missing
migration-read privileges yield a null head; the API never probes this table. The installer
supplies its schema head through migrator `psql` and passes Docker states/logs into
the same Python builder. API metadata omits the global organization count and config
shape, exposing only normalized deployment mode, version and tenant-facing switches.
There is no upload route,
automatic sending, stored report or new migration. The seeded-500 correlation contract
and privacy/collection limits are documented in
[DEPLOY.md](../DEPLOY.md#diagnostics-and-reporting-a-problem).

An empty tracker DSN leaves reporting disabled. When enabled, the Sentry-compatible
FastAPI/Starlette integration sends error events with the request ID and the
database-validated organization ID, never organization names. Error sampling is
independent of tracing, which remains disabled. The release is `HV_RELEASE_ID`
when supplied, otherwise the application version. Before sending, the pure
scrubber removes bodies, user identities, frame locals and source snippets,
and masks recognizable personal data, credentials and query values in messages
and breadcrumbs. The same text filter protects formatted logs; SQLAlchemy hides
bound parameters. Canonical hexadecimal UUID spans (`8-4-4-4-12`, case-insensitive)
are excluded from IBAN and phone matching so diagnostic identifiers, including
all-numeric UUIDs, remain complete. Phone matching treats excluded UUID edges as
token boundaries and retains surrounding phone-grammar separators, including
whitespace, while masking adjacent phone numbers. IBAN-shaped
candidates with spaces, hyphens or nothing between the groups are conservatively redacted even
with an invalid country, length or checksum. A candidate with dots between the groups, or glued to a
preceding word, is redacted only for a country of the SWIFT IBAN registry, with that country's length
and a valid ISO 13616 checksum, and every such candidate is tried on its own start, so a token in
front of an IBAN cannot end a mask inside it. The IBAN, address and phone masks are decided on one text
that keeps its length until they become tags, and a checked IBAN is applied on top of them at the end, so it
never changes what the phone rule sees: a phone number or date behind an IBAN is masked as before.
A phone number is read in steps of at most 65 characters; a masked number that ends before more phone
characters goes on in further steps, so a run is masked to its end whatever its length. The
`Key (...)=(...)` rule takes the same text and judges its caps (128 for the key, 512 for the value) as
main did on the text with the tags in it: a run of one mask counts as its tag, at most as its own length,
so the masks of this scrubber cannot push a detail over a cap.
The filter does not look up bank details. UUID-shaped values
in credentials or URL queries still follow the normal secret/query redaction.
Text filtering remains bounded to the first 8192 characters per string.
No person directory is loaded: names are matched heuristically,
so this is not a guarantee for arbitrary names or unrecognized free text.
Each worker entry point (`workers/error_tracking.py`) initializes the same tracker and
reports a job at most once, on its first failure, tagged with the worker name and the
durable job ID and carrying the exception type and stack without message or breadcrumbs;
failures before a job is claimed stay in the logs.
Transport tests stay offline. Configuration, hosted GlitchTip and log lookup are
documented in [DEPLOY.md](../DEPLOY.md#request-ids-and-optional-error-tracking).

### 1.4 Database refusals of user input (#642)

User input never answers 500. `app/core/database_refusal.py` classifies a `DBAPIError` that leaves a route by its
SQLSTATE and, where a rule has its own message, by the violated constraint's name read from the driver error
(`error.orig.__cause__.constraint_name`), never by message text, and answers `detail: {code, message}` with a German
message: a violated constraint of class 23 answers 409 (foreign key, unique, exclusion, restrict) or 422 (check), a
missing value (23502) answers 422, and a data exception of class 22 (too long, out of range, a date that is not one, a
value the driver cannot encode) answers 422. The answer names no field, value or table: the database text carries the
offending key values, and a 409 must not tell a caller more than a 404 would. Everything else stays as it was: a
serialization failure, a deadlock, a lock timeout (the lock middleware's), a refused definer function, a lost connection
and, deliberately, what our own trigger and definer functions raise to refuse an action from the inside, an integrity
code without a constraint name (the migrations raise 23514 and 23505 that way) and 22023. Such an error that leaves a
route means the route lacks its own translation, and it should reach the error tracker as a 500, not be answered with
a vague 422. The middleware sits inside the organization lifecycle middleware and answers only before the response has
started; its log line is a warning that carries the codes and the status, never the error text. A refusal answered
this way is not sent to the error tracker: a 4xx is not reported and the tracker turns log records into no events
(`LoggingIntegration(event_level=None)`, `app/core/error_tracking.py`). A database error of class 23 that names a
constraint (or is 23502) and one of class 22 except 22023 is therefore answered 4xx and seen only in the log, also
when it is a defect of our own SQL (a foreign-key error from a wrong deletion order, a division by zero 22012, a bad
cast of stored JSON 22P02). Errors without a constraint name and every other class still answer 500 and reach the
tracker. A rule the user can recognise gets a row
in `CONSTRAINT_REFUSALS` (ownership overlap, a second Storno of one payment); a route that wants a field or a message of
its own raises its own `HTTPException` before the database is reached (the meeting, payment value date and postal code
checks), and the mapping is the net below them. `tests/test_database_refusal.py` enumerates every class 22 and 23 code of
the driver, so a code the mapping would miss fails a test, and `tests/test_user_input_refusals.py` is the table of the
places that answered 500 before.

---

## 2. Organization isolation (I1 — the most important M0 decision)

### 2.1 Options

| Option | Description | Isolation strength | Operational complexity | Suitability for settlement/reporting |
| --- | --- | --- | --- | --- |
| **A — Shared DB, app-layer scoping** | One DB, `organization_id` on every table, filtering exclusively in application code. | Weak: a forgotten `WHERE org_id = …` immediately leaks foreign data. | Low | Good |
| **B — Shared DB + PostgreSQL Row-Level Security (RLS)** | One DB, `organization_id` on every table, **DB-enforced** RLS policies in addition to app scoping. | Strong: the DB itself rejects cross-organization access even when the app filter is missing. Defense in depth. | Medium | Good (all mandates in one DB; cross-organization reporting for the management company itself possible) |
| **C — Schema-per-tenant** | One PostgreSQL schema per organization, identical tables per schema. | Strong (physical separation per schema). | High: migrations across N schemas, connection routing, schema provisioning per new customer. | Weaker for cross-tenant views; good for “one WEG = one hard box”. |
| **D — Database/cluster-per-tenant** | A separate DB per organization. | Very strong. | Very high; disproportionate for an MVP. | Poor for aggregation; expensive. |

### 2.2 Decision: **Option B — Shared DB + RLS + mandatory `organization_id` scoping** *(Recommendation, [DECISION])*

**Rationale in the context of precisely this domain:**

1. **Defense in depth instead of single-point failure.** Organization isolation here is not only data protection but touches the *segregation of funds* (trust/third-party funds) — a leak is a serious, potentially liability-relevant error. Option A depends on the discipline of every single query; one single forgotten filter statement (or a generic report, an ad-hoc script, a future bulk endpoint) leaks foreign data. RLS makes the DB the **last, non-bypassable line of defense**: Even if the app-layer filter is missing, the DB returns only rows of the active organization. The invariant thereby becomes a *property of the storage*, not a property of the code.
2. **Lower operational load than schema-per-tenant.** A professional property management company looks after many mandates; the product serves many tenants but is not extremely data-intensive per tenant. Schema-per-tenant (C) multiplies the migration complexity by the number of tenants and requires connection routing/provisioning — effort without a proportional isolation gain over RLS.
3. **Reporting/operations of the management company itself.** The management company as an organization will eventually want its own cross-mandate evaluations (deadline monitor across all WEGs, total open items). With option B this is a simple, RLS-controlled query in the org context; with C it would be N schema joins.
4. **Migration/testability.** One schema version, one migration path. Isolation tests run against a DB with two orgs (see scaffolding plan, Section 7).

**Deliberately accepted:** RLS requires care with (a) the DB role the app connects with (must **not** have `BYPASSRLS`, must **not** be table owner/superuser), (b) reliably setting the tenant context per transaction, and (c) migrations/background jobs that run as a privileged role and deliberately bypass RLS. These points are recorded below as binding rules.

The detailed rationale and the rejected alternatives are recorded in [adr/0001-organization-isolation-rls.md](adr/0001-organization-isolation-rls.md).

### 2.3 How I1 is technically *enforced* (three levels)

The invariant must not be bypassable by accident. It is enforced at three complementary levels:

**Level 1 — DB row-level security (the non-bypassable line).**

- Every tenant-scoped table receives `organization_id UUID NOT NULL` with an FK to `organization(id)`.
- RLS is **enabled and forced** on each of these tables: `ALTER TABLE … ENABLE ROW LEVEL SECURITY; ALTER TABLE … FORCE ROW LEVEL SECURITY;` (`FORCE`, so that RLS also applies to the table owner).
- A `USING` policy for reading and a `WITH CHECK` policy for writing bind each row to the active organization, which is set as a session variable (GUC):

  ```sql
  -- Concept (implementation in M0, only the form here):
  CREATE POLICY org_isolation ON <table>
    USING      (organization_id = current_setting('app.current_org_id')::uuid)
    WITH CHECK (organization_id = current_setting('app.current_org_id')::uuid);
  ```

  The `USING` clause prevents *reading* foreign rows; the `WITH CHECK` clause prevents *writing/moving* a row into a foreign organization (e.g., an INSERT/UPDATE that tries to set a foreign `organization_id`).
- The application connects with a DB role **without** `BYPASSRLS` and **without** table ownership. Migrations and maintenance jobs use a separate, privileged role.

**Level 2 — Tenant context middleware (sets the context reliably).**

- On every authenticated request, the middleware derives the `organization_id` **exclusively from the server-side session/the validated token** — never from a client-supplied parameter, header, or body.
- Per request/transaction, `app.current_org_id` is set via `SET LOCAL` (transaction-bound) or `set_config(..., is_local => true)` **before** the first tenant query runs. `SET LOCAL` is transaction-local and is automatically reset at commit/rollback — decisive with pooled connections, so that no context “leaks through” between requests.
- **Fail-closed:** If no tenant context is set, the RLS policy returns zero rows (the GUC is empty → the comparison fails). We additionally set the GUC by default to an impossible value, so that “context forgotten” leads to “nothing visible”, never to “everything visible”.

**Level 3 — Repository/query-layer guard (early, clear errors + performance).**

- There is **no** direct table access from domain services; all tenant data access goes through a narrow repository/data-access layer that works only via the org-bound session context.
- Additionally (not instead of RLS, but for performance and meaningful errors), the repository filters explicitly on `organization_id`. RLS is the safety net; the explicit filter ensures sensible index use and makes it visible in the code that this is a tenant query.
- A **lint/review gate** (CI): tenant-scoped tables are kept in a central list; a test checks that RLS is enabled and a policy exists for each of these tables (see Section 7, migration test). This way a newly added table cannot accidentally reach production without RLS.
- Every list a repository returns has a **deterministic order**: the last sort key is unique among the rows the query returns, in practice the primary key of the listed entity appended after the business keys. Rows that tie on every other key (the same unit number, the same booking time of one transaction) come back by ascending id on every read, so a list, an export or a computation that follows list order (the spare cent that `distribute_amount` hands out) does not change between two reads of unchanged data. `backend/tests/test_repository_order_unique_last_key.py` (no database) reads every ordering (an `order_by(...)` call or `order_by=` keyword, a raw `ORDER BY`) in `backend/app/repositories/` and fails, naming file and line, for one whose last key can tie among the rows its statement returns: a key that a join repeats, or a composite key whose other column is fixed by anything but an equality in the statement's own filter, does not count; where it cannot decide, the place is listed with its reason in `EXEMPT`.

### 2.4 Why three levels instead of RLS alone

RLS alone protects against data leaks, but when the context is missing it returns zero rows “silently” — which can mask bugs. The repository guard makes such cases visible early and loudly. The middleware guarantees that the context is set reliably in the first place. Together: **RLS prevents the leak, the other two levels prevent silent malfunction.**

### 2.5 Non-tenant tables (deliberate exceptions)

A few tables are **global/system-wide** and carry no `organization_id`:

- `organization` itself (the tenant root).
- Global system master data such as the **standard chart of accounts** (`cost_category`), provided it is identical for all orgs (SDD §7 — fixed chart in phase 1). This table is readable by everyone, writable only by migrations/the system role. *(Assumption A-1, see Section 8 — the chart of accounts may be copied per org if orgs are allowed to version it.)*
- Pure auth infrastructure that is assigned to an organization (`user`, `membership`) carries `organization_id` and is therefore tenant-scoped — see Section 4.

Each exception is explicitly noted in the central table list (Section 7), so that “no `organization_id`” is always a deliberate, reviewed decision and never an oversight.

### 2.6 Distinguishing organization isolation from segregation of funds

These are **two different isolation axes**, and the distinction matters in domain terms (SDD §4):

- **Organization isolation (I1):** between *organizations*. Management company A never sees data of management company B. → In M0 strictly enforced via RLS.
- **Segregation of funds:** *within* an organization, between mandates/WEGs. Funds and vouchers of the WEG “Hauptstr. 5” are not commingled with those of the WEG “Bahnhofstr. 12” (separation of trust/third-party funds).

Segregation of funds is **not** implemented in M0 as a second RLS axis (that would be premature and would only affect accounts/payments from M6). Instead it is **prepared in the data model**: `BankAccount`, `CostEntry`, `Payment`, `SettlementRun`, etc. carry a reference to `management_mandate` or `property`, so that the separation can later be enforced and evaluated cleanly. The roadmap anchors segregation of funds fully only from M6 — the model keeps the door open from M0.

> **[DECISION] / open item:** Should segregation of funds be enforced on the DB side in the medium term as well (second RLS axis or constraint level), or is app-layer enforcement via the mandate/property assignment sufficient? Recommendation: in M0 only model preparation; decide on DB hardening with M6, when accounts/payments are real. Recorded here so that it is not forgotten.

---

## 3. GoBD immutability (I2) and interlocking with the GDPR (DSGVO) erasure obligation

> Note on depth: M0 anchors the concept in the data model. The *in-depth* GoBD voucher storage specification is planned as a separate, correctness-critical design step in M2. This section establishes the load-bearing structure so that M1/M2 can build on it.

### 3.1 What must be immutable (SDD §6.6, §14, §16)

1. **Approved vouchers** (`InvoiceDocument`: PDF and/or e-invoice XML) — no longer overwritable once approved.
2. **Finalized settlements** (`SettlementRun` and its `SettlementLine`, likewise finalized `EconomicPlan`, `AssetReport`) — as immutable snapshots, so that later master data changes do not alter old documents.
3. **Audit trail** (who/when/what) for vouchers, cost items, and approvals.

### 3.2 Building blocks of immutability

**(a) Append-only instead of overwriting.**

- Vouchers and snapshots are **never** changed in content via `UPDATE`. A correction creates a **new version** referencing the original (`supersedes_id` → previous version; the original is marked `superseded` but remains). This yields a gapless version chain.
- Status transitions (e.g., `draft_extracted → needs_review → confirmed → rejected`, SDD §9) are allowed as long as the *finalized* content remains untouched. From `confirmed`/locking onward, the content-bearing part is frozen.

**(b) Integrity via SHA-256.**

- When a voucher is locked, a **SHA-256 hash** is computed over the file content (PDF bytes or XML bytes) and stored in `invoice_document.content_sha256`.
- The physical content lives in object storage (M0: local FS with checksums; later S3 with Object Lock/WORM + versioning, SDD §16). The DB holds metadata, hash, and storage location/version.
- For **snapshots** (settlements), the serialized snapshot payload (canonical JSON representation of all computed values) is also hashed (`settlement_run.snapshot_sha256`), so that subsequent manipulation is detectable.

**(c) Versioning with reference to the original.**

- Version chain via `version` (running) + `supersedes_id` (FK to the predecessor) + status `active`/`superseded`. Per logical voucher, exactly one `active` version is defined at any point in time.

**(d) Audit trail (append-only event log).**

- A central, append-only table `audit_event` logs security- and settlement-relevant operations: `actor_user_id`, `organization_id`, `entity_type`, `entity_id`, `action` (e.g., `document.released`, `settlement.finalized`, `user.role_changed`), `occurred_at`, `payload_diff` (JSON), optionally `prev_event_hash` for chained integrity protection (hash chain — prevents unnoticed deletion of individual audit rows).
- `audit_event` is tenant-scoped (carries `organization_id`, RLS active) and is written **via INSERT only**; no UPDATE/DELETE in normal operation (secured by missing grants and a CI test).

**(e) Enforcement against accidental mutation.**

- Immutability is secured not just by convention but close to the DB: For finalized/locked rows, a **BEFORE UPDATE/DELETE trigger** (or revoked UPDATE/DELETE grants on the relevant tables for the app role) prevents any mutation of the content-bearing columns. The concrete mechanism (trigger vs. grants vs. a separate “frozen” table) will be finally chosen in the M2 GoBD design; M0 provides the columns and status fields for it.

The [frozen ID guard](../backend/tests/test_frozen_row_ids.py) classifies enabled public user
UPDATE triggers and checks the `app_rw` ID privilege for tables that freeze records or approval evidence.
It probes confirmed costs, finalized settlement runs and finalized economic plans without dependent
rows so their own immutability triggers must refuse the ID change (#920).
The declaration probes cover an unreferenced applied import and source links in both published
and classified states. The catalog also verifies that `organization_deletion` has no `id` column.

### 3.3 Retention (8 years) vs. GDPR erasure obligation — the area of tension

SDD §6.6/§15 and §17 demand both: **at least 8 years of audit-proof voucher retention** (BEG IV from 2025) *and* GDPR-compliant erasure/access capability, “without violating audit-proof retention”. This can only be resolved if **voucher substance** and **personal master data** are cleanly separated.

**Concept (M0 lays the structure, M9 hardens it):**

1. **Separation of voucher and person.** A voucher (`InvoiceDocument`, accounting voucher, finalized settlement) must be retained for 8 years as tax-relevant evidence — *unchanged in content*. Personal master data (`Person`, contact data, bank data) lives in separate entities and is referenced, not copied into the voucher, as far as is defensible in domain terms. *(Limit: An invoice/settlement naturally contains the addressee's name/address — this part is a component of the retention-bound voucher and is **not** deleted, but falls under statutory retention as the legal basis against the erasure claim.)*
2. **Crypto-erasure / anonymization instead of hard delete.** Upon an erasure request, personal data that is *not* part of a retention-bound voucher is deleted or anonymized; retention-bound vouchers remain unchanged, but are **blocked** against further processing (restriction of processing instead of erasure — the GDPR permits retention under a statutory retention obligation and then provides for restriction of processing).
3. **Erasure/blocking status in the model.** `Person` (and related master data) receive the fields `deletion_requested_at`, `processing_restricted` (bool), `anonymized_at` from M0. This anchors the concept in the model from day 1; the actual erasure/anonymization mechanics come in M9.
4. **Retention anchor.** Vouchers/snapshots receive a `retention_until` field (computed from the relevant date + 8 years — *which date exactly is relevant is an open item, see below*), so that the erasure process can automatically check what may be deleted and what must remain blocked.

> **[DECISION] / SDD §18 (level of detail of the erasure/anonymization concept):** This area of tension is explicitly marked as open in SDD §18. **It does not block M0/M1** (the fields are provided, the mechanics come in M9), but must be clarified in domain terms before M9, ideally with a tax advisor/data protection officer:
> - Which date starts the 8-year period per voucher type (invoice date, end of the fiscal year, locking date)?
> - Which personal fields count as “voucher component” (retention-bound) vs. “pure master data” (erasable)?
> - Anonymization vs. blocking: technical design (e.g., pseudonymization of the master data while preserving the voucher reference).
>
> **No self-certification:** This design makes retention transparent and auditable; whether it is court-/audit-proof in an individual case must be signed off in domain terms (tax advisor/specialist attorney).

---

## 4. Auth & roles

### 4.1 Entities

- **`Organization`** — organization/isolation root (SDD §4). Carries no `organization_id` (it *is* the tenant).
- **`User`** — a login account. **Assumption A-2:** In phase 1, a user belongs to **exactly one** organization (`user.organization_id`). This considerably simplifies tenant context and RLS. *(If a vendor account is later to serve several management companies, an n:m `Membership` would be needed — deliberately out of scope for M0, see open item below.)*
- **`Membership` / role assignment** — links `User` with `Organization` and a **role**. With A-2 (one user = one org), the role could also hang directly on the user; I nevertheless model it as a separate assignment (`membership`) so as not to block the later n:m extension. *(Design proposal, not strictly required.)*
- **`Role`** — fixed enumeration, **not** freely configurable (SDD §4): `OWNER_ADMIN` (business owner/admin), `CLERK` (case worker), `READ_ONLY` (read-only). As an enum/fixed master data, not as an editable table with individual permissions (SDD §3 non-goal: no fine-grained permission system).
- **`ManagementMandate`** — business engagement *within* an organization (SDD §4), with type (`WEG`, `MIET`, `SEV` — Sondereigentumsverwaltung, individual unit management) and term (`start_date`, `end_date`). Carries `organization_id` (tenant-scoped). Links the management company to a managed context and is the anchor for the later segregation of funds.

### 4.2 Role matrix (from SDD §4, made concrete for M0)

| Action (M0-relevant) | OWNER_ADMIN | CLERK | READ_ONLY |
| --- | --- | --- | --- |
| Organization settings, user/role management | ✔ | ✗ | ✗ |
| Create/change mandates | ✔ | (read) | (read) |
| Operational capture/settlement/voucher approval (from M2+) | ✔ | ✔ | ✗ |
| Read all org data | ✔ | ✔ | ✔ |

(`✗` = no access; READ_ONLY is strictly read-only, e.g., for an advisory board/auditor/deputy.)

Role enforcement takes place in the authorization layer (policy check per endpoint). It is **orthogonal to organization isolation**: RLS ensures *which* organization is visible; RBAC ensures *what* a user may do within their organization. Both take effect independently.

### 4.3 Login/session approach *(Recommendation, [DECISION])*

- **Session model:** Server-side sessions with HTTP-only, Secure, SameSite cookies (no token accessible to JS → XSS hardening). Alternatively short-lived JWT access tokens + refresh; for an administrative back office with a browser UI, the **server session is the more robust default** (simple logout/invalidation, no token-leak surface).
- **Password hashing:** Argon2id (or bcrypt as a fallback), never plaintext, never reversible.
- **Tenant binding:** The user's `organization_id` lives in the server-side session and is the *only* source for the tenant context (Section 2.3, Level 2). No org switch via request parameter.
- **MFA:** not mandatory for M0; note as a hardening option for M9 (back office with personal + financially relevant data).

**Sign-out (revision 0215, issue #741):** the session cookie is a signed token
(`uid`, `oid`, the user's `session_version` when it is not 0, and a random token
id `jti` of 128 bits). `POST /api/auth/logout` ends exactly the presented session
on the server and then clears the cookie. It verifies the cookie and records the
SHA-256 digest of the token id, never the token, in the tenant table
`session_revocation` (`organization_id`, `user_id`, `token_digest`, `expires_at`;
primary key `(organization_id, token_digest)`, composite key to the user, RLS,
lifecycle guard). The revocation is in the database (design rule 3), so it survives
a restart and holds for every application process. A cookie that names no session
(missing, malformed, signed with another secret, future-dated or older than the 30-day
ceiling) and a second sign-out of the same session answer 204 as well; if the
revocation cannot be written the answer
is an error and the cookie stays, so the user is never told that a session ended
that did not. `get_current_user` reads "revoked?" in the statement that already
reads the deletion state and the confirmed factor, a lookup by the table's primary
key: one index probe per authenticated request, no extra round trip, nothing held in
memory. A revoked token is answered 401 exactly like an unknown one, on every route.
The user's `session_version` is deliberately not used: advancing it would end every
session of the user (a second browser stays signed in after one signs out) and would
reset what password change, deactivation and the cooling-off rules read it for.
A revocation matters until its token could verify, and that is not the token's
age under today's `session_max_age_seconds` (7200 s by default): the token carries
no expiry of its own, it verifies while its age is within the maximum age in force
*at the request*, so an operator who raises the maximum age (7200 to 86400) would
revive every revoked token whose row was already gone. Issue #976 therefore fixes a
ceiling, `SESSION_MAX_AGE_CEILING_SECONDS` (30 days, `core/config.py`): the setting
is refused above it at start-up. Issue #1365 uses two verification windows:
`read_session_token` and `decode_session_token` verify tokens for authentication
from issue through the configured maximum age, while `read_session_token_for_sign_out`
verifies tokens from issue through the ceiling. Both windows include their upper
boundary and require the same signature and claims. A sign-out can therefore revoke
a session even during a temporary reduction of the configured maximum age.
`expires_at` is the token's issue plus the ceiling plus a fixed five-minute clock
margin (`REVOCATION_RETENTION`, `core/security.py`), whatever maximum age was in force
at the sign-out. The database keeps a sign-out for that long: one row of about 100 bytes, so an
organization with a thousand sign-outs a day holds about 30,000 rows. The cleanup
is not part of the sign-out's transaction (the lifecycle guard trigger fires once
per deleted row: 3.3 s for 100,000 expired rows). After the sign-out has committed
and the answer is sent, a background task of its own deletes one bounded batch of
the organization's finished rows in a second transaction (`purge_expired_revocations`
in `core/auth_db.py`; `lock_timeout` 100 ms, `statement_timeout` 1 s): at most
`REVOCATION_PURGE_BATCH` (500) rows, oldest first by the expiry index, a few tens of
milliseconds at the trigger's cost. The task survives three failures: a refused
statement (`DBAPIError`), the pool's `sqlalchemy.exc.TimeoutError` (no connection free
in time) and an `OSError` (the connection cannot be made). Each ends it with one warning
line, `Session revocation cleanup failed organization_id=<id> error=<module.Type>` (the
type with its module, for example `sqlalchemy.exc.TimeoutError`), and never touches the
sign-out or leaves an ASGI exception behind; the next sign-out of the organization tries
again. Any other exception is not swallowed: a defect, and also the server's refusal of
a new connection (`asyncpg` `TooManyConnectionsError`, `CannotConnectNowError`), which
the driver raises as none of the three types.
A row is finished when its own `expires_at` has passed (the delete policy lets the
runtime role remove expired rows only, so no request path can sign a revoked token
back in) and a full retention has passed since it was recorded (`created_at`; a
token is issued before it is signed out, and this also covers a row written before
the retention was prolonged, whose own expiry is the old, shorter one). A sign-out
adds one row and removes up to 500, so the backlog of an organization that signs out
at all shrinks; a dormant organization keeps its rows until its next sign-out or its
erasure. A sign-out with 100,000 expired rows answers within a second
(`test_a_sign_out_with_one_hundred_thousand_expired_rows_stays_within_its_bound`).
No worker or timer is added: the `app_worker` role has no grant on this table.
`downgrade()` of 0215 refuses while any revocation is live, so it refuses for up to
30 days after a sign-out. Tokens
issued before the revision carry no token id: nobody is signed out by the upgrade,
they stay valid until they expire (at most `session_max_age_seconds`, 7200 s by
default) and are identified by the digest of their signed part (payload and
timestamp). The signature is decoded leniently, so one token has several cookie
texts that verify (extra `=` padding, the other values of the signature's last
character); the signed part is the same for all of them, so a sign-out revokes
them as well and a second sign-out with another text adds no row. While the
organization is in the cooling-off period of its deletion the lifecycle guard lets
the writes of this table pass (signing out stays possible and is recorded); after
the erasure nothing is written, because the sessions of an erased organization are
unusable, and the retention catalog erases the rows with the organization. The
table is credential infrastructure like the second-factor tables: it is on the
exclusion list of `inventory()` in `organization_export_service.py`, so the
organization export never carries it, and the import admission ignores its rows
(everyone who ever signed out has one).

**Second factor (revision 0188, issue #208):** staff accounts can enrol a TOTP
authenticator (RFC 6238, 30-second step, 6 digits, tolerance one step each way,
per-step replay protection). The secret is stored Fernet-encrypted like the AI
key with its own domain string; ten one-time recovery codes are shown once and
stored only as keyed hashes. Login is two-step: a correct password of an
enrolled account answers with a short-lived signed pending token, and
`POST /api/auth/login/second-factor` accepts either the TOTP code or a recovery
code (exactly once, answering how many remain). A wrong answer counts toward the
same throttle lockout as a wrong password and is refused with the same generic
message. An OWNER_ADMIN resets another user's factor through
`/api/users/{id}/reset-second-factor`; the action is audited, and in hosted mode
a transaction-local GUC names the reset account to the 0138 trigger so exactly
that user's `session_version` advances and the target's sessions end. A sole
administrator who lost the device and the recovery codes is reset by the operator
on the host: `python -m app.admin_cli reset-second-factor --email ADDRESS --reason TEXT`
(issue #657) runs as the migrator, because the definer function accepts only the
interactive `app_rw` runtime; it deletes the factor and the recovery codes, advances
the account's `session_version` through the same GUC, and writes one
`OPERATOR_RESET_SECOND_FACTOR` audit event without an actor, carrying the stated
reason (see [operator guidance](../DEPLOY.md#second-factor-reset-by-the-operator)).
Hosted mode (owner decision, 5 Nov 2026) makes the factor mandatory for every staff
role: `get_current_user` derives the enrolment obligation from the database
(the confirmed factor, read in the same statement as the deletion state, so no
cookie issuer can hand out an unrestricted hosted session) and lets an
unenrolled account reach only the second-factor enrolment routes,
`/api/auth/session` and logout; `/api/auth/session` reports the restriction, so
a browser reload returns to the wizard. While the organization is in the
seven-day cooling-off period of its deletion (read-only, see Organization
transfer and erasure), enrolment and sign-in stay possible and nothing else
does (revision 0189, issue #659): the cooling-off gate reads the same path
list, and the database lifecycle guard lets exactly the writes of enrolment,
its confirmation and sign-in through while the deletion is in `cooling_off`:
INSERT and UPDATE on `user_second_factor` (secret, confirmation,
`last_totp_step`) and INSERT, UPDATE and DELETE on `user_recovery_code` (the
new set, `used_at`, the old set replaced at confirmation). A DELETE on
`user_second_factor`, the factor reset, stays refused. An account whose factor
was reset can therefore enrol and then cancel the deletion, which hosted mode
only allows with a confirmed factor, and an account with a factor can sign in
with a code or a recovery code. Every other write stays refused, and after
the erasure nothing is writable. Self-hosted mode keeps the factor optional. The tenant tables `user_second_factor` and `user_recovery_code`
carry RLS (a row belongs to its user; an OWNER_ADMIN has no read access to a colleague's factor, and a DELETE policy alone would not let the admin remove it, because a DELETE with a WHERE clause also needs a SELECT policy to see the rows, which is documented PostgreSQL behaviour. The audited admin reset therefore runs through the `reset_second_factor` definer function: it requires the interactive `app_rw` session, re-verifies the active OWNER_ADMIN actor and the target's organization, accepts a deactivated target, and removes the factor and the recovery codes in one transaction), bind
`(organization_id,user_id)` to the user like 0145, and are erased with the
organization.
- **Audit:** login, logout, failed logins, role changes → `audit_event`.

**First-run bootstrap (accepted source revision 0141):** in self-hosted mode, `GET /api/setup` reports
whether there are no organizations. In hosted mode it always reports no setup;
see [Deployment modes](#deployment-modes). `POST /api/setup` is unauthenticated but requires
the one-time installer token in its JSON body. A `SECURITY DEFINER`
`setup_first_organization(token text, org_name text, admin_email text,
admin_name text, password_hash text) RETURNS uuid` locks `organization`,
checks global emptiness, compares every byte of the SHA-256 token hash, and
rejects missing, consumed or 24-hour-old tokens with one generic error. It uses
`search_path=pg_catalog,pg_temp` and `row_security=off`; only `app_rw` receives
EXECUTE, with no PUBLIC grant. Direct organization INSERT is revoked from
`app_rw`. The private global singleton `setup_token` table grants no runtime
read/write access. The function creates organization, Argon2-hashed admin and
OWNER_ADMIN membership atomically and consumes the token. Hashing stays in
the app. The migrator CLI shares an invoker-only creation function, retains
its canonical-email duplicate check and invalidates pending tokens.

`self-host.sh start` checks the migrated DB and rotates an unused token under
the same organization lock, printing plaintext once to the terminal only after
readiness. The token never enters a URL/config/application log. Setup returns
the existing signed HttpOnly session cookie on 201; a closed setup returns the
unknown-route 404 for every non-GET method, token failures 403, validation failures
422. Request validation trims the token and organization/admin names and rejects
control characters in those fields before database writes. SQL parameter hiding
applies only to caught setup errors, leaving other routes' diagnostics unchanged.
The router sends an unclaimed installation to the German setup form, then reloads the dashboard
from the cookie; a closed setup URL redirects to login. A failed initial setup
status request is logged to the console and leaves login and signed-in routes
available; a later successful app load still detects an unclaimed installation.
Hosted signup is described below; login uses the application limiter below. Rollback-only tests provision an empty synthetic database without
changing the shared fixtures permanently; real portable-stack acceptance remains
pending.

**Hosted signup (accepted source revision 0144):** `POST /api/signup` accepts organization, admin
name, normalized email, password and hidden `website`. Signup and `/api/signup/resend`
return the same generic 202 for fresh, existing, unknown, cooldown and throttled
requests. The honeypot silently returns that response without side effects.
Existing identities, including inactive and ambiguous legacy accounts, get no mail.
Argon2 hashing runs outside database transactions.

`signup_request` is global pending identity state, with no tenant yet. It stores
names, normalized email, a non-null password hash, timestamps and a SHA-256 token
digest. It has no confirmed state: successful confirmation deletes the row.
Runtime roles have no direct SELECT/INSERT/UPDATE/DELETE privileges. All runtime
access uses owner-owned SECURITY DEFINER functions with
`search_path=pg_catalog,pg_temp`, `row_security=off` and EXECUTE granted only to
`app_rw` (plus the owner); tests guard ownership, settings and exact ACLs.

`request_signup(email, org_name, admin_name, password_hash) RETURNS text` generates
the token inside PostgreSQL and returns it once for mail submission. pgcrypto is
absent; two `gen_random_uuid()` values supply **244 random bits** (122 each),
encoded as 64 hexadecimal characters. Callers cannot choose a token digest.
`resend_signup(email) RETURNS text` enforces the shared ten-minute send cooldown
and rotates the token without extending the original 24-hour request expiry. A live pending request keeps
its first password hash and names even when a third party resubmits it; only an
expired request can be replaced. Signup always creates a separate organization,
including when its display name matches an existing tenant.

`signup_confirmation(token)` returns only the token-bound, unexpired email/hash
snapshot needed for Argon2 verification outside a transaction.
`provision_organization(token, password_hash) RETURNS uuid` revalidates that exact
snapshot under the organization and request locks, checks token digest, expiry
and existing identity, then calls the owner-only bootstrap overload with
`reuse_existing=false`. It atomically creates organization, active user and
OWNER_ADMIN membership and deletes the pending row. Request, resend, snapshot,
cleanup and provisioning refuse access whenever `app.current_org_id` is set, so
an injected authenticated tenant session cannot provision. Runtime organization
INSERT remains forbidden; the four-argument CLI/setup bootstrap keeps its reuse
semantics and owner-only invoker ACL.

Confirmation returns 201 and the normal session cookie. Invalid, expired, consumed,
changed-proof and throttled confirmations return the same generic 403. A mistyped
password for a live admitted token returns a retryable 422; the browser retains
the token in session storage and clears it only on 403 or success. Failed confirms
remain counted; success calls the shared limiter's `reset()` to refund admission.
Downgrade refuses retained signup requests and otherwise removes the new objects
exactly. The released 0142 auth-throttle migration remains unchanged.

Hosted sign-up additionally records a versioned assent (issue #633, owner decision
Q14 on #26). The current version identifiers of the terms and the AV-Vertrag are
documented constants in `app/core/legal_documents.py` and are served publicly by
`GET /api/meta` as `legal_documents`; the sign-up page links to exactly those
versions and submits them. `POST /api/signup` refuses a request whose versions
differ from the constants with a structured 422 (`code: legal_assent_refused`)
before any pending state or mail; resend requests stay email-only. The accepted
versions are stored on `signup_request`; the definer
`request_signup_assented(email, org_name, admin_name, password_hash, terms_version, av_version)`
stores them (0144's `request_signup` stays byte-identical as a rehearsed accepted
source). Revision 0185's trigger `record_signup_assent` fires on the provisioning
DELETE of `signup_request` and writes two `legal_document_assent` rows — document
kind TERMS/AV, version, database time and the administrator — in the same
transaction. Since revision 0213 (issue #744) provisioning names its delete:
`provision_organization` sets the transaction-local setting
`app.signup_provisioning` to `<request id>:<organization id>` right before the
DELETE and clears it right after, and the trigger records assent only when the
setting names the request being deleted, for the user with the request's
normalized address in the named organization (it refuses the provisioning if
that user is missing). Every other delete — the expiry cleanup, rehearsals —
records nothing, even when a user with the same address was created meanwhile;
the runtime roles can set the setting but cannot learn a request id. The table is
tenant-scoped (RLS read-only for the runtime, composite user key, lifecycle
guard), classified as retained contract-conclusion evidence by the retention
catalog and excluded from import admission. `GET /api/organizations/legal-assents` (OWNER_ADMIN only) returns the latest
assent per document with time and display name for the settings page, and the
organization export includes the table. An import never restores assent rows:
they are evidence this installation collected at its own sign-up, and an
archive must not be able to plant them; an archive carrying them still imports
with 200 and the rows are skipped (docs/operations/organization-export.md).
The table stays writable only by the sign-up provisioning trigger, and the
runtime role keeps no EXECUTE on the legacy four-argument `request_signup`,
which nothing calls any more (0144's own upgrade re-grants it, so the release
rehearsal lifts the grant around the roundtrip like the 0183 grant). The
`legal_documents` metadata is returned only in hosted mode, the only mode whose
sign-up page reads it. The sub-processor
notice (30 days ahead, 21-day objection from receipt, Q14) is the operator command
`python -m app.operator_notice subprocessor-notice --notice-id … --subprocessor …
--effective-date … [--dry-run]`: it sends the existing `operator_notice` template
to every organization's OWNER_ADMINs and writes one audit event per notified recipient
(notice id, sub-processor, recipient, effective date, objection deadline); a second run
for the same notice id sends nothing to a recipient that has an event. The periods count
from the Berlin day (`booking_date`, #749) read per recipient right before the notice is
handed to the mail transport: the objection deadline in the mail and in the event is that
day plus 21 days, and the effective date must be at least 30 days after that day. The
command refuses an effective date that is already too close when it starts. When midnight
passes during a run and the effective date is then too close for the recipients still
unsent, none of them is sent a shortened notice; each is listed as not delivered (exit
code 1, no event). When the Berlin day has changed once the transport has returned, that
notice is not recorded either and the recipient is listed the same way; the mail may have
arrived with dates one day short, and the rerun's notice replaces it. The operator reruns
the same notice id, with a later `--effective-date` when the old one is now less than 30
days away; the rerun skips everyone already notified, who keep the effective date and
deadline of their own notice, and sends the rest with the dates of its own send day.

Mail uses the shared SMTP transport after the HTTP response body. Hosted startup
requires SMTP and a valid `HV_PUBLIC_HOST`, also when `HV_LOCAL_LINK_PORT` is set;
signup stays hosted and HTTPS only, and confirmation links never derive their origin
from request headers. The public routing hostname
also configures deployment routing; no second public URL setting is introduced.
Failed mail submission retains pending state and the generic response. The
`self_service_signup.feature` journey submits over real SMTP to the digest-pinned
Mailpit service in the test compose and each isolated CI backend shard and hosted scenario job. A shared BDD fixture clears
the inbox, reads messages over Mailpit's HTTP API, and checks recipient, sender,
subject and the confirmation link's token before confirming with that emailed token.
An unavailable Mailpit API fails acceptance; FakeSMTP remains in unit tests.
See [test setup](../features/README.md#running).

Every 100th signup per worker schedules one separate transaction after the response
to delete at most 100 requests expired for more than seven days, using
`FOR UPDATE SKIP LOCKED`. That web-path cleanup stays best effort; independently,
the always-deployed hosted declaration worker calls the same bounded definer at
most once every 60 seconds per worker process (issue #634), only when the
deployment policy enables sign-up (hosted mode). The worker session is
fail-closed with the nil-organization context, so the call clears
`app.current_org_id` locally for this one deliberate global statement; revision
0187 grants `app_worker` EXECUTE on `cleanup_signup_requests()` only, stating
the authorization independent of role inheritance. The call carries the same
bounds as the web path (`lock_timeout` 100 ms, `statement_timeout` 1 s); a
failure logs one bounded line without addresses, advances the cadence too (so a
persistent failure logs at most once per interval) and never stops the import
loop. Eligibility is
unchanged (24-hour token validity plus seven days): token validity is never
reported as physical erasure and no deletion on a specific day is promised, but
a quiet hosted instance no longer retains never-confirmed addresses
indefinitely. Confirmed requests are deleted immediately, so removing an
organization and its users allows the address to register again. Replaying a
used token finds no row and receives the same generic refusal.

Submit, resend and confirm use separate scopes: `signup`, `signup_resend` and
`signup_confirm`. Submit/resend count only their scoped IP buckets for flood
protection; they never record email failures. Only failed confirmations count
toward the confirm IP/email buckets; successful confirmation does not increment
them. Failures commit their counter state before returning. A filled honeypot on
submit or resend returns before writes or mail; confirm has no honeypot.
Every signup API method in selfhost returns the same 404 as an unknown route,
before parsing or DB access. Hosted non-POST methods give 405. Signup routes are
organization-free sweep exemptions with explicit reasons; the hosted isolation
scenario verifies an existing signed-in tenant is unchanged by signup. The
confirmation page saves the token in tab-local `sessionStorage` before removing
it from the URL, so reloads retain it. It clears the token after success or a 403,
keeps it on retryable errors, never stores the password, and posts only on explicit
submit. StrictMode never submits twice. Server-side query stripping protects
the default Uvicorn access log; upstream proxies must redact query strings too.
GET requests never provision a tenant.

**Mailbox password recovery (accepted source revision 0145):** Both deployment modes expose
`POST /api/auth/password-reset` with `{email, website}`. It returns the generic
202 conditional receipt for known, unknown, locked and mail-unavailable addresses.
A filled honeypot returns the same receipt before side effects. Other requests
perform equivalent Argon2 dummy hashing and mail construction outside transactions;
only active, unambiguous principals get mail, submitted after the response body.
SMTP and a link origin from the configuration are required (`mail_service.public_origin`, never request
headers): `https://<HV_PUBLIC_HOST>` for a valid routing hostname; with an empty or unset one, in selfhost mode only,
`http://127.0.0.1:<HV_LOCAL_LINK_PORT>`. The portable installer sets both without an operator key: Compose passes
`VERWALINO_PUBLIC_HOST` (the domain in HTTPS and proxy modes, empty in local mode, derived by `scripts/self-host.sh`) as
`HV_PUBLIC_HOST` and the published loopback port as `HV_LOCAL_LINK_PORT`. An invalid `HV_PUBLIC_HOST` is refused, not
replaced by the port, and hosted mode never uses the port. The same origin serves invitation links. The public
metadata boolean
`mail_available` exposes only configuration usability; login hides the recovery link
without it. Missing configuration logs one WARNING per process, with no addresses.
No SMTP probe or tenant data is exposed.

The global `password_reset_request` table holds user/organization ids, a unique
32-byte SHA-256 digest, creation/one-hour expiry and nullable use time. Recovery
precedes tenant selection. Runtime roles (including the inheriting worker) have
no direct SELECT/DML privileges; a composite foreign key binds each request to
the user's organization. `issue_password_reset(text) RETURNS text` finds exactly
one addressable account through `app_auth_lookup`: an active user with a matching
organization/user membership and a login-supported role (`OWNER_ADMIN`, `CLERK`,
`READ_ONLY`), unique by normalized email. Login, issuance and confirmation all use
this lookup. Issuance generates the plaintext token inside
PostgreSQL: 256 bits from pgcrypto's `gen_random_bytes(32)` when installed,
otherwise two concatenated UUIDs with 244 random bits (selected at migration time). It consumes earlier pending
links and stores only the digest. The plaintext is returned for mail construction.

Issuance and `reset_password_with_token(text,text) RETURNS text` are narrow
SECURITY DEFINER functions with `search_path=pg_catalog,pg_temp`, `row_security=off`
and EXECUTE only for `app_rw`. Both refuse a non-empty `app.current_org_id` before
reading reset state, so an authenticated tenant session cannot issue or confirm
recovery capabilities. They acquire the T57 tenant ACL, user row, then reset rows
in that order. Confirmation compares all 32 digest bytes, checks expiry/use/active
membership and atomically replaces the password hash. The existing T57 trigger
advances `session_version`; an associated definer AFTER trigger consumes pending
links on every password change or deactivation, including self-service and admin
changes. The original T57 invoker function remains unchanged. Confirmation restores
the empty tenant setting, returns the confirmed email solely for the notification,
and raises a generic SQL refusal only for expected invalid-token/account conditions.
Unexpected database failures propagate as 500 responses, preserving the token for retry.
Downgrade restores the preceding login lookup body verbatim.
Downgrade refuses any retained reset state; an empty downgrade removes all new
objects exactly (operator procedure in [DEPLOY.md](../DEPLOY.md)).

`POST /api/auth/password-reset/confirm` validates body shape and the existing
12–128 Unicode-code-point password policy before token lookup. Invalid bodies
return German 422 feedback and do not consume tokens or confirmation-limiter
failures. Malformed request addresses also return a German format-only 422.
Valid bodies return 204 without login/cookie, or the same German 403 for every
token refusal. Each valid confirmation hashes once outside transactions, including
absent, used and locked tokens. No email is accepted. The confirmation limiter
keys failures by SHA-256(token), removing the privileged user pre-lookup; distinct
opaque tokens remain bounded by the shared IP request budget. Scope
`password_reset` counts IP requests; `password_reset_confirm` counts well-formed
IP requests and failed token confirmations. Separate `password_reset_recipient`
uses the normalized email hash and counts only issued mails. Partial counts
expire only after a full quiet hour; the third mail locks for an hour, without
extension on refusals. This conservative rolling cap prevents fixed-window bursts. A transaction advisory lock
serializes recipient admission and issuance across concurrent requests/IPs.
Counters commit before refusals. A successful reset submits a German security
notification after commit; mail failure cannot roll back the password.

Every 100th accepted reset request per process schedules a separate background
transaction. A fixed-path, runtime-only cleanup definer deletes at most 100 rows
with expiry or use time older than seven days using `SKIP LOCKED`.
Revision 0145 materializes the selected batch once before deleting it: a nested-loop
semi-join can rescan an `IN` subquery and otherwise exceed its inner limit.
The cadence is best effort; retained security state remains in PostgreSQL.
Since revision 0184 the same definer also deletes at most 100 finished user
invitations per run (accepted, revoked or expired more than seven days ago), and
each created invitation schedules this cleanup too; no worker runs it on a timer.

The recovery page reads `/passwort-zuruecksetzen?token=…`, saves the token in
sessionStorage before replacing the query and POSTs on explicit submit only.
It clears the token after success or a 403, retains it for 422/correctable and retryable failures and
never persists passwords. No GET changes the password. Server access logs strip
this query, the SPA response uses no-store/no-referrer, and upstream proxies must
redact queries too. Public reset routes are explicit isolation-sweep exemptions;
`password_reset.feature` verifies request → captured mail → reset → old session
invalid in both modes. Metadata, expiry/replay, limiter and round-trip tests guard
the boundary. Retained digests/use timestamps are bounded by background cleanup;
there is no new cleanup job.

**Login hardening (revision 0142):** `POST /api/auth/login` checks the IP and
normalized email before looking up the password. Both failure thresholds use a
fixed 15-minute window starting with the first failure. Selfhost locks after 20
IP or 10 email failures for 15 minutes. Hosted locks after 10 IP or 5 email
failures for 30 minutes; each repeated lockout doubles to a maximum of 24 hours.
Expiry starts a fresh failure window. Success deletes only the email counter
and its escalation history; IP failures survive successful logins. Attempts
during an active lockout count as failures without extending it. The Nth failure
starts the lock; the following request is refused even with a correct password.

This deliberately trades resistance to guessing for targeted denial of service:
an attacker who knows an email can lock it, repeatedly and with escalating hosted
waits. The victim cannot clear an active lockout by logging in, even with the
correct password. They must wait or ask an operator to use the migrator CLI
`python -m app.admin_cli unlock --email ADDRESS` (or `--ip ADDRESS` for an
independently locked IP); see [operator guidance](../DEPLOY.md#login-lockout-and-proxy-trust).
Escalation decays on failures based on `last_lockout_at`, independently of traffic
and cleanup: the count resets when the last lockout is strictly older than
24 hours in hosted mode or the 15-minute window in selfhost mode. Exactly at the
boundary history is retained. Each new lockout records its start time.

Unknown email, wrong password and lockout all return the identical
`401 {"detail":"Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut."}`
body and headers, without `Retry-After`
or a session cookie. The login page shows that sentence. Every attempt runs one
Argon2 verification outside database transactions. Unknown and locked identities
use the dummy hash; an active lockout still skips the principal lookup. A WARNING
records only scope, key kind, HMAC key hash and a server-generated request id
(or the request-state id if available), never raw emails or IPs.

`auth_throttle` is global because authentication precedes tenant selection. It
stores key kind, HMAC-SHA256 of `scope:normalized_key`, window start, failure
count, lockout expiry, repeated-lockout count, last lockout start and update time.
The pepper is HMAC-SHA256 of `verwalino-auth-throttle`, keyed by the existing
`HV_SESSION_SECRET`; no new setting is required. Rotating that secret clears
effective throttling state by changing every key; old rows age out through cleanup.
Email normalization reuses `normalize_email`. IPv4 uses its canonical address;
IPv4-mapped IPv6 maps to IPv4. Native IPv6 is grouped by canonical /64 network
address, preventing interface-address rotation from bypassing the IP limit.
Unparsable client addresses share the constant `invalid` key and receive the
normal authentication response. Only this table receives new runtime DML grants
(`app_rw`; existing worker membership inherits them). There is no new SECURITY
DEFINER function, organization grant or tenant bypass. Downgrade refuses to discard
retained throttle state, then removes the empty table and its indexes.

`core/rate_limit.py::check_and_record(session, scope, keys, rules)` atomically
reserves both counters with row-locked upserts in consistent key order. Admission
refuses an active lock or a reserved count above its limit, so concurrent bursts
cannot perform more real password checks than the limit. The login handler commits
reservations and the principal lookup before hashing. A second short transaction
finalizes a failure's lockout or refunds a successful reservation: the email key
and its history are cleared, and the IP reservation is decremented while previous
IP failures remain. Refusals from a locked IP also count against the email key.
The handler commits outcomes before raising an HTTP refusal.

**User creation refusals (issue #562):** `POST /api/users` answers an address that
is already a sign-in address, of the own or of any other organization, with the
same generic `409 {"detail":"Diese E-Mail-Adresse kann nicht verwendet werden."}`.
Because `uq_user_signin_email` is global, repeating that request is an oracle for
which addresses exist on the instance, so refused creations are counted twice in
`auth_throttle` (scope `user_create_refusal`, one `email` key each): per acting
administrator (derived from the administrator's user id) and per organization
(issue #974; derived from the organization of the session, never from the request),
never from the address and never shared by two organizations. Administrators of one
organization share the organization's count, so that further administrator accounts
do not multiply the bound. The 21st creation within ten minutes after 20 refusals of
either count is answered `429 {"detail":"Zu viele abgelehnte Versuche, einen Benutzer anzulegen. Bitte versuchen Sie es später erneut."}`
with `Retry-After` (seconds until the lock ends, 600 at most; the longest when both
counts refuse), whatever the address is, and creates nothing; after ten minutes the
count starts again. The numbers are the constants `USER_CREATE_REFUSAL_RULES` (per
administrator) and `USER_CREATE_ORGANIZATION_REFUSAL_RULES` (per organization, its own
constant with the same numbers: 20 refusals within ten minutes, a wait of ten
minutes) in `api/users.py`, not configuration, and identical in both deployment
modes. The handler counts on the request's own connection, under the organization's
exclusive lock that already serializes the creations of all its administrators (so
both reservations happen under that one lock), and never asks the pool for a second
connection while it holds one (with as many concurrent creations as the pool has
connections, that would leave every request waiting for the lock holder's second
connection). It reserves one count in each before the lookup and either records the
refusal in both (409 paths: the own-organization lookup and the unique index) or
refunds both reservations; a success refunds without clearing earlier refusals, so
successful creations neither count nor reset the counts. A request answered with a
429 is no refusal of a taken address: it gives back the reservation of the count that
still had room and leaves only the count that refused it, so an administrator who
keeps asking while waiting uses up neither the organization's count nor, while the
organization waits, their own. A refusal is answered, not raised, so that the request
transaction commits and keeps the counts; the answer has the body and headers the
error handler builds. The 429 never depends on the address and the 409 body is
unchanged below the bound. No migration: the table and its grants are the ones of 0142.

**Invitation refusals (issue #940):** `POST /api/users/invitations` asks
`public.signin_address_taken` across organizations and answers a taken address, of
the own or of any other organization, with the same generic `409` as the user creation
(no lookup tells the own organization apart, so the answer cannot either). Its refusals
use the mechanism above unchanged: `admit_address_attempt` reserves one count in each of
the two counts (administrator and organization, issue #974) in scope `user_create_refusal`
on the request's connection, `record_failure` keeps them on a refusal,
`refund_reservation` gives them back for a free address, and the refusal is answered, not
raised. Both routes therefore fill the same counts of the same constants
`USER_CREATE_REFUSAL_RULES` and `USER_CREATE_ORGANIZATION_REFUSAL_RULES` in both
deployment modes; the 21st attempt of either route by the administrator or by the
organization's administrators together answers `429` with `Retry-After`, worded for the
route (`USER_INVITE_WAIT` in `api/user_invitations.py` for invitations). The counts are
taken before the recipient and IP windows (scopes `user_invitation_organization`,
`user_invitation_recipient` and `user_invitation`) reserve anything:
a refusal sends no mail and must not spend those windows (the hosted IP window is 10),
and a request that fails later (an open invitation for the address, a window) is rolled
back with its reservations, so only taken addresses count. No migration.

**Sign-in address lookup (issue #1362, revision 0244):** whether an address is the sign-in address of a
user of any organization (global uniqueness, #134) is answered to a runtime role only by
`public.signin_address_taken(org, address)`. The definer function `signup_email_registered(text)`
(0144, row security off) that it wraps is no longer executable by `app_rw`, `app_worker` or `app_review`
(0183 had granted `app_rw` and with it `app_worker`); the definer functions of signup, invitation
acceptance and provisioning call it with their owner's rights. `signin_address_taken` refuses with
SQLSTATE `42501` and the one message `Current administrator required`, whatever the address, unless
`session_user` is `app_rw`, `org` is the session's `app.current_org_id` and `scope_actor_role(org)` is
`OWNER_ADMIN`; `app_review` has no EXECUTE at all. Its two callers pass the authenticated organization:
the invitation above and the organization import, which keeps an archived user's address off a live one
(`@imported.archive.invalid`). Both run in the administrator's request session, the same one for which
`organization_import_admission` answers. The downgrade drops it and gives `app_rw` the raw lookup back.

**Invitation mails per address (issue #969):** `POST /api/users/invitations` and
`POST /api/users/invitations/{id}/resend` limit the mails a recipient gets, without
telling one organization about another's invitations. Two windows of the constant
`RECIPIENT_RULES` (`api/password_reset.py`: three sends, a window and a lock of one
hour, the partial count kept until a full quiet hour) apply, in this order after the IP
window (scope `user_invitation`). (1) Scope `user_invitation_organization`, key: the
organization of the session and the normalized address, never taken from the request:
an organization may send an address its invitation and two resends within an hour, the
fourth send is answered `429` „Zu viele Einladungen für diese Adresse. Bitte versuchen
Sie es später erneut.“ (raised, so nothing of the request stays), whatever other
organizations did. What the caller is told therefore depends on its own organization
alone. (2) Scope `user_invitation_recipient`, key: the address alone, serialized across
organizations by an advisory lock on its hash: at most three invitation mails per hour
reach one address across all organizations. When this window is full the request is
answered exactly like an accepted one: the same status, body and headers (no
`Retry-After`), the invitation row is created or rotated, listed, audited and shows
`last_sent_at`, and only the mail is not submitted (a generic log line without address
or request data of the caller). The reservation is taken in a savepoint and rolled back
when it refuses, so a held-back send is no mail, leaves no count and does not prolong the
hold: the window frees one hour after the third mail, not after the last request. The
organization's own window counts every accepted send, mailed or held back. Nothing
queues the held-back mail: no worker or table sends it later, and the invitation row
holds only the hash of its token, so the administrator's „Erneut senden“ after the hour
issues a new link, which replaces the link that no one ever received, and sends it.
The administrator cannot see that a mail was held back (owner decision on #969,
2026-12-03: the mail is dropped, not delayed); the resend follows the invited person's
report that nothing arrived.
No migration: the table and its grants are the ones of 0142.

`Depends(throttled("login"))` supplies request metadata and deployment rules.
Signup uses the same reserve/hash/outcome phases under its three independent scopes,
with IP-only submit/resend accounting and failure-only confirmation accounting
(success refunds the admission reservation).
`core/honeypot.py::honeypot_response` returns `None` for a missing/empty hidden
field (default `website`, configurable per call), otherwise a success-shaped 200
with the caller's supplied body. Signup and resend return it as a 202 before side effects.

Every 100th login or signup limiter attempt per worker runs best-effort cleanup in a separate transaction
**after** the outcome commits. A single delete selects at most 1000 rows whose
`updated_at` is over one day old, using `ctid`, `LIMIT` and `FOR UPDATE SKIP LOCKED`.
Local lock and statement timeouts bound database waiting; a cleanup failure cannot
undo the login outcome. Cadence and batch size are constants in `RateLimitRules`.
Only cadence is local to the worker; security state is in PostgreSQL. The injectable
clock makes expiry and cleanup tests deterministic.
The IP comes exclusively from `request.client`: the direct peer or Uvicorn's
resolved address when `FORWARDED_ALLOW_IPS` trusts that peer. The application never
reparses `X-Forwarded-For`. The container entrypoint enables this middleware;
the portable Caddy stack supplies its private proxy subnet.

**Implemented T57 path:** Signed cookies carry user/organization and,
for a positive generation, `sv`. The runtime checks active membership and the current
DB generation on every request and again at live transaction boundaries under the
ACL lock. Additive revision 0138 increments on password change or
deactivation; reactivation does not reset it. Old cookies without `sv` are valid only
for generation zero. Old auth definer functions and RLS remain unchanged;
new, narrowly granted wrappers add the generation (since 0237 the runtime role executes only the wrappers). Admin creation/change/reset
take the exclusive ACL lock before row locks, check freshly, prevent
self-revocation and commit together with non-sensitive audit data. This is
API admin authorization, not a claimed replacement for all existing SQL RLS
responsibilities. Read-only hides domain write actions, not own
password maintenance. The downgrade refuses to lose positive generations.
The original authenticated generation is carried through all short knowledge phases
and the prior-year-plan admission, never freshly adopted there.
Revision 0139 grants the isolated review runtime exclusively execution of the
versioned session check, not of the password lookup. Unknown legacy roles
remain non-authorizing (`null` in the administration DTO, login 401).

> **[DECISION]:** Server session (recommended) vs. JWT. And: self-hosted auth vs. external identity provider (e.g., Keycloak/Authentik). For the MVP I recommend **our own lean server-session auth** (full control, no external dependency), but encapsulating the interface so that a later IdP switch remains possible.

> **Open item (out of scope M0):** Users in several organizations (n:m). Deliberately excluded in phase 1 (A-2). If groups of management companies or shared vendor accounts are needed, reassess before the milestone (M) decision.

---

## 5. Data model for M0 + M1

This section refines the SDD entities (§11/§13) with (a) tenant scoping, (b) temporal fields, (c) immutability fields. **M0 implements only the core (Organization, User, Membership, ManagementMandate) plus the migration/RLS foundation.** M1 adds master data. The remaining entities (costs, vouchers, settlement, …) are sketched here only as a *preview*, insofar as they influence M0/M1 structural decisions — they are detailed in their milestones.

### 5.1 Cross-cutting conventions (binding for **all** tables)

| Convention | Rule | Rationale |
| --- | --- | --- |
| **Primary key** | `id UUID` (default `gen_random_uuid()`), not sequential integers for domain entities. | No guessability/enumeration across org boundaries; distributable. |
| **Tenant column** | `organization_id UUID NOT NULL` (FK → `organization.id`) on **every** tenant-scoped table. Exceptions only per Section 2.5. | I1 (organization isolation). |
| **Monetary amounts (I4)** | **`NUMERIC(14,2)`** for EUR amounts — **never** `float`/`double`/`real`. Sign allowed (back payment/credit). | Exact decimal arithmetic; floating point is ruled out for money (rounding errors, not audit-proof). |
| **Shares/keys** | MEA (Miteigentumsanteil, co-ownership share) and distribution shares as **`NUMERIC`** with sufficient scale (e.g., `NUMERIC(12,6)` for shares/numerator-denominator) — stored exactly, not rounded; rounding only at the final presentation (rule comes with M3). | Settlement reliability; rounding is a deliberate, documented operation, not a side effect of floating point. |
| **Timestamps** | `created_at`, `updated_at` as `TIMESTAMPTZ` (UTC). On `settlement_run` and `cost_entry` the database sets `updated_at` on every UPDATE (0256). | Traceability, time zone safety. |
| **Booking calendar** | The booking date and the booking year of an instant are the calendar day and year in German time (`Europe/Berlin`), given by `app.engine.booking_day` (`booking_date(at)`, `booking_year(at)`; the instant is passed in). Every date default, every retention anchor and the day the erasure run compares a retention end with read it; no UTC or server-local date decides a booking year or the end of a retention period. Stored `TIMESTAMPTZ` values and rows already written are not changed (#749). The SQL that works out and compares a retention end reads it too since revision 0232 (#1209): `retention_base_until` takes the year of a retained row's `created_at` or `registered_at` as `(<stamp> AT TIME ZONE 'Europe/Berlin')::date` and, for a row without any date, the German day of today; `organization_deletion_preview` and `apply_person_privacy` compare with `(now() AT TIME ZONE 'Europe/Berlin')::date`; `organization_retention_plan` and the status of a person take their ends from `retention_base_until`. The answer of a person's privacy command (`DsgvoService._apply_privacy_command`, both the deletion request and the explicit anonymization) takes its reference day from the same transaction (`DsgvoRepository.transaction_day`), so it names the day `apply_person_privacy` decided on also across German midnight (#1363); the status preview reads `booking_date` of the moment. `backend/tests/test_booking_day_guard.py` reads every module of `backend/app/` and fails, naming file and line, for a `date.today()`; a `.date()`, `.year`, `.month` or `.day` of an instant read in UTC or stored as a timestamp (`datetime.now(...)`, a `*_at` column or attribute, `.astimezone(timezone.utc)`, a name or `datetime` parameter that holds one); a `.date()` of anything not moved to a zone first (the two bank-file parsers that read the day a document states are the one reasoned entry in `ALLOWED`); `CURRENT_DATE`, `current_timestamp::date`, `CAST(now() AS date)`, `extract(year FROM now())` or the same of a `*_at` column in SQL text; and `func.current_date()`, `func.date(...)`, `func.date_trunc(...)`, `cast(..., Date)` or `extract(...)` of a bare timestamp. The dunning notices read the reference day the same way (`DunningService`), and no due date is read from the clock: an item without a year is due on its value date ([bank and payments](operations/bank-and-payments.md#due-date-of-money-booked-without-a-year-1187)), and `backend/tests/test_dunning_no_clock_due_date.py` fails, naming file and line, for a year or a day of the clock in the dunning engine or in the services that count its items; a window that is no booking day, such as the monthly AI spend window of `organization_quota_usage` and `organization_ai_monthly_usage`, stays on UTC; `backend/tests/test_retention_german_time.py` checks the SQL functions under session time zones that bracket Berlin. | The statutory retention counts from the end of the booking year in Germany; a UTC year would end it a year early for a booking in the first hour of 1 January. |
| **Temporal validity** | History tables: `valid_from DATE NOT NULL`, `valid_to DATE NULL` (NULL = open). | I3 (chronological integrity); pro rata periods. |
| **Soft/append semantics** | No hard deletes on history- or voucher-bearing tables; status fields instead of deletion. | I2/I3 and GDPR blocking concept (Section 3.3). |
| **Money precision note** | Consistently `Decimal`/decimal type on the application side; no implicit float conversions (see stack, Section 6). | I4 throughout from storage to computation. |

### 5.2 ER overview (M0 core, bold = created in M0)

```
                         ┌────────────────────────┐
                         │ organization            │  (tenant root, NO org_id)
                         │ - id PK (UUID)           │
                         │ - name                   │
                         │ - created_at             │
                         └───────────┬──────────────┘
            ┌────────────────────────┼───────────────────────────┐
            ▼                        ▼                            ▼
 ┌───────────────────┐   ┌───────────────────────┐   ┌─────────────────────────┐
 │ user               │   │ management_mandate     │   │ (M1: property, person …) │
 │ - id PK            │   │ - id PK                │   │   all with org_id, RLS   │
 │ - organization_id  │FK │ - organization_id   FK │   └─────────────────────────┘
 │ - email (uniq/org) │   │ - mandate_type         │
 │ - password_hash    │   │   (WEG|MIET|SEV)       │
 │ - status           │   │ - start_date           │
 │ - created_at       │   │ - end_date  (NULL=open)│
 └─────────┬──────────┘   │ - created_at           │
           │              └───────────┬────────────┘
           ▼                          │ (M1: mandate ↔ property/unit relation)
 ┌───────────────────┐                ▼
 │ membership         │     ┌──────────────────────────┐
 │ - id PK            │     │ audit_event  (append-only) │
 │ - organization_id  │FK   │ - id PK                    │
 │ - user_id       FK │     │ - organization_id       FK │
 │ - role (ENUM:      │     │ - actor_user_id         FK │
 │   OWNER_ADMIN|     │     │ - entity_type / entity_id  │
 │   CLERK|READ_ONLY) │     │ - action                   │
 │ - created_at       │     │ - occurred_at              │
 └───────────────────┘     │ - payload_diff (JSONB)     │
                           │ - prev_event_hash (opt.)   │
                           └──────────────────────────┘
```

**Constraints (M0 core):**
- `user`: `UNIQUE (organization_id, email)` and a globally unique canonical sign-in address (`uq_user_signin_email` on `lower(btrim(email))`, migration 0183): one sign-in address belongs to exactly one organization, so login, password reset and signup resolve exactly one account per address. RLS active.
- `membership`: `UNIQUE (organization_id, user_id)` under A-2 (one role per user per org); FK to `user` and `organization`. RLS active.
- `management_mandate`: `CHECK (end_date IS NULL OR end_date >= start_date)`; `mandate_type` as an enum. RLS active.
- `audit_event`: INSERT grant only for the app role; RLS active; `occurred_at` set by the server.
- **RLS on `user`, `membership`, `management_mandate`, `audit_event`** enabled + `FORCE`.

### 5.3 ER overview (M1 master data — design now, implementation in M1)

```
 organization 1───* property 1───* unit
                       │             │
                       │             ├──* ownership_history   (temporal: valid_from/valid_to)
                       │             │       └─ owner_profile  (FK → person)
                       │             └──* lease_agreement      (temporal: valid_from/valid_to)
                       │                     └─ tenant_profile (FK → person)
                       │
                       ├──* bank_account        (segregation of funds; FK → mandate/property)
                       └──* meter 1───* meter_reading

 person (base master data, GDPR fields)
   ├─ owner_profile   (1:1 role as owner)
   ├─ tenant_profile  (1:1 role as tenant)
   └─ vendor          (vendor/supplier; own entity or person specialization)
```

T51 adds `/api/properties/import/template.csv`, `/preview` and `/apply`.
`MasterImportService` validates bounded UTF-8 semicolon CSV and uses the same
canonical creation functions as the individual endpoints (`master_creation_service`).
The preview checks approvals without domain/grant publication. Apply first obtains the
exclusive publication ACL, creates all properties/units/contacts in a
function-bound transaction and keeps only result IDs in the immutable,
actor/org-bound `master_import_batch` (0134, FORCE RLS). Payload digest and
request UUID prevent duplicate retries; replay re-checks all original
sources. No implicit contact profiles, lease agreements or self-approvals.

**`property`** (property, SDD §6.1): `organization_id` FK, `name`, address, **`management_type`** (`MIET`|`WEG`|`SEV`|`MISCH`), settlement period convention. RLS active.

Property detail loading maps `ApiError.status === 404` to “Objekt nicht gefunden.”
Missing and foreign-organization IDs retain identical HTTP 404 responses.
The existing German 401 notice and `String(err)` fallback for other load errors remain.

**`unit`** (unit, SDD §6.1): `organization_id`, `property_id` FK, `number`, `location`, **`area NUMERIC(10,2)`** (living/usable area), **`heated_area NUMERIC(10,2)`** (heated area), `usage_type` (Wohnung|Gewerbe|Stellplatz|Sonstige, i.e., residential|commercial|parking space|other), **`mea NUMERIC(12,6)`** (co-ownership share — exact, not float). Optional distribution peculiarities. RLS active.

Unit creation and editing accept an ungrouped decimal comma or dot for `area` and
`heated_area`, such as `75,50`. The fields store exact nonnegative values up to
`99999999.99` with at most two fractional digits. An authorized request with an
invalid area receives a field-specific 422 after the property or unit access checks.


**`person`** (SDD §6.2): `organization_id`, contact data, optional bank data. **GDPR fields (Section 3.3):** `deletion_requested_at`, `processing_restricted`, `anonymized_at`. RLS active. Owner/tenant/vendor as separate logics (SDD §6.2) — either specializations of `person` (`owner_profile`, `tenant_profile`, `vendor`) or separate tables with a person reference; **[DECISION] for M1**, proposed here as 1:1 profiles, since one person can have several roles (e.g., owner *and* also a tenant themselves).

**`ownership_history`** (SDD §6.2, §14 — *core of chronological integrity*): `organization_id`, `unit_id` FK, `owner_profile_id` FK, **`valid_from DATE NOT NULL`**, **`valid_to DATE NULL`**, **`mea_share NUMERIC(12,6)`** (this owner's share of the unit, in case of shared ownership), **`corrected_at`/`corrected_by`** (set on a row that was corrected, #668: a correction never rewrites a row, it marks it and the API inserts a replacement; calculations read only rows with `corrected_at IS NULL`). RLS active.
- **Non-overlap constraint:** Per `unit_id`, the `[valid_from, valid_to)` intervals of an ownership strand must **not overlap**. Recommended via a PostgreSQL **EXCLUDE constraint** with `daterange` and the `&&` operator (btree_gist), which includes the org and unit reference. This is the DB-side guarantee for the M1 exit criterion (“gapless and overlap-free”). Since migration 0190 the constraint is partial (`WHERE corrected_at IS NULL`), so a replacement row can coexist with the corrected row it replaces. *(The exact form — whether a single owner strand per unit or several fractional co-owners with a sum condition on the shares — is an M1 detail question; the EXCLUDE mechanism is recorded here as the means.)*

**`lease_agreement`** (SDD §6.2, §14): `organization_id`, `unit_id` FK, `tenant_profile_id` FK, **`valid_from`/`valid_to`** (lease start/end), **`base_rent NUMERIC(14,2)`** (base rent), **`advance_payment NUMERIC(14,2)`** (advance payment toward operating costs (Nebenkosten), “NK-Vorauszahlung”), optionally **`deposit NUMERIC(14,2)`** (security deposit), notes. RLS active. Same **EXCLUDE constraint** logic against overlapping rental periods per unit (with a view to vacancy: gaps are *allowed* — vacancy —, overlaps are not).

T43 adds `POST /api/leases/{id}/rent-changes/staffel` as an atomic generator
via `LeaseRentChangeService`, without additional lease fields. Live ACL,
financial and lease row locks protect the base rate from concurrent changes;
all dates/amounts are validated before the T23 inserts. Euro amounts are
rounded to cents with Decimal per step; calendar dates remain anchored to the first
increase day. Existing future history is not overwritten.
Booked payments, issued documents and final snapshots are preserved.

T44 uses the pure Decimal engine `index_rent.py` for VPI (consumer price index) ratio calculation,
cent rounding, the one-year period and the start of the month after next following the stated receipt.
Only the last base rent change determines the one-year period, not a pure operating-cost (NK) change.
Preview and adoption check the same live/source rights and lock before reading
the base rate. Adoption recalculates and compares against the preview; stale
values yield 409. The T23 write path and an additional index audit preserve
history and calculation bases, without a new schema or any claim of dispatch.

T45 adds `heizkosten.py` with immutable heating/hot-water inputs/outputs
in `engine/types.py`. Separate cost pools and explicit base-cost bases are distributed via
central largest-remainder rounding; base, consumption, reduction and
payable amounts remain separately traceable. The pure TENANT/WEG_OWNER context
prevents blanket application of the §12 tenant reduction right to WEG owners.
No ORM/schema change. T46 connects `heating_settlement.py` to the existing
BK orchestrator; `HeatingInputService` resolves, per activated confirmed cost source,
visible units/usage periods and exact meter boundaries. Physical
base quantity × days and actual consumption quantity remain separate bases; the
T45 rounding remains central. Vacancy rows keep the gross share without a §12 deduction.
`ComputeExtras.heating_inputs` stores only user intent in `snapshot_payload.extra_inputs`;
Compute/Finalize re-check freshly under the existing live/source/financial/row locks.
Frozen heating partial amounts and concrete measurement sources are added before the hash;
the PDF renderer reads them without recalculation from the database. Existing third-party statements,
general consumption metrics, RLS and immutable originals are preserved.

T47 adds `/api/mail/{dunning|settlement|invitation}/{id}` via
`DocumentMailService` and the separate SMTP transport `mail_service.py`.
The existing PDF renderers and financial/source/contact checks are reused;
with financial binding, `send` is required in addition to `export`. Live ACL/financial/source
and contact row locks protect the approval up to the SMTP call. Per request,
an organization-bound key serializes concurrent retries.
A dedicated tenant-bound transaction writes `mail_prepared` before the network call
as an append-only `AuditEvent` under the real domain-object ID; `mail_completed` follows
with `accepted`, `failed` or `unknown`. An open attempt after a process/commit failure
remains permanently recognizable; never an automatic retry or claim of delivery.
The exact PDF attachment is stored content-addressed in the existing document storage;
audit reference, hash, contact ID and message ID are preserved. The protected
history PDF endpoint additionally checks the **original** contact export approval,
even if the invitation recipient list later changes. The history
answers `{recipients, attempts, blocker}`; for an invitation whose recipients are incomplete
`blocker` is a structured reason (`owner_address_missing` with the owners to name,
`no_owner_at_meeting_date` with the property), classified by `code`, never by message text,
while the send and the PDF keep refusing with 422. No schema change,
no update of issued letters or final snapshots; TLS remains verified,
SMTP credentials exclusively from the environment and `plain` only for loopback without login.

T48 adds `/api/letters` with editable plain-text templates and immutable
`letter_document` originals (migration 0132). Only fixed placeholders are replaced;
HTML escaping happens afterwards, with no executable template engine or foreign resources.
The complete as-of-date set is checked under narrowly bounded SQL admission before the
RLS-filtered enumeration; missing source/contact export rights do
not lead to a partial circular letter. One PDF per person; end dates remain exclusive.
Live ACL/financial/property/template/contact locks and organization-bound
request IDs protect issuance and concurrent retries. Replay also checks
all original recipients, not only rows that are still visible. Text/subject,
original sources and content-addressed storage reference are preserved;
download checks current original-source/contact rights and the hash, without recalculation.
Changing a template does not change any letters. Populated tables prevent lossy
downgrade; dispatch is not part of circular letter issuance.

Issue #125 adds `app/mail`: `render_mail(context, deployment_mode=…)` returns
immutable subject, plain text and HTML, and `apply_to(EmailMessage)` attaches
the alternatives without changing sender, recipient, date or message ID.
Fifteen frozen Pydantic contexts provide one kind-to-class inventory; bounded
strings reject controls, links require HTTPS (HTTP only on loopback), and times
must be timezone-aware. Names reject MIME encoded words during context validation;
rendering checks the final subject as well. Storage warning percentages are
derived from byte counts, rounded to the nearest integer (halves up); export
copy uses the supplied deadline in German date/time format. Jinja2 uses HTML autoescape and `StrictUndefined` with
packaged, developer-only German templates and a shared website-brand layout.
Unlike T48's user-editable placeholder text, these templates are executable
developer code and are never loaded from user input or user paths. No generic
transactional sender exists on `main` yet: #111/#115 can adopt the renderer in
their signup/password senders after merge; document dispatch remains separate.
The [preview workflow](operations/mail-previews.md) needs neither DB nor SMTP.

Issue #37 reuses these tables for lease contracts and handover protocols, without a migration.
`letter_document.body` stores a JSON text snapshot of inputs and rendered content, including
original landlord source IDs for contracts and meter/reading IDs and exact values for handovers.
Landlord export/processing access is rechecked on original retrieval. The existing checksum and
immutable storage path preserve the issued PDF. Lease document routes under `/api/leases/{id}`
authorize the specific lease independently of its active dates or finalized statements.
The shared meter reading service writes protocol readings into `meter_reading`, using `period`
for their source note, and refuses a value below the preceding reading day (including same-day
values). Readings and the letter original commit together or roll back together.

T49 adds the read-only `/api/reports/datev/{sources|preview}` path and
`POST /api/reports/datev.csv`. `ReportService.property_period` shares the existing
complete property/financial-scope admission with annual reports; a dedicated repository
reads current booked payments and confirmed costs. Live ACL/financial locks,
complete source/contact export rights and a repeated export check after rendering
prevent partial datasets. The preview fingerprint binds concrete source rows and
explicit SKR03/SKR04/account configuration to the download. No mutation or
migration; global categories remain free of account mappings from other organizations.
The pure renderer uses DATEV header 700/Buchungsstapel (booking batch) 13 with 125 fields,
Decimal, UTF-8 BOM and CRLF. Only explicitly verified gross accounts without
tax automation; no invention of VAT/BU/voucher links. The result is a current
inventory export, not a differential substitute for a booking journal and not a confirmation
of an import in the target system. Corrections/re-imports must be coordinated there on the domain side.

T50 adds `/api/payments/sepa`: explicit creditor configuration per current
account and a separate `sepa_mandate` consent (not `management_mandate`), revision
0133 with FORCE RLS, canonical source checks and immutable identity.
Mandates contain only a fingerprint of the current name/IBAN instead of a
second raw-data copy; bank/contact changes and data protection blocks prevent issuance.
ACL/financial/source row locks protect the configuration and the monthly projection.
`tenant_expected_charges` supplies the existing Decimal expected amount (Soll) from rent history and
partial months. Complete financial-scope/source/contact export admission prevents
silent omission of inaccessible or unmandated tenants. The preview fingerprint
and repeated rights check bind the download; the pure XML renderer validates
locally against the unchanged EPC-CORE-pain.008.001.08 XSD (as a package resource).
No transmission service, no payment creation and no carrying forward of a
collection history from a download. Populated new tables prevent a downgrade;
the transactional round-trip test compares all previous data/security objects
and the unchanged bytes of an already issued letter.

**`bank_account`** (SDD §6.3 — segregation of funds): `organization_id`, reference to `management_mandate`/`property`, `account_type` (laufend|Rücklage|Kaution, i.e., current|maintenance reserve|security deposit), IBAN/bank master data. RLS active. *(Implementation only from M6; prepare the model anchor in M1 so that the mandate/property reference is consistent.)*

**`meter` / `meter_reading`** (SDD §6.2.1): optional property/unit meters with readings (`reading_date`, `value NUMERIC(14,4)`, `period`). RLS and explicit org filters active. Since T29, `/api/meters` offers GET/POST, `/{id}` GET/PATCH for descriptive fields and `/{id}/readings` GET/POST for readings that are preserved unchanged. Repository and API check the visible parent object, unit coherence and existing master read/prepare rights; no later re-parenting. Write operations hold live ACL/financial/row locks in this order and commit before the success response. Measured values are validated without float or rounding and output as four-decimal strings. Since T30, property and unit detail use the same `MeterPanel` with fixed context and role flag; string/BigInt arithmetic shows the difference between the last two distinct days, not yet a T31 settlement prefill. Context switches decouple late responses, write actions are locked synchronously against repeated triggering; errors retain the inputs.

### 5.4 Preview of I2-bearing entities (detail in M2/M3/M4)

Only the fields that anchor the immutability/snapshot concept in the model are listed here (full definition in the respective milestones):

- **`cost_category`** (SDD §7): fixed standard chart of accounts; **versioned system master data** (`version`, validity), global or copied per org (assumption A-1). Defaults for apportionability + distribution key.
- **`cost_entry`** (SDD §6.4): `organization_id`, `property_id`, optionally `management_mandate_id`, `cost_category_id`, supplier (`vendor`), invoice date, **service period `service_period_from`/`_to`** (SDD §14 — not just the invoice date!), **`gross_amount NUMERIC(14,2)`**, optional VAT amount/rate (`NUMERIC`), voucher number, separate distribution keys for owner/tenant settlement, apportionability, status of voucher origin/approval (`draft_extracted|needs_review|confirmed|rejected`).
- **`invoice_document`** (SDD §6.6, §13): `organization_id`, reference to `cost_entry`, `storage_uri`, **`content_sha256`**, **`version`**, **`supersedes_id`** (FK self), `status` (`active|superseded`), `released_at`, `released_by`, **`retention_until`** (retention anchor, Section 3.3).
- **`settlement_run`** (SDD §6.9, §13, §16): `organization_id`, `property_id`/`mandate`, type (operating cost statement (BK)|WEG annual settlement|economic plan (Wirtschaftsplan)|asset report (Vermögensbericht)), settlement period, `status` (`draft|finalized`), **`snapshot_payload JSONB`** (frozen calculation basis), **`snapshot_sha256`**, `finalized_at`, `finalized_by`. Immutable from `finalized` (trigger/grants, Section 3.2e).
- **`settlement_line`**: per addressee/category; belongs to the snapshot of the `settlement_run`; all amounts `NUMERIC(14,2)`.
- Audit trail (`audit_event`) — already in M0 (Section 5.2), used intensively from M2.

> This preview is **not** part of the M0 implementation. It is here so that the M0 structural decisions (UUID PKs, `organization_id`, `NUMERIC`, status/version fields, RLS table list) are consistent with the later model family and nothing has to be rebuilt in M2.

---

**`task`** (Phase 2, T41): operational, deletable tasks with title, note,
optional due date, done flag and an assignee from the same organization.
Property/unit/lease references are optional and are derived coherently.
FORCE RLS checks the live role as well as old and new parent rights; a dedicated
invoker adapter and fixed function search paths prevent permission shortcuts and
temporary parent-table shadowing. Write paths hold ACL before row locks
and commit before the success response. Global tasks are not a financial-scope case;
existing tasks remain editable if the assignee is later deactivated.

The task UI adopts property/unit contexts without automatic
saving. The work overview at `/` (“Heute”) reads open tasks due through the Berlin
calendar day seven days ahead, inclusive, overdue ones included, 50 per request. The task
API returns no total and orders by creation, so the page pages (a search batch reads up
to five pages) and labels its counts as counts of the loaded page; deadline-monitor
entries are listed once, with the first page. Due-task text and the action bar wrap on
phones. Completion, pagination and the retry button in the load error alert
use the shared button style.
The dashboard rent KPI form keeps long property choices inside the card at 360 px.
Property details keep wide unit rows in their own horizontal scroll container;
unit actions wrap and document upload fields fit the card at 360 px.
This operational data is not made dependent on the selection of a
financial scope. The separate read path `/api/fristen/context`
checks, under live/ACL and existing source rules, the admissibility of the
organization-wide deadline monitor, without loading financial report rows.
Only the specific missing-selection conflict is returned as a required scope
selection; other errors remain errors. Only after a deliberate selection does
the dashboard read the financial deadlines in the chosen context.

## 6. Stack recommendation *(Recommendation — the human must confirm, commit nothing yet)*

The SDD (§16) leaves the backend open: **Python/FastAPI** vs. **Node.js/NestJS**. Evaluation along the requirements of precisely this domain:

| Criterion (domain-specific) | Python / FastAPI | Node.js / NestJS | Weight |
| --- | --- | --- | --- |
| **Exact decimal arithmetic** (I4, core of the settlement) | `decimal.Decimal` is a first-class standard data type; ORM mapping `NUMERIC ↔ Decimal` is lossless and idiomatic. Very good. | JS `number` is an IEEE-754 float → unsuitable for money; one **must** fall back on a library (decimal.js / big.js) and enforce discipline that *no* `number` slips through for money anywhere. Feasible, but more error-prone. | **high** |
| **Settlement engine** (complex, test-driven business logic, M3/M4) | Clear, well testable (pytest); rich numeric/date standard library. | Well testable (Jest); also works. | high |
| **XRechnung/ZUGFeRD parsing ecosystem** (M5) | Mature ecosystem for XML/EN-16931, PDF/A-3 extraction (embedded XML), lxml-based schema/Schematron handling. | Ecosystem exists, but tends to have less out-of-the-box depth for EN-16931/ZUGFeRD. | medium |
| **PDF generation** (HTML→PDF, SDD §16) | Integration with Playwright (HTML→PDF) is language-independent; server-side PDF libraries are available. | Playwright/Puppeteer are natively at home here (JS). Slight advantage. | medium |
| **Migration tooling** | Alembic (with SQLAlchemy) — very mature, finely controllable; **RLS policies/triggers can be versioned cleanly as explicit migration steps**. | Migrations (TypeORM/Prisma) good; Prisma may require somewhat more manual work/escape hatches for RLS/raw policy DDL and session GUCs. | **high** (RLS!) |
| **Testability** (correctness is the product) | pytest + Hypothesis (property-based testing for distribution/rounding logic) — strong for precisely this domain. | Jest + fast-check possible; equally usable. | high |
| **OCR/AI integration** (M2 PDF extraction) | Python is the natural language for OCR/ML integration and local models. | Can be integrated via services. | low–medium |
| **Team/consistency with frontend** | Two languages (TS frontend, Python backend) — context switching. | One language (TS everywhere) — shared types/DTOs possible. **Advantage Node.** | medium |

**Recommendation: Python / FastAPI** for the backend, with a React/TypeScript frontend (the frontend is fixed by SDD §16 anyway).

**Short rationale:** The value-determining and riskiest part of this product is the **correct, audit-proof settlement with exact decimal arithmetic** (M3 is the largest, riskiest chunk according to the roadmap). Python offers the least “friction” here: `Decimal` is first class (no permanent float-avoidance regime necessary), Alembic versions **RLS policies and triggers as clean, reviewable migration steps** (central for enforcing I1/I2), and the XRechnung/EN-16931 ecosystem (M5) is more mature. The main disadvantage — two languages in the stack instead of one — weighs less for a correctness-critical financial/legal product than consistent money/decimal safety and the RLS/migration handling.

> **[DECISION]:** Backend Python/FastAPI (recommended) vs. Node/NestJS. Secondary, if FastAPI is chosen: ORM/migrations combination **SQLAlchemy + Alembic** (recommended because of fine RLS/DDL control) vs. a higher-level alternative. **Please confirm before scaffolding starts — nothing is committed yet.**

> **Important (independent of the backend):** Whatever is chosen, these points are non-negotiable: (1) money as a decimal type, never float; (2) RLS + `FORCE` + app role without `BYPASSRLS`; (3) transaction-local setting of the tenant context (`SET LOCAL`/`set_config(... is_local => true)`); (4) migrations with explicitly versioned RLS policies/triggers.

---

## 7. Scaffolding plan (M0 implementation)

Goal: meet the M0 exit — “Two organizations can be created and are guaranteed not to see any of each other's data; roles take effect.” Actionable checklist. **Prerequisite: stack confirmation by the human (Section 6). No commit before then.**

> This checklist is written for the implementer. Architecture/data model decisions have already been made in this document; the implementer implements them and escalates for a correctness review only if an open specification question (SDD §18) or an organization isolation/GoBD design question arises.

### 7.1 Project structure (proposal, FastAPI variant)

```
hausverwaltung/
├── docs/                       # SDD, roadmap, this architecture.md (leave untouched)
├── backend/
│   ├── app/
│   │   ├── main.py             # app bootstrap, API-first
│   │   ├── core/
│   │   │   ├── config.py       # settings (DB URL, session secret, EU region)
│   │   │   ├── db.py           # engine/session; sets app.current_org_id via SET LOCAL
│   │   │   ├── tenant.py       # tenant context middleware (org from session)
│   │   │   ├── security.py     # password hashing (Argon2id), session handling
│   │   │   └── rbac.py         # role enum + authorization dependency
│   │   ├── models/             # ORM models (Organization, User, Membership, Mandate, AuditEvent)
│   │   ├── repositories/       # org-bound data access (no direct table access otherwise)
│   │   ├── api/                # routers (auth, organizations, users, mandates) — API-first
│   │   └── services/           # domain services (M0: org/user/mandate management)
│   ├── migrations/             # Alembic; RLS policies + triggers as explicit steps
│   │   └── versions/
│   ├── tests/
│   │   ├── conftest.py         # test DB, two test orgs, org-bound clients
│   │   ├── test_tenant_isolation.py   # THE isolation test (see 7.4)
│   │   ├── test_rls_coverage.py       # RLS on every tenant table (see 7.3)
│   │   └── test_rbac.py               # roles take effect
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── app/                # routing, base layout (desktop + mobile)
│   │   ├── auth/               # login flow, session
│   │   └── shell/              # navigation/layout shell (responsive)
│   └── package.json
├── infra/
│   ├── docker-compose.yml      # PostgreSQL (+ optionally Playwright service as PDF pipeline skeleton)
│   └── db/roles.sql            # app role WITHOUT BYPASSRLS; separate migration role
└── README.md
```

### 7.2 Migration and DB setup (order)

1. **Create DB roles** (`infra/db/roles.sql`): an **app role** (`app_rw`) without `BYPASSRLS`, without table ownership, without superuser; a separate **migration/owner role** (`app_migrator`) for DDL. The app connects exclusively as `app_rw`. *(Enforces: RLS also applies to the app; migrations can deliberately bypass RLS.)*
2. **First migration — core tables:** `organization` (without `organization_id`), `user`, `membership`, `management_mandate`, `audit_event` with the columns/constraints from Section 5.2. UUID PKs (`gen_random_uuid()`, possibly `pgcrypto`/`pg_uuidv7`). Money fields exist in M0 only as preparation; if there are none in M0 → no float risk, but document the convention.
3. **Second migration — RLS foundation (separate, explicit step):** for each tenant table (`user`, `membership`, `management_mandate`, `audit_event`):
   - `ALTER TABLE … ENABLE ROW LEVEL SECURITY;`
   - `ALTER TABLE … FORCE ROW LEVEL SECURITY;`
   - `CREATE POLICY org_isolation … USING (organization_id = current_setting('app.current_org_id')::uuid) WITH CHECK (…);`
   - Choose the default GUC so that “not set” = “nothing visible” (fail-closed).
   - `audit_event`: additionally **revoke** UPDATE/DELETE grants for `app_rw` (append-only).
4. **Tenant context wiring:** `db.py`/`tenant.py` set `SET LOCAL app.current_org_id = '<uuid>'` (or `select set_config('app.current_org_id', :org, true)`) from the session per request transaction. Mind the connection pool: transaction-local, no leak between requests.
5. **Accompanying indexes:** Indexes on `organization_id` (and composite with frequent filter columns) so that RLS filters perform well.

### 7.3 Mandatory RLS coverage test (`test_rls_coverage.py`)

An automated test that **prevents accidentally unprotected tables** (level-3 gate from Section 2.3):

- Maintain a central list `TENANT_TABLES` (tenant-scoped) and `GLOBAL_TABLES` (deliberate exceptions per Section 2.5).
- The test queries `pg_class.relrowsecurity`/`relforcerowsecurity` and `pg_policies` and asserts: **every** table in `TENANT_TABLES` has RLS enabled **and** `FORCE` **and** at least one policy with `USING`+`WITH CHECK`. Every table in the DB schema is either in `TENANT_TABLES` or in `GLOBAL_TABLES` — an unknown table makes the test **fail** (forces deliberate classification).

### 7.3a Definer function ACL test (`backend/tests/test_definer_function_acl.py`)

A `SECURITY DEFINER` function in `public` runs with its owner's rights and row security off. `CREATE FUNCTION` grants EXECUTE to PUBLIC, so every definer function revokes it explicitly, and a `DROP` and `CREATE` resets an ACL while `CREATE OR REPLACE` keeps it. The test reads `pg_proc` at the head schema and fails when

- any definer function in `public` is executable by PUBLIC, or
- any definer **trigger** function in `public` is executable by `app_rw`, `app_worker` or `app_review`, or
- a runtime role executes a definer function that is not on the allow-list `DEFINER_ALLOW_LIST` in the same file, or a listed one it cannot execute.

A trigger fires without the caller holding EXECUTE and a trigger function cannot be called directly, so the privilege on such a function buys only a probe: the runtime role has the TEMP privilege, can attach the function to a temporary table with the columns it reads and feed it another organization's ids, and the function (cross-organization lookups, row security off) answers pass or refuse for each guess. For that reason the trigger rule has no allow-list.

Every other definer function can be called by a role that may execute it with any organization's ids, so isolation rests on the function checking its own arguments. `DEFINER_ALLOW_LIST` (issue #972) has one line per definer function a runtime role may execute: the role that holds EXECUTE by name (`app_worker` inherits `app_rw`), the callers (the files under `backend/app/` that call it, or the row-level security policy whose expression runs it with the caller's rights) and how it binds the caller's organization: `org` (compares its organization with `app.current_org_id`, itself or through `scope_actor_role`, `lock_intake` or an access helper, before it reads or writes a row), `token` (a worker or import job's lease or fence token in the current organization), `pre-auth` (sign-in lookup, session check, signup, invitation, password reset and first setup, which run before a session exists) or `administrator` (`signin_address_taken`: answers across organizations only for the current administrator of the organization it is called for, in an `app_rw` session, and refuses everyone else with `42501`; the test checks its body for the session-role check, `OWNER_ADMIN` and `42501`). The test checks that each named file calls the function in its code (a `func.` call or an SQL string, never a comment or a docstring) with an argument count that the overload accepts, so that two overloads are told apart, and that the expression of each named policy runs the exact function, directly or through the invoker functions it calls. A revision that grants a definer function to a runtime role adds its line; a function no runtime path calls is revoked instead of listed. A definer function that only other definer functions or definer triggers call needs no runtime grant, because the inner call runs with the owner's rights; revision 0237 revoked thirteen such functions from `app_rw`, and the file probes each as `app_rw` under organization B with organization A's real ids and with guesses and requires SQLSTATE `42501` for both. The same file probes the three functions that were open before revision 0211 (`guard_reserve_ledger`, `guard_reserve_payment_evidence`, `sepa_identity_guard`) as `app_rw` under organization B and requires SQLSTATE `42501` for a real row of organization A and a guess alike.

### 7.4 The concrete isolation test (`test_tenant_isolation.py`) — core of the M0 exit

Every client-supplied parent ID, including a parent changed by PATCH or PUT, is resolved through the session's organization-scoped repository or session before writing or checking overlaps/conflicts. Foreign and unknown parents return an identical 404 response, so neither existence nor an overlap is disclosed. Composite foreign keys `(organization_id, parent_id) → parent(organization_id, id)` enforce parent ownership as defence in depth, because PostgreSQL foreign-key checks bypass RLS. The parent-constraint migration rejects existing invalid references before replacing the affected constraints; it never repairs data silently.

Financial creation checks PAUSED mode first, then organization ownership of property and mandate, then the exact accounting scope. Its property repository uses `financial_property_exists`, a boolean-only definer constrained to the current organization and a live member, so an accounting PREPARE grant does not also require property master read access. `financial_property_settlement_start_month` is its integer-only sibling for the property's settlement start month under the same organization and live-member binding (no caller; revision 0237 revoked the runtime role's EXECUTE, so a creation path that needs it grants it in a new revision together with its line in the definer allow-list, Section 7.3a). Property data visibility remains governed by its existing policies. Asset-report bank balances and payment transaction links use their organization-scoped repositories before financial validation or writes.

Setup (fixtures): test DB; **two organizations** `org_a`, `org_b`; one user with a role each; one `management_mandate` each; one sample row each in at least one tenant table. Two API clients, each logged in as a user of the respective org (real login flow, real tenant context).

Minimum assertions:

1. **Read isolation (API):** Client A lists mandates/users → sees **only** `org_a` data, never `org_b`. And vice versa.
2. **Direct access to a foreign ID (API):** Client A fetches an `org_b` resource directly by known UUID → **404/Not Found** (not 403, so as not to reveal existence), no data leak.
3. **Write isolation / WITH CHECK:** Attempt to create a row with a foreign `organization_id` or to “move” an own row into `org_b` → **rejected** by the DB (WITH CHECK).
4. **RLS without app filter (DB level, the decisive test):** Issue an **unfiltered** `SELECT * FROM management_mandate` directly via an `app_rw` DB session with `app.current_org_id = org_a` set → returns **exclusively** `org_a` rows. Proves that the isolation holds even when the application filter is missing (defense in depth, option B).
5. **Fail-closed without context:** Session **without** `app.current_org_id` set → `SELECT` returns **zero rows** (not “everything”). Proves the fail-closed property.
6. **RBAC takes effect (`test_rbac.py`):** `READ_ONLY` may read but not create/change (→ 403); `CLERK` may operate but not manage users/roles (→ 403); `OWNER_ADMIN` may do everything in their org. Within the own org, combined with the isolation from 1–5.

> If tests 1–6 pass, the M0 exit criterion is objectively demonstrated: two orgs, guaranteed data separation (at API **and** DB level), roles take effect.

### 7.4a Route sweep (`backend/tests/test_route_isolation_sweep.py`)

Tests 1–6 cover selected resources; the sweep covers every API route. It enumerates the routes FastAPI registers (`fastapi.routing.iter_route_contexts`, so routes of included routers count) and fails, naming the route, for any route that is neither swept nor exempt. A swept route has a probe in the table of its area module in `backend/tests/route_isolation/` (`core`, `finance`, `documents`, `access`): SQL that picks a record of another organization, plus body, query or headers where the generated request would not reach the route. Exempt routes are listed with their reason in `EXEMPT` of the test (health, public mode/version metadata, login, logout, password change, plus the organization-free signup and setup exemptions from `route_isolation/core.py`). Signed in as an administrator of organization B, the sweep sends each probe with the other organization's ids and once more with ids that exist nowhere:

- a request carrying another organization's ids answers 404 (another status only with the reason written in the probe) and exactly what the unknown ids answer, so the answer cannot reveal that the record exists; a write carrying them is never accepted;
- no answer contains an id of another organization's record that the request did not send;
- after a write no row of another organization changed (row count and newest row version per table of `TENANT_TABLES`).

Organization B and what the sweep creates as B stay in the test database, except its second-factor state: the enrolment probe stores an unconfirmed factor for B's administrator, and the downgrade of revision 0188 refuses to discard any row of `user_second_factor` or `user_recovery_code`, which would make a later downgrade test of the same session fail. The sweep's fixture deletes B's rows in these two tables when the sweep ends; `test_sweep_leaves_no_second_factor_state_behind` fails if one is left.

Limits: a probe does not combine an own parent with a foreign child id, and foreign data that leaks without an id (a name, a sum in a report) is not detected. Run it with `make test-backend PYTEST_ARGS="-q tests/test_route_isolation_sweep.py"`.

### 7.5 App shell & infrastructure (in parallel, roadmap M0)

- **Responsive web app shell** (React/TS): navigation/layout skeleton (desktop + mobile), login page, org context display, placeholder navigation for later modules. No native app.
- Below 768 px, navigation uses the existing Radix modal dialog: closed links are unmounted,
  focus stays inside the open drawer, and Escape, its close control, backdrop or route selection
  return focus to the toggle. Desktop navigation remains static and accessible; breakpoint changes
  move focus to the visible navigation control. The real-browser regression is
  [`mobile_navigation.feature`](../features/mobile_navigation.feature).
- **Auth flow** end-to-end: login → session → tenant context in the backend.
- **PDF rendering pipeline as a skeleton:** Set up HTML→PDF (Playwright) as a service/stub and wire it to a smoke test (e.g., “Hello-PDF”) — empty in domain terms, but present as infrastructure (roadmap M0). Actual settlement PDFs from M3.
- **Object storage skeleton:** local FS with a checksum helper function (SHA-256) as a stub; encapsulate the interface so that S3 with Object Lock/WORM can later sit behind it (SDD §16). Domain voucher storage only in M2.

### 7.6 Definition of Done for M0 (handover to the next stage)

- [ ] App role without `BYPASSRLS`; separate migration role; documented in `infra/db/roles.sql`.
- [ ] Migrations: core tables + RLS policies (`ENABLE`+`FORCE`+`USING`/`WITH CHECK`) as explicit, reviewable Alembic steps.
- [ ] Tenant context is set transaction-locally from the session; never from client input.
- [ ] `test_rls_coverage.py` green (every tenant table protected; no unknown table).
- [ ] `test_tenant_isolation.py` assertions 1–5 green (incl. DB level 4 and fail-closed 5).
- [ ] `test_rbac.py` green (three roles take effect).
- [ ] App shell with login + org context; PDF and object storage skeleton present.
- [ ] Money/decimal convention documented (`NUMERIC`, `Decimal` on the app side), even if little money appears in M0 yet.
- [ ] No open SDD §18 question left unmarked as “guessed away” — escalations recorded.

---

## 8. Assumptions made

| # | Assumption | Impact if wrong | Clarify with |
| --- | --- | --- | --- |
| **A-1** | The standard chart of accounts (`cost_category`) is identical for all organizations in phase 1 (global system master data), SDD §7 (“fixed standard chart of accounts”). | If orgs are allowed to customize/version it, it must be copied per org + become tenant-scoped (RLS). Model rework in M2, not M0-critical. | Product/domain side, before M2 |
| **A-2** | A `User` belongs to **exactly one** organization (no n:m). | Group/vendor accounts across several management companies would need `membership` as a true n:m relation + extended tenant context. `membership` is already modeled so that the extension remains possible. | Product/domain side |
| **A-3** | Server-side sessions (cookie) as the auth default (instead of JWT); own auth instead of an external IdP. | JWT/IdP require different session/tenant-context handling; the interface is encapsulated, so switching is possible. | Tech lead/human |
| **A-4** | Segregation of funds is only prepared in the model in M0 (mandate/property reference), not enforced as a second DB RLS axis. | If early DB hardening of the segregation of funds is desired, a second policy axis/constraints are needed (sensible at the earliest with M6). | Human, at the latest before M6 |
| **A-5** | EUR as the only currency in phase 1 → `NUMERIC(14,2)` without a currency field is sufficient. | Multi-currency would require a currency code + possibly a higher scale. Unlikely for a German property management company. | Product (low risk) |
| **A-6** | Data hosting in the EU (SDD §15); operation as SaaS with a data processing agreement (AV-Vertrag) or self-hosted. Affects the infra region, not the M0 data model. | Region/hosting decision; no model impact. | Operations/legal |

---

## 9. Open items (blocking / non-blocking for M0/M1)

**From SDD §18 — relevant for M0/M1:**

| Item (SDD §18) | Blocks M0/M1? | Handling in this design |
| --- | --- | --- |
| Level of detail of the erasure/anonymization concept vs. audit-proof retention | **No** for M0/M1 (fields provided); **yes** for M9 | Structure laid out in Section 3.3 (`processing_restricted`, `retention_until`, `anonymized_at`); domain clarification (tax advisor/data protection) before M9. **[DECISION]** |
| Level of detail of tenant ledger (Mietkonto) / security deposit / security deposit account | **No** (M6) | `bank_account`/`lease_agreement` fields prepared; depth in M6. |
| Commercial units: up-front deduction (Vorwegabzug), VAT option | **Partially M1** (field `usage_type=Gewerbe` exists; logic only M3) | `unit.usage_type` provided; apportionment logic/up-front deduction is an M3 question. |
| Rounding rules per settlement | **No** (M3) | Shares stored exactly as `NUMERIC`; rounding as a deliberate M3 operation (never float). |
| Tax statements (§ 35a EStG) in the owner settlement | **No** (M4) | Note only; M4. |
| E-invoice receiving channels / validation strictness | **No** (M5) | `invoice_document` modeled; M5. |

**Architecture-specific items (raised by this document) that the human should decide:**

1. **[DECISION] Isolation strategy:** Confirm shared DB + RLS (option B, recommended) — the most consequential M0 decision. ADR-0001.
2. **[DECISION] Backend stack:** Python/FastAPI (recommended) vs. Node/NestJS; with FastAPI: SQLAlchemy+Alembic. ADR-0002.
3. **[DECISION] Auth model:** Server session (recommended) vs. JWT; own auth vs. IdP (A-3).
4. **[DECISION] Hardening of the segregation of funds:** App layer (M0) now; decide DB hardening with M6 (A-4).
5. **[DECISION] Scope of the chart of accounts:** global vs. per org (A-1) — before M2.

> **No self-certification (stance):** This design makes organization isolation, immutability, and retention *transparent and auditable* and discloses the assumptions made. It **cannot** guarantee that a later settlement or the voucher storage is court-/audit-proof in a specific case. Before the GoBD/GDPR-relevant parts go into production (at the latest M9), a domain sign-off by a tax advisor/specialist attorney is planned.

---

### Monthly Rent Metrics (T52)

`GET /api/reports/dashboard-kpis` uses the complete report admission,
live/source/contact rights and the existing financial lock. The existing pure
tenant ledger (Mietkonto) computes expected amount (Soll) and net balance separately per lease with rent history and
exclusive database end dates. Actual (Ist) follows exclusively the assigned rent month
of active booked KALTMIETE/NK (IN minus OUT); unassigned amounts are reported
separately. Credit balances from other leases are not offset. The cumulative arrears of a lease count
every booked rent payment of it, whichever accounting scope's account received it, like the open items (#805,
#803): the payments of other scopes come from the database function `lease_payments_outside_scope` (0194) as
amounts only, for all leases in one query (`PaymentRepository.list_outside_scope_for_leases`), never one query
per lease. The month's receipts and the unassigned amount stay what the selected scope itself received. The
scope must cover the entire relevant history; incoherent sources yield 409 instead of partial figures.
Vacancy uses current units and the occupancy at month end. No new
persistence, migration, rebooking or reconstruction of historical unit versions.

### Selected Dunning Drafts (T53)

`POST /api/dunning/batch/preview` is non-writing; the shared
`DunningService.tenant_basis` uses the history-sensitive canonical tenant ledger
also for individual drafts. Complete prepare/source/contact admission precedes
the RLS-filtered enumeration. The digest covers sources, settings and
escalation history, not only the principal claim. `POST /batch` creates the
confirmed subset atomically under ACL → financial → request lock; later errors
roll back drafts and provenance together. No issuing or sending.

0135 keeps only immutable original IDs in the actor/org-bound `dunning_batch`
(FORCE RLS, SELECT/INSERT). An identical request after a source change returns, after
renewed admission of all originals, the same IDs, not a newly computed dunning run;
changed requests with the same key and stale new previews yield 409.
Issued dunning notices and their PDFs remain unchanged. Populated downgrades
refuse data loss; the real test round trip compares old data and all
security objects within a rolled-back transaction.

### Prior-Year Actuals as Editable Plan Template (T54)

`POST /api/economic-plans/previous/preview` reads current confirmed costs including
category ID/version only after complete prior-year read and target-year prepare
admission. Local explicit context switches leave the general
scope-mismatch guards unchanged. Service-period shares (inclusive days,
HALF_UP per cost item) and signed credit notes are netted per category;
reserves remain separate. Incomplete rights, negative net amounts and invalid
categories yield errors instead of partial proposals. The digest covers sources and
metadata, not only totals.

`POST /previous` confirms exclusively edited amounts of the same categories,
re-checks the digest under the financial lock and atomically creates an uncomputed
draft. Existing JSON holds `draft_inputs` and `previous_actuals`; GET restores
the editable inputs after reload. The normal compute/finalize
pipeline keeps its attestation/snapshot rules and the prior-year provenance.
No migration or change to old costs/finalized plans, no automatic
WEG resolution. An unclear create outcome is not retried automatically.

### Editable Master Data with Protection of Existing Records (T55)

Bank PATCH requires live writer, financial lock before row lock, exact prepare
and canonical property source right. Vendor PUT additionally requires the
current contact prepare/processing right; management-mandate PATCH remains
reserved for the live admin. Already bound mandate periods/types remain
immutable through the existing SQL guard (409); labels are editable.

Revision 0136 adds exclusively bank/vendor `is_active`, nullable year of construction
and `Numeric(14,2)` total area, plus its own additive triggers. Inactive sources
remain historically readable but are blocked for new financial references. The SQL
bank identity protection also checks existing references hidden by RLS;
renamings change neither the bank fingerprint nor the SEPA consent. A narrowly
checked exact counter-entry of a booked original remains possible as a reversal.
The old policies/functions and original vouchers remain unchanged. Populated
new fields prevent a lossy downgrade; the real round trip
compares old columns and security objects in a rolled-back transaction.

### Reference-Protected Deletion of Erroneous Entries (T56)

Four fixed DELETE routes use live writer, ACL/financial lock, parent-before-
child row locks and the existing canonical prepare checks. A purely
read-only, narrowly authorized definer function of additive revision 0137 inventories
all incoming foreign keys including hidden/CASCADE edges
as well as logical source, audit, import/batch and snapshot references. It returns
only a bounded reference class, no foreign IDs or contents. The internal
JSON matcher compares complete UUID values/keys, not substrings.

DELETE itself remains under unchanged RLS, with explicit organization and
RETURNING check; zero affected rows are never success. Deferred constraints
are executed before 204. References or existing source protection yield 409,
missing authority 404/403. No cascades, profile cleanup, audit deletion or
circumvention of the existing ENFORCED contact deletion policy. The real down/up test
compares all old data/security objects and byte-identical issued PDFs.

## 10. What this document deliberately does NOT decide

- Concrete settlement/distribution logic (M3/M4) — a separate correctness-critical design step.
- In-depth GoBD voucher storage design (M2) — only the load-bearing structure here.
- PDF layouts (SDD §18, open).
- Final choice of the immutability enforcement mechanism (trigger vs. grants vs. frozen table) — detail in M2.
- Calendar/schedule (roadmap: needs team size/velocity).


## Organization transfer and erasure

[Organization export/import](operations/organization-export.md) is a product
archive, separate from PostgreSQL backup/restore. Version 2 adds durable source
identities; version 1 remains importable. Export remains within administrator
RLS. Import validates hashes, schema ancestry and dependencies before inserting
into an empty tenant in one transaction. It extracts the archive into a private run
directory on the documents volume, never into `/tmp`, moves each original into the
store by rename, so that no original passes through memory, and orders the rows in
time linear in their number (#1333). Admission exposes only emptiness and
supplied-ID collisions; it does not export or restore private provenance.
Ordinary RLS and native original-registration validation remain authoritative.
Reserve ledger entries follow statements, bindings and payments. The import names individual
entries and reserve payouts under ADR 0016 and checks the restored end state before the completion event:
every movement a finalized statement lists is there, a statement lists the movements that
belong to it, and the money limits hold (#1506).

Migration 0147 adds organization-deletion state and a single retention-plan
function used by the aggregate preview and operator execution. Runtime callers
receive counts/deadlines; only operator maintenance can retrieve the complete
retention-key list. [ADR-0012](adr/0012-gdpr-erasure-vs-gobd-retention.md) controls
restriction versus anonymization. Immutable vouchers, originals and audit
evidence plus required dependencies are retained, with hashes checked at erasure.
Since revision 0250 (#1465), each pass raises both deadlines of every retained cost in
`document_cost_link` to at least those of its source invoice, including extensions from replacements.
The plan finds the retained entry of a child row by equality with the object of
the child's primary key since revision 0233 (#296); up to 0232 it used JSON
containment, which no index answers, so its time grew with the square of the
retained rows and a large WEG organization did not finish its erasure or preview.
Revision 0148 also reconciles expired person bindings in the preview; operator
erasure anonymizes those personal fields while preserving immutable originals.
Revision 0159 makes `person_retention_categories()` the private category source
for individual disclosure/export, the authoritative person command and the
organization plan's personal-data roots. Python reads direct bindings through
`person_retention_view()` after person and complete financial/source admission;
raw facts and the category catalog remain unavailable to runtime roles. Booked
payments bind their structured tenant/owner recipient, including outgoing
repayments and reversal rows. Their stored deadline governs; historical NULL
payment deadlines use the existing value-date year-end rule, without modifying
the booking. An expired payment permits anonymization; a draft alone does not
bind the person. Individual operations leave financial rows and audit evidence
unchanged. Revision 0160 shares the actual deadline path as well: the private
`retention_base_until()` preserves the existing organization date precedence;
`retention_source_until()` combines the governing dates of a voucher and its
retained sources. A manual cost dated in 2020 for services in 2017 therefore
binds its supplier through 2028 in both erasure paths, even without a document.
Since revision 0238 (#1345), both paths anchor an issued dunning notice at its
`issue_date`, including notices that store the arrears period on the notice row.
Since revision 0235 (#1038) `retention_base_until()` reads `recorded_at` (German
time) and then `resolution_date` after every other date and before today, and
`retention_source_until()` keeps the link of a WEG statement to its resolution
and the owners frozen with it (`settlement_run_recipient`) to the later of the
end of the resolution's year plus eight years and the end of their statement,
and a computation receipt (`financial_computation_receipt`) to the later of the
end of its recording year plus eight years and the end of the statement or plan
it computed; the statement, resolution and meeting the link requires are kept at
least as long. These initial deadlines are independent of the reading day.
An undated dependency such as an allocation correction can still raise a
statement, resolution or meeting based on the day the plan runs; since revision
0247 the statement's lines, link, frozen recipients and computation receipts
follow that raised end, and with them the profiles, units and users they require.
Since revision 0246 (#1293) each dependency pass propagates five deadlines. Bank evidence follows the confirmed cost,
asset report addressees follow the finalized report (the plan reads their IDs once before the loop), and frozen unit
notice addressees follow the issued notice. Frozen Abrechnungsspitze recipients follow their statement independently.
A buyer on the resolution date may have no statement line.

The fifth edge preserves the 0147 baseline for every ownership row of the property. Only finalized WEG annual statements
and economic plans that need live names raise that baseline. A frozen `snapshot_payload.display_names` block has
`schema_version` equal to 1 and an object in `values`, even if empty. Otherwise the loop matches
`settlement_line.addressee_owner_profile_id` or the `owner_profile_id` of an `OWNER_ADVANCE` plan line to ownership
history on any unit of the same property and organization. The name lookup includes corrected rows and ignores dates.
For a legacy Jahresabrechnung 2024 made on 15.03.2025, named owners' rows follow the statement from 31.12.2032 to
31.12.2033. An unnamed seller of 2015 keeps 31.12.2028 when the 2020 statement rises to 31.12.2034.

For those five edges the reader supplies the person deadline where applicable. The edge copies
it, and the loop raises it only through the rows that reference a statement or plan and carry a person end of their own (the lines of
a statement or plan, the payments that reference a statement), so the persons of the ownership rows named on legacy lines and of the
recipients rise with a statement raised by a line, and the persons of the addressees of an asset report or a unit notice keep the
person end of the report or notice. The loop is the one of revision 0147 and still ends with the first pass that changes no row:
every change inserts a row once or raises a stored end to an end the plan already holds.
`backend/tests/test_retention_edges_follow_reader.py` fails when a new edge is planned outside the loop without a reviewed reason, or
an edge has no case that raises its reader after the edge was planned.

Revision 0247 (#1446) also propagates a finalized reader's current `retention_until` back to its content and evidence
on every pass. A WEG annual statement, tenant statement or Vermögensbericht keeps its own `settlement_line` rows
through `settlement_run_id`. The WEG resolution link and its frozen recipient rows use the same key.
A Wirtschaftsplan keeps its `economic_plan_line` rows through `economic_plan_id`. A computation receipt follows
whichever of these two parent keys it carries. Its `actor_id` remains a required user reference through that deadline.
Only rows already in the organization's plan can rise. These steps leave `person_until` and individual bindings
unchanged so that extending one owner's line cannot extend another owner's personal deadline.
A statement can also be raised by its own content: computed on 20.12.2025 and finalized on 10.01.2026, its lines end
on 31.12.2034 and its computation receipt of 2025 follows them.

Revision 0248 (#1451) extracts the IDs read from finalized snapshots once before the loop. It validates UUIDs
and checks each target in the same organization. On every pass, a Storno named by a credit take-back or a
nonzero refund take-back follows the latest statement that prints it. Only credits need the periods in
`credited_by`. Nonzero late bookings retain the payment and the closing statement in `closed_by`.
The Storno's foreign key carries its deadline to the original payment. Earlier statements propagate the
extension backwards through their own snapshots, lines and evidence. Tenant vacancy shares with saved
person-days keep both the cost and unit. Units can enter the plan here. Each pass counts only new rows
or strictly later ends. No snapshot edge raises `person_until`. Rücklagenbuch labels remain optional.

Released originals with missing explicit deadlines keep the existing metadata
fallback. Settlement/plan addressees use their own retained line dates and the
parent period; another owner's line never extends that recipient's deadline.
Multiple lines for one recipient produce one binding with the latest applicable
date. The organization's additional generic FK dependencies and historical
owner-name fallback remain private.

Seven-day cooling-off is enforced in both HTTP authentication and database write
triggers; only the writes of second-factor enrolment and sign-in stay possible
(see Second factor, revision 0189). Final erasure invalidates every account/session; retained records have
an operator-only path described in [DEPLOY.md](../DEPLOY.md#organization-erasure-and-retained-record-access).
Files are cleaned only after the database commit, with retry on later CLI runs.
