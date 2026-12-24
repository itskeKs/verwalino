"""Frozen block results and the temporary statement gates (#1128)."""
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from types import SimpleNamespace

import pytest
from pydantic_core import to_json
from sqlalchemy import text

from app.api.weg_settlements import _run_out
from app.engine.payment_placement import TAKEN_BACK
from app.engine.payment_record import CARRIED
from app.engine.snapshot import build_weg_snapshot_payload
from app.engine.weg import compute_weg_jahresabrechnung
from app.services import weg_settlement_service
from app.services.weg_late_bookings import late_booking_lines
from app.services.weg_takebacks import refund_takeback_lines, takeback_lines
from tests.engine import test_golden_weg as golden
from tests.test_weg_statement_resolution import _link, _statement


def snapshot(**kwargs):
    inp = golden.TestGolden17Blocks().scenario(**kwargs)
    return build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))


def read(payload, version='m4.20.0', **kwargs):
    run = SimpleNamespace(snapshot_payload=payload, engine_version=version, id='a', organization_id='o',
                          property_id='p', run_type='WEG_JAHRESABRECHNUNG', status='finalized',
                          period_start=payload['period']['start'], period_end=payload['period']['end'],
                          economic_plan_id=None, total_cost=None, balance=None, snapshot_sha256=None,
                          finalized_at=None, superseded_by_id=None)
    return _run_out(run, [], **kwargs).model_dump(mode='json')


@pytest.mark.no_db
def test_legacy_bytes_and_no_blocks():
    base = golden.TestGolden17Blocks().scenario()
    inp = replace(base, blocks=None, paid_advances=base.plan_advances, engine_version='m4.19.0')
    payload = build_weg_snapshot_payload(inp, compute_weg_jahresabrechnung(inp))
    result = read(payload, 'm4.19.0')
    assert sha256(to_json(result['owner_results'])).hexdigest() == '9100318103df8168c3bb1ffd0240af75981b50e75fd115d8e14014f39d236ddc'
    assert 'block_results' not in result
    with pytest.raises(RuntimeError):
        read(payload)


@pytest.mark.no_db
@pytest.mark.parametrize('version', ['m4.9.0', 'm4.19.0', 'm4.20.0'])
def test_wrong_shape(version):
    payload = snapshot()
    if version == 'm4.20.0':
        payload['result']['owners'] = []
    with pytest.raises(RuntimeError):
        read(payload, version)


@pytest.mark.no_db
@pytest.mark.parametrize('kwargs', [{}, dict(change=date(2026, 7, 1), paid=320),
    dict(change=date(2026, 1, 1), reserve=True, paid=170), dict(paid=430)], ids=['E1', 'E5', 'E6', 'E7'])
def test_golden_results(kwargs):
    payload = snapshot(**kwargs)
    result = read(payload)
    rows = result['block_results']
    assert result['owner_results'] == []
    for row, frozen in zip(rows, payload['result']['blocks'], strict=True):
        assert {k: row[k] for k in frozen} == frozen
        unit = next((u for u in payload['result']['units'] if (u['unit_id'], u['since']) ==
                     (row['unit_id'], row['since'])), None)
        assert row.get('unit') == unit
        assert ('unit' in row) == (unit is not None)
    year = dict(start='2026-01-01', end='2026-12-31')
    if kwargs.get('reserve'):
        assert rows[1]['period'] is None
        assert rows[1]['payment_amount'] == '-170.00'
    elif kwargs.get('change'):
        assert [r['period'] for r in rows[1:3]] == [dict(year, end='2026-06-30'), dict(year, start='2026-07-01')]
        assert [r['payment_amount'] for r in rows[1:3]] == ['-80.00', '-130.00']
    else:
        assert all(r['period'] == year for r in rows)
        assert rows[1]['payment_amount'] == ('-30.00' if kwargs else '-80.00')


@pytest.mark.no_db
def test_named_payments_follow_the_entry_even_after_history_correction():
    payload = snapshot(change=date(2026, 7, 1), paid=320)
    old, new = payload['result']['blocks'][1:3]
    for h in payload['inputs']['owner_periods']:
        if h['unit_id'] == old['unit_id'] and h['from'] == old['since']:
            h['from'] = '2021-01-01'

    # B27(b): the same payer and Storno, two levy amounts in different stretches.
    def levy(block, amount):
        return dict(unit_id=block['unit_id'], since=block['since'], movement_id='m', type='SONDERZAHLUNG',
                    owner_profile_id='same', role=TAKEN_BACK, paid='0.00', levy=amount, credited_by=['r'])

    facts = {'m': (date(2026, 6, 25), datetime(2027, 2, 10, tzinfo=UTC))}
    # B12: the refund Storno returns 50.00 to the original group.
    refund = dict(unit_id=old['unit_id'], since=old['since'], movement_id='f', type='HAUSGELD',
                  owner_profile_id='same', role=TAKEN_BACK, paid='50.00', charged_by=['r'])
    late = dict(refund, movement_id='l', role=CARRIED, closed_by='r', cash='10.00', since=new['since'])
    rows = read(payload,
        takebacks=takeback_lines([levy(old, '-200.00'), levy(new, '-250.00')], facts, {}),
        refund_takebacks=refund_takeback_lines([refund], {'f': facts['m']}),
        late_bookings=late_booking_lines([late], {'l': date(2025, 1, 1)}, {}))['block_results']
    assert rows[1]['period'] is None and rows[1]['since'] == old['since']
    for name, expected in [('takebacks', [(1, '200.00'), (2, '250.00')]),
                           ('refund_takebacks', [(1, '50.00')]), ('late_bookings', [(2, '10.00')])]:
        assert [(i, line['amount']) for i, row in enumerate(rows) for line in row.get(name, [])] == expected


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['pdf', 'link'])
async def test_block_gate(client_a_admin, seed_data, migrator_session, monkeypatch, action):
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    api = client_a_admin
    w = await _statement(api, seed_data)
    path = f"/api/weg-settlements/{w['run']}"
    response = await api.get(path + '/pdf') if action == 'pdf' else await _link(api, w['run'], w['accepted'])
    assert response.status_code == 409
    assert response.json()['detail'] == {'code': f'weg_statement_{action}_pending',
        'message': 'Diese Abrechnung kann noch nicht als PDF erzeugt oder mit einem Beschluss verknüpft werden.'}
    for table in ('settlement_run_resolution', 'settlement_run_recipient'):
        assert not (await migrator_session.execute(text(
            f'SELECT 1 FROM {table} WHERE settlement_run_id=:run'), {'run': w['run']})).first()
    run = (await api.get(path)).json()
    block, = run['block_results']
    addressed = [line for line in run['lines'] if line['line_type'] == 'OWNER_COST_TOTAL']
    assert [(line['addressee_unit_id'], line['addressee_since']) for line in addressed] == [
        (block['unit_id'], block['since'])]
