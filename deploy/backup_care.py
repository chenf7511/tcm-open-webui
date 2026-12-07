"""Independent on-host clinical backup. No old service/code/venv required.

SQLite is copied online. Immutable originals/source versions use hardlinks.
The separately dumped vector index is rebuildable, not a cross-DB transaction.
Diagnostics keep their own live retention. No automatic restore is provided.
"""
import argparse,hashlib,json,os,re,shutil,sqlite3,subprocess,time
from contextlib import closing
from pathlib import Path,PurePosixPath
ROOT=Path('/root/customer-care-preview')


def checksum(path):
    result=hashlib.sha256()
    with path.open('rb') as file:
        while chunk:=file.read(1024*1024):result.update(chunk)
    return result.hexdigest()


def immutable_tree(source,target):
    source=source.resolve();target.mkdir(mode=0o700,parents=True,exist_ok=True);count=0
    for folder,dirs,files in os.walk(source,followlinks=False):
        relative=Path(folder).relative_to(source);dest=target/relative;dest.mkdir(mode=0o700,parents=True,exist_ok=True)
        if any((Path(folder)/name).is_symlink() for name in dirs+files):raise ValueError('Backup does not follow symlinks')
        for name in files:
            item=Path(folder)/name
            os.link(item,dest/name);count+=1
    return count


def sqlite_snapshot(source,target):
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(target)) as dest:
        src.backup(dest);dest.commit();assert dest.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    target.chmod(0o600)


def verify_referenced_originals(stage):
    """Validate against the frozen DB, not the concurrently changing directory.

    A delete between the SQLite snapshot and os.walk must fail this batch;
    otherwise a successful manifest could refer to an original never linked.
    """
    required=[]
    with closing(sqlite3.connect((stage/'webui.db').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'file' in tables:
            prefix=PurePosixPath('/app/backend/data')
            for (raw,) in db.execute("SELECT path FROM file WHERE path IS NOT NULL AND path!=''"):
                path=PurePosixPath(raw)
                if not path.is_relative_to(prefix) or '..' in path.parts:raise ValueError('Unsupported original storage path')
                relative=path.relative_to(prefix)
                if not relative.parts or relative.parts[0]!='uploads':raise ValueError('Unexpected original storage scope')
                required.append(stage.joinpath(*relative.parts))
        if 'care_legacy_revision' in tables:
            for (raw,) in db.execute('SELECT raw_file FROM care_legacy_revision'):
                relative=PurePosixPath(raw)
                if relative.is_absolute() or '..' in relative.parts:raise ValueError('Unexpected source version path')
                required.append((stage/'care_legacy_sources').joinpath(*relative.parts))
    missing=sum(not p.is_file() or p.is_symlink() for p in required)
    if missing:raise ValueError('Backup is incomplete: '+str(missing)+' referenced originals missing')
    return len(required)


def _backup(root,*,dump_vector=True,retention=14,owned_stages):
    assert retention>=1,'Keep at least one completed snapshot'
    data=root/'data';assert (data/'webui.db').is_file()
    snapshot_bytes=sum(p.stat().st_size for p in (data/'webui.db',data/'care_usage/usage.sqlite') if p.is_file())
    assert shutil.disk_usage(root).free>snapshot_bytes+512*1024**2,'Keep space for snapshot plus live-care reserve'
    daily=root/'backups/daily';daily.mkdir(mode=0o700,parents=True,exist_ok=True)
    stamp=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime());stage=daily/(stamp+'.partial');stage.mkdir(mode=0o700)
    owned_stages.append(stage)
    sqlite_snapshot(data/'webui.db',stage/'webui.db')
    # The accounting DB is mutable: hardlinks would not produce a snapshot.
    usage=data/'care_usage/usage.sqlite'
    if usage.is_symlink():raise ValueError('Unexpected usage storage symlink')
    if usage.is_file():
        (stage/'care_usage').mkdir(mode=0o700)
        sqlite_snapshot(usage,stage/'care_usage/usage.sqlite')
    counts={}
    for name in ('uploads','care_legacy_sources','retained_history'):
        source=data/name
        if source.is_symlink():raise ValueError('Unexpected clinical storage symlink')
        if source.is_dir():counts[name]=immutable_tree(source,stage/name)
    verified=verify_referenced_originals(stage)
    # Immutable early-source packages are outside the application data mount.
    source_archives=root/'source-archives'
    if source_archives.is_symlink():raise ValueError('Unexpected source archive symlink')
    if source_archives.is_dir():
        for batch in source_archives.iterdir():
            if re.fullmatch(r'\d{8}T\d{6}Z',batch.name) and batch.is_dir() and not batch.is_symlink():
                manifest=json.loads((batch/'manifest.json').read_text())
                assert manifest['status']=='verified','Unverified source batch'
                if manifest.get('storage_format')=='zip64-deflate-v1':
                    target=stage/'source-archives'/batch.name;target.mkdir(parents=True,mode=0o700)
                    for name in ('manifest.json','inventory.sqlite','blobs.zip'):
                        assert (batch/name).is_file() and not (batch/name).is_symlink(),'Missing packed original'
                        os.link(batch/name,target/name)
                    assert checksum(target/'blobs.zip')==manifest['blobs_zip_sha256'],'Packed source checksum mismatch'
                    assert checksum(target/'inventory.sqlite')==manifest['inventory_sha256'],'Packed source inventory mismatch'
                    counts['source-archives/'+batch.name]=3
                else:
                    counts['source-archives/'+batch.name]=immutable_tree(batch,stage/'source-archives'/batch.name)
                    assert counts['source-archives/'+batch.name]==manifest['unique_blobs']+2,'Source package file inventory is incomplete'
    for name in ('env','native-phone.env','release.json','source-preservation-report.json'):
        if (root/name).is_file():shutil.copyfile(root/name,stage/name);(stage/name).chmod(0o600)
    if dump_vector:
        values=dict(line.split('=',1) for line in (root/'env').read_text().splitlines() if '=' in line and not line.startswith('#'))
        from urllib.parse import urlsplit
        assert urlsplit(values['PGVECTOR_DB_URL']).path=='/customer_care_preview','Only the new care vector database may be backed up'
        with (stage/'care-vector.dump').open('wb') as output,(stage/'vector-backup.log').open('w') as error:
            result=subprocess.run(['docker','exec','hospital-eval-pgvector','pg_dump','-U','evaluation','-Fc','--no-owner','--no-acl','customer_care_preview'],stdout=output,stderr=error)
        for file in (stage/'care-vector.dump',stage/'vector-backup.log'):file.chmod(0o600)
        assert result.returncode==0,'Own vector database backup failed; inspect private diagnostic'
    manifest={'created_at_utc':stamp,'sqlite_quick_check':'ok','original_links':counts,'verified_required_originals':verified,'vector_dump':dump_vector,
        'cross_database_transaction':False,'diagnostics_store':'live_store_with_own_retention',
        'usage_sqlite_snapshot':usage.is_file(),'retention_snapshots':retention}
    (stage/'manifest.json').write_text(json.dumps(manifest,indent=2));(stage/'manifest.json').chmod(0o600)
    final=daily/stamp;stage.rename(final)
    completed=sorted([p for p in daily.iterdir() if re.fullmatch(r'\d{8}T\d{6}Z',p.name) and p.is_dir() and not p.is_symlink() and (p/'manifest.json').is_file()],key=lambda p:p.name,reverse=True)
    for old in completed[retention:]:
        assert old.resolve().parent==daily.resolve() and old!=final
        shutil.rmtree(old)
    return manifest


def backup(root,*,dump_vector=True,retention=14):
    """A failed attempt owns only its new staging directory, never prior backups."""
    root=Path(root).resolve();owned=[]
    try:
        return _backup(root,dump_vector=dump_vector,retention=retention,owned_stages=owned)
    except BaseException:
        for stage in owned:
            if stage.exists():
                assert stage.parent.resolve()==(root/'backups/daily').resolve() and not stage.is_symlink()
                shutil.rmtree(stage)
        raise


if __name__=='__main__':
    import fcntl
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true',required=True);parser.parse_args()
    with open('/run/lock/customer-care-preview-release.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX);print(json.dumps(backup(ROOT)))
