"""The one table of what a portable organization archive may hold, read by the import and by the export (#1332).

The import refuses an archive above any of these limits; the export measures the archive it wrote against the same
table and states the limits it exceeds (`exceeded_limits`), so that an administrator learns when the export is made,
not when the restore is refused. The only branch is the deployment fact that selects the hosted plan or unlimited
self-hosted usage (`get_deployment_policy().quota_enforcement`, the fact `get_quota_plan()` reads).

Both branches return today's values, as documented constants and not configuration keys. A limit changes here and
nowhere else; a test fails when a second limit constant or a size written into a refusal text appears in a module of
the export or import path (`backend/tests/test_transfer_capacity_guard.py`).
"""
from dataclasses import dataclass, fields

from app.core.deployment_policy import get_deployment_policy
from app.core.document_limits import MAX_UPLOAD_BYTES


@dataclass(frozen=True)
class TransferCapacity:
    """Each field is a limit `read_archive` compares one figure of the archive with; a figure equal to its limit passes."""
    # The compressed archive. The same number as the shared upload cap (the raw request of an upload is bounded by
    # that cap plus a 1 MiB multipart envelope in app/core/uploads.py until the chunked upload of #1336).
    archive_bytes: int
    # Every member's header, bytes and padding, and the zero tail after the end blocks.
    expanded_bytes: int
    # All members but the originals (entities, CSV companions, README, manifest).
    metadata_bytes: int
    # What the decoded rows cost in memory (`sys.getsizeof` over each decoded row), a conservative budget.
    decoded_metadata_bytes: int
    # One original (a `documents/` member).
    document_bytes: int
    # Regular members in the archive.
    members: int
    # Lines of all entity files.
    rows: int
    # One line of an entity file, newline included, and the manifest.
    row_bytes: int


@dataclass
class TransferFigures:
    """What an archive measures, field for field against `TransferCapacity`."""
    archive_bytes: int = 0
    expanded_bytes: int = 0
    metadata_bytes: int = 0
    decoded_metadata_bytes: int = 0
    document_bytes: int = 0
    members: int = 0
    rows: int = 0
    row_bytes: int = 0


@dataclass(frozen=True)
class ExceededLimit:
    name: str
    figure: int
    limit: int


_TODAYS_VALUES = TransferCapacity(
    archive_bytes=MAX_UPLOAD_BYTES,
    expanded_bytes=512 * 1024**2,
    metadata_bytes=32 * 1024**2,
    decoded_metadata_bytes=64 * 1024**2,
    document_bytes=64 * 1024**2,
    members=10_000,
    rows=20_000,
    row_bytes=2 * 1024**2,
)
HOSTED_CAPACITY = _TODAYS_VALUES
SELFHOST_CAPACITY = _TODAYS_VALUES


def get_transfer_capacity() -> TransferCapacity:
    return HOSTED_CAPACITY if get_deployment_policy().quota_enforcement else SELFHOST_CAPACITY


def exceeded_limits(figures: TransferFigures, capacity: TransferCapacity) -> tuple[ExceededLimit, ...]:
    """The limits `figures` exceed, in the order of the table; empty when the import accepts the archive."""
    return tuple(ExceededLimit(field.name, getattr(figures, field.name), getattr(capacity, field.name))
                 for field in fields(capacity) if getattr(figures, field.name) > getattr(capacity, field.name))


def format_count(value: int) -> str:
    """A count with the German thousands point, as the refusal texts have always written it (`10.000`)."""
    return f"{value:,}".replace(",", ".")
