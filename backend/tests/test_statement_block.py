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


@pytest.mark.no_db
def test_statement_block_of_a_legacy_run_says_so_and_lists_the_payload():
    run = {"engine_version": "m4.19.0", "owner_results": [], "lines": []}
    with pytest.raises(AssertionError, match=r"no block_results.*'m4\.19\.0'.*engine_m4_20.*\['engine_version', 'lines', 'owner_results'\]"):
        statement_block(run, "A")
