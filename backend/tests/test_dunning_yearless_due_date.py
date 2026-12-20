"""A dunning notice demands an item without a year as of its value date, whatever day the notice is made on (#1187).

A refund or payout booked without a period is a claim of the account: money left that nothing assigns to a month. Owner decision
of 2026-12-19: it is due on its value date; a position that merges refunds of different days is one item per value date; a booking
without a value date is refused for that item with the code `dunning_value_date_missing`. Before, the item was due on 1 January
of the year the notice was made in (the clock was read for it), so the same account with the same reference date demanded 450.00
until 31.12. and 400.00 from 01.01.

Every figure is written by hand. Hausgeld of March 2026: 4800.00 / 12 = 400.00, due on the 6th (a Friday). Refunds without a year:
50.00 valued 10.03.2026, 30.00 valued 15.03.2026. A tenant of the M7 seed owes rent 500.00 and an advance of 100.00 for March 2025.
The clock is the `datetime` the service reads, set to one instant; the reference date of every notice is given, so only the
clock moves.
"""
import uuid
from datetime import date
from decimal import Decimal

import psycopg2
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.engine.dunning import OverdueItem
from app.services.dunning_service import DunningService
from tests.conftest import MIGRATOR_SYNC_URL
from tests.test_dunning_booking_day import dunning_clock as dunning_clock
from tests.test_dunning_level_across_scopes import issue
from tests.test_dunning_owner_principal_recheck import (
    HAUSGELD, moved_sentence, owner_payment, refund_without_a_year, unscoped as unscoped, unscoped_draft,
    unscoped_since_2025 as unscoped_since_2025,
)
from tests.test_dunning_principal_recheck import MISSING, MOVED, refusal_of
from tests.test_m7_dunning import isolated_batch_seed as isolated_batch_seed, m7_seed as m7_seed
from tests.test_ownership_change import ownership_client, ownership_world as ownership_world
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world
from tests.test_scoped_account_statements import mutate

DECEMBER_2026 = "2026-12-15T10:00:00+00:00"
JANUARY_2027 = "2027-01-15T10:00:00+00:00"
EARLIER = "2025-06-15T10:00:00+00:00"
CLOCKS = [pytest.param(DECEMBER_2026, id="december-2026"), pytest.param(JANUARY_2027, id="january-2027"),
          pytest.param(EARLIER, id="june-2025")]


def shown(notice):
    """What the notice demands: year, due date and open amount of every item, in a fixed order. A refund without a year stores
    no year at all (null), the items with a year follow."""
    return sorted(((row["period_year"], row["due_date"], row["open_amount"]) for row in notice["included_items"]),
                  key=lambda shown_row: (shown_row[0] or 0, shown_row[1], shown_row[2]))


# --- an owner (a unit): the user check of the issue --------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("instant", CLOCKS)
async def test_an_owner_notice_with_a_fixed_reference_date_demands_the_same_on_every_day_it_is_made(unscoped, dunning_clock, instant):
    """March 2026 with the reference date 20.03.2026: the Hausgeld of 400.00 (due 06.03.) and the refund of 50.00 (due 10.03.) are
    overdue, 450.00. The clock in December 2026, in January 2027 and in June 2025 changes nothing; before, 2027 gave 400.00."""
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-10")
    async with ownership_client(w) as api:
        dunning_clock(instant)
        draft = await unscoped_draft(api, w)
        assert draft["principal_amount"] == "450.00"
        assert shown(draft) == [(None, "2026-03-10", "50.00"), (2026, "2026-03-06", "400.00")]
        issued = await issue(api, draft)
        assert (issued["principal_amount"], issued["included_items"]) == ("450.00", draft["included_items"])


@pytest.mark.asyncio
async def test_refunds_without_a_year_of_two_days_are_two_items_each_due_on_its_own_value_date(unscoped):
    """50.00 valued 10.03. and 30.00 valued 15.03. were one position of 80.00 (due on one day, whichever the notice picked); now
    each is its own item with its own due date, and the issue (which reads the account again) finds both."""
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-10")
    refund_without_a_year(w, "30.00", "2026-03-15")
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert draft["principal_amount"] == "480.00"
        assert shown(draft) == [(None, "2026-03-10", "50.00"), (None, "2026-03-15", "30.00"), (2026, "2026-03-06", "400.00")]
        issued = await issue(api, draft)
        assert (issued["principal_amount"], issued["included_items"]) == ("480.00", draft["included_items"])


@pytest.mark.asyncio
async def test_two_refunds_of_one_day_are_one_item(unscoped):
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-10")
    refund_without_a_year(w, "30.00", "2026-03-10")
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert shown(draft) == [(None, "2026-03-10", "80.00"), (2026, "2026-03-06", "400.00")]
        assert (await issue(api, draft))["principal_amount"] == "480.00"


@pytest.mark.asyncio
async def test_of_two_refunds_one_paid_back_after_the_draft_refuses_the_issue_for_its_amount_and_names_its_day(unscoped):
    """Refunds of 50.00 (10.03.) and 30.00 (15.03.) are drafted. 50.00 are then paid back on 18.03.: the money pays the oldest
    refund, so the account holds 0.00 open for the refund of 10.03. and 30.00 for that of 15.03. The issue is refused as the
    amount of the first item moved (409 `dunning_principal_changed`, the sentence names its value date), not as a position the
    account does not hold. A new draft demands the second refund alone."""
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-10")
    refund_without_a_year(w, "30.00", "2026-03-15")
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert shown(draft) == [(None, "2026-03-10", "50.00"), (None, "2026-03-15", "30.00"), (2026, "2026-03-06", "400.00")]
        owner_payment(w, "IN", "50.00", "2026-03-18", year=None, month=None)
        assert await refusal_of(api, draft, MOVED) == moved_sentence(f"{HAUSGELD} (fällig am 10.03.2026)", "50,00", "0,00")
        fresh = await unscoped_draft(api, w)
        assert shown(fresh) == [(None, "2026-03-15", "30.00"), (2026, "2026-03-06", "400.00")]


@pytest.mark.asyncio
async def test_a_refund_valued_after_the_reference_date_is_not_overdue_yet(unscoped):
    """Valued 25.03., the day after the reference date 20.03. is no day yet: only the Hausgeld is demanded. A refund valued on
    the reference date itself is not overdue either (it is overdue the day after its due date)."""
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-20")
    refund_without_a_year(w, "30.00", "2026-03-25")
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert (draft["principal_amount"], shown(draft)) == ("400.00", [(2026, "2026-03-06", "400.00")])
        later = await unscoped_draft(api, w, reference_date="2026-03-26")
        assert shown(later) == [(None, "2026-03-20", "50.00"), (None, "2026-03-25", "30.00"), (2026, "2026-03-06", "400.00")]


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["2026-01-01", "2026-03-10"], ids=["the-first-of-the-year", "the-value-date"])
async def test_a_draft_made_under_the_old_rule_is_not_issued_with_a_date_of_the_clock(unscoped, stored):
    """A draft of the old rule stored the year 0 and the first of the year of its day (2026-01-01) as the due date of the refund.
    Its position is dated by the value date now, so the issue finds no position for the stored item and refuses (409, the draft
    is made again): it is never issued with a day nobody booked. The year 0 is what makes it a row of the old rule, whatever
    date it holds (so a draft that held the value date with the year 0 is refused alike). The issued notices are frozen and never
    read again."""
    w = unscoped
    refund_without_a_year(w, "50.00", "2026-03-10")
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        await mutate(text("""UPDATE dunning_notice SET included_items = (SELECT jsonb_agg(CASE WHEN jsonb_typeof(item->'period_year') = 'null'
            THEN jsonb_set(jsonb_set(item, '{period_year}', '0'), '{due_date}', to_jsonb(CAST(:stored AS text))) ELSE item END ORDER BY ord)
            FROM jsonb_array_elements(included_items) WITH ORDINALITY AS t(item, ord)) WHERE id = :id"""),
            {"id": uuid.UUID(draft["id"]), "stored": stored})
        message = await refusal_of(api, draft, MISSING)
        assert "50,00" in message
        after = (await api.get(f"/api/dunning/{draft['id']}")).json()
        assert after["status"] == "draft"


@pytest.mark.asyncio
async def test_a_refund_of_another_year_keeps_its_value_date_whatever_the_clock_says(unscoped_since_2025, dunning_clock):
    """The draft for the fourth quarter of 2025 made in January 2027: the refund of 10.11.2025 is due on 10.11.2025."""
    w = unscoped_since_2025
    refund_without_a_year(w, "50.00", "2025-11-10")
    async with ownership_client(w) as api:
        dunning_clock(JANUARY_2027)
        draft = await unscoped_draft(api, w, economic_plan_id=None, period_start="2025-10-01", period_end="2025-12-31",
                                     reference_date="2026-01-20")
        assert (draft["principal_amount"], shown(draft)) == ("50.00", [(None, "2025-11-10", "50.00")])


# --- a tenant ---------------------------------------------------------------------------------------------------------------

def tenant_refund(seed, amount, value_date, payment_type="KALTMIETE"):
    """A booked refund to the tenant without a year and a month (the lease is paid for January and February 2025 only)."""
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO payment(id,organization_id,bank_account_id,property_id,direction,amount,value_date,payment_type,
            tenant_profile_id,lease_agreement_id,period_year,period_month,status,booked_at,booked_by)
            VALUES (%s,%s,%s,%s,'OUT',%s,%s,%s,%s,%s,NULL,NULL,'booked',now(),%s)""",
                    (str(uuid.uuid4()), str(seed["org_a_id"]), str(seed["acct_m7"]), str(seed["prop_m7"]), amount, value_date,
                     payment_type, str(seed["tenant_m7"]), str(seed["lease_m7"]), str(seed["user_a_admin_id"])))


def tenant_body(seed, **changes):
    return {"tenant_profile_id": str(seed["tenant_m7"]), "lease_agreement_id": str(seed["lease_m7"]),
            "period_start": "2025-03-01", "period_end": "2025-03-31", "reference_date": "2025-04-30", "override_fee": "0.00",
            **changes}


@pytest.mark.asyncio
@pytest.mark.parametrize("instant", CLOCKS)
async def test_a_tenant_notice_with_a_fixed_reference_date_demands_the_same_on_every_day_it_is_made(
        isolated_batch_seed, dunning_clock, instant):
    """March 2025 is unpaid: rent 500.00 and advance 100.00. A refund of 50.00 without a year, valued 20.03.2025, is a claim of
    the lease due that day: 600.00 + 50.00 = 650.00 as of 30.04.2025, in 2025, 2026 or 2027 (before: 600.00, the refund being
    due on the first of the year of the day)."""
    api, seed = isolated_batch_seed
    tenant_refund(seed, "50.00", "2025-03-20")
    dunning_clock(instant)
    response = await api.post("/api/dunning/tenant", json=tenant_body(seed))
    assert response.status_code == 201, response.text
    notice = response.json()
    assert notice["principal_amount"] == "650.00"
    assert [(row["period_year"], row["due_date"]) for row in notice["included_items"] if row["period_year"] is None] == [
        (None, "2025-03-20")]
    issued = await api.post(f"/api/dunning/{notice['id']}/issue")
    assert issued.status_code == 200, issued.text
    assert (issued.json()["principal_amount"], issued.json()["included_items"]) == ("650.00", notice["included_items"])


@pytest.mark.asyncio
async def test_a_back_dated_tenant_notice_judges_the_refund_on_its_reference_date(isolated_batch_seed):
    """A reference date before the value date (15.03.2025, refund valued 20.03.2025) does not demand the refund; the notice that
    is made later, as of 30.04.2025, does."""
    api, seed = isolated_batch_seed
    tenant_refund(seed, "50.00", "2025-03-20")
    early = await api.post("/api/dunning/tenant", json=tenant_body(seed, reference_date="2025-03-15"))
    assert early.status_code == 201, early.text
    assert early.json()["principal_amount"] == "600.00"
    late = await api.post("/api/dunning/tenant", json=tenant_body(seed))
    assert late.json()["principal_amount"] == "650.00"


# --- a claim that nothing dates ----------------------------------------------------------------------------------------------

@pytest.mark.no_db
@pytest.mark.parametrize("instant", CLOCKS)
def test_a_claim_without_a_year_and_a_value_date_is_refused_with_a_code_whatever_the_clock_says(dunning_clock, instant):
    """No clock gives it a due date: the service refuses it, 422 with the structured code and a sentence that names the claim."""
    dunning_clock(instant)
    item = OverdueItem(period_year=0, period_month=None, payment_type="KALTMIETE", soll=Decimal("0.00"),
                       ist=Decimal("-50.00"), open_amount=Decimal("50.00"))
    with pytest.raises(HTTPException) as refusal:
        DunningService._due_day(item)
    assert refusal.value.status_code == 422
    assert refusal.value.detail["code"] == "dunning_value_date_missing"
    assert refusal.value.detail["message"] == (
        "Die Fälligkeit ist nicht bekannt für: Kaltmiete 50,00 €. Die Buchung hat weder einen Zeitraum noch ein "
        "Wertstellungsdatum. Bitte korrigieren Sie die Buchung.")


@pytest.mark.no_db
def test_the_refusal_names_every_claim_that_nothing_dates():
    from app.engine.dunning import UnknownDueDate

    claims = [OverdueItem(0, None, "KALTMIETE", Decimal("0.00"), Decimal("-50.00"), Decimal("50.00")),
              OverdueItem(0, None, "HAUSGELD_VORSCHUSS", Decimal("0.00"), Decimal("-1234.50"), Decimal("1234.50"))]
    refusal = DunningService._engine_refusal(UnknownDueDate(claims))
    assert refusal.detail["code"] == "dunning_value_date_missing"
    assert "Kaltmiete 50,00 €; Hausgeldvorschuss 1.234,50 €" in refusal.detail["message"]


@pytest.mark.no_db
def test_a_409_names_a_refund_without_a_year_by_its_value_date_so_that_two_refunds_read_differently():
    """Two refunds of one type without a year (50.00 valued 10.03.2026, 30.00 valued 25.03.2026) are two items; the sentence of a
    refusal names each by its due date, the value date, and names an item with a year as before (a levy by its due date only)."""
    def name(year, month, payment_type, due):
        row = {"period_year": year, "period_month": month, "payment_type": payment_type}
        return DunningService._item_name(row, OverdueItem(
            year, month, payment_type, Decimal("0.00"), Decimal("0.00"), Decimal("50.00"), due_date=due))

    assert name(None, None, "HAUSGELD_VORSCHUSS", date(2026, 3, 10)) == "Hausgeldvorschuss (fällig am 10.03.2026)"
    assert name(None, None, "HAUSGELD_VORSCHUSS", date(2026, 3, 25)) == "Hausgeldvorschuss (fällig am 25.03.2026)"
    assert name(None, None, "KALTMIETE", None) == "Kaltmiete"
    # The year 0 is a row of the old rule, whose date is the first of a year nobody booked: it is not named.
    assert name(0, None, "HAUSGELD_VORSCHUSS", date(2026, 1, 1)) == "Hausgeldvorschuss"
    assert name(2026, 3, "HAUSGELD_VORSCHUSS", date(2026, 3, 6)) == "Hausgeldvorschuss 03/2026"
    assert name(2026, None, "SONDERZAHLUNG", date(2026, 5, 4)) == "Sonderzahlung 2026 (fällig am 04.05.2026)"


def refund_row(amount, due, year=None):
    """The item row a notice freezes for a refund without a year, as `assemble_dunning` stores it: no year at all, and the value
    date. The year 0 is the row of the old rule, which stored the first of January of the year it was made in."""
    return {"period_year": year, "period_month": None, "payment_type": "HAUSGELD_VORSCHUSS", "soll": "0.00", "ist": f"-{amount}",
            "open_amount": amount, "due_date": due}


def arrears_rows(html):
    """The cells of every row of the arrears table (the one that has the column 'Rückstand'), as text."""
    import re

    table = re.search(r"<table[^>]*>(?:(?!</table>).)*?Rückstand.*?</table>", html, re.S).group(0)
    return [re.findall(r"<td[^>]*>(.*?)</td>", row, re.S) for row in re.findall(r"<tr>.*?</tr>", table, re.S)]


@pytest.mark.no_db
def test_the_letter_names_the_value_date_of_every_refund_without_a_year_so_that_two_rows_read_differently():
    """Refunds of 50.00 (valued 10.03.2026) and 30.00 (25.03.2026), the notice as of 02.04.2026: the arrears table says which
    refund is which. Before, both rows read the period "0" and nothing else. A row with a year keeps its cells as before."""
    from types import SimpleNamespace

    from app.services.dunning_pdf import build_dunning_html

    monthly = {"period_year": 2026, "period_month": 3, "payment_type": "HAUSGELD_VORSCHUSS", "soll": "400.00", "ist": "0.00",
               "open_amount": "400.00", "due_date": "2026-03-06"}
    notice = SimpleNamespace(level=1, principal_amount=Decimal("480.00"), fee_amount=Decimal("0.00"), interest_amount=Decimal("0.00"),
                             interest_snapshot=None, total_amount=Decimal("480.00"), issue_date=date(2026, 4, 2),
                             due_date=date(2026, 4, 16), status="issued",
                             included_items=[monthly, refund_row("50.00", "2026-03-10"), refund_row("30.00", "2026-03-25")])
    rows = arrears_rows(build_dunning_html(notice))
    first_cells = [cells[0] for cells in rows if cells]
    assert first_cells[-2:] == ["Fällig am 10.03.2026", "Fällig am 25.03.2026"]
    assert "0" not in first_cells
    assert first_cells[0] == "März 2026<br/><span class=\"note\">Fällig am 06.03.2026</span>"


@pytest.mark.no_db
def test_a_notice_issued_under_the_old_rule_reads_as_it_was_issued_in_the_letter():
    """Two rows of the old rule: the year 0 and the first of January of the year the notice was made in as the date. The letter
    prints the period "0" and no date, as it printed them; a row of the new rule beside them prints its value date. The
    rows are documents: nothing the notice shows changes with a later release."""
    from types import SimpleNamespace

    from app.services.dunning_pdf import build_dunning_html

    notice = SimpleNamespace(level=1, principal_amount=Decimal("80.00"), fee_amount=Decimal("0.00"), interest_amount=Decimal("0.00"),
                             interest_snapshot=None, total_amount=Decimal("80.00"), issue_date=date(2026, 4, 2),
                             due_date=date(2026, 4, 16), status="issued",
                             included_items=[refund_row("50.00", "2026-01-01", year=0), refund_row("30.00", "2026-03-25")])
    html = build_dunning_html(notice)
    assert [cells[0] for cells in arrears_rows(html) if cells][-2:] == ["0", "Fällig am 25.03.2026"]
    assert "Fällig am 01.01.2026" not in html


# --- the level of a refund: what an earlier notice demanded under the old rule is another item ---------------------------------

def legacy_tenant_notice(seed, items, level=1):
    """A notice of the tenant issued under the old rule, written as the owner of the tables (the old rule is no code any more)."""
    import json
    from datetime import datetime, timezone

    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO dunning_notice(id,organization_id,tenant_profile_id,level,issue_date,due_date,principal_amount,
            fee_amount,total_amount,included_items,status,issued_at,issued_by)
            VALUES (%s,%s,%s,%s,'2025-02-10','2025-02-24',50,0,50,%s::jsonb,'issued',%s,%s)""",
                    (str(uuid.uuid4()), str(seed["org_a_id"]), str(seed["tenant_m7"]), level, json.dumps(items),
                     datetime(2025, 2, 10, 10, 0, tzinfo=timezone.utc), str(seed["user_a_admin_id"])))


JANUARY = {"period_start": "2025-01-01", "period_end": "2025-01-31", "override_fee": None}


async def january_notice(api, seed):
    """The notice for January 2025, the month of the refund valued 01.01.2025: January is paid, so the refund is the only item."""
    response = await api.post("/api/dunning/tenant", json=tenant_body(seed, **JANUARY))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_a_refund_valued_on_the_first_of_january_is_a_new_item_after_a_notice_of_the_old_rule_that_stored_that_date(
        isolated_batch_seed):
    """The old rule demanded a refund without a year on the first of January of the year it was made in (2025) and stored the year 0
    with it. A refund valued on exactly that day is another item of the new rule (owner decision of 2026-12-19: it starts at level
    1): it inherits neither the level nor the fee of the notice that demanded another refund. Without the distinction the stored
    first of January matched, and the notice came out level 2 with the fee of 2.50."""
    api, seed = isolated_batch_seed
    tenant_refund(seed, "50.00", "2025-01-01")
    legacy_tenant_notice(seed, [{"period_year": 0, "period_month": None, "payment_type": "KALTMIETE", "soll": "0.00", "ist": "-50.00",
                                 "open_amount": "50.00", "due_date": "2025-01-01", "_dunning_format": 2}])
    notice = await january_notice(api, seed)
    assert (notice["level"], notice["fee_amount"], notice["principal_amount"]) == (1, "0.00", "50.00")
    assert [(row["period_year"], row["due_date"]) for row in notice["included_items"]] == [(None, "2025-01-01")]


@pytest.mark.asyncio
async def test_a_refund_demanded_by_a_notice_of_the_new_rule_and_still_open_is_level_two(isolated_batch_seed):
    """The same refund (valued 01.01.2025) demanded again after a notice of the new rule issued it: the item is the same, so the
    notice is level 2 with the fee of the level (2.50). Unchanged by the distinction from the old rule."""
    api, seed = isolated_batch_seed
    tenant_refund(seed, "50.00", "2025-01-01")
    first = await january_notice(api, seed)
    assert (first["level"], first["fee_amount"]) == (1, "0.00")
    assert (await api.post(f"/api/dunning/{first['id']}/issue")).status_code == 200
    second = await january_notice(api, seed)
    assert (second["level"], second["fee_amount"]) == (2, "2.50")
    assert [(row["period_year"], row["due_date"]) for row in second["included_items"]] == [(None, "2025-01-01")]


@pytest.mark.asyncio
async def test_a_hausgeld_refund_repaid_next_year_keeps_its_date_until_settled(unscoped):
    w = unscoped
    period = dict(economic_plan_id=None, period_start="2026-12-01", period_end="2027-01-10", reference_date="2027-01-10")
    refund_without_a_year(w, "50.00", "2026-12-20")
    owner_payment(w, "IN", "20.00", "2027-01-05", year=None, month=None)
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, **period)
        assert shown(draft) == [(None, "2026-12-20", "30.00")]
        assert shown(await issue(api, draft)) == shown(draft)
        second = await unscoped_draft(api, w, **period)
        assert second["level"] == 2
        owner_payment(w, "IN", "30.00", "2027-01-06", year=None, month=None)
        assert await refusal_of(api, second, MOVED) == moved_sentence(f"{HAUSGELD} (fällig am 20.12.2026)", "30,00", "0,00")
        settled = await api.post("/api/dunning/owner", json={"unit_id": w["unit"], **period})
        assert settled.status_code == 422 and "keine überfälligen Beträge" in settled.text
