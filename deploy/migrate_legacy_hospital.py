"""Care-only, backed-up hospital migration orchestrator. Default is preflight.

Run with Python3.11 on the deployment host after the new care release is healthy.
The source service remains running. Never sends SMS or invokes a model.
"""
import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
from urllib.request import Request,urlopen

ROOT=Path('/root/customer-care-preview')
EXPORT=Path('/root/care-migration-20261204')
NAME='customer-care-preview'
TABLES=('hospital_resident','hospital_feedback','hospital_resident_event','customer_care_state',
    'customer_care_document','customer_care_task','chat','chat_message','chat_file','file','folder','access_grant')


def run(*args):
    return subprocess.check_output(args,text=True).strip()


def private(path,value):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    path.write_text(value);path.chmod(0o600)


def http(path,body=None,token=None):
    request=Request('http://127.0.0.1:28184'+path,data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+token} if token else {})})
    with urlopen(request,timeout=45) as response:return json.load(response)


def originals(db):
    records={}
    for name in TABLES:
        columns=db.execute('PRAGMA table_info("'+name+'")').fetchall()
        pk=[item[1] for item in sorted(columns,key=lambda item:item[5]) if item[5]]
        names=[item[1] for item in columns];indexes=[names.index(key) for key in pk]
        assert indexes,'Expected stable clinical primary key'
        records[name]={json.dumps([row[index] for index in indexes]):hashlib.sha256(json.dumps(row,ensure_ascii=False).encode()).hexdigest()
            for row in db.execute('SELECT * FROM "'+name+'"')}
    return records


def stop_import(container, label):
    probe=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=20)
    if probe.returncode:
        return
    info=json.loads(probe.stdout)[0]
    assert info['Config']['Labels'].get('vip.ican.care.migration')==label, 'Unrelated import container; care stays stopped'
    if info['State']['Running']:
        subprocess.run(['docker','stop','-t','30',container],capture_output=True,timeout=45)
    probe=subprocess.run(['docker','inspect',container],capture_output=True,text=True,timeout=20)
    if not probe.returncode:
        assert not json.loads(probe.stdout)[0]['State']['Running'], 'Import still running; care stays stopped'


def migrate(args):
    global EXPORT
    EXPORT=Path(args.export).resolve()
    assert EXPORT.parent==Path('/root') and EXPORT.name.startswith('care-migration-')
    from care_migration_guard import capture,verify
    release=json.loads((ROOT/'release.json').read_text())
    assert release['backend_commit']==args.commit,'Wrong deployed care version'
    manifest=json.loads((EXPORT/'manifest.json').read_text())
    snapshot_path=Path(manifest['snapshot_file']).resolve()
    assert snapshot_path.parent==EXPORT and snapshot_path.name=='snapshot-'+manifest['sha256']+'.json'
    assert hashlib.sha256(snapshot_path.read_bytes()).hexdigest()==manifest['sha256']
    snapshot=json.loads(snapshot_path.read_text())
    assert snapshot['schema']=='qiyuan-legacy-export-v2' and snapshot['namespace']=='api.ican.vip'
    scope_map=json.loads((ROOT/'migration/hospital_scopes.json').read_text())
    scope=scope_map['hospitals']['boxing-lean-cixiao']
    assert snapshot['hospital_key']=='boxing-lean-cixiao' and snapshot['hospital_scope']==scope
    assert snapshot['hospital_scope_digest']==hashlib.sha256(json.dumps(scope,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    assert snapshot['organizations']==scope['aliases'] and not snapshot['quarantine']
    assert manifest['originals_available']==manifest['attachments']
    info=json.loads(run('docker','inspect',NAME))[0]
    assert info['State']['Running']
    assert any(item['Destination']=='/app/backend/data' and item['Source']==str(ROOT/'data') for item in info['Mounts'])
    if not args.apply:
        print(json.dumps({'mode':'preflight','accounts':len(snapshot['accounts']),'archives':len(snapshot['cases']),
            'attachments':len(snapshot['attachments']),'snapshot':manifest['sha256'],'source_writes':0,'target_writes':0}))
        return
    assert shutil.disk_usage(ROOT).free>400*1024**2,'Insufficient space for migration backup and data'
    credentials_path=ROOT/'platform-admin.json'
    if credentials_path.exists():credentials=json.loads(credentials_path.read_text())
    else:raise RuntimeError('Independent platform administrator credentials required')
    auth=http('/api/v1/auths/signin',{'email':credentials['email'],'password':credentials['password']})
    token=auth['token'];mapping_path=ROOT/'migration/target.json'
    if mapping_path.exists():
        target=json.loads(mapping_path.read_text());assert target['hospital_key']==snapshot['hospital_key']
        hospital_id=target['hospital_id']
    else:
        assert not any(item['name']==scope['name'] for item in http('/api/v1/hospital/workspaces',token=token)), 'Resolve existing hospital mapping explicitly'
        hospital_id=http('/api/v1/groups/create',{'name':scope['name'],'description':'岐元笔记已审核专业账号与档案迁移'},token)['id']
        http('/api/v1/groups/id/'+hospital_id+'/users/add',{'user_ids':[auth['id']]},token)
        http('/api/v1/hospital/workspaces',{'group_id':hospital_id,'name':scope['name'],
            'owner_id':auth['id'],'model_id':'deepseek-v4.1-flash-1017'},token)
        private(mapping_path,json.dumps({'hospital_key':snapshot['hospital_key'],'hospital_id':hospital_id}))
    with sqlite3.connect(ROOT/'data/webui.db') as db:
        assert db.execute('SELECT name FROM care_hospital_workspace WHERE id=?',(hospital_id,)).fetchone()[0]==scope['name']
        assert not db.execute("SELECT id FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone(), 'Wait for pending care requests'
        assert not db.execute("SELECT id FROM customer_care_document WHERE status='generating' LIMIT 1").fetchone(), 'Wait for document generation'
    assert not http('/api/tasks',token=token)['tasks'],'Wait for active tasks'
    spec=importlib.util.spec_from_file_location('migration_helpers',ROOT/'migration/import_legacy.py')
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    env=dict(item.split('=',1) for item in info['Config']['Env'] if '=' in item)
    env.update(ENABLE_DB_MIGRATIONS='false',PYTHONPATH='/app/backend')
    env_path=ROOT/'migration/import-env';private(env_path,''.join(key+'='+value+'\n' for key,value in env.items()))
    source=next(item['Source'] for item in info['Mounts'] if item['Destination']=='/app/backend/open_webui')
    stamp=time.strftime('%Y%m%d%H%M%S',time.gmtime())
    from uuid import uuid4
    import_label=stamp+'-'+uuid4().hex
    container='qiyuan-care-legacy-import'
    assert subprocess.run(['docker','inspect',container],capture_output=True).returncode!=0, 'Previous import container requires recovery'
    command=['docker','run','--rm','--name',container,'--label','vip.ican.care.migration='+import_label,'--pull','never','--memory','350m',
        '--memory-swap','550m','--cpus','0.5','--network',info['HostConfig']['NetworkMode'],
        '--add-host','host.docker.internal:host-gateway','--env-file',str(env_path),
        '-v',source+':/app/backend/open_webui:ro','-v',str(ROOT/'data')+':/app/backend/data',
        '-v',str(EXPORT)+':/legacy-export:ro','-v',str(ROOT/'migration')+':/migration:ro',
        '--entrypoint','python',info['Image'],'/migration/import_legacy.py',
        '--snapshot','/legacy-export/'+snapshot_path.name,'--snapshot-sha256',manifest['sha256'],
        '--hospital-id',hospital_id,'--scope-file','/migration/hospital_scopes.json']
    results=[];stopped=False
    try:
        stopped=True;run('systemctl','stop','customer-care-preview.service')
        with sqlite3.connect(ROOT/'data/webui.db') as db:
            baseline=capture(db)
            affected={r['id'] for r in snapshot['cases'] if db.execute('SELECT 1 FROM care_legacy_archive WHERE source_case_id=? AND source_digest!=?',(r['id'],r['sha256'])).fetchone()}
            resident_sources={r[0]:r[1] for r in db.execute('SELECT resident_id,source_case_id FROM care_legacy_archive') if r[1] in affected}
            backup=ROOT/'backups'/('before-legacy-'+stamp+'.db')
            with sqlite3.connect(backup) as target:db.backup(target);assert target.execute('PRAGMA quick_check').fetchone()[0]=='ok'
            backup.chmod(0o600)
        upload=ROOT/'data/uploads';upload.mkdir(exist_ok=True)
        for item in snapshot['attachments']:
            if not item['available']:continue
            blob=(EXPORT/'blobs'/item['blob']).resolve()
            assert blob.parent==EXPORT/'blobs' and helper.checksum(blob)==item['sha256']
            destination=upload/helper.blob_name(snapshot['namespace'],item['source_case_id'],item)
            assert destination.resolve().parent==upload.resolve()
            if not destination.exists():os.link(blob,destination)
            else:assert helper.checksum(destination)==item['sha256'], 'Existing original differs; preserve it and resolve source version explicitly'
        for mode in ('dry_run','apply','repeat'):
            try:
                process=subprocess.run(command+(['--apply'] if mode!='dry_run' else []),text=True,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=600)
            except subprocess.TimeoutExpired as error:
                diagnostic=error.stderr or b''
                private(ROOT/'migration'/('error-'+stamp+'-'+mode+'.log'),diagnostic.decode(errors='replace') if isinstance(diagnostic,bytes) else diagnostic)
                raise
            if process.returncode:
                private(ROOT/'migration'/('error-'+stamp+'-'+mode+'.log'),process.stderr)
            lines=process.stdout.strip().splitlines()
            result=json.loads(lines[-1]) if lines else {'error':'no_result'}
            print(json.dumps({'step':mode,'exit_code':process.returncode,'result':result}),flush=True)
            assert process.returncode==0,'Migration failed; original records retained, inspect private diagnostic output'
            if mode=='dry_run':assert result['before']==result['after']
            if mode=='repeat':assert result['counts']['archives_new']==0 and result['counts']['archives_unchanged']==len(snapshot['cases'])
            results.append(result)
        with sqlite3.connect(ROOT/'data/webui.db') as db:
            current=capture(db)
            assert verify(baseline,current,resident_sources),'Native clinical changes were not preserved'
            assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
            # Limit model access to the new hospital group, preserving old grants.
            from uuid import uuid4
            if not db.execute("SELECT id FROM access_grant WHERE resource_type='model' AND resource_id=? AND principal_type='group' AND principal_id=? AND permission='read'",('deepseek-v4.1-flash-1017',hospital_id)).fetchone():
                db.execute('INSERT INTO access_grant(id,resource_type,resource_id,principal_type,principal_id,permission,created_at) VALUES (?,?,?,?,?,?,?)',
                    (str(uuid4()),'model','deepseek-v4.1-flash-1017','group',hospital_id,'read',int(time.time())))
        record={'hospital_id':hospital_id,'hospital_name':scope['name'],'snapshot':manifest['sha256'],
            'source_captured_at':snapshot['captured_at'],'source_commit':snapshot['source_commit'],
            'care_commit':args.commit,'results':results,'existing_care_rows_preserved':True,
            'model_requests':0,'source_writes':0,'finished_at_utc':stamp}
        private(ROOT/'migration/latest.json',json.dumps(record,ensure_ascii=False,indent=2))
    finally:
        if stopped:
            stop_import(container,import_label)
            run('systemctl','start','customer-care-preview.service')
    print('PASS: hospital migration complete from portable export; native clinical rows preserved')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--commit',required=True);parser.add_argument('--apply',action='store_true')
    parser.add_argument('--export',default=str(EXPORT))
    args=parser.parse_args()
    with open('/run/lock/customer-care-preview-release.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX);migrate(args)
