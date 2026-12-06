"""Add resident directory and collaboration notes."""

import sqlalchemy as sa
from alembic import op

revision = '70c31e8a42df'
down_revision = '5e7a2c9d4b13'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'hospital_resident',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('number', sa.String(40), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('folder_id', sa.Text(), sa.ForeignKey('folder.id'), nullable=False, unique=True),
        sa.Column('chat_id', sa.String(), sa.ForeignKey('chat.id'), nullable=False, unique=True),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
        sa.Column('updated_by', sa.Text(), nullable=False),
        sa.UniqueConstraint('group_id', 'number', name='uq_hospital_resident_number'),
    )
    op.create_table(
        'hospital_feedback',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('author_id', sa.Text(), nullable=False),
        sa.Column('author_name', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_hospital_feedback_resident_id', 'hospital_feedback', ['resident_id'])


def downgrade():
    op.drop_table('hospital_feedback')
    op.drop_table('hospital_resident')
