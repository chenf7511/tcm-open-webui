"""Persistent archive requests and single-writer lanes."""
import sqlalchemy as sa
from alembic import op
revision='b733ca9e204f'
down_revision='b732ca9e204f'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('care_chat_request',
        sa.Column('sequence',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('id',sa.Text(),nullable=False,unique=True),
        sa.Column('resident_id',sa.Text(),sa.ForeignKey('hospital_resident.id'),nullable=False),
        sa.Column('hospital_id',sa.Text(),nullable=False),sa.Column('actor_id',sa.Text(),nullable=False),
        sa.Column('actor_name',sa.Text(),nullable=False),sa.Column('session_stamp',sa.Text(),nullable=True),
        sa.Column('kind',sa.Text(),nullable=False),sa.Column('payload',sa.JSON(),nullable=False),
        sa.Column('input_digest',sa.Text(),nullable=False),sa.Column('status',sa.Text(),nullable=False),
        sa.Column('fence',sa.Integer(),nullable=False),sa.Column('owner_process',sa.Text(),nullable=True),
        sa.Column('error',sa.Text(),nullable=True),sa.Column('created_at',sa.BigInteger(),nullable=False),
        sa.Column('updated_at',sa.BigInteger(),nullable=False))
    for field in ('resident_id','hospital_id','status'):
        op.create_index('ix_care_chat_request_'+field,'care_chat_request',[field])
    op.create_table('care_chat_lane',sa.Column('resident_id',sa.Text(),sa.ForeignKey('hospital_resident.id'),primary_key=True),
        sa.Column('active_request_id',sa.Text(),nullable=True),sa.Column('fence',sa.Integer(),nullable=False),
        sa.Column('heartbeat',sa.BigInteger(),nullable=False))

def downgrade():
    op.drop_table('care_chat_lane')
    op.drop_table('care_chat_request')
