#!/usr/bin/env python3
"""PreToolUse guard for the hausverwaltung workspace (user scope, ~/.coddy/hooks.json).

Blocks what an agent must never do there, whatever the permission mode:
- touch the production stack (containers, volumes, port 8000, docker-compose.prod.yml);
- use Docker outside the test DB or narrowly reviewed portable operations;
- edit a migration that is already committed;
- edit this guard or the user hooks file.
Exception (issue #193): removing the session's own disposable acceptance stack is
allowed only as the label-filtered removal loops documented in
docs/operations/acceptance-cleanup.md, matched in full.
Any other workspace passes untouched. Exit 0 with a deny JSON blocks the call.
"""
import json
import hashlib
import ipaddress
import os
import re
import shlex
import stat
import subprocess
import sys

REPO = os.path.expanduser("~/Developer/hausverwaltung")
TEST_COMPOSE = "infra/docker-compose.declaration-test.yml"
GUARD_PATHS = (os.path.expanduser("~/.coddy/hooks"), os.path.expanduser("~/.coddy/hooks.json"))
PROD_NAMES = ("hausverwaltung-db-1", "hausverwaltung-app-1", "hausverwaltung_pgdata",
              "hausverwaltung_documents", "docker-compose.prod.yml")
DOCKER_DESTRUCTIVE = re.compile(
    r"\bdocker(?:-compose)?\b[^|;&]*\b(rm|stop|kill|restart|down|prune|volume\s+rm|"
    r"container\s+rm|system\s+prune|rename|update)\b")
# Reviewed at main 3ea61481 (2026-12-30, the stack as of v0.7.0); a changed stack needs a fresh review.
PORTABLE_FILES = {
    "infra/docker-compose.yml": "cbaf6ac7b68c95f5137cb4a800585e700a914ab21041c1e4164bbba88a9acc2b",
    "infra/Caddyfile": "6dd9a73b44d736d04f9fbaf17c292e515f21ced9d1bb753a92981ca0dbf61d49",
}
# Read by the stack but neither checked nor derived in private_config: a set value is refused.
REFUSED_VARIABLES = (
    "VERWALINO_DATA_DIR", "HV_CLAMAV_DATABASE_DIR", "HV_SMTP_HOST", "HV_SMTP_PORT", "HV_SMTP_FROM",
    "HV_SMTP_SECURITY", "HV_SMTP_USERNAME", "HV_SMTP_PASSWORD", "HV_SMTP_TIMEOUT_SECONDS",
    "HV_ERROR_TRACKING_DSN", "HV_ERROR_TRACKING_ENVIRONMENT", "HV_RELEASE_ID", "HV_SUPPORT_URL",
    "HV_INVOICE_EXTRACTION_ENABLED",
)
# What the stack mounts from its own folder, with every parent below the root: a link there would hand the
# containers another host path; without one the paths stay inside the checkout. The build context ".." is the
# root itself. test-hv-guard.py fails when the stack names a relative source that is missing here.
STACK_PATHS = ("infra", "infra/db", "infra/db/prod-init.sh", "infra/Caddyfile")
# The same for folders that may be missing: the installer creates the data folders, and only the inbox
# profile, which the guard does not allow, mounts the virus database.
STACK_DATA_PATHS = ("infra/data", "infra/data/postgres", "infra/data/documents", "infra/clamav")
# Removal of a session's own disposable acceptance stack (issue #193): only the
# label-filtered removal loops of docs/operations/acceptance-cleanup.md, matched
# in full; anything else stays denied.
ACCEPTANCE_FILTER = "label=com.docker.compose.project=verwalino"
ACCEPTANCE_LOOPS = {
    "container": (["--all", "--quiet"], ["--force", "--volumes"]),
    "volume": (["--quiet"], []),
    "network": (["--quiet"], []),
    "image": (["--quiet", "--no-trunc"], []),
}


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "hausverwaltung guard: " + reason}}))
    sys.exit(0)


def git_read(root, *args):
    # Caller Git environment must not redirect the repository lookup.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", root, *args], capture_output=True, env=env)


def worktrees():
    result = git_read(REPO, "worktree", "list", "--porcelain", "-z")
    paths = [os.path.realpath(REPO)]
    if result.returncode == 0:
        paths += [os.path.realpath(os.fsdecode(line[9:]))
                  for line in result.stdout.split(b"\0") if line.startswith(b"worktree ")]
    return sorted(set(paths), key=len, reverse=True)


def workspace_root(path):
    path = os.path.realpath(path)
    return next((root for root in worktrees()
                 if path == root or path.startswith(root + os.sep)), None)


def in_repo(path):
    return bool(path and workspace_root(path))


def committed_migration(path, cwd):
    p = path if os.path.isabs(path) else os.path.join(cwd, path)
    p = os.path.realpath(p)
    root = workspace_root(p)
    if not root or not p.startswith(root + "/backend/migrations/versions/"):
        return False
    rel = os.path.relpath(p, root)
    r = git_read(root, "ls-files", "--error-unmatch", "--", rel)
    return r.returncode == 0


def guard_path(path, cwd):
    path = os.path.expanduser(path)
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    p2 = os.path.realpath(os.path.expanduser(path))
    return any(x == g or x.startswith(g + os.sep) for x in (p, p2) for g in GUARD_PATHS)


def simple_argv(cmd):
    # Deliberately no shell grammar, expansion, redirection, chaining or wrappers.
    if re.search(r"[\n\r\x00$`;&|<>()\\{}*?\[\]~^#]", cmd):
        return None
    try:
        return shlex.split(cmd, comments=False)
    except ValueError:
        return None


def safe_git(argv, cwd):
    if not argv or argv[0] != "git":
        return False
    if any(key.startswith("GIT_") for key in os.environ):
        return False
    args = argv[1:]
    if args[:1] == ["-C"] and len(args) >= 3:
        cwd = os.path.realpath(os.path.join(cwd, args[1]))
        if not in_repo(cwd):
            return False
        args = args[2:]
    options = {
        "diff": {"--cached", "--staged", "--stat", "--numstat", "--shortstat", "--summary", "--check",
                 "--name-only", "--name-status", "--no-color", "--color=never", "--no-ext-diff",
                 "--no-textconv", "--exit-code", "--quiet", "-w", "--ignore-space-at-eol"},
        "add": {"-A", "--all", "-u", "--update", "-n", "--dry-run", "-v", "--verbose", "-N", "--intent-to-add"},
        "status": {"--short", "-s", "--porcelain", "--porcelain=v1", "--porcelain=v2", "-b", "--branch", "-uno"},
        "ls-files": {"--stage", "-s", "--cached", "--modified", "--deleted", "--others", "--exclude-standard"},
    }
    if not args or args[0] not in options:
        return False
    verb, tail = args[0], args[1:]
    for arg in tail:
        if arg == "--":
            break
        if arg.startswith("-") and arg not in options[verb]:
            return False
    if verb == "diff":
        if any(k in os.environ for k in ("GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS", "GIT_CONFIG_COUNT",
                                         "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")):
            return False
        configured = git_read(cwd, "config", "--get-regexp", r"^diff\.(external|.*\.(command|textconv))$")
        if configured.returncode not in (0, 1) or configured.stdout.strip():
            return False
    return True


def walk(path, cwd):
    """Follow path as given, without normalizing it first; return its end, or None when a step is refused.

    Every step starts from an existing directory that is no symbolic link, the end exists and is no link
    either, and any error refuses. So ".." never cancels a component that is missing or leads elsewhere.
    """
    place = os.sep if os.path.isabs(path) else os.path.realpath(cwd)
    try:
        for part in path.split(os.sep):
            if not stat.S_ISDIR(os.lstat(place).st_mode):  # False for a link, too
                return None
            if part == os.pardir:
                place = os.path.dirname(place)
            elif part not in ("", os.curdir):
                place = os.path.join(place, part)
        return None if stat.S_ISLNK(os.lstat(place).st_mode) else place
    except (OSError, ValueError):
        return None


def exact_root(path, cwd, relative):
    # Compose takes its project directory, and with it ./data, ./db, ./Caddyfile and the build context "..",
    # from the path as given, not from the file a link leads to. So the path must walk to <root>/<relative>
    # itself and end in the file name (no trailing "/", "/." or "/.."). <root> is the real path of the
    # checkout or linked worktree (workspace_root).
    name, first = os.path.basename(relative), path.split(os.sep)[0]
    # Compose asks its remote loaders first, even when a folder of that name exists: "git@host:x/..",
    # "ssh://..", "github.com/..". A relative path therefore starts with a dot or a reviewed name.
    if (":" in path or path.startswith("//") or os.path.basename(path) != name or
            not (first == "" or first.startswith(".") or first in (name, relative.split(os.sep)[0]))):
        return None
    end = walk(path, cwd)
    root = end and workspace_root(end)
    if not root or end != os.path.join(root, relative):
        return None
    # The working directory may be spelled through a link, and Compose applies ".." to that spelling as text.
    # What it then names must be the same checkout, not a folder next to the link.
    spelled = os.path.normpath(os.path.join(cwd, path))
    if spelled.endswith(os.sep + relative) and os.path.realpath(spelled[:-len(relative)]) == root:
        return root
    return None


def stack_paths_safe(root):
    for path in STACK_PATHS + STACK_DATA_PATHS:
        try:
            if stat.S_ISLNK(os.lstat(os.path.join(root, path)).st_mode):
                return False
        except FileNotFoundError:
            if path not in STACK_DATA_PATHS:
                return False
        except OSError:
            return False
    return True


def reviewed_root(path, cwd, relative):
    root = exact_root(path, cwd, relative)
    if not root:
        return None
    try:
        with open(os.path.join(root, relative), "rb") as source:
            if hashlib.sha256(source.read()).hexdigest() == PORTABLE_FILES[relative]:
                return root
    except OSError:
        pass
    return None


def private_config(path, cwd, root):
    if exact_root(path, cwd, ".env.selfhost") != root:
        return False
    file = os.path.join(root, ".env.selfhost")
    try:
        info = os.stat(file)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 8192:
            return False
        with open(file) as source:
            lines = source.read().splitlines()
        config = {}
        for line in lines:
            if not line or line.startswith("#"):
                continue
            key, value = line.split("=", 1)
            if key in config:
                return False
            config[key] = value
        secrets = {"MIGRATOR_PASSWORD", "APP_RW_PASSWORD", "APP_WORKER_PASSWORD", "APP_REVIEW_PASSWORD", "SESSION_SECRET"}
        if set(config) != secrets | {"VERWALINO_MODE", "VERWALINO_DOMAIN", "VERWALINO_PORT", "VERWALINO_IMAGE", "VERWALINO_PROXY_SUBNET"}:
            return False
        if any(not re.fullmatch(r"[a-f0-9]{64}", config[key]) for key in secrets):
            return False
        port = config["VERWALINO_PORT"]
        if not re.fullmatch(r"[1-9][0-9]{3,4}", port) or not 1024 <= int(port) <= 65535 or int(port) in (8000, 5432, 55432):
            return False
        image = config["VERWALINO_IMAGE"]
        if image != "verwalino:local" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:_-]*@sha256:[a-f0-9]{64}", image):
            return False
        subnet = ipaddress.IPv4Network(config["VERWALINO_PROXY_SUBNET"], strict=True)
        private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        if not 24 <= subnet.prefixlen <= 28 or not any(subnet.subnet_of(ipaddress.IPv4Network(net)) for net in private):
            return False
        mode, domain = config["VERWALINO_MODE"], config["VERWALINO_DOMAIN"]
        if mode == "local":
            if domain:
                return False
        elif mode in ("https", "proxy"):
            if len(domain) > 253 or "." not in domain or not re.search(r"[a-z]", domain.rsplit(".", 1)[-1]):
                return False
            if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in domain.split(".")):
                return False
        else:
            return False
        public = mode != "local"  # https and proxy serve the domain with a secure cookie; only https starts Caddy
        config.update(VERWALINO_ALLOWED_HOSTS=(domain + "," if public else "") + "localhost,127.0.0.1",
                      VERWALINO_PUBLIC_HOST=domain if public else "",  # host of the mail links
                      VERWALINO_COOKIE_SECURE="true" if public else "false",
                      VERWALINO_COOKIE_NAME="__Host-hv_session" if public else "hv_session")
        if any(os.environ.get(key) for key in REFUSED_VARIABLES):  # the stack reads an empty value as unset
            return False
        if all(key not in os.environ or os.environ[key] == value for key, value in config.items()):
            return config
        return False
    except (OSError, ValueError, UnicodeError):
        return False


def docker_environment_safe():
    return not any(key.startswith(("DOCKER_", "COMPOSE_")) for key in os.environ)


def compose_allowed(argv, cwd):
    if not argv or argv[:2] != ["docker", "compose"] or not docker_environment_safe():
        return False
    args, selected = argv[2:], {}
    aliases = {"-p": "project", "--project-name": "project", "-f": "file", "--file": "file",
               "--env-file": "env", "--profile": "profile"}
    while args and args[0].startswith("-"):
        option, equal, value = args[0].partition("=")
        key = aliases.get(option)
        if not key or (equal and not option.startswith("--")):
            return False
        if not equal:
            if len(args) < 2 or args[1].startswith("-"):
                return False
            value, args = args[1], args[2:]
        else:
            args = args[1:]
        if not value or (key in selected and key != "profile"):
            return False
        selected.setdefault(key, []).append(value)
    if "file" not in selected or not args:
        return False
    file = selected["file"][0]
    if exact_root(file, cwd, TEST_COMPOSE):
        overrides = set(aliases) | {"--project-directory", "--all-resources", "--compatibility", "--dry-run",
                                    "--ansi", "--parallel", "--progress", "--volumes"}
        return set(selected) == {"file"} and not any(
            a.partition("=")[0] in overrides or a.startswith(("-f", "-p")) or
            (args[0] in ("down", "rm") and a.startswith("-") and not a.startswith("--") and "v" in a)
            for a in args[1:])
    root = reviewed_root(file, cwd, "infra/docker-compose.yml")
    if not root or set(selected) != {"project", "env", "file", "profile"} or selected["project"] != ["verwalino"]:
        return False
    if not stack_paths_safe(root):
        return False
    profiles = selected["profile"]
    config = private_config(selected["env"][0], cwd, root)
    if not config or sorted(profiles) != (["https", "ops"] if config["VERWALINO_MODE"] == "https" else ["ops"]):
        return False
    fixed = [
        ["build", "app"], ["pull", "app"], ["up", "-d", "--wait", "--wait-timeout", "120", "db"],
        ["stop", "app"], ["run", "--rm", "--no-deps", "-T", "migrate"],
        ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "app"], ["stop"], ["ps"],
    ]
    if "https" in profiles:
        fixed.append(["up", "-d", "--no-deps", "caddy"])
    if args in fixed:
        return True
    if args[:1] == ["logs"]:
        tail = args[1:]
        if tail[:1] == ["--tail"] and len(tail) >= 2 and re.fullmatch(r"[0-9]{1,4}", tail[1]):
            tail = tail[2:]
        return not tail or (len(tail) == 1 and tail[0] in ("app", "db", "migrate", "bootstrap", "caddy"))
    if args[:5] != ["run", "--rm", "--no-deps", "-T", "bootstrap"]:
        return False
    tail, admin = args[5:], {}
    while tail:
        option = tail[0]
        if option in admin or option not in ("--org", "--email", "--name", "--password-stdin"):
            return False
        if option == "--password-stdin":
            admin[option], tail = True, tail[1:]
        else:
            if len(tail) < 2 or not tail[1] or tail[1].startswith("-"):
                return False
            admin[option], tail = tail[1], tail[2:]
    return {"--org", "--email", "--password-stdin"} <= set(admin)


def caddy_allowed(argv, cwd):
    if not argv or argv[:2] != ["docker", "run"] or not docker_environment_safe():
        return False
    args, options = argv[2:], {}
    aliases = {"--network": "network", "--cap-drop": "cap-drop", "--cap-add": "cap-add", "--security-opt": "security-opt",
               "--mount": "mount", "-v": "volume", "--volume": "volume", "-e": "env", "--env": "env"}
    while args and args[0].startswith("-"):
        option, equal, value = args[0].partition("=")
        if option in ("--rm", "--read-only") and not equal:
            key, value, args = option[2:], True, args[1:]
        else:
            key = aliases.get(option)
            if not key:
                return False
            if equal:
                args = args[1:]
            elif len(args) >= 2:
                value, args = args[1], args[2:]
            else:
                return False
        if key in options:
            return False
        options[key] = value
    expected = {"rm", "read-only", "network", "cap-drop", "cap-add", "security-opt", "env"}
    if set(options) not in (expected | {"mount"}, expected | {"volume"}):
        return False
    if (options["network"] != "none" or options["cap-drop"] != "ALL" or options["cap-add"] != "NET_BIND_SERVICE" or
            options["security-opt"] not in ("no-new-privileges", "no-new-privileges:true") or
            options["env"] != "VERWALINO_DOMAIN=validation.invalid"):
        return False
    if "mount" in options:
        parts = options["mount"].split(",")
        mount = {}
        for part in parts:
            key, _, value = part.partition("=")
            if key in mount:
                return False
            mount[key] = value
        if set(mount) != {"type", "src", "dst", "readonly"} or mount["type"] != "bind" or mount["dst"] != "/etc/caddy/Caddyfile" or mount["readonly"]:
            return False
        source = mount["src"]
    else:
        parts = options["volume"].split(":")
        if len(parts) != 3 or parts[1:] != ["/etc/caddy/Caddyfile", "ro"]:
            return False
        source = parts[0]
    return bool(reviewed_root(source, cwd, "infra/Caddyfile") and args == [
        "caddy:2.10.2-alpine", "caddy", "validate", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"])


def parse_acceptance_loop(tokens, pos):
    """Parse one documented cleanup loop at tokens[pos]; return the position after it.

    docker <type> ls <listflags> --filter <filter> ['|' 'sort' '-u'] '|'
    while IFS= read -r resource ';' do docker <type> rm <rmflags> "$resource"
    ['||' 'exit' '1'] ';' done
    """
    if not (len(tokens) > pos + 2 and tokens[pos] == "docker"
            and tokens[pos + 1] in ACCEPTANCE_LOOPS and tokens[pos + 2] == "ls"):
        return None
    kind = tokens[pos + 1]
    listflags, rmflags = ACCEPTANCE_LOOPS[kind]
    pos += 3
    for flag in listflags:
        if pos >= len(tokens) or tokens[pos] != flag:
            return None
        pos += 1
    if pos < len(tokens) and tokens[pos] == "--filter":
        if pos + 1 >= len(tokens) or tokens[pos + 1] != ACCEPTANCE_FILTER:
            return None
        pos += 2
    elif pos < len(tokens) and tokens[pos].startswith("--filter="):
        if tokens[pos] != "--filter=" + ACCEPTANCE_FILTER:
            return None
        pos += 1
    else:
        return None
    if kind == "image" and tokens[pos:pos + 3] == ["|", "sort", "-u"]:
        pos += 3
    if tokens[pos:pos + 8] != ["|", "while", "IFS=", "read", "-r", "resource", ";", "do"]:
        return None
    pos += 8
    body = ["docker", kind, "rm", *rmflags, "$resource"]
    if tokens[pos:pos + len(body)] != body:
        return None
    pos += len(body)
    if tokens[pos:pos + 3] == ["||", "exit", "1"]:
        pos += 3
    if pos < len(tokens) and tokens[pos] == ";":
        pos += 1
    if pos >= len(tokens) or tokens[pos] != "done":
        return None
    return pos + 1


def acceptance_rm_allowed(cmd):
    """Allow only the documented label-filtered acceptance cleanup loops, in full.

    The whole command must be one or more of the removal loops of
    docs/operations/acceptance-cleanup.md (each a listing filtered by exactly
    label=com.docker.compose.project=verwalino piped into the while loop that
    removes "$resource"), joined only by newlines; every other token — extra
    operands, other filters, substitutions, redirections, comments, docker
    compose down, prunes — stays denied.
    """
    if not docker_environment_safe():
        return False
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars="|&;<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return False
    pos = parse_acceptance_loop(tokens, 0)
    if pos is None:
        return False
    while pos < len(tokens):
        if tokens[pos] == ";" and pos + 1 < len(tokens):
            pos += 1
        if tokens[pos:pos + 1] != ["docker"]:
            return False
        pos = parse_acceptance_loop(tokens, pos)
        if pos is None:
            return False
    return True


def check_command(cmd, cwd):
    c = " ".join(cmd.split())
    argv = simple_argv(cmd)
    if safe_git(argv, cwd):
        return
    if re.match(r"\s*git\s+(?:(?:-C|-c)\s+\S+\s+)*(?:diff|add|status|ls-files)\b", cmd):
        deny("only simple local Git read/staging arguments are allowed; no shell syntax or external diff programs")
    if argv and argv[0] == "docker" and len(argv) > 1 and argv[1].startswith("-"):
        deny("Docker host, context and execution overrides are not supported")
    if any(n in c for n in PROD_NAMES):
        deny("the production stack (containers hausverwaltung-db-1/-app-1, their volumes, "
             "docker-compose.prod.yml) is off limits")
    if re.search(r"(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):8000\b", c):
        deny("port 8000 is the production app; use the local dev API on :18000")
    if re.search(r"\bdocker[- ]compose\b|\bdocker\s+compose\b", c):
        if not compose_allowed(argv, cwd):
            deny("only the explicit test Compose file or reviewed verwalino installer operations with .env.selfhost are allowed")
    elif re.search(r"\bdocker\s+run\b", c):
        if not caddy_allowed(argv, cwd):
            deny("docker run is limited to isolated validation of the reviewed Caddyfile")
    elif re.search(r"\bdocker\s+(?:start|create)\b|\bdocker\s+container\s+(?:start|create|run)\b", c):
        deny("arbitrary container starts are not allowed")
    elif DOCKER_DESTRUCTIVE.search(c):
        if not acceptance_rm_allowed(cmd):
            deny("destructive docker commands are not allowed; only ps, logs, inspect and exec")
    if "migrations/versions" in c and re.search(
            r"\bsed\s+-i|\bperl\s+-[a-z]*i|>|\btee\b|\bmv\b|\brm\b|\bcp\b|"
            r"\bgit\s+(checkout|restore|reset|revert)\b|\btruncate\b|\bpython3?\s+-c\b", c):
        deny("committed migrations must not be changed from the shell; add a new migration instead")
    if any(g in c for g in ("/.coddy/hooks", ".coddy/hooks.json", "hv_guard.py")) and \
            re.search(r">|\bsed\s+-i|\btee\b|\bmv\b|\brm\b|\bcp\b|\bchmod\b|\btruncate\b", c):
        deny("the guard and the hooks file must not be changed by the agent")


def main():
    data = json.load(sys.stdin)
    cwd = data.get("cwd") or ""
    if not in_repo(cwd):
        return
    tool = data.get("tool_name") or ""
    args = data.get("tool_input") or {}
    if tool == "run_command":
        check_command(str(args.get("command") or ""), cwd)
    elif tool in ("edit", "write", "apply_patch"):
        path = str(args.get("path") or "")
        if path and committed_migration(path, cwd):
            deny("this migration is already committed and must not be edited; add a new migration instead")
        if path and guard_path(path, cwd):
            deny("the guard and the hooks file must not be changed by the agent")


if __name__ == "__main__":
    main()
