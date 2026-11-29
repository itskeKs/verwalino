"""A receipt successor may sit on any later item of the correction chain (issue #947).

``guard_invoice_custody()`` (0082, re-read by 0109) lets a new receipt version move to another cost item only when that
item is the direct correction of the previous version's cost item (``c.superseded_by_id = NEW.cost_entry_id``). A
correction of a confirmed cost item is a manual cost item that needs no receipt to be confirmed, so the correction can
be confirmed while the receipt still hangs on the original, and be corrected again. The open end of that chain is then
two or more steps away from the receipt, and every route to it was refused with ``Invoice successor must retain cost or
its correction``: the receipt could not be attached to any cost item.

The service now follows ``superseded_by_id`` to the last item of the chain and attaches the new version there
(``InvoiceDocumentService._correction_end``). This revision widens the one condition the trigger checks, and nothing
else: the new version's cost item must be the previous version's cost item or a LATER item of the chain that starts at
it, found by following ``superseded_by_id`` from the previous cost item inside the same organization. An item of
another chain, an earlier item of the same chain, an unrelated cost item and a cost item of another organization are
refused as before; the chain walk keeps the organization filter itself because the function runs with row security
off. ``UNION`` (not ``UNION ALL``) makes a pointer cycle end the walk instead of looping. The condition does not look
at the status of the items, as before: whether the destination may take a receipt is decided by the service.

The function is replaced in place: ``CREATE OR REPLACE`` keeps its owner, ``SECURITY DEFINER``, ``search_path``,
``row_security = off`` and its ACL (0211 closed EXECUTE for everyone but the owner), the trigger is untouched, and
nothing is stored or changed in a table. The trigger checks a successor only when it is inserted, so ``downgrade()``
restores the previous body without touching any row: versions that were attached past a confirmed correction stay
where they are.

Revision ID: 0213
Revises: 0212
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0213"
down_revision: Union[str, None] = "0212"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The condition of 0082 that lets a successor move to the direct correction of the previous cost item.
DIRECT = """AND NOT EXISTS(SELECT 1 FROM public.cost_entry c WHERE c.organization_id=NEW.organization_id
            AND c.id=previous.cost_entry_id AND c.superseded_by_id=NEW.cost_entry_id) THEN"""
# The same condition for any later item of the chain.
CHAIN = """AND NOT EXISTS(WITH RECURSIVE chain(id) AS (
              SELECT c.superseded_by_id FROM public.cost_entry c WHERE c.organization_id=NEW.organization_id
                AND c.id=previous.cost_entry_id AND c.superseded_by_id IS NOT NULL
              UNION
              SELECT c.superseded_by_id FROM chain JOIN public.cost_entry c ON c.id=chain.id
                WHERE c.organization_id=NEW.organization_id AND c.superseded_by_id IS NOT NULL)
            SELECT 1 FROM chain WHERE chain.id=NEW.cost_entry_id) THEN"""


def _replace(before: str, after: str) -> None:
    definition = op.get_bind().scalar(text("SELECT pg_get_functiondef('public.guard_invoice_custody()'::regprocedure)"))
    assert definition.count(before) == 1
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    _replace(DIRECT, CHAIN)


def downgrade() -> None:
    _replace(CHAIN, DIRECT)
