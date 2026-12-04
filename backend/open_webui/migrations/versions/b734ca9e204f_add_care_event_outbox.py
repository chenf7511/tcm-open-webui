"""Durable collaboration notifications."""
import sqlalchemy as sa
from alembic import op
revision = 'b734ca9e204f'
down_revision = 'b733ca9e204f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('care_event_outbox', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('chat_id', sa.Text(), nullable=False), sa.Column('event_type', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False), sa.Column('delivered_at', sa.BigInteger()),
        sa.Column('attempts', sa.Integer(), nullable=False))
    op.create_index('ix_care_event_outbox_chat_id', 'care_event_outbox', ['chat_id'])


def downgrade():
    op.drop_table('care_event_outbox')
