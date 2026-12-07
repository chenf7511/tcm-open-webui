"""Real temporary files/SQLite/gzip; no network, credentials or clinical records."""
from contextlib import closing
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

DEPLOY=Path(__file__).resolve().parents[1]/'deploy'
sys.path.insert(0,str(DEPLOY))
import care_storage_retention as tool
import care_frontend_unpack as unpack


def database(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE proof(value)');db.execute("INSERT INTO proof VALUES('synthetic exact original')");db.commit()


def frontend(root,version,filename):
    p=root/'releases'/version/'frontend';(p/'_app/immutable').mkdir(parents=True)
    (p/'_app/version.json').write_text(json.dumps({'version':version*5+'00000'}))
    (p/'_app/immutable'/filename).write_bytes(filename.encode())
    files={f.relative_to(p).as_posix():{'bytes':f.stat().st_size,'sha256':tool.digest(f)} for f in p.rglob('*') if f.is_file()}
    tool.write_json(p.parent/'frontend-inventory.json',{'format':1,'files':files})
    return p


class RetentionTests(unittest.TestCase):
    def setUp(self):
        # Unit-test plans must never discover a real host's compiler cache.
        guard=patch.object(tool,'REBUILDABLE_CACHES',())
        guard.start();self.addCleanup(guard.stop)

    def test_compressed_snapshot_restores_exact_database_without_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db';database(p);expected=tool.digest(p)
            result=tool.compress_database(p);self.assertFalse(p.exists())
            target=Path(folder)/'restored.db'
            self.assertEqual(tool.restore_database(p.with_suffix('.db.gz'),target),expected)
            self.assertEqual(tool.digest(target),expected)
            with closing(sqlite3.connect(target)) as db:self.assertEqual(db.execute('SELECT value FROM proof').fetchone()[0],'synthetic exact original')
            with self.assertRaises(ValueError):tool.restore_database(p.with_suffix('.db.gz'),target)
            self.assertEqual(result['sha256'],expected)

    def test_failed_compression_retains_source_and_cleans_own_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db';database(p);expected=tool.digest(p)
            with patch.object(tool,'verify_archive',side_effect=ValueError('synthetic fault')):
                with self.assertRaises(ValueError):tool.compress_database(p)
            self.assertEqual(tool.digest(p),expected);self.assertFalse(list(p.parent.glob('*.partial')))
            self.assertFalse(p.with_suffix('.db.gz').exists())

    def test_unverified_existing_archive_or_corruption_never_replaces_original(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db';database(p)
            p.with_suffix('.db.gz').write_bytes(b'not verified')
            with self.assertRaisesRegex(ValueError,'receipt'):tool.compress_database(p)
            self.assertTrue(p.exists())
            p.with_suffix('.db.gz').unlink();tool.compress_database(p)
            p.with_suffix('.db.gz').write_bytes(b'changed')
            target=p.parent/'new.db'
            with self.assertRaises(ValueError):tool.restore_database(p.with_suffix('.db.gz'),target)
            self.assertFalse(target.exists())

    def test_symlink_and_live_hardlink_snapshot_rejected(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'a.db';database(p);other=p.parent/'b.db';os.link(p,other)
            with self.assertRaises(ValueError):tool.compress_database(p)
            with self.assertRaises(ValueError):tool.contained(p.parent,p.parent)
            with self.assertRaises(ValueError):tool.contained(p.parent/'..'/'outside',p.parent)

    def test_mount_protection_covers_parent_children_and_exact_files(self):
        self.assertTrue(tool.mounted('/safe/dir',['/safe/dir/file']))
        self.assertTrue(tool.mounted('/safe/dir/file',['/safe/dir']))
        self.assertTrue(tool.mounted('/safe/dir',['/safe/dir']))
        self.assertFalse(tool.mounted('/safe/dir2',['/safe/dir']))

    def test_trim_keeps_current_previous_and_never_edits_kept_inode(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);a=frontend(root,'aaaaaaa','a.js');b=frontend(root,'bbbbbbb','b.js')
            (a/'_app/immutable/b.js').write_bytes(b'b.js')
            (a/'_app/immutable/ancient.js').write_bytes(b'ancient')
            before={p.name:tool.digest(p) for p in (a/'_app/immutable').iterdir() if p.name!='ancient.js'}
            self.assertEqual(tool.trim_assets(a,[a,b]),1)
            self.assertEqual({p.name:tool.digest(p) for p in (a/'_app/immutable').iterdir()},before)

    def fixture(self,root):
        qa=root/'qa';qa.mkdir();(root/'backups/daily').mkdir(parents=True)
        a=frontend(root,'aaaaaaa','a.js');b=frontend(root,'bbbbbbb','b.js');old=frontend(root,'ccccccc','c.js')
        (root/'release.json').write_text(json.dumps({'commit':'a'*40,'previous_container':'customer-care-preview-previous-20261206000000'}))
        def row(name,path,running=False):
            return {'Id':name,'Name':'/'+name,'Created':name,'State':{'Running':running,'Status':'running' if running else 'exited','Health':{'Status':'healthy'}},'Mounts':[{'Source':str(path),'Destination':'/app/build'}]}
        rows=[row('customer-care-preview',a,True),row('customer-care-preview-previous-20261206000000',b),
              row('customer-care-preview-previous-20261205000000',old)]
        return qa,a,b,old,rows

    def test_plan_protects_runtime_previous_pins_unknown_and_qa_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);qa,a,b,old,rows=self.fixture(root)
            (qa/'data').mkdir();(qa/'data/original').write_bytes(b'must survive')
            (root/'releases/eeeeeee').mkdir();(root/'releases/eeeeeee/unique-not-a-release').write_text('preserve unknown')
            with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
            paths={x.get('path') for x in value['actions']}
            self.assertIn(str(old.parent),paths);self.assertNotIn(str(a.parent),paths);self.assertNotIn(str(b.parent),paths)
            self.assertNotIn(str(qa/'data'),paths);self.assertNotIn(str(root/'releases/eeeeeee'),paths)
            (old.parent/'.pin').touch()
            with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
            self.assertNotIn(str(old.parent),{x.get('path') for x in value['actions']})

    def test_changed_release_or_file_rejects_entire_stale_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);qa,a,b,old,rows=self.fixture(root)
            with patch.object(tool,'ROOT',root),patch.object(tool,'QA',qa),patch.object(tool,'containers',return_value=rows):
                value=tool.plan(root,[qa]);(old/'_app/immutable/c.js').write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'stale'):tool.apply(value)
                self.assertTrue(old.exists())

    def test_snapshot_selection_keeps_recent_raw_and_unmanaged_operator_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'backups/daily').mkdir(parents=True)
            files=[]
            for i in range(1,5):
                p=root/'backups'/f'before-care-2026120{i}000000.db';database(p);files.append(p)
            unknown=root/'backups/operator-copy.db';database(unknown)
            kinds=tool.backup_candidates(root,[])
            self.assertEqual({p for k,p in kinds if k=='compress_db'},set(files[:2]))
            self.assertNotIn(unknown,{p for _,p in kinds})
            self.assertNotIn(files[0],{p for _,p in tool.backup_candidates(root,[str(files[0])])})

    def test_apply_removes_only_retired_runtime_and_preserves_current_and_rollback(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);qa,a,b,old,rows=self.fixture(root);progress=[]
            def remove(args,**kwargs):
                self.assertEqual(args[:2],['docker','rm']);self.assertNotIn('-f',args)
                rows[:]=[r for r in rows if r['Id']!=args[2]]
            with patch.object(tool,'ROOT',root),patch.object(tool,'QA',qa),patch.object(tool,'containers',side_effect=lambda:rows),patch.object(tool.subprocess,'run',side_effect=remove),patch.object(tool.subprocess,'check_output',side_effect=lambda args,**kw:json.dumps([r for r in rows if r['Id']==args[-1]])):
                value=tool.plan(root,[qa]);result=tool.apply(value,lambda r:progress.append(len(r)))
            self.assertFalse(old.parent.exists());self.assertTrue(a.is_dir());self.assertTrue(b.is_dir())
            self.assertEqual([r['kind'] for r in result],['container','remove_tree']);self.assertEqual(progress,[1,2])

    def split_release(self, old, row):
        (old/'_app/version.json').write_text(json.dumps({'version':'d'*40}))
        row['Config']={'Labels':{'vip.ican.care.backend':'c'*40,'vip.ican.care.release':'d'*40}}

    def release_receipt(self, root, frontend, **changes):
        value={'commit':json.loads((frontend/'_app/version.json').read_text())['version'],
               'backend_commit':frontend.parent.name.ljust(40,frontend.parent.name[0]),
               'frontend_release':str(frontend),'backend_release':str(frontend.parent/'source')}
        value.update(changes)
        receipt=root/'backups/release-before-20261207000000.json'
        receipt.write_text(json.dumps(value))
        return receipt

    def test_release_receipt_recovers_split_directory_after_container_is_already_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);qa,a,b,old,rows=self.fixture(root)
            self.split_release(old,rows[-1]);self.release_receipt(root,old);rows.pop()
            with patch.object(tool,'ROOT',root),patch.object(tool,'QA',qa),patch.object(tool,'containers',return_value=rows):
                value=tool.plan(root,[qa]);result=tool.apply(value)
            self.assertEqual([x['kind'] for x in result],['remove_tree'])
            self.assertFalse(old.parent.exists());self.assertTrue(a.is_dir());self.assertTrue(b.is_dir())

    def test_release_receipt_retries_after_container_removal_or_partial_tree_removal(self):
        for interruption in ('progress','partial_tree'):
            with self.subTest(interruption=interruption),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);qa,a,b,old,rows=self.fixture(root)
                self.split_release(old,rows[-1]);self.release_receipt(root,old)
                def remove(args,**kwargs):
                    self.assertEqual(args[:2],['docker','rm'])
                    rows[:]=[r for r in rows if r['Id']!=args[2]]
                def progress(results):
                    if interruption=='progress':raise RuntimeError('synthetic crash after docker rm')
                def partial_tree(path):
                    self.assertEqual(path,old.parent)
                    (old/'_app/version.json').unlink()
                    raise OSError('synthetic interrupted directory removal')
                with patch.object(tool,'ROOT',root),patch.object(tool,'QA',qa),patch.object(tool,'containers',side_effect=lambda:rows),patch.object(tool.subprocess,'run',side_effect=remove),patch.object(tool.subprocess,'check_output',side_effect=lambda args,**kw:json.dumps([r for r in rows if r['Id']==args[-1]])):
                    original=tool.plan(root,[qa])
                    with patch.object(tool.shutil,'rmtree',side_effect=partial_tree):
                        with self.assertRaisesRegex((RuntimeError,OSError),'synthetic'):
                            tool.apply(original,progress)
                    self.assertTrue(old.parent.exists())
                    self.assertEqual(len(rows),2)
                    if interruption=='partial_tree':self.assertFalse((old/'_app/version.json').exists())
                    with self.assertRaisesRegex(ValueError,'stale'):tool.apply(original)
                    retry=tool.plan(root,[qa]);result=tool.apply(retry)
                self.assertEqual([x['kind'] for x in result],['remove_tree'])
                self.assertFalse(old.parent.exists());self.assertTrue(a.is_dir());self.assertTrue(b.is_dir())

    def test_release_receipt_rejects_malformed_values_and_mismatched_paths(self):
        invalid=('json','list','missing','short_commit','bad_backend','wrong_backend','wrong_front',
                 'relative','traversal','outside','frontend_path','source_path','filename','conflict')
        for fault in invalid:
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);qa,a,b,old,rows=self.fixture(root)
                self.split_release(old,rows[-1]);rows.pop();receipt=self.release_receipt(root,old)
                value=json.loads(receipt.read_text())
                if fault=='json':receipt.write_text('{')
                elif fault=='list':receipt.write_text('[]')
                elif fault=='filename':receipt.rename(receipt.with_name('release-before-unknown.json'))
                else:
                    if fault=='missing':value.pop('backend_release')
                    elif fault=='short_commit':value['commit']='d'*7
                    elif fault=='bad_backend':value['backend_commit']=None
                    elif fault=='wrong_backend':value['backend_commit']='e'*40
                    elif fault=='wrong_front':value['commit']='e'*40
                    elif fault=='relative':value['frontend_release']='releases/ccccccc/frontend'
                    elif fault=='traversal':value['backend_release']=str(old.parent/'..'/'ccccccc'/'source')
                    elif fault=='outside':
                        value['frontend_release']=str(root/'other/ccccccc/frontend')
                        value['backend_release']=str(root/'other/ccccccc/source')
                    elif fault=='frontend_path':value['frontend_release']=str(old.parent/'other')
                    elif fault=='source_path':value['backend_release']=str(root/'releases/eeeeeee/source')
                    elif fault=='conflict':
                        other={**value,'backend_commit':'c'*39+'e'}
                        receipt.with_name('release-before-20261207000001.json').write_text(json.dumps(other))
                    receipt.write_text(json.dumps(value))
                with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
                self.assertNotIn(str(old.parent),{x.get('path') for x in value['actions']})
                self.assertTrue(old.is_dir())

    def test_release_receipts_preserve_current_previous_unknown_mounts_and_pins(self):
        for protected in ('current','previous','mount','pin'):
            with self.subTest(protected=protected),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);qa,a,b,old,rows=self.fixture(root)
                self.split_release(old,rows[-1]);rows.pop()
                target=a if protected=='current' else b if protected=='previous' else old
                self.release_receipt(root,target)
                if protected=='pin':(old.parent/'.pin').touch()
                elif protected=='mount':
                    rows.append({'Id':'unknown','Name':'/operator-retained','Created':'',
                        'State':{'Running':False,'Status':'exited'},
                        'Mounts':[{'Source':str(old.parent/'source'),'Destination':'/evidence'}]})
                with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
                self.assertNotIn(str(target.parent),{x.get('path') for x in value['actions']})
                self.assertTrue(target.is_dir())

    def test_split_frontend_backend_release_is_reclaimed_with_its_retired_container(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);qa,a,b,old,rows=self.fixture(root)
            self.split_release(old,rows[-1])
            def remove(args,**kwargs):
                self.assertEqual(args[:2],['docker','rm']);self.assertNotIn('-f',args)
                rows[:]=[r for r in rows if r['Id']!=args[2]]
            with patch.object(tool,'ROOT',root),patch.object(tool,'QA',qa),patch.object(tool,'containers',side_effect=lambda:rows),patch.object(tool.subprocess,'run',side_effect=remove),patch.object(tool.subprocess,'check_output',side_effect=lambda args,**kw:json.dumps([r for r in rows if r['Id']==args[-1]])):
                value=tool.plan(root,[qa]);result=tool.apply(value)
            self.assertEqual([r['kind'] for r in result],['container','remove_tree'])
            self.assertFalse(old.parent.exists());self.assertTrue(a.is_dir());self.assertTrue(b.is_dir())

    def test_split_release_requires_matching_labels_and_frontend_mount(self):
        for mismatch in ('missing_labels','backend','frontend','invalid_backend','mount','no_container'):
            with self.subTest(mismatch=mismatch),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);qa,a,b,old,rows=self.fixture(root)
                self.split_release(old,rows[-1]);row=rows[-1]
                if mismatch=='missing_labels':row.pop('Config')
                elif mismatch=='backend':row['Config']['Labels']['vip.ican.care.backend']='e'*40
                elif mismatch=='frontend':row['Config']['Labels']['vip.ican.care.release']='e'*40
                elif mismatch=='invalid_backend':row['Config']['Labels']['vip.ican.care.backend']='c'*7
                elif mismatch=='mount':row['Mounts'][0]['Source']=str(root/'unrelated/frontend')
                else:rows.pop()
                with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
                self.assertNotIn(str(old.parent),{x.get('path') for x in value['actions']})
                self.assertTrue(old.is_dir())

    def test_split_release_respects_unknown_mounts_and_pins(self):
        for protected in ('mount','pin'):
            with self.subTest(protected=protected),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);qa,a,b,old,rows=self.fixture(root)
                self.split_release(old,rows[-1])
                if protected=='pin':(old.parent/'.pin').touch()
                else:
                    rows.append({'Id':'unknown','Name':'/operator-retained','Created':'',
                        'State':{'Running':False,'Status':'exited'},
                        'Mounts':[{'Source':str(old.parent/'source'),'Destination':'/evidence'}]})
                with patch.object(tool,'containers',return_value=rows):value=tool.plan(root,[qa])
                self.assertNotIn(str(old.parent),{x.get('path') for x in value['actions']})
                self.assertTrue(old.is_dir())

    def test_failed_restore_does_not_publish_or_leave_partial_database(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db';database(p);tool.compress_database(p);target=p.parent/'restored.db'
            with patch.object(tool.shutil,'copyfileobj',side_effect=OSError('synthetic disk fault')):
                with self.assertRaises(OSError):tool.restore_database(p.with_suffix('.db.gz'),target)
            self.assertFalse(target.exists());self.assertFalse(list(p.parent.glob('*.partial')))

    def test_fresh_cache_is_not_retired_and_fingerprints_do_not_follow_links(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'cache';p.mkdir();(p/'download').write_bytes(b'rebuildable')
            self.assertFalse(tool.idle_cache(p))
            self.assertEqual(tool.fingerprint(p),tool.fingerprint(p,allow_links=True))

    def test_inventory_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'frontend';p.mkdir()
            tool.write_json(p.parent/'frontend-inventory.json',{'format':1,'files':{'../outside':{'bytes':0,'sha256':'0'*64}}})
            with self.assertRaisesRegex(ValueError,'Unsafe'):unpack.verified_inventory(p)

    def test_nonempty_wal_snapshot_is_never_compressed_or_unlinked(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db';database(p);expected=tool.digest(p)
            p.with_name(p.name+'-wal').write_bytes(b'pending journal must survive')
            with self.assertRaisesRegex(ValueError,'pending journal'):tool.compress_database(p)
            self.assertEqual(tool.digest(p),expected);self.assertFalse(p.with_suffix('.db.gz').exists())

    def test_readonly_wal_sidecars_created_by_verification_are_not_stranded(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'snapshot.db'
            with closing(sqlite3.connect(p)) as db:
                db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE proof(value)');db.commit()
            tool.compress_database(p)
            self.assertFalse(p.exists());self.assertFalse(p.with_name(p.name+'-wal').exists());self.assertFalse(p.with_name(p.name+'-shm').exists())

    def test_release_backup_limit_and_pin_do_not_rotate_current_snapshots(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'backups/daily').mkdir(parents=True);files=[]
            for day in range(1,17):
                p=root/'backups'/f'before-care-202611{day:02d}000000.db';database(p);files.append(p)
            actions=tool.backup_candidates(root,[])
            self.assertEqual({p for k,p in actions if k=='remove_file'},set(files[:2]))
            self.assertFalse(set(files[-2:]) & {p for _,p in actions})
            files[0].with_name(files[0].name+'.pin').touch()
            self.assertNotIn(files[0],{p for _,p in tool.backup_candidates(root,[])})

    def test_crash_stage_cleanup_requires_known_name_age_and_no_mount(self):
        import os,time
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);daily=root/'backups/daily';daily.mkdir(parents=True)
            old=daily/'20261201T000000Z.partial';old.mkdir();os.utime(old,(time.time()-3*86400,)*2)
            fresh=daily/'20261207T000000Z.partial';fresh.mkdir()
            unknown=daily/'operator.partial';unknown.mkdir();os.utime(unknown,(time.time()-3*86400,)*2)
            self.assertEqual(tool.backup_candidates(root,[]),[('remove_tree',old)])
            self.assertEqual(tool.backup_candidates(root,[str(old)]),[])


if __name__=='__main__':unittest.main()
