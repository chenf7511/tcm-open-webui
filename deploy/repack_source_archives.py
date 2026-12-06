"""Verified lossless source repacking and exact-scope duplicate retirement.

Only the selected immutable source batch and its identical daily backup copies
are re-encoded. Live clinical data, old services, retained history and keys are
outside this operation. Originals remain until full ZIP restoration succeeds.
"""
import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from source_archive_io import digest, pack, verify, verify_loose

ROOT=Path('/root/customer-care-preview')


def atomic_json(path,value):
    temporary=path.with_name(path.name+'.next');temporary.write_text(json.dumps(value,indent=2));temporary.chmod(0o600)
    temporary.replace(path)


def repack(root,batch_name,*,retire=False):
    if Path(root).is_symlink():raise ValueError('Unexpected platform root symlink')
    root=Path(root).resolve()
    if not re.fullmatch(r'\d{8}T\d{6}Z',batch_name):raise ValueError('Select one immutable source batch')
    parent=root/'source-archives';batch=parent/batch_name
    assert not parent.is_symlink() and batch.resolve().parent==parent and not batch.is_symlink()
    free_before=shutil.disk_usage(root).free
    original=json.loads((batch/'manifest.json').read_text())
    packed=pack(batch);proof=verify(batch)
    manifest=json.loads((batch/'manifest.json').read_text())
    receipt={'batch':batch_name,'source_original_count':manifest['files'],'verified_unique_objects':proof['verified_objects'],
        'inventory_sha256':manifest['inventory_sha256'],'zip_sha256':manifest['blobs_zip_sha256'],
        'packed_bytes':manifest['blobs_zip_bytes'],'original_manifest_before_this_run':original,
        'converted_backups':[],'loose_originals_retired':False,'clinical_rows_changed':0,'old_services_changed':0}
    migration=root/'migration';migration.mkdir(mode=0o700,exist_ok=True)
    report=migration/('source-repack-'+batch_name+'.json')
    atomic_json(report,receipt)
    if not retire:return receipt
    if (batch/'blobs').exists():verify_loose(batch,manifest)
    # Preflight all matching backups before changing or deleting any duplicate.
    copies=[];daily=root/'backups/daily'
    if daily.is_symlink():raise ValueError('Unexpected backup root symlink')
    if daily.is_dir():
        for snapshot in sorted(daily.iterdir()):
            if not re.fullmatch(r'\d{8}T\d{6}Z',snapshot.name) or not snapshot.is_dir():continue
            if snapshot.is_symlink():raise ValueError('Unexpected backup symlink')
            target=snapshot/'source-archives'/batch_name
            old=target.with_name(batch_name+'.loose-retained')
            staged=target.with_name(batch_name+'.compressed')
            # Recover an interrupted two-rename switch without deleting data.
            if not target.exists() and old.is_dir() and not old.is_symlink():
                old.rename(target)
            if not target.exists():continue
            assert not target.is_symlink() and target.resolve().parent==snapshot/'source-archives'
            prior=json.loads((target/'manifest.json').read_text())
            assert prior['inventory_sha256']==manifest['inventory_sha256'] and prior['unique_blobs']==manifest['unique_blobs'],'A different backup cannot be replaced'
            assert digest(target/'inventory.sqlite')==manifest['inventory_sha256']
            if prior.get('storage_format')=='zip64-deflate-v1':
                assert digest(target/'blobs.zip')==manifest['blobs_zip_sha256']
                if old.exists():
                    audit=json.loads((snapshot/'manifest.json').read_text()).get('lossless_source_reencoding',{}).get(batch_name,{})
                    assert audit.get('zip_sha256')==manifest['blobs_zip_sha256'],'Interrupted backup audit needs operator reconciliation'
                    assert not old.is_symlink() and old.resolve().parent==target.parent
                    assert digest(old/'inventory.sqlite')==manifest['inventory_sha256']
                    assert {p.name for p in old.iterdir()}=={'manifest.json','inventory.sqlite','blobs'}
                    # Only a verified old representation of this exact batch.
                    verify(old)
                    shutil.rmtree(old)
                continue
            assert {p.name for p in target.iterdir()}=={'manifest.json','inventory.sqlite','blobs'},'Preserve unexpected backup files'
            assert not (target/'blobs').is_symlink()
            assert all(p.is_file() and not p.is_symlink() and re.fullmatch('[0-9a-f]{64}',p.name) for p in (target/'blobs').iterdir())
            verify_loose(target,prior)
            assert not old.exists()
            if staged.exists():
                assert not staged.is_symlink() and {p.name for p in staged.iterdir()}=={'manifest.json','inventory.sqlite','blobs.zip'}
                assert digest(staged/'blobs.zip')==manifest['blobs_zip_sha256'] and digest(staged/'inventory.sqlite')==manifest['inventory_sha256']
                staged_manifest=json.loads((staged/'manifest.json').read_text())
                assert staged_manifest==manifest
            copies.append((snapshot,target,prior))
    for snapshot,target,prior in copies:
        staged=target.with_name(batch_name+'.compressed')
        if not staged.exists():
            staged.mkdir(mode=0o700)
            for name in ('manifest.json','inventory.sqlite','blobs.zip'):os.link(batch/name,staged/name)
        assert digest(staged/'blobs.zip')==manifest['blobs_zip_sha256']
        assert digest(staged/'inventory.sqlite')==manifest['inventory_sha256']
        old=target.with_name(batch_name+'.loose-retained')
        prior_backup=json.loads((snapshot/'manifest.json').read_text())
        prior_backup_digest=digest(snapshot/'manifest.json')
        target.rename(old);staged.rename(target)
        updated={**prior_backup,'original_links':{**prior_backup.get('original_links',{}),'source-archives/'+batch_name:3},
            'lossless_source_reencoding':{**prior_backup.get('lossless_source_reencoding',{}),batch_name:{
                'previous_backup_manifest_sha256':prior_backup_digest,'original_source_manifest':prior,
                'zip_sha256':manifest['blobs_zip_sha256'],'verified_unique_objects':proof['verified_objects'],
                'converted_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}}}
        atomic_json(snapshot/'manifest.json',updated)
        # The equivalent frozen inventory and every object's restored hash were
        # verified above. This path can only be the selected duplicate folder.
        assert old.resolve().parent==snapshot/'source-archives' and old.name==batch_name+'.loose-retained'
        shutil.rmtree(old)
        receipt['converted_backups'].append(snapshot.name);atomic_json(report,receipt)
    loose=batch/'blobs'
    if loose.exists():
        assert loose.resolve().parent==batch and not loose.is_symlink()
        assert all(p.is_file() and not p.is_symlink() and re.fullmatch('[0-9a-f]{64}',p.name) for p in loose.iterdir())
        verify_loose(batch,manifest)
        # The new package is self-contained, including objects formerly shared
        # by hardlink with retained_history. Removing these names keeps its links.
        shutil.rmtree(loose)
    receipt.update(loose_originals_retired=True,filesystem_free_delta_bytes=shutil.disk_usage(root).free-free_before)
    atomic_json(report,receipt)
    return receipt


if __name__=='__main__':
    import fcntl
    parser=argparse.ArgumentParser();parser.add_argument('--batch',required=True);parser.add_argument('--apply',action='store_true',required=True)
    parser.add_argument('--retire-verified-loose-copies',action='store_true');args=parser.parse_args()
    os.umask(0o077)
    with open('/run/lock/customer-care-preview-release.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        result=repack(ROOT,args.batch,retire=args.retire_verified_loose_copies)
    print(json.dumps({k:v for k,v in result.items() if k!='original_manifest_before_this_run'}))
