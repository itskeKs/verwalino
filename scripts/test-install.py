"""Release installer contracts: stdlib only, fake downloads/Docker, no network."""

import ast
import hashlib
import errno
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest

from installer_test_process import RELEASE_ASSETS as ASSETS, install_interrupt_handlers, output_guard_violations, run, unittest_main

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
RELEASE_TARGET = next(ast.literal_eval(node.value) for node in ast.parse(
    (ROOT / "backend/app/deployment.py").read_text()).body
    if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "TARGET"
                                            for target in node.targets))
TAG = "v1.2.3"
DIGEST = "sha256:" + "a" * 64
IMAGE = "ghcr.io/itskeks/verwalino@" + DIGEST
ANNOUNCEMENT = (
    "Der Installer richtet Verwalino ein, prüft die Installation und startet Verwalino.\n"
    "Wenn die Ausgabe unten „bash scripts/self-host.sh start“ empfiehlt, führt der Installer diesen Befehl "
    "nach erfolgreichen Prüfungen für Sie aus. Schlägt eine Prüfung fehl, bricht der Installer mit einer Fehlermeldung ab."
)
START_NOTICE = "Verwalino wird jetzt gestartet. Das kann einige Minuten dauern."
DOCTOR_SUMMARY = "Zusammenfassung: 1 OK, 0 WARN, 0 FEHLER."
with socket.socket() as port_probe:
    port_probe.bind(("127.0.0.1", 0))
    TEST_PORT = str(port_probe.getsockname()[1])

FAKE_TOOL = r'''
import json, os, pathlib, shutil, sys
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["INSTALL_TEST_LOG"], "a") as log:
    log.write(json.dumps([name, args]) + "\n")
if name in ("curl", "wget"):
    if os.environ.get("NO_NETWORK"):
        sys.exit("Unexpected download")
    url = args[-1]
    if url == "https://api.github.com/repos/itskeKs/verwalino/releases/latest":
        content = os.environ.get("LATEST_JSON", '{"tag_name": "v1.2.3", "prerelease": false}')
        output = args[args.index("-o") + 1] if "-o" in args else (args[args.index("-O") + 1] if "-O" in args else None)
        if output:
            pathlib.Path(output).write_text(content)
        else:
            print(content)
    elif url.startswith("https://github.com/itskeKs/verwalino/releases/download/v1.2.3/"):
        output = args[args.index("-o") + 1] if "-o" in args else args[args.index("-O") + 1]
        source = pathlib.Path(os.environ["INSTALL_TEST_BUNDLE"]) / url.rsplit("/", 1)[1]
        shutil.copyfile(source, output)
    else:
        sys.exit("Unexpected URL: " + url)
elif name == "docker":
    if args == ["compose", "version", "--short"]:
        print(os.environ.get("COMPOSE_VERSION", "2.24.0"))
    elif args == ["info"]:
        sys.exit(int(os.environ.get("DAEMON_FAIL", "0")))
    elif args == ["info", "-f", "{{.ServerVersion}}"]:
        print(os.environ.get("DOCKER_VERSION", "27.0.0"))
    elif args and args[0] == "run" and args[-2:] == ["-c", "from app.deployment import TARGET; print(TARGET)"]:
        print(os.environ["INSTALL_TEST_RELEASE_TARGET"])
    elif "psql" in args:
        if any("SELECT count(*)" in arg for arg in args):
            print("0")
        else:
            sys.stdin.read()
            print("t")
elif name == "cosign":
    if os.environ.get("NO_NETWORK") and "--trusted-root" not in args:
        sys.exit("Cosign could fetch service keys without a local trusted root")
    sys.exit(int(os.environ.get("COSIGN_FAIL", "0")))
elif name == "self-host.sh":
    if args == ["help"]:
        print("init start" + (" doctor" if os.environ.get("HAS_DOCTOR") else ""))
        sys.exit(int(os.environ.get("HELP_FAIL", "0")))
    elif args == ["doctor"]:
        if os.environ.get("DOCTOR_REQUIRES_CONFIG") and not pathlib.Path(os.environ["VERWALINO_CONFIG"]).exists():
            sys.exit(1)
        status = int(os.environ.get("DOCTOR_FAIL", "0"))
        if status == 0:
            print("Zusammenfassung: 1 OK, 0 WARN, 0 FEHLER.")
        sys.exit(status)
    elif args and args[0] == "init":
        config = pathlib.Path(os.environ["VERWALINO_CONFIG"])
        if not config.exists():
            config.write_text("VERWALINO_IMAGE=" + args[args.index("--image") + 1] + "\n")
            config.chmod(0o600)
        print("Nächster Schritt: bash scripts/self-host.sh start")
        sys.exit(int(os.environ.get("INIT_FAIL", "0")))
    elif args == ["start"]:
        print(f"Einrichtung im Browser: http://127.0.0.1:{os.environ['INSTALL_TEST_PORT']}/setup\nSetup token: test-terminal-token")
        sys.exit(int(os.environ.get("START_FAIL", "0")))
    else:
        sys.exit("Unexpected self-host arguments")
'''


class InstallTests(unittest.TestCase):
    def test_installer_output_uses_german(self):
        # The bootstrap help is outside this translation pass.
        offenders = output_guard_violations(
            SCRIPT, ROOT / "scripts/install-output-approved.txt", excluded_functions={"usage"},
        )
        self.assertFalse(offenders, "\n".join(offenders))

    def test_language_guard_reports_unapproved_output(self):
        samples = (
            r'''printf 'App ready: %s\n' "$url"''',
            r'''printf 'Browser setup: %s/setup\n' "$url"''',
            r"printf 'CLI alternative: bash scripts/self-host.sh admin\n'",
            "fail 'Wrong image digest.'",
            'fail "Port $X busy; pick another."',
            "for f in a b; do echo 'The file is missing.'; done",
            "while true; do fail 'The file is missing.'; done",
            r"if printf 'The file is missing.\n'; then :; fi",
            r"command printf 'The file is missing.\n'",
            r'''printf '%s\n' "Das Verzeichnis''',
            'The file is missing."',
        )
        script = self.base / "guard-samples.sh"
        script.write_text("samples() {\n" + "".join(f"    {sample}\n" for sample in samples) + "}\n")
        approved = self.base / "guard-approved.txt"
        approved.write_text("")
        offenders = output_guard_violations(script, approved, excluded_functions=set())
        for number, sample in enumerate(samples, 2):
            with self.subTest(sample=sample):
                self.assertIn(f"{script.name}:{number}: {sample}", offenders)

    def test_language_guard_reports_every_output_shape(self):
        # Each shape pairs unapproved English copy with approved German copy.
        shapes = (
            ("fail '{}'", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("echo '{}'", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("printf '{}\\n' >&2", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("doctor_report WARN Proxy '{}'", "The proxy is missing.", "Der Proxy fehlt."),
            ("read -r -p '{}' value", "Enter the password: ", "Passwort eingeben: "),
            (">&2 printf '{}\\n'", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("read -rsp '{}' secret", "Enter the password: ", "Passwort eingeben: "),
            ("fail '{}'", "Docker daemon unreachable.", "Der Docker-Daemon ist nicht erreichbar."),
            ("printf '{}\\n' >&2", "No space left on device.", "Kein Speicherplatz mehr auf dem Gerät."),
            ("fail '{}'", "The file was not found.",
             "Die Option fehlt, weil der Docker-Daemon in der Datei war und man es so will."),
            ("cat >&2 <<'MSG'\n{}\nMSG", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("cat <<EOF\n{}\nEOF", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("cat <<'HELP'\n{}\nHELP", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("printf '%s\\n' \\\n    '{}'", "The directory is missing.", "Das Verzeichnis fehlt."),
            ("printf 'Verwalino\n{}\\n'", "The directory is missing.", "Das Verzeichnis fehlt."),
        )
        lines, expected = [], []
        approved_lines = ["printf '%s\\n' \\", "printf 'Verwalino"]
        for function, english in (("english_samples", True), ("german_samples", False), ("excluded_samples", True)):
            lines.append(f"{function}() {{")
            for template, english_message, german_message in shapes:
                message = english_message if english else german_message
                for line in template.format(message).splitlines():
                    lines.append(line)
                    if message in line:
                        if function == "english_samples":
                            expected.append(f"guard-samples.sh:{len(lines)}: {line.strip()}")
                        elif function == "german_samples":
                            approved_lines.append(line.strip())
            lines.append("}")
        # Arithmetic shifts and here-strings are no heredocs: the English line after them is not output.
        lines += ["no_heredocs() {", "    number=$(( (number << 8) + 1 ))", '    IFS=. read -r -a parts <<< "$1"',
                  "    compose_call 'The directory is missing.'", "}"]
        script = self.base / "guard-samples.sh"
        script.write_text("\n".join(lines) + "\n")
        approved = self.base / "guard-approved.txt"
        approved.write_text("\n".join(approved_lines) + "\n")
        offenders = output_guard_violations(script, approved, excluded_functions={"excluded_samples"})
        self.assertEqual(offenders, expected)

    def test_language_guard_reports_stale_approvals_and_exclusions(self):
        sample = "fail 'Das Verzeichnis fehlt.'"
        script = self.base / "guard-samples.sh"
        script.write_text(f"excluded_samples() {{\n    {sample}\n}}\n")
        approved = self.base / "guard-approved.txt"
        approved.write_text(f"{sample}\n")
        offenders = output_guard_violations(
            script, approved, excluded_functions={"excluded_samples", "missing_samples"},
        )
        self.assertEqual(offenders, [
            f"{approved.name}:1: Stale approval: {sample}",
            f"{script.name}: Excluded function not found: missing_samples",
        ])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.binary = self.base / "bin"
        self.binary.mkdir()
        # An isolated PATH prevents accidental use of real network/Docker/cosign tools.
        for name in ("awk", "bash", "cat", "chmod", "cp", "df", "dirname", "grep", "ln", "mkdir",
                     "mktemp", "mv", "openssl", "rm", "rmdir", "sed", "shasum", "stat"):
            target = shutil.which(name)
            self.assertIsNotNone(target, name)
            (self.binary / name).symlink_to(target)
        for name in ("docker", "curl", "wget", "cosign"):
            tool = self.binary / name
            tool.write_text(f"#!{sys.executable}\n" + FAKE_TOOL)
            tool.chmod(0o755)
        self.bundle = self.base / "bundle"
        self.bundle.mkdir()
        for asset in ASSETS:
            (self.bundle / asset).write_text("release content\n")
        # The helper remains a Bash entry point while its observable calls use the shim.
        (self.bundle / "self-host.sh").write_text('exec "$INSTALL_TEST_PYTHON" "$INSTALL_TEST_HELPER" "$@"\n')
        self.helper = self.base / "self-host.sh"
        self.helper.write_text(FAKE_TOOL)
        (self.bundle / "IMAGE_DIGEST").write_text(DIGEST + "\n")
        (self.bundle / "SHA256SUMS.sigstore.json").write_text("test signature bundle\n")
        # Operator-supplied trust material, independent of the release assets.
        (self.bundle / "trusted_root.json").write_text("test trusted root\n")
        self.checksums()
        self.dest = self.base / "installation with spaces"
        self.log = self.base / "calls.jsonl"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("VERWALINO_", "INSTALL_TEST_"))}
        self.env.update(PATH=str(self.binary), INSTALL_TEST_BUNDLE=str(self.bundle),
                        INSTALL_TEST_LOG=str(self.log), INSTALL_TEST_PYTHON=sys.executable,
                        INSTALL_TEST_HELPER=str(self.helper), INSTALL_TEST_PORT=TEST_PORT,
                        INSTALL_TEST_RELEASE_TARGET=RELEASE_TARGET)

    def checksums(self):
        (self.bundle / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((self.bundle / asset).read_bytes()).hexdigest()}  {asset}\n"
            for asset in ASSETS))

    def run_install(self, *args, offline=True, version=TAG, piped=False):
        options = ["--dir", str(self.dest)]
        if version is not None:
            options += ["--version", version]
        if offline:
            options += ["--offline-bundle", str(self.bundle)]
        if not (self.dest / ".env.selfhost").exists() and "--port" not in args:
            options += ["--port", TEST_PORT]
        command = ["/bin/bash", "-s", "--"] if piped else ["/bin/bash", str(SCRIPT)]
        return run(command + options + list(args), env=self.env, cwd=self.base,
                              input=SCRIPT.read_text() if piped and SCRIPT.exists() else None,
                              text=True, capture_output=True, timeout=15, check=False)

    def calls(self, name):
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [args for tool, args in map(json.loads, lines) if tool == name]

    def assert_aborted(self, result, message):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stderr.startswith("Installation fehlgeschlagen: "), result.stderr)
        self.assertIn(message.lower(), result.stderr.lower())
        self.assertEqual(self.calls("self-host.sh"), [])

    def test_offline_install_passes_exact_init_and_start_arguments_without_network(self):
        self.env["NO_NETWORK"] = "1"
        result = self.run_install("--port", TEST_PORT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["start"]])
        self.assertEqual(self.calls("docker"), [["compose", "version", "--short"], ["info"]])
        self.assertIn("/setup", result.stdout)
        self.assertIn("test-terminal-token", result.stdout)
        for path in self.dest.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"test-terminal-token", path.read_bytes())
        for asset, target in ASSETS.items():
            self.assertEqual((self.dest / target).read_bytes(), (self.bundle / asset).read_bytes())

    def test_every_payload_checksum_mismatch_aborts_before_helper_execution(self):
        for asset in ASSETS:
            with self.subTest(asset=asset):
                original = (self.bundle / asset).read_bytes()
                (self.bundle / asset).write_bytes(original + b"tampered")
                self.assert_aborted(self.run_install(), "Prüfsumme")
                (self.bundle / asset).write_bytes(original)

    def test_missing_or_duplicate_checksum_entries_and_paths_fail_closed(self):
        original = (self.bundle / "SHA256SUMS").read_text()
        for content in ("", "\n".join(original.splitlines()[1:]) + "\n",
                        original + original.splitlines()[0] + "\n",
                        original.replace("  install.sh", "  ../install.sh")):
            with self.subTest(content=content[:80]):
                (self.bundle / "SHA256SUMS").write_text(content)
                self.assert_aborted(self.run_install(), "Prüfsummen")

    def test_missing_prerequisites_have_clear_messages(self):
        for names, message in ((("docker",), "docker"), (("openssl",), "openssl"),
                               (("curl", "wget"), "curl oder wget"), (("shasum",), "sha256sum oder shasum")):
            with self.subTest(names=names):
                for name in names:
                    (self.binary / name).rename(self.base / name)
                self.assert_aborted(self.run_install(), message)
                for name in names:
                    (self.base / name).rename(self.binary / name)

    def test_old_compose_and_unreachable_daemon_fail_before_download(self):
        for version in ("1.29.2", "2.23.3", "unknown"):
            self.env["COMPOSE_VERSION"] = version
            self.assert_aborted(self.run_install(offline=False), "compose")
        self.env["COMPOSE_VERSION"] = "v2.24.1"
        self.env["DAEMON_FAIL"] = "1"
        self.assert_aborted(self.run_install(offline=False), "daemon")
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])

    def test_compose_2_24_and_every_later_major_version_is_accepted(self):
        # 2.024.0: a leading zero is decimal 24, not octal 20.
        for number, version in enumerate(("2.24.0", "2.40.0", "2.024.0", "3.0.0", "5.8.0", "v5.8.0", "5.8")):
            with self.subTest(version=version):
                self.env["COMPOSE_VERSION"] = version
                self.dest = self.base / f"installation-{number}"
                result = self.run_install()
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_compose_below_2_24_is_refused_with_the_minimum_named(self):
        for version in ("2.23.0", "1.29.2", "2.09.0"):
            with self.subTest(version=version):
                self.env["COMPOSE_VERSION"] = version
                self.assert_aborted(self.run_install(offline=False), "2.24")
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])

    def test_latest_api_tag_selects_release_assets_when_piped_to_bash(self):
        self.env["LATEST_JSON"] = '{\n "tag_name" : "v1.2.3",\n "prerelease": false\n}'
        result = self.run_install(offline=False, version=None, piped=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        urls = [args[-1] for args in self.calls("curl")]
        self.assertEqual(urls[0], "https://api.github.com/repos/itskeKs/verwalino/releases/latest")
        self.assertEqual(set(urls[1:]), {
            f"https://github.com/itskeKs/verwalino/releases/download/{TAG}/{asset}"
            for asset in (*ASSETS, "SHA256SUMS", "SHA256SUMS.sigstore.json")})

    def test_prerelease_and_invalid_tags_are_refused(self):
        for tag in ("v1.2.3-rc1", "1.2.3", "v01.2.3", "v1.2", "v1.2.3/evil"):
            with self.subTest(tag=tag):
                self.assert_aborted(self.run_install(version=tag), "stabile Version")
        for payload in ('{"tag_name":"v1.2.3-rc1"}', '{"tag_name":"v1.2.3","prerelease":true}', '{}'):
            self.env["LATEST_JSON"] = payload
            self.assert_aborted(self.run_install(offline=False, version=None), "stabile")

    def test_signature_identity_and_issuer_are_pinned_to_selected_release(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        args, = self.calls("cosign")
        self.assertEqual(args[0], "verify-blob")
        self.assertEqual(args[args.index("--certificate-identity") + 1],
                         f"https://github.com/itskeKs/verwalino/.github/workflows/release-image.yaml@refs/tags/{TAG}")
        self.assertEqual(args[args.index("--certificate-oidc-issuer") + 1],
                         "https://token.actions.githubusercontent.com")
        self.assertIn("--bundle", args)

    def test_signature_failure_aborts_and_absent_cosign_prints_manual_command(self):
        self.env["COSIGN_FAIL"] = "1"
        self.assert_aborted(self.run_install(), "Signatur")
        (self.binary / "cosign").unlink()
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("cosign verify-blob", "--bundle", "--certificate-identity", TAG,
                     "https://token.actions.githubusercontent.com"):
            self.assertIn(text, result.stdout)
        for notice in ("Cosign ist nicht installiert. Die Signatur der Prüfsummendatei wurde nicht überprüft.",
                       "Die Signaturprüfung ist optional. Die Installation wird fortgesetzt.",
                       "Wenn Sie die Signatur prüfen möchten, installieren Sie Cosign und führen Sie den folgenden Befehl aus.",
                       "Bei einem heruntergeladenen Paket können Sie das vor der Ausführung tun."):
            with self.subTest(notice=notice):
                self.assertIn(notice, result.stdout)
        for old in ("Cosign is not installed; checksum signature has NOT been verified.",
                    "Install cosign, then verify (or verify a downloaded bundle before running it):"):
            with self.subTest(old=old):
                self.assertNotIn(old, result.stdout + result.stderr)

    def test_existing_configuration_is_refused_before_any_download(self):
        self.dest.mkdir()
        config = self.dest / ".env.selfhost"
        config.write_text("preserve these bytes\n")
        self.assert_aborted(self.run_install(offline=False), "Die Konfiguration ist bereits vorhanden. Verwenden Sie --force")
        self.assertEqual(config.read_text(), "preserve these bytes\n")
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])

    def test_nonempty_directory_requires_force_before_replacing_files(self):
        helper = self.dest / "scripts/self-host.sh"
        helper.parent.mkdir(parents=True)
        helper.write_text("preserve this helper\n")
        self.assert_aborted(self.run_install(offline=False), "nicht leer")
        self.assertEqual(helper.read_text(), "preserve this helper\n")
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])
        result = self.run_install("--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(helper.read_bytes(), (self.bundle / "self-host.sh").read_bytes())
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["start"]])

    def test_force_retries_the_same_image_without_overwriting_configuration(self):
        self.dest.mkdir()
        config = self.dest / ".env.selfhost"
        before = f"# preserved private configuration\nVERWALINO_IMAGE={IMAGE}\n"
        config.write_text(before)
        result = self.run_install("--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.read_text(), before)
        self.assertEqual(self.calls("self-host.sh"), [["init"], ["help"], ["start"]])

    def test_force_refuses_image_changes_and_reconfiguration(self):
        self.dest.mkdir()
        config = self.dest / ".env.selfhost"
        config.write_text("VERWALINO_IMAGE=ghcr.io/itskeks/verwalino@sha256:" + "b" * 64 + "\n")
        self.assert_aborted(self.run_install("--force"), "image")
        config.write_text("VERWALINO_IMAGE=" + IMAGE + "\n")
        self.assert_aborted(self.run_install("--force", "--https", "example.org"), "Konfiguration einer vorhandenen Installation nicht ändern")

    def test_https_and_port_are_passed_as_separate_arguments(self):
        result = self.run_install("--https", "verwaltung.example.org", "--port", TEST_PORT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["init", "--image", IMAGE, "--https", "verwaltung.example.org", "--port", TEST_PORT],
                      self.calls("self-host.sh"))

    def test_proxy_and_port_are_passed_as_separate_arguments(self):
        result = self.run_install("--proxy", "verwaltung.example.org", "--port", TEST_PORT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--proxy", "verwaltung.example.org", "--port", TEST_PORT], ["help"], ["start"],
        ])

    def test_proxy_and_https_conflict_before_download_or_configuration(self):
        result = self.run_install("--proxy", "verwaltung.example.org", "--https", "verwaltung.example.org", offline=False)
        self.assert_aborted(result, "--https und --proxy")
        self.assertFalse(self.calls("curl") + self.calls("wget") + self.calls("docker"))
        self.assertFalse(self.dest.exists())

    def test_force_refuses_changing_existing_configuration_to_proxy(self):
        self.dest.mkdir()
        config = self.dest / ".env.selfhost"
        original = f"VERWALINO_MODE=local\nVERWALINO_IMAGE={IMAGE}\n"
        config.write_text(original)
        self.assert_aborted(self.run_install("--force", "--proxy", "verwaltung.example.org"),
                            "Konfiguration einer vorhandenen Installation nicht ändern")
        self.assertEqual(config.read_text(), original)

    def test_doctor_runs_after_init_creates_configuration_and_before_start(self):
        self.env.update(HAS_DOCTOR="1", DOCTOR_REQUIRES_CONFIG="1")
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["doctor"], ["start"]])

    def test_doctor_failure_stops_start(self):
        self.env.update(HAS_DOCTOR="1", DOCTOR_FAIL="1")
        result = self.run_install()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Die Prüfung mit „doctor“ ist fehlgeschlagen.", result.stderr)
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["doctor"]])

    def test_doctor_failure_still_stops_start_when_help_exits_nonzero(self):
        self.env.update(HAS_DOCTOR="1", HELP_FAIL="1", DOCTOR_FAIL="1")
        result = self.run_install()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Die Prüfung mit „doctor“ ist fehlgeschlagen.", result.stderr)
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["doctor"]])

    def test_piped_install_reaches_start_when_doctor_and_init_read_stdin(self):
        self.env["HAS_DOCTOR"] = "1"
        (self.bundle / "self-host.sh").write_text(
            'if [[ "$1" = doctor || "$1" = init ]]; then cat >/dev/null; fi\n'
            'exec "$INSTALL_TEST_PYTHON" "$INSTALL_TEST_HELPER" "$@"\n')
        self.checksums()
        result = self.run_install(piped=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("self-host.sh"), [
            ["init", "--image", IMAGE, "--port", TEST_PORT], ["help"], ["doctor"], ["start"]])

    def quoted(self, path):
        """The path as Bash's printf %q renders it: what the installer prints for a command to paste."""
        return run(["/bin/bash", "-c", 'printf %q "$1"', "quote", str(path)],
                   text=True, capture_output=True, check=True).stdout

    def test_installer_announces_automatic_start_once_before_init_and_start(self):
        for args in ((), ("--force",)):
            with self.subTest(args=args):
                result = self.run_install(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count(ANNOUNCEMENT), 1, result.stdout)
                position = result.stdout.index(ANNOUNCEMENT)
                self.assertLess(position, result.stdout.index("Nächster Schritt: bash scripts/self-host.sh start"))
                self.assertLess(position, result.stdout.index("Einrichtung im Browser:"))
                self.assertNotIn("starts Verwalino itself now", result.stdout)

    def test_announcement_precedes_init_even_when_doctor_stops_the_installation_before_start(self):
        self.env.update(HAS_DOCTOR="1", DOCTOR_FAIL="1")
        result = self.run_install()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count(ANNOUNCEMENT), 1, result.stdout)
        self.assertLess(result.stdout.index(ANNOUNCEMENT), result.stdout.index("Nächster Schritt: bash scripts/self-host.sh start"))
        self.assertNotIn("starts Verwalino itself", result.stdout + result.stderr)
        self.assertNotIn("You have nothing to run", result.stdout)
        self.assertNotIn("Installation abgeschlossen", result.stdout)
        self.assertNotIn(START_NOTICE, result.stdout)

    def test_installer_prints_start_notice_after_checks_and_before_start_with_or_without_doctor(self):
        for has_doctor in (True, False):
            with self.subTest(has_doctor=has_doctor):
                self.dest = self.base / f"installation-{has_doctor}"
                if has_doctor:
                    self.env["HAS_DOCTOR"] = "1"
                else:
                    self.env.pop("HAS_DOCTOR")
                result = self.run_install()
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(lines.count(START_NOTICE), 1)
                start = next(index for index, line in enumerate(lines) if line.startswith("Einrichtung im Browser:"))
                self.assertEqual(lines[start - 1], START_NOTICE)
                if has_doctor:
                    self.assertEqual(lines[start - 2], DOCTOR_SUMMARY)

    def test_closing_lines_name_the_directory_and_the_commands_to_check_the_installation(self):
        for number, has_doctor in enumerate((True, False)):
            with self.subTest(has_doctor=has_doctor):
                self.dest = self.base / f"installation {number} with 'quotes' and spaces"
                self.env.pop("HAS_DOCTOR", None)
                if has_doctor:
                    self.env["HAS_DOCTOR"] = "1"
                result = self.run_install()
                self.assertEqual(result.returncode, 0, result.stderr)
                closing = result.stdout.split("Setup token: test-terminal-token", 1)[1]
                self.assertIn(f"\n  cd {self.quoted(self.dest)}\n", closing)
                self.assertIn("\n  bash scripts/self-host.sh status\n", closing)
                self.assertEqual("bash scripts/self-host.sh doctor" in closing, has_doctor, closing)
                # The setup token goes to the terminal only; the closing lines add nothing to it.
                self.assertNotIn("test-terminal-token", closing)

    def test_closing_lines_show_the_clean_absolute_directory_for_a_relative_dir_option(self):
        result = run(["/bin/bash", str(SCRIPT), "--dir", "./relative-install", "--version", TAG,
                      "--offline-bundle", str(self.bundle), "--port", TEST_PORT],
                     env=self.env, cwd=self.base, text=True, capture_output=True, timeout=15, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("  cd "))
        self.assertTrue(line.startswith("  cd /") and line.endswith("/relative-install"), line)
        self.assertNotIn("/./", line)

    def test_no_closing_lines_when_start_fails(self):
        self.env["START_FAIL"] = "1"
        result = self.run_install()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Verwalino konnte nicht gestartet werden.", result.stderr)
        self.assertNotIn("self-host.sh status", result.stdout + result.stderr)
        self.assertNotIn("\n  cd ", result.stdout)

    def test_truncated_piped_script_does_not_create_installation_files(self):
        script = SCRIPT.read_text().split('stage=$(mktemp', 1)[0]
        run(["/bin/bash", "-s", "--", "--dir", str(self.dest), "--version", TAG],
                       env=self.env, cwd=self.base, input=script, text=True,
                       capture_output=True, timeout=15, check=False)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.log.exists())

    def test_release_workflow_pins_both_cosign_installers_to_existing_tag(self):
        workflow = (ROOT / ".github/workflows/release-image.yaml").read_text()
        refs = [line.strip() for line in workflow.splitlines()
                if "uses: sigstore/cosign-installer@" in line]
        self.assertEqual(refs, ["uses: sigstore/cosign-installer@v4.1.2"] * 2)

    def test_wget_and_sha256sum_fallbacks_work_without_curl_or_shasum(self):
        (self.binary / "curl").unlink()
        (self.binary / "shasum").rename(self.binary / "real-shasum")
        wrapper = self.binary / "sha256sum"
        wrapper.write_text('#!/bin/bash\nexec "' + str(self.binary / "real-shasum") + '" -a 256 "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_install(offline=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.calls("wget"))

    def test_invalid_image_digest_is_never_used_as_shell_code(self):
        (self.bundle / "IMAGE_DIGEST").write_text("sha256:$(touch outside)\n")
        self.checksums()
        self.assert_aborted(self.run_install(), "digest")
        self.assertFalse((self.base / "outside").exists())

    def test_destination_symlinks_cannot_write_outside_install_directory(self):
        self.dest.mkdir()
        outside = self.base / "outside"
        outside.mkdir()
        (self.dest / "infra").symlink_to(outside, target_is_directory=True)
        self.assert_aborted(self.run_install(), "symbolischer Link")
        self.assertEqual(list(outside.iterdir()), [])

    def test_caller_config_override_cannot_write_outside_install_directory(self):
        outside = self.base / ".env.outside"
        self.env["VERWALINO_CONFIG"] = str(outside)
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(outside.exists())
        self.assertTrue((self.dest / ".env.selfhost").exists())

    def test_init_and_start_failures_propagate(self):
        for failure in ("INIT_FAIL", "START_FAIL"):
            with self.subTest(failure=failure):
                self.env[failure] = "1"
                result = self.run_install("--force")
                self.assertEqual(result.returncode, 1)
                self.env.pop(failure)

    def test_offline_bundle_requires_explicit_version(self):
        self.assert_aborted(self.run_install(version=None), "--version")
        self.assertEqual(self.calls("curl") + self.calls("wget"), [])

    def test_offline_cosign_requires_local_trust_material_without_network(self):
        self.env["NO_NETWORK"] = "1"
        (self.bundle / "trusted_root.json").unlink()
        self.assert_aborted(self.run_install(), "trusted_root.json")
        self.assertEqual(self.calls("cosign"), [])

    def test_real_helper_uses_only_shipped_files_and_streams_setup_token(self):
        (self.bundle / "self-host.sh").write_bytes((ROOT / "scripts/self-host.sh").read_bytes())
        (self.bundle / "docker-compose.yml").write_bytes((ROOT / "infra/docker-compose.yml").read_bytes())
        (self.bundle / "prod-init.sh").write_bytes((ROOT / "infra/db/prod-init.sh").read_bytes())
        self.checksums()
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in (
            f"Verwalino {TAG} wird in {self.dest} installiert.",
            f"Alle {len(ASSETS)} Prüfsummen der Release-Dateien wurden überprüft.",
            ANNOUNCEMENT,
            f"Einrichtung im Browser: http://127.0.0.1:{TEST_PORT}/setup",
            "Installation abgeschlossen. Mit diesen Befehlen können Sie die Installation später prüfen.",
        ):
            with self.subTest(text=text):
                self.assertIn(text, result.stdout)
        for old in (
            "Installing Verwalino", "release payload checksums verified.",
            "The installer will configure, check and start Verwalino.",
            'If the output below tells you to run "bash scripts/self-host.sh start"',
            "you do not need to: the installer runs it itself once its checks pass.",
            "If a check fails, it stops and says so.", "Installation complete.", "To check it later, run:",
        ):
            with self.subTest(old=old):
                self.assertNotIn(old, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"(?m)^Setup token: [a-f0-9]{64}$")
        token = result.stdout.split("Setup token: ")[1].splitlines()[0]
        self.assertEqual(len(token), 64)
        for path in self.dest.rglob("*"):
            if path.is_file():
                self.assertNotIn(token.encode(), path.read_bytes())
        self.assertTrue(os.access(self.dest / "infra/db/prod-init.sh", os.X_OK))
        # The image target is read without privileges, network, ports or mounts.
        probes = [args for args in self.calls("docker") if args[0] == "run"]
        self.assertTrue(probes)
        self.assertTrue(all(args == [
            "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
            "--user", "10001:10001", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--entrypoint", "python", IMAGE, "-c", "from app.deployment import TARGET; print(TARGET)"
        ] for args in probes))
        # The proxy subnet check reads Docker's networks, which no Compose project owns: only listing and inspecting.
        networks = [args for args in self.calls("docker") if args[0] == "network"]
        self.assertTrue(networks)
        self.assertTrue(all(args[:3] in (["network", "ls", "-q"], ["network", "inspect", "--format"]) for args in networks))
        volumes = [args for args in self.calls("docker") if args[0] == "volume"]
        self.assertEqual(volumes, [
            ["volume", "ls", "--quiet", "--filter", "label=com.docker.compose.project=verwalino",
             "--filter", f"label=com.docker.compose.volume={kind}"]
            for kind in ("pgdata", "documents")
        ])
        # Remaining operations use only the installer project and shipped manifest.
        calls = [args for args in self.calls("docker")[2:]
                 if args[0] not in ("info", "run", "network", "volume")
                 and args != ["compose", "version", "--short"]]
        self.assertTrue(calls)
        for args in calls:
            self.assertEqual(args[args.index("--project-name") + 1], "verwalino")
            self.assertEqual(args[args.index("-f") + 1], str(self.dest / "infra/docker-compose.yml"))
        compose = (self.dest / "infra/docker-compose.yml").read_text()
        self.assertIn("./db/prod-init.sh:", compose)
        self.assertIn(["pull", "app"], [args[-2:] for args in calls])
        self.assertTrue(any(args[-7:] == ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "declaration-worker"]
                            for args in calls))

    def test_real_helper_initializes_and_starts_when_default_port_is_occupied(self):
        (self.bundle / "self-host.sh").write_bytes((ROOT / "scripts/self-host.sh").read_bytes())
        self.checksums()
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", 18080))
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise
            else:
                listener.listen()
            result = self.run_install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Einrichtung im Browser:", result.stdout)

    def test_real_helper_creates_and_starts_a_proxy_installation(self):
        (self.bundle / "self-host.sh").write_bytes((ROOT / "scripts/self-host.sh").read_bytes())
        self.checksums()
        result = self.run_install("--proxy", "verwaltung.example.org")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        config = (self.dest / ".env.selfhost").read_text()
        self.assertIn("VERWALINO_MODE=proxy\n", config)
        self.assertIn("VERWALINO_DOMAIN=verwaltung.example.org\n", config)
        self.assertIn("Einrichtung im Browser: https://verwaltung.example.org/setup", result.stdout)
        self.assertIn(f"http://127.0.0.1:{TEST_PORT}", result.stdout)
        calls = self.calls("docker")
        self.assertTrue(any("up" in args and args[-1] == "app" for args in calls))
        self.assertFalse(any("https" in args or "caddy" in args for args in calls))


if __name__ == "__main__":
    install_interrupt_handlers()
    unittest_main()
