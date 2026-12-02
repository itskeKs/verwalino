"""Reads behind the switch of owner payments from the assigned month to the value date (#907, engine m4.16.0).

From engine m4.12.0 the WEG Jahresabrechnung counts an owner's payment in the year of its value date
(#904). A statement of the engines m4.4.0 to m4.11.0 counted it in the year of its assigned month and stays
as it was finalized (ADR 0003). The first statement computed by value date after such a year must know that
year: the period it closed, when it was finalized, by which engine and what it froze for each owner, so that a
payment around their common year end counts once. Everything here is a read; the amounts are decided by
`app.engine.payment_transition`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.payment_takeback import CreditingStatement, PreviousYearNotReproduced, TakeBack, carried_ids, takebacks
from app.engine.payment_transition import TYPES, has_payments_to_settle
from app.engine.reserve_ledger import reserve_credited_in_full

# The first engine that counts owner payments by value date (#904).
_BY_VALUE_DATE_FROM = (4, 12, 0)
# The first engine whose statement of a corrected period credits what an earlier statement of it credited of a payment
# reversed after that one's finalization, and whose frozen figures include the credits it took back (#916).
_CARRIES_CREDIT_FROM = (4, 18, 0)
# The first engine whose paid Hausgeld is the booked payments by their assigned month with the covered-reserve
# rule: before it the paid figure could be typed in by hand (m4.3.0 took the booked payments, m4.4.0 added the
# cover), so which payments such a statement counted cannot be told.
_BY_ASSIGNED_MONTH_FROM = (4, 4, 0)
# The first engine whose statement credits special levy payments (#405): an earlier statement had no levy block.
_LEVY_PAYMENTS_FROM = (4, 10, 0)
# The first engine whose statement credits a separately paid reserve share in full to an owner without a unit (#917).
_RESERVE_IN_FULL_FROM = (4, 17, 0)
# When a correction replaced the statement `r`: the creation of the correction run, which sets `r.superseded_by_id` in the same
# transaction (`SettlementService.create_correction_run`). A draft correction cannot be deleted and `created_at` is written once,
# so the instant never moves. A successor that cannot be read counts as replaced from the start, as `superseded_by_id` says.
_SUPERSEDED_AT = (
    "CASE WHEN r.superseded_by_id IS NULL THEN NULL ELSE COALESCE((SELECT s.created_at FROM settlement_run s "
    "WHERE s.organization_id=r.organization_id AND s.id=r.superseded_by_id), CAST('epoch' AS timestamptz)) END AS superseded_at")


def _version(text_: str | None) -> tuple[int, ...] | None:
    """The three components of "m<major>.<minor>.<patch>"; a missing or unparseable version is unknown."""
    try:
        parts = tuple(int(part) for part in (text_ or "").removeprefix("m").split("."))
    except ValueError:
        return None
    return parts + (0,) * (3 - len(parts))


def carries_credit(year_before: "PreviousStatement | None") -> bool:
    """Whether a statement of a corrected period credits what an earlier statement of it credited (#916), given the
    statement that closes the day before its period and was in force when it was calculated (`statement_in_force`; None:
    there is none).

    A payment that an earlier statement of the period held and that a Storno reversed after the period ended stays
    credited by the correction (`app.engine.payment_takeback.carried_ids`), unless the year before was counted by the
    assigned month: then the transition rule decides which payments the statement counts (#907) and nothing is carried.
    The one place that decides it, read by the paid amounts (`PaymentService`), by the roster of a correction
    (`CoverageDeclarationRepository.owner_ids`) and by the figure a correction froze, so that the year after it is
    reproduced (`WegPaymentYearRepository.credited_statements`, `app.engine.payment_takeback`). All three get the year
    before from `statement_in_force`, now for the calculation and at the finalization of the correction for the figure.
    """
    return year_before is None or not year_before.by_assigned_month


def _by_owner(rows, key: str) -> dict[uuid.UUID, Decimal]:
    return {uuid.UUID(row["owner_profile_id"]): Decimal(row[key]) for row in rows or []}


def _taken_back(rows) -> dict[uuid.UUID, tuple[Decimal, Decimal]]:
    """Owner -> (paid Hausgeld, paid levy payments) that the statement took back of earlier statements, signed (#916)."""
    found: dict[uuid.UUID, tuple[Decimal, Decimal]] = {}
    for row in rows or []:
        owner = uuid.UUID(row["owner_profile_id"])
        paid, levy = found.get(owner, (Decimal("0.00"), Decimal("0.00")))
        found[owner] = (paid + Decimal(row["paid"]), levy + Decimal(row["levy"]))
    return found


def _statement(row) -> "PreviousStatement":
    inputs = json.loads(row.inputs) if row.inputs else {}
    return PreviousStatement(
        row.period_start, row.period_end, row.finalized_at, row.engine_version,
        paid=_by_owner(inputs["paid_advances"], "paid_total") if "paid_advances" in inputs else None,
        plan_soll=_by_owner(inputs.get("plan_advances"), "plan_advance_total"),
        levy_paid=_by_owner(inputs.get("levy_paid"), "paid_total"),
        taken_back=_taken_back(inputs.get("payment_takebacks")), superseded_at=row.superseded_at)


@dataclass(frozen=True)
class PreviousStatement:
    """The finalized statement that closes the day before a run starts, with what its payload froze per owner.

    `paid` (the paid Hausgeld including the covered reserve share), `plan_soll` (the Soll the cover is capped by) and
    `levy_paid` are read from `inputs` of its payload: an owner missing from `paid` was not on the statement, and one
    missing from `plan_soll` or `levy_paid` had none. `paid` is None when the payload froze none (nothing to compare).
    `taken_back` is what the statement took back itself of earlier statements per owner (`payment_takebacks`, engine
    m4.18.0): its `paid` and `levy_paid` include it. `earlier` are the finalization times of the statements of the same
    period that it corrects, read only for a statement that credits what they credited (`credits_carried`, `carries_credit`).
    `superseded_at` is when a correction replaced it (the creation of the correction run, which sets `superseded_by_id` of
    this one in the same transaction); None: no correction replaced it, it is in force (`statement_in_force`).
    """

    period_start: date
    period_end: date
    finalized_at: datetime
    engine_version: str | None
    paid: dict[uuid.UUID, Decimal] | None = None
    plan_soll: dict[uuid.UUID, Decimal] | None = None
    levy_paid: dict[uuid.UUID, Decimal] | None = None
    taken_back: dict[uuid.UUID, tuple[Decimal, Decimal]] | None = None
    earlier: tuple[datetime, ...] = ()
    superseded_at: datetime | None = None

    def lists(self, owner_id: uuid.UUID) -> bool:
        """The statement had a figure for the owner, so it credited him payments; unknown counts as listed."""
        return self.paid is None or owner_id in self.paid

    def soll_of(self, owner_id: uuid.UUID) -> Decimal | None:
        """The Soll the statement froze for the owner, which capped the cover of his reserve shares; None: he had none."""
        return (self.plan_soll or {}).get(owner_id)

    @property
    def by_value_date(self) -> bool:
        """It counted owner payments by value date, as the run does: nothing to carry over."""
        parts = _version(self.engine_version)
        return parts is not None and parts >= _BY_VALUE_DATE_FROM

    @property
    def by_assigned_month(self) -> bool:
        """It counted owner payments by their assigned month and its credited payments can be told."""
        parts = _version(self.engine_version)
        return parts is not None and _BY_ASSIGNED_MONTH_FROM <= parts < _BY_VALUE_DATE_FROM


    @property
    def credits_carried(self) -> bool:
        """It credits what an earlier statement of its period credited of a payment reversed afterwards (#916)."""
        parts = _version(self.engine_version)
        return parts is not None and parts >= _CARRIES_CREDIT_FROM

    @property
    def credits_reserve_in_full(self) -> bool:
        """It may have credited a separately paid reserve share in full to an owner without a unit (#917)."""
        parts = _version(self.engine_version)
        return parts is not None and parts >= _RESERVE_IN_FULL_FROM

    @property
    def credited_levy_payments(self) -> bool:
        """It had a levy block, so it credited the levy payments of its period by their assigned month."""
        parts = _version(self.engine_version)
        return parts is not None and parts >= _LEVY_PAYMENTS_FROM


def statement_in_force(
    statements: Sequence[PreviousStatement], day: date, at: datetime | None = None,
) -> PreviousStatement | None:
    """The statement that closed on `day` and was in force at the instant `at` (None: now), None if there was none.

    The one place that says which statement of the year before a calculation sees (#916). A statement is in force from its
    finalization until a correction replaces it, and the correction replaces it when it is created, not when it is
    finalized: while a correction is a draft the year it corrects has no statement in force. The calculation of a statement
    reads it now (`WegPaymentYearRepository.previous_statement`) and the reproduction of what a finalized correction
    decided from it reads it at the instant that correction was finalized (`credited_statements`), so the two cannot differ.
    `statements` are the finalized statements of the scope in the order of the read (earliest period start, then
    finalization, then id); the first in force wins.
    """
    return next((statement for statement in statements if statement.period_end == day and (
        statement.superseded_at is None if at is None else
        statement.finalized_at <= at and (statement.superseded_at is None or statement.superseded_at > at))), None)


class WegPaymentYearRepository:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID):
        self._session = session
        self._org_id = org_id

    async def previous_statement(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date,
    ) -> PreviousStatement | None:
        """The finalized WEG statement of the scope in force now whose period ends the day before `start`.

        Which one is in force is decided by `statement_in_force`: a statement a correction replaced is not, even while that
        correction is a draft. Another scope's statement of the property is no predecessor: its payments are not this run's.
        """
        rows = (await self._session.execute(text(
            "SELECT r.period_start, r.period_end, r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version, "
            f"CAST(r.snapshot_payload->'inputs' AS text) AS inputs, {_SUPERSEDED_AT} "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            "AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' "
            "AND r.period_end=CAST(:start AS date)-1 "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id) "
            "ORDER BY r.period_start, r.finalized_at, r.id"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start})).all()
        return statement_in_force([_statement(row) for row in rows], start - timedelta(days=1))

    async def credited_statements(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date,
    ) -> list[PreviousStatement]:
        """The WEG statements in force of the scope that ended before `start` and counted by value date.

        These are the statements whose credits a Storno booked from `start` on can take back (#916): per period the
        finalized statement that no correction replaced, and while the only correction is still a draft the last
        finalized one, which is still in force; one of the engines that counted by the assigned month is taken back by the
        transition rule (#907) instead. One statement per period: the smallest id decides, as for `previous_statement`. A
        statement of `m4.18.0` or later that corrects an earlier one carries the finalization times of the earlier
        statements of its period, superseded ones included (`earlier`): what they credited of a payment reversed
        afterwards, it credits too.
        """
        rows = (await self._session.execute(text(
            "SELECT r.period_start, r.period_end, r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version, "
            f"CAST(r.snapshot_payload->'inputs' AS text) AS inputs, {_SUPERSEDED_AT} "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            "AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' "
            "AND r.period_end<CAST(:start AS date) "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id) "
            "ORDER BY r.period_start, r.period_end, r.finalized_at, r.id"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start})).all()
        every = [_statement(row) for row in rows]
        by_period: dict[tuple[date, date], list[PreviousStatement]] = {}
        for statement in every:
            if statement.by_value_date:
                by_period.setdefault((statement.period_start, statement.period_end), []).append(statement)
        statements = []
        for chain in by_period.values():
            current = next((statement for statement in chain if statement.superseded_at is None), chain[-1])
            earlier = tuple(statement.finalized_at for statement in chain if statement.finalized_at < current.finalized_at)
            # Whether the correction carried was decided from the year before as the calculation saw it when the correction
            # was finalized (`statement_in_force`, the one reading that the calculation uses too, now).
            carried = current.credits_carried and carries_credit(
                statement_in_force(every, current.period_start - timedelta(days=1), current.finalized_at))
            statements.append(replace(current, earlier=earlier) if carried else current)
        return statements

    async def earlier_finalizations(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date, end: date,
    ) -> tuple[datetime, ...]:
        """When the finalized WEG statements of exactly this period and scope were finalized, superseded ones included (#916).

        A statement computed for the period (the draft of a correction) counts a payment that one of them held and that
        was reversed afterwards as credited (`app.engine.payment_takeback.carried_payments`). Only statements that
        counted by value date are read: one counted by the assigned month credited other payments.
        """
        rows = (await self._session.execute(text(
            "SELECT r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            "AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' "
            "AND r.period_start=CAST(:start AS date) AND r.period_end=CAST(:end AS date) "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id) "
            "ORDER BY r.finalized_at, r.id"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start, "end": end})).all()
        return tuple(row.finalized_at for row in rows if (_version(row.engine_version) or (0,)) >= _BY_VALUE_DATE_FROM)

    async def carried_payers(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date, end: date,
    ) -> set[uuid.UUID]:
        """The owners whose payment a correction of [start, end] counts as received though it was reversed (#916).

        A payment that an earlier statement of exactly this period and scope held and whose Storno was booked after the
        period ended is credited by the correction (`app.engine.payment_takeback.carried_ids`, the one place that decides
        it, read here and by the paid amounts), so its payer belongs to the correction even without a unit in the period
        and with no payment of the period that is not reversed. One read of the reversed payments of the property of the
        period and their Stornos, whatever the number of owners; nothing is read when no statement of the period was
        finalized before.
        """
        finalizations = await self.earlier_finalizations(property_id, scope_id, start, end)
        if not finalizations:
            return set()
        rows = (await self._session.execute(text(
            "SELECT p.id, p.owner_profile_id, p.payment_type, p.value_date, p.status, p.booked_at, p.reversed_by_id, "
            "p.reverses_id FROM payment p WHERE p.organization_id=:org AND p.property_id=:property "
            "AND p.owner_profile_id IS NOT NULL AND p.payment_type = ANY(:types) AND "
            "((p.reversed_by_id IS NOT NULL AND p.value_date BETWEEN :start AND :end) OR p.reverses_id IN ("
            "SELECT o.id FROM payment o WHERE o.organization_id=:org AND o.property_id=:property "
            "AND o.reversed_by_id IS NOT NULL AND o.value_date BETWEEN :start AND :end))"),
            {"org": self._org_id, "property": property_id, "types": list(TYPES), "start": start, "end": end})).all()
        carried = carried_ids(rows, start, end, finalizations)
        return {row.owner_profile_id for row in rows if row.id in carried}

    async def takebacks(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date, end: date, unit_owners,
    ) -> tuple[dict[uuid.UUID, list[TakeBack]], dict[uuid.UUID, PreviousYearNotReproduced]]:
        """What Stornos booked in [start, end] take back of finalized statements, per owner (#916, engine m4.18.0).

        An owner is read when a Storno of his, of one of the three payment types, was booked in the period (the
        Europe/Berlin day of `booked_at`). The second answer names the owners whose
        finalized year cannot be reproduced from the payments (`PreviousYearNotReproduced`): they have no figure, the
        statement refuses. `unit_owners(subject)` says who holds a unit in a period and who ever owned one
        (`CoverageDeclarationRepository.unit_owners`), which decides how a finalized year credited a reserve share.
        """
        statements = await self.credited_statements(property_id, scope_id, start)
        if not statements:
            return {}, {}
        rows = await self._session.execute(text(
            "SELECT DISTINCT s.owner_profile_id FROM payment s WHERE s.organization_id=:org AND s.property_id=:property "
            "AND s.owner_profile_id IS NOT NULL AND s.status='booked' AND s.reverses_id IS NOT NULL "
            "AND s.payment_type = ANY(:types) AND CAST(s.booked_at AT TIME ZONE 'Europe/Berlin' AS date) BETWEEN :start AND :end"),
            {"org": self._org_id, "property": property_id, "types": list(TYPES), "start": start, "end": end})
        candidates = sorted((row.owner_profile_id for row in rows), key=str)
        found: dict[uuid.UUID, list[TakeBack]] = {}
        refused: dict[uuid.UUID, PreviousYearNotReproduced] = {}
        holders: dict[tuple[date, date], dict[str, bool]] = {}
        for owner_id in candidates:
            payments = (await self._session.execute(text(
                "SELECT p.id, p.payment_type, p.direction, p.amount, p.period_year, p.period_month, p.value_date, "
                "p.status, p.booked_at, p.reversed_by_id, p.reverses_id, p.owner_profile_id FROM payment p "
                "WHERE p.organization_id=:org AND p.property_id=:property AND p.owner_profile_id=:owner "
                "AND p.payment_type = ANY(:types)"),
                {"org": self._org_id, "property": property_id, "owner": owner_id, "types": list(TYPES)})).all()
            credits = []
            for statement in statements:
                if not statement.lists(owner_id):
                    continue
                period = (statement.period_start, statement.period_end)
                soll = statement.soll_of(owner_id)
                in_full = False
                if statement.credits_reserve_in_full and any(
                        p.payment_type == "RUECKLAGENANTEIL" for p in payments if period[0] <= p.value_date <= period[1]):
                    if period not in holders:
                        holders[period] = await unit_owners(SimpleNamespace(
                            property_id=property_id, period_start=period[0], period_end=period[1]))
                    in_full = reserve_credited_in_full(
                        holds_unit=holders[period].get(str(owner_id), False), ever_owned=str(owner_id) in holders[period],
                        plan_soll=soll or Decimal("0.00"))
                taken_paid, taken_levy = (statement.taken_back or {}).get(owner_id, (Decimal("0.00"), Decimal("0.00")))
                credits.append(CreditingStatement(
                    statement.period_start, statement.period_end, statement.finalized_at, soll, in_full,
                    None if statement.paid is None else statement.paid[owner_id],
                    (statement.levy_paid or {}).get(owner_id, Decimal("0.00")), taken_paid, taken_levy, statement.earlier))
            try:
                items = takebacks(payments, start, end, credits)
            except PreviousYearNotReproduced as exc:
                refused[owner_id] = exc
                continue
            if items:
                found[owner_id] = items
        return found, refused

    async def payers_to_settle(
        self, property_id: uuid.UUID, previous: PreviousStatement, start: date, end: date, *, known: set[str],
        ever_owned: set[str],
    ) -> set[uuid.UUID]:
        """The payers outside `known` (the owners and plan owners of the run) who still have a payment to settle.

        A payer with a payment received in the previous period or in the run's belongs to the run without a unit in it
        (#904) unless the transition leaves nothing of his payments: his payments the previous statement credited
        are left out, and a person with nothing to settle is not named. A payment reversed after that statement
        was finalized stays in the reading, because its credit is taken back from the payer, and so does a payment
        received in the previous period and booked after that statement was finalized, which is caught up. A payer
        outside `known` holds no unit and has no Soll in the run; whether his reserve shares count in full is decided by
        `reserve_credited_in_full` with `ever_owned` (the owners with an ownership of the scope at any time), as for
        the statement and the reserve ledger, and he is read with the credit the statement gives him.
        """
        rows = await self._session.execute(text(
            "SELECT DISTINCT p.owner_profile_id FROM payment p WHERE p.organization_id=:org "
            "AND p.property_id=:property AND p.owner_profile_id IS NOT NULL AND p.status='booked' "
            "AND p.reverses_id IS NULL AND p.payment_type = ANY(:types) "
            "AND p.value_date BETWEEN :previous_start AND :end"),
            {"org": self._org_id, "property": property_id, "types": list(TYPES),
             "previous_start": previous.period_start, "end": end})
        found = set()
        for owner_id in {row.owner_profile_id for row in rows if str(row.owner_profile_id) not in known}:
            payments = (await self._session.execute(text(
                "SELECT p.id, p.payment_type, p.direction, p.amount, p.period_year, p.period_month, p.value_date, "
                "p.status, p.booked_at, p.reversed_by_id, p.reverses_id, p.owner_profile_id FROM payment p "
                "WHERE p.organization_id=:org AND p.property_id=:property AND p.owner_profile_id=:owner "
                "AND p.payment_type = ANY(:types)"),
                {"org": self._org_id, "property": property_id, "owner": owner_id, "types": list(TYPES)})).all()
            in_full = reserve_credited_in_full(
                holds_unit=False, ever_owned=str(owner_id) in ever_owned, plan_soll=Decimal("0.00"))
            if has_payments_to_settle(payments, start, end, previous, listed=previous.lists(owner_id),
                                      credited_in_full=in_full, cover_soll=previous.soll_of(owner_id)):
                found.add(owner_id)
        return found
