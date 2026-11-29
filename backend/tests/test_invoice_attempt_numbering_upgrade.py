"""0212 numbers the attempts of an invoice without end (issue #860).

An attempt that sent no request does not use up the three attempts of an original, so an original holds more than three
attempt rows. Revision 0212 replaces the CHECK that held the number of a row to 1..3 by one that only keeps it positive;
its downgrade restores the old one and refuses while a row is numbered beyond the third. The rows are made in a
transaction that is rolled back; nothing of them stays in the database.
"""
import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app import deployment
from tests.conftest import MIGRATOR_SYNC_URL

BOUNDED = "ck_invoice_processing_attempt_invoice_attempt_budget"
POSITIVE = "ck_invoice_processing_attempt_positive_attempt_no"
CHECKS = text("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
              "WHERE conrelid = 'public.invoice_processing_attempt'::regclass AND contype = 'c' ORDER BY conname")


def _migration():
    return importlib.import_module("migrations.versions.0212_invoice_attempts_numbered_without_end")


def _original(db, seed_data):
    document = uuid.uuid4()
    db.execute(text("""INSERT INTO invoice_document(id,organization_id,storage_uri,storage_backend,mime_type,content_byte_size,
        content_sha256,version,chain_root_id,status) VALUES (:doc,:org,'synthetic/numbering.pdf','LOCAL_FS','application/pdf',4,:hash,1,:doc,'active')"""),
        {"doc": document, "org": seed_data["org_a_id"], "hash": "e" * 64})
    return document


def _attempt(db, seed_data, document, number):
    db.execute(text("""INSERT INTO invoice_processing_attempt(organization_id,document_id,initiated_by,attempt_no,status)
        VALUES (:org,:doc,:user,:number,'failed')"""),
        {"org": seed_data["org_a_id"], "doc": document, "user": seed_data["user_a_admin_id"], "number": number})


def _refused(db, seed_data, document, number, match):
    with pytest.raises(DBAPIError, match=match):
        with db.begin_nested():
            _attempt(db, seed_data, document, number)


def test_0212_follows_0211_and_leaves_0211_an_accepted_release_source():
    assert ScriptDirectory("migrations").get_revision("0212").down_revision == "0211"
    assert "0211" in deployment.SUPPORTED and "0212" in deployment.SUPPORTED and deployment.TARGET == "0213"


def test_an_original_holds_more_than_three_attempts_numbered_from_one_and_never_twice(seed_data):
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db:
            savepoint = db.begin_nested()
            try:
                checks = dict(db.execute(CHECKS).all())
                assert POSITIVE in checks and BOUNDED not in checks, "the limit of three rows is gone"
                assert "attempt_no >= 1" in checks[POSITIVE] and "3" not in checks[POSITIVE]
                document = _original(db, seed_data)
                for number in range(1, 8):
                    _attempt(db, seed_data, document, number)
                assert db.scalar(text("SELECT count(*) FROM invoice_processing_attempt WHERE document_id = :doc"), {"doc": document}) == 7
                # A row is numbered from one and once within its original, and its number never changes (0035).
                _refused(db, seed_data, document, 0, POSITIVE)
                _refused(db, seed_data, document, -1, POSITIVE)
                _refused(db, seed_data, document, 7, "uq_invoice_processing_attempt")
                with pytest.raises(DBAPIError, match="immutable"):
                    with db.begin_nested():
                        db.execute(text("UPDATE invoice_processing_attempt SET attempt_no = 9 WHERE document_id = :doc AND attempt_no = 7"), {"doc": document})
                other = _original(db, seed_data)
                _attempt(db, seed_data, other, 1)  # the numbers of another original are its own
            finally:
                savepoint.rollback()
    finally:
        engine.dispose()


def test_the_downgrade_refuses_an_attempt_numbered_beyond_the_third_naming_only_how_many_and_restores_the_limit(seed_data):
    migration = _migration()
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            savepoint = db.begin_nested()
            try:
                assert db.scalar(text("SELECT count(*) FROM invoice_processing_attempt WHERE attempt_no > 3")) == 0, "no earlier test left such a row"
                document = _original(db, seed_data)
                for number in range(1, 6):
                    _attempt(db, seed_data, document, number)
                with pytest.raises(DBAPIError) as refusal:
                    with db.begin_nested():
                        migration.downgrade()
                message = str(refusal.value.orig)
                assert "Cannot downgrade 0212" in message and "(count: 2)" in message
                assert str(document) not in message and str(seed_data["org_a_id"]) not in message, "no data of a row in the message"
                assert BOUNDED not in dict(db.execute(CHECKS).all()), "the refusal left the check as it was"
                # Without a row beyond the third the downgrade restores the limit of three rows under its old name.
                db.execute(text("DELETE FROM invoice_processing_attempt WHERE document_id = :doc AND attempt_no > 3"), {"doc": document})
                migration.downgrade()
                checks = dict(db.execute(CHECKS).all())
                assert BOUNDED in checks and POSITIVE not in checks
                assert "attempt_no >= 1" in checks[BOUNDED] and "attempt_no <= 3" in checks[BOUNDED]
                _refused(db, seed_data, document, 4, BOUNDED)
                # And the upgrade takes the limit off again, whatever name the old check carries (a rehearsal's bare
                # migration context gives it the literal name of 0030, the command line the conventional one).
                db.execute(text(f"ALTER TABLE invoice_processing_attempt RENAME CONSTRAINT {BOUNDED} TO invoice_attempt_budget"))
                migration.upgrade()
                checks = dict(db.execute(CHECKS).all())
                assert POSITIVE in checks and BOUNDED not in checks and "invoice_attempt_budget" not in checks
                _attempt(db, seed_data, document, 4)
                # It does not guess: without the check of 0030 it aborts.
                with pytest.raises(DBAPIError, match="Cannot upgrade 0212"):
                    with db.begin_nested():
                        migration.upgrade()
            finally:
                savepoint.rollback()
    finally:
        engine.dispose()
