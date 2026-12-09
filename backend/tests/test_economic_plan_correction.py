"""A correction draft of a finalized Wirtschaftsplan starts with the positions of the plan it corrects (#1076).

A plan frozen without a data basis (#1225): a plan of 7.200,00 € (1.200,00 € + 6.000,00 €) for one unit with 1000/1000 MEA
gives 600,00 € a month; its correction draft, opened and calculated without an edit, gives the same 600,00 €; the first
position changed to 2.400,00 € gives 8.400,00 €, 700,00 € a month.

Hand figures of the issue: three positions of 1.200,00 €, 800,00 € and 500,00 € (2.500,00 €); the first one
corrected to 1.250,00 € gives 2.550,00 €. The property has one unit with the whole MEA and one owner, so the
owner's annual advance is the plan total: 2.500,00 € = 4 x 208,34 € + 8 x 208,33 €, and 2.550,00 € = 12 x 212,50 €.
"""
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create, period_data_cleanup, period_property  # noqa: F401
from tests.test_scoped_account_statements import mutate

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("period_data_cleanup")]

POSITIONS = [
    {"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "1200.00"},
    {"category_code": "HAUSMEISTER", "label": "Hausmeister", "planned_amount": "800.00"},
    {"category_code": "WINTERDIENST", "label": "Winterdienst", "planned_amount": "500.00"},
]
# Never copied: ids and the creation time of the copy are new, the plan it belongs to is the draft.
OWN_TO_THE_ROW = ("id", "economic_plan_id", "created_at")


async def finalized_plan(api, data, positions, reserve="0.00"):
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    inputs = {"planned_costs": positions, "reserve_contribution_total": reserve}
    await attest_fixture(api, "economic_plan", plan["id"], inputs)
    answer = await api.post(f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def correction_of(api, plan_id):
    answer = await api.post(f"/api/economic-plans/{plan_id}/correction")
    assert answer.status_code == 201, answer.text
    return answer.json()


async def finalized_correction(api, draft, inputs=None):
    """What the page sends: the inputs the draft shows, with the manager's changes."""
    inputs = inputs or {"planned_costs": draft["draft_inputs"]["planned_costs"],
        "reserve_contribution_total": draft["draft_inputs"]["reserve_contribution_total"]}
    await attest_fixture(api, "economic_plan", draft["id"], inputs)
    answer = await api.post(f"/api/economic-plans/{draft['id']}/finalize", json=inputs)
    assert answer.status_code == 200, answer.text
    return answer.json()


def stored(plan_id):
    """The plan row and its lines as the database holds them (the lines without what a copy gets anew), by position."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT to_jsonb(p) - 'updated_at' FROM economic_plan p WHERE id=%s", (plan_id,))
        plan = cursor.fetchone()[0]
        cursor.execute("SELECT to_jsonb(l) " + "".join(f" - '{name}'" for name in OWN_TO_THE_ROW)
            + " FROM economic_plan_line l WHERE economic_plan_id=%s ORDER BY sort_order", (plan_id,))
        return plan, [row[0] for row in cursor.fetchall()]


def count_lines():
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM economic_plan_line")
        return cursor.fetchone()[0]


def unchanged_but_replaced(before, after):
    """The row of a finalized plan after its correction: the pointer to the correction is the only difference."""
    assert after["superseded_by_id"] is not None and before["superseded_by_id"] is None
    assert {**after, "superseded_by_id": None} == before


def positions_of(plan):
    return [(line["cost_category_code"], line["label"], line["planned_amount"])
            for line in plan["lines"] if line["line_type"] == "PLANNED_COST"]


def advance_total(plan):
    return sum((Decimal(line["planned_amount"]) for line in plan["lines"] if line["line_type"] == "OWNER_ADVANCE"), Decimal("0.00"))


def typed(draft):
    """What the editor of the draft shows: the positions in the order they were typed, and the reserve."""
    return ([(row["category_code"], Decimal(row["planned_amount"])) for row in draft["draft_inputs"]["planned_costs"]],
        Decimal(draft["draft_inputs"]["reserve_contribution_total"]))


async def test_correction_draft_starts_with_the_three_positions_and_the_corrected_plan_totals_2550(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, POSITIONS)
    assert advance_total(original) == Decimal("2500.00")
    row_before, lines_before = stored(original["id"])
    assert [line["line_type"] for line in lines_before].count("PLANNED_COST") == 3

    draft = await correction_of(api, original["id"])

    # The same three positions, the same amounts, the same order: as lines (the result) and as what the manager edits.
    assert draft["status"] == "draft" and draft["superseded_by_id"] is None
    assert positions_of(draft) == [("GARTENPFLEGE", "Gartenpflege", "1200.00"),
        ("HAUSMEISTER", "Hausmeister", "800.00"), ("WINTERDIENST", "Winterdienst", "500.00")]
    assert typed(draft) == ([("GARTENPFLEGE", Decimal("1200")), ("HAUSMEISTER", Decimal("800")),
        ("WINTERDIENST", Decimal("500"))], Decimal("0"))
    assert (await api.get(f"/api/economic-plans/{draft['id']}")).json() == draft
    # The draft keeps the header of the plan it corrects and starts uncalculated for its own period.
    for field in ("property_id", "plan_year", "period_start", "period_end", "monthly_due_day", "reserve_contribution_total"):
        assert draft[field] == original[field]
    assert draft["snapshot_sha256"] is None and draft["finalized_at"] is None
    # The plan it corrects is the one it was, lines and snapshot byte for byte; only the pointer to the correction is new.
    row_after, lines_after = stored(original["id"])
    unchanged_but_replaced(row_before, row_after)
    assert lines_after == lines_before
    assert row_after["superseded_by_id"] == draft["id"]
    assert (await api.get(f"/api/economic-plans/{original['id']}")).json() == {**original, "superseded_by_id": draft["id"]}

    # The manager changes the first position to 1.250,00 € and finalizes: 2.550,00 €.
    rows = [{**row, "planned_amount": "1250.00"} if index == 0 else row
        for index, row in enumerate(draft["draft_inputs"]["planned_costs"])]
    corrected = await finalized_correction(api, draft, {"planned_costs": rows,
        "reserve_contribution_total": draft["draft_inputs"]["reserve_contribution_total"]})
    assert corrected["id"] == draft["id"] and corrected["status"] == "finalized"
    assert positions_of(corrected) == [("GARTENPFLEGE", "Gartenpflege", "1250.00"),
        ("HAUSMEISTER", "Hausmeister", "800.00"), ("WINTERDIENST", "Winterdienst", "500.00")]
    assert advance_total(corrected) == Decimal("2550.00")
    assert [line["monthly_amount"] for line in corrected["lines"] if line["line_type"] == "OWNER_ADVANCE"] == ["212.50"]

    # The old plan still totals 2.500,00 €, is marked as replaced, and nothing of it moved.
    old = (await api.get(f"/api/economic-plans/{original['id']}")).json()
    assert old["status"] == "finalized" and old["superseded_by_id"] == corrected["id"]
    assert advance_total(old) == Decimal("2500.00") and old["snapshot_sha256"] == original["snapshot_sha256"]
    row_final, lines_final = stored(original["id"])
    unchanged_but_replaced(row_before, row_final)
    assert lines_final == lines_before


async def test_a_second_correction_starts_with_the_positions_of_the_first_correction(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, POSITIONS)
    first = await correction_of(api, original["id"])
    rows = [{**row, "planned_amount": "1250.00"} if index == 0 else row
        for index, row in enumerate(first["draft_inputs"]["planned_costs"])]
    corrected = await finalized_correction(api, first, {"planned_costs": rows,
        "reserve_contribution_total": first["draft_inputs"]["reserve_contribution_total"]})
    _row, corrected_lines = stored(corrected["id"])

    second = await correction_of(api, corrected["id"])

    assert typed(second) == ([("GARTENPFLEGE", Decimal("1250")), ("HAUSMEISTER", Decimal("800")),
        ("WINTERDIENST", Decimal("500"))], Decimal("0"))
    assert positions_of(second)[0] == ("GARTENPFLEGE", "Gartenpflege", "1250.00")
    assert stored(second["id"])[1] == corrected_lines
    final = await finalized_correction(api, second)
    assert advance_total(final) == Decimal("2550.00")
    # The chain: the first plan stands replaced by the first correction, which stands replaced by the second.
    assert (await api.get(f"/api/economic-plans/{original['id']}")).json()["superseded_by_id"] == first["id"]
    assert (await api.get(f"/api/economic-plans/{first['id']}")).json()["superseded_by_id"] == second["id"]


async def test_a_plan_without_positions_is_corrected_with_its_reserve_and_advance_lines_and_no_positions(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, [])
    _row, lines_before = stored(original["id"])
    assert [line["line_type"] for line in lines_before] == ["RESERVE_CONTRIBUTION", "OWNER_ADVANCE"]

    draft = await correction_of(api, original["id"])

    assert positions_of(draft) == []
    assert typed(draft) == ([], Decimal("0"))
    assert stored(draft["id"])[1] == lines_before
    corrected = await finalized_correction(api, draft)
    assert positions_of(corrected) == [] and advance_total(corrected) == Decimal("0.00")


async def test_a_plan_with_no_lines_at_all_is_corrected_to_a_draft_without_lines(client_a_admin):
    from sqlalchemy import text

    api = client_a_admin
    data = await period_property(api, month=1)
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    # Frozen without a calculation, as an early plan: no lines, no attested inputs.
    await mutate(text("UPDATE economic_plan SET status='finalized',finalized_at=now(),"
        "snapshot_payload='{}',snapshot_sha256=:sha WHERE id=:id"), {"id": plan["id"], "sha": "c" * 64})

    draft = await correction_of(api, plan["id"])

    assert draft["lines"] == [] and draft["draft_inputs"] is None and draft["status"] == "draft"
    assert stored(plan["id"])[0]["superseded_by_id"] == draft["id"]


async def test_a_plan_with_many_positions_keeps_every_position_and_its_order(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    # Typed from the last to the first; every amount differs, so a swapped or dropped position shows.
    positions = [{"category_code": f"POS-{number:02d}", "label": f"Position {number:02d}",
        "planned_amount": f"{100 + number}.{number:02d}"} for number in reversed(range(40))]
    original = await finalized_plan(api, data, positions, reserve="12.34")
    row_before, lines_before = stored(original["id"])
    assert [line["line_type"] for line in lines_before].count("PLANNED_COST") == 40
    # 40 x 100,00 + (0 + ... + 39) + (0 + ... + 39) / 100 + the reserve of 12,34 = 4.800,14 €
    assert advance_total(original) == Decimal("4800.14")

    draft = await correction_of(api, original["id"])

    assert positions_of(draft) == positions_of(original) and len(positions_of(draft)) == 40
    assert [line["sort_order"] for line in draft["lines"]] == [line["sort_order"] for line in original["lines"]]
    assert stored(draft["id"])[1] == lines_before
    assert typed(draft) == ([(position["category_code"], Decimal(position["planned_amount"])) for position in positions],
        Decimal("12.34"))
    unchanged_but_replaced(row_before, stored(original["id"])[0])


async def test_every_attribute_of_a_line_is_copied(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    categories = {row["code"]: row for row in (await api.get("/api/cost-categories")).json()}
    positions = [
        {"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "1200.00",
         "category_id": categories["GARTENPFLEGE"]["id"], "cost_group": "UMLAGEFAEHIG"},
        {"category_code": "WEG_VERWALTERKOSTEN", "label": "Verwalter", "planned_amount": "3000.00",
         "category_id": categories["WEG_VERWALTERKOSTEN"]["id"], "cost_group": "NICHT_UMLAGEFAEHIG"},
        {"category_code": "SONSTIGE", "label": "Ohne Kategorie", "planned_amount": "50.50", "cost_group": "UMLAGEFAEHIG"},
    ]
    original = await finalized_plan(api, data, positions, reserve="600.00")
    _row, lines_before = stored(original["id"])
    by_type = {}
    for line in lines_before:
        by_type.setdefault(line["line_type"], []).append(line)
    # The fixture says something about every kind of line, so that equality means something.
    assert [line["cost_category_id"] is not None for line in by_type["PLANNED_COST"]] == [True, False, True]
    assert {line["note"] for line in by_type["PLANNED_COST"]} == {"", "nicht umlagefaehig"}
    assert Decimal(str(by_type["RESERVE_CONTRIBUTION"][0]["planned_amount"])) == 600
    owner = by_type["OWNER_ADVANCE"][0]
    assert owner["owner_profile_id"] == data["owner"]["id"] and owner["unit_id"] == data["unit"]["id"]
    assert owner["monthly_amount"] is not None and owner["distribution_base_share"] is not None
    assert owner["distribution_base_total"] is not None and owner["distribution_key"] == "MEA"

    draft = await correction_of(api, original["id"])

    lines_after = stored(draft["id"])[1]
    assert lines_after == lines_before
    assert [row["category_id"] for row in draft["draft_inputs"]["planned_costs"]] == [
        categories["GARTENPFLEGE"]["id"], categories["WEG_VERWALTERKOSTEN"]["id"], None]
    assert [row["cost_group"] for row in draft["draft_inputs"]["planned_costs"]] == [
        "UMLAGEFAEHIG", "NICHT_UMLAGEFAEHIG", "UMLAGEFAEHIG"]
    # What the page sends back gives the plan it started from.
    corrected = await finalized_correction(api, draft)
    assert stored(corrected["id"])[1] == lines_before


async def test_a_foreign_organizations_plan_is_not_found_and_nothing_is_copied(client_a_admin, client_b_admin):
    data = await period_property(client_a_admin, month=1)
    original = await finalized_plan(client_a_admin, data, POSITIONS)
    row_before, lines_before = stored(original["id"])
    lines_all = count_lines()
    plans_of_b = (await client_b_admin.get("/api/economic-plans")).json()

    answer = await client_b_admin.post(f"/api/economic-plans/{original['id']}/correction")

    assert answer.status_code == 404
    assert stored(original["id"]) == (row_before, lines_before)
    assert count_lines() == lines_all
    assert (await client_b_admin.get("/api/economic-plans")).json() == plans_of_b
    assert (await client_a_admin.get(f"/api/economic-plans/{original['id']}")).json() == original


async def test_the_hausgeld_soll_of_the_original_is_the_same_before_and_after_the_draft_and_the_correction(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, POSITIONS)

    async def ledger(plan_id):
        answer = await api.get(f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
            "economic_plan_id": plan_id, "period_start": "2026-01-01", "period_end": "2026-12-31", "as_of": "2026-12-31"})
        assert answer.status_code == 200, answer.text
        return answer.json()

    before = await ledger(original["id"])
    assert before["soll_total"] == "2500.00"
    assert [item["soll"] for item in before["open_items"]] == ["208.34"] * 4 + ["208.33"] * 8

    draft = await correction_of(api, original["id"])

    assert await ledger(original["id"]) == before
    # A draft charges nothing, whatever lines it holds: only a finalized plan has a Soll.
    assert (await ledger(draft["id"]))["soll_total"] == "0.00"
    rows = [{**row, "planned_amount": "1250.00"} if index == 0 else row
        for index, row in enumerate(draft["draft_inputs"]["planned_costs"])]
    await finalized_correction(api, draft, {"planned_costs": rows,
        "reserve_contribution_total": draft["draft_inputs"]["reserve_contribution_total"]})
    assert await ledger(original["id"]) == before
    corrected = await ledger(draft["id"])
    assert corrected["soll_total"] == "2550.00" and [item["soll"] for item in corrected["open_items"]] == ["212.50"] * 12


async def test_a_copy_that_fails_leaves_no_draft_and_the_plan_unreplaced(client_a_admin, monkeypatch):
    from app.repositories.economic_plan_repo import EconomicPlanLineRepository

    api = client_a_admin
    data = await period_property(api, month=1)
    original = await finalized_plan(api, data, POSITIONS)
    row_before, lines_before = stored(original["id"])
    lines_all = count_lines()

    async def refuse(self, economic_plan_id):
        raise RuntimeError("the lines cannot be read")

    with monkeypatch.context() as patched:
        patched.setattr(EconomicPlanLineRepository, "list_for_plan", refuse)
        with pytest.raises(RuntimeError, match="cannot be read"):
            await api.post(f"/api/economic-plans/{original['id']}/correction")

    plans = (await api.get("/api/economic-plans", params={"property_id": data["property"]["id"]})).json()
    assert [plan["id"] for plan in plans] == [original["id"]]
    assert stored(original["id"]) == (row_before, lines_before) and count_lines() == lines_all
    # The plan can be corrected afterwards: the failed attempt left no pointer behind.
    assert (await correction_of(api, original["id"]))["status"] == "draft"


# ---------------------------------------------------------------------------------------------------------------------
# A plan frozen without a data basis (#1225): the draft's editor starts with the lines, "Berechnen" never drops them
# ---------------------------------------------------------------------------------------------------------------------
HAND_POSITIONS = [
    {"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "1200.00"},
    {"category_code": "HAUSMEISTER", "label": "Hausmeister", "planned_amount": "6000.00"},
]
PAGE_PATH = "/api/economic-plans/{}/{}"  # compute and finalize of a draft


async def plan_frozen_without_data_basis(api, data, positions, reserve="0.00"):
    """A finalized plan that holds its lines and no data basis, as a plan frozen before the attestation existed.

    The product no longer finalizes such a plan, so the fixture calculates a draft and freezes it with its snapshot
    stripped of `financial_input_coverage`: what is left of the inputs is what the lines show."""
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    inputs = {"planned_costs": positions, "reserve_contribution_total": reserve}
    await attest_fixture(api, "economic_plan", plan["id"], inputs)
    answer = await api.post(PAGE_PATH.format(plan["id"], "compute"), json=inputs)
    assert answer.status_code == 200, answer.text
    await mutate(text("UPDATE economic_plan SET status='finalized',finalized_at=now(),"
        "snapshot_payload=snapshot_payload - 'financial_input_coverage',snapshot_sha256=:sha WHERE id=:id"),
        {"id": plan["id"], "sha": "d" * 64})
    row, _lines = stored(plan["id"])
    assert row["status"] == "finalized" and "financial_input_coverage" not in row["snapshot_payload"]
    frozen = (await api.get(f"/api/economic-plans/{plan['id']}")).json()
    assert frozen["draft_inputs"] is None and frozen["lines"]
    return frozen


def frozen_with(without_basis):
    return plan_frozen_without_data_basis if without_basis else finalized_plan


def monthly(plan):
    return [line["monthly_amount"] for line in plan["lines"] if line["line_type"] == "OWNER_ADVANCE"]


def as_the_page_sends(draft, first=None):
    """The request of the editor: the rows the draft shows, the first position's amount changed when `first` is given."""
    rows = [{**row, "planned_amount": first} if first and index == 0 else row
        for index, row in enumerate(draft["draft_inputs"]["planned_costs"])]
    return {"planned_costs": rows, "reserve_contribution_total": draft["draft_inputs"]["reserve_contribution_total"]}


async def calculated(api, draft, inputs):
    """„Datengrundlage bestätigen“, then „Berechnen“."""
    await attest_fixture(api, "economic_plan", draft["id"], inputs)
    answer = await api.post(PAGE_PATH.format(draft["id"], "compute"), json=inputs)
    assert answer.status_code == 200, answer.text
    return answer.json()


WITHOUT_AND_WITH = pytest.mark.parametrize("without_basis", [True, False], ids=["without a data basis", "with a data basis"])


@WITHOUT_AND_WITH
async def test_a_correction_opened_and_calculated_without_an_edit_keeps_600_a_month_and_one_edit_gives_700(client_a_admin, without_basis):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await frozen_with(without_basis)(api, data, HAND_POSITIONS)
    assert advance_total(original) == Decimal("7200.00") and monthly(original) == ["600.00"]
    row_before, lines_before = stored(original["id"])

    draft = await correction_of(api, original["id"])

    # The editor starts with both positions, in the order of the lines, and the reserve of the plan.
    assert typed(draft) == ([("GARTENPFLEGE", Decimal("1200")), ("HAUSMEISTER", Decimal("6000"))], Decimal("0"))
    assert (await api.get(f"/api/economic-plans/{draft['id']}")).json() == draft
    assert stored(draft["id"])[1] == lines_before

    same = await calculated(api, draft, as_the_page_sends(draft))
    assert positions_of(same) == [("GARTENPFLEGE", "Gartenpflege", "1200.00"), ("HAUSMEISTER", "Hausmeister", "6000.00")]
    assert advance_total(same) == Decimal("7200.00") and monthly(same) == ["600.00"]

    changed = await calculated(api, draft, as_the_page_sends(draft, first="2400.00"))
    assert positions_of(changed) == [("GARTENPFLEGE", "Gartenpflege", "2400.00"), ("HAUSMEISTER", "Hausmeister", "6000.00")]
    assert advance_total(changed) == Decimal("8400.00") and monthly(changed) == ["700.00"]

    # The plan it corrects is the one it was: lines and snapshot byte for byte, only the pointer is new.
    row_after, lines_after = stored(original["id"])
    unchanged_but_replaced(row_before, row_after)
    assert lines_after == lines_before
    assert (await api.get(f"/api/economic-plans/{original['id']}")).json() == {**original, "superseded_by_id": draft["id"]}


async def test_the_category_cost_group_and_amount_of_every_position_come_back_from_a_plan_without_a_data_basis(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    categories = {row["code"]: row for row in (await api.get("/api/cost-categories")).json()}
    positions = [
        {"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "1200.00",
         "category_id": categories["GARTENPFLEGE"]["id"], "cost_group": "UMLAGEFAEHIG"},
        {"category_code": "WEG_VERWALTERKOSTEN", "label": "Verwalter", "planned_amount": "3000.00",
         "category_id": categories["WEG_VERWALTERKOSTEN"]["id"], "cost_group": "NICHT_UMLAGEFAEHIG"},
        {"category_code": "SONSTIGE", "label": "Ohne Kategorie", "planned_amount": "50.50", "cost_group": "UMLAGEFAEHIG"},
    ]
    original = await plan_frozen_without_data_basis(api, data, positions, reserve="600.00")

    draft = await correction_of(api, original["id"])

    rows = draft["draft_inputs"]["planned_costs"]
    assert [(row["category_code"], row["label"], Decimal(row["planned_amount"]), row["category_id"], row["cost_group"],
        row["distribution_key"]) for row in rows] == [
        ("GARTENPFLEGE", "Gartenpflege", Decimal("1200"), categories["GARTENPFLEGE"]["id"], "UMLAGEFAEHIG", "MEA"),
        ("SONSTIGE", "Ohne Kategorie", Decimal("50.50"), None, "UMLAGEFAEHIG", "MEA"),
        ("WEG_VERWALTERKOSTEN", "Verwalter", Decimal("3000"), categories["WEG_VERWALTERKOSTEN"]["id"],
         "NICHT_UMLAGEFAEHIG", "MEA")]
    assert Decimal(draft["draft_inputs"]["reserve_contribution_total"]) == Decimal("600")
    # What the editor shows gives the plan it started from: 1.200,00 + 50,50 + 3.000,00 + 600,00 = 4.850,50 €.
    again = await calculated(api, draft, as_the_page_sends(draft))
    assert advance_total(again) == Decimal("4850.50") == advance_total(original)
    assert [line["note"] for line in again["lines"] if line["line_type"] == "PLANNED_COST"] == [
        line["note"] for line in original["lines"] if line["line_type"] == "PLANNED_COST"]


async def test_a_correction_of_a_correction_of_a_plan_without_a_data_basis_starts_with_the_corrected_positions(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await plan_frozen_without_data_basis(api, data, HAND_POSITIONS)
    row_before, lines_before = stored(original["id"])
    first = await correction_of(api, original["id"])
    corrected = await finalized_correction(api, first, as_the_page_sends(first, first="2400.00"))
    assert advance_total(corrected) == Decimal("8400.00") and monthly(corrected) == ["700.00"]

    second = await correction_of(api, corrected["id"])

    assert typed(second) == ([("GARTENPFLEGE", Decimal("2400")), ("HAUSMEISTER", Decimal("6000"))], Decimal("0"))
    again = await calculated(api, second, as_the_page_sends(second))
    assert advance_total(again) == Decimal("8400.00") and monthly(again) == ["700.00"]
    # The chain, and the first plan as it was frozen.
    assert (await api.get(f"/api/economic-plans/{original['id']}")).json()["superseded_by_id"] == first["id"]
    assert (await api.get(f"/api/economic-plans/{first['id']}")).json()["superseded_by_id"] == second["id"]
    unchanged_but_replaced(row_before, stored(original["id"])[0])
    assert stored(original["id"])[1] == lines_before


async def test_a_position_of_zero_euros_and_the_reserve_are_kept_when_the_plan_has_no_data_basis(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    # 0,00 € + 7.200,00 € + the reserve of 1.200,00 € = 8.400,00 €, 700,00 € a month.
    positions = [{"category_code": "GARTENPFLEGE", "label": "Gartenpflege", "planned_amount": "0.00"},
        {"category_code": "HAUSMEISTER", "label": "Hausmeister", "planned_amount": "7200.00"}]
    original = await plan_frozen_without_data_basis(api, data, positions, reserve="1200.00")
    assert advance_total(original) == Decimal("8400.00")

    draft = await correction_of(api, original["id"])

    assert typed(draft) == ([("GARTENPFLEGE", Decimal("0")), ("HAUSMEISTER", Decimal("7200"))], Decimal("1200"))
    same = await calculated(api, draft, as_the_page_sends(draft))
    assert positions_of(same) == [("GARTENPFLEGE", "Gartenpflege", "0.00"), ("HAUSMEISTER", "Hausmeister", "7200.00")]
    assert advance_total(same) == Decimal("8400.00") and monthly(same) == ["700.00"]


async def test_a_plan_without_a_data_basis_and_without_positions_starts_with_none_and_its_reserve(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    # No position is a known fact here (the plan was calculated), not an unknown: 7.200,00 € reserve, 600,00 € a month.
    original = await plan_frozen_without_data_basis(api, data, [], reserve="7200.00")
    draft = await correction_of(api, original["id"])

    assert typed(draft) == ([], Decimal("7200"))
    same = await calculated(api, draft, as_the_page_sends(draft))
    assert positions_of(same) == [] and advance_total(same) == Decimal("7200.00") and monthly(same) == ["600.00"]


@WITHOUT_AND_WITH
async def test_calculating_a_correction_without_any_position_is_refused_with_a_sentence_and_replaces_nothing(client_a_admin, without_basis):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await frozen_with(without_basis)(api, data, HAND_POSITIONS)
    draft = await correction_of(api, original["id"])
    empty = {"planned_costs": [], "reserve_contribution_total": "0.00"}
    # The data basis of the empty editor is confirmed: the refusal is about the positions, not about the basis.
    await attest_fixture(api, "economic_plan", draft["id"], empty)
    before = stored(draft["id"])

    answer = await api.post(PAGE_PATH.format(draft["id"], "compute"), json=empty)

    assert answer.status_code == 422, answer.text
    detail = answer.json()["detail"]
    assert detail["code"] == "plan_positions_missing"
    assert detail["message"].startswith("Ohne Position kann der Wirtschaftsplan nicht berechnet werden.")
    assert "löschen" in detail["message"]
    # Not a line, not an input and not the status moved.
    assert stored(draft["id"]) == before
    assert (await api.get(f"/api/economic-plans/{draft['id']}")).json() == draft
    assert positions_of(draft) == positions_of(original) and len(positions_of(draft)) == 2

    # The editor as it was opened still calculates the plan it started from.
    same = await calculated(api, draft, as_the_page_sends(draft))
    assert advance_total(same) == Decimal("7200.00") and monthly(same) == ["600.00"]


async def test_a_draft_that_holds_no_position_still_calculates_without_one(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    inputs = {"planned_costs": [], "reserve_contribution_total": "7200.00"}

    computed = await calculated(api, plan, inputs)

    assert positions_of(computed) == [] and advance_total(computed) == Decimal("7200.00") and monthly(computed) == ["600.00"]


async def test_a_plain_draft_calculated_with_positions_is_switched_to_the_reserve_alone_and_calculates(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    new_draft = {"property_id": data["property"]["id"], "plan_year": 2026, "period_start": "2026-01-01", "period_end": "2026-12-31"}
    plan = await create(api, "/api/economic-plans", new_draft)
    first = await calculated(api, plan, {"planned_costs": HAND_POSITIONS, "reserve_contribution_total": "0.00"})
    assert advance_total(first) == Decimal("7200.00") and monthly(first) == ["600.00"]
    reserve_alone = {"planned_costs": [], "reserve_contribution_total": "1200.00"}

    # Every position removed on purpose and a reserve set: 1.200,00 € a year on one unit with 1000/1000 MEA, 100,00 € a month.
    second = await calculated(api, plan, reserve_alone)

    assert positions_of(second) == [] and advance_total(second) == Decimal("1200.00") and monthly(second) == ["100.00"]
    assert (await api.get(f"/api/economic-plans/{plan['id']}")).json()["lines"] == second["lines"]
    # A new draft with the same inputs gives the same plan.
    fresh = await calculated(api, await create(api, "/api/economic-plans", new_draft), reserve_alone)
    assert positions_of(fresh) == [] and advance_total(fresh) == Decimal("1200.00") and monthly(fresh) == ["100.00"]


@WITHOUT_AND_WITH
async def test_a_calculated_correction_draft_refuses_a_calculation_without_any_position_and_keeps_its_result(client_a_admin, without_basis):
    api = client_a_admin
    data = await period_property(api, month=1)
    original = await frozen_with(without_basis)(api, data, HAND_POSITIONS)
    draft = await correction_of(api, original["id"])
    changed = await calculated(api, draft, as_the_page_sends(draft, first="2400.00"))
    assert advance_total(changed) == Decimal("8400.00") and monthly(changed) == ["700.00"]
    empty = {"planned_costs": [], "reserve_contribution_total": "0.00"}
    await attest_fixture(api, "economic_plan", draft["id"], empty)
    before = stored(draft["id"])

    answer = await api.post(PAGE_PATH.format(draft["id"], "compute"), json=empty)

    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "plan_positions_missing", answer.text
    assert stored(draft["id"]) == before
    assert positions_of((await api.get(f"/api/economic-plans/{draft['id']}")).json()) == [
        ("GARTENPFLEGE", "Gartenpflege", "2400.00"), ("HAUSMEISTER", "Hausmeister", "6000.00")]


async def test_a_correction_draft_of_a_plan_without_any_line_calculates_without_a_position(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    plan = await create(api, "/api/economic-plans", {"property_id": data["property"]["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    await mutate(text("UPDATE economic_plan SET status='finalized',finalized_at=now(),"
        "snapshot_payload='{}',snapshot_sha256=:sha WHERE id=:id"), {"id": plan["id"], "sha": "c" * 64})
    draft = await correction_of(api, plan["id"])
    assert draft["lines"] == []

    # No line means no position to replace: 1.200,00 € reserve on one unit, 100,00 € a month.
    computed = await calculated(api, draft, {"planned_costs": [], "reserve_contribution_total": "1200.00"})

    assert positions_of(computed) == [] and advance_total(computed) == Decimal("1200.00") and monthly(computed) == ["100.00"]


async def test_the_cost_group_of_a_frozen_position_is_not_the_group_its_category_has_now(client_a_admin):
    api = client_a_admin
    data = await period_property(api, month=1)
    live = {row["code"]: row for row in (await api.get("/api/cost-categories")).json()}
    # The catalog is read-only through the API; a position's group is its own input, so the fixture freezes each
    # position in the group opposite to the one its category has now (a category moved after the plan was frozen).
    flipped = {"UMLAGEFAEHIG": "NICHT_UMLAGEFAEHIG", "NICHT_UMLAGEFAEHIG": "UMLAGEFAEHIG"}
    positions = [{"category_code": code, "label": label, "planned_amount": amount, "category_id": live[code]["id"],
        "cost_group": flipped[live[code]["cost_group"]]}
        for code, label, amount in [("GARTENPFLEGE", "Gartenpflege", "1200.00"), ("WEG_VERWALTERKOSTEN", "Verwalter", "3000.00")]]
    assert {live[code]["cost_group"] for code in ("GARTENPFLEGE", "WEG_VERWALTERKOSTEN")} == {"UMLAGEFAEHIG", "NICHT_UMLAGEFAEHIG"}
    original = await plan_frozen_without_data_basis(api, data, positions)
    assert advance_total(original) == Decimal("4200.00")

    draft = await correction_of(api, original["id"])

    # The editor starts with the group the plan was frozen with, never the group of the category today.
    assert [(row["category_code"], row["cost_group"]) for row in draft["draft_inputs"]["planned_costs"]] == [
        ("GARTENPFLEGE", positions[0]["cost_group"]), ("WEG_VERWALTERKOSTEN", positions[1]["cost_group"])]
    assert positions[0]["cost_group"] != live["GARTENPFLEGE"]["cost_group"]
    assert positions[1]["cost_group"] != live["WEG_VERWALTERKOSTEN"]["cost_group"]
    # And so does the plan calculated from it: the same notes as the frozen plan, 1.200,00 + 3.000,00 = 4.200,00 €, 350,00 € a month.
    again = await calculated(api, draft, as_the_page_sends(draft))
    assert advance_total(again) == Decimal("4200.00") and monthly(again) == ["350.00"]
    assert [line["note"] for line in again["lines"] if line["line_type"] == "PLANNED_COST"] == [
        line["note"] for line in original["lines"] if line["line_type"] == "PLANNED_COST"]
