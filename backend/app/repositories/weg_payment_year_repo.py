"""Reads behind the switch of owner payments from the assigned month to the value date (#907, engine m4.16.0).

From engine m4.12.0 the WEG Jahresabrechnung counts an owner's payment in the year of its value date
(#904). A statement of the engines m4.4.0 to m4.11.0 counted it in the year of its assigned month and stays
as it was finalized (ADR 0003). The first statement computed by value date after such a year must know that
year: the period it closed, when it was finalized and by which engine, so that a payment around their common
year end counts once. Everything here is a read; the amounts are decided by `PaymentService`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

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


@dataclass(frozen=True)
class PreviousStatement:
    """The finalized statement that closes the day before a run starts."""

    period_start: date
    period_end: date
    finalized_at: datetime
    engine_version: str | None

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
        """The finalized, non-superseded WEG statement of the scope whose period ends the day before `start`.

        Another scope's statement of the property is no predecessor: its payments are not this run's.
        """
        row = (await self._session.execute(text(
            "SELECT r.period_start, r.period_end, r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version "
            "FROM settlement_run r WHERE r.organization_id=:org AND r.property_id=:property "
            "AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' AND r.superseded_by_id IS NULL "
            "AND r.period_end=CAST(:start AS date)-1 "
            "AND CAST(:scope AS uuid) IS NOT DISTINCT FROM (SELECT b.scope_id FROM accounting_scope_binding b "
            "  WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id) "
            "ORDER BY r.period_start, r.finalized_at LIMIT 1"),
            {"org": self._org_id, "property": property_id, "scope": scope_id, "start": start})).first()
        return None if row is None else PreviousStatement(
            row.period_start, row.period_end, row.finalized_at, row.engine_version)

    async def caught_up_owners(
        self, property_id: uuid.UUID, previous: PreviousStatement, start: date, end: date,
    ) -> set[uuid.UUID]:
        """The owners with a payment received in the previous period that the old rule assigned to a month of the run.

        Such a payment was not counted by the previous statement and is caught up by the run, so its payer belongs
        to the run whether or not the payer holds a unit in it. The month test is the one of the old rule
        (`PaymentService._scope_payments_to_period`): a month inside the run's months, or, without a month, a year
        inside the run's years; booked, not reversed, not a reversal, of the three types the statement credits.
        """
        rows = await self._session.execute(text(
            "SELECT DISTINCT p.owner_profile_id FROM payment p WHERE p.organization_id=:org "
            "AND p.property_id=:property AND p.owner_profile_id IS NOT NULL AND p.status='booked' "
            "AND p.reversed_by_id IS NULL AND p.reverses_id IS NULL "
            "AND p.payment_type IN ('HAUSGELD_VORSCHUSS','RUECKLAGENANTEIL','SONDERZAHLUNG') "
            "AND p.value_date BETWEEN :previous_start AND :previous_end AND p.period_year IS NOT NULL "
            "AND CASE WHEN p.period_month IS NULL THEN p.period_year BETWEEN :first_year AND :last_year "
            "ELSE p.period_year*12+p.period_month BETWEEN :first_month AND :last_month END"),
            {"org": self._org_id, "property": property_id,
             "previous_start": previous.period_start, "previous_end": previous.period_end,
             "first_year": start.year, "last_year": end.year,
             "first_month": start.year * 12 + start.month, "last_month": end.year * 12 + end.month})
        return {row.owner_profile_id for row in rows}
