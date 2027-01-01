"""CI plan contracts: stdlib only; gh is faked, git runs on sandbox repositories, no network and no DB.

Run from the repository root: python3 -B scripts/test-ci-plan.py
"""

from contextlib import redirect_stdout
import io
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import ci_plan

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci_plan.py"
WORKFLOW = ROOT / ".github/workflows/tests-on-pr.yaml"
REPO = "itskeKs/verwalino"
MAIN_REF = "refs/heads/main"

# Serves the two reads the plan makes and logs every call; anything else fails loudly.
FAKE_GH = r'''#!/usr/bin/env python3
import json, pathlib, sys, time
base = pathlib.Path(__file__).resolve().parent
state = json.loads((base / "github.json").read_text())
with open(base / "calls", "a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\n")
if state.get("hang"):
    time.sleep(state["hang"])
if state.get("exit"):
    sys.exit(state["exit"])
if "raw" in state:
    print(state["raw"])
    sys.exit(0)
area, endpoint = sys.argv[1], sys.argv[2]
assert area == "api" and len(sys.argv) == 3, sys.argv
path, _, query = endpoint.partition("?")
if path == "repos/@REPO@/actions/workflows/tests-on-pr.yaml/runs":
    assert "head_sha=" + state["asked_sha"] in query.split("&"), endpoint
    assert "event=pull_request" in query.split("&"), endpoint
    print(json.dumps({"workflow_runs": state["runs"]}))
elif path.startswith("repos/@REPO@/actions/runs/") and path.endswith("/jobs"):
    assert "filter=latest" in query.split("&"), endpoint
    print(json.dumps({"jobs": state["jobs"][path.split("/")[-2]]}))
else:
    sys.exit("fake gh: unexpected endpoint " + endpoint)
'''

# What issue #1554 says must run the full set, one path per class, and the four places inside product trees that
# refuted the path rules of PR #1551; plain product files stand beside them.
ALWAYS_FULL = {
    "shared test infrastructure": "backend/tests/conftest.py",
    "test data": "backend/tests/fixtures/sample.json",
    "configuration": "backend/pyproject.toml",
    "migration": "backend/migrations/versions/0001_first.py",
    "workflow": ".github/workflows/tests-on-pr.yaml",
    "script": "scripts/ci_plan.py",
    "backend lock file": "backend/uv.lock",
    "frontend lock file": "frontend/package-lock.json",
    "place 1": "frontend/src/lib/transliteratedSpellings.json",
    "place 2": "frontend/src/lib/design-debt/colors.json",
    "place 3": "docs/acceptance/data/sample.csv",
    "place 4": "backend/app/core/declaration_test_database.py",
    "backend service": "backend/app/services/rent.py",
    "page": "frontend/src/pages/RentPage.tsx",
    "documentation": "docs/roadmap.md",
}


class PlanCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repo"
        self.commits = 0
        self.bin = self.base / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text(FAKE_GH.replace("@REPO@", REPO))
        (self.bin / "gh").chmod(0o755)
        subprocess.run(["git", "init", "-q", "--template=", "-b", "main", str(self.repo)], check=True, env=self.git_env())
        self.base_commit = self.commit({"app.txt": "base\n"})
        self.head = self.commit({"feature.txt": "feature\n"}, self.base_commit)
        self.merge = self.commit({}, self.base_commit, self.head)
        self.prove(self.head)

    def git_env(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(HOME=str(self.base), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", LC_ALL="C",
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        return env

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True, text=True,
                              env=self.git_env()).stdout.strip()

    def commit(self, files, *parents):
        """A commit of the present tree plus `files`, with exactly these parents; HEAD moves to it.

        The number in the message keeps two commits of one tree and one second apart."""
        self.commits += 1
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            self.git("add", "-f", name)
        sha = self.git("commit-tree", self.git("write-tree"), "-m", f"commit {self.commits}",
                       *[part for parent in parents for part in ("-p", parent)])
        self.git("update-ref", "--no-deref", "HEAD", sha)
        return sha

    # ---- GitHub ----------------------------------------------------------

    def github(self, **state):
        (self.bin / "github.json").write_text(json.dumps(state))

    def run_row(self, sha, **changes):
        return {"id": 501, "run_number": 40, "head_sha": sha, "event": "pull_request", "status": "completed",
                "conclusion": "success", "html_url": "https://github.example/runs/501", **changes}

    def job_rows(self, conclusion="success"):
        return [{"name": "Docs (Markdown links, agent rules)", "status": "completed", "conclusion": "success"},
                {"name": "Full run", "status": "completed", "conclusion": conclusion}]

    def prove(self, sha, runs=None, jobs=None):
        self.github(asked_sha=sha, runs=[self.run_row(sha)] if runs is None else runs,
                    jobs={"501": self.job_rows() if jobs is None else jobs, "502": self.job_rows()})

    def gh_calls(self):
        path = self.bin / "calls"
        return path.read_text().splitlines() if path.exists() else []

    # ---- running ---------------------------------------------------------

    def environment(self, **changes):
        return {**self.git_env(), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "REPO": REPO, "GH_TOKEN": "t",
                "GITHUB_OUTPUT": str(self.base / "output"), "GITHUB_STEP_SUMMARY": str(self.base / "summary"), **changes}

    def pull_request(self, **changes):
        return self.environment(**{"EVENT_NAME": "pull_request", "REF": "refs/pull/7/merge", "BASE_REF": "main",
                                   "HEAD_SHA": self.head, **changes})

    def push(self, **changes):
        return self.environment(**{"EVENT_NAME": "push", "REF": MAIN_REF, "BASE_REF": "", "HEAD_SHA": "", **changes})

    def plan(self, env, cwd=None):
        """The outputs of one run; the exit status must be 0 whatever happened."""
        for name in ("output", "summary"):
            (self.base / name).unlink(missing_ok=True)
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), "plan"], cwd=cwd or self.repo, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return self.outputs()

    def outputs(self):
        self.summary = (self.base / "summary").read_text()
        return dict(line.split("=", 1) for line in (self.base / "output").read_text().splitlines())

    def assertPlan(self, outputs, mode, proof):
        self.assertEqual((outputs["mode"], outputs["proof"]), (mode, proof), self.summary)
        self.assertIn(f"`{mode}`", self.summary)
        self.assertRegex(self.summary, r"(?m)^- Reason: \S")


class PullRequestPlanTests(PlanCase):
    def test_a_head_that_contains_main_is_a_full_run_that_proves_its_tree(self):
        outputs = self.plan(self.pull_request())
        self.assertPlan(outputs, "full", "true")
        self.assertEqual(outputs["tree"], self.git("rev-parse", f"{self.head}^{{tree}}"))

    def test_a_run_that_did_not_test_the_tree_of_the_head_proves_nothing(self):
        with self.subTest("another base"):
            self.assertPlan(self.plan(self.pull_request(BASE_REF="feat/other")), "full", "false")
        with self.subTest("the merge commit is not of this head"):
            self.assertPlan(self.plan(self.pull_request(HEAD_SHA=self.base_commit)), "full", "false")
        with self.subTest("no merge commit"):
            self.git("update-ref", "--no-deref", "HEAD", self.head)
            self.assertPlan(self.plan(self.pull_request()), "full", "false")
        with self.subTest("behind main"):
            main = self.commit({"other.txt": "main moved\n"}, self.base_commit)
            self.commit({}, main, self.head)
            self.assertPlan(self.plan(self.pull_request()), "full", "false")

    def test_every_pull_request_runs_everything_whatever_it_changes_and_whatever_is_proven(self):
        for kind, path in ALWAYS_FULL.items():
            with self.subTest(kind, path=path):
                head = self.commit({path: f"changed for {kind}\n"}, self.base_commit)
                self.commit({}, self.base_commit, head)
                self.prove(head)
                self.assertPlan(self.plan(self.pull_request(HEAD_SHA=head)), "full", "true")
        # A pull request never asks what was proven before, so no answer can shorten its run.
        self.assertEqual(self.gh_calls(), [])


class MainPlanTests(PlanCase):
    def test_a_merge_whose_tree_has_a_proven_full_run_is_reused_and_names_that_run(self):
        self.assertPlan(self.plan(self.push()), "reuse", "false")
        self.assertIn("https://github.example/runs/501", self.summary)

    def test_the_two_commits_deep_checkout_of_ci_is_enough(self):
        self.git("update-ref", "refs/heads/main", self.merge)
        self.git("clone", "-q", "--depth", "2", f"file://{self.repo}", str(self.base / "shallow"), cwd=self.base)
        self.assertPlan(self.plan(self.push(), cwd=self.base / "shallow"), "reuse", "false")

    def test_a_commit_that_is_no_plain_merge_of_a_proven_tree_runs_everything(self):
        with self.subTest("one parent"):
            self.commit({}, self.head)
            self.assertPlan(self.plan(self.push()), "full", "false")
        with self.subTest("three parents"):
            other = self.commit({}, self.base_commit)
            self.commit({}, self.base_commit, self.head, other)
            self.assertPlan(self.plan(self.push()), "full", "false")
        with self.subTest("another tree"):
            self.commit({"extra.txt": "only in the merge\n"}, self.base_commit, self.head)
            self.assertPlan(self.plan(self.push()), "full", "false")

    def test_a_head_without_a_proven_full_run_runs_everything(self):
        row = self.run_row
        head, green = self.head, row(self.head)
        older = {"id": 502, "run_number": 39}
        cases = {
            "no run": ([], None),
            "in progress": ([row(head, status="in_progress", conclusion=None)], None),
            "failed": ([row(head, conclusion="failure")], None),
            "cancelled": ([row(head, conclusion="cancelled")], None),
            "another commit": ([row(self.base_commit)], None),
            "a dispatched run": ([row(head, event="workflow_dispatch")], None),
            "newest red, older green": ([row(head, conclusion="failure"), row(head, **older)], None),
            "newest red, listed last": ([row(head, **older), row(head, conclusion="failure")], None),
            "marker skipped": ([green], self.job_rows("skipped")),
            "marker failed": ([green], self.job_rows("failure")),
            "marker missing": ([green], self.job_rows()[:1]),
            "no jobs": ([green], []),
        }
        for name, (runs, jobs) in cases.items():
            with self.subTest(name):
                self.prove(head, runs=runs, jobs=jobs)
                self.assertPlan(self.plan(self.push()), "full", "false")

    def test_no_usable_answer_of_gh_runs_everything_and_does_not_fail(self):
        for name, state in {"error": {"exit": 1}, "not JSON": {"raw": "<html>"}, "a list": {"raw": "[]"},
                            "null rows": {"raw": '{"workflow_runs": null}'}, "odd rows": {"raw": '{"workflow_runs": [1]}'},
                            "empty": {"raw": ""}}.items():
            with self.subTest(name):
                self.github(**state)
                self.assertPlan(self.plan(self.push()), "full", "false")
        with self.subTest("no gh"):
            (self.bin / "gh").rename(self.bin / "gone")
            env = self.push(PATH=str(self.bin))
            os.symlink(subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip(), self.bin / "git")
            self.assertPlan(self.plan(env), "full", "false")

    def test_a_gh_that_hangs_runs_everything_and_does_not_fail(self):
        self.github(hang=30)
        previous = os.getcwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.repo)
        with mock.patch.dict(os.environ, self.push(), clear=True), mock.patch.object(ci_plan, "COMMAND_SECONDS", 1), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ci_plan.main(["plan"]), 0)
        self.assertPlan(self.outputs(), "full", "false")

    def test_a_checkout_git_cannot_read_runs_everything_and_does_not_fail(self):
        for env in (self.push(), self.pull_request()):
            with self.subTest(env["EVENT_NAME"]):
                self.assertPlan(self.plan(env, cwd=self.base), "full", "false")

    def test_every_other_event_runs_everything(self):
        for event, ref in (("workflow_dispatch", MAIN_REF), ("schedule", MAIN_REF), ("", MAIN_REF), ("push", "refs/heads/feat/x"),
                           ("push", "refs/tags/main"), ("push", "main"), ("pull_request_target", MAIN_REF)):
            with self.subTest(event=event, ref=ref):
                self.assertPlan(self.plan(self.push(EVENT_NAME=event, REF=ref)), "full", "false")


class VerifyTests(unittest.TestCase):
    OUTCOMES = ("success", "failure", "cancelled", "skipped", "")

    def verify(self, event, ref, mode, plan, *results):
        with redirect_stdout(io.StringIO()):
            return ci_plan.main(["verify", "--event", event, "--ref", ref, "--mode", mode, "--plan", plan, *results])

    def test_only_two_combinations_are_green(self):
        places = {("pull_request", "refs/pull/7/merge"), ("push", MAIN_REF), ("push", "refs/heads/feat/x"),
                  ("workflow_dispatch", MAIN_REF), ("pull_request", MAIN_REF)}
        for (event, ref), mode, plan in itertools.product(places, ("full", "reuse", ""), self.OUTCOMES):
            green = [results for results in itertools.product(self.OUTCOMES, repeat=2)
                     if self.verify(event, ref, mode, plan, *results) == 0]
            expected = []
            if plan == "success" and mode == "full":
                expected = [("success", "success")]
            elif (event, ref, mode, plan) == ("push", MAIN_REF, "reuse", "success"):
                expected = [("skipped", "skipped")]
            with self.subTest(event=event, ref=ref, mode=mode, plan=plan):
                self.assertEqual(green, expected)

    def test_a_check_of_no_job_at_all_is_not_green(self):
        with self.assertRaises(SystemExit) as stopped, mock.patch("sys.stderr", io.StringIO()):
            self.verify("pull_request", "refs/pull/7/merge", "full", "success")
        self.assertNotEqual(stopped.exception.code, 0)


def workflow_jobs():
    body = WORKFLOW.read_text().split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([\w-]+):\n", body)
    return dict(zip(parts[1::2], parts[2::2]))


def job_key(job, key):
    found = re.findall(rf"(?m)^    {key}: (.*)$", job)
    assert len(found) < 2, (key, found)
    return found[0] if found else None


def steps(job):
    return re.split(r"(?m)^      - ", job.split("    steps:\n", 1)[1])[1:]


def commands(job):
    """Every line of the job that starts a suite or a check of this repository, as written."""
    lines = [re.sub(r"^(?:- )?run: ", "", line.strip()) for line in job.splitlines()]
    return [line for line in lines if not line.startswith("#") and re.search(r"\bmake |\bscripts/[\w-]+\.py\b", line)]


class WorkflowWiringTests(unittest.TestCase):
    HEAVY = "needs.plan.outputs.mode != 'reuse'"
    # Every job: its name, needs and if. A new job fails here until somebody decides what a reused run does with it.
    JOBS = {
        "plan": ("Plan (full run or reuse)", None, None),
        "backend-shards": ("Backend shard ${{ matrix.shard }}/8", "plan", HEAVY),
        "backend-hosted": ("Backend hosted scenarios ${{ matrix.shard }}/4", "plan", HEAVY),
        "backend-clock": ("Backend clock ${{ matrix.years }} year(s) ahead", "plan", HEAVY),
        "backend-checks": ("Backend checks (ruff, installer, collection)", "plan", HEAVY),
        "backend": ("Backend (ruff, pytest)", "[plan, backend-shards, backend-hosted, backend-clock, backend-checks]", "always()"),
        "frontend": ("Frontend (eslint, tsc, vitest)", None, None),
        "browser-shards": ("Browser shard ${{ matrix.shard }}/8", "plan", HEAVY),
        "browser": ("Browser (Chromium features)", "[plan, browser-shards]", "always()"),
        "docs": ("Docs (Markdown links, agent rules)", None, None),
        "full-run": ("Full run", "[plan, backend, frontend, browser, docs]", "needs.plan.outputs.proof == 'true'"),
    }

    def test_every_job_has_the_condition_the_plan_relies_on(self):
        jobs = workflow_jobs()
        self.assertEqual(set(jobs), set(self.JOBS))
        for name, expected in self.JOBS.items():
            with self.subTest(name):
                self.assertEqual(tuple(job_key(jobs[name], key) for key in ("name", "needs", "if")), expected)
        # A job or step that may fail without turning its result red would make every proof worthless.
        self.assertNotIn("continue-on-error", WORKFLOW.read_text())

    # A successful `Full run` replaces a run on main, so what the jobs before it execute is pinned: a job that leaves tests
    # out and still succeeds would prove a tree it did not test.
    SHARD = "-q -p no:randomly --splits {} --group ${{{{ matrix.shard }}}} --splitting-algorithm least_duration"
    MEASURED = " --durations-path {}-${{{{ matrix.shard }}}}.json --store-durations --clean-durations"
    SPLITS = {"backend-shards": 8, "backend-hosted": 4, "browser-shards": 8}
    YEARS = {"backend-clock": 2}  # not a split: each job runs the same files, so many years ahead (#1614)
    COMMANDS = {
        "backend-shards": [f'make test-backend PYTEST_ARGS="{SHARD.format(8)}{MEASURED.format("test-durations")}"'],
        "backend-hosted": [f'make test-bdd-hosted PYTEST_ARGS="{SHARD.format(4)}"'],
        "backend-clock": [
            """make test-clock TEST_DAY="$(date -d '+${{ matrix.years }} year' +%F)" PYTEST_ARGS="-q -p no:randomly\""""],
        "backend-checks": [
            "make lint-backend", "python3 -B scripts/test-backend-shards.py",
            "uv run --locked --extra dev --extra ops python ../scripts/backend_test_shards.py check 8",
            "uv run --locked --extra dev --extra ops python ../scripts/backend_test_shards.py check 8 --browser",
            "make test-installer"],
        "frontend": ["make frontend-deps", "make lint-frontend", "make typecheck", "make test-frontend"],
        "browser-shards": [
            "make frontend-deps",
            f'make test-browser PYTEST_ARGS="{SHARD.format(8)}{MEASURED.format("test-durations-browser")}"'],
        "docs": ["make docs-check", "make test-agent-rules", "make test-scenario-issues", "make test-record-finding",
                 "make test-review-worktree", "make test-ci-plan", "make test-acceptance-handoff"],
    }

    def test_the_workflow_starts_on_every_pull_request_and_every_push_to_main(self):
        head = WORKFLOW.read_text().split("\njobs:\n", 1)[0]
        self.assertEqual(re.search(r"(?ms)^on:\n(.*?)(?=^\S)", head)[1].rstrip(),
                         "  pull_request:\n  push:\n    branches: [main]\n  workflow_dispatch:")

    def test_every_sharded_job_runs_all_groups_of_its_split(self):
        jobs = workflow_jobs()
        self.assertEqual({name for name, job in jobs.items() if "strategy:" in job}, {*self.SPLITS, *self.YEARS})
        for name, count in {**self.SPLITS, **self.YEARS}.items():
            with self.subTest(name):
                strategy = re.search(r"(?m)^    strategy:\n((?: {6}.*\n)+)", jobs[name])[1]
                groups = ", ".join(map(str, range(1, count + 1)))
                key = "years" if name in self.YEARS else "shard"
                self.assertEqual(strategy, f"      fail-fast: false\n      matrix:\n        {key}: [{groups}]\n")

    def test_every_job_behind_the_marker_runs_its_whole_suite_on_the_checked_out_tree(self):
        jobs = workflow_jobs()
        # plan and full-run test nothing; the two result jobs have their own contract below.
        self.assertEqual(set(self.COMMANDS), set(jobs) - {"plan", "full-run", "backend", "browser"})
        for name, expected in self.COMMANDS.items():
            with self.subTest(name):
                self.assertEqual(commands(jobs[name]), expected)
                for step in steps(jobs[name]):
                    if not step.startswith("name: Upload shard duration measurements\n"):
                        self.assertNotRegex(step, r"(?m)^(?: +)?if:")
                # Nothing swallows a failure or narrows a selection from outside the command.
                self.assertNotRegex(jobs[name], r"\|\||\bset \+|\bexit\b|\bshell:|PYTEST_ADDOPTS|GITHUB_ENV")
        self.assertNotRegex(WORKFLOW.read_text().split("\njobs:\n", 1)[0], r"(?m)^env:")
        for name, job in jobs.items():
            for step in steps(job):
                if "uses: actions/checkout@" in step and name != "plan":
                    with self.subTest(name, step="checkout"):
                        self.assertNotRegex(step, r"(?m)^ +with:")

    def test_the_plan_reads_two_commits_with_read_only_permissions(self):
        job = workflow_jobs()["plan"]
        self.assertIn("    permissions:\n      contents: read\n      actions: read\n    outputs:\n", job)
        self.assertEqual(job_key(job, "timeout-minutes"), "5")
        self.assertRegex(steps(job)[0], r"(?m)^        with:\n          fetch-depth: 2\n\s*\Z")
        for name in ("mode", "proof", "tree"):
            self.assertIn(f"      {name}: ${{{{ steps.plan.outputs.{name} }}}}\n", job)
        plan = steps(job)[1]
        for line in ("id: plan", "EVENT_NAME: ${{ github.event_name }}", "REF: ${{ github.ref }}",
                     "BASE_REF: ${{ github.base_ref }}", "HEAD_SHA: ${{ github.event.pull_request.head.sha }}",
                     "REPO: ${{ github.repository }}", "GH_TOKEN: ${{ github.token }}", "run: python3 scripts/ci_plan.py plan"):
            self.assertRegex(plan, rf"(?m)^ +{re.escape(line)}$")

    def test_both_result_jobs_verify_every_job_they_stand_for(self):
        jobs = workflow_jobs()
        for name, needed in {"backend": ("backend-shards", "backend-hosted", "backend-clock", "backend-checks"),
                             "browser": ("browser-shards",)}.items():
            with self.subTest(name):
                checkout, verify, *durations = steps(jobs[name])
                self.assertIn("uses: actions/checkout@", checkout)
                self.assertNotRegex(checkout + verify, r"(?m)^ +if:")
                command = verify.split("run: >-\n", 1)[1].split()
                self.assertEqual(command[:11], [
                    "python3", "scripts/ci_plan.py", "verify", "--event", '"$EVENT_NAME"', "--ref", '"$REF"',
                    "--mode", '"$MODE"', "--plan", '"$PLAN_RESULT"'])
                environment = dict(re.findall(r"(?m)^ +(\w+): \$\{\{ (\S+) \}\}$", verify))
                self.assertEqual({key: environment[key] for key in ("EVENT_NAME", "REF", "MODE", "PLAN_RESULT")}, {
                    "EVENT_NAME": "github.event_name", "REF": "github.ref", "MODE": "needs.plan.outputs.mode",
                    "PLAN_RESULT": "needs.plan.result"})
                results = [environment[argument.strip('"$')] for argument in command[11:]]
                self.assertEqual(results, [f"needs.{job}.result" for job in needed])
                self.assertEqual(len(durations), 3)
                for step in durations:
                    self.assertIn(f"        if: {self.HEAVY}\n", step)

    def test_the_marker_carries_the_name_the_plan_and_the_merge_look_for(self):
        self.assertEqual(self.JOBS["full-run"][0], ci_plan.FULL_RUN)
        self.assertEqual(WORKFLOW.name, ci_plan.WORKFLOW)
        self.assertEqual(len(steps(workflow_jobs()["full-run"])), 1)

    def test_the_contract_runs_in_make_test_and_in_the_docs_job(self):
        makefile = (ROOT / "Makefile").read_text()
        test_line = next(line for line in makefile.splitlines() if line.startswith("test:"))
        self.assertIn("test-ci-plan", test_line.split("##")[0].split())
        self.assertIn("\tpython3 -B scripts/test-ci-plan.py\n", makefile)
        self.assertIn("run: make test-ci-plan\n", workflow_jobs()["docs"])


# The server credentials, and the ways to get them without naming one (index, filter, whole context, inherit).
DEPLOY_SECRET = re.compile(
    r"(?i)\bsecrets\s*(?:\.\s*(?:DEPLOY_|\*)|\[)|\btoJSON\s*\(\s*secrets\s*\)|\bsecrets:\s*inherit\b")
OWNER_CONDITION = "github.triggering_actor == github.repository_owner"
# After a workflow_run, github.triggering_actor does not name the person who re-ran the upstream run.
UPSTREAM_CONDITION = "github.event.workflow_run.triggering_actor.login == github.repository_owner"
DISPATCH_CONDITION = "github.event_name == 'workflow_dispatch'"
# Any mention of the trigger outside comments, however `on:` is written; `github.event.workflow_run.x` is not one.
WORKFLOW_RUN_TRIGGER = re.compile(r"(?m)^[^#\n]*\bworkflow_run\b(?!\.)")


def job_condition(job):
    """The job's `if` on one line, block scalar or not; empty without one."""
    found = re.search(r"(?m)^    if:(.*)\n((?:(?: {5,}.*| *)\n)*)", job)
    if not found:
        return ""
    first = re.sub(r"^\s*[>|][+-]?\s*$", "", found[1])
    # YAML ends a plain line at " #": a clause that only stands in a comment is not part of the condition.
    # A block scalar keeps "#" as text, so nothing is dropped there.
    lines = f"{first}\n{found[2]}".split("\n")
    if first == found[1]:
        lines = [re.sub(r"^((?:[^'#]|'[^']*')*?)(?:^|\s)#.*$", r"\1", line) for line in lines]
    return re.sub(r"^\$\{\{ *(.*?) *\}\}$", r"\1", " ".join(" ".join(lines).split()))


def required(condition, *clauses):
    """Whether the job stays skipped while all `clauses` are false, however its other comparisons come out.

    Each other comparison counts as true, which lets the job start most easily; a negation would turn that round
    and is refused."""
    flat = re.sub(r"'[^']*'", lambda quoted: re.sub(r"[&|()!]", "_", quoted[0]), condition)

    def holds(expression):
        return any(all(atom.strip() not in (*clauses, "false") for atom in term.split("&&"))
                   for term in expression.split("||"))

    replaced = 1
    while replaced:
        flat, replaced = re.subn(r"\(([^()]*)\)", lambda group: "true" if holds(group[1]) else "false", flat)
    return not re.search(r"!(?!=)", flat) and not holds(flat)


def deploy_secret_readers(workflow):
    """Every part of a workflow that reads a server credential, and whether it has the environment and owner conditions.

    Text outside the jobs, such as a workflow-wide `env:`, has neither."""
    head, _, body = workflow.partition("\njobs:\n")
    parts = [head, *re.split(r"(?m)^(?=(?:  )?[^ #\n])", body)]
    after_a_run = WORKFLOW_RUN_TRIGGER.search(workflow)

    def bound(part):
        condition = job_condition(part)
        return (job_key(part, "environment") == "deploy" and required(condition, OWNER_CONDITION)
                and (not after_a_run or required(condition, UPSTREAM_CONDITION, DISPATCH_CONDITION)))

    return [(part.split(":", 1)[0].strip(), bound(part)) for part in parts if DEPLOY_SECRET.search(part)]


class DeployBindingTests(unittest.TestCase):
    # The jobs that reach the server today, so that the sweep cannot pass by finding nothing.
    DEPLOY_JOBS = {("deploy.yaml", "deploy"), ("deploy-staging.yaml", "deploy"), ("website.yml", "deploy")}
    BOUND = f"    environment: deploy\n    if: {OWNER_CONDITION}\n"

    def test_every_job_that_reads_a_deploy_secret_has_the_environment_and_the_owner_condition(self):
        readers = [(path.name, job, bound) for path in sorted((ROOT / ".github/workflows").glob("*.y*ml"))
                   for job, bound in deploy_secret_readers(path.read_text())]
        self.assertLessEqual(self.DEPLOY_JOBS, {(name, job) for name, job, _ in readers})
        self.assertEqual([(name, job) for name, job, bound in readers if not bound], [])

    def readers(self, job=BOUND, head="on: push\n", read="KEY: ${{ secrets.DEPLOY_SSH_KEY }}", tail=""):
        ship = f"  ship:\n{job}    runs-on: ubuntu-latest\n    env:\n      {read}\n"
        return deploy_secret_readers(f"{head}\njobs:\n{ship}{tail}")

    def test_only_a_job_with_both_bindings_passes(self):
        environment, condition = self.BOUND.splitlines(keepends=True)
        block = f"    if: >-\n      {OWNER_CONDITION} &&\n      (github.ref == 'a' ||\n      github.ref == 'b')\n"
        for name, job in {"one line": self.BOUND, "block with a grouped ||": environment + block}.items():
            with self.subTest(name):
                self.assertEqual(self.readers(job), [("ship", True)])
        unbound = {
            "no environment": condition,
            "another environment": "    environment: staging\n" + condition,
            "no condition": environment,
            "owner as an alternative": f"{environment}    if: {OWNER_CONDITION} || github.ref == 'a'\n",
            "|| beside the owner": f"{environment}    if: github.ref == 'a' || github.ref == 'b' && {OWNER_CONDITION}\n",
            "owner only in a comment": f"{environment}    if: github.ref == 'a' # && {OWNER_CONDITION}\n",
            "|| behind a # in a block": f"{environment}    if: >-\n      {OWNER_CONDITION} && github.ref != 'x\n      # ' || true\n",
            "owner only quoted": f"{environment}    if: github.ref == '&& {OWNER_CONDITION} &&'\n",
            "|| after a blank line": f"{environment}{block}\n      || github.ref == 'c'\n",
            "|| on a shallow continuation": f"{environment}    if: {OWNER_CONDITION} &&\n     github.ref || true\n",
        }
        for name, job in unbound.items():
            with self.subTest(name):
                self.assertEqual(self.readers(job), [("ship", False)])

    def test_a_job_after_a_workflow_run_also_needs_the_owner_behind_that_run(self):
        environment, owner = self.BOUND.splitlines(keepends=True)
        head = "on:\n  workflow_run:\n    workflows: [Build]\n"
        upstream = f"{UPSTREAM_CONDITION} && github.event.workflow_run.conclusion == 'success'"
        bound = {
            "beside the owner": f"{owner.rstrip()} && {upstream}\n",
            "beside a manual dispatch": f"{owner.rstrip()} && ({DISPATCH_CONDITION} || ({upstream}))\n",
        }
        for name, condition in bound.items():
            with self.subTest(name):
                self.assertEqual(self.readers(environment + condition, head=head), [("ship", True)])
        unbound = {
            "no upstream clause": owner,
            "upstream as an alternative": f"{owner.rstrip()} && ({UPSTREAM_CONDITION} || github.ref == 'a')\n",
            "upstream beside one alternative": f"{owner.rstrip()} && (github.ref == 'a' || {upstream})\n",
            "upstream only for a dispatch": f"{owner.rstrip()} && ({DISPATCH_CONDITION} && {upstream} || true)\n",
            "upstream negated": f"{owner.rstrip()} && !({UPSTREAM_CONDITION})\n",
        }
        for name, condition in unbound.items():
            with self.subTest(name):
                self.assertEqual(self.readers(environment + condition, head=head), [("ship", False)])
        with self.subTest("the list form of on:"):
            self.assertEqual(self.readers(head="on: [push, workflow_run]\n"), [("ship", False)])

    def test_a_reader_beside_a_bound_job_is_reported(self):
        for read in ("KEY: ${{ secrets['DEPLOY_HOST'] }}", "ALL: ${{ toJSON(secrets) }}",
                     "ALL: ${{ toJSON (secrets) }}", "secrets: inherit"):
            with self.subTest(read):
                self.assertEqual(self.readers(job="", read=read), [("ship", False)])
        key = "${{ secrets.DEPLOY_SSH_KEY }}"
        with self.subTest("a later job"):
            found = self.readers(tail=f"  other: # new\n    env:\n      KEY: {key}\n")
            self.assertEqual(found, [("ship", True), ("other", False)])
        with self.subTest("the whole workflow"):
            self.assertIn(("env", False), self.readers(head=f"env:\n  KEY: {key}\n", read="KEY: x"))


if __name__ == "__main__":
    unittest.main()
