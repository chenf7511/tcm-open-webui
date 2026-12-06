"""Test project/folder context in fresh conversations, without resending files."""
import json
import time
import uuid
import sys
from verify_openwebui import request as ow, expect as ow_expect, new_chat, ROOT, PRIVATE
from verify_librechat import request as lc, expect as lc_expect, start,wait_answer,message_text

report=ROOT/'evidence/project-context.json'
result=json.loads(report.read_text()).get('results',[]) if report.exists() else []
def run(name,fn):
    t=time.monotonic()
    try:row={'name':name,'status':'pass','details':fn()}
    except Exception as error:row={'name':name,'status':'fail','details':str(error)[:1000]}
    row['seconds']=round(time.monotonic()-t,3)
    result[:]=[item for item in result if item['name']!=name];result.append(row)
    (ROOT/'evidence/project-context.json').write_text(json.dumps({'results':result},indent=2,ensure_ascii=False))
    print(json.dumps(row,ensure_ascii=False),flush=True)

def openwebui():
    ids=json.loads((PRIVATE/'openwebui-artifacts.json').read_text());folder_id=ids['folder_id']
    folder=ow_expect(ow('/api/v1/folders/'+folder_id,role='doctor'))
    data=folder.get('data') or {}
    data['files']=[{'type':'file','id':ids['file_id'],'name':'Synthetic resident source'}]
    ow_expect(ow('/api/v1/folders/'+folder_id+'/update','POST',role='doctor',json={'data':data}))
    chat=ow_expect(new_chat('nurse',folder_id));aid=str(uuid.uuid4())
    prompt='Read the project folder source material. Return its report date and verification code. Use the available knowledge tool if needed.'
    response=ow('/api/chat/completions','POST',role='nurse',json={'model':'deepseek-v4.1-flash-1017',
        'stream':True,'chat_id':chat['id'],'folder_id':folder_id,'parent_id':None,'id':aid,
        'session_id':'e2e-synthetic-ui-transport',
        'user_message':{'id':str(uuid.uuid4()),'role':'user','content':prompt,'parentId':None,'childrenIds':[],'timestamp':int(time.time())},
        'messages':[{'role':'user','content':prompt}]})
    assert response.status_code==200,response.text[:200]
    content=''
    for _ in range(70):
        saved=ow_expect(ow('/api/v1/chats/'+chat['id'],role='nurse'))
        content=saved['chat']['history']['messages'][aid].get('content','')
        if '2026-11-26' in content and 'CEDAR-742' in content:break
        time.sleep(.5)
    assert '2026-11-26' in content and 'CEDAR-742' in content,content[:600]
    return {'fresh_chat_inherits_folder_source':True,'recipient':'nurse','files_not_resent_in_chat_request':True,'answer_excerpt':content[-350:]}

def librechat():
    ids=json.loads((PRIVATE/'librechat-artifacts.json').read_text());pid=ids['project_id']
    lc_expect(lc('/api/projects/'+pid+'/files','POST',json={'file_id':ids['retrieval_file']['file_id']}))
    chat=start('Read the project files with file_search. Return the report date from the synthetic source.',
               chatProjectId=pid,ephemeralAgent={'file_search':True})
    reply=wait_answer(chat['conversationId'],'2026-11-26')
    return {'fresh_chat_inherits_project_source':True,'files_not_resent_in_chat_request':True,'answer':message_text(reply)[:350],
            'scope':'owner only; sharing limitation remains'}

if len(sys.argv)==1 or 'openwebui' in sys.argv:run('Open WebUI shared folder source reused by nurse in a fresh chat',openwebui)
if len(sys.argv)==1 or 'librechat' in sys.argv:run('LibreChat project source reused in a fresh chat',librechat)
