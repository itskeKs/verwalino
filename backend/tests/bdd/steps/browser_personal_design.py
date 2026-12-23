"""Persist personal appearance through the real settings and navigation."""
from urllib.parse import urlsplit

from playwright.async_api import expect
from pytest_bdd import given, then, when

from tests.bdd.steps.browser_common import browser_step, navigation_bar_width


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
    for width in (navigation_bar_width(), 1280):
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


async def password_targets(page):
    await page.get_by_role('button', name='Passwort ändern', exact=True).click()
    dialog = page.get_by_role('dialog')
    await expect(dialog).to_be_visible()
    for button in await dialog.get_by_role('button').all():
        bounds = await button.bounding_box()
        assert bounds and bounds['width'] >= 44 and bounds['height'] >= 44
    await dialog.get_by_role('button', name='Schließen', exact=True).click()
