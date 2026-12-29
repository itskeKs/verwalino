"""Drop the stored personal design: one design applies to everyone (#1577).

The stored choice is discarded, „warm“ included (owner decision on #1401). The downgrade
brings the column of 0175 back with its default and its constraint; the discarded values
do not return.
"""
from alembic import op

revision = '0253'
down_revision = '0252'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''
    ALTER TABLE public."user" DROP CONSTRAINT ck_user_design_theme, DROP COLUMN design_theme;
    ''')


def downgrade():
    op.execute('''
    ALTER TABLE public."user" ADD COLUMN design_theme varchar(8) NOT NULL DEFAULT 'klar'
      CONSTRAINT ck_user_design_theme CHECK (design_theme IN ('klar','warm'));
    ''')
