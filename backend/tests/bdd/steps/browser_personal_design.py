"""Persist personal appearance through the real settings and navigation."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import expect
from pytest_bdd import given, then, when

from tests.bdd.steps.browser_common import browser_step, list_until_visible, warm_bar_width
from tests.bdd.steps.records import create_property

ROOT = Path(__file__).resolve().parents[4]


@given('the personal design settings are open')
def personal_settings(world, browser_world, request):
    client = world.administrator_of('Verwaltung Alpha')
    before = world.look(client, '/api/auth/preferences')
    assert before.status_code == 200
    assert world.send(client, 'PATCH', '/api/auth/preferences', json={'design_theme': 'klar'}).status_code == 200
    request.addfinalizer(lambda: world.run(client.patch('/api/auth/preferences', json=before.json())))
    browser_world.run(browser_world.visit('/einstellungen'))


@when('the user saves Warm and reloads the settings')
@browser_step
async def save_warm(browser_world):
    page = browser_world.page
    await expect(page.get_by_role('radio', name='Warm', exact=False)).to_be_enabled()
    await page.get_by_role('radio', name='Warm', exact=False).check()
    await expect(page.locator('.theme-save-row').get_by_role('status')).to_have_text('Noch nicht gespeichert.')
    await page.get_by_role('button', name='Design speichern', exact=True).click()
    await expect(page.locator('.theme-save-row').get_by_role('status')).to_have_text('Design für Ihr Benutzerkonto gespeichert.')
    await page.reload()


@then('Warm is selected and the object navigation works')
@browser_step
async def warm_persists(browser_world):
    page = browser_world.page
    await expect(page.get_by_role('radio', name='Warm', exact=False)).to_be_checked()
    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', 'warm')
    await page.get_by_role('link', name='Bestand', exact=True).click()
    await expect(page.get_by_role('heading', name='Objekte', exact=True)).to_be_visible()

    nav = page.get_by_role('navigation', name='Hauptnavigation')
    more = nav.get_by_text('Weitere Bereiche', exact=True)
    panel = nav.locator('.navigation-groups')
    for width in (warm_bar_width(), 1280):
        await page.set_viewport_size({'width': width, 'height': 900})
        await more.click()
        await expect(panel).to_be_in_viewport(ratio=1)
        await more.click()
    await more.click()
    await nav.locator('.navigation-group > summary').filter(has_text='Zahlungen').click()
    await nav.get_by_role('link', name='Bankkonten', exact=True).click()
    await expect(page.get_by_role('heading', name='Bankkonten', exact=True)).to_be_visible()


@when('the user opens the settings on a narrow screen and saves Klar')
@browser_step
async def save_klar_on_phone(browser_world):
    page = browser_world.page
    await page.set_viewport_size({'width': 360, 'height': 844})
    await password_targets(page)
    await page.locator('.topbar-settings').click()
    await expect(page.get_by_role('radio', name='Klar', exact=False)).to_be_enabled()
    await page.get_by_role('radio', name='Klar', exact=False).check()
    await page.get_by_role('button', name='Design speichern', exact=True).click()
    await expect(page.locator('.theme-save-row').get_by_role('status')).to_have_text('Design für Ihr Benutzerkonto gespeichert.')


@then('Klar is selected and the mobile navigation is usable')
@browser_step
async def mobile_navigation(browser_world):
    page = browser_world.page
    await expect(page.get_by_role('radio', name='Klar', exact=False)).to_be_checked()
    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', 'klar')
    geometry = await page.locator('.mobile-shortcuts').evaluate('element => ({top: element.getBoundingClientRect().top, heights: [...element.querySelectorAll("a")].map(a => a.getBoundingClientRect().height), overflow: document.documentElement.scrollWidth > innerWidth})')
    assert geometry['top'] < 150 and all(height >= 44 for height in geometry['heights'])
    assert not geometry['overflow']
    await password_targets(page)
    await page.get_by_role('button', name='Navigation umschalten', exact=True).click()
    dialog = page.get_by_role('dialog')
    await expect(dialog).to_be_visible()
    if await dialog.locator('.navigation-more').get_attribute('open') is None:
        await dialog.get_by_text('Weitere Bereiche', exact=True).click()
    await dialog.locator('.navigation-group > summary').filter(has_text='Zahlungen').click()
    await dialog.get_by_role('link', name='Bankkonten', exact=True).click()
    await expect(dialog).not_to_be_visible()
    await expect(page.get_by_role('heading', name='Bankkonten', exact=True)).to_be_visible()


@given('a synthetic property for the design table')
def design_table_property(world):
    create_property(world, 'Verwaltung Alpha', 'Musterhaus an der Musterstraße 12')


SAVE_ERROR = 'Design konnte nicht gespeichert werden. Bitte erneut versuchen.'


async def select_and_fail_save(browser_world, world, tmp_path, choice, width):
    """Select the other design, cut the save request, click save, keep evidence."""
    page = browser_world.page
    await page.set_viewport_size({'width': width, 'height': 820})
    radio = page.get_by_role('radio', name=choice, exact=False)
    await expect(radio).to_be_enabled()
    await radio.check()
    await expect(page.locator('.theme-save-row').get_by_role('status')).to_have_text('Noch nicht gespeichert.')
    state = {'fail': True}
    world.data['design_save_fail'] = state

    async def fail_preferences(route):
        request = route.request
        if state['fail'] and request.method == 'PATCH' and urlsplit(request.url).path == '/api/auth/preferences':
            await route.abort()
            return
        await route.continue_()

    await page.route('**/api/auth/preferences', fail_preferences)
    await page.get_by_role('button', name='Design speichern', exact=True).click()
    await expect(page.get_by_role('alert').filter(has_text=SAVE_ERROR)).to_be_visible()
    # Evidence of the point of action before asserting the error placement.
    await page.locator('.theme-save-row').scroll_into_view_if_needed()
    active = 'warm' if choice == 'Klar' else 'klar'
    await page.screenshot(path=str(tmp_path / f'issue-375-save-error-{active}-{width}.png'))


@when('the user selects Warm and the save request fails on a 360 pixel screen')
@browser_step
async def fail_save_warm_phone(browser_world, world, tmp_path):
    await select_and_fail_save(browser_world, world, tmp_path, 'Warm', 360)


@when('the user selects Klar and the save request fails on a 360 pixel screen')
@browser_step
async def fail_save_klar_phone(browser_world, world, tmp_path):
    await select_and_fail_save(browser_world, world, tmp_path, 'Klar', 360)


@when('the user selects Warm and the save request fails on a desktop screen')
@browser_step
async def fail_save_warm_desktop(browser_world, world, tmp_path):
    await select_and_fail_save(browser_world, world, tmp_path, 'Warm', 1280)


async def assert_save_failure_at_action(browser_world, active):
    """The saved design stays ``active``; the failure alert sits at the save action."""
    page = browser_world.page
    alert = page.locator('.theme-save-row').get_by_role('alert')
    await expect(alert).to_be_visible()
    await expect(alert).to_have_text(SAVE_ERROR)
    await expect(alert).to_be_in_viewport()
    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', active)
    draft = 'Klar' if active == 'warm' else 'Warm'
    await expect(page.get_by_role('radio', name=draft, exact=False)).to_be_checked()


@then('the save failure is announced at the save action and Klar remains active')
@browser_step
async def save_failure_and_klar_remains(browser_world):
    await assert_save_failure_at_action(browser_world, 'klar')


@then('the save failure is announced at the save action and Warm remains active')
@browser_step
async def save_failure_and_warm_remains(browser_world):
    await assert_save_failure_at_action(browser_world, 'warm')


@when('the connection is restored and the user saves the design again')
@browser_step
async def retry_save(browser_world, world):
    world.data['design_save_fail']['fail'] = False
    await browser_world.page.get_by_role('button', name='Design speichern', exact=True).click()
    await expect(browser_world.page.locator('.theme-save-row').get_by_role('status')).to_have_text(
        'Design für Ihr Benutzerkonto gespeichert.')


@then('Warm is saved and applied')
@browser_step
async def warm_saved_and_applied(browser_world):
    page = browser_world.page
    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', 'warm')
    await expect(page.get_by_role('radio', name='Warm', exact=False)).to_be_checked()


@then('Klar is saved and applied')
@browser_step
async def klar_saved_and_applied(browser_world):
    page = browser_world.page
    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', 'klar')
    await expect(page.get_by_role('radio', name='Klar', exact=False)).to_be_checked()


async def capture_screen(page, path, width, whole=False):
    """Save one screenshot and say whether the main area overflows horizontally.

    The app shell scrolls inside <main> at the viewport height, so a full-page shot is only
    the viewport and the page itself never grows wider; a whole screen enlarges the
    viewport to its content before the shot, and the width is read from <main>."""
    main = page.locator('main')
    await page.wait_for_load_state('networkidle')
    if whole:
        hidden = await main.evaluate('e => e.scrollHeight - e.clientHeight')
        await page.set_viewport_size({'width': width, 'height': 900 + hidden})
        await page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
    await page.screenshot(path=str(path))
    geometry = await main.evaluate('e => ({width: e.clientWidth, content: e.scrollWidth})')
    if whole:
        await page.set_viewport_size({'width': width, 'height': 900})
    return geometry['content'] > geometry['width'] + 1


@when('the main screens are captured in both designs at 1280 and 360 pixels')
@browser_step
async def capture_design_table(browser_world, world, tmp_path):
    """Refresh the DESIGN.md theme table; with VERWALINO_CAPTURE_DESIGN unset the
    captures land in the temporary directory, so the scenario also runs as a test."""
    page = browser_world.page
    # The API World loop cannot run inside the browser loop; the authenticated
    # context shares the session cookie, so it speaks to the app directly.
    api = browser_world.context.request
    before = await api.get('/api/auth/preferences')
    assert before.ok, f'GET /api/auth/preferences answered {before.status}'
    original = await before.json()
    directory = ROOT / 'docs/assets/design' if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1' else tmp_path
    overflows = world.data['design_table_overflows'] = []
    screens = (
        ('dashboard', '/', page.get_by_role('region', name='Fällige Aufgaben und Fristen', exact=True), False),
        ('properties', '/objekte', page.get_by_role('heading', name='Objekte', exact=True), False),
        ('settings', '/einstellungen', page.get_by_role('radio', name='Klar', exact=False), True),
    )
    try:
        for theme in ('klar', 'warm'):
            answer = await api.patch('/api/auth/preferences', data={'design_theme': theme})
            assert answer.ok, f'PATCH /api/auth/preferences answered {answer.status}'
            for width in (1280, 360):
                await page.set_viewport_size({'width': width, 'height': 900})
                for name, path, ready, whole in screens:
                    await browser_world.visit(path)
                    await expect(ready).to_be_visible()
                    await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', theme)
                    if name == 'dashboard':
                        await expect(page.get_by_text('Aufgaben werden geladen…', exact=True)).to_be_hidden()
                        await expect(page.get_by_text('Fristen werden geladen…', exact=True)).to_be_hidden()
                    if name == 'properties':
                        await list_until_visible(page, page.get_by_role('link', name='Musterhaus an der Musterstraße 12', exact=True))
                        await expect(page.get_by_role('link', name='Musterhaus an der Musterstraße 12', exact=True)).to_be_visible()
                        await page.get_by_role('button', name='+ Neues Objekt', exact=True).click()
                        await expect(page.get_by_role('heading', name='Neues Objekt anlegen', exact=True)).to_be_visible()
                        if await capture_screen(page, directory / f'themes-{theme}-form-{width}.png', width):
                            overflows.append(f'{theme}/form/{width}')
                        await page.get_by_role('button', name='Abbrechen', exact=True).click()
                    if await capture_screen(page, directory / f'themes-{theme}-{name}-{width}.png', width, whole):
                        overflows.append(f'{theme}/{name}/{width}')
    finally:
        await api.patch('/api/auth/preferences', data=original)


@then('every captured screen fits its viewport')
def design_table_fits(world):
    overflows = world.data.get('design_table_overflows')
    assert overflows == [], f'Horizontal overflow: {overflows}'


BAR_GEOMETRY = """() => {
  const bar = document.querySelector('.app-desktop-nav .app-sidebar');
  const links = [...bar.querySelectorAll('.primary-navigation .app-nav-link')];
  const items = [...links, bar.querySelector('.navigation-more > summary')];
  const boxes = items.map(item => item.getBoundingClientRect());
  return {
    links: links.length,
    tops: boxes.map(box => Math.round(box.top)),
    heights: boxes.map(box => Math.round(box.height)),
    right: Math.max(...boxes.map(box => box.right)),
    viewport: innerWidth,
    barOverflow: bar.scrollWidth - bar.clientWidth,
    brokenLabels: links.filter(link => link.scrollWidth > link.clientWidth + 1).map(link => link.textContent),
  };
}"""


@when('the Warm navigation bar is measured at its narrowest width on a page other than Heute')
@browser_step
async def measure_warm_bar(browser_world, world):
    """A page of the bar's own design, not the dashboard (its row is checked with the screens above): at the first
    width where Warm shows the bar, all seven links and „Weitere Bereiche“ sit on one line inside the viewport."""
    page = browser_world.page
    api = browser_world.context.request
    before = await api.get('/api/auth/preferences')
    assert before.ok, f'GET /api/auth/preferences answered {before.status}'
    original = await before.json()
    width = warm_bar_width()
    try:
        answer = await api.patch('/api/auth/preferences', data={'design_theme': 'warm'})
        assert answer.ok, f'PATCH /api/auth/preferences answered {answer.status}'
        await page.set_viewport_size({'width': width, 'height': 900})
        await browser_world.visit('/objekte')
        await expect(page.get_by_role('heading', name='Objekte', exact=True)).to_be_visible()
        await expect(page.locator('.app-layout')).to_have_attribute('data-design-theme', 'warm')
        await expect(page.locator('.app-layout')).to_have_attribute('data-navigation', 'desktop')
        world.data['warm_bar'] = await page.evaluate(BAR_GEOMETRY)
        world.data['warm_bar_width'] = width
    finally:
        await api.patch('/api/auth/preferences', data=original)


@then('the bar is one line and nothing grows sideways')
def warm_bar_is_one_line(world):
    bar, width = world.data['warm_bar'], world.data['warm_bar_width']
    assert bar['links'] == 7, f'{bar["links"]} primary links at {width} px'
    assert max(bar['tops']) - min(bar['tops']) <= 1, f'The bar is not one line at {width} px: tops {bar["tops"]}'
    assert max(bar['heights']) <= 48, f'A label wraps at {width} px: heights {bar["heights"]}'
    assert bar['brokenLabels'] == [], f'Labels cut at {width} px: {bar["brokenLabels"]}'
    assert bar['barOverflow'] <= 1, f'The bar is {bar["barOverflow"]} px wider than itself at {width} px'
    assert bar['right'] <= bar['viewport'], f'The bar reaches {bar["right"]} px at {width} px'


async def password_targets(page):
    await page.get_by_role('button', name='Passwort ändern', exact=True).click()
    dialog = page.get_by_role('dialog')
    await expect(dialog).to_be_visible()
    for button in await dialog.get_by_role('button').all():
        bounds = await button.bounding_box()
        assert bounds and bounds['width'] >= 44 and bounds['height'] >= 44
    await dialog.get_by_role('button', name='Schließen', exact=True).click()
