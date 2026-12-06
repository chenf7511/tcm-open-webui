"""ZIP64 packing restores exact originals; invalid candidates never retire data."""
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
import os
import shutil
from contextlib import closing
from pathlib import Path

DEPLOY=Path(__file__).resolve().parents[1]/'deploy'
sys.path.insert(0,str(DEPLOY))
import source_archive_io as archive
import repack_source_archives as repacker


class PackTest(unittest.TestCase):
    def fixture(self,root):
        (root/'blobs').mkdir()
        rows=[]
        for name,body in [('one',b'original source\n'*5000),('two',bytes(range(256))*8)]:
            import hashlib
            sha=hashlib.sha256(body).hexdigest();(root/'blobs'/sha).write_bytes(body);rows.append((sha,body))
        with closing(sqlite3.connect(root/'inventory.sqlite')) as db:
            db.execute('CREATE TABLE files(source,path,sha256,bytes,mtime_ns)')
            for n,(sha,body) in enumerate(rows):db.execute('INSERT INTO files VALUES(?,?,?,?,?)',('synthetic',str(n),sha,len(body),0))
            db.commit()
        (root/'manifest.json').write_text(json.dumps({'status':'verified','files':len(rows),'unique_blobs':len(rows),'inventory_sha256':archive.digest(root/'inventory.sqlite')}))
        return rows

    def test_every_original_restores_after_loose_copy_is_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);rows=self.fixture(root);result=archive.pack(root)
            self.assertLess(result['packed_bytes'],result['unique_payload_bytes'])
            self.assertFalse(result['loose_originals_retired'])
            for sha,body in rows:(root/'blobs'/sha).unlink()
            (root/'blobs').rmdir()
            self.assertEqual(archive.verify(root)['verified_objects'],2)
            with archive.Archive(root) as source:
                for sha,body in rows:self.assertEqual(source.read(sha),body)
            self.assertEqual(archive.pack(root)['verified_objects'],2)

    def test_changed_original_refused_without_switch_or_delete(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);rows=self.fixture(root)
            (root/'blobs'/rows[0][0]).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Original changed'):archive.pack(root)
            self.assertNotIn('storage_format',json.loads((root/'manifest.json').read_text()))
            self.assertTrue((root/'blobs'/rows[0][0]).is_file())

    def test_inventory_and_zip_tampering_are_explicit_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);self.fixture(root);archive.pack(root)
            with (root/'blobs.zip').open('ab') as file:file.write(b'changed')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):archive.verify(root)

    def test_loose_archive_remains_readable_and_unexpected_object_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);rows=self.fixture(root)
            with archive.Archive(root) as source:self.assertEqual(source.read(rows[0][0]),rows[0][1])
            (root/'blobs/unexpected').write_bytes(b'not in frozen inventory')
            with self.assertRaises(AssertionError):archive.pack(root)

    def prepare_repack(self,root):
        batch=root/'source-archives/20261205T143437Z';batch.mkdir(parents=True)
        rows=self.fixture(batch)
        snapshot=root/'backups/daily/20261206T120000Z';saved=snapshot/'source-archives'/batch.name
        shutil.copytree(batch,saved,copy_function=os.link)
        (snapshot/'manifest.json').write_text(json.dumps({'original_links':{'source-archives/'+batch.name:4}}))
        retained=root/'data/retained_history/original';retained.parent.mkdir(parents=True)
        os.link(batch/'blobs'/rows[0][0],retained)
        return batch,saved,retained,rows

    def test_repack_converts_only_exact_duplicate_and_retained_hardlink_survives(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);batch,saved,retained,rows=self.prepare_repack(root)
            result=repacker.repack(root,batch.name,retire=True)
            self.assertTrue(result['loose_originals_retired'])
            self.assertEqual(result['converted_backups'],['20261206T120000Z'])
            self.assertEqual(retained.read_bytes(),rows[0][1])
            self.assertFalse((batch/'blobs').exists());self.assertFalse((saved/'blobs').exists())
            self.assertEqual(archive.verify(saved)['verified_objects'],2)
            self.assertTrue(repacker.repack(root,batch.name,retire=True)['loose_originals_retired'])

    def test_unexpected_backup_is_preserved_and_no_loose_source_retired(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);batch,saved,retained,rows=self.prepare_repack(root)
            (saved/'operator-note').write_text('preserve')
            with self.assertRaises(AssertionError):repacker.repack(root,batch.name,retire=True)
            self.assertTrue((saved/'operator-note').is_file());self.assertTrue((batch/'blobs').is_dir())
            self.assertEqual(archive.verify(batch)['verified_objects'],2)

    def test_interrupted_rename_can_resume_without_destroying_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);batch,saved,retained,rows=self.prepare_repack(root)
            archive.pack(batch)
            staged=saved.with_name(saved.name+'.compressed');staged.mkdir()
            for name in ('manifest.json','inventory.sqlite','blobs.zip'):os.link(batch/name,staged/name)
            saved.rename(saved.with_name(saved.name+'.loose-retained'))
            self.assertTrue(repacker.repack(root,batch.name,retire=True)['loose_originals_retired'])
            self.assertEqual(archive.verify(saved)['verified_objects'],2)

    def test_new_valid_digest_object_after_pack_is_never_retired(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);batch,saved,retained,rows=self.prepare_repack(root)
            archive.pack(batch)
            body=b'unique later object';extra=batch/'blobs'/hashlib.sha256(body).hexdigest();extra.write_bytes(body)
            with self.assertRaisesRegex(ValueError,'differ from frozen inventory'):
                repacker.repack(root,batch.name,retire=True)
            self.assertEqual(extra.read_bytes(),body)
            self.assertTrue((batch/'blobs'/rows[0][0]).is_file())


if __name__=='__main__':unittest.main()
