"""One design for everyone (#1577): the API offers no appearance choice."""
import json
import re

import pytest

from app.main import app

pytestmark = pytest.mark.no_db

RETIRED = re.compile(r'design[_-]?theme|\b(klar|warm)\b', re.IGNORECASE)


def test_the_api_has_no_appearance_choice():
    schema = app.openapi()
    assert '/api/auth/preferences' not in schema['paths']
    # Unescaped, so that a German quotation mark does not glue itself to the word behind it.
    found = RETIRED.search(json.dumps(schema, ensure_ascii=False))
    assert found is None, found.string[max(found.start() - 120, 0):found.end() + 120]
