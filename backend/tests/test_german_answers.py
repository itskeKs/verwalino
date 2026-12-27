"""The check of every refusal the app answers in a test (`tests/german_answers.py`, #643) finds the English ones only."""
import json

import httpx
import pytest

from tests.german_answers import english_texts, require_german_answers

pytestmark = pytest.mark.no_db

GERMAN = "Einheit nicht gefunden."


@pytest.mark.parametrize("detail,found", [
    ("Record not found", ["Record not found"]),
    (GERMAN, []),
    ("QA_DISABLED", ["QA_DISABLED"]),
    ("Not Found", []),  # kept: the framework's own answer
    ({"code": "ALREADY_APPLIED"}, ["ALREADY_APPLIED"]),
    ({"code": "ALREADY_APPLIED", "message": "Bereits übernommen."}, []),
    ({"code": "ALREADY_APPLIED", "message": "Run is locked"}, ["Run is locked"]),
    ({"code": "BLOCKED", "message": GERMAN, "blockers": [{"code": "X", "message": "Run is locked"}]}, ["Run is locked"]),
    ([{"row": 2, "message": "Run is locked"}, {"row": 3, "message": GERMAN}], ["Run is locked"]),
    ({"errors": ["Run is locked", GERMAN]}, ["Run is locked"]),
    ({"blockers": [{"code": "X", "message": "Run is locked"}]}, ["Run is locked"]),
    ({"message": GERMAN, "rows": [{"row": 2, "problems": [{"message": "Run is locked"}]}]}, ["Run is locked"]),
    ({"code": "financial_inputs_incomplete", "blockers": [{"code": "derived_total_stale"}]}, []),  # kept: the client words it
    ("invalid date format", ["invalid date format"]),  # kept in the source because it is caught: never sent
    ([{"type": "missing", "loc": ["body", "name"], "msg": "Field required", "input": {}}], []),  # a request validation
    ("Für die Kostenposition „Cost of the year“ fehlt ein Betrag.", []),  # the quoted value comes from the data
    ("Payment „Miete für März“ locked", ["Payment „Miete für März“ locked"]),  # and does not make the rest German
    ("Die Anmeldeadresse karl@example.invalid gehört bereits zu einem anderen Konto.", []),  # so does the address
    ("Duplicate address karl@example.test", ["Duplicate address karl@example.test"]),
    (None, []),
])
def test_the_english_texts_of_a_refusal_are_found(detail, found):
    assert english_texts(409, "application/json", json.dumps({"detail": detail}).encode()) == found


@pytest.mark.parametrize("status,content_type,body", [
    (200, "application/json", b'{"detail": "Record not found"}'),
    (404, "text/plain", b"Record not found"),
    (503, "application/json", b'{"status": "unavailable"}'),
    (422, "application/json", b'["Record not found"]'),
    (404, "application/json", b""),
])
def test_an_answer_that_is_no_refusal_text_is_not_judged(status, content_type, body):
    assert english_texts(status, content_type, body) == []


async def test_an_english_answer_fails_the_test_and_reaches_the_test_unchanged():
    body = b'{"detail": "Record not found"}'

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 404, "headers": [(b"content-type", b"application/json"), (b"x-own", b"1")]})
        await send({"type": "http.response.body", "body": body[:9], "more_body": True})
        await send({"type": "http.response.body", "body": body[9:]})

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async with client.stream("GET", "/record") as streamed:
            assert not streamed.is_stream_consumed
            assert b"".join([part async for part in streamed.aiter_raw()]) == body
        with pytest.raises(pytest.fail.Exception, match=r"GET /record answered 404: 'Record not found'"):
            require_german_answers()
        require_german_answers()  # each answer is reported once
        answer = await client.get("/record")
    assert (answer.status_code, answer.content, dict(answer.headers)) == (404, body, {"content-type": "application/json", "x-own": "1"})
    with pytest.raises(pytest.fail.Exception):
        require_german_answers()
