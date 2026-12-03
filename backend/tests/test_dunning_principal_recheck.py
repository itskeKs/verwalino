"""A draft's open principal is compared with the current open item when its notice is issued (#973).

A draft freezes the open principal of its items. Issuing it reads the lease's account again (as of the draft's own issue
date) and compares the open principal of every item with the open item the account holds now, Soll and Ist: when any
differs, whatever caused it (a payment, a refund, a Storno, a rent change, a lease that ends), the issue is refused with
a code and a German sentence that names the item, the amount demanded and the amount open now, and the user makes the
draft again (owner decision of 2026-12-01, option B). Where nothing can be assigned to make the same draft issuable (the
account holds no single position for an item, or the unscoped read of the draft is refused for good) the sentence asks
for a new draft under a code of its own; where an assignment would do, the read's own sentence names it, and what has no
sentence says that the open assignments have to be done first (owner decision of 2026-12-03). Unknown is neither zero nor
unchanged. Fees and interest are not looked at again.

Tenant drafts only; an owner draft keeps issuing as it did (#1065).
"""
import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.rbac import ScopeCapability
from app.repositories.payment_repo import SCOPE_REQUIRED_MESSAGE
from app.services.authorization_service import AuthorizationService
from app.services.dunning_service import DunningService
from app.services.financial_scope_service import ScopeRequired
from app.services.payment_service import PaymentService
from tests.conftest import MIGRATOR_URL
from tests.test_dunning_level_across_scopes import issue, prepare, two_scopes as two_scopes
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m7_dunning import (
    JANUARY, _escalation_account, _escalation_lease, _grant_levy_actor, _issue_notice, _pay_rent, _tenant_notice,
)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_scoped_account_statements import add_payments, client, mutate
from tests.test_special_levy import client as levy_client, create, levy_db as levy_db, levy_fixture as levy_fixture

pytestmark = pytest.mark.asyncio

MOVED, MISSING, UNKNOWN, SCOPE_REQUIRED = (
    'dunning_principal_changed', 'dunning_item_missing', 'dunning_payments_unknown', 'dunning_scope_required')
UNCLASSIFIED_ACCOUNT, UNCLASSIFIED_INPUTS = 'SCOPE_ACCOUNT_UNCLASSIFIED', 'SCOPE_INPUTS_UNCLASSIFIED'
ASK_FOR_A_NEW_DRAFT = 'Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.'
OPEN_ASSIGNMENTS_FIRST = (
    'Die Mahnung kann nicht ausgegeben werden, weil sich die Zahlungen seit dem Anlegen des Entwurfs nicht sicher lesen '
    'lassen. Erledigen Sie zuerst die offenen Zuordnungen unter „Berechtigungen“ → „Bestand prüfen“ und geben Sie die '
    'Mahnung danach erneut aus.')
UNSCOPED_DRAFT_UNREADABLE = (
    'Dieser Entwurf wurde ohne Abrechnungskreis angelegt, seine Zahlungen lassen sich jetzt aber nicht mehr sicher lesen. '
    f'{ASK_FOR_A_NEW_DRAFT}')
UNCLASSIFIED_ACCOUNT_SENTENCE = (
    'Das Bankkonto „Ungebunden“ hat noch keinen Abrechnungskreis. Ordnen Sie ihm unter „Bankkonten“ einen Abrechnungskreis '
    'zu (nur Inhaber/Admin); danach kann dieser Abrechnungskreis berechnet werden.')
UNCLASSIFIED_INPUTS_SENTENCE = (
    'Für dieses Objekt gibt es noch Zahlungen, Kosten, Abrechnungen oder Wirtschaftspläne ohne Abrechnungskreis. '
    'Prüfen Sie diese unter „Berechtigungen“ → „Bestand prüfen“, bevor dieser Abrechnungskreis berechnet wird.')
AFTER = date(2025, 12, 15)  # the value date of a payment booked after the draft: inside both scopes' periods
FEBRUARY = ('2025-02-01', '2025-02-28')  # 500.00 rent and 100.00 advance owed; June's surplus settles January's rent


WHOLE_MONTHS = 'Wählen Sie dabei als Zeitraum ganze Monate.'


def way_out(unscoped):
    """A draft without an Abrechnungskreis is told to choose whole months on top of the new draft; a scoped one is not."""
    return f'{ASK_FOR_A_NEW_DRAFT} {WHOLE_MONTHS}' if unscoped else ASK_FOR_A_NEW_DRAFT


def moved_sentence(item, was, now, *, unscoped=False):
    return ('Die Mahnung stimmt nicht mit dem Mietkonto überein: '
            f'Sie fordert für {item} {was} €, im Mietkonto sind dafür {now} € offen. {way_out(unscoped)}')


def missing_sentence(item, was, *, unscoped=False):
    return ('Die Mahnung stimmt nicht mit dem Mietkonto überein: '
            f'Sie fordert für {item} {was} €, dafür gibt es im Mietkonto keine eindeutige Position. {way_out(unscoped)}')


async def refusal_of(api, notice, code):
    """The draft's issue answer: a 409 with the code and a German sentence."""
    response = await api.post(f"/api/dunning/{notice['id']}/issue")
    assert response.status_code == 409, response.text
    detail = response.json()['detail']
    assert detail['code'] == code, detail
    return detail['message']


async def untouched(api, notice):
    """The draft is still a draft and holds the figures it was made with."""
    after = (await api.get(f"/api/dunning/{notice['id']}")).json()
    assert (after['status'], after['principal_amount'], after['total_amount'], after['included_items']) == (
        'draft', notice['principal_amount'], notice['total_amount'], notice['included_items'])


async def refused(api, notice, code):
    message = await refusal_of(api, notice, code)
    await untouched(api, notice)
    return message


# --- the ledger events between the draft and the issue (a scoped lease) ----------------------------------------------

def pay(amount, *, month=2, into='second_scope', type='KALTMIETE', lease='lease', direction='IN', label=None):
    """A booked payment of a month of 2025, into the account of a scope; `label` lets a later event reverse it."""
    return {'amount': amount, 'month': month, 'into': into, 'type': type, 'lease': lease, 'direction': direction,
            'label': label}


def reverse(label):
    return {'reverse': label}


def lease(statement):
    """A change of the lease record between the draft and the issue (the one lease of the scoped fixture)."""
    return {'sql': f'UPDATE lease_agreement SET {statement} WHERE id=:lease'}


async def mark_reversed(original, storno):
    """The one change a booked payment allows: the pointer to its Storno (the write guards are off, as in the fixtures)."""
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text('ALTER TABLE payment DISABLE TRIGGER USER'))
            await connection.execute(text('UPDATE payment SET reversed_by_id=:storno WHERE id=:original'),
                                     {'storno': storno, 'original': original})
            await connection.execute(text('ALTER TABLE payment ENABLE TRIGGER USER'))
    finally:
        await engine.dispose()


async def book(ids, events, booked, value_date):
    banks = {'scope': ids['bank'], 'second_scope': ids['second_bank']}
    for event in events:
        if 'sql' in event:
            await mutate(text(event['sql']), ids)
            continue
        if 'reverse' in event:
            original = booked[event['reverse']]
            storno = uuid.uuid4()
            await add_payments(ids, {**original, 'id': storno, 'reverses': original['id'],
                                     'direction': 'OUT' if original['direction'] == 'IN' else 'IN'})
            await mark_reversed(original['id'], storno)
            continue
        row = {'id': uuid.uuid4(), 'amount': event['amount'], 'direction': event['direction'], 'type': event['type'],
               'month': event['month'], 'scope': ids[event['into']], 'bank': banks[event['into']],
               'lease': ids[event['lease']], 'value_date': value_date}
        await add_payments(ids, row)
        if event['label']:
            booked[event['label']] = row


# What a draft of February 2025 (as of 15 January 2026) finds when it is issued, in the order the events happened. The
# draft owes February's rent (500.00) and advance (100.00), so 600.00 when nothing was paid. Every figure is written by
# hand from the rule: open principal = the Soll of the lease account now less the Ist now, compared with the draft's;
# the booked payments that are not reversed and no reversal count, a refund counts negative, a payment of another
# lease or another month is no Ist of the item, and what a month was paid beyond its Soll settles another month of its
# year (#806), so the item itself holds its Soll. A rent change or the end of the lease moves the Soll: February is
# shared by days (the lease of 15 of 28 days: 500.00 x 15 / 28 = 267.86 and 100.00 x 15 / 28 = 53.57, half up).
#   before / after: the events before the draft was made and between the draft and the issue
#   drafted: the principal of the draft; moved: (item, open amount of the draft, open amount now) when the issue is
#   refused; again: the principal of the draft the user makes next
CASES = {
    'nothing happens': dict(after=[], drafted='600.00'),
    'the rent is paid in full': dict(
        after=[pay('500.00')], drafted='600.00', moved=('Kaltmiete 02/2025', '500,00', '0,00'), again='100.00'),
    'the rent is paid in part': dict(
        after=[pay('200.00')], drafted='600.00', moved=('Kaltmiete 02/2025', '500,00', '300,00'), again='400.00'),
    'the advance is paid in full': dict(
        after=[pay('100.00', type='NK_VORAUSZAHLUNG')], drafted='600.00',
        moved=('Betriebskosten-Vorauszahlung 02/2025', '100,00', '0,00'), again='500.00'),
    'the rent is overpaid and the surplus settles another month': dict(
        after=[pay('700.00')], drafted='600.00', moved=('Kaltmiete 02/2025', '500,00', '0,00'), again='100.00'),
    'a payment is booked and reversed': dict(after=[pay('500.00', label='p'), reverse('p')], drafted='600.00'),
    'a chain of payments and reversals': dict(after=[
        pay('500.00', label='p'), reverse('p'), pay('500.00', label='q'), reverse('q'),
        pay('200.00', label='r'), reverse('r')], drafted='600.00'),
    'the payment of the draft is reversed and booked again': dict(
        before=[pay('200.00', label='p')], after=[reverse('p'), pay('200.00')], drafted='400.00'),
    'the payment of the draft is reversed afterwards': dict(
        before=[pay('200.00', label='p')], after=[reverse('p')], drafted='400.00',
        moved=('Kaltmiete 02/2025', '300,00', '500,00'), again='600.00'),
    'a refund makes the open amount larger': dict(
        before=[pay('300.00')], after=[pay('100.00', direction='OUT')], drafted='300.00',
        moved=('Kaltmiete 02/2025', '200,00', '300,00'), again='400.00'),
    'the rent of another month is paid': dict(after=[pay('500.00', month=3)], drafted='600.00'),
    # The Soll the lease account holds now decides, not the Soll the draft froze: the rent changed or the lease ends.
    # The fixture's two payments of June (100.00 and 900.00 for a month that owes 500.00) are a surplus of 500.00 that
    # settles January (#806). A rent lowered to 450.00 makes the surplus 550.00: it settles January (450.00) and 100.00
    # of February, so the open rent of February is 350.00, not 450.00 (and 150.00 after a payment of 200.00 before the
    # draft). A lease that ends on 15 February owes 267.86 of February's rent (500.00 x 15 / 28), which the surplus
    # settles in full: 0.00 open of the rent, and 53.57 of the advance (100.00 x 15 / 28).
    'the rent is raised': dict(
        after=[lease('base_rent=600.00')], drafted='600.00',
        moved=('Kaltmiete 02/2025', '500,00', '600,00'), again='700.00'),
    'the rent is lowered and a payment of another month now covers part of February': dict(
        after=[lease('base_rent=450.00')], drafted='600.00',
        moved=('Kaltmiete 02/2025', '500,00', '350,00'), again='450.00'),
    'the rent is lowered after a payment': dict(
        before=[pay('200.00')], after=[lease('base_rent=450.00')], drafted='400.00',
        moved=('Kaltmiete 02/2025', '300,00', '150,00'), again='250.00'),
    'the lease ends inside the month': dict(
        after=[lease("valid_to='2025-02-16'")], drafted='600.00',
        moved=('Kaltmiete 02/2025', '500,00', '0,00'), again='53.57'),
    # Soll and Ist moved by the same amount: the open amount is the one the draft demanded, and only that is compared.
    'the rent is raised by what is paid more': dict(
        after=[lease('base_rent=600.00'), pay('100.00')], drafted='600.00'),
    # The debt belongs to the lease, whichever scope's account received the money (#803): a payment of the draft's own
    # lease counts from the sibling scope's account and the other way round; another lease of the same property and
    # tenant never counts.
    'the sibling scope receives the rent of the lease': dict(
        draft_in='scope', after=[pay('500.00', into='second_scope')], drafted='600.00',
        moved=('Kaltmiete 02/2025', '500,00', '0,00'), again='100.00'),
    'the draft scope receives the rent of the lease': dict(
        draft_in='second_scope', after=[pay('500.00', into='scope')], drafted='600.00',
        moved=('Kaltmiete 02/2025', '500,00', '0,00'), again='100.00'),
    'another lease of the tenant is paid in either scope': dict(
        after=[pay('500.00', lease='excluded_lease', into='second_scope'),
               pay('500.00', lease='excluded_lease', into='scope')], drafted='600.00'),
    'another lease of the tenant is paid in either scope, draft of the second scope': dict(
        draft_in='second_scope', after=[pay('500.00', lease='excluded_lease', into='second_scope'),
                                        pay('500.00', lease='excluded_lease', into='scope')], drafted='600.00'),
}


@pytest.mark.parametrize('name', CASES)
async def test_a_draft_is_issued_only_while_the_paid_amounts_it_was_made_with_still_hold(two_scopes, name):
    case, ids, booked = CASES[name], two_scopes, {}
    await book(ids, case.get('before', []), booked, date(2025, 2, 10))
    async with client(ids) as api:
        draft = await prepare(api, ids, case.get('draft_in', 'scope'), period=FEBRUARY)
        assert draft['principal_amount'] == case['drafted']
        await book(ids, case['after'], booked, AFTER)
        if 'moved' not in case:
            issued = await issue(api, draft)
            # Nothing the draft demanded moved: it is issued as it was drafted, frozen with the same figures.
            assert (issued['status'], issued['level'], issued['principal_amount'], issued['total_amount'],
                    issued['included_items']) == (
                'issued', draft['level'], draft['principal_amount'], draft['total_amount'], draft['included_items'])
            return
        assert await refused(api, draft, MOVED) == moved_sentence(*case['moved'])
        # The draft made again demands what is owed now, and issues.
        again = await prepare(api, ids, case.get('draft_in', 'scope'), period=FEBRUARY)
        assert again['principal_amount'] == case['again']
        assert (await issue(api, again))['principal_amount'] == case['again']


async def test_a_part_month_draft_demands_its_own_soll_and_still_issues_when_nothing_was_paid(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        # 10 February to 20 March 2025: 19 of 28 days of February and 20 of 31 days of March, each month's rent
        # (500.00) and advance (100.00) shared by its days and rounded half up to the cent: 339.29 + 67.86 for February
        # and 322.58 + 64.52 for March, 794.25 in all. The Soll is the draft's; the ledger of the whole month holds none
        # of it paid.
        draft = await prepare(api, ids, 'scope', period=('2025-02-10', '2025-03-20'))
        assert [(row['period_month'], row['payment_type'], row['soll']) for row in draft['included_items']] == [
            (2, 'KALTMIETE', '339.29'), (2, 'NK_VORAUSZAHLUNG', '67.86'),
            (3, 'KALTMIETE', '322.58'), (3, 'NK_VORAUSZAHLUNG', '64.52')]
        assert draft['principal_amount'] == '794.25'
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == ('794.25', draft['included_items'])


async def test_a_part_month_draft_names_the_open_amount_of_its_own_soll_after_a_payment(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=('2025-02-10', '2025-03-20'))
        await book(ids, [pay('100.00')], {}, AFTER)
        # 339.29 owed for the days of February less 100.00 paid; not the 400.00 that the whole month would leave.
        assert await refused(api, draft, MOVED) == (
            'Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für Kaltmiete 02/2025 339,29 €, '
            'im Mietkonto sind dafür 239,29 € offen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.')


# --- the paid amounts cannot be read safely: unknown --------------------------------------------------------------

async def add_unbound_account(ids):
    """A bank account of the property that belongs to no accounting scope: an input that no scope has classified."""
    ids['stray'] = uuid.uuid4()
    await mutate(text("INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban) "
        "VALUES (:stray,:org,:property,'LAUFEND','Ungebunden','DE89370400440532013000')"), ids)


async def test_an_unclassified_account_is_refused_with_the_sentence_that_names_it_until_the_assignment_is_done(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=FEBRUARY)
        await add_unbound_account(ids)
        # The read's own sentence is the most precise one: it names the account and where it is assigned.
        refusal = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert refusal.status_code == 409, refusal.text
        assert refusal.json()['detail'] == {'code': UNCLASSIFIED_ACCOUNT, 'message': UNCLASSIFIED_ACCOUNT_SENTENCE}
        await untouched(api, draft)
        # The assignment is done (the account belongs to the other scope now): the same draft issues as it was drafted.
        await mutate(text("INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by) "
            "VALUES (:org,:property,:second_scope,:stray,'REVIEWED','Assignment done',:actor)"), ids)
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == (draft['principal_amount'], draft['included_items'])


async def test_a_position_the_ledger_no_longer_holds_asks_for_a_new_draft_not_for_an_assignment(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=FEBRUARY)
        # The lease ends before February 2025: neither a Soll nor a payment of that month is in the ledger any more, and
        # no assignment brings it back: the sentence names the item and asks for a new draft.
        await mutate(text("UPDATE lease_agreement SET valid_to='2025-02-01' WHERE id=:lease"), ids)
        assert await refused(api, draft, MISSING) == missing_sentence('Kaltmiete 02/2025', '500,00')


async def test_an_issuer_who_may_not_read_the_scope_gets_the_unknown_sentence(two_scopes, monkeypatch):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=FEBRUARY)
        original = AuthorizationService.require

        async def without_read(self, scope_id, capability):
            if capability == ScopeCapability.READ:
                raise HTTPException(404, 'Accounting scope not accessible')
            return await original(self, scope_id, capability)

        with monkeypatch.context() as patch:
            patch.setattr(AuthorizationService, 'require', without_read)
            assert await refusal_of(api, draft, UNKNOWN) == OPEN_ASSIGNMENTS_FIRST
        await untouched(api, draft)


# --- a tenant draft without an accounting scope --------------------------------------------------------------------

async def unscoped_lease(api, w, number='Pr 1'):
    return await _escalation_lease(api, w, 'hidden_property', number), await _escalation_account(api, w, 'hidden_property')


@pytest.mark.parametrize('paid,now,again', [('300.00', '400,00', '400.00'), ('700.00', '0,00', None)])
async def test_a_payment_after_the_draft_refuses_the_issue_of_a_tenant_without_a_scope(rent_world, paid, now, again):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        assert (draft['principal_amount'], draft['total_amount']) == ('700.00', '700.00')
        await _pay_rent(api, w, lease, account, 1, '2026-03-01', paid)
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '700,00', now, unscoped=True)
        fresh = await api.post('/api/dunning/tenant', json={
            'tenant_profile_id': str(w['tenant']), 'lease_agreement_id': str(lease),
            'period_start': '2026-01-01', 'period_end': '2026-01-31', 'reference_date': '2026-03-05'})
        if again is None:
            assert fresh.status_code == 422, fresh.text
            return
        assert (fresh.status_code, fresh.json()['principal_amount']) == (201, again), fresh.text
        await _issue_notice(api, fresh.json()['id'])


async def test_a_tenant_draft_without_a_scope_issues_as_drafted_when_nothing_was_paid(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        response = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert response.status_code == 200, response.text
        issued = response.json()
        assert (issued['status'], issued['level'], issued['principal_amount'], issued['total_amount'],
                issued['included_items']) == (
            'issued', draft['level'], draft['principal_amount'], draft['total_amount'], draft['included_items'])


PART_MONTHS = ('2026-01-15', '2026-02-10', '2026-03-05')  # 17 of 31 days of 700.00 = 383.87; 10 of 28 days = 250.00


@pytest.mark.parametrize('paid,now', [(None, '700,00'), ('100.00', '600,00')])
async def test_a_part_month_draft_without_a_scope_is_refused_because_its_account_shows_the_month_whole(rent_world, paid, now):
    """A draft without a scope stores no period, so it is read over whole calendar years: the month it cut is whole there.

    Accepted consequence of the rule "refuse on any difference" (#973): nothing moved, and the draft is refused all the
    same, naming the day-accurate part it demanded and the whole month the account holds. The sentence claims no change
    since the draft was made (there was none) and tells the user to make the draft anew over whole months, the default
    of the page, which a draft without an accounting scope is read over and so issues.
    """
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *PART_MONTHS)
        assert (draft['principal_amount'], [row['soll'] for row in draft['included_items']]) == (
            '633.87', ['383.87', '250.00'])
        if paid is not None:
            await _pay_rent(api, w, lease, account, 1, '2026-03-01', paid)
        assert await refused(api, draft, MOVED) == (
            'Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für Kaltmiete 01/2026 383,87 €, '
            f'im Mietkonto sind dafür {now} € offen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu. '
            'Wählen Sie dabei als Zeitraum ganze Monate.')


async def test_a_draft_without_a_scope_that_cut_only_its_last_month_is_refused_and_the_whole_months_issue(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        # 1 to 20 January: 20 of 31 days of 700.00 = 451.61 (half up); the account holds the whole 700.00 of January.
        draft = await _tenant_notice(api, w, lease, '2026-01-01', '2026-01-20', '2026-02-20')
        assert draft['principal_amount'] == '451.61'
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '451,61', '700,00', unscoped=True)
        # The draft over the whole month demands what the account holds and is issued.
        whole = await _tenant_notice(api, w, lease, *JANUARY)
        assert whole['principal_amount'] == '700.00'
        await _issue_notice(api, whole['id'])


async def test_a_payment_that_was_reversed_before_the_issue_changes_nothing_without_a_scope(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        for amount in ('700.00', '300.00'):
            payment = await _pay_rent(api, w, lease, account, 1, '2026-03-01', amount)
            storno = await api.post(f'/api/payments/{payment}/reverse')
            assert storno.status_code == 201, storno.text
        await _issue_notice(api, draft['id'])
        # The payment that stays counts.
        draft = await _tenant_notice(api, w, lease, '2026-02-01', '2026-02-28', '2026-03-20')
        await _pay_rent(api, w, lease, account, 2, '2026-03-21', '700.00')
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 02/2026', '700,00', '0,00', unscoped=True)


async def test_an_item_whose_due_date_moved_is_not_refused_when_its_open_amount_did_not(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        body = {'tenant_profile_id': str(w['tenant']), 'lease_agreement_id': str(lease), 'period_start': '2026-01-01',
                'period_end': '2026-01-31', 'reference_date': '2026-01-07'}
        # The rent of January falls due on the third working day: 6 January, the day after 5 January; 1 January is a
        # holiday. It is overdue on 7 January.
        draft = await api.post('/api/dunning/tenant', json=body)
        assert (draft.status_code, draft.json()['principal_amount']) == (201, '700.00'), draft.text
        # In Bavaria 6 January (Epiphany) is a holiday too, so the rent falls due on 7 January and is not overdue on it.
        await mutate(text("UPDATE property SET federal_state='BY' WHERE id=:hidden_property"), w)
        assert (await api.post('/api/dunning/tenant', json=body)).status_code == 422
        # Only the principal is compared: the draft that was made before is issued as it was.
        await _issue_notice(api, draft.json()['id'])


async def test_a_position_the_ledger_no_longer_holds_asks_for_a_new_draft_without_a_scope(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, '2026-02-01', '2026-02-28', '2026-03-20')
        await mutate(text("UPDATE lease_agreement SET valid_to='2026-02-01' WHERE id=:lease"), {**w, 'lease': lease})
        assert await refused(api, draft, MISSING) == (
            'Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für Kaltmiete 02/2026 700,00 €, '
            'dafür gibt es im Mietkonto keine eindeutige Position. Löschen Sie diesen Entwurf und erstellen Sie die '
            'Mahnung neu. Wählen Sie dabei als Zeitraum ganze Monate.')


# The Soll the lease account holds now decides, not the one the draft froze: a rent change or the end of the lease
# after the draft refuses the issue although nothing was paid (the probes of the review of #1066, written by hand: the
# January rent is 700.00; 500.00 is the new rent; the lease ends on 16 January, 16 of 31 days: 700.00 x 16 / 31 = 361.29).
@pytest.mark.parametrize('change,now,again', [
    ({'base_rent': '500.00'}, '500,00', '500.00'),
    ({'valid_to': '2026-01-16'}, '361,29', '361.29'),
], ids=['the rent is lowered', 'the lease ends inside the month'])
async def test_a_change_of_the_lease_after_the_draft_refuses_the_issue_of_a_tenant_without_a_scope(
        rent_world, change, now, again):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        assert (draft['principal_amount'], draft['total_amount']) == ('700.00', '700.00')
        changed = await api.patch(f'/api/leases/{lease}', json=change)
        assert changed.status_code == 200, changed.text
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '700,00', now, unscoped=True)
        fresh = await _tenant_notice(api, w, lease, *JANUARY)
        assert fresh['principal_amount'] == again
        await _issue_notice(api, fresh['id'])


async def test_a_rent_change_that_a_payment_met_leaves_the_draft_of_a_tenant_without_a_scope_as_it_was(rent_world):
    """Soll and Ist moved by the same amount: the open amount is the one demanded, so the issue works."""
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        changed = await api.patch(f'/api/leases/{lease}', json={'base_rent': '800.00'})
        assert changed.status_code == 200, changed.text
        await _pay_rent(api, w, lease, account, 1, '2026-02-10', '100.00')
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        assert (issued.json()['principal_amount'], issued.json()['included_items']) == (
            '700.00', draft['included_items'])


# What the read of the ledger refuses with, told by the structure of the refusal and never by its sentence. A refusal that
# carries one of the codes of unclassified inputs already says what to assign and where, so it is passed on unchanged.
# Any other refusal of an unscoped draft cannot be undone by an assignment (the draft has no scope to give the read), so
# the draft is made anew; any other refusal of a scoped one leaves the paid amounts unknown until the open assignments
# are done.
ACCOUNT_REFUSAL = HTTPException(409, {'code': UNCLASSIFIED_ACCOUNT, 'message': UNCLASSIFIED_ACCOUNT_SENTENCE})
INPUTS_REFUSAL = HTTPException(409, {'code': UNCLASSIFIED_INPUTS, 'message': UNCLASSIFIED_INPUTS_SENTENCE})
NO_ACCESS = HTTPException(404, 'Complete report sources not accessible')
PLAIN_WALL = HTTPException(409, SCOPE_REQUIRED_MESSAGE)
UNSCOPED_READS = [
    pytest.param(NO_ACCESS, SCOPE_REQUIRED, UNSCOPED_DRAFT_UNREADABLE, id='no access'),
    pytest.param(ScopeRequired(), SCOPE_REQUIRED, UNSCOPED_DRAFT_UNREADABLE, id='scope required'),
    pytest.param(PLAIN_WALL, SCOPE_REQUIRED, UNSCOPED_DRAFT_UNREADABLE, id='wall of the payments'),
    pytest.param(ACCOUNT_REFUSAL, UNCLASSIFIED_ACCOUNT, UNCLASSIFIED_ACCOUNT_SENTENCE, id='unclassified account'),
    pytest.param(INPUTS_REFUSAL, UNCLASSIFIED_INPUTS, UNCLASSIFIED_INPUTS_SENTENCE, id='unclassified inputs'),
]
SCOPED_READS = [
    pytest.param(NO_ACCESS, UNKNOWN, OPEN_ASSIGNMENTS_FIRST, id='no access'),
    pytest.param(ScopeRequired(), UNKNOWN, OPEN_ASSIGNMENTS_FIRST, id='scope required'),
    pytest.param(ACCOUNT_REFUSAL, UNCLASSIFIED_ACCOUNT, UNCLASSIFIED_ACCOUNT_SENTENCE, id='unclassified account'),
    pytest.param(INPUTS_REFUSAL, UNCLASSIFIED_INPUTS, UNCLASSIFIED_INPUTS_SENTENCE, id='unclassified inputs'),
]


def refusing(refusal):
    async def refuse(*args, **kwargs):
        raise refusal

    return refuse


@pytest.mark.parametrize('refusal,code,sentence', UNSCOPED_READS)
async def test_whatever_refusal_the_ledger_gives_an_unscoped_draft_is_told_by_its_structure(
        rent_world, monkeypatch, refusal, code, sentence):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        with monkeypatch.context() as patch:
            patch.setattr(PaymentService, 'account_statement_for_lease', refusing(refusal))
            assert await refusal_of(api, draft, code) == sentence
        await untouched(api, draft)


@pytest.mark.parametrize('refusal,code,sentence', SCOPED_READS)
async def test_whatever_refusal_the_ledger_gives_a_scoped_draft_is_told_by_its_structure(
        two_scopes, monkeypatch, refusal, code, sentence):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=FEBRUARY)
        with monkeypatch.context() as patch:
            patch.setattr(PaymentService, 'account_statement_for_lease', refusing(refusal))
            assert await refusal_of(api, draft, code) == sentence
        await untouched(api, draft)


# --- organization isolation and owner drafts -----------------------------------------------------------------------

async def test_a_foreign_organizations_notice_is_not_found_when_it_is_issued(rent_world):
    w = rent_world
    async with api_client(w) as api, api_client(w, foreign=True) as foreign:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        response = await foreign.post(f"/api/dunning/{draft['id']}/issue")
        assert response.status_code == 404, response.text
        assert (await api.get(f"/api/dunning/{draft['id']}")).json()['status'] == 'draft'


async def test_an_owner_draft_does_not_run_the_check_of_the_tenant_draft(levy_db, levy_fixture, monkeypatch):
    """Owner drafts issue as before (#1065 reads the same rule for them); this one must not be asked."""
    ids = levy_fixture
    await _grant_levy_actor(levy_db, ids)

    async def not_for_an_owner(*args, **kwargs):
        raise AssertionError('The paid amounts of an owner draft are not re-read yet')

    async with levy_client(ids, 'actor') as api:
        await create(api, ids, due_date='2026-06-15')
        response = await api.post('/api/dunning/owner', json={
            'owner_profile_id': str(ids['owners'][0]), 'period_start': '2026-06-01', 'period_end': '2026-06-30',
            'reference_date': '2026-06-16', 'accounting_scope_id': str(ids['scope'])})
        assert response.status_code == 201, response.text
        monkeypatch.setattr(DunningService, '_require_principal_unchanged', not_for_an_owner, raising=False)
        monkeypatch.setattr(PaymentService, 'account_statement_for_lease', not_for_an_owner)
        issued = await api.post(f"/api/dunning/{response.json()['id']}/issue")
        assert issued.status_code == 200, issued.text
