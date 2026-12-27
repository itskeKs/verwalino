"""The CSV master data import explains its file format in German on the screen (issue #1514).

``CSV_COLUMNS`` in ``frontend/src/components/MasterImport.tsx`` names every column of the file, the rows that fill it and
whether it is required. The format itself lives in ``app/services/master_import_service.py``; a column added, moved or made
required there without the text on the screen fails here. Nothing here needs the database.
"""
import re
from pathlib import Path

import pytest

from app.services.master_import_service import FIELDS, KIND_FIELDS, LIMITS, MAX_CSV_BYTES, MAX_ROWS, parse_csv

pytestmark = pytest.mark.no_db

SCREEN = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "MasterImport.tsx"
LABELS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "domainLabels.ts"
WORDS = {"property": "Objekte", "unit": "Einheiten", "person": "Kontakte"}


def documented() -> dict[str, str]:
    block = re.search(r"const CSV_COLUMNS[^=]*= \[\n(.*?)\n\];", SCREEN.read_text(encoding="utf-8"), re.S)
    assert block, "CSV_COLUMNS is no longer found in MasterImport.tsx"
    return dict(re.findall(r'^\s*\["(\w+)", (.*)\],?$', block.group(1), re.M))


def required_by_kind() -> dict[str, set[str]]:
    """The columns a row of each kind must fill: the backend names them by refusing an otherwise empty row."""
    required = {}
    for kind in KIND_FIELDS:
        row = [kind, "K1"] + [""] * (len(FIELDS) - 2)
        errors = parse_csv(";".join(FIELDS) + "\n" + ";".join(row) + "\n")["errors"]
        required[kind] = {error["field"] for error in errors if error["message"] == "Bitte geben Sie einen Wert an."}
    return required


def test_every_column_of_the_file_is_explained_in_the_order_of_the_file():
    assert list(documented()) == list(FIELDS)


def test_the_text_of_a_column_names_the_rows_that_fill_it():
    for name, text in documented().items():
        kinds = [kind for kind, fields in KIND_FIELDS.items() if name in fields]
        if not kinds:  # kind and key belong to every row
            assert not text.startswith('"Nur') and "in jeder Zeile" in text, name
        elif len(kinds) == 1:
            assert text.startswith(f'"Nur {WORDS[kinds[0]]}') or text.startswith(f"<>Nur {WORDS[kinds[0]]}"), name
        else:
            expected = " und ".join(WORDS[kind] for kind in kinds)
            assert re.match(rf'("|<>){expected}:', text), name


def test_the_text_of_a_column_says_pflicht_when_a_row_must_fill_it():
    required = required_by_kind()
    for name, text in documented().items():
        must = name in ("kind", "key") or any(name in fields for fields in required.values())
        assert ("Pflicht" in text) == must, name


def test_every_column_and_every_place_of_a_refusal_has_a_german_label():
    labelled = set(re.findall(r'\b([a-z][a-z_]*): "', LABELS.read_text(encoding="utf-8")))
    assert sorted((set(FIELDS) | {"csv_text", "header", "row", "data_audience"}) - labelled) == []


def test_the_limits_on_the_screen_are_the_limits_of_the_import():
    for name, text in documented().items():
        stated = re.findall(r"höchstens (\d+) Zeichen", text)
        assert stated == ([str(LIMITS[name])] if stated else []), name
    screen = SCREEN.read_text(encoding="utf-8")
    assert f"höchstens {MAX_CSV_BYTES // 1024} KiB und {MAX_ROWS} Datenzeilen" in screen
