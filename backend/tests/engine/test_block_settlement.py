"""Differential checks against the pre-incremental settlement of 13d703c3."""

import random
from collections import defaultdict
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from app.engine import unit_account as ua
from app.engine.payment_blocks import PaymentUnitUnknown
from app.engine.payment_record import build_payment_record
from app.services import weg_settlement_service
from app.services.payment_service import PaymentService
from app.services.reserve_ledger_service import ReserveLedgerService
from tests import settlement_reference, weg_block_rows
from tests.engine.test_payment_blocks import FC, LEVIES
from tests.settlement_reference import record_parts as reference
from tests.weg_block_rows import Blocks, F0, NEW, U1, U2, U3

pytestmark = pytest.mark.no_db


@pytest.mark.parametrize("seed", range(40))
def test_settled_parts(monkeypatch, seed):
    rng = random.Random(seed)
    w = Blocks()
    w.history = [h for h in w.history if h.unit_id != U2] + FC
    w.levies = {U2: LEVIES}
    w.scope = frozenset([U1] if seed % 2 else [U2, U3])
    w.pay("100.01", None, month=(2026, 3))
    w.pay("70.03", None, "c", day="2026-09-10")
    w.pay(-10, day="2026-06-05")
    for i in range(24):
        m = rng.randint(1, 12)
        name = w.pay(
            rng.choice(["-10.01", "-2", "40", "50.01", "200.03"]),
            rng.choice([None, U2]),
            kind=rng.choice(["H", "S"]),
            day=f"2026-{m:02}-20",
            month=rng.choice([None, None, (2026, m)]),
        )
        if i % 7 == 0:
            w.reverse(name, None)
    actual = w.inputs(2026)
    monkeypatch.setattr(weg_block_rows, "record_parts", reference)
    expected = w.inputs(2026)

    def nets(inputs):
        amounts = defaultdict(D)
        for pid, parts in inputs.parts.items():
            for p in parts:
                history = [h for h in inputs.history if h.unit_id == p.unit_id]
                days = ua.claim_days(history, inputs.claims[p.unit_id])
                block = ua.credit_block(
                    history,
                    p.unit_id,
                    days,
                    p.key,
                    p.due,
                    p.payer,
                    p.value_date,
                    p.group_day,
                )
                amounts[pid, block] += p.amount
        return {key: value for key, value in amounts.items() if value}

    assert nets(actual) == nets(expected)

    def outcome(inputs):
        try:
            return build_payment_record(
                w.rows.values(), inputs.start, inputs.end, engine=NEW, blocks=inputs
            )
        except PaymentUnitUnknown as error:
            return error.args

    result = outcome(actual)
    assert result == outcome(expected)
    if U2 in w.scope:
        assert any(e.role == "netted" for e in result.entries)
    else:
        assert result[0] in actual.parts


@pytest.mark.parametrize("cents", [1, 2, 3, 5, 9])
def test_transition_rounding_parts(monkeypatch, cents):
    def compute():
        w = Blocks(
            F0,
            periods={
                2025: (date(2025, 3, 15), date(2026, 3, 14)),
                2026: (date(2026, 3, 15), date(2027, 3, 14)),
            },
        )
        for _ in range(2):
            w.pay(f"100.{cents:02}", None, day="2026-03-05", month=(2026, 3))
        w.fin(2025, "2026-05-01", "m4.10.0")
        return w.fin(2026, "2027-05-01").entries

    actual = compute()
    monkeypatch.setattr(weg_block_rows, "record_parts", reference)
    assert actual == compute()
    if cents == 1:
        assert actual[-1].role == "rounding"


def test_former_owner_without_a_unit_has_block_cash_only():
    w = Blocks()
    w.history = [h for h in w.history if h.unit_id != U2] + FC
    name = w.pay("50", None, "c", day="2026-09-10")
    w.fin()
    assert w.record.lam[w.rows[name].id] == 10


@pytest.mark.asyncio
async def test_request_reuses_blocks_only_within_scope_and_period(monkeypatch):
    monkeypatch.setattr(weg_settlement_service, "ENGINE_VERSION", "m4.20.0")
    session = SimpleNamespace(
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: []))
    )
    basis = AsyncMock(
        return_value=SimpleNamespace(history=[], claims={}, credits={}, payments={})
    )
    monkeypatch.setattr(PaymentService, "_property_credits", basis)
    prop, org, user = uuid4(), uuid4(), uuid4()
    ledger = ReserveLedgerService(session, org, user)
    service = ledger.record_service()
    args = prop, None, None, date(2026, 1, 1), date(2026, 12, 31)
    first = await service.record_blocks(*args)
    assert await ledger.record_service().record_blocks(*args) is first
    assert (
        await service.record_blocks(prop, SimpleNamespace(id=uuid4()), *args[2:])
        is not first
    )
    assert await service.record_blocks(*args[:-1], date(2026, 11, 30)) is not first
    assert (
        await ReserveLedgerService(session, org, user)
        .record_service()
        .record_blocks(*args)
        is not first
    )
    plan = SimpleNamespace(id=uuid4(), period_start=args[-2], period_end=args[-1])
    inputs = AsyncMock(return_value=([], [], None))
    monkeypatch.setattr(service, "_owner_plan_inputs", inputs)
    assert await service.record_blocks(prop, None, plan, *args[-2:]) is not first
    assert basis.await_count == 5
    totals = await service.owner_plan_charge_totals(plan, *args[-2:])
    assert (
        await ledger.record_service().owner_plan_charge_totals(plan, *args[-2:])
        is totals
    )
    assert inputs.await_count == 2  # Block inputs and only one totals read.
    monkeypatch.setattr(weg_settlement_service, "ENGINE_VERSION", "m4.19.0")
    assert ledger.record_service() is not service
    assert await service.record_blocks(*args) is None


def test_refunds_do_not_rebuild_the_unit_account(monkeypatch):
    from app.engine import unit_account as ua
    from unittest.mock import Mock

    w = Blocks()
    w.pay(50)
    for m in range(1, 13):
        w.pay(-10, day=f"2026-{m:02}-20")
    reader = Mock(wraps=ua.unit_account)
    monkeypatch.setattr(ua, "unit_account", reader)
    w.inputs(2026)
    assert reader.call_count == 2  # One provisional allocation and one settlement.


def test_last_calendar_day_credit_does_not_need_a_following_claim_day():
    from app.engine import unit_account as ua
    from tests.settlement_reference import settle_unit

    credits = [
        ua.credit_input(
            ua.UnitCredit(U2, amount, rank=i),
            uuid4(),
            ua.CLAIM_TYPES[0],
            None,
            None,
            FC[0].owner_profile_id,
            when,
        )
        for i, (amount, when) in enumerate(
            [(D(50), date(2026, 1, 1)), (D(-10), date.max)]
        )
    ]
    assert ua.settle_unit(credits, [], FC, as_of=date.max) == settle_unit(
        credits, [], FC, as_of=date.max
    )


def test_booked_out_reprices_only_the_affected_month(monkeypatch):
    from app.engine import unit_account as ua
    from tests.engine.test_payment_blocks import MONTHS
    from tests.settlement_reference import settle_unit

    credits = [
        ua.credit_input(
            ua.UnitCredit(U2, D(amount), rank=i),
            uuid4(),
            ua.CLAIM_TYPES[0],
            2026 if month else None,
            month,
            FC[0].owner_profile_id,
            date(2026, m, 20),
        )
        for i, (amount, month, m) in enumerate(
            [
                (100, None, 2),
                (60, 1, 1),
                (-10, None, 3),
                (-25, 1, 4),
                (-10, None, 4),
                (-5, 2, 5),
            ]
        )
    ]
    seen = []
    read = ua.unit_account

    def track(charges, *args, **kwargs):
        seen.append([c.period_month for c in charges])
        return read(charges, *args, **kwargs)

    monkeypatch.setattr(ua, "unit_account", track)
    end = date(2026, 12, 31)
    assert ua.settle_unit(credits, MONTHS, FC, as_of=end) == settle_unit(
        credits, MONTHS, FC, as_of=end
    )
    assert seen == [list(range(1, 13)), [1], [2]]


@pytest.mark.parametrize("seed", range(300))
def test_settled_totals_match_dated_targets(monkeypatch, seed):
    from tests.engine.test_payment_blocks import MONTHS

    rng = random.Random(seed)
    # Three debtor groups, separated by a gap with no owners in May.
    history = [
        replace(FC[0], valid_to=date(2026, 4, 30)),
        replace(FC[0], valid_from=date(2026, 5, 15)),
        replace(FC[1], valid_from=date(2026, 5, 15)),
        FC[2],
    ]
    claims = MONTHS + LEVIES
    credits = []

    def add(amount, month, day, payer, kind):
        rank = len(credits)
        credits.append(
            ua.credit_input(
                ua.UnitCredit(U2, D(amount), rank=rank),
                UUID(int=rank + 1),
                kind,
                2026 if month else None,
                month,
                payer,
                day,
            )
        )

    day = date(2026, 6, 20)
    for amount, month in [(90, None), (-150, None), (-10, 6), (50, 6)]:
        add(amount, month, day, FC[0].owner_profile_id, ua.CLAIM_TYPES[0])
    for _ in range(24):
        m = rng.randint(1, 12)
        add(
            rng.choice([-50, -10, 20, 70, 200]),
            rng.choice([None, None, m]),
            date(2026, m, 20),
            rng.choice(FC).owner_profile_id,
            rng.choice(ua.CLAIM_TYPES),
        )

    dated = settlement_reference._dated_parts
    expected = {}

    def capture(*args):
        entries = dated(*args)
        for (pid, target), changes in entries.items():
            total = sum(amount for _, amount in changes)
            if total:
                expected[pid, ua._Target(**vars(target))] = total
        return entries

    monkeypatch.setattr(settlement_reference, "_dated_parts", capture)
    for cutoff in (date(2026, 6, 19), day, date(2026, 12, 31)):
        expected.clear()
        settlement_reference.settle_unit(credits, claims, history, as_of=cutoff)
        _, _, totals = ua.settled_totals(credits, claims, history, as_of=cutoff)
        assert totals == expected
        _, _, dated_parts = ua.settlement_parts(credits, claims, history, as_of=cutoff)
        assert totals == {
            key: net
            for key, changes in dated_parts.items()
            if (net := sum(amount for _, amount in changes))
        }


@pytest.mark.parametrize("seed", range(40))
def test_finalized_chain_matches_dated_records_and_ledgers(monkeypatch, seed):
    def compute():
        rng = random.Random(seed)
        w = Blocks()
        w.history = [h for h in w.history if h.unit_id != U2] + FC
        w.levies = {U2: LEVIES}
        receipt = w.pay("100.01", None, month=(2026, 3))
        refund = w.pay(-150, day="2026-06-05")
        w.pay(70, U2, "c", day="2026-09-10")
        w.pay(-10, month=(2026, 6), day="2026-06-05")
        for i in range(12):
            name = w.pay(
                rng.choice([-20, 30, 70, 200]),
                rng.choice([None, U2]),
                kind=rng.choice(["H", "S"]),
                day=f"2026-{i + 1:02}-20",
            )
            if i % 5 == 0:
                w.reverse(name, None)
        w.fin()
        first = w.record, w.lines
        w.reverse(receipt)
        w.reverse(refund)
        w.pay(90, day="2027-03-10")
        w.fin(2027)
        return first, (w.record, w.lines)

    actual = compute()
    monkeypatch.setattr(weg_block_rows, "record_parts", reference)
    assert actual == compute()
