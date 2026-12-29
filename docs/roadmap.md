# Roadmap

Verwalino is a property-management app for rental management, homeowners' associations (WEG) and
individual unit management (SEV). The software is German; the documentation is English.

**Goal:** Verwalino runs end to end in two ways from one image — installed by anyone on their own
server or laptop, and offered free as a hosted service where each property-management company
signs up and gets its own isolated organization.

The MVP for in-house use is complete (tasks T00–T57; history in git, `git log -- docs/mvp.md`).
What exists today: [feature-status.md](feature-status.md).

## How work is tracked

- Every piece of work is a GitHub issue written as a spec
  ([template](../.github/ISSUE_TEMPLATE/task.md)): What → Why → Proposed change → User check →
  Acceptance → Out of scope. One issue, one PR; `Closes #N` only when every acceptance box is done.
- The order of work follows the [outcomes](#outcomes), in the order of that section, and the labels
  `outcome:<id>` on the issues; the lines under an outcome are the rules for its issues.
- Read one issue with `gh issue view N -R itskeKs/verwalino`; list a milestone with
  `gh issue list -R itskeKs/verwalino --milestone "<title>"`.
- Failing nightly scenarios are listed in one collected issue with the label `scenario`, rewritten
  by every run and closed when no mode lists a failure any more; `@known-flaky` scenarios are excluded
  ([rules](../features/README.md#failure-issues)). The hosted canary has an issue of its own
  ([template](../.github/ISSUE_TEMPLATE/scenario-failure.md)).

## Milestones

### 1 Foundation: gates and specs

1. #1 Quality gates — Makefile, pre-commit hook, ruff, GitHub Actions
2. #2 Executable specs with pytest-bdd (pilot)
3. #3 English documentation, this roadmap, issue-based tasks
4. #4 Organization isolation sweep over every API route
5. #44 Area-scoped agent rules for Claude Code, Cursor and Codex
6. #45 DESIGN.md — the frontend design contract
7. #5 Migrate browser acceptance scripts to features

### 2 Self-hosting ready

1. #6 Clean-host acceptance of the portable installation (T58 remainder)
2. #7 Publish signed multi-arch image to GHCR
3. #10 Backup and restore commands
4. #9 Update with automatic backup and rollback
5. #8 First-run setup in the browser with a one-time token
6. #11 Doctor command
7. #12 One-line installer and install guide
8. #13 Nightly install matrix

### 3 Scenario evals and reporting

1. #14 Nightly scenario run with a machine-readable report
2. #15 File failures as deduplicated issues
3. #16 Request IDs and error tracking
4. #17 Redacted diagnostics bundle and „Problem melden“

### 4 Hosted offering

1. #18 Deployment mode switch hosted|selfhost
2. #20 Rate limiting and lockout for login and signup
3. #19 Self-service signup with email verification
4. #21 Password reset by email
5. #22 Per-organization quotas and AI budget
6. #23 Organization data export and account deletion
7. #42 First hosted server (Contabo) with off-site backup (Hetzner Storage Box)
8. #25 Staging environment and hosted canary
9. #24 Website with legal pages
10. #26 Legal obligations before a public hosted launch (decision)

### 4b Tenant portal

Built right after the hosted launch, before the remaining domain gaps:

1. #41 Tenant portal

### 5 Domain gaps

Remaining property-management features from the gap list in
[feature-status.md](feature-status.md#gaps):

1. #35 Inbox review chain runs end to end in operation
2. #34 Anlage V mapping for the per-property year overview
3. #36 Maintenance reserve ledger
4. #67 Separate operating-cost and heating advances per lease
5. #68 Settlement period configurable per property
6. #69 Dunning fees per organization and optional default interest
7. #70 Security deposit in up to three installments
8. #71 VAT-liable letting per unit (§ 9 UStG)
9. #72 Input VAT apportionment (Vorsteueraufteilung)
10. #73 One permissions area and activated source access protection
11. #37 Lease template and handover protocol
12. #38 Security deposit interest credits (after #70)
13. #39 Photos for properties and units
14. #40 Automatic bank retrieval (PSD2/FinTS)

### 6 Later domain gaps (from #197)

Each item becomes an issue only when the owner picks it up:

1. Budgetplan per Erhaltungsmaßnahme (§ 21 WEG): funding kind (reserve, levy, loan, saving), cost bearing and the approving owners and MEA per measure
2. Voting principle, quorum and Umlaufbeschluss (§§ 23, 25 WEG): per-owner votes instead of counts
3. Untergemeinschaften: costs, plans, reserves and resolutions scoped to a subcommunity with its own MEA denominator
4. Settlement groups across properties (Wirtschaftseinheit) and property-specific distribution keys
5. Tickets and maintenance planning: damage reports with contractor, status and due date; maintenance contracts with intervals and a device register
6. Inbound e-mail (IMAP) into the Posteingang: attachments adopted as documents, matched to a person
7. Postal dispatch API with letter status for statements and dunning notices (hosted offering)
8. Leasing pipeline: vacancies, leases ending within 90 days, prospects, self-disclosure form with Art. 13 GDPR text
9. Monthly owner report for rental management: rent received, costs, fee and reserve per owner, in German and English
10. Owner portal, and change proposals from the portals with staff approval (after #41)
11. Outbound XRechnung / Dauermietrechnung for VAT-liable commercial leases (after #71)

## Outcomes

### selfhost-install: An operator installs Verwalino on their own server or laptop with one command, creates the first organization in the browser, keeps the data in a host directory they can back up, and receives password-reset and invitation mails.

- #6 requires #63
- hold until the owner resumes the self-hosting work

### org-lifecycle: An administrator exports the organization's data, restores it on another installation however large the archive is, and has the organization erased on leaving, with retention and erasure dates that hold across the turn of the year. [release-critical]

- #23 check after #1107 #1295 #1293 #1340 #1346 #1363 #1364 #1366 #1369
- #1295 check after #1334 #1335 #1336 #1337
- #1107 reconcile
- #1335 requires #1334
- #1336 requires #1335
- #1337 requires #1334 #1335
- hold #1346 until the owner confirms the split into two PRs

### access-and-isolation: An administrator invites colleagues and signs them in with the right role, and no role, session or database path lets anyone read another organization's data, keys or sign-in addresses. [release-critical]

- #918 check after #1393 #1394 #1395 #1396 #1397 #1398
- #1394 requires #1393
- #1395 requires #1393
- #1396 requires #1393
- #1397 requires #1393
- #1398 requires #1393
- #1342 reconcile
- hold #759 until the owner decides the default of the Datenbereich checkbox
- hold #135 until the hosted-launch outcome is released

### hosted-launch: A property-management company reads the legal pages on the public website, signs up on the hosted service and works in its own organization on a server that is provisioned, monitored and covered by the signed legal documents. [release-critical]

- #24 reconcile
- #24 requires #26
- #441 reconcile
- #634 reconcile
- hold #26 until counsel has reviewed the drafts of PR #582 and the owner decides
- hold #42 until the owner has the Contabo AV-Vertrag, the managed backup and a restore drill in place
- hold #25 until the owner has set the staging DNS, the secrets and the canary organization
- hold #783

### declaration-import: A manager uploads a declaration of division, follows the import in German, settles conflicts against the cited page and applies the verified property data, on the model the organization configured and with every paid answer accounted for. [release-critical]

- #839 reconcile
- #846 reconcile
- #459 reconcile
- #484 reconcile
- #487 reconcile
- #1596 requires #1594 #1593
- #1597 requires #1594

### tenant-settlement: A manager calculates, finalizes and corrects the operating-cost statements of tenants with every share and cent right, and the rent account agrees with them. [release-critical]

- #1142 requires #1138

### weg-unit-claim: An administrator charges the co-owners of one unit as one party, with one claim per unit in the Wirtschaftsplan, the special levy and the Jahresabrechnung and its PDF. [release-critical]

- #1051 check
- #1129 requires #1128
- #1130 requires #1128 #1129
- #1131 requires #1128
- #1132 requires #1128
- #1133 requires #1128 #1131 #1132
- ship together #1128 #1129 #1130

### weg-year-statement: A manager prepares, finalizes and corrects the Jahresabrechnung and the Vermögensbericht of a WEG, with the maintenance reserve ledger right to the cent after every correction and take-back. [release-critical]

- #903 reconcile
- #905 requires #903
- #1158 requires #1140 #1142

### weg-plans-resolutions: A manager adopts a Wirtschaftsplan, a special levy and the owners' resolutions of a WEG, books the Hausgeld from the plan, and every payment settles the right open claim. [release-critical]

- hold #766 until the owner decides whether a levy follows an ownership correction after the settlement is final

### dunning: A manager sends tenants and owners a reminder with the right level, fee, interest and payment destination, and the notice names exactly what is overdue. [release-critical]

- #331 reconcile
- hold #415 until the Bundesbank publishes the base rate valid from 01.01.2027

### inbox-invoices: A manager drops invoices into the inbox, sees what was read and what a restart can do, and confirms the cost.

### everyday-usability: A user reads German amounts, labels and errors on every page, at desktop width and at 360 px, and every action reports its real outcome without technical text or timeouts.

- #637 reconcile
- #637 requires #636

### master-data: A manager records properties, units, owners and leases with German area and share notation and finds them again after saving, searching or going back.

### bank-payments: A manager imports or retrieves bank statements, reviews each transaction and its allocation on desktop and phone, and collects Hausgeld by SEPA direct debit.

- #361 reconcile

### lease-domain-gaps: A landlord splits a deposit into installments and records its interest, lets a unit with VAT, raises a rent under § 558 BGB, and issues a fully worded lease contract.

- #38 requires #70
- #72 requires #71
- hold #120 until the owner has sourced the contract clauses and had them reviewed

### design-rollout: A manager works from the new work overview through the core journeys, from the property register to the declaration review, the reminder draft and the statements.

- #1401 check
- #1402 requires #1400
- #1403 requires #1400
- #1404 requires #1400
- #1405 requires #1400
- #1406 requires #1400

### maintainer-tooling: A maintainer merges a change on a green gate, and CI, the nightly scenario run, the scripts and the guards report only real failures.

- #648 requires #640

### tenant-portal: A tenant and an owner sign in to a portal and see the statements, lease documents and accounts that became final after their invitation.

- hold until the hosted-launch outcome is released
- #41 check
- #1314 requires #1313
- #1315 requires #1314
- #1317 requires #1315
- #1318 requires #1317
- #1319 requires #1318
- #1320 requires #1318
- #1321 requires #1320
- #1322 requires #1321
- #1323 requires #1322
- #1324 requires #1323
- #1325 requires #1324
- #1327 requires #1323 #1326
- #1328 requires #1320 #1322
- #1329 requires #1324 #1327

### ai-assistance: A manager gets proposals from documents and from last year's figures (a task with its deadline from a letter or contract, a tenancy from a lease contract, an agenda and old resolutions for a meeting, deviations before a cost or statement is confirmed), and nothing is saved before the manager confirms it.

- #1587 requires #1585
- #1588 requires #1585 #1098

## Open decisions

Only the owner can decide #26 (legal obligations before a public hosted launch, milestone 4).
