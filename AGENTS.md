# Agent notes for Verwalino

Verwalino is a property-management app for rental management, homeowners' associations (WEG) and
individual unit management (SEV): FastAPI + SQLAlchemy async + Postgres with row-level security in
`backend/`, React + Vite + TypeScript in `frontend/`. One image runs in two ways: self-hosted by
anyone, and as a free hosted service run by fogu UG (haftungsbeschränkt), where every
property-management company is one isolated organization. Licence AGPL-3.0; the repository is
public. Never change its visibility without the owner's (Chris) explicit decision.
Where it is going: [docs/roadmap.md](docs/roadmap.md). What exists: [docs/feature-status.md](docs/feature-status.md).
Frontend design contract: [DESIGN.md](DESIGN.md). Human-facing workflow and commands: [CONTRIBUTING.md](CONTRIBUTING.md).

The software is German; documentation, issues, code comments, tests and commits are English
(German costs about twice the tokens).

## What the code does not tell you

- Weight matters: one 12 GB VPS is meant to serve 30–50 organizations; the app container runs with
  768 MiB and one CPU (`WEB_CONCURRENCY=2`). Prefer small dependencies and bounded work; long or
  CPU-heavy work belongs in an existing `backend/app/workers/` process, never in the request path.
  Details in the [architecture rule](.claude/rules/architecture.md).
- Legal correctness is not negotiable: GoBD immutability, GDPR, and organization isolation (RLS,
  composite foreign keys, 404 for foreign IDs). A shortcut there is a defect even when tests pass.
- Product decisions are the owner's and live in issues (#27–#33, decision comments); the
  [domain rule](.claude/rules/domain.md) lists them. Code that still implements an older
  provisional value is debt with its own issue, not licence to keep it.
- A production instance with real data runs on the owner's machine (Databases and containers below).
- LLM and document-reading work has a provider boundary and cost accounting
  ([AI pipeline rule](.claude/rules/ai-pipeline.md)); the provider-neutral runtime (#66) is an
  open decision, not something to pre-empt in passing. Documents are read by the organization's
  models; there is no local OCR (ADR 0017).

## Agent host integrations

Claude Code reads `CLAUDE.md` (a symlink to this file) and loads `.claude/rules/*.md`; Coddy is
used with the same tree and runs the blind cross-review (`.coddy/crossreview.json`); its rule
loading is not tested here. Cursor loads the equivalent `.cursor/rules/*.mdc`. Codex reads AGENTS.md and uses
`.codex/hooks.json` to attach always-on rules at session start and scoped rules before
`apply_patch`, `Edit` or `Write`. Approve the hooks with `/hooks` once per clone; see
[CONTRIBUTING.md](CONTRIBUTING.md#agent-host-setup).

Rules Sync: a rule changes in both trees in the same commit, with equivalent bodies; a Claude rule
without `paths` is Cursor `alwaysApply: true`, otherwise `paths` equals `globs` with
`alwaysApply: false`. The Codex hook reads the Cursor tree directly and needs no index.
`make test-agent-rules` checks parity, the symlink and the hook. Scoped rules add context, not
enforcement; every baseline and safety rule here stays in force.

## Work comes from issues

- A task is a GitHub issue written as a spec: What → Why it happens → Proposed change →
  User check → Acceptance → Out of scope (`.github/ISSUE_TEMPLATE/task.md`). Read it with
  `gh issue view N -R itskeKs/verwalino`. There is no task list file.
- Scope is the issue's acceptance list: nothing less, nothing unasked; the only exception is a small
  defect fix under the finding rule below. Do not add features, request or response fields,
  parameters, configuration keys, endpoints or options the issue does not name, and do not refactor
  neighbours in passing. One issue, one branch, one PR. `Closes #N` only when every acceptance box
  is done; otherwise `Refs #N` plus what remains.
- At the merge the merging session ticks the acceptance boxes of the issue that the PR body
  proves, and reopens the issue when a box has no proof.
- The merge is a merge commit, never squash; the merging session writes the merge comment:
  reviewed SHA, gates run on that SHA with results, user check outcome, what was recorded where
  (lines appended, issues filed).
- Reproduce a defect before naming its cause. Run the smallest command, test or request that
  shows the problem. Begin "Why it happens" with `Reproduced: <what ran> → <what it showed>`
  or `Not reproduced: <reason>`. Mark any unconfirmed cause as assumed. Repeat the reproduction
  in the issue worktree and correct a mismatched diagnosis in the issue before writing tests.
- For a new capability, start "Proposed change" with the mechanism to reuse, the affected routes,
  commands or screens and what already works. Check each file reference against `main`. If the
  code already provides the whole capability, do not open an issue.
- Cut before coding: an issue that touches more than one domain mechanism (for example a ledger
  plus its evidence rules plus an import) is split into issues of one mechanism each, one PR per
  issue, before the first branch is created. The session that notices the size proposes the cut in
  the issue and waits for the owner's word only if the cut changes the acceptance.
- Sweep before coding: when an issue fixes a defect that one mechanism can cause at more than one
  place, the session searches for all places of that mechanism before the first branch and lists
  them in the issue. Every place is either an acceptance box or named under "Out of scope" with its
  reason. A blanket exclusion ("other places", "elsewhere", "the rest") is not a valid
  "Out of scope" entry.
- Such an issue carries a guard in its acceptance (test, lint rule or check) that covers every
  place of the class and fails when a new one appears, or says why none is possible.
- Places that do not fit the PR (another mechanism, a second migration, a risky area) go into one
  follow-up issue or the open bundle of the class, created with the list before the first branch,
  not found by the review.
- Red first: the scenario and the unit tests fail without the change, then the smallest change
  turns them green, then refactor with the tests still green.
- A finding outside the scope is fixed in the same PR, the only exception to "nothing unasked", when
  all of these hold: it is a confirmed defect (a finding, defined below); it is in a file the PR
  changes for its own acceptance; all fixes in passing of the PR together are at most about 20
  changed lines including their tests; it needs no migration and no new route, field, parameter or
  configuration key; it changes no existing route, API contract or visible behaviour beyond the
  defect; it lies in no area that makes a PR risky (migrations, isolation or RLS, money, GoBD, GDPR,
  permissions, auth, backup and restore, security, audit rules or paid external calls including
  AI pipeline cost). Blocker categories are excluded. After the scope freeze, record all incidental
  findings. List each earlier fix under "Fixed in passing" in the PR body. When
  in doubt, and for every other finding, it is recorded, never extra code and not an issue of its
  own by default. A finding is what a review or an acceptance run saw and the session confirmed
  against code or logs; a class is a kind of defect that one mechanism fixes at many places. Record
  it in exactly one place and say in the PR description where:
  - one comment line on the open bundle of its class (label `bundle`: one open issue per class, one
    acceptance box per place plus a guard);
  - one comment line on the open issue that already covers it;
  - one comment line on the standing inbox issue (label `inbox`), when neither exists;
  - a new issue, only as the next bullet allows, from `.github/ISSUE_TEMPLATE/task.md` with a line
    "Follow-up from PR #M (issue #N)".

  Line format, several lines may share one comment:
  `- [ ] <class or ?> | <screen or file:line> | <what was seen; UI text verbatim> | <SHA> | PR #<n>`
  `scripts/record-finding.py` posts these lines and guards against duplicates.
- A repeated procedure is recorded too, so that it can become a script: before running a
  procedure of several commands, look in `make help` and `scripts/`. A procedure of three or more
  commands that a session runs by hand and that an earlier session ran too gets one line on the
  inbox issue with the class `repeat`:
  `- [ ] repeat | <what the procedure is for> | <the commands, shortened> | <SHA> | PR #<n>`
  A triage run asks the owner whether it becomes a script; no session writes the script in passing.
- Immediate issue only for the four blocker categories, security, data loss, or a step of a core
  journey a user cannot finish, after searching open issues (comment there if one covers it).
  Outside that: at most one new issue per PR, only for a self-contained defect on the PR's own
  journey that has no class.
- Triage run: when the inbox holds 15 or more open lines, after five merged PRs, or on the owner's
  word. Every line gets a disposition next to it and is ticked: `issue #n`, `bundle #n` (a new
  bundle when three or more lines share a class), `covered by #n` or `dismissed: <reason>`.
  `issue #n` only for a tier 1 or tier 2 line (a blocker category, security, data loss, a step of
  a core journey a user cannot finish, or something a user must not meet before launch); a tier 3
  line never becomes an issue of its own. A blocker-category line is never dismissed. The run
  changes no code.
- A class is closed only with a guard (test, lint rule or check) that fails when it reappears; a
  bundle's acceptance names the guard or says why none is possible.
- Pick work by outcome in `docs/roadmap.md`. Respect dependencies, items that ship together
  and holds under "Outcomes". Within that order use `tier:1` (launch blocker), `tier:2`
  (before launch) and `tier:3` (after launch), then roadmap order. Bundles qualify like other
  issues. Skip the inbox and issues without a tier.
- Before a question goes to the owner, read the recorded decisions (issue comments starting
  "Owner decision"); a question one of them settles is answered on the issue, not asked again.
- A session pushes only the branch of the PR it owns and merges only that PR: after a fresh
  review by an agent that gets nothing from the session's context, on green CI, under the merge
  lock (Context economy), with `scripts/merge-pr.sh` (Gates). Delegated Codex workers and
  subagents never push or merge.
  In the default chain the issue session opens the PR and hands it to a fresh maintainer session,
  which owns review, fixes and merge from then on; the issue session never reviews or merges its
  own. Never push to `main`.
- A fresh review covers the PR's diff and the code the diff calls or whose behaviour it changes. A
  finding outside that is reported only when it is in the four blocker categories, a security or
  data-loss defect, or a step of a core journey a user cannot finish. For a risky change
  (migrations, permissions, isolation or RLS, money, GoBD, authentication, backup and restore,
  security) a second fresh reviewer runs in parallel with the same prompt, blind to the first; the
  session reads both verdicts.
- Three rounds, then freeze: a round is a fresh review of the open PR plus the push that fixes
  its findings; the implementer's own verifier pass before the PR does not count. After the third
  review the scope is frozen: only findings in the four blocker categories (wrong money amount,
  organization isolation, GoBD immutability, GDPR), red CI, a failed user check and conflicts are
  still fixed; every other finding is recorded as above, not fixed in passing, not another round.
  At most five rounds: a finding that still needs a push after the fifth means no merge. Blind
  acceptance runs at most twice per PR; a repeated run checks only the changed steps
  ([docs/acceptance/README.md](docs/acceptance/README.md#runs-and-rounds-per-pr)).
- Progress is code, tests and a commit. Do not create state, contract, receipt, evidence, handoff,
  hash or audit files, do not build sequential repair or review chains that pass such files
  along, and write no new plan, log or status documents; decisions go into the issue, the PR
  description, or an ADR under `docs/adr/` when they bind future work.

- Kit sessions run a local retrospective at PR handoff, review completion or exit. Kit stores
  sanitized observations and improvement issues outside this repository. Only explicit owner
  opt-in for the chain permits preparing one Kit fix in a disposable clone. Run regression checks,
  obtain an independent review and stop for approval without opening a tracker issue.

## Worktrees and cleanup

Work in a git worktree outside the main checkout with a predictable name: `../verwalino-issue-N`
for an issue, `../verwalino-review-N` for a PR under review. App-managed worktrees use the
supported managed location instead. An existing issue worktree means that issue is being worked on;
do not take it over.

Remove only your own worktrees and local branches once their PR is merged or closed.
Check the PR state, that a merge landed on `main` when applicable, that the tree is clean
and that no process or other live user uses it before removal; never discard uncommitted work.
For ordinary worktrees use `git worktree remove <dir> && git branch -D <branch>`.
The session that merges removes the issue worktree of the merged PR, after the same checks
(a maintainer session also its review worktree). A session removes an issue worktree it did not
create itself only when `git -C <dir> branch --show-current` names the head branch of that PR; on
any other branch the worktree is another session's claim and stays, named in the report.
Use supported archival for app-managed worktrees; never bypass its primary, pinned or
shared-worktree protections. For an abandoned task without a PR, first preserve work that must
be kept.

Every agent cleans up after itself. What a session creates, it removes when its task ends:

- compose projects it started for separately authorized acceptance or verifier runs, completely:
  containers, volumes (including anonymous volumes), networks and local images used only by
  that project, never the production instance and never the shared test database (see
  "Databases and containers" below);
- scratch directories, briefs, logs, screenshots and reports, once their content is in the
  issue or PR; temporary files under its own unique prefix and screenshots outside tracked docs
  in any case; keep committed deliverables;
- background processes it started (dev servers, watchers, browsers, test runs), including
  installer-harness children; free their ports;
- remove only your own inactive lock files, after checking that no run holds them.

Before starting, a session checks for leftovers (`git worktree list`, `docker ps -a`, its
scratch directory, its processes) and cleans up first. It removes only what it created itself.
Never touch other sessions' resources: worktrees, branches, containers, volumes, networks,
images, processes or ports (including `verwalino-review-*`, `verwalino-abnahme-*`,
`.claude/worktrees/*`, `.coddy/worktrees/*` and other issue worktrees).
Leftovers of another session or of the owner are reported, not deleted; a merged or closed
PR alone never authorizes their removal. A matching name or label alone does not establish
ownership. Never prune Docker globally.

Leave production (`docker-compose.prod.yml`, project `hausverwaltung` on the owner's Mac,
`verwalino` on the hosted server) and shared test project `infra` untouched.
Never remove `/tmp/verwalino-testdb.lock` while another run holds it. The only repair is
starting the shared test DB with
`docker compose -f infra/docker-compose.declaration-test.yml up -d postgres`
when it is down, while holding its otherwise free lock; never restart a running DB.
Report cleanup in one line in the status/report, never in a repository file.

## Verification

- Follow the [testing rule](.claude/rules/testing.md) and [features/README.md](features/README.md).
- Every new or changed API route keeps organization isolation: covered by
  `features/organization_isolation.feature` and the route sweep
  `backend/tests/test_route_isolation_sweep.py`, which fails until a new route has a probe in
  `backend/tests/route_isolation/` or an exemption with a reason
  ([architecture.md 7.4a](docs/architecture.md#74a-route-sweep-backendteststest_route_isolation_sweeppy)).
- UI work is never blind: a change under `frontend/src/` is opened in a real browser at desktop
  width and 360 px before the PR, with before/after screenshots in the PR body, taken on the test
  database with synthetic data, never on production ([frontend rule](.claude/rules/frontend-ui.md)).
- Done means a user can do it. An issue whose change a user notices carries a "User check"
  written before the change ([docs/acceptance/README.md](docs/acceptance/README.md)); the
  PR is merged only after it passed on the PR's state: by a blind acceptance run that sees only
  the running product, or by the owner where no agent can go. A per-PR user check runs on an
  instance of the PR's commit that `scripts/acceptance-env.sh` starts on the shared test database
  (`start <commit>`, `create-organization`, `erase-organization`, `stop`; it holds
  `/tmp/hausverwaltung-acceptance.lock` and `/tmp/verwalino-testdb.lock` until `stop`). The core
  journeys in [docs/acceptance/journeys.md](docs/acceptance/journeys.md) run blind at every
  milestone on a portable install (the separately authorized portable acceptance of
  "Databases and containers" below), and
  each has an automated twin in `features/journeys/` that runs in CI; a confirmed acceptance
  finding first fails as a step there, then gets fixed. Expected values come from the domain,
  never from the implementation.
- Run tests selectively, `make lint` before every push, and `make test` before a merge.
  A direct pytest run takes `/tmp/verwalino-testdb.lock` with `scripts/testdb-lock.sh` in its own
  subshell ([CONTRIBUTING.md](CONTRIBUTING.md#running-the-tests)); one that selects any test not marked
  `no_db` refuses to start without it, before the session set-up migrates and resets the shared database.

## Gates

| Command | Runs |
|---|---|
| `make lint` | ruff (backend), eslint and `tsc -b` (frontend) |
| `make test` | agent rules, installer contracts, backend pytest (with BDD), frontend vitest and typecheck |
| `make test-agent-rules` | paired rule parity, `CLAUDE.md` symlink and Codex hook contracts (no DB) |
| `make test-clock TEST_DAY=<YYYY-MM-DD>` | the backend test files whose tests name a year, on that day: moves the clocks of Python and of the test database (`backend/tests/shifted_clock.py`); CI runs them one and two years ahead |
| `make test-bdd` | API scenarios in `features/` |
| `make test-browser` | headless `@browser` scenarios; owns the shared DB lock and local stack |
| `make docs-check` | relative links in all Markdown outside `docs/archive/` |
| `make test-record-finding` | record-finding script contracts (stdlib only; GitHub is faked, no DB) |
| `make test-review-worktree` | review-worktree script contracts (stdlib only; `gh`, `uv` and `lsof` are faked, git runs on sandbox repositories, no DB) |
| `make test-ci-plan` | CI plan contracts of `scripts/ci_plan.py`: when a run executes everything, when a push to `main` reuses a proven full run, what counts as proof, the triggers, job wiring, shard matrices and test commands of the workflow, and that every job reading a deploy secret is bound to the environment `deploy` and to the owner (stdlib only; `gh` is faked, git runs on sandbox repositories, no DB) |
| `make test-acceptance-handoff` | page-script contracts of `scripts/acceptance/handoff-export-archive.js`: its refusals and a capture → deliver round trip on a fake IndexedDB, URL, DOM and `DataTransfer` (node, no browser, no DB) |
| `make review-worktree PR=<n>` | first step of a fresh review: detached `../verwalino-review-<n>` on the checked head commit of open PR `<n>` with the locked backend environment installed; prints the directory and the line that loads the test environment; refuses an existing directory and a PR that is not open; installs only for a PR from a branch of this repository that the repository owner opened, and only when GitHub's list of pushes to that branch is a gapless chain from the creation of the branch to the checked head and names only the owner; the list says who moved the branch, not whose commits a move carries; it trusts GitHub's list as far as the chain shows and does not cover someone who controls the owner's account or token; takes no DB lock and runs no tests |
| `make review-worktree-remove PR=<n>` | last step of a fresh review: removes that worktree when its tree is clean and no process uses it, otherwise says what keeps it |
| `scripts/acceptance/handoff-export-archive.js` | page script for a blind acceptance of an organization export or import change: `capture("<key>")` before „Daten exportieren“, `stored("<key>")` to check, `deliver("<key>")` on the target's users page before „Daten importieren“; the launching session puts the calls into the tester's brief ([how](docs/acceptance/README.md#handing-an-export-archive-to-the-import-form)) |
| `make hooks` | enables `.githooks/pre-commit` (ruff and eslint on staged code, docs link check) |
| `scripts/merge-pr.sh <PR> --reviewed <sha> --note-file <file>` | the merge of a reviewed PR: needs the maintainer lock `/tmp/verwalino-maintainer.lock` held by its caller, takes the merge lock itself, refuses to run from a worktree that has the PR's branch checked out, takes the tips of `main` and of the PR from GitHub by commit id and never from a local ref (it trusts GitHub's answers for both), refuses every commit above the reviewed one that is not a pure merge of `main` with the script's own message, merges `main` into the branch with git hooks off, waits for CI on that commit and accepts it only with a successful job `Full run`, posts the note, refuses a PR whose base is no longer `main`, merges with a merge commit, and only when GitHub's tip of `main` contains that commit ticks the issue's boxes and removes its worktree; contract test in `make test-installer` |
| `python -m tests.offline_invoice_processing <form>` (from `backend/`, test database settings sourced) | the invoice path of a blind acceptance on an acceptance instance, which runs no worker: `fixtures`, `stub start` / `stub stop`, `process --organization <name> [--fail-extraction]`, `discard`; called by the session that launches the acceptance of an invoice change, between the tester's phases, never by the tester; refuses without a running `acceptance-env.sh` instance ([forms](docs/acceptance/README.md#where-a-run-happens)) |
| `python -m tests.offline_inbox_processing <form>` (from `backend/`, test database settings sourced) | the inbox path of a blind acceptance on an acceptance instance, which runs no worker: `fixtures` (the samples and the page script that hands them to `/posteingang`), `stub start` / `stub stop`, `local --organization <name>`, `process --organization <name> [--fail-extraction]`, `status --organization <name>`, `discard`; called by the session that launches the acceptance of a change to `/posteingang` or the intake workers, between the tester's phases, never by the tester; refuses without a running `acceptance-env.sh` instance ([forms](docs/acceptance/README.md#where-a-run-happens)) |

CI (`.github/workflows/tests-on-pr.yaml`) runs the same on every PR. The backend suite and the
browser scenarios each run as eight shards behind one result job; `Backend checks` fails when a test
or scenario is in no shard or in two. The job `Plan` picks the mode and gives the reason in the job
summary: `full` on every PR, whatever it changes; `reuse` only on a push to `main` whose exact tree
already passed a full run on its PR (the heavy jobs are skipped, frontend and docs still run). A red
job is fixed, not skipped. Do not bypass the hook to land code.

Update docs in the same PR under the [documentation contract](.claude/rules/docs.md); a change to the
look or copy of the frontend updates [DESIGN.md](DESIGN.md).
`docs/archive/` is legacy: do not read it or treat it as rules unless the user asks for a
specific question.

## Design rules

1. One source of truth: when several places decide the same thing (mode, permission, status),
   they read one table or function.
2. No configuration keys for tuning numbers or lists; documented constants. A key only for a real
   on/off switch or a deployment fact (host, secret, path).
3. State that must survive a restart lives in the database, not in memory.
4. No field, parameter or interface without a reader in the same PR.
5. Simple checks after the action beat predictive checks before it.
6. Classify errors by structured fields (codes, types), never by message text.
7. UI reports real outcomes only; no placeholder text, no "everything OK" when there is nothing
   to report. Follow the [frontend rule](.claude/rules/frontend-ui.md) and [DESIGN.md](DESIGN.md) for components and formats.
8. Test representative long inputs and many rows.
9. Use what exists and works (libraries, modules, fixtures) before writing new mechanisms.

## Commits

`type(scope): lowercase imperative summary` (~70 chars), e.g. `feat(bank): …`, `fix(auth): …`,
`test(bdd): …`, `docs(roadmap): …`, `ci: …`. Body: cause → change → tests. `Refs #N` or
`Closes #N` at the end. Push only the branch of the PR you work on; never `main`.

No attribution anywhere: no `Co-Authored-By` trailer for an assistant, no "Generated with …" line,
no mention of Claude, Codex or any other AI or agent as author — in commits, PR descriptions,
issues, comments, code comments or docs. Naming a tool the repo supports (`.claude/rules`, the
Codex hook) is subject matter, not attribution.

## Context economy

Keep each issue small enough for a 64k context. Read only the files the issue names, using
`rg -n` and line ranges for large files. An issue session handles one issue. An outcome session
coordinates one outcome from `docs/roadmap.md` and assigns each build, review round and
acceptance run to a fresh subagent.

A session has exactly one task. The issue session owns its issue up to an open pull request and
stops writing when it hands that PR to a fresh maintainer session. That session owns review and
merge, and after the merge or a fixed exit without one it starts the session for the next issue
with the filled-in brief (or names it in its report); a maintainer session that the owner starts
for a PR no session owns continues the chain the same way. The chain goes on past an issue or PR
that ended blocked or unmerged, and ends only when no issue is left to pick, the picker's data is
incomplete or another chain is running. The project's handover setting changes this: `after PR`
lets the issue session start its successor as soon as its PR is open and merge its own, `none`
starts no successor.

When a successor is due, Codex starts it directly. In the Claude desktop app, a session started
by another session can launch a successor only on the owner's turn. Avoid session cards because
they cannot detach and keep waking the proposer. End the report with one question, "Start the
session for issue #<n>?" or "Start the maintainer session for PR <PR_NO>?" and launch on yes.

The next issue gets a new session with an empty context, never the same chat
and never a fork of it: every further task in the same chat pays for the whole previous history on
every step. The session that owns the open PR stays with it until it is merged or a fixed exit
applies. It never waits for the owner; a PR that needs the owner is left with a "Not merged"
comment, and a maintainer session that the owner starts by hand finishes it, like any other PR
that no session works on any more.
Sessions do not message each other; what another session must know is a comment on the
issue or PR; an issue a session gives up before its PR gets a comment starting with `Blocked:`,
and no session takes it again before a later "Owner decision".
Merges are serialized by a short lock, `/tmp/hausverwaltung-merge.lock` (a `mkdir`, with the PR
number and time in `info`): taken right before the branch is brought up to date with `main` and merged,
released as soon as the merge is on `main`, never held longer than for that CI run, the local
gate and the merge itself, and never longer than twice the duration of the whole suite (about
30 minutes) plus 30 minutes. A lock older than that, or one naming a merged or closed PR and older
than 30 minutes, is a crash remnant; it is removed atomically (`mv` to a private name, check
`info`, then `rm -r`). `scripts/merge-pr.sh` takes and releases this lock for its run and removes
no remnant. An acceptance run on a shared environment holds
`/tmp/hausverwaltung-acceptance.lock` and `/tmp/verwalino-testdb.lock` for as long as its instance
runs, often hours: neither has an age after which it is a crash remnant. Only the session that started
the instance ends it, with `scripts/acceptance-env.sh stop` (non-zero when there is no lock to act on);
another session never removes either lock and reports a lock whose app is gone to the owner. All
sessions of a project run on one machine, because these locks and the worktree claims only work there. A maintainer session's
review worktree is detached on the checked head commit of the PR, because the issue worktree holds the branch.

## Databases and containers

- The production instance (`docker-compose.prod.yml`, volumes `pgdata`, `documents`) holds real
  data: never `docker compose down -v`, never delete volumes, never test against that database.
- The test database is exclusively the container `infra-postgres-1` on `127.0.0.1:55432`
  (`infra/docker-compose.declaration-test.yml`, environment via `source scripts/test-env.sh`).
  Do not start a database of your own and do not add another compose file. Backend tests
  truncate tables: never run two test processes against it at the same time.
- Call `docker compose` only with `-f infra/docker-compose.declaration-test.yml`. Never without
  `-f`, never with `docker-compose.prod.yml` or a new file: a `db` service in the project
  `hausverwaltung` would otherwise replace the production database container.
  Exception: separately authorized portable acceptance may use the reviewed
  `infra/docker-compose.yml` from this checkout or a registered Git worktree, with
  project `verwalino` (the installer's fixed `--project-name verwalino`) and its explicit
  private `.env.selfhost`, only for the existing installer's build/pull, readiness/start,
  one-shot migration/admin bootstrap,
  status/logs, normal stop and final cleanup operations. It must never use alpha containers,
  volumes or networks, or serve as a backend test database. Final cleanup may remove only
  the session's disposable resources labelled `com.docker.compose.project=verwalino` and
  anonymous volumes attached exclusively to its labelled containers, on a host where that
  project is not production and no other session uses it; follow the
  [acceptance cleanup procedure](docs/operations/acceptance-cleanup.md).
  Separately authorized Caddy validation may use only the reviewed Caddyfile as
  a read-only bind mount, with network `none`, no published ports, a read-only
  root filesystem, all capabilities dropped except `NET_BIND_SERVICE` (the caddy
  binary carries that file capability; `--cap-drop ALL --cap-add NET_BIND_SERVICE`)
  and `no-new-privileges`, executing only `caddy validate`. These exceptions do not authorize execution or deployment.
- Never change a committed migration; never empty `downgrade()` to make tests pass. A new
  revision becomes the release target everywhere (`backend/app/deployment.py`, `DEPLOY.md`,
  upgrade tests); production moves only by a release.
- One PR carries at most one new Alembic revision. A downgrade refusal lives in that revision's
  `downgrade()`, not in `migrations/env.py`.
