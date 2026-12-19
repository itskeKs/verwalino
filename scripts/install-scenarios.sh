#!/usr/bin/env bash
# Run only on a disposable VM/runner with a clean Docker context, never production.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Python stdlib handles JSON, monotonic timings and cleanup; all installation
# operations execute the checkout's Bash installer and its shipped helper.
python3 - "$ROOT" "$@" <<'PY'
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

root = Path(sys.argv[1])
parser = argparse.ArgumentParser(description="Install scenarios on a disposable, clean Docker VM.")
parser.add_argument("--bundle", type=Path, required=True)
parser.add_argument("--version", required=True, help="Local checkout label, e.g. v0.0.0")
parser.add_argument("--report", type=Path, default=Path("report"))
args = parser.parse_args(sys.argv[2:])
args.bundle, args.report = args.bundle.resolve(), args.report.resolve()
args.report.mkdir(parents=True, exist_ok=True)
env = {key: value for key, value in os.environ.items()
       if key != "USER" and not key.startswith(("VERWALINO_", "COMPOSE_"))}


def now():
    return datetime.now(timezone.utc).isoformat()


class Failure(Exception):
    def __init__(self, kind, message):
        self.kind = "install." + kind
        super().__init__(message)


def require(condition, message):
    if not condition:
        raise Failure("AssertionError", message)


def command(*argv, input=None, timeout=480, check=True, environment=None):
    result = subprocess.run(argv, input=input, text=True, capture_output=True,
                            env=environment or env, cwd=root, timeout=timeout, check=False)
    if check and result.returncode:
        # Never include installer output, setup tokens, passwords or session data.
        raise Failure("CommandError", f"{Path(argv[0]).name} exited with status {result.returncode}.")
    return result


def docker(*argv, **kwargs):
    return command("docker", *argv, **kwargs)


def helper(*argv, **kwargs):
    return command("bash", str(installation / "scripts/self-host.sh"), *argv, **kwargs)


def install(directory, *options):
    return command("bash", str(root / "install.sh"), "--version", args.version,
                   "--offline-bundle", str(args.bundle), "--dir", str(directory), *options,
                   check=False)


def http(path, *, data=None):
    options = ["--fail", "--silent", "--show-error", "--max-time", "5"]
    if data is not None:
        options += ["--header", "Content-Type: application/json", "--data-binary", "@-"]
    return command("curl", *options, url + path,
                   input=json.dumps(data) if data is not None else None, timeout=10).stdout


def ready():
    deadline = time.monotonic() + 60
    while True:
        try:
            http("/api/health/ready")
            return
        except Failure:
            if time.monotonic() >= deadline:
                raise Failure("ReadinessTimeout", "Readiness endpoint did not succeed within 60 seconds.")
            time.sleep(1)


def preflight():
    # Do not touch an existing project, even a stopped one or orphaned volumes.
    for options in (("ps", "-aq", "--filter", "label=com.docker.compose.project=verwalino"),
                    ("volume", "ls", "-q", "--filter", "label=com.docker.compose.project=verwalino")):
        require(not docker(*options).stdout.strip(), "Use a clean Docker context with no verwalino resources.")


def fresh():
    result = install(installation, "--port", str(port))
    require(result.returncode == 0, "Fresh install command must succeed.")
    require(re.search(r"^Setup token: [a-f0-9]{64}$", result.stdout, re.M), "Installer must print a setup token.")
    require(url + "/setup" in result.stdout, "Installer must print the setup URL.")
    require(f"Datenverzeichnis: {data_dir}" in result.stdout.splitlines(), "Installer must print the bound data directory.")


def setup():
    require(json.loads(http("/api/setup")).get("required") is True, "Fresh instance must require setup.")
    require("<html" in http("/setup").lower(), "Setup page must serve HTML.")


def second():
    before = {path: (installation / path).read_bytes() for path in installed_files()}
    refused = install(installation, "--port", str(port))
    require(refused.returncode != 0 and "Die Konfiguration ist bereits vorhanden. Verwenden Sie --force" in refused.stderr,
            "Repeat install must refuse existing configuration with a clear --force message.")
    retried = install(installation, "--force")
    require(retried.returncode == 0, "Retry with --force must succeed.")
    after = {path: (installation / path).read_bytes() for path in installed_files()}
    require(before == after, "Retry must keep every installed file byte for byte.")


def listen():
    global listener
    listener = subprocess.Popen(["nc", "-l", "-k", "127.0.0.1", str(port)], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 5
    while listener.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise Failure("ListenerError", "Dummy listener did not bind within five seconds.")


def unlisten():
    global listener
    if listener is not None:
        listener.terminate()
        try:
            listener.wait(timeout=5)
        except subprocess.TimeoutExpired:
            listener.kill()
            listener.wait(timeout=5)
        listener = None


def busy():
    rejected = install(work / "busy", "--port", str(port))
    message = f"Port {port} ist bereits belegt"
    require(rejected.returncode != 0 and message in rejected.stderr,
            "Init must refuse an occupied port with the documented message.")
    require(not (work / "busy/.env.selfhost").exists(), "Refused init must not create private configuration.")
    rejected = helper("start", check=False)
    require(rejected.returncode != 0 and message in rejected.stderr,
            "Start must refuse an occupied port with the documented message.")
    require(not compose("ps", "--status", "running", "--quiet").stdout.strip(),
            "Port refusal must leave no installation containers running.")


def compose(*options, **kwargs):
    return docker("compose", "--project-name", "verwalino", "--env-file", str(installation / ".env.selfhost"),
                  "-f", str(installation / "infra/docker-compose.yml"), "--profile", "ops", *options,
                  environment=env | {"VERWALINO_ALLOWED_HOSTS": "localhost,127.0.0.1",
                                     "VERWALINO_COOKIE_SECURE": "false", "VERWALINO_COOKIE_NAME": "hv_session"},
                  **kwargs)


def admin():
    helper("admin", "--org", "Install matrix synthetic organization", "--email", "install@example.org",
           "--password-stdin", input=password + "\n")


def login():
    global principal
    body = json.loads(http("/api/auth/login", data={"email": "install@example.org", "password": password}))
    require(body.get("role") == "OWNER_ADMIN" and body.get("user_id") and body.get("organization_id"),
            "CLI-created administrator must be able to log in.")
    if principal is not None:
        require(principal == body, "Restart must preserve administrator and organization identity.")
    principal = body


def document_probe():
    # Use the app's normal uid and mounted directory. A new install has no uploads.
    compose("exec", "-T", "app", "python", "-c",
            "from pathlib import Path; Path('/data/documents/.install-matrix-probe').write_text('matrix document')")


def mounted_data(entrypoint, *options, readonly):
    digest = (installation / "IMAGE_DIGEST").read_text().strip()
    mount = f"type=bind,src={data_dir},dst=/data" + (",readonly" if readonly else "")
    # PostgreSQL owns a 0700 directory on Linux. Use the already pulled image
    # to read or clean this run's private bind without changing its permissions.
    return docker("run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                  "--user", "0:0", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
                  "--security-opt", "no-new-privileges", "--mount", mount, "--entrypoint", entrypoint,
                  "ghcr.io/itskeks/verwalino@" + digest, *options)


def check_bound_data():
    require(data_dir.is_dir(), "The bound data directory must exist on the host.")
    present = mounted_data("python", "-c",
                           "from pathlib import Path; "
                           "print(Path('/data/postgres/PG_VERSION').is_file()); "
                           "p = Path('/data/documents/.install-matrix-probe'); "
                           "print(p.is_file() and p.read_text() == 'matrix document')",
                           readonly=True).stdout.splitlines()
    require(present[:1] == ["True"], "The postgres bind directory must contain PG_VERSION.")
    require(present[1:] == ["True"], "The documents bind directory must contain its probe file.")


def installed_files():
    for directory, subdirectories, files in os.walk(installation):
        current = Path(directory)
        if current == data_dir.parent and data_dir.name in subdirectories:
            subdirectories.remove(data_dir.name)
        for name in files:
            yield (current / name).relative_to(installation).as_posix()


# What install.sh lays out from the release payload, and nothing from a checkout: no backend/, no frontend/.
SHIPPED = {".env.selfhost", "install.sh", "env.example", "IMAGE_DIGEST", "SHA256SUMS", "SHA256SUMS.sigstore.json",
           "scripts/self-host.sh", "infra/docker-compose.yml", "infra/Caddyfile", "infra/db/prod-init.sh"}
LATER_EMAIL = "later@example.org"


def release_layout():
    present = set(installed_files())
    extra = sorted(present - SHIPPED)
    require(not extra, "The installation holds files a release does not ship: " + ", ".join(extra) + ".")
    require({"scripts/self-host.sh", "infra/docker-compose.yml"} <= present,
            "The installation lacks the helper or its Compose file.")


def backup():
    global archive
    helper("backup")
    archives = sorted((installation / "backups").glob("*.tar"))
    require(len(archives) == 1 and re.fullmatch(r"verwalino-backup-\d{8}T\d{6}Z\.tar", archives[0].name)
            and archives[0].stat().st_size > 0, "Backup must publish one named, non-empty archive in backups/.")
    archive = archives[0]


def later_organization():
    helper("admin", "--org", "Install matrix organization after the backup", "--email", LATER_EMAIL,
           "--password-stdin", input=password + "\n")
    # It exists before the restore; otherwise its absence afterwards would prove nothing.
    body = json.loads(http("/api/auth/login", data={"email": LATER_EMAIL, "password": password}))
    require(body.get("organization_id") and body["organization_id"] != principal["organization_id"],
            "The organization created after the backup must exist before the restore.")


def later_organization_gone():
    result = command("curl", "--silent", "--show-error", "--max-time", "5", "--output", os.devnull,
                     "--write-out", "%{http_code}", "--header", "Content-Type: application/json",
                     "--data-binary", "@-", url + "/api/auth/login",
                     input=json.dumps({"email": LATER_EMAIL, "password": password}), timeout=10)
    require(result.stdout == "401", "The organization created after the backup must be gone after the restore; "
            f"its administrator's login answered {result.stdout}.")


# The sixth scenario turns the installation into one on the named volumes of the releases before the data directory
# and moves it back: Compose volumes pgdata and documents (v0.6.0), a document with known content, counts and checksums.
NAMED_EMAIL = "named@example.org"
NAMED_VOLUMES = {"pgdata": "verwalino_pgdata", "documents": "verwalino_documents"}
DOCUMENTS = {"named-volume-document.pdf": b"named-volume-document.pdf\n" * 300,
             "2026/named-volume-contract.pdf": b"2026/named-volume-contract.pdf\n" * 200}
COUNT_SQL = ("SELECT table_name || '|' || (xpath('/row/c/text()', query_to_xml(format("
             "'SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text "
             "FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
             "ORDER BY table_name")
# One entry per path below /data: [type, uid, gid, mode, size, SHA-256 or link target, mtime in ns]. With the
# argument "top" only the entries directly below /data, without reading anything below them.
LISTING = """# install-matrix-listing
import hashlib, json, os, stat, sys
root = sys.argv[1]
entries = {}
for directory, names, files in ([(root, [], os.listdir(root))] if sys.argv[2:] == ['top'] else os.walk(root)):
    for name in names + files:
        path = os.path.join(directory, name)
        info = os.lstat(path)
        kind, detail = 'd', None
        if stat.S_ISLNK(info.st_mode):
            kind, detail = 'l', os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            kind = 'f'
            with open(path, 'rb') as stream:
                detail = hashlib.sha256(stream.read()).hexdigest()
        entries[os.path.relpath(path, root)] = [kind, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
                                                info.st_size, detail, info.st_mtime_ns]
print(json.dumps(entries))
"""
named_principal = None
original_compose = None
before_move = {}


def named_volume_layout(text):
    # The storage of the releases before the data directory: the two bind mounts become Compose volumes.
    pattern = re.compile(r"(?P<indent> +)- type: bind\n"
                         r" +source: \$\{VERWALINO_DATA_DIR:-\./data\}/(?P<kind>postgres|documents)\n"
                         r" +target: (?P<target>\S+)\n"
                         r"(?P<read_only> +read_only: true\n)?"
                         r" +bind:\n"
                         r" +create_host_path: false\n")

    def volume(match):
        indent, name = match["indent"], "pgdata" if match["kind"] == "postgres" else "documents"
        return (f"{indent}- type: volume\n{indent}  source: {name}\n{indent}  target: {match['target']}\n"
                + (f"{indent}  read_only: true\n" if match["read_only"] else ""))

    layout, replaced = pattern.subn(volume, text)
    require(replaced == 4, "The Compose file must bind the database once and the documents three times.")
    require("\nvolumes:\n  caddy_data:" in layout, "The Compose file must declare its volumes.")
    return layout.replace("\nvolumes:\n  caddy_data:", "\nvolumes:\n  pgdata:\n  documents:\n  caddy_data:", 1)


def use_named_volumes():
    global original_compose
    path = installation / "infra/docker-compose.yml"
    original_compose = path.read_text()
    path.write_text(named_volume_layout(original_compose))


def use_bind_mounts():
    global original_compose
    if original_compose is not None:
        (installation / "infra/docker-compose.yml").write_text(original_compose)
        original_compose = None


def stop_and_remove_containers():
    helper("stop")
    compose("down")


def empty_data_directory():
    mounted_data("rm", "-rf", "/data/postgres", "/data/documents", readonly=False)
    require(not (data_dir / "postgres").exists() and not (data_dir / "documents").exists(),
            "The data directory must be empty before the named-volume installation starts.")


def start_named_stack():
    # What start did in those releases: database, migration, first administrator, app and worker on the volumes.
    compose("up", "-d", "--wait", "--wait-timeout", "120", "db")
    compose("run", "--rm", "--no-deps", "-T", "migrate")
    compose("run", "--rm", "--no-deps", "-T", "bootstrap", "--org", "Named volume synthetic organization",
            "--email", NAMED_EMAIL, "--name", "Administrator", "--password-stdin", input=password + "\n")
    compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "app")
    compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "declaration-worker")


def volume_names(kind):
    return docker("volume", "ls", "-q", "--filter", "label=com.docker.compose.project=verwalino",
                  "--filter", f"label=com.docker.compose.volume={kind}").stdout.split()


def volumes_hold_the_installation():
    require(all(volume_names(kind) == [name] for kind, name in NAMED_VOLUMES.items()),
            "The installation must run on exactly the two named volumes.")
    require(not (data_dir / "postgres").exists() and not (data_dir / "documents").exists(),
            "The data directory must stay empty while the installation runs on the volumes.")


def write_documents():
    code = ("from pathlib import Path\n"
            + "".join(f"path = Path('/data/documents/{name}')\npath.parent.mkdir(parents=True, exist_ok=True)\n"
                      f"path.write_bytes(({name!r} + chr(10)).encode() * {len(content) // (len(name) + 1)})\n"
                      for name, content in DOCUMENTS.items()))
    compose("exec", "-T", "app", "python", "-c", code)


def named_login():
    global named_principal
    body = json.loads(http("/api/auth/login", data={"email": NAMED_EMAIL, "password": password}))
    require(body.get("role") == "OWNER_ADMIN" and body.get("user_id") and body.get("organization_id"),
            "The administrator of the named-volume installation must be able to log in.")
    if named_principal is not None:
        require(named_principal == body, "The move must preserve administrator and organization identity.")
    named_principal = body


def table_counts():
    output = compose("exec", "-T", "db", "psql", "-X", "--set", "ON_ERROR_STOP=1", "-U", "app_migrator",
                     "-d", "hausverwaltung", "-Atc", COUNT_SQL).stdout
    counts = dict(line.split("|", 1) for line in output.splitlines() if line)
    require(counts.get("organization", "0") != "0", "The database must hold the organization of the administrator.")
    return counts


def listing(mount, top=False):
    digest = (installation / "IMAGE_DIGEST").read_text().strip()
    return json.loads(docker("run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                             "--user", "0:0", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
                             "--security-opt", "no-new-privileges", "--mount", mount, "--entrypoint", "python",
                             "ghcr.io/itskeks/verwalino@" + digest, "-c", LISTING, "/data", *(["top"] if top else [])).stdout)


def checksums(entries, prefix=""):
    return {path[len(prefix):]: entry[5] for path, entry in entries.items() if entry[0] == "f" and path.startswith(prefix)}


def record_before_move():
    # The counts are taken after the last login and request of the named-volume run and before the stop of the
    # move; the counts after it are taken before any request: sessions, throttle and audit rows that a request
    # writes are not what the move must keep. No table is excluded: the move writes no row of its own (the setup
    # token is only issued while no organization exists) and the worker only deletes expired signup requests,
    # of which there are none. A table that differs is named in the failure message.
    before_move["counts"] = table_counts()
    before_move["checksums"] = checksums(listing(f"type=volume,src={NAMED_VOLUMES['documents']},dst=/data,readonly,volume-nocopy"))
    expected = {name: hashlib.sha256(content).hexdigest() for name, content in DOCUMENTS.items()}
    require(expected.items() <= before_move["checksums"].items(),
            "The documents volume must hold the documents the scenario wrote.")


def move_data():
    result = helper("move-data")
    require(f"Die Daten wurden in das Datenverzeichnis {data_dir} verschoben." in result.stdout,
            "move-data must report where the data went.")
    for name in NAMED_VOLUMES.values():
        require(name in result.stdout, "move-data must name the volumes that stay.")


def same_data_after_the_move():
    # The instance runs on the moved data, so nothing below postgres/ is walked or hashed here: its files change
    # and vanish while PostgreSQL recycles WAL. The documents are listed whole, postgres/ by its own entry only.
    after = table_counts()
    differing = sorted(name for name in before_move["counts"].keys() | after.keys()
                       if before_move["counts"].get(name) != after.get(name))
    require(not differing, "Every table must hold as many rows after the move as before. Different: "
            + ", ".join(f"{name} {before_move['counts'].get(name)} -> {after.get(name)}" for name in differing))
    documents = listing(f"type=bind,src={data_dir}/documents,dst=/data,readonly")
    require(checksums(documents) == before_move["checksums"],
            "Every document must have the same SHA-256 after the move as before.")
    require(documents and {tuple(entry[1:3]) for entry in documents.values()} == {(10001, 10001)},
            "Everything in documents/ must belong to 10001:10001 after the move.")
    top = listing(f"type=bind,src={data_dir},dst=/data,readonly", top=True)
    require(tuple(top["postgres"][1:3]) == (70, 70), "The directory of PostgreSQL must belong to 70:70 after the move.")
    require(top["postgres"][3] == 0o700, "The directory of PostgreSQL must keep the mode 0700.")


def owners_after_the_move():
    # With the instance stopped nothing changes under the listing, so postgres/ is walked whole.
    entries = listing(f"type=bind,src={data_dir},dst=/data,readonly")
    below = [entry for path, entry in entries.items() if path == "postgres" or path.startswith("postgres/")]
    require(below and {tuple(entry[1:3]) for entry in below} == {(70, 70)},
            "Everything in postgres/ must belong to 70:70 after the move.")


def volumes_remain():
    require(all(volume_names(kind) == [name] for kind, name in NAMED_VOLUMES.items()),
            "Both named volumes must still exist after the move.")


def second_move_is_refused():
    mount = f"type=bind,src={data_dir},dst=/data,readonly"
    before = listing(mount)
    refused = helper("move-data", check=False)
    require(refused.returncode != 0 and "enthält bereits Daten" in refused.stderr,
            "A second move-data must refuse a data directory that holds data.")
    require(listing(mount) == before, "The refused move-data must leave the data directory byte for byte as it was.")
    volumes_remain()


def remove_named_volumes():
    # Nothing but this run's own two volumes: the installer never removes them, so the scenario does.
    names = [name for kind in NAMED_VOLUMES for name in volume_names(kind)]
    if names:
        docker("volume", "rm", *names)


def artifacts(row):
    if not owned or not (installation / ".env.selfhost").exists():
        return
    directory = args.report / "artifacts" / str(rows.index(row) + 1)
    directory.mkdir(parents=True, exist_ok=True)
    for name, capture in (("status.txt", lambda: helper("status", check=False)),
                          ("compose.log", lambda: compose("logs", "--no-color", "--tail", "200", check=False))):
        path = directory / name
        try:
            result = capture()
            path.write_text(result.stdout + result.stderr)
        except Exception as error:
            path.write_text(f"Capture unavailable: {type(error).__name__}\n")
        relative = path.relative_to(args.report).as_posix()
        if relative not in row["artifacts"]:
            row["artifacts"].append(relative)


def step(row, name, action):
    started = time.monotonic()
    record = {"keyword": "Then", "name": name, "outcome": "passed", "duration_s": 0.0, "error": None}
    row["steps"].append(record)
    try:
        action()
    except Exception as error:
        detail = {"type": error.kind if isinstance(error, Failure) else "install." + type(error).__name__,
                  "message": str(error) if isinstance(error, Failure) else "Scenario operation failed."}
        record.update(outcome="failed", error=detail)
        if row["outcome"] != "failed":
            row.update(outcome="failed", error=detail)
        artifacts(row)
        raise
    finally:
        record["duration_s"] = round(time.monotonic() - started, 6)
        row["duration_s"] = round(sum(item["duration_s"] for item in row["steps"]), 6)


work = None
installation = None
data_dir = None
listener = None
owned = False
principal = None
archive = None
password = secrets.token_hex(24)
run = {"started": now(), "finished": None, "git_sha": os.environ.get("GITHUB_SHA"),
       "mode": "selfhost", "runner": "github-actions:" + os.environ["GITHUB_RUN_ID"]
       if os.environ.get("GITHUB_RUN_ID") else "local"}
if not run["git_sha"] and shutil.which("git"):
    run["git_sha"] = command("git", "rev-parse", "HEAD", check=False).stdout.strip() or None
names = ["Fresh install reaches setup", "Second run is harmless", "Busy port is refused", "Restart keeps data",
         "Restore returns to the backup", "Named volumes move into the data directory"]
rows = [{"feature": "install", "scenario": name, "tags": [], "steps": [], "outcome": "skipped",
         "duration_s": 0.0, "error": None, "artifacts": []} for name in names]
active = rows[0]
exitcode = 0


def interrupted(signum, _frame):
    raise Failure("Interrupted", f"Run interrupted by signal {signum}.")


signal.signal(signal.SIGTERM, interrupted)
signal.signal(signal.SIGINT, interrupted)
try:
    step(active, "Require a clean Docker context", preflight)
    work = Path(tempfile.mkdtemp(prefix="verwalino-install-"))
    installation = work / "instance"
    data_dir = installation / "infra/data"
    # Checkout bundles have checksums but no release signature. Give installer
    # children a deterministic tool PATH without cosign; release tests cover it.
    toolbin = work / "bin"
    toolbin.mkdir()
    for name in ("awk", "bash", "cat", "chmod", "cp", "date", "df", "dirname", "grep", "id", "ln", "mkdir", "mktemp",
                 "mv", "openssl", "rm", "rmdir", "sed", "sha256sum", "shasum", "sleep", "stat", "tr", "wc", "docker", "curl", "nc"):
        if executable := shutil.which(name):
            (toolbin / name).symlink_to(executable)
    env["PATH"] = str(toolbin)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    owned = True
    scenarios = [
        [("Install in one command and print setup URL/token", fresh), ("Wait for readiness", ready),
         ("Setup is required and the setup page is reachable", setup),
         ("Write a probe file through the app bind mount", document_probe),
         ("Both bound data directories contain files", check_bound_data)],
        [("Refuse a repeat, then retry with --force without file changes", second), ("Instance remains ready", ready)],
        [("Stop the instance", lambda: helper("stop")), ("Occupy its port", listen),
         ("Init and start refuse the port without leaving containers running", busy), ("Stop the dummy listener", unlisten)],
        [("Start the instance", lambda: helper("start")), ("Wait for readiness", ready),
         ("Create administrator via CLI", admin), ("Log in before restart", login),
         ("Stop the instance", lambda: helper("stop")),
         ("Remove the disposable containers and named volumes", lambda: compose("down", "-v")),
         ("Both bound data directories still contain their files", check_bound_data),
         ("Start the instance again", lambda: helper("start")),
         ("Wait for readiness after restart", ready), ("Log in with the same identity after restart", login)],
        [("The installation holds only what a release ships", release_layout),
         ("Back up the running installation", backup),
         ("Create a second organization after the backup", later_organization),
         ("Stop the instance", lambda: helper("stop")),
         ("Restore the backup", lambda: helper("restore", str(archive), "--yes")),
         ("Start the instance again", lambda: helper("start")),
         ("Wait for readiness after the restore", ready),
         ("The organization created after the backup is gone", later_organization_gone),
         ("Log in with the first administrator and the same identity", login)],
        [("Stop the installation and remove its containers", stop_and_remove_containers),
         ("Empty the bound data directory", empty_data_directory),
         ("Lay out the Compose file of the named-volume releases", use_named_volumes),
         ("Start the installation on the two named volumes", start_named_stack),
         ("Wait for readiness on the named volumes", ready),
         ("The two volumes hold the installation and the data directory is empty", volumes_hold_the_installation),
         ("Write documents with known content as the app user", write_documents),
         ("Log in as the administrator on the named volumes", named_login),
         ("Record the row count of every table and the checksum of every document", record_before_move),
         ("Put the Compose file of this release back", use_bind_mounts),
         ("Move the data into the data directory", move_data),
         ("Row counts and document checksums are unchanged and the documents belong to 10001", same_data_after_the_move),
         ("Both named volumes still exist", volumes_remain),
         ("Log in with the same identity after the move", named_login),
         ("Stop the instance", lambda: helper("stop")),
         ("Everything in postgres/ belongs to 70", owners_after_the_move),
         ("A second move-data is refused and changes nothing", second_move_is_refused),
         ("Start the instance again", lambda: helper("start")),
         ("Wait for readiness after the refused second move", ready),
         ("Log in with the same identity once more", named_login)],
    ]
    for active, actions in zip(rows, scenarios):
        for name, action in actions:
            step(active, name, action)
        active["outcome"] = "passed"
except Exception as error:
    exitcode = 1
    if active["outcome"] != "failed":
        active.update(outcome="failed", error={"type": "install." + type(error).__name__, "message": "Run setup failed."})
    print(active["error"]["message"], file=sys.stderr)
finally:
    initialized = owned and (installation / ".env.selfhost").exists()
    can_remove_work = not initialized
    try:
        unlisten()
        if initialized:
            use_bind_mounts()
            step(active, "Always stop the test installation", lambda: helper("stop"))
            step(active, "Remove the test installation containers", lambda: compose("down"))
            step(active, "Remove the named volumes of the move scenario", remove_named_volumes)
            if data_dir.is_dir():
                step(active, "Remove the test installation data",
                     lambda: mounted_data("rm", "-rf", "/data/postgres", "/data/documents", readonly=False))
            can_remove_work = True
    except Exception:
        exitcode = 1
    finally:
        if work is not None and can_remove_work:
            try:
                shutil.rmtree(work)
            except OSError:
                exitcode = 1
                print(f"Could not remove temporary installation: {work}", file=sys.stderr)
        elif work is not None:
            print(f"Retained temporary installation after failed cleanup: {work}", file=sys.stderr)
        run["finished"] = now()
        (args.report / "scenarios.json").write_text(json.dumps({"run": run, "scenarios": rows}, indent=2) + "\n")
        lines = ["# Scenario results", "", "| Feature | Scenario | Outcome | Duration (s) |", "|---|---|---|---|"]
        lines += [f"| install | {row['scenario']} | {row['outcome']} | {row['duration_s']:.3f} |" for row in rows]
        (args.report / "summary.md").write_text("\n".join(lines) + "\n")
sys.exit(exitcode)
PY
