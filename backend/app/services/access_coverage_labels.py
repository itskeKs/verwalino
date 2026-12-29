"""What the entries of a stored access stand are called (#1401).

A stand holds ids. The names are read when its entries are shown, with the administrator's own
session, so row-level security decides what may be named; nothing is stored in the stand and nothing
is granted. A record the session cannot read has no name. Originals are called by type, upload day
and property: their titles and file names are source content. Team members are not named here, the
page has the users list.
"""
import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.accounting_scope import AccountingScope
from app.models.agenda_item import AgendaItem
from app.models.approved_fact_source import ApprovedFactSource
from app.models.bank_account import BankAccount
from app.models.cost_entry import CostEntry
from app.models.coverage_declaration import CoverageDeclaration
from app.models.declaration_candidate import DeclarationCandidate, DeclarationCandidateEvidence, DeclarationCandidateIssue
from app.models.declaration_import import (DeclarationExtractionRun, DeclarationImport, DeclarationImportDocument,
                                           DeclarationImportPass, DeclarationQueueRequest)
from app.models.dunning_notice import DunningNotice
from app.models.economic_plan import EconomicPlan
from app.models.economic_plan_line import EconomicPlanLine
from app.models.intake_original import IntakeOriginal
from app.models.invoice_document import InvoiceDocument
from app.models.invoice_processing_attempt import InvoiceProcessingAttempt
from app.models.lease_agreement import LeaseAgreement
from app.models.management_mandate import ManagementMandate
from app.models.mandate_document import MandateDocument
from app.models.owner_profile import OwnerProfile
from app.models.owners_meeting import OwnersMeeting
from app.models.ownership_history import OwnershipHistory
from app.models.payment import Payment
from app.models.person import Person
from app.models.property import Property
from app.models.property_assignment import PropertyAssignment
from app.models.property_document import PropertyDocument
from app.models.property_document_relation import PropertyDocumentRelation
from app.models.property_knowledge_query_run import PropertyKnowledgeQueryRun
from app.models.property_legal_reference import PropertyLegalReference
from app.models.property_rule import PropertyRule, PropertyRuleRelation, PropertyRuleSource
from app.models.resolution import Resolution
from app.models.resolution_register_entry import ResolutionRegisterEntry
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.models.tenant_profile import TenantProfile
from app.models.unit import Unit
from app.models.vendor import Vendor
from app.repositories.person_repo import person_name

BERLIN = ZoneInfo('Europe/Berlin')
MANAGEMENT = {'MIET': 'Mietobjekt', 'WEG': 'WEG', 'SEV': 'SEV', 'MISCH': 'Mischobjekt'}
ACCOUNTS = {'LAUFEND': 'Laufendes Konto', 'RUECKLAGE': 'Rücklage', 'KAUTION': 'Kaution'}
RUNS = {'BK_MIETER': 'Betriebskostenabrechnung', 'WEG_JAHRESABRECHNUNG': 'WEG-Jahresabrechnung',
        'VERMOEGENSBERICHT': 'Vermögensbericht'}
DOCUMENTS = {'DECLARATION': 'Teilungserklärung', 'AMENDMENT': 'Nachtrag', 'ANNEX': 'Anlage', 'OTHER': 'Weitere Unterlage'}
MANDATE_DOCUMENTS = {'VERWALTERVERTRAG': 'Verwaltervertrag', 'BANKKONTO': 'Bankkonto-Unterlagen', 'VOLLMACHT': 'Vollmacht',
                     'VERSICHERUNG': 'Versicherung', 'SONSTIGES': 'Sonstiges'}

# A record without a name of its own is called as the record it belongs to: kind -> (model, column, that record's kind).
BELONGS_TO = {
    'settlement_line': (SettlementLine, 'settlement_run_id', 'settlement_run'),
    'economic_plan_line': (EconomicPlanLine, 'economic_plan_id', 'economic_plan'),
    'coverage_declaration': (CoverageDeclaration, 'property_id', 'property'),
    'declaration_import_document': (DeclarationImportDocument, 'import_id', 'declaration_import'),
    'declaration_queue_request': (DeclarationQueueRequest, 'import_id', 'declaration_import'),
    'declaration_candidate': (DeclarationCandidate, 'import_id', 'declaration_import'),
    'declaration_candidate_evidence': (DeclarationCandidateEvidence, 'import_id', 'declaration_import'),
    'declaration_candidate_issue': (DeclarationCandidateIssue, 'import_id', 'declaration_import'),
    'declaration_extraction_run': (DeclarationExtractionRun, 'import_id', 'declaration_import'),
    'declaration_import_pass': (DeclarationImportPass, 'declaration_extraction_run_id', 'declaration_extraction_run'),
    'invoice_processing_attempt': (InvoiceProcessingAttempt, 'document_id', 'invoice_document'),
    'property_knowledge_query_run': (PropertyKnowledgeQueryRun, 'property_id', 'property'),
    'property_legal_reference': (PropertyLegalReference, 'property_id', 'property'),
    'property_assignment': (PropertyAssignment, 'property_id', 'property'),
    'property_document_relation': (PropertyDocumentRelation, 'property_id', 'property'),
    'property_rule': (PropertyRule, 'property_id', 'property'),
    'property_rule_relation': (PropertyRuleRelation, 'property_id', 'property'),
    'property_rule_source': (PropertyRuleSource, 'property_id', 'property'),
    'approved_fact_source': (ApprovedFactSource, 'property_id', 'property'),
}


def _of(parent, key, child):
    return and_(parent.organization_id == child.organization_id, parent.id == key)


def _person(model, profile, key):
    """The joins to the person behind a profile of `model`, and that person's name."""
    person = aliased(Person)
    return [(profile, _of(profile, key, model)), (person, _of(person, profile.person_id, profile))], person_name(person).label


def _property(model, key=None):
    return [(Property, _of(Property, model.property_id if key is None else key, model))]


def _unit(model):
    return [(Unit, _of(Unit, model.unit_id, model)), (Property, _of(Property, Unit.property_id, Unit))]


def _meeting(model):
    return [(OwnersMeeting, _of(OwnersMeeting, model.meeting_id, model)), *_property(OwnersMeeting)]


def _named(kind):
    """(model, joins, parts) of a kind with a name of its own; a part is a column, alone or behind its lead words."""
    if kind == 'property':
        return Property, [], [Property.name]
    if kind == 'unit':
        return Unit, _property(Unit), [Property.name, ('Einheit ', Unit.number)]
    if kind == 'person':
        return Person, [], [person_name(Person).label]
    if kind in ('owner_profile', 'tenant_profile', 'vendor'):
        model = {'owner_profile': OwnerProfile, 'tenant_profile': TenantProfile, 'vendor': Vendor}[kind]
        person = aliased(Person)
        return model, [(person, _of(person, model.person_id, model))], [person_name(person).label]
    if kind == 'accounting_scope':
        return AccountingScope, _property(AccountingScope), [AccountingScope.label, Property.name]
    if kind == 'bank_account':
        return BankAccount, _property(BankAccount), [
            BankAccount.label, case(ACCOUNTS, value=BankAccount.account_type), Property.name]
    if kind == 'payment':
        tenant_joins, tenant = _person(Payment, TenantProfile, Payment.tenant_profile_id)
        owner_joins, owner = _person(Payment, OwnerProfile, Payment.owner_profile_id)
        return Payment, [*tenant_joins, *owner_joins, *_property(Payment)], [
            case({'IN': 'Eingang', 'OUT': 'Ausgang'}, value=Payment.direction), Payment.value_date, Payment.amount,
            tenant, owner, Property.name]
    if kind == 'cost_entry':
        vendor_joins, vendor = _person(CostEntry, Vendor, CostEntry.vendor_id)
        return CostEntry, [*vendor_joins, *_property(CostEntry)], [
            ('Rechnung vom ', CostEntry.invoice_date), CostEntry.gross_amount, vendor, Property.name]
    if kind == 'settlement_run':
        period = (func.to_char(SettlementRun.period_start, 'DD.MM.YYYY') + ' – '
                  + func.to_char(SettlementRun.period_end, 'DD.MM.YYYY'))
        return SettlementRun, [(Unit, _of(Unit, SettlementRun.unit_id, SettlementRun)), *_property(SettlementRun)], [
            case(RUNS, value=SettlementRun.run_type), period, Property.name, ('Einheit ', Unit.number)]
    if kind == 'economic_plan':
        return EconomicPlan, _property(EconomicPlan), [EconomicPlan.plan_year, Property.name]
    if kind in ('lease_agreement', 'ownership_history'):
        model, profile, key = ((LeaseAgreement, TenantProfile, LeaseAgreement.tenant_profile_id) if kind == 'lease_agreement'
                               else (OwnershipHistory, OwnerProfile, OwnershipHistory.owner_profile_id))
        joins, name = _person(model, profile, key)
        return model, [*joins, *_unit(model)], [name, Property.name, ('Einheit ', Unit.number), ('ab ', model.valid_from)]
    if kind == 'management_mandate':
        return ManagementMandate, [], [
            ManagementMandate.label,
            case(MANAGEMENT, value=ManagementMandate.mandate_type, else_='Unbekannte Verwaltungsart'), ('ab ', ManagementMandate.start_date)]
    if kind == 'dunning_notice':
        tenant_joins, tenant = _person(DunningNotice, TenantProfile, DunningNotice.tenant_profile_id)
        owner_joins, owner = _person(DunningNotice, OwnerProfile, DunningNotice.owner_profile_id)
        return DunningNotice, [*tenant_joins, *owner_joins, *_unit(DunningNotice)], [
            ('Stufe ', DunningNotice.level), DunningNotice.issue_date, tenant, owner, Property.name, ('Einheit ', Unit.number)]
    if kind == 'owners_meeting':
        return OwnersMeeting, _property(OwnersMeeting), [OwnersMeeting.meeting_date, Property.name]
    if kind == 'agenda_item':
        return AgendaItem, _meeting(AgendaItem), [('TOP ', AgendaItem.item_number), OwnersMeeting.meeting_date, Property.name]
    if kind == 'resolution':
        return Resolution, [(AgendaItem, _of(AgendaItem, Resolution.agenda_item_id, Resolution)), *_meeting(Resolution)], [
            ('TOP ', AgendaItem.item_number), OwnersMeeting.meeting_date, Property.name]
    if kind == 'resolution_register_entry':
        return ResolutionRegisterEntry, _property(ResolutionRegisterEntry), [
            ('Nr. ', ResolutionRegisterEntry.sequence_number), ResolutionRegisterEntry.resolution_date, Property.name]
    if kind == 'property_document':
        return PropertyDocument, _property(PropertyDocument), [
            case(DOCUMENTS, value=PropertyDocument.doc_type), ('hochgeladen am ', PropertyDocument.created_at), Property.name]
    if kind == 'invoice_document':
        return InvoiceDocument, [(CostEntry, _of(CostEntry, InvoiceDocument.cost_entry_id, InvoiceDocument)), *_property(CostEntry)], [
            ('Hochgeladen am ', InvoiceDocument.created_at), Property.name]
    if kind == 'mandate_document':
        return MandateDocument, [], [
            case(MANDATE_DOCUMENTS, value=MandateDocument.doc_type), ('hochgeladen am ', MandateDocument.created_at)]
    if kind == 'declaration_import':
        target = func.coalesce(DeclarationImport.applied_property_id, DeclarationImport.target_property_id)
        return DeclarationImport, _property(DeclarationImport, target), [
            ('Import vom ', DeclarationImport.created_at), Property.name]
    if kind == 'intake_original':
        return IntakeOriginal, [], [('Eingegangen am ', IntakeOriginal.created_at)]
    return None


def _text(value) -> str:
    if isinstance(value, datetime):
        return value.astimezone(BERLIN).strftime('%d.%m.%Y, %H:%M')
    if isinstance(value, date):
        return value.strftime('%d.%m.%Y')
    if isinstance(value, Decimal):
        return f'{value:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.') + ' €'
    return str(value)


async def record_names(db: AsyncSession, org_id: uuid.UUID,
                       records: set[tuple[str, uuid.UUID]]) -> dict[tuple[str, uuid.UUID], str]:
    """The names of the `(kind, id)` records that this session can read."""
    wanted = defaultdict(set)
    for kind, record in records:
        wanted[kind].add(record)
    names = {}
    for kind, ids in wanted.items():
        if kind in BELONGS_TO:
            model, column, parent = BELONGS_TO[kind]
            rows = (await db.execute(select(model.id, getattr(model, column)).where(
                model.organization_id == org_id, model.id.in_(ids)))).all()
            found = await record_names(db, org_id, {(parent, key) for _, key in rows if key is not None})
            names.update({(kind, record): found[parent, key] for record, key in rows if (parent, key) in found})
        elif source := _named(kind):
            model, joins, parts = source
            parts = [part if isinstance(part, tuple) else ('', part) for part in parts]
            query = select(model.id, *[column.label(f'part_{index}') for index, (_, column) in enumerate(parts)])
            query = query.select_from(model)
            for joined, on in joins:
                query = query.outerjoin(joined, on)
            rows = (await db.execute(query.where(model.organization_id == org_id, model.id.in_(ids)))).all()
            for record, *values in rows:
                name = ' · '.join(lead + _text(value) for (lead, _), value in zip(parts, values) if value not in (None, ''))
                if name:
                    names[kind, record] = name
    return names
