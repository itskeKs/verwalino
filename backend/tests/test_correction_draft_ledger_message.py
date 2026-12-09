"""The sentence of a correction draft that cannot be deleted names only steps the Rücklagenbuch offers (#1178).

A correction draft with reserve-ledger entries of its own is not deleted (`SETTLEMENT_DELETE_HAS_LEDGER`), and its sentence says
how to go on. It names the labels of the buttons the Rücklagenbuch shows on the entries (`ReserveLedgerPanel.tsx`: „Korrektur
zurücknehmen“ on an Entnahmekorrektur or a Sonstige Korrektur, „Korrektur ändern / löschen“ on a Zuführungskorrektur), and says
that the link of a booked payment stays, so that the draft can only be finalized with it. The sentences are written here by hand,
word for word; the states they are shown in are covered with the database in `test_weg_correction_draft_deletion.py`. Nothing here
needs the database.
"""
from pathlib import Path

import pytest

from app.services.reserve_ledger_service import PAYMENT_LINK_STAYS, REDUCE_LABEL, TAKE_BACK_LABEL, CorrectionEntries
from app.services.weg_settlement_service import correction_draft_ledger_message

pytestmark = pytest.mark.no_db

PANEL = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'components' / 'ReserveLedgerPanel.tsx'

BASE = 'Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht werden.'
LINK = 'Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden; der Korrekturentwurf kann nur mit ihr finalisiert werden.'
TAKE_BACK = '„Korrektur zurücknehmen“'
REDUCE = '„Korrektur ändern / löschen“'


@pytest.mark.parametrize(('labels', 'link', 'sentence'), [
    ((TAKE_BACK_LABEL,), False,
     f'{BASE} Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit {TAKE_BACK} auf und finalisieren Sie danach den Korrekturentwurf.'),
    ((REDUCE_LABEL,), False,
     f'{BASE} Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit {REDUCE} auf und finalisieren Sie danach den Korrekturentwurf.'),
    ((TAKE_BACK_LABEL, REDUCE_LABEL), False,
     f'{BASE} Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit {TAKE_BACK} oder {REDUCE} auf und finalisieren Sie danach den Korrekturentwurf.'),
    ((), False, f'{BASE} Finalisieren Sie den Korrekturentwurf.'),
    ((), True, f'{BASE} {LINK}'),
    ((REDUCE_LABEL,), True,
     f'{BASE} Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im Rücklagenbuch mit {REDUCE} auf. {LINK}'),
    ((TAKE_BACK_LABEL, REDUCE_LABEL), True,
     f'{BASE} Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im Rücklagenbuch mit {TAKE_BACK} oder {REDUCE} auf. {LINK}'),
], ids=['take-back', 'reduce', 'both', 'nothing-left', 'link-only', 'link-and-reduce', 'link-and-both'])
def test_the_sentence_names_the_steps_that_are_offered_and_says_what_stays(labels, link, sentence):
    assert correction_draft_ledger_message(CorrectionEntries(labels, link)) == sentence


def test_the_sentence_of_a_link_says_what_the_refusal_of_taking_it_back_says():
    """One sentence for both: the page refuses the take-back of a link with the first half of what the draft's sentence says."""
    assert PAYMENT_LINK_STAYS['message'].removesuffix('.') in LINK


@pytest.mark.parametrize('label', [TAKE_BACK_LABEL, REDUCE_LABEL])
def test_the_panel_offers_every_label_the_sentence_names_as_a_button_and_a_dialog(label):
    """The frontend test of the panel pins the same words as button names; this ties them to the words of the backend."""
    panel = PANEL.read_text()
    assert f'>{label}</button>' in panel and f'<DialogTitle>{label}</DialogTitle>' in panel
