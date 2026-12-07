"""Execute the actual Alembic migration against real SQLite constraints."""
import importlib.util
from pathlib import Path
import unittest

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

PATH = Path(__file__).resolve().parents[1] / 'backend/open_webui/migrations/versions/b741ca9e204f_care_folder_reference_key.py'


class FolderReferenceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = sa.create_engine('sqlite:///:memory:')
        self.connection = self.engine.connect()
        spec = importlib.util.spec_from_file_location('folder_key_migration_under_test', PATH)
        self.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.migration)
        self.migration.op = Operations(MigrationContext.configure(self.connection))

    def tearDown(self):
        self.connection.close(); self.engine.dispose()

    def legacy(self):
        self.connection.exec_driver_sql('CREATE TABLE folder (id TEXT NOT NULL, user_id TEXT NOT NULL, PRIMARY KEY(id,user_id))')
        self.connection.exec_driver_sql('CREATE TABLE archive (id TEXT PRIMARY KEY, folder_id TEXT REFERENCES folder(id))')
        self.connection.exec_driver_sql("INSERT INTO folder VALUES ('one','doctor')")

    def rows(self):
        return self.connection.exec_driver_sql('SELECT * FROM folder ORDER BY id,user_id').all()

    def schema(self):
        return self.connection.exec_driver_sql(
            'SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'
        ).all()

    def test_legacy_parent_key_becomes_valid_without_row_changes(self):
        self.legacy(); before = self.rows()
        with self.assertRaises(sa.exc.OperationalError):
            self.connection.exec_driver_sql('PRAGMA foreign_key_check').all()
        self.migration.upgrade()
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])

    def test_repeat_does_not_add_indexes(self):
        self.legacy(); self.migration.upgrade()
        before = self.connection.exec_driver_sql('PRAGMA index_list(folder)').all()
        self.migration.upgrade()
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA index_list(folder)').all(), before)

    def test_duplicate_ids_across_accounts_reject_without_merging(self):
        self.legacy(); self.connection.exec_driver_sql("INSERT INTO folder VALUES ('one','nurse')")
        before = self.rows()
        with self.assertRaisesRegex(RuntimeError, 'manual review'):
            self.migration.upgrade()
        self.assertEqual(self.rows(), before)
        self.assertNotIn(self.migration.INDEX, [row[1] for row in self.connection.exec_driver_sql('PRAGMA index_list(folder)')])

    def test_current_single_id_primary_key_stays_unchanged(self):
        self.connection.exec_driver_sql('CREATE TABLE folder (id TEXT PRIMARY KEY, user_id TEXT)')
        before = self.connection.exec_driver_sql('PRAGMA index_list(folder)').all()
        self.migration.upgrade()
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA index_list(folder)').all(), before)

    def test_named_nonunique_collision_is_rejected(self):
        self.legacy(); self.connection.exec_driver_sql('CREATE INDEX uq_care_folder_id ON folder(id)')
        with self.assertRaisesRegex(RuntimeError, 'incompatible'):
            self.migration.upgrade()

    def test_named_unique_wrong_column_is_rejected_without_changes(self):
        self.legacy()
        self.connection.exec_driver_sql('CREATE UNIQUE INDEX uq_care_folder_id ON folder(user_id)')
        before = self.schema(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'incompatible'):
            self.migration.upgrade()
        self.assertEqual((self.schema(), self.rows()), before)

    def test_named_unique_composite_index_is_rejected_without_changes(self):
        self.legacy()
        self.connection.exec_driver_sql('CREATE UNIQUE INDEX uq_care_folder_id ON folder(id,user_id)')
        before = self.schema(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'incompatible'):
            self.migration.upgrade()
        self.assertEqual((self.schema(), self.rows()), before)

    def test_existing_compatible_named_index_is_preserved_and_enforces_references(self):
        self.legacy()
        self.connection.exec_driver_sql('CREATE UNIQUE INDEX uq_care_folder_id ON folder(id COLLATE BINARY DESC)')
        before = self.schema(), self.rows()
        self.migration.upgrade()
        self.assertEqual((self.schema(), self.rows()), before)
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])
        self.connection.commit()
        self.connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        self.connection.exec_driver_sql("INSERT INTO archive VALUES ('valid','one')")
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql("INSERT INTO archive VALUES ('invalid','missing')")

    def test_other_indexes_and_legacy_primary_key_are_preserved(self):
        self.legacy()
        self.connection.exec_driver_sql('CREATE UNIQUE INDEX other_folder_id ON folder(id)')
        self.connection.exec_driver_sql('CREATE INDEX folder_owner ON folder(user_id)')
        before = self.schema(), self.rows()
        self.migration.upgrade()
        additions = set(self.schema()) - set(before[0])
        self.assertEqual(len(additions), 1)
        self.assertEqual(next(iter(additions))[:3], ('index', self.migration.INDEX, 'folder'))
        self.assertTrue(set(before[0]).issubset(set(self.schema())))
        self.assertEqual(self.rows(), before[1])
        self.assertEqual(sa.inspect(self.connection).get_pk_constraint('folder')['constrained_columns'], ['id', 'user_id'])
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])

    def test_empty_legacy_table_gets_a_usable_key(self):
        self.legacy()
        self.connection.exec_driver_sql('DELETE FROM folder')
        self.migration.upgrade()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])
        self.connection.commit()
        self.connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        self.connection.exec_driver_sql("INSERT INTO folder VALUES ('new','doctor')")
        self.connection.exec_driver_sql("INSERT INTO archive VALUES ('valid','new')")
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql("INSERT INTO archive VALUES ('invalid','missing')")

    def test_binary_folder_ids_remain_case_sensitive(self):
        self.legacy()
        self.connection.exec_driver_sql("INSERT INTO folder VALUES ('ONE','doctor')")
        before = self.rows()
        self.migration.upgrade()
        self.assertEqual(self.rows(), before)
        self.connection.commit()
        self.connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        self.connection.exec_driver_sql("INSERT INTO archive VALUES ('lower','one'),('upper','ONE')")
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql("INSERT INTO archive VALUES ('mixed','One')")

    def test_named_partial_unique_index_is_not_a_parent_key(self):
        self.legacy(); self.connection.exec_driver_sql("CREATE UNIQUE INDEX uq_care_folder_id ON folder(id) WHERE user_id='doctor'")
        with self.assertRaisesRegex(RuntimeError, 'incompatible'):
            self.migration.upgrade()

    def test_named_different_collation_is_rejected(self):
        self.legacy(); self.connection.exec_driver_sql('CREATE UNIQUE INDEX uq_care_folder_id ON folder(id COLLATE NOCASE)')
        with self.assertRaisesRegex(RuntimeError, 'collation'):
            self.migration.upgrade()

    def test_orphan_is_exposed_and_preserved(self):
        self.legacy(); self.connection.exec_driver_sql("INSERT INTO archive VALUES ('record','missing')")
        self.migration.upgrade()
        violations = self.connection.exec_driver_sql('PRAGMA foreign_key_check').all()
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0][0], 'archive')
        self.assertEqual(self.connection.exec_driver_sql('SELECT count(*) FROM archive').scalar(), 1)

    def test_foreign_key_enforcement_works_after_forward_migration(self):
        self.legacy(); self.migration.upgrade(); self.connection.commit()
        self.connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        self.connection.exec_driver_sql("INSERT INTO archive VALUES ('valid','one')")
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql("INSERT INTO archive VALUES ('invalid','missing')")
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql("INSERT INTO folder VALUES ('one','another')")

    def test_read_only_database_failure_preserves_existing_rows_and_schema(self):
        self.legacy()
        self.connection.exec_driver_sql("INSERT INTO archive VALUES ('record','one')")
        self.connection.commit()
        before = self.schema(), self.rows()
        self.connection.exec_driver_sql('PRAGMA query_only=ON')
        try:
            with self.assertRaisesRegex(sa.exc.OperationalError, 'readonly'):
                self.migration.upgrade()
        finally:
            self.connection.exec_driver_sql('PRAGMA query_only=OFF')
        self.assertEqual((self.schema(), self.rows()), before)
        self.assertEqual(self.connection.exec_driver_sql('SELECT * FROM archive').all(), [('record', 'one')])

    def test_original_folder_and_hospital_migrations_keep_archive_references(self):
        self.connection.exec_driver_sql('CREATE TABLE chat (id VARCHAR PRIMARY KEY)')
        for filename in ['c69f45358db4_add_folder_table.py', '70c31e8a42df_add_hospital_workspace.py']:
            spec = importlib.util.spec_from_file_location('original_' + filename[:-3], PATH.parent / filename)
            original = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(original)
            original.op = self.migration.op
            original.upgrade()
        self.connection.exec_driver_sql(
            "INSERT INTO folder (id,user_id,name,is_expanded) VALUES ('one','doctor','Synthetic folder',0)"
        )
        self.connection.exec_driver_sql("INSERT INTO chat (id) VALUES ('chat-one'),('chat-two'),('chat-three')")
        self.connection.exec_driver_sql(
            "INSERT INTO hospital_resident VALUES ('resident-one','synthetic-group','001','Synthetic archive',"
            "'one','chat-one','Fictional only',1,1,'doctor')"
        )
        folder_before = self.connection.exec_driver_sql('SELECT * FROM folder').all()
        residents_before = self.connection.exec_driver_sql('SELECT * FROM hospital_resident').all()
        foreign_keys_before = self.connection.exec_driver_sql('PRAGMA foreign_key_list(hospital_resident)').all()
        self.connection.commit()
        self.connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_keys').scalar(), 1)
        with self.assertRaises(sa.exc.OperationalError):
            self.connection.exec_driver_sql('PRAGMA foreign_key_check').all()
        self.migration.upgrade()
        self.assertEqual(self.connection.exec_driver_sql('SELECT * FROM folder').all(), folder_before)
        self.assertEqual(self.connection.exec_driver_sql('SELECT * FROM hospital_resident').all(), residents_before)
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_list(hospital_resident)').all(), foreign_keys_before)
        self.assertEqual(sa.inspect(self.connection).get_pk_constraint('folder')['constrained_columns'], ['id', 'user_id'])
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])
        self.connection.exec_driver_sql(
            "INSERT INTO folder (id,user_id,name,is_expanded) VALUES ('two','doctor','Second synthetic folder',0)"
        )
        self.connection.exec_driver_sql(
            "INSERT INTO hospital_resident VALUES ('resident-two','synthetic-group','002','Second synthetic archive',"
            "'two','chat-two','Fictional only',1,1,'doctor')"
        )
        with self.assertRaises(sa.exc.IntegrityError):
            self.connection.exec_driver_sql(
                "INSERT INTO hospital_resident VALUES ('resident-three','synthetic-group','003','Invalid synthetic archive',"
                "'missing','chat-three','Fictional only',1,1,'doctor')"
            )

    def test_downgrade_refuses_to_remove_required_parent_key(self):
        self.legacy(); self.migration.upgrade()
        with self.assertRaisesRegex(RuntimeError, 'rollback'):
            self.migration.downgrade()
        self.assertEqual(self.connection.exec_driver_sql('PRAGMA foreign_key_check').all(), [])


if __name__ == '__main__':
    unittest.main()
