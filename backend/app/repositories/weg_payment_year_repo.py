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
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.payment_placement import (
    BLOCKS_FROM, BY_VALUE_DATE_FROM, PLACED_FROM, Ledger, RecordRefusal, Statement, at_least, engine_version,
)
from app.engine.payment_blocks import BlockFacts, BlockInputs, PaymentUnitUnknown, UnitOwnersUnknown
from app.engine.unit_account import Block
from app.engine.payment_record import PaymentRecord, RecordEntry, build_payment_record
from app.engine.payment_refusals import refusal_detail
from app.engine.payment_transition import TYPES
from app.engine.reserve_ledger import COUNTER, KEPT, PINNED
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.weg_statement_chain import chain_root_sql, counting_sql, scope_sql, standing_sql

# The statement that closes the day before a run starts is the `Statement` of the placement (`previous_statement`).
PreviousStatement = Statement


def _by_owner(rows, key: str) -> dict[uuid.UUID, Decimal]:
    return {uuid.UUID(row["owner_profile_id"]): Decimal(row[key]) for row in rows or []}


def _block(row) -> Block:
    return Block(uuid.UUID(row["unit_id"]), date.fromisoformat(row["since"]))


def _blocks(rows) -> dict[Block, BlockFacts]:
    return {_block(row): BlockFacts(Decimal(row["plan_soll"]), Decimal(row["planned_reserve"]),
                                    Decimal(row["hausgeld_share"]), row["in_full"]) for row in rows}


def _entries(rows) -> tuple[RecordEntry, ...]:
    """The entries of a frozen `payment_record` (#1062): ids and amounts are strings; a record of m4.18.0 that froze no `out`
    (#1119) has None, which the placement reads by the split rule where the ledger of its statement agrees."""
    return tuple(RecordEntry(
        uuid.UUID(row["owner_profile_id"]), uuid.UUID(row["movement_id"]) if row["movement_id"] else None, row["type"],
        row["role"], Decimal(row["cash"]), Decimal(row["paid"]), Decimal(row["levy"]),
        Decimal(row["out"]) if row.get("out") is not None else None,
        unit_id=uuid.UUID(row["unit_id"]) if "unit_id" in row else None,
        since=date.fromisoformat(row["since"]) if "since" in row else None,
        credit=Decimal(row["credit"]) if "credit" in row else None,
        reserve=Decimal(row["reserve"]) if "reserve" in row else None,
        **(dict(credited_by=tuple(map(uuid.UUID, row.get("credited_by", ()))),
                charged_by=tuple(map(uuid.UUID, row.get("charged_by", ()))),
                closed_by=uuid.UUID(row["closed_by"]) if row.get("closed_by") else None)
           if "unit_id" in row else {})) for row in rows or [])


# The rows of a frozen reserve ledger that the parts of a record read (#1119): the planned contribution, the cash rows of the
# payments and the split correction rows. Nothing else of the ledger is loaded.
LEDGER_ROWS_SQL = (
    "(SELECT jsonb_agg(jsonb_build_object('kind', e->>'kind', 'component', e->>'component', 'date', e->>'date', "
    "'amount', e->>'amount', 'payment_id', e->>'payment_id', 'owner_profile_id', e->>'owner_profile_id', "
    "'correction', e->>'correction')) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.snapshot_payload->'reserve_ledger'->'entries') "
    "= 'array' THEN r.snapshot_payload->'reserve_ledger'->'entries' ELSE '[]'::jsonb END) e "
    "WHERE e->>'kind' IN ('PLANNED', 'CONTRIBUTION', 'LATE_CASH'))")


# Only the block reader needs the movement and block keys of correction rows.
BLOCK_LEDGER_ROWS_SQL = LEDGER_ROWS_SQL.replace(
    "'correction', e->>'correction'",
    "'unit_id', e->>'unit_id', 'since', e->>'since', 'movement_id', e->>'movement_id', "
    "'row_period_end', e->>'row_period_end', 'correction', e->>'correction'",
)


def _ledger_rows_sql(engine: str | None) -> str:
    return BLOCK_LEDGER_ROWS_SQL if at_least(engine, BLOCKS_FROM) else LEDGER_ROWS_SQL


def ledger_facts(rows, start: date, end: date, *, opening: Decimal = Decimal("0.00"), closing: Decimal = Decimal("0.00"),
                 blocked: bool = True) -> Ledger:
    """What the ledger rows of a statement of [start, end] say of the parts and of the ledger of the record: `Ledger`.

    The cash row of a payment (`CONTRIBUTION`, or the late `LATE_CASH` row of a Hausgeld payment or a share) is its reserve cash;
    a split correction row (`correction` SPLIT_RESERVE, which also marks the #917 catch-up) dated the end of the period is what
    its own period took out, one dated the end of an earlier period is a late split row of that period; the late cash rows are
    the payments the ledger listed late. Every row naming a payment counts into `cash` with its reserve effect (a `WITHDRAWAL` row
    lowers the reserve by its amount); the rows of the ledger of the record (#1120) name a movement instead: what a pinned entry
    took out (`PINNED`), a counter-entry (`COUNTER`) and a kept late row (`KEPT`). `opening` and `closing` are its balances.
    """
    lam: dict[uuid.UUID, Decimal] = {}
    planned: dict[uuid.UUID, Decimal] = {}
    split: dict[uuid.UUID, Decimal] = {}
    late: list[tuple[uuid.UUID, date, Decimal]] = []
    listed: set[uuid.UUID] = set()
    cash: dict[uuid.UUID, Decimal] = {}
    block_split, block_pinned = {}, {}
    pinned: dict[uuid.UUID, Decimal] = {}
    countered: set[tuple[uuid.UUID, date, uuid.UUID, date]] = set()
    kept: list[tuple[uuid.UUID, date, uuid.UUID, Decimal]] = []
    for row in rows or []:
        kind, component, amount = row["kind"], row.get("component"), Decimal(row["amount"])
        owner = uuid.UUID(row["owner_profile_id"]) if row.get("owner_profile_id") else None
        if kind == "PLANNED":
            if owner is not None:
                planned[owner] = planned.get(owner, Decimal("0.00")) + amount
        elif row.get("payment_id"):
            if kind == "UNASSIGNED":
                continue
            payment = uuid.UUID(row["payment_id"])
            cash[payment] = cash.get(payment, Decimal("0.00")) + (-amount if kind == "WITHDRAWAL" else amount)
            if kind == "CONTRIBUTION" or component == "CONTRIBUTION":
                lam[payment] = lam.get(payment, Decimal("0.00")) + amount
                if kind == "LATE_CASH":
                    listed.add(payment)
        elif blocked and row.get("correction") in (PINNED, COUNTER, KEPT) and owner is not None and row.get("movement_id"):
            movement, day = uuid.UUID(row["movement_id"]), date.fromisoformat(row["date"])
            if row["correction"] == PINNED:
                if row.get("unit_id"):
                    key = movement, _block(row)
                    block_pinned[key] = block_pinned.get(key, Decimal(0)) - amount
                pinned[movement] = pinned.get(movement, Decimal("0.00")) - amount
            elif row["correction"] == COUNTER:
                countered.add((owner, day, movement, date.fromisoformat(row["row_period_end"])))
            else:
                kept.append((owner, day, movement, -amount))
        elif blocked and row.get("correction") == "SPLIT_RESERVE" and row.get("since"):
            block = _block(row)
            if start <= date.fromisoformat(row["date"]) <= end:
                block_split[block] = block_split.get(block, Decimal(0)) - amount
        elif row.get("correction") == "SPLIT_RESERVE" and owner is not None:
            day = date.fromisoformat(row["date"])
            if start <= day <= end:
                split[owner] = split.get(owner, Decimal("0.00")) - amount
            elif day < start and kind == "LATE_CASH":
                late.append((owner, day, -amount))
    return Ledger(lam, planned, split, tuple(late), frozenset(listed), cash, pinned, frozenset(countered), tuple(kept),
                  opening, closing, block_split, block_pinned)


def reserve_cash_of(rows, statements, draft: dict) -> dict:
    """The reserve cash `λ` of each Hausgeld payment and Storno (#1119, #1120): the earliest row of a finalized ledger that lists
    it; else, for a Storno, the negated reserve cash of its payment; else what the draft's plan share or assignment gives (`draft`,
    None where neither does: `UNASSIGNED`)."""
    lam: dict = {}
    for statement in sorted(statements, key=lambda x: (x.finalized_at, str(x.id))):
        for payment, amount in (statement.ledger.lam if statement.ledger is not None else {}).items():
            lam.setdefault(payment, amount)
    by_id = {row.id: row for row in rows}
    for row in sorted(rows, key=lambda r: r.reverses_id is not None):
        if row.payment_type != "HAUSGELD_VORSCHUSS" or row.id in lam:
            continue
        payment = by_id.get(row.reverses_id) if row.reverses_id is not None else None
        if payment is not None and lam.get(payment.id) is not None:
            lam[row.id] = -lam[payment.id]
        else:
            lam[row.id] = draft.get(row.id)
    return lam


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

    async def owner_payments(self, property_id: uuid.UUID) -> list:
        """The booked owner payments of the property: every one a payment record can count."""
        return (await self._session.execute(text(
            "SELECT p.id, p.owner_profile_id, p.payment_type, p.direction, p.amount, p.period_year, p.period_month, "
            "p.value_date, p.status, p.booked_at, p.reversed_by_id, p.reverses_id FROM payment p "
            "WHERE p.organization_id=:org AND p.property_id=:property AND p.owner_profile_id IS NOT NULL "
            "AND p.status='booked' AND p.payment_type = ANY(:types) "
            "ORDER BY p.value_date, p.booked_at NULLS FIRST, p.id"),
            {"org": self._org_id, "property": property_id, "types": list(TYPES)})).all()

    def plan_year_record(
        self, known, plan, *, engine, statements, plan_soll, lam, planned, unit_owners,
    ) -> PaymentRecord:
        """Replay a whole plan year with only payments known through the report end and the report's reserve cash."""
        return build_payment_record(
            known, plan.period_start, plan.period_end, engine=engine, statements=statements, plan_soll=plan_soll, lam=lam,
            planned={uuid.UUID(owner): amount for owner, amount in planned.items()},
            unit_owners={uuid.UUID(owner): holds for owner, holds in unit_owners.items()})

    async def payment_record(
        self, property_id: uuid.UUID, start: date, end: date, *, previous: PreviousStatement | None,
        unit_owners: dict[str, bool], plan_soll: dict[uuid.UUID, Decimal], scope_id: uuid.UUID | None,
        mandate_id: uuid.UUID | None, run_id: uuid.UUID | None, lam: dict | None = None, planned: dict | None = None,
        refused_type: str | None = None, engine: str = "m4.19.0", blocks: BlockInputs | None = None,
        listed: frozenset[uuid.UUID] = frozenset(),
    ) -> PaymentRecord:
        """The payment record of the statement of [start, end] of a property (#1062, #1118).

        This reads the booked owner payments
        of the property once, whatever the number of owners and payments, and the finalized statements of the reserve of
        the statement once (`statements`), and the engine says which of them the statement counts and with how much cash.
        `previous` is the statement that closes the day before if it counted by the assigned month (#907), else None;
        `unit_owners` are the owners of a unit of the scope at any time (`CoverageDeclarationRepository.unit_owners`),
        `plan_soll` the dated Hausgeld Soll per owner that caps the cover of a reserve share. `scope_id` and `mandate_id`
        name the reserve, `run_id` the draft (its chain is the one its corrections belong to; None for a draft that does
        not exist yet). The paid figures, the levy figures and the roster of a statement are read from what it returns; a
        caller that has no Soll to give (the roster) passes none and reads only `payers`, which do not depend on it.
        `lam` is the reserve cash of each Hausgeld payment and Storno as the draft's plan share or assignment gives it (None: neither,
        `UNASSIGNED`) and `planned` the planned reserve contribution per owner: with the rows of the finalized ledgers they decide
        what leaves the reserve for a share (`out`, #1119), and the reserve ledger reads the same reserve cash (`PaymentRecord.lam`,
        #1120). With block inputs only assignments and earlier ledger totals fix the cash. The engine rounds the exact parts
        and returns the total in the record. The roster needs neither input. A statement that cannot be placed
        on top of an older one is refused (422) naming the older statement (`refused_type`: the run type of the refused one).
        """
        rows = await self.owner_payments(property_id)
        statements = await self.statements(property_id, scope_id, mandate_id, engine=engine)
        chain = None if run_id is None else await self._session.scalar(
            text(f"SELECT {chain_root_sql(':run', ':org')}"), {"run": run_id, "org": self._org_id})
        reserve_cash = reserve_cash_of(rows, statements, lam or {})
        try:
            record = build_payment_record(
                rows, start, end, engine=engine, blocks=blocks, statements=statements, chain=chain, previous=previous, plan_soll=plan_soll,
                unit_owners={uuid.UUID(owner): holds for owner, holds in unit_owners.items()},
                lam={m: amount for m, amount in reserve_cash.items() if amount is not None}, planned=planned or {}, listed=listed)
            return record if blocks is not None and at_least(engine, BLOCKS_FROM) else replace(record, lam=reserve_cash)
        except PaymentUnitUnknown as error:
            payment = next((p for p in rows if p.id == error.payment_id), None)
            name = await self._session.scalar(text(
                "SELECT COALESCE(NULLIF(p.company_name,''), NULLIF(trim(concat_ws(' ',p.first_name,p.last_name)),'')) "
                "FROM owner_profile o JOIN person p ON p.organization_id=o.organization_id AND p.id=o.person_id "
                "WHERE o.organization_id=:org AND o.id=:owner"), {"org": self._org_id, "owner": payment.owner_profile_id if payment else error.owner_id})
            if payment is None:
                raise HTTPException(422, {"code": "weg_payment_unit_unknown", "message":
                    f"Der Rundungsbetrag von {name or 'unbekannt'} lässt sich keiner Einheit dieser Abrechnung zuordnen. "
                    "Bitte prüfen Sie die Eigentümerhistorie der Einheiten dieses Abrechnungskreises."}) from None
            amount = format(payment.amount, ",.2f").translate(str.maketrans(",.", ".,"))
            raise HTTPException(422, {"code": "weg_payment_unit_unknown", "message":
                f"Die Zahlung vom {payment.value_date:%d.%m.%Y} über {amount} € von {name or 'unbekannt'} lässt sich keiner "
                "Einheit dieser Abrechnung zuordnen. Bitte stornieren Sie die Zahlung und buchen Sie sie mit ihrer Einheit neu."}) from None
        except UnitOwnersUnknown as error:
            number = await self._session.scalar(text(
                "SELECT number FROM unit WHERE organization_id=:org AND id=:unit"),
                {"org": self._org_id, "unit": error.unit_id})
            raise HTTPException(422, {"code": "weg_unit_owners_unknown", "message":
                f"Für Einheit {number} sind die Eigentümer am {error.day:%d.%m.%Y} nicht bekannt."}) from None
        except RecordRefusal as refusal:
            draft = await ReserveLedgerRepository(self._session, self._org_id).correction_draft_id(refusal.statement.id)
            raise HTTPException(422, refusal_detail(refusal, draft, refused_type)) from None

    async def takeback_facts(
        self, stornos: Iterable[uuid.UUID], runs: Iterable[uuid.UUID],
    ) -> tuple[dict[str, tuple[date, datetime]], dict[str, tuple[date, date]]]:
        """What the lines of the credits a Storno took back read besides the frozen record (#1121): per Storno the value date of the
        payment it reverses and its own booking time, per finalized statement its period, both by id as text. A row that the
        session cannot read is missing; nothing here is derived."""
        storno_ids = list(stornos)
        reversed_payments = {} if not storno_ids else {str(row.id): (row.value_date, row.booked_at) for row in (await self._session.execute(text(
            "SELECT q.id, p.value_date, q.booked_at FROM payment q "
            "JOIN payment p ON p.organization_id=q.organization_id AND p.id=q.reverses_id "
            "WHERE q.organization_id=:org AND q.id = ANY(CAST(:ids AS uuid[]))"),
            {"org": self._org_id, "ids": storno_ids})).all()}
        return reversed_payments, await self._periods(runs)

    async def late_booking_facts(
        self, payments: Iterable[uuid.UUID], runs: Iterable[uuid.UUID],
    ) -> tuple[dict[str, date], dict[str, tuple[date, date]]]:
        """What the lines of the payments booked after their year was closed read besides the frozen record (#1122): per payment its
        value date, per finalized statement its period, both by id as text. A row that the session cannot read is missing; nothing
        here is derived."""
        payment_ids = list(payments)
        value_dates = {} if not payment_ids else {str(row.id): row.value_date for row in (await self._session.execute(text(
            "SELECT p.id, p.value_date FROM payment p "
            "WHERE p.organization_id=:org AND p.id = ANY(CAST(:ids AS uuid[]))"),
            {"org": self._org_id, "ids": payment_ids})).all()}
        return value_dates, await self._periods(runs)

    async def _periods(self, runs: Iterable[uuid.UUID]) -> dict[str, tuple[date, date]]:
        """The period of each finalized WEG statement among `runs`, by id as text; the ones the session cannot read are missing."""
        run_ids = list(runs)
        return {} if not run_ids else {str(row.id): (row.period_start, row.period_end) for row in (await self._session.execute(text(
            "SELECT r.id, r.period_start, r.period_end FROM settlement_run r "
            "WHERE r.organization_id=:org AND r.run_type='WEG_JAHRESABRECHNUNG' AND r.status='finalized' "
            "AND r.id = ANY(CAST(:ids AS uuid[]))"),
            {"org": self._org_id, "ids": run_ids})).all()}

    async def frozen_block_owners(self, property_id, scope_id, mandate_id, blocks) -> dict[Block, tuple[uuid.UUID, ...]]:
        """Earliest finalized decision for a stretch removed by a history correction."""
        rows = await self._statement_rows(property_id, scope_id, mandate_id, owners=True)
        found = {}
        for row in sorted(rows, key=lambda r: (r.finalized_at, r.id)):
            if not at_least(row.engine_version, BLOCKS_FROM):
                continue
            if not isinstance(row.groups, list):
                raise RuntimeError("Block statement without result.blocks")
            for group in row.groups:
                block = _block(group)
                if block in blocks:
                    found.setdefault(block, tuple(sorted(uuid.UUID(o) for o in group["owner_profile_ids"])))
        return found

    async def _statement_rows(self, property_id, scope_id, mandate_id, *, engine="m4.19.0", owners=False):
        """Every finalized WEG statement of the reserve of a statement, each member of each chain (#1118).

        The reserve is the statements of the accounting scope and, for a whole-property WEG scope, those of the other
        whole-property WEG scopes of the same mandate (`ReserveLedgerService._history`); of two chains of one period the
        one whose root was finalized first counts (`weg_statement_chain.counting_sql`). Read like the history of the ledger
        (`ReserveLedgerRepository.finalized`) under the guard that the actor may read all of it, and not limited to the
        periods before the statement: a later statement holds what it counted too. For a scope that is not a whole-property
        WEG scope the reserve is that scope alone: only its own statements are read, and no guard is asked, so that a user
        who may read only his scope is not locked out of a draft of it by a later statement of a scope he cannot see.
        """
        previous_scope = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        try:
            current = None if scope_id is None else (await self._session.execute(text(
                "SELECT whole_property, scope_type FROM accounting_scope WHERE organization_id=:org AND id=:id"),
                {"org": self._org_id, "id": scope_id})).first()
            whole = current is not None and current.whole_property and current.scope_type == "WEG"
            own = current is not None and not whole
            if not own:
                await self._session.execute(text("SELECT reserve_history_access(:org,:property,:end)"),
                                            {"org": self._org_id, "property": property_id, "end": date.max})
            ledger_sql = _ledger_rows_sql(engine)
            details = ("r.snapshot_payload->'result'->'blocks' AS groups, " if owners else
                "CAST(jsonb_build_object('payment_record', r.snapshot_payload->'inputs'->'payment_record', "
                "'payment_record_blocks', r.snapshot_payload->'inputs'->'payment_record_blocks', "
                "'paid_advances', r.snapshot_payload->'inputs'->'paid_advances', "
                "'plan_advances', r.snapshot_payload->'inputs'->'plan_advances', "
                "'levy_paid', r.snapshot_payload->'inputs'->'levy_paid', "
                "'payment_transition', r.snapshot_payload->'inputs'->'payment_transition') AS text) AS inputs, "
                f"CAST({ledger_sql} AS text) AS ledger_rows, "
            )
            found = (await self._session.execute(text(
                "SELECT r.id, r.period_start, r.period_end, r.finalized_at, r.snapshot_payload->>'engine_version' AS engine_version, "
                f"{details}"
                f"{chain_root_sql('r.id', 'r.organization_id')} AS chain, {scope_sql('r')} AS scope_id, "
                "(SELECT a.whole_property FROM accounting_scope a WHERE a.organization_id=r.organization_id AND a.id="
                f"{scope_sql('r')}) AS whole_property, "
                "(SELECT a.scope_type FROM accounting_scope a WHERE a.organization_id=r.organization_id AND a.id="
                f"{scope_sql('r')}) AS scope_type, r.management_mandate_id "
                "FROM settlement_run r "
                "WHERE r.organization_id=:org AND r.property_id=:property AND r.status='finalized' "
                "AND r.run_type='WEG_JAHRESABRECHNUNG' " + (f"AND {scope_sql('r')} = :scope " if own else "")
                + "ORDER BY r.period_start, r.finalized_at, r.id"),
                {"org": self._org_id, "property": property_id, **({"scope": scope_id} if own else {})})).all()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "42501":
                raise HTTPException(404, {"code": "RESERVE_NOT_FOUND", "message": "Rücklagenabrechnung nicht gefunden."}) from None
            raise
        await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {"scope": previous_scope or ""})

        def compatible(row) -> bool:
            if row.scope_id == scope_id:
                return True
            return (whole and row.scope_id is not None and row.whole_property and row.scope_type == "WEG"
                    and row.management_mandate_id == mandate_id)

        rows = [row for row in found if compatible(row)]
        finalized_at = {row.id: row.finalized_at for row in found}
        roots: dict[tuple[date, date], tuple] = {}
        for row in rows:
            first = (finalized_at.get(row.chain, row.finalized_at), str(row.chain))
            period = (row.period_start, row.period_end)
            if period not in roots or first < roots[period][0]:
                roots[period] = (first, row.chain)
        return [r for r in rows if roots[(r.period_start, r.period_end)][1] == r.chain]

    async def statements(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, mandate_id: uuid.UUID | None, *, engine: str = "m4.19.0",
    ) -> list[Statement]:
        rows = await self._statement_rows(property_id, scope_id, mandate_id, engine=engine)
        statements = []
        for row in rows:
            inputs = json.loads(row.inputs) if row.inputs else {}
            transition = (inputs.get("payment_transition") or {}).get("previous_period")
            version = engine_version(row.engine_version) or (0, 0, 0)
            record = inputs.get("payment_record")
            # What an engine that counted by value date froze is read by its rule, which needs who held a unit (#917); so is a
            # record of m4.18.0 that froze no `out` (#1119).
            owners = await self._unit_owners(property_id, row.period_start, row.period_end) if (
                BY_VALUE_DATE_FROM <= version < PLACED_FROM
                and (record is None or any(entry.get("out") is None for entry in record))) else None
            statement = Statement(
                row.period_start, row.period_end, row.finalized_at, row.engine_version,
                paid=_by_owner(inputs["paid_advances"], "paid_total") if inputs.get("paid_advances") is not None else None,
                plan_soll=_by_owner(inputs.get("plan_advances"), "plan_advance_total"),
                levy_paid=_by_owner(inputs.get("levy_paid"), "paid_total"), id=row.id, chain=row.chain,
                blocks=_blocks(inputs["payment_record_blocks"]) if inputs.get("payment_record_blocks") is not None else None,
                entries=_entries(record) if record is not None else None,
                transition=(date.fromisoformat(transition["start"]), date.fromisoformat(transition["end"])) if transition else None,
                unit_owners=owners,
                ledger=ledger_facts(json.loads(row.ledger_rows) if row.ledger_rows else None, row.period_start, row.period_end,
                                    blocked=at_least(row.engine_version, BLOCKS_FROM)))
            statements.append(statement)
        return statements

    async def _unit_owners(self, property_id: uuid.UUID, start: date, end: date) -> dict[uuid.UUID, bool]:
        """What `CoverageDeclarationRepository.unit_owners` says of the period of an older statement."""
        from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository

        owners = await CoverageDeclarationRepository(self._session, self._org_id).unit_owners(
            SimpleNamespace(property_id=property_id, period_start=start, period_end=end))
        return {uuid.UUID(owner): holds for owner, holds in owners.items()}
