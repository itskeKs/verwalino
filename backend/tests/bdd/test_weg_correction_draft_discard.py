from pathlib import Path
from pytest_bdd import scenarios

scenarios(str(Path(__file__).resolve().parents[3] / 'features' / 'weg_correction_draft_discard.feature'))
