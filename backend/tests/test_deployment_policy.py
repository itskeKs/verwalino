"""Deployment decisions remain explicit and reviewable in both modes."""

from dataclasses import FrozenInstanceError, asdict
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize("mode, expected", [
    ("selfhost", {
        "deployment_mode": "selfhost",
        "first_run_setup_enabled": True,
        "self_service_signup_enabled": False,
        "rate_limit_profile": "relaxed",
        "quota_enforcement": False,
    }),
    ("hosted", {
        "deployment_mode": "hosted",
        "first_run_setup_enabled": False,
        "self_service_signup_enabled": True,
        "rate_limit_profile": "strict",
        "quota_enforcement": True,
    }),
])
def test_policy_table_matches_the_mode_snapshot(mode, expected):
    from app.core.deployment_policy import DeploymentPolicy

    policy = DeploymentPolicy.for_mode(Settings(_env_file=None, deployment_mode=mode).deployment_mode)
    assert asdict(policy) == expected
    with pytest.raises(FrozenInstanceError):
        policy.first_run_setup_enabled = not policy.first_run_setup_enabled


def test_unconfigured_installations_default_to_selfhost(monkeypatch):
    monkeypatch.delenv("HV_DEPLOYMENT_MODE", raising=False)
    assert Settings(_env_file=None).deployment_mode == "selfhost"


@pytest.mark.parametrize("mode", ["hosted", "selfhost"])
def test_mode_is_read_from_the_environment(monkeypatch, mode):
    monkeypatch.setenv("HV_DEPLOYMENT_MODE", mode)
    assert Settings(_env_file=None).deployment_mode == mode


@pytest.mark.parametrize("mode", ["", "HOSTED", "self-host", "production", " hosted "])
def test_invalid_mode_is_refused_with_the_allowed_values(monkeypatch, mode):
    monkeypatch.setenv("HV_DEPLOYMENT_MODE", mode)
    with pytest.raises(ValidationError, match="'selfhost' or 'hosted'") as error:
        Settings(_env_file=None)
    assert error.value.errors()[0]["loc"] == ("deployment_mode",)


def test_architecture_documents_the_complete_policy_table():
    from dataclasses import fields
    from app.core.config import DeploymentMode
    from app.core.deployment_policy import DeploymentPolicy, RateLimitRules

    policies = [DeploymentPolicy.for_mode(mode) for mode in DeploymentMode]

    def display(value):
        return str(value).lower() if isinstance(value, bool) else str(value)

    expected = [
        "| Policy field | selfhost | hosted |",
        "| --- | --- | --- |",
        *(
            "| " + " | ".join([
                f"`{field.name}`",
                *(f"`{display(getattr(policy, field.name))}`" for policy in policies),
            ]) + " |"
            for field in fields(DeploymentPolicy)
        ),
        *(
            "| " + " | ".join([
                f"`rate_limit_rules.{field.name}`",
                *(f"`{display(getattr(policy.rate_limit_rules, field.name))}`" for policy in policies),
            ]) + " |"
            for field in fields(RateLimitRules)
        ),
    ]
    architecture = (Path(__file__).resolve().parents[2] / "docs/architecture.md").read_text()
    section = architecture.split("## Deployment modes\n", 1)[1].split("\n## ", 1)[0]
    actual = [line for line in section.splitlines() if line.startswith("|")]
    assert actual == expected


@pytest.mark.parametrize("mode,expected", [
    ("selfhost", (20, 10, 15, 15, 1, 15, 15, 100, 1000)),
    ("hosted", (10, 5, 15, 30, 2, 1440, 1440, 100, 1000)),
])
def test_rate_limit_rules_match_the_selected_profile(mode, expected):
    from dataclasses import astuple
    from app.core.deployment_policy import DeploymentPolicy

    rules = DeploymentPolicy.for_mode(Settings(_env_file=None, deployment_mode=mode).deployment_mode).rate_limit_rules
    assert astuple(rules) == expected
    with pytest.raises(FrozenInstanceError):
        rules.ip_failures = 1


@pytest.mark.parametrize('mode', ['selfhost', 'hosted'])
async def test_public_metadata_returns_public_facts_and_the_file_cap_without_caching(client_unauth, monkeypatch, mode):
    from app.core import legal_documents
    from app.core.config import settings
    from app.core.document_limits import MAX_UPLOAD_BYTES
    from app.main import app
    monkeypatch.setattr(settings, 'deployment_mode', mode)
    monkeypatch.setattr(settings, 'smtp_host', None)
    response = await client_unauth.get('/api/meta')
    assert response.status_code == 200
    expected = {'deployment_mode': mode, 'version': app.version, 'mail_available': False,
                'max_upload_bytes': MAX_UPLOAD_BYTES}
    if mode == 'hosted':
        expected['legal_documents'] = legal_documents.DOCUMENTS
    assert response.json() == expected
    assert type(response.json()['max_upload_bytes']) is int
    assert response.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.headers


@pytest.mark.parametrize('host,available', [('signup.example.test', True), (None, False),
    ('user:password@example.test', False), ('http://example.test', False)])
async def test_meta_reports_only_usable_mail_configuration(client_unauth, signup_mail, monkeypatch, host, available):
    from app.core.config import settings
    monkeypatch.setattr(settings, 'public_host', host)
    response = await client_unauth.get('/api/meta')
    assert response.json()['mail_available'] is available
    keys = set(response.json())
    assert {'deployment_mode', 'version', 'mail_available', 'max_upload_bytes'} <= keys
    assert ('legal_documents' in keys) is (response.json()['deployment_mode'] == 'hosted')


async def test_selfhost_smtp_and_public_host_enable_mail_and_public_metadata(client_unauth, signup_mail, monkeypatch):
    from app.core.config import DeploymentMode, settings
    from app.services.mail_service import password_reset_available

    monkeypatch.setattr(settings, 'deployment_mode', DeploymentMode.SELFHOST)
    assert password_reset_available(settings) is True
    response = await client_unauth.get('/api/meta')
    assert response.status_code == 200
    assert response.json()['deployment_mode'] == 'selfhost'
    assert response.json()['mail_available'] is True


def _mail_settings(**changes):
    """A Settings object (no .env file) with usable SMTP and exactly the link settings the test names."""
    values = {'smtp_host': '127.0.0.1', 'smtp_port': 1025, 'smtp_from': 'verwaltung@example.invalid',
              'smtp_security': 'plain', 'public_host': None, 'local_link_port': None, 'deployment_mode': 'selfhost'}
    return Settings(_env_file=None, **(values | changes))


@pytest.mark.no_db
@pytest.mark.parametrize('changes,origin', [
    # The portable installer publishes the app on 127.0.0.1:<port> and passes only the port (issue #580).
    ({'local_link_port': 18080}, 'http://127.0.0.1:18080'),
    ({'public_host': '', 'local_link_port': 1}, 'http://127.0.0.1:1'),
    ({'local_link_port': 65535}, 'http://127.0.0.1:65535'),
    # A valid public host always wins and keeps HTTPS; the port is not part of the link then.
    ({'public_host': 'verwaltung.example.org', 'local_link_port': 18080}, 'https://verwaltung.example.org'),
    ({'public_host': 'verwaltung.example.org'}, 'https://verwaltung.example.org'),
    ({'deployment_mode': 'hosted', 'public_host': 'signup.example.test', 'local_link_port': 18080},
     'https://signup.example.test'),
])
def test_mailbox_links_use_the_public_host_or_the_installers_loopback_port(changes, origin):
    from app.services.mail_service import password_reset_available, public_origin

    config = _mail_settings(**changes)
    assert public_origin(config) == origin
    assert password_reset_available(config) is True


@pytest.mark.no_db
@pytest.mark.parametrize('changes', [
    {},  # neither a host nor a port
    {'public_host': ''},
    {'deployment_mode': 'hosted', 'local_link_port': 18080},  # hosted never links over HTTP
    {'deployment_mode': 'hosted', 'public_host': '', 'local_link_port': 18080},
    {'public_host': 'bad..example.test', 'local_link_port': 18080},  # an invalid host is refused, never replaced
    {'public_host': 'https://verwaltung.example.org', 'local_link_port': 18080},
    {'public_host': 'verwaltung.example.org:8443', 'local_link_port': 18080},
    {'public_host': ' ', 'local_link_port': 18080},
    {'local_link_port': 0},
    {'local_link_port': 65536},
    {'local_link_port': -1},
])
def test_mailbox_links_are_refused_without_a_valid_origin(changes):
    from app.services.mail_service import MailConfigurationError, password_reset_available, public_origin

    config = _mail_settings(**changes)
    with pytest.raises(MailConfigurationError, match='HV_PUBLIC_HOST'):
        public_origin(config)
    assert password_reset_available(config) is False


@pytest.mark.no_db
@pytest.mark.parametrize('changes,available', [
    ({'public_host': None, 'local_link_port': 18080}, True),
    ({'public_host': None, 'local_link_port': None}, False),
    ({'public_host': None, 'local_link_port': 18080, 'deployment_mode': 'hosted'}, False),
    ({'public_host': 'bad..example.test', 'local_link_port': 18080}, False),
    ({'public_host': 'signup.example.test', 'local_link_port': 18080}, True),
])
async def test_meta_offers_mail_on_a_portable_install_with_smtp_and_only_the_link_port(
        client_unauth, signup_mail, monkeypatch, changes, available):
    from app.core.config import settings

    for field, value in changes.items():
        monkeypatch.setattr(settings, field, value)
    response = await client_unauth.get('/api/meta')
    assert response.status_code == 200
    assert response.json()['mail_available'] is available


from tests.signup_support import signup_mail as signup_mail  # noqa: E402,F401
