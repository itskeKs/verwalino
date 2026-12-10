"""The IBAN rule of a Laufendes Konto, the one the bank account route and the organization import both ask (#618, #980)."""

from __future__ import annotations

from typing import NamedTuple

# The account type that needs an IBAN: rent is paid into it and a dunning notice names it as the payment destination.
IBAN_REQUIRED_TYPE = "LAUFEND"
IBAN_REQUIRED = "Ein laufendes Konto braucht eine IBAN."


class IbanRefusal(NamedTuple):
    code: str
    message: str


def iban_refusal(account_type: str | None, iban: str | None) -> IbanRefusal | None:
    """The one rule of a Laufendes Konto: it needs an IBAN; None when the account may be saved as it is.

    A missing IBAN is one that is absent, empty or only whitespace. The callers read the facts, this decides:
    `POST /api/bank-accounts` from the request when an account is created, the organization import from the archived
    rows before it inserts any. Any other type may have none, and a blank IBAN of another type is not judged here: the
    route refuses it where a request sends one, an archive keeps it as the account was saved before that rule.
    """
    if account_type == IBAN_REQUIRED_TYPE and not (isinstance(iban, str) and iban.strip()):
        return IbanRefusal("bank_account_iban_required", IBAN_REQUIRED)
    return None
