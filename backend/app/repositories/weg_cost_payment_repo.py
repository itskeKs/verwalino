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
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# The first engine that charges a cost by its payment. A finalized statement of an earlier engine charged
# every cost by its service period.
PAYMENT_YEAR_ENGINE = (4, 15, 0)
COMMUNITY_ACCOUNT_TYPES = ("LAUFEND", "RUECKLAGE")
_MAX_CHAIN = 100


@dataclass(frozen=True)
class BankEvidence:
    """One assigned outgoing bank line of a cost chain; `amount` is the positive amount paid."""

    cost_entry_id: uuid.UUID
    value_date: date
    amount: Decimal
    bank_account_id: uuid.UUID


@dataclass(frozen=True)
class UnassignedDebit:
    """An outgoing bank line of the period on a community account that is still „Neu“."""

    value_date: date
    amount: Decimal
    counterparty: str | None


@dataclass(frozen=True)
class FrozenCharge:
    """What the finalized statements of the scope charged for one current cost (its whole chain).

    `legacy`: a finalized statement of an engine before `m4.15.0` charged the chain by its service
    period, so it keeps that rule for its remaining days. `charged`, `declared` and `reserve_deducted`
    sum the payment-year positions of the statements since: the gross charged, the part of it that was
    a declaration and the reserve financing deducted from it.
    """

    legacy: bool = False
    charged: Decimal = Decimal("0.00")
    declared: Decimal = Decimal("0.00")
    reserve_deducted: Decimal = Decimal("0.00")


def engine_before_payment_year(engine_version: str | None) -> bool:
    """Whether a statement's engine version is older than `m4.15.0`; a missing or unreadable one is."""
    try:
        parts = tuple(int(part) for part in (engine_version or "").removeprefix("m").split("."))
    except ValueError:
        return True
    width = max(len(parts), len(PAYMENT_YEAR_ENGINE))
    padded = parts + (0,) * (width - len(parts))
    return padded < PAYMENT_YEAR_ENGINE + (0,) * (width - len(PAYMENT_YEAR_ENGINE))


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
            "SELECT t.cost_entry_id, t.value_date, -t.amount AS amount, t.bank_account_id FROM bank_transaction t "
            "WHERE t.organization_id=:org AND t.bank_account_id=ANY(CAST(:accounts AS uuid[])) "
            "AND t.cost_entry_id IS NOT NULL AND t.amount<0 ORDER BY t.value_date, t.id"),
            {"org": self._org_id, "accounts": accounts})
        return [BankEvidence(row.cost_entry_id, row.value_date, row.amount, row.bank_account_id) for row in rows]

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
        split (`intake_reviewed`), which has no implicit successor. A current cost maps to itself; a
        version of a reviewed split without a successor maps to None.
        """
        rows = await self._session.execute(text(
            "SELECT c.id, c.superseded_by_id, c.bank_coverage_successor_id, EXISTS("
            "  SELECT 1 FROM document_cost_link l JOIN allocation_set s "
            "    ON s.organization_id=l.organization_id AND s.id=l.allocation_set_id "
            "  WHERE l.organization_id=c.organization_id AND l.cost_entry_id=c.id AND s.kind='intake_reviewed') AS reviewed "
            "FROM cost_entry c WHERE c.organization_id=:org AND c.property_id=:property AND c.superseded_by_id IS NOT NULL"),
            {"org": self._org_id, "property": property_id})
        following: dict[uuid.UUID, uuid.UUID | None] = {}
        for row in rows:
            if row.bank_coverage_successor_id is not None:
                following[row.id] = row.bank_coverage_successor_id
            else:
                following[row.id] = None if row.reviewed else row.superseded_by_id

        def current(cost_id: uuid.UUID) -> uuid.UUID | None:
            for _ in range(_MAX_CHAIN):
                if cost_id not in following:
                    return cost_id
                cost_id = following[cost_id]
                if cost_id is None:
                    return None
            return None

        return current

    async def frozen_charges(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date, end: date, current_cost_of,
    ) -> dict[uuid.UUID, FrozenCharge]:
        """What the finalized, non-superseded WEG statements of the scope charged, per current cost.

        Statements whose period overlaps the run's are left out: the same period is a statement this run
        replaces, and the period conflict rule keeps any other overlap out of finalization.
        """
        rows = await self._session.execute(text(
            "SELECT r.engine_version, r.snapshot_payload->'inputs'->'cost_positions' AS positions "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            "AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' AND r.superseded_by_id IS NULL "
            "AND NOT (r.period_start<=:end AND r.period_end>=:start) "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id)"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start, "end": end})
        charges: dict[uuid.UUID, FrozenCharge] = {}
        for row in rows:
            legacy = engine_before_payment_year(row.engine_version)
            positions = json.loads(row.positions) if isinstance(row.positions, str) else row.positions
            for position in positions or []:
                cost = current_cost_of(uuid.UUID(position["cost_entry_id"]))
                if cost is None:
                    continue
                before = charges.get(cost, FrozenCharge())
                if legacy:
                    charges[cost] = FrozenCharge(True, before.charged, before.declared, before.reserve_deducted)
                elif position.get("charge_basis") == "PAYMENT_YEAR":
                    charges[cost] = FrozenCharge(
                        before.legacy,
                        before.charged + Decimal(position["paid_in_period"]),
                        before.declared + Decimal(position["declared_in_period"]),
                        before.reserve_deducted + Decimal(position["reserve_deducted"]))
        return charges
