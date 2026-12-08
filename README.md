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

> **Project status (2026-11-01): not working as intended.** Verwalino is in active
> development and does not yet work end to end the way it should. Expect broken or
> incomplete workflows; do not rely on it for real property management until this notice
> is removed. The hosted instance and the published releases exist to test the deployment
> path, not the product. What exists and in which state: [docs/feature-status.md](docs/feature-status.md);
> open work: [issues](https://github.com/itskeKs/verwalino/issues). A full functional
> walkthrough of every screen and process follows once the open issues are fixed.

Verwalino is a property-management web app for rental management, homeowners'
associations (WEG), and individual unit management (SEV). It is intended for small
and mid-size property managers and private landlords in Germany. The UI is German.
One Docker image supports self-hosting; a free hosted offering with an isolated
organization per company is [planned](docs/roadmap.md).

| Dashboard | Property list |
| --- | --- |
| ![Dashboard with rent figures and due tasks](docs/assets/design/dashboard-desktop.png) | ![Property list](docs/assets/design/list-objekte-desktop.png) |

Screenshots show demo data.

## Features

- **Access and organization:** login, user administration, admin/clerk/read-only
  roles, password changes and session revocation, personal Klar/Warm design
  settings, management mandates, and a
  dashboard with deadlines, due tasks, and monthly rent figures.
- **Properties and units:** rental, WEG, SEV, and mixed properties; unit areas and
  co-ownership shares (MEA); meters and readings; CSV master-data import;
  AI-assisted declaration-of-division import and property knowledge with sources
  (the import and the optional Q&A stay off until an organization administrator
  configures a provider; browsing and search of approved knowledge need no model; see
  [AI features](#ai-features)).
- **People and tenancies:** contacts, tenant and owner profiles, vendors, leases,
  tenant and owner changes, and effective-date rent history with graduated
  (Staffelmiete) and index-linked rent (Indexmiete).
- **Tenant ledger, bank and payments:** day-accurate expected charges, tenant
  ledgers and the Hausgeld account of each WEG unit, payment booking and reversal, CSV/CAMT bank-file import with
  previews, match suggestions and split booking, and SEPA monthly rent files.
- **Vouchers and costs:** cost entry and confirmation, BetrKV categories, voucher
  upload and cost adoption, e-invoice XML extraction and model-assisted reading of scanned invoices, clarification cases,
  and GoBD immutability, reversal, and correction.
- **Operating and heating cost statements:** calculation, finalization, PDF and
  corrections; allocation keys, pro rata and vacancy; property batch drafts,
  advance-payment proposals, and internal heating allocation or external billing.
- **WEG:** economic plans and prior-year proposals, annual settlements and PDFs,
  paid owner contributions (Hausgeld), asset reports, special levies, day-accurate
  owner changes, meetings, minutes, resolution register, and invitation PDFs.
- **Dunning, deadlines, tasks:** three dunning levels, organization-specific fees and optional automatic default interest,
  selected draft batches, a derived deadline monitor, and tasks with follow-ups
  from property and unit pages and on the dashboard.
- **Documents, communication, reports:** property/unit/person documents, letter
  templates and recipient PDFs, email dispatch when SMTP is configured, CSV and
  DATEV exports, and GDPR access on screen.

Partial and missing features are listed in [Gaps](docs/feature-status.md#gaps).
Usage notes and operational limits are linked in the documentation table below.

## AI features

Three features use a language model. All stay off until an organization
administrator configures a provider in Einstellungen. There is no
application-owned key and no automatic fallback to another provider.

- **Declaration-of-division import:** upload the Teilungserklärung as PDF. A
  fixed pipeline runs a local precheck, has a model read every page without a
  text layer (the reading model you choose in Einstellungen; no local text
  recognition), then inventory, core and rule extraction with the extraction
  model, reconciliation, local validation and one bounded vision recheck
  pass. It proposes units, co-ownership shares and rules. It is not an
  autonomous agent: the model has no tools and cannot change data.
- **Invoice reading:** an invoice PDF without structured data (a scan or an
  ordinary PDF) is read by the organization's two models: the reading model for pages
  without a text layer, then the extraction model for the invoice fields and a
  proposed cost category. XRechnung and ZUGFeRD invoices are read locally and
  never sent. An invoice is sent only after the organization confirmed the
  provider for invoices; every request counts towards the monthly limit and
  an invoice shows its own usage. Nothing is posted without a person
  ([invoice extraction](docs/operations/invoice-extraction.md)).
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
  self-hosted) and Anthropic, with one model per organization and an encrypted
  key. Tokens and cost are reserved before each call, with per-run caps and an
  optional monthly limit. For models without a known price the money limit is
  not enforced; token, attempt and time bounds still apply.
- **Evals:** a deterministic offline suite runs ten synthetic and redacted
  cases with fake providers and reports, among others, invalid-citation
  acceptance, unsupported answers, blocker recall, tenant leakage and retrieval
  recall. It runs in CI with the backend tests.

**Not established yet:** no model is marked as evaluated. Live extraction
quality, vision input and Q&A acceptance are tracked in
[#399](https://github.com/itskeKs/verwalino/issues/399), and the Anthropic
transport has not been validated live. The evidence check confirms that a quote
appears on the cited page; whether it supports the value is the reviewer's
call. Details: [declaration imports](docs/operations/declaration-imports.md),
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
For a new server with a domain, use `bash scripts/self-host.sh init --https <domain>`
before the first start; DNS and public TCP ports 80/443 must be ready for Caddy.
These are the two modes today: local HTTP and HTTPS with the bundled Caddy. A mode for an installation
behind a reverse proxy you already run is planned
([#882](https://github.com/itskeKs/verwalino/issues/882)).
An installation made by `install.sh` of a release up to v0.5.0 needs a fixed helper (`scripts/self-host.sh`) or a workaround before `backup`,
`restore` and `update` work; read
[Installations made with a release up to v0.5.0](DEPLOY.md#installations-made-with-a-release-up-to-v050)
first.
Back up with `bash scripts/self-host.sh backup [--out DIR]` and recover with `stop`, then
`restore FILE [--yes]`; keep `.env.selfhost` separately
([backup and restore](DEPLOY.md#portable-backup-and-restore)).
Use `bash scripts/self-host.sh update [--image REGISTRY/IMAGE@sha256:DIGEST] [--yes]`
for a reviewed upgrade with a retained backup and recovery on failure
([update and recovery](DEPLOY.md#portable-update-and-recovery)).
If setup or startup fails, run `bash scripts/self-host.sh doctor` first; it prints German next steps and
exits 1 on blockers ([diagnostics](DEPLOY.md#portable-troubleshooting-start-with-doctor)).

The portable stack includes the declaration worker; AI import and AI Q&A stay off until an
organization administrator configures a provider (see [AI features](#ai-features)). It ships
without SMTP. The declaration worker also processes invoices, with the organization's own models and only after its opt-in; manual
voucher processing always works. An optional inbox worker (compose profile `inbox`)
processes intake documents locally; see [DEPLOY.md](DEPLOY.md#inbox-worker) and the
[inbox review chain](docs/operations/inbox-review-chain.md). Database and documents live in named volumes:
back up the private configuration, database, and documents together. A signed
multi-arch image on `ghcr.io/itskeks/verwalino` is published and can be pulled without a login.
The clean-host acceptance of this path, started from `install.sh` on a fresh VM, is not claimed yet
([#6](https://github.com/itskeKs/verwalino/issues/6)), and this is not yet a general production
release. See
[portable installation](DEPLOY.md#portable-docker-first-installation) for HTTPS,
image verification and selection, operation, backups, and the remaining
acceptance limits.

Administrators can download a redacted diagnostics bundle via **Problem melden** or
`bash scripts/self-host.sh diagnose`; see [diagnostics](DEPLOY.md#diagnostics-and-reporting-a-problem).

### Local development

`scripts/dev-local.sh` needs Poppler for the invoice and inbox workers (no Tesseract: documents are read by the organization's models); see [CONTRIBUTING.md](CONTRIBUTING.md#development-environment).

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

The launcher starts the API, UI, and invoice worker. Stop it before running tests,
which reset the shared test database:

```bash
make test
```

See [CONTRIBUTING.md](CONTRIBUTING.md#development-environment) for prerequisites,
ports, PDF tools, test environment, and contribution checks.

Request IDs correlate error displays, response headers and logs; optional scrubbed
error tracking is [off by default](DEPLOY.md#request-ids-and-optional-error-tracking).

## Status and roadmap

The MVP for in-house use is complete; this release targets migration `0148`.
The hosted instance is being set up on the hosted server (#6), using the portable
installer and the [hosted deploy workflow](DEPLOY.md#hosted-server).
Next: self-hosting ready → scenario evals → hosted offering → domain gaps.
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

## Contributing

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md), then use
the [issue templates](.github/ISSUE_TEMPLATE/). Report vulnerabilities according to
[SECURITY.md](SECURITY.md).

## License

GNU Affero General Public License v3.0, see [LICENSE](LICENSE). Anyone who runs a
modified Verwalino as a service must offer its source to the users of that service.
