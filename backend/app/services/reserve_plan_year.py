"""An asset report measures the Rücklagenanteile against its whole plan years (#466, engine m4.19.1).

Today's ledger is computed first and unchanged. Where the history of the reserve is plain, a row per owner then takes out what the
Hausgeld Soll of the open plan years (those no annual statement closed) covers already (`app.engine.reserve_ledger.with_plan_years`);
a history that is not plain keeps today's ledger. Every reserve history reads a ledger without those rows (`without_plan_years`).
"""
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from fastapi import HTTPException

from app.engine.payment_blocks import PaymentUnitUnknown, UnitOwnersUnknown
from app.engine.payment_placement import BLOCKS_FROM, RecordRefusal, at_least
from app.engine.payment_record import build_payment_record
from app.engine.reserve_ledger import held_out, planned_reserve_per_owner, split_taken, with_plan_years
from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.payment_service import dated_plan_soll
from app.services.reserve_ledger_service import _placed, frozen_ledger

ZERO = Decimal('0.00')
DAY = timedelta(days=1)


def _frozen(statement) -> dict:
    return (statement.snapshot_payload or {}).get('reserve_ledger') or {}


def _shown_closing(statement) -> Decimal:
    """The closing the statement printed; its ledger as a history reads it may differ by what the rule holds out."""
    shown = _frozen(statement).get('closing_balance')
    return frozen_ledger(statement).closing if shown is None else Decimal(shown)


def _later(a, b) -> bool:
    """`a` lies after `b`, or one of the times is missing (the columns are nullable): the order is then not known."""
    return a is None or b is None or a > b


def _covers(plans, periods) -> bool:
    for start, end in periods:
        day = start
        while day <= end:
            plan = next((p for p in plans if p.period_start <= day <= p.period_end), None)
            if plan is None:
                return False
            day = plan.period_end + DAY
    return True


def _holding_throughout(history, start: date, end: date) -> set:
    """The owners who hold every unit they hold in [start, end] through all of it; `valid_to` is the first day not held (ADR 0006)."""
    held = [o for o in history if o.valid_from <= end and (o.valid_to is None or o.valid_to > start)]
    return {o.owner_profile_id for o in held} - {
        o.owner_profile_id for o in held if o.valid_from > start or (o.valid_to is not None and o.valid_to <= end)}


async def plan_year_ledger(service, run, ledger, record, others, entries, payments, scope_id) -> dict:
    """The ledger the draft `run` shows: today's `ledger`, with the rows of its whole plan years where its history is plain.

    `others` are the standing statements of the other periods (`ReserveLedgerService._booked`), `entries` the reserve entries and
    `payments` the payments that today's ledger read. Where an earlier report holds money out that today's ledger does not,
    `opening_corrections` names the difference from the closing that report printed.
    """
    earlier = [x for x in others if x.period_end < run.period_start]
    last = max((x for x in earlier if x.period_end + DAY == run.period_start), key=lambda x: x.period_start, default=None)
    shown = None if last is None else _shown_closing(last.statement)
    due = await _left_the_reserve(service, run, ledger, record, others, entries, payments, scope_id)
    if due is None:
        if last is not None and shown != last.ledger.closing:
            return {**ledger, 'opening_corrections': format(Decimal(ledger['opening_balance']) - shown, '.2f')}
        return ledger
    # What the open report that ends the day before holds out; after an annual statement the rule starts afresh.
    opened = [x for x in others if x.statement.run_type != 'WEG_JAHRESABRECHNUNG']
    before = held_out(_frozen(opened[-1].statement)) if opened and opened[-1].period_end + DAY == run.period_start else {}
    if not before and not any(due.values()) and not any(held_out(_frozen(x.statement)) for x in earlier):
        return ledger
    return with_plan_years(ledger, run.period_end, due, before, shown)


async def _left_the_reserve(service, run, ledger, record, others, entries, payments, scope_id) -> dict[str, Decimal] | None:
    """What must have left the reserve by the end of `run` beyond the split rows of the periods, per owner; None where the
    history is not plain. It reads a few rows per open plan year, never per payment."""
    from app.services.weg_settlement_service import ENGINE_VERSION

    # An asset report only, and owner by owner: a block ledger (m4.20.0) names its split by unit, which the rule does not read.
    if run.run_type != 'VERMOEGENSBERICHT' or at_least(ENGINE_VERSION, BLOCKS_FROM):
        return None
    # Without a Rücklagenanteil nothing can be held out, and nothing more is read.
    if not any(p.payment_type == 'RUECKLAGENANTEIL' for p in payments):
        return {}
    # The standing ledgers end before the report, without an overlap or a gap, none finalized after the one that follows it.
    if any(x.period_end >= run.period_start for x in others) or any(
            a.period_end + DAY != b.period_start or _later(a.finalized_at, b.finalized_at) for a, b in zip(others, others[1:])):
        return None
    # No entry typed by hand in any of them or this one (the typed opening is money), and no Hausgeld assigned by hand.
    listed = [ledger['entries'], *(_frozen(x.statement).get('entries') or [] for x in others)]
    typed = [row for rows in listed for row in rows if row['kind'] == 'OVERRIDE']
    if any(row.get('component') != 'OPENING' for row in typed) or any(
            entry.component == 'CONTRIBUTION' and entry.payment_id for entry in entries):
        return None
    chains = await service.repo.chain_members([run.id, *(x.statement.id for x in others)])
    if not all(_placed(member) for members in chains.values() for member in members):
        return None
    annuals = [x for x in others if x.statement.run_type == 'WEG_JAHRESABRECHNUNG']
    opened = [x for x in others if x.statement.run_type != 'WEG_JAHRESABRECHNUNG']
    days = [(x.period_start, x.period_end) for x in opened] + [(run.period_start, run.period_end)]
    first = others[0].period_start if others else run.period_start
    versions = await service.repo.cash_plans(run, first)
    plans = sorted((p for p in versions if p.superseded_by_id is None
                    and any(p.period_start <= end and p.period_end >= start for start, end in days)), key=lambda p: p.period_start)
    # One standing plan on each open day, and no plan finalized after a ledger of its year.
    if any(a.period_end >= b.period_start for a, b in zip(plans, plans[1:])) or not _covers(plans, days):
        return None
    ledgers = [(run.period_start, run.period_end, member.finalized_at) for member in chains.get(run.id, [])[:1]]
    ledgers += [(x.period_start, x.period_end, x.root_finalized_at) for x in others]
    if any(p.period_start <= end and p.period_end >= start and _later(p.finalized_at, at)
           for p in versions for start, end, at in ledgers):
        return None
    # Money taken out after the first open plan year may be the manager's answer to the figure the rule replaces.
    if any(p.payment_type in ('RUECKLAGENANTEIL', 'RUECKLAGENENTNAHME') and p.direction == 'OUT' and not p.reverses_id
           and not p.reversed_by_id and p.value_date > plans[0].period_end for p in payments):
        return None
    years = WegPaymentYearRepository(service.session, service.org_id)
    owned = await years.owner_payments(run.property_id)
    # Nothing of the days up to an annual statement booked after it.
    if any(p.value_date <= a.period_end and _later(p.booked_at, a.root_finalized_at) for a in annuals for p in owned):
        return None
    # A reserve that starts inside a plan year has neither a typed opening nor earlier payments of that year.
    if plans[0].period_start < first and (typed or any(plans[0].period_start <= p.value_date < first for p in owned)):
        return None
    # Whoever paid a Rücklagenanteil in an open or a closed year held his units through all of it (#492).
    history = await SettlementRunRepository(service.session, service.org_id).ownership_for_property(run.property_id)
    for year in (*plans, *annuals):
        payers = {p.owner_profile_id for p in owned
                  if p.payment_type == 'RUECKLAGENANTEIL' and year.period_start <= p.value_date <= year.period_end}
        if not payers <= _holding_throughout(history, year.period_start, year.period_end):
            return None

    statements = await years.statements(run.property_id, scope_id, run.management_mandate_id, engine=ENGINE_VERSION)
    known = [p for p in owned if p.value_date <= run.period_end]
    cash = {movement: amount for movement, amount in record.lam.items() if amount is not None}
    charges, due = service.record_service(), {}
    for plan in plans:
        try:
            shares = await charges.owner_plan_charge_totals(plan, plan.period_start, plan.period_end)
        except HTTPException:
            return None     # the plan cannot follow the ownership history: today's ledger never asked for its dues
        payers = {p.owner_profile_id for p in known
                  if p.payment_type == 'RUECKLAGENANTEIL' and plan.period_start <= p.value_date <= plan.period_end}
        # The planned reserve of a plan line is not dated as the Soll is (#492).
        if any(line != dated for (_, owner), (line, dated) in shares.items() if owner in payers):
            return None
        planned = planned_reserve_per_owner(await service.repo.plan_rows(plan))
        holders = await CoverageDeclarationRepository(service.session, service.org_id).unit_owners(
            SimpleNamespace(property_id=run.property_id, period_start=plan.period_start, period_end=plan.period_end))
        try:
            year = build_payment_record(
                known, plan.period_start, plan.period_end, engine=ENGINE_VERSION, statements=statements,
                plan_soll=dated_plan_soll(shares), lam=cash,
                planned={uuid.UUID(owner): amount for owner, amount in planned.items()},
                unit_owners={uuid.UUID(owner): holds for owner, holds in holders.items()})
        except (PaymentUnitUnknown, UnitOwnersUnknown, RecordRefusal):
            return None
        for entry in year.entries:
            owner = str(entry.owner_profile_id)
            due[owner] = due.get(owner, ZERO) + entry.out
    for rows in [ledger['entries'], *(_frozen(x.statement).get('entries') or [] for x in opened)]:
        for owner, amount in split_taken(rows).items():
            due[owner] = due.get(owner, ZERO) - amount
    return due
