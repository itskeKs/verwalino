"""Current authorized exception attention and immutable historical receipts."""
from datetime import datetime
import uuid
from fastapi import HTTPException
from itsdangerous import BadData,URLSafeTimedSerializer
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.core.config import settings
from app.services.intake_service import IntakeService

EVENT_FIELDS='id,case_id,previous_event_id,revision_number,action,resolution_state,workflow_state,claimant_id,snoozed_until,reason,actor_id,dependency_id,context_decision_id,duplicate_dependency_id,duplicate_comparison_id,completion_id,created_at'
CASE_SOURCE='''exception_case c JOIN accounting_scope s ON s.organization_id=c.organization_id AND s.id=c.scope_id
  JOIN LATERAL (SELECT * FROM exception_case_event e WHERE e.organization_id=c.organization_id AND e.case_id=c.id ORDER BY revision_number DESC LIMIT 1) e ON true CROSS JOIN LATERAL (SELECT exception_completion_state(c.organization_id,c.id) AS value) state'''
WORKFLOW="state.value->>'workflow_state'"
CASE_FIELDS=f'''c.id,c.document_ref_id,c.logical_document_id,c.extraction_revision_id,c.scope_id,c.cause,c.created_at,
  s.label AS scope_label,s.scope_type,e.id AS revision_id,e.revision_number,state.value->>'resolution_state' AS resolution_state,{WORKFLOW} AS workflow_state,
  state.value->>'completion_id' AS completion_id,(state.value->>'completion_changed')::boolean AS completion_changed,
  e.claimant_id,e.snoozed_until,e.context_decision_id,e.created_at AS updated_at,
  (SELECT count(*) FROM exception_dependency d WHERE d.organization_id=c.organization_id AND d.case_id=c.id) AS dependency_count,
  (SELECT count(*) FROM duplicate_exception_dependency d WHERE d.organization_id=c.organization_id AND d.case_id=c.id) AS duplicate_dependency_count,
  exception_case_work_access(c.organization_id,c.id) AS can_work'''


class ExceptionService(IntakeService):
    async def completion_preview(self,target):
        return await self.call('SELECT exception_completion_preview(:org,:target)',target=target)

    async def completion(self,target,receipt):
        row=(await self.db.execute(text('''SELECT c.id,c.case_id,c.expected_event_id,c.policy,c.basis_digest,c.dispositions,c.comparisons,c.member_count,c.actor_id,c.reason,c.completion_reviewed,c.created_at,
          (SELECT jsonb_agg((to_jsonb(m)-ARRAY['organization_id','case_id','completion_id'])||jsonb_build_object('source_document_id',a.source_document_id,'primary_cost_id',a.primary_cost_id,'cost_count',a.cost_count)||CASE WHEN m.replacement_head_id IS NOT NULL THEN jsonb_build_object('replacement',jsonb_build_object(
              'allocation_head_id',h.id,'replacement_receipt_id',m.replacement_receipt_id,'source_document_id',h.source_document_id,'primary_cost_id',h.primary_cost_id,'cost_count',h.cost_count)) ELSE '{}'::jsonb END ORDER BY m.logical_document_id)
            FROM exception_completion_member m JOIN allocation_set a ON a.organization_id=m.organization_id AND a.id=m.allocation_set_id LEFT JOIN allocation_set h ON h.organization_id=m.organization_id AND h.id=m.replacement_head_id WHERE m.organization_id=c.organization_id AND m.completion_id=c.id) AS members
          FROM exception_completion c WHERE c.organization_id=:org AND c.case_id=:target AND c.id=:receipt'''),
          {'org':self.auth.organization_id,'target':target,'receipt':receipt})).mappings().first()
        if row is None:raise HTTPException(404,'Abschlussnachweis nicht gefunden oder nicht zugänglich.')
        return dict(row)

    async def complete(self, target, body, key, expected):
        created = await self.call(
            'SELECT create_exception_completion(:org,:target,:expected,:request,:preview,:reason,:ack)',
            target=target, expected=expected, request=key,
            preview=body.preview_digest, reason=body.reason, ack=body.completion_reviewed
        )
        # Run the deferred seal before FastAPI starts the response, without
        # committing or losing the request's transaction-local tenant context.
        try:
            await self.db.execute(text('SET CONSTRAINTS seal_exception_completion IMMEDIATE'))
            await self.db.execute(text('SET CONSTRAINTS seal_exception_completion DEFERRED'))
        except DBAPIError as exc:
            if getattr(exc.orig, 'sqlstate', None) == '23514':
                raise HTTPException(
                    422,
                    'Die Abschlussnachweise passen nicht zum aktuellen Stand. Bitte laden Sie die Seite neu und prüfen Sie die Grundlage.',
                ) from None
            raise
        return await self.completion(target, created)

    async def detail(self,target):
        row=(await self.db.execute(text(f'SELECT {CASE_FIELDS} FROM {CASE_SOURCE} WHERE c.organization_id=:org AND c.id=:target'),
            {'org':self.auth.organization_id,'target':target})).mappings().first()
        if row is None:raise HTTPException(404,'Klärungsfall nicht gefunden oder nicht zugänglich.')
        return dict(row)

    async def listing(self,workflow,limit,cursor):
        signer=URLSafeTimedSerializer(settings.session_secret,salt='hv-exceptions-v1')
        context=[str(self.auth.organization_id),str(self.auth.user_id),workflow]
        before_time=before_id=None
        if cursor:
            try:
                payload=signer.loads(cursor,max_age=86400)
                if not isinstance(payload,dict) or payload.get('context')!=context:raise ValueError()
                before_time=datetime.fromisoformat(payload['time']);before_id=uuid.UUID(payload['id'])
                if before_time.tzinfo is None:raise ValueError()
            except (BadData,ValueError,TypeError,KeyError):raise HTTPException(422,'Die Liste kann an dieser Stelle nicht fortgesetzt werden. Bitte laden Sie die Liste neu.') from None
        rows=(await self.db.execute(text(f'''SELECT {CASE_FIELDS} FROM {CASE_SOURCE} WHERE c.organization_id=:org
          AND (CAST(:workflow AS text) IS NULL OR {WORKFLOW}=:workflow)
          AND (CAST(:before_time AS timestamptz) IS NULL OR (c.created_at,c.id)<(:before_time,:before_id))
          ORDER BY c.created_at DESC,c.id DESC LIMIT :take'''),
          {'org':self.auth.organization_id,'workflow':workflow,'before_time':before_time,'before_id':before_id,'take':limit+1})).mappings().all()
        cursor=None
        if len(rows)>limit:
            rows=rows[:limit];last=rows[-1]
            cursor=signer.dumps({'context':context,'time':last['created_at'].isoformat(),'id':str(last['id'])})
        return {'items':[dict(row) for row in rows],'next_cursor':cursor}

    async def history(self,target,before,limit,dependencies=False):
        await self.detail(target)
        fields=','.join('e.'+field for field in EVENT_FIELDS.split(','))
        source='exception_case_event e'
        if dependencies:
            fields='d.id,d.case_id,d.assignment_proposal_id,d.extraction_revision_id,d.cause,d.created_at,e.revision_number,p.revision_number AS proposal_revision_number,p.reason AS proposal_reason'
            source+=' JOIN exception_dependency d ON d.organization_id=e.organization_id AND d.id=e.dependency_id AND d.case_id=e.case_id JOIN assignment_proposal p ON p.organization_id=d.organization_id AND p.id=d.assignment_proposal_id'
        rows=(await self.db.execute(text(f'''SELECT {fields} FROM {source} WHERE e.organization_id=:org AND e.case_id=:target
          AND (CAST(:before AS integer) IS NULL OR e.revision_number<:before) ORDER BY e.revision_number DESC LIMIT :take'''),
          {'org':self.auth.organization_id,'target':target,'before':before,'take':limit+1})).mappings().all()
        return {'items':[dict(row) for row in rows[:limit]],'next_before_revision':rows[limit-1]['revision_number'] if len(rows)>limit else None}

    async def duplicate_dependencies(self,target,before,limit):
        await self.detail(target)
        rows=(await self.db.execute(text("""SELECT d.id,d.case_id,d.scope_id,d.anchor_review_id,d.reference_review_id,
          d.anchor_document_ref_id,d.anchor_logical_id,d.anchor_extraction_id,d.reference_document_ref_id,d.reference_logical_id,d.reference_extraction_id,
          d.evidence,d.created_at,e.revision_number,a.seller_name AS anchor_seller_name,a.document_number AS anchor_document_number,
          b.seller_name AS reference_seller_name,b.document_number AS reference_document_number,
          (SELECT to_jsonb(c)-ARRAY['organization_id','request_key','request_digest'] FROM duplicate_comparison c
            WHERE c.organization_id=d.organization_id AND c.scope_id=d.scope_id
              AND ((c.subject_review_id=d.anchor_review_id AND c.reference_review_id=d.reference_review_id)
                OR (c.subject_review_id=d.reference_review_id AND c.reference_review_id=d.anchor_review_id))
            ORDER BY c.revision_number DESC LIMIT 1) AS latest_exact_comparison
          FROM duplicate_exception_dependency d JOIN exception_case_event e ON e.organization_id=d.organization_id
            AND e.case_id=d.case_id AND e.duplicate_dependency_id=d.id AND e.action='duplicate_evidence_added'
          JOIN invoice_review_revision a ON a.organization_id=d.organization_id AND a.id=d.anchor_review_id
          JOIN invoice_review_revision b ON b.organization_id=d.organization_id AND b.id=d.reference_review_id
          WHERE d.organization_id=:org AND d.case_id=:target AND (CAST(:before AS integer) IS NULL OR e.revision_number<:before)
          ORDER BY e.revision_number DESC LIMIT :take"""),
          {'org':self.auth.organization_id,'target':target,'before':before,'take':limit+1})).mappings().all()
        return {'items':[dict(row) for row in rows[:limit]],'next_before_revision':rows[limit-1]['revision_number'] if len(rows)>limit else None}

    async def append(self,target,body,key,expected):
        created=await self.call('SELECT append_exception_event(:org,:target,:expected,:request,:verb,:reason,:until_time)',
            target=target,expected=expected,request=key,verb=body.action,reason=body.reason,until_time=body.snoozed_until)
        row=(await self.db.execute(text(f'SELECT {EVENT_FIELDS} FROM exception_case_event WHERE organization_id=:org AND id=:id'),
            {'org':self.auth.organization_id,'id':created})).mappings().first()
        if row is None:raise HTTPException(404,'Klärungsfall nicht gefunden oder nicht zugänglich.')
        return dict(row)
