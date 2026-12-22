"""Compare the rendered field cascade in both application frames."""
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, resize_window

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
    deadlines = page.get_by_role("link", name="Fristen überfällig").locator("strong")
    await expect(deadlines).not_to_have_text("…")
    if not await scope.evaluate("details => details.open"):
        await scope.locator("summary").click()
    await same_field(scope.get_by_role("combobox"), scope.get_by_role("searchbox"))


async def clear_caption(trigger):
    await expect(trigger).to_be_visible()
    await expect(trigger).to_be_enabled()
    metrics = await trigger.evaluate("""element => {
        const field = element.closest('.ui-select');
        const label = element.labels[0];
        const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
        const rects = [];
        let first = null;
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (field.contains(node) || !node.textContent.trim()) continue;
            const range = document.createRange();
            range.setStart(node, node.textContent.search(/\\S/));
            range.setEnd(node, node.textContent.trimEnd().length);
            rects.push(...range.getClientRects());
            first ??= node;
        }
        const control = element.getBoundingClientRect();
        const captionRight = Math.max(...rects.map(rect => rect.right));
        const captionBottom = Math.max(...rects.map(rect => rect.bottom));
        const beside = captionRight <= control.left && captionBottom > control.top;
        const value = element.querySelector('.ui-select-value');
        function baseline(parent, before) {
            const marker = document.createElement('span');
            marker.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
            parent.insertBefore(marker, before);
            const y = marker.getBoundingClientRect().top;
            marker.remove();
            return y;
        }
        return {
            gap: beside ? control.left - captionRight : control.top - captionBottom,
            baseline: beside ? Math.abs(baseline(first.parentNode, first) - baseline(value, value.firstChild)) : null,
            beside,
        };
    }""")
    assert metrics['gap'] >= 8, (trigger, metrics)
    if metrics['beside']:
        assert metrics['gap'] >= 12, (trigger, metrics)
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


async def document_fits_viewport(page):
    height, viewport = await page.evaluate("[document.scrollingElement.scrollHeight, window.innerHeight]")
    assert height <= viewport, (height, viewport)


@then(parsers.parse("opening a select below the fold keeps document height at {width:d} pixels"))
@browser_step
async def document_height_stable(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 800)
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
    await resize_window(page, 1280, 140)
    await browser_world.visit("/aufgaben")
    trigger = page.get_by_role("combobox", name="Status", exact=True)
    await expect(trigger).to_be_visible()
    await trigger.evaluate(
        "element => { element.closest('.app-main').scrollTop += element.getBoundingClientRect().top - 73; }"
    )
    box = await trigger.bounding_box()
    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    await expect(trigger).to_be_focused()
    assert await page.evaluate("window.scrollY") == 0
