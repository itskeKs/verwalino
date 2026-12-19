"""Portable installer contracts; Docker is faked and no containers are started.

Run in backend/ with uv run python ../scripts/test-self-host.py.
"""
import ast
import contextlib
import hashlib
import errno
import io
import json
import os
import shlex
import shutil
import re
import runpy
import socket
import stat
import subprocess
import sys
import tempfile
import tarfile
import time
import unittest
from pathlib import Path

import yaml

from installer_test_process import RELEASE_ASSETS, install_interrupt_handlers, managed_process, output_guard_violations, run, unittest_main

ROOT = Path(__file__).resolve().parents[1]
RELEASE_TARGET = runpy.run_path(str(ROOT / "backend/app/deployment.py"))["TARGET"]
SECRETS = ("MIGRATOR_PASSWORD", "APP_RW_PASSWORD", "APP_WORKER_PASSWORD", "APP_REVIEW_PASSWORD", "SESSION_SECRET")
if __name__ == "__main__":
    install_interrupt_handlers()

PATH_BASH = shutil.which("bash")
PATH_BASH_VERSION = run([PATH_BASH, "--version"], text=True, capture_output=True, check=True).stdout.splitlines()[0]
MAC_BASH_VERSION = (run(["/bin/bash", "--version"], text=True, capture_output=True, check=True).stdout.splitlines()[0]
                    if Path("/bin/bash").exists() else "unavailable")
SMTP = {
    "HV_SMTP_HOST": "smtp.example.invalid", "HV_SMTP_PORT": "465",
    "HV_SMTP_FROM": "verwaltung@example.invalid", "HV_SMTP_SECURITY": "tls",
    "HV_SMTP_USERNAME": "smtp-user", "HV_SMTP_PASSWORD": "synthetic pa'ss#=word`touch marker`",
    "HV_SMTP_TIMEOUT_SECONDS": "30",
}
SMTP_DEFAULTS = {key: "" for key in SMTP} | {
    "HV_SMTP_PORT": "587", "HV_SMTP_SECURITY": "starttls", "HV_SMTP_TIMEOUT_SECONDS": "15",
}
LEGACY_VOLUME_LOOKUPS = [
    ["volume", "ls", "--quiet", "--filter", "label=com.docker.compose.project=verwalino",
     "--filter", f"label=com.docker.compose.volume={kind}"]
    for kind in ("pgdata", "documents")
]
with socket.socket() as port_probe:
    port_probe.bind(("127.0.0.1", 0))
    TEST_PORT = str(port_probe.getsockname()[1])


def fake_network(name, *subnets, compose=None, labels=None):
    """One entry of FAKE_NETWORKS; compose names the network of the installation's own Compose project."""
    own = {"com.docker.compose.project": "verwalino", "com.docker.compose.network": compose} if compose else {}
    return {"name": name, "subnets": list(subnets), "labels": own | (labels or {})}


def build_release_assets(destination):
    """Assemble the release payload with the release script, as the signing job does."""
    run(["bash", str(ROOT / "scripts/build-release-bundle.sh"), str(destination)],
        env=dict(os.environ, DIGEST="sha256:" + "a" * 64), check=True, capture_output=True, text=True, timeout=30)
    shipped = {line.split("  ", 1)[1] for line in (destination / "SHA256SUMS").read_text().splitlines()}
    if shipped != set(RELEASE_ASSETS):
        raise AssertionError(f"RELEASE_ASSETS does not match the release payload: {sorted(shipped ^ set(RELEASE_ASSETS))}")


# The options between `run` and the service name in the one compose call that runs the archive module.
ARCHIVE_RUN_SWITCHES = {"--rm", "--no-deps", "-T"}
ARCHIVE_RUN_VALUES = {"--user", "--cap-add", "--entrypoint", "--env", "--volume"}


def archive_run_options(options):
    """Split them into sorted switches and flag values; an option not listed above fails the test."""
    switches, values = [], {}
    pending = iter(options)
    for option in pending:
        if option in ARCHIVE_RUN_SWITCHES:
            switches.append(option)
        elif option in ARCHIVE_RUN_VALUES:
            values.setdefault(option, []).append(next(pending))
        else:
            raise AssertionError(f"unexpected option of the archive helper run: {option}")
    return sorted(switches), values


class FormatIsolationTests(unittest.TestCase):
    def test_format_target_excludes_the_regular_database_fixture_tree(self):
        result = run(['make', '-n', 'test-selfhost-format'], cwd=ROOT,
                     check=True, capture_output=True, text=True)
        command = result.stdout.split('pytest ', 1)[1]
        self.assertIn('--noconftest', command)
        self.assertIn('tests/test_selfhost_backup_format.py', command)
        self.assertNotIn('tests/test_reserve_ledger.py', command)

    def test_format_mode_rejects_a_regular_test_session_before_fixtures(self):
        result = run([
            '/bin/bash', '-c', '. ./scripts/test-env.sh; export VERWALINO_FORMAT_TEST=1; '
            'cd backend; exec "$@"', 'format-session-guard', sys.executable, '-m', 'pytest',
            '--collect-only', '-q', 'tests/test_selfhost_backup_format.py',
        ], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertIn('Format rehearsal requires --noconftest', result.stderr)


class SelfHostTests(unittest.TestCase):
    bash = PATH_BASH

    def test_self_host_output_uses_german(self):
        # move_tool_source holds the embedded Python source of the copy tool, not printed text.
        excluded_functions = {"move_tool_source"}
        source = ROOT / "scripts/self-host.sh"
        offenders = output_guard_violations(
            source, ROOT / "scripts/self-host-output-approved.txt", excluded_functions=excluded_functions,
        )
        self.assertFalse(offenders, "\n".join(offenders))

    def test_first_time_help_and_refusals_use_german(self):
        help_result = self.run_script("help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Aufruf: bash scripts/self-host.sh COMMAND", help_result.stdout)
        self.assertIn("[--https DOMAIN] [--port PORT]", help_result.stdout)
        for args, message in (
            (("init", "--port", "80"), "Der Port muss zwischen 1024 und 65535 liegen."),
            (("status",), "Führen Sie zuerst „init“ aus."),
        ):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
        self.init()
        result = self.run_script("admin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Geben Sie für „admin“ die Optionen --org und --email an.", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_help_points_to_the_documented_unlock_command(self):
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("admin_cli unlock", result.stdout)
        self.assertNotIn("unlock SQL", result.stdout)

    def test_session_maximum_age_key_is_described_in_the_help_the_guide_and_the_example(self):
        """Issue #1231: the key an operator raises, its default and its ceiling are stated where deployments are
        configured. Default and ceiling are read from config.py, so a change there fails here until the texts follow."""
        key = "HV_SESSION_MAX_AGE_SECONDS"
        config = ast.parse((ROOT / "backend/app/core/config.py").read_text())
        default = next(node.value.args[0].value for node in ast.walk(config)
                       if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == key.removeprefix("HV_").lower())
        ceiling_node = next(node.value for node in config.body if isinstance(node, ast.Assign)
                            and [target.id for target in node.targets] == ["SESSION_MAX_AGE_CEILING_SECONDS"])
        ceiling = eval(compile(ast.Expression(ceiling_node), "config.py", "eval"), {"__builtins__": {}})
        self.assertEqual((default, ceiling), (7200, 30 * 24 * 3600))

        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        help_lines = [line for line in result.stdout.splitlines() if line.startswith(key)]
        guide = (ROOT / "DEPLOY.md").read_text().partition("\n## Session lifetime\n")[2].split("\n## ", 1)[0]
        guide_rows = [line for line in guide.splitlines() if line.startswith(f"| `{key}` |")]
        example = (ROOT / ".env.example").read_text().splitlines()
        example_lines = [line for line in example if line.startswith(key + "=")]
        self.assertEqual((len(help_lines), len(guide_rows), example_lines), (1, 1, [f"{key}={default}"]))
        comment = []
        for line in reversed(example[:example.index(example_lines[0])]):
            if not line.startswith("#"):
                break
            comment.append(line)
        for where, text in (("help", help_lines[0]), ("guide", guide_rows[0]), ("example", "\n".join(comment))):
            with self.subTest(where=where):
                self.assertIn(str(ceiling), text)
                self.assertIn("30 Tage" if where == "help" else "30 days", text)
        for where, text in (("help", help_lines[0]), ("guide", guide_rows[0])):
            with self.subTest(where=where):
                self.assertIn(str(default), text)

    def test_login_guidance_documents_implemented_signup_controls(self):
        for name in ("DEPLOY.md", "docs/architecture.md", "docs/feature-status.md"):
            with self.subTest(document=name):
                content = (ROOT / name).read_text()
                self.assertIn("honeypot", content)
                self.assertIn("signup", content)
        section = (ROOT / "DEPLOY.md").read_text().split("## Login lockout and proxy trust\n", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("Signup throttling arrives with #19.", section)
        for scope in ("signup", "signup_resend", "signup_confirm"):
            self.assertIn(f"`{scope}`", section)

    def test_login_guidance_explains_throttle_downgrade_refusal(self):
        section = (ROOT / "DEPLOY.md").read_text().split("## Login lockout and proxy trust\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`downgrade()` of 0142 refuses while rows exist", section)
        self.assertIn("delete the `auth_throttle` rows first", section)

    @classmethod
    def setUpClass(cls):
        release = tempfile.TemporaryDirectory()
        cls.addClassCleanup(release.cleanup)
        cls.release = Path(release.name) / "release-assets"
        build_release_assets(cls.release)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        # The installation holds exactly the files a release ships, where install.sh puts them.
        self.root = self.base / "installation"
        for asset, name in RELEASE_ASSETS.items():
            destination = self.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.release / asset, destination)
        self.config = self.base / ".env.selfhost"
        self.log = self.base / "docker.jsonl"
        binary = self.base / "bin"
        binary.mkdir()
        docker = binary / "docker"
        docker.write_text('''#!/usr/bin/env python3
import hashlib, json, os, signal, stat, subprocess, sys
def config_image(path):
    if not os.path.isfile(path): return None
    with open(path) as config:
        return next(line.strip().split("=", 1)[1] for line in config if line.startswith("VERWALINO_IMAGE="))
env_file = sys.argv[sys.argv.index("--env-file") + 1] if "--env-file" in sys.argv else os.environ["VERWALINO_CONFIG"]
archive_digest = None
if "verify" in sys.argv and "--volume" in sys.argv:
    with open(sys.argv[sys.argv.index("--volume") + 1].rsplit(":", 1)[0] + "/archive.tar", "rb") as archive:
        archive_digest = hashlib.sha256(archive.read()).hexdigest()
if "--volume" in sys.argv:
    mount = sys.argv[sys.argv.index("--volume") + 1].rsplit(":", 1)[0]
    if not os.path.isabs(mount) or not os.path.isdir(mount):
        sys.exit("Invalid fake Docker bind source: " + repr(mount))
# Like Compose interpolation: the caller's environment wins, --env-file fills the rest.
if os.path.isfile(env_file):
    with open(env_file) as config:
        for line in config:
            key, _, value = line.rstrip("\\n").partition("=")
            if key.startswith("HV_SMTP_") or key == "VERWALINO_DATA_DIR": os.environ.setdefault(key, value)
smtp_password = os.environ.get("HV_SMTP_PASSWORD", "")
data_root = os.environ.get("VERWALINO_DATA_DIR") or os.environ["FAKE_CHECKOUT"] + "/infra/data"
def data_entries():
    # How many entries each bound data directory holds at the moment of the call (None: missing or unreadable).
    counts = {}
    for name in ("postgres", "documents"):
        path = data_root + "/" + name
        counts[name] = len(os.listdir(path)) if os.path.isdir(path) and os.access(path, os.R_OK) else None
    return counts
def mount_table(argv):
    # Container path -> host path of every --volume SRC:DST[:MODE] and --mount type=...,src=...,dst=... option.
    volume_dirs = json.loads(os.environ.get("FAKE_VOLUME_DIRS", "{}"))
    table = {}
    for index, option in enumerate(argv[:-1]):
        if option == "--volume":
            source, target = argv[index + 1].split(":")[:2]
            table[target] = volume_dirs.get(source, source)
        elif option == "--mount":
            fields = dict(item.split("=", 1) for item in argv[index + 1].split(",") if "=" in item)
            if fields["type"] == "bind":
                if not os.path.isdir(fields["src"]): sys.exit("docker: bind source path does not exist: " + fields["src"])
                table[fields["dst"]] = fields["src"]
            else:
                # Docker creates a missing named volume on the first mount; the installer must never cause that.
                if fields["src"] not in volume_dirs: sys.exit("docker: this would create the volume " + fields["src"])
                table[fields["dst"]] = volume_dirs[fields["src"]]
    return table
def host_path(table, value):
    for target in sorted(table, key=len, reverse=True):
        if value == target or value.startswith(target + "/"):
            return table[target] + value[len(target):]
    return value
with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
    log.write(json.dumps({"args": sys.argv[1:], "image": os.environ.get("VERWALINO_IMAGE"), "secure": os.environ.get("VERWALINO_COOKIE_SECURE"), "hosts": os.environ.get("VERWALINO_ALLOWED_HOSTS"), "public_host": os.environ.get("VERWALINO_PUBLIC_HOST"), "profiles": os.environ.get("COMPOSE_PROFILES"), "caller_secret_used": os.environ.get("MIGRATOR_PASSWORD") == "attacker", "config_image": config_image(os.environ["VERWALINO_CONFIG"]), "env_image": config_image(env_file), "env_mode": stat.S_IMODE(os.stat(env_file).st_mode) if os.path.exists(env_file) else None, "locked": os.path.isdir(os.environ["VERWALINO_CONFIG"] + ".lock"), "archive_digest": archive_digest,
                         "cookie_name": os.environ.get("VERWALINO_COOKIE_NAME"),
                         "smtp": {key: value for key, value in os.environ.items() if key.startswith("HV_SMTP_") and key != "HV_SMTP_PASSWORD"},
                         "smtp_password_matches": smtp_password == os.environ.get("FAKE_SMTP_PASSWORD", ""),
                         "data_dir": os.environ.get("VERWALINO_DATA_DIR"),
                         "bound": {name: os.path.isdir(data_root + "/" + name) for name in ("postgres", "documents")},
                         "data_entries": data_entries()}) + "\\n")
signal_stage = os.environ.get("FAKE_INTERRUPT_STAGE")
signal_matches = (signal_stage == "stop" and "stop" in sys.argv) or (signal_stage == "writers" and "ps" in sys.argv and "--quiet" in sys.argv)
if signal_matches and not os.path.exists(os.environ["FAKE_INTERRUPT_SENT"]):
    import signal
    with open(os.environ["FAKE_INTERRUPT_SENT"], "w") as sent: sent.write("1")
    interrupted = getattr(signal, os.environ.get("FAKE_INTERRUPT_SIGNAL", "SIGINT"))
    signal.signal(interrupted, signal.SIG_IGN)
    os.killpg(os.getpgrp(), interrupted)
    sys.exit(128 + interrupted)
with open(os.environ["FAKE_CONTAINERS"]) as state:
    containers = json.load(state)
if "stop" in sys.argv:
    for service in sys.argv[sys.argv.index("stop") + 1:] or ("app", "db", "caddy", "migrate", "bootstrap"):
        containers[service] = "exited||" + service + "-id"
if "start" in sys.argv:
    for service in sys.argv[sys.argv.index("start") + 1:]:
        containers[service] = "running|healthy|" + service + "-id"
if "up" in sys.argv:
    for service in ("app", "db", "caddy", "declaration-worker"):
        if service in sys.argv: containers[service] = "running|healthy|" + service + "-id"
    if "db" in sys.argv and os.environ.get("FAKE_DB_UP_MARKER"):
        # The database container of the start: from here on FAKE_SYSTEM_IDENTIFIER_AFTER_START is the cluster that answers.
        open(os.environ["FAKE_DB_UP_MARKER"], "w").close()
    if os.environ.get("FAKE_CREATE_BOUND_DATA"):
        from pathlib import Path
        data_dir = Path(os.environ.get("VERWALINO_DATA_DIR") or Path(os.environ["FAKE_CHECKOUT"]) / "infra/data")
        for service, path, contents in [("db", "postgres/PG_VERSION", b"16"),
                                        ("app", "documents/original.pdf", b"synthetic original")]:
            if service in sys.argv:
                target = data_dir / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(contents)
if "run" in sys.argv and sys.argv[-1] == "migrate":
    for service in os.environ.get("FAKE_LINGERING_WRITERS", "").split():
        containers[service] = "running||" + service + "-id"
if "stop" in sys.argv or "start" in sys.argv or "up" in sys.argv or ("run" in sys.argv and sys.argv[-1] == "migrate"):
    with open(os.environ["FAKE_CONTAINERS"], "w") as state:
        json.dump(containers, state)
if "psql" in sys.argv and containers.get("db", "running").split("|", 1)[0] != "running":
    sys.exit(17)
tags_path = os.environ["FAKE_IMAGE_TAGS"]
with open(tags_path) as state:
    tags = json.load(state)
if sys.argv[1:3] == ["image", "tag"]: tags.append(sys.argv[-1])
if "build" in sys.argv: tags.append(os.environ["VERWALINO_IMAGE"])
if sys.argv[1:3] == ["image", "rm"]:
    if os.environ.get("FAKE_IMAGE_IN_USE") in sys.argv[3:]: sys.exit(17)
    tags = [tag for tag in tags if tag not in sys.argv[3:]]
if sys.argv[1:3] in (["image", "tag"], ["image", "rm"]) or "build" in sys.argv:
    with open(tags_path, "w") as state:
        json.dump(tags, state)
if sys.argv[1:3] == ["image", "ls"]:
    print("\\n".join(tags))
    sys.exit(0)
if "run" in sys.argv and sys.argv[-1] == "migrate":
    print("Preparing migration on stdout", flush=True)
    print("INFO [alembic.runtime.migration] Running upgrade 0138 -> 0139", file=sys.stderr, flush=True)
    print("Final migration detail\\x00\\n", flush=True)
failure = os.environ.get("FAKE_DOCKER_FAIL")
image_matches = os.environ.get("FAKE_FAIL_IMAGE", os.environ.get("VERWALINO_IMAGE")) == os.environ.get("VERWALINO_IMAGE")
if (failure and image_matches and ((failure in sys.argv and (failure != "migrate" or "run" in sys.argv)) or (failure == "app-ready" and "up" in sys.argv and sys.argv[-1] == "app") or (failure == "health" and "exec" in sys.argv and "app" in sys.argv))) or os.environ.get("FAKE_ROLLBACK_FAIL") in sys.argv:
    if os.environ.get("FAKE_DIRTY_SCHEMA") and "migrate" in sys.argv and "run" in sys.argv:
        with open(os.environ["FAKE_SCHEMA_STATE"], "w") as schema:
            schema.write(os.environ["FAKE_DIRTY_SCHEMA"])
    sys.exit(17)
if sys.argv[1:3] == ["image", "inspect"] and "--format" in sys.argv:
    print("sha256:" + "c" * 64)
    sys.exit(0)
if sys.argv[1:3] == ["volume", "ls"]:
    labels = [arg.removeprefix("label=") for arg in sys.argv[3:] if arg.startswith("label=")]
    for volume in json.loads(os.environ.get("FAKE_VOLUMES", "[]")):
        if all(label in volume["labels"] for label in labels):
            print(volume["name"])
    sys.exit(0)
if sys.argv[1] == "ps":
    # docker ps --filter volume=NAME [--filter label=com.docker.compose.service=SERVICE] [--all] --quiet. FAKE_VOLUME_USERS
    # names, per volume, the services of the project that mount it ("other:NAME" is a container of someone else).
    users = json.loads(os.environ.get("FAKE_VOLUME_USERS", "{}"))
    filters = [sys.argv[i + 1] for i, option in enumerate(sys.argv) if option == "--filter"]
    volume = next((item.split("=", 1)[1] for item in filters if item.startswith("volume=")), None)
    service_filter = next((item.split("=", 2)[2] for item in filters if item.startswith("label=com.docker.compose.service=")), None)
    project_only = "label=com.docker.compose.project=verwalino" in filters
    for user in users.get(volume, []):
        service = None if user.startswith("other:") else user
        if project_only and service is None:
            continue
        state = containers.get(service, "running||").split("|", 1)[0] if service else "running"
        if service_filter is not None and service != service_filter:
            continue
        if state == "running" or "--all" in sys.argv:
            print(user + "-id")
    sys.exit(0)
if sys.argv[1] == "run" and "--mount" in sys.argv and "-c" in sys.argv:
    # The move tool: the program of -c runs on the host with the container paths mapped to the mounted directories.
    table = mount_table(sys.argv)
    position = sys.argv.index("-c")
    if os.environ.get("FAKE_COPY_SIGNAL"):
        signal.signal(getattr(signal, os.environ["FAKE_COPY_SIGNAL"]), signal.SIG_IGN)
    wrapper = """import atexit, json, os, shutil, signal, stat, sys
owners_path = os.environ['FAKE_OWNERS']
def owners():
    if os.path.exists(owners_path):
        with open(owners_path) as stream:
            return json.load(stream)
    return {}
def key(path):
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
real_lstat = os.lstat
def lstat(path, *args, **kwargs):
    # A root-owned file system for the program: the ownership it sets is kept in a file and shown by lstat.
    info = real_lstat(path, *args, **kwargs)
    owner = owners().get(key(path))
    if owner is None:
        return info
    values = list(tuple(info))
    values[4], values[5] = owner
    extra = {name: getattr(info, name) for name in dir(info) if name.startswith('st_') and not isinstance(getattr(info, name), type(None))}
    return os.stat_result(tuple(values), extra)
def lchown(path, uid, gid):
    behavior = os.environ.get('FAKE_COPY_SKIP_CHOWN')
    if sys.argv[1] == 'probe':
        info = os.lstat(path)
        assert uid != info.st_uid and gid != info.st_gid, 'the probe must change both IDs'
        if behavior == 'probe-error':
            raise PermissionError(1, 'Operation not permitted')
    if behavior == 'all' or (behavior == '1' and sys.argv[1] == 'copy'):
        return
    table = owners()
    table[key(path)] = [uid, gid]
    with open(owners_path, 'w') as stream:
        json.dump(table, stream)
os.lstat, os.lchown = lstat, lchown
copied = []
real_copyfile = shutil.copyfile
def copyfile(source, destination, **kwargs):
    limit = os.environ.get('FAKE_COPY_FAIL_AFTER')
    if limit is not None and len(copied) >= int(limit) and sys.argv[1] == 'copy':
        if os.environ.get('FAKE_COPY_KILL_SCRIPT'):
            # The installer dies at once, like a power loss: no trap, no cleanup. The copy tool dies with it.
            os.kill(int(os.environ['FAKE_SCRIPT_PID']), signal.SIGKILL)
            os._exit(137)
        name = os.environ.get('FAKE_COPY_SIGNAL')
        if name and not os.path.exists(os.environ['FAKE_INTERRUPT_SENT']):
            open(os.environ['FAKE_INTERRUPT_SENT'], 'w').close()
            os.killpg(os.getpgrp(), getattr(signal, name))
            sys.exit(128 + getattr(signal, name))
        raise OSError(28, 'No space left on device')
    copied.append(destination)
    return real_copyfile(source, destination, **kwargs)
shutil.copyfile = copyfile
real_rename = os.rename
renamed = []
def rename(source, destination, **kwargs):
    # The ownership table follows the entry: it is keyed by path, a rename moves the directory and what is below it.
    old, new = key(source), key(destination)
    real_rename(source, destination, **kwargs)
    table, moved = owners(), {}
    for name, owner in table.items():
        if name == old or name.startswith(old + os.sep):
            moved[new + name[len(old):]] = owner
        elif name != new and not name.startswith(new + os.sep):
            moved[name] = owner
    with open(owners_path, 'w') as stream:
        json.dump(moved, stream)
    renamed.append(destination)
    if os.environ.get('FAKE_PLACE_KILL_AFTER_FIRST') and sys.argv[1] == 'place' and len(renamed) == 1:
        os.kill(int(os.environ['FAKE_SCRIPT_PID']), signal.SIGKILL)
        os._exit(137)
os.rename = rename
if sys.argv[2] == 'place' and os.environ.get('FAKE_FILL_TARGET'):
    # Something appears in a target directory between the verification and the placement (argv still holds the program).
    with open(os.path.join(sys.argv[4], os.environ['FAKE_FILL_TARGET'], 'appeared-later'), 'w') as stream:
        stream.write('x')
def corrupt():
    # A property of one file differs after the copy.
    part, _, difference = os.environ.get('FAKE_COPY_CORRUPT', '').partition('-')
    if part and sys.argv[1] == 'copy':
        root = sys.argv[3 if part == 'postgres' else 5]
        for directory, names, files in os.walk(root):
            for name in sorted(files):
                path = os.path.join(directory, name)
                if not os.path.islink(path) and os.path.getsize(path):
                    if difference == 'mode':
                        os.chmod(path, stat.S_IMODE(os.stat(path).st_mode) ^ 0o100)
                    elif difference == 'size':
                        with open(path, 'ab') as stream:
                            stream.write(b'x')
                    else:
                        with open(path, 'r+b') as stream:
                            first = stream.read(1)
                            stream.seek(0)
                            stream.write(bytes([first[0] ^ 1]))
                    return
atexit.register(corrupt)
exec(compile(sys.argv.pop(1), '<move-tool>', 'exec'))"""
    sys.exit(subprocess.call([sys.executable, "-c", wrapper, sys.argv[position + 1], *[host_path(table, arg) for arg in sys.argv[position + 2:]]],
                             env=dict(os.environ, FAKE_SCRIPT_PID=str(os.getppid()))))
if sys.argv[1] == "info":
    if "-f" in sys.argv:
        print(os.environ.get("FAKE_DOCKER_ROOT", "/docker-data") if "DockerRootDir" in sys.argv[-1]
              else os.environ.get("FAKE_DOCKER_VERSION", "27.1.0"))
    sys.exit(0)
if sys.argv[1:3] == ["compose", "version"]:
    print(os.environ.get("FAKE_COMPOSE_VERSION", "2.24.0"))
    sys.exit(0)
if sys.argv[1] == "inspect":
    print(os.environ.get("FAKE_OWNER", os.environ["FAKE_CHECKOUT"] + "/infra/docker-compose.yml"))
    sys.exit(0)
if sys.argv[1] == "network":
    # FAKE_NETWORKS is the host's list of {name, subnets, labels}; a host with Docker's defaults when unset.
    networks = json.loads(os.environ["FAKE_NETWORKS"]) if "FAKE_NETWORKS" in os.environ else [
        {"name": "bridge", "subnets": ["172.17.0.0/16"]}, {"name": "host"}, {"name": "none"}]
    if sys.argv[2:4] == ["ls", "-q"]:
        if os.environ.get("FAKE_NETWORK_FAIL") == "ls": sys.exit(1)
        for index in range(len(networks)): print("net%d" % index)
        sys.exit(0)
    if sys.argv[2:4] == ["inspect", "--format"]:
        if os.environ.get("FAKE_NETWORK_FAIL") == "inspect": sys.exit(1)
        # Render only the fields the installer may read; any other template action is a test error.
        for identifier in sys.argv[5:]:
            network = networks[int(identifier[3:])]
            line = sys.argv[4].replace('{{range .IPAM.Config}}{{.Subnet}} {{end}}',
                                       "".join(subnet + " " for subnet in network.get("subnets", [])))
            for key in ("com.docker.compose.project", "com.docker.compose.network"):
                line = line.replace('{{index .Labels "' + key + '"}}', network.get("labels", {}).get(key, ""))
            line = line.replace("{{.Name}}", network["name"])
            if "{{" in line: sys.exit("Unsupported fake network template: " + sys.argv[4])
            print(line)
        sys.exit(0)
    sys.exit("Unsupported fake docker network call: " + " ".join(sys.argv[1:]))
if "ps" in sys.argv and "--format" in sys.argv and sys.argv[-1] == "json":
    print(json.dumps([{"Service": "app", "State": "running", "Health": "healthy", "Name": os.environ["SESSION_SECRET"]}]))
    sys.exit(0)
if "ps" in sys.argv and "--format" in sys.argv:
    service = sys.argv[-1]
    print(os.environ.get("FAKE_CONTAINER_" + service.upper(),
                         containers.get(service, "running|" + ("" if service == "caddy" else "healthy") + "|" + service + "-id")))
    sys.exit(0)
if "port" in sys.argv:
    port = os.environ.get("VERWALINO_PORT", "18080") if sys.argv[-2] == "app" else sys.argv[-1]
    print(os.environ.get("FAKE_PUBLISHED", "127.0.0.1:" + port))
    sys.exit(0)
if "find" in sys.argv and "caddy" in sys.argv:
    print(os.environ.get("FAKE_CERTIFICATE", "/data/caddy/certificates/acme/verwaltung.example.org/verwaltung.example.org.crt"))
    sys.exit(0)
if "ps" in sys.argv and sys.argv[-1] == "inbox-worker" and "--status" not in sys.argv:
    print(os.environ.get("FAKE_INBOX_CONTAINER", ""))
if "logs" in sys.argv:
    secrets = " ".join(os.environ[key] for key in ("MIGRATOR_PASSWORD", "APP_RW_PASSWORD", "APP_WORKER_PASSWORD", "APP_REVIEW_PASSWORD", "SESSION_SECRET"))
    secrets += " " + os.environ.get("HV_SMTP_PASSWORD", "")
    print("2026-10-30 12:00:00,123 ERROR app.test request_id=installer-failure-123 RuntimeError: " + secrets)
if ("up" in sys.argv and sys.argv[-1] == "app") or "app.diagnostics" in sys.argv:
    # Validate the app's settings parser too, without connecting to any service.
    import yaml
    with open(os.environ["FAKE_CHECKOUT"] + "/infra/docker-compose.yml") as compose_file:
        environment = yaml.safe_load(compose_file)["services"]["app"]["environment"]
    for key, value in environment.items():
        if key.startswith("HV_SMTP_"):
            default = value.split(":-", 1)[1][:-1]
            os.environ[key] = os.environ.get(key) or default
    from app.core.config import Settings
    Settings(_env_file=None)
if "app.diagnostics" in sys.argv:
    os.environ["HV_SESSION_SECRET"] = os.environ["SESSION_SECRET"]
    import app.diagnostics as diagnostics
    async def database():
        return {"status": "available", "organization_count": 1, "row_counts": {"person": 23}}
    diagnostics.collect_database = database
    sys.argv = ["diagnostics"] + sys.argv[sys.argv.index("app.diagnostics") + 1:]
    sys.exit(diagnostics.main())
if "ps" in sys.argv and "--quiet" in sys.argv:
    state = os.environ.get("FAKE_STATE", "running")
    statuses = [sys.argv[i + 1] for i, arg in enumerate(sys.argv) if arg == "--status"]
    if state in statuses:
        print(os.environ.get("FAKE_RUNNING", ""), end="")
    for service, row in containers.items():
        if service in sys.argv and row.split("|", 1)[0] in statuses: print(service + "-id")
if "exec" in sys.argv and "app" in sys.argv:
    sys.exit(0)
if "run" in sys.argv and sys.argv[-1] == "migrate":
    with open(os.environ["FAKE_SCHEMA_STATE"], "w") as schema:
        schema.write(os.environ.get("FAKE_MIGRATED_SCHEMA", "0139"))
    with open(os.environ["FAKE_DOCUMENTS"] + "/later.pdf", "wb") as document:
        document.write(b"written after backup")
    if os.environ.get("FAKE_MIGRATE_SIGNAL"):
        import signal
        os.kill(os.getppid(), getattr(signal, os.environ["FAKE_MIGRATE_SIGNAL"]))
state_path = os.environ["FAKE_DB_STATE"]
with open(state_path) as state_file:
    databases = json.load(state_file)
if "createdb" in sys.argv:
    if sys.argv[-1] in databases:
        sys.exit(17)
    databases[sys.argv[-1]] = "restored data"
dropping = sys.argv[-1] if "dropdb" in sys.argv else None
if "psql" in sys.argv and sys.argv[-1].startswith("DROP DATABASE "):
    dropping = sys.argv[-1].split()[-1]
if dropping:
    if dropping == "hausverwaltung_previous":
        from pathlib import Path
        root = Path(os.environ["FAKE_DOCUMENTS"])
        with open(os.environ["FAKE_DROP_DOCUMENTS"], "w") as snapshot:
            json.dump(sorted(str(path.relative_to(root)) for path in root.rglob("*")), snapshot)
    databases.pop(dropping, None)
if "psql" in sys.argv:
    statement = sys.stdin.read() if "-qAt" in sys.argv else sys.argv[-1]
    if statement.startswith("ALTER DATABASE"):
        _, _, source, _, _, target = statement.split()
        if source not in databases or target in databases:
            sys.exit(17)
        databases[target] = databases.pop(source)
        if source == "hausverwaltung_restore" and target == "hausverwaltung":
            with open(os.environ["FAKE_SCHEMA_STATE"], "w") as schema:
                schema.write(os.environ.get("FAKE_RESTORED_SCHEMA", "0139"))
    elif statement.startswith("DROP DATABASE "):
        pass
    elif statement.startswith("SELECT name"):
        for name in ("hausverwaltung", "hausverwaltung_restore", "hausverwaltung_previous"):
            print(name + "=" + ("present" if name in databases else "absent"))
    elif "to_regclass" in statement:
        print(os.environ.get("FAKE_SCHEMA_TABLE", "alembic_version"))
    elif "count(*) FROM organization" in statement:
        print(os.environ.get("FAKE_ORGANIZATIONS", "1"))
    elif "pg_database" in statement:
        name = statement.split("datname='")[1].split("'")[0]
        if name in databases:
            print("1")
    elif statement == "SELECT version_num FROM public.alembic_version":
        from app.deployment import TARGET
        print(TARGET)
    elif statement == "SELECT version_num FROM alembic_version":
        with open(os.environ["FAKE_SCHEMA_STATE"]) as schema:
            print(os.environ.get("FAKE_RESTORED_SCHEMA" if "hausverwaltung_restore" in sys.argv else "FAKE_SCHEMA", schema.read()))
    elif statement == "SELECT count(*) FROM public.organization":
        print(os.environ.get("FAKE_ORGANIZATION_COUNT", "1"))
    elif statement == "SELECT system_identifier FROM pg_control_system()":
        started = os.path.exists(os.environ.get("FAKE_DB_UP_MARKER", ""))
        if os.environ.get("FAKE_SYSTEM_IDENTIFIER_UNREADABLE") or (started and os.environ.get("FAKE_SYSTEM_IDENTIFIER_UNREADABLE_AFTER_START")):
            sys.exit(17)
        print(os.environ.get("FAKE_SYSTEM_IDENTIFIER_AFTER_START") if started and "FAKE_SYSTEM_IDENTIFIER_AFTER_START" in os.environ
              else os.environ.get("FAKE_SYSTEM_IDENTIFIER", "7449381206655031741"))
    elif "-qAt" in sys.argv and "INSERT INTO public.setup_token(token_hash)" in statement:
        with open(os.environ["FAKE_TOKEN_SQL"], "w") as capture:
            capture.write(statement)
        print(os.environ.get("FAKE_TOKEN_ISSUED", "t"))
    else:
        sys.exit("Unsupported fake psql statement")
with open(state_path, "w") as state_file:
    json.dump(databases, state_file)
if os.environ.get("FAKE_SIGNAL_AFTER") in sys.argv:
    os.kill(os.getppid(), getattr(signal, os.environ["FAKE_SIGNAL"]))
    sys.exit(17)
if "pg_dump" in sys.argv:
    sys.stdout.buffer.write(b"PGDMPsynthetic-dump")
if "pg_restore" in sys.argv:
    sys.stdin.buffer.read()
# The archive module runs as the image would run it: python -m app.selfhost_backup
# from the image's app package, never from a file of the installation directory.
module_run = "-m" in sys.argv and sys.argv[sys.argv.index("-m") + 1] == "app.selfhost_backup"
if "-c" in sys.argv or module_run:
    for argument in sys.argv:
        if argument.startswith("BACKUP_OWNER="):
            os.environ["BACKUP_OWNER"] = argument.split("=", 1)[1]
    position = sys.argv.index("-m" if module_run else "-c")
    args = sys.argv[position + 2:]
    if "--volume" in sys.argv:
        mount = sys.argv[sys.argv.index("--volume") + 1].rsplit(":", 1)[0]
        args = [arg.replace("/backup", mount).replace("/data/documents", os.environ["FAKE_DOCUMENTS"]) for arg in args]
        args = [host_path(mount_table(sys.argv), arg) if arg == "/legacy/documents" else arg for arg in args]
    # Emulate root's container-only ownership operations without chown on the host.
    wrapper = """import os, sys
if os.environ.get("FAKE_NO_ARCHIVE_MODULE"):
    # An image from before backup support: the import system reports the module as absent.
    sys.modules["app.selfhost_backup"] = None
from app import deployment
targets = __import__("json").loads(os.environ.get("FAKE_IMAGE_TARGETS", "{}"))
if os.environ.get("VERWALINO_IMAGE") in targets:
    deployment.TARGET = targets[os.environ["VERWALINO_IMAGE"]]
if os.environ.get("FAKE_IMAGE_TARGET") == "missing":
    del deployment.TARGET
elif os.environ.get("FAKE_IMAGE_TARGET"):
    deployment.TARGET = os.environ["FAKE_IMAGE_TARGET"]
if os.environ.get("FAKE_OLD_IMAGE"):
    del deployment.archive_documents
def chown(path, uid, gid):
    if os.environ.get("FAKE_CHOWN_DENIED") and uid != 10001:
        raise PermissionError("sensitive path")
os.chown = chown
if "swap-documents" in sys.argv or "rollback-documents" in sys.argv:
    from pathlib import Path
    original_rename = Path.rename
    def rename(path, target):
        root = Path(os.environ["FAKE_DOCUMENTS"])
        source = str(path.relative_to(root))
        destination = str(target.relative_to(root))
        failure = os.environ.get("FAKE_SWAP_FAIL")
        if "swap-documents" in sys.argv and failure == "after-aside" and "/documents/" in source:
            raise OSError("sensitive path")
        result = original_rename(path, target)
        with open(os.environ["FAKE_DOCUMENT_MOVES"], "a") as moves:
            moves.write(json.dumps([source, destination]) + chr(10))
        if "swap-documents" in sys.argv and failure == "after-first-aside" and "/previous/" in destination:
            raise OSError("sensitive path")
        if "swap-documents" in sys.argv and failure == "after-first-install" and "/documents/" in source:
            raise OSError("sensitive path")
        return result
    Path.rename = rename
if os.environ.get("FAKE_RUN_MODULE"):
    import runpy
    runpy._run_module_as_main(sys.argv.pop(1))
exec(compile(sys.argv.pop(1), '<archive-helper>', 'exec'))"""
    child = dict(os.environ, FAKE_RUN_MODULE="1") if module_run else os.environ
    sys.exit(subprocess.call([sys.executable, "-c", wrapper, sys.argv[position + 1], *args], env=child))
if "run" in sys.argv and "bootstrap" in sys.argv:
    password = sys.stdin.readline()
    with open(os.environ["FAKE_DOCKER_STDIN"], "w") as capture:
        capture.write(password)
''')
        docker.chmod(0o755)
        self.documents = self.base / "documents"
        self.documents.mkdir()
        (self.documents / "original.pdf").write_bytes(b"synthetic original")
        self.db_state = self.base / "databases.json"
        self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
        self.schema_state = self.base / "schema"
        self.schema_state.write_text("0139")
        self.containers = self.base / "containers.json"
        self.containers.write_text("{}")
        self.image_tags = self.base / "tags.json"
        self.image_tags.write_text("[]")
        self.env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), FAKE_DOCUMENTS=str(self.documents), PATH=f"{binary}:{os.environ['PATH']}",
                        FAKE_CURL_LOG=str(self.base / "curl.json"),
                        FAKE_CONTAINERS=str(self.containers), FAKE_IMAGE_TAGS=str(self.image_tags),
                        FAKE_INTERRUPT_SENT=str(self.base / "interrupt-sent"),
                        FAKE_DB_STATE=str(self.db_state),
                        FAKE_SCHEMA_STATE=str(self.schema_state),
                        FAKE_CHECKOUT=str(self.root),
                        FAKE_DOCUMENT_MOVES=str(self.base / "document-moves.jsonl"),
                        FAKE_DROP_DOCUMENTS=str(self.base / "drop-documents.json"),
                        VERWALINO_CONFIG=str(self.config), FAKE_DOCKER_LOG=str(self.log),
                        FAKE_DOCKER_STDIN=str(self.base / "stdin"),
                        FAKE_DB_UP_MARKER=str(self.base / "db-up"),
                        FAKE_TOKEN_SQL=str(self.base / "token.sql"))

    def run_script(self, *args, input=None, stderr_closed=False, stderr=subprocess.PIPE):
        if args[:1] == ("init",) and not self.config.exists() and "--port" not in args:
            args = (*args, "--port", TEST_PORT)
        command = [self.bash, str(self.root / "scripts/self-host.sh"), *args]
        if stderr_closed:
            command = [self.bash, "-c", 'exec 2>&-; exec "$@"', "closed-stderr", *command]
        # Restore diagnostics spawn many fake CLI processes; allow for host load.
        return run(command, env=self.env, input=input,
                   text=True, stdout=subprocess.PIPE, stderr=stderr, cwd=self.base, timeout=60)

    def init(self, *args):
        result = self.run_script("init", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in self.config.read_text().splitlines()
                    if line and not line.startswith("#"))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def doctor_tools(self, omit=()):
        # Isolate PATH so missing-tool tests never discover host tools or Docker.
        binary = self.base / "doctor-bin"
        binary.mkdir(exist_ok=True)
        for name in ("bash", "dirname", "stat", "awk", "sed", "sort", "mktemp", "rm", "cat", "id", "sleep",
                     "mkdir", "rmdir", "chmod", "cp", "ln", "date", "wc", "tr", "mv", "env"):
            path = binary / name
            if not path.exists():
                path.symlink_to(shutil.which(name))
        python = binary / "python3"
        python.write_text('#!/bin/bash\nexec ' + shlex.quote(sys.executable) + ' "$@"\n')
        python.chmod(0o755)
        tools = '''import json, os, sys
name = os.path.basename(sys.argv[0])
port = sys.argv[-1].split(":")[-1]
if name == "lsof": port = next(arg.split(":", 1)[1] for arg in sys.argv if arg.startswith("-iTCP:"))
if name == "df":
    key = "FAKE_DISK_CHECKOUT" if sys.argv[-1] == os.environ["FAKE_CHECKOUT"] else "FAKE_DISK_DOCKER"
    value = os.environ.get(key, "20971520")
    if os.environ.get("FAKE_DISK_AFTER_MIGRATION"):
        with open(os.environ["FAKE_SCHEMA_STATE"]) as schema:
            if schema.read() == "0139": value = "100"
    if value == "error": sys.exit(1)
    print("Filesystem 1024-blocks Used Available Capacity Mounted on")
    print("disk 30000000 1 " + value + " 1% /")
elif name in ("ss", "lsof"):
    if os.environ.get("FAKE_PORT_TOOL_FAIL"): sys.exit(2)
    if os.environ.get("FAKE_PORT_BUSY") == port or os.environ.get("FAKE_PORT_BUSY") == "all":
        print("LISTEN 0 128 0.0.0.0:" + port)
    elif name == "lsof": sys.exit(1)
elif name == "nc":
    if os.environ.get("FAKE_LOCAL_CLOSED") == port: sys.exit(1)
    sys.exit(0 if port in ("80", "443") or os.environ.get("FAKE_PORT_BUSY") == port else 1)
elif name in ("getent", "dig", "host"):
    value = os.environ.get("FAKE_DNS", "93.184.216.34")
    if not value: sys.exit(2)
    for address in value.split():
        if name == "getent": print(address + " verwaltung.example.org")
        elif name == "host": print("verwaltung.example.org has " + ("IPv6 " if ":" in address else "") + "address " + address)
        else: print(address)
elif name in ("ip", "ifconfig"):
    for address in os.environ.get("FAKE_PUBLIC_IP", "93.184.216.34").split():
        print(("2: eth0 " if name == "ip" else "") + ("inet6 " if ":" in address else "inet ") + address + "/24 scope global")
elif name == "curl":
    with open(os.environ["FAKE_CURL_LOG"], "w") as log:
        json.dump(sys.argv[1:], log)
    if os.environ.get("FAKE_PUBLIC_UNREACHABLE"): sys.exit(7)
    headers = {
        "strict-transport-security": "max-age=31536000",
        "Content-Security-Policy": "default-src 'self'",
        "X-CONTENT-TYPE-OPTIONS": "nosniff",
    }
    if os.environ.get("FAKE_PUBLIC_INTERIM"):
        print("HTTP/1.1 200 Connection established", *(f"{key}: {value}" for key, value in headers.items()),
              "", sep="\\r\\n", end="\\r\\n")
    if "FAKE_PUBLIC_MISSING_HEADER" in os.environ:
        missing = os.environ["FAKE_PUBLIC_MISSING_HEADER"].lower()
        headers = {key: value for key, value in headers.items() if key.lower() != missing}
    print(os.environ.get("FAKE_PUBLIC_STATUS", "HTTP/2 200"), *(f"{key}: {value}" for key, value in headers.items()),
          "", sep="\\r\\n", end="\\r\\n")
elif name == "openssl":
    if "dgst" in sys.argv:
        import hashlib
        print("SHA2-256(stdin)= " + hashlib.sha256(sys.stdin.buffer.read()).hexdigest())
    elif "s_client" in sys.argv:
        if os.environ.get("FAKE_TLS_FAIL"): sys.exit(1)
        print("synthetic certificate")
    else:
        sys.stdin.read()
        if os.environ.get("FAKE_CERT_INVALID"): sys.exit(1)
        if "-checkend" in sys.argv and os.environ.get("FAKE_CERT_EXPIRING"): sys.exit(1)
'''
        for name in ("ss", "lsof", "nc", "getent", "dig", "host", "df", "ip", "ifconfig", "curl", "openssl"):
            path = binary / name
            if name in omit:
                path.unlink(missing_ok=True)
            else:
                path.write_text(f"#!{sys.executable}\n" + tools)
                path.chmod(0o755)
        docker = binary / "docker"
        if "docker" not in omit and not docker.exists():
            docker.symlink_to(self.base / "bin/docker")
        if "docker" in omit:
            docker.unlink(missing_ok=True)
        self.env["PATH"] = str(binary)

    def assert_doctor(self, severity, check, code=0):
        self.env.setdefault("FAKE_SCHEMA", RELEASE_TARGET)
        result = self.run_script("doctor")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertRegex(result.stdout, rf"(?m)^{severity} {check}: .+")
        lines = result.stdout.splitlines()
        counts = {level: sum(line.startswith(level + " ") for line in lines) for level in ("OK", "WARN", "FEHLER")}
        self.assertEqual(lines[-1], f"Zusammenfassung: {counts['OK']} OK, {counts['WARN']} WARN, {counts['FEHLER']} FEHLER.")
        self.assertEqual(code, int(counts["FEHLER"] > 0))
        self.assertEqual(result.stderr, "")
        return result

    def test_doctor_all_green_is_isolated_and_keeps_data_unchanged(self):
        config = self.init("--https", "verwaltung.example.org")
        before = self.config.read_bytes(), self.db_state.read_bytes()
        self.doctor_tools()
        result = self.assert_doctor("OK", "Zertifikatslaufzeit")
        self.assertNotIn("WARN ", result.stdout)
        self.assertNotIn("FEHLER ", result.stdout)
        for key in SECRETS:
            self.assertNotIn(config[key], result.stdout + result.stderr)
        args = [call["args"] for call in self.calls()]
        self.assert_isolated(args)
        self.assertFalse(any(any(word in a for word in ("up", "stop", "build", "pull", "migrate", "bootstrap", "pack", "verify")) for a in args))
        self.assertTrue(any("from app.deployment import TARGET; print(TARGET)" in a for a in args))
        self.assertEqual(before, (self.config.read_bytes(), self.db_state.read_bytes()))
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_doctor_local_mode_omits_https_checks(self):
        self.init("--port", "19080")
        self.doctor_tools()
        result = self.assert_doctor("OK", "Port 19080")
        self.assertNotIn("DNS", result.stdout)
        self.assertNotIn("Zertifikat", result.stdout)

    def test_doctor_proxy_checks_app_port_and_public_headers_without_bundled_proxy(self):
        self.init("--proxy", "verwaltung.example.org", "--port", "19080")
        self.doctor_tools()
        result = self.assert_doctor("OK", "Reverse-Proxy")
        self.assertIn("OK Port 19080:", result.stdout)
        for skipped in ("DNS", "Caddy", "Zertifikat", "Port 80:", "Port 443:"):
            self.assertNotIn(skipped, result.stdout)
        self.assert_no_bundled_proxy()
        args = json.loads((self.base / "curl.json").read_text())
        self.assertIn(args[0], ("--disable", "-q"))
        self.assertEqual(args[args.index("--max-time") + 1], "8")
        self.assertEqual(args[-1], "https://verwaltung.example.org/api/health/live")

    def test_doctor_proxy_warns_when_public_health_is_unreachable_or_unsuccessful(self):
        self.init("--proxy", "verwaltung.example.org")
        self.doctor_tools()
        for settings in (
            {"FAKE_PUBLIC_UNREACHABLE": "1"},
            {"FAKE_PUBLIC_STATUS": "HTTP/2 302", "FAKE_PUBLIC_INTERIM": "1"},
            {"FAKE_PUBLIC_STATUS": "HTTP/2 500"},
        ):
            with self.subTest(settings=settings):
                self.env.update(settings)
                result = self.assert_doctor("WARN", "Reverse-Proxy")
                self.assertIn("https://verwaltung.example.org/api/health/live", result.stdout)
                for key in settings:
                    del self.env[key]

    def test_doctor_proxy_warns_when_a_required_header_is_missing_from_final_response(self):
        self.init("--proxy", "verwaltung.example.org")
        self.doctor_tools()
        self.env["FAKE_PUBLIC_INTERIM"] = "1"
        for header in ("Strict-Transport-Security", "Content-Security-Policy", "X-Content-Type-Options"):
            with self.subTest(header=header):
                self.env["FAKE_PUBLIC_MISSING_HEADER"] = header
                result = self.assert_doctor("WARN", "Reverse-Proxy")
                self.assertIn(header, result.stdout)

    def test_doctor_rejects_arguments_in_german(self):
        result = self.run_script("doctor", "unexpected")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "Dieser Befehl akzeptiert keine zusätzlichen Argumente.\n")
        self.assertFalse(self.calls())

    def test_doctor_reports_every_check_after_missing_docker_or_daemon(self):
        self.init("--https", "verwaltung.example.org")
        for missing in ("docker", "daemon"):
            with self.subTest(missing=missing):
                self.doctor_tools(omit=("docker",) if missing == "docker" else ())
                self.env["FAKE_DOCKER_FAIL"] = "info" if missing == "daemon" else ""
                result = self.assert_doctor("FEHLER", "Docker" if missing == "docker" else "Docker-Daemon", 1)
                for check in ("Einstellungen", "Speicher Checkout", "Container db", "Migration", "Organisation", "DNS", "Zertifikatslaufzeit"):
                    self.assertIn(check + ":", result.stdout)

    def test_doctor_enforces_docker_and_compose_minimum_versions(self):
        self.init()
        self.doctor_tools()
        for variable, value, check in (("FAKE_DOCKER_VERSION", "23.0.6", "Docker-Version"),
                                       ("FAKE_COMPOSE_VERSION", "2.23.3", "Compose"),
                                       ("FAKE_COMPOSE_VERSION", "1.29.2", "Compose"),
                                       ("FAKE_COMPOSE_VERSION", "unknown", "Compose"),
                                       ("FAKE_DOCKER_FAIL", "version", "Compose")):
            with self.subTest(variable=variable, value=value):
                self.env[variable] = value
                self.assert_doctor("FEHLER", check, 1)
                del self.env[variable]

    def test_doctor_accepts_current_compose_releases(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_COMPOSE_VERSION"] = "5.6.0"
        self.assert_doctor("OK", "Compose")

    def test_doctor_checks_config_existence_permissions_and_completeness(self):
        self.init()
        self.doctor_tools()
        before = self.config.read_text()
        self.config.unlink()
        self.assert_doctor("FEHLER", "Konfiguration", 1)
        self.config.write_text(before)
        for mode in (0o644, 0o640, 0o700):
            with self.subTest(mode=mode):
                self.config.chmod(mode)
                self.assert_doctor("FEHLER", "Dateirechte", 1)
        self.config.chmod(0o400)
        self.assert_doctor("OK", "Dateirechte")
        self.config.chmod(0o600)
        self.config.write_text(before.replace("SESSION_SECRET=", "UNKNOWN="))
        self.assert_doctor("FEHLER", "Einstellungen", 1)
        self.config.write_text(before.replace(f"VERWALINO_PORT={TEST_PORT}", "VERWALINO_PORT=1"))
        self.assert_doctor("FEHLER", "Einstellungen", 1)
        self.config.write_text(before + "EVIL=$(touch marker)\n")
        self.assert_doctor("FEHLER", "Einstellungen", 1)
        self.assertFalse((self.base / "marker").exists())

    def test_doctor_rejects_symlink_config_and_reports_remaining_checks(self):
        self.init()
        self.doctor_tools()
        target = self.base / "saved"
        self.config.rename(target)
        self.config.symlink_to(target)
        self.assert_doctor("FEHLER", "Konfiguration", 1)

    def test_doctor_detects_foreign_port_and_accepts_owned_port(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_PORT_BUSY"] = TEST_PORT
        self.assert_doctor("OK", f"Port {TEST_PORT}")
        self.env["FAKE_OWNER"] = "/other/infra/docker-compose.yml"
        self.assert_doctor("FEHLER", f"Port {TEST_PORT}", 1)

    def test_doctor_port_tools_fall_back_and_warn_when_unavailable(self):
        self.init()
        self.env.update(FAKE_PUBLISHED="", FAKE_PORT_BUSY=TEST_PORT)
        for omit in (("ss",), ("ss", "lsof")):
            with self.subTest(omit=omit):
                self.doctor_tools(omit=omit)
                self.assert_doctor("FEHLER", f"Port {TEST_PORT}", 1)
        self.doctor_tools(omit=("ss", "lsof", "nc"))
        self.assert_doctor("WARN", f"Port {TEST_PORT}")

    def test_doctor_disk_thresholds_apply_independently_to_both_locations(self):
        self.init()
        self.doctor_tools()
        for variable, check in (("FAKE_DISK_DOCKER", "Speicher Docker"), ("FAKE_DISK_CHECKOUT", "Speicher Checkout")):
            for value, severity, code in (("2097151", "FEHLER", 1), ("2097152", "WARN", 0),
                                           ("10485759", "WARN", 0), ("10485760", "OK", 0), ("error", "WARN", 0)):
                with self.subTest(variable=variable, value=value):
                    self.env[variable] = value
                    self.assert_doctor(severity, check, code)
            del self.env[variable]

    def test_doctor_container_states_have_start_or_log_hints(self):
        self.init("--https", "verwaltung.example.org")
        self.doctor_tools()
        for service in ("db", "app", "caddy"):
            for state, severity, code in (("restarting||id", "FEHLER", 1), ("running|unhealthy|id", "FEHLER", 1),
                                           ("exited||id", "WARN", 0), ("", "WARN", 0), ("running|starting|id", "WARN", 0)):
                with self.subTest(service=service, state=state):
                    self.env["FAKE_CONTAINER_" + service.upper()] = state
                    result = self.assert_doctor(severity, "Container " + service, code)
                    self.assertIn("self-host.sh start", result.stdout)
                    self.assertIn("logs", result.stdout)
            del self.env["FAKE_CONTAINER_" + service.upper()]

    def test_doctor_container_query_failure_is_a_warning(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_DOCKER_FAIL"] = "ps"
        self.assert_doctor("WARN", "Container db")

    NOT_STARTED = ("OK Installation: Keine Container vorhanden (vor dem ersten Start oder nach dem Entfernen der "
                   "Container); mit bash scripts/self-host.sh start starten, danach doctor erneut ausführen.\n")

    def no_containers(self):
        """The state before the first start: Compose knows no container of any service."""
        for service in ("DB", "APP", "CADDY"):
            self.env["FAKE_CONTAINER_" + service] = ""

    def assert_no_findings(self, result, *checks):
        for check in checks:
            self.assertNotRegex(result.stdout, rf"(?m)^(OK|WARN|FEHLER) {check}\b", check)

    def test_doctor_never_started_local_installation_is_one_line(self):
        self.init()
        self.doctor_tools()
        self.no_containers()
        result = self.assert_doctor("OK", "Installation")
        self.assertIn(self.NOT_STARTED, result.stdout)
        self.assert_no_findings(result, "Container", "Migration", "Organisation")
        self.assertNotIn("WARN ", result.stdout)
        self.assertRegex(result.stdout, rf"(?m)^OK Port {TEST_PORT}: Frei")
        self.assertRegex(result.stdout, r"(?m)^OK Proxy-Subnetz: ")
        # Nothing runs, so there is nothing to query: no database statement, no image probe.
        args = [call["args"] for call in self.calls()]
        self.assertFalse(any(word in a for a in args for word in ("exec", "run", "psql")), args)

    def test_doctor_never_started_proxy_checks_the_app_port_without_public_probe(self):
        self.init("--proxy", "verwaltung.example.org")
        self.doctor_tools()
        self.no_containers()
        result = self.assert_doctor("OK", "Installation")
        self.assertRegex(result.stdout, rf"(?m)^OK Port {TEST_PORT}: Frei")
        self.assert_no_findings(result, "Reverse-Proxy")
        self.assertFalse((self.base / "curl.json").exists())

    def test_doctor_never_started_is_not_claimed_when_any_container_exists(self):
        self.init()
        self.doctor_tools()
        for db, app in (("", "exited||id"), ("exited||id", ""), ("exited||id", "exited||id")):
            with self.subTest(db=db, app=app):
                self.env.update(FAKE_CONTAINER_DB=db, FAKE_CONTAINER_APP=app)
                result = self.assert_doctor("WARN", "Container db")
                self.assertNotIn("Installation:", result.stdout)
                for service, row in (("db", db), ("app", app)):
                    self.assertIn(f"WARN Container {service}: Zustand {row.split('|')[0] or 'nicht angelegt'}", result.stdout)
                self.assertIn("WARN Migration: Datenbank läuft nicht", result.stdout)
                self.assertIn("WARN Organisation: Datenbank läuft nicht", result.stdout)

    def test_doctor_never_started_is_not_claimed_for_an_unreadable_status(self):
        self.init()
        self.doctor_tools()
        self.no_containers()
        for value, severity, check, code in (("ps", "WARN", "Container db", 0), ("info", "FEHLER", "Docker-Daemon", 1)):
            with self.subTest(failing_call=value):
                self.env["FAKE_DOCKER_FAIL"] = value
                result = self.assert_doctor(severity, check, code)
                self.assertNotIn("Installation:", result.stdout)
                del self.env["FAKE_DOCKER_FAIL"]

    def test_doctor_never_started_https_skips_the_checks_of_a_running_caddy(self):
        self.init("--https", "verwaltung.example.org")
        self.doctor_tools()
        self.no_containers()
        # Nothing answers on the ports and no handshake succeeds before the first start.
        self.env["FAKE_TLS_FAIL"] = "1"
        for closed in ("80", "443"):
            with self.subTest(closed=closed):
                self.env["FAKE_LOCAL_CLOSED"] = closed
                result = self.assert_doctor("OK", "Installation")
                self.assertIn(self.NOT_STARTED, result.stdout)
                self.assert_no_findings(result, "Container", "Migration", "Organisation", "Zertifikat", "Zertifikatslaufzeit",
                                        "Erreichbarkeit")
                self.assertNotIn("WARN ", result.stdout)
                # What does not need a running stack stays: domain, DNS, DNS target, the two ports, the proxy subnet.
                for check in ("Domain", "DNS", "DNS-Ziel", "Port 80", "Port 443", "Proxy-Subnetz"):
                    self.assertRegex(result.stdout, rf"(?m)^OK {check}: ")
        del self.env["FAKE_TLS_FAIL"], self.env["FAKE_LOCAL_CLOSED"]
        # The ports are still checked before the first start: a foreign listener is a blocker.
        self.env["FAKE_PORT_BUSY"] = "443"
        self.assert_doctor("FEHLER", "Port 443", 1)
        # A Caddy that exists, however stopped, brings the findings back.
        self.env.pop("FAKE_PORT_BUSY")
        self.env["FAKE_CONTAINER_CADDY"] = "exited||id"
        result = self.assert_doctor("WARN", "Container caddy")
        self.assertNotIn("Installation:", result.stdout)
        self.assertIn("WARN Zertifikat: Caddy läuft nicht", result.stdout)

    def proxy_findings(self, result):
        return [line for line in result.stdout.splitlines() if re.match(r"(OK|WARN|FEHLER) Proxy-Subnetz: ", line)]

    def overlapping_networks(self, result):
        """Names of the networks the FEHLER lines of the proxy subnet check report."""
        return {re.search(r"Docker-Netzwerk (.+?) \(", line).group(1)
                for line in self.proxy_findings(result) if line.startswith("FEHLER ")}

    def test_doctor_proxy_subnet_without_overlap_is_ok_and_reads_the_networks_in_two_calls(self):
        self.init()
        self.doctor_tools()
        # A crowded host: 172.17.0.0/16 through 172.29.0.0/16 and 172.31.0.0/16 are taken, 172.30.97.0/28 is not.
        networks = [fake_network("bridge", "172.17.0.0/16"), fake_network("host"), fake_network("none")]
        networks += [fake_network(f"project{number}_default", f"172.{number}.0.0/16") for number in range(18, 30)]
        networks += [fake_network("last_default", "172.31.0.0/16"), fake_network("lan", "192.168.0.0/20")]
        self.env["FAKE_NETWORKS"] = json.dumps(networks)
        result = self.assert_doctor("OK", "Proxy-Subnetz")
        self.assertNotIn("FEHLER ", result.stdout)
        self.assertNotIn("WARN ", result.stdout)
        self.assertEqual(len(self.proxy_findings(result)), 1)
        calls = [call["args"] for call in self.calls() if call["args"][0] == "network"]
        self.assertEqual([args[:3] for args in calls], [["network", "ls", "-q"], ["network", "inspect", "--format"]])
        self.assertEqual(calls[1][4:], [f"net{index}" for index in range(len(networks))])

    def test_doctor_proxy_subnet_inside_a_foreign_network_is_a_blocker_until_it_is_changed(self):
        config = self.init()
        self.assertEqual(config["VERWALINO_PROXY_SUBNET"], "172.30.97.0/28")
        self.doctor_tools()
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("bridge", "172.17.0.0/16"),
                                                fake_network("shop_default", "172.30.0.0/16")])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        finding, = self.proxy_findings(result)
        for part in ("172.30.97.0/28", "shop_default", "(172.30.0.0/16)", "VERWALINO_PROXY_SUBNET", "DEPLOY.md"):
            self.assertIn(part, finding)
        # init refuses an existing configuration, so the finding must not send the operator there.
        self.assertNotIn("init", finding)
        self.assertEqual(result.stdout.count("FEHLER "), 1)
        self.config.write_text(self.config.read_text().replace("VERWALINO_PROXY_SUBNET=172.30.97.0/28",
                                                               "VERWALINO_PROXY_SUBNET=192.168.240.0/28"))
        result = self.assert_doctor("OK", "Proxy-Subnetz")
        self.assertNotIn("FEHLER ", result.stdout)

    def test_doctor_proxy_subnet_overlap_follows_the_shorter_prefix_of_the_two_ranges(self):
        self.init()
        self.doctor_tools()
        # The proxy subnet 172.30.97.0/28 spans 172.30.97.0 through 172.30.97.15.
        overlapping = {"wide_16": "172.30.0.0/16", "wide_24": "172.30.97.0/24", "pool_12": "172.16.0.0/12",
                       "everything": "0.0.0.0/0", "equal": "172.30.97.0/28", "inside_29": "172.30.97.8/29",
                       "inside_first_32": "172.30.97.0/32", "inside_last_32": "172.30.97.15/32"}
        apart = {"next_28": "172.30.97.16/28", "previous_28": "172.30.96.240/28", "previous_24": "172.30.96.0/24",
                 "next_24": "172.30.98.0/24", "other_16": "172.31.0.0/16", "just_after_32": "172.30.97.16/32",
                 "just_before_32": "172.30.96.255/32", "ten_8": "10.0.0.0/8", "lan_16": "192.168.0.0/16"}
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network(name, subnet) for name, subnet in (overlapping | apart).items()])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result), set(overlapping))
        for name, subnet in overlapping.items():
            self.assertIn(f"Docker-Netzwerk {name} ({subnet});", result.stdout)
        # The same table against a /24 proxy subnet: the wider side of each pair decides.
        self.config.write_text(self.config.read_text().replace("VERWALINO_PROXY_SUBNET=172.30.97.0/28",
                                                               "VERWALINO_PROXY_SUBNET=172.30.96.0/24"))
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result),
                         {"wide_16", "pool_12", "everything", "previous_28", "previous_24", "just_before_32"})

    def test_doctor_proxy_subnet_ignores_the_installations_own_proxy_network_and_decides_by_labels(self):
        self.init()
        self.doctor_tools()
        own = [fake_network("verwalino_proxy", "172.30.97.0/28", compose="proxy"),
               fake_network("verwalino_backend", "172.18.0.0/16", compose="backend"),
               fake_network("verwalino_egress", "172.19.0.0/16", compose="egress")]
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("bridge", "172.17.0.0/16"), *own])
        result = self.assert_doctor("OK", "Proxy-Subnetz")
        self.assertNotIn("FEHLER ", result.stdout)
        # Only the Compose network `proxy` of project `verwalino` is the installation's own proxy network:
        # a name, one matching label or another project's `proxy` network do not make a network its own.
        foreign = [fake_network("verwalino_proxy_copy", "172.30.97.0/28"),
                   fake_network("other_network_label", "172.30.0.0/16", labels={"com.docker.compose.network": "other"}),
                   fake_network("project_label_only", "172.30.0.0/16", labels={"com.docker.compose.project": "verwalino"}),
                   fake_network("network_label_only", "172.30.0.0/16", labels={"com.docker.compose.network": "proxy"}),
                   fake_network("other_project", "172.30.0.0/16", compose="proxy", labels={"com.docker.compose.project": "shop"})]
        self.env["FAKE_NETWORKS"] = json.dumps([*own, *foreign])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result), {network["name"] for network in foreign})
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("verwalino_proxy", "172.30.97.0/28")])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result), {"verwalino_proxy"})

    def test_doctor_proxy_subnet_compares_the_installations_other_networks_but_not_its_old_proxy_range(self):
        self.init()
        self.doctor_tools()
        # A started installation whose key now names a range that its own backend network already holds:
        # Docker would refuse to create the proxy network there. Its old proxy network is replaced, so it is no conflict.
        self.env["FAKE_NETWORKS"] = json.dumps([
            fake_network("verwalino_proxy", "172.30.97.0/24", compose="proxy"),
            fake_network("verwalino_backend", "172.30.0.0/16", compose="backend"),
            fake_network("verwalino_egress", "172.19.0.0/16", compose="egress")])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result), {"verwalino_backend"})

    def test_doctor_proxy_subnet_skips_networks_without_an_ipv4_range_and_keeps_odd_names_whole(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_NETWORKS"] = json.dumps([
            fake_network("host"), fake_network("none"), fake_network("v6_only", "fd00:dead:beef::/48", "::/0"),
            fake_network("dual", "fd00::/8", "172.30.0.0/16"), fake_network("odd|name with|bars", "172.30.97.0/30"),
            fake_network("garbage", "300.1.1.0/24", "172.30.97.0/33", "172.30.97.0", ""),
            fake_network("two_ranges", "10.9.0.0/16", "172.30.97.8/29")])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        self.assertEqual(self.overlapping_networks(result), {"dual", "odd|name with|bars", "two_ranges"})
        self.assertIn("Docker-Netzwerk two_ranges (172.30.97.8/29);", result.stdout)
        self.assertIn("Docker-Netzwerk dual (172.30.0.0/16);", result.stdout)
        self.assertIn("Docker-Netzwerk odd|name with|bars (172.30.97.0/30);", result.stdout)

    def test_doctor_proxy_subnet_warns_and_claims_nothing_when_the_networks_cannot_be_read(self):
        self.init()
        self.doctor_tools()
        # A listing that would overlap, so that a claimed overlap shows.
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("shop_default", "172.30.0.0/16")])
        for variable, value in (("FAKE_DOCKER_FAIL", "network"), ("FAKE_NETWORK_FAIL", "ls"), ("FAKE_NETWORK_FAIL", "inspect")):
            with self.subTest(variable=variable, value=value):
                self.env[variable] = value
                result = self.assert_doctor("WARN", "Proxy-Subnetz")
                self.assertNotIn("FEHLER ", result.stdout)
                self.assertNotIn("shop_default", result.stdout)
                self.assertNotIn("OK Proxy-Subnetz", result.stdout)
                del self.env[variable]
        self.env["FAKE_NETWORKS"] = "[]"
        result = self.assert_doctor("WARN", "Proxy-Subnetz")
        self.assertNotIn("OK Proxy-Subnetz", result.stdout)

    def test_doctor_proxy_subnet_is_reported_as_unchecked_without_docker_or_a_valid_subnet(self):
        self.init()
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("shop_default", "172.30.0.0/16")])
        before = self.config.read_text()
        for case in ("docker", "daemon", "subnet"):
            with self.subTest(case=case):
                self.doctor_tools(omit=("docker",) if case == "docker" else ())
                self.env["FAKE_DOCKER_FAIL"] = "info" if case == "daemon" else ""
                self.config.write_text(before.replace("VERWALINO_PROXY_SUBNET=172.30.97.0/28", "VERWALINO_PROXY_SUBNET=8.8.8.0/28")
                                       if case == "subnet" else before)
                result = self.assert_doctor("WARN", "Proxy-Subnetz", 1)
                self.assertNotIn("FEHLER Proxy-Subnetz", result.stdout)
                self.assertNotIn("shop_default", result.stdout)

    def test_doctor_proxy_subnet_hint_names_a_section_of_deploy_md(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("shop_default", "172.30.0.0/16")])
        result = self.assert_doctor("FEHLER", "Proxy-Subnetz", 1)
        section = re.search(r'DEPLOY\.md, Abschnitt "([^"]+)"', result.stdout).group(1)
        deploy = (ROOT / "DEPLOY.md").read_text()
        self.assertEqual(deploy.count(f"\n### {section}\n"), 1)
        body = deploy.split(f"\n### {section}\n", 1)[1].split("\n#", 1)[0]
        for part in ("VERWALINO_PROXY_SUBNET", "bash scripts/self-host.sh doctor", "bash scripts/self-host.sh start", "init --proxy-subnet"):
            self.assertIn(part, body)

    def test_doctor_compares_schema_to_image_target_and_handles_uninitialised_db(self):
        self.init()
        self.doctor_tools()
        for variable, value, severity, code in (("FAKE_SCHEMA", "0122", "WARN", 0),
                                               ("FAKE_SCHEMA", f"{int(RELEASE_TARGET) + 1:04d}", "FEHLER", 1),
                                               ("FAKE_SCHEMA", "", "WARN", 0),
                                               ("FAKE_SCHEMA_TABLE", "", "WARN", 0),
                                               ("FAKE_SCHEMA", "0138\n0139", "WARN", 0),
                                               ("FAKE_IMAGE_TARGET", "missing", "WARN", 0),
                                               ("FAKE_DOCKER_FAIL", "run", "WARN", 0),
                                               ("FAKE_DOCKER_FAIL", "psql", "WARN", 0),
                                               ("FAKE_IMAGE_TARGET", "0122", "FEHLER", 1)):
            with self.subTest(variable=variable, value=value):
                self.env[variable] = value
                self.assert_doctor(severity, "Migration", code)
                del self.env[variable]

    def test_doctor_warns_when_first_organization_is_missing_or_unreadable(self):
        self.init()
        self.doctor_tools()
        for count in ("0", "invalid"):
            self.env["FAKE_ORGANIZATIONS"] = count
            result = self.assert_doctor("WARN", "Organisation")
            self.assertIn("admin --org NAME --email EMAIL", result.stdout)

    def test_doctor_guides_an_empty_installation_to_browser_setup_first(self):
        path = self.env["PATH"]
        for options, address in [((), f"http://127.0.0.1:{TEST_PORT}/setup"),
                                 (("--https", "verwaltung.example.org"), "https://verwaltung.example.org/setup")]:
            with self.subTest(address=address):
                self.env["PATH"] = path
                self.init(*options)
                self.doctor_tools()
                self.env["FAKE_ORGANIZATIONS"] = "0"
                result = self.assert_doctor("WARN", "Organisation")
                self.config.unlink()
                line = next(line for line in result.stdout.splitlines() if line.startswith("WARN Organisation:"))
                self.assertIn(f"{address} im Browser", line)
                self.assertIn("den von start ausgegebenen Einrichtungs-Token", line)
                self.assertIn("Ein erneuter Aufruf von start gibt einen neuen Token aus.", line)
                self.assertIn("Alternativ: bash scripts/self-host.sh admin --org NAME --email EMAIL", line)
                self.assertLess(line.index(address), line.index("scripts/self-host.sh admin"))

    def test_doctor_image_target_probe_is_unprivileged_and_has_no_volumes(self):
        self.init()
        self.doctor_tools()
        self.assert_doctor("OK", "Migration")
        probes = [call["args"] for call in self.calls() if "run" in call["args"]]
        self.assertEqual(len(probes), 1)
        probe = probes[0]
        self.assertTrue(all(flag not in probe for flag in ("--volume", "-v", "--mount", "--cap-add")),
                        "The image target probe must not mount data or add capabilities.")
        self.assertEqual(probe[probe.index("--user") + 1], "10001:10001")
        self.assertIn("--read-only", probe)
        self.assertEqual(probe[probe.index("--entrypoint") + 1], "python")
        self.assertEqual(probe[probe.index("-c") + 1], "from app.deployment import TARGET; print(TARGET)")

    def test_doctor_does_not_invoke_target_probe_when_image_is_absent(self):
        self.init()
        self.doctor_tools()
        self.env["FAKE_DOCKER_FAIL"] = "image"
        self.assert_doctor("WARN", "Migration")
        self.assertFalse(any("run" in c["args"] for c in self.calls()))

    def test_doctor_validates_domain_without_stopping_other_checks(self):
        self.init("--https", "verwaltung.example.org")
        self.config.write_text(self.config.read_text().replace("verwaltung.example.org", "https://invalid"))
        self.doctor_tools()
        result = self.assert_doctor("FEHLER", "Domain", 1)
        self.assertIn("Zertifikatslaufzeit:", result.stdout)

    def test_doctor_dns_fallbacks_and_failures(self):
        self.init("--https", "verwaltung.example.org")
        for omit in ((), ("getent",), ("getent", "dig")):
            with self.subTest(omit=omit):
                self.doctor_tools(omit=omit)
                self.env["FAKE_DNS"] = "93.184.216.34"
                self.assert_doctor("OK", "DNS")
                self.env["FAKE_DNS"] = ""
                self.assert_doctor("FEHLER", "DNS", 1)
        self.doctor_tools(omit=("getent", "dig", "host"))
        self.assert_doctor("WARN", "DNS")

    def test_doctor_dns_address_mismatch_and_unknown_public_address(self):
        self.init("--https", "verwaltung.example.org")
        self.doctor_tools()
        self.env["FAKE_PUBLIC_IP"] = "93.184.216.35"
        self.assert_doctor("WARN", "DNS-Ziel")
        for address in ("", "192.168.1.2", "10.0.0.1", "172.16.0.1", "127.0.0.1", "fe80::1", "fd00::1"):
            self.env["FAKE_PUBLIC_IP"] = address
            self.assert_doctor("WARN", "DNS-Ziel")
        self.env.update(FAKE_DNS="2606:4700:4700::1111", FAKE_PUBLIC_IP="2606:4700:4700::1111")
        self.assert_doctor("OK", "DNS-Ziel")

    def test_doctor_https_ports_are_checked_independently_for_occupancy_and_reachability(self):
        self.init("--https", "verwaltung.example.org")
        self.doctor_tools()
        for port in ("80", "443"):
            with self.subTest(port=port):
                self.env.update(FAKE_PORT_BUSY=port, FAKE_OWNER="/other/compose.yml")
                self.assert_doctor("FEHLER", "Port " + port, 1)
                del self.env["FAKE_PORT_BUSY"], self.env["FAKE_OWNER"]
                self.env["FAKE_LOCAL_CLOSED"] = port
                self.assert_doctor("WARN", "Erreichbarkeit " + port)
                del self.env["FAKE_LOCAL_CLOSED"]

    def test_doctor_certificate_presence_and_expiry_failures_are_warnings(self):
        self.init("--https", "verwaltung.example.org")
        self.doctor_tools()
        for variable, value, check in (("FAKE_CONTAINER_CADDY", "exited||id", "Zertifikat"),
                                       ("FAKE_CERTIFICATE", "", "Zertifikat"),
                                       ("FAKE_DOCKER_FAIL", "find", "Zertifikat"),
                                       ("FAKE_TLS_FAIL", "1", "Zertifikatslaufzeit"),
                                       ("FAKE_CERT_INVALID", "1", "Zertifikatslaufzeit"),
                                       ("FAKE_CERT_EXPIRING", "1", "Zertifikatslaufzeit")):
            with self.subTest(variable=variable):
                self.env[variable] = value
                self.assert_doctor("WARN", check)
                del self.env[variable]

    def fingerprint(self, config):
        keys = ("VERWALINO_MODE", "VERWALINO_DOMAIN", "VERWALINO_PORT", "VERWALINO_IMAGE", "VERWALINO_PROXY_SUBNET")
        return hashlib.sha256("".join(f"{key}={config[key]}\n" for key in keys).encode()).hexdigest()

    def update_setup(self, local=False, https=False):
        self.old_image = "verwalino:local" if local else "registry.example.org/verwalino@sha256:" + "a" * 64
        self.new_image = "registry.example.org/verwalino@sha256:" + "b" * 64
        self.init("--image", self.old_image, *(("--https", "verwaltung.example.org") if https else ()))
        self.schema_state.write_text("0138")
        self.env.update(FAKE_IMAGE_TARGETS=json.dumps({self.old_image: "0138", self.new_image: "0139"}),
                        FAKE_RESTORED_SCHEMA="0138", FAKE_FAIL_IMAGE=self.new_image)
        self.doctor_tools()

    def update_archives(self):
        return [p.resolve() for p in (self.root / "backups").glob("*.tar")]

    def assert_restore_cleaned(self):
        self.assertEqual(list(self.base.glob(".env.verwalino-restore.*")), [])

    def assert_update_rollback(self, result, config_mode=0o600):
        self.assertNotEqual(result.returncode, 0)
        archive, = self.update_archives()
        self.assertIn(f"Zurückgesetzt auf {self.old_image}, Daten aus {archive}", result.stdout + result.stderr)
        self.assertIn("VERWALINO_IMAGE=" + self.old_image + "\n", self.config.read_text())
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), config_mode)
        calls = self.calls()
        stopped = [i for i, c in enumerate(calls) if "stop" in c["args"] and "app" in c["args"]]
        self.assertEqual(len(stopped), 2)
        verified = next(i for i, c in enumerate(calls) if "verify" in c["args"])
        restored = next(i for i, c in enumerate(calls) if "pg_restore" in c["args"])
        started = max(i for i, c in enumerate(calls) if "up" in c["args"] and c["args"][-1] == "app")
        health = max(i for i, c in enumerate(calls) if "exec" in c["args"] and "app" in c["args"])
        self.assertLess(stopped[-1], verified)
        self.assertLess(verified, restored)
        self.assertEqual(calls[verified]["archive_digest"], hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertLess(restored, started)
        self.assertLess(started, health)
        self.assertTrue(all(c["config_image"] == self.old_image for c in calls[verified:]))
        with tarfile.open(archive) as tar:
            self.assertEqual(json.loads(tar.extractfile("manifest.json").read())["schema_head"], "0138")
        self.assertEqual(self.schema_state.read_text(), "0138")
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertFalse((self.documents / "later.pdf").exists())
        self.assertNotIn("fingerprint differs", result.stderr)
        self.assertNotIn("Geben Sie zur Bestätigung „restore“ ein", result.stderr)
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assert_restore_cleaned()
        self.assertEqual(list(self.documents.glob(".restore-*")), [])
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])
        self.assertTrue(any("stop" in c["args"] and c["args"][-1] == "db" for c in calls))

    def test_update_backs_up_switches_migrates_and_checks_health_in_order(self):
        self.update_setup()
        before = self.config.read_text()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        args = [c["args"] for c in calls]
        pull = next(i for i, a in enumerate(args) if "pull" in a)
        backup = next(i for i, a in enumerate(args) if "pack" in a)
        stop = next(i for i, a in enumerate(args) if "stop" in a)
        migrate = next(i for i, a in enumerate(args) if a[-1] == "migrate")
        start = next(i for i, a in enumerate(args) if "up" in a and a[-1] == "app")
        health = next(i for i, a in enumerate(args) if "exec" in a and "app" in a)
        doctor = [i for i, a in enumerate(args) if a == ["info"]]
        dump = next(i for i, a in enumerate(args) if "pg_dump" in a)
        self.assertEqual(sorted([doctor[0], pull, stop, dump, backup, migrate, start, health, doctor[-1]]),
                         [doctor[0], pull, stop, dump, backup, migrate, start, health, doctor[-1]])
        candidate = args[pull][args[pull].index("--env-file") + 1]
        prefix = ["compose", "--project-name", "verwalino", "--env-file", str(self.config),
                  "-f", str(self.root / "infra/docker-compose.yml"), "--profile", "ops"]
        pull_prefix = prefix.copy()
        pull_prefix[pull_prefix.index("--env-file") + 1] = candidate
        self.assertEqual(args[pull], pull_prefix + ["pull", "app"])
        self.assertEqual(args[migrate], prefix + ["run", "--rm", "--no-deps", "-T", "migrate"])
        self.assertEqual(args[start], prefix + ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "app"])
        self.assertNotEqual(candidate, str(self.config))
        self.assertFalse(Path(candidate).exists())
        self.assertEqual(calls[pull]["env_image"], self.new_image)
        self.assertEqual(calls[pull]["env_mode"], 0o600)
        self.assertTrue(all(c["config_image"] == self.old_image for c in calls[:stop + 1]))
        self.assertEqual(calls[migrate]["config_image"], self.new_image)
        self.assertTrue(all(c["locked"] for c in calls))
        self.assertEqual(self.config.read_text(), before.replace(self.old_image, self.new_image))
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        archive, = self.update_archives()
        with tarfile.open(archive) as tar:
            manifest = json.loads(tar.extractfile("manifest.json").read())
            self.assertEqual(manifest["app_image"], self.old_image)
            self.assertEqual(manifest["schema_head"], "0138")
        self.assertIn(f"Aktualisiert: {self.old_image} → {self.new_image}, Migrationen: 0138 → 0139, Backup aufbewahrt unter {archive}", result.stdout)
        self.assertEqual(result.stdout.count("Zusammenfassung:"), 2)
        self.assertIn("health/live", " ".join(args[health]))
        self.assertIn("health/ready", " ".join(args[health]))
        self.assertFalse(any("stop" in a and a[-1] == "db" for a in args))
        self.assert_isolated([a for a in args if "--env-file" not in a or a[a.index("--env-file") + 1] == str(self.config)])

    def test_update_stops_all_writers_before_backup(self):
        self.update_setup()
        self.containers.write_text(json.dumps({
            "migrate": "running||migrate-id", "bootstrap": "paused||bootstrap-id",
            "inbox-worker": "running||inbox-id",
        }))
        self.env["FAKE_INBOX_CONTAINER"] = "inbox-id"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = [c["args"] for c in self.calls()]
        dump = next(i for i, a in enumerate(args) if "pg_dump" in a)
        for service in ("app", "migrate", "bootstrap", "inbox-worker"):
            self.assertTrue(any("stop" in a and service in a[a.index("stop") + 1:] for a in args[:dump]))
        self.assertFalse(any("up" in a and "inbox-worker" in a for a in args))

    def test_update_reads_both_image_targets_without_privileges_or_volumes(self):
        self.update_setup()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        probes = [c for c in self.calls() if "run" in c["args"] and "-c" in c["args"] and
                  ("target" in c["args"] or "from app.deployment import TARGET; print(TARGET)" in c["args"])]
        self.assertEqual(len(probes), 3)
        for call, image in zip(probes, (self.old_image, self.new_image, self.new_image), strict=True):
            self.assertEqual(call["args"], [
                "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                "--user", "10001:10001", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--entrypoint", "python", image, "-c", "from app.deployment import TARGET; print(TARGET)",
            ])

    def test_failed_update_restores_an_ai_capable_worker(self):
        self.update_setup()
        self.schema_state.write_text('0178')
        self.env.update(FAKE_IMAGE_TARGETS=json.dumps({self.old_image:'0178', self.new_image:'0179'}),
                        FAKE_RESTORED_SCHEMA='0178', FAKE_DOCKER_FAIL='migrate', FAKE_DIRTY_SCHEMA='0179')
        result = self.run_script('update', '--image', self.new_image, '--yes', input='')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Zurückgesetzt auf', result.stdout + result.stderr)
        calls = self.calls()
        worker_starts = [c for c in calls if 'up' in c['args'] and c['args'][-1] == 'declaration-worker']
        self.assertEqual(len(worker_starts), 1)
        self.assertEqual(worker_starts[0]['config_image'], self.old_image)
        self.assertEqual(json.loads(self.containers.read_text())['declaration-worker'].split('|')[0], 'running')

    def test_update_migration_failure_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139")
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes", input=""))

    def test_update_broken_output_pipe_during_rollback_restores_and_logs_outcome(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139")
        switched = self.base / "switched"
        closed = self.base / "output-closed"
        docker = self.base / "doctor-bin/docker"
        docker.unlink()
        docker.write_text(f'''#!{sys.executable}
import os, sys, time
from pathlib import Path
switched = Path({str(switched)!r})
if "run" in sys.argv and sys.argv[-1] == "migrate":
    switched.touch()
    deadline = time.monotonic() + 15
    while not Path({str(closed)!r}).exists():
        if time.monotonic() > deadline: sys.exit(99)
        time.sleep(0.01)
if switched.exists():
    # Like Docker, fail when a progress write reaches a disconnected terminal.
    sys.stderr.write("Container verwalino-app progress\\n")
    sys.stderr.flush()
os.execv({str(self.base / "bin/docker")!r}, ["docker", *sys.argv[1:]])
''')
        docker.chmod(0o755)
        command = [self.bash, str(self.root / "scripts/self-host.sh"), "update", "--image", self.new_image, "--yes"]
        with managed_process(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             cwd=self.base) as process:
            os.set_blocking(process.stdout.fileno(), False)
            deadline = time.monotonic() + 30
            while not switched.exists():
                self.assertIsNone(process.poll(), "Update exited before the switch")
                self.assertLess(time.monotonic(), deadline, "Update never reached the switch")
                try:
                    os.read(process.stdout.fileno(), 65536)
                except BlockingIOError:
                    time.sleep(0.01)
            process.stdout.close()
            closed.touch()
            process.wait(timeout=60)
        self.assertEqual(process.returncode, 17)
        log, = (self.base / "logs").glob("update-*.log")
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(log.parent.stat().st_mode), 0o700)
        self.assertIn("Container verwalino-app progress", log.read_text())
        self.assert_update_rollback(subprocess.CompletedProcess(command, process.returncode, "", log.read_text()))

    def test_update_log_name_ends_in_a_unique_id_and_log_suffix_on_host_mktemp(self):
        self.update_setup()
        self.assert_update_log_name()

    def test_update_log_name_ends_in_a_unique_id_and_log_suffix_on_bsd_and_gnu_mktemp(self):
        # Model BSD's trailing-X rule even on a host where mktemp accepts a suffix.
        self.update_setup()
        mktemp = Path(self.env["PATH"]) / "mktemp"
        host_mktemp = str(mktemp.resolve())
        mktemp.unlink()
        mktemp.write_text(f"#!{sys.executable}\n" + f'''\
import os, sys

template = sys.argv[-1]
if template.endswith("X"):
    os.execv({host_mktemp!r}, [{host_mktemp!r}, *sys.argv[1:]])
with os.fdopen(os.open(template, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"):
    pass
print(template)
''')
        mktemp.chmod(0o755)
        self.assert_update_log_name()

    def assert_update_log_name(self):
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log, = (self.base / "logs").iterdir()
        self.assertRegex(log.name, r"^update-\d{8}T\d{6}Z\.[A-Za-z0-9_]{6}\.log$")
        self.assertNotIn("XXXXXX", log.name)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(log.parent.stat().st_mode), 0o700)
        self.assertIn(f"Update-Protokoll: {log}\n", result.stdout)

    def test_update_preserves_read_only_config_mode_on_success(self):
        self.update_setup()
        self.config.chmod(0o400)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o400)
        self.assertTrue(all(c["env_mode"] == 0o400 for c in self.calls()))
        self.assertIn("VERWALINO_IMAGE=" + self.new_image + "\n", self.config.read_text())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])

    def test_update_preserves_read_only_config_mode_on_rollback(self):
        self.update_setup()
        self.config.chmod(0o400)
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139")
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"), config_mode=0o400)
        self.assertTrue(all(c["env_mode"] == 0o400 for c in self.calls()))

    def test_update_rollback_stops_lingering_migration_and_bootstrap_writers(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_LINGERING_WRITERS="migrate bootstrap inbox-worker",
                        FAKE_INBOX_CONTAINER="inbox-id", FAKE_DIRTY_SCHEMA="0139")
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"))
        self.assertTrue(any(c["args"][-5:] == ["stop", "app", "declaration-worker", "migrate", "bootstrap"] for c in self.calls()))
        self.assertEqual(sum(c["args"][-2:] == ["stop", "inbox-worker"] for c in self.calls()), 2)

    def test_update_health_failure_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.env["FAKE_DOCKER_FAIL"] = "health"
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"))

    def test_update_startup_failure_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.env["FAKE_DOCKER_FAIL"] = "app-ready"
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"))

    def test_update_config_switch_failure_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.config.chmod(0o400)
        binary = self.base / "doctor-bin/mv"
        binary.unlink()
        binary.write_text(f'''#!{sys.executable}
import os, sys
if sys.argv[-1] == os.environ["VERWALINO_CONFIG"]:
    with open(sys.argv[-2]) as source:
        if os.environ["FAKE_FAIL_IMAGE"] in source.read(): sys.exit(17)
os.execv("/bin/mv", ["mv", *sys.argv[1:]])
''')
        binary.chmod(0o755)
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"), config_mode=0o400)
        self.assertFalse(any(c["args"][-1] == "migrate" for c in self.calls()))

    def test_update_schema_mismatch_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.env["FAKE_MIGRATED_SCHEMA"] = "0138"
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"))

    def test_update_termination_after_migration_restores_the_backup_and_previous_image(self):
        self.update_setup()
        self.env["FAKE_MIGRATE_SIGNAL"] = "SIGTERM"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 143, result.stdout + result.stderr)
        self.assert_update_rollback(result)

    def test_update_hangup_during_migration_restores_and_reports_previous_state(self):
        self.update_setup()
        self.env["FAKE_MIGRATE_SIGNAL"] = "SIGHUP"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 129, result.stdout + result.stderr)
        self.assert_update_rollback(result)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertTrue(all(c["locked"] for c in self.calls()))

    def test_update_second_signal_at_cleanup_entry_does_not_skip_rollback(self):
        self.update_setup()
        script = self.root / "scripts/self-host.sh"
        sent = self.base / "second-signal"
        # Inject a second signal after cleanup captures the original status,
        # before its first trap command. Only the disposable script is changed.
        script.write_text(script.read_text().replace("    trap '' PIPE\n", '''    if [[ "$UPDATE_ACTIVE" = 1 ]]; then
        printf '%s\\n' "$SECOND_SIGNAL" > "$FAKE_SECOND_SIGNAL_SENT"
        kill -s "$SECOND_SIGNAL" "$$"
    fi
    trap '' PIPE
''', 1))
        self.env["FAKE_SECOND_SIGNAL_SENT"] = str(sent)
        for signum, code in (("SIGHUP", 129), ("SIGINT", 130), ("SIGTERM", 143)):
            with self.subTest(signal=signum):
                self.env.update(FAKE_MIGRATE_SIGNAL=signum, SECOND_SIGNAL=signum.removeprefix("SIG"))
                self.log.unlink(missing_ok=True)
                for archive in self.update_archives():
                    archive.unlink()
                result = self.run_script("update", "--image", self.new_image, "--yes")
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertEqual(sent.read_text().strip(), signum.removeprefix("SIG"))
                self.assert_update_rollback(result)

    def test_update_hangup_before_switch_reports_unchanged_data_and_stopped_app(self):
        self.update_setup()
        before = self.config.read_bytes()
        self.env.update(FAKE_INTERRUPT_STAGE="stop", FAKE_INTERRUPT_SIGNAL="SIGHUP")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 129, result.stdout + result.stderr)
        self.assertIn("Update vor der Umstellung unterbrochen. Konfiguration und Daten sind unverändert. Die App ist angehalten.", result.stderr)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.schema_state.read_text(), "0138")
        self.assertEqual(self.update_archives(), [])
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])

    def test_update_refuses_restore_leftovers_before_stopping_writers(self):
        self.update_setup()
        before = self.config.read_bytes()
        for leftover in ("hausverwaltung_previous", "hausverwaltung_restore", ".restore-retained"):
            with self.subTest(leftover=leftover):
                self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
                if leftover.startswith("hausverwaltung_"):
                    self.db_state.write_text(json.dumps({"hausverwaltung": "old data", leftover: "retained data"}))
                else:
                    (self.documents / leftover / "previous").mkdir(parents=True)
                self.log.unlink(missing_ok=True)
                result = self.run_script("update", "--image", self.new_image, "--yes")
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(leftover, result.stdout + result.stderr)
                if leftover.startswith("hausverwaltung_"):
                    self.assertRegex(result.stderr, rf"(?m)^.*{leftover}.*prüfen.*manuell.*$")
                self.assertFalse(any(set(c["args"]) & {"stop", "pack", "migrate"} for c in self.calls()))
                self.assertEqual(self.config.read_bytes(), before)
                self.assertEqual(self.schema_state.read_text(), "0138")
                self.assertEqual(self.update_archives(), [])
                self.assertFalse(Path(str(self.config) + ".lock").exists())
                self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])

    def test_update_unhealthy_or_restarting_app_explains_stop_then_update(self):
        self.update_setup()
        for state in ("running|unhealthy|app-id", "restarting||app-id"):
            with self.subTest(state=state):
                self.env["FAKE_CONTAINER_APP"] = state
                self.log.unlink(missing_ok=True)
                result = self.run_script("update", "--image", self.new_image, "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("bash scripts/self-host.sh stop", result.stderr)
                self.assertIn("und danach „update“ aus", result.stderr)
                self.assertIn("update", result.stderr)
                self.assertFalse(any(set(c["args"]) & {"pull", "stop", "pack", "migrate"} for c in self.calls()))

    def test_update_refuses_a_migration_downgrade_before_backup(self):
        self.update_setup()
        self.env["FAKE_IMAGE_TARGETS"] = json.dumps({self.old_image: "0138", self.new_image: "0137"})
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Migrationen auf ältere Versionen werden nicht unterstützt", result.stderr)
        self.assertTrue(any("pull" in c["args"] for c in self.calls()))
        self.assertFalse(any("pack" in c["args"] or "stop" in c["args"] for c in self.calls()))
        self.assertIn("VERWALINO_IMAGE=" + self.old_image + "\n", self.config.read_text())

    def test_update_refuses_with_a_message_when_the_new_image_release_target_cannot_be_read(self):
        self.update_setup()
        before = self.config.read_bytes()
        self.env["FAKE_IMAGE_TARGET"] = "missing"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Die Zielversion des Datenbankschemas für das neue Image konnte nicht gelesen werden.", result.stderr)
        self.assertTrue(any("pull" in c["args"] for c in self.calls()))
        self.assertFalse(any(set(c["args"]) & {"stop", "pack", "pg_dump"} or c["args"][-1] == "migrate" for c in self.calls()))
        self.assertEqual(self.update_archives(), [])
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])

    def test_update_failed_writer_stop_reports_without_restoring_data(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="stop", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Konfiguration und Daten sind unverändert", result.stderr)
        self.assertEqual(self.update_archives(), [])
        self.assertFalse(any("verify" in c["args"] or c["args"][-1] == "migrate" for c in self.calls()))
        self.assertIn("VERWALINO_IMAGE=" + self.old_image + "\n", self.config.read_text())

    def test_update_interrupt_before_switch_reports_stopped_app_and_unchanged_data(self):
        self.update_setup()
        before = self.config.read_bytes()
        for stage in ("stop", "writers"):
            with self.subTest(stage=stage):
                Path(self.env["FAKE_INTERRUPT_SENT"]).unlink(missing_ok=True)
                self.containers.write_text(json.dumps({"app": "running|healthy|app-id"}))
                self.env["FAKE_INTERRUPT_STAGE"] = stage
                result = self.run_script("update", "--image", self.new_image, "--yes")
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertIn("Update vor der Umstellung unterbrochen. Konfiguration und Daten sind unverändert. Die App ist angehalten.", result.stderr)
                self.assertIn("Führen Sie „start“ aus", result.stderr)
                self.assertEqual(self.config.read_bytes(), before)
                self.assertEqual(self.schema_state.read_text(), "0138")
                self.assertEqual(json.loads(self.containers.read_text())["app"], "exited||app-id")
                self.assertEqual(self.update_archives(), [])
                self.assertFalse(any("verify" in c["args"] for c in self.calls()))

    def test_update_interrupt_reports_when_cleanup_cannot_confirm_app_stopped(self):
        self.update_setup()
        self.env.update(FAKE_INTERRUPT_STAGE="stop", FAKE_DOCKER_FAIL="stop", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertIn("Konfiguration und Daten sind unverändert. Es ließ sich nicht bestätigen, dass die App angehalten ist.", result.stderr)
        self.assertIn("Prüfen Sie mit „status“ den Zustand, bevor Sie „start“ ausführen.", result.stderr)
        self.assertNotIn("unverändert. Die App ist angehalten. Führen Sie „start“ aus", result.stderr)
        self.assertEqual(self.update_archives(), [])

    def test_update_database_query_failure_explains_how_to_recover(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="psql", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("datenbank läuft nicht", result.stderr.lower())
        self.assertIn("Führen Sie vor dem Update „start“ oder „doctor“ aus", result.stderr)
        self.assertFalse(any("stop" in c["args"] or "pack" in c["args"] for c in self.calls()))

    def test_update_from_stopped_stack_skips_current_health_and_starts_database(self):
        self.update_setup()
        self.assertEqual(self.run_script("stop").returncode, 0)
        self.log.unlink()
        self.env.update(FAKE_DOCKER_FAIL="health", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any(c["image"] == self.old_image and "exec" in c["args"] and "app" in c["args"] for c in self.calls()))
        self.assertEqual(self.schema_state.read_text(), "0139")

    def test_update_same_digest_with_stopped_app_skips_current_health(self):
        self.update_setup()
        self.assertEqual(self.run_script("stop").returncode, 0)
        self.log.unlink()
        self.env.update(FAKE_DOCKER_FAIL="health", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.old_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Die App ist angehalten", result.stdout)
        self.assertNotIn("und ist betriebsbereit", result.stdout)
        self.assertFalse(any("exec" in c["args"] and "app" in c["args"] for c in self.calls()))

    def test_update_from_stopped_https_stack_restarts_caddy_after_app(self):
        self.update_setup(https=True)
        self.assertEqual(self.run_script("stop").returncode, 0)
        self.log.unlink()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = [c["args"] for c in self.calls()]
        app = next(i for i, a in enumerate(args) if "up" in a and a[-1] == "app")
        caddy = next(i for i, a in enumerate(args) if "up" in a and a[-1] == "caddy")
        self.assertLess(app, caddy)
        self.assertIn("https", args[caddy])
        self.assertEqual(json.loads(self.containers.read_text())["caddy"], "running|healthy|caddy-id")

    def test_update_proxy_restarts_app_without_caddy(self):
        self.update_setup()
        self.switch_to_proxy()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("VERWALINO_IMAGE=" + self.new_image + "\n", self.config.read_text())
        self.assertTrue(any("up" in c["args"] and c["args"][-1] == "app" for c in self.calls()))
        self.assert_no_bundled_proxy()

    def test_update_proxy_rolls_back_without_caddy(self):
        self.update_setup()
        self.switch_to_proxy()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139")
        self.assert_update_rollback(self.run_script("update", "--image", self.new_image, "--yes"))
        self.assert_no_bundled_proxy()

    def test_update_https_manual_recovery_command_restarts_caddy(self):
        self.update_setup(https=True)
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ROLLBACK_FAIL="pg_restore")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        command = next(line for line in result.stderr.splitlines() if line.startswith("env -u "))
        args = shlex.split(command)
        self.assertIn("https", args)
        self.assertEqual(args[-3:], ["db", "app", "caddy"])
        self.assertEqual(args[args.index("up"):],
                         ["up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "120", "db", "app", "caddy"])

    def assert_recovery_command_carries_the_mail_link_host(self, expected, **setup):
        self.update_setup(**setup)
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ROLLBACK_FAIL="pg_restore", FAKE_DIRTY_SCHEMA="0139")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        command = next(line for line in result.stderr.splitlines() if line.startswith("env -u "))
        self.assertIn(f"VERWALINO_PUBLIC_HOST={expected}", shlex.split(command))
        del self.env["FAKE_DOCKER_FAIL"], self.env["FAKE_ROLLBACK_FAIL"]
        self.env["VERWALINO_PUBLIC_HOST"] = "attacker.example"
        self.log.unlink(missing_ok=True)
        launched = run(shlex.split(command), env=self.env, text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        self.assertEqual({call["public_host"] for call in self.calls()}, {expected})

    def test_update_local_manual_recovery_command_carries_the_empty_mail_link_host(self):
        self.assert_recovery_command_carries_the_mail_link_host("")

    def test_update_https_manual_recovery_command_carries_the_domain_as_mail_link_host(self):
        self.assert_recovery_command_carries_the_mail_link_host("verwaltung.example.org", https=True)

    def test_update_final_doctor_blocker_reports_without_discarding_updated_data(self):
        self.update_setup()
        self.env["FAKE_DISK_AFTER_MIGRATION"] = "1"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Update abgeschlossen, aber „doctor“ hat Fehler gemeldet", result.stderr)
        self.assertIn("VERWALINO_IMAGE=" + self.new_image + "\n", self.config.read_text())
        self.assertFalse(any("verify" in c["args"] for c in self.calls()))
        self.assertEqual(self.schema_state.read_text(), "0139")
        self.assertTrue((self.documents / "later.pdf").exists())

    def test_update_pull_failure_preserves_config_and_makes_no_backup(self):
        self.update_setup()
        before = self.config.read_bytes()
        self.env["FAKE_DOCKER_FAIL"] = "pull"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(any("pull" in c["args"] for c in self.calls()))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.update_archives(), [])
        self.assertFalse(any("pack" in c["args"] or "stop" in c["args"] for c in self.calls()))

    def test_update_doctor_blocker_refuses_before_pull(self):
        self.update_setup()
        self.env["FAKE_DISK_DOCKER"] = "100"
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FEHLER", result.stdout)
        self.assertFalse(any("pull" in c["args"] or "pack" in c["args"] for c in self.calls()))

    def test_update_is_not_refused_by_the_proxy_subnet_check_on_a_started_installation(self):
        self.update_setup()
        own = [fake_network("verwalino_proxy", "172.30.97.0/28", compose="proxy"),
               fake_network("verwalino_backend", "172.18.0.0/16", compose="backend"),
               fake_network("verwalino_egress", "172.19.0.0/16", compose="egress")]
        self.env["FAKE_NETWORKS"] = json.dumps([fake_network("bridge", "172.17.0.0/16"), *own])
        result = self.run_script("update", "--image", self.old_image)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK Proxy-Subnetz: ", result.stdout)
        self.assertIn("Die Installation verwendet bereits", result.stdout)
        self.env["FAKE_NETWORKS"] = json.dumps([*own, fake_network("shop_default", "172.30.0.0/16")])
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FEHLER Proxy-Subnetz: ", result.stdout)
        self.assertIn("Update abgelehnt: „doctor“ hat Fehler gemeldet.", result.stderr)
        self.assertFalse(any(set(call["args"]) & {"pull", "pack"} for call in self.calls()))

    def test_update_same_digest_is_a_healthy_noop(self):
        self.update_setup()
        before = self.config.read_bytes()
        result = self.run_script("update", "--image", self.old_image)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Die Installation verwendet bereits", result.stdout)
        self.assertTrue(any("exec" in c["args"] and "app" in c["args"] for c in self.calls()))
        self.assertFalse(any(set(c["args"]) & {"pull", "pack", "stop", "up", "build"} for c in self.calls()))
        self.assertEqual(self.config.read_bytes(), before)
        self.env["FAKE_FAIL_IMAGE"] = self.old_image
        self.env["FAKE_DOCKER_FAIL"] = "health"
        self.assertNotEqual(self.run_script("update", "--image", self.old_image).returncode, 0)

    def test_update_failed_rollback_keeps_previous_config_and_reports_manual_recovery(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ROLLBACK_FAIL="pg_restore", FAKE_DIRTY_SCHEMA="0139", FAKE_CONTAINER_APP="")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Zurücksetzen fehlgeschlagen bei „", result.stderr)
        self.assertIn("Zustand der Installation:", result.stderr)
        self.assertIn("Containerstatus von app: nicht erstellt", result.stderr)
        self.assertIn("Starten Sie die App nicht", result.stderr)
        self.assertIn("Wiederherstellung vor der Umstellung fehlgeschlagen. Die bisherige Datenbank und die Dokumente sind unverändert", result.stderr)
        self.assertIn("Möglicherweise sind noch teilweise migrierte Daten vorhanden", result.stderr)
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])
        self.assert_restore_cleaned()
        self.assertTrue(any("discard-documents" in c["args"] for c in self.calls()))
        self.assertTrue(any(c["args"][-2:] == ["stop", "db"] for c in self.calls()))
        self.assertIn(str(self.update_archives()[0]), result.stderr)
        self.assertIn("VERWALINO_IMAGE=" + self.old_image + "\n", self.config.read_text())
        self.assertFalse(any("up" in c["args"] and c["args"][-1] == "app" for c in self.calls()))
        self.assertEqual(self.schema_state.read_text(), "0139")

    def test_update_failed_rollback_cutover_reports_state_and_retains_staged_data(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ROLLBACK_FAIL="swap-documents", FAKE_DIRTY_SCHEMA="0139")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Wiederherstellung bei der Umstellung fehlgeschlagen. Starten Sie die App nicht.", result.stderr)
        self.assertIn("Zustand der Installation:", result.stderr)
        self.assertIn("hausverwaltung=present", result.stderr)
        self.assertIn("hausverwaltung_restore=present", result.stderr)
        self.assertIn("hausverwaltung_previous=absent", result.stderr)
        self.assertIn("documents=rolled back", result.stderr)
        self.assert_restore_cleaned()
        self.assertTrue(list(self.documents.glob(".restore-*/documents/original.pdf")))
        self.assertFalse(any("discard-documents" in c["args"] for c in self.calls()))
        self.assertTrue(any(c["args"][-2:] == ["stop", "db"] for c in self.calls()))
        self.assertFalse(any("up" in c["args"] and c["args"][-1] == "app" for c in self.calls()))
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])

    def test_update_rollback_recovers_database_and_documents_after_partial_swap(self):
        self.update_setup()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139", FAKE_SWAP_FAIL="after-first-install")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Zurücksetzen fehlgeschlagen bei „restore“", result.stderr)
        self.assertIn("documents=rolled back", result.stderr)
        self.assertIn("hausverwaltung_previous=absent", result.stderr)
        self.assertEqual(json.loads(self.db_state.read_text()),
                         {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertTrue(list(self.documents.glob(".restore-*/documents/original.pdf")))
        self.assertIn("VERWALINO_IMAGE=" + self.old_image + "\n", self.config.read_text())
        self.assertTrue(all(c["locked"] for c in self.calls()))
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-update.*")), [])
        self.assert_restore_cleaned()
        self.assertFalse(any("up" in c["args"] and c["args"][-1] == "app" for c in self.calls()))

    def test_update_local_manual_recovery_starts_retained_image_without_rebuilding_or_migrating(self):
        self.update_setup(local=True)
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_FAIL_IMAGE=self.old_image,
                        FAKE_ROLLBACK_FAIL="pg_restore", FAKE_DIRTY_SCHEMA="0139")
        result = self.run_script("update", "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Zurücksetzen fehlgeschlagen bei „", result.stderr)
        command = next(line for line in result.stderr.splitlines() if line.startswith("env -u "))
        for key in SECRETS:
            secret = next(line.split("=", 1)[1] for line in self.config.read_text().splitlines() if line.startswith(key + "="))
            self.assertNotIn(secret, result.stdout + result.stderr)
        del self.env["FAKE_DOCKER_FAIL"], self.env["FAKE_ROLLBACK_FAIL"]
        archive, = self.update_archives()
        restored = self.run_script("restore", str(archive), "--yes")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.log.unlink()
        launched = run(shlex.split(command), env=self.env, text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        args, = [c["args"] for c in self.calls()]
        self.assertEqual(args[args.index("up"):],
                         ["up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "120", "db", "app"])
        self.assertNotIn("migrate", args)
        self.assertNotIn("build", args)
        self.assert_isolated([args])
        self.assertEqual(self.schema_state.read_text(), "0138")
        self.assertFalse((self.documents / "later.pdf").exists())

    def test_update_manual_recovery_command_reads_mail_settings_from_the_file_not_the_caller(self):
        self.update_setup()
        self.smtp_config(SMTP)
        configured_data = self.base / "other-disk"
        configured_data.mkdir()
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={configured_data}\n")
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ROLLBACK_FAIL="pg_restore", FAKE_DIRTY_SCHEMA="0139")
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        command = next(line for line in result.stderr.splitlines() if line.startswith("env -u "))
        self.assertNotIn(SMTP["HV_SMTP_PASSWORD"], result.stdout + result.stderr)
        del self.env["FAKE_DOCKER_FAIL"], self.env["FAKE_ROLLBACK_FAIL"]
        self.env.update(HV_SMTP_HOST="attacker.invalid", HV_SMTP_PORT="25", HV_SMTP_FROM="attacker@attacker.invalid",
                        HV_SMTP_SECURITY="starttls", HV_SMTP_USERNAME="attacker", HV_SMTP_PASSWORD="wrong",
                        HV_SMTP_TIMEOUT_SECONDS="5", VERWALINO_DATA_DIR="/wrong-disk")
        self.log.unlink()
        launched = run(shlex.split(command), env=self.env, text=True, capture_output=True, check=False, timeout=15)
        app, = [c for c in self.calls() if "up" in c["args"] and c["args"][-1] == "app"]
        self.assertEqual(app["smtp"], {key: value for key, value in SMTP.items() if key != "HV_SMTP_PASSWORD"})
        self.assertTrue(app["smtp_password_matches"])
        self.assertEqual(app["data_dir"], str(configured_data))
        self.assertEqual(launched.returncode, 0, launched.stderr)

    def test_update_backup_failure_leaves_app_stopped_and_config_unchanged(self):
        self.update_setup()
        before = self.config.read_bytes()
        self.env.update(FAKE_DOCKER_FAIL="pg_dump", FAKE_FAIL_IMAGE=self.old_image)
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Die App ist angehalten", result.stderr)
        self.assertTrue(any("pg_dump" in c["args"] for c in self.calls()))
        self.assertTrue(any(c["args"][-5:] == ["stop", "app", "declaration-worker", "migrate", "bootstrap"] for c in self.calls()))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.update_archives(), [])

    def test_update_local_build_retains_previous_image_for_rollback(self):
        self.update_setup(local=True)
        self.env.update(FAKE_FAIL_IMAGE=self.old_image, FAKE_DOCKER_FAIL="migrate", FAKE_DIRTY_SCHEMA="0139")
        result = self.run_script("update", "--yes")
        self.assert_update_rollback(result)
        args = [c["args"] for c in self.calls()]
        build = next(i for i, a in enumerate(args) if "build" in a)
        tags = [i for i, a in enumerate(args) if a[:2] == ["image", "tag"]]
        self.assertEqual(len(tags), 3)
        self.assertLess(tags[0], build)
        self.assertGreater(tags[-1], build)
        self.assertEqual(args[tags[-1]][-1], self.old_image)

    def test_update_local_build_failure_preserves_the_configured_image(self):
        self.update_setup(local=True)
        self.env.update(FAKE_DOCKER_FAIL="build")
        del self.env["FAKE_FAIL_IMAGE"]
        before = self.config.read_bytes()
        result = self.run_script("update", "--yes")
        self.assertNotEqual(result.returncode, 0)
        build = next(c for c in self.calls() if "build" in c["args"])
        self.assertTrue(build["image"].startswith("verwalino:update-"))
        self.assertEqual(build["config_image"], "verwalino:local")
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(any("stop" in c["args"] or "pack" in c["args"] for c in self.calls()))
        self.assertFalse(any(c["args"][:2] == ["image", "tag"] and c["args"][-1] == "verwalino:local" for c in self.calls()))

    def test_update_local_build_with_unchanged_schema_still_rebuilds_and_checks_health(self):
        self.update_setup(local=True)
        self.schema_state.write_text(RELEASE_TARGET)
        self.env.update(FAKE_IMAGE_TARGETS=json.dumps({self.old_image: RELEASE_TARGET}),
                        FAKE_MIGRATED_SCHEMA=RELEASE_TARGET)
        result = self.run_script("update", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any("build" in c["args"] for c in self.calls()))
        self.assertTrue(any(c["args"][:2] == ["image", "tag"] and c["args"][-1] == "verwalino:local" for c in self.calls()))
        self.assertIn(f"Aktualisiert: verwalino:local → verwalino:local, Migrationen: {RELEASE_TARGET} → {RELEASE_TARGET}", result.stdout)
        self.assertEqual(result.stdout.count("Zusammenfassung:"), 2)
        self.assertEqual(len(self.update_archives()), 1)

    def test_update_success_cleans_candidate_and_keeps_only_the_latest_rollback_tag(self):
        self.update_setup(local=True)
        self.env.update(FAKE_IMAGE_TARGETS=json.dumps({self.old_image: RELEASE_TARGET}),
                        FAKE_MIGRATED_SCHEMA=RELEASE_TARGET)
        self.image_tags.write_text(json.dumps(["verwalino:rollback-older", "verwalino:rollback-oldest", "other:keep"]))
        result = self.run_script("update", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tags = json.loads(self.image_tags.read_text())
        rollback_tags = [tag for tag in tags if tag.startswith("verwalino:rollback-")]
        self.assertEqual(len(rollback_tags), 1, tags)
        retained = rollback_tags[0]
        self.assertNotIn(retained, ("verwalino:rollback-older", "verwalino:rollback-oldest"))
        self.assertFalse(any(tag.startswith("verwalino:update-") for tag in tags))
        self.assertIn("verwalino:local", tags)
        self.assertIn("other:keep", tags)
        args = [c["args"] for c in self.calls()]
        candidate = next(c["image"] for c in self.calls() if "build" in c["args"])
        self.assertIn(["image", "rm", candidate], args)
        health = next(i for i, a in enumerate(args) if "exec" in a and "app" in a)
        removed = [i for i, a in enumerate(args) if a[:2] == ["image", "rm"]]
        self.assertTrue(removed)
        self.assertTrue(all(i > health for i in removed))

    def test_update_image_tag_in_use_warns_and_still_runs_final_doctor(self):
        self.update_setup(local=True)
        self.env.update(FAKE_IMAGE_TARGETS=json.dumps({self.old_image: RELEASE_TARGET}),
                        FAKE_MIGRATED_SCHEMA=RELEASE_TARGET, FAKE_IMAGE_IN_USE="verwalino:rollback-older")
        self.image_tags.write_text(json.dumps(["verwalino:rollback-older"]))
        result = self.run_script("update", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARN Update abgeschlossen, aber die lokalen Image-Tags konnten nicht bereinigt werden", result.stdout + result.stderr)
        self.assertIn("verwalino:rollback-older", json.loads(self.image_tags.read_text()))
        self.assertEqual(result.stdout.count("Zusammenfassung:"), 2)
        self.assertEqual(self.schema_state.read_text(), RELEASE_TARGET)
        self.assertFalse(any("pg_restore" in c["args"] for c in self.calls()))
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_update_requires_an_image_for_remote_config_and_confirmation(self):
        self.update_setup()
        for options in (("--yes",), ("--image", "latest", "--yes"), ("--image",), ("--unknown",)):
            with self.subTest(options=options):
                self.assertNotEqual(self.run_script("update", *options).returncode, 0)
                self.assertEqual(self.calls(), [])
        result = self.run_script("update", "--image", self.new_image, input="no\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any("pull" in c["args"] for c in self.calls()))

    def test_update_respects_the_installer_lock(self):
        self.update_setup()
        lock = Path(str(self.config) + ".lock")
        lock.mkdir()
        self.assertNotEqual(self.run_script("update", "--image", self.new_image, "--yes").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.assertTrue(lock.is_dir())

    def archive(self, config, **changes):
        manifest = {"format": "verwalino-selfhost", "format_version": 1, "schema_head": "0139",
                    "app_image": config["VERWALINO_IMAGE"], "created_at": "2026-10-30T12:00:00Z",
                    "config_fingerprint": self.fingerprint(config)}
        manifest.update(changes)
        documents = io.BytesIO()
        with tarfile.open(fileobj=documents, mode="w:gz") as tar:
            data = b"restored original"
            info = tarfile.TarInfo("nested/original.pdf")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        path = self.base / "input.tar"
        members = {"manifest.json": json.dumps(manifest).encode(), "db.dump": b"PGDMPsynthetic-dump",
                   "documents.tar.gz": documents.getvalue()}
        self.write_archive(path, members)
        return path, members

    def write_archive(self, path, members):
        with tarfile.open(path, "w") as tar:
            for name, content in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))

    def test_backup_archives_database_documents_and_nonsecret_manifest(self):
        config = self.init()
        output = self.base / "output with spaces"
        result = self.run_script("backup", "--out", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = list(output.glob("verwalino-backup-*.tar"))
        self.assertEqual(len(archives), 1)
        path = archives[0]
        self.assertRegex(path.name, r"^verwalino-backup-\d{8}T\d{6}Z\.tar$")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
        self.assertIn(str(path), result.stdout)
        self.assertIn(str(path.stat().st_size), result.stdout)
        with tarfile.open(path) as tar:
            self.assertEqual(set(tar.getnames()), {"db.dump", "documents.tar.gz", "manifest.json"})
            self.assertTrue(tar.extractfile("db.dump").read().startswith(b"PGDMP"))
            manifest_bytes = tar.extractfile("manifest.json").read()
            manifest = json.loads(manifest_bytes)
            with tarfile.open(fileobj=io.BytesIO(tar.extractfile("documents.tar.gz").read())) as docs:
                self.assertEqual(docs.extractfile("original.pdf").read(), b"synthetic original")
        self.assertEqual(manifest["format"], "verwalino-selfhost")
        self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(manifest["schema_head"], "0139")
        self.assertEqual(manifest["app_image"], config["VERWALINO_IMAGE"])
        self.assertRegex(manifest["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(manifest["config_fingerprint"], self.fingerprint(config))
        for key in SECRETS:
            self.assertNotIn(key.encode(), manifest_bytes)
            self.assertNotIn(config[key].encode(), path.read_bytes())
        args = [c["args"] for c in self.calls()]
        dump = next(a for a in args if "pg_dump" in a)
        self.assertEqual(dump[dump.index("exec"):],
                         ["exec", "-T", "db", "pg_dump", "-U", "app_migrator", "-d", "hausverwaltung", "-Fc"])
        self.assertLess(next(i for i, a in enumerate(args) if "pg_dump" in a),
                        next(i for i, a in enumerate(args) if "pack" in a))
        self.assertFalse(any("up" in a or "stop" in a for a in args))
        self.assert_isolated(args)

    def test_backup_defaults_to_private_checkout_backups_and_does_not_publish_failures(self):
        self.init()
        self.env["FAKE_DOCKER_FAIL"] = "pg_dump"
        self.assertNotEqual(self.run_script("backup").returncode, 0)
        self.assertEqual(list(self.base.glob("verwalino-backup-*")), [])
        self.assertEqual(list(self.base.glob(".verwalino-backup.*")), [])
        self.assertEqual(list((self.root / "backups").glob("*")), [])
        del self.env["FAKE_DOCKER_FAIL"]
        result = self.run_script("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.root / "backups"
        self.assertEqual(len(list(output.glob("verwalino-backup-*"))), 1)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
        self.assertEqual(list(self.base.glob("verwalino-backup-*")), [])

    def test_backup_refuses_checkout_root_and_git_ignores_private_outputs(self):
        self.init()
        result = self.run_script("backup", "--out", str(self.root / "."))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Wurzelverzeichnis der Installation", result.stderr)
        self.assertEqual(self.calls(), [])
        paths = ["backups/private.dump", "verwalino-backup-20261030T120000Z.tar", ".verwalino-backup.abcdef/db.dump"]
        for path in paths:
            ignored = run(["git", "check-ignore", "--no-index", path], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(ignored.returncode, 0, path)

    def test_backup_refuses_missing_or_ambiguous_schema_head(self):
        self.init()
        for schema in ("", "0122\n0139"):
            with self.subTest(schema=schema):
                self.env["FAKE_SCHEMA"] = schema
                result = self.run_script("backup")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Die aktuelle Version des Datenbankschemas fehlt oder ist nicht eindeutig.", result.stderr)
                self.assertFalse(any("pg_dump" in c["args"] for c in self.calls()))

    def test_backup_warns_on_chown_failure_and_copies_when_hardlink_is_denied(self):
        self.init()
        self.env["FAKE_CHOWN_DENIED"] = "1"
        binary = Path(self.env["PATH"].split(":")[0]) / "ln"
        binary.write_text('#!/bin/bash\nif [[ "$1" = */archive.tar ]]; then exit 1; fi\nexec /bin/ln "$@"\n')
        binary.chmod(0o755)
        result = self.run_script("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Warning:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(list((self.root / "backups").glob("*.tar"))), 1)

    def test_helper_reports_images_without_backup_support_without_traceback(self):
        self.init()
        self.env["FAKE_OLD_IMAGE"] = "1"
        result = self.run_script("backup")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("image predates backup support; update the image first", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_release_layout_holds_only_the_release_files_configuration_and_bound_data(self):
        files = {str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(files, set(RELEASE_ASSETS.values()))
        self.assertFalse((self.root / "backend").exists())
        self.config = self.root / ".env.selfhost"
        self.env.update(VERWALINO_CONFIG=str(self.config), FAKE_CREATE_BOUND_DATA="1")
        self.init()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        files = {str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(files, set(RELEASE_ASSETS.values()) | {
            ".env.selfhost", "infra/data/postgres/PG_VERSION", "infra/data/documents/original.pdf",
        })
        self.assertFalse((self.root / "backend").exists())

    def test_backup_on_the_release_layout_names_the_archive_it_wrote(self):
        self.init()
        result = self.run_script("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
        self.assertIn(f"Backup: {archive.resolve()} ", result.stdout)
        with tarfile.open(archive) as tar:
            self.assertEqual(set(tar.getnames()), {"db.dump", "documents.tar.gz", "manifest.json"})

    def test_restore_on_the_release_layout_brings_back_the_backed_up_state(self):
        self.init()
        backup = self.run_script("backup")
        self.assertEqual(backup.returncode, 0, backup.stderr)
        archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
        (self.documents / "original.pdf").write_bytes(b"changed after the backup")
        (self.documents / "later.pdf").write_bytes(b"written after the backup")
        self.db_state.write_text(json.dumps({"hausverwaltung": "changed after the backup"}))
        result = self.run_script("restore", str(archive), "--yes", input="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertFalse((self.documents / "later.pdf").exists())
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertEqual(list(self.documents.glob(".restore-*")), [])
        self.assert_restore_cleaned()

    def test_update_on_the_release_layout_gets_past_its_backup(self):
        self.update_setup()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Update vor der Umstellung fehlgeschlagen", result.stdout + result.stderr)
        archive, = self.update_archives()
        self.assertIn(f"Backup aufbewahrt unter {archive}", result.stdout)

    def archive_runs(self):
        """Every docker call that runs the archive module of the image, as the script made it."""
        return [call["args"] for call in self.calls()
                if "run" in call["args"] and "-m" in call["args"]
                and call["args"][call["args"].index("-m") + 1] == "app.selfhost_backup"]

    def test_restore_runs_every_archive_helper_with_its_exact_privileges_and_arguments(self):
        self.init()
        backup = self.run_script("backup")
        self.assertEqual(backup.returncode, 0, backup.stderr)
        archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
        restore = self.run_script("restore", str(archive), "--yes", input="")
        self.assertEqual(restore.returncode, 0, restore.stdout + restore.stderr)
        runs = self.archive_runs()
        actions = {args[args.index("app.selfhost_backup") + 1] for args in runs}
        self.assertLessEqual({"pack", "verify", "swap-documents"}, actions, "backup and restore must both be covered")
        for args in runs:
            with self.subTest(action=args[args.index("app.selfhost_backup") + 1]):
                run_at = args.index("run")
                service_at = args.index("app", run_at)
                switches, values = archive_run_options(args[run_at + 1:service_at])
                # A one-shot container without dependent services, running python as root
                # with only the two added capabilities, and one private bind at /backup.
                self.assertEqual(switches, ["--no-deps", "--rm", "-T"])
                volume, = values.pop("--volume")
                self.assertTrue(volume.startswith("/") and volume.endswith(":/backup"), volume)
                work_directory = Path(volume.removesuffix(":/backup"))
                if args[args.index("app.selfhost_backup") + 1] == "pack":
                    self.assertEqual(work_directory.parent.resolve(), (self.root / "backups").resolve())
                    self.assertTrue(work_directory.name.startswith(".verwalino-backup."), volume)
                else:
                    self.assertEqual(work_directory.parent.resolve(), self.config.parent.resolve())
                    self.assertTrue(work_directory.name.startswith(".env.verwalino-restore."), volume)
                self.assertEqual(values, {
                    "--user": ["0:0"], "--cap-add": ["CHOWN", "DAC_OVERRIDE"], "--entrypoint": ["python"],
                    "--env": [f"BACKUP_OWNER={os.getuid()}:{os.getgid()}"]})
                self.assertEqual(args[service_at + 1:service_at + 3], ["-m", "app.selfhost_backup"])
                # The module reads them as the work directory and the documents directory, in this order.
                self.assertEqual(args[-2:], ["/backup", "/data/documents"])

    def image_without_archive_module(self):
        self.env["FAKE_NO_ARCHIVE_MODULE"] = "1"

    def assert_image_named_without_archive_module(self, result, image):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Dieses Image unterstützt noch keine Backups. Aktualisieren Sie zuerst das Image.", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        # The image is asked after the failure, without privileges, network or mounts.
        probe, = [c["args"] for c in self.calls() if c["args"][:1] == ["run"] and "app.selfhost_backup" in c["args"][-1]]
        self.assertEqual(probe[:-1], [
            "run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "10001:10001",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--entrypoint", "python", image, "-c"])

    def test_backup_names_an_image_without_the_archive_module_and_writes_nothing(self):
        config = self.init()
        self.image_without_archive_module()
        result = self.run_script("backup")
        self.assert_image_named_without_archive_module(result, config["VERWALINO_IMAGE"])
        self.assertEqual(list((self.root / "backups").glob("*.tar")), [])

    def test_restore_names_an_image_without_the_archive_module_before_changing_anything(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.image_without_archive_module()
        result = self.run_script("restore", str(archive), "--yes")
        self.assert_image_named_without_archive_module(result, config["VERWALINO_IMAGE"])
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data"})
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertFalse(any({"up", "createdb", "stage-documents"} & set(c["args"]) for c in self.calls()))
        self.assert_restore_cleaned()

    def test_update_names_an_image_without_the_archive_module_before_stopping_the_app(self):
        self.update_setup()
        before = self.config.read_bytes()
        self.image_without_archive_module()
        result = self.run_script("update", "--image", self.new_image, "--yes")
        self.assert_image_named_without_archive_module(result, self.old_image)
        self.assertFalse(any("stop" in c["args"] for c in self.calls()))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.update_archives(), [])

    def test_a_failing_image_probe_does_not_blame_the_image(self):
        self.init()
        self.env.update(FAKE_NO_ARCHIVE_MODULE="1", FAKE_DOCKER_FAIL="--pull")
        result = self.run_script("backup")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("predates backup support", result.stderr)
        self.assertNotIn("unterstützt noch keine Backups", result.stderr)
        self.assertEqual(list((self.root / "backups").glob("*.tar")), [])

    def test_a_refusal_by_the_archive_module_is_not_blamed_on_the_image(self):
        config = self.init()
        archive, _ = self.archive(config, schema_head="9999")
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(
            result.stderr,
            r"Das Backup hat den Datenbankstand 9999, das gewählte Image reicht nur bis \d{4}\. "
            r"Stellen Sie es mit einem Image wieder her, das mindestens den Datenbankstand 9999 hat\.",
        )
        self.assertNotIn("predates backup support", result.stderr)
        self.assertNotIn("unterstützt noch keine Backups", result.stderr)

    def test_restore_refuses_running_writers_before_any_changes(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env["FAKE_RUNNING"] = "running-app-id"
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bash scripts/self-host.sh stop", result.stderr)
        self.assert_restore_writer_probe()

    def test_restore_refuses_active_inbox_worker_before_any_changes(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.containers.write_text(json.dumps({"inbox-worker": "running||inbox-id"}))
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bash scripts/self-host.sh stop", result.stderr)
        self.assert_restore_writer_probe()

    def test_restore_refuses_restarting_and_paused_writers(self):
        config = self.init()
        archive, _ = self.archive(config)
        for state in ("restarting", "paused"):
            with self.subTest(state=state):
                self.env.update(FAKE_STATE=state, FAKE_RUNNING="app-id")
                self.log.unlink(missing_ok=True)
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assert_restore_writer_probe()

    def assert_restore_writer_probe(self):
        self.assert_legacy_volume_lookups_then_ps(
            "--all", "--status", "running", "--status", "restarting", "--status", "paused", "--quiet",
            "app", "declaration-worker", "migrate", "bootstrap", "inbox-worker",
        )

    def test_restore_uses_image_target(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env["FAKE_IMAGE_TARGET"] = "0122"
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("das gewählte Image reicht nur bis 0122", result.stderr)
        self.assertFalse(any("up" in c["args"] for c in self.calls()))
        self.env["FAKE_IMAGE_TARGET"] = "0140"
        archive, _ = self.archive(config, schema_head="0140")
        self.env["FAKE_RESTORED_SCHEMA"] = "0140"
        self.assertEqual(self.run_script("restore", str(archive), "--yes").returncode, 0)

    def test_restore_refuses_newer_unknown_or_foreign_archives_before_starting_db(self):
        config = self.init()
        newer_head = f"{int(RELEASE_TARGET) + 1:04d}"
        for changes, message in [({"schema_head": newer_head}, f"datenbankstand {newer_head}"),
                                 ({"schema_head": "unknown"}, "schema"),
                                 ({"format": "foreign"}, "manifest"),
                                 ({"format_version": 2}, "format")]:
            with self.subTest(changes=changes):
                archive, _ = self.archive(config, **changes)
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr.lower())
                self.assertFalse(any("up" in c["args"] for c in self.calls()))

    def test_restore_refuses_missing_members_and_unsafe_documents(self):
        config = self.init()
        path, members = self.archive(config)
        for missing in members:
            with self.subTest(missing=missing):
                self.write_archive(path, {k: v for k, v in members.items() if k != missing})
                self.assertNotEqual(self.run_script("restore", str(path), "--yes").returncode, 0)
        unsafe = io.BytesIO()
        with tarfile.open(fileobj=unsafe, mode="w:gz") as tar:
            info = tarfile.TarInfo("../../escape")
            tar.addfile(info, io.BytesIO())
        members["documents.tar.gz"] = unsafe.getvalue()
        self.write_archive(path, members)
        self.assertNotEqual(self.run_script("restore", str(path), "--yes").returncode, 0)
        self.assertFalse(any("up" in c["args"] for c in self.calls()))
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")

    def test_restore_recreates_database_replaces_documents_and_stops_db(self):
        config = self.init()
        archive, _ = self.archive(config, schema_head="0122")
        self.env["FAKE_RESTORED_SCHEMA"] = "0122"
        result = self.run_script("restore", str(archive), "--yes", input="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("bash scripts/self-host.sh start", result.stdout)
        args = [c["args"] for c in self.calls()]
        stages = ["ps", "target", "verify", "up", "--list", "createdb", "--single-transaction", "SELECT version_num FROM alembic_version", "stage-documents", "ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_previous", "ALTER DATABASE hausverwaltung_restore RENAME TO hausverwaltung", "swap-documents", "DROP DATABASE hausverwaltung_previous", "discard-documents", "stop"]
        positions = [next(i for i, a in enumerate(args) if stage in a) for stage in stages]
        self.assertEqual(positions, sorted(positions))
        for a in args:
            if "up" in a or "stop" in a:
                self.assertEqual(a[-1], "db")
            if "pg_restore" in a and "--list" not in a:
                self.assertEqual(a[a.index("exec"):], ["exec", "-T", "db", "pg_restore", "-U", "app_migrator",
                                                      "-d", "hausverwaltung_restore", "--exit-on-error", "--single-transaction"])
            self.assertNotIn("dropdb", a)
            if "createdb" in a:
                self.assertEqual(a[a.index("exec"):], ["exec", "-T", "db", "createdb", "-U", "app_migrator", "-T", "template0", "hausverwaltung_restore"])
            if a[-1].startswith(("ALTER DATABASE", "DROP DATABASE")):
                self.assertEqual(a[a.index("exec"):], ["exec", "-T", "db", "psql", "-X", "--set", "ON_ERROR_STOP=1", "-U", "app_migrator", "-d", "postgres", "-Atc", a[-1]])
        documents_at_drop = json.loads((self.base / "drop-documents.json").read_text())
        temporary = next(path.split("/")[0] for path in documents_at_drop if path.startswith(".restore-"))
        self.assertIn(f"{temporary}/previous/original.pdf", documents_at_drop)
        self.assertIn("nested/original.pdf", documents_at_drop)
        moves = [json.loads(line) for line in (self.base / "document-moves.jsonl").read_text().splitlines()]
        self.assertEqual(moves, [["original.pdf", f"{temporary}/previous/original.pdf"], [f"{temporary}/documents/nested", "nested"]])
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertEqual(list(self.documents.glob(".restore-*")), [])
        self.assertFalse((self.documents / "original.pdf").exists())
        self.assertEqual((self.documents / "nested/original.pdf").read_bytes(), b"restored original")
        self.assert_restore_cleaned()
        self.assert_isolated(args)

    def test_restore_warns_on_configuration_change_and_requires_confirmation(self):
        config = self.init()
        archive, _ = self.archive(config, config_fingerprint="f" * 64)
        for answer in ("", "no\n"):
            result = self.run_script("restore", str(archive), input=answer)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("fingerprint differs", result.stderr)
            self.assertFalse(any("up" in c["args"] for c in self.calls()))
        result = self.run_script("restore", str(archive), input="restore\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_restore_without_live_database_installs_scratch_without_previous_rename_or_drop(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.db_state.write_text('{}')
        result = self.run_script("restore", str(archive), "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = [call["args"][-1] for call in self.calls() if "psql" in call["args"]]
        self.assertIn("ALTER DATABASE hausverwaltung_restore RENAME TO hausverwaltung", sql)
        self.assertNotIn("ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_previous", sql)
        self.assertNotIn("DROP DATABASE hausverwaltung_previous", sql)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertEqual((self.documents / "nested/original.pdf").read_bytes(), b"restored original")
        self.assertEqual(list(self.documents.glob(".restore-*")), [])

    def test_restore_refuses_leftover_document_directory_before_creating_scratch_database(self):
        config = self.init()
        archive, _ = self.archive(config)
        previous = self.documents / ".restore-x/previous"
        previous.mkdir(parents=True)
        (previous / "retained.pdf").write_bytes(b"previous original")
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".restore-x", result.stderr)
        self.assertIn("verify the live data, then remove the directory, then retry", result.stderr)
        self.assertFalse(any("createdb" in call["args"] for call in self.calls()))
        self.assertEqual((previous / "retained.pdf").read_bytes(), b"previous original")
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data"})

    def test_restore_without_live_database_rolls_back_an_incomplete_document_swap(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.db_state.write_text('{}')
        self.env["FAKE_SWAP_FAIL"] = "after-aside"
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung_restore": "restored data"})
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertIn("Es gab keine vorherige Datenbank", result.stderr)
        self.assertIn("documents=rolled back", result.stderr)
        self.assertNotIn("bisherige Datenbank wurde bereits gelöscht", result.stderr)

    def test_restore_without_live_database_keeps_completed_swap_if_document_cleanup_fails(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.db_state.write_text('{}')
        self.env["FAKE_DOCKER_FAIL"] = "discard-documents"
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertEqual((self.documents / "nested/original.pdf").read_bytes(), b"restored original")
        self.assertIn("Es gab keine vorherige Datenbank. Die wiederhergestellten Daten bleiben aktiv.", result.stderr)
        self.assertIn("bash scripts/self-host.sh start", result.stderr)
        self.assertNotIn("SQL zur Wiederherstellung", result.stderr)

    def test_restore_pre_cutover_failures_preserve_old_data_and_clean_scratch(self):
        config = self.init()
        archive, _ = self.archive(config)
        for failure in ("createdb", "--single-transaction", "stage-documents"):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                self.env["FAKE_DOCKER_FAIL"] = failure
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("wiederhergestellt", result.stdout)
                self.assertIn("Die bisherige Datenbank und die Dokumente sind unverändert", result.stderr)
                self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data"})
                self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
                self.assertTrue(any("stop" in c["args"] for c in self.calls()))
                self.assertFalse(any("dropdb" in c["args"] and c["args"][-1] == "hausverwaltung" for c in self.calls()))
                if failure != "createdb":
                    cleanup = next(c["args"] for c in self.calls() if "dropdb" in c["args"])
                    self.assertEqual(cleanup[cleanup.index("exec"):], ["exec", "-T", "db", "dropdb", "-U", "app_migrator", "--if-exists", "hausverwaltung_restore"])

    def test_restore_rejects_dump_manifest_schema_mismatch_before_cutover(self):
        config = self.init()
        archive, _ = self.archive(config)
        for schema in ("0122", "", "0122\n0139"):
            with self.subTest(schema=schema):
                self.env["FAKE_RESTORED_SCHEMA"] = schema
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stimmt nicht mit dem Manifest überein", result.stderr)
                self.assertIn("Die bisherige Datenbank und die Dokumente sind unverändert", result.stderr)
                self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data"})

    def test_restore_database_cutover_failures_roll_back_and_keep_staged_documents(self):
        config = self.init()
        archive, _ = self.archive(config)
        for failure in ("ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_previous",
                        "ALTER DATABASE hausverwaltung_restore RENAME TO hausverwaltung",
                        "swap-documents", "DROP DATABASE hausverwaltung_previous"):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                for path in self.documents.glob(".restore-*"):
                    shutil.rmtree(path)
                self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
                self.env["FAKE_DOCKER_FAIL"] = failure
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
                self.assertIn("hausverwaltung=present", result.stderr)
                self.assertIn("hausverwaltung_previous=absent", result.stderr)
                self.assertIn("Starten Sie die App nicht", result.stderr)
                self.assert_restore_cleaned()
                self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
                staged = [path for path in self.documents.glob(".restore-*") if (path / "documents/nested/original.pdf").exists()]
                self.assertTrue(staged)
                self.assertTrue(any(str(path / "documents") in result.stderr for path in staged))
                self.assertFalse(any("discard-documents" in call["args"] for call in self.calls()))

    def test_restore_document_move_failures_put_previous_documents_back(self):
        config = self.init()
        archive, _ = self.archive(config)
        (self.documents / ".hidden").write_bytes(b"hidden original")
        (self.documents / "nested").mkdir()
        (self.documents / "nested/original.pdf").write_bytes(b"old nested original")
        for failure in ("after-first-aside", "after-aside", "after-first-install"):
            with self.subTest(failure=failure):
                for path in self.documents.glob(".restore-*"):
                    shutil.rmtree(path)
                self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
                self.env["FAKE_SWAP_FAIL"] = failure
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
                self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
                self.assertEqual((self.documents / ".hidden").read_bytes(), b"hidden original")
                self.assertEqual((self.documents / "nested/original.pdf").read_bytes(), b"old nested original")
                self.assertTrue(any((path / "documents/nested/original.pdf").read_bytes() == b"restored original" for path in self.documents.glob(".restore-*")))
                self.assertIn("documents=rolled back", result.stderr)
                self.assertNotIn("sensitive path", result.stderr)

    def test_restore_interruption_after_first_rename_recovers_old_database(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env["FAKE_SIGNAL_AFTER"] = "ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_previous"
        for signal in ("SIGHUP", "SIGINT", "SIGTERM"):
            with self.subTest(signal=signal):
                for path in self.documents.glob(".restore-*"):
                    shutil.rmtree(path)
                self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
                self.env["FAKE_SIGNAL"] = signal
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
                self.assertTrue(any((path / "documents/nested/original.pdf").exists() for path in self.documents.glob(".restore-*")))
                self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")

    def test_restore_failure_after_first_rename_rolls_back_with_closed_stderr(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env["FAKE_DOCKER_FAIL"] = "ALTER DATABASE hausverwaltung_restore RENAME TO hausverwaltung"
        result = self.run_script("restore", str(archive), "--yes", stderr_closed=True)
        self.assertNotEqual(result.returncode, 0)
        calls = [call["args"] for call in self.calls()]
        rollback = ["exec", "-T", "db", "psql", "-X", "--set", "ON_ERROR_STOP=1", "-U", "app_migrator",
                    "-d", "postgres", "-Atc", "ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung"]
        self.assertIn(rollback, [args[args.index("exec"):] for args in calls if "exec" in args])
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertTrue(any("stop" in args for args in calls))
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_restore_document_failure_rolls_back_with_a_broken_stderr_pipe(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env["FAKE_SWAP_FAIL"] = "after-aside"
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = self.run_script("restore", str(archive), "--yes", stderr=writer)
        finally:
            os.close(writer)
        self.assertNotEqual(result.returncode, 0)
        sql = [call["args"][-1] for call in self.calls() if "psql" in call["args"]]
        self.assertIn("ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore", sql)
        self.assertIn("ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung", sql)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "old data", "hausverwaltung_restore": "restored data"})
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_restore_refuses_previous_database_before_changing_data(self):
        config = self.init()
        archive, _ = self.archive(config)
        databases = {"hausverwaltung": "old data", "hausverwaltung_previous": "earlier data"}
        self.db_state.write_text(json.dumps(databases))
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("hausverwaltung_previous ist bereits vorhanden", result.stderr)
        self.assertIn("Prüfen Sie vor der Wiederherstellung", result.stderr)
        self.assertIn(".restore-*", result.stderr)
        self.assertEqual(json.loads(self.db_state.read_text()), databases)
        self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")
        self.assertFalse(any("createdb" in call["args"] or "pg_restore" in call["args"] or "stage-documents" in call["args"] for call in self.calls()))

    def test_restore_failed_database_rollback_reports_exact_state_and_manual_sql(self):
        config = self.init()
        archive, _ = self.archive(config)
        for failure, live, scratch in (("ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore", "present", "absent"),
                                       ("ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung", "absent", "present")):
            with self.subTest(failure=failure):
                for path in self.documents.glob(".restore-*"):
                    shutil.rmtree(path)
                self.db_state.write_text(json.dumps({"hausverwaltung": "old data"}))
                self.env.update(FAKE_DOCKER_FAIL=failure, FAKE_SWAP_FAIL="after-aside")
                result = self.run_script("restore", str(archive), "--yes")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Automatisches Zurücksetzen fehlgeschlagen", result.stderr)
                self.assertIn("hausverwaltung=" + live, result.stderr)
                self.assertIn("hausverwaltung_restore=" + scratch, result.stderr)
                self.assertIn("hausverwaltung_previous=present", result.stderr)
                self.assertIn("ALTER DATABASE hausverwaltung RENAME TO hausverwaltung_restore;", result.stderr)
                self.assertIn("ALTER DATABASE hausverwaltung_previous RENAME TO hausverwaltung;", result.stderr)
                self.assertEqual(json.loads(self.db_state.read_text())["hausverwaltung_previous"], "old data")
                self.assertEqual((self.documents / "original.pdf").read_bytes(), b"synthetic original")

    def test_restore_failed_document_rollback_names_both_retained_directories(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env.update(FAKE_DOCKER_FAIL="rollback-documents", FAKE_SWAP_FAIL="after-aside")
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Automatisches Zurücksetzen fehlgeschlagen", result.stderr)
        temporary, = self.documents.glob(".restore-*")
        self.assertIn(str(temporary / "documents"), result.stderr)
        self.assertIn(str(temporary / "previous"), result.stderr)
        self.assertEqual((temporary / "previous/original.pdf").read_bytes(), b"synthetic original")
        self.assertEqual((temporary / "documents/nested/original.pdf").read_bytes(), b"restored original")

    def test_restore_interruption_after_database_drop_keeps_restored_data_and_previous_documents(self):
        config = self.init()
        archive, _ = self.archive(config)
        self.env.update(FAKE_SIGNAL_AFTER="DROP DATABASE hausverwaltung_previous", FAKE_SIGNAL="SIGHUP")
        result = self.run_script("restore", str(archive), "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.db_state.read_text()), {"hausverwaltung": "restored data"})
        self.assertEqual((self.documents / "nested/original.pdf").read_bytes(), b"restored original")
        temporary, = self.documents.glob(".restore-*")
        self.assertEqual((temporary / "previous/original.pdf").read_bytes(), b"synthetic original")
        self.assertIn("bisherige Datenbank wurde bereits gelöscht", result.stderr)
        self.assertIn(str(temporary), result.stderr)
        self.assertIn("Prüfen Sie die aktive Datenbank und die Dokumente. Entfernen Sie danach", result.stderr)
        self.assertIn("bash scripts/self-host.sh start", result.stderr)
        self.assertNotIn("SQL zur Wiederherstellung", result.stderr)
        self.assertNotIn("ALTER DATABASE", result.stderr)

    def test_backup_keeps_existing_output_directory_permissions(self):
        self.init()
        output = self.base / "shared backups"
        output.mkdir(mode=0o755)
        result = self.run_script("backup", "--out", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o755)

    def test_init_generates_distinct_secrets_and_private_file_without_docker(self):
        config = self.init()
        self.assertFalse(any(key.startswith("HV_SMTP_") for key in config))
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertEqual(config["VERWALINO_MODE"], "local")
        self.assertEqual(config["VERWALINO_PORT"], TEST_PORT)
        self.assertEqual(config["VERWALINO_IMAGE"], "verwalino:local")
        values = [config[key] for key in SECRETS]
        self.assertEqual(len(set(values)), len(SECRETS))
        for value in values:
            self.assertRegex(value, r"^[a-f0-9]{64}$")
        self.assertEqual(self.calls(), [])

    def test_repeat_init_preserves_bytes_and_never_prints_secrets(self):
        config = self.init("--https", "verwaltung.example.org")
        before = self.config.read_bytes()
        result = self.run_script("init")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config.read_bytes(), before)
        for key in SECRETS:
            self.assertNotIn(config[key], result.stdout + result.stderr)
        self.assertNotEqual(self.run_script("init", "--port", "19000").returncode, 0)
        self.assertEqual(self.config.read_bytes(), before)

    def test_busy_port_refuses_init_and_start_before_mutating_docker(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            result = self.run_script("init", "--port", str(port))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Port {port} ist bereits belegt", result.stderr)
            self.assertFalse(self.config.exists())
            self.assertEqual(self.calls(), [])
        self.init("--port", str(port))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", port))
            listener.listen()
            result = self.run_script("start")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Port {port} ist bereits belegt", result.stderr)
            self.assert_legacy_volume_lookups_then_ps("--status", "running", "--quiet", "app")

    def assert_legacy_volume_lookups_then_ps(self, *options):
        pgdata, documents, containers = [call["args"] for call in self.calls()]
        self.assertEqual([pgdata, documents], LEGACY_VOLUME_LOOKUPS)
        self.assertEqual(containers[0], "compose")
        self.assertEqual(containers[containers.index("--profile"):], ["--profile", "ops", "ps", *options])
        self.assert_isolated([containers])

    def test_init_and_start_succeed_when_default_port_is_occupied(self):
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", 18080))
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise
            else:
                listener.listen()
            self.init()
            result = self.run_script("start")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Verwalino ist bereit:", result.stdout)

    def test_separate_installations_get_fresh_secrets(self):
        first = self.init()
        self.config.unlink()
        second = self.init()
        for key in SECRETS:
            self.assertNotEqual(first[key], second[key])

    def test_invalid_inputs_do_not_create_configuration(self):
        for args in [("--https", "http://example.org"), ("--https", "*.example.org"),
                     ("--https", "127.0.0.1"), ("--https", "a..example.org"),
                     ("--https", "example.org:443"), ("--https", "example.org\nEVIL=1"),
                     ("--port", "0"), ("--port", "65536"), ("--port", "abc"),
                     ("--image", "example/app:latest"), ("--unknown", "x"), ("--port",)]:
            with self.subTest(args=args):
                result = self.run_script("init", *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.config.exists())
                self.assertEqual(self.calls(), [])

    def test_symlinks_and_public_configuration_are_rejected(self):
        target = self.base / "target"
        target.write_text("do not overwrite")
        self.config.symlink_to(target)
        self.assertNotEqual(self.run_script("init").returncode, 0)
        self.assertEqual(target.read_text(), "do not overwrite")
        self.config.unlink()
        self.init()
        self.config.chmod(0o644)
        self.assertNotEqual(self.run_script("start").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_missing_configuration_and_unknown_commands_do_not_invoke_docker(self):
        for args in [("start",), ("status",), ("stop",), ("destroy",), ("start", "--force")]:
            self.assertNotEqual(self.run_script(*args).returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_config_is_data_not_shell_and_duplicate_keys_are_rejected(self):
        original = self.init()
        before = self.config.read_text()
        for extra in [f"SESSION_SECRET={original['SESSION_SECRET']}\n", "EVIL=$(touch marker)\n",
                      "VERWALINO_DOMAIN=$(touch marker)\n"]:
            self.config.write_text(before + extra)
            self.assertNotEqual(self.run_script("start").returncode, 0)
            self.assertFalse((self.base / "marker").exists())
            self.assertEqual(self.calls(), [])

    def test_hosted_app_settings_remain_unknown_installer_keys(self):
        self.init()
        before = self.config.read_text()
        for setting in ("HV_DEPLOYMENT_MODE=hosted", "HV_PUBLIC_HOST=app.example.org",
                        "HV_ALLOWED_HOSTS=app.example.org,127.0.0.1"):
            with self.subTest(setting=setting):
                self.config.write_text(before + setting + "\n")
                result = self.run_script("start")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unbekannter Konfigurationsschlüssel", result.stderr)
                self.assertEqual(self.calls(), [])

    def test_local_start_builds_migrates_then_starts_app_without_https(self):
        self.init()
        # Caller environment must not replace protected configuration or enable profiles.
        self.env.update(VERWALINO_IMAGE="attacker:latest", COMPOSE_PROFILES="https",
                        MIGRATOR_PASSWORD="attacker", VERWALINO_COOKIE_SECURE="true")
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        args = [call["args"] for call in calls]
        build = next(i for i, a in enumerate(args) if "build" in a)
        migrate = next(i for i, a in enumerate(args) if "migrate" in a)
        app = next(i for i, a in enumerate(args) if "up" in a and a[-1] == "app")
        self.assertLess(build, migrate)
        stopped_app = next(i for i, a in enumerate(args) if a[-3:] == ["stop", "app", "declaration-worker"])
        self.assertLess(stopped_app, migrate)
        self.assertLess(migrate, app)
        worker = next(i for i, a in enumerate(args) if "up" in a and a[-1] == "declaration-worker")
        self.assertLess(app, worker)
        for call in calls:
            self.assertEqual(call["image"], "verwalino:local")
            self.assertEqual(call["secure"], "false")
            self.assertEqual(call["hosts"], "localhost,127.0.0.1")
            self.assertNotIn("https", call["args"])
            self.assertIsNone(call["profiles"])
            self.assertFalse(call["caller_secret_used"])
            self.assertEqual(call["smtp"], {key: "" for key in SMTP if key != "HV_SMTP_PASSWORD"})
            self.assertTrue(call["smtp_password_matches"])
        self.assertIn(f"http://127.0.0.1:{TEST_PORT}", result.stdout)
        self.assert_isolated(args)

    def test_start_initializes_only_the_bound_documents_directory_before_starting_the_runtime(self):
        self.init()
        ownership = ["run", "--rm", "--no-deps", "-T", "--user", "0:0", "--cap-add", "CHOWN",
                     "--entrypoint", "chown", "app", "10001:10001", "/data/documents"]
        for _ in range(2):
            with self.subTest(start=_):
                self.log.unlink(missing_ok=True)
                result = self.run_script("start")
                self.assertEqual(result.returncode, 0, result.stderr)
                invocations = [call["args"] for call in self.calls()]
                runs = [(index, args[args.index("run"):]) for index, args in enumerate(invocations)
                        if args[0] == "compose" and "run" in args]
                (index, argv), = [(index, argv) for index, argv in runs if "--entrypoint" in argv]
                self.assertEqual(argv, ownership)
                self.assertLess(next(i for i, args in enumerate(invocations) if "build" in args), index)
                self.assertLess(index, next(i for i, args in enumerate(invocations) if "up" in args and args[-1] == "app"))
                self.assert_isolated(invocations)

    def test_failed_documents_ownership_step_prevents_runtime_start(self):
        self.init()
        self.env["FAKE_DOCKER_FAIL"] = "chown"
        result = self.run_script("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Verwalino ist bereit", result.stdout)
        self.assertFalse(any("up" in call["args"] and call["args"][-1] in ("app", "declaration-worker")
                             for call in self.calls()))

    def test_start_reports_default_and_configured_data_paths_and_ignores_the_caller(self):
        self.env["VERWALINO_DATA_DIR"] = "/wrong-disk"
        self.assertNotIn("VERWALINO_DATA_DIR", self.init())
        before = self.config.read_text()
        custom = self.base / "other-disk"
        custom.mkdir()
        for value, data_dir in [(None, self.root / "infra/data"), ("", self.root / "infra/data"), (str(custom), custom)]:
            with self.subTest(value=value):
                self.config.write_text(before if value is None else before + f"VERWALINO_DATA_DIR={value}\n")
                self.log.unlink(missing_ok=True)
                result = self.run_script("start")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Datenverzeichnis: {data_dir}\n", result.stdout)
                self.assertIn(f"PostgreSQL: {data_dir}/postgres\n", result.stdout)
                self.assertIn(f"Dokumente: {data_dir}/documents\n", result.stdout)
                self.assertNotIn("/wrong-disk", result.stdout)
                self.assertEqual({call["data_dir"] for call in self.calls() if call["args"][0] == "compose"},
                                 {value or ""})

    def test_invalid_data_path_is_refused_before_docker(self):
        self.init()
        before = self.config.read_text()
        for value in ("relative/data", "/has space", "/has\ttab", "/has:colon", "/has$dollar"):
            with self.subTest(value=value):
                self.config.write_text(before + f"VERWALINO_DATA_DIR={value}\n")
                result = self.run_script("start")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("VERWALINO_DATA_DIR", result.stderr)
                self.assertEqual(self.calls(), [])

    def mounting_calls(self):
        # Compose commands that start a container and so mount the data directories.
        return [call for call in self.calls()
                if call["args"][0] == "compose" and ("run" in call["args"] or "up" in call["args"])]

    def test_start_creates_the_default_bound_directories_before_any_compose_command_mounts_them(self):
        self.init()
        data_dir = self.root / "infra/data"
        self.assertFalse(data_dir.exists())
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in data_dir.iterdir()), ["documents", "postgres"])
        self.assertEqual(list((data_dir / "postgres").iterdir()) + list((data_dir / "documents").iterdir()), [])
        mounting = self.mounting_calls()
        self.assertTrue(mounting)
        for call in mounting:
            self.assertEqual(call["bound"], {"postgres": True, "documents": True}, call["args"])

    def test_start_creates_the_two_subdirectories_of_an_existing_configured_directory_and_keeps_their_content(self):
        self.init()
        data_dir = self.base / "other-disk"
        (data_dir / "documents").mkdir(parents=True)
        (data_dir / "documents/one.pdf").write_bytes(b"synthetic")
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={data_dir}\n")
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                self.log.unlink(missing_ok=True)
                result = self.run_script("start")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(path.name for path in data_dir.iterdir()), ["documents", "postgres"])
                self.assertEqual((data_dir / "documents/one.pdf").read_bytes(), b"synthetic")
                self.assertEqual(list((data_dir / "postgres").iterdir()), [])
                self.assertFalse((self.root / "infra/data").exists())
                self.assertTrue(self.mounting_calls())
                for call in self.mounting_calls():
                    self.assertEqual(call["bound"], {"postgres": True, "documents": True}, call["args"])

    def test_missing_configured_data_directory_refuses_start_and_restore_before_compose_and_is_not_created(self):
        archive, _ = self.archive(self.init())
        missing = self.base / "unmounted-disk"
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={missing}\n")
        for command in (("start",), ("restore", str(archive), "--yes")):
            with self.subTest(command=command[0]):
                self.log.unlink(missing_ok=True)
                result = self.run_script(*command)
                self.assertNotEqual(result.returncode, 0)
                for item in (str(missing), "existiert nicht", "nichts geändert", "vor dem Befehl"):
                    self.assertIn(item, result.stderr)
                # Only the legacy volume lookups of the preceding check may reach Docker.
                self.assertEqual([call["args"] for call in self.calls()], LEGACY_VOLUME_LOOKUPS)
                self.assertFalse(missing.exists())
                self.assertFalse((self.root / "infra/data").exists())
                self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_restore_on_a_fresh_installation_creates_the_bound_directories_before_compose_mounts_them(self):
        archive, _ = self.archive(self.init(), schema_head="0122")
        self.env["FAKE_RESTORED_SCHEMA"] = "0122"
        data_dir = self.root / "infra/data"
        self.assertFalse(data_dir.exists())
        result = self.run_script("restore", str(archive), "--yes", input="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in data_dir.iterdir()), ["documents", "postgres"])
        mounting = self.mounting_calls()
        self.assertTrue(mounting)
        for call in mounting:
            self.assertEqual(call["bound"], {"postgres": True, "documents": True}, call["args"])

    def test_legacy_volumes_refuse_every_data_command_before_compose_on_missing_or_empty_postgres(self):
        self.init()
        archive = self.base / "input.tar"
        archive.touch()
        data_dir = self.root / "infra/data"
        project = "com.docker.compose.project=verwalino"
        volumes = [{"name": f"legacy_{kind}", "labels": [project, f"com.docker.compose.volume={kind}"]}
                   for kind in ("pgdata", "documents")]
        for postgres_exists in (False, True):
            if postgres_exists:
                (data_dir / "postgres").mkdir(parents=True)
                (data_dir / "documents").mkdir()
                (data_dir / "documents/one.pdf").touch()
            for existing in (volumes[:1], volumes[1:], volumes):
                self.env["FAKE_VOLUMES"] = json.dumps(existing)
                for command in [("start",), ("admin", "--org", "Test", "--email", "admin@example.org", "--password-stdin"),
                                ("backup",), ("restore", str(archive), "--yes"), ("update", "--yes")]:
                    with self.subTest(command=command[0], postgres_exists=postgres_exists, volumes=existing):
                        self.log.unlink(missing_ok=True)
                        result = self.run_script(*command, input="long-enough-password\n" if command[0] == "admin" else None)
                        self.assertNotEqual(result.returncode, 0)
                        for item in [str(data_dir), "Ein Start würde mit einer leeren Datenbank beginnen.",
                                     "nichts geändert", "DEPLOY.md", "bash scripts/self-host.sh move-data",
                                     *(volume["name"] for volume in existing)]:
                            self.assertIn(item, result.stderr)
                        calls = [call["args"] for call in self.calls()]
                        self.assertEqual(calls, LEGACY_VOLUME_LOOKUPS)
                        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_unrelated_volumes_do_not_block_start_and_populated_postgres_allows_legacy_volumes(self):
        self.init()
        data_dir = self.base / "custom-data"
        data_dir.mkdir()
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={data_dir}\n")
        self.env["FAKE_VOLUMES"] = json.dumps([
            {"name": "unrelated_pgdata", "labels": ["com.docker.compose.project=other", "com.docker.compose.volume=pgdata"]},
            {"name": "proxy", "labels": ["com.docker.compose.project=verwalino", "com.docker.compose.volume=caddy_data"]},
        ])
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.env["FAKE_VOLUMES"] = json.dumps([
            {"name": "legacy_pgdata", "labels": ["com.docker.compose.project=verwalino", "com.docker.compose.volume=pgdata"]},
        ])
        postgres = data_dir / "postgres"
        self.assertTrue(postgres.is_dir())
        (postgres / ".populated").touch()
        self.log.unlink()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call["args"][:2] == ["volume", "ls"] for call in self.calls()))
        (postgres / ".populated").unlink()
        postgres.chmod(0)
        try:
            if not os.access(postgres, os.R_OK | os.X_OK):
                result = self.run_script("start")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(any(call["args"][:2] == ["volume", "ls"] for call in self.calls()))
        finally:
            postgres.chmod(0o700)

    def test_inherited_noglob_cannot_hide_empty_postgres_from_the_legacy_volume_guard(self):
        self.init()
        (self.root / "infra/data/postgres").mkdir(parents=True)
        self.env.update(SHELLOPTS="noglob", FAKE_VOLUMES=json.dumps([
            {"name": "legacy_pgdata", "labels": ["com.docker.compose.project=verwalino", "com.docker.compose.volume=pgdata"]},
        ]))
        result = self.run_script("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Ein Start würde mit einer leeren Datenbank beginnen.", result.stderr)
        self.assertFalse(any(call["args"][0] == "compose" for call in self.calls()))

    # ---- move-data: from the named volumes into the data directory (issue #1416) ----
    PGDATA_VOLUME, DOCUMENTS_VOLUME = "verwalino_pgdata", "verwalino_documents"
    IDENTIFIER_SQL = "SELECT system_identifier FROM pg_control_system()"
    MOVE_NO_OWNERS = ("Das Dateisystem des Datenverzeichnisses speichert keine Eigentümer (wie bei Docker unter macOS). "
                      "Eigentümer und Gruppe werden beim Vergleich ausgelassen.")
    # The options of every docker run that touches the data: nothing pulled, no network, no capability beyond ownership and modes.
    MOVE_TOOL_FLAGS = ["--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "0:0", "--cap-drop", "ALL",
                       "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER", "--cap-add", "FSETID",
                       "--security-opt", "no-new-privileges"]

    @property
    def data(self):
        return self.root / "infra/data"

    @staticmethod
    def owner_key(path):
        # The fake keys its ownership overlay by the resolved parent directory and the entry's own name.
        path = Path(path)
        return os.path.join(os.path.realpath(path.parent), path.name)

    def tree(self, root):
        """What a directory holds, by relative path: type, mode, owner, size, content hash or link target, mtime."""
        overlay_file = Path(self.env.get("FAKE_OWNERS", os.devnull))
        overlay = json.loads(overlay_file.read_text()) if overlay_file.is_file() else {}
        entries = {}
        for path in [root, *sorted(root.rglob("*"))]:
            info = path.lstat()
            uid, gid = overlay.get(self.owner_key(path), [info.st_uid, info.st_gid])
            kind = ("link" if path.is_symlink() else "dir" if path.is_dir() else "file" if path.is_file() else "special")
            detail = (os.readlink(path) if kind == "link"
                      else hashlib.sha256(path.read_bytes()).hexdigest() if kind == "file" else None)
            entries[str(path.relative_to(root))] = (
                kind, None if kind == "link" else stat.S_IMODE(info.st_mode), uid, gid,
                info.st_size if kind == "file" else None, detail, info.st_mtime_ns)
        return entries

    def legacy_setup(self, db="running"):
        """An installation whose database and documents live in two named volumes, as the last release with them left it.

        Returns the two volume directories. The fake docker shows the ownership a root-run program sets
        (70 for the database, 10001 for the documents) and answers the lookups of the volumes."""
        self.init()
        postgres, documents = (self.base / "volumes" / name for name in (self.PGDATA_VOLUME, self.DOCUMENTS_VOLUME))
        for directory in (postgres / "base/1", postgres / "pg_wal", documents / "2024/Mieter Müller", documents / "leer"):
            directory.mkdir(parents=True)
        content = {
            postgres / "PG_VERSION": b"16\n", postgres / "base/1/1259": bytes(range(256)) * 16,
            postgres / ".s.hidden": b"hidden database file", postgres / "pg_wal/000000010000000000000001": b"\0" * 4096,
            documents / "legacy-original.pdf": b"%PDF legacy original", documents / ".hidden-document": b"hidden",
            documents / "2024/Mieter Müller/Mietvertrag Müller.pdf": b"%PDF contract " * 100,
        }
        for path, data in content.items():
            path.write_bytes(data)
        (postgres / "PG_VERSION").chmod(0o600)
        (documents / "legacy-original.pdf").chmod(0o640)
        (postgres / "base").chmod(0o700)
        (documents / "leer").chmod(0o750)
        os.symlink("PG_VERSION", postgres / "version-link")
        os.symlink("/var/lib/postgresql/elsewhere", postgres / "dangling-link")
        postgres.chmod(0o700)
        documents.chmod(0o755)
        owners = {}
        for root, owner in ((postgres, [70, 70]), (documents, [10001, 10001])):
            for number, path in enumerate(sorted([root, *root.rglob("*")], key=lambda item: -len(item.parts))):
                os.utime(path, ns=(1_700_000_000_000_000_000 + number * 1_000_003, 1_700_000_100_000_000_000 + number * 1_000_007),
                         follow_symlinks=False)
                owners[self.owner_key(path)] = owner
        self.env.update(
            FAKE_OWNERS=str(self.base / "owners.json"),
            FAKE_VOLUMES=json.dumps([
                {"name": name, "labels": ["com.docker.compose.project=verwalino", f"com.docker.compose.volume={kind}"]}
                for name, kind in ((self.PGDATA_VOLUME, "pgdata"), (self.DOCUMENTS_VOLUME, "documents"))]),
            FAKE_VOLUME_DIRS=json.dumps({self.PGDATA_VOLUME: str(postgres), self.DOCUMENTS_VOLUME: str(documents)}),
            FAKE_VOLUME_USERS=json.dumps({self.PGDATA_VOLUME: ["db"], self.DOCUMENTS_VOLUME: ["app", "declaration-worker"]}))
        Path(self.env["FAKE_OWNERS"]).write_text(json.dumps(owners))
        self.containers.write_text(json.dumps({} if db == "running" else {"db": "exited||db-id"}))
        return postgres, documents

    @staticmethod
    def compose_tail(args):
        return args[args.index("--profile") + 2:] if args[0] == "compose" else None

    def move_tool_calls(self, action):
        return [call["args"] for call in self.calls() if call["args"][0] == "run" and "--mount" in call["args"]
                and "-c" in call["args"] and call["args"][call["args"].index("-c") + 2] == action]

    def assert_move_data_changed_nothing(self, volumes, before):
        self.assertFalse(self.data.exists())
        self.assertEqual(before, [self.tree(volume) for volume in volumes])
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def assert_data_directory_empty_again(self):
        # The two directories the installation uses are what the installer's own mkdir made them: empty, never
        # chowned or emptied by the cleanup. The staging directory is gone.
        for name in ("postgres", "documents"):
            with self.subTest(directory=name):
                self.assertEqual(list((self.data / name).iterdir()), [])
                self.assertEqual(stat.S_IMODE((self.data / name).stat().st_mode), 0o700)
                self.assertNotIn(self.owner_key(self.data / name), json.loads(Path(self.env["FAKE_OWNERS"]).read_text()))
        self.assertFalse((self.data / ".move-data").exists())

    @contextlib.contextmanager
    def environment(self, **values):
        saved = dict(self.env)
        self.env.update(values)
        try:
            yield
        finally:
            self.env.clear()
            self.env.update(saved)

    def reset_move_data_run(self):
        # A new run on the same fixture: no copy, no backup, no stale ownership of the removed copy.
        owners_file = Path(self.env["FAKE_OWNERS"])
        prefix = os.path.realpath(self.data)
        owners_file.write_text(json.dumps({key: owner for key, owner in json.loads(owners_file.read_text()).items()
                                           if not key.startswith(prefix + os.sep)}))
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.root / "backups", ignore_errors=True)
        self.containers.write_text("{}")
        self.schema_state.write_text("0139")
        self.log.unlink(missing_ok=True)
        Path(self.env["FAKE_INTERRUPT_SENT"]).unlink(missing_ok=True)
        Path(self.env["FAKE_DB_UP_MARKER"]).unlink(missing_ok=True)

    def test_move_data_is_listed_in_the_help_and_accepts_no_arguments(self):
        result = self.run_script("--help")
        self.assertRegex(result.stdout, r"(?m)^  move-data +\S")
        self.legacy_setup()
        for arguments in (("--yes",), ("now",), ("",)):
            with self.subTest(arguments=arguments):
                result = self.run_script("move-data", *arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Dieser Befehl akzeptiert keine zusätzlichen Argumente.", result.stderr)
                self.assertEqual(self.calls(), [])
                self.assertFalse(self.data.exists())

    def test_move_data_takes_the_installer_lock(self):
        self.legacy_setup()
        lock = Path(str(self.config) + ".lock")
        lock.mkdir()
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Ein anderer Vorgang läuft bereits", result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertTrue(lock.is_dir())

    def test_move_data_refuses_a_data_directory_that_already_holds_data_and_changes_nothing(self):
        volumes = self.legacy_setup()
        volumes_before = [self.tree(volume) for volume in volumes]
        custom = self.base / "other-disk"
        for configured in (None, custom):
            data = custom if configured else self.data
            if configured:
                custom.mkdir()
                with self.config.open("a") as config:
                    config.write(f"VERWALINO_DATA_DIR={custom}\n")
            for populated in ("postgres/PG_VERSION", "documents/one.pdf", "documents/.hidden", "postgres/base/1/file"):
                with self.subTest(data=str(data), populated=populated):
                    shutil.rmtree(data / populated.split("/")[0], ignore_errors=True)
                    (data / populated).parent.mkdir(parents=True)
                    (data / populated).write_bytes(b"synthetic")
                    before = (self.tree(data / "postgres") if (data / "postgres").exists() else None,
                              self.tree(data / "documents") if (data / "documents").exists() else None)
                    self.log.unlink(missing_ok=True)
                    result = self.run_script("move-data")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f"Abbruch: Das Datenverzeichnis {data} enthält bereits Daten "
                                  f"({data}/postgres oder {data}/documents ist nicht leer oder nicht lesbar).", result.stderr)
                    self.assertIn("Es wurde nichts geändert.", result.stderr)
                    # The data directory is judged before Docker is asked anything.
                    self.assertEqual(self.calls(), [])
                    self.assertEqual(before, (self.tree(data / "postgres") if (data / "postgres").exists() else None,
                                              self.tree(data / "documents") if (data / "documents").exists() else None))
                    self.assertEqual(volumes_before, [self.tree(volume) for volume in volumes])
                    self.assertFalse((self.root / "backups").exists())
                    self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_move_data_refuses_an_unreadable_postgres_directory_as_data(self):
        self.legacy_setup()
        (self.data / "postgres").mkdir(parents=True)
        (self.data / "postgres").chmod(0)
        self.addCleanup((self.data / "postgres").chmod, 0o700)
        if os.access(self.data / "postgres", os.R_OK | os.X_OK):
            self.skipTest("the process can read a directory without permissions")
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("enthält bereits Daten", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_move_data_refuses_a_missing_configured_data_directory_before_docker(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        missing = self.base / "unmounted-disk"
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={missing}\n")
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        for item in (str(missing), "existiert nicht", "nichts geändert", "vor dem Befehl"):
            self.assertIn(item, result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse(missing.exists())
        self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def test_move_data_refuses_without_exactly_one_volume_of_each_kind_and_changes_nothing(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        project = "com.docker.compose.project=verwalino"
        pgdata = {"name": self.PGDATA_VOLUME, "labels": [project, "com.docker.compose.volume=pgdata"]}
        documents = {"name": self.DOCUMENTS_VOLUME, "labels": [project, "com.docker.compose.volume=documents"]}
        second = {"name": "verwalino_pgdata_2", "labels": [project, "com.docker.compose.volume=pgdata"]}
        for existing, message in (
                ([], "Abbruch: Es gibt kein Docker-Volume pgdata des Projekts verwalino; es gibt nichts zu verschieben."),
                ([documents], "Abbruch: Es gibt kein Docker-Volume pgdata des Projekts verwalino; es gibt nichts zu verschieben."),
                ([pgdata], f"Abbruch: Das Docker-Volume {self.PGDATA_VOLUME} ist vorhanden, aber das Volume documents des Projekts "
                           "verwalino fehlt.\nDatenbank und Dokumente werden nur gemeinsam verschoben"),
                ([pgdata, second, documents], "Abbruch: Es gibt mehrere Docker-Volumes pgdata des Projekts verwalino "
                                              f"({self.PGDATA_VOLUME}, verwalino_pgdata_2)")):
            with self.subTest(volumes=[volume["name"] for volume in existing]):
                self.env["FAKE_VOLUMES"] = json.dumps(existing)
                self.log.unlink(missing_ok=True)
                result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn("Es wurde nichts geändert.", result.stderr)
                self.assertEqual([call["args"] for call in self.calls()], LEGACY_VOLUME_LOOKUPS)
                self.assert_move_data_changed_nothing(volumes, before)

    def test_move_data_refuses_when_the_database_container_is_gone_or_not_on_the_volume(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        gone = ("Abbruch: Der Datenbank-Container (Dienst db) der Installation existiert nicht mehr, "
                "zum Beispiel nach docker compose down.")
        elsewhere = f"Abbruch: Der Datenbank-Container (Dienst db) nutzt das Docker-Volume {self.PGDATA_VOLUME} nicht."
        for name, setting, message in (
                ("gone", {"FAKE_CONTAINER_DB": ""}, gone),
                ("elsewhere", {"FAKE_VOLUME_USERS": json.dumps({self.PGDATA_VOLUME: [], self.DOCUMENTS_VOLUME: ["app"]})}, elsewhere)):
            with self.subTest(case=name), self.environment(**setting):
                self.log.unlink(missing_ok=True)
                result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn("Es wurde nichts geändert.", result.stderr)
                if name == "gone":
                    self.assertIn("Starten Sie die Installation einmal mit dem Installer und der Compose-Datei des Releases, "
                                  "mit dem sie installiert wurde", result.stderr)
                # Only questions: no container is started, stopped or created, and no database of its own is brought up.
                for call in self.calls():
                    self.assertNotIn((self.compose_tail(call["args"]) or [""])[0], {"start", "stop", "up", "run", "exec"})
                self.assert_move_data_changed_nothing(volumes, before)

    def test_move_data_backs_up_stops_copies_verifies_and_starts_in_that_order(self):
        postgres, documents = volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(self.MOVE_NO_OWNERS, result.stdout)
        calls = self.calls()
        args = [call["args"] for call in calls]
        archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
        image = "verwalino:local"
        tails = [self.compose_tail(a) for a in args]

        def first(predicate):
            found = [index for index, a in enumerate(args) if predicate(a)]
            self.assertTrue(found)
            return found[0]
        project = "label=com.docker.compose.project=verwalino"
        stop_database = first(lambda a: self.compose_tail(a) == ["stop", "db"])
        steps = {
            "volumes": first(lambda a: a[:2] == ["volume", "ls"]),
            "database container": first(lambda a: self.compose_tail(a) is not None and self.compose_tail(a)[:1] == ["ps"] and a[-1] == "db"),
            "nobody else uses the volumes": first(lambda a: a == ["ps", "--quiet", "--filter", f"volume={self.DOCUMENTS_VOLUME}"]),
            "identifier before": first(lambda a: self.IDENTIFIER_SQL in a),
            "dump": first(lambda a: "pg_dump" in a),
            "pack": first(lambda a: a[0] == "run" and "app.selfhost_backup" in a),
            "stop writers": first(lambda a: self.compose_tail(a) == ["stop", "app", "declaration-worker", "migrate", "bootstrap"]),
            "stop database": stop_database,
            "nothing runs on the volumes": next(index for index, a in enumerate(args) if index > stop_database
                                                and a == ["ps", "--quiet", "--filter", f"volume={self.DOCUMENTS_VOLUME}"]),
            "probe owners": first(lambda a: a in self.move_tool_calls("probe")),
            "copy": first(lambda a: a in self.move_tool_calls("copy")),
            "verify": first(lambda a: a in self.move_tool_calls("verify")),
            "place": first(lambda a: a in self.move_tool_calls("place")),
            "start database": first(lambda a: (self.compose_tail(a) or [""])[0] == "up" and a[-1] == "db"),
            "migrate": first(lambda a: a[-1] == "migrate"),
            "start app": first(lambda a: (self.compose_tail(a) or [""])[0] == "up" and a[-1] == "app"),
            "identifier after": max(index for index, a in enumerate(args) if self.IDENTIFIER_SQL in a),
            "health": first(lambda a: (self.compose_tail(a) or [""])[0] == "exec" and "app" in a),
        }
        self.assertEqual(list(steps.values()), sorted(steps.values()), steps)
        self.assertEqual(len([a for a in args if self.IDENTIFIER_SQL in a]), 2)
        # Both volumes are asked about before anything changes, the first time for every container, then for the project's.
        for volume in (self.PGDATA_VOLUME, self.DOCUMENTS_VOLUME):
            lookups = [index for index, a in enumerate(args) if a[:1] == ["ps"] and "--all" not in a and f"volume={volume}" in a]
            self.assertEqual([args[index] for index in lookups[:2]], [
                ["ps", "--quiet", "--filter", f"volume={volume}"],
                ["ps", "--quiet", "--filter", f"volume={volume}", "--filter", project]])
            self.assertLess(lookups[1], steps["identifier before"])
        # Neither up nor run creates a container before the copy: a database started on the empty directory would fill it.
        # Until the copy is placed both directories of the installation stay empty, so that start still refuses.
        for index in range(steps["place"] + 1):
            self.assertNotIn((tails[index] or [""])[0], {"up", "run"}, args[index])
            self.assertIn(calls[index]["data_entries"]["postgres"], (None, 0))
            self.assertIn(calls[index]["data_entries"]["documents"], (None, 0))
        self.assertGreater(calls[steps["start database"]]["data_entries"]["postgres"], 0)
        self.assertGreater(calls[steps["start database"]]["data_entries"]["documents"], 0)
        # The documents of the backup come from the named volume, read-only, at a path of their own.
        pack = args[steps["pack"]]
        self.assertEqual(pack[0], "run")
        self.assertEqual(pack[1:13], ["--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "0:0",
                                      "--cap-drop", "ALL", "--cap-add", "CHOWN"])
        self.assertEqual([pack[i + 1] for i, option in enumerate(pack) if option == "--mount"],
                         [f"type=volume,src={self.DOCUMENTS_VOLUME},dst=/legacy/documents,readonly,volume-nocopy"])
        self.assertEqual(pack[pack.index("--env") + 1], f"BACKUP_OWNER={os.getuid()}:{os.getgid()}")
        self.assertEqual(pack[pack.index("--entrypoint") + 1:pack.index("--entrypoint") + 3], ["python", image])
        self.assertEqual(pack[pack.index("-m") + 1:pack.index("-m") + 4], ["app.selfhost_backup", "pack", "0139"])
        self.assertEqual(pack[-2:], ["/backup", "/legacy/documents"])
        self.assertFalse(any(a[0] == "compose" and "pack" in a for a in args))
        # The probe uses the staging directory alone; both volumes are mounted read-only during copy and verification.
        # The verification writes nothing, and the placement moves the verified copies onto the two empty directories.
        probe, = self.move_tool_calls("probe")
        copy, = self.move_tool_calls("copy")
        verify, = self.move_tool_calls("verify")
        place, = self.move_tool_calls("place")
        self.assertEqual(self.move_tool_calls("clean"), [])
        sources = [f"type=volume,src={self.PGDATA_VOLUME},dst=/from/postgres,readonly,volume-nocopy",
                   f"type=volume,src={self.DOCUMENTS_VOLUME},dst=/from/documents,readonly,volume-nocopy"]
        staged = ["/from/postgres", "/to/.move-data/postgres", "/from/documents", "/to/.move-data/documents"]
        for call, suffix, mounts, arguments in (
                (probe, "", [], ["probe", "/to/.move-data"]),
                (copy, "", sources, ["copy", *staged]), (verify, ",readonly", sources, ["verify", *staged]),
                (place, "", [], ["place", "/to/.move-data", "/to", "documents", "postgres"])):
            self.assertEqual(call[:len(self.MOVE_TOOL_FLAGS) + 1], ["run", *self.MOVE_TOOL_FLAGS])
            self.assertEqual(sorted(call[i + 1] for i, option in enumerate(call) if option == "--mount"),
                             sorted([*mounts, f"type=bind,src={self.data},dst=/to{suffix}"]))
            self.assertEqual(call[call.index("--entrypoint") + 1:call.index("--entrypoint") + 3], ["python", image])
            self.assertEqual(call[call.index("-c") + 2:], arguments)
        # Every container that mounts a volume is stopped; the installation's other services are left alone.
        stops = [tail for tail in tails[:steps["start database"]] if tail and tail[0] == "stop"]
        self.assertEqual(stops, [["stop", "app", "declaration-worker", "migrate", "bootstrap"], ["stop", "db"]])
        self.assertIn(["ps", "--all", "--quiet", "inbox-worker"], tails)
        # The data directory holds exactly what the volumes held, with owner, mode, links and times; nothing is left staged.
        self.assertEqual(self.tree(self.data / "postgres"), before[0])
        self.assertEqual(self.tree(self.data / "documents"), before[1])
        self.assertFalse((self.data / ".move-data").exists())
        self.assertEqual(sorted(path.name for path in self.data.iterdir()), ["documents", "postgres"])
        self.assertEqual(before, [self.tree(volume) for volume in volumes])
        self.assertEqual(self.tree(self.data / "postgres")["PG_VERSION"][2:4], (70, 70))
        self.assertEqual(self.tree(self.data / "documents")["legacy-original.pdf"][2:4], (10001, 10001))
        # Nothing is removed or recreated by name: the volumes stay.
        for a in args:
            self.assertFalse({"rm", "down", "prune", "-v", "--volumes"} & set(a), a)
            self.assertNotEqual(a[:2], ["volume", "rm"])
        self.assert_isolated(args)
        # The backup is an ordinary archive of the volumes, not of the empty directory.
        with tarfile.open(archive) as tar:
            self.assertEqual(set(tar.getnames()), {"db.dump", "documents.tar.gz", "manifest.json"})
            self.assertEqual(json.loads(tar.extractfile("manifest.json").read())["schema_head"], "0139")
            with tarfile.open(fileobj=io.BytesIO(tar.extractfile("documents.tar.gz").read())) as docs:
                self.assertEqual(set(docs.getnames()), {"legacy-original.pdf", ".hidden-document", "2024", "2024/Mieter Müller",
                                                        "2024/Mieter Müller/Mietvertrag Müller.pdf", "leer"})
                self.assertEqual(docs.extractfile("legacy-original.pdf").read(), b"%PDF legacy original")
        for line in (f"Backup: {archive.resolve()} ",
                     f"Die Daten wurden in das Datenverzeichnis {self.data} verschoben.\n",
                     f"Backup vor dem Verschieben: {archive.resolve()}\n",
                     f"Die Docker-Volumes {self.PGDATA_VOLUME} und {self.DOCUMENTS_VOLUME} bestehen unverändert weiter "
                     "und werden nicht mehr benutzt. Der Installer entfernt sie nie; wann Sie sie entfernen können, steht in "
                     "DEPLOY.md, Abschnitt Existing installations with named volumes.\n"):
            self.assertIn(line, result.stdout)
        self.assertIn(f"Verwalino ist bereit: http://127.0.0.1:{TEST_PORT}", result.stdout)
        self.assertEqual(list(self.base.glob(".env.verwalino-*")), [])
        self.assertEqual(list((self.root / "backups").glob(".verwalino-backup.*")), [])
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        # The installer's own restore accepts the archive.
        self.containers.write_text(json.dumps({service: f"exited||{service}-id" for service in (
            "app", "db", "declaration-worker", "migrate", "bootstrap")}))
        restore = self.run_script("restore", str(archive), "--yes", input="")
        self.assertEqual(restore.returncode, 0, restore.stdout + restore.stderr)

    def test_move_data_starts_a_stopped_database_with_start_and_waits_for_it(self):
        self.legacy_setup(db="exited")
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tails = [self.compose_tail(call["args"]) for call in self.calls()]
        started = tails.index(["start", "db"])
        ready = next(i for i, tail in enumerate(tails) if tail and tail[:4] == ["exec", "-T", "db", "pg_isready"])
        dump = next(i for i, tail in enumerate(tails) if tail and "pg_dump" in tail)
        self.assertLess(started, ready)
        self.assertLess(ready, dump)
        self.assertEqual(tails.count(["start", "db"]), 1)

    def test_move_data_does_not_start_a_database_that_is_running(self):
        self.legacy_setup()
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(["start", "db"], [self.compose_tail(call["args"]) for call in self.calls()])

    def test_move_data_copies_into_the_configured_data_directory(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        custom = self.base / "other-disk"
        custom.mkdir()
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={custom}\n")
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"Die Daten wurden in das Datenverzeichnis {custom} verschoben.", result.stdout)
        self.assertEqual([self.tree(custom / "postgres"), self.tree(custom / "documents")], before)
        self.assertFalse(self.data.exists())

    def test_move_data_stops_before_anything_is_stopped_when_the_backup_cannot_be_made(self):
        for db in ("running", "exited"):
            for name in ("symbolic link", "named pipe", "pg_dump"):
                with self.subTest(database=db, failure=name):
                    self.setUp()
                    volumes = self.legacy_setup(db=db)
                    if name == "symbolic link":
                        os.symlink("legacy-original.pdf", volumes[1] / "link.pdf")
                    elif name == "named pipe":
                        os.mkfifo(volumes[1] / "pipe")
                    else:
                        self.env["FAKE_DOCKER_FAIL"] = "pg_dump"
                    before = [self.tree(volume) for volume in volumes]
                    result = self.run_script("move-data")
                    self.assertNotEqual(result.returncode, 0)
                    if name != "pg_dump":
                        self.assertIn("Archive operation failed: pack.", result.stderr)
                    self.assertIn("Abgebrochen, bevor etwas angehalten wurde. Installation, Datenverzeichnis und "
                                  "Docker-Volumes sind unverändert.", result.stderr)
                    tails = [self.compose_tail(call["args"]) for call in self.calls()]
                    # Nothing but the database that was started for the dump is stopped again.
                    self.assertEqual([tail for tail in tails if tail and tail[0] == "stop"],
                                     [["stop", "db"]] if db == "exited" else [])
                    self.assertEqual(json.loads(self.containers.read_text()).get("db", "running|").split("|")[0],
                                     "exited" if db == "exited" else "running")
                    self.assertEqual(self.move_tool_calls("copy"), [])
                    self.assertEqual(list((self.root / "backups").glob("*")), [])
                    self.assert_move_data_changed_nothing(volumes, before)
                    self.assertEqual(list(self.base.glob(".env.verwalino-*")), [])

    def test_move_data_refuses_a_container_of_someone_else_on_a_volume_before_anything_changes(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for volume, users in (
                (self.DOCUMENTS_VOLUME, {self.PGDATA_VOLUME: ["db"], self.DOCUMENTS_VOLUME: ["app", "declaration-worker", "other:nightly-job"]}),
                (self.PGDATA_VOLUME, {self.PGDATA_VOLUME: ["db", "other:pg-tool"], self.DOCUMENTS_VOLUME: ["app"]})):
            with self.subTest(volume=volume), self.environment(FAKE_VOLUME_USERS=json.dumps(users)):
                self.log.unlink(missing_ok=True)
                result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Abbruch: Auf dem Docker-Volume {volume} läuft ein Container, der nicht zur Installation gehört.",
                              result.stderr)
                self.assertIn("Es wurde nichts geändert.", result.stderr)
                # Questions only: nothing is started, stopped, run or made, and no backup is taken.
                for call in self.calls():
                    self.assertNotIn((self.compose_tail(call["args"]) or [""])[0], {"start", "stop", "up", "run", "exec"})
                    self.assertNotEqual(call["args"][0], "run")
                self.assertFalse((self.root / "backups").exists())
                self.assertEqual(self.containers.read_text(), "{}")
                self.assert_move_data_changed_nothing(volumes, before)

    def test_move_data_stops_before_copying_when_a_container_still_runs_on_a_volume_after_the_stop(self):
        volumes = self.legacy_setup()
        # A service of the installation the installer does not know about stays up on the documents.
        self.env["FAKE_VOLUME_USERS"] = json.dumps({
            self.PGDATA_VOLUME: ["db"], self.DOCUMENTS_VOLUME: ["app", "declaration-worker", "inbox-worker"]})
        before = [self.tree(volume) for volume in volumes]
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Abbruch: Auf dem Docker-Volume {self.DOCUMENTS_VOLUME} läuft nach dem Anhalten noch ein Container.",
                      result.stderr)
        self.assertIn("Abgebrochen, nachdem die Installation angehalten wurde. Die Docker-Volumes wurden nicht verändert. "
                      "Das Datenverzeichnis wurde nicht verändert.", result.stderr)
        self.assertEqual(self.move_tool_calls("copy") + self.move_tool_calls("clean") + self.move_tool_calls("place"), [])
        self.assertFalse(self.data.exists())
        self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def test_move_data_refuses_a_data_directory_with_a_comma_in_its_path_and_changes_nothing(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        custom = self.base / "disk,two"
        custom.mkdir()
        with self.config.open("a") as config:
            config.write(f"VERWALINO_DATA_DIR={custom}\n")
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Abbruch: Der Pfad des Datenverzeichnisses {custom} enthält ein Komma; Docker kann ihn in einer "
                      "--mount-Angabe nicht verwenden.", result.stderr)
        self.assertIn("Es wurde nichts geändert.", result.stderr)
        self.assertIn("VERWALINO_DATA_DIR", result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(custom.iterdir()), [])
        self.assert_move_data_changed_nothing(volumes, before)

    def test_move_data_failed_copy_removes_what_it_copied_and_leaves_the_installation_stopped(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        # Inside the database files, at the border of the two directories, inside the documents.
        for fail_after in ("1", "4", "6"):
            with self.subTest(files_copied_before_the_failure=fail_after):
                self.reset_move_data_run()
                self.env["FAKE_COPY_FAIL_AFTER"] = fail_after
                result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
                self.assertIn("Abgebrochen, nachdem die Installation angehalten wurde. Die Docker-Volumes wurden nicht "
                              "verändert. Das Datenverzeichnis ist wieder leer.", result.stderr)
                self.assertIn("bash scripts/self-host.sh start", result.stderr)
                self.assertIn("DEPLOY.md", result.stderr)
                self.assertIn(f"Backup: {archive.resolve()}", result.stderr)
                self.assertEqual(len(self.move_tool_calls("copy")), 1)
                # Only the staging directory is removed; the two directories of the installation are never emptied.
                clean, = self.move_tool_calls("clean")
                self.assertEqual(clean[clean.index("-c") + 2:], ["clean", "/to/.move-data"])
                self.assertEqual([clean[i + 1] for i, option in enumerate(clean) if option == "--mount"],
                                 [f"type=bind,src={self.data},dst=/to"])
                self.assertEqual(self.move_tool_calls("verify") + self.move_tool_calls("place"), [])
                self.assert_data_directory_empty_again()
                self.assertEqual(before, [self.tree(volume) for volume in volumes])
                # Nothing is started again; the previous release starts the old containers.
                tails = [self.compose_tail(call["args"]) for call in self.calls()]
                self.assertFalse([tail for tail in tails if tail and tail[0] in ("up", "start", "run")])
                self.assertEqual({service: state.split("|")[0] for service, state in json.loads(self.containers.read_text()).items()},
                                 {"app": "exited", "declaration-worker": "exited", "migrate": "exited", "bootstrap": "exited",
                                  "db": "exited"})
                self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_move_data_that_cannot_clean_up_says_so_and_names_the_staging_directory(self):
        self.legacy_setup()
        self.env.update(FAKE_COPY_FAIL_AFTER="2", FAKE_DOCKER_FAIL="clean")
        result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Das Zwischenverzeichnis {self.data}/.move-data konnte nicht entfernt werden; move-data entfernt es "
                      "beim nächsten Lauf.", result.stderr)

    def test_move_data_interrupted_during_the_copy_removes_the_copy(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for name, status in (("SIGINT", 130), ("SIGTERM", 143), ("SIGHUP", 129)):
            with self.subTest(signal=name):
                self.reset_move_data_run()
                self.env.update(FAKE_COPY_SIGNAL=name, FAKE_COPY_FAIL_AFTER="3")
                result = self.run_script("move-data")
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertTrue(self.move_tool_calls("clean"))
                self.assert_data_directory_empty_again()
                self.assertIn("Das Datenverzeichnis ist wieder leer.", result.stderr)
                self.assertEqual(before, [self.tree(volume) for volume in volumes])
                self.assertFalse(Path(str(self.config) + ".lock").exists())
                self.assertEqual(list(self.base.glob(".env.verwalino-*")), [])

    def test_move_data_compares_every_entry_and_a_difference_cleans_the_copy(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for setting in ({"FAKE_COPY_CORRUPT": "postgres"}, {"FAKE_COPY_CORRUPT": "documents"}, {"FAKE_COPY_SKIP_CHOWN": "1"}):
            with self.subTest(setting=setting):
                self.reset_move_data_run()
                with self.environment(**setting):
                    result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(self.MOVE_NO_OWNERS, result.stdout)
                self.assertIn("Unterschied zwischen Volume und Kopie: ", result.stderr)
                self.assertIn("Die Prüfung der Kopie ist fehlgeschlagen: Volume und Datenverzeichnis unterscheiden sich.", result.stderr)
                self.assertIn("Das Datenverzeichnis ist wieder leer.", result.stderr)
                self.assertEqual(len(self.move_tool_calls("verify")), 1)
                self.assertEqual(len(self.move_tool_calls("clean")), 1)
                self.assertEqual(self.move_tool_calls("place"), [])
                self.assert_data_directory_empty_again()
                self.assertEqual(before, [self.tree(volume) for volume in volumes])
                tails = [self.compose_tail(call["args"]) for call in self.calls()]
                self.assertFalse([tail for tail in tails if tail and tail[0] in ("up", "start", "run")])

    def test_move_data_compares_the_copies_when_the_data_directory_drops_owners(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        with self.environment(FAKE_COPY_SKIP_CHOWN="all"):
            result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines().count(self.MOVE_NO_OWNERS), 1)
        self.assertIn("Geprüft: postgres,", result.stdout)
        self.assertIn("Geprüft: documents,", result.stdout)
        self.assertFalse((self.data / ".move-data").exists())
        for name, source in zip(("postgres", "documents"), before):
            target = self.tree(self.data / name)
            self.assertNotEqual(source["."][2:4], target["."][2:4])
            self.assertEqual({key: entry[:2] + entry[4:] for key, entry in source.items()},
                             {key: entry[:2] + entry[4:] for key, entry in target.items()})
        self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def test_move_data_still_refuses_different_modes_sizes_and_contents_when_owners_are_dropped(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for difference in ("postgres-mode", "postgres-size", "postgres"):
            with self.subTest(difference=difference):
                self.reset_move_data_run()
                with self.environment(FAKE_COPY_SKIP_CHOWN="all", FAKE_COPY_CORRUPT=difference):
                    result = self.run_script("move-data")
                self.assertEqual(result.stdout.splitlines().count(self.MOVE_NO_OWNERS), 1)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unterschied zwischen Volume und Kopie: .s.hidden\n", result.stderr)
                self.assertIn("Die Prüfung der Kopie ist fehlgeschlagen: Volume und Datenverzeichnis unterscheiden sich.", result.stderr)
                self.assertEqual(self.move_tool_calls("place"), [])
                self.assert_data_directory_empty_again()
                self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def test_move_data_cleans_the_staging_directory_when_the_ownership_probe_fails(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        with self.environment(FAKE_COPY_SKIP_CHOWN="probe-error"):
            result = self.run_script("move-data")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Das Datenverzeichnis ist wieder leer.", result.stderr)
        self.assertEqual(self.move_tool_calls("copy") + self.move_tool_calls("verify") + self.move_tool_calls("place"), [])
        self.assert_data_directory_empty_again()
        self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def test_move_data_removes_the_staging_directory_of_an_earlier_run_only_after_every_check(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        leftover = self.data / ".move-data"
        (leftover / "postgres/base").mkdir(parents=True)
        (leftover / "postgres/base/partial").write_bytes(b"not verified")
        # A refusal leaves it alone: it is only the command's own unverified copy, and nothing has been decided yet.
        with self.environment(FAKE_CONTAINER_DB=""):
            refused = self.run_script("move-data")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("existiert nicht mehr", refused.stderr)
        self.assertEqual(self.move_tool_calls("clean"), [])
        self.assertEqual((leftover / "postgres/base/partial").read_bytes(), b"not verified")
        # It is never counted as data of the data directory: the command runs, says so in one line and starts from nothing.
        self.log.unlink(missing_ok=True)
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("wird entfernt"), 1)
        self.assertIn(f"Ein früherer, abgebrochener Lauf hat ein unvollständiges Zwischenverzeichnis hinterlassen; es wird entfernt: {leftover}\n",
                      result.stdout)
        args = [call["args"] for call in self.calls()]
        clean, = self.move_tool_calls("clean")
        self.assertEqual(clean[clean.index("-c") + 2:], ["clean", "/to/.move-data"])
        stop = next(index for index, a in enumerate(args) if self.compose_tail(a) == ["stop", "db"])
        self.assertLess(stop, args.index(clean))
        self.assertLess(args.index(clean), args.index(self.move_tool_calls("copy")[0]))
        self.assertFalse(leftover.exists())
        self.assertEqual([self.tree(self.data / "postgres"), self.tree(self.data / "documents")], before)

    def test_move_data_checks_both_directories_again_before_placing_and_cleans_only_the_staging(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for name, other in (("postgres", "documents"), ("documents", "postgres")):
            with self.subTest(filled=name):
                self.reset_move_data_run()
                with self.environment(FAKE_FILL_TARGET=name):
                    result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Das Zielverzeichnis ist nicht leer: {self.data}/{name}", result.stderr)
                self.assertIn("Die geprüfte Kopie konnte nicht an ihren Platz gestellt werden.", result.stderr)
                self.assertIn(f"Das Datenverzeichnis enthält Daten ({self.data}/postgres oder {self.data}/documents ist nicht leer); "
                              "leeren Sie beide Verzeichnisse, bevor Sie move-data wiederholen", result.stderr)
                # What appeared is not ours: it stays. Nothing of the copy was placed, and the staging is gone.
                self.assertEqual([path.name for path in (self.data / name).iterdir()], ["appeared-later"])
                self.assertEqual(list((self.data / other).iterdir()), [])
                self.assertFalse((self.data / ".move-data").exists())
                clean, = self.move_tool_calls("clean")
                self.assertEqual(clean[clean.index("-c") + 2:], ["clean", "/to/.move-data"])
                self.assertEqual(before, [self.tree(volume) for volume in volumes])

    def kill_script_and_return_to_the_operator(self, **setting):
        """A run of move-data that dies the way a power loss kills it: no trap runs, the installer lock stays."""
        with self.environment(**setting):
            result = self.run_script("move-data")
        self.assertEqual(result.returncode, -9, result.stdout + result.stderr)
        self.assertEqual(self.move_tool_calls("clean"), [])
        lock = Path(str(self.config) + ".lock")
        self.assertTrue(lock.is_dir())
        # What the operator does after checking that no installer runs.
        lock.rmdir()
        self.log.unlink()

    def assert_start_is_refused_by_the_legacy_volumes(self, volumes, before):
        start = self.run_script("start")
        self.assertNotEqual(start.returncode, 0)
        self.assertIn("Abbruch: Die Docker-Volumes", start.stderr)
        self.assertIn("bash scripts/self-host.sh move-data", start.stderr)
        self.assertEqual([call["args"] for call in self.calls()], LEGACY_VOLUME_LOOKUPS)
        self.assertEqual(before, [self.tree(volume) for volume in volumes])
        self.log.unlink()

    def test_move_data_killed_during_the_copy_leaves_only_the_staging_and_start_stays_refused(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        self.kill_script_and_return_to_the_operator(FAKE_COPY_FAIL_AFTER="3", FAKE_COPY_KILL_SCRIPT="1")
        self.assertTrue(any((self.data / ".move-data").rglob("*")))
        self.assertEqual(list((self.data / "postgres").iterdir()), [])
        self.assertEqual(list((self.data / "documents").iterdir()), [])
        self.assert_start_is_refused_by_the_legacy_volumes(volumes, before)
        # The command can be run again: it removes the leftover of the crash and moves everything.
        shutil.rmtree(self.root / "backups")
        again = self.run_script("move-data")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("es wird entfernt: ", again.stdout)
        self.assertFalse((self.data / ".move-data").exists())
        self.assertEqual([self.tree(self.data / "postgres"), self.tree(self.data / "documents")], before)

    def test_move_data_killed_between_the_two_placements_leaves_the_documents_and_refuses_a_repeat(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        self.kill_script_and_return_to_the_operator(FAKE_PLACE_KILL_AFTER_FIRST="1")
        # The documents come first and the database last: start sees an empty postgres directory and refuses.
        self.assertEqual(self.tree(self.data / "documents"), before[1])
        self.assertEqual(list((self.data / "postgres").iterdir()), [])
        self.assertEqual(self.tree(self.data / ".move-data/postgres"), before[0])
        self.assert_start_is_refused_by_the_legacy_volumes(volumes, before)
        # A repeat refuses, because the documents directory is not empty, and changes nothing.
        staged = self.tree(self.data / ".move-data/postgres")
        repeat = self.run_script("move-data")
        self.assertNotEqual(repeat.returncode, 0)
        self.assertIn(f"Abbruch: Das Datenverzeichnis {self.data} enthält bereits Daten", repeat.stderr)
        self.assertIn("Es wurde nichts geändert.", repeat.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.tree(self.data / ".move-data/postgres"), staged)
        self.assertEqual(self.tree(self.data / "documents"), before[1])

    def test_move_data_failure_after_a_verified_copy_keeps_the_data_and_names_the_way_back(self):
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        for setting, reason in (
                ({"FAKE_DOCKER_FAIL": "app-ready"}, None),
                # The database that answers after the start is not the one that was moved (a new, migrated one would pass a schema check).
                ({"FAKE_SYSTEM_IDENTIFIER_AFTER_START": "7449381206655031742"},
                 "Die gestartete Datenbank ist nicht die verschobene: ihre Kennung (system_identifier) ist 7449381206655031742, "
                 "die der verschobenen Datenbank war 7449381206655031741."),
                ({"FAKE_SYSTEM_IDENTIFIER_UNREADABLE_AFTER_START": "1"},
                 "Die Kennung der Datenbank (system_identifier) konnte nach dem Start nicht gelesen werden."),
                ({"FAKE_MIGRATED_SCHEMA": "0138"}, "Das Schema der Datenbank (0138) ist älter als das des Backups (0139)."),
                ({"FAKE_DOCKER_FAIL": "health"}, "Die Anwendung ist nach dem Start nicht bereit.")):
            with self.subTest(setting=setting):
                self.reset_move_data_run()
                with self.environment(**setting):
                    result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                if reason:
                    self.assertIn(reason, result.stderr)
                self.assertIn(f"Die Kopie in {self.data} ist geprüft und bleibt dort; die Docker-Volumes wurden nicht verändert.",
                              result.stderr)
                self.assertIn("bash scripts/self-host.sh start", result.stderr)
                self.assertIn("DEPLOY.md, Abschnitt Existing installations with named volumes", result.stderr)
                self.assertEqual(self.move_tool_calls("clean"), [])
                self.assertEqual([self.tree(self.data / "postgres"), self.tree(self.data / "documents")], before)
                self.assertEqual(before, [self.tree(volume) for volume in volumes])
                self.assertNotIn("Die Daten wurden in das Datenverzeichnis", result.stdout)

    def test_move_data_accepts_a_schema_that_the_start_migrated_further(self):
        # A start migrates to the release target; a newer image or a rebuilt local image moves the schema on.
        volumes = self.legacy_setup()
        before = [self.tree(volume) for volume in volumes]
        self.env["FAKE_MIGRATED_SCHEMA"] = "0140"
        result = self.run_script("move-data")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Datenbank wurde migriert.", result.stdout)
        self.assertIn(f"Die Daten wurden in das Datenverzeichnis {self.data} verschoben.", result.stdout)
        self.assertEqual(self.schema_state.read_text(), "0140")
        self.assertEqual([self.tree(self.data / "postgres"), self.tree(self.data / "documents")], before)
        archive, = (self.root / "backups").glob("verwalino-backup-*.tar")
        with tarfile.open(archive) as tar:
            self.assertEqual(json.loads(tar.extractfile("manifest.json").read())["schema_head"], "0139")

    def test_move_data_refuses_before_anything_is_stopped_when_the_system_identifier_cannot_be_read(self):
        for db in ("running", "exited"):
            with self.subTest(database=db):
                self.setUp()
                volumes = self.legacy_setup(db=db)
                self.env["FAKE_SYSTEM_IDENTIFIER_UNREADABLE"] = "1"
                before = [self.tree(volume) for volume in volumes]
                result = self.run_script("move-data")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Die Kennung der Datenbank (system_identifier) konnte nicht gelesen werden", result.stderr)
                self.assertIn("Abgebrochen, bevor etwas angehalten wurde. Installation, Datenverzeichnis und Docker-Volumes "
                              "sind unverändert.", result.stderr)
                tails = [self.compose_tail(call["args"]) for call in self.calls()]
                # Only the database that was started to be asked is stopped again; no writer, no backup, no copy.
                self.assertEqual([tail for tail in tails if tail and tail[0] == "stop"], [["stop", "db"]] if db == "exited" else [])
                self.assertFalse([tail for tail in tails if tail and ("pg_dump" in tail or tail[0] in ("up", "run"))])
                self.assertEqual(self.move_tool_calls("copy"), [])
                self.assertFalse((self.root / "backups").exists())
                self.assert_move_data_changed_nothing(volumes, before)

    def test_move_data_refuses_a_second_run_and_changes_nothing(self):
        volumes = self.legacy_setup()
        first = self.run_script("move-data")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        archives = sorted((self.root / "backups").glob("*"))
        after_first = [self.tree(self.data / "postgres"), self.tree(self.data / "documents")]
        volumes_after_first = [self.tree(volume) for volume in volumes]
        self.log.unlink()
        second = self.run_script("move-data")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn(f"Abbruch: Das Datenverzeichnis {self.data} enthält bereits Daten", second.stderr)
        self.assertIn("Es wurde nichts geändert.", second.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual([self.tree(self.data / "postgres"), self.tree(self.data / "documents")], after_first)
        self.assertEqual(volumes_after_first, [self.tree(volume) for volume in volumes])
        self.assertEqual(sorted((self.root / "backups").glob("*")), archives)

    def move_tool_source(self):
        """The program the installer hands to Python in the image, read from the installer."""
        _, found, rest = (ROOT / "scripts/self-host.sh").read_text().partition("\nmove_tool_source() {\n    cat <<'PY'\n")
        self.assertTrue(found, "move_tool_source() not found in scripts/self-host.sh")
        return rest.split("\nPY\n", 1)[0]

    def run_move_tool(self, *arguments):
        return run([sys.executable, "-c", self.move_tool_source(), *arguments], capture_output=True, text=True, timeout=30)

    def test_move_data_tool_excludes_ownership_for_the_roots_and_entries_only_when_requested(self):
        source, target = self.base / "tool-source", self.base / "tool-target"
        source.mkdir()
        (source / "file").write_bytes(b"data")
        copy = self.run_move_tool("copy", str(source), str(target))
        self.assertEqual(copy.returncode, 0, copy.stderr)
        # Show different ownership on the scratch source without requiring root or changing any real owner.
        preamble = """
import os, sys
source = sys.argv.pop(1)
real_lstat = os.lstat
def lstat(path, *args, **kwargs):
    info = real_lstat(path, *args, **kwargs)
    if path == source or path.startswith(source + os.sep):
        values = list(info)
        values[4:6] = [info.st_uid + 1, info.st_gid + 1]
        return os.stat_result(values)
    return info
os.lstat = lstat
"""
        command = [sys.executable, "-c", preamble + self.move_tool_source(), str(source), "verify", str(source), str(target)]
        strict = run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(strict.returncode, 1, strict.stderr)
        self.assertIn("Unterschied zwischen Volume und Kopie: .\n", strict.stderr)
        self.assertIn("Unterschied zwischen Volume und Kopie: file\n", strict.stderr)
        relaxed = run([*command, "--ignore-owners"], capture_output=True, text=True, timeout=30)
        self.assertEqual(relaxed.returncode, 0, relaxed.stderr)
        self.assertEqual(relaxed.stdout, "1 4\n")

    def test_move_data_tool_copies_every_kind_of_entry_and_verifies_each_property(self):
        source, target = self.base / "tool-source", self.base / "tool-target"
        (source / "d").mkdir(parents=True)
        (source / "d/file").write_bytes(b"content")
        (source / "d/file").chmod(0o640)
        (source / "empty").mkdir(mode=0o700)
        (source / ".dot").write_bytes(b"")
        os.symlink("d/file", source / "link")
        os.symlink("missing", source / "dangling")
        os.utime(source / "d/file", ns=(1_600_000_000_111_111_111, 1_600_000_000_222_222_222))
        copy = self.run_move_tool("copy", str(source), str(target))
        self.assertEqual(copy.returncode, 0, copy.stderr)
        self.assertEqual(self.tree(source), self.tree(target))
        self.assertEqual(os.readlink(target / "dangling"), "missing")
        verify = self.run_move_tool("verify", str(source), str(target))
        self.assertEqual(verify.returncode, 0, verify.stderr)
        # entries and bytes of what was compared, for the message of the installer
        self.assertEqual(verify.stdout.split(), ["6", "7"])
        mutations = {
            "content of the same size": lambda: (target / "d/file").write_bytes(b"CONTENT"),
            "mode": lambda: (target / "d/file").chmod(0o600),
            "mode of a directory": lambda: (target / "empty").chmod(0o755),
            "a missing entry": lambda: (target / ".dot").unlink(),
            "an extra entry": lambda: (target / "extra").write_bytes(b""),
            "an extra directory": lambda: (target / "extra-dir").mkdir(),
            "the target of a link": lambda: (os.unlink(target / "link"), os.symlink("d/other", target / "link")),
            "a link that became a file": lambda: (os.unlink(target / "link"), (target / "link").write_bytes(b"content")),
            "a file that became a directory": lambda: (os.unlink(target / "d/file"), (target / "d/file").mkdir()),
        }
        for name, mutate in mutations.items():
            with self.subTest(difference=name):
                shutil.rmtree(target)
                self.assertEqual(self.run_move_tool("copy", str(source), str(target)).returncode, 0)
                mutate()
                result = self.run_move_tool("verify", str(source), str(target))
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertRegex(result.stderr, r"(?m)^Unterschied zwischen Volume und Kopie: \S")
        # A special file cannot be moved faithfully: the copy refuses it instead of leaving it out.
        os.mkfifo(source / "pipe")
        shutil.rmtree(target)
        result = self.run_move_tool("copy", str(source), str(target))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pipe", result.stderr)

    def test_move_data_tool_copy_makes_a_private_staging_parent_and_never_overwrites(self):
        source, staging = self.base / "tool-copy-source", self.base / "tool-copy-staging"
        source.mkdir()
        (source / "file").write_bytes(b"x")
        copy = self.run_move_tool("copy", str(source), str(staging / "postgres"), str(source), str(staging / "documents"))
        self.assertEqual(copy.returncode, 0, copy.stderr)
        self.assertEqual(stat.S_IMODE(staging.stat().st_mode), 0o700)
        self.assertEqual(sorted(path.name for path in staging.iterdir()), ["documents", "postgres"])
        # A target that exists is somebody's: the tool stops instead of mixing into it.
        again = self.run_move_tool("copy", str(source), str(staging / "postgres"))
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("postgres", again.stderr)

    def test_move_data_tool_clean_removes_the_whole_directory_and_accepts_what_is_not_there(self):
        target = self.base / "tool-clean"
        (target / "a/b").mkdir(parents=True)
        (target / "a/b/file").write_bytes(b"x")
        os.symlink("a", target / "link")
        (target / ".dot").write_bytes(b"x")
        result = self.run_move_tool("clean", str(target), str(self.base / "tool-clean-absent"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(self.run_move_tool("clean", str(target)).returncode, 0)
        # A link to a directory is removed as a link, never followed.
        outside = self.base / "tool-clean-outside"
        outside.mkdir()
        (outside / "kept").write_bytes(b"x")
        os.symlink(outside, target)
        self.assertEqual(self.run_move_tool("clean", str(target)).returncode, 0)
        self.assertFalse(target.is_symlink())
        self.assertEqual((outside / "kept").read_bytes(), b"x")

    def test_move_data_tool_place_moves_documents_first_and_only_onto_empty_directories(self):
        staging, root = self.base / "tool-place-staging", self.base / "tool-place-root"
        for name in ("documents", "postgres"):
            (staging / name / "sub").mkdir(parents=True)
            (staging / name / "sub/file").write_bytes(name.encode())
        (staging / "postgres").chmod(0o700)
        (root / "documents").mkdir(parents=True)
        (root / "postgres").mkdir()
        staged = {name: self.tree(staging / name) for name in ("documents", "postgres")}
        place = ["place", str(staging), str(root), "documents", "postgres"]
        # Hidden entries count: nothing is moved when one of the targets holds anything at all.
        (root / "postgres/.hidden").write_bytes(b"")
        refused = self.run_move_tool(*place)
        self.assertEqual(refused.returncode, 3, refused.stderr)
        self.assertIn(f"Das Zielverzeichnis ist nicht leer: {root}/postgres", refused.stderr)
        self.assertEqual({name: self.tree(staging / name) for name in ("documents", "postgres")}, staged)
        self.assertEqual(list((root / "documents").iterdir()), [])
        (root / "postgres/.hidden").unlink()
        # One rename per directory, the documents first and the database last, then the empty staging directory goes.
        namespace, order, real = {"__name__": "__main__"}, [], os.rename
        def recording(source, destination, **kwargs):
            order.append(os.path.relpath(destination, root))
            real(source, destination, **kwargs)
        os.rename = recording
        try:
            with self.assertRaises(SystemExit) as finished:
                sys.argv, saved = ["-c", *place], sys.argv
                try:
                    exec(compile(self.move_tool_source(), "<move-tool>", "exec"), namespace)
                finally:
                    sys.argv = saved
        finally:
            os.rename = real
        self.assertEqual(finished.exception.code, 0)
        self.assertEqual(order, ["documents", "postgres"])
        self.assertFalse(staging.exists())
        self.assertEqual({name: self.tree(root / name) for name in ("documents", "postgres")}, staged)
        # A target that is not there yet is made by the rename itself.
        again, nothing = self.base / "tool-place-again", self.base / "tool-place-nothing"
        (again / "postgres").mkdir(parents=True)
        nothing.mkdir()
        self.assertEqual(self.run_move_tool("place", str(again), str(nothing), "postgres").returncode, 0)
        self.assertTrue((nothing / "postgres").is_dir())
        self.assertFalse(again.exists())

    def smtp_config(self, values):
        with self.config.open("a") as config:
            config.writelines(f"{key}={value}\n" for key, value in values.items())
        self.env["FAKE_SMTP_PASSWORD"] = values.get("HV_SMTP_PASSWORD", "")

    def test_smtp_guidance_covers_hosted_follow_up_and_invalid_stop_and_status(self):
        section = (ROOT / "DEPLOY.md").read_text().split("### Ausgehende Mail\n", 1)[1].split("\n### ", 1)[0]
        self.assertIn("server's `.env.selfhost`", section)
        self.assertIn("`noreply@verwalino.de`", section)
        self.assertIn("`stop` and `status` also refuse invalid mail settings", section)

    def test_smtp_accepts_optional_settings_and_passes_values_without_shell_evaluation(self):
        self.init()
        before = self.config.read_text()
        variants = [SMTP, {**SMTP, "HV_SMTP_SECURITY": "starttls", "HV_SMTP_PORT": "587"},
                    {**SMTP, "HV_SMTP_HOST": " \tsmtp.example.invalid\t ", "HV_SMTP_FROM": " \tverwaltung@example.invalid\t "},
                    {"HV_SMTP_HOST": SMTP["HV_SMTP_HOST"], "HV_SMTP_FROM": SMTP["HV_SMTP_FROM"]},
                    {key: "" for key in SMTP},
                    {**SMTP, "HV_SMTP_USERNAME": "", "HV_SMTP_PASSWORD": ""}]
        variants += [{**SMTP, "HV_SMTP_PORT": port, "HV_SMTP_TIMEOUT_SECONDS": timeout}
                     for port, timeout in [("1", "1"), ("65535", "60")]]
        for values in variants:
            with self.subTest(values={key: value for key, value in values.items() if key != "HV_SMTP_PASSWORD"}):
                self.config.write_text(before)
                self.smtp_config(values)
                self.log.unlink(missing_ok=True)
                result = self.run_script("start")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_isolated([call["args"] for call in self.calls()])
                expected = {key: "" for key in SMTP} | values
                for key in ("HV_SMTP_HOST", "HV_SMTP_FROM"):
                    expected[key] = expected[key].strip()
                app = next(call for call in self.calls() if "up" in call["args"] and call["args"][-1] == "app")
                self.assertEqual(app["smtp"], {key: value for key, value in expected.items() if key != "HV_SMTP_PASSWORD"})
                self.assertTrue(app["smtp_password_matches"])
                self.assertFalse((self.base / "marker").exists())
                self.assertNotIn(SMTP["HV_SMTP_PASSWORD"], result.stdout + result.stderr + self.log.read_text())
                self.assertFalse(any("config" in call["args"] for call in self.calls()))

    def test_smtp_rejects_each_invalid_rule_before_calling_docker(self):
        self.init()
        before = self.config.read_text()
        invalid = [
            ({"HV_SMTP_HOST": "", "HV_SMTP_FROM": SMTP["HV_SMTP_FROM"]},
             "HV_SMTP_HOST und HV_SMTP_FROM müssen gemeinsam gesetzt oder beide leer sein."),
            ({"HV_SMTP_HOST": SMTP["HV_SMTP_HOST"], "HV_SMTP_FROM": ""},
             "HV_SMTP_HOST und HV_SMTP_FROM müssen gemeinsam gesetzt oder beide leer sein."),
            ({"HV_SMTP_USERNAME": "", "HV_SMTP_PASSWORD": SMTP["HV_SMTP_PASSWORD"]},
             "HV_SMTP_USERNAME und HV_SMTP_PASSWORD müssen gemeinsam gesetzt oder beide leer sein."),
            ({"HV_SMTP_USERNAME": SMTP["HV_SMTP_USERNAME"], "HV_SMTP_PASSWORD": ""},
             "HV_SMTP_USERNAME und HV_SMTP_PASSWORD müssen gemeinsam gesetzt oder beide leer sein."),
        ]
        invalid += [({"HV_SMTP_SECURITY": security}, "HV_SMTP_SECURITY muss starttls oder tls sein; plain ist nicht erlaubt.")
                    for security in ("plain", "STARTTLS", "ssl")]
        invalid += [({"HV_SMTP_PORT": port}, "HV_SMTP_PORT muss eine ganze Zahl zwischen 1 und 65535 sein.")
                    for port in ("0", "65536", "-1", "abc", "1.5", "999999999999999999999999")]
        invalid += [({"HV_SMTP_TIMEOUT_SECONDS": timeout}, "HV_SMTP_TIMEOUT_SECONDS muss eine ganze Zahl zwischen 1 und 60 sein.")
                    for timeout in ("0", "61", "-1", "abc", "1.5", "999999999999999999999999")]
        for values, message in invalid:
            with self.subTest(keys=tuple(values), message=message):
                self.config.write_text(before)
                self.smtp_config(SMTP | values)
                result = self.run_script("start")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(result.stderr, message + "\n")
                self.assertEqual(self.calls(), [])
                self.assertFalse(Path(str(self.config) + ".lock").exists())
                self.assertNotIn(SMTP["HV_SMTP_PASSWORD"], result.stdout + result.stderr)

    def test_smtp_rejects_whitespace_only_host_or_sender_before_calling_docker(self):
        self.init()
        before = self.config.read_text()
        variants = [{key: value} for key in ("HV_SMTP_HOST", "HV_SMTP_FROM") for value in (" ", "\t", " \t ")]
        variants += [{"HV_SMTP_HOST": " ", "HV_SMTP_FROM": "\t"},
                     {"HV_SMTP_HOST": " ", "HV_SMTP_FROM": ""},
                     {"HV_SMTP_HOST": "", "HV_SMTP_FROM": " "}]
        for values in variants:
            for command in ("start", "stop", "status"):
                with self.subTest(values=values, command=command):
                    self.config.write_text(before)
                    self.smtp_config(SMTP | values)
                    self.log.unlink(missing_ok=True)
                    result = self.run_script(command)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertEqual(result.stderr, "HV_SMTP_HOST und HV_SMTP_FROM müssen gemeinsam gesetzt oder beide leer sein.\n")
                    self.assertEqual(self.calls(), [])

    def test_smtp_uses_only_private_config_and_ignores_caller_mail_settings(self):
        self.init()
        self.env.update(SMTP)
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        app = next(call for call in self.calls() if "up" in call["args"] and call["args"][-1] == "app")
        self.assertEqual(app["smtp"], {key: "" for key in SMTP if key != "HV_SMTP_PASSWORD"})
        self.assertTrue(app["smtp_password_matches"])

    def test_smtp_rejects_dollars_in_every_setting_before_calling_docker(self):
        self.init()
        before = self.config.read_text()
        for key in SMTP:
            for value in ("${UNSET:?synthetic-secret}", "ab$cd #x", "unmatched ${"):
                for command in ("start", "stop", "status"):
                    with self.subTest(key=key, command=command):
                        self.config.write_text(before)
                        self.smtp_config(SMTP | {key: value})
                        self.log.unlink(missing_ok=True)
                        result = self.run_script(command)
                        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                        self.assertEqual(result.stderr, f"{key} darf kein $ enthalten (Compose-Interpolation).\n")
                        self.assertNotIn(value, result.stdout + result.stderr)
                        self.assertEqual(self.calls(), [])
                        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_doctor_reports_only_mail_configuration_without_credentials_or_smtp_probes(self):
        self.init()
        before = self.config.read_text()
        self.doctor_tools()
        for values, expected in [({}, "Mail: aus"), (SMTP, "Mail: konfiguriert (smtp.example.invalid:465, tls)"),
                                 (SMTP | {"HV_SMTP_HOST": " smtp.example.invalid ", "HV_SMTP_FROM": " verwaltung@example.invalid "},
                                  "Mail: konfiguriert (smtp.example.invalid:465, tls)"),
                                 ({"HV_SMTP_HOST": SMTP["HV_SMTP_HOST"], "HV_SMTP_FROM": SMTP["HV_SMTP_FROM"]},
                                  "Mail: konfiguriert (smtp.example.invalid:587, starttls)")]:
            with self.subTest(expected=expected):
                self.config.write_text(before)
                self.smtp_config(values)
                self.log.unlink(missing_ok=True)
                result = self.assert_doctor("OK", "Einstellungen")
                self.assertEqual([line for line in result.stdout.splitlines() if line.startswith("Mail:")], [expected])
                for key in ("HV_SMTP_USERNAME", "HV_SMTP_PASSWORD", "HV_SMTP_FROM"):
                    self.assertNotIn(SMTP[key], result.stdout + result.stderr)
                self.assertNotIn(SMTP["HV_SMTP_PASSWORD"], self.log.read_text())
                self.assertFalse(any(SMTP["HV_SMTP_HOST"] in argument for call in self.calls() for argument in call["args"]))

    def test_smtp_password_is_absent_from_diagnostics_and_backup_fingerprint(self):
        config = self.init()
        self.smtp_config(SMTP)
        result = self.run_script("diagnose")
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(result.stdout.strip()) as bundle:
            for member in bundle.getmembers():
                if member.isfile():
                    self.assertNotIn(SMTP["HV_SMTP_PASSWORD"].encode(), bundle.extractfile(member).read())
        result = self.run_script("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(next((self.root / "backups").glob("*.tar"))) as bundle:
            manifest = json.load(bundle.extractfile("manifest.json"))
            self.assertEqual(manifest["config_fingerprint"], self.fingerprint(config))
            for member in bundle.getmembers():
                if member.isfile():
                    self.assertNotIn(SMTP["HV_SMTP_PASSWORD"].encode(), bundle.extractfile(member).read())
        self.assertNotIn(SMTP["HV_SMTP_PASSWORD"], result.stdout + result.stderr + self.log.read_text())

    def test_init_and_start_print_german_setup_instructions(self):
        init = self.run_script("init")
        self.assertEqual(init.returncode, 0, init.stderr)
        self.env["FAKE_ORGANIZATION_COUNT"] = "0"
        start = self.run_script("start")
        self.assertEqual(start.returncode, 0, start.stderr)
        for old in ("Configuration created:", "Next: bash scripts/self-host.sh start", "App ready:",
                    "Browser setup:", "Valid once for 24 hours.",
                    "Another start replaces this token.", "CLI alternative:"):
            with self.subTest(old=old):
                self.assertNotIn(old, init.stdout + init.stderr + start.stdout + start.stderr)
        self.assertIn(f"Konfiguration erstellt: {self.config}\nNächster Schritt: bash scripts/self-host.sh start\n",
                      init.stdout)
        self.assertIn(f"Verwalino ist bereit: http://127.0.0.1:{TEST_PORT}\n", start.stdout)
        self.assertIn(f"Einrichtung im Browser: http://127.0.0.1:{TEST_PORT}/setup\n", start.stdout)
        self.assertRegex(start.stdout, r"(?m)^Setup token: [a-f0-9]{64}$")
        self.assertIn("Der Einrichtungs-Token ist 24 Stunden lang gültig und kann einmal verwendet werden. "
                      "Ein erneuter Aufruf von start ersetzt ihn.\n", start.stdout)
        self.assertIn("Alternative auf der Kommandozeile: bash scripts/self-host.sh admin --org NAME --email EMAIL\n",
                      start.stdout)
        again = self.run_script("init")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, f"Vorhandene Konfiguration bleibt unverändert: {self.config}\n")

    def test_start_prints_one_migration_success_line_and_hides_both_migration_streams(self):
        self.init()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        stdout, stderr = result.stdout, result.stderr
        for detail in ("Preparing migration on stdout", "Running upgrade", "Final migration detail"):
            with self.subTest(detail=detail):
                self.assertNotIn(detail, stdout + stderr)
        self.assertEqual(stdout.splitlines().count("Datenbank wurde migriert."), 1)
        self.assertEqual(list(self.base.glob(".env.verwalino-migrate.*")), [])

    def test_start_reports_complete_migration_failure_before_setup_and_keeps_status(self):
        self.init()
        self.env.update(FAKE_DOCKER_FAIL="migrate", FAKE_ORGANIZATION_COUNT="0")
        result = self.run_script("start")
        self.assertEqual(result.returncode, 17)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "Preparing migration on stdout\n"
                         "INFO [alembic.runtime.migration] Running upgrade 0138 -> 0139\n"
                         "Final migration detail\x00\n\n")
        self.assertFalse(any("psql" in call["args"] for call in self.calls()))
        self.assertEqual(list(self.base.glob(".env.verwalino-migrate.*")), [])
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_fresh_start_prints_one_token_and_url_but_persists_only_its_hash(self):
        self.init()
        self.env["FAKE_ORGANIZATION_COUNT"] = "0"
        before = self.config.read_bytes()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        match = re.search(r"^Setup token: ([a-f0-9]{64})$", result.stdout, re.M)
        self.assertIsNotNone(match, result.stdout)
        token = match.group(1)
        self.assertEqual(result.stdout.count(token), 1)
        self.assertIn(f"http://127.0.0.1:{TEST_PORT}/setup", result.stdout)
        sql = (self.base / "token.sql").read_text()
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), sql)
        self.assertIn("ON CONFLICT", sql)
        self.assertIn("used_at=NULL", sql)
        self.assertIn("LOCK TABLE public.organization", sql)
        self.assertEqual(self.config.read_bytes(), before)
        for content in (result.stderr, sql, self.log.read_text(), self.config.read_text()):
            self.assertNotIn(token, content)
        args = [call["args"] for call in self.calls()]
        migrated = next(i for i, call in enumerate(args) if "migrate" in call)
        issued = next(i for i, call in enumerate(args) if "-qAt" in call)
        self.assertLess(migrated, issued)

    def test_restart_of_unclaimed_installation_rotates_the_token(self):
        self.init("--https", "verwaltung.example.org")
        self.env["FAKE_ORGANIZATION_COUNT"] = "0"
        tokens = []
        for _ in range(2):
            result = self.run_script("start")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Verwalino ist bereit: https://verwaltung.example.org "
                          "(Caddy stellt das TLS-Zertifikat möglicherweise noch aus.)\n", result.stdout)
            self.assertNotIn("App ready; Caddy certificate provisioning may still be pending", result.stdout + result.stderr)
            tokens.append(re.search(r"^Setup token: ([a-f0-9]{64})$", result.stdout, re.M).group(1))
            self.assertIn("https://verwaltung.example.org/setup", result.stdout)
        self.assertNotEqual(*tokens)

    def test_existing_organization_does_not_issue_or_print_a_token(self):
        self.init()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Setup token:", result.stdout)
        self.assertFalse((self.base / "token.sql").exists())

    def test_invalid_database_count_or_failed_token_storage_never_prints_a_token(self):
        self.init()
        for count, issued in [("unknown", "t"), ("0", "")]:
            self.env.update(FAKE_ORGANIZATION_COUNT=count, FAKE_TOKEN_ISSUED=issued)
            result = self.run_script("start")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Setup token:", result.stdout)
            self.assertNotIn("Verwalino ist bereit", result.stdout)

    def assert_isolated(self, calls):
        for args in calls:
            if args[0] == "compose" and args[1:2] != ["version"]:
                self.assertIn("--project-name", args)
                self.assertEqual(args[args.index("--project-name") + 1], "verwalino")
                self.assertEqual(args[args.index("--env-file") + 1], str(self.config))
                self.assertEqual(args[args.index("-f") + 1], str(self.root / "infra/docker-compose.yml"))
                self.assertNotIn("down", args)
                self.assertNotIn("-v", args)

    def test_migration_failure_does_not_start_app(self):
        self.init()
        self.env["FAKE_DOCKER_FAIL"] = "migrate"
        result = self.run_script("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any("up" in c["args"] and "app" in c["args"] for c in self.calls()))
        self.assertNotIn(f"http://127.0.0.1:{TEST_PORT}", result.stdout)

    def test_https_uses_caddy_secure_cookies_and_explicit_host(self):
        self.init("--https", "verwaltung.example.org")
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertTrue(any("caddy" in call["args"] and "up" in call["args"] for call in calls))
        for call in calls:
            self.assertEqual(call["secure"], "true")
            self.assertEqual(call["hosts"], "verwaltung.example.org,localhost,127.0.0.1")
        self.assertIn("https://verwaltung.example.org", result.stdout)
        self.assert_isolated([call["args"] for call in calls])

    def test_local_mode_derives_an_empty_mail_link_host_and_ignores_the_callers(self):
        # Issue #580: the app builds mail links from this derived value; the operator has no key for it.
        self.init()
        self.env["VERWALINO_PUBLIC_HOST"] = "attacker.example"
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertTrue(calls)
        self.assertEqual({call["public_host"] for call in calls}, {""})

    def test_https_mode_derives_the_mail_link_host_from_the_domain_and_ignores_the_callers(self):
        self.init("--https", "verwaltung.example.org")
        self.env["VERWALINO_PUBLIC_HOST"] = "attacker.example"
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertTrue(calls)
        self.assertEqual({call["public_host"] for call in calls}, {"verwaltung.example.org"})

    def test_proxy_mode_derives_the_mail_link_host_from_the_domain_and_ignores_the_callers(self):
        self.init("--proxy", "verwaltung.example.org")
        self.env["VERWALINO_PUBLIC_HOST"] = "attacker.example"
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertTrue(calls)
        self.assertEqual({call["public_host"] for call in calls}, {"verwaltung.example.org"})

    def test_every_command_that_calls_compose_derives_the_mail_link_host(self):
        self.init()
        self.env["VERWALINO_PUBLIC_HOST"] = "attacker.example"
        for command in ("start", "status", "stop"):
            with self.subTest(command=command):
                self.log.unlink(missing_ok=True)
                result = self.run_script(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                compose_calls = [call for call in self.calls() if "--project-name" in call["args"]]
                self.assertTrue(compose_calls)
                self.assertEqual({call["public_host"] for call in compose_calls}, {""})

    def test_mail_links_need_no_operator_key_and_the_private_config_still_refuses_the_public_host(self):
        self.init()
        before = self.config.read_text()
        self.smtp_config(SMTP)
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({call["public_host"] for call in self.calls()}, {""})
        for setting in ("VERWALINO_PUBLIC_HOST=app.example.org", "HV_PUBLIC_HOST=app.example.org",
                        "HV_LOCAL_LINK_PORT=18080"):
            with self.subTest(setting=setting):
                self.config.write_text(before + setting + "\n")
                self.log.unlink(missing_ok=True)
                refused = self.run_script("start")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("Unbekannter Konfigurationsschlüssel", refused.stderr)
                self.assertEqual(self.calls(), [])

    def test_help_says_that_mail_links_point_to_this_installation(self):
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Passwort vergessen“ und Einladungen", result.stdout)
        self.assertIn("Adresse dieser Installation", result.stdout)

    def switch_to_proxy(self):
        self.config.write_text(self.config.read_text()
                               .replace("VERWALINO_MODE=local\n", "VERWALINO_MODE=proxy\n")
                               .replace("VERWALINO_DOMAIN=\n", "VERWALINO_DOMAIN=verwaltung.example.org\n"))

    def assert_no_bundled_proxy(self):
        args = [call["args"] for call in self.calls()]
        for call in args:
            self.assertNotIn("https", call)
            self.assertNotIn("caddy", call)
        self.assertNotIn("caddy", json.loads(self.containers.read_text()))

    def assert_proxy_start(self):
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("https://verwaltung.example.org", result.stdout)
        self.assertIn(f"http://127.0.0.1:{TEST_PORT}", result.stdout)
        app, = [c for c in self.calls() if "up" in c["args"] and c["args"][-1] == "app"]
        self.assertEqual(app["secure"], "true")
        self.assertEqual(app["cookie_name"], "__Host-hv_session")
        self.assertEqual(app["hosts"], "verwaltung.example.org,localhost,127.0.0.1")
        self.assert_no_bundled_proxy()
        return result

    def test_proxy_init_and_start_use_secure_cookies_and_the_public_domain(self):
        config = self.init("--proxy", "verwaltung.example.org")
        self.assertEqual(config["VERWALINO_MODE"], "proxy")
        self.assertEqual(config["VERWALINO_DOMAIN"], "verwaltung.example.org")
        self.env["FAKE_ORGANIZATION_COUNT"] = "0"
        result = self.assert_proxy_start()
        self.assertIn("Einrichtung im Browser: https://verwaltung.example.org/setup", result.stdout)

    def test_start_applies_proxy_settings_after_editing_the_local_configuration(self):
        self.init()
        self.assertEqual(self.run_script("start").returncode, 0)
        self.log.unlink()
        self.switch_to_proxy()
        config = self.config.read_bytes()
        self.assert_proxy_start()
        self.assertEqual(self.config.read_bytes(), config)

    def test_proxy_and_https_options_are_mutually_exclusive(self):
        for first, second in (("--https", "--proxy"), ("--proxy", "--https")):
            with self.subTest(first=first):
                result = self.run_script("init", first, "verwaltung.example.org", second, "verwaltung.example.org")
                self.assertEqual(result.returncode, 1)
                self.assertIn("--https und --proxy", result.stderr)
                self.assertFalse(self.config.exists())
                self.assertFalse(self.calls())

    def test_proxy_requires_a_valid_domain_in_init_and_existing_configuration(self):
        for domain in ("", "verwaltung", "https://verwaltung.example.org", "Verwaltung.example.org", "verwaltung.example.org:443"):
            with self.subTest(domain=domain):
                result = self.run_script("init", "--proxy", domain)
                self.assertEqual(result.returncode, 1)
                self.assertIn("DNS-Hostnamen", result.stderr)
                self.assertFalse(self.config.exists())
        self.init()
        self.switch_to_proxy()
        self.config.write_text(self.config.read_text().replace("VERWALINO_DOMAIN=verwaltung.example.org", "VERWALINO_DOMAIN="))
        result = self.run_script("start")
        self.assertEqual(result.returncode, 1)
        self.assertIn("DNS-Hostnamen", result.stderr)
        self.assertFalse(self.calls())

    def test_digest_image_is_pulled_not_built(self):
        image = "ghcr.io/example/verwalino@sha256:" + "a" * 64
        self.init("--image", image)
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("pull" in call["args"] for call in self.calls()))
        self.assertFalse(any("build" in call["args"] for call in self.calls()))

    def test_admin_passes_password_via_stdin_only_and_forbids_argument_password(self):
        self.init()
        password = "a-secret-password-123!"
        result = self.run_script("admin", "--org", "Example Company", "--email", "admin@example.org",
                                 "--password-stdin", input=password + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "stdin").read_text(), password + "\n")
        self.assertNotIn(password, self.log.read_text() + result.stdout + result.stderr)
        bootstrap = next(c["args"] for c in self.calls() if "bootstrap" in c["args"])
        self.assertIn("--password-stdin", bootstrap)
        self.assertEqual(bootstrap[bootstrap.index("--org") + 1], "Example Company")
        self.log.unlink()
        result = self.run_script("admin", "--org", "Test", "--email", "a@b.org", "--password", password)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_admin_forwards_valid_unicode_password_without_byte_length_restriction(self):
        self.init()
        password = "🔐" * 64
        result = self.run_script("admin", "--org", "Test", "--email", "admin@example.org",
                                 "--password-stdin", input=password + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "stdin").read_text(), password + "\n")
        self.assertNotIn(password, result.stdout + result.stderr + self.log.read_text())

    def test_diagnose_uses_only_read_commands_and_writes_a_private_redacted_bundle(self):
        config = self.init()
        result = self.run_script("diagnose")
        self.assertEqual(result.returncode, 0, result.stderr)
        path = Path(result.stdout.strip())
        self.assertEqual(path.parent, self.base / "diagnostics")
        self.assertRegex(path.name, r"^verwalino-diagnostics-.*\.tar\.gz$")
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with tarfile.open(path, "r:gz") as archive:
            members = {member.name: archive.extractfile(member).read().decode() for member in archive}
        self.assertEqual(len(members), 6)
        for content in members.values():
            for key in SECRETS:
                self.assertNotIn(config[key], content)
        self.assertIn("installer-failure-123", members["errors.log"])
        self.assertIn("RuntimeError", members["errors.log"])
        self.assertEqual(json.loads(members["database.json"])["migration_head"], RELEASE_TARGET)
        args = [call["args"] for call in self.calls()]
        self.assertEqual(len(args), 4)
        self.assertEqual(args[0][-4:], ["ps", "--all", "--format", "json"])
        self.assertTrue(any(call[-6:] == ["logs", "--no-color", "--no-log-prefix", "--tail", "2000", "app"] for call in args))
        build = next(call for call in args if "app.diagnostics" in call)
        schema = next(call for call in args if "psql" in call)
        self.assertEqual(schema[-8:], ["-U", "app_migrator", "-d", "hausverwaltung", "--set", "ON_ERROR_STOP=1", "-Atc", "SELECT version_num FROM public.alembic_version"])
        self.assertEqual(build[build.index("--schema-head") + 1], RELEASE_TARGET)
        start = build.index("run")
        self.assertEqual(build[start:start + 10], ["run", "--rm", "--no-deps", "-T", "--entrypoint", "python", "app", "-m", "app.diagnostics", "--containers-json"])
        self.assert_isolated(args)

    def test_diagnose_supports_out_and_never_leaves_a_bundle_after_failure(self):
        self.init()
        output = self.base / "support packages"
        result = self.run_script("diagnose", "--out", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).parent, output)
        for command in ("ps", "logs", "app.diagnostics"):
            self.env["FAKE_DOCKER_FAIL"] = command
            failed = self.run_script("diagnose", "--out", str(self.base / command))
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(list((self.base / command).glob("*.tar.gz")), [])
        for args in [("--out",), ("--out", ""), ("--unknown", "x")]:
            self.assertNotEqual(self.run_script("diagnose", *args).returncode, 0)

    def test_diagnose_writes_a_bundle_with_unavailable_metadata_when_database_is_down(self):
        self.init()
        self.env["FAKE_DOCKER_FAIL"] = "psql"
        result = self.run_script("diagnose")
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(Path(result.stdout.strip()), "r:gz") as archive:
            database = json.loads(archive.extractfile("database.json").read())
        self.assertEqual(database["status"], "unavailable")
        self.assertIsNone(database["migration_head"])
        self.assertIsNone(database["organization_count"])
        self.assertEqual(database["row_counts"], {})

    def test_diagnose_preserves_an_existing_output_directory_mode(self):
        self.init()
        output = self.base / "existing"
        output.mkdir(mode=0o755)
        result = self.run_script("diagnose", "--out", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(Path(result.stdout.strip()).stat().st_mode), 0o600)

    def test_diagnose_refuses_an_unwritable_existing_output_directory(self):
        self.init()
        output = self.base / "unwritable"
        output.mkdir(mode=0o500)
        self.addCleanup(output.chmod, 0o700)
        result = self.run_script("diagnose", "--out", str(output))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Das Ausgabeverzeichnis ist nicht beschreibbar", result.stderr)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o500)
        self.assertEqual(self.calls(), [])

    def test_status_and_stop_are_non_destructive_with_legacy_volumes_and_no_bind(self):
        self.init()
        self.env["FAKE_VOLUMES"] = json.dumps([
            {"name": f"legacy_{kind}", "labels": ["com.docker.compose.project=verwalino", f"com.docker.compose.volume={kind}"]}
            for kind in ("pgdata", "documents")
        ])
        before = self.config.read_bytes()
        for command in ("status", "stop"):
            result = self.run_script(command)
            self.assertEqual(result.returncode, 0, result.stderr)
        calls = [call["args"] for call in self.calls()]
        self.assertTrue(all(args[0] == "compose" for args in calls))
        self.assertEqual([args[args.index("--profile") + 2:] for args in calls],
                         [["ps"], ["ps", "--all", "--quiet", "inbox-worker"], ["stop"]])
        self.assert_isolated(calls)
        self.assertEqual(before, self.config.read_bytes())
        self.assertFalse((self.root / "infra/data").exists())

    def test_start_stops_existing_inbox_worker_before_migration(self):
        self.init()
        self.env["FAKE_INBOX_CONTAINER"] = "existing-inbox-worker"
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [c["args"] for c in self.calls()]
        stopped = next(i for i, args in enumerate(calls) if args[-2:] == ["stop", "inbox-worker"])
        migrated = next(i for i, args in enumerate(calls) if "migrate" in args)
        self.assertLess(stopped, migrated)
        self.assertFalse(any("up" in args and args[-1] == "inbox-worker" for args in calls))
        self.assert_isolated(calls)

    def test_stop_includes_existing_inbox_worker_and_default_services(self):
        self.init()
        self.env["FAKE_INBOX_CONTAINER"] = "existing-inbox-worker"
        result = self.run_script("stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [c["args"] for c in self.calls()]
        self.assertTrue(any(args[-2:] == ["stop", "inbox-worker"] for args in calls))
        self.assertTrue(any(args[-1] == "stop" for args in calls))
        self.assert_isolated(calls)

    def test_absent_inbox_worker_is_not_stopped_or_started(self):
        self.init()
        for command in ("start", "stop"):
            result = self.run_script(command)
            self.assertEqual(result.returncode, 0, result.stderr)
        calls = [c["args"] for c in self.calls()]
        self.assertFalse(any("inbox-worker" in args and ("stop" in args or "up" in args) for args in calls))

    def test_random_generation_failure_leaves_no_partial_config_or_lock(self):
        openssl = self.base / "bin" / "openssl"
        openssl.write_text("#!/bin/sh\nexit 19\n")
        openssl.chmod(0o755)
        result = self.run_script("init")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.config.exists())
        self.assertFalse(Path(str(self.config) + ".lock").exists())
        self.assertEqual(list(self.base.glob(".env.verwalino-init.*")), [])
        self.assertEqual(self.calls(), [])

    def test_start_failures_never_report_success(self):
        self.init()
        for stage in ("build", "db", "app-ready"):
            with self.subTest(stage=stage):
                self.env["FAKE_DOCKER_FAIL"] = stage
                result = self.run_script("start")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Verwalino ist bereit", result.stdout)
        self.assertFalse(Path(str(self.config) + ".lock").exists())

    def test_incomplete_config_never_uses_inherited_passwords(self):
        config = self.init()
        self.env["MIGRATOR_PASSWORD"] = config["MIGRATOR_PASSWORD"]
        self.config.write_text("\n".join(line for line in self.config.read_text().splitlines()
                                        if not line.startswith("MIGRATOR_PASSWORD=")) + "\n")
        self.assertNotEqual(self.run_script("start").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_configuration_must_use_an_ignored_env_filename(self):
        self.env["VERWALINO_CONFIG"] = str(self.base / "credentials.py")
        self.assertNotEqual(self.run_script("init").returncode, 0)
        self.assertFalse((self.base / "credentials.py").exists())

    def test_lock_blocks_concurrent_start_and_preserves_existing_lock(self):
        self.init()
        lock = Path(str(self.config) + ".lock")
        lock.mkdir()
        self.assertNotEqual(self.run_script("start").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.assertTrue(lock.is_dir())

    def test_admin_invalid_stdin_and_bootstrap_failure_propagate(self):
        self.init()
        args = ("admin", "--org", "Test", "--email", "admin@example.org", "--password-stdin")
        for password in ("short\n", "long-enough-but-no-newline", ""):
            self.assertNotEqual(self.run_script(*args, input=password).returncode, 0)
            self.assertEqual(self.calls(), [])
        self.env["FAKE_DOCKER_FAIL"] = "bootstrap"
        self.assertNotEqual(self.run_script(*args, input="long-enough-password\n").returncode, 0)

    def test_private_proxy_subnet_validation(self):
        for subnet in ("0.0.0.0/0", "8.8.8.0/24", "172.30.97.1/28", "10.0.0.0/8", "10.999.0.0/24"):
            with self.subTest(subnet=subnet):
                self.assertNotEqual(self.run_script("init", "--proxy-subnet", subnet).returncode, 0)
                self.assertFalse(self.config.exists())
        config = self.init("--proxy-subnet", "192.168.240.0/28")
        self.assertEqual(config["VERWALINO_PROXY_SUBNET"], "192.168.240.0/28")


class InstallMatrixWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = yaml.safe_load((ROOT / ".github/workflows/install-matrix.yaml").read_text())

    def test_prerequisites_fail_with_the_name_of_each_missing_tool(self):
        step = next(step for step in self.workflow["jobs"]["install"]["steps"] if step.get("id") == "report")
        check = step["run"].split("export DOCKER_CONFIG=", 1)[0]
        # The runner's Bash 5 guard is separate from tool availability.
        check = check.partition("\n")[2]
        tools = ("docker", "python3", "openssl", "curl", "nc")
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary)
            for missing in tools:
                with self.subTest(missing=missing):
                    for tool in tools:
                        if tool != missing:
                            (binary / tool).symlink_to(shutil.which("true"))
                    result = run([shutil.which("bash"), "-e", "-c", check],
                                            env=dict(os.environ, PATH=str(binary)), capture_output=True,
                                            text=True, check=False, timeout=5)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(f"Missing required tool: {missing}", result.stderr)
                for tool in binary.iterdir():
                    tool.unlink()

    def test_runs_queue_by_ref_without_cancelling_active_runs(self):
        self.assertEqual(self.workflow.get("concurrency"), {
            "group": "install-matrix-${{ github.ref }}", "cancel-in-progress": False})

    def test_reports_use_verified_artifact_version(self):
        uploads = [step["uses"] for step in self.workflow["jobs"]["install"]["steps"]
                   if step.get("uses", "").startswith("actions/upload-artifact@")]
        self.assertEqual(uploads, ["actions/upload-artifact@v7"])


class StackContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = yaml.safe_load((ROOT / "infra/docker-compose.yml").read_text())

    def test_project_network_and_volume_isolation(self):
        self.assertEqual(self.stack["name"], "verwalino")
        self.assertEqual(set(self.stack["services"]), {"db", "app", "migrate", "bootstrap", "caddy", "inbox-worker", "declaration-worker"})
        self.assertEqual(self.stack["volumes"], {"caddy_data": None, "caddy_config": None})
        for config in self.stack["volumes"].values():
            self.assertFalse(config and (config.get("external") or config.get("name")))
        self.assertTrue(self.stack["networks"]["backend"]["internal"])
        self.assertNotIn("traefik", self.stack["networks"])
        self.assertNotIn("ports", self.stack["services"]["db"])
        self.assertEqual(self.stack["services"]["app"]["ports"],
                         ["127.0.0.1:${VERWALINO_PORT:?missing port}:8000"])
        self.assertEqual(self.stack["services"]["caddy"]["profiles"], ["https"])
        self.assertEqual(self.stack["services"]["caddy"]["networks"], ["proxy"])

    @staticmethod
    def data_bind(directory, target, read_only=False):
        # Long syntax with create_host_path false: Docker must refuse a missing directory
        # instead of creating it and letting PostgreSQL initialize an empty database.
        mount = {"type": "bind", "source": f"${{VERWALINO_DATA_DIR:-./data}}/{directory}", "target": target,
                 "bind": {"create_host_path": False}}
        return mount | {"read_only": True} if read_only else mount

    def test_portable_data_mounts_keep_the_same_targets_and_access(self):
        services = self.stack["services"]
        self.assertEqual(services["db"]["volumes"], [
            self.data_bind("postgres", "/var/lib/postgresql/data"),
            "./db/prod-init.sh:/docker-entrypoint-initdb.d/10-app-roles.sh:ro",
        ])
        for service in ("app", "declaration-worker"):
            self.assertEqual(services[service]["volumes"], [self.data_bind("documents", "/data/documents")])
        self.assertEqual(services["inbox-worker"]["volumes"], [
            self.data_bind("documents", "/data/documents", read_only=True),
            {"type": "bind", "source": "${HV_CLAMAV_DATABASE_DIR:-./clamav}", "target": "/var/lib/clamav",
             "read_only": True, "bind": {"create_host_path": False}},
        ])

    def test_no_data_directory_mount_can_create_its_host_path(self):
        mounts = [(name, mount) for name, service in self.stack["services"].items() for mount in service.get("volumes", [])
                  if "VERWALINO_DATA_DIR" in (mount if isinstance(mount, str) else mount.get("source", ""))]
        self.assertEqual(len(mounts), 4, mounts)
        for name, mount in mounts:
            with self.subTest(service=name):
                self.assertIsInstance(mount, dict, "short syntax lets Docker create a missing host path")
                self.assertEqual(mount["type"], "bind")
                self.assertIs(mount["bind"]["create_host_path"], False)

    def test_declaration_worker_has_tenant_credentials_encryption_secret_and_private_egress(self):
        worker = self.stack['services']['declaration-worker']
        self.assertNotIn('profiles', worker)
        self.assertNotIn('ports', worker)
        self.assertEqual(worker['image'], self.stack['services']['app']['image'])
        self.assertIn('app_worker:', worker['environment']['HV_DATABASE_URL_WORKER'])
        self.assertEqual(worker['environment']['HV_SESSION_SECRET'], self.stack['services']['app']['environment']['HV_SESSION_SECRET'])
        self.assertEqual(worker['networks'], {'backend':{'gw_priority':0}, 'egress':{'gw_priority':1}})
        self.assertFalse(self.stack['networks']['egress']['internal'])
        # The declaration worker also processes invoices (issue #814): one operator switch for it and the app, and no
        # further service for it, so the worker keeps its limits.
        self.assertEqual(worker['environment']['HV_INVOICE_EXTRACTION_ENABLED'],
                         self.stack['services']['app']['environment']['HV_INVOICE_EXTRACTION_ENABLED'])
        self.assertEqual(worker['mem_limit'], '768m')
        self.assertNotIn('invoice-worker', self.stack['services'])
        self.assertNotIn('HV_OPENAI_API_KEY', worker['environment'])
        self.assertEqual(worker['cap_drop'], ['ALL'])
        # It is also the process that runs the extraction stage of the inbox (#501, core/invoice_claimant.py), the one that
        # reads an unstructured document with the organization's models: the documents, the worker role, the secret and the
        # route to the provider asserted above are all it needs, and the inbox worker has none of the latter two.
        self.assertEqual(worker['environment']['HV_DOCUMENT_STORAGE_ROOT'], '/data/documents')
        self.assertIn(self.data_bind("documents", "/data/documents"), worker["volumes"])

    def test_inbox_worker_is_opt_in_and_has_only_local_worker_authority(self):
        worker = self.stack["services"]["inbox-worker"]
        self.assertEqual(worker["profiles"], ["inbox"])
        self.assertEqual(worker["image"], self.stack["services"]["app"]["image"])
        self.assertEqual(worker["restart"], "unless-stopped")
        self.assertEqual(worker["environment"]["HV_WORKER_KIND"], "workflow_runner")
        self.assertEqual(worker["environment"]["HV_INVOICE_EXTRACTION_ENABLED"], "false")
        self.assertIn("app_worker:", worker["environment"]["HV_DATABASE_URL_WORKER"])
        self.assertNotIn("HV_DATABASE_URL", worker["environment"])
        self.assertNotIn("HV_DATABASE_URL_REVIEW", worker["environment"])
        self.assertNotIn("HV_OPENAI_API_KEY", worker["environment"])
        # It never reaches a provider (#501): no secret to read the organization's key with and no route out, and the runner
        # it starts has no stage that reads a document with a model (the declaration worker runs that).
        self.assertNotIn("HV_SESSION_SECRET", worker["environment"])
        self.assertEqual(worker["networks"], ["backend"])
        self.assertNotIn("--stage", worker["command"])
        self.assertNotIn("ports", worker)
        self.assertIn(self.data_bind("documents", "/data/documents", read_only=True), worker["volumes"])
        self.assertTrue(worker["read_only"])
        self.assertEqual(worker["cap_drop"], ["ALL"])
        self.assertIn("--healthcheck", worker["healthcheck"]["test"])

    def test_optional_error_tracking_keys_reach_the_api_and_every_worker(self):
        for name in ("app", "declaration-worker", "inbox-worker"):
            env = self.stack["services"][name]["environment"]
            self.assertEqual(env["HV_ERROR_TRACKING_DSN"], "${HV_ERROR_TRACKING_DSN:-}", name)
            self.assertEqual(env["HV_ERROR_TRACKING_ENVIRONMENT"], "${HV_ERROR_TRACKING_ENVIRONMENT:-selfhost}", name)
        for name in ("db", "migrate", "bootstrap", "caddy"):
            env = self.stack["services"][name].get("environment", {})
            self.assertEqual([key for key in env if key.startswith("HV_ERROR_TRACKING_")], [], name)

    def test_app_has_only_runtime_authority_and_optional_mail_credentials(self):
        app = self.stack["services"]["app"]
        env = app["environment"]
        self.assertIn("app_rw:", env["HV_DATABASE_URL"])
        self.assertIn("app_review:", env["HV_DATABASE_URL_REVIEW"])
        self.assertNotIn("MIGRATOR_PASSWORD", json.dumps(app))
        self.assertNotIn("HV_DATABASE_URL_SYNC", env)
        self.assertNotIn("HV_DATABASE_URL_WORKER", env)
        self.assertNotIn("HV_OPENAI_API_KEY", env)
        self.assertEqual({key: value for key, value in env.items() if key.startswith("HV_SMTP_")},
                         {key: "${" + key + ":-" + value + "}" for key, value in SMTP_DEFAULTS.items()})
        self.assertEqual(env['HV_INVOICE_EXTRACTION_ENABLED'], '${HV_INVOICE_EXTRACTION_ENABLED:-true}')
        for key in ('HV_DECLARATION_IMPORT_ENABLED', 'HV_DECLARATION_QA_ENABLED'):
            self.assertNotIn(key, env)
        self.assertEqual(env["FORWARDED_ALLOW_IPS"], "${VERWALINO_PROXY_SUBNET:?use self-host.sh}")
        self.assertEqual(env["HV_RELEASE_ID"], "${HV_RELEASE_ID:-}")
        self.assertEqual(app["user"], "10001:10001")
        self.assertTrue(app["read_only"])
        self.assertEqual(app["cap_drop"], ["ALL"])
        self.assertIn("health/ready", " ".join(app["healthcheck"]["test"]))
        self.assertEqual(app["volumes"], [self.data_bind("documents", "/data/documents")])

    def test_app_builds_mail_links_from_the_installers_derived_host_and_the_published_port(self):
        # Issue #580: no operator key; self-host.sh derives VERWALINO_PUBLIC_HOST and the port is the published one.
        services = self.stack["services"]
        env = services["app"]["environment"]
        self.assertEqual(env["HV_PUBLIC_HOST"], "${VERWALINO_PUBLIC_HOST-}")
        self.assertEqual(env["HV_LOCAL_LINK_PORT"], "${VERWALINO_PORT:?missing port}")
        self.assertEqual(services["app"]["ports"], ["127.0.0.1:${VERWALINO_PORT:?missing port}:8000"])
        # Only the API sends mail links; no other service reads these keys.
        for name, service in services.items():
            if name != "app":
                self.assertEqual([key for key in service.get("environment", {})
                                  if key in ("HV_PUBLIC_HOST", "HV_LOCAL_LINK_PORT")], [], name)

    def test_the_installers_mail_link_values_give_the_app_a_usable_origin(self):
        from app.core.config import Settings
        from app.services.mail_service import password_reset_available, public_origin

        mail = dict(smtp_host="smtp.example.invalid", smtp_from="verwaltung@example.invalid", smtp_security="starttls")
        for host, origin in (("", f"http://127.0.0.1:{TEST_PORT}"),
                             ("verwaltung.example.org", "https://verwaltung.example.org")):
            with self.subTest(host=host):
                config = Settings(_env_file=None, public_host=host, local_link_port=str(TEST_PORT), **mail)
                self.assertEqual(public_origin(config), origin)
                self.assertTrue(password_reset_available(config))

    def test_app_defaults_parse_as_selfhost_with_mail_disabled(self):
        from app.core.config import Settings
        from app.services.mail_service import MailConfigurationError, validate_configuration

        environment = self.stack["services"]["app"]["environment"]
        defaults = {key.removeprefix("HV_").lower(): value.split(":-", 1)[1][:-1]
                    for key, value in environment.items() if key.startswith("HV_SMTP_")}
        config = Settings(_env_file=None, **defaults)
        self.assertEqual(config.deployment_mode, "selfhost")
        self.assertEqual((config.smtp_port, config.smtp_security, config.smtp_timeout_seconds), (587, "starttls", 15))
        self.assertEqual(config.smtp_host, "")
        self.assertEqual(config.smtp_from, "")
        with self.assertRaisesRegex(MailConfigurationError, "SMTP ist nicht konfiguriert"):
            validate_configuration(config)

    def test_privileged_operations_are_explicit_and_do_not_mount_documents(self):
        for service in ("migrate", "bootstrap"):
            config = self.stack["services"][service]
            self.assertEqual(config["profiles"], ["ops"])
            self.assertEqual(config["restart"], "no")
            self.assertNotIn("volumes", config)
            self.assertEqual(set(config["environment"]), {"HV_DATABASE_URL_SYNC"})
        self.assertEqual(self.stack["services"]["migrate"]["command"], ["alembic", "upgrade", "head"])
        self.assertEqual(self.stack["services"]["bootstrap"]["entrypoint"], ["python", "-m", "app.admin_cli"])
        mount = self.stack["services"]["db"]["volumes"][1]
        self.assertTrue(mount.startswith("./db/prod-init.sh:"))
        self.assertTrue(mount.endswith(":ro"))

    def test_caddy_keeps_perimeter_and_persistent_certificates(self):
        caddy = self.stack["services"]["caddy"]
        self.assertIn("caddy_data:/data", caddy["volumes"])
        content = (ROOT / "infra/Caddyfile").read_text()
        for expected in ("{$VERWALINO_DOMAIN}", "reverse_proxy app:8000", "max_size 30MB",
                         "Strict-Transport-Security", "Content-Security-Policy", "X-Content-Type-Options"):
            self.assertIn(expected, content)
        self.assertNotRegex(content, r"(?m)^\s*[A-Za-z0-9.-]+\.[A-Za-z]{2,}\s*\{")

    def test_nested_config_secrets_are_excluded_from_image_context(self):
        self.assertIn("**/.env.*", (ROOT / ".dockerignore").read_text().splitlines())


class SiteExtensionTests(unittest.TestCase):
    def setUp(self):
        self.base = yaml.safe_load((ROOT / "infra/docker-compose.yml").read_text())
        self.extension = yaml.safe_load((ROOT / "infra/docker-compose.site.yml").read_text())

    def test_site_has_no_host_or_application_authority(self):
        site = self.extension["services"]["site"]
        self.assertTrue(site["read_only"])
        self.assertEqual(site["user"], "10001:10001")
        self.assertEqual(site["cap_drop"], ["ALL"])
        self.assertEqual(site["security_opt"], ["no-new-privileges:true"])
        self.assertEqual(site["networks"], ["site"])
        for key in ("ports", "volumes", "secrets", "environment", "env_file", "privileged", "build"):
            self.assertNotIn(key, site)
        self.assertTrue(self.extension["networks"]["site"]["internal"])
        self.assertEqual(set(self.extension["services"]), {"site", "caddy"})
        self.assertNotIn("site", self.base["services"])
        self.assertEqual(self.base["services"]["caddy"]["networks"], ["proxy"])
        self.assertEqual(self.extension["services"]["caddy"]["networks"], ["proxy", "site"])

    def test_caddy_import_is_opt_in_and_headers_protect_both_site_hosts(self):
        content = (ROOT / "infra/Caddyfile.site").read_text()
        self.assertIn("verwalino.de {", content)
        self.assertIn("www.verwalino.de {", content)
        self.assertIn("reverse_proxy site:8080", content)
        self.assertIn("redir https://verwalino.de{uri} 308", content)
        self.assertIn("script-src 'self'", content)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", content)
        self.assertIn("font-src 'self'", content)
        self.assertEqual(content.count("import site_headers"), 2)
        for header in ("Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options",
                       "Referrer-Policy", "Content-Security-Policy", "-Server"):
            self.assertIn(header, content)
        self.assertNotIn("import", (ROOT / "infra/Caddyfile").read_text())
        mounts = self.extension["services"]["caddy"]["volumes"]
        self.assertTrue(all(mount["read_only"] and not mount["bind"]["create_host_path"] for mount in mounts))


class ReleaseBundleTests(unittest.TestCase):
    def test_release_assembly_covers_payloads_and_compose_bind_mounts(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/release-image.yaml").read_text())
        bundle = workflow["jobs"]["installer"]
        self.assertEqual(bundle["needs"], "release")
        self.assertEqual(bundle["permissions"], {"contents": "write", "id-token": "write"})
        step = next(step for step in bundle["steps"] if step.get("id") == "bundle")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for path in ("install.sh", "scripts/self-host.sh", "scripts/build-release-bundle.sh", "infra/docker-compose.yml",
                         "infra/Caddyfile", "infra/db/prod-init.sh", ".env.example"):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / path).read_bytes())
            digest = "sha256:" + "a" * 64
            result = run(["bash", "-euo", "pipefail", "-c", step["run"]],
                                    cwd=root, env=dict(os.environ, DIGEST=digest),
                                    text=True, capture_output=True, check=False, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            assets = root / "release-assets"
            self.assertEqual((assets / "IMAGE_DIGEST").read_text(), digest + "\n")
            lines = (assets / "SHA256SUMS").read_text().splitlines()
            self.assertEqual(len(lines), 7)
            self.assertEqual({line.split("  ")[1] for line in lines}, {
                "install.sh", "self-host.sh", "docker-compose.yml", "Caddyfile",
                "prod-init.sh", "env.example", "IMAGE_DIGEST"})
            for line in lines:
                checksum, name = line.split("  ")
                self.assertEqual(checksum, hashlib.sha256((assets / name).read_bytes()).hexdigest())
            self.assertEqual((assets / "prod-init.sh").read_bytes(), (ROOT / "infra/db/prod-init.sh").read_bytes())


class ReleaseBundleGuardTests(unittest.TestCase):
    def test_self_host_reads_no_installation_file_the_release_does_not_ship(self):
        # Coverage, exactly: the scan sees a path written $ROOT/..., ${ROOT}/... or "$ROOT"/....
        # It does not see a relative path after `cd "$ROOT"` (the second check pins the one such cd),
        # a path built from $(dirname "$CONFIG")/... (these lie next to the private configuration
        # and are made by the script itself), or a path built from $0 or BASH_SOURCE (the third check
        # pins the single BASH_SOURCE that defines ROOT; an unquoted $0 is not seen).
        source = (ROOT / "scripts/self-host.sh").read_text()
        # ROOT is the installation directory. The script creates config, backups and the two data subdirectories.
        created = {".env.selfhost", "backups", "infra/data"}
        referenced = set(re.findall(r'\$\{?ROOT\}?"?/([\w.][\w./-]*)', source))
        self.assertEqual(sorted(referenced - set(RELEASE_ASSETS.values()) - created), [])
        # A path derived another way would escape the scan above.
        self.assertEqual(len(re.findall(r'\bcd "?\$\{?ROOT', source)), 1)
        self.assertEqual(len(re.findall(r'BASH_SOURCE|"\$0"', source)), 1)


class ArchiveContractTests(unittest.TestCase):
    """The command line between the installed self-host.sh and the archive module of the app image.

    The two ship separately. `update` replaces the image, and with it app/selfhost_backup.py, but
    never the installed self-host.sh, which an operator replaces by hand and only when told to. So a
    script and an image of different releases meet in the field, and the action names the script
    calls and the two trailing arguments are an interface that must stay stable across versions:
    never rename or drop an action of main(), never reorder the arguments, and call no new action
    from the script before every image still in use has it.
    The module itself is read with ast: running main() would run archive code and change the umask.
    """

    @staticmethod
    def script_source():
        return (ROOT / "scripts/self-host.sh").read_text()

    @staticmethod
    def module_main():
        tree = ast.parse((ROOT / "backend/app/selfhost_backup.py").read_text())
        return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")

    # The actions the self-host.sh of every release from v0.1.0 to v0.5.0 calls. Installed copies of
    # those scripts keep calling them after an update, so this list only ever grows.
    RELEASED_ACTIONS = frozenset({
        "check-documents", "discard-documents", "document-state", "pack", "rollback-documents",
        "stage-documents", "swap-documents", "target", "verify"})

    def accepted_actions(self):
        accepted = {comparator.value for compare in ast.walk(self.module_main())
                    if isinstance(compare, ast.Compare) and isinstance(compare.left, ast.Name)
                    and compare.left.id == "action" and isinstance(compare.ops[0], ast.Eq)
                    for comparator in compare.comparators if isinstance(comparator, ast.Constant)}
        self.assertTrue(accepted, "no action comparison found in main() of backend/app/selfhost_backup.py")
        return accepted

    def test_every_action_the_script_calls_is_accepted_by_the_module(self):
        called = set(re.findall(r"\barchive_tool ([a-z][a-z-]*)", self.script_source()))
        self.assertTrue(called, "no archive_tool call found in scripts/self-host.sh")
        self.assertEqual(sorted(called - self.accepted_actions()), [],
                         "actions of self-host.sh that main() does not accept")

    def test_the_module_still_accepts_every_action_of_a_released_script(self):
        # Renaming an action in the script and the module together passes the test above and
        # breaks every installed script; only a fixed list catches that.
        self.assertEqual(sorted(self.RELEASED_ACTIONS - self.accepted_actions()), [],
                         "released actions that main() no longer accepts")

    def test_the_script_passes_the_module_the_work_and_documents_directories_last_and_in_order(self):
        _, found, rest = self.script_source().partition("\narchive_tool() {")
        self.assertTrue(found, "archive_tool() not found in scripts/self-host.sh")
        body = rest.split("\n}\n", 1)[0]
        trailing = re.findall(r'-m app\.selfhost_backup\s*\\?\s*"\$@"((?: /[\w/]+)+)', body)
        self.assertEqual([arguments.split() for arguments in trailing], [["/backup", "/data/documents"]])
        assignments = [ast.unparse(node) for node in ast.walk(self.module_main()) if isinstance(node, ast.Assign)]
        self.assertIn("work, documents = map(Path, arguments[-2:])", assignments)


@unittest.skipUnless("version 3." in MAC_BASH_VERSION, "/bin/bash is unavailable or is not Bash 3.x")
class Bash32UpdateRestoreTests(SelfHostTests):
    bash = "/bin/bash"


def load_tests(loader, tests, pattern):
    suite = loader.loadTestsFromTestCase(FormatIsolationTests)
    suite.addTests(loader.loadTestsFromTestCase(SelfHostTests))
    suite.addTests(loader.loadTestsFromTestCase(InstallMatrixWorkflowTests))
    suite.addTests(loader.loadTestsFromTestCase(StackContractTests))
    suite.addTests(loader.loadTestsFromTestCase(SiteExtensionTests))
    suite.addTests(loader.loadTestsFromTestCase(ReleaseBundleTests))
    suite.addTests(loader.loadTestsFromTestCase(ReleaseBundleGuardTests))
    suite.addTests(loader.loadTestsFromTestCase(ArchiveContractTests))
    suite.addTests(Bash32UpdateRestoreTests(name) for name in loader.getTestCaseNames(SelfHostTests)
                   if name.startswith(("test_update_", "test_restore_", "test_doctor_proxy_subnet_",
                                       "test_doctor_never_started_", "test_move_data_")))
    return suite


if __name__ == "__main__":
    print(f"PATH bash: {PATH_BASH_VERSION}\n/bin/bash: {MAC_BASH_VERSION}", file=sys.stderr)
    unittest_main()
