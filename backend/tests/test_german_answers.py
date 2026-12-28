"""The check of every refusal the app answers in a test (`tests/german_answers.py`, #643) finds the English ones only."""
import json
from types import SimpleNamespace

import httpx
import pytest

from tests import german_answers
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
    # Under any other key a sentence is judged when it reads as English; a name, a code or an address is data.
    ({"reason": "Run is locked"}, ["Run is locked"]),
    ({"code": "ALREADY_APPLIED", "message": GERMAN, "hint": "Please reload the page"}, ["Please reload the page"]),
    ({"message": GERMAN, "blockers": ["Run is locked"]}, ["Run is locked"]),
    ({"message": GERMAN, "entity": "person_data_domain", "address": "Gartenstraße 5 a", "reason": "linked_plan_not_current"}, []),
    (None, []),
    # A value is no word: an identifier, a number, a quoted value and the „a“ that letters a house or a unit.
    ("Für die Einheit 7a3f91bc fehlt der Wert.", []),
    ("Für Haus 3a fehlt der Wert.", []),
    ("Für die Gartenstraße 5 a fehlt der Wert.", []),
    ("Für Haus A fehlt der Wert.", []),
    ("Für das Objekt 'Haus 3a' ist kein aktives Bankkonto hinterlegt.", []),
    ('Für den Eintrag "the old house" fehlt der Wert.', []),
    ("Der Datensatz 3b3f6da5-8495-43b5-9151-08c15be60671 fehlt.", []),
    ("Für das Feld required_tenant_share fehlt der Wert.", []),
    ({"message": GERMAN, "source_ids": ["5b80df39-38aa-4081-b6b6-489e00962ae3 / 3b3f6da5-8495-43b5-9151-08c15be60671"]}, []),
    ({"message": GERMAN, "missing_dependencies": [{"entity": "payment", "count": 1, "source_ids": [
        "('5b80df39-38aa-4081-b6b6-489e00962ae3', '3b3f6da5-8495-43b5-9151-08c15be60671')"]}]}, []),
    ({"message": GERMAN, "identifier": "08c15be60671 0x1f a-be-9 BE-01"}, []),
    # What stands around a value is still read.
    ("Unit 7a3f91bc is locked", ["Unit 7a3f91bc is locked"]),
    ("Payment 'Miete' locked", ["Payment 'Miete' locked"]),
    ("Pick a unit first", ["Pick a unit first"]),
    ({"hint": "The unit's share can't be read for 3a"}, ["The unit's share can't be read for 3a"]),
    ("'Record not found'", ["'Record not found'"]),  # a refusal that is nothing but a quoted value is no German one
])
def test_the_english_texts_of_a_refusal_are_found(detail, found):
    assert english_texts(409, "application/json", json.dumps({"detail": detail}).encode()) == found


@pytest.mark.parametrize("content_type,body", [
    ("application/json", {"message": "Run is locked"}),
    ("application/json", {"detail": GERMAN, "hint": "Run is locked"}),
    ("application/problem+json", {"detail": "Run is locked"}),
])
def test_the_whole_body_of_a_refusal_is_read(content_type, body):
    assert english_texts(409, content_type, json.dumps(body).encode()) == ["Run is locked"]


@pytest.mark.parametrize("status,content_type,body", [
    (200, "application/json", b'{"detail": "Record not found"}'),
    (404, "text/plain", b"Record not found"),
    (503, "application/json", b'{"status": "unavailable"}'),
    (422, "application/json", b'["Record not found"]'),
    (404, "application/json", b""),
    (400, "application/json", b'{"detail": "Record not found'),  # says JSON and is none
    (502, "application/problem+json", b"\xff\xfe<"),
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
        # The message names the test that was running, which is not the failing one when a wider fixture got the answer.
        with pytest.raises(pytest.fail.Exception,
                           match=r"GET /record answered 404: 'Record not found' \(during tests/test_german_answers\.py::test_an_english"):
            require_german_answers()
        require_german_answers()  # each answer is reported once
        answer = await client.get("/record")
    assert (answer.status_code, answer.content, dict(answer.headers)) == (404, body, {"content-type": "application/json", "x-own": "1"})
    with pytest.raises(pytest.fail.Exception):
        require_german_answers()


async def test_a_body_that_says_json_and_is_none_does_not_raise_inside_the_request():
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 400, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b"<html>"})

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        answer = await client.get("/record")
    assert (answer.status_code, answer.content) == (400, b"<html>")


def test_an_answer_that_no_test_reported_fails_the_run(capsys):
    german_answers._english.append("GET /record answered 404: 'Record not found'")
    session = SimpleNamespace(exitstatus=pytest.ExitCode.OK)
    german_answers.pytest_sessionfinish(session)
    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED
    assert "Record not found" in capsys.readouterr().err
    german_answers.pytest_sessionfinish(clean := SimpleNamespace(exitstatus=pytest.ExitCode.OK))
    assert clean.exitstatus == pytest.ExitCode.OK
