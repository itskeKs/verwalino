"""The one IBAN check of the project: SEPA export, invoice proposals and anything else that must not store a wrong IBAN.

A valid checksum does not establish that the account exists. ``mod97`` also serves the creditor identifier check of
``services/sepa_export.py``.
"""
import re

# EPC geographical scope.
SEPA_COUNTRIES = frozenset('AD AL AT BE BG CH CY CZ DE DK EE ES FI FR GB GI GR HR HU IE IS IT LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS SE SI SK SM VA'.split())


def compact(value):
    if not isinstance(value, str):
        raise ValueError('Eine IBAN fehlt. Bitte prüfen Sie die Angaben beim Bankkonto und beim Kontakt des Mieters.')
    return ''.join(value.split()).upper()


def mod97(value):
    remainder = 0
    for character in value:
        digits = character if character.isascii() and character.isdigit() else str(ord(character)-55)
        for digit in digits:
            remainder = (remainder * 10 + int(digit)) % 97
    return remainder


IBAN_STRUCTURE = re.compile(r'[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}')


def validate_iban(value) -> str:
    value = compact(value)
    if not IBAN_STRUCTURE.fullmatch(value) or value[:2] not in SEPA_COUNTRIES:
        raise ValueError('Die IBAN ist ungültig. Sie muss aus einem SEPA-Land stammen und 15 bis 34 Zeichen haben.')
    return validate_person_iban(value)


def validate_person_iban(value) -> str:
    """Check a person's IBAN regardless of the country."""
    value = compact(value)
    if not IBAN_STRUCTURE.fullmatch(value):
        raise ValueError('Die IBAN ist ungültig. Eine IBAN beginnt mit zwei Buchstaben und zwei Prüfziffern und hat 15 bis 34 Zeichen.')
    if value[:2] == 'DE' and (len(value) != 22 or not value[4:].isdigit()):
        raise ValueError('Eine deutsche IBAN hat 22 Zeichen und besteht nach „DE“ nur aus Ziffern.')
    if mod97(value[4:] + value[:4]) != 1:
        raise ValueError('Die Prüfziffer der IBAN ist ungültig. Bitte prüfen Sie die IBAN.')
    return value
