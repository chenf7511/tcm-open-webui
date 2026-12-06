"""One-time read-only source transfer. Never imports old bearer credentials.

Preserves the old expert business store and historical usage DB independently;
does not assign uncertain cost records to hospitals or enqueue old cases.
"""
import argparse,hashlib,json,os,sqlite3,time
from contextlib import closing
from pathlib import Path

ROOT=Path('/root/customer-care-preview')
EXPERT=Path('/root/projects/tcm-agent/.private/expert-review/reviews.sqlite3')
USAGE=Path('/root/tcm-model-usage/usage.sqlite3')
BUSINESS=('command','confirmation','packet','review','version')


def readonly(path):return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def preserve_audit(root,expert):
    """Append an immutable audit snapshot; never rewrite saved business rows."""
    target=root/'data/retained_history/legacy_sidecars'
    saved_path=target/'expert-audit.sqlite'
    assert not saved_path.exists(),'Preserve the prior immutable audit snapshot'
    with closing(readonly(target/'expert-business.sqlite')) as saved:
        ids=[row[0] for row in saved.execute("SELECT id FROM objects WHERE kind='review'")]
    count=0;chains=0
    with closing(readonly(expert)) as source,closing(sqlite3.connect(saved_path)) as saved:
        source.execute('BEGIN')
        saved.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY,review_id TEXT,body TEXT)')
        for identifier in ids:
            previous=None
            for row in source.execute('SELECT seq,review_id,body FROM events WHERE review_id=? ORDER BY seq',(identifier,)):
                value=json.loads(row[2]);body={key:v for key,v in value.items() if key!='digest'}
                actual=hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()
                assert value.get('previous_digest')==previous and value['digest']==actual,'Preserve source and reconcile broken audit before retirement'
                saved.execute('INSERT INTO events VALUES(?,?,?)',row);previous=value['digest'];count+=1
            if previous is not None:chains+=1
        saved.commit();assert saved.execute('PRAGMA quick_check').fetchone()[0]=='ok';source.rollback()
    saved_path.chmod(0o600)
    report={'events_preserved':count,'review_chains_verified':chains,'sha256':digest(saved_path),'bytes':saved_path.stat().st_size,
        'original_event_text_and_sequence_preserved':True,'oauth_objects_copied':0}
    path=target/'audit-manifest.json';path.write_text(json.dumps(report,indent=2));path.chmod(0o600)
    return report


def preserve(root,expert,usage):
    target=root/'data/retained_history/legacy_sidecars'
    assert not target.exists(),'Preserve existing immutable snapshot; never overwrite'
    assert expert.is_file() and not expert.is_symlink() and usage.is_file() and not usage.is_symlink()
    target.mkdir(parents=True,mode=0o700)
    counts={}
    with closing(readonly(expert)) as source,closing(sqlite3.connect(target/'expert-business.sqlite')) as saved:
        source.execute('BEGIN')
        saved.execute('CREATE TABLE objects(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id))')
        for kind in BUSINESS:
            rows=source.execute('SELECT kind,id,body FROM objects WHERE kind=?',(kind,)).fetchall()
            saved.executemany('INSERT INTO objects VALUES(?,?,?)',rows);counts[kind]=len(rows)
        saved.commit();assert saved.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        assert not saved.execute("SELECT 1 FROM objects WHERE kind LIKE 'oauth_%' LIMIT 1").fetchone()
        source.rollback()
    with closing(readonly(usage)) as source,closing(sqlite3.connect(target/'model-usage.sqlite')) as saved:
        source.backup(saved);saved.commit();assert saved.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        usage_calls=saved.execute('SELECT COUNT(*) FROM calls').fetchone()[0]
    report={'created_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'expert_business_objects':counts,
        'legacy_usage_calls':usage_calls,'oauth_bearer_credentials_copied':0,'clinical_requests_enqueued':0,
        'hospital_cost_attribution':'historical_source_only_not_in_new_ledger',
        'files':{p.name:{'sha256':digest(p),'bytes':p.stat().st_size} for p in target.iterdir()}}
    (target/'manifest.json').write_text(json.dumps(report,indent=2))
    for path in target.iterdir():path.chmod(0o600)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',required=True,action='store_true');parser.add_argument('--audit-only',action='store_true');args=parser.parse_args()
    os.umask(0o077)
    if not args.audit_only:print(json.dumps(preserve(ROOT,EXPERT,USAGE)))
    print(json.dumps(preserve_audit(ROOT,EXPERT)))
