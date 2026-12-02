"""Persistent intake, care drafts and follow-up tasks."""

import sqlalchemy as sa
from alembic import op

revision = '81d42f9b53ea'
down_revision = '70c31e8a42df'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'customer_care_state',
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), primary_key=True),
        sa.Column('intake', sa.JSON(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('active_plan_id', sa.Text(), nullable=True),
    )
    op.create_table(
        'customer_care_document',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('input_digest', sa.Text(), nullable=False),
        sa.Column('source', sa.JSON(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('adopted_body', sa.Text(), nullable=True),
        sa.Column('adopted_at', sa.BigInteger(), nullable=True),
        sa.Column('adopted_by', sa.Text(), nullable=True),
        sa.Column('author_id', sa.Text(), nullable=False),
        sa.Column('author_name', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('resident_id', 'kind', 'input_digest', name='uq_customer_care_document_input'),
    )
    op.create_index('ix_customer_care_document_resident', 'customer_care_document', ['resident_id', 'created_at'])
    op.create_table(
        'customer_care_task',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), nullable=False),
        sa.Column('plan_id', sa.Text(), sa.ForeignKey('customer_care_document.id'), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('due_at', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('announced_at', sa.BigInteger(), nullable=True),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('response', sa.JSON(), nullable=True),
        sa.Column('author_id', sa.Text(), nullable=False),
        sa.Column('author_name', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_customer_care_task_due', 'customer_care_task', ['status', 'due_at'])


def downgrade():
    op.drop_table('customer_care_task')
    op.drop_table('customer_care_document')
    op.drop_table('customer_care_state')
