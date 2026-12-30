"""One owner notice per unit for all its owners (issue #1127, part D of #1051).

The example of the cut: a WEG with three units, a Wirtschaftsplan 2026 of 1.200,00 EUR by MEA and a Hausgeld of 40,00 EUR a
month for unit 1 (Anna Albers alone), 40,00 EUR for unit 2 (Bernd Brandt and Carla Brandt, one party) and 20,00 EUR for unit 3
(Bernd Brandt alone). The ledger rules: nobody pays a share, every payment is credited to the unit's one claim, a credit goes back
to the account it came from, a claim is owed by the owners of the unit on its due date. Due dates of 2026 (due day 1, moved off
a weekend or a holiday): 02.01., 02.02., 02.03., 01.04. Every figure is written by hand from these rules.
"""
import io
import json
import uuid
from email import policy
from email.parser import BytesParser

import pdfplumber
import psycopg2
import pytest
from sqlalchemy import text

from app.core.db import get_tenant_session
from tests.conftest import MIGRATOR_SYNC_URL
from tests.test_mail_service import smtp as smtp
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


async def cut_world(api, w, *, plan=True, anna_until=None, dora_from=None, unit2=("bernd", "carla")):
    """Units 1 to 3 with their owners and a finalized plan of 1.200,00 EUR; returns the ids by name.

    `anna_until`: the last day of Anna's ownership of unit 1 (a sale to Dora from `dora_from`, or a gap without one).
    `unit2`: the co-owners of unit 2 (shares add up to 100; the rows are in `ids["rows"]` by (unit number, owner name)).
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
    ids["rows"] = {}
    for number, holders in (("2", unit2), ("3", ("bernd",))):
        shares = {1: ["1"], 2: ["50", "50"], 3: ["40", "30", "30"]}[len(holders)]
        for holder, share in zip(holders, shares):
            # Co-owners hold shares that add up to 100; the share weighs nothing in the unit's account (#1051).
            ids["rows"][number, holder] = await create_owner(
                api, {**names, "unit": unit_ids[number]}, holder, valid_from="2025-01-01", mea_share=share)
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


FEES = [{"level": 1, "amount": "1.00", "resolved_on": "2026-03-10"}, {"level": 2, "amount": "2.50", "resolved_on": "2026-03-10"},
        {"level": 3, "amount": "5.00", "resolved_on": "2026-03-10"}]
BERLIN, HAMBURG = "Dachweg 1, 10115 Berlin", "Anderswo 2, 20095 Hamburg"


async def hold_fees(api, w):
    held = await api.put(f"/api/properties/{w['property']}/dunning-fees", json={"fees": FEES})
    assert held.status_code == 200, held.text


async def move(api, ids, owner, street="Anderswo 2", zip_code="20095", city="Hamburg"):
    """The person of an owner writes from another postal address."""
    moved = await api.put(f"/api/persons/{ids[owner + '_person']}", json={"street": street, "zip_code": zip_code, "city": city})
    assert moved.status_code == 200, moved.text


def without_address(ids, *owners):
    """The persons of the owners have no stored postal address (the empty strings every person starts with)."""
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE person SET street='',zip_code='',city='' WHERE id=ANY(%s::uuid[])",
                    ([ids[owner + "_person"] for owner in owners],))


def letters_of(pdf: bytes) -> list[str]:
    """The text of every letter of a dunning PDF (one page each here), whitespace collapsed."""
    with pdfplumber.open(io.BytesIO(pdf)) as document:
        pages = [" ".join((page.extract_text() or "").split()) for page in document.pages]
    assert all("Sehr geehrte/r" in page for page in pages), pages
    return pages


async def letters(api, notice_id) -> list[str]:
    answer = await api.get(f"/api/dunning/{notice_id}/pdf")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/pdf", answer.text
    return letters_of(answer.content)


async def issue_notice(api, ids, unit, **period):
    created = await notice(api, ids, unit, **period)
    issued = await api.post(f"/api/dunning/{created['id']}/issue")
    assert issued.status_code == 200, issued.text
    return issued.json()


def frozen_values(notice_id) -> dict:
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT frozen_display_names->'values' FROM dunning_notice WHERE id=%s", (notice_id,))
        return cur.fetchone()[0]


async def test_owners_at_different_addresses_get_one_notice_whose_pdf_holds_a_letter_per_address(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await hold_fees(api, w)
        await move(api, ids, "carla")
        # January and February are unpaid: 2 x 40,00 = 80,00 for the unit; the fee held for level 1 is 1,00, 81,00 in all.
        draft = await notice(api, ids, "2", end="2026-02-28")
        assert (draft["principal_amount"], draft["fee_amount"], draft["total_amount"], draft["addressee"]) == (
            "80.00", "1.00", "81.00", "Bernd Brandt und Carla Brandt")
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        bernd, carla = await letters(api, draft["id"])
        assert f"An Bernd Brandt {BERLIN}" in bernd and "Anderswo" not in bernd
        assert f"An Carla Brandt {HAMBURG}" in carla and "Dachweg" not in carla
        for letter in (bernd, carla):
            assert "Sehr geehrte/r Bernd Brandt und Carla Brandt," in letter
            assert "Mahnstufe 1 (Zahlungserinnerung)" in letter
            assert "Hauptforderung (Summe Rückstände) 80,00 EUR" in letter
            assert "Mahngebühr (Beschluss vom 10.03.2026) 1,00 EUR" in letter
            assert "Gesamtbetrag 81,00 EUR" in letter
        # Apart from its address block every copy is the same letter.
        assert bernd.replace(f"An Bernd Brandt {BERLIN}", "An") == carla.replace(f"An Carla Brandt {HAMBURG}", "An")
        # One notice, one fee: the fee of the level is held once, not once per copy.
        rows = [row for row in (await api.get("/api/dunning")).json() if row["unit_id"] == ids["units"]["2"]]
        assert [(row["level"], row["fee_amount"], row["total_amount"]) for row in rows] == [(1, "1.00", "81.00")]
        values = frozen_values(draft["id"])
        assert [copy["person_address"] for copy in values["address_copies"]] == [BERLIN, HAMBURG]
        assert sorted(values["owner_profile_ids"]) == sorted([ids["bernd"], ids["carla"]])


async def test_a_later_address_change_never_rewrites_the_issued_copies(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await move(api, ids, "carla")
        issued = await issue_notice(api, ids, "2", end="2026-02-28")
        before = (await api.get(f"/api/dunning/{issued['id']}/pdf")).content
        await move(api, ids, "bernd", street="Neuweg 9", zip_code="30159", city="Hannover")
        await move(api, ids, "carla", street="Seeweg 3", zip_code="80331", city="München")
        after = (await api.get(f"/api/dunning/{issued['id']}/pdf")).content
        assert after == before
        copies = letters_of(after)
        assert f"An Bernd Brandt {BERLIN}" in copies[0] and f"An Carla Brandt {HAMBURG}" in copies[1]
        assert not any(street in text for text in copies for street in ("Neuweg", "Seeweg"))
        # The frozen copies are the document: the database refuses to change them.
        with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur, pytest.raises(psycopg2.Error):
            cur.execute("UPDATE dunning_notice SET frozen_display_names=jsonb_set(frozen_display_names,"
                        "'{values,address_copies,0,person_address}','\"Neuweg 9\"') WHERE id=%s", (issued["id"],))


async def test_owners_at_one_address_get_one_letter_naming_them_both(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        issued = await issue_notice(api, ids, "2", end="2026-02-28")
        letter, = await letters(api, issued["id"])
        assert f"An Bernd Brandt und Carla Brandt {BERLIN}" in letter
        assert "address_copies" not in frozen_values(issued["id"]) and frozen_values(issued["id"])["person_address"] == BERLIN
        # The same address written with other spacing and case is the same address.
        await move(api, ids, "carla", street="  dachweg   1 ", zip_code="10115", city="BERLIN")
        again = await issue_notice(api, ids, "2", end="2026-02-28")
        assert len(await letters(api, again["id"])) == 1


async def test_three_owners_at_two_addresses_get_two_letters_that_name_all_three(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w, unit2=("bernd", "carla", "dora"))
        await move(api, ids, "carla")
        issued = await issue_notice(api, ids, "2", end="2026-02-28")
        assert issued["addressee"] == "Bernd Brandt, Carla Brandt und Dora Dietz"
        dachweg, anderswo = await letters(api, issued["id"])
        # Bernd and Dora write to one address, Carla to another; the copies follow the order of the names.
        assert f"An Bernd Brandt und Dora Dietz {BERLIN}" in dachweg and "Anderswo" not in dachweg
        assert f"An Carla Brandt {HAMBURG}" in anderswo and "Dachweg" not in anderswo
        assert all("Sehr geehrte/r Bernd Brandt, Carla Brandt und Dora Dietz," in letter for letter in (dachweg, anderswo))
        copies = frozen_values(issued["id"])["address_copies"]
        assert [sorted(copy["owner_profile_ids"]) for copy in copies] == [sorted([ids["bernd"], ids["dora"]]), [ids["carla"]]]


async def test_an_owner_without_a_stored_address_gets_a_letter_of_his_own_and_is_never_given_the_address_of_another(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        without_address(ids, "carla")
        issued = await issue_notice(api, ids, "2", end="2026-02-28")
        bernd, carla = await letters(api, issued["id"])
        assert f"An Bernd Brandt {BERLIN}" in bernd and "An Carla Brandt Einheit 2" in carla
        assert "Dachweg" not in carla and "Berlin" not in carla.split("Gläubigerin")[0]
        # Neither of two owners without an address is merged into the other: two letters of one name each.
        without_address(ids, "bernd")
        both = await issue_notice(api, ids, "2", end="2026-02-28")
        first, second = await letters(api, both["id"])
        assert "An Bernd Brandt Einheit 2" in first and "An Carla Brandt Einheit 2" in second
        assert [copy["person_address"] for copy in frozen_values(both["id"])["address_copies"]] == ["", ""]
        # A sole owner without an address is addressed by name, as every owner notice always was.
        alone, = await letters(api, (await issue_notice(api, ids, "3", end="2026-02-28"))["id"])
        assert "An Bernd Brandt Einheit 3" in alone


async def test_every_copy_of_a_notice_after_a_refund_and_down_the_chain_of_levels_states_the_same_amounts(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await hold_fees(api, w)
        await move(api, ids, "carla")
        # January is paid by Bernd and 10,00 of it go back to him: 10,00 of January are open again, 1,00 fee at level 1.
        await book(api, ids, "bernd", "40.00", 1)
        await book(api, ids, "bernd", "10.00", 1, direction="OUT")
        # A draft that is discarded is no demand: the first issued notice is level 1.
        discarded = await notice(api, ids, "2", end="2026-01-31")
        assert (await api.delete(f"/api/dunning/{discarded['id']}")).status_code == 204
        issued = []
        for level, fee, total in ((1, "1.00", "11.00"), (2, "2.50", "12.50"), (3, "5.00", "15.00")):
            created = await issue_notice(api, ids, "2", end="2026-01-31")
            assert (created["level"], created["principal_amount"], created["fee_amount"], created["total_amount"]) == (
                level, "10.00", fee, total), created
            issued.append(created)
            copies = await letters(api, created["id"])
            assert len(copies) == 2
            label = {1: "1 (Zahlungserinnerung)", 2: "2 (1. Mahnung)", 3: "3 (Letzte Mahnung)"}[level]
            for letter in copies:
                assert f"Mahnstufe {label}" in letter
                assert "Hauptforderung (Summe Rückstände) 10,00 EUR" in letter
                assert f"Gesamtbetrag {total.replace('.', ',')} EUR" in letter
        # Three notices, three fees of 1,00, 2,50 and 5,00: a copy holds no fee of its own.
        rows = [row for row in (await api.get("/api/dunning")).json() if row["unit_id"] == ids["units"]["2"]]
        assert sorted(row["fee_amount"] for row in rows) == ["1.00", "2.50", "5.00"]


async def test_the_units_of_one_owner_at_different_addresses_are_lettered_separately(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await move(api, ids, "carla")
        shared = await issue_notice(api, ids, "2", end="2026-02-28")
        sole = await issue_notice(api, ids, "3", end="2026-02-28")
        # Bernd holds both units: unit 3 is his alone and goes to his address only; unit 2 has a letter for each address.
        assert len(await letters(api, shared["id"])) == 2
        one, = await letters(api, sole["id"])
        assert f"An Bernd Brandt {BERLIN}" in one and "Carla" not in one and "Anderswo" not in one
        assert (sole["principal_amount"], sole["addressee"]) == ("40.00", "Bernd Brandt")


async def test_a_sale_between_two_levels_changes_the_letters_of_the_later_months_only(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await move(api, ids, "carla")
        first = await issue_notice(api, ids, "2", end="2026-01-31")
        before = (await api.get(f"/api/dunning/{first['id']}/pdf")).content
        # From 01.03.2026 Dora Dietz owns unit 2 alone: Bernd and Carla owned it until 28.02.2026.
        for holder in ("bernd", "carla"):
            sold = await api.patch(f"/api/ownership/{ids['rows']['2', holder]['id']}", json={"valid_to": "2026-02-28"})
            assert sold.status_code == 200, sold.text
        await create_owner(api, {"unit": ids["units"]["2"], "dora": ids["dora"]}, "dora", valid_from="2026-03-01")
        # January was owed by Bernd and Carla: its second notice is level 2 and goes to both addresses again.
        second = await issue_notice(api, ids, "2", end="2026-01-31")
        assert (second["level"], second["addressee"]) == (2, "Bernd Brandt und Carla Brandt")
        assert len(await letters(api, second["id"])) == 2
        # March (due 02.03.) is owed by Dora alone: level 1, one letter to her address.
        march = await issue_notice(api, ids, "2", start="2026-03-01", end="2026-03-31")
        assert (march["level"], march["addressee"], march["principal_amount"]) == (1, "Dora Dietz", "40.00")
        letter, = await letters(api, march["id"])
        assert f"An Dora Dietz {BERLIN}" in letter and "Anderswo" not in letter
        assert (await api.get(f"/api/dunning/{first['id']}/pdf")).content == before


async def test_a_co_owner_receives_by_mail_the_copy_with_his_address_and_no_other(ownership_world, smtp):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        await move(api, ids, "carla")
        issued = await issue_notice(api, ids, "2", end="2026-02-28")
        url = f"/api/mail/dunning/{issued['id']}"
        for owner, address, other in (("bernd", BERLIN, "Anderswo"), ("carla", HAMBURG, "Dachweg")):
            sent = await api.post(url, json={"person_id": ids[owner + "_person"], "request_id": str(uuid.uuid4())})
            assert sent.status_code == 200 and sent.json()["status"] == "accepted", sent.text
            message = BytesParser(policy=policy.default).parsebytes(smtp.messages[-1][0])
            letter, = letters_of(list(message.iter_attachments())[0].get_payload(decode=True))
            # The letter names both owners and the address of the one who gets it; the other address stays with the other.
            assert address in letter and other not in letter and "Bernd Brandt und Carla Brandt," in letter
            assert "Gesamtbetrag 80,00 EUR" in letter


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


async def test_the_mail_lists_the_owners_of_a_unit_notice_by_name(ownership_world):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        # The owner with the smaller id gets the later name: neither the ids nor the code points give the German order.
        for owner, last in zip(sorted(("bernd", "carla"), key=ids.get), ("Zimmermann", "Ärmel"), strict=True):
            renamed = await api.put(f"/api/persons/{ids[owner + '_person']}", json={"last_name": last})
            assert renamed.status_code == 200, renamed.text
        issued = await issue_notice(api, ids, "2")
        info = await api.get(f"/api/mail/dunning/{issued['id']}")
        assert info.status_code == 200, info.text
        assert [row["name"].split(" ")[1] for row in info.json()["recipients"]] == ["Ärmel", "Zimmermann"]


@pytest.mark.no_db
async def test_the_import_follows_the_owner_ids_inside_the_frozen_address_copies():
    """The archive of an organization names the owners of an issued notice twice: as `owner_profile_ids` and in each copy."""
    from app.services.organization_import_service import remap

    bernd, carla, bernd_there, carla_there = (str(uuid.uuid4()) for _ in range(4))
    frozen = {"schema_version": 1, "values": {
        "person_name": "Bernd Brandt und Carla Brandt", "person_address": "", "owner_profile_ids": [bernd, carla],
        "address_copies": [{"owner_profile_ids": [bernd], "person_name": "Bernd Brandt", "person_address": BERLIN},
                           {"owner_profile_ids": [carla], "person_name": "Carla Brandt", "person_address": HAMBURG}]}}
    there = remap(frozen, {bernd: bernd_there, carla: carla_there})
    assert there["values"]["owner_profile_ids"] == [bernd_there, carla_there]
    assert [copy["owner_profile_ids"] for copy in there["values"]["address_copies"]] == [[bernd_there], [carla_there]]
    assert [copy["person_address"] for copy in there["values"]["address_copies"]] == [BERLIN, HAMBURG]


@pytest.mark.no_db
async def test_import_remaps_the_levy_in_each_stored_notice_item():
    from app.services.organization_import_service import remap

    levy, imported = str(uuid.uuid4()), str(uuid.uuid4())
    old_item = {"payment_type": "SONDERZAHLUNG", "due_date": "2026-06-05"}
    notice = {"included_items": [old_item, {**old_item, "_dunning_special_levy_id": levy}]}
    assert remap(notice, {levy: imported})["included_items"] == [
        old_item, {**old_item, "_dunning_special_levy_id": imported}]
