"""The paid amounts of an owner draft are read again when its notice is issued (#1065).

A draft demands what the owner still owed when it was made. Issuing it reads the owner's account of the notice's
property again, through the selection of payments the draft was made with and with the period it was made for (a draft
in an accounting scope stores its period in the scope context, one without stores it in `dunning_notice.period_start`
and `period_end`, #1070): the Soll of every item stays the one the draft froze. The selected plan is stored in the scope
context or `dunning_notice.economic_plan_id` (#1439), supplying the other months of Soll for refund allocation. The paid
amount is read from the ledger as it is, and the Soll of a special levy comes from the
owner's live allocations. The open principal
(`open_principal`, the rule the draft was made with) of every item is compared with the one the account holds now, and
any difference refuses the issue with 409 `dunning_principal_changed` and a German sentence that names the item, the
amount demanded and the amount open now (owner decisions of 2026-12-01, option B, and 2026-12-03 on #973). The draft
stays a draft, and the user makes it again. Where the paid amounts cannot be read safely the notice is not issued
either, with a code of its own: unknown is neither zero nor unchanged. Fees and interest are not read again.

Every figure is written by hand from the rule: open principal = the Soll of the item (frozen) less the Ist now, the net
of the booked payments of the owner and the property that are not reversed and no reversal, a refund counting negative;
no surplus is set off between months on an owner's account. The tenant drafts of the same rule are #973.
"""
import re
import uuid
from collections import Counter
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.rbac import ScopeCapability
from app.models.dunning_notice import DunningNotice
from app.services import payment_service
from app.services.payment_service import PaymentService
from app.services.authorization_service import AuthorizationService
from app.services.dunning_pdf import build_dunning_html
from tests.conftest import MIGRATOR_URL
from tests.test_dunning_level_across_scopes import (
    PREPARE_AND_ISSUE, give, issue, prepare as tenant_prepare, two_scopes as two_scopes,
)
from tests.test_dunning_principal_recheck import (
    ASK_FOR_A_NEW_DRAFT, MISSING, MOVED, OPEN_ASSIGNMENTS_FIRST, SCOPE_REQUIRED, SCOPED_READS,
    UNCLASSIFIED_ACCOUNT, UNCLASSIFIED_ACCOUNT_SENTENCE, UNKNOWN, UNSCOPED_DRAFT_UNREADABLE, UNSCOPED_READS,
    refusal_of, refused, refusing, untouched, unscoped_lease,
)
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m7_dunning import (
    JANUARY, _tenant_notice, IBAN_B, _add_second_weg, _finalized_hausgeld_plan, _grant_levy_actor, _insert_account, _insert_owner_payment,
)
from tests.test_ownership_change import create_owner, ownership_client, ownership_world as ownership_world
from tests.test_scoped_account_statements import client, mutate, statement_fixture
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_special_levy import client as levy_client, create, levy_db as levy_db, levy_fixture as levy_fixture
from tests.test_special_levy_dunning import book_payment, dunning_body, hausgeld_draft

pytestmark = pytest.mark.asyncio

NO_OVERDUE = 'Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen Beträge.'
HAUSGELD = 'Hausgeldvorschuss'


def moved_sentence(item, was, now):
    return ('Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: '
            f'Sie fordert für {item} {was} €, im Eigentümerkonto sind dafür {now} € offen. {ASK_FOR_A_NEW_DRAFT}')


def missing_sentence(item, was):
    return ('Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: '
            f'Sie fordert für {item} {was} €, dafür gibt es im Eigentümerkonto keine eindeutige Position. '
            f'{ASK_FOR_A_NEW_DRAFT}')


# --- an owner in an accounting scope: Hausgeld of 100.00 a month ------------------------------------------------------

@pytest.fixture
async def owner_scopes(migrator_session, scope_seed, request):
    """One owner paying 100.00 Hausgeld a month of 2025 (a finalized plan of 1200.00 bound to the first of two WEG
    scopes of the property); the clerk prepares and issues in both scopes, and another owner profile exists."""
    year = getattr(request, 'param', 2025)
    year, monthly = year if isinstance(year, tuple) else (year, 100)
    ids = await statement_fixture(migrator_session, scope_seed, 'owner', owns_unit=True, scope_end=date(2027 if year == 2026 else year, 12, 31))
    for scope in ('scope', 'second_scope'):
        await give(ids, 'clerk', scope, PREPARE_AND_ISSUE)
    ids['plan'], ids['other_owner'] = uuid.uuid4(), uuid.uuid4()
    await mutate(text("INSERT INTO economic_plan(id,organization_id,property_id,plan_year,period_start,period_end,status,engine_version) VALUES (:plan,:org,:property,:year,:start,:end,'draft','fixture')"), {**ids, 'year': year, 'start': date(year, 1, 1), 'end': date(year, 12, 31)})
    await mutate(text("INSERT INTO economic_plan_line(organization_id,economic_plan_id,line_type,unit_id,owner_profile_id,label,planned_amount,monthly_amount,sort_order) VALUES (:org,:plan,'OWNER_ADVANCE',:unit,:profile,'Plan source',:annual,:monthly,1)"), {**ids, 'annual': monthly * 12, 'monthly': monthly})
    await mutate(text("INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,economic_plan_id,origin,reason,reviewed_by) VALUES (:org,:property,:scope,:plan,'REVIEWED','Plan fixture',:actor)"), ids)
    await mutate(text("UPDATE economic_plan SET status='finalized',finalized_at=now(),finalized_by=:actor,snapshot_payload='{}',snapshot_sha256=:sha WHERE id=:plan"), {**ids, 'sha': 'd' * 64})
    await mutate(text('INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:other_owner,:org,:person)'), ids)
    return ids


FEBRUARY_TO_MARCH = ('2025-02-01', '2025-03-31')  # the items: February and March, 100.00 each, nothing paid


async def prepare(api, ids, *, period=FEBRUARY_TO_MARCH, reference='2026-01-15'):
    response = await api.post('/api/dunning/owner', json={
        'unit_id': str(ids['unit']), 'economic_plan_id': str(ids['plan']),
        'accounting_scope_id': str(ids['scope']), 'period_start': period[0], 'period_end': period[1],
        'reference_date': reference})
    assert response.status_code == 201, response.text
    return response.json()


def pay(amount, *, month=2, into='scope', type='HAUSGELD_VORSCHUSS', owner='profile', direction='IN', label=None):
    """A booked payment of a month of 2025 into the account of a scope; `label` lets a later event reverse it."""
    return {'amount': amount, 'month': month, 'into': into, 'type': type, 'owner': owner, 'direction': direction,
            'label': label}


def reverse(label):
    return {'reverse': label}


async def add_owner_payments(ids, *rows):
    """Booked owner payments straight into the table, each bound to the account of the scope its row names.

    The write guards are off for the inserts: a fixture has no booking actor. A row may name the original it
    `reverses`: the original then points to it, which is set last because the two reference each other.
    """
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text('ALTER TABLE payment DISABLE TRIGGER USER'))
            for row in rows:
                params = {**ids, 'payment': row['id'], 'bank_id': ids['bank' if row['scope'] == 'scope' else 'second_bank'],
                          'sphere': ids[row['scope']], 'amount': row['amount'], 'direction': row['direction'],
                          'type': row['type'], 'month': row['month'], 'holder': ids[row['owner']],
                          'reverses': row.get('reverses'), 'value_date': row.get('value_date', date(2025, 2, 10)),
                          'year': row.get('year', 2025)}
                await connection.execute(text("""INSERT INTO payment(id,organization_id,property_id,bank_account_id,amount,direction,value_date,payment_type,
                    owner_profile_id,period_year,period_month,status,reverses_id)
                  VALUES (:payment,:org,:property,:bank_id,:amount,:direction,:value_date,:type,:holder,:year,:month,'booked',:reverses)"""), params)
                await connection.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,payment_id,payment_bank_account_id,origin,reason,reviewed_by)
                  VALUES (:org,:property,:sphere,:payment,:bank_id,'REVIEWED','Owner payment fixture',:actor)"""), params)
            for row in rows:
                if row.get('reverses'):
                    await connection.execute(text('UPDATE payment SET reversed_by_id=:storno WHERE id=:original'),
                                             {'storno': row['id'], 'original': row['reverses']})
            await connection.execute(text('ALTER TABLE payment ENABLE TRIGGER USER'))
    finally:
        await engine.dispose()


async def book(ids, events, booked):
    for event in events:
        if 'reverse' in event:
            original = booked[event['reverse']]
            storno = uuid.uuid4()
            await add_owner_payments(ids, {**original, 'id': storno, 'reverses': original['id'],
                                           'direction': 'OUT' if original['direction'] == 'IN' else 'IN'})
            continue
        row = {**event, 'id': uuid.uuid4(), 'scope': event['into']}
        await add_owner_payments(ids, row)
        if event['label']:
            booked[event['label']] = row


# What a draft of February and March 2025 (as of 15 January 2026) finds when it is issued, in the order the events
# happened. The draft owes 100.00 for each of the two months, 200.00 when nothing was paid; the Soll it froze is 100.00
# per month. Every figure is written by hand: the open principal of an item is its frozen Soll less the net of the booked
# payments of the owner for that month and type that are not reversed and no reversal (a refund counts negative), read
# in the scope of the draft only (a payment into the sibling scope's account is not part of this scope's account), and
# no surplus of one month settles another.
#   before / after: the events before the draft was made and between the draft and the issue
#   drafted: the principal of the draft; moved: (item, open amount of the draft, open amount now) when the issue is
#   refused; again: the principal of the draft the user makes next (None: nothing is overdue any more)
CASES = {
    'nothing happens': dict(after=[], drafted='200.00'),
    'February is paid in full': dict(
        after=[pay('100.00')], drafted='200.00', moved=(f'{HAUSGELD} 02/2025', '100,00', '0,00'), again='100.00'),
    'February is paid in part': dict(
        after=[pay('40.00')], drafted='200.00', moved=(f'{HAUSGELD} 02/2025', '100,00', '60,00'), again='160.00'),
    'a second part payment after a first': dict(
        before=[pay('40.00')], after=[pay('35.00')], drafted='160.00',
        moved=(f'{HAUSGELD} 02/2025', '60,00', '25,00'), again='125.00'),
    'only March is paid, so the second item is named': dict(
        after=[pay('100.00', month=3)], drafted='200.00', moved=(f'{HAUSGELD} 03/2025', '100,00', '0,00'),
        again='100.00'),
    'February is overpaid and the surplus settles nothing else': dict(
        after=[pay('130.00')], drafted='200.00', moved=(f'{HAUSGELD} 02/2025', '100,00', '-30,00'), again='100.00'),
    'both months are paid, so nothing is overdue any more': dict(
        after=[pay('100.00'), pay('100.00', month=3)], drafted='200.00',
        moved=(f'{HAUSGELD} 02/2025', '100,00', '0,00'), again=None),
    'a payment is booked and reversed': dict(after=[pay('100.00', label='p'), reverse('p')], drafted='200.00'),
    'a chain of payments and reversals': dict(after=[
        pay('100.00', label='p'), reverse('p'), pay('100.00', label='q'), reverse('q'),
        pay('30.00', label='r'), reverse('r')], drafted='200.00'),
    'the payment of the draft is reversed and booked again': dict(
        before=[pay('40.00', label='p')], after=[reverse('p'), pay('40.00')], drafted='160.00'),
    'the payment of the draft is reversed afterwards': dict(
        before=[pay('40.00', label='p')], after=[reverse('p')], drafted='160.00',
        moved=(f'{HAUSGELD} 02/2025', '60,00', '100,00'), again='200.00'),
    'a refund makes the open amount larger': dict(
        before=[pay('40.00')], after=[pay('10.00', direction='OUT')], drafted='160.00',
        moved=(f'{HAUSGELD} 02/2025', '60,00', '70,00'), again='170.00'),
    # What is not an item of the draft, not of this owner, not of this scope's account or not of this type changes nothing.
    'a month the draft does not contain is paid': dict(after=[pay('100.00', month=4)], drafted='200.00'),
    'another type is paid for the month': dict(after=[pay('100.00', type='RUECKLAGENANTEIL')], drafted='200.00'),
    'another owner pays the month': dict(after=[pay('100.00', owner='other_owner')], drafted='200.00'),
    'the sibling scope receives the month': dict(after=[pay('100.00', into='second_scope')], drafted='200.00'),
}


@pytest.mark.parametrize('name', CASES)
async def test_a_draft_is_issued_only_while_the_paid_amounts_it_was_made_with_still_hold(owner_scopes, name):
    case, ids, booked = CASES[name], owner_scopes, {}
    await book(ids, case.get('before', []), booked)
    async with client(ids) as api:
        draft = await prepare(api, ids)
        assert draft['principal_amount'] == case['drafted']
        await book(ids, case['after'], booked)
        if 'moved' not in case:
            issued = await issue(api, draft)
            # Nothing the draft demanded moved: it is issued as it was drafted, frozen with the same figures.
            assert (issued['status'], issued['level'], issued['principal_amount'], issued['total_amount'],
                    issued['included_items']) == (
                'issued', draft['level'], draft['principal_amount'], draft['total_amount'], draft['included_items'])
            # A new draft would demand the same: what the issue read and what the draft was made from agree.
            return
        assert await refused(api, draft, MOVED) == moved_sentence(*case['moved'])
        # The draft made again demands what is owed now, and issues; with nothing overdue left there is none.
        if case['again'] is None:
            nothing = await api.post('/api/dunning/owner', json={
                'unit_id': str(ids['unit']), 'economic_plan_id': str(ids['plan']),
                'accounting_scope_id': str(ids['scope']), 'period_start': FEBRUARY_TO_MARCH[0],
                'period_end': FEBRUARY_TO_MARCH[1], 'reference_date': '2026-01-15'})
            assert (nothing.status_code, nothing.json()['detail']) == (422, NO_OVERDUE)
            return
        again = await prepare(api, ids)
        assert again['principal_amount'] == case['again']
        assert (await issue(api, again))['principal_amount'] == case['again']


async def test_a_payment_of_the_sibling_scope_or_of_another_owner_changes_neither_the_draft_nor_a_new_one(owner_scopes):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        await book(ids, [pay('100.00', into='second_scope'), pay('100.00', owner='other_owner')], {})
        assert (await prepare(api, ids))['principal_amount'] == draft['principal_amount'] == '200.00'
        assert (await issue(api, draft))['principal_amount'] == '200.00'


async def test_a_scoped_draft_with_refunds_without_a_year_is_issued_as_drafted_when_nothing_moved(owner_scopes):
    """A draft in a scope reads the period it stored: the refunds without a year (50.00 on 10.03.2025, inside February to
    March, and 30.00 on 10.06.2025, outside) were read the same way when it was made. 100.00 + 100.00 + 50.00 = 250.00,
    the refund due on its value date (#1187)."""
    ids = owner_scopes
    unyeared = {'year': None, 'month': None, 'direction': 'OUT'}
    await book(ids, [{**pay('50.00', label=None), **unyeared, 'value_date': date(2025, 3, 10)},
                     {**pay('30.00', label=None), **unyeared, 'value_date': date(2025, 6, 10)}], {})
    async with client(ids) as api:
        draft = await prepare(api, ids)
        assert draft['principal_amount'] == '250.00'
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == ('250.00', draft['included_items'])


async def test_a_refused_issue_freezes_nothing_and_a_draft_that_nothing_moved_is_frozen_with_its_own_figures(owner_scopes):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        await book(ids, [pay('100.00')], {})
        await refused(api, draft, MOVED)
        stored = await api.get(f"/api/dunning/{draft['id']}")
        assert (stored.json()['issued_at'], stored.json()['status']) == (None, 'draft')
        # The refused draft is a draft that can still be thrown away, and nothing was audited as issued.
        assert (await api.delete(f"/api/dunning/{draft['id']}")).status_code == 204
    assert await _count(ids, "SELECT count(*) FROM audit_event WHERE entity_id=:id AND action='dunning_notice.issued'",
                        {'id': uuid.UUID(draft['id'])}) == 0


async def _count(ids, statement, params):
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            return await connection.scalar(text(statement), {**ids, **params})
    finally:
        await engine.dispose()


# --- the paid amounts cannot be read safely: unknown --------------------------------------------------------------

async def test_an_unclassified_account_is_refused_with_the_sentence_that_names_it_until_the_assignment_is_done(owner_scopes):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        ids['stray'] = uuid.uuid4()
        await mutate(text("INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban) "
            "VALUES (:stray,:org,:property,'LAUFEND','Ungebunden','DE89370400440532013000')"), ids)
        refusal = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert refusal.status_code == 409, refusal.text
        assert refusal.json()['detail'] == {'code': UNCLASSIFIED_ACCOUNT, 'message': UNCLASSIFIED_ACCOUNT_SENTENCE}
        await untouched(api, draft)
        # The assignment is done (the account belongs to the other scope now): the same draft issues as it was drafted.
        await mutate(text("INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by) "
            "VALUES (:org,:property,:second_scope,:stray,'REVIEWED','Assignment done',:actor)"), ids)
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == (draft['principal_amount'], draft['included_items'])


async def test_an_issuer_who_may_not_read_the_scope_gets_the_unknown_sentence_not_a_zero(owner_scopes, monkeypatch):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        original = AuthorizationService.require

        async def without_read(self, scope_id, capability):
            if capability == ScopeCapability.READ:
                raise HTTPException(404, 'Abrechnungskreis nicht gefunden oder nicht zugänglich.')
            return await original(self, scope_id, capability)

        with monkeypatch.context() as patch:
            patch.setattr(AuthorizationService, 'require', without_read)
            assert await refusal_of(api, draft, UNKNOWN) == OPEN_ASSIGNMENTS_FIRST
        await untouched(api, draft)


@pytest.mark.parametrize('refusal,code,sentence', SCOPED_READS)
async def test_whatever_refusal_the_ledger_gives_a_scoped_owner_draft_is_told_by_its_structure(
        owner_scopes, monkeypatch, refusal, code, sentence):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        with monkeypatch.context() as patch:
            patch.setattr(PaymentService, 'unit_account', refusing(refusal))
            assert await refusal_of(api, draft, code) == sentence
        await untouched(api, draft)


async def test_a_refund_without_a_claim_whose_booking_was_reversed_has_no_position_and_asks_for_a_new_draft(owner_scopes):
    """The refund of 50.00 (OUT, no Soll) is an item of 50.00 of its own; its Storno leaves nothing booked under its
    key, so the ledger holds no position for it: neither zero nor unchanged, the draft is made anew."""
    ids, booked = owner_scopes, {}
    await book(ids, [pay('50.00', month=4, type='RUECKLAGENANTEIL', direction='OUT', label='refund')], booked)
    async with client(ids) as api:
        draft = await prepare(api, ids, period=('2025-02-01', '2025-04-30'))
        assert [(row['period_month'], row['payment_type'], row['soll'], row['open_amount'])
                for row in draft['included_items']] == [
            (2, 'HAUSGELD_VORSCHUSS', '100.00', '100.00'), (3, 'HAUSGELD_VORSCHUSS', '100.00', '100.00'),
            (4, 'HAUSGELD_VORSCHUSS', '100.00', '100.00'), (4, 'RUECKLAGENANTEIL', '0.00', '50.00')]
        await book(ids, [reverse('refund')], booked)
        assert await refused(api, draft, MISSING) == missing_sentence('Rücklagenanteil 04/2025', '50,00')


async def test_a_foreign_organizations_owner_draft_is_not_found_when_it_is_issued(owner_scopes, client_b_admin):
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        response = await client_b_admin.post(f"/api/dunning/{draft['id']}/issue")
        assert response.status_code == 404, response.text
        await untouched(api, draft)


# --- several special levies in one month (a scope) -----------------------------------------------------------------------

FIRST_LEVY = '15.06.2026'


def levy_moved_sentence(due, was, now):
    return moved_sentence(f'Sonderzahlung 06/2026 (fällig am {due})', was, now)


async def two_levies(api, ids):
    """Two levies of 10000.00 due on 15 and 25 June 2026: the first owner's share is 3000.00 of each (MEA 300 of 1000)."""
    await create(api, ids, due_date='2026-06-15')
    await create(api, ids, due_date='2026-06-25')


async def levy_draft(api, ids, reference='2026-06-28', **extra):
    response = await api.post('/api/dunning/owner', json=dunning_body(ids, reference_date=reference, **extra))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize('paid,expected', [
    # The money of the month goes to the levy due first (15.06.); the draft names the first item that differs.
    ('1000.00', (FIRST_LEVY, '3.000,00', '2.000,00')),
    ('3000.00', (FIRST_LEVY, '3.000,00', '0,00')),
    ('4000.00', (FIRST_LEVY, '3.000,00', '0,00')),
    ('7000.00', (FIRST_LEVY, '3.000,00', '0,00')),
])
async def test_a_payment_after_the_draft_refuses_a_draft_of_two_levies_of_one_month(levy_db, levy_fixture, paid, expected):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await two_levies(api, ids)
        draft = await levy_draft(api, ids)
        assert [(item['due_date'], item['open_amount']) for item in draft['included_items']] == [
            ('2026-06-15', '3000.00'), ('2026-06-25', '3000.00')] and draft['principal_amount'] == '6000.00'
        await book_payment(api, ids, paid)
        assert await refused(api, draft, MOVED) == levy_moved_sentence(*expected)


@pytest.mark.parametrize('paid,principal', [('1000.00', '5000.00'), ('3000.00', '3000.00'), ('4000.00', '2000.00'), ('7000.00', '0.00')])
async def test_a_new_draft_after_the_payment_splits_the_month_oldest_levy_first_and_issues(levy_db, levy_fixture, paid, principal):
    """Hand figures: 2 x 3000.00 owed in June; 1000.00 paid leave 2000.00 + 3000.00, 3000.00 settle the first levy,
    4000.00 leave 2000.00 of the second, and 7000.00 settle both with 1000.00 over (nothing is overdue: no draft)."""
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await two_levies(api, ids)
        await book_payment(api, ids, paid)
        if principal == '0.00':
            nothing = await api.post('/api/dunning/owner', json=dunning_body(ids, reference_date='2026-06-28'))
            assert (nothing.status_code, nothing.json()['detail']) == (422, NO_OVERDUE)
            return
        again = await levy_draft(api, ids)
        assert again['principal_amount'] == principal
        assert (await issue(api, again))['principal_amount'] == principal


async def test_a_draft_of_the_second_levy_only_is_not_refused_for_what_happens_to_the_first(levy_db, levy_fixture):
    """3000.00 were paid before the draft: the first levy is settled and no item, the second is demanded (3000.00). A refund
    of 500.00 afterwards reopens the first levy (500.00 open), not the second: the draft still holds and issues."""
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await two_levies(api, ids)
        await book_payment(api, ids, '3000.00')
        draft = await levy_draft(api, ids)
        assert [(item['due_date'], item['open_amount']) for item in draft['included_items']] == [('2026-06-25', '3000.00')]
        await book_payment(api, ids, '500.00', direction='OUT')
        assert (await issue(api, draft))['principal_amount'] == '3000.00'


async def test_a_draft_of_two_levies_is_issued_when_only_another_owner_paid(levy_db, levy_fixture):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await two_levies(api, ids)
        draft = await levy_draft(api, ids)
        await book_payment(api, ids, '3000.00', owner=ids['owners'][1])
        assert (await issue(api, draft))['principal_amount'] == '6000.00'


async def test_a_storno_between_draft_and_issue_leaves_the_split_of_two_levies_as_drafted(levy_db, levy_fixture):
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)
    async with levy_client(ids, 'actor') as api:
        await two_levies(api, ids)
        draft = await levy_draft(api, ids)
        payment = await book_payment(api, ids, '3000.00')
        reversed_ = await api.post(f"/api/payments/{payment['id']}/reverse")
        assert reversed_.status_code == 201, reversed_.text
        assert (await issue(api, draft))['principal_amount'] == '6000.00'


# --- the Hausgeld of a scope next to its levies ---------------------------------------------------------------------------

async def test_a_scoped_hausgeld_draft_refuses_a_payment_booked_after_it_and_a_new_draft_issues(levy_db, levy_fixture):
    """July 2026 owes 400.00 (due 1 July). 150.00 are paid after the draft: 250.00 are open."""
    ids, body = await hausgeld_draft(levy_db, levy_fixture)
    async with levy_client(ids, 'actor') as api:
        created = await api.post('/api/dunning/owner', json=body)
        assert created.status_code == 201, created.text
        draft = created.json()
        assert draft['principal_amount'] == '400.00'
        await book_payment(api, ids, '150.00', payment_type='HAUSGELD_VORSCHUSS', period_month=7)
        assert await refused(api, draft, MOVED) == moved_sentence(f'{HAUSGELD} 07/2026', '400,00', '250,00')
        again = await api.post('/api/dunning/owner', json=body)
        assert (again.status_code, again.json()['principal_amount']) == (201, '250.00')
        assert (await issue(api, again.json()))['principal_amount'] == '250.00'


# --- an owner without an accounting scope -----------------------------------------------------------------------------------

MARCH = {'period_start': '2026-03-01', 'period_end': '2026-03-31', 'reference_date': '2026-03-20'}


async def unscoped_draft(api, w, **overrides):
    """A draft for the Hausgeld of March 2026: 4800.00 a year, 400.00 a month, due on the 6th."""
    response = await api.post('/api/dunning/owner', json={
        'unit_id': w['unit'], 'economic_plan_id': w['plan'], **MARCH, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


async def _unscoped_world(w, owner_from):
    async with ownership_client(w) as api:
        await create_owner(api, w, valid_from=owner_from)
        w['plan'] = await _finalized_hausgeld_plan(api, w['property'], '4800.00')
    w['account'] = _insert_account(w, w['property'], 'DE02200505501015871393')
    return w


@pytest.fixture
async def unscoped(ownership_world):
    return await _unscoped_world(ownership_world, '2026-01-01')


@pytest.fixture
async def unscoped_since_2025(ownership_world):
    """As `unscoped`, the owner holding the unit since 01.01.2025: a refund without a year is due on its value date, and the
    owners of a claim are those of the unit on that day (#1187), so a refund of 2025 needs an owner in 2025."""
    return await _unscoped_world(ownership_world, '2025-01-01')


def march_payment(w, direction, amount, *, owner=None, account=None, property_id=None):
    """A booked payment on the Hausgeld of March 2026, by the seller unless another owner is named."""
    return _insert_owner_payment({**w, 'seller': owner or w['seller']}, account or w['account'],
                                 property_id or w['property'], direction, amount)


@pytest.mark.parametrize('paid,now,again', [('100.00', '300,00', '300.00'), ('400.00', '0,00', None), ('450.00', '-50,00', None)])
async def test_a_payment_after_the_draft_refuses_the_issue_of_an_owner_without_a_scope(unscoped, paid, now, again):
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert (draft['principal_amount'], draft['included_items'][0]['due_date']) == ('400.00', '2026-03-06')
        march_payment(w, 'IN', paid)
        # No hint to choose whole months: the Soll of an owner draft is the frozen one.
        assert await refused(api, draft, MOVED) == moved_sentence(f'{HAUSGELD} 03/2026', '400,00', now)
        if again is None:
            nothing = await api.post('/api/dunning/owner', json={
                'unit_id': w['unit'], 'economic_plan_id': w['plan'], **MARCH})
            assert (nothing.status_code, nothing.json()['detail']) == (422, NO_OVERDUE)
            return
        fresh = await unscoped_draft(api, w)
        assert fresh['principal_amount'] == again
        assert (await issue(api, fresh))['principal_amount'] == again


async def test_an_owner_draft_without_a_scope_issues_as_drafted_when_nothing_moved(unscoped):
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == (draft['principal_amount'], draft['included_items'])


@pytest.mark.parametrize('period', [('2026-03-05', '2026-03-31'), ('2026-03-01', '2026-03-10')])
async def test_a_draft_without_a_scope_that_cut_its_month_still_issues_because_its_soll_is_frozen(unscoped, period):
    """The due date of March's Hausgeld is the 6th: a period that starts on the 5th or ends on the 10th holds it, and the
    draft demands the whole 400.00 of the month. Read again over the whole year, the account holds the same."""
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, period_start=period[0], period_end=period[1])
        assert draft['principal_amount'] == '400.00'
        assert (await issue(api, draft))['principal_amount'] == '400.00'


async def test_a_payment_into_another_wegs_account_or_by_another_owner_does_not_refuse_the_draft(unscoped):
    w = unscoped
    second = _add_second_weg(w)
    other_account = _insert_account(w, second['property_b'], IBAN_B)
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        march_payment(w, 'IN', '400.00', account=other_account, property_id=second['property_b'])
        march_payment(w, 'IN', '400.00', owner=w['buyer'])
        assert (await unscoped_draft(api, w))['principal_amount'] == '400.00'
        assert (await issue(api, draft))['principal_amount'] == '400.00'


async def test_a_reversed_payment_between_draft_and_issue_leaves_an_unscoped_draft_as_it_was(unscoped):
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        payment = march_payment(w, 'IN', '400.00')
        mark = await api.post(f"/api/payments/{payment}/reverse")
        assert mark.status_code == 201, mark.text
        assert (await issue(api, draft))['principal_amount'] == '400.00'


@pytest.mark.parametrize('refusal,code,sentence', UNSCOPED_READS)
async def test_whatever_refusal_the_ledger_gives_an_unscoped_owner_draft_is_told_by_its_structure(
        unscoped, monkeypatch, refusal, code, sentence):
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        with monkeypatch.context() as patch:
            patch.setattr(PaymentService, 'unit_account', refusing(refusal))
            assert await refusal_of(api, draft, code) == sentence
        await untouched(api, draft)


# --- an owner without an accounting scope: payments without a year (#1065, review round 1) -----------------------------
#
# A payment may carry no year (`PaymentCreate` allows it). The draft reads such a payment only when its value date lies
# in the draft's own period, and the unscoped payments of one type and month (a refund without a year is the item
# "Hausgeldvorschuss" with no month) fall into one position. The Soll of such an item does not exist: it is made by its
# payments alone. Issuing the draft reads the account through the same selection with the period the draft was made for.

def owner_payment(w, direction, amount, value_date, *, year, month):
    """A booked payment on the Hausgeld of the seller on the account of the property, with or without a year."""
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    payment_id = uuid.uuid4()
    with psycopg2.connect(MIGRATOR_SYNC_URL) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO payment(id,organization_id,bank_account_id,property_id,direction,amount,value_date,
            payment_type,owner_profile_id,period_year,period_month,status,booked_at,booked_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'HAUSGELD_VORSCHUSS',%s,%s,%s,'booked',now(),%s)""",
                    (str(payment_id), str(w['org_a_id']), w['account'], w['property'], direction, amount, value_date,
                     w['seller'], year, month, str(w['user_a_admin_id'])))
    return payment_id


def refund_without_a_year(w, amount, value_date):
    owner_payment(w, 'OUT', amount, value_date, year=None, month=None)


async def test_a_draft_with_refunds_without_a_year_is_issued_as_drafted_when_nothing_moved(unscoped):
    """The Hausgeld of March 2026 is 4800.00 / 12 = 400.00. Two refunds without a year were booked before the draft,
    50.00 with the value date 10.03.2026 and 30.00 with 10.06.2026. The draft for March reads the refunds whose value date
    lies in March: 400.00 + 50.00 = 450.00 (the 30.00 of June is no part of it). Nothing moved since, so the issue reads
    the same account again and issues 450.00 (the read over the year, 50.00 + 30.00 = 80.00, was the defect)."""
    w = unscoped
    refund_without_a_year(w, '50.00', '2026-03-10')
    refund_without_a_year(w, '30.00', '2026-06-10')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert draft['principal_amount'] == '450.00'
        assert sorted(((row['period_year'], row['open_amount']) for row in draft['included_items']),
                      key=lambda shown: shown[0] or 0) == [(None, '50.00'), (2026, '400.00')]
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == ('450.00', draft['included_items'])


async def test_a_draft_for_a_past_year_with_a_refund_without_a_year_is_issued_as_drafted_when_nothing_moved(unscoped_since_2025):
    """A refund of 50.00 without a year, value date 10.11.2025. The draft for 01.10. to 31.12.2025 made in 2026 (as of
    20.01.2026) demands the 50.00 as the refund's item, which is due on its value date, 10.11.2025 (#1187). Nothing moved
    since: the refund still lies in the period, so the draft is issued with 50.00."""
    w = unscoped_since_2025
    refund_without_a_year(w, '50.00', '2025-11-10')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, economic_plan_id=None, period_start='2025-10-01', period_end='2025-12-31',
                                     reference_date='2026-01-20')
        assert (draft['principal_amount'], draft['included_items'][0]['due_date']) == ('50.00', '2025-11-10')
        assert (await issue(api, draft))['principal_amount'] == '50.00'


# What is booked after a draft of March 2026 that holds the Hausgeld of March (400.00) and a refund without a year of
# 50.00 (value date 10.03.2026), and what the draft's own selection makes of it, by hand:
#   a payment of March with a value date in April: read by its year (2026 is the draft's year) however late it was paid,
#     so March owes 400.00 - 100.00 = 300.00;
#   a refund without a year with the value date of the draft's refund: the same item, read: 50.00 + 30.00 = 80.00 are open
#     on 10.03.2026;
#   a refund without a year with another value date inside the period: an item of its own, due on its own day (#1187): the
#     item the draft demands (50.00 on 10.03.) is what it was, so the draft is issued as it is;
#   a refund without a year with a value date after the period: not read, the draft's refunds stay 50.00;
#   a payment of March of the year before (value date inside the period): another year, not read.
AFTER_THE_DRAFT = [
    pytest.param(('IN', '100.00', '2026-04-15', 2026, 3), (f'{HAUSGELD} 03/2026', '400,00', '300,00'), True, id='march-paid-in-april'),
    pytest.param(('OUT', '30.00', '2026-03-10', None, None), (f'{HAUSGELD} (fällig am 10.03.2026)', '50,00', '80,00'), True,
                 id='refund-on-the-day-of-the-refund'),
    # Paid back after the draft: the refund's item is still listed and owes what it owes now, so the refusal names the amount
    # (and not "no unique position"); 20.00 paid back leave 30.00, valued before the refund the same.
    pytest.param(('IN', '50.00', '2026-03-12', None, None), (f'{HAUSGELD} (fällig am 10.03.2026)', '50,00', '0,00'), True,
                 id='refund-paid-back-in-full'),
    pytest.param(('IN', '50.00', '2026-03-05', None, None), (f'{HAUSGELD} (fällig am 10.03.2026)', '50,00', '0,00'), True,
                 id='refund-paid-back-before-it-was-booked'),
    pytest.param(('IN', '20.00', '2026-03-12', None, None), (f'{HAUSGELD} (fällig am 10.03.2026)', '50,00', '30,00'), True,
                 id='refund-paid-back-in-part'),
    pytest.param(('OUT', '30.00', '2026-03-25', None, None), None, True, id='refund-inside-the-period'),
    pytest.param(('OUT', '30.00', '2026-06-10', None, None), None, False, id='refund-after-the-period'),
    # The period is inclusive of both ends: a refund without a year valued on its last day (31 March) is read, one valued
    # on the day after (1 April) is not; the first day (1 March) is read.
    pytest.param(('OUT', '30.00', '2026-03-31', None, None), None, True, id='refund-on-the-last-day'),
    pytest.param(('OUT', '30.00', '2026-04-01', None, None), None, False, id='refund-on-the-day-after'),
    pytest.param(('OUT', '30.00', '2026-03-01', None, None), None, True, id='refund-on-the-first-day'),
    pytest.param(('OUT', '30.00', '2026-02-28', None, None), None, False, id='refund-on-the-day-before'),
    pytest.param(('IN', '100.00', '2026-03-10', 2025, 3), None, False, id='march-of-the-year-before'),
]


@pytest.mark.parametrize('booked,refusal,read', AFTER_THE_DRAFT)
async def test_a_payment_after_the_draft_counts_only_where_the_selection_of_the_draft_would_have_read_it(
        unscoped, booked, refusal, read):
    """A booking that moves what the draft demands refuses the issue. A refund without a year of another day is an item of its
    own (#1187): it leaves the draft as it was, and a new draft as of 2 April demands it (480.00 = 400.00 + 50.00 + 30.00) exactly
    when the selection reads it."""
    w = unscoped
    refund_without_a_year(w, '50.00', '2026-03-10')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert draft['principal_amount'] == '450.00'
        direction, amount, value_date, year, month = booked
        owner_payment(w, direction, amount, value_date, year=year, month=month)
        if refusal is not None:
            assert await refused(api, draft, MOVED) == moved_sentence(*refusal)
            return
        assert (await issue(api, draft))['principal_amount'] == '450.00'
        assert (await unscoped_draft(api, w, reference_date='2026-04-02'))['principal_amount'] == ('480.00' if read else '450.00')


async def test_the_period_of_an_owner_draft_without_a_scope_is_stored_in_its_columns_and_shown_nowhere(unscoped):
    """The period is internal: in `period_start` and `period_end` and nowhere in the items, never in the API, the frozen
    items an issued notice shows, or the notice's letter."""
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        row = {'id': uuid.UUID(draft['id'])}
        assert await _count(w, 'SELECT period_start::text || period_end::text FROM dunning_notice WHERE id=:id', row) == '2026-03-012026-03-31'
        assert await _count(w, "SELECT included_items->0 ? '_dunning_period' FROM dunning_notice WHERE id=:id", row) is False
        issued = await issue(api, draft)
        assert await _count(w, 'SELECT period_start::text || period_end::text FROM dunning_notice WHERE id=:id', row) == '2026-03-012026-03-31'
        stored_items = await _count(w, 'SELECT included_items FROM dunning_notice WHERE id=:id', row)
        for shown in (draft['included_items'], issued['included_items'], (await api.get(f"/api/dunning/{draft['id']}")).json()['included_items']):
            assert not any(key.startswith('_dunning') for row_ in shown for key in row_), shown
        assert 'period_start' not in draft and 'period_start' not in issued
        letter = build_dunning_html(DunningNotice(
            level=1, issue_date=date(2026, 3, 20), due_date=date(2026, 4, 3), principal_amount=Decimal('400.00'),
            fee_amount=Decimal('0.00'), total_amount=Decimal('400.00'), interest_amount=Decimal('0.00'),
            included_items=stored_items, status='issued'))
        assert '_dunning' not in letter and '2026-03-31' not in letter


async def test_a_draft_made_before_the_period_was_kept_reads_its_items_by_their_years_and_refuses_one_without_a_year(unscoped):
    """A draft made before the period was stored (no columns): its items with a year are read by those years as before, and
    an item without a year cannot say which payments the draft read, so that draft is made anew."""
    w = unscoped
    async with ownership_client(w) as api:
        march_only = await unscoped_draft(api, w)
        refund_without_a_year(w, '50.00', '2026-03-10')
        with_a_refund = await unscoped_draft(api, w)
        assert (march_only['principal_amount'], with_a_refund['principal_amount']) == ('400.00', '450.00')
        for draft in (with_a_refund, march_only):
            await mutate(text('UPDATE dunning_notice SET period_start=NULL, period_end=NULL WHERE id=:id'),
                         {'id': uuid.UUID(draft['id'])})
        assert await refused(api, with_a_refund, SCOPE_REQUIRED) == UNSCOPED_DRAFT_UNREADABLE
        # No item without a year: read over the year of March as before, so a payment still counts and nothing else does.
        owner_payment(w, 'IN', '100.00', '2026-03-10', year=2026, month=3)
        assert await refused(api, march_only, MOVED) == moved_sentence(f'{HAUSGELD} 03/2026', '400,00', '300,00')


# --- the columns of the period (#1070): what the database holds and what it freezes ---------------------------------------

@pytest.mark.parametrize('assignment,reason', [
    ("period_start='2026-03-01', period_end=NULL", 'both or neither'),
    ("period_start=NULL, period_end='2026-03-31'", 'both or neither'),
    ("period_start='2026-03-31', period_end='2026-03-01'", 'start <= end'),
])
async def test_a_period_that_is_half_stored_or_ends_before_it_starts_cannot_be_written(unscoped, assignment, reason):
    """A malformed period can no longer reach the reader: the CHECK holds both-or-neither and start <= end."""
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        with pytest.raises(DBAPIError, match='ck_dunning_notice_period'):
            await mutate(text(f'UPDATE dunning_notice SET {assignment} WHERE id=:id'), {'id': uuid.UUID(draft['id'])})
        # The period of the draft that was refused is still the one it was made for, and a one-day period is allowed.
        await mutate(text("UPDATE dunning_notice SET period_start='2026-03-31', period_end='2026-03-31' WHERE id=:id"),
                     {'id': uuid.UUID(draft['id'])})


@pytest.mark.parametrize('column,value', [('period_start', '2026-03-02'), ('period_end', '2026-04-30'),
                                          ('period_start', None)])
async def test_the_period_of_an_issued_notice_cannot_be_changed(unscoped, column, value):
    """GoBD: the period is frozen with the draft's items. The trigger refuses a change of either column on an issued
    notice like every other frozen column (a change of the other one to the same value is no change)."""
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        await issue(api, draft)
        both_null = ", period_end=NULL" if value is None else ''
        with pytest.raises(DBAPIError, match=f'Immutability: Cannot change {column} on issued dunning_notice'):
            await mutate(text(f'UPDATE dunning_notice SET {column}=:value{both_null} WHERE id=:id'),
                         {'id': uuid.UUID(draft['id']), 'value': date.fromisoformat(value) if value else None})
        assert await _count(w, 'SELECT period_start::text || period_end::text FROM dunning_notice WHERE id=:id',
                            {'id': uuid.UUID(draft['id'])}) == '2026-03-012026-03-31'


async def test_a_draft_in_an_accounting_scope_stores_no_period_of_its_own(owner_scopes):
    """It keeps its period in its scope context, the one place; the columns stay null."""
    ids = owner_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids)
        assert await _count(ids, 'SELECT period_start IS NULL AND period_end IS NULL FROM dunning_notice WHERE id=:id',
                            {'id': uuid.UUID(draft['id'])}) is True
        assert await _count(ids, 'SELECT period_start::text || period_end::text FROM dunning_scope_context WHERE dunning_notice_id=:id',
                            {'id': uuid.UUID(draft['id'])}) == '2025-02-012025-03-31'


# --- a draft that carried the period as a key before the upgrade (#1070) -------------------------------------------------

PERIOD_KEY = 'migrations.versions.0228_dunning_notice_period'


def _sync_engine():
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL

    return create_engine(MIGRATOR_SYNC_URL)


async def test_a_draft_that_carried_the_period_key_before_the_upgrade_is_issued_after_it_with_the_same_principal(unscoped):
    """The draft of 0227 kept its period as `_dunning_period` in its first item (with no columns): the upgrade moves it into
    the columns and takes it out of the items, and the draft is read over the same period as before. Two refunds without a
    year (50.00 valued 10.03., 30.00 valued 10.06.) make the period matter: read over the year, the account holds 80.00
    against the 50.00 the draft demanded."""
    import importlib

    w = unscoped
    refund_without_a_year(w, '50.00', '2026-03-10')
    refund_without_a_year(w, '30.00', '2026-06-10')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        assert draft['principal_amount'] == '450.00'
        row = {'id': uuid.UUID(draft['id'])}
        await mutate(text("""UPDATE dunning_notice SET period_start=NULL, period_end=NULL, included_items=jsonb_set(
            included_items, '{0,_dunning_period}', jsonb_build_object('start','2026-03-01','end','2026-03-31')) WHERE id=:id"""), row)
        engine = _sync_engine()
        try:
            with engine.begin() as connection:
                importlib.import_module(PERIOD_KEY).move_period_keys(connection)
        finally:
            engine.dispose()
        assert await _count(w, 'SELECT period_start::text || period_end::text FROM dunning_notice WHERE id=:id', row) == '2026-03-012026-03-31'
        assert await _count(w, "SELECT included_items->0 ? '_dunning_period' FROM dunning_notice WHERE id=:id", row) is False
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == ('450.00', draft['included_items'])


@pytest.mark.parametrize('stored', [
    "'\"not an object\"'::jsonb", "'{\"start\": \"2026-04-01\", \"end\": \"2026-03-01\"}'::jsonb",
    "'{\"start\": \"2026-13-45\", \"end\": \"2026-03-31\"}'::jsonb", "'{\"start\": \"2026-03-01\"}'::jsonb",
], ids=['not an object', 'ends before it starts', 'not a date', 'half a period'])
async def test_a_malformed_key_of_a_draft_does_not_stop_the_upgrade_and_leaves_the_draft_without_a_period(unscoped, stored):
    """A key that cannot be a period is not moved (nothing reads it), is removed with the others, and the upgrade goes on:
    the draft is then one made before the period was stored, read over the years of its items."""
    import importlib

    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        row = {'id': uuid.UUID(draft['id'])}
        await mutate(text(f"""UPDATE dunning_notice SET period_start=NULL, period_end=NULL, included_items=jsonb_set(
            included_items, '{{0,_dunning_period}}', {stored}) WHERE id=:id"""), row)
        engine = _sync_engine()
        try:
            with engine.begin() as connection:
                importlib.import_module(PERIOD_KEY).move_period_keys(connection)
        finally:
            engine.dispose()
        assert await _count(w, 'SELECT period_start IS NULL AND period_end IS NULL FROM dunning_notice WHERE id=:id', row) is True
        assert await _count(w, "SELECT included_items->0 ? '_dunning_period' FROM dunning_notice WHERE id=:id", row) is False
        assert (await issue(api, draft))['principal_amount'] == '400.00'


async def test_the_downgrade_writes_the_period_of_an_owner_draft_back_as_the_key_and_the_upgrade_moves_it_again(unscoped):
    """0228 down and up again over an owner draft: its first item holds the key as 0227 wrote it, no column exists, and
    the upgrade gives back the row it was, byte for byte (the other rows of the table are set aside by the rehearsal)."""
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
    row = {'id': uuid.UUID(draft['id'])}
    migration = importlib.import_module(PERIOD_KEY)
    engine = _sync_engine()
    try:
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            point = connection.begin_nested()
            try:
                connection.execute(text('CREATE TEMP TABLE dunning_0228_fixture AS SELECT * FROM dunning_notice WHERE id=:id'), row)
                # 0228 knows owner drafts: the draft of the unit is turned into the one of the owner the 0227 code made.
                connection.execute(text('UPDATE dunning_0228_fixture SET unit_id=NULL, owner_profile_id=CAST(:owner AS uuid), economic_plan_id=NULL'),
                                   {'owner': w['seller']})
                connection.execute(text('TRUNCATE public.dunning_notice CASCADE'))
                connection.execute(text('INSERT INTO dunning_notice SELECT * FROM dunning_0228_fixture'))
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                before = connection.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n'))
                assert before['period_start'] == '2026-03-01' and before['period_end'] == '2026-03-31'
                migration.downgrade()
                columns = connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name='dunning_notice' "
                                                 "AND column_name IN ('period_start','period_end')"))
                assert columns == 0
                assert connection.scalar(text("SELECT included_items->0->'_dunning_period' FROM dunning_notice")) == {
                    'start': '2026-03-01', 'end': '2026-03-31'}
                migration.upgrade()
                assert connection.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n')) == before
            finally:
                point.rollback()
    finally:
        engine.dispose()


@pytest.mark.parametrize('owner_scopes', [2026], indirect=True)
@pytest.mark.parametrize('amount,scope,payer,expected', [
    ('50.00', 'scope', 'profile', '0.00'),
    ('20.00', 'scope', 'profile', '30.00'),
    ('50.00', 'second_scope', 'profile', '50.00'),
    ('50.00', 'scope', 'other_owner', '50.00'),
])
async def test_a_plan_notice_and_monitor_count_repayment_after_its_year_within_the_same_scope_and_debtors(
        owner_scopes, amount, scope, payer, expected):
    ids = owner_scopes
    if payer == 'other_owner':
        await mutate(text("UPDATE ownership_history SET valid_to='2027-01-01' WHERE unit_id=:unit AND owner_profile_id=:profile"), ids)
        await mutate(text("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from) VALUES (:org,:unit,:other_owner,'2027-01-01')"), ids)
    period, reference = ('2026-01-01', '2026-12-31'), '2027-01-10'
    async with client(ids) as api:
        async def count():
            response = await api.get('/api/fristen', params={'reference_date': reference, 'accounting_scope_id': str(ids['scope'])})
            assert response.status_code == 200, response.text
            detail = next(row['detail'] for row in response.json() if row['kind'] == 'OFFENE_POSTEN')
            return int(re.match(r'(\d+) ', detail).group(1))

        baseline = await count()
        await book(ids, [{**pay('50.00', direction='OUT'), 'year': None, 'month': None, 'value_date': date(2026, 12, 20)}], {})
        draft = await prepare(api, ids, period=period, reference=reference)
        assert draft['principal_amount'] == '1250.00'
        assert await count() == baseline + 1
        await book(ids, [{**pay(amount, into=scope, owner=payer), 'year': None, 'month': None, 'value_date': date(2027, 1, 5)}], {})
        fresh = await prepare(api, ids, period=period, reference=reference)
        assert (fresh['principal_amount'], await count() - baseline) == (str(Decimal('1200.00') + Decimal(expected)), int(expected != '0.00'))
        assert [(row['due_date'], row['open_amount']) for row in fresh['included_items'] if row['period_year'] is None] == (
            [] if expected == '0.00' else [('2026-12-20', expected)])
        assert await count() == baseline + (expected != '0.00')
        if expected == '50.00':
            assert (await issue(api, draft))['principal_amount'] == '1250.00'
            fresh = await prepare(api, ids, period=period, reference=reference)
        else:
            assert await refusal_of(api, draft, MOVED) == moved_sentence(f'{HAUSGELD} (fällig am 20.12.2026)', '50,00', expected.replace('.', ','))
        assert (await issue(api, fresh))['principal_amount'] == fresh['principal_amount']

async def test_a_yearless_owner_refund_repaid_after_the_reference_date_refuses_a_stale_draft(unscoped):
    w = unscoped
    refund_without_a_year(w, '50.00', '2026-12-20')
    body = dict(unit_id=w['unit'], economic_plan_id=None, period_start='2026-12-01',
                period_end='2026-12-31', reference_date='2027-01-10')
    async with ownership_client(w) as api:
        draft = await api.post('/api/dunning/owner', json=body)
        assert draft.status_code == 201 and draft.json()['principal_amount'] == '50.00', draft.text
        owner_payment(w, 'IN', '50.00', '2027-01-12', year=None, month=None)
        fresh = await api.post('/api/dunning/owner', json=body)
        stale = await api.post(f"/api/dunning/{draft.json()['id']}/issue")
        assert (stale.status_code, fresh.status_code) == (409, 422), (stale.text, fresh.text)
        assert fresh.json()['detail'] == (
            'Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen Beträge.')
        assert stale.json()['detail']['code'] == 'dunning_principal_changed'


REFUND_PERIOD = ('2026-01-01', '2026-09-30')
REFUND_REFERENCE = '2026-10-01'
REFUND_DATES = dict(period_start=REFUND_PERIOD[0], period_end=REFUND_PERIOD[1], reference_date=REFUND_REFERENCE)


@pytest.mark.parametrize('owner_scopes', [(2026, 400)], indirect=True)
@pytest.mark.parametrize('september_paid,change,now', [
    (True, None, None),
    (False, None, None),
    (True, 'repayment', '0,00'),
    (True, 'reverse surplus', '100,00'),
], ids=['refund only', 'refund and unpaid September', 'refund repaid', 'surplus reversed'])
@pytest.mark.parametrize('scoped', [True, False], ids=['scoped', 'unscoped'])
async def test_a_plan_draft_rechecks_refund_surplus_from_months_outside_its_items(owner_scopes, unscoped, scoped, september_paid, change, now):
    ids = owner_scopes if scoped else unscoped
    booked = {}
    payments = [{**pay('450.00' if month == 3 else '400.00', month=month, label='march' if month == 3 else None),
                 'year': 2026, 'value_date': date(2026, month, 10)}
                for month in range(1, 10 if september_paid else 9)]
    payments.append({**pay('100.00', direction='OUT'), 'year': None, 'month': None, 'value_date': date(2026, 5, 15)})
    if scoped:
        await book(ids, payments, booked)
    else:
        for row in payments:
            payment_id = owner_payment(ids, row['direction'], row['amount'], row['value_date'].isoformat(),
                                       year=row['year'], month=row['month'])
            if row['label']:
                booked[row['label']] = payment_id
    async with (client(ids) if scoped else ownership_client(ids)) as api:
        draft = (await prepare(api, ids, period=REFUND_PERIOD, reference=REFUND_REFERENCE) if scoped else
                 await unscoped_draft(api, ids, **REFUND_DATES))
        principal = '50.00' if september_paid else '450.00'
        assert draft['principal_amount'] == principal
        assert [(row['period_month'], row['open_amount']) for row in draft['included_items']] == (
            [(None, '50.00')] if september_paid else [(None, '50.00'), (9, '400.00')])
        assert draft['included_items'][0]['due_date'] == '2026-05-15'
        if change == 'repayment':
            if scoped:
                await book(ids, [{**pay('50.00'), 'year': None, 'month': None, 'value_date': date(2026, 9, 15)}], booked)
            else:
                owner_payment(ids, 'IN', '50.00', '2026-09-15', year=None, month=None)
        elif change == 'reverse surplus':
            if scoped:
                await book(ids, [reverse('march'), {**pay('400.00', month=3), 'year': 2026,
                                                   'value_date': date(2026, 3, 10)}], booked)
            else:
                response = await api.post(f"/api/payments/{booked['march']}/reverse")
                assert response.status_code == 201, response.text
                owner_payment(ids, 'IN', '400.00', '2026-03-10', year=2026, month=3)
        if now is None:
            issued = await issue(api, draft)
            assert (issued['principal_amount'], issued['included_items']) == (principal, draft['included_items'])
        else:
            assert await refused(api, draft, MOVED) == moved_sentence(f'{HAUSGELD} (fällig am 15.05.2026)', '50,00', now)


@pytest.fixture
def account_reads(monkeypatch):
    """Record the money and period inputs of the two account engines, independent of order and payment-date display."""
    reads = []

    def inputs(charges, credits, as_of):
        return (Counter((c.period_year, c.period_month, c.payment_type, c.amount, c.due_date) for c in charges),
                Counter((p.payment_id, p.payment_type, p.direction, p.amount, p.period_year, p.period_month,
                         p.value_date) for p in credits), as_of)

    unit_account = payment_service.engine_unit_account
    dunning_account = payment_service.dunning_account
    select_period = payment_service.select_dunning_period

    def unit_spy(charges, credits, holdings, **kwargs):
        reads.append(('unit', inputs(charges, credits, kwargs['as_of']), kwargs['period']))
        return unit_account(charges, credits, holdings, **kwargs)

    def lease_spy(charges, credits, **kwargs):
        reads.append(('lease', inputs(charges, credits, kwargs['as_of'])))
        return dunning_account(charges, credits, **kwargs)

    def period_spy(result, period):
        reads.append(('period', period))
        return select_period(result, period)

    monkeypatch.setattr(payment_service, 'engine_unit_account', unit_spy)
    monkeypatch.setattr(payment_service, 'dunning_account', lease_spy)
    monkeypatch.setattr(payment_service, 'select_dunning_period', period_spy)
    return reads


async def assert_same_account(api, draft, reads):
    creation = reads[:]
    assert creation
    reads.clear()
    issued = await issue(api, draft)
    assert issued['principal_amount'] == draft['principal_amount']
    assert reads == creation


async def test_account_inputs_are_the_same_for_a_scoped_lease(two_scopes, account_reads):
    async with client(two_scopes) as api:
        draft = await tenant_prepare(api, two_scopes, period=('2025-02-01', '2025-03-31'))
        await assert_same_account(api, draft, account_reads)


async def test_account_inputs_are_the_same_for_an_unscoped_lease(rent_world, account_reads):
    async with api_client(rent_world) as api:
        lease, _ = await unscoped_lease(api, rent_world)
        draft = await _tenant_notice(api, rent_world, lease, *JANUARY)
        await assert_same_account(api, draft, account_reads)


async def test_account_inputs_are_the_same_for_a_scoped_owner_plan(owner_scopes, account_reads):
    async with client(owner_scopes) as api:
        draft = await prepare(api, owner_scopes)
        await assert_same_account(api, draft, account_reads)


async def test_account_inputs_are_the_same_for_scoped_levies_without_a_plan(levy_db, levy_fixture, account_reads):
    await _grant_levy_actor(levy_db, levy_fixture)
    async with levy_client(levy_fixture, 'actor') as api:
        await two_levies(api, levy_fixture)
        draft = await levy_draft(api, levy_fixture)
        await assert_same_account(api, draft, account_reads)


@pytest.mark.parametrize('with_plan', [True, False], ids=['with-plan', 'without-plan'])
async def test_account_inputs_are_the_same_for_an_unscoped_owner(unscoped, account_reads, with_plan):
    refund_without_a_year(unscoped, '50.00', '2026-03-10')
    async with ownership_client(unscoped) as api:
        draft = await unscoped_draft(api, unscoped, economic_plan_id=unscoped['plan'] if with_plan else None)
        await assert_same_account(api, draft, account_reads)


def refund_ledger(w, march):
    for month in range(1, 10):
        owner_payment(w, 'IN', march if month == 3 else '400.00', f'2026-{month:02d}-10', year=2026, month=month)
    refund_without_a_year(w, '100.00', '2026-05-15')


async def test_a_surplus_in_a_non_item_month_refuses_a_stale_unscoped_plan_draft(unscoped):
    w = unscoped
    refund_ledger(w, '400.00')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, **REFUND_DATES)
        assert draft['principal_amount'] == '100.00'
        owner_payment(w, 'IN', '50.00', '2026-03-10', year=2026, month=3)
        assert await refused(api, draft, MOVED) == moved_sentence(f'{HAUSGELD} (fällig am 15.05.2026)', '100,00', '50,00')
        fresh = await unscoped_draft(api, w, **REFUND_DATES)
        assert fresh['principal_amount'] == '50.00'
        assert (await issue(api, fresh))['principal_amount'] == '50.00'


async def test_an_unscoped_draft_without_a_plan_has_no_assigned_surplus_for_refunds(unscoped):
    w = unscoped
    refund_ledger(w, '450.00')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, economic_plan_id=None, **REFUND_DATES)
        assert draft['principal_amount'] == '100.00'
        assert await _count(w, 'SELECT economic_plan_id FROM dunning_notice WHERE id=:id', {'id': uuid.UUID(draft['id'])}) is None
        owner_payment(w, 'IN', '50.00', '2026-03-10', year=2026, month=3)
        assert (await issue(api, draft))['principal_amount'] == '100.00'
        fresh = await unscoped_draft(api, w, economic_plan_id=None, **REFUND_DATES)
        assert fresh['principal_amount'] == '100.00'
        assert (await issue(api, fresh))['principal_amount'] == '100.00'


async def test_an_unscoped_owner_plan_is_stored_internally_and_frozen_on_issue(unscoped, owner_scopes):
    w = unscoped
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w)
        row = {'id': uuid.UUID(draft['id'])}
        plan = uuid.UUID(w['plan'])
        assert await _count(w, 'SELECT economic_plan_id FROM dunning_notice WHERE id=:id', row) == plan
        with pytest.raises(DBAPIError, match='fk_dunning_notice_economic_plan'):
            await mutate(text('UPDATE dunning_notice SET economic_plan_id=:plan WHERE id=:id'),
                         {**row, 'plan': owner_scopes['plan']})
        issued = await issue(api, draft)
        stored_items = await _count(w, 'SELECT included_items FROM dunning_notice WHERE id=:id', row)
        fetched = (await api.get(f"/api/dunning/{draft['id']}")).json()
        for shown in (draft, issued, fetched):
            assert 'economic_plan_id' not in shown
            assert all('economic_plan_id' not in item and str(plan) not in str(item) for item in shown['included_items'])
        assert all('economic_plan_id' not in item and str(plan) not in str(item) for item in stored_items)
        letter = build_dunning_html(DunningNotice(
            level=1, issue_date=date(2026, 3, 20), due_date=date(2026, 4, 3), principal_amount=Decimal('400.00'),
            fee_amount=Decimal('0.00'), total_amount=Decimal('400.00'), interest_amount=Decimal('0.00'),
            included_items=stored_items, status='issued', economic_plan_id=plan))
        assert 'economic_plan_id' not in letter and str(plan) not in letter
        with pytest.raises(DBAPIError, match='Immutability: Cannot change economic_plan_id on issued dunning_notice'):
            await mutate(text('UPDATE dunning_notice SET economic_plan_id=NULL WHERE id=:id'), row)
        assert await _count(w, 'SELECT economic_plan_id FROM dunning_notice WHERE id=:id', row) == plan


async def test_a_scoped_plan_stays_in_the_scope_context(owner_scopes):
    async with client(owner_scopes) as api:
        draft = await prepare(api, owner_scopes)
        row = {'id': uuid.UUID(draft['id'])}
        assert await _count(owner_scopes, 'SELECT economic_plan_id FROM dunning_notice WHERE id=:id', row) is None
        assert await _count(owner_scopes, 'SELECT economic_plan_id FROM dunning_scope_context WHERE dunning_notice_id=:id',
                            row) == owner_scopes['plan']


async def test_a_tenant_notice_cannot_store_a_plan(rent_world, unscoped):
    async with api_client(rent_world) as api:
        lease, _ = await unscoped_lease(api, rent_world)
        draft = await _tenant_notice(api, rent_world, lease, *JANUARY)
        row = {'id': uuid.UUID(draft['id']), 'plan': uuid.UUID(unscoped['plan'])}
        assert await _count(rent_world, 'SELECT economic_plan_id FROM dunning_notice WHERE id=:id', row) is None
        with pytest.raises(DBAPIError, match='ck_dunning_notice_plan_unit'):
            await mutate(text('UPDATE dunning_notice SET economic_plan_id=:plan WHERE id=:id'), row)


PLAN_MIGRATION = 'migrations.versions.0249_dunning_notice_plan'


async def test_a_legacy_unscoped_draft_stays_plan_less_through_the_upgrade(unscoped):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    w = unscoped
    refund_ledger(w, '450.00')
    async with ownership_client(w) as api:
        draft = await unscoped_draft(api, w, economic_plan_id=None, **REFUND_DATES)
        assert draft['principal_amount'] == '100.00'
        row = {'id': uuid.UUID(draft['id'])}
        migration = importlib.import_module(PLAN_MIGRATION)
        engine = _sync_engine()
        try:
            with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
                point = connection.begin_nested()
                try:
                    connection.execute(text('CREATE TEMP TABLE legacy_draft AS SELECT * FROM dunning_notice WHERE id=:id'), row)
                    connection.execute(text('TRUNCATE public.dunning_notice CASCADE'))
                    connection.execute(text('INSERT INTO dunning_notice SELECT * FROM legacy_draft'))
                    connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                    original = connection.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n'))
                    migration.downgrade()
                    function_sql = text("SELECT pg_get_functiondef('trg_dunning_notice_immutability()'::regprocedure)")
                    before = connection.scalar(function_sql)
                    legacy = connection.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n'))
                    assert 'economic_plan_id' not in legacy
                    migration.upgrade()
                    assert connection.scalar(text('SELECT to_jsonb(n) FROM dunning_notice n')) == {**legacy, 'economic_plan_id': None} == original
                    migration.downgrade()
                    assert connection.scalar(function_sql) == before
                finally:
                    point.rollback()
        finally:
            engine.dispose()
        assert (await issue(api, draft))['principal_amount'] == '100.00'


@pytest.mark.parametrize('cancelled', [False, True], ids=['issued', 'cancelled'])
async def test_downgrade_refuses_to_lose_a_frozen_plan(unscoped, cancelled):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    async with ownership_client(unscoped) as api:
        draft = await unscoped_draft(api, unscoped)
        if not cancelled:
            await issue(api, draft)
    row = {'id': uuid.UUID(draft['id'])}
    migration = importlib.import_module(PLAN_MIGRATION)
    engine = _sync_engine()
    try:
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            point = connection.begin_nested()
            try:
                connection.execute(text('CREATE TEMP TABLE frozen_plan AS SELECT * FROM dunning_notice WHERE id=:id'), row)
                connection.execute(text('TRUNCATE public.dunning_notice CASCADE'))
                connection.execute(text('INSERT INTO dunning_notice SELECT * FROM frozen_plan'))
                if cancelled:
                    connection.execute(text('UPDATE dunning_notice SET cancelled_at=now() WHERE id=:id'), row)
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                with pytest.raises(DBAPIError, match='Cannot downgrade 0249'):
                    with connection.begin_nested():
                        migration.downgrade()
            finally:
                point.rollback()
    finally:
        engine.dispose()
