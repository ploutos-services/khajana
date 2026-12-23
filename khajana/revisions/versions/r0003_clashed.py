"""Held saves that clashed, where every worker sees them. body is text: what could not be kept as rows is still kept here."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = 'r0003'
down_revision = 'r0002'


def upgrade():
    op.create_table('khajana_clashed', sa.Column('id', sa.BigInteger, sa.Identity(always=True), primary_key=True),
                    sa.Column('digest', sa.Text, nullable=False, unique=True), sa.Column('program', sa.Text, nullable=False),
                    sa.Column('person', sa.Text), sa.Column('accepted', sa.DateTime(True), nullable=False),
                    sa.Column('body', sa.Text, nullable=False), sa.Column('why', JSONB, nullable=False))


def downgrade():
    op.drop_table('khajana_clashed')
