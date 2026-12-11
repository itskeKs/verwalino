"""The per-unit direct amounts of one cost in all standing tenant statements, through the real API (#1357).

The rule itself is proven by hand figures in tests/engine/test_direct_amounts_across_statements.py; here the service reads
the amounts that the other statements store (`extra_inputs`) and the statements that stand: a finalized one unless its
correction replaces it, a draft that was calculated, never the statement itself or the one it corrects, never another
property or organization, and the correction chain of a cost whose item was corrected after the other statement.
Every figure is written down: a cost of 100,00 EUR, two flats of 50 m², one tenant each for the whole of 2025.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.engine.types import DIRECT_KEYS
from tests.direct_amounts_support import amounts_body, attest_statement, flats
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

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


async def test_a_correction_replaces_its_original_and_never_counts_with_it(client_a_admin, period_data_cleanup):
    house = await flats(client_a_admin, 100)
    api = client_a_admin
    assert (await post(api, house, 1, "finalize", [(0, "80.00")])).status_code == 200
    assert (await post(api, house, 2, "compute", [(1, "20.00")])).status_code == 200
    created = await api.post(f"/api/settlements/{house['rows'][0]['run']['id']}/correction")
    assert created.status_code == 201, created.text
    correction = {"run": created.json()}
    await attest_statement(api, correction["run"])
    corrected = {**house, "rows": [correction, *house["rows"][1:]]}
    # A correction that was only created states nothing yet: the finalized original still stands (80,00 + 30,00).
    assert totals(await post(api, house, 2, "compute", [(1, "30.00")]))[:3] == (
        Decimal("80.00"), Decimal("30.00"), Decimal("110.00"))
    # The correction replaces the original it corrects: 80,00 (itself) + 20,00 of the other statement, not 160,00 + 20,00.
    assert (await post(api, corrected, 1, "compute", [(0, "80.00")])).status_code == 200
    # While the correction carries amounts it stands for the original, never both: 80,00 + 20,00 = 100,00.
    assert (await post(api, house, 2, "compute", [(1, "20.00")])).status_code == 200
    assert totals(await post(api, house, 2, "compute", [(1, "20.01")]))[:3] == (
        Decimal("80.00"), Decimal("20.01"), Decimal("100.01"))
    # The correction can lower what it states, and the other statement may then state more: 50,00 + 50,00.
    assert (await post(api, corrected, 1, "compute", [(0, "50.00")])).status_code == 200
    assert (await post(api, house, 2, "compute", [(1, "50.00")])).status_code == 200
    # Finalized, the correction stands for the original for good: 50,00 + 50,00 stay, 50,01 does not.
    assert (await post(api, corrected, 1, "finalize", [(0, "50.00")])).status_code == 200
    assert (await post(api, house, 2, "compute", [(1, "50.00")])).status_code == 200
    assert totals(await post(api, house, 2, "compute", [(1, "50.01")]))[:3] == (
        Decimal("50.00"), Decimal("50.01"), Decimal("100.01"))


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
