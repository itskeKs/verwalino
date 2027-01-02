---
description: Executable scenarios and isolated test execution
paths:
  - "backend/tests/**"
  - "features/**"
  - "frontend/**/*.test.*"
  - "scripts/test*.py"
---

# Testing

- User-visible happy paths are English Gherkin in `features/*.feature`, bound by
  `backend/tests/bdd/` through the HTTP API or `@browser` Playwright steps. Follow
  `features/README.md`; keep scenarios deterministic, without network or LLM calls.
- Validation, boundaries and error cases belong in the area's existing unit test
  file using its helpers. Test names are sentences. Agent-hook contracts live in
  `scripts/test_agent_rules.py` and run without the backend or database.
- Red first: run new scenarios and tests without the change, see the intended
  failure, then implement it. Report that evidence in the PR.
- A test that names a year sets the day of everything the product stamps in it: the Storno of a payment counts in the
  year it was booked, and a row is kept from the year it was written. Use the `clock` fixture (`backend/tests/weg_record_clock.py`)
  or an explicit `created_at`; a retention that must still run counts its evidence back from the year of the run, because
  the database decides an erasure on its own day. `make test-clock TEST_DAY=<day>` runs the files where this went wrong on
  another day (#1614), and CI runs them one and two years ahead; a file that gains such tests joins `CLOCK_TESTS` in the `Makefile`.
- A new route needs a probe in `backend/tests/route_isolation/` or an entry with a reason in
  `EXEMPT` of `backend/tests/test_route_isolation_sweep.py`, which fails for every unclassified
  `METHOD /path`; a changed route keeps its probe truthful.
- A repository list query ends its sort on a unique key, the primary key appended last: a new or
  changed `order_by(...)` or raw `ORDER BY` in `backend/app/repositories/` that can tie fails
  `backend/tests/test_repository_order_unique_last_key.py` (no database), naming file:line, unless its
  place has an entry with a reason in `EXEMPT` there.
- Browser prerequisites reuse the API World; run headless journeys with
  `make test-browser` (locks the shared DB and owns/stops its API and Vite stack).
  Install Chromium once as documented in `features/README.md`.
- `make test-scenarios-report` runs all API/browser features locally and writes
  `report/`. Direct pytest with `VERWALINO_TARGET_URL` uses only the explicitly
  selected disposable installation, without local servers or database fixtures;
  follow the target credentials and isolation skip policy in `features/README.md`.
- Treat the shared test DB as single-writer: never run two backend test processes
  at once, and not while `scripts/dev-local.sh` uses the same database.
  `make test-backend`, `make test-bdd`, `make test-browser` and
  `make test-scenarios-report` acquire and
  release `/tmp/verwalino-testdb.lock` themselves, through `scripts/testdb-lock.sh`. Direct
  pytest runs and dev stacks hold the lock the same way in their shell until finished:
  `( . scripts/testdb-lock.sh <label> && . scripts/test-env.sh && cd backend && uv run --locked --extra dev --extra ops pytest … )`.
  A direct pytest run that selects any test not marked `no_db` refuses to start without it, before the
  session set-up (`backend/tests/testdb_lock.py`); mark a test that needs no database `no_db`.
  Never remove the lock by hand: an acceptance instance (`acceptance-env` in the lock's `info`) holds it
  for hours and only its session ends it, with `scripts/acceptance-env.sh stop`.
  Use only the test database and compose commands in AGENTS.md.
  A foreign Alembic head, and a known head whose migration scripts differ from this checkout's
  (parallel branches may both own a `0142`) or that has no recorded origin, is reset automatically
  by the test session fixture (#75/#82/#87), only in the guarded local test DB with
  `VERWALINO_TEST_DB=1`; a head built by this checkout's scripts still downgrades to base.
  Never restart a running test database. Only when it is down, hold the otherwise free
  lock and use `docker compose -f infra/docker-compose.declaration-test.yml up -d postgres`
  as allowed by AGENTS.md's Worktrees and cleanup rule.
- Every frontend vitest file runs with React's scheduler delayed by 15 ms
  (`frontend/test/schedulerDelay.setup.ts`), so a test that asserts before the screen has settled
  fails on every run and not once in a hundred on a slow runner. Wait for the settled state
  (`findBy…`, `waitFor`, `await act(async () => render(…))`); a wider timeout or a removed
  assertion is no fix. A file that still asserts too early is listed with its reason in
  `SCHEDULER_DELAY_EXEMPT` (`frontend/test/schedulerDelay.ts`) and runs undelayed. That list only
  shrinks: `frontend/test/schedulerDelay.test.ts` fails for a missing file, an unsorted or repeated
  entry and a listed file that passes under the delay; a new file is never added. Run one file
  delayed with `VERWALINO_DELAY_ALL=1 npm test -- <file>`.
- Iterate selectively (`cd backend && uv run pytest tests/test_x.py -k name`
  or `cd frontend && npm test -- <file>`); the whole backend suite takes about 30 minutes.
  Run `make lint` before a push and `make test` before a merge; `make test-agent-rules` needs no DB.
- `pytest -m no_db` runs the tests marked `no_db` (all of `backend/tests/engine`) without migrations or a
  database connection; mark a test `no_db` only when it never requests a database fixture.
  `slow` marks the long hypothesis modules (`-m "not slow"`).
