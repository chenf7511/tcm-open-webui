"""Make the legacy folder key valid for existing care archive references.

Older folder migration used (id, user_id); the current Folder model and care
references address id globally. Add the missing invariant without rewriting
rows or changing existing primary keys. Never silently merge duplicate IDs.
"""
from alembic import op
import sqlalchemy as sa

revision = 'b741ca9e204f'
down_revision = 'b740ca9e204f'
branch_labels = None
depends_on = None
INDEX = 'uq_care_folder_id'


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    duplicate = connection.execute(sa.text(
        'SELECT 1 FROM folder GROUP BY id HAVING COUNT(*) > 1 LIMIT 1'
    )).first()
    if duplicate:
        raise RuntimeError('Duplicate folder identifiers require manual review; no rows were changed')
    if inspector.get_pk_constraint('folder').get('constrained_columns') == ['id']:
        return
    existing = next((item for item in inspector.get_indexes('folder') if item['name'] == INDEX), None)
    if existing is not None:
        partial = any(value is not None for key, value in existing.get('dialect_options', {}).items() if key.endswith('_where'))
        if not existing.get('unique') or existing.get('column_names') != ['id'] or partial:
            raise RuntimeError('Folder key index name is occupied by an incompatible index')
        if connection.dialect.name == 'sqlite':
            keys = [row for row in connection.exec_driver_sql('PRAGMA index_xinfo("' + INDEX + '")') if row[5]]
            if len(keys) != 1 or keys[0][2] != 'id' or keys[0][4] != 'BINARY':
                raise RuntimeError('Folder key index collation does not match the legacy reference')
        return
    op.create_index(INDEX, 'folder', ['id'], unique=True)


def downgrade():
    # Compatible code rollback keeps the additive schema. Removing this key
    # while hospital_resident still references folder.id recreates invalid FKs.
    raise RuntimeError('Keep the folder reference key during code rollback; database downgrade is unsupported')
