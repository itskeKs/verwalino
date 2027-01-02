"""Exact calculation context; visibility alone must never define financial totals."""
from contextlib import asynccontextmanager

from fastapi import HTTPException
from sqlalchemy import exists, select, text

from app.core.rbac import ScopeCapability
from app.core.tenant import AuthContext
from app.models.accounting_scope import AccountingScopeBinding
from app.models.bank_account import BankAccount
from app.repositories.property_repo import PropertyRepository
from app.repositories.pagination import german_order
from app.repositories.mandate_repo import MandateRepository
from app.repositories.payment_repo import SCOPE_REQUIRED_MESSAGE
from app.services.authorization_service import AuthorizationService


class ScopeRequired(HTTPException):
    """An unscoped read that a special levy of its organization refuses: only a scope can select the view."""

    def __init__(self):
        super().__init__(409, SCOPE_REQUIRED_MESSAGE)


class FinancialScopeService:
    def __init__(self, session, org_id, user_id):
        self.session, self.org_id, self.user_id = session, org_id, user_id

    @asynccontextmanager
    async def using(self, subject, *, capability=ScopeCapability.READ, computation=False):
        """Temporarily select a source context for an aggregate/list item.

        On failure the ambient request rolls back; do not issue further SQL in
        a possibly aborted transaction. Successful reads restore their context.
        """
        previous = await self.session.scalar(text(
            "SELECT COALESCE(current_setting('app.current_scope_id',true),'')"))
        scope_id = await self.enter(subject, capability=capability, computation=computation)
        yield scope_id
        await self.session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"),
            {'scope': previous})

    async def unclassified_refusal(self, property_id):
        """The 409 for a scope whose property still has unclassified financial inputs.

        An unclassified bank account is named, ended ones included: ending an account
        does not classify it and its bookings stay part of the property. Any other
        unclassified input gets the plain statement. The lookup runs without the
        calculation context, which hides every row outside the scope; the refused
        request rolls back, so clearing it here changes nothing.
        """
        await self.session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        labels = (await self.session.scalars(select(BankAccount.label).where(
            BankAccount.organization_id == self.org_id, BankAccount.property_id == property_id,
            ~exists().where(AccountingScopeBinding.organization_id == BankAccount.organization_id,
                            AccountingScopeBinding.bank_account_id == BankAccount.id),
        ).order_by(german_order(BankAccount.label), BankAccount.id))).all()
        if not labels:
            return HTTPException(409, {'code': 'SCOPE_INPUTS_UNCLASSIFIED', 'message':
                'Für dieses Objekt gibt es noch Zahlungen, Kosten, Abrechnungen oder Wirtschaftspläne ohne Abrechnungskreis. '
                'Prüfen Sie diese unter „Berechtigungen“ → „Bestand prüfen“, bevor dieser Abrechnungskreis berechnet wird.'})
        more = len(labels) - 1
        action = 'unter „Bankkonten“ einen Abrechnungskreis zu (nur Inhaber/Admin); danach kann dieser Abrechnungskreis berechnet werden.'
        if more == 0:
            message = f'Das Bankkonto „{labels[0]}“ hat noch keinen Abrechnungskreis. Ordnen Sie ihm {action}'
        else:
            others = 'ein weiteres Bankkonto' if more == 1 else f'{more} weitere Bankkonten'
            message = f'Das Bankkonto „{labels[0]}“ und {others} haben noch keinen Abrechnungskreis. Ordnen Sie ihnen {action}'
        return HTTPException(409, {'code': 'SCOPE_ACCOUNT_UNCLASSIFIED', 'message': message})

    async def unclassified_refusal_for(self, subject, operation):
        """The refusal that names the unclassified inputs of the scope of `subject`, only when they alone refused it, else None.

        The database refuses a computation with one code for every missing authority
        (`require_computation_authority`, migration 0115). The unclassified inputs are the reason only
        when every other condition of that function holds, so the same conditions are asked here: a role
        or a missing right on the scope, missing property sources or disclosure, and a paused organization
        keep their earlier answer and give out no account name.
        """
        scope_id = await self.session.scalar(select(AccountingScopeBinding.scope_id).where(
            AccountingScopeBinding.organization_id == self.org_id,
            getattr(AccountingScopeBinding, subject.__tablename__ + '_id') == subject.id))
        if scope_id is None or not await self.session.scalar(text(
                "SELECT COALESCE(scope_actor_role(:org) IN ('OWNER_ADMIN','CLERK'),false)"
                ' AND financial_scope_access(:org,:kind,:target,:capability)'
                ' AND property_financial_source_access(:org,:property)'
                " AND property_financial_disclosure_access(:org,:property,'read')"
                " AND property_source_security_mode(:org) IS DISTINCT FROM 'PAUSED'"
                ' AND NOT scope_financial_inputs_classified(:org,:scope)'),
                {'org': self.org_id, 'kind': subject.__tablename__, 'target': subject.id, 'property': subject.property_id,
                 'capability': 'approve' if operation == 'finalize' else 'prepare', 'scope': scope_id}):
            return None
        return await self.unclassified_refusal(subject.property_id)

    async def lock_inputs(self):
        # Stable order: scope ACL, financial sources, then financial row locks.
        await self.session.execute(text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:key,0))"),
            {'key': f'scope-acl:{self.org_id}'})
        await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {'key': f'financial-inputs:{self.org_id}'})

    async def select_read_scope(self, scope_id=None, *, lease_id=None, owner_id=None, property_id=None):
        """Install one live, complete read context; omitted means legacy only.

        An unscoped read that concerns exactly one lease, one owner or one property names it (`lease_id`,
        `owner_id`, `property_id`): a special levy of the organization then refuses it only where classified
        data refuses it, and a property only where it has an accounting scope that could be selected.
        """
        await self.lock_inputs()
        selected = await self.session.scalar(text("SELECT NULLIF(current_setting('app.current_scope_id',true),'')::uuid"))
        if selected is not None and scope_id is not None and selected != scope_id:
            raise HTTPException(409, 'Der gewählte Abrechnungskreis weicht vom Abrechnungskreis der zugrunde liegenden Finanzdaten ab.')
        scope_id = scope_id or selected
        if scope_id is None:
            await self.require_report_sources(None, lease_id=lease_id, owner_id=owner_id, property_id=property_id)
            return None
        sphere = await AuthorizationService(self.session,
            AuthContext(self.user_id, self.org_id, 'live database role required')).require(scope_id, ScopeCapability.READ)
        await self.session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(scope_id)})
        if not await self.session.scalar(text('SELECT scope_financial_inputs_classified(:org,:scope)'),
                {'org': self.org_id, 'scope': scope_id}):
            raise await self.unclassified_refusal(sphere.property_id)
        await self.require_report_sources(scope_id)
        return sphere

    async def report_sources_open(self, scope_id, capability=ScopeCapability.READ, *, lease_id=None, owner_id=None, property_id=None):
        """Whether the complete sources of a report or an export are open to the caller: the one decision of reads and exports.

        An unscoped call that concerns exactly one lease, one owner or one property names it, as `select_read_scope` does.
        """
        # The capability is a member of a closed enum and is spelled into the statement, as in every other source check.
        return bool(await self.session.scalar(
            text(f"SELECT report_scope_source_access(:org,:scope,'{capability.value}',:lease,:owner,:property)"),
            {'org': self.org_id, 'scope': scope_id, 'lease': lease_id, 'owner': owner_id, 'property': property_id}))

    async def require_report_sources(self, scope_id, *, lease_id=None, owner_id=None, property_id=None):
        if await self.report_sources_open(scope_id, lease_id=lease_id, owner_id=owner_id, property_id=property_id):
            return
        if scope_id is None and await self.levy_refuses_unscoped_read():
            raise ScopeRequired()
        raise HTTPException(404, 'Die dafür benötigten Daten sind nicht vollständig zugänglich. Bitte prüfen Sie Ihre Berechtigungen und wählen Sie, falls möglich, einen Abrechnungskreis.')

    async def levy_refuses_unscoped_read(self):
        """Whether a special levy, not hidden sources, made the unscoped source check fail.

        In preparation mode the check passes for a read without scope unless the organization holds a
        levy, which only its own scope reads completely; every other mode refuses an unscoped read by
        itself and keeps the plain 404. The classification is the definer's, so each caller of the
        organization gets the refusal that classified data already gives.
        """
        return bool(await self.session.scalar(text(
            "SELECT property_source_security_mode(:org)='PREPARATION' AND EXISTS("
            "SELECT 1 FROM property p WHERE p.organization_id=:org AND property_has_classified_finance(:org,p.id))"),
            {'org': self.org_id}))

    async def select_report_scope(self, scope_id, *, scope_type, period_start, period_end, lease_id=None, owner_id=None,
                                  property_id=None):
        """Read-only statement context, including an inherited plan context."""
        if period_start > period_end:
            raise HTTPException(422, 'Das Ende des Zeitraums darf nicht vor dem Beginn liegen.')
        sphere = await self.select_read_scope(scope_id, lease_id=lease_id, owner_id=owner_id, property_id=property_id)
        if sphere is None:
            return None
        if sphere.scope_type != scope_type:
            raise HTTPException(422, 'Die Art des gewählten Abrechnungskreises passt nicht zu dieser Auswertung.')
        if period_start < sphere.valid_from or sphere.valid_to is not None and period_end > sphere.valid_to:
            raise HTTPException(422, 'Der Zeitraum liegt nicht vollständig im Zeitraum des Abrechnungskreises.')
        return sphere

    async def prepare_new(self, subject, scope_id=None):
        await self.lock_inputs()
        mode = await self.session.scalar(text('SELECT property_source_security_mode(:org)'), {'org': self.org_id})
        if mode == 'PAUSED':
            raise HTTPException(404, 'Das Anlegen von Finanzdaten ist derzeit pausiert.')
        if not await PropertyRepository(self.session, self.org_id).exists_for_financial_creation(subject.property_id):
            raise HTTPException(404, 'Objekt nicht gefunden.')
        mandate_id = getattr(subject, 'management_mandate_id', None)
        if mandate_id is not None and await MandateRepository(self.session, self.org_id).get_by_id(mandate_id) is None:
            raise HTTPException(404, 'Mandat nicht gefunden.')
        requested_scope = None
        if scope_id is not None:
            requested_scope = await AuthorizationService(self.session,
                AuthContext(self.user_id, self.org_id, 'live database role required')).require(scope_id, ScopeCapability.PREPARE)
        selected = await self.session.scalar(text("SELECT NULLIF(current_setting('app.current_scope_id',true),'')::uuid"))
        if scope_id is not None and selected is not None and scope_id != selected:
            raise HTTPException(409, 'Der gewählte Abrechnungskreis weicht vom Abrechnungskreis der Ausgangsdaten ab. Bitte wählen Sie denselben Abrechnungskreis.')
        scope_id = scope_id or selected
        if scope_id is None:
            if mode != 'PREPARATION' or await self.session.scalar(text(
                    'SELECT property_has_classified_finance(:org,:property)'),
                    {'org': self.org_id, 'property': subject.property_id}):
                raise HTTPException(409, 'Für dieses Objekt ist ein Abrechnungskreis erforderlich. Bitte wählen Sie einen Abrechnungskreis oder ordnen Sie bei einer Korrektur zuerst den ursprünglichen Datensatz einem Abrechnungskreis zu.')
            return None
        sphere = requested_scope or await AuthorizationService(self.session, AuthContext(self.user_id, self.org_id, 'live database role required')).require(scope_id, ScopeCapability.PREPARE)
        if sphere.property_id != subject.property_id:
            raise HTTPException(422, 'Der Abrechnungskreis gehört zu einem anderen Objekt.')
        if sphere.scope_type == 'SEV':
            raise HTTPException(422, 'Für die Sondereigentumsverwaltung (SEV) sind diese Finanzfunktionen noch nicht verfügbar.')
        if hasattr(subject, 'management_mandate_id'):
            if subject.management_mandate_id is not None and subject.management_mandate_id != sphere.management_mandate_id:
                raise HTTPException(422, 'Das Mandat passt nicht zum gewählten Abrechnungskreis.')
            subject.management_mandate_id = sphere.management_mandate_id
        start = getattr(subject, 'service_period_from', getattr(subject, 'period_start', None))
        end = getattr(subject, 'service_period_to', getattr(subject, 'period_end', None))
        if start is not None and (start < sphere.valid_from or sphere.valid_to is not None and end > sphere.valid_to):
            raise HTTPException(422, 'Der Zeitraum liegt nicht vollständig im Zeitraum des Abrechnungskreises.')
        kind = subject.__tablename__
        incompatible = (kind == 'economic_plan' and sphere.scope_type != 'WEG'
            or kind == 'settlement_run' and (subject.run_type == 'BK_MIETER') == (sphere.scope_type == 'WEG')
            or kind == 'bank_account' and (sphere.scope_type == 'WEG' and subject.account_type == 'KAUTION'
                or sphere.scope_type != 'WEG' and subject.account_type == 'RUECKLAGE'))
        if incompatible:
            raise HTTPException(422, 'Die Art des gewählten Abrechnungskreises passt nicht zu diesem Bankkonto, dieser Abrechnung oder diesem Wirtschaftsplan.')
        await self.session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(scope_id)})
        unit_id = getattr(subject, 'unit_id', None)
        if unit_id is not None and not await self.session.scalar(text('SELECT unit_in_financial_context(:org,:unit)'),
                {'org': self.org_id, 'unit': unit_id}):
            raise HTTPException(422, 'Die Einheit gehört nicht zum gewählten Abrechnungskreis.')
        return sphere

    async def enter(self, subject, *, capability=ScopeCapability.READ, computation=False):
        # Keep classification stable too: setup takes this lock exclusively.
        await self.session.execute(text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:key,0))"),
            {'key': f'scope-acl:{self.org_id}'})
        kind = subject.__tablename__
        if kind not in {'bank_account', 'payment', 'cost_entry', 'settlement_run', 'economic_plan'}:
            raise ValueError('Unknown financial subject')
        if computation and not await self.session.scalar(text('SELECT property_financial_source_access(:org,:property)'),
                {'org': self.org_id, 'property': subject.property_id}):
            raise HTTPException(404, 'Sie haben keinen Zugriff auf alle Finanzquellen des Objekts.')
        scope_id = await self.session.scalar(select(AccountingScopeBinding.scope_id).where(
            AccountingScopeBinding.organization_id == self.org_id,
            getattr(AccountingScopeBinding, kind + '_id') == subject.id))
        if scope_id is None:
            if computation and await self.session.scalar(text(
                'SELECT property_has_classified_finance(:org,:property)'),
                {'org': self.org_id, 'property': subject.property_id}):
                raise HTTPException(409, 'Dieser Datensatz hat noch keinen Abrechnungskreis. Bei diesem Objekt ist die Zuordnung zu einem Abrechnungskreis vor der Berechnung erforderlich.')
            return None
        auth = AuthContext(self.user_id, self.org_id, 'live database role required')
        await AuthorizationService(self.session, auth).require(scope_id, capability)
        await self.session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(scope_id)})
        if computation:
            # Source writers share this existing lock. Acquire it before the
            # completeness check, not only later when hashing visible rows.
            await self.lock_inputs()
        if computation and not await self.session.scalar(text('SELECT scope_financial_inputs_classified(:org,:scope)'),
                {'org': self.org_id, 'scope': scope_id}):
            raise await self.unclassified_refusal(subject.property_id)
        return scope_id

    async def require_export(self, subject):
        """Copied source facts need both financial and property export rights."""
        scope_id = await self.enter(subject, capability=ScopeCapability.EXPORT)
        if scope_id is None and await self.session.scalar(text(
                'SELECT property_source_security_mode(:org)'), {'org': self.org_id}) != 'PREPARATION':
            raise HTTPException(404, 'Für den Export ist ein geprüfter Abrechnungskreis erforderlich.')
        if not await self.session.scalar(text("SELECT property_financial_disclosure_access(:org,:property,'export')"),
                {'org': self.org_id, 'property': subject.property_id}):
            raise HTTPException(404, 'Sie dürfen die Finanzdaten dieses Objekts nicht exportieren.')
