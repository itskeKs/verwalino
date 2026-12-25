"""Every key a declaration proposal can carry has a German label on the review screen (issue #1514).

The review reads the keys of a proposal (unit, legal reference, assignment, relation and rule fields) from one map,
``importLabels`` in ``frontend/src/lib/domainLabels.ts``. A key that is added to the backend schema without a label
there would reach the user as "Weitere Angabe „key name“": visible, but not in German words. This test fails for it.
Nothing here needs the database.
"""
import re
from pathlib import Path

import pytest

from app.declarations.policy import _PROPERTY_FIELDS, _UNIT_FIELDS
from app.declarations.schemas import (
    FIXED_CORE_FIELDS,
    AllocationFormula,
    AllocationPart,
    DocumentRelationPayload,
    RuleEffect,
    RulePayload,
    RuleScope,
)

pytestmark = pytest.mark.no_db

LABELS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "domainLabels.ts"
# Stored with a rule by the pipeline, not read by a person: the citations are the sources list, the confidence is the card's.
NOT_SHOWN = {"evidence", "confidence"}


def labelled_keys() -> set[str]:
    text = LABELS.read_text(encoding="utf-8")
    block = re.search(r"const importLabels: Record<string, string> = \{(.*?)\n\};", text, re.S)
    assert block, "importLabels is no longer found in domainLabels.ts"
    code = "\n".join(line for line in block.group(1).splitlines() if not line.strip().startswith("//"))
    return set(re.findall(r'\b([a-z][a-z_]*): "', code))


def backend_keys() -> set[str]:
    keys = set(_PROPERTY_FIELDS) | set(_UNIT_FIELDS)
    for fields in FIXED_CORE_FIELDS.values():
        keys |= set(fields)
    for model in (RulePayload, RuleScope, RuleEffect, AllocationFormula, AllocationPart, DocumentRelationPayload):
        keys |= set(model.model_fields)
    # The payload of an additional fact is a rule payload plus this flag (pipeline.py), and the knowledge page shows
    # the validity period of a stored rule.
    return (keys | {"clarification_needed", "valid_from", "valid_to"}) - NOT_SHOWN


def test_every_backend_key_of_a_proposal_has_a_german_label():
    assert sorted(backend_keys() - labelled_keys()) == []
