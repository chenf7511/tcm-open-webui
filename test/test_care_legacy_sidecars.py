import importlib.util,json,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import closing

spec=importlib.util.spec_from_file_location('sidecars',Path(__file__).resolve().parents[1]/'deploy/preserve_legacy_sidecars.py')
subject=importlib.util.module_from_spec(spec);spec.loader.exec_module(subject)


class SidecarTest(unittest.TestCase):
    def test_exact_business_and_cost_rows_without_oauth_credentials_or_source_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=root/'old';old.mkdir();expert=old/'expert.sqlite';usage=old/'usage.sqlite'
            body='{ "text": "original\\n", "status": "draft" }'
            with closing(sqlite3.connect(expert)) as db:
                db.execute('CREATE TABLE objects(kind,id,body)')
                db.executemany('INSERT INTO objects VALUES(?,?,?)',[('review','r',body),('version','v',body),('oauth_access','a','SECRET')]);db.commit()
            with closing(sqlite3.connect(usage)) as db:
                db.execute('CREATE TABLE calls(id,usage)');db.execute('INSERT INTO calls VALUES(?,?)',('c','original usage'));db.commit()
            prior=subject.digest(expert);result=subject.preserve(root,expert,usage)
            self.assertEqual(subject.digest(expert),prior)
            self.assertEqual(result['legacy_usage_calls'],1)
            saved=root/'data/retained_history/legacy_sidecars'
            with closing(sqlite3.connect(saved/'expert-business.sqlite')) as db:
                self.assertEqual(db.execute('SELECT body FROM objects WHERE id=?',('r',)).fetchone()[0],body)
                self.assertFalse(db.execute("SELECT 1 FROM objects WHERE kind LIKE 'oauth_%'").fetchone())
            with self.assertRaises(AssertionError):subject.preserve(root,expert,usage)


if __name__=='__main__':unittest.main()
