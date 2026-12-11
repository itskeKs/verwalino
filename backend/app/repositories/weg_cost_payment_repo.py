"""Reads behind the payment-year rule of the WEG Jahresabrechnung (#903, engine m4.15.0).

A cost belongs to the year in which it was paid. Its evidence is an assigned outgoing bank line on a
community account (type LAUFEND or RUECKLAGE) of the run's accounting scope; the evidence of a cost
follows its correction chain, by the rule of `bank_cost_next` (migration 0172), which the application
role cannot call and which is walked here in Python. Finalized statements of the scope tell what was
already charged. Everything here is a read; the amounts are decided by the service and the engine.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.weg_statement_chain import counting_sql, scope_sql, standing_sql

COMMUNITY_ACCOUNT_TYPES = ("LAUFEND", "RUECKLAGE")
_MAX_CHAIN = 100


@dataclass(frozen=True)
class BankEvidence:
    """One assigned outgoing bank line of a cost chain; `amount` is the positive amount paid, `id` the bank line."""

    cost_entry_id: uuid.UUID
    value_date: date
    amount: Decimal
    bank_account_id: uuid.UUID
    id: uuid.UUID


@dataclass(frozen=True)
class UnassignedDebit:
    """An outgoing bank line of the period on a community account that is still „Neu“."""

    value_date: date
    amount: Decimal
    counterparty: str | None


_ZERO = Decimal("0.00")
_PAYMENT_YEAR = "PAYMENT_YEAR"


@dataclass(frozen=True)
class FrozenCharge:
    """What the standing statements of the scope charged for one current cost (its whole chain), as a run reads it.

    `legacy`: a finalized statement charged the chain by its service period (a position without the
    payment-year basis: every statement of an engine before `m4.15.0`, and the day-share position of a
    chain that a later statement kept by days), so the chain keeps that rule for its remaining days.
    `charged`, `declared` and `reserve_deducted` sum the payment-year positions of the statements: the
    gross charged, the part of it that was a declaration and the reserve financing deducted from it.
    `earlier_evidence` is the part of `charged` that was bank-line evidence and was charged by statements
    that end before the run's period. `later` lists the statements after the run's period that charged the
    cost, oldest first, as (start of its period, what it caught up, the part of its charge that was bank-line
    evidence): a statement keeps what it caught up, so the run leaves it those lines (#1039).
    `lines` lists the bank lines that the standing statements froze as charged (`evidence_lines` of a position,
    #1343), each with the part charged. It is None as soon as one payment-year position of the chain was frozen
    without that list (every statement finalized before #1343, and every run that read such a statement): which
    lines that statement holds is not known, only its sums, so the chain is read by its sums alone.
    """

    legacy: bool = False
    charged: Decimal = _ZERO
    declared: Decimal = _ZERO
    reserve_deducted: Decimal = _ZERO
    earlier_evidence: Decimal = _ZERO
    later: tuple[tuple[date, Decimal, Decimal], ...] = ()
    lines: tuple[tuple[uuid.UUID, Decimal], ...] | None = ()


@dataclass(frozen=True)
class FrozenCharges:
    """The charges of all standing statements around a run, and the periods those before and after it closed."""

    by_cost: dict[uuid.UUID, FrozenCharge]
    earlier_periods: tuple[tuple[date, date], ...] = ()
    later_periods: tuple[tuple[date, date], ...] = ()

    def of(self, cost_id: uuid.UUID) -> FrozenCharge:
        return self.by_cost.get(cost_id, FrozenCharge())

    def evidence(
        self, cost_id: uuid.UUID, lines: Iterable[BankEvidence], start: date, end: date,
    ) -> tuple[Decimal, Decimal, tuple[date, ...], tuple[tuple[uuid.UUID, Decimal], ...] | None]:
        """The bank lines a run of [start, end] charges of the cost: (paid in the period, caught up, the lines' dates, and
        each line with the part charged, which the run freezes as its `evidence_lines`, or None: it freezes no list).

        A line dated in the run's period is its own payment. A line dated in the period of a finalized statement
        before the run belongs to that statement; if that statement did not charge it (the line was assigned after
        its finalization, or the cost was left out because its service period lay elsewhere), nothing else ever
        would: the run catches it up. A line in a year that no finalized statement closed is not caught up; its own
        statement charges it.

        Where every standing statement that charged the chain froze its lines (#1343), a line or the part of it that one
        of them lists is held by it, before or after the run; the run charges what no list holds, and freezes those lines.
        A line assigned after a statement was finalized is in no list of it, so it never makes room for a line that
        statement holds.

        Where one of them froze only its sums, the chain is read by its sums (`_by_sums`), as before #1343, and the run
        freezes no list: which lines that reading charges is a guess, and a list states only what a run knows.
        """
        charge = self.of(cost_id)
        if charge.lines is None:
            return (*self._by_sums(charge, lines, start, end), None)
        held: dict[uuid.UUID, Decimal] = {}
        for line_id, part in charge.lines:
            held[line_id] = held.get(line_id, _ZERO) + part
        paid, caught_up, dates, charged = _ZERO, _ZERO, set(), []
        for line in lines:
            caught = line.value_date < start
            if line.value_date > end or (caught and not any(a <= line.value_date <= b for a, b in self.earlier_periods)):
                continue
            amount = max(_ZERO, line.amount - held.get(line.id, _ZERO))
            if amount:
                dates.add(line.value_date)
                charged.append((line.id, amount))
                paid, caught_up = (paid, caught_up + amount) if caught else (paid + amount, caught_up)
        return paid, caught_up, tuple(sorted(dates)), tuple(charged)

    def _by_sums(
        self, charge: FrozenCharge, lines: Iterable[BankEvidence], start: date, end: date,
    ) -> tuple[Decimal, Decimal, tuple[date, ...]]:
        """The reading of a chain by the sums its statements froze (#903, #1039): (paid in the period, caught up, the dates).

        What the earlier statements charged as evidence is taken off the oldest lines first. A statement after the run
        keeps what it caught up (#1039). It froze that the statements before it, with the lines of the closed years before
        its period, charged all of them but `caught_up`; so the run and the other statements before it may charge together
        at most those lines less `caught_up`, and the run keeps the oldest lines up to what is left of that after the
        others' evidence. Without a later statement that charged the cost nothing is left out.
        """
        lines = list(lines)
        closed = (*self.earlier_periods, *self.later_periods, (start, end))
        left = charge.earlier_evidence
        candidates = []  # (value date, what is left of the line, caught up from a closed year), oldest first
        for line in lines:
            caught = line.value_date < start
            if line.value_date > end or (caught and not any(a <= line.value_date <= b for a, b in self.earlier_periods)):
                continue
            taken = min(left, line.amount) if caught else _ZERO
            left -= taken
            if line.amount > taken:
                candidates.append((line.value_date, line.amount - taken, caught))
        room, others = None, charge.earlier_evidence  # `others`: what the statements before the later one charged as evidence
        for later_start, held, charged in charge.later:
            closed_lines = sum((line.amount for line in lines if line.value_date < later_start
                                and any(a <= line.value_date <= b for a, b in closed)), _ZERO)
            room = closed_lines - held - others if room is None else min(room, closed_lines - held - others)
            others += charged
        paid, caught_up, dates = _ZERO, _ZERO, set()
        for day, amount, caught in candidates:
            if room is not None:
                amount = max(_ZERO, min(amount, room))
                room -= amount
            if amount:
                dates.add(day)
                paid, caught_up = (paid, caught_up + amount) if caught else (paid + amount, caught_up)
        return paid, caught_up, tuple(sorted(dates))


def fold_statements(statements: Iterable[tuple[date, date, list | None]], current_cost_of, start: date) -> FrozenCharges:
    """Fold the cost positions of standing statements (period start, period end, positions), oldest first, into charges.

    A position of the payment-year basis adds what it charged to its chain; any other position was charged
    by days and makes the chain legacy. `start` is the first day of the run, which tells the statements
    before it from those after it: only the former are the evidence the run catches up against, the latter
    are listed in `FrozenCharge.later` for `FrozenCharges.evidence`. Every statement counts for the cap.
    A position that froze the bank lines it charged (`evidence_lines`, #1343) adds them to `FrozenCharge.lines`;
    one frozen without them (`None`, not an empty list, which holds no line) leaves the chain to its sums.
    """
    charges: dict[uuid.UUID, FrozenCharge] = {}
    earlier: list[tuple[date, date]] = []
    later: list[tuple[date, date]] = []
    for period_start, period_end, positions in statements:
        before_run = period_end < start
        (earlier if before_run else later).append((period_start, period_end))
        for position in positions or []:
            cost = current_cost_of(uuid.UUID(position["cost_entry_id"]))
            if cost is None:
                continue
            before = charges.get(cost, FrozenCharge())
            if position.get("charge_basis") != _PAYMENT_YEAR:
                charges[cost] = replace(before, legacy=True)
                continue
            caught_up = Decimal(position["caught_up"])
            charged = Decimal(position["paid_in_period"]) + caught_up
            declared = Decimal(position["declared_in_period"])
            listed = position.get("evidence_lines")
            charges[cost] = FrozenCharge(
                before.legacy, before.charged + charged, before.declared + declared,
                before.reserve_deducted + Decimal(position["reserve_deducted"]),
                before.earlier_evidence + (charged - declared if before_run else _ZERO),
                before.later if before_run else (*before.later, (period_start, caught_up, charged - declared)),
                None if before.lines is None or listed is None else (
                    *before.lines, *((uuid.UUID(line["bank_transaction_id"]), Decimal(line["amount"])) for line in listed)))
    return FrozenCharges(charges, tuple(earlier), tuple(later))


class WegCostPaymentRepository:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID):
        self._session = session
        self._org_id = org_id

    async def community_accounts(self, property_id: uuid.UUID, scope_id: uuid.UUID | None) -> dict[uuid.UUID, str]:
        """The community's bank accounts of the run's scope: LAUFEND and RUECKLAGE, never KAUTION.

        A run without a scope (a property that has none) reads the accounts that are bound to none.
        """
        rows = await self._session.execute(text(
            "SELECT a.id, a.account_type FROM bank_account a "
            "LEFT JOIN accounting_scope_binding b ON b.organization_id=a.organization_id AND b.bank_account_id=a.id "
            "WHERE a.organization_id=:org AND a.property_id=:property AND a.account_type IN ('LAUFEND','RUECKLAGE') "
            "AND b.scope_id IS NOT DISTINCT FROM CAST(:scope AS uuid)"),
            {"org": self._org_id, "property": property_id, "scope": scope_id})
        return {row.id: row.account_type for row in rows}

    async def assigned_evidence(self, accounts: list[uuid.UUID]) -> list[BankEvidence]:
        """Every outgoing bank line of the accounts that is assigned to a cost, whatever its date."""
        if not accounts:
            return []
        rows = await self._session.execute(text(
            "SELECT t.id, t.cost_entry_id, t.value_date, -t.amount AS amount, t.bank_account_id FROM bank_transaction t "
            "WHERE t.organization_id=:org AND t.bank_account_id=ANY(CAST(:accounts AS uuid[])) "
            "AND t.cost_entry_id IS NOT NULL AND t.amount<0 ORDER BY t.value_date, t.id"),
            {"org": self._org_id, "accounts": accounts})
        return [BankEvidence(row.cost_entry_id, row.value_date, row.amount, row.bank_account_id, row.id) for row in rows]

    async def unassigned_debits(self, accounts: list[uuid.UUID], start: date, end: date) -> list[UnassignedDebit]:
        """The outgoing bank lines with a value date in the period that are still „Neu“, oldest first."""
        if not accounts:
            return []
        rows = await self._session.execute(text(
            "SELECT t.value_date, -t.amount AS amount, t.counterparty_name FROM bank_transaction t "
            "WHERE t.organization_id=:org AND t.bank_account_id=ANY(CAST(:accounts AS uuid[])) "
            "AND t.status='NEU' AND t.amount<0 AND t.value_date BETWEEN :start AND :end "
            "ORDER BY t.value_date, t.id"),
            {"org": self._org_id, "accounts": accounts, "start": start, "end": end})
        return [UnassignedDebit(row.value_date, row.amount, row.counterparty_name) for row in rows]

    async def current_cost_of(self, property_id: uuid.UUID):
        """A function that maps a cost version to the current cost its evidence belongs to.

        The rule of `bank_cost_next` (migration 0172): a version points to its explicit
        `bank_coverage_successor_id`, otherwise to `superseded_by_id` unless it belongs to a reviewed
        split (`intake_reviewed`), which has no implicit successor. The walk ends at the last CONFIRMED
        item it passes (`repositories/cost_chain.py`): a correction that is open or was rejected is not a
        cost, so what an earlier statement charged for the confirmed item before it still belongs to that
        item. A current cost maps to itself; a version of a reviewed split without a successor maps to None.
        """
        rows = await self._session.execute(text(
            "SELECT c.id, c.status, c.superseded_by_id, c.bank_coverage_successor_id, EXISTS("
            "  SELECT 1 FROM document_cost_link l JOIN allocation_set s "
            "    ON s.organization_id=l.organization_id AND s.id=l.allocation_set_id "
            "  WHERE l.organization_id=c.organization_id AND l.cost_entry_id=c.id AND s.kind='intake_reviewed') AS reviewed "
            "FROM cost_entry c WHERE c.organization_id=:org AND c.property_id=:property AND (c.superseded_by_id IS NOT NULL "
            "  OR EXISTS(SELECT 1 FROM cost_entry p WHERE p.organization_id=c.organization_id AND p.superseded_by_id=c.id))"),
            {"org": self._org_id, "property": property_id})
        following: dict[uuid.UUID, uuid.UUID | None] = {}
        confirmed: dict[uuid.UUID, bool] = {}
        for row in rows:
            confirmed[row.id] = row.status == "confirmed"
            if row.superseded_by_id is None:
                continue  # the end of a chain: only its status matters
            if row.bank_coverage_successor_id is not None:
                following[row.id] = row.bank_coverage_successor_id
            else:
                following[row.id] = None if row.reviewed else row.superseded_by_id

        def current(cost_id: uuid.UUID) -> uuid.UUID | None:
            counted = None
            for _ in range(_MAX_CHAIN):
                if confirmed.get(cost_id, True):  # an item outside every correction chain is a confirmed cost
                    counted = cost_id
                if cost_id not in following:
                    return counted if counted is not None else cost_id
                cost_id = following[cost_id]
                if cost_id is None:
                    return None
            return None

        return current

    async def frozen_charges(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date, end: date, current_cost_of,
    ) -> FrozenCharges:
        """What the standing WEG statements of the scope charged, per current cost (#1069).

        The standing statement of a chain is the one `weg_statement_chain.standing_sql` names: a finalized statement keeps
        standing while its correction is a draft, so what it charged still counts. Of two chains of one period in one scope
        only the one that counts is read (`counting_sql`). Statements whose period overlaps the run's are left out: the same
        period is a statement this run replaces, and the period conflict rule keeps any other overlap out of finalization.
        Statements after the run are read too: they count for the cap, and `FrozenCharges.evidence` leaves them what
        they caught up (#1039), so a year whose payment a later statement caught up stays correctable.
        """
        rows = await self._session.execute(text(
            "SELECT r.period_start, r.period_end, r.snapshot_payload->'inputs'->'cost_positions' AS positions "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            f"AND r.run_type='WEG_JAHRESABRECHNUNG' AND {standing_sql('r')} AND {counting_sql('r')} "
            "AND NOT (r.period_start<=:end AND r.period_end>=:start) "
            f"AND CAST(:scope AS uuid) IS NOT DISTINCT FROM {scope_sql('r')} "
            "ORDER BY r.period_start, r.id"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start, "end": end})
        return fold_statements(
            ((row.period_start, row.period_end, json.loads(row.positions) if isinstance(row.positions, str) else row.positions)
             for row in rows),
            current_cost_of, start)
