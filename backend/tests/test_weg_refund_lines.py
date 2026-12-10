"""The lines that name the refunds a statement gives back because their Storno was booked after a finalized year charged them, on the
page, in the API and on the PDF (#1260, owner decision on #651).

Every expected figure is worked out by hand from the decision, never read off the code: a refund of 100,00 EUR (value date 10.11.2026)
that the finalized statement 2026 charged is reversed on 14.02.2027, and the statement 2027 says
„Hausgeld, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 100,00 €“ under „Zurückgenommene Rückzahlungen“.
A statement whose record has no `charged_by` on a `taken_back` entry (every one finalized before the key, the Storno of a refund
included) shows none, and its payload, its owner results and its PDF are what they were: the HTML below is pinned by the digest it
had before the lines existed.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timezone

import pytest

from app.api.weg_settlements import OwnerBalanceOut
from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
from app.services.weg_owner_balance import owner_balance_results
from app.services.weg_takebacks import refund_takeback_entries, refund_takeback_lines, takeback_entries, takeback_lines
from tests.test_weg_late_booking_lines import LINE_OF_COST, OWNER, OTHER, P1, P2, P3, html_of, payload_of, run_of

pytestmark = pytest.mark.no_db

R26 = str(uuid.UUID(int=2026))
Q1, Q2, Q3 = (str(uuid.UUID(int=n)) for n in (201, 202, 203))
# the Storno of Q1 was booked on 14.02.2027 at 13:00 UTC, the Berlin day is the 14th as well
BOOKED = {Q1: (date(2026, 11, 10), datetime(2027, 2, 14, 12, 0, tzinfo=timezone.utc)),
          Q2: (date(2026, 12, 5), datetime(2027, 2, 14, 23, 30, tzinfo=timezone.utc)),     # 00:30 on the 15th in Berlin
          Q3: (date(2026, 11, 15), datetime(2027, 3, 1, 9, 0, tzinfo=timezone.utc))}


def taken(movement, kind="HAUSGELD_VORSCHUSS", cash="100.00", paid=None, levy="0.00", charged=(R26,), owner=OWNER, role="taken_back"):
    found = {"owner_profile_id": owner, "movement_id": movement, "type": kind, "role": role, "cash": cash,
             "paid": cash if paid is None else paid, "levy": levy, "out": "0.00"}
    if charged is not None:
        found["charged_by"] = list(charged)
    return found


# ------------------------------------------------------------------------------------------------------- one line per entry
def test_the_example_of_the_decision_is_one_line_with_the_refund_date_the_storno_day_and_the_amount_given_back():
    assert refund_takeback_lines([taken(Q1)], BOOKED) == {OWNER: [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2026-11-10", "reversed_on": "2027-02-14", "amount": "100.00"}]}


def test_the_storno_day_is_the_berlin_day_of_its_booking_not_the_utc_day():
    assert refund_takeback_lines([taken(Q2)], BOOKED)[OWNER][0]["reversed_on"] == "2027-02-15"


def test_the_amount_is_what_the_entry_gives_back_the_paid_of_a_hausgeld_refund_or_a_share_and_the_levy_of_a_sonderzahlung():
    # a share refund whose cover gave back 150,00 of 200,00 is a line of 150,00; a Sonderumlage refund of 1.000,00 is its levy
    found = refund_takeback_lines([taken(Q1, kind="RUECKLAGENANTEIL", cash="200.00", paid="150.00"),
                                   taken(Q3, kind="SONDERZAHLUNG", cash="1000.00", paid="0.00", levy="1000.00")], BOOKED)[OWNER]
    assert [(line["payment_type"], line["amount"]) for line in found] == [("RUECKLAGENANTEIL", "150.00"), ("SONDERZAHLUNG", "1000.00")]


def test_a_partial_refund_is_a_line_of_the_part_that_was_given_back():
    assert refund_takeback_lines([taken(Q1, cash="50.00")], BOOKED)[OWNER][0]["amount"] == "50.00"


def test_an_entry_that_gives_back_nothing_has_no_line_so_no_line_of_zero_ever_appears():
    # a refund of a share that the cover left at paid 0,00 charged the owner nothing: its Storno gives nothing back
    assert refund_takeback_lines([taken(Q1, kind="RUECKLAGENANTEIL", cash="200.00", paid="0.00")], BOOKED) == {}


def test_a_storno_that_cannot_be_read_has_no_line_and_the_others_keep_theirs():
    found = refund_takeback_lines([taken(Q1), taken(str(uuid.UUID(int=999)), cash="30.00")], BOOKED)
    assert [line["amount"] for line in found[OWNER]] == ["100.00"]
    assert refund_takeback_lines([taken(Q1)], {}) == {}


def test_the_lines_are_kept_per_owner_in_the_order_of_the_record():
    found = refund_takeback_lines([taken(Q1), taken(Q2, cash="40.00", owner=OTHER), taken(Q3, cash="25.00")], BOOKED)
    assert {owner: [line["amount"] for line in lines] for owner, lines in found.items()} == {OWNER: ["100.00", "25.00"], OTHER: ["40.00"]}


def test_only_a_taken_back_entry_that_names_the_charging_statements_is_a_refund_take_back_and_it_is_no_credit_take_back():
    # `charged_by` and `credited_by` are exclusive: a take-back of a credit (#1121) is not a line here, and the other way round
    credit = {**taken(Q2, charged=None, cash="-600.00"), "credited_by": [R26]}
    refund = taken(Q1)
    payload = {"inputs": {"payment_record": [credit, refund, taken(Q3, charged=None), taken(Q3, role="netted"),
                                             taken(Q3, role="carried")]}}
    assert refund_takeback_entries(payload) == [refund]
    assert takeback_entries(payload) == [credit]
    assert refund_takeback_lines([credit], BOOKED) == {} and takeback_lines([refund], BOOKED, {R26: (date(2026, 1, 1), date(2026, 12, 31))}) == {}
    assert refund_takeback_entries({"inputs": {}}) == [] and refund_takeback_entries(None) == [] and refund_takeback_entries({}) == []


# ------------------------------------------------------------------------------------------------ the owner results (the API)
LINE = {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2026-11-10", "reversed_on": "2027-02-14", "amount": "100.00"}


def test_the_owner_result_carries_the_refund_lines_of_its_owner_only_and_none_without_them():
    payload = payload_of()
    assert owner_balance_results(payload, None, None, None, None, {OWNER: [LINE]})[0]["refund_takebacks"] == [LINE]
    assert "refund_takebacks" not in owner_balance_results(payload, None, None, None, None, {OTHER: [LINE]})[0]
    assert "refund_takebacks" not in owner_balance_results(payload, None, None, None, None, {})[0]
    assert "refund_takebacks" not in owner_balance_results(payload)[0]
    every = owner_balance_results(payload, None, None, {OWNER: [{"amount": "1.00"}]}, {OWNER: [{"amount": "2.00"}]}, {OWNER: [LINE]})[0]
    assert (every["takebacks"], every["late_bookings"], every["refund_takebacks"]) == ([{"amount": "1.00"}], [{"amount": "2.00"}], [LINE])


def test_the_api_model_leaves_the_key_out_where_there_is_no_line_and_draws_it_where_there_is_one():
    result = owner_balance_results(payload_of())[0]
    assert "refund_takebacks" not in OwnerBalanceOut(**result).model_dump(mode="json")
    assert OwnerBalanceOut(**{**result, "refund_takebacks": [LINE]}).model_dump(mode="json")["refund_takebacks"] == [LINE]
    late = {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2026-12-05", "closed": None, "amount": "-100.00"}
    assert OwnerBalanceOut(**{**result, "late_bookings": [late]}).model_dump(mode="json")["late_bookings"] == [late]


# ------------------------------------------------------------------------------------------------------------- the PDF text
def pdf_html(refunds=None, **lines):
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    extra = {key: value for key, value in (("refund_takebacks", refunds), *lines.items()) if value is not None}
    return build_weg_jahresabrechnung_html(run_of(payload_of()), [LINE_OF_COST], **extra)


def test_the_pdf_names_the_refund_given_back_once_with_the_text_of_the_decision():
    html = pdf_html({OWNER: [LINE]})
    assert html.count("Hausgeld, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 100,00 EUR") == 1
    assert html.count("Zurückgenommene Rückzahlungen") == 1
    assert "Zurückgenommene Gutschriften" not in html and "Nachträglich gebuchte Zahlungen" not in html


def test_the_pdf_paragraph_of_the_refunds_mirrors_the_one_of_the_credits():
    html = pdf_html({OWNER: [LINE]})
    assert ("<p>Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach "
            "storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene "
            "Abrechnung bleibt unverändert.</p>") in html


def test_the_pdf_names_every_type_and_every_line_of_the_owner():
    lines = {OWNER: [
        {**LINE, "payment_type": "RUECKLAGENANTEIL", "amount": "1000.00"},
        {**LINE, "payment_type": "SONDERZAHLUNG", "value_date": "2026-11-15", "amount": "250.50"}]}
    html = pdf_html(lines)
    assert "Rücklagenanteil, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 1.000,00 EUR" in html
    assert "Sonderumlage, Rückzahlung vom 15.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 250,50 EUR" in html
    assert html.count("<li>") == 2 and html.count("Zurückgenommene Rückzahlungen") == 1


def test_the_blocks_come_in_the_order_credits_taken_back_refunds_taken_back_late_payments_each_with_its_own_list():
    credits = {OWNER: [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01", "reversed_on": "2026-02-10",
                        "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "600.00"}]}
    late = {OWNER: [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-05",
                     "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "-200.00"}]}
    html = pdf_html({OWNER: [LINE]}, takebacks=credits, late_bookings=late)
    assert html.index("Zurückgenommene Gutschriften") < html.index("Zurückgenommene Rückzahlungen") < html.index("Nachträglich gebuchte Zahlungen")
    assert html.count("<ul>") == 3


def test_an_owner_without_a_refund_line_has_no_paragraph_not_an_empty_one():
    # unknown versus zero: no refund given back is no paragraph at all
    assert "Zurückgenommene Rückzahlungen" not in pdf_html({OTHER: [LINE]})
    assert "Zurückgenommene Rückzahlungen" not in pdf_html({OWNER: []})
    assert pdf_html({OWNER: []}) == pdf_html() == pdf_html({})


# ----------------------------------------------------------------------- statements before this key: nothing of them changes
UNNAMED = [  # a statement of m4.19.0 frozen before the keys of #1260: its late refund names no year, the Storno of its refund no statement
    {"owner_profile_id": OWNER, "movement_id": P1, "type": "HAUSGELD_VORSCHUSS", "role": "carried", "cash": "-200.00",
     "paid": "-200.00", "levy": "0.00", "out": "0.00"},
    {"owner_profile_id": OWNER, "movement_id": P2, "type": "HAUSGELD_VORSCHUSS", "role": "taken_back", "cash": "200.00",
     "paid": "200.00", "levy": "0.00", "out": "0.00"},
    {"owner_profile_id": OWNER, "movement_id": P3, "type": "HAUSGELD_VORSCHUSS", "role": "received", "cash": "1200.00",
     "paid": "1200.00", "levy": "0.00", "out": "0.00"}]
# the sha256 of the HTML that `build_weg_jahresabrechnung_html` gave for such a statement before the lines of #1260 existed
UNNAMED_HTML_SHA256 = "68dd57553ccbe4367191e56e689d8dea92b091c1695cc030cde0c2c3b6f7ec4c"


def test_a_statement_frozen_before_the_keys_shows_no_refund_line_and_its_results_and_html_are_what_they_were():
    from app.services.weg_late_bookings import late_booking_entries

    payload = payload_of(record=UNNAMED, version="m4.19.0")
    assert refund_takeback_entries(payload) == [] and late_booking_entries(payload) == [] and takeback_entries(payload) == []
    results = owner_balance_results(payload)
    assert not {"refund_takebacks", "late_bookings", "takebacks"} & set(results[0])
    html = html_of(payload)
    assert "Zurückgenommene Rückzahlungen" not in html and "Rückzahlung" not in html and "bereits abgeschlossen" not in html
    assert hashlib.sha256(html.encode()).hexdigest() == UNNAMED_HTML_SHA256
    assert pdf_html_of(payload, {}) == html and pdf_html_of(payload, {OTHER: [LINE]}) == html


def pdf_html_of(payload, refunds):
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    return build_weg_jahresabrechnung_html(run_of(payload), [LINE_OF_COST], refund_takebacks=refunds)


def test_the_pdf_bytes_of_a_statement_without_lines_are_the_same_whatever_is_passed_for_the_refund_lines():
    payload = payload_of(record=UNNAMED, version="m4.19.0")
    plain = render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST])
    assert plain.startswith(b"%PDF") and render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST]) == plain
    assert render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST], refund_takebacks={}) == plain
    assert render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST], refund_takebacks={OTHER: [LINE]}) == plain
