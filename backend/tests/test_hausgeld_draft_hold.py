"""Class guard of #1126 (review rounds 1 and 2 of PR #1175): what a Hausgeld draft holds in the booking form.

Two rules used to disagree: what the form holds because of a draft, and what the unit account counts once that draft is
booked. Each disagreement sent the user from the refusal into a second booking of one receipt. The one rule:

    A draft holds a unit's month in the booking form only when booking it would count for that month in the unit account,
    that is, when its payer owes that month for that unit, for a draft that names the unit and for one that names none.
    The month a draft stands for is its period month when year and month are both filled, otherwise its value-date month.

This module walks the whole table of draft states. For a state in which the form holds a month because of a draft it
follows every way out that the refusal sentence names (book the draft / enter month and year, then book / discard it and
book the month in the form) and asserts by hand figures that the month is paid exactly once and no second position can
be booked; for a state in which the form holds nothing it asserts that booking the month is accepted and that booking the
draft afterwards does not change the month's Ist. The expected columns are written by hand from the rule and the world
below, never computed from the implementation.

The world, plan 2026 of 12.000,00 EUR by MEA (1000), Hausgeld due on the 1st, bank account of the property:

    unit 1 (MEA 300, 300,00 EUR a month): Anna from 2020.
    unit 2 (MEA 400, 400,00 EUR a month): Karl until 30.06.2026, Lena 01.07. to 31.10.2026, Max from 01.11.2026.
    unit 3 (MEA 200, 200,00 EUR a month): Mia and Nils from 2020, 50 : 50 (100,00 EUR each).
    unit 4 (MEA 100, 100,00 EUR a month): Nils from 2020 (Nils owns two units).
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import pytest

from tests.financial_coverage_helpers import attest_fixture

PLAN = "/api/economic-plans/{plan}/hausgeld-booking"
SOLL = {"1": 300, "2": 400, "3": 200, "4": 100}  # EUR a month, every month of 2026
NAMED_UNIT = {"anna": "1", "karl": "2", "lena": "2", "max": "2", "mia": "3", "nils": "3"}  # the unit a payer's draft names

# The five periods of a draft, dated 05.09.2026 (the dimension "period"):
# period year, period month, value date, the month the draft stands for (its period month when year and month are both
# filled, otherwise the month of its value date).
PERIODS = {
    "month and year": (2026, 9, "2026-09-05", 9),
    "month and year of another month than the value date": (2026, 8, "2026-09-05", 8),  # August paid on 5 September
    "no period": (None, None, "2026-09-05", 9),
    "year only": (2026, None, "2026-09-05", 9),
    "month only": (None, 8, "2026-09-05", 9),  # a lone month is not read: the value date decides, September
}

# The table, by hand. (payer, the draft names the unit or none) -> (amount of the draft, {month the draft stands for:
# {unit: EUR that the draft gives that unit once booked}}); the units listed are the units whose month the draft holds,
# {} is: the draft holds nothing. August and September are both owed in full by whoever owns the unit on 01.08. / 01.09.
#   Lena owns unit 2 in August and September: a draft of 400,00 EUR settles that month of unit 2 (named or not).
#   Karl owned unit 2 until 30.06. and Max buys it on 01.11.: neither owes August or September.
#   Mia owns half of unit 3 (100,00 EUR) and pays all of it, 200,00 EUR, the full amount of the unit's claim; named or not,
#   the whole draft goes to unit 3 (the only unit she holds).
#   Nils owns the other half of unit 3 and unit 4: named, 200,00 EUR go to unit 3; unnamed, the 200,00 EUR are weighed by
#   his own Soll (100,00 EUR on unit 3, 100,00 EUR on unit 4): 100,00 EUR to each, so unit 3's month stays open with 100,00.
#   Anna owns unit 1 only: her draft of 300,00 EUR settles unit 1 and holds nothing of unit 2.
HELD = {
    ("lena", "unit"): (400, {9: {"2": 400}, 8: {"2": 400}}),
    ("lena", "none"): (400, {9: {"2": 400}, 8: {"2": 400}}),
    ("karl", "unit"): (400, {9: {}, 8: {}}),
    ("karl", "none"): (400, {9: {}, 8: {}}),
    ("max", "unit"): (400, {9: {}, 8: {}}),
    ("max", "none"): (400, {9: {}, 8: {}}),
    ("mia", "unit"): (200, {9: {"3": 200}, 8: {"3": 200}}),
    ("mia", "none"): (200, {9: {"3": 200}, 8: {"3": 200}}),
    ("nils", "unit"): (200, {9: {"3": 200}, 8: {"3": 200}}),
    ("nils", "none"): (200, {9: {"3": 100, "4": 100}, 8: {"3": 100, "4": 100}}),
    ("anna", "unit"): (300, {9: {"1": 300}, 8: {"1": 300}}),
    ("anna", "none"): (300, {9: {"1": 300}, 8: {"1": 300}}),
}
# Who books the month in the form where the draft holds nothing: the owner of unit 2 in that month (Lena in August and
# September, Karl in May and June), and the unit and month that are looked at.
PROBE = {  # (payer, names) -> (unit, booker); the month is the one the draft stands for
    ("karl", "unit"): ("2", "lena"), ("karl", "none"): ("2", "lena"),
    ("max", "unit"): ("2", "lena"), ("max", "none"): ("2", "lena"),
}

# States in which the payer owes one of the two dates and not the other (the draft's period month against its value
# date), written out: (id, payer, names, period year, period month, value date, month it stands for, held, probe).
#   Karl pays June late: 400,00 EUR dated 05.07. for 06/2026 (he owned unit 2 until 30.06.): holds June of unit 2.
#   Lena pays May (Karl's month) in advance: dated 05.05. for 05/2026: holds nothing; Karl books May.
#   Karl's 400,00 EUR dated 29.06. for 09/2026 (he owned unit 2 on the date, not in September): holds nothing.
#   Lena's draft without a unit dated 05.07. for 06/2026 (she owns unit 2 on the date, not in June): holds nothing.
CROSS = [
    ("karl-pays-june-late", "karl", "unit", 2026, 6, "2026-07-05", 6, {"2": 400}, None),
    ("lena-pays-may-in-advance", "lena", "unit", 2026, 5, "2026-05-05", 5, {}, ("2", "karl")),
    ("karl-pays-september-on-29-june", "karl", "unit", 2026, 9, "2026-06-29", 9, {}, ("2", "lena")),
    ("lena-pays-june-on-5-july-without-a-unit", "lena", "none", 2026, 6, "2026-07-05", 6, {}, ("2", "karl")),
]


class Case(NamedTuple):
    id: str
    payer: str
    names: str  # "unit": the draft names the unit of NAMED_UNIT; "none": it names no unit
    amount: int
    period_year: int | None
    period_month: int | None
    value_date: str
    stands_for: int  # the month the draft stands for
    held: dict[str, int]  # {unit: EUR the draft gives it once booked} of the units whose month it holds; {}: nothing
    probe: tuple[str, str] | None  # where it holds nothing: (unit, the owner who books that month in the form)


def _cases() -> list[Case]:
    cases = []
    for (payer, names), (amount, by_month) in HELD.items():
        for period, (year, month, value_date, stands_for) in PERIODS.items():
            held = by_month[stands_for]
            cases.append(Case(f"{payer}-{names}-{period.replace(' ', '_')}", payer, names, amount, year, month, value_date,
                              stands_for, held, None if held else PROBE[payer, names]))
    for key, payer, names, year, month, value_date, stands_for, held, probe in CROSS:
        cases.append(Case(key, payer, names, HELD[payer, names][0], year, month, value_date, stands_for, held, probe))
    return cases


def _ways(case: Case) -> list[str]:
    """The ways out of a held month that the refusal sentence names: a draft with a month says "buchen oder verwerfen", one
    without says "Monat und Jahr eintragen und buchen" or "verwerfen und den Monat hier buchen"."""
    if not case.held:
        return ["book the month, then the draft"]
    if case.period_year is not None and case.period_month is not None:
        return ["book the draft", "discard the draft"]
    return ["enter month and year, then book the draft", "discard the draft"]


CASES = [pytest.param(case, way, id=f"{case.id}--{way.replace(' ', '_').replace(',', '')}")
         for case in _cases() for way in _ways(case)]


async def _create(client, path, body):
    response = await client.post(path, json=body)
    assert response.status_code == 201, f"{path}: {response.text}"
    return response.json()


async def _world(client):
    prop = await _create(client, "/api/properties", {"name": "Gartenstraße 5", "management_type": "WEG", "mea_denominator": 1000})
    units = {number: await _create(client, "/api/units", {"property_id": prop["id"], "number": number, "usage_type": "WOHNUNG",
        "mea": mea, "area": "70"}) for number, mea in (("1", "300"), ("2", "400"), ("3", "200"), ("4", "100"))}
    owners = {}
    for key, first, last in (("anna", "Anna", "Albers"), ("karl", "Karl", "Weiß"), ("lena", "Lena", "Roth"),
                             ("max", "Max", "Neumann"), ("mia", "Mia", "Nowak"), ("nils", "Nils", "Nowak")):
        person = await _create(client, "/api/persons", {"first_name": first, "last_name": last})
        owners[key] = (await _create(client, "/api/owner-profiles", {"person_id": person["id"]}))["id"]
    for unit, owner, valid_from, valid_to, share in (
        ("1", "anna", "2020-01-01", None, None), ("2", "karl", "2020-01-01", "2026-06-30", None),
        ("2", "lena", "2026-07-01", "2026-10-31", None), ("2", "max", "2026-11-01", None, None),
        ("3", "mia", "2020-01-01", None, "50"), ("3", "nils", "2020-01-01", None, "50"), ("4", "nils", "2020-01-01", None, None),
    ):
        await _create(client, "/api/ownership", {"unit_id": units[unit]["id"], "owner_profile_id": owners[owner],
            "valid_from": valid_from, **({"valid_to": valid_to} if valid_to else {}), **({"mea_share": share} if share else {})})
    account = await _create(client, "/api/bank-accounts", {"property_id": prop["id"], "account_type": "LAUFEND",
        "iban": "DE89370400440532013000", "label": "Hausgeldkonto"})
    plan = await _create(client, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026,
        "period_start": "2026-01-01", "period_end": "2026-12-31", "monthly_due_day": 1})
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "12000.00"}],
              "reserve_contribution_total": "0.00"}
    await attest_fixture(client, "economic_plan", plan["id"], inputs)
    answer = await client.post(f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, answer.text
    return {"units": units, "owners": owners, "account": account["id"], "plan": plan["id"]}


def _eur(amount: int) -> str:
    return f"{amount}.00"


async def _offer(client, world):
    """The offered rows by (unit number, month)."""
    response = await client.get(PLAN.format(plan=world["plan"]))
    assert response.status_code == 200, response.text
    numbers = {unit["id"]: number for number, unit in world["units"].items()}
    return {(numbers[row["unit_id"]], row["period_month"]): row for row in response.json()}


async def _book_in_form(client, world, rows, booker):
    """`booker` books the given (unit, month) rows at the amount and on the value date the form offers."""
    offer = await _offer(client, world)
    return await client.post(PLAN.format(plan=world["plan"]), json={"bank_account_id": world["account"], "rows": [{
        "unit_id": world["units"][unit]["id"], "owner_profile_id": world["owners"][booker], "period_year": 2026,
        "period_month": month, "amount": offer[unit, month]["amount"], "value_date": offer[unit, month]["value_date"]}
        for unit, month in rows]})


async def _items(client, world, unit, month):
    """The items of the unit's account in a month as (Soll, Ist, open), sorted: the claim and any position without a claim."""
    response = await client.get(f"/api/payments/mietkonto/unit/{world['units'][unit]['id']}", params={
        "period_start": "2026-01-01", "period_end": "2026-12-31", "economic_plan_id": world["plan"]})
    assert response.status_code == 200, response.text
    return sorted((item["soll"], item["ist"], item["open_amount"]) for item in response.json()["open_items"]
                  if item["period_month"] == month)


async def _booked_total(client, world) -> Decimal:
    response = await client.get("/api/payments", params={"bank_account_id": world["account"], "status": "booked"})
    assert response.status_code == 200, response.text
    return sum((Decimal(p["amount"]) for p in response.json()
                if p["payment_type"] == "HAUSGELD_VORSCHUSS" and p["direction"] == "IN"), Decimal("0.00"))


def _sentence(case: Case, unit: str) -> str:
    """The refusal of a held month: for a draft that names its month the whole sentence (S1), for one that does not its
    beginning (S2, pinned in full by the tests of `TestHausgeldBookingDraft`)."""
    start = f"Für Einheit {unit} gibt es zum Monat {case.stands_for:02d}/2026 "
    if case.period_year is not None and case.period_month is not None:
        return start + ("bereits einen Zahlungsentwurf. Bitte buchen oder verwerfen Sie ihn unter „Zahlungen“, "
                        "bevor Sie den Monat hier buchen.")
    return start + "einen Zahlungsentwurf ohne Monat:"


class TestADraftHoldsAMonthOnlyWhereBookingItCountsForTheMonth:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("case", "way"), CASES)
    async def test_the_table_of_draft_states(self, client_a_admin, case, way):
        client, held, stands_for = client_a_admin, case.held, case.stands_for
        world = await _world(client)
        draft = await _create(client, "/api/payments", {
            "bank_account_id": world["account"], "direction": "IN", "amount": _eur(case.amount), "value_date": case.value_date,
            "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": world["owners"][case.payer],
            **({"unit_id": world["units"][NAMED_UNIT[case.payer]]["id"]} if case.names == "unit" else {}),
            **({"period_year": case.period_year} if case.period_year is not None else {}),
            **({"period_month": case.period_month} if case.period_month is not None else {})})
        assert draft["status"] == "draft"

        # What the form holds: exactly the months of `held`, nothing else.
        offer = await _offer(client, world)
        assert {key for key, row in offer.items() if row["draft"]} == {(unit, stands_for) for unit in held}
        assert not any(row["booked"] for row in offer.values())

        if not held:
            # The draft holds nothing: the owner of the month books it in the form, and booking the draft later does not
            # change the month's Ist (its money stands as the payer's own position, never as a payment of the month).
            unit, booker = case.probe
            booked = await _book_in_form(client, world, [(unit, stands_for)], booker)
            assert booked.status_code == 201, booked.text
            assert (await client.post(f"/api/payments/{draft['id']}/book")).status_code == 200
            claim = [item for item in await _items(client, world, unit, stands_for) if item[0] != "0.00"]
            assert claim == [(_eur(SOLL[unit]), _eur(SOLL[unit]), "0.00")]
            assert (await _offer(client, world))[unit, stands_for]["booked"] is True
            again = await _book_in_form(client, world, [(unit, stands_for)], booker)
            assert again.status_code == 409 and again.json()["detail"]["code"] == "HAUSGELD_MONTH_BOOKED", again.text
            return

        # The refusal of every held month carries the sentence of its kind; it books nothing.
        for unit in held:
            refused = await _book_in_form(client, world, [(unit, stands_for)], case.payer)
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["code"] == "HAUSGELD_MONTH_DRAFT"
            message, sentence = refused.json()["detail"]["message"], _sentence(case, unit)
            assert message == sentence if case.period_year is not None and case.period_month is not None \
                else message.startswith(sentence), message
        assert await _booked_total(client, world) == Decimal("0.00")

        if way == "discard the draft":
            assert (await client.delete(f"/api/payments/{draft['id']}")).status_code == 204
            offer = await _offer(client, world)
            assert not any(row["draft"] or row["booked"] for row in offer.values())
            assert {unit: offer[unit, stands_for]["amount"] for unit in held} == {unit: _eur(SOLL[unit]) for unit in held}
            done = await _book_in_form(client, world, [(unit, stands_for) for unit in held], case.payer)
            assert done.status_code == 201, done.text
        else:
            if way.startswith("enter month and year"):
                edited = await client.patch(f"/api/payments/{draft['id']}", json={"period_year": 2026, "period_month": stands_for})
                assert edited.status_code == 200, edited.text
            assert (await client.post(f"/api/payments/{draft['id']}/book")).status_code == 200
            offer = await _offer(client, world)
            for unit, credit in held.items():
                row = offer[unit, stands_for]
                assert await _items(client, world, unit, stands_for) == [(_eur(SOLL[unit]), _eur(credit), _eur(SOLL[unit] - credit))]
                assert (row["draft"], row["booked"], row["amount"]) == (
                    False, credit == SOLL[unit], _eur(SOLL[unit] if credit == SOLL[unit] else SOLL[unit] - credit))
            rest = [(unit, stands_for) for unit, credit in held.items() if credit < SOLL[unit]]
            if rest:  # what the draft left open is offered with its open amount, and booked once
                done = await _book_in_form(client, world, rest, case.payer)
                assert done.status_code == 201, done.text

        # Whatever the way out, the month is paid exactly once: Ist = Soll, one claim item and no second position, and the
        # form refuses a second booking.
        for unit in held:
            assert await _items(client, world, unit, stands_for) == [(_eur(SOLL[unit]), _eur(SOLL[unit]), "0.00")]
            assert (await _offer(client, world))[unit, stands_for]["booked"] is True
            again = await _book_in_form(client, world, [(unit, stands_for)], case.payer)
            assert again.status_code == 409 and again.json()["detail"]["code"] == "HAUSGELD_MONTH_BOOKED", again.text
        assert await _booked_total(client, world) == Decimal(sum(SOLL[unit] for unit in held)), "one payment per month"

    @pytest.mark.asyncio
    async def test_a_payer_who_never_held_the_unit_cannot_name_it(self, client_a_admin):
        """The owner of another unit only (Anna owns unit 1): a draft naming unit 2 is refused where it is entered."""
        world = await _world(client_a_admin)
        response = await client_a_admin.post("/api/payments", json={
            "bank_account_id": world["account"], "direction": "IN", "amount": "400.00", "value_date": "2026-09-05",
            "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": world["owners"]["anna"],
            "unit_id": world["units"]["2"]["id"], "period_year": 2026, "period_month": 9})
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "payment_unit_not_owned"
