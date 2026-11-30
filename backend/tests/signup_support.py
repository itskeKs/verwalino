"""Captured signup mail shared by API tests and hosted scenarios."""
import re
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import db
from app.core.config import settings
from app.core.legal_documents import AV_VERTRAG_VERSION, TERMS_VERSION
from tests.setup_support import fresh_setup as fresh_setup
from tests.test_mail_service import FakeSMTP

BODY = {"organization_name": "Hausverwaltung mit langem Namen GmbH", "admin_name": "Erika Mustermann",
        "email": " Signup@Example.test ", "password": "A-long-signup-password-123", "website": "",
        "terms_version": TERMS_VERSION, "av_version": AV_VERTRAG_VERSION}
MESSAGE = {"message": "Wenn die Adresse frei ist, haben wir eine E-Mail geschickt"}
REFUSED = {"detail": "Bestätigung nicht möglich. Bitte fordern Sie einen neuen Link an."}


@pytest.fixture
def signup_mail(monkeypatch):
    FakeSMTP.messages, FakeSMTP.calls, FakeSMTP.error = [], [], None
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", lambda *_a, **_k: pytest.fail("Unexpected TLS transport"))
    for name, value in {"public_host": "signup.example.test", "smtp_host": "127.0.0.1",
                        "smtp_port": 1025, "smtp_from": "verwaltung@example.invalid", "smtp_security": "plain",
                        "smtp_username": None, "smtp_password": None}.items():
        monkeypatch.setattr(settings, name, value, raising=False)
    return FakeSMTP


class SignupInspection:
    """Owner-only observations; HTTP sessions keep the restricted runtime role."""

    def __init__(self, connection):
        self.connection = connection

    async def execute(self, statement, parameters=None):
        await self.connection.execute(text('RESET ROLE'))
        try:
            return await self.connection.execute(statement, parameters or {})
        finally:
            await self.connection.execute(text('SET LOCAL ROLE app_rw'))

    async def scalar(self, statement, parameters=None):
        return (await self.execute(statement, parameters)).scalar()


def requests_end_their_tenant_context(connection):
    """A session factory on the test's one connection whose sessions end the tenant context they set.

    A request of the application sets `app.current_org_id` and `app.current_user_id` transaction-locally and its own
    transaction ends them. Here one transaction carries the whole test, so the context of an authenticated request
    (the sign-out of a new owner, say) would still be set for the next public sign-up, which the definer refuses
    while an organization is set.
    """
    class RequestSession(AsyncSession):
        async def close(self):
            await super().close()
            await connection.execute(text(
                "SELECT set_config('app.current_org_id', '', true), set_config('app.current_user_id', '', true)"))

    return async_sessionmaker(
        connection, class_=RequestSession, expire_on_commit=False, join_transaction_mode="create_savepoint")


@pytest_asyncio.fixture
async def signup(fresh_setup, signup_mail, monkeypatch):
    monkeypatch.setattr(settings, "deployment_mode", "hosted")
    client, connection = fresh_setup
    monkeypatch.setattr(db, "_session_factory", requests_end_their_tenant_context(connection))
    inspection = SignupInspection(connection)
    await inspection.execute(text("DELETE FROM public.signup_request"))
    return client, inspection, signup_mail


def confirmation_token(mail):
    message = BytesParser(policy=policy.default).parsebytes(mail.messages[-1][0])
    assert message["Subject"] == "Verwalino: E-Mail-Adresse bestätigen"
    body = message.get_content()
    assert "24 Stunden" in body
    link = re.search(r"https://signup.example.test/signup/confirm\?token=\S+", body)[0]
    return parse_qs(urlsplit(link).query)["token"][0]
