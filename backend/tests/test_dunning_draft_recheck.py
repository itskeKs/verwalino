"""A draft's level is checked again when its notice is issued (#755).

The level of a draft counts the demands issued until it was made, so two drafts made for the same items are both level
n+1. A notice issued for the same items meanwhile (in the same or in another accounting scope of the lease, or for the
same owner and property) refuses the draft at issue with a code and a German sentence that asks for a new draft. A draft
whose items nobody demanded meanwhile issues as before.
"""
import uuid

import pytest
from sqlalchemy import text

from tests.test_dunning_level_across_scopes import DUNNING, REMINDER, issue, level, prepare, two_scopes as two_scopes
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m7_dunning import (
    JANUARY, JANUARY_AGAIN, _escalation_account, _escalation_lease, _grant_levy_actor, _issue_notice, _tenant_notice,
)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_scoped_account_statements import client, mutate
from tests.test_special_levy import client as levy_client, create, levy_db as levy_db, levy_fixture as levy_fixture

pytestmark = pytest.mark.asyncio

FEBRUARY = ('2025-02-01', '2025-02-28')  # 500.00 rent and 100.00 advance owed, nothing paid
MARCH = ('2025-03-01', '2025-03-31')
ASK_FOR_A_NEW_DRAFT = 'Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.'


async def refusal(api, notice):
    """The draft's issue answer: a 409 with the code and a German sentence, and the draft is still a draft."""
    response = await api.post(f"/api/dunning/{notice['id']}/issue")
    assert response.status_code == 409, response.text
    detail = response.json()['detail']
    assert detail['code'] == 'dunning_level_changed'
    assert detail['message'].endswith(ASK_FOR_A_NEW_DRAFT)
    assert (await api.get(f"/api/dunning/{notice['id']}")).json()['status'] == 'draft'
    return detail['message']


# --- an accounting scope -------------------------------------------------------------------------------------------

async def test_the_second_draft_for_the_same_items_is_refused_once_the_first_was_issued(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        first = await prepare(api, ids, 'scope')
        second = await prepare(api, ids, 'scope', reference='2026-01-16')
        assert (level(first), level(second)) == (REMINDER, REMINDER)
        issued = await issue(api, first)
        message = await refusal(api, second)
        assert 'Mahnstufe 1' in message and 'Mahnstufe 2' in message
        # The issued letter is not touched, and the draft made again demands the next level with its fee: 12 x 600.00 owed,
        # 1000.00 paid in June (#806), so 6200.00 and the 2.50 fee of level 2.
        assert (await api.get(f"/api/dunning/{first['id']}")).json() == issued
        again = await prepare(api, ids, 'scope', reference='2026-01-16')
        assert (level(again), again['total_amount']) == (DUNNING, '6202.50')
        assert (await issue(api, again))['status'] == 'issued'


async def test_a_draft_of_the_other_accounting_scope_of_the_lease_is_refused_the_same_way(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        first = await prepare(api, ids, 'scope', period=FEBRUARY)
        second = await prepare(api, ids, 'second_scope', period=FEBRUARY)
        assert (level(first), level(second)) == (REMINDER, REMINDER)
        assert (first['total_amount'], second['total_amount']) == ('600.00', '600.00')
        await issue(api, first)
        assert 'Mahnstufe 2' in await refusal(api, second)
        again = await prepare(api, ids, 'second_scope', period=FEBRUARY)
        assert (level(again), again['total_amount']) == (DUNNING, '602.50')
        await issue(api, again)


async def test_a_draft_still_issues_when_only_other_months_were_issued_meanwhile(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        february = await prepare(api, ids, 'scope', period=FEBRUARY)
        march = await prepare(api, ids, 'second_scope', period=MARCH)
        await issue(api, march)
        issued = await issue(api, february)
        assert (level(issued), issued['status']) == (REMINDER, 'issued')


async def test_a_draft_still_issues_when_another_lease_of_the_same_tenant_was_demanded_for_the_same_months(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope')
        other = await issue(api, await prepare(api, ids, 'second_scope', lease='excluded_lease'))
        assert level(other) == REMINDER
        assert level(await issue(api, draft)) == REMINDER


async def test_a_draft_of_the_highest_level_still_issues_after_another_notice_of_that_level_was_issued(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        for _ in range(2):
            await issue(api, await prepare(api, ids, 'scope', period=FEBRUARY))
        third, fourth = [await prepare(api, ids, 'scope', period=FEBRUARY) for _ in range(2)]
        assert (level(third), level(fourth)) == ((3, '2.50'), (3, '2.50'))
        await issue(api, third)
        # Three demands make the next level 4, which the cap holds at 3: the draft says what it would say now.
        assert level(await issue(api, fourth)) == (3, '2.50')


# --- an input of the property that no accounting scope has classified ---------------------------------------------------

async def add_unbound_account(ids):
    """A bank account of the property that belongs to no accounting scope: an unclassified input, which refuses a new
    scoped draft at creation (SCOPE_ACCOUNT_UNCLASSIFIED). The level of a draft is counted without reading the ledger and
    stays right; but the paid amounts of the draft cannot be read safely either, so since #973 its issue is refused with
    the same sentence (the account and „Bankkonten“) until the account is assigned."""
    ids['stray'] = uuid.uuid4()
    await mutate(text("INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban) "
        "VALUES (:stray,:org,:property,'LAUFEND','Ungebunden','DE89370400440532013000')"), ids)


async def classify_stray_account(ids, scope):
    """The open assignment is done: the account belongs to `scope`, a scope the notice is not made in."""
    await mutate(text("INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by) "
        "VALUES (:org,:property,:sphere,:stray,'REVIEWED','Assignment done',:actor)"), {**ids, 'sphere': ids[scope]})


async def unreadable(api, notice):
    """The issue answer while the paid amounts cannot be read: the sentence that names the account, the draft stays a draft."""
    response = await api.post(f"/api/dunning/{notice['id']}/issue")
    assert response.status_code == 409, response.text
    detail = response.json()['detail']
    assert detail['code'] == 'SCOPE_ACCOUNT_UNCLASSIFIED', response.text
    assert 'Das Bankkonto „Ungebunden“ hat noch keinen Abrechnungskreis.' in detail['message'] and '„Bankkonten“' in detail['message']
    assert (await api.get(f"/api/dunning/{notice['id']}")).json()['status'] == 'draft'


@pytest.mark.parametrize('scope_of_second', ['scope', 'second_scope'])
async def test_a_draft_that_another_notice_overtook_is_refused_although_an_input_is_unclassified(two_scopes, scope_of_second):
    ids = two_scopes
    async with client(ids) as api:
        first = await prepare(api, ids, 'scope', period=FEBRUARY)
        second = await prepare(api, ids, scope_of_second, period=FEBRUARY, reference='2026-01-16')
        assert (level(first), level(second)) == (REMINDER, REMINDER)
        await issue(api, first)
        await add_unbound_account(ids)
        message = await refusal(api, second)
        assert 'als Mahnstufe 1 angelegt, wäre jetzt aber Mahnstufe 2' in message


@pytest.mark.parametrize('scope_of_second', ['scope', 'second_scope'])
async def test_a_draft_of_the_right_level_is_refused_while_an_input_is_unclassified_and_issues_with_its_fee_after(two_scopes, scope_of_second):
    ids = two_scopes
    async with client(ids) as api:
        await issue(api, await prepare(api, ids, 'scope', period=FEBRUARY))
        second = await prepare(api, ids, scope_of_second, period=FEBRUARY, reference='2026-01-16')
        assert (level(second), second['total_amount']) == (DUNNING, '602.50')
        await add_unbound_account(ids)
        await unreadable(api, second)
        await classify_stray_account(ids, 'second_scope' if scope_of_second == 'scope' else 'scope')
        issued = await issue(api, second)
        assert (level(issued), issued['total_amount'], issued['status']) == (DUNNING, '602.50', 'issued')


async def test_a_draft_nobody_demanded_meanwhile_is_refused_while_an_input_is_unclassified_and_issues_at_level_one_after(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'second_scope', period=FEBRUARY)
        await add_unbound_account(ids)
        await unreadable(api, draft)
        await classify_stray_account(ids, 'scope')
        issued = await issue(api, draft)
        assert (level(issued), issued['status']) == (REMINDER, 'issued')


# --- without an accounting scope and for an owner ------------------------------------------------------------------

async def test_a_draft_without_a_scope_is_refused_after_another_notice_for_its_items_was_issued(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease = await _escalation_lease(api, w, 'hidden_property', 'Esc 1')
        await _escalation_account(api, w, 'hidden_property')
        first = await _tenant_notice(api, w, lease, *JANUARY)
        second = await _tenant_notice(api, w, lease, *JANUARY_AGAIN)
        assert (first['level'], second['level']) == (1, 1)
        await _issue_notice(api, first['id'])
        assert 'Mahnstufe 2' in await refusal(api, second)
        third = await _tenant_notice(api, w, lease, *JANUARY_AGAIN)
        assert (third['level'], third['fee_amount'], third['total_amount']) == (2, '2.50', '702.50')
        await _issue_notice(api, third['id'])


async def test_a_draft_without_a_scope_still_issues_when_another_lease_of_the_tenant_was_demanded(rent_world):
    w = rent_world
    async with api_client(w) as api:
        first_lease = await _escalation_lease(api, w, 'hidden_property', 'Esc 1')
        second_lease = await _escalation_lease(api, w, 'hidden_property', 'Esc 2')
        await _escalation_account(api, w, 'hidden_property')
        draft = await _tenant_notice(api, w, first_lease, *JANUARY)
        other = await _tenant_notice(api, w, second_lease, *JANUARY)
        await _issue_notice(api, other['id'])
        await _issue_notice(api, draft['id'])


async def test_a_second_owner_draft_for_the_same_levy_is_refused_once_the_first_was_issued(levy_db, levy_fixture):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await create(api, ids, due_date='2026-06-15')

        async def draft(reference_date):
            response = await api.post('/api/dunning/owner', json={
                'owner_profile_id': str(ids['owners'][0]), 'period_start': '2026-06-01', 'period_end': '2026-06-30',
                'reference_date': reference_date, 'accounting_scope_id': str(ids['scope'])})
            assert response.status_code == 201, response.text
            return response.json()

        first, second = await draft('2026-06-16'), await draft('2026-06-17')
        # The owner holds 300 of 1000 MEA of the 10000.00 levy.
        assert [(row['level'], row['total_amount']) for row in (first, second)] == [(1, '3000.00')] * 2
        assert (await api.post(f"/api/dunning/{first['id']}/issue")).status_code == 200
        assert 'Mahnstufe 2' in await refusal(api, second)
        again = await draft('2026-06-17')
        assert (again['level'], again['fee_amount'], again['total_amount']) == (2, '2.50', '3002.50')
        assert (await api.post(f"/api/dunning/{again['id']}/issue")).status_code == 200
