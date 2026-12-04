"""Explicit hospital knowledge maintainers."""
import sqlalchemy as sa
from alembic import op
revision = 'b732ca9e204f'
down_revision = 'b731ca9e204f'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('care_hospital_workspace', sa.Column('maintainer_ids', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))

def downgrade():
    op.drop_column('care_hospital_workspace', 'maintainer_ids')
