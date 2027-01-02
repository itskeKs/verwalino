"""Check block placement against the existing unit-account scenarios without changing their inputs."""
import pytest

from app.engine import unit_account as ua


@pytest.fixture(autouse=True)
def credit_group_parity(request):
    if request.path.name != 'test_unit_account.py':
        yield
        return

    # Replay after the scenario so its complexity counters see only its own calls.
    cases = []
    settle = ua.settle_unit

    def capture(payments, own_soll, holdings, unit_mea, claims_by_unit, **kwargs):
        credits = ua.credit_to_units(payments, own_soll, holdings, unit_mea, claims_by_unit, **kwargs)
        for p in payments:
            for s in credits[p.payment_id]:
                c = ua.credit_input(s, p.payment_id, p.payment_type, p.period_year, p.period_month, p.payer, p.value_date)
                cases.append((c, claims_by_unit.get(s.unit_id, ()), [h for h in holdings if h.unit_id == s.unit_id]))
        return credits

    def settled(credits, claims, holdings, *, as_of):
        result = settle(credits, claims, holdings, as_of=as_of)
        cases.extend((c, claims, holdings) for c in result)
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(request.module, 'credit_to_units', capture)
        patch.setattr(ua, 'settle_unit', settled)
        yield

    for c, claims, history in cases:
        key = c.period_year, c.period_month, c.payment_type
        matching = [q for q in claims if (q.period_year, q.period_month, q.payment_type) == key]
        day = ua.credit_day(history, ua.claim_days(history, matching), key, c.claim_due_date,
                            c.owner_profile_id, c.value_date, c.group_day)
        group = ua.holders_on(history, day) if day else frozenset({c.owner_profile_id})
        if c.group is not None:
            assert c.group_day and ua.holders_on(history, c.group_day) == c.group
        account = ua.unit_account(matching, [c], history, as_of=c.value_date, period=(c.value_date, c.value_date))
        assert {i.debtors for i in account.items if i.item.ist} == {group}
