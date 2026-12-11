"""The capacity table is the only place that decides what an organization archive may hold (#1332, design rule 1).

Every module of the export and import path reads `app.core.transfer_capacity`. A second limit constant there, or a
size or count written into a refusal text instead of read from the table, fails here and names file:line. A constant
that is no capacity limit gets an entry in `EXEMPT` with its reason.
"""
import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"
TABLE = APP / "core" / "transfer_capacity.py"
# The modules that build, read, restore or transfer an organization archive: every file of this shape is checked, so a
# module a later step adds (the import job, the chunked upload, the export in the worker) is covered when it appears.
PATH_MODULES = sorted(p for pattern in ("organization_import*.py", "organization_export*.py", "organization_archive*.py")
                      for p in APP.rglob(pattern))
LIMIT_NAME = re.compile(r"(MAX|LIMIT|CAPACITY|_BYTES|_ROWS|_MEMBERS|_SIZE)")
# A size or count in a refusal text: "25 MiB", "maximal 20.000", "von 64 MiB".
NUMBER_IN_TEXT = re.compile(r"\d[\d.,]*\s?(?:KiB|MiB|GiB|Bytes)\b|maximal\s+\d|höchstens\s+\d")
# (file name, constant) -> why it decides no capacity of the archive
EXEMPT = {
    ("organization_export_service.py", "SPOOL_BYTES"): "memory threshold of the copy of one original while it is written; no limit on what an archive may hold",
}


def where(path, node):
    return f"{path.relative_to(APP.parent)}:{node.lineno}"


def limit_constants(tree):
    """Module-level `NAME = <constant expression>` whose name reads like a limit; a call (`timedelta(...)`) is no constant."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and not any(isinstance(n, ast.Call) for n in ast.walk(node.value)):
            for target in node.targets:
                if isinstance(target, ast.Name) and LIMIT_NAME.search(target.id):
                    yield node, target.id


def test_the_guard_sees_the_modules_of_the_archive_path():
    assert {p.name for p in PATH_MODULES} >= {
        "organization_import_service.py", "organization_export_service.py", "organization_archive.py"}
    assert TABLE.is_file()


def test_no_second_limit_constant_lives_outside_the_capacity_table():
    found = [f"{where(path, node)} {name}" for path in PATH_MODULES
             for node, name in limit_constants(ast.parse(path.read_text()))
             if (path.name, name) not in EXEMPT]
    assert not found, "limit constants outside app/core/transfer_capacity.py (read get_transfer_capacity() instead): " + ", ".join(found)


def test_every_exemption_still_names_a_constant():
    present = {(path.name, name) for path in PATH_MODULES for _, name in limit_constants(ast.parse(path.read_text()))}
    assert set(EXEMPT) <= present, f"stale exemption: {sorted(set(EXEMPT) - present)}"


def docstrings(tree):
    return {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}


def test_no_refusal_text_writes_a_limit_into_the_string():
    found = []
    for path in PATH_MODULES:
        tree = ast.parse(path.read_text())
        skipped = docstrings(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped
                    and NUMBER_IN_TEXT.search(node.value)):
                found.append(f"{where(path, node)} {node.value[:60]!r}")
    assert not found, "sizes or counts in texts must be formatted from the table: " + ", ".join(found)


def test_the_import_and_the_export_read_the_table():
    for name in ("organization_import_service.py", "organization_export_service.py"):
        source = next(p for p in PATH_MODULES if p.name == name).read_text()
        assert "get_transfer_capacity" in source, f"{name} does not read the capacity table"
