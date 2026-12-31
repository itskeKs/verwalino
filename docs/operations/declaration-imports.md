# Operating the Declaration of Division (Teilungserklärung) Import and Building Knowledge (Gebäudewissen)

The declaration of division import is an asynchronous workflow that requires review.
`DeclarationPipeline` is the fixed, deterministic manager: it runs a bounded local
precheck, reads every page without a text layer with the reading model, runs fixed
extraction passes, local validations and at most one bounded vision recheck. It is not a
freely autonomous agent. Document pages, page transcripts and model
responses are **untrusted data**; they receive no tools, no action sink and no
permission to change data. Only **Human Approval** promotes a reviewed draft into
canonical property, unit or rule data.

Building knowledge shows only approved facts, rules, document relationships and page
evidence. The lexical PostgreSQL search works without a model call. The optional Q&A
feature returns exclusively a cited answer drawn from a bounded retrieval of approved
evidence and can be switched off separately.

When declaration import is disabled, as it is on a portable self-host install,
opening a new draft, uploading a PDF to an existing draft or starting an import
shows: “Der Import von Teilungserklärungen ist für Ihre Organisation nicht
eingerichtet. Bitte wenden Sie sich an Ihre Administration.”

## Operating Flow and Model Matrix

```text
PDF -> local precheck (structure, text layer, limits)
       -> each page without a text layer: rendered locally, one at a time, as PNG
          -> reading model ("Dokumente einlesen") -> page transcript
       -> extraction passes on text-layer text and transcripts -> local evidence/domain validation
       -> RouterDecision(NONE | HUMAN_REVIEW | VISION_RECHECK)
       -> only selected, locally rendered PNG pages to the extraction model
       -> re-validation -> NEEDS_REVIEW -> Human Approval
```

Which model does what is the organization's choice in Einstellungen (ADR 0017); no model
is named here by the product:

| Purpose | Model | Permitted input | Limit |
| --- | --- | --- | --- |
| page reading (`read_page`, [Reading stage](#reading-stage-adr-0017)) | the reading model, „Dokumente einlesen“ (`document_model`) | one locally rendered PNG page per request | only pages without a usable text layer; no tools, no fallback to another model |
| regular extraction (`inventory`, `extract_core`, `extract_rules`, `reconcile`) | the extraction model, „Informationen extrahieren“ (`model`) | bounded text batches (text layer or transcripts) or structured intermediate results | no images, no tools, no `previous_response_id` |
| Vision recheck | the extraction model | only locally rendered PNG pages selected by `RouterDecision`, plus bounded context | no regular passes with images; a rendering failure skips the recheck with a warning |
| Eval candidates | Luna `low`, Terra and Luna with Mini router | exclusively the same gold set | no automatic promotion and no production routing |

The local `route_escalation` router uses only reproducible signals. It is not a learned
or online-learning router and uses no model confidence:

| Priority | Local signal | `RouterDecision` |
| ---: | --- | --- |
| 1 | isolated router contract: `PROVIDER_REFUSAL`, `PROVIDER_INCOMPLETE`, `PROVIDER_TIMEOUT` or `PROVIDER_SCHEMA_FAILURE` | `HUMAN_REVIEW` |
| 2 | unknown document or page outside the precheck | `HUMAN_REVIEW` |
| 3 | missing evidence quote on a known, renderable page | `VISION_RECHECK` |
| 4 | low local page quality on a cited/blocker page | `VISION_RECHECK` |
| 5 | domain blocker without a visual signal | `HUMAN_REVIEW` |
| 6 | no signal | `NONE` |

The router sorts and deduplicates pages and limits them with
`HV_DECLARATION_MAX_RECHECK_PAGES`; additional calls remain bounded by
`HV_DECLARATION_MAX_RECHECK_CALLS` and by token, cost and deadline limits. A selected
page that cannot be rendered skips the entire recheck. The pipeline sends no partial
page set and records a `VISION_RENDER_UNAVAILABLE` warning for that page. The reviewer
still sees any unresolved evidence or domain issues.

The production pipeline path currently calls the router with
`provider_failure=None`. Provider failures are therefore not redirected to vision,
but follow the existing worker policy directly to `RETRY_WAIT` or `FAILED`. The first
table row documents only the isolated, total router contract: if one of its four
permitted provider failures is passed there, only `HUMAN_REVIEW` is permitted.

## Local Precheck and Evidence-Gate

A maximum of **25 MiB** applies per PDF (`HV_DECLARATION_MAX_PDF_BYTES`), and by
default ten documents and 500 pages per import. The precheck rejects unreadable,
encrypted or active PDFs as well as embedded files. It uses the text layer first; a page with
fewer than `HV_DECLARATION_TEXT_MIN_CHARS` (40) characters of it is read by the reading model
instead. There is no local text recognition in this path. The page count and pixel
bounds of all such pages of all documents of the import are reserved in the precheck, before the
first model call, so that an import over a bound costs no reading at all. The `HV_DECLARATION_OCR_*` keys keep their names and now bound the rendering
for the reading model.

| Area | Default limit |
| --- | ---: |
| render resolution / time per page for reading | 180 DPI / 30 seconds |
| rendered pixels per page (render bound) | 20,000,000 |
| pixels of a page image sent to the reading model | 4,000,000 (a larger render is scaled down, never refused) |
| temporary render data of one page render (released when the render ends) | 256 MiB |
| pages / pixels read per import | 200 / 800,000,000 (counted from the page size at 180 dpi before scaling to the render ceiling: an A4 page counts 3,132,240 pixels, so 200 A4 pages and the rechecks fit; larger formats reach the bound earlier, A3 at page 128) |
| precheck deadline | 600 seconds |
| provider pages / characters per batch | 20 / 80,000 |
| input / output tokens per import | 2,500,000 / 500,000 |
| output tokens per provider call | 24,000 by default, 48,000 for Anthropic extraction |
| recheck pages / recheck calls | 12 / 2 |
| candidates / estimated import cost | 5,000 / 3.00 USD |

The per-call allowance (`HV_DECLARATION_PROVIDER_MAX_OUTPUT_TOKENS_PER_CALL`) applies to
page reading and to OpenAI and compatible extraction. Anthropic extraction uses the fixed
limit below for inventory, core, rules, reconciliation and recheck. A request gets the smaller
of the allowance and what the import has left of its
output tokens, so the last request can get less. Before each request the worker reserves its
worst-case cost, with the output at that allowance and the model's price, and does not send a
request whose reservation would exceed the import's cost limit.

The request timeout is a separate bound, and a long answer needs a long timeout. A model
writes about 90 output tokens per second (measured on staging), so an answer of 24,000
tokens takes about 270 seconds and 48,000 takes about 530 seconds. Unless the organization saves its own **Zeitlimit pro
Anfrage** in its AI settings, the default is 600 seconds per request
(`HV_DECLARATION_PROVIDER_TIMEOUT_SECONDS`) with OpenAI or Anthropic and 180 seconds with an
OpenAI-compatible API. For a compatible API, an answer of this length needs an explicit
timeout above 270 seconds. A request that runs out of time fails with
`PROVIDER_TIMEOUT`.

The automatic **Evidence-Quote** check requires a match on the exact
`(document_key, pdf_page)` given. The validator normalizes Unicode, line breaks,
whitespace and hyphens and requires a non-empty, contiguous match. A page number,
section number or model text is not a substitute for evidence. Error codes such as
`EVIDENCE_QUOTE_NOT_FOUND`, `UNKNOWN_EVIDENCE_DOCUMENT` and
`EVIDENCE_PAGE_OUT_OF_RANGE` contain no document text and must not carry it into the
ledger, logs or tickets either.

When the automatic check cannot find a passage, the reviewer compares the proposed
value with the cited page. Accepting the proposal records the reviewer's decision
to take responsibility for that comparison. The review command records the actor
and time of the decision and of the blocker resolution.

Common precheck errors are `PDF_SIZE_LIMIT_EXCEEDED`,
`PDF_PAGE_LIMIT_EXCEEDED`, `PDF_UNREADABLE`, `PDF_ENCRYPTED_FORBIDDEN`,
`PDF_ACTIVE_CONTENT_FORBIDDEN`, `PDF_EMBEDDED_FILES_FORBIDDEN`,
`PAGE_RENDER_UNAVAILABLE`, `PAGE_RENDER_TIMEOUT`,
`OCR_RENDERED_PIXELS_LIMIT_EXCEEDED`, `OCR_IMPORT_PAGE_LIMIT_EXCEEDED` and
`OCR_IMPORT_PIXEL_LIMIT_EXCEEDED`; the render bounds keep their historical `OCR_` prefix.
`OCR_TIMEOUT`, `OCR_UNAVAILABLE` and `OCR_FAILED` are no longer produced; imports that stored
`OCR_TIMEOUT` before 0196 keep it and stay retryable.

### The inventory against the documents of the import

The inventory passes (the first pass over every batch) answer which documents the import holds and how they
relate. The instruction and the request schema tell the model what an entry is: one entry for every uploaded
file, under that file's `document_key` as it is labelled on the pages, and no entry for any other key. A PDF that holds
several deeds (a declaration with its amendments, supplements or plans) is still one entry, typed and titled by its
main deed; a deed inside a file gets no entry and no relation of its own, and the extraction passes still read every
page of the file. What a user sees is that file as one document of the import: the review's document relations come
only from these entries, between two uploaded files, and a relation to a document that was not uploaded is the hint
described below ([Inventory keys](#organization-settings-0178) says how each transport enforces this).

The merged answer is checked against the import's documents right after the passes, before the first
`extract_core` call, so that an answer that cannot belong to the import costs no extraction request (no
reservation is made, none is left in the run's usage). Since the request schema allows only the keys of the
request, this check is the last defence for an answer that got past it:

- An entry whose own `document_key` is not a document of the import fails the import with
  `UNKNOWN_INVENTORY_DOCUMENT`; a document of the import without an entry fails it with
  `MISSING_INVENTORY_DOCUMENT`. Both are final (no `RETRY_WAIT`); the import page explains them in German and
  names the next step (start a new import, contact the operator if it repeats).
- A **relation** (`AMENDS`, `SUPPLEMENTS`, `REFERENCES`) whose `target_document_key` is not a document of the
  import is no failure: a declaration regularly names documents that were not uploaded (an Aufteilungsplan, an
  earlier deed, a Nachtrag), and the name the model gave a target may match none of the uploaded ones. The relation
  is left out of the inventory that every later step reads (reconciliation, evidence validation, the relation
  candidates), so no candidate is created for it, and the run records one issue per left-out relation, code
  `DOCUMENT_RELATION_TARGET_UNMATCHED`, severity `INFO`, bound to no candidate (`candidate_id` is null;
  `details_json` holds `document_key` and `pdf_page` of the relation's evidence where the answer names a page of
  the import). Its German text names the document the relation was read in, the relation in plain words (`ändert`,
  `ergänzt`, `verweist auf`) and the other document as the answer names it, and says that the reference could not
  be matched to an uploaded document and the relation was not taken over; it does not say that the document was
  not uploaded, because the pipeline cannot know that. The review page lists such issues in „Hinweise zum Import“;
  they never block the approval. The evidence of a left-out relation is not validated, so it cannot fail the import.
  The text is not fixed: it quotes the name the model gave for the target (up to 120 characters) and the title or
  file name of the source document. These rows are stored in `declaration_candidate_issue` like the import's other
  evidence, exported and erased with it, and nothing logs them.

## Reading Stage (ADR 0017)

`DocumentReadingProvider.read_page` (`declarations/provider.py`) takes one rendered PNG page
(media type, document key, original page number) and the reading model and returns a
`PageTranscript`: ordered text, table (rows of cells) and unreadable blocks that copy what is
visible and mark what cannot be read (`[unreadable]`) without interpreting it. Prompt `reading-v1`
and schema `reading-1` are versioned constants; the caller assigns the page identity. The
OpenAI, compatible and Anthropic transports of ADR 0014 implement it with the organization's one
provider, endpoint, timeout and key. One page is one request; a failed page is read again alone.

- **Both models are needed.** The import runs only when the organization has the switch, a key,
  the extraction model and the reading model. Without the reading model drafts, uploads and
  starts answer `DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING`, the worker leaves queued imports
  untouched, and a job that nevertheless reaches the reading stage ends with
  `DOCUMENT_MODEL_NOT_CONFIGURED`. Uploaded originals stay.
- **No fallback.** A model that cannot take the image (recognised by the status 415 or, for a 400
  or 422, by the structured identifiers of the provider's error object, its `param` naming the image
  part or an image `code`; never by message text) ends the job with
  `PROVIDER_IMAGE_INPUT_UNSUPPORTED`; any other rejected request with `OPENAI_REQUEST_FAILED`, as in
  the extraction passes; a refusal with `PROVIDER_REFUSAL`, an answer that did not complete with `PROVIDER_INCOMPLETE` and a
  completed but malformed answer with `PROVIDER_SCHEMA_FAILURE`. The application
  never switches model or provider. A reading failure ends the run; the job is `RETRY_WAIT` for
  a retryable code and `FAILED` otherwise.
- **Metering.** Before each call the worker reserves the page at the reading model's price (an
  image from its pixel dimensions by the provider's documented formula) in the same ledger as the
  extraction passes, so reading and extraction count together against the per-import token and
  cost limits and the organization's monthly limit (`IMPORT_TOKEN_BUDGET_EXCEEDED`,
  `IMPORT_COST_BUDGET_EXCEEDED`, `ORGANIZATION_AI_BUDGET_EXCEEDED`). A failed call keeps the
  usage the provider reported; when it reported none, the reservation stays recorded, unless the request provably never
  left the host (`ProviderFailure.not_sent`: the name did not resolve, the endpoint guard refused the address or the
  connection could not be made), which gives its reservation back. An
  unpriced model is not limited and shown as „kein Preis bekannt“. The token limits (2,500,000
  input, 500,000 output) are sized for the 200 dense scanned pages the page limit permits, with the
  derivation beside them in `app/core/config.py`; the cost limit of 3.00 USD stays the money guard
  and is reached first on a dearer model. The upload limit of 25 MiB per PDF bounds a large scan
  first: 200 pages in high resolution can exceed it before the page limit is reached. The
  organization's monthly limit counts a running import at its cap when its extraction model or its
  reading model is priced. A running import therefore holds up to the per-import cost limit (3.00 USD)
  against the monthly limit, and an organization whose monthly limit is lower cannot start an import
  with a priced model: start and retry refuse it with `ORGANIZATION_AI_BUDGET_EXCEEDED`, checked for the
  extraction and for the reading model.
- **Resume.** Each finished page transcript is saved with the call's settled usage in one
  transaction (`declaration_page_reading`, migration 0196; working data of the import, written by
  the worker only). A transcript is kept as long as the import's documents, until the organization
  is erased; nothing deletes it earlier. It is not part of the organization export
  ([export](organization-export.md)), so after a restore the evidence re-check of a scanned import
  in the recorded evaluation is `UNAVAILABLE`. A resumed job neither asks for nor pays for a page it
  already holds. A job keeps the extraction and reading
  model of its first run (`declaration_extraction_run.model_name`, `document_model_name`): a
  settings change applies to new jobs only.
- **Outcome on the import screen.** Every failure above has a German sentence in
  `pages/DeclarationImportPage.tsx` (the one map of job codes to text): what happened, that the
  uploaded original is kept and nothing was applied, and what to do (choose another model, reduce
  the import, contact the operator). An unknown code shows only the generic sentence, never the
  code.
- **Cost view.** `GET /api/declaration-imports/{id}` lists per run the stages `READING` and
  `EXTRACTION` (model, usage status, reported and conservatively recorded tokens, cost or none for an
  unpriced model) built from the pass ledger (`pass_id` `read_page` for reading) and the run row; a
  stage that made no call, such as the reading of a text-layer document, has no entry. A stage shows
  only what its ledger entries report. What the run total holds beyond that (a reservation that no
  entry attributes, for example of a call that was cancelled) is the separate `unassigned` item
  (tokens and cost, or no cost when a model of the run has no price), never assigned to a stage by
  inference; it is absent when zero. The stages and `unassigned` add up to the run's tokens and cost.
  The import and review screens show them as „Dokumente einlesen“, „Informationen extrahieren“ and
  „Nicht zugeordnet“ before the run total.
- **Status of a started import.** The same `GET /api/declaration-imports/{id}` (and the answers of
  `POST …/start` and `POST …/retry`) carries what the import page shows while the import runs:
  `status_label` (the German status line), `started_at` (when the start or the last retry was
  recorded) and `steps`, each with `label`, `state` (`DONE`, `RUNNING` or `WAITING`), `detail` (what
  the step counted, such as „12 Seiten gelesen“) and `elapsed_seconds` (only the running step). There
  is no percentage and no raw stage name: `progress_percent` and `current_stage` stay in the table
  but leave the response. `declarations/progress.py` holds the one table of German labels (every status the
  database allows, every kind of pass the ledger accepts and the steps) and derives the steps from
  recorded data only: the import's status, the passes of its open run (the last run once the import
  has finished) and the saved page transcripts. A step is running only while the status names it
  (`PREFLIGHT` runs „Dateien prüfen“, or „Seiten lesen“ once a page of this run was read; `EXTRACTING`
  runs „Angaben auslesen“; `RECONCILING` runs „Angaben abgleichen“). „Seiten lesen“ is listed only for an
  import of which a page was read, so a text-layer document has no such step. The count of a step is
  the number of recorded rows: transcripts saved for the import (any run) for the reading, finished
  model requests of the open run for the two others (an attempt that failed is not counted). The pass
  ledger row of a call is written when the call has ended, so the page cannot tell which call of a
  stage is in flight, and the page names stages, not single calls. The time of the running step counts
  from the last row the run recorded for an earlier step, or from the start of the run, to the moment
  of the answer; the page counts on from that figure until its next poll. A queued import waits
  („Wartet auf Verarbeitung“), a `RETRY_WAIT` import says that a new attempt is scheduled; a `FAILED` or
  `CANCELLED` import lists no steps and keeps its failure text. A test fails when a status, a stage
  written to `current_stage` or a pass kind has no label
  (`tests/test_declaration_import_progress.py`).
- **Meldungen: finding an import again.** A user who left the status page finds the import under „Meldungen“, an entry in the
  top bar of every page with the number of Meldungen and a list at `/meldungen`; the status page says so
  („Unter Meldungen finden Sie den Import wieder.“). `GET /api/meldungen` (`api/meldungen.py`, `services/meldungen_service.py`)
  returns `{items}`, each item with `kind` (`DECLARATION_IMPORT`, or `INTAKE_BATCH` for a Posteingang batch, see the
  [inbox runbook](inbox-review-chain.md#meldungen-of-a-batch)), `id`, `title`, `subject` (the property's name, or „Neues Objekt:“ and the
  titles of the import's documents), `state` (`WAITING`, `RUNNING`, `REVIEW`, `FAILED`), `state_label`, `at` (the time the status page names as
  „Gestartet“, absent when no start was recorded), `target` (a path of the application) and `stage` (absent for an import). Nothing is stored
  for it: no table, no read state (migration 0204 adds only an index); the count in the frame is the number of items. A kind adds its source
  in the service and its rows join the same answer.
  - *Whose.* Only the imports the signed-in user started (`declaration_import.initiated_by`), whatever the role: another user of the
    organization, an administrator included, and another organization get nothing of them. An import the user may no longer read
    (`property_import_runtime_access(…, 'read')`, as the import page checks it) is left out. The import pages need the role
    `OWNER_ADMIN` or `CLERK`; the route is open to every member of the organization and answers a `READ_ONLY` user, whose pages would
    refuse, with an empty list instead of a refusal, so that the frame can ask on every page.
  - *Which.* `MELDUNG_STATES` in `declarations/progress.py` decides every status the database allows: `QUEUED` and `RETRY_WAIT` are
    `WAITING`; `PREFLIGHT`, `EXTRACTING`, `RECONCILING` and `APPLYING` are `RUNNING` (the text is „Läuft:“ and the step the status page names,
    for `APPLYING` „Wird übernommen“); `NEEDS_REVIEW` is `REVIEW` („Wartet auf Ihre Prüfung“, the target is the review page); `FAILED`
    is `FAILED` („Verarbeitung fehlgeschlagen“). A `DRAFT` that was never started, an `APPLIED` and a `CANCELLED` import are no Meldung
    and leave the list. All other words are the status page's own, from the same table.
  - *Weight.* At most 50 items, newest start first. One query reads the imports with the property's name and the start time; the
    document titles of imports of a new property are one more query, and only a running import also reads its runs, ledger rows and
    saved page transcripts (once for all running imports) so that its step is named as its status page names it. The query is served by
    `ix_declaration_import_org_initiator_status` (migration 0204, `organization_id, initiated_by, status`), so it reads the user's open
    imports and not every import the organization ever created. A call by a user with no open import costs eleven short statements in two
    transactions: four to authenticate (the session's principal, the tenant and the user, the organization's deletion and second-factor
    state), five for the live principal check of the data transaction (the tenant and the user, the shared ACL lock, the live role, the
    principal again), the one query of the list and the one call of `intake_batch_progress`, the Posteingang's source, which reads the user's
    newest batches through their indexes (see the [inbox runbook](inbox-review-chain.md#meldungen-of-a-batch)). The frame asks on every navigation and, while a Meldung waits or runs and the tab is
    visible, every 20 seconds, until a request fails or the answer has not changed for 15 minutes (`MELDUNGEN_POLL_END_MS`, so an import
    that stays queued because no worker runs does not keep a tab asking); the next navigation, a status change an import page reports and
    showing the tab again ask once more (no websocket, no push).

## Provider Failures, Recovery and Safe Telemetry

Content outcomes, transport errors and usage metering are separate classes; they must
not be merged into a single “four outcomes” schema:

| Class | Handling |
| --- | --- |
| `PROVIDER_REFUSAL` | no schema repair and no data retransmission; existing worker policy |
| `PROVIDER_INCOMPLETE` | the provider's answer did not complete; no schema repair, whatever usage is left. The failure keeps the reported usage (every stage books it as consumed, not as the reservation) and, for the declaration passes, the request id and returned model of the pass ledger row; without reported usage the reservation stays booked. An answer that the native OpenAI response reports as cut off at the output limit (`incomplete_details.reason` is `max_output_tokens`) is final, because the same allowance cuts the identical request off again: the failure is not retryable, the declaration worker ends the import `FAILED` after that run (no `RETRY_WAIT`, no new run) and the reading stage of an import ends the same way. Every other incomplete answer (another reason, no reason, the compatible and Anthropic transports) is retryable: `RETRY_WAIT`, a new run after five minutes, at most `declaration_max_attempts` runs. The invoice and inbox stages end the attempt as `failed` for both, whatever the flag says. `POST /api/declaration-imports/{id}/retry` decides by the stored error code, so it still accepts a `FAILED` import with this code; the user's explicit retry pays the requests again |
| `PROVIDER_SCHEMA_FAILURE` | a completed answer that is not the schema's JSON: exactly one schema-only repair with the same bounded input, only when the first answer reported its usage and that leaves room in the call's original output allowance (the repair may use what the first answer left); without usage, or with the allowance used up, no repair, and a final failure |
| `PROVIDER_TIMEOUT`, `PROVIDER_CONNECTION_ERROR`, `PROVIDER_RATE_LIMIT`, `PROVIDER_SERVER_ERROR`, `OPENAI_REQUEST_FAILED` | transport group; retryability follows the individual stable code and the worker policy |
| `PROVIDER_USAGE_INVALID` (concretely `OPENAI_USAGE_INVALID` in the OpenAI adapter) | separate usage metering; cost/usage contract fails closed, no publication |

The worker claims jobs per tenant with a lease, token and generation.
Heartbeats extend only the current generation. Preflight, page rendering for
reading and selected-page recheck rendering run off the event loop, and the reading
requests are awaited while the heartbeat keeps running, so the lease is renewed
during local processing and during a slow model call. The shared preflight deadline excludes
page-reading waits and pauses during extraction and reconciliation so that slow answers
do not exhaust the time left for recheck rendering. Pixel and byte limits still apply.
On cancellation or lease loss, the worker waits for the active local operation and its temporary-file cleanup before releasing its processing slot.
The interrupted operation's result is discarded.

On interruption or a retryable error,
the job moves to `RETRY_WAIT`; late results cannot publish. `POST /api/declaration-imports/{id}/retry` is intended only
for retryable errors; `cancel` locks out the current lease. Before a retry, check
cost/token counters, error class and limits; do not repeat blindly.

An unexpected worker error after claiming a job, or a pipeline error that escapes
the pipeline's own failure handling (`PIPELINE_ERROR`), is logged with the import
ID, exception class and raising module/function only, never exception message
text. Unless the pipeline had already started an extraction run for the attempt,
the worker records a failed extraction run with `WORKER_UNEXPECTED_ERROR` under
the current lease, clears the lease and moves the job to `RETRY_WAIT` for five
minutes. Once the configured attempt limit is reached, the next claim after that
wait fails the job with `WORKER_ATTEMPT_LIMIT_REACHED`. Errors before a claim or
while recording the failure also log only the exception class and location.

## Services, Recovery and Status

For local development, the API and the import worker run separately:

```bash
cd backend
HV_SESSION_COOKIE_SECURE=false ./.venv/bin/uvicorn app.main:app --reload
```

```bash
cd backend
./.venv/bin/python -m app.workers.declaration_import
```

In operation, both services are started with a protected external env file:

```bash
docker compose --env-file /absolute/path/hausverwaltung.env \
  -f docker-compose.prod.yml up -d app worker
```

Before a restore, back up the database and the `documents` volume as a consistent pair
and restore only from the same backup generation. After the restore, check PostgreSQL
integrity and the stored SHA-256 values, then start the API and worker. A one-sided
restore can cause document references and stored content to diverge and is not a valid
recovery path.
Status diagnostics use exclusively metadata such as `status`,
`error_code`, `current_stage`, tokens, estimated cost and attempts —
never document text or provider payloads.

The durable pass ledger has **one row per SDK attempt**. It references
`declaration_extraction_run_id`; the repository call is named
`append_pass_entries`. The pipeline empties its queue only after a
committed checkpoint, fail or publish transition. The table is
tenant-isolated via RLS, append-only, and the database validates exactly 23
safe JSON fields, types, allowlists and the binding of the attempt number.
The Python and DB contracts must therefore be changed together.

Only technical metadata is permitted, such as pass ID, attempt number, model,
reasoning effort, prompt/schema/harness version and hash, token partition,
estimated cost, latency, retry counter, `route_action`, reason codes and
failure class. Not permitted are prompt text, page transcript/PDF text, quote, image,
response body, local path, tenant/property/user ID, headers, API key and
exception text. Status endpoints stay with their aggregated metadata.

## Caching, Costs and Provider Data

Luna places the static developer block before dynamic document data and
uses an explicit cache breakpoint and a 30-minute cache. The
stable key contains only model, pass, and prompt, schema and
harness version/hash. Mini receives **no** explicit caching. Its cache-write multiplier is the documented `1.25` constant in `core/ai_models.py`, not an environment setting.

Costs are calculated conservatively from ordinary input, cached input,
cache write and output tokens. Invalid partitions (cached plus cache-write
tokens above the input tokens) and negative or non-integer counters fail
closed to `OPENAI_USAGE_INVALID`, for a priced and an unpriced model alike.
A priced model without a documented cache-write rate (Mini) that reports cache
writes fails closed to `OPENAI_CACHE_WRITE_UNSUPPORTED`, because its writes
would count at zero. A model without a price (no entry in `core/ai_models.py`;
the settings card says „kein Preis bekannt“) is metered with zero rates, so its
cost stays unknown and there is no estimate that cache writes could
under-state: a response of such a model that reports cache writes is accepted
and no cost is booked, as for every other call of an unpriced model. The pass
ledger stores its input, cached, cache-write and output tokens as reported; the
invoice and inbox ledger (`invoice_model_call`) stores its input and output
tokens. A cheaper estimate does not justify a loss of quality.

An organization administrator enters the OpenAI key in **Einstellungen**. The key
is encrypted at rest using the deployment session secret, never returned by the
API, and never included in logs, product archives or tickets. Rotating
`SESSION_SECRET` therefore makes every stored key unreadable until each
organization re-enters its key (the known 503 message; the rotation also ends every
session and breaks every enrolled second factor, see
[DEPLOY.md](../../DEPLOY.md#rotating-the-session-secret)); the declaration import
worker skips such organizations with one `AI_KEY_UNREADABLE` log line per
organization and keeps claiming for the others instead of stalling their queue. The extraction
model is used for extraction, escalation, vision recheck and Q&A; a second model reads the pages
(see [Reading Stage](#reading-stage-adr-0017)). Each request reads the current organization
settings; a job keeps the two model identities of its first run; clients are closed after the
request/job. Only after the local precheck are bounded, permitted page contents (text of
the text layer and, for pages without one, the rendered page image) sent to the provider.
`store=false` is set, **is not ZDR** and triggers no retention commitment.
API data is not used for training by default; without approved extended controls,
abuse monitoring may retain content for up to 30
days. Before production, the DPA (AVV), region/data residency,
retention/ZDR suitability, permissions and GDPR (DSGVO) assessment must be reviewed and
documented.

## Review and Domain Limits

A successful run ends in `NEEDS_REVIEW`, never in application of the draft.
Reviewers compare every fact and every rule with the page evidence, edit
or discard the draft, and only then take responsibility.
Conflicts remain `NEEDS_CLARIFICATION`; the system gives no legal advice. MEA
(co-ownership shares, Miteigentumsanteile) are to be treated as numerator/denominator;
a scale is never silently supplemented or converted.

The import attaches evidence and value checks to the affected field, rule variant
or document relation. A unit proposed as a whole has one notice per blocker code.
The review evaluates the current proposals. A correction replaces the proposed value
while the decision is `CORRECTED`. Rejected proposals drop out of the checks on values,
references and totals. Changing a decision can reopen a blocker. The review command
records resolution changes with the acting reviewer and time. Preview and approval
evaluate the same rules against the current property scale, so a later confirmation
at the property can settle a blocker without another review command or a change to
the recorded decision.

| Blocker | What settles it |
|---|---|
| `EVIDENCE_QUOTE_NOT_FOUND` | Accept, correct or reject the cited proposal. For a notice without a proposal, decide all proposals. |
| `EVIDENCE_PAGE_OUT_OF_RANGE` | Reject the proposal with the invalid page. |
| `UNKNOWN_RULE_RELATION_TARGET` | Reject the rule or correct its references to active targets in the import. |
| `EFFECTIVE_RULE_CONFLICT_UNRESOLVED` | Reject or correct a rule so the conflict clears. Every variant of a referenced rule must be rejected or corrected for that reference to clear. |
| `ASSIGNMENT_UNIT_REFERENCE_INVALID` | Reject the assignment, remove the reference or correct it to an active unit in the import. |
| `AMBIGUOUS_UNIT_MATCH` | Reject the unit or correct its number to a free number. Approval checks availability against existing units. |
| `MEA_CANONICAL_SCALE_UNCONFIRMED` | Accept or correct the denominator, confirm the scale at the property where available, or reject all changes to shares and the scale. |
| `VISION_RENDER_UNAVAILABLE` in a stored import | Decide all proposals. |
| `CONFLICTING_ALTERNATIVES`, `CONFLICTING_FACT_ALTERNATIVES` | Correct the proposal to a single value or reject it. |
| `MEA_VALUE_TYPE_INVALID` | Supply an exact fraction or reject the invalid share. |
| `INCOMPLETE_UNIT` (derived, not stored) | Correct the new unit so that number, usage type and share are there, or reject it. |
| `ALLOCATION_TOTAL_INVALID` | Correct the complete allocation to 100 percent or an equivalent whole fraction, or reject the rule. |
| `ALLOCATION_SHARE_TYPE_INVALID` | Correct the allocation to consistent fractions or percentages, or reject the rule. |
| `DUPLICATE_UNIT_NUMBER` | Correct or reject proposals until the active unit numbers are unique. |
| `MIXED_MEA_DENOMINATOR` | Correct or reject shares until all agree with the final denominator. If stored shares stay on the old scale, reject all changes to shares and the scale or take back the rejected shares. |
| `INVALID_MEA` | Accept or correct the rejected share of the named unit. If the import holds no share for it, enter the share at the property (only while the scale stays unchanged) or reject all changes to shares and the scale. |
| `MEA_TOTAL_INVALID` | Correct or reject proposals until the shares add up, or restore rejected units. For an SEV property a total above the denominator or a new property without any unit blocks. |
| `MEA_DECLARED_DENOMINATOR_INVALID` | Keep one valid denominator, correcting it if needed, and reject competing proposals. Rejecting the only proposal leaves a new property without the required denominator. An existing property's confirmed denominator counts when no denominator proposal remains active. |
| `DUPLICATE_RULE_SUBJECT` | Decide every variant and accept or correct at most one. |

The hint reflects the current decisions and the property scale. It names only
decisions the review accepts, that are not already on record and that settle
the blocker, together where necessary. For scale confirmation it points to
the denominator proposal or the property, never the share carrying the notice.
When the hint has no specific step to offer, it says that the blocker remains
open and that reviewers can revisit decisions or correct proposals.

For MEA checks, a `KEEP` proposal represents the existing value even after a
correction or rejection. The confirmed denominator and unchanged shares still
count. Hints name only the proposals that can change the result. If both the
denominator and the new scale need correction, the hint names both.

For an existing property, a new unit with a share, a changed share or a change
to the denominator or scale triggers the share checks. A `KEEP` proposal or a
correction back to the stored value leaves the share unchanged. If no such
change remains, the checks clear even when the property has no denominator.

The sentence about the share total comes from one function, `share_total` in
`app/declarations/share_total.py`. Its input is the state after approval: every
unit with its final share, the final denominator and management type, and whether
approval changes a share or the scale. Pending proposals count as accepted. It
never reads the stored text of a notice. The first matching row applies:

| Final state | Result |
|---|---|
| New property, no unit read | Blocker, also for SEV. The way on is to create the property and its units under „Objekte“. |
| No single valid denominator and no change to shares or scale | No notice |
| No single valid denominator, and a share or the scale changes | Blocker `MEA_DECLARED_DENOMINATOR_INVALID` |
| A known share is on another scale | Blocker `MIXED_MEA_DENOMINATOR`, naming the units and both denominators, without a sum |
| A share or the scale changes, and a stored unit keeps no valid share | Blocker `INVALID_MEA`, naming the unit |
| The known shares exceed the denominator and shares and scale are unchanged | No notice |
| The known shares exceed the denominator and a share or the scale changes | Blocker `MEA_TOTAL_INVALID`, also for SEV. The sum appears only when every share is known. |
| Every share is known and the sum equals the denominator, or the import read no unit, share or denominator | No notice |
| No unit left | Blocker for every new property, including SEV. For an existing property the same rule applies as in the next two rows. |
| A unit has no single known share | A sentence without figures that names the units |
| The sum is below the denominator | The number of units, the sum and the missing shares |

The last two rows block a new property unless it is SEV. For an existing property
the last three rows block only if an old notice explicitly records `COMPLETE`,
approval changes a share or the scale, and the final management type is not SEV.
Otherwise these findings are warnings (`MEA_TOTAL_STATUS_UNKNOWN`) without a step.

A stored share counts on the property's scale. A proposal that fits two stored
units leaves both open. A share for a unit the property does not have counts
nothing, and approval refuses it by its own rule. Management type and denominator
are the ones the property will have: open, accepted and corrected proposals count
before the stored value. The review page shows the sentence under „Hinweise zum
Import“, whether the import stored it or not; when one proposal alone is behind a
blocking sentence, its line under „Übernahme“ links to that card. Approval
requires a decision on every proposal and refuses with the sentence the preview
shows.
`UNKNOWN_EVIDENCE_DOCUMENT` stops the import before review.

A proposal with competing values must be corrected to one value or rejected.
Accepting it returns 422 `PROPOSAL_HAS_ALTERNATIVES` before the review command,
so the decision, draft revision and pending count stay as they were.

Once every proposal has a decision and no blocker or unresolved rule remains,
the preview builds the same approval plan as publication. It reads the documents,
current property, units, rules, assignments and document relations without writing.
A refusal appears with its German explanation and the proposal when the plan can
identify one. For example, rejecting a unit can leave the shares at 550 of 1,000
even after the last open proposal has been decided. The preview reports both values.
The preview lists each distinct spelling of a duplicate number, including both
G1 and g1 when they compare equal. If a previously matched unit can no longer
be identified uniquely, the preview links to a proposal for that unit. Reject
its proposals or reload after the property changes. A share on a different scale
shows the unit, fraction and required denominator. The link opens the share
proposal for a matched unit or the creation proposal for a new unit. If a scale
change lacks shares, the link opens the scale proposal and the message lists the
missing units and both denominators. Publication includes the same values in
its refusal.
Publication repeats the checks with row locks and enforces the current permissions,
audience and quotas.

Every saved decision raises the draft revision, and the server refuses a decision that carries an older one with
409 `STALE_DRAFT_REVISION`. The review page therefore sends one decision at a time: it disables the decision buttons of
all proposals until the reload after the previous decision has delivered the new revision, so reviewing proposals one
after the other never collides with itself. The revision is the draft's, not the proposal's, because the review receipts
and the approval are bound to the whole reviewed state; the refusal remains for a change made elsewhere (a second browser
tab) and the page then reloads the draft.

## Worker Network Boundary

In production, `backend` remains an internal Docker network: database,
migration and bootstrap are exclusively there, the API additionally only in the
shared Traefik network. Only the two workers that call the organization's provider, the declaration
worker and (in the retained local production configuration) the invoice worker, are additionally attached
to the project-local non-internal network `egress`; they are never attached to Traefik and
no service publishes host ports. Their explicit Docker gateway
priorities are `backend: 0` and `egress: 1`: the default route gateway is
therefore in the egress network, and the database remains reachable exclusively via
`backend`.

The OpenAI client is hard-wired to `https://api.openai.com/v1`. The harness has
no URL, browser or tool capability and transmits only the intended
structured output requests. The existing non-billable smoke command now requires
an organization context: `python -m app.workers.declaration_provider_smoke
--organization-id UUID`. It reads that organization's enabled import configuration
through the same effective-settings function and retrieves the selected model only.
It never submits PDF/prompt contents or Responses calls. Missing, disabled or
unconfigured organizations fail with a sanitized message. Live comparison evals
likewise require `--organization-id UUID`; offline fake evals need no organization,
credential or network. Comparison candidates remain evaluation-only inputs.

The non-internal Docker network is not a domain firewall. Anyone who must restrict egress to OpenAI
additionally needs a host/network allowlist. The
isolated Compose verifier additionally checks the running default route against
the Docker egress gateway, but with its placeholder key triggers no
external provider call.

## Local Tests and Gold Evals

Normal tests use only synthetic/redacted data and no network calls.
The ephemeral test database runs only on port 55432:

```bash
docker compose -p hv-declaration-tests -f infra/docker-compose.declaration-test.yml up -d --wait
unset hv_database_url hv_database_url_migrator hv_database_url_sync database_url database_url_migrator database_url_sync
export HV_DATABASE_URL='postgresql+asyncpg://app_rw:app_secret@localhost:55432/hausverwaltung'
export HV_DATABASE_URL_MIGRATOR='postgresql+asyncpg://app_migrator:migrator_secret@localhost:55432/hausverwaltung'
export HV_DATABASE_URL_SYNC='postgresql://app_migrator:migrator_secret@localhost:55432/hausverwaltung'
export HV_ENVIRONMENT=test
cd backend
./.venv/bin/python -m app.evals.declaration_knowledge --fixtures tests/fixtures/declaration_eval_cases.json --provider fake
```

Promotion is fail closed. The gold set requires at least the neutral IDs
`gold-units-mea`, `gold-heating-amendment` and
`gold-adversarial-evidence` as well as the fixed comparison labels `luna_medium`,
`luna_low`, `terra_primary` and `luna_with_mini_router`. Quality must not regress in
any representative dimension; lower costs do not compensate for this. Unlabeled real PDFs yield at most a
descriptive smoke report, **no accuracy claim and no promotion**.

A real PDF smoke test is never to be run automatically and produces only a
`descriptive_only` report: it is not promotion-eligible. It requires a
separate explicit authorization and compares exactly `luna_medium`,
`luna_low`, `terra_primary` and `luna_with_mini_router`.

**Phase A — Activation and values:** Before **any path method**, exactly
`HV_DECLARATION_LIVE_EVAL=1`, a valid `--organization-id UUID`,
`--provider live --live --compare-models`, a non-empty value for
`HV_DECLARATION_REAL_PDF_MANIFEST` and the three positive, caller-verified
Terra rates are checked. If any of these values is missing or invalid,
no path/manifest/PDF/provider access and no transmission takes place.

**Phase B — local external input check:** Only then are the report and
manifest paths checked locally: both must be located externally, the passed manifest
must exactly match `HV_DECLARATION_REAL_PDF_MANIFEST`, comply with case limits and pass the
SHA-256 check per case. In this phase, the manifest and declared PDFs are read and hashed locally. A mismatching hash
prevents capability, adapter, provider and transmission — it does not claim
that the file was never opened. Only after a successful Phase B is the
organization's enabled persisted AI settings loaded through the worker role, then the
capability created and an adapter constructed. No environment API key is read. Manifest, PDFs and report
never belong in the repository.

```bash
cd backend
./.venv/bin/python -m app.evals.declaration_knowledge \
  --fixtures tests/fixtures/declaration_eval_cases.json \
  --provider live --live --compare-models --organization-id UUID \
  --manifest /absolute/external/path/manifest.json \
  --report-dir /absolute/external/path/reports
```

The three Phase A rates are named
`HV_DECLARATION_COMPARE_TERRA_INPUT_USD_PER_MILLION`,
`HV_DECLARATION_COMPARE_TERRA_OUTPUT_USD_PER_MILLION` and
`HV_DECLARATION_COMPARE_TERRA_CACHED_INPUT_USD_PER_MILLION`.
The presence of `HV_DECLARATION_REAL_PDF_MANIFEST` is a Phase A gate; only
in Phase B is its value checked as an absolute external path for equality with the
passed manifest and then validated locally.

## Research Context

The structure follows [Harness Engineering](https://openai.com/index/harness-engineering/):
repo legibility, enforceable boundaries, tests and evals — not autonomy.
The model, vision, structured output, cache and data notes are aligned with the
[Latest model guide](https://developers.openai.com/api/docs/guides/latest-model),
[GPT-5.4 Mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini),
[Vision](https://developers.openai.com/api/docs/guides/images-vision),
[Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs),
[Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching)
and [Your data](https://developers.openai.com/api/docs/guides/your-data).
Privacy and operating assumptions must additionally be checked against the
[business data notes](https://openai.com/business-data/) of the chosen
contract. [Evals](https://openai.com/index/evals-drive-next-chapter-of-ai/)
justify the fail-closed promotion instead of a cost decision made by gut feeling.
The routing literature ([RouteLLM](https://proceedings.iclr.cc/paper_files/paper/2025/file/5503a7c69d48a2f86fc00b3dc09de686-Paper-Conference.pdf),
[RouterEval](https://aclanthology.org/2025.findings-emnlp.208.pdf)) motivates
comparison and measurement; without representative labeled data, production
routing deliberately remains deterministic. The document boundary also follows
the recommendations on [prompt injection resistance](https://openai.com/index/designing-agents-to-resist-prompt-injection/).

## Shutting Down Operation Cleanly

Locally started API and worker processes are terminated in their respective foreground with
`Ctrl-C`. Stop the isolated test database only with its exact
project name:

```bash
docker compose -p hv-declaration-tests -f infra/docker-compose.declaration-test.yml down
```

Real user PDFs, manifest data, API keys and provider payloads stay
outside Git, test fixtures, reports, logs and tickets.

## Explicit queue principals (migration 0043)

New start/retry commands require a UUID `Idempotency-Key`. Keep the key when a
response is lost. An identical replay returns its `command_receipt_id` alongside
the current `queue_request_id` and import state; it never queues work again or
replaces a later principal. A fresh command against active work conflicts. The
UI retains its command key across request failures. Queue history is immutable
and tenant-safe; `initiated_by` remains the original draft creator.

Workers resolve the triggering actor from the current receipt, then check active
writer membership under the shared ACL lock before claiming, heartbeat, source
reads, target-data reads, budget reservation/checkpoint and publication. Lease
recovery retains that receipt. Unknown old queue principals are not guessed from
the creator: they are cancelled as `JOB_PRINCIPAL_UNVERIFIED`. A revoked,
deactivated or non-writer actor causes `JOB_PERMISSION_CHANGED`. A currently
authorized writer can explicitly retry these permission cancellations with a new
key; ordinary user cancellation remains terminal. Run budgets still apply.

Cancellation commits separately from the failed effect transaction, fences stale
workers, closes running extraction records, and preserves source originals and
persisted budget reservations. Both pipeline- and heartbeat-origin cancellation
are reported as permission changes. Already-dispatched provider work cannot be
recalled; its output cannot publish after revocation. No database transaction is
held across PDF parsing, page rendering or provider I/O. Populated downgrade refuses to erase
queue history; repair forward. Worker readiness requires the new queue column.

This is an organization-level live-principal prerequisite. It does not grant a
property-source or accounting-scope entitlement, automatically classify old
sources, activate live providers or satisfy the full B1 rollout gate. Browser
acceptance uses synthetic local originals and the production cancellation helper
against the guarded disposable database; it does not run a live provider.

Interactive declaration endpoints also revalidate the current writer role inside
the transaction that handles source access and review/approval. A role downgrade
between initial authentication and this check returns 403; deactivation or missing
membership returns 401. A role change concurrent with an already-authorized short
request waits for that request's shared ACL lock. Subsequent requests use the
changed permissions. Approved property-document metadata/PDF routes require a
currently active member; their unclassified read-only compatibility is retained.
This check does not confer accounting-scope access. The optional knowledge-provider
workflow uses the separate per-phase principal checks described below.

## Knowledge-query principal checks (migration 0044)

Approved knowledge overview, rules and lexical search now use the live-member
request guard. Optional Q&A persists the initiating actor on its content-free cost
ledger and checks active membership separately before source retrieval, reservation
and final answer validation. Read-only members retain current approved-knowledge
compatibility. No database transaction spans provider network I/O.

Deactivation or membership removal during provider execution suppresses the answer
with HTTP 401. A separate cancellation transaction records `QA_PERMISSION_CHANGED`
and conservatively retains the full reserved amount as estimated cost, with a safe
audit event. Already-dispatched provider input cannot be recalled. Historical null
actors stay unknown; an active member can expire a timed-out reservation without
adopting its identity. Downgrade refuses to erase recorded principals; repair
forward. This is an organization-level prerequisite, not accounting-scope source
classification or authorization to enable a live provider.

## Scheduling metadata before source access (migration 0046)

Workers require `next_declaration_queue_metadata` and
`lock_declaration_lease_metadata` at startup. These tenant-fenced helpers expose
only bounded scheduling/fence metadata and perform ACL-before-row locking. The
worker resolves and sets its persisted queue principal before loading the import
through ordinary RLS. A hidden revoked job can still be safely cancelled through
the existing exact-fence cancellation helper; absence from a source query is not
used as evidence that no job exists. Lease expiry is checked with the database
clock after lock waits. Provider I/O remains outside database transactions.

No production source policy is enabled by this migration. Property-data-domain
checks must join queue-principal resolution before that later activation. Do not
remove the source-query policy to make an actorless worker find jobs. Downgrade
removes only the two scheduling helpers and preserves all queue and source data;
updated workers will report schema-not-ready until the helpers are restored.

## Database worker commands (0070)

Declaration workers require their own `app_worker` connection through
`HV_DATABASE_URL_WORKER`. There is no fallback to the web URL. Provision the login
before migration; fresh development/production bootstrap scripts include it. For
an existing production volume use the separately authorized procedure in DEPLOY.md.
Never reset a populated volume to rerun init scripts. The web container must not
receive the worker credential.

`app_worker` inherits only `app_rw` and has no member roles. Neither runtime role
may have superuser, BYPASSRLS, CREATEROLE, CREATEDB or REPLICATION. Worker sessions
validate the role and membership graph; losing inheritance also fails validation.
Claim/renew/transition are worker-only database commands. Manual cancellation
remains a current-user prepare operation. Lease duration is 30–3600 seconds and
database time owns expiry/scheduling. An old token cannot renew or complete work.

Strict processing state and maximum budget cannot be changed with raw runtime SQL.
Reclaim closes abandoned attempts and installs a new fence. Reservation/accounting
corrections remain part of the trusted pipeline; recorded overrun evidence must not
be dropped merely because it exceeds a configured prospective budget.

The existing NEEDS_REVIEW revision increment is still a compatibility exception,
not proof that candidate review and audit happened atomically. Worker child-row
and review-effect command closure remain required before source activation. Do not
infer B1 completion from the accepted lifecycle-command increment.

## Worker output receipts (0071)

Workers require the effect-access helper and private context table at startup.
Each output transaction obtains its current lease through
`lock_declaration_lease_metadata`; only the actual app_worker login receives a
private receipt keyed to that database connection and transaction. Ordinary runtime
SQL cannot read or write the receipt table. A new transaction must validate the
lease again; setting a token GUC is insufficient. Expired receipts are removed in
bounded, nonwaiting batches. The table contains no source text or approval history.

Strict output triggers guard runs, passes, candidates, evidence, issues and page
counts. Manual cancellation/reclaim retains trusted cleanup. Downgrade refuses
ENFORCED/PAUSED organizations and takes NOWAIT dependency locks. Source activation
uses the current guarded lifecycle; review current coverage and
follow the [activation runbook](accounting-scope-setup.md#owner-activation-runbook).

## Atomic review decisions (0072)

Review endpoints use `apply_declaration_review` in their caller transaction. The DB
owns human actor/time, candidate versions, revision and canonical no-value audit;
strict raw writes cannot stamp those independently. The actual worker login is
excluded even though it inherits ordinary runtime function privileges. Expired or
revoked review authority returns a conflict instead of leaking SQL or source data.

Changing a decision conservatively reopens managed resolved issues. The service
refreshes DB-owned state and runs the existing graph validator before committing.
Its issue writes and complex correction semantics are still explicitly untrusted
compatibility boundaries before activation. Downgrade refuses strict mode, takes
NOWAIT locks and preserves decisions/audit history. Release gate is 0072; this code
change does not authorize deployment or source activation.

## Trusted semantic review connection (0073)

Set the API-only `HV_DATABASE_URL_REVIEW` to the independent app_review login.
Missing/unsafe configuration fails closed; ordinary web and worker connections
cannot substitute. The review role must have no inherited roles/delegates, ownership,
elevated flags, public-schema CREATE or unexpected table/column privileges. It reads
only the four review graph tables and executes narrow graph-lock/decision/issue
commands. Existing-volume provisioning requires the separately authorized procedure
in DEPLOY.md; never reset a populated volume to recreate roles.

Review mutation requests keep one transaction for authenticated context, live writer
check, graph locking, canonical correction, decision, revalidation and issue effects.
A private five-minute transaction receipt binds the final command. The repository
submits status-only effects and the DB supplies/restores canonical resolution
metadata. Role/receipt failure rolls back the transaction. Private receipts contain
no source text and expire via bounded nonwaiting cleanup.

This protects the review pipeline against ordinary runtime SQL, not compromise of
the trusted API process or review secret. Worker provider processing never receives
that credential. Source activation requires the current reviewed coverage and
guarded lifecycle;
follow the [activation runbook](accounting-scope-setup.md#owner-activation-runbook).

### Review retry receipts (0074)

Both review mutation endpoints accept an optional UUID Idempotency-Key header.
First-party clients retain the key for an unchanged request after a network failure;
a changed revision, selection, decision or correction starts a new key. Replays
recheck current live writer and source access, then return the original response
without applying another decision. Refresh current review state after success.
Keys are actor/operation scoped; bulk candidate ordering is canonical. Changed
content under the same key returns IDEMPOTENCY_KEY_CONFLICT (409).

The private declaration_review_receipt table is accessed only by the isolated
review runtime command; do not grant direct runtime access. Its response can contain
source-backed candidate/evidence data and must remain protected as source material.
Do not purge receipts to resolve retry conflicts. A schema downgrade with receipts
refuses to discard them; disable writers or forward-repair instead. Source activation
uses the current reviewed coverage, retention/team decision and
guarded lifecycle described in the [activation runbook](accounting-scope-setup.md#owner-activation-runbook).

### Indirect report source coverage (0075)

Strict-mode account statements/open items/deadlines require one reviewed accounting
scope and complete current source READ access, including payment-only recipients.
Missing source access is a denied report, never a partial balance or empty overview.
Dunning snapshots and their provenance follow the same property audience. PDF export
also requires source EXPORT; financial permissions remain independently necessary.
PAUSED keeps authorized disclosure available and blocks dunning effects. Unclassified
legacy dunning notices require reviewed provenance before strict-mode disclosure;
contact access alone is insufficient. Privacy checks retain hidden issued notices
as blockers. Do not remove source policies or rewrite historical notices to resolve
coverage gaps. Activation requires reviewed legacy coverage and the guarded
transition; use the
[activation runbook](accounting-scope-setup.md#owner-activation-runbook).


## Organization settings (0178)

See [deployment and upgrade instructions](../../DEPLOY.md#organization-ai-settings-and-upgrade-to-0178).
The administrator may set a shared monthly import/Q&A limit in USD. Only known
prices are enforced; unknown-price models remain selectable and the page explains
that they are not limited. Known requests explicitly use the standard service tier
and no implicit SDK retry. Monetary unknowns are recorded as unpriced zero estimates,
not as a claim that OpenAI is free. Token/time limits remain bounded. The extraction
harness version is `9` (compatible endpoints `10`, Anthropic fingerprint `v8`), with wire schema version `4`. The adapter converts only
the two known, disjoint `kind` unions to `anyOf` after the SDK's strict-schema
transformation. Parsing, reservations and schema fingerprints use that same
wire model, except for the inventory pass, whose request narrows an entry's
`document_key` to the keys of the request while its fingerprint stays on the
model without that narrowing (see "Inventory keys" below); inherited local
validation remains unchanged. Offline SDK transport
checks verify serialization, not live provider acceptance. Pass metadata states the
reasoning effort that the answered request carried (`default` when none was sent, see below).

The native OpenAI adapter receives each response through the SDK's `responses.create`, with the request body
the SDK's `responses.parse` sent before, and validates usage, refusal and completion before it parses the output
text with the SDK's own parser: `parse` validates the text first, so an answer cut off in the middle of its JSON
raised there and lost its status and usage. The compatible and Anthropic transports are unchanged. The version `5`
changes the harness fingerprint of the native requests and, for `gpt-5.6-luna`, their explicit prompt-cache key, so the
first request of each pass after an upgrade writes a new cache prefix; a stored run keeps the harness version it ran with.

**Reasoning effort (native OpenAI requests).** Every request of the native adapter, in every stage that uses it (the
declaration passes, the page reading, the invoice extraction and the inbox extraction), carries a reasoning effort:
`medium` for `gpt-5.6-luna`, `none` for `gpt-5.4-mini` and `low` for every other model, because a model that reasons
spends its reasoning tokens on the same output allowance as its answer. The effort is a documented constant, not a
setting (an effort passed when the adapter is constructed, which no deployed path does, still wins). When OpenAI rejects exactly that
parameter, the same request is sent once more without it, inside the same call: the rejection is a 400 whose error
object names the request field `reasoning` or `reasoning.effort` and whose `code` is `unsupported_parameter`,
`unsupported_value`, `invalid_value` or `unknown_parameter` (the structured fields, never the message text). The rejected request was not
processed and reports no usage, so the call keeps its one reservation and is settled at the usage of the request that
was answered; a failure of the second request is classified as any other, and a schema repair after the fallback
does not send the parameter again. The rule is the same for every model, so `gpt-5.6-luna` and `gpt-5.4-mini` are retried
without the effort only when their own request is rejected by those structured fields. The pass ledger row states the
effort of the answered request: `low` (or the model's known effort), and `default` for a request that was sent without
one, as after the fallback. The compatible transport sends no reasoning parameter. The version `6`
changes the harness fingerprint and the explicit prompt-cache key of `gpt-5.6-luna` requests in the same way as the
version `5` did; the cache key does not name the effort, so the fallback request keeps the key of the rejected one.

**Declaration requests by provider (issue #1595).** Page reading and visual rechecks reserve
image tokens from the PNG dimensions using the same provider formula. OpenAI reserves 3,001
tokens per high-detail image for `gpt-5.4-mini` and `gpt-5.6-luna`. For other OpenAI models
it takes the larger of the tile and patch estimates. A model without a price still runs and
shows „kein Preis bekannt“.

OpenAI sends its structured schema and the effort described above. Compatible endpoints
receive both the structured schema and the schema in the system instruction, without effort.
Neither transport retries a rejected schema as text.

Before the first extraction reservation, Anthropic reads `GET /v1/models/{model}` once per
import. The worker sends `output_config.effort` as `low` only when
`capabilities.effort.low.supported` is true. It reserves and sends up to 48,000 output
tokens, including thinking, limited by the model's `max_tokens` and the remaining import
budget. If the description is unavailable, the worker omits effort and uses the 48,000-token
ceiling. The pass ledger records `low` or `default` for the request that was sent.

Anthropic starts with `output_config.format`. Only HTTP 400 with error type
`invalid_request_error` triggers one retry with the schema in the system instruction and
no format field. The reservation covers either form. The rejected request consumes no tokens.
A second rejection ends the import. Subsequent requests of that pass in the same import
use the accepted form. Both forms use the same local validation and bounded schema repair.

For offline acceptance, pass `--fail-with PROVIDER_INCOMPLETE` or
`--fail-with PROVIDER_RESERVATION_ESTIMATE_INVALID` to `python -m tests.offline_declaration_import`
with the instance's organization and documents directory. Each option ends the import at
inventory without a further attempt.

**Inventory keys (harness `8`, schema `4`, prompt `declaration-v6`; issue #876).** Every request of the inventory pass
names the keys it may be answered with. The request of each batch carries the instruction (`INVENTORY_PROMPT`) and a
schema in which an entry's `document_key` allows exactly the `document_key` labels of the pages of that request, so a
batch that holds only some pages of a file still answers with that file's key; `target_document_key` stays free text.
This holds for the native OpenAI, the compatible and the Anthropic transport alike. The reservation is estimated over
that schema, and an answer with another key is a schema failure like any other (one repair request, then
`PROVIDER_SCHEMA_FAILURE`), also from a server that does not enforce the schema, because the answer is validated
against the same type. The fingerprints of the pass (`schema_sha256`, `harness_sha256`, the cache key) stay those of
the static contract: the keys of a request are request data like its pages and differ with every import, and a
fingerprint that followed them could no longer be compared between two imports of the same case (the recorded
evaluation compares them). The pass ledger therefore shows one `schema_sha256` for the inventory of every import.
A run keeps the prompt, schema and harness version it ran with. An import that ran under the earlier versions and is
retried after the deploy opens a new run under the current ones and asks for its inventory again (no model answer is
stored); the earlier run and its ledger rows are not changed. The first request of each pass after an upgrade writes a
new cache prefix.

Prompt version `declaration-v4` (kept by `declaration-v6`) also tells the extraction passes that a page may be a
transcript with `[table]` blocks and `[unreadable]` markers (the reading stage's own prompt
is `reading-v1`). It supplies the exact fixed-core subject-prefix and
field pairs to core extraction, reconciliation and recheck. The instructions
and local validator read one immutable contract. Draft conversion, validation,
and review recognize both bare keys such as `property` and qualified keys such
as `property:main`. They preserve the exact subject keys for grouping and
references. The same field, value-type and evidence requirements apply to both
forms.
The model supplies WOHNUNG, GEWERBE, STELLPLATZ or SONSTIGE in the unit record.
Code projects it to a TEXT fact for review. Approval still requires the exact canonical spelling.
Garages and parking spaces use STELLPLATZ. The printed share includes the denominator from the row
or heading. An unreadable number or share uses `[unreadable]`. A number that cannot be read completely has
no number fact. How such records are matched is described under
[Units and shares](#units-and-shares-1594).
Cost allocations accept a percentage or fraction in text and decimal values with unit „%“.
A bare number or a mixture of percentages and fractions still needs review.
Descriptive inventory is not duplicated as a normative rule or additional fact.
A genuine source-supported clause may refer to core facts; unclear explicit clauses
retain clarification flags. Source silence does not create a missing-rule issue.
Genuinely out-of-core relevant facts use the existing `additional_facts` shape.
The synthetic contract oracle verifies local decisions and serialized SDK
instructions; it does not establish live extraction quality or acceptance.

SDK parse failures emit `event=DECLARATION_SCHEMA_VALIDATION` in the declaration
worker/container logs. Retrieve this event from those logs; support bundles
deliberately omit its details. It contains only allowlisted exception/error codes,
pass/stage enums and schema-defined location prefixes. The fixed-core diagnostics distinguish unsupported fields, MEA types, denominator
types and area types. A loose unit fact in a model answer raises `fact_core_field_unsupported`. Retention is bounded to eight errors, twelve location
segments, array indices from 0 through 9999 and 2048 UTF-8 bytes per event.
Unknown path suffixes and codes are discarded or replaced by fixed fallbacks.
Messages, inputs, contexts, bodies, source text and credentials are excluded.
Durable pass metadata, validation decisions and usage/retry limits are unchanged.

An unhandled pipeline `ValueError` records `DRAFT_PUBLICATION_FAILED`. In the
declaration worker logs, find `event=DECLARATION_PIPELINE_VALUE_ERROR` for the
stage and the innermost trusted application module and line. Use the deployed
revision to look up the line. The event contains only those fields and uses
`null` when no trusted code location is available.

For Luna Q&A, explicit cache mode is sent without breakpoints, disabling implicit cache writes and their surcharge. No cache parameter is added for unverified models.

## Recorded product-import regression checks

`--provider recorded` performs only an actor/organization-scoped, read-only,
repeatable-read collection from the product database. It never reads organization
AI credentials or constructs a provider. The approved synthetic input digest is
checked against its import-bound document and canonical tenant storage key, then
verified against the stored bytes. Local bounded preflight checks evidence;
no source or response content is retained in the report.

Use a **new import/draft**, uploading the same approved Lindenallee scan; do not
retry the retained failed import. An older failed import in the organization is
irrelevant. Eligibility requires this new draft to have no extraction runs, no
queue requests and zero provider attempts. Capture requires exactly one terminal
extraction run and one `START` receipt matching the current queue request. The
job's `attempt_count` counts provider requests: a healthy four-pass import normally
has at least four, so it is deliberately **not** required to equal one.

Start once through the product. Pause the blind checker when review becomes ready,
**before the first accept, correction or rejection**. The coordinator captures the
original pending proposals without showing gold or scores to the checker, then
resumes that same import. Reviewed/applied or ambiguous graphs are refused;
corrected values and the final created property are never model-scoring inputs.
Keep the frozen report: it remains a reusable baseline after review.

The portable runtime contains `backend/app`, not test fixtures. From the reviewed
checkout root, send only the committed synthetic gold through stdin. Set
`EVAL_APP_CONTAINER` to the full app container ID recorded as owned by the
separately authorized disposable installation. Inspect only that ID and verify
that it is running, its Compose project matches the ownership record, its service
is `app`, and its immutable image ID matches the recorded reviewed build:

```sh
docker inspect --type container \
  --format 'running={{.State.Running}} project={{index .Config.Labels "com.docker.compose.project"}} service={{index .Config.Labels "com.docker.compose.service"}} image={{.Image}}' \
  "$EVAL_APP_CONTAINER"
```

After those checks, set `EVAL_ORG`, `EVAL_ACTOR`, `EVAL_IMPORT` and an owned
`EVAL_REPORT` path for that installation and its current actor. `docker exec`
uses the verified running container without requiring installer-derived Compose
variables. These commands do not start extraction:

```sh
recorded_gold() {
  python3 -c 'import json,pathlib; d=json.loads(pathlib.Path("backend/tests/fixtures/declaration_eval_cases.json").read_text()); print(json.dumps({"recorded_import_cases":d["recorded_import_cases"]}))'
}
recorded_check() {
  docker exec -i "$EVAL_APP_CONTAINER" \
    python -m app.evals.declaration_knowledge --provider recorded --fixtures /dev/stdin \
    --organization-id "$EVAL_ORG" --actor-id "$EVAL_ACTOR" --import-id "$EVAL_IMPORT" \
    --case-id lindenallee-12 "$@"
}
recorded_gold | recorded_check --check-eligibility
# After the one manual start reaches untouched review readiness:
recorded_gold | recorded_check > "$EVAL_REPORT"
```

Stdin creates no gold file in the container. Keep reports only in explicitly owned
evidence locations; remove disposable copies after preserving the required result.
To compare saved captures without database or provider access, run from `backend/`
with absolute report paths:

```sh
uv run --locked --extra dev --extra ops python - "$BASELINE_REPORT" "$CANDIDATE_REPORT" <<'PY'
import json, sys
from app.evals.recorded_import import load_recorded_report, compare_recorded_reports
comparison = compare_recorded_reports(load_recorded_report(sys.argv[1]), load_recorded_report(sys.argv[2]))
print(json.dumps(comparison))
raise SystemExit(1 if comparison['regressions'] else 0)
PY
```

Alternatively, `--baseline-report` compares during capture when the validated
baseline file is accessible to that CLI process. Only bounded collector-report
shapes are accepted, never hand-authored raw actual/scoring JSON. Preserve reports
exactly as collected; provenance relies on the trusted product database and the
unedited artifact. Input and gold digests must match. Model, resolved-model,
reasoning, prompt, schema and harness changes are explicit; a difference is not
attributed solely to the model.

Recorded report format `2` uses scorer `recorded-final-output-v2`, independently
of the provider harness version. Comparisons refuse format-1 or differing scorer
reports with `INCOMPATIBLE_RECORDED_SCORER`; preserve older artifacts without
reinterpreting their scores. The independent input/gold data is unchanged.

Reports localize case/stage/assertion outcomes. Success ledger entries establish
execution and parsed-schema success only. Intermediate semantic outputs were not
retained and remain `UNAVAILABLE`; all value assertions are `final_output` on the
original merged proposals. The independently labeled scan checks units 1/2/G1,
their apartment/apartment/parking usage kinds, shares 450/450/100 over 1000 and
source-bound evidence. It contains no governance/allocation rule: hallucinated
true-rule origins fail, while additional-fact notes sharing RULE storage are not
counted as normative rules. Rule-effect recall is not tested. The `blockers`
assertion includes BLOCKER issues and the existing rule/additional-fact
clarification predicate, even when its issue severity is WARNING. Ordinary
pending human review and unrelated warnings do not fail that assertion. Capture
still refuses all reviewed/corrected proposals before using this predicate.
Failed terminal runs cannot
pass merely because earlier provider calls succeeded. Provider-reported totals
are separate from conservative job accounting; unknown usage stays unknown and
costs are estimates, not billing. Comparisons cover observed assertions only,
never automatic promotion or a “geprüft” model badge. Existing four-way live
evaluation gates and runners are unchanged.


### Units and shares (#1594)

Core extraction requires a list of units. Each has a printed number, usage type, printed share, confidence and
evidence. Location, building part and both areas may be absent. Only property, legal reference and assignment
facts travel through reconciliation. Its request omits units and its answer cannot supply them. Code retains
the core denominator and combines the original records with any targeted recheck before rebuilding proposals.

A row is matched on its number when that number is complete and can name one unit: it contains a digit („1“, „1a“,
„G1“), or it ends in a single letter or a Roman numeral („A“, „WE A“, „Haus II“). Records with the same normalized
number and kind merge on every page unless different named building parts distinguish them.
In that case unnamed records form another group. Ambiguous numbers get numbered suffixes on every key.

Every other row lacks a complete number: a number with a gap (`[unreadable]`, „?“, „…“), a dash or blank, or a name
several units can share („Garage“, „TG“, „o. Nr.“). A name stays the number of the unit, and several units with one
name raise the notice for repeated numbers. Any other has no number and is headed „Einheit ohne lesbare Nummer“. The
import never infers which unit such a row belongs to. It gives no field to another row and takes none:

- Each core answer and each recheck keeps the pages of its request, in memory only. A row sits on the last of these
  pages that it cites, because a heading stands before its rows.
- Rows of one answer are never merged, not even identical ones.
- Rows of two answers are one row only when both requests held the whole page the row sits on (the page two consecutive
  requests share, or a page the recheck read again) and both state the row alike in every field: number text, kind,
  share, location, building part and areas, each normalized. A field that is absent or marked unreadable must be so in
  both. The row then has the sources of both. Equal rows count as often as the answer that lists most of them, so two
  equal garages that both answers list stay two.
- Every other row is a proposal of its own.

The warning `UNIT_READINGS_DIFFER` on a card names the page and asks to reject a duplicate or to correct the values. On
a page that several requests held whole and for which several answers list units it stands on

- every row without a complete number that not each of these answers states alike;
- every unit that such a row can be, also one with a complete number. A stated value that differs rules a unit out, and
  so does an answer that lists both, a complete number only with its row on this page (citing the page as a heading does
  not count). A gap, a share that code cannot read and a name contradict nothing;
- a row without a complete number that each answer states alike together with the units it can be, when one of the
  answers lists such a unit by its number and another does not. The row can be a different unit in each answer.

It also stands on rows of different answers that can be one row but are never merged: a row that cites no page of its
request, a row that runs over two pages, or a row on a page too long for one request.

Cards without this warning on a page read more than once are therefore units of their own, as long as each answer lists
every unit of the page and states nothing false. Several cards with one number carry the notice for repeated numbers.
Neither the units nor the warnings depend on the order of the answers, and answers that read a page alike give the same
units for every `declaration_provider_batch_pages`. What follows:

- A recheck that reads a number, share or location the core answer could not read completes no card. Both cards stand
  in the review, each with the warning. This is intended: the reviewer rejects the duplicate and corrects the other.
- Accepting every proposal is refused while a card lacks its number, usage type or share (`INCOMPLETE_UNIT`), while two
  cards have one number, or when the shares exceed the denominator. A duplicate that has a name for its number, and
  whose share still fits into the total because another unit is missing, is shown by the warning alone.
- A unit described on two pages without a complete number appears twice, without this warning. The share total shows
  the excess.
- If two answers each leave out another one of two equal rows, one unit is missing. The share total shows the gap.

Equivalent spellings retain all citations,
including a comma between words in a location or building part. Different readings of a numbered unit remain
alternatives, also a text read in part beside the complete one.
Rules and assignments resolve unambiguous unit numbers. The review shows unique numbers alone
and adds the proposed usage for repeated numbers when available. This applies to headings,
assignments, alternatives, scopes, responsibilities and formula targets. Units with the same
number and usage share a label. Unresolved references, approved rule cards and assignment
references in knowledge search show the number without the internal prefix or suffix.
The correction editor displays and submits the JSON with its exact unit keys.
When an assignment refers to a number shared by several units, the hint asks reviewers to give
the units distinct numbers or reject the assignment. Changing a number does not rewrite a reference.

The share reader accepts a single final full stop on any recognized form.

Code converts fractions and percentages exactly. Bare numerators require one declared denominator. Code
multiplies that denominator by the smallest necessary power of ten up to 10¹² and never rounds. Unusable
shares block a new unit until correction or rejection. A matched unit keeps its existing share with a warning.
The review states the share total from the final state of the decisions, whether or not the import stored a
notice ([decision table](#review-and-domain-limits)).
A proposed unit without a number, usage type or share cannot be created. Its card and „Übernahme“ show
`INCOMPLETE_UNIT` with the missing parts („Es fehlt die Nummer. …“) until it is corrected or rejected, and a refused
approval names the card. The line is derived on every read and not stored. An unread share keeps its stored notice and
is not named twice. The correction of a unit without a number starts with an empty number field.
The import notice retains `mea_set_status` for review and has no page to recheck.

The call count stays at four for one batch: inventory, core, rules and reconciliation, plus one reading per
page without text and up to two targeted rechecks when due. The first three passes run per batch. Shorter
reconciliation input can require fewer splits at `declaration_provider_batch_chars`. Stored proposals retain
their shape and review and approval continue. Each run keeps its versions. No model answer is stored, so a
retry asks again in a new run with current versions. Recorded evaluations remain readable and comparison
reports changed versions under `contract_changes`.

For new and existing properties, approval records one source per approved
subject, field, value, document and PDF page within the import. Multiple
passages on that page can support a field or competing alternatives. A citation
for the field takes precedence, then a passage that contains the approved text,
otherwise the first validated citation. Its original index determines the source
ID. The proposal retains all original citations. Different proposals writing the
same value still face the collision guard. Rule details remain in their separate
field-specific sources.

Review compares each proposed update with the current property or unit, even
while other decisions are pending. A missing value, null and empty text all
represent a blank field. A share without a confirmed scale has no comparable
fraction. Approval repeats the comparison under lock.
