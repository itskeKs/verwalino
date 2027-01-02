"""Every refusal the app answers in a test reads German (#643).

The source scan in ``tests/test_copy_hygiene.py`` reads the refusals as they are written. This plugin reads them as they
are sent: it looks at every 4xx and 5xx JSON body that passes ``httpx.ASGITransport``, which is how the tests call the app,
and judges its texts with the scan's own ``is_german`` and ``KEPT_ENGLISH``. It catches what no scan of the source sees,
such as the text of a library's exception. The response itself stays as it is.

A ``detail``, a ``message`` and ``errors`` are sentences for a person and are judged. Under any other key of the body a text
is judged when it reads as an English sentence; a name, a code or an address is data.

A text of ``KEPT_ENGLISH`` that is only kept because it is never sent (``NEVER_SENT``) fails here when it is sent.

Values from the data are no words and are not read: what stands in quotes, an e-mail address, an identifier, a number and
everything else with a digit in it (``_VALUES``). Nor are read the list of a request validation (the client shows its own
sentence for it) and a body that says JSON and is none. A browser scenario calls the app from another process, so it is not
read here either.

The test whose request got the answer fails at its teardown. That holds for a test that asserts nothing about the text.
An answer to a wider fixture fails the next test, and the message names the one that was running; after the last test it
fails the run.
"""
from __future__ import annotations

import json
import os
import re
import sys

import httpx
import pytest

_english: list[str] = []

# Quoted: „…“ and straight quotes that open and close at the edge of a word, so that an apostrophe opens nothing.
# A digit or an underscore makes a value of the word around it, hyphens included: a number, „3a“, a UUID, a hex string, a code.
# A single „a“ letters a house or a unit; an English sentence without another function word has no German word either.
_VALUES = re.compile(
    r"""„[^“]*“|(?<!\w)'[^'\n]*'(?!\w)|(?<!\w)"[^"\n]*"(?!\w)|\S+@\S+|(?<![\w-])[\w-]*[\d_][\w-]*|\b[aA]\b""")


def refusal_texts(detail) -> list[str]:
    """The texts of a ``detail``: its sentences, and its code when it has no ``message`` of its own."""
    if isinstance(detail, str):
        return [detail]
    if isinstance(detail, list):
        return [text for item in detail for text in refusal_texts(item)]
    if not isinstance(detail, dict) or {"loc", "msg", "type"} <= detail.keys():
        return []
    code = [detail["code"]] if isinstance(detail.get("code"), str) and not isinstance(detail.get("message"), str) else []
    return code + _sentences(detail)


def _sentences(value, spoken: bool = False) -> list[str]:
    """What stands under a ``message`` or ``errors`` key at any depth, and elsewhere what reads as an English sentence."""
    if isinstance(value, str):
        return [value] if spoken or _reads_english(value) else []
    if isinstance(value, list):
        return [text for item in value for text in _sentences(item, spoken)]
    if isinstance(value, dict):
        return [text for key, part in value.items() for text in _sentences(part, key in ("message", "errors"))]
    return []


def _reads_english(value: str) -> bool:
    """A sentence with an English function word outside its values."""
    # Imported here, not at the top: a plugin that loads a test module at start keeps pytest from rewriting its asserts.
    from tests.test_copy_hygiene import ENGLISH_WORDS

    return " " in value and bool(set(re.findall(r"[^\W\d_]+", _without_values(value).lower())) & ENGLISH_WORDS)


def _without_values(text: str) -> str:
    return _VALUES.sub(" ", text)


def english_texts(status: int, content_type: str, body: bytes) -> list[str]:
    """The texts of an answer that are neither German nor kept in English on purpose."""
    media_type = content_type.partition(";")[0].strip()
    if status < 400 or not (media_type == "application/json" or media_type.endswith("+json")):
        return []
    # Imported here, not at the top: a plugin that loads a test module at start keeps pytest from rewriting its asserts.
    from tests.test_copy_hygiene import KEPT_ENGLISH, NEVER_SENT, is_german

    try:
        content = json.loads(body or b"null")
    except ValueError:  # it has no text to judge, and raising here would fail the request of the test that asked
        return []
    if not isinstance(content, dict):
        return []
    texts = refusal_texts(content.get("detail")) + _sentences({key: part for key, part in content.items() if key != "detail"})
    kept = {text for (_, text), reason in KEPT_ENGLISH.items() if reason not in NEVER_SENT}
    return [text for text in texts if text not in kept and not is_german(_without_values(text))]


def pytest_configure(config):
    answer = httpx.ASGITransport.handle_async_request

    async def read_answer(transport, request):
        response = await answer(transport, request)
        if response.status_code >= 400:
            body = b"".join([part async for part in response.stream])  # the transport's stream can be read again
            running = os.environ.get("PYTEST_CURRENT_TEST")
            _english.extend(f"{request.method} {request.url.path} answered {response.status_code}: {text!r}"
                            + (f" (during {running})" if running else "") for text in
                            english_texts(response.status_code, response.headers.get("content-type", ""), body))
        return response

    config._german_answers = pytest.MonkeyPatch()
    config._german_answers.setattr(httpx.ASGITransport, "handle_async_request", read_answer)


def pytest_unconfigure(config):
    if patcher := getattr(config, "_german_answers", None):
        patcher.undo()


def require_german_answers() -> None:
    """Fail with the English answers since the last call."""
    found = sorted(set(_english))
    _english.clear()
    if found:
        pytest.fail("The app answered a refusal in English. Translate it where it is raised:\n" + "\n".join(found), pytrace=False)


def pytest_sessionfinish(session):
    """The teardown of a wider fixture runs after the last test's own check."""
    try:
        require_german_answers()
    except pytest.fail.Exception as failure:
        print(f"\n{failure.msg}", file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def refusals_are_german():
    yield
    require_german_answers()
