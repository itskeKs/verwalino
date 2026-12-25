"""Scenario filing contracts; all GitHub calls are recorded by fakes."""
from copy import deepcopy
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import scenario_issues as reporter


ROOT = Path(__file__).resolve().parents[1]
RUN = "https://github.com/example/project/actions/runs/101"
OMITTED = re.compile(r"… (\d+) further")


def run_url(number):
    return RUN.replace("101", str(number))


def scenario(**changes):
    return {
        "feature": "Bank statement import", "scenario": "Importing a statement adds entries",
        "tags": [], "outcome": "failed", "error": None,
        "steps": [{"keyword": "Then", "name": "the entries are visible", "outcome": "failed",
                   "error": {"type": "builtins.AssertionError", "message": "expected 2 entries, got 0"}}],
        "artifacts": ["artifacts/abc/last-response.json"], **changes,
    }


def failing(name, *, step="the entries are visible", kind="builtins.AssertionError", message=None, **changes):
    """A failed scenario named `name`; its message names it, so errors can be told apart."""
    return scenario(scenario=name, steps=[{"keyword": "Then", "name": step, "outcome": "failed",
                                           "error": {"type": kind, "message": message or f"message of {name}"}}],
                    **changes)


def passing():
    return scenario(outcome="passed")


def token(row):
    return reporter.fingerprint(row, row["steps"][0])[1]


def ran_as(outcome, row):
    """The row as the run left it: the scenario passed, or it was collected and never reached."""
    step = {"error": None, "outcome": outcome}
    return {**row, "outcome": outcome, "error": None, "steps": [{**one, **step} for one in row["steps"]]}


def passed(row):
    return ran_as("passed", row)


def skipped(row):
    return ran_as("skipped", row)


def report(*rows, mode="selfhost", day="2026-10-30"):
    return {"run": {"started": f"{day}T03:00:00+00:00", "finished": f"{day}T03:01:00+00:00",
                    "mode": mode, "git_sha": "a" * 40}, "scenarios": list(rows)}


class FakeGitHubClient:
    def __init__(self):
        self.calls = []
        self.issues = []
        self.comments = {}

    def search(self, token):
        self.calls.append(("search", token))
        # Deliberately fuzzy, like GitHub search: the reporter must match the marker.
        return deepcopy(self.issues)

    def create(self, title, body, labels):
        self.calls.append(("create", title, body, labels))
        issue = {"number": len(self.issues) + 1, "state": "open", "title": title, "body": body, "labels": labels}
        self.issues.append(issue)
        return deepcopy(issue)

    def comment(self, number, body):
        self.calls.append(("comment", number, body))
        self.comments.setdefault(number, []).append({"body": body})

    def edit(self, number, **fields):
        self.calls.append(("edit", number, fields))
        self.issues[number - 1].update(fields)


class ScenarioIssueTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeGitHubClient()
        self.output = io.StringIO()

    def file(self, data, run=RUN, **kwargs):
        return reporter.file_failures(data, self.client, run_url=run, root=ROOT, output=self.output, **kwargs)

    def kinds(self, name):
        return [call for call in self.client.calls if call[0] == name]

    def listed(self, issue):
        return [line for line in issue["body"].splitlines() if line.startswith("- `")]

    def test_canary_fingerprint_label_and_open_issue_deduplication(self):
        row = scenario(feature="canary", scenario="Hosted canary", tags=["canary"],
                       steps=[{"name": "tenant-ledger", "outcome": "failed", "error": {"type": "HTTP503"}}])
        self.assertEqual(reporter.fingerprint(row, row["steps"][0])[0], "canary")
        self.file(report(row))
        self.file(report(row), run=RUN + "2")
        self.assertEqual(len(self.client.issues), 1)
        issue = self.client.issues[0]
        self.assertIn("canary", issue["labels"])
        self.assertIn("scripts/canary.py", issue["body"])
        self.assertNotIn("make test-scenarios-report", issue["body"])
        self.assertEqual(len(self.client.comments[1]), 1)

    def test_canary_step_and_error_changes_keep_one_issue_and_one_comment_per_failing_run(self):
        row = scenario(feature="canary", scenario="Hosted canary", tags=["canary"], steps=[
            {"name": "tenant-ledger", "outcome": "failed", "error": {"type": "HTTP502"}},
            {"name": "cleanup", "outcome": "failed", "error": {"type": "Timeout"}},
        ])
        self.file(report(row))
        create, = [call for call in self.client.calls if call[0] == "create"]
        self.assertIn("tenant-ledger", create[1])
        self.assertIn("HTTP502", create[1])
        for text in ("tenant-ledger", "HTTP502", "cleanup", "Timeout"):
            self.assertIn(text, create[2])
        row["steps"] = [{"name": "login", "outcome": "failed", "error": {"type": "Timeout"}}]
        self.file(report(row), run=RUN + "2")
        self.file(report(row), run=RUN + "3")
        self.assertEqual(len(self.client.issues), 1)
        self.assertEqual(len(self.client.comments[1]), 2)
        for comment in self.client.comments[1]:
            self.assertIn("login", comment["body"])
            self.assertIn("Timeout", comment["body"])

    def test_canary_cli_emits_created_only_after_a_new_issue_is_actually_filed(self):
        row = scenario(feature="canary", scenario="Hosted canary", tags=["canary"], steps=[
            {"name": "login", "outcome": "failed", "error": {"type": "HTTP502"}}])
        with tempfile.TemporaryDirectory() as temp:
            report_path, output_path = Path(temp) / "report.json", Path(temp) / "output"
            report_path.write_text(json.dumps(report(row)))
            args = ["--report", str(report_path), "--repo", "example/project", "--run-url", RUN]
            with patch.object(reporter, "GitHubClient", return_value=self.client), \
                    patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                for expected in ("true", "false"):
                    output_path.unlink(missing_ok=True)
                    self.assertEqual(reporter.main(args), 0)
                    self.assertEqual(output_path.read_text(), f"canary_issue_created={expected}\n")
                self.client.issues[0]["state"] = "closed"
                output_path.unlink()
                self.assertEqual(reporter.main(args), 0)
                self.assertEqual(output_path.read_text(), "canary_issue_created=true\n")
                self.assertEqual(len(self.client.issues), 2)
                output_path.unlink()
                self.assertEqual(reporter.main([*args, "--dry-run"]), 0)
                self.assertFalse(output_path.exists())
                self.client.calls.clear()
                self.client.issues.clear()
                with patch.object(self.client, "create", side_effect=ValueError("fake API failure")), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(reporter.main(args), 1)
                self.assertFalse(output_path.exists())

    def test_a_canary_report_never_touches_the_collected_issue(self):
        self.file(report(failing("Failure A")))
        collected = deepcopy(self.client.issues[0])
        row = scenario(feature="canary", scenario="Hosted canary", tags=["canary"],
                       steps=[{"name": "login", "outcome": "failed", "error": {"type": "HTTP502"}}])
        self.client.calls.clear()
        self.file(report(row), run=run_url(102))
        self.assertEqual(self.client.issues[0], collected)
        self.assertEqual(self.client.issues[1]["labels"], ["scenario", "canary"])
        self.assertEqual(self.kinds("edit"), [])
        self.client.calls.clear()
        self.file(report(scenario(feature="canary", scenario="Hosted canary", outcome="passed")), run=run_url(103))
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.client.issues[0], collected)

    def test_structured_exception_class_ignores_volatile_messages_but_step_changes_identity(self):
        first = scenario()
        second = deepcopy(first)
        second["steps"][0]["error"]["message"] = "request c78a: /tmp/new-444.json at 2027-01-01"
        self.assertEqual(reporter.fingerprint(first, first["steps"][0]),
                         reporter.fingerprint(second, second["steps"][0]))
        second["steps"][0]["name"] = "the balance is visible"
        self.assertNotEqual(reporter.fingerprint(first, first["steps"][0]),
                            reporter.fingerprint(second, second["steps"][0]))

    def test_fallback_normalizes_ids_paths_timestamps_and_numbers(self):
        first = scenario()
        second = deepcopy(first)
        first["steps"][0]["error"] = {"message": (
            "request_id=req-ABCz id=opaqueX 5bf53bb8-1f9e-4aee-a09a-a47a3ae40e34 "
            "at 2026-10-30T03:12:34.123Z /tmp/run-123/a.json count 43\ntrace one")}
        second["steps"][0]["error"] = {"message": (
            "request_id=req-QWER id=opaqueY aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee "
            "at 2027-11-09T07:23:45+01:00 C:\\runs\\different.txt count 199\ntrace two")}
        self.assertEqual(reporter.fingerprint(first, first["steps"][0]),
                         reporter.fingerprint(second, second["steps"][0]))
        second["steps"][0]["error"] = {"message": "permission denied"}
        self.assertNotEqual(reporter.fingerprint(first, first["steps"][0]),
                            reporter.fingerprint(second, second["steps"][0]))

    def test_fallback_normalizes_relative_paths_and_space_separated_request_ids(self):
        first = scenario()
        second = deepcopy(first)
        first["steps"][0]["error"] = "request id req-ABC failed in backend/app/old.py:43 at 03:12:34"
        second["steps"][0]["error"] = "request id req-XYZ failed in reports/new.csv:67 at 11:45:59"
        self.assertEqual(reporter.fingerprint(first, first["steps"][0]),
                         reporter.fingerprint(second, second["steps"][0]))

    def test_several_failures_create_one_collected_issue_and_a_later_run_edits_it(self):
        rows = [failing(f"Failure {name}") for name in "ABC"]
        self.file(report(*rows))
        issue, = self.client.issues
        self.assertEqual(issue["title"], "Nightly scenarios: failing scenarios")
        self.assertEqual(issue["labels"], ["scenario"])
        self.assertIn("<!-- scenario-fingerprint: collected -->", issue["body"].splitlines())
        for text in (RUN, "2026-10-30", "mode selfhost"):
            self.assertIn(text, issue["body"])
        self.assertEqual(len(self.listed(issue)), 3)
        # One fixed line tells how to reproduce any listed failure; it names no scenario.
        reproduce, = [line for line in issue["body"].splitlines() if "make test-scenarios-report" in line]
        self.assertIn('PYTEST_ARGS="-q -k <scenario name in lower case with underscores>"', reproduce)
        for row in rows:
            line, = [line for line in self.listed(issue) if f"`{token(row)}`" in line]
            for text in (row["scenario"], "Then the entries are visible", "builtins.AssertionError",
                         "first seen 2026-10-30"):
                self.assertIn(text, line)
            self.assertNotIn("message of", line)
        # A second run with another set of failures edits that issue and creates none.
        self.file(report(rows[1], failing("Failure D"), day="2026-10-31"), run_url(102))
        self.assertEqual(len(self.client.issues), 1)
        self.assertEqual(len(self.kinds("create")), 1)
        self.assertEqual(len(self.kinds("edit")), 1)
        issue = self.client.issues[0]
        self.assertEqual(issue["state"], "open")
        self.assertIn(run_url(102), issue["body"])
        self.assertNotIn(RUN, issue["body"])
        self.assertEqual(len(self.listed(issue)), 2)
        for gone in (rows[0], rows[2]):
            self.assertNotIn(token(gone), issue["body"])
        self.assertIn("Failure D", issue["body"])

    def test_a_failure_keeps_its_first_seen_date_while_it_fails_and_starts_again_after_it_left(self):
        a, b = failing("Failure A"), failing("Failure B")
        self.file(report(a, b))
        changed = failing("Failure B", message="request c78a: /tmp/new-444.json at 2027-01-01")
        self.file(report(changed, day="2026-11-02"), run_url(102))
        issue = self.client.issues[0]
        line, = self.listed(issue)
        self.assertIn(f"`{token(b)}`", line)
        self.assertIn("first seen 2026-10-30", line)
        self.file(report(a, changed, day="2026-11-05"), run_url(103))
        lines = {line.split("`")[1]: line for line in self.listed(self.client.issues[0])}
        self.assertIn("first seen 2026-11-05", lines[token(a)])
        self.assertIn("first seen 2026-10-30", lines[token(b)])
        self.assertEqual(len(self.client.issues), 1)

    def test_a_new_error_kind_is_another_failure_with_its_own_line(self):
        self.file(report(failing("Failure A")))
        self.file(report(failing("Failure A", kind="builtins.KeyError"), day="2026-11-02"), run_url(102))
        line, = self.listed(self.client.issues[0])
        self.assertIn("builtins.KeyError", line)
        self.assertIn("first seen 2026-11-02", line)
        self.assertEqual(len(self.client.comments[1]), 2)

    def test_failures_new_in_a_run_get_one_comment_with_their_full_error_text(self):
        rows = [failing(f"Failure {name}") for name in "ABC"]
        self.file(report(*rows))
        first, = self.client.comments[1]
        self.assertIn(RUN, first["body"])
        for name in "ABC":
            self.assertIn(f"message of Failure {name}", first["body"])
        self.assertEqual(first["body"].count("```text"), 3)
        self.file(report(rows[1], failing("Failure D")), run_url(102))
        second = self.client.comments[1][1]["body"]
        self.assertIn(run_url(102), second)
        self.assertIn("message of Failure D", second)
        self.assertNotIn("message of Failure B", second)
        self.file(report(rows[1], failing("Failure D")), run_url(103))
        self.assertEqual(len(self.client.comments[1]), 2)
        self.assertEqual(len(self.kinds("edit")), 2)

    def test_long_new_failures_share_the_error_text_limit_inside_one_comment(self):
        rows = [failing(f"Failure {name}", message="§" * 30_000) for name in "ABC"]
        self.file(report(*rows))
        comment, = self.client.comments[1]
        self.assertLessEqual(comment["body"].count("§"), reporter.ERROR_TEXT_LIMIT)
        self.assertGreater(comment["body"].count("§"), reporter.ERROR_TEXT_LIMIT - 1000)
        self.assertEqual(comment["body"].count("full text in the run artifact"), 3)
        self.assertLessEqual(len(comment["body"]), 65_536)

    def test_one_long_failure_keeps_head_and_tail_with_a_truncation_marker_inside_a_code_block(self):
        message = "A long response follows:\n```\n" + "entry=123 details " * 5000 + "\n```\nresponse tail"
        row = failing("Importing a statement " + "with a long description " * 20, message=message)
        self.file(report(row))
        issue, = self.client.issues
        comment, = self.client.comments[1]
        self.assertLessEqual(len(issue["title"]), 240)
        self.assertLessEqual(len(issue["body"]), 65_536)
        self.assertLessEqual(len(comment["body"]), 65_536)
        self.assertNotIn(message, comment["body"])
        self.assertIn(message[:9000], comment["body"])
        self.assertIn(message[-9000:], comment["body"])
        omitted = len(reporter.error_text(row["steps"][0]["error"])) - reporter.ERROR_TEXT_LIMIT
        self.assertIn(f"\n… [truncated {omitted} characters; full text in the run artifact]\n", comment["body"])
        self.assertIn("````text\nbuiltins.AssertionError:", comment["body"])

    def test_error_text_at_the_limit_is_kept_in_full_and_one_extra_character_is_truncated(self):
        self.assertEqual(reporter.code_block("x" * 20_000), "```text\n" + "x" * 20_000 + "\n```")
        self.assertIn("\n… [truncated 1 characters; full text in the run artifact]\n",
                      reporter.code_block("x" * 20_001))

    def test_many_long_failures_keep_body_and_comment_within_the_api_limits(self):
        rows = [failing(f"Failure {number} " + "with a long name " * 10, step="the long step " * 30,
                        kind="builtins." + "LongError" * 30, message="§" * 5000) for number in range(700)]
        self.file(report(*rows))
        issue, = self.client.issues
        comment, = self.client.comments[1]
        self.assertLessEqual(len(issue["body"]), 65_536)
        self.assertLessEqual(len(comment["body"]), 65_536)
        self.assertLessEqual(comment["body"].count("§"), reporter.ERROR_TEXT_LIMIT)
        # Lines that do not fit in full keep their token, modes and first-seen date, so none is left out here.
        self.assertEqual(len(self.listed(issue)), 700)
        self.assertNotIn("further failing scenarios not listed", issue["body"])
        self.assertIn("further new failures not shown", comment["body"])
        self.assertIn(RUN, issue["body"])
        self.assertIn("<!-- scenario-fingerprint: collected -->", issue["body"].splitlines())
        # Even the short lines have a limit: what exceeds it is counted in a closing line.
        self.client.issues.clear()
        rows = [failing(f"Failure {number}") for number in range(1500)]
        self.file(report(*rows))
        issue, = self.client.issues
        self.assertLessEqual(len(issue["body"]), 65_536)
        self.assertEqual(len(self.listed(issue)) + int(OMITTED.search(issue["body"])[1]), 1500)

    def test_lines_beyond_the_body_limit_stay_known_across_runs_and_modes(self):
        rows = [failing(f"Failure {number} " + "with a long name " * 10, step="the long step " * 30,
                        kind="builtins." + "LongError" * 30) for number in range(600)]
        shortened = re.compile(r"- `[0-9a-f]+` …; modes: [^;]+; first seen \d{4}-\d{2}-\d{2}; `[0-9a-f:]+`")

        def check(issue, modes):
            """Every line is known with the modes of the tokens in `modes` (token -> modes) and its first-seen date."""
            lines = {line.split("`")[1]: line for line in self.listed(issue)}
            self.assertLessEqual(len(issue["body"]), 65_536)
            self.assertEqual(set(lines), {token(row) for row in rows})
            self.assertEqual(len(self.client.comments[1]), 1)
            for row in rows:
                self.assertIn(f"modes: {modes[token(row)]}; first seen 2026-10-30", lines[token(row)])
            return len([line for line in lines.values() if shortened.fullmatch(line)])

        self.file(report(*rows))
        issue, = self.client.issues
        # Some lines are in full and some are shortened, and the issue says so.
        self.assertTrue(0 < check(issue, {token(row): "selfhost" for row in rows}) < 600)
        self.assertIn("lost its description", issue["body"])
        # The next run of the same mode neither forgets a shortened line nor reports it as new.
        self.file(report(*rows, day="2026-10-31"), run_url(102))
        check(issue, {token(row): "selfhost" for row in rows})
        # The other mode's leg keeps them too, and adds its own mode to each.
        self.file(report(*rows, mode="hosted", day="2026-11-01"), run_url(103))
        check(issue, {token(row): "hosted, selfhost" for row in rows})
        self.assertEqual(len(self.client.issues), 1)
        # A selfhost run that passed the first hundred and did not reach the rest drops its mode from the hundred
        # only, shortened or not.
        self.file(report(*[passed(row) for row in rows[:100]], *[skipped(row) for row in rows[100:]],
                         mode="selfhost", day="2026-11-02"), run_url(104))
        check(issue, {token(row): "hosted" if number < 100 else "hosted, selfhost" for number, row in enumerate(rows)})
        self.assertEqual(issue["state"], "open")
        # A hosted leg that passed everything drops its mode; the rest still lists selfhost.
        self.file(report(*[passed(row) for row in rows], mode="hosted", day="2026-11-03"), run_url(105))
        self.assertEqual(len(self.listed(issue)), 500)
        self.assertEqual(issue["state"], "open")

    def test_every_line_ends_with_the_identity_of_its_scenario_and_the_body_says_when_it_closes(self):
        a, b = failing("Failure A"), failing("Failure A", kind="builtins.KeyError")
        self.file(report(a, b, failing("Failure B")))
        issue, = self.client.issues
        identity = re.compile(r".*; `[0-9a-f]{4}:[0-9a-f]{8}`")
        lines = self.listed(issue)
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertRegex(line, identity)
        # The fingerprints of one scenario share its identity, another scenario has another one.
        identities = {line.split("`")[1]: line.rsplit("`", 2)[1] for line in lines}
        self.assertEqual(identities[token(a)], identities[token(b)])
        self.assertNotEqual(identities[token(a)], identities[token(failing("Failure B"))])
        self.assertIn("closes when no mode lists a failure any more", issue["body"])
        self.assertNotIn("when a run has no failures", issue["body"])

    def test_a_run_without_failures_closes_the_issue_and_the_next_failing_run_opens_a_new_one(self):
        self.file(report(failing("Failure A")))
        self.client.calls.clear()
        self.file(report(passing(), day="2026-10-31"), run_url(102))
        self.assertEqual(self.client.issues[0]["state"], "closed")
        self.assertEqual(len(self.client.issues), 1)
        closing = self.client.comments[1][-1]["body"]
        for text in (run_url(102), "2026-10-31", "selfhost"):
            self.assertIn(text, closing)
        self.assertEqual(self.kinds("edit"), [("edit", 1, {"state": "closed"})])
        # The closed issue is left alone; the next failing run opens a new one, with a new first-seen date.
        comments = len(self.client.comments[1])
        self.file(report(failing("Failure A"), day="2026-11-02"), run_url(103))
        self.assertEqual([issue["state"] for issue in self.client.issues], ["closed", "open"])
        self.assertEqual(len(self.client.comments[1]), comments)
        self.assertIn("first seen 2026-11-02", self.listed(self.client.issues[1])[0])
        # An issue that a person closed while the failure persists is not reopened either.
        self.client.issues[1]["state"] = "closed"
        self.file(report(failing("Failure A"), day="2026-11-03"), run_url(104))
        self.assertEqual([issue["state"] for issue in self.client.issues], ["closed", "closed", "open"])

    def test_a_run_without_failures_writes_nothing_when_no_collected_issue_is_open(self):
        self.file(report(passing()))
        self.assertEqual(self.client.calls, [("search", "collected")])
        self.file(report(failing("Failure A")))
        self.client.issues[0]["state"] = "closed"
        self.client.calls.clear()
        self.file(report(passing()), run_url(102))
        self.assertEqual(self.client.calls, [("search", "collected")])
        self.client.calls.clear()
        self.file(report())
        self.assertEqual(self.client.calls, [])

    def test_a_run_that_did_not_reach_the_scenarios_changes_no_line_and_the_next_one_is_no_new_failure(self):
        a, b = failing("Failure A"), failing("Failure B")
        self.file(report(a, b))
        # Night 2 was interrupted: one scenario passed, the others were collected and never reached.
        self.file(report(passed(scenario(scenario="Other")), skipped(a), skipped(b), day="2026-10-31"), run_url(102))
        issue, = self.client.issues
        self.assertEqual(issue["state"], "open")
        self.assertEqual(self.kinds("create"), self.kinds("create")[:1])
        self.assertEqual(len(self.listed(issue)), 2)
        for line in self.listed(issue):
            self.assertIn("modes: selfhost; first seen 2026-10-30", line)
        self.assertIn(run_url(102), issue["body"])
        self.assertEqual(len(self.client.comments[1]), 1)
        # The scenario that a stop cut off is still marked passed, with its steps not reached: no evidence.
        cut_off = {**skipped(a), "outcome": "passed"}
        self.file(report(passed(scenario(scenario="Other")), cut_off, skipped(b), day="2026-10-31"), run_url(102))
        self.assertEqual(issue["state"], "open")
        self.assertEqual(len(self.listed(issue)), 2)
        # A collection error skips everything in both modes; nothing leaves and nothing closes.
        for mode in ("selfhost", "hosted"):
            self.file(report(skipped(a), skipped(b), skipped(scenario(scenario="Other")), mode=mode,
                             day="2026-11-01"), run_url(103))
        self.assertEqual(issue["state"], "open")
        self.assertEqual(len(self.listed(issue)), 2)
        # Night 3 fails again: the same issue, the first-seen dates of night 1 and no comment about new failures.
        self.file(report(a, b, day="2026-11-02"), run_url(104))
        self.assertEqual(len(self.client.issues), 1)
        self.assertEqual(issue["state"], "open")
        self.assertEqual(len(self.client.comments[1]), 1)
        self.assertEqual(len(self.listed(issue)), 2)
        for line in self.listed(issue):
            self.assertIn("modes: selfhost; first seen 2026-10-30", line)

    def test_a_scenario_that_passed_leaves_all_its_lines_and_a_skipped_one_keeps_them(self):
        a, b = failing("Failure A"), failing("Failure B")
        self.file(report(a, b))
        self.file(report(passed(a), skipped(b), day="2026-10-31"), run_url(102))
        issue, = self.client.issues
        line, = self.listed(issue)
        self.assertIn(f"`{token(b)}`", line)
        self.assertIn("first seen 2026-10-30", line)
        self.assertEqual(issue["state"], "open")
        self.file(report(passed(b), day="2026-11-01"), run_url(103))
        self.assertEqual(issue["state"], "closed")
        self.assertEqual(len(self.client.issues), 1)

    def test_a_scenario_that_fails_differently_replaces_its_line_and_keeps_the_others(self):
        a, b = failing("Failure A"), failing("Failure B")
        a2 = failing("Failure A", kind="builtins.KeyError")
        self.file(report(a, b))
        # Another variant of the scenario was not reached: the old line may still belong to it.
        self.file(report(a2, skipped(a), skipped(b), day="2026-10-31"), run_url(102))
        lines = {line.split("`")[1]: line for line in self.listed(self.client.issues[0])}
        self.assertEqual(set(lines), {token(a), token(a2), token(b)})
        # Every variant ran: the failure of the old fingerprint is over, the new one starts today.
        self.file(report(a2, passed(b), day="2026-11-01"), run_url(103))
        lines = {line.split("`")[1]: line for line in self.listed(self.client.issues[0])}
        self.assertEqual(set(lines), {token(a2)})
        self.assertIn("first seen 2026-10-31", lines[token(a2)])
        self.assertIn("builtins.KeyError", lines[token(a2)])
        self.assertEqual(len(self.client.issues), 1)
        self.assertEqual(len(self.client.comments[1]), 2)

    def test_a_removed_scenario_leaves_on_a_run_that_ran_its_feature_without_skipping_a_row(self):
        a, c = failing("Failure A"), failing("Failure C", feature="Other feature")
        self.file(report(a, c))
        other, there = scenario(scenario="Still there"), scenario(scenario="There", feature="Other feature")
        listed = lambda: {line.split("`")[1] for line in self.listed(self.client.issues[0])}
        # An interrupted run: both features have a row that was not reached, and A or C may be one of them.
        self.file(report(passed(other), skipped(scenario(scenario="Not reached")), passed(there),
                         skipped(scenario(scenario="Not reached", feature="Other feature")), day="2026-10-31"), run_url(102))
        self.assertEqual(listed(), {token(a), token(c)})
        # Every row of A's feature ran and A is not in the report any more: it was removed or renamed. The other
        # feature still has a row that was not reached, so C stays.
        self.file(report(passed(other), passed(scenario(scenario="Another")), passed(there),
                         skipped(scenario(scenario="Not reached", feature="Other feature")), day="2026-11-01"), run_url(103))
        self.assertEqual(listed(), {token(c)})
        # A report in which nothing passed or failed shows nothing about what is absent.
        self.file(report(skipped(other), skipped(there), day="2026-11-02"), run_url(104))
        self.assertEqual(listed(), {token(c)})
        self.assertEqual(self.client.issues[0]["state"], "open")
        self.file(report(passed(other), passed(there), day="2026-11-03"), run_url(105))
        self.assertEqual(self.client.issues[0]["state"], "closed")

    def test_a_known_flaky_scenario_that_ran_leaves_the_list_and_a_skipped_one_does_not(self):
        a = failing("Failure A")
        self.file(report(a))
        flaky = {**a, "tags": ["known-flaky"]}
        self.file(report(skipped(flaky), passed(scenario(scenario="Other")), day="2026-10-31"), run_url(102))
        self.assertEqual(self.client.issues[0]["state"], "open")
        self.assertEqual(len(self.listed(self.client.issues[0])), 1)
        self.file(report(flaky, passed(scenario(scenario="Other")), day="2026-11-01"), run_url(103))
        self.assertEqual(self.client.issues[0]["state"], "closed")

    def test_a_mode_leaves_a_line_only_on_evidence_from_its_own_run(self):
        a, b = failing("Failure A"), failing("Failure B")
        self.file(report(a, b, mode="selfhost"))
        self.file(report(a, b, mode="hosted"), run_url(102))
        issue, = self.client.issues
        modes = lambda: {line.split("`")[1]: line.split("modes: ")[1].split(";")[0] for line in self.listed(issue)}
        self.assertEqual(modes(), {token(a): "hosted, selfhost", token(b): "hosted, selfhost"})
        # A hosted run that passed A and skipped B changes only A, and only the hosted mode of A.
        self.file(report(passed(a), skipped(b), mode="hosted", day="2026-10-31"), run_url(103))
        self.assertEqual(modes(), {token(a): "selfhost", token(b): "hosted, selfhost"})
        # A selfhost run that did not reach anything changes nothing.
        self.file(report(skipped(a), skipped(b), mode="selfhost", day="2026-10-31"), run_url(104))
        self.assertEqual(modes(), {token(a): "selfhost", token(b): "hosted, selfhost"})
        # The selfhost run that passes A and B leaves only the hosted mode of B, and the issue stays open.
        self.file(report(passed(a), passed(b), mode="selfhost", day="2026-11-01"), run_url(105))
        self.assertEqual(modes(), {token(b): "hosted"})
        self.assertEqual(issue["state"], "open")
        self.file(report(passed(b), mode="hosted", day="2026-11-02"), run_url(106))
        self.assertEqual(issue["state"], "closed")
        self.assertEqual(len(self.client.issues), 1)

    def test_each_mode_updates_only_its_own_failures_and_the_issue_closes_when_no_mode_fails(self):
        a = failing("Failure A")
        self.file(report(a, mode="selfhost"))
        self.file(report(passing(), mode="hosted"), run_url(102))
        issue, = self.client.issues
        self.assertEqual(issue["state"], "open")
        self.assertIn("modes: selfhost; first seen 2026-10-30", self.listed(issue)[0])
        self.file(report(a, mode="hosted"), run_url(103))
        self.assertIn("modes: hosted, selfhost; first seen 2026-10-30", self.listed(issue)[0])
        self.file(report(passing(), mode="selfhost"), run_url(104))
        self.assertEqual(issue["state"], "open")
        self.assertIn("modes: hosted; first seen 2026-10-30", self.listed(issue)[0])
        self.file(report(passing(), mode="hosted"), run_url(105))
        self.assertEqual(issue["state"], "closed")
        self.assertEqual(len(self.client.issues), 1)

    def test_variants_with_one_fingerprint_are_one_line_and_one_search(self):
        browser = failing("Failure A", tags=["browser"], message="message of Failure A in the browser")
        self.file(report(failing("Failure A"), browser, *[failing("Failure A") for _ in range(100)]))
        self.assertEqual(self.kinds("search"), [("search", "collected")])
        self.assertEqual(len(self.client.issues), 1)
        self.assertEqual(len(self.listed(self.client.issues[0])), 1)
        comment, = self.client.comments[1]
        self.assertIn("message of Failure A in the browser", comment["body"])
        self.assertEqual(comment["body"].count("### `"), 1)

    def test_fuzzy_results_and_other_issues_are_not_the_collected_issue(self):
        canary = reporter.fingerprint(scenario(feature="canary"), scenario()["steps"][0])[1]
        unrelated = [
            {"number": 1, "state": "open", "body": "scenario-fingerprint: collected"},
            {"number": 2, "state": "open", "body": f"Fingerprint: `x`\n<!-- scenario-fingerprint: {token(failing('Failure A'))} -->"},
            {"number": 3, "state": "open", "body": f"<!-- scenario-fingerprint: {canary} -->"},
        ]
        self.client.issues.extend(deepcopy(unrelated))
        self.file(report(failing("Failure A")))
        self.assertEqual(len(self.client.issues), 4)
        self.assertEqual(self.client.issues[:3], unrelated)
        self.assertEqual(self.kinds("edit"), [])
        self.assertNotIn(1, self.client.comments)
        self.file(report(failing("Failure B")), run_url(102))
        self.assertEqual(len(self.client.issues), 4)
        self.assertEqual(self.client.issues[:3], unrelated)
        self.assertEqual(len(self.kinds("edit")), 1)

    def test_known_flaky_and_skipped_scenarios_are_not_listed(self):
        self.file(report(failing("Failure A", tags=["known-flaky"]), failing("Failure B", tags=["@known-flaky"]),
                         scenario(outcome="skipped")))
        self.assertEqual(self.client.calls, [("search", "collected")])
        self.file(report(failing("Failure C"), failing("Failure D", tags=["known-flaky"])), run_url(102))
        issue, = self.client.issues
        self.assertEqual(len(self.listed(issue)), 1)
        self.assertIn("Failure C", issue["body"])
        self.assertNotIn("Failure D", issue["body"] + self.client.comments[1][0]["body"])

    def test_setup_failure_without_failed_step_uses_scenario_error(self):
        row = scenario(steps=[], error={"type": "RuntimeError", "message": "fixture setup failed"})
        self.file(report(row))
        self.assertIn("setup/teardown", self.listed(self.client.issues[0])[0])
        self.assertIn("RuntimeError", self.listed(self.client.issues[0])[0])
        self.assertIn("fixture setup failed", self.client.comments[1][0]["body"])

    def test_dry_run_plans_create_update_and_close_without_any_writes(self):
        a, b = failing("Failure A"), failing("Failure B")
        plan, = self.file(report(a), dry_run=True)
        self.assertEqual(plan["action"], "create")
        self.assertEqual([call[0] for call in self.client.calls], ["search"])
        self.assertEqual(self.client.issues, [])
        self.file(report(a))
        before = deepcopy(self.client.issues)
        self.client.calls.clear()
        plan, = self.file(report(a, b), dry_run=True)
        self.assertEqual((plan["action"], plan["number"]), ("update", 1))
        self.assertIn("message of Failure B", plan["comment"])
        plan, = self.file(report(passing()), dry_run=True)
        self.assertEqual((plan["action"], plan["number"]), ("close", 1))
        self.assertEqual({call[0] for call in self.client.calls}, {"search"})
        self.assertEqual(self.client.issues, before)
        for action in ("create", "update", "close"):
            self.assertIn(f'"action": "{action}"', self.output.getvalue())

    def test_cli_reads_report_and_mode_override_and_dry_run_without_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenarios.json"
            path.write_text(json.dumps(report(scenario())))
            with patch.object(reporter, "GitHubClient", return_value=self.client) as client, contextlib.redirect_stdout(self.output):
                self.assertEqual(reporter.main(["--report", str(path), "--repo", "example/project",
                                                "--run-url", RUN, "--mode", "selfhost", "--dry-run"]), 0)
            client.assert_called_once_with("example/project")
        self.assertEqual(self.client.issues, [])
        self.assertIn("create", self.output.getvalue())

    def test_cli_applies_the_plan_and_reports_each_issue_it_touched(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenarios.json"
            args = ["--report", str(path), "--repo", "example/project", "--run-url", RUN]
            with patch.object(reporter, "GitHubClient", return_value=self.client), contextlib.redirect_stdout(self.output):
                for rows in ([failing("Failure A")], [failing("Failure B")], [passing()]):
                    path.write_text(json.dumps(report(*rows)))
                    self.assertEqual(reporter.main(args), 0)
        self.assertEqual(self.output.getvalue().splitlines(), [
            "Created scenario issue #1", "Updated scenario issue #1", "Closed scenario issue #1"])


class NightlyWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github/workflows/nightly-scenarios.yaml").read_text()
        cls.job = cls.workflow.split("\n  scenarios:\n", 1)[1]
        cls.steps = {block.split("\n", 1)[0]: block for block in cls.job.split("\n      - name: ")[1:]}

    def test_issue_writer_checkout_does_not_persist_credentials(self):
        self.assertIn("\n      issues: write\n", self.job)
        checkout = self.steps["Checkout repository"]
        self.assertIn("uses: actions/checkout@v6", checkout)
        self.assertIn("\n        with:\n          persist-credentials: false", checkout)

    def test_both_deployment_modes_run_under_the_one_mode_name(self):
        self.assertIn("\n        mode: [selfhost, hosted]\n", self.job)
        self.assertEqual(self.workflow.count("HV_DEPLOYMENT_MODE:"), 1)
        self.assertIn("\n      HV_DEPLOYMENT_MODE: ${{ matrix.mode }}\n", self.job)

    def test_installer_stack_is_started_collected_and_stopped_only_in_selfhost_mode(self):
        # The portable installer is selfhost-only (DEPLOY.md); a hosted leg must never reach it.
        for name in ("Prepare disposable credentials", "Initialize and start self-host installation",
                     "Wait for application readiness"):
            self.assertTrue(self.steps[name].split("\n        run:", 1)[0].endswith("if: ${{ matrix.mode == 'selfhost' }}"), name)
        for name in ("Stop self-host installation", "Collect bounded scenario logs"):
            self.assertTrue(self.steps[name].split("\n        run:", 1)[0].endswith("if: ${{ always() && matrix.mode == 'selfhost' }}"), name)
        selfhost_run = self.steps["Run all API and browser features against the installation"]
        self.assertIn("matrix.mode == 'selfhost'", selfhost_run.split("\n        run:", 1)[0])
        self.assertIn("pytest tests/bdd --run-browser", selfhost_run)

    def test_hosted_leg_runs_the_local_stack_with_browser_features_through_the_report_target(self):
        database = self.steps["Start test database"]
        self.assertIn("matrix.mode == 'hosted'", database.split("\n        run:", 1)[0])
        self.assertIn("docker compose -f infra/docker-compose.declaration-test.yml up -d --wait postgres", database)
        node = self.steps["Set up Node.js"]
        self.assertIn("matrix.mode == 'hosted'", node.split("\n        with:", 1)[0])
        run = self.steps["Run all API and browser features in hosted mode on the local stack"]
        self.assertIn("matrix.mode == 'hosted'", run.split("\n        run:", 1)[0])
        # The target adds --run-browser and --scenario-report ../report and the job's mode selects hosted policy.
        self.assertIn('make test-scenarios-report PYTEST_ARGS="-q"', run)
        self.assertNotIn("self-host.sh", run)
        self.assertIn("      mailpit:\n        image: axllent/mailpit:", self.job)

    def test_report_artifact_and_collected_issue_update_name_the_matrix_mode(self):
        self.assertIn("name: scenarios-${{ matrix.mode }}-${{ env.SCENARIO_DATE }}", self.steps["Retain scenario history"])
        self.assertIn('--mode "${{ matrix.mode }}"', self.steps["Update the collected scenario issue"])

    def test_the_legs_update_the_one_collected_issue_one_after_the_other(self):
        # Both legs read and rewrite the same issue body, so they must never run at once.
        self.assertIn("\n      group: scenario-issues-${{ github.repository }}\n      cancel-in-progress: false\n", self.job)
        self.assertNotIn("File scenario failure issues", self.workflow)
        self.assertIn("description: Update the collected scenario issue", self.workflow)


class GitHubTransportTests(unittest.TestCase):
    def test_search_requests_respect_the_thirty_per_minute_limit(self):
        clock = [0.0]
        requests = []

        def sleep(seconds):
            clock[0] += seconds

        def respond(*args, **kwargs):
            requests.append(clock[0])
            return subprocess.CompletedProcess([], 0, stdout='[{"items": []}]', stderr="")

        with patch.object(reporter.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(reporter.time, "sleep", side_effect=sleep), \
                patch.object(reporter.subprocess, "run", side_effect=respond):
            client = reporter.GitHubClient("example/project")
            for number in range(31):
                client.search(str(number))
        self.assertGreaterEqual(requests[30] - requests[0], 60)
        self.assertTrue(all(right - left >= 2 for left, right in zip(requests, requests[1:])))

    def test_searches_and_writes_share_request_spacing(self):
        clock = [0.0]
        requests = []

        def sleep(seconds):
            clock[0] += seconds

        def respond(*args, **kwargs):
            requests.append(clock[0])
            return subprocess.CompletedProcess([], 0, stdout='[{"items": []}]', stderr="")

        with patch.object(reporter.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(reporter.time, "sleep", side_effect=sleep), \
                patch.object(reporter.subprocess, "run", side_effect=respond):
            client = reporter.GitHubClient("example/project")
            client.search("first")
            client.comment(1, "again")
            client.search("second")
            client.edit(1, state="closed")
            client.search("third")
        self.assertTrue(all(right - left >= 1 for left, right in zip(requests, requests[1:])))
        self.assertGreaterEqual(requests[2] - requests[0], 2)
        self.assertGreaterEqual(requests[4] - requests[2], 2)

    def test_required_missing_labels_are_created_once_before_attachment(self):
        replies = ['[[{"name":"canary"}]]', '{"name":"scenario"}', '{"number": 3}', '{"number": 4}']
        with patch.object(reporter.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, stdout=value, stderr="") for value in replies
        ]) as run, patch.object(reporter.time, "sleep"):
            client = reporter.GitHubClient("example/project")
            client.create("first", "body", ["scenario"])
            client.create("second", "body", ["scenario", "canary"])
        calls = run.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertIn("repos/example/project/labels", calls[0].args[0])
        self.assertIn("repos/example/project/labels", calls[1].args[0])
        self.assertEqual(json.loads(calls[1].kwargs["input"])["name"], "scenario")
        self.assertIn("repos/example/project/issues", calls[2].args[0])
        self.assertIn("repos/example/project/issues", calls[3].args[0])

    def test_transport_searches_all_states_and_paginates_then_writes_json_without_milestone(self):
        replies = [json.dumps([{"items": [{"number": 1}]}, {"items": [{"number": 2}]}]),
                   '[[{"name":"scenario"}, {"name":"canary"}]]', '{"number": 3}', '{}', '{}', '{}']
        with patch.object(reporter.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, stdout=value, stderr="") for value in replies
        ]) as run, patch.object(reporter.time, "sleep"):
            client = reporter.GitHubClient("example/project")
            self.assertEqual(client.search("abcd"), [{"number": 1}, {"number": 2}])
            self.assertEqual(client.create("title", "body", ["scenario"]), {"number": 3})
            client.edit(3, body="rewritten")
            client.edit(3, state="closed")
            client.comment(3, "again")
        calls = run.call_args_list
        search = calls[0].args[0]
        self.assertIn("--paginate", search)
        self.assertIn("--slurp", search)
        self.assertIn("in:body", " ".join(search))
        self.assertIn("label:scenario", " ".join(search))
        self.assertNotIn("is:open", " ".join(search))
        self.assertEqual(json.loads(calls[2].kwargs["input"]), {"title": "title", "body": "body", "labels": ["scenario"]})
        self.assertIn("repos/example/project/issues/3/comments", calls[-1].args[0])
        self.assertEqual(json.loads(calls[-1].kwargs["input"]), {"body": "again"})
        for call, fields in ((calls[3], {"body": "rewritten"}), (calls[4], {"state": "closed"})):
            self.assertEqual(call.args[0][:5], ["gh", "api", "--method", "PATCH", "repos/example/project/issues/3"])
            self.assertEqual(json.loads(call.kwargs["input"]), fields)
        for call in calls:
            self.assertEqual(call.args[0][:2], ["gh", "api"])
            self.assertNotIn("USER", call.kwargs["env"])

    def test_transport_failures_are_not_misreported_as_empty_search_results(self):
        with patch.object(reporter.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["gh", "api"])):
            with self.assertRaises(subprocess.CalledProcessError):
                reporter.GitHubClient("example/project").search("abcd")


if __name__ == "__main__":
    unittest.main(verbosity=2)
