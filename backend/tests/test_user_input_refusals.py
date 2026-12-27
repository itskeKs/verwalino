"""Plausible user input never answers 500: the places of bundle #642, as one table of probes.

Each row names the place (issue or PR where it was seen), what is sent, and what the user must get
back: a structured German refusal with a code, or the success the input deserves. A row that
answers 5xx fails the table; the next unmapped integrity or range error is one more row.
"""

from __future__ import annotations

import os
import uuid
from collections import namedtuple
from datetime import date

import psycopg2
import pytest
from sqlalchemy.exc import IntegrityError

from tests.meeting_helpers import enter_while_planned
from tests.test_m6_zahlungen import _payment_row, _put, _set_org, _storno_row, m6_seed as m6_seed

SYNC_URL = os.environ.get(
    "HV_DATABASE_URL_SYNC",
    "postgresql://app_migrator:migrator_secret@localhost:5433/hausverwaltung",
)


# ---------------------------------------------------------------------------
# Seed: one WEG property with a bank account, an owner and a deactivated colleague.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="session")
def refusal_seed(seed_data):
    org = str(seed_data["org_a_id"])
    ids = {name: uuid.uuid4() for name in ("prop", "acct", "person", "owner", "colleague")}
    connection = psycopg2.connect(SYNC_URL)
    try:
        cur = connection.cursor()
        cur.execute("INSERT INTO property (id, organization_id, name, management_type) VALUES (%s,%s,%s,%s)",
                    (str(ids["prop"]), org, "Refusal Haus", "WEG"))
        cur.execute("INSERT INTO bank_account (id, organization_id, property_id, account_type, label) "
                    "VALUES (%s,%s,%s,'LAUFEND','Refusal Konto')", (str(ids["acct"]), org, str(ids["prop"])))
        cur.execute("INSERT INTO person (id, organization_id, first_name, last_name) VALUES (%s,%s,'Rita','Refusal')",
                    (str(ids["person"]), org))
        cur.execute("INSERT INTO owner_profile (id, organization_id, person_id) VALUES (%s,%s,%s)",
                    (str(ids["owner"]), org, str(ids["person"])))
        cur.execute('INSERT INTO "user" (id, organization_id, email, password_hash, display_name, is_active) '
                    "VALUES (%s,%s,%s,'x','Ausgeschieden Refusal',false)",
                    (str(ids["colleague"]), org, f"gone-{ids['colleague']}@alpha.test"))
        cur.execute("INSERT INTO membership (id, organization_id, user_id, role) VALUES (%s,%s,%s,'CLERK')",
                    (str(uuid.uuid4()), org, str(ids["colleague"])))
        connection.commit()
    finally:
        connection.close()
    return {**seed_data, **ids}


def sql(statement, *params):
    connection = psycopg2.connect(SYNC_URL)
    try:
        cur = connection.cursor()
        cur.execute(statement, params)
        rows = cur.fetchall() if cur.description else None
        connection.commit()
        return rows
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# What the probes send
# ---------------------------------------------------------------------------
async def new_meeting(client, seed, **fields):
    response = await client.post("/api/meetings", json={
        "property_id": str(seed["prop"]), "meeting_date": "2027-03-15", "meeting_type": "ORDENTLICH",
        "location": "Gemeinschaftsraum", **fields})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def new_top(client, meeting, title="Genehmigung der Jahresabrechnung"):
    response = await client.post(f"/api/meetings/{meeting}/agenda", json={"meeting_id": meeting, "title": title})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def new_resolution(client, meeting, top=None):
    response = await client.post("/api/meetings/resolutions", json={
        "meeting_id": meeting, "wording": "Die Jahresabrechnung wird genehmigt.", "votes_yes": 5, "votes_no": 0,
        "votes_abstain": 0, "result": "ANGENOMMEN", "agenda_item_id": top})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def payment_body(seed, value_date="2027-03-01", **fields):
    return {"bank_account_id": str(seed["acct"]), "direction": "IN", "amount": "10.00", "value_date": value_date,
            "payment_type": "SONDERZAHLUNG", "owner_profile_id": str(seed["owner"]), **fields}


def draft_with_value_date(seed, value_date):
    """A draft that the create route would refuse now: what the form accepted before the rule."""
    payment = uuid.uuid4()
    sql("INSERT INTO payment (id, organization_id, bank_account_id, property_id, direction, amount, value_date, "
        "payment_type, owner_profile_id, status) VALUES (%s,%s,%s,%s,'IN',10,%s,'SONDERZAHLUNG',%s,'draft')",
        str(payment), str(seed["org_a_id"]), str(seed["acct"]), str(seed["prop"]), value_date, str(seed["owner"]))
    return str(payment)


async def new_unit(client, seed):
    response = await client.post("/api/units", json={
        "property_id": str(seed["prop"]), "number": uuid.uuid4().hex[:10], "usage_type": "WOHNUNG"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def ownership_body(seed, unit, **fields):
    return {"unit_id": unit, "owner_profile_id": str(seed["owner"]), "valid_from": "2020-01-01", **fields}


def property_body(**fields):
    return {"name": f"Postleitzahl {uuid.uuid4().hex[:8]}", "management_type": "MIET", **fields}


def account_body(seed, **fields):
    return {"property_id": str(seed["prop"]), "account_type": "RUECKLAGE", "label": "Rücklage Refusal", **fields}


# --- the probes: (client, seed) -> response ---------------------------------------------
async def meeting_with_top(client, seed):
    meeting = await new_meeting(client, seed)
    await new_top(client, meeting)
    return await client.delete(f"/api/meetings/{meeting}")


async def meeting_with_resolution(client, seed):
    meeting = await new_meeting(client, seed)
    await new_resolution(client, meeting, await new_top(client, meeting))
    return await client.delete(f"/api/meetings/{meeting}")


async def meeting_with_registered_resolution(client, seed):
    meeting = await new_meeting(client, seed)
    resolution = await new_resolution(client, meeting)
    enter_while_planned(resolution)  # older data: the API refuses the entry of a planned meeting
    return await client.delete(f"/api/meetings/{meeting}")


async def held_meeting(client, seed):
    meeting = await new_meeting(client, seed)
    assert (await client.post(f"/api/meetings/{meeting}/hold")).status_code == 200
    return await client.delete(f"/api/meetings/{meeting}")


async def meeting_type_not_allowed(client, seed):
    return await client.post("/api/meetings", json={
        "property_id": str(seed["prop"]), "meeting_date": "2027-03-15", "meeting_type": "JAEHRLICH"})


async def resolution_result_not_allowed(client, seed):
    meeting = await new_meeting(client, seed)
    return await client.post("/api/meetings/resolutions", json={
        "meeting_id": meeting, "wording": "x", "votes_yes": 1, "votes_no": 0, "votes_abstain": 0, "result": "OFFEN"})


async def payment_value_date_9995(client, seed):
    return await client.post("/api/payments", json=payment_body(seed, "9995-12-31"))


async def payment_update_value_date_9995(client, seed):
    created = await client.post("/api/payments", json=payment_body(seed))
    assert created.status_code == 201, created.text
    return await client.patch(f"/api/payments/{created.json()['id']}", json={"value_date": "9995-12-31"})


async def payment_draft_value_date_9995_booked(client, seed):
    return await client.post(f"/api/payments/{draft_with_value_date(seed, date(9995, 12, 31))}/book")


async def payment_value_date_9991_booked(client, seed):
    created = await client.post("/api/payments", json=payment_body(seed, "9991-12-31"))
    assert created.status_code == 201, created.text
    return await client.post(f"/api/payments/{created.json()['id']}/book")


async def property_zip_abc(client, seed):
    return await client.post("/api/properties", json=property_body(zip_code="abc"))


async def property_zip_too_long(client, seed):
    return await client.post("/api/properties", json=property_body(zip_code="1234567890123"))


async def property_zip_valid(client, seed):
    return await client.post("/api/properties", json=property_body(zip_code="10115"))


async def person_zip_too_long(client, seed):
    return await client.post("/api/persons", json={"last_name": "Lang", "zip_code": "1234567890123"})


async def ownership_share_comma(client, seed):
    return await client.post("/api/ownership", json=ownership_body(seed, await new_unit(client, seed), mea_share="0,5"))


async def ownership_share_33_33(client, seed):
    return await client.post("/api/ownership", json=ownership_body(seed, await new_unit(client, seed), mea_share="33,33"))


async def ownership_share_text(client, seed):
    return await client.post("/api/ownership", json=ownership_body(seed, await new_unit(client, seed), mea_share="abc"))


async def ownership_share_thousands_dot(client, seed):
    return await client.post("/api/ownership", json=ownership_body(seed, await new_unit(client, seed), mea_share="1.000"))


async def ownership_overlap(client, seed):
    unit = await new_unit(client, seed)
    first = await client.post("/api/ownership", json=ownership_body(seed, unit, valid_from="2020-01-01"))
    assert first.status_code == 201, first.text
    return await client.post("/api/ownership", json=ownership_body(seed, unit, valid_from="2021-01-01"))


async def bank_account_label_256(client, seed):
    return await client.post("/api/bank-accounts", json=account_body(seed, label="B" * 256))


async def bank_account_label_255(client, seed):
    return await client.post("/api/bank-accounts", json=account_body(seed, label="B" * 255))


async def bank_account_iban_35(client, seed):
    return await client.post("/api/bank-accounts", json=account_body(seed, iban="D" * 35))


async def bank_account_bic_12(client, seed):
    return await client.post("/api/bank-accounts", json=account_body(seed, bic="B" * 12))


async def second_factor_reset_of_a_deactivated_user(client, seed):
    return await client.post(f"/api/users/{seed['colleague']}/reset-second-factor")


Probe = namedtuple("Probe", "name place run status codes mention")
PROBES = [
    Probe("meeting-with-top", "#529", meeting_with_top, 204, (), ""),
    Probe("meeting-with-resolution", "#529", meeting_with_resolution, 204, (), ""),
    Probe("meeting-with-registered-resolution", "#529", meeting_with_registered_resolution, 409,
          ("meeting_has_registered_resolution",), "Beschluss-Sammlung"),
    Probe("meeting-held", "#529", held_meeting, 409, ("meeting_held",), "Durchgeführte Versammlungen"),
    Probe("meeting-type-not-allowed", "check constraint", meeting_type_not_allowed, 422, ("database_rule_violated",), "Regel"),
    Probe("resolution-result-not-allowed", "check constraint", resolution_result_not_allowed, 422,
          ("database_rule_violated",), "Regel"),
    Probe("payment-value-date-9995", "#564", payment_value_date_9995, 422,
          ("PAYMENT_VALUE_DATE_OUT_OF_RANGE",), "31.12.9995"),
    Probe("payment-update-value-date-9995", "#564", payment_update_value_date_9995, 422,
          ("PAYMENT_VALUE_DATE_OUT_OF_RANGE",), "31.12.9995"),
    Probe("payment-draft-value-date-9995-booked", "#564", payment_draft_value_date_9995_booked, 422,
          ("PAYMENT_VALUE_DATE_OUT_OF_RANGE",), "31.12.9995"),
    Probe("payment-value-date-9991-booked", "#564 control", payment_value_date_9991_booked, 200, (), ""),
    Probe("property-zip-abc", "#611", property_zip_abc, 422, ("property_zip_code_invalid",), "PLZ"),
    Probe("property-zip-too-long", "#611", property_zip_too_long, 422, ("property_zip_code_invalid",), "PLZ"),
    Probe("property-zip-valid", "#611 control", property_zip_valid, 201, (), ""),
    Probe("person-zip-too-long", "varchar(10)", person_zip_too_long, 422, ("value_too_long",), "zu lang"),
    Probe("ownership-share-0,5", "PR #667, #672", ownership_share_comma, 201, (), ""),
    Probe("ownership-share-33,33", "PR #682", ownership_share_33_33, 201, (), ""),
    Probe("ownership-share-text", "PR #672", ownership_share_text, 422, ("ownership_share",), "MEA-Anteil"),
    Probe("ownership-share-thousands-dot", "#1037", ownership_share_thousands_dot, 422, ("ownership_share",), "Tausenderpunkt"),
    Probe("ownership-overlap", "PR #672", ownership_overlap, 409, ("ownership_overlap",), "überschneidet"),
    Probe("bank-account-label-256", "PR #673", bank_account_label_256, 422, ("value_too_long",), "zu lang"),
    Probe("bank-account-label-255", "PR #673 control", bank_account_label_255, 201, (), ""),
    Probe("bank-account-iban-35", "PR #938", bank_account_iban_35, 422, ("value_too_long",), "zu lang"),
    Probe("bank-account-bic-12", "PR #938", bank_account_bic_12, 422, ("value_too_long",), "zu lang"),
    Probe("second-factor-reset-of-a-deactivated-user", "PR #656", second_factor_reset_of_a_deactivated_user, 204, (), ""),
]


@pytest.mark.parametrize("probe", PROBES, ids=lambda probe: probe.name)
async def test_user_input_never_answers_5xx(probe, client_a_admin, refusal_seed):
    response = await probe.run(client_a_admin, refusal_seed)
    assert response.status_code < 500, f"{probe.place}: {response.text}"
    assert response.status_code == probe.status, f"{probe.place}: {response.text}"
    if probe.status >= 400:
        detail = response.json()["detail"]
        assert isinstance(detail, dict), f"{probe.place}: {detail!r}"
        assert detail["code"] in probe.codes, f"{probe.place}: {detail!r}"
        assert probe.mention in detail["message"], f"{probe.place}: {detail!r}"


# ---------------------------------------------------------------------------
# #529: the planned meeting and everything prepared for it
# ---------------------------------------------------------------------------
async def test_deleting_a_planned_meeting_takes_its_tops_and_resolutions_with_it(client_a_admin, refusal_seed):
    meeting = await new_meeting(client_a_admin, refusal_seed)
    top = await new_top(client_a_admin, meeting)
    await new_top(client_a_admin, meeting, "Verschiedenes")
    resolution = await new_resolution(client_a_admin, meeting, top)
    other = await new_meeting(client_a_admin, refusal_seed)
    other_top = await new_top(client_a_admin, other)
    assert (await client_a_admin.delete(f"/api/meetings/{meeting}")).status_code == 204
    assert (await client_a_admin.get(f"/api/meetings/{meeting}")).status_code == 404
    assert sql("SELECT (SELECT count(*) FROM agenda_item WHERE meeting_id=%s),"
               "(SELECT count(*) FROM resolution WHERE meeting_id=%s)", meeting, meeting) == [(0, 0)]
    assert [item["id"] for item in (await client_a_admin.get(f"/api/meetings/{other}/agenda")).json()] == [other_top]
    events = sql("SELECT entity_type, action, payload_diff FROM audit_event WHERE entity_id IN (%s,%s,%s)",
                 meeting, top, resolution)
    assert {(entity, action) for entity, action, _ in events} >= {
        ("owners_meeting", "owners_meeting.deleted"), ("agenda_item", "agenda_item.deleted"),
        ("resolution", "resolution.deleted")}
    deleted = next(diff for entity, action, diff in events if action == "owners_meeting.deleted")
    assert deleted == {"status": "PLANNED", "agenda_items": 2, "resolutions": 1}


async def test_a_registered_resolution_keeps_the_whole_meeting(client_a_admin, refusal_seed):
    meeting = await new_meeting(client_a_admin, refusal_seed)
    top = await new_top(client_a_admin, meeting)
    registered = await new_resolution(client_a_admin, meeting, top)
    loose = await new_resolution(client_a_admin, meeting)
    enter_while_planned(registered)  # older data: the API refuses the entry of a planned meeting
    response = await client_a_admin.delete(f"/api/meetings/{meeting}")
    assert response.status_code == 409
    assert response.json()["detail"]["message"].startswith("Die Versammlung kann nicht gelöscht werden: Ein Beschluss steht")
    assert (await client_a_admin.get(f"/api/meetings/{meeting}")).status_code == 200
    assert sql("SELECT (SELECT count(*) FROM agenda_item WHERE meeting_id=%s),"
               "(SELECT count(*) FROM resolution WHERE meeting_id=%s)", meeting, meeting) == [(1, 2)]
    assert loose  # the unregistered one stayed too: nothing is deleted piecemeal


async def test_a_foreign_meeting_answers_404_like_an_unknown_one(client_a_admin, client_b_admin, refusal_seed):
    meeting = await new_meeting(client_a_admin, refusal_seed)
    await new_top(client_a_admin, meeting)
    foreign = await client_b_admin.delete(f"/api/meetings/{meeting}")
    unknown = await client_b_admin.delete(f"/api/meetings/{uuid.uuid4()}")
    assert (foreign.status_code, foreign.json()) == (unknown.status_code, unknown.json()) == (
        404, {"detail": "Versammlungsdaten nicht gefunden oder nicht zugänglich."})
    assert (await client_a_admin.get(f"/api/meetings/{meeting}")).status_code == 200


# ---------------------------------------------------------------------------
# #564: a value date whose retention anchor is not a date
# ---------------------------------------------------------------------------
async def test_the_last_value_date_books_with_the_last_retention_anchor(client_a_admin, refusal_seed):
    booked = await payment_value_date_9991_booked(client_a_admin, refusal_seed)
    assert booked.status_code == 200 and booked.json()["retention_until"] == "9999-12-31"


async def test_a_refused_value_date_leaves_a_draft_a_draft(client_a_admin, refusal_seed):
    payment = draft_with_value_date(refusal_seed, date(9992, 1, 1))
    assert (await client_a_admin.post(f"/api/payments/{payment}/book")).status_code == 422
    assert (await client_a_admin.get(f"/api/payments/{payment}")).json()["status"] == "draft"


# ---------------------------------------------------------------------------
# #611: the postal code of a property
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("zip_code", ["abc", "1234", "123456", "12 345", "1234a", "١٢٣٤٥", "D-10115"])
async def test_a_postal_code_that_is_not_five_digits_is_refused_at_the_field(client_a_admin, zip_code):
    body = property_body(zip_code=zip_code)
    response = await client_a_admin.post("/api/properties", json=body)
    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "property_zip_code_invalid", "field": "zip_code",
        "message": "PLZ ungültig: Eine Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115."}
    listed = await client_a_admin.get("/api/properties")
    assert body["name"] not in {item["name"] for item in listed.json()}


@pytest.mark.parametrize(("sent", "stored"), [("10115", "10115"), (" 10115 ", "10115"), ("", ""), ("   ", "")])
async def test_a_five_digit_or_empty_postal_code_is_stored_trimmed(client_a_admin, sent, stored):
    response = await client_a_admin.post("/api/properties", json=property_body(zip_code=sent))
    assert response.status_code == 201, response.text
    assert response.json()["zip_code"] == stored


async def test_the_default_postal_code_stays_empty(client_a_admin):
    response = await client_a_admin.post("/api/properties", json=property_body())
    assert response.status_code == 201 and response.json()["zip_code"] == ""


async def test_changing_the_postal_code_is_checked_and_an_old_one_may_stay(client_a_admin):
    created = await client_a_admin.post("/api/properties", json=property_body(zip_code="10115"))
    property_id = created.json()["id"]
    refused = await client_a_admin.put(f"/api/properties/{property_id}", json={"zip_code": "abc"})
    assert refused.status_code == 422 and refused.json()["detail"]["field"] == "zip_code"
    assert (await client_a_admin.get(f"/api/properties/{property_id}")).json()["zip_code"] == "10115"
    sql("UPDATE property SET zip_code='D-10115' WHERE id=%s", property_id)  # saved before the rule
    renamed = await client_a_admin.put(f"/api/properties/{property_id}", json={"name": "Umbenannt", "zip_code": "D-10115"})
    assert renamed.status_code == 200 and renamed.json()["zip_code"] == "D-10115"
    fixed = await client_a_admin.put(f"/api/properties/{property_id}", json={"zip_code": "80331"})
    assert fixed.status_code == 200 and fixed.json()["zip_code"] == "80331"


async def test_the_csv_preview_reports_the_postal_code_of_a_line(client_a_admin):
    header = ("kind;key;property_key;name;street;zip_code;city;management_type;number;area;heated_area;usage_type;"
              "first_name;last_name;email;phone;company_name")
    rows = [f"property;P{index};;Haus {index};Weg 1;{zip_code};Stadt;MIET;;;;;;;;;"
            for index, zip_code in enumerate(["10115", "abc", ""], start=1)]
    response = await client_a_admin.post("/api/properties/import/preview", json={
        "csv_text": "\r\n".join([header, *rows]) + "\r\n", "data_audience": None})
    assert response.status_code == 200, response.text
    assert [(error["line"], error["field"]) for error in response.json()["errors"]] == [(3, "zip_code")]


# ---------------------------------------------------------------------------
# Ownership: the share as typed, the overlap by constraint name
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("typed", "stored"), [("0,5", "0.500000"), ("33,33", "33.330000"), ("33.33", "33.330000"),
                                               ("50", "50.000000"), ("", None), ("1000", "1000.000000"), ("30.0", "30.000000"),
                                               ("12,125", "12.125000"), ("300.000000", "300.000000"), ("0.333", "0.333000")])
async def test_a_share_is_read_as_it_is_typed(client_a_admin, refusal_seed, typed, stored):
    response = await client_a_admin.post("/api/ownership", json=ownership_body(
        refusal_seed, await new_unit(client_a_admin, refusal_seed), mea_share=typed))
    assert response.status_code == 201, response.text
    assert response.json()["mea_share"] == stored


@pytest.mark.parametrize("typed", ["abc", "0", "-1", "NaN", "1e400", "1000000", "1,2,3"])
async def test_a_share_that_is_not_a_positive_number_is_refused(client_a_admin, refusal_seed, typed):
    response = await client_a_admin.post("/api/ownership", json=ownership_body(
        refusal_seed, await new_unit(client_a_admin, refusal_seed), mea_share=typed))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "ownership_share"


@pytest.mark.parametrize("typed", ["1.000", "12.500", "999.999", " 1.000 "])
async def test_a_share_with_a_dot_that_can_be_a_thousands_dot_is_refused_and_nothing_is_stored(client_a_admin, refusal_seed, typed):
    unit = await new_unit(client_a_admin, refusal_seed)
    response = await client_a_admin.post("/api/ownership", json=ownership_body(refusal_seed, unit, mea_share=typed))
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ownership_share" and "Tausenderpunkt" in detail["message"] and "Dezimalkomma" in detail["message"]
    typed = typed.strip()  # both readings of what was typed, and no generic example
    assert f"Schreiben Sie {typed.replace('.', '')}," in detail["message"] and f"oder {typed.replace('.', ',')} mit" in detail["message"]
    assert "zum Beispiel" not in detail["message"]
    assert (await client_a_admin.get("/api/ownership", params={"unit_id": unit})).json() == []


async def test_ending_an_ownership_before_another_starts_is_an_overlap_answered_in_german(client_a_admin, refusal_seed):
    unit = await new_unit(client_a_admin, refusal_seed)
    first = await client_a_admin.post("/api/ownership", json=ownership_body(refusal_seed, unit, valid_to="2020-12-31"))
    assert first.status_code == 201, first.text
    second = await client_a_admin.post("/api/ownership", json=ownership_body(refusal_seed, unit, valid_from="2021-01-01"))
    assert second.status_code == 201, second.text
    ended = await client_a_admin.patch(f"/api/ownership/{first.json()['id']}", json={"valid_to": "2021-06-30"})
    assert ended.status_code == 409
    assert ended.json()["detail"]["code"] == "ownership_overlap"


# ---------------------------------------------------------------------------
# PR #911: a second booked Storno of one original is the database's refusal, and a 409 for the caller
# ---------------------------------------------------------------------------
async def test_a_second_booked_storno_of_one_original_is_classified_as_already_reversed(app_rw_session, m6_seed):
    from app.core.database_refusal import classify

    session = app_rw_session
    savepoint = await session.begin_nested()
    try:
        await _set_org(session, m6_seed["org_a_id"])
        original = _payment_row(m6_seed)
        await _put(session, m6_seed, original)
        await _put(session, m6_seed, _storno_row(m6_seed, original))
        with pytest.raises(IntegrityError) as raised:
            async with session.begin_nested():
                await _put(session, m6_seed, _storno_row(m6_seed, original))
    finally:
        await savepoint.rollback()
    refusal = classify(raised.value)
    assert (refusal.status, refusal.code) == (409, "payment_already_reversed")
    assert "Stornobuchung" in refusal.message


async def test_reversing_a_payment_that_already_has_its_storno_answers_the_german_409_through_the_route(
        client_a_admin, refusal_seed):
    """`POST /api/payments/{id}/reverse` on a payment whose Storno exists is the database's 409, in German.

    The service refuses an ordinary second call itself (`reversed_by_id` is set, an English 409), so the database's
    unique index is reached only for a Storno that the original does not point at: a Storno written around the
    service, or a concurrent reversal. That state is built here: a booked original and a mirror Storno row, the
    original's `reversed_by_id` left empty. The route must then answer the mapping's `payment_already_reversed`
    and leave the two rows as they were."""
    created = await client_a_admin.post("/api/payments", json=payment_body(refusal_seed))
    assert created.status_code == 201, created.text
    original = created.json()["id"]
    booked = await client_a_admin.post(f"/api/payments/{original}/book")
    assert booked.status_code == 200, booked.text
    storno = str(uuid.uuid4())
    sql("INSERT INTO payment (id, organization_id, bank_account_id, property_id, management_mandate_id, direction, "
        "amount, value_date, payment_type, tenant_profile_id, owner_profile_id, lease_agreement_id, period_year, "
        "period_month, settlement_run_id, reserve_cost_entry_id, reserve_register_entry_id, status, booked_at, "
        "booked_by, reverses_id) SELECT %s, organization_id, bank_account_id, property_id, management_mandate_id, "
        "'OUT', amount, value_date, payment_type, tenant_profile_id, owner_profile_id, lease_agreement_id, "
        "period_year, period_month, settlement_run_id, reserve_cost_entry_id, reserve_register_entry_id, 'booked', "
        "booked_at, booked_by, id FROM payment WHERE id = %s", storno, original)

    response = await client_a_admin.post(f"/api/payments/{original}/reverse")

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "payment_already_reversed"
    assert detail["message"] == "Zu dieser Zahlung gibt es bereits eine Stornobuchung."
    assert original not in response.text and "uq_payment_booked_storno" not in response.text
    assert sql("SELECT count(*) FROM payment WHERE reverses_id = %s", original) == [(1,)]
    assert sql("SELECT reversed_by_id FROM payment WHERE id = %s", original) == [(None,)]


async def test_the_database_message_is_never_what_the_caller_reads(client_a_admin, refusal_seed):
    """Whatever the database says about the offending values stays in the log: the body names only the rule."""
    response = await bank_account_label_256(client_a_admin, refusal_seed)
    assert response.status_code == 422
    assert "BBBB" not in response.text and "varying" not in response.text
    assert set(response.json()) == {"detail"}
