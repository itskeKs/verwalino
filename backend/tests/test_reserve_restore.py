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
    ([1000], [None], [(0, 900), (0, -800, False), (0, 700)], {0}, set()),
    ([600, 400, 700], [2, 2, None], [(0, 600), (1, 400)], set(), set()),
    ([600, 400, 700], [2, 2, None], [(0, 600), (1, 400), (2, 1)], {2}, set()),
    ([1000, 0], [1, None], [(0, 1000)], set(), set()),
    ([1000], [None], [(0, 600, False), (0, -500)], set(), {0}),
])
def test_receipt_limits(gross, successor, rows, over, under):
    from app.engine.reserve_restore import Movement, unreachable_funding

    movements = [Movement(item, Decimal(amount), all(flags), item == 0) for item, amount, *flags in rows]
    assert unreachable_funding(dict(enumerate(gross)), dict(enumerate(successor)), movements) == (over, under)


@pytest.mark.parametrize('following', [0, 1])
def test_cycle_or_missing_successor(following):
    from app.engine.reserve_restore import unreachable_funding

    with pytest.raises(ValueError):
        unreachable_funding({0: Decimal(1000)}, {0: following}, [])


def live_states(gross, depth):
    """Enumerate whole-euro histories across a correction, including settlement and reversal."""
    reached, seen, stack = set(), set(), [(0, (), ())]
    while stack:
        state = stack.pop()
        if state in seen:
            continue
        seen.add(state)
        now, rows, log = state
        if now:
            reached.add(tuple(sorted(rows)))
        else:
            stack.append((1, rows, log))
        funding = sum(row[1] for row in rows if row[2])
        if len(rows) < depth:
            for amount in (1, 2):
                if funding + amount <= gross[now]:
                    stack += [(now, (*rows, (now, amount, True, settled)), (*log, (len(rows), 1))) for settled in (False, True)]
                if amount <= funding:
                    stack.append((now, (*rows, (now, -amount, True, False)), (*log, (len(rows), 1))))
        for n, (item, amount, stands, settled) in enumerate(rows):
            if not settled:
                stack.append((now, (*rows[:n], (item, amount, stands, True), *rows[n + 1:]), log))
            # Settled payouts can be reversed. Listed adjustments cannot be taken back.
            if stands and (amount > 0 or not settled) and funding - amount >= 0:
                if amount < 0:
                    total = standing = before = 0
                    for index, sign in log:
                        total += sign * rows[index][1]
                        standing += rows[index][1] if sign > 0 and rows[index][1] > 0 and rows[index][2] else 0
                        before = max(before, min(total, standing))
                    books = sum(row[1] for row in rows if row[2] and row[3])
                    if funding - amount > max(gross[now], before, books if books <= max(gross[now], gross[item]) else 0):
                        continue
                stack.append((now, (*rows[:n], (item, amount, False, settled), *rows[n + 1:]), (*log, (n, -1))))
    return reached


def test_no_reachable_history_is_refused():
    from app.engine.reserve_restore import Movement, unreachable_funding

    for gross in product((1, 2, 3), repeat=2):
        states = live_states(gross, 3)
        assert len(states) > 50
        for rows in states:
            movements = [Movement(item, Decimal(amount), stands, settled) for item, amount, stands, settled in rows]
            assert unreachable_funding(dict(enumerate(gross)), {0: 1, 1: None}, movements) == (set(), set()), (gross, rows)
