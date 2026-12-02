"""Minimal permanent-deletion receipts and durable file cleanup."""

import sqlalchemy as sa
from alembic import op

revision = 'a62d87e1c950'
down_revision = '93e17b6c204a'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('customer_purge_receipt',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('actor_id', sa.Text(), nullable=False),
        sa.Column('actor_name', sa.Text(), nullable=False),
        sa.Column('binding', sa.Text(), nullable=False),
        sa.Column('record_ids', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False))
    op.create_table('customer_purge_file_job',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('request_id', sa.Text(), nullable=False),
        sa.Column('path', sa.Text(), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_attempt_at', sa.BigInteger(), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True))


def downgrade():
    op.drop_table('customer_purge_file_job')
    op.drop_table('customer_purge_receipt')
