"""Identity-link transaction tests. Synthetic SQLite only; no phone/SMS/source DB."""
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('link_phone', Path(__file__).resolve().parents[1] / 'deploy/link_platform_admin_phone.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class PhoneAdminLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        tool.ROOT = Path(self.temp.name)
        (tool.ROOT / 'backups').mkdir()
        self.db = sqlite3.connect(':memory:')
        self.db.executescript('''
            CREATE TABLE user(id TEXT PRIMARY KEY,role TEXT);
            CREATE TABLE care_platform_access(user_id TEXT PRIMARY KEY,is_admin INTEGER,disabled INTEGER);
            CREATE TABLE care_platform_state(id TEXT PRIMARY KEY,revision INTEGER);
            CREATE TABLE care_legacy_identity(id TEXT PRIMARY KEY,namespace TEXT,source_user_id TEXT,source_principal_id TEXT,user_id TEXT,source_status TEXT,created_at INTEGER,UNIQUE(namespace,source_user_id));
            CREATE TABLE care_platform_event(id TEXT,actor_id TEXT,action TEXT,target_id TEXT,revision INTEGER,details TEXT,created_at INTEGER);
            INSERT INTO user VALUES('selected-admin','admin'),('another-user','user');
            INSERT INTO care_platform_access VALUES('selected-admin',1,0);
            INSERT INTO care_platform_state VALUES('global',7);
        ''')
        self.proof = {'principal': 'source-selected', 'aliases': ['source-selected', 'source-alias'], 'mobile_last4': '0000'}

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_preflight_is_read_only_and_apply_is_audited_idempotent(self):
        self.assertEqual(tool.link(self.db, self.proof, 'selected-admin', False), 2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_legacy_identity').fetchone()[0], 0)
        with self.db:
            self.assertEqual(tool.link(self.db, self.proof, 'selected-admin', True), 2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_platform_event').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT revision FROM care_platform_state').fetchone()[0], 8)
        self.assertEqual(tool.link(self.db, self.proof, 'selected-admin', True), 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_platform_event').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT role FROM user WHERE id=?', ('another-user',)).fetchone()[0], 'user')

    def test_conflicting_existing_identity_is_never_reassigned(self):
        self.db.execute('INSERT INTO care_legacy_identity VALUES(?,?,?,?,?,?,?)', ('existing', tool.NAMESPACE, 'source-alias', 'source-selected', 'another-user', 'active', 1))
        self.db.commit()
        with self.assertRaisesRegex(AssertionError, 'Conflicting'):
            with self.db:
                tool.link(self.db, self.proof, 'selected-admin', True)
        self.assertEqual(self.db.execute('SELECT user_id FROM care_legacy_identity').fetchone()[0], 'another-user')
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_platform_event').fetchone()[0], 0)

    def test_disabled_or_non_global_admin_cannot_be_link_target(self):
        for is_admin, disabled in [(0, 0), (1, 1)]:
            self.db.execute('UPDATE care_platform_access SET is_admin=?,disabled=?', (is_admin, disabled))
            with self.assertRaisesRegex(AssertionError, 'administrator'):
                tool.link(self.db, self.proof, 'selected-admin', True)
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_legacy_identity').fetchone()[0], 0)

    def test_transaction_failure_rolls_back_identity_and_revision(self):
        self.db.executescript("CREATE TRIGGER reject_event BEFORE INSERT ON care_platform_event BEGIN SELECT RAISE(ABORT,'synthetic audit failure'); END;")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                tool.link(self.db, self.proof, 'selected-admin', True)
        self.assertEqual(self.db.execute('SELECT count(*) FROM care_legacy_identity').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT revision FROM care_platform_state').fetchone()[0], 7)


if __name__ == '__main__':
    unittest.main()
