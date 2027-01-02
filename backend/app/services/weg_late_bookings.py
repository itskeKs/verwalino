"""The lines that name the payments a statement counts for a year that was already closed (#1122, part G of #1002, engine m4.19.0;
the refunds #1260).

A `carried` entry of the frozen payment record, or a `kept` one of the correction of the year that carried it, that names the
statement that closed the year without its payment (`closed_by`; an assigned-month statement holds a payment assigned past its end in
part, and the rest is carried) is one line on the page, in the API and on the PDF of the statement: the type and the value date of the
payment, the period of the statement that was closed and the amount the statement counts of it, which is the part of the payment
that the closed statement does not contain. The record freezes only what cannot be derived later: which statement it was. The rest is
read whenever page and PDF are drawn, from rows that never change after booking and finalization (the value date of the payment, the
period of a finalized statement), and never recalculated.

A refund booked after its year was finalized (an outgoing payment) is a line like a credit is, with its negative amount (#1260, owner
decision on #651): the page and the PDF write „Rückzahlung“ for it and the amount with a minus sign. The entry of a refund names the
closed statement the same way (`Placement.late_root`), and the sign of its `cash` is what tells a refund from a credit.

A record without `closed_by` (every statement finalized by m4.18.0 or older, the #907 `carried` entries of those included, a late
refund frozen before the key of #1260) has no line: nothing of it changes.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.payment_record import CARRIED, KEPT
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.weg_owner_balance import entry_key


CARRYING = (CARRIED, KEPT)      # the roles whose entry freezes `closed_by` (`entries_payload`)


def late_booking_entries(payload: dict | None) -> list[dict]:
    """The entries of the frozen payment record of a statement that name the statement that closed the year of their payment."""
    record = (((payload or {}).get("inputs") or {}).get("payment_record")) or []
    return [entry for entry in record if entry.get("role") in CARRYING and entry.get("closed_by")]


def late_booking_lines(
    entries: Iterable[dict], value_dates: Mapping[str, date], runs: Mapping[str, tuple[date, date]],
) -> dict[str | tuple[str, str], list[dict]]:
    """The lines per owner or block, in the order of the record (`entries` are rows of its payload).

    `value_dates` gives the value date of each payment, `runs` the period of each statement. The amount is the `cash` of the entry,
    what the statement counts of the payment, the whole of it or the rest of a payment that the closed statement holds in part (a
    line never shows the amount of the whole payment): a Hausgeld payment is credited at it, a Sonderzahlung is its levy, and a reserve share
    goes into the reserve in full, whatever of it the Hausgeld Soll leaves to cover (`paid`; a share at cover 0 shows its cash too). A
    refund counts negative: its line has the negative cash, and that sign is what makes it a refund (a credit's cash is positive).
    An entry whose cash is zero has no line, whatever it names, so a line of 0,00 never appears. A statement that cannot be read leaves
    the period out of its line, a payment that cannot be read leaves the line out.
    """
    found: dict[str | tuple[str, str], list[dict]] = {}
    for entry in entries:
        value_date, cash = value_dates.get(entry.get("movement_id") or ""), Decimal(entry["cash"])
        if entry.get("role") not in CARRYING or not entry.get("closed_by") or value_date is None or cash == 0:
            continue
        period = runs.get(entry["closed_by"])
        found.setdefault(entry_key(entry), []).append({
            "payment_type": entry["type"],
            "value_date": value_date.isoformat(),
            "closed": {"start": period[0].isoformat(), "end": period[1].isoformat()} if period is not None else None,
            "amount": str(cash),
        })
    return found


async def late_booking_lines_of(
    session: AsyncSession, organization_id: uuid.UUID, runs: Sequence,
) -> dict[uuid.UUID, dict[str | tuple[str, str], list[dict]]]:
    """The lines of the late bookings of each statement of `runs` that has any, by run id: one batch of reads for all of them, none
    for a statement that names no closed year."""
    entries = {run.id: late_booking_entries(run.snapshot_payload) for run in runs}
    wanted = [entry for found in entries.values() for entry in found]
    if not wanted:
        return {}
    value_dates, periods = await WegPaymentYearRepository(session, organization_id).late_booking_facts(
        {uuid.UUID(entry["movement_id"]) for entry in wanted}, {uuid.UUID(entry["closed_by"]) for entry in wanted})
    lines = {run_id: late_booking_lines(found, value_dates, periods) for run_id, found in entries.items() if found}
    return {run_id: found for run_id, found in lines.items() if found}
