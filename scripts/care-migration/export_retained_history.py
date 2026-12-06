"""One-time read-only source export. No source code is needed by the new runtime.

Keep every business row except active authentication sessions/challenges/invites.
The resulting SQLite, originals and manifest belong to the NEW platform. They
are restricted to the platform super-admin; no unresolved hospital is inferred.
Run on the migration host with Python + psycopg, not from the web application.
"""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from uuid import uuid5, NAMESPACE_URL

EXCLUDED={'tcm_sessions','tcm_web_login_challenges','tcm_doctor_invites'}


def checksum(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        while part:=stream.read(1024*1024):value.update(part)
    return value.hexdigest()


def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def create_schema(db):
    db.executescript('''
    CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE records(kind TEXT NOT NULL,id TEXT NOT NULL,parent_id TEXT NOT NULL,
      name TEXT NOT NULL,owner_id TEXT NOT NULL,updated_at TEXT NOT NULL,sha256 TEXT NOT NULL,
      byte_count INTEGER NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(kind,id));
    CREATE INDEX record_parent ON records(kind,parent_id);
    CREATE INDEX record_updated ON records(kind,updated_at DESC,id);
    CREATE TABLE assets(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,filename TEXT NOT NULL,
      available INTEGER NOT NULL,sha256 TEXT NOT NULL,byte_count INTEGER NOT NULL,reason TEXT NOT NULL);
    CREATE INDEX asset_case ON assets(case_id);
    ''')


def label(kind,row):
    data=row.get('data') or {}
    if kind=='tcm_cases':
        profile=data.get('profile_data') or {}
        intake=(profile.get('digital_twin') or {}).get('intake') or {}
        return str((profile.get('patient_identity') or {}).get('name') or (intake.get('profile') or {}).get('name') or '历史档案 '+row['id'][:8])[:160]
    return str(row.get('title') or row.get('name') or data.get('name') or data.get('display_name') or row.get('code') or '')[:160]


def export(db,target,project,upload_root,source_commit):
    target.mkdir(mode=0o700,parents=True,exist_ok=True)
    assert not (target/'history.sqlite').exists(),'Export target must be fresh'
    path=target/'history.next.sqlite';assert not path.exists()
    out=sqlite3.connect(path);path.chmod(0o600);create_schema(out)
    counts={};files=missing=0
    blobs=target/'blobs';blobs.mkdir(mode=0o700,exist_ok=True)
    def asset(case_id,identifier,filename,resolved,allowed):
        nonlocal files,missing
        digest='';size=0;reason='outside_approved_source_root_or_missing'
        if allowed and resolved.is_file() and not resolved.is_symlink():
            digest=checksum(resolved);size=resolved.stat().st_size
            destination=blobs/digest
            if not destination.exists():
                assert shutil.disk_usage(target).free-size>1024**3,'Keep 1GiB reserve'
                temporary=blobs/(digest+'.tmp')
                shutil.copyfile(resolved,temporary);temporary.chmod(0o600)
                assert checksum(temporary)==digest,'Source original changed during copy'
                os.replace(temporary,destination)
            else:assert checksum(destination)==digest
            files+=1;reason=''
        else:missing+=1
        out.execute('INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?,?)',
            (identifier,case_id,filename,int(bool(digest)),digest,size,reason))
    tables=[r[0] for r in db.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE 'tcm_%' ORDER BY table_name") if r[0] not in EXCLUDED]
    for table in tables:
        assert table.replace('_','').isalnum()
        count=0
        with db.cursor(name='retained_'+table) as cursor:
            cursor.itersize=50;cursor.execute('SELECT row_to_json(t)::text FROM "'+table+'" t')
            for (raw,) in cursor:
                row=json.loads(raw);binary=raw.encode()
                identifier=str(row.get('id') or row.get('mobile_hash') or row.get('user_id') or hashlib.sha256(binary).hexdigest())
                if table=='tcm_account_identities':identifier=canonical([row['provider'],row['subject']])
                parent=str(row.get('version_id') or row.get('item_id') or row.get('source_item_id') or '')
                out.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',(table,identifier,parent,label(table,row),
                    str(row.get('owner_user_id') or row.get('user_id') or ''),str(row.get('updated_at') or row.get('captured_at') or ''),
                    hashlib.sha256(binary).hexdigest(),len(binary),gzip.compress(binary,compresslevel=6,mtime=0)))
                if table=='tcm_cases':
                    seen=set()
                    for event in (row.get('data') or {}).get('events') or []:
                        for item in event.get('attachments') or []:
                            if not isinstance(item,dict) or not item.get('id') or not item.get('storage_path') or item['id'] in seen:continue
                            seen.add(item['id']);original=Path(item['storage_path'])
                            resolved=(original if original.is_absolute() else upload_root/original).resolve()
                            case_root=(upload_root/row['id']).resolve()
                            allowed=case_root.parent==upload_root and resolved.is_relative_to(case_root)
                            asset(row['id'],str(uuid5(NAMESPACE_URL,'retained:'+row['id']+':'+item['id'])),str(item.get('filename') or 'original'),resolved,allowed)
                if table=='tcm_knowledge_snapshots' and row.get('storage_ref'):
                    ref=Path(row['storage_ref']);resolved=(ref if ref.is_absolute() else project/ref).resolve()
                    asset('knowledge:'+identifier,'knowledge:'+identifier,resolved.name,resolved,
                        resolved.is_relative_to((project/'.private').resolve()) and resolved.suffix in ('.json','.gz'))
                count+=1
                if count%500==0:out.commit()
        counts[table]=count;out.commit()
        print(json.dumps({'table':table,'rows':count}),flush=True)
    metadata={'schema':'care-retained-history-v1','source_commit':source_commit,
        'captured_at':datetime.now(timezone.utc).isoformat(),'access':'platform_super_admin_only',
        'excluded_active_credentials':canonical(sorted(EXCLUDED)),
        'ownership_policy':'No hospital inferred. Transfer only after explicit ownership confirmation.'}
    out.executemany('INSERT INTO metadata VALUES(?,?)',metadata.items());out.commit()
    assert out.execute('PRAGMA quick_check').fetchone()[0]=='ok';out.close()
    os.replace(path,target/'history.sqlite')
    manifest={**metadata,'counts':counts,'assets_available':files,'assets_missing':missing,
        'database_sha256':checksum(target/'history.sqlite'),'source_writes':0,'model_requests':0,'sms_sent':0}
    (target/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2));(target/'manifest.json').chmod(0o600)
    print(json.dumps(manifest),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
    target=Path(args.output).resolve()
    assert target.parent==Path('/root') and target.name.startswith('care-retained-'),'Dedicated private export required'
    pid=subprocess.check_output(['systemctl','show','tcm-agent.service','-p','MainPID','--value'],text=True).strip();assert pid!='0'
    env=dict(x.decode().split('=',1) for x in Path('/proc/'+pid+'/environ').read_bytes().split(b'\0') if b'=' in x)
    project=Path('/root/projects/tcm-agent')
    from dotenv import dotenv_values
    import psycopg
    env={**dotenv_values(project/'.env'),**env}
    upload=Path(env.get('UPLOAD_STORE_DIR') or '.private/uploads')
    upload=(upload if upload.is_absolute() else project/upload).resolve()
    commit=subprocess.check_output(['git','-C',str(project),'rev-parse','HEAD'],text=True).strip()
    with psycopg.connect(env['DATABASE_URL'],options='-c default_transaction_read_only=on -c statement_timeout=120000',application_name='care_retained_read_only_export') as db:
        db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        export(db,target,project,upload,commit)
        db.rollback()


if __name__=='__main__':main()
