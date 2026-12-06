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
    parser=argparse.ArgumentParser();parser.add_argument('--apply',required=True,action='store_true');parser.parse_args()
    os.umask(0o077);print(json.dumps(preserve(ROOT,EXPERT,USAGE)))
