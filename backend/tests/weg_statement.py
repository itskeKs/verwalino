"""Assertions and set-up shared by API and BDD statement tests."""
from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def legacy_engine():
    """Run the requests inside as the engine before m4.20.0: a statement finalized here is a per-owner statement of m4.19.0.

    A test of a new statement pins `engine_m4_20` and builds the statements that were finalized before the switch in here.
    """
    from app.services import weg_settlement_service

    with patch.object(weg_settlement_service, "ENGINE_VERSION", "m4.19.0"):
        yield


def statement_block(run, owner, unit=None):
    """Select by owner and optional unit ID, never by order or amount."""
    if "block_results" not in run:
        raise AssertionError(
            f"Statement has no block_results: a run of engine {run.get('engine_version')!r} is read per owner "
            f"(pin engine_m4_20 for a block statement); the payload has {sorted(run)}")
    blocks = run["block_results"]
    matches = [b for b in blocks if str(owner) in b["owner_profile_ids"]
               and (unit is None or b["unit_id"] == str(unit))]
    candidates = [(b["unit_id"], b["since"], b["owner_profile_ids"]) for b in blocks]
    assert len(matches) == 1, f"Expected one block for {owner=} {unit=}, got {len(matches)} from {candidates}"
    return matches[0]
