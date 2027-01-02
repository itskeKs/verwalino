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

A draft without an Abrechnungskreis stores the period it was made for (`dunning_notice.period_start`, `period_end`, #1070), and
the issue allocates the whole lease account using the same call as creation, and the period selects the claims by due date
(#1439). A draft made before the period was stored (both columns null) selects the complete calendar years of its items
and is told to choose whole months when it cannot be issued.

Tenant drafts only; the owner drafts of the same rule are `test_dunning_owner_principal_recheck.py` (#1065).
"""
import json
import uuid
from datetime import date
from decimal import Decimal
from unittest import mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.rbac import ScopeCapability
from app.repositories.payment_repo import SCOPE_REQUIRED_MESSAGE
from app.services.authorization_service import AuthorizationService
from app.services.financial_scope_service import ScopeRequired
from app.services.payment_service import PaymentService
from tests.conftest import MIGRATOR_URL
from tests.test_dunning_level_across_scopes import PREPARE_AND_ISSUE, give, issue, prepare, two_scopes as two_scopes
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_m7_dunning import (
    JANUARY, _escalation_account, _escalation_lease, _issue_notice, _pay_rent, _tenant_notice,
)
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world
from tests.test_scoped_account_statements import add_payments, client, mutate, statement_fixture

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


def way_out(before_the_period_was_stored):
    """Only a draft with neither a scope context nor a stored period (one made before #1070) is told to choose whole months."""
    return f'{ASK_FOR_A_NEW_DRAFT} {WHOLE_MONTHS}' if before_the_period_was_stored else ASK_FOR_A_NEW_DRAFT


def moved_sentence(item, was, now, *, old_draft=False):
    return ('Die Mahnung stimmt nicht mit dem Mietkonto überein: '
            f'Sie fordert für {item} {was} €, im Mietkonto sind dafür {now} € offen. {way_out(old_draft)}')


def missing_sentence(item, was, *, old_draft=False):
    return ('Die Mahnung stimmt nicht mit dem Mietkonto überein: '
            f'Sie fordert für {item} {was} €, dafür gibt es im Mietkonto keine eindeutige Position. {way_out(old_draft)}')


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


async def test_a_part_month_draft_selects_the_whole_claim_by_due_date(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        # February's due day is outside 10 February to 20 March. March's rent and advance are both due in it.
        draft = await prepare(api, ids, 'scope', period=('2025-02-10', '2025-03-20'))
        assert [(row['period_month'], row['payment_type'], row['soll']) for row in draft['included_items']] == [
            (3, 'KALTMIETE', '500.00'), (3, 'NK_VORAUSZAHLUNG', '100.00')]
        assert draft['principal_amount'] == '600.00'
        issued = await issue(api, draft)
        assert (issued['principal_amount'], issued['included_items']) == ('600.00', draft['included_items'])


async def test_a_part_month_draft_names_the_open_amount_of_the_selected_claim_after_a_payment(two_scopes):
    ids = two_scopes
    async with client(ids) as api:
        draft = await prepare(api, ids, 'scope', period=('2025-02-10', '2025-03-20'))
        await book(ids, [pay('100.00', month=3)], {}, AFTER)
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 03/2025', '500,00', '400,00')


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
                raise HTTPException(404, 'Abrechnungskreis nicht gefunden oder nicht zugänglich.')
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
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '700,00', now)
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


# --- a draft without a scope over a period that cuts a month (#1070) ----------------------------------------------------
#
# The lease owes 700.00 rent each month. The period names the due dates it includes; its boundaries do not prorate rent.
PART_MONTH_DRAFTS = {
    'the period starts inside a month': dict(
        period=('2026-01-15', '2026-02-28', '2026-03-05'), soll=[(2, '700.00')], drafted='700.00',
        paid_month=2, open_now='500,00', demanded='700,00'),
    'the period ends inside a month': dict(
        period=('2026-01-01', '2026-02-14', '2026-03-05'), soll=[(1, '700.00'), (2, '700.00')], drafted='1400.00',
        paid_month=2, open_now='500,00', demanded='700,00'),
    'the period starts and ends inside a month': dict(
        period=('2026-01-15', '2026-03-14', '2026-04-20'), soll=[(2, '700.00'), (3, '700.00')],
        drafted='1400.00', paid_month=3, open_now='500,00', demanded='700,00'),
}


async def stored_period(notice_id):
    """The period a draft stored (`dunning_notice.period_start`, `period_end`), as ISO dates; None where it holds none."""
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            row = (await connection.execute(text('SELECT period_start, period_end FROM dunning_notice WHERE id=:id'),
                                            {'id': uuid.UUID(notice_id)})).one()
            return tuple(day.isoformat() if day is not None else None for day in row)
    finally:
        await engine.dispose()


async def made_before_the_period_was_stored(notice_id):
    """The draft as it was before #1070: no period stored. The columns allow it (both null) and a draft may change."""
    await mutate(text('UPDATE dunning_notice SET period_start=NULL, period_end=NULL WHERE id=:id'), {'id': uuid.UUID(notice_id)})


@pytest.mark.parametrize('name', PART_MONTH_DRAFTS)
async def test_a_part_month_draft_without_a_scope_stores_its_period_and_issues_as_drafted_when_nothing_moved(rent_world, name):
    case, w = PART_MONTH_DRAFTS[name], rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *case['period'])
        assert [(row['period_month'], row['soll']) for row in draft['included_items']] == case['soll']
        assert (draft['principal_amount'], draft['total_amount']) == (case['drafted'], case['drafted'])
        assert await stored_period(draft['id']) == case['period'][:2]
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        # Frozen with the amounts of the draft to the cent, and the period is frozen with it.
        assert (issued.json()['status'], issued.json()['principal_amount'], issued.json()['included_items']) == (
            'issued', case['drafted'], draft['included_items'])
        assert await stored_period(draft['id']) == case['period'][:2]


@pytest.mark.parametrize('name', PART_MONTH_DRAFTS)
async def test_a_payment_after_a_part_month_draft_refuses_it_with_the_figures_of_the_part_month(rent_world, name):
    case, w = PART_MONTH_DRAFTS[name], rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *case['period'])
        await _pay_rent(api, w, lease, account, case['paid_month'], '2026-04-25', '200.00')
        # The complete selected claim less the 200.00 paid: the period cannot alter its principal.
        assert await refused(api, draft, MOVED) == moved_sentence(
            f"Kaltmiete {case['paid_month']:02d}/2026", case['demanded'], case['open_now'])
        again = await _tenant_notice(api, w, lease, *case['period'])
        assert Decimal(again['principal_amount']) == Decimal(case['drafted']) - Decimal('200.00')
        await _issue_notice(api, again['id'])


@pytest.mark.parametrize('paid,open_now', [('100.00', '600.00'), ('700.00', None)])
async def test_a_part_payment_before_the_draft_leaves_the_open_amount_of_the_selected_month(rent_world, paid, open_now):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        await _pay_rent(api, w, lease, account, 2, '2026-02-10', paid)
        draft = await _tenant_notice(api, w, lease, *PART_MONTH_DRAFTS['the period starts and ends inside a month']['period'])
        expected = [(3, '700.00', '0.00', '700.00')]
        if open_now is not None:
            expected.insert(0, (2, '700.00', paid, open_now))
        assert [(row['period_month'], row['soll'], row['ist'], row['open_amount']) for row in draft['included_items']] == expected
        assert Decimal(draft['principal_amount']) == Decimal('700.00') + Decimal(open_now or '0.00')
        issued = await issue(api, draft)
        assert issued['included_items'] == draft['included_items']


async def test_a_selected_month_overpaid_after_the_draft_is_refused_with_the_remaining_amount(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        period = PART_MONTH_DRAFTS['the period starts and ends inside a month']['period']
        draft = await _tenant_notice(api, w, lease, *period)
        await _pay_rent(api, w, lease, account, 2, '2026-04-25', '800.00')
        # The surplus of 100.00 settles January first; the draft for February and March must be refused.
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 02/2026', '700,00', '0,00')
        again = await _tenant_notice(api, w, lease, *period)
        assert (again['principal_amount'], [row['period_month'] for row in again['included_items']]) == ('700.00', [3])
        await _issue_notice(api, again['id'])


async def test_a_selected_month_overpaid_before_the_draft_is_no_item_and_the_draft_issues(rent_world):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        await _pay_rent(api, w, lease, account, 2, '2026-02-10', '800.00')
        draft = await _tenant_notice(api, w, lease, *PART_MONTH_DRAFTS['the period starts and ends inside a month']['period'])
        assert (draft['principal_amount'], [row['period_month'] for row in draft['included_items']]) == ('700.00', [3])
        assert (await api.post(f"/api/dunning/{draft['id']}/issue")).status_code == 200


async def test_a_storno_decides_a_part_month_draft_by_when_it_was_booked(rent_world):
    """A payment of 383.87 on February (700.00) leaves 316.13 open. Booked and reversed before the draft it changes
    nothing; booked before the draft and reversed after it, February holds 700.00 open again and the issue is refused."""
    w = rent_world
    period = PART_MONTH_DRAFTS['the period starts inside a month']['period']
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        payment = await _pay_rent(api, w, lease, account, 2, '2026-02-10', '383.87')
        assert (await api.post(f'/api/payments/{payment}/reverse')).status_code == 201
        before = await _tenant_notice(api, w, lease, *period)
        assert before['principal_amount'] == '700.00'
        await _issue_notice(api, before['id'])
        payment = await _pay_rent(api, w, lease, account, 2, '2026-02-11', '383.87')
        draft = await _tenant_notice(api, w, lease, *period)
        assert [(row['period_month'], row['open_amount']) for row in draft['included_items']] == [(2, '316.13')]
        assert (await api.post(f'/api/payments/{payment}/reverse')).status_code == 201
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 02/2026', '316,13', '700,00')


async def test_another_lease_or_a_successor_lease_of_the_tenant_does_not_change_a_part_month_draft(rent_world):
    """The statement is the one lease's: a payment on another lease of the tenant, and on the lease that succeeds this
    one on its unit from February, is no payment of this lease, and the draft of the first lease issues."""
    w = rent_world
    async with api_client(w) as api:
        account = await _escalation_account(api, w, 'hidden_property')
        other = await _escalation_lease(api, w, 'hidden_property', 'Pr 2')
        unit = await api.post('/api/units', json={'property_id': str(w['hidden_property']), 'number': 'Nf 1', 'usage_type': 'WOHNUNG'})
        assert unit.status_code == 201, unit.text
        first = await api.post('/api/leases', json={
            'unit_id': unit.json()['id'], 'tenant_profile_id': str(w['tenant']), 'valid_from': '2026-01-01',
            'valid_to': '2026-01-31', 'base_rent': '700.00', 'advance_payment': '0.00'})
        assert first.status_code == 201, first.text
        lease = first.json()['id']
        successor = await api.post('/api/leases', json={
            'unit_id': unit.json()['id'], 'tenant_profile_id': str(w['tenant']), 'valid_from': '2026-02-01', 'base_rent': '800.00',
            'advance_payment': '0.00'})
        assert successor.status_code == 201, successor.text
        # The first lease ends on 31 January: the period ending on 15 January selects January's whole claim.
        draft = await _tenant_notice(api, w, lease, '2026-01-01', '2026-01-15', '2026-03-05')
        assert [(row['period_month'], row['soll']) for row in draft['included_items']] == [(1, '700.00')]
        for target, month in ((successor.json()['id'], 2), (other, 1)):
            await _pay_rent(api, w, target, account, month, '2026-03-06', '700.00' if target == other else '800.00')
        issued = await api.post(f"/api/dunning/{draft['id']}/issue")
        assert issued.status_code == 200, issued.text
        assert issued.json()['included_items'] == draft['included_items']


async def test_a_draft_of_december_is_read_as_of_its_own_date_and_a_booking_of_january_for_december_counts(rent_world):
    """A lease from 1 June 2025, a draft selecting the December 2025 rent made on 20 December (700.00). The issue
    reads the statement the draft was made with, over that period and as of the 20th, however late it is issued; a payment
    booked in January 2026 for December counts, since it is the position's payment."""
    w = rent_world
    async with api_client(w) as api:
        unit = await api.post('/api/units', json={'property_id': str(w['hidden_property']), 'number': 'Dez 1', 'usage_type': 'WOHNUNG'})
        assert unit.status_code == 201, unit.text
        lease = await api.post('/api/leases', json={
            'unit_id': unit.json()['id'], 'tenant_profile_id': str(w['tenant']), 'valid_from': '2025-06-01',
            'base_rent': '700.00', 'advance_payment': '0.00'})
        assert lease.status_code == 201, lease.text
        account = await _escalation_account(api, w, 'hidden_property')
        draft = await _tenant_notice(api, w, lease.json()['id'], '2025-12-01', '2025-12-15', '2025-12-20')
        assert [(row['period_year'], row['period_month'], row['soll']) for row in draft['included_items']] == [(2025, 12, '700.00')]
        calls = []
        original = PaymentService.account_statement_for_lease

        async def spy(self, lease_id, start, end, scope_id=None, **kwargs):
            calls.append((str(lease_id), start, end, scope_id, kwargs.get('as_of')))
            return await original(self, lease_id, start, end, scope_id, **kwargs)

        payment = await api.post('/api/payments', json={
            'bank_account_id': str(account), 'direction': 'IN', 'amount': '200.00', 'value_date': '2026-01-05',
            'payment_type': 'KALTMIETE', 'tenant_profile_id': str(w['tenant']), 'lease_agreement_id': lease.json()['id'],
            'period_year': 2025, 'period_month': 12})
        assert payment.status_code == 201, payment.text
        assert (await api.post(f"/api/payments/{payment.json()['id']}/book")).status_code == 200
        with mock.patch.object(PaymentService, 'account_statement_for_lease', spy):
            assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 12/2025', '700,00', '500,00')
        # The same call and the same inputs as the creation: the lease, the period the draft stored, no scope, its own date.
        assert calls == [(lease.json()['id'], date(2025, 12, 1), date(2025, 12, 15), None, date(2025, 12, 20))]


async def test_a_part_month_draft_whose_payments_cannot_be_read_is_never_issued_as_unchanged(rent_world, monkeypatch):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *PART_MONTH_DRAFTS['the period starts and ends inside a month']['period'])
        with monkeypatch.context() as patch:
            patch.setattr(PaymentService, 'account_statement_for_lease', refusing(NO_ACCESS))
            assert await refusal_of(api, draft, SCOPE_REQUIRED) == UNSCOPED_DRAFT_UNREADABLE
        await untouched(api, draft)


async def old_part_month_draft(api, w, lease, amounts, *, period=None):
    """Recreate a draft made under the old day-prorated rule, before or after period storage."""
    from app.models.dunning_notice import LEASE_SOURCE_KEY

    draft = await _tenant_notice(api, w, lease, '2026-01-01', '2026-02-28', '2026-03-05')
    rows = [dict(row, soll=amounts[row['period_month']], open_amount=amounts[row['period_month']])
            for row in draft['included_items'] if row['period_month'] in amounts]
    # The API omits the private lease link that an unscoped draft needs at issue.
    rows[0][LEASE_SOURCE_KEY] = str(lease)
    principal = str(sum((Decimal(row['open_amount']) for row in rows), Decimal('0.00')))
    start, end = (date.fromisoformat(day) for day in period) if period else (None, None)
    await mutate(text("""UPDATE dunning_notice SET included_items=CAST(:rows AS jsonb),
        principal_amount=:principal,total_amount=:principal,period_start=:start,period_end=:end WHERE id=:id"""),
        {'rows': json.dumps(rows), 'principal': Decimal(principal), 'id': uuid.UUID(draft['id']), 'start': start, 'end': end})
    return (await api.get(f"/api/dunning/{draft['id']}")).json()


@pytest.mark.parametrize('paid,now', [(None, '700,00'), ('100.00', '600,00')])
async def test_a_part_month_draft_made_before_the_period_was_stored_is_refused_with_the_whole_months_hint(rent_world, paid, now):
    w = rent_world
    async with api_client(w) as api:
        lease, account = await unscoped_lease(api, w)
        draft = await old_part_month_draft(api, w, lease, {1: '383.87', 2: '250.00'})
        assert (draft['principal_amount'], [row['soll'] for row in draft['included_items']]) == ('633.87', ['383.87', '250.00'])
        if paid is not None:
            await _pay_rent(api, w, lease, account, 1, '2026-03-01', paid)
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '383,87', now, old_draft=True)


@pytest.mark.parametrize('period', [None, ('2026-01-01', '2026-01-20')])
async def test_an_old_part_month_draft_is_refused_and_the_whole_claim_issues(rent_world, period):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        # The old rule demanded 20 of 31 days, 451.61. The whole monthly claim holds 700.00 open.
        draft = await old_part_month_draft(api, w, lease, {1: '451.61'}, period=period)
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '451,61', '700,00', old_draft=period is None)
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
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 02/2026', '700,00', '0,00')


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


@pytest.mark.parametrize('old_draft', [False, True], ids=['a draft that stored its period', 'a draft made before it was stored'])
async def test_a_position_the_ledger_no_longer_holds_asks_for_a_new_draft_without_a_scope(rent_world, old_draft):
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, '2026-02-01', '2026-02-28', '2026-03-20')
        if old_draft:
            await made_before_the_period_was_stored(draft['id'])
        await mutate(text("UPDATE lease_agreement SET valid_to='2026-02-01' WHERE id=:lease"), {**w, 'lease': lease})
        assert await refused(api, draft, MISSING) == missing_sentence('Kaltmiete 02/2026', '700,00', old_draft=old_draft)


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
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete 01/2026', '700,00', now)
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
NO_ACCESS = HTTPException(404, 'Die dafür benötigten Daten sind nicht vollständig zugänglich. Bitte prüfen Sie Ihre Berechtigungen und wählen Sie, falls möglich, einen Abrechnungskreis.')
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


# --- organization isolation ----------------------------------------------------------------------------------------

async def test_a_foreign_organizations_notice_is_not_found_when_it_is_issued(rent_world):
    w = rent_world
    async with api_client(w) as api, api_client(w, foreign=True) as foreign:
        lease, _ = await unscoped_lease(api, w)
        draft = await _tenant_notice(api, w, lease, *JANUARY)
        response = await foreign.post(f"/api/dunning/{draft['id']}/issue")
        assert response.status_code == 404, response.text
        assert (await api.get(f"/api/dunning/{draft['id']}")).json()['status'] == 'draft'


async def test_another_leases_surplus_cannot_cover_a_refund_of_the_same_tenant(two_scopes):
    ids = two_scopes
    # The other lease pays 10,000 against 700 rent. February still owes 500 rent,
    # 100 advance and the 50 refund, whichever account received that surplus.
    await add_payments(ids, {'amount': '10000.00', 'lease': ids['excluded_lease'], 'month': 2,
                             'value_date': date(2025, 2, 1)},
                       {'amount': '50.00', 'direction': 'OUT', 'year': None, 'month': None,
                        'value_date': date(2025, 2, 10)})
    async with client(ids) as api:
        draft = await prepare(api, ids, period=FEBRUARY)
        assert draft['principal_amount'] == '650.00'


async def test_a_scoped_tenant_refund_is_repaid_in_another_scope_after_its_period(two_scopes):
    ids = two_scopes
    # 2025 rent and advances hold 6200.00 open before the refund. January's 2026 rent is fully paid.
    # The yearless repayment in January settles the December refund before annual set-off (#806).
    await add_payments(ids, {'amount': '500.00', 'year': 2026, 'month': 1, 'value_date': date(2026, 1, 2)},
                       {'amount': '50.00', 'direction': 'OUT', 'year': None, 'month': None,
                        'scope': ids['scope'], 'bank': ids['bank'], 'value_date': date(2025, 12, 20)})
    async with client(ids) as api:
        draft = await prepare(api, ids, reference='2026-01-15')
        assert draft['principal_amount'] == '6250.00'
        await add_payments(ids, {'amount': '50.00', 'year': None, 'month': None, 'value_date': date(2026, 1, 5)})
        fresh = await prepare(api, ids, reference='2026-01-15')
        assert fresh['principal_amount'] == '6200.00'
        assert await refused(api, draft, MOVED) == moved_sentence('Kaltmiete (fällig am 20.12.2025)', '50,00', '0,00')


async def test_both_rental_scopes_notices_and_monitors_count_a_repaid_refund_as_settled(migrator_session, scope_seed):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease', scope_end=date(2026, 12, 31))
    for scope in ('scope', 'second_scope'):
        await give(ids, 'clerk', scope, PREPARE_AND_ISSUE)
    # June 2025 is overpaid by 500.00 and settles January. Pay the rest of the 2025 rent and all advances,
    # plus the first four months of 2026. Other leases in the second scope contribute a fixed baseline.
    await add_payments(ids, *[
        {'year': year, 'month': month, 'type': kind, 'amount': amount, 'value_date': date(year, month, 2)}
        for year, months in ((2025, range(1, 13)), (2026, range(1, 5))) for month in months
        for kind, amount in (('KALTMIETE', '500.00'), ('NK_VORAUSZAHLUNG', '100.00'))
        if not (year == 2025 and kind == 'KALTMIETE' and month in (1, 6))])
    reference = '2026-04-15'
    async with client(ids) as api:
        async def monitor(scope):
            response = await api.get('/api/fristen', params={'reference_date': reference, 'accounting_scope_id': str(ids[scope])})
            assert response.status_code == 200, response.text
            return next(row['detail'] for row in response.json() if row['kind'] == 'OFFENE_POSTEN')

        scopes = ('scope', 'second_scope')
        baseline = [await monitor(scope) for scope in scopes]
        await add_payments(ids, {'amount': '50.00', 'direction': 'OUT', 'year': None, 'month': None,
                                 'scope': ids['scope'], 'bank': ids['bank'], 'value_date': date(2026, 3, 10)},
                           {'amount': '50.00', 'year': None, 'month': None, 'value_date': date(2026, 3, 20)})
        for scope in scopes:
            notice = await api.post('/api/dunning/tenant', json={
                'tenant_profile_id': str(ids['profile']), 'lease_agreement_id': str(ids['lease']),
                'accounting_scope_id': str(ids[scope]), 'period_start': '2026-01-01', 'period_end': reference,
                'reference_date': reference})
            assert (notice.status_code, notice.json().get('detail')) == (422, 'Auf dem Mietkonto des ausgewählten Mietvertrags gibt es zum Stichtag keine überfälligen Beträge außerhalb der Karenzzeit, die im gewählten Zeitraum fällig geworden sind.')
        assert [await monitor(scope) for scope in scopes] == baseline
