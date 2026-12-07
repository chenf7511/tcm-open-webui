"""Actual SQLite release guard checks for the additive operator migration."""
import importlib.util
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

PATH=Path(__file__).resolve().parents[1]/'deploy/care_release_runtime.py'
spec=importlib.util.spec_from_file_location('care_release_snapshot_under_test',PATH)
subject=importlib.util.module_from_spec(spec);spec.loader.exec_module(subject)
TABLES=('hospital_resident','hospital_feedback','hospital_resident_event','customer_care_state',
        'customer_care_document','customer_care_task','chat','chat_message','chat_file','file','folder','access_grant')
ALLOWED={'customer_care_document':('adopted_by_user_id',)}


class ReleaseSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'business.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            for name in TABLES:
                db.execute('CREATE TABLE "'+name+'" (id TEXT PRIMARY KEY, body TEXT)')
                db.execute('INSERT INTO "'+name+'" VALUES (?,?)',('original','literal {{user}} 😀 unchanged'))
        self.before=subject.snapshot(self.path)

    def tearDown(self):self.temp.cleanup()

    def sql(self,text):
        with closing(sqlite3.connect(self.path)) as db, db:db.execute(text)

    def compare(self,allowed=ALLOWED):
        return subject.snapshot(self.path,reference=self.before,allowed_null_additions=allowed)

    def test_known_nullable_actor_addition_preserves_all_original_values(self):
        self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id TEXT')
        self.assertEqual(self.compare(),self.before)
        self.assertNotEqual(subject.snapshot(self.path),self.before)

    def test_no_addition_or_existing_actor_values_compare_all_original_columns(self):
        self.assertEqual(self.compare(),self.before)
        self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id TEXT')
        self.sql("UPDATE customer_care_document SET adopted_by_user_id='known-existing-actor'")
        current=subject.snapshot(self.path)
        self.assertEqual(subject.snapshot(self.path,reference=current,allowed_null_additions=ALLOWED),current)

    def test_new_actor_field_must_not_guess_old_identities(self):
        self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id TEXT')
        self.sql("UPDATE customer_care_document SET adopted_by_user_id='guessed-from-name'")
        with self.assertRaisesRegex(ValueError,'infer historical'):self.compare()

    def test_unapproved_column_and_unapproved_table_scope_are_rejected(self):
        for table in ('hospital_resident','customer_care_document'):
            with self.subTest(table=table):
                self.sql('ALTER TABLE '+table+' ADD COLUMN unreviewed TEXT')
                with self.assertRaisesRegex(ValueError,'schema change'):self.compare()
                self.sql('ALTER TABLE '+table+' DROP COLUMN unreviewed')

    def test_nullable_actor_addition_is_not_implicitly_allowed(self):
        self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id TEXT')
        with self.assertRaises(ValueError):self.compare({})

    def test_unapproved_generated_column_is_not_hidden_from_schema_checks(self):
        self.sql('ALTER TABLE customer_care_document ADD COLUMN unapproved TEXT GENERATED ALWAYS AS (body) VIRTUAL')
        with self.assertRaisesRegex(ValueError,'schema change'):self.compare()

    def test_allowed_actor_name_cannot_be_generated_or_a_different_type(self):
        for definition in ('TEXT GENERATED ALWAYS AS (NULL) VIRTUAL', 'INTEGER'):
            with self.subTest(definition=definition):
                self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id '+definition)
                with self.assertRaisesRegex(ValueError,'ordinary TEXT'):self.compare()
                self.sql('ALTER TABLE customer_care_document DROP COLUMN adopted_by_user_id')

    def test_removed_original_column_is_never_ignored(self):
        self.sql('ALTER TABLE customer_care_document DROP COLUMN body')
        with self.assertRaisesRegex(ValueError,'schema change'):self.compare()

    def test_default_even_null_is_rejected_for_an_unexpected_new_column(self):
        self.sql('ALTER TABLE customer_care_document ADD COLUMN adopted_by_user_id TEXT DEFAULT NULL')
        with self.assertRaisesRegex(ValueError,'default-free'):self.compare()

    def test_original_body_or_unrelated_table_change_remains_visible(self):
        for table in ('customer_care_document','chat_message'):
            with self.subTest(table=table):
                self.sql("UPDATE "+table+" SET body='changed original'")
                self.assertNotEqual(self.compare(),self.before)
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE '+table+' SET body=?',('literal {{user}} 😀 unchanged',))

    def test_legacy_manifest_without_column_proof_requires_new_capture(self):
        old={name:{key:value for key,value in item.items() if key!='columns'} for name,item in self.before.items()}
        with self.assertRaisesRegex(ValueError,'fresh column-aware'):subject.snapshot(self.path,reference=old)

    def test_snapshot_never_creates_a_missing_database(self):
        absent=self.path.with_name('missing.db')
        with self.assertRaises(sqlite3.OperationalError):subject.snapshot(absent)
        self.assertFalse(absent.exists())


if __name__=='__main__':unittest.main()
