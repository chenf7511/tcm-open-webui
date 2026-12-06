import gzip,hashlib,json,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from open_webui.utils import care_history_store as store


class RetainedStoreTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        db=sqlite3.connect(self.root/'history.sqlite')
        db.execute('CREATE TABLE records(kind,id,parent_id,name,owner_id,updated_at,sha256,byte_count,payload)')
        raw=json.dumps({'data':{'patient_text':'fictional only'}}).encode()
        db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',('tcm_cases','source-1','','合成%姓名','owner','2026',hashlib.sha256(raw).hexdigest(),len(raw),gzip.compress(raw)))
        db.commit();db.close()

    def tearDown(self):self.temp.cleanup()

    def test_exact_source_and_hash(self):
        value,row=store.record(self.root,'tcm_cases','source-1')
        self.assertEqual(value['data']['patient_text'],'fictional only')
        with self.assertRaises(KeyError):store.record(self.root,'tcm_cases','different')

    def test_query_does_not_interpret_wildcards_or_sql(self):
        self.assertEqual(store.catalog(self.root,query='%')['total'],1)
        self.assertEqual(store.catalog(self.root,query='_')['total'],0)
        self.assertEqual(store.catalog(self.root,query="' OR 1=1 --")['total'],0)
        self.assertEqual(store.catalog(self.root,exclude_ids=['source-1'])['total'],0)

    def test_reader_cannot_write(self):
        with store.connect(self.root) as db:
            with self.assertRaises(sqlite3.OperationalError):db.execute('DELETE FROM records')

    def test_tampered_source_is_rejected(self):
        with closing(sqlite3.connect(self.root/'history.sqlite')) as db:
            db.execute("UPDATE records SET sha256='different'");db.commit()
        with self.assertRaises(ValueError):store.record(self.root,'tcm_cases','source-1')


if __name__=='__main__':unittest.main()
