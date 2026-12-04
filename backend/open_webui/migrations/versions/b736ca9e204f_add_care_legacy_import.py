"""Source identity links and immutable historical archive imports."""
import sqlalchemy as sa
from alembic import op
revision = 'b736ca9e204f'
down_revision = 'b735ca9e204f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('care_legacy_identity', sa.Column('id',sa.Text(),primary_key=True),
        sa.Column('namespace',sa.Text(),nullable=False), sa.Column('source_user_id',sa.Text(),nullable=False),
        sa.Column('source_principal_id',sa.Text(),nullable=False), sa.Column('user_id',sa.Text(),sa.ForeignKey('user.id'),nullable=False),
        sa.Column('source_status',sa.Text(),nullable=False), sa.Column('created_at',sa.BigInteger(),nullable=False),
        sa.UniqueConstraint('namespace','source_user_id'))
    op.create_index('ix_care_legacy_identity_user_id','care_legacy_identity',['user_id'])
    op.create_table('care_legacy_archive', sa.Column('id',sa.Text(),primary_key=True),
        sa.Column('namespace',sa.Text(),nullable=False), sa.Column('source_case_id',sa.Text(),nullable=False),
        sa.Column('hospital_id',sa.Text(),nullable=False),
        sa.Column('resident_id',sa.Text(),sa.ForeignKey('hospital_resident.id'),nullable=False),
        sa.Column('source_revision',sa.Integer(),nullable=False), sa.Column('source_digest',sa.Text(),nullable=False),
        sa.Column('sections',sa.JSON(),nullable=False), sa.Column('imported_at',sa.BigInteger(),nullable=False),
        sa.Column('source_updated_at',sa.Text(),nullable=False), sa.UniqueConstraint('namespace','source_case_id'))
    for name in ('hospital_id','resident_id'):
        op.create_index('ix_care_legacy_archive_'+name,'care_legacy_archive',[name])
    op.create_table('care_legacy_revision',sa.Column('id',sa.Text(),primary_key=True),
        sa.Column('archive_id',sa.Text(),sa.ForeignKey('care_legacy_archive.id'),nullable=False),
        sa.Column('source_revision',sa.Integer(),nullable=False), sa.Column('source_digest',sa.Text(),nullable=False),
        sa.Column('raw_file',sa.Text(),nullable=False),sa.Column('imported_at',sa.BigInteger(),nullable=False),
        sa.UniqueConstraint('archive_id','source_digest'))
    op.create_index('ix_care_legacy_revision_archive_id','care_legacy_revision',['archive_id'])


def downgrade():
    for table in ('care_legacy_revision','care_legacy_archive','care_legacy_identity'):
        op.drop_table(table)
