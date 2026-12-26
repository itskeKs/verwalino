"""Journey regression for genuinely missing financial detail records."""
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import scenarios, when, then

scenarios(str(Path(__file__).resolve().parents[3] / "features/journeys/missing_weg_objects.feature"))


@when("I open a missing payment, economic plan and WEG settlement on desktop and phone", target_fixture="missing_views")
def missing_views(browser_world):
    b = browser_world

    async def visit_missing():
        views = []
        for width in (1280, 360):
            await b.page.set_viewport_size({"width": width, "height": 900})
            for route, message in (
                ("zahlungen", "Zahlung nicht gefunden."),
                ("wirtschaftsplaene", "Wirtschaftsplan nicht gefunden."),
                ("weg-abrechnungen", "WEG-Abrechnung nicht gefunden."),
            ):
                await b.visit(f"/{route}/00000000-0000-0000-0000-000000000000")
                # The payment page tells it in a notice (#1515), next to „Erneut laden“; the plan and the statement
                # still use a plain error line.
                alert = b.page.get_by_role("alert").locator("p") if route == "zahlungen" else b.page.locator("p.error-text")
                await expect(alert).to_have_text(message)
                assert await b.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                views.append(await alert.inner_text())
                if route == "weg-abrechnungen":
                    context = b.page.get_by_role("region", name="Abrechnungskontext")
                    await expect(context.locator("dd")).to_have_text(["—"] * 4 + ["Nicht verfügbar"])
                    await expect(b.page.get_by_role("button", name="Erneut laden")).to_be_visible()
        return views

    return b.run(visit_missing())


@then("each page explains the missing record in German without a technical error prefix")
def german_missing_views(missing_views):
    assert missing_views == ["Zahlung nicht gefunden.", "Wirtschaftsplan nicht gefunden.",
                             "WEG-Abrechnung nicht gefunden."] * 2


@then("the missing annual statement offers a retry without exposing a previous selection")
def retry_missing_statement(browser_world):
    async def retry():
        page = browser_world.page
        async with page.expect_response(lambda response: "/api/weg-settlements/" in response.url and response.status == 404):
            await page.get_by_role("button", name="Erneut laden").click()
        await expect(page.get_by_role("alert")).to_have_text("WEG-Abrechnung nicht gefunden.")
        await expect(page.get_by_role("region", name="Abrechnungskontext").locator("dd")).to_have_text(["—"] * 4 + ["Nicht verfügbar"])
    browser_world.run(retry())
