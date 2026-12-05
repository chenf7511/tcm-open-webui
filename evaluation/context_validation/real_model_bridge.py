"""Development-only SSH transport. Credentials remain inside the cloud host.

Input is supplied by explicit synthetic/deidentified acceptance scripts, not read
from clinical databases. The only DB read is existing provider configuration.
"""
import json
import os
import shlex
import subprocess
import time

REMOTE = r'''
import json,sqlite3,sys,urllib.request,urllib.parse,urllib.error,time,re
task=json.load(sys.stdin); payload=task['payload']; path=task['path']
assert path in ('/embeddings','/chat/completions')
with sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True) as db:
 cfg={k:json.loads(v) for k,v in db.execute("SELECT key,value FROM config WHERE key LIKE 'openai.%' OR key LIKE 'rag.openai.%' OR key='rag.embedding_model'")}
if path=='/embeddings':
 assert payload['model']=='text-embedding-v4'==cfg['rag.embedding_model']
 base,key=cfg['rag.openai.api_base_url'],cfg['rag.openai.api_key']
else:
 assert payload['model']=='deepseek-v4.1-flash-1017'
 assert 0<payload['max_tokens']<=12000 and not payload.get('stream')
 bases,keys=cfg['openai.api_base_urls'],cfg['openai.api_keys']
 index=next(i for i,b in enumerate(bases) if (urllib.parse.urlsplit(b).hostname or '').endswith('.aliyuncs.com') and keys[i])
 base,key=bases[index],keys[index]
assert (urllib.parse.urlsplit(base).hostname or '').endswith('.aliyuncs.com')
request=urllib.request.Request(base.rstrip('/')+path,data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
started=time.monotonic()
try:
 with urllib.request.urlopen(request,timeout=180) as response:
  result=json.load(response)
 print(json.dumps({'response':result,'provider_seconds':time.monotonic()-started},ensure_ascii=False))
except urllib.error.HTTPError as error:
 try:detail=json.load(error)
 except Exception:detail={}
 detail=detail.get('error',detail) if isinstance(detail,dict) else {}
 message=re.sub(r'sk-[A-Za-z0-9_-]+','[redacted]',str(detail.get('message') or detail.get('Message') or ''))
 print(json.dumps({'error':{'http_status':error.code,'code':detail.get('code') or detail.get('Code'),
                          'message':message[:500]},'provider_seconds':time.monotonic()-started},ensure_ascii=False))
'''


def remote(path, payload, ledger=None):
    started = time.monotonic()
    record = {'path': path, 'payload': payload, 'usage_class': 'development_test', 'started_at': time.time()}
    try:
        command = (['/usr/bin/python3.11', '-c', REMOTE.replace('/app/backend/data/webui.db', '/root/customer-care-preview/data/webui.db')]
                   if os.getenv('CARE_ACCEPTANCE_LOCAL_BRIDGE') == '1' and os.name != 'nt' else
                   ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@39.96.116.122',
                    'docker exec -i customer-care-preview python -c ' + shlex.quote(REMOTE)])
        result = subprocess.run(command,
            input=json.dumps({'path': path, 'payload': payload}, ensure_ascii=False), capture_output=True,
            encoding='utf-8', timeout=195)
        if result.returncode:
            raise RuntimeError('Provider acceptance transport failed: exit ' + str(result.returncode))
        value = json.loads(result.stdout)
        if value.get('error'):
            record['provider_error'] = value['error']
            raise RuntimeError('Acceptance provider error ' + str(value['error']))
        record.update(value, completed=True)
        return value
    except Exception as exc:
        record.update(error=type(exc).__name__, completed=False)
        raise
    finally:
        record['including_transport_seconds'] = time.monotonic() - started
        if ledger:
            with ledger.open('a', encoding='utf-8') as output:
                output.write(json.dumps(record, ensure_ascii=False) + '\n')
