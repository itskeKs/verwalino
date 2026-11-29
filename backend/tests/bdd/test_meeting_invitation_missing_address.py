"""Bind the meeting invitation without an owner address specification."""
from pathlib import Path
from pytest_bdd import scenarios

scenarios(str(Path(__file__).resolve().parents[3] / 'features' / 'meeting_invitation_missing_address.feature'))
