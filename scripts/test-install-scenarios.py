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
         "Busy port is refused", "Restart keeps data", "Restore returns to the backup",
         "Named volumes move into the data directory"]

SHIM = r'''
import hashlib, json, os, pathlib, shutil, signal, socket, subprocess, sys, tarfile, time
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
PROJECT = "com.docker.compose.project=verwalino"
NAMED = {"postgres": "verwalino_pgdata", "documents": "verwalino_documents"}
def volume_dir(volume):
    # A named volume of the fake Docker is a directory next to the state.
    return base / "volumes" / volume
def compose_layout(args):
    # "named" when the Compose file of the call keeps the database and the documents in Compose volumes.
    return "named" if "type: volume" in pathlib.Path(args[args.index("-f") + 1]).read_text() else "bind"
def storage(args, kind):
    # Where the installation of a Compose call keeps its "postgres" or "documents".
    if state.get("layout") == "named":
        return volume_dir(NAMED[kind])
    return pathlib.Path(args[args.index("-f") + 1]).parent / "data" / kind
def mounts_of(args):
    table = {}
    for index, option in enumerate(args):
        if option == "--mount":
            fields = dict(item.split("=", 1) for item in args[index + 1].split(",") if "=" in item)
            table[fields["dst"]] = volume_dir(fields["src"]) if fields["type"] == "volume" else pathlib.Path(fields["src"])
    return table
def entries(root):
    # Relative path -> (kind, content hash or link target) of everything below root.
    found = {}
    for directory, names, files in os.walk(root):
        for entry in names + files:
            path = pathlib.Path(directory) / entry
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                found[relative] = ("l", os.readlink(path))
            elif path.is_dir():
                found[relative] = ("d", None)
            else:
                found[relative] = ("f", hashlib.sha256(path.read_bytes()).hexdigest())
    return found
def host_path(table, value):
    # A path in the container as a path on the host, by the longest mount below it.
    for target in sorted(table, key=len, reverse=True):
        if value == target or value.startswith(target + "/"):
            return table[target] / value[len(target):].lstrip("/")
    return pathlib.Path(value)
def move_tool(args):
    # The self-host.sh helper, run on the host with the mounts as directories.
    table, position = mounts_of(args), args.index("-c") + 2
    action, rest = args[position], args[position + 1:]
    if action == "probe":
        # This scenario models a filesystem that keeps numeric ownership.
        host_path(table, rest[0]).mkdir(mode=0o700)
        return
    if action == "clean":
        for path in map(lambda value: host_path(table, value), rest):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
        return
    if action == "place":
        staging, root, names = host_path(table, rest[0]), host_path(table, rest[1]), rest[2:]
        for name in names:
            if (root / name).exists() and any((root / name).iterdir()):
                sys.exit("Das Zielverzeichnis ist nicht leer: " + str(root / name))
        for name in names:
            (staging / name).rename(root / name)
        staging.rmdir()
        return
    pairs = [(host_path(table, rest[index]), host_path(table, rest[index + 1])) for index in range(0, len(rest), 2)]
    if action == "copy":
        for source, target in pairs:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, symlinks=True)
        if os.environ.get("MATRIX_MOVE_CORRUPTS"):
            # A byte of a document differs, and the verification of this installer does not notice it.
            document = next(path for path in sorted(pairs[1][1].rglob("*")) if path.is_file())
            content = document.read_bytes()
            document.write_bytes(bytes([content[0] ^ 1]) + content[1:])
        if os.environ.get("MATRIX_MOVE_REMOVES_VOLUME"):
            state["volumes"].pop(NAMED["postgres"], None)
        state["moved"] = True
        save()
    elif action == "verify":
        different = []
        for source, target in pairs:
            left, right = entries(source), entries(target)
            different += sorted(set(left) ^ set(right)) + [path for path in left.keys() & right.keys() if left[path] != right[path]]
            print(len(left), sum(source.joinpath(path).stat().st_size for path, (kind, _) in left.items() if kind == "f"))
        if different and not os.environ.get("MATRIX_MOVE_CORRUPTS"):
            for path in different:
                print("Unterschied zwischen Volume und Kopie: " + path, file=sys.stderr)
            sys.exit(1)
    else:
        sys.exit("Unexpected move action")
def listing(args):
    # What the matrix reads from a mounted directory: the owners are those of the real stack (database 70, app 10001).
    # "top" lists only the entries directly below the mount, as the real program does.
    spec = next(args[index + 1] for index, option in enumerate(args) if option == "--mount")
    fields = dict(item.split("=", 1) for item in spec.split(",") if "=" in item)
    root = volume_dir(fields["src"]) if fields["type"] == "volume" else pathlib.Path(fields["src"])
    owners = {"postgres": 70, "documents": 10001}
    result = {}
    for directory, names, files in ([(str(root), [], os.listdir(root))] if args[-1] == "top" else os.walk(root)):
        for entry in names + files:
            path = pathlib.Path(directory) / entry
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            kind = "l" if path.is_symlink() else "d" if path.is_dir() else "f"
            area = root.name if root.name in owners else relative.split("/")[0]
            owner = 10001 if fields["type"] == "volume" else owners[area]
            if os.environ.get("MATRIX_MOVE_WRONG_OWNER") and state.get("moved") and area == "documents":
                owner = 0
            if os.environ.get("MATRIX_MOVE_WRONG_DATABASE_OWNER") and state.get("moved") and "/" in relative and area == "postgres":
                owner = 0
            detail = os.readlink(path) if kind == "l" else hashlib.sha256(path.read_bytes()).hexdigest() if kind == "f" else None
            result[relative] = [kind, owner, owner, info.st_mode & 0o7777, info.st_size if kind == "f" else 0, detail, info.st_mtime_ns]
    print(json.dumps(result))
def pack_archive(mount, schema, image, fingerprint):
    (mount / "documents.tar.gz").write_bytes(b"synthetic documents")
    (mount / "manifest.json").write_text(json.dumps({"format": "verwalino-selfhost", "schema_head": schema,
                                                       "app_image": image, "config_fingerprint": fingerprint}))
    with tarfile.open(mount / "archive.tar", "w") as archive:
        for member in ("db.dump", "documents.tar.gz", "manifest.json"):
            archive.add(mount / member, arcname=member, recursive=False)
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
        pack_archive(mount, *args[after + 3:after + 6])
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
    elif args[0] == "run" and "app.selfhost_backup" in args:
        # The backup of a move: the archive module on the documents volume, mounted read-only at /legacy/documents.
        after = args.index("-m") + 1
        if args[after + 1] != "pack":
            sys.exit("Unexpected archive action")
        state["packed_from"] = next(arg for arg in args if arg.startswith("type=volume,")).split(",")[1].removeprefix("src=")
        save()
        pack_archive(pathlib.Path(args[args.index("--volume") + 1].rsplit(":", 1)[0]), *args[after + 2:after + 5])
    elif args[0] == "run" and "FOWNER" in args:
        move_tool(args)
    elif args[0] == "run" and any("install-matrix-listing" in arg for arg in args):
        listing(args)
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
    elif args[0] == "volume":
        if os.environ.get("MATRIX_EXISTING"):
            print("existing-installation")
        elif args[1] == "ls":
            wanted = [args[index + 1].removeprefix("label=") for index, option in enumerate(args) if option == "--filter"]
            for held, labels in state.get("volumes", {}).items():
                if all(label in labels for label in wanted):
                    print(held)
        elif args[1] == "rm":
            for held in args[2:]:
                state.get("volumes", {}).pop(held, None)
            save()
    elif args[0] == "ps":
        if os.environ.get("MATRIX_EXISTING"):
            print("existing-installation")
        # docker ps --filter volume=NAME: the containers of the older stack that mount the volume.
        filters = [args[index + 1] for index, option in enumerate(args) if option == "--filter"]
        mounted = next((item.split("=", 1)[1] for item in filters if item.startswith("volume=")), None)
        service = next((item.split("=", 2)[2] for item in filters if item.startswith("label=com.docker.compose.service=")), None)
        for user in state.get("volume_users", {}).get(mounted, []) if state.get("legacy") else []:
            if service in (None, user) and ("--all" in args or state.get("running")):
                print(user + "-id")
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
        if ".install-matrix-probe" in args[-1]:
            data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
            (data_dir / "documents/.install-matrix-probe").write_text("matrix document")
        elif "urllib" in args[-1]:
            # The health probe of the installer.
            if not state.get("running"):
                sys.exit(1)
        else:
            # The matrix writes documents as the app user into /data/documents.
            subprocess.run([sys.executable, "-c", args[-1].replace("/data/documents", str(storage(args, "documents")))], check=True)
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
        if sql == "SELECT system_identifier FROM pg_control_system()":
            # The cluster of the named volume answers before the move; with MATRIX_MOVE_NEW_CLUSTER a new one answers after it.
            print("7449381206655031742" if os.environ.get("MATRIX_MOVE_NEW_CLUSTER") and state.get("moved") else "7449381206655031741")
        elif sql.startswith("SELECT version_num FROM"):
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
        elif sql.startswith("SELECT table_name"):
            admins = len(databases()["hausverwaltung"]["admins"])
            rows = admins - 1 if os.environ.get("MATRIX_MOVE_DROPS_ROW") and state.get("moved") else admins
            print(f"alembic_version|1\norganization|{rows}\nuser_account|{admins}")
        elif "SELECT count(*)" in sql:
            print(len(databases()["hausverwaltung"]["admins"]))
        else:
            sys.stdin.read()
            print("t")
    elif "run" in args and "bootstrap" in args:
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
        state["legacy"] = False
        if "-v" in args:
            state["recreations"] = state.get("recreations", 0) + 1
            if lost := os.environ.get("MATRIX_LOST_DATA"):
                data_dir = pathlib.Path(args[args.index("-f") + 1]).parent / "data"
                shutil.rmtree(data_dir / lost)
        save()
    elif "up" in args and args[-1] == "db":
        state["layout"] = compose_layout(args)
        state["legacy"] = state["layout"] == "named"
        if state["legacy"]:
            state.setdefault("volumes", {})[NAMED["postgres"]] = [PROJECT, "com.docker.compose.volume=pgdata"]
            state["volume_users"] = {NAMED["postgres"]: ["db"], NAMED["documents"]: ["app", "declaration-worker"]}
        state.setdefault("layouts", []).append(state["layout"])
        storage(args, "postgres").mkdir(parents=True, exist_ok=True)
        (storage(args, "postgres") / "PG_VERSION").write_text("16\n")
        if state["legacy"]:
            # initdb makes the directory of the cluster private to PostgreSQL.
            storage(args, "postgres").chmod(0o700)
        save()
    elif "up" in args and args[-1] == "app":
        state["running"] = True
        if state.get("layout") == "named":
            state["volumes"][NAMED["documents"]] = [PROJECT, "com.docker.compose.volume=documents"]
            storage(args, "documents").mkdir(parents=True, exist_ok=True)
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
                if any("install-matrix-listing" in arg for arg in args):
                    # The sixth scenario reads a volume or the data directory as a listing: read-only, as the others.
                    self.assertEqual(args[:15], ["run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                                                 "--user", "0:0", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
                                                 "--security-opt", "no-new-privileges"])
                    self.assertRegex(args[args.index("--mount") + 1], r"^(type=volume,src=verwalino_documents,dst=/data,readonly,volume-nocopy"
                                                                       r"|type=bind,src=.*/verwalino-install-[^/]+/instance/infra/data(/documents)?,dst=/data,readonly)$")
                    self.assertEqual(args[args.index("--entrypoint") + 1:args.index("--entrypoint") + 3],
                                     ["python", "ghcr.io/itskeks/verwalino@" + DIGEST])
                elif "FOWNER" in args or "app.selfhost_backup" in args:
                    # The calls of move-data: the installer's own, not the matrix's; see the sixth scenario's contract.
                    self.assertIn("--pull", args)
                    self.assertEqual(args[args.index("--pull") + 1], "never")
                    self.assertEqual(args[args.index("--network") + 1], "none")
                elif "--mount" in args:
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
                       "InstallScenarioTests.test_six_scenarios_pass_with_reporter_compatible_steps_and_cleanup"]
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

    def test_six_scenarios_pass_with_reporter_compatible_steps_and_cleanup(self):
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 6)
        for row in rows:
            self.assertTrue(row["steps"])
            self.assertTrue(all(step["outcome"] == "passed" for step in row["steps"]))
            self.assertIsNone(row["error"])
            self.assertEqual(row["artifacts"], [])
        state = json.loads((self.base / "state.json").read_text())
        # Before the restart, after it, the organization created after the backup (twice) and the first administrator;
        # then the administrator of the named-volume installation before the move, after it and after the refused second move.
        self.assertEqual(state["logins"], 8)
        self.assertEqual(state["recreations"], 1)
        calls = [args for name, args in self.calls() if name == "docker"]
        removed = next(i for i, args in enumerate(calls) if args[-2:] == ["down", "-v"])
        self.assertEqual(calls[removed - 1][-1], "stop")
        restarted = next(i for i in range(removed + 1, len(calls)) if "up" in calls[i] and calls[i][-1] == "db")
        reads = [index for index, args in enumerate(calls) if "--mount" in args and args[0] == "run"
                 and args[args.index("--mount") + 1].endswith(",readonly") and "PG_VERSION" in args[-1]]
        before, after = reads
        self.assertLess(before, removed)
        self.assertLess(removed, after)
        self.assertLess(after, restarted)
        self.assertTrue((self.base / "listener.stopped").exists())
        self.assertIn("Restart keeps data | passed", (self.report / "summary.md").read_text())
        self.assertIn("Restore returns to the backup | passed", (self.report / "summary.md").read_text())
        self.assertIn("Named volumes move into the data directory | passed", (self.report / "summary.md").read_text())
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
        # The sixth scenario adds the administrator of its own named-volume installation after the restore.
        self.assertEqual(list(admins), ["install@example.org", "named@example.org"])
        self.assertEqual(admins["install@example.org"]["user_id"], "user-1")
        self.assertNotIn("hausverwaltung_previous", json.loads((self.base / "state.json").read_text())["databases"])

    def failed_step(self, row):
        failed = [step for step in row["steps"] if step["outcome"] == "failed"]
        self.assertEqual(len(failed), 1, row["steps"])
        return failed[0]

    def assert_restore_scenario_fails(self, result, step, error_type, message=""):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 4 + ["failed", "skipped"])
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

    def docker_calls(self):
        return [args for name, args in self.calls() if name == "docker"]

    def test_named_volume_move_runs_on_the_volumes_of_the_older_layout_and_removes_only_its_own_volumes(self):
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = json.loads((self.base / "state.json").read_text())
        calls = self.docker_calls()
        # The older stack ran on Compose volumes; before and after it the installation kept its data in the directory.
        self.assertEqual(state["layouts"][-3:], ["named", "bind", "bind"])
        self.assertEqual(state["packed_from"], "verwalino_documents")
        by_index = lambda predicate: [index for index, args in enumerate(calls) if predicate(args)]
        tool = lambda action: by_index(lambda args: "FOWNER" in args and args[args.index("-c") + 2] == action)
        pack, = by_index(lambda args: args[0] == "run" and "app.selfhost_backup" in args)
        copy, = tool("copy")
        verify, = tool("verify")
        place, = tool("place")
        self.assertEqual(tool("clean"), [])
        stop_database = [index for index in by_index(lambda args: args[-2:] == ["stop", "db"]) if index > pack]
        self.assertTrue(stop_database and pack < stop_database[0] < copy < verify < place,
                        (pack, stop_database, copy, verify, place))
        # Both volumes are read-only for the copy and the backup.
        for index in (pack, copy, verify):
            mounts = [args for args in [calls[index][i + 1] for i, option in enumerate(calls[index]) if option == "--mount"]
                      if args.startswith("type=volume")]
            self.assertTrue(mounts and all(mount.endswith(",readonly,volume-nocopy") for mount in mounts), mounts)
        # The data directory is listed in three ways: the documents, the top level of the directory, and the whole
        # directory. A running instance never has postgres/ walked (its files vanish under WAL recycling): the whole
        # directory is listed only after the instance was stopped again, before and after the refused second move.
        data_listings = by_index(lambda args: any("install-matrix-listing" in arg for arg in args)
                                 and args[args.index("--mount") + 1].startswith("type=bind"))
        whole = [index for index in data_listings if calls[index][-1] == "/data" and
                 not calls[index][calls[index].index("--mount") + 1].split(",")[1].endswith("/documents")]
        stopped = [index for index in by_index(lambda args: args[-1] == "stop") if index > place]
        self.assertEqual(len(whole), 3)
        self.assertTrue(stopped and whole[0] > stopped[0], (stopped, whole))
        self.assertTrue(all(calls[index][-1] == "top" or calls[index][calls[index].index("--mount") + 1].split(",")[1].endswith("/documents")
                            for index in data_listings if index < whole[0]))
        # The refused second move touches nothing: between the two listings of the data directory there is no call.
        self.assertEqual(whole[-1] - whole[-2], 1)
        self.assertEqual(len(tool("copy")), 1)
        self.assertEqual(len(tool("place")), 1)
        # The installer never removes the volumes; the scenario does, once, with exactly its own two names.
        removed = by_index(lambda args: args[:2] == ["volume", "rm"])
        self.assertEqual([calls[index] for index in removed], [["volume", "rm", "verwalino_pgdata", "verwalino_documents"]])
        self.assertGreater(removed[0], verify)
        self.assertEqual(state.get("volumes"), {})

    def assert_move_scenario_fails(self, result, step, message):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 5 + ["failed"])
        self.assertEqual(self.failed_step(rows[5])["name"], step)
        self.assertEqual(rows[5]["error"]["type"], "install.AssertionError")
        self.assertIn(message, rows[5]["error"]["message"])
        self.assertEqual(len(rows[5]["artifacts"]), 2)
        self.assert_cleaned()
        # Whatever happened, the scenario's own volumes are gone for the next run.
        self.assertEqual(json.loads((self.base / "state.json").read_text()).get("volumes"), {})

    def test_move_that_changes_a_document_fails_the_scenario(self):
        self.env["MATRIX_MOVE_CORRUPTS"] = "1"
        self.assert_move_scenario_fails(
            self.run_scenarios(), "Row counts and document checksums are unchanged and the documents belong to 10001",
            "Every document must have the same SHA-256 after the move as before.")

    def test_move_that_loses_a_row_fails_the_scenario(self):
        self.env["MATRIX_MOVE_DROPS_ROW"] = "1"
        self.assert_move_scenario_fails(
            self.run_scenarios(), "Row counts and document checksums are unchanged and the documents belong to 10001",
            "Every table must hold as many rows after the move as before.")

    def test_move_that_leaves_documents_with_the_wrong_owner_fails_the_scenario(self):
        self.env["MATRIX_MOVE_WRONG_OWNER"] = "1"
        self.assert_move_scenario_fails(
            self.run_scenarios(), "Row counts and document checksums are unchanged and the documents belong to 10001",
            "Everything in documents/ must belong to 10001:10001 after the move.")

    def test_move_that_leaves_the_database_files_with_the_wrong_owner_fails_the_scenario(self):
        self.env["MATRIX_MOVE_WRONG_DATABASE_OWNER"] = "1"
        self.assert_move_scenario_fails(
            self.run_scenarios(), "Everything in postgres/ belongs to 70", "Everything in postgres/ must belong to 70:70 after the move.")

    def test_move_that_starts_another_database_fails_the_scenario_at_the_move(self):
        # The installer's own final check: the cluster that answers after the start is not the one that was moved.
        self.env["MATRIX_MOVE_NEW_CLUSTER"] = "1"
        result = self.run_scenarios()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.rows()
        self.assertEqual([row["outcome"] for row in rows], ["passed"] * 5 + ["failed"])
        self.assertEqual(self.failed_step(rows[5])["name"], "Move the data into the data directory")
        # The matrix never copies installer output into its report: the move ends with a failed command.
        self.assertEqual(rows[5]["error"]["type"], "install.CommandError")
        self.assert_cleaned()

    def test_move_that_takes_a_volume_with_it_fails_the_scenario(self):
        self.env["MATRIX_MOVE_REMOVES_VOLUME"] = "1"
        self.assert_move_scenario_fails(
            self.run_scenarios(), "Both named volumes still exist", "Both named volumes must still exist after the move.")

    def test_installer_that_does_not_refuse_a_second_move_fails_the_scenario(self):
        checkout = self.scratch_checkout(**{"scripts/self-host.sh": (
            '    data_subdirectory_empty "$directory" postgres && data_subdirectory_empty "$directory" documents ||\n',
            '    true ||\n')})
        self.assert_move_scenario_fails(
            self.run_scenarios(checkout), "A second move-data is refused and changes nothing",
            "A second move-data must refuse a data directory that holds data.")

    def test_named_volume_layout_is_derived_from_the_installed_compose_file(self):
        source = (ROOT / "scripts/install-scenarios.sh").read_text().split("<<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
        tree = ast.parse(source)
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "named_volume_layout")
        namespace = {"re": __import__("re"), "require": lambda condition, message: self.assertTrue(condition, message)}
        exec(compile(ast.Module([function], []), "install-scenarios.sh", "exec"), namespace)
        compose = (ROOT / "infra/docker-compose.yml").read_text()
        layout = namespace["named_volume_layout"](compose)
        # The database and the documents of the three services that mount them move to Compose volumes, nothing else changes.
        self.assertNotIn("VERWALINO_DATA_DIR", layout)
        self.assertEqual(layout.count("source: documents"), 3)
        self.assertEqual(layout.count("source: pgdata"), 1)
        self.assertIn("\nvolumes:\n  pgdata:\n  documents:\n  caddy_data:\n  caddy_config:\n", layout)
        self.assertEqual(layout.count("read_only: true"), compose.count("read_only: true"))
        self.assertIn("source: ${HV_CLAMAV_DATABASE_DIR:-./clamav}", layout)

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
        self.assertEqual([row["outcome"] for row in rows], ["failed"] + ["skipped"] * 5)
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
