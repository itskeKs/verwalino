"""The lines that name the credits a Storno took back of earlier statements (#1121, part F of #916, engine m4.19.0) and the refunds a
Storno gave back (#1260).

A `taken_back` entry of the frozen payment record that names the statements that credited its payment (`credited_by`) is one
line on the page, in the API and on the PDF of the statement: the type and the value date of the payment, the statements that
credited it (their periods), the Berlin day of its Storno and the amount taken back. The record freezes only what cannot be derived
later: which standing statement held the credit. The rest is read whenever page and PDF are drawn, from rows that never change
after booking and finalization (the payment, its Storno, the period of a finalized statement), and never recalculated.

A `taken_back` entry that names the statements that charged its refund (`charged_by`, #1260) is one line of the paragraph „Zurückgenommene
Rückzahlungen“ the same way: the type and the value date of the refund, the Berlin day of its Storno and the amount given back. The
decided line names no statement, so no period is read for it.

A record without `credited_by` or `charged_by` (every statement finalized by m4.18.0 or older, the Storno of a refund frozen before the key
of #1260) has no line: nothing of it changes.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.payment_placement import TAKEN_BACK, berlin_day
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.weg_owner_balance import entry_key

SONDERZAHLUNG = "SONDERZAHLUNG"


def takeback_entries(payload: dict | None) -> list[dict]:
    """The entries of the frozen payment record of a statement that name the statements that credited what they take back."""
    record = (((payload or {}).get("inputs") or {}).get("payment_record")) or []
    return [entry for entry in record if entry.get("role") == TAKEN_BACK and entry.get("credited_by")]


def refund_takeback_entries(payload: dict | None) -> list[dict]:
    """The entries of the frozen payment record of a statement that name the statements that charged the refund they give back."""
    record = (((payload or {}).get("inputs") or {}).get("payment_record")) or []
    return [entry for entry in record if entry.get("role") == TAKEN_BACK and entry.get("charged_by")]


def takeback_lines(
    entries: Iterable[dict], stornos: Mapping[str, tuple[date, datetime]], runs: Mapping[str, tuple[date, date]],
) -> dict[str | tuple[str, str], list[dict]]:
    """The lines per owner or block, in the order of the record (`entries` are rows of its payload).

    `stornos` gives, per Storno, the value date of the payment it reverses and its own booking time; `runs` the period of each
    statement. The amount is what the entry takes back, the `paid` of a Hausgeld payment or a reserve share (not its cash: a share is
    taken back by what its cover credited) and the `levy` of a Sonderzahlung; the take-back of a credit is negative in the record and
    the line says how much was taken back, so it shows the magnitude. Only a credit has a line: the Storno of a refund gives a debit
    back, its entry names no statement (`Placement.credited_by`) and so has none. A statement that cannot be read is left out of the
    years of its line, and an entry whose Storno cannot be read has no line.
    """
    found: dict[str | tuple[str, str], list[dict]] = {}
    for entry in entries:
        facts = stornos.get(entry.get("movement_id") or "")
        if entry.get("role") != TAKEN_BACK or not entry.get("credited_by") or facts is None:
            continue
        value_date, booked_at = facts
        amount = Decimal(entry["levy"] if entry["type"] == SONDERZAHLUNG else entry["paid"])
        found.setdefault(entry_key(entry), []).append({
            "payment_type": entry["type"],
            "value_date": value_date.isoformat(),
            "reversed_on": berlin_day(booked_at).isoformat(),
            "credited": [{"start": runs[run][0].isoformat(), "end": runs[run][1].isoformat()}
                         for run in entry["credited_by"] if run in runs],
            "amount": str(abs(amount)),
        })
    return found


async def takeback_lines_of(
    session: AsyncSession, organization_id: uuid.UUID, runs: Sequence,
) -> dict[uuid.UUID, dict[str | tuple[str, str], list[dict]]]:
    """The lines of the take-backs of each statement of `runs` that has any, by run id: one batch of reads for all of them, none for a
    statement that names no crediting statement."""
    entries = {run.id: takeback_entries(run.snapshot_payload) for run in runs}
    wanted = [entry for found in entries.values() for entry in found]
    if not wanted:
        return {}
    stornos, periods = await WegPaymentYearRepository(session, organization_id).takeback_facts(
        {uuid.UUID(entry["movement_id"]) for entry in wanted},
        {uuid.UUID(statement) for entry in wanted for statement in entry["credited_by"]})
    lines = {run_id: takeback_lines(found, stornos, periods) for run_id, found in entries.items() if found}
    return {run_id: found for run_id, found in lines.items() if found}


def refund_takeback_lines(entries: Iterable[dict], stornos: Mapping[str, tuple[date, datetime]]) -> dict[str | tuple[str, str], list[dict]]:
    """The lines of the refunds given back per owner or block, in the order of the record (`entries` are rows of its payload).

    `stornos` gives, per Storno, the value date of the refund it reverses and its own booking time. The amount is what the entry gives
    back, the `paid` of a Hausgeld refund or a reserve share (not its cash: a share gives back what its cover charged) and the `levy` of
    a Sonderzahlung; the Storno of a refund is positive in the record (the debit given back) and the line shows that magnitude. An entry
    that gives back nothing (a share whose cover charged 0,00) has no line, so a line of 0,00 never appears, and an entry whose Storno
    cannot be read has none.
    """
    found: dict[str | tuple[str, str], list[dict]] = {}
    for entry in entries:
        facts = stornos.get(entry.get("movement_id") or "")
        if entry.get("role") != TAKEN_BACK or not entry.get("charged_by") or facts is None:
            continue
        value_date, booked_at = facts
        amount = abs(Decimal(entry["levy"] if entry["type"] == SONDERZAHLUNG else entry["paid"]))
        if amount == 0:
            continue
        found.setdefault(entry_key(entry), []).append({
            "payment_type": entry["type"],
            "value_date": value_date.isoformat(),
            "reversed_on": berlin_day(booked_at).isoformat(),
            "amount": str(amount),
        })
    return found


async def refund_takeback_lines_of(
    session: AsyncSession, organization_id: uuid.UUID, runs: Sequence,
) -> dict[uuid.UUID, dict[str | tuple[str, str], list[dict]]]:
    """The lines of the refunds given back of each statement of `runs` that has any, by run id: one batch of reads for all of them, none
    for a statement that names no charging statement."""
    entries = {run.id: refund_takeback_entries(run.snapshot_payload) for run in runs}
    wanted = [entry for found in entries.values() for entry in found]
    if not wanted:
        return {}
    stornos, _ = await WegPaymentYearRepository(session, organization_id).takeback_facts(
        {uuid.UUID(entry["movement_id"]) for entry in wanted}, ())
    lines = {run_id: refund_takeback_lines(found, stornos) for run_id, found in entries.items() if found}
    return {run_id: found for run_id, found in lines.items() if found}
