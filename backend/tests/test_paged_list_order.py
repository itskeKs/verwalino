"""Inventory the pagers and pin the shared keyset comparison to German ICU."""
import ast
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql

from app.core.tenant import AuthContext
from app.models.person import Person
from app.repositories.pagination import PageQuery, page_rows

pytestmark = pytest.mark.no_db
APP = Path(__file__).resolve().parents[1] / "app"

# Each function has exactly one call. The route and key document the scope of the sweep.
PAGES = {
    ("api/properties.py", "page_properties"): ("/api/properties/page", "Property.name"),
    ("api/persons.py", "page_persons"): ("/api/persons/page", "person_name_key()"),
    ("api/units.py", "page_units"): ("/api/units/page", "Unit.number"),
    ("api/users.py", "page_users"): ("/api/users/page", "User.display_name"),
    ("api/mandates.py", "page_mandates"): ("/api/mandates/page", "ManagementMandate.label"),
    ("api/owner_profiles.py", "page_owners"): ("/api/owner-profiles/page", "person_name_key()"),
    ("api/accounting_scopes.py", "page_scopes"): ("/api/accounting-scopes/page", "AccountingScope.label"),
    ("api/accounting_scopes.py", "page_grants"): ("/api/accounting-scopes/{scope_id}/grants/page", "ScopeGrant.reason"),
    ("api/property_data_domains.py", "page_domains"): ("/api/property-data-domains/page", "PropertyDataDomain.label"),
    ("api/property_data_domains.py", "page_grants"): (
        "/api/property-data-domains/{domain_id}/grants/page", "PropertyDataGrant.reason"
    ),
    ("api/person_data_domains.py", "page_domains"): ("/api/person-data-domains/page", "person_name_key(PersonDataDomain.person_id)"),
    ("api/person_data_domains.py", "page_grants"): (
        "/api/person-data-domains/{domain_id}/grants/page", "PersonDataGrant.reason_code"
    ),
    ("repositories/document_ref_repo.py", "page"): ("/api/document-refs/page", "DocumentRef.source_kind"),
    ("services/scope_payment_reconciliation_service.py", "preview"): (
        "/api/accounting-scopes/{scope_id}/legacy-payments", "cast(Payment.id, String)"
    ),
}

SERIALIZERS = {
    ("repositories/pagination.py", "page_rows"): "shared selector cursor",
    ("services/property_source_admission_review_service.py", "pending"): "document id",
    ("services/property_source_classification_service.py", "pending"): "document id",
    ("services/dunning_quarantine_service.py", "page"): "notice id",
    ("services/mandate_quarantine_service.py", "page"): "document id",
    ("services/duplicate_comparison_service.py", "candidates"): "document id",
    ("services/exception_service.py", "listing"): "time and id",
    ("services/visual_extract_service.py", "history"): "time and id",
    ("services/visual_disclosure_service.py", "listing"): "time and id",
    ("services/intake_service.py", "headers"): "time and id",
    ("services/intake_service.py", "status"): "position",
    ("services/access_coverage_service.py", "page"): 'kind COLLATE "C" and resource id for digests',
    ("services/access_coverage_service.py", "headers"): "time and id",
    ("core/security.py", "<module>"): "session tokens",
    ("api/auth.py", "<module>"): "pending sign-in tokens",
}


def test_all_paging_calls_and_serializers_are_accounted_for():
    pages = {}
    serializers = set()
    for path in APP.rglob("*.py"):
        source = path.read_text()
        if "page_rows" not in source and "URLSafeTimedSerializer" not in source:
            continue
        tree = ast.parse(source)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        aliases = {node.asname: node.name for node in ast.walk(tree) if isinstance(node, ast.alias) and node.asname}
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            name = ast.unparse(call.func).split(".")[-1]
            name = aliases.get(name, name)
            if name not in ("page_rows", "URLSafeTimedSerializer"):
                continue
            owner = call
            while not isinstance(owner, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = parents[owner]
            site = (str(path.relative_to(APP)), getattr(owner, "name", "<module>"))
            if name == "URLSafeTimedSerializer":
                assert site not in serializers, site
                serializers.add(site)
            else:
                assert site not in pages, site
                key = call.args[3]
                if isinstance(key, ast.Name):
                    key = next((node.value for node in ast.walk(owner) if isinstance(node, ast.Assign)
                               and isinstance(node.targets[0], ast.Name) and node.targets[0].id == key.id), key)  # else a named constant
                pages[site] = ast.unparse(key)
    assert pages == {site: key for site, (_, key) in PAGES.items()}
    assert serializers == SERIALIZERS.keys()


@pytest.mark.asyncio
async def test_selector_sql_collates_both_the_cursor_comparison_and_the_order():
    auth = AuthContext(uuid.uuid4(), uuid.uuid4(), "OWNER_ADMIN")
    session = AsyncMock()
    result = Mock()
    result.all.return_value = [(Person(id=uuid.uuid4()), "Oswald"), (Person(id=uuid.uuid4()), "Özdemir")]
    session.execute.return_value = result
    _, cursor = await page_rows(session, auth, Person, Person.last_name, [], PageQuery(1, "", None))
    await page_rows(session, auth, Person, Person.last_name, [], PageQuery(1, "", cursor))
    statement = session.execute.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "lower(" not in sql.lower()
    where, order = sql.split("ORDER BY")
    assert 'COLLATE "de-DE-x-icu"' in where.split("WHERE")[1]
    assert 'COLLATE "de-DE-x-icu"' in order
