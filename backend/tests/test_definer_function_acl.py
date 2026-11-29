"""Who may execute the SECURITY DEFINER functions of the `public` schema (issue #719, revision 0211).

A definer function runs with its owner's rights and, in this schema, with row security off. A role that may execute a
definer *trigger* function can attach it to a temporary table of its own (the runtime role has the TEMP privilege) and
feed it rows that name another organization's ids: the function looks the rows up across organizations and its pass or
refusal is a yes or no for every guess. A trigger fires without the table's owner or the caller holding EXECUTE, and a
trigger function cannot be called directly ("trigger functions can only be called as triggers"), so the only thing the
privilege buys for such a function is that probe. The rules below therefore have no allow-list:

* no definer function in `public` is executable by PUBLIC (the default of `CREATE FUNCTION`, which a revision has to
  revoke explicitly; `CREATE OR REPLACE` keeps the ACL, a `DROP` and `CREATE` resets it);
* no definer *trigger* function in `public` is executable by a runtime role (`app_rw`, `app_worker` which inherits it,
  `app_review`).

The other definer functions that `app_rw` executes are the runtime's database API, each one granted by name by the
revision that introduced it; which of them the application actually calls is not decided here.
"""
import importlib
import uuid

import pytest
from sqlalchemy import text

from tests.test_m6_zahlungen import m6_seed as m6_seed  # noqa: F401  (organization A's rows the probes name)

RUNTIME_ROLES = ("app_rw", "app_worker", "app_review")
REVISION = "migrations.versions.0211_definer_trigger_functions_closed"

_EXECUTABLE_DEFINER_FUNCTIONS = text("""
    SELECT p.oid::regprocedure::text FROM pg_proc p
    WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
      AND (:triggers_only IS FALSE OR p.prorettype IN ('trigger'::regtype, 'event_trigger'::regtype))
      AND has_function_privilege(:role, p.oid, 'EXECUTE')
    ORDER BY 1""")

# Who may execute a function, whichever way its ACL is stored: REVOKE then GRANT stores an explicit ACL equal to the
# owner's default instead of NULL, so the grantees (not proacl::text) are what a downgrade has to restore.
_EXECUTORS = """
    SELECT array_agg(CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END)
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
    WHERE p.oid = '{signature}'::regprocedure AND a.privilege_type = 'EXECUTE'"""


@pytest.mark.asyncio
async def test_no_definer_function_is_executable_by_public(migrator_session):
    rows = await migrator_session.execute(_EXECUTABLE_DEFINER_FUNCTIONS, {"role": "public", "triggers_only": False})
    assert rows.scalars().all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", RUNTIME_ROLES)
async def test_no_definer_trigger_function_is_executable_by_a_runtime_role(migrator_session, role):
    rows = await migrator_session.execute(_EXECUTABLE_DEFINER_FUNCTIONS, {"role": role, "triggers_only": True})
    assert rows.scalars().all() == []


# ---------------------------------------------------------------------------
# The probe: as the runtime role under organization B, attach the function to a temporary table and name organization
# A's rows. Before 0211 the answer is "accepted" for a row that exists in A and a refusal for a guess; after it the
# trigger cannot be created at all, for the real row and the guess alike (SQLSTATE 42501, insufficient privilege).
# ---------------------------------------------------------------------------
async def _sqlstate(session, statements):
    """"accepted" when every statement runs, else the SQLSTATE of the first refusal; the work is rolled back."""
    try:
        async with session.begin_nested() as work:
            try:
                for statement, params in statements:
                    await session.execute(text(statement), params)
            finally:
                await work.rollback()
        return "accepted"
    except Exception as exc:  # noqa: BLE001 - the state code is the answer
        return getattr(getattr(exc, "orig", None), "sqlstate", repr(exc))


async def _become_runtime_role_of(session, organization_id, user_id):
    await session.execute(text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(organization_id)})
    await session.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": str(user_id)})
    await session.execute(text("SET LOCAL ROLE app_rw"))


def _probe_reserve_ledger(m6_seed, run, user):
    def attempt(run_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.reserve_ledger_entry INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            ("CREATE TRIGGER probe BEFORE INSERT ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.guard_reserve_ledger()", {}),
            # An opening balance for organization A's draft period: accepted only if (A, run) is such a period.
            ("INSERT INTO acl_probe (organization_id, property_id, settlement_run_id, entry_date, component, amount, "
             "reason, created_by) VALUES (:org, :property, :run, '2025-06-01', 'OPENING', 100, 'probe', :user)",
             {"org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"]), "run": str(run_id),
              "user": str(user)}),
        ]
    return attempt(run), attempt(uuid.uuid4())


def _probe_reserve_payment_evidence(m6_seed, transaction):
    def attempt(transaction_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.payment INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            # A draft payout bound to a bank movement: its release passes only if (A, movement) is a new movement.
            ("INSERT INTO acl_probe (id, organization_id, bank_account_id, property_id, direction, amount, value_date, "
             "payment_type, status, bank_transaction_id) VALUES (:id, :org, :account, :property, 'OUT', 10, "
             "'2025-06-01', 'RUECKLAGENENTNAHME', 'draft', :transaction)",
             {"id": str(uuid.uuid4()), "org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]),
              "property": str(m6_seed["prop_a"]), "transaction": str(transaction_id)}),
            ("CREATE TRIGGER probe BEFORE UPDATE ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.guard_reserve_payment_evidence()", {}),
            ("UPDATE acl_probe SET cancelled_at = now()", {}),
        ]
    return attempt(transaction), attempt(uuid.uuid4())


def _probe_sepa_identity(m6_seed, tenant):
    def attempt(tenant_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.sepa_mandate INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            ("CREATE TRIGGER probe BEFORE INSERT ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.sepa_identity_guard()", {}),
            # A mandate of one of organization A's tenants on its property's account: accepted only if it exists.
            ("INSERT INTO acl_probe (organization_id, bank_account_id, tenant_profile_id, creditor_id, reference, "
             "signed_on, sequence_type, debtor_country, source_fingerprint, original_reference) VALUES "
             "(:org, :account, :tenant, 'DE00ZZZ00000000000', 'probe', '2025-06-01', 'RCUR', 'DE', 'probe', 'probe')",
             {"org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]), "tenant": str(tenant_id)}),
        ]
    return attempt(tenant), attempt(uuid.uuid4())


@pytest.mark.asyncio
@pytest.mark.parametrize("function", ["guard_reserve_ledger", "guard_reserve_payment_evidence", "sepa_identity_guard"])
async def test_the_runtime_role_cannot_use_a_definer_trigger_function_to_probe_another_organization(
    migrator_session, m6_seed, function,
):
    """As organization B, attaching the function to a temp table must not tell what organization A's rows are."""
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        # Organization A's rows, written by the owner and read by the function in this transaction.
        run, transaction = uuid.uuid4(), uuid.uuid4()
        await session.execute(text(
            "INSERT INTO settlement_run (id, organization_id, property_id, run_type, period_start, period_end, status, "
            "engine_version, advance_payments_source) VALUES (:id, :org, :property, 'VERMOEGENSBERICHT', "
            "'2025-01-01', '2025-12-31', 'draft', 'test', 'MANUAL')"),
            {"id": str(run), "org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"])})
        await session.execute(text(
            "INSERT INTO bank_transaction (id, organization_id, bank_account_id, booking_date, value_date, amount, "
            "import_hash, status) VALUES (:id, :org, :account, '2025-06-01', '2025-06-01', 1, :hash, 'NEU')"),
            {"id": str(transaction), "org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]),
             "hash": uuid.uuid4().hex})
        user = m6_seed["user_b_admin_id"]
        real, guess = {
            "guard_reserve_ledger": lambda: _probe_reserve_ledger(m6_seed, run, user),
            "guard_reserve_payment_evidence": lambda: _probe_reserve_payment_evidence(m6_seed, transaction),
            "sepa_identity_guard": lambda: _probe_sepa_identity(m6_seed, m6_seed["tenant"]),
        }[function]()
        await _become_runtime_role_of(session, m6_seed["org_b_id"], user)
        # Insufficient privilege (42501) for the real row and for a guess alike: no pass-or-refuse oracle.
        assert [await _sqlstate(session, real), await _sqlstate(session, guess)] == ["42501", "42501"]
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("function", ["guard_reserve_ledger", "guard_reserve_payment_evidence", "sepa_identity_guard"])
async def test_revision_0211_revokes_execute_and_its_downgrade_restores_the_previous_acl(migrator_session, function):
    migration = importlib.import_module(REVISION)
    session = migrator_session
    signature = f"public.{function}()"
    executors = text(_EXECUTORS.format(signature=signature))
    savepoint = await session.begin_nested()
    try:
        assert sorted((await session.execute(executors)).scalar_one()) == ["app_migrator"]
        await session.run_sync(lambda sync: _run(migration.downgrade, sync))
        previous = sorted((await session.execute(executors)).scalar_one())
        # 0149 left the default ACL (EXECUTE for PUBLIC); 0133 granted the SEPA guard to the runtime role by name.
        assert previous == (["app_migrator", "app_rw"] if function == "sepa_identity_guard" else ["PUBLIC", "app_migrator"])
        await session.run_sync(lambda sync: _run(migration.upgrade, sync))
        assert sorted((await session.execute(executors)).scalar_one()) == ["app_migrator"]
    finally:
        await savepoint.rollback()


def _run(step, sync_session):
    """Run a revision's upgrade() or downgrade() on the session's connection."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with Operations.context(MigrationContext.configure(sync_session.connection())):
        step()


@pytest.mark.asyncio
async def test_the_triggers_still_fire_for_the_runtime_role_without_execute(migrator_session, m6_seed):
    """A trigger fires without the caller's EXECUTE right: the guards keep refusing as `app_rw`."""
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        user = m6_seed["user_a_admin_id"]
        await _become_runtime_role_of(session, m6_seed["org_a_id"], user)
        assert not (await session.execute(text(
            "SELECT bool_or(has_function_privilege('app_rw', p.oid, 'EXECUTE')) FROM pg_proc p "
            "WHERE p.proname IN ('guard_reserve_ledger', 'guard_reserve_payment_evidence', 'sepa_identity_guard')"
        ))).scalar_one()
        # A reserve entry for a period that does not exist is refused by guard_reserve_ledger on the real table.
        refused = await _sqlstate(session, [(
            "INSERT INTO reserve_ledger_entry (organization_id, property_id, settlement_run_id, entry_date, component, "
            "amount, reason, created_by) VALUES (:org, :property, :run, '2025-06-01', 'OPENING', 100, 'probe', :user)",
            {"org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"]), "run": str(uuid.uuid4()),
             "user": str(user)})])
        assert refused == "23514"
    finally:
        await savepoint.rollback()
