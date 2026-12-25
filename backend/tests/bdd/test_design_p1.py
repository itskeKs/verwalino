"""Master data and declaration import design walk."""
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, scenarios, then

from tests.bdd.steps.browser_common import browser_step, choose, confirm_in_app, value_cell
from tests.bdd.steps.browser_design_audit import audit

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p1.feature"))


@given("the rental unit and tenant are selected for the design walk")
def rental_records(world):
    world.data.update(unit=world.data["units"][0], person=str(world.data["people"][0].id))


@given("two documents are attached to the property, the unit and the person")
def attached_documents(world):
    """A list of one entry has no gap between entries to check; two entries per page put the gap under the design checks."""
    data = world.data
    pdf = b"%PDF-1.4\n% Synthetic document for the design walk\n%%EOF\n"
    for parent in ({}, {"unit_id": data["unit"]["id"]}, {"person_id": data["person"]}):
        for number in (1, 2):
            response = world.act("POST", "/api/attachments", data={"property_id": data["property"]["id"], **parent},
                                 files={"file": (f"Beleg-{number}.pdf", pdf + str(number).encode(), "application/pdf")})
            assert response.status_code == 201, world.describe_response()


@then("the master data rows remain visible while scrolling")
@browser_step
async def check_rows(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit(f"/personen/{data['person']}")
    await page.get_by_role("button", name="Löschung beantragen (Art. 17)").click()
    failures = await audit(page, "dialog footer rhythm touching overflow")
    assert not failures, failures
    await confirm_in_app(page, "Löschung beantragen", accept=False)
    await unobscured(page.get_by_role("rowheader", name="Vorname", exact=True))
    await browser_world.visit(f"/objekte/{data['property']['id']}/einheiten/{data['unit']['id']}")
    await unobscured(page.get_by_role("rowheader", name="Fläche", exact=True))
    await unobscured(value_cell(page, data["people"][0].name).first)
    await page.get_by_role("button", name="+ Mietvertrag", exact=True).click()
    # The form preselects the organization's first tenant, and a shared installation keeps the tenants of earlier runs.
    tenant = page.get_by_role("combobox", name="Mieter *", exact=True)
    await choose(tenant, label=data["people"][0].name)
    await expect(tenant).to_contain_text(data["people"][0].name)


async def unobscured(cell):
    await expect(cell).to_be_visible()
    assert await cell.evaluate("""cell => {
        cell.scrollIntoView({block:'center', behavior:'instant'});
        const r = cell.getBoundingClientRect();
        return cell.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
    }""")


@then("the ready declaration summary passes the dialog checks")
@browser_step
async def check_summary(browser_world):
    page = browser_world.page
    pending = page.locator("article.declaration-candidate").filter(
        has=page.locator('[aria-label="Prüfstatus: Offen"]'))
    await expect(pending.first).to_be_visible()
    while await pending.count():
        count = await pending.count()
        await pending.first.get_by_role("button", name="Akzeptieren", exact=True).click()
        await expect(pending).to_have_count(count - 1)
    opener = page.get_by_role("button", name="Übernahme vorbereiten", exact=True)
    await opener.click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    failures = await audit(page, "dialog footer font colour radius height rhythm touching equal bounds overflow textsize codes decimals")
    assert not failures, failures
    await page.keyboard.press("Escape")
    await expect(opener).to_be_focused()
