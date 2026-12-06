"""Bind features/dunning_owner_creditor.feature: the creditor an issued owner notice names."""
import io
from pathlib import Path

import pdfplumber
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.special_levy import levy_payload
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "dunning_owner_creditor.feature"))


@given("a roof repair levy of 5000 euros falls due on 15 June 2026")
def june_levy(world, period_data_cleanup):
    # An organization with special levies answers no unscoped statement read, so the records of
    # this scenario are released at its end for the features that run after it.
    create(world, "/api/special-levies", {
        **levy_payload(world), "amount": "5000.00", "due_date": "2026-06-15",
        "resolution_id": world.data["levy_resolution"]["id"]})


@when(parsers.parse("the manager issues a notice for Anna's June levy arrears as of {day:d} June 2026"))
def issue_june_notice(world, day):
    created = world.act("POST", "/api/dunning/owner", json={
        "owner_profile_id": world.data["levy_owners"][0]["id"], "period_start": "2026-06-01",
        "period_end": "2026-06-30", "reference_date": f"2026-06-{day:02d}",
        "accounting_scope_id": world.data["scope"]["id"]})
    assert created.status_code == 201, world.describe_response()
    issued = world.act("POST", f"/api/dunning/{created.json()['id']}/issue")
    assert issued.status_code == 200, world.describe_response()
    world.data["issued_notice"] = issued.json()


@then(parsers.parse('the issued PDF names "{creditor}" as creditor, represented by "{representative}"'))
def pdf_names_creditor(world, creditor, representative):
    answer = world.act("GET", f"/api/dunning/{world.data['issued_notice']['id']}/pdf")
    assert answer.status_code == 200, world.describe_response()
    with pdfplumber.open(io.BytesIO(answer.content)) as pdf:
        text = " ".join(" ".join((page.extract_text() or "").split()) for page in pdf.pages)
    assert creditor in text, text
    assert f"vertreten durch {representative}" in text, text
    assert "Anna Berg" in text, text
