"""The lines that name the payments a statement credits for a year that was already closed, on the page, in the API and on the PDF
(#1122, part G of #1002).

Every expected figure is worked out by hand from the example of the issue, never read off the code: the Jahresabrechnung 2026 of an
owner whose Hausgeld of 600,00 EUR (value date 20.11.2025) was booked on 01.03.2026, after the statement 2025 was finalized, shows
one line „Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €“. A statement whose
record has no `closed_by` (every one finalized by m4.18.0 or older, the `carried` entries of #907 included) shows no line, and its
payload, its owner results and its PDF are what they were: the HTML below is pinned by the digest it had before the lines existed.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.weg_settlements import OwnerBalanceOut
from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html, render_weg_jahresabrechnung_pdf
from app.services.weg_late_bookings import late_booking_entries, late_booking_lines
from app.services.weg_owner_balance import owner_balance_results

pytestmark = pytest.mark.no_db

OWNER, OTHER = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
R25, R26 = (str(uuid.UUID(int=n)) for n in (2025, 2026))
P1, P2, P3 = (str(uuid.UUID(int=n)) for n in (101, 102, 103))
PERIODS = {R25: (date(2025, 1, 1), date(2025, 12, 31)), R26: (date(2026, 1, 1), date(2026, 12, 31))}


def row(movement, kind="HAUSGELD_VORSCHUSS", role="carried", cash="600.00", paid=None, levy="0.00", out="0.00", closed=R25,
        owner=OWNER):
    found = {"owner_profile_id": owner, "movement_id": movement, "type": kind, "role": role, "cash": cash,
             "paid": cash if paid is None else paid, "levy": levy, "out": out}
    if closed is not None:
        found["closed_by"] = closed
    return found


def lines_of(entries, value_dates, runs=PERIODS):
    return late_booking_lines(entries, value_dates, runs)


# ------------------------------------------------------------------------------------------------------- one line per entry
def test_the_example_of_the_issue_is_one_line_with_the_payment_date_the_closed_year_and_the_amount():
    assert lines_of([row(P1)], {P1: date(2025, 11, 20)}) == {OWNER: [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20",
        "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "600.00"}]}


def test_the_amount_of_a_hausgeld_line_is_its_cash_and_a_sonderzahlung_line_is_its_levy():
    found = lines_of([row(P1, cash="450.00"), row(P2, kind="SONDERZAHLUNG", cash="1000.00", paid="0.00", levy="1000.00")],
                     {P1: date(2025, 11, 20), P2: date(2025, 11, 15)})[OWNER]
    assert [(line["payment_type"], line["amount"]) for line in found] == [("HAUSGELD_VORSCHUSS", "450.00"), ("SONDERZAHLUNG", "1000.00")]


def test_a_late_share_shows_its_whole_cash_at_cover_nothing_and_at_a_cover_that_is_less_than_its_cash():
    # row 30 / L08: a share of 1.000,00 that the Hausgeld Soll covers with nothing (paid 0,00) is a line of 1.000,00; row 30 with a
    # Hausgeld of 11.500,00 in 2026 (cover 500,00, out 500,00) is a line of 1.000,00 as well: what the statement counts of the payment
    covered_nothing = row(P1, kind="RUECKLAGENANTEIL", cash="1000.00", paid="0.00")
    covered_in_part = row(P2, kind="RUECKLAGENANTEIL", cash="1000.00", paid="500.00", out="500.00")
    found = lines_of([covered_nothing, covered_in_part], {P1: date(2025, 11, 20), P2: date(2025, 11, 21)})[OWNER]
    assert [(line["payment_type"], line["amount"]) for line in found] == [("RUECKLAGENANTEIL", "1000.00")] * 2


def test_a_late_refund_is_a_line_of_its_negative_cash_and_a_cash_of_nothing_is_none_so_no_line_of_zero_ever_appears():
    # #1260: a late refund counts negative (cash -200,00) and names the closed year like a credit; the line shows what the statement
    # counts of it, with its sign. A cash of 0,00 is no line, and an entry that names no statement has none
    stored = {P1: date(2025, 11, 20), P2: date(2025, 12, 5), P3: date(2025, 12, 6)}
    assert lines_of([row(P1, cash="0.00", paid="0.00"), row(P2, cash="-200.00"), row(P3)], stored) == {OWNER: [
        {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-05",
         "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "-200.00"},
        {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-06",
         "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "600.00"}]}
    assert lines_of([row(P1, cash="0.00"), row(P2, cash="-200.00", closed=None)], stored) == {}


def test_a_partial_refund_a_refund_of_every_type_and_a_kept_refund_are_lines_of_their_own_negative_cash():
    stored = {P1: date(2025, 12, 20), P2: date(2025, 12, 5), P3: date(2025, 11, 15)}
    found = lines_of([row(P1, cash="-50.00"), row(P2, kind="RUECKLAGENANTEIL", cash="-200.00", paid="0.00"),
                      row(P3, kind="SONDERZAHLUNG", cash="-1000.00", paid="0.00", levy="-1000.00", role="kept")], stored)[OWNER]
    assert [(line["payment_type"], line["value_date"], line["amount"]) for line in found] == [
        ("HAUSGELD_VORSCHUSS", "2025-12-20", "-50.00"), ("RUECKLAGENANTEIL", "2025-12-05", "-200.00"),
        ("SONDERZAHLUNG", "2025-11-15", "-1000.00")]


def test_a_late_refund_and_a_late_credit_of_one_owner_keep_the_order_of_the_record_and_each_owner_has_his_own():
    stored = {P1: date(2025, 11, 20), P2: date(2025, 12, 5), P3: date(2025, 12, 5)}
    found = lines_of([row(P1), row(P2, cash="-200.00"), row(P3, cash="-80.00", owner=OTHER)], stored)
    assert {owner: [line["amount"] for line in lines] for owner, lines in found.items()} == {OWNER: ["600.00", "-200.00"], OTHER: ["-80.00"]}


def test_a_statement_that_cannot_be_read_leaves_the_period_out_and_the_line_names_the_payment_only():
    # a user whose grant covers one scope reads the periods of the statements of that scope only: the period of one they may not
    # read is never named, and nothing else of the line changes
    found = lines_of([row(P1, closed=str(uuid.UUID(int=9)))], {P1: date(2025, 11, 20)})[OWNER]
    assert found == [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20", "closed": None, "amount": "600.00"}]
    assert lines_of([row(P1)], {P1: date(2025, 11, 20)}, runs={})[OWNER][0]["closed"] is None


def test_a_payment_that_cannot_be_read_has_no_line_and_the_others_keep_theirs():
    assert [line["amount"] for line in lines_of([row(P1), row(P2, cash="300.00")], {P2: date(2025, 11, 20)})[OWNER]] == ["300.00"]
    assert lines_of([row(P1)], {}) == {}


def test_an_entry_that_is_not_carried_or_names_no_closed_year_has_no_line():
    stored = {P1: date(2025, 11, 20), P2: date(2025, 11, 20)}
    assert lines_of([row(P1, closed=None), row(P2, role="received", closed=R25)], stored) == {}
    assert lines_of([], stored) == {}


def test_the_lines_are_kept_per_owner_in_the_order_of_the_record():
    stored = {m: date(2025, 11, 20) for m in (P1, P2, P3)}
    found = lines_of([row(P1, owner=OWNER), row(P2, owner=OTHER, cash="100.00"), row(P3, owner=OWNER, cash="50.00")], stored)
    assert {owner: [line["amount"] for line in lines] for owner, lines in found.items()} == {OWNER: ["600.00", "50.00"], OTHER: ["100.00"]}


def test_a_kept_entry_that_names_a_closed_year_is_a_line_like_a_carried_one():
    # row 21k: the correction of 2026 keeps the November payment (its Storno is taken back by 2027) and names the root of 2025 again
    stored = {P1: date(2025, 11, 20), P2: date(2025, 11, 20), P3: date(2025, 11, 20)}
    assert lines_of([row(P1, role="kept")], stored) == lines_of([row(P1)], stored) == {OWNER: [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20",
        "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "600.00"}]}
    # the roles that are no credit have no line whatever they name: a pair that nets, a take-back, a rounding
    assert lines_of([row(P1, role="netted"), row(P2, role="taken_back", cash="-600.00"), row(P3, role="rounding")], stored) == {}


def test_the_entries_are_read_from_the_frozen_record_of_a_payload_and_only_a_carried_or_kept_entry_with_closed_by_has_any():
    named, kept = row(P1), row(P3, role="kept")
    payload = {"inputs": {"payment_record": [row(P2, role="received", closed=None), row(P3, closed=None), named, kept,
                                             row(P2, role="netted")]}}
    assert late_booking_entries(payload) == [named, kept]
    assert late_booking_entries({"inputs": {}}) == [] and late_booking_entries(None) == [] and late_booking_entries({}) == []


# ------------------------------------------------------------------------------------------------ the owner results (the API)
def payload_of(owner=OWNER, *, record=(), version="m4.19.0", transition=None):
    inputs = {"owner_periods": [], "units": [], "payment_record": list(record)}
    if transition:
        inputs["payment_transition"] = {"previous_period": transition}
    return {"run_type": "WEG_JAHRESABRECHNUNG", "engine_version": version, "period": {"start": "2026-01-01", "end": "2026-12-31"},
            "inputs": inputs,
            "result": {"owners": [{"owner_profile_id": owner, "owner_cost_total": "7200.00", "abrechnungsspitze": "0.00",
                                   "plan_soll": "7200.00", "paid": "600.00", "account_balance": "6600.00",
                                   "payment_amount": "6600.00"}]}}


LINE = {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20", "closed": {"start": "2025-01-01", "end": "2025-12-31"},
        "amount": "600.00"}


def test_the_owner_result_carries_the_lines_of_its_owner_only_and_none_without_them():
    payload = payload_of()
    assert owner_balance_results(payload, None, None, None, {OWNER: [LINE]})[0]["late_bookings"] == [LINE]
    assert "late_bookings" not in owner_balance_results(payload, None, None, None, {OTHER: [LINE]})[0]
    assert "late_bookings" not in owner_balance_results(payload, None, None, None, {})[0]
    assert "late_bookings" not in owner_balance_results(payload)[0]
    both = owner_balance_results(payload, None, None, {OWNER: [{"amount": "1.00"}]}, {OWNER: [LINE]})[0]
    assert (both["takebacks"], both["late_bookings"]) == ([{"amount": "1.00"}], [LINE])


def test_the_api_model_leaves_the_key_out_where_there_is_no_line_and_draws_it_where_there_is_one():
    result = owner_balance_results(payload_of())[0]
    assert "late_bookings" not in OwnerBalanceOut(**result).model_dump(mode="json")
    assert OwnerBalanceOut(**{**result, "late_bookings": [LINE]}).model_dump(mode="json")["late_bookings"] == [LINE]
    unread = {**LINE, "closed": None}
    assert OwnerBalanceOut(**{**result, "late_bookings": [unread]}).model_dump(mode="json")["late_bookings"] == [unread]


# ------------------------------------------------------------------------------------------------------------- the PDF text
def run_of(payload):
    return SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version=payload["engine_version"],
                           period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))


LINE_OF_COST = SimpleNamespace(addressee_owner_profile_id=uuid.UUID(OWNER), line_type="OWNER_COST_TOTAL",
                               label="Summe anteilige Kosten (Ist)", amount=Decimal("7200.00"), sort_order=1)


def html_of(payload, takebacks=None, late_bookings=None):
    extra = {key: value for key, value in (("takebacks", takebacks), ("late_bookings", late_bookings)) if value is not None}
    return build_weg_jahresabrechnung_html(run_of(payload), [LINE_OF_COST], **extra)


def test_the_pdf_names_the_late_payment_once_with_the_text_of_the_issue():
    html = html_of(payload_of(), late_bookings={OWNER: [LINE]})
    assert html.count("Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 EUR") == 1
    assert html.count("Nachträglich gebuchte Zahlungen") == 1
    assert "zurückgenommen" not in html and "Zurückgenommene Gutschriften" not in html


def test_the_pdf_names_a_late_refund_with_the_text_of_the_decision_a_negative_line_in_the_same_paragraph():
    # owner decision of #651: „Hausgeld, Rückzahlung vom {Wertstellung} (Abrechnung {Zeitraum} bereits abgeschlossen): −{Betrag}“, in the
    # paragraph „Nachträglich gebuchte Zahlungen“ with the late credits; the PDF writes its amounts as „… EUR“ and keeps the minus sign
    refund = {**LINE, "value_date": "2025-12-05", "amount": "-100.00"}
    html = html_of(payload_of(), late_bookings={OWNER: [LINE, refund]})
    assert html.count("Hausgeld, Rückzahlung vom 05.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): \u2212100,00 EUR") == 1
    assert html.count("Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 EUR") == 1
    assert html.count("Nachträglich gebuchte Zahlungen") == 1 and html.count("<ul>") == 1
    assert "Zurückgenommene Rückzahlungen" not in html


def test_the_pdf_names_a_late_refund_of_every_type_and_one_whose_statement_cannot_be_read_names_none():
    lines = {OWNER: [
        {"payment_type": "RUECKLAGENANTEIL", "value_date": "2025-12-05", "closed": {"start": "2025-01-01", "end": "2025-12-31"},
         "amount": "-1000.00"},
        {"payment_type": "SONDERZAHLUNG", "value_date": "2025-11-15", "closed": None, "amount": "-1000.00"}]}
    html = html_of(payload_of(), late_bookings=lines)
    assert "Rücklagenanteil, Rückzahlung vom 05.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): \u22121.000,00 EUR" in html
    assert "Sonderumlage, Rückzahlung vom 15.11.2025: \u22121.000,00 EUR" in html


def test_the_pdf_paragraph_states_only_what_the_frozen_key_means_so_it_holds_for_every_line():
    # rows L12, T1 and H1: a prepayment of 20.12.2025 for January was booked on 20.12.2025, before 2025 was finalized, and the statement
    # of 2025 (counted by the assigned month) did not contain it; a payment of 1.200,00 assigned to the whole short year 2025 is counted
    # by that statement in part. The paragraph says only that what the closed statement does not contain counts once in this one: it is
    # true of a payment booked after the year, of one left to a later year, and of one held in part
    html = html_of(payload_of(), late_bookings={OWNER: [{**LINE, "value_date": "2025-12-20"}]})
    assert ("<p>Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, "
            "zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.</p>") in html
    assert "gebucht wurde" not in html and "zählt deshalb" not in html and "Eine Zahlung, die in der abgeschlossenen" not in html


def test_the_pdf_names_every_type_and_a_line_whose_statement_cannot_be_read_names_none():
    lines = {OWNER: [
        {"payment_type": "RUECKLAGENANTEIL", "value_date": "2025-11-20", "closed": {"start": "2025-01-01", "end": "2025-12-31"},
         "amount": "1000.00"},
        {"payment_type": "SONDERZAHLUNG", "value_date": "2025-11-15", "closed": None, "amount": "1000.00"}]}
    html = html_of(payload_of(), late_bookings=lines)
    assert "Rücklagenanteil, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 1.000,00 EUR" in html
    assert "Sonderumlage, Zahlung vom 15.11.2025: 1.000,00 EUR" in html


def test_the_block_comes_after_the_take_backs_and_each_has_its_own_paragraph_and_list():
    taken = {OWNER: [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01", "reversed_on": "2026-02-10",
                      "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "600.00"}]}
    html = html_of(payload_of(), takebacks=taken, late_bookings={OWNER: [LINE]})
    assert html.index("Zurückgenommene Gutschriften") < html.index("Nachträglich gebuchte Zahlungen")
    assert html.count("<ul>") == 2


# ----------------------------------------------------------------------- statements before this key: nothing of them changes
M418_RECORD = [  # a statement of m4.18.0 with the entries of #907: a payment of the year before carried by the transition year
    {"owner_profile_id": OWNER, "movement_id": P1, "type": "HAUSGELD_VORSCHUSS", "role": "carried", "cash": "600.00",
     "paid": "600.00", "levy": "0.00"},
    {"owner_profile_id": OWNER, "movement_id": P2, "type": "HAUSGELD_VORSCHUSS", "role": "taken_back", "cash": "-600.00",
     "paid": "-600.00", "levy": "0.00"},
    {"owner_profile_id": OWNER, "movement_id": P3, "type": "HAUSGELD_VORSCHUSS", "role": "received", "cash": "1200.00",
     "paid": "1200.00", "levy": "0.00"}]
# the sha256 of the HTML that `build_weg_jahresabrechnung_html` gave for such a statement before any line existed (the digest the
# statement of m4.18.0 with a #907 take-back of `test_weg_takeback_lines.py` has: the entries are not drawn, only the lines are)
M418_HTML_SHA256 = "b938a09b1fd5aa88c8743e93094720189956c11dbf9d4c86633dae1cf87ffa98"


def m418_payload():
    return payload_of(record=M418_RECORD, version="m4.18.0", transition={"start": "2025-01-01", "end": "2025-12-31"})


def test_a_statement_of_m418_with_a_907_carried_entry_shows_no_line_and_its_owner_results_and_html_are_what_they_were():
    payload = m418_payload()
    assert late_booking_entries(payload) == []
    results = owner_balance_results(payload)
    assert results == [{"owner_profile_id": OWNER, "owner_cost_total": "7200.00", "abrechnungsspitze": "0.00", "plan_soll": "7200.00",
                        "paid": "600.00", "account_balance": "6600.00", "payment_amount": "6600.00", "ownership_periods": []}]
    assert json.dumps(OwnerBalanceOut(**results[0]).model_dump(mode="json"), sort_keys=True) == json.dumps({
        **results[0], "levy_soll": None, "levy_paid": None, "levy_balance": None, "units": None}, sort_keys=True)
    html = html_of(payload)
    assert "Nachträglich gebuchte Zahlungen" not in html and "bereits abgeschlossen" not in html
    assert hashlib.sha256(html.encode()).hexdigest() == M418_HTML_SHA256
    assert html_of(payload, late_bookings={}) == html and html_of(payload, late_bookings={OTHER: [LINE]}) == html


def test_a_carried_entry_of_the_new_engine_without_closed_by_changes_nothing_either():
    payload = payload_of(record=[row(P1, closed=None)])
    assert late_booking_entries(payload) == []
    assert html_of(payload) == html_of(payload, late_bookings={})


def test_the_pdf_bytes_of_a_statement_without_lines_are_the_same_whatever_is_passed_for_the_lines():
    payload = m418_payload()
    plain = render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST])
    assert plain.startswith(b"%PDF") and render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST]) == plain
    assert render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST], late_bookings={}) == plain
    assert render_weg_jahresabrechnung_pdf(run_of(payload), [LINE_OF_COST], late_bookings={OTHER: [{"amount": "1.00"}]}) == plain
