"""The downgrade refusal of revision 0228 counts what blocks it and names the way out (#1185).

Revision 0228 stores the period of a dunning draft without an Abrechnungskreis in `dunning_notice.period_start` and
`period_end`. Its `downgrade()` writes the period of an open owner draft back as a key and refuses while any other
notice holds one, because that period would be lost. The refusal names how many notices of each kind block it (no row
is named) and how to get out. The test reads the counts out of the message by their labels, not the sentence around
them. It runs the revision's own `downgrade()` in a transaction of the guarded disposable database and rolls it back,
like the other rehearsals of 0228, so what earlier tests of the session committed is untouched.
"""
import importlib
import re
from contextlib import contextmanager

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.test_dunning_principal_recheck import unscoped_lease
from tests.test_m7_dunning import JANUARY, JANUARY_AGAIN, JANUARY_THIRD, _issue_notice, _tenant_notice
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world

pytestmark = pytest.mark.asyncio

MIGRATION = 'migrations.versions.0228_dunning_notice_period'
KINDS = ('issued notices', 'tenant drafts', 'other')


@contextmanager
def rehearsal():
    """The migrator's connection with the revision's operations, inside a transaction that is rolled back."""
    from tests.conftest import MIGRATOR_SYNC_URL

    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Operations.context(MigrationContext.configure(connection)):
                    yield connection, importlib.import_module(MIGRATION)
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def refusal_of(connection, migration):
    """The message of the refusal of `downgrade()`; the refusal leaves the schema as it was (it ends in a savepoint)."""
    with pytest.raises(DBAPIError) as refusal:
        with connection.begin_nested():
            migration.downgrade()
    return str(refusal.value.orig)


def counted(message):
    """The number the message names for each kind of notice, read by the label of the kind."""
    return {kind: int(count) for kind, count in re.findall(rf"({'|'.join(KINDS)}): (\d+)", message)}


def set_aside_the_periods_of_other_tests(connection, mine):
    """Earlier tests of the session committed notices that hold a period; only the notices of this test keep theirs."""
    connection.execute(text('ALTER TABLE public.dunning_notice DISABLE TRIGGER USER'))
    connection.execute(text('UPDATE public.dunning_notice SET period_start=NULL, period_end=NULL '
                            'WHERE period_start IS NOT NULL AND id::text <> ALL(:mine)'), {'mine': mine})
    connection.execute(text('ALTER TABLE public.dunning_notice ENABLE TRIGGER USER'))


async def test_the_downgrade_names_how_many_issued_notices_and_tenant_drafts_hold_a_period_and_the_way_out(rent_world):
    """Three notices of one tenant without an Abrechnungskreis hold a period: two issued, one still a draft. The refusal
    says 2 and 1 (and 0 of every other kind), names no row, and says that a backup is the way out. An issued notice can be
    neither changed nor removed; once none holds a period, deleting the tenant draft is what lets the downgrade run."""
    w = rent_world
    async with api_client(w) as api:
        lease, _ = await unscoped_lease(api, w)
        issued = []
        for reference in (JANUARY, JANUARY_AGAIN):
            notice = await _tenant_notice(api, w, lease, *reference)
            await _issue_notice(api, notice['id'])
            issued.append(notice['id'])
        draft = (await _tenant_notice(api, w, lease, *JANUARY_THIRD))['id']
    mine = [*issued, draft]
    with rehearsal() as (connection, migration):
        set_aside_the_periods_of_other_tests(connection, mine)
        assert connection.scalar(text('SELECT count(*) FROM dunning_notice WHERE period_start IS NOT NULL')) == 3

        message = refusal_of(connection, migration)
        assert counted(message) == {'issued notices': 2, 'tenant drafts': 1, 'other': 0}
        assert 'backup' in message and message.startswith('Cannot downgrade 0228')
        assert not any(row in message for row in mine) and str(w['tenant']) not in message, 'no data of a row in the message'

        # A cancelled draft (the product never gives one a period) is neither of the two kinds: it is counted as the rest.
        # A cancelled notice is immutable, so the cancellation is taken back by rolling its savepoint back.
        cancellation = connection.begin_nested()
        connection.execute(text('UPDATE dunning_notice SET cancelled_at=now() WHERE id=:id'), {'id': draft})
        assert counted(refusal_of(connection, migration)) == {'issued notices': 2, 'tenant drafts': 0, 'other': 1}
        cancellation.rollback()

        # Without an issued notice that holds a period only the draft blocks, and deleting it clears the way.
        connection.execute(text('ALTER TABLE public.dunning_notice DISABLE TRIGGER USER'))
        connection.execute(text('UPDATE public.dunning_notice SET period_start=NULL, period_end=NULL WHERE id::text = ANY(:issued)'),
                           {'issued': issued})
        connection.execute(text('ALTER TABLE public.dunning_notice ENABLE TRIGGER USER'))
        assert counted(refusal_of(connection, migration)) == {'issued notices': 0, 'tenant drafts': 1, 'other': 0}
        connection.execute(text('DELETE FROM dunning_notice WHERE id=:id'), {'id': draft})
        connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))  # the deferred checks of the delete, before the ALTER TABLE
        migration.downgrade()
        assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name='dunning_notice' "
                                      "AND column_name IN ('period_start','period_end')")) == 0
