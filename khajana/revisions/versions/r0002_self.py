"""Which application's rows these are, so that a copy pointed at another's database is refused."""
import sqlalchemy as sa
from alembic import op

revision = 'r0002'
down_revision = 'r0001'


def upgrade():
    op.create_table('khajana_self', sa.Column('name', sa.Text, primary_key=True))


def downgrade():
    op.drop_table('khajana_self')
