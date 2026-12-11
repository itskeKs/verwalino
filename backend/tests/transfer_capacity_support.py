"""Tighten the one capacity table in a test, whichever deployment branch the run reads."""
from dataclasses import replace

from app.core import transfer_capacity


def use_capacity(monkeypatch, capacity):
    """Both branches return `capacity`, so a test does not depend on the deployment mode of the run."""
    monkeypatch.setattr(transfer_capacity, "HOSTED_CAPACITY", capacity)
    monkeypatch.setattr(transfer_capacity, "SELFHOST_CAPACITY", capacity)


def tighten(monkeypatch, **limits):
    use_capacity(monkeypatch, replace(transfer_capacity.get_transfer_capacity(), **limits))
