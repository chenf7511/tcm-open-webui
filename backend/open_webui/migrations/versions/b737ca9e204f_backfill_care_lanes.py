"""Initialize every archive lane before concurrent first submissions."""
from alembic import op
revision='b737ca9e204f'
down_revision='b736ca9e204f'
branch_labels=None
depends_on=None


def upgrade():
    op.execute('INSERT INTO care_chat_lane (resident_id,active_request_id,fence,heartbeat) '
        'SELECT id,NULL,0,0 FROM hospital_resident r WHERE NOT EXISTS '
        '(SELECT 1 FROM care_chat_lane l WHERE l.resident_id=r.id)')


def downgrade():
    pass
