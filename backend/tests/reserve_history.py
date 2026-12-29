"""A WEG property in memory for the reserve ledger of an asset report (#466), without a database.

The database reads behind `ReserveLedgerService.read_with_record` are answered from lists; the service, the payment record and
the engine run for real. `History.play` books payments and finalizes statements and asset reports one after the other, as a
manager does over the years, and every ledger is frozen as the next one reads it. The step factories below name the events.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.engine.mietkonto import OwnerAdvanceChargeInput
from app.engine.payment_blocks import BlockInputs, record_parts
from app.engine.payment_placement import BLOCKS_FROM, PLACED_FROM, at_least
from app.engine.reserve_ledger import reserve_totals
from app.engine.rounding import distribute_amount
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import OwnerPayment, credit_to_units, unit_expected_charges
from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.weg_payment_year_repo import TYPES, WegPaymentYearRepository
from app.services import reserve_plan_year, weg_settlement_service
from app.services.payment_service import PaymentService, dated_plan_soll
from app.services.reserve_ledger_service import ReserveLedgerService

D = date
DAY = timedelta(days=1)
CENT, ZERO = Decimal('0.01'), Decimal('0.00')


def uid(name) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, str(name))


ORG, USER, PROPERTY = uid('org'), uid('user'), uid('property')
SCOPE = SimpleNamespace(id=uid('scope'), whole_property=True, scope_type='WEG')


# --------------------------------------------------------------------------------------------------- periods, plans, owners
def year(y):
    return D(y, 1, 1), D(y, 12, 31)


def half(y, n):
    return (D(y, 1, 1), D(y, 6, 30)) if n == 1 else (D(y, 7, 1), D(y, 12, 31))


def quarter(y, n):
    return D(y, 3 * n - 2, 1), D(y + n // 4, 3 * n % 12 + 1, 1) - DAY


def fiscal(y):
    return D(y, 7, 1), D(y + 1, 6, 30)


H1, H2, H26, H26B, H27, H27B = half(2025, 1), half(2025, 2), half(2026, 1), half(2026, 2), half(2027, 1), half(2027, 2)
FEB, MAR, AUG = D(2025, 2, 1), D(2025, 3, 1), D(2025, 8, 1)


def plan(period, advance='7800', reserve='3600', unit='u', more=()):
    """A finalized plan: its period and, per unit, the Hausgeld advance of the year and the reserve in it."""
    return period, ((unit, Decimal(advance), Decimal(reserve)), *((u, Decimal(a), Decimal(r)) for u, a, r in more))


CAL = tuple(plan(year(y)) for y in (2025, 2026, 2027, 2028))
FIS = tuple(plan(fiscal(y)) for y in (2024, 2025, 2026))


def calendar_with(advance, reserve):
    """`CAL` with other figures for 2025."""
    return (plan(year(2025), advance, reserve), *CAL[1:])


def holds(owner, since=D(2000, 1, 1), until=None, unit='u'):
    """An ownership: `until` is the first day not held."""
    return SimpleNamespace(owner=owner, unit=unit, since=since, until=until)


ANNA = (holds('Anna'),)


def sold(day):
    return holds('Anna', until=day), holds('Bernd', since=day)


# ----------------------------------------------------------------------------------------------------------------- the events
def hg(amount='4200', day=FEB, owner='Anna', name='H'):
    return 'pay', name, 'HAUSGELD_VORSCHUSS', Decimal(amount), day, owner


def ra(amount='3600', day=FEB, owner='Anna', name='R'):
    """A Rücklagenanteil; a negative amount is one booked as „Ausgang“."""
    return 'pay', name, 'RUECKLAGENANTEIL', Decimal(amount), day, owner


def wd(amount, day, name='W'):
    return 'pay', name, 'RUECKLAGENENTNAHME', Decimal(amount), day, None


def storno(name):
    return 'storno', name


def report(period):
    return 'final', 'VERMOEGENSBERICHT', *period


def annual(period):
    return 'final', 'WEG_JAHRESABRECHNUNG', *period


def manual(period, amount):
    """A „Sonstige Korrektur“ typed by hand, dated the last day of `period`."""
    return 'manual', period, Decimal(amount)


def counter():
    """The counter-entry of the last entry typed by hand."""
    return ('counter',)


def assign(name, amount):
    """The reserve part of a Hausgeld payment typed by hand."""
    return 'assign', name, Decimal(amount)


def opening(period, amount):
    return 'opening', period, Decimal(amount)


def plans(new):
    return 'plans', new


def sold_late(holdings):
    """The sale is entered; the finalized plans are not corrected and name the owner before."""
    return 'sold_late', holdings


def twin(index):
    """A second standing plan of the period of plan `index`."""
    return 'twin', index


def no_time(what, key):
    """`economic_plan.finalized_at` and `payment.booked_at` are nullable."""
    return 'no_time', what, key


def names(name, y, month):
    """The month a Hausgeld payment names."""
    return 'names', name, y, month


def engine(version=None, typed_closing=None):
    """The engine that finalizes from here on (None: the released one); `typed_closing` is the balance a v0.1.x statement states."""
    return 'engine', version, typed_closing


UPDATE = ('update',)    # the installation gets the rule: a history that names it is computed without the rule before


class History:
    """The bookings, plans, owners and finalized ledgers of one property; `rule=False` computes every ledger without the
    whole-plan-year rule (today's ledger)."""

    def __init__(self, monkeypatch, plan_set=CAL, holdings=ANNA, *, rule=True):
        self.holdings, self.rule = tuple(holdings), rule
        self.clock = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
        self.payments, self.entries, self.versions, self.book, self.chains, self.chain_of = {}, [], [], [], {}, {}
        self.version, self.typed_closing = None, None
        for spec in plan_set:
            self._add_plan(spec, self.clock - timedelta(days=400))
        self._fake(monkeypatch)

    # ------------------------------------------------------------------------------------------------------------- playing
    async def play(self, *steps):
        """Every finalized ledger of `steps` in order, as frozen; a refused one is its error code."""
        if UPDATE in steps:
            rule, self.rule = self.rule, False
        ledgers = []
        for verb, *args in steps:
            if verb == 'update':
                self.rule = rule
            elif verb == 'final':
                ledgers.append(await self.finalize(*args))
            else:
                getattr(self, f'_{verb}')(*args)
        return ledgers

    def tick(self, floor=None):
        """The next moment of the history, at noon of `floor` at the earliest."""
        self.clock += timedelta(minutes=1)
        if floor:
            self.clock = max(self.clock, datetime(floor.year, floor.month, floor.day, 12, tzinfo=timezone.utc))
        return self.clock

    def _add_plan(self, spec, now):
        (start, end), units = spec
        index = len(self.versions)

        def cells(which):
            found = []
            for unit, *amounts in units:
                owners = sorted({h.owner for h in self.holdings if h.unit == unit and h.since <= start
                                 and (h.until is None or h.until > start)})
                for owner, amount in zip(owners, distribute_amount(amounts[which], [Decimal(1)] * len(owners))):
                    found.append((uid(unit), uid(owner), amount))
            return found
        advance, reserve = cells(0), cells(1)
        payload = {'n': index, 'result': {'owners': [
            {'unit_id': str(u), 'owner_profile_id': str(o), 'annual_advance': format(a, '.2f')} for u, o, a in advance]}}
        for position, old in enumerate(self.versions):
            if old.superseded_by_id is None and old.period_start <= end and old.period_end >= start:
                self.versions[position] = SimpleNamespace(**{**vars(old), 'superseded_by_id': uid(('plan', index))})
        self.versions.append(SimpleNamespace(
            id=uid(('plan', index)), period_start=start, period_end=end, finalized_at=now, superseded_by_id=None,
            monthly_due_day=None, reserve_contribution_total=sum(u[2] for u in units), snapshot_sha256='',
            snapshot_payload=payload, advance=advance, reserve=reserve, property_id=PROPERTY, plan_year=start.year, spec=spec))

    def _pay(self, name, kind, amount, day, owner):
        now, out = self.tick(day + DAY), kind == 'RUECKLAGENENTNAHME'
        self.payments[name] = SimpleNamespace(
            id=uid(('payment', name)), owner_profile_id=None if owner is None else uid(owner), unit_id=None, payment_type=kind,
            direction='OUT' if (amount < 0) != out else 'IN', amount=abs(amount), period_year=day.year, period_month=day.month,
            value_date=day, status='booked', booked_at=now, created_at=now, reversed_by_id=None, reverses_id=None,
            bank_account_id=uid('bank'), note=None, reserve_cost_entry_id=uid('cost'), reserve_register_entry_id=uid('resolution'))

    def _storno(self, name):
        original = self.payments[name]
        now = self.tick()
        reversal = SimpleNamespace(**{**vars(original), 'id': uid(('storno', name)), 'booked_at': now, 'created_at': now,
                                      'direction': 'OUT' if original.direction == 'IN' else 'IN', 'reverses_id': original.id})
        self.payments[name] = SimpleNamespace(**{**vars(original), 'reversed_by_id': reversal.id})
        self.payments[name + "'"] = reversal

    def _entry(self, period, day, component, amount):
        return SimpleNamespace(
            id=uid(('entry', len(self.entries))), period=period, entry_date=day, component=component, amount=amount,
            payment_id=None, reason='typed', created_at=self.tick(), reverses_entry_id=None, unit_id=None, cost_entry_id=None,
            register_entry_id=None)

    def _manual(self, period, amount):
        self.tick(period[1] + DAY)
        self.entries.append(self._entry(period, period[1], 'OVERRIDE', amount))

    def _counter(self):
        last = self.entries[-1]
        back = self._entry(last.period, last.entry_date, last.component, -last.amount)
        back.reverses_entry_id = last.id
        self.entries.append(back)

    def _assign(self, name, amount):
        paid = self.payments[name]
        entry = self._entry(None, paid.value_date, 'CONTRIBUTION', amount)
        entry.payment_id = paid.id
        self.entries.append(entry)

    def _opening(self, period, amount):
        self.entries.append(self._entry(period, period[0], 'OPENING', amount))

    def _plans(self, new):
        now = self.tick()
        standing = [p.spec for p in self.versions if p.superseded_by_id is None]
        for spec in new:
            if spec not in standing:
                self._add_plan(spec, now)

    def _sold_late(self, holdings):
        self.tick()
        self.holdings = tuple(holdings)

    def _twin(self, index):
        self.versions.append(SimpleNamespace(**{**vars(self.versions[index]), 'id': uid(('twin', len(self.versions)))}))

    def _no_time(self, what, key):
        if what == 'plan':
            self.versions[key] = SimpleNamespace(**{**vars(self.versions[key]), 'finalized_at': None})
        else:
            self.payments[key] = SimpleNamespace(**{**vars(self.payments[key]), 'booked_at': None})

    def _names(self, name, y, month):
        self.payments[name].period_year, self.payments[name].period_month = y, month

    def _engine(self, version, typed_closing):
        self.version, self.typed_closing = version, typed_closing

    # ---------------------------------------------------------------------------------------------------------- finalizing
    def session(self):
        return _Session(self)

    def _own_plan(self, start, end):
        return next((p for p in self.versions if p.superseded_by_id is None and (p.period_start, p.period_end) == (start, end)), None)

    def draft(self, run_type, start, end):
        """The next draft of the chain of its kind and period: the first statement, else a correction."""
        key = (run_type, start, end)
        own = self._own_plan(start, end)
        run = SimpleNamespace(
            id=uid((*key, len(self.chains.get(key, [])))), run_type=run_type, period_start=start, period_end=end, status='draft',
            economic_plan_id=own.id if run_type == 'WEG_JAHRESABRECHNUNG' and own else None, management_mandate_id=None,
            property_id=PROPERTY, engine_version=self.version or weg_settlement_service.ENGINE_VERSION,
            snapshot_payload=None, superseded_by_id=None)
        self.chain_of[run.id] = key
        return run

    async def finalize(self, run_type, start, end):
        key = (run_type, start, end)
        annual_statement = run_type == 'WEG_JAHRESABRECHNUNG'
        own = self._own_plan(start, end)
        if annual_statement and own is None:
            return 'no plan'
        run = self.draft(*key)
        version = run.engine_version
        now = self.tick(end + 10 * DAY)
        with ExitStack() as older:
            if at_least(version, BLOCKS_FROM):
                older.enter_context(patch.object(weg_settlement_service, 'ENGINE_VERSION', version))
            if not (self.rule and at_least(version, PLACED_FROM)):

                async def today(service, run, ledger, *args):
                    return ledger
                older.enter_context(patch.object(reserve_plan_year, 'plan_year_ledger', today))
            service = ReserveLedgerService(self.session(), ORG, USER)
            try:
                ledger, record = await service.read_with_record(run)
            except HTTPException as refusal:
                return refusal.detail['code'] if isinstance(refusal.detail, dict) else str(refusal.detail)
            if version == 'm4.4.0':     # v0.4.0 had no split row at all
                split = sum((Decimal(row['amount']) for row in ledger['entries'] if row.get('correction')), ZERO)
                ledger = {**ledger, **reserve_totals(
                    Decimal(ledger['opening_balance']), Decimal(ledger['contributions_total']) - split,
                    *(Decimal(ledger[k]) for k in ('withdrawals_total', 'overrides_total', 'late_cash_total'))),
                    'entries': [row for row in ledger['entries'] if not row.get('correction')]}
            if any(row['kind'] == 'UNASSIGNED' for row in ledger['entries']):
                return 'RESERVE_ASSIGNMENT_REQUIRED'
            payload = {'engine_version': version, 'reserve_ledger': ledger, 'run_type': run_type, 'inputs': {}}
            if annual_statement:
                payload['inputs'] = await self._frozen_inputs(service, run, own, record, at_least(version, PLACED_FROM))
        if version == 'v0.1':           # v0.1.x: a reserve development and no ledger
            development = {k: ledger[k] for k in ('opening_balance', 'closing_balance')}
            if self.typed_closing is not None:
                development['closing_balance'] = self.typed_closing
            payload = {'engine_version': version, 'run_type': run_type, 'inputs': payload['inputs'],
                       'result': {'reserve_development': development}}
        run.snapshot_payload = json.loads(json.dumps(payload))      # what a JSON column gives back
        run.status, run.finalized_at, run.created_at = 'finalized', now, now
        self.chains.setdefault(key, []).append(run)
        self.book.append(run)
        if version == 'v0.1':
            return {**development, 'entries': [], 'opening_corrections': '0.00'}
        return run.snapshot_payload['reserve_ledger']

    async def _frozen_inputs(self, service, run, own, record, placed):
        """The figures an annual statement freezes and a later one reads."""
        shares = await service.record_service().owner_plan_charge_totals(own, run.period_start, run.period_end)
        soll, paid, levy = dated_plan_soll(shares), record.paid_by_owner(), record.levy_by_owner()
        holders = await CoverageDeclarationRepository(service.session, ORG).unit_owners(run)
        roster = sorted({uuid.UUID(o) for o, held in holders.items() if held} | set(soll) | set(record.payers), key=str)
        inputs = {
            'payment_record': record.payload(),
            'paid_advances': [{'owner_profile_id': str(o), 'paid_total': format(paid.get(o, ZERO), '.2f')} for o in roster],
            'plan_advances': [{'owner_profile_id': str(o), 'plan_advance_total': format(a, '.2f')} for o, a in soll.items()],
            'levy_paid': [{'owner_profile_id': str(o), 'paid_total': format(levy.get(o, ZERO), '.2f')} for o in roster]}
        if not placed:
            del inputs['payment_record']
        return inputs

    # ------------------------------------------------------------------------------------------------- what the database says
    def standing(self):
        return [chain[-1] for chain in self.chains.values()]

    def root_of(self, run_id):
        chain = self.chains.get(self.chain_of.get(run_id), [])
        return chain[0].id if chain else run_id

    def owner_rows(self):
        return [p for p in self.payments.values() if p.owner_profile_id is not None and p.payment_type in TYPES]

    def ownership(self):
        return [OwnerPeriodInput(uid(h.unit), uid(h.owner), h.since, None if h.until is None else h.until - DAY, Decimal(100))
                for h in self.holdings]

    def statement_row(self, run):
        inputs = run.snapshot_payload.get('inputs')
        rows = (run.snapshot_payload.get('reserve_ledger') or {}).get('entries') or []
        return SimpleNamespace(
            id=run.id, period_start=run.period_start, period_end=run.period_end, finalized_at=run.finalized_at,
            engine_version=run.engine_version, inputs=json.dumps(inputs), ledger_rows=json.dumps(rows), scope_id=SCOPE.id,
            chain=self.root_of(run.id))

    def _fake(self, monkeypatch):
        history = self

        async def current_scope(repo, run):
            return SCOPE

        async def finalized(repo, run, guard_end=None):
            return [(x, SCOPE) for x in sorted(history.standing(), key=lambda x: (
                -x.period_end.toordinal(), x.run_type != 'WEG_JAHRESABRECHNUNG', str(x.id)))]

        async def chain_members(repo, run_ids):
            found = {i: history.chains.get(history.chain_of.get(i), []) for i in run_ids}
            return {i: list(chain) for i, chain in found.items() if chain}

        async def correction_draft_id(repo, statement_id):
            return None

        async def standing_plans(repo, run):
            return [p for p in history.versions if p.superseded_by_id is None
                    and (p.period_start, p.period_end) == (run.period_start, run.period_end)]

        def order(p):
            return p.superseded_by_id is not None, -p.period_start.toordinal(), str(p.id)

        async def cash_plans(repo, run, start):
            return sorted((p for p in history.versions if p.period_start <= run.period_end and p.period_end >= start), key=order)

        async def cash_plans_on(repo, run, days):
            exact = [p for p in await standing_plans(repo, run) if run.economic_plan_id in (None, p.id)]
            found = {}
            for day in days:
                covering = sorted((p for p in history.versions if p.period_start <= day <= p.period_end), key=order)
                found[day] = exact[0] if len(exact) == 1 else (
                    covering[0] if covering and run.economic_plan_id is None and not exact else None)
            return found

        async def entries(repo, run):
            return [e for e in history.entries if e.payment_id is not None or e.period == (run.period_start, run.period_end)]

        async def payments(repo, run, start=None):
            return sorted((p for p in history.payments.values() if (start or run.period_start) <= p.value_date <= run.period_end),
                          key=lambda p: (p.value_date, p.created_at, str(p.id)))

        async def owner_units(repo, paid):
            return {p.id: {str(uid(h.unit)) for h in history.holdings if uid(h.owner) == p.owner_profile_id
                           and h.since <= p.value_date and (h.until is None or h.until > p.value_date)} for p in paid}

        async def plan_cells(repo, version):
            return [{'unit_id': str(u), 'unit_number': str(u)[:4], 'owner_profile_id': str(o), 'amount': format(a, '.2f')}
                    for u, o, a in version.reserve]

        async def owner_plan_inputs(service, version):
            service._unit_numbers = {u: str(u)[:4] for u, _, _ in version.advance}
            return ([OwnerAdvanceChargeInput(owner_profile_id=o, unit_id=u, annual_amount=a) for u, o, a in version.advance],
                    history.ownership(), SimpleNamespace(federal_state=None))

        async def ownership_for_property(repo, property_id):
            return [SimpleNamespace(unit_id=uid(h.unit), owner_profile_id=uid(h.owner), valid_from=h.since, valid_to=h.until)
                    for h in history.holdings]

        async def unit_owners(repo, subject):
            found = {}
            for h in history.holdings:
                held = h.since <= subject.period_end and (h.until is None or h.until > subject.period_start)
                found[str(uid(h.owner))] = found.get(str(uid(h.owner)), False) or held
            return found

        async def owner_payments(repo, property_id):
            return history.owner_rows()

        async def statement_rows(repo, property_id, scope_id, mandate_id, *, engine=None, owners=False):
            return [history.statement_row(x) for x in sorted(
                (x for x in history.book if x.run_type == 'WEG_JAHRESABRECHNUNG'),
                key=lambda x: (x.period_start, x.finalized_at, str(x.id)))]

        async def record_blocks(service, property_id, sphere, version, start, end):
            """`PaymentService.record_blocks` from the engine functions it calls; for a ledger of m4.20.0 only."""
            if not at_least(weg_settlement_service.ENGINE_VERSION, BLOCKS_FROM):
                return None
            held, units = tuple(history.ownership()), sorted({uid(h.unit) for h in history.holdings}, key=str)

            def charges(p, unit, since, until):
                lines = [OwnerAdvanceChargeInput(owner_profile_id=o, unit_id=u, annual_amount=a) for u, o, a in p.advance]
                return unit_expected_charges(lines, unit, since, until, plan_start=p.period_start, plan_end=p.period_end)
            claims = {u: [c for p in history.versions if p.superseded_by_id is None
                          for c in charges(p, u, p.period_start, p.period_end)] for u in units}
            rows = {p.id: p for p in history.owner_rows()}
            credits = credit_to_units(
                [OwnerPayment(p.id, p.owner_profile_id, p.payment_type, p.direction, p.amount, p.value_date, p.booked_at,
                              p.period_year, p.period_month, p.unit_id, p.reverses_id) for p in rows.values()],
                [], held, {u: Decimal(500) for u in units}, claims)
            return BlockInputs(held, record_parts(rows, credits, claims, held, end=end), claims,
                               {u: charges(version, u, start, end) for u in units} if version is not None else {}, (), {},
                               frozenset(units), start, end)

        for owner, name, fake in [
            (ReserveLedgerRepository, 'current_scope', current_scope), (ReserveLedgerRepository, 'finalized', finalized),
            (ReserveLedgerRepository, 'chain_members', chain_members),
            (ReserveLedgerRepository, 'correction_draft_id', correction_draft_id),
            (ReserveLedgerRepository, 'plans', standing_plans), (ReserveLedgerRepository, 'cash_plans', cash_plans),
            (ReserveLedgerRepository, 'cash_plans_on', cash_plans_on), (ReserveLedgerRepository, 'entries', entries),
            (ReserveLedgerRepository, 'payments', payments), (ReserveLedgerRepository, 'owner_units', owner_units),
            (ReserveLedgerRepository, 'plan_cells', plan_cells), (PaymentService, '_owner_plan_inputs', owner_plan_inputs),
            (PaymentService, 'record_blocks', record_blocks),
            (SettlementRunRepository, 'ownership_for_property', ownership_for_property),
            (CoverageDeclarationRepository, 'unit_owners', unit_owners),
            (WegPaymentYearRepository, 'owner_payments', owner_payments),
            (WegPaymentYearRepository, '_statement_rows', statement_rows),
        ]:
            monkeypatch.setattr(owner, name, fake)


class _Rows(list):
    def first(self):
        return self[0] if self else None


class _Session:
    """The three reads that stay SQL text; any other statement fails the test."""

    def __init__(self, history):
        self.history = history

    async def scalar(self, statement, params=None):
        assert 'WITH RECURSIVE' in str(statement), str(statement)      # the chain root of the draft
        return self.history.root_of(params['run'])

    async def execute(self, statement, params=None):
        sql = str(statement)
        if 'reserve_hausgeld_share(x.amount' in sql:    # the SQL function: the units' reserve over their Hausgeld, rounded once
            planned, owners = json.loads(params['planned']), json.loads(params['owners'])
            found = _Rows()
            for item in json.loads(params['items']):
                advance = sum((Decimal(o['annual_advance']) for o in owners if o['unit_id'] in item['units']), ZERO)
                reserve = sum((Decimal(c['amount']) for c in planned if c['unit_id'] in item['units']), ZERO)
                found.append((item['key'], (Decimal(item['amount']) * reserve / advance).quantize(CENT, rounding=ROUND_HALF_UP)
                              if advance else None))
            return found
        assert 'r.period_end=CAST(:start AS date)-1' in sql, sql        # the statement that closes the day before
        before = sorted((x for x in self.history.standing() if x.run_type == 'WEG_JAHRESABRECHNUNG'
                         and x.period_end == params['start'] - DAY), key=lambda x: (x.period_start, x.finalized_at, str(x.id)))
        return _Rows(self.history.statement_row(x) for x in before)
