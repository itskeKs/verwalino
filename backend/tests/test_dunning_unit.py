"""One owner notice per unit for all its owners (issue #1127, part D of #1051).

The example of the cut: a WEG with three units, a Wirtschaftsplan 2026 of 1.200,00 EUR by MEA and a Hausgeld of 40,00 EUR a
month for unit 1 (Anna Albers alone), 40,00 EUR for unit 2 (Bernd Brandt and Carla Brandt, one party) and 20,00 EUR for unit 3
(Bernd Brandt alone). The ledger rules: nobody pays a share, every payment is credited to the unit's one claim, a credit goes back
to the account it came from, a claim is owed by the owners of the unit on its due date. Due dates of 2026 (due day 1, moved off
a weekend or a holiday): 02.01., 02.02., 02.03., 01.04. Every figure is written by hand from these rules.
"""
import json
import uuid

import psycopg2
import pytest
from sqlalchemy import text

from app.core.db import get_tenant_session
from tests.conftest import MIGRATOR_SYNC_URL
from tests.test_ownership_change import (
    create_owner, finalize_plan, ownership_client, ownership_world as ownership_world, seed_financial_inputs)

pytestmark = pytest.mark.asyncio

ADDRESS = {"street": "Dachweg 1", "zip_code": "10115", "city": "Berlin"}
NO_OVERDUE = ("Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum "
              "zum Stichtag keine überfälligen Beträge.")
MEA = {"1": 400, "2": 400, "3": 200}


async def person_and_owner(api, first, last, **address):
    person = await api.post("/api/persons", json={
        "first_name": first, "last_name": last, "email": f"{first.lower()}@example.invalid", **(address or ADDRESS)})
    assert person.status_code == 201, person.text
    owner = await api.post("/api/owner-profiles", json={"person_id": person.json()["id"]})
    assert owner.status_code == 201, owner.text
    return owner.json()["id"], person.json()["id"]


async def cut_world(api, w, *, plan=True, anna_until=None, dora_from=None):
    """Units 1 to 3 with their owners and a finalized plan of 1.200,00 EUR; returns the ids by name.

    `anna_until`: the last day of Anna's ownership of unit 1 (a sale to Dora from `dora_from`, or a gap without one).
    """
    unit_ids = {"1": w["unit"]}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE unit SET mea=%s WHERE id=%s", (MEA["1"], w["unit"]))
        for number in ("2", "3"):
            unit_ids[number] = str(uuid.uuid4())
            cur.execute("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
                VALUES (%s,%s,%s,%s,'WOHNUNG',70,70,%s)""",
                        (unit_ids[number], str(w["org_a_id"]), w["property"], number, MEA[number]))
    ids = {"units": unit_ids, "property": w["property"]}
    for key, (first, last) in {"anna": ("Anna", "Albers"), "bernd": ("Bernd", "Brandt"), "carla": ("Carla", "Brandt"),
                               "dora": ("Dora", "Dietz")}.items():
        ids[key], ids[key + "_person"] = await person_and_owner(api, first, last)
    names = {**w, **{key: ids[key] for key in ("anna", "bernd", "carla", "dora")}}
    changes = {"valid_from": "2025-01-01"}
    if anna_until:
        changes["valid_to"] = anna_until
    ids["anna_row"] = await create_owner(api, {**names, "unit": unit_ids["1"]}, "anna", **changes)
    if dora_from:
        await create_owner(api, {**names, "unit": unit_ids["1"]}, "dora", valid_from=dora_from)
    for number, holders in (("2", ("bernd", "carla")), ("3", ("bernd",))):
        for holder in holders:
            # Co-owners hold shares that add up to 100; the share weighs nothing in the unit's account (#1051).
            await create_owner(api, {**names, "unit": unit_ids[number]}, holder, valid_from="2025-01-01",
                               mea_share="50" if len(holders) > 1 else "1")
    if plan:
        ids["plan"] = await finalize_plan(api, w, planned_amount="1200.00")
    seed_financial_inputs(w)
    ids["bank"] = w["bank"]
    return ids


async def book(api, ids, owner, amount, month, *, unit="2", direction="IN"):
    created = await api.post("/api/payments", json={
        "bank_account_id": ids["bank"], "direction": direction, "amount": amount, "value_date": f"2026-{month:02d}-05",
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": ids[owner], "unit_id": ids["units"][unit],
        "period_year": 2026, "period_month": month})
    assert created.status_code == 201, created.text
    booked = await api.post(f"/api/payments/{created.json()['id']}/book")
    assert booked.status_code == 200, booked.text


async def legacy_notice(w, owner, *, status, level=1, notice_id=None, property_id=None):
    """An owner notice of the time before the unit decision: it names one owner and the first month of the unit's plan.

    It belongs to the WEG of the world unless `property_id` names another one (its first item stores the property)."""
    item = {"payment_type": "HAUSGELD_VORSCHUSS", "period_year": 2026, "period_month": 1, "soll": "20.00", "ist": "0.00",
            "open_amount": "20.00", "due_date": "2026-01-02", "_dunning_property_id": property_id or w["property"]}
    notice_id = notice_id or uuid.uuid4()
    issued = status == "issued"
    async with get_tenant_session(w["org_a_id"]) as db:
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(w["user_a_admin_id"])})
        await db.execute(text(
            "INSERT INTO dunning_notice(id,organization_id,owner_profile_id,level,issue_date,due_date,principal_amount,fee_amount,"
            "total_amount,included_items,status" + (",issued_at,issued_by" if issued else "") + ") "
            "VALUES (:id,:org,:owner,:level,'2026-02-01','2026-02-15',20,1,21,CAST(:items AS jsonb),:status"
            + (",now(),:actor" if issued else "") + ")"),
            {"id": notice_id, "org": w["org_a_id"], "owner": uuid.UUID(owner), "level": level, "items": json.dumps([item]),
             "status": status, **({"actor": w["user_a_admin_id"]} if issued else {})})
    return notice_id


def body(ids, unit, start, end, reference="2026-04-15", **extra):
    return {"unit_id": ids["units"][unit], "economic_plan_id": ids["plan"], "period_start": start, "period_end": end,
            "reference_date": reference, **extra}


async def notice(api, ids, unit, start="2026-01-01", end="2026-03-31", reference="2026-04-15", **extra):
    answer = await api.post("/api/dunning/owner", json=body(ids, unit, start, end, reference, **extra))
    assert answer.status_code == 201, answer.text
    return answer.json()


def months(created):
    return [(row["period_month"], row["open_amount"]) for row in created["included_items"]]


async def test_a_partial_payment_of_either_owner_lowers_the_one_claim(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        # Nothing is paid: January and February (40,00 each) and March are demanded for the whole unit, 120,00.
        assert (await notice(api, ids, "2"))["principal_amount"] == "120.00"
        # Carla pays 15,00 for January: January 25,00 open, February 40,00, March 40,00 = 105,00.
        await book(api, ids, "carla", "15.00", 1)
        created = await notice(api, ids, "2")
        assert months(created) == [(1, "25.00"), (2, "40.00"), (3, "40.00")]
        assert created["principal_amount"] == "105.00"
        # Bernd pays the 25,00 left of January and Carla the 40,00 of February: only March stays open.
        await book(api, ids, "bernd", "25.00", 1)
        await book(api, ids, "carla", "40.00", 2)
        created = await notice(api, ids, "2")
        assert (months(created), created["principal_amount"], created["addressee"]) == (
            [(3, "40.00")], "40.00", "Bernd Brandt und Carla Brandt")


async def test_a_refund_raises_the_open_amount_again_and_a_credit_is_never_dunned(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        # January is paid by Bernd; a refund of 10,00 to Bernd for January naming the unit reopens 10,00 of it.
        await book(api, ids, "bernd", "40.00", 1)
        await book(api, ids, "bernd", "10.00", 1, direction="OUT")
        created = await notice(api, ids, "2", end="2026-01-31")
        assert (months(created), created["principal_amount"]) == ([(1, "10.00")], "10.00")
        # February is overpaid by 60,00: a credit is not dunned and sets nothing off against March (an owner's account
        # keeps no surplus across months), so only the 40,00 of March are open besides the 10,00 of January.
        await book(api, ids, "carla", "100.00", 2)
        created = await notice(api, ids, "2")
        assert (months(created), created["principal_amount"]) == ([(1, "10.00"), (3, "40.00")], "50.00")


async def test_the_units_of_one_owner_are_dunned_separately(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        # January and February, nothing paid: unit 2 owes 2 x 40,00, unit 3 owes 2 x 20,00; Bernd holds both.
        first = await notice(api, ids, "2", end="2026-02-28")
        second = await notice(api, ids, "3", end="2026-02-28")
        assert [(n["unit_id"], n["principal_amount"], n["level"]) for n in (first, second)] == [
            (ids["units"]["2"], "80.00", 1), (ids["units"]["3"], "40.00", 1)]
        assert second["addressee"] == "Bernd Brandt"


async def test_the_level_counts_per_unit_and_item(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        january = await notice(api, ids, "2", end="2026-01-31")
        assert (await api.post(f"/api/dunning/{january['id']}/issue")).status_code == 200
        both = await notice(api, ids, "2", end="2026-02-28")
        # The most demanded item decides: January was demanded once, February never.
        assert (both["level"], both["principal_amount"]) == (2, "80.00")
        assert (await api.post(f"/api/dunning/{both['id']}/issue")).status_code == 200
        # February alone was demanded once; January alone twice; another unit's January never.
        assert (await notice(api, ids, "2", start="2026-02-01", end="2026-02-28"))["level"] == 2
        assert (await notice(api, ids, "2", end="2026-01-31"))["level"] == 3
        assert (await notice(api, ids, "3", end="2026-01-31"))["level"] == 1


async def test_two_legacy_notices_of_the_owners_count_once_and_the_fee_is_held_once_per_notice(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        fees = await api.put(f"/api/properties/{w['property']}/dunning-fees", json={"fees": [
            {"level": 1, "amount": "1.00", "resolved_on": "2026-03-10"},
            {"level": 2, "amount": "2.50", "resolved_on": "2026-03-10"},
            {"level": 3, "amount": "5.00", "resolved_on": "2026-03-10"}]})
        assert fees.status_code == 200, fees.text
        for owner in ("bernd", "carla"):
            await legacy_notice(w, ids[owner], status="issued")
        # Bernd and Carla were each reminded once about January: the item was demanded once (the highest of the debtors, not
        # their sum), so the first notice of the unit is level 2 with the fee held for level 2, 2,50 EUR once, not 5,00.
        created = await notice(api, ids, "2", end="2026-01-31")
        assert (created["level"], created["fee_amount"], created["total_amount"]) == (2, "2.50", "42.50"), created
        assert created["fee_resolved_on"] == "2026-03-10"
        # A legacy notice of another WEG property does not count: Bernd was also reminded once about January of another
        # property, which would make his count 2 (level 3, fee 5,00) if it counted for this unit's January.
        await legacy_notice(w, ids["bernd"], status="issued", property_id=str(uuid.uuid4()))
        again = await notice(api, ids, "2", end="2026-01-31")
        assert (again["level"], again["fee_amount"], again["total_amount"]) == (2, "2.50", "42.50"), again
        # No legacy notice names February: it starts at level 1.
        assert (await notice(api, ids, "2", start="2026-02-01", end="2026-02-28"))["level"] == 1


async def test_a_sole_owner_pays_interest_on_the_unit_principal_from_the_payment_dates(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        settings = await api.put("/api/dunning/settings", json={
            "fee_level_1": "0.00", "fee_level_2": "2.50", "fee_level_3": "2.50", "default_interest_enabled": True})
        assert settings.status_code == 200, settings.text
        created = await notice(api, ids, "1", end="2026-01-31")
        # January of unit 1: 40,00 due 02.01. At the base rate of the first half of 2026 (1,27 %) and 5 % above it, 6,27 %
        # a year, 103 days from 03.01. to 15.04. inclusive: 40,00 x 6,27 x 103 / 36500 = 0,7077..., 0,71 EUR.
        assert (created["principal_amount"], created["interest_amount"], created["total_amount"]) == ("40.00", "0.71", "40.71")


async def test_a_period_over_a_sale_is_refused_and_each_group_is_dunned_on_its_own(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w, anna_until="2026-02-28", dora_from="2026-03-01")
        refused = await api.post("/api/dunning/owner", json=body(ids, "1", "2026-01-01", "2026-04-30", "2026-05-15"))
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == {"code": "dunning_unit_owners_changed", "message": (
            "Im gewählten Zeitraum wechselten die Eigentümer der Einheit 1 am 01.03.2026. "
            "Bitte wählen Sie einen Zeitraum davor oder danach.")}
        anna = await notice(api, ids, "1", end="2026-02-28", reference="2026-05-15")
        dora = await notice(api, ids, "1", start="2026-03-01", end="2026-04-30", reference="2026-05-15")
        assert [(n["principal_amount"], n["addressee"]) for n in (anna, dora)] == [
            ("80.00", "Anna Albers"), ("80.00", "Dora Dietz")]


async def test_a_gap_in_the_ownership_history_refuses_the_items_it_leaves_without_debtors(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w, anna_until="2026-01-31")
        refused = await api.post("/api/dunning/owner", json=body(ids, "1", "2026-01-01", "2026-03-31"))
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == {"code": "dunning_unit_owners_unknown", "message":
            "Für 02/2026 sind die Eigentümer der Einheit 1 nicht bekannt."}
        # January alone has its debtor.
        assert (await notice(api, ids, "1", end="2026-01-31"))["addressee"] == "Anna Albers"


async def test_owners_at_different_addresses_refuse_the_notice_at_creation_and_at_issue(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        draft = await notice(api, ids, "2")
        moved = await api.put(f"/api/persons/{ids['carla_person']}", json={"street": "Anderswo 2"})
        assert moved.status_code == 200, moved.text
        message = {"code": "dunning_unit_addresses_differ", "message": (
            "Die Eigentümer der Einheit 2 haben verschiedene Anschriften. "
            "Eine Mahnung an verschiedene Anschriften ist noch nicht möglich.")}
        refused = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert (refused.status_code, refused.json()["detail"]) == (409, message), refused.text
        created = await api.post("/api/dunning/owner", json=body(ids, "2", "2026-01-01", "2026-03-31"))
        assert (created.status_code, created.json()["detail"]) == (409, message), created.text
        # An owner without a stored address counts as another address; a sole owner without one is addressed by name.
        assert (await api.get(f"/api/dunning/{draft['id']}")).json()["status"] == "draft"


async def test_a_sale_recorded_after_the_draft_refuses_its_issue_when_its_months_now_have_two_groups(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        # Anna owns unit 1 alone: January and February, 2 x 40,00, are one group and one claim of 80,00 on Anna Albers.
        draft = await notice(api, ids, "1", end="2026-02-28")
        assert (draft["principal_amount"], draft["addressee"]) == ("80.00", "Anna Albers")
        # Recorded afterwards: Anna sold with effect from 01.02.2026 and Dora owns the unit from that day. February (due
        # 02.02.) is now owed by Dora, January (due 02.01.) by Anna, and one letter cannot go to both groups.
        ended = await api.patch(f"/api/ownership/{ids['anna_row']['id']}", json={"valid_to": "2026-01-31"})
        assert ended.status_code == 200, ended.text
        await create_owner(api, {"unit": ids["units"]["1"], "dora": ids["dora"]}, "dora", valid_from="2026-02-01")
        refused = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {"code": "dunning_unit_owners_changed", "message": (
            "Im gewählten Zeitraum wechselten die Eigentümer der Einheit 1 am 01.02.2026. "
            "Bitte wählen Sie einen Zeitraum davor oder danach.")}
        assert (await api.get(f"/api/dunning/{draft['id']}")).json()["status"] == "draft"
        # Each group is dunned on its own, as at creation.
        anna = await notice(api, ids, "1", end="2026-01-31")
        dora = await notice(api, ids, "1", start="2026-02-01", end="2026-02-28")
        assert [(n["principal_amount"], n["addressee"]) for n in (anna, dora)] == [
            ("40.00", "Anna Albers"), ("40.00", "Dora Dietz")]


async def test_a_draft_that_names_one_owner_cannot_be_issued_but_can_be_discarded(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        legacy = await legacy_notice(w, ids["bernd"], status="draft")
        refused = await api.post(f"/api/dunning/{legacy}/issue")
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {"code": "dunning_owner_draft_per_owner", "message": (
            "Dieser Entwurf mahnt einen Eigentümer statt der Einheit. "
            "Bitte verwerfen Sie ihn und legen Sie die Mahnung für die Einheit neu an.")}
        assert (await api.delete(f"/api/dunning/{legacy}")).status_code == 204


async def test_the_recipients_of_an_issued_unit_notice_are_its_frozen_owners(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        created = await notice(api, ids, "2")
        assert (await api.post(f"/api/dunning/{created['id']}/issue")).status_code == 200
        info = await api.get(f"/api/mail/dunning/{created['id']}")
        assert info.status_code == 200, info.text
        assert sorted((row["person_id"], row["name"]) for row in info.json()["recipients"]) == sorted([
            (ids["bernd_person"], "Bernd Brandt"), (ids["carla_person"], "Carla Brandt")])
