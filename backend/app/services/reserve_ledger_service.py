"""Reserve funding is cash; budgets and administrator adjustments stay explicit."""
import uuid
from dataclasses import replace
from types import SimpleNamespace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.rbac import ScopeCapability
from app.engine.fristen import owner_installment_due_date
from app.engine.payment_blocks import Planned
from app.engine.payment_placement import BLOCKS_FROM, PLACED_FROM, RecordRefusal, at_least, engine_version
from app.engine.payment_refusals import refusal_detail
from app.engine.reserve_ledger import (
    SPLIT_RESERVE, Booked, chain_listed, money, planned_reserve_per_owner,
    hausgeld_paid_month, record_ledger, reserve_totals, standing_opening, unit_reserve_part, without_plan_years,
)
from app.models.audit_event import AuditEvent
from app.models.reserve_ledger_entry import ReserveLedgerEntry
from app.repositories.audit_repo import AuditRepository
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.settlement_repo import SettlementLineRepository, SettlementRunRepository
from app.services.financial_scope_service import FinancialScopeService

ZERO = Decimal('0.00')
# Structured marker of split-payer correction rows; readers never match the display text (`app.engine.reserve_ledger`).
SPLIT_RESERVE_CORRECTION = SPLIT_RESERVE
OPENING_IMPORT_ONLY = {'code': 'RESERVE_OPENING_IMPORT_ONLY', 'message': 'Ein Import des Anfangsbestands ist nur im ersten Rücklagenjahr vor der Finalisierung zulässig und nur, wenn kein anderer, abweichender Rücklagenzeitraum besteht.'}
OPENING_IMPORT_EXISTS = {'code': 'RESERVE_OPENING_IMPORT_EXISTS', 'message': 'Nach dem Import eines Anfangsbestands können Sie keinen früheren oder abweichenden, überlappenden Abrechnungszeitraum anlegen.'}
DERIVED_TOTAL_READ_ONLY = {'code': 'RESERVE_DERIVED_TOTAL_READ_ONLY', 'message': 'Zuführungen und Entnahmen werden aus Buchungen abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch.'}
CONTRIBUTION_EXCEEDS_BOOKED = {'code': 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED', 'message': 'Die Zuführungskorrektur darf den Rücklagenanteil des gebuchten Hausgelds der Einheit nicht überschreiten.'}
CORRECTION_ALREADY_ZERO = {'code': 'RESERVE_AMOUNT_INVALID', 'message': 'Diese Korrektur ist bereits vollständig aufgehoben. Es ist kein Restbetrag mehr vorhanden.'}
CORRECTION_AMOUNT_INVALID = {'code': 'RESERVE_AMOUNT_INVALID', 'message': 'Bitte geben Sie einen anderen, nicht negativen Korrekturbetrag ein.'}
CORRECTION_NOT_YOURS = {'code': 'RESERVE_PERIOD_FINALIZED',
    'message': 'Diese Korrektur gehört zu einer finalisierten Abrechnung und kann hier nicht zurückgenommen werden.'}
PAYMENT_LINK_STAYS = {'code': 'RESERVE_INPUT_INVALID', 'message': 'Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden.'}
CORRECTION_KIND_INVALID = {'code': 'RESERVE_INPUT_INVALID', 'message': 'Sie können nur eine Zuführungskorrektur mit Einheitenbezug ändern oder löschen.'}
# The labels of the two buttons the Rücklagenbuch shows on a correction of a draft (`ReserveLedgerPanel.tsx`): an Entnahmekorrektur and a
# Sonstige Korrektur are taken back, a Zuführungskorrektur is changed or deleted. The sentence of a correction draft that cannot be deleted
# names them (#1178); `tests/test_correction_draft_ledger_message.py` pins the words here, in that sentence and in the panel.
TAKE_BACK_LABEL = 'Korrektur zurücknehmen'
REDUCE_LABEL = 'Korrektur ändern / löschen'


def _planned_for_blocks(rows, blocks, plan, federal_state):
    """Keep the plan's instalments in this statement's months and scope.

    The planned cell's display date may precede the Hausgeld due date. Even a
    cell of a zero-Soll unit belongs with the owners on that same due date.
    """
    planned = []
    for row in rows:
        unit, day = uuid.UUID(row['unit_id']), date.fromisoformat(row['date'])
        month = day.year, day.month
        if unit not in blocks.scope_units or not (blocks.start.year, blocks.start.month) <= month <= (blocks.end.year, blocks.end.month):
            continue
        due = owner_installment_due_date(*month, plan.monthly_due_day, plan_start=plan.period_start,
                                         plan_end=plan.period_end, federal_state=federal_state)
        planned.append(Planned(unit, day, Decimal(row['amount']), due))
    return tuple(planned)


class CorrectionEntries(NamedTuple):
    """What the Rücklagenbuch offers on the entries a correction draft holds of its own, and what it keeps (#1178).

    `labels`: the buttons offered on at least one entry, `TAKE_BACK_LABEL` first. `payment_link`: an entry links a booked payment, which
    no button takes back (`PAYMENT_LINK_STAYS`).
    """

    labels: tuple[str, ...]
    payment_link: bool


def frozen_ledger(statement):
    """What the frozen reserve ledger of a finalized statement booked (`ledger_facts`, with its balances); a statement of before
    the reserve ledger (v0.1.x) lists nothing and has the balances of its reserve development. The whole-plan-year rows of an
    asset report are left out (`without_plan_years`): a history is made of what the periods booked (#466)."""
    from app.repositories.weg_payment_year_repo import ledger_facts

    payload = statement.snapshot_payload or {}
    ledger = payload.get('reserve_ledger')
    if ledger is not None:
        ledger = without_plan_years(ledger)
    source = ledger if ledger is not None else (payload.get('result') or {}).get('reserve_development') or {}
    return ledger_facts((ledger or {}).get('entries') or [], statement.period_start, statement.period_end,
                        opening=Decimal(source.get('opening_balance', '0.00')), closing=Decimal(source.get('closing_balance', '0.00')))


def _typed_opening(statement) -> bool:
    """Whether the manager typed in the opening of the finalized `statement`: one of before the reserve ledger (v0.1.x,
    `reserve_opening_balance`), told by its payload (no `reserve_ledger`, as `frozen_ledger` reads it). A statement with a ledger
    opened at the closing of the year before, or typed it in its first year only (`RESERVE_OPENING_IMPORT_ONLY`, migration 0149)."""
    return (statement.snapshot_payload or {}).get('reserve_ledger') is None


def _placed(statement) -> bool:
    return (engine_version(statement.engine_version or (statement.snapshot_payload or {}).get('engine_version'))
            or (0, 0, 0)) >= PLACED_FROM


def _euro(amount):
    return format(max(ZERO, amount), ',.2f').translate(str.maketrans({',': '.', '.': ','})) + ' €'


def _adjustment_exceeds_withdrawals(allowed):
    return {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS',
            'message': f'Sie können die Entnahmen dieses Kostenbelegs noch um höchstens {_euro(allowed)} vermindern.'}


def _raise_reserve_opening_error(exc: DBAPIError):
    code = getattr(exc.orig, 'sqlstate', None)
    constraint = getattr(getattr(exc.orig, '__cause__', None), 'constraint_name', None)
    if (code, constraint) == ('23514', 'reserve_opening_import_only'):
        raise HTTPException(422, OPENING_IMPORT_ONLY) from None
    if (code, constraint) == ('23514', 'reserve_opening_import_exists'):
        raise HTTPException(422, OPENING_IMPORT_EXISTS) from None
    if (code, constraint) == ('23514', 'reserve_period_finalized'):
        raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'}) from None


class SourceCorrectionDraft(NamedTuple):
    """The statement a reserve is taken from, and the draft that corrects it (issues #1117 and #1139).

    `copied` tells the two ways apart: the statement of the same period whose ledger an asset report copies, or the year before
    whose closing balance the reserve starts with.
    """

    statement: Any
    draft_id: uuid.UUID
    copied: bool


class ReserveLedgerService:
    def __init__(self, session, org_id, user_id):
        self.session, self.org_id, self.user_id = session, org_id, user_id
        self._payments = None
        self.repo = ReserveLedgerRepository(session, org_id)
        self.scope = FinancialScopeService(session, org_id, user_id)

    async def subject(self, run_id, write=False, *, require_draft=True):
        await self.scope.lock_inputs()
        run = await SettlementRunRepository(self.session, self.org_id).get_by_id(run_id)
        if run is None or run.run_type not in ('WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'):
            raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
        await self.scope.enter(run, capability=ScopeCapability.PREPARE if write else ScopeCapability.READ,
                               computation=run.status == 'draft')
        if not await self.repo.require_sources(run):
            raise HTTPException(404, {'code': 'RESERVE_SOURCES_NOT_FOUND', 'message': 'Rücklagenquellen nicht zugänglich.'})
        if write and require_draft and run.status != 'draft':
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
        return run

    async def require_period_creation(self, run, scope_id):
        if await self.repo.has_later_opening_import(run, scope_id):
            raise HTTPException(422, OPENING_IMPORT_EXISTS)

    @staticmethod
    def _require_one_statement_per_period(compatible):
        """Two standing WEG statements of one period cannot both be in the history of a reserve (#1067).

        Of two chains of one period in one accounting scope the reader (`ReserveLedgerRepository.finalized`) leaves
        only the counting chain, so what is left of one period comes from two whole-property WEG scopes of one mandate.
        Neither statement can be corrected away, so no history can be computed on top of them. `compatible` is
        ordered newest period first; the refusal names the newest.
        """
        seen = set()
        for statement, _ in compatible:
            if statement.run_type != 'WEG_JAHRESABRECHNUNG':
                continue
            period = (statement.period_start, statement.period_end)
            if period in seen:
                raise HTTPException(409, {
                    'code': 'RESERVE_PERIOD_CONFLICT',
                    'previous_period_start': statement.period_start.isoformat(),
                    'previous_period_end': statement.period_end.isoformat(),
                    'message': (f'Für den Zeitraum {statement.period_start:%d.%m.%Y} bis {statement.period_end:%d.%m.%Y} gibt es '
                                'finalisierte WEG-Abrechnungen zweier Abrechnungskreise dieses Objekts. '
                                'Die Rücklagenentwicklung lässt sich darauf nicht berechnen.')})
            seen.add(period)

    async def _history(self, run):
        """What the reserve of the draft `run` is made of: the standing statements of its property, those of its own reserve
        (`compatible`, newest period first) and the accounting scope it computes in."""
        current_scope = await self.repo.current_scope(run)
        current_id = current_scope.id if current_scope else None
        # A whole-property reserve reads its later statements too (what they list is not listed again, #1120), as the payment
        # record reads them: the actor must be able to read all of it; a scope of its own reads its own statements only.
        whole = current_scope is not None and current_scope.whole_property and current_scope.scope_type == 'WEG'
        try:
            finalized = await self.repo.finalized(run, date.max if whole else None)
        except DBAPIError as exc:
            if getattr(exc.orig, 'sqlstate', None) == '42501':
                raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'}) from None
            raise
        if not whole:
            finalized = [(r, sphere) for r, sphere in finalized if r.period_end <= run.period_end
                         or (sphere.id if sphere else None) == current_id]
        compatible = [(r, sphere) for r, sphere in finalized if (sphere.id if sphere else None) == current_id or (
            sphere is not None and current_scope is not None and sphere.whole_property and current_scope.whole_property
            and sphere.scope_type == current_scope.scope_type == 'WEG' and r.management_mandate_id == run.management_mandate_id)]
        self._require_one_statement_per_period(compatible)
        return finalized, compatible, current_id

    @staticmethod
    def _opening_source(run, finalized, compatible, current_id):
        """Where the reserve of the draft `run` starts: `(copied, prior)`, the one definition of it (issue #1117).

        Only an asset report copies a ledger, the one of the standing WEG statement of its period: a WEG statement, root or
        correction, computes its own, so that a correction books what its own figures give (#1067), and then no year before is
        read (`prior` is None). Otherwise the opening balance is the closing balance of `prior`, the newest statement of the
        reserve (`compatible`) that ends before the run starts; the ledger refuses it when it does not end the day before
        (`RESERVE_PERIOD_GAP`).
        """
        same = [r for r, sphere in finalized if run.run_type == 'VERMOEGENSBERICHT' and r.run_type == 'WEG_JAHRESABRECHNUNG'
                and (sphere.id if sphere else None) == current_id
                and r.period_start == run.period_start and r.period_end == run.period_end]
        if same:
            return same[0], None
        return None, next((r for r, sphere in compatible if r.period_end < run.period_start), None)

    @staticmethod
    def _follows(prior, run):
        return prior.period_end == run.period_start - timedelta(days=1)

    async def source_correction_draft(self, run):
        """The statement the reserve of the draft `run` is taken from, when it has a correction draft; None when it has none.

        One function for both ways a reserve is taken from a statement (`_opening_source`): the standing statement of the same
        period whose ledger an asset report copies (#1139), and the year before whose closing balance the reserve starts with
        (#1117). Finalizing `run` is refused while there is one. No statement ends the day before the run starts: the ledger
        answers the gap, so no draft is asked.
        """
        finalized, compatible, current_id = await self._history(run)
        copied, prior = self._opening_source(run, finalized, compatible, current_id)
        source = prior if copied is None else copied
        if source is None or (copied is None and not self._follows(prior, run)):
            return None
        draft_id = await self.repo.correction_draft_id(source.id)
        return SourceCorrectionDraft(source, draft_id, copied is not None) if draft_id else None

    async def read(self, run):
        return (await self.read_with_record(run))[0]

    async def read_with_record(self, run):
        """(the reserve ledger of `run`, the payment record it was computed from; None for a frozen or copied ledger).

        A finalized statement shows what it froze. An asset report copies the standing WEG statement of its period. Every other
        draft computes its ledger from its payment record (#1120, engine m4.19.0, `app.engine.reserve_ledger.record_ledger`): the
        movements the record counts and those its own chain listed before, the withdrawals it is responsible for, what leaves the
        reserve for the shares, the counter-entries of older late rows, and an opening that is the sum of the standing statements
        before it. What other standing statements of the reserve list is never listed again; an older history that lists a payment
        twice or not at all, or whose years do not meet, refuses naming the year to correct first (R2, R3). An asset report
        with a plain history then measures the Rücklagenanteile against its whole plan years (#466, `plan_year_ledger`).
        """
        if run.status == 'finalized':
            ledger = (run.snapshot_payload or {}).get('reserve_ledger')
            if ledger is not None:
                return {**ledger, 'frozen': True}, None
            # Existing immutable snapshots are never rewritten or re-derived.
            dev = (run.snapshot_payload or {}).get('result', {}).get('reserve_development')
            if dev is None:
                raise HTTPException(409, {'code': 'RESERVE_HISTORY_UNAVAILABLE', 'message': 'Dieser historische Snapshot enthält keine Rücklagenentwicklung.'})
            return {**dev, 'overrides_total': '0.00', 'planned_contributions_total': None,
                    'overdrawn': Decimal(dev['closing_balance']) < 0, 'entries': [],
                    'booking_basis': 'LEGACY_SNAPSHOT', 'frozen': True, 'opening_source_run_id': None}, None
        finalized, compatible, current_id = await self._history(run)
        copied, prior = self._opening_source(run, finalized, compatible, current_id)
        if copied is not None:
            return await self.read(copied), None
        if prior and not self._follows(prior, run):
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_GAP', 'message': 'Bitte schließen Sie die Lücke zum letzten finalisierten Rücklagenzeitraum.'})
        plans = await self.repo.plans(run)
        if run.economic_plan_id:
            plans = [p for p in plans if p.id == run.economic_plan_id]
        if len(plans) > 1 or run.economic_plan_id and not plans:
            raise HTTPException(422, {'code': 'RESERVE_PLAN_REQUIRED', 'message': 'Genau ein aktueller, finalisierter Wirtschaftsplan für diesen Zeitraum ist erforderlich.'})
        plan = plans[0] if plans else None
        rows = await self.repo.plan_rows(plan) if plan else []
        history = [r for r, _ in compatible if r.period_end < run.period_start]
        start = min((r.period_start for r in history), default=run.period_start)
        entries = await self.repo.entries(run)
        funding = {entry.payment_id: entry for entry in entries if entry.component == 'FUNDING'}
        assignments = {entry.payment_id: entry for entry in entries if entry.component == 'CONTRIBUTION' and entry.payment_id}
        payments = await self.repo.payments(run, start)
        payment_by_id = {p.id: p for p in payments}
        members = await self._own_members(run)
        record = await self._record(run, current_id, plan, rows, payments, assignments, history,
                                    listed=chain_listed(members))
        others = await self._booked(run, compatible)
        try:
            booked, opening, opening_corrections = record_ledger(
                start=run.period_start, end=run.period_end, entries=record.entries, pinned=record.pinned,
                in_full=record.in_full, counters=record.counters, kept=record.kept, holders=record.holders, lam=record.lam,
                movements=payments, others=others, members=members, counted=record.counted)
        except RecordRefusal as refusal:
            draft = await self.repo.correction_draft_id(refusal.statement.id)
            raise HTTPException(422, refusal_detail(refusal, draft, run.run_type)) from None
        contributions, withdrawals, overrides, late_cash = ZERO, ZERO, ZERO, ZERO
        listed = {row['payment_id'] for row in booked if row.get('payment_id')}
        unlinked = []
        for row in booked:
            payment = payment_by_id.get(uuid.UUID(row['payment_id'])) if row.get('payment_id') else None
            amount = Decimal(row['amount'])
            if row['kind'] == 'UNASSIGNED':
                unlinked.append(row['payment_id'])
                row['bank_account_id'] = str(payment.bank_account_id)
            elif row['kind'] == 'WITHDRAWAL':
                withdrawals += amount
            elif row['kind'] == 'LATE_CASH':
                late_cash += amount
            else:
                contributions += amount
            if payment is None or row['kind'] == 'UNASSIGNED':
                rows.append(row)
                continue
            if payment.payment_type == 'RUECKLAGENENTNAHME':
                link = funding.get(payment.reverses_id or payment.id)
                cost_id = link.cost_entry_id if link else payment.reserve_cost_entry_id
                register_id = link.register_entry_id if link else payment.reserve_register_entry_id
                backed = bool(cost_id and register_id)
                row.update({'cost_entry_id': str(cost_id) if cost_id else None,
                            'register_entry_id': str(register_id) if register_id else None,
                            'reason': (link.reason if link else payment.note) if backed else 'Kostenbeleg und Beschluss noch nicht verknüpft'})
                if not backed and not ({str(payment.reversed_by_id), str(payment.reverses_id)} & listed):
                    unlinked.append(row['payment_id'])
            else:
                row['bank_account_id'] = str(payment.bank_account_id)
                assignment = assignments.get(payment.id) or assignments.get(payment.reverses_id)
                if payment.payment_type == 'HAUSGELD_VORSCHUSS' and assignment:
                    row.update({'reason': assignment.reason, 'id': str(assignment.id)})
            rows.append(row)
        reversed_amounts = {}
        for entry in entries:
            if entry.reverses_entry_id:
                reversed_amounts[entry.reverses_entry_id] = reversed_amounts.get(entry.reverses_entry_id, ZERO) + entry.amount
        for entry in entries:
            if entry.payment_id or not run.period_start <= entry.entry_date <= run.period_end:
                continue
            if entry.component == 'OPENING':
                opening += entry.amount
            elif entry.component == 'CONTRIBUTION':
                contributions += entry.amount
            elif entry.component == 'WITHDRAWAL':
                withdrawals += entry.amount
            else:
                overrides += entry.amount
            rows.append({'kind': 'OVERRIDE', 'component': entry.component, 'date': str(entry.entry_date),
                         'amount': format(entry.amount, '.2f'), 'reason': entry.reason, 'id': str(entry.id),
                         **({'reverses_entry_id': str(entry.reverses_entry_id)} if entry.reverses_entry_id else {}),
                         **({'current_amount': format(entry.amount + reversed_amounts.get(entry.id, ZERO), '.2f')}
                            if entry.component == 'CONTRIBUTION' and entry.unit_id and not entry.reverses_entry_id else {}),
                         **({'unit_id': str(entry.unit_id)} if entry.unit_id else {}),
                         **({'cost_entry_id': str(entry.cost_entry_id), 'register_entry_id': str(entry.register_entry_id)} if entry.cost_entry_id else {})})
        created_at = {str(source.id): source.created_at.isoformat() for source in [*entries, *payments]
                      if getattr(source, 'created_at', None) is not None}
        ledger = {**reserve_totals(opening, contributions, withdrawals, overrides, late_cash),
                  'opening_corrections': format(opening_corrections, '.2f'),
                  'planned_contributions_total': format(money(plan.reserve_contribution_total), '.2f') if plan else None,
                  'economic_plan_id': str(plan.id) if plan else None, 'economic_plan_sha256': plan.snapshot_sha256 if plan else None,
                  'booking_basis': 'CASH', 'frozen': False,
                  'unlinked_payment_ids': unlinked,
                  'opening_source_run_id': str(prior.id) if prior else None,
                  'entries': sorted(rows, key=lambda row: (row['date'], created_at.get(row.get('id') or row.get('payment_id'), ''),
                      row.get('id') or row.get('payment_id', ''), row['kind'], row.get('unit_id', ''), row.get('since', ''), row.get('owner_profile_id', ''),
                      row.get('movement_id', '')))}
        from app.services.reserve_plan_year import plan_year_ledger

        return await plan_year_ledger(self, run, ledger, record, others, entries, payments, current_id), record

    async def _draft_lam(self, run, plan, payments, assignments, history, blocks=None):
        """The reserve cash of each Hausgeld payment and Storno as the draft gives it: its reserve assignment (the Storno the
        negated one of its payment), else its plan share (the plan of the period that froze its value date), else None
        (`UNASSIGNED`). What a finalized ledger listed first wins over it (`weg_payment_year_repo.reserve_cash_of`).

        The database is asked per plan, never per payment: the plans of the dates of a draft without a plan of its own in one
        statement, then for each plan the cells once. For the owner record return pooled shares (`hausgeld_shares`).
        For a block record return assignments and the inputs with exact, unrounded per-unit shares."""
        hausgeld = [p for p in payments if p.payment_type == 'HAUSGELD_VORSCHUSS']
        owner_units = await self.repo.owner_units(hausgeld) if blocks is None else {}
        cash_plans = await self.repo.cash_plans(run, min((p.value_date for p in hausgeld), default=run.period_start)) if any(
            p.value_date < run.period_start for p in hausgeld) else []
        lam, pending = {}, []
        for payment in hausgeld:
            signed = payment.amount if payment.direction == 'IN' else -payment.amount
            assignment = assignments.get(payment.id) or assignments.get(payment.reverses_id)
            if assignment:
                lam[payment.id] = assignment.amount if assignment.payment_id == payment.id else -assignment.amount
                if blocks is None:
                    continue
            cash_plan = plan
            if payment.value_date < run.period_start:
                source_id = next(((r.snapshot_payload or {}).get('reserve_ledger', {}).get('economic_plan_id')
                    for r in history if r.period_start <= payment.value_date <= r.period_end
                    and (r.snapshot_payload or {}).get('reserve_ledger', {}).get('economic_plan_id')), None)
                cash_plan = next((p for p in cash_plans if str(p.id) == source_id), None) if source_id else next(
                    (p for p in cash_plans if p.period_start <= payment.value_date <= p.period_end), None)
                if source_id and cash_plan is None:
                    raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
            pending.append((payment, signed, cash_plan))
        # An in-period payment of a draft without a plan of its own pays by the plan of its value date.
        days = {p.value_date for p, _, _ in pending if plan is None and p.value_date >= run.period_start}
        dated = await self.repo.cash_plans_on(run, days) if days else {}
        by_plan = {}
        for payment, signed, cash_plan in pending:
            if plan is None and payment.value_date >= run.period_start:
                cash_plan = dated.get(payment.value_date)
            if cash_plan is None:
                lam.setdefault(payment.id, None)
            else:
                by_plan.setdefault(cash_plan.id, (cash_plan, []))[1].append((payment, signed, owner_units.get(payment.id, set())))
        if blocks is None:
            for cash_plan, items in by_plan.values():
                lam.update(await self.repo.hausgeld_shares(cash_plan, items))
            return {payment.id: lam[payment.id] for payment in hausgeld}

        # Only an assignment or frozen ledger fixes the total. The engine rounds exact unit parts once.
        exact = {}
        for cash_plan, items in by_plan.values():
            cells = await self.repo.plan_cells(cash_plan)
            owners = cash_plan.snapshot_payload['result']['owners']
            for payment, _, _ in items:
                amounts = {}
                for part in blocks.parts.get(payment.id, ()):
                    amounts[part.unit_id] = amounts.get(part.unit_id, ZERO) + part.amount
                for unit, cash in amounts.items():
                    exact[payment.id, unit] = unit_reserve_part(
                        cash, str(payment.owner_profile_id), str(unit), cells, owners, cash_plan.period_start,
                        cash_plan.period_end, *hausgeld_paid_month(payment.period_year, payment.period_month, payment.value_date))
        return lam, replace(blocks, reserve_parts=exact)

    def record_service(self):
        """Share plan and block reads only for this request's block ledger."""
        from app.services.payment_service import PaymentService
        from app.services.weg_settlement_service import ENGINE_VERSION

        if not at_least(ENGINE_VERSION, BLOCKS_FROM):
            return PaymentService(self.session, self.org_id, self.user_id)
        if self._payments is None:
            self._payments = PaymentService(self.session, self.org_id, self.user_id)
        return self._payments

    async def record_amounts(self, service, run, scope_id, plan, *, rows=None, payments=None, assignments=None, history=None):
        """Use the same block facts for a ledger and a standalone read of the statement's payments."""
        sphere = SimpleNamespace(id=scope_id) if scope_id is not None else None
        blocks = await service.record_blocks(run.property_id, sphere, plan, run.period_start, run.period_end)
        if rows is None:
            if blocks is None:
                return None, None
            rows = await self.repo.plan_rows(plan) if plan else []
            _, compatible, _ = await self._history(run)
            history = [r for r, _ in compatible if r.period_end < run.period_start]
            payments = await self.repo.payments(run, min((r.period_start for r in history), default=run.period_start))
            assignments = {e.payment_id: e for e in await self.repo.entries(run) if e.component == 'CONTRIBUTION' and e.payment_id}
        if blocks is None:
            return await self._draft_lam(run, plan, payments, assignments, history), None
        prop = (await service._owner_plan_inputs(plan))[2] if plan else None
        planned = _planned_for_blocks(rows, blocks, plan, prop.federal_state if prop else None)
        return await self._draft_lam(run, plan, payments, assignments, history, replace(blocks, planned=planned))

    async def _record(self, run, scope_id, plan, rows, payments, assignments, history, *, listed):
        """The payment record of the draft `run` (`WegPaymentYearRepository.payment_record`): the one the statement freezes, and
        for an asset report of a period without WEG statement the one a statement of its period would freeze."""
        from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
        from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
        from app.services.payment_service import dated_plan_soll
        from app.services.weg_settlement_service import ENGINE_VERSION

        service = self.record_service()
        lam, blocks = await self.record_amounts(service, run, scope_id, plan, rows=rows, payments=payments,
                                                assignments=assignments, history=history)
        planned = {uuid.UUID(owner): amount for owner, amount in planned_reserve_per_owner(rows).items()}
        years = WegPaymentYearRepository(self.session, self.org_id)
        previous = await years.previous_statement(run.property_id, scope_id, run.period_start)
        shares = await service.owner_plan_charge_totals(
            plan, run.period_start, run.period_end) if plan else {}
        return await years.payment_record(
            run.property_id, run.period_start, run.period_end,
            previous=previous if previous is not None and previous.by_assigned_month else None,
            unit_owners=await CoverageDeclarationRepository(self.session, self.org_id).unit_owners(run),
            plan_soll=dated_plan_soll(shares), scope_id=scope_id, mandate_id=run.management_mandate_id,
            run_id=run.id if run.run_type == 'WEG_JAHRESABRECHNUNG' else None, lam=lam, planned=planned,
            refused_type=run.run_type, engine=ENGINE_VERSION, blocks=blocks, listed=listed)

    async def _booked(self, run, compatible):
        """The standing statements of the other periods of the reserve as the ledger of the record reads them (`Booked`): per
        period the standing WEG statement, else the standing asset report; its ledger rows and balances, and its chain."""
        per_period = {}
        for statement, _ in compatible:
            period = (statement.period_start, statement.period_end)
            if period == (run.period_start, run.period_end):
                continue
            if period not in per_period or (per_period[period].run_type != 'WEG_JAHRESABRECHNUNG'
                                            and statement.run_type == 'WEG_JAHRESABRECHNUNG'):
                per_period[period] = statement
        chains = await self.repo.chain_members(statement.id for statement in per_period.values())
        booked = []
        for statement in per_period.values():
            chain = chains.get(statement.id) or [statement]
            booked.append(Booked(
                statement=statement, ledger=frozen_ledger(statement), placed=_placed(statement),
                finalized_at=statement.finalized_at, root_finalized_at=chain[0].finalized_at,
                members=tuple((m.finalized_at, m.created_at, frozen_ledger(m).closing) for m in chain),
                typed=_typed_opening(statement)))
        return sorted(booked, key=lambda x: x.period_start)

    async def _own_members(self, run):
        """The ledgers of the finalized members of the draft's own chain (what they listed stays listed: continuity)."""
        chain = (await self.repo.chain_members([run.id])).get(run.id, [])
        return [frozen_ledger(member) for member in chain if member.id != run.id]

    async def head(self, run):
        """What a write of the draft `run` reads of its ledger without its rows: whether it is frozen, its opening balance and where
        that comes from. It needs no payment record (#1120), so a correction of the opening or a reasoned correction is not held
        back by what only the calculation refuses; the rows of a draft come from `read`."""
        if run.status == 'finalized':
            return await self.read(run)
        finalized, compatible, current_id = await self._history(run)
        copied, prior = self._opening_source(run, finalized, compatible, current_id)
        if copied is not None:
            return await self.read(copied)
        if prior and not self._follows(prior, run):
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_GAP', 'message': 'Bitte schließen Sie die Lücke zum letzten finalisierten Rücklagenzeitraum.'})
        earlier = [x for x in await self._booked(run, compatible) if x.period_end < run.period_start]
        opening, _ = standing_opening(earlier)
        opening += sum((entry.amount for entry in await self.repo.entries(run) if not entry.payment_id
                        and entry.component == 'OPENING' and run.period_start <= entry.entry_date <= run.period_end), ZERO)
        return {'frozen': False, 'opening_balance': format(money(opening), '.2f'),
                'opening_source_run_id': str(prior.id) if prior else None}

    async def correction_entries(self, run_id):
        """The buttons the Rücklagenbuch offers on the entries of a draft of its own, and whether one of them links a booked payment (#1178).

        An entry offers a button where `_mark_take_backs` marks it `can_take_back`, the rule that shows or hides the button on the page
        (an entry of a finalized statement, a correction that a counter-entry took back, a kind no button handles are not marked). A
        Zuführungskorrektur that is reduced to zero has nothing left to change or delete, so it is not counted either. The words are chosen
        from these kinds, never from a message text.
        """
        own = await self.repo.own_entries(run_id)
        corrections = [{'id': str(entry.id), 'kind': 'OVERRIDE', 'component': entry.component, 'unit_id': entry.unit_id and str(entry.unit_id),
                        'reverses_entry_id': entry.reverses_entry_id and str(entry.reverses_entry_id)} for entry in own if not entry.payment_id]
        takeable = {row['id'] for row in await self._mark_take_backs(corrections) if row['can_take_back']}
        remaining = {entry.id: entry.amount for entry in own}
        for entry in own:
            if entry.reverses_entry_id in remaining:
                remaining[entry.reverses_entry_id] += entry.amount
        offered = {REDUCE_LABEL if entry.component == 'CONTRIBUTION' else TAKE_BACK_LABEL
                   for entry in own if str(entry.id) in takeable and remaining[entry.id] != ZERO}
        return CorrectionEntries(tuple(label for label in (TAKE_BACK_LABEL, REDUCE_LABEL) if label in offered),
                                 any(entry.payment_id for entry in own))

    async def read_display(self, run):
        ledger = await self.read(run)
        entries = await self.repo.display_entries(ledger['entries'])
        if not ledger['frozen']:
            entries = await self._mark_take_backs(entries)
        return {**ledger, 'entries': entries,
                'contribution_headroom': [] if ledger['frozen'] else await self.repo.contribution_options(run)}

    async def _mark_take_backs(self, entries):
        """Tell each correction row whether the draft can take it back (`can_take_back`, #1143), for display only.

        The row is one the user can take back by kind (an Entnahmekorrektur or a Sonstige Korrektur that no counter-entry
        has taken back yet, a Zuführungskorrektur with a unit) and the predicate of a take-back holds
        (`ReserveLedgerRepository.takeable_entries`). Never part of a frozen payload: the computation reads `read()`.
        """
        taken_back = {row['reverses_entry_id'] for row in entries if row.get('reverses_entry_id')}
        candidates = {row['id'] for row in entries if row['kind'] == 'OVERRIDE' and not row.get('reverses_entry_id')
                      and (row['component'] in ('WITHDRAWAL', 'ADJUSTMENT') and row['id'] not in taken_back
                           or row['component'] == 'CONTRIBUTION' and row.get('unit_id'))}
        takeable = {str(entry) for entry in await self.repo.takeable_entries(uuid.UUID(entry) for entry in candidates)}
        return [{**row, 'can_take_back': row['id'] in takeable} if row['kind'] == 'OVERRIDE' else row for row in entries]

    async def require_contribution_backing(self, run):
        unit_number = await self.repo.unsupported_contribution_unit(run)
        if unit_number is not None:
            raise HTTPException(422, {**CONTRIBUTION_EXCEEDS_BOOKED,
                'message': f'Die Zuführungskorrektur der Einheit {unit_number} überschreitet den Rücklagenanteil ihres gebuchten Hausgelds.'})

    async def require_evidence(self, property_id, cost_id, register_id, *, complete=True, payment=None, withdrawal_amount=None):
        with self.session.no_autoflush:
            cost, register, result = await self.repo.evidence_sources(cost_id, register_id)
        if (cost_id and (cost is None or cost.property_id != property_id)
                or register_id and (register is None or register.property_id != property_id)):
            raise HTTPException(404, {'code': 'RESERVE_FUNDING_SOURCE_NOT_FOUND', 'message': 'Finanzierungsbeleg nicht gefunden.'})
        if not complete:
            return
        if (cost is None or register is None or cost.status != 'confirmed' or cost.superseded_by_id
                or result != 'ANGENOMMEN'):
            raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED',
                'message': 'Bitte verknüpfen Sie einen bestätigten Kostenbeleg und einen angenommenen Beschluss aus der Beschluss-Sammlung vor dem Buchen.'})
        if payment:
            withdrawal_amount = payment.amount
        if withdrawal_amount is not None:
            funded = await self.repo.funded_amount(cost_id, payment.id if payment else None)
            if withdrawal_amount < ZERO and -withdrawal_amount > funded:
                raise HTTPException(422, _adjustment_exceeds_withdrawals(funded))
            if withdrawal_amount > ZERO and withdrawal_amount > cost.gross_amount - funded:
                raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED',
                    'message': f'Sie können diesem Kostenbeleg noch höchstens {_euro(cost.gross_amount - funded)} als Rücklagenentnahme zuordnen.'})

    async def require_payout_reversal(self, payment):
        detail = await self.payout_reversal_refusal(payment)
        if detail:
            raise HTTPException(422, detail)

    async def payout_reversal_refusal(self, payment):
        cost_id = await self.repo.payout_cost(payment)
        if cost_id:
            remaining = await self.repo.funded_amount(cost_id, payment.id)
            if remaining < ZERO:
                return {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS',
                    'message': f'Der Storno ist nicht möglich: Die positiven Korrekturen des Belegs ({_euro(-remaining)}) '
                        'übersteigen die verbleibenden Entnahmen. Bitte gleichen Sie die Korrekturen zuerst aus.'}

    async def add(self, run, component, amount=None, reason='', payment_id=None, cost_entry_id=None, register_entry_id=None, unit_id=None,
                  expected_opening_balance=None, corrected_opening_balance=None):
        # Linking a payout and assigning a payment read the rows of the draft; every other correction its head only.
        ledger = await (self.read(run) if component == 'FUNDING' or component == 'CONTRIBUTION' and payment_id else self.head(run))
        if ledger['frozen']:
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
        if not reason.strip():
            raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED', 'message': 'Bitte begründen Sie die Rücklagenkorrektur.'})
        if component == 'OPENING':
            await self.require_opening_period(run, ledger)
        total_path = corrected_opening_balance is not None
        if (total_path and (component != 'OPENING' or expected_opening_balance is None or amount is not None)
                or not total_path and (expected_opening_balance is not None or amount is None)):
            raise HTTPException(422, {'code': 'RESERVE_INPUT_INVALID',
                'message': 'Bitte geben Sie entweder eine Differenz oder einen korrigierten Anfangsbestand mit bisherigem Bestand ein.'})
        try:
            amount = money(corrected_opening_balance if total_path else amount)
        except ValueError:
            raise HTTPException(422, {'code': 'RESERVE_AMOUNT_INVALID', 'message': 'Bitte geben Sie einen endlichen Betrag ein.'}) from None
        if total_path:
            if money(expected_opening_balance) != Decimal(ledger['opening_balance']):
                raise HTTPException(409, {'code': 'RESERVE_OPENING_CONFLICT',
                    'message': 'Der Anfangsbestand wurde inzwischen geändert. Bitte laden Sie das Rücklagenbuch neu.'})
            amount -= Decimal(ledger['opening_balance'])
        if component == 'OPENING' and amount == ZERO:
            raise HTTPException(422, {'code': 'RESERVE_AMOUNT_INVALID', 'message': 'Keine Änderung des Anfangsbestands.'})
        if unit_id is not None and (component != 'CONTRIBUTION' or payment_id or cost_entry_id or register_entry_id):
            raise HTTPException(422, {'code': 'RESERVE_INPUT_INVALID', 'message': 'Der Einheitenbezug ist nur für eine Zuführungskorrektur zulässig.'})
        if component == 'CONTRIBUTION' and payment_id is None:
            if unit_id is None or cost_entry_id or register_entry_id:
                raise HTTPException(422, {'code': 'RESERVE_CONTRIBUTION_UNIT_REQUIRED', 'message': 'Bitte wählen Sie für die Zuführungskorrektur eine Einheit; Kostenbeleg und Beschluss sind hier nicht zulässig.'})
            unit = await self.repo.unit(run, unit_id)
            if unit is None:
                raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
            if amount <= ZERO:
                raise HTTPException(422, {'code': 'RESERVE_AMOUNT_INVALID', 'message': 'Bitte geben Sie für eine Zuführungskorrektur einen Betrag größer als null ein.'})
            remaining = await self.repo.contribution_headroom(run, unit_id)
            if amount > remaining:
                raise HTTPException(422, {**CONTRIBUTION_EXCEEDS_BOOKED,
                    'message': f'Sie können dieser Einheit noch höchstens {_euro(remaining)} als Zuführung zuordnen.'})
        elif component == 'FUNDING':
            await self.require_evidence(run.property_id, cost_entry_id, register_entry_id)
            sources = await self.repo.funding_sources(payment_id, cost_entry_id, register_entry_id)
            if any(source is None or source.property_id != run.property_id for source in sources):
                raise HTTPException(404, {'code': 'RESERVE_FUNDING_SOURCE_NOT_FOUND', 'message': 'Finanzierungsbeleg nicht gefunden.'})
            payment, cost, register = sources
            if payment.reserve_cost_entry_id and (payment.reserve_cost_entry_id != cost_entry_id or payment.reserve_register_entry_id != register_entry_id):
                raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED', 'message': 'Die Verknüpfung muss den unveränderbaren Buchungsbelegen entsprechen.'})
            if (payment.status != 'booked' or payment.direction != 'OUT' or payment.payment_type != 'RUECKLAGENENTNAHME'
                    or payment.reverses_id
                    or cost.status != 'confirmed' or cost.superseded_by_id
                    or not any(row.get('payment_id') == str(payment.id) for row in ledger['entries'])):
                raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED', 'message': 'Bitte wählen Sie eine aktive Auszahlung und einen bestätigten Kostenbeleg.'})
            if any(e.payment_id == payment_id for e in await self.repo.entries(run)):
                raise HTTPException(409, {'code': 'RESERVE_PAYMENT_ALREADY_ASSIGNED', 'message': 'Diese Auszahlung ist bereits der Rücklage zugeordnet.'})
            await self.require_evidence(run.property_id, cost_entry_id, register_entry_id, payment=payment)
            amount = ZERO
        elif component == 'CONTRIBUTION' and payment_id and not any((cost_entry_id, register_entry_id)):
            unassigned = next((row for row in ledger['entries']
                if row['kind'] == 'UNASSIGNED' and row.get('payment_id') == str(payment_id)), None)
            if unassigned is None:
                raise HTTPException(422, {'code': 'RESERVE_ASSIGNMENT_REQUIRED', 'message': 'Bitte wählen Sie eine Zahlung ohne Planbezug.'})
            signed = Decimal(unassigned['amount'])
            if not min(ZERO, signed) <= amount <= max(ZERO, signed):
                raise HTTPException(422, {'code': 'RESERVE_ASSIGNMENT_EXCEEDS_PAYMENT',
                    'message': 'Die Rücklagenzuordnung muss zwischen null und dem vorzeichenbehafteten Zahlungsbetrag liegen.'})
            # The immutable organization/payment unique key permits exactly one
            # assignment, so its total cannot grow through another draft or race.
        elif component in ('WITHDRAWAL', 'ADJUSTMENT') and payment_id is None:
            if component == 'ADJUSTMENT' and amount == ZERO:
                raise HTTPException(422, {'code': 'RESERVE_AMOUNT_INVALID',
                    'message': 'Bitte geben Sie für eine sonstige Korrektur einen Betrag ungleich null ein.'})
            if component == 'WITHDRAWAL' and amount <= ZERO:
                raise HTTPException(422, {'code': 'RESERVE_AMOUNT_INVALID',
                    'message': 'Bitte geben Sie für eine Entnahme- oder Zuführungskorrektur einen Betrag größer als null ein.'})
            await self.require_evidence(run.property_id, cost_entry_id, register_entry_id,
                withdrawal_amount=amount if component == 'WITHDRAWAL' else -amount)
        elif any((payment_id, cost_entry_id, register_entry_id)):
            raise HTTPException(422, {'code': 'RESERVE_FUNDING_LINKS_INVALID', 'message': 'Belegverknüpfungen sind nur für eine finanzierte Entnahme zulässig.'})
        entry = await self.repo.create(ReserveLedgerEntry(
            property_id=run.property_id, settlement_run_id=run.id,
            entry_date=run.period_start if component == 'OPENING' else run.period_end,
            component=component, amount=amount, reason=reason.strip(), created_by=self.user_id,
            payment_id=payment_id, cost_entry_id=cost_entry_id, register_entry_id=register_entry_id, unit_id=unit_id))
        await AuditRepository(self.session, self.org_id).create(AuditEvent(
            actor_user_id=self.user_id, entity_type='settlement_run', entity_id=run.id,
            action='reserve.override_added', payload_diff={'entry_id': str(entry.id), 'component': component,
                'amount': format(amount, '.2f'), 'reason': reason.strip(),
                **({'unit_id': str(unit_id)} if unit_id else {})}))
        await self.invalidate_computation(run)
        return entry

    async def contribution_reduction_limit(self, run, original, current):
        limit = min(original.amount, await self.repo.contribution_headroom(run, original.unit_id) + current)
        return limit, {**CONTRIBUTION_EXCEEDS_BOOKED,
            'message': ('Für diese Korrektur ist kein positiver Restbetrag mehr möglich. Bitte verwenden Sie „Korrektur löschen“.'
                if limit <= ZERO else f'Sie können für diese Korrektur höchstens {_euro(limit)} beibehalten.')}

    async def _original(self, run, entry_id):
        """The entry of this ledger that a draft is asked to change or take back, after the refusals of every kind of it.

        The order of the refusals is the order of the guard: no such entry in this ledger, a finalized ledger, an entry the
        draft cannot take back (it belongs to a finalized statement: the predicate of `ReserveLedgerRepository.takeable_entries`,
        the same the guard decides), a link of a booked payment.
        """
        original = next((entry for entry in await self.repo.entries(run) if entry.id == entry_id), None)
        if original is None:
            raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenkorrektur nicht gefunden.'})
        if (await self.head(run))['frozen']:
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
        if original.id not in await self.repo.takeable_entries([original.id]):
            raise HTTPException(409, CORRECTION_NOT_YOURS)
        if original.payment_id:
            raise HTTPException(422, PAYMENT_LINK_STAYS)
        return original

    async def reduce_contribution(self, run, entry_id, reduced_to, reason):
        original = await self._original(run, entry_id)
        return await self._reduce(run, original, reduced_to, reason)

    async def _reduce(self, run, original, reduced_to, reason):
        if original.component != 'CONTRIBUTION' or original.unit_id is None or original.reverses_entry_id:
            raise HTTPException(422, CORRECTION_KIND_INVALID)
        if not reason.strip():
            raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED', 'message': 'Bitte begründen Sie die Rücklagenkorrektur.'})
        current = await self.repo.current_contribution_amount(original)
        target = money(reduced_to)
        limit, detail = await self.contribution_reduction_limit(run, original, current)
        if current == ZERO and target == ZERO:
            raise HTTPException(422, CORRECTION_ALREADY_ZERO)
        if target > ZERO and target > limit:
            raise HTTPException(422, detail)
        if target < ZERO or target == current:
            raise HTTPException(422, CORRECTION_AMOUNT_INVALID)
        entry = await self.repo.create(ReserveLedgerEntry(
            property_id=run.property_id, settlement_run_id=run.id, entry_date=run.period_end,
            component='CONTRIBUTION', amount=target-current, reason=reason.strip(), created_by=self.user_id,
            unit_id=original.unit_id, reverses_entry_id=original.id))
        await AuditRepository(self.session, self.org_id).create(AuditEvent(
            actor_user_id=self.user_id, entity_type='settlement_run', entity_id=run.id,
            action='reserve.contribution_restored' if target > current else 'reserve.contribution_reduced', payload_diff={
                'entry_id': str(entry.id), 'reverses_entry_id': str(original.id),
                'old_amount': format(current, '.2f'), 'new_amount': format(target, '.2f'), 'reason': reason.strip()}))
        await self.invalidate_computation(run)
        return entry

    async def take_back(self, run, entry_id, reason):
        """Take back a correction of the draft entirely, by one counter-entry (#1143).

        A Zuführungskorrektur is reduced to zero, as before. An Entnahmekorrektur or a Sonstige Korrektur is reversed by one
        counter-entry of the same component, the negated remainder, that names the same Kostenbeleg and Beschluss: the
        evidence the original passed is not asked again, but the funding of the cost chain stays inside its limits.
        """
        original = await self._original(run, entry_id)
        if original.component not in ('WITHDRAWAL', 'ADJUSTMENT') or original.reverses_entry_id:
            return await self._reduce(run, original, ZERO, reason)
        if not reason.strip():
            raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED', 'message': 'Bitte begründen Sie die Rücklagenkorrektur.'})
        remaining = await self.repo.current_contribution_amount(original)
        if remaining == ZERO:
            raise HTTPException(422, CORRECTION_ALREADY_ZERO)
        refusal = await self.take_back_refusal(original, -remaining)
        if refusal:
            raise HTTPException(422, refusal)
        entry = await self.repo.create(ReserveLedgerEntry(
            property_id=run.property_id, settlement_run_id=run.id, entry_date=run.period_end,
            component=original.component, amount=-remaining, reason=reason.strip(), created_by=self.user_id,
            reverses_entry_id=original.id, cost_entry_id=original.cost_entry_id, register_entry_id=original.register_entry_id))
        await AuditRepository(self.session, self.org_id).create(AuditEvent(
            actor_user_id=self.user_id, entity_type='settlement_run', entity_id=run.id,
            action='reserve.override_reversed', payload_diff={
                'entry_id': str(entry.id), 'reverses_entry_id': str(original.id), 'component': original.component,
                'amount': format(-remaining, '.2f'), 'cost_entry_id': str(original.cost_entry_id), 'reason': reason.strip()}))
        await self.invalidate_computation(run)
        return entry

    async def take_back_refusal(self, original, amount):
        """Return the refusal for this counter-entry, or None if the guard (0252) allows its funding effect.

        Only undoing a positive adjustment raises funding. The ceiling is the largest of
        the countable gross now, the highest historical funding capped at each step by
        withdrawals, negative corrections and payouts then present that still stand,
        and the funding of the settled books (no row a draft still holds) while it stays
        within the larger of the countable gross and the gross of the named item.
        """
        funded = await self.repo.funded_amount(original.cost_entry_id)
        delta = -amount if original.component == 'ADJUSTMENT' else amount
        if funded + delta < ZERO:
            return {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS',
                'message': f'Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs ({_euro(-(funded + delta))}) '
                    'übersteigen die verbleibenden Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.'}
        if delta > ZERO:
            ceiling = await self.repo.take_back_ceiling(original.cost_entry_id)
            if funded + delta > ceiling:
                return {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED',
                    'message': f'Die Rücknahme ist nicht möglich: Sie würde die Entnahmen dieses Kostenbelegs um {_euro(delta)} '
                        f'erhöhen; zulässig sind noch höchstens {_euro(ceiling - funded)}.'}
        return None

    async def invalidate_computation(self, run):
        await SettlementLineRepository(self.session, self.org_id).delete_for_run(run.id)
        run.snapshot_payload = None
        run.snapshot_sha256 = None
        run.total_cost = None
        run.balance = None
        await SettlementRunRepository(self.session, self.org_id).update(run)

    async def require_opening_period(self, run, ledger):
        if await self.repo.has_finalized_opening_period(run):
            raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
        if (ledger.get('opening_source_run_id') or await self.repo.has_earlier_ledger(run)
                or await self.repo.has_overlapping_ledger(run)):
            raise HTTPException(422, OPENING_IMPORT_ONLY)

    async def apply_typed_overrides(self, run, values):
        if any(getattr(values, field, None) is not None for field in ('reserve_contributions_total', 'reserve_withdrawals_total')):
            raise HTTPException(422, DERIVED_TOTAL_READ_ONLY)
        # The ledger is read only where a value is typed in: computing it needs the payment record of the draft (#1120), whose
        # refusals belong to the calculation, not to the attestation of the inputs.
        ledger = None
        fields = {'reserve_opening_balance': ('OPENING', 'opening_balance')}
        for field, (component, total) in fields.items():
            value = getattr(values, field, None)
            if value is None:
                continue
            ledger = ledger or await self.head(run)
            # A prior report can hold money out of the displayed opening (#466). Only that displayed
            # figure is unchanged. If calculation refuses, attestation can still repeat the head (#1120).
            opening = ledger[total]
            if run.run_type == 'VERMOEGENSBERICHT' and ledger.get('opening_source_run_id'):
                try:
                    opening = (await self.read(run))[total]
                except HTTPException:
                    if money(value) != Decimal(opening):
                        raise
            delta = money(value) - Decimal(opening)
            if not delta:
                continue
            if ledger['frozen'] and component == 'OPENING':
                raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
            reason = values.reserve_override_reason
            if not reason or not reason.strip():
                raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED', 'message': 'Manuelle Rücklagenwerte benötigen eine Begründung.'})
            await self.add(run, component, delta, reason)
            ledger = await self.head(run)
        return ledger
