"""Check full text retention, restart persistence and consistent SQLite backup."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time
import uuid
from verify_openwebui import request, expect, ROOT, PRIVATE

result={}
model='eval-long-model'
created=request('/api/v1/models/create','POST',json={'id':model,'name':model,'meta':{},'params':{},
    'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]})
assert created.status_code in (200,401), created.status_code
expect(request('/api/models'))
chat=expect(request('/api/v1/chats/new','POST',role='doctor',json={'chat':{
    'title':'E2E Full narrative retention','history':{'messages':{},'currentId':None},'models':[model],'params':{}}}))
cid=chat['id']; aid=str(uuid.uuid4()); uid=str(uuid.uuid4())
response=expect(request('/api/chat/completions','POST',role='doctor',json={
    'model':model,'stream':False,'chat_id':cid,'parent_id':None,'id':aid,
    'user_message':{'id':uid,'role':'user','content':'Synthetic full narrative test','parentId':None,'childrenIds':[],'timestamp':int(time.time())},
    'messages':[{'role':'user','content':'Synthetic full narrative test'}]}))
expected='E2E_LONG_BEGIN\n'+('保留完整原文 Synthetic narrative 0123456789.\n'*2048)+'E2E_LONG_END'
assert response['choices'][0]['message']['content']==expected
saved=expect(request('/api/v1/chats/'+cid,role='doctor'))
actual=saved['chat']['history']['messages'][aid]['content']
assert actual==expected, 'Stored content differs from full output'
result['full_text']={'characters':len(actual),'sha256':hashlib.sha256(actual.encode()).hexdigest(),'exact_match':True,'source':'controlled fixture'}
subprocess.run(['docker','restart','hospital-eval-open-webui'],check=True,stdout=subprocess.DEVNULL)
for _ in range(70):
    try:
        saved=expect(request('/api/v1/chats/'+cid,role='doctor'))
        if saved['chat']['history']['messages'][aid]['content']==expected: break
    except Exception:
        pass
    time.sleep(1)
else: raise AssertionError('History unavailable after restart')
result['restart']={'same_account_token_valid':True,'history_exact_match':True}
backup_dir=PRIVATE/'backups';backup_dir.mkdir(exist_ok=True)
db=sqlite3.connect(PRIVATE/'open-webui/webui.db')
backup=sqlite3.connect(backup_dir/'open-webui.sqlite')
db.backup(backup)
assert backup.execute('pragma integrity_check').fetchone()[0]=='ok'
assert backup.execute('select count(*) from chat').fetchone()[0]>0
result['sqlite_backup']={'integrity_check':'ok','chat_count':backup.execute('select count(*) from chat').fetchone()[0],
    'restored_copy_readable':True,'vector_and_file_backup':'separate operations required'}
backup.close();db.close()
(ROOT/'evidence/openwebui-retention.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
ids=json.loads((PRIVATE/'openwebui-artifacts.json').read_text());ids['full_text_chat_id']=cid
(PRIVATE/'openwebui-artifacts.json').write_text(json.dumps(ids,indent=2))
print(json.dumps(result,ensure_ascii=False))
