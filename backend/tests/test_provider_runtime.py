"""Offline wire contracts for tenant-selected AI providers."""
from decimal import Decimal
import json
import httpx
import pytest
from pydantic import BaseModel, SecretStr
from app.declarations.provider_runtime import ProviderClient, create_extraction_provider, validate_base_url
from app.services.ai_settings_service import EffectiveAiSettings


async def _stub_provider(name, respond):
    from app.declarations.provider_runtime import _ByteEncoder
    effective = EffectiveAiSettings(
        provider=name, api_key=SecretStr("synthetic-key"), model="unknown-model-1595",
        base_url="http://localhost:11434/v1" if name == "openai_compatible" else None,
    )
    provider = create_extraction_provider(effective)
    await provider._client.close()
    transport = httpx.MockTransport(respond)
    if name == "openai":
        from openai import AsyncOpenAI
        provider._client = AsyncOpenAI(api_key="synthetic-key", max_retries=0,
                                       http_client=httpx.AsyncClient(transport=transport))
        provider._token_encoder = _ByteEncoder()
    else:
        provider._client = ProviderClient(provider=name, api_key="synthetic-key", base_url=effective.base_url,
                                          transport=transport)
    return provider


def _anthropic_answer(answer):
    return httpx.Response(200, json={
        "id": "msg_test", "model": "unknown-model-1595", "stop_reason": "end_turn",
        "content": [{"type": "text", "text": json.dumps(answer)}],
        "usage": {"input_tokens": 100, "output_tokens": 5},
    })


def _model_membership_checks(source):
    """Catch new model allowlists even if the stub model happens to be admitted."""
    import ast

    return sorted(
        ast.unparse(node) for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Compare)
        and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops)
        and "model" in ast.unparse(node.left)
    )


def test_declaration_transports_have_no_new_model_allowlists():
    import inspect
    from app.declarations import openai_provider, pipeline, provider_runtime

    # These lookups choose an image formula, rates or usage defaults. None gates image support.
    assert _model_membership_checks(inspect.getsource(openai_provider)) == [
        "model in MODEL_PRICES",
        "model in _KNOWN_PATCH_BUDGET_MODELS",
        "model not in MODEL_PRICES",
        "model not in self._rates",
    ]
    for module in (pipeline, provider_runtime):
        assert not _model_membership_checks(inspect.getsource(module))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["openai", "anthropic", "openai_compatible"])
async def test_every_declaration_pass_reserves_and_sends_for_an_unknown_model(name):
    import inspect
    from app.declarations.provider import (
        DeclarationExtractionProvider, DocumentInput, DocumentReadingProvider, PageImage, PageInput,
    )
    from app.declarations.schemas import CoreExtractionOutput, DocumentInventoryOutput, RuleExtractionOutput
    from tests.test_declaration_openai_provider import _PNG_DATA_URL, _png_buffer, _sdk_response

    documents = [DocumentInput("doc", [PageInput("doc", 1, "Synthetic", 1.0)])]
    pages = [DocumentInput("doc", [PageInput("doc", 1, "Synthetic", 0.1, _PNG_DATA_URL)])]
    inventory = DocumentInventoryOutput(documents=[{"document_key": "doc", "document_type": "DECLARATION",
                                                     "title": "Synthetic"}])
    core, rules = CoreExtractionOutput(units=[], facts=[]), RuleExtractionOutput(rules=[])
    passes = {
        "inventory": (dict(documents=documents), inventory.model_dump(mode="json")),
        "extract_core": (dict(documents=documents), core.model_dump(mode="json")),
        "extract_rules": (dict(documents=documents), rules.model_dump(mode="json")),
        "reconcile": (dict(inventory=inventory, core=core, rules=rules), {"rules": [], "facts": []}),
        "recheck": (dict(documents=pages, issue_codes=["LOW_PAGE_QUALITY"], subject_keys=[]), {}),
        "read_page": (dict(page=PageImage("doc", 1, "image/png", _png_buffer.getvalue())), {"blocks": []}),
    }
    assert passes.keys() == {
        method for protocol in (DeclarationExtractionProvider, DocumentReadingProvider)
        for method, _ in inspect.getmembers(protocol, inspect.iscoroutinefunction)
    }
    sent = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={})
        sent.append(json.loads(request.content))
        if name == "openai":
            return httpx.Response(200, json=_sdk_response(answer, "unknown-model-1595"))
        if name == "anthropic":
            return _anthropic_answer(answer)
        return httpx.Response(200, json={
            "id": "chat_test", "model": "unknown-model-1595",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 5},
        })

    provider = await _stub_provider(name, respond)
    try:
        if name == "anthropic":
            await provider.prepare_extraction()
        for method, (arguments, answer) in passes.items():
            estimate = provider.estimate_reservation(method, **arguments, max_output_tokens=100)
            assert estimate.input_tokens > 0
            if method == "read_page":
                arguments["model"] = "unknown-model-1595"
            before = len(sent)
            result = await getattr(provider, method)(**arguments, max_output_tokens=100)
            assert len(sent) == before + 1 and sent[-1]["model"] == "unknown-model-1595"
            assert result.usage.cost_usd == 0
            if method in {"read_page", "recheck"}:
                assert _PNG_DATA_URL.split(",")[1] in json.dumps(sent[-1])
    finally:
        await provider._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("supported, maximum, remaining, expected", [
    (True, 64000, 100000, 48000), (False, 32000, 100000, 32000),
    (True, 64000, 12000, 12000), (None, None, 100000, 48000),
])
async def test_anthropic_model_description_caps_the_ledger_and_sets_effort(supported, maximum, remaining, expected):
    from app.declarations.pipeline import DeclarationPipeline, _Ledger
    from app.core.config import settings
    from app.declarations.schemas import RuleExtractionOutput
    from app.declarations.provider import DocumentInput, PageInput

    sent = []

    def respond(request):
        if request.method == "GET":
            assert request.url.path == "/v1/models/unknown-model-1595"
            sent.append("GET")
            if supported is None:
                return httpx.Response(503)
            return httpx.Response(200, json={"max_tokens": maximum,
                "capabilities": {"effort": {"low": {"supported": supported}}}})
        sent.append(json.loads(request.content))
        return _anthropic_answer({"rules": []})

    provider = await _stub_provider("anthropic", respond)
    pipeline = DeclarationPipeline(provider)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 2500000, remaining, Decimal("3"), settings)
    documents = [DocumentInput("doc", [PageInput("doc", 1, "Synthetic", 1.0)])]
    try:
        await pipeline._prepare_extraction(ledger)
        for limit in (expected, min(expected, remaining - 5)):
            reservation = pipeline._reservation_for_request("", ledger, method="extract_rules", documents=documents)
            assert reservation.output_tokens == limit
            await pipeline._call("extract_rules", documents, ledger, RuleExtractionOutput)
            assert sent[-1]["max_tokens"] == limit
            assert sent[-1]["output_config"].get("effort") == ("low" if supported else None)
            assert ledger.pass_entries[-1].reasoning_effort == ("low" if supported else "default")
        assert sent.count("GET") == 1
    finally:
        await provider._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("error_types", [
    ["invalid_request_error"], ["invalid_request_error", "invalid_request_error"], ["other_error"],
])
async def test_anthropic_schema_fallback_is_bounded_and_only_for_the_refused_pass(error_types):
    from app.declarations.pipeline import DeclarationPipeline, _Ledger
    from app.core.config import settings
    from app.declarations.schemas import RuleExtractionOutput
    from app.declarations.provider import DocumentInput, PageInput, ProviderFailure

    sent = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={})
        sent.append(json.loads(request.content))
        if len(sent) <= len(error_types):
            return httpx.Response(400, json={"error": {"type": error_types[len(sent) - 1], "message": "synthetic"}})
        return _anthropic_answer({"units": [], "facts": []} if len(sent) == 4 else {"rules": []})

    provider = await _stub_provider("anthropic", respond)
    pipeline = DeclarationPipeline(provider)
    ledger = _Ledger(0, 0, Decimal("0"), 0, 2500000, 500000, Decimal("3"), settings)
    documents = [DocumentInput("doc", [PageInput("doc", 1, "Synthetic", 1.0)])]
    try:
        await pipeline._prepare_extraction(ledger)
        if len(error_types) == 1 and error_types[0] == "invalid_request_error":
            for _ in range(2):
                result = await pipeline._call("extract_rules", documents, ledger, RuleExtractionOutput)
                assert result.rules == []
            assert len(sent) == 3
            assert (ledger.input_tokens, ledger.output_tokens, ledger.attempts) == (200, 10, 2)
            assert all("format" not in body.get("output_config", {}) for body in sent[1:])
            assert "JSON Schema" in sent[1]["system"][-1]["text"]
            await provider.extract_core(documents, max_output_tokens=100)
            assert "format" in sent[-1]["output_config"]
        else:
            with pytest.raises(ProviderFailure) as failure:
                await pipeline._call("extract_rules", documents, ledger, RuleExtractionOutput)
            assert failure.value.code == "OPENAI_REQUEST_FAILED" and not failure.value.retryable
            assert len(sent) == len(error_types)
            assert (ledger.input_tokens, ledger.output_tokens, ledger.cost_usd) == (0, 0, 0)
        assert "format" in sent[0]["output_config"]
    finally:
        await provider._client.close()

@pytest.mark.asyncio
async def test_anthropic_fallback_still_validates_locally_and_meters_only_answers():
    from app.declarations.provider import DocumentInput, PageInput, ProviderFailure

    sent = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={})
        sent.append(json.loads(request.content))
        if len(sent) == 1:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error"}})
        return _anthropic_answer({"wrong": "schema"})

    provider = await _stub_provider("anthropic", respond)
    try:
        await provider.prepare_extraction()
        documents = [DocumentInput("doc", [PageInput("doc", 1, "Synthetic", 1.0)])]
        estimate = provider.estimate_reservation("extract_rules", documents=documents, max_output_tokens=100)
        with pytest.raises(ProviderFailure) as failure:
            await provider.extract_rules(documents, max_output_tokens=100)
        assert failure.value.code == "PROVIDER_SCHEMA_FAILURE"
        assert failure.value.usage.output_tokens == 10
        assert len(sent) == 3 and all("format" not in body.get("output_config", {}) for body in sent[1:])
        assert all(tokens >= len(json.dumps(body, ensure_ascii=False).encode())
                   for tokens, body in zip(estimate.attempt_input_tokens, sent[1:], strict=True))
    finally:
        await provider._client.close()


@pytest.mark.asyncio
async def test_anthropic_without_declaration_extraction_does_not_retry_a_schema_rejection():
    from openai import APIStatusError

    sent = []

    def respond(request):
        sent.append(request)
        return httpx.Response(400, json={"error": {"type": "invalid_request_error"}})

    client = ProviderClient(provider="anthropic", api_key="synthetic-key", transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(APIStatusError):
            await client.parse(model="synthetic", input=[], text_format=Output, max_output_tokens=10, timeout=5)
        assert len(sent) == 1
    finally:
        await client.close()


class Output(BaseModel):
    answer: str

@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai_compatible", "anthropic"])
async def test_selected_provider_receives_only_its_wire_contract_and_normalizes_usage(provider):
    seen = []
    def handle(request):
        import json
        body = json.loads(request.content)
        seen.append((request, body))
        if provider == "anthropic":
            assert request.url.path == "/v1/messages"
            assert request.headers["x-api-key"] == "synthetic-key"
            assert body["output_config"]["format"]["type"] == "json_schema"
            return httpx.Response(200, json={"id":"msg_test", "model":"local-model", "stop_reason":"end_turn", "content":[{"type":"text", "text":'{"answer":"ok"}'}], "usage":{"input_tokens":10,"output_tokens":4,"cache_read_input_tokens":2,"cache_creation_input_tokens":3}})
        assert request.url.path == "/v1/chat/completions"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert "store" not in body and "reasoning" not in body
        return httpx.Response(200, json={"id":"chat_test", "model":"local-model", "choices":[{"finish_reason":"stop","message":{"content":'{"answer":"ok"}'}}], "usage":{"prompt_tokens":15,"completion_tokens":4}})
    client = ProviderClient(provider=provider, api_key="synthetic-key", base_url="https://example.com/v1", transport=httpx.MockTransport(handle))
    try:
        result = await client.responses.parse(model="local-model", input=[{"role":"developer","content":[{"type":"input_text","text":"instructions"}]},{"role":"user","content":[{"type":"input_text","text":"synthetic"}]}], text_format=Output, max_output_tokens=100, timeout=5)
        assert result.output_parsed.answer == "ok"
        assert result.usage.input_tokens == 15
        assert len(seen) == 1
    finally:
        await client.close()

@pytest.mark.parametrize("url", ["http://169.254.169.254/v1", "https://user:pass@example.com/v1", "https://example.com/v1?key=secret", "ftp://example.com/v1"])
def test_endpoint_validation_rejects_metadata_credentials_and_ambiguous_urls(url):
    with pytest.raises(ValueError):
        validate_base_url(url, hosted=False)

def test_local_endpoint_is_explicit_and_hosted_requires_https():
    assert validate_base_url("http://127.0.0.1:11434/v1", hosted=False) == "http://127.0.0.1:11434/v1"
    with pytest.raises(ValueError):
        validate_base_url("http://127.0.0.1:11434/v1", hosted=True)

@pytest.mark.asyncio
async def test_custom_model_named_like_openai_is_unpriced_and_uses_no_openai_model_options():
    effective = EffectiveAiSettings(provider="openai_compatible", api_key=SecretStr("synthetic-key"), model="gpt-5.6-luna", base_url="http://127.0.0.1:11434/v1")
    provider = create_extraction_provider(effective)
    assert provider._rates[effective.model].input_usd_per_million == Decimal("0")
    assert provider._reasoning_effort(effective.model) is None
    assert provider._uses_explicit_cache(effective.model) is False
    await provider._client.close()


@pytest.mark.asyncio
async def test_refused_or_incomplete_or_invalid_schema_preserves_billed_usage():
    for reason, content in [("refusal", ""), ("max_tokens", "{truncated"), ("end_turn", '{"wrong":"schema"}')]:
        def handle(request):
            return httpx.Response(200, json={"id":"msg_test","model":"claude-haiku-4-5","stop_reason":reason,"content":[{"type":"text","text":content}],"usage":{"input_tokens":12,"output_tokens":3}})
        client = ProviderClient(provider="anthropic", api_key="synthetic-key", transport=httpx.MockTransport(handle))
        try:
            result = await client.responses.parse(model="claude-haiku-4-5", input=[],text_format=Output,max_output_tokens=100,timeout=5)
            assert result.output_parsed is None
            assert result.usage.input_tokens == 12
            assert result.usage.output_tokens == 3
            assert (result.refusal is not None) == (reason == "refusal")
        finally:
            await client.close()

@pytest.mark.asyncio
async def test_redirect_is_rejected_without_forwarding_key_and_model_discovery_paginates():
    from openai import APIStatusError
    seen = []
    def redirect(request):
        seen.append(request)
        return httpx.Response(307, headers={"location":"https://other.example/models"})
    client = ProviderClient(provider="anthropic", api_key="synthetic-key", transport=httpx.MockTransport(redirect))
    try:
        with pytest.raises(APIStatusError):
            await client.list_models()
        assert len(seen) == 1
    finally:
        await client.close()
    def models(request):
        if "after_id" not in request.url.params:
            return httpx.Response(200,json={"data":[{"id":"model-one"}],"has_more":True,"last_id":"model-one"})
        assert request.url.params["after_id"] == "model-one"
        return httpx.Response(200,json={"data":[{"id":"model-two"}],"has_more":False})
    client = ProviderClient(provider="anthropic",api_key="synthetic-key",transport=httpx.MockTransport(models))
    try:
        assert await client.list_models() == ["model-one","model-two"]
    finally:
        await client.close()

@pytest.mark.asyncio
async def test_hosted_connection_is_pinned_after_public_address_validation(monkeypatch):
    import socket
    from app.core.config import settings
    monkeypatch.setattr(settings,"deployment_mode","hosted")
    monkeypatch.setattr(socket,"getaddrinfo",lambda *a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,"",("93.184.216.34",443))])
    seen=[]
    client = ProviderClient(provider="openai_compatible",api_key="synthetic-key",base_url="https://example.com/v1",transport=httpx.MockTransport(lambda request:(seen.append(request) or httpx.Response(200,json={"data":[]}))))
    client._injected_transport=False
    try:
        assert await client.list_models() == []
        assert seen[0].url.host == "93.184.216.34"
        assert seen[0].headers["host"] == "example.com"
        assert seen[0].extensions["sni_hostname"] == "example.com"
        monkeypatch.setattr(socket,"getaddrinfo",lambda *a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,"",("127.0.0.1",443))])
        from openai import APIConnectionError
        with pytest.raises(APIConnectionError):
            await client.list_models()
        assert len(seen) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_compatible_inventory_reservation_schema_and_metadata_match_actual_wire():
    import json
    from app.declarations.provider import DocumentInput, PageInput
    from app.declarations.schemas import DocumentInventoryOutput
    from app.declarations.observability import fingerprint_static_contract
    effective = EffectiveAiSettings(provider="openai_compatible",api_key=SecretStr("local"),model="local-model",base_url="http://localhost:11434/v1")
    provider = create_extraction_provider(effective)
    original = provider._client
    await original.close()
    seen=[]
    def respond(request):
        body=json.loads(request.content);seen.append(body)
        output=DocumentInventoryOutput(documents=[{'document_key':'doc','document_type':'DECLARATION','title':'Synthetic'}])
        return httpx.Response(200,json={"id":"chat_local","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":output.model_dump_json()}}],"usage":{"prompt_tokens":100,"completion_tokens":30}})
    provider._client=ProviderClient(provider="openai_compatible",api_key="local",base_url=effective.base_url,transport=httpx.MockTransport(respond))
    documents=[DocumentInput("doc",[PageInput("doc",1,"Synthetic text",1.0)])]
    try:
        estimate=provider.estimate_reservation("inventory",documents=documents,max_output_tokens=100)
        result=await provider.inventory(documents,max_output_tokens=100)
        assert result.output.documents[0].document_key == "doc"
        assert estimate.input_tokens >= len(json.dumps(seen[0],ensure_ascii=False).encode())
        assert result.metadata.harness_version == "10"
        from app.declarations.prompts import INVENTORY_PROMPT
        from app.declarations.provider_runtime import _schema_instruction, _wire_schema
        # The fingerprint hashes the static contract: the schema without the keys that this request allows (issue #876).
        static_schema=_wire_schema(DocumentInventoryOutput)
        assert seen[0]["response_format"]["json_schema"]["schema"]!=static_schema
        expected=fingerprint_static_contract(developer_prompt=INVENTORY_PROMPT+"\n\n"+_schema_instruction(static_schema),schema=static_schema,harness="declaration-openai_compatible-v10|structured-output|schema-in-system|core-contract-reminder|subject-key-syntax|utf8-byte-reservation|no-tools|bounded-schema-repair|fixed-pass-manager|inventory-document-key-enum")
        assert result.metadata.schema_sha256 == expected.schema_sha256
        assert result.metadata.harness_sha256 == expected.harness_sha256
        assert len(seen)==1
    finally:
        await provider._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["openai_compatible"])
async def test_a_model_the_native_provider_does_not_know_gets_no_reasoning_effort_and_no_second_request_on_the_other_transports(name):
    """The low effort for unknown models and its one fallback belong to the native OpenAI transport only."""
    import json
    from app.declarations.provider import DocumentInput, PageInput, ProviderFailure
    effective = EffectiveAiSettings(provider=name, api_key=SecretStr("synthetic-key"), model="gpt-6.2-sol",
                                    base_url="http://localhost:11434/v1" if name == "openai_compatible" else None)
    provider = create_extraction_provider(effective)
    await provider._client.close()
    seen = []
    def respond(request):
        seen.append(json.loads(request.content))
        return httpx.Response(400, json={"error": {"message": "synthetic", "type": "invalid_request_error", "param": "reasoning.effort", "code": "unsupported_parameter"}})
    def keys(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from keys(child)
        elif isinstance(value, list):
            for child in value:
                yield from keys(child)
    provider._client = ProviderClient(provider=name, api_key="synthetic-key", base_url=effective.base_url, transport=httpx.MockTransport(respond))
    try:
        assert provider._reasoning_effort("gpt-6.2-sol") is None
        with pytest.raises(ProviderFailure) as caught:
            await provider.inventory([DocumentInput("doc", [PageInput("doc", 1, "Synthetic text", 1.0)])], max_output_tokens=100)
        assert len(seen) == 1, "a rejection that names the reasoning parameter is final here"
        assert not any("reasoning" in key for key in keys(seen[0]))
        assert caught.value.code == "OPENAI_REQUEST_FAILED" and caught.value.metadata.reasoning_effort == "default"
    finally:
        await provider._client.close()


@pytest.mark.asyncio
async def test_string_shaped_404_is_permanent_sanitized_and_never_retried():
    from openai import APIStatusError
    seen=[]
    def respond(request):
        seen.append(request)
        return httpx.Response(404,json={"error":"private provider response and synthetic-secret"})
    client=ProviderClient(provider="openai_compatible",api_key="synthetic-secret",base_url="http://localhost:11434/v1",transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(APIStatusError) as caught:
            await client.responses.parse(model="local-model",input=[],text_format=Output,max_output_tokens=10,timeout=5)
        assert caught.value.status_code == 404
        assert caught.value.body is None
        assert "synthetic-secret" not in str(caught.value)
        assert "private provider response" not in str(caught.value)
        from app.declarations.openai_provider import OpenAiDeclarationProvider
        assert not OpenAiDeclarationProvider._is_retryable_exception(caught.value)
        assert len(seen)==1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_compatible_client_includes_exact_schema_in_system_instructions_and_preserves_safe_validation_diagnostics():
    import json
    seen=[]
    def respond(request):
        body=json.loads(request.content);seen.append(body)
        return httpx.Response(200,json={"id":"chat_test","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":'{"private-secret-field":"private-secret-value"}'}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
    client=ProviderClient(provider="openai_compatible",api_key="local",base_url="http://localhost:11434/v1",transport=httpx.MockTransport(respond))
    try:
        result=await client.responses.parse(model="local-model",input=[{"role":"user","content":[{"type":"input_text","text":"A harmless request"}]}],text_format=Output,max_output_tokens=100,timeout=5)
        schema=seen[0]["response_format"]["json_schema"]["schema"]
        system=[message for message in seen[0]["messages"] if message["role"]=="system"]
        assert system and any(json.dumps(schema,ensure_ascii=False,sort_keys=True,separators=(",",":")) in block["text"] for message in system for block in message["content"])
        assert result.output_parsed is None
        assert result.usage.input_tokens==10
        assert result._schema_diagnostic
        assert "private-secret-value" not in repr(result._schema_diagnostic)
        assert len(seen)==1
    finally:await client.close()


@pytest.mark.asyncio
async def test_compatible_schema_failure_logs_only_allowlisted_paths_and_keeps_usage(caplog):
    import logging
    from app.declarations.provider import DocumentInput, PageInput, ProviderFailure
    effective=EffectiveAiSettings(provider="openai_compatible",api_key=SecretStr("local"),model="local-model",base_url="http://localhost:11434/v1")
    provider=create_extraction_provider(effective)
    await provider._client.close()
    seen=[]
    def respond(request):
        seen.append(request)
        return httpx.Response(200,json={"id":"chat_test","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":'{"private-secret-field":"private-secret-value"}'}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
    provider._client=ProviderClient(provider="openai_compatible",api_key="local",base_url=effective.base_url,transport=httpx.MockTransport(respond))
    try:
        with caplog.at_level(logging.WARNING), pytest.raises(ProviderFailure) as caught:
            await provider.inventory([DocumentInput("doc",[PageInput("doc",1,"Synthetic text",1.0)])],max_output_tokens=100)
        assert caught.value.code=="PROVIDER_SCHEMA_FAILURE"
        assert caught.value.usage.input_tokens==20
        assert caught.value.usage.output_tokens==10
        assert len(seen)==2
        assert "DECLARATION_SCHEMA_VALIDATION" in caplog.text
        assert '"stage":"provider"' in caplog.text and '"stage":"schema_repair"' in caplog.text
        assert "private-secret-field" not in caplog.text
        assert "private-secret-value" not in caplog.text
    finally:await provider._client.close()


@pytest.mark.asyncio
async def test_knowledge_reservation_uses_the_actual_strict_wire_schema(monkeypatch):
    import json
    from app.declarations.provider_runtime import create_knowledge_provider
    from app.declarations.knowledge_provider import KnowledgeProviderRequest
    effective=EffectiveAiSettings(provider="openai_compatible",api_key=SecretStr("local"),model="local-model",qa_enabled=True,base_url="http://localhost:11434/v1")
    provider=create_knowledge_provider(effective)
    await provider._client.close()
    envelopes=[]
    original=ProviderClient.envelope
    def record(*args,**kwargs):
        body=original(*args,**kwargs);envelopes.append(body);return body
    monkeypatch.setattr(ProviderClient,"envelope",staticmethod(record))
    wire=[]
    def respond(request):
        wire.append(request)
        return httpx.Response(200,json={"id":"chat_test","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":'{"status":"NOT_DOCUMENTED","answer":"Nicht dokumentiert.","fact_ids":[],"rule_ids":[],"source_ids":[]}'}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
    provider._client=ProviderClient(provider="openai_compatible",api_key="local",base_url=effective.base_url,transport=httpx.MockTransport(respond))
    request=KnowledgeProviderRequest(normalized_question="Welche Angabe ist dokumentiert?",hits=[],allowed_fact_ids=[],allowed_rule_ids=[],allowed_source_ids=[],schema_version="knowledge-answer-v1",prompt_version="knowledge-qa-v2")
    try:
        estimate=provider.estimate_reservation(request,max_output_tokens=100)
        result=await provider.answer(request,max_output_tokens=100)
        actual=json.loads(wire[0].content)
        assert envelopes[0]["response_format"]==actual["response_format"]
        assert estimate.input_tokens>=len(wire[0].content)
        assert set(actual["response_format"]["json_schema"]["schema"]["required"])=={"status","answer","fact_ids","rule_ids","source_ids"}
        assert result.output.status=="NOT_DOCUMENTED"
    finally:await provider._client.close()


@pytest.mark.asyncio
async def test_compatible_core_wire_clarifies_existing_pairs_and_tagged_object_examples():
    import json
    from pydantic import TypeAdapter
    from app.declarations.provider import DocumentInput, PageInput
    from app.declarations.schemas import MODEL_CORE_FIELDS, NormalizedValue
    effective=EffectiveAiSettings(provider="openai_compatible",api_key=SecretStr("local"),model="local-model",base_url="http://localhost:11434/v1")
    provider=create_extraction_provider(effective);await provider._client.close()
    seen=[]
    def respond(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200,json={"id":"chat_test","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":'{"units":[],"facts":[],"additional_facts":[]}'}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
    provider._client=ProviderClient(provider="openai_compatible",api_key="local",base_url=effective.base_url,transport=httpx.MockTransport(respond))
    try:
        documents=[DocumentInput("doc",[PageInput("doc",1,"Synthetic unrelated document",1.0)])]
        estimate=provider.estimate_reservation("extract_core",documents=documents,max_output_tokens=100)
        await provider.extract_core(documents,max_output_tokens=100)
        instruction=seen[0]["messages"][0]["content"][-1]["text"]
        assert "normalized_value must be a JSON object" in instruction
        assert "never a scalar, list or null" in instruction
        for prefix,fields in MODEL_CORE_FIELDS.items():
            assert f"{prefix}: {', '.join(sorted(fields))}" in instruction
        assert "subject_key is a technical identifier" in instruction
        assert "A bare allowed prefix remains valid" in instruction
        subject_examples=json.loads(instruction.split("Valid subject_key syntax examples (not source identifiers):\n",1)[1].split("\n",1)[0])
        assert {example.split(":",1)[0] for example in subject_examples}==set(MODEL_CORE_FIELDS)
        assert all(":" in example and example.split(":",1)[1] for example in subject_examples)
        from app.declarations.schemas import FactPayload
        for example in subject_examples:
            prefix=example.split(":",1)[0]
            field="number" if prefix=="unit" else sorted(MODEL_CORE_FIELDS[prefix])[0]
            FactPayload.model_validate({"subject_key":example,"field":field,"raw_value":"Unrelated example","normalized_value":{"kind":"TEXT","value":"Unrelated example"},"confidence":.9,"evidence":[{"document_key":"example-document","pdf_page":1,"quote":"Unrelated example"}]})
        examples_json=instruction.split("Structural examples (not source facts):\n",1)[1].split("\n",1)[0]
        examples=json.loads(examples_json)
        assert {TypeAdapter(NormalizedValue).validate_python(item).kind for item in examples}=={"TEXT","INTEGER","DECIMAL"}
        assert estimate.input_tokens>=len(json.dumps(seen[0],ensure_ascii=False).encode())
        assert '450' not in examples_json and '1000' not in examples_json
    finally:await provider._client.close()


@pytest.mark.asyncio
async def test_scalar_normalized_value_logs_model_attributes_type_without_private_values_or_paths(caplog):
    import json,logging
    from app.declarations.provider import DocumentInput, PageInput, ProviderFailure
    effective=EffectiveAiSettings(provider="openai_compatible",api_key=SecretStr("local"),model="local-model",base_url="http://localhost:11434/v1")
    provider=create_extraction_provider(effective);await provider._client.close()
    base={"subject_key":"property:example","field":"name","raw_value":"Synthetic","normalized_value":"private-secret-value","confidence":.9,"evidence":[{"document_key":"doc","pdf_page":1,"quote":"Synthetic"}],"issues":[]}
    second={**base,"normalized_value":{"kind":"TEXT","value":"Example","private-secret-field":"private-secret-value"}}
    def respond(request):
        return httpx.Response(200,json={"id":"chat_test","model":"local-model","choices":[{"finish_reason":"stop","message":{"content":json.dumps({"units":[],"facts":[base,second],"additional_facts":[]})}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
    provider._client=ProviderClient(provider="openai_compatible",api_key="local",base_url=effective.base_url,transport=httpx.MockTransport(respond))
    try:
        with caplog.at_level(logging.WARNING),pytest.raises(ProviderFailure) as caught:
            await provider.extract_core([DocumentInput("doc",[PageInput("doc",1,"Synthetic",1.0)])],max_output_tokens=100)
        assert caught.value.code=="PROVIDER_SCHEMA_FAILURE"
        assert '"code":"model_attributes_type","location":["facts",0,"normalized_value"]' in caplog.text
        assert '"location_truncated":true' in caplog.text
        assert "private-secret-value" not in caplog.text and "private-secret-field" not in caplog.text
        assert caught.value.usage.input_tokens==20 and caught.value.usage.output_tokens==10
    finally:await provider._client.close()



def test_existing_fact_validator_accepts_bare_prefix_but_rejects_unknown_prefix():
    from pydantic import ValidationError
    from app.declarations.schemas import FactPayload
    fact={"subject_key":"unit","field":"number","raw_value":"Unrelated example","normalized_value":{"kind":"TEXT","value":"Unrelated example"},"confidence":.9,"evidence":[{"document_key":"example-document","pdf_page":1,"quote":"Unrelated example"}]}
    assert FactPayload.model_validate(fact).subject_key=="unit"
    with pytest.raises(ValidationError) as caught:
        FactPayload.model_validate({**fact,"subject_key":"unrecognized-example:identifier"})
    assert caught.value.errors(include_input=False)[0]["type"]=="fact_core_field_unsupported"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,expected", [("openai", None), ("openai_compatible", 180), ("anthropic", None)])
async def test_endpoint_timeout_defaults_and_explicit_override(name, expected):
    from app.core.config import settings
    from app.declarations.provider_runtime import create_knowledge_provider
    base = dict(provider=name, api_key=SecretStr("synthetic-key"), model="gpt-5.6-luna" if name == "openai" else "local-model", qa_enabled=True,
                base_url="http://localhost:11434/v1" if name == "openai_compatible" else None)
    for override in (None, 240):
        effective = EffectiveAiSettings(**base, request_timeout_seconds=override)
        extraction = create_extraction_provider(effective)
        knowledge = create_knowledge_provider(effective)
        try:
            assert extraction._timeout_seconds == (override or expected or settings.declaration_provider_timeout_seconds)
            assert knowledge._timeout_seconds == (override or expected or settings.declaration_qa_timeout_seconds)
            assert extraction._harness_version == ("10" if name == "openai_compatible" else settings.declaration_harness_version)
        finally:
            await extraction._client.close()
            await knowledge._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,expected", [("openai", "4"), ("openai_compatible", "10")])
async def test_persisted_run_header_uses_selected_provider_harness(monkeypatch, name, expected):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from uuid import uuid4
    from app.core.config import Settings
    from app.declarations.pipeline import DeclarationPipeline
    import app.declarations.pipeline as module
    import app.services.ai_settings_service as settings_service
    effective = EffectiveAiSettings(provider=name,api_key=SecretStr("synthetic-key"),model="gpt-5.6-luna" if name=='openai' else 'local-model',base_url='http://localhost:11434/v1' if name=='openai_compatible' else None)
    provider = create_extraction_provider(effective,configured_settings=Settings(declaration_harness_version='4'))
    session = SimpleNamespace(add=Mock(),flush=AsyncMock())
    @asynccontextmanager
    async def tenant_session(org):
        yield session
    monkeypatch.setattr(module,'DeclarationImportRepository',lambda *args:SimpleNamespace(lock_current_lease=AsyncMock(return_value=SimpleNamespace(max_cost_usd=Decimal('1')))))
    monkeypatch.setattr(settings_service,'require_organization_ai_budget',AsyncMock())
    pipeline = DeclarationPipeline(provider,configured=Settings(declaration_harness_version='4'),tenant_session_factory=tenant_session)
    try:
        await pipeline._start_run(SimpleNamespace(organization_id=uuid4(),import_id=uuid4()))
        assert session.add.call_args.args[0].harness_version == expected == provider._harness_version
    finally:
        await provider._client.close()
