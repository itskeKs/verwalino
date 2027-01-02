"""What the review of a declaration import says about the sum of the shares (#1594).

One total function over the state the property will have after approval. Import, preview, hints and
approval all read it; it never reads a stored message.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class UnitShare:
    """One unit that will exist after approval. `share` is None when no single valid share is known."""

    number: str | None
    share: tuple[int, int] | None
    stored: bool = False  # The property keeps this value; no active proposal replaces it.
    proposal_id: uuid.UUID | None = None  # The proposal behind it; for a stored share the rejected one.


@dataclass(frozen=True, slots=True)
class ShareState:
    new: bool
    units: tuple[UnitShare, ...]
    denominator: int | None
    sev: bool
    complete: bool  # Only an old import of an existing property still claims a complete reading.
    changed: bool  # Approval writes a share, a unit with a share or the denominator.
    units_read: bool  # The import proposes a unit or a share, whatever was decided about it.
    read: bool  # The import read a unit, a share or a denominator.


@dataclass(frozen=True, slots=True)
class ShareFinding:
    code: str
    severity: Literal["WARNING", "BLOCKER"]
    message: str
    values: str = ""
    candidate_id: uuid.UUID | None = None


_NAMED_UNITS = 5


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _ordered_units(units: Iterable[UnitShare]) -> list[UnitShare]:
    return sorted(units, key=lambda unit: (len(unit.number or ""), unit.number or ""))


def _affected(units: Iterable[UnitShare]) -> str:
    units = _ordered_units(units)
    numbers = dict.fromkeys(unit.number for unit in units if unit.number)
    names = [f"Einheit {number}" for number in numbers]
    unnamed = sum(not unit.number for unit in units)
    if len(names) > _NAMED_UNITS:
        names = [*names[:_NAMED_UNITS], "weitere Einheiten"]
    elif unnamed:
        names.append("eine Einheit ohne lesbare Nummer" if unnamed == 1 else "mehrere Einheiten ohne lesbare Nummer")
    return "Betroffen: " + " und ".join(filter(None, (", ".join(names[:-1]), names[-1]))) + "."


def _proposal(units: list[UnitShare]) -> uuid.UUID | None:
    """The page links the sentence to a card when one proposal alone is behind it."""
    return units[0].proposal_id if len(units) == 1 else None


def share_total(state: ShareState) -> ShareFinding | None:
    """Return the one sentence about the share total, or None when the total needs none."""
    denominator = state.denominator
    whole = _number(denominator) if denominator else ""
    nobody = "Es wurden keine Einheiten erkannt." + (
        f" Von {whole} Miteigentumsanteilen ist keiner zugeordnet." if whole else ""
    )
    if state.new and not state.units_read:
        return ShareFinding("MEA_TOTAL_INVALID", "BLOCKER", nobody)
    if denominator is None:
        if not state.changed:
            return None
        return ShareFinding(
            "MEA_DECLARED_DENOMINATOR_INVALID", "BLOCKER",
            "Der erklärte Nenner der Miteigentumsanteile fehlt oder ist ungültig.",
        )

    other_scale = [unit for unit in state.units if unit.share and unit.share[1] != denominator]
    if other_scale:
        scales = sorted({denominator, *(unit.share[1] for unit in other_scale)})
        return ShareFinding(
            "MIXED_MEA_DENOMINATOR", "BLOCKER",
            "Mindestens ein Miteigentumsanteil bezieht sich nicht auf den MEA-Nenner des Objekts. " + _affected(other_scale),
            f"Nenner: {' und '.join(_number(scale) for scale in scales)}.",
            candidate_id=_proposal(other_scale),
        )

    unclear = [unit for unit in state.units if unit.share is None]
    untouched = [unit for unit in unclear if unit.stored]
    if state.changed and untouched:
        # A changed scale or share is only applied when every stored unit has a share.
        rejected = next(iter(_ordered_units(unit for unit in untouched if unit.proposal_id)), None)
        if rejected:
            return ShareFinding(
                "INVALID_MEA", "BLOCKER",
                f"Einheit {rejected.number}: Bitte akzeptieren oder korrigieren Sie den Vorschlag „Miteigentumsanteil“.",
                candidate_id=rejected.proposal_id,
            )
        return ShareFinding(
            "INVALID_MEA", "BLOCKER",
            "Beim Objekt ist nicht für jede Einheit ein gültiger Miteigentumsanteil gespeichert. " + _affected(untouched),
        )

    total = sum(unit.share[0] for unit in state.units if unit.share)
    figures = "" if unclear or not state.units else f"Die Anteile ergeben {_number(total)} von {whole}."
    if total > denominator:
        return ShareFinding(
            "MEA_TOTAL_INVALID", "BLOCKER",
            "Die Summe der Miteigentumsanteile ist größer als der erklärte Nenner.", figures,
        ) if state.changed else None
    if total == denominator and not unclear or not state.read:
        return None

    if not state.units:
        message = "Es ist keine Einheit zur Übernahme vorgesehen." if state.units_read else nobody
    elif unclear:
        message = (
            "Die Summe der Miteigentumsanteile lässt sich noch nicht prüfen, "
            "weil nicht für jede Einheit genau ein Anteil feststeht. " + _affected(unclear)
        )
    else:
        count, missing = len(state.units), denominator - total
        units = "ist 1 Einheit" if count == 1 else f"sind {_number(count)} Einheiten"
        gap = "1 fehlt" if missing == 1 else f"{_number(missing)} fehlen"
        message = f"Es fehlen Einheiten: Erfasst {units} mit {_number(total)} von {whole} Miteigentumsanteilen, {gap}."
    # An SEV property may hold only some units of a house, but a new property needs at least one.
    demanded = state.changed and (state.new or state.complete) and not state.sev or state.new and not state.units
    if demanded:
        return ShareFinding("MEA_TOTAL_INVALID", "BLOCKER", message, figures, candidate_id=_proposal(unclear))
    return ShareFinding("MEA_TOTAL_STATUS_UNKNOWN", "WARNING", message, candidate_id=_proposal(unclear))
