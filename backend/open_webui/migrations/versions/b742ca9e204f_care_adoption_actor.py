"""Retain a server-recorded adoption actor without guessing legacy identities."""
from alembic import op
import sqlalchemy as sa

revision = 'b742ca9e204f'
down_revision = 'b741ca9e204f'
branch_labels = None
depends_on = None
TABLE = 'customer_care_document'
COLUMN = 'adopted_by_user_id'


def upgrade():
    columns = sa.inspect(op.get_bind()).get_columns(TABLE)
    existing = next((column for column in columns if column['name'] == COLUMN), None)
    if existing is not None:
        if (not isinstance(existing['type'], sa.Text) or not existing['nullable']
                or existing.get('default') is not None or existing.get('computed')
                or existing.get('identity')):
            raise RuntimeError('Adoption actor column is incompatible; no identities were changed')
        return
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade():
    raise RuntimeError('Keep recorded adoption actors during compatible code rollback')
