"""Compare the unchanged LibreChat baseline through its authenticated APIs."""
from datetime import datetime, timezone
import json
import mimetypes
import time
import uuid
import sys
import httpx
from seed import ROOT, PRIVATE, CREDS, STATE, STATE_FILE

BASE = 'http://127.0.0.1:28082'
CLIENT = httpx.Client(timeout=195, headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36', 'Accept':'application/json'})
SESSIONS = STATE.get('librechat', {})
RESULTS = []
IDS = {}

def request(path, method='GET', role='doctor', **kwargs):
    headers = kwargs.pop('headers', {})
    if role:
        headers['Authorization'] = 'Bearer '+SESSIONS[role]['token']
    response=CLIENT.request(method, BASE+path, headers=headers, **kwargs)
    if role and response.status_code==401 and 'jwt expired' in response.text:
        account=next(a for a in CREDS['accounts'] if a['role']==role)
        login=CLIENT.post(BASE+'/api/auth/login',json={'email':account['email'],'password':account['password']})
        data=expect(login)
        SESSIONS[role]={'token':data['token'],'id':data['user']['id']}
        STATE['librechat']=SESSIONS;STATE_FILE.write_text(json.dumps(STATE,indent=2));STATE_FILE.chmod(0o600)
        headers['Authorization']='Bearer '+data['token']
        response=CLIENT.request(method, BASE+path, headers=headers, **kwargs)
    return response

def expect(response, codes=(200,)):
    if response.status_code not in codes:
        raise AssertionError(f'HTTP {response.status_code}: {response.text[:500]}')
    return response.json() if response.content else None

def seed():
    for account in CREDS['accounts']:
        if account['role'] not in SESSIONS:
            registered = CLIENT.post(BASE+'/api/auth/register', json={
                **{k:account[k] for k in ('name','email','password')}, 'confirm_password':account['password']})
            expect(registered, (200,201))
        response = CLIENT.post(BASE+'/api/auth/login', json={'email':account['email'],'password':account['password']})
        data = expect(response)
        SESSIONS[account['role']] = {'token':data['token'],'id':data['user']['id']}
    STATE['librechat'] = SESSIONS
    STATE_FILE.write_text(json.dumps(STATE, indent=2)); STATE_FILE.chmod(0o600)
    env = PRIVATE/'librechat.env'
    env.write_text(env.read_text().replace('ALLOW_REGISTRATION=true','ALLOW_REGISTRATION=false'))
    print(json.dumps({'platform':'librechat','accounts_seeded':len(SESSIONS),'registration_env_closed':True}))

def run(name, fn):
    started=time.monotonic()
    try:
        row={'name':name,'status':'pass','details':fn()}
    except Exception as error:
        row={'name':name,'status':'fail','details':str(error)[:900]}
    row['seconds']=round(time.monotonic()-started,3); RESULTS.append(row)
    (ROOT/'evidence/librechat-http.json').write_text(json.dumps({
        'baseline':'4700c44eb77c142b4f9f8b87476924f22890eb39',
        'generated_at':datetime.now(timezone.utc).isoformat(),'results':RESULTS}, indent=2,ensure_ascii=False))
    (PRIVATE/'librechat-artifacts.json').write_text(json.dumps(IDS,indent=2))
    print(json.dumps(row,ensure_ascii=False),flush=True)

def denied():
    response=request('/api/projects',role=None)
    assert response.status_code in (401,403)
    return {'http_status':response.status_code}

def registration():
    response=request('/api/auth/register','POST',role=None,json={
        'name':'Not invited','email':'not-invited@hospital-eval.example.com','password':'E2E!123456789','confirm_password':'E2E!123456789'})
    assert response.status_code == 403
    return {'http_status':response.status_code}

def models():
    data=expect(request('/api/models'))
    assert 'deepseek-v4.1-flash-1017' in json.dumps(data) and 'qwen3-vl-plus' in json.dumps(data)
    return {'real_text_and_vision_listed':True}

def project():
    data=expect(request('/api/projects','POST',json={'name':'E2E_A001 Synthetic Resident','instructions':
        'Synthetic resident only. Verification code CEDAR-742. Preserve sources and dates.'}), (201,))
    IDS['project_id']=data.get('_id') or data.get('id')
    IDS['project_revision']=data.get('contextRevision',0)
    assert IDS['project_id'], data
    return {'project_id':IDS['project_id'],'context_revision':IDS['project_revision']}

def project_isolation():
    statuses={role:request('/api/projects/'+IDS['project_id'],role=role).status_code for role in ('nurse','outsider')}
    assert all(code == 404 for code in statuses.values())
    return {'http_statuses':statuses,'workflow_gap':'Project is owner scoped. No project sharing route exists in this baseline.'}

def conflict():
    path='/api/projects/'+IDS['project_id']
    current=expect(request(path)); revision=current['contextRevision']
    expect(request(path,'PATCH',json={'contextRevision':revision,'instructions':'Updated synthetic project. CEDAR-742'}))
    stale=request(path,'PATCH',json={'contextRevision':revision,'instructions':'Stale write should be rejected.'})
    assert stale.status_code==409
    return {'stale_revision_http_status':409}

def messages(cid):
    response=request('/api/messages/'+cid)
    if response.status_code==404:return []  # ACK precedes asynchronous first-message persistence.
    data=expect(response)
    return data if isinstance(data,list) else data.get('messages',data.get('data',[]))

def message_text(message):
    return message.get('text') or ''.join(p.get('text','') for p in message.get('content',[]) if p.get('type')=='text')

def start(text, model='deepseek-v4.1-flash-1017', cid=None, parent=None, **extra):
    payload={'endpoint':'Hospital-Eval','endpointType':'custom','model':model,'text':text,
        'conversationId':cid, 'parentMessageId':parent or '00000000-0000-0000-0000-000000000000',
        'messageId':str(uuid.uuid4()),'isCreatedByUser':True, 'generationProtocolVersion':2, **extra}
    response=request('/api/agents/chat/Hospital-Eval','POST',json=payload)
    data=expect(response,(200,201,202))
    if 'conversationId' not in data:
        raise AssertionError('Generation did not return a conversation: '+json.dumps(data)[:450])
    return data

def wait_answer(cid, contains=None, timeout=65):
    started=time.monotonic(); rows=[]
    while time.monotonic()-started < timeout:
        rows=messages(cid)
        replies=[m for m in rows if m.get('isCreatedByUser') is False]
        for reply in replies[-1:]:
            if reply.get('unfinished'):continue
            if contains is not None and contains in message_text(reply): return reply
            if contains is None and message_text(reply): return reply
        time.sleep(.8)
    raise AssertionError('No expected saved answer: '+json.dumps(rows)[-650:])

def conversation():
    data=start('Synthetic test only. Resident E2E_A001 report date 2026-11-26, verification code CEDAR-742. Reply with date and code only.')
    IDS['chat_id']=data['conversationId']
    reply=wait_answer(data['conversationId'],'CEDAR-742')
    IDS['assistant_id']=reply['messageId']
    return {'chat_id':data['conversationId'],'answer':message_text(reply)[:250], 'resumable_start_ack':True}

def followup():
    data=start('What was the verification code? Reply only with the code.',cid=IDS['chat_id'],parent=IDS['assistant_id'])
    old_count=len(messages(IDS['chat_id']))
    time.sleep(2)
    reply=wait_answer(data['conversationId'],'CEDAR-742')
    rows=messages(IDS['chat_id'])
    assert len(rows)>=4
    return {'saved_messages':len(rows),'answer':message_text(reply)[:180]}

def outsider_chat():
    codes={r:request('/api/messages/'+IDS['chat_id'],role=r).status_code for r in ('nurse','outsider')}
    assert all(c in (401,403,404) for c in codes.values())
    return {'status_by_role':codes,'shared_editing':'not provided by personal conversation API'}

def documents():
    output={}
    for name in ['resident.txt','resident.pdf','resident.docx','monitoring.csv']:
        file=ROOT/'fixtures'/name
        data=expect(request('/api/files','POST', data={'endpoint':'Hospital-Eval','endpointType':'custom',
            'file_id':str(uuid.uuid4()),'tool_resource':'context','message_file':'true'},
            files={'file':(name,file.read_bytes(),{
                '.txt':'text/plain','.pdf':'application/pdf','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                '.csv':'text/csv'}[file.suffix])}), (200,201))
        # Upload responses differ for context and document attachments; retain exact IDs in private state.
        record=data.get('file',data)
        IDS[name]=record
        code=record.get('file_id') or record.get('id')
        assert code, json.dumps(data)[:300]
        preview=expect(request('/api/files/'+code+'/preview'))
        assert 'CEDAR-742' in json.dumps(preview), name+' text unavailable: '+json.dumps(preview)[:350]
        output[name]={'extracted':True,'file_id':code}
    return output

def file_security():
    code=IDS['resident.pdf']['file_id']
    response=request('/api/files/'+code+'/preview',role='outsider')
    assert response.status_code in (401,403,404)
    return {'http_status':response.status_code}

def memory():
    expect(request('/api/memories','POST',json={'key':'evaluation_preferences','value':'Clinician preference E2E_MEM_314. Synthetic only.'}),(200,201,409))
    own=expect(request('/api/memories')); other=expect(request('/api/memories',role='nurse'))
    assert 'E2E_MEM_314' in json.dumps(own) and 'E2E_MEM_314' not in json.dumps(other)
    return {'separate_user_scope':True}

def mcp():
    data=expect(request('/api/mcp/tools'))
    assert 'get_resident_context' in json.dumps(data)
    IDS['mcp_tools']=data
    return {'native_discovery':True,'authenticated_fixture':True}

if __name__=='__main__':
    if 'seed' in sys.argv: seed()
    else:
        for name,fn in [('Unauthenticated history is protected',denied),('Public registration is closed',registration),
            ('Text and vision models available',models),('Create resident project',project),
            ('Personal project isolation and staff sharing boundary',project_isolation),('Project stale revision rejected',conflict),
            ('Real model conversation persisted',conversation),('Follow-up reuses same conversation',followup),
            ('Unassigned staff cannot read personal conversation',outsider_chat),('TXT PDF DOCX CSV extraction',documents),
            ('Unassigned staff cannot read source file',file_security),('Memory isolated by account',memory),
            ('Authenticated MCP tool discovery',mcp)]: run(name,fn)
