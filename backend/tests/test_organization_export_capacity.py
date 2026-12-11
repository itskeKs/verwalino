"""An export above the import capacity is delivered, with the statement that it cannot be imported there (#1332).

The statement rides on the two export responses as `X-Export-Importable` and `X-Export-Exceeded` (a JSON list of
`{name, figure, limit}`), and every figure is the one `read_archive` compares with the capacity table: the figures below
are counted from the archive's own bytes, and the last test holds the import to them at the boundary.
"""
import gzip
import io
import json
import os
import tarfile
from dataclasses import fields, replace
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.core import transfer_capacity
from app.core.transfer_capacity import TransferCapacity
from app.services import organization_export_service as export_service
from app.services import organization_import_service as import_service
from app.services.organization_archive import metadata_size
from tests.test_organization_export import export_store as export_store, unpack  # noqa: F401
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client  # noqa: F401
from tests.transfer_capacity_support import tighten, use_capacity

NAMES = [field.name for field in fields(TransferCapacity)]
ORIGINAL = b"%PDF-1.4\n" + os.urandom(1_500_000)


async def upload_original(api, world):
    response = await api.post("/api/attachments", files={"file": ("Original.pdf", ORIGINAL, "application/pdf")},
                              data={"property_id": str(world["property"]), "title": "Original"})
    assert response.status_code == 201, response.text


def statement(response):
    """What the response says about the import: (importable header, the list of exceeded limits)."""
    exceeded = response.headers.get("X-Export-Exceeded")
    return response.headers["X-Export-Importable"], (json.loads(exceeded) if exceeded else None)


def importer_expanded_bytes(content):
    """The `total` of `read_archive`: every member's header, bytes and padding, then the zero tail after the end blocks.
    The importer checks it after each member's header and, when a tail exists, once more at the end."""
    raw, offset, peak = gzip.decompress(content), 0, 0
    while raw[offset:offset + 512] != bytes(512):
        size = tarfile.TarInfo.frombuf(raw[offset:offset + 512], "utf-8", "strict").size
        peak = max(peak, offset + 512 + size)
        offset += 512 + size + (-size) % 512
    tail = len(raw) - offset - 1024
    return max(peak, offset + tail) if tail else peak


def counted(content):
    """Every figure of the archive worked out from its bytes the way the importer counts them."""
    files = unpack(content)
    entity_lines = [line + b"\n" for name, data in files.items() if name.startswith("entities/") for line in data.split(b"\n") if line]
    return {
        "archive_bytes": len(content),
        "expanded_bytes": importer_expanded_bytes(content),
        "metadata_bytes": sum(len(data) for name, data in files.items() if not name.startswith("documents/")),
        "decoded_metadata_bytes": sum(metadata_size(json.loads(line, parse_float=Decimal)) for line in entity_lines),
        "document_bytes": max((len(data) for name, data in files.items() if name.startswith("documents/")), default=0),
        "members": len(files),
        "rows": len(entity_lines),
        "row_bytes": max([len(line) for line in entity_lines] + [len(files["manifest.json"])]),
    }


async def export(api, monkeypatch):
    monkeypatch.setattr(export_service, "EXPORT_INTERVAL", timedelta(0))
    response = await api.post("/api/organizations/export")
    assert response.status_code == 200, response.text
    return response


async def test_export_over_the_archive_limit_is_delivered_with_the_statement(rent_world, export_store, monkeypatch):
    tighten(monkeypatch, archive_bytes=1024**2)
    async with api_client(rent_world) as api:
        await upload_original(api, rent_world)
        response = await export(api, monkeypatch)
        # The archive is delivered whole and is a valid archive; its size is more than the table's 1 MiB.
        assert len(response.content) > 1024**2
        assert json.loads(unpack(response.content)["manifest.json"])["organization"]["id"] == str(rent_world["org"])
        assert statement(response) == ("false", [{"name": "archive_bytes", "figure": len(response.content), "limit": 1024**2}])
        downloaded = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert downloaded.status_code == 200 and downloaded.content == response.content
        assert statement(downloaded) == statement(response)


async def test_export_within_capacity_carries_no_statement(rent_world, export_store, monkeypatch):
    async with api_client(rent_world) as api:
        await upload_original(api, rent_world)
        response = await export(api, monkeypatch)
        assert len(response.content) > 1024**2
        assert statement(response) == ("true", None)
        assert statement(await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")) == ("true", None)


async def test_the_download_states_what_the_table_says_now(rent_world, export_store, monkeypatch):
    async with api_client(rent_world) as api:
        response = await export(api, monkeypatch)
        assert statement(response) == ("true", None)
        tighten(monkeypatch, rows=3)
        later = await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")
        assert later.status_code == 200 and later.content == response.content
        assert statement(later) == ("false", [{"name": "rows", "figure": counted(response.content)["rows"], "limit": 3}])


@pytest.mark.parametrize("name", NAMES)
async def test_each_limit_exceeded_alone_gets_its_own_entry(rent_world, export_store, monkeypatch, name):
    tighten(monkeypatch, **{name: 1})
    async with api_client(rent_world) as api:
        await upload_original(api, rent_world)
        response = await export(api, monkeypatch)
        figure = counted(response.content)[name]
        assert figure > 1
        assert statement(response) == ("false", [{"name": name, "figure": figure, "limit": 1}])
        assert statement(await api.get(f"/api/organizations/export/{response.headers['X-Export-ID']}")) == statement(response)


async def test_import_and_export_read_one_capacity_table(rent_world, export_store, monkeypatch):
    tighten(monkeypatch, rows=5)
    async with api_client(rent_world) as api:
        response = await export(api, monkeypatch)
    rows = counted(response.content)["rows"]
    assert rows > 5
    # The export's statement and the import's refusal read the same patched table.
    assert statement(response) == ("false", [{"name": "rows", "figure": rows, "limit": 5}])
    with pytest.raises(HTTPException) as refusal:
        with import_service.read_archive(io.BytesIO(response.content), rent_world["org"]):
            pytest.fail("Expected refusal")
    assert refusal.value.status_code == 422
    assert refusal.value.detail["message"] == "Das Archiv enthält zu viele Datensätze (maximal 5)."


async def test_the_import_accepts_the_figure_and_refuses_one_less(rent_world, export_store, monkeypatch):
    """The statement is the import's own count: at the stated figure `read_archive` accepts the archive, one below it refuses."""
    defaults = transfer_capacity.get_transfer_capacity()
    tighten(monkeypatch, **{name: 0 for name in NAMES})
    async with api_client(rent_world) as api:
        await upload_original(api, rent_world)
        response = await export(api, monkeypatch)
    exceeded = {entry["name"]: entry["figure"] for entry in statement(response)[1]}
    assert list(exceeded) == NAMES and exceeded == counted(response.content)
    for name, figure in exceeded.items():
        use_capacity(monkeypatch, replace(defaults, **{name: figure}))
        with import_service.read_archive(io.BytesIO(response.content), rent_world["org"]) as (manifest, _entities, _members):
            assert manifest["organization"]["id"] == str(rent_world["org"]), name
        use_capacity(monkeypatch, replace(defaults, **{name: figure - 1}))
        with pytest.raises(HTTPException) as refusal, import_service.read_archive(io.BytesIO(response.content), rent_world["org"]):
            pytest.fail(f"{name} one below its figure was accepted")
        assert refusal.value.status_code == 422, name
