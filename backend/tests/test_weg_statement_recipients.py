"""The Abrechnungsspitze of a finalized WEG statement goes to the unit's owners on the day of the resolution (#901).

Example of the issue: Anna owns unit 1 until 30.06.2026, Bernd from 01.07.2026 and sells to Clara from 01.03.2027;
the meeting of 20.04.2027 resolves the statement 2026 with a Spitze of 1,500.00 EUR for the unit. When the resolution is
linked (#900) the unit's owners on its day are frozen beside the link: Clara receives +1,500.00 EUR, Bernd and Anna none
(they keep their own Hausgeld blocks). Without a link the provisional recipients of #899 stay; a statement of an engine
before m4.14.0 freezes no recipients; the frozen statement (payload, digest, lines) never changes.
"""
import re
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services.weg_jahresabrechnung_pdf import WegDisplayNames, build_weg_jahresabrechnung_html
from app.services.weg_owner_balance import owner_balance_results
from tests.financial_coverage_helpers import attest_fixture
from tests.test_m4_weg import _finalize_single_run, _single_unit_weg
from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant  # an organization of its own (#1157)
from tests.test_reserve_ledger import pdf_text
from tests.test_weg_statement_resolution import _frozen, _link, _meeting, _resolution

ANNA, BERND, CLARA = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
ISSUE_UNIT = {'unit_id': 'u1', 'unit_number': '1', 'key_date': '2026-12-31', 'cost_total': '13500.00',
              'plan_reserve_soll': '0.00', 'plan_advance': '12000.00', 'levy_soll': '0.00',
              'abrechnungsspitze': '1500.00', 'recipients': [{'owner_profile_id': str(BERND), 'amount': '1500.00'}]}


def frozen_statement(units=(ISSUE_UNIT,), bernd=('1500.00', '6000.00', '0.00', '1500.00')):
    """The frozen payload of engine m4.14.0 before the resolution: Anna sold on 30.06.2026 and has no Spitze, Bernd owns
    from 01.07.2026 and receives the unit's Spitze on the key date 31.12.2026 (provisional, #899)."""
    spitze, soll, account, payment = bernd
    anna = {'owner_profile_id': str(ANNA), 'owner_cost_total': '0.00', 'abrechnungsspitze': '0.00', 'plan_soll': '6000.00',
            'paid': '6000.00', 'account_balance': '0.00', 'payment_amount': '0.00'}
    bernd = {'owner_profile_id': str(BERND), 'owner_cost_total': '13500.00', 'abrechnungsspitze': spitze,
             'plan_soll': soll, 'paid': '6000.00', 'account_balance': account, 'payment_amount': payment}
    return {'run_type': 'WEG_JAHRESABRECHNUNG', 'engine_version': 'm4.14.0',
            'period': {'start': '2026-01-01', 'end': '2026-12-31'},
            'inputs': {'units': [{'id': 'u1', 'number': '1'}, {'id': 'u2', 'number': '2'}], 'owner_periods': [
                {'unit_id': 'u1', 'owner_profile_id': str(ANNA), 'from': '2020-01-01', 'to': '2026-06-30'},
                {'unit_id': 'u1', 'owner_profile_id': str(BERND), 'from': '2026-07-01', 'to': None}]},
            'result': {'owners': [anna, bernd], 'units': list(units)}}


def recipient(owner, amount, name='Clara Roth', unit='u1'):
    return SimpleNamespace(unit_id=unit, owner_profile_id=owner, owner_name=name, amount=Decimal(amount))


def balances(payload, rows, day=date(2027, 4, 20)):
    return {r['owner_profile_id']: r for r in owner_balance_results(payload, rows, day)}


# ---------------------------------------------------------------------------
# What page and PDF read: the frozen result with the recipients of the day of the resolution laid over it
# ---------------------------------------------------------------------------
@pytest.mark.no_db
def test_clara_receives_the_spitze_and_bernd_and_anna_none():
    before = balances(frozen_statement(), None)
    after = balances(frozen_statement(), [recipient(CLARA, '1500.00')])
    assert after[str(CLARA)] == {
        'owner_profile_id': str(CLARA), 'owner_cost_total': '0.00', 'abrechnungsspitze': '1500.00', 'plan_soll': None,
        'paid': None, 'account_balance': None, 'payment_amount': '1500.00',
        'units': [{'unit_number': '1', 'key_date': '2027-04-20', 'cost_total': '13500.00', 'plan_reserve_soll': '0.00',
                   'plan_advance': '12000.00', 'levy_soll': '0.00', 'abrechnungsspitze': '1500.00', 'amount': '1500.00'}],
        'ownership_periods': []}
    # Bernd, the owner of the key date, keeps his own Hausgeld block and no longer receives the Spitze or pays it.
    assert before[str(BERND)]['payment_amount'] == '1500.00'
    assert {k: after[str(BERND)][k] for k in ('abrechnungsspitze', 'units', 'plan_soll', 'paid', 'account_balance',
                                              'payment_amount')} == {
        'abrechnungsspitze': '0.00', 'units': [], 'plan_soll': '6000.00', 'paid': '6000.00',
        'account_balance': '0.00', 'payment_amount': '0.00'}
    assert after[str(ANNA)] == before[str(ANNA)]


@pytest.mark.no_db
def test_the_zahlbetrag_of_the_former_recipient_keeps_his_own_hausgeld_arrears():
    # Bernd paid only 5,000.00 of 6,000.00: arrears 1,000.00. With the Spitze his Zahlbetrag was 2,500.00, without 1,000.00.
    payload = frozen_statement(bernd=('1500.00', '6000.00', '1000.00', '2500.00'))
    after = balances(payload, [recipient(CLARA, '1500.00')])
    assert (after[str(BERND)]['account_balance'], after[str(BERND)]['payment_amount']) == ('1000.00', '1000.00')
    assert (after[str(CLARA)]['payment_amount'], after[str(CLARA)]['abrechnungsspitze']) == ('1500.00', '1500.00')


@pytest.mark.no_db
def test_a_credit_moves_to_the_owner_of_the_day_and_leaves_the_former_owner_without_it():
    unit = {**ISSUE_UNIT, 'cost_total': '10800.00', 'abrechnungsspitze': '-1200.00',
            'recipients': [{'owner_profile_id': str(BERND), 'amount': '-1200.00'}]}
    payload = frozen_statement((unit,), bernd=('-1200.00', '6000.00', '0.00', '-1200.00'))
    after = balances(payload, [recipient(CLARA, '-1200.00')])
    assert (after[str(CLARA)]['abrechnungsspitze'], after[str(CLARA)]['payment_amount']) == ('-1200.00', '-1200.00')
    assert (after[str(BERND)]['abrechnungsspitze'], after[str(BERND)]['payment_amount']) == ('0.00', '0.00')


@pytest.mark.no_db
def test_co_owners_of_the_day_each_receive_their_share_and_the_owner_of_the_key_date_none():
    unit = {**ISSUE_UNIT, 'cost_total': '13500.01', 'abrechnungsspitze': '1500.01',
            'recipients': [{'owner_profile_id': str(BERND), 'amount': '1500.01'}]}
    dora = uuid.UUID(int=4)
    after = balances(frozen_statement((unit,), bernd=('1500.01', '6000.00', '0.00', '1500.01')),
                     [recipient(CLARA, '750.01'), recipient(dora, '750.00', 'Dora Dietz')])
    assert [(after[str(o)]['abrechnungsspitze'], after[str(o)]['payment_amount'], after[str(o)]['units'][0]['amount'])
            for o in (CLARA, dora)] == [('750.01', '750.01', '750.01'), ('750.00', '750.00', '750.00')]
    assert after[str(BERND)]['abrechnungsspitze'] == '0.00' and after[str(BERND)]['units'] == []


@pytest.mark.no_db
def test_the_owner_of_the_key_date_keeps_the_spitze_when_he_owns_the_unit_on_the_day_of_the_resolution():
    # A resolution on 15.02.2027, before the sale: Bernd is the recipient again, now on that day.
    before = balances(frozen_statement(), None)
    after = balances(frozen_statement(), [recipient(BERND, '1500.00', 'Bernd Neu')], date(2027, 2, 15))
    assert after[str(BERND)]['abrechnungsspitze'] == before[str(BERND)]['abrechnungsspitze'] == '1500.00'
    assert after[str(BERND)]['payment_amount'] == '1500.00'
    assert [(u['unit_number'], u['key_date'], u['amount']) for u in after[str(BERND)]['units']] == [('1', '2027-02-15', '1500.00')]
    assert str(CLARA) not in after


@pytest.mark.no_db
def test_a_sibling_unit_keeps_its_own_recipient():
    # Unit 2: a Spitze of -533.33 EUR to Berta, who owns it on both days. Only unit 1 moves to Clara.
    berta = uuid.UUID(int=5)
    unit2 = {'unit_id': 'u2', 'unit_number': '2', 'key_date': '2026-12-31', 'cost_total': '1466.67',
             'plan_reserve_soll': '0.00', 'plan_advance': '2000.00', 'levy_soll': '0.00', 'abrechnungsspitze': '-533.33',
             'recipients': [{'owner_profile_id': str(berta), 'amount': '-533.33'}]}
    payload = frozen_statement((ISSUE_UNIT, unit2))
    payload['result']['owners'].append({'owner_profile_id': str(berta), 'owner_cost_total': '1466.67',
        'abrechnungsspitze': '-533.33', 'plan_soll': '2000.00', 'paid': '2000.00', 'account_balance': '0.00',
        'payment_amount': '-533.33'})
    before = balances(payload, None)
    after = balances(payload, [recipient(CLARA, '1500.00'), recipient(berta, '-533.33', 'Berta Brandt', 'u2')])
    assert after[str(berta)] == {**before[str(berta)], 'units': [
        {**before[str(berta)]['units'][0], 'key_date': '2027-04-20'}]}
    assert after[str(CLARA)]['abrechnungsspitze'] == '1500.00' and after[str(BERND)]['abrechnungsspitze'] == '0.00'


@pytest.mark.no_db
@pytest.mark.parametrize('rows', [None, []])
def test_without_frozen_recipients_the_results_are_those_of_the_statement(rows):
    payload = frozen_statement()
    assert owner_balance_results(payload, rows, date(2027, 4, 20)) == owner_balance_results(payload)


@pytest.mark.no_db
def test_a_statement_of_an_engine_before_the_spitze_per_unit_has_no_recipients_to_lay_over():
    payload = frozen_statement()
    payload['result'].pop('units')
    assert owner_balance_results(payload, [recipient(CLARA, '1500.00')], date(2027, 4, 20)) == owner_balance_results(payload)


# ---------------------------------------------------------------------------
# The PDF: Clara's Einzelabrechnung has no lines of the statement; her block, her name and the day come from the link
# ---------------------------------------------------------------------------
def pdf_html(rows, resolution_date=date(2027, 4, 20)):
    payload = frozen_statement()
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256='ab' * 32, engine_version='m4.14.0',
                          period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))

    def line(owner, kind, label, amount, order, **more):
        return SimpleNamespace(addressee_owner_profile_id=owner, line_type=kind, label=label, amount=Decimal(amount),
            sort_order=order, total_amount=more.get('total'), distribution_key=more.get('key'),
            distribution_base_share=None, distribution_base_total=None, time_share_days=None,
            time_share_total_days=None, note=None, cost_category_code=None)

    lines = [line(ANNA, 'PLAN_ADVANCE', 'Soll', '6000.00', 1), line(ANNA, 'ABRECHNUNGSSPITZE', 'Spitze', '0.00', 2),
             line(BERND, 'COST', 'Gartenpflege', '13500.00', 3, total=Decimal('13500.00'), key='MEA'),
             line(BERND, 'OWNER_COST_TOTAL', 'Summe anteilige Kosten (Ist)', '13500.00', 4),
             line(BERND, 'PLAN_ADVANCE', 'Soll', '6000.00', 5), line(BERND, 'ABRECHNUNGSSPITZE', 'Spitze', '1500.00', 6)]
    names = WegDisplayNames(owner_names={str(ANNA): 'Anna Alt', str(BERND): 'Bernd Neu'})
    return build_weg_jahresabrechnung_html(run, lines, names, resolution_date, rows)


def owner_block(html, name):
    return next(block for block in html.split("<div class='owner-block'>")[1:] if f"<div class='owner-name'>{name}</div>" in block)


@pytest.mark.no_db
def test_clara_gets_her_own_block_with_the_unit_the_day_and_the_frozen_name():
    html = pdf_html([recipient(CLARA, '1500.00')])
    block = owner_block(html, 'Clara Roth')  # the name is the one frozen beside the link, not in the statement's names
    for expected in ('Einheit 1: Eigentümer am 20.04.2027', "<td>Kosten der Einheit (Ist)</td><td class='num'>13.500,00 EUR",
                     "<td>Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)</td><td class='num'>1.500,00 EUR",
                     "<td>Abrechnungsspitze erhalten (beschlossen am 20.04.2027)</td><td class='num'>1.500,00 EUR",
                     "<td>Zahlbetrag</td><td class='num'>1.500,00 EUR", '<p>Zahlung an die Gemeinschaft</p>',
                     'zugerechnet, Miteigentümern nach ihren Anteilen, und ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG).',
                     'Für Sie weist diese Abrechnung keine eigenen Hausgeld-Beträge des Abrechnungszeitraums aus'):
        assert expected in block, expected
    # No Hausgeld figure of hers exists in the statement, so none is shown, and no table of cost lines.
    for absent in ('Hausgeld-Soll laut Wirtschaftsplan', 'Hausgeld gezahlt', 'Eigentümerzuordnung', '<th>Kostenart</th>',
                   'vorläufig'):
        assert absent not in block, absent


@pytest.mark.no_db
@pytest.mark.parametrize('name,zahlbetrag', [('Bernd Neu', '0,00 EUR'), ('Anna Alt', '0,00 EUR')])
def test_bernd_and_anna_show_no_spitze_but_keep_their_own_blocks(name, zahlbetrag):
    html = pdf_html([recipient(CLARA, '1500.00')])
    block = owner_block(html, name)
    assert 'Abrechnungsspitze erhalten' not in block and 'Abrechnungsspitze der Einheit' not in block
    for expected in ("<td>Hausgeld-Soll laut Wirtschaftsplan</td><td class='num'>6.000,00 EUR",
                     "<td>Hausgeld gezahlt</td><td class='num'>6.000,00 EUR", f"<td>Zahlbetrag</td><td class='num'>{zahlbetrag}",
                     'Einheit 1: Am 20.04.2027 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.',
                     '<p>Ausgeglichen</p>'):
        assert expected in block, expected
    assert 'am Stichtag' not in block and 'vorläufig' not in block
    # Bernd's own cost lines are part of his frozen block.
    assert ('Gartenpflege' in block) == (name == 'Bernd Neu')


@pytest.mark.no_db
def test_the_owner_of_the_day_who_owned_the_unit_in_the_period_gets_the_unit_block_on_that_day():
    html = pdf_html([recipient(BERND, '1500.00', 'Bernd Neu')], date(2027, 2, 15))
    block = owner_block(html, 'Bernd Neu')
    assert 'Einheit 1: Eigentümer am 15.02.2027' in block
    assert "<td>Abrechnungsspitze erhalten (beschlossen am 15.02.2027)</td><td class='num'>1.500,00 EUR" in block
    assert 'Am 15.02.2027 ist ein anderer Eigentümer' not in block
    assert 'Am 15.02.2027 ist ein anderer Eigentümer der Einheit' in owner_block(html, 'Anna Alt')


@pytest.mark.no_db
def test_the_blocks_of_recipients_without_a_line_come_in_the_order_of_the_owner_results_on_every_render():
    # Eight recipients who owned no unit in the period have no line, so their blocks follow those of the owners with
    # lines in one fixed order: by owner id, like the owner results of the statement page, however the rows come. Their
    # names run against their ids, so that neither the order of the rows nor the order of the names is mistaken for it.
    owners = [uuid.UUID(int=0x100 + n) for n in range(8)]
    rows = [recipient(owner, '187.50', f'Owner {7 - n}') for n, owner in enumerate(owners)]
    shuffled = [rows[n] for n in (5, 2, 7, 0, 3, 6, 1, 4)]

    def block_names(html):
        return re.findall(r"<div class='owner-name'>([^<]*)</div>", html)

    expected = ['Anna Alt', 'Bernd Neu'] + [f'Owner {7 - n}' for n in range(8)]
    assert block_names(pdf_html(rows)) == block_names(pdf_html(shuffled)) == expected


@pytest.mark.no_db
def test_a_statement_without_frozen_recipients_renders_as_before_with_the_key_date_of_the_statement():
    # A statement linked before #901, or of an earlier engine: the unit block and the notes of #899/#900 to the byte.
    plain = pdf_html(None)
    assert pdf_html([]) == plain
    assert 'Einheit 1: Eigentümer am 31.12.2026' in plain and 'Clara' not in plain
    assert 'am Stichtag 31.12.2026 zugerechnet' in plain
    assert 'Einheit 1: Am 31.12.2026 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.' in plain


# ---------------------------------------------------------------------------
# The link through the API freezes the recipients
# ---------------------------------------------------------------------------
async def person_with_ownership(api, unit, first, last, start, end=None):
    person = await api.post('/api/persons', json={'first_name': first, 'last_name': last})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    body = {'unit_id': unit, 'owner_profile_id': owner.json()['id'], 'valid_from': start, **({'valid_to': end} if end else {})}
    ownership = await api.post('/api/ownership', json=body)
    assert ownership.status_code == 201, ownership.text
    return owner.json()['id'], ownership.json()['id'], person.json()['id']


async def sold_unit(api, seed_data, *, costs='13500.00'):
    """The statement 2026 of unit 1 (plan 12,000.00 EUR) finalized after Anna sold to Bernd on 30.06.2026."""
    w = await _single_unit_weg(api, seed_data, period_start='2026-01-01', period_end='2026-12-31', plan_year=2026, cost=costs)
    old = (await api.get('/api/ownership', params={'unit_id': w['unit']})).json()
    assert (await api.patch(f"/api/ownership/{old[0]['id']}", json={'valid_to': '2026-06-30'})).status_code == 200
    w['bernd'], w['bernd_row'], _ = await person_with_ownership(api, w['unit'], 'Bernd', 'Neu', '2026-07-01')
    w['statement'] = await _finalize_single_run(api, w, [w['anna'], w['bernd']])
    w['run'] = w['statement']['id']
    return w


async def hand_over(api, w, *, ends='2027-02-28', buyer_from='2027-03-01'):
    """„Eigentum beenden“ for Bernd and Clara Roth as the owner from the next day (after the statement is finalized)."""
    assert (await api.patch(f"/api/ownership/{w['bernd_row']}", json={'valid_to': ends})).status_code == 200
    if buyer_from:
        w['clara'], w['clara_row'], w['clara_person'] = await person_with_ownership(api, w['unit'], 'Clara', 'Roth', buyer_from)


async def resolve_on(api, w, day):
    meeting = await _meeting(api, w['property'], day)
    w['accepted'] = await _resolution(api, meeting)
    return w['accepted']


def results_of(statement):
    return {o['owner_profile_id']: o for o in statement['owner_results']}


async def recipients_of(db, run):
    rows = await db.execute(text('''SELECT unit_id, owner_profile_id, owner_name, amount FROM settlement_run_recipient
        WHERE settlement_run_id=:run ORDER BY owner_name'''), {'run': run})
    return [(str(unit), str(owner), name, amount) for unit, owner, name, amount in rows]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_owner_on_the_day_of_the_resolution_receives_the_spitze(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    before = results_of(w['statement'])
    # Provisional (#899): Bernd, the owner of the key date 31.12.2026, receives the Spitze; Anna none.
    assert (before[w['bernd']]['abrechnungsspitze'], before[w['anna']]['abrechnungsspitze']) == ('1500.00', '0.00')
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    frozen = await _frozen(migrator_session, w['run'])

    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 200, response.text
    linked = response.json()
    assert (linked['resolution_id'], linked['resolution_date']) == (w['accepted'], '2027-04-20')
    after = results_of(linked)
    # Clara +1,500.00 EUR on 20.04.2027; Bernd and Anna none of the Spitze, but their own blocks (Soll 6,000.00 each).
    assert (after[w['clara']]['abrechnungsspitze'], after[w['clara']]['payment_amount']) == ('1500.00', '1500.00')
    assert [(u['unit_number'], u['key_date'], u['abrechnungsspitze'], u['amount']) for u in after[w['clara']]['units']] == [
        ('1', '2027-04-20', '1500.00', '1500.00')]
    for owner in (w['bernd'], w['anna']):
        assert (after[owner]['abrechnungsspitze'], after[owner]['units'], after[owner]['plan_soll']) == ('0.00', [], '6000.00')
    # Bernd no longer pays the Spitze: his Zahlbetrag is the Hausgeld Soll only (nothing booked).
    assert (before[w['bernd']]['payment_amount'], after[w['bernd']]['payment_amount']) == ('7500.00', '6000.00')
    assert after[w['anna']] == before[w['anna']]
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == linked
    # Frozen beside the link: unit, owner, name and share (the cent-exact amount) of the owner on that day.
    assert await recipients_of(migrator_session, w['run']) == [(w['unit'], w['clara'], 'Clara Roth', Decimal('1500.00'))]
    # The finalized statement itself is as finalization left it: payload, digest, engine, totals and every line.
    assert await _frozen(migrator_session, w['run']) == frozen
    link_and_recipients = ('resolution_id', 'resolution_date', 'owner_results')
    assert {k: v for k, v in linked.items() if k not in link_and_recipients} == {
        k: v for k, v in w['statement'].items() if k not in link_and_recipients}


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_pdf_names_the_recipient_and_the_day(client_a_admin, seed_data):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    provisional = ' '.join(pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content).split())
    assert 'Clara' not in provisional and 'Abrechnungsspitze erhalten (vorläufig)' in provisional
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    pdf = await api.get(f"/api/weg-settlements/{w['run']}/pdf")
    assert pdf.status_code == 200, pdf.text
    content = ' '.join(pdf_text(pdf.content).split())
    clara = content[content.index('Clara Roth'):]
    for expected in ('Einheit 1: Eigentümer am 20.04.2027', 'Abrechnungsspitze erhalten (beschlossen am 20.04.2027) 1.500,00 EUR',
                     'Zahlbetrag 1.500,00 EUR'):
        assert expected in clara, expected
    assert 'Einheit 1: Am 20.04.2027 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.' in content
    assert 'vorläufig' not in content and 'Eigentümer am 31.12.2026' not in content


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('ends,buyer_from,day,recipient_of', [
    ('2027-04-19', '2027-04-20', '2027-04-20', 'clara'),  # a sale from the day of the resolution: the buyer
    ('2027-02-28', '2027-03-01', '2027-02-15', 'bernd'),  # a resolution before the sale: the seller
    ('2027-02-28', '2027-03-01', '2026-12-31', 'bernd'),  # a resolution dated on the key date itself
    ('2027-02-28', '2027-03-01', '2026-06-30', 'anna'),    # dated before the period end: the owner of that day
])
async def test_the_day_of_the_resolution_decides_the_recipient(
        client_a_admin, seed_data, migrator_session, ends, buyer_from, day, recipient_of):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w, ends=ends, buyer_from=buyer_from)
    await resolve_on(api, w, day)
    linked = await _link(api, w['run'], w['accepted'])
    assert linked.status_code == 200, linked.text
    after = results_of(linked.json())
    expected = w[recipient_of]
    assert [(o, r['abrechnungsspitze']) for o, r in after.items() if r['units']] == [(expected, '1500.00')]
    assert [row[1:] for row in await recipients_of(migrator_session, w['run'])] == [
        (expected, {'clara': 'Clara Roth', 'bernd': 'Bernd Neu', 'anna': 'Anna Alt'}[recipient_of], Decimal('1500.00'))]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_credit_goes_to_the_owner_of_the_day(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data, costs='10800.00')
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    linked = (await _link(api, w['run'], w['accepted'])).json()
    after = results_of(linked)
    assert (after[w['clara']]['abrechnungsspitze'], after[w['clara']]['payment_amount']) == ('-1200.00', '-1200.00')
    assert (after[w['bernd']]['abrechnungsspitze'], after[w['bernd']]['payment_amount']) == ('0.00', '6000.00')
    assert await recipients_of(migrator_session, w['run']) == [(w['unit'], w['clara'], 'Clara Roth', Decimal('-1200.00'))]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_day_without_an_owner_refuses_the_link_and_freezes_nothing(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w, buyer_from=None)  # Clara's start is not entered: nobody owns the unit on 20.04.2027
    await resolve_on(api, w, '2027-04-20')
    frozen = await _frozen(migrator_session, w['run'])
    before = (await api.get(f"/api/weg-settlements/{w['run']}")).json()
    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 422, response.text
    assert response.json() == {'detail': 'Für Einheit 1 fehlt ein Eigentümer mit Namen am 20.04.2027. Bitte tragen Sie den '
                                         'Eigentümer in der Eigentümer-Historie der Einheit ein und ordnen Sie den Beschluss '
                                         'danach zu.'}
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == before
    assert before['resolution_id'] is None and await recipients_of(migrator_session, w['run']) == []
    assert (await migrator_session.scalar(text('SELECT count(*) FROM settlement_run_resolution WHERE settlement_run_id=:r'),
                                          {'r': w['run']})) == 0
    assert await _frozen(migrator_session, w['run']) == frozen
    # Entered afterwards, the same resolution links.
    await person_with_ownership(api, w['unit'], 'Clara', 'Roth', '2027-03-01')
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200


async def co_owned_statement(api, seed_data, *, costs='13500.00'):
    """The statement 2026 of unit 1 (plan 12,000.00 EUR) finalized while Anna Alt and Carla Clever own it 50 / 50."""
    w = await _single_unit_weg(api, seed_data, period_start='2026-01-01', period_end='2026-12-31', plan_year=2026,
                               cost=costs, co_owner=True)
    w['statement'] = await _finalize_single_run(api, w, [w['anna'], w['carla']])
    w['run'] = w['statement']['id']
    return w


async def ownership_rows(api, w):
    return {row['owner_profile_id']: row for row in (await api.get('/api/ownership', params={'unit_id': w['unit']})).json()}


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('costs,spitze', [('13500.00', '1500.00'), ('10800.00', '-1200.00')])
async def test_a_sole_owner_of_the_day_with_a_stale_share_refuses_the_link_until_it_is_corrected(
        client_a_admin, seed_data, migrator_session, costs, spitze):
    api = client_a_admin
    # Plan 12,000.00 EUR: costs 13,500.00 give a Spitze of +1,500.00, costs 10,800.00 one of -1,200.00 (a credit).
    w = await co_owned_statement(api, seed_data, costs=costs)
    # Carla's entry ends on 28.02.2027 and nobody follows: on 15.03.2027 Anna is alone, with the 50 she was entered with.
    carla = (await ownership_rows(api, w))[w['carla']]
    assert (await api.patch(f"/api/ownership/{carla['id']}", json={'valid_to': '2027-02-28'})).status_code == 200
    await resolve_on(api, w, '2027-03-15')
    frozen = await _frozen(migrator_session, w['run'])
    before = (await api.get(f"/api/weg-settlements/{w['run']}")).json()

    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert {k: v for k, v in detail.items() if k not in ('message', 'mea_share')} == {
        'code': 'weg_sole_owner_share_mismatch', 'unit_id': w['unit'], 'unit_number': '1', 'owner_profile_id': w['anna'],
        'span_start': '2027-03-15', 'span_end': '2027-03-15'}
    assert Decimal(detail['mea_share']) == Decimal('50')
    for named in ('Anna Alt', 'Einheit 1', '15.03.2027', 'statt leer, 1 oder 100', 'Ordnen Sie den Beschluss danach zu'):
        assert named in detail['message'], named
    # Nothing is linked or frozen, the statement is as finalization left it.
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == before
    assert before['resolution_id'] is None and await recipients_of(migrator_session, w['run']) == []
    assert (await migrator_session.scalar(text('SELECT count(*) FROM settlement_run_resolution WHERE settlement_run_id=:r'),
                                          {'r': w['run']})) == 0
    assert await _frozen(migrator_session, w['run']) == frozen

    # Anna's share is corrected (the stale row is superseded and no longer read): the same resolution links, whole Spitze to her.
    anna = (await ownership_rows(api, w))[w['anna']]
    corrected = await api.post(f"/api/ownership/{anna['id']}/correction", json={'valid_from': anna['valid_from'], 'mea_share': '100'})
    assert corrected.status_code == 201, corrected.text
    linked = await _link(api, w['run'], w['accepted'])
    assert linked.status_code == 200, linked.text
    assert (linked.json()['resolution_date'], results_of(linked.json())[w['anna']]['abrechnungsspitze']) == ('2027-03-15', spitze)
    assert await recipients_of(migrator_session, w['run']) == [(w['unit'], w['anna'], 'Anna Alt', Decimal(spitze))]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_co_owner_shares_that_no_longer_add_up_on_the_day_refuse_the_link_with_their_sum(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await co_owned_statement(api, seed_data)
    # Carla's 50 is corrected to 40 after the statement was finalized: 50 + 40 = 90 on the day of the resolution.
    carla = (await ownership_rows(api, w))[w['carla']]
    corrected = await api.post(f"/api/ownership/{carla['id']}/correction", json={'valid_from': carla['valid_from'], 'mea_share': '40'})
    assert corrected.status_code == 201, corrected.text
    await resolve_on(api, w, '2027-03-15')
    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 422, response.text
    message = response.json()['detail']
    assert 'Einheit 1' in message and 'am 15.03.2027 zusammen 90 statt 1 oder 100' in message
    assert await recipients_of(migrator_session, w['run']) == []


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_stale_sole_owner_share_of_another_organizations_unit_with_the_same_number_is_never_read(
        client_a_admin, client_b_admin, seed_data, migrator_session):
    # Organization B's unit 1 has one owner with a stored 50 on 15.03.2027; organization A's unit 1 has Anna 50 / Carla 50.
    b = client_b_admin
    home = await b.post('/api/properties', json={'name': 'WEG Gegenüber', 'management_type': 'WEG', 'mea_denominator': 1000})
    assert home.status_code == 201, home.text
    unit = await b.post('/api/units', json={'property_id': home.json()['id'], 'number': '1', 'usage_type': 'WOHNUNG',
                                            'mea': '1000', 'area': '100'})
    assert unit.status_code == 201, unit.text
    person = await b.post('/api/persons', json={'first_name': 'Berta', 'last_name': 'Fremd'})
    owner = await b.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert (await b.post('/api/ownership', json={'unit_id': unit.json()['id'], 'owner_profile_id': owner.json()['id'],
                                                 'valid_from': '2020-01-01', 'mea_share': '50'})).status_code == 201
    api = client_a_admin
    w = await co_owned_statement(api, seed_data)
    await resolve_on(api, w, '2027-03-15')
    linked = await _link(api, w['run'], w['accepted'])
    assert linked.status_code == 200, linked.text
    assert sorted(amount for *_, amount in await recipients_of(migrator_session, w['run'])) == [Decimal('750.00')] * 2


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_co_owners_of_the_day_receive_their_shares_of_the_cent(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    # Anna and Carla own the unit 50 / 50; costs 13,500.01 against a plan of 12,000.00: a Spitze of 1,500.01 EUR.
    w = await _single_unit_weg(api, seed_data, cost='13500.01', co_owner=True)
    w['statement'] = await _finalize_single_run(api, w, [w['anna'], w['carla']])
    w['run'] = w['statement']['id']
    await resolve_on(api, w, '2026-04-20')
    linked = await _link(api, w['run'], w['accepted'])
    assert linked.status_code == 200, linked.text
    first, second = sorted((w['anna'], w['carla']))  # the cent goes to the first co-owner by owner id
    after = results_of(linked.json())
    assert (after[first]['abrechnungsspitze'], after[second]['abrechnungsspitze']) == ('750.01', '750.00')
    assert [(u['key_date'], u['abrechnungsspitze'], u['amount']) for u in after[first]['units']] == [
        ('2026-04-20', '1500.01', '750.01')]
    rows = await recipients_of(migrator_session, w['run'])
    assert sorted((owner, amount) for _, owner, _, amount in rows) == sorted([
        (first, Decimal('750.01')), (second, Decimal('750.00'))])


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_correction_links_its_own_resolution_and_freezes_its_own_recipients(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    first = await recipients_of(migrator_session, w['run'])
    # Clara sells on 30.06.2027 to Dora; the corrected statement is resolved on 15.09.2027.
    assert (await api.patch(f"/api/ownership/{w['clara_row']}", json={'valid_to': '2027-06-30'})).status_code == 200
    dora, _, _ = await person_with_ownership(api, w['unit'], 'Dora', 'Dietz', '2027-07-01')
    correction = await api.post(f"/api/settlements/{w['run']}/correction")
    assert correction.status_code == 201, correction.text
    run = correction.json()['id']
    values = {'paid_advances': [{'owner_profile_id': o, 'paid_total': '0.00'} for o in (w['anna'], w['bernd'])]}
    await attest_fixture(api, 'settlement', run, values)
    assert (await api.post(f'/api/weg-settlements/{run}/finalize', json=values)).status_code == 200
    second = await _resolution(api, await _meeting(api, w['property'], '2027-09-15'))
    # The correction is a statement of its own: it has no link yet, and the first resolution is not its.
    assert (await api.get(f'/api/weg-settlements/{run}')).json()['resolution_id'] is None
    linked = await _link(api, run, second)
    assert linked.status_code == 200, linked.text
    assert linked.json()['resolution_date'] == '2027-09-15'
    assert [(o, r['abrechnungsspitze']) for o, r in results_of(linked.json()).items() if r['units']] == [(dora, '1500.00')]
    assert [row[1:] for row in await recipients_of(migrator_session, run)] == [(dora, 'Dora Dietz', Decimal('1500.00'))]
    # The superseded statement keeps its link and its recipient.
    assert await recipients_of(migrator_session, w['run']) == first


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_an_ownership_correction_after_the_link_moves_no_recipient(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    linked = (await _link(api, w['run'], w['accepted'])).json()
    frozen = await recipients_of(migrator_session, w['run'])
    # Clara's start was entered wrongly and is corrected to 01.06.2027: on 20.04.2027 nobody owns the unit now.
    corrected = await api.post(f"/api/ownership/{w['clara_row']}/correction", json={'valid_from': '2027-06-01', 'mea_share': '100'})
    assert corrected.status_code == 201, corrected.text
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json() == linked
    assert await recipients_of(migrator_session, w['run']) == frozen == [
        (w['unit'], w['clara'], 'Clara Roth', Decimal('1500.00'))]
    pdf = ' '.join(pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content).split())
    assert 'Clara Roth' in pdf and 'Einheit 1: Eigentümer am 20.04.2027' in pdf


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_statement_of_an_engine_before_the_spitze_per_unit_freezes_no_recipients(
        client_a_admin, seed_data, migrator_session, monkeypatch):
    from app.services import weg_settlement_service as service
    api = client_a_admin
    original_builder = service.build_weg_snapshot_payload

    def m4_13_builder(inp, result):
        payload = original_builder(inp, result)
        payload['inputs'].pop('plan_units')
        payload['result'].pop('units')
        return payload

    monkeypatch.setattr(service, 'ENGINE_VERSION', 'm4.13.0')
    monkeypatch.setattr(service, 'build_weg_snapshot_payload', m4_13_builder)
    w = await sold_unit(api, seed_data)
    monkeypatch.undo()
    assert w['statement']['engine_version'] == 'm4.13.0'
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    before = results_of(w['statement'])
    linked = await _link(api, w['run'], w['accepted'])
    assert linked.status_code == 200, linked.text
    # The link prints the day (#900), but the statement keeps its layout and its owners' own Spitzen (days of ownership).
    assert linked.json()['resolution_date'] == '2027-04-20'
    assert results_of(linked.json()) == before and w['clara'] not in results_of(linked.json())
    assert await recipients_of(migrator_session, w['run']) == []


# ---------------------------------------------------------------------------
# The database: recipients are written once, with the link, and only as the owners of the day
# ---------------------------------------------------------------------------
GUARD = 'written once with the resolution link'


class _Undo(Exception):
    """Rolls back a savepoint after a check that must have passed."""


async def as_administrator(db, seed_data):
    """The session context of the application for the administrator of organization A (as `get_db` sets it)."""
    from app.core.db import set_tenant_context

    await set_tenant_context(db, seed_data['org_a_id'])
    await db.execute(text("SELECT set_config('app.current_user_id', :user, true)"), {'user': str(seed_data['user_a_admin_id'])})


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_recipients_are_frozen_and_only_the_owners_of_the_day_can_be_written(
        client_a_admin, seed_data, migrator_session, app_rw_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    db = migrator_session
    await db.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {'org': str(seed_data['org_a_id'])})
    for statement in ("UPDATE settlement_run_recipient SET amount='1.00' WHERE settlement_run_id=:run",
                      "UPDATE settlement_run_recipient SET owner_name='Anna Alt' WHERE settlement_run_id=:run",
                      'DELETE FROM settlement_run_recipient WHERE settlement_run_id=:run'):
        with pytest.raises(DBAPIError, match=GUARD):
            async with db.begin_nested():
                await db.execute(text(statement), {'run': w['run']})
    # The application role may only add rows, and only the owners of one unit of the statement on the day of its resolution:
    # Anna and Bernd do not own the unit on 20.04.2027, an unknown unit is no unit of the statement, and a row of
    # another organization is no one's.
    await as_administrator(app_rw_session, seed_data)
    insert = text('''INSERT INTO settlement_run_recipient(settlement_run_id, organization_id, unit_id, owner_profile_id,
        owner_name, amount) VALUES (:run, :org, :unit, :owner, 'Anna Alt', '0.00')''')
    for org, unit, owner in ((seed_data['org_a_id'], w['unit'], w['anna']), (seed_data['org_a_id'], w['unit'], w['bernd']),
                             (seed_data['org_a_id'], str(uuid.uuid4()), w['clara']), (seed_data['org_b_id'], w['unit'], w['clara'])):
        with pytest.raises(DBAPIError, match=GUARD):
            async with app_rw_session.begin_nested():
                await app_rw_session.execute(insert, {'run': w['run'], 'org': org, 'unit': unit, 'owner': owner})
    assert await recipients_of(db, w['run']) == [(w['unit'], w['clara'], 'Clara Roth', Decimal('1500.00'))]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_link_cannot_be_committed_without_the_whole_spitze_of_every_unit_given_to_owners(
        client_a_admin, seed_data, app_rw_session):
    api, db = client_a_admin, app_rw_session
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    await as_administrator(db, seed_data)
    link = text('INSERT INTO settlement_run_resolution(settlement_run_id, organization_id, resolution_id) VALUES (:run, :org, :res)')
    share = text('''INSERT INTO settlement_run_recipient(settlement_run_id, organization_id, unit_id, owner_profile_id,
        owner_name, amount) VALUES (:run, :org, :unit, :owner, 'Clara Roth', :amount)''')
    values = {'run': w['run'], 'org': seed_data['org_a_id'], 'res': w['accepted'], 'unit': w['unit'], 'owner': w['clara']}
    # The link alone, and the link with a share that does not add up to the unit's Spitze of 1,500.00 EUR, fail at commit.
    for amount in (None, '1499.99'):
        with pytest.raises(DBAPIError, match='recipients of a linked statement'):
            async with db.begin_nested():
                await db.execute(link, values)
                if amount:
                    await db.execute(share, {**values, 'amount': amount})
                await db.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
    # With the whole Spitze the link is complete (the savepoint is rolled back: the API links it below).
    with pytest.raises(_Undo):
        async with db.begin_nested():
            await db.execute(link, values)
            await db.execute(share, {**values, 'amount': '1500.00'})
            await db.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
            raise _Undo


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_later_transaction_adds_no_recipient_to_a_linked_statement(
        client_a_admin, seed_data, migrator_session, app_rw_session):
    api = client_a_admin
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    frozen = [(w['unit'], w['clara'], 'Clara Roth', Decimal('1500.00'))]
    assert await recipients_of(migrator_session, w['run']) == frozen
    # Afterwards Clara's ownership is entered as ending on 31.03.2027 and Dora's as starting on 01.04.2027: Dora owns the
    # unit on the day of the resolution now, but the statement named Clara and her 1,500.00 EUR are the unit's whole Spitze.
    assert (await api.patch(f"/api/ownership/{w['clara_row']}", json={'valid_to': '2027-03-31'})).status_code == 200
    dora, _, _ = await person_with_ownership(api, w['unit'], 'Dora', 'Dietz', '2027-04-01')
    await as_administrator(app_rw_session, seed_data)
    # Another transaction adds a row of 0.00 EUR for her: the owner is right and the sum stays 1,500.00 EUR, but the
    # recipients are written once, in the transaction of the link.
    with pytest.raises(DBAPIError, match='in the transaction of the resolution link') as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('''INSERT INTO settlement_run_recipient(settlement_run_id, organization_id,
                unit_id, owner_profile_id, owner_name, amount) VALUES (:run, :org, :unit, :owner, 'Dora Dietz', '0.00')'''),
                {'run': w['run'], 'org': seed_data['org_a_id'], 'unit': w['unit'], 'owner': dora})
            await app_rw_session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
    assert refused.value.orig.sqlstate == '23514'
    assert await recipients_of(migrator_session, w['run']) == frozen


# ---------------------------------------------------------------------------
# Retention: a recipient is bound like the addressee of a dated document (#207)
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_frozen_recipient_is_retained_with_the_statement(worker_tenant, seed_data, migrator_session):
    # The planner works the whole organization and its time grows with the square of the retained rows (#296): it plans an
    # organization of its own, not the shared organization A that holds what the earlier tests of the shard committed (#1157).
    (api, own), db = worker_tenant, migrator_session
    w = await sold_unit(api, seed_data)
    await hand_over(api, w)
    await resolve_on(api, w, '2027-04-20')
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    # Clara has no line in the statement; the recipient row alone binds her person until 31.12.2034 (period end + 8 years).
    status = await api.get(f"/api/dsgvo/persons/{w['clara_person']}/status")
    assert status.status_code == 200, status.text
    assert status.json()['bindings'] == [{'kind': 'FINALIZED_OWNERSHIP', 'entity_type': 'settlement_run',
                                          'entity_id': w['run'], 'retention_until': '2034-12-31'}]
    plan = (await db.execute(text('SELECT entity, identity, retention_until FROM organization_retention_plan(:org)'),
                             {'org': own['org_a_id']})).all()
    # The plan keeps her as long as the statement: to the end of the year its lines were written in (the day of this run, German
    # time) plus eight. That the status above names only the end of the period is #1346.
    finalized = await db.scalar(text("SELECT (finalized_at AT TIME ZONE 'Europe/Berlin')::date FROM settlement_run WHERE id=:r"),
                                {'r': w['run']})
    assert ('person', {'id': w['clara_person']}, date(finalized.year + 8, 12, 31)) in [(e, i, d) for e, i, d in plan]
    assert ('owner_profile', {'id': w['clara']}) in [(e, i) for e, i, _ in plan]
    assert 'settlement_run_recipient' in {e for e, _, _ in plan}
    assert await db.scalar(text('SELECT owner_name FROM settlement_run_recipient WHERE settlement_run_id=:r'),
                           {'r': w['run']}) == 'Clara Roth'
