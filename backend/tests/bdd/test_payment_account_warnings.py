"""Account-type plausibility checks through the real payment and bank APIs."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import bank_account, create, rental

scenarios(str(Path(__file__).resolve().parents[3] / "features/payment_account_warnings.feature"))

DEPOSIT_WARNING = "DEPOSIT_ACCOUNT_TYPE_MISMATCH"


@given("a rental agreement with a deposit of 1500 euros, a current account and a deposit account")
def payment_accounts(world, seed_data):
    rental(world, seed_data, deposit="1500.00")
    world.data["accounts"] = {"current": bank_account(world), "deposit": bank_account(world, deposit=True)}


def deposit_target(world):
    return {"payment_type": "KAUTION", "tenant_profile_id": world.data["tenants"][0]["id"],
            "lease_agreement_id": world.data["leases"][0]["id"], "period_year": 2026, "period_month": 3}


@when(parsers.parse("the manager saves a deposit of 1500 euros on the {account} account"))
def save_deposit(world, account):
    saved = create(world, "/api/payments", {**deposit_target(world),
        "bank_account_id": world.data["accounts"][account]["id"], "amount": "1500.00",
        "value_date": "2026-03-02", "direction": "IN"})
    world.data["draft_id"] = saved["id"]


@when("the manager books the saved deposit")
def book_deposit(world):
    response = world.act("POST", f"/api/payments/{world.data['draft_id']}/book")
    assert response.status_code == 200, world.describe_response()


@then(parsers.re(r"the deposit is (?P<status>saved|booked) (?P<expectation>with the|without an) account type warning"))
def deposit_outcome(world, status, expectation):
    payment = world.response.json()
    assert (payment["status"], Decimal(payment["amount"])) == (
        "draft" if status == "saved" else "booked", Decimal("1500.00"))
    warning = DEPOSIT_WARNING if expectation == "with the" else None
    assert payment.get("account_type_warning") == warning


def import_receipt(world, account_id, purpose):
    content = ("Buchungstag;Wertstellung;Betrag;Name;Verwendungszweck\n"
               f"03.03.2026;03.03.2026;1600,00;Ada Synthetisch;{purpose}\n").encode()
    response = world.act("POST", f"/api/bank-accounts/{account_id}/imports", params={"dry_run": "false"},
        files={"file": ("receipt.csv", content, "text/csv")})
    assert response.status_code == 200, world.describe_response()
    return next(row for row in world.look(world.actor, f"/api/bank-accounts/{account_id}/transactions").json()["items"]
                if row["purpose"] == purpose)


@when(parsers.parse("the manager assigns a bank receipt on the {account} account to a deposit and rent"))
def assign_receipt(world, account):
    transaction = import_receipt(world, world.data["accounts"][account]["id"], "Kaution und Miete")
    target = deposit_target(world)
    response = world.act("POST", f"/api/bank-transactions/{transaction['id']}/assign", json={"lines": [
        {**target, "amount": "1500.00"}, {**target, "payment_type": "KALTMIETE", "amount": "100.00"}]})
    assert response.status_code == 200, world.describe_response()


def assert_assignment(world, warning):
    result = world.response.json()
    assert result["status"] == "ZUGEORDNET"
    assert [(row["payment_type"], Decimal(row["amount"]), row["status"], row.get("account_type_warning"))
            for row in result["payments"]] == [
        ("KAUTION", Decimal("1500.00"), "booked", warning),
        ("KALTMIETE", Decimal("100.00"), "booked", None),
    ]


@then("the bank receipt is assigned and only its deposit carries the account type warning")
def assigned_with_warning(world):
    assert_assignment(world, DEPOSIT_WARNING)


@then("the bank receipt is assigned and neither payment carries an account type warning")
def assigned_without_warning(world):
    assert_assignment(world, None)

@given("a homeowners' association with a current account and a reserve account", target_fixture="reserve")
def reserve_accounts(world, seed_data):
    from tests.bdd.test_maintenance_reserve_ledger import reserve_correction_property

    return reserve_correction_property(world, seed_data)


@when(parsers.parse("the manager saves a {payment} of 40 euros on the current account"))
def save_reserve_payment(world, reserve, payment):
    withdrawal = payment == "reserve withdrawal"
    create(world, "/api/payments", {"bank_account_id": reserve["bank_giro"], "amount": "40.00",
        "value_date": "2025-06-03", "direction": "OUT" if withdrawal else "IN",
        "payment_type": "RUECKLAGENENTNAHME" if withdrawal else "RUECKLAGENANTEIL",
        **({} if withdrawal else {"owner_profile_id": reserve["owner_a"]})})


@then("the reserve payment is saved with the account type warning")
def saved_reserve_payment(world):
    payment = world.response.json()
    assert (payment["status"], Decimal(payment["amount"])) == ("draft", Decimal("40.00"))
    assert payment.get("account_type_warning") == "RESERVE_ACCOUNT_TYPE_MISMATCH"
