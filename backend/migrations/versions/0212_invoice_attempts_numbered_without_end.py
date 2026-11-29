"""The attempts of an invoice are numbered without end (issue #860).

``invoice_processing_attempt.attempt_no`` was held to 1..3 by the CHECK ``invoice_attempt_budget`` (0030), so the
limit of three attempts of an original was the number of attempt rows. The limit bounds paid work, though, and an attempt
that sent no request (the provider was unreachable, the AI was not set up, a confirmation, model or key was missing)
costs nothing: since this release the service counts the attempts that sent a request to a provider, or whose worker was
lost, against the three (``InvoiceProcessingRepository.attempts_used``, the rule the inbox got in 0198), and an original
can hold more than three rows. ``attempt_no`` stays the number of the row within its original, unique together with the
organization and the document (``uq_invoice_processing_attempt``) and immutable (0035); only its upper bound goes.

* ``upgrade()`` replaces the CHECK ``invoice_attempt_budget`` of 0030 (``attempt_no BETWEEN 1 AND 3``) by
  ``ck_invoice_processing_attempt_positive_attempt_no`` (``attempt_no >= 1``). The old check is found by its definition,
  not by its name: Alembic applies the naming convention of the models (``ck_invoice_processing_attempt_invoice_attempt_budget``)
  when it runs from the command line and the literal name when a rehearsal configures a bare migration context, and the
  upgrade aborts when no check of that definition exists. The new name says what the check does; no other object names the
  old one. Existing rows satisfy the new condition, so nothing is read or rewritten and no request is sent because of the
  upgrade.
* The three-attempt limit on paid work is kept by the service, not by this column: ``enqueue`` and the takeover of a
  lost worker (``claim``) refuse once three attempts have sent a request or were abandoned, so the rows that sent a
  request never exceed three whatever else was tried.

``downgrade()`` restores ``attempt_no BETWEEN 1 AND 3`` and refuses while a row is numbered beyond the third, naming only
how many there are: the older runtime numbers its attempts from one to three and counts every row against the limit, and
renumbering or deleting a row would rewrite the history of an attempt (the rows are immutable, 0035) and the model call
ledger that names it. It locks the table ``ACCESS EXCLUSIVE ... NOWAIT`` first like the revisions that change a table,
so that a start cannot add a fourth row between the check and the constraint.

Revision ID: 0212
Revises: 0211
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0212"
down_revision: Union[str, None] = "0211"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "public.invoice_processing_attempt"
# The name 0030 gave the check when it ran with the naming convention of the models, which downgrade() restores.
BOUNDED = "ck_invoice_processing_attempt_invoice_attempt_budget"
UNBOUNDED = "ck_invoice_processing_attempt_positive_attempt_no"


def upgrade() -> None:
    op.execute(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute(f"""DO $$ DECLARE old text; BEGIN
      SELECT conname INTO old FROM pg_constraint WHERE conrelid = '{TABLE}'::regclass AND contype = 'c'
        AND regexp_replace(pg_get_constraintdef(oid), '[() ]', '', 'g') = 'CHECKattempt_no>=1ANDattempt_no<=3';
      IF old IS NULL THEN
        RAISE EXCEPTION 'Cannot upgrade 0212: the check of 0030 on invoice_processing_attempt.attempt_no is not in the expected form';
      END IF;
      EXECUTE format('ALTER TABLE {TABLE} DROP CONSTRAINT %I', old);
    END $$""")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {UNBOUNDED} CHECK (attempt_no >= 1)")


def downgrade() -> None:
    op.execute(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute(f"""DO $$ DECLARE beyond bigint; BEGIN
      SELECT count(*) INTO beyond FROM {TABLE} WHERE attempt_no > 3;
      IF beyond > 0 THEN
        RAISE EXCEPTION 'Cannot downgrade 0212: invoice processing attempts numbered beyond the third exist (count: %); the older release allows three per original', beyond;
      END IF; END $$""")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {UNBOUNDED}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {BOUNDED} CHECK (attempt_no BETWEEN 1 AND 3)")
