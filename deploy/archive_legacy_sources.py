"""Immutable, private source-data preservation; never ingests into clinical use.

Only original data directories are copied. Browser profiles/login credentials
are excluded. Decryption keys are retained separately from the data archive.
Paths in the private SQLite inventory can be sensitive; stdout is aggregate.
"""
import argparse,hashlib,json,os,shutil,sqlite3,time
from contextlib import closing
from pathlib import Path

DATA_NAMES=('gstyun','macrocura','wenzhi','knowledge-media','import_records','cases','knowledge_items','batch20_20260702','eval')


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        while chunk:=f.read(1024*1024):h.update(chunk)
    return h.hexdigest()


def excluded(path):
    names=[p.lower() for p in path.parts]
    if any(n in ('cloud-profile','__pycache__','.git','node_modules') or n.startswith('browser-profile') for n in names):return 'browser_or_cache'
    name=names[-1]
    if name.endswith('.key'):return 'separately_held_key'
    if name in ('source-login.json','.env','storage-state.json','storage_state.json','cookies.json') or 'credentials' in name:return 'login_credential'
    return ''


def copy_key(source,target,*,expected_size=32):
    assert source.is_file() and not source.is_symlink() and source.stat().st_size==expected_size
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    target.parent.chmod(0o700)
    if target.exists():assert digest(source)==digest(target),'Existing recovery key differs'
    else:shutil.copyfile(source,target)
    target.chmod(0o600)
    assert digest(source)==digest(target)


def preserve(sources,target,pool=None,*,metadata=None):
    assert not target.exists() and not target.is_symlink(),'Use a fresh immutable archive'
    stage=target.with_name(target.name+'.partial');assert not stage.exists()
    stage.mkdir(mode=0o700,parents=True);blobs=stage/'blobs';blobs.mkdir(mode=0o700)
    index=stage/'inventory.sqlite';counts={};skipped={};unique=0;reused=0;total_bytes=0
    with closing(sqlite3.connect(index)) as db:
        index.chmod(0o600)
        db.executescript('CREATE TABLE files(source TEXT,path TEXT,sha256 TEXT,bytes INTEGER,mtime_ns INTEGER,PRIMARY KEY(source,path));CREATE TABLE exclusions(source TEXT,path TEXT,reason TEXT);')
        for label,root in sources.items():
            assert root.is_dir() and not root.is_symlink()
            count=logical=0
            for folder,dirs,files in os.walk(root,followlinks=False):
                for name in list(dirs):
                    p=Path(folder)/name;relative=p.relative_to(root)
                    reason='symlink' if p.is_symlink() else excluded(relative)
                    if reason:
                        dirs.remove(name);db.execute('INSERT INTO exclusions VALUES(?,?,?)',(label,str(relative),reason));skipped[reason]=skipped.get(reason,0)+1
                for name in files:
                    p=Path(folder)/name;relative=p.relative_to(root)
                    reason='symlink' if p.is_symlink() else excluded(relative)
                    if reason:
                        db.execute('INSERT INTO exclusions VALUES(?,?,?)',(label,str(relative),reason));skipped[reason]=skipped.get(reason,0)+1;continue
                    assert p.is_file() and p.resolve().is_relative_to(root.resolve())
                    stat=p.stat();sha=digest(p);dest=blobs/sha
                    if not dest.exists():
                        existing=pool/sha if pool else None
                        if existing and existing.is_file() and not existing.is_symlink() and digest(existing)==sha:
                            os.link(existing,dest);reused+=1
                        else:
                            assert shutil.disk_usage(stage).free>stat.st_size+1024**3,'Preserve 1GiB operating reserve'
                            temp=blobs/(sha+'.partial');shutil.copyfile(p,temp);temp.chmod(0o600)
                            assert digest(temp)==sha,'Source changed during preservation'
                            temp.rename(dest)
                        unique+=1
                    final=p.stat();assert (stat.st_ino,stat.st_size,stat.st_mtime_ns)==(final.st_ino,final.st_size,final.st_mtime_ns),'Source changed; incomplete batch retained'
                    db.execute('INSERT INTO files VALUES(?,?,?,?,?)',(label,relative.as_posix(),sha,stat.st_size,stat.st_mtime_ns))
                    count+=1;logical+=stat.st_size
                    if count%1000==0:db.commit()
            counts[label]={'files':count,'logical_bytes':logical};total_bytes+=logical;db.commit()
            print(json.dumps({'source':label,'files_preserved':count}),flush=True)
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        # Verify the frozen inventory, including duplicate references, before publish.
        for sha,size in db.execute('SELECT sha256,MAX(bytes) FROM files GROUP BY sha256'):
            p=blobs/sha;assert p.is_file() and not p.is_symlink() and p.stat().st_size==size and digest(p)==sha,'Incomplete archived original'
    manifest={'status':'verified','schema':'care-source-preservation-v1','captured_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
        'sources':counts,'files':sum(c['files'] for c in counts.values()),'unique_blobs':unique,'reused_retained_blobs':reused,'logical_bytes':total_bytes,
        'excluded':skipped,'inventory_sha256':digest(index),'access':'server_administrator_only_no_application_mount',
        'clinical_ingestion':False,'training':False,'metadata':metadata or {}}
    f=stage/'manifest.json';f.write_text(json.dumps(manifest,indent=2));f.chmod(0o600);stage.rename(target)
    return manifest


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true',required=True);parser.parse_args()
    import fcntl
    os.umask(0o077)
    root=Path('/root/customer-care-preview');source=Path('/root/projects/tcm-agent/.private')
    keys=Path('/root/.config/customer-care-preview/legacy-archive-keys')
    with open('/run/lock/customer-care-preview-release.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        copy_key(source/'macrocura/teaching-case-archive.key',keys/'macrocura-teaching-v1.key')
        copy_key(Path('/root/.config/tcm-agent/keys/wenzhi-archive-v1.key'),keys/'wenzhi-archive-v1.key')
        copy_key(source/'eval/keys/gstyun_eval_hmac.key',keys/'gstyun-evaluation-hmac.key',expected_size=65)
        sources={name:source/name for name in DATA_NAMES if (source/name).is_dir()}
        sources['recovery_tooling']=root/'migration/legacy-recovery-tooling'
        result=preserve(sources,root/'source-archives'/time.strftime('%Y%m%dT%H%M%SZ',time.gmtime()),root/'data/retained_history/blobs',
            metadata={'recovery_key_aliases':['macrocura-teaching-v1','wenzhi-archive-v1'],'old_services_required_for_reading':False})
        print(json.dumps(result),flush=True)
