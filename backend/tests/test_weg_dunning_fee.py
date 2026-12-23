"""Reminder fees of owner notices are held per WEG property and level, with the date of the owners' resolution (#1054).

The world is the levy fixture of the special-levy tests: two WEG properties of one organization, an owner whose share of a
levy of 10000.00 is 3000.00 in the first and 7000.00 in the second (the owner of the other tests of the file). The fees are
what the organization charges tenants (0.00 / 2.50 / 2.50) and must not reach an owner notice: every expected amount
below is written by hand from the rule "principal + interest + fee of the property and level, 0.00 where none is held".
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pdfplumber
import pytest
from sqlalchemy import text

from app.engine.booking_day import booking_date
from tests.test_m7_dunning import (
    DUNNING_DEFAULT_SETTINGS, LEVY_JUNE, _grant_levy_actor, _second_weg, _weg_notice,
    isolated_batch_seed as isolated_batch_seed, levy_db as levy_db, levy_fixture as levy_fixture, rent_db as rent_db,
    rent_world as rent_world, scope_seed as scope_seed, worker_tenant as worker_tenant)
from tests.test_special_levy import client, create

pytestmark = pytest.mark.asyncio

RESOLVED = "2026-03-12"


async def hold(api, property_id, *fees, status=200):
    """Hold (level, amount, resolved_on) triples for a property; the answer is the held fees by level."""
    answer = await api.put(f"/api/properties/{property_id}/dunning-fees", json={
        "fees": [{"level": level, "amount": amount, "resolved_on": day} for level, amount, day in fees]})
    assert answer.status_code == status, answer.text
    return answer.json()


async def levy_world(levy_db, ids):
    """Both WEGs with their levy of 15 June 2026: 3000.00 for the owner in the first, 7000.00 in the second."""
    await _grant_levy_actor(levy_db, ids)
    other = await _second_weg(levy_db, ids, [(0, 1)])
    return other


async def with_levies(api, ids, other):
    await create(api, ids, due_date="2026-06-15")
    await create(api, other, due_date="2026-06-15", amount="7000.00")


async def test_level_two_without_a_held_fee_carries_no_fee_and_no_resolution_date(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        first = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        second = await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"))
        third = await _weg_notice(api, ids, 0, "2026-06-18", (3, "0.00", "3000.00"), issue=False)
    assert [n["fee_resolved_on"] for n in (first, second, third)] == [None, None, None]


async def test_a_held_fee_of_level_two_is_charged_with_the_date_of_the_resolution(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        assert await hold(api, ids["property"], (2, "5.00", RESOLVED)) == [
            {"level": 2, "amount": "5.00", "resolved_on": RESOLVED}]
        first = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        second = await _weg_notice(api, ids, 0, "2026-06-17", (2, "5.00", "3005.00"))
        # A fee that is held for level 2 only is no fee of level 3.
        third = await _weg_notice(api, ids, 0, "2026-06-18", (3, "0.00", "3000.00"), issue=False)
    assert (first["fee_resolved_on"], second["fee_resolved_on"], third["fee_resolved_on"]) == (None, RESOLVED, None)
    assert (second["principal_amount"], second["interest_amount"]) == ("3000.00", "0.00")


@pytest.mark.parametrize(("resolved_on", "fee", "total", "named_resolution"), [
    ("2026-06-15", "5.00", "3005.00", "2026-06-15"),
    ("2026-06-16", "5.00", "3005.00", "2026-06-16"),
    ("2026-06-17", "0.00", "3000.00", None),
    ("2026-12-01", "0.00", "3000.00", None),
])
async def test_a_held_fee_applies_from_its_resolution_date_inclusive(
        levy_db, levy_fixture, resolved_on, fee, total, named_resolution):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await hold(api, ids["property"], (1, "5.00", resolved_on))
        notice = await _weg_notice(api, ids, 0, "2026-06-16", (1, fee, total), issue=False)
    assert notice["fee_resolved_on"] == named_resolution


async def test_each_level_has_its_own_resolution_date(levy_db, levy_fixture):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await hold(api, ids["property"], (1, "1.50", "2026-03-10"), (2, "5.00", "2026-06-20"))
        first = await _weg_notice(api, ids, 0, "2026-06-16", (1, "1.50", "3001.50"))
        before = await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"), issue=False)
        after = await _weg_notice(api, ids, 0, "2026-06-21", (2, "5.00", "3005.00"), issue=False)
    assert (first["fee_resolved_on"], before["fee_resolved_on"], after["fee_resolved_on"]) == (
        "2026-03-10", None, "2026-06-20")


async def test_the_fees_of_level_one_and_level_three_are_charged_at_their_own_level(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, ids["property"], (1, "1.50", "2026-03-10"), (3, "7.25", RESOLVED))
        first = await _weg_notice(api, ids, 0, "2026-06-16", (1, "1.50", "3001.50"))
        # Level 2 has no row although the other levels have: no fee and no date.
        second = await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"))
        third = await _weg_notice(api, ids, 0, "2026-06-18", (3, "7.25", "3007.25"), issue=False)
    assert [n["fee_resolved_on"] for n in (first, second, third)] == ["2026-03-10", None, RESOLVED]


async def test_a_fee_of_zero_held_explicitly_still_names_its_resolution(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, ids["property"], (1, "0.00", RESOLVED))
        first = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"), issue=False)
        # The same level of the other WEG holds no row: unknown is not zero, the date shows only where a row exists.
        other_first = await _weg_notice(api, other, 0, "2026-06-16", (1, "0.00", "7000.00"), issue=False)
    assert (first["fee_resolved_on"], other_first["fee_resolved_on"]) == (RESOLVED, None)


async def test_a_held_zero_fee_is_named_only_from_its_resolution_date(levy_db, levy_fixture):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with client(ids, "actor") as api:
        await create(api, ids, due_date="2026-06-15")
        await hold(api, ids["property"], (1, "0.00", "2026-12-01"))
        notice = await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"), issue=False)
    assert notice["fee_resolved_on"] is None


async def test_the_fee_of_another_weg_property_never_applies(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, other["property"], (2, "9.00", "2026-04-01"))
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        own = await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"), issue=False)
        await _weg_notice(api, other, 0, "2026-06-16", (1, "0.00", "7000.00"))
        theirs = await _weg_notice(api, other, 0, "2026-06-17", (2, "9.00", "7009.00"), issue=False)
    assert (own["fee_resolved_on"], theirs["fee_resolved_on"]) == (None, "2026-04-01")


@pytest.mark.parametrize(("resolved_on", "fee", "total", "named_resolution"), [
    (RESOLVED, "5.00", "3012.73", RESOLVED),
    ("2026-07-01", "0.00", "3007.73", None),
])
async def test_interest_and_a_fee_in_force_add_up_to_the_total_without_interest_on_the_fee(
        levy_db, levy_fixture, resolved_on, fee, total, named_resolution):
    # 3000.00 due on 15 June, interest from 16 June through 30 June = 15 days at the base rate of the first half of 2026
    # (1.27 %) plus 5 points = 6.27 %: 3000.00 x 6.27 x 15 / 36500 = 7.7301, so 7.73. Only a fee in force adds 5.00.
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, ids["property"], (1, "5.00", resolved_on))
        settings = await api.put("/api/dunning/settings", json={**DUNNING_DEFAULT_SETTINGS, "default_interest_enabled": True})
        assert settings.status_code == 200, settings.text
        try:
            notice = await _weg_notice(api, ids, 0, "2026-06-30", (1, fee, total), issue=False)
        finally:
            assert (await api.put("/api/dunning/settings", json=DUNNING_DEFAULT_SETTINGS)).status_code == 200
    assert (notice["principal_amount"], notice["interest_amount"], notice["fee_resolved_on"]) == (
        "3000.00", "7.73", named_resolution)


@pytest.mark.parametrize("resolved_on", [RESOLVED, "2026-12-01"])
async def test_the_free_override_fee_of_an_owner_notice_still_wins_and_names_no_resolution(
        levy_db, levy_fixture, resolved_on):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, ids["property"], (1, "5.00", resolved_on))
        answer = await api.post("/api/dunning/owner", json={
            "unit_id": str(ids["units"][0]), "period_start": LEVY_JUNE[0], "period_end": LEVY_JUNE[1],
            "reference_date": "2026-06-16", "accounting_scope_id": str(ids["scope"]), "override_fee": "4.00"})
        assert answer.status_code == 201, answer.text
        notice = answer.json()
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (1, "4.00", "3004.00")
    # The fee of this notice is not the resolved one, so no resolution is named for it.
    assert notice["fee_resolved_on"] is None


def pdf_text(content):
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        return "\n".join(page.extract_text() for page in pdf.pages)


async def test_the_issued_notice_and_its_pdf_name_the_resolution_and_a_later_change_moves_nothing(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await hold(api, ids["property"], (2, "5.00", RESOLVED))
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        draft = await _weg_notice(api, ids, 0, "2026-06-17", (2, "5.00", "3005.00"), issue=False)
        # The owners resolve another fee afterwards: the draft holds the amounts and the date it was made with.
        await hold(api, ids["property"], (2, "8.00", "2026-06-20"))
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        notice = issued.json()
        assert (notice["fee_amount"], notice["total_amount"], notice["fee_resolved_on"]) == ("5.00", "3005.00", RESOLVED)
        text_of_pdf = pdf_text((await api.get(f"/api/dunning/{draft['id']}/pdf")).content)
        # Level 3 holds no row, whatever level 2 was replaced by.
        later = await _weg_notice(api, ids, 0, "2026-06-18", (3, "0.00", "3000.00"), issue=False)
    assert "Mahngebühr (Beschluss vom 12.03.2026)" in text_of_pdf and "5,00 EUR" in text_of_pdf
    assert "(Stufe 2)" not in text_of_pdf and "20.06.2026" not in text_of_pdf
    assert later["fee_resolved_on"] is None


async def test_a_draft_from_before_the_change_keeps_its_fee_and_its_label_when_it_is_issued(levy_db, levy_fixture):
    ids = levy_fixture
    other = await levy_world(levy_db, ids)
    async with client(ids, "actor") as api:
        await with_levies(api, ids, other)
        await _weg_notice(api, ids, 0, "2026-06-16", (1, "0.00", "3000.00"))
        draft = await _weg_notice(api, ids, 0, "2026-06-17", (2, "0.00", "3000.00"), issue=False)
        # What the code before the change stored for this level: the organization's fee, no resolution.
        await levy_db.execute(text(
            "UPDATE dunning_notice SET fee_amount=2.50, total_amount=3002.50 WHERE id=:id"), {"id": draft["id"]})
        await levy_db.commit()
        await hold(api, ids["property"], (2, "5.00", RESOLVED))
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        notice = issued.json()
        text_of_pdf = pdf_text((await api.get(f"/api/dunning/{draft['id']}/pdf")).content)
    assert (notice["fee_amount"], notice["total_amount"], notice["fee_resolved_on"]) == ("2.50", "3002.50", None)
    assert "Mahngebühr (Stufe 2)" in text_of_pdf and "Beschluss" not in text_of_pdf


async def test_the_held_fees_are_listed_by_level_and_a_new_amount_replaces_the_row_and_is_audited(levy_db, levy_fixture):
    ids = levy_fixture
    async with client(ids, "actor") as api:
        listed = await api.get(f"/api/properties/{ids['property']}/dunning-fees")
        assert (listed.status_code, listed.json()) == (200, [])
        await hold(api, ids["property"], (3, "7.25", RESOLVED), (2, "5.00", "2026-03-10"))
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == [
            {"level": 2, "amount": "5.00", "resolved_on": "2026-03-10"},
            {"level": 3, "amount": "7.25", "resolved_on": RESOLVED}]
        # Level 2 is replaced, level 3 stays untouched, and the amount may be typed with a comma.
        assert await hold(api, ids["property"], (2, "6,50", "2026-05-02")) == [
            {"level": 2, "amount": "6.50", "resolved_on": "2026-05-02"},
            {"level": 3, "amount": "7.25", "resolved_on": RESOLVED}]
        # A reader that may only read sees the fees.
        async with client(ids, "readonly") as reader:
            assert len((await reader.get(f"/api/properties/{ids['property']}/dunning-fees")).json()) == 2
    rows = (await levy_db.execute(text(
        "SELECT count(*) FROM weg_dunning_fee WHERE organization_id=:org AND property_id=:property"), ids)).scalar_one()
    assert rows == 2
    events = (await levy_db.execute(text(
        "SELECT payload_diff FROM audit_event WHERE organization_id=:org AND entity_type='weg_dunning_fee' "
        "AND action='weg_dunning_fee.saved' AND payload_diff->>'property_id'=:property AND (payload_diff->>'level')::int=2 "
        "ORDER BY occurred_at, id"), {**ids, "property": str(ids["property"])})).scalars().all()
    assert [(e["old_amount"], e["amount"], e["old_resolved_on"], e["resolved_on"]) for e in events] == [
        (None, "5.00", None, "2026-03-10"), ("5.00", "6.50", "2026-03-10", "2026-05-02")]


@pytest.mark.parametrize("amount", ["-1.00", "5.001", "5.0.0", "abc", "", "1000000000000.00", "1e2"])
async def test_an_amount_that_is_negative_or_has_three_decimals_is_refused_with_a_german_sentence(
        levy_db, levy_fixture, amount):
    ids = levy_fixture
    async with client(ids, "actor") as api:
        refused = await hold(api, ids["property"], (2, amount, RESOLVED), status=422)
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == []
    assert refused["detail"]["code"] == "weg_dunning_fee_amount"
    assert refused["detail"]["message"] == (
        "Mahngebühr Stufe 2: Bitte einen Betrag ab 0,00 € mit höchstens zwei Nachkommastellen eingeben.")


async def test_a_level_outside_one_to_three_and_a_repeated_level_are_refused_and_nothing_is_saved(levy_db, levy_fixture):
    ids = levy_fixture
    async with client(ids, "actor") as api:
        too_high = await hold(api, ids["property"], (2, "5.00", RESOLVED), (4, "5.00", RESOLVED), status=422)
        twice = await hold(api, ids["property"], (2, "5.00", RESOLVED), (2, "6.00", RESOLVED), status=422)
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == []
    assert too_high["detail"] == {"code": "weg_dunning_fee_level", "message": "Mahnstufe: Bitte 1, 2 oder 3 angeben."}
    assert twice["detail"] == {"code": "weg_dunning_fee_level",
                               "message": "Mahnstufe 2: Jede Stufe darf nur einmal angegeben werden."}


@pytest.mark.parametrize("future", ["2099-01-01", "tomorrow"])
async def test_a_future_resolution_date_is_refused_and_no_fee_or_audit_event_is_written(levy_db, levy_fixture, future):
    ids = levy_fixture
    if future == "tomorrow":
        future = (booking_date(datetime.now(timezone.utc)) + timedelta(days=1)).isoformat()
    async with client(ids, "actor") as api:
        refused = await hold(api, ids["property"], (1, "1.00", RESOLVED), (2, "5.00", future), status=422)
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == []
    assert refused["detail"] == {
        "code": "weg_dunning_fee_resolved_on",
        "message": "Beschluss vom (Stufe 2): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen.",
    }
    events = await levy_db.scalar(text(
        "SELECT count(*) FROM audit_event WHERE organization_id=:org AND entity_type='weg_dunning_fee' "
        "AND payload_diff->>'property_id'=:property"), {**ids, "property": str(ids["property"])})
    assert events == 0


async def test_the_current_german_calendar_date_can_be_held_as_the_resolution_date(levy_db, levy_fixture):
    ids = levy_fixture
    today = booking_date(datetime.now(timezone.utc)).isoformat()
    expected = [{"level": 1, "amount": "5.00", "resolved_on": today}]
    async with client(ids, "actor") as api:
        assert await hold(api, ids["property"], (1, "5.00", today)) == expected
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == expected


async def test_an_unknown_property_returns_not_found_before_the_resolution_date_is_checked(levy_db, levy_fixture):
    async with client(levy_fixture, "actor") as api:
        await hold(api, uuid.uuid4(), (1, "5.00", "2099-01-01"), status=404)


async def test_a_held_future_date_must_be_corrected_before_its_level_is_saved_again(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.execute(text(
        "INSERT INTO weg_dunning_fee(organization_id,property_id,level,amount,resolved_on) "
        "VALUES (:org,:property,3,7.25,'2099-01-01')"), ids)
    await levy_db.commit()
    legacy = {"level": 3, "amount": "7.25", "resolved_on": "2099-01-01"}
    async with client(ids, "actor") as api:
        refused = await hold(api, ids["property"], (2, "5.00", RESOLVED), (3, "7.25", "2099-01-01"), status=422)
        assert refused["detail"] == {
            "code": "weg_dunning_fee_resolved_on",
            "message": "Beschluss vom (Stufe 3): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen.",
        }
        assert (await api.get(f"/api/properties/{ids['property']}/dunning-fees")).json() == [legacy]
        assert await hold(api, ids["property"], (2, "5.00", RESOLVED)) == [
            {"level": 2, "amount": "5.00", "resolved_on": RESOLVED}, legacy]


async def test_only_a_weg_property_holds_fees_and_only_an_administrator_changes_them(levy_db, levy_fixture):
    ids = levy_fixture
    await levy_db.execute(text("UPDATE property SET management_type='MIET' WHERE id=:other_property"), ids)
    await levy_db.commit()
    async with client(ids, "actor") as api:
        refused = await hold(api, ids["other_property"], (2, "5.00", RESOLVED), status=422)
    assert refused["detail"] == {
        "code": "weg_dunning_fee_property",
        "message": "Mahngebühren nach Beschluss der Eigentümer gibt es nur bei Objekten der Verwaltungsart WEG oder MISCH."}
    async with client(ids, "clerk") as clerk:
        assert (await clerk.put(f"/api/properties/{ids['property']}/dunning-fees", json={
            "fees": [{"level": 2, "amount": "5.00", "resolved_on": RESOLVED}]})).status_code == 403
    async with client(ids, "readonly") as reader:
        assert (await reader.put(f"/api/properties/{ids['property']}/dunning-fees", json={
            "fees": [{"level": 2, "amount": "5.00", "resolved_on": RESOLVED}]})).status_code == 403


async def test_a_tenant_notice_keeps_the_fee_of_the_organization_whatever_a_property_holds(isolated_batch_seed, rent_db):
    from tests.test_m7_dunning import TestDunningImmutability, TestT35Interest, _set_org

    client_a, seed = isolated_batch_seed
    await _set_org(rent_db, seed["org_a_id"])
    await TestDunningImmutability()._insert_issued(rent_db, seed)
    await rent_db.execute(text(
        "INSERT INTO weg_dunning_fee(organization_id,property_id,level,amount,resolved_on) "
        "VALUES (:org,:property,2,9.00,'2026-03-12')"), {"org": seed["org_a_id"], "property": seed["prop_m7"]})
    await rent_db.commit()
    body = TestT35Interest.tenant_body(seed)
    del body["override_fee"]
    response = await client_a.post("/api/dunning/tenant", json=body)
    assert response.status_code == 201, response.text
    notice = response.json()
    # The level 2 fee of the organization (2.50), not the 9.00 that the property holds for its owners.
    assert (notice["level"], notice["fee_amount"], notice["fee_resolved_on"]) == (2, "2.50", None)
