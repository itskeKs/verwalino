# Executable specifications

The happy path of a behaviour, and the few scenarios a user would describe, live here as
Gherkin `.feature` files. They are run by pytest-bdd, so a spec that no longer holds fails
the build like any other test. API features and opt-in browser features share the same step library.

## Feature file or unit test?

| Goes into a `.feature` file | Stays an ordinary unit test (next to the code) |
|---|---|
| What a user would tell a colleague: "I preview the statement, then import it" | Validation, boundary values, malformed input |
| The happy path and the one or two scenarios that define the behaviour | Error handling, permissions per role, races, retries |
| Observable through the HTTP API or the real browser UI | Anything that needs a service, a model or the database directly |

Rules for a feature file:

- Plain English, user-level language: no ids, status codes, table names or JSON. Say "is not
  found", not "answers 404"; the step decides what that means.
- Deterministic: no external network, no LLM, no clock-dependent data. Mail acceptance
  uses only the disposable local Mailpit SMTP service and HTTP API described below.
- Short: a handful of scenarios. If a scenario needs a long list of cases, it is a unit test.
- One feature per file, named after the behaviour in `snake_case`: `bank_statement_import.feature`.
  The title line is `Feature: <same words>`; the paragraph under it states the rule in prose.
- Scenario names are sentences that read as claims ("Importing the same statement again adds
  nothing"). They become the test names and the names in failure reports.

## Running

Start the shared test inbox once, without restarting the database:

```sh
docker compose -f infra/docker-compose.declaration-test.yml up -d mailpit
```

Leave Mailpit running for other worktrees. `scripts/test-env.sh` exports
`HV_SMTP_HOST=127.0.0.1`, `HV_SMTP_PORT=1025`, `HV_SMTP_SECURITY=plain`,
`HV_SMTP_FROM=verwaltung@example.invalid`, empty SMTP credentials, and
`VERWALINO_MAILPIT_API=http://127.0.0.1:8025`. Both ports bind only to loopback;
the inbox UI and API require no authentication. The Make targets source this file.

```sh
# One subshell owns the shared test database for this run (a direct pytest run refuses without the lock).
( . scripts/testdb-lock.sh bdd-run && . scripts/test-env.sh \
  && cd backend && uv run --locked --extra dev --extra ops pytest tests/bdd -q )
# Add -k "same_statement" to select one API scenario.
```

The API specs also run as part of the whole suite (`pytest` collects `tests/`).
Browser scenarios are skipped unless `--run-browser` is supplied; use the target below.

### Deployment modes

`HV_DEPLOYMENT_MODE` selects the same validated backend policy for scenarios as for
the application. It defaults to `selfhost`; invalid values fail before collection.
Run the selfhost API suite with `make test-bdd`. Run `@hosted` scenarios locally
with `make test-bdd-hosted` (equivalent to `HV_DEPLOYMENT_MODE=hosted make test-bdd`);
the application under test runs with `HV_DEPLOYMENT_MODE=hosted`. Both targets own the
shared database lock; do not wrap them in another lock acquisition.

An untagged scenario holds in both modes. Tag a feature or scenario `@selfhost` or
`@hosted` only when its claim depends on that mode. The BDD collection hook skips
the opposite mode with `Requires <mode> deployment; running in <other mode>` as
the reason. `first_run_setup.feature` is selfhost-only; `hosted_setup.feature`
checks that an empty hosted installation never offers setup.
`second_factor_cooling_off.feature` is hosted-only: an account whose second factor was reset
while the organization is in the cooling-off period of its deletion enrols and revokes the deletion.
`self_service_signup.feature` is hosted-only and verifies the emailed confirmation
and subsequent login through real SMTP to Mailpit. The shared `mailpit` fixture in
`backend/tests/bdd/mailpit.py` clears the inbox before each requesting scenario and
polls for up to three seconds. It reads `/api/v1/messages` and
`/api/v1/message/{id}` to assert recipient, sender, subject and the confirmation link's
token; confirmation then uses that emailed token. Missing configuration or an unreachable
API fails the scenario with setup instructions, never skips it. The helper is reusable
for other mail acceptance scenarios; FakeSMTP remains for mail-service unit tests.
`password_reset.feature` is untagged and verifies recovery through Mailpit, the emailed reset token, confirmation mail and old-session revocation in both modes.
Organization isolation scenarios run in both modes. `organization_quotas.feature` is
hosted-only: it signs up separate organizations for the exhausted property allowance,
the scaled storage boundary and quota-usage isolation. A fixture checks shared Alpha/Beta
usage before and after each quota scenario, including failures, and closes its own clients.
It fills storage through the real upload API and verifies the German refusal. Files and
database records use the ordinary services; signup mail uses local Mailpit.
The organization-isolation feature reuses one set of property, person and bank
account records per organization: its scenarios only read them or attempt refused
foreign mutations. The session fixture enforces shared property headroom.
In a local hosted run the `world` fixture also clears the domain records scenarios created
(properties and everything below them) once before the first scenario of each feature;
organizations, users, memberships and mandates stay. Features therefore do not add up to
the free-plan cap of 20 properties. A feature whose scenarios together create more than the
allowance (`weg_settlement.feature`, `maintenance_reserve_ledger.feature`, `special_levy.feature`
with its browser scenarios) requests the `period_data_cleanup` fixture, which releases the same
records after every scenario. A feature whose
scenarios reuse one set of records (organization isolation) must not.
At the end of a local hosted run, a guard requires at least two free property
slots in each shared organization. It reports both final counts and peak counts
with the scenario name, sampling before fixture cleanup can empty the tables.
Fresh-installation scenarios use an isolated rollback-only transaction and are
excluded from shared-count sampling.
No external network or model call is involved.
`@browser` remains a separate opt-in tag. The browser runner passes the selected mode to its
app process; in hosted mode it also passes the fixed test hostname `browser.example.test` as
`HV_PUBLIC_HOST` and the `HV_SMTP_*` values of `scripts/test-env.sh`, which hosted mode requires at
startup, and its one sign-in answers the second-factor code step with a factor that exists only for
that sign-in. A scenario that signs in another user in hosted mode gives that user a factor for the
scenario's length (`world.give_second_factor`, or `confirmed_second_factor` in a fixture) and mints
its session, because one factor accepts one code per 30 seconds; a scenario about the sign-in itself
answers the code step once. `HV_DEPLOYMENT_MODE=hosted make test-browser` therefore runs the browser
scenarios in hosted mode; `property_listing.feature` is `@selfhost` because its 55 properties exceed
the hosted allowance of 20. Browser scenarios do not send mail; the backend shards, the hosted scenario jobs and the nightly workflow provision
the same digest-pinned Mailpit service for the mail scenarios.

**Where each mode runs.** Changing the pytest process's mode only selects tags; the
application under test has to run in the same mode. The portable installer starts only
selfhost servers, so hosted scenarios run on the local stack, where the app, the database
fixtures and Mailpit sit in the pytest process's reach.

| Where | selfhost | hosted |
|---|---|---|
| Developer machine | `make test-bdd`, `make test-browser`, `make test-scenarios-report` | `make test-bdd-hosted` (API scenarios), `HV_DEPLOYMENT_MODE=hosted make test-browser` and `HV_DEPLOYMENT_MODE=hosted make test-scenarios-report` |
| PR CI (`tests-on-pr.yaml`) | `Backend shard n/8` (`make test-backend`, including the `@selfhost` scenarios) and `Browser shard n/8` (`make test-browser`, split by `backend/.test_durations_browser`; result job `Browser`) | `Backend hosted scenarios n/4` (`make test-bdd-hosted`: `@hosted` and untagged scenarios, own Postgres and Mailpit) |
| Nightly (`nightly-scenarios.yaml`) | leg `selfhost`: all API and browser features against the installer's stack; `@hosted` scenarios skip by mode and the ones that need local fixtures skip by target (see [external targets](#external-disposable-targets)) | leg `hosted`: all API and browser features through `make test-scenarios-report` on the local stack in hosted mode, with Postgres and Mailpit |

The `save_lifecycle.feature` browser journey saves units, people, profiles, leases and bank
accounts and assigns a receipt at desktop and 360 px. It pauses each real post-save read to
check retained content and either master-data scroll position or bank confirmation focus,
then verifies the new values without a manual reload.
Its delayed-editor examples confirm contact-editor invalidation after a structured access refusal
and a second bank edit against the last confirmed account data. The
[`post_import_assignment` journey](journeys/post_import_assignment.feature) imports sixty receipts
through the UI, assigns a lower row on the import page and requires a focused, visible confirmation
under the same filter at 1280 and 360 px. On the phone, returning from review before booking
restores the row focus and statement position.
The [`mobile_navigation` feature](mobile_navigation.feature) checks closed-drawer Tab focus,
Escape, focus containment, route/close/backdrop dismissal, and static desktop navigation across
767/768 px, including automatic focus after a closed mobile toggle disappears at 768 and 1280 px.
Its synthetic captures use the existing `VERWALINO_CAPTURE_DESIGN=1` opt-in.

## How the step library is organised

- `features/<name>.feature` - the spec.
- `backend/tests/bdd/test_<name>.py` - binds a feature (`scenarios(<absolute path>)`, or
  `@scenario()` for single scenarios); a module may bind several files. No logic. A feature or
  scenario that no module binds is never run, so `backend/tests/bdd/test_feature_binding.py` fails
  with `<file>: <scenario>` for each one. It reads what pytest-bdd bound, so the verdict is the
  same alone, under `-k` and in any shard.
- `backend/tests/bdd/steps/` - the shared step library, one module per area
  (`common.py`, `organization.py`, `password.py`, `setup.py`, `bank_import.py`, plus `records.py` for
  master data created through the API and `browser_*.py` for browser journeys). Each `Given`/`When`/`Then` phrase is defined once
  and may be used by every feature, so phrase patterns must stay unique. Reuse a phrase
  before inventing a new one.
- `backend/tests/bdd/world.py` - `World`, the per-scenario state (who is signed in, the last
  answer, records created so far) and a synchronous facade over the async test clients.
- `backend/tests/bdd/conftest.py` - the `world` fixture, the registration of the step
  modules, and the hook that names scenario and step in a failure.

API steps talk to the app only through the HTTP API with the clients from
`backend/tests/conftest.py` (real FastAPI app, real database, row-level security). They do
not call services directly. Steps are plain functions: pytest-bdd does not await
`async def` steps, so `World` runs requests on the event loop of the test's async fixtures.

## When a scenario fails

The failure names the scenario and the step, for example:

```
E   AssertionError: GET /api/properties/<id> answered 200: {...}
E   Scenario: A property of another organization cannot be opened by its id
E   Step: Then the property is reported as not found  (features/organization_isolation.feature:24)
```

Fix the behaviour or, if the behaviour was changed on purpose, change the sentence in
the feature file in the same commit. The nightly run keeps the failures in one collected issue
as described below.

## Scenario reports and nightly runs

`make test-scenarios-report` runs **all API and browser features** against the local
stack and writes `report/scenarios.json` and `report/summary.md`. It owns the shared
DB lock and stops its API/Vite processes, like `make test-browser`. Install the
browser prerequisites below first. `report/` is ignored by Git. For API-only runs,
hold the lock as shown above and add `--scenario-report /tmp/scenario-report` to
pytest; browser scenarios appear as skipped unless `--run-browser` is supplied.

Compared with pytest-bdd's built-in `--cucumberjson`, this reporter adds a portable
artifact index and run metadata. It also records skip reasons and setup errors
and writes `summary.md` for readable job summaries.

The plugin `backend/tests/bdd/report.py` is loaded by the backend conftest (or
explicitly with `-p tests.bdd.report` in a standalone pytest suite). Its JSON shape is:

```text
run: {started, finished, git_sha, mode, target_url?, runner}
scenarios: [{feature, scenario, tags, outcome, duration_s, error,
             steps: [{keyword, name, outcome, duration_s, error}], artifacts}]
```

`target_url` records the external or local browser origin; API-only local runs
omit it. Times are UTC ISO 8601; durations are seconds. Outcomes are `passed`,
`failed`, or `skipped`. Scenarios are ordered by feature file, source line and example id;
outline names and steps contain the rendered example values. Tags and artifact
paths are sorted. Each scenario occupies one Markdown table row in `summary.md`.
`error` is null or `{type, message}`; scenario errors also record setup/teardown
failures and skip reasons. Step errors provide the stable error kind for the
`feature::scenario::step::error kind` fingerprint. Unexecuted steps are skipped.
Artifacts use paths **relative to the report directory**, so a downloaded artifact
remains portable. Failing API scenarios include `last-response.json` with the last
remembered response body (no request bodies, headers or cookies). Browser failures
also include a screenshot, `trace.zip` and available local backend/Vite logs.
Traces are discarded on success. There is no synthetic Vite log for a built self-host image.

### Failure issues

After uploading the report, the nightly workflow runs
[`scripts/scenario_issues.py`](../scripts/scenario_issues.py). It keeps **one collected issue**
for every failing scenario: titled "Nightly scenarios: failing scenarios", labelled `scenario`
and found by the marker line `<!-- scenario-fingerprint: collected -->` in its body. There is
never more than one open collected issue and no issue per failure.

The script groups failed steps by `feature::scenario::step::error kind`, hashes that string with
SHA-256 to a stable 16-character token and lists one line per token in the body: the token, the
scenario, the failing step, the error kind, the modes it fails in, the date it was first seen and
the identity of its scenario (short hashes of the feature and of the feature and scenario name).
The error kind is the structured exception class; if absent, it is the first error line with ids,
numbers, paths, timestamps and request ids normalized. Setup/teardown failures use the scenario
error and a `setup/teardown` step. Browser/API variants with the same fingerprint are one line.

Every run rewrites the body: the run URL, date and mode, and the list. A failure that still fails
keeps its first-seen date (carried over from the previous body), and one that returns after
leaving the list starts again. The two nightly legs (`selfhost` and `hosted`) update only the
lines of their own mode and keep the other leg's. The full error text of the failures that are new in a run goes
into one comment of that run, not one per failure; all of it together is capped at 20,000 original
characters, split between head and tail per failure with a marker counting omitted characters and
pointing to the full run artifact. Body and comment stay below GitHub's 65,536-character limit.
When the lines do not all fit, the last ones lose their description and keep the token, the modes
and the first-seen date (the description shows only `…`), so the next run and the other leg still
know them; only lines beyond even that are counted in a closing line. The body also carries one
fixed line with the `make test-scenarios-report PYTEST_ARGS="-q -k …"` command that reproduces a
listed scenario locally.

A mode leaves a line only on evidence about that scenario in the run of that mode. The report
cannot tell a scenario that was skipped by mode or target from one that a stopped run (timeout,
cancel, collection error) never reached, so a skipped row is never evidence:

- The scenario ran whole (every row passed or failed, a passed one with every step run) and the
  line's fingerprint is not among its failures now: it passed or fails differently, and the mode
  leaves the line. A failure with a new fingerprint gets a line of its own with today's date.
- The scenario has a skipped row: its lines stay untouched.
- The scenario is not in the report: it was removed or renamed, and the mode leaves the line, only
  when some scenario ran and no row of the line's feature was skipped. Otherwise the line stays; a
  line that stays too long is harmless, one that leaves wrongly would restart its first-seen date.
- A scenario tagged `@known-flaky` that ran leaves the list like a passed one.

So a run that stopped early or skipped everything changes no line. The issue closes, with a comment
naming the run, only when no mode lists a failure any more. The next failing run opens a new
collected issue (it does not reopen the closed one), so an issue that a person closed while
scenarios still fail is not reopened either. Reports without any non-canary scenario (the
canary's) never touch it. The old per-failure issues are not touched; close them by hand. Searches and writes are sequential
with at least two seconds between requests; the search finds the issue by its complete marker line,
not by the fuzzy search match.

The hosted canary (fingerprint `canary`) keeps its own issue from the
[failure template](../.github/ISSUE_TEMPLATE/scenario-failure.md): one issue while it is open,
one comment per failing run ([staging and canary](../docs/operations/staging-and-canary.md)).

To silence a known flaky scenario, add `@known-flaky` above its `Scenario:` (or
above `Feature:` to silence the whole feature). It still runs and appears in the
report, but its failures are excluded from the collected issue. Remove the tag after
fixing the flakiness. Manual `workflow_dispatch` runs change nothing unless the
boolean input **`file_issues`** is enabled. The job has `issues: write` (enough to edit, comment on,
close and create issues and labels), uses `GITHUB_TOKEN` through `gh api`, and serializes runs
because every run rewrites the one issue.
If scenario execution produces no JSON report, it logs that fact and leaves the issue as it is.

Preview the plan with read-only GitHub access:

```sh
python3 scripts/scenario_issues.py --report report/scenarios.json \
  --repo itskeKs/verwalino --run-url https://github.com/itskeKs/verwalino/actions/runs/123 \
  --mode selfhost --dry-run
make test-scenario-issues  # stdlib tests with fake GitHub, no network or database
```

The first real filing is unverified until the first nightly run with a failure.

### External disposable targets

Set `VERWALINO_TARGET_URL` to the installation's origin, for example
`http://127.0.0.1:<disposable-port>`, plus `VERWALINO_TARGET_ADMIN_EMAIL` and
`VERWALINO_TARGET_ADMIN_PASSWORD`. Then run:

```sh
cd backend
uv run --locked --extra dev --extra ops pytest tests/bdd \
  --run-browser --scenario-report ../report -q
```

This path starts **no uvicorn/Vite**, runs no migrations or local DB fixtures, and
uses the target URL for both API clients and the browser. Database environment
variables and the local test DB lock are unnecessary for this path. Browser
requests are limited to the selected origin. The feature name `Verwaltung Alpha`
aliases the signed-in admin's organization, regardless of its actual name.
Password scenarios create disposable users through `/api/users`; they never change
the bootstrap admin's password. Reserve contribution/correction and empty-year
deletion scenarios create their two-owner WEG, 600/400 MEA shares, confirmed costs,
bank accounts and draft reports through the same HTTP target. The contribution
setup books 1300 euros of Hausgeld, assigns 100 euros to reserves and finalizes the
7000-euro cost / 6000-euro reserve plan through the public APIs; it needs no direct
database fixture. Local PR tests use the same setup and retain the original
financial, correction-history and desktop/mobile assertions.
The empty-year setup preserves the original unbound legacy drafts using the
preparation-mode API; a reviewed accounting-scope binding would correctly prevent
their deletion. Contribution scenarios use an explicit accounting scope and grants.
Use only a dedicated disposable installation:
scenarios create synthetic records and leave them there, and traces/responses can
contain their data and session cookies. Keep credentials out of shell tracing.
Before any scenario runs, the session signs in as the admin and requires
`GET /api/properties` to return an empty list for that organization. A populated
target aborts with "target is not a fresh installation; refusing to write scenario
data"; failed authentication or an unverifiable list also aborts. Start with a
new disposable installation for each run, including reruns after a partial failure.

Person-retention scenarios create their repayment records through HTTP. The supplier
scenario additionally requires `VERWALINO_TARGET_RETENTION_EMAIL` and
`VERWALINO_TARGET_RETENTION_PASSWORD` for an admin in a separate, empty synthetic
organization, created with the existing `self-host.sh admin --org NAME --email EMAIL
--password-stdin` command on the owned disposable installation. Only the supplier
fixture consumes these credentials; it refuses Alpha's organization or an organization
with properties. This keeps the original 2020 invoice / 2017 service and the exact
2028-12-31 organization-wide retention maximum independent of Alpha's newer payments.
Reserve privacy scenarios reuse the HTTP WEG setup, retain Anna's booked repayment
and Eva's 300-euro note, and compare the original archive rows and finalized digest.
Each gets its own empty organization, through the same installer bootstrap, with
`VERWALINO_TARGET_RETENTION_ANNA_EMAIL` / `VERWALINO_TARGET_RETENTION_ANNA_PASSWORD`
and `VERWALINO_TARGET_RETENTION_EVA_EMAIL` / `VERWALINO_TARGET_RETENTION_EVA_PASSWORD`,
respectively. Repeated Eva names in unrelated fixtures must not create additional
matching reason copies in the organization-wide archive comparison.
On external targets, a `429` export response with a numeric `Retry-After` of at most
60 seconds permits one bounded wait and one retry; other refusals fail immediately.
Local runs retain their isolated database fixtures and accelerated export clock.

The login-lockout scenario checks `/api/meta` against the configured deployment mode
before submitting wrong passwords. It keeps the disposable password user and exact
refusal/success assertions. In-process runs advance their deterministic clock;
external runs wait for the real policy duration (selfhost: ten failures, fifteen
minutes; hosted: five failures, thirty minutes), measured from the final failed
response with a two-second expiry tolerance. The wait uses monotonic time, subtracts
time already elapsed, and sleeps in chunks of at most sixty seconds without password
polling. Only this external scenario receives a timeout of the policy duration plus
two minutes for setup and HTTP assertions; the workflow budget remains unchanged.

**External-target coverage:** all ten scenarios of `organization_isolation.feature` are
skipped on external targets because no Beta administrator is configured for that
feature; the additional retention logins belong only to their dedicated fixtures.
The three `first_run_setup.feature` scenarios are also skipped: they require a
fresh installation, while the external target already has its bootstrap organization.
The `inbox_review_chain.feature` scenarios are in-process-only: they need the
in-process invoice worker and direct database fixtures, so the external nightly
run skips them too. The same applies to `organization_deletion.feature` (direct
database fixtures and the in-process deletion CLI), `organization_export_import.feature`
(direct database fixtures and in-process archive storage), `password_reset.feature`
(the Mailpit test mailbox) and `payment_reversal_retention.feature` (the in-process clock of the booking service).
`user_invitation.feature` also needs the Mailpit test mailbox. The hosted leg and PR CI run it.
`sign_in_address_probing.feature` is skipped on external targets as well: it needs a
second organization, and the wait it provokes would keep the external administrator
from creating or inviting users for ten minutes. Its invitation scenario also needs the
Mailpit test mailbox. The hosted leg and PR CI run it.
The four `journeys/profile_hints.feature` and the four `unit_ownership_entry.feature` browser examples
seed a fresh organization through the local database fixture and are skipped on external targets; they run
against the local browser stack and in PR CI's browser job. The second one walks from a person marked as
owner, and from the unit list, to the unit's ownership form at 1280 and 360 px.
The populated cost-table browser regression also requires a locally seeded,
isolated organization and is skipped on external targets; local PR browser CI
checks it at 360 and 1280 px without depending on earlier scenarios' records.
The `scope_team_rights`, `mandate_sources`, `property_data_domains` and
`declaration_import_start` browser features sign in as the seed clerk (the last one also
claims from the in-process worker queue), which an external installation does not have;
they are skipped on external targets and run in PR CI's browser job.
The `scope_creation_forms`, `scoped_statements`, `legacy_payment_review` and `receipt_version_correction` browser features create
immutable scopes, booked payments and confirmed costs; on an external installation they pile up in the one shared
organization and break org-wide lists (the scope selector page, the payments order of
`weg_settlement.feature`), so they are skipped there too and run in PR CI's browser job.
Each skipped scenario records its reason in the report. Local runs continue to
exercise both organizations, all isolation scenarios, first-run setup, the inbox
review chain, deletion, export/import and password reset; PR CI retains this
coverage through `make test-backend`.
The response-start race scenario in `weg_settlement.feature` also requires the
in-process ASGI app and an independent test DB connection; external targets skip
only that scenario. The save-and-open browser scenario runs against either target.
Four more scenarios skip on their own, through a `skipif` on the target URL at their binding
(`tests/bdd/test_meeting_deletion.py`, `tests/bdd/test_meeting_invitation_missing_address.py`),
while their siblings run: the three `meeting_deletion.feature` scenarios about a resolution in the
Beschluss-Sammlung write the register entry of a still planned meeting, older data that only a direct
database connection produces, and the sending scenario of `meeting_invitation_missing_address.feature`
needs a mail server (the installer takes only STARTTLS or TLS, the app takes plain SMTP only on its own
loopback, so the installation cannot reach the workflow's Mailpit; #580). `test_scenario_target.py` pins
these four skips.
The three scenarios of `economic_plan_correction.feature` about a plan frozen without a data basis skip on their
own too, in their Given step (`pytest.skip`): such a plan is older data that only a direct database connection
produces, and its siblings run against either target (#1225).
The nightly installation holds every earlier scenario's records and cannot delete them, and a list shows
fifty rows a page, ordered by name. A scenario that looks up a record it just created in the Objekte or
Personen list therefore loads further pages first, with `list_until_visible` in
`tests/bdd/steps/browser_common.py`; it dispatches the click, so keyboard focus stays where the
scenario left it. A scope picker searches the label and offers fifty matches a page, ordered by label
and then by a random id, so a scenario's scope carries a label of its own (`rental()` in
`tests/bdd/steps/browser_setup.py` appends the scenario's suffix, as it does to the property and the
people); a label shared with earlier scenarios leaves the scope beyond the first page by chance.
`make test-bdd`, `make test-browser` and `make test-scenarios-report` explicitly
select the local stack even if target variables are inherited; use direct pytest
for external targets.

### Nightly history

[Nightly scenarios](../.github/workflows/nightly-scenarios.yaml) runs at **03:00 UTC**
and through `workflow_dispatch`, with one run per workflow/ref at a time. It
initializes the installer's own `verwalino` Compose project on port 18080, builds
the checkout on the GitHub runner, starts/migrates it,
redacts the one-time browser setup token from installer logs, bootstraps an admin
through the reviewed CLI alternative `self-host.sh admin --password-stdin`, waits for readiness,
and runs all features against that instance. Host-side scenario dependencies include
`poppler-utils` for PDF text assertions; setup verifies `pdftotext` before pytest runs.
The job collects installer logs and
the last 2 MiB of backend logs into `report/logs/` after execution, propagates pytest
failures, always attempts normal stop, publishes the Markdown job summary, and
uploads `report/` as `scenarios-selfhost-<UTC date>`; the hosted leg uploads `scenarios-hosted-<UTC date>`.
Download it from the workflow run's **Artifacts** area; retention is **90 days**.
Artifacts are the history store; there is no dashboard or separate history database.
The job does not back up the disposable installation; it only stops it, and the
GitHub runner's lifecycle removes its storage.
It also bootstraps the three separate retention organizations with independent random,
masked passwords passed through stdin. These passwords live only in that run's
environment; each additional login is used only by its corresponding retention fixture.

The matrix is `mode: [selfhost, hosted]`. Report metadata uses the same validated
`HV_DEPLOYMENT_MODE` policy as scenario tag selection and defaults to `selfhost`;
the workflow sets it from its matrix, and the collected issue lists the modes each failure
occurs in. The legs share one concurrency group, because both rewrite the one collected issue, so
they run one after the other; a manual run on another ref that starts meanwhile can cancel the queued hosted leg. The `selfhost` leg is the installation described above and
the only leg that uses it. The `hosted` leg skips the installer, because the portable installer
never starts hosted mode (DEPLOY.md). It starts the shared test database and the
workflow's Mailpit service, installs the system libraries of the PR backend shards and
the Node.js of the browser job, and runs `make test-scenarios-report PYTEST_ARGS="-q"` with the
job's mode: the API and browser features on the local stack, in hosted mode. Its report has
the same shape, with `mode: hosted`; its `target_url` is the address of the local browser stack.
**The self-host startup and full nightly integration are unverified until the first
GitHub runner run, and so is the hosted leg's runner setup (its command is the one PR CI
runs).** Local checks parse the workflow and test the local runners;
they do not start the self-host stack.

## Browser features

Browser journeys live alongside API specs in `features/`, tagged `@browser`.
Use the UI only for the behaviour under test; prerequisites use the existing API
`World`, with explicit source audiences and accounting grants. No SQL setup, network
services, LLM calls, routing mocks, or clock-dependent business dates are needed.
Scenarios use stable names derived from the scenario name, a 1440 × 1000 viewport,
and an explicit 390 × 844 viewport for the existing phone cancellation journey.
German control names are quoted where the step identifies a UI action.
The organization-lifecycle journey signs up its own synthetic organization through
the hosted API with the existing captured-SMTP fixture. It needs no Mailpit service
and removes its synthetic organization on teardown, even after a UI failure,
using the existing guarded test cleanup for retained originals. Screenshots go
to pytest's temporary directory by default; set `VERWALINO_CAPTURE_DESIGN=1`
explicitly to refresh the tracked images in `docs/assets/design/`. `make screenshots`
runs the foundation captures of `tests/bdd/test_design_foundation.py` with it set.

**Runner decision:** pytest-playwright keeps pytest-bdd, the API World and one Python
step library instead of adding playwright-bdd and a second Node test runner.
Playwright uses a separate session event loop through `browser.py`, so synchronous
BDD steps can drive browser actions without interfering with the API World's
per-scenario async fixtures. It logs in through the real UI once per session, keeps
authentication in memory and opens a fresh authenticated context for each scenario.
Only the selected application origin is allowed; pages are not mocked.

A step waits for the state it acts on or measures, never for a fixed time. After a resize, `resize_window`
(`backend/tests/bdd/steps/browser_common.py`) waits until the app frame has switched between the sidebar and the
drawer, so a layout measurement sees the width it names. Before a click on a page whose nested panels fetch one
after another, create `PageRequests` before opening the page and `await requests.settled()`: Playwright's
`networkidle` is reached once per navigation and returns at once afterwards.

One-time setup (repeat the browser install when the locked Playwright version changes):

```sh
cd backend
uv sync --locked --extra dev --extra ops
uv run --locked --extra dev playwright install chromium
```

From the repository root:

```sh
make test-browser
make test-browser PYTEST_ARGS="-q -k rent_change"  # select a journey
make test-browser PYTEST_ARGS="-q --headed"       # inspect it interactively
```

The `make test-backend`, `make test-bdd` and `make test-browser` targets acquire
and release `/tmp/verwalino-testdb.lock`, load `scripts/test-env.sh`, and run the
locked dependency set. Browser fixtures start this checkout's API on 127.0.0.1:18000
and Vite on 127.0.0.1:13000, refusing occupied ports. They stop both process groups
on success or failure before the lock is released. The target does not start a
worker or use an existing dev stack; start only the disposable database first.
Do not wrap these targets in another acquisition of the same lock. Direct pytest
commands and separately running dev stacks must hold that lock too; release it between runs.

The local browser server wraps the real app with a test-only scheduling gate for
individual dunning notices and operating cost statements. After sending a successful
creation response, it holds request cleanup until the first detail read completes
(bounded to five seconds). No responses or data are replaced. This exposes uncommitted
drafts deterministically because function-scoped transactions commit before the response
starts. The [dunning journey](journeys/dunning_notice.feature) and the
[operating cost draft journey](journeys/operating_cost_draft.feature) assert that the
first detail read succeeds without reload. External targets use their ordinary server.

**CI decision:** separate browser jobs run `make test-browser` on PRs, in eight shards with a database,
API and Vite stack each ([how they are split](../CONTRIBUTING.md#pull-requests)); a scenario must not
depend on another one having run before it. The locked
Chromium download and `playwright install --with-deps chromium` give a deterministic,
short setup, with no host Chrome dependency; each job uses the same disposable
Postgres container and frontend lockfile as local runs. The ordinary backend job
continues to run only API scenarios.

Batch 1 replaces the seven legacy scripts for import/assignment, rent changes,
deposits, interest/PDF, selected drafts and scoped dunning. Parsing/deduplication,
DTO fields, permission matrices, concurrency and calculation edge cases stay in API
or component tests (including `bank_statement_import.feature`). Browser scenarios
retain visible review, confirmation, persistence, navigation and cancellation.
Batch 2a replaces the ten `b1_*` scripts: property list paging and bounded filters
(`property_listing.feature`), scope creation, team grants and the scoped pause
(`scope_team_rights.feature`), scoped creation forms (`scope_creation_forms.feature`),
scoped statements, open items and the deadline monitor (`scoped_statements.feature`),
the legacy-payment review (`legacy_payment_review.feature`), mandate sources
(`mandate_sources.feature`), shared building-data domains (`property_data_domains.feature`)
and the declaration import start/principal journey (`declaration_import_start.feature`).
Their SQL fixtures are gone; the data is created through the API World instead.
Other scripts in `scripts/acceptance/` remain for batches 2b to 5; these batches add
no new product journeys.

## Journey twins

Each core journey in [docs/acceptance/journeys.md](../docs/acceptance/journeys.md) has an
automated twin under `features/journeys/`, tagged `@journey` and, like every browser scenario,
`@browser`: it walks the journey through the real UI and asserts its expected values word for
word. The values come from the journey the owner approved, never from the code. A journey that
depends on the date sets a fixed reference date in its `Given` steps, never the clock. A twin
grows with the fixes: a finding from a blind acceptance run first fails as a step in the twin of
its journey, then the fix turns it green. Twins use the browser harness above and run with
`make test-browser`, in CI on every PR; they do not replace the blind run, which checks that a
user finds the way at all. A twin is written with the first issue that touches its journey, not
in advance.
