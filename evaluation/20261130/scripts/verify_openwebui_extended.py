"""Additional functional probes. Controlled fixtures are explicitly labelled."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import mimetypes
import time
import uuid
from verify_openwebui import request, expect, ROOT, PRIVATE, CREDS

RESULTS = []
IDS = json.loads((PRIVATE / 'openwebui-artifacts.json').read_text())

def run(name, fn):
    started = time.monotonic()
    try:
        data = fn()
        row = {'name': name, 'status': 'pass', 'details': data}
    except Exception as exc:
        row = {'name': name, 'status': 'fail', 'details': str(exc)[:900]}
    row['seconds'] = round(time.monotonic()-started, 3)
    RESULTS.append(row)
    (ROOT/'evidence/openwebui-extended.json').write_text(json.dumps({
        'generated_at': datetime.now(timezone.utc).isoformat(), 'results': RESULTS}, indent=2, ensure_ascii=False))
    (PRIVATE/'openwebui-artifacts.json').write_text(json.dumps(IDS, indent=2))
    print(json.dumps(row, ensure_ascii=False), flush=True)

def documents():
    expect(request('/api/v1/retrieval/config/update', 'POST', json={
        'CONTENT_EXTRACTION_ENGINE': 'tika', 'TIKA_SERVER_URL': 'http://tika:9998', 'TIKA_SERVER_VERSION':'3'}))
    output = {}
    for name in ['resident.pdf', 'resident.docx', 'monitoring.csv']:
        file = ROOT/'fixtures'/name
        data = expect(request('/api/v1/files/?process=true', 'POST', role='doctor',
                              files={'file': (name, file.read_bytes(), mimetypes.guess_type(name)[0])}))
        IDS[name] = data['id']
        for _ in range(25):
            saved = expect(request('/api/v1/files/'+data['id'], role='doctor'))
            if 'CEDAR-742' in saved.get('data', {}).get('content', ''):
                output[name] = 'extracted with verification code'; break
            time.sleep(1)
        else:
            raise AssertionError(name + ' extraction incomplete: ' + json.dumps(saved.get('data'))[:350])
    return output

def vision():
    image = base64.b64encode((ROOT/'fixtures/resident.png').read_bytes()).decode()
    data = expect(request('/api/chat/completions', 'POST', role='doctor', json={
        'model': 'qwen3-vl-plus', 'stream': False, 'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'Read this synthetic image. Return the report date and verification code only.'},
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,'+image}}]}]}))
    text = data['choices'][0]['message']['content']
    assert 'CEDAR-742' in text and '2026-11-26' in text
    return {'real_model': 'qwen3-vl-plus', 'answer': text[:250]}

def native_mcp():
    tools = expect(request('/api/v1/tools/', role='doctor'))
    tool_id = 'server:mcp:synthetic-resident'
    assert tool_id in [x['id'] for x in tools], 'Server not visible to clinician'
    specs = expect(request('/api/v1/tools/id/'+tool_id+'/specs', role='doctor'))
    assert 'get_resident_context' in json.dumps(specs), 'Tools not discovered'
    before = (ROOT/'evidence/model-calls.jsonl').read_text().count('mcp_call')
    response = request('/api/chat/completions', 'POST', role='doctor', json={
        'model': 'eval-tool-model', 'stream': True, 'tool_ids': [tool_id],
        'chat_id': IDS['chat_id'], 'parent_id': None, 'id': str(uuid.uuid4()),
        'user_message': {'id': str(uuid.uuid4()), 'role': 'user', 'content': 'Read E2E_A001 using MCP',
                         'parentId': None, 'childrenIds': [], 'timestamp': int(time.time())},
        'params': {'function_calling': 'native', 'tool_approval_mode': 'full'},
        'messages': [{'role': 'user', 'content': 'Read selected synthetic resident E2E_A001 with the MCP tool.'}]})
    assert response.status_code == 200, response.text[:300]
    after = (ROOT/'evidence/model-calls.jsonl').read_text().count('mcp_call')
    assert after > before, 'No MCP invocation observed; stream=' + response.text[:400]
    return {'native_discovery': True, 'native_tool_invoked': True, 'model': 'controlled fixture, not real-model benchmark'}

def long_history():
    messages = {}; previous = None
    for index in range(200):
        mid = str(uuid.uuid4())
        if previous: messages[previous]['childrenIds'] = [mid]
        messages[mid] = {'id': mid, 'role': 'user' if index%2 == 0 else 'assistant',
                         'content': f'Synthetic follow-up {index:03d}. ' + ('FIRST_CODE CEDAR-742' if index == 0 else 'No clinical content.'),
                         'parentId': previous, 'childrenIds': [], 'timestamp': int(time.time())+index,
                         'model': 'eval-tool-model'}
        previous = mid
    data = expect(request('/api/v1/chats/new', 'POST', role='doctor', json={'chat': {
        'title': 'E2E Long history 200 messages', 'models': ['eval-tool-model'],
        'history': {'messages': messages, 'currentId': previous}, 'params': {}}, 'folder_id': IDS['folder_id']}))
    IDS['long_chat_id'] = data['id']
    saved = expect(request('/api/v1/chats/'+data['id'], role='nurse'))
    assert len(saved['chat']['history']['messages']) == 200
    return {'messages_persisted': 200, 'shared_read': True, 'model_context_quality': 'not inferred from storage test'}

def concurrent_turns():
    def send(label):
        mid = str(uuid.uuid4())
        response = request('/api/chat/completions', 'POST', role='doctor' if label=='A' else 'nurse', json={
            'model': 'eval-tool-model', 'stream': False, 'chat_id': IDS['chat_id'], 'parent_id': None,
            'id': str(uuid.uuid4()), 'user_message': {'id': mid, 'role':'user','content':'E2E_CONCURRENT_'+label,
                'parentId':None,'childrenIds':[],'timestamp':int(time.time())},
            'messages':[{'role':'user','content':'E2E_CONCURRENT_'+label}]})
        expect(response)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(send, ['A', 'B']))
    saved = expect(request('/api/v1/chats/'+IDS['chat_id'], role='doctor'))
    body = json.dumps(saved)
    assert 'E2E_CONCURRENT_A' in body and 'E2E_CONCURRENT_B' in body, 'One concurrent turn missing'
    return {'both_turns_retained': True, 'branch_semantics': 'chat branches still require workflow review'}

def controlled_failure():
    response = request('/api/chat/completions', 'POST', role='doctor', json={
        'model': 'eval-failure-model', 'stream': False,'messages':[{'role':'user','content':'E2E injected 429'}]})
    assert response.status_code >= 400 or '429' in response.text or 'rate limit' in response.text.lower()
    return {'http_status': response.status_code, 'controlled_error_propagated': True}

def revoke():
    expect(request('/api/v1/folders/'+IDS['folder_id']+'/access/update', 'POST', role='doctor',
                   json={'access_grants': [], 'share_mode':'continue'}))
    response = request('/api/v1/chats/'+IDS['chat_id'], role='nurse')
    # The nurse owns this particular chat; ownership survives revocation. Check doctor-owned long chat instead.
    denied = request('/api/v1/chats/'+IDS['long_chat_id'], role='nurse')
    assert denied.status_code in (401,403,404)
    from seed import STATE
    expect(request('/api/v1/folders/'+IDS['folder_id']+'/access/update', 'POST', role='doctor',json={
        'access_grants':[{'principal_type':'user','principal_id':STATE['openwebui']['nurse']['id'],'permission':p} for p in ('read','write')],
        'share_mode':'continue'}))
    return {'doctor_owned_chat_revoked': denied.status_code,
            'recipient_created_chat_after_revocation': response.status_code,
            'limitation': 'Revoking a folder does not revoke chats owned by its previous participant'}

for name, fn in [('PDF DOCX CSV extraction', documents), ('Real model image reading', vision),
                 ('Native authenticated MCP tool call (controlled model)', native_mcp),
                 ('Persist and reopen 200-message history', long_history),
                 ('Two concurrent staff turns (controlled model)', concurrent_turns),
                 ('Controlled provider failure', controlled_failure), ('Permission revocation semantics', revoke)]:
    run(name, fn)
