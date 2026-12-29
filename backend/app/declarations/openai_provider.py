"""Bounded OpenAI Responses adapter for declaration extraction.

This module intentionally contains no logging of request/response data.  The
pipeline receives only typed output and sanitized aggregate usage.
"""

from __future__ import annotations

import base64
from hashlib import sha256
import io
import json
import math
import re
import struct
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from json import JSONDecodeError
from typing import Any, Callable, TypeVar

import httpx
import httpx2
import tiktoken
from openai import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    ContentFilterFinishReasonError,
    LengthFinishReasonError,
    RateLimitError,
    omit,
)
from openai.lib._parsing._responses import parse_response
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.ai_models import MODEL_PRICES
from app.declarations.prompts import (
    CORE_EXTRACTION_PROMPT,
    INVENTORY_PROMPT,
    INVOICE_EXTRACTION_PROMPT,
    INVOICE_PROMPT_VERSION,
    PAGE_READING_PROMPT,
    READING_PROMPT_VERSION,
    RECHECK_PROMPT,
    RECONCILIATION_PROMPT,
    RULE_EXTRACTION_PROMPT,
)
from app.declarations.provider import (
    DocumentInput,
    INVOICE_PASS_ID,
    InvoiceCategory,
    PageInput,
    PROVIDER_CONNECTION_ERROR,
    PROVIDER_IMAGE_INPUT_UNSUPPORTED,
    PROVIDER_INCOMPLETE,
    PROVIDER_REFUSAL,
    PROVIDER_SCHEMA_FAILURE,
    PROVIDER_TIMEOUT,
    READING_IMAGE_MEDIA_TYPE,
    READING_PASS_ID,
    PageImage,
    ProviderCallResult,
    ProviderFailure,
    ProviderReservationEstimate,
    ProviderUsage,
)
from app.declarations.observability import (
    ProviderPassMetadata,
    StaticContractFingerprints,
    fingerprint_static_contract,
    log_schema_validation_diagnostic,
)
from app.declarations.schemas import (
    INVOICE_SCHEMA_VERSION,
    READING_SCHEMA_VERSION,
    CoreExtractionOutput,
    DocumentInventoryOutput,
    InvoiceExtractionOutput,
    PageReadingOutput,
    PageTranscript,
    ReconciliationAnswer,
    RuleExtractionOutput,
    StrictModel,
    TargetedRecheckOutput,
    inventory_output_type,
    static_output_type,
)


T = TypeVar("T", bound=StrictModel)
_MILLION = Decimal("1000000")
_LUNA_SHORT_CONTEXT_MAX_INPUT_TOKENS = 272_000
# The documented 2,500-patch cap times the 1.2 multiplier is 3,000.
# OpenAI notes that final billing may differ by one token due to rounding, so
# reserve the upper boundary instead of the nominal estimate.
_VERIFIED_HIGH_IMAGE_INPUT_TOKENS = 3_001
# Image input reservation for the reading stage, from the pixel dimensions of the page image (never from its
# base64 length). Documented formulas, verified 2026-11-20:
# * OpenAI, https://developers.openai.com/api/docs/guides/images-vision ("Calculating costs"): the two
#   models above reserve the verified high-detail cap; every other OpenAI model reserves the larger of the
#   documented families' worst cases: tile-based (fit 2048 x 2048, shortest side at most 768, 512 px tiles,
#   at most 2,833 + 5,667 per tile, the gpt-4o-mini row) and patch-based (ceil(w/32) x ceil(h/32) patches, the
#   30,000 patch hard cap, the largest listed multiplier 2.46).
# * Anthropic, https://platform.claude.com/docs/en/build-with-claude/vision ("Resolution and token cost"):
#   ceil(w/28) x ceil(h/28) visual tokens, at most 4,784 per image (the high-resolution tier's cap).
# * Compatible endpoints publish no formula: one token per 14 x 14 pixel patch, the finest patch of the common
#   vision encoders, which no model spends more tokens than; at the 4 million pixel bound of the render step
#   that is 20,409 tokens.
_OPENAI_TILE_BASE_TOKENS, _OPENAI_TILE_TOKENS, _OPENAI_MAX_PATCHES, _OPENAI_MAX_PATCH_MULTIPLIER = 2_833, 5_667, 30_000, Decimal("2.46")
_ANTHROPIC_MAX_IMAGE_TOKENS = 4_784
_COMPATIBLE_IMAGE_PATCH_PIXELS = 14
_KNOWN_PATCH_BUDGET_MODELS = frozenset({"gpt-5.4-mini", "gpt-5.6-luna"})


def reserved_image_tokens(provider: str, model: str, width: int, height: int) -> int:
    """Conservative input tokens of one image of ``width`` x ``height`` pixels at high detail."""
    if provider == "anthropic":
        return min(-(-width // 28) * -(-height // 28), _ANTHROPIC_MAX_IMAGE_TOKENS)
    if provider == "openai":
        if model in _KNOWN_PATCH_BUDGET_MODELS:
            return _VERIFIED_HIGH_IMAGE_INPUT_TOKENS
        scale = min(1.0, 2048 / max(width, height))
        fitted_width, fitted_height = width * scale, height * scale
        shortest = min(fitted_width, fitted_height)
        if shortest > 768:
            fitted_width, fitted_height = fitted_width * 768 / shortest, fitted_height * 768 / shortest
        tiles = math.ceil(fitted_width / 512) * math.ceil(fitted_height / 512)
        tile_bound = _OPENAI_TILE_BASE_TOKENS + _OPENAI_TILE_TOKENS * tiles
        patches = min(_OPENAI_MAX_PATCHES, -(-width // 32) * -(-height // 32))
        return max(tile_bound, math.ceil(patches * _OPENAI_MAX_PATCH_MULTIPLIER))
    return -(-width // _COMPATIBLE_IMAGE_PATCH_PIXELS) * -(-height // _COMPATIBLE_IMAGE_PATCH_PIXELS)


def png_dimensions(data_url: str) -> tuple[int, int]:
    """Width and height from the header of a PNG data URL: 24 bytes are read, the image is not decoded."""
    try:
        header = base64.b64decode(data_url.split(",", 1)[1][:32])
        if header[:8] != _PNG_SIGNATURE or header[12:16] != b"IHDR":
            raise ValueError("not a PNG header")
        width, height = struct.unpack(">II", header[16:24])
    except Exception:
        raise ProviderFailure(
            "OPENAI_IMAGE_INPUT_INVALID", False, "Image input must be a valid PNG data URL."
        ) from None
    return width, height
_PNG_DATA_URL = re.compile(r"^data:image/png;base64,([A-Za-z0-9+/]*={0,2})$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_STATIC_HARNESS = (
    "declaration-responses-v8|structured-output-kind-anyof|store=false|"
    "no-previous-response-id|fixed-pass-manager|usage-before-output-parse|"
    "reasoning-effort-low-for-unknown-models|reasoning-rejection-one-fallback|"
    "inventory-document-key-enum"
)
_SAFE_RESPONSE_IDENTIFIER = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_OPENAI_API_BASE_URL = "https://api.openai.com/v1"
# A reading request differs from every extraction request only by its image block. The provider says that its
# model cannot take the image by the status 415, or, for a 400 or 422, by the structured identifiers of its error
# object: the ``param`` (the field of the request at fault) naming the image part, or one of the codes OpenAI gives
# a rejected image. Message text never decides; any other rejection keeps the code of a rejected request.
_IMAGE_PARAMETER = re.compile(r"(?:^|[.\[\]])(?:image|image_url|input_image)(?:$|[.\[\]])")
_IMAGE_REJECTION_CODES = frozenset({"invalid_image", "invalid_image_format", "invalid_image_url", "image_parse_error"})


def _rejects_the_image_input(error: Exception) -> bool:
    status = getattr(error, "status_code", None)
    if isinstance(status, bool) or not isinstance(status, int):
        return False
    if status == 415:
        return True
    if status not in {400, 422}:
        return False
    param, code = getattr(error, "param", None), getattr(error, "code", None)
    return (isinstance(param, str) and _IMAGE_PARAMETER.search(param) is not None) or (
        isinstance(code, str) and code in _IMAGE_REJECTION_CODES)


# The reasoning effort of a request. The two models whose effort is known keep it; every other model gets the low one,
# because a model that reasons spends its reasoning tokens on the same output allowance as its answer and the name of
# a model does not say how many it will use (a fixed effort, not a setting: owner decision of issue #846).
_KNOWN_MODEL_REASONING_EFFORTS = {"gpt-5.6-luna": "medium", "gpt-5.4-mini": "none"}
_UNKNOWN_MODEL_REASONING_EFFORT = "low"
# A model that does not take that parameter or value says so with a 400 whose structured error object names the request
# field at fault (``param``) and that it is unsupported, unknown or invalid (``code``). The request is then sent once more
# without the parameter. Message text never decides; any other rejection, of any other field, keeps its handling.
_REASONING_PARAMETERS = frozenset({"reasoning", "reasoning.effort"})
_REASONING_REJECTION_CODES = frozenset({"unsupported_parameter", "unsupported_value", "invalid_value", "unknown_parameter"})


def _default_reasoning_effort(model: str) -> str:
    return _KNOWN_MODEL_REASONING_EFFORTS.get(model, _UNKNOWN_MODEL_REASONING_EFFORT)


def _rejects_the_reasoning_effort(error: Exception) -> bool:
    if not isinstance(error, BadRequestError):
        return False
    param, code = error.param, error.code
    return isinstance(param, str) and param in _REASONING_PARAMETERS and isinstance(code, str) and code in _REASONING_REJECTION_CODES

# Only these disjoint tagged unions have an equivalent anyOf wire form.
_WIRE_KIND_UNIONS = {
    ('ExtractedFact', 'normalized_value'): frozenset({'TEXT', 'DECIMAL', 'INTEGER', 'BOOLEAN', 'DATE', 'FRACTION', 'PERCENTAGE'}),
    ('FactPayload', 'normalized_value'): frozenset({'TEXT', 'DECIMAL', 'INTEGER', 'BOOLEAN', 'DATE', 'MEA', 'FRACTION', 'PERCENTAGE'}),
    ('AllocationPart', 'share'): frozenset({'FRACTION', 'PERCENTAGE', 'DECIMAL', 'TEXT'}),
}


def _convert_wire_kind_unions(schema: dict[str, Any]) -> dict[str, Any]:
    definitions = schema.get('$defs', {})
    for (definition, field), expected_kinds in _WIRE_KIND_UNIONS.items():
        if definition not in definitions:
            continue
        union = definitions[definition]['properties'][field]
        discriminator = union['discriminator']
        if discriminator['propertyName'] != 'kind' or set(discriminator['mapping']) != expected_kinds:
            raise ValueError('unsupported tagged union')
        references = set()
        for branch in union['oneOf']:
            reference = branch['$ref']
            if set(branch) != {'$ref'} or not reference.startswith('#/$defs/'):
                raise ValueError('unsupported tagged branch')
            value = definitions[reference.removeprefix('#/$defs/')]
            kind = value['properties']['kind']['const']
            if value['type'] != 'object' or 'kind' not in value['required'] or discriminator['mapping'].get(kind) != reference:
                raise ValueError('tagged branch must require a distinct kind')
            references.add(reference)
        if len(union['oneOf']) != len(expected_kinds) or len(references) != len(expected_kinds) or references != set(discriminator['mapping'].values()):
            raise ValueError('tagged branches must be disjoint')
        union['anyOf'] = union.pop('oneOf')
        del union['discriminator']

    def reject_unknown_union(value):
        if isinstance(value, dict):
            if 'oneOf' in value or 'discriminator' in value:
                raise ValueError('unsupported wire union')
            for child in value.values():
                reject_unknown_union(child)
        elif isinstance(value, list):
            for child in value:
                reject_unknown_union(child)

    reject_unknown_union(schema)
    return schema


def _sdk_output_type(output_type: type[T]) -> type[T]:
    # The inventory types go to the SDK as they are, the request's own restricted one included: they are not cached
    # here, because there is one per set of keys (``inventory_output_type`` caches them).
    if issubclass(output_type, DocumentInventoryOutput):
        return output_type
    return _wire_output_type(output_type)


@lru_cache(maxsize=8)
def _wire_output_type(output_type: type[T]) -> type[T]:
    class WireOutput(output_type):
        @classmethod
        def model_json_schema(cls, **kwargs):
            from openai.lib._pydantic import to_strict_json_schema

            # Strict transformation makes defaulted kind fields required before
            # proving disjointness. Validation still uses the inherited model.
            return _convert_wire_kind_unions(to_strict_json_schema(output_type))

    WireOutput.__name__ = output_type.__name__
    return WireOutput


def _safe_response_identifier(value: object) -> str | None:
    if isinstance(value, str) and _SAFE_RESPONSE_IDENTIFIER.fullmatch(value):
        return value
    return None


def _log_schema_exception(
    error: Exception, output_type: type[StrictModel], pass_id: str, stage: str,
) -> None:
    try:
        exception_class = (
            "ValidationError" if isinstance(error, ValidationError)
            else "JSONDecodeError" if isinstance(error, JSONDecodeError)
            else "APIResponseValidationError" if isinstance(error, APIResponseValidationError)
            else "UNKNOWN_SCHEMA_EXCEPTION"
        )
        errors = (
            error.errors(include_url=False, include_context=False, include_input=False)
            if isinstance(error, ValidationError) else []
        )
        log_schema_validation_diagnostic(
            exception_class=exception_class, errors=errors,
            schema=output_type.model_json_schema(), pass_id=pass_id, stage=stage,
        )
    except Exception:
        # Diagnostic failures must never replace the provider failure
        # or expose the original exception through fallback logging.
        pass


def _metadata_tuple(
    *values: ProviderPassMetadata | None,
) -> tuple[ProviderPassMetadata, ...]:
    return tuple(value for value in values if isinstance(value, ProviderPassMetadata))


def _response_has_refusal(response: object) -> bool:
    """Inspect only typed item discriminators, never refusal text or payloads."""
    output = response.get("output") if isinstance(response, Mapping) else getattr(response, "output", None)
    if not isinstance(output, Sequence) or isinstance(output, (str, bytes, bytearray)):
        return False
    for item in output:
        content = item.get("content") if isinstance(item, Mapping) else getattr(item, "content", None)
        if not isinstance(content, Sequence) or isinstance(content, (str, bytes, bytearray)):
            continue
        for block in content:
            block_type = block.get("type") if isinstance(block, Mapping) else getattr(block, "type", None)
            if block_type == "refusal":
                return True
    return False


class RequestNotSent(APIConnectionError):
    """A transport's statement that the request never left the host: its name did not resolve, the endpoint guard
    refused the address, or the connection could not be made. Nothing of the request was written."""


# The OpenAI SDK reports a failed connection as ``APIConnectionError`` raised from the HTTP library's own error (which
# is httpx2, not the httpx of ``ProviderClient``). That library raises ``ConnectError`` only while the connection is
# being set up (name resolution, TCP connect, TLS handshake), before the first byte of the request is written; its
# timeouts, resets, write and protocol errors all belong to a request that may have been sent. This holds for a client
# that does not retry (``max_retries=0`` here): a retry could fail to connect after an earlier attempt was written.
_CONNECTION_PHASE_ERRORS = (httpx.ConnectError, httpx2.ConnectError)


def _request_never_left(error: Exception) -> bool:
    """Whether a failed request provably never left the host; a failure that names no phase is unknown, so False."""
    return isinstance(error, RequestNotSent) or (
        isinstance(error, APIConnectionError) and isinstance(error.__cause__, _CONNECTION_PHASE_ERRORS)
    )


@dataclass(frozen=True)
class _Rates:
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal
    cached_input_usd_per_million: Decimal
    cache_write_multiplier: Decimal | None


class _SchemaFailure(Exception):
    def __init__(
        self,
        usage: ProviderUsage | None = None,
        metadata: ProviderPassMetadata | None = None,
    ) -> None:
        self.usage = usage
        self.metadata = metadata
        self.usage_complete = usage is not None


@dataclass(frozen=True)
class _AttemptSuccess:
    output: StrictModel
    usage: ProviderUsage
    metadata: ProviderPassMetadata


class OpenAiDeclarationProvider:
    _price_provider = "openai"
    """Uses Structured Outputs while failing closed on metering uncertainty."""

    def __init__(
        self,
        *,
        client: Any | None = None,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
        primary_model: str | None = None,
        escalation_model: str | None = None,
        timeout_seconds: int | None = None,
        max_cost_usd: Decimal | None = None,
        max_input_tokens: int | None = None,
        max_output_tokens_per_call: int | None = None,
        max_recheck_pages: int | None = None,
        token_encoder: Any | None = None,
        configured_settings: Settings | None = None,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        configured = configured_settings or settings
        self._primary_model = primary_model or "gpt-5.6-luna"
        self._escalation_model = escalation_model or self._primary_model
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else configured.declaration_provider_timeout_seconds
        )
        self._max_cost_usd = (
            max_cost_usd
            if max_cost_usd is not None
            else configured.declaration_max_cost_usd
        )
        self._max_input_tokens = (
            max_input_tokens
            if max_input_tokens is not None
            else configured.declaration_max_input_tokens
        )
        self._max_output_tokens_per_call = (
            max_output_tokens_per_call
            if max_output_tokens_per_call is not None
            else configured.declaration_provider_max_output_tokens_per_call
        )
        self._max_recheck_pages = (
            max_recheck_pages
            if max_recheck_pages is not None
            else configured.declaration_max_recheck_pages
        )
        self._max_image_encoded_bytes = configured.declaration_ocr_max_temp_bytes * 2
        self._max_image_decoded_bytes = configured.declaration_ocr_max_temp_bytes
        self._max_image_pixels = configured.declaration_ocr_max_pixels_per_page
        # Tests inject a local encoder so mocked SDK verification never needs a
        # tokenizer download. Production uses the official tokenizer package.
        self._token_encoder = token_encoder
        self._monotonic_clock = monotonic_clock
        self._primary_reasoning_effort = reasoning_effort or _default_reasoning_effort(self._primary_model)
        self._escalation_reasoning_effort = (self._primary_reasoning_effort if self._escalation_model == self._primary_model else _default_reasoning_effort(self._escalation_model))
        self._prompt_version = configured.declaration_prompt_version
        self._schema_version = configured.declaration_schema_version
        self._harness_version = configured.declaration_harness_version
        self._rates = self._configured_rates(configured)
        self._validate_configured_rates()
        if client is not None:
            self._client = client
        else:
            self._client = (
                AsyncOpenAI(api_key=api_key, base_url=_OPENAI_API_BASE_URL, max_retries=0)
                if api_key
                else None
            )

    def _configured_rates(self, configured: Settings) -> dict[str, _Rates]:
        return {model: _Rates(price.input, price.output, price.cached, price.cache_write_multiplier)
                if (price := MODEL_PRICES.get(model)) else _Rates(Decimal('0'), Decimal('0'), Decimal('0'), None)
                for model in {self._primary_model, self._escalation_model}}

    def _validate_configured_rates(self) -> None:
        for model, rates in self._rates.items():
            if model not in MODEL_PRICES:
                continue
            if (
                not rates.input_usd_per_million.is_finite()
                or rates.input_usd_per_million <= 0
                or not rates.output_usd_per_million.is_finite()
                or rates.output_usd_per_million <= 0
                or not rates.cached_input_usd_per_million.is_finite()
                or rates.cached_input_usd_per_million <= 0
                or (
                    rates.cache_write_multiplier is not None
                    and rates.cache_write_multiplier != Decimal("1.25")
                )
            ):
                raise ProviderFailure(
                    "MODEL_RATE_INVALID",
                    False,
                    "The configured model rate must be positive and finite.",
                )

    async def inventory(
        self, documents: Sequence[DocumentInput], *, max_output_tokens: int
    ) -> ProviderCallResult[DocumentInventoryOutput]:
        result = await self._run_documents(
            pass_id="inventory",
            model=self._primary_model,
            prompt=INVENTORY_PROMPT,
            documents=documents,
            output_type=self._inventory_output_type(documents),
            max_output_tokens=max_output_tokens,
            include_images=False,
        )
        # The request's own type parsed the answer; every later step works with the one inventory type.
        if type(result.output) is not DocumentInventoryOutput:
            result = replace(result, output=DocumentInventoryOutput.model_validate(result.output.model_dump()))
        return result

    @staticmethod
    def _inventory_output_type(documents: Sequence[DocumentInput]) -> type[DocumentInventoryOutput]:
        """What one inventory request may be answered with: entries only for the documents whose pages it carries."""
        return inventory_output_type(
            page.document_key for page in OpenAiDeclarationProvider._sorted_pages(documents)
        )

    async def extract_core(
        self, documents: Sequence[DocumentInput], *, max_output_tokens: int
    ) -> ProviderCallResult[CoreExtractionOutput]:
        return await self._run_documents(
            pass_id="extract_core",
            model=self._primary_model,
            prompt=CORE_EXTRACTION_PROMPT,
            documents=documents,
            output_type=CoreExtractionOutput,
            max_output_tokens=max_output_tokens,
            include_images=False,
        )

    async def extract_rules(
        self, documents: Sequence[DocumentInput], *, max_output_tokens: int
    ) -> ProviderCallResult[RuleExtractionOutput]:
        return await self._run_documents(
            pass_id="extract_rules",
            model=self._primary_model,
            prompt=RULE_EXTRACTION_PROMPT,
            documents=documents,
            output_type=RuleExtractionOutput,
            max_output_tokens=max_output_tokens,
            include_images=False,
        )

    async def reconcile(
        self,
        inventory: DocumentInventoryOutput,
        core: CoreExtractionOutput,
        rules: RuleExtractionOutput,
        *,
        max_output_tokens: int,
    ) -> ProviderCallResult[ReconciliationAnswer]:
        payload = json.dumps(
            {
                "inventory": inventory.model_dump(mode="json"),
                "core": core.reconciliation_payload(),
                "rules": rules.model_dump(mode="json"),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return await self._run(
            pass_id="reconcile",
            model=self._primary_model,
            prompt=RECONCILIATION_PROMPT,
            content_blocks=[{"type": "input_text", "text": payload}],
            output_type=ReconciliationAnswer,
            max_output_tokens=max_output_tokens,
        )

    async def recheck(
        self,
        documents: Sequence[DocumentInput],
        issue_codes: Sequence[str],
        subject_keys: Sequence[str],
        *,
        max_output_tokens: int,
    ) -> ProviderCallResult[TargetedRecheckOutput]:
        if self._max_recheck_pages <= 0:
            raise ProviderFailure(
                "OPENAI_RECHECK_PAGE_LIMIT_INVALID",
                False,
                "Recheck page limit must be positive.",
            )
        pages = self._validated_recheck_pages(documents)
        content_blocks: list[dict[str, str]] = [
            {
                "type": "input_text",
                "text": json.dumps(
                    {
                        "issue_codes": sorted(set(issue_codes)),
                        "subject_keys": sorted(set(subject_keys)),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            }
        ]
        content_blocks.extend(self._page_content_blocks(pages, include_images=True))
        return await self._run(
            pass_id="recheck",
            model=self._escalation_model,
            prompt=RECHECK_PROMPT,
            content_blocks=content_blocks,
            output_type=TargetedRecheckOutput,
            max_output_tokens=max_output_tokens,
        )

    async def read_page(
        self, page: PageImage, *, model: str, max_output_tokens: int
    ) -> ProviderCallResult[PageTranscript]:
        """Reading stage: one rendered page per request, copied into a typed transcript.

        One page, because a stack of dense pages can transcribe to more than the per-call output ceiling
        (``declaration_provider_max_output_tokens_per_call``), a malformed page costs one page and not a
        batch, and a failed page can be read again alone. The page identity comes from the caller, never from
        the model. ``model`` must be the model this provider is configured for: no other model is asked.
        """
        result = await self._run(
            pass_id=READING_PASS_ID,
            model=model,
            prompt=PAGE_READING_PROMPT,
            content_blocks=self._reading_content_blocks(page),
            output_type=PageReadingOutput,
            max_output_tokens=max_output_tokens,
        )
        transcript = PageTranscript(
            document_key=page.document_key, pdf_page=page.pdf_page, blocks=result.output.blocks
        )
        return replace(result, output=transcript)

    async def extract_invoice(
        self,
        documents: Sequence[DocumentInput],
        *,
        categories: Sequence[InvoiceCategory],
        model: str,
        max_output_tokens: int,
    ) -> ProviderCallResult[InvoiceExtractionOutput]:
        """Invoice extraction stage: the text of the invoice's pages in, its typed fields out.

        ``model`` must be the model this provider is configured for: no other model is asked. The pages carry text
        only; an invoice's page image is read by the reading stage, never sent here.
        """
        self._reject_unexpected_images(documents)
        result = await self._run(
            pass_id=INVOICE_PASS_ID,
            model=model,
            prompt=INVOICE_EXTRACTION_PROMPT,
            content_blocks=self._invoice_content_blocks(documents, categories),
            output_type=InvoiceExtractionOutput,
            max_output_tokens=max_output_tokens,
        )
        return replace(result, output=InvoiceExtractionOutput.model_validate(result.output.model_dump()))

    @classmethod
    def _invoice_content_blocks(
        cls, documents: Sequence[DocumentInput], categories: Sequence[InvoiceCategory]
    ) -> list[dict[str, str]]:
        listing = "\n".join(f"{category.code}: {category.label}" for category in categories)
        return [
            {"type": "input_text", "text": f"allowed_category_codes:\n{listing}"},
            *cls._page_content_blocks(cls._sorted_pages(documents), include_images=False),
        ]

    @staticmethod
    def _reading_content_blocks(page: PageImage) -> list[dict[str, str]]:
        if page.media_type != READING_IMAGE_MEDIA_TYPE:
            raise ProviderFailure(
                "OPENAI_IMAGE_INPUT_INVALID", False, "Image input must be a valid PNG data URL."
            )
        encoded = base64.b64encode(page.data).decode("ascii")
        return [
            {"type": "input_text", "text": f"pdf_page={page.pdf_page}"},
            {"type": "input_image", "image_url": f"data:{READING_IMAGE_MEDIA_TYPE};base64,{encoded}", "detail": "high"},
        ]

    def estimate_reservation(
        self,
        method: str,
        *,
        max_output_tokens: int,
        page: PageImage | None = None,
        documents: Sequence[DocumentInput] = (),
        inventory: DocumentInventoryOutput | None = None,
        core: CoreExtractionOutput | None = None,
        rules: RuleExtractionOutput | None = None,
        issue_codes: Sequence[str] = (),
        subject_keys: Sequence[str] = (),
        categories: Sequence[InvoiceCategory] = (),
    ) -> ProviderReservationEstimate:
        """Return the exact local worst-case input for one logical request.

        The pipeline calls this before its durable reservation.  It is kept in
        this adapter so the user-visible prompt, Structured Outputs schema,
        repair prompt and vision policy cannot drift from live preflight.
        """
        self._validate_output_allowance(max_output_tokens)
        if method == "read_page" and page is not None:
            return self._request_reservation(
                READING_PASS_ID, self._primary_model,
                PAGE_READING_PROMPT,
                self._reading_content_blocks(page),
                PageReadingOutput,
                max_output_tokens,
            )
        if method == "extract_invoice" and documents:
            self._reject_unexpected_images(documents)
            return self._request_reservation(
                INVOICE_PASS_ID, self._primary_model,
                INVOICE_EXTRACTION_PROMPT,
                self._invoice_content_blocks(documents, categories),
                InvoiceExtractionOutput,
                max_output_tokens,
            )
        if method == "inventory":
            self._reject_unexpected_images(documents)
            return self._request_reservation(
                "inventory", self._primary_model,
                INVENTORY_PROMPT,
                self._page_content_blocks(self._sorted_pages(documents), include_images=False),
                self._inventory_output_type(documents),
                max_output_tokens,
            )
        if method == "extract_core":
            self._reject_unexpected_images(documents)
            return self._request_reservation(
                "extract_core", self._primary_model,
                CORE_EXTRACTION_PROMPT,
                self._page_content_blocks(self._sorted_pages(documents), include_images=False),
                CoreExtractionOutput,
                max_output_tokens,
            )
        if method == "extract_rules":
            self._reject_unexpected_images(documents)
            return self._request_reservation(
                "extract_rules", self._primary_model,
                RULE_EXTRACTION_PROMPT,
                self._page_content_blocks(self._sorted_pages(documents), include_images=False),
                RuleExtractionOutput,
                max_output_tokens,
            )
        if method == "reconcile" and inventory is not None and core is not None and rules is not None:
            payload = json.dumps(
                {
                    "inventory": inventory.model_dump(mode="json"),
                    "core": core.reconciliation_payload(),
                    "rules": rules.model_dump(mode="json"),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            return self._request_reservation(
                "reconcile", self._primary_model,
                RECONCILIATION_PROMPT,
                [{"type": "input_text", "text": payload}],
                ReconciliationAnswer,
                max_output_tokens,
            )
        if method == "recheck":
            pages = self._validated_recheck_pages(documents)
            blocks: list[dict[str, str]] = [
                {
                    "type": "input_text",
                    "text": json.dumps(
                        {
                            "issue_codes": sorted(set(issue_codes)),
                            "subject_keys": sorted(set(subject_keys)),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                }
            ]
            blocks.extend(self._page_content_blocks(pages, include_images=True))
            return self._request_reservation(
                "recheck", self._escalation_model,
                RECHECK_PROMPT,
                blocks,
                TargetedRecheckOutput,
                max_output_tokens,
            )
        raise ProviderFailure(
            "OPENAI_RESERVATION_ESTIMATE_INVALID",
            False,
            "The provider request cannot be estimated safely.",
        )

    async def _run_documents(
        self,
        *,
        pass_id: str,
        model: str,
        prompt: str,
        documents: Sequence[DocumentInput],
        output_type: type[T],
        max_output_tokens: int,
        include_images: bool,
    ) -> ProviderCallResult[T]:
        if not include_images:
            self._reject_unexpected_images(documents)
        return await self._run(
            pass_id=pass_id,
            model=model,
            prompt=prompt,
            content_blocks=self._page_content_blocks(
                self._sorted_pages(documents), include_images=include_images
            ),
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )

    @staticmethod
    def _sorted_pages(documents: Sequence[DocumentInput]):
        return sorted(
            (page for document in documents for page in document.pages),
            key=lambda page: (page.document_key, page.pdf_page),
        )

    @staticmethod
    def _reject_unexpected_images(documents: Sequence[DocumentInput]) -> None:
        if any(page.image_data_url is not None for page in OpenAiDeclarationProvider._sorted_pages(documents)):
            raise ProviderFailure(
                "OPENAI_UNEXPECTED_IMAGE_INPUT",
                False,
                "Regular declaration passes must not include image input.",
            )

    def _validated_recheck_pages(
        self, documents: Sequence[DocumentInput]
    ) -> list[PageInput]:
        if self._max_recheck_pages <= 0:
            raise ProviderFailure(
                "OPENAI_RECHECK_PAGE_LIMIT_INVALID",
                False,
                "Recheck page limit must be positive.",
            )
        pages = self._sorted_pages(documents)
        grouped: dict[tuple[str, int], list[PageInput]] = {}
        for page in pages:
            grouped.setdefault((page.document_key, page.pdf_page), []).append(page)
        if not pages or len(grouped) > self._max_recheck_pages:
            raise ProviderFailure(
                "OPENAI_RECHECK_PAGE_LIMIT_EXCEEDED",
                False,
                "Recheck pages exceed the configured limit.",
            )
        if any(
            len([page for page in segments if page.image_data_url is not None]) != 1
            or not self._is_valid_png_data_url(
                next(page.image_data_url for page in segments if page.image_data_url is not None)
            )
            for segments in grouped.values()
        ):
            raise ProviderFailure(
                "OPENAI_RECHECK_IMAGE_REQUIRED",
                False,
                "Every selected recheck page requires a valid PNG image.",
            )
        return pages

    def _is_valid_png_data_url(self, value: object) -> bool:
        if not isinstance(value, str):
            return False
        match = _PNG_DATA_URL.fullmatch(value)
        if match is None:
            return False
        encoded = match.group(1)
        if not encoded or len(encoded) > self._max_image_encoded_bytes:
            return False
        # Base64 expands by at most 4/3. Reject before decoding rather than
        # letting an attacker force an unbounded temporary allocation.
        decoded_upper_bound = (len(encoded) // 4) * 3 + 3
        if decoded_upper_bound > self._max_image_decoded_bytes:
            return False
        try:
            decoded = base64.b64decode(encoded, validate=True)
            if len(decoded) > self._max_image_decoded_bytes:
                return False
            from PIL import Image

            with Image.open(io.BytesIO(decoded)) as image:
                if (
                    image.format != "PNG"
                    or image.width < 1
                    or image.height < 1
                    or image.width * image.height > self._max_image_pixels
                ):
                    return False
                image.verify()
        except Exception:
            # This predicate is the final image-input boundary. Pillow can
            # raise dedicated validation exceptions (including
            # DecompressionBombError) that do not inherit from OSError; every
            # such failure must become a stable invalid-image result.
            return False
        return decoded.startswith(_PNG_SIGNATURE) and decoded.endswith(b"IEND\xaeB`\x82")

    @staticmethod
    def _page_content_blocks(pages, *, include_images: bool) -> list[dict[str, str]]:
        blocks: list[dict[str, str]] = []
        for page in pages:
            blocks.append(
                {
                    "type": "input_text",
                    "text": (
                        f"document_key={page.document_key}; pdf_page={page.pdf_page}\n"
                        f"{page.text}"
                    ),
                }
            )
            if include_images and page.image_data_url is not None:
                blocks.append(
                    {
                        "type": "input_image",
                        "image_url": page.image_data_url,
                        "detail": "high",
                    }
                )
        return blocks

    async def _run(
        self,
        *,
        pass_id: str,
        model: str,
        prompt: str,
        content_blocks: list[dict[str, str]],
        output_type: type[T],
        max_output_tokens: int,
    ) -> ProviderCallResult[T]:
        self._validate_output_allowance(max_output_tokens)
        self._require_model_rate(model)
        self._require_client()
        self._validate_input_image_blocks(content_blocks)
        primary_input = self._request_input(prompt, content_blocks, model=model)
        repair_prompt = (
            f"{prompt}\n\nSchema-only repair: return a fresh response "
            "matching the supplied schema."
        )
        repair_input = self._request_input(repair_prompt, content_blocks, model=model)
        reservation = self._request_reservation(
            pass_id, model, prompt, content_blocks, output_type, max_output_tokens
        )
        self._validate_reservation_budget(model, reservation, max_output_tokens)
        try:
            first = await self._attempt(
                pass_id=pass_id,
                model=model,
                input_payload=primary_input,
                developer_prompt=prompt,
                output_type=output_type,
                max_output_tokens=max_output_tokens,
                attempt_no=1,
                stage="provider",
            )
            try:
                self._ensure_actual_usage_within_budget(first.usage)
            except ProviderFailure as error:
                error.set_attempt_metadata((first.metadata,))
                error.usage_complete = True
                error.attempt_count = 1
                raise
            return ProviderCallResult(
                output=first.output,
                usage=first.usage,
                metadata=first.metadata,
                attempt_metadata=(first.metadata,),
            )
        except _SchemaFailure as first_failure:
            first_usage = first_failure.usage
            first_metadata = first_failure.metadata
            first_usage_complete = first_failure.usage_complete
            if first_usage is None:
                # The logical call has one aggregate output ceiling.  Without
                # trustworthy first-leg usage, a repair could silently spend a
                # second full output envelope, so fail closed and retain the
                # pipeline's conservative reservation.
                raise ProviderFailure(
                    PROVIDER_SCHEMA_FAILURE,
                    False,
                    "Structured output was invalid.",
                    usage=None,
                    attempt_metadata=_metadata_tuple(first_metadata),
                    usage_complete=False,
                    attempt_count=1,
                ) from None
            if first_usage is not None:
                try:
                    self._ensure_actual_usage_within_budget(first_usage)
                except ProviderFailure as error:
                    error.set_attempt_metadata(_metadata_tuple(first_metadata))
                    error.usage_complete = first_usage_complete
                    error.attempt_count = 1
                    raise
            repair_allowance = max_output_tokens
            if first_usage is not None:
                repair_allowance -= first_usage.output_tokens
            if repair_allowance <= 0:
                raise ProviderFailure(
                    PROVIDER_SCHEMA_FAILURE,
                    False,
                    "Structured output was invalid.",
                    usage=first_usage,
                    attempt_metadata=_metadata_tuple(first_metadata),
                    usage_complete=first_usage_complete,
                    attempt_count=1,
                ) from None

            try:
                second = await self._attempt(
                    pass_id=pass_id,
                    model=model,
                    input_payload=repair_input,
                    developer_prompt=repair_prompt,
                    output_type=output_type,
                    max_output_tokens=repair_allowance,
                    attempt_no=2,
                    stage="schema_repair",
                    # A first leg that sent no effort was rejected for it (or never sent one): the repair does not
                    # send the rejected parameter again, which would cost a further rejected request.
                    reasoning_rejected=first_metadata is not None and first_metadata.reasoning_effort == "default",
                )
            except _SchemaFailure as second_failure:
                aggregate = self._aggregate_usage(
                    first_usage, second_failure.usage, attempt_count=2
                )
                if aggregate is not None:
                    try:
                        self._ensure_actual_usage_within_budget(aggregate)
                    except ProviderFailure as error:
                        error.set_attempt_metadata(
                            _metadata_tuple(first_metadata, second_failure.metadata)
                        )
                        error.usage_complete = (
                            first_usage_complete and second_failure.usage_complete
                        )
                        error.attempt_count = 2
                        raise
                raise ProviderFailure(
                    PROVIDER_SCHEMA_FAILURE,
                    False,
                    "Structured output was invalid.",
                    usage=aggregate,
                    attempt_metadata=_metadata_tuple(first_metadata, second_failure.metadata),
                    usage_complete=first_usage_complete and second_failure.usage_complete,
                    attempt_count=2,
                ) from None
            except ProviderFailure as error:
                # The first leg was answered, so the logical request was sent whatever the second leg did.
                error.not_sent = False
                aggregate = self._aggregate_usage(
                    first_usage, error.usage, attempt_count=2
                )
                if aggregate is not None:
                    try:
                        self._ensure_actual_usage_within_budget(aggregate)
                    except ProviderFailure as budget_error:
                        budget_error.set_attempt_metadata(
                            _metadata_tuple(first_metadata, *error.attempt_metadata)
                        )
                        budget_error.usage_complete = (
                            first_usage_complete and error.usage_complete
                        )
                        budget_error.attempt_count = 2
                        raise
                error.usage = aggregate
                error.set_attempt_metadata(_metadata_tuple(first_metadata, *error.attempt_metadata))
                error.usage_complete = first_usage_complete and error.usage_complete
                error.attempt_count = 2
                raise
            try:
                aggregate = self._checked_aggregate_usage(
                    first_usage, second.usage, attempt_count=2
                )
            except ProviderFailure as error:
                error.set_attempt_metadata(_metadata_tuple(first_metadata, second.metadata))
                error.usage_complete = first_usage_complete
                error.attempt_count = 2
                raise
            return ProviderCallResult(
                output=second.output,
                usage=aggregate,
                metadata=second.metadata,
                attempt_metadata=_metadata_tuple(first_metadata, second.metadata),
                usage_complete=first_usage_complete,
            )

    def _validate_output_allowance(self, max_output_tokens: int) -> None:
        if isinstance(max_output_tokens, bool) or max_output_tokens <= 0:
            raise ProviderFailure(
                "OPENAI_OUTPUT_ALLOWANCE_INVALID", False, "Output allowance must be positive."
            )
        if max_output_tokens > self._max_output_tokens_per_call:
            raise ProviderFailure(
                "OPENAI_OUTPUT_ALLOWANCE_EXCEEDED",
                False,
                "Output allowance exceeds the configured per-call limit.",
            )

    def _require_client(self) -> None:
        if self._client is None:
            raise ProviderFailure(
                "OPENAI_API_KEY_MISSING", False, "OpenAI provider credentials are not configured."
            )

    def _require_model_rate(self, model: str) -> None:
        if model not in self._rates:
            raise ProviderFailure(
                "MODEL_RATE_NOT_CONFIGURED", False, "The model rate is not configured."
            )

    def _request_input(
        self,
        prompt: str,
        content_blocks: list[dict[str, str]],
        *,
        model: str,
    ) -> list[dict[str, Any]]:
        developer_block: dict[str, Any] = {"type": "input_text", "text": prompt}
        if self._uses_explicit_cache(model):
            # The SDK has no typed field yet; the compatibility test verifies
            # this raw block survives its request transformation.
            developer_block["prompt_cache_breakpoint"] = {"mode": "explicit"}
        return [
            {"role": "developer", "content": [developer_block]},
            {"role": "user", "content": content_blocks},
        ]

    def _request_reservation(
        self,
        pass_id: str,
        model: str,
        prompt: str,
        content_blocks: list[dict[str, str]],
        output_type: type[StrictModel],
        max_output_tokens: int,
    ) -> ProviderReservationEstimate:
        """Build both possible requests once and estimate their true envelope."""
        primary = self._request_input(prompt, content_blocks, model=model)
        repair = self._request_input(
            f"{prompt}\n\nSchema-only repair: return a fresh response matching the supplied schema.", content_blocks, model=model
        )
        first = self._estimate_input_tokens(
            pass_id, model, prompt, primary, output_type, max_output_tokens
        )
        repair_estimate = self._estimate_input_tokens(
            pass_id,
            model,
            f"{prompt}\n\nSchema-only repair: return a fresh response matching the supplied schema.",
            repair,
            output_type,
            max_output_tokens,
        )
        return ProviderReservationEstimate(
            input_tokens=first + repair_estimate,
            attempt_count=2,
            attempt_input_tokens=(first, repair_estimate),
        )

    def _estimate_input_tokens(
        self,
        pass_id: str,
        model: str,
        developer_prompt: str,
        input_payload: list[dict[str, Any]],
        output_type: type[StrictModel],
        max_output_tokens: int,
    ) -> int:
        rates = self._rates.get(model)
        if rates is None:
            raise ProviderFailure(
                "MODEL_RATE_NOT_CONFIGURED", False, "The model rate is not configured."
            )
        try:
            token_encoder = self._token_encoder or tiktoken.get_encoding("o200k_base")
            encoded = token_encoder.encode(
                json.dumps(
                    self._request_envelope(
                        pass_id=pass_id,
                        model=model,
                        developer_prompt=developer_prompt,
                        input_payload=self._input_for_text_estimation(input_payload),
                        output_type=output_type,
                        max_output_tokens=max_output_tokens,
                    ),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        except Exception as error:
            raise ProviderFailure(
                "OPENAI_INPUT_ESTIMATE_FAILED", False, "Input token estimation failed."
            ) from error
        estimated_input = len(encoded) + (
            self._reserved_reading_image_tokens(model, input_payload)
            if pass_id == READING_PASS_ID
            else self._reserved_image_input_tokens(model, input_payload)
        )
        if model == "gpt-5.6-luna" and estimated_input > _LUNA_SHORT_CONTEXT_MAX_INPUT_TOKENS:
            raise ProviderFailure(
                "OPENAI_LONG_CONTEXT_RATE_UNCONFIGURED",
                False,
                "Long-context Luna pricing is not configured.",
            )
        return estimated_input

    def _request_envelope(
        self,
        *,
        pass_id: str,
        model: str,
        developer_prompt: str,
        input_payload: list[dict[str, Any]],
        output_type: type[StrictModel],
        max_output_tokens: int,
    ) -> dict[str, Any]:
        """The complete, content-free request shape used by live and reserve paths."""
        envelope: dict[str, Any] = {
            "model": model,
            "input": input_payload,
            "text": {"format": self._sdk_text_format(output_type)},
            "store": False,
            "service_tier": "default",
            "max_output_tokens": max_output_tokens,
        }
        effort = self._reasoning_effort(model)
        if effort is not None:
            envelope["reasoning"] = {"effort": effort}
        if self._uses_explicit_cache(model):
            fingerprints = self._fingerprints(developer_prompt, output_type)
            envelope["prompt_cache_key"] = self._prompt_cache_key(
                model, pass_id, fingerprints
            )
            envelope["prompt_cache_options"] = {"mode": "explicit", "ttl": "30m"}
        return envelope

    def _fingerprints(
        self, developer_prompt: str, output_type: type[StrictModel]
    ) -> StaticContractFingerprints:
        # The static contract: the keys an inventory request allows are request data, like its pages.
        return fingerprint_static_contract(
            developer_prompt=developer_prompt,
            schema=self._sdk_text_format(static_output_type(output_type)),
            harness=_STATIC_HARNESS,
        )

    def _prompt_cache_key(
        self, model: str, pass_id: str, fingerprints: StaticContractFingerprints
    ) -> str:
        material = "|".join(
            (
                model,
                pass_id,
                self._prompt_version,
                fingerprints.prompt_sha256,
                self._schema_version,
                fingerprints.schema_sha256,
                self._harness_version,
                fingerprints.harness_sha256,
            )
        )
        return "decl-" + sha256(material.encode("ascii")).hexdigest()[:59]

    def _uses_explicit_cache(self, model: str) -> bool:
        return model == self._primary_model == "gpt-5.6-luna"

    def _reasoning_effort(self, model: str) -> str | None:
        if model == self._primary_model:
            return self._primary_reasoning_effort
        if model == self._escalation_model:
            return self._escalation_reasoning_effort
        raise ProviderFailure(
            "MODEL_RATE_NOT_CONFIGURED", False, "The model rate is not configured."
        )

    @staticmethod
    def _sdk_text_format(output_type: type[StrictModel]) -> dict[str, Any]:
        """Use the installed SDK's exact Structured Outputs transformation."""
        try:
            from openai.lib._parsing._responses import type_to_text_format_param

            transformed = type_to_text_format_param(_sdk_output_type(output_type))
        except Exception as error:
            raise ProviderFailure(
                "OPENAI_RESERVATION_ESTIMATE_INVALID",
                False,
                "The SDK structured-output format cannot be estimated safely.",
            ) from error
        if (
            not isinstance(transformed, dict)
            or transformed.get("type") != "json_schema"
            or transformed.get("strict") is not True
            or not isinstance(transformed.get("name"), str)
            or not transformed["name"]
            or not isinstance(transformed.get("schema"), dict)
        ):
            raise ProviderFailure(
                "OPENAI_RESERVATION_ESTIMATE_INVALID",
                False,
                "The SDK structured-output format cannot be estimated safely.",
            )
        return transformed

    def _validate_reservation_budget(
        self,
        model: str,
        reservation: ProviderReservationEstimate,
        max_output_tokens: int,
    ) -> None:
        if (
            isinstance(reservation.input_tokens, bool)
            or not isinstance(reservation.input_tokens, int)
            or reservation.input_tokens < 0
            or reservation.attempt_count != 2
        ):
            raise ProviderFailure(
                "OPENAI_RESERVATION_ESTIMATE_INVALID",
                False,
                "The provider request cannot be estimated safely.",
            )
        if reservation.input_tokens > self._max_input_tokens:
            raise ProviderFailure("OPENAI_INPUT_BUDGET_EXCEEDED", False, "Input token budget would be exceeded.")
        rates = self._rates.get(model)
        assert rates is not None
        input_rate = max(
            rates.input_usd_per_million,
            rates.cached_input_usd_per_million,
            (
                rates.input_usd_per_million * rates.cache_write_multiplier
                if rates.cache_write_multiplier is not None
                else rates.input_usd_per_million
            ),
        )
        cost = (
            Decimal(reservation.input_tokens) * input_rate
            + Decimal(max_output_tokens) * rates.output_usd_per_million
        ) / _MILLION
        if cost > self._max_cost_usd:
            raise ProviderFailure("OPENAI_COST_BUDGET_EXCEEDED", False, "Cost budget would be exceeded.")

    @staticmethod
    def _input_for_text_estimation(
        input_payload: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Exclude image base64 from BPE counting; reserve vision tokens instead."""
        normalized = json.loads(json.dumps(input_payload))
        for message in normalized:
            for block in message.get("content", []):
                if block.get("type") == "input_image":
                    block["image_url"] = "<image-data-url-omitted>"
        return normalized

    def _reserved_reading_image_tokens(self, model: str, input_payload: list[dict[str, Any]]) -> int:
        """Reading pages reserve from their pixel dimensions, by the formula of this transport's provider."""
        return sum(
            reserved_image_tokens(self._price_provider, model, *png_dimensions(block["image_url"]))
            for message in input_payload
            for block in message.get("content", [])
            if block.get("type") == "input_image"
        )

    @staticmethod
    def _reserved_image_input_tokens(
        model: str, input_payload: list[dict[str, Any]]
    ) -> int:
        images = [
            block
            for message in input_payload
            for block in message.get("content", [])
            if block.get("type") == "input_image"
        ]
        if not images:
            return 0
        if model not in {"gpt-5.4-mini", "gpt-5.6-luna"} or any(
            image.get("detail") != "high" for image in images
        ):
            raise ProviderFailure(
                "OPENAI_IMAGE_RATE_NOT_CONFIGURED",
                False,
                "Image token reservation is not configured for this model or detail.",
            )
        return len(images) * _VERIFIED_HIGH_IMAGE_INPUT_TOKENS

    async def _attempt(
        self,
        *,
        pass_id: str,
        model: str,
        input_payload: list[dict[str, Any]],
        developer_prompt: str,
        output_type: type[T],
        max_output_tokens: int,
        attempt_no: int,
        stage: str,
        reasoning_rejected: bool = False,
    ) -> _AttemptSuccess:
        started = self._monotonic_clock()
        fingerprints = self._fingerprints(developer_prompt, output_type)
        request_kwargs = self._request_envelope(
            pass_id=pass_id,
            model=model,
            developer_prompt=developer_prompt,
            input_payload=input_payload,
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )
        if reasoning_rejected:
            # An earlier request of this logical call was rejected for this parameter: do not send it again.
            request_kwargs.pop("reasoning", None)
        # The effort that the request being answered carries; the pass ledger states it.
        sent_effort = (request_kwargs.get("reasoning") or {}).get("effort")
        reasoning_dropped = False

        def pass_metadata(**fields: Any) -> ProviderPassMetadata:
            return self._metadata(reasoning_effort=sent_effort, **fields)

        # The native SDK's ``parse`` validates the output text before it returns, so an answer the provider cut off
        # raises there and its status and usage are lost. ``create`` sends the same request and hands the response back
        # as it came; usage, refusal and completion are checked below, and only then is the output parsed strictly.
        native_sdk = isinstance(self._client, AsyncOpenAI)
        try:
            try:
                response = await self._send_request(request_kwargs, output_type, native_sdk)
            except Exception as error:
                if "reasoning" not in request_kwargs or not _rejects_the_reasoning_effort(error):
                    raise
                # The provider rejected exactly the reasoning parameter, and a rejected request is not processed: the
                # same request goes once more without it, inside this attempt (no second reservation, no schema repair,
                # and the retry rules of every other failure are untouched). A failure of this second request is
                # classified as any other.
                del request_kwargs["reasoning"]
                sent_effort, reasoning_dropped = None, True
                response = await self._send_request(request_kwargs, output_type, native_sdk)
        except Exception as error:
            elapsed = self._latency_ms(started)
            if isinstance(error, ContentFilterFinishReasonError):
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=PROVIDER_REFUSAL,
                )
                raise ProviderFailure(
                    PROVIDER_REFUSAL,
                    False,
                    "The provider refused the request.",
                    attempt_metadata=(metadata,),
                ) from None
            if isinstance(error, LengthFinishReasonError):
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=PROVIDER_INCOMPLETE,
                )
                raise ProviderFailure(
                    PROVIDER_INCOMPLETE,
                    True,
                    "The provider response was incomplete.",
                    attempt_metadata=(metadata,),
                ) from None
            if isinstance(error, APITimeoutError):
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=PROVIDER_TIMEOUT,
                )
                raise ProviderFailure(
                    PROVIDER_TIMEOUT,
                    True,
                    "OpenAI request timed out.",
                    attempt_metadata=(metadata,),
                ) from None
            if isinstance(error, APIConnectionError):
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=PROVIDER_CONNECTION_ERROR,
                )
                raise ProviderFailure(
                    PROVIDER_CONNECTION_ERROR,
                    True,
                    "OpenAI connection failed.",
                    attempt_metadata=(metadata,),
                    # The rejected first request reached the provider, so the logical call was sent.
                    not_sent=_request_never_left(error) and not reasoning_dropped,
                ) from None
            if isinstance(error, RateLimitError):
                code = "PROVIDER_RATE_LIMIT"
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=code,
                )
                raise ProviderFailure(code, True, "OpenAI rate limit exceeded.", attempt_metadata=(metadata,)) from None
            status_code = getattr(error, "status_code", None)
            if (
                isinstance(status_code, int)
                and not isinstance(status_code, bool)
                and 500 <= status_code <= 599
            ):
                code = "PROVIDER_SERVER_ERROR"
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=code,
                )
                raise ProviderFailure(code, True, "OpenAI server request failed.", attempt_metadata=(metadata,)) from None
            if self._is_schema_exception(error):
                _log_schema_exception(error, output_type, pass_id, stage)
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=None,
                    latency_ms=elapsed,
                    failure_class=PROVIDER_SCHEMA_FAILURE,
                )
                raise _SchemaFailure(metadata=metadata) from None
            code = "OPENAI_REQUEST_FAILED"
            retryable = self._is_retryable_exception(error)
            message = "OpenAI request failed."
            if pass_id == READING_PASS_ID and _rejects_the_image_input(error):
                code, retryable, message = (
                    PROVIDER_IMAGE_INPUT_UNSUPPORTED, False, "The model cannot take the image input."
                )
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=None,
                latency_ms=elapsed,
                failure_class=code,
            )
            raise ProviderFailure(
                code,
                retryable,
                message,
                attempt_metadata=(metadata,),
            ) from None

        elapsed = self._latency_ms(started)
        returned_model_id = _safe_response_identifier(getattr(response, "model", None))
        request_id = _safe_response_identifier(getattr(response, "_request_id", None))
        try:
            usage = self._validated_usage(
                getattr(response, "usage", None), model, max_output_tokens
            )
        except ProviderFailure as error:
            if error.code == "OPENAI_USAGE_MISSING":
                usage = None
            else:
                metadata = pass_metadata(
                    pass_id=pass_id,
                    attempt_no=attempt_no,
                    stage=stage,
                    model=model,
                    fingerprints=fingerprints,
                    usage=error.usage,
                    latency_ms=elapsed,
                    failure_class=error.code,
                    returned_model_id=returned_model_id,
                    request_id=request_id,
                )
                error.set_attempt_metadata((metadata,))
                error.usage_complete = error.usage is not None
                error.attempt_count = attempt_no
                raise
        if getattr(response, "refusal", None) is not None or _response_has_refusal(response):
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=usage,
                latency_ms=elapsed,
                failure_class=PROVIDER_REFUSAL,
                returned_model_id=returned_model_id,
                request_id=request_id,
            )
            raise ProviderFailure(
                PROVIDER_REFUSAL,
                False,
                "The provider refused the request.",
                usage=usage,
                attempt_metadata=(metadata,),
            )
        if getattr(response, "status", "completed") != "completed":
            # An answer the provider cut off at the output allowance is final: the identical request meets the same
            # allowance again, so a repeat would only be paid again. Every other incomplete answer stays retryable.
            # Decided by the structured reason of the native response, never by message text.
            cut_at_output_limit = (
                getattr(getattr(response, "incomplete_details", None), "reason", None) == "max_output_tokens"
            )
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=usage,
                latency_ms=elapsed,
                failure_class=PROVIDER_INCOMPLETE,
                returned_model_id=returned_model_id,
                request_id=request_id,
            )
            raise ProviderFailure(
                PROVIDER_INCOMPLETE,
                not cut_at_output_limit,
                "The provider response was incomplete.",
                usage=usage,
                attempt_metadata=(metadata,),
            )
        try:
            if native_sdk:
                parsed = parse_response(
                    text_format=_sdk_output_type(output_type), input_tools=omit, response=response
                ).output_parsed
            else:
                parsed = response.output_parsed
        except Exception as error:
            if self._is_schema_exception(error):
                _log_schema_exception(error, output_type, pass_id, stage)
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=usage,
                latency_ms=elapsed,
                failure_class=PROVIDER_SCHEMA_FAILURE,
                returned_model_id=returned_model_id,
                request_id=request_id,
            )
            raise _SchemaFailure(usage, metadata) from None
        if parsed is None or not isinstance(parsed, static_output_type(output_type)):
            diagnostic = getattr(response, "_schema_diagnostic", None)
            if isinstance(diagnostic, tuple) and len(diagnostic) == 2:
                try:
                    log_schema_validation_diagnostic(exception_class=diagnostic[0], errors=diagnostic[1],
                        schema=output_type.model_json_schema(), pass_id=pass_id, stage=stage)
                except Exception:
                    pass
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=usage,
                latency_ms=elapsed,
                failure_class=PROVIDER_SCHEMA_FAILURE,
                returned_model_id=returned_model_id,
                request_id=request_id,
            )
            raise _SchemaFailure(usage, metadata)
        if usage is None:
            metadata = pass_metadata(
                pass_id=pass_id,
                attempt_no=attempt_no,
                stage=stage,
                model=model,
                fingerprints=fingerprints,
                usage=None,
                latency_ms=elapsed,
                failure_class="OPENAI_USAGE_MISSING",
                returned_model_id=returned_model_id,
                request_id=request_id,
            )
            raise ProviderFailure(
                "OPENAI_USAGE_MISSING",
                False,
                "OpenAI response usage is missing.",
                attempt_metadata=(metadata,),
                usage_complete=False,
                attempt_count=attempt_no,
            )
        metadata = pass_metadata(
            pass_id=pass_id,
            attempt_no=attempt_no,
            stage=stage,
            model=model,
            fingerprints=fingerprints,
            usage=usage,
            latency_ms=elapsed,
            failure_class=None,
            returned_model_id=returned_model_id,
            request_id=request_id,
        )
        return _AttemptSuccess(output=parsed, usage=usage, metadata=metadata)

    async def _send_request(
        self, request_kwargs: dict[str, Any], output_type: type[StrictModel], native_sdk: bool
    ) -> Any:
        if native_sdk:
            return await self._client.responses.create(**request_kwargs, timeout=self._timeout_seconds)
        return await self._client.responses.parse(
            model=request_kwargs["model"],
            input=request_kwargs["input"],
            text_format=_sdk_output_type(output_type),
            store=request_kwargs["store"],
            service_tier=request_kwargs["service_tier"],
            timeout=self._timeout_seconds,
            max_output_tokens=request_kwargs["max_output_tokens"],
            **{
                key: value
                for key, value in request_kwargs.items()
                if key in {"prompt_cache_key", "prompt_cache_options", "reasoning"}
            },
        )

    def _latency_ms(self, started: float) -> int:
        return max(0, int((self._monotonic_clock() - started) * 1000))

    def _metadata(
        self,
        *,
        pass_id: str,
        attempt_no: int,
        stage: str,
        model: str,
        fingerprints: StaticContractFingerprints,
        usage: ProviderUsage | None,
        latency_ms: int,
        failure_class: str | None,
        reasoning_effort: str | None,
        returned_model_id: str | None = None,
        request_id: str | None = None,
    ) -> ProviderPassMetadata:
        observed = usage or ProviderUsage(0, 0, Decimal("0"), 1)
        # The reading and invoice stages version their prompts and schemas apart from the declaration passes' settings.
        prompt_version, schema_version = (
            (READING_PROMPT_VERSION, READING_SCHEMA_VERSION)
            if pass_id == READING_PASS_ID
            else (INVOICE_PROMPT_VERSION, INVOICE_SCHEMA_VERSION)
            if pass_id == INVOICE_PASS_ID
            else (self._prompt_version, self._schema_version)
        )
        reason_codes = (
            (failure_class,)
            if failure_class in {
                PROVIDER_REFUSAL,
                PROVIDER_INCOMPLETE,
                PROVIDER_TIMEOUT,
                PROVIDER_SCHEMA_FAILURE,
            }
            else ()
        )
        return ProviderPassMetadata.from_values(
            pass_id=pass_id,
            attempt_no=attempt_no,
            stage=stage,
            configured_model=model,
            returned_model_id=returned_model_id,
            reasoning_effort=reasoning_effort or "default",
            request_id=request_id,
            prompt_version=prompt_version,
            prompt_sha256=fingerprints.prompt_sha256,
            schema_version=schema_version,
            schema_sha256=fingerprints.schema_sha256,
            harness_version=self._harness_version,
            harness_sha256=fingerprints.harness_sha256,
            input_tokens=observed.input_tokens,
            cached_input_tokens=observed.cached_input_tokens,
            cache_write_input_tokens=observed.cache_write_input_tokens,
            output_tokens=observed.output_tokens,
            estimated_cost_usd=observed.cost_usd,
            latency_ms=latency_ms,
            retry_count=attempt_no - 1,
            route_action="HUMAN_REVIEW" if failure_class else "NONE",
            route_reason_codes=reason_codes,
            failure_class=failure_class,
        )

    def _validate_input_image_blocks(self, content_blocks: Sequence[dict[str, object]]) -> None:
        for block in content_blocks:
            if block.get("type") != "input_image":
                continue
            if not self._is_valid_png_data_url(block.get("image_url")):
                raise ProviderFailure(
                    "OPENAI_IMAGE_INPUT_INVALID",
                    False,
                    "Image input must be a valid PNG data URL.",
                )

    def _validated_usage(
        self, raw_usage: object, model: str, max_output_tokens: int
    ) -> ProviderUsage:
        rates = self._rates.get(model)
        if rates is None:
            raise ProviderFailure(
                "MODEL_RATE_NOT_CONFIGURED", False, "The model rate is not configured."
            )
        if raw_usage is None:
            raise ProviderFailure("OPENAI_USAGE_MISSING", False, "OpenAI response usage is missing.")
        input_tokens = getattr(raw_usage, "input_tokens", None)
        output_tokens = getattr(raw_usage, "output_tokens", None)
        input_details = getattr(raw_usage, "input_tokens_details", None)
        cached_input_tokens = getattr(input_details, "cached_tokens", None if model in MODEL_PRICES else 0)
        cache_write_input_tokens = getattr(input_details, "cache_write_tokens", None if self._uses_explicit_cache(model) else 0)
        if (
            isinstance(input_tokens, bool)
            or isinstance(output_tokens, bool)
            or isinstance(cached_input_tokens, bool)
            or isinstance(cache_write_input_tokens, bool)
            or not isinstance(input_tokens, int)
            or not isinstance(output_tokens, int)
            or not isinstance(cached_input_tokens, int)
            or not isinstance(cache_write_input_tokens, int)
            or input_tokens < 0
            or output_tokens < 0
            or cached_input_tokens < 0
            or cache_write_input_tokens < 0
            or cached_input_tokens + cache_write_input_tokens > input_tokens
        ):
            raise ProviderFailure("OPENAI_USAGE_INVALID", False, "OpenAI response usage is invalid.")
        # A model without a price is metered with zero rates (``_configured_rates``): its cost stays unknown, so there is no
        # estimate that cache writes could under-state, and its paid answer is kept as reported. A priced model without a
        # documented cache-write rate would price them at zero and stays refused.
        unpriced = not (rates.input_usd_per_million or rates.output_usd_per_million or rates.cached_input_usd_per_million)
        if cache_write_input_tokens and rates.cache_write_multiplier is None and not unpriced:
            raise ProviderFailure(
                "OPENAI_CACHE_WRITE_UNSUPPORTED",
                False,
                "Explicit cache writes are not supported for this model.",
            )
        if (
            self._price_provider == "openai"
            and model == "gpt-5.6-luna"
            and input_tokens > _LUNA_SHORT_CONTEXT_MAX_INPUT_TOKENS
        ):
            usage = ProviderUsage(
                input_tokens,
                output_tokens,
                self._cost_usd(
                    input_tokens,
                    output_tokens,
                    rates,
                    cached_input_tokens=cached_input_tokens,
                    cache_write_input_tokens=cache_write_input_tokens,
                    input_multiplier=Decimal("2"),
                    output_multiplier=Decimal("1.5"),
                ),
                1,
                cached_input_tokens,
                cache_write_input_tokens,
            )
            raise ProviderFailure(
                "OPENAI_LONG_CONTEXT_RATE_UNCONFIGURED",
                False,
                "Long-context Luna pricing is not configured.",
                usage,
            )
        cost = self._cost_usd(
            input_tokens,
            output_tokens,
            rates,
            cached_input_tokens=cached_input_tokens,
            cache_write_input_tokens=cache_write_input_tokens,
        )
        usage = ProviderUsage(
            input_tokens,
            output_tokens,
            cost,
            1,
            cached_input_tokens,
            cache_write_input_tokens,
        )
        if output_tokens > max_output_tokens:
            raise ProviderFailure(
                "OPENAI_OUTPUT_BUDGET_MISMATCH",
                False,
                "OpenAI response exceeded its output allowance.",
                usage,
            )
        return usage

    @staticmethod
    def _cost_usd(
        input_tokens: int,
        output_tokens: int,
        rates: _Rates,
        *,
        cached_input_tokens: int = 0,
        cache_write_input_tokens: int = 0,
        input_multiplier: Decimal = Decimal("1"),
        output_multiplier: Decimal = Decimal("1"),
    ) -> Decimal:
        return (
            Decimal(input_tokens - cached_input_tokens - cache_write_input_tokens)
            * rates.input_usd_per_million
            * input_multiplier
            + Decimal(cached_input_tokens)
            * rates.cached_input_usd_per_million
            * input_multiplier
            + Decimal(cache_write_input_tokens)
            * rates.input_usd_per_million
            * (rates.cache_write_multiplier or Decimal("0"))
            * input_multiplier
            + Decimal(output_tokens)
            * rates.output_usd_per_million
            * output_multiplier
        ) / _MILLION

    def _ensure_actual_usage_within_budget(self, usage: ProviderUsage) -> None:
        if usage.input_tokens > self._max_input_tokens:
            raise ProviderFailure(
                "OPENAI_INPUT_BUDGET_EXCEEDED",
                False,
                "Input token budget was exceeded.",
                usage,
            )
        if usage.cost_usd > self._max_cost_usd:
            raise ProviderFailure(
                "OPENAI_COST_BUDGET_EXCEEDED",
                False,
                "Cost budget was exceeded.",
                usage,
            )

    def _checked_aggregate_usage(
        self, *usages: ProviderUsage | None, attempt_count: int | None = None
    ) -> ProviderUsage:
        aggregate = self._aggregate_usage(*usages, attempt_count=attempt_count)
        assert aggregate is not None
        self._ensure_actual_usage_within_budget(aggregate)
        return aggregate

    @staticmethod
    def _aggregate_usage(
        *usages: ProviderUsage | None, attempt_count: int | None = None
    ) -> ProviderUsage | None:
        present = [usage for usage in usages if usage is not None]
        if not present:
            return None
        return ProviderUsage(
            input_tokens=sum(usage.input_tokens for usage in present),
            output_tokens=sum(usage.output_tokens for usage in present),
            cost_usd=sum((usage.cost_usd for usage in present), Decimal("0")),
            attempt_count=(
                attempt_count
                if attempt_count is not None
                else sum(usage.attempt_count for usage in present)
            ),
            cached_input_tokens=sum(usage.cached_input_tokens for usage in present),
            cache_write_input_tokens=sum(
                usage.cache_write_input_tokens for usage in present
            ),
        )

    @staticmethod
    def _is_schema_exception(error: Exception) -> bool:
        # The SDK may surface a local Pydantic parse exception rather than a
        # response object. No body is retained or echoed for repair.
        return isinstance(
            error,
            (
                APIResponseValidationError,
                JSONDecodeError,
                ValidationError,
            ),
        )

    @staticmethod
    def _is_retryable_exception(error: Exception) -> bool:
        status = getattr(error, "status_code", None)
        return (
            isinstance(error, (APITimeoutError, APIConnectionError, RateLimitError))
            or (
                isinstance(error, APIStatusError)
                and isinstance(status, int)
                and 500 <= status <= 599
            )
            # Mocks or an SDK compatibility layer may only provide status.
            or (isinstance(status, int) and 500 <= status <= 599)
        )
