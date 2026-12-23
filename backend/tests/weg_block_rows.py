"""Fixture F and the frozen statement boundary for the block cases of #1128."""

from collections import defaultdict
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction
from uuid import UUID

from app.engine import unit_account as ua
from app.engine.mietkonto import ExpectedCharge
from app.engine.payment_blocks import BlockInputs, Planned, record_parts
from app.engine.payment_placement import Statement
from app.engine.payment_record import build_payment_record
from app.engine.reserve_ledger import money, record_ledger
from app.engine.rounding import distribute_amount
from app.engine.types import OwnerPeriodInput
from app.repositories.weg_payment_year_repo import _entries, ledger_facts, reserve_cash_of
from tests.engine.test_payment_blocks import MONTHS
from tests.engine.test_unit_account import (
    BERND,
    CARLA,
    DORA,
    START,
    U2,
    U3,
    MEA,
    HELD,
    levy_soll,
)
from tests.test_weg_record_rows import invariants
from tests.weg_record_world import Member, World, HAUSGELD

NEW = "m4.20.0"
ANNA, U1 = UUID(int=100), UUID(int=1)
F0, FR, FR2 = (480, 480, 240), (600, 600, 300), (630, 630, 240)
A1, BC, B3 = (ua.Block(u, START) for u in (U1, U2, U3))


class Blocks(World):
    OWNERS = ("b", "c", "a", "d")

    def __init__(self, plan=FR, **kw):
        super().__init__(
            soll={y: dict(b=600, c=300, a=600, d=0) for y in range(2023, 2031)},
            plan={y: Fraction(1, 5) for y in range(2023, 2031)} if plan == FR else {},
            **kw,
        )
        self.owner_ids = dict(b=BERND, c=CARLA, a=ANNA, d=DORA)
        self.history = [OwnerPeriodInput(U1, ANNA, START, None), *HELD]
        self.annual = dict(zip((U1, U2, U3), map(D, plan), strict=True))
        self.reserve = {u: self.annual[u] - cost for u, cost in zip(self.annual, F0, strict=True)}
        self.scope = frozenset(self.annual)
        self.levies = {}
        self.cash = {}

    def pay(self, amount, unit=U2, owner="b", kind="H", day="2026-03-10", month=None):
        name = str(len(self.rows))
        row = self.book(
            name,
            kind,
            abs(D(amount)),
            day,
            owner=owner,
            assigned=month,
            direction="OUT" if D(amount) < 0 else "IN",
        )
        row.unit_id = unit
        return name

    def reverse(self, name, when="2027-02-10"):
        self.storno(name, when).unit_id = self.rows[name].unit_id

    def lam_map(self):
        return {k: v for k, v in {**super().lam_map(), **self.cash}.items() if v is not None}

    def inputs(self, year):
        start, end = self.period(year)
        rows = {r.id: r for r in self.rows.values()}
        payments = [
            ua.OwnerPayment(
                payment_id=r.id,
                payer=r.owner_profile_id,
                unit_id=r.unit_id,
                **{
                    k: getattr(r, k)
                    for k in (
                        "payment_type",
                        "direction",
                        "amount",
                        "value_date",
                        "period_year",
                        "period_month",
                        "booked_at",
                        "reverses_id",
                    )
                },
            )
            for r in rows.values()
        ]
        claims, soll, planned, own = (
            defaultdict(list),
            defaultdict(list),
            [],
            levy_soll() if self.levies else [],
        )
        for u, annual in self.annual.items():
            history = [h for h in self.history if h.unit_id == u]
            rates = distribute_amount(annual, [D(1)] * 12)
            reserves = distribute_amount(self.reserve[u], [D(1)] * 12)
            for y in {
                start.year,
                end.year,
                *(r.period_year or r.value_date.year for r in rows.values()),
            }:
                for m, template in enumerate(MONTHS, 1):
                    day = template.due_date.replace(year=y)
                    charge = ExpectedCharge(y, m, HAUSGELD, rates[m - 1], due_date=day)
                    claims[u].append(charge)
                    holders = ua.holders_on(history, day)
                    for owner in holders:
                        own.append(
                            ua.OwnSoll(
                                owner,
                                u,
                                ua.KIND_HAUSGELD,
                                y,
                                m,
                                day,
                                charge.amount / len(holders),
                            )
                        )
                    if start <= day <= end and u in self.scope:
                        soll[u].append(charge)
                        planned.append(Planned(u, day, reserves[m - 1]))
            claims[u].extend(self.levies.get(u, ()))
        credits = ua.credit_to_units(payments, own, self.history, {U1: D(400), **MEA}, claims)
        self.account = payments, credits, claims
        exact = defaultdict(D)
        for pid, items in credits.items():
            for c in items:
                exact[pid, c.unit_id] += c.amount * self.reserve[c.unit_id] / self.annual[c.unit_id]
        parts = record_parts(rows, credits, claims, self.history, end)
        return BlockInputs(self.history, parts, claims, soll, planned, exact, self.scope, start, end)

    def fin(self, year=2026, when=None, engine=NEW, *, report=False):
        when = when or f"{year + 1}-01-15"
        if engine != NEW:
            member = self.finalize(year, when, engine="m4.10.0" if engine == "m4.9.0" else engine)
            if engine == "m4.9.0":
                member.statement = replace(member.statement, engine_version=engine)
            return member.statement
        from app.repositories.weg_payment_year_repo import _blocks

        start, end = self.period(year)
        before = self.standing(year)
        chain = before.statement.chain if before else None
        rows = list(self.rows.values())
        args = dict(
            statements=self.statements(),
            chain=chain,
            previous=self._previous(year),
            plan_soll={v: self.soll_of(k, year) for k, v in self.owner_ids.items()},
            unit_owners=self.unit_owners(),
        )
        inputs = self.inputs(year)
        self.record = r = build_payment_record(
            rows,
            start,
            end,
            **args,
            engine=engine,
            blocks=inputs,
            lam={m: v for m, v in reserve_cash_of(rows, args["statements"], self.cash).items() if v is not None},
        )
        assert r.payers == build_payment_record(rows, start, end, **args, lam=self.lam_map()).payers
        ledger_args = dict(
            start=start,
            end=end,
            entries=r.entries,
            pinned=r.pinned,
            in_full=r.in_full,
            counters=r.counters,
            kept=r.kept,
            holders=r.holders,
            movements=rows,
            others=self.booked(year),
            members=[m.statement.ledger for m in self.members(year) if m.final],
            counted=r.counted,
        )
        self.lines, opening, _ = record_ledger(**ledger_args, lam=r.lam)
        # Compare cash availability against the old pooled ratio over units.
        # The block credit can change that ratio by design (B4b/G2), and
        # deliberately unknown inputs (B26) have no monetary basis.
        pooled = {}
        all_have_basis = True
        for row in rows:
            if row.payment_type != HAUSGELD or row.reverses_id is not None:
                continue
            units = ({row.unit_id} if row.unit_id is not None else
                     {u for u in self.annual if row.owner_profile_id in ua.holders_on(
                         [h for h in self.history if h.unit_id == u], row.value_date)})
            advance = sum(self.annual[u] for u in units)
            # A former owner without a named unit can have block cash but no pooled basis.
            if not units:
                all_have_basis = False
            if advance:
                signed = row.amount if row.direction == "IN" else -row.amount
                pooled[row.id] = money(signed * sum(self.reserve[u] for u in units) / advance)
        old_lam = reserve_cash_of(rows, args["statements"], {**pooled, **self.cash})
        # B26 intentionally supplies no reserve basis. Otherwise replay the
        # exact ledger listing with the old movement cash, keeping the block
        # split fixed so that only movement reserve cash is compared.
        if inputs.reserve_parts:
            old_lines, _, _ = record_ledger(**ledger_args, lam=old_lam)

            def amounts(lines):
                return {UUID(line["payment_id"]): D(line["amount"]) for line in lines
                        if line.get("payment_id") and line["kind"] != "UNASSIGNED"}

            old_cash, new_cash = amounts(old_lines), amounts(self.lines)
            assert old_cash.keys() <= new_cash.keys()
            # With equal unit ratios the old and new ledger cash totals match;
            # otherwise the per-unit split legitimately changes lambda (B4b/G2).
            if all_have_basis and len({self.reserve[u] / self.annual[u] for u in self.annual}) == 1:
                assert old_cash == new_cash
                assert sum(old_cash.values(), D(0)) == sum(new_cash.values(), D(0))
        for line in self.lines:
            if line.get("payment_id"):
                pid = UUID(line["payment_id"])
                if pid in r.lam:
                    self.cash[pid] = r.lam[pid]
        ledger = ledger_facts(
            self.lines,
            start,
            end,
            opening=opening,
            closing=opening + sum(D(l["amount"]) for l in self.lines),
        )
        sid = self._id(str(year))
        x = Statement(
            start,
            end,
            self.tick(when),
            engine,
            r.paid_by_owner(),
            args["plan_soll"],
            r.levy_by_owner(),
            sid,
            chain or sid,
            _entries(r.payload()),
            ledger=ledger,
            blocks=_blocks(r.blocks_payload()),
        )
        assert x.entries == r.entries and x.blocks == r.blocks
        if not report:
            member = self.draft(year) or Member(year, 0, None)
            if not self.draft(year):
                self.members(year).append(member)
            member.statement = x
            assert not (errors := invariants(self)), errors
        return x

    def cor(self, year=2026, when="2027-03-01"):
        self.correct(year, when)
        return self.fin(year, self.clock)

    def entries(self, name):
        return [e for e in self.record.entries if e.movement_id == self.rows[name].id]
