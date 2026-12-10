"""Portable organization exports through the authenticated, RLS-bound API."""
import errno
import hashlib
import io
import json
import logging
import tarfile
import tempfile
import tracemalloc
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
import psycopg2

from app.core.config import settings
from app.core.storage import LocalFsDocumentStore, get_store, set_store
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from tests.conftest import MIGRATOR_SYNC_URL, clear_disposable_source_context, release_second_factors
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client
from tests.payment_reversal_support import book_then_reverse, payment_clock as payment_clock  # noqa: F401


@pytest_asyncio.fixture
async def export_store(tmp_path, rent_world, rent_db):
    previous = get_store()
    store = LocalFsDocumentStore(tmp_path / "documents")
    set_store(store)
    try:
        yield store
    finally:
        set_store(previous)
        # A failed test body may leave rent_db's transaction open; end it before
        # the synchronous TRUNCATE below, which would otherwise wait on it.
        await rent_db.rollback()
        # Export fixtures retain originals and import receipts. Remove synthetic
        # state through the disposable-DB guard, leaving downgrade guards intact.
        with closing(psycopg2.connect(MIGRATOR_SYNC_URL)) as connection, connection.cursor() as cursor:
            with connection:
                clear_disposable_source_context(cursor)


def unpack(content):
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as archive:
        return {member.name: archive.extractfile(member).read() for member in archive}


async def test_admin_exports_visible_rows_without_credentials_or_foreign_data(rent_world, export_store):
    w = rent_world
    from tests.ai_settings_support import configure_ai
    configure_ai(w['org'], api_key='synthetic-export-secret')
    async with api_client(w) as api:
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        manifest = json.loads(files["manifest.json"])
        assert manifest["format"] == "verwalino-organization-export"
        assert manifest["version"] == 2
        assert manifest["organization"]["id"] == str(w["org"])
        assert manifest["row_counts"]["property"] == 2
        for name, digest in manifest["sha256"].items():
            assert hashlib.sha256(files[name]).hexdigest() == digest
        assert "README.md" in files
        assert 'organization_ai_settings' not in manifest['entity_order']
        assert b'synthetic-export-secret' not in b''.join(files.values())
        assert b'encrypted_api_key' not in b''.join(files.values())
        people = [json.loads(line) for line in files["entities/person.jsonl"].splitlines()]
        assert {p["id"] for p in people} == {str(w["person"]), str(w["hidden_person"])}
        users = [json.loads(line) for line in files["entities/user.jsonl"].splitlines()]
        assert len(users) == 3 and all("password_hash" not in user for user in users)
        assert str(w["foreign_org"]).encode() not in b"".join(files.values())
        assert b"unused-synthetic-password" not in b"".join(files.values())
        downloaded = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert downloaded.status_code == 200 and downloaded.content == response.content
    async with api_client(w, foreign=True) as foreign:
        assert (await foreign.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")).status_code == 404


async def test_the_invoice_model_ledger_is_working_data_and_not_exported(rent_db):
    from app.services.organization_export_service import inventory
    # The ledger carries organization_id, so only the exclusion in the inventory keeps it out of an archive.
    carries_organization = await rent_db.scalar(text(
        "SELECT count(*) FROM pg_attribute WHERE attrelid='public.invoice_model_call'::regclass AND attname='organization_id'"))
    assert carries_organization == 1
    assert 'invoice_model_call' not in await inventory(rent_db)


@pytest.mark.parametrize("actor", ["reader", "clerk"])
async def test_export_requires_an_owner_administrator(rent_world, actor, export_store):
    async with api_client(rent_world, actor) as api:
        assert (await api.post("/api/organizations/export")).status_code == 403


async def test_export_keeps_original_bytes_exact_decimals_and_existing_csv(rent_world, rent_db, export_store):
    from tests.test_letters import create_template, issue_body
    w = rent_world
    await rent_db.execute(text("UPDATE unit SET mea=1234567890123.123456 WHERE id=:id"), {"id": w["unit"]})
    await rent_db.execute(text("""INSERT INTO audit_event(organization_id,actor_user_id,entity_type,entity_id,action,payload_diff)
        VALUES (:org,:actor,'organization',:org,'precision.fixture',CAST(:payload AS jsonb))"""),
        {"org": w["org"], "actor": w["admin"], "payload":
         '{"exact":1234567890123.123456,"password_hash":"do-not-export-this","nested":{"lease_token":"private-lease"}}'})
    await rent_db.commit()
    async with api_client(w) as api:
        template = await create_template(api)
        issued = await api.post("/api/letters/issue", json=issue_body(w, template))
        assert issued.status_code == 201, issued.text
        original = await api.get(issued.json()[0]["pdf_url"])
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        assert files[f"documents/{issued.json()[0]['id']}"] == original.content
        units = [json.loads(line) for line in files["entities/unit.jsonl"].splitlines()]
        assert next(row for row in units if row["id"] == str(w["unit"]))["mea"] == "1234567890123.123456"
        events = [json.loads(line, parse_float=Decimal) for line in files["entities/audit_event.jsonl"].splitlines()]
        precision = next(e for e in events if e["action"] == "precision.fixture")
        assert precision["payload_diff"]["exact"] == Decimal("1234567890123.123456")
        assert b"do-not-export-this" not in b"".join(files.values())
        assert b"private-lease" not in b"".join(files.values())
        downloaded = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert downloaded.status_code == 200 and downloaded.content == response.content
        for entity, path in (("payment", "payments"), ("cost_entry", "cost-entries")):
            csv = await api.get(f"/api/{path}/export.csv")
            assert files[f"csv/{entity}.csv"] == csv.content


async def test_export_carries_a_reversals_own_retention_anchor_as_stored(rent_world, export_store, payment_clock):
    async with api_client(rent_world) as api:
        bank = await api.post("/api/bank-accounts", json={
            "property_id": str(rent_world["property"]), "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": "Archive reversal bank"})
        assert bank.status_code == 201, bank.text
        original, storno = await book_then_reverse(api, {
            "bank_account_id": bank.json()["id"], "direction": "IN", "amount": "700.00", "value_date": "2016-03-15",
            "payment_type": "KALTMIETE", "tenant_profile_id": str(rent_world["tenant"]),
            "lease_agreement_id": str(rent_world["lease"]), "period_year": 2016, "period_month": 3},
            payment_clock, booked_on="2016-03-16T09:00:00", reversed_on="2026-11-08T09:00:00")
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in map(json.loads, unpack(response.content)["entities/payment.jsonl"].splitlines())}
    # The archive holds the stored anchors, not a date recomputed from the copied value date.
    assert (rows[original["id"]]["retention_until"], rows[storno["id"]]["retention_until"]) == ("2024-12-31", "2034-12-31")
    assert rows[storno["id"]]["value_date"] == rows[original["id"]]["value_date"] == "2016-03-15"


async def test_export_refuses_a_corrupt_original_without_an_artifact(rent_world, export_store):
    from tests.test_letters import create_template, issue_body
    from app.services.organization_export_service import export_store as artifacts
    async with api_client(rent_world) as api:
        template = await create_template(api)
        issued = await api.post("/api/letters/issue", json=issue_body(rent_world, template))
        assert issued.status_code == 201, issued.text
        original = next((export_store._root / str(rent_world["org"])).rglob("*.bin"))
        original.chmod(0o600)
        original.write_bytes(b"corrupted")
        response = await api.post("/api/organizations/export")
        assert response.status_code == 409, response.text
        assert not list(artifacts()._root.rglob("*.tar.gz"))
        assert not list(artifacts()._root.rglob("*.pending"))


async def test_export_audit_commits_before_any_bytes_are_disclosed(rent_world, export_store):
    from app.services.organization_export_service import export_store as artifacts
    def fail_commit(session):
        if session.info.get("export_response_streams"):
            raise RuntimeError("synthetic export audit commit failure")
    event.listen(Session, "before_commit", fail_commit)
    try:
        async with api_client(rent_world) as api:
            with pytest.raises(RuntimeError, match="synthetic export audit commit failure"):
                await api.post("/api/organizations/export")
        assert not list(artifacts()._root.rglob("*.tar.gz"))
    finally:
        event.remove(Session, "before_commit", fail_commit)


async def test_expired_exports_are_removed_without_touching_originals(rent_world, export_store):
    from app.services.organization_export_service import cleanup_expired_exports, export_store as artifacts
    async with api_client(rent_world) as api:
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        path = next(artifacts()._root.rglob("*.tar.gz"))
        past = (datetime.now(timezone.utc) - timedelta(hours=25)).timestamp()
        os.utime(path, (past, past))
        original = export_store.put(f"{rent_world['org']}/unrelated.bin", b"retained", content_type="text/plain")
        assert cleanup_expired_exports() == 1
        assert export_store.get(original.uri) == b"retained"
        assert (await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")).status_code == 404


async def test_exports_are_rate_limited_and_replacements_remove_old_bytes(rent_world, export_store, monkeypatch):
    from app.services import organization_export_service as service
    async with api_client(rent_world) as api:
        first = await api.post("/api/organizations/export")
        assert first.status_code == 200, first.text
        refusal = await api.post("/api/organizations/export")
        assert refusal.status_code == 429 and refusal.headers["Retry-After"] == "60"
        monkeypatch.setattr(service, "EXPORT_INTERVAL", timedelta(0))
        second = await api.post("/api/organizations/export")
        assert second.status_code == 200, second.text
        assert len(list(service.export_store()._root.rglob("*.tar.gz"))) == 1
        assert (await api.get(f"/api/organizations/export/{first.headers['X-Export-ID']}")).status_code == 404


async def test_export_handles_many_rows_and_long_unicode_text(rent_world, rent_db, export_store):
    await rent_db.execute(text("""INSERT INTO person(organization_id,first_name,last_name,street,city)
        SELECT :org,'Änne',repeat('Große Wohnungsverwaltung ',10),repeat('Lange Straße ',15),'München'
        FROM generate_series(1,1000)"""), {"org": rent_world["org"]})
    await rent_db.commit()
    async with api_client(rent_world) as api:
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        assert json.loads(files["manifest.json"])["row_counts"]["person"] == 1002
        people = [json.loads(line) for line in files["entities/person.jsonl"].splitlines()]
        assert len([p for p in people if p["first_name"] == "Änne"]) == 1000


async def test_export_omits_read_only_sources_and_rechecks_download_authority(rent_world, rent_db, export_store):
    from tests.test_property_source_enforcement import synthetic_enforcement
    from tests.test_property_source_access import grant
    from tests.test_person_source_access import audience
    w = rent_world
    seed = {"org_a_id": w["org"], "user_a_admin_id": w["admin"]}
    await rent_db.execute(text("""INSERT INTO audit_event(organization_id,actor_user_id,entity_type,entity_id,action,payload_diff)
        VALUES (:org,:actor,'person',:person,'person.fixture',CAST(:payload AS jsonb))"""),
        {"org": w["org"], "actor": w["admin"], "person": w["person"],
         "payload": '{"old":{"email":"private-audit-copy@example.invalid"}}'})
    await rent_db.execute(text("""INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)
        VALUES (:org,:actor,:request,:digest,CAST(:result AS jsonb))"""),
        {"org": w["org"], "actor": w["admin"], "request": __import__('uuid').uuid4(), "digest": "f" * 64,
         "result": json.dumps({"rows": [{"kind": "person", "key": "private-import-key", "id": str(w["person"])}], "counts": {"persons": 1}})})
    await rent_db.commit()
    async with api_client(w) as api, synthetic_enforcement(seed):
        domain, permission = await grant(api, seed, w["property"])
        await audience(api, str(w["person"]), w["admin"], ("read",))
        assert (await api.get(f"/api/persons/{w['person']}")).status_code == 200
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        assert files["entities/person.jsonl"] == b""
        assert files["entities/tenant_profile.jsonl"] == b""
        assert files["entities/lease_agreement.jsonl"] == b""
        assert b"private-audit-copy" not in b"".join(files.values())
        assert b"private-import-key" not in b"".join(files.values())
        assert files["entities/master_import_batch.jsonl"] == b""
        downloaded = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert downloaded.status_code == 200 and downloaded.content == response.content
        limited = await api.post("/api/organizations/export")
        assert limited.status_code == 429
        # Revoking an exported property also invalidates the existing download.
        revoked = await api.post(f"/api/property-data-domains/{domain}/grants/{permission}/revoke")
        assert revoked.status_code == 204, revoked.text
        assert (await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")).status_code == 404


def test_source_identity_uses_latest_local_receipt_and_ignores_imported_history():
    from app.services.organization_export_service import source_identity_maps
    def receipt(identity, created, source, *, imported=False):
        return {'id': identity, 'occurred_at': created, 'action': 'organization.import.completed',
                'payload_diff': {'source_ids': {'organization': {'target': source}}, 'imported_receipt': imported}}
    snapshot = {'audit_event': [
        receipt('a', '2026-10-31T12:00:00+00:00', 'latest'),
        receipt('z', '2026-10-30T12:00:00+00:00', 'older'),
        receipt('future', '2030-01-01T12:00:00+00:00', 'imported', imported=True),
    ]}
    assert source_identity_maps(snapshot)['organization'] == {'target': 'latest'}


async def test_export_retains_a_post_deleted_reserve_correction_and_its_audit(rent_world, export_store):
    from tests.test_reserve_ledger import unit_correction_world
    w = rent_world
    async with api_client(w) as api:
        reserve = await unit_correction_world(api, {
            'org_a_id': w['org'], 'user_a_admin_id': w['admin']})
        path = f"/api/weg-settlements/{reserve['run']}/reserve-ledger/overrides"
        added = await api.post(path, json={'component': 'CONTRIBUTION', 'unit_id': reserve['u1'],
            'amount': '300.00', 'reason': 'Reconcile booked unit reserve share'})
        assert added.status_code == 201, added.text
        original_id = added.json()['id']
        deleted = await api.post(path + f'/{original_id}/delete', json={'reason': 'Fehlbuchung'})
        assert deleted.status_code == 201, deleted.text
        counter_id = deleted.json()['id']
        exported = await api.post('/api/organizations/export')
        assert exported.status_code == 200, exported.text
        files = unpack(exported.content)
        entries = [json.loads(line) for line in files['entities/reserve_ledger_entry.jsonl'].splitlines()]
        original = next(row for row in entries if row['id'] == original_id)
        counter = next(row for row in entries if row['id'] == counter_id)
        assert original['amount'] == '300.00'
        assert counter['amount'] == '-300.00' and counter['reason'] == 'Fehlbuchung'
        assert counter['reverses_entry_id'] == original_id
        events = [json.loads(line) for line in files['entities/audit_event.jsonl'].splitlines()]
        reductions = [e for e in events if e['action'] == 'reserve.contribution_reduced'
            and e['entity_id'] == reserve['run']]
        assert len(reductions) == 1
        assert reductions[0]['actor_user_id'] == str(w['admin'])
        assert reductions[0]['payload_diff'] == {'entry_id': counter_id, 'reverses_entry_id': original_id,
            'old_amount': '300.00', 'new_amount': '0.00', 'reason': 'Fehlbuchung'}


@pytest.mark.anyio
async def test_export_omits_second_factor_credentials(rent_world, export_store):
    """Factor secrets and recovery-code hashes are credential infrastructure."""
    import base64 as _b64
    import hashlib as _hl
    import hmac as _hm
    import struct as _st

    w = rent_world
    if settings.deployment_mode == "hosted":
        # rent_world gave the administrator a confirmed factor (issue #208); this test enrols its own through
        # the API, as an account without one does, so the archive has a secret and recovery codes to omit.
        release_second_factors([(str(w["org"]), str(w["admin"]))])
    clock = int(__import__("time").time() // 30)
    async with api_client(w) as api:
        start = await api.post("/api/auth/second-factor/enrolment")
        assert start.status_code == 200, start.text
        secret = start.json()["secret"]
        raw = _b64.b32decode(secret + "=" * (-len(secret) % 8))
        digest = _hm.new(raw, _st.pack(">Q", clock), _hl.sha1).digest()
        code = f"{(_st.unpack('>I', digest[(digest[-1] & 0x0F):(digest[-1] & 0x0F) + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"
        confirm = await api.post("/api/auth/second-factor/enrolment/confirm", json={"code": code})
        assert confirm.status_code == 200, confirm.text

        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
        files = unpack(response.content)
        manifest = json.loads(files["manifest.json"])
        assert "user_second_factor" not in manifest["entity_order"]
        assert "user_recovery_code" not in manifest["entity_order"]
        assert not any("second_factor" in name or "recovery_code" in name for name in files), (
            f"credential tables leaked into the archive: {sorted(files)}"
        )


class TemporarySpace:
    """A tmpfs of `limit` bytes behind tempfile's default directory.

    The hosted app container has a read-only root and a 128 MiB `/tmp`, while one staging organization
    holds about 310 MB of originals (#1107). A temporary file created without an explicit directory lands
    in that `/tmp` and fails with ENOSPC once the space is used up; one in another directory does not.
    """

    def __init__(self, limit):
        self.limit, self.used, self.peak = limit, 0, 0
        self._temporary_file = tempfile.TemporaryFile

    def temporary_file(self, *args, dir=None, **kwargs):
        file = self._temporary_file(*args, dir=dir, **kwargs)
        if dir is not None and os.path.realpath(dir) != os.path.realpath(tempfile.gettempdir()):
            return file
        return _FileInTemporarySpace(file, self)


class _FileInTemporarySpace:
    def __init__(self, file, space):
        self._file, self._space, self._extent = file, space, 0

    def write(self, data):
        grow = max(0, self._file.tell() + len(data) - self._extent)
        if self._space.used + grow > self._space.limit:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        self._space.used += grow
        self._space.peak = max(self._space.peak, self._space.used)
        self._extent += grow
        return self._file.write(data)

    def close(self):
        if not self._file.closed:
            self._space.used -= self._extent
            self._extent = 0
        self._file.close()

    def __getattr__(self, name):
        return getattr(self._file, name)


async def test_export_of_originals_beyond_the_temporary_space_uses_none_of_it(rent_world, export_store, monkeypatch):
    """#1107 scaled down: originals of 12 MiB against a 128 KiB `/tmp` and an 8 KiB memory spool."""
    from app.api import organizations as routes
    from app.services import organization_export_service as service
    originals = [b"%PDF-1.4\n" + os.urandom(4 * 1024**2 - 9) for _ in range(3)]
    async with api_client(rent_world) as api:
        uploaded = {}
        for number, content in enumerate(originals):
            response = await api.post("/api/attachments", files={"file": (f"Original {number}.pdf", content, "application/pdf")},
                                      data={"property_id": str(rent_world["property"]), "title": f"Original {number}"})
            assert response.status_code == 201, response.text
            uploaded[response.json()["id"]] = content
        space, measured = TemporarySpace(128 * 1024), {}

        async def measured_export(*args, **kwargs):
            tracemalloc.start()
            try:
                return await service.create_export(*args, **kwargs)
            finally:
                measured["peak"] = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
        monkeypatch.setattr(service, "SPOOL_BYTES", 8 * 1024)
        monkeypatch.setattr(tempfile, "TemporaryFile", space.temporary_file)
        monkeypatch.setattr(routes, "create_export", measured_export)
        response = await api.post("/api/organizations/export")
        assert response.status_code == 200, response.text
    # The import accepts only a gzip header without flags (no file name).
    assert response.content[:4] == b"\x1f\x8b\x08\x00"
    files = unpack(response.content)
    assert {member: files[f"documents/{member}"] for member in uploaded} == uploaded
    # Not one byte of the archive or of an original passes through the temporary directory, and no
    # buffer in memory grows with the originals: 12 MiB of them cost less than a single 4 MiB one.
    assert space.peak == 0
    assert measured["peak"] < 4 * 1024**2, measured


@pytest.mark.parametrize("failure", [OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)), KeyError("synthetic row shape")],
                         ids=["no-space", "unexpected"])
async def test_a_failed_export_explains_itself_in_german_with_its_request_id(rent_world, export_store, monkeypatch, caplog, failure):
    from app.services import organization_export_service as service

    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(service, "add_bytes", fail)
    with caplog.at_level(logging.ERROR):
        async with api_client(rent_world, raise_app_exceptions=False) as api:
            response = await api.post("/api/organizations/export")
    assert response.status_code == 500
    assert response.json() == {
        "detail": "Der Export konnte nicht erstellt werden. Bitte versuchen Sie es später erneut. "
                  "Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.",
        "request_id": response.headers["X-Request-ID"]}
    # The reference finds the cause: the log keeps the original exception, not only the status.
    assert any(record.exc_info and record.exc_info[1] is failure for record in caplog.records)
    assert not list(service.export_store()._root.rglob("*.pending"))
    assert not list(service.export_store()._root.rglob("*.tar.gz"))
