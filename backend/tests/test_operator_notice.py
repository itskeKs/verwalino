"""Operator sub-processor notice: dry run, send, audit record and idempotency."""
import uuid
from datetime import date, datetime, timedelta, timezone

import psycopg2
import pytest

from app.core.security import hash_password
from app.engine.booking_day import booking_date
from tests.conftest import MIGRATOR_SYNC_URL
from tests.test_mail_service import FakeSMTP

NOTICE = "test-subprocessor-1"
SUBPROCESSOR = "Beispiel Cloud GmbH"
ACTION = "operator.subprocessor_notice.sent"


def today():
    """The day the notice reads as today: the German day (#749), not the UTC date or the host's."""
    return booking_date(datetime.now(timezone.utc))


@pytest.fixture
def notice_org(monkeypatch):
    """One organization with an active OWNER_ADMIN, visible to the command only."""
    FakeSMTP.messages, FakeSMTP.calls, FakeSMTP.error = [], [], None
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", lambda *_a, **_k: pytest.fail("Unexpected TLS transport"))
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("INSERT INTO organization (id, name) VALUES (%s, %s)", (str(org_id), "Muster GmbH"))
        cursor.execute('INSERT INTO "user" (id, organization_id, email, password_hash, display_name)'
                       " VALUES (%s, %s, %s, %s, %s)",
                       (str(user_id), str(org_id), "chef@muster.de", hash_password("testpass1234"), "C. Muster"))
        cursor.execute("INSERT INTO membership (id, organization_id, user_id, role) VALUES (%s, %s, %s, 'OWNER_ADMIN')",
                       (str(uuid.uuid4()), str(org_id), str(user_id)))
    yield org_id, "chef@muster.de"
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM audit_event WHERE organization_id=%s", (str(org_id),))
        cursor.execute("DELETE FROM membership WHERE organization_id=%s", (str(org_id),))
        cursor.execute('DELETE FROM "user" WHERE organization_id=%s', (str(org_id),))
        cursor.execute("DELETE FROM organization WHERE id=%s", (str(org_id),))


def audit_rows(org_id):
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT action, payload_diff FROM audit_event WHERE organization_id=%s", (str(org_id),))
        return cursor.fetchall()


@pytest.mark.asyncio
async def test_dry_run_lists_recipients_without_sending_or_recording(notice_org):
    from app import operator_notice
    org_id, email = notice_org
    result = await operator_notice.run(notice_id=NOTICE, subprocessor=SUBPROCESSOR,
                                       effective_date=today() + timedelta(days=31), dry_run=True,
                                       organization_ids=[org_id])
    assert result.recipients == [(org_id, email)]
    assert (result.sent, result.skipped) == (0, 0)
    assert FakeSMTP.messages == []
    assert audit_rows(org_id) == []


@pytest.mark.asyncio
async def test_send_delivers_notice_mail_and_records_one_audit_event(notice_org):
    from app import operator_notice
    org_id, email = notice_org
    effective = today() + timedelta(days=31)
    result = await operator_notice.run(notice_id=NOTICE, subprocessor=SUBPROCESSOR,
                                       effective_date=effective, organization_ids=[org_id])
    assert result.recipients == [(org_id, email)]
    assert (result.sent, result.skipped) == (1, 0)
    assert len(FakeSMTP.messages) == 1
    raw = FakeSMTP.messages[-1][0].decode()
    assert email in raw and SUBPROCESSOR in raw
    assert "Reply-To: " in raw
    assert effective.strftime("%d.%m.%Y") in raw
    assert (today() + timedelta(days=21)).strftime("%d.%m.%Y") in raw
    assert "Hosted-Verwaltino" not in raw
    rows = audit_rows(org_id)
    assert len(rows) == 1
    action, payload = rows[0]
    assert action == ACTION
    assert payload["notice_id"] == NOTICE
    assert payload["subprocessor"] == SUBPROCESSOR
    assert payload["recipient"] == email
    assert payload["effective_date"] == effective.isoformat()
    assert payload["objection_deadline"] == (today() + timedelta(days=21)).isoformat()


@pytest.mark.asyncio
async def test_second_run_for_the_same_notice_id_sends_nothing(notice_org):
    from app import operator_notice
    org_id, email = notice_org
    args = {"notice_id": NOTICE, "subprocessor": SUBPROCESSOR,
            "effective_date": today() + timedelta(days=31), "organization_ids": [org_id]}
    assert (await operator_notice.run(**args)).sent == 1
    again = await operator_notice.run(**args)
    assert (again.sent, again.skipped) == (0, 1)
    assert again.recipients == [(org_id, email)]
    assert len(FakeSMTP.messages) == 1
    assert len(audit_rows(org_id)) == 1


@pytest.mark.asyncio
async def test_effective_date_less_than_thirty_days_after_sending_is_refused(notice_org):
    from app import operator_notice
    org_id, _ = notice_org
    with pytest.raises(RuntimeError):
        await operator_notice.run(notice_id=NOTICE, subprocessor=SUBPROCESSOR,
                                  effective_date=today() + timedelta(days=29),
                                  organization_ids=[org_id])
    assert FakeSMTP.messages == []
    assert audit_rows(org_id) == []


@pytest.fixture
def notice_org_two_admins(notice_org):
    """A second active OWNER_ADMIN in the same organization."""
    second_id, second_email = uuid.uuid4(), f"zweite-{uuid.uuid4().hex}@muster.de"
    org_id, _ = notice_org
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute('INSERT INTO "user" (id, organization_id, email, password_hash, display_name, is_active)'
                       " VALUES (%s, %s, %s, %s, %s, true)",
                       (str(second_id), str(org_id), second_email, hash_password("testpass1234"), "Z. Zweite"))
        cursor.execute("INSERT INTO membership (id, organization_id, user_id, role) VALUES (%s, %s, %s, 'OWNER_ADMIN')",
                       (str(uuid.uuid4()), str(org_id), str(second_id)))
    yield org_id, second_email
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM membership WHERE user_id=%s", (str(second_id),))
        cursor.execute('DELETE FROM "user" WHERE id=%s', (str(second_id),))


@pytest.mark.asyncio
async def test_every_administrator_receives_the_notice_and_a_repeat_sends_nothing(notice_org_two_admins):
    from app import operator_notice
    org_id, second_email = notice_org_two_admins
    args = {"notice_id": NOTICE, "subprocessor": SUBPROCESSOR,
            "effective_date": today() + timedelta(days=31), "organization_ids": [org_id]}
    result = await operator_notice.run(**args)
    assert sorted(email for _, email in result.recipients) == sorted(["chef@muster.de", second_email])
    assert (result.sent, result.skipped) == (2, 0)
    assert len(FakeSMTP.messages) == 2
    assert len(audit_rows(org_id)) == 2
    again = await operator_notice.run(**args)
    assert (again.sent, again.skipped) == (0, 2)
    assert len(FakeSMTP.messages) == 2
    assert len(audit_rows(org_id)) == 2


# The Berlin day of each hand-over decides the objection deadline and the 30-day lead (#1364).
EVENING = datetime.fromisoformat("2026-06-01T21:30:00+00:00")  # 23:30 on 1 June in Berlin (CEST)
AFTER_MIDNIGHT = datetime.fromisoformat("2026-06-01T22:30:00+00:00")  # 00:30 on 2 June in Berlin, still 1 June in UTC


def patch_clock(monkeypatch, now_of):
    """Make the command read now_of() as the current instant."""
    from app import operator_notice

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now_of()

    monkeypatch.setattr(operator_notice, "datetime", Clock)


@pytest.fixture
def midnight_clock(monkeypatch):
    """Midnight passes between two notices: EVENING until the first notice has been handed to the mail transport and
    its day read again, AFTER_MIDNIGHT from the next read on."""
    reads_after_handover = []

    def now():
        if not FakeSMTP.messages:
            return EVENING
        reads_after_handover.append(None)
        return EVENING if len(reads_after_handover) == 1 else AFTER_MIDNIGHT

    patch_clock(monkeypatch, now)


@pytest.fixture
def midnight_in_handover(monkeypatch):
    """Midnight passes while a notice is handed over: EVENING until the mail transport has accepted the first notice,
    AFTER_MIDNIGHT from then on."""
    patch_clock(monkeypatch, lambda: AFTER_MIDNIGHT if FakeSMTP.messages else EVENING)


def delivered():
    """The raw text of every notice handed to the mail transport, by recipient address."""
    return {to[0]: raw.decode() for raw, _sender, to in FakeSMTP.messages}


def recorded(org_id):
    """(recipient, effective_date, objection_deadline) of every audit event of the organization, by recipient."""
    return {payload["recipient"]: (payload["effective_date"], payload["objection_deadline"])
            for _action, payload in audit_rows(org_id)}


@pytest.mark.asyncio
async def test_each_recipient_gets_the_objection_deadline_of_the_berlin_day_it_is_sent(notice_org_two_admins, midnight_clock):
    """Midnight passes between the two administrators; 2 July is 30 days after 2 June, so both may be told."""
    from app import operator_notice
    org_id, second_email = notice_org_two_admins
    result = await operator_notice.run(notice_id=NOTICE, subprocessor=SUBPROCESSOR, effective_date=date(2026, 7, 2),
                                       organization_ids=[org_id])
    assert (result.sent, result.failed) == (2, [])
    sent = delivered()
    assert "22.06.2026" in sent["chef@muster.de"] and "23.06.2026" not in sent["chef@muster.de"]
    assert "23.06.2026" in sent[second_email] and "22.06.2026" not in sent[second_email]
    assert recorded(org_id) == {"chef@muster.de": ("2026-07-02", "2026-06-22"),
                                second_email: ("2026-07-02", "2026-06-23")}


@pytest.mark.asyncio
async def test_a_recipient_reached_after_midnight_without_thirty_days_of_lead_is_refused_and_not_recorded(
        notice_org_two_admins, midnight_clock):
    """1 July is 30 days after 1 June, but 29 days after 2 June: the second administrator gets no shortened notice."""
    from app import operator_notice
    org_id, second_email = notice_org_two_admins
    result = await operator_notice.run(notice_id=NOTICE, subprocessor=SUBPROCESSOR, effective_date=date(2026, 7, 1),
                                       organization_ids=[org_id])
    assert (result.sent, result.skipped) == (1, 0)
    assert result.failed == [(org_id, second_email)]
    sent = delivered()
    assert list(sent) == ["chef@muster.de"]
    assert "22.06.2026" in sent["chef@muster.de"] and "01.07.2026" in sent["chef@muster.de"]
    assert recorded(org_id) == {"chef@muster.de": ("2026-07-01", "2026-06-22")}


@pytest.mark.asyncio
async def test_a_refused_late_recipient_is_sent_by_a_rerun_with_a_later_effective_date(notice_org_two_admins, midnight_clock):
    from app import operator_notice
    org_id, second_email = notice_org_two_admins
    args = {"notice_id": NOTICE, "subprocessor": SUBPROCESSOR, "organization_ids": [org_id]}
    first = await operator_notice.run(**args, effective_date=date(2026, 7, 1))
    assert (first.sent, first.failed) == (1, [(org_id, second_email)])
    with pytest.raises(RuntimeError):  # it is 2 June now: the same effective date is less than 30 days away
        await operator_notice.run(**args, effective_date=date(2026, 7, 1))
    assert len(FakeSMTP.messages) == 1 and len(audit_rows(org_id)) == 1
    again = await operator_notice.run(**args, effective_date=date(2026, 7, 2))
    assert (again.sent, again.skipped, again.failed) == (1, 1, [])
    assert "23.06.2026" in delivered()[second_email] and "02.07.2026" in delivered()[second_email]
    assert recorded(org_id) == {"chef@muster.de": ("2026-07-01", "2026-06-22"),
                                second_email: ("2026-07-02", "2026-06-23")}


@pytest.mark.asyncio
async def test_a_transport_failure_records_nothing_and_a_rerun_sends_the_notice(notice_org, midnight_clock):
    """Nothing is handed over until the rerun, so the clock stays on the evening of 1 June."""
    from app import operator_notice
    org_id, email = notice_org
    args = {"notice_id": NOTICE, "subprocessor": SUBPROCESSOR, "effective_date": date(2026, 7, 1),
            "organization_ids": [org_id]}
    FakeSMTP.error = TimeoutError("transport down")
    failed = await operator_notice.run(**args)
    assert (failed.sent, failed.failed) == (0, [(org_id, email)])
    assert audit_rows(org_id) == [] and FakeSMTP.messages == []
    FakeSMTP.error = None
    again = await operator_notice.run(**args)
    assert (again.sent, again.skipped, again.failed) == (1, 0, [])
    assert recorded(org_id) == {email: ("2026-07-01", "2026-06-22")}


@pytest.mark.asyncio
async def test_a_notice_handed_over_across_midnight_is_not_recorded_and_a_rerun_dates_it_from_its_own_day(
        notice_org, midnight_in_handover):
    """The transport accepts the notice at 23:30 on 1 June, but the day is 2 June when it returns: the mail's dates
    (22 June, 1 July) are one day short of 21 and 30 days from 2 June, so nothing is recorded and the run reports it."""
    from app import operator_notice
    org_id, email = notice_org
    args = {"notice_id": NOTICE, "subprocessor": SUBPROCESSOR, "organization_ids": [org_id]}
    first = await operator_notice.run(**args, effective_date=date(2026, 7, 1))
    assert (first.sent, first.failed) == (0, [(org_id, email)])
    assert len(FakeSMTP.messages) == 1 and audit_rows(org_id) == []
    assert "22.06.2026" in delivered()[email] and "01.07.2026" in delivered()[email]
    again = await operator_notice.run(**args, effective_date=date(2026, 7, 2))
    assert (again.sent, again.skipped, again.failed) == (1, 0, [])
    assert len(FakeSMTP.messages) == 2
    assert "23.06.2026" in delivered()[email] and "02.07.2026" in delivered()[email]
    assert recorded(org_id) == {email: ("2026-07-02", "2026-06-23")}
