"""A lease end before a finalized statement of any Abrechnungskreis is refused (#977), whoever asks.

The statement of 2025 froze twelve advances of 100.00 (1.200,00) in one of two scopes; the lease ends on 31.12.2025.
Ending it on 30.09.2025 would take October to December out of the lease and change what the statement credited.
The clerk reads both scopes; the administrator holds no scope grant, so row security hides the statement from them
(0034) and the request selects no scope, which `lease_frozen_advance_credits` (0216) needs to see it. Red on main:
the clerk gets a 409 whose body is the scope-required text instead of the refusal, the others get 200.
"""
from datetime import date

import pytest
from sqlalchemy import text

from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_frozen_advance_credits_across_scopes import NK, freeze_statement, frozen
from tests.test_reversed_advance_frozen_months import months, paid
from tests.test_scoped_account_statements import client, fetch, mutate

pytestmark = pytest.mark.asyncio

REFUSAL = {'code': 'lease_end_conflicts_finalized_statement',
           'message': 'Das Mietende darf keine finalisierte Abrechnung dieses Mietvertrags verkürzen.'}


async def world(session, seed, frozen_in):
    """Twelve advances of 100.00 for 2025; the lease ends on 31.12.2025; the statement of the year froze them all."""
    ids = await paid(session, seed, NK)
    await mutate(text('UPDATE lease_agreement SET valid_to=:end WHERE id=:lease'), {**ids, 'end': date(2026, 1, 1)})
    await freeze_statement(ids, frozen_in, '2025-01-01', '2025-12-31', months(1, 12))
    return ids


async def patch_end(ids, actor, end):
    async with client(ids, actor) as api:
        return await api.patch(f"/api/leases/{ids['lease']}", json={'valid_to': end})


async def lease_end(ids):
    return await fetch('SELECT CAST(valid_to AS text) FROM lease_agreement WHERE id=:lease', ids)


@pytest.mark.parametrize('frozen_in', ['scope', 'second_scope'])
@pytest.mark.parametrize('actor', ['clerk', 'actor'])  # the clerk reads both scopes, the administrator holds no grant
async def test_a_lease_end_before_the_finalized_statement_is_refused(migrator_session, scope_seed, frozen_in, actor):
    ids = await world(migrator_session, scope_seed, frozen_in)
    answer = await patch_end(ids, actor, '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text
    assert await lease_end(ids) == '2026-01-01'


@pytest.mark.parametrize('frozen_in', ['scope', 'second_scope'])
@pytest.mark.parametrize('actor', ['clerk', 'actor'])
@pytest.mark.parametrize('end', ['2025-12-31', '2026-03-31'])
async def test_a_lease_end_on_or_after_the_statement_is_allowed(migrator_session, scope_seed, frozen_in, actor, end):
    ids = await world(migrator_session, scope_seed, frozen_in)
    answer = await patch_end(ids, actor, end)
    assert answer.status_code == 200, answer.text


async def test_a_clerk_without_a_grant_for_the_scope_of_the_statement_is_refused_too(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND user_id=:clerk AND scope_id=:second_scope AND revoked_at IS NULL'), ids)
    answer = await patch_end(ids, 'clerk', '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text


# What the guard can reach from a lease PATCH, which selects no scope (evidence, not the fix).
@pytest.mark.parametrize('actor,visible_runs', [('clerk', 1), ('actor', 0)])
async def test_evidence_the_runs_row_security_shows_a_request_without_a_selected_scope(
        migrator_session, scope_seed, actor, visible_runs):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    (_, rows), count = await frozen(ids, scope=None, user=actor,
                                    reading='SELECT count(*) FROM settlement_run WHERE lease_agreement_id=:lease')
    assert (count, rows) == (visible_runs, [])


async def test_evidence_the_definer_function_needs_a_scope_the_caller_may_read(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    (_, rows), _ = await frozen(ids, scope=ids['scope'], user='actor', reading='SELECT count(*) FROM lease_agreement WHERE id=:lease')
    assert rows == []
    (_, rows), _ = await frozen(ids, scope=ids['scope'], user='clerk', reading='SELECT count(*) FROM lease_agreement WHERE id=:lease')
    assert len(rows) == 1
