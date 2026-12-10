"""The import applies the IBAN rule of a Laufendes Konto to the bank accounts of an archive (issue #980).

The route (`POST /api/bank-accounts`) refuses a `LAUFEND` account without an IBAN since #618; the import copied
`bank_account` rows as they came, so a Laufendes Konto without an IBAN could still arrive by an archive. The rule is one
function (`app.engine.bank_account_iban.iban_refusal`) that the route and the import both call: the decision tests run
without a database, the HTTP tests export an organization, take the IBAN out of the archive and import it.
"""
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import import_target as import_target, repack, source_organization_deleted
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401

IBAN = 'DE89370400440532013000'
REQUIRED = 'Ein laufendes Konto braucht eine IBAN.'
NOTHING_CHANGED = 'Der Import wurde nicht ausgeführt; es wurde nichts geändert.'
CODE = 'IMPORT_BANK_ACCOUNT_IBAN_REQUIRED'


def account(label, account_type='LAUFEND', iban=IBAN, identity=None):
    return {'id': identity or str(uuid.uuid4()), 'account_type': account_type, 'label': label, 'iban': iban}


def refused(*accounts):
    from app.services.organization_import_service import refuse_laufend_accounts_without_iban
    with pytest.raises(HTTPException) as caught:
        refuse_laufend_accounts_without_iban({'bank_account': list(accounts)})
    assert caught.value.status_code == 422
    return caught.value.detail


@pytest.mark.no_db
@pytest.mark.parametrize('iban', [None, '', '   ', '\t\n ', 12345])
def test_a_laufendes_konto_without_a_usable_iban_is_refused_by_the_rule(iban):
    from app.engine.bank_account_iban import IbanRefusal, iban_refusal
    assert iban_refusal('LAUFEND', iban) == IbanRefusal('bank_account_iban_required', REQUIRED)


@pytest.mark.no_db
@pytest.mark.parametrize('account_type, iban', [
    ('LAUFEND', IBAN), ('LAUFEND', '  DE02120300000000202051 '),
    ('RUECKLAGE', None), ('KAUTION', None), ('RUECKLAGE', ''), ('KAUTION', '   '), ('RUECKLAGE', IBAN),
])
def test_every_other_case_is_not_refused_by_the_rule(account_type, iban):
    from app.engine.bank_account_iban import iban_refusal
    # Only a Laufendes Konto needs an IBAN; a blank IBAN of another type is the update route's concern, not this rule's.
    assert iban_refusal(account_type, iban) is None


@pytest.mark.no_db
def test_the_route_and_the_import_both_ask_the_one_rule(monkeypatch):
    """A rule copied into either place instead of called would not follow this stand-in."""
    from app.api.bank_accounts import clean_iban
    from app.engine import bank_account_iban
    from app.engine.bank_account_iban import IbanRefusal
    monkeypatch.setattr(bank_account_iban, 'iban_refusal', lambda account_type, iban: IbanRefusal('stand_in_code', 'Stand-in sentence.'))
    with pytest.raises(HTTPException) as route:
        clean_iban(IBAN, account_type='RUECKLAGE')
    assert route.value.detail == {'code': 'stand_in_code', 'field': 'iban', 'message': 'Stand-in sentence.'}
    detail = refused(account('Rücklage', 'RUECKLAGE'))
    assert detail['code'] == CODE and 'Stand-in sentence.' in detail['message']


@pytest.mark.no_db
def test_the_route_keeps_its_answers_for_every_type_and_input():
    from app.api.bank_accounts import IBAN_BLANK, clean_iban
    for blank in (None, '', '  '):
        with pytest.raises(HTTPException) as caught:
            clean_iban(blank, account_type='LAUFEND')
        assert caught.value.detail == {'code': 'bank_account_iban_required', 'field': 'iban', 'message': REQUIRED}
    assert clean_iban(None, account_type='KAUTION') is None and clean_iban(None) is None
    assert clean_iban(f' {IBAN}\t', account_type='LAUFEND') == IBAN
    for given in ('', '   '):
        with pytest.raises(HTTPException) as caught:
            clean_iban(given, account_type='RUECKLAGE')
        assert caught.value.detail == {'code': 'bank_account_iban_blank', 'field': 'iban', 'message': IBAN_BLANK}


@pytest.mark.no_db
@pytest.mark.parametrize('rows', [
    [],
    [account('Hauskonto')],
    [account('Hauskonto', iban='  DE02120300000000202051 ')],
    [account('Rücklage', 'RUECKLAGE', None), account('Kaution', 'KAUTION', None)],
    [account('Altes Konto', 'RUECKLAGE', '   '), account('Hauskonto')],  # a legacy blank IBAN of another type is not this rule's
])
def test_an_archive_whose_laufende_konten_have_an_iban_is_not_refused(rows):
    from app.services.organization_import_service import refuse_laufend_accounts_without_iban
    refuse_laufend_accounts_without_iban({'bank_account': rows})
    # An archive without any account row is no refusal either.
    refuse_laufend_accounts_without_iban({})


@pytest.mark.no_db
@pytest.mark.parametrize('iban', [None, '', '   '])
def test_a_laufendes_konto_without_an_iban_is_refused_naming_the_account_and_the_row(iban):
    identity = str(uuid.uuid4())
    detail = refused(account('Rücklage', 'RUECKLAGE', None), account('Hauskonto', iban=iban, identity=identity), account('Girokonto'))
    assert detail == {
        'message': f'Das laufende Konto „Hauskonto“ im Archiv hat keine IBAN. {REQUIRED} {NOTHING_CHANGED}',
        'code': CODE, 'entity': 'bank_account', 'source_ids': [identity], 'count': 1}


@pytest.mark.no_db
def test_the_sentence_names_the_first_account_by_label_and_counts_the_others():
    ids = [str(uuid.UUID(int=n)) for n in (3, 1, 2)]
    detail = refused(account('Zora', iban=None, identity=ids[0]), account('Anna', iban='', identity=ids[1]),
                     account('Berta', iban=' ', identity=ids[2]), account('Girokonto'), account('Rücklage', 'RUECKLAGE', None))
    assert detail['count'] == 3 and detail['source_ids'] == sorted(ids)
    assert detail['message'] == (f'Das laufende Konto „Anna“ und 2 weitere laufende Konten im Archiv haben keine IBAN. '
                                 f'{REQUIRED} {NOTHING_CHANGED}')


@pytest.mark.no_db
def test_an_account_without_a_label_is_named_as_such():
    detail = refused(account('', iban=None))
    assert detail['message'].startswith('Das laufende Konto ohne Bezeichnung im Archiv hat keine IBAN.')


@pytest.mark.no_db
def test_the_sentence_stays_short_for_a_long_label_and_for_many_accounts():
    """Representative long input: a label of 2,000 characters and 5,000 accounts without an IBAN."""
    detail = refused(account('x' * 2000, iban=None))
    assert '„' + 'x' * 255 + '“' in detail['message'] and len(detail['message']) < 450  # the label is cut to its 255 characters
    rows = [account(f'Konto {n:05d}', iban=None) for n in range(5000)] + [account('Mit IBAN')]
    detail = refused(*rows)
    assert detail['count'] == len(detail['source_ids']) == 5000
    assert detail['message'].startswith('Das laufende Konto „Konto 00000“ und 4999 weitere laufende Konten im Archiv haben keine IBAN.')
    assert len(detail['message']) < 400


async def archive_of(world, *accounts):
    """The archive of the organization after it saved the given accounts (label, type, IBAN or None) in its property."""
    saved = {}
    async with api_client(world) as api:
        for label, account_type, iban in accounts:
            body = {'property_id': str(world['property']), 'account_type': account_type, 'label': label}
            answer = await api.post('/api/bank-accounts', json={**body, **({'iban': iban} if iban else {})})
            assert answer.status_code == 201, answer.text
            saved[label] = answer.json()['id']
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    return saved, unpack(archive.content)


def with_iban(files, identity, iban):
    """The archive with the IBAN of one account replaced in its `bank_account` rows."""
    rows = []
    for line in files['entities/bank_account.jsonl'].splitlines():
        row = json.loads(line)
        if row['id'] == identity:
            assert row['iban'] == IBAN
            row['iban'] = iban
        rows.append(json.dumps(row).encode() + b'\n')
    return {**files, 'entities/bank_account.jsonl': b''.join(rows)}


async def written(db, target):
    """What the destination holds: its rows per table that the archive would fill."""
    return {table: await db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), target)
            for table in ('property', 'bank_account', 'person', 'lease_agreement', 'audit_event')}


@pytest.mark.parametrize('stripped', [None, '', '   '])
async def test_import_refuses_a_laufendes_konto_without_an_iban_and_writes_nothing(rent_world, import_target, rent_db, export_store, stripped):
    saved, files = await archive_of(rent_world, ('Hauskonto', 'LAUFEND', IBAN), ('Rücklage Haus', 'RUECKLAGE', None))
    files = with_iban(files, saved['Hauskonto'], stripped)
    before = await written(rent_db, import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
    assert answer.status_code == 422, answer.text
    # Stable code, the archived row by its archived identity, and a German sentence that names the account.
    assert answer.json()['detail'] == {
        'message': f'Das laufende Konto „Hauskonto“ im Archiv hat keine IBAN. {REQUIRED} {NOTHING_CHANGED}',
        'code': CODE, 'entity': 'bank_account', 'source_ids': [saved['Hauskonto']], 'count': 1}
    assert await written(rent_db, import_target) == before == {table: 0 for table in before}
    assert await rent_db.scalar(text('SELECT name FROM organization WHERE id=:org'), import_target) == 'Empty target'
    await rent_db.rollback()


async def test_import_still_restores_the_accounts_of_a_valid_export(rent_world, import_target, rent_db, export_store):
    saved, files = await archive_of(rent_world, ('Hauskonto', 'LAUFEND', IBAN), ('Rücklage Haus', 'RUECKLAGE', None),
                                    ('Kaution Haus', 'KAUTION', None))
    await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('org.tar.gz', repack(files))})
        assert answer.status_code == 200, answer.text
        mapping = answer.json()['id_map']['bank_account']
        listed = await api.get('/api/bank-accounts')
    assert listed.status_code == 200, listed.text
    assert {row['id']: (row['label'], row['account_type'], row['iban']) for row in listed.json()} == {
        mapping[saved['Hauskonto']]: ('Hauskonto', 'LAUFEND', IBAN),
        mapping[saved['Rücklage Haus']]: ('Rücklage Haus', 'RUECKLAGE', None),
        mapping[saved['Kaution Haus']]: ('Kaution Haus', 'KAUTION', None)}
