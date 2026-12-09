"""A reversal's retention counts from its booking day in German time, through the real API (#749).

By hand: the advance of 05.07.2026 is a booking of 2026; its reversal is a new record that counts from its own booking
year plus 8 years. Booked at 23:30 on 31.12.2026 in Germany (CET, UTC+1; 22:30 UTC) it belongs to 2026 and is retained
until 31.12.2034. Booked at 00:30 on 01.01.2027 in Germany (23:30 UTC on 31.12.2026) it belongs to 2027 and is retained
until 31.12.2035, a year longer than the UTC date would give.
"""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.payment_reversal_support import payment_clock as payment_clock  # noqa: F401
from tests.settlement_period_support import booked, period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.settlement_period_support import period_property

pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/payment_reversal_retention.feature'))


@given('an operating cost advance of 100 euros that was booked on 05.07.2026')
def booked_advance(world):
    data = world.run(period_property(world.actor))
    world.data['advance'] = world.run(booked(world.actor, data, 2026, 7, amount='100.00', value_date='2026-07-05'))


@when(parsers.parse('the advance is reversed on {moment} German time'))
def reverse_advance(world, payment_clock, moment):  # noqa: F811
    berlin = datetime.strptime(moment, '%d.%m.%Y %H:%M').replace(tzinfo=ZoneInfo('Europe/Berlin'))
    payment_clock(berlin.isoformat())
    answer = world.act('POST', f"/api/payments/{world.data['advance']['id']}/reverse")
    assert answer.status_code == 201, world.describe_response()
    world.data['reversal'] = answer.json()


@then(parsers.parse('the reversal is retained until {until}'))
def reversal_retained_until(world, until):
    shown = world.act('GET', f"/api/payments/{world.data['reversal']['id']}")
    assert shown.status_code == 200, world.describe_response()
    day, month, year = until.split('.')
    assert shown.json()['retention_until'] == f'{year}-{month}-{day}'
