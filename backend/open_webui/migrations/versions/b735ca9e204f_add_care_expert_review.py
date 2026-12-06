"""Hospital expert requests, exact opinion versions and dedicated OAuth grants."""
import sqlalchemy as sa
from alembic import op
revision = 'b735ca9e204f'
down_revision = 'b734ca9e204f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('care_expert_target', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('hospital_id', sa.Text(), sa.ForeignKey('care_hospital_workspace.id'), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False), sa.Column('name', sa.Text(), nullable=False),
        sa.Column('aliases', sa.JSON(), nullable=False), sa.Column('active', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('hospital_id', 'user_id'))
    op.create_index('ix_care_expert_target_hospital_id', 'care_expert_target', ['hospital_id'])
    op.create_table('care_expert_request', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('hospital_id', sa.Text(), nullable=False),
        sa.Column('resident_id', sa.Text(), sa.ForeignKey('hospital_resident.id'), nullable=False),
        sa.Column('target_id', sa.Text(), nullable=False), sa.Column('reviewer_id', sa.Text(), nullable=False),
        sa.Column('requester_id', sa.Text(), nullable=False), sa.Column('requester_name', sa.Text(), nullable=False),
        sa.Column('question', sa.Text(), nullable=False), sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('snapshot_digest', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False), sa.Column('delivered_version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False), sa.Column('updated_at', sa.BigInteger(), nullable=False))
    for name in ('hospital_id', 'resident_id', 'reviewer_id'):
        op.create_index('ix_care_expert_request_'+name, 'care_expert_request', [name])
    op.create_table('care_expert_version', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('request_id', sa.Text(), sa.ForeignKey('care_expert_request.id'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False), sa.Column('body', sa.Text(), nullable=False),
        sa.Column('body_digest', sa.Text(), nullable=False), sa.Column('author_id', sa.Text(), nullable=False),
        sa.Column('created_at', sa.BigInteger(), nullable=False), sa.Column('confirmed_at', sa.BigInteger()),
        sa.Column('delivered_at', sa.BigInteger()), sa.Column('delivery_request_id', sa.Text()),
        sa.Column('comparison', sa.Text(), nullable=False), sa.Column('compared_by', sa.Text()),
        sa.Column('clinical_use', sa.Text(), nullable=False), sa.Column('clinical_note', sa.Text(), nullable=False),
        sa.Column('clinical_actor', sa.Text()), sa.UniqueConstraint('request_id', 'version'))
    op.create_index('ix_care_expert_version_request_id', 'care_expert_version', ['request_id'])
    op.create_table('care_expert_oauth', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('kind', sa.Text(), nullable=False), sa.Column('document', sa.JSON(), nullable=False))
    op.create_index('ix_care_expert_oauth_kind', 'care_expert_oauth', ['kind'])


def downgrade():
    for table in ('care_expert_oauth', 'care_expert_version', 'care_expert_request', 'care_expert_target'):
        op.drop_table(table)
