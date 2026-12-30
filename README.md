<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-232724" alt="License: AGPL-3.0" /></a>
  <a href="https://github.com/itskeKs/verwalino/actions/workflows/tests-on-pr.yaml"><img src="https://github.com/itskeKs/verwalino/actions/workflows/tests-on-pr.yaml/badge.svg?branch=main" alt="Tests on PR" /></a>
  <a href="https://www.python.org/downloads/release/python-3120/"><img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" /></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI" /></a>
  <a href="https://react.dev/"><img src="https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB" alt="React 19" /></a>
  <a href="https://www.postgresql.org/"><img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL 16" /></a>
  <a href="DEPLOY.md#portable-docker-first-installation"><img src="https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white" alt="Docker" /></a>
  <a href="https://github.com/itskeKs/verwalino/releases/latest"><img src="https://img.shields.io/github/v/release/itskeKs/verwalino" alt="Latest release" /></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/verwalino-wordmark-dark.svg" />
    <img src="docs/assets/brand/verwalino-wordmark.svg" alt="Verwalino" height="120" />
  </picture>
</p>

# Verwalino

> **Project status (2026-12-29, version 0.7.0).** Verwalino is in active development and has
> no 1.0 release; published versions are on the
> [releases page](https://github.com/itskeKs/verwalino/releases). **In place**
> ([docs/feature-status.md](docs/feature-status.md)): properties and units, leases, the tenant
> ledger with bank import, operating and heating cost statements, WEG plans and settlements,
> dunning; 146 feature files (676 scenarios) run as automated checks, and the
> [core journeys](docs/acceptance/journeys.md) are written for blind acceptance runs.
> **Not done:** photos, bank retrieval (PSD2/FinTS) and the tenant portal are not built, other
> areas are partial (same file), the AI import of large declarations of division is not
> reliable yet ([AI features](#ai-features)), public registration for the hosted service is not
> open, the full functional walkthrough of every screen has not taken place yet, and
> [tier 1 and tier 2 issues](https://github.com/itskeKs/verwalino/issues?q=is%3Aissue%20is%3Aopen%20label%3Atier%3A1%2Ctier%3A2)
> (launch blockers, work before launch) are open. Do not use it as the only system for real
> property management yet; test it with a copy of your own data.

Verwalino is a property-management web app for rental management, homeowners'
associations (WEG), and individual unit management (SEV). It is intended for property
managers and landlords in Germany. The UI is German. One Docker image runs two ways:
self-hosted by anyone ([Quick start](#quick-start)), and as a free hosted service run
by fogu UG (haftungsbeschränkt), where every property-management company gets its own
isolated organization. Public registration for the hosted service is not open yet
([roadmap](docs/roadmap.md)).

| Work overview | Property list |
| --- | --- |
| ![Work overview](docs/assets/design/foundation/heute-1280.png) | ![Property list with search and import buttons](docs/assets/design/foundation/objekte-1280.png) |

Screenshots show synthetic demo data. All screens share one light design (no dark mode, no
appearance choice) that adapts down to 360 px, for example the
[work overview](docs/assets/design/foundation/heute-360.png) and the
[property list](docs/assets/design/foundation/objekte-360.png) on a phone; more captures are
listed in [DESIGN.md](DESIGN.md#reference-captures).

## Features

- **Access and organization:** login with a second factor (TOTP; optional when
  self-hosted), user administration with invitations and password recovery by e-mail
  (both need SMTP), admin/clerk/read-only roles, password changes and session revocation,
  management mandates, export, import and deletion of an organization, and a searchable work
  overview (Heute) with due tasks and deadlines, their dossiers, and monthly rent and vacancy
  figures.
- **Properties and units:** rental, WEG, SEV, and mixed properties; unit areas and
  co-ownership shares (MEA); meters and readings; CSV master-data import;
  AI-assisted declaration-of-division import and property knowledge with sources
  (the import and the optional Q&A stay off until an organization administrator
  configures a provider; browsing and search of approved knowledge need no model; see
  [AI features](#ai-features)).
- **People and tenancies:** contacts, tenant and owner profiles, vendors, leases,
  tenant and owner changes, move-in/out protocols, a lease contract sheet with parties, unit,
  rent and deposit but without contract clauses (marked „Vorlage; rechtliche Prüfung
  erforderlich“), and effective-date rent history with graduated (Staffelmiete) and
  index-linked rent (Indexmiete).
- **Tenant ledger, bank and payments:** day-accurate expected charges, tenant
  ledgers and the Hausgeld account of each WEG unit, payment booking and reversal, CSV/CAMT bank-file import with
  previews, match suggestions, a review of each transaction with its suggested allocation,
  split booking, and SEPA monthly rent files.
- **Vouchers and costs:** cost entry and confirmation, BetrKV categories, voucher
  upload and cost adoption, e-invoice XML extraction and model-assisted reading of scanned invoices,
  an inbox (Posteingang) with a review chain, clarification cases, and GoBD
  immutability, reversal, and correction.
- **Operating and heating cost statements:** calculation, finalization, PDF and
  corrections, also of several linked tenant statements together; allocation keys, pro rata
  and vacancy; property batch drafts, advance-payment proposals, and internal heating
  allocation or external billing.
- **WEG:** economic plans and prior-year proposals, booking the monthly Hausgeld from a
  finalized plan, annual settlements and PDFs, paid owner contributions (Hausgeld), the
  maintenance reserve ledger, asset reports, special levies, day-accurate owner changes,
  meetings, minutes, resolution register, and invitation PDFs. Co-owners of a unit share one
  Hausgeld account and one owner notice; the economic plan, special levy and annual
  settlement still charge them by their shares.
- **Dunning, deadlines, tasks:** three dunning levels, fees per organization for tenants and
  per WEG property for owners, optional automatic default interest, reminder drafts from the
  open rent items, selected draft batches, a derived deadline monitor, and tasks with
  follow-ups from property and unit pages and on the dashboard.
- **Documents, communication, reports:** property/unit/person documents, letter
  templates and recipient PDFs, email dispatch when SMTP is configured, CSV and
  DATEV exports, a per-property year overview with an Anlage V mapping aid (tax
  review required), and GDPR access on screen with anonymization of expired people.

Not built yet: a tenant portal, photos of properties and units, VAT on rent for
VAT-liable units, security deposit installments and interest credits, and automatic
bank retrieval (PSD2/FinTS). Partial and missing features are listed in
[Gaps](docs/feature-status.md#gaps). Usage notes and operational limits are linked in
the documentation table below.

## AI features

Four features use a language model: the declaration-of-division import, invoice
reading, inbox documents and the optional property Q&A. All stay off until an
organization administrator configures a provider in Einstellungen. There is no
application-owned key and no automatic fallback to another provider.

- **Declaration-of-division import:** upload the Teilungserklärung as PDF. A
  fixed pipeline runs a local precheck, has a model read every page without a
  text layer (the reading model you choose in Einstellungen; no local text
  recognition), then inventory, core and rule extraction with the extraction
  model, reconciliation, local validation and one bounded vision recheck
  pass. It proposes units, co-ownership shares and rules. It is not an
  autonomous agent: the model has no tools and cannot change data.
  **It is not reliable yet, above all for large declarations:** with some selectable models
  an import cannot finish, and none has finished with any of the three Anthropic models tried
  ([#1595](https://github.com/itskeKs/verwalino/issues/1595)); units can be missing at the review without the page
  saying so ([#1594](https://github.com/itskeKs/verwalino/issues/1594)); a blocker can remain that no decision
  removes, so the import cannot be applied
  ([#1593](https://github.com/itskeKs/verwalino/issues/1593)); and a slow model or a long declaration can run into the
  time limit per request, after which each retry repeats the extraction requests already paid
  for ([#1596](https://github.com/itskeKs/verwalino/issues/1596)). Compare the proposed units and shares with the
  document.
- **Invoice reading:** an invoice PDF without structured data (a scan or an
  ordinary PDF) is read by the organization's two models: the reading model for pages
  without a text layer, then the extraction model for the invoice fields and a
  proposed cost category. XRechnung and ZUGFeRD invoices are read locally and
  never sent. An invoice is sent only after the organization confirmed the
  provider for invoices; every request counts towards the monthly limit and
  an invoice shows its own usage. Nothing is posted without a person
  ([invoice extraction](docs/operations/invoice-extraction.md)).
- **Inbox documents:** an unstructured original (a scanned PDF, a PNG or a JPEG) in
  the Posteingang is read the same way, page by page of each document, by the
  declaration worker with the organization's two models, and only after a provider
  confirmation that names inbox documents. A multipage upload waits until a
  reviewer has divided it. XRechnung and ZUGFeRD originals stay local, and
  only a reviewer's adoption creates a cost
  ([inbox review chain](docs/operations/inbox-review-chain.md),
  [models for inbox documents](DEPLOY.md#inbox-documents-and-the-organizations-models)).
- **Evidence and review:** every proposed value must quote the page it comes
  from. A quote that is not on the cited page blocks the draft, and conflicting
  readings are kept side by side. A successful run ends in `NEEDS_REVIEW`; only a human
  approval turns a draft into property data.
- **Property knowledge with sources:** search over approved facts, rules and
  page evidence works without a model. The optional Q&A answers a question
  about one property from a bounded retrieval of approved records. Citations
  are checked against what was retrieved; an answer that fails the check is
  replaced by a fixed "could not be verified" text. With no hits the model is
  not called.
- **Providers and cost:** OpenAI, OpenAI-compatible endpoints (including
  self-hosted) and Anthropic, with two models per organization (one reads
  documents, one extracts information) and an encrypted key. Tokens and cost are
  reserved before each call, with per-run caps and an
  optional monthly limit. For models without a known price the money limit is
  not enforced; token, attempt and time bounds still apply.
- **Evals:** a deterministic offline suite runs ten synthetic and redacted
  cases with fake providers and reports, among others, invalid-citation
  acceptance, unsupported answers, blocker recall, tenant leakage and retrieval
  recall. It runs in CI with the backend tests.

**Not established yet:** no model is marked as evaluated. Live extraction
quality, vision input and Q&A acceptance are tracked in
[#399](https://github.com/itskeKs/verwalino/issues/399), and the Anthropic
transport has not been validated live for invoices, inbox documents or Q&A. The
evidence check confirms that a quote appears on the cited page; whether it supports the value
is the reviewer's call. Details: [declaration imports](docs/operations/declaration-imports.md),
[ADR 0014](docs/adr/0014-provider-neutral-ai-runtime.md).

## Quick start

### Self-hosting

Prerequisites: Linux or macOS, Bash, OpenSSL, Docker Engine 24 or later, and Compose 2.24 or later.

**Install in one command** is the intended way to self-host: it downloads the latest release,
verifies its checksums and starts it (published releases carry the installer assets):

```bash
curl -fsSL https://github.com/itskeKs/verwalino/releases/latest/download/install.sh | bash -s --
```

See [Install in one command](DEPLOY.md#install-in-one-command) for HTTPS, a pinned version,
checksum and signature verification, and offline bundles.

**Or from a checkout** on a new host, run:

```bash
bash scripts/self-host.sh init
bash scripts/self-host.sh start
```

`init` writes five random secrets to `.env.selfhost`; `start` builds the image from the
checkout and prints a one-time setup token. Open **http://127.0.0.1:18080/setup**,
enter the token, your organization, the administrator and a password, and you are
signed in. There is no default password; the token expires after 24 hours, and
`start` issues a new one. The CLI alternative is
`bash scripts/self-host.sh admin --org "Meine Hausverwaltung" --email admin@example.org`.

- **Domain and HTTPS:** for a new server with a domain, use
  `bash scripts/self-host.sh init --https <domain>` before the first start; DNS and
  public TCP ports 80/443 must be ready for Caddy.
- **Existing reverse proxy:** use `bash scripts/self-host.sh init --proxy <domain>`
  to serve HTTPS through your own proxy. The installer leaves ports 80/443 free.
  See [Behind your own reverse proxy](DEPLOY.md#behind-your-own-reverse-proxy)
  for nginx and Caddy examples and how to switch from local HTTP.
- **Older installations:** an installation made by `install.sh` of a release up to
  v0.5.0 needs a fixed helper (`scripts/self-host.sh`) or a workaround before `backup`,
  `restore` and `update` work; read
  [Installations made with a release up to v0.5.0](DEPLOY.md#installations-made-with-a-release-up-to-v050)
  first.
- **Data in Docker volumes:** releases up to v0.6.0 keep the database and the documents in the
  volumes `verwalino_pgdata` and `verwalino_documents`. With the installer and Compose file of
  a later release, `start`, `admin`, `backup`, `restore` and `update` refuse until
  `bash scripts/self-host.sh move-data` has moved them into the data directory; read
  [Existing installations with named volumes](DEPLOY.md#existing-installations-with-named-volumes)
  first.
- **Backup and restore:** `bash scripts/self-host.sh backup [--out DIR]`, and to recover
  `stop`, then `restore FILE [--yes]`; keep `.env.selfhost` separately
  ([backup and restore](DEPLOY.md#portable-backup-and-restore)).
- **Update:** `bash scripts/self-host.sh update [--image REGISTRY/IMAGE@sha256:DIGEST] [--yes]`
  is a reviewed upgrade with a retained backup and recovery on failure
  ([update and recovery](DEPLOY.md#portable-update-and-recovery)).
- **Trouble:** if setup or startup fails, run `bash scripts/self-host.sh doctor` first; it
  prints German next steps and exits 1 on blockers
  ([diagnostics](DEPLOY.md#portable-troubleshooting-start-with-doctor)).

The portable stack includes the declaration worker; AI import and AI Q&A stay off until an
organization administrator configures a provider (see [AI features](#ai-features)). SMTP is
off by default and optional ([outbound mail](DEPLOY.md#ausgehende-mail)). The declaration worker
also processes invoices and unstructured inbox documents, with the organization's own models and only
after its opt-in; manual voucher processing always works. An optional inbox worker
(compose profile `inbox`) inspects uploaded files with a malware scan and hands them to
review; it has no provider key. See [DEPLOY.md](DEPLOY.md#inbox-worker) and the
[inbox review chain](docs/operations/inbox-review-chain.md). The portable installation keeps
PostgreSQL and documents under `infra/data/` by default. Back up the private configuration,
database and documents together; see the [portable data directory](DEPLOY.md#portable-data-directory).
A signed multi-arch image on `ghcr.io/itskeks/verwalino` is published and can be pulled without a login.
The clean-host acceptance of this path, started from `install.sh` on a fresh VM, is not claimed yet
([#6](https://github.com/itskeKs/verwalino/issues/6)), live acceptance of `--proxy` and of the
inbox worker with ClamAV signatures is pending, and this is not yet a general production
release. See
[portable installation](DEPLOY.md#portable-docker-first-installation) for HTTPS,
image verification and selection, operation, backups, and the remaining
acceptance limits.

Administrators can download a redacted diagnostics bundle via **Problem melden** or
`bash scripts/self-host.sh diagnose`; see [diagnostics](DEPLOY.md#diagnostics-and-reporting-a-problem).

### Local development

Prerequisites: uv, Node 22, Docker (for the test database only), and Poppler for the
workers (no Tesseract: documents are read by the organization's models); see
[CONTRIBUTING.md](CONTRIBUTING.md#development-environment).

Install both dependency sets:

```bash
cd backend && uv sync --extra dev --extra ops
cd ../frontend && npm ci
```

Back in the repository root, start the test database and the local app:

```bash
docker compose -f infra/docker-compose.declaration-test.yml up -d
scripts/dev-local.sh
```

The launcher starts the API (`:18000`), the UI (`:13000`), the invoice worker, the
declaration worker and, when its health check passes, the inbox worker. Stop it before
running tests, which reset the shared test database. `make help` lists the targets:

```bash
make lint
make test
```

`make test` is the whole suite before a merge; while iterating, run single files as
described in [Running the tests](CONTRIBUTING.md#running-the-tests). See
[CONTRIBUTING.md](CONTRIBUTING.md#development-environment) for prerequisites, ports, PDF
tools, test environment, and contribution checks.

Request IDs correlate error displays, response headers and logs; optional scrubbed
error tracking is [off by default](DEPLOY.md#request-ids-and-optional-error-tracking).

## Status and roadmap

The MVP for in-house use is complete. The hosted service runs on the hosted server, using the
portable installer and the [hosted deploy workflow](DEPLOY.md#hosted-server); public
registration is not open, and the legal obligations for a public launch are tracked in
[#26](https://github.com/itskeKs/verwalino/issues/26). Open work is ordered by the
[outcomes in the roadmap](docs/roadmap.md#outcomes); tier labels mark urgency: `tier:1` launch
blockers, `tier:2` before launch, `tier:3` after launch.
See the [roadmap](docs/roadmap.md), [feature status](docs/feature-status.md), and
[open domain questions](https://github.com/itskeKs/verwalino/issues?q=is%3Aissue%20is%3Aopen%20label%3Aquestion).

## Documentation

| Goal | Start here |
| --- | --- |
| Install and operate | [Deployment](DEPLOY.md), [operations](docs/operations/) |
| Understand the architecture | [Architecture](docs/architecture.md), [ADRs](docs/adr/) |
| Domain design (2026-06 drafts) | [Voucher flow](docs/m2-gobd-belegfluss.md), [operating costs](docs/m3-abrechnungs-engine.md), [WEG](docs/m4-weg-abrechnung.md), [payments](docs/m6-zahlungen-mietkonto.md) |
| Manage passwords and users | [Users and access](docs/operations/users-and-access.md) |
| Maintain master data | [Master data and selectors](docs/operations/selector-pages.md) |
| Manage tenancies and rent | [Tenancies, rent changes, deposits, ownership](docs/operations/tenancies-and-rent.md) |
| Import bank files and handle payments | [Bank, CSV lists, dunning, rent figures](docs/operations/bank-and-payments.md) |
| Prepare statements | [Heating, batch runs, advance proposals, annual figures, plans](docs/operations/statements.md) |
| Manage WEG levies and invitations | [WEG operations](docs/operations/weg.md) |
| Record meters and consumption | [Meters and readings](docs/operations/meters.md) |
| Handle tasks, documents and exchanges | [Tasks, documents, letters, mail, DATEV, SEPA, CSV import](docs/operations/tasks-and-documents.md) |
| Process invoices and declarations | [Invoice extraction](docs/operations/invoice-extraction.md), [declaration imports](docs/operations/declaration-imports.md) |
| Change Verwalino | [Contributing](CONTRIBUTING.md), [repository rules](AGENTS.md), [design contract](DESIGN.md), [executable scenarios](features/README.md) |
| Track work | [Roadmap](docs/roadmap.md), [feature status](docs/feature-status.md) |
| Work on the public website | [Website guide](website/README.md) |

The whole map is [docs/README.md](docs/README.md).

## Getting help

- **A self-hosted installation does not start or behave:** run
  `bash scripts/self-host.sh doctor`, then `bash scripts/self-host.sh diagnose` (or
  **Problem melden** in **Benutzer**, administrators only) for a redacted diagnostics bundle
  to attach to an issue by hand ([diagnostics](DEPLOY.md#diagnostics-and-reporting-a-problem)).
- **A bug, a question or a missing feature:** search the
  [issues](https://github.com/itskeKs/verwalino/issues), then open one.
- **A vulnerability:** do not open an issue; use the private route in [SECURITY.md](SECURITY.md).

## Contributing

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md), then use
the [issue templates](.github/ISSUE_TEMPLATE/). Work comes from issues written as
specs; one issue is one pull request.

## License

GNU Affero General Public License v3.0, see [LICENSE](LICENSE). Anyone who runs a
modified Verwalino as a service must offer its source to the users of that service.
