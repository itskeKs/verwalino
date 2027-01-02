# Contributing to Verwalino

The software is German; everything about it — docs, issues, code comments, commits — is English.
Rules for coding agents, which apply to people too, are in [AGENTS.md](AGENTS.md).

Every session removes its own leftovers when the task ends and checks for them before the next
task. Follow [Worktrees and cleanup](AGENTS.md#worktrees-and-cleanup) for worktrees, disposable stacks,
temporary files and background processes; leave other sessions, shared services and production
untouched. Report cleanup in one line, never in a repository file.

## Development environment

- Python with [uv](https://docs.astral.sh/uv/), Node 22, Docker (for the test database only).
- Backend dependencies: `cd backend && uv sync --extra dev --extra ops`.
  The local launcher `scripts/dev-local.sh` requires Poppler (`pdftoppm`) for the invoice worker and for the inbox
  worker, which also needs the ClamAV signatures. The declaration import, the invoice worker and the inbox
  worker render pages with Poppler and read them with a model: there is no Tesseract in the image or in the dependencies,
  and nothing to install for it. A worker health check aborts its startup if a tool it needs is missing.
- Browser setup (once, and after Playwright lock updates):
  `cd backend && uv run --locked --extra dev playwright install chromium`.
- Frontend dependencies: `cd frontend && npm ci` (`make frontend-deps` does it when needed).
- Hosted-server contract tests use GNU tar, matching the Debian server and Ubuntu CI.
  On macOS, install it with `brew install gnu-tar`; the harness selects `gtar` itself.
  BSD tar can close an archive pipe before Git finishes writing its final padded record.
- Test database: `docker compose -f infra/docker-compose.declaration-test.yml up -d` starts
  `infra-postgres-1` on `127.0.0.1:55432` (in-memory, recreated on restart);
  `source scripts/test-env.sh` sets the connection variables. Never point tests at the production
  instance.
- Local app: run `scripts/dev-local.sh` from the repository root after installing both
  dependency sets. It starts the API on `:18000`, UI on `:13000`, and invoice worker
  together, plus the inbox worker when its health check passes, using only the test database on `:55432` and a separate
  `/tmp/hv-dev-documents.*` storage folder by default (or an explicitly supplied
  `/tmp` `HV_DOCUMENT_STORAGE_ROOT`). It ensures the local test admin
  `test@example.de` exists and prints its login when ready. Cleanup stops every started process on Ctrl+C or partial startup
  failure without stopping PostgreSQL; originals in the printed folder are
  preserved. Do not run resetting backend tests during a UI acceptance run.
  Worker operation: [invoice worker](DEPLOY.md#invoice-worker-t10)
  and [inbox worker](DEPLOY.md#inbox-worker).
  Inbox worker skipped: check ClamAV (clamscan and signatures), worker database access, document storage and the PDF renderer (Poppler); API and UI will continue.
- Declarations of division (Teilungserklärungen): the dependency sets above include the
  operations tooling. Imports require **Human Approval** before creating canonical
  building, unit, or rule data; document content remains untrusted. The import needs two models in
  Einstellungen (reading and extraction; ADR 0017) and its tests make no provider call: the
  offline reading and extraction providers are in `backend/tests/` (`tests/offline_declaration_import.py`
  also runs the real worker against a running instance, see [acceptance README](docs/acceptance/README.md#where-a-run-happens)). See the
  [declaration-import runbook](docs/operations/declaration-imports.md) for operation,
  data protection, local tests, and the deliberately blocked live evaluation.
- Self-hosting: [DEPLOY.md](DEPLOY.md) and `scripts/self-host.sh`.
- Enable the commit gate once per clone: `make hooks`.

## Agent host setup

Root `AGENTS.md` is the common policy for every host; `CLAUDE.md` is a symlink to it (the
checkout must preserve symlinks, which Git does by default). Claude Code loads `.claude/rules/*.md`
and Coddy reads the same tree. Cursor uses the paired `.cursor/rules/*.mdc`. A Claude rule without
`paths` is always on; otherwise its `paths` match the Cursor `globs`, with `alwaysApply: false`.
Keep bodies and descriptions equivalent and change both trees in the same commit (Rules Sync);
`make test-agent-rules` checks parity, the symlink and the hook.

For Codex, trust this checkout's project configuration and run **`/hooks` once per clone** to
review and approve both handlers in `.codex/hooks.json`. Review approval again after changing
the hook definition or script. Python 3 is required. This is separate from `make hooks`, which
installs the Git pre-commit gate.

The adapter reads Cursor rules directly: `SessionStart` attaches always-on rules and
`PreToolUse` on `apply_patch`, `Edit` or `Write` attaches rules matching the edited paths.
Use quoted block lists for `paths` and `globs`; the adapter supports this repository's flat
frontmatter convention, not arbitrary YAML. It is stateless, so matching rules attach on each
edit. Malformed input or rules fail open and never block work. Rules provide context;
AGENTS.md retains the safety baseline and tests/CI check parity.

## Running the tests

`make help` lists every target.

- **`make test`** — the whole run before a merge: agent-rule, scenario-issue, record-finding, review-worktree, acceptance hand-off and installer contracts, the backend
  suite (including the BDD scenarios), frontend vitest and typecheck. Needs the test database.
- **`make lint`** — ruff over the backend, eslint and `tsc` over the frontend.
- **`make mail-previews`** — synthetic transactional mail gallery and 600/375 px light/dark PNGs;
  no database or SMTP ([workflow](docs/operations/mail-previews.md)).
- **`make test-bdd`** — API scenarios in `features/` ([features/README.md](features/README.md)).
- **`make test-browser`** — headless `@browser` scenarios; acquires the shared DB lock and
  owns/stops its local API and Vite stack. See [browser setup and runner](features/README.md#browser-features).
- **`make test-scenarios-report`** — all API/browser features on the local stack with JSON,
  Markdown and failure artifacts in `report/`. See [reports and external targets](features/README.md#scenario-reports-and-nightly-runs).
- **`make screenshots`** — refreshes the DESIGN.md foundation screenshots in
  `docs/assets/design/foundation/` from synthetic records on the test database (browser scenario with
  `VERWALINO_CAPTURE_DESIGN=1`, shared DB lock).
- **`make test-agent-rules`** — paired bodies/activation, the `CLAUDE.md` symlink and Codex hook
  contracts; Python stdlib, no database or backend dependencies. Run after changing rules or the adapter.
- **`make test-installer`** — release-download, install-scenario reporting, portable
  self-host/hosted deploy contracts and canary tests; fake curl/wget, Docker and cosign,
  plus a local fake HTTP server, no network downloads or database. It also runs the
  acceptance-environment, merge-script and test-database-lock contracts
  (`python3 -B scripts/test-merge-pr.py` runs standalone: fake `gh` and `lsof`, real git on local
  repositories; `python3 -B scripts/test-testdb-lock.py` runs standalone on a sandbox lock and needs
  `uv` only for its two real-pytest cases, which touch no database).
  `python3 -B scripts/test-install.py` and `python3 -B scripts/test-install-scenarios.py`
  also run standalone with stdlib only. The self-host and install test runners stop their owned
  subprocess groups on Ctrl-C, SIGTERM or command timeout before removing their test directories.
  A SIGKILL delivered to the runner cannot run Python cleanup.
- **`make test-scenario-issues`** — scenario failure fingerprints, the one collected nightly issue
  (create, edit, close) and the canary issue; Python stdlib, fake GitHub, no network or database.
- **`make test-record-finding`** — record-finding line format, duplicate skip, one comment per issue and refusals; Python stdlib, fake GitHub, no network or database.
- **`make test-review-worktree`** — review-worktree creation and removal and every refusal; Python stdlib,
  fake `gh`, `uv` and `lsof`, real git on sandbox repositories, no network or database.
- **`make test-clock TEST_DAY=2028-02-29`** — the backend test files whose tests name a year, run on that
  day: `backend/tests/shifted_clock.py` moves the clocks of Python and of the test database (taking the
  database lock) and empties the schema at the end. One test that rehearses a downgrade is deselected.
- **`make test-ci-plan`** — when a CI run executes everything, when a push to `main` reuses a proven
  full run, and the triggers, job wiring, shard matrices and test commands of the workflow
  ([modes](#pull-requests)); a change to one of these in the workflow changes the contract too.
  It also checks that every job of any workflow that reads a `DEPLOY_*` secret names the environment
  `deploy` and runs for the [repository owner only](DEPLOY.md#who-can-deploy).
  Python stdlib, fake GitHub, real git on sandbox repositories, no database.
- **`make test-acceptance-handoff`** — the refusals and a capture → deliver round trip of the
  acceptance hand-off page script; Node's built-in test runner on a fake IndexedDB, URL, DOM and
  `DataTransfer`, no browser, dependency or database.
- **`make review-worktree PR=<n>`** — first step of a fresh review: the detached worktree
  `../verwalino-review-<n>` on the checked head commit of open PR `<n>`, the locked backend environment
  installed (`uv sync --locked --extra dev --extra ops`), then the directory and the line that loads the
  test environment. It refuses a directory that already exists (that PR is under review) and a PR that is
  not open. The install runs the build code of that head on the reviewing machine, so it builds exactly
  one commit, the head SHA it checked, of a PR from a branch of this repository that the repository owner
  opened, and only when GitHub's list of pushes to that branch is a gapless chain from the creation of the
  branch to the checked head and names only the owner (the branch's activity list, read in full; of a
  branch deleted and made anew, from the newest creation on). The list says who moved the branch, not
  whose commits a move carries: a branch the owner creates, restores or merges into at someone else's
  commits passes. It trusts GitHub's list as far as the chain shows and does not cover someone who
  controls the owner's account or token. A refused PR is read as its
  diff, of which nothing runs here (`gh pr diff <n> -R itskeKs/verwalino`). It takes no
  test-database lock and runs no tests; frontend dependencies stay a review's own business.
  `make review-worktree-remove PR=<n>` is the last step: it removes that worktree only when its
  tree is clean and no process uses it, otherwise it says what keeps it.
- **`make docs-check`** — relative links and images in every Markdown file outside `docs/archive/`.
- While iterating, run one file: `cd backend && uv run pytest tests/test_x.py -k name`,
  `cd frontend && npm test -- src/pages/X.test.tsx`; `make test-backend PYTEST_ARGS="…"` does the
  same with the test environment loaded.
- `cd backend && uv run pytest -m no_db` runs the pure tests (all of `tests/engine` and every other test
  marked `no_db`) without the database: no migrations and no engine, so `infra-postgres-1` need not
  run and no lock is needed; the test environment still has to be loaded (`. scripts/test-env.sh`)
  because the conftest validates the URLs. Mark a test `no_db` only when it never requests a database
  fixture or opens a connection. `-m "not slow"` leaves out the three hypothesis modules.
- The backend suite truncates tables in the shared test database: never run two suites at once.
  For direct pytest runs or a dev stack, take the lock in that same subshell with
  `scripts/testdb-lock.sh`, which waits for the holder (and names it), writes the lock's `info` line and
  exports the proof of the lock, and gives the lock back when the subshell ends:
  `( . scripts/testdb-lock.sh issue-123 && . scripts/test-env.sh && cd backend && uv run --locked --extra dev --extra ops pytest tests/test_x.py -k name )`.
  A direct pytest run that selects any test not marked `no_db` and does not hold the lock refuses to
  start, before the migration and the schema reset, with that recipe in its message (`backend/tests/testdb_lock.py`;
  collection-only runs, runs against an external installation (`VERWALINO_TARGET_URL`) and CI, whose
  jobs run the make targets, are not affected). Stop a dev stack before the subshell ends.
  `make test-backend`, `make test-bdd`, `make test-browser` and `make test-scenarios-report`
  acquire/release the lock themselves through the same script.
- Never remove `/tmp/verwalino-testdb.lock` by hand. Its `info` names the holder: a test run, or
  `acceptance-env`, an acceptance instance whose app (not a test process) uses the database and which keeps
  the lock for hours; no age makes that lock stale. Only the session that started the instance ends it, with
  `scripts/acceptance-env.sh stop`, which exits non-zero when there is no acceptance lock to act on.

Backend tests have a 600-second per-test timeout (including fixture setup and teardown).
`pytest-timeout` uses its thread method to print all thread stacks and terminate a hung
test process; the Make target then releases the shared database lock. PostgreSQL test
connections also use a five-second lock timeout and a 120-second statement timeout.
Ordinary tenant, review and worker sessions retain the database's waiting policy.
Only deletion lifecycle and hosted quota admission cap transaction lock waits at 30 seconds,
preserve stricter caller limits, and reset on commit or rollback. Hosted document directory
admission also waits at most 30 seconds and closes handles on timeout or cancellation.
HTTP database lock timeouts (SQLSTATE `55P03`) and directory timeouts return 409 with
`LOCK_TIMEOUT` and a German retry message, without an error-tracker event. Invoice and
intake workers retry the saved completion output in a fresh transaction, retaining lease fencing,
for at most ten attempts with exponential delays from one second up to 30 seconds; on exhaustion,
the worker loop reports failure and the durable lease can be reclaimed within the job's attempt cap.
The declaration pipeline treats a database lock timeout like an interrupted worker: the run is
marked `RETRY_WAIT` with its charged usage kept and re-runs after five minutes; no output is replayed.
In hosted mode, the operator's `quota-recount` caps database lock waits likewise and refuses an already
held directory lock immediately; either contention exits with code 1 and the same retry message.
Deletion CLI admission uses try-advisory locks and `FOR UPDATE NOWAIT` per organization;
failed organizations roll back their transaction, including open savepoints, and close
their session before the run continues. Contended organizations are reported for retry. Tests pass their
own organization IDs; deletion cleanup touches only those rows and uses `NOWAIT`.

On SQLAlchemy or raw psycopg2 lock timeout, the test-session instrumentation opens a separate
connection and prints the failing PID/statement, `pg_stat_activity` (including blocking PIDs,
queries and transaction ages) and `pg_locks` for open transactions. The timed-out wait has
already left `pg_locks`, so all open transactions are included to retain potential holders.
A pytest report hook retains a fallback and identifies diagnostics already emitted at the error.
On any local pytest timeout, the same independent connection dumps all test-database backends
and their locks with the test ID before the usual Python stacks.
When a test body fails, the session rolls back every database transaction it left open (ORM
sessions, SQLAlchemy connections and raw psycopg2 connections) before fixture finalizers run and
lists them in the failure report under `open transactions`; `HV_TEST_KEEP_OPEN_TRANSACTIONS=1`
disables this to reproduce the raw symptom. Fixtures of a passing test keep owning their
transactions (several commit at teardown).
Pytest includes these stderr diagnostics with the named failure; synthetic contention tests
verify the dump, but do not identify the holder from the historical CI hangs.
Keep targeted runs short (`timeout 1500 make test-backend PYTEST_ARGS="…"`); a legitimately
longer test needs an explicit `@pytest.mark.timeout(...)` with a reason.
CI runs eight backend shards with a 30-minute limit each, the hosted API scenarios as four
further jobs and the browser scenarios as eight ([below](#pull-requests)); local `make test` still runs
the whole backend suite in one process.

Hosted signup acceptance sends real SMTP to the local Mailpit inbox. Start it once with
`docker compose -f infra/docker-compose.declaration-test.yml up -d mailpit` and leave it
running for other worktrees. `scripts/test-env.sh` (sourced by the Make targets) exports
`HV_SMTP_HOST=127.0.0.1`, `HV_SMTP_PORT=1025`, `HV_SMTP_SECURITY=plain`,
`HV_SMTP_FROM=verwaltung@example.invalid`, empty SMTP credentials, and
`VERWALINO_MAILPIT_API=http://127.0.0.1:8025`. SMTP and the unauthenticated UI/API bind
only to loopback. Run `make test-bdd-hosted` for signup acceptance; its fixture clears the
shared inbox before each mail scenario, polls briefly, and fails if Mailpit is unavailable.
CI provides the same digest-pinned Mailpit image in each backend shard and hosted scenario job. The browser scenarios
do not send mail and need no Mailpit container. Mail-service unit tests keep FakeSMTP.

If the shared database holds a migration revision unknown to the checkout, or a known one that
this checkout's migration scripts did not build (a parallel branch may own the same number; the
session fixture records the scripts' digest as a comment on `public.organization` after every
upgrade, and a missing or different digest counts), the session fixture logs that revision, drops
and recreates `public` with its runtime schema grants, preserves the cluster roles, and runs the
existing upgrade rehearsals. A revision built by this checkout's scripts still downgrades to base
first. The reset requires `VERWALINO_TEST_DB=1` (exported by `scripts/test-env.sh`) and the
validated `app_migrator` connection to `hausverwaltung` on `127.0.0.1` or `localhost`, port
`55432`; it refuses every other target before connecting. As a manual alternative, hold the
same lock, recreate only the disposable container with
`docker compose -f infra/docker-compose.declaration-test.yml up -d --force-recreate --wait postgres`,
then run the tests.

The pre-commit hook (`.githooks/pre-commit` → `scripts/checks.sh`) runs ruff when backend Python
is staged, eslint on staged frontend TypeScript files, and always the docs link check.
If `frontend/node_modules` is missing, eslint is skipped with a message.

## Making a change

1. **Start from an issue.** Every change has one, written as a spec with the
   [task template](.github/ISSUE_TEMPLATE/task.md). Reproduce defects before explaining the cause
   under "Why it happens", or document why reproduction was impossible. For a new capability,
   start "Proposed change" with where it fits and what already works. Check file references
   against `main`. Include acceptance criteria and scope exclusions. Follow the
   [roadmap](docs/roadmap.md) for ordering.
2. **Branch** from `main`: `<type>/<short-name>`, e.g. `feat/signup`, `fix/bank-import-dedup`.
3. **Red first.** Write the scenario (happy path, `features/`) and the unit tests (edge and error
   cases, in the area's existing test file) and see them fail.
4. **Implement** the smallest change that turns them green. Follow the design rules in
   [AGENTS.md](AGENTS.md#design-rules).
5. **Docs in the same PR**, per the [documentation contract](.claude/rules/docs.md).
   [DESIGN.md](DESIGN.md) is the frontend design contract: new screens follow it, and changes to the
   look or copy update it in the same PR.
6. `make lint` green before every push; `make test` (the whole suite) before the merge — CI runs it on
   every PR. A change is merged by the session that owns its PR, after a fresh review and on green
   CI, with the command below. In the default chain that is the fresh maintainer session that
   receives the open PR from the issue session, which never merges its own. A maintainer session
   that the owner starts can take over a PR no session owns; the implementers a session delegates
   to never push or merge.

**Merging a reviewed PR.** `scripts/merge-pr.sh <PR> --reviewed <sha> --note-file <file>` is the
whole merge under the lock. `<sha>` is the full id of the commit the last review covered; the note
file holds the merge comment (reviewed SHA, gates run on that SHA with results, user check outcome,
follow-up issues) and is posted as written. The caller holds the maintainer lock
`/tmp/verwalino-maintainer.lock` (a directory whose `info` names a PR number and a time); the script
neither takes nor releases it. Run it from a checkout of `main`: the copy in a checkout of the PR is the
PR's. It refuses the worktree that has the PR's branch checked out, but does not recognize a detached
checkout of the PR, such as a review worktree.

The script takes no commit from a local ref: a tag can shadow a short name, and on a file system that
ignores case (macOS) a remote branch `Main` is the same file as `main`. It asks GitHub for the tip of a
branch by the exact name of its ref, fetches that commit by its id and uses ids from there on. The limit:
it trusts what GitHub answers for the tips of `main` and of the PR. In order, the script

1. takes the merge lock `/tmp/hausverwaltung-merge.lock` (`info`: PR number and time), waiting while
   another merge holds it, for at most 155 minutes; it releases only what it took, on failure and on
   interrupt too, and removes no crash remnant: a lock still held when the wait ends is reported with
   its `info`;
2. checks that the PR is open and based on `main`, that its head is the reviewed commit and that no
   other open PR is based on its branch: deleting the branch at the merge would close that PR, so the
   script names it and stops; retarget it first (`gh pr edit <number> --base main`). Anybody with the
   write role can push to the branch, so a commit above the reviewed one is named and refused; review the
   new head then. The one exception is the merge of `main` that an interrupted run left: a merge commit
   with two parents, the first one the reviewed commit or another such merge, the second one on `main`,
   exactly the tree that git gives when it merges the two again without a conflict, and exactly the
   message the script writes (`Merge remote-tracking branch 'origin/main' into <branch>`);
3. merges the tip of `main` that GitHub named into the branch in a temporary detached worktree under
   `/tmp`, with git hooks off as in all its git commands, stops on a conflict, and pushes the branch when
   that produced a commit (the only push, never to `main`);
4. waits for CI on exactly that commit, in one bounded wait of 45 minutes: every check concluded
   success or skipped, and the job `Full run` of `Tests on PR` concluded success; a failed or neutral
   check, a skipped `Full run` (close and reopen the PR for a fresh run), a moved head or the end of
   the wait stops it;
5. posts the note file as a comment (a rerun after a refused merge posts it again);
6. reads the base of the PR again and stops when it is no longer `main`, merges with a merge commit pinned
   to that commit (`gh pr merge --merge --admin --delete-branch --match-head-commit`; never squash or
   rebase; `--admin` is what lets the repository owner pass the ruleset that reserves `main` for the owner,
   and the required status checks bind administrators too), verifies state `MERGED`, prints the merge
   commit, and asks GitHub again for the tip of `main`: when that tip does not contain the merge commit, or
   cannot be read or fetched on two tries, it says so and skips steps 7 and 8;
7. ticks the boxes of the `## Acceptance` section of the issues the PR closes (`Closes #N` means every
   box is done; with a box that has no proof, do not merge with `Closes`) and closes those that are
   still open;
8. removes the issue worktree (named `verwalino-issue-<N>`, holding the PR branch) and the local branch
   when the branch is contained in `main`, the tree is clean, it is not locked and no process has its
   working directory in it; otherwise it says what it kept;
9. releases the merge lock.

A refusal before the merge in step 6 leaves nothing merged, no lock and no temporary worktree behind. After the
merge nothing is undone: what could not be finished is named and the exit status is 1.

## Pull requests

Commit subjects follow `type(scope): summary` — one lower-case line in the imperative, scope is
the area (`bank`, `auth`, `selfhost`, `bdd`, `ci`, …). The body says cause → change → tests and
ends with `Refs #N` or `Closes #N`. `Closes` only when every acceptance box of the issue is done.

The PR description states what the change is for, which scenarios and tests were added (and that
they were red first), how `make test` and `make lint` went, and carries screenshots when the UI
changed. A small finding outside the issue's scope is fixed in the PR and listed under "Fixed in
passing" when it meets the conditions in [AGENTS.md](AGENTS.md#work-comes-from-issues); every other
one is recorded on a bundle, the issue that covers it or the inbox, not filed as an issue of its
own, and the description says where. CI (`.github/workflows/tests-on-pr.yaml`) must be
green:

| Job | What it proves |
|---|---|
| `plan` (`Plan (full run or reuse)`) | picks the mode (below) with `scripts/ci_plan.py` and writes it with its reason to the job summary; when it fails, the result jobs are red |
| `backend-shards` | eight disjoint pytest selections, each against its own Postgres 16 and Mailpit |
| `backend-hosted` | the hosted-mode BDD scenarios (`make test-bdd-hosted`) in four disjoint selections, each against its own Postgres 16 and Mailpit |
| `backend-clock` | the test files whose tests name a year (`make test-clock`), one job a year ahead and one two years ahead |
| `backend-checks` | ruff, every `app` module importing from the runtime install (no dev extra, as in the image), installer/Caddy checks and the collection contract, alongside the shards without a database |
| `backend` (`Backend (ruff, pytest)`) | required summary: fails unless every shard, every hosted scenario job, both clock jobs and `backend-checks` succeeded, including cancellation or skipped jobs; only a reused run expects them skipped |
| `frontend` | eslint, TypeScript, vitest |
| `browser-shards` | eight disjoint selections of the `@browser` scenarios (`make test-browser`), each with locked Chromium and its own Postgres, API and Vite stack |
| `browser` (`Browser (Chromium features)`) | summary: fails unless every browser shard succeeded, with the same exception for a reused run |
| `docs` | no broken relative links; paired rule parity and Codex hook contracts; CI plan contracts (`make test-ci-plan`) |
| `full-run` (`Full run`) | the proof of a full run: succeeds only when every job of a PR run succeeded and the run tested exactly the tree of the PR's head, so it is skipped while the head does not contain `main`; `scripts/merge-pr.sh` does not merge without it |

A run has one of two modes:

- **`full`**: every job runs. Every pull request does this, whatever it changes, and so does
  everything the plan cannot decide. No rule reads the changed paths.
- **`reuse`**: only a push to `main`. When the merge commit has exactly the tree of the merged head and
  the newest PR run of that head succeeded with its `Full run` job, the backend and browser jobs are
  skipped and their result jobs are green on that proof; `frontend` and `docs` run again. The job
  summary links the proving run. With another tree, no proof or no answer from GitHub, `main` runs
  everything.

Backend CI uses `pytest-split --splits 8 --group N --splitting-algorithm least_duration`
(the hosted scenario jobs `--splits 4`) with committed timings in `backend/.test_durations`. Each matrix job runs on a separate
GitHub-hosted VM, so the existing compose project, container name and loopback ports
remain isolated without changing the disposable-database guard. Every process rehearses
migrations and retains the transaction rollback guard from #181. `-p no:randomly` is
explicit: each shard preserves the relative order of its selected tests, but has its own
predecessors. The single full-suite ordered window used to investigate #180 no longer
describes CI; reproduce a shard with its selection and the same committed timings.

The parallel `backend-checks` job collects the full suite once and each shard once with
`pytest --collect-only -q`. `scripts/backend_test_shards.py check 8` compares node-ID
multisets: the union must equal the full collection and no node may occur twice. Collection
loads conftest configuration but does not execute the session migration fixture or connect
to Postgres. To run the contract locally without a database:

```sh
source scripts/test-env.sh
cd backend
uv run --locked --extra dev --extra ops python ../scripts/backend_test_shards.py check 8
```

Every successful full run records setup/call/teardown timings
per shard and uploads the merged `backend-test-durations` artifact. Hosted BDD reruns use
the original timings and do not overwrite those measurements. New tests use the mean
stored duration until refreshed, so refresh the baseline after pull requests have added test
files and whenever a shard job of a green full run takes more than 20 minutes (two thirds of
its limit). Download the artifact from a successful full run, such as the last one of the pull
request merged last (a reused run on `main` uploads none), and commit it as the refreshed baseline:

```sh
gh run download RUN_ID -R itskeKs/verwalino -n backend-test-durations -D backend
git diff -- backend/.test_durations
```

The workflow has read-only repository permissions and never commits the refresh itself.
Use a temporary download directory if a local timings file already exists, then copy the
downloaded `.test_durations` to `backend/.test_durations` before reviewing the diff.

## Where things live

| Path | Contents |
|---|---|
| `backend/app/` | `api/` routes, `services/`, `engine/` (pure calculations), `models/`, `workers/` |
| `backend/migrations/versions/` | Alembic migrations; committed ones are never edited |
| `backend/tests/` | unit and API tests; `bdd/` binds scenarios, `bdd/browser.py` owns browser fixtures, `bdd/report.py` writes reports, `bdd/steps/browser_*.py` shares browser steps |
| `features/` | API and `@browser` Gherkin scenarios (executable specs) |
The browser scenarios are split the same way, `--splits 8` with least duration, with committed
timings of their own in `backend/.test_durations_browser` (the backend file holds them only as
skipped tests). `backend_test_shards.py check 8 --browser` fails when a `@browser` scenario is in no
shard or in two, and `scripts/test-backend-shards.py` fails when the workflow runs other groups than
the checked ones. `make test-browser` without extra arguments still runs all of them in one process.
To reproduce a shard, run it with the same committed timings:

```sh
make test-browser PYTEST_ARGS="-q -p no:randomly --splits 8 --group 3 --splitting-algorithm least_duration --durations-path .test_durations_browser"
```

Every successful full run uploads the merged `browser-test-durations` artifact. Refresh the baseline as
above, when a browser shard of a green full run takes more than 15 minutes:

```sh
gh run download RUN_ID -R itskeKs/verwalino -n browser-test-durations -D backend
git diff -- backend/.test_durations_browser
```

| `.github/workflows/nightly-scenarios.yaml` | nightly scenarios in both modes (`selfhost` on the installer's stack, `hosted` API and browser features on the local stack), 90-day report artifacts and the one collected failure issue; [where each mode runs](features/README.md#deployment-modes) |
| `.github/workflows/build-main-image.yaml` | filtered main pushes: publishes and signs SHA-only staging images without a release |
| `.github/workflows/deploy-staging.yaml` | successful `Build main image` completion via `workflow_run`: deploys that run's main SHA through the existing forced-command SSH key, for the [repository owner only](DEPLOY.md#who-can-deploy) |
| `.github/workflows/canary.yaml`, `scripts/canary.py`, `scripts/test-canary.py` | 15-minute production API journey, sanitized reports, e-mail/issue alerts and fake HTTP contracts |
| `frontend/src/` | `pages/`, `components/`, `api/`, `lib/` |
| `website/` | bilingual static Astro site, checked multi-stage image and local Caddy file server |
| `.github/workflows/website.yml` | website PR checks; main-push image publication/signing and forced-command site deploy (repository owner only) |
| `infra/docker-compose.site.yml`, `infra/Caddyfile.site` | optional hosted site network/hardening and public Caddy import; [runbook](docs/operations/website-hosting.md) |
| `install.sh` | one-command release installer; checksum/signature checks and digest-pinned portable init/start |
| `scripts/build-release-bundle.sh` | shared flat release payload/checksum assembly for releases and the install matrix |
| `scripts/install-scenarios.sh` | six install journeys on disposable VMs, the fifth a backup and restore, the sixth the move of an installation from named volumes into the data directory; JSON/Markdown reports and failure artifacts |
| `scripts/test-install.py`, `scripts/test-self-host.py`, `scripts/test-install-scenarios.py` | installer, portable stack and scenario-report contracts; fake downloads/Docker, no database |
| `scripts/testdb-lock.sh`, `scripts/test-testdb-lock.py`, `backend/tests/testdb_lock.py` | the shared test database lock for make targets and direct pytest runs, and the refusal of a database-bound run that does not hold it; sandbox lock, fake uv, no database |
| `scripts/acceptance-env.sh`, `scripts/test-acceptance-env.py` | per-PR acceptance instance of a commit on the shared test database (start, organization, erase, stop); fake uv/npm/Alembic/app contracts, no database ([acceptance](docs/acceptance/README.md#where-a-run-happens)) |
| `.github/workflows/release-image.yaml` | stable tags only: publishes/signs release platforms and installer assets |
| `infra/docker-compose.staging.yml`, `infra/Caddyfile.staging` | hosted staging project and crawler-blocking shared Caddy site; [operator runbook](docs/operations/staging-and-canary.md) |
| `infra/docker-compose.hosted-proxy.yml`, `infra/Caddyfile.hosted` | opt-in shared wrapper; apply with the site overlay to preserve production, staging and website routing |
| `scripts/ci_plan.py`, `scripts/test-ci-plan.py` | the mode of a CI run and the check of its result jobs ([above](#pull-requests)); fake `gh`, real git on sandbox repositories, no network |
| `scripts/merge-pr.sh`, `scripts/test-merge-pr.py` | the merge of a reviewed PR under the merge lock ([above](#making-a-change)); fake `gh` and `lsof`, real git on local repositories, no network |
| `scripts/deploy-server.sh`, `scripts/test-server-deploy.py` | strict production/staging/site forced-command targets and fake server contracts |
| `.github/workflows/install-matrix.yaml` | nightly, manual and tag-triggered native install checks; reports retained for 90 days |
| `scripts/` | dev, self-host, deploy, checks; `acceptance/` holds legacy browser scripts (being migrated, #54) |
| `scripts/scenario_issues.py`, `scripts/test-scenario-issues.py` | stdlib report consumer that keeps the one collected nightly issue and the canary issue, and its fake-GitHub contracts; `@known-flaky` failures are excluded |
| `scripts/record-finding.py`, `scripts/test-record-finding.py` | posts finding lines once per key on a bundle, inbox or task issue, and its fake-GitHub contracts |
| `scripts/acceptance/handoff-export-archive.js`, `scripts/test-acceptance-handoff.cjs` | page script that hands an export archive to the import form in a blind browser run ([acceptance](docs/acceptance/README.md#handing-an-export-archive-to-the-import-form)), and its contracts on a fake IndexedDB and DOM, no browser |
| `scripts/review-worktree.sh`, `scripts/test-review-worktree.py` | prepares and removes the review worktree of a PR (`make review-worktree`, `make review-worktree-remove`), and its contracts with fake `gh`, `uv` and `lsof` |
| `DESIGN.md` | frontend design contract: tokens, layout, components, states, copy and formats; screenshots in `docs/assets/design/` |
| `docs/` | architecture, domain pages (`m*.md`), ADRs, operations, roadmap, feature status |
