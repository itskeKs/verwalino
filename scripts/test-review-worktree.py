"""Review-worktree contracts: stdlib only, fake gh/uv/lsof on PATH, git on local repositories, no network.

Every run happens in a sandbox: a bare "origin", a clone standing in for the main checkout and, beside that
clone, the review worktrees. The real checkout, its siblings and the real gh are never reached.

Run from the repository root: python3 -B scripts/test-review-worktree.py
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/review-worktree.sh"
BASH = shutil.which("bash")
REPO = "itskeKs/verwalino"
OWNER = REPO.split("/")[0]
BRANCH = "feat/thing"
UV_ARGS = ["sync", "--locked", "--extra", "dev", "--extra", "ops"]
NOTHING = "0" * 40  # GitHub's commit before a branch exists and after it is gone
UNLISTED = "1" * 40  # a commit that only a push moved the branch to which GitHub does not list

# One source for every fake binary; the file name selects the tool. Each call is logged with its arguments and
# working directory, so the tests can say exactly what the script asked for.
FAKE_TOOL = r'''#!/usr/bin/env python3
import json, os, pathlib, re, subprocess, sys
STATE = pathlib.Path("@STATE@")
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]

with open(STATE / "calls.jsonl", "a") as handle:
    handle.write(json.dumps({"tool": name, "args": args, "cwd": os.getcwd()}) + "\n")

def read(file, default=""):
    path = STATE / file
    return path.read_text() if path.exists() else default

if name == "gh":
    # The part of Go templates the script uses: {{.a.b}}, {{"\n"}} and nested {{range .a}} or {{with .a}}...{{end}}.
    def parse(tokens):
        nodes = []
        for token in tokens:  # one iterator, shared with the nested calls
            if token == "{{end}}":
                break
            block = re.fullmatch(r"\{\{(range|with) \.(\w*)\}\}", token)
            nodes.append((block[1], block[2], parse(tokens)) if block else token)
        return nodes
    def render(nodes, value):
        text = ""
        for node in nodes:
            if isinstance(node, tuple):
                kind, key, children = node
                inner = value[key] if key else value
                items = inner if kind == "range" else [inner] if inner else []
                text += "".join(render(children, item) for item in items)
            elif node == '{{"\\n"}}':
                text += "\n"
            elif node.startswith("{{."):
                found = value
                for key in node[3:-2].split("."):
                    found = found[key]
                text += ("true" if found else "false") if isinstance(found, bool) else found
            else:
                text += node
        return text
    def emit(template, value):
        sys.stdout.write(render(parse(iter(re.split(r"(\{\{.*?\}\})", template))), value))
    if args[:2] == ["pr", "view"]:
        # pr view <n> -R <repo> --json <fields> --template <template>
        if args[3:4] != ["-R"] or "--json" not in args or "--template" not in args:
            sys.exit(97)
        pull_request = json.loads(read("pull-requests.json", "{}")).get(args[2])
        if pull_request is None or (STATE / "gh_fail").exists():
            print("fake gh: no pull request found", file=sys.stderr)
            sys.exit(1)
        emit(args[args.index("--template") + 1], pull_request)
    elif args[:1] == ["api"]:
        # api -X GET repos/<repo>/activity [--paginate] -f <key>=<value>... --template <template>
        options, fields, paginate, paths = {}, {}, False, []
        words = iter(args[1:])
        for word in words:
            if word in ("-X", "--template"):
                options[word] = next(words)
            elif word == "-f":
                key, _, value = next(words).partition("=")
                fields[key] = value
            elif word == "--paginate":
                paginate = True
            else:
                paths.append(word)
        # Without -X GET, gh would send the fields as the body of a POST.
        if options.get("-X") != "GET" or paths != ["repos/@REPO@/activity"] or "--template" not in options:
            sys.exit(97)
        # As GitHub: the entries of exactly that ref, newest first unless asked otherwise, 30 a page and at most 100.
        entries = [item for item in json.loads(read("activity.json", "[]")) if item["ref"] == fields.get("ref")]
        if fields.get("direction") == "asc":
            entries.reverse()
        size = min(int(fields.get("per_page", "30")), 100)
        pages = [entries[start:start + size] for start in range(0, len(entries), size)] or [[]]
        for number, page in enumerate(pages if paginate else pages[:1], 1):
            if (STATE / "activity_fail").exists() and number >= int(read("activity_fail")):
                print("fake gh: HTTP 502", file=sys.stderr)
                sys.exit(1)
            emit(options["--template"], page)
        sys.stdout.flush()
        # What happens on origin after this reply and before the script's next step.
        if (STATE / "after_activity").exists():
            subprocess.run(["sh", str(STATE / "after_activity")], check=True, stdout=subprocess.DEVNULL)
    else:
        sys.exit(97)
elif name == "uv":
    if (STATE / "uv_fail").exists():
        print("fake uv: resolution failed", file=sys.stderr)
        sys.exit(1)
    environment = pathlib.Path(".venv/bin")
    environment.mkdir(parents=True)
    (environment / "python").write_text("")
elif name == "lsof":
    # Only the form the script is meant to use: -w -F pc +D <directory>
    if args[:3] != ["-w", "-F", "pc"] or args[3:4] != ["+D"] or len(args) != 5:
        sys.exit(97)
    if (STATE / "lsof_exit").exists():
        sys.exit(int(read("lsof_exit")))
    target = os.path.realpath(args[4])
    found = [
        process for process in json.loads(read("processes.json", "[]"))
        if (os.path.realpath(process["dir"]) + os.sep).startswith(target + os.sep)
    ]
    sys.stdout.write("".join("p%s\nc%s\nfcwd\n" % (process["pid"], process["command"]) for process in found))
    # macOS lsof exits 1 even when +D found something; Linux lsof exits 0 then. The script must not depend on it.
    sys.exit(int(read("lsof_found_exit", "1")) if found else 1)
else:
    sys.exit(96)
'''


class Sandbox(unittest.TestCase):
    """A bare origin, a main checkout cloned from it, fake tools, and a way to run the script."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="verwalino-review-worktree-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.state = self.base / "state"
        self.state.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for tool in ("gh", "uv", "lsof"):
            path = self.bin / tool
            path.write_text(FAKE_TOOL.replace("@STATE@", str(self.state)).replace("@REPO@", REPO))
            path.chmod(0o755)
        self.origin = self.base / "origin.git"
        self.checkout = self.base / "checkout"
        self.make_repositories()
        self.head = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()
        self.set_activity(self.entry(self.head, activity_type="branch_creation"))
        self.set_pull_requests({"42": self.pull_request()})

    # ---- fixtures ----------------------------------------------------------

    def env(self):
        return {
            **os.environ,
            # The fakes come first: the real gh, uv and lsof can never be reached.
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.base),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

    def git(self, repository, *args, check=True):
        return subprocess.run(
            ["git", "-C", str(repository), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            env=self.env(), text=True, capture_output=True, check=check, timeout=60,
        )

    def make_repositories(self):
        self.git(self.base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        seed = self.base / "seed"
        seed.mkdir()
        self.git(seed, "init", "-q", "-b", "main")
        self.git(seed, "remote", "add", "origin", str(self.origin))
        for name, text in (
            (".gitignore", ".venv/\n"),
            ("README.md", "readme\n"),
            ("backend/pyproject.toml", "[project]\nname = 'fixture'\n"),
            ("scripts/test-env.sh", "export VERWALINO_TEST_DB=1\n"),
        ):
            (seed / name).parent.mkdir(parents=True, exist_ok=True)
            (seed / name).write_text(text)
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-q", "-m", "main")
        self.git(seed, "push", "-q", "origin", "main")
        self.git(seed, "checkout", "-q", "-b", BRANCH)
        (seed / "feature.txt").write_text("first\n")
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-q", "-m", "feature")
        self.git(seed, "push", "-q", "origin", BRANCH)
        self.seed = seed
        self.git(self.base, "clone", "-q", str(self.origin), str(self.checkout))
        self.install_script(self.checkout)

    def install_script(self, checkout):
        target = checkout / "scripts/review-worktree.sh"
        target.parent.mkdir(parents=True, exist_ok=True)
        if SCRIPT.exists():
            shutil.copyfile(SCRIPT, target)
        self.script = target

    def push_new_commit(self):
        """The owner pushes to the PR branch: GitHub records it and moves the PR's head; the main checkout does
        not have the commit until it fetches."""
        (self.seed / "feature.txt").write_text("second\n")
        self.git(self.seed, "commit", "-q", "-am", "second")
        self.git(self.seed, "push", "-q", "origin", BRANCH)
        self.head = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()
        self.set_activity(self.entry(self.head), *self.activity())
        pull_requests = json.loads((self.state / "pull-requests.json").read_text())
        pull_requests["42"]["headRefOid"] = self.head
        (self.state / "pull-requests.json").write_text(json.dumps(pull_requests))
        return self.head

    def entry(self, after, login=OWNER, activity_type="push", before=None, when=None):
        """One entry of GitHub's activity list of the PR branch; no login means GitHub names no actor."""
        actor = None if login is None else {"login": login}
        return {"ref": f"refs/heads/{BRANCH}", "before": before, "after": after, "timestamp": when,
                "activity_type": activity_type, "actor": actor}

    def activity(self):
        return json.loads((self.state / "activity.json").read_text())

    def set_activity(self, *entries):
        """Newest first. An entry that names no `before` starts where the one below it ended, a creation at
        nothing; one that names no time gets a second of its own."""
        listed, ended = [], NOTHING
        for age, item in enumerate(reversed(entries)):
            item = dict(item)
            if item["before"] is None:
                item["before"] = NOTHING if item["activity_type"] == "branch_creation" else ended
            if item["timestamp"] is None:
                item["timestamp"] = f"2027-01-01T00:{age // 60:02d}:{age % 60:02d}Z"
            ended = item["after"]
            listed.insert(0, item)
        (self.state / "activity.json").write_text(json.dumps(listed))

    def pull_request(self, **fields):
        """A PR is open, the owner's, from this repository, and its head is the branch's, unless it says otherwise."""
        return {"state": "OPEN", "headRefName": BRANCH, "headRefOid": self.head, "isCrossRepository": False,
                "author": {"login": OWNER}, **fields}

    def set_pull_requests(self, pull_requests):
        (self.state / "pull-requests.json").write_text(json.dumps(pull_requests))

    def set_processes(self, processes):
        (self.state / "processes.json").write_text(json.dumps(processes))

    def flag(self, name, value=""):
        (self.state / name).write_text(value)

    # ---- running and observing ---------------------------------------------

    def run_script(self, *args, script=None, cwd=None):
        return subprocess.run(
            [BASH, str(script or self.script), *args],
            cwd=cwd or self.checkout, env=self.env(), text=True, capture_output=True, timeout=120,
        )

    def calls(self, tool=None):
        path = self.state / "calls.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        calls = [json.loads(line) for line in lines]
        return [call for call in calls if tool in (None, call["tool"])]

    def review_dir(self, pr=42):
        return self.base / f"verwalino-review-{pr}"

    def registered_worktrees(self):
        listing = self.git(self.checkout, "worktree", "list", "--porcelain").stdout.splitlines()
        return [line.split(" ", 1)[1] for line in listing if line.startswith("worktree ")]

    def create(self, pr="42", **kwargs):
        return self.run_script("create", pr, **kwargs)

    def remove(self, pr="42", **kwargs):
        return self.run_script("remove", pr, **kwargs)

    def create_ok(self, pr="42"):
        result = self.create(pr)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def assertNothingChanged(self, pr="42"):
        self.assertFalse(self.review_dir(pr).exists())
        self.assertEqual(self.registered_worktrees(), [str(self.checkout)])

    def has_commit(self, commit):
        return self.git(self.checkout, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode == 0

    def assertRefused(self, reason):
        """The whole message, ending in how to read the PR; no worktree and nothing installed."""
        result = self.create()

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(
            result.stderr.splitlines()[-1],
            f"review-worktree: {reason}; no review worktree was made. "
            f"To read its diff, of which nothing runs here: gh pr diff 42 -R {REPO}",
        )
        self.assertNothingChanged()
        self.assertEqual(self.calls("uv"), [])

    def assertRefusedBeforeAnyFetch(self, reason, commit):
        """`commit` is on origin only, so the checkout having it afterwards would mean a fetch ran."""
        self.assertFalse(self.has_commit(commit))
        self.assertRefused(reason)
        self.assertFalse(self.has_commit(commit), "no fetch ran")


class CreateTests(Sandbox):
    def test_create_makes_a_detached_worktree_on_the_checked_head_commit(self):
        tip = self.push_new_commit()
        self.assertFalse(self.has_commit(tip))
        self.create_ok()
        review = self.review_dir()
        self.assertEqual(self.git(review, "rev-parse", "HEAD").stdout.strip(), tip)
        self.assertNotEqual(self.git(review, "symbolic-ref", "-q", "HEAD", check=False).returncode, 0, "detached")
        self.assertIn(str(review), self.registered_worktrees())
        self.assertEqual(self.git(review, "status", "--porcelain").stdout, "", "clean, .venv is ignored")
        self.assertEqual((review / "feature.txt").read_text(), "second\n")

    def test_create_asks_github_for_the_pr_and_then_for_every_activity_of_its_head_branch(self):
        self.create_ok()
        view, activity = [call["args"] for call in self.calls("gh")]
        self.assertEqual(view, [
            "pr", "view", "42", "-R", REPO, "--json", "state,isCrossRepository,headRefName,headRefOid,author",
            "--template", "{{.state}}:{{.isCrossRepository}}:{{.headRefName}}:{{.headRefOid}}:{{.author.login}}",
        ])
        self.assertEqual(activity[:-1], [
            "api", "-X", "GET", f"repos/{REPO}/activity", "--paginate", "-f", f"ref=refs/heads/{BRANCH}",
            "-f", "direction=desc", "-f", "per_page=100", "--template",
        ])

    def test_create_accepts_a_pr_the_owner_opened_and_alone_pushed(self):
        first = self.head
        tip = self.push_new_commit()
        self.set_activity(*(self.entry(tip, activity_type=kind) for kind in ("pr_merge", "force_push", "push")),
                          self.entry(first, activity_type="branch_creation"))
        self.create_ok()
        self.assertEqual(self.git(self.review_dir(), "rev-parse", "HEAD").stdout.strip(), tip)

    def test_create_refuses_a_pr_of_another_author_before_any_fetch(self):
        tip = self.push_new_commit()
        for login, name in (("mallory", "mallory"), ("app/dependabot", "app/dependabot"),
                            ("", "an author without a GitHub login")):
            with self.subTest(author=login):
                self.set_pull_requests({"42": self.pull_request(author={"login": login})})
                self.assertRefusedBeforeAnyFetch(f"PR #42 was opened by {name}, not by {OWNER}", tip)

    def test_create_refuses_a_branch_that_another_login_ever_pushed(self):
        first = self.head
        tip = self.push_new_commit()
        created = self.entry(first, activity_type="branch_creation")
        cases = {
            "the last push": ([self.entry(tip, "mallory"), created], "mallory"),
            "a push the owner pushed on top of": ([self.entry(tip), self.entry(first, "mallory"), created], "mallory"),
            "the creation of the branch": (
                [self.entry(tip), self.entry(first, "mallory", "branch_creation")], "mallory"),
            "a deletion after the creation": (
                [self.entry(tip), self.entry(NOTHING, "mallory", "branch_deletion"), created], "mallory"),
            "the newest creation, after the owner deleted the branch": (
                [self.entry(tip), self.entry(first, "mallory", "branch_creation"),
                 self.entry(NOTHING, activity_type="branch_deletion"), created], "mallory"),
            "a bracket in the login": ([self.entry(tip, "bot[bot]"), created], "bot[bot]"),
            "no actor": ([self.entry(tip, None), created], "an account without a GitHub login"),
            "no actor further down": (
                [self.entry(tip), self.entry(first, None), created], "an account without a GitHub login"),
        }
        for case, (entries, name) in cases.items():
            with self.subTest(case=case):
                self.set_activity(*entries)
                self.assertRefusedBeforeAnyFetch(
                    f"branch {BRANCH} of PR #42 was pushed by {name}, not only by {OWNER}", tip)

    def test_create_refuses_when_github_lists_no_activity_of_the_branch(self):
        tip = self.push_new_commit()
        self.set_activity()
        self.assertRefusedBeforeAnyFetch(
            f"GitHub lists no push to branch {BRANCH} of PR #42, so who pushed it cannot be checked", tip)

    def test_create_refuses_when_the_newest_activity_does_not_end_at_the_head(self):
        first = self.head
        tip = self.push_new_commit()
        created = self.entry(first, activity_type="branch_creation")
        cases = {
            "a head that GitHub lists no push for": ([created], tip, first),
            "a push after the PR facts were read": ([self.entry(UNLISTED), self.entry(tip), created], tip, UNLISTED),
            "a deleted branch": ([self.entry(NOTHING, activity_type="branch_deletion"), created], tip, NOTHING),
        }
        for case, (entries, head, newest) in cases.items():
            with self.subTest(case=case):
                self.set_activity(*entries)
                self.set_pull_requests({"42": self.pull_request(headRefOid=head)})
                self.assertRefusedBeforeAnyFetch(
                    f"the newest push GitHub lists for branch {BRANCH} of PR #42 is {newest}, not its head {head}", tip)

    def test_create_refuses_a_list_that_skips_a_change_of_the_branch(self):
        first = self.head
        tip = self.push_new_commit()
        created = self.entry(first, activity_type="branch_creation")
        twice = self.entry(tip, before=first)
        cases = {
            "under the owner's last push": ([self.entry(tip, before=UNLISTED), created], first, UNLISTED),
            "further down": ([self.entry(tip), self.entry(first, before=UNLISTED), created], first, UNLISTED),
            "the same push listed again at another time": ([twice, twice, created], tip, first),
        }
        for case, (entries, left, reached) in cases.items():
            with self.subTest(case=case):
                self.set_activity(*entries)
                self.assertRefusedBeforeAnyFetch(
                    f"GitHub's list of pushes to branch {BRANCH} of PR #42 has a gap: "
                    f"no listed push moves it from {left} to {reached}", tip)

    def test_create_refuses_a_list_that_does_not_go_back_to_the_creation_of_the_branch(self):
        first = self.head
        tip = self.push_new_commit()
        self.set_activity(self.entry(tip), self.entry(first, before=UNLISTED))
        self.assertRefusedBeforeAnyFetch(
            f"GitHub's list of pushes to branch {BRANCH} of PR #42 does not go back to the creation of the branch", tip)

    def test_create_accepts_a_list_that_names_an_entry_twice(self):
        first = self.head
        tip = self.push_new_commit()
        pushed = self.entry(tip, before=first, when="2027-01-01T00:00:02Z")
        created = self.entry(first, activity_type="branch_creation", when="2027-01-01T00:00:01Z")
        merged = self.entry(tip, activity_type="pr_merge", before=tip, when="2027-01-01T00:00:03Z")
        for case, entries in (("a push", [pushed, pushed, created]), ("the head's entry", [merged, merged, pushed, created]),
                              ("the creation", [pushed, created, created])):
            with self.subTest(case=case):
                self.set_activity(*entries)
                self.create_ok()
                self.assertEqual(self.remove().returncode, 0)

    def test_create_refuses_another_login_in_the_second_listing_of_an_entry(self):
        first = self.head
        tip = self.push_new_commit()
        when = "2027-01-01T00:00:02Z"
        self.set_activity(self.entry(tip, before=first, when=when), self.entry(tip, "mallory", before=first, when=when),
                          self.entry(first, activity_type="branch_creation"))
        self.assertRefusedBeforeAnyFetch(
            f"branch {BRANCH} of PR #42 was pushed by mallory, not only by {OWNER}", tip)

    def test_create_accepts_a_branch_that_was_deleted_and_made_anew_by_the_owner(self):
        first = self.head
        tip = self.push_new_commit()
        self.set_activity(
            self.entry(tip),
            self.entry(first, activity_type="branch_creation"),
            self.entry(NOTHING, activity_type="branch_deletion"),
            # Before the deletion: none of it counts.
            self.entry(UNLISTED, "mallory"),
            self.entry(first, "mallory", "branch_creation"),
        )
        self.create_ok()
        self.assertEqual(self.git(self.review_dir(), "rev-parse", "HEAD").stdout.strip(), tip)

    def test_create_refuses_a_deletion_with_no_creation_of_the_branch_after_it(self):
        first = self.head
        tip = self.push_new_commit()
        self.set_activity(self.entry(tip), self.entry(NOTHING, activity_type="branch_deletion"),
                          self.entry(first, activity_type="branch_creation"))
        self.assertRefusedBeforeAnyFetch(
            f"GitHub lists a deletion of branch {BRANCH} of PR #42 and no creation of it since", tip)

    def test_create_refuses_a_pr_without_a_head_branch_or_head_commit(self):
        tip = self.push_new_commit()
        for field, what in (("headRefName", "head branch"), ("headRefOid", "head commit")):
            with self.subTest(empty=field):
                self.set_pull_requests({"42": self.pull_request(**{field: ""})})
                self.assertRefusedBeforeAnyFetch(f"PR #42 has no {what}", tip)

    def test_create_reads_every_page_of_the_activity(self):
        tip = self.push_new_commit()
        owned = [self.entry(tip) for _ in range(249)] + [self.entry(tip, activity_type="branch_creation")]
        for position in (100, 249):  # the first entry of the second page, the last of the third
            with self.subTest(position=position):
                entries = list(owned)
                entries[position] = self.entry(tip, "mallory", owned[position]["activity_type"])
                self.set_activity(*entries)
                self.assertRefusedBeforeAnyFetch(
                    f"branch {BRANCH} of PR #42 was pushed by mallory, not only by {OWNER}", tip)
        self.set_activity(*owned)
        self.create_ok()

    def test_create_refuses_when_the_activity_cannot_be_read(self):
        tip = self.push_new_commit()
        self.set_activity(*(self.entry(tip) for _ in range(150)))
        for page in ("1", "2"):  # the whole call, and a later page after a good first one
            with self.subTest(failing_page=page):
                self.flag("activity_fail", page)
                self.assertRefusedBeforeAnyFetch(f"cannot read who pushed branch {BRANCH} of PR #42", tip)

    def move_branch_after_the_activity_reply(self, commit_options="", push_options=""):
        """origin gets another commit between GitHub's last answer and the script's fetch."""
        self.flag("after_activity", f"""set -e
cd {shlex.quote(str(self.seed))}
echo moved > feature.txt
git -c user.name=t -c user.email=t@example.invalid commit -q -a {commit_options} -m moved
git push -q {push_options} origin {BRANCH}
git rev-parse HEAD > {shlex.quote(str(self.state / "moved"))}
""")

    def test_create_builds_the_checked_commit_when_the_branch_moves_after_the_answer(self):
        tip = self.push_new_commit()
        self.move_branch_after_the_activity_reply()
        self.create_ok()
        moved = (self.state / "moved").read_text().strip()
        self.assertEqual(self.git(self.origin, "rev-parse", BRANCH).stdout.strip(), moved)
        self.assertNotEqual(moved, tip)
        self.assertEqual(self.git(self.review_dir(), "rev-parse", "HEAD").stdout.strip(), tip)
        self.assertEqual((self.review_dir() / "feature.txt").read_text(), "second\n")

    def test_create_never_builds_the_commit_of_a_force_push_after_the_answer(self):
        tip = self.push_new_commit()
        self.move_branch_after_the_activity_reply(commit_options="--amend", push_options="--force")
        result = self.create()
        self.assertTrue((self.state / "moved").exists())
        # The checked commit is no longer on any branch: it is built anyway, or the PR is refused.
        if result.returncode == 0:
            self.assertEqual(self.git(self.review_dir(), "rev-parse", "HEAD").stdout.strip(), tip)
            self.assertEqual((self.review_dir() / "feature.txt").read_text(), "second\n")
        else:
            self.assertNothingChanged()
            self.assertEqual(self.calls("uv"), [])

    def test_a_tag_named_like_the_remote_branch_or_the_commit_does_not_win(self):
        self.git(self.seed, "checkout", "-q", "-b", "foreign", "main")
        (self.seed / "feature.txt").write_text("foreign\n")
        self.git(self.seed, "add", ".")
        self.git(self.seed, "commit", "-q", "-m", "foreign")
        foreign = self.git(self.seed, "rev-parse", "HEAD").stdout.strip()
        self.git(self.seed, "push", "-q", "origin", "foreign")
        self.git(self.checkout, "fetch", "-q", "origin")
        for tag in (f"origin/{BRANCH}", self.head):
            self.git(self.checkout, "update-ref", f"refs/tags/{tag}", foreign)

        self.create_ok()

        self.assertEqual(self.git(self.review_dir(), "rev-parse", "HEAD").stdout.strip(), self.head)
        self.assertEqual((self.review_dir() / "feature.txt").read_text(), "first\n")

    def test_create_refuses_a_head_commit_that_origin_does_not_have(self):
        unknown = "2" * 40
        self.set_activity(self.entry(unknown, activity_type="branch_creation"))
        self.set_pull_requests({"42": self.pull_request(headRefOid=unknown)})
        self.assertRefused(f"cannot fetch commit {unknown} of PR #42 from origin")

    def test_create_removes_a_worktree_that_is_not_at_the_checked_commit(self):
        tip = self.push_new_commit()
        main = self.git(self.checkout, "rev-parse", "origin/main").stdout.strip()
        # A hook of the main checkout moves the new worktree's HEAD away from what was asked for.
        hook = self.checkout / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\ngit update-ref --no-deref HEAD "$(git rev-parse refs/remotes/origin/main)"\n')
        hook.chmod(0o755)
        self.assertRefused(
            f"the new worktree of PR #42 is at {main}, not at the checked commit {tip}, and was removed again")

    def assertWorktreeNotAdded(self):
        """git failed to add the worktree: the script's own last line, nothing installed."""
        result = self.create()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(
            result.stderr.splitlines()[-1],
            f"review-worktree: git could not add the worktree {self.review_dir()} for PR #42; no review worktree "
            f"was made. To read its diff, of which nothing runs here: gh pr diff 42 -R {REPO}",
        )
        self.assertEqual(self.calls("uv"), [])

    def test_a_worktree_add_that_fails_half_way_leaves_nothing_behind(self):
        # git keeps the worktree it checked out when the post-checkout hook fails.
        hook = self.checkout / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 3\n")
        hook.chmod(0o755)
        self.assertWorktreeNotAdded()
        self.assertNothingChanged()
        hook.unlink()
        self.create_ok()

    def test_a_half_made_worktree_that_cannot_be_removed_is_named(self):
        # A locked worktree withstands `git worktree remove --force`.
        hook = self.checkout / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\ngit worktree lock "$PWD"\nexit 3\n')
        hook.chmod(0o755)
        result = self.create()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(
            result.stderr.splitlines()[-1],
            f"review-worktree: git could not add the worktree {self.review_dir()} and what it left could not be "
            f"removed; remove {self.review_dir()} by hand",
        )
        self.assertEqual(self.calls("uv"), [])

    def test_a_refused_worktree_add_leaves_no_directory_behind(self):
        # A registration whose directory someone deleted by hand: git refuses to add a worktree there.
        self.git(self.checkout, "worktree", "add", "-q", "--detach", str(self.review_dir()), "origin/main")
        shutil.rmtree(self.review_dir())
        self.assertWorktreeNotAdded()
        self.assertFalse(self.review_dir().exists())

    def test_a_directory_that_appears_during_the_checks_is_left_alone(self):
        # Another run makes the review worktree of the same PR between this run's first check and its own add.
        self.flag("after_activity", f"git -C {shlex.quote(str(self.checkout))} worktree add -q --detach "
                                    f"{shlex.quote(str(self.review_dir()))} origin/main\n")
        result = self.create()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(
            result.stderr.splitlines()[-1],
            f"review-worktree: cannot make the directory {self.review_dir()}; nothing was changed",
        )
        self.assertIn(str(self.review_dir()), self.registered_worktrees())
        self.assertEqual((self.review_dir() / "README.md").read_text(), "readme\n")
        self.assertEqual(self.calls("uv"), [])

    def test_create_installs_the_locked_backend_extras_in_the_review_backend(self):
        self.create_ok()
        (call,) = self.calls("uv")
        self.assertEqual(call["args"], UV_ARGS)
        self.assertEqual(call["cwd"], str(self.review_dir() / "backend"))
        self.assertTrue((self.review_dir() / "backend/.venv/bin/python").exists())

    def test_create_prints_the_directory_and_the_line_that_loads_the_test_environment(self):
        result = self.create_ok()
        review = self.review_dir()
        self.assertIn(str(review), result.stdout)
        line = f"cd {review} && source scripts/test-env.sh"
        self.assertEqual(sum(text.endswith(line) for text in result.stdout.splitlines()), 1)

    def test_a_second_create_is_refused_and_leaves_the_first_worktree_alone(self):
        self.create_ok()
        review = self.review_dir()
        (review / "backend/marker").write_text("first run")
        head = self.git(review, "rev-parse", "HEAD").stdout.strip()
        uv_calls, gh_calls = len(self.calls("uv")), len(self.calls("gh"))

        result = self.create()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(review), result.stderr)
        self.assertIn("under review", result.stderr)
        self.assertEqual((review / "backend/marker").read_text(), "first run")
        self.assertEqual(self.git(review, "rev-parse", "HEAD").stdout.strip(), head)
        self.assertEqual((len(self.calls("uv")), len(self.calls("gh"))), (uv_calls, gh_calls))
        self.assertEqual(self.registered_worktrees().count(str(review)), 1)

    def test_a_plain_directory_at_the_target_path_also_refuses_create(self):
        self.review_dir().mkdir()
        result = self.create()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exists", result.stderr)
        self.assertEqual(self.calls("uv"), [])

    def test_create_refuses_a_pr_that_is_not_open(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.set_pull_requests({"42": self.pull_request(state=state)})
                result = self.create()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(state, result.stderr)
                self.assertIn("not open", result.stderr)
                self.assertNothingChanged()
        self.assertEqual(self.calls("uv"), [])

    def test_create_refuses_a_pr_from_a_fork_before_any_fetch(self):
        # The fork's head branch has the name of a branch that exists on origin: without the refusal the
        # script would go on to check that unrelated branch.
        tip = self.push_new_commit()
        self.set_pull_requests({"42": self.pull_request(isCrossRepository=True)})
        self.assertRefusedBeforeAnyFetch(f"PR #42 comes from a fork, its head is not a branch of {REPO}", tip)

    def test_create_refuses_a_pr_github_does_not_know(self):
        result = self.create("43")
        self.assertNotEqual(result.returncode, 0)
        self.assertNothingChanged("43")
        self.assertEqual(self.calls("uv"), [])

    def test_create_refuses_when_github_cannot_be_asked(self):
        self.flag("gh_fail")
        result = self.create()
        self.assertNotEqual(result.returncode, 0)
        self.assertNothingChanged()
        self.assertEqual(self.calls("uv"), [])

    def test_a_failed_install_removes_the_worktree_it_just_made(self):
        self.flag("uv_fail")
        result = self.create()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fake uv: resolution failed", result.stderr)
        self.assertNothingChanged()
        (self.state / "uv_fail").unlink()
        self.create_ok()

    def test_create_from_a_linked_worktree_lands_beside_the_main_checkout(self):
        linked = self.checkout / ".claude/worktrees/session"
        self.git(self.checkout, "worktree", "add", "-q", "--detach", str(linked), "origin/main")
        self.install_script(linked)
        result = self.create(script=linked / "scripts/review-worktree.sh", cwd=linked)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.review_dir().is_dir())
        self.assertFalse((linked.parent / "verwalino-review-42").exists())
        self.assertIn(str(self.review_dir()), self.registered_worktrees())

    def test_create_takes_no_test_database_lock_and_runs_no_tests(self):
        text = SCRIPT.read_text()
        for forbidden in ("testdb.lock", "pytest", "docker", "check-testdb", "mkdir /tmp"):
            self.assertNotIn(forbidden, text)
        self.create_ok()
        self.assertEqual({call["tool"] for call in self.calls()}, {"gh", "uv"})


class RemoveTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.create_ok()
        self.review = self.review_dir()
        self.calls_before = len(self.calls())

    def assertKept(self):
        self.assertTrue(self.review.is_dir())
        self.assertIn(str(self.review), self.registered_worktrees())

    def test_remove_deletes_a_clean_worktree_and_its_registration(self):
        self.assertTrue((self.review / "backend/.venv").is_dir())
        result = self.remove()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.review), result.stdout)
        self.assertNothingChanged()

    def test_remove_works_for_a_pr_that_is_no_longer_open_and_never_asks_github(self):
        self.set_pull_requests({"42": self.pull_request(state="MERGED")})
        self.flag("gh_fail")
        self.assertEqual(self.remove().returncode, 0)
        self.assertEqual([call["tool"] for call in self.calls()[self.calls_before:]], ["lsof"])

    def test_remove_asks_lsof_about_exactly_that_directory(self):
        self.remove()
        (call,) = self.calls("lsof")
        self.assertEqual(call["args"], ["-w", "-F", "pc", "+D", str(self.review)])

    def test_remove_refuses_a_modified_tracked_file_and_names_it(self):
        (self.review / "README.md").write_text("edited\n")
        result = self.remove()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("README.md", result.stderr)
        self.assertKept()
        self.assertEqual((self.review / "README.md").read_text(), "edited\n")

    def test_remove_refuses_an_untracked_file_and_names_it(self):
        (self.review / "notes.txt").write_text("keep me")
        result = self.remove()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("notes.txt", result.stderr)
        self.assertKept()
        self.assertEqual((self.review / "notes.txt").read_text(), "keep me")

    def test_remove_refuses_while_a_process_runs_in_it_and_names_the_process(self):
        self.set_processes([{"pid": 4242, "command": "pytest", "dir": str(self.review / "backend")}])
        result = self.remove()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("4242", result.stderr)
        self.assertIn("pytest", result.stderr)
        self.assertKept()

    def test_remove_refuses_a_process_whatever_exit_status_lsof_reports(self):
        self.set_processes([{"pid": 4242, "command": "pytest", "dir": str(self.review / "backend")}])
        for status in ("0", "1"):
            with self.subTest(lsof_exit=status):
                self.flag("lsof_found_exit", status)
                result = self.remove()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("pid 4242 pytest", result.stderr)
                self.assertKept()

    def test_remove_ignores_a_process_that_runs_somewhere_else(self):
        self.set_processes([
            {"pid": 7, "command": "pytest", "dir": str(self.checkout)},
            {"pid": 8, "command": "vite", "dir": str(self.base / "verwalino-review-420")},
        ])
        result = self.remove()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNothingChanged()

    def test_remove_names_every_reason_when_dirty_and_in_use(self):
        (self.review / "README.md").write_text("edited\n")
        self.set_processes([{"pid": 4242, "command": "pytest", "dir": str(self.review)}])
        result = self.remove()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("README.md", result.stderr)
        self.assertIn("4242", result.stderr)
        self.assertKept()

    def test_remove_refuses_when_it_cannot_tell_whether_a_process_uses_it(self):
        self.flag("lsof_exit", "127")
        result = self.remove()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lsof", result.stderr)
        self.assertKept()

    def test_remove_refuses_a_pr_without_a_review_worktree(self):
        result = self.remove("43")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("43", result.stderr)
        self.assertIn(str(self.review_dir(43)), result.stderr)
        self.assertEqual(self.calls("lsof"), [])

    def test_remove_leaves_a_directory_that_is_not_a_worktree_of_this_repository(self):
        stranger = self.review_dir(43)
        stranger.mkdir()
        (stranger / "file").write_text("mine")
        result = self.remove("43")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a worktree", result.stderr)
        self.assertEqual((stranger / "file").read_text(), "mine")
        self.assertEqual(self.calls("lsof"), [])

    def test_create_works_again_after_remove(self):
        self.assertEqual(self.remove().returncode, 0)
        self.create_ok()
        self.assertKept()


class ArgumentTests(Sandbox):
    def test_a_pr_must_be_a_positive_number(self):
        for command in ("create", "remove"):
            for bad in ("", "abc", "0", "-1", "007", "12x", "1 2", "../42", "4$(touch x)"):
                with self.subTest(command=command, pr=bad):
                    result = self.run_script(command, bad)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("usage:", result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertNothingChanged()

    def test_the_subcommand_and_argument_count_are_checked(self):
        for args in ((), ("create",), ("remove",), ("prepare", "42"), ("create", "42", "43"), ("remove", "42", "--force")):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("usage:", result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertNothingChanged()


class WiringTests(unittest.TestCase):
    """Makefile targets, help text, CI step and the pages that list them."""

    def make(self, *args):
        sandbox = tempfile.TemporaryDirectory(prefix="verwalino-review-worktree-make-")
        self.addCleanup(sandbox.cleanup)
        bin_dir = Path(sandbox.name) / "bin"
        bin_dir.mkdir()
        for tool in ("gh", "uv", "lsof"):  # whatever the script were to call, it is not the real tool
            (bin_dir / tool).write_text("#!/bin/sh\nexit 97\n")
            (bin_dir / tool).chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run(["make", *args], cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)

    def test_make_targets_call_the_script_with_the_pr(self):
        for target, command in (("review-worktree", "create"), ("review-worktree-remove", "remove")):
            with self.subTest(target=target):
                result = self.make("-n", target, "PR=42")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'scripts/review-worktree.sh {command} "42"', result.stdout)

    def test_make_targets_refuse_a_missing_pr_before_touching_anything(self):
        for target in ("review-worktree", "review-worktree-remove"):
            with self.subTest(target=target):
                result = self.make(target)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("usage:", result.stderr)

    def test_make_help_lists_both_targets(self):
        result = self.make("help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for target in ("review-worktree ", "review-worktree-remove ", "test-review-worktree "):
            self.assertIn(f"  {target}", result.stdout)

    def test_the_contract_runs_in_make_test_and_in_ci(self):
        makefile = (ROOT / "Makefile").read_text()
        test_line = next(line for line in makefile.splitlines() if line.startswith("test:"))
        self.assertIn("test-review-worktree", test_line.split("##")[0].split())
        self.assertIn("python3 -B scripts/test-review-worktree.py", makefile)
        workflow = (ROOT / ".github/workflows/tests-on-pr.yaml").read_text()
        self.assertIn("run: make test-review-worktree", workflow)

    def test_agents_and_contributing_name_both_targets(self):
        agents = (ROOT / "AGENTS.md").read_text()
        contributing = (ROOT / "CONTRIBUTING.md").read_text()
        for page in (agents, contributing):
            self.assertIn("`make review-worktree PR=<n>`", page)
            self.assertIn("`make review-worktree-remove PR=<n>`", page)
        self.assertIn("make test-review-worktree", contributing)
        self.assertIn("`scripts/review-worktree.sh`", contributing)


if __name__ == "__main__":
    unittest.main()
