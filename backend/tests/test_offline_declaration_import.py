"""The offline entry the user check of a pull request runs against an acceptance instance (issue #499).

It processes the queued imports of one organization with the offline providers and takes both model ids from the
organization's saved settings; the command line is run here exactly as by hand (a subprocess on the test database).
"""
from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core import storage
from app.core.storage import LocalFsDocumentStore
from tests.ai_settings_support import configure_ai

ROOT = Path(__file__).resolve().parents[2]
SCAN = ROOT / "docs/acceptance/data/teilungserklaerung-lindenallee-12.pdf"


async def _queue_scan(client, documents: Path, monkeypatch, *, target=None) -> tuple[str, str]:
    monkeypatch.setattr(storage, "_store", LocalFsDocumentStore(documents))
    payload = {"mode": "EXISTING_PROPERTY", "target_property_id": target} if target else {"mode": "NEW_PROPERTY"}
    created = await client.post("/api/declaration-imports", json=payload)
    import_id = created.json()["id"]
    uploaded = await client.post(
        f"/api/declaration-imports/{import_id}/documents",
        files={"file": ("teilung.pdf", SCAN.read_bytes(), "application/pdf")},
        data={"document_role": "DECLARATION", "sequence_no": "1"},
    )
    assert uploaded.status_code == 201, uploaded.text
    started = await client.post(f"/api/declaration-imports/{import_id}/start", headers={"Idempotency-Key": str(uuid.uuid4())})
    assert started.status_code == 200 and started.json()["status"] == "QUEUED", started.text
    return import_id, uploaded.json()["id"]


async def test_the_command_line_entry_processes_the_queued_import_with_the_models_saved_for_the_organization(
    seed_data, client_a_admin, migrator_session, tmp_path, monkeypatch
) -> None:
    organization = seed_data["org_a_id"]
    # Two models that no constant of the entry knows: they can only come from the saved settings.
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, document_id = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    name = await migrator_session.scalar(text("SELECT name FROM organization WHERE id=:id"), {"id": organization})

    done = subprocess.run(
        [sys.executable, "-m", "tests.offline_declaration_import", "--organization", name, "--documents", str(tmp_path)],
        cwd=ROOT / "backend", capture_output=True, text=True, timeout=240, check=False,
    )

    lines = done.stdout.splitlines()
    # Other tests of the session may have left queued imports of this organization; they are processed too.
    states = [line.rsplit(": ", 1)[1] for line in lines if line.startswith("import ")]
    assert done.returncode == (0 if set(states) == {"NEEDS_REVIEW"} else 1), done.stdout + done.stderr
    assert f"import {import_id}: NEEDS_REVIEW" in lines
    assert "  models from the saved settings: reading saved-reading-model, extraction saved-extraction-model" in lines
    # One page is read by the reading model; every extraction call names the extraction model and that page.
    assert f"  reading     model=saved-reading-model document={document_id} page=1" in lines
    extraction = [line for line in lines if line.startswith("  extraction ")]
    assert extraction and all(" model=saved-extraction-model " in line for line in extraction)
    assert any(f" call=inventory pages={document_id}:1" in line for line in extraction)
    assert "saved-reading-model" not in "".join(extraction) and "saved-extraction-model" not in "".join(
        line for line in lines if line.startswith("  reading "))
    assert lines[-1] == "worker results: " + ", ".join(["PROCESSED"] * len(states) + ["IDLE"])
    state = await client_a_admin.get(f"/api/declaration-imports/{import_id}")
    assert state.json()["status"] == "NEEDS_REVIEW"
    assert [(stage["stage"], stage["model"]) for stage in state.json()["runs"][0]["stages"]] == [
        ("READING", "saved-reading-model"), ("EXTRACTION", "saved-extraction-model")]


async def test_the_entry_leaves_an_import_alone_when_the_reading_model_is_not_saved(
    seed_data, client_a_admin, migrator_session, tmp_path, monkeypatch
) -> None:
    organization = seed_data["org_a_id"]
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, _document = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    # The reading model is cleared after the import was queued: the worker's own readiness decision applies.
    await migrator_session.execute(text("UPDATE organization_ai_settings SET document_model=NULL WHERE organization_id=:id"), {"id": organization})
    await migrator_session.commit()

    from tests.offline_declaration_import import process_queued_imports
    run = await process_queued_imports(organization, store=LocalFsDocumentStore(tmp_path))

    assert [result.code for result in run.results] == ["DECLARATION_IMPORT_DISABLED"] and run.imports == []
    assert (await client_a_admin.get(f"/api/declaration-imports/{import_id}")).json()["status"] == "QUEUED"


def _run_entry(name: str, documents: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "tests.offline_declaration_import", "--organization", name, "--documents", str(documents), *arguments],
        cwd=ROOT / "backend", capture_output=True, text=True, timeout=240, check=False,
    )


async def test_the_inventory_answer_option_makes_the_import_reach_the_review_with_a_hint_for_a_relation_to_a_document_that_matches_none_of_the_upload(
    seed_data, client_a_admin, migrator_session, tmp_path, monkeypatch
) -> None:
    organization = seed_data["org_a_id"]
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, _document = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    name = await migrator_session.scalar(text("SELECT name FROM organization WHERE id=:id"), {"id": organization})

    done = _run_entry(name, tmp_path, "--inventory-answer", "relation-to-unmatched-document")

    lines = done.stdout.splitlines()
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"import {import_id}: NEEDS_REVIEW" in lines
    # The whole extraction ran: the relation does not end the import.
    assert any(" call=extract_core " in line for line in lines) and any(" call=reconcile " in line for line in lines)
    preview = await client_a_admin.get(f"/api/declaration-imports/{import_id}/approval-preview")
    assert preview.status_code == 200, preview.text
    hints = [issue for issue in preview.json()["issues"] if issue["code"] == "DOCUMENT_RELATION_TARGET_UNMATCHED"]
    assert [(issue["severity"], issue["candidate_id"]) for issue in hints] == [("INFO", None)]
    assert "„Aufteilungsplan“" in hints[0]["message"] and "keinem hochgeladenen Dokument zugeordnet" in hints[0]["message"]


async def test_the_inventory_answer_option_makes_the_import_fail_before_any_extraction_call_for_a_document_outside_the_import(
    seed_data, client_a_admin, migrator_session, tmp_path, monkeypatch
) -> None:
    organization = seed_data["org_a_id"]
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, _document = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    name = await migrator_session.scalar(text("SELECT name FROM organization WHERE id=:id"), {"id": organization})

    done = _run_entry(name, tmp_path, "--inventory-answer", "unknown-document")

    lines = done.stdout.splitlines()
    # The failure is the expected outcome of this form, so the command exits 0 when every import ended so.
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"import {import_id}: FAILED (UNKNOWN_INVENTORY_DOCUMENT)" in lines
    # The indented lines under the import's own line are what its providers were asked: the inventory only.
    own = []
    for line in lines[lines.index(f"import {import_id}: FAILED (UNKNOWN_INVENTORY_DOCUMENT)") + 1:]:
        if not line.startswith("  "):
            break
        own.append(line)
    assert [line.split(" call=")[1].split(" ")[0] for line in own if line.startswith("  extraction ")] == ["inventory"]
    state = await client_a_admin.get(f"/api/declaration-imports/{import_id}")
    assert (state.json()["status"], state.json()["error_code"]) == ("FAILED", "UNKNOWN_INVENTORY_DOCUMENT")


@pytest.mark.parametrize("code", ["PROVIDER_INCOMPLETE", "PROVIDER_RESERVATION_ESTIMATE_INVALID"])
async def test_fail_with_ends_the_import_without_a_retry(seed_data, client_a_admin, tmp_path, monkeypatch, code):
    organization = seed_data["org_a_id"]
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, _document = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    done = _run_entry(str(organization), tmp_path, "--fail-with", code)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"import {import_id}: FAILED ({code})" in done.stdout
    state = (await client_a_admin.get(f"/api/declaration-imports/{import_id}")).json()
    assert (state["status"], state["error_code"]) == ("FAILED", code)


@pytest.mark.parametrize("answer, numbers, notice", [
    (None, {"1", "2", "G1"}, None),
    ("passage-not-on-page", {"1", "2", "G1"}, None),
    ("two-locations", {"1", "2", "G1"}, None),
    ("two-spellings", {"1", "2", "G1"}, None),
    ("without-unit-2", {"1", "G1"},
     "Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 550 von 1.000 Miteigentumsanteilen, 450 fehlen. "
     "Die Anteile ergeben 550 von 1.000. Bitte korrigieren Sie falsch gelesene oder fehlende Anteile."),
    ("no-units", set(),
     "Es wurden keine Einheiten erkannt. Von 1.000 Miteigentumsanteilen ist keiner zugeordnet. "
     "Die Anteile ergeben 0 von 1.000. Der Hinweis bleibt offen. Sie können Vorschläge erneut entscheiden oder korrigieren."),
])
async def test_core_answer_changes_the_units_and_the_review_preview(
    seed_data, client_a_admin, tmp_path, monkeypatch, answer, numbers, notice,
):
    organization = seed_data["org_a_id"]
    configure_ai(organization, model="saved-extraction-model", document_model="saved-reading-model", import_enabled=True)
    import_id, _document = await _queue_scan(client_a_admin, tmp_path, monkeypatch)
    arguments = ["--core-answer", answer] if answer else []
    done = _run_entry(str(organization), tmp_path, *arguments)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"import {import_id}: NEEDS_REVIEW" in done.stdout.splitlines()
    base = f"/api/declaration-imports/{import_id}"
    candidates = (await client_a_admin.get(f"{base}/candidates")).json()
    units = [row for row in candidates if row["candidate_type"] == "UNIT_CREATE"]
    assert {row["proposed_value_json"]["number"]["value"] for row in units} == numbers
    preview = (await client_a_admin.get(f"{base}/approval-preview")).json()
    blockers = [issue for issue in preview["issues"] if issue["severity"] == "BLOCKER" and issue["resolution_status"] == "OPEN"]
    missing = [issue for issue in blockers if issue["code"] == "MEA_TOTAL_INVALID" and issue["candidate_id"] is None]
    assert [issue["message"] for issue in missing] == ([notice] if notice else [])
    if notice:
        own = done.stdout.split(f"import {import_id}: NEEDS_REVIEW\n", 1)[1].split("\nimport ", 1)[0]
        calls = [line.split(" call=")[1].split(" ")[0] for line in own.splitlines() if line.startswith("  extraction ")]
        assert calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
        return
    second, = [row for row in units if row["subject_key"] == "unit:2"]
    assert second["proposed_value_json"]["mea"] == {"kind": "MEA", "numerator": 450, "denominator": 1000}
    assert {source["pdf_page"] for source in second["evidence"]} == {1}
    quotes = {"2 Wohnung", "Wohnung", "Obergeschoss", "450 / 1.000"}
    if answer == "passage-not-on-page":
        quotes = {"2 Wohnung / Dachgeschoss 450 / 1.000"}
    elif answer == "two-locations":
        quotes.add("Wohnung / Obergeschoss")
    elif answer == "two-spellings":
        quotes.add("2 Wohnung / Obergeschoß")
    assert {source["quote"] for source in second["evidence"]} == quotes
    location = second["proposed_value_json"]["location"]
    if answer == "two-locations":
        assert {entry["value"] for entry in location["alternatives"]} == {"Obergeschoss links", "Obergeschoss rechts"}
        assert {issue["code"] for issue in blockers} == {"CONFLICTING_ALTERNATIVES", "CONFLICTING_FACT_ALTERNATIVES"}
    else:
        assert location == {"kind": "TEXT", "value": "Obergeschoss"}
        assert [issue["code"] for issue in blockers] == (["EVIDENCE_QUOTE_NOT_FOUND"] if answer == "passage-not-on-page" else [])
    assert all(issue["candidate_id"] == second["id"] for issue in blockers)
