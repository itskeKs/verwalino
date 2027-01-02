"""A finalized WEG annual statement links the accepted resolution that resolved its Abrechnungsspitze (issue #900).

The statement is finalized first and the resolution of the owners' meeting is linked afterwards (owner decision on
#788, 2026-11-23); the day of the resolution is the date of its Beschluss-Sammlung entry, else of its meeting (owner
decision on #900, 2026-11-28). Only with the link do page and PDF say „beschlossen am <Tag>“, for every engine; only a
resolution that is entered in the Beschluss-Sammlung or belongs to a held meeting can be linked. The frozen statement
(payload, digest, lines) never changes; a statement from `m4.14.0` on without a link renders as before to the byte.
"""
import importlib
import re
import uuid
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.meeting_helpers import enter_while_planned
from tests.test_m4_weg import _finalize_single_run, _single_unit_weg, _statement_html
from tests.test_reserve_ledger import pdf_text

REVISION = 'migrations.versions.0214_weg_statement_resolution'
LINKED = 'Der Beschlussbezug ist bereits festgeschrieben.'
NOT_HELD = 'Der Beschluss ist weder in die Beschluss-Sammlung eingetragen noch gehört er zu einer abgehaltenen Versammlung.'
_UNIT = {'unit_id': 'u1', 'unit_number': '1', 'key_date': '2025-12-31', 'cost_total': '13500.00',
         'plan_reserve_soll': '2400.00', 'plan_advance': '12000.00', 'levy_soll': '3000.00', 'abrechnungsspitze': '900.00',
         'recipients': [{'owner_profile_id': str(uuid.UUID(int=1)), 'amount': '450.00'},
                        {'owner_profile_id': str(uuid.UUID(int=2)), 'amount': '450.00'}]}
_KEY_DATE_OWNER = [{'unit_id': 'u1', 'owner_profile_id': str(uuid.UUID(int=1)), 'from': '2025-07-01', 'to': None}]
_SELLER = [{'unit_id': 'u1', 'owner_profile_id': str(uuid.UUID(int=1)), 'from': '2025-01-01', 'to': '2025-06-30'}]


# ---------------------------------------------------------------------------
# The PDF page: a frozen statement without a link is the earlier page to the byte; a link names the day
# ---------------------------------------------------------------------------
@pytest.mark.no_db
@pytest.mark.parametrize('units,owner_periods,spitze,digest', [
    # Pinned from the PDF page as the base of this change (engine m4.14.0, #899) rendered it.
    ([_UNIT], _KEY_DATE_OWNER, '450.00', 'cf607b4e1a8cebc70d99377ac00a5d0f63339f96d5d84759db37bff72649b302'),
    ([], _SELLER, '0.00', '7179fbcb78483ac176f96f96f388ab7234bfd21fbd53daaf046e9e6bb5b2e2a1'),
])
def test_a_statement_without_a_resolution_renders_as_before_to_the_byte(units, owner_periods, spitze, digest):
    html, actual = _statement_html('m4.14.0', units=units, levy=True, spitze=spitze, owner_periods=owner_periods)
    assert actual == digest
    assert not re.search(r'beschlossen\b', html)  # „beschlossenen Sonderumlagen“ is the levy's word, not the Spitze's


@pytest.mark.no_db
@pytest.mark.parametrize('version', [None, 'm4.4.0', 'm4.10.0', 'm4.13.0'])
def test_a_statement_of_an_earlier_engine_without_a_resolution_is_provisional_too(version):
    # Every engine: no „beschlossen“ without a link (#900). The frozen payload is not touched, only what is rendered.
    html, _ = _statement_html(version)
    assert "<td>Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)</td><td class='num'>-800,00 EUR" in html
    assert 'Die Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist; Rückstände' in html
    assert not re.search(r'beschlossen\b', html)


@pytest.mark.no_db
def test_a_linked_statement_says_beschlossen_on_the_day_of_the_resolution():
    html, _ = _statement_html('m4.14.0', units=[_UNIT], levy=True, spitze='450.00', owner_periods=_KEY_DATE_OWNER,
                              resolution_date=date(2027, 4, 20))
    for label, value in [('Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)', '900,00 EUR'),
                         ('Ihr Anteil an der Abrechnungsspitze (beschlossen am 20.04.2027)', '450,00 EUR'),
                         ('Abrechnungsspitze erhalten (beschlossen am 20.04.2027)', '450,00 EUR')]:
        assert f"<td>{label}</td><td class='num'>{value}</td>" in html
    assert 'Miteigentümern nach ihren Anteilen, und ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG).' in html
    assert 'vorläufig' not in html


@pytest.mark.no_db
@pytest.mark.parametrize('version', [None, 'm4.4.0', 'm4.13.0'])
def test_a_linked_statement_of_an_earlier_engine_names_the_day_in_its_label(version):
    html, _ = _statement_html(version, resolution_date=date(2027, 4, 20))
    assert "<td>Abrechnungsspitze (beschlossen am 20.04.2027, § 28 Abs. 2 WEG)</td><td class='num'>-800,00 EUR" in html
    assert 'Nur die Abrechnungsspitze ist am 20.04.2027 beschlossen; Rückstände' in html
    assert 'Abrechnungsspitze (beschlossen, § 28' not in html


# ---------------------------------------------------------------------------
# The link through the API
# ---------------------------------------------------------------------------
async def _meeting(api, property_id, day='2026-04-20', held=True):
    response = await api.post('/api/meetings', json={'property_id': property_id, 'meeting_date': day,
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum'})
    assert response.status_code == 201, response.text
    meeting = response.json()['id']
    if held:
        assert (await api.post(f'/api/meetings/{meeting}/hold')).status_code == 200
    return meeting


async def _resolution(api, meeting, result='ANGENOMMEN', wording='Die Jahresabrechnung 2025 wird beschlossen.'):
    response = await api.post('/api/meetings/resolutions', json={'meeting_id': meeting, 'wording': wording,
        'votes_yes': 1, 'votes_no': 0, 'votes_abstain': 0, 'result': result})
    assert response.status_code == 201, response.text
    return response.json()['id']


async def _statement(api, seed_data):
    """A finalized statement 2025 of a one-unit WEG and the accepted resolution of its meeting of 20.04.2026."""
    w = await _single_unit_weg(api, seed_data)
    w['statement'] = await _finalize_single_run(api, w, [w['anna']])
    w['run'] = w['statement']['id']
    w['meeting'] = await _meeting(api, w['property'])
    w['accepted'] = await _resolution(api, w['meeting'])
    return w


def _key_dates(owner_results):
    return {unit['key_date'] for owner in owner_results for unit in owner.get('units') or []}


def _without_key_dates(owner_results):
    return [{**owner, 'units': [{**unit, 'key_date': None} for unit in owner['units']]} if owner.get('units') else owner
            for owner in owner_results]


def _link(api, run, resolution):
    return api.put(f'/api/weg-settlements/{run}/resolution', json={'resolution_id': resolution})


async def _frozen(db, run):
    """What finalization froze: status, payload, digest, engine and every line."""
    statement = (await db.execute(text('''SELECT status, snapshot_payload, snapshot_sha256, engine_version, finalized_at,
        total_cost, balance FROM settlement_run WHERE id=:run'''), {'run': run})).one()
    lines = (await db.execute(text('SELECT to_jsonb(l) FROM settlement_line l WHERE settlement_run_id=:run ORDER BY id'),
                              {'run': run})).scalars().all()
    return tuple(statement), lines


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_accepted_resolution_is_linked_with_its_day_and_the_frozen_statement_is_unchanged(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await _statement(api, seed_data)
    before = (await api.get(f"/api/weg-settlements/{w['run']}")).json()
    assert (before['resolution_id'], before['resolution_date']) == (None, None)
    content = pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content)
    assert 'vorläufig' in content and 'beschlossen am' not in content
    frozen = await _frozen(migrator_session, w['run'])

    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 200, response.text
    linked = response.json()
    assert (linked['resolution_id'], linked['resolution_date']) == (w['accepted'], '2026-04-20')
    reloaded = (await api.get(f"/api/weg-settlements/{w['run']}")).json()
    assert reloaded == linked
    # Only the link is new: the frozen statement, its digest and its lines are as finalization left them. What the
    # owners' results show changes in exactly one place: the unit block names the day of the resolution as its key
    # date, the owners of that day being the recipients (#901).
    unlinked = ('resolution_id', 'resolution_date', 'owner_results')
    assert {k: v for k, v in reloaded.items() if k not in unlinked} == {k: v for k, v in before.items() if k not in unlinked}
    assert _key_dates(before['owner_results']) == {'2025-12-31'} and _key_dates(reloaded['owner_results']) == {'2026-04-20'}
    assert _without_key_dates(reloaded['owner_results']) == _without_key_dates(before['owner_results'])
    assert await _frozen(migrator_session, w['run']) == frozen
    listed = (await api.get('/api/weg-settlements', params={'property_id': w['property']})).json()
    assert [(r['id'], r['resolution_date']) for r in listed] == [(w['run'], '2026-04-20')]
    content = pdf_text((await api.get(f"/api/weg-settlements/{w['run']}/pdf")).content)
    assert 'beschlossen am 20.04.2026' in content and 'vorläufig' not in content
    audit = (await migrator_session.execute(text('''SELECT payload_diff FROM audit_event
        WHERE entity_id=:run AND action='settlement.weg.resolution_linked' '''), {'run': w['run']})).scalars().all()
    assert audit == [{'resolution_id': w['accepted'], 'resolution_date': '2026-04-20'}]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_link_is_written_once(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await _statement(api, seed_data)
    other = await _resolution(api, w['meeting'], wording='Die Jahresabrechnung 2025 wird erneut beschlossen.')
    first = await _link(api, w['run'], w['accepted'])
    assert first.status_code == 200, first.text
    # An identical retry answers the same; a different resolution is refused and the first one stays.
    retry = await _link(api, w['run'], w['accepted'])
    assert (retry.status_code, retry.json()) == (200, first.json())
    second = await _link(api, w['run'], other)
    assert (second.status_code, second.json()) == (409, {'detail': LINKED})
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['resolution_id'] == w['accepted']
    assert (await migrator_session.execute(text('''SELECT count(*) FROM audit_event
        WHERE entity_id=:run AND action='settlement.weg.resolution_linked' '''), {'run': w['run']})).scalar_one() == 1


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_rejected_resolution_cannot_be_linked(client_a_admin, seed_data):
    api = client_a_admin
    w = await _statement(api, seed_data)
    rejected = await _resolution(api, w['meeting'], result='ABGELEHNT', wording='Die Jahresabrechnung wird abgelehnt.')
    response = await _link(api, w['run'], rejected)
    assert (response.status_code, response.json()) == (
        422, {'detail': 'Die Abrechnungsspitze braucht einen angenommenen Beschluss.'})
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['resolution_id'] is None


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_resolution_of_another_property_or_an_unknown_statement_is_not_found(client_a_admin, seed_data):
    api = client_a_admin
    w = await _statement(api, seed_data)
    other = await api.post('/api/properties', json={'name': 'WEG Nachbarhaus', 'management_type': 'WEG',
                                                    'mea_denominator': 1000})
    assert other.status_code == 201, other.text
    elsewhere = await _resolution(api, await _meeting(api, other.json()['id']))
    missing = {'detail': 'Beschluss in diesem Objekt nicht gefunden.'}
    for resolution in (elsewhere, str(uuid.uuid4())):
        response = await _link(api, w['run'], resolution)
        assert (response.status_code, response.json()) == (404, missing)
    response = await _link(api, str(uuid.uuid4()), w['accepted'])
    assert (response.status_code, response.json()) == (404, {'detail': 'WEG-Abrechnung nicht gefunden.'})
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['resolution_id'] is None


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_draft_statement_refuses_the_link(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    draft = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
        'period_start': w['period_start'], 'period_end': w['period_end']})
    assert draft.status_code == 201, draft.text
    accepted = await _resolution(api, await _meeting(api, w['property']))
    response = await _link(api, draft.json()['id'], accepted)
    assert (response.status_code, response.json()) == (
        422, {'detail': 'Ein Beschluss wird erst der finalisierten Jahresabrechnung zugeordnet.'})


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_resolution_of_a_meeting_not_yet_held_cannot_be_linked_so_its_day_cannot_move(client_a_admin, seed_data):
    # A planned meeting's date can still change: linking its resolution would freeze a day that may never happen.
    api = client_a_admin
    w = await _statement(api, seed_data)
    planned = await _meeting(api, w['property'], '2027-04-20', held=False)
    accepted = await _resolution(api, planned)
    response = await _link(api, w['run'], accepted)
    assert (response.status_code, response.json()) == (422, {'detail': NOT_HELD})
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['resolution_id'] is None
    # The meeting is moved, still not held: refused again. Held on the new day, the resolution is linked with that day.
    assert (await api.put(f'/api/meetings/{planned}', json={'meeting_date': '2027-05-27'})).status_code == 200
    assert (await _link(api, w['run'], accepted)).status_code == 422
    assert (await api.post(f'/api/meetings/{planned}/hold')).status_code == 200
    linked = await _link(api, w['run'], accepted)
    assert (linked.status_code, linked.json()['resolution_date']) == (200, '2027-05-27')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_resolution_entered_in_the_beschluss_sammlung_is_linked_before_its_meeting_is_held(client_a_admin, seed_data):
    # The entry freezes the day (ADR 0011), so the link may take it although the meeting is still planned.
    # The API no longer writes such an entry (a planned meeting can still move); an older one still governs.
    api = client_a_admin
    w = await _statement(api, seed_data)
    planned = await _meeting(api, w['property'], '2027-04-20', held=False)
    accepted = await _resolution(api, planned)
    assert (await api.post(f'/api/meetings/resolutions/{accepted}/register')).status_code == 409
    enter_while_planned(accepted)
    linked = await _link(api, w['run'], accepted)
    assert (linked.status_code, linked.json()['resolution_date']) == (200, '2027-04-20')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_day_of_the_resolution_is_its_beschluss_sammlung_date(client_a_admin, seed_data, migrator_session):
    # An entry may carry its own date (an imported Beschluss-Sammlung, an Umlaufbeschluss): it governs (owner decision).
    api = client_a_admin
    w = await _statement(api, seed_data)
    await migrator_session.execute(text('''INSERT INTO resolution_register_entry(id, organization_id, property_id,
        sequence_number, resolution_date, entry_date, location, wording, resolution_id)
        VALUES (:id, :org, :property, 1, :day, :day, 'Umlaufverfahren', 'Die Jahresabrechnung 2025 wird beschlossen.',
                :resolution)'''), {'id': uuid.uuid4(), 'org': seed_data['org_a_id'], 'property': w['property'],
                                   'day': date(2026, 5, 4), 'resolution': w['accepted']})
    await migrator_session.commit()
    response = await _link(api, w['run'], w['accepted'])
    assert response.status_code == 200, response.text
    assert response.json()['resolution_date'] == '2026-05-04'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_link_is_frozen_and_only_a_valid_row_can_be_written(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await _statement(api, seed_data)
    rejected = await _resolution(api, w['meeting'], result='ABGELEHNT', wording='Abgelehnt.')
    planned = await _resolution(api, await _meeting(api, w['property'], '2027-04-20', held=False))
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    db = migrator_session
    await db.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {'org': str(seed_data['org_a_id'])})
    for statement in ("UPDATE settlement_run_resolution SET resolution_date='2026-01-01' WHERE settlement_run_id=:run",
                      'DELETE FROM settlement_run_resolution WHERE settlement_run_id=:run'):
        with pytest.raises(DBAPIError, match='linked once to an adopted resolution'):
            async with db.begin_nested():
                await db.execute(text(statement), {'run': w['run']})
    # The guard refuses a rejected resolution, one of a meeting not held (and not entered into the Beschluss-Sammlung)
    # and a row of another organization alike, before any key is checked.
    insert = text('INSERT INTO settlement_run_resolution(settlement_run_id, organization_id, resolution_id) '
                  'VALUES (:run, :org, :resolution)')
    for org, resolution in ((seed_data['org_a_id'], rejected), (seed_data['org_a_id'], planned),
                            (seed_data['org_b_id'], w['accepted'])):
        with pytest.raises(DBAPIError, match='linked once to an adopted resolution'):
            async with db.begin_nested():
                await db.execute(insert, {'run': w['run'], 'org': org, 'resolution': resolution})
    assert (await db.execute(text('SELECT resolution_id, resolution_date FROM settlement_run_resolution '
                                  'WHERE settlement_run_id=:run'), {'run': w['run']})).all() == [
        (uuid.UUID(w['accepted']), date(2026, 4, 20))]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_downgrade_refuses_to_discard_a_link(client_a_admin, seed_data, migrator_session):
    from tests.test_definer_function_acl import _run
    api = client_a_admin
    w = await _statement(api, seed_data)
    assert (await _link(api, w['run'], w['accepted'])).status_code == 200
    migration = importlib.import_module(REVISION)
    with pytest.raises(DBAPIError, match='Cannot discard the resolution links of finalized statements'):
        async with migrator_session.begin_nested():
            await migrator_session.run_sync(lambda sync: _run(migration.downgrade, sync))
    assert await migrator_session.scalar(text("SELECT to_regclass('public.settlement_run_resolution') IS NOT NULL"))
