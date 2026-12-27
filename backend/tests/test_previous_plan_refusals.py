"""Every refusal of the Wirtschaftsplan service, the previous-year proposal first, is a German sentence a user can act on.

The texts are read from the source of the service, so a new refusal in English fails here without a scenario for its condition.
"""

import ast
import asyncio
import re
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.economic_plan_service import EconomicPlanService

pytestmark = pytest.mark.no_db

SERVICE = Path(__file__).resolve().parents[1] / "app" / "services" / "economic_plan_service.py"
ENGLISH = re.compile(r"\b(the|must|not|only|with|requires?|outside|unexpected|invalid|unmapped|negative|changed|multiple|unsupported|"
                     r"amounts|prior|previous|scope|year|category|edited|draft|finalized|superseded)\b", re.IGNORECASE)


def refusals(source: str) -> list[str]:
    """The text of every ``HTTPException`` detail written in the source: a string, an f-string or a ``message`` of a dict."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "HTTPException"):
            continue
        for detail in [*node.args[1:2], *(k.value for k in node.keywords if k.arg == "detail")]:
            if isinstance(detail, ast.Dict):
                detail = next((value for key, value in zip(detail.keys, detail.values)
                               if isinstance(key, ast.Constant) and key.value == "message"), detail)
            if isinstance(detail, ast.Constant) and isinstance(detail.value, str):
                found.append(detail.value)
            elif isinstance(detail, ast.JoinedStr):
                found.append("".join(part.value for part in detail.values if isinstance(part, ast.Constant)))
    return found


def test_no_refusal_of_the_service_is_english():
    written = refusals(SERVICE.read_text(encoding="utf-8"))
    assert len(written) > 20
    assert [text for text in written if ENGLISH.search(text)] == []


@pytest.mark.parametrize("sentence", [
    "Die Auswahl des Abrechnungskreises passt nicht zum Vorschlag. Bitte laden Sie die Seite neu.",
    "Der Vorschlag braucht einen WEG-Abrechnungskreis, der das ganze Objekt umfasst.",
    "Der Zeitraum liegt außerhalb des Abrechnungskreises.",
    "Bitte geben Sie das Zieljahr als ganze Zahl von 2 bis 9998 an.",
    "Der Vorschlag aus dem Vorjahr ist nur für WEG- und Mischobjekte möglich.",
    "Beträge sind als Zahl ab 0,00 € mit höchstens zwei Nachkommastellen anzugeben.",
    "Für das Vorjahr gibt es keine bestätigten Kosten. Bitte bestätigen Sie zuerst die Kosten des Vorjahres.",
    "Eine Kostenposition des Vorjahres hat keine gültige Kostenart. Bitte korrigieren Sie die Kostenposition oder legen Sie den "
    "Plan ohne Vorschlag an.",
    "Die Kostenart einer Kostenposition des Vorjahres ist nicht eindeutig. Bitte legen Sie den Plan ohne Vorschlag an.",
    "Im Vorjahr steht dieselbe Kostenart in mehreren Fassungen. Bitte legen Sie den Plan ohne Vorschlag an.",
    "Eine Kostenart des Vorjahres kann nicht in den Plan übernommen werden. Bitte legen Sie den Plan ohne Vorschlag an.",
    "Eine Kostenposition des Vorjahres hat einen ungültigen Leistungszeitraum oder Betrag. Bitte korrigieren Sie die Kostenposition.",
    "Für mindestens eine Kostenart ist das Ergebnis des Vorjahres negativ. Bitte legen Sie den Plan ohne Vorschlag an.",
    "Die Kosten des Vorjahres haben sich geändert. Bitte prüfen Sie den Vorschlag erneut.",
    "Die Kostenarten des Vorschlags dürfen nicht geändert werden, nur die Beträge.",
    "Das Planjahr muss zwischen 1 und 9998 liegen.",
    "Nur ein finalisierter Wirtschaftsplan wird durch einen neuen korrigiert. Einen Entwurf bearbeiten Sie direkt.",
    "Dieser Wirtschaftsplan wurde bereits durch einen neueren ersetzt.",
    "Nur ein Entwurf kann berechnet oder finalisiert werden. Bitte laden Sie die Seite neu.",
])
def test_each_refusal_says_in_german_what_to_do(sentence):
    assert sentence in refusals(SERVICE.read_text(encoding="utf-8"))


def _refused(call) -> str:
    with pytest.raises(HTTPException) as refusal:
        call()
    assert refusal.value.status_code == 422
    return refusal.value.detail


@pytest.mark.parametrize("value", ["-1.00", "1.005", "12,50", None])
def test_an_amount_that_is_no_money_is_refused(value):
    assert _refused(lambda: EconomicPlanService._previous_money(value)).startswith("Beträge sind als Zahl ab 0,00 €")


def test_a_scope_of_a_part_of_the_property_and_one_that_ends_early_are_refused():
    property_id = uuid.uuid4()
    sphere = SimpleNamespace(property_id=property_id, scope_type="WEG", whole_property=False, valid_from=date(2025, 1, 1), valid_to=None)
    refuse = lambda: EconomicPlanService._previous_scope(sphere, property_id, date(2025, 1, 1), date(2025, 12, 31))  # noqa: E731
    assert _refused(refuse) == "Der Vorschlag braucht einen WEG-Abrechnungskreis, der das ganze Objekt umfasst."
    sphere.whole_property, sphere.valid_to = True, date(2025, 6, 30)
    assert _refused(refuse) == "Der Zeitraum liegt außerhalb des Abrechnungskreises."


def test_a_target_year_that_is_no_year_is_refused():
    service = EconomicPlanService(None, uuid.uuid4(), uuid.uuid4())
    assert _refused(lambda: asyncio.run(service._previous_admit(uuid.uuid4(), 1, None, None))) == (
        "Bitte geben Sie das Zieljahr als ganze Zahl von 2 bis 9998 an.")
