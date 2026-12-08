"""Reserve funding is cash; budgets and administrator adjustments stay explicit."""
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.rbac import ScopeCapability
from app.engine.reserve_ledger import (
    money, planned_reserve_per_owner, reserve_contribution_correction, reserve_credited_in_full,
    reserve_totals,
)
from app.models.audit_event import AuditEvent
from app.models.reserve_ledger_entry import ReserveLedgerEntry
from app.repositories.audit_repo import AuditRepository
from app.repositories.economic_plan_repo import EconomicPlanLineRepository
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.settlement_repo import SettlementLineRepository, SettlementRunRepository
from app.services.financial_scope_service import FinancialScopeService

ZERO = Decimal('0.00')
SPLIT_RESERVE_CORRECTION_REASON = 'Rücklagenanteil bereits im Hausgeld-Soll enthalten'
# The same marker for a payer without a unit in the period, whose reserve share the statement credits in full (#917).
FORMER_OWNER_CORRECTION_REASON = 'Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben'
# Structured marker of split-payer correction rows; readers never match the display text.
SPLIT_RESERVE_CORRECTION = 'SPLIT_RESERVE'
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

    async def _dated_plan_soll(self, plan, period_start, period_end):
        """The dated Hausgeld Soll per owner, the same derivation the settlement shows."""
        from app.services.payment_service import PaymentService, dated_plan_soll
        pay_svc = PaymentService(self.session, self.org_id, self.user_id)
        shares = await pay_svc.owner_plan_charge_totals(plan, period_start, period_end)
        return {str(owner): amount for owner, amount in dated_plan_soll(shares).items()}

    async def _reserve_credited_in_full(self, run, scope_id, payers, soll):
        """What the statement credits in full of the reserve shares of each payer without a unit and without Soll (#917).

        `payers` are the owners with a separately paid reserve share in the ledger's window, `soll` the period's dated
        Soll. The decision is the one the paid Hausgeld of the statement takes (`reserve_credited_in_full`, per
        accounting scope), and so is the amount (`PaymentService.derive_reserve_credited_in_full`, also after a year
        counted by the assigned month), so that the reserve loses exactly what the statement credits, no more and no
        less. Owner -> (credited, of it her own cash of the period), signed: a refund is a credit taken back; only a
        payer the statement credits something, or who pays something in the period that it credits (what a take-back
        nets against it may leave the credit at 0,00), is named. A year finalized by an engine before m4.4.0 gives no figure of
        what it credited: the statement refuses (`weg_previous_year_payments_unknown`), there is no credit, and so no
        correction to book; the ledger shows what it showed before the rule instead of refusing.
        """
        payers = [owner for owner in sorted(payers) if not soll.get(owner)]
        if not payers:
            return {}
        from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
        from app.services.payment_service import PaymentService
        held = await CoverageDeclarationRepository(self.session, self.org_id).unit_owners(run)
        owners = [owner for owner in payers if reserve_credited_in_full(
            holds_unit=held.get(owner, False), ever_owned=owner in held, plan_soll=soll.get(owner, ZERO))]
        if not owners:
            return {}
        pay_svc = PaymentService(self.session, self.org_id, self.user_id)
        try:
            previous = await pay_svc.previous_assigned_month_statement(run.property_id, scope_id, run.period_start)
        except HTTPException as exc:
            if exc.detail.get('code') != 'weg_previous_year_payments_unknown':
                raise
            return {}
        amounts = {owner: await pay_svc.derive_reserve_credited_in_full(
            uuid.UUID(owner), run.period_start, run.period_end, property_id=run.property_id, previous=previous)
            for owner in owners}
        return {owner: amount for owner, amount in amounts.items() if any(amount)}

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
        try:
            finalized = await self.repo.finalized(run)
        except DBAPIError as exc:
            if getattr(exc.orig, 'sqlstate', None) == '42501':
                raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'}) from None
            raise
        current_scope = await self.repo.current_scope(run)
        current_id = current_scope.id if current_scope else None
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
        if run.status == 'finalized':
            ledger = (run.snapshot_payload or {}).get('reserve_ledger')
            if ledger is not None:
                return {**ledger, 'frozen': True}
            # Existing immutable snapshots are never rewritten or re-derived.
            dev = (run.snapshot_payload or {}).get('result', {}).get('reserve_development')
            if dev is None:
                raise HTTPException(409, {'code': 'RESERVE_HISTORY_UNAVAILABLE', 'message': 'Dieser historische Snapshot enthält keine Rücklagenentwicklung.'})
            return {**dev, 'overrides_total': '0.00', 'planned_contributions_total': None,
                    'overdrawn': Decimal(dev['closing_balance']) < 0, 'entries': [],
                    'booking_basis': 'LEGACY_SNAPSHOT', 'frozen': True, 'opening_source_run_id': None}
        finalized, compatible, current_id = await self._history(run)
        copied, prior = self._opening_source(run, finalized, compatible, current_id)
        if copied is not None:
            return await self.read(copied)
        opening = ZERO
        if prior:
            if not self._follows(prior, run):
                raise HTTPException(409, {'code': 'RESERVE_PERIOD_GAP', 'message': 'Bitte schließen Sie die Lücke zum letzten finalisierten Rücklagenzeitraum.'})
            opening = Decimal((await self.read(prior))['closing_balance'])
        plans = await self.repo.plans(run)
        if run.economic_plan_id:
            plans = [p for p in plans if p.id == run.economic_plan_id]
        if len(plans) > 1 or run.economic_plan_id and not plans:
            raise HTTPException(422, {'code': 'RESERVE_PLAN_REQUIRED', 'message': 'Genau ein aktueller, finalisierter Wirtschaftsplan für diesen Zeitraum ist erforderlich.'})
        plan = plans[0] if plans else None
        rows = await self.repo.plan_rows(plan) if plan else []
        # Frozen ledgers identify consumed bookings, including earlier late cash.
        history = [r for r, _ in compatible if r.period_end < run.period_start]
        frozen_cash = {row['payment_id']: row for r in history
                       for row in (r.snapshot_payload or {}).get('reserve_ledger', {}).get('entries', [])
                       if row.get('payment_id')}
        consumed = set(frozen_cash)
        start = min((r.period_start for r in history), default=run.period_start)
        entries = await self.repo.entries(run)
        funding = {entry.payment_id: entry for entry in entries if entry.component == 'FUNDING'}
        assignments = {entry.payment_id: entry for entry in entries if entry.component == 'CONTRIBUTION' and entry.payment_id}
        contributions, withdrawals, overrides, late_cash = ZERO, ZERO, ZERO, ZERO
        unlinked = []
        payments = await self.repo.payments(run, start)
        payment_by_id = {str(p.id): p for p in payments}
        payments = [p for p in payments if p.value_date >= run.period_start or (
            str(p.id) not in consumed and any(r.period_start <= p.value_date <= r.period_end
                and ('reserve_ledger' in (r.snapshot_payload or {}) or p.booked_at > r.finalized_at)
                for r in history))]
        payment_ids = {p.id for p in payments}
        owner_units = await self.repo.owner_units(payments)
        cash_plans = await self.repo.cash_plans(run, start) if any(
            p.payment_type in ('HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL') and p.value_date < run.period_start
            for p in payments) else []
        hausgeld_cash, reserve_cash, hausgeld_contributions = {}, {}, {}
        for payment in payments:
            signed = payment.amount if payment.direction == 'IN' else -payment.amount
            owner = str(payment.owner_profile_id)
            actual = None
            if payment.payment_type == 'RUECKLAGENANTEIL':
                actual = signed
            elif payment.payment_type == 'HAUSGELD_VORSCHUSS':
                assignment = assignments.get(payment.id) or assignments.get(payment.reverses_id)
                original = frozen_cash.get(str(payment.reverses_id))
                if assignment:
                    actual = assignment.amount if assignment.payment_id == payment.id else -assignment.amount
                elif original and (original['kind'] == 'CONTRIBUTION' or original.get('component') == 'CONTRIBUTION'):
                    # Later sales and corrected plans cannot change frozen cash.
                    actual = -Decimal(original['amount'])
                else:
                    cash_plan = plan
                    if payment.value_date >= run.period_start and cash_plan is None:
                        cash_plan = await self.repo.cash_plan(run, payment.value_date)
                    elif payment.value_date < run.period_start:
                        source_id = next(((r.snapshot_payload or {}).get('reserve_ledger', {}).get('economic_plan_id')
                            for r in history if r.period_start <= payment.value_date <= r.period_end
                            and (r.snapshot_payload or {}).get('reserve_ledger', {}).get('economic_plan_id')), None)
                        cash_plan = next((p for p in cash_plans if str(p.id) == source_id), None) if source_id else next(
                            (p for p in cash_plans if p.period_start <= payment.value_date <= p.period_end), None)
                        if source_id and cash_plan is None:
                            raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
                    units = owner_units.get(payment.id, set())
                    actual = await self.repo.hausgeld_share(signed, units, cash_plan, payment) if cash_plan else None
                if actual is None:
                    unlinked.append(str(payment.id))
                    rows.append({'kind': 'UNASSIGNED', 'date': str(payment.value_date), 'amount': format(signed, '.2f'),
                                 'payment_id': str(payment.id), 'bank_account_id': str(payment.bank_account_id),
                                 'owner_profile_id': owner})
            late = payment.value_date < run.period_start
            if not late:
                if payment.payment_type == 'RUECKLAGENANTEIL':
                    reserve_cash[owner] = reserve_cash.get(owner, ZERO) + signed
                elif payment.payment_type == 'HAUSGELD_VORSCHUSS':
                    hausgeld_cash[owner] = hausgeld_cash.get(owner, ZERO) + signed
                    if actual is not None:
                        hausgeld_contributions[owner] = hausgeld_contributions.get(owner, ZERO) + actual
            if actual is not None:
                if late:
                    late_cash += actual
                else:
                    contributions += actual
                rows.append({'kind': 'LATE_CASH' if late else 'CONTRIBUTION', **({'component': 'CONTRIBUTION'} if late else {}), 'date': str(payment.value_date), 'amount': format(actual, '.2f'),
                             'payment_id': str(payment.id), 'bank_account_id': str(payment.bank_account_id),
                             'owner_profile_id': owner,
                             **({'reason': assignment.reason, 'id': str(assignment.id)}
                                if payment.payment_type == 'HAUSGELD_VORSCHUSS' and assignment else {})})
            link = funding.get(payment.reverses_id or payment.id)
            if payment.payment_type == 'RUECKLAGENENTNAHME':
                cost_id = link.cost_entry_id if link else payment.reserve_cost_entry_id
                register_id = link.register_entry_id if link else payment.reserve_register_entry_id
                backed = bool(cost_id and register_id)
                amount = -signed
                if late:
                    late_cash -= amount
                else:
                    withdrawals += amount
                rows.append({'kind': 'LATE_CASH' if late else 'WITHDRAWAL', **({'component': 'WITHDRAWAL'} if late else {}), 'date': str(payment.value_date), 'amount': format(-amount if late else amount, '.2f'),
                             'payment_id': str(payment.id), 'cost_entry_id': str(cost_id) if cost_id else None,
                             'register_entry_id': str(register_id) if register_id else None,
                             'reason': (link.reason if link else payment.note) if backed else 'Kostenbeleg und Beschluss noch nicht verknüpft'})
                if not backed and not (payment.reversed_by_id in payment_ids or payment.reverses_id in payment_ids):
                    unlinked.append(str(payment.id))
        reserve_payers = {str(p.owner_profile_id) for p in payment_by_id.values() if p.payment_type == 'RUECKLAGENANTEIL'}
        credited_in_full = {}
        if plan and reserve_payers:
            soll = await self._dated_plan_soll(plan, run.period_start, run.period_end)
            planned = planned_reserve_per_owner(rows)
            credited_in_full = await self._reserve_credited_in_full(run, current_id, reserve_payers, soll)
            corrections = {owner: (own, FORMER_OWNER_CORRECTION_REASON) for owner, (_, own) in credited_in_full.items()}
            for owner, reserve in reserve_cash.items():
                if owner in soll and owner not in corrections:
                    corrections[owner] = (reserve_contribution_correction(hausgeld_cash.get(owner, ZERO), reserve, soll[owner],
                        hausgeld_contributions.get(owner, ZERO), planned.get(owner, ZERO)), SPLIT_RESERVE_CORRECTION_REASON)
            for owner, (correction, reason) in sorted(corrections.items()):
                if correction != ZERO:
                    contributions -= correction
                    rows.append({'kind': 'CONTRIBUTION', 'date': str(run.period_end),
                                 'amount': format(-correction, '.2f'), 'owner_profile_id': owner,
                                 'reason': reason, 'correction': SPLIT_RESERVE_CORRECTION})
        late_shares = {row['payment_id']: Decimal(row['amount']) for row in rows
                       if row['kind'] == 'LATE_CASH' and row.get('component') == 'CONTRIBUTION'}
        correction_history = {}
        for historical in history:
            correction_history.setdefault((historical.period_start, historical.period_end), historical)
        stored_corrections = [row for historical in correction_history.values()
            for row in (historical.snapshot_payload or {}).get('reserve_ledger', {}).get('entries', [])
            if not row.get('payment_id') and row.get('correction') == SPLIT_RESERVE_CORRECTION
            and (row['kind'] == 'CONTRIBUTION' or row['kind'] == 'LATE_CASH' and row.get('component') == 'CONTRIBUTION')]
        corrected_periods, late_deltas = set(), {}
        for historical in history:
            source_id = (historical.snapshot_payload or {}).get('reserve_ledger', {}).get('economic_plan_id')
            period = (historical.period_start, historical.period_end)
            if not source_id or period in corrected_periods:
                continue
            late_payments = [p for p in payments if historical.period_start <= p.value_date <= historical.period_end
                             and p.payment_type in ('HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL')]
            if not late_payments:
                continue
            # Annual statements and asset reports may freeze the same period.
            corrected_periods.add(period)
            historical_plan = next((p for p in cash_plans if str(p.id) == source_id), None)
            if historical_plan is None:
                raise HTTPException(404, {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'})
            # The finalized year's Soll comes from data frozen with that year, never
            # from today's ownership history: a later edit must not re-decide it (#402).
            # Snapshots frozen before the Soll was part of them (asset reports) were
            # decided with the finalized plan's undated line totals, which cannot change.
            frozen_advances = ((historical.snapshot_payload or {}).get('inputs') or {}).get('plan_advances')
            if frozen_advances is not None:
                soll = {row['owner_profile_id']: Decimal(row['plan_advance_total'])
                        for row in frozen_advances}
            else:
                soll = {str(owner): amount for owner, amount in (
                    await EconomicPlanLineRepository(self.session, self.org_id).advance_totals_per_owner(historical_plan.id)).items()}
            planned = planned_reserve_per_owner(await self.repo.plan_rows(historical_plan))
            frozen_states = {str(p.owner_profile_id): {'hausgeld': ZERO, 'reserve': ZERO, 'hausgeld_share': ZERO}
                             for p in late_payments if str(p.owner_profile_id) in soll}
            for identifier, row in frozen_cash.items():
                owner = row.get('owner_profile_id')
                payment = payment_by_id.get(identifier)
                if (owner not in frozen_states or payment is None
                        or not str(historical.period_start) <= row['date'] <= str(historical.period_end)
                        or payment.payment_type not in ('HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL')):
                    continue
                signed = payment.amount if payment.direction == 'IN' else -payment.amount
                state = frozen_states[owner]
                state['hausgeld' if payment.payment_type == 'HAUSGELD_VORSCHUSS' else 'reserve'] += signed
                if payment.payment_type == 'HAUSGELD_VORSCHUSS':
                    state['hausgeld_share'] += Decimal(row['amount'])
            new_states = {owner: state.copy() for owner, state in frozen_states.items()}
            for payment in late_payments:
                state = new_states.get(str(payment.owner_profile_id))
                if state is None:
                    continue
                signed = payment.amount if payment.direction == 'IN' else -payment.amount
                state['hausgeld' if payment.payment_type == 'HAUSGELD_VORSCHUSS' else 'reserve'] += signed
                if payment.payment_type == 'HAUSGELD_VORSCHUSS':
                    state['hausgeld_share'] += late_shares.get(str(payment.id), ZERO)
            for owner in sorted(frozen_states):
                stored = -sum((Decimal(row['amount']) for row in stored_corrections
                    if row.get('owner_profile_id') == owner
                    and str(historical.period_start) <= row['date'] <= str(historical.period_end)), ZERO)
                delta = stored - reserve_contribution_correction(
                    **new_states[owner], plan_soll=soll[owner], planned_reserve=planned.get(owner, ZERO))
                if delta:
                    late_cash += delta
                    late_deltas[owner] = late_deltas.get(owner, ZERO) + delta
                    rows.append({'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': str(historical.period_end),
                                 'amount': format(delta, '.2f'), 'owner_profile_id': owner,
                                 'reason': SPLIT_RESERVE_CORRECTION_REASON, 'correction': SPLIT_RESERVE_CORRECTION})
        for owner, (credited, own) in sorted(credited_in_full.items()):
            # What the statement credits beyond the shares received in the period itself, it caught up from a finalized year
            # counted by the assigned month (#907): shares of that year that it could not count or never saw. They sit in
            # that year's frozen ledger or came as late cash, so they leave as a late-cash row; as a contribution row they
            # would show on the statement as a reserve contribution of the payer. No more leaves than the reserve still
            # holds of the payer's shares from before the period: what the cover of that year, or its late cash above, took
            # out of them already is not taken out twice. What the credit holds below zero beyond her own cash is a credit of
            # that year taken back (a share reversed after its finalization): the Storno and the recomputed cover above
            # already book what it took out of the reserve, so it needs no row, and none that would raise the reserve; her
            # own cash left the reserve by the contribution row above whatever the take-back nets against it.
            carried = credited - own
            if carried > ZERO:
                held = sum((p.amount if p.direction == 'IN' else -p.amount for p in payment_by_id.values()
                            if p.payment_type == 'RUECKLAGENANTEIL' and str(p.owner_profile_id) == owner
                            and p.value_date < run.period_start), ZERO)
                held += sum((Decimal(row['amount']) for row in stored_corrections if row.get('owner_profile_id') == owner), ZERO)
                carried = min(carried, max(held + late_deltas.get(owner, ZERO), ZERO))
                if carried:
                    late_cash -= carried
                    rows.append({'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': str(run.period_end),
                                 'amount': format(-carried, '.2f'), 'owner_profile_id': owner,
                                 'reason': FORMER_OWNER_CORRECTION_REASON, 'correction': SPLIT_RESERVE_CORRECTION})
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
        return {**reserve_totals(opening, contributions, withdrawals, overrides, late_cash),
                'planned_contributions_total': format(money(plan.reserve_contribution_total), '.2f') if plan else None,
                'economic_plan_id': str(plan.id) if plan else None, 'economic_plan_sha256': plan.snapshot_sha256 if plan else None,
                'booking_basis': 'CASH', 'frozen': False,
                'unlinked_payment_ids': unlinked,
                'opening_source_run_id': str(prior.id) if prior else None,
                'entries': sorted(rows, key=lambda row: (row['date'], created_at.get(row.get('id') or row.get('payment_id'), ''),
                    row.get('id') or row.get('payment_id', ''), row['kind'], row.get('unit_id', ''), row.get('owner_profile_id', '')))}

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
        ledger = await self.read(run)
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
        if (await self.read(run))['frozen']:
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
        """The refusal of a counter-entry of `amount` for an Entnahme- or Sonstige Korrektur, None where it keeps the funding in bounds.

        The net funding of the cost chain (`reserve_funded_amount`, which counts the entries of every run) does not fall below
        0,00 EUR, so that a positive Sonstige Korrektur that relies on an Entnahmekorrektur or a negative one is taken back
        first, and does not rise above the gross amount the entry was checked against (`take_back_gross_limit`: the larger of the
        item it names and the item that counts now). `guard_reserve_ledger()` decides the same with the same codes.
        """
        funded = await self.repo.funded_amount(original.cost_entry_id)
        delta = -amount if original.component == 'ADJUSTMENT' else amount
        if funded + delta < ZERO:
            return {'code': 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS',
                'message': f'Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs ({_euro(-(funded + delta))}) '
                    'übersteigen die verbleibenden Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.'}
        gross = await self.repo.take_back_gross_limit(original.cost_entry_id) if delta > ZERO else None
        if gross is not None and funded + delta > gross:
            return {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED',
                'message': f'Die Rücknahme ist nicht möglich: Sie können diesem Kostenbeleg noch höchstens {_euro(gross - funded)} '
                    'als Rücklagenentnahme zuordnen.'}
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
        ledger = await self.read(run)
        fields = {'reserve_opening_balance': ('OPENING', 'opening_balance')}
        for field, (component, total) in fields.items():
            value = getattr(values, field, None)
            if value is None:
                continue
            delta = money(value) - Decimal(ledger[total])
            if not delta:
                continue
            if ledger['frozen'] and component == 'OPENING':
                raise HTTPException(409, {'code': 'RESERVE_PERIOD_FINALIZED', 'message': 'Die Rücklage dieses Zeitraums ist finalisiert.'})
            reason = values.reserve_override_reason
            if not reason or not reason.strip():
                raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED', 'message': 'Manuelle Rücklagenwerte benötigen eine Begründung.'})
            await self.add(run, component, delta, reason)
            ledger = await self.read(run)
        return ledger
