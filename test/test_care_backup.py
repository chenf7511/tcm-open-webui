import importlib.util,json,os,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('care_backup',Path(__file__).resolve().parents[1]/'deploy/backup_care.py')
backup=importlib.util.module_from_spec(spec);spec.loader.exec_module(backup)


class IndependentBackupTest(unittest.TestCase):
    def test_usage_receipts_are_online_sqlite_snapshots_not_live_hardlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';(data/'care_usage').mkdir(parents=True)
            for path in (data/'webui.db',data/'care_usage/usage.sqlite'):
                with backup.closing(sqlite3.connect(path)) as db:
                    db.execute('CREATE TABLE proof(value)');db.execute("INSERT INTO proof VALUES('original')");db.commit()
            with patch.object(backup.time,'strftime',return_value='20261206T120000Z'):
                result=backup.backup(root,dump_vector=False)
            live=data/'care_usage/usage.sqlite'
            with backup.closing(sqlite3.connect(live)) as db:db.execute("UPDATE proof SET value='changed'");db.commit()
            saved=root/'backups/daily/20261206T120000Z/care_usage/usage.sqlite'
            with backup.closing(sqlite3.connect(saved)) as db:self.assertEqual(db.execute('SELECT value FROM proof').fetchone()[0],'original')
            self.assertTrue(result['usage_sqlite_snapshot'])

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

    def test_verified_source_packages_are_backed_up_but_partial_packages_are_not(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'data').mkdir()
            with backup.closing(sqlite3.connect(root/'data/webui.db')) as db:db.execute('CREATE TABLE proof(value)');db.commit()
            archive=root/'source-archives/20261204T120000Z';archive.mkdir(parents=True)
            (archive/'manifest.json').write_text('{"status":"verified","unique_blobs":1}');(archive/'inventory.sqlite').write_text('synthetic inventory');(archive/'blob').write_bytes(b'original source')
            partial=archive.parent/'20261205T110000Z.partial';partial.mkdir();(partial/'secret').write_text('incomplete')
            with patch.object(backup.time,'strftime',return_value='20261205T120000Z'):backup.backup(root,dump_vector=False)
            saved=root/'backups/daily/20261205T120000Z/source-archives'
            self.assertEqual((saved/archive.name/'blob').read_bytes(),b'original source')
            self.assertFalse((saved/partial.name).exists())

    def test_packed_source_backup_keeps_verified_package_and_refuses_corruption(self):
        for corrupt in (False,True):
            with self.subTest(corrupt=corrupt),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);(root/'data').mkdir()
                with backup.closing(sqlite3.connect(root/'data/webui.db')) as db:db.execute('CREATE TABLE proof(value)');db.commit()
                source=root/'source-archives/20261205T143437Z';source.mkdir(parents=True)
                (source/'inventory.sqlite').write_bytes(b'frozen inventory');(source/'blobs.zip').write_bytes(b'verified zip fixture')
                manifest={'status':'verified','storage_format':'zip64-deflate-v1','unique_blobs':1,
                    'inventory_sha256':backup.checksum(source/'inventory.sqlite'),'blobs_zip_sha256':backup.checksum(source/'blobs.zip')}
                (source/'manifest.json').write_text(json.dumps(manifest))
                if corrupt:(source/'blobs.zip').write_bytes(b'changed')
                with patch.object(backup.time,'strftime',return_value='20261206T120000Z'):
                    if corrupt:
                        with self.assertRaisesRegex(AssertionError,'checksum mismatch'):backup.backup(root,dump_vector=False)
                        self.assertFalse((root/'backups/daily/20261206T120000Z').exists())
                    else:
                        result=backup.backup(root,dump_vector=False)
                        self.assertEqual(result['original_links']['source-archives/'+source.name],3)
                        self.assertEqual((root/'backups/daily/20261206T120000Z/source-archives'/source.name/'blobs.zip').read_bytes(),b'verified zip fixture')


if __name__=='__main__':unittest.main()
