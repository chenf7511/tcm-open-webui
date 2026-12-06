"""Verify isolated vector restore, source-file restore and exact synthetic MCP receipt."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import uuid
import httpx
from seed import ROOT, PRIVATE, CREDS

RESULT={}
BACKUPS=PRIVATE/'backups';BACKUPS.mkdir(exist_ok=True)
def pg(database,sql):
    return subprocess.check_output(['docker','exec','hospital-eval-pgvector','psql','-U','evaluation','-d',database,'-tAc',sql],text=True).strip()
for database in ['openwebui','evaluation']:
    restored=database+'_restore_'+uuid.uuid4().hex[:8]
    dump=subprocess.check_output(['docker','exec','hospital-eval-pgvector','pg_dump','-U','evaluation',database])
    (BACKUPS/(database+'-vector.sql')).write_bytes(dump)
    databases=pg('postgres','SELECT datname FROM pg_database').splitlines()
    if restored not in databases:
        subprocess.run(['docker','exec','hospital-eval-pgvector','createdb','-U','evaluation',restored],check=True)
        subprocess.run(['docker','exec','-i','hospital-eval-pgvector','psql','-v','ON_ERROR_STOP=1','-U','evaluation','-d',restored],
                       input=dump,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
    count_sql='SELECT count(*) FROM pg_tables WHERE schemaname = current_schema()'
    assert pg(database,count_sql)==pg(restored,count_sql)
    row_counts={}
    for table in pg(database,'SELECT tablename FROM pg_tables WHERE schemaname = current_schema()').splitlines():
        query='SELECT count(*) FROM "'+table.replace('"','""')+'"'
        assert pg(database,query)==pg(restored,query)
        row_counts[table]=int(pg(restored,query))
    RESULT[database+'_vector_backup']={'restored_to_isolated_database':True,'public_tables':int(pg(restored,count_sql)),
        'row_counts_verified':row_counts}
source=PRIVATE/'open-webui/uploads'
if source.exists():
    archive=BACKUPS/'openwebui-uploads.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:tar.add(source,arcname='uploads')
    restored=BACKUPS/'file-restore';restored.mkdir(exist_ok=True)
    with tarfile.open(archive) as tar:tar.extractall(restored,filter='data')
    files=[p for p in source.rglob('*') if p.is_file()]
    assert files
    for path in files:
        assert hashlib.sha256(path.read_bytes()).digest()==hashlib.sha256((restored/'uploads'/path.relative_to(source)).read_bytes()).digest()
    RESULT['source_file_backup']={'files_restored_and_hash_checked':len(files)}

client=httpx.Client(timeout=15,headers={'Authorization':'Bearer '+CREDS['mcp_key']})
lc_file_count=0
for directory in ['lc-uploads','lc-images']:
    source=PRIVATE/directory
    archive=BACKUPS/(directory+'.tar.gz')
    with tarfile.open(archive,'w:gz') as tar:tar.add(source,arcname=directory)
    restored=BACKUPS/('restore-'+directory);restored.mkdir(exist_ok=True)
    with tarfile.open(archive) as tar:tar.extractall(restored,filter='data')
    for path in source.rglob('*'):
        if path.is_file():
            assert hashlib.sha256(path.read_bytes()).digest()==hashlib.sha256((restored/directory/path.relative_to(source)).read_bytes()).digest()
            lc_file_count+=1
assert lc_file_count>0
RESULT['librechat_source_files_backup']={'files_restored_and_hash_checked':lc_file_count}
def call(arguments):
    response=client.post('http://127.0.0.1:28100/mcp',json={
        'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'return_expert_opinion','arguments':arguments}})
    response.raise_for_status();return response.json()['result']
original='合成专家反馈，保持原文。\nNo summarization or rewriting.\n待核实，临床尚未采用。'
refused=call({'resident_id':'E2E_A001','opinion_text':original,'human_confirmed':False})
assert refused.get('isError') is True
accepted=call({'resident_id':'E2E_A001','opinion_text':original,'human_confirmed':True})
receipt=json.loads(accepted['content'][0]['text'])
assert receipt['opinion_text']==original and receipt['digest']==hashlib.sha256(original.encode()).hexdigest()
assert receipt['clinical_adoption']=='pending'
RESULT['synthetic_mcp_receipt']={'unconfirmed_rejected':True,'exact_sha256_match':True,'clinical_adoption':'pending',
    'scope':'Protocol fixture only; not an implemented hospital expert approval workflow'}
(ROOT/'evidence/backup-and-mcp.json').write_text(json.dumps(RESULT,indent=2,ensure_ascii=False))
print(json.dumps(RESULT,ensure_ascii=False))
