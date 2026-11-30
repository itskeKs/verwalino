"""Resolution register and meeting invitation steps through the HTTP API."""
from io import BytesIO
from uuid import uuid4

import pdfplumber
from pytest_bdd import given, when, then


def register_meeting_with_resolution(world, held):
    def create(path, payload):
        response = world.act('POST', path, json=payload)
        assert response.status_code == 201, world.describe_response()
        return response.json()
    prop = create('/api/properties', {'name': 'Gartenstraße 5', 'management_type': 'WEG'})
    meeting = create('/api/meetings', {'property_id': prop['id'], 'meeting_date': '2026-06-15',
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum Gartenstraße 5'})
    if held:
        response = world.act('POST', f"/api/meetings/{meeting['id']}/hold")
        assert response.status_code == 200, world.describe_response()
    resolution = create("/api/meetings/resolutions", {
        'meeting_id': meeting['id'],
        'wording': 'Die Gartenpflege wird beschlossen.', 'votes_yes': 5, 'votes_no': 0,
        'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    world.data['register_property'] = prop['id']
    world.data['register_meeting'] = meeting['id']
    world.data['register_resolution'] = resolution['id']


@given('Gartenstraße 5 has a held meeting on 15 June 2026 with a resolution')
def register_meeting(world):
    register_meeting_with_resolution(world, held=True)


@given('Gartenstraße 5 has a planned meeting on 15 June 2026 with a resolution')
def register_planned_meeting(world):
    register_meeting_with_resolution(world, held=False)


@when('the manager marks the meeting as held')
def register_meeting_held(world):
    response = world.act('POST', f"/api/meetings/{world.data['register_meeting']}/hold")
    assert response.status_code == 200, world.describe_response()


@when('the manager tries to enter that resolution into the register')
def register_resolution_tried(world):
    world.act('POST', f"/api/meetings/resolutions/{world.data['register_resolution']}/register")


@when('the manager enters that resolution into the register')
def register_resolution(world):
    response = world.act('POST', f"/api/meetings/resolutions/{world.data['register_resolution']}/register")
    assert response.status_code == 201, world.describe_response()
    world.data['register_entry'] = response.json()


@then('the manager is told in German that the meeting must be held first')
def register_refused(world):
    assert world.response.status_code == 409, world.describe_response()
    message = world.response.json()['detail']['message']
    assert message.startswith('Der Beschluss kann noch nicht in die Beschluss-Sammlung übernommen werden:'), message
    assert 'Markieren Sie die Versammlung zuerst als durchgeführt.' in message, message


@then('the register of Gartenstraße 5 has no entry')
def register_empty(world):
    response = world.act('GET', f"/api/meetings/register/{world.data['register_property']}")
    assert response.status_code == 200, world.describe_response()
    assert response.json() == []


@then('the register shows 15 June 2026 as the meeting date and a separate entry date')
def register_dates(world):
    entry = world.data['register_entry']
    assert entry['resolution_date'] == '2026-06-15'
    assert entry['entry_date'] != entry['resolution_date']
    response = world.act('GET', f"/api/meetings/register/{world.data['register_property']}")
    assert response.status_code == 200, world.describe_response()
    assert response.json() == [entry]


@then('the register extract contains the meeting date and place')
def register_extract(world):
    response = world.act('GET', f"/api/meetings/register/{world.data['register_property']}/pdf")
    assert response.status_code == 200, world.describe_response()
    with pdfplumber.open(BytesIO(response.content)) as pdf:
        text = ' '.join(page.extract_text() or '' for page in pdf.pages)
    assert '15.06.2026' in text
    assert 'Gemeinschaftsraum' in text and 'Gartenstraße 5' in text


# -- invitation without an owner address --------------------------------------------------
def invitation_url(world):
    return f"/api/mail/invitation/{world.data['invitation_meeting']['id']}"


def invitation_history(world):
    answer = world.act('GET', invitation_url(world))
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


@given('Gartenstraße 5 has the owner Anna Berg without a postal address and the owner Karl Weiß at Hauptstraße 1, 10115 Berlin')
def invitation_owners(world):
    def create(path, payload):
        response = world.act('POST', path, json=payload)
        assert response.status_code == 201, world.describe_response()
        return response.json()
    prop = create('/api/properties', {'name': 'Gartenstraße 5', 'management_type': 'WEG'})
    people = {}
    for first, last, address in [('Anna', 'Berg', {}), ('Karl', 'Weiß', {
            'street': 'Hauptstraße 1', 'zip_code': '10115', 'city': 'Berlin', 'email': 'karl@example.invalid'})]:
        person = create('/api/persons', {'first_name': first, 'last_name': last, **address})
        owner = create('/api/owner-profiles', {'person_id': person['id']})
        unit = create('/api/units', {'property_id': prop['id'], 'number': first, 'usage_type': 'WOHNUNG'})
        create('/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'], 'valid_from': '2020-01-01'})
        people[first] = person
    world.data.update(invitation_property=prop, invitation_people=people)


@given('the manager has created a meeting for 20 November 2026')
@when('the manager creates a meeting for 20 November 2026')
def invitation_meeting(world):
    response = world.act('POST', '/api/meetings', json={
        'property_id': world.data['invitation_property']['id'], 'meeting_date': '2026-11-20',
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum Gartenstraße 5'})
    assert response.status_code == 201, world.describe_response()
    world.data['invitation_meeting'] = response.json()


@given('the postal address of Anna Berg is entered as Hauptstraße 2, 10115 Berlin')
@when('the postal address of Anna Berg is entered as Hauptstraße 2, 10115 Berlin')
def anna_address_entered(world):
    anna = world.data['invitation_people']['Anna']
    response = world.act('PUT', f"/api/persons/{anna['id']}", json={
        'street': 'Hauptstraße 2', 'zip_code': '10115', 'city': 'Berlin'})
    assert response.status_code == 200, world.describe_response()


@when('the postal address of Anna Berg is removed again')
def anna_address_removed(world):
    anna = world.data['invitation_people']['Anna']
    response = world.act('PUT', f"/api/persons/{anna['id']}", json={'street': ''})
    assert response.status_code == 200, world.describe_response()


@given('the invitation was sent by e-mail to Karl Weiß')
def invitation_sent_to_karl(world):
    karl = world.data['invitation_people']['Karl']
    response = world.act('POST', invitation_url(world), json={'person_id': karl['id'], 'request_id': str(uuid4())})
    assert response.status_code == 200 and response.json()['status'] == 'accepted', world.describe_response()
    world.data['invitation_attempt'] = response.json()


@then('the invitation history says that the postal address of Anna Berg is missing')
def history_names_anna(world):
    history = invitation_history(world)
    anna = world.data['invitation_people']['Anna']
    assert history['blocker'] == {'code': 'owner_address_missing',
                                  'owners': [{'person_id': anna['id'], 'name': 'Anna Berg'}]}, history


@then('the invitation itself is still refused for the missing postal address')
def invitation_still_refused(world):
    response = world.act('GET', f"/api/meetings/{world.data['invitation_meeting']['id']}/invitation.pdf")
    assert response.status_code == 422 and 'Postanschrift' in response.json()['detail'], world.describe_response()


@then('the invitation history offers Anna Berg and Karl Weiß as recipients')
def history_offers_both(world):
    history = invitation_history(world)
    assert {r['name'] for r in history['recipients']} == {'Anna Berg', 'Karl Weiß'}, history


@then('the invitation history misses nothing')
def history_misses_nothing(world):
    assert invitation_history(world)['blocker'] is None


@then('the invitation history lists the sending attempt to Karl Weiß')
def history_lists_attempt(world):
    history = invitation_history(world)
    karl = world.data['invitation_people']['Karl']
    assert [(a['id'], a['person_id'], a['status']) for a in history['attempts']] == [
        (world.data['invitation_attempt']['id'], karl['id'], 'accepted')], history
