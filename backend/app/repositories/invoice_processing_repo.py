"""Tenant-scoped processing history and bounded queue queries."""
import uuid
from types import SimpleNamespace
from sqlalchemy import exists, func, or_, select, text
from app.models.invoice_model_call import REQUEST_NOT_SENT, InvoiceModelCall as Call
from app.models.invoice_processing_attempt import LEASE_EXPIRED, InvoiceProcessingAttempt as Attempt
from app.repositories.base import TenantRepository


class InvoiceProcessingRepository(TenantRepository[Attempt]):
    model = Attempt

    async def history(self, document_id):
        result = await self._session.execute(self._base_query().where(Attempt.document_id == document_id)
                                             .order_by(Attempt.attempt_no.desc()).execution_options(populate_existing=True))
        return list(result.scalars())

    async def attempts_used(self, document_id):
        """How many of the three attempts of an original are used: the one place that says it, for the restart and the claim.

        The limit bounds paid work, so an attempt counts when the ledger holds a request of it that may have left the host
        (a row that is not settled as ``REQUEST_NOT_SENT``) or when its worker was lost (its lease ran out), which keeps the
        automatic claims bounded. An attempt that ended without any request (the provider was unreachable, the AI was not
        set up, a confirmation, model or key was missing, the budget was reached first) uses none.
        """
        sent = exists().where(Call.organization_id == Attempt.organization_id, Call.attempt_id == Attempt.id,
                              Call.error_code.is_distinct_from(REQUEST_NOT_SENT))
        return await self._session.scalar(select(func.count()).select_from(Attempt).where(
            Attempt.organization_id == self._org_id, Attempt.document_id == document_id,
            or_(Attempt.error_code == LEASE_EXPIRED, sent)))

    async def queue_count_locked(self):
        # Whole-tenant admission must include jobs hidden by source RLS.
        return await self._session.scalar(text('SELECT invoice_queue_count(:org)'), {'org': self._org_id})

    async def principal_metadata(self, attempt_id=None):
        """Only immutable principal and fence metadata cross the scheduling boundary."""
        row = await self._session.scalar(text('SELECT invoice_queue_metadata(:org,:attempt)'),
                                         {'org': self._org_id, 'attempt': attempt_id})
        return SimpleNamespace(**{key: uuid.UUID(value) if value else None for key, value in row.items()}) if row else None
