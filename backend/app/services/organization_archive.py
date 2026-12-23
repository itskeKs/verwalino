"""Version two of the portable product archive, independent of DB backups."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.core.transfer_capacity import TransferFigures

FORMAT = "verwalino-organization-export"
VERSION = 2
# Stable product order. Additional visible provenance follows alphabetically.
ENTITY_ORDER = (
    "organization", "management_mandate", "property", "unit", "person",
    "tenant_profile", "owner_profile", "vendor", "lease_agreement",
    "lease_rent_change", "ownership_history", "cost_category", "cost_entry", "commercial_preallocation",
    "bank_account", "bank_transaction", "payment", "settlement_run",
    "settlement_line", "economic_plan", "economic_plan_line", "special_levy",
    "special_levy_allocation", "special_levy_allocation_supersession", "dunning_notice", "meter", "meter_reading",
    "letter_template", "letter_document", "invoice_document", "attachment",
    "property_document", "mandate_document", "intake_original", "document_ref",
    "user", "membership", "audit_event",
)
SECRET_COLUMNS = frozenset({"password_hash", "token_hash", "token", "lease_token", "session_version", "api_key", "encrypted_api_key"})
README = """# Verwalino organization export, version 2

Canonical data is UTF-8 JSON Lines in entities/<entity>.jsonl. Each line is one
row; source_id preserves its original identity across imports. Version-one imports use id\nas the source identity. UUIDs are strings, exact decimal amounts are strings, dates and timestamps
use ISO 8601. manifest.json gives the entity order, row counts, schema head and
SHA-256 digest of every other member. It cannot hash itself. documents/<UUID>
contains original bytes; manifest.documents links each file to its entity.
CSV companions use the existing payment and cost export renderers.

This is a product export, not a PostgreSQL backup. It excludes authentication
credentials and private runtime state. Ordinary administrator row and column
permissions apply: inaccessible data is absent, never fetched through a
privileged connection. excluded_entities and excluded_columns disclose schema
visibility limits without disclosing hidden rows or their counts. An import
must refuse unresolved dependencies rather than silently lose data.

Keep this archive private: it contains personal data and retained originals.
See docs/operations/organization-export.md in the matching application release.
"""


def settlement_block_references(row):
    """The identities of frozen WEG statement blocks have no relational FK to every owner."""
    if row.get('status') != 'finalized' or row.get('run_type') != 'WEG_JAHRESABRECHNUNG':
        return
    payload = row.get('snapshot_payload')
    result = payload.get('result') if isinstance(payload, dict) else None
    if not isinstance(result, dict) or 'blocks' not in result:
        return
    blocks = result['blocks']
    if not isinstance(blocks, list):
        raise ValueError('Invalid frozen statement blocks')
    for block in blocks:
        if not isinstance(block, dict) or not isinstance(block.get('unit_id'), str):
            raise ValueError('Invalid frozen statement block unit')
        owners = block.get('owner_profile_ids')
        if not isinstance(owners, list) or not owners or any(not isinstance(owner, str) for owner in owners):
            raise ValueError('Invalid frozen statement block owners')
        yield 'unit', block['unit_id']
        for owner in owners:
            yield 'owner_profile', owner


def _json_default(value):
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Unsupported archive value: {type(value).__name__}")


def without_credentials(value):
    """Also exclude credential fields nested in structured audit payloads."""
    if isinstance(value, dict):
        return {k: without_credentials(v) for k, v in value.items() if k not in SECRET_COLUMNS}
    if isinstance(value, list):
        return [without_credentials(v) for v in value]
    return value


def json_bytes(value) -> bytes:
    # JSONB snapshots can themselves contain exact numeric values. Python's
    # standard float decoder/encoder would round these before the archive exists.
    def encode(item):
        if isinstance(item, Decimal):
            if not item.is_finite():
                raise ValueError("Non-finite archive number")
            return str(item)
        if isinstance(item, dict):
            return "{" + ",".join(encode(k) + ":" + encode(v) for k, v in sorted(item.items())) + "}"
        if isinstance(item, list):
            return "[" + ",".join(encode(v) for v in item) + "]"
        return json.dumps(item, default=_json_default, ensure_ascii=False, allow_nan=False)
    return encode(value).encode("utf-8")


def add_member(archive, name, source, size):
    """Never preserve host paths, owners, permissions or timestamps."""
    info = tarfile.TarInfo(name)
    info.size, info.mode = size, 0o600
    archive.addfile(info, source)


def add_bytes(archive, name, content, hashes):
    add_member(archive, name, io.BytesIO(content), len(content))
    hashes[name] = hashlib.sha256(content).hexdigest()


def metadata_size(value):
    """What a decoded row costs in memory, the budget `decoded_metadata_bytes` of the capacity table bounds."""
    size = sys.getsizeof(value)
    if isinstance(value, dict):
        size += sum(metadata_size(k) + metadata_size(v) for k, v in value.items())
    elif isinstance(value, list):
        size += sum(metadata_size(item) for item in value)
    return size


class ArchiveMeter:
    """The figures `read_archive` compares with the capacity table, counted by the writer and by the download.

    `row` takes each line of an entity file as it is written or read back; `figures` takes the members of the closed
    archive and the size of its file. Each figure is the one the importer checks: a member's header, bytes and
    padding for the expanded size (checked after every header, and once more at the end when a zero tail follows the
    two end blocks), the manifest next to the rows for the size of one row, the originals apart from the metadata.
    """

    def __init__(self):
        self.rows = self.row_bytes = self.decoded_metadata_bytes = 0

    def row(self, line, decoded):
        """`line` is one line of an entity file with its newline; `decoded` is `json.loads(line, parse_float=Decimal)`."""
        self.rows += 1
        self.row_bytes = max(self.row_bytes, len(line))
        self.decoded_metadata_bytes += metadata_size(decoded)

    def figures(self, members, archive_bytes):
        figures = TransferFigures(archive_bytes=archive_bytes, rows=self.rows, row_bytes=self.row_bytes,
                                  decoded_metadata_bytes=self.decoded_metadata_bytes)
        total = 0
        for member in members:
            figures.members += 1
            total += member.size + tarfile.BLOCKSIZE
            figures.expanded_bytes = max(figures.expanded_bytes, total)
            total += -member.size % tarfile.BLOCKSIZE
            if member.name.startswith("documents/"):
                figures.document_bytes = max(figures.document_bytes, member.size)
            else:
                figures.metadata_bytes += member.size
            if member.name == "manifest.json":
                figures.row_bytes = max(figures.row_bytes, member.size)
        tail = -(total + 2 * tarfile.BLOCKSIZE) % tarfile.RECORDSIZE
        if tail:
            figures.expanded_bytes = max(figures.expanded_bytes, total + tail)
        return figures
