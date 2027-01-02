"""Keep one collected issue for failing nightly scenarios and one for the canary, using only the report and gh."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
# Pace searches and writes together to respect GitHub's 30 searches/minute limit.
API_INTERVAL_SECONDS = 2
TOKEN_LENGTH = 16
# Retain this many original error characters, split between the head and tail.
ERROR_TEXT_LIMIT = 20_000
# One open issue collects every failing scenario; a marker line in its body identifies it.
COLLECTED_TITLE = "Nightly scenarios: failing scenarios"
COLLECTED_TOKEN = "collected"
# GitHub rejects issue bodies and comments over 65,536 characters; stay below with room for the header.
BODY_LIMIT = 60_000
# A listed failure: its fingerprint token, a description, the modes it fails in, its first-seen date and the
# identity `<feature>:<scenario>` of its scenario, which is what a run's evidence is matched against.
LISTED = re.compile(r"- `([0-9a-f]+)` (.+); modes: ([^;]+); first seen (\d{4}-\d{2}-\d{2}); `([0-9a-f]{4}:[0-9a-f]{8})`")
# The description of a line that lost it to fit the body; the line still carries token, modes and date.
SHORTENED = "…"
# The one fixed hint for reproducing any listed failure.
REPRODUCE = ('To reproduce a failure locally: '
             '`make test-scenarios-report PYTEST_ARGS="-q -k <scenario name in lower case with underscores>"`.')


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:TOKEN_LENGTH]


def error_text(error):
    if isinstance(error, dict):
        return ": ".join(str(error[key]) for key in ("type", "message") if error.get(key))
    return str(error or "Unknown error")


def error_kind(error):
    if isinstance(error, dict) and error.get("type"):
        return error["type"]
    text = error_text(error).splitlines()[0]
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?", "<timestamp>", text)
    text = re.sub(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<id>", text)
    text = re.sub(r"(?i)\b(request[-_ ]?id|[\w-]*id)\s*(?:[:=]\s*|\s+)[\w.-]+", r"\1=<id>", text)
    text = re.sub(r"(?<![\w<])(?:[A-Za-z]:[\\/]|\.{1,2}/|/|[\w.-]+/)[^\s\"'<>),]+", "<path>", text)
    text = re.sub(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{16,})\b", "<id>", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\b", "<number>", text)
    return " ".join(text.split())


def step_text(step):
    return " ".join(str(step.get(key, "")) for key in ("keyword", "name")).strip()


def fingerprint(row, step):
    parts = (row["feature"], row["scenario"], step_text(step), error_kind(step.get("error") or row.get("error")))
    if row["feature"] == "canary":
        parts = ("canary",)
    readable = "::".join(parts)
    return readable, digest(readable)


def marker(token):
    return f"<!-- scenario-fingerprint: {token} -->"


def short(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def code_block(text, limit=ERROR_TEXT_LIMIT):
    if len(text) > limit:
        omitted = len(text) - limit
        head = limit // 2
        text = (f"{text[:head]}\n… [truncated {omitted} characters; full text in the run artifact]\n"
                f"{text[-(limit - head):]}")
    # Errors may themselves contain Markdown fences.
    fence = "`" * max(3, max((len(match[0]) + 1 for match in re.finditer(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def fit(parts, limit, omitted, sep="\n"):
    """Join the parts that fit into `limit` characters and say how many were left out."""
    kept, used = [], 0
    for part in parts:
        used += len(part) + len(sep)
        if used > limit:
            break
        kept.append(part)
    if len(kept) < len(parts):
        kept.append(omitted.format(len(parts) - len(kept)))
    return sep.join(kept)


def canary_body(template, failure, run, run_url, date):
    row = failure["row"]
    body = template.split("---", 2)[2].strip()
    replacements = {
        "Fingerprint: `<feature>::<scenario>::<step>::<error kind>`": (
            f"Fingerprint: `{failure['fingerprint']}`\n{marker(failure['token'])}"
        ),
        '- Scenario: `features/<file>.feature` — "<scenario name>"': (
            f"- Feature: {row['feature']}\n- Scenario: `{row['feature']}` — \"{row['scenario']}\""
        ),
        '<step text>': failure["step"],
        '- Expected: …': "- Expected: the scenario step passes.",
        '- Actual: …': f"- Actual:\n\n{code_block(failure['error'])}",
        '- Run: <CI job / nightly / install matrix target / hosted canary> — <link>': f"- First seen run: {run_url} ({date})",
        '<git sha / image digest>': run.get("git_sha") or "not recorded",
        '<hosted|selfhost>': run["mode"],
        '<logs, screenshot, Playwright trace>': "`canary-report`, `canary.json`",
        'source scripts/test-env.sh && cd backend && uv run pytest tests/bdd -k "<scenario name>"':
            "python3 scripts/canary.py  # CANARY_EMAIL and CANARY_PASSWORD from the operator's secret store",
    }
    for placeholder, value in replacements.items():
        body = body.replace(placeholder, value)
    return body + "\n"


class GitHubClient:
    """Thin transport. Reads may paginate; searches and writes are paced and serial."""

    def __init__(self, repo):
        self.repo = repo
        self.last_request = None
        self.known_labels = None

    def _api(self, method, endpoint, payload=None, *, query=None, paginate=False):
        args = ["gh", "api", "--method", method, endpoint]
        if paginate:
            args += ["--paginate", "--slurp"]
        if query:
            for key, value in query.items():
                args += ["-f", f"{key}={value}"]
        if payload is not None:
            args += ["--input", "-"]
        paced = payload is not None or endpoint == "search/issues"
        if paced and self.last_request is not None:
            time.sleep(max(0, API_INTERVAL_SECONDS - (time.monotonic() - self.last_request)))
        result = subprocess.run(
            args, input=json.dumps(payload) if payload is not None else None,
            text=True, capture_output=True, check=True, timeout=60,
            env={key: value for key, value in os.environ.items() if key != "USER"},
        )
        if paced:
            self.last_request = time.monotonic()
        return json.loads(result.stdout)

    def search(self, token):
        pages = self._api("GET", "search/issues", query={
            "q": f'repo:{self.repo} is:issue label:scenario "scenario-fingerprint: {token}" in:body',
            "per_page": "100",
        }, paginate=True)
        if any(page.get("incomplete_results") for page in pages):
            raise ValueError("GitHub returned incomplete search results; refusing to create duplicates")
        return [issue for page in pages for issue in page["items"]]

    def _ensure_labels(self, labels):
        if self.known_labels is None:
            pages = self._api("GET", f"repos/{self.repo}/labels", query={"per_page": "100"}, paginate=True)
            self.known_labels = {label["name"].casefold() for page in pages for label in page}
        for name in labels:
            if name.casefold() not in self.known_labels:
                self._api("POST", f"repos/{self.repo}/labels", {"name": name, "color": "d73a4a"})
                self.known_labels.add(name.casefold())

    def create(self, title, body, labels):
        self._ensure_labels(labels)
        return self._api("POST", f"repos/{self.repo}/issues", {"title": title, "body": body, "labels": labels})

    def comment(self, number, body):
        self._api("POST", f"repos/{self.repo}/issues/{number}/comments", {"body": body})

    def edit(self, number, **fields):
        self._api("PATCH", f"repos/{self.repo}/issues/{number}", fields)


def failed_steps(rows):
    """Group the failed steps of the report by fingerprint; `@known-flaky` scenarios are excluded."""
    failures = {}
    for row in rows:
        if row["outcome"] != "failed" or "known-flaky" in {tag.lstrip("@") for tag in row.get("tags", [])}:
            continue
        steps = [step for step in row.get("steps", []) if step["outcome"] == "failed"]
        if not steps:
            steps = [{"name": "setup/teardown", "error": row.get("error")}]
        for step in steps:
            readable, token = fingerprint(row, step)
            failure = failures.setdefault(token, {
                "row": row, "fingerprint": readable, "token": token, "step": step_text(step), "errors": set(),
                "kind": error_kind(step.get("error") or row.get("error")),
            })
            detail = error_text(step.get("error") or row.get("error"))
            if row["feature"] == "canary":
                detail = f"{step_text(step)}: {detail}"
            failure["errors"].add(detail)
    for failure in failures.values():
        failure["error"] = "\n\n".join(sorted(failure["errors"]))
    return failures


def open_issue(client, token):
    """The open issue whose body carries the complete marker line; the search itself is fuzzy."""
    matches = [issue for issue in client.search(token)
               if marker(token) in issue["body"].splitlines() and issue["state"].lower() == "open"]
    return min(matches, key=lambda issue: issue["number"], default=None)


def describe(failure):
    return f"{short(failure['row']['scenario'], 150)} — {short(failure['step'], 100)} ({short(failure['kind'], 100)})"


def scenario_identity(row):
    """`<feature>:<scenario>`: short hashes, so that a line stays parseable and short when it loses its description."""
    return f"{digest(row['feature'])[:4]}:{digest(row['feature'] + '::' + row['scenario'])[:8]}"


def listed_failures(body):
    """The failures a collected body lists: token -> (description, modes, first-seen date, scenario identity)."""
    listed = {}
    for line in body.splitlines():
        if match := LISTED.fullmatch(line):
            token, text, modes, first_seen, identity = match.groups()
            listed[token] = (text, set(modes.split(", ")), first_seen, identity)
    return listed


def ran(row):
    """Whether the row is evidence: it failed, or it passed with every step run.

    A row that neither passed nor failed was collected and not run: a mode or target skip, or a run that stopped
    early. The report cannot tell these apart, so a skipped row is never evidence. A scenario that a stop cut off
    is still marked passed, but its steps that were not reached are skipped.
    """
    return row["outcome"] == "failed" or (
        row["outcome"] == "passed" and all(step["outcome"] != "skipped" for step in row.get("steps", [])))


def evidence(rows):
    """What a run shows: which scenarios ran whole, which features have a row it did not run, whether any row ran."""
    whole, skipped_features = {}, set()
    for row in rows:
        identity = scenario_identity(row)
        whole[identity] = whole.get(identity, True) and ran(row)
        if not ran(row):
            skipped_features.add(identity.split(":")[0])
    return whole, skipped_features, any(ran(row) for row in rows)


def update_listed(previous, failures, rows, mode, date):
    """Failures of other modes stay. This mode leaves a line only on evidence of this run; a failure keeps its date.

    - The scenario of the line ran whole (no row skipped) and the line's fingerprint is not among its failures now:
      it passed or failed differently, so the mode leaves the line.
    - The scenario has a skipped row: the line stays; the skipped row may be the one that failed.
    - The scenario is not in the report: it was removed or renamed only if some row ran and no row of its feature
      was skipped; otherwise the line stays. A line that stays too long is harmless, one that leaves wrongly is not.
    """
    whole, skipped_features, any_ran = evidence(rows)
    listed = {}
    for token, (text, modes, first_seen, identity) in previous.items():
        if identity in whole:
            over = whole[identity]
        else:
            over = any_ran and identity.split(":")[0] not in skipped_features
        listed[token] = (text, modes - {mode} if over and token not in failures else modes, first_seen, identity)
    for token, failure in failures.items():
        _, modes, first_seen, _ = listed.get(token, ("", set(), date, ""))
        listed[token] = (describe(failure), modes | {mode}, first_seen, scenario_identity(failure["row"]))
    return {token: entry for token, entry in listed.items() if entry[1]}


def listed_line(token, text, modes, first_seen, identity):
    return f"- `{token}` {text}; modes: {', '.join(sorted(modes))}; first seen {first_seen}; `{identity}`"


def listed_lines(listed):
    """One line per failure, by description. When they do not all fit, the last lines lose their description.

    A line that is left out would be unknown to the next run: its first-seen date would restart, it would count as
    new again and the other mode's leg would drop it. So a line is shortened first, and left out only when even the
    short lines do not fit. Returns the lines and whether any is shortened.
    """
    entries = sorted(listed.items(), key=lambda item: item[1][0])
    budget = BODY_LIMIT - sum(len(listed_line(token, SHORTENED, modes, first_seen, identity)) + 1
                              for token, (_, modes, first_seen, identity) in entries)
    lines, full, shortened = [], True, False
    for token, (text, modes, first_seen, identity) in entries:
        extra = len(text) - len(SHORTENED)
        full = full and extra <= budget
        if full:
            budget -= extra
        shortened = shortened or not full or text == SHORTENED
        lines.append(listed_line(token, text if full else SHORTENED, modes, first_seen, identity))
    return lines, shortened


def collected_body(listed, run_url, date, mode):
    lines, shortened = listed_lines(listed)
    note = (f" A failure whose description shows only {SHORTENED} lost its description to fit GitHub's size limit."
            if shortened else "")
    return (f"{marker(COLLECTED_TOKEN)}\n"
            f"Failing nightly scenarios, rewritten by every run. Last run: {run_url} ({date}, mode {mode}).\n"
            "The issue closes when no mode lists a failure any more; a later failure opens a new one. "
            f"A failure that is new in a run has its full error text in that run's comment.{note}\n"
            f"{REPRODUCE}\n\n"
            + fit(lines, BODY_LIMIT, "… {} further failing scenarios not listed; see the run artifact") + "\n")


def new_failures_comment(new, run_url, date, mode):
    # The error text of all new failures together stays within ERROR_TEXT_LIMIT.
    share = max(ERROR_TEXT_LIMIT // len(new), 1)
    sections = [f"### `{token}` {describe(failure)}\n\n{code_block(failure['error'], share)}\n"
                for token, failure in new.items()]
    return (f"New failures in run {run_url} ({date}, mode {mode}):\n\n"
            + fit(sections, BODY_LIMIT, "… {} further new failures not shown; see the run artifact"))


def plan_collected(failures, rows, client, *, run, run_url, date):
    issue = open_issue(client, COLLECTED_TOKEN)
    if issue is None and not failures:
        return []
    previous = listed_failures(issue["body"]) if issue else {}
    listed = update_listed(previous, failures, rows, run["mode"], date)
    if not listed:
        return [{"action": "close", "number": issue["number"],
                 "comment": f"No mode lists a failure any more after run {run_url} ({date}, mode {run['mode']})."}]
    new = {token: failure for token, failure in failures.items() if token not in previous}
    action = {"body": collected_body(listed, run_url, date, run["mode"]),
              "comment": new_failures_comment(new, run_url, date, run["mode"]) if new else None}
    if issue is None:
        return [{"action": "create", "title": COLLECTED_TITLE, "labels": ["scenario"], **action}]
    return [{"action": "update", "number": issue["number"], **action}]


def plan_canary(failure, client, template, *, run, run_url, date):
    issue = open_issue(client, failure["token"])
    if issue is None:
        return [{
            "action": "create", "title": f"Canary failure: {failure['step']} ({failure['kind']})"[:240],
            "body": canary_body(template, failure, run, run_url, date), "labels": ["scenario", "canary"],
        }]
    # Closing the incident permits a fresh issue and first-failure email; until then, one comment per run.
    return [{"action": "comment", "number": issue["number"],
             "comment": f"Failed again in run {run_url} ({date}, mode {run['mode']})\n\n"
                        f"Failing canary steps:\n\n{code_block(failure['error'])}\n"}]


def file_failures(report, client, *, run_url, root=ROOT, dry_run=False, output=None):
    output = output or sys.stdout
    run = report["run"]
    date = (run.get("finished") or run.get("started") or datetime.now(timezone.utc).isoformat())[:10]
    failures = failed_steps(report["scenarios"])
    canary = [failure for failure in failures.values() if failure["row"]["feature"] == "canary"]
    plan = []
    # A canary report has no scenario rows and must not count as a run without failures.
    rows = [row for row in report["scenarios"] if row["feature"] != "canary"]
    if rows:
        scenarios = {token: failure for token, failure in failures.items() if failure["row"]["feature"] != "canary"}
        plan += plan_collected(scenarios, rows, client, run=run, run_url=run_url, date=date)
    if canary:
        template = (root / ".github/ISSUE_TEMPLATE/scenario-failure.md").read_text()
        for failure in canary:
            plan += plan_canary(failure, client, template, run=run, run_url=run_url, date=date)

    if dry_run:
        print(json.dumps(plan, indent=2, ensure_ascii=False), file=output)
        return plan

    # Finish every lookup before applying the batch. The transport paces requests.
    done = {"create": "Created", "update": "Updated", "close": "Closed", "comment": "Commented on"}
    for action in plan:
        kind = action["action"]
        number = (client.create(action["title"], action["body"], action["labels"])["number"]
                  if kind == "create" else action["number"])
        if kind == "update":
            client.edit(number, body=action["body"])
        if action.get("comment"):
            client.comment(number, action["comment"])
        if kind == "close":
            client.edit(number, state="closed")
        print(f"{done[kind]} scenario issue #{number}", file=output)
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--mode", help="Override the report's run mode")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan; GitHub reads only")
    args = parser.parse_args(argv)
    try:
        report = json.loads(args.report.read_text())
        if args.mode:
            report["run"]["mode"] = args.mode
        plan = file_failures(report, GitHubClient(args.repo), run_url=args.run_url, dry_run=args.dry_run)
        if not args.dry_run and any(row["feature"] == "canary" for row in report["scenarios"]):
            created = any(action["action"] == "create" and "canary" in action["labels"] for action in plan)
            result = f"canary_issue_created={str(created).lower()}\n"
            print(result, end="")
            if output_path := os.environ.get("GITHUB_OUTPUT"):
                with open(output_path, "a") as output:
                    output.write(result)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Scenario filing failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
