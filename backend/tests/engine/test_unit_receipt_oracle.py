"""Compare the service's engine path with the independent #1180 oracle."""

from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from random import Random
from uuid import UUID

import pytest

from app.engine.mietkonto import ExpectedCharge
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import (
    OwnerPayment,
    OwnSoll,
    credit_to_units,
    settle_unit,
    unit_account,
)
from tests.engine import model1180 as model
from tests.engine.test_unit_account import credit_inputs

pytestmark = pytest.mark.no_db
UNITS = {f"U{i}": UUID(int=i) for i in range(1, 4)}
OWNERS = {name: UUID(int=i) for i, name in enumerate("BCO", 101)}
TYPES = {model.HG: "HAUSGELD_VORSCHUSS", model.SZ: "SONDERZAHLUNG"}


def charge(c):
    return ExpectedCharge(c.year, c.month, TYPES[c.kind], c.amount, due_date=c.due)


class Engine:
    def __init__(self, ledger):
        ids = {
            pid: UUID(int=10000 + i)
            for i, pid in enumerate(sorted(p.pid for p in ledger.payments))
        }
        self.payments = [
            OwnerPayment(
                ids[p.pid],
                OWNERS[p.payer],
                TYPES[p.ptype],
                p.direction,
                p.amount,
                p.value,
                datetime.combine(p.value, time(0)).replace(microsecond=p.booked),
                p.year,
                p.month,
                UNITS.get(p.unit),
                ids.get(p.reverses),
            )
            for p in ledger.payments
        ]
        self.held = [
            OwnerPeriodInput(UNITS[h.unit], OWNERS[h.owner], h.start, h.end, h.share)
            for h in ledger.holdings
        ]
        own = [OwnSoll(OWNERS[o], UNITS[u], *rest) for o, u, *rest in ledger.own_soll()]
        merged = model.merged_claims(ledger.claims)
        self.claims = {
            uid: [charge(c) for c in merged if c.unit == u]
            for u, uid in UNITS.items()
        }
        self.split = credit_to_units(
            self.payments,
            own,
            self.held,
            {UNITS[u]: v for u, v in ledger.mea.items()},
            self.claims,
        )
        self.rows = {}
        for pid, key in ids.items():
            parts = self.split[key]
            self.rows[pid] = [(f"U{p.unit_id.int}", p.amount, p.claim) for p in parts]
        for p in self.payments:
            parts = self.split[p.payment_id]
            # An unnamed payment by a non-owner can have no eligible unit.
            eligible = p.unit_id or any(h.owner_profile_id == p.payer for h in self.held)
            assert sum(c.amount for c in parts) == (p.signed_amount if eligible else 0)

    def read(self, unit, day, visible):
        uid = UNITS[unit]
        held = [h for h in self.held if h.unit_id == uid]
        inputs = credit_inputs(uid, self.payments, self.split)
        charges = [charge(c) for c in visible]
        settled = settle_unit(inputs, self.claims[uid], held, as_of=day)
        return unit_account(
            charges,
            settled,
            held,
            as_of=day,
            period=(date.min, date.max),
            include_payment_dates=True,
            for_dunning=True,
        ).items


def compare(engine, unit, day, state, visible):
    entries = engine.read(unit, day, visible)
    actual = Counter(
        (
            e.debtors or frozenset(),
            i.payment_type,
            i.period_year,
            i.period_month,
            i.due_date,
            i.open_amount,
            i.payment_changes,
        )
        for e in entries
        if (i := e.item).due_date is not None
    )
    expected = Counter(
        (
            frozenset(OWNERS[o] for o in i.group),
            TYPES[i.kind],
            i.year,
            i.month,
            i.due,
            i.open,
            i.changes,
        )
        for i in model.reader_items(state, visible)
    )
    assert actual == expected
    return entries


@pytest.mark.parametrize("seed", range(118000, 120000))
def test_readers(seed):
    rng = Random(seed)
    ledger = model.random_ledger(rng, single_group=bool(seed % 2))
    day = model.random_day(rng)
    split = model.credit_to_units(ledger)
    engine = Engine(ledger)
    extra = replace(rng.choice(ledger.payments), pid="x", booked=100, reverses=None)
    pair = Engine(
        replace(
            ledger, payments=ledger.payments + [extra, model._storno("y", extra, 101)]
        )
    )
    variants = [pair]
    for p in ledger.payments:
        rows = split.shares[p.pid]
        if model.needs_allocation(p) and len(rows) == 1:
            unit = None if p.unit else rows[0][0]
            other = replace(
                ledger,
                payments=[
                    replace(q, unit=unit) if p.pid in (q.pid, q.reverses) else q
                    for q in ledger.payments
                ],
            )
            if model.credit_to_units(other).shares[p.pid] == rows:
                variants.append(Engine(other))
                break
    later = day + timedelta(days=rng.randint(1, 120))
    for u, basis in split.bases.items():
        for d in (day, later):
            state = model.settle(ledger, split, u, d)
            for kind in (None, model.HG, model.SZ):
                visible = [c for c in basis.claims if kind is None or c.kind == kind]
                entries = compare(engine, u, d, state, visible)
                if d == day and kind is None:
                    for variant in variants:
                        assert variant.read(u, d, visible) == entries


@pytest.mark.parametrize("seed", range(120000, 122000))
def test_period_split(seed):
    ledger = model.random_ledger(Random(seed), pinned_only=True)
    assert Engine(ledger).rows == model.main_credit_to_units(ledger, ledger.payments)
