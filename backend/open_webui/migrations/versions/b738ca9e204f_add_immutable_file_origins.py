"""Pin attachment hospital origin independently of editable upload metadata."""
import sqlalchemy as sa
from alembic import op
revision='b738ca9e204f'
down_revision='b737ca9e204f'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('care_file_origin',sa.Column('file_id',sa.Text(),sa.ForeignKey('file.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('hospital_id',sa.Text(),nullable=False),sa.Column('created_by',sa.Text(),nullable=False),
        sa.Column('created_at',sa.BigInteger(),nullable=False))
    op.create_index('ix_care_file_origin_hospital_id','care_file_origin',['hospital_id'])
    op.execute('INSERT INTO care_file_origin(file_id,hospital_id,created_by,created_at) '
        'SELECT cf.file_id,min(r.group_id),min(cf.user_id),min(cf.created_at) FROM chat_file cf '
        'JOIN hospital_resident r ON r.chat_id=cf.chat_id GROUP BY cf.file_id HAVING count(DISTINCT r.group_id)=1')


def downgrade():
    op.drop_table('care_file_origin')
