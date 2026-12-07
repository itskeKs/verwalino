"""A WEG correction draft that was begun by mistake is deleted for good, and the finalized statement stands as before (#1116)."""
from pytest_bdd import given, then, when

from tests.financial_coverage_helpers import attest_fixture
from tests.test_reserve_ledger import finalize, paid, payment, reserve_world
from tests.test_weg_correction_draft_deletion import ledger_entry


def statement_url(world):
    return f"/api/weg-settlements/{world.data['original']}"


def begin_correction(world):
    return world.act('POST', f"/api/settlements/{world.data['original']}/correction")


@given('a WEG whose annual statement for 2025 is finalized')
def finalized_statement(world, seed_data):
    alpha = world.administrator_of('Verwaltung Alpha')
    weg = world.run(reserve_world(alpha, seed_data))
    world.run(payment(alpha, weg, '100.00', kind='HAUSGELD_VORSCHUSS'))
    world.run(finalize(alpha, weg))
    world.data.update(weg=weg, original=weg['run'])
    world.data['before'] = world.look(alpha, statement_url(world)).json()
    world.data['pdf_before'] = world.look(alpha, statement_url(world) + '/pdf').content


@given('the manager began a correction of the annual statement and calculated it')
def calculated_correction(world):
    answer = begin_correction(world)
    assert answer.status_code == 201, world.describe_response()
    world.data['draft'] = answer.json()['id']
    values = paid(world.data['weg'])
    world.run(attest_fixture(world.actor, 'settlement', world.data['draft'], values))
    answer = world.act('POST', f"/api/weg-settlements/{world.data['draft']}/compute", json=values)
    assert answer.status_code == 200, world.describe_response()


@given('the manager finalized a correction of the annual statement')
def finalized_correction(world):
    answer = begin_correction(world)
    assert answer.status_code == 201, world.describe_response()
    world.data['draft'] = answer.json()['id']
    values = paid(world.data['weg'])
    world.run(attest_fixture(world.actor, 'settlement', world.data['draft'], values))
    answer = world.act('POST', f"/api/weg-settlements/{world.data['draft']}/finalize", json=values)
    assert answer.status_code == 200, world.describe_response()


@given('the correction draft has an entry of its own in the reserve ledger')
def own_ledger_entry(world, seed_data):
    world.run(ledger_entry(seed_data, world.data['weg'], world.data['draft']))


@when('the manager deletes the correction draft')
def delete_draft(world):
    world.act('DELETE', f"/api/weg-settlements/{world.data['draft']}")


@when('the manager begins a correction of the annual statement again')
def begin_again(world):
    world.data['again'] = begin_correction(world)


@then('the correction draft is gone and the annual statement is as before')
def gone_and_as_before(world):
    assert world.response.status_code == 204, world.describe_response()
    alpha = world.actor
    assert world.look(alpha, f"/api/weg-settlements/{world.data['draft']}").status_code == 404
    assert world.look(alpha, statement_url(world)).json() == world.data['before']
    assert world.look(alpha, statement_url(world) + '/pdf').content == world.data['pdf_before']


@then('the annual statement has a new correction draft')
def new_correction(world):
    answer = world.data['again']
    assert answer.status_code == 201, answer.text
    assert answer.json()['id'] != world.data['draft'] and answer.json()['status'] == 'draft'
    assert world.look(world.actor, statement_url(world)).json()['superseded_by_id'] == answer.json()['id']


@then('the manager is told that the reserve ledger entries keep the draft')
def ledger_keeps_it(world):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()['detail']
    assert detail['code'] == 'SETTLEMENT_DELETE_HAS_LEDGER'
    assert 'Rücklagenbuch-Einträgen' in detail['message'], detail


@then('the manager is told that only a draft that no run replaces can be deleted')
def only_drafts(world):
    assert world.response.status_code == 409, world.describe_response()
    assert world.response.json()['detail']['code'] == 'SETTLEMENT_DELETE_NOT_DRAFT'


@then('the correction draft is still there')
def draft_remains(world):
    answer = world.look(world.actor, f"/api/weg-settlements/{world.data['draft']}")
    assert answer.status_code == 200, answer.text
