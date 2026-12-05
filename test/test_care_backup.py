import importlib.util,json,os,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('care_backup',Path(__file__).resolve().parents[1]/'deploy/backup_care.py')
backup=importlib.util.module_from_spec(spec);spec.loader.exec_module(backup)


class IndependentBackupTest(unittest.TestCase):
    def test_database_and_originals_survive_live_removal(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';data.mkdir();uploads=data/'uploads';uploads.mkdir()
            original=uploads/'clinical.tmp';original.write_bytes(b'exact original')
            with backup.closing(sqlite3.connect(data/'webui.db')) as db:
                db.execute('CREATE TABLE proof(value)');db.execute("INSERT INTO proof VALUES('preserved')");db.commit()
            (root/'env').write_text('PRIVATE=value\n')
            with patch.object(backup.time,'strftime',return_value='20261205T120000Z'):
                result=backup.backup(root,dump_vector=False)
            saved=root/'backups/daily/20261205T120000Z'
            original.unlink();(data/'webui.db').unlink()
            self.assertEqual((saved/'uploads/clinical.tmp').read_bytes(),b'exact original')
            with backup.closing(sqlite3.connect(saved/'webui.db')) as db:
                self.assertEqual(db.execute('SELECT value FROM proof').fetchone()[0],'preserved')
            self.assertEqual(result['original_links']['uploads'],1)
            self.assertEqual((saved/'env').read_text(),'PRIVATE=value\n')
    def test_retention_preserves_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';data.mkdir()
            with backup.closing(sqlite3.connect(data/'webui.db')) as db:db.execute('CREATE TABLE proof(value)');db.commit()
            daily=root/'backups/daily';daily.mkdir(parents=True)
            unrelated=daily/'operator-copy';unrelated.mkdir();(unrelated/'manifest.json').write_text('{}')
            for stamp in ('20261204T120000Z','20261205T120000Z'):
                with patch.object(backup.time,'strftime',return_value=stamp):backup.backup(root,dump_vector=False,retention=1)
            self.assertTrue(unrelated.is_dir());self.assertFalse((daily/'20261204T120000Z').exists())

    def test_delete_after_database_snapshot_never_completes_or_prunes(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';(data/'uploads').mkdir(parents=True)
            original=data/'uploads/original';original.write_bytes(b'original')
            with backup.closing(sqlite3.connect(data/'webui.db')) as db:
                db.execute('CREATE TABLE file(path)');db.execute("INSERT INTO file VALUES('/app/backend/data/uploads/original')");db.commit()
            previous=root/'backups/daily/20261204T120000Z';previous.mkdir(parents=True);(previous/'manifest.json').write_text('{}')
            snapshot=backup.sqlite_snapshot
            def concurrent_delete(source,target):snapshot(source,target);original.unlink()
            with patch.object(backup,'sqlite_snapshot',side_effect=concurrent_delete),patch.object(backup.time,'strftime',return_value='20261205T120000Z'):
                with self.assertRaisesRegex(ValueError,'referenced originals missing'):backup.backup(root,dump_vector=False,retention=1)
            self.assertTrue(previous.is_dir());self.assertFalse((previous.parent/'20261205T120000Z').exists())
            self.assertTrue((previous.parent/'20261205T120000Z.partial/webui.db').is_file())


if __name__=='__main__':unittest.main()
