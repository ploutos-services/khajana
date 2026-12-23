"""khajana's own tables. A kind's table is made when the kind is described (khajana/postgres.py)."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = 'r0001'
down_revision = None


def upgrade():
    op.create_table('khajana_kind', sa.Column('name', sa.Text, primary_key=True), sa.Column('said', JSONB, nullable=False),
                    sa.Column('program', sa.Text, nullable=False),
                    sa.Column('described', sa.DateTime(True), server_default=sa.func.now(), nullable=False),
                    sa.Column('cleared', sa.DateTime(True)))
    op.create_table('khajana_looked', sa.Column('id', sa.BigInteger, sa.Identity(always=True), primary_key=True),
                    sa.Column('at', sa.DateTime(True), nullable=False), sa.Column('program', sa.Text, nullable=False),
                    sa.Column('person', sa.Text), sa.Column('kind', sa.Text, nullable=False),
                    sa.Column('given', sa.Boolean, nullable=False), sa.Column('which', JSONB, nullable=False),
                    sa.Column('asked', JSONB, nullable=False), sa.Column('request', sa.Text))
    op.create_table('khajana_saved', sa.Column('program', sa.Text, primary_key=True), sa.Column('id', sa.Text, primary_key=True),
                    sa.Column('digest', sa.Text, nullable=False), sa.Column('answer', JSONB, nullable=False),
                    sa.Column('at', sa.DateTime(True), server_default=sa.func.now(), nullable=False))
    op.create_index('ix_khajana_saved_at', 'khajana_saved', ['at'])
    op.create_index('ix_khajana_looked_at', 'khajana_looked', ['at'])
    op.execute("CREATE AGGREGATE khajana_merge(jsonb) (SFUNC = jsonb_concat, STYPE = jsonb, INITCOND = '{}')")


def downgrade():
    op.execute('DROP AGGREGATE khajana_merge(jsonb)')
    op.drop_table('khajana_saved')
    op.drop_table('khajana_looked')
    op.drop_table('khajana_kind')
