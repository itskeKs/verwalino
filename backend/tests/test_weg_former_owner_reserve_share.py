"""A reserve share paid by a payer who holds no unit in the period is credited in the year of its value date (#917, engine m4.17.0).

The WEG Jahresabrechnung counts an owner's payment in the year it was received (#904). A separately paid reserve share
(`RUECKLAGENANTEIL`) counts as paid Hausgeld only up to the Soll Hausgeld left unpaid (`covered_reserve`), and a payer
without a Soll in the period has none: a seller paying after the year of the sale, and a buyer paying before his first
year, were credited nothing in any statement. Owner decision on #917, option (a): such a payer is credited the reserve
share in full, with its sign, in the statement whose period contains its value date, with Soll 0,00 (the Hausgeld rule of
#904). A payer who holds a unit in the period keeps the cap.

Every expected figure is worked out by hand from the bank statement (what was received, with value date and sign), never
from the code. The sale of the examples is on 30.06.2025: Anna owns Jan to Jun of the plan year 2025 (Soll 6.000,00 of
12.000,00), Bernd Jul to Dec; the plan of 2026 (12.000,00) names Bernd.
"""
from __future__ import annotations

import asyncio
import random
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tests.test_m4_weg import (
    HV, RN, _compute_statement, _derived, _draft_run, _figures, _finalize_statement, _has_no_cost_share,
    _next_statement_run, _owner_payment, _roster, _sell_unit, _single_unit_weg,
)
from tests.test_weg_payment_transition import (
    AFTER, BEFORE, OWNER, _finalized_2025, _frozen, _frozen_paid, _received, _row, _service, _storno,
)

YEAR_2026 = (date(2026, 1, 1), date(2026, 12, 31))
SENTENCE_OF_A_PAYER_WITHOUT_UNIT = ('Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte '
                                    'Rücklagenzahlungen voll; kein Hausgeld-Soll begrenzt sie.')
SENTENCE_OF_THE_COVER = ('Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits '
                         'durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage.')


# ---------------------------------------------------------------------------------------------------------------
# The arithmetic of one owner's paid Hausgeld (`PaymentService.derive_hausgeld_total_for_period`), no database
# ---------------------------------------------------------------------------------------------------------------
def _book(payments):
    """Payment rows as the repository returns them; a payment is (amount, type, direction, value date, assigned, reversed)."""
    rows = []
    for amount, payment_type, direction, value_date, assigned, reverse in payments:
        row = _row(payment_type, amount, value_date, assigned, direction=direction)
        rows.append(row)
        if reverse:
            rows.append(_storno(row, booked_at=AFTER))
    return rows


def _credit(rows, *, holds_unit, plan_soll=None, previous=None, period=YEAR_2026):
    return asyncio.run(_service(rows).derive_hausgeld_total_for_period(
        OWNER, *period, plan_soll=plan_soll, previous=previous, holds_unit=holds_unit))


# (payments, what the payer without a unit is credited, what a payer with a unit but without a Soll is credited): by hand.
CASES = {
    'reserve-share-for-the-year-of-the-sale': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', '0.00'),
    'reserve-share-for-a-later-year': ([('1000.00', RN, 'IN', '2026-05-02', (2027, 3), False)], '1000.00', '0.00'),
    'reserve-share-without-assignment': ([('1000.00', RN, 'IN', '2026-05-02', None, False)], '1000.00', '0.00'),
    'two-payments': ([('400.00', RN, 'IN', '2026-01-10', (2025, 6), False), ('600.00', RN, 'IN', '2026-06-01', (2025, 6), False)],
                     '1000.00', '0.00'),
    'beside-hausgeld': ([('500.00', HV, 'IN', '2026-01-05', (2025, 6), False), ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)],
                        '1500.00', '500.00'),
    'refund-of-part': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False), ('300.00', RN, 'OUT', '2026-02-20', (2025, 6), False)],
                       '700.00', '0.00'),
    'refund-alone': ([('300.00', RN, 'OUT', '2026-02-20', (2025, 6), False)], '-300.00', '0.00'),
    # The value date lies in the year before: 2026 does not credit it. If that year was already finalized when the payment
    # was booked, no statement credits it (#1002, the same open question as for Hausgeld); the reserve ledger of 2026 lists it
    # as a late booking.
    'received-the-year-before': ([('1000.00', RN, 'IN', '2025-12-20', (2025, 6), False)], '0.00', '0.00'),
    'received-the-year-after': ([('1000.00', RN, 'IN', '2027-01-05', (2025, 6), False)], '0.00', '0.00'),
    'reversed': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), True)], '0.00', '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(CASES))
def test_a_payer_without_a_unit_is_credited_every_reserve_share_of_the_period_with_its_sign(case):
    payments, credited, _ = CASES[case]
    assert _credit(_book(payments), holds_unit=False) == Decimal(credited)


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(CASES))
def test_a_payer_with_a_unit_but_without_a_soll_still_gets_no_reserve_credit(case):
    payments, _, hausgeld_only = CASES[case]
    assert _credit(_book(payments), holds_unit=True, plan_soll=None) == Decimal(hausgeld_only)


@pytest.mark.no_db
@pytest.mark.parametrize('payments,soll,credited', [
    ([('1000.00', RN, 'IN', '2026-01-10', None, False)], '12000.00', '1000.00'),
    ([('12000.00', HV, 'IN', '2026-01-10', None, False), ('1000.00', RN, 'IN', '2026-01-11', None, False)], '12000.00', '12000.00'),
    ([('11500.00', HV, 'IN', '2026-01-10', None, False), ('1000.00', RN, 'IN', '2026-01-11', None, False)], '12000.00', '12000.00'),
    ([('1000.00', RN, 'IN', '2026-01-10', None, False), ('300.00', RN, 'OUT', '2026-02-20', None, False)], '12000.00', '700.00'),
    ([('300.00', RN, 'OUT', '2026-02-20', None, False)], '12000.00', '0.00'),
], ids=['unpaid-soll', 'soll-paid-by-hausgeld', 'soll-nearly-paid', 'refund-of-part', 'negative-net-adds-nothing'])
def test_a_payer_with_a_unit_keeps_the_cap_of_the_cover(payments, soll, credited):
    assert _credit(_book(payments), holds_unit=True, plan_soll=Decimal(soll)) == Decimal(credited)


@pytest.mark.no_db
def test_the_statements_of_consecutive_years_credit_a_payer_without_a_unit_what_the_bank_received():
    # Random Hausgeld and reserve payments of 2025 to 2027, some refunds, some reversed with their Storno, with any
    # assigned month: each year credits what was received in it, so the three years together are the bank's net.
    years = [(date(year, 1, 1), date(year, 12, 31)) for year in (2025, 2026, 2027)]
    for seed in range(12):
        chance = random.Random(seed)
        payments = []
        for _ in range(40):
            value_date = date(2025, 1, 1) + timedelta(days=chance.randrange(3 * 365))
            assigned = chance.choice([None, (2025, 6), (2026, 12), (2027, None), (2024, 1)])
            payments.append((f'{chance.randrange(100, 200000) / 100:.2f}', chance.choice([HV, RN, RN]),
                             'OUT' if chance.random() < 0.15 else 'IN', value_date.isoformat(), assigned, chance.random() < 0.2))
        rows = _book(payments)
        credited = sum((_credit(rows, holds_unit=False, period=period) for period in years), Decimal('0.00'))
        assert credited == _received(rows, years[0][0], years[-1][1]), seed
        # The property is not vacuous: reserve shares are among the payments, and the cap would have dropped them.
        assert any(row.payment_type == RN for row in rows)
        assert sum((_credit(rows, holds_unit=True, plan_soll=None, period=period) for period in years),
                   Decimal('0.00')) != credited, seed


@pytest.mark.no_db
@pytest.mark.parametrize('late,frozen_paid,expected', [
    (False, '1000.00', '0.00'),   # the finalized year (by assigned month) credited it: not credited again
    (True, '0.00', '1000.00'),    # booked after its finalization, which never saw it: credited here, in full
])
def test_the_transition_of_a_year_counted_by_the_assigned_month_leaves_a_payer_without_a_unit_each_payment_once(
        late, frozen_paid, expected):
    # Y = 2025, finalized 01.02.2026 by m4.11.0 with Anna's Soll of 6.000,00; 1.000,00 of reserve share received on
    # 10.01.2026 for June 2025. By hand: Y credited 1.000,00 when it could read the payment, else 0,00, and 2026 the rest.
    rows = [_row(RN, '1000.00', '2026-01-10', (2025, 6), booked_at=AFTER if late else BEFORE)]
    previous = _frozen(frozen_paid, plan_soll='6000.00')
    assert _credit(rows, holds_unit=False, previous=previous) == Decimal(expected)
    assert Decimal(frozen_paid) + Decimal(expected) == Decimal('1000.00')


# ---------------------------------------------------------------------------------------------------------------
# The PDF says it
# ---------------------------------------------------------------------------------------------------------------
def _frozen_statement(version, owners):
    """A frozen statement with one result per owner, (number, holds a unit in the period), and one line each."""
    unit_id = uuid.UUID(int=100)
    owner_ids = {number: uuid.UUID(int=number) for number, _ in owners}
    periods = [{'owner_profile_id': str(owner_ids[number]), 'unit_id': str(unit_id), 'from': '2025-01-01', 'to': None}
               for number, holds_a_unit in owners if holds_a_unit]
    payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'engine_version': version,
        'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'inputs': {'units': [{'id': str(unit_id), 'number': '1'}], 'owner_periods': periods},
        'result': {'owners': [{'owner_profile_id': str(owner_ids[number]), 'owner_cost_total': '0.00',
            'abrechnungsspitze': '0.00', 'plan_soll': '0.00', 'paid': '1000.00', 'account_balance': '-1000.00',
            'payment_amount': '-1000.00'} for number, _ in owners]}}
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version=version,
                          period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    lines = [SimpleNamespace(addressee_owner_profile_id=owner_ids[number], line_type='OWNER_COST_TOTAL',
                             label='Summe anteilige Kosten (Ist)', amount=Decimal('0.00'), sort_order=number)
             for number, _ in owners]
    return run, lines


def _squash(text):
    """Text without any white space: a line of the PDF may break at a hyphen or between any two words."""
    return ''.join(text.split())


@pytest.mark.no_db
@pytest.mark.parametrize('version,owns_a_unit,names_the_exception', [
    ('m4.16.0', False, False),   # finalized before the rule: its PDF stays as it was
    ('m4.17.0', False, True),
    ('m4.17.0', True, False),    # a unit in the period: the cap, and its sentence, hold
    ('m4.18.0', False, True),
    ('m4.12.0', False, False),
])
def test_the_pdf_of_a_payer_without_a_unit_says_that_reserve_shares_count_in_full_from_m4_17_0(
        version, owns_a_unit, names_the_exception):
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    html = _squash(build_weg_jahresabrechnung_html(*_frozen_statement(version, [(1, owns_a_unit)])))
    assert (_squash(SENTENCE_OF_A_PAYER_WITHOUT_UNIT) in html) is names_the_exception
    # The generic sentence of the cover is replaced by it, not repeated beside it.
    assert (_squash(SENTENCE_OF_THE_COVER) in html) is not names_the_exception


@pytest.mark.no_db
def test_the_rendered_pdf_gives_each_owner_the_sentence_of_the_rule_that_applies_to_the_owner():
    from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
    from tests.test_reserve_ledger import pdf_text

    # Owner 1 holds no unit, owner 3 holds the unit: one note of each kind, and the page's lines still read as before.
    text = pdf_text(render_weg_jahresabrechnung_pdf(*_frozen_statement('m4.17.0', [(1, False), (3, True)])))
    assert _squash(text).count(_squash(SENTENCE_OF_A_PAYER_WITHOUT_UNIT)) == 1
    assert _squash(text).count(_squash(SENTENCE_OF_THE_COVER)) == 1
    assert text.count('Hausgeld gezahlt 1.000,00 EUR') == 2


# ---------------------------------------------------------------------------------------------------------------
# The statements, as the page asks for them (the API): the example of the issue and its neighbours
# ---------------------------------------------------------------------------------------------------------------
async def _ledger(api, run):
    response = await api.get(f'/api/weg-settlements/{run}/reserve-ledger')
    assert response.status_code == 200, response.text
    return response.json()


def _cash_rows(ledger, payment):
    return [(row['kind'], row['amount'], row['owner_profile_id']) for row in ledger['entries'] if row.get('payment_id') == payment]


@pytest.mark.asyncio
async def test_a_reserve_share_paid_by_the_seller_after_the_year_of_the_sale_is_credited_once_in_the_year_it_was_received(
        client_a_admin, seed_data):
    from tests.test_reserve_ledger import pdf_text

    # Anna sold on 30.06.2025 and paid 1.000,00 of reserve share for June 2025 on 10.01.2026; Bernd paid 3.000,00 of Hausgeld
    # on 05.03.2026. By hand: 2025 credits Anna nothing (6.000,00 owed, as it stood on 31.12.), 2026 credits her the 1.000,00
    # received in it (Soll 0,00, a credit of 1.000,00), together the 1.000,00 of the bank; Bernd's figures are those of his
    # Hausgeld alone, and the reserve ledger of 2026 counts the 1.000,00 once, as the bank shows it.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    payment = await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, w, bernd, '3000.00', HV, '2026-03-05', assigned=(2026, 3))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _roster(api, run_2025) == await _roster(api, run_2026) == sorted([anna, bernd])
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '0.00'}
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '3000.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert _figures(first, anna) == ('6000.00', '0.00', '6000.00')
    assert _figures(first, bernd) == ('6000.00', '0.00', '6000.00')
    assert _figures(second, anna) == ('0.00', '1000.00', '-1000.00')
    assert second[anna]['ownership_periods'] == [] and second[anna]['payment_amount'] == '-1000.00'
    assert _has_no_cost_share(second, anna)
    assert _figures(second, bernd) == ('12000.00', '3000.00', '9000.00')
    assert Decimal(first[anna]['paid']) + Decimal(second[anna]['paid']) == Decimal('1000.00')
    # The reserve ledger books the payment once, in the year of its value date, and corrects it for no payer without Soll.
    ledger_2026, ledger_2025 = await _ledger(api, run_2026), await _ledger(api, run_2025)
    assert _cash_rows(ledger_2026, payment) == [('CONTRIBUTION', '1000.00', anna)]
    assert (ledger_2026['contributions_total'], ledger_2026['closing_balance']) == ('1000.00', '1000.00')
    assert not [row for row in ledger_2026['entries'] if row.get('correction')]
    assert (ledger_2025['contributions_total'], _cash_rows(ledger_2025, payment)) == ('0.00', [])
    # The finalized statement lists her with the credit, and the reserve development shows the one contribution.
    finalized = await _finalize_statement(api, run_2026)
    assert finalized['engine_version'] == 'm4.17.0'
    owners = {row['owner_profile_id']: row for row in finalized['owner_results']}
    assert _figures(owners, anna) == ('0.00', '1000.00', '-1000.00') and _figures(owners, bernd) == ('12000.00', '3000.00', '9000.00')
    reserve = [(line['addressee_owner_profile_id'], line['amount']) for line in finalized['lines']
               if line['line_type'] == 'RESERVE_CONTRIBUTION']
    assert sorted(reserve, key=str) == sorted([(None, '1000.00'), (anna, '1000.00')], key=str)
    pdf = (await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content
    text = pdf_text(pdf)
    assert ('Hausgeld-Soll laut Wirtschaftsplan 0,00 EUR\nHausgeld gezahlt 1.000,00 EUR\n'
            'Rückstand / Guthaben aus Hausgeld -1.000,00 EUR') in text[text.index('Anna Alt'):]
    # Her block says why the cap does not apply to her; Bernd's block keeps the sentence of the cover.
    assert _squash(text).count(_squash(SENTENCE_OF_A_PAYER_WITHOUT_UNIT)) == 1
    assert _squash(text).count(_squash(SENTENCE_OF_THE_COVER)) == 1
    # GoBD: a booking after the finalization leaves payload, digest and PDF as they were.
    await _owner_payment(api, w, bernd, '400.00', HV, '2026-04-01', assigned=(2026, 4))
    reloaded = (await api.get(f'/api/weg-settlements/{run_2026}')).json()
    assert reloaded['owner_results'] == finalized['owner_results'] and reloaded['snapshot_sha256'] == finalized['snapshot_sha256']
    assert (await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content == pdf


# (payments of Anna, paid in 2025, paid in 2026, on the roster of 2026, contributions of the reserve ledger of 2026), by hand.
SELLER_CASES = {
    # 1.000,00 received, 300,00 refunded: the net 700,00 is credited, and the ledger shows the net.
    'refund-of-part': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6)), ('300.00', RN, 'OUT', '2026-02-20', (2025, 6))],
                       '0.00', '700.00', True, '700.00'),
    # 400,00 on 20.12.2025 (she owned the unit in 2025: the cover credits it against her unpaid 6.000,00) and 600,00 on
    # 10.01.2026 (no unit, no Soll): 1.000,00 together, each in the year it was received.
    'paid-in-both-years': ([('400.00', RN, 'IN', '2025-12-20', (2025, 6)), ('600.00', RN, 'IN', '2026-01-10', (2025, 6))],
                           '400.00', '600.00', True, '600.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(SELLER_CASES))
async def test_the_statements_of_both_years_credit_a_sellers_reserve_shares_what_the_bank_received(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, paid_2025, paid_2026, listed, ledger_2026 = SELLER_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    for amount, payment_type, direction, value_date, assigned in payments:
        await _owner_payment(api, w, anna, amount, payment_type, value_date, direction=direction, assigned=assigned)
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert first[anna]['paid'] == paid_2025
    assert sorted(second) == sorted([anna, bernd])
    assert second[anna]['paid'] == paid_2026 and _figures(second, bernd) == ('12000.00', '0.00', '12000.00')
    assert Decimal(first[anna]['paid']) + Decimal(second[anna]['paid']) == _received(
        _book([(a, t, d, v, s, False) for a, t, d, v, s in payments]), date(2025, 1, 1), date(2026, 12, 31))
    assert (await _ledger(api, run_2026))['contributions_total'] == ledger_2026


@pytest.mark.asyncio
async def test_a_reversed_reserve_share_of_a_seller_credits_nothing_and_puts_her_on_no_statement(client_a_admin, seed_data):
    # 1.000,00 received on 10.01.2026 and reversed: the bank kept nothing, so no statement credits her, 2026 lists only the
    # buyer (nothing to settle), and the reserve ledger shows the payment and its Storno as zero.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, w['anna'], '1000.00', RN, '2026-01-10', assigned=(2025, 6), reverse=True)
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2026) == {bernd: '0.00'}
    assert (await _ledger(api, run_2026))['contributions_total'] == '0.00'
    statement = await _compute_statement(api, run_2026)
    assert list(statement) == [bernd] and _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')


@pytest.mark.asyncio
async def test_a_buyer_who_pays_a_reserve_share_before_his_first_year_is_credited_in_the_year_of_the_payment(
        client_a_admin, seed_data):
    # Bernd owns from 01.01.2026 and pays 1.000,00 of reserve share for January on 28.12.2025: 2025 credits him with Soll
    # 0,00, 2026 shows what he paid in it (nothing), together the 1.000,00 of the bank (the rule of #904 for his Hausgeld).
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    await _owner_payment(api, w, bernd, '1000.00', RN, '2025-12-28', assigned=(2026, 1))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _roster(api, run_2025) == sorted([anna, bernd]) and await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '1000.00'}
    assert await _derived(api, run_2026) == {bernd: '0.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert _figures(first, anna) == ('12000.00', '0.00', '12000.00')
    assert _figures(first, bernd) == ('0.00', '1000.00', '-1000.00')
    assert first[bernd]['ownership_periods'] == [] and _has_no_cost_share(first, bernd)
    assert _figures(second, bernd) == ('12000.00', '0.00', '12000.00')
    assert Decimal(first[bernd]['paid']) + Decimal(second[bernd]['paid']) == Decimal('1000.00')


@pytest.mark.asyncio
async def test_each_former_co_owner_is_credited_the_reserve_share_that_owner_paid_and_the_buyer_is_unchanged(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '400.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, w, carla, '600.00', RN, '2026-02-01', assigned=(2025, 6))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _derived(api, run_2025) == {anna: '0.00', carla: '0.00', bernd: '0.00'}
    assert await _derived(api, run_2026) == {anna: '400.00', carla: '600.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, anna) == ('0.00', '400.00', '-400.00')
    assert _figures(statement, carla) == ('0.00', '600.00', '-600.00')
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')


@pytest.mark.asyncio
async def test_the_buyer_who_holds_the_unit_keeps_the_cap_while_the_seller_is_credited_in_full(client_a_admin, seed_data):
    # In 2026 Bernd owes 12.000,00 and pays 12.000,00 of Hausgeld and 1.000,00 of reserve share on 05.03.2026: the Soll is
    # paid, so the cover credits nothing more (by hand 12.000,00, a balance of 0,00); the seller's 1.000,00 of the same
    # day are credited in full.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, bernd, '12000.00', HV, '2026-03-05', assigned=(2026, 3))
    await _owner_payment(api, w, bernd, '1000.00', RN, '2026-03-05', assigned=(2026, 3))
    await _owner_payment(api, w, anna, '1000.00', RN, '2026-03-05', assigned=(2025, 6))
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '12000.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, bernd) == ('12000.00', '12000.00', '0.00')
    assert _figures(statement, anna) == ('0.00', '1000.00', '-1000.00')


@pytest.mark.asyncio
async def test_an_owner_who_holds_the_unit_without_a_dated_soll_still_gets_no_reserve_credit(client_a_admin, seed_data):
    # Bernd buys on 20.12.2025, after the last due date of the plan: he holds the unit on the key date and owes no installment
    # (Soll 0,00, no entry). The rule of #917 is for the payer without a unit; his 500,00 of reserve share on 22.12.2025 stay
    # outside the cover, as the owner decision on the cover (1(b)) says: an owner without a plan Soll receives no reserve credit.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-19', '2025-12-20')
    await _owner_payment(api, w, bernd, '500.00', RN, '2025-12-22', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert await _roster(api, run_2025) == sorted([anna, bernd])
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2025)
    assert statement[bernd]['plan_soll'] == '0.00' and statement[bernd]['ownership_periods'] != []


@pytest.mark.asyncio
async def test_a_credited_reserve_share_is_credited_by_no_other_statement_and_by_every_copy_of_its_year_once(
        client_a_admin, seed_data):
    # Following statement, parallel draft, correction, superseded statement: the 1.000,00 received on 10.01.2026 are credited
    # once by each statement of 2026 and by none of 2027; a payer with nothing to settle is on no statement.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    run_a = await _next_statement_run(api, w)
    plan = (await api.get(f'/api/weg-settlements/{run_a}')).json()['economic_plan_id']
    run_b = await _draft_run(api, w, plan, 2026)
    expected = {anna: '1000.00', bernd: '0.00'}
    assert await _derived(api, run_a) == await _derived(api, run_b) == expected
    finalized = await _finalize_statement(api, run_a)
    assert await _derived(api, run_b) == expected
    correction = await api.post(f'/api/settlements/{run_a}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, correction.json()['id']) == expected
    frozen = (await api.get(f'/api/weg-settlements/{run_a}')).json()
    assert (frozen['owner_results'], frozen['snapshot_sha256']) == (finalized['owner_results'], finalized['snapshot_sha256'])
    run_2027 = await _next_statement_run(api, w, year=2027)
    assert await _roster(api, run_2027) == [bernd]
    assert await _derived(api, run_2027) == {bernd: '0.00'}


@pytest.mark.asyncio
async def test_a_former_owners_reserve_share_stays_with_its_own_property_and_organization(
        client_a_admin, client_b_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    other, foreign = await _single_unit_weg(api, seed_data), await _single_unit_weg(client_b_admin, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    other_buyer = await _sell_unit(api, other['unit'], '2025-06-30', '2025-07-01')
    foreign_buyer = await _sell_unit(client_b_admin, foreign['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, w['anna'], '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, other, other['anna'], '700.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(client_b_admin, foreign, foreign['anna'], '800.00', RN, '2026-01-10', assigned=(2025, 6))
    run, other_run = await _next_statement_run(api, w), await _next_statement_run(api, other)
    foreign_run = await _next_statement_run(client_b_admin, foreign)
    assert await _derived(api, run) == {w['anna']: '1000.00', bernd: '0.00'}
    assert await _derived(api, other_run) == {other['anna']: '700.00', other_buyer: '0.00'}
    assert await _derived(client_b_admin, foreign_run) == {foreign['anna']: '800.00', foreign_buyer: '0.00'}
    assert sorted(await _roster(api, run)) == sorted([w['anna'], bernd])


# ---------------------------------------------------------------------------------------------------------------
# The year end after a statement that counted by the assigned month (#907): the reserve share of a payer without a unit
# ---------------------------------------------------------------------------------------------------------------
# (payments booked by Anna, what 2025 credited by the old rule, on the roster of 2026, paid in 2026, what stays in the
# reserve), by hand. 2025 is finalized by m4.11.0 with Anna's Soll of 6.000,00 (sale on 30.06.2025); the two years credit
# what the bank received, less what stays in the reserve.
TRANSITION_CASES = {
    # Received 10.01.2026 for June 2025 and booked before the finalization: 2025 credited the 1.000,00, 2026 leaves them out.
    'credited-by-the-finalized-year': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', False, None, '0.00'),
    # Booked after it: 2025 never saw it, 2026 credits it in full (Soll 0,00, a credit of 1.000,00).
    'booked-after-the-finalization': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), True)], '0.00', True, '1000.00', '0.00'),
    # 6.000,00 of Hausgeld paid the Soll in full, so the cover of 2025 credited the 1.000,00 of reserve share nothing: that
    # is how 2025 froze it, and 2026 leaves what 2025 counted out. The 1.000,00 stay in the reserve, as before #917 (limit).
    'above-the-cap-of-the-finalized-year': ([('6000.00', HV, 'IN', '2025-06-05', (2025, 6), False),
                                             ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '6000.00', False, None, '1000.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(TRANSITION_CASES))
async def test_the_statement_after_a_year_counted_by_the_assigned_month_credits_a_sellers_reserve_share_once(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, credited, listed, paid_2026, in_the_reserve = TRANSITION_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    run_2025 = await _finalized_2025(api, w, payments, credited)
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == (sorted([anna, bernd]) if listed else [bernd])
    assert await _derived(api, run_2026) == ({anna: paid_2026, bernd: '0.00'} if listed else {bernd: '0.00'})
    statement = await _compute_statement(api, run_2026)
    if listed:
        assert _figures(statement, anna) == ('0.00', paid_2026, f'-{paid_2026}')
    frozen = _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), anna)
    assert frozen == Decimal(credited)
    bank = _received(_book([(a, t, d, v, s, False) for a, t, d, v, s, _ in payments]), date(2025, 1, 1), date(2026, 12, 31))
    assert frozen + Decimal(paid_2026 or '0.00') + Decimal(in_the_reserve) == bank
