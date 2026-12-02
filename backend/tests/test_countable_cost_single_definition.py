"""No reader copies the rule of the countable cost item (issue #991, design rule 1).

``app/repositories/cost_chain.py`` is the one definition of "the last confirmed item of a correction chain". A reader that
filters ``status = 'confirmed' AND superseded_by_id IS NULL`` by hand counts neither item of a chain whose correction was
rejected, which is the defect this guards against. The scan reads the source of ``app/`` (no database): a reference to
``CostEntry.superseded_by_id``, a SQL string over ``cost_entry`` that asks ``superseded_by_id IS NULL``, or a read of
``cost.superseded_by_id`` outside the places below fails with file and line.
"""
import ast
import re
from pathlib import Path

import pytest

from app.repositories.cost_chain import countable_sql, counted_statement

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"
DEFINITION = "repositories/cost_chain.py"
# Not readers of what counts, and each says why. The two evidence writers refuse to attach new evidence (a bank line, a
# reserve payout) to a cost item that has any correction after it, and the database triggers behind them (0149, 0172)
# hold the same line, so the refusal is the same on both sides. The receipt walks the pointers to the OPEN end of a chain,
# which is where a new receipt version goes, not the item that counts.
POINTER_READS = {
    "services/bank_import_service.py": "evidence writer, held to the same line by migration 0172",
    "services/reserve_ledger_service.py": "evidence writer, held to the same line by migration 0149",
    "services/invoice_document_service.py": "walks to the open end of a chain for a receipt version",
}


def offences(path: str, source: str) -> list[str]:
    """``file:line: what`` for every copy of the rule in one source file."""
    if path == DEFINITION:
        return []
    found = []
    for number, line in enumerate(source.splitlines(), 1):
        if re.search(r"\bCostEntry\.superseded_by_id\b", line):
            found.append(f"{path}:{number}: CostEntry.superseded_by_id; use cost_chain.countable()")
        if path not in POINTER_READS and re.search(r"\bcost\.superseded_by_id\b", line):
            found.append(f"{path}:{number}: cost.superseded_by_id; ask the repository (counted_entry_ids) or cost_chain")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            sql = " ".join(node.value.split())
            if re.search(r"\bcost_entry\b", sql, re.I) and re.search(r"superseded_by_id\s+IS\s+NULL", sql, re.I):
                found.append(f"{path}:{node.lineno}: a SQL string over cost_entry asks superseded_by_id IS NULL; use cost_chain.countable_sql()")
    return found


def test_no_reader_copies_the_rule_of_the_countable_cost_item():
    found = [offence for path in sorted(APP.rglob("*.py"))
             for offence in offences(path.relative_to(APP).as_posix(), path.read_text())]
    assert not found, "\n".join(found)


def test_the_scan_names_each_kind_of_copy_and_nothing_else():
    assert offences("repositories/x.py", "stmt.where(CostEntry.superseded_by_id.is_(None))\n") == [
        "repositories/x.py:1: CostEntry.superseded_by_id; use cost_chain.countable()"]
    assert len(offences("services/x.py", "if cost.superseded_by_id:\n    pass\n")) == 1
    assert offences("services/bank_import_service.py", "if cost.superseded_by_id:\n    pass\n") == []
    assert all(reason for reason in POINTER_READS.values())
    sql = 'ROWS = """SELECT 1 FROM cost_entry c\n   WHERE c.superseded_by_id IS NULL"""\n'
    assert len(offences("api/x.py", sql)) == 1
    # A run, a plan or the chain walk of a receipt asks the same column of another table or by another form.
    assert offences("api/x.py", 'ROWS = "SELECT 1 FROM settlement_run r WHERE r.superseded_by_id IS NULL"\n') == []
    assert offences("api/x.py", 'ROWS = "SELECT 1 FROM cost_entry c WHERE c.superseded_by_id IS NOT NULL"\n') == []
    assert offences(DEFINITION, "CostEntry.superseded_by_id\n") == []


def test_the_fragment_is_balanced_names_its_alias_and_leaves_no_placeholder():
    for alias in ("cost_entry", "c", "source"):
        sql = countable_sql(alias)
        assert sql.count("(") == sql.count(")") and "{" not in sql and "}" not in sql
        assert f"{alias}.status = 'confirmed'" in sql and f"{alias}.superseded_by_id IS NULL" in sql
    statement = counted_statement().text
    assert statement.count("(") == statement.count(")") and ":org" in statement and ":ids" in statement
