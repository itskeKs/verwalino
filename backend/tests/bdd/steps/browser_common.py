"""Browser step adapter and shared UI operations; assertions use visible content."""
import asyncio
from datetime import date
from decimal import Decimal
import json
import os
import re
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Locator, expect

from tests.bdd.browser import VIEWPORT, hosted_stack


NAVIGATION_SOURCE = Path(__file__).resolve().parents[4] / "frontend/src/components/navigation.ts"


async def native(field: Locator) -> Locator:
    """Return the value carrier for a shared or native select."""
    if await field.evaluate("element => element.tagName === 'SELECT'"):
        return field
    return field.locator("..").locator("select")


async def choose(field: Locator, value: str | None = None, *, label: str | None = None,
                 index: int | None = None) -> None:
    """Choose through the visible list of a shared select, or the native picker."""
    carrier = await native(field)
    if await field.evaluate("element => element.tagName === 'SELECT'"):
        await field.select_option(value=value, label=label, index=index)
        return
    if index is None:
        # Wait for the option data to arrive, just as a native select_option does.
        handle = await carrier.element_handle()
        assert handle is not None
        found = await field.page.wait_for_function(
            """([select, value, label]) => {
                const option = Array.from(select.options).find(row =>
                    value !== null ? row.value === value : row.label === label);
                return option ? option.index + 1 : 0;
            }""",
            arg=[handle, value, label],
        )
        index = await found.json_value() - 1
        await found.dispose()
        await handle.dispose()
    if await field.get_attribute("aria-expanded") != "true":
        await field.click()
    await field.locator("..").get_by_role("listbox").get_by_role("option").nth(index).click()


def navigation_bar_width():
    """The width from which the frame shows its navigation bar: ``TODAY_BAR_MIN_WIDTH`` of components/navigation.ts.

    Read from that source, so these browser tests follow the one constant instead of keeping a copy.
    """
    found = re.search(r"export const TODAY_BAR_MIN_WIDTH = (\d+);", NAVIGATION_SOURCE.read_text())
    assert found, f"TODAY_BAR_MIN_WIDTH is not declared in {NAVIGATION_SOURCE}"
    return int(found.group(1))


def euro(amount):
    """Money as the UI shows it (DESIGN.md formats): 1.234,56 €, sign first."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"))
    grouped = f"{abs(value):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return f"{'-' if value < 0 else ''}{grouped} €"


def german_date(iso):
    """A plain ISO date as the UI shows it (DESIGN.md formats): TT.MM.JJJJ."""
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


async def fill_date(field: Locator, iso: str):
    await field.fill(german_date(iso) if iso else "")


async def expect_date(field: Locator, iso: str):
    await expect(field).to_have_value(german_date(iso) if iso else "")


async def pick_date(field: Locator, iso: str):
    day = date.fromisoformat(iso)
    wrapper = field.locator("xpath=ancestor::*[contains(concat(' ',normalize-space(@class),' '),' ui-date ')][1]")
    await wrapper.get_by_role("button", name="Kalender öffnen").click()
    calendar = wrapper.get_by_role("dialog", name="Datum wählen")
    await choose(calendar.get_by_role("combobox", name="Jahr"), str(day.year))
    await choose(calendar.get_by_role("combobox", name="Monat"), index=day.month - 1)
    await calendar.get_by_role("gridcell").filter(has_text=re.compile(f"^{day.day}$")).click()


def browser_step(function):
    """pytest-bdd steps are synchronous; drive Playwright's own session loop."""
    @wraps(function)
    def run(browser_world, *args, **kwargs):
        return browser_world.run(function(browser_world, *args, **kwargs))
    return run


async def list_until_visible(page, link):
    """Load further pages of a paged list until the link is on the page.

    A list shows fifty rows a page, and an installation shared by many scenarios (the nightly's) holds more, so
    a record a scenario has just created can be on a later page. The click is dispatched instead of performed:
    the navigation scenarios assert where keyboard focus is, and a real click would move it to the button.
    The caller's own assertion on the link stays the check; if the last page does not hold it either, this
    returns and that assertion reports the missing record.
    """
    rows = page.locator("tbody tr")
    await expect(rows.first).to_be_attached()  # the first page has arrived
    more = page.get_by_role("button", name="Weitere laden", exact=True)
    for _ in range(40):
        if await link.is_visible() or not await more.is_visible():
            return
        loaded = await rows.count()
        await more.dispatch_event("click")
        # A further page holds at least one more row, and the same render ends the loading.
        await expect(rows.nth(loaded)).to_be_attached()


def user_identity(email):
    """The (organization id, user id) of a user of the disposable database."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT organization_id, id FROM public."user" WHERE email=%s', (email,))
        return cursor.fetchone()


def hosted_session(give_second_factor, organization_id, user_id):
    """A session token of a user who got a confirmed factor for the length of the scenario.

    A password sign-in of such a user answers the code step, and one factor accepts one code per 30 seconds
    (#208), so scenarios that open a session several times mint it, as the seeded API clients do.
    """
    from tests.conftest import _make_session_cookie
    give_second_factor(organization_id, user_id)
    return _make_session_cookie(user_id, organization_id)


async def sign_in_identity(client, email, password, organization_id, user_id, give_second_factor):
    """Sign an API client in as the user of a database-seeded organization; the cookie stays in the client."""
    if hosted_stack():
        from app.core.config import settings
        client.cookies.set(settings.session_cookie_name, hosted_session(give_second_factor, organization_id, user_id))
        return
    response = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text


async def answer_second_factor(page):
    """Hosted mode answers the password of an account with a confirmed factor with the code step (#208)."""
    if hosted_stack():
        from tests.conftest import CONFIRMED_FACTOR_SECRET
        from tests.bdd.steps.second_factor import totp_code
        await page.get_by_label("6-stelliger Code", exact=True).fill(totp_code(CONFIRMED_FACTOR_SECRET))
        await page.get_by_role("button", name="Anmelden", exact=True).click()


async def sign_in_context(browser_world, email, password):
    """A second authenticated browser context for another user of the organization."""
    session = browser_world.session
    context = await session.browser.new_context(
        base_url=session.base_url, viewport=VIEWPORT, service_workers="block",
        locale="de-DE", timezone_id="Europe/Berlin")
    origin = urlsplit(session.base_url)

    async def local_only(route):
        # Same guard as the runner's own context: only the app origin may be called.
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) == (origin.scheme, origin.netloc) or url.scheme in ("data", "blob"):
            await route.continue_()
        else:
            browser_world.errors.append(f"External request: {route.request.url}")
            await route.abort()

    await context.route("**/*", local_only)
    page = await context.new_page()
    page.set_default_timeout(10000)
    page.on("pageerror", lambda error: browser_world.errors.append(str(error)))
    if hosted_stack():
        from app.core.config import settings
        token = hosted_session(browser_world.world.give_second_factor, *user_identity(email))
        await context.add_cookies([{"name": settings.session_cookie_name, "value": token, "url": session.base_url}])
        await page.goto("/")
    else:
        await page.goto("/login")
        await page.get_by_label("E-Mail", exact=True).fill(email)
        await page.get_by_label("Passwort", exact=True).fill(password)
        await page.get_by_role("button", name="Anmelden", exact=True).click()
    await expect(page.get_by_role("link", name="Bestand", exact=True)).to_be_visible()
    return context, page


# Touch-target requirement: whatever a user presses must be at least 44 x 44 px. A checkbox or radio is drawn as a 20 px
# shape that sits in its label; a press anywhere on the label (row, padding included) toggles it, so that label is the
# area to measure. Every other control is its own target. In-page JS expression for the element held in `variable`.
def pressed_box(variable="el"):
    return (f"({variable}.matches('input[type=checkbox], input[type=radio]') ? {variable}.labels[0] ?? {variable} : {variable})"
            ".getBoundingClientRect()")


def hung_table() -> str:
    """JavaScript: true for a wrapper `el` inside a card that is exceeded only by its stacked table, which hangs 12 px into the
    padding of the card (`ui/table.css`). The card itself is no such wrapper, so a table that leaves its card still fails."""
    return """(el.parentElement.closest('.card') && el.querySelector('.table-wrap') && !el.closest('.table-wrap')
        && el.scrollWidth <= el.clientWidth + 13)"""


async def assert_touch_target(control: Locator):
    box = await control.evaluate(f"el => {{ const box = {pressed_box()}; return {{width: box.width, height: box.height}}; }}")
    assert round(box["width"]) >= 44 and round(box["height"]) >= 44, f"Touch target below 44 px: {box}"


async def assert_fits_mobile(page):
    """The closed-drawer phone layout shows the main content without sideways scroll."""
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.wait_for_function(
        "() => { const aside = document.querySelector('aside'); return !aside || aside.getBoundingClientRect().right <= 1; }")
    # A page may nest a second <main>; every one of them must fit.
    for widths in await page.locator("main").evaluate_all(
            "nodes => nodes.map(node => ({visible: node.clientWidth, content: node.scrollWidth}))"):
        assert widths["content"] <= widths["visible"] + 1, widths


async def resize_window(page, width, height):
    """Resize the window and wait until the app frame has followed.

    React swaps the desktop row and the drawer after the CSS media query changes.
    A page without the frame (sign-in, setup) has nothing to follow.
    """
    await page.set_viewport_size({"width": width, "height": height})
    await page.wait_for_function(
        "({width, bar}) => { const frame = document.querySelector('[data-navigation]'); if (!frame) return true;"
        " const shown = frame.getAttribute('data-navigation');"
        " return shown === (width < bar ? 'mobile' : 'desktop'); }",
        arg={"width": width, "bar": navigation_bar_width()})


async def capture_amount_form(page, form, width, card=None):
    """With ``VERWALINO_CAPTURE_DESIGN=1``: a form of issue #635's German amounts for the PR and DESIGN.md.

    The file is ``docs/assets/design/german-amount-forms/<form>-<state>-<width>.png``; ``VERWALINO_CAPTURE_STATE`` names
    the state (``after`` unless a run on the previous frontend says ``before``). The picture is taken on a tall viewport
    (a card taller than the window would be cut off and covered by the sticky header) and the viewport is put back.
    A ``card`` limits the picture to that element; otherwise it is the page content, cut below its last element.
    """
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") != "1":
        return
    directory = Path(__file__).resolve().parents[4] / "docs/assets/design/german-amount-forms"
    directory.mkdir(parents=True, exist_ok=True)
    await page.wait_for_load_state("networkidle")
    file = str(directory / f"{form}-{os.environ.get('VERWALINO_CAPTURE_STATE', 'after')}-{width}.png")
    before = page.viewport_size
    await page.set_viewport_size({"width": width, "height": 3200})
    try:
        await page.evaluate("() => { window.scrollTo(0, 0); document.querySelectorAll('main').forEach(el => el.scrollTo(0, 0)); }")
        if card is not None:
            await card.screenshot(path=file)
            return
        bottom = await page.evaluate(
            "() => { let low = 0; for (const el of document.querySelectorAll('main *')) {"
            " if (getComputedStyle(el).position === 'fixed') continue;"
            " const box = el.getBoundingClientRect(); if (box.height > 0) low = Math.max(low, box.bottom); } return Math.ceil(low); }")
        height = min(3200, max(bottom + 24, 700))
        await page.screenshot(path=file, clip={"x": 0, "y": 0, "width": width, "height": height})
    finally:
        await page.set_viewport_size(before)


class PageRequests:
    """The requests of a page, to wait until it has stopped loading.

    Create it before the page is opened. Playwright's ``wait_for_load_state("networkidle")`` is reached once per
    navigation and returns at once afterwards, so it cannot wait for panels that fetch again after their parent answered.
    """

    def __init__(self, page):
        self.open = set()
        self.moved = asyncio.Event()
        page.on("request", self._started)
        page.on("requestfinished", self._ended)
        page.on("requestfailed", self._ended)

    def _started(self, request):
        self.open.add(request)
        self.moved.set()

    def _ended(self, request):
        self.open.discard(request)
        self.moved.set()

    async def settled(self, quiet=0.5):
        """Return once no request has been open for ``quiet`` seconds: the next fetch of a panel follows its parent's answer within it."""
        while True:
            self.moved.clear()
            if self.open:
                await self.moved.wait()
                continue
            try:
                await asyncio.wait_for(self.moved.wait(), quiet)
            except asyncio.TimeoutError:
                return


def lose_first_committed_reply(page, state, path, detail):
    """Route handler: the first committed POST to ``path`` answers 503 after saving, then removes itself."""
    state["detail"] = detail
    async def handler(route):
        request = route.request
        if request.method != "POST" or urlsplit(request.url).path != path:
            await route.continue_()
            return
        state["key"] = request.headers.get("idempotency-key")
        state["body"] = request.post_data_json
        response = await route.fetch()
        assert response.status in (200, 201), await response.text()
        state["result"] = await response.json()
        await route.fulfill(status=503, content_type="application/json", body=json.dumps({"detail": detail}))
        await page.unroute(f"**{path}", handler)
    return handler


async def expect_reply_replay(page, state, path, button_name, *, status=201, notice=None):
    """After the lost reply, the same button retries with the identical command."""
    await expect(notice or page.get_by_role("alert").filter(has_text=state["detail"])).to_be_visible()
    async with page.expect_response(
            lambda response: response.request.method == "POST" and urlsplit(response.url).path == path) as pending:
        await button(page, button_name).click()
    answer = await pending.value
    assert answer.status == status, await answer.text()
    retried = await answer.json()
    assert state["key"], "the command must carry an idempotency key"
    assert answer.request.headers.get("idempotency-key") == state["key"], "the retry must reuse the command key"
    assert answer.request.post_data_json == state["body"], "the retry must send the identical command"
    return retried


def wait_scope_usable(world, scope_id):
    """A fresh grant must answer prepare-capable before a scoped financial write."""
    for _ in range(50):
        answer = world.act("GET", f"/api/accounting-scopes/{scope_id}?capability=prepare")
        if answer.status_code == 200:
            return
        world.run(asyncio.sleep(0.1))
    raise AssertionError(f"scope {scope_id} did not become prepare-capable: {world.describe_response()}")


def signed_in_client(world, email, password):
    """An API client signed in as another user, closed by the caller."""
    from tests.conftest import _api_test_client
    client = _api_test_client()
    if hosted_stack():
        from app.core.config import settings
        client.cookies.set(settings.session_cookie_name, hosted_session(world.give_second_factor, *user_identity(email)))
        return client
    answer = world.send(client, "POST", "/api/auth/login", json={"email": email, "password": password})
    assert answer.status_code == 200, world.describe_response()
    return client


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def field(scope, name):
    return scope.get_by_label(name, exact=True)


def month_year(month, year):
    months = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
    return f"{months[month - 1]} {year}"


def value_cell(scope, text):
    """The cell whose own text is `text`, in the table and in the stacked layout of a phone.

    A stacked cell shows its heading through `::before`, which Chromium counts into the accessible name
    (`get_by_role("cell", name=...)` then reads „Periode Januar 2026“); the text of the cell stays the value.
    """
    return scope.get_by_role("cell").filter(has_text=re.compile(rf"^{re.escape(text)}$"))


def german_share(share):
    """A MEA share as the pages write it (`formatMeaNumber` in lib/mea.ts): no trailing zeros, comma decimals, dot thousands."""
    text = f"{Decimal(str(share)):,f}".translate(str.maketrans(",.", ".,"))
    return text.rstrip("0").rstrip(",") if "," in text else text


async def submit(browser, name, path, *, scope=None, status=201):
    page = browser.page
    async with page.expect_response(lambda response: response.request.method == "POST" and urlsplit(response.url).path == path) as pending:
        await button(scope or page, name).click()
    answer = await pending.value
    assert answer.status == status, f"{path}: {answer.status} {await answer.text()}"
    return await answer.json()


async def ledger(browser, *, start="2026-01-01", end="2026-12-31"):
    await browser.visit("/mietkonto")
    await browser.select("Mietvertrag *", browser.world.data["leases"][0]["id"])
    await browser.scope()
    await fill_date(field(browser.page, "Zeitraum von *"), start)
    await fill_date(field(browser.page, "Zeitraum bis *"), end)
    await button(browser.page, "Abrufen").click()
    await expect(browser.page.get_by_role("rowheader", name="Soll gesamt", exact=True)).to_be_visible()


async def ledger_row(browser, period, kind, expected):
    page = browser.page
    row = page.get_by_role("row").filter(has=page.get_by_text(period, exact=True)).filter(
        has=value_cell(page, kind))
    cells = row.get_by_role("cell")
    await expect(cells).to_have_count(5)
    await expect(cells.nth(0).get_by_text(period, exact=True)).to_be_visible()
    for index, value in enumerate([kind, *[euro(value) for value in expected]], start=1):
        await expect(cells.nth(index)).to_have_text(value)


async def confirm_in_app(page, action: str, *, accept: bool = True):
    dialog = page.get_by_role("dialog")
    await dialog.get_by_role("button", name=action if accept else "Abbrechen", exact=True).click()
    await expect(dialog).to_be_hidden()
