"""The reserve ledger of a WEG statement, read from its frozen payment record, on the real services (#1120, engine m4.19.0).

The guard rows (`weg_record_rows`, `test_weg_record_rows`) hold the event orders; these database cases cover what they leave out:
an asset report of a period without WEG statement, the copy of the standing statement, a Teil-Abrechnungskreis with its own reserve
beside a whole-property scope, a ledger without entries (v0.1.x), a seller whose payment is assigned to the reserve, and the
organization import of the rows that name a movement (`movement_id`, the counter-entries).

Every expected figure is worked out by hand from the bank side and the rule, never read off the implementation. The standard story
S (row 16): the unit has a Soll of 12.000,00 EUR and no plan reserve part; Anna paid Hausgeld 11.000,00 EUR and a Ruecklagenanteil
`sh` of 1.000,00 EUR (20.11.2025) in 2025, so 2025 credits 12.000,00 EUR, its ledger lists `sh` +1.000,00 (the share) and the split
-1.000,00 (the share is part of the Soll, so it leaves the reserve) and closes at 0,00. `sh` is reversed on 10.02.2026 (its Storno
`q`) and Anna pays Hausgeld 12.000,00 EUR in 2026: 2026 lists `q` -1.000,00 (late cash) and takes the 1.000,00 EUR back for the
pinned entry (+1.000,00, it names `q`), paid 12.000,00 - 1.000,00 = 11.000,00 EUR, and closes at 0,00.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import psycopg2
from psycopg2.extras import Json
from sqlalchemy import text

from app.engine.canonical import canonical_sha256
from tests.financial_coverage_helpers import attest_fixture
from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _compute_statement, _draft_run, _finalize_statement, _next_statement_run, _owner_payment, _roster,
    _sell_unit, _single_unit_weg,
)
from tests.test_organization_export import export_store as export_store  # noqa: F401
from tests.test_organization_import import import_target as import_target  # noqa: F401
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401
from tests.test_weg_record_rows import Property, _payload, chronological, plan_amounts
from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant  # noqa: F401
from tests.weg_record_clock import at, clock as clock  # noqa: F401
from tests.weg_statement import statement_block
from tests.weg_record_rows import ROWS, H, cor, fin, pay

D = Decimal
ROW16 = next(row for row in ROWS if row.id == "16")
ROW_C2 = next(row for row in ROWS if row.id == "C2")
SHARE_2025 = [("sh", "CONTRIBUTION", "1000.00"), ("split", "CONTRIBUTION", "-1000.00")]
MARKERS = {"SPLIT_RESERVE": "split", "PINNED": "pinned", "COUNTER": "counter", "KEPT": "kept"}
# the correction of 2025 keeps `sh` with the parts the take-back of 2026 pins against (paid 1.000,00, out 1.000,00): the share is a
# pinned entry there, so what leaves the reserve for it is the late row of the pinned entry, not the split (0,00 all the same)
CORRECTED_2025 = [("pinned:sh", "LATE_CASH", "-1000.00"), ("sh", "CONTRIBUTION", "1000.00")]
TAKE_BACK_2026 = [("pinned:q", "LATE_CASH", "1000.00"), ("q", "LATE_CASH", "-1000.00")]


# ----------------------------------------------------------------------------------------------------------------- helpers
async def ledger_of(api, run) -> dict:
    response = await api.get(f"/api/weg-settlements/{run}/reserve-ledger")
    assert response.status_code == 200, response.text
    return response.json()


def listed(ledger, names) -> list[tuple[str, str, str]]:
    """(tag, kind, amount) of every row of a reserve ledger that books money, by tag: a payment's name for the row that names it
    (`unassigned:` before it for a payment without reserve cash), else the marker of the row (`split`, `pinned:`, `counter:`,
    `kept:`) with the name of the movement it names; the planned rows and rows of 0,00 are left out."""
    found = []
    for row in ledger["entries"]:
        if row["kind"] in ("PLANNED", "OVERRIDE") or not D(row["amount"]):
            continue
        if row.get("payment_id"):
            tag = ("unassigned:" if row["kind"] == "UNASSIGNED" else "") + names.get(row["payment_id"], row["payment_id"])
        else:
            tag = MARKERS[row["correction"]] + (":" + names.get(row["movement_id"], row["movement_id"]) if row.get("movement_id") else "")
        found.append((tag, row["kind"], row["amount"]))
    return sorted(found)


def balances(ledger) -> tuple[str, str]:
    return ledger["opening_balance"], ledger["closing_balance"]


async def play(house, clock, events) -> None:
    for event in chronological(events):
        await house.replay(event, clock)


async def story(api, seed, clock, events=None):
    """The world of row 16 and the events of the standard story (all of them, or `events`), replayed through the API."""
    costs, reserve = plan_amounts(ROW16)
    w = await _single_unit_weg(api, seed, amount=costs, reserve=reserve)
    house = Property(api, w, ROW16)
    await play(house, clock, ROW16.events if events is None else events)
    return w, house


async def asset_report(api, w, year) -> str:
    response = await api.post("/api/weg-settlements/asset-reports", json={
        "property_id": w["property"], "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def finalize_report(api, w, report) -> None:
    values = {"bank_balances": [{"bank_account_id": w["bank"], "label": "Giro", "account_type": "LAUFEND", "balance": "0.00"}],
              "receivables": [], "payables": []}
    await attest_fixture(api, "settlement", report, values)
    for action in ("compute", "finalize"):
        response = await api.post(f"/api/weg-settlements/asset-reports/{report}/{action}", json=values)
        assert response.status_code == 200, response.text


def names_naming(ledger, *ids) -> list[dict]:
    """The rows of a ledger that name one of the payments or movements `ids`."""
    return [row for row in ledger["entries"] if {row.get("payment_id"), row.get("movement_id")} & set(ids)]


# --------------------------------------------------------------------------------------------- 1. an asset report of a period
@pytest.mark.engine_m4_20
async def test_an_asset_report_of_a_period_without_a_statement_books_the_take_back_and_the_next_statement_does_not_list_it_again(
        client_a_admin, seed_data, clock):
    """Story S, but 2026 is a Vermögensbericht (its plan 2026 exists, no Jahresabrechnung 2026 is made).

    By hand: Anna's share `sh` (1.000,00 EUR) was reversed on 10.02.2026, after 2025 was finalized, and she paid Hausgeld 12.000,00
    EUR on 01.03.2026. The report of 2026 books what the bank shows in 2026 on top of the closing of 2025 (0,00): the Storno `q`
    -1.000,00 as late cash (its payment belongs to 2025) and the 1.000,00 EUR that leave the reserve for it again (+1.000,00, pinned
    to `q`): opening 0,00, closing 0,00, as the Jahresabrechnung of row 16 has it. The report stands for 2026 once finalized, so
    the Jahresabrechnung 2027 (Hausgeld 12.000,00 EUR) lists nothing of `sh` and `q` again: it opens and closes at 0,00.
    """
    api = client_a_admin
    w, house = await story(api, seed_data, clock, [e for e in ROW16.events if e[:2] != ("fin", 2026)])
    sh, q = house.payments["sh"], house.payments["q"]
    clock(at("2026-03-20"))
    await house.plan(2026)
    report = await asset_report(api, w, 2026)
    draft = await ledger_of(api, report)
    assert (balances(draft), draft["frozen"]) == (("0.00", "0.00"), False)
    assert listed(draft, house.names) == TAKE_BACK_2026
    pinned = next(row for row in draft["entries"] if row.get("correction") == "PINNED")
    assert (pinned["movement_id"], pinned["amount"], pinned["owner_profile_id"]) == (q, "1000.00", w["anna"])
    cash = next(row for row in draft["entries"] if row.get("payment_id") == q)
    assert (cash["kind"], cash["component"], cash["date"]) == ("LATE_CASH", "CONTRIBUTION", "2025-11-20")

    await finalize_report(api, w, report)
    frozen = await ledger_of(api, report)
    assert (frozen["frozen"], balances(frozen), listed(frozen, house.names)) == (True, ("0.00", "0.00"), TAKE_BACK_2026)

    clock(at("2027-03-01"))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2027-03-01", assigned=(2027, 3))
    run_2027 = await house.draft(2027)
    ledger_2027 = await ledger_of(api, run_2027)
    assert names_naming(ledger_2027, sh, q) == []
    assert (balances(ledger_2027), ledger_2027["unlinked_payment_ids"]) == (("0.00", "0.00"), [])
    await _compute_statement(api, run_2027)
    assert names_naming(await ledger_of(api, run_2027), sh, q) == []


# ------------------------------------------------------------------------------------------------ 2. the copy of the statement
@pytest.mark.engine_m4_20
async def test_an_asset_report_of_a_period_with_a_statement_shows_exactly_its_frozen_ledger(client_a_admin, seed_data, clock):
    """The Vermögensbericht of a year that a finalized Jahresabrechnung covers copies its reserve ledger: the entries, the opening
    and the closing, in the draft and once finalized (`test_finalized_year_freezes_cash_and_carries_closing_into_next_period` and
    `test_weg_standing_statement` compare the closing balance and the `frozen` flag only, not the rows).

    By hand, story S: 2025 lists `sh` +1.000,00 and the split -1.000,00, 0,00 to 0,00; 2026 lists `q` -1.000,00 (late cash) and the
    pinned +1.000,00, 0,00 to 0,00.
    """
    api = client_a_admin
    w, house = await story(api, seed_data, clock)
    by_year = {2025: SHARE_2025, 2026: TAKE_BACK_2026}
    for year, rows in by_year.items():
        standing = house.finalized[year][-1]
        report = await asset_report(api, w, year)
        copy, original = await ledger_of(api, report), await ledger_of(api, standing)
        assert copy == original
        assert (copy["frozen"], balances(copy), listed(copy, house.names)) == (True, ("0.00", "0.00"), rows)
        await finalize_report(api, w, report)
        report_ledger, statement_ledger = _payload(report)[0]["reserve_ledger"], _payload(standing)[0]["reserve_ledger"]
        assert report_ledger["entries"] == statement_ledger["entries"]
        assert (report_ledger["opening_balance"], report_ledger["closing_balance"]) == (
            statement_ledger["opening_balance"], statement_ledger["closing_balance"]) == ("0.00", "0.00")


# --------------------------------------------------------------------------------------------- 4. a ledger without entries
def make_v01(run, opening="0.00", closing="250.00") -> None:
    """Make a finalized statement look like one of before the reserve ledger (v0.1.x): no `reserve_ledger` in its payload, only
    the balances of its reserve development, engine m4.3.0 (the user triggers are off for the write, as for any frozen run)."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("SELECT snapshot_payload FROM settlement_run WHERE id=%s", (run,))
        payload = cursor.fetchone()[0]
        payload.pop("reserve_ledger")
        payload["engine_version"] = "m4.3.0"
        payload["result"]["reserve_development"] = {
            **payload["result"].get("reserve_development", {}), "opening_balance": opening, "closing_balance": closing}
        cursor.execute("UPDATE settlement_run SET engine_version='m4.3.0', snapshot_payload=%s, snapshot_sha256=%s WHERE id=%s",
                       (Json(payload), canonical_sha256(payload), run))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


@pytest.mark.engine_m4_19
async def test_a_statement_of_before_the_reserve_ledger_opens_the_year_after_it_and_lists_the_late_share_that_no_ledger_listed(
        client_a_admin, seed_data, clock):
    """A statement of v0.1.x lists no reserve rows (`L` = 0 for every movement) and has the balances of its reserve development.

    By hand: Anna pays Hausgeld 12.000,00 EUR in 2025 (Soll 12.000,00 EUR); the statement closes its reserve at 250,00 EUR (typed
    in the development, opening 0,00). On 01.03.2026 a Ruecklagenanteil `late` of 400,00 EUR dated 20.11.2025 is booked, and Anna pays
    Hausgeld 12.000,00 EUR in 2026. The 2026 reserve opens at 250,00 EUR; nothing listed `late`, so it lists +400,00 EUR as late cash;
    the share covers nothing of the Soll (the Hausgeld covers it all: cover 0,00), so nothing leaves the reserve and no split row
    appears; paid 12.000,00 EUR; the reserve closes at 250,00 + 400,00 = 650,00 EUR with no correction of the opening.
    """
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount="12000.00")
    clock(at("2025-06-01"))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2025-06-01", assigned=(2025, 6))
    clock(at("2026-01-20"))
    run_2025 = await _draft_run(api, w, w["plan"], 2025)
    await _finalize_statement(api, run_2025)
    make_v01(run_2025)
    clock(at("2026-03-01"))
    late = await _owner_payment(api, w, w["anna"], "400.00", RN, "2025-11-20", assigned=(2025, 11))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2026-03-01", assigned=(2026, 3))
    run_2026 = await _next_statement_run(api, w)
    ledger = await ledger_of(api, run_2026)
    names = {late: "late"}
    assert balances(ledger) == ("250.00", "650.00")
    assert listed(ledger, names) == [("late", "LATE_CASH", "400.00")]
    row = next(row for row in ledger["entries"] if row.get("payment_id") == late)
    assert (row["component"], row["date"]) == ("CONTRIBUTION", "2025-11-20")
    assert ledger["opening_corrections"] == "0.00"
    computed = await _compute_statement(api, run_2026)
    assert computed[w["anna"]]["paid"] == "12000.00"
    clock(at("2026-03-20"))
    await _finalize_statement(api, run_2026)
    frozen = await ledger_of(api, run_2026)
    assert (frozen["frozen"], balances(frozen), listed(frozen, names)) == (True, ("250.00", "650.00"), [("late", "LATE_CASH", "400.00")])


# ------------------------------------------------------------------------------------------ 5. a seller with an assignment
async def compute_with_roster(api, run):
    """Calculate as the page does, without clearing the payments that name no plan (`_compute_statement` clears them)."""
    values = {"paid_advances": [{"owner_profile_id": owner, "paid_total": "0.00"} for owner in await _roster(api, run)]}
    await attest_fixture(api, "settlement", run, values)
    return await api.post(f"/api/weg-settlements/{run}/compute", json=values)


@pytest.mark.engine_m4_19       # the per-owner walk: a payer who holds no unit has no plan share (a block statement credits his last block)
async def test_the_payment_of_a_seller_is_unassigned_until_the_reserve_assignment_and_its_storno_is_taken_back_by_the_assignment(
        client_a_admin, seed_data, clock):
    """Row 45. Anna sold the unit to Bernd at the end of 2025; in 2026 she holds no unit and has no Soll, and pays Hausgeld 600,00
    EUR on 10.03.2026, a payment that no plan share can be derived for.

    By hand: the 2026 ledger lists it as `UNASSIGNED` (600,00 EUR, no reserve cash known, not 0,00) and calculating is refused
    with `RESERVE_ASSIGNMENT_REQUIRED`. The manager assigns 60,00 EUR of the payment to the reserve with a reason: the ledger lists
    +60,00 EUR for it (contribution of 2026, the rest of the 600,00 EUR is Hausgeld), nothing is unassigned, the statement
    calculates and finalizes and closes at 60,00 EUR. On 10.02.2027 the payment is reversed: the Storno's reserve cash is the
    negated assignment, so the ledger of 2027 opens at 60,00 EUR, lists the Storno -60,00 EUR (late cash) and closes at 0,00 EUR,
    with no unassigned payment.
    """
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount="12000.00")
    await _sell_unit(api, w["unit"], "2025-12-31", "2026-01-01")
    clock(at("2026-03-10"))
    payment = await _owner_payment(api, w, w["anna"], "600.00", HV, "2026-03-10", assigned=(2026, 3))
    run_2026 = await _next_statement_run(api, w)
    names = {payment: "p"}
    ledger = await ledger_of(api, run_2026)
    assert listed(ledger, names) == [("unassigned:p", "UNASSIGNED", "600.00")]
    assert (ledger["unlinked_payment_ids"], balances(ledger)) == ([payment], ("0.00", "0.00"))
    refused = await compute_with_roster(api, run_2026)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "RESERVE_ASSIGNMENT_REQUIRED"

    assigned = await api.post(f"/api/weg-settlements/{run_2026}/reserve-ledger/overrides", json={
        "component": "CONTRIBUTION", "payment_id": payment, "amount": "60.00", "reason": "Bank statement and plan reviewed"})
    assert assigned.status_code == 201, assigned.text
    ledger = await ledger_of(api, run_2026)
    assert listed(ledger, names) == [("p", "CONTRIBUTION", "60.00")]
    assert (ledger["unlinked_payment_ids"], balances(ledger)) == ([], ("0.00", "60.00"))
    assert (await compute_with_roster(api, run_2026)).status_code == 200
    clock(at("2026-12-20"))
    await _finalize_statement(api, run_2026)
    frozen = await ledger_of(api, run_2026)
    assert (frozen["frozen"], balances(frozen), listed(frozen, names)) == (True, ("0.00", "60.00"), [("p", "CONTRIBUTION", "60.00")])

    clock(at("2027-02-10T13:00"))
    response = await api.post(f"/api/payments/{payment}/reverse", json={"note": "Synthetic return"})
    assert response.status_code == 201, response.text
    names[response.json()["id"]] = "q"
    run_2027 = await _next_statement_run(api, w, year=2027)
    ledger = await ledger_of(api, run_2027)
    assert listed(ledger, names) == [("q", "LATE_CASH", "-60.00")]
    assert (ledger["unlinked_payment_ids"], balances(ledger)) == ([], ("60.00", "0.00"))
    computed = await compute_with_roster(api, run_2027)
    assert computed.status_code == 200
    # the take-back of 2027 is the whole 600,00 EUR that 2026 credited (the assignment of 60,00 EUR only decides the reserve), and
    # its line names the payment of 10.03.2026, 2026 and the Storno of 10.02.2027 (#1121)
    anna = next(row for row in computed.json()["owner_results"] if row["owner_profile_id"] == w["anna"])
    assert anna["takebacks"] == [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2026-03-10", "reversed_on": "2027-02-10",
        "credited": [{"start": "2026-01-01", "end": "2026-12-31"}], "amount": "600.00"}]


@pytest.mark.engine_m4_20
async def test_the_payment_of_a_seller_is_credited_to_her_last_block_so_its_reserve_share_is_known_and_its_storno_is_taken_back_there(
        client_a_admin, seed_data, clock):
    """Row 45 on the block statement. Anna sold the unit to Bernd at the end of 2025; in 2026 she holds no unit and pays Hausgeld
    600,00 EUR on 10.03.2026 for March 2026, naming no unit.

    By hand: the claim of March 2026 is Bernd's, so Anna owes no claim of the key and the payment is placed by the day of the
    payer (`_day_of_payer`: she holds nothing that day, her last day before it is 31.12.2025): it is credited in full to the block
    of her group, unit 1 since 01.01.2020 (a seller's payment never settles the buyer's month). The plan of 2026 has Hausgeld for
    that unit and a reserve part of 0,00, so the reserve cash of the payment is known and 0,00, not unknown: nothing is
    `UNASSIGNED`, the statement calculates without an assignment, and an assignment is refused (it is only for a payment without
    plan share). The Storno of 10.02.2027 negates the credit of its payment in the same block: the 600,00 EUR that 2026 credited
    are taken back on Anna's block, the reserve cash of the Storno is -0,00 and the ledger of 2027 lists nothing.
    """
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount="12000.00")
    await _sell_unit(api, w["unit"], "2025-12-31", "2026-01-01")
    clock(at("2026-03-10"))
    payment = await _owner_payment(api, w, w["anna"], "600.00", HV, "2026-03-10", assigned=(2026, 3))
    run_2026 = await _next_statement_run(api, w)
    names = {payment: "p"}
    ledger = await ledger_of(api, run_2026)
    assert listed(ledger, names) == []
    assert (ledger["unlinked_payment_ids"], balances(ledger)) == ([], ("0.00", "0.00"))
    refused = await api.post(f"/api/weg-settlements/{run_2026}/reserve-ledger/overrides", json={
        "component": "CONTRIBUTION", "payment_id": payment, "amount": "60.00", "reason": "Bank statement and plan reviewed"})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "RESERVE_ASSIGNMENT_REQUIRED")
    computed_2026 = await compute_with_roster(api, run_2026)
    assert computed_2026.status_code == 200, computed_2026.text
    # her block holds the 600,00 EUR she paid: no Soll, no cost, a Guthaben of the whole payment
    anna_2026 = statement_block(computed_2026.json(), w["anna"])
    assert (anna_2026["plan_advance"], anna_2026["paid"], anna_2026["payment_amount"]) == ("0.00", "600.00", "-600.00")
    clock(at("2026-12-20"))
    await _finalize_statement(api, run_2026)
    frozen = await ledger_of(api, run_2026)
    assert (frozen["frozen"], balances(frozen), listed(frozen, names)) == (True, ("0.00", "0.00"), [])

    clock(at("2027-02-10T13:00"))
    response = await api.post(f"/api/payments/{payment}/reverse", json={"note": "Synthetic return"})
    assert response.status_code == 201, response.text
    names[response.json()["id"]] = "q"
    run_2027 = await _next_statement_run(api, w, year=2027)
    ledger = await ledger_of(api, run_2027)
    assert listed(ledger, names) == []
    assert (ledger["unlinked_payment_ids"], balances(ledger)) == ([], ("0.00", "0.00"))
    computed = await compute_with_roster(api, run_2027)
    assert computed.status_code == 200, computed.text
    # the take-back of 2027 is the whole 600,00 EUR that 2026 credited; its line names the payment of 10.03.2026, 2026 and the
    # Storno of 10.02.2027 (#1121) on the block that 2026 credited it to, the one of Anna's group
    anna = statement_block(computed.json(), w["anna"])
    assert anna["takebacks"] == [{
        "payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2026-03-10", "reversed_on": "2027-02-10",
        "credited": [{"start": "2026-01-01", "end": "2026-12-31"}], "amount": "600.00"}]


# ------------------------------------------------------------------------------------ 6. the organization import round trip
def reseal(runs) -> None:
    """Write the digest of the payload that a fixture of an older engine put into a finalized statement (an archive refuses a
    statement whose digest is not the one of its payload)."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        for run in runs:
            cursor.execute("SELECT snapshot_payload FROM settlement_run WHERE id=%s", (run,))
            cursor.execute("UPDATE settlement_run SET snapshot_sha256=%s WHERE id=%s", (canonical_sha256(cursor.fetchone()[0]), run))
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


FROZEN = "SELECT snapshot_payload, snapshot_sha256 FROM settlement_run WHERE id=:id"


async def frozen_of(rent_db, run):
    row = (await rent_db.execute(text(FROZEN), {"id": uuid.UUID(run)})).one()
    await rent_db.rollback()
    return row


@pytest.mark.engine_m4_19
async def test_import_keeps_the_movement_ids_of_the_ledger_rows_and_a_statement_computed_after_it_gives_the_source_rows(
        rent_world, import_target, rent_db, export_store, clock):
    """Story S exported and imported into an empty organization.

    By hand: the frozen 2026 ledger lists `q` -1.000,00 (late cash) and the pinned row +1.000,00 that names `q`; 2025 lists `sh`
    +1.000,00 and the split -1.000,00. After the import the rows name the imported payments (every id of a payload is mapped, so
    `payment_id` and `movement_id` are the ids of the target), amounts and dates are as they were, and every frozen payload has the
    digest of its payload. The correction of 2025 (drafted before the export) and the draft of 2027 (Hausgeld 12.000,00 EUR) are
    calculated in the target and list what the source lists: the correction keeps `sh` +1.000,00 and the 1.000,00 that left the
    reserve for it as the late row of its pinned entry (-1.000,00; the take-back of 2026 pins against its parts, so no split row),
    and lists no row for `q` (2026 holds it); 2027 opens and closes at 0,00 with nothing listed.
    """
    async with api_client(rent_world) as api:
        costs, reserve = plan_amounts(ROW16)
        w = await _single_unit_weg(api, rent_world, amount=costs, reserve=reserve)
        house = Property(api, w, ROW16)
        await play(house, clock, (*ROW16.events, pay("hg27", H, 12000, "2027-03-01"), cor(2025, "2026-03-21")))
        corrected, run_2027 = house.runs[2025][-1], await house.draft(2027)
        source = {}
        for key, run in (("corrected", corrected), ("2027", run_2027)):
            await _compute_statement(api, run)
            source[key] = await ledger_of(api, run)
        archive = await api.post("/api/organizations/export")
        assert archive.status_code == 200, archive.text
    names = house.names
    run_2025, run_2026 = house.finalized[2025][-1], house.finalized[2026][-1]
    frozen = {run: await frozen_of(rent_db, run) for run in (run_2025, run_2026)}
    assert listed(frozen[run_2025][0]["reserve_ledger"], names) == SHARE_2025
    assert listed(frozen[run_2026][0]["reserve_ledger"], names) == TAKE_BACK_2026
    assert listed(source["corrected"], names) == CORRECTED_2025 and listed(source["2027"], names) == []
    assert balances(source["corrected"]) == balances(source["2027"]) == ("0.00", "0.00")
    async with api_client(import_target) as api:
        restored = await api.post("/api/organizations/import", files={"file": ("ledger.tar.gz", archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()["id_map"]
        target_names = {ids["payment"][source_id]: name for source_id, name in names.items()}
        target = {}
        for key, run in (("corrected", corrected), ("2027", run_2027)):
            await _compute_statement(api, ids["settlement_run"][run])
            target[key] = await ledger_of(api, ids["settlement_run"][run])
        detail = (await api.get(f"/api/weg-settlements/{ids['settlement_run'][run_2026]}")).json()
        assert len(detail["owner_results"]) == 1        # Anna holds the whole property
        takebacks_2026 = detail["owner_results"][0]["takebacks"]
    for run, (payload, digest) in frozen.items():
        restored_payload, restored_digest = await frozen_of(rent_db, ids["settlement_run"][run])
        assert canonical_sha256(restored_payload) == restored_digest
        assert listed(restored_payload["reserve_ledger"], target_names) == listed(payload["reserve_ledger"], names)
        assert [(row.get("payment_id"), row.get("movement_id")) for row in restored_payload["reserve_ledger"]["entries"]] == [
            (ids["payment"].get(row.get("payment_id")), ids["payment"].get(row.get("movement_id")))
            for row in payload["reserve_ledger"]["entries"]]
    pinned = next(row for row in (await frozen_of(rent_db, ids["settlement_run"][run_2026]))[0]["reserve_ledger"]["entries"]
                  if row.get("correction") == "PINNED")
    assert pinned["movement_id"] == ids["payment"][house.payments["q"]]
    # the take-back of 2026 names the run of 2025 (#1121); the import maps that id with every other id of the payload, keeps the digest,
    # and the statement of the target says the same line as the source (the payment, its Storno and the run of 2025 are the imported ones)
    taken = lambda payload: [e for e in payload["inputs"]["payment_record"] if e["role"] == "taken_back"]  # noqa: E731
    assert [e["credited_by"] for e in taken(frozen[run_2026][0])] == [[run_2025]]
    restored_2026 = (await frozen_of(rent_db, ids["settlement_run"][run_2026]))[0]
    assert [e["credited_by"] for e in taken(restored_2026)] == [[ids["settlement_run"][run_2025]]]
    assert ids["settlement_run"][run_2025] != run_2025
    assert takebacks_2026 == [{"payment_type": "RUECKLAGENANTEIL", "value_date": "2025-11-20", "reversed_on": "2026-02-10",
                               "credited": [{"start": "2025-01-01", "end": "2025-12-31"}], "amount": "1000.00"}]
    for key in ("corrected", "2027"):
        assert listed(target[key], target_names) == listed(source[key], names)
        assert balances(target[key]) == balances(source[key])


@pytest.mark.engine_m4_19
async def test_import_keeps_a_counter_entry_with_its_movement_and_period_and_a_correction_computed_after_it_keeps_both_rows(
        rent_world, import_target, rent_db, export_store, clock):
    """Row C2 (an older ledger's late split row, countered by the first statement of the new engine) exported and imported.

    By hand (Soll 12.000,00 EUR): Anna's share `sh` of 1.000,00 EUR is credited in 2025 with Hausgeld 11.500,00 EUR (the Soll is
    covered by 500,00 EUR of the share, which leave the reserve); `sh` is reversed on 10.02.2026 and the statement of 2026 (an older
    engine) books the late row +500,00 EUR back into the reserve of 2025 without taking the share back. The statement of 2027 (Hausgeld
    12.000,00 EUR) takes the Storno `q` back for the 500,00 EUR the share paid (`q` is -1.000,00, paid -500,00): the pinned row +500,00
    that names `q`, and it counters the late row of 2026 (-500,00 EUR, naming the share `sh`, dated the end of 2025, `row_period_end`
    the end of 2026): opening 0,00, closing 0,00. The import maps `movement_id` of both rows to the imported payments, keeps
    `row_period_end` and the digest, and the correction of 2027, calculated in the target, lists the same two rows.
    """
    async with api_client(rent_world) as api:
        costs, reserve = plan_amounts(ROW_C2)
        w = await _single_unit_weg(api, rent_world, amount=costs, reserve=reserve)
        house = Property(api, w, ROW_C2)
        await play(house, clock, (*ROW_C2.events, fin(2027, "2027-12-20"), cor(2027, "2028-01-12")))
        reseal(run for runs in house.finalized.values() for run in runs)
        corrected = house.runs[2027][-1]
        await _compute_statement(api, corrected)
        source = await ledger_of(api, corrected)
        archive = await api.post("/api/organizations/export")
        assert archive.status_code == 200, archive.text
    names = house.names
    sh, q = house.payments["sh"], house.payments["q"]
    run_2027 = house.finalized[2027][-1]
    frozen = (await frozen_of(rent_db, run_2027))[0]["reserve_ledger"]
    assert listed(frozen, names) == listed(source, names) == [("counter:sh", "LATE_CASH", "-500.00"), ("pinned:q", "LATE_CASH", "500.00")]
    counter = next(row for row in frozen["entries"] if row.get("correction") == "COUNTER")
    assert (counter["movement_id"], counter["amount"], counter["date"], counter["row_period_end"]) == (
        sh, "-500.00", "2025-12-31", "2026-12-31")
    assert next(row for row in frozen["entries"] if row.get("correction") == "PINNED")["movement_id"] == q
    async with api_client(import_target) as api:
        restored = await api.post("/api/organizations/import", files={"file": ("counter.tar.gz", archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()["id_map"]
        await _compute_statement(api, ids["settlement_run"][corrected])
        target = await ledger_of(api, ids["settlement_run"][corrected])
    target_names = {ids["payment"][source_id]: name for source_id, name in names.items()}
    for runs in house.finalized.values():
        for run in runs:
            payload, digest = await frozen_of(rent_db, ids["settlement_run"][run])
            assert canonical_sha256(payload) == digest
    restored_ledger = (await frozen_of(rent_db, ids["settlement_run"][run_2027]))[0]["reserve_ledger"]
    moved = next(row for row in restored_ledger["entries"] if row.get("correction") == "COUNTER")
    assert (moved["movement_id"], moved["amount"], moved["date"], moved["row_period_end"]) == (
        ids["payment"][sh], "-500.00", "2025-12-31", "2026-12-31")
    assert next(row for row in restored_ledger["entries"] if row.get("correction") == "PINNED")["movement_id"] == ids["payment"][q]
    assert listed(restored_ledger, target_names) == listed(frozen, names)
    assert listed(target, target_names) == listed(source, names)
    assert balances(target) == balances(source) == ("0.00", "0.00")
    counter_row = next(row for row in target["entries"] if row.get("correction") == "COUNTER")
    assert (counter_row["movement_id"], counter_row["row_period_end"]) == (ids["payment"][sh], "2026-12-31")


# ----------------------------------------------------------------------------------- 3. a Teil-Abrechnungskreis with its own reserve
async def whole_property_scope(api, seed, part):
    """A second Abrechnungskreis of the property: the whole property, with an account of its own (the Teil-Abrechnungskreis keeps its
    account); its dict has the keys of `teil_world`, so that the helpers of `test_reserve_ledger` serve both."""
    from tests.test_reserve_ledger import teil_post

    scope = await teil_post(api, "/api/accounting-scopes", {
        "property_id": part["property"], "scope_type": "WEG", "label": "Gesamtobjekt", "valid_from": "2020-01-01",
        "whole_property": True, "units": []}, headers={"Idempotency-Key": str(uuid.uuid4())})
    await teil_post(api, f"/api/accounting-scopes/{scope['id']}/grants", {
        "user_id": str(seed["user_a_admin_id"]), "capabilities": ["read", "prepare", "confirm", "approve"],
        "reason": "Synthetic whole-property scope"}, headers={"Idempotency-Key": str(uuid.uuid4())})
    bank = await teil_post(api, "/api/bank-accounts", {
        "property_id": part["property"], "account_type": "LAUFEND", "iban": "DE02120300000000202051",
        "label": "WEG Giro Gesamtobjekt", "accounting_scope_id": scope["id"]})
    return {**part, "scope": scope["id"], "bank_giro": bank["id"]}


@pytest.mark.engine_m4_20
async def test_a_teil_abrechnungskreis_books_the_take_back_in_its_own_reserve_and_the_whole_property_scope_lists_none_of_it(
        worker_tenant, clock):
    """Row 17: story S in a Teil-Abrechnungskreis (its own account), and beside it a whole-property scope of the same property
    whose own account takes Anna's Hausgeld of 12.000,00 EUR in 2025 and in 2026 (Soll 12.000,00 EUR each year, no reserve part).

    By hand: the Teil-Abrechnungskreis has the ledger of story S: 2025 `sh` +1.000,00, split -1.000,00, closing 0,00; 2026 `q`
    -1.000,00, pinned +1.000,00 (naming `q`), closing 0,00, paid 11.000,00 EUR. The whole-property scope's 2026 holds only its own
    Hausgeld, which covers its Soll: it lists no row that names `sh`, `q` or a payment of the other account, opens and closes at
    0,00, and paid 12.000,00 EUR; neither statement moves the other.
    """
    from tests.test_reserve_ledger import teil_finalize, teil_paid, teil_payment, teil_plan, teil_statement, teil_world

    api, seed = worker_tenant
    part = await teil_world(api, seed)
    whole = await whole_property_scope(api, seed, part)
    names = {}

    async def book(scope, name, amount, kind, day):
        clock(at(day))
        payment = await teil_payment(api, scope, amount, kind, day)
        names[payment] = name
        return payment

    async def plan_both(year):
        return {key: await teil_plan(api, scope, year, administration="8000.00", reserve="0.00")
                for key, scope in (("part", part), ("whole", whole))}

    await book(part, "hg", "11000.00", HV, "2025-06-01")
    await book(whole, "whole25", "12000.00", HV, "2025-06-02")
    sh = await book(part, "sh", "1000.00", RN, "2025-11-20")
    clock(at("2026-01-20"))
    plans = await plan_both(2025)
    part_2025 = await teil_statement(api, part, plans["part"], 2025)
    whole_2025 = await teil_statement(api, whole, plans["whole"], 2025)
    assert await teil_paid(api, part, part_2025) == await teil_paid(api, whole, whole_2025) == D("12000.00")
    assert listed(await ledger_of(api, part_2025), names) == SHARE_2025
    ledger_2025 = await ledger_of(api, whole_2025)
    assert (balances(ledger_2025), listed(ledger_2025, names)) == (("0.00", "0.00"), [])

    clock(at("2026-02-10T13:00"))
    response = await api.post(f"/api/payments/{sh}/reverse", json={"note": "Synthetic return"})
    assert response.status_code == 201, response.text
    q = response.json()["id"]
    names[q] = "q"
    await book(part, "hg26", "12000.00", HV, "2026-03-01")
    await book(whole, "whole26", "12000.00", HV, "2026-03-02")
    plans = await plan_both(2026)
    part_2026 = await teil_statement(api, part, plans["part"], 2026, finalize=False)
    whole_2026 = await teil_statement(api, whole, plans["whole"], 2026, finalize=False)
    ledger_part, ledger_whole = await ledger_of(api, part_2026), await ledger_of(api, whole_2026)
    assert (balances(ledger_part), listed(ledger_part, names)) == (("0.00", "0.00"), TAKE_BACK_2026)
    assert next(row for row in ledger_part["entries"] if row.get("correction") == "PINNED")["movement_id"] == q
    assert names_naming(ledger_whole, sh, q) == []
    assert (balances(ledger_whole), listed(ledger_whole, names)) == (("0.00", "0.00"), [])
    clock(at("2026-03-20"))
    await teil_finalize(api, part, part_2026)
    await teil_finalize(api, whole, whole_2026)
    assert await teil_paid(api, part, part_2026) == D("11000.00") and await teil_paid(api, whole, whole_2026) == D("12000.00")
    frozen_part, frozen_whole = await ledger_of(api, part_2026), await ledger_of(api, whole_2026)
    assert (frozen_part["frozen"], listed(frozen_part, names)) == (True, TAKE_BACK_2026)
    assert (frozen_whole["frozen"], balances(frozen_whole), names_naming(frozen_whole, sh, q)) == (True, ("0.00", "0.00"), [])
    # the take-back names the 2025 of its own reserve (#1121), never the 2025 of the whole-property scope beside it
    taken = [e for e in _payload(part_2026)[0]["inputs"]["payment_record"] if e["role"] == "taken_back"]
    assert [(e["movement_id"], e["credited_by"]) for e in taken] == [(q, [part_2025])]
    assert whole_2025 != part_2025
    assert not [e for e in _payload(whole_2026)[0]["inputs"]["payment_record"] if e["role"] == "taken_back"]


@pytest.mark.engine_m4_20
async def test_a_late_payment_of_a_teil_abrechnungskreis_names_its_own_2025_never_the_whole_property_scope_beside_it(
        worker_tenant, clock):
    """Row 17 for #1122: a Teil-Abrechnungskreis (its own account) and beside it a whole-property scope of the same property, both
    finalize 2025 (the same period). Anna's Hausgeld of 600,00 EUR (value date 20.11.2025) is booked into the account of the
    Teil-Abrechnungskreis on 01.02.2026, after both were finalized.

    By hand: the Teil-Abrechnungskreis 2026 carries the 600,00 EUR once, so with the Hausgeld of 12.000,00 EUR it received on
    01.03.2026 it has paid 12.600,00 EUR and its entry names the 2025 of the Teil-Abrechnungskreis, never the 2025 of the scope beside
    it (the same period, another run); the whole-property scope 2026 holds only its own Hausgeld, 12.000,00 EUR, and carries and
    names nothing.
    """
    from tests.test_reserve_ledger import teil_paid, teil_payment, teil_plan, teil_statement, teil_world

    api, seed = worker_tenant
    part = await teil_world(api, seed)
    whole = await whole_property_scope(api, seed, part)
    clock(at("2025-06-01"))
    await teil_payment(api, part, "11400.00", HV, "2025-06-01")
    await teil_payment(api, whole, "12000.00", HV, "2025-06-02")
    clock(at("2026-01-20"))
    plans = {key: await teil_plan(api, scope, 2025, administration="8000.00", reserve="0.00")
             for key, scope in (("part", part), ("whole", whole))}
    part_2025 = await teil_statement(api, part, plans["part"], 2025)
    whole_2025 = await teil_statement(api, whole, plans["whole"], 2025)
    clock(at("2026-02-01"))
    late = await teil_payment(api, part, "600.00", HV, "2025-11-20")
    clock(at("2026-03-01"))
    await teil_payment(api, part, "12000.00", HV, "2026-03-01")
    await teil_payment(api, whole, "12000.00", HV, "2026-03-02")
    plans = {key: await teil_plan(api, scope, 2026, administration="8000.00", reserve="0.00")
             for key, scope in (("part", part), ("whole", whole))}
    clock(at("2026-03-20"))
    part_2026 = await teil_statement(api, part, plans["part"], 2026)
    whole_2026 = await teil_statement(api, whole, plans["whole"], 2026)
    assert await teil_paid(api, part, part_2026) == D("12600.00") and await teil_paid(api, whole, whole_2026) == D("12000.00")
    carried = lambda run: [e for e in _payload(run)[0]["inputs"]["payment_record"] if e["role"] == "carried"]  # noqa: E731
    assert [(e["movement_id"], e["cash"], e["closed_by"]) for e in carried(part_2026)] == [(late, "600.00", part_2025)]
    assert whole_2025 != part_2025 and carried(whole_2026) == []
    line = (await api.get(f"/api/weg-settlements/{part_2026}")).json()["block_results"][0]["late_bookings"]
    assert line == [{"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2025-11-20",
                     "closed": {"start": "2025-01-01", "end": "2025-12-31"}, "amount": "600.00"}]
    assert "late_bookings" not in (await api.get(f"/api/weg-settlements/{whole_2026}")).json()["block_results"][0]


# --------------------------------------------------------------- 7. a typed opening of v0.1.x (review round 1 of PR #1182, B1)
R1_CODE = "weg_older_statement_correction_required"
OPENING_2026 = ("Die Abrechnung 01.01.2026 bis 31.12.2026 wurde mit einer älteren Programmversion finalisiert. {this} lässt sich "
                "darauf nicht sicher aufbauen, weil ihr Anfangsbestand nicht zum Endbestand des Vorjahres passt. Bitte legen Sie für "
                "die Abrechnung 01.01.2026 bis 31.12.2026 einen Korrekturentwurf an, finalisieren Sie ihn und berechnen Sie {that} "
                "danach erneut.")


def refused_naming_2026(response, report=False) -> None:
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    this, that = ("Dieser Vermögensbericht", "diesen Vermögensbericht") if report else ("Diese Abrechnung", "diese Abrechnung")
    assert detail == {"code": R1_CODE, "previous_period_start": "2026-01-01", "previous_period_end": "2026-12-31",
                      "message": OPENING_2026.format(this=this, that=that)}


@pytest.mark.engine_m4_19
async def test_a_typed_opening_of_v01_that_is_not_the_closing_of_the_year_before_refuses_every_reader_until_that_year_is_corrected(
        client_a_admin, seed_data, clock):
    """Before the reserve ledger (v0.1.x) the manager typed the opening of every statement; the sum of the standing statements cannot
    tell such an opening from what a correction of an earlier year moved.

    By hand: one unit, Soll 12.000,00 EUR a year, no reserve part in the plan. Anna pays Hausgeld 12.000,00 EUR and a
    Rücklagenanteil `sh25` of 1.000,00 EUR in 2025, Hausgeld 12.000,00 EUR and a Rücklagenanteil `sh26` of 500,00 EUR in 2026; the
    Hausgeld covers the Soll, so the shares cover nothing of it and stay in the reserve. Both years carry the payload of v0.1.x:
    2025 opens at 0,00 and closes at 1.000,00, 2026 was typed to open at 5.000,00 and closes at 5.500,00. No booking stands behind
    the 4.000,00 between them. `main` opened 2027 at 5.500,00; the sum would open it at 0 + 1.000 + 500 = 1.500,00 and call the
    -4.000,00 an adjustment from corrections of earlier statements, which never happened. So the draft 2027 refuses, naming 2026,
    on every reader: the Rücklagenbuch, the calculation, the finalization, and a Vermögensbericht 2027; an opening typed at the
    attestation is refused as before (in the first year only) and books nothing.
    The way out: the correction of 2026 by the current engine opens at the closing of 2025, 1.000,00, lists `sh26` +500,00 and
    closes at 1.500,00 (the manager sees 1.000,00 instead of the typed 5.000,00 before finalizing it); then 2027 (Hausgeld
    12.000,00 EUR) opens at 1.500,00 with no adjustment and closes at 1.500,00, the bank's 1.000,00 + 500,00. The 4.000,00 typed
    into 2026 are carried nowhere.
    """
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount="12000.00")
    clock(at("2025-06-01"))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2025-06-01", assigned=(2025, 6))
    clock(at("2025-11-20"))
    await _owner_payment(api, w, w["anna"], "1000.00", RN, "2025-11-20", assigned=(2025, 11))
    clock(at("2026-01-20"))
    run_2025 = await _draft_run(api, w, w["plan"], 2025)
    await _finalize_statement(api, run_2025)
    clock(at("2026-03-01"))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2026-03-01", assigned=(2026, 3))
    clock(at("2026-11-20"))
    sh26 = await _owner_payment(api, w, w["anna"], "500.00", RN, "2026-11-20", assigned=(2026, 11))
    clock(at("2027-01-20"))
    run_2026 = await _next_statement_run(api, w, 2026)
    await _finalize_statement(api, run_2026)
    make_v01(run_2025, "0.00", "1000.00")
    make_v01(run_2026, "5000.00", "5500.00")

    clock(at("2027-03-01"))
    await _owner_payment(api, w, w["anna"], "12000.00", HV, "2027-03-01", assigned=(2027, 3))
    clock(at("2027-03-20"))
    run_2027 = await _next_statement_run(api, w, 2027)
    refused_naming_2026(await api.get(f"/api/weg-settlements/{run_2027}/reserve-ledger"))
    refused_naming_2026(await compute_with_roster(api, run_2027))
    values = {"paid_advances": [{"owner_profile_id": owner, "paid_total": "0.00"} for owner in await _roster(api, run_2027)]}
    refused_naming_2026(await api.post(f"/api/weg-settlements/{run_2027}/finalize", json=values))
    report = await asset_report(api, w, 2027)
    refused_naming_2026(await api.get(f"/api/weg-settlements/{report}/reserve-ledger"), report=True)
    report_values = {"bank_balances": [{"bank_account_id": w["bank"], "label": "Giro", "account_type": "LAUFEND", "balance": "0.00"}],
                     "receivables": [], "payables": []}
    await attest_fixture(api, "settlement", report, report_values)
    refused_naming_2026(await api.post(f"/api/weg-settlements/asset-reports/{report}/compute", json=report_values), report=True)
    # The opening typed at the attestation (what `main` showed) books nothing: an opening is typed in the first year only.
    typed = await api.post("/api/financial-input-coverage", json={
        "subject_kind": "settlement", "subject_id": run_2027, "confirmed_complete": True, "source_document_ids": [],
        "reason": "Synthetic fixture: typed opening", "values": {**values, "reserve_opening_balance": "5500.00",
                                                                 "reserve_override_reason": "Opening of the old program"}})
    assert (typed.status_code, typed.json()["detail"]["code"]) == (422, "RESERVE_OPENING_IMPORT_ONLY"), typed.text

    clock(at("2027-04-01"))
    response = await api.post(f"/api/settlements/{run_2026}/correction")
    assert response.status_code == 201, response.text
    corrected = response.json()["id"]
    draft = await ledger_of(api, corrected)
    assert (balances(draft), draft["opening_corrections"], listed(draft, {sh26: "sh26"})) == (
        ("1000.00", "1500.00"), "0.00", [("sh26", "CONTRIBUTION", "500.00")])
    await _compute_statement(api, corrected)
    clock(at("2027-04-02"))
    await _finalize_statement(api, corrected)
    ledger_2027 = await ledger_of(api, run_2027)
    assert (balances(ledger_2027), ledger_2027["opening_corrections"], listed(ledger_2027, {})) == (("1500.00", "1500.00"), "0.00", [])
    assert not [row for row in ledger_2027["entries"] if row.get("component") == "OPENING"]
    computed = await _compute_statement(api, run_2027)
    assert computed[w["anna"]]["paid"] == "12000.00"
    report_ledger = await ledger_of(api, report)
    assert (balances(report_ledger), report_ledger["opening_corrections"]) == (("1500.00", "1500.00"), "0.00")


@pytest.mark.engine_m4_19
async def test_a_typed_opening_of_one_reserve_does_not_refuse_the_statement_of_another_reserve_of_the_property(
        worker_tenant, clock):
    """Two reserves of one property (row 17's world): a Teil-Abrechnungskreis with its own reserve and account, and a whole-property
    scope with its own account. Anna pays Hausgeld 12.000,00 EUR a year into each (Soll 12.000,00 EUR each, no reserve part); 2025
    and 2026 are finalized in both. The Teil-Abrechnungskreis's statements carry the payload of v0.1.x with a typed gap (2025 closes
    at 1.000,00, 2026 was typed to open at 5.000,00): its 2027 refuses, naming 2026. The whole-property scope's 2027 reads its own
    reserve only (2025 and 2026 open and close at 0,00): it opens at 0,00, with no adjustment, and refuses nothing.
    """
    from tests.test_reserve_ledger import teil_payment, teil_plan, teil_statement, teil_world

    api, seed = worker_tenant
    part = await teil_world(api, seed)
    whole = await whole_property_scope(api, seed, part)
    runs = {}
    for year in (2025, 2026):
        clock(at(f"{year}-06-01"))
        await teil_payment(api, part, "12000.00", HV, f"{year}-06-01")
        await teil_payment(api, whole, "12000.00", HV, f"{year}-06-02")
        clock(at(f"{year + 1}-01-20"))
        for key, scope in (("part", part), ("whole", whole)):
            plan = await teil_plan(api, scope, year, administration="8000.00", reserve="0.00")
            runs[(key, year)] = await teil_statement(api, scope, plan, year)
    make_v01(runs[("part", 2025)], "0.00", "1000.00")
    make_v01(runs[("part", 2026)], "5000.00", "5500.00")
    clock(at("2027-03-20"))
    for key, scope in (("part", part), ("whole", whole)):
        plan = await teil_plan(api, scope, 2027, administration="8000.00", reserve="0.00")
        runs[(key, 2027)] = await teil_statement(api, scope, plan, 2027, finalize=False)
    refused_naming_2026(await api.get(f"/api/weg-settlements/{runs[('part', 2027)]}/reserve-ledger"))
    ledger = await ledger_of(api, runs[("whole", 2027)])
    assert (balances(ledger), ledger["opening_corrections"]) == (("0.00", "0.00"), "0.00")
