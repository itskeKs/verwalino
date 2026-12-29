"""Compare the rendered field cascade in both application frames."""
import re
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, resize_window
from tests.bdd.steps.browser_setup import rental
from tests.bdd.steps.special_levy import prepare_levy_form, roof_repair
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

scenarios(str(Path(__file__).resolve().parents[3] / "features/select_browser.feature"))


async def same_field(trigger, reference):
    metrics = """element => {
        const s = getComputedStyle(element);
        return [s.fontSize, s.lineHeight, s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft,
                s.borderRadius, s.borderTopColor, s.borderRightColor, s.borderBottomColor, s.borderLeftColor,
                s.backgroundColor, element.getBoundingClientRect().height];
    }"""
    await expect(trigger).to_be_visible()
    await expect(reference).to_be_visible()
    actual, expected = await trigger.evaluate(metrics), await reference.evaluate(metrics)
    assert actual[:-1] == expected[:-1], (trigger, actual, expected)
    assert abs(actual[-1] - expected[-1]) <= 0.5, (trigger, actual, expected)


@then(parsers.parse("selects match the surrounding text fields at {width:d} pixels"))
@browser_step
async def matching_fields(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 900)
    await page.mouse.move(0, 0)
    await browser_world.visit("/kosten")
    await button(page, "+ Neue Kostenposition").click()
    await same_field(page.locator(".form-grid .ui-select-trigger").first, page.get_by_placeholder("700,00").first)

    await browser_world.visit("/zahlungen")
    await button(page, "+ Neue Zahlung").click()
    amount = page.get_by_placeholder("700,00", exact=True)
    await same_field(page.locator(".form-grid .ui-select-trigger").first, amount)
    # The compact filter bar contains only selects. Use the same page's text field.
    await same_field(page.get_by_role("combobox", name="Statusfilter", exact=True), amount)

    await browser_world.visit("/einstellungen")
    await same_field(page.locator("#ai-provider"), page.locator("#ai-timeout"))

    await browser_world.visit("/")
    scope = page.locator(".today-scope")
    # The deadline context can open the disclosure between the check and the click.
    deadlines = page.get_by_role("link", name=re.compile(r"^(Frist|Fristen) überfällig")).locator("strong")
    await expect(deadlines).not_to_have_text("…")
    if not await scope.evaluate("details => details.open"):
        await scope.locator("summary").click()
    await same_field(scope.get_by_role("combobox"), scope.get_by_role("searchbox"))


async def clear_caption(trigger):
    await expect(trigger).to_be_visible()
    await expect(trigger).to_be_enabled()
    await trigger.focus()
    metrics = await trigger.evaluate("""element => {
        const field = element.closest('.ui-select');
        const label = element.labels[0];
        const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
        const rects = [];
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (field.contains(node) || !node.textContent.trim()) continue;
            const range = document.createRange();
            range.setStart(node, node.textContent.search(/\\S/));
            range.setEnd(node, node.textContent.trimEnd().length);
            rects.push(...range.getClientRects());
        }
        const control = element.getBoundingClientRect();
        const captionRight = Math.max(...rects.map(rect => rect.right));
        const captionBottom = Math.max(...rects.map(rect => rect.bottom));
        const beside = captionRight <= control.left && captionBottom > control.top;
        const captionTop = Math.min(...rects.map(rect => rect.top));
        // Separately associated captions and value text share a baseline when
        // their typography matches. A wrapping label uses an anonymous flex item.
        const value = element.querySelector('.ui-select-value');
        function baseline(parent) {
            const marker = document.createElement('span');
            marker.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
            parent.prepend(marker);
            const y = marker.getBoundingClientRect().top;
            marker.remove();
            return y;
        }
        const sameFont = getComputedStyle(label).fontSize === getComputedStyle(value).fontSize;
        return {
            ring: getComputedStyle(element).outlineStyle === 'none' ? 0
                : parseFloat(getComputedStyle(element).outlineWidth) + parseFloat(getComputedStyle(element).outlineOffset),
            gap: beside ? control.left - captionRight : control.top - captionBottom,
            center: beside ? Math.abs((captionTop + captionBottom - control.top - control.bottom) / 2) : null,
            baseline: beside && !label.contains(field) && sameFont ? Math.abs(baseline(label) - baseline(value)) : null,
            beside,
        };
    }""")
    assert metrics['ring'] <= 0, metrics
    assert abs(metrics['gap'] - (12 if metrics['beside'] else 6)) <= 0.5, (trigger, metrics)
    if metrics['beside']:
        assert metrics['center'] <= 0.5, (trigger, metrics)
        if metrics['baseline'] is not None:
            assert metrics['baseline'] <= 1, (trigger, metrics)


@then(parsers.parse("visible select captions keep clear of the focus ring at {width:d} pixels"))
@browser_step
async def caption_spacing(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 900)
    await browser_world.visit("/berichte")
    await clear_caption(page.get_by_role("combobox", name="Objekt *", exact=True))

    await browser_world.visit("/zahlungen")
    await button(page, "+ Neue Zahlung").click()
    await clear_caption(page.get_by_role("combobox", name="Bankkonto *", exact=True))
    await clear_caption(page.get_by_role("combobox", name="Zahlungstyp *", exact=True))

    await browser_world.visit("/einstellungen")
    await clear_caption(page.get_by_role("combobox", name="Anbieter", exact=True))


@given("a rental unit and a WEG property are ready for caption checks")
def caption_properties(world, seed_data, period_data_cleanup):
    rental(world, seed_data)
    world.data['caption_rental'] = (world.data['property']['id'], world.data['units'][0]['id'])
    roof_repair(world, seed_data)


async def stacked_captions(container, expected_fields):
    """All visible ordinary fields have the same measured label gap and wrapper width."""
    await expect(container).to_be_visible()
    for name in expected_fields:
        await expect(container.get_by_label(name, exact=True)).to_be_visible()
    metrics = await container.evaluate("""root => {
        // A search with a choice has one caption, its legend: it stands above the first of its two fields.
        const group = field => field.closest('.search-choice, .property-selector');
        const fields = Array.from(root.querySelectorAll('input:not([type="checkbox"]):not([type="radio"]):not([type="hidden"]), textarea, .ui-select-trigger'))
            .filter(field => field.getClientRects().length);
        const captioned = field => field.labels?.length
            || group(field)?.querySelector('input, .ui-select-trigger') === field;
        const second = fields.filter(field => !captioned(field) && group(field)).length;
        return { second, fields: fields
            .filter(captioned)
            .map(field => {
                const label = field.labels?.[0] ?? group(field).querySelector(':scope > legend');
                const wrapper = field.closest('.ui-select') || field;
                const range = document.createRange();
                const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
                const rects = [];
                for (let node = walker.nextNode(); node; node = walker.nextNode()) {
                    if (wrapper.contains(node) || !node.textContent.trim()) continue;
                    range.setStart(node, node.textContent.search(/\\S/));
                    range.setEnd(node, node.textContent.trimEnd().length);
                    rects.push(...range.getClientRects());
                }
                const box = field.getBoundingClientRect();
                const parent = wrapper.parentElement.getBoundingClientRect();
                return {
                    name: label.textContent.trim().slice(0, 100),
                    gap: box.top - Math.max(...rects.map(rect => rect.bottom)),
                    width: box.width, available: parent.width,
                };
            }) };
    }""")
    assert len(metrics["fields"]) + metrics["second"] >= len(expected_fields), (expected_fields, metrics)
    for field in metrics["fields"]:
        assert abs(field['gap'] - 6) <= 0.5, field
        assert abs(field['width'] - field['available']) <= 0.5, field


@then(parsers.parse("all captions in mixed-field forms use one layout at {width:d} pixels"))
@browser_step
async def mixed_field_captions(browser_world, width):
    b, page = browser_world, browser_world.page
    await resize_window(page, width, 900)
    await b.visit('/einstellungen')
    await expect(page.locator('#ai-provider')).to_be_visible()
    await stacked_captions(page.locator('#ai-provider').locator('xpath=ancestor::fieldset'), [
        'Anbieter', 'Zeitlimit pro Anfrage in Sekunden (optional)', 'API-Schlüssel',
        'Dokumente einlesen', 'Informationen extrahieren', 'Monatliches Limit in USD (optional)',
    ])

    property_id, unit_id = b.world.data['caption_rental']
    await b.visit(f'/objekte/{property_id}/einheiten/{unit_id}')
    await button(page, '+ Mietvertrag').click()
    lease_form = page.locator('form').filter(has=page.get_by_role('combobox', name='Vorauszahlungsart'))
    await stacked_captions(lease_form, [
        'Mieter *', 'Vertragsbeginn *', 'Vertragsende', 'Kaltmiete (EUR) *', 'Vorauszahlungsart',
        'Betriebskosten-Vorauszahlung (EUR) *', 'Heizkosten-Vorauszahlung (EUR) *', 'Kaution (EUR)', 'Notizen',
    ])
    picker = await lease_form.get_by_role('combobox', name='Vorauszahlungsart').bounding_box()
    sibling = await lease_form.get_by_label('Kaltmiete (EUR) *', exact=True).bounding_box()
    assert abs(picker['width'] - sibling['width']) <= 0.5, (picker, sibling)
    await button(page, 'Abbrechen').click()
    for action, title, fields in [
        ('Miete ändern ab …', 'Miete ändern', [
            'Gültig ab', 'Kaltmiete (EUR)', 'Vorauszahlungsart',
            'Betriebskosten-Vorauszahlung (EUR)', 'Heizkosten-Vorauszahlung (EUR)',
        ]),
        ('Staffelmiete anlegen', 'Staffelmiete anlegen', [
            'Erste Erhöhung ab', 'Erhöhungsart', 'Erhöhung (EUR)', 'Intervall (Monate)', 'Anzahl Erhöhungen',
        ]),
    ]:
        await button(page, action).click()
        dialog = page.get_by_role('dialog', name=title, exact=True)
        await stacked_captions(dialog.locator('form'), fields)
        await button(dialog, 'Abbrechen').click()

    await b.visit('/wirtschaftsplaene')
    await button(page, 'Plan aus Vorjahres-Ist').click()
    previous_plan = page.get_by_role('region', name='Plan aus Vorjahres-Ist')
    plan_property = previous_plan.get_by_role('combobox', name='Objekt für Vorjahresplan')
    plan_year = previous_plan.get_by_label('Zieljahr', exact=True)
    await b.select('Objekt für Vorjahresplan', b.world.data['property']['id'], previous_plan)
    await clear_caption(plan_property)
    property_box, year_box = await plan_property.bounding_box(), await plan_year.bounding_box()
    if width == 1280:
        assert abs(property_box['y'] + property_box['height'] / 2 - year_box['y'] - year_box['height'] / 2) <= 0.5
    else:
        assert abs(property_box['width'] - year_box['width']) <= 0.5
    form = await prepare_levy_form(b, width)
    await stacked_captions(form, [
        'Abrechnungskreis der Sonderumlage suchen', 'Abrechnungskreis der Sonderumlage',
        'Beschluss *', 'Betrag (EUR) *', 'Fällig am *',
    ])
    if width == 1280:
        filter_card = page.get_by_role('combobox', name='WEG-Objekt *', exact=True).locator('xpath=ancestor::div[contains(@class, "select-caption-grid")][1]')
        await clear_caption(filter_card.get_by_role('combobox', name='WEG-Objekt *', exact=True))
        # The filter is one stacked card: the refresh action sits below the fields, on the left edge of the property field.
        first = await filter_card.get_by_role('combobox', name='WEG-Objekt *', exact=True).bounding_box()
        refresh = await button(filter_card, 'Aktualisieren').bounding_box()
        assert refresh['y'] >= first['y'] + first['height'] and abs(first['x'] - refresh['x']) <= 0.5


async def document_fits_viewport(page):
    height, viewport = await page.evaluate("[document.scrollingElement.scrollHeight, window.innerHeight]")
    assert height <= viewport, (height, viewport)


@then(parsers.parse("opening a select below the fold keeps document height at {width:d} pixels"))
@browser_step
async def document_height_stable(browser_world, width):
    page = browser_world.page
    # Short enough that the first select of the settings page starts below the fold.
    await resize_window(page, width, 400)
    await browser_world.visit("/einstellungen")
    trigger = page.get_by_role("combobox", name="Anbieter", exact=True)
    await expect(trigger).to_be_visible()
    box = await trigger.bounding_box()
    assert box["y"] >= page.viewport_size["height"], box
    await document_fits_viewport(page)
    await trigger.click()
    await expect(page.get_by_role("listbox")).to_be_visible()
    await document_fits_viewport(page)
    await trigger.press("Escape")
    await expect(page.get_by_role("listbox")).to_have_count(0)
    await document_fits_viewport(page)


@then("clicking the Status select in a shallow viewport does not scroll the document")
@browser_step
async def cramped_select(browser_world):
    page = browser_world.page
    await resize_window(page, 1280, 900)
    await browser_world.visit("/aufgaben")
    trigger = page.get_by_role("combobox", name="Status", exact=True)
    await expect(trigger).to_be_visible()
    top = await page.locator(".app-main").evaluate("e => e.getBoundingClientRect().top")
    await resize_window(page, 1280, round(top) + 80)
    await trigger.evaluate(
        """element => {
            const main = element.closest('.app-main');
            main.scrollTop += element.getBoundingClientRect().top - main.getBoundingClientRect().top - 8;
        }"""
    )
    box = await trigger.bounding_box()
    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    await expect(trigger).to_be_focused()
    assert await page.evaluate("window.scrollY") == 0
