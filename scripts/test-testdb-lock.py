"""Test database lock contracts (#782): stdlib only, no database, no docker.

The helper scripts/testdb-lock.sh and the make targets that source it run on a sandbox lock directory (the test
rewrites exactly the constant lines of the helper and the port of the Makefile's database check); the real
`/tmp/verwalino-testdb.lock` is never touched. The refusal of a direct pytest run is proved through `uv` on a
sandbox lock as well, and stops before the first fixture.

Run from the repository root: python3 -B scripts/test-testdb-lock.py
"""

import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import socket
import stat
import subprocess
import tempfile
import time
import unittest

from installer_test_process import install_interrupt_handlers, managed_process, run, unittest_main

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "scripts/testdb-lock.sh"
MAKEFILE = ROOT / "Makefile"
BASH = shutil.which("bash")
ZSH = shutil.which("zsh")
HOLD = "VERWALINO_TESTDB_LOCK_INFO"
ACCEPTANCE_INFO = "9f8e7d6c 2026-12-08T10:00:00Z acceptance-env"

# Records what the pytest of a make target would see: the proof it carries and the lock it stands in.
FAKE_UV = '''#!/usr/bin/env python3
import json, os, pathlib, sys
lock = pathlib.Path(os.environ["FAKE_LOCK"])
with open(os.environ["FAKE_STATE"], "a") as handle:
    handle.write(json.dumps({"args": sys.argv[1:], "carried": os.environ.get("VERWALINO_TESTDB_LOCK_INFO"),
                             "info": (lock / "info").read_text() if (lock / "info").exists() else None}) + "\\n")
'''


def stderr_until_quiet(process, first=15.0, quiet=1.0):
    """What a waiting process has written to stderr so far: until it is quiet for a second (or `first` seconds pass)."""
    descriptor, collected, deadline = process.stderr.fileno(), b"", time.monotonic() + first
    while time.monotonic() < deadline:
        ready, _, _ = select.select([descriptor], [], [], quiet if collected else 0.5)
        if not ready:
            if collected:
                break
            continue
        data = os.read(descriptor, 4096)
        if not data:
            break
        collected += data
    return collected.decode()


def rewritten(text, **constants):
    """The helper with its fixed lines replaced: the lock directory and the poll interval."""
    for name, value in constants.items():
        text, count = re.subn(rf"^{name}=.*$", lambda _: f"{name}={shlex.quote(str(value))}", text, flags=re.M)
        assert count == 1, name
    return text


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.lock = self.base / "testdb.lock"
        self.helper = self.base / "scripts/testdb-lock.sh"
        self.helper.parent.mkdir()
        self.helper.write_text(rewritten(HELPER.read_text(), testdb_lock_dir=self.lock, testdb_lock_poll="0.1"))

    def environment(self, **extra):
        env = {key: value for key, value in os.environ.items() if key != HOLD}
        env.update(extra)
        return env

    def hold(self, info=ACCEPTANCE_INFO):
        self.lock.mkdir()
        if info is not None:
            (self.lock / "info").write_text(info + "\n")

    def release(self):
        (self.lock / "info").unlink(missing_ok=True)
        self.lock.rmdir()

    def source(self, snippet, label="issue-782", shell=None, timeout=30):
        """Source the helper in a fresh shell, then run the snippet in that same shell."""
        return run([shell or BASH, "-c", f'. "$0" "$1" && {snippet}', str(self.helper), label],
                   capture_output=True, text=True, env=self.environment(), timeout=timeout)


class HelperTests(Sandbox):
    shell = BASH

    def test_it_takes_the_lock_writes_the_line_and_exports_it_as_the_proof(self):
        result = self.source(f'printf "%s|%s\\n" "${HOLD}" "$(cat {shlex.quote(str(self.lock))}/info)"', shell=self.shell)
        self.assertEqual(result.returncode, 0, result.stderr)
        carried, info = result.stdout.rstrip("\n").split("|")
        self.assertEqual(carried, info)
        self.assertRegex(info, r"^issue-782 \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_it_holds_the_lock_while_the_shell_runs_and_gives_it_back_when_it_ends(self):
        result = self.source(f'test -f {shlex.quote(str(self.lock))}/info && echo held', shell=self.shell)
        self.assertEqual(result.stdout.strip(), "held")
        self.assertFalse(self.lock.exists())

    def test_it_gives_the_lock_back_when_the_work_in_the_shell_fails(self):
        result = self.source("false", shell=self.shell)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.lock.exists())

    def test_it_leaves_a_lock_that_is_no_longer_its_own(self):
        # Another run took the lock while this one ran (it was removed by hand, or released twice).
        result = self.source(f'echo "issue-642 2026-12-08T11:00:00Z" > {shlex.quote(str(self.lock))}/info', shell=self.shell)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.lock / "info").read_text(), "issue-642 2026-12-08T11:00:00Z\n")

    def test_it_refuses_a_label_that_is_not_one_word_and_takes_nothing(self):
        for label in ("", "two words", "a;b", "$(x)"):
            with self.subTest(label=label):
                result = self.source("echo started", label=label, shell=self.shell)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("started", result.stdout)
                self.assertIn("usage: . scripts/testdb-lock.sh <label>", result.stderr)
                self.assertFalse(self.lock.exists())

    def test_it_waits_for_a_holder_names_it_and_says_how_to_check_before_removing(self):
        self.hold()
        command = [self.shell, "-c", '. "$0" issue-782 && echo "$' + HOLD + '"', str(self.helper)]
        with managed_process(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=self.environment()) as waiter:
            message = stderr_until_quiet(waiter)
            self.assertIsNone(waiter.poll(), "the helper must wait while the lock is held")
            self.assertIn(f"held by: {ACCEPTANCE_INFO}", message)
            self.assertIn("acceptance-env", message)
            self.assertIn("acceptance instance", message)
            self.assertIn("scripts/acceptance-env.sh stop", message)
            self.assertIn("ps -p", message)
            self.assertEqual((self.lock / "info").read_text(), ACCEPTANCE_INFO + "\n", "a waiter changes nothing")
            self.release()
            stdout, _ = waiter.communicate(timeout=30)
        self.assertEqual(waiter.returncode, 0)
        self.assertTrue(stdout.startswith("issue-782 "), stdout)
        self.assertFalse(self.lock.exists())

    def test_it_names_a_holder_without_an_info_line(self):
        self.hold(info=None)
        command = [self.shell, "-c", '. "$0" issue-782', str(self.helper)]
        with managed_process(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=self.environment()) as waiter:
            message = stderr_until_quiet(waiter)
            self.assertIn("no info line", message)
            self.release()
            waiter.communicate(timeout=30)
        self.assertEqual(waiter.returncode, 0)


@unittest.skipUnless(ZSH, "zsh is not installed")
class HelperInZshTests(HelperTests):
    shell = ZSH


class MakeTargetTests(Sandbox):
    """The make targets source the helper: the pytest they start carries the proof of the lock they hold."""

    def setUp(self):
        super().setUp()
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        port = str(self.listener.getsockname()[1])
        # Whatever form the Makefile is in, the sandbox copy can name neither the real lock nor the real database.
        (self.base / "Makefile").write_text(
            MAKEFILE.read_text().replace("55432", port).replace("/tmp/verwalino-testdb.lock", str(self.lock)))
        shutil.copyfile(ROOT / "scripts/test-env.sh", self.base / "scripts/test-env.sh")
        (self.base / "backend/tests/bdd").mkdir(parents=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.state = self.base / "calls.jsonl"
        uv = self.bin / "uv"
        uv.write_text(FAKE_UV)
        uv.chmod(uv.stat().st_mode | stat.S_IXUSR)

    def make(self, *arguments, **kwargs):
        env = self.environment(PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}", FAKE_LOCK=str(self.lock),
                               FAKE_STATE=str(self.state))
        return run(["make", "--no-print-directory", *arguments], cwd=self.base, env=env, capture_output=True,
                   text=True, **kwargs)

    def calls(self):
        return [json.loads(line) for line in self.state.read_text().splitlines()]

    def test_the_pytest_of_a_target_holds_the_lock_with_the_line_it_carries(self):
        for target, selector in (("test-backend", "-q tests/test_x.py"), ("test-bdd", "tests/bdd"),
                                 ("test-selfhost-format", "--noconftest")):
            with self.subTest(target):
                self.state.unlink(missing_ok=True)
                result = self.make(target, "PYTEST_ARGS=-q tests/test_x.py")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                (call,) = self.calls()
                self.assertIn(selector, " ".join(call["args"]))
                self.assertIn("pytest", call["args"])
                self.assertTrue(call["carried"])
                self.assertEqual(call["carried"] + "\n", call["info"])
                self.assertRegex(call["carried"], rf"^make-{target} \d{{4}}-")
                self.assertFalse(self.lock.exists(), "the target gives the lock back")

    def test_a_target_waits_for_a_held_lock_and_the_message_names_acceptance(self):
        self.hold()
        env = self.environment(PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}", FAKE_LOCK=str(self.lock),
                               FAKE_STATE=str(self.state))
        with managed_process(["make", "--no-print-directory", "test-backend"], cwd=self.base, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as waiter:
            message = stderr_until_quiet(waiter)
            self.assertIsNone(waiter.poll())
            self.assertIn(f"held by: {ACCEPTANCE_INFO}", message)
            self.assertIn("acceptance-env", message)
            self.assertIn("ps -p", message)
            self.assertNotIn("remove it if no test process is running", message)
            self.assertFalse(self.state.exists(), "no pytest starts while another holds the lock")
            self.release()
            waiter.communicate(timeout=60)
        self.assertEqual(waiter.returncode, 0)
        self.assertEqual(len(self.calls()), 1)


class MakefileTests(unittest.TestCase):
    def test_every_recipe_that_runs_pytest_takes_the_lock_through_the_helper(self):
        text = MAKEFILE.read_text()
        self.assertFalse("mkdir /tmp/verwalino-testdb.lock" in text, "the Makefile takes the lock by hand")
        self.assertFalse("remove it if no test process is running" in text, "the old waiting message is still there")
        define = re.search(r"^define TESTDB_LOCK\n(.*?)^endef", text, flags=re.M | re.S).group(1)
        self.assertTrue(". ./scripts/testdb-lock.sh" in define, "TESTDB_LOCK does not source the helper")
        runners = [block for block in re.split(r"^(?=[A-Za-z0-9_-]+:)", text, flags=re.M)
                   if re.search(r"\$\(UV_TEST\) pytest", block)]
        self.assertGreaterEqual(len(runners), 6)
        for block in runners:
            with self.subTest(target=block.split(":", 1)[0]):
                self.assertIn("$(TESTDB_LOCK)", block)

    def test_this_contract_test_is_part_of_the_installer_target(self):
        result = run(["make", "-n", "test-installer"], cwd=ROOT, check=True, capture_output=True, text=True)
        self.assertTrue("python3 -B scripts/test-testdb-lock.py" in result.stdout, "test-installer does not run this test")


UV = shutil.which("uv")
REFUSAL_HARNESS = """
import pathlib, sys
import pytest
import tests.testdb_lock as guard
guard.LOCK_DIR = pathlib.Path(sys.argv[1])
sys.exit(pytest.main(sys.argv[2:]))
"""


@unittest.skipUnless(UV, "uv is not installed")
class DirectPytestTests(Sandbox):
    """The refusal itself, through the real backend/tests/conftest.py, on a sandbox lock held by someone else."""

    def pytest_run(self, *arguments, holder=ACCEPTANCE_INFO, carried=None):
        if holder is not None:
            self.hold(holder)
        env = self.environment(**({HOLD: carried} if carried else {}))
        env.pop("VERWALINO_TARGET_URL", None)
        script = f'. scripts/test-env.sh && cd backend && exec uv run --locked --extra dev --extra ops python -c {shlex.quote(REFUSAL_HARNESS)} {shlex.quote(str(self.lock))} -p no:cacheprovider "$@"'
        return run([BASH, "-c", script, "run", *arguments], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

    def test_database_tests_without_the_lock_refuse_before_the_first_fixture_and_name_the_holder(self):
        # tests/test_testdb_reset.py is database-bound by definition; --setup-show would list every fixture it set up.
        result = self.pytest_run("tests/test_testdb_reset.py", "--setup-show")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 4, output)
        self.assertIn(f"held by: {ACCEPTANCE_INFO}", output)
        self.assertIn(". scripts/testdb-lock.sh <label>", output)
        self.assertNotIn("SETUP", output)
        self.assertNotIn("passed", output)

    def test_a_pure_test_needs_no_lock_and_touches_no_lock(self):
        result = self.pytest_run("tests/engine/test_rounding.py", "-q", holder=ACCEPTANCE_INFO)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.lock / "info").read_text(), ACCEPTANCE_INFO + "\n")


if __name__ == "__main__":
    install_interrupt_handlers()
    unittest_main()
