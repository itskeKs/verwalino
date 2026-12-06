"""The import refuses an archive that names the sign-in address of a colleague of the destination (issue #819).

An archived user is mapped to the account of the destination that holds the same normalized address. For every account
but the importing administrator's own the import used to set that account inactive with the unusable password `!`, so a
living colleague could not sign in any more. The HTTP behaviour (nothing is written, the colleague keeps their password)
is tested in `test_organization_import.py`; here the decision itself, without a database.
"""
import uuid

import pytest
from fastapi import HTTPException

from app.services.organization_import_service import refuse_held_addresses

IMPORTER = uuid.uuid4()
COLLEAGUE = uuid.uuid4()
# The destination's accounts by normalized address: the importing administrator and one colleague.
ACCOUNTS = {'anna@example.test': str(IMPORTER), 'karl@example.test': str(COLLEAGUE)}


def refused(users, accounts=ACCOUNTS):
    with pytest.raises(HTTPException) as caught:
        refuse_held_addresses(users, accounts, IMPORTER)
    assert caught.value.status_code == 422
    return caught.value.detail


@pytest.mark.no_db
@pytest.mark.parametrize('email', ['anna@example.test', '  Anna@Example.TEST ', 'unknown@example.test'])
def test_the_importing_administrators_address_and_an_address_nobody_holds_are_not_refused(email):
    # The importer's own account is the one the archived administrator maps to; an address no account of the destination
    # holds (also one another organization holds, which the destination's accounts do not show) imports as a placeholder.
    refuse_held_addresses([{'id': str(uuid.uuid4()), 'email': email}], ACCOUNTS, IMPORTER)


@pytest.mark.no_db
def test_an_archive_without_users_or_a_destination_without_colleagues_is_not_refused():
    refuse_held_addresses([], ACCOUNTS, IMPORTER)
    refuse_held_addresses([{'id': str(uuid.uuid4()), 'email': 'karl@example.test'}], {}, IMPORTER)


@pytest.mark.no_db
@pytest.mark.parametrize('written', ['karl@example.test', '  Karl@Example.TEST '])
def test_a_colleagues_address_is_refused_by_normalized_address_and_named_as_the_archive_writes_it(written):
    user = str(uuid.uuid4())
    detail = refused([{'id': str(uuid.uuid4()), 'email': 'anna@example.test'}, {'id': user, 'email': written}])
    assert (detail['code'], detail['entity'], detail['source_ids'], detail['count']) == ('IMPORT_USER_ADDRESS_HELD', 'user', [user], 1)
    assert detail['message'] == (
        f'Das Archiv enthält die Anmeldeadresse {written.strip()}, die bereits zu einem anderen Konto dieser Organisation gehört. '
        'Der Import würde dieses Konto sperren und wurde nicht ausgeführt; es wurde nichts geändert.')


@pytest.mark.no_db
def test_the_sentence_names_the_first_address_and_counts_the_others():
    accounts = {**ACCOUNTS, 'zora@example.test': str(uuid.uuid4()), 'bert@example.test': str(uuid.uuid4())}
    users = [{'id': f'u{i}', 'email': email} for i, email in enumerate(['zora@example.test', 'karl@example.test', 'bert@example.test'])]
    detail = refused(users, accounts)
    assert detail['count'] == 3 and detail['source_ids'] == ['u0', 'u1', 'u2']
    assert detail['message'].startswith('Das Archiv enthält die Anmeldeadresse bert@example.test und 2 weitere, die bereits zu anderen Konten')
    assert 'karl@' not in detail['message'] and 'zora@' not in detail['message']


@pytest.mark.no_db
def test_the_sentence_stays_short_for_a_large_archive_that_names_many_colleagues():
    """Many rows: 5,000 archived users name the addresses of 5,000 colleagues, two archived users share one address."""
    names = [f'user{i:05d}@example.test' for i in range(5000)]
    accounts = {**ACCOUNTS, **{name: str(uuid.uuid4()) for name in names}}
    users = [{'id': str(uuid.uuid4()), 'email': name} for name in names] + [{'id': str(uuid.uuid4()), 'email': names[0].upper()}]
    detail = refused(users, accounts)
    assert detail['count'] == len(users) == len(detail['source_ids'])
    assert detail['message'].startswith('Das Archiv enthält die Anmeldeadresse user00000@example.test und 4999 weitere,')
    assert len(detail['message']) < 300
