# Verwalino developer workflow. `make help` lists the targets.
#
# Backend tests need the disposable test database (AGENTS.md): the container
# `infra-postgres-1` on 127.0.0.1:55432, started with
#   docker compose -f infra/docker-compose.declaration-test.yml up -d postgres
# The connection settings come from scripts/test-env.sh (sourced below). Never
# point these targets at the production database; the test harness refuses it.

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Backend runs through uv. `test` needs dev (pytest) and ops (psycopg2 for the
# Alembic fixtures).
UV_TEST := uv run --locked --extra dev --extra ops
UV_LINT := uv run --locked --extra dev

# Extra pytest arguments, e.g. make test-backend PYTEST_ARGS="-q tests/test_x.py -k name"
PYTEST_ARGS ?= -q

# The shared test database lock is scripts/testdb-lock.sh: it waits for the holder and names it, writes the info
# line, exports the proof (VERWALINO_TESTDB_LOCK_INFO) that a database-bound pytest run needs, and gives the lock
# back when the recipe's shell ends. The same recipe line serves CI and developers.
define TESTDB_LOCK
. ./scripts/testdb-lock.sh make-$@
endef

.PHONY: help test test-agent-rules test-scenario-issues test-record-finding test-review-worktree test-ci-plan test-acceptance-handoff test-backend test-clock test-installer test-selfhost-format test-frontend test-bdd test-bdd-hosted test-browser test-scenarios-report typecheck lint lint-backend lint-frontend \
        docs-check mail-previews review-worktree review-worktree-remove screenshots frontend-deps hooks check-testdb

help: ## List the documented targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ---- tests -----------------------------------------------------------------

test: test-agent-rules test-scenario-issues test-record-finding test-review-worktree test-ci-plan test-acceptance-handoff test-installer test-backend test-frontend typecheck ## Whole suite before a merge: agent rules + scenario issues + record-finding + review-worktree + CI plan + acceptance hand-off + installer contracts + backend pytest (incl. BDD) + frontend vitest + typecheck

test-agent-rules: ## Paired agent rules, CLAUDE.md symlink and Codex hook contracts (stdlib only; no DB)
	python3 -B scripts/test_agent_rules.py

test-scenario-issues: ## Collected nightly scenario issue and canary issue contracts (stdlib only; GitHub is faked, no DB)
	python3 -B scripts/test-scenario-issues.py

test-record-finding: ## Record-finding contracts (stdlib only; GitHub is faked, no DB)
	python3 -B scripts/test-record-finding.py

test-review-worktree: ## Review-worktree contracts (stdlib only; gh, uv and lsof are faked, git runs on sandbox repositories, no DB)
	python3 -B scripts/test-review-worktree.py

test-ci-plan: ## CI plan contracts: what a run executes, what proves a tree, job wiring, who may deploy (stdlib only; gh is faked, git runs on sandbox repositories, no DB)
	python3 -B scripts/test-ci-plan.py

test-acceptance-handoff: ## Acceptance hand-off page script contracts (node:test on a fake IndexedDB, URL, DOM and DataTransfer; no browser, no DB)
	node --test scripts/test-acceptance-handoff.cjs

test-backend: check-testdb ## Backend pytest against the test DB (PYTEST_ARGS="-q tests/test_x.py -k name" narrows it)
	@$(TESTDB_LOCK); \
	( . ./scripts/test-env.sh && cd backend && $(UV_TEST) pytest $(PYTEST_ARGS) )

# The files whose tests named a year and failed when 2026 ended (#1614). The deselected test rehearses a downgrade, which compares
# the function texts of the migrations that the shifted database clock rewrites; it reads no date.
CLOCK_TESTS := tests/test_m4_weg.py tests/test_m9_dsgvo.py tests/test_reserve_ledger.py \
	tests/test_weg_former_owner_reserve_share.py tests/test_weg_payment_transition.py tests/test_weg_statement_recipients.py \
	--deselect tests/test_reserve_ledger.py::test_reserve_migration_roundtrip_below_oldest_affected_revision

test-clock: check-testdb ## The year-bound backend tests on another day (TEST_DAY=2028-02-29; moves the clocks of Python and the test DB)
	@test -n "$(TEST_DAY)" || { echo "usage: make test-clock TEST_DAY=<YYYY-MM-DD>" >&2; exit 2; }
	@$(TESTDB_LOCK); \
	( . ./scripts/test-env.sh && cd backend && VERWALINO_TEST_DAY="$(TEST_DAY)" $(UV_TEST) pytest $(CLOCK_TESTS) $(PYTEST_ARGS) )

test-installer: ## Self-host installer, hosted-server, acceptance-environment, merge script and test-DB lock contract tests (no DB; Docker, uv, npm and gh are faked)
	python3 -B scripts/test-install.py
	python3 -B scripts/test-install-scenarios.py
	cd backend && exec $(UV_LINT) python -B ../scripts/test-self-host.py
	cd backend && $(UV_LINT) python ../scripts/test-server-deploy.py
	cd backend && $(UV_LINT) python ../scripts/test-canary.py
	python3 -B scripts/test-acceptance-env.py
	python3 -B scripts/test-merge-pr.py
	python3 -B scripts/test-testdb-lock.py

test-selfhost-format: ## Opt-in backup format round trip in scratch test databases; owns the test DB lock
	@( $(TESTDB_LOCK); \
	  trap 'exit 130' INT; trap 'exit 143' TERM; \
	  export VERWALINO_FORMAT_TEST=1; \
	  . ./scripts/test-env.sh && cd backend && $(UV_TEST) pytest --noconftest -q tests/test_selfhost_backup_format.py )

test-frontend: frontend/node_modules ## Frontend vitest (single run)
	cd frontend && npm test

test-bdd: ## API BDD scenarios (backend/tests/bdd); browser journeys use test-browser
	@if [ -d backend/tests/bdd ]; then \
	  $(TESTDB_LOCK); \
	  $(MAKE) --no-print-directory check-testdb && \
	  ( unset VERWALINO_TARGET_URL VERWALINO_TARGET_ADMIN_EMAIL VERWALINO_TARGET_ADMIN_PASSWORD; \
	    . ./scripts/test-env.sh && cd backend && $(UV_TEST) pytest tests/bdd $(PYTEST_ARGS) ); \
	else \
	  echo "test-bdd: backend/tests/bdd does not exist yet - skipped"; \
	fi

test-bdd-hosted: ## API BDD scenarios with the hosted deployment policy (same DB lock)
	@HV_DEPLOYMENT_MODE=hosted $(MAKE) --no-print-directory test-bdd

typecheck: frontend/node_modules ## Frontend TypeScript check (tsc -b, no emit)
	cd frontend && npx --no-install tsc -b

test-browser: frontend/node_modules ## Headless browser features; owns the test DB lock and local app processes
	@$(TESTDB_LOCK); \
	$(MAKE) --no-print-directory check-testdb && \
	( unset VERWALINO_TARGET_URL VERWALINO_TARGET_ADMIN_EMAIL VERWALINO_TARGET_ADMIN_PASSWORD; \
	  . ./scripts/test-env.sh && cd backend && $(UV_TEST) pytest tests/bdd --run-browser -m browser $(PYTEST_ARGS) )

test-scenarios-report: frontend/node_modules ## All API and browser features against the local stack; write report/scenarios.json and summary.md
	@$(TESTDB_LOCK); \
	$(MAKE) --no-print-directory check-testdb && \
	( unset VERWALINO_TARGET_URL VERWALINO_TARGET_ADMIN_EMAIL VERWALINO_TARGET_ADMIN_PASSWORD; \
	  . ./scripts/test-env.sh && cd backend && $(UV_TEST) pytest tests/bdd --run-browser --scenario-report ../report $(PYTEST_ARGS) )

screenshots: frontend/node_modules ## Refresh the DESIGN.md foundation screenshots from synthetic records on the test database
	@$(TESTDB_LOCK); \
	$(MAKE) --no-print-directory check-testdb && \
	( unset VERWALINO_TARGET_URL VERWALINO_TARGET_ADMIN_EMAIL VERWALINO_TARGET_ADMIN_PASSWORD; \
	  . ./scripts/test-env.sh && cd backend && VERWALINO_CAPTURE_DESIGN=1 $(UV_TEST) pytest tests/bdd/test_design_foundation.py --run-browser -q -k "foundation_capture or phone_menu" )

# ---- static checks ---------------------------------------------------------

lint: lint-backend lint-frontend typecheck ## ruff + eslint + tsc: the static gate CI runs (the pre-commit hook lints only what is staged)

lint-backend: ## ruff check over backend/ (rule set: [tool.ruff] in backend/pyproject.toml)
	cd backend && $(UV_LINT) ruff check .

lint-frontend: frontend/node_modules ## eslint over frontend/
	cd frontend && npm run lint

docs-check: ## Relative Markdown links and image paths resolve (docs/archive/ excluded)
	python3 scripts/check_docs.py

mail-previews: ## Render all mail templates, gallery and light/dark PNGs (no DB or SMTP)
	cd backend && $(UV_LINT) python scripts/render_mail_previews.py

# ---- review ----------------------------------------------------------------

review-worktree: ## Detached worktree ../verwalino-review-<PR> on the PR's head with the backend environment installed (PR=<n>; no DB lock, no tests)
	@scripts/review-worktree.sh create "$(PR)"

review-worktree-remove: ## Remove that worktree when it is clean and no process uses it (PR=<n>)
	@scripts/review-worktree.sh remove "$(PR)"

# ---- setup -----------------------------------------------------------------

frontend-deps: frontend/node_modules ## Install frontend dependencies (npm ci) when missing or outdated

frontend/node_modules: frontend/package-lock.json
	cd frontend && npm ci --no-audit --no-fund
	@touch frontend/node_modules

hooks: ## Enable pre-commit: lint staged code and always check docs links
	git config core.hooksPath .githooks
	@echo "Enabled .githooks: 'git commit' runs ruff for staged backend Python and eslint for staged frontend TypeScript."
	@echo "The docs link check always runs; eslint is skipped when frontend/node_modules is missing."

check-testdb:
	@(exec 3<>/dev/tcp/127.0.0.1/55432) 2>/dev/null || { \
	  echo "No database on 127.0.0.1:55432. Start the test DB (only this compose file, see AGENTS.md):" >&2; \
	  echo "  docker compose -f infra/docker-compose.declaration-test.yml up -d postgres" >&2; \
	  exit 1; }
