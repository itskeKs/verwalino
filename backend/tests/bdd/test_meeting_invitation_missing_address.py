"""Bind the meeting invitation without an owner address specification."""
from pathlib import Path

import pytest
from pytest_bdd import scenario, scenarios

from tests.bdd.world import target_url

FEATURE = str(Path(__file__).resolve().parents[3] / 'features' / 'meeting_invitation_missing_address.feature')


# Sending the invitation needs an SMTP server. The installer takes only starttls or tls and the app accepts plain
# only on its own loopback, so the nightly's selfhost installation cannot reach the workflow's Mailpit; the
# other two scenarios send nothing and run there. The hosted leg and PR CI run this one.
@pytest.mark.skipif(bool(target_url()), reason='needs a mail server; the installation of an external target has none')
@scenario(FEATURE, 'A sending attempt stays in the history when a postal address is removed again')
def test_a_sending_attempt_stays_in_the_history_when_a_postal_address_is_removed_again():
    pass


scenarios(FEATURE)
