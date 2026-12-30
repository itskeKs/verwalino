"""Add the statutory base rate for the first half of 2027 (#415)."""
from alembic import op

revision = '0254'
down_revision = '0253'
branch_labels = None
depends_on = None


# Deutsche Bundesbank, Basiszinssatz nach § 247 BGB, effective 1 January 2027:
# https://www.bundesbank.de/de/bundesbank/organisation/agb-und-regelungen/basiszinssatz-607820
# Press release of 22 December 2026:
# https://www.bundesbank.de/de/presse/pressemitteilungen/bekanntgabe-des-basiszinssatzes-zum-1-januar-2027-anpassung-auf-2-02--1019710
def upgrade():
    op.execute("INSERT INTO public.base_interest_rate (valid_from, rate_percent) VALUES ('2027-01-01', 2.02)")


def downgrade():
    op.execute("DELETE FROM public.base_interest_rate WHERE valid_from = '2027-01-01'")
