"""German text that the backend writes is spelled with umlauts and ß (#50, #637).

A transliterated spelling ("Faelligkeit", "Zufuehrung", "Eigentuemer") in a PDF, a statement line, a deadline
or a mail reads as a defect to a user. The frontend has its own guard (`frontend/src/lib/copyHygiene.test.ts`);
this test reads the same word list, `frontend/src/lib/transliteratedSpellings.json`, and scans the texts the
backend writes: the PDF renderers (`services/*_pdf.py`), the engine labels (`engine/*.py`), the services that
write statement lines and refusals, and the German mail templates.

A source file is read as a syntax tree. Its text is every string constant that is not a docstring and that reads
as text: it holds a space or markup, or it is a capitalised word (also hyphenated or with a trailing mark). Enum values (`UMLAGEFAEHIG`), snapshot keys
(`subtotal_umlagefaehig`) and URL paths keep their ASCII form and are not text in this sense. A file of other
open work is in ``EXEMPT`` with its reason; an entry whose file no longer has a hit fails, so it is removed with
the fix.
"""
import ast
import json
import re
from io import BytesIO
from pathlib import Path

import pdfplumber
import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
WORDS = json.loads((ROOT / "frontend" / "src" / "lib" / "transliteratedSpellings.json").read_text(encoding="utf-8"))
TRANSLITERATED = re.compile("|".join(WORDS))

SERVICES_WITH_TEXT = ("weg_settlement_service.py", "settlement_service.py", "economic_plan_service.py")
SCANNED = sorted([*APP.glob("services/*_pdf.py"), *APP.glob("engine/*.py"), *(APP / "services" / name for name in SERVICES_WITH_TEXT)])
TEMPLATES = sorted((APP / "mail" / "templates" / "de").iterdir())

# Files whose text another open change owns; they are scanned again as soon as that change has landed.
EXEMPT = {
    "services/weg_jahresabrechnung_pdf.py": "the WEG annual statement PDF is rewritten by the open change of #916 (PR #1059)",
    "engine/weg.py": "the WEG engine is rewritten by the open change of #916 (PR #1059)",
}


def _is_text(value: str) -> bool:
    """A constant that a person reads, not a code, a key or a path."""
    if re.fullmatch(r"[A-Z0-9_]+", value) or re.fullmatch(r"[a-z0-9_./:?=#&-]+", value):
        return False
    # One capitalised word reads as text, also with a trailing mark ("Rueckstand:") or joined to more words by a
    # hyphen ("Eigentuemer-Historie"); a lowercase word stays a code or a key.
    return bool(re.search(r"[\s<]", value)) or bool(re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*[:;,.!?)]*", value))


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def transliterated_text(source: str) -> list[tuple[int, str]]:
    """Line and text of every transliterated string constant of a Python source."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    return sorted((node.lineno, node.value.strip()[:100]) for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                  and _is_text(node.value) and TRANSLITERATED.search(node.value))


def transliterated_template_lines(text: str) -> list[int]:
    """Lines of a template that carry a transliterated spelling outside its placeholders and links."""
    text = re.sub(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|https?://\S+|(?:href|src)=\"[^\"]*\"", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)
    return [number for number, line in enumerate(text.splitlines(), 1) if TRANSLITERATED.search(line)]


@pytest.mark.no_db
@pytest.mark.parametrize("path", [path for path in SCANNED if str(path.relative_to(APP)) not in EXEMPT], ids=lambda path: str(path.relative_to(APP)))
def test_the_text_a_source_file_writes_is_spelled_with_umlauts(path):
    found = transliterated_text(path.read_text(encoding="utf-8"))
    assert not found, [f"{path.relative_to(ROOT)}:{line} {text!r}" for line, text in found]


@pytest.mark.no_db
@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_a_german_mail_template_is_spelled_with_umlauts(path):
    lines = transliterated_template_lines(path.read_text(encoding="utf-8"))
    assert not lines, [f"{path.relative_to(ROOT)}:{line}" for line in lines]


@pytest.mark.no_db
@pytest.mark.parametrize("name,reason", sorted(EXEMPT.items()))
def test_an_exempt_file_still_has_the_spelling_its_open_change_will_fix(name, reason):
    assert reason and transliterated_text((APP / name).read_text(encoding="utf-8")), f"{name} is clean: remove its entry"


@pytest.mark.no_db
@pytest.mark.parametrize("source,count", [
    ('label = "Zufuehrung Erhaltungsruecklage"', 1),
    ('f"<td>Hauptforderung (Summe Rueckstaende)</td>{x}"', 1),
    ('note = "nicht umlagefaehig"', 1),
    ('title = "Maerz"', 1),
    ('label = "Rueckstand:"', 1),
    ('label = "Eigentuemer-Historie"', 1),
    ('label = "Snapshot-Pruefsumme"', 1),
    ('"""Zufuehrung in a docstring is not read."""\nx = 1', 0),
    ('x = "UMLAGEFAEHIG"\ny = "subtotal_umlagefaehig"\nz = "/passwort-zuruecksetzen"', 0),
    ('label = "Zuführung Erhaltungsrücklage"', 0),
])
def test_the_scan_reads_text_and_leaves_codes_keys_and_paths(source, count):
    assert len(transliterated_text(source)) == count


@pytest.mark.no_db
def test_the_scan_reads_a_template_but_not_its_placeholders_or_links():
    assert transliterated_template_lines("Hallo,\nbitte bestaetigen Sie die Adresse.\n") == [2]
    assert transliterated_template_lines('<a href="https://x.example/email/bestaetigen?token={{ token }}">Link</a>') == []


# --- cost category labels: the seed of migration 0005 stores nine of them with ASCII spellings --------------------

SEEDED = {  # code -> the label a user reads (hand-written, not read from the implementation)
    "GRUNDSTEUER": "Grundsteuer / öffentliche Lasten", "ENTWAESSERUNG": "Entwässerung / Abwasser",
    "MUELLBESEITIGUNG": "Müllbeseitigung", "STRASSENREINIGUNG": "Straßenreinigung", "GEBAEUDEREINIGUNG": "Gebäudereinigung",
    "GEBAEUDEVERSICHERUNG": "Gebäudeversicherung", "EIGENTUEMERVERSAMMLUNG": "Eigentümerversammlung",
    "BANKGEBUEHREN": "Bankgebühren WEG-Konto", "ERHALTUNGSRUECKLAGE": "Erhaltungsrücklage / Instandhaltungsrücklage",
}


@pytest.mark.no_db
def test_a_label_that_is_not_one_of_the_nine_shows_as_stored():
    from app.models.cost_category import category_display_label

    assert category_display_label("Kaltwasser") == "Kaltwasser"
    assert category_display_label("Bankgebühren eines anderen Kontos") == "Bankgebühren eines anderen Kontos"
    assert [category_display_label(stored) for stored in ("Muellbeseitigung", "Strassenreinigung")] == ["Müllbeseitigung", "Straßenreinigung"]


@pytest.mark.no_db
def test_a_plan_line_keeps_its_cost_group_whichever_spelling_its_note_was_frozen_with():
    """A calculated plan line keeps its group only in its note: the engine's "nicht umlagefähig" and the ASCII note of a plan frozen before #637."""
    from decimal import Decimal
    from types import SimpleNamespace

    from app.services.economic_plan_service import EconomicPlanService

    def line(note):
        return SimpleNamespace(line_type="PLANNED_COST", cost_category_id=None, cost_category_code="SONSTIGE", label="Position",
                               planned_amount=Decimal("100.00"), distribution_key="MEA", cost_group=None, note=note)

    original = SimpleNamespace(snapshot_payload=None, reserve_contribution_total=Decimal("0.00"))
    draft = EconomicPlanService._correction_inputs(original, [line("nicht umlagefähig"), line("nicht umlagefaehig"), line("")])
    assert [row["cost_group"] for row in draft["draft_inputs"]["planned_costs"]] == [
        "NICHT_UMLAGEFAEHIG", "NICHT_UMLAGEFAEHIG", "UMLAGEFAEHIG"]


async def test_the_cost_form_offers_the_categories_with_umlauts(client_a_admin):
    labels = {row["code"]: row["label"] for row in (await client_a_admin.get("/api/cost-categories")).json()}
    assert {code: labels[code] for code in SEEDED} == SEEDED
    assert [label for label in labels.values() if TRANSLITERATED.search(label)] == []


async def test_the_statement_lines_and_pdf_show_the_category_with_umlauts(client_a_admin):
    """Gebäudeversicherung 600,00 EUR of a tenant statement reads with ä on the statement page and in its PDF."""
    from tests.financial_coverage_helpers import attest_fixture
    from tests.settlement_period_support import create, period_property, statement

    api = client_a_admin
    data = await period_property(api, month=4)
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GEBAEUDEVERSICHERUNG")
    cost = await create(api, "/api/cost-entries", {
        "property_id": data["property"]["id"], "cost_category_id": category["id"], "invoice_date": "2026-04-01",
        "service_period_from": "2026-01-01", "service_period_to": "2026-12-31", "gross_amount": "600.00",
        "tenant_distribution_key": "WOHNFLAECHE", "tenant_apportionable": "UMLAGEFAEHIG"})
    assert (await api.post(f"/api/cost-entries/{cost['id']}/confirm")).status_code == 200
    run = await create(api, "/api/settlements", {**statement(data, "2026-01-01", "2026-12-31"),
        "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
    await attest_fixture(api, "settlement", run["id"], {
        "advance_payments_total": "0.00", "advance_payments_source": "MANUAL",
        "heating_advance_payments_total": "0.00", "heating_advance_payments_source": "MANUAL"})
    computed = (await api.post(f"/api/settlements/{run['id']}/compute", json={})).json()
    cost_lines = [line for line in computed["lines"] if line["cost_category_code"] == "GEBAEUDEVERSICHERUNG"]
    assert cost_lines and {line["label"] for line in cost_lines} == {"Gebäudeversicherung"}
    assert (await api.post(f"/api/settlements/{run['id']}/finalize", json={})).status_code == 200
    pdf = await api.get(f"/api/settlements/{run['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    with pdfplumber.open(BytesIO(pdf.content)) as document:
        text = " ".join(" ".join((page.extract_text() or "").split()) for page in document.pages)
    assert "Gebäudeversicherung" in text and "Umlageschlüssel" in text and "Summe umlagefähige Kosten" in text
    assert re.findall("|".join(WORDS), text) == []
