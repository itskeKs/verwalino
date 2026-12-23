"""The per-unit direct amounts of one cost in all standing tenant statements, through the real API (#1357).

The rule itself is proven by hand figures in tests/engine/test_direct_amounts_across_statements.py; here the service reads
the saved inputs and charged amounts of other statements. A finalized original and its pending correction are
alternatives. Finalized corrections replace their predecessors, and another property or organization never counts.
Every figure is written down: a cost of 100,00 EUR, two flats of 50 m², one tenant each for the whole of 2025.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.engine.types import DIRECT_KEYS
from app.repositories.settlement_repo import SettlementRunRepository
from tests.direct_amounts_support import amounts_body, attest_statement, confirmed_cost, correct_cost, flats, statement_for
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_organization_export import export_store as export_store
from tests.test_organization_import import import_target as import_target
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_settlement_scope_overlap import add_run, overlap_fixture

pytestmark = pytest.mark.asyncio

CODE = "direct_amounts_across_statements_exceed_cost"


async def post(api, house, tenant, action, amounts, key="MANUELLER_BETRAG", cost=None):
    run = house["rows"][tenant - 1]["run"]
    return await api.post(f"/api/settlements/{run['id']}/{action}", json=amounts_body(house, amounts, key, cost))


async def run_of(api, house, tenant):
    return (await api.get(f"/api/settlements/{house['rows'][tenant - 1]['run']['id']}")).json()


def cost_lines(run):
    return [Decimal(line["amount"]) for line in run["lines"] if line["line_type"] == "COST"]


def totals(answer):
    detail = answer.json()["detail"]
    assert detail["code"] == CODE, answer.text
    return Decimal(detail["other_total"]), Decimal(detail["own_total"]), Decimal(detail["direct_total"]), Decimal(detail["cost_total"])


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
async def test_every_direct_key_is_checked_across_statements_by_the_service(client_a_admin, period_data_cleanup, key):
    """The guard through the API: 80,00 + 80,00 on 100,00 is refused for each key, 80,00 + 20,00 is charged as entered."""
    house = await flats(client_a_admin, 100, cost_more={"tenant_distribution_key": key})
    assert (await post(client_a_admin, house, 1, "compute", [(0, "80.00")], key)).status_code == 200
    refused = await post(client_a_admin, house, 2, "compute", [(1, "80.00")], key)
    assert refused.status_code == 422, refused.text
    assert totals(refused) == (Decimal("80.00"), Decimal("80.00"), Decimal("160.00"), Decimal("100.00"))
    assert (await run_of(client_a_admin, house, 2))["total_cost"] is None
    accepted = await post(client_a_admin, house, 2, "compute", [(1, "20.00")], key)
    assert accepted.status_code == 200, accepted.text
    assert cost_lines(accepted.json()) == [Decimal("20.00")]
    assert cost_lines(await run_of(client_a_admin, house, 1)) == [Decimal("80.00")]


async def test_a_recalculation_counts_the_amounts_of_the_statement_once_and_a_preview_saves_nothing(client_a_admin, period_data_cleanup):
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    # What an earlier calculation of the statement stated for another flat is replaced too: 40,00 + 50,00, then 70,00 alone.
    assert (await post(api, house, 1, "compute", [(0, "40.00"), (1, "50.00")])).status_code == 200
    assert (await post(api, house, 1, "compute", [(0, "70.00")])).status_code == 200
    for amount in ("80.00", "80.00", "100.00"):      # each alone is within the cost; the earlier 80,00 is replaced, not added
        assert (await post(api, house, 1, "compute", [(0, amount)])).status_code == 200
    saved = await api.post(f"/api/settlements/{house['rows'][0]['run']['id']}/compute")    # no body: the saved 100,00
    assert saved.status_code == 200 and cost_lines(saved.json()) == [Decimal("100.00")]
    assert (await post(api, house, 2, "compute", [(1, "0.01")])).status_code == 422                  # 100,00 + 0,01
    assert (await post(api, house, 1, "compute", [(0, "80.00")])).status_code == 200
    assert (await post(api, house, 2, "preview", [(1, "20.01")])).status_code == 422                  # 80,00 + 20,01
    assert (await post(api, house, 2, "preview", [(1, "20.00")])).status_code == 200                  # 100,00 = the cost
    second = await run_of(api, house, 2)
    assert (second["total_cost"], second["lines"]) == (None, [])                                      # a preview saved nothing
    assert (await post(api, house, 2, "compute", [(1, "20.00")])).status_code == 200


async def test_a_finalized_statement_counts_and_keeps_every_figure(client_a_admin, period_data_cleanup):
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    assert (await post(api, house, 1, "finalize", [(0, "80.00")])).status_code == 200
    frozen = await run_of(api, house, 1)
    assert (frozen["status"], frozen["total_cost"]) == ("finalized", "80.00")
    refused = await post(api, house, 2, "compute", [(1, "80.00")])
    assert totals(refused) == (Decimal("80.00"), Decimal("80.00"), Decimal("160.00"), Decimal("100.00"))
    refused_finalize = await post(api, house, 2, "finalize", [(1, "20.01")])
    assert totals(refused_finalize) == (Decimal("80.00"), Decimal("20.01"), Decimal("100.01"), Decimal("100.00"))
    assert await run_of(api, house, 1) == frozen                      # the same document, the same hash, the same lines
    assert (await post(api, house, 2, "finalize", [(1, "20.00")])).status_code == 200
    assert await run_of(api, house, 1) == frozen


async def test_a_statement_that_states_the_flat_of_another_one_adds_nothing_and_zero_adds_nothing(client_a_admin, period_data_cleanup):
    """Unknown is not zero, zero is not unknown, and neither is a reason to refuse: 100,00 stand in the other statement."""
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    assert (await post(api, house, 1, "compute", [(0, "100.00")])).status_code == 200
    states_only_the_other_flat = await post(api, house, 2, "compute", [(0, "100.00")])     # no amount for its own flat
    assert states_only_the_other_flat.status_code == 200, states_only_the_other_flat.text
    assert cost_lines(states_only_the_other_flat.json()) == []                              # unknown: nothing charged
    zero = await post(api, house, 2, "compute", [(0, "100.00"), (1, "0.00")])               # an amount of nothing for its own flat
    assert zero.status_code == 200, zero.text
    refused = await post(api, house, 2, "compute", [(1, "0.01")])                           # one cent beyond the 100,00
    assert totals(refused)[:3] == (Decimal("100.00"), Decimal("0.01"), Decimal("100.01"))


@pytest.mark.parametrize("action", ["compute", "finalize"])
@pytest.mark.parametrize("vacancy_first", [True, False], ids=["vacancy-first", "tenant-first"])
async def test_manual_reservations_count_even_when_by_another_unit_without_a_cost_line(
    client_a_admin, period_data_cleanup, vacancy_first, action,
):
    api = client_a_admin
    house = await flats(api, 100, tenants=(1, 1, 0))
    vacancy = (1, [(2, "80.00")])
    tenant = (2, [(1, "80.00")])
    (first, first_amounts), (second, second_amounts) = (vacancy, tenant) if vacancy_first else (tenant, vacancy)
    started = await post(api, house, first, action, first_amounts)
    expected = [] if vacancy_first else [Decimal("80.00")]
    assert started.status_code == 200 and cost_lines(started.json()) == expected, started.text

    refused = await post(api, house, second, action, second_amounts)
    assert refused.status_code == 422, refused.text
    assert totals(refused) == tuple(map(Decimal, ("80.00", "80.00", "160.00", "100.00")))
    assert (await run_of(api, house, second))["total_cost"] is None


@pytest.mark.parametrize("previously_billable", [True, False], ids=["inactive-version", "non-billable-version"])
async def test_raw_manual_inputs_for_inactive_or_non_billable_versions_are_excluded(
    client_a_admin, period_data_cleanup, previously_billable,
):
    api = client_a_admin
    house = await flats(api, 100, tenants=(1, 1, 0), cost_more={
        "tenant_apportionable": "UMLAGEFAEHIG" if previously_billable else "NICHT_UMLAGEFAEHIG",
    })
    old = house["cost"]
    first = f"/api/settlements/{house['rows'][0]['run']['id']}"
    extras = amounts_body(house, [(2, "80.00")], cost=old)
    if previously_billable:
        latest = await correct_cost(api, old, gross_amount="100.00")
        await attest_statement(api, house["rows"][0]["run"])
        extras["manual_amounts"].extend(amounts_body(house, [(0, "1.00")], cost=latest)["manual_amounts"])

    computed = await api.post(f"{first}/compute", json=extras)
    assert computed.status_code == 200 and cost_lines(computed.json()) == ([Decimal(1)] if previously_billable else []), computed.text
    reset = await api.patch(f"{first}/advance-payments", json={"advance_payments_total": "5.00"})
    assert reset.status_code == 200 and reset.json()["lines"] == [], reset.text
    if not previously_billable:
        latest = await correct_cost(api, old, tenant_apportionable="UMLAGEFAEHIG")

    await attest_statement(api, house["rows"][1]["run"])
    amount = "99.00" if previously_billable else "100.00"
    accepted = await post(api, house, 2, "finalize", [(1, amount)], cost=latest)
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal(amount)], accepted.text


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
async def test_a_correction_releases_the_original_amount_only_when_finalized(client_a_admin, period_data_cleanup, key):
    house = await flats(client_a_admin, 100, cost_more={"tenant_distribution_key": key})
    api = client_a_admin
    assert (await post(api, house, 1, "finalize", [(0, "80.00")], key)).status_code == 200
    created = await api.post(f"/api/settlements/{house['rows'][0]['run']['id']}/correction")
    assert created.status_code == 201, created.text
    replacement = created.json()
    await attest_statement(api, replacement)
    corrected = {**house, "rows": [{"run": replacement}, *house["rows"][1:]]}
    frozen = await run_of(api, house, 1)
    assert totals(await post(api, house, 2, "compute", [(1, "30.00")], key))[:3] == (
        Decimal("80.00"), Decimal("30.00"), Decimal("110.00"))
    # The draft reserves the larger of 80,00 already billed and 90,00 proposed.
    assert (await post(api, corrected, 1, "compute", [(0, "90.00")], key)).status_code == 200
    assert totals(await post(api, house, 2, "preview", [(1, "20.00")], key))[:3] == (
        Decimal("90.00"), Decimal("20.00"), Decimal("110.00"))
    # A reduction to 0,01 frees no room until finalized: 80,00 + 99,99 would be 179,99.
    assert (await post(api, corrected, 1, "compute", [(0, "0.01")], key)).status_code == 200
    refused = await post(api, house, 2, "finalize", [(1, "99.99")], key)
    assert refused.status_code == 422, refused.text
    assert totals(refused)[:3] == (Decimal("80.00"), Decimal("99.99"), Decimal("179.99"))
    assert await run_of(api, house, 1) == frozen
    assert (await post(api, corrected, 1, "finalize", [(0, "0.01")], key)).status_code == 200
    assert (await post(api, house, 2, "compute", [(1, "99.99")], key)).status_code == 200
    # A second correction reserves only its immediate predecessor (0,01), not the older 80,00.
    next_correction = await api.post(f"/api/settlements/{replacement['id']}/correction")
    assert next_correction.status_code == 201, next_correction.text
    await attest_statement(api, next_correction.json())
    corrected["rows"][0] = {"run": next_correction.json()}
    assert (await post(api, corrected, 1, "compute", [(0, "0.01")], key)).status_code == 200
    assert (await post(api, house, 2, "finalize", [(1, "99.99")], key)).status_code == 200


@pytest.mark.parametrize("old_key", sorted(DIRECT_KEYS))
@pytest.mark.parametrize("state", ["computed", "reset", "finalized", "legacy"])
async def test_a_cost_key_change_counts_the_key_used_by_the_other_statement(
        client_a_admin, period_data_cleanup, old_key, state):
    api = client_a_admin
    house = await flats(api, 100, cost_more={"tenant_distribution_key": old_key})
    new_key, = DIRECT_KEYS - {old_key}
    body = amounts_body(house, [(0, "80.00")], old_key)
    # An inactive input list may be stored too. It is not evidence that the statement used that key.
    body.update(amounts_body(house, [(0, "99.00")], new_key))
    run = house["rows"][0]["run"]
    action = "finalize" if state == "finalized" else "compute"
    result = await api.post(f"/api/settlements/{run['id']}/{action}", json=body)
    assert result.status_code == 200 and cost_lines(result.json()) == [Decimal("80.00")], result.text
    if state == "reset":
        reset = await api.patch(f"/api/settlements/{run['id']}/advance-payments", json={"advance_payments_total": "10.00"})
        assert reset.status_code == 200 and reset.json()["total_cost"] is None, reset.text
    if state == "legacy":
        # Before the editor persisted extra_inputs, the computation and frozen cost inputs already held the amounts.
        import psycopg2
        from tests.conftest import MIGRATOR_SYNC_URL

        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE settlement_run SET snapshot_payload = snapshot_payload - 'extra_inputs' WHERE id = %s",
                           (run["id"],))
            assert cursor.rowcount == 1
    corrected = await correct_cost(api, house["cost"], tenant_distribution_key=new_key)
    await attest_statement(api, house["rows"][1]["run"])
    refused = await post(api, house, 2, "finalize", [(1, "100.00")], new_key, corrected)
    assert refused.status_code == 422, refused.text
    assert totals(refused) == (Decimal("80.00"), Decimal("100.00"), Decimal("180.00"), Decimal("100.00"))
    accepted = await post(api, house, 2, "finalize", [(1, "20.00")], new_key, corrected)
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("20.00")], accepted.text


@pytest.mark.parametrize("old_key", sorted(DIRECT_KEYS))
async def test_a_statement_correction_using_the_new_cost_key_reserves_only_the_larger_alternative(
        client_a_admin, period_data_cleanup, old_key):
    api = client_a_admin
    house = await flats(api, 100, cost_more={"tenant_distribution_key": old_key})
    new_key, = DIRECT_KEYS - {old_key}
    assert (await post(api, house, 1, "finalize", [(0, "80.00")], old_key)).status_code == 200
    latest = await correct_cost(api, house["cost"], tenant_distribution_key=new_key)
    original_id = house["rows"][0]["run"]["id"]
    correction = await api.post(f"/api/settlements/{original_id}/correction")
    assert correction.status_code == 201, correction.text
    await attest_statement(api, correction.json())
    await attest_statement(api, house["rows"][1]["run"])
    corrected = {**house, "rows": [{"run": correction.json()}, *house["rows"][1:]]}
    assert (await post(api, corrected, 1, "compute", [(0, "70.00")], new_key, latest)).status_code == 200
    refused = await post(api, house, 2, "finalize", [(1, "20.01")], new_key, latest)
    assert refused.status_code == 422, refused.text
    assert totals(refused)[:3] == (Decimal("80.00"), Decimal("20.01"), Decimal("100.01"))
    assert (await post(api, house, 2, "compute", [(1, "20.00")], new_key, latest)).status_code == 200
    assert (await post(api, corrected, 1, "finalize", [(0, "70.00")], new_key, latest)).status_code == 200
    assert (await post(api, house, 2, "finalize", [(1, "30.00")], new_key, latest)).status_code == 200


async def test_two_pending_corrections_share_the_same_original_manual_amount(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, tenants=(2,))
    for tenant, amount in enumerate(("29.75", "30.25"), 1):
        original = await post(api, house, tenant, "finalize", [(0, "60.00")])
        assert original.status_code == 200 and cost_lines(original.json()) == [Decimal(amount)], original.text

    external = "EXTERNE_ABRECHNUNG"
    latest = await correct_cost(api, house["cost"], tenant_distribution_key=external)
    replacements = []
    for row in house["rows"]:
        replacement = await create(api, f"/api/settlements/{row['run']['id']}/correction", {})
        await attest_statement(api, replacement)
        replacements.append(replacement)
    originals = [await run_of(api, house, tenant) for tenant in (1, 2)]

    # Both original versions reserve one shared 60.00. One external replacement alongside an original
    # reserves 80.00. Two external replacements reserve 40.00. None of the four states exceeds 100.00.
    replacement_inputs = []
    for replacement, (start, end) in zip(replacements, (("2025-01-01", "2025-06-30"), ("2025-07-01", "2025-12-31")),
                                        strict=True):
        body = amounts_body(house, [(0, "20.00")], external, latest)
        body["external_amounts"][0].update(period_from=start, period_to=end)
        endpoint = f"/api/settlements/{replacement['id']}"
        computed = await api.post(f"{endpoint}/compute", json=body)
        assert computed.status_code == 200 and cost_lines(computed.json()) == [Decimal(20)], computed.text
        replacement_inputs.append((endpoint, body))

    assert [await run_of(api, house, tenant) for tenant in (1, 2)] == originals
    for endpoint, body in replacement_inputs:
        finalized = await api.post(f"{endpoint}/finalize", json=body)
        assert finalized.status_code == 200 and cost_lines(finalized.json()) == [Decimal(20)], finalized.text


async def test_overlapping_manual_reservations_fit_both_external_replacements(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 105, tenants=(1, 1, 1, 0, 0, 0))
    for tenant, pair in enumerate(((3, 4), (4, 5), (3, 5)), 1):
        inputs = [(tenant - 1, "1.00"), *((index, "30.00") for index in pair)]
        original = await post(api, house, tenant, "finalize", inputs)
        assert original.status_code == 200 and cost_lines(original.json()) == [Decimal(1)], original.text

    external = "EXTERNE_ABRECHNUNG"
    latest = await correct_cost(api, house["cost"], tenant_distribution_key=external)
    # Keep statement 3. The four choices for statements 1 and 2 reserve 93, 102, 102 and 81 euros.
    # In each of the 102-euro choices one statement uses external amounts and the other keeps its manual inputs.
    for index, row in enumerate(house["rows"][:2]):
        replacement = await create(api, f"/api/settlements/{row['run']['id']}/correction", {})
        await attest_statement(api, replacement)
        body = amounts_body(house, [(index, "10.00")], external, latest)
        computed = await api.post(f"/api/settlements/{replacement['id']}/compute", json=body)
        assert computed.status_code == 200 and cost_lines(computed.json()) == [Decimal(10)], computed.text


async def test_dated_external_amount_charged_in_full_in_two_periods_counts_in_each(client_a_admin, period_data_cleanup):
    api = client_a_admin
    key = "EXTERNE_ABRECHNUNG"
    house = await flats(api, 100, tenants=(1,), cost_more={"tenant_distribution_key": key,
        "service_period_from": "2025-07-01", "service_period_to": "2026-06-30"})
    row = house["rows"][0]
    following = await statement_for(api, house["home"], row["lease"], "2026-01-01", "2026-12-31")

    async def finalize(run, amount):
        body = amounts_body(house, [(0, amount)], key)
        body["external_amounts"][0].update(period_from="2025-07-01", period_to="2026-06-30")
        return await api.post(f"/api/settlements/{run['id']}/finalize", json=body)

    first = await finalize(row["run"], "60.00")
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal("60.00")], first.text
    refused = await finalize(following, "60.00")
    assert refused.status_code == 422, refused.text
    assert totals(refused) == (Decimal("60.00"), Decimal("60.00"), Decimal("120.00"), Decimal("100.00"))
    accepted = await finalize(following, "40.00")
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("40.00")], accepted.text


async def test_two_tenants_can_use_the_same_dated_external_inputs_in_one_period(client_a_admin, period_data_cleanup):
    api = client_a_admin
    key = "EXTERNE_ABRECHNUNG"
    house = await flats(api, 100, tenants=(2,), cost_more={"tenant_distribution_key": key})
    body = amounts_body(house, [(0, "40.00"), (0, "60.00")], key)
    body["external_amounts"][0].update(period_from="2025-01-01", period_to="2025-06-30")
    body["external_amounts"][1].update(period_from="2025-07-01", period_to="2025-12-31")
    for row, amount in zip(house["rows"], ("40.00", "60.00"), strict=True):
        result = await api.post(f"/api/settlements/{row['run']['id']}/finalize", json=body)
        assert result.status_code == 200 and cost_lines(result.json()) == [Decimal(amount)], result.text


@pytest.mark.parametrize("legacy_reset", [False, True], ids=["computed-evidence", "legacy-extras-only"])
async def test_reset_draft_still_reserves_only_its_selected_dated_external_amount(
    client_a_admin, period_data_cleanup, legacy_reset,
):
    api = client_a_admin
    key = "EXTERNE_ABRECHNUNG"
    house = await flats(api, 100, tenants=(2,), cost_more={"tenant_distribution_key": key})
    body = amounts_body(house, [(0, "40.00"), (0, "60.00")], key)
    body["external_amounts"][0].update(period_from="2025-01-01", period_to="2025-06-30")
    body["external_amounts"][1].update(period_from="2025-07-01", period_to="2025-12-31")
    first, second = [f"/api/settlements/{row['run']['id']}" for row in house["rows"]]

    computed = await api.post(f"{first}/compute", json=body)
    assert computed.status_code == 200 and cost_lines(computed.json()) == [Decimal("40.00")], computed.text
    for advance in ("5.00", "7.50"):
        cleared = await api.patch(f"{first}/advance-payments", json={"advance_payments_total": advance})
        assert cleared.status_code == 200 and cleared.json()["total_cost"] is None, cleared.text
    draft = (await api.get(first)).json()
    assert (draft["total_cost"], draft["lines"], draft["extra_inputs"]["external_amounts"]) == (
        None, [], body["external_amounts"])

    if legacy_reset:
        import psycopg2
        from tests.conftest import MIGRATOR_SYNC_URL

        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute(
                "UPDATE settlement_run SET snapshot_payload = jsonb_build_object('extra_inputs', snapshot_payload->'extra_inputs')"
                " WHERE id = %s", (draft["id"],))
            assert cursor.rowcount == 1

    if not legacy_reset:
        excessive = {"external_amounts": [{**body["external_amounts"][1], "tenant_amount": "60.01"}]}
        over_limit = await api.post(f"{second}/preview", json=excessive)
        assert over_limit.status_code == 422, over_limit.text
        assert totals(over_limit) == tuple(map(Decimal, ("40.00", "60.01", "100.01", "100.00")))

    accepted = await api.post(f"{second}/finalize", json=body)
    if legacy_reset:
        assert accepted.status_code == 422 and "nicht sicher geprüft" in accepted.json()["detail"], accepted.text
        assert "160,00" not in accepted.json()["detail"]

    await attest_fixture(api, "settlement", draft["id"], {
        "advance_payments_total": "7.50", "advance_payments_source": "MANUAL",
        "heating_advance_payments_total": "0.00", "heating_advance_payments_source": "MANUAL",
    })
    recalculated = await api.post(f"{first}/compute")
    assert recalculated.status_code == 200 and cost_lines(recalculated.json()) == [Decimal("40.00")], recalculated.text
    if legacy_reset:
        accepted = await api.post(f"{second}/finalize", json=body)
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("60.00")], accepted.text


async def test_external_reservations_in_a_reset_draft_survive_archive_round_trip(rent_world, import_target, export_store):
    key = "EXTERNE_ABRECHNUNG"
    async with api_client(rent_world) as api:
        house = await flats(api, 100, tenants=(2,), cost_more={"tenant_distribution_key": key})
        first, second = [row["run"]["id"] for row in house["rows"]]
        body = amounts_body(house, [(0, "40.00"), (0, "60.00")], key)
        body["external_amounts"][0].update(period_from="2025-01-01", period_to="2025-06-30")
        body["external_amounts"][1].update(period_from="2025-07-01", period_to="2025-12-31")
        computed = await api.post(f"/api/settlements/{first}/compute", json=body)
        assert computed.status_code == 200 and cost_lines(computed.json()) == [Decimal("40.00")], computed.text
        cleared = await api.patch(f"/api/settlements/{first}/advance-payments", json={"advance_payments_total": "5.00"})
        assert cleared.status_code == 200 and cleared.json()["total_cost"] is None, cleared.text
        archive = await api.post("/api/organizations/export")
        assert archive.status_code == 200, archive.text

    async with api_client(import_target) as api:
        restored = await api.post("/api/organizations/import", files={"file": ("reset-draft.tar.gz", archive.content)})
        assert restored.status_code == 200, restored.text
        ids = restored.json()["id_map"]["settlement_run"]
        draft = (await api.get(f"/api/settlements/{ids[first]}")).json()
        assert (draft["total_cost"], draft["lines"]) == (None, [])
        await attest_statement(api, {"id": ids[second]})
        restored_inputs = {"external_amounts": draft["extra_inputs"]["external_amounts"]}
        excessive = {"external_amounts": [{**restored_inputs["external_amounts"][1], "tenant_amount": "60.01"}]}
        preview = await api.post(f"/api/settlements/{ids[second]}/preview", json=excessive)
        assert preview.status_code == 422, preview.text
        assert totals(preview) == tuple(map(Decimal, ("40.00", "60.01", "100.01", "100.00")))
        finalized = await api.post(f"/api/settlements/{ids[second]}/finalize", json=restored_inputs)
        assert finalized.status_code == 200 and cost_lines(finalized.json()) == [Decimal("60.00")], finalized.text


async def test_a_correction_cap_refusal_explains_the_same_reachable_selection(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, tenants=(2, 2))
    for tenant, flat, amount, share in ((1, 0, "80.00", "39.67"), (3, 1, "20.00", "9.92")):
        original = await post(api, house, tenant, "finalize", [(flat, amount)])
        assert original.status_code == 200 and cost_lines(original.json()) == [Decimal(share)], original.text

    key = "EXTERNE_ABRECHNUNG"
    latest = await correct_cost(api, house["cost"], tenant_distribution_key=key)
    original_id = house["rows"][0]["run"]["id"]
    correction = await create(api, f"/api/settlements/{original_id}/correction", {})
    await attest_statement(api, correction)
    body = amounts_body(house, [(0, "81.00")], key, latest)
    body["external_amounts"][0].update(period_from="2025-01-01", period_to="2025-06-30")
    refused = await api.post(f"/api/settlements/{correction['id']}/compute", json=body)
    assert refused.status_code == 422, refused.text
    # The finalized other flat has 20.00 reserved. The superseded alternative for this flat has 80.00.
    assert totals(refused) == tuple(map(Decimal, ("20.00", "81.00", "101.00", "100.00")))
    assert "dafür schon 20,00 € eingetragen" in refused.json()["detail"]["message"]
    assert "zählt nur einmal" not in refused.json()["detail"]["message"]


async def test_a_cost_corrected_after_the_other_statement_was_finalized_still_counts(client_a_admin, period_data_cleanup):
    """The cost item is corrected (a new item, 120,00): the finalized statement carries its amounts under the old item."""
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    assert (await post(api, house, 1, "finalize", [(0, "80.00")])).status_code == 200
    correction = await api.post(f"/api/cost-entries/{house['cost']['id']}/correction", json={"gross_amount": "120.00"})
    assert correction.status_code == 201, correction.text
    assert (await api.post(f"/api/cost-entries/{correction.json()['id']}/confirm")).status_code == 200
    again = await api.post(f"/api/cost-entries/{correction.json()['id']}/correction", json={"gross_amount": "130.00"})
    assert again.status_code == 201, again.text
    assert (await api.post(f"/api/cost-entries/{again.json()['id']}/confirm")).status_code == 200
    latest = again.json()                                            # a chain of three items: 100,00, 120,00, 130,00
    await attest_statement(api, house["rows"][1]["run"])             # the cost changed: the period inputs are declared again
    refused = await post(api, house, 2, "compute", [(1, "50.01")], cost=latest)
    assert totals(refused) == (Decimal("80.00"), Decimal("50.01"), Decimal("130.01"), Decimal("130.00"))
    accepted = await post(api, house, 2, "compute", [(1, "50.00")], cost=latest)
    assert accepted.status_code == 200, accepted.text
    assert cost_lines(accepted.json()) == [Decimal("50.00")]


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
async def test_a_cost_version_moved_to_a_different_year_still_counts_the_earlier_charge(client_a_admin, period_data_cleanup, key):
    api = client_a_admin
    house = await flats(api, 100, tenants=(1,), cost_more={"tenant_distribution_key": key})
    assert (await post(api, house, 1, "finalize", [(0, "80.00")], key)).status_code == 200
    corrected = await correct_cost(api, house["cost"], invoice_date="2026-12-31",
                                   service_period_from="2026-01-01", service_period_to="2026-12-31")
    following = await statement_for(api, house["home"], house["rows"][0]["lease"], "2026-01-01", "2026-12-31")
    next_year = {**house, "rows": [{"run": following}]}
    # The old and new manual service periods each cover a full year: 80,00 plus 20,01 would charge 100,01.
    refused = await post(api, next_year, 1, "finalize", [(0, "20.01")], key, corrected)
    assert refused.status_code == 422, refused.text
    assert totals(refused) == (Decimal("80.00"), Decimal("20.01"), Decimal("100.01"), Decimal("100.00"))
    accepted = await post(api, next_year, 1, "finalize", [(0, "20.00")], key, corrected)
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("20.00")], accepted.text


@pytest.mark.parametrize("direct_key", sorted(DIRECT_KEYS))
@pytest.mark.parametrize("weighted_first", [True, False])
async def test_weighted_and_direct_versions_share_the_cap(client_a_admin, period_data_cleanup, direct_key, weighted_first):
    api = client_a_admin
    weighted_key = "WOHNFLAECHE"
    first_key, second_key = (weighted_key, direct_key) if weighted_first else (direct_key, weighted_key)
    house = await flats(api, 100, cost_more={"tenant_distribution_key": first_key})
    first = await api.post(f"/api/settlements/{house['rows'][0]['run']['id']}/finalize", json=(
        {} if weighted_first else amounts_body(house, [(0, "80.00")], direct_key)))
    assert first.status_code == 200, first.text
    frozen = await run_of(api, house, 1)

    latest = await correct_cost(api, house["cost"], tenant_distribution_key=second_key)
    second = house["rows"][1]["run"]
    await attest_statement(api, second)
    refused = await api.post(f"/api/settlements/{second['id']}/finalize", json=(
        amounts_body(house, [(1, "80.00")], direct_key, latest) if weighted_first else {}))
    assert refused.status_code == 422, refused.text
    previous, current = ("50.00", "80.00") if weighted_first else ("80.00", "50.00")
    assert totals(refused) == tuple(map(Decimal, (previous, current, "130.00", "100.00")))
    assert await run_of(api, house, 1) == frozen
    if weighted_first:
        accepted = await post(api, house, 2, "finalize", [(1, "50.00")], direct_key, latest)
        assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("50.00")], accepted.text


@pytest.mark.parametrize("direct_key", sorted(DIRECT_KEYS))
@pytest.mark.parametrize(("previous", "expected_status"), [("30.01", 422), ("30.00", 200), ("29.99", 200)])
async def test_a_weighted_successor_keeps_the_explicit_tenant_cap(
        client_a_admin, period_data_cleanup, direct_key, previous, expected_status):
    # The tenant share of 60,00 is the pool of the weighted successor too (#1367): two equal flats bear 30,00 each,
    # so a previous direct charge of 30,01 passes the cap of 60,00 by a cent and 30,00 reaches it exactly.
    api = client_a_admin
    house = await flats(api, 100, cost_more={"tenant_distribution_key": direct_key,
        "tenant_apportionable": "UMLAGEFAEHIG_EXTERN_PRUEFEN", "apportionable_tenant_amount": "60.00"})
    first = await post(api, house, 1, "finalize", [(0, previous)], direct_key)
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal(previous)], first.text
    frozen = await run_of(api, house, 1)

    await correct_cost(api, house["cost"], tenant_distribution_key="WOHNFLAECHE")
    second = house["rows"][1]["run"]
    await attest_statement(api, second)
    result = await api.post(f"/api/settlements/{second['id']}/finalize", json={})
    assert result.status_code == expected_status, result.text
    if expected_status == 422:
        assert totals(result) == tuple(map(Decimal, ("30.01", "30.00", "60.01", "60.00")))
        assert (await run_of(api, house, 2))["status"] == "draft"
    else:
        assert cost_lines(result.json()) == [Decimal("30.00")]
    assert await run_of(api, house, 1) == frozen


async def test_identical_periods_of_independent_manual_statements_are_both_charged(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, tenants=(1,))
    first = await post(api, house, 1, "finalize", [(0, "80.00")])
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal("80.00")], first.text
    repeat = await statement_for(api, house["home"], house["rows"][0]["lease"])
    separate = {**house, "rows": [{"run": repeat}]}
    refused = await post(api, separate, 1, "finalize", [(0, "80.00")])
    assert refused.status_code == 422, refused.text
    assert totals(refused) == tuple(map(Decimal, ("80.00", "80.00", "160.00", "100.00")))
    assert (await run_of(api, house, 1))["superseded_by_id"] is None


async def test_unchanged_unit_amount_after_cost_reduction_still_checks_the_charged_cents(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, tenants=(2, 1))
    first = await post(api, house, 1, "finalize", [(0, "60.00")])
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal("29.75")], first.text
    third = await post(api, house, 3, "finalize", [(1, "40.00")])
    assert third.status_code == 200 and cost_lines(third.json()) == [Decimal("40.00")], third.text

    latest = await correct_cost(api, house["cost"], gross_amount="80.00")
    await attest_statement(api, house["rows"][1]["run"])
    refused = await post(api, house, 2, "finalize", [(0, "60.00")], cost=latest)
    assert refused.status_code == 422, refused.text
    assert totals(refused) == tuple(map(Decimal, ("69.75", "30.25", "100.00", "80.00")))


async def test_a_cost_reduction_keeps_the_previous_manual_amount_for_the_successor_tenant(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, tenants=(2,))
    first = await post(api, house, 1, "finalize", [(0, "80.00")])
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal("39.67")], first.text
    latest = await correct_cost(api, house["cost"], gross_amount="60.00")
    await attest_statement(api, house["rows"][1]["run"])
    refused = await post(api, house, 2, "finalize", [(0, "60.00")], cost=latest)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "manual_amount_differs_across_statements"
    assert "80,00 €" in detail["message"]


@pytest.mark.parametrize(("key", "replacement_amounts", "cap", "move_period"), [
    pytest.param("MANUELLER_BETRAG", [(1, "0.01")], "40.00", False, id="omitted-unit"),
    pytest.param("EXTERNE_ABRECHNUNG", [(1, "0.01")], "40.00", False, id="empty-facts"),
    pytest.param("EXTERNE_ABRECHNUNG", [(0, "0.00"), (1, "0.01")], "40.00", False, id="zero-cost-line"),
    pytest.param("MANUELLER_BETRAG", [(1, "0.01")], "50.41", False, id="remaining-total-fits"),
    pytest.param("MANUELLER_BETRAG", [], "40.00", True, id="moved-cost"),
])
async def test_removing_a_charge_checks_the_remaining_total_when_the_correction_finalizes(
    client_a_admin, period_data_cleanup, key, replacement_amounts, cap, move_period,
):
    api = client_a_admin
    manual = key == "MANUELLER_BETRAG"
    house = await flats(api, 100, tenants=(2, 1) if manual else (1, 1), cost_more={"tenant_distribution_key": key})
    for tenant, amount in ((1, "49.58"), (2, "50.41")):
        amounts = [(0, "99.99"), (1, "0.01")] if manual else [(tenant - 1, amount)]
        original = await post(api, house, tenant, "finalize", amounts, key)
        assert original.status_code == 200 and cost_lines(original.json()) == [Decimal(amount)], original.text

    period = ({"invoice_date": "2026-12-31", "service_period_from": "2026-01-01",
               "service_period_to": "2026-12-31"} if move_period else {})
    latest = await correct_cost(api, house["cost"], gross_amount=cap, **period)
    original_id = house["rows"][0]["run"]["id"]
    replacement = await create(api, f"/api/settlements/{original_id}/correction", {})
    await attest_statement(api, replacement)
    corrected = {**house, "rows": [{"run": replacement}]}
    originals = [await run_of(api, house, tenant) for tenant in (1, 2)]
    computed = await post(api, corrected, 1, "compute", replacement_amounts, key, latest)
    expected_lines = [Decimal(0)] if (0, "0.00") in replacement_amounts else []
    assert computed.status_code == 200 and cost_lines(computed.json()) == expected_lines, computed.text

    final = await post(api, corrected, 1, "finalize", replacement_amounts, key, latest)
    if cap == "40.00":
        assert final.status_code == 422, final.text
        assert totals(final) == tuple(map(Decimal, ("50.41", "0.00", "50.41", "40.00")))
        assert (await run_of(api, corrected, 1))["status"] == "draft"
    else:
        assert final.status_code == 200 and cost_lines(final.json()) == [], final.text
        assert (await run_of(api, corrected, 1))["status"] == "finalized"
    assert [await run_of(api, house, tenant) for tenant in (1, 2)] == originals


@pytest.mark.parametrize("standing_sibling", [True, False], ids=["retained-charge", "no-remaining-charge"])
async def test_replacing_a_charge_after_the_non_recoverable_version_moves_out_of_the_period(
    client_a_admin, period_data_cleanup, standing_sibling,
):
    api = client_a_admin
    house = await flats(api, 100, tenants=(2,))
    first = await post(api, house, 1, "finalize", [(0, "100.00")])
    assert first.status_code == 200 and cost_lines(first.json()) == [Decimal("49.59")], first.text
    if standing_sibling:
        second = await post(api, house, 2, "finalize", [(0, "100.00")])
        assert second.status_code == 200 and cost_lines(second.json()) == [Decimal("50.41")], second.text

    weighted = await correct_cost(api, house["cost"], tenant_distribution_key="WOHNFLAECHE")
    latest = await correct_cost(
        api, weighted, tenant_apportionable="NICHT_UMLAGEFAEHIG",
        invoice_date="2026-12-31", service_period_from="2026-01-01", service_period_to="2026-12-31",
    )
    original_id = house["rows"][0]["run"]["id"]
    replacement = await create(api, f"/api/settlements/{original_id}/correction", {})
    await attest_statement(api, replacement)
    endpoint = f"/api/settlements/{replacement['id']}"
    originals = [await run_of(api, house, tenant) for tenant in (1, 2)]
    for action in ("preview", "compute"):
        draft = await api.post(f"{endpoint}/{action}", json={})
        assert draft.status_code == 200 and cost_lines(draft.json()) == [], draft.text

    final = await api.post(f"{endpoint}/finalize", json={})
    if standing_sibling:
        assert final.status_code == 422, final.text
        assert final.json()["detail"]["cost_entry_id"] == latest["id"]
        assert totals(final) == tuple(map(Decimal, ("50.41", "0.00", "50.41", "0.00")))
        assert (await api.get(endpoint)).json()["status"] == "draft"
    else:
        assert final.status_code == 200 and cost_lines(final.json()) == [], final.text
        assert (await api.get(endpoint)).json()["status"] == "finalized"
    assert [await run_of(api, house, tenant) for tenant in (1, 2)] == originals


@pytest.mark.parametrize(("has_zero_line", "has_retained_charge"), [
    pytest.param(True, True, id="retained-charge"),
    pytest.param(True, False, id="no-remaining-charge"),
    pytest.param(False, True, id="unrelated-original"),
])
async def test_finalizing_an_explicit_zero_cost_correction_checks_the_non_recoverable_limit(
    client_a_admin, period_data_cleanup, has_zero_line, has_retained_charge,
):
    api = client_a_admin
    house = await flats(api, 100, cost_more=None if has_zero_line else {"tenant_distribution_key": "WOHNFLAECHE"})
    amounts = [(0, "0.00"), (1, "80.00")] if has_zero_line else []
    original = await post(api, house, 1, "finalize", amounts)
    original_amount = Decimal("0.00") if has_zero_line else Decimal("50.00")
    assert original.status_code == 200 and cost_lines(original.json()) == [original_amount], original.text
    # In the unrelated control the affected cost was introduced after the first statement finalized.
    affected = house["cost"] if has_zero_line else await confirmed_cost(api, house["home"], house["category"], 100)
    if has_retained_charge:
        await attest_statement(api, house["rows"][1]["run"])
        sibling = await post(api, house, 2, "finalize", amounts or [(1, "80.00")], cost=affected)
        assert sibling.status_code == 200, sibling.text
        assert [Decimal(line["amount"]) for line in sibling.json()["lines"] if line["cost_entry_id"] == affected["id"]] == [
            Decimal("80.00")]

    latest = await correct_cost(api, affected, tenant_apportionable="NICHT_UMLAGEFAEHIG")
    replacement = await create(api, f"/api/settlements/{original.json()['id']}/correction", {})
    await attest_statement(api, replacement)
    endpoint = f"/api/settlements/{replacement['id']}"
    originals = [await run_of(api, house, tenant) for tenant in (1, 2)]
    result = await api.post(f"{endpoint}/finalize", json={})
    if has_zero_line and has_retained_charge:
        assert result.status_code == 422, result.text
        assert result.json()["detail"]["cost_entry_id"] == latest["id"]
        assert totals(result) == tuple(map(Decimal, ("80.00", "0.00", "80.00", "0.00")))
        assert (await api.get(endpoint)).json()["status"] == "draft"
    else:
        expected = [] if has_zero_line else [original_amount]
        assert result.status_code == 200 and cost_lines(result.json()) == expected, result.text
        assert (await api.get(endpoint)).json()["status"] == "finalized"
    assert [await run_of(api, house, tenant) for tenant in (1, 2)] == originals


@pytest.mark.parametrize("case", ["retained-charge", "moved-successor", "retained-credit", "no-remaining-charge", "inactive-input"])
async def test_replacing_a_reservation_without_a_cost_line_checks_the_non_recoverable_limit(
    client_a_admin, period_data_cleanup, case,
):
    api = client_a_admin
    house = await flats(api, 100, tenants=(1, 1, 0))
    original_cost = house["cost"]
    cost = original_cost
    original_amounts = [(2, "20.00")]
    if case == "inactive-input":
        cost = await correct_cost(api, cost, tenant_apportionable="NICHT_UMLAGEFAEHIG")
        await attest_statement(api, house["rows"][0]["run"])
        body = amounts_body(house, original_amounts, cost=original_cost)
        body["manual_amounts"].extend(amounts_body(house, original_amounts, cost=cost)["manual_amounts"])
        first = await api.post(f"/api/settlements/{house['rows'][0]['run']['id']}/finalize", json=body)
        cost = await correct_cost(api, cost, tenant_apportionable="UMLAGEFAEHIG")
    else:
        first = await post(api, house, 1, "finalize", original_amounts)
    assert first.status_code == 200 and cost_lines(first.json()) == [], first.text

    if case == "retained-credit":
        cost = await signed_cost_correction(api, cost, -240, tenant_distribution_key="WOHNFLAECHE")
        await attest_statement(api, house["rows"][1]["run"])
        sibling = await api.post(f"/api/settlements/{house['rows'][1]['run']['id']}/finalize", json={})
        assert sibling.status_code == 200 and cost_lines(sibling.json()) == [Decimal("-80.00")], sibling.text
    elif case != "no-remaining-charge":
        await attest_statement(api, house["rows"][1]["run"])
        if case != "inactive-input":
            excessive = await post(api, house, 2, "finalize", [(1, "80.01")], cost=cost)
            assert excessive.status_code == 422, excessive.text
            assert totals(excessive) == tuple(map(Decimal, ("20.00", "80.01", "100.01", "100.00")))
        sibling = await post(api, house, 2, "finalize", [(1, "80.00")], cost=cost)
        assert sibling.status_code == 200 and cost_lines(sibling.json()) == [Decimal("80.00")], sibling.text

    changes = {}
    if case == "moved-successor":
        cost = await correct_cost(api, cost, tenant_distribution_key="WOHNFLAECHE")
        changes = {"invoice_date": "2026-12-31", "service_period_from": "2026-01-01", "service_period_to": "2026-12-31"}
    latest = await correct_cost(api, cost, tenant_apportionable="NICHT_UMLAGEFAEHIG", **changes)
    replacement = await create(api, f"/api/settlements/{first.json()['id']}/correction", {})
    await attest_statement(api, replacement)
    endpoint = f"/api/settlements/{replacement['id']}"
    originals = [await run_of(api, house, tenant) for tenant in (1, 2)]
    result = await api.post(f"{endpoint}/finalize", json={})
    if case in {"no-remaining-charge", "inactive-input"}:
        assert result.status_code == 200 and cost_lines(result.json()) == [], result.text
    else:
        assert result.status_code == 422, result.text
        charge = Decimal("-80.00" if case == "retained-credit" else "80.00")
        assert result.json()["detail"]["cost_entry_id"] == latest["id"]
        assert totals(result) == (charge, Decimal(0), charge, Decimal(0))
        assert (await api.get(endpoint)).json()["status"] == "draft"
    assert [await run_of(api, house, tenant) for tenant in (1, 2)] == originals


async def test_rounding_from_separate_manual_splits_cannot_exceed_the_cost(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 90, tenants=(0,), cost_more={
        "gross_amount": "90.05", "service_period_to": "2025-03-31"})
    # 90 days with 50, 30 and 10 occupied days, using three independently calculated splits.
    for index, (start, end) in enumerate((
            ("2025-01-01", "2025-02-19"), ("2025-02-20", "2025-03-21"), ("2025-03-22", "2025-03-31"))):
        person = await create(api, "/api/persons", {"last_name": f"Rounding-{index}"})
        profile = await create(api, "/api/tenant-profiles", {"person_id": person["id"]})
        lease = await create(api, "/api/leases", {"unit_id": house["units"][0]["id"], "tenant_profile_id": profile["id"],
            "base_rent": "500.00", "advance_payment": "0.00", "valid_from": start, "valid_to": end})
        house["rows"].append({"lease": lease})
    for row in house["rows"]:
        row["run"] = await statement_for(api, house["home"], row["lease"])
    for tenant, amount in ((1, "50.03"), (2, "30.02")):
        answer = await post(api, house, tenant, "finalize", [(0, "90.05")])
        assert answer.status_code == 200 and cost_lines(answer.json()) == [Decimal(amount)], answer.text
    refused = await post(api, house, 3, "finalize", [(0, "90.04")])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "manual_amount_differs_across_statements"
    assert "90,05 €" in refused.json()["detail"]["message"]
    accepted = await post(api, house, 3, "finalize", [(0, "90.05")])
    assert accepted.status_code == 200 and cost_lines(accepted.json()) == [Decimal("10.00")], accepted.text


async def test_an_unknown_unit_cannot_redistribute_its_manual_amount_to_a_tenant(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100)
    unknown = {"cost_entry_id": house["cost"]["id"], "unit_id": str(uuid.uuid4()), "amount": "80.00"}
    for index, row in enumerate(house["rows"]):
        body = amounts_body(house, [(index, "10.00")])
        body["manual_amounts"].append(unknown)
        refused = await api.post(f"/api/settlements/{row['run']['id']}/finalize", json=body)
        assert refused.status_code == 422, refused.text
        assert "enthalten eine Einheit, die nicht zur Abrechnung gehört" in refused.json()["detail"]
        assert unknown["unit_id"] not in refused.json()["detail"]
        assert cost_lines(await run_of(api, house, index + 1)) == []


async def test_the_statements_of_another_property_and_another_organization_never_count(client_a_admin, client_b_admin, period_data_cleanup):
    """Both carry 80,00 for flat 2 of the cost of the first house; neither is a statement of that cost's property."""
    house = await flats(client_a_admin, 100)
    own_foreign = {"cost_entry_id": house["cost"]["id"], "unit_id": house["units"][1]["id"], "amount": "80.00"}
    other_house = await flats(client_a_admin, 100, name="Zweites Direktbetragshaus")
    other_org = await flats(client_b_admin, 100, name="Fremdes Direktbetragshaus")
    for api, foreign_house in ((client_a_admin, other_house), (client_b_admin, other_org)):
        body = amounts_body(foreign_house, [(0, "80.00")])
        body["manual_amounts"].append(own_foreign)
        answer = await api.post(f"/api/settlements/{foreign_house['rows'][0]['run']['id']}/compute", json=body)
        assert answer.status_code == 200, answer.text
        saved = (await api.get(f"/api/settlements/{foreign_house['rows'][0]['run']['id']}")).json()["extra_inputs"]
        assert own_foreign in saved["manual_amounts"]                        # the foreign amounts are stored, and must be ignored
    # Were the foreign 80,00 for flat 2 counted, 80,00 for flat 1 would make 160,00; they are not, so 80,00 + 20,00 = 100,00.
    assert (await post(client_a_admin, house, 1, "compute", [(0, "80.00")])).status_code == 200
    assert (await post(client_a_admin, house, 2, "compute", [(1, "20.00")])).status_code == 200


async def test_the_amount_read_stays_in_the_selected_scope_of_the_same_property(migrator_session, scope_seed):
    session = migrator_session
    ids = await overlap_fixture(session, scope_seed)
    sibling = await add_run(session, ids, "2025-01-01", "2025-12-31")
    visible = await add_run(session, ids, "2025-01-01", "2025-12-31", scope="second_scope", lease="other_lease")
    await session.execute(text("""UPDATE settlement_run
        SET snapshot_payload = '{"extra_inputs":{"manual_amounts":[{"amount":"80.00"}]}}'::jsonb
        WHERE id IN (:sibling, :visible)"""), {"sibling": sibling, "visible": visible})
    # The administrator can read either scope. A computation selects exactly one of them.
    await actor(session, ids, "actor")
    await session.execute(text("SELECT set_config('app.current_scope_id', :scope, true)"), {"scope": str(ids["second_scope"])})
    try:
        amounts = await SettlementRunRepository(session, ids["org"]).standing_direct_amounts(
            ids["property"], uuid.uuid4(), date(2025, 1, 1), date(2025, 12, 31))
        assert [row.statement_id for row in amounts] == [visible]
    finally:
        await session.execute(text("RESET ROLE"))


async def test_eleven_flats_of_ten_euros_on_a_cost_of_one_hundred_are_refused_at_the_eleventh(client_a_admin, period_data_cleanup):
    house = await flats(client_a_admin, 100, tenants=(1,) * 11)
    for tenant in range(1, 11):
        answer = await post(client_a_admin, house, tenant, "compute", [(tenant - 1, "10.00")])
        assert answer.status_code == 200, answer.text
    refused = await post(client_a_admin, house, 11, "compute", [(10, "10.00")])
    assert totals(refused) == (Decimal("100.00"), Decimal("10.00"), Decimal("110.00"), Decimal("100.00"))


@pytest.mark.parametrize("attempt", range(3))     # the order in which the two requests reach the lock is not fixed
async def test_two_finalizations_at_once_cannot_both_pass_the_cost(client_a_admin, period_data_cleanup, attempt):
    """Neither statement was calculated before, so each passes alone; the financial-input lock lets the second one read
    what the first one committed."""
    house = await flats(client_a_admin, 100)
    first, second = await asyncio.gather(post(client_a_admin, house, 1, "finalize", [(0, "80.00")]),
                                         post(client_a_admin, house, 2, "finalize", [(1, "80.00")]))
    assert sorted((first.status_code, second.status_code)) == [200, 422], (first.text, second.text)
    refused = first if first.status_code == 422 else second
    assert totals(refused) == (Decimal("80.00"), Decimal("80.00"), Decimal("160.00"), Decimal("100.00"))
    states = sorted([(await run_of(client_a_admin, house, 1))["status"], (await run_of(client_a_admin, house, 2))["status"]])
    assert states == ["draft", "finalized"]


async def signed_cost_correction(api, cost, amount, **changes):
    if amount >= 0:
        return await correct_cost(api, cost, gross_amount=f"{amount}.00", **changes)

    # Signed gross amounts are supported by reviewed invoice intake. The manual cost API accepts only
    # nonnegative amounts, so seed the signed value before the ordinary API confirms and freezes it.
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    draft = await create(api, f"/api/cost-entries/{cost['id']}/correction", changes)
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE cost_entry SET gross_amount = %s WHERE id = %s AND status = 'needs_review'",
                       (amount, draft["id"]))
        assert cursor.rowcount == 1
    confirmed = await api.post(f"/api/cost-entries/{draft['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


@pytest.mark.parametrize("sign", [1, -1], ids=["charges", "credits"])
async def test_a_removable_draft_cannot_offset_standing_amounts(client_a_admin, period_data_cleanup, sign):
    api = client_a_admin
    weighted, direct = "WOHNFLAECHE", "EXTERNE_ABRECHNUNG"
    house = await flats(api, 300, tenants=(1, 1, 1), cost_more={"tenant_distribution_key": weighted})
    initial = await signed_cost_correction(api, house["cost"], -300) if sign > 0 else house["cost"]
    first, second, third = [f"/api/settlements/{row['run']['id']}" for row in house["rows"]]

    await attest_statement(api, house["rows"][0]["run"])
    draft = await api.post(f"{first}/compute", json={})
    assert draft.status_code == 200 and cost_lines(draft.json()) == [Decimal(-100 * sign)], draft.text

    direct_version = await correct_cost(api, initial, tenant_distribution_key=direct)
    weighted_version = await signed_cost_correction(api, direct_version, 300 * sign, tenant_distribution_key=weighted)
    await attest_statement(api, house["rows"][1]["run"])
    booked = await api.post(f"{second}/finalize", json={})
    assert booked.status_code == 200 and cost_lines(booked.json()) == [Decimal(100 * sign)], booked.text

    latest = await signed_cost_correction(api, weighted_version, 120 * sign)
    await attest_statement(api, house["rows"][2]["run"])
    frozen = await run_of(api, house, 2)
    with_draft = await api.post(f"{third}/finalize", json={})
    removed = await api.delete(first)
    assert removed.status_code == 204, removed.text
    without_draft = await api.post(f"{third}/finalize", json={})

    # Three equal flats on 120.00 allocate 40.00 each. A deletable draft cannot offset a committed
    # 100.00 from another flat to make the effective 140.00 fit.
    for refused in (with_draft, without_draft):
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["cost_entry_id"] == latest["id"]
        assert totals(refused) == tuple(Decimal(amount * sign) for amount in (100, 40, 140, 120))
    assert await run_of(api, house, 2) == frozen
    assert (await run_of(api, house, 3))["status"] == "draft"


async def test_a_draft_that_was_only_created_states_nothing_and_a_draft_with_saved_amounts_counts_until_it_is_gone(
        client_a_admin, period_data_cleanup):
    """Changing the advance payments of a calculated draft deletes its lines but keeps the amounts it was calculated
    with, for the next calculation; they still count. A statement that was created and never calculated states none."""
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    assert not (await run_of(api, house, 2))["extra_inputs"].get("manual_amounts")
    assert (await post(api, house, 1, "compute", [(0, "80.00")])).status_code == 200
    changed = await api.patch(f"/api/settlements/{house['rows'][0]['run']['id']}/advance-payments",
                              json={"advance_payments_total": "10.00"})
    assert changed.status_code == 200, changed.text
    first = await run_of(api, house, 1)
    assert (first["total_cost"], first["lines"]) == (None, []) and first["extra_inputs"]["manual_amounts"][0]["amount"] == "80.00"
    assert totals(await post(api, house, 2, "compute", [(1, "80.00")]))[:3] == (
        Decimal("80.00"), Decimal("80.00"), Decimal("160.00"))
    assert (await api.delete(f"/api/settlements/{house['rows'][0]['run']['id']}")).status_code in (200, 204)
    assert (await post(api, house, 2, "compute", [(1, "80.00")])).status_code == 200


GROUP = "/api/settlements/correction-group"


async def group_case(api, tenants=(2,), originals=("100.00", "100.00"), replacements=("80.00", "80.00"),
                     reduction="80.00", nonrecoverable=False, sign=1, key="MANUELLER_BETRAG"):
    house = await flats(api, 100, tenants=tenants, cost_more={"tenant_distribution_key": key})
    if sign < 0:
        house["cost"] = await signed_cost_correction(api, house["cost"], -100, tenant_distribution_key="WOHNFLAECHE")
        for row in house["rows"]:
            await attest_statement(api, row["run"])
    for index, (row, amount) in enumerate(zip(house["rows"], originals), 1):
        answer = await post(api, house, index, "finalize", [(row["flat"], amount)] if amount else [], key=key)
        assert answer.status_code == 200, answer.text
    if nonrecoverable:
        latest = await correct_cost(api, house["cost"], tenant_apportionable="NICHT_UMLAGEFAEHIG")
    else:
        latest = await signed_cost_correction(api, house["cost"], int(Decimal(reduction)))
    members = []
    for row, amount in zip(house["rows"], replacements):
        draft = await create(api, f"/api/settlements/{row['run']['id']}/correction", {})
        await attest_statement(api, draft)
        members.append({"run_id": draft["id"], **amounts_body(house, [(row["flat"], amount)] if amount else [], key=key, cost=latest)})
    return house, members


async def group_runs(api, members):
    return [(await api.get(f"/api/settlements/{member['run_id']}")).json() for member in members]


async def group_preview(api, members):
    return await api.post(f"{GROUP}/preview", json={"members": members})


async def group_finalize(api, members, digest):
    return await api.post(f"{GROUP}/finalize", json={"members": members, "preview_digest": digest})


async def assert_finalization_counts(runs):
    from tests.test_scope_payment_reconciliation import read_value

    # Read through a new connection after the request transaction has finished.
    for run in runs:
        params = {"id": uuid.UUID(run["id"])}
        expected = int(run["status"] == "finalized")
        assert await read_value(
            "SELECT count(*) FROM audit_event WHERE entity_id=:id AND action='settlement.finalized'", params
        ) == expected
        assert await read_value(
            "SELECT count(*) FROM financial_computation_receipt WHERE settlement_run_id=:id AND operation='finalize'",
            params,
        ) == expected


async def test_two_tenants_of_a_flat_are_corrected_together_after_a_cost_reduction_in_one_group(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house, members = await group_case(api)
    originals = [await run_of(api, house, i) for i in (1, 2)]
    drafts = await group_runs(api, members)
    assert [cost_lines(run) for run in originals] == [[Decimal("49.59")], [Decimal("50.41")]]
    for member in members:
        for action in ("compute", "preview", "finalize"):
            refused = await api.post(f"/api/settlements/{member['run_id']}/{action}",
                                     json={"manual_amounts": member["manual_amounts"]})
            assert refused.status_code == 422, refused.text
            detail = refused.json()["detail"]
            assert detail["code"] == "manual_amount_differs_across_statements"
            assert "100,00 €" in detail["message"]
            assert "Erstellen oder öffnen Sie auch die Korrekturabrechnung" in detail["message"]
            assert "„Korrekturen gemeinsam finalisieren“" in detail["message"]
            assert "Bitte verwenden Sie denselben Betrag." not in detail["message"]
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    assert re.fullmatch(r"[a-f0-9]{64}", preview.json()["preview_digest"])
    assert {m["run_id"]: Decimal(m["total_cost"]) for m in preview.json()["members"]} == {
        members[0]["run_id"]: Decimal("39.67"), members[1]["run_id"]: Decimal("40.33")}
    assert await group_runs(api, members) == drafts
    from tests.test_scope_payment_reconciliation import read_value
    from app.engine.canonical import canonical_json, sha256_hex
    from app.services.render_names import DISPLAY_NAMES_KEY

    for member in members:
        params = {"id": uuid.UUID(member["run_id"])}
        assert await read_value("SELECT snapshot_payload FROM settlement_run WHERE id=:id", params) is None
        assert await read_value("SELECT count(*) FROM financial_computation_receipt WHERE settlement_run_id=:id", params) == 0
        assert await read_value("SELECT count(*) FROM audit_event WHERE entity_id=:id AND action='settlement.finalized'", params) == 0
    finalized = await group_finalize(api, members[::-1], preview.json()["preview_digest"])
    assert finalized.status_code == 200, finalized.text
    replacements = await group_runs(api, members)
    assert [run["status"] for run in replacements] == ["finalized", "finalized"]
    assert [cost_lines(run) for run in replacements] == [[Decimal("39.67")], [Decimal("40.33")]]
    await assert_finalization_counts(replacements)
    assert all(run["snapshot_sha256"] for run in replacements)
    for replacement in replacements:
        params = {"id": uuid.UUID(replacement["id"]), "org": uuid.UUID(replacement["organization_id"])}
        snapshot = await read_value("SELECT snapshot_payload FROM settlement_run WHERE id=:id", params)
        assert DISPLAY_NAMES_KEY in snapshot
        assert sha256_hex(canonical_json(snapshot)) == replacement["snapshot_sha256"]
        audit = await read_value("SELECT payload_diff FROM audit_event WHERE entity_id=:id AND action='settlement.finalized'", params)
        assert audit["correction_group"] == sorted(member["run_id"] for member in members)
        assert audit["preview_digest"] == preview.json()["preview_digest"]
        assert await read_value("SELECT count(*) FROM financial_computation_receipt WHERE settlement_run_id=:id", params) == 1
        receipt = await read_value("SELECT state FROM financial_computation_receipt WHERE settlement_run_id=:id", params)
        assert receipt == await read_value("SELECT financial_computation_state(:org,'settlement_run',:id)", params)
    assert [await run_of(api, house, i) for i in (1, 2)] == originals
    assert [run["superseded_by_id"] for run in originals] == [m["run_id"] for m in members]


async def test_group_rejects_a_stale_preview_and_keeps_both_drafts(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house, members = await group_case(api)
    originals = [await run_of(api, house, i) for i in (1, 2)]
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    changed = await api.patch(f"/api/settlements/{members[1]['run_id']}/advance-payments",
                              json={"advance_payments_total": "10.00"})
    assert changed.status_code == 200, changed.text
    await attest_fixture(api, "settlement", members[1]["run_id"], {"advance_payments_total": "10.00",
        "advance_payments_source": "MANUAL", "heating_advance_payments_total": "0.00",
        "heating_advance_payments_source": "MANUAL"})
    drafts = await group_runs(api, members)
    refused = await group_finalize(api, members, preview.json()["preview_digest"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "correction_group_stale"
    assert [await run_of(api, house, i) for i in (1, 2)] == originals
    assert await group_runs(api, members) == drafts


@pytest.mark.parametrize("case", ["excess", "different", "subcent", "missing-sibling", "zero-limit"])
async def test_group_keeps_the_direct_amount_guards(client_a_admin, period_data_cleanup, case):
    api = client_a_admin
    if case == "excess":
        _, members = await group_case(api, tenants=(1, 1), originals=("60.00", "40.00"),
                                      replacements=("60.00", "40.00"))
    elif case in {"missing-sibling", "zero-limit"}:
        _, members = await group_case(api, tenants=(2, 1), originals=("80.00", "80.00", "20.00"),
            replacements=("60.00", "60.00", "20.00") if case == "missing-sibling" else (None, None, None),
            nonrecoverable=case == "zero-limit")
        members.pop(1)
    elif case == "different":
        # Both inputs must fit the individual cap to reach the equality check.
        _, members = await group_case(api, reduction="90.00", replacements=("80.00", "90.00"))
    else:
        _, members = await group_case(api, replacements=("80.00", "80.001"))
    drafts = await group_runs(api, members)
    refused = await group_preview(api, members)
    assert refused.status_code == 422, refused.text
    if case == "excess":
        detail = refused.json()["detail"]
        assert (detail["code"], detail["direct_total"], detail["cost_total"]) == (CODE, "100.00", "80.00")
    if case == "different":
        assert refused.json()["detail"]["code"] == "manual_amount_differs_across_statements"
    if case == "zero-limit":
        assert refused.json()["detail"]["code"] == CODE
        assert Decimal(refused.json()["detail"]["cost_total"]) == 0
    if case != "subcent":
        assert refused.json()["detail"]["settlement_run_id"] in {m["run_id"] for m in members}
    assert await group_runs(api, members) == drafts


async def test_two_group_finalizations_cannot_both_win(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api)
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    responses = await asyncio.gather(*(group_finalize(api, members, preview.json()["preview_digest"]) for _ in range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409], [r.text for r in responses]
    runs = await group_runs(api, members)
    assert [run["status"] for run in runs] == ["finalized", "finalized"]
    await assert_finalization_counts(runs)


async def test_failed_second_finalization_rolls_back_both_members(client_a_admin, period_data_cleanup, monkeypatch):
    from app.repositories.audit_repo import AuditRepository

    api = client_a_admin
    house, members = await group_case(api)
    originals = [await run_of(api, house, i) for i in (1, 2)]
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    drafts = await group_runs(api, members)
    real_create = AuditRepository.create
    count = 0

    async def fail_second(self, event):
        from fastapi import HTTPException
        nonlocal count
        if event.action == "settlement.finalized":
            count += 1
            if count == 2:
                raise HTTPException(422, "Test write failure")
        return await real_create(self, event)

    monkeypatch.setattr(AuditRepository, "create", fail_second)
    response = await group_finalize(api, members, preview.json()["preview_digest"])
    assert response.status_code == 422, response.text
    assert count == 2
    assert await group_runs(api, members) == drafts
    await assert_finalization_counts(drafts)
    assert [await run_of(api, house, i) for i in (1, 2)] == originals


async def test_group_requires_distinct_corrections_of_the_same_property(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house, members = await group_case(api)
    for invalid in [members[:1], [members[0]] * 2, members * 6]:
        assert (await group_preview(api, invalid)).status_code == 422
    _, other = await group_case(api)
    mixed = await group_preview(api, [members[0], other[0]])
    assert mixed.status_code == 422, mixed.text
    assert mixed.json()["detail"]["code"] == "correction_group_mixed"
    original = await group_preview(api, [members[0], {"run_id": house["rows"][0]["run"]["id"]}])
    assert original.status_code == 409, original.text


async def test_two_flat_corrections_with_valid_total_replace_both_originals(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api, tenants=(1, 1), originals=("60.00", "40.00"), replacements=("50.00", "30.00"))
    for member in members:
        refused = await api.post(f"/api/settlements/{member['run_id']}/finalize",
                                 json={"manual_amounts": member["manual_amounts"]})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == CODE
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    result = await group_finalize(api, members, preview.json()["preview_digest"])
    assert result.status_code == 200, result.text
    assert [cost_lines(run) for run in await group_runs(api, members)] == [[Decimal(50)], [Decimal(30)]]


@pytest.mark.parametrize("case", ["credit", "zero-limit"])
async def test_linked_corrections_can_reduce_a_credit_or_remove_a_non_recoverable_charge(
    client_a_admin, period_data_cleanup, case,
):
    api = client_a_admin
    if case == "credit":
        _, members = await group_case(api, sign=-1, originals=(None, None),
                                      replacements=(None, None), reduction="-80.00")
        expected = [Decimal("-39.67"), Decimal("-40.33")]
    else:
        _, members = await group_case(api, nonrecoverable=True, replacements=(None, None))
        expected = [Decimal(0), Decimal(0)]
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    result = await group_finalize(api, members, preview.json()["preview_digest"])
    assert result.status_code == 200, result.text
    runs = await group_runs(api, members)
    assert [Decimal(run["total_cost"]) for run in runs] == expected
    if case == "zero-limit":
        assert all(not cost_lines(run) for run in runs)


async def test_a_preview_digest_does_not_authorize_another_group(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api, tenants=(1, 1, 1), originals=("40.00", "30.00", "30.00"),
                                  replacements=("20.00", "30.00", "30.00"))
    preview = await group_preview(api, members[:2])
    assert preview.status_code == 200, preview.text
    refused = await group_finalize(api, [members[0], members[2]], preview.json()["preview_digest"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "correction_group_stale"
    assert [run["status"] for run in await group_runs(api, members)] == ["draft"] * 3


async def test_group_and_single_finalizations_cannot_both_win(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api, tenants=(1, 1), originals=("60.00", "40.00"), replacements=("60.00", "20.00"))
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    group, single = await asyncio.gather(
        group_finalize(api, members, preview.json()["preview_digest"]),
        api.post(f"/api/settlements/{members[1]['run_id']}/finalize",
                 json={"manual_amounts": members[1]["manual_amounts"]}),
    )
    assert sorted((group.status_code, single.status_code)) == [200, 409], (group.text, single.text)
    runs = await group_runs(api, members)
    await assert_finalization_counts(runs)
    states = [run["status"] for run in runs]
    assert states == (["finalized", "finalized"] if group.status_code == 200 else ["draft", "finalized"])


async def test_unrelated_corrections_in_the_same_property_and_first_drafts_are_refused(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house = await flats(api, 100, cost_more={"tenant_distribution_key": "WOHNFLAECHE"})
    first = await group_preview(api, [{"run_id": row["run"]["id"]} for row in house["rows"]])
    assert first.status_code == 422, first.text
    assert first.json()["detail"]["code"] == "correction_group_not_correction"
    members = []
    for row in house["rows"]:
        finalized = await api.post(f"/api/settlements/{row['run']['id']}/finalize")
        assert finalized.status_code == 200, finalized.text
        replacement = await create(api, f"/api/settlements/{row['run']['id']}/correction", {})
        await attest_statement(api, replacement)
        members.append({"run_id": replacement["id"]})
    refused = await group_preview(api, members)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "correction_group_unlinked"
    assert refused.json()["detail"]["settlement_run_id"] in {m["run_id"] for m in members}


async def test_foreign_members_look_unknown_in_either_request_position(
    client_a_admin, client_b_admin, period_data_cleanup,
):
    api = client_a_admin
    _, own = await group_case(api)
    _, foreign = await group_case(client_b_admin)
    missing = [{"run_id": str(uuid.uuid4())} for _ in foreign]
    for action, extra in (("preview", {}), ("finalize", {"preview_digest": "0" * 64})):
        for reverse in (False, True):
            foreign_members = [own[0], foreign[0]]
            missing_members = [own[0], missing[0]]
            if reverse:
                foreign_members.reverse()
                missing_members.reverse()
            absent = await api.post(f"{GROUP}/{action}", json={"members": foreign_members, **extra})
            unknown = await api.post(f"{GROUP}/{action}", json={"members": missing_members, **extra})
            assert absent.status_code == unknown.status_code == 404
            assert absent.json() == unknown.json()
    assert [run["status"] for run in await group_runs(api, own)] == ["draft", "draft"]
    assert [run["status"] for run in await group_runs(client_b_admin, foreign)] == ["draft", "draft"]


async def test_group_rejects_different_accounting_scopes_in_one_property(migrator_session, scope_seed, worker_tenant):
    from tests.test_scope_grants import bind

    api, _ = worker_tenant
    ids = await overlap_fixture(migrator_session, scope_seed)
    await bind(migrator_session, ids, scope=ids["first_scope"])
    first = await add_run(migrator_session, ids, "2025-01-01", "2025-12-31", scope="first_scope")
    second = await add_run(migrator_session, ids, "2025-01-01", "2025-12-31", scope="second_scope", lease="other_lease")
    await add_run(migrator_session, ids, "2025-01-01", "2025-12-31", scope="first_scope", status="finalized", successor=first)
    await add_run(migrator_session, ids, "2025-01-01", "2025-12-31", scope="second_scope", lease="other_lease",
                  status="finalized", successor=second)
    await migrator_session.commit()
    members = [{"run_id": str(first)}, {"run_id": str(second)}]
    refused = await group_preview(api, members)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "correction_group_mixed"
    assert [run["status"] for run in await group_runs(api, members)] == ["draft", "draft"]


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
@pytest.mark.parametrize("other_unit_only", [False, True])
async def test_group_refuses_missing_billable_direct_amounts(client_a_admin, period_data_cleanup, key, other_unit_only):
    api = client_a_admin
    house, members = await group_case(api, tenants=(1, 1), originals=("60.00", "40.00"),
                                      replacements=("60.00", "20.00"), key=key)
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    field = "manual_amounts" if key == "MANUELLER_BETRAG" else "external_amounts"
    cost_id = members[0][field][0]["cost_entry_id"]
    members[0][field] = members[1][field] if other_unit_only else []
    drafts = await group_runs(api, members)
    for refused in (await group_preview(api, members), await group_finalize(api, members, preview.json()["preview_digest"])):
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "correction_group_direct_amount_required"
        assert detail["cost_entry_id"] == cost_id
        assert detail["settlement_run_id"] == members[0]["run_id"]
    assert await group_runs(api, members) == drafts
    await assert_finalization_counts(drafts)


async def test_group_refuses_a_blank_manual_amount_after_a_tenant_change(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api)
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    members[0]["manual_amounts"] = []
    drafts = await group_runs(api, members)
    for refused in (await group_preview(api, members), await group_finalize(api, members, preview.json()["preview_digest"])):
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "correction_group_direct_amount_required"
        assert refused.json()["detail"]["settlement_run_id"] == members[0]["run_id"]
    assert await group_runs(api, members) == drafts


async def test_group_requires_external_amount_for_the_second_tenants_window(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api, key="EXTERNE_ABRECHNUNG",
                                  originals=("50.00", "50.00"), replacements=("40.00", "40.00"))
    first, second = [member["external_amounts"][0] for member in members]
    first.update(period_from="2025-01-01", period_to="2025-06-30")
    second.update(period_from="2025-07-01", period_to="2025-12-31")
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    assert {m["run_id"]: Decimal(m["total_cost"]) for m in preview.json()["members"]} == {
        member["run_id"]: Decimal("40.00") for member in members}
    drafts = await group_runs(api, members)
    second.update(period_from="2025-01-01", period_to="2025-06-30")
    for refused in (await group_preview(api, members), await group_finalize(api, members, preview.json()["preview_digest"])):
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "correction_group_direct_amount_required"
        assert detail["settlement_run_id"] == members[1]["run_id"]
        assert detail["cost_entry_id"] == second["cost_entry_id"]
    assert await group_runs(api, members) == drafts
    second.update(period_from="2025-07-01", period_to="2025-12-31")
    finalized = await group_finalize(api, members, preview.json()["preview_digest"])
    assert finalized.status_code == 200, finalized.text
    assert [cost_lines(run) for run in await group_runs(api, members)] == [[Decimal("40.00")], [Decimal("40.00")]]


async def test_group_compares_an_explicit_zero_manual_amount(client_a_admin, period_data_cleanup):
    api = client_a_admin
    house, members = await group_case(api, tenants=(2, 0), replacements=("0.00", "80.00"))
    # The vacancy allocation supplies positive weights, but the zero on the tenants' flat must still be compared.
    members[0]["manual_amounts"].append({**members[0]["manual_amounts"][0],
                                         "unit_id": house["units"][1]["id"], "amount": "0.01"})
    preview = await group_preview(api, members)
    assert preview.status_code == 422, preview.text
    assert preview.json()["detail"]["code"] == "manual_amount_differs_across_statements"


async def test_group_preserves_saved_manual_amounts_for_other_units(client_a_admin, period_data_cleanup):
    api = client_a_admin
    _, members = await group_case(api, tenants=(1, 1), originals=("60.00", "40.00"),
                                  replacements=("60.00", "40.00"), reduction="100.00")
    hidden = members[0]["manual_amounts"][0]
    own = members[1]["manual_amounts"][0]
    saved = await api.post(f"/api/settlements/{members[1]['run_id']}/compute",
                           json={"manual_amounts": [hidden, own]})
    assert saved.status_code == 200, saved.text
    members[1]["manual_amounts"] = [{**own, "amount": "30.00"}]
    preview = await group_preview(api, members)
    assert preview.status_code == 200, preview.text
    result = await group_finalize(api, members, preview.json()["preview_digest"])
    assert result.status_code == 200, result.text
    first, second = await group_runs(api, members)
    assert [Decimal(run["total_cost"]) for run in (first, second)] == [Decimal(60), Decimal(30)]
    amounts = second["extra_inputs"]["manual_amounts"]
    assert {amount["unit_id"]: Decimal(amount["amount"]) for amount in amounts} == {
        hidden["unit_id"]: Decimal(60), own["unit_id"]: Decimal(30)}
