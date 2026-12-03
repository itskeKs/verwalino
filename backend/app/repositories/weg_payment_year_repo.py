"""Reads behind the switch of owner payments from the assigned month to the value date (#907, engine m4.16.0).

From engine m4.12.0 the WEG Jahresabrechnung counts an owner's payment in the year of its value date
(#904). A statement of the engines m4.4.0 to m4.11.0 counted it in the year of its assigned month and stays
as it was finalized (ADR 0003). The first statement computed by value date after such a year must know that
year: the period it closed, when it was finalized, by which engine and what it froze for each owner, so that a
payment around their common year end counts once. Everything here is a read; the amounts are decided by
`app.engine.payment_record` (which of the payments a statement counts) and `app.engine.payment_transition` (what the
year before credited of them).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.payment_record import PaymentRecord, build_payment_record
from app.engine.payment_transition import TYPES
from app.repositories.weg_statement_chain import counting_sql, standing_sql

# The first engine that counts owner payments by value date (#904).
_BY_VALUE_DATE_FROM = (4, 12, 0)
# The first engine whose paid Hausgeld is the booked payments by their assigned month with the covered-reserve
# rule: before it the paid figure could be typed in by hand (m4.3.0 took the booked payments, m4.4.0 added the
# cover), so which payments such a statement counted cannot be told.
_BY_ASSIGNED_MONTH_FROM = (4, 4, 0)
# The first engine whose statement credits special levy payments (#405): an earlier statement had no levy block.
_LEVY_PAYMENTS_FROM = (4, 10, 0)


def _version(text_: str | None) -> tuple[int, ...] | None:
    """The three components of "m<major>.<minor>.<patch>"; a missing or unparseable version is unknown."""
    try:
        parts = tuple(int(part) for part in (text_ or "").removeprefix("m").split("."))
    except ValueError:
        return None
    return parts + (0,) * (3 - len(parts))


def _by_owner(rows, key: str) -> dict[uuid.UUID, Decimal]:
    return {uuid.UUID(row["owner_profile_id"]): Decimal(row[key]) for row in rows or []}


@dataclass(frozen=True)
class PreviousStatement:
    """The finalized statement that closes the day before a run starts, with what its payload froze per owner.

    `paid` (the paid Hausgeld including the covered reserve share), `plan_soll` (the Soll the cover is capped by) and
    `levy_paid` are read from `inputs` of its payload: an owner missing from `paid` was not on the statement, and one
    missing from `plan_soll` or `levy_paid` had none. `paid` is None when the payload froze none (nothing to compare).
    """

    period_start: date
    period_end: date
    finalized_at: datetime
    engine_version: str | None
    paid: dict[uuid.UUID, Decimal] | None = None
    plan_soll: dict[uuid.UUID, Decimal] | None = None
    levy_paid: dict[uuid.UUID, Decimal] | None = None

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
    def credited_levy_payments(self) -> bool:
        """It had a levy block, so it credited the levy payments of its period by their assigned month."""
        parts = _version(self.engine_version)
        return parts is not None and parts >= _LEVY_PAYMENTS_FROM


class WegPaymentYearRepository:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID):
        self._session = session
        self._org_id = org_id

    async def previous_statement(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date,
    ) -> PreviousStatement | None:
        """The standing WEG statement of the scope whose period ends the day before `start` (#1067).

        The one that stands while its correction is a draft, and the one of the counting chain where older data holds two
        chains of one period (`app.repositories.weg_statement_chain`). Another scope's statement of the property is no
        predecessor: its payments are not this run's.
        """
        row = (await self._session.execute(text(
            "SELECT r.period_start, r.period_end, r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version, "
            "CAST(r.snapshot_payload->'inputs' AS text) AS inputs "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            f"AND r.run_type='WEG_JAHRESABRECHNUNG' AND {standing_sql('r')} AND {counting_sql('r')} "
            "AND r.period_end=CAST(:start AS date)-1 "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id) "
            "ORDER BY r.period_start, r.finalized_at, r.id LIMIT 1"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start})).first()
        if row is None:
            return None
        inputs = json.loads(row.inputs) if row.inputs else {}
        return PreviousStatement(
            row.period_start, row.period_end, row.finalized_at, row.engine_version,
            paid=_by_owner(inputs["paid_advances"], "paid_total") if "paid_advances" in inputs else None,
            plan_soll=_by_owner(inputs.get("plan_advances"), "plan_advance_total"),
            levy_paid=_by_owner(inputs.get("levy_paid"), "paid_total"))

    async def payment_record(
        self, property_id: uuid.UUID, start: date, end: date, *, previous: PreviousStatement | None,
        unit_owners: dict[str, bool], plan_soll: dict[uuid.UUID, Decimal],
    ) -> PaymentRecord:
        """The payment record of the statement of [start, end] of a property (#1062, engine m4.18.0).

        The one function that feeds `app.engine.payment_record.build_payment_record`: it reads the booked owner payments
        of the property once, whatever the number of owners and payments, and the engine says which of them the statement
        counts. `previous` is the statement that closes the day before if it counted by the assigned month (#907), else
        None; `unit_owners` are the owners of a unit of the scope at any time (`CoverageDeclarationRepository.unit_owners`),
        `plan_soll` the dated Hausgeld Soll per owner that caps the cover of a reserve share. The paid figures, the levy
        figures and the roster of a statement are read from what it returns; a caller that has no Soll to give (the roster)
        passes none and reads only `payers`, which do not depend on it.
        """
        rows = (await self._session.execute(text(
            "SELECT p.id, p.owner_profile_id, p.payment_type, p.direction, p.amount, p.period_year, p.period_month, "
            "p.value_date, p.status, p.booked_at, p.reversed_by_id, p.reverses_id FROM payment p "
            "WHERE p.organization_id=:org AND p.property_id=:property AND p.owner_profile_id IS NOT NULL "
            "AND p.status='booked' AND p.payment_type = ANY(:types)"),
            {"org": self._org_id, "property": property_id, "types": list(TYPES)})).all()
        return build_payment_record(
            rows, start, end, previous=previous, plan_soll=plan_soll,
            unit_owners={uuid.UUID(owner): holds for owner, holds in unit_owners.items()})
