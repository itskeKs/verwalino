"""The unit an owner payment names is checked again when its draft is booked (#1154).

`require_payment_unit` (#1124) refuses a unit on create and on edit. A draft is stored before that, or around it (an
archive of an earlier release, a direct write), so booking, which freezes the unit for good, applies the same rule to the
stored values. The rule is one pure function, `payment_unit_refusal`; the organization import calls it on archive rows.

The rule has no date: the payer must hold or have held the unit at any time (an uncorrected ownership row), so a seller may
pay old arrears and the day a row starts or ends decides nothing. The DB tests store the offending rows with direct SQL,
because the API refuses them before they exist; they use the fixtures of `test_m6_zahlungen.py` (`unit_seed`).
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import create_engine, text

from app.services.payment_service import payment_unit_refusal
from tests.test_m6_zahlungen import (
    _PAYMENT_INSERT, NOT_ALLOWED, NOT_OWNED, SYNC_URL, WRONG_PROPERTY, _draft, _payment_row, m6_seed as m6_seed,  # noqa: F401
    unit_seed as unit_seed,  # noqa: F401
)

PROPERTY, OTHER_PROPERTY = uuid.uuid4(), uuid.uuid4()
OWNER = uuid.uuid4()


@pytest.mark.no_db
@pytest.mark.parametrize("payment_type, owner, unit_property, held, refusal", [
    # An owner payment of a payer who holds or held the unit, in the payment's property: accepted.
    ("HAUSGELD_VORSCHUSS", OWNER, PROPERTY, True, None),
    ("RUECKLAGENANTEIL", OWNER, PROPERTY, True, None),
    ("SONDERZAHLUNG", OWNER, PROPERTY, True, None),
    ("NACHZAHLUNG", OWNER, PROPERTY, True, None),
    # No owner claim: refused whatever else is true. A tenant type, a reserve withdrawal, an owner type without its owner.
    ("KALTMIETE", OWNER, PROPERTY, True, NOT_ALLOWED),
    ("KAUTION", None, PROPERTY, True, NOT_ALLOWED),
    ("NK_VORAUSZAHLUNG", None, PROPERTY, True, NOT_ALLOWED),
    ("RUECKLAGENENTNAHME", None, PROPERTY, True, NOT_ALLOWED),
    ("NACHZAHLUNG", None, PROPERTY, True, NOT_ALLOWED),
    ("HAUSGELD_VORSCHUSS", None, PROPERTY, True, NOT_ALLOWED),
    # Another property than the payment's, then a payer who never held the unit; the first failing check answers.
    ("HAUSGELD_VORSCHUSS", OWNER, OTHER_PROPERTY, True, WRONG_PROPERTY),
    ("HAUSGELD_VORSCHUSS", OWNER, OTHER_PROPERTY, False, WRONG_PROPERTY),
    ("KALTMIETE", OWNER, OTHER_PROPERTY, False, NOT_ALLOWED),
    ("HAUSGELD_VORSCHUSS", OWNER, PROPERTY, False, NOT_OWNED),
    ("NACHZAHLUNG", OWNER, PROPERTY, False, NOT_OWNED),
])
def test_the_rule_for_the_unit_an_owner_payment_names(payment_type, owner, unit_property, held, refusal):
    answer = payment_unit_refusal(payment_type=payment_type, owner_profile_id=owner, payment_property_id=PROPERTY,
                                  unit_property_id=unit_property, payer_held=held)
    assert answer is None if refusal is None else {"code": answer.code, "message": answer.message} == refusal


def _store(seed, **overrides) -> str:
    """Commit a draft Hausgeld payment of Olga (the payer of `unit_seed`) for March 2026 and return its id.

    `overrides` replace any column, so a test can store what the API would refuse: a unit the payer never held."""
    row = _draft(_payment_row(seed, **{
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": str(seed["owner"]), "tenant_profile_id": None,
        "lease_agreement_id": None, "period_year": 2026, "period_month": 3, "value_date": date(2026, 3, 2), **overrides}))
    engine = create_engine(SYNC_URL)
    try:
        with engine.begin() as connection:
            connection.execute(text(_PAYMENT_INSERT), row)
    finally:
        engine.dispose()
    return row["id"]


async def _booked_events(session, payment_id: str) -> int:
    return await session.scalar(text(
        "SELECT count(*) FROM audit_event WHERE entity_id = CAST(:id AS uuid) AND action = 'payment.booked'"), {"id": payment_id})


class TestBookingChecksTheUnitAgain:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("unit", ["unit_free", "unit_corrected"])
    async def test_a_draft_whose_payer_never_held_its_unit_is_refused_and_stays_a_draft(
        self, client_a_admin, migrator_session, unit_seed, unit,
    ):
        """No ownership row at all, and only a corrected one (a corrected row never counts)."""
        draft = _store(unit_seed, unit_id=str(unit_seed[unit]))
        response = await client_a_admin.post(f"/api/payments/{draft}/book")
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == NOT_OWNED
        stored = (await client_a_admin.get(f"/api/payments/{draft}")).json()
        assert (stored["status"], stored["booked_at"], stored["unit_id"]) == ("draft", None, str(unit_seed[unit]))
        assert await _booked_events(migrator_session, draft) == 0
        # The control: once the draft names a unit its payer held, the same booking is accepted and keeps that unit.
        assert (await client_a_admin.patch(f"/api/payments/{draft}", json={"unit_id": str(unit_seed["unit_a"])})).status_code == 200
        booked = await client_a_admin.post(f"/api/payments/{draft}/book")
        assert booked.status_code == 200, booked.text
        assert (booked.json()["status"], booked.json()["unit_id"]) == ("booked", str(unit_seed["unit_a"]))

    @pytest.mark.asyncio
    async def test_a_draft_of_a_type_without_an_owner_claim_that_names_a_unit_is_refused(
        self, client_a_admin, migrator_session, unit_seed,
    ):
        """A rent advance of a tenant names a unit: the database accepts it (the key only binds property and unit)."""
        draft = _store(unit_seed, payment_type="NK_VORAUSZAHLUNG", owner_profile_id=None,
                       tenant_profile_id=str(unit_seed["tenant"]), lease_agreement_id=str(unit_seed["lease"]),
                       period_year=2025, period_month=6, value_date=date(2025, 6, 1), unit_id=str(unit_seed["unit_a"]))
        response = await client_a_admin.post(f"/api/payments/{draft}/book")
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == NOT_ALLOWED
        assert (await client_a_admin.get(f"/api/payments/{draft}")).json()["status"] == "draft"
        assert await _booked_events(migrator_session, draft) == 0
        # The control: without the unit the same draft books, so the unit was the only reason.
        assert (await client_a_admin.patch(f"/api/payments/{draft}", json={"unit_id": None})).status_code == 200
        assert (await client_a_admin.post(f"/api/payments/{draft}/book")).status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.parametrize("payer", ["seller", "owner"])
    @pytest.mark.parametrize("value_date", [date(2024, 12, 31), date(2025, 1, 1), date(2026, 3, 2)])
    async def test_no_date_decides_a_seller_and_a_buyer_book_on_either_side_of_the_sale(
        self, client_a_admin, unit_seed, payer, value_date,
    ):
        """`unit_sold`: the seller held it until 31.12.2024 (stored exclusive 2025-01-01), Olga holds it from 1.1.2025.

        The payer held the unit at some time; the value date, also the day before a row starts and the day it ends, is
        not part of the rule, so a seller pays old arrears after the sale and a buyer may pay a period before it."""
        draft = _store(unit_seed, unit_id=str(unit_seed["unit_sold"]), owner_profile_id=str(unit_seed[payer]), value_date=value_date)
        booked = await client_a_admin.post(f"/api/payments/{draft}/book")
        assert booked.status_code == 200, booked.text
        assert booked.json()["unit_id"] == str(unit_seed["unit_sold"])

    @pytest.mark.asyncio
    async def test_a_payer_with_two_units_books_each_of_them_and_not_a_third(self, client_a_admin, unit_seed):
        """Olga holds `unit_a` and `unit_sold`; `unit_free` is nobody's. The seller holds only `unit_sold`."""
        for unit in ("unit_a", "unit_sold"):
            booked = await client_a_admin.post(f"/api/payments/{_store(unit_seed, unit_id=str(unit_seed[unit]))}/book")
            assert booked.status_code == 200, booked.text
        for payer, unit in (("owner", "unit_free"), ("seller", "unit_a")):
            refused = await client_a_admin.post(
                f"/api/payments/{_store(unit_seed, owner_profile_id=str(unit_seed[payer]), unit_id=str(unit_seed[unit]))}/book")
            assert refused.status_code == 422 and refused.json()["detail"] == NOT_OWNED, refused.text

    @pytest.mark.asyncio
    async def test_co_owners_of_one_unit_each_book_their_payment_for_it(self, client_a_admin, unit_seed):
        unit = uuid.uuid4()
        engine = create_engine(SYNC_URL)
        try:
            with engine.begin() as connection:
                connection.execute(text(
                    "INSERT INTO unit (id, organization_id, property_id, number, usage_type, area, heated_area, mea) "
                    "VALUES (:id, :org, :property, '7', 'WOHNUNG', 100, 100, 1000)"),
                    {"id": unit, "org": unit_seed["org_a_id"], "property": unit_seed["prop_a"]})
                for payer in ("owner", "seller"):
                    connection.execute(text(
                        "INSERT INTO ownership_history (id, organization_id, unit_id, owner_profile_id, valid_from, mea_share) "
                        "VALUES (:id, :org, :unit, :payer, '2020-01-01', 50)"),
                        {"id": uuid.uuid4(), "org": unit_seed["org_a_id"], "unit": unit, "payer": unit_seed[payer]})
        finally:
            engine.dispose()
        for payer in ("owner", "seller"):
            booked = await client_a_admin.post(
                f"/api/payments/{_store(unit_seed, owner_profile_id=str(unit_seed[payer]), unit_id=str(unit))}/book")
            assert booked.status_code == 200, booked.text
            assert booked.json()["unit_id"] == str(unit)

    @pytest.mark.asyncio
    async def test_a_draft_without_a_unit_books_as_before_and_names_none(self, client_a_admin, unit_seed):
        """No unit stated is neither a wrong unit nor zero: nothing is checked and nothing is named."""
        booked = await client_a_admin.post(f"/api/payments/{_store(unit_seed, owner_profile_id=str(unit_seed['seller']))}/book")
        assert booked.status_code == 200, booked.text
        assert booked.json()["unit_id"] is None

    @pytest.mark.asyncio
    async def test_a_booked_payment_naming_a_unit_its_payer_never_held_can_still_be_reversed(self, client_a_admin, unit_seed):
        """GoBD: a row that exists is neither rewritten nor shut out of its Storno; the Storno copies its unit."""
        original = _payment_row(unit_seed, payment_type="HAUSGELD_VORSCHUSS", owner_profile_id=str(unit_seed["owner"]),
                                tenant_profile_id=None, lease_agreement_id=None, period_year=2026, period_month=3,
                                value_date=date(2026, 3, 2), unit_id=str(unit_seed["unit_free"]))
        engine = create_engine(SYNC_URL)
        try:
            with engine.begin() as connection:
                connection.execute(text(_PAYMENT_INSERT), original)
        finally:
            engine.dispose()
        reversed_ = await client_a_admin.post(f"/api/payments/{original['id']}/reverse")
        assert reversed_.status_code == 201, reversed_.text
        assert (reversed_.json()["unit_id"], reversed_.json()["reverses_id"]) == (str(unit_seed["unit_free"]), original["id"])
        stored = (await client_a_admin.get(f"/api/payments/{original['id']}")).json()
        assert (stored["unit_id"], stored["status"], stored["reversed_by_id"]) == (
            str(unit_seed["unit_free"]), "booked", reversed_.json()["id"])
