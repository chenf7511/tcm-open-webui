"""Recoverable customer deletion and lifecycle audit."""

import sqlalchemy as sa
from alembic import op

revision = '93e17b6c204a'
down_revision = '81d42f9b53ea'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('hospital_resident', sa.Column('deleted_at', sa.BigInteger(), nullable=True))
    op.add_column('hospital_resident', sa.Column('deleted_by', sa.Text(), nullable=True))
    op.create_table(
        'hospital_resident_event',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), nullable=False),
        sa.Column('action', sa.Text(), nullable=False),
        sa.Column('actor_id', sa.Text(), nullable=False),
        sa.Column('actor_name', sa.Text(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_hospital_resident_event', 'hospital_resident_event', ['resident_id', 'created_at'])


def downgrade():
    op.drop_table('hospital_resident_event')
    op.drop_column('hospital_resident', 'deleted_by')
    op.drop_column('hospital_resident', 'deleted_at')
