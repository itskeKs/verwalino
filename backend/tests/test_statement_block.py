"""Ambiguous statement assertions must fail even when all figures happen to match."""
import pytest

from tests.weg_statement import statement_block


@pytest.mark.no_db
def test_statement_block_requires_one_matching_group():
    first = dict(unit_id="one", since="2025-01-01", owner_profile_ids=["A", "B"])
    second = dict(unit_id="two", since="2025-02-01", owner_profile_ids=["B"])
    run = {"block_results": [first, second]}
    assert statement_block(run, "A") is first
    assert statement_block(run, "B", "two") is second
    for owner in ("B", "missing"):
        with pytest.raises(AssertionError, match="one.*two"):
            statement_block(run, owner)
