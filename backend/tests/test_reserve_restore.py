"""Receipt-chain examples and bounded live histories for #1506."""
from decimal import Decimal
from itertools import product

import pytest

pytestmark = pytest.mark.no_db


@pytest.mark.parametrize('gross, successor, rows, over, under', [
    ([1000, 100], [1, None], [(0, 400)], set(), set()),
    ([1000, 100], [1, None], [(0, 400), (1, 50)], {1}, set()),
    ([1000, 100], [1, None], [(1, 60), (1, 60)], {1}, set()),
    ([1000, 500], [1, None], [(0, 400), (1, 100)], set(), set()),
    ([1000, 500], [1, None], [(0, 400), (1, '100.01')], {1}, set()),
    ([1000], [None], [(0, 900), (0, -800), (0, 700)], set(), set()),
    ([1000], [None], [(0, 900), (0, -800, False), (0, 700)], set(), set()),
    ([1000], [None], [(0, 900), (0, -800, False), (0, 950)], {0}, set()),
    ([1000], [None], [(0, 1001, False)], {0}, set()),
    ([1000], [None], [(0, 600), (0, -700, False)], set(), {0}),
    ([1000, 100], [1, None], [(0, 900), (0, -850, False), (1, 100)], {1}, set()),
    # An export of the second review: a cancelled adjustment made room for a later draw.
    ([1000, 200], [1, None], [(0, 600, False), (0, 400), (1, -1000, False), (1, 200), (1, -200, False)], set(), set()),
    ([600, 400, 700], [2, 2, None], [(0, 600), (1, 400)], set(), set()),
    ([600, 400, 700], [2, 2, None], [(0, 600), (1, 400), (2, 1)], {2}, set()),
    ([1000, 0], [1, None], [(0, 1000)], set(), set()),
    ([1000], [None], [(0, 600, False), (0, -500)], set(), {0}),
])
def test_receipt_limits(gross, successor, rows, over, under):
    from app.engine.reserve_restore import Movement, unreachable_funding

    movements = [Movement(item, Decimal(amount), all(flags)) for item, amount, *flags in rows]
    assert unreachable_funding(dict(enumerate(gross)), dict(enumerate(successor)), movements) == (over, under)


@pytest.mark.parametrize('following', [0, 1])
def test_cycle_or_missing_successor(following):
    from app.engine.reserve_restore import unreachable_funding

    with pytest.raises(ValueError):
        unreachable_funding({0: Decimal(1000)}, {0: following}, [])


def live_states(gross, depth):
    """Every set of movements that live requests can leave across corrections, in whole euros.

    The live take-back ceiling is left out. It can only refuse, so nothing it lets through is missing here,
    whatever times overlapping requests record.
    """
    seen, stack = set(), [(0, ())]
    while stack:
        state = now, rows = stack.pop()
        if state in seen:
            continue
        seen.add(state)
        funding = sum(amount for _, amount, stands in rows if stands)
        following = []
        if len(rows) < depth:
            following = [(*rows, (now, amount, True)) for amount in range(-funding, max(gross[now] - funding, 0) + 1) if amount]
        following += [(*rows[:n], (item, amount, False), *rows[n + 1:])
                      for n, (item, amount, stands) in enumerate(rows) if stands and amount <= funding]
        stack += [(now, tuple(sorted(changed))) for changed in following]
        if now + 1 < len(gross):
            stack.append((now + 1, rows))
    return {rows for _, rows in seen}


@pytest.mark.parametrize('items, depth', [(1, 8), (2, 6), (3, 4)])
def test_no_reachable_history_is_refused(items, depth):
    from app.engine.reserve_restore import Movement, unreachable_funding

    successor = {item: item + 1 if item + 1 < items else None for item in range(items)}
    for gross in product((1, 2, 3), repeat=items):
        for rows in live_states(gross, depth):
            assert unreachable_funding(dict(enumerate(gross)), successor, [Movement(*row) for row in rows]) == (
                set(), set()), (gross, rows)
