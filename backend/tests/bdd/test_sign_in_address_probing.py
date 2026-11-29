"""Bind the sign-in address probing feature to the shared step library."""
from pathlib import Path

from pytest_bdd import scenarios

scenarios(str(Path(__file__).resolve().parents[3] / "features/sign_in_address_probing.feature"))
