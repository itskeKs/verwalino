"""The routes around a rejected correction (issue #991): what can be corrected again, what is refused, what stays frozen.

Which item counts after each order of events is the guard of ``test_countable_cost_chain``; here are the routes.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.test_countable_cost_chain import cost_body, cost_category, new_property, tenant


async def make(client, prop, amount, **extra):
    """A confirmed cost item."""
    created = await client.post("/api/cost-entries", json=cost_body(prop, await cost_category(client), amount, **extra))
    assert created.status_code == 201, created.text
    assert (await client.post(f"/api/cost-entries/{created.json()['id']}/confirm")).status_code == 200
    return created.json()["id"]


async def correct(client, source, **fields):
    return await client.post(f"/api/cost-entries/{source}/correction", json=fields)


async def rejected_correction(client, prop, **fields):
    """A confirmed item of 100,00 (document R-100) and its rejected correction of 80,00 (document R-80)."""
    original = await make(client, prop, "100.00", document_number="R-100", vat_amount="15.97", vat_rate="19.00")
    correction = await correct(client, original, gross_amount="80.00", document_number="R-80", **fields)
    assert correction.status_code == 201, correction.text
    assert (await client.post(f"/api/cost-entries/{correction.json()['id']}/reject")).status_code == 200
    return original, correction.json()["id"]


async def row(session, item):
    return (await session.execute(text("SELECT row_to_json(c)::text FROM cost_entry c WHERE id=:id"), {"id": item})).scalar_one()


@pytest.mark.asyncio
async def test_a_rejected_correction_is_corrected_again_from_the_last_confirmed_content(client_a_admin):
    prop = await new_property(client_a_admin)
    original, rejected = await rejected_correction(client_a_admin, prop)
    again = await correct(client_a_admin, rejected, gross_amount="90.00")
    assert again.status_code == 201, again.text
    new = again.json()
    # Not the rejected content (80,00, R-80): the last confirmed one (R-100, its VAT) with the corrected amount.
    assert (new["status"], new["gross_amount"], new["document_number"], new["vat_amount"], new["vat_rate"]) == (
        "needs_review", "90.00", "R-100", "15.97", "19.00")
    shown = {item: (await client_a_admin.get(f"/api/cost-entries/{item}")).json() for item in (original, rejected)}
    # The pointers: the confirmed item still points at the rejected correction, which points at the new one.
    assert (shown[original]["superseded_by_id"], shown[rejected]["superseded_by_id"]) == (rejected, new["id"])
    assert shown[rejected]["status"] == "rejected" and shown[original]["status"] == "confirmed"
    # The new correction is confirmed like any other and then counts, once.
    assert (await client_a_admin.post(f"/api/cost-entries/{new['id']}/confirm")).status_code == 200
    assert (await client_a_admin.get(f"/api/cost-entries/{original}")).json()["counted_entry_id"] == new["id"]


@pytest.mark.asyncio
async def test_the_confirmed_item_whose_correction_was_rejected_can_be_corrected_again_too(client_a_admin):
    prop = await new_property(client_a_admin)
    original, rejected = await rejected_correction(client_a_admin, prop)
    again = await correct(client_a_admin, original, gross_amount="95.00")
    assert again.status_code == 201, again.text
    assert (await client_a_admin.get(f"/api/cost-entries/{rejected}")).json()["superseded_by_id"] == again.json()["id"]
    assert (await client_a_admin.get(f"/api/cost-entries/{original}")).json()["superseded_by_id"] == rejected


@pytest.mark.asyncio
async def test_no_confirmed_row_changes_when_a_correction_is_rejected_or_corrected_again(client_a_admin, app_rw_session, seed_data):
    """``row_to_json`` of every confirmed row, before and after each step, is the same text."""
    prop = await new_property(client_a_admin)
    original = await make(client_a_admin, prop, "100.00")
    correction = (await correct(client_a_admin, original, gross_amount="80.00")).json()["id"]
    await tenant(app_rw_session, seed_data)
    # The first correction links the original once: the one change a confirmed row may take. From here on it stays.
    frozen = {original: await row(app_rw_session, original)}
    assert (await client_a_admin.post(f"/api/cost-entries/{correction}/reject")).status_code == 200
    again = (await correct(client_a_admin, correction, gross_amount="90.00")).json()["id"]
    assert (await client_a_admin.post(f"/api/cost-entries/{again}/confirm")).status_code == 200
    # The confirmed correction is corrected in its turn, the correction rejected, and corrected once more.
    second = (await correct(client_a_admin, again, gross_amount="95.00")).json()["id"]
    frozen[again] = await row(app_rw_session, again)  # linked once, as the original was
    assert (await client_a_admin.post(f"/api/cost-entries/{second}/reject")).status_code == 200
    third = (await correct(client_a_admin, second, gross_amount="97.00")).json()["id"]
    assert (await client_a_admin.post(f"/api/cost-entries/{third}/confirm")).status_code == 200
    for item, before in frozen.items():
        assert await row(app_rw_session, item) == before, item
    assert (await client_a_admin.get(f"/api/cost-entries/{original}")).json()["counted_entry_id"] == third


@pytest.mark.asyncio
async def test_the_audit_trail_shows_the_rejection_and_the_new_correction(client_a_admin, app_rw_session, seed_data):
    prop = await new_property(client_a_admin)
    original, rejected = await rejected_correction(client_a_admin, prop)
    again = (await correct(client_a_admin, rejected, gross_amount="90.00")).json()["id"]
    await tenant(app_rw_session, seed_data)

    async def trail(item):
        rows = (await app_rw_session.execute(text(
            "SELECT action, CAST(payload_diff AS text) FROM audit_event WHERE entity_type='cost_entry' AND entity_id=:id ORDER BY occurred_at, id"),
            {"id": item})).all()
        return [(action, json.loads(payload)) for action, payload in rows]

    shown = {"cost_entry.created", "cost_entry.rejected", "cost_entry.superseded"}
    assert [action for action, _ in await trail(rejected) if action in shown] == ["cost_entry.created", "cost_entry.rejected", "cost_entry.superseded"]
    assert [payload for action, payload in await trail(rejected) if action == "cost_entry.superseded"] == [{"superseded_by_id": again}]
    created = [payload for action, payload in await trail(again) if action == "cost_entry.created"]
    assert created and created[0]["correction_of"] == original


@pytest.mark.asyncio
async def test_a_correction_that_is_still_open_blocks_the_next_one_with_a_german_refusal(client_a_admin):
    prop = await new_property(client_a_admin)
    original = await make(client_a_admin, prop, "100.00")
    open_one = (await correct(client_a_admin, original, gross_amount="120.00")).json()["id"]
    for target in (original, open_one):
        refused = await correct(client_a_admin, target, gross_amount="130.00")
        assert refused.status_code == 409, (target, refused.text)
    detail = (await correct(client_a_admin, original, gross_amount="130.00")).json()["detail"]
    assert detail["code"] == "cost_correction_open" and "weder bestätigt noch verworfen" in detail["message"]


@pytest.mark.asyncio
async def test_only_the_end_of_a_chain_is_corrected(client_a_admin):
    prop = await new_property(client_a_admin)
    original, rejected = await rejected_correction(client_a_admin, prop)
    again = (await correct(client_a_admin, rejected, gross_amount="90.00")).json()["id"]
    assert (await client_a_admin.post(f"/api/cost-entries/{again}/confirm")).status_code == 200
    # The rejected item in the middle and the replaced original have a confirmed successor: nothing to correct.
    for target in (original, rejected):
        assert (await correct(client_a_admin, target, gross_amount="1.00")).status_code == 409, target
    assert (await correct(client_a_admin, again, gross_amount="97.00")).status_code == 201


@pytest.mark.asyncio
async def test_an_entry_that_was_never_confirmed_is_not_corrected(client_a_admin):
    prop = await new_property(client_a_admin)
    created = (await client_a_admin.post("/api/cost-entries", json=cost_body(prop, await cost_category(client_a_admin), "100.00"))).json()["id"]
    assert (await correct(client_a_admin, created, gross_amount="90.00")).status_code == 409
    assert (await client_a_admin.post(f"/api/cost-entries/{created}/reject")).status_code == 200
    assert (await correct(client_a_admin, created, gross_amount="90.00")).status_code == 409
    # And a rejected entry stays rejected: it is never confirmed.
    assert (await client_a_admin.post(f"/api/cost-entries/{created}/confirm")).status_code == 409


@pytest.mark.asyncio
async def test_a_rejected_correction_of_another_organization_is_not_found(client_a_admin, client_b_admin):
    prop = await new_property(client_a_admin)
    _, rejected = await rejected_correction(client_a_admin, prop)
    assert (await correct(client_b_admin, rejected, gross_amount="90.00")).status_code == 404
    assert (await client_b_admin.get(f"/api/cost-entries/{rejected}")).status_code == 404
