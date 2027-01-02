import asyncio
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import app.declarations.pipeline as pipeline_module
from tests.declaration_queue_fixture import queue_fixture
from app.core.config import settings
from app.core.db import get_worker_tenant_session as get_tenant_session
from app.core.storage import compute_sha256
from app.declarations.pipeline import (
    DeclarationPipeline,
    PipelineFailure,
    _Ledger,
    _candidate_drafts,
    _merge_facts,
    _serialize_provider_request,
    _unit_value,
    _unwrap,
    _with_recheck_route_metadata,
    _apply_recheck_route_metadata,
    _values_semantically_equal,
)
from app.declarations.evidence import EvidenceTextIndex
from app.declarations.openai_provider import OpenAiDeclarationProvider
from app.declarations.fake_provider import FakeDocumentReadingProvider
from app.declarations.preflight import DocumentIntegrityError, PdfPreflight
from app.declarations.observability import ProviderPassMetadata
from app.declarations.provider import DocumentInput, PageImage, PageInput, ProviderCallResult, ProviderFailure, ProviderReservationEstimate, ProviderUsage
from app.declarations.schemas import (
    AdditionalFactPayload,
    CoreExtractionOutput,
    DecimalValue,
    DocumentInventoryOutput,
    FactPayload,
    IntegerValue,
    MeaFraction,
    ReconciliationAnswer,
    ReconciliationOutput,
    ReadingBlock,
    RuleExtractionOutput,
    RulePayload,
    TargetedRecheckOutput,
    TextValue,
)
from app.models.declaration_candidate import (
    DeclarationCandidate,
    DeclarationCandidateEvidence,
    DeclarationCandidateIssue,
)
from app.models.declaration_import import (
    DeclarationExtractionRun,
    DeclarationImport,
    DeclarationImportDocument,
    DeclarationImportPass,
)
from app.models.property import Property
from app.models.property_document import PropertyDocument
from app.models.unit import Unit
from app.repositories.declaration_candidate_repo import (
    DeclarationCandidateRepository,
    DraftCandidate,
    DraftEvidence,
    DraftIssue,
)
from app.repositories.declaration_import_repo import DeclarationImportRepository
from app.repositories.declaration_import_repo import WorkerLease
from app.services.declaration_import_service import DeclarationImportService
from app.declarations.validation import ValidationIssue, validate_reconciliation
from app.workers.declaration_import import DeclarationImportWorker
from tests.declaration_fixtures import DeclarationProcessingGate, make_text_pdf


_vision_png = io.BytesIO()
Image.new("RGB", (1, 1), "white").save(_vision_png, format="PNG")
_VISION_DATA_URL = "data:image/png;base64," + base64.b64encode(_vision_png.getvalue()).decode("ascii")


def test_pipeline_module_is_available() -> None:
    assert DeclarationPipeline is not None


def test_malformed_success_usage_charges_reservation_and_fails_closed() -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input")
    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        _unwrap(
            ProviderCallResult(
                output=DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]),
                usage=None,  # type: ignore[arg-type]
            ),
            DocumentInventoryOutput,
            ledger,
            reservation,
        )
    assert ledger.input_tokens == reservation.input_tokens
    assert ledger.output_tokens == reservation.output_tokens


def test_usage_over_reservation_records_actual_before_stopping() -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input")
    metadata = _safe_attempt_metadata()
    result = ProviderCallResult(
        output=DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]),
        usage=ProviderUsage(reservation.input_tokens + 1, 1, Decimal("0"), 1),
        metadata=metadata,
        attempt_metadata=(metadata,),
    )
    with pytest.raises(PipelineFailure, match="PROVIDER_USAGE_EXCEEDED_RESERVATION"):
        _unwrap(result, DocumentInventoryOutput, ledger, reservation)
    assert ledger.input_tokens == reservation.input_tokens + 1
    assert len(ledger.pass_entries) == 1


def _safe_attempt_metadata(
    *,
    failure_class: str | None = None,
    attempt_no: int = 1,
    stage: str = "provider",
    pass_id: str = "inventory",
    usage: ProviderUsage | None = None,
) -> ProviderPassMetadata:
    observed = usage or ProviderUsage(1, 1, Decimal("0"), 1)
    route_reasons = (
        (failure_class,)
        if failure_class
        in {
            "PROVIDER_REFUSAL",
            "PROVIDER_INCOMPLETE",
            "PROVIDER_TIMEOUT",
            "PROVIDER_SCHEMA_FAILURE",
        }
        else ()
    )
    return ProviderPassMetadata.from_values(
        pass_id=pass_id,
        attempt_no=attempt_no,
        stage=stage,
        configured_model="gpt-5.6-luna",
        returned_model_id="gpt-5.6-luna",
        reasoning_effort="medium",
        request_id=None,
        prompt_version="test-v1",
        prompt_sha256="0" * 64,
        schema_version="1",
        schema_sha256="1" * 64,
        harness_version="1",
        harness_sha256="2" * 64,
        input_tokens=observed.input_tokens,
        cached_input_tokens=observed.cached_input_tokens,
        cache_write_input_tokens=observed.cache_write_input_tokens,
        output_tokens=observed.output_tokens,
        estimated_cost_usd=observed.cost_usd,
        latency_ms=1,
        retry_count=attempt_no - 1,
        route_action="HUMAN_REVIEW" if failure_class else "NONE",
        route_reason_codes=route_reasons,
        failure_class=failure_class,
    )


def test_unwrap_collects_safe_success_attempt_metadata_in_memory() -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input")
    metadata = _safe_attempt_metadata()
    result = ProviderCallResult(
        output=DocumentInventoryOutput(
            documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]
        ),
        usage=ProviderUsage(1, 1, Decimal("0"), 1),
        metadata=metadata,
        attempt_metadata=(metadata,),
    )

    _unwrap(result, DocumentInventoryOutput, ledger, reservation)

    assert len(ledger.pass_entries) == 1
    assert ledger.pass_entries[0].as_safe_dict()["pass_id"] == "inventory"


@pytest.mark.parametrize("usage_complete", ["false", 0, 1, None])
def test_unwrap_rejects_non_boolean_usage_completeness_before_settlement(
    usage_complete: object,
) -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input")
    metadata = _safe_attempt_metadata()
    result = ProviderCallResult(
        output=DocumentInventoryOutput(
            documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]
        ),
        usage=ProviderUsage(1, 1, Decimal("0"), 1),
        metadata=metadata,
        attempt_metadata=(metadata,),
        usage_complete=usage_complete,  # type: ignore[arg-type]
    )

    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        _unwrap(result, DocumentInventoryOutput, ledger, reservation)

    assert ledger.input_tokens == reservation.input_tokens
    assert ledger.output_tokens == reservation.output_tokens
    assert ledger.pass_entries == []


@pytest.mark.parametrize("case", ["missing", "cardinality", "sequence", "final"])
def test_unwrap_rejects_inconsistent_attempt_metadata_atomically(case: str) -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input")
    first = _safe_attempt_metadata()
    second = _safe_attempt_metadata(attempt_no=2, stage="schema_repair")
    metadata = second
    attempts = (first, second)
    attempt_count = 2
    if case == "missing":
        attempts = ()
        metadata = None
        attempt_count = 1
    elif case == "cardinality":
        attempts = (first,)
    elif case == "sequence":
        attempts = (first, first)
    elif case == "final":
        metadata = first
    result = ProviderCallResult(
        output=DocumentInventoryOutput(
            documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]
        ),
        usage=ProviderUsage(2, 1, Decimal("0"), attempt_count),
        metadata=metadata,
        attempt_metadata=attempts,
    )

    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        _unwrap(result, DocumentInventoryOutput, ledger, reservation)

    assert ledger.pass_entries == []


def test_unwrap_retains_conservative_reservation_when_usage_observation_is_incomplete() -> None:
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    reservation = ledger.reserve("input", reserved_input_tokens=20)
    ledger.charge_reservation(reservation)
    metadata = _safe_attempt_metadata()
    repair_metadata = _safe_attempt_metadata(attempt_no=2, stage="schema_repair")
    result = ProviderCallResult(
        output=DocumentInventoryOutput(
            documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]
        ),
        usage=ProviderUsage(7, 1, Decimal("0"), 2),
        metadata=repair_metadata,
        attempt_metadata=(metadata, repair_metadata),
        usage_complete=False,
    )

    _unwrap(
        result,
        DocumentInventoryOutput,
        ledger,
        reservation,
        reservation_already_charged=True,
    )

    assert ledger.input_tokens == reservation.input_tokens
    assert ledger.output_tokens == reservation.output_tokens
    assert ledger.cost_usd == reservation.cost_usd
    assert ledger.attempts == 2
    assert ledger.pass_entries


def test_recheck_attempt_metadata_keeps_vision_route_on_success() -> None:
    metadata = _safe_attempt_metadata()
    raw = ProviderCallResult(
        output=DocumentInventoryOutput(
            documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}]
        ),
        usage=ProviderUsage(1, 1, Decimal("0"), 1),
        metadata=metadata,
        attempt_metadata=(metadata,),
    )

    routed = _with_recheck_route_metadata(raw, ("LOW_PAGE_QUALITY", "untrusted"))

    assert isinstance(routed, ProviderCallResult)
    assert routed.metadata is not None
    assert routed.metadata.route_action == "VISION_RECHECK"
    assert routed.metadata.route_reason_codes == ("LOW_PAGE_QUALITY",)


def test_recheck_success_route_rejects_missing_final_metadata_before_decoration() -> None:
    metadata = _safe_attempt_metadata(pass_id="recheck")
    raw = ProviderCallResult(
        output=TargetedRecheckOutput(),
        usage=ProviderUsage(1, 1, Decimal("0"), 1),
        metadata=None,
        attempt_metadata=(metadata,),
    )

    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        _with_recheck_route_metadata(raw, ("LOW_PAGE_QUALITY",))


def test_recheck_failure_metadata_keeps_vision_route_and_failure_class() -> None:
    metadata = _safe_attempt_metadata(failure_class="PROVIDER_TIMEOUT")
    error = ProviderFailure(
        "PROVIDER_TIMEOUT", True, "safe", attempt_metadata=(metadata,)
    )

    _apply_recheck_route_metadata(error, ("EVIDENCE_QUOTE_NOT_FOUND",))

    assert error.metadata is not None
    assert error.metadata.route_action == "VISION_RECHECK"
    assert error.metadata.route_reason_codes == ("EVIDENCE_QUOTE_NOT_FOUND",)
    assert error.metadata.failure_class == "PROVIDER_TIMEOUT"


def test_recheck_failure_route_rejects_inconsistent_final_metadata_before_decoration() -> None:
    first = _safe_attempt_metadata(
        failure_class="PROVIDER_TIMEOUT", pass_id="recheck"
    )
    inconsistent = _safe_attempt_metadata(
        failure_class="PROVIDER_TIMEOUT",
        pass_id="recheck",
        attempt_no=2,
        stage="schema_repair",
    )
    error = ProviderFailure(
        "PROVIDER_TIMEOUT",
        True,
        "safe",
        attempt_metadata=(first,),
        metadata=inconsistent,
        attempt_count=1,
    )

    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        _apply_recheck_route_metadata(error, ("EVIDENCE_QUOTE_NOT_FOUND",))


@pytest.mark.asyncio
async def test_call_collects_safe_failure_attempt_metadata_in_memory() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings

    async def checkpoint(_ledger) -> None:
        return None

    async def fail(*_args, **_kwargs):
        metadata = _safe_attempt_metadata(failure_class="PROVIDER_TIMEOUT")
        raise ProviderFailure(
            "PROVIDER_TIMEOUT", True, "safe", attempt_metadata=(metadata,)
        )

    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(
        inventory=fail,
        estimate_reservation=lambda *_args, **_kwargs: ProviderReservationEstimate(1, 1, (1,)),
    )
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)

    with pytest.raises(ProviderFailure):
        await pipeline._call("inventory", (), ledger, DocumentInventoryOutput)

    assert len(ledger.pass_entries) == 1
    assert ledger.pass_entries[0].failure_class == "PROVIDER_TIMEOUT"


@pytest.mark.asyncio
async def test_call_rejects_invalid_failure_contract_before_usage_branch() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings

    async def checkpoint(_ledger) -> None:
        return None

    async def fail(*_args, **_kwargs):
        first = _safe_attempt_metadata(failure_class="PROVIDER_TIMEOUT")
        second = _safe_attempt_metadata(
            failure_class="PROVIDER_TIMEOUT", attempt_no=2, stage="schema_repair"
        )
        error = ProviderFailure(
            "PROVIDER_TIMEOUT",
            True,
            "safe",
            attempt_metadata=(first, second),
            attempt_count=2,
        )
        error.usage_complete = "false"  # type: ignore[assignment]
        raise error

    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(
        inventory=fail,
        estimate_reservation=lambda *_args, **_kwargs: ProviderReservationEstimate(1, 1, (1,)),
    )
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)

    with pytest.raises(PipelineFailure, match="PROVIDER_RESULT_INVALID"):
        await pipeline._call("inventory", (), ledger, DocumentInventoryOutput)

    assert ledger.pass_entries == []


# ---- a failed request is booked by whether it can have left the host (issue #833) ---------------------------
#
# The import reserves a request durably before it leaves (the reservation is part of the checkpointed totals) and, once
# it failed, keeps that reservation when the request may have been sent without usage being reported. A request that
# provably never left (``not_sent``) consumed nothing: its reservation is given back, so that a retried import does
# not pile up spending for requests nobody received.

_PAGE = PageImage(document_key="d", pdf_page=1, media_type="image/png", data=b"png")
_DOCUMENT_INVENTORY = DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "D"}])


def _failed_call_site(site: str, failure: ProviderFailure):
    """The pipeline with one provider that fails every request with ``failure``, the ledger and the checkpoints it wrote."""
    checkpoints: list[tuple[int, int, Decimal, int]] = []

    async def checkpoint(ledger, *, reading=None) -> None:
        checkpoints.append((ledger.input_tokens, ledger.output_tokens, ledger.cost_usd, ledger.attempts))

    async def fail(*_args, **_kwargs):
        raise failure

    estimate = lambda *_args, **_kwargs: ProviderReservationEstimate(1, 1, (1,))  # noqa: E731
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(inventory=fail, reconcile=fail, recheck=fail, estimate_reservation=estimate)
    pipeline._reading_provider = SimpleNamespace(read_page=fail, estimate_reservation=estimate)
    pipeline._reading_model = "gpt-5.4-mini"
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    runs = {
        "call": lambda: pipeline._call("inventory", (), ledger, DocumentInventoryOutput),
        "reconcile": lambda: pipeline._call_reconcile(
            _DOCUMENT_INVENTORY, CoreExtractionOutput(units=[], facts=[]), RuleExtractionOutput(rules=[]), ledger),
        "recheck": lambda: pipeline._call_recheck_batch((), ("LOW_PAGE_QUALITY",), ("rule:heating",), ledger),
        "reading": lambda: pipeline._read_one(
            ledger, SimpleNamespace(exclude_wait=lambda _seconds: None), _PAGE, uuid.uuid4()),
    }
    return ledger, checkpoints, runs[site]


def _failure(code: str = "PROVIDER_CONNECTION_ERROR", *, pass_id: str = "inventory", **options) -> ProviderFailure:
    metadata = _safe_attempt_metadata(failure_class=code, pass_id=pass_id)
    return ProviderFailure(code, True, "safe", attempt_metadata=(metadata,), **options)


_SITES = ["call", "reconcile", "recheck", "reading"]


@pytest.mark.asyncio
@pytest.mark.parametrize("site", _SITES)
async def test_a_request_that_never_left_gives_its_reservation_back(site) -> None:
    ledger, checkpoints, run = _failed_call_site(site, _failure(not_sent=True))
    with pytest.raises(ProviderFailure):
        await run()
    # The reservation was durable before the request (the first checkpoint) and is gone from the last one; the attempt
    # stays on record, as does its pass-ledger entry.
    assert checkpoints[0][0] == 1 and checkpoints[0][1] > 0 and checkpoints[0][2] > 0
    assert checkpoints[-1] == (0, 0, Decimal("0"), 1)
    assert (ledger.input_tokens, ledger.output_tokens, ledger.cost_usd) == (0, 0, Decimal("0"))
    assert [entry.failure_class for entry in ledger.pass_entries] == ["PROVIDER_CONNECTION_ERROR"]


@pytest.mark.asyncio
@pytest.mark.parametrize("site", _SITES)
async def test_a_request_that_may_have_been_sent_keeps_its_reservation(site) -> None:
    ledger, checkpoints, run = _failed_call_site(site, _failure("PROVIDER_TIMEOUT"))
    with pytest.raises(ProviderFailure):
        await run()
    # Unknown is not zero: what the request consumed is not known, so the durable reservation stays booked.
    assert checkpoints[0] == checkpoints[-1] and checkpoints[-1][0] == 1 and checkpoints[-1][2] > 0
    assert (ledger.input_tokens, ledger.cost_usd) == (checkpoints[-1][0], checkpoints[-1][2])


@pytest.mark.asyncio
async def test_repeated_requests_that_never_left_do_not_accumulate_in_the_ledger() -> None:
    ledger, checkpoints, run = _failed_call_site("call", _failure(not_sent=True))
    for _ in range(3):
        with pytest.raises(ProviderFailure):
            await run()
    assert (ledger.input_tokens, ledger.output_tokens, ledger.cost_usd) == (0, 0, Decimal("0"))


@pytest.mark.asyncio
async def test_a_failure_that_reports_usage_is_never_released_even_if_it_claims_not_to_have_been_sent() -> None:
    usage = ProviderUsage(1, 5, Decimal("0.00001"), 1)
    ledger, checkpoints, run = _failed_call_site("call", _failure("PROVIDER_REFUSAL", usage=usage, not_sent=True, usage_complete=True))
    with pytest.raises(ProviderFailure) as raised:
        await run()
    assert raised.value.not_sent is False
    assert (ledger.input_tokens, ledger.output_tokens, ledger.cost_usd) == (1, 5, Decimal("0.00001"))


@pytest.mark.asyncio
async def test_a_connection_refused_by_a_real_transport_gives_the_import_its_reservation_back() -> None:
    from tests.local_provider_endpoints import closed_port, provider_for

    provider = provider_for("openai_compatible", f"http://127.0.0.1:{closed_port()}/v1")
    checkpoints: list[Decimal] = []

    async def checkpoint(ledger, *, reading=None) -> None:
        checkpoints.append(ledger.cost_usd)

    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    pipeline._checkpoint = checkpoint
    pipeline._provider = provider
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    document = DocumentInput("d", (PageInput("d", 1, "Teilungserklärung", 1.0),))
    try:
        with pytest.raises(ProviderFailure) as raised:
            await pipeline._call("inventory", (document,), ledger, DocumentInventoryOutput)
    finally:
        await provider._client.close()
    assert raised.value.not_sent is True
    assert checkpoints[0] > 0, "the request was reserved before it was tried"
    assert ledger.input_tokens == 0 and ledger.output_tokens == 0 and ledger.cost_usd == 0
    assert len(ledger.pass_entries) == 1


def test_output_allowances_descend_exactly_across_logical_calls() -> None:
    configured = settings.model_copy(
        update={"declaration_provider_max_output_tokens_per_call": 10}
    )
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 25, Decimal("1"), configured)
    reservations = []
    for _ in range(3):
        reservation = ledger.reserve("input")
        reservations.append(reservation.output_tokens)
        ledger.charge_reservation(reservation)
    assert reservations == [10, 10, 5]
    assert ledger.output_allowance() == 0


@pytest.fixture
def default_limits():
    """The shipped per-import and per-call limits, whatever the test environment sets."""
    fields = type(settings).model_fields
    names = (
        "declaration_max_input_tokens",
        "declaration_max_output_tokens",
        "declaration_max_cost_usd",
        "declaration_provider_max_output_tokens_per_call",
    )
    return settings.model_copy(update={name: fields[name].default for name in names})


def _default_ledger(configured, *, cost_cap=None) -> _Ledger:
    return _Ledger(
        0, 0, Decimal("0"), 0, configured.declaration_max_input_tokens, configured.declaration_max_output_tokens,
        configured.declaration_max_cost_usd if cost_cap is None else cost_cap, configured, model="gpt-5.6-luna",
    )


def test_default_allowance_settles_a_metered_answer_above_twelve_thousand_tokens(default_limits) -> None:
    ledger = _default_ledger(default_limits)
    reservation = ledger.reserve("synthetic", reserved_input_tokens=100)
    ledger.charge_reservation(reservation)

    ledger.settle_reservation(ProviderUsage(100, 12_001, Decimal("0.0144212"), 1), reservation)

    assert reservation.output_tokens == 24_000
    assert ledger.output_tokens == 12_001


def test_default_allowance_final_call_is_bounded_by_what_the_import_has_left(default_limits) -> None:
    ledger = _default_ledger(default_limits)
    reservations = []
    while ledger.output_allowance() > 0:
        reservation = ledger.reserve("synthetic")
        reservations.append(reservation.output_tokens)
        ledger.charge_reservation(reservation)

    # 500,000 output tokens per import: twenty full calls and a last one of the 20,000 that remain.
    assert reservations == [24_000] * 20 + [20_000]
    assert ledger.output_tokens == default_limits.declaration_max_output_tokens
    with pytest.raises(PipelineFailure, match="IMPORT_TOKEN_BUDGET_EXCEEDED"):
        ledger.reserve("synthetic")


@pytest.mark.asyncio
async def test_default_allowance_worst_case_over_the_cost_cap_is_refused_before_any_provider_request(default_limits) -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = default_limits
    called = False

    async def checkpoint(_ledger) -> None:
        return None

    async def should_not_run(*_args, **_kwargs) -> None:
        nonlocal called
        called = True

    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(
        inventory=should_not_run,
        estimate_reservation=lambda *_args, **_kwargs: ProviderReservationEstimate(100, 1, (100,)),
    )
    # 24,000 output tokens at 1.20 USD per million alone reserve 0.0288 USD, 12,000 would reserve 0.0144 USD.
    cap = Decimal("0.02")
    ledger = _default_ledger(default_limits, cost_cap=cap)

    with pytest.raises(PipelineFailure, match="IMPORT_COST_BUDGET_EXCEEDED"):
        await pipeline._call("inventory", (), ledger, DocumentInventoryOutput)

    assert called is False
    assert (ledger.input_tokens, ledger.output_tokens, ledger.cost_usd) == (0, 0, Decimal("0"))
    # The allowance, not the cap or the request, is what makes it too dear: at the former 12,000 it fits.
    former = default_limits.model_copy(update={"declaration_provider_max_output_tokens_per_call": 12_000})
    assert _default_ledger(former, cost_cap=cap).reserve("synthetic", reserved_input_tokens=100).output_tokens == 12_000


@pytest.mark.asyncio
async def test_pre_call_checkpoint_loss_prevents_provider_request() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    called = False

    async def lose_lease(_ledger) -> None:
        raise PipelineFailure("LEASE_LOST")

    async def should_not_run(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("provider must not be called")

    pipeline._checkpoint = lose_lease
    pipeline._provider = SimpleNamespace(
        inventory=should_not_run,
        estimate_reservation=lambda *_args, **_kwargs: ProviderReservationEstimate(10, 1, (10,)),
    )
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._call("inventory", (), ledger, DocumentInventoryOutput)
    assert called is False
    assert ledger.input_tokens > 0


@pytest.mark.asyncio
async def test_pipeline_reserves_luna_cache_write_worst_case_before_provider_request() -> None:
    configured = settings.model_copy(
        update={"declaration_provider_max_output_tokens_per_call": 10}
    )
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    called = False

    async def checkpoint(_ledger) -> None:
        return None

    async def should_not_run(*_args, **_kwargs) -> None:
        nonlocal called
        called = True

    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(
        inventory=should_not_run,
        estimate_reservation=lambda *_args, **_kwargs: ProviderReservationEstimate(100, 1, (100,)),
    )
    # 100 input tokens at the ordinary 0.20 rate plus ten output tokens at
    # 1.20 would fit exactly.  A Luna cache write costs 1.25x the ordinary
    # input rate and must be reserved before the provider is reachable.
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("0.000032"), configured)

    with pytest.raises(PipelineFailure, match="IMPORT_COST_BUDGET_EXCEEDED"):
        await pipeline._call("inventory", (), ledger, DocumentInventoryOutput)

    assert called is False
    assert ledger.cost_usd == Decimal("0")


@pytest.mark.asyncio
async def test_full_serialized_request_cap_fails_before_provider_call() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings.model_copy(update={"declaration_provider_batch_chars": 10})
    called = False

    async def checkpoint(_ledger) -> None:
        return None

    async def should_not_run(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("provider must not receive an over-cap request")

    pipeline._checkpoint = checkpoint
    pipeline._provider = SimpleNamespace(inventory=should_not_run)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), pipeline._settings)
    documents = (DocumentInput("d", (PageInput("d", 1, "text", 1.0),)),)
    with pytest.raises(PipelineFailure, match="PROVIDER_REQUEST_CHAR_LIMIT_EXCEEDED"):
        await pipeline._call("inventory", documents, ledger, DocumentInventoryOutput)
    assert called is False


def test_serialized_recheck_envelope_redacts_image_data_url() -> None:
    image = "data:image/png;base64,super-secret-image-bytes"
    serialized = _serialize_provider_request(
        "recheck",
        documents=(DocumentInput("d", (PageInput("d", 1, "text", 1.0, image),)),),
        issue_codes=("LOW_PAGE_QUALITY",),
        subject_keys=(),
    )

    assert image not in serialized
    assert "<image-data-url-omitted>" in serialized


def test_fixed_pass_page_batching_maps_unrepresentable_page_to_stable_cap_code() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings.model_copy(update={"declaration_provider_batch_chars": 10})

    with pytest.raises(PipelineFailure, match="PROVIDER_REQUEST_CHAR_LIMIT_EXCEEDED"):
        pipeline._page_batches((PageInput("d", 1, "text", 1.0),))


@pytest.mark.asyncio
async def test_missing_provider_estimator_fails_closed_before_provider_call() -> None:
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    called = False

    async def should_not_run(*_args, **_kwargs):
        nonlocal called
        called = True

    pipeline._provider = SimpleNamespace(inventory=should_not_run)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    documents = (DocumentInput("d", (PageInput("d", 1, "text", 1.0),)),)

    with pytest.raises(PipelineFailure, match="PROVIDER_RESERVATION_ESTIMATE_INVALID"):
        await pipeline._call("inventory", documents, ledger, DocumentInventoryOutput)
    assert called is False


class _ResponsesMock:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)

    async def parse(self, **_kwargs):
        return self._outcomes.pop(0)


@pytest.mark.asyncio
async def test_real_adapter_estimate_settles_tiny_inventory_without_overage() -> None:
    output = DocumentInventoryOutput(
        documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]
    )
    documents = (DocumentInput("d", (PageInput("d", 1, "x", 1.0),)),)
    client = SimpleNamespace(responses=_ResponsesMock([]))
    provider = OpenAiDeclarationProvider(
        client=client,
        primary_model="gpt-5.6-luna",
        escalation_model="gpt-5.4-mini",
    )
    estimate = provider.estimate_reservation(
        "inventory", documents=documents, max_output_tokens=10
    )
    client.responses._outcomes.append(
        SimpleNamespace(
            output_parsed=output,
            usage=SimpleNamespace(
                input_tokens=estimate.attempt_input_tokens[0],
                output_tokens=1,
                input_tokens_details=SimpleNamespace(
                    cached_tokens=0, cache_write_tokens=0
                ),
            ),
            status="completed",
            refusal=None,
        )
    )
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings.model_copy(
        update={"declaration_provider_max_output_tokens_per_call": 10}
    )
    pipeline._provider = provider

    async def checkpoint(_ledger):
        return None

    pipeline._checkpoint = checkpoint
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), pipeline._settings)
    result = await pipeline._call("inventory", documents, ledger, DocumentInventoryOutput)

    assert result == output
    assert ledger.input_tokens == estimate.attempt_input_tokens[0]
    assert ledger.output_tokens == 1


@pytest.mark.asyncio
async def test_real_adapter_repair_usage_is_settled_once_within_aggregate_reservation() -> None:
    output = DocumentInventoryOutput(
        documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]
    )
    documents = (DocumentInput("d", (PageInput("d", 1, "x", 1.0),)),)
    client = SimpleNamespace(responses=_ResponsesMock([]))
    provider = OpenAiDeclarationProvider(
        client=client,
        primary_model="gpt-5.6-luna",
        escalation_model="gpt-5.4-mini",
    )
    estimate = provider.estimate_reservation(
        "inventory", documents=documents, max_output_tokens=10
    )
    client.responses._outcomes.extend(
        [
            SimpleNamespace(
                output_parsed=None,
                usage=SimpleNamespace(
                    input_tokens=estimate.attempt_input_tokens[0],
                    output_tokens=1,
                    input_tokens_details=SimpleNamespace(
                        cached_tokens=0, cache_write_tokens=0
                    ),
                ),
                status="completed",
                refusal=None,
            ),
            SimpleNamespace(
                output_parsed=output,
                usage=SimpleNamespace(
                    input_tokens=estimate.attempt_input_tokens[1],
                    output_tokens=1,
                    input_tokens_details=SimpleNamespace(
                        cached_tokens=0, cache_write_tokens=0
                    ),
                ),
                status="completed",
                refusal=None,
            ),
        ]
    )
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings.model_copy(
        update={"declaration_provider_max_output_tokens_per_call": 10}
    )
    pipeline._provider = provider

    async def checkpoint(_ledger):
        return None

    pipeline._checkpoint = checkpoint
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), pipeline._settings)
    await pipeline._call("inventory", documents, ledger, DocumentInventoryOutput)

    assert ledger.input_tokens == estimate.input_tokens
    assert ledger.output_tokens == 2
    assert ledger.attempts == 2


def test_equal_fact_merge_unions_evidence_min_confidence_and_issue_codes() -> None:
    base = {
        "subject_key": "property:new",
        "field": "street",
        "raw_value": "Talstraße 1",
        "normalized_value": {"kind": "TEXT", "value": "Talstraße 1"},
    }
    first = FactPayload.model_validate(
        {
            **base,
            "confidence": 0.95,
            "issues": ["first"],
            "evidence": [{"document_key": "d", "pdf_page": 1, "quote": "A"}],
        }
    )
    second = FactPayload.model_validate(
        {
            **base,
            "confidence": 0.86,
            "issues": ["second"],
            "evidence": [{"document_key": "d", "pdf_page": 2, "quote": "B"}],
        }
    )
    merged = _merge_facts([[first], [second]])
    assert len(merged) == 1
    assert merged[0].confidence == 0.86
    assert merged[0].issues == ["first", "second"]
    assert [item.pdf_page for item in merged[0].evidence] == [1, 2]


def test_each_conflicting_fixed_fact_gets_its_own_candidate_bound_blocker() -> None:
    evidence = [{"document_key": "d", "pdf_page": 1, "quote": "Beleg"}]
    facts = [
        FactPayload(subject_key="property:new", field="street", raw_value=value, normalized_value=TextValue(kind="TEXT", value=value), confidence=0.9, evidence=evidence)
        for value in ("Talstraße 1", "Talstraße 2")
    ] + [
        FactPayload(subject_key="property:new", field="city", raw_value=value, normalized_value=TextValue(kind="TEXT", value=value), confidence=0.9, evidence=evidence)
        for value in ("Düsseldorf", "Köln")
    ]
    imported = SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None)
    drafts, issues = _candidate_drafts(
        imported,
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        ReconciliationOutput(facts=facts, rules=[]),
        (),
        {"d": uuid.uuid4()},
        None,
        (),
    )

    assert {item.candidate_stable_key for item in issues if item.code == "CONFLICTING_ALTERNATIVES"} == {
        "fact:property:new:street",
        "fact:property:new:city",
    }
    assert {draft.stable_key for draft in drafts} >= {
        "fact:property:new:street",
        "fact:property:new:city",
    }


@pytest.mark.parametrize(
    "subject, values, candidate_type",
    [
        ("property", {"street": "Lindenweg 1", "city": "Berlin"}, "PROPERTY_FIELD"),
        ("unit", {"number": "1", "usage_type": "WOHNUNG"}, "UNIT_CREATE"),
        ("legal_reference", {"reference_type": "GRUNDBUCH", "district": "Berlin"}, "LEGAL_REFERENCE"),
        ("assignment", {"assignment_type": "SONDERNUTZUNG", "designation": "Stellplatz 1"}, "ASSIGNMENT"),
    ],
)
def test_valid_bare_core_subjects_produce_unique_approval_shaped_drafts(
    subject, values, candidate_type
) -> None:
    evidence = [{"document_key": "d", "pdf_page": 1, "quote": "Synthetic evidence"}]
    normalized = {field: {"kind": "TEXT", "value": value} for field, value in values.items()}
    output = ReconciliationOutput(
        facts=[
            FactPayload(
                subject_key=subject,
                field=field,
                raw_value=values[field],
                normalized_value=value,
                confidence=0.9,
                evidence=evidence,
            )
            for field, value in normalized.items()
        ],
        rules=[],
    )

    drafts, issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        output,
        (),
        {"d": uuid.uuid4()},
        None,
        (),
    )

    assert len({draft.stable_key for draft in drafts}) == len(drafts)
    assert {draft.subject_key for draft in drafts} == {subject}
    assert {draft.candidate_type for draft in drafts} == {candidate_type}
    if candidate_type == "PROPERTY_FIELD":
        assert {draft.field_key: draft.proposed_value_json for draft in drafts} == normalized
    else:
        draft, = drafts
        assert draft.field_key is None
        assert draft.proposed_value_json == normalized
    assert not issues


def test_duplicate_unit_number_validation_includes_bare_unit_subjects() -> None:
    evidence = [{"document_key": "d", "pdf_page": 1, "quote": "Einheit 1"}]
    output = ReconciliationOutput(
        facts=[
            FactPayload(
                subject_key=subject,
                field="number",
                raw_value="1",
                normalized_value=TextValue(kind="TEXT", value="1"),
                confidence=0.9,
                evidence=evidence,
            )
            for subject in ("unit", "unit:other")
        ],
        rules=[],
        mea_set_status="PARTIAL",
    )

    issues = validate_reconciliation(output, {"d": 1}, declared_mea_denominator=1)

    assert [issue.code for issue in issues] == ["DUPLICATE_UNIT_NUMBER", "MEA_TOTAL_STATUS_UNKNOWN"]


def test_additional_management_fact_becomes_a_valid_narrow_rule_candidate() -> None:
    document_id = uuid.uuid4()
    additional_fact = AdditionalFactPayload(
        subject_key="additional:heating-cost-allocation",
        label="Heizkostenverteilung",
        value="Die Heizkosten werden nach Verbrauch und Wohnfläche verteilt.",
        management_relevance="Bei Jahresabrechnungen und Wirtschaftsplänen berücksichtigen.",
        evidence=[{"document_key": "d", "pdf_page": 3, "quote": "Heizkosten nach Verbrauch und Fläche."}],
        confidence=0.91,
        clarification_needed=False,
    )

    drafts, _issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        ReconciliationOutput(facts=[], rules=[], additional_facts=[additional_fact]),
        (),
        {"d": document_id},
        None,
        (),
    )

    candidate = next(item for item in drafts if item.stable_key == "additional-rule:additional:heating-cost-allocation")
    assert candidate.proposed_value_json == {
        "topic": "sonstige_relevante_information",
        "title": "Heizkostenverteilung",
        "summary": "Die Heizkosten werden nach Verbrauch und Wohnfläche verteilt.",
        "scope": {"additional_scope": ["additional:heating-cost-allocation"]},
        "effect": {"administrative_note": "Bei Jahresabrechnungen und Wirtschaftsplänen berücksichtigen."},
        "clarification_needed": False,
    }
    assert candidate.evidence[0].field_path is None


def test_rule_and_additional_fact_with_same_subject_remain_separate_candidates_with_own_evidence() -> None:
    document_id = uuid.uuid4()
    rule_evidence = [{"document_key": "d", "pdf_page": 3, "quote": "Heizkosten nach Verbrauch."}]
    additional_evidence = [{"document_key": "d", "pdf_page": 3, "quote": "Heizkosten nach Fläche."}]
    rule = RulePayload(
        subject_key="rule:heating-cost-allocation",
        topic="heating_costs",
        title="Heizkostenverteilung",
        summary="Die Heizkosten werden nach Verbrauch und Wohnfläche verteilt.",
        scope={"all_units": True},
        effect={"administrative_note": "Regelmäßig in der Abrechnung beachten."},
        evidence=rule_evidence,
        confidence=0.91,
        clarification_needed=False,
    )
    additional_fact = AdditionalFactPayload(
        subject_key="rule:heating-cost-allocation",
        label="Heizkostenverteilung",
        value="Die Heizkosten werden nach Verbrauch und Wohnfläche verteilt.",
        management_relevance="Bei Jahresabrechnungen und Wirtschaftsplänen berücksichtigen.",
        evidence=additional_evidence,
        confidence=0.91,
        clarification_needed=False,
    )

    drafts, issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        ReconciliationOutput(facts=[], rules=[rule], additional_facts=[additional_fact]),
        (),
        {"d": document_id},
        None,
        (),
    )

    matching = [draft for draft in drafts if draft.candidate_type == "RULE" and draft.subject_key == rule.subject_key]
    assert len(matching) == 2
    by_key = {draft.stable_key: draft for draft in matching}
    assert set(by_key) == {
        "rule:rule:heating-cost-allocation",
        "additional-rule:rule:heating-cost-allocation",
    }
    assert by_key["rule:rule:heating-cost-allocation"].evidence[0].quote == "Heizkosten nach Verbrauch."
    assert by_key["additional-rule:rule:heating-cost-allocation"].evidence[0].quote == "Heizkosten nach Fläche."
    assert all(
        issue.code == "DUPLICATE_RULE_SUBJECT" and issue.severity == "BLOCKER"
        for issue in issues
    )
    assert {issue.candidate_stable_key for issue in issues} == set(by_key)


def test_distinct_regular_rules_with_the_same_subject_have_deterministic_own_candidates_and_sources() -> None:
    document_id = uuid.uuid4()
    rules = [
        RulePayload(
            subject_key="rule:heating-cost-allocation",
            topic="heating_costs",
            title=title,
            summary=summary,
            scope={"all_units": True},
            effect={"administrative_note": note},
            evidence=[{"document_key": "d", "pdf_page": 3, "quote": quote}],
            confidence=0.91,
            clarification_needed=False,
        )
        for title, summary, note, quote in (
            ("Heizkosten nach Verbrauch", "Die Heizkosten werden nach Verbrauch verteilt.", "Verbrauchswerte abrechnen.", "Heizkosten nach Verbrauch."),
            ("Heizkosten nach Fläche", "Die Heizkosten werden nach Fläche verteilt.", "Flächenwerte abrechnen.", "Heizkosten nach Fläche."),
        )
    ]

    def drafts():
        return _candidate_drafts(
            SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
            DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
            ReconciliationOutput(facts=[], rules=rules, additional_facts=[]),
            (),
            {"d": document_id},
            None,
            (),
        )

    first, issues = drafts()
    second, _ = drafts()
    matching = [draft for draft in first if draft.candidate_type == "RULE" and draft.subject_key == rules[0].subject_key]
    repeated = [draft for draft in second if draft.candidate_type == "RULE" and draft.subject_key == rules[0].subject_key]
    assert len(matching) == 2
    assert [draft.stable_key for draft in matching] == [draft.stable_key for draft in repeated]
    assert len({draft.stable_key for draft in matching}) == 2
    assert all(draft.stable_key.startswith("rule:rule:heating-cost-allocation:") for draft in matching)
    assert {draft.evidence[0].quote for draft in matching} == {
        "Heizkosten nach Verbrauch.",
        "Heizkosten nach Fläche.",
    }
    assert all(len(draft.evidence) == 1 and draft.evidence[0].field_path is None for draft in matching)
    assert {issue.candidate_stable_key for issue in issues if issue.code == "DUPLICATE_RULE_SUBJECT"} == {
        draft.stable_key for draft in matching
    }


def test_identical_regular_rule_variants_choose_one_deterministic_source_per_persisted_slot() -> None:
    document_id = uuid.uuid4()
    common = {
        "subject_key": "rule:heating-cost-allocation",
        "topic": "heating_costs",
        "title": "Heizkosten nach Verbrauch",
        "summary": "Die Heizkosten werden nach Verbrauch verteilt.",
        "scope": {"all_units": True},
        "effect": {"administrative_note": "Verbrauchswerte abrechnen."},
        "confidence": 0.91,
        "clarification_needed": False,
    }
    output = ReconciliationOutput(
        facts=[],
        rules=[
            RulePayload(evidence=[{"document_key": "d", "pdf_page": 3, "quote": quote}], **common)
            for quote in ("Zweite Belegstelle.", "Erste Belegstelle.")
        ],
        additional_facts=[],
    )

    drafts, issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        output,
        (),
        {"d": document_id},
        None,
        (),
    )

    matching = [draft for draft in drafts if draft.candidate_type == "RULE"]
    assert len(matching) == 1
    assert matching[0].stable_key == "rule:rule:heating-cost-allocation"
    assert [source.quote for source in matching[0].evidence] == ["Erste Belegstelle."]
    assert not [issue for issue in issues if issue.code == "DUPLICATE_RULE_SUBJECT"]


def test_nested_conflict_alternatives_bind_blockers_to_unit_legal_and_assignment_candidates() -> None:
    evidence = [{"document_key": "d", "pdf_page": 1, "quote": "Beleg"}]
    facts = [
        FactPayload(subject_key=subject, field=field, raw_value=value, normalized_value=TextValue(kind="TEXT", value=value), confidence=0.9, evidence=evidence)
        for subject, field, values in (
            ("unit:new", "number", ("1", "2")),
            ("legal_reference:grundbuch", "reference_type", ("A", "B")),
            ("assignment:owner", "designation", ("Max", "Erika")),
        )
        for value in values
    ]
    _drafts, issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]),
        ReconciliationOutput(facts=facts, rules=[]),
        (),
        {"d": uuid.uuid4()},
        None,
        (),
    )

    assert {item.candidate_stable_key for item in issues if item.code == "CONFLICTING_ALTERNATIVES"} >= {
        "unit-create:unit:new",
        "legal-reference:legal_reference:grundbuch",
        "assignment:assignment:owner",
    }


@pytest.mark.asyncio
async def test_conflicting_fixed_fact_blockers_persist_on_each_candidate(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    evidence = [{"document_key": document_key, "pdf_page": 1, "quote": "Beleg"}]
    facts = [
        FactPayload(subject_key="property:new", field=field, raw_value=value, normalized_value=TextValue(kind="TEXT", value=value), confidence=0.9, evidence=evidence)
        for field, values in {"street": ("Talstraße 1", "Talstraße 2"), "city": ("Düsseldorf", "Köln")}.items()
        for value in values
    ]
    drafts, draft_issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": document_key, "document_type": "DECLARATION", "title": "Teilung"}]),
        ReconciliationOutput(facts=facts, rules=[]),
        (),
        {document_key: uuid.UUID(document_key)},
        None,
        (),
    )
    async with get_tenant_session(lease.organization_id) as session:
        await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
            lease.import_id, drafts, draft_issues
        )
    async with get_tenant_session(lease.organization_id) as session:
        rows = await session.execute(
            select(DeclarationCandidate.stable_key)
            .join(DeclarationCandidateIssue, DeclarationCandidateIssue.candidate_id == DeclarationCandidate.id)
            .where(DeclarationCandidate.import_id == lease.import_id)
            .where(DeclarationCandidateIssue.code == "CONFLICTING_ALTERNATIVES")
        )
    assert set(rows.scalars()) == {"fact:property:new:street", "fact:property:new:city"}


@pytest.mark.asyncio
async def test_global_mea_issue_persists_original_reconciliation_set_status(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    output = ReconciliationOutput(facts=[], rules=[], mea_set_status="PARTIAL")
    _drafts, draft_issues = _candidate_drafts(
        SimpleNamespace(mode="NEW_PROPERTY", target_property_id=None),
        DocumentInventoryOutput(documents=[{"document_key": document_key, "document_type": "DECLARATION", "title": "Teilung"}]),
        output,
        (ValidationIssue("MEA_TOTAL_INVALID", "BLOCKER", "invalid total"),),
        {document_key: uuid.UUID(document_key)},
        None,
        (),
    )
    issue = next(item for item in draft_issues if item.code == "MEA_TOTAL_INVALID")
    assert issue.details_json == {"mea_set_status": "PARTIAL"}

    async with get_tenant_session(lease.organization_id) as session:
        await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
            lease.import_id, (), draft_issues
        )
    async with get_tenant_session(lease.organization_id) as session:
        persisted = await session.scalar(
            select(DeclarationCandidateIssue).where(
                DeclarationCandidateIssue.import_id == lease.import_id,
                DeclarationCandidateIssue.code == "MEA_TOTAL_INVALID",
            )
        )
    assert persisted is not None
    assert persisted.details_json == {"mea_set_status": "PARTIAL"}


def test_decimal_comparison_is_semantic_and_previous_area_is_schema_compatible() -> None:
    unit = SimpleNamespace(area=Decimal("50.00"))
    previous = _unit_value(unit, "area", None)
    assert previous == {"kind": "DECIMAL", "value": "50.00", "unit": "m²"}
    assert _values_semantically_equal(
        {"kind": "DECIMAL", "value": "50", "unit": "m²"}, previous
    )
    assert not _values_semantically_equal(
        {"kind": "DECIMAL", "value": "50", "unit": "m²"},
        {"kind": "DECIMAL", "value": "50", "unit": "m² beheizt"},
    )


class _MemoryStore:
    def __init__(self, data: dict[str, bytes]) -> None:
        self._data = data

    def get(self, key: str) -> bytes:
        return self._data[key]


class _RecordingProvider:
    def __init__(
        self,
        document_key: str,
        *,
        usage: ProviderUsage | None = None,
        evidence_quote: str = "Teilungserklärung",
    ) -> None:
        self.calls: list[str] = []
        self._usage = usage or ProviderUsage(13, 7, Decimal("0.000001"), 1)
        evidence = [{"document_key": document_key, "pdf_page": 1, "quote": evidence_quote}]
        street = FactPayload(
            subject_key="property:main",
            field="street",
            raw_value="Hauptstraße 1",
            normalized_value=TextValue(kind="TEXT", value="Hauptstraße 1"),
            confidence=0.99,
            evidence=evidence,
        )
        denominator = FactPayload(
            subject_key="property:main",
            field="mea_denominator",
            raw_value="1",
            normalized_value=IntegerValue(kind="INTEGER", value=1),
            confidence=0.99,
            evidence=evidence,
        )
        self.inventory_output = DocumentInventoryOutput(
            documents=[{"document_key": document_key, "document_type": "DECLARATION", "title": "Teilung"}]
        )
        self.core_output = CoreExtractionOutput(units=[dict(number="1", usage_type="WOHNUNG", share="1/1", confidence=.99, evidence=evidence)], facts=[street, denominator])
        self.rules_output = RuleExtractionOutput(rules=[])
        self.reconciliation_output = ReconciliationAnswer(
            facts=[street, denominator], rules=[]
        )

    def _result(self, pass_id: str, output):
        metadata = _safe_attempt_metadata(
            pass_id=pass_id,
            usage=self._usage,
        )
        return ProviderCallResult(
            output.model_copy(deep=True),
            self._usage,
            metadata=metadata,
            attempt_metadata=(metadata,),
        )

    def estimate_reservation(self, method, *, max_output_tokens, **request):
        return ProviderReservationEstimate(
            self._usage.input_tokens,
            1,
            (self._usage.input_tokens,),
        )

    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        return self._result("inventory", self.inventory_output)

    async def extract_core(self, documents, *, max_output_tokens):
        self.calls.append("extract_core")
        return self._result("extract_core", self.core_output)

    async def extract_rules(self, documents, *, max_output_tokens):
        self.calls.append("extract_rules")
        return self._result("extract_rules", self.rules_output)

    async def reconcile(self, inventory, core, rules, *, max_output_tokens):
        self.calls.append("reconcile")
        return self._result("reconcile", self.reconciliation_output)

    async def recheck(self, documents, issue_codes, subject_keys, *, max_output_tokens):
        self.calls.append("recheck")
        return self._result("recheck", TargetedRecheckOutput())


class _ReservationProbeProvider(_RecordingProvider):
    def __init__(self, document_key: str, organization_id: uuid.UUID, import_id: uuid.UUID) -> None:
        super().__init__(document_key)
        self._organization_id = organization_id
        self._import_id = import_id
        self.before_inventory_tokens: int | None = None

    async def inventory(self, documents, *, max_output_tokens):
        async with get_tenant_session(self._organization_id) as session:
            item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == self._import_id))
            self.before_inventory_tokens = None if item is None else int(item.input_tokens)
        return await super().inventory(documents, max_output_tokens=max_output_tokens)


class _NoUsageFailureProvider(_RecordingProvider):
    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        raise ProviderFailure("PROVIDER_TIMEOUT", True, "safe", usage=None)


class _BareResultProvider(_RecordingProvider):
    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        return self.inventory_output


class _WrongTypedResultProvider(_RecordingProvider):
    """A result wrapper is insufficient when its typed payload is wrong."""

    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        return ProviderCallResult(
            CoreExtractionOutput(units=[], facts=[]),
            self._usage,
        )


class _OverReservationProvider(_RecordingProvider):
    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        usage = ProviderUsage(
            self._usage.input_tokens + 1, 1, Decimal("0.000001"), 1
        )
        metadata = _safe_attempt_metadata(usage=usage)
        return ProviderCallResult(
            self.inventory_output.model_copy(deep=True),
            usage,
            metadata=metadata,
            attempt_metadata=(metadata,),
        )


class _AttachedUsageFailureProvider(_RecordingProvider):
    async def inventory(self, documents, *, max_output_tokens):
        self.calls.append("inventory")
        usage = ProviderUsage(5, 2, Decimal("0.000001"), 1)
        metadata = _safe_attempt_metadata(
            failure_class="PROVIDER_PERMANENT", usage=usage
        )
        raise ProviderFailure(
            "PROVIDER_PERMANENT",
            False,
            "safe",
            usage,
            attempt_metadata=(metadata,),
        )


class _OutOfRangeRelationProvider(_RecordingProvider):
    def __init__(self, document_key: str) -> None:
        super().__init__(document_key)
        self.inventory_output = DocumentInventoryOutput(
            documents=[
                {
                    "document_key": document_key,
                    "document_type": "DECLARATION",
                    "title": "Teilung",
                    "relations": [
                        {
                            "relation_type": "SUPPLEMENTS",
                            "target_document_key": document_key,
                            "evidence": [{"document_key": document_key, "pdf_page": 99, "quote": "Beleg"}],
                        }
                    ],
                }
            ]
        )


class _UnknownEvidenceProvider(_RecordingProvider):
    def __init__(self, document_key: str) -> None:
        super().__init__(document_key)
        self.reconciliation_output.facts[0].evidence[0].document_key = "unknown-document"


class _BudgetSkippedRecheckProvider(_RecordingProvider):
    def __init__(self, document_key: str) -> None:
        super().__init__(document_key)
        self.recheck_estimates = 0
        self.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"

    def estimate_reservation(self, method, *, max_output_tokens, **request):
        if method == "recheck":
            self.recheck_estimates += 1
        return super().estimate_reservation(method, max_output_tokens=max_output_tokens, **request)

    async def recheck(self, *args, **kwargs):
        raise AssertionError("a depleted output budget must prevent recheck provider I/O")


class _CapturingRecheckProvider(_RecordingProvider):
    def __init__(self, document_key: str) -> None:
        super().__init__(document_key)
        self.recheck_pages: list[int] = []
        self.recheck_images: list[str | None] = []

    async def recheck(self, documents, issue_codes, subject_keys, *, max_output_tokens):
        self.recheck_pages = [page.pdf_page for document in documents for page in document.pages]
        self.recheck_images = [
            page.image_data_url for document in documents for page in document.pages
        ]
        return await super().recheck(
            documents, issue_codes, subject_keys, max_output_tokens=max_output_tokens
        )


class _ReconcileRecordingProvider:
    """Returns each bounded reconcile part so merge behavior is observable."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], list[str], list[str]]] = []

    def estimate_reservation(self, method, *, max_output_tokens, **request):
        assert method == "reconcile"
        return ProviderReservationEstimate(1, 1, (1,))

    async def reconcile(self, inventory, core, rules, *, max_output_tokens):
        self.calls.append((
            [fact.raw_value for fact in core.facts],
            [item.value for item in core.additional_facts],
            [rule.title for rule in rules.rules],
        ))
        usage = ProviderUsage(1, 1, Decimal("0"), 1)
        metadata = _safe_attempt_metadata(pass_id="reconcile", usage=usage)
        return ProviderCallResult(
            ReconciliationAnswer(
                facts=[item.model_copy(deep=True) for item in core.facts],
                rules=[item.model_copy(deep=True) for item in rules.rules],
                additional_facts=[
                    item.model_copy(deep=True)
                    for item in [*core.additional_facts, *rules.additional_facts]
                ],
            ),
            usage,
            metadata=metadata,
            attempt_metadata=(metadata,),
        )


class _DetailedBatchProvider(_RecordingProvider):
    def __init__(self, document_key: str, **kwargs) -> None:
        super().__init__(document_key, **kwargs)
        self.call_pages: list[tuple[str, tuple[int, ...]]] = []
        self.serialized_request_sizes: list[tuple[str, int]] = []

    def _record(self, method: str, documents) -> None:
        self.call_pages.append(
            (method, tuple(page.pdf_page for document in documents for page in document.pages))
        )
        self.serialized_request_sizes.append(
            (method, len(_serialize_provider_request(method, documents=documents)))
        )

    async def inventory(self, documents, *, max_output_tokens):
        self._record("inventory", documents)
        return await super().inventory(documents, max_output_tokens=max_output_tokens)

    async def extract_core(self, documents, *, max_output_tokens):
        self._record("extract_core", documents)
        return await super().extract_core(documents, max_output_tokens=max_output_tokens)

    async def extract_rules(self, documents, *, max_output_tokens):
        self._record("extract_rules", documents)
        return await super().extract_rules(documents, max_output_tokens=max_output_tokens)

    async def reconcile(self, inventory, core, rules, *, max_output_tokens):
        self.call_pages.append(("reconcile", ()))
        return await super().reconcile(inventory, core, rules, max_output_tokens=max_output_tokens)


def _reconcile_fact(value: str, *, issues: list[str] | None = None) -> FactPayload:
    return FactPayload(
        subject_key="property:main",
        field="street",
        raw_value=value,
        normalized_value=TextValue(kind="TEXT", value=value),
        confidence=0.99,
        evidence=[{"document_key": "d", "pdf_page": 1, "quote": "Beleg"}],
        issues=issues or [],
    )


def _bounded_reconcile_pipeline(provider, configured):
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._provider = provider
    pipeline._settings = configured

    async def checkpoint(_ledger):
        return None

    pipeline._checkpoint = checkpoint
    return pipeline


def _reconcile_ledger(configured):
    return _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), configured)


@pytest.mark.asyncio
async def test_reconcile_exact_serialized_cap_accepts_and_one_character_over_splits_without_loss() -> None:
    inventory = DocumentInventoryOutput(
        documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]
    )
    first = _reconcile_fact("first")
    exact_second = _reconcile_fact("second", issues=["x"])
    exact_core = CoreExtractionOutput(units=[], facts=[first, exact_second])
    rules = RuleExtractionOutput(rules=[])
    exact_cap = len(_serialize_provider_request("reconcile", inventory=inventory, core=exact_core, rules=rules))
    configured = settings.model_copy(update={"declaration_provider_batch_chars": exact_cap})
    exact_provider = _ReconcileRecordingProvider()
    exact = await _bounded_reconcile_pipeline(exact_provider, configured)._reconcile_bounded(
        inventory, exact_core, rules, _reconcile_ledger(configured)
    )
    assert exact_provider.calls == [(["first", "second"], [], [])]
    assert [fact.raw_value for fact in exact.facts] == ["first", "second"]

    over_second = _reconcile_fact("second", issues=["xx"])
    over_core = CoreExtractionOutput(units=[], facts=[first, over_second])
    assert len(_serialize_provider_request("reconcile", inventory=inventory, core=over_core, rules=rules)) == exact_cap + 1
    split_provider = _ReconcileRecordingProvider()
    split = await _bounded_reconcile_pipeline(split_provider, configured)._reconcile_bounded(
        inventory, over_core, rules, _reconcile_ledger(configured)
    )
    assert split_provider.calls == [(["first"], [], []), (["second"], [], [])]
    assert [fact.raw_value for fact in split.facts] == ["first", "second"]


@pytest.mark.asyncio
async def test_reconcile_unsplittable_atomic_item_fails_before_provider_io() -> None:
    inventory = DocumentInventoryOutput(
        documents=[{"document_key": "d", "document_type": "DECLARATION", "title": "Teilung"}]
    )
    core = CoreExtractionOutput(units=[], facts=[_reconcile_fact("too-large")])
    rules = RuleExtractionOutput(rules=[])
    cap = len(_serialize_provider_request("reconcile", inventory=inventory, core=core, rules=rules)) - 1
    configured = settings.model_copy(update={"declaration_provider_batch_chars": cap})
    provider = _ReconcileRecordingProvider()
    with pytest.raises(PipelineFailure, match="RECONCILE_PAYLOAD_LIMIT_EXCEEDED"):
        await _bounded_reconcile_pipeline(provider, configured)._reconcile_bounded(
            inventory, core, rules, _reconcile_ledger(configured)
        )
    assert provider.calls == []


class _SharedPipelineProvider:
    """Document-keyed fake with a controllable first-call barrier."""

    def __init__(self, first_key: str) -> None:
        self._first_key = first_key
        self.inventory_started = asyncio.Event()
        self.release_inventory = asyncio.Event()
        self.inventory_count = 0

    @staticmethod
    def _key(documents) -> str:
        return documents[0].document_key

    def _delegate(self, key: str) -> _RecordingProvider:
        usage = ProviderUsage(
            13 if key == self._first_key else 17,
            7,
            Decimal("0.000001"),
            1,
        )
        return _RecordingProvider(key, usage=usage)

    def estimate_reservation(self, method, *, max_output_tokens, **request):
        documents = request.get("documents")
        key = self._key(documents) if documents else "b"
        usage = 13 if key == self._first_key else 17
        return ProviderReservationEstimate(usage, 1, (usage,))

    async def inventory(self, documents, *, max_output_tokens):
        self.inventory_count += 1
        if self.inventory_count == 1:
            self.inventory_started.set()
            await self.release_inventory.wait()
        return await self._delegate(self._key(documents)).inventory(documents, max_output_tokens=max_output_tokens)

    async def extract_core(self, documents, *, max_output_tokens):
        return await self._delegate(self._key(documents)).extract_core(documents, max_output_tokens=max_output_tokens)

    async def extract_rules(self, documents, *, max_output_tokens):
        return await self._delegate(self._key(documents)).extract_rules(documents, max_output_tokens=max_output_tokens)

    async def reconcile(self, inventory, core, rules, *, max_output_tokens):
        key = inventory.documents[0].document_key
        return await self._delegate(key).reconcile(inventory, core, rules, max_output_tokens=max_output_tokens)

    async def recheck(self, documents, issue_codes, subject_keys, *, max_output_tokens):
        return await self._delegate(self._key(documents)).recheck(documents, issue_codes, subject_keys, max_output_tokens=max_output_tokens)


async def _seed_pipeline_import(
    seed_data: dict,
    pdf: bytes,
    *,
    organization_id: uuid.UUID | None = None,
    status: str = "QUEUED",
    mode: str = "NEW_PROPERTY",
    target_property_id: uuid.UUID | None = None,
    second_pdf: bytes | None = None,
    second_title: str = "Nachtrag 1",
) -> tuple[WorkerLease, str, _MemoryStore]:
    """Seed a queued import of one document; ``second_pdf`` adds a second one, titled ``second_title`` (sequence 2)."""
    org_id = organization_id or seed_data["org_a_id"]
    initiated_by = (
        seed_data["user_a_admin_id"]
        if org_id == seed_data["org_a_id"]
        else seed_data["user_b_admin_id"]
    )
    import_id, document_id, token = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    key = f"memory/{document_id}.pdf"
    async with get_tenant_session(org_id) as session:
        session.add(
            DeclarationImport(
                id=import_id,
                organization_id=org_id,
                mode=mode,
                target_property_id=target_property_id,
                status="DRAFT",
                initiated_by=initiated_by,
                max_cost_usd=Decimal("1"),
                lease_owner="test-worker",
                lease_token=token,
                lease_generation=1,
                lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
            )
        )
        session.add(
            PropertyDocument(
                id=document_id,
                organization_id=org_id,
                doc_type="DECLARATION",
                title="Teilung",
                original_filename="teilung.pdf",
                mime_type="application/pdf",
                content_byte_size=len(pdf),
                content_sha256=compute_sha256(pdf),
                storage_uri=key,
                storage_backend="TEST",
                page_count=1,
                uploaded_by=initiated_by,
            )
        )
        await session.flush()
        session.add(
            DeclarationImportDocument(
                organization_id=org_id,
                import_id=import_id,
                document_id=document_id,
                sequence_no=1,
                document_role="DECLARATION",
            )
        )
        await session.flush()
        stored = {key: pdf}
        if second_pdf is not None:
            second_id = uuid.uuid4()
            stored[f"memory/{second_id}.pdf"] = second_pdf
            session.add(
                PropertyDocument(
                    id=second_id,
                    organization_id=org_id,
                    doc_type="AMENDMENT",
                    title=second_title,
                    original_filename="nachtrag.pdf",
                    mime_type="application/pdf",
                    content_byte_size=len(second_pdf),
                    content_sha256=compute_sha256(second_pdf),
                    storage_uri=f"memory/{second_id}.pdf",
                    storage_backend="TEST",
                    page_count=1,
                    uploaded_by=initiated_by,
                )
            )
            await session.flush()
            session.add(
                DeclarationImportDocument(
                    organization_id=org_id,
                    import_id=import_id,
                    document_id=second_id,
                    sequence_no=2,
                    document_role="AMENDMENT",
                )
            )
            await session.flush()
        item = await session.get(DeclarationImport, import_id)
        request = await queue_fixture(session, item, initiated_by)
        item.status = status
        item.lease_owner = 'test-worker'
        item.lease_token = token
        item.lease_generation = 1
        item.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    return (
        WorkerLease(org_id, import_id, 1, token, datetime.now(timezone.utc) + timedelta(minutes=30), request),
        str(document_id),
        _MemoryStore(stored),
    )


@pytest.fixture(params=["preflight", "recheck"])
def slow_declaration_stage(request, monkeypatch, tmp_path):
    def prepare(document_key, store):
        stage = request.param
        gate = DeclarationProcessingGate()

        def render_page(_data, *, output_folder, **_options):
            image_path = Path(output_folder) / "page.png"
            Image.new("RGB", (10, 10), "white").save(image_path)
            gate.hold()
            return [str(image_path)]

        monkeypatch.setattr("pdf2image.convert_from_bytes", render_page)
        provider = _RecordingProvider(document_key)
        if stage == "recheck":
            provider.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"
        preflight = PdfPreflight(
            text_min_chars=1000 if stage == "preflight" else 1,
            temporary_root=tmp_path,
        )
        reader = FakeDocumentReadingProvider(
            transcripts={(document_key, 1): [ReadingBlock(kind="TEXT", text="Teilungserklärung Hauptstraße 1")]}
        )
        pipeline = DeclarationPipeline(
            provider, store=store, preflight=preflight, reading_provider=reader, reading_model="gpt-5.4-mini"
        )
        return pipeline, provider, gate

    return prepare


async def test_slow_declaration_processing_renews_the_lease_and_publishes_once(
    seed_data, slow_declaration_stage, tmp_path,
) -> None:
    lease, key, store = await _seed_pipeline_import(seed_data, make_text_pdf("Teilungserklärung Hauptstraße 1"))
    pipeline, provider, gate = slow_declaration_stage(key, store)
    worker = DeclarationImportWorker(pipeline, sleep=gate.release_after_renewal)

    assert (await worker._run_claimed(lease)).code == "PROCESSED"
    assert gate.released_in_time, "lease renewal did not complete during synchronous processing"
    assert not list(tmp_path.iterdir())
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.get(DeclarationImport, lease.import_id)
        runs = (await session.scalars(select(DeclarationExtractionRun).where(
            DeclarationExtractionRun.import_id == lease.import_id,
        ))).all()
    assert item.status == "NEEDS_REVIEW" and item.error_code is None
    # The reading of a page without a text layer is an attempt of the job beside the extraction passes.
    assert item.attempt_count == len(provider.calls) + len(pipeline._reading_provider.reads)
    assert [(run.status, run.error_code) for run in runs] == [("SUCCEEDED", None)]


@pytest.mark.parametrize("stop", ["cancelled", "lease_lost", "lease_lost_then_cancelled"])
async def test_interrupted_declaration_processing_drains_before_the_next_job(
    seed_data, slow_declaration_stage, tmp_path, monkeypatch, stop,
) -> None:
    pdf = make_text_pdf("Teilungserklärung Hauptstraße 1\nEinheit 1 Wohnung im Erdgeschoss")
    lease, key, store = await _seed_pipeline_import(seed_data, pdf)
    next_lease, next_key, next_store = await _seed_pipeline_import(seed_data, pdf)
    pipeline, provider, gate = slow_declaration_stage(key, store)
    allow_heartbeat = asyncio.Event()
    heartbeat_stopped = asyncio.Event()
    pipeline_task = None
    run_pipeline = pipeline.run

    async def track_pipeline(current_lease):
        nonlocal pipeline_task
        pipeline_task = asyncio.current_task()
        await run_pipeline(current_lease)

    monkeypatch.setattr(pipeline, "run", track_pipeline)

    async def heartbeat_tick(_seconds):
        await allow_heartbeat.wait()

    class ObservedWorker(DeclarationImportWorker):
        async def _heartbeat(self, initial_lease):
            result = await super()._heartbeat(initial_lease)
            heartbeat_stopped.set()
            return result

    worker = ObservedWorker(pipeline, sleep=heartbeat_tick)
    first_job = asyncio.create_task(worker._run_claimed(lease))

    async def take_next_job():
        if stop != "lease_lost":
            with pytest.raises(asyncio.CancelledError):
                await first_job
        else:
            assert (await first_job).code == "LEASE_LOST"
        assert not list(tmp_path.iterdir()), "the worker returned with rendering files still in use"
        next_pipeline = DeclarationPipeline(_RecordingProvider(next_key), store=next_store)
        return await DeclarationImportWorker(next_pipeline)._run_claimed(next_lease)

    next_job = asyncio.create_task(take_next_job())
    try:
        await gate.wait_until_started()
        assert list(tmp_path.glob("hv-declaration-*/*")), "rendering finished before interruption"
        if stop == "cancelled":
            first_job.cancel()
        else:
            async with get_tenant_session(lease.organization_id) as session:
                item = await session.get(DeclarationImport, lease.import_id)
                item.lease_token = uuid.uuid4()
            allow_heartbeat.set()
            await asyncio.wait_for(heartbeat_stopped.wait(), timeout=3)
        done, _ = await asyncio.wait({first_job, next_job}, timeout=0.1)
        assert not done, "the worker released its slot before the processor finished"
        if stop == "lease_lost_then_cancelled":
            assert pipeline_task is not None and pipeline_task.cancelling()
            first_job.cancel()
            done, _ = await asyncio.wait({first_job, next_job}, timeout=0.1)
            assert not done, "worker cancellation interrupted processor cleanup"
    finally:
        gate.release.set()
        await asyncio.gather(first_job, next_job, return_exceptions=True)

    assert gate.released_in_time
    assert (await next_job).code == "PROCESSED"
    assert "recheck" not in provider.calls
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.get(DeclarationImport, lease.import_id)
        next_item = await session.get(DeclarationImport, next_lease.import_id)
        candidates = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(
            DeclarationCandidate.import_id == lease.import_id,
        ))
    assert item.status in {"PREFLIGHT", "RECONCILING"}
    assert candidates == 0
    assert next_item.status == "NEEDS_REVIEW"


@pytest.mark.asyncio
async def test_shared_pipeline_serializes_two_org_runs_without_cross_publication(seed_data) -> None:
    lease_a, key_a, store_a = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung A")
    )
    lease_b, key_b, store_b = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung B"),
        organization_id=seed_data["org_b_id"],
    )
    provider = _SharedPipelineProvider(key_a)
    stores = {lease_a.organization_id: store_a, lease_b.organization_id: store_b}

    class _RoutingStore:
        def get(self, key):
            return stores[lease_a.organization_id].get(key) if key == next(iter(store_a._data)) else stores[lease_b.organization_id].get(key)

    pipeline = DeclarationPipeline(provider, store=_RoutingStore())
    first = asyncio.create_task(pipeline.run(lease_a))
    await asyncio.wait_for(provider.inventory_started.wait(), timeout=5)
    second = asyncio.create_task(pipeline.run(lease_b))
    await asyncio.sleep(0)
    assert provider.inventory_count == 1  # the second run cannot overwrite active lease/run state
    provider.release_inventory.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=20)

    async with get_tenant_session(lease_a.organization_id) as session:
        item_a = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease_a.import_id))
        candidates_a = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease_a.import_id))
    async with get_tenant_session(lease_b.organization_id) as session:
        item_b = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease_b.import_id))
        candidates_b = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease_b.import_id))
        foreign_a = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease_a.import_id))
    assert item_a is not None and item_a.status == "NEEDS_REVIEW" and item_a.input_tokens == 52
    assert item_b is not None and item_b.status == "NEEDS_REVIEW" and item_b.input_tokens == 68
    assert candidates_a and candidates_b
    assert foreign_a is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "property_subject, unit_subject",
    [("property:main", "unit:1"), ("property", "unit:1")],
    ids=["suffixed-subjects", "bare-subjects"],
)
async def test_pipeline_publishes_real_tenant_graph_without_canonical_writes(
    seed_data, property_subject, unit_subject
) -> None:
    # Upload metadata starts at the safe placeholder of one page; preflight
    # owns the actual count and must publish both pages atomically.
    pdf = make_text_pdf("Teilungserklärung\nHauptstraße 1\nEinheit 1", "Fortsetzung")
    lease, document_key, store = await _seed_pipeline_import(seed_data, pdf)
    provider = _RecordingProvider(document_key)
    subjects = {"property:main": property_subject}
    for output in (provider.core_output, provider.reconciliation_output):
        output.facts = [
            FactPayload.model_validate(fact.model_dump() | {"subject_key": subjects[fact.subject_key]})
            for fact in output.facts
        ]
    provider.reconciliation_output.unresolved_issues = ["Synthetic review warning"]
    async with get_tenant_session(lease.organization_id) as session:
        before_properties = await session.scalar(select(func.count()).select_from(Property))
        before_units = await session.scalar(select(func.count()).select_from(Unit))
    await DeclarationPipeline(provider, store=store).run(lease)
    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        run = await session.scalar(
            select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
        document = await session.scalar(select(PropertyDocument).where(PropertyDocument.id == uuid.UUID(document_key)))
        candidates = (await session.execute(select(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id))).scalars().all()
        evidence = await session.scalar(
            select(func.count()).select_from(DeclarationCandidateEvidence).join(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )
        issues = (await session.scalars(
            select(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )).all()
        after_properties = await session.scalar(select(func.count()).select_from(Property))
        after_units = await session.scalar(select(func.count()).select_from(Unit))
    assert item is not None and item.status == "NEEDS_REVIEW" and item.progress_percent == 100
    assert item.input_tokens == 52 and item.output_tokens == 28 and item.attempt_count == 4
    assert run is not None and run.status == "SUCCEEDED" and run.input_tokens == 52
    assert document is not None and document.page_count == 2
    assert {(draft.candidate_type, draft.subject_key, draft.field_key) for draft in candidates} == {
        ("PROPERTY_FIELD", property_subject, "street"),
        ("PROPERTY_FIELD", property_subject, "mea_denominator"),
        ("UNIT_CREATE", unit_subject, None),
    }
    assert len(candidates) == evidence == 3
    assert all(draft.review_status == "PENDING" for draft in candidates)
    assert [(issue.code, issue.candidate_id) for issue in issues] == [("PROVIDER_UNRESOLVED_ISSUE", None)]
    assert item.applied_property_id is None
    assert (after_properties, after_units) == (before_properties, before_units)
    async with get_tenant_session(seed_data["org_b_id"]) as session:
        hidden = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        hidden_document = await session.scalar(
            select(PropertyDocument).where(PropertyDocument.id == uuid.UUID(document_key))
        )
        hidden_documents = await session.scalar(
            select(func.count()).select_from(DeclarationImportDocument).where(DeclarationImportDocument.import_id == lease.import_id)
        )
        hidden_runs = await session.scalar(
            select(func.count()).select_from(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
        hidden_candidates = await session.scalar(
            select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )
        hidden_evidence = await session.scalar(
            select(func.count())
            .select_from(DeclarationCandidateEvidence)
            .join(DeclarationCandidate)
            .where(DeclarationCandidate.import_id == lease.import_id)
        )
        hidden_issues = await session.scalar(
            select(func.count()).select_from(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )
    assert hidden is None
    assert hidden_document is None
    assert (hidden_documents, hidden_runs, hidden_candidates, hidden_evidence, hidden_issues) == (0, 0, 0, 0, 0)


async def test_value_error_diagnostic_ignores_foreign_code_and_exception_contents(caplog) -> None:
    private_text = "synthetic private document text"
    private_path = "synthetic/private/input.pdf"
    foreign_code = compile("raise ValueError(private_text)", private_path, "exec")

    async def reject_load(lease):
        exec(
            foreign_code,
            {"__name__": pipeline_module.__name__, "__file__": private_path, "private_text": private_text},
        )

    pipeline = SimpleNamespace(_load=reject_load, _fail=AsyncMock())
    lease = object()
    await DeclarationPipeline._run_unlocked(pipeline, lease)

    pipeline._fail.assert_awaited_once_with(lease, "DRAFT_PUBLICATION_FAILED", retryable=False, ledger=None)
    prefix = "event=DECLARATION_PIPELINE_VALUE_ERROR data="
    records = [record for record in caplog.records if record.getMessage().startswith(prefix)]
    assert len(records) == 1
    assert records[0].exc_info is records[0].stack_info is None
    diagnostic = json.loads(records[0].getMessage().removeprefix(prefix))
    assert diagnostic["stage"] == "load"
    assert diagnostic["location"]["module"] == pipeline_module.__name__
    assert private_text not in caplog.text and private_path not in caplog.text


@pytest.mark.parametrize("failure", ["convert", "duplicate_key", "dangling_issue"])
async def test_value_error_reports_safe_code_location_and_preserves_failure_accounting(
    seed_data, monkeypatch, caplog, failure
) -> None:
    pdf = make_text_pdf("Teilungserklärung\nHauptstraße 1\nEinheit 1", "Fortsetzung")
    lease, document_key, store = await _seed_pipeline_import(seed_data, pdf)
    provider = _RecordingProvider(document_key)
    private_text = "synthetic private document text"
    if failure == "convert":
        stage = "convert"
        # A frame from outside the allowlist must not contribute its filename,
        # source text, exception message, or locals to the log.
        def reject_conversion(*args):
            raise ValueError(private_text)

        monkeypatch.setattr(pipeline_module, "_candidate_drafts", reject_conversion)
        expected_module = "app.declarations.pipeline"
    else:
        stage = "publish"
        convert = DeclarationPipeline._convert

        async def invalid_graph(self, *args):
            drafts, issues = await convert(self, *args)
            if failure == "duplicate_key":
                return (*drafts, drafts[0]), issues
            issue = DraftIssue("SYNTHETIC_DANGLING", "BLOCKER", "Synthetic issue", "missing-candidate")
            return drafts, (*issues, issue)

        monkeypatch.setattr(DeclarationPipeline, "_convert", invalid_graph)
        expected_module = "app.repositories.declaration_candidate_repo"

    await DeclarationPipeline(provider, store=store).run(lease)

    async with get_tenant_session(lease.organization_id) as session:
        item = await session.get(DeclarationImport, lease.import_id)
        run = await session.scalar(
            select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
        document = await session.get(PropertyDocument, uuid.UUID(document_key))
        candidates = await DeclarationCandidateRepository(session, lease.organization_id).list_by_import(lease.import_id)
        issues = await session.scalar(
            select(func.count())
            .select_from(DeclarationCandidateIssue)
            .where(DeclarationCandidateIssue.import_id == lease.import_id)
        )
        pass_count = await session.scalar(
            select(func.count())
            .select_from(DeclarationImportPass)
            .where(DeclarationImportPass.declaration_extraction_run_id == run.id)
        )
    assert item.status == run.status == "FAILED"
    assert item.applied_property_id is None
    assert item.error_code == run.error_code == "DRAFT_PUBLICATION_FAILED"
    assert item.input_tokens == run.input_tokens == 52
    assert item.output_tokens == run.output_tokens == 28
    assert item.estimated_cost_usd == run.estimated_cost_usd == Decimal("0.000004")
    assert item.attempt_count == pass_count == 4
    assert document.page_count == 1
    assert not candidates and issues == 0

    prefix = "event=DECLARATION_PIPELINE_VALUE_ERROR data="
    records = [record for record in caplog.records if record.getMessage().startswith(prefix)]
    assert len(records) == 1
    assert records[0].exc_info is records[0].stack_info is None
    diagnostic = json.loads(records[0].getMessage().removeprefix(prefix))
    location = diagnostic["location"]
    assert diagnostic == {"stage": stage, "location": {"module": expected_module, "line": location["line"]}}
    assert type(location["line"]) is int and location["line"] > 0
    assert private_text not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["QUEUED", "RETRY_WAIT"])
async def test_pipeline_fails_over_limit_documents_before_storage_or_provider_io(
    seed_data, status: str
) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1"), status=status
    )
    second_document_id = uuid.uuid4()
    second_key = f"memory/{second_document_id}.pdf"
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(
            select(DeclarationImport).where(DeclarationImport.id == lease.import_id)
        )
        assert item is not None
        document = PropertyDocument(
            id=second_document_id,
            organization_id=lease.organization_id,
            doc_type="AMENDMENT",
            title="Nachtrag",
            original_filename="nachtrag.pdf",
            mime_type="application/pdf",
            content_byte_size=1,
            content_sha256="b" * 64,
            storage_uri=second_key,
            storage_backend="TEST",
            page_count=1,
            uploaded_by=item.initiated_by,
        )
        session.add(document)
        await session.flush()
        session.add(
            DeclarationImportDocument(
                organization_id=lease.organization_id,
                import_id=lease.import_id,
                document_id=document.id,
                sequence_no=2,
                document_role="AMENDMENT",
            )
        )

    class _NoReadStore(_MemoryStore):
        def get(self, key: str) -> bytes:
            raise AssertionError(f"storage must not be read for {key}")

    provider = _RecordingProvider(document_key)
    configured = settings.model_copy(update={"declaration_max_documents": 1})
    await DeclarationPipeline(provider, store=_NoReadStore(store._data), configured=configured).run(lease)

    assert provider.calls == []
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(
            select(DeclarationImport).where(DeclarationImport.id == lease.import_id)
        )
        assert item is not None
        assert item.status == "FAILED"
        assert item.error_code == "DOCUMENT_LIMIT_REACHED"
        assert item.next_attempt_at is None
        assert item.lease_owner is None
        assert item.lease_token is None


@pytest.mark.asyncio
async def test_reservation_is_committed_before_provider_and_failure_without_usage_keeps_it(seed_data) -> None:
    pdf = make_text_pdf("Teilungserklärung\nHauptstraße 1")
    lease, document_key, store = await _seed_pipeline_import(seed_data, pdf)
    probe = _ReservationProbeProvider(document_key, lease.organization_id, lease.import_id)
    await DeclarationPipeline(probe, store=store).run(lease)
    assert probe.before_inventory_tokens is not None and probe.before_inventory_tokens > 0
    failed_lease, failed_key, failed_store = await _seed_pipeline_import(seed_data, pdf)
    failing = _NoUsageFailureProvider(failed_key)
    await DeclarationPipeline(failing, store=failed_store).run(failed_lease)
    async with get_tenant_session(failed_lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == failed_lease.import_id))
        run = await session.scalar(select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == failed_lease.import_id))
    assert item is not None and item.status == "RETRY_WAIT"
    assert item.input_tokens > 0 and item.output_tokens > 0 and item.attempt_count == 1
    assert run is not None and run.status == "FAILED" and run.input_tokens == item.input_tokens


@pytest.mark.parametrize('failure_point', ['load', 'transition', 'quota', 'checkpoint', 'publish'])
async def test_database_lock_timeout_retries_pipeline_without_losing_usage(seed_data, monkeypatch, failure_point):
    from app.core.locking import LockTimeoutError
    from app.services import ai_settings_service

    lease, document_key, store = await _seed_pipeline_import(seed_data, make_text_pdf('Teilungserklärung'))
    provider = _RecordingProvider(document_key)
    pipeline = DeclarationPipeline(provider, store=store)

    async def locked(*args, **kwargs):
        if failure_point == 'quota':
            from asyncpg import LockNotAvailableError
            raise LockNotAvailableError('synthetic quota lock timeout')
        raise LockTimeoutError('synthetic database contention')

    if failure_point == 'quota':
        monkeypatch.setattr(ai_settings_service, 'require_organization_ai_budget', locked)
    else:
        monkeypatch.setattr(pipeline, f'_{failure_point}', locked)
    before = datetime.now(timezone.utc)
    await pipeline.run(lease)
    after = datetime.now(timezone.utc)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        run = await session.scalar(select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id))
    assert item.status == 'RETRY_WAIT'
    assert item.current_stage == 'retry_wait'
    assert item.error_code == 'WORKER_INTERRUPTED'
    # Host and database clocks may differ by tens of milliseconds in either direction.
    assert abs(item.next_attempt_at - (after + timedelta(minutes=5))) <= (after - before) + timedelta(seconds=5)
    assert item.lease_token is None and item.lease_owner is None
    if failure_point in {'load', 'transition', 'quota'}:
        assert provider.calls == [] and run is None
        assert item.input_tokens == item.output_tokens == item.attempt_count == 0
    else:
        assert run.status == 'FAILED' and run.error_code == 'WORKER_INTERRUPTED'
        assert item.input_tokens > 0 and item.output_tokens > 0 and item.attempt_count > 0
        assert (run.input_tokens, run.output_tokens, run.estimated_cost_usd) == (
            item.input_tokens, item.output_tokens, item.estimated_cost_usd)


@pytest.mark.asyncio
async def test_depleted_recheck_output_budget_skips_estimator_and_persists_warning(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _BudgetSkippedRecheckProvider(document_key)
    configured = settings.model_copy(update={"declaration_max_output_tokens": 28})

    await DeclarationPipeline(provider, store=store, configured=configured).run(lease)

    assert provider.recheck_estimates == 0
    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        warning = await session.scalar(
            select(DeclarationCandidateIssue)
            .where(DeclarationCandidateIssue.import_id == lease.import_id)
            .where(DeclarationCandidateIssue.code == "RECHECK_BUDGET_UNAVAILABLE")
        )
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert warning is not None and warning.candidate_id is None


@pytest.mark.asyncio
async def test_high_confidence_quote_missing_recheck_uses_only_cited_page(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung\nHauptstraße 1", "Nachbarseite", "Nicht erforderlich"),
    )
    provider = _CapturingRecheckProvider(document_key)
    provider.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"
    await DeclarationPipeline(provider, store=store).run(lease)
    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile", "recheck"]
    assert provider.recheck_pages == [1]
    assert len(provider.recheck_images) == 1
    assert provider.recheck_images[0] is not None
    assert provider.recheck_images[0].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_slow_extraction_and_reconciliation_leave_time_for_visual_recheck(seed_data, monkeypatch) -> None:
    elapsed = 0.0

    class SlowProvider(_CapturingRecheckProvider):
        async def extract_core(self, *args, **kwargs):
            nonlocal elapsed
            elapsed += 310
            return await super().extract_core(*args, **kwargs)

        async def reconcile(self, *args, **kwargs):
            nonlocal elapsed
            elapsed += 310
            return await super().reconcile(*args, **kwargs)

    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = SlowProvider(document_key)
    provider.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"
    monkeypatch.setattr(pipeline_module, "time", SimpleNamespace(monotonic=lambda: elapsed))
    preflight = PdfPreflight(text_min_chars=1, monotonic=lambda: elapsed)

    await DeclarationPipeline(provider, store=store, preflight=preflight).run(lease)

    assert provider.recheck_pages == [1]


@pytest.mark.asyncio
async def test_vision_render_failure_never_calls_recheck_and_persists_page_warning(seed_data) -> None:
    class _FailingVisionPreflight(PdfPreflight):
        def render_page_data_url(self, *_args, **_kwargs):
            raise DocumentIntegrityError("VISION_RENDER_TIMEOUT")

    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _CapturingRecheckProvider(document_key)
    provider.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"

    await DeclarationPipeline(
        provider, store=store, preflight=_FailingVisionPreflight(text_min_chars=1)
    ).run(lease)

    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
    async with get_tenant_session(lease.organization_id) as session:
        issue = await session.scalar(
            select(DeclarationCandidateIssue)
            .where(DeclarationCandidateIssue.import_id == lease.import_id)
            .where(DeclarationCandidateIssue.code == "VISION_RENDER_UNAVAILABLE")
        )
    assert issue is not None
    assert issue.severity == "WARNING"
    assert issue.candidate_id is None
    assert issue.details_json == {"document_key": document_key, "pdf_page": 1}


@pytest.mark.asyncio
async def test_low_confidence_alone_does_not_trigger_recheck(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung\nHauptstraße 1", "Nachbarseite"),
    )
    provider = _CapturingRecheckProvider(document_key)
    provider.reconciliation_output.facts[0].confidence = 0.1

    await DeclarationPipeline(provider, store=store).run(lease)

    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
    assert provider.recheck_pages == []


@pytest.mark.asyncio
async def test_escape_heavy_recheck_batches_against_its_exact_metadata_envelope() -> None:
    class _EnvelopeRecordingProvider:
        def __init__(self) -> None:
            self.requests: list[tuple[tuple[DocumentInput, ...], tuple[str, ...], tuple[str, ...]]] = []

        def estimate_reservation(self, method, *, max_output_tokens, **request):
            assert method == "recheck"
            return ProviderReservationEstimate(1, 1, (1,))

        async def recheck(self, documents, issue_codes, subject_keys, *, max_output_tokens):
            self.requests.append((tuple(documents), tuple(issue_codes), tuple(subject_keys)))
            usage = ProviderUsage(1, 1, Decimal("0"), 1)
            metadata = _safe_attempt_metadata(pass_id="recheck", usage=usage)
            return ProviderCallResult(
                TargetedRecheckOutput(),
                usage,
                metadata=metadata,
                attempt_metadata=(metadata,),
            )

    configured = settings.model_copy(
        update={"declaration_provider_batch_chars": 4_000, "declaration_max_recheck_calls": 10}
    )
    provider = _EnvelopeRecordingProvider()
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = provider

    async def checkpoint(_ledger):
        return None

    pipeline._checkpoint = checkpoint
    issues = (
        ValidationIssue("LOW_CONFIDENCE", "BLOCKER", "safe", "property:new"),
        ValidationIssue("EVIDENCE_GAP", "WARNING", "safe", "unit:1"),
    )
    pages = (PageInput("doc", 1, ('"\\') * 800, 1.0, _VISION_DATA_URL),)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("100"), configured)

    await pipeline._call_rechecks(pages, issues, ledger)

    assert provider.requests
    assert all(
        len(
            _serialize_provider_request(
                "recheck",
                documents=documents,
                issue_codes=issue_codes,
                subject_keys=subject_keys,
            )
        )
        <= configured.declaration_provider_batch_chars
        for documents, issue_codes, subject_keys in provider.requests
    )


@pytest.mark.asyncio
async def test_segmented_vision_page_is_rejected_before_any_provider_call() -> None:
    class _NoCallProvider:
        def __init__(self) -> None:
            self.calls = 0

        def estimate_reservation(self, *_args, **_kwargs):
            raise AssertionError("split vision page must fail before estimating")

        async def recheck(self, *_args, **_kwargs):
            self.calls += 1
            raise AssertionError("split vision page must not reach provider")

    configured = settings.model_copy(
        update={"declaration_provider_batch_chars": 700, "declaration_max_recheck_calls": 10}
    )
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = _NoCallProvider()
    pipeline._checkpoint = lambda _ledger: asyncio.sleep(0)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("100"), configured)

    _output, remaining = await pipeline._call_rechecks(
        (PageInput("doc", 1, ('"\\') * 800, 1.0, _VISION_DATA_URL),), (), ledger
    )

    assert remaining is True
    assert pipeline._provider.calls == 0
    assert ledger.input_tokens == 0 and ledger.output_tokens == 0


@pytest.mark.asyncio
async def test_recheck_aggregate_budget_fence_prevents_all_provider_calls() -> None:
    class _Provider:
        def __init__(self) -> None:
            self.calls = 0

        def estimate_reservation(self, *_args, **_kwargs):
            return ProviderReservationEstimate(5, 1, (5,))

        async def recheck(self, *_args, **_kwargs):
            self.calls += 1
            usage = ProviderUsage(5, 1, Decimal("0"), 1)
            metadata = _safe_attempt_metadata(pass_id="recheck", usage=usage)
            return ProviderCallResult(
                TargetedRecheckOutput(), usage, metadata=metadata, attempt_metadata=(metadata,)
            )

    configured = settings.model_copy(
        update={"declaration_provider_batch_pages": 1, "declaration_max_recheck_calls": 2}
    )
    provider = _Provider()
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = provider
    pipeline._checkpoint = lambda _ledger: asyncio.sleep(0)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 7, 60_000, Decimal("100"), configured)
    pages = (
        PageInput("doc", 1, "first", 1.0, _VISION_DATA_URL),
        PageInput("doc", 2, "second", 1.0, _VISION_DATA_URL),
    )

    with pytest.raises(PipelineFailure, match="IMPORT_TOKEN_BUDGET_EXCEEDED"):
        await pipeline._call_rechecks(pages, (), ledger)

    assert provider.calls == 0
    assert ledger.input_tokens == 0 and ledger.output_tokens == 0 and ledger.attempts == 0


@pytest.mark.asyncio
async def test_recheck_aggregate_budget_fence_charges_then_settles_all_planned_calls() -> None:
    class _Provider:
        def __init__(self) -> None:
            self.calls = 0

        def estimate_reservation(self, *_args, **_kwargs):
            return ProviderReservationEstimate(5, 1, (5,))

        async def recheck(self, *_args, **_kwargs):
            self.calls += 1
            usage = ProviderUsage(5, 1, Decimal("0"), 1)
            metadata = _safe_attempt_metadata(pass_id="recheck", usage=usage)
            return ProviderCallResult(
                TargetedRecheckOutput(), usage, metadata=metadata, attempt_metadata=(metadata,)
            )

    configured = settings.model_copy(
        update={"declaration_provider_batch_pages": 1, "declaration_max_recheck_calls": 2}
    )
    provider = _Provider()
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = provider
    pipeline._checkpoint = lambda _ledger: asyncio.sleep(0)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 20, 60_000, Decimal("100"), configured)
    pages = (
        PageInput("doc", 1, "first", 1.0, _VISION_DATA_URL),
        PageInput("doc", 2, "second", 1.0, _VISION_DATA_URL),
    )

    _output, remaining = await pipeline._call_rechecks(pages, (), ledger)

    assert remaining is False and provider.calls == 2
    assert ledger.input_tokens == 10 and ledger.output_tokens == 2 and ledger.attempts == 2


@pytest.mark.asyncio
async def test_recheck_failure_charges_and_checkpoints_only_the_executed_batch() -> None:
    class _FirstBatchFailureProvider:
        def __init__(self) -> None:
            self.calls = 0

        def estimate_reservation(self, *_args, **_kwargs):
            return ProviderReservationEstimate(5, 1, (5,))

        async def recheck(self, *_args, **_kwargs):
            self.calls += 1
            usage = ProviderUsage(5, 1, Decimal("0"), 1)
            metadata = _safe_attempt_metadata(
                pass_id="recheck", failure_class="PROVIDER_TIMEOUT", usage=usage
            )
            raise ProviderFailure(
                "PROVIDER_TIMEOUT",
                True,
                "safe",
                usage=usage,
                attempt_metadata=(metadata,),
            )

    configured = settings.model_copy(
        update={"declaration_provider_batch_pages": 1, "declaration_max_recheck_calls": 2}
    )
    provider = _FirstBatchFailureProvider()
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = provider
    checkpoints: list[tuple[int, int, int, int]] = []

    async def checkpoint(current_ledger):
        checkpoints.append(
            (
                current_ledger.input_tokens,
                current_ledger.output_tokens,
                current_ledger.attempts,
                len(current_ledger.pass_entries),
            )
        )

    pipeline._checkpoint = checkpoint
    ledger = _Ledger(0, 0, Decimal("0"), 0, 20, 60_000, Decimal("100"), configured)
    pages = (
        PageInput("doc", 1, "first", 1.0, _VISION_DATA_URL),
        PageInput("doc", 2, "second", 1.0, _VISION_DATA_URL),
    )

    with pytest.raises(ProviderFailure, match="safe"):
        await pipeline._call_rechecks(pages, (), ledger)

    assert provider.calls == 1
    assert ledger.input_tokens == 5
    assert ledger.output_tokens == 1
    assert ledger.attempts == 1
    assert [
        (
            entry.as_safe_dict()["pass_id"],
            entry.as_safe_dict()["attempt_no"],
            entry.as_safe_dict()["failure_class"],
        )
        for entry in ledger.pass_entries
    ] == [("recheck", 1, "PROVIDER_TIMEOUT")]
    assert checkpoints == [(5, configured.declaration_provider_max_output_tokens_per_call, 1, 0), (5, 1, 1, 1)]


@pytest.mark.asyncio
async def test_recheck_metadata_that_cannot_fit_fails_before_provider_io() -> None:
    class _NoCallProvider:
        def estimate_reservation(self, *_args, **_kwargs):
            raise AssertionError("metadata must fail before a reservation")

        async def recheck(self, *_args, **_kwargs):
            raise AssertionError("metadata must fail before provider I/O")

    issue = ValidationIssue("X" * 1_000, "BLOCKER", "safe", "property:new")
    cap = len(
        _serialize_provider_request(
            "recheck", documents=(), issue_codes=(issue.code,), subject_keys=(issue.subject_key,)
        )
    ) - 1
    configured = settings.model_copy(update={"declaration_provider_batch_chars": cap})
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    pipeline._provider = _NoCallProvider()

    async def checkpoint(_ledger):
        return None

    pipeline._checkpoint = checkpoint
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("100"), configured)
    with pytest.raises(PipelineFailure, match="PROVIDER_REQUEST_CHAR_LIMIT_EXCEEDED"):
        await pipeline._call_rechecks(
            (PageInput("doc", 1, "text", 1.0),), (issue,), ledger
        )


@pytest.mark.asyncio
async def test_candidate_cap_fails_without_publishing_a_graph(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    await DeclarationPipeline(
        _RecordingProvider(document_key),
        store=store,
        configured=settings.model_copy(update={"declaration_max_candidates": 0}),
    ).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        count = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id))
    assert item is not None and item.status == "FAILED" and item.error_code == "CANDIDATE_LIMIT_EXCEEDED"
    assert count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_type,error_code", [(_BareResultProvider, "PROVIDER_RESULT_INVALID"), (_OverReservationProvider, "PROVIDER_USAGE_EXCEEDED_RESERVATION")])
async def test_invalid_or_over_reservation_result_stops_before_later_calls(seed_data, provider_type, error_code) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = provider_type(document_key)
    await DeclarationPipeline(provider, store=store).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert provider.calls == ["inventory"]
    assert item is not None and item.status == "FAILED" and item.error_code == error_code
    if error_code == "PROVIDER_USAGE_EXCEEDED_RESERVATION":
        assert item.input_tokens == 14


@pytest.mark.asyncio
async def test_wrong_typed_provider_result_persists_reservation_and_fails_before_graph_or_later_call(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    configured = settings.model_copy(
        update={"declaration_provider_max_output_tokens_per_call": 7}
    )
    provider = _WrongTypedResultProvider(document_key)
    await DeclarationPipeline(provider, store=store, configured=configured).run(lease)

    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        run = await session.scalar(
            select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
        candidates = await session.scalar(
            select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )
        evidence = await session.scalar(
            select(func.count())
            .select_from(DeclarationCandidateEvidence)
            .join(DeclarationCandidate)
            .where(DeclarationCandidate.import_id == lease.import_id)
        )
        issues = await session.scalar(
            select(func.count()).select_from(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )
    assert provider.calls == ["inventory"]
    assert item is not None
    assert (item.status, item.error_code, item.input_tokens, item.output_tokens, item.attempt_count) == (
        "FAILED", "PROVIDER_RESULT_INVALID", 13, 7, 1
    )
    assert run is not None and run.status == "FAILED" and run.input_tokens == 13 and run.output_tokens == 7
    assert (candidates, evidence, issues) == (0, 0, 0)


@pytest.mark.asyncio
async def test_multi_batch_fixed_pass_order_covers_every_page_without_canonical_mutation(seed_data) -> None:
    pages = tuple(f"Seite {number}" for number in range(1, 6))
    lease, document_key, store = await _seed_pipeline_import(seed_data, make_text_pdf(*pages))
    configured = settings.model_copy(
        update={
            "declaration_provider_batch_pages": 2,
            "declaration_provider_batch_chars": 80_000,
        }
    )
    provider = _DetailedBatchProvider(document_key, evidence_quote="Seite")
    async with get_tenant_session(lease.organization_id) as session:
        before_properties = await session.scalar(select(func.count()).select_from(Property))
        before_units = await session.scalar(select(func.count()).select_from(Unit))

    await DeclarationPipeline(provider, store=store, configured=configured).run(lease)

    by_method = {
        method: [page_numbers for recorded_method, page_numbers in provider.call_pages if recorded_method == method]
        for method in ("inventory", "extract_core", "extract_rules")
    }
    expected_batches = [(1, 2), (2, 3), (3, 4), (4, 5)]
    assert by_method == {
        "inventory": expected_batches,
        "extract_core": expected_batches,
        "extract_rules": expected_batches,
    }
    assert [method for method, _pages in provider.call_pages] == [
        "inventory", "inventory", "inventory", "inventory",
        "extract_core", "extract_core", "extract_core", "extract_core",
        "extract_rules", "extract_rules", "extract_rules", "extract_rules",
        "reconcile",
    ]
    assert all(
        current[-1] == following[0]
        for batches in by_method.values()
        for current, following in zip(batches, batches[1:])
    )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        document = await session.scalar(select(PropertyDocument).where(PropertyDocument.id == uuid.UUID(document_key)))
        after_properties = await session.scalar(select(func.count()).select_from(Property))
        after_units = await session.scalar(select(func.count()).select_from(Unit))
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert document is not None and document.page_count == 5
    assert (after_properties, after_units) == (before_properties, before_units)


class _GarageProvider(_DetailedBatchProvider):
    """Reads two equal parking spaces without a number on every page it is given, and their numbers in a recheck."""

    def _units(self, documents, number):
        return [
            dict(number=number(page.pdf_page, index), usage_type="STELLPLATZ", share="1/10", confidence=0.99,
                 evidence=[dict(document_key=document.document_key, pdf_page=page.pdf_page, quote="Seite")])
            for document in documents for page in document.pages for index in (1, 2)
        ]

    async def extract_core(self, documents, *, max_output_tokens):
        self.core_output = CoreExtractionOutput(
            units=self._units(documents, lambda page, index: "[unreadable]"), facts=self.core_output.facts,
        )
        return await super().extract_core(documents, max_output_tokens=max_output_tokens)

    async def recheck(self, documents, issue_codes, subject_keys, *, max_output_tokens):
        self._record("recheck", documents)
        return self._result("recheck", TargetedRecheckOutput(
            units=self._units(documents, lambda page, index: f"G{page}{index}"),
        ))


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_pages", [1, 2, 3, 20])
async def test_units_without_a_number_reach_the_review_for_every_batch_size(seed_data, batch_pages) -> None:
    """Once from the core requests, however they are cut. What the recheck reads differently stands beside it, with a notice."""
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf(*(f"Seite {number}" for number in range(1, 6)))
    )
    provider = _GarageProvider(document_key, evidence_quote="Seite")
    # A passage that is not on page 3 sends this page to the recheck.
    provider.reconciliation_output.facts[0].evidence[0].pdf_page = 3
    provider.reconciliation_output.facts[0].evidence[0].quote = "nicht vorhandene Formulierung"
    configured = settings.model_copy(update={"declaration_provider_batch_pages": batch_pages})
    await DeclarationPipeline(provider, store=store, configured=configured).run(lease)

    assert [pages for method, pages in provider.call_pages if method == "recheck"] == [(3,)]
    async with get_tenant_session(lease.organization_id) as session:
        units = (await session.scalars(select(DeclarationCandidate).where(
            DeclarationCandidate.import_id == lease.import_id, DeclarationCandidate.candidate_type == "UNIT_CREATE",
        ))).all()
        noticed = (await session.scalars(select(DeclarationCandidateIssue).where(
            DeclarationCandidateIssue.import_id == lease.import_id,
            DeclarationCandidateIssue.code == "UNIT_READINGS_DIFFER"))).all()
    numbers = {unit.id: unit.proposed_value_json.get("number", {}).get("value") for unit in units}
    assert len(units) == 12 and sorted(filter(None, numbers.values())) == ["G31", "G32"]
    assert {issue.details_json["pdf_page"] for issue in noticed} == {3}
    assert sorted(numbers[issue.candidate_id] or "" for issue in noticed) == ["", "", "G31", "G32"]


@pytest.mark.asyncio
async def test_escape_heavy_oversized_page_is_envelope_batched_before_all_fixed_passes(seed_data) -> None:
    source = ('"\\\\') * 900
    configured = settings.model_copy(
        update={
            "declaration_provider_batch_pages": 20,
            "declaration_provider_batch_chars": 900,
        }
    )
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = configured
    page = PageInput("doc", 1, source, 1.0)
    batches = pipeline._page_batches((page,))
    unique_segments = {
        (item.segment_no, item.segment_count): item
        for batch in batches
        for item in batch.pages
    }
    assert [(item.segment_no, item.segment_count) for item in unique_segments.values()] == sorted(unique_segments)
    assert "".join(
        item.text.split("\n", 1)[1]
        for _key, item in sorted(unique_segments.items())
    ) == source
    assert all(
        len(_serialize_provider_request(method, documents=batch.as_documents())) <= configured.declaration_provider_batch_chars
        for batch in batches
        for method in ("inventory", "extract_core", "extract_rules")
    )

    lease, document_key, store = await _seed_pipeline_import(seed_data, make_text_pdf(source))
    provider = _DetailedBatchProvider(document_key, evidence_quote='"')
    await DeclarationPipeline(provider, store=store, configured=configured).run(lease)

    assert provider.calls[-1] == "reconcile"
    assert provider.serialized_request_sizes
    assert all(
        size <= configured.declaration_provider_batch_chars
        for method, size in provider.serialized_request_sizes
        if method in {"inventory", "extract_core", "extract_rules"}
    )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert item is not None and item.status == "NEEDS_REVIEW"


@pytest.mark.asyncio
async def test_provider_failure_usage_is_settled_once(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _AttachedUsageFailureProvider(document_key)
    await DeclarationPipeline(provider, store=store).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert provider.calls == ["inventory"]
    assert item is not None and item.status == "FAILED" and item.input_tokens == 5 and item.output_tokens == 2 and item.attempt_count == 1


@pytest.mark.asyncio
async def test_integrity_failure_happens_before_provider_call(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    storage_key = next(iter(store._data))
    store._data[storage_key] = b"not the recorded PDF"
    provider = _RecordingProvider(document_key)
    await DeclarationPipeline(provider, store=store).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert provider.calls == []
    assert item is not None and item.status == "FAILED" and item.error_code == "STORAGE_INTEGRITY_MISMATCH"


@pytest.mark.asyncio
async def test_known_out_of_range_evidence_is_bound_blocker_but_unknown_evidence_stops(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    await DeclarationPipeline(_OutOfRangeRelationProvider(document_key), store=store).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        issue = await session.scalar(
            select(DeclarationCandidateIssue)
            .where(DeclarationCandidateIssue.import_id == lease.import_id)
            .where(DeclarationCandidateIssue.code == "EVIDENCE_PAGE_OUT_OF_RANGE")
        )
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert issue is not None and issue.candidate_id is not None

    unknown_lease, unknown_key, unknown_store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    await DeclarationPipeline(_UnknownEvidenceProvider(unknown_key), store=unknown_store).run(unknown_lease)
    async with get_tenant_session(unknown_lease.organization_id) as session:
        failed = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == unknown_lease.import_id))
        candidates = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == unknown_lease.import_id))
    assert failed is not None and failed.status == "FAILED" and failed.error_code == "UNKNOWN_EVIDENCE_DOCUMENT"
    assert candidates == 0


@pytest.mark.asyncio
async def test_invented_quote_is_bound_as_a_candidate_blocker_before_review(seed_data) -> None:
    class _InventedQuoteProvider(_RecordingProvider):
        def __init__(self, document_key: str) -> None:
            super().__init__(document_key)
            self.reconciliation_output.facts[0].evidence[0].quote = (
                "nicht vorhandene erfundene Formulierung"
            )

    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )

    await DeclarationPipeline(_InventedQuoteProvider(document_key), store=store).run(lease)

    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(
            select(DeclarationImport).where(DeclarationImport.id == lease.import_id)
        )
        blockers = (
            await session.execute(
                select(DeclarationCandidateIssue)
                .where(DeclarationCandidateIssue.import_id == lease.import_id)
                .where(DeclarationCandidateIssue.code == "EVIDENCE_QUOTE_NOT_FOUND")
            )
        ).scalars().all()

    assert item is not None and item.status == "NEEDS_REVIEW"
    assert blockers
    assert all(issue.candidate_id is not None for issue in blockers)


@pytest.mark.asyncio
async def test_invented_inventory_relation_quote_remains_bound_after_recheck(seed_data) -> None:
    class _InventedInventoryRelationProvider(_RecordingProvider):
        def __init__(self, document_key: str) -> None:
            super().__init__(document_key)
            self.inventory_output = DocumentInventoryOutput(
                documents=[
                    {
                        "document_key": document_key,
                        "document_type": "DECLARATION",
                        "title": "Teilung",
                        "relations": [
                            {
                                "relation_type": "SUPPLEMENTS",
                                "target_document_key": document_key,
                                "evidence": [
                                    {
                                        "document_key": document_key,
                                        "pdf_page": 1,
                                        "quote": "nicht vorhandene Inventarformulierung",
                                    }
                                ],
                            }
                        ],
                    }
                ]
            )

    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _InventedInventoryRelationProvider(document_key)

    await DeclarationPipeline(provider, store=store).run(lease)

    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(
            select(DeclarationImport).where(DeclarationImport.id == lease.import_id)
        )
        blockers = (
            await session.execute(
                select(DeclarationCandidateIssue)
                .where(DeclarationCandidateIssue.import_id == lease.import_id)
                .where(DeclarationCandidateIssue.code == "EVIDENCE_QUOTE_NOT_FOUND")
            )
        ).scalars().all()

    assert provider.calls == [
        "inventory",
        "extract_core",
        "extract_rules",
        "reconcile",
        "recheck",
    ]
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert len(blockers) == 1
    assert blockers[0].candidate_id is not None


class _InventoryRelationProvider(_RecordingProvider):
    """An inventory answer that lists the given documents; the first one relates to each (type, target) pair.

    With ``every_document_relates`` each listed document does, citing its own first page. The inventory that
    reconcile is sent is kept, so a test sees what the later steps work with.
    """

    def __init__(
        self,
        keys: list[str],
        relations: list[tuple[str, str]] = (),
        *,
        own_keys: list[str] | None = None,
        every_document_relates: bool = False,
    ) -> None:
        super().__init__(keys[0])
        self.reconcile_inventory: DocumentInventoryOutput | None = None
        entries = [
            {"document_key": key, "document_type": "DECLARATION", "title": "Teilung"}
            for key in (own_keys if own_keys is not None else keys)
        ]
        for entry in entries if every_document_relates else entries[:1]:
            entry["relations"] = [
                {
                    "relation_type": kind,
                    "target_document_key": target,
                    "evidence": [{"document_key": entry["document_key"], "pdf_page": 1, "quote": "Teilungserklärung"}],
                }
                for kind, target in relations
            ]
        self.inventory_output = DocumentInventoryOutput(documents=entries)

    async def reconcile(self, inventory, core, rules, *, max_output_tokens):
        self.reconcile_inventory = inventory
        return await super().reconcile(inventory, core, rules, max_output_tokens=max_output_tokens)


async def _import_state(lease: WorkerLease):
    """The import row, its run, its relation candidates and the issues of the import."""
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        run = await session.scalar(
            select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
        relation_candidates = (
            await session.execute(
                select(DeclarationCandidate)
                .where(DeclarationCandidate.import_id == lease.import_id)
                .where(DeclarationCandidate.candidate_type == "DOCUMENT_RELATION")
            )
        ).scalars().all()
        issues = (
            await session.execute(
                select(DeclarationCandidateIssue)
                .where(DeclarationCandidateIssue.import_id == lease.import_id)
            )
        ).scalars().all()
    return item, run, relation_candidates, issues


async def _second_document_key(lease: WorkerLease) -> str:
    """The document key (its id) of the import's second document."""
    async with get_tenant_session(lease.organization_id) as session:
        return str(
            await session.scalar(
                select(DeclarationImportDocument.document_id)
                .where(DeclarationImportDocument.import_id == lease.import_id)
                .where(DeclarationImportDocument.sequence_no == 2)
            )
        )


_UNMATCHED = "DOCUMENT_RELATION_TARGET_UNMATCHED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("relation_type", "sentence"),
    [
        ("REFERENCES", "verweist auf „Aufteilungsplan“ (Seite 1)."),
        ("AMENDS", "ändert „Aufteilungsplan“ (Seite 1)."),
        ("SUPPLEMENTS", "ergänzt „Aufteilungsplan“ (Seite 1)."),
    ],
)
async def test_a_relation_to_a_document_outside_the_import_is_left_out_and_reaches_the_review_as_a_hint(
    seed_data, relation_type, sentence
) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _InventoryRelationProvider([document_key], [(relation_type, "Aufteilungsplan")])

    await DeclarationPipeline(provider, store=store).run(lease)

    item, _run, relation_candidates, issues = await _import_state(lease)
    assert item is not None and (item.status, item.error_code) == ("NEEDS_REVIEW", None)
    assert provider.calls == ["inventory", "extract_core", "extract_rules", "reconcile"]
    # No candidate for the relation; one import-level hint that names the document, the relation and the page.
    assert relation_candidates == []
    assert [(issue.code, issue.severity, issue.candidate_id, issue.resolution_status) for issue in issues] == [
        (_UNMATCHED, "INFO", None, "OPEN")
    ]
    assert issues[0].message == (
        f"Das Dokument „Teilung“ {sentence} Der Verweis konnte keinem hochgeladenen Dokument "
        "zugeordnet werden; die Beziehung wurde nicht übernommen."
    )
    assert issues[0].details_json == {"document_key": document_key, "pdf_page": 1}
    # The inventory that the later steps use no longer contains the relation.
    assert provider.reconcile_inventory is not None
    assert [document.relations for document in provider.reconcile_inventory.documents] == [[]]


@pytest.mark.asyncio
async def test_two_left_out_relations_give_two_hints_and_a_relation_between_uploaded_documents_stays(seed_data) -> None:
    lease, first_key, store = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung\nHauptstraße 1"),
        second_pdf=make_text_pdf("Nachtrag\nHauptstraße 1"),
    )
    second_key = await _second_document_key(lease)
    provider = _InventoryRelationProvider(
        [first_key, second_key],
        [("SUPPLEMENTS", second_key), ("REFERENCES", "Aufteilungsplan"), ("AMENDS", "Nachtrag 7")],
    )

    await DeclarationPipeline(provider, store=store).run(lease)

    item, _run, relation_candidates, issues = await _import_state(lease)
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert [candidate.stable_key for candidate in relation_candidates] == [
        f"relation:{first_key}:SUPPLEMENTS:{second_key}"
    ]
    assert [(issue.code, issue.candidate_id) for issue in issues] == [(_UNMATCHED, None)] * 2
    assert sorted(issue.message.split(" (Seite")[0] for issue in issues) == [
        "Das Dokument „Teilung“ verweist auf „Aufteilungsplan“",
        "Das Dokument „Teilung“ ändert „Nachtrag 7“",
    ]
    # The inventory is sorted by document id, which is random: compare by document, not by position.
    assert provider.reconcile_inventory is not None
    assert {
        document.document_key: [(relation.relation_type, relation.target_document_key) for relation in document.relations]
        for document in provider.reconcile_inventory.documents
    } == {first_key: [("SUPPLEMENTS", second_key)], second_key: []}


@pytest.mark.asyncio
async def test_two_left_out_relations_stay_two_issues_when_their_hint_text_is_the_same(seed_data) -> None:
    # Two uploaded documents with the same title each refer to the same name on page 1: the hints read the same.
    lease, first_key, store = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung\nHauptstraße 1"),
        second_pdf=make_text_pdf("Nachtrag\nHauptstraße 1"),
        second_title="Teilung",
    )
    second_key = await _second_document_key(lease)
    provider = _InventoryRelationProvider(
        [first_key, second_key], [("REFERENCES", "Aufteilungsplan")], every_document_relates=True
    )

    await DeclarationPipeline(provider, store=store).run(lease)

    item, _run, relation_candidates, issues = await _import_state(lease)
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert relation_candidates == []
    assert [(issue.code, issue.candidate_id) for issue in issues] == [(_UNMATCHED, None)] * 2
    assert len({issue.message for issue in issues}) == 1
    assert sorted(issue.details_json["document_key"] for issue in issues) == sorted([first_key, second_key])


@pytest.mark.asyncio
async def test_an_inventory_entry_of_a_document_outside_the_import_fails_before_any_extraction_call(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    provider = _InventoryRelationProvider([document_key], own_keys=[document_key, "not-a-document-of-the-import"])

    await DeclarationPipeline(provider, store=store).run(lease)

    item, run, relation_candidates, issues = await _import_state(lease)
    assert provider.calls == ["inventory"]
    # Only the inventory call is in the accounting: no extraction reservation was made, none is left.
    assert item is not None
    assert (item.status, item.error_code, item.input_tokens, item.output_tokens, item.attempt_count) == (
        "FAILED", "UNKNOWN_INVENTORY_DOCUMENT", 13, 7, 1
    )
    assert run is not None and (run.status, run.input_tokens, run.output_tokens) == ("FAILED", 13, 7)
    assert (relation_candidates, issues) == ([], [])


@pytest.mark.asyncio
async def test_an_inventory_that_misses_a_document_of_the_import_fails_before_any_extraction_call(seed_data) -> None:
    lease, first_key, store = await _seed_pipeline_import(
        seed_data,
        make_text_pdf("Teilungserklärung\nHauptstraße 1"),
        second_pdf=make_text_pdf("Nachtrag\nHauptstraße 1"),
    )
    provider = _InventoryRelationProvider([first_key])

    await DeclarationPipeline(provider, store=store).run(lease)

    item, run, _candidates, _issues = await _import_state(lease)
    assert provider.calls == ["inventory"]
    assert item is not None
    assert (item.status, item.error_code, item.input_tokens, item.output_tokens) == (
        "FAILED", "MISSING_INVENTORY_DOCUMENT", 13, 7
    )
    assert run is not None and (run.input_tokens, run.output_tokens) == (13, 7)


@pytest.mark.asyncio
async def test_a_retry_after_a_version_change_asks_for_the_inventory_again_and_leaves_the_old_run_as_it_was(
    seed_data,
) -> None:
    """An import that ran under the previous prompt, schema and harness versions and is retried after the deploy.

    The versions label the run that made the calls. The retry opens a new run under the current ones and asks for the
    inventory again (model answers are not stored, so none of the earlier run can be reused); the earlier run and its
    pass ledger rows keep the versions they ran with (issue #876).
    """
    import json
    from contextlib import closing

    import psycopg2

    from tests.conftest import MIGRATOR_SYNC_URL

    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    old = ("declaration-v4", "2", "6")
    old_run_id = uuid.uuid4()
    old_inventory_pass = ProviderPassMetadata.from_values(
        pass_id="inventory", attempt_no=1, stage="provider", configured_model="gpt-5.6-luna",
        returned_model_id="gpt-5.6-luna", reasoning_effort="medium", request_id=None,
        prompt_version=old[0], prompt_sha256="0" * 64, schema_version=old[1], schema_sha256="1" * 64,
        harness_version=old[2], harness_sha256="2" * 64, input_tokens=17, cached_input_tokens=0,
        cache_write_input_tokens=0, output_tokens=11, estimated_cost_usd=Decimal("0.000001"), latency_ms=1,
        retry_count=0, route_action="NONE", route_reason_codes=(), failure_class=None,
    )
    with closing(psycopg2.connect(MIGRATOR_SYNC_URL)) as connection, connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO declaration_extraction_run (id, organization_id, import_id, status, provider, model_name, "
            "prompt_version, schema_version, harness_version, error_code, completed_at) "
            "VALUES (%s, %s, %s, 'FAILED', 'OpenAiDeclarationProvider', 'gpt-5.6-luna', %s, %s, %s, "
            "'PROVIDER_TIMEOUT', now())",
            (str(old_run_id), str(lease.organization_id), str(lease.import_id), *old),
        )
        cursor.execute(
            "INSERT INTO declaration_import_pass (organization_id, declaration_extraction_run_id, attempt_no, safe_metadata) "
            "VALUES (%s, %s, 1, %s::jsonb)",
            (str(lease.organization_id), str(old_run_id), json.dumps(old_inventory_pass.as_safe_dict())),
        )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "RETRY_WAIT"
        item.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        item.error_code = "PROVIDER_TIMEOUT"
        item.error_message = "PROVIDER_TIMEOUT"
    provider = _RecordingProvider(document_key)

    await DeclarationPipeline(provider, store=store).run(lease)

    assert provider.calls[0] == "inventory", "the earlier run's inventory answer is not reused"
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        runs = (
            await session.execute(
                select(DeclarationExtractionRun)
                .where(DeclarationExtractionRun.import_id == lease.import_id)
                .order_by(DeclarationExtractionRun.started_at)
            )
        ).scalars().all()
        old_rows = (
            await session.execute(
                select(DeclarationImportPass).where(DeclarationImportPass.declaration_extraction_run_id == old_run_id)
            )
        ).scalars().all()
    assert item is not None and item.status == "NEEDS_REVIEW"
    earlier, current = runs
    assert earlier.id == old_run_id
    assert (earlier.status, earlier.prompt_version, earlier.schema_version, earlier.harness_version) == ("FAILED", *old)
    assert (current.status, current.prompt_version, current.schema_version, current.harness_version) == (
        "SUCCEEDED", settings.declaration_prompt_version, settings.declaration_schema_version,
        settings.declaration_harness_version,
    )
    assert (settings.declaration_prompt_version, settings.declaration_schema_version,
            settings.declaration_harness_version) != old
    assert [(row.attempt_no, row.safe_metadata["prompt_version"], row.safe_metadata["harness_version"])
            for row in old_rows] == [(1, old[0], old[2])]


@pytest.mark.asyncio
async def test_due_retry_wait_lease_restarts_and_clears_retry_metadata(seed_data) -> None:
    lease, document_key, store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "RETRY_WAIT"
        item.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        item.error_code = "PROVIDER_TIMEOUT"
        item.error_message = "PROVIDER_TIMEOUT"
    await DeclarationPipeline(_RecordingProvider(document_key), store=store).run(lease)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert item is not None and item.status == "NEEDS_REVIEW"
    assert item.next_attempt_at is None and item.error_code is None and item.error_message is None


def _draft(stable_key: str, document_id: uuid.UUID) -> DraftCandidate:
    return DraftCandidate(
        stable_key=stable_key,
        candidate_type="PROPERTY_FIELD",
        subject_key="property:main",
        field_key="street",
        operation="CREATE",
        previous_value_json=None,
        proposed_value_json={"kind": "TEXT", "value": "Hauptstraße 1"},
        confidence=Decimal("0.99"),
        risk_class="CRITICAL",
        requires_individual_review=True,
        evidence=(DraftEvidence(document_id, 1, None, None, "Beleg"),),
    )


@pytest.mark.asyncio
async def test_stale_start_checkpoint_and_failure_cannot_mutate_real_rows(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "PREFLIGHT"
        item.lease_token = uuid.uuid4()
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    pipeline._provider = object()
    pipeline._tenant_session_factory = get_tenant_session
    pipeline._active_lease = lease
    pipeline._active_run_id = None
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._start_run(lease)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._checkpoint(ledger)
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._fail(lease, "TEST_FAILURE", retryable=False, ledger=ledger)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        runs = await session.scalar(
            select(func.count()).select_from(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id)
        )
    assert item is not None and item.status == "PREFLIGHT" and item.error_code is None
    assert runs == 0


@pytest.mark.asyncio
async def test_cancel_closes_running_run_in_same_real_transaction(seed_data) -> None:
    lease, _document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        session.add(
            DeclarationExtractionRun(
                organization_id=lease.organization_id,
                import_id=lease.import_id,
                status="RUNNING",
                provider="test",
                model_name="test",
                prompt_version="test",
                schema_version="test",
                harness_version="test",
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=Decimal("0"),
            )
        )
        await session.flush()
        from sqlalchemy import text
        await session.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {'actor':str(seed_data['user_a_admin_id'])})
        await DeclarationImportService(session, lease.organization_id, seed_data["user_a_admin_id"]).cancel(lease.import_id)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        run = await session.scalar(select(DeclarationExtractionRun).where(DeclarationExtractionRun.import_id == lease.import_id))
    assert item is not None and item.status == "CANCELLED"
    assert run is not None and run.status == "FAILED" and run.error_code == "IMPORT_CANCELLED" and run.completed_at is not None


@pytest.mark.asyncio
async def test_real_graph_replacement_rolls_back_on_fk_error_and_reviewed_collision(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    document_id = uuid.UUID(document_key)
    async with get_tenant_session(lease.organization_id) as session:
        await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
            lease.import_id,
            (_draft("candidate:prior", document_id),),
            (
                DraftIssue("PRIOR", "BLOCKER", "prior graph", "candidate:prior"),
                DraftIssue("PRIOR_IMPORT", "WARNING", "prior import issue", None),
            ),
        )
    with pytest.raises(IntegrityError):
        async with get_tenant_session(lease.organization_id) as session:
            await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
                lease.import_id,
                (_draft("candidate:fk", uuid.uuid4()),),
                (),
            )
    async with get_tenant_session(lease.organization_id) as session:
        candidates = (await session.execute(
            select(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )).scalars().all()
        evidence = (await session.execute(
            select(DeclarationCandidateEvidence)
            .join(DeclarationCandidate)
            .where(DeclarationCandidate.import_id == lease.import_id)
        )).scalars().all()
        issues = (await session.execute(
            select(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )).scalars().all()
    assert [item.stable_key for item in candidates] == ["candidate:prior"]
    assert [item.quote for item in evidence] == ["Beleg"]
    assert [
        (item.code, item.message, item.candidate_id is None)
        for item in issues
    ] == [
        ("PRIOR", "prior graph", False),
        ("PRIOR_IMPORT", "prior import issue", True),
    ]
    async with get_tenant_session(lease.organization_id) as session:
        session.add(
            DeclarationCandidate(
                organization_id=lease.organization_id,
                import_id=lease.import_id,
                stable_key="candidate:protected",
                candidate_type="PROPERTY_FIELD",
                subject_key="property:main",
                field_key="street",
                operation="CREATE",
                confidence=Decimal("0.99"),
                risk_class="CRITICAL",
                requires_individual_review=True,
                review_status="ACCEPTED",
                reviewed_by=seed_data["user_a_admin_id"],
                reviewed_at=datetime.now(timezone.utc),
            )
        )
    with pytest.raises(ValueError, match="PROTECTED_REVIEWED_CANDIDATE_COLLISION"):
        async with get_tenant_session(lease.organization_id) as session:
            await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
                lease.import_id,
                (_draft("candidate:protected", document_id),),
                (),
            )
    async with get_tenant_session(lease.organization_id) as session:
        protected = await session.scalar(
            select(DeclarationCandidate)
            .where(DeclarationCandidate.import_id == lease.import_id)
            .where(DeclarationCandidate.stable_key == "candidate:protected")
        )
    assert protected is not None and protected.review_status == "ACCEPTED"


@pytest.mark.asyncio
async def test_final_cas_miss_after_graph_insert_rolls_back_real_transaction(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    document_id = uuid.UUID(document_key)
    stale = lease
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "RECONCILING"
        item.lease_token = uuid.uuid4()
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        async with get_tenant_session(lease.organization_id) as session:
            candidate_repo = DeclarationCandidateRepository(session, lease.organization_id)
            import_repo = DeclarationImportRepository(session, lease.organization_id)
            await candidate_repo.replace_for_import(
                lease.import_id,
                (_draft("candidate:cas", document_id),),
                (DraftIssue("TEST", "BLOCKER", "safe", "candidate:cas"),),
            )
            if not await import_repo.transition_with_lease(
                stale,
                {"RECONCILING"},
                "NEEDS_REVIEW",
                {"current_stage": "review"},
            ):
                raise PipelineFailure("LEASE_LOST")
    async with get_tenant_session(lease.organization_id) as session:
        candidates = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id))
        evidence = await session.scalar(
            select(func.count()).select_from(DeclarationCandidateEvidence).join(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )
        issues = await session.scalar(
            select(func.count()).select_from(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert (candidates, evidence, issues) == (0, 0, 0)
    assert item is not None and item.status == "RECONCILING"


@pytest.mark.asyncio
async def test_stale_publish_leaves_graph_page_count_and_run_unchanged(seed_data) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    document_id = uuid.UUID(document_key)
    async with get_tenant_session(lease.organization_id) as session:
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "RECONCILING"
        item.lease_token = uuid.uuid4()
        run = DeclarationExtractionRun(
            organization_id=lease.organization_id,
            import_id=lease.import_id,
            status="RUNNING",
            provider="test",
            model_name="test",
            prompt_version="test",
            schema_version="test",
            harness_version="test",
            input_tokens=0,
            output_tokens=0,
            estimated_cost_usd=Decimal("0"),
        )
        session.add(run)
        await session.flush()
        run_id = run.id
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    pipeline._tenant_session_factory = get_tenant_session
    pipeline._active_run_id = run_id
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)
    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._publish(lease, {document_key: 9}, (_draft("candidate:stale", document_id),), (), ledger)
    async with get_tenant_session(lease.organization_id) as session:
        candidates = await session.scalar(select(func.count()).select_from(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id))
        document = await session.scalar(select(PropertyDocument).where(PropertyDocument.id == document_id))
        run = await session.scalar(select(DeclarationExtractionRun).where(DeclarationExtractionRun.id == run_id))
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert candidates == 0
    assert document is not None and document.page_count == 1
    assert run is not None and run.status == "RUNNING" and run.completed_at is None
    assert item is not None and item.status == "RECONCILING"


@pytest.mark.asyncio
async def test_publish_final_cas_miss_rolls_back_graph_page_count_run_and_import(seed_data, monkeypatch) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    document_id = uuid.UUID(document_key)
    async with get_tenant_session(lease.organization_id) as session:
        await DeclarationCandidateRepository(session, lease.organization_id).replace_for_import(
            lease.import_id,
            (_draft("candidate:prior", document_id),),
            (
                DraftIssue("PRIOR", "BLOCKER", "prior graph", "candidate:prior"),
                DraftIssue("PRIOR_IMPORT", "WARNING", "prior import issue", None),
            ),
        )
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
        assert item is not None
        item.status = "RECONCILING"
        run = DeclarationExtractionRun(
            organization_id=lease.organization_id,
            import_id=lease.import_id,
            status="RUNNING",
            provider="test",
            model_name="test",
            prompt_version="test",
            schema_version="test",
            harness_version="test",
            input_tokens=0,
            output_tokens=0,
            estimated_cost_usd=Decimal("0"),
        )
        session.add(run)
        await session.flush()
        run_id = run.id

    class _FinalCasMissRepository(DeclarationImportRepository):
        async def transition_with_lease(self, lease, expected, status, values):
            if status == "NEEDS_REVIEW":
                return False
            return await super().transition_with_lease(lease, expected, status, values)

    monkeypatch.setattr(pipeline_module, "DeclarationImportRepository", _FinalCasMissRepository)
    pipeline = object.__new__(DeclarationPipeline)
    pipeline._settings = settings
    pipeline._tenant_session_factory = get_tenant_session
    pipeline._active_run_id = run_id
    ledger = _Ledger(0, 0, Decimal("0"), 0, 500_000, 60_000, Decimal("1"), settings)

    with pytest.raises(PipelineFailure, match="LEASE_LOST"):
        await pipeline._publish(
            lease,
            {document_key: 9},
            (_draft("candidate:new", document_id),),
            (DraftIssue("NEW", "BLOCKER", "new graph", "candidate:new"),),
            ledger,
        )

    async with get_tenant_session(lease.organization_id) as session:
        candidates = (await session.execute(
            select(DeclarationCandidate).where(DeclarationCandidate.import_id == lease.import_id)
        )).scalars().all()
        evidence = (await session.execute(
            select(DeclarationCandidateEvidence)
            .join(DeclarationCandidate)
            .where(DeclarationCandidate.import_id == lease.import_id)
        )).scalars().all()
        issues = (await session.execute(
            select(DeclarationCandidateIssue).where(DeclarationCandidateIssue.import_id == lease.import_id)
        )).scalars().all()
        document = await session.scalar(select(PropertyDocument).where(PropertyDocument.id == document_id))
        run = await session.scalar(select(DeclarationExtractionRun).where(DeclarationExtractionRun.id == run_id))
        item = await session.scalar(select(DeclarationImport).where(DeclarationImport.id == lease.import_id))
    assert [candidate.stable_key for candidate in candidates] == ["candidate:prior"]
    assert [item.quote for item in evidence] == ["Beleg"]
    assert {
        (issue.code, issue.message, issue.candidate_id is None)
        for issue in issues
    } == {
        ("PRIOR", "prior graph", False),
        ("PRIOR_IMPORT", "prior import issue", True),
    }
    assert document is not None and document.page_count == 1
    assert run is not None and run.status == "RUNNING" and run.completed_at is None
    assert item is not None and item.status == "RECONCILING"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "property_subject, unit_subject",
    [("property:main", "unit:one"), ("property", "unit")],
    ids=["suffixed-subjects", "bare-subjects"],
)
async def test_existing_property_conversion_uses_real_decimal_mea_and_bound_blockers(
    seed_data, property_subject, unit_subject
) -> None:
    lease, document_key, _store = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilungserklärung\nHauptstraße 1")
    )
    async with get_tenant_session(lease.organization_id) as session:
        property_row = Property(
            organization_id=lease.organization_id,
            name="Haus",
            street="Hauptstraße 1",
            zip_code="40213",
            city="Düsseldorf",
            management_type="WEG",
            mea_denominator=100,
            mea_scale_status="CONFIRMED",
        )
        session.add(property_row)
        await session.flush()
        unit = Unit(
            organization_id=lease.organization_id,
            property_id=property_row.id,
            number="1",
            location="EG",
            usage_type="WOHNUNG",
            area=Decimal("50.00"),
            heated_area=Decimal("45.00"),
            mea=Decimal("100"),
        )
        session.add(unit)
        await session.flush()
        property_id, unit_id = property_row.id, unit.id
    evidence = [{"document_key": document_key, "pdf_page": 1, "quote": "Beleg"}]
    facts = [
        FactPayload(subject_key=property_subject, field="street", raw_value="Hauptstraße 1", normalized_value=TextValue(kind="TEXT", value="Hauptstraße 1"), confidence=.99, evidence=evidence),
        FactPayload(subject_key=property_subject, field="mea_denominator", raw_value="100", normalized_value=IntegerValue(kind="INTEGER", value=100), confidence=.99, evidence=evidence),
        FactPayload(subject_key=unit_subject, field="number", raw_value="1", normalized_value=TextValue(kind="TEXT", value="1"), confidence=.99, evidence=evidence),
        FactPayload(subject_key=unit_subject, field="area", raw_value="50", normalized_value=DecimalValue(kind="DECIMAL", value="50", unit="m²"), confidence=.99, evidence=evidence),
        FactPayload(subject_key=unit_subject, field="heated_area", raw_value="46", normalized_value=DecimalValue(kind="DECIMAL", value="46", unit="m²"), confidence=.99, evidence=evidence),
        FactPayload(subject_key=unit_subject, field="mea", raw_value="100/100", normalized_value=MeaFraction(kind="MEA", numerator=100, denominator=100), confidence=.99, evidence=evidence),
    ]
    imported = SimpleNamespace(mode="EXISTING_PROPERTY", target_property_id=property_id)
    inventory = DocumentInventoryOutput(documents=[{"document_key": document_key, "document_type": "DECLARATION", "title": "Teilung"}])
    output = ReconciliationOutput(facts=facts, rules=[], mea_set_status="COMPLETE")
    drafts, issues = _candidate_drafts(imported, inventory, output, (), {document_key: uuid.UUID(document_key)}, property_row, [unit])
    by_key = {item.stable_key: item for item in drafts}
    assert by_key[f"fact:{property_subject}:street"].operation == "KEEP"
    assert by_key[f"fact:{unit_subject}:area"].operation == "KEEP"
    assert by_key[f"fact:{unit_subject}:heated_area"].operation == "UPDATE"
    assert by_key[f"fact:{unit_subject}:mea"].operation == "KEEP"
    assert all(item.operation != "DELETE" for item in drafts)
    rescale_facts = [*facts]
    rescale_facts[1] = FactPayload(subject_key=property_subject, field="mea_denominator", raw_value="200", normalized_value=IntegerValue(kind="INTEGER", value=200), confidence=.88, evidence=evidence)
    rescale_facts[-1] = FactPayload(subject_key=unit_subject, field="mea", raw_value="100/200", normalized_value=MeaFraction(kind="MEA", numerator=100, denominator=200), confidence=.88, evidence=evidence)
    rescale, _ = _candidate_drafts(imported, inventory, ReconciliationOutput(facts=rescale_facts, rules=[], mea_set_status="PARTIAL"), (), {document_key: uuid.UUID(document_key)}, property_row, [unit])
    rescale_candidate = next(item for item in rescale if item.candidate_type == "MEA_RESCALE")
    assert rescale_candidate.evidence and rescale_candidate.confidence == Decimal("0.88")
    property_row.mea_scale_status = "LEGACY_UNCONFIRMED"
    _drafts, blockers = _candidate_drafts(imported, inventory, output, (), {document_key: uuid.UUID(document_key)}, property_row, [unit])
    assert {item.candidate_stable_key for item in blockers if item.code == "MEA_CANONICAL_SCALE_UNCONFIRMED"} == {
        f"fact:{property_subject}:mea_denominator", f"fact:{unit_subject}:mea",
    }


def _drafts_with_page_check(output, *, relations=(), property_row=None, units=()):
    inventory = DocumentInventoryOutput(documents=[
        {"document_key": "d", "document_type": "DECLARATION", "title": "Teilung", "relations": list(relations)},
        {"document_key": "a", "document_type": "ANNEX", "title": "Anlage"},
        {"document_key": "b", "document_type": "ANNEX", "title": "Nachtrag"},
    ])
    counts = {"d": 1, "a": 1, "b": 1}
    index = EvidenceTextIndex.from_pages([PageInput("d", 1, "Lindenallee 12, Haus A, Einheit 1", 1.0)])
    issues = [
        *pipeline_module._validate_inventory_evidence(inventory, counts, evidence_index=index),
        *validate_reconciliation(output, counts, declared_mea_denominator=1000, evidence_index=index),
    ]
    drafts, notices = _candidate_drafts(
        SimpleNamespace(mode="EXISTING_PROPERTY" if property_row else "NEW_PROPERTY"),
        inventory, output, issues, {key: uuid.uuid4() for key in counts}, property_row, units,
    )
    return drafts, notices


def _cited_fact(subject, field, value, quote):
    return FactPayload(
        subject_key=subject, field=field, raw_value=value, normalized_value=TextValue(kind="TEXT", value=value),
        confidence=0.99, evidence=[{"document_key": "d", "pdf_page": 1, "quote": quote}],
    )


@pytest.mark.no_db
def test_missing_street_passage_binds_only_to_the_street_and_keeps_safe_page_details():
    output = ReconciliationOutput(facts=[
        _cited_fact("property:new", "name", "Haus A", "Haus A"),
        _cited_fact("property:new", "street", "Lindenallee 12", "Lindenallee 13"),
    ], rules=[])
    _, issues = _drafts_with_page_check(output)
    notice, = [issue for issue in issues if issue.code == "EVIDENCE_QUOTE_NOT_FOUND"]
    assert notice.candidate_stable_key == "fact:property:new:street"
    assert notice.details_json == {"document_key": "d", "pdf_page": 1}


@pytest.mark.no_db
def test_missing_passage_binds_to_the_second_rule_variant_even_with_the_same_subject():
    rules = [
        RulePayload(
            subject_key="rule:costs", title=title, topic="costs", summary=title, scope={}, effect={},
            confidence=0.99, clarification_needed=False,
            evidence=[{"document_key": "d", "pdf_page": 1, "quote": quote}],
        )
        for title, quote in [("A", "Haus A"), ("B", "Haus B")]
    ]
    drafts, issues = _drafts_with_page_check(ReconciliationOutput(facts=[], rules=rules))
    notice, = [issue for issue in issues if issue.code == "EVIDENCE_QUOTE_NOT_FOUND"]
    assert notice.candidate_stable_key == next(draft.stable_key for draft in drafts if draft.proposed_value_json["title"] == "B")
    assert notice.details_json == {"document_key": "d", "pdf_page": 1}


@pytest.mark.no_db
def test_invalid_page_binds_only_to_the_affected_relation_of_one_document():
    relations = [
        {"relation_type": "SUPPLEMENTS", "target_document_key": target,
         "evidence": [{"document_key": "d", "pdf_page": page, "quote": "Haus A"}]}
        for target, page in [("a", 1), ("b", 2)]
    ]
    _, issues = _drafts_with_page_check(ReconciliationOutput(facts=[], rules=[]), relations=relations)
    notice, = [issue for issue in issues if issue.code == "EVIDENCE_PAGE_OUT_OF_RANGE"]
    assert notice.candidate_stable_key == "relation:d:SUPPLEMENTS:b"
    assert notice.details_json == {"document_key": "d", "pdf_page": 2}


@pytest.mark.no_db
def test_unconfirmed_scale_binds_to_the_denominator_after_other_property_fields():
    output = ReconciliationOutput(facts=[
        _cited_fact("property:new", "name", "Haus A", "Haus A"),
        FactPayload(
            subject_key="property:new", field="mea_denominator", raw_value="1000",
            normalized_value=IntegerValue(kind="INTEGER", value=1000), confidence=0.99,
            evidence=[{"document_key": "d", "pdf_page": 1, "quote": "Haus A"}],
        ),
    ], rules=[])
    prop = SimpleNamespace(id=uuid.uuid4(), name="Haus A", mea_scale_status="LEGACY_UNCONFIRMED", mea_denominator=None)
    _, issues = _drafts_with_page_check(output, property_row=prop)
    notice, = [issue for issue in issues if issue.code == "MEA_CANONICAL_SCALE_UNCONFIRMED"]
    assert notice.candidate_stable_key == "fact:property:new:mea_denominator"
    assert notice.details_json is None


@pytest.mark.no_db
def test_matched_unit_fields_keep_subject_risk_but_only_the_affected_field_gets_the_blocker():
    output = ReconciliationOutput(facts=[
        _cited_fact("unit:1", "number", "1", "Einheit 1"),
        _cited_fact("unit:1", "location", "EG", "Obergeschoss"),
    ], rules=[])
    prop = SimpleNamespace(id=uuid.uuid4(), mea_scale_status="CONFIRMED", mea_denominator=1000)
    drafts, issues = _drafts_with_page_check(output, property_row=prop, units=[SimpleNamespace(number="1", location="EG")])
    notice, = [issue for issue in issues if issue.code == "EVIDENCE_QUOTE_NOT_FOUND"]
    assert notice.candidate_stable_key == "fact:unit:1:location"
    assert all(draft.risk_class == "CRITICAL" and draft.requires_individual_review for draft in drafts)


@pytest.mark.no_db
def test_rule_checks_and_additional_facts_bind_to_their_own_variants():
    evidence = [{"document_key": "d", "pdf_page": 1, "quote": "Haus A"}]
    first = RulePayload(
        subject_key="rule:costs", title="A", topic="costs", summary="A", scope={}, effect={},
        confidence=0.99, clarification_needed=False, evidence=evidence,
    )
    second = RulePayload(
        subject_key=first.subject_key, title="B", topic="costs", summary="B", scope={"unit_subject_keys": ["unit:missing"]},
        effect={"allocation_formula": {"declared_complete": True, "parts": [
            {"label": "Haus", "basis": "MEA", "share": {"kind": "PERCENTAGE", "value": "50"}},
        ]}},
        confidence=0.99, clarification_needed=False, evidence=evidence,
    )
    additional = AdditionalFactPayload(
        subject_key=first.subject_key, label="C", value="C", management_relevance="Kosten",
        confidence=0.99, clarification_needed=True, evidence=evidence,
    )
    drafts, notices = _drafts_with_page_check(
        ReconciliationOutput(facts=[], rules=[first, second], additional_facts=[additional])
    )
    keys = {draft.proposed_value_json["title"]: draft.stable_key for draft in drafts}
    assert {issue.code: issue.candidate_stable_key for issue in notices if issue.candidate_stable_key
            and issue.code != "DUPLICATE_RULE_SUBJECT"} == {
        "UNKNOWN_RULE_RELATION_TARGET": keys["B"],
        "ALLOCATION_TOTAL_INVALID": keys["B"],
        "ADDITIONAL_FACT_NEEDS_CLARIFICATION": keys["C"],
    }


@pytest.mark.no_db
def test_composite_unit_has_one_blocker_per_code_and_field_conflicts_keep_their_own_keys():
    output = ReconciliationOutput(facts=[
        _cited_fact("property:new", "name", "Haus A", "Haus A"),
        _cited_fact("property:new", "street", "Lindenallee 12", "Haus A"),
        _cited_fact("property:new", "street", "Lindenallee 13", "Haus A"),
        _cited_fact("unit:1", "number", "1", "Einheit 2"),
        _cited_fact("unit:1", "location", "EG", "Erdgeschoss"),
    ], rules=[])
    _, notices = _drafts_with_page_check(output)
    assert [issue.candidate_stable_key for issue in notices if issue.code == "CONFLICTING_FACT_ALTERNATIVES"] == [
        "fact:property:new:street"
    ]
    assert [issue.candidate_stable_key for issue in notices if issue.code == "EVIDENCE_QUOTE_NOT_FOUND"] == [
        "unit-create:unit:1"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["keep_update", "two_updates", "new_property", "existing_new_units"])
async def test_duplicate_unit_review_preserves_stored_units(seed_data, client_a_clerk, case):
    org = seed_data["org_a_id"]
    matched = case in {"keep_update", "two_updates"}
    new_property = case == "new_property"
    denominator = 700 if new_property else 1000
    address = dict(name="Haus", street="Hauptstraße 1", zip_code="40213", city="Düsseldorf", management_type="WEG")
    prop, units = None, []
    if not new_property:
        async with get_tenant_session(org) as session:
            prop = Property(organization_id=org, **address, mea_denominator=denominator, mea_scale_status="CONFIRMED")
            session.add(prop)
            await session.flush()
            units = [Unit(organization_id=org, property_id=prop.id, number="WE 1", location="EG",
                          usage_type="WOHNUNG", mea=300)]
            session.add_all(units)

    lease, key, _ = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilung"), status="NEEDS_REVIEW",
        mode="NEW_PROPERTY" if new_property else "EXISTING_PROPERTY", target_property_id=prop.id if prop else None,
    )
    facts = []

    def add(subject, field, value):
        facts.append(FactPayload(
            subject_key=subject, field=field, raw_value=str(value), confidence=.99,
            normalized_value=TextValue(kind="TEXT", value=value) if isinstance(value, str) else value,
            evidence=[{"document_key": key, "pdf_page": 1, "quote": "Teilung"}],
        ))

    if new_property:
        for field, value in address.items():
            add("property:new", field, value)
        add("property:new", "mea_denominator", IntegerValue(kind="INTEGER", value=denominator))
    for subject, numerator, location in (("unit:1", 300, "EG"), ("unit:2", 400, "DG")):
        number = "WE 1" if case == "keep_update" and subject == "unit:1" else "we 1"
        add(subject, "number", number if matched else "1")
        add(subject, "location", location)
        add(subject, "usage_type", "WOHNUNG")
        add(subject, "mea", MeaFraction(kind="MEA", numerator=numerator, denominator=denominator))
    output = ReconciliationOutput(facts=facts, rules=[], mea_set_status="COMPLETE" if new_property else "PARTIAL")
    inventory = DocumentInventoryOutput(documents=[{"document_key": key, "document_type": "DECLARATION", "title": "Teilung"}])
    async with get_tenant_session(org) as session:
        item = await session.get(DeclarationImport, lease.import_id)
        revision = item.draft_revision
        drafts, issues = _candidate_drafts(
            item, inventory, output, validate_reconciliation(output, {key: 1}, declared_mea_denominator=denominator),
            {key: uuid.UUID(key)}, prop, units,
        )
        assert "DUPLICATE_UNIT_NUMBER" in {issue.code for issue in issues}
        await DeclarationCandidateRepository(session, org).replace_for_import(item.id, drafts, issues)
        rows = list(await session.scalars(select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id)))

    base = f"/api/declaration-imports/{lease.import_id}"

    async def decide(row, decision, **extra):
        nonlocal revision
        response = await client_a_clerk.patch(f"{base}/candidates/{row.id}", json={
            "draft_revision": revision, "decision": decision, **extra,
        })
        assert response.status_code == 200, response.text
        revision = response.json()["draft_revision"]

    async def stored(property_id):
        async with get_tenant_session(org) as session:
            return (await session.execute(select(Unit.number, Unit.mea, Unit.location).where(
                Unit.property_id == property_id
            ).order_by(Unit.number))).all()

    for row in sorted(rows, key=lambda row: row.subject_key):
        if row.subject_key == "unit:2" and (row.field_key == "number" or row.candidate_type == "UNIT_CREATE"):
            assert row.operation == ("UPDATE" if matched else "CREATE")
            value = {"kind": "TEXT", "value": "WE 2" if matched else "2"}
            await decide(row, "CORRECTED", corrected_value=value if matched else {**row.proposed_value_json, "number": value})
        elif case == "two_updates" and row.field_key == "number":
            assert row.operation == "UPDATE"
            await decide(row, "REJECTED", comment="Doppelt erfasst")
        else:
            await decide(row, "ACCEPTED")

    expected = [] if new_property else [("WE 1", 300, "EG")]
    if matched:
        preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
        assert not preview["can_approve"] and not preview["pending_candidate_ids"], preview
        blocked = await client_a_clerk.post(f"{base}/approve", json={
            "draft_revision": revision, "idempotency_key": "duplicate-blocked",
        })
        assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "OPEN_BLOCKER"
        assert await stored(prop.id) == expected
        for row in rows:
            if row.subject_key == "unit:2":
                await decide(row, "REJECTED", comment="Doppelt erfasst")
    else:
        expected = [("1", 300, "EG"), ("2", 400, "DG"), *expected]
    preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
    assert preview["can_approve"], preview
    approved = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": revision, "idempotency_key": "duplicate-resolved",
    })
    assert approved.status_code == 200, approved.text
    assert await stored(uuid.UUID(approved.json()["property_id"])) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("case,stored,reading,total", [
    ("short", [450, 450], [45, 450, 100], 595),
    ("empty", [], [450, 400, 100], 950),
    ("confirm", [], [450, 400, 100], 950),
    ("mixed", [450, 450], [450, 450, 100], 910),
    ("below", [], [450, 450, 99], 999),
    ("above", [], [450, 450, 101], 1001),
    ("complete", [450, 450], [450, 450, 100], 1000),
    ("amendment", [400, 450, 100], [450], 1000),
    ("pending", [400, 450, 100], [449], 999),
    ("restore", [], [450, 450, 100], 900),
    ("rental", [None, None], [45, 450, 100], None),
    ("sev", [100], [100, 400, 400, 90], None),
    ("sev_part", [450], [450, 450, 100], 900),
    ("sev_full", [450], [450, 450, 100], 1000),
    ("sev_excess", [450], [450, 450, 101], 1001),
    ("weg_part", [450], [450, 450, 100], 900),
    ("weg_full", [450], [450, 450, 100], 1000),
    ("weg_excess", [450], [450, 450, 101], 1001),
    ("reject", [450, 450], [45, 450, 100], None),
    ("equal", [450, 450], [45, 450, 100], None),
    ("partial", [], [450, 400, 100], 950),
    ("partial_excess", [450, 450], [450, 450, 101], 1001),
    ("partial_extra", [450, 450], [101], 1001),
    ("rescaled", [450, 450], [450, 450, 101], 2001),
    ("missing", [], [450, 400, 100], None),
    ("missing_rejected", [], [450, 400, 100], None),
])
async def test_existing_share_review_matches_both_plans(seed_data, client_a_clerk, case, stored, reading, total):
    from sqlalchemy import text

    from app.core.db import get_tenant_session as web_session
    from app.declarations.approval import ApprovalConflict
    from app.repositories.declaration_review_repo import DeclarationReviewRepository
    from app.services.declaration_approval_service import DeclarationApprovalService

    org = seed_data["org_a_id"]
    actor = seed_data["user_a_admin_id"]
    confirmed = case not in {"confirm", "rental", "missing", "missing_rejected"}
    management = "MIET" if case == "rental" else "SEV" if case.startswith("sev") else "WEG"
    async with get_tenant_session(org) as session:
        prop = Property(
            organization_id=org, name="Haus", street="Alt 1", zip_code="40213", city="Düsseldorf",
            management_type=management, mea_denominator=1000 if confirmed else None,
            mea_scale_status="CONFIRMED" if confirmed else "LEGACY_UNCONFIRMED",
        )
        session.add(prop)
        await session.flush()
        units = [
            Unit(organization_id=org, property_id=prop.id, number=str(index), usage_type="WOHNUNG", mea=share)
            for index, share in enumerate(stored, 1)
        ]
        session.add_all(units)

    lease, key, _ = await _seed_pipeline_import(
        seed_data, make_text_pdf("Teilung"), status="NEEDS_REVIEW",
        mode="EXISTING_PROPERTY", target_property_id=prop.id,
    )
    facts = []
    evidence = [{"document_key": key, "pdf_page": 1, "quote": "Teilung"}]

    def add(subject, field, value):
        facts.append(FactPayload(
            subject_key=subject, field=field, raw_value=str(value), confidence=.99,
            normalized_value=TextValue(kind="TEXT", value=value) if isinstance(value, str) else value,
            evidence=evidence,
        ))

    denominator = None if case == "missing" else 1000
    if denominator:
        add("property", "mea_denominator", IntegerValue(kind="INTEGER", value=denominator))
    for index, numerator in enumerate(reading, 1):
        number = "G1" if case == "partial_extra" or (index == 3 and case != "sev") else str(index)
        subject = f"unit:{number}"
        add(subject, "number", number)
        add(subject, "usage_type", "WOHNUNG")
        scale = 10000 if case == "mixed" and number == "G1" else 1000
        add(subject, "mea", MeaFraction(kind="MEA", numerator=numerator, denominator=scale))
    rules = []
    if case == "rental":
        add("property", "street", "Neu 1")
        rules.append(RulePayload(
            subject_key="rule:costs", title="Kosten", topic="costs", summary="Kosten", scope={}, effect={},
            confidence=.99, clarification_needed=False, evidence=evidence,
        ))
    coverage = "PARTIAL" if case.startswith("partial") else "COMPLETE"
    output = ReconciliationOutput(facts=facts, rules=rules, mea_set_status=coverage)
    inventory = DocumentInventoryOutput(documents=[{"document_key": key, "document_type": "DECLARATION", "title": "Teilung"}])
    async with get_tenant_session(org) as session:
        item = await session.get(DeclarationImport, lease.import_id)
        revision = item.draft_revision
        drafts, issues = _candidate_drafts(
            item, inventory, output, validate_reconciliation(output, {key: 1}, declared_mea_denominator=denominator),
            {key: uuid.UUID(key)}, prop, units,
        )
        await DeclarationCandidateRepository(session, org).replace_for_import(item.id, drafts, issues)
        rows = list(await session.scalars(select(DeclarationCandidate).where(DeclarationCandidate.import_id == item.id)))

    base = f"/api/declaration-imports/{lease.import_id}"
    if case in {"amendment", "pending", "partial_excess", "partial_extra"}:
        pending = (await client_a_clerk.get(f"{base}/approval-preview")).json()
        assert pending["pending_candidate_ids"], pending
        if case != "amendment":
            assert f"{total:,} von 1.000".replace(",", ".") in pending["issues"][0]["message"]
        else:
            assert not pending["issues"], pending
    for row in rows:
        decision = {"decision": "ACCEPTED"}
        new = row.candidate_type == "UNIT_CREATE"
        share = row.field_key == "mea" or new
        if ((case in {"rental", "reject"} and share) or (case in {"rental", "missing_rejected"} and row.field_key == "mea_denominator")
                or (new and case in {"sev", "equal"}) or (case in {"restore", "sev_part", "weg_part"} and row.subject_key == "unit:G1")):
            decision = {"decision": "REJECTED", "comment": "Nicht übernehmen"}
        elif case in {"mixed", "rescaled"} and new:
            numerator, scale = (10, 1000) if case == "mixed" else (201, 2000)
            decision = {"decision": "CORRECTED", "corrected_value": {
                **row.proposed_value_json, "mea": {"kind": "MEA", "numerator": numerator, "denominator": scale},
            }}
        elif case == "equal" and row.field_key == "mea" and row.operation == "UPDATE":
            decision = {"decision": "CORRECTED", "corrected_value": row.previous_value_json}
        response = await client_a_clerk.patch(f"{base}/candidates/{row.id}", json={"draft_revision": revision, **decision})
        assert response.status_code == 200, response.text
        revision = response.json()["draft_revision"]

    if case == "rescaled":
        async with get_tenant_session(org) as session:
            current = await session.get(Property, prop.id)
            current.mea_denominator = 2000
            for unit in await session.scalars(select(Unit).where(Unit.property_id == prop.id)):
                unit.mea = 900
    preview = (await client_a_clerk.get(f"{base}/approval-preview")).json()
    assert not preview["pending_candidate_ids"], preview
    expected = not case.startswith("missing") and (total in {None, 1000} or case in {"partial", "sev_part"})
    async with web_session(org) as session:
        await session.execute(text("SELECT set_config('app.current_user_id', :actor, true)"), {"actor": str(actor)})
        repo = DeclarationReviewRepository(session, org)
        item = await repo.lock_import(lease.import_id)
        rows = await repo.list_candidates(item.id)
        evidence = await repo.evidence_for([row.id for row in rows])
        issues = await repo.issues_for_import(item.id)
        approval = DeclarationApprovalService(session, org, actor)
        for lock in (False, True):
            try:
                await approval.load_plan(item, rows, evidence, issues, for_update=lock)
            except ApprovalConflict as exc:
                assert not preview["can_approve"], exc
            else:
                assert preview["can_approve"], preview
    assert preview["can_approve"] == expected, preview
    if not expected:
        message = " ".join(issue["message"] for issue in preview["issues"])
        if case.startswith("missing"):
            assert "MEA-Nenner" in message and "lehnen" in message
            if case == "missing_rejected":
                assert "akzeptieren" in message
        else:
            final_scale = 2000 if case == "rescaled" else 1000
            assert f"{total:,} von {final_scale:,}".replace(",", ".") in message
        if case == "mixed":
            assert "mehrere Nenner" not in message
            assert "Erfasst sind 3 Einheiten mit 910 von 1.000 Miteigentumsanteilen, 90 fehlen." in message
        if case in {"restore", "weg_part"}:
            assert "wieder auf" in message
        if case.endswith("_excess"):
            assert "größer als der erklärte Nenner" in message and "lehnen" in message
        return
    response = await client_a_clerk.post(f"{base}/approve", json={
        "draft_revision": revision, "idempotency_key": "existing-share-review-0001",
    })
    assert response.status_code == 200, response.text
    async with get_tenant_session(org) as session:
        current = await session.get(Property, prop.id)
        shares = list(await session.scalars(select(Unit.mea).where(Unit.property_id == prop.id).order_by(Unit.number)))
        taken = reading[:2] if case == "sev_part" else reading
        assert shares == (stored if total is None else taken + stored[len(taken):])
        if case == "rental":
            assert current.street == "Neu 1" and current.mea_denominator is None
            assert response.json()["summary"]["rules_created"] == 1
