"""#982: the Umsätze list of a crowded account answers concurrent requests within a bound and reads only what its page can use."""
import asyncio
import time
import uuid
from collections import Counter
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.services.payment_service import PaymentService
from tests.conftest import MIGRATOR_URL
from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant

pytestmark = pytest.mark.asyncio
BASE = '/api/bank-transactions'
LEASES = 200
# The bound of the issue: three concurrent lists of an account with 200 open leases answer in under 3 s each.
BOUND_SECONDS = 3.0
MONTHS = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember')
TENANT = 7
# Tenants 100 to 134 each pay once, in month 1 + n % 12; tenants 150 to 152 meet a receipt by name or IBAN only.
OTHERS = range(100, 135)
NAME_ONLY, IBAN_ONLY, SAME_NAME_OTHER_IBAN, OTHER_IBAN = 150, 151, 152, 153
PAGE = 12 + len(OTHERS) + 3


def iban_of(n):
    return f'DE00000000000000{n:04d}'


@pytest_asyncio.fixture
async def crowded(worker_tenant):
    """One property with 200 leases from 2025-01-01 (700.00 cold rent and 150.00 advance a month, nothing paid) and a page
    of 50 pending receipts of 2025.

    Tenant n is the person `Mieter <n>` with the IBAN `DE00000000000000<n>`. Twelve receipts of 850.00 name tenant 7, one per
    month; 35 name tenants 100 to 134 by name and IBAN; three name tenants 150 to 152 so that only the name, only the IBAN,
    or a known IBAN of another tenant meets them.
    """
    api, seed = worker_tenant
    org = seed['org_a_id']
    ids = {key: uuid.uuid4() for key in ('property', 'bank')} | {'org': org}
    rows = [{key: uuid.uuid4() for key in ('unit', 'person', 'tenant', 'lease')} | {'n': str(n)} for n in range(LEASES)]
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            await s.execute(text("INSERT INTO property(id,organization_id,name,management_type) VALUES (:property,:org,'Crowded','WEG')"), ids)
            await s.execute(text("INSERT INTO bank_account(id,organization_id,property_id,account_type,label) VALUES (:bank,:org,:property,'LAUFEND','Crowded')"), ids)
            for sql in (
                "INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea) VALUES (:unit,:org,:property,CAST(:n AS text),'WOHNUNG',60,60,1)",
                "INSERT INTO person(id,organization_id,first_name,last_name,iban) VALUES (:person,:org,'Mieter',CAST(:n AS text),:iban)",
                "INSERT INTO tenant_profile(id,organization_id,person_id) VALUES (:tenant,:org,:person)",
                "INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,base_rent,advance_payment) VALUES (:lease,:org,:unit,:tenant,'2025-01-01',700,150)",
            ):
                await s.execute(text(sql), [row | ids | {'iban': iban_of(int(row['n']))} for row in rows])
            await s.commit()
    finally:
        await engine.dispose()
    receipts = {month: await receipt(ids, month) for month in range(1, 13)}
    others = {n: await receipt(ids, 1 + n % 12, tenant=n) for n in OTHERS}
    special = {
        NAME_ONLY: await receipt(ids, 3, tenant=NAME_ONLY, iban=None),
        IBAN_ONLY: await receipt(ids, 4, tenant=IBAN_ONLY, name='Anderer Name'),
        SAME_NAME_OTHER_IBAN: await receipt(ids, 5, tenant=SAME_NAME_OTHER_IBAN, iban=iban_of(OTHER_IBAN)),
    }
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with AsyncSession(engine) as s:
            # Rows inserted in bulk have no statistics until the autovacuum looks at them, minutes later: the planner then
            # chooses plans for empty tables and the first lists take tens of seconds. A real account has been analyzed.
            for table in ('unit', 'person', 'tenant_profile', 'lease_agreement', 'bank_transaction'):
                await s.execute(text(f'ANALYZE {table}'))
            await s.commit()
    finally:
        await engine.dispose()
    return api, ids, rows, receipts, others, special


async def receipt(ids, month, *, amount='850.00', purpose=None, tenant=TENANT, name=None, iban=True):
    """A pending incoming receipt of a month of 2025 from tenant n (name and IBAN as given; the purpose names the month)."""
    tid = uuid.uuid4()
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as s:
            await s.execute(text("""INSERT INTO bank_transaction(id,organization_id,bank_account_id,booking_date,value_date,amount,counterparty_name,counterparty_iban,purpose,import_hash,status)
              VALUES (:id,:org,:bank,:day,:day,:amount,:name,:iban,:purpose,:hash,'NEU')"""),
                {'id': tid, 'org': ids['org'], 'bank': ids['bank'], 'day': date(2025, month, 3), 'amount': Decimal(amount),
                 'name': name or f'Mieter {tenant}', 'iban': iban_of(tenant) if iban is True else iban,
                 'purpose': purpose or f'Warmmiete {MONTHS[month - 1]} 2025', 'hash': tid.hex})
            await s.commit()
    finally:
        await engine.dispose()
    return str(tid)


async def timed_list(api, bank, limit=50):
    started = time.perf_counter()
    response = await api.get(BASE, params={'bank_account_id': str(bank), 'limit': limit})
    return response, time.perf_counter() - started


def lines_of(suggestion):
    """The (type, year, month, amount) of every line of a suggestion."""
    return {(line['payment_type'], line['period_year'], line['period_month'], Decimal(line['amount']))
            for line in suggestion['lines']}


def warm_rent(month):
    return {('KALTMIETE', 2025, month, Decimal('700.00')), ('NK_VORAUSZAHLUNG', 2025, month, Decimal('150.00'))}


async def test_three_concurrent_lists_of_two_hundred_open_leases_answer_within_the_bound(crowded):
    api, ids, rows, *_ = crowded
    # A warm pool, as a running server has: the first request on each connection plans the database functions it calls.
    warm = await asyncio.gather(*[timed_list(api, ids['bank']) for _ in range(3)])
    answers = await asyncio.gather(*[timed_list(api, ids['bank']) for _ in range(3)])
    seconds = sorted(round(took, 2) for _, took in answers)
    print(f'\n#982 {LEASES} leases, {PAGE} receipts: first three lists {sorted(round(t, 2) for _, t in warm)} s, '
          f'then three concurrent lists {seconds} s')
    for response, _ in answers:
        assert response.status_code == 200, response.text
        assert len(response.json()['items']) == PAGE
    assert max(seconds) < BOUND_SECONDS, f'answered after {seconds} s; the bound is {BOUND_SECONDS} s each'


async def test_a_list_reads_only_the_leases_its_receipts_can_meet_and_each_once(crowded, monkeypatch):
    api, ids, rows, *_ = crowded
    original = PaymentService.tenant_statement_in_current_scope
    read = Counter()

    async def observe(service, lease, *args, **kwargs):
        read[lease.id] += 1
        return await original(service, lease, *args, **kwargs)

    monkeypatch.setattr(PaymentService, 'tenant_statement_in_current_scope', observe)
    response, _ = await timed_list(api, ids['bank'])
    assert response.status_code == 200, response.text
    # Twelve months name twelve periods, but the statement of a lease covers the whole year (#806): once per lease. Of the
    # 200 leases only the tenants the page names are read: tenant 152's receipt carries the IBAN of tenant 153.
    named = [TENANT, *OTHERS, NAME_ONLY, IBAN_ONLY, OTHER_IBAN]
    assert read == Counter({rows[n]['lease']: 1 for n in named})


async def test_every_receipt_is_suggested_with_the_open_items_of_its_own_month(crowded):
    api, ids, rows, receipts, others, special = crowded
    response, _ = await timed_list(api, ids['bank'])
    assert response.status_code == 200, response.text
    listed = {item['id']: item for item in response.json()['items']}
    assert len(listed) == PAGE
    for month, tid in receipts.items():
        [suggestion] = listed[tid]['suggestions']
        assert suggestion['confidence'] == 'HIGH' and suggestion['unallocated_amount'] == '0.00', (month, suggestion)
        assert {line['lease_agreement_id'] for line in suggestion['lines']} == {str(rows[TENANT]['lease'])}
        assert lines_of(suggestion) == warm_rent(month)
    for n, tid in others.items():
        [suggestion] = listed[tid]['suggestions']
        assert suggestion['confidence'] == 'HIGH' and suggestion['target_name'] == f'Mieter {n}'
        assert {line['lease_agreement_id'] for line in suggestion['lines']} == {str(rows[n]['lease'])}
        assert lines_of(suggestion) == warm_rent(1 + n % 12)


async def test_a_receipt_meeting_a_tenant_by_name_or_iban_only_keeps_its_suggestion(crowded):
    api, ids, rows, receipts, others, special = crowded
    response, _ = await timed_list(api, ids['bank'])
    listed = {item['id']: item for item in response.json()['items']}
    # The name alone: no IBAN on the receipt, so no HIGH confidence.
    [by_name] = listed[special[NAME_ONLY]]['suggestions']
    assert (by_name['target_name'], by_name['confidence'], by_name['requires_review']) == (f'Mieter {NAME_ONLY}', 'MEDIUM', False)
    assert lines_of(by_name) == warm_rent(3)
    # The IBAN alone: another name on the receipt asks for a review.
    [by_iban] = listed[special[IBAN_ONLY]]['suggestions']
    assert (by_iban['target_name'], by_iban['confidence'], by_iban['requires_review']) == (f'Mieter {IBAN_ONLY}', 'MEDIUM', True)
    assert 'Name weicht ab – bitte prüfen.' in by_iban['reasons'] and lines_of(by_iban) == warm_rent(4)
    # The name of tenant 152 with the known IBAN of tenant 153 excludes 152 and meets 153 by the IBAN.
    [other_iban] = listed[special[SAME_NAME_OTHER_IBAN]]['suggestions']
    assert other_iban['target_name'] == f'Mieter {OTHER_IBAN}' and other_iban['requires_review'] is True
    assert {line['lease_agreement_id'] for line in other_iban['lines']} == {str(rows[OTHER_IBAN]['lease'])}


async def test_booked_payments_reduce_only_the_open_items_of_their_own_month(crowded):
    api, ids, rows, receipts, others, special = crowded
    lease, tenant = str(rows[TENANT]['lease']), str(rows[TENANT]['tenant'])

    async def book(tid, lines):
        answer = await api.post(f'{BASE}/{tid}/assign', json={'lines': [
            {'payment_type': kind, 'amount': amount, 'period_year': 2025, 'period_month': month,
             'lease_agreement_id': lease, 'tenant_profile_id': tenant} for kind, amount, month in lines]})
        assert answer.status_code == 200, answer.text

    # January is paid in full and February's cold rent only: 150.00 of February stays open, March to December stay at 850.00.
    await book(receipts[1], [('KALTMIETE', '700.00', 1), ('NK_VORAUSZAHLUNG', '150.00', 1)])
    paid_cold = await receipt(ids, 2, amount='700.00', purpose='Kaltmiete Februar 2025')
    await book(paid_cold, [('KALTMIETE', '700.00', 2)])
    again_january = await receipt(ids, 1)
    february_advance = await receipt(ids, 2, amount='150.00', purpose='Nebenkosten Februar 2025')
    february_all = await receipt(ids, 2)
    response, _ = await timed_list(api, ids['bank'], limit=100)
    assert response.status_code == 200, response.text
    listed = {item['id']: item for item in response.json()['items']}
    assert receipts[1] not in listed and paid_cold not in listed
    assert listed[again_january]['suggestions'] == []
    assert listed[february_all]['suggestions'] == []
    assert lines_of(listed[february_advance]['suggestions'][0]) == {('NK_VORAUSZAHLUNG', 2025, 2, Decimal('150.00'))}
    for month in range(3, 13):
        assert lines_of(listed[receipts[month]]['suggestions'][0]) == warm_rent(month)


async def test_a_lease_that_begins_or_ends_inside_the_year_is_suggested_only_in_its_months(crowded):
    api, ids, rows, receipts, others, special = crowded
    late, early = 160, 161
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with AsyncSession(engine) as s:
            # Tenant 160 moves in on 2025-07-01; the lease of tenant 161 ends on 2025-03-31 (valid_to is the first day after).
            await s.execute(text("UPDATE lease_agreement SET valid_from='2025-07-01' WHERE id=:lease"), {'lease': rows[late]['lease']})
            await s.execute(text("UPDATE lease_agreement SET valid_to='2025-04-01' WHERE id=:lease"), {'lease': rows[early]['lease']})
            await s.commit()
    finally:
        await engine.dispose()
    june, july = await receipt(ids, 6, tenant=late), await receipt(ids, 7, tenant=late)
    march, april = await receipt(ids, 3, tenant=early), await receipt(ids, 4, tenant=early)
    response, _ = await timed_list(api, ids['bank'], limit=100)
    assert response.status_code == 200, response.text
    listed = {item['id']: item for item in response.json()['items']}
    assert listed[june]['suggestions'] == [] and listed[april]['suggestions'] == []
    assert lines_of(listed[july]['suggestions'][0]) == warm_rent(7)
    assert lines_of(listed[march]['suggestions'][0]) == warm_rent(3)
