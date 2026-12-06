"""Own phone authentication and review; no connection to the retired application."""
from alembic import op
import sqlalchemy as sa
revision='b740ca9e204f'
down_revision='b739ca9e204f'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('care_phone_identity',sa.Column('mobile_hash',sa.Text(),primary_key=True),
        sa.Column('user_id',sa.Text(),sa.ForeignKey('user.id',ondelete='CASCADE'),nullable=False,unique=True),
        sa.Column('mobile_last4',sa.Text(),nullable=False),sa.Column('status',sa.Text(),nullable=False),
        sa.Column('provenance',sa.Text(),nullable=False),sa.Column('created_at',sa.BigInteger(),nullable=False),sa.Column('updated_at',sa.BigInteger(),nullable=False))
    op.create_table('care_phone_application',sa.Column('mobile_hash',sa.Text(),sa.ForeignKey('care_phone_identity.mobile_hash',ondelete='CASCADE'),primary_key=True),
        sa.Column('user_id',sa.Text(),sa.ForeignKey('user.id',ondelete='CASCADE'),nullable=False,unique=True),
        *[sa.Column(k,sa.Text(),nullable=False) for k in ('name','organization','department','status','decision_note')],
        sa.Column('revision',sa.Integer(),nullable=False),sa.Column('created_at',sa.BigInteger(),nullable=False),sa.Column('updated_at',sa.BigInteger(),nullable=False))
    op.create_table('care_phone_proof',sa.Column('token_hash',sa.Text(),primary_key=True),sa.Column('mobile_hash',sa.Text(),nullable=False),
        sa.Column('application_revision',sa.Integer(),nullable=False),sa.Column('expires_at',sa.BigInteger(),nullable=False),sa.Column('consumed_at',sa.BigInteger(),nullable=True))
    op.create_index('ix_care_phone_proof_mobile_hash','care_phone_proof',['mobile_hash'])
    op.create_index('ix_care_phone_proof_expires_at','care_phone_proof',['expires_at'])


def downgrade():
    op.drop_table('care_phone_proof');op.drop_table('care_phone_application');op.drop_table('care_phone_identity')
