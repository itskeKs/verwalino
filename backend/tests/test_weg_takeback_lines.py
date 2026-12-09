"""The lines that name the credits a Storno took back, on the page, in the API and on the PDF (#1121, part F of #916).

Every expected figure is worked out by hand from the example of the issue, never read off the code: the Jahresabrechnung 2026 of an
owner whose payment of 01.12.2025 (600,00 EUR Hausgeld) was credited by the statement 2025 and reversed on 10.02.2026 shows one
line „Hausgeld, Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am 10.02.2026,
zurückgenommen 600,00 €“. A statement whose record has no `credited_by` (every one finalized by m4.18.0 or older) shows no line, and
its payload, its owner results and its PDF are what they were: the HTML below is pinned by the digest it had before the lines existed.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.weg_settlements import OwnerBalanceOut
from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html, render_weg_jahresabrechnung_pdf
from app.services.weg_owner_balance import owner_balance_results
from app.services.weg_takebacks import takeback_entries, takeback_lines

pytestmark = pytest.mark.no_db

OWNER, OTHER = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
R25, R26, R27 = (str(uuid.UUID(int=n)) for n in (2025, 2026, 2027))
Q1, Q2, Q3 = (str(uuid.UUID(int=n)) for n in (101, 102, 103))
PERIODS = {R25: (date(2025, 1, 1), date(2025, 12, 31)), R26: (date(2026, 1, 1), date(2026, 12, 31)),
           R27: (date(2027, 1, 1), date(2027, 12, 31))}


def booked(day: str, hour: int = 12) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00").replace(tzinfo=timezone.utc)


def row(movement, kind="HAUSGELD_VORSCHUSS", role="taken_back", cash="-600.00", paid="-600.00", levy="0.00", out="0.00",
        credited=(R25,), owner=OWNER):
    found = {"owner_profile_id": owner, "movement_id": movement, "type": kind, "role": role, "cash": cash, "paid": paid,
             "levy": levy, "out": out}
    if credited is not None:
        found["credited_by"] = list(credited)
    return found


def lines_of(entries, stornos, runs=PERIODS):
    return takeback_lines(entries, stornos, runs)


# ------------------------------------------------------------------------------------------------------- one line per entry
def test_the_example_of_the_issue_is_one_line_with_the_payment_date_the_year_that_credited_it_the_storno_day_and_the_amount():
    stornos = {Q1: (date(2025, 12, 1), booked("2026-02-10"))}
    assert lines_of([row(Q1)], stornos) == {OWNER: [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01", "reversed_on": "2026-02-10",
        "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "600.00"}]}


def test_the_storno_day_is_the_berlin_day_of_its_booking_not_the_utc_day():
    # booked at 23:30 UTC on 31.12.2025 = 00:30 on 01.01.2026 in Berlin; and at 22:30 UTC = 23:30 on the same day
    stornos = {Q1: (date(2025, 12, 1), booked("2025-12-31", 23)), Q2: (date(2025, 12, 1), booked("2025-12-31", 22))}
    found = lines_of([row(Q1), row(Q2)], stornos)[OWNER]
    assert [line["reversed_on"] for line in found] == ["2026-01-01", "2025-12-31"]


def test_the_amount_of_a_line_is_the_magnitude_of_the_credit_taken_back_never_a_minus_sign():
    # the take-back of a credit is negative in the record (paid -600,00, -300,00); the line says how much was taken back
    stornos = {Q1: (date(2025, 12, 1), booked("2026-02-10")), Q2: (date(2025, 12, 5), booked("2026-02-11"))}
    found = lines_of([row(Q1, paid="-600.00"), row(Q2, paid="-300.00", cash="-300.00")], stornos)[OWNER]
    assert [line["amount"] for line in found] == ["600.00", "300.00"]


def test_a_reversed_refund_has_no_line_because_the_record_names_no_crediting_statement_for_it():
    # 2025 charged the owner 200,00 by a refund and 2026 gives it back (paid +200,00): that takes no credit back, so its
    # entry has no `credited_by` (`Placement.credited_by`) and the lines have nothing to say about it, next to the line of a
    # reversed payment
    stornos = {Q1: (date(2025, 12, 1), booked("2026-02-10")), Q2: (date(2025, 12, 5), booked("2026-02-11"))}
    refund = row(Q2, paid="200.00", cash="200.00", credited=None)
    assert [line["amount"] for line in lines_of([row(Q1, paid="-600.00"), refund], stornos)[OWNER]] == ["600.00"]
    assert lines_of([refund], stornos) == {}
    assert takeback_entries({"inputs": {"payment_record": [refund]}}) == []


def test_a_sonderzahlung_line_is_its_levy_not_its_paid():
    stornos = {Q1: (date(2025, 11, 15), booked("2026-02-10"))}
    found = lines_of([row(Q1, kind="SONDERZAHLUNG", cash="-1000.00", paid="0.00", levy="-1000.00")], stornos)[OWNER]
    assert [(line["payment_type"], line["amount"]) for line in found] == [("SONDERZAHLUNG", "1000.00")]


def test_a_share_line_is_the_paid_that_was_credited_not_the_cash_of_the_share():
    # row 28: the share of 600,00 was covered by 500,00; the take-back has cash -600,00 and paid -500,00
    stornos = {Q1: (date(2025, 9, 10), booked("2026-02-10"))}
    found = lines_of([row(Q1, kind="RUECKLAGENANTEIL", cash="-600.00", paid="-500.00", out="-500.00")], stornos)[OWNER]
    assert [(line["payment_type"], line["amount"]) for line in found] == [("RUECKLAGENANTEIL", "500.00")]


def test_several_crediting_statements_are_named_in_the_order_the_record_froze_them_which_is_the_order_of_their_periods():
    stornos = {Q1: (date(2025, 12, 10), booked("2027-02-10"))}
    found = lines_of([row(Q1, credited=(R25, R26))], stornos)[OWNER]
    assert found[0]["credited"] == [{"start": "2025-01-01", "end": "2025-12-31"}, {"start": "2026-01-01", "end": "2026-12-31"}]


def test_a_statement_that_cannot_be_read_is_left_out_of_the_years_and_a_line_without_any_year_names_none():
    stornos = {Q1: (date(2025, 12, 1), booked("2026-02-10"))}
    only = lines_of([row(Q1, credited=(R25, str(uuid.UUID(int=9))))], stornos)[OWNER]
    assert only[0]["credited"] == [{"start": "2025-01-01", "end": "2025-12-31"}]
    none = lines_of([row(Q1)], stornos, runs={})[OWNER]
    assert (none[0]["credited"], none[0]["amount"]) == ([], "600.00")


def test_an_entry_that_is_not_a_take_back_or_names_no_crediting_statement_has_no_line():
    stornos = {Q1: (date(2025, 12, 1), booked("2026-02-10")), Q2: (date(2025, 12, 1), booked("2026-02-10"))}
    assert lines_of([row(Q1, credited=None), row(Q2, role="received", credited=(R25,))], stornos) == {}
    assert lines_of([], stornos) == {}


def test_an_entry_whose_storno_cannot_be_read_has_no_line_and_the_others_keep_theirs():
    stornos = {Q2: (date(2025, 12, 1), booked("2026-02-10"))}
    assert [line["amount"] for line in lines_of([row(Q1), row(Q2, paid="-300.00")], stornos)[OWNER]] == ["300.00"]


def test_the_lines_are_kept_per_owner_in_the_order_of_the_record():
    stornos = {m: (date(2025, 12, 1), booked("2026-02-10")) for m in (Q1, Q2, Q3)}
    found = lines_of([row(Q1, owner=OWNER), row(Q2, owner=OTHER, paid="-100.00"), row(Q3, owner=OWNER, paid="-50.00")], stornos)
    assert {owner: [line["amount"] for line in lines] for owner, lines in found.items()} == {OWNER: ["600.00", "50.00"], OTHER: ["100.00"]}


def test_the_entries_are_read_from_the_frozen_record_of_a_payload_and_only_a_payload_with_credited_by_has_any():
    taken = row(Q1)
    plain = row(Q2, credited=None)
    payload = {"inputs": {"payment_record": [row(Q3, role="received", credited=None), plain, taken]}}
    assert takeback_entries(payload) == [taken]
    assert takeback_entries({"inputs": {}}) == [] and takeback_entries(None) == [] and takeback_entries({}) == []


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


def test_the_owner_result_carries_the_lines_of_its_owner_only_and_none_without_them():
    lines = {OWNER: [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01", "reversed_on": "2026-02-10",
                      "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "600.00"}]}
    payload = payload_of()
    assert owner_balance_results(payload, None, None, lines)[0]["takebacks"] == lines[OWNER]
    assert "takebacks" not in owner_balance_results(payload, None, None, {OTHER: lines[OWNER]})[0]
    assert "takebacks" not in owner_balance_results(payload, None, None, {})[0]
    assert "takebacks" not in owner_balance_results(payload)[0]


def test_the_api_model_leaves_the_key_out_where_there_is_no_line_and_draws_it_where_there_is_one():
    result = owner_balance_results(payload_of())[0]
    assert "takebacks" not in OwnerBalanceOut(**result).model_dump(mode="json")
    with_line = {**result, "takebacks": [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01",
                                          "reversed_on": "2026-02-10", "credited": [{"start": "2025-01-01", "end": "2025-12-31"}],
                                          "amount": "600.00"}]}
    assert OwnerBalanceOut(**with_line).model_dump(mode="json")["takebacks"] == with_line["takebacks"]


# ------------------------------------------------------------------------------------------------------------- the PDF text
def html_of(payload, takebacks=None):
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version=payload["engine_version"],
                          period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))
    line = SimpleNamespace(addressee_owner_profile_id=uuid.UUID(OWNER), line_type="OWNER_COST_TOTAL",
                           label="Summe anteilige Kosten (Ist)", amount=Decimal("7200.00"), sort_order=1)
    return build_weg_jahresabrechnung_html(run, [line], **({"takebacks": takebacks} if takebacks is not None else {}))


def test_the_pdf_names_the_credit_taken_back_once_with_the_text_of_the_issue():
    lines = {OWNER: [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-12-01", "reversed_on": "2026-02-10",
                      "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "600.00"}]}
    html = html_of(payload_of(), lines)
    assert html.count("Hausgeld, Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, "
                      "storniert am 10.02.2026, zurückgenommen 600,00 EUR") == 1
    assert html.count("Zurückgenommene Gutschriften") == 1


def test_the_pdf_names_several_years_and_every_type_and_a_line_without_a_year_names_none():
    lines = {OWNER: [
        {"payment_type": "RUECKLAGENANTEIL", "value_date": "2025-07-05", "reversed_on": "2027-02-10",
         "credited": [{"start": "2025-01-01", "end": "2025-12-31"}, {"start": "2026-01-01", "end": "2026-12-31"}], "amount": "500.00"},
        {"payment_type": "SONDERZAHLUNG", "value_date": "2025-03-15", "reversed_on": "2027-03-01", "credited": [], "amount": "1000.00"},
    ]}
    html = html_of(payload_of(), lines)
    assert ("Rücklagenanteil, Zahlung vom 05.07.2025: gutgeschrieben in den Abrechnungen 01.01.2025 bis 31.12.2025 und "
            "01.01.2026 bis 31.12.2026, storniert am 10.02.2027, zurückgenommen 500,00 EUR") in html
    assert "Sonderumlage, Zahlung vom 15.03.2025, storniert am 01.03.2027, zurückgenommen 1.000,00 EUR" in html


# ----------------------------------------------------------------------- statements before this key: nothing of them changes
M418_RECORD = [  # a #907 take-back of an m4.18.0 statement: the Storno of a payment the year before credited by the assigned month
    {"owner_profile_id": OWNER, "movement_id": Q1, "type": "HAUSGELD_VORSCHUSS", "role": "taken_back", "cash": "-600.00",
     "paid": "-600.00", "levy": "0.00"},
    {"owner_profile_id": OWNER, "movement_id": Q2, "type": "HAUSGELD_VORSCHUSS", "role": "received", "cash": "1200.00",
     "paid": "1200.00", "levy": "0.00"}]
# sha256 of the HTML that `build_weg_jahresabrechnung_html` gave for this statement before the lines existed
M418_HTML_SHA256 = "b938a09b1fd5aa88c8743e93094720189956c11dbf9d4c86633dae1cf87ffa98"


def m418_payload():
    return payload_of(record=M418_RECORD, version="m4.18.0", transition={"start": "2025-01-01", "end": "2025-12-31"})


def test_a_statement_of_m418_with_a_907_take_back_shows_no_line_and_its_owner_results_and_html_are_what_they_were():
    payload = m418_payload()
    assert takeback_entries(payload) == []
    results = owner_balance_results(payload)
    assert results == [{"owner_profile_id": OWNER, "owner_cost_total": "7200.00", "abrechnungsspitze": "0.00", "plan_soll": "7200.00",
                        "paid": "600.00", "account_balance": "6600.00", "payment_amount": "6600.00", "ownership_periods": []}]
    assert json.dumps(OwnerBalanceOut(**results[0]).model_dump(mode="json"), sort_keys=True) == json.dumps({
        **results[0], "levy_soll": None, "levy_paid": None, "levy_balance": None, "units": None}, sort_keys=True)
    html = html_of(payload)
    assert "Zurückgenommene Gutschriften" not in html and "zurückgenommen" not in html
    assert hashlib.sha256(html.encode()).hexdigest() == M418_HTML_SHA256
    assert html_of(payload, {}) == html and html_of(payload, {OTHER: []}) == html


def test_a_record_without_credited_by_of_the_new_engine_changes_nothing_either():
    payload = payload_of(record=[row(Q1, credited=None)])
    assert takeback_entries(payload) == []
    assert html_of(payload) == html_of(payload, {})


def test_the_pdf_bytes_of_a_statement_without_lines_are_the_same_whatever_is_passed_for_the_lines():
    payload = m418_payload()
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version="m4.18.0",
                          period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))
    line = SimpleNamespace(addressee_owner_profile_id=uuid.UUID(OWNER), line_type="OWNER_COST_TOTAL",
                           label="Summe anteilige Kosten (Ist)", amount=Decimal("7200.00"), sort_order=1)
    plain = render_weg_jahresabrechnung_pdf(run, [line])
    assert plain.startswith(b"%PDF") and render_weg_jahresabrechnung_pdf(run, [line]) == plain
    assert render_weg_jahresabrechnung_pdf(run, [line], takebacks={}) == plain
    assert render_weg_jahresabrechnung_pdf(run, [line], takebacks={OTHER: [{"amount": "1.00"}]}) == plain
