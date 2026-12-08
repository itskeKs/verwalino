"""Class guard of #1126 (review rounds 1 and 2 of PR #1175): what a Hausgeld draft holds in the booking form.

Two rules used to disagree: what the form holds because of a draft, and what the unit account counts once that draft is
booked. Each disagreement sent the user from the refusal into a second booking of one receipt. The one rule:

    A draft holds a unit's month in the booking form only when booking it would count for that month in the unit account,
    that is, when its payer owes that month for that unit, for a draft that names the unit and for one that names none.
    The month a draft stands for is its period month when year and month are both filled, otherwise its value-date month.

This module walks the whole table of draft states, in two worlds (drafts that name their unit, drafts that name none) of
one request sequence each, so that it stays cheap: every state is a draft of its own on a cell (unit, month) of its own.
For a state in which the form holds a month because of a draft it asserts the refusal sentence and follows every way out
that the sentence names (book the draft / enter month and year, then book / discard it and book the month in the form),
and asserts by hand figures that the month is paid exactly once and no second position can be booked; for a state in which
the form holds nothing it asserts that booking the month is accepted and that booking the draft afterwards does not change
the month's Ist. The expected columns are written by hand from the rule and the world below, never computed from the
implementation.

The world, plan 2026 of 12.000,00 EUR by MEA (1000), Hausgeld due on the 1st, so that a unit owes its MEA in EUR a month.
Every owner below owns for the whole of 2026 except where a date is named:

    unit 1 (100,00 EUR): Anna.                                       Anna owns another unit only, as far as unit 2 goes.
    unit 2 (100,00 EUR): Lena.                                       The owner of the month.
    unit 3 (200,00 EUR): Mia and Nora, 50 : 50.                      A co-owner with a share.
    unit 4 (200,00 EUR): Nils and Olga, 50 : 50; unit 5 (100,00 EUR): Nils.   An owner of two units.
    unit 6 (100,00 EUR): Karl until 31.12.2025, Ute from 01.01.2026. A former owner.
    unit 7 (100,00 EUR): Vera until 31.12.2026, Max from 01.01.2027. A future owner.
    unit 8 (100,00 EUR): Tom until 30.06.2026, Uwe from 01.07.2026.  The transfer within the year.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import pytest

from tests.financial_coverage_helpers import attest_fixture

PLAN = "/api/economic-plans/{plan}/hausgeld-booking"
MEA = {"1": 100, "2": 100, "3": 200, "4": 200, "5": 100, "6": 100, "7": 100, "8": 100}
SOLL = MEA  # EUR a month: 12.000,00 EUR by MEA 1000 over twelve months
OWNERSHIP = [  # unit, owner, valid from, valid to, share
    ("1", "anna", "2020-01-01", None, None),
    ("2", "lena", "2020-01-01", None, None),
    ("3", "mia", "2020-01-01", None, "50"), ("3", "nora", "2020-01-01", None, "50"),
    ("4", "nils", "2020-01-01", None, "50"), ("4", "olga", "2020-01-01", None, "50"),
    ("5", "nils", "2020-01-01", None, None),
    ("6", "karl", "2020-01-01", "2025-12-31", None), ("6", "ute", "2026-01-01", None, None),
    ("7", "vera", "2020-01-01", "2026-12-31", None), ("7", "max", "2027-01-01", None, None),
    ("8", "tom", "2020-01-01", "2026-06-30", None), ("8", "uwe", "2026-07-01", None, None),
]
UNIT_OF = {"anna": "1", "lena": "2", "mia": "3", "nils": "4", "karl": "6", "max": "7", "tom": "8", "uwe": "8"}  # a draft names

# The five periods of a draft (the dimension "period"): name -> (period year, period month, the month the draft stands for).
# A draft stands for its period month when year and month are both filled, otherwise for the month of its value date. Its
# value date is the 5th of the month it stands for, except in "another month than the value date" (the 5th of November or
# December, which no draft stands for) and the lone month of "month only" is the month after it (which is not read).
PERIODS = ("month and year", "month and year of another month than the value date", "no period", "year only", "month only")

# The table, by hand: (payer, the draft names the unit or none) -> (amount of the draft in EUR, {unit: EUR that the draft
# gives that unit once booked}). The units listed are the units whose month the draft holds; {} is: it holds nothing.
# Everybody owes the months of the unit he owns, all year. Who is no owner of a unit in a month holds nothing of it.
#   Lena owns unit 2: a draft of 100,00 EUR settles that month of unit 2, named or not.
#   Mia owns half of unit 3 and pays all of it, 200,00 EUR, the full amount of the claim (one owner pays the unit);
#   named or not, the whole draft goes to unit 3, the only unit she holds.
#   Nils owns half of unit 4 and all of unit 5. Naming unit 4, 200,00 EUR go to unit 4. Naming none, the 200,00 EUR are
#   weighed by his own Soll (100,00 EUR on unit 4, 100,00 EUR on unit 5): 100,00 EUR to each, unit 4's month stays open.
#   Anna owns unit 1 only: her draft of 100,00 EUR settles unit 1 and holds nothing of any other unit.
#   Karl owned unit 6 until 31.12.2025 and Max owns unit 7 from 01.01.2027: they owe no month of 2026, a draft holds nothing.
HELD = {
    ("lena", "unit"): (100, {"2": 100}), ("lena", "none"): (100, {"2": 100}),
    ("mia", "unit"): (200, {"3": 200}), ("mia", "none"): (200, {"3": 200}),
    ("nils", "unit"): (200, {"4": 200}), ("nils", "none"): (200, {"4": 100, "5": 100}),
    ("anna", "unit"): (100, {"1": 100}), ("anna", "none"): (100, {"1": 100}),
    ("karl", "unit"): (100, {}), ("karl", "none"): (100, {}),
    ("max", "unit"): (100, {}), ("max", "none"): (100, {}),
}
# Where a draft holds nothing, the owner of the month books it in the form: (unit, owner who books).
PROBE = {"karl": ("6", "ute"), "max": ("7", "vera")}

# States in which the payer owes one of the two dates and not the other (the draft's period month against its value date),
# on unit 8 (Tom owns it until 30.06., Uwe from 01.07.): (id, payer, period year, period month, value date, the month it
# stands for, held, probe, way out). The probe is the owner of the month who books it where the draft holds nothing.
#   Tom pays June and March late: 100,00 EUR dated 05.07. for 06/2026 and for 03/2026 (he owned the unit until 30.06.):
#   they hold June and March of unit 8, which he owes.
#   Uwe pays May (Tom's month) in advance: dated 05.05. for 05/2026, before he owns the unit: holds nothing; Tom books May.
#   Tom's 100,00 EUR dated 29.06. for 09/2026 (he owned the unit on the date, not in September): holds nothing; Uwe books.
#   Uwe's draft naming no unit dated 05.07. for 04/2026 (he owns the unit on the date, not in April): holds nothing; Tom books.
CROSS = {
    "unit": [
        ("tom-pays-june-late", "tom", 2026, 6, "2026-07-05", 6, {"8": 100}, None, "book the draft"),
        ("tom-pays-march-late", "tom", 2026, 3, "2026-07-05", 3, {"8": 100}, None, "discard the draft"),
        ("uwe-pays-may-in-advance", "uwe", 2026, 5, "2026-05-05", 5, {}, ("8", "tom"), None),
        ("tom-pays-september-on-29-june", "tom", 2026, 9, "2026-06-29", 9, {}, ("8", "uwe"), None),
    ],
    "none": [
        ("uwe-pays-april-on-5-july", "uwe", 2026, 4, "2026-07-05", 4, {}, ("8", "tom"), None),
    ],
}


class Case(NamedTuple):
    id: str
    payer: str
    names: str  # "unit": the draft names UNIT_OF[payer]; "none": it names no unit
    amount: int
    period_year: int | None
    period_month: int | None
    value_date: str
    stands_for: int  # the month the draft stands for
    held: dict[str, int]  # {unit: EUR the draft gives it once booked} of the units whose month it holds; {}: nothing
    probe: tuple[str, str] | None  # where it holds nothing: (unit, the owner who books that month in the form)
    way: str | None  # where it holds a month: the way out of the refusal that the case follows


def _ways(period_year, period_month) -> tuple[str, str]:
    """The ways out of a held month that its refusal sentence names: a draft that names its month says „buchen oder
    verwerfen“, one without says „Monat und Jahr eintragen und buchen“ or „verwerfen und den Monat hier buchen“."""
    if period_year is not None and period_month is not None:
        return ("book the draft", "discard the draft")
    return ("enter month and year, then book the draft", "discard the draft")


def _cases(kind: str) -> list[Case]:
    cases = []
    for (payer, names), (amount, held) in HELD.items():
        if names != kind:
            continue
        month = 0  # every state of a payer is a draft of its own on a month of its own (the months 1 to 10)
        for period in PERIODS:
            for way in range(2 if held else 1):
                month += 1
                if period == "month and year":
                    year, period_month, value_date = 2026, month, f"2026-{month:02d}-05"
                elif period == "month and year of another month than the value date":
                    year, period_month, value_date = 2026, month, f"2026-{11 + way}-05"
                elif period == "no period":
                    year, period_month, value_date = None, None, f"2026-{month:02d}-05"
                elif period == "year only":
                    year, period_month, value_date = 2026, None, f"2026-{month:02d}-05"
                else:  # a lone month is not read: the value date decides
                    year, period_month, value_date = None, month % 12 + 1, f"2026-{month:02d}-05"
                cases.append(Case(f"{payer}-{names}-{period.replace(' ', '_')}-{way + 1}", payer, names, amount, year,
                                  period_month, value_date, month, held, None if held else PROBE[payer],
                                  _ways(year, period_month)[way] if held else None))
    for key, payer, year, month, value_date, stands_for, held, probe, way in CROSS[kind]:
        cases.append(Case(key, payer, kind, 100, year, month, value_date, stands_for, held, probe, way))
    return cases


async def _create(client, path, body):
    response = await client.post(path, json=body)
    assert response.status_code == 201, f"{path}: {response.text}"
    return response.json()


async def _world(client):
    prop = await _create(client, "/api/properties", {"name": "Gartenstraße 5", "management_type": "WEG", "mea_denominator": 1000})
    units = {number: await _create(client, "/api/units", {"property_id": prop["id"], "number": number, "usage_type": "WOHNUNG",
        "mea": str(mea), "area": "70"}) for number, mea in MEA.items()}
    owners = {}
    for key in sorted({row[1] for row in OWNERSHIP}):
        person = await _create(client, "/api/persons", {"first_name": key.capitalize(), "last_name": "Testfall"})
        owners[key] = (await _create(client, "/api/owner-profiles", {"person_id": person["id"]}))["id"]
    for unit, owner, valid_from, valid_to, share in OWNERSHIP:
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


async def _book_in_form(client, world, offer, rows):
    """Each (unit, month, payer) of `rows` is booked at the amount and on the value date the given offer shows for it."""
    return await client.post(PLAN.format(plan=world["plan"]), json={"bank_account_id": world["account"], "rows": [{
        "unit_id": world["units"][unit]["id"], "owner_profile_id": world["owners"][payer], "period_year": 2026,
        "period_month": month, "amount": offer[unit, month]["amount"], "value_date": offer[unit, month]["value_date"]}
        for unit, month, payer in rows]})


async def _accounts(client, world):
    """The items of every unit's account by month as (Soll, Ist, open), sorted: the claim and every position that is filed
    under that month without a claim."""
    accounts = {}
    for number, unit in world["units"].items():
        response = await client.get(f"/api/payments/mietkonto/unit/{unit['id']}", params={
            "period_start": "2026-01-01", "period_end": "2026-12-31", "economic_plan_id": world["plan"]})
        assert response.status_code == 200, response.text
        by_month: dict[int, list] = {}
        for item in response.json()["open_items"]:
            if item["period_month"] is not None:
                by_month.setdefault(item["period_month"], []).append((item["soll"], item["ist"], item["open_amount"]))
        accounts[number] = {month: sorted(items) for month, items in by_month.items()}
    return accounts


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


async def _walk(client, kind: str) -> None:
    """Every state of the table whose drafts are of the given kind, each on a cell (unit, month) of its own."""
    world, cases, problems = await _world(client), _cases(kind), []
    held_cases = [case for case in cases if case.held]
    quiet_cases = [case for case in cases if not case.held]

    def check(case: Case, ok: bool, what: str) -> None:
        if not ok:
            problems.append(f"{case.id}: {what}")

    drafts = {}
    for case in cases:
        drafts[case.id] = await _create(client, "/api/payments", {
            "bank_account_id": world["account"], "direction": "IN", "amount": _eur(case.amount), "value_date": case.value_date,
            "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": world["owners"][case.payer],
            **({"unit_id": world["units"][UNIT_OF[case.payer]]["id"]} if case.names == "unit" else {}),
            **({"period_year": case.period_year} if case.period_year is not None else {}),
            **({"period_month": case.period_month} if case.period_month is not None else {})})

    # What the form holds: exactly the cells of the table, nothing else.
    offer = await _offer(client, world)
    expected = {(unit, case.stands_for): case.id for case in held_cases for unit in case.held}
    quiet = {(case.probe[0], case.stands_for): case.id for case in quiet_cases}
    seen = {cell for cell, row in offer.items() if row["draft"]}
    problems += [f"{quiet.get(cell, 'no draft of the table')}: {cell} is held, but must not be" for cell in sorted(seen - set(expected))]
    problems += [f"{expected[cell]}: {cell} is not held" for cell in sorted(set(expected) - seen)]
    assert not any(row["booked"] for row in offer.values())
    assert not problems, "the form holds other months than the table says:\n" + "\n".join(problems)

    # The refusal of a held month carries the sentence of its kind, whoever of the month's owners asks; it books nothing.
    for case in held_cases:
        for unit in case.held:
            refused = await _book_in_form(client, world, offer, [(unit, case.stands_for, case.payer)])
            if refused.status_code != 409 or refused.json()["detail"]["code"] != "HAUSGELD_MONTH_DRAFT":
                problems.append(f"{case.id}: booking {unit}/{case.stands_for} gave {refused.status_code}, not 409 draft")
                continue
            message, sentence = refused.json()["detail"]["message"], _sentence(case, unit)
            check(case, message == sentence if case.period_year is not None and case.period_month is not None
                  else message.startswith(sentence), f"the sentence is {message!r}")
    assert await _booked_total(client, world) == Decimal("0.00")

    # Where a draft holds nothing, the owner of the month books it in the form: accepted.
    for case in quiet_cases:
        unit, booker = case.probe
        booked = await _book_in_form(client, world, offer, [(unit, case.stands_for, booker)])
        check(case, booked.status_code == 201, f"booking {unit}/{case.stands_for} gave {booked.status_code}: {booked.text[:200]}")
    # The ways out of the held months.
    for case in held_cases:
        draft = drafts[case.id]["id"]
        if case.way == "discard the draft":
            assert (await client.delete(f"/api/payments/{draft}")).status_code == 204
            continue
        if case.way.startswith("enter month and year"):
            edited = await client.patch(f"/api/payments/{draft}", json={"period_year": 2026, "period_month": case.stands_for})
            assert edited.status_code == 200, edited.text
        assert (await client.post(f"/api/payments/{draft}/book")).status_code == 200
    for case in quiet_cases:  # and booking the draft of a payer who owes nothing of the month
        assert (await client.post(f"/api/payments/{drafts[case.id]['id']}/book")).status_code == 200

    # Booked, a draft credits what the table says; a discarded one leaves its month open at the full amount.
    offer, accounts, rest = await _offer(client, world), await _accounts(client, world), []
    for case in held_cases:
        for unit, credit in case.held.items():
            row, cell = offer[unit, case.stands_for], accounts[unit].get(case.stands_for)
            credited = 0 if case.way == "discard the draft" else credit
            open_amount = SOLL[unit] - credited
            check(case, (row["draft"], row["booked"], row["amount"]) == (False, open_amount == 0, _eur(open_amount or SOLL[unit])),
                  f"{unit}/{case.stands_for} is offered as {(row['draft'], row['booked'], row['amount'])}")
            check(case, cell == [(_eur(SOLL[unit]), _eur(credited), _eur(open_amount))], f"{unit}/{case.stands_for}: {cell}")
            if open_amount:  # what is still open is offered with its open amount and booked once, by the payer
                rest.append((unit, case.stands_for, case.payer))
    if rest:
        done = await _book_in_form(client, world, offer, rest)
        assert done.status_code == 201, done.text

    # Whatever the way out, the month is paid exactly once: Ist = Soll, one claim item and no second position, the form
    # shows it booked, a second booking is refused and the booked payments add up to what the months owe and no more.
    offer, accounts = await _offer(client, world), await _accounts(client, world)
    for case in held_cases:
        for unit in case.held:
            check(case, accounts[unit].get(case.stands_for) == [(_eur(SOLL[unit]), _eur(SOLL[unit]), "0.00")],
                  f"{unit}/{case.stands_for} ends as {accounts[unit].get(case.stands_for)}")
            check(case, (offer[unit, case.stands_for]["draft"], offer[unit, case.stands_for]["booked"]) == (False, True),
                  f"{unit}/{case.stands_for} is not shown as booked")
    for case in quiet_cases:
        unit, _booker = case.probe
        claim = [item for item in accounts[unit].get(case.stands_for, []) if item[0] != "0.00"]
        check(case, claim == [(_eur(SOLL[unit]), _eur(SOLL[unit]), "0.00")],
              f"{unit}/{case.stands_for}: the claim is {claim} after the draft was booked")
        check(case, offer[unit, case.stands_for]["booked"] is True, f"{unit}/{case.stands_for} is not shown as booked")
    cells = [(unit, case.stands_for, case.payer) for case in held_cases for unit in case.held]
    cells += [(case.probe[0], case.stands_for, case.probe[1]) for case in quiet_cases]
    again = await _book_in_form(client, world, offer, cells)  # every one of these months is booked: the form refuses
    if again.status_code != 409 or again.json()["detail"]["code"] != "HAUSGELD_MONTH_BOOKED":
        problems.append(f"booking the months a second time gave {again.status_code}: {again.text}")
    expected_total = sum(SOLL[unit] for case in held_cases for unit in case.held) \
        + sum(SOLL[case.probe[0]] + case.amount for case in quiet_cases)
    total = await _booked_total(client, world)
    if total != Decimal(expected_total):
        problems.append(f"the booked Hausgeld payments add up to {total}, not {expected_total}")
    assert not problems, "\n".join(problems)


class TestADraftHoldsAMonthOnlyWhereBookingItCountsForTheMonth:
    @pytest.mark.asyncio
    async def test_the_table_of_drafts_that_name_their_unit(self, client_a_admin):
        await _walk(client_a_admin, "unit")

    @pytest.mark.asyncio
    async def test_the_table_of_drafts_that_name_no_unit(self, client_a_admin):
        await _walk(client_a_admin, "none")

    @pytest.mark.asyncio
    async def test_a_payer_who_never_held_the_unit_cannot_name_it(self, client_a_admin):
        """The owner of another unit only (Anna owns unit 1): a draft naming unit 2 is refused where it is entered."""
        world = await _world(client_a_admin)
        response = await client_a_admin.post("/api/payments", json={
            "bank_account_id": world["account"], "direction": "IN", "amount": "100.00", "value_date": "2026-09-05",
            "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": world["owners"]["anna"],
            "unit_id": world["units"]["2"]["id"], "period_year": 2026, "period_month": 9})
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "payment_unit_not_owned"
