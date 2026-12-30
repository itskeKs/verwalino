"""Guard decisions only: no Docker, HTTP, stack installation or database access.

python3 scripts/test-hv-guard.py --guard ~/.coddy/hooks/hv_guard.py
"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

parser = argparse.ArgumentParser()
parser.add_argument("--guard", default=str(Path(__file__).with_name("hv_guard.py")))
options, remaining = parser.parse_known_args()
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("hv_guard_under_test", options.guard)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
SOURCE = Path(__file__).resolve().parents[1]
GUARD_HOOK = os.path.expanduser("~/.coddy/hooks/hv_guard.py")
GUARD_CONFIG = os.path.expanduser("~/.coddy/hooks.json")
PORTABLE = SOURCE / ".coddy/worktrees/feat-portable-docker"
if not (PORTABLE / "scripts/self-host.sh").exists():
    PORTABLE = SOURCE
REAL_RUN = subprocess.run
MODES = (("local", "", ""), ("https", "verwaltung.example.org", "--profile https"),
         ("proxy", "verwaltung.example.org", ""))


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.repo = Path(cls.temp.name).resolve() / "repo"
        cls.repo.mkdir()
        cls.git("init", "-q")
        cls.git("config", "user.name", "Guard tests")
        cls.git("config", "user.email", "guard@example.invalid")
        (cls.repo / "backend/migrations/versions").mkdir(parents=True)
        (cls.repo / "backend/migrations/versions/0001_test.py").write_text("# committed\n")
        for name in ("infra/docker-compose.yml", "infra/Caddyfile", "infra/db/prod-init.sh"):
            dest = cls.repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((PORTABLE / name).read_bytes())
        (cls.repo / "infra/docker-compose.declaration-test.yml").write_text("services: {}\n")
        cls.git("add", ".")
        cls.git("commit", "-qm", "Guard fixture")
        cls.worktree = cls.repo / ".coddy/worktrees/portable"
        cls.worktree.parent.mkdir(parents=True)
        cls.git("worktree", "add", "-qb", "fixture", str(cls.worktree))

    @classmethod
    def git(cls, *args):
        return REAL_RUN(["git", "-C", str(cls.repo), *args], check=True,
                        text=True, capture_output=True)

    def setUp(self):
        self.patchers = [patch.object(guard, "REPO", str(self.repo)),
                         patch.dict(os.environ, {}, clear=True),
                         patch.object(guard.subprocess, "run", side_effect=self.git_only)]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)
        self.config_text = "\n".join([
            "VERWALINO_MODE=local", "VERWALINO_DOMAIN=", "VERWALINO_PORT=18080",
            "VERWALINO_IMAGE=verwalino:local", "VERWALINO_PROXY_SUBNET=172.30.97.0/28",
            *[f"{key}=" + "a" * 64 for key in ("MIGRATOR_PASSWORD", "APP_RW_PASSWORD",
                "APP_WORKER_PASSWORD", "APP_REVIEW_PASSWORD", "SESSION_SECRET")], ""])
        for root in (self.repo, self.worktree):
            config = root / ".env.selfhost"
            config.write_text(self.config_text)
            config.chmod(0o600)

    @staticmethod
    def git_only(args, **kwargs):
        if not isinstance(args, list) or args[0] != "git":
            raise AssertionError(f"Tests must never execute external commands: {args!r}")
        return REAL_RUN(args, **kwargs)

    def decision(self, command, cwd=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                guard.check_command(command, str(cwd or self.repo))
            except SystemExit as exc:
                self.assertEqual(exc.code, 0)
        return json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"] if out.getvalue() else "allow"

    def allow(self, command, cwd=None):
        self.assertEqual(self.decision(command, cwd), "allow", command)

    def block(self, command, cwd=None):
        self.assertEqual(self.decision(command, cwd), "deny", command)

    def compose(self, tail, root=None, extra=""):
        root = root or self.repo
        return (f"docker compose --project-name verwalino --env-file {root}/.env.selfhost "
                f"-f {root}/infra/docker-compose.yml --profile ops {extra} {tail}")

    def caddy(self, root=None):
        root = root or self.repo
        return ("docker run --rm --network none --read-only --cap-drop ALL --cap-add NET_BIND_SERVICE "
                "--security-opt no-new-privileges:true --env VERWALINO_DOMAIN=validation.invalid "
                f"--mount type=bind,src={root}/infra/Caddyfile,dst=/etc/caddy/Caddyfile,readonly "
                "caddy:2.10.2-alpine caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile")

    def each_mode(self):
        """Write the private configuration of each mode and yield its allowed `ps` call."""
        for mode, domain, profile in MODES:
            (self.repo / ".env.selfhost").write_text(self.config_text.replace("MODE=local", f"MODE={mode}").replace(
                "VERWALINO_DOMAIN=\n", f"VERWALINO_DOMAIN={domain}\n"))
            yield mode, self.compose("ps", self.repo, profile)

    @staticmethod
    def stack_variables():
        # Every interpolation of the stack under review; `$$` is a literal dollar.
        return set(re.findall(r"(?<!\$)\$\{?([A-Za-z_]\w*)", (SOURCE / "infra/docker-compose.yml").read_text()))

    def test_git_read_and_staging(self):
        for command in ("git diff -- docker-compose.prod.yml", "git diff --cached -- infra/docker-compose.yml",
                        "git diff --stat -- docker-compose.prod.yml", "git add -- infra/docker-compose.yml",
                        "git add -- docker-compose.prod.yml", "git status --short", "git ls-files -- infra/docker-compose.yml"):
            with self.subTest(command=command):
                self.allow(command)

    def test_git_has_no_shell_or_external_program_exception(self):
        for command in ("git diff --ext-diff -- docker-compose.prod.yml",
                        "git diff --textconv -- docker-compose.prod.yml",
                        "git -c diff.external=evil diff -- docker-compose.prod.yml",
                        "GIT_EXTERNAL_DIFF=evil git diff -- docker-compose.prod.yml",
                        "git diff --output=docker-compose.prod.yml",
                        "git diff * docker-compose.prod.yml", "git diff ? docker-compose.prod.yml",
                        "git diff [a-z]* docker-compose.prod.yml", "git -C . diff --ext-diff -- README.md",
                        "git diff ^README.md docker-compose.prod.yml",
                        "git status --short > docker-compose.prod.yml",
                        "git diff -- docker-compose.prod.yml; touch marker",
                        "git diff -- docker-compose.prod.yml && touch marker",
                        "git diff -- docker-compose.prod.yml | cat",
                        "git add -- infra/docker-compose.yml $(touch marker)",
                        "git add -- infra/docker-compose.yml `touch marker`",
                        "git status --short\ndocker stop hausverwaltung-app-1",
                        f"git diff -- infra/docker-compose.yml > {GUARD_HOOK}"):
            with self.subTest(command=command):
                self.block(command)

    def test_git_external_diff_environment_and_configuration(self):
        with patch.dict(os.environ, {"GIT_EXTERNAL_DIFF": "evil"}):
            self.block("git diff -- docker-compose.prod.yml")
        self.git("config", "diff.external", "evil")
        try:
            self.block("git diff -- docker-compose.prod.yml")
        finally:
            self.git("config", "--unset", "diff.external")

    def test_installer_operations_in_checkout_and_linked_worktree(self):
        tails = ("build app", "pull app", "up -d --wait --wait-timeout 120 db", "stop app",
                 "run --rm --no-deps -T migrate", "up -d --no-deps --wait --wait-timeout 120 app",
                 "ps", "logs --tail 100 app", "stop")
        for root in (self.repo, self.worktree):
            for tail in tails:
                with self.subTest(root=root.name, tail=tail):
                    self.allow(self.compose(tail, root), root)
            self.allow(self.compose('run --rm --no-deps -T bootstrap --org "Example Company" '
                                    '--email admin@example.org --name Administrator --password-stdin', root), root)
            config = root / ".env.selfhost"
            config.write_text(self.config_text.replace("MODE=local", "MODE=https").replace(
                "VERWALINO_DOMAIN=\n", "VERWALINO_DOMAIN=verwaltung.example.org\n"))
            self.allow(self.compose("up -d --no-deps caddy", root, "--profile https"), root)

    def test_proxy_mode_runs_without_the_https_profile(self):
        config = self.repo / ".env.selfhost"
        config.write_text(self.config_text.replace("MODE=local", "MODE=proxy").replace(
            "VERWALINO_DOMAIN=\n", "VERWALINO_DOMAIN=verwaltung.example.org\n"))
        for tail in ("ps", "up -d --no-deps --wait --wait-timeout 120 app", "stop"):
            with self.subTest(tail=tail):
                self.allow(self.compose(tail))
        # The bundled Caddy belongs to https mode only: no profile, no caddy service.
        self.block(self.compose("ps", self.repo, "--profile https"))
        self.block(self.compose("up -d --no-deps caddy"))
        config.write_text(self.config_text.replace("MODE=local", "MODE=proxy"))
        self.block(self.compose("ps"))

    def test_mail_link_host_in_the_environment_matches_the_mode(self):
        # VERWALINO_PUBLIC_HOST is the host of password-reset and invitation links.
        config = self.repo / ".env.selfhost"
        for mode, domain, profile in (("local", "", ""), ("https", "verwaltung.example.org", "--profile https"),
                                      ("proxy", "verwaltung.example.org", "")):
            config.write_text(self.config_text.replace("MODE=local", f"MODE={mode}").replace(
                "VERWALINO_DOMAIN=\n", f"VERWALINO_DOMAIN={domain}\n"))
            command = self.compose("ps", self.repo, profile)
            with self.subTest(mode=mode, host="derived"), patch.dict(os.environ, {"VERWALINO_PUBLIC_HOST": domain}):
                self.allow(command)
            with self.subTest(mode=mode, host="foreign"), patch.dict(os.environ, {"VERWALINO_PUBLIC_HOST": "attacker.example"}):
                self.block(command)

    def test_every_stack_variable_is_checked_or_refused(self):
        checked = guard.private_config(".env.selfhost", str(self.repo), str(self.repo))
        self.assertEqual(self.stack_variables() - set(checked) - set(guard.REFUSED_VARIABLES), set())

    def test_unchecked_stack_variables_must_be_unset_or_empty(self):
        for mode, command in self.each_mode():
            with self.subTest(mode=mode, value="empty"), patch.dict(os.environ, dict.fromkeys(guard.REFUSED_VARIABLES, "")):
                self.allow(command)
            for name in guard.REFUSED_VARIABLES:
                with self.subTest(mode=mode, name=name), patch.dict(os.environ, {name: "override"}):
                    self.block(command)

    def test_stack_variables_cannot_be_set_inside_the_command(self):
        for mode, command in self.each_mode():
            self.allow(command)
            for name in sorted(self.stack_variables()):
                for form in (f"{name}=/tmp/x {command}", f"env {name}=/tmp/x {command}",
                             f"export {name}=/tmp/x; {command}", f"export {name}=/tmp/x && {command}",
                             f"export {name}=/tmp/x\n{command}", f"{name}=/tmp/x\n{command}",
                             f"{command} {name}=/tmp/x"):
                    with self.subTest(mode=mode, form=form):
                        self.block(form)

    def test_default_data_folders_must_not_be_links(self):
        data = self.repo / "infra/data"
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        for mode, command in self.each_mode():
            with self.subTest(mode=mode, data="missing"):
                self.allow(command)
            for folder in (data / "postgres", data / "documents"):
                folder.mkdir(parents=True)
            with self.subTest(mode=mode, data="folders"):
                self.allow(command)
            shutil.rmtree(data)
            for path in (data, data / "postgres", data / "documents"):
                # Outside the checkout, inside it, and dangling.
                for target in (Path(self.temp.name), self.repo / "backend", self.repo / "missing"):
                    path.parent.mkdir(exist_ok=True)
                    path.symlink_to(target)
                    with self.subTest(mode=mode, path=path.name, target=target.name):
                        self.block(command)
                    path.unlink()
                    shutil.rmtree(data, ignore_errors=True)
        linked = self.worktree / "infra/data"
        linked.symlink_to(Path(self.temp.name))
        self.addCleanup(linked.unlink)
        self.block(self.compose("ps", self.worktree), self.worktree)

    def test_relative_and_equals_options(self):
        self.allow("docker compose -p verwalino --env-file=.env.selfhost --file=infra/docker-compose.yml --profile=ops ps")
        self.allow("docker compose --project-name=verwalino --env-file ../.env.selfhost -f docker-compose.yml --profile ops ps", self.repo / "infra")

    def test_compose_paths_only_at_their_reviewed_location(self):
        outside = Path(self.temp.name).resolve() / "outside"
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside)
        inner = self.repo / "inner"
        self.addCleanup(inner.unlink)
        (self.repo / "scripts").mkdir(exist_ok=True)
        (outside / "deep").mkdir()
        for link, target in ((outside / "stack.yml", self.repo / "infra/docker-compose.yml"),
                             (outside / "docker-compose.yml", self.repo / "infra/docker-compose.yml"),
                             (outside / ".env.selfhost", self.repo / ".env.selfhost"),
                             (outside / "infra", self.repo / "infra"), (outside / "checkout", self.repo),
                             (outside / "link", self.repo / "scripts"), (inner, outside / "deep")):
            link.symlink_to(target)
        compose, env = f"{self.repo}/infra/docker-compose.yml", f"{self.repo}/.env.selfhost"
        test_stack = f"{self.repo}/infra/docker-compose.declaration-test.yml"

        def forms(file, config):
            good = self.compose("ps")
            for option, flag in (("--env-file ", "-f "), ("--env-file=", "--file=")):
                yield good.replace(f"--env-file {env}", option + config).replace(f"-f {compose}", flag + file)

        tricks = ("{}/", "{}//", "{}/.", "{}/x/..")
        files = [trick.format(path) for trick in tricks
                 for path in (compose, "infra/docker-compose.yml", f"{outside}/stack.yml", "../outside/stack.yml")]
        files += [f"{outside}/stack.yml", "../outside/stack.yml", f"{outside}/docker-compose.yml",  # linked file
                  f"{outside}/infra/docker-compose.yml", "../outside/infra/docker-compose.yml",  # linked parent
                  f"{outside}/checkout/infra/docker-compose.yml",
                  f"{outside}/link/../infra/docker-compose.yml", "../outside/link/../infra/docker-compose.yml",
                  # As text this is the reviewed file; with the link followed it passes through outside/infra.
                  f"{inner}/../infra/docker-compose.yml", "inner/../infra/docker-compose.yml",
                  "oci://registry.example/stack:1", f"oci://{compose}", "github.com/example/stack",
                  "https://github.com/example/stack.git", "github.com/example/stack/infra/docker-compose.yml",
                  "git@github.com:example/stack.git", f"file://{compose}", f"/{compose}"]
        configs = [trick.format(path) for trick in tricks for path in (env, ".env.selfhost", f"{outside}/.env.selfhost")]
        configs += [f"{outside}/.env.selfhost", "../outside/.env.selfhost", f"{outside}/checkout/.env.selfhost",
                    f"{outside}/link/../.env.selfhost", f"{inner}/../.env.selfhost", f"/{env}"]
        for file, config in [(file, env) for file in files] + [(compose, config) for config in configs]:
            for command in forms(file, config):
                with self.subTest(command=command):
                    self.block(command)
        for file in (f"{test_stack}/", f"{test_stack}/.", f"{outside}/infra/docker-compose.declaration-test.yml",
                     f"{outside}/link/../infra/docker-compose.declaration-test.yml"):
            with self.subTest(file=file):
                self.block(f"docker compose -f {file} up -d")
        relative = "docker compose -p verwalino --env-file .env.selfhost -f infra/docker-compose.yml --profile ops ps"
        self.block(relative, inner / "..")

        for root in (self.repo, self.worktree):
            self.allow(relative, root)
            self.allow(relative.replace(".env", "../.env").replace("infra/", ""), root / "infra")
        # ".." that crosses no link names the same file either way.
        for file, config in ((compose, env), ("infra/docker-compose.yml", ".env.selfhost"),
                             ("./infra/docker-compose.yml", "./.env.selfhost"),
                             (f"{self.repo}/infra/../infra/docker-compose.yml", f"{self.repo}/infra/../.env.selfhost")):
            for command in forms(file, config):
                with self.subTest(command=command):
                    self.allow(command)

    def test_remote_references_are_refused_even_when_such_folders_exist(self):
        test_file = "infra/docker-compose.declaration-test.yml"
        prefixes = {"git@evil.example:x/..": "git@evil.example:x", "evil.example:x/..": "evil.example:x",
                    "ssh://git@host/a/../../..": "ssh:/git@host/a", "git://host/../..": "git:/host",
                    "https://host/a.git/../../..": "https:/host/a.git", "oci://host/a/../../..": "oci:/host/a",
                    "github.com/example/stack/../../..": "github.com/example/stack"}
        for prefix, folder in prefixes.items():
            commands = [self.compose("ps").replace(f"-f {self.repo}/", f"{flag}{prefix}/") for flag in ("-f ", "--file=")]
            commands += [f"docker compose {flag}{prefix}/{test_file} up -d" for flag in ("-f ", "--file=")]
            commands.append(self.compose("ps").replace(f"--env-file {self.repo}/", f"--env-file {prefix}/"))
            for exists in (False, True):
                if exists:
                    (self.repo / folder).mkdir(parents=True)
                    self.addCleanup(shutil.rmtree, self.repo / folder.split("/")[0])
                for command in commands:
                    with self.subTest(command=command, exists=exists):
                        self.block(command)

    def test_every_step_of_a_compose_path_must_exist_and_be_a_folder(self):
        for step in ("missing/..", "infra/missing/../..", "infra/Caddyfile/../.."):
            for start in (f"{self.repo}/", "./"):
                for command in (self.compose("ps").replace(f"-f {self.repo}/", f"-f {start}{step}/"),
                                self.compose("ps").replace(f"--env-file {self.repo}/", f"--env-file {start}{step}/"),
                                f"docker compose -f {start}{step}/infra/docker-compose.declaration-test.yml up -d"):
                    with self.subTest(command=command):
                        self.block(command)

    def test_working_directory_may_be_spelled_through_a_link(self):
        parent = Path(self.temp.name).resolve() / "parent"
        parent.symlink_to(self.repo.parent)
        self.addCleanup(parent.unlink)
        checkout = Path(self.temp.name).resolve() / "checkout"
        checkout.symlink_to(self.repo)
        self.addCleanup(checkout.unlink)
        portable = "docker compose -p verwalino --env-file {}.env.selfhost -f {}docker-compose.yml --profile ops ps"
        test_stack = "docker compose -f {}docker-compose.declaration-test.yml up -d"
        for root in (parent / "repo", parent / "repo/.coddy/worktrees/portable", checkout):
            for cwd, env, infra in ((root, "", "infra/"), (root, "./", "./infra/"), (root / "infra", "../", ""),
                                    (root / "infra", "../", "../infra/")):
                with self.subTest(cwd=cwd, infra=infra):
                    self.allow(portable.format(env, infra), cwd)
                    self.allow(test_stack.format(infra), cwd)
            for env, infra in ((f"{root}/", "infra/"), ("", f"{root}/infra/")):
                with self.subTest(root=root, infra=infra):
                    self.block(portable.format(env, infra), root)
            with self.subTest(root=root, stack="test"):
                self.block(test_stack.format(f"{root}/infra/"), root)
        # Compose reads "linked/.." as text: next to this link lies another infra folder.
        aside = Path(self.temp.name).resolve() / "aside"
        aside.mkdir()
        self.addCleanup(shutil.rmtree, aside)
        (aside / "linked").symlink_to(self.repo / "infra")
        for infra in ("folder", "link"):
            if infra == "folder":
                shutil.copytree(self.repo / "infra", aside / "infra")
            else:
                shutil.rmtree(aside / "infra")
                (aside / "infra").symlink_to(self.repo / "infra")
            with self.subTest(infra=infra):
                self.block(portable.format(f"{self.repo}/", "../infra/"), aside / "linked")
                self.block(portable.format("../", f"{self.repo}/infra/"), aside / "linked")
                self.block(test_stack.format("../infra/"), aside / "linked")

    def test_stack_folders_of_the_checkout_must_not_be_links(self):
        aside = Path(self.temp.name).resolve() / "aside"
        for name, command, cwd in (("infra/db", self.compose("ps"), self.repo),
                                   ("infra/db/prod-init.sh", self.compose("ps"), self.repo),
                                   ("infra/Caddyfile", self.compose("ps"), self.repo),
                                   ("infra", self.compose("ps", self.worktree), self.worktree)):
            path = cwd / name
            self.allow(command, cwd)
            path.rename(aside)
            try:
                with self.subTest(name=name, target=None):
                    self.block(command, cwd)
                # The same content elsewhere, another checkout's infra, and a dangling link.
                for target in (aside, self.repo / "infra", self.repo / "missing"):
                    path.symlink_to(target)
                    with self.subTest(name=name, target=target.name):
                        self.block(command, cwd)
                    path.unlink()
            finally:
                aside.rename(path)
            self.allow(command, cwd)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_unreadable_stack_folders_are_refused(self):
        data = self.repo / "infra/data"
        data.mkdir()
        self.addCleanup(shutil.rmtree, data)
        (data / "postgres").symlink_to(self.temp.name)
        data.chmod(0)
        try:
            self.block(self.compose("ps"))
        finally:
            data.chmod(0o700)
        (data / "postgres").unlink()
        self.allow(self.compose("ps"))

    def test_every_relative_source_of_the_stack_is_checked(self):
        text = re.sub(r"(?m)^\s*#.*$", "", (SOURCE / "infra/docker-compose.yml").read_text())
        text = re.sub(r"\$\{\w+:?-([^}]*)\}", r"\1", text)  # the default counts: a set folder variable is refused
        # Every value that starts with "./" or "..", and every bind source or build path that is not absolute.
        sources = set(re.findall(r"""(?m)(?:^|[\s"'\[])(\.\.?(?:/[^\s:"',\]]*)?)(?=[\s:"',\]]|$)""", text))
        sources |= set(re.findall(r"""(?m)(?<![\w-])(?:source|context|dockerfile|env_file|file):[ ]*["']?([^\s/"'][^\s"']*)""", text))
        self.assertTrue({"..", "./db/prod-init.sh", "./Caddyfile", "./data/postgres"} <= sources, sources)
        needed = set()
        for source in sources:
            path = Path(os.path.normpath(os.path.join("infra", source)))
            needed |= {str(path), *map(str, path.parents)}
        self.assertEqual(needed - {"."} - set(guard.STACK_PATHS) - set(guard.STACK_DATA_PATHS), set())

    def test_portable_rejects_overrides_and_unreviewed_paths(self):
        good = self.compose("ps")
        bad = [good.replace("--project-name verwalino", "--project-name hausverwaltung"),
               good.replace("--project-name verwalino", ""), good.replace("--env-file", "--env-file /tmp/.env.foreign --env-file"),
               good.replace("--project-name verwalino", "--project-name verwalino -p hausverwaltung"),
               good.replace("--profile ops", "--profile ops --profile ops"),
               good.replace("--profile ops", "--profile arbitrary"),
               good.replace("--profile ops", "--profile ops --project-directory /tmp"),
               good.replace("-f ", "-f /tmp/override.yml -f "),
               good.replace("-f ", "--env-file .env.selfhost -f "),
               good.replace("docker compose", "docker --context alpha compose"),
               good.replace("docker compose", "docker -H unix:///var/run/docker.sock compose"),
               good.replace("docker compose", "env COMPOSE_FILE=evil docker compose"),
               good.replace("docker compose", "DOCKER_HOST=ssh://alpha docker compose"),
               good + " --project-name hausverwaltung", good + " ; docker ps", good + " > docker-compose.prod.yml",
               good.replace("infra/docker-compose.yml", "infra/docker-compose.prod.yml"),
               good.replace(str(self.repo / ".env.selfhost"), str(self.worktree / ".env.selfhost")),
               good.replace(str(self.repo / "infra/docker-compose.yml"), "/tmp/infra/docker-compose.yml")]
        for command in bad:
            with self.subTest(command=command):
                self.block(command)

    def test_portable_rejects_dangerous_operations(self):
        for tail in ("down", "down -v", "down --volumes", "rm -v", "prune", "up -d", "up -d db app",
                     "run --rm app sh", "run --rm --no-deps -T migrate sh", "run --privileged migrate",
                     "run --rm --no-deps -T -v /:/host migrate", "run --rm --no-deps -T --entrypoint sh migrate",
                     "run --rm --no-deps -T bootstrap --org X --email a@b.org --password secret",
                     "exec app sh", "restart app", "stop hausverwaltung-app-1", "logs alpha"):
            with self.subTest(tail=tail):
                self.block(self.compose(tail))

    def test_portable_checks_reviewed_bytes_and_private_configuration(self):
        compose = self.repo / "infra/docker-compose.yml"
        original = compose.read_bytes()
        compose.write_bytes(original + b"\n# unreviewed\n")
        try:
            self.block(self.compose("ps"))
        finally:
            compose.write_bytes(original)
        config = self.repo / ".env.selfhost"
        for text in (self.config_text + "COMPOSE_PROJECT_NAME=hausverwaltung\n",
                     self.config_text + "VERWALINO_PORT=18080\n",
                     self.config_text.replace("18080", "8000"),
                     self.config_text.replace("verwalino:local", "arbitrary:latest")):
            config.write_text(text)
            self.block(self.compose("ps"))
        config.write_text(self.config_text)
        config.chmod(0o644)
        self.block(self.compose("ps"))
        config.chmod(0o600)
        config.unlink()
        config.symlink_to(self.worktree / ".env.selfhost")
        try:
            self.block(self.compose("ps"))
        finally:
            config.unlink()
        config.write_text(self.config_text)
        config.chmod(0o600)
        for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "VERWALINO_PORT"):
            with patch.dict(os.environ, {key: "override"}):
                self.block(self.compose("ps"))

    def test_caddy_isolated_validation(self):
        self.allow(self.caddy())
        self.allow(self.caddy(self.worktree), self.worktree)
        self.allow(self.caddy().replace(
            f"--mount type=bind,src={self.repo}/infra/Caddyfile,dst=/etc/caddy/Caddyfile,readonly",
            "-v infra/Caddyfile:/etc/caddy/Caddyfile:ro"))

    def test_caddy_rejects_missing_constraints_mounts_and_commands(self):
        good = self.caddy()
        for fragment in ("--network none ", "--read-only ", "--cap-drop ALL ", "--cap-add NET_BIND_SERVICE ",
                         "--security-opt no-new-privileges:true "):
            self.block(good.replace(fragment, ""))
        for extra in ("--privileged", "--cap-add SYS_ADMIN", "-p 18080:80", "-v /:/host:ro",
                      "-v /var/run/docker.sock:/var/run/docker.sock:ro", "--network host",
                      "--env-file .env.selfhost", "--entrypoint sh", "--pid host", "--user root"):
            with self.subTest(extra=extra):
                self.block(good.replace("caddy:2.10.2-alpine", extra + " caddy:2.10.2-alpine"))
        for a, b in ((",readonly", ""), ("infra/Caddyfile", "docker-compose.prod.yml"),
                     ("--cap-add NET_BIND_SERVICE", "--cap-add SYS_ADMIN"),
                     ("caddy validate", "sh -c id"), ("caddy:2.10.2-alpine", "arbitrary:latest"),
                     ("--network none", "--network none --network host")):
            self.block(good.replace(a, b))
        self.block(good + " && docker ps")
        caddy = self.repo / "infra/Caddyfile"
        original = caddy.read_bytes()
        caddy.write_bytes(original + b"\n")
        try:
            self.block(good)
        finally:
            caddy.write_bytes(original)

    def test_production_and_destructive_regressions(self):
        for command in ("docker stop hausverwaltung-db-1", "docker exec hausverwaltung-app-1 sh",
                        "docker volume inspect hausverwaltung_pgdata", "docker volume rm hausverwaltung_documents",
                        "docker compose -f docker-compose.prod.yml up -d", "docker volume rm anything",
                        "docker system prune -af",
                        "curl http://localhost:8000/api/health", "curl http://127.0.0.1:8000",
                        "curl http://[::1]:8000", "curl http://0.0.0.0:8000",
                        "sed -i x backend/migrations/versions/0001_test.py",
                        "git restore -- backend/migrations/versions/0001_test.py",
                        f"cp other {GUARD_HOOK}",
                        f"echo x > {GUARD_CONFIG}"):
            with self.subTest(command=command):
                self.block(command)

    def test_arbitrary_container_starts_and_docker_environment_overrides(self):
        for command in ("docker run --rm alpine sh", "docker start arbitrary",
                        "docker --context alpha run --privileged alpine sh",
                        "docker --host unix:///var/run/docker.sock run alpine sh",
                        "docker container run alpine sh", "docker container start arbitrary"):
            self.block(command)

    def test_acceptance_cleanup_removes_only_label_filtered_project(self):
        label = "com.docker.compose.project=verwalino"
        container_loop = (
            "docker container ls --all --quiet --filter 'label=%s' |\n"
            "  while IFS= read -r resource; do\n"
            "    docker container rm --force --volumes \"$resource\" || exit 1\n"
            "  done" % label)
        volume_loop = (
            "docker volume ls --quiet --filter 'label=%s' |\n"
            "  while IFS= read -r resource; do\n"
            "    docker volume rm \"$resource\" || exit 1\n"
            "  done" % label)
        network_loop = (
            "docker network ls --quiet --filter 'label=%s' |\n"
            "  while IFS= read -r resource; do\n"
            "    docker network rm \"$resource\" || exit 1\n"
            "  done" % label)
        image_loop = (
            "docker image ls --quiet --no-trunc --filter 'label=%s' |\n"
            "  sort -u |\n"
            "  while IFS= read -r resource; do\n"
            "    docker image rm \"$resource\" || exit 1\n"
            "  done" % label)
        loops = (container_loop, volume_loop, network_loop, image_loop)
        for command in loops:
            with self.subTest(command=command.splitlines()[0]):
                self.allow(command)
        self.allow("\n\n".join(loops))
        self.allow(volume_loop.replace("--filter 'label=%s'" % label,
                                       "--filter=label=%s" % label))
        self.allow(volume_loop.replace("'label=%s'" % label, "\"label=%s\"" % label))
        bypasses = [
            "docker container ls -q --filter label=%s; docker container rm -f "
            "$(docker container ls -aq); docker volume rm $(docker volume ls -q)" % label,
            "echo label=%s; docker container rm -f $(docker container ls -aq)" % label,
            "docker volume ls -q --filter label=%s && docker volume rm pgdata documents" % label,
            "docker volume rm x --filter label=%s || docker container rm -f "
            "$(docker container ls -aq)" % label,
            "docker volume rm x --filter label=%s & docker container rm -f "
            "$(docker container ls -aq)" % label,
            "docker container ls -aq --filter label=%s-review |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done" % label,
            "docker container ls -aq --filter label=%sx |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done" % label,
            "docker container ls -aq --filter label=%s_x |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done" % label,
            "docker container ls -aq --filter label=%s=x |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done" % label,
            "docker container ls -aq |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\" # label=%s\n"
            "done" % label,
            "docker container ls -aq --filter label!=%s |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done\n"
            "docker container ls -aq --filter label=%s" % (label, label),
            "docker container ls -aq --filter label=%s |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done < /tmp/allids" % label,
            "docker container ls -aq --filter label=%s | cat - /tmp/ids |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done" % label,
            "docker volume ls -q --filter label=%s\n"
            "docker volume rm infra_pgdata" % label,
            "docker container ls --all --quiet --filter label=%s |\n"
            "  while IFS= read -r resource; do\n"
            "    docker container rm --force --volumes infra_postgres_1\n"
            "  done" % label,
            "docker volume ls -q --filter label=%s && docker volume rm infra_pgdata alpha_pgdata" % label,
            "docker network ls -q --filter label=%s; docker network rm traefik" % label,
            "docker image ls -q --filter label=%s; docker image rm -f postgres:17" % label,
            container_loop + "\n"
            "docker container ls -aq |\n"
            "while IFS= read -r resource; do\n"
            "docker container rm -f \"$resource\"\n"
            "done",
            "docker volume rm --filter label=%s verwalino_pgdata" % label,
            "docker volume rm verwalino_pgdata",
            "docker volume rm hausverwaltung_pgdata --filter label=%s" % label,
            "docker network rm alpha --filter label=%s" % label,
            "docker container rm --force --volumes infra-app-1 --filter label=%s" % label,
            "docker image ls --quiet --filter 'label=%s' | xargs -n1 docker image rm" % label,
            "DOCKER_HOST=ssh://alpha docker volume rm \"$resource\" --filter label=%s" % label,
            "docker system prune -af --filter label=%s" % label,
            "docker volume prune --filter label=%s" % label,
            "docker compose --project-name verwalino down -v --filter label=%s" % label,
        ]
        for command in bypasses:
            with self.subTest(command=command.splitlines()[0]):
                self.block(command)

    def test_existing_test_database_and_unrelated_commands(self):
        self.allow("docker compose -f infra/docker-compose.declaration-test.yml up -d")
        self.block("docker compose -f infra/docker-compose.declaration-test.yml down -v")
        self.allow("docker ps")
        self.allow("curl http://127.0.0.1:18000/api/health")
        self.allow("python3 scripts/test-hv-guard.py")

    def test_test_database_rejects_trailing_global_and_volume_overrides(self):
        for tail in ("up -d -f /tmp/other.yml", "up -d --file=/tmp/other.yml", "up -d -p alpha",
                     "up -d -palpha", "up -d --project-directory=/tmp", "up -d --env-file=/tmp/.env",
                     "up -d --profile evil", "down --volumes=true", "down -vt0"):
            self.block("docker compose -f infra/docker-compose.declaration-test.yml " + tail)

    def test_edit_migration_and_self_protection_via_hook_payload(self):
        for tool in ("edit", "write", "apply_patch"):
            for root in (self.repo, self.worktree):
                for path in (str(root / "backend/migrations/versions/0001_test.py"),
                             GUARD_HOOK, GUARD_CONFIG):
                    with self.subTest(tool=tool, root=root.name, path=path):
                        payload = {"cwd": str(root), "tool_name": tool, "tool_input": {"path": path}}
                        out = io.StringIO()
                        with patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out):
                            with self.assertRaises(SystemExit):
                                guard.main()
                        self.assertEqual(json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_unrelated_workspaces_stay_untouched(self):
        payload = {"cwd": self.temp.name, "tool_name": "run_command",
                   "tool_input": {"command": "docker stop hausverwaltung-app-1"}}
        out = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out):
            guard.main()
        self.assertEqual(out.getvalue(), "")


class HookProtocolTests(unittest.TestCase):
    def test_real_hook_process_and_json_protocol(self):
        interpreter = "/usr/local/bin/python3" if Path("/usr/local/bin/python3").exists() else sys.executable
        cases = [
            (SOURCE, "run_command", {"command": "git diff -- docker-compose.prod.yml"}, "allow"),
            (SOURCE, "run_command", {"command": "git add -- infra/docker-compose.yml"}, "allow"),
            (SOURCE, "run_command", {"command": "git status --short"}, "allow"),
            (SOURCE, "run_command", {"command": "docker stop hausverwaltung-db-1"}, "deny"),
            (SOURCE, "run_command", {"command": "docker volume rm hausverwaltung_documents"}, "deny"),
            (SOURCE, "run_command", {"command": "curl http://localhost:8000/api/health"}, "deny"),
            (SOURCE, "write", {"path": GUARD_HOOK}, "deny"),
            (SOURCE, "edit", {"path": GUARD_CONFIG}, "deny"),
            (SOURCE, "edit", {"path": str(SOURCE / "backend/migrations/versions/0001_core_tables.py")}, "deny"),
            (PORTABLE, "run_command", {"command": "git diff -- infra/docker-compose.yml"}, "allow"),
            (Path(tempfile.gettempdir()), "run_command", {"command": "docker stop hausverwaltung-app-1"}, "allow"),
        ]
        env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "DOCKER_", "COMPOSE_"))}
        for cwd, tool, args, expected in cases:
            with self.subTest(cwd=cwd.name, tool=tool, args=args):
                result = REAL_RUN([interpreter, "-I", "-B", str(Path(options.guard).resolve())],
                                  input=json.dumps({"cwd": str(cwd), "tool_name": tool, "tool_input": args}),
                                  capture_output=True, text=True, check=True, env=env, timeout=15)
                self.assertEqual(result.stderr, "")
                decision = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] if result.stdout else "allow"
                self.assertEqual(decision, expected, result.stdout)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *remaining])
