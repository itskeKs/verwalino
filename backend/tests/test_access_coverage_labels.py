"""The entries of a stored stand are named when they are shown, never beyond the reader's own rights (#1401)."""
import re
import uuid

import pytest
from sqlalchemy import text

from app.core.db import get_session_factory, set_tenant_context
from app.services.access_coverage_labels import BELONGS_TO, _named, record_names
from tests.test_access_coverage import capture
from tests.test_financial_scope_boundary import financial_fixture, scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_scope_payment_reconciliation import read_value
from tests.test_scoped_account_statements import client

pytestmark = pytest.mark.asyncio

# Kinds the server does not name: the page reads a member from the users list, and the organization has one budget rule.
NAMED_BY_THE_PAGE = {"member", "knowledge_budget_policy"}


async def records(db, seed):
    ids = await financial_fixture(db, seed)
    ids.update({key: uuid.uuid4() for key in ("unit", "person", "tenant", "lease", "payment", "rent_account", "mandate")})
    await db.execute(text("UPDATE property SET name='Lindenweg 4' WHERE id=:property"), ids)
    for statement in (
        "INSERT INTO management_mandate(id,organization_id,mandate_type,label,start_date)"
        " VALUES(:mandate,:org,'MIET','Vertrag','2025-01-01')",
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type) VALUES(:unit,:org,:property,'3','WOHNUNG')",
        "INSERT INTO person(id,organization_id,first_name,last_name,street,zip_code,city) VALUES(:person,:org,'Erika','Mustermann','','','')",
        "INSERT INTO tenant_profile(id,organization_id,person_id) VALUES(:tenant,:org,:person)",
        "INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,base_rent,advance_payment,notes)"
        " VALUES(:lease,:org,:unit,:tenant,'2025-01-01',500,100,'')",
        # The sphere of the fixture owns its account; the payment goes to one that no sphere owns.
        "INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban)"
        " VALUES(:rent_account,:org,:property,'LAUFEND','Mietkonto','DE89370400440532013000')",
        "INSERT INTO payment(id,organization_id,bank_account_id,property_id,tenant_profile_id,direction,amount,value_date,"
        "payment_type,status) VALUES(:payment,:org,:rent_account,:property,:tenant,'IN',1234.5,'2025-01-03','KALTMIETE','draft')",
    ):
        await db.execute(text(statement), ids)
    await db.commit()
    return ids


async def entries(api, path):
    rows, cursor = [], None
    while True:
        response = await api.get(path, params={"limit": 200, **({"cursor": cursor} if cursor else {})})
        assert response.status_code == 200, response.text
        rows += response.json()["items"]
        cursor = response.json()["next_cursor"]
        if not cursor:
            return {(row["kind"], row["resource_id"]): row["label"] for row in rows}


async def test_entries_are_named_as_the_administrator_knows_them(migrator_session, scope_seed):
    ids = await records(migrator_session, scope_seed)
    key = lambda kind, name: (kind, str(ids[name]))  # noqa: E731
    async with client(ids, "actor") as admin:
        report = await capture(admin)
        path = f"/api/access-preparation/snapshots/{report['id']}"
        names = await entries(admin, f"{path}/items")
        assert names[key("management_mandate", "mandate")] == "Vertrag · Mietobjekt · ab 01.01.2025"
        assert names[key("property", "property")] == "Lindenweg 4"
        assert names[key("unit", "unit")] == "Lindenweg 4 · Einheit 3"
        assert names[key("person", "person")] == "Erika Mustermann"
        assert names[key("tenant_profile", "tenant")] == "Erika Mustermann"
        assert names[key("lease_agreement", "lease")] == "Erika Mustermann · Lindenweg 4 · Einheit 3 · ab 01.01.2025"
        assert names[key("accounting_scope", "scope")] == "Reviewed sphere · Lindenweg 4"
        assert names[key("bank_account", "rent_account")] == "Mietkonto · Laufendes Konto · Lindenweg 4"
        # The sphere's account, plan and costs need a grant the administrator does not hold yet: what the pages do
        # not show them, the stand does not name either.
        assert names[key("bank_account", "bank")] is None
        assert names[key("payment", "payment")] == "Eingang · 03.01.2025 · 1.234,50 € · Erika Mustermann · Lindenweg 4"
        assert names[key("cost_entry", "cost")] is None
        assert names[key("economic_plan", "plan")] is None
        assert names[key("economic_plan_line", "plan_line")] is None
        assert names[key("member", "actor")] is None
        # The entries of the decision carry the same names.
        assert await entries(admin, f"{path}/disposition/items") == names

        granted = await admin.post(f"/api/accounting-scopes/{ids['scope']}/grants", headers={"Idempotency-Key": str(uuid.uuid4())},
                                   json={"user_id": str(ids["actor"]), "capabilities": ["read"], "reason": "Synthetic review"})
        assert granted.status_code == 201, granted.text
        # The stored stand is the same; the names follow the reader's rights of today.
        names = await entries(admin, f"{path}/items")
        assert names[key("bank_account", "bank")] == "Test · Laufendes Konto · Lindenweg 4"
        assert names[key("cost_entry", "cost")] == "Rechnung vom 01.06.2025 · 100,00 € · Lindenweg 4"
        assert names[key("economic_plan", "plan")] == "2025 · Lindenweg 4"
        assert names[key("economic_plan_line", "plan_line")] == "2025 · Lindenweg 4"
        assert re.fullmatch(r"Hochgeladen am \d\d\.\d\d\.\d{4}, \d\d:\d\d · Lindenweg 4", names[key("invoice_document", "document")])


async def test_names_never_cross_the_organization(migrator_session, scope_seed):
    foreign = {"property": uuid.uuid4(), "org": uuid.uuid4()}
    await migrator_session.execute(text("INSERT INTO organization(id,name) VALUES(:org,'Fremde Verwaltung')"), foreign)
    await migrator_session.execute(text("INSERT INTO property(id,organization_id,name,street,zip_code,city,management_type)"
                                        " VALUES(:property,:org,'Fremdes Haus','','','','MIET')"), foreign)
    await migrator_session.commit()
    async with get_session_factory()() as db, db.begin():
        await set_tenant_context(db, scope_seed["org_a_id"])
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(scope_seed["user_a_admin_id"])})
        wanted = {("property", foreign["property"])}
        assert await record_names(db, scope_seed["org_a_id"], wanted) == {}
        assert await record_names(db, foreign["org"], wanted) == {}


async def test_every_kind_of_a_stand_has_a_naming_rule_that_runs(scope_seed, migrator_session):
    await migrator_session.commit()
    source = await read_value("SELECT string_agg(pg_get_functiondef(oid),'') FROM pg_proc WHERE proname LIKE 'access_coverage_manifest%'", {})
    kinds = set(re.findall(r"SELECT '([a-z_]+)'::text kind,\s*r\.id resource_id", source)
                + re.findall(r"'kind','([a-z_]+)','resource_id'", source))
    assert len(kinds) > 40 and NAMED_BY_THE_PAGE | {"intake_original"} <= kinds
    assert not [kind for kind in kinds - NAMED_BY_THE_PAGE if kind not in BELONGS_TO and _named(kind) is None]
    async with get_session_factory()() as db, db.begin():
        await set_tenant_context(db, scope_seed["org_a_id"])
        await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(scope_seed["user_a_admin_id"])})
        # One run of each rule: a wrong column or a table this role cannot read raises here.
        assert await record_names(db, scope_seed["org_a_id"], {(kind, uuid.uuid4()) for kind in kinds - NAMED_BY_THE_PAGE}) == {}
