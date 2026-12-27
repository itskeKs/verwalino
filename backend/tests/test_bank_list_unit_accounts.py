"""#1236: the Umsätze list of a WEG account reads the unit accounts of its plan once per page, not once per unit and month."""
import uuid
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.services.bank_import_service as bank_import_service
from app.services.payment_service import PaymentService
from tests.conftest import APP_RW_URL, MIGRATOR_URL
from tests.financial_coverage_helpers import attest_fixture
from tests.test_invoice_extraction_worker import worker_tenant as worker_tenant

pytestmark = pytest.mark.asyncio
BASE = '/api/bank-transactions'
MONTHS = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember')
# 1200.00 a year and unit (every unit has the same mea): 100.00 Hausgeld a month and unit, whatever the number of units.
ANNUAL = Decimal('1200.00')
CHANGED = 2           # unit 2: owner 2 until 2025-03-31, owner 90 from 2025-04-01
NEW_OWNER = 90
UNPLANNED_OWNER = 91  # holds a unit that was added after the plan was finalized: it has no account


def iban_of(n):
    return f'DE00000000000000{n:04d}'


class World:
    """One organization: property P (WEG, `units` units, one owner each) with a finalized plan 2025, and a second property Q."""

    def __init__(self, api, org, user):
        self.api, self.org, self.user = api, org, user
        self.owner, self.unit, self.receipts, self.plan, self.pending = {}, {}, {}, {}, []
        self.property, self.bank = uuid.uuid4(), uuid.uuid4()
        self.other_property, self.other_bank = uuid.uuid4(), uuid.uuid4()

    def names(self):
        """Every id of the world with a readable name, to compare the answers of two databases."""
        names = {self.property: 'P', self.bank: 'bank P', self.other_property: 'Q', self.other_bank: 'bank Q'}
        names |= {uid: f'unit {key}' for key, uid in self.unit.items()}
        names |= {uid: f'owner {n}' for n, uid in self.owner.items()}
        names |= {uid: f'receipt {name}' for name, uid in self.receipts.items()}
        return {str(uid): name for uid, name in names.items()}

    def add(self, sql, **params):
        self.pending.append((sql, ({'org': self.org} if ':org' in sql else {}) | params))

    async def flush(self):
        pending, self.pending = self.pending, []
        engine = create_async_engine(MIGRATOR_URL)
        try:
            async with AsyncSession(engine) as s:
                for sql, params in pending:
                    await s.execute(text(sql), params)
                await s.commit()
        finally:
            await engine.dispose()


def add_owner(world, n):
    person, owner = uuid.uuid4(), uuid.uuid4()
    world.owner[n] = owner
    world.add("INSERT INTO person(id,organization_id,first_name,last_name,iban) VALUES (:id,:org,'Owner',CAST(:n AS text),:iban)",
              id=person, n=str(n), iban=iban_of(n))
    world.add("INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:id,:org,:person)", id=owner, person=person)


def add_unit(world, key, prop, owner, *, valid_from='2020-01-01', valid_to=None, mea=100):
    """The unit `key` of a property (created once) and one ownership row of `owner` for it."""
    if key not in world.unit:
        world.unit[key] = uuid.uuid4()
        world.add("INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea) "
                  "VALUES (:id,:org,:prop,CAST(:n AS text),'WOHNUNG',60,60,:mea)", id=world.unit[key], prop=prop, n=str(key), mea=mea)
    world.add("INSERT INTO ownership_history(organization_id,unit_id,owner_profile_id,valid_from,valid_to,mea_share) "
              "VALUES (:org,:unit,:owner,CAST(:from AS date),CAST(:to AS date),1000)",
              unit=world.unit[key], owner=world.owner[owner], **{'from': date.fromisoformat(valid_from), 'to': valid_to and date.fromisoformat(valid_to)})


def add_receipt(world, name, bank, day, amount, owner):
    """A pending incoming receipt of owner n whose purpose names the month of `day`."""
    tid = world.receipts[name] = uuid.uuid4()
    world.add("""INSERT INTO bank_transaction(id,organization_id,bank_account_id,booking_date,value_date,amount,counterparty_name,counterparty_iban,purpose,import_hash,status)
        VALUES (:id,:org,:bank,:day,:day,:amount,:name,:iban,:purpose,:hash,'NEU')""",
              id=tid, bank=bank, day=day, amount=Decimal(amount), name=f'Owner {owner}', iban=iban_of(owner),
              purpose=f'Hausgeld {MONTHS[day.month - 1]} {day.year}', hash=tid.hex)


async def finalize(world, prop, total):
    plan = await world.api.post('/api/economic-plans', json={
        'property_id': str(prop), 'plan_year': 2025, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert plan.status_code == 201, plan.text
    body = {'planned_costs': [{'category_code': 'GRUNDSTEUER', 'label': 'Grundsteuer', 'planned_amount': str(total), 'cost_group': 'UMLAGEFAEHIG'}],
            'reserve_contribution_total': '0.00'}
    await attest_fixture(world.api, 'economic_plan', plan.json()['id'], body)
    done = await world.api.post(f"/api/economic-plans/{plan.json()['id']}/finalize", json=body)
    assert done.status_code == 200, done.text
    world.plan[prop] = uuid.UUID(plan.json()['id'])


async def book_payment(world, owner, month, amount):
    created = await world.api.post('/api/payments', json={
        'bank_account_id': str(world.bank), 'direction': 'IN', 'amount': amount, 'value_date': f'2025-{month:02d}-01',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': str(world.owner[owner]), 'period_year': 2025, 'period_month': month})
    assert created.status_code == 201, created.text
    booked = await world.api.post(f"/api/payments/{created.json()['id']}/book")
    assert booked.status_code == 200, booked.text


async def build_world(tenant, *, units, months, annual=ANNUAL, paying=None):
    """A page of receipts of WEG accounts: `units` (at least 6) units over `months` months in P, two units in Q; `annual` a year and unit; the owners 1 to `paying` pay.

    Owner n holds unit n and pays 100.00 Hausgeld in month 1 + (n - 1) % months. Unit 2 changes its owner on 2025-04-01 (owner
    90 from then on): its old owner pays March, its new owner June, and once January too early. Owner 3 pays 60.00 where 100.00
    is open; owner 4 has paid 40.00 of February and pays the remaining 60.00. Owner 5 pays for January 2026, which no plan
    covers. Owner 91 holds a unit that no plan line names (it was added after the plan was finalized). Owner 1 holds unit 1 of P
    and the unit of Q, owner 3 holds unit 3 of P and the second unit of Q: their receipts of Q are on the same page.
    """
    api, seed = tenant
    world = World(api, seed['org_a_id'], seed['user_a_admin_id'])
    for prop, bank, name in ((world.property, world.bank, 'P'), (world.other_property, world.other_bank, 'Q')):
        world.add("INSERT INTO property(id,organization_id,name,management_type) VALUES (:id,:org,:name,'WEG')", id=prop, name=name)
        world.add("INSERT INTO bank_account(id,organization_id,property_id,account_type,label) VALUES (:id,:org,:prop,'LAUFEND',:name)",
                  id=bank, prop=prop, name=name)
    for n in [*range(1, units + 1), NEW_OWNER, UNPLANNED_OWNER]:
        add_owner(world, n)
    for n in range(1, units + 1):
        if n == CHANGED:
            add_unit(world, n, world.property, n, valid_to='2025-04-01')
            add_unit(world, n, world.property, NEW_OWNER, valid_from='2025-04-01')
        else:
            add_unit(world, n, world.property, n)
    add_unit(world, 'Q1', world.other_property, 1)
    add_unit(world, 'Q2', world.other_property, 3)
    await world.flush()
    # Rows inserted in bulk have no statistics until the autovacuum looks at them: a real organization has been analyzed.
    for table in ('unit', 'person', 'owner_profile', 'ownership_history'):
        world.add(f'ANALYZE {table}')
    await world.flush()
    await finalize(world, world.property, annual * units)
    await finalize(world, world.other_property, annual * 2)
    add_unit(world, 'unplanned', world.property, UNPLANNED_OWNER)
    await world.flush()
    await book_payment(world, 4, 2, '40.00')

    def day(month):
        return date(2025, month, 3)

    for n in range(1, (paying or units) + 1):
        if n not in (CHANGED, 3, 4, 5):
            add_receipt(world, f'owner {n}', world.bank, day(1 + (n - 1) % months), '100.00', n)
    add_receipt(world, 'changed unit, old owner', world.bank, day(min(3, months)), '100.00', CHANGED)
    add_receipt(world, 'changed unit, new owner', world.bank, day(min(6, months)), '100.00', NEW_OWNER)
    add_receipt(world, 'changed unit, new owner too early', world.bank, day(1), '100.00', NEW_OWNER)
    add_receipt(world, 'partial', world.bank, day(1), '60.00', 3)
    add_receipt(world, 'rest of a part payment', world.bank, day(2), '60.00', 4)
    add_receipt(world, 'no plan covers the month', world.bank, date(2026, 1, 3), '100.00', 5)
    add_receipt(world, 'target without account', world.bank, day(1), '100.00', UNPLANNED_OWNER)
    add_receipt(world, 'other property', world.other_bank, day(1), '100.00', 1)
    add_receipt(world, 'other property, owner 3', world.other_bank, day(months), '100.00', 3)
    await world.flush()
    for table in ('ownership_history', 'bank_transaction', 'payment'):
        world.add(f'ANALYZE {table}')
    await world.flush()
    return world


async def listing(world, **params):
    return await world.api.get(BASE, params={'limit': 100, **params})


class Reads:
    """The calls of the unit account reads and the SQL statements their outermost call ran."""

    def __init__(self):
        self.statements, self.depth, self.spent, self.calls = [], 0, 0, Counter()


@contextmanager
def observed(monkeypatch, reads):
    """Count the statements run inside `PaymentService.unit_account` and `unit_accounts` (where it exists)."""
    def record(connection, cursor, statement, *rest):
        reads.statements.append(statement)

    def wrap(original, name):
        async def observing(service, *args, **kwargs):
            reads.calls[name] += 1
            outermost, before = reads.depth == 0, len(reads.statements)
            reads.depth += 1
            try:
                return await original(service, *args, **kwargs)
            finally:
                reads.depth -= 1
                if outermost:
                    reads.spent += len(reads.statements) - before
        return observing

    with monkeypatch.context() as patch:
        for name in ('unit_account', 'unit_accounts'):
            if hasattr(PaymentService, name):
                patch.setattr(PaymentService, name, wrap(getattr(PaymentService, name), name))
        event.listen(Engine, 'before_cursor_execute', record)
        try:
            yield
        finally:
            event.remove(Engine, 'before_cursor_execute', record)


async def statements_of_unit_accounts(monkeypatch, tenant, *, units, months):
    world = await build_world(tenant, units=units, months=months)
    reads = Reads()
    with observed(monkeypatch, reads):
        response = await listing(world)
    assert response.status_code == 200, response.text
    print(f'\n#1236 {units} units, {months} months: unit account reads {dict(reads.calls)}, {reads.spent} statements')
    return reads


async def test_a_page_reads_the_unit_accounts_in_a_number_of_statements_that_does_not_grow(worker_tenant, neighbour, monkeypatch):
    small = await statements_of_unit_accounts(monkeypatch, worker_tenant, units=6, months=3)
    large = await statements_of_unit_accounts(monkeypatch, neighbour, units=20, months=12)
    # The page names the months of 2025 of two properties: one plan and one year each, so two reads, whatever the number of
    # units and months; and the statements they run are the same for 6 units and 3 months as for 20 units and 12 months.
    assert small.calls == large.calls == Counter({'unit_accounts': 2}), (dict(small.calls), dict(large.calls))
    assert small.spent == large.spent and large.spent <= 150, (small.spent, large.spent)


async def per_unit_reads(service, unit_ids, economic_plan_id, period_start, period_end, accounting_scope_id=None):
    """The reads that the batch replaced and that stay as its reference: the account of each unit alone."""
    return {unit_id: await service.unit_account(unit_id, economic_plan_id, period_start, period_end, accounting_scope_id)
            for unit_id in unit_ids}


def proposals_of(world, response):
    """What a user sees per receipt: (confidence, requires_review, unallocated, lines as (unit, month, amount, open amount))."""
    units = {str(uid): key for key, uid in world.unit.items()}
    owners = {str(uid): n for n, uid in world.owner.items()}
    names = {str(uid): name for name, uid in world.receipts.items()}
    return {names[item['id']]: [
        (s['target_name'], s['confidence'], s['requires_review'], Decimal(s['unallocated_amount']), sorted(
            (units[line['unit_id']], owners[line['owner_profile_id']], line['payment_type'], line['period_year'], line['period_month'],
             Decimal(line['amount']), Decimal(line['open_amount'])) for line in s['lines']))
        for s in item['suggestions']] for item in response.json()['items']}


def hausgeld(unit, owner, month, amount, open_amount=None):
    return (unit, owner, 'HAUSGELD_VORSCHUSS', 2025, month, Decimal(amount), Decimal(open_amount or amount))


async def test_the_proposals_of_a_page_are_those_of_the_reads_of_each_unit_alone(worker_tenant, monkeypatch):
    world = await build_world(worker_tenant, units=12, months=6)
    batched = await listing(world)
    monkeypatch.setattr(PaymentService, 'unit_accounts', per_unit_reads, raising=False)
    reference = await listing(world)
    assert batched.status_code == reference.status_code == 200, (batched.text, reference.text)
    assert batched.json() == reference.json()
    # By hand: 100.00 Hausgeld a month and unit (1200.00 a year over equal mea); owner n pays month 1 + (n - 1) % 6.
    full = {f'owner {n}': [(f'Owner {n}', 'HIGH', False, Decimal('0.00'), [hausgeld(n, n, 1 + (n - 1) % 6, '100.00')])]
            for n in (1, 6, 7, 8, 9, 10, 11, 12)}
    assert proposals_of(world, batched) == full | {
        # Unit 2 changes its owner on 2025-04-01: the claim of March is owed by the old owner, the one of June by the new one.
        'changed unit, old owner': [('Owner 2', 'HIGH', False, Decimal('0.00'), [hausgeld(2, 2, 3, '100.00')])],
        'changed unit, new owner': [('Owner 90', 'HIGH', False, Decimal('0.00'), [hausgeld(2, 90, 6, '100.00')])],
        'changed unit, new owner too early': [],
        # 60.00 where 100.00 is open: one position, so the amount is the receipt's, and it needs a review.
        'partial': [('Owner 3', 'MEDIUM', True, Decimal('0.00'), [hausgeld(3, 3, 1, '60.00', '100.00')])],
        # 40.00 of February are booked: 60.00 are open and the receipt pays them.
        'rest of a part payment': [('Owner 4', 'HIGH', False, Decimal('0.00'), [hausgeld(4, 4, 2, '60.00')])],
        'no plan covers the month': [],
        'target without account': [],
        # The accounts of Q are those of its two units, not of the units that the same owners hold in P.
        'other property': [('Owner 1', 'HIGH', False, Decimal('0.00'), [hausgeld('Q1', 1, 1, '100.00')])],
        'other property, owner 3': [('Owner 3', 'HIGH', False, Decimal('0.00'), [hausgeld('Q2', 3, 6, '100.00')])],
    }


@pytest_asyncio.fixture
async def neighbour(confirmed_second_factor):
    """A second organization with its own user and client (the recipe of `worker_tenant`)."""
    import os
    import httpx
    import psycopg2
    from app.core.config import settings
    from app.core.deployment_policy import get_deployment_policy
    from app.core.security import create_session_token
    from app.main import app
    org, user = uuid.uuid4(), uuid.uuid4()
    with psycopg2.connect(os.environ['HV_DATABASE_URL_SYNC']) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO organization (id,name) VALUES (%s,'Neighbour of the unit accounts')", (str(org),))
        cur.execute('INSERT INTO "user" (id,organization_id,email,password_hash,display_name) VALUES (%s,%s,%s,%s,%s)',
                    (str(user), str(org), f'{user}@unit-accounts.invalid', 'unused-fixture-password', 'Neighbour'))
        cur.execute("INSERT INTO membership (id,organization_id,user_id,role) VALUES (%s,%s,%s,'OWNER_ADMIN')",
                    (str(uuid.uuid4()), str(org), str(user)))
    if get_deployment_policy().deployment_mode == 'hosted':
        confirmed_second_factor(org, user)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                 cookies={settings.session_cookie_name: create_session_token(user, org)}) as client:
        yield client, {'org_a_id': org, 'user_a_admin_id': user}


@asynccontextmanager
async def service_of(world):
    """A `PaymentService` of the world's organization as the application role sees it (row-level security on)."""
    engine = create_async_engine(APP_RW_URL)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                  {'org': str(world.org), 'user': str(world.user)})
            yield PaymentService(session, world.org, world.user)
    finally:
        await engine.dispose()


async def test_the_batch_never_reads_the_account_of_another_organization(worker_tenant, neighbour):
    """The neighbour has the same unit numbers, the same owners (names and IBANs) and a plan of twice the amount."""
    world = await build_world(worker_tenant, units=6, months=3)
    other = await build_world(neighbour, units=6, months=3, annual=2 * ANNUAL)
    mine, theirs = await listing(world), await listing(other)
    assert mine.status_code == theirs.status_code == 200, (mine.text, theirs.text)
    open_amounts = lambda response: {line['open_amount'] for item in response.json()['items'] for s in item['suggestions'] for line in s['lines']}
    # 100.00 a month and unit against 200.00; 40.00 of February are paid, so owner 4 has 60.00 against 160.00 open.
    assert open_amounts(mine) == {'100.00', '60.00'} and open_amounts(theirs) == {'200.00', '160.00'}
    foreign = [str(uid) for uid in (*other.unit.values(), *other.owner.values(), *other.plan.values())]
    assert not [uid for uid in foreign if uid in mine.text]
    start, end = date(2025, 1, 1), date(2025, 12, 31)
    mine_units = [world.unit[n] for n in (1, 2, 3, 4, 5, 6)]
    async with service_of(world) as service:
        batch = await service.unit_accounts(mine_units, world.plan[world.property], start, end)
        assert set(batch) == set(mine_units)
        assert batch == await per_unit_reads(service, mine_units, world.plan[world.property], start, end)
    for foreign_units in ([*mine_units, other.unit[1]], [other.unit[1]]):
        async with service_of(world) as service:
            with pytest.raises(HTTPException) as refused:
                await service.unit_accounts(foreign_units, world.plan[world.property], start, end)
            assert (refused.value.status_code, refused.value.detail) == (404, 'Einheit nicht gefunden.')
    async with service_of(world) as service:
        with pytest.raises(HTTPException) as refused:
            await service.unit_accounts(mine_units, other.plan[other.property], start, end)
        assert (refused.value.status_code, refused.value.detail) == (404, 'Wirtschaftsplan nicht gefunden.')


async def test_an_owner_is_a_target_only_where_a_receipt_of_the_month_can_meet_him(worker_tenant, monkeypatch):
    """The accounts of every unit are read for the page, but a target is built only for an owner that meets a receipt of the month."""
    world = await build_world(worker_tenant, units=12, months=6)
    original = bank_import_service.suggest_matches
    targets_of = {}

    def observing(transaction, targets):
        targets_of[transaction.import_hash] = sorted(target.name for target in targets)
        return original(transaction, targets)

    monkeypatch.setattr(bank_import_service, 'suggest_matches', observing)
    response = await listing(world, bank_account_id=str(world.bank))
    assert response.status_code == 200, response.text
    # January of P: the receipts of owner 1, owner 7, owner 3 (partial), owner 90 (not yet an owner) and owner 91. Owner 90 holds
    # nothing in January, so twelve owners of units, owner 90 and the owners of the other months are no targets.
    assert targets_of[world.receipts['owner 1'].hex] == ['Owner 1', 'Owner 3', 'Owner 7', 'Owner 91']
    # June: the receipts of owner 6, owner 12 and owner 90, who owns unit 2 from April.
    assert targets_of[world.receipts['owner 6'].hex] == ['Owner 12', 'Owner 6', 'Owner 90']
