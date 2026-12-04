"""Hospital workspaces and immutable shared-knowledge revisions."""
import sqlalchemy as sa
from alembic import op

revision = 'b731ca9e204f'
down_revision = 'a62d87e1c950'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('care_hospital_workspace',
        sa.Column('id', sa.Text(), sa.ForeignKey('group.id'), primary_key=True),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('owner_id', sa.Text(), nullable=False),
        sa.Column('model_id', sa.Text(), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.Column('knowledge_revision', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False))
    op.create_table('care_hospital_knowledge',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('hospital_id', sa.Text(), sa.ForeignKey('care_hospital_workspace.id'), nullable=False),
        sa.Column('title', sa.Text(), nullable=False), sa.Column('body', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False), sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('conditions', sa.Text(), nullable=False), sa.Column('author_id', sa.Text(), nullable=False),
        sa.Column('author_name', sa.Text(), nullable=False), sa.Column('confirmed_by', sa.Text(), nullable=True),
        sa.Column('created_at', sa.BigInteger(), nullable=False), sa.Column('updated_at', sa.BigInteger(), nullable=False))
    op.create_index('ix_care_hospital_knowledge_hospital_id', 'care_hospital_knowledge', ['hospital_id'])
    op.create_table('care_hospital_knowledge_version',
        sa.Column('id', sa.Text(), primary_key=True), sa.Column('hospital_id', sa.Text(), nullable=False),
        sa.Column('knowledge_id', sa.Text(), nullable=False), sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('document', sa.JSON(), nullable=False), sa.Column('actor_id', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False))
    op.create_index('ix_care_hospital_knowledge_version_hospital_id', 'care_hospital_knowledge_version', ['hospital_id'])
    op.create_index('ix_care_hospital_knowledge_version_knowledge_id', 'care_hospital_knowledge_version', ['knowledge_id'])


def downgrade():
    op.drop_table('care_hospital_knowledge_version')
    op.drop_table('care_hospital_knowledge')
    op.drop_table('care_hospital_workspace')
