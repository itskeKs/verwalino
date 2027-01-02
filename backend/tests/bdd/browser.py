"""Owned local servers and an async browser facade alongside the API World.

Playwright has a session loop of its own. Each synchronous BDD step drives that
loop only while using the browser, leaving World's per-test API loop intact.
Authentication stays in memory; no session state is written to disk.
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

import pytest
from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, async_playwright, expect

from tests.bank_browser_trace import BankPageTrace, BankTraceLog, TRACE_FILE_ENV
from tests.bdd.report import artifact_directory, attach_artifact
from tests.bdd.steps.second_factor import totp_code
from tests.bdd.world import admin_credentials, target_url

ROOT = Path(__file__).resolve().parents[3]
BASE_URL = "http://127.0.0.1:13000"
VIEWPORT = {"width": 1440, "height": 1000}
HOSTED_PUBLIC_HOST = "browser.example.test"
HOSTED_SMTP_KEYS = ("HV_SMTP_HOST", "HV_SMTP_PORT", "HV_SMTP_SECURITY", "HV_SMTP_FROM", "HV_SMTP_USERNAME", "HV_SMTP_PASSWORD")
_BANK_TRACE = pytest.StashKey[BankTraceLog]()


def hosted_stack():
    """The local stack runs in hosted mode. The process environment decides, which a test cannot patch."""
    return not target_url() and os.environ.get("HV_DEPLOYMENT_MODE", "").lower() == "hosted"


def _stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)


@pytest.fixture(scope="session")
def browser_storage():
    with tempfile.TemporaryDirectory(prefix="verwalino-browser-") as storage:
        yield storage


@pytest.fixture(scope="session")
def browser_app(seed_data, request, browser_storage):
    """Use an explicit external target or own a guarded local stack."""
    if target_url():
        yield target_url()
        return
    from app.core.config import settings
    from app.core.deployment_policy import get_deployment_policy
    from app.core.declaration_test_database import require_disposable_database_settings

    require_disposable_database_settings(settings)
    for port in (13000, 18000):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    # The selected journeys do not need workers, SMTP, or extraction providers.
    env = {key: value for key, value in os.environ.items() if not key.startswith("HV_") and key != "USER"}
    env.update({key: os.environ[key] for key in (
        "HV_DATABASE_URL", "HV_DATABASE_URL_MIGRATOR", "HV_DATABASE_URL_SYNC", "HV_DATABASE_URL_REVIEW",
    )})
    env.update(HV_INVOICE_EXTRACTION_ENABLED="false")
    env["HV_DEPLOYMENT_MODE"] = get_deployment_policy().deployment_mode
    if env["HV_DEPLOYMENT_MODE"] == "hosted":
        # The hosted lifespan refuses to start without a routing hostname and a usable SMTP
        # configuration (validate_signup_configuration); these journeys send no mail.
        env["HV_PUBLIC_HOST"] = HOSTED_PUBLIC_HOST
        env.update({key: os.environ[key] for key in HOSTED_SMTP_KEYS if key in os.environ})
    commands = [
        ([sys.executable, "-m", "uvicorn", "tests.dunning_response_app:app", "--host", "127.0.0.1", "--port", "18000"], ROOT / "backend", "http://127.0.0.1:18000/api/health/live"),
        (["node", "node_modules/vite/bin/vite.js", "--host", "127.0.0.1", "--port", "13000", "--strictPort"], ROOT / "frontend", BASE_URL),
    ]
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    with ExitStack() as stack:
        previous_handler = signal.signal(signal.SIGTERM, interrupt)
        stack.callback(signal.signal, signal.SIGTERM, previous_handler)
        env["HV_DOCUMENT_STORAGE_ROOT"] = browser_storage
        reporter = request.config.pluginmanager.getplugin("scenario-report")
        terminal = request.config.pluginmanager.getplugin("terminalreporter")
        env.pop(TRACE_FILE_ENV, None)
        bank_trace = None
        if terminal is not None:
            trace_file = stack.enter_context(tempfile.NamedTemporaryFile(prefix="verwalino-bank-browser-"))
            bank_trace = BankTraceLog(Path(trace_file.name), terminal)
            request.config.stash[_BANK_TRACE] = bank_trace
        for (command, directory, url), name in zip(commands, ("backend", "vite")):
            if reporter:
                log_directory = reporter.directory / "logs"
                log_directory.mkdir(exist_ok=True)
                log = stack.enter_context((log_directory / f"{name}.log").open("w+"))
            else:
                log = stack.enter_context(tempfile.TemporaryFile(mode="w+"))
            process_env = env
            if name == "backend" and bank_trace is not None:
                process_env = {**env, TRACE_FILE_ENV: str(bank_trace.path)}
                stack.callback(bank_trace.report_failures)
            process = subprocess.Popen(command, cwd=directory, env=process_env, stdout=log, stderr=log, start_new_session=True)
            stack.callback(_stop, process)
            deadline = time.monotonic() + 30
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with urlopen(url, timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.2)
            else:
                log.seek(0)
                pytest.fail(f"Browser app did not start: {url}\n{log.read()[-4000:]}")
        if reporter:
            reporter.run["target_url"] = BASE_URL
        yield BASE_URL


class BrowserSession:
    def __init__(self, base_url=BASE_URL):
        self.loop = asyncio.new_event_loop()
        self.base_url = base_url

    def run(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    async def start(self, launch_args, second_factor_secret=None):
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(**{"channel": "chromium", **launch_args})
        context = await self.browser.new_context(base_url=self.base_url, viewport=VIEWPORT, service_workers="block")
        try:
            page = await context.new_page()
            await page.goto("/objekte")
            email, password = admin_credentials()
            await page.get_by_label("E-Mail", exact=True).fill(email)
            await page.get_by_label("Passwort", exact=True).fill(password)
            await page.get_by_role("button", name="Anmelden", exact=True).click()
            if second_factor_secret:
                await page.get_by_label("6-stelliger Code", exact=True).fill(totp_code(second_factor_secret))
                await page.get_by_role("button", name="Anmelden", exact=True).click()
            await expect(page.get_by_role("link", name="Bestand", exact=True)).to_be_visible()
            self.auth = await context.storage_state()
        finally:
            await context.close()

    async def close(self):
        if hasattr(self, "browser"):
            await self.browser.close()
        if hasattr(self, "playwright"):
            await self.playwright.stop()


@pytest.fixture(scope="session")
def browser_session(browser_app, browser_type_launch_args, seed_data):
    session = BrowserSession(browser_app)
    try:
        if hosted_stack():
            # Hosted mode answers the password sign-in of an account with a confirmed factor with the code
            # step (#208). The factor exists for this sign-in only; each scenario's world gives its own.
            from tests.conftest import CONFIRMED_FACTOR_SECRET, confirm_second_factors, release_second_factors
            given = confirm_second_factors(seed_data["org_a_id"], seed_data["user_a_admin_id"])
            try:
                session.run(session.start(browser_type_launch_args, CONFIRMED_FACTOR_SECRET))
            finally:
                release_second_factors(given)
        else:
            session.run(session.start(browser_type_launch_args))
        yield session
    finally:
        session.run(session.close())
        session.loop.close()


class BrowserWorld:
    def __init__(self, session, world):
        self.session = session
        self.world = world
        self.errors = []
        self.bank_trace = None

    def run(self, coroutine):
        return self.session.run(coroutine)

    async def start(self, *, trace=False):
        self.context = await self.session.browser.new_context(
            base_url=self.session.base_url, viewport=VIEWPORT, storage_state=self.session.auth,
            service_workers="block", locale="de-DE", timezone_id="Europe/Berlin",
        )
        if trace:
            await self.context.tracing.start(screenshots=True, snapshots=True, sources=True)
        # Only the selected app origin is allowed; never call unrelated services.
        async def local_only(route):
            from urllib.parse import urlsplit
            url = urlsplit(route.request.url)
            # Chromium's bundled PDF viewer loads internal assets, not network resources.
            internal_pdf_asset = (url.scheme, url.netloc) in {
                ("chrome", "resources"),
                ("chrome-extension", "mhjfbmdgcfjbbpaeojofohoefgiehjai"),
            }
            origin = urlsplit(self.session.base_url)
            if (url.scheme, url.netloc) == (origin.scheme, origin.netloc) or internal_pdf_asset:
                headers = self.bank_trace.headers(route.request, url) if self.bank_trace else None
                if headers is None:
                    await route.continue_()
                else:
                    await route.continue_(headers=headers)
            else:
                self.errors.append(f"External request: {route.request.url}")
                await route.abort()
        await self.context.route("**/*", local_only)
        self.page = await self.context.new_page()
        self.page.set_default_timeout(10000)
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def observe_bank_save(self, config, width):
        if log := config.stash.get(_BANK_TRACE, None):
            self.bank_trace = BankPageTrace(log, self.page, width)

    async def visit(self, path):
        await self.page.goto(path)

    async def select(self, label, value, scope=None):
        from tests.bdd.steps.browser_common import choose, native

        field = (scope or self.page).get_by_role("combobox", name=label, exact=True)
        carrier = await native(field)
        try:
            await carrier.locator(f'option[value="{value}"]').wait_for(state="attached")
        except PlaywrightTimeoutError as error:
            error.add_note(f"Options for {label}: {await carrier.locator('option').all_text_contents()}\nAlerts: {await self.page.get_by_role('alert').all_text_contents()}")
            raise
        await choose(field, value)

    async def scope(self, scope=None, scope_id=None, label="Abrechnungskreis"):
        target = scope or self.page
        await target.get_by_label(f"{label} suchen", exact=True).fill(self.world.data["scope"]["label"])
        await self.select(label, scope_id or self.world.data["scope"]["id"], target)

    async def row(self, label, value):
        key = self.page.get_by_role("rowheader", name=label, exact=True).or_(
            self.page.get_by_role("cell", name=label, exact=True))
        row = self.page.get_by_role("row").filter(has=key)
        await expect(row).to_contain_text(value)


@pytest.fixture
def browser_world(world, browser_session, request):
    browser = BrowserWorld(browser_session, world)
    directory = artifact_directory(request.node)
    try:
        browser.run(browser.start(trace=directory is not None))
        yield browser
        assert not browser.errors, browser.errors
    finally:
        try:
            reporter = request.config.pluginmanager.getplugin("scenario-report")
            failed = sys.exc_info()[0] is not None or (reporter and reporter.records[request.node.nodeid]["outcome"] == "failed")
            if directory and hasattr(browser, "context"):
                if failed:
                    capture_errors = []
                    if hasattr(browser, "page"):
                        screenshot = directory / "screenshot.png"
                        try:
                            browser.run(browser.page.screenshot(path=str(screenshot), full_page=True))
                            attach_artifact(request.node, screenshot)
                        except PlaywrightError as error:
                            capture_errors.append(f"Screenshot: {error}")
                    trace = directory / "trace.zip"
                    try:
                        browser.run(browser.context.tracing.stop(path=str(trace)))
                        attach_artifact(request.node, trace)
                    except PlaywrightError as error:
                        capture_errors.append(f"Trace: {error}")
                    if capture_errors:
                        diagnostic = directory / "capture-error.txt"
                        diagnostic.write_text("\n".join(capture_errors) + "\n")
                        attach_artifact(request.node, diagnostic)
                else:
                    browser.run(browser.context.tracing.stop())
        finally:
            if hasattr(browser, "context"):
                try:
                    if browser.bank_trace:
                        browser.bank_trace.snapshot("before_browser_close")
                finally:
                    try:
                        browser.run(browser.context.close())
                    finally:
                        if browser.bank_trace:
                            browser.bank_trace.snapshot("after_browser_close")
