"""Decide whether a CI run executes everything or reuses a proven full run, and check the jobs against that (issue #1554).

plan     reads EVENT_NAME, REF, BASE_REF, HEAD_SHA, REPO and GH_TOKEN; writes `mode`, `proof` and `tree` to GITHUB_OUTPUT
         and the reason to GITHUB_STEP_SUMMARY.
verify   used by the result jobs: 0 only when the plan succeeded and the results are what its mode allows.

mode=full   every job runs. Every pull request, whatever it changes: no path is ever read here, because two path rules
            were refuted (PR #1551).
mode=reuse  only a push to main that merged a head whose exact tree passed a full run already: the heavy jobs are skipped.
proof=true  this run tests exactly the tree of the pull request's head, so its job `Full run` proves that tree.

Whatever cannot be read or proven is mode=full, proof=false.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

WORKFLOW = "tests-on-pr.yaml"
FULL_RUN = "Full run"
MAIN = "main"
MAIN_REF = f"refs/heads/{MAIN}"
# One git or gh call; the job that runs the plan has five minutes.
COMMAND_SECONDS = 30


def output_of(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=COMMAND_SECONDS).stdout.strip()


def parents_of_head():
    return output_of("git", "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]


def tree_of(commit):
    return output_of("git", "rev-parse", "--verify", f"{commit}^{{tree}}")


def gh(endpoint):
    return json.loads(output_of("gh", "api", endpoint))


def proving_run(repo, sha):
    """(run, reason): the newest pull request run of this commit when it proved the commit's tree, else None."""
    runs = gh(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={sha}&event=pull_request&per_page=100")["workflow_runs"]
    if not runs:
        return None, f"no pull request run of {sha}"
    run = max(runs, key=lambda row: row["run_number"])
    if (run["head_sha"], run["event"]) != (sha, "pull_request"):
        return None, f"the newest run is not a pull request run of {sha}"
    if (run["status"], run["conclusion"]) != ("completed", "success"):
        return None, f"the newest run of {sha} is {run['status']}, {run['conclusion']}: {run['html_url']}"
    jobs = gh(f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")["jobs"]
    if [job["conclusion"] for job in jobs if job["name"] == FULL_RUN] != ["success"]:
        return None, f"the newest run of {sha} has no successful job `{FULL_RUN}`: {run['html_url']}"
    return run, f"the tree of this merge passed a full run on {sha}"


def decide(env):
    """(mode, proof, reason, proving run or None)"""
    event, ref = env.get("EVENT_NAME", ""), env.get("REF", "")
    if event == "pull_request":
        if env.get("BASE_REF") != MAIN:
            return "full", False, f"pull request that is not based on {MAIN}", None
        parents = parents_of_head()
        if len(parents) != 2 or parents[1] != env.get("HEAD_SHA"):
            return "full", False, "the checkout is not the merge of this pull request's head", None
        if tree_of("HEAD") != tree_of(parents[1]):
            return "full", False, f"the head does not contain {MAIN}: this run tests another tree than the head's", None
        return "full", True, f"every pull request runs everything; the head contains {MAIN}, so this run proves its tree", None
    if (event, ref) != ("push", MAIN_REF):
        return "full", False, f"neither a pull request nor a push to {MAIN}", None
    parents = parents_of_head()
    if len(parents) != 2:
        return "full", False, "not a merge commit with two parents", None
    if tree_of("HEAD") != tree_of(parents[1]):
        return "full", False, "the merge has another tree than the merged head", None
    run, reason = proving_run(env["REPO"], parents[1])
    return ("reuse" if run else "full"), False, reason, run


def plan(env):
    tree = ""
    try:
        tree = tree_of("HEAD")
        mode, proof, reason, run = decide(env)
        proved_by = run["html_url"] if run else "none"
    except Exception as error:  # any doubt runs everything; the reason names it
        mode, proof, reason, proved_by = "full", False, f"no decision possible ({type(error).__name__}: {error})", "none"
    reason = " ".join(reason.split())
    summary = (f"### CI plan: `{mode}`\n\n- Reason: {reason}\n- Proves the tree of the head: {'yes' if proof else 'no'}\n"
               f"- Reused run: {proved_by}\n")
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        handle.write(f"mode={mode}\nproof={'true' if proof else 'false'}\ntree={tree}\n")
    with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
        handle.write(summary)
    print(summary)
    return 0


def verify(event, ref, mode, plan_result, results):
    expected = None
    if plan_result == "success" and mode == "full":
        expected = "success"
    elif plan_result == "success" and mode == "reuse" and (event, ref) == ("push", MAIN_REF):
        expected = "skipped"
    green = expected is not None and all(result == expected for result in results)
    print(f"{'green' if green else 'RED'}: event {event}, {ref}, mode {mode or 'none'}, plan {plan_result or 'none'}, "
          f"jobs {', '.join(result or 'none' for result in results)}; needed: every job {expected or '(no valid plan)'}")
    return 0 if green else 1


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan")
    check = commands.add_parser("verify")
    for name in ("--event", "--ref", "--mode", "--plan"):
        check.add_argument(name, required=True)
    check.add_argument("results", nargs="+")
    args = parser.parse_args(arguments)
    if args.command == "plan":
        return plan(os.environ)
    return verify(args.event, args.ref, args.mode, args.plan, args.results)


if __name__ == "__main__":
    sys.exit(main())
