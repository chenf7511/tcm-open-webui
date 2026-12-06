"""Exercise public HTTP entry points with synthetic users and records."""

from datetime import datetime, timezone
import json
from pathlib import Path
import time
import uuid

import httpx

from seed import CREDS, PRIVATE, ROOT, STATE

BASE = 'http://127.0.0.1:28081'
SESSIONS = STATE['openwebui']
RESULTS = []
ARTIFACTS = {}
CLIENT = httpx.Client(timeout=195)


def request(path, method='GET', role='admin', **kwargs):
    headers = kwargs.pop('headers', {})
    if role:
        headers['Authorization'] = 'Bearer ' + SESSIONS[role]['token']
    return CLIENT.request(method, BASE + path, headers=headers, **kwargs)


def expect(response, codes=(200,)):
    if response.status_code not in codes:
        raise AssertionError(f'HTTP {response.status_code}: {response.text[:400]}')
    return response.json() if response.content else None


def check(name, function):
    started = time.monotonic()
    try:
        details = function()
        result = {'name': name, 'status': 'pass', 'details': details}
    except Exception as error:
        result = {'name': name, 'status': 'fail', 'details': str(error)[:700]}
    result['seconds'] = round(time.monotonic() - started, 3)
    RESULTS.append(result)
    report = {'platform': 'openwebui', 'generated_at': datetime.now(timezone.utc).isoformat(),
              'baseline': '926f826eaef6179c092a936eede6c7363e425975', 'results': RESULTS}
    (ROOT / 'evidence' / 'openwebui-http.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (PRIVATE / 'openwebui-artifacts.json').write_text(json.dumps(ARTIFACTS, indent=2))
    print(json.dumps(result, ensure_ascii=False), flush=True)


def denied_without_login():
    response = request('/api/v1/chats/', role=None)
    assert response.status_code in (401, 403)
    return {'http_status': response.status_code}


def models():
    data = expect(request('/api/models'))
    names = [item['id'] for item in data['data']]
    assert 'deepseek-v4.1-flash-1017' in names and 'qwen3-vl-plus' in names
    return names


def registration_closed():
    response = request('/api/v1/auths/signup', 'POST', role=None, json={
        'name': 'E2E unsolicited signup', 'email': 'not-invited@hospital-eval.example.com',
        'password': 'E2E!not-a-real-password-2026'})
    assert response.status_code == 403
    return {'http_status': response.status_code}


def permissions():
    data = expect(request('/api/v1/users/default/permissions'))
    data['folders'] = {'allow_sharing': True}
    data['sharing']['folders'] = True
    data['workspace']['knowledge'] = True
    data['features']['memories'] = True
    # Use existing schema fields. The folder sharing field is under sharing.
    expect(request('/api/v1/users/default/permissions', 'POST', json=data))
    for model_id in models():
        registered = request('/api/v1/models/create', 'POST', json={
            'id': model_id, 'name': model_id, 'meta': {'capabilities': {'vision': model_id == 'qwen3-vl-plus'}},
            'params': {}, 'access_grants': [{'principal_type': 'user', 'principal_id': '*', 'permission': 'read'}]})
        if registered.status_code != 200 and 'already' not in registered.text.lower() and 'taken' not in registered.text.lower():
            expect(registered)
    return {'configured_for': 'synthetic staff only'}


def folder():
    data = expect(request('/api/v1/folders/', 'POST', role='doctor', json={
        'name': 'E2E_A001 Synthetic Resident ' + uuid.uuid4().hex[:6], 'data': {
            'system_prompt': 'Use only this synthetic resident\'s materials. Preserve dates and unknowns.'}}))
    ARTIFACTS['folder_id'] = data['id']
    grants = [{'principal_type': 'user', 'principal_id': SESSIONS['nurse']['id'], 'permission': p} for p in ('read', 'write')]
    shared = expect(request(f'/api/v1/folders/{data["id"]}/access/update', 'POST', role='doctor',
                            json={'access_grants': grants, 'share_mode': 'continue'}))
    assert shared['data']['share_mode'] == 'continue'
    return {'folder_id': data['id'], 'mode': 'continue', 'nurse_permission': 'write'}


def shared_read():
    identifier = ARTIFACTS['folder_id']
    data = expect(request(f'/api/v1/folders/{identifier}', role='nurse'))
    assert data['write_access'] is True
    return {'shared_folder': identifier}


def outsiders():
    response = request(f'/api/v1/folders/{ARTIFACTS["folder_id"]}', role='outsider')
    assert response.status_code in (401, 403, 404)
    return {'http_status': response.status_code}


def new_chat(role, folder_id=None):
    payload = {'chat': {'title': 'E2E_A001 Handover', 'models': ['deepseek-v4.1-flash-1017'],
                        'history': {'messages': {}, 'currentId': None}, 'messages': [], 'params': {}}}
    if folder_id:
        payload['folder_id'] = folder_id
    return request('/api/v1/chats/new', 'POST', role=role, json=payload)


def nurse_chat():
    data = expect(new_chat('nurse', ARTIFACTS['folder_id']))
    ARTIFACTS['chat_id'] = data['id']
    return {'chat_id': data['id']}


def outsider_chat():
    response = request(f'/api/v1/chats/{ARTIFACTS["chat_id"]}', role='outsider')
    assert response.status_code in (401, 403, 404)
    return {'http_status': response.status_code}


def doctor_continues():
    identifier = ARTIFACTS['chat_id']
    chat = expect(request(f'/api/v1/chats/{identifier}', role='doctor'))
    message_id = str(uuid.uuid4())
    message = {'id': message_id, 'role': 'user', 'content': 'E2E_A001 handover verification CEDAR-742',
               'parentId': None, 'childrenIds': [], 'timestamp': int(time.time())}
    expect(request('/api/chat/completions', 'POST', role='doctor', json={
        'model': 'eval-tool-model', 'stream': False, 'chat_id': identifier, 'parent_id': None,
        'id': str(uuid.uuid4()), 'user_message': message,
        'messages': [{'role': 'user', 'content': message['content']}]}))
    saved = expect(request(f'/api/v1/chats/{identifier}', role='nurse'))
    assert 'CEDAR-742' in json.dumps(saved)
    return {'read_back_by': 'nurse', 'message_id': message_id}


def readonly():
    identifier = ARTIFACTS['folder_id']
    expect(request(f'/api/v1/folders/{identifier}/access/update', 'POST', role='doctor', json={
        'access_grants': [{'principal_type': 'user', 'principal_id': SESSIONS['nurse']['id'], 'permission': 'read'}],
        'share_mode': 'continue'}))
    response = new_chat('nurse', identifier)
    assert response.status_code in (403, 404)
    expect(request(f'/api/v1/folders/{identifier}/access/update', 'POST', role='doctor', json={
        'access_grants': [{'principal_type': 'user', 'principal_id': SESSIONS['nurse']['id'], 'permission': p} for p in ('read', 'write')],
        'share_mode': 'continue'}))
    return {'new_chat_denied_with_read_grant': response.status_code}


def upload():
    body = b'SYNTHETIC ONLY\nResident E2E_A001\nReport date 2026-11-26\nVerification code CEDAR-742\n'
    data = expect(request('/api/v1/files/?process=true', 'POST', role='doctor',
                          files={'file': ('E2E_A001_report_20261126.txt', body, 'text/plain')}))
    ARTIFACTS['file_id'] = data['id']
    for _ in range(20):
        saved = expect(request(f'/api/v1/files/{data["id"]}', role='doctor'))
        content = saved.get('data', {}).get('content', '')
        if 'CEDAR-742' in content:
            return {'file_id': data['id'], 'source_text_preserved': True}
        time.sleep(1)
    raise AssertionError('Uploaded text did not become readable')


def file_denied():
    response = request(f'/api/v1/files/{ARTIFACTS["file_id"]}/content', role='outsider')
    assert response.status_code in (403, 404)
    return {'http_status': response.status_code}


def answer():
    data = expect(request('/api/chat/completions', 'POST', role='doctor', json={
        'model': 'deepseek-v4.1-flash-1017', 'stream': False,
        'messages': [{'role': 'user', 'content': 'Read the attached synthetic report. Return the report date and verification code only.'}],
        'files': [{'type': 'file', 'id': ARTIFACTS['file_id']}]}))
    text = data['choices'][0]['message']['content']
    assert 'CEDAR-742' in text and '2026' in text
    return {'answer': text[:350]}


def memory():
    data = expect(request('/api/v1/memories/add', 'POST', role='doctor', json={
        'content': 'Synthetic clinician prefers concise handover notes. E2E_MEM_314', 'type': 'user'}))
    ARTIFACTS['memory_id'] = data['id']
    other = expect(request('/api/v1/memories/', role='nurse'))
    assert 'E2E_MEM_314' not in json.dumps(other)
    return {'memory_id': data['id'], 'separate_user_scope': True}


def mcp():
    data = expect(request('/api/v1/configs/tool_servers', 'POST', json={'TOOL_SERVER_CONNECTIONS': [{
        'type': 'mcp', 'url': 'http://host.docker.internal:28100/mcp', 'path': '',
        'auth_type': 'bearer', 'key': CREDS['mcp_key'], 'config': {'enable': True, 'access_grants': [
            {'principal_type': 'user', 'principal_id': SESSIONS[role]['id'], 'permission': 'read'} for role in ('doctor', 'nurse')]},
        'info': {'id': 'synthetic-resident', 'name': 'Synthetic resident fixture', 'description': 'E2E synthetic data only'},
    }]}))
    return {'configured_servers': len(data['TOOL_SERVER_CONNECTIONS'])}


if __name__ == '__main__':
    for name, function in [
        ('Unauthenticated clinical history is protected', denied_without_login),
        ('Text and vision models are available', models),
        ('Public account registration is closed', registration_closed),
        ('Configure staff capabilities', permissions),
        ('Create a shared resident folder', folder), ('Nurse reads the shared folder', shared_read),
        ('Unassigned staff cannot read the folder', outsiders),
        ('Nurse creates a conversation in the shared folder', nurse_chat),
        ('Unassigned staff cannot read the conversation', outsider_chat),
        ('Doctor continues and nurse reads the same conversation', doctor_continues),
        ('Read-only recipient cannot create a conversation', readonly),
        ('Upload text and preserve original content', upload),
        ('Unassigned staff cannot download original file', file_denied),
        ('Answer from an uploaded document with the real model', answer),
        ('Memory is isolated by staff account', memory),
        ('Configure authenticated MCP connection', mcp),
    ]:
        check(name, function)
