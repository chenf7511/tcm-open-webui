"""Explicit platform administrator grants and auditable management revision."""
import sqlalchemy as sa
from alembic import op
revision='b739ca9e204f'
down_revision='b738ca9e204f'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('care_platform_access',sa.Column('user_id',sa.Text(),sa.ForeignKey('user.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('is_admin',sa.Boolean(),nullable=False),sa.Column('disabled',sa.Boolean(),nullable=False))
    op.create_table('care_platform_state',sa.Column('id',sa.Text(),primary_key=True),sa.Column('revision',sa.Integer(),nullable=False))
    op.execute("INSERT INTO care_platform_state(id,revision) VALUES ('global',1)")
    op.create_table('care_platform_event',sa.Column('id',sa.Text(),primary_key=True),sa.Column('actor_id',sa.Text(),nullable=False),
        sa.Column('action',sa.Text(),nullable=False),sa.Column('target_id',sa.Text(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('details',sa.JSON(),nullable=False),sa.Column('created_at',sa.BigInteger(),nullable=False))


def downgrade():
    op.drop_table('care_platform_event');op.drop_table('care_platform_state');op.drop_table('care_platform_access')
