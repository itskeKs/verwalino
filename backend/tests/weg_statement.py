"""Assertions shared by API and BDD statement tests."""


def statement_block(run, owner, unit=None):
    """Select by owner and optional unit ID, never by order or amount."""
    blocks = run["block_results"]
    matches = [b for b in blocks if str(owner) in b["owner_profile_ids"]
               and (unit is None or b["unit_id"] == str(unit))]
    candidates = [(b["unit_id"], b["since"], b["owner_profile_ids"]) for b in blocks]
    assert len(matches) == 1, f"Expected one block for {owner=} {unit=}, got {len(matches)} from {candidates}"
    return matches[0]
