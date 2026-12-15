"""Install matrix contracts: real installer/helper, stdlib shims, no Docker or DB."""

import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from installer_test_process import install_interrupt_handlers, managed_process, run, unittest_main

ROOT = Path(__file__).resolve().parents[1]
RELEASE_TARGET = next(ast.literal_eval(node.value) for node in ast.parse(
    (ROOT / "backend/app/deployment.py").read_text()).body
    if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "TARGET"
                                            for target in node.targets))
DIGEST = "sha256:" + "a" * 64
NAMES = ["Fresh install reaches setup", "Second run is harmless",
         "Busy port is refused", "Restart keeps data", "Restore returns to the backup"]

SHIM = r'''
import hashlib, json, os, pathlib, shutil, signal, socket, sys, tarfile, time
name, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
base = pathlib.Path(os.environ["MATRIX_TEST_STATE"])
state_file = base / "state.json"
state = json.loads(state_file.read_text()) if state_file.exists() else {}
with (base / "calls.jsonl").open("a") as log:
    log.write(json.dumps([name, args]) + "\n")
def save():
    state_file.write_text(json.dumps(state))
def databases():
    # The fake database server: databases by name, each holding the administrators created in it.
    return state.setdefault("databases", {"hausverwaltung": {"admins": {}}})
def archive_step(args):
    # python -m app.selfhost_backup as the image runs it, on the directory mounted as /backup. The archive
    # is a real tar of dump, documents and manifest; only the document bytes are synthetic.
    mount = pathlib.Path(args[args.index("--volume") + 1].rsplit(":", 1)[0])
    after = args.index("app") + 1
    if args[after] == "-c":
        # A helper that hands the module's source over as a program: a file it reads and that a release does
        # not ship comes out empty, and Python runs the empty program without producing an archive.
        sys.exit(0 if not args[after + 1] else "Unexpected archive program")
    action = args[after + 2]
    if action == "target":
        print(os.environ["MATRIX_RELEASE_TARGET"])
    elif action == "pack":
        schema, image, fingerprint = args[after + 3:after + 6]
        (mount / "documents.tar.gz").write_bytes(b"synthetic documents")
        (mount / "manifest.json").write_text(json.dumps({"format": "verwalino-selfhost", "schema_head": schema,
                                                           "app_image": image, "config_fingerprint": fingerprint}))
        with tarfile.open(mount / "archive.tar", "w") as archive:
            for member in ("db.dump", "documents.tar.gz", "manifest.json"):
                archive.add(mount / member, arcname=member, recursive=False)
    elif action == "verify":
        with tarfile.open(mount / "archive.tar") as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
            (mount / "db.dump").write_bytes(archive.extractfile("db.dump").read())
        print(manifest["schema_head"])
    elif action in ("stage-documents", "swap-documents", "discard-documents"):
        state[action] = state.get(action, 0) + 1
        save()
    elif action != "check-documents":
        sys.exit("Unexpected archive action")
if name == "nc" and "-z" in args:
    # The doctor probes a port; only the dummy listener below answers.
    try:
        socket.create_connection((args[-2], int(args[-1])), timeout=1).close()
    except OSError:
        sys.exit(1)
elif name == "nc":
    with socket.socket() as server:
        server.bind(("127.0.0.1", int(args[-1])))
        server.listen()
        (base / "listener.pid").write_text(str(os.getpid()))
        def stop(*_):
            (base / "listener.stopped").touch()
            sys.exit(0)
        signal.signal(signal.SIGTERM, stop)
        while True:
            conn, _ = server.accept()
            conn.close()
elif name == "docker":
    if args == ["compose", "version", "--short"]:
        print("2.24.0")
    elif args == ["info"]:
        if pathlib.Path.cwd().name == "instance" and (marker := os.environ.get("INSTALL_CONTRACT_BLOCK_DOCTOR")):
            # The real doctor invokes this shim directly inside the install tree.
            path = pathlib.Path(marker)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            path.with_suffix(".tmp").write_text(json.dumps([
                os.getppid(), os.getpid(), os.getpgrp(), str(pathlib.Path.cwd().parent),
            ]))
            path.with_suffix(".tmp").replace(path)
            time.sleep(30)  # Fail-safe if the outer contract is itself killed.
    elif args[:2] == ["info", "-f"]:
        print("27.0.0" if "ServerVersion" in args[-1] else "/docker-data")
    elif args and args[0] == "run" and args[-2:] == ["-c", "from app.deployment import TARGET; print(TARGET)"]:
        print(os.environ["MATRIX_RELEASE_TARGET"])
    elif args[0] == "run" and "--mount" in args:
        mount = args[args.index("--mount") + 1]
        data_dir = pathlib.Path(mount.split(",")[1].removeprefix("src="))
        if mount.endswith(",readonly"):
            marker = data_dir / "documents/.install-matrix-probe"
            print((data_dir / "postgres/PG_VERSION").is_file())
            print(marker.is_file() and marker.read_text() == "matrix document")
        else:
            for kind in ("postgres", "documents"):
                directory = data_dir / kind
                if directory.exists():
                    shutil.rmtree(directory)
    elif args[0] in ("ps", "volume"):
        if os.environ.get("MATRIX_EXISTING"):
            print("existing-installation")
    elif args[0] != "compose":
        sys.exit("Unexpected Docker command")
    elif "logs" in args:
        print("synthetic compose logs")
    elif "--entrypoint" in args and args[args.index("--entrypoint") + 1] == "chown":
        data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
        (data_dir / "documents").mkdir(parents=True, exist_ok=True)
    elif "--entrypoint" in args:
        archive_step(args)
    elif "exec" in args and args[args.index("exec") + 1:args.index("exec") + 5] == ["-T", "app", "python", "-c"]:
        data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
        (data_dir / "documents/.install-matrix-probe").write_text("matrix document")
    elif "ps" in args and "--format" in args:
        if state.get("running"):
            print("running|" + ("" if args[-1] == "caddy" else "healthy") + "|" + args[-1] + "-id")
    elif "ps" in args:
        if "--quiet" in args or "-q" in args:
            if state.get("running") or (os.environ.get("MATRIX_BUSY_RUNNING") and "app" not in args):
                print("synthetic-app")
        else:
            print("synthetic status")
    elif "pg_dump" in args:
        sys.stdout.buffer.write(b"PGDMP" + json.dumps(databases()[args[args.index("-d") + 1]]).encode())
    elif "pg_restore" in args:
        dump = sys.stdin.buffer.read()
        if not dump.startswith(b"PGDMP"):
            sys.exit("pg_restore: error: input file does not appear to be a valid archive")
        if "--list" not in args:
            target = args[args.index("-d") + 1]
            if target not in databases():
                sys.exit("pg_restore: error: database does not exist")
            databases()[target] = {"admins": {}} if os.environ.get("MATRIX_RESTORE_EMPTY") else json.loads(dump[5:])
            save()
    elif "createdb" in args:
        databases()[args[-1]] = {"admins": {}}
        save()
    elif "dropdb" in args:
        databases().pop(args[-1], None)
        save()
    elif "psql" in args:
        sql = args[-1]
        if sql.startswith("SELECT version_num FROM"):
            print(os.environ["MATRIX_RELEASE_TARGET"])
        elif sql.startswith("SELECT 1 FROM pg_database WHERE datname='"):
            if sql.split("'")[1] in databases():
                print("1")
        elif sql.startswith("ALTER DATABASE "):
            source, target = sql.split()[2], sql.split()[5]
            moved = databases().pop(source)
            if os.environ.get("MATRIX_RESTORE_KEEPS_CHANGES") and source == "hausverwaltung_restore":
                # A restore that swaps nothing in: the live data stay as they were.
                moved = databases().pop("hausverwaltung_previous")
            databases()[target] = moved
            save()
        elif sql.startswith("DROP DATABASE "):
            databases().pop(sql.split()[2], None)
            save()
        elif "SELECT count(*)" in sql:
            print(len(databases()["hausverwaltung"]["admins"]))
        else:
            sys.stdin.read()
            print("t")
    elif "bootstrap" in args:
        admins = databases()["hausverwaltung"]["admins"]
        admins[args[args.index("--email") + 1]] = {
            "hash": hashlib.sha256(sys.stdin.readline().strip().encode()).hexdigest(),
            "user_id": f"user-{len(admins) + 1}", "organization_id": f"org-{len(admins) + 1}"}
        save()
    elif "stop" in args:
        if args[-1] != "app":
            state["running"] = False
            state["cleanups"] = state.get("cleanups", 0) + 1
            save()
    elif "down" in args:
        if "-v" not in args and os.environ.get("MATRIX_FAIL_TEARDOWN"):
            sys.exit(17)
        state["running"] = False
        if "-v" in args:
            state["recreations"] = state.get("recreations", 0) + 1
            if lost := os.environ.get("MATRIX_LOST_DATA"):
                data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
                shutil.rmtree(data_dir / lost)
        save()
    elif "up" in args and args[-1] == "db":
        data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
        (data_dir / "postgres").mkdir(parents=True, exist_ok=True)
        (data_dir / "postgres/PG_VERSION").write_text("16\n")
    elif "up" in args and args[-1] == "app":
        state["running"] = True
        save()
elif name == "curl":
    url = args[-1]
    if not state.get("running"):
        sys.exit(7)
    status, body = 200, ""
    if url.endswith("/api/health/ready"):
        body = '{"status":"ready"}'
    elif url.endswith("/api/setup"):
        body = os.environ.get("MATRIX_SETUP", '{"required":true}')
    elif url.endswith("/setup"):
        body = '<!doctype html><html><div id="root"></div></html>'
    elif url.endswith("/api/auth/login"):
        request = json.loads(sys.stdin.read())
        state["logins"] = state.get("logins", 0) + 1
        save()
        if (os.environ.get("MATRIX_FAIL_LOGIN") == str(state["logins"])
                or (state["logins"] == 2 and state.get("recreations") != 1)):
            sys.exit(22)
        admin = databases()["hausverwaltung"]["admins"].get(request["email"])
        if admin is None or hashlib.sha256(request["password"].encode()).hexdigest() != admin["hash"]:
            status = 401
        else:
            body = json.dumps({"user_id": admin["user_id"], "organization_id": admin["organization_id"],
                               "role": "OWNER_ADMIN"})
    else:
        sys.exit("Unexpected URL")
    if "--write-out" in args:
        print(status, end="")  # The body went to --output.
    elif status >= 400 and "--fail" in args:
        sys.exit(22)
    else:
        print(body)
'''


def scenario_tools():
    """The tools the harness links into the PATH of its installer children, read from the harness itself."""
    source = (ROOT / "scripts/install-scenarios.sh").read_text().split("<<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple):
            names = [item.value for item in node.iter.elts if isinstance(item, ast.Constant)]
            if "openssl" in names:
                return names
    raise AssertionError("install-scenarios.sh no longer lists the tools of its installer PATH")


def process_group(pid):
    try:
        return os.getpgid(pid)
    except ProcessLookupError:
        return None


class InstallScenarioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        # The same tools as the harness gives its children: a helper that needs one more fails here, not only on a runner.
        for name in scenario_tools():
            if name not in ("docker", "curl", "nc") and (path := shutil.which(name)):
                (self.bin / name).symlink_to(path)
        (self.bin / "python3").symlink_to(sys.executable)
        for name in ("docker", "curl", "nc"):
            path = self.bin / name
            path.write_text(f"#!{sys.executable}\n" + SHIM)
            path.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("USER",) and not key.startswith(("COMPOSE_", "VERWALINO_", "MATRIX_"))}
        self.env.update(PATH=str(self.bin), MATRIX_TEST_STATE=str(self.base), TMPDIR=str(self.base),
                        GITHUB_SHA="b" * 40, MATRIX_RELEASE_TARGET=RELEASE_TARGET)
        self.bundle = self.base / "bundle with spaces"
        self.report = self.base / "report with spaces"

    def build_bundle(self, checkout=ROOT):
        result = run(["bash", str(checkout / "scripts/build-release-bundle.sh"), str(self.bundle)],
                                env=dict(self.env, DIGEST=DIGEST), capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Checkout bundles are unsigned; production release signing stays in its workflow.
        (self.bundle / "SHA256SUMS.sigstore.json").write_text("{}\n")

    def scenario_command(self, checkout=ROOT):
        return ["bash", str(checkout / "scripts/install-scenarios.sh"), "--bundle", str(self.bundle),
                "--version", "v0.0.0", "--report", str(self.report)]

    def run_scenarios(self, checkout=ROOT):
        self.build_bundle(checkout)
        return run(self.scenario_command(checkout), env=self.env, capture_output=True, text=True, timeout=60)

    def scratch_checkout(self, **edits):
        """A copy of the files the harness and the release payload come from, each edited as {path: (old, new)}."""
        checkout = self.base / "scratch checkout"
        for path in ("install.sh", ".env.example", "scripts/self-host.sh", "scripts/build-release-bundle.sh",
                     "scripts/install-scenarios.sh", "infra/docker-compose.yml", "infra/Caddyfile", "infra/db/prod-init.sh"):
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / path, checkout / path)
        for path, (old, new) in edits.items():
            text = (checkout / path).read_text()
            self.assertIn(old, text, f"{path} no longer contains the text this contract edits")
            (checkout / path).write_text(text.replace(old, new, 1))
        return checkout

    def rows(self):
        report = json.loads((self.report / "scenarios.json").read_text())
        self.assertEqual(set(report), {"run", "scenarios"})
        self.assertEqual(set(report["run"]), {"started", "finished", "git_sha", "mode", "runner"})
        self.assertIsNotNone(report["run"]["finished"])
        rows = report["scenarios"]
        self.assertEqual([row["scenario"] for row in rows], NAMES)
        for row in rows:
            self.assertEqual(set(row), {"feature", "scenario", "tags", "steps", "outcome",
                                        "duration_s", "error", "artifacts"})
            self.assertEqual(row["feature"], "install")
            self.assertGreaterEqual(row["duration_s"], 0)
            for step in row["steps"]:
                self.assertEqual(set(step), {"keyword", "name", "outcome", "duration_s", "error"})
        return rows

    def calls(self):
        return [json.loads(line) for line in (self.base / "calls.jsonl").read_text().splitlines()]

    def assert_cleaned(self):
        state = json.loads((self.base / "state.json").read_text())
        self.assertFalse(state["running"])
        self.assertGreater(state["cleanups"], 0)
        self.assertEqual(list(self.base.glob("verwalino-install-*")), [])
        for name, args in self.calls():
            if name == "docker" and args[0] == "run":
                if "--mount" in args:
                    prefix = ["run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "0:0",
                              "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges", "--mount"]
                    self.assertEqual(args[:len(prefix)], prefix)
                    mount = args[len(prefix)]
                    self.assertRegex(mount, r"^type=bind,src=.*/verwalino-install-[^/]+/instance/infra/data,dst=/data(?:,readonly)?$")
                    invoke = args[len(prefix) + 1:]
                    self.assertEqual(invoke[2], "ghcr.io/itskeks/verwalino@" + DIGEST)
                    if mount.endswith(",readonly"):
                        self.assertEqual(invoke[:2], ["--entrypoint", "python"])
                        self.assertEqual(invoke[3], "-c")
                        self.assertIn("/data/postgres/PG_VERSION", invoke[4])
                        self.assertIn("/data/documents/.install-matrix-probe", invoke[4])
                    else:
                        self.assertEqual(invoke, ["--entrypoint", "rm", "ghcr.io/itskeks/verwalino@" + DIGEST,
                                                  "-rf", "/data/postgres", "/data/documents"])
                else:
                    self.assertEqual(args, [
                        "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                        "--user", "10001:10001", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                        "--entrypoint", "python", "ghcr.io/itskeks/verwalino@" + DIGEST,
                        "-c", "from app.deployment import TARGET; print(TARGET)"])
            if name == "docker" and args[0] == "compose" and "-f" in args:
                self.assertEqual(args[args.index("--project-name") + 1], "verwalino")
                self.assertIn("verwalino-install-", args[args.index("-f") + 1])
                if "-v" in args or "--volumes" in args:
                    self.assertEqual(args[args.index("--profile") + 2:], ["down", "-v"])
                self.assertEqual(args[args.index("--env-file") + 1],
                                 str(Path(args[args.index("-f") + 1]).parents[1] / ".env.selfhost"))
                self.assertIn("--profile", args)
                self.assertEqual(args[args.index("--profile") + 1], "ops")

    def test_interrupted_harness_removes_its_doctor_group_and_install_tree(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum.name):
                self.assert_interrupted_harness_is_clean(signum)

    def assert_interrupted_harness_is_clean(self, signum):
        with tempfile.TemporaryDirectory(dir=self.base) as temporary:
            scratch = Path(temporary).resolve()
            marker = scratch / "doctor.json"
            env = dict(os.environ, TMPDIR=str(scratch), INSTALL_CONTRACT_BLOCK_DOCTOR=str(marker))
            command = [sys.executable, "-B", __file__,
                       "InstallScenarioTests.test_five_scenarios_pass_with_reporter_compatible_steps_and_cleanup"]
            with (scratch / "runner.log").open("w") as output:
                try:
                    # Give the nested suite time to stop its own group and
                    # finalize its fixture before escalating against it.
                    with managed_process(command, env=env, term_grace=8,
                                         stdout=output, stderr=subprocess.STDOUT) as runner:
                        doctor, docker, group, tree = self.wait_for_doctor(marker, scratch)
                        runner.send_signal(signum)
                        status = runner.wait(timeout=10)
                        self.assert_doctor_stopped(doctor, docker, group)
                        self.assertFalse(tree.exists(), f"Install tree survived {signum.name}: {tree}")
                        self.assertNotEqual(group, runner.pid, "The harness command needs its own process group")
                        self.assertEqual(status, 128 + signum, (scratch / "runner.log").read_text())
                finally:
                    # The unpatched runner leaks this group. Limit fallback cleanup
                    # to the group from this run and verify it still has an owned PID.
                    if marker.exists():
                        doctor, docker, group, _ = json.loads(marker.read_text())
                        if any(process_group(pid) == group for pid in (doctor, docker)):
                            try:
                                os.killpg(group, signal.SIGKILL)
                            except ProcessLookupError:
                                pass

    def wait_for_doctor(self, marker, scratch):
        deadline = time.monotonic() + 15
        while not marker.exists():
            self.assertLess(time.monotonic(), deadline, "Doctor never reached fake Docker")
            time.sleep(0.02)
        doctor, docker, group, tree = json.loads(marker.read_text())
        tree = Path(tree).resolve()
        self.assertTrue(tree.is_relative_to(scratch.resolve()))
        self.assertTrue(tree.name.startswith("verwalino-install-") and tree.is_dir(), tree)
        self.assertEqual(os.getpgid(doctor), group)
        self.assertEqual(os.getpgid(docker), group)
        return doctor, docker, group, tree

    def assert_doctor_stopped(self, doctor, docker, group):
        deadline = time.monotonic() + 5
        while True:
            alive = [pid for pid in (doctor, docker) if process_group(pid) == group]
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                self.assertEqual(alive, [], f"Doctor group {group} still has recorded PIDs")
                return
            except PermissionError:
                # macOS can report EPERM while the last members are zombies.
                pass
            self.assertLess(time.monotonic(), deadline, f"Doctor group {group} survived; recorded PIDs: {alive}")
            time.sleep(0.02)

    def test_matrix_timeout_stops_the_doctor_process_group(self):
        self.build_bundle()
        marker = self.base / "doctor.json"
        self.env["INSTALL_CONTRACT_BLOCK_DOCTOR"] = str(marker)
        with self.assertRaises(subprocess.TimeoutExpired):
            with managed_process(self.scenario_command(), env=self.env, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE) as runner:
                doctor, docker, group, _ = self.wait_for_doctor(marker, self.base)
                self.assertEqual(group, runner.pid)
                runner.communicate(timeout=0.1)
        self.assert_doctor_stopped(doctor, docker, group)

    def test_five_scenarios_pass_with_reporter_compatible_steps_and_cleanup(self):
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 5)
        for row in rows:
            self.assertTrue(row["steps"])
            self.assertTrue(all(step["outcome"] == "passed" for step in row["steps"]))
            self.assertIsNone(row["error"])
            self.assertEqual(row["artifacts"], [])
        state = json.loads((self.base / "state.json").read_text())
        # Before the restart, after it, the organization created after the backup (twice) and the first administrator.
        self.assertEqual(state["logins"], 5)
        self.assertEqual(state["recreations"], 1)
        calls = [args for name, args in self.calls() if name == "docker"]
        removed = next(i for i, args in enumerate(calls) if args[-2:] == ["down", "-v"])
        self.assertEqual(calls[removed - 1][-1], "stop")
        restarted = next(i for i in range(removed + 1, len(calls)) if "up" in calls[i] and calls[i][-1] == "db")
        reads = [index for index, args in enumerate(calls) if "--mount" in args and args[0] == "run"
                 and args[args.index("--mount") + 1].endswith(",readonly")]
        before, after = reads
        self.assertLess(before, removed)
        self.assertLess(removed, after)
        self.assertLess(after, restarted)
        self.assertTrue((self.base / "listener.stopped").exists())
        self.assertIn("Restart keeps data | passed", (self.report / "summary.md").read_text())
        self.assertIn("Restore returns to the backup | passed", (self.report / "summary.md").read_text())
        self.assertNotIn("Setup token:", result.stdout + result.stderr)
        self.assert_cleaned()

    def archive_actions(self, calls):
        """The actions of the archive module, with the index of their call."""
        return [(i, args[args.index("app.selfhost_backup") + 1]) for i, args in enumerate(calls)
                if "app.selfhost_backup" in args]

    def test_restore_follows_the_backup_and_replaces_what_came_after_it(self):
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [args for name, args in self.calls() if name == "docker"]
        actions = self.archive_actions(calls)
        first = lambda action: next(i for i, name in actions if name == action)
        later = next(i for i, args in enumerate(calls) if "bootstrap" in args and "later@example.org" in args)
        dump = next(i for i, args in enumerate(calls) if "pg_dump" in args)
        restored = next(i for i, args in enumerate(calls) if "pg_restore" in args and "--list" not in args)
        # The backup comes first, then the change, then a stopped installation is restored and started again.
        self.assertLess(first("pack"), later)
        self.assertLess(dump, first("pack"))
        self.assertTrue(any(args[-1] == "stop" for args in calls[later:restored]), "the restore needs a stopped installation")
        self.assertLess(later, first("verify"))
        self.assertLess(first("verify"), restored)
        self.assertLess(restored, first("swap-documents"))
        self.assertTrue(any("up" in args and args[-1] == "app" for args in calls[restored:]))
        # The administrator created after the backup is gone; the first one is back with its own identity.
        admins = json.loads((self.base / "state.json").read_text())["databases"]["hausverwaltung"]["admins"]
        self.assertEqual(list(admins), ["install@example.org"])
        self.assertEqual(admins["install@example.org"]["user_id"], "user-1")
        self.assertNotIn("hausverwaltung_previous", json.loads((self.base / "state.json").read_text())["databases"])

    def failed_step(self, row):
        failed = [step for step in row["steps"] if step["outcome"] == "failed"]
        self.assertEqual(len(failed), 1, row["steps"])
        return failed[0]

    def assert_restore_scenario_fails(self, result, step, error_type, message=""):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 4 + ["failed"])
        row = rows[4]
        self.assertEqual(self.failed_step(row)["name"], step)
        self.assertEqual(row["error"]["type"], error_type)
        self.assertIn(message, row["error"]["message"])
        self.assertEqual(len(row["artifacts"]), 2)
        self.assert_cleaned()

    def test_restore_that_keeps_what_came_after_the_backup_fails_the_scenario(self):
        self.env["MATRIX_RESTORE_KEEPS_CHANGES"] = "1"
        self.assert_restore_scenario_fails(
            self.run_scenarios(), "The organization created after the backup is gone",
            "install.AssertionError", "created after the backup must be gone")

    def test_restore_that_loses_the_first_administrator_fails_its_sign_in(self):
        self.env["MATRIX_RESTORE_EMPTY"] = "1"
        self.assert_restore_scenario_fails(
            self.run_scenarios(), "Log in with the first administrator and the same identity", "install.CommandError")

    def test_helper_that_reads_a_file_the_release_does_not_ship_fails_the_backup(self):
        # The helper before #880 handed backend/app/selfhost_backup.py to Python; a release has no backend/.
        checkout = self.scratch_checkout(**{"scripts/self-host.sh": (
            "app -m app.selfhost_backup \\\n", 'app -c "$(cat "$ROOT/backend/app/selfhost_backup.py")" \\\n')})
        self.assertFalse(list((self.base / "scratch checkout").glob("backend")))
        self.assert_restore_scenario_fails(
            self.run_scenarios(checkout), "Back up the running installation", "install.CommandError")

    def test_installation_with_a_file_the_release_does_not_ship_is_refused(self):
        checkout = self.scratch_checkout(**{"install.sh": (
            'cd "$directory"\n', 'mkdir -p "$directory/backend/app" && : > "$directory/backend/app/selfhost_backup.py"\ncd "$directory"\n')})
        self.assert_restore_scenario_fails(
            self.run_scenarios(checkout), "The installation holds only what a release ships",
            "install.AssertionError", "backend/app/selfhost_backup.py")

    def test_installation_with_a_file_next_to_the_data_directory_is_refused(self):
        checkout = self.scratch_checkout(**{"install.sh": (
            'cd "$directory"\n', 'mkdir -p "$directory/infra/data-shadow" && : > "$directory/infra/data-shadow/leak"\ncd "$directory"\n')})
        self.assert_restore_scenario_fails(
            self.run_scenarios(checkout), "The installation holds only what a release ships",
            "install.AssertionError", "infra/data-shadow/leak")

    def assert_restart_detects_data_loss(self, path):
        self.env["MATRIX_LOST_DATA"] = path
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.rows()[3]
        self.assertEqual(row["outcome"], "failed")
        step, = [step for step in row["steps"] if step["outcome"] == "failed"]
        self.assertEqual(step["name"], "Both bound data directories still contain their files")
        self.assertEqual(step["error"]["type"], "install.AssertionError")
        self.assertIn(path, step["error"]["message"])
        self.assert_cleaned()

    def test_restart_detects_missing_documents_before_starting_again(self):
        self.assert_restart_detects_data_loss("documents")

    def test_restart_detects_missing_postgres_before_starting_again(self):
        self.assert_restart_detects_data_loss("postgres")

    def test_failed_step_has_structured_error_status_logs_and_failure_cleanup(self):
        self.env["MATRIX_FAIL_LOGIN"] = "2"
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.rows()[3]
        self.assertEqual(row["outcome"], "failed")
        self.assertEqual(row["error"]["type"], "install.CommandError")
        self.assertTrue(any(step["outcome"] == "failed" for step in row["steps"]))
        self.assertEqual(len(row["artifacts"]), 2)
        artifacts = [(self.report / path).read_text() for path in row["artifacts"]]
        self.assertTrue(any("synthetic status" in text for text in artifacts))
        self.assertTrue(any("synthetic compose logs" in text for text in artifacts))
        self.assert_cleaned()

    def test_fresh_install_failure_skips_dependents_and_still_cleans_up(self):
        self.env["MATRIX_SETUP"] = '{"required":false}'
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["failed", "skipped", "skipped", "skipped", "skipped"])
        self.assertEqual(rows[0]["error"]["type"], "install.AssertionError")
        self.assertEqual(len(rows[0]["artifacts"]), 2)
        self.assert_cleaned()

    def test_busy_port_failure_also_stops_the_dummy_listener(self):
        self.env["MATRIX_BUSY_RUNNING"] = "1"
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.rows()[2]
        self.assertEqual(row["outcome"], "failed")
        self.assertEqual(len(row["artifacts"]), 2)
        self.assertTrue((self.base / "listener.stopped").exists())
        self.assert_cleaned()

    def test_existing_installation_is_refused_without_stopping_it(self):
        self.env["MATRIX_EXISTING"] = "1"
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1)
        self.assertIn("clean Docker context", result.stdout + result.stderr)
        self.assertFalse(any(name == "docker" and "stop" in args for name, args in self.calls()))
        self.assertEqual(list(self.base.glob("verwalino-install-*")), [])

    def test_failed_container_teardown_retains_the_config_and_bound_data_for_cleanup(self):
        self.env["MATRIX_FAIL_TEARDOWN"] = "1"
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        work, = self.base.glob("verwalino-install-*")
        installation = work / "instance"
        self.assertIn(str(work), result.stderr)
        for path in (".env.selfhost", "infra/data/postgres/PG_VERSION", "infra/data/documents/.install-matrix-probe"):
            self.assertTrue((installation / path).is_file(), path)
        last_step = self.rows()[-1]["steps"][-1]
        self.assertEqual(last_step["name"], "Remove the test installation containers")
        self.assertEqual(last_step["outcome"], "failed")


if __name__ == "__main__":
    install_interrupt_handlers()
    unittest_main()
