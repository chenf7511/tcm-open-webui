"""Opt-in real-provider smoke; only newly created synthetic records, always recycled."""
import argparse
import json
from pathlib import Path
import time
from uuid import uuid4

from care_test_support import synthetic_client


def verify(origin, accounts, evidence=None, sessions=None):
    created_id = None
    with synthetic_client(origin, timeout=210) as client:
        headers = {}
        for role in ('doctor', 'nurse', 'admin', 'outsider'):
            auth = client.post('/api/v1/auths/signin', json={
                'email': role + '@workspace-qa.example.invalid', 'password': accounts[role],
            }).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + auth['token']}
        marker = 'TRACE-' + uuid4().hex[:12].upper()
        created = client.post('/api/v1/hospital/residents', headers=headers['doctor'], json={
            'name': '链路合成验证 ' + marker[-6:], 'number': marker,
        }).raise_for_status().json()
        assert created['created']
        resident = created['resident']; created_id = resident['id']
        care = '/api/v1/hospital/care/' + created_id
        diag = care + '/diagnostics'
        for role in ('doctor', 'nurse', 'outsider'):
            assert client.get(diag, headers=headers[role]).status_code == 401
        assert client.get(diag).status_code == 401
        assert client.get(diag, headers=headers['admin']).status_code == 200
        upload = client.post('/api/v1/files/', headers=headers['doctor'], params={'process': True, 'process_in_background': False},
                             files={'file': ('synthetic-evidence.txt',
                                    ('仅为合成测试，不是真实档案。附件标记 ' + marker + '-FILE。').encode(), 'text/plain')}).raise_for_status().json()
        file_id = upload['id']
        parent = None
        prompts = [
            '仅为合成软件验证，不代表真实健康情况。本次健康关注是规律作息，校验标记 ' + marker + '。请简短回应，不增加健康猜测。',
            '请实际调用 list_knowledge_bases 查看可用知识库，并如实说明是否为空；不要编造命中。',
            '先给一个简短的作息康养建议，并保留第一轮校验标记；不要再补问，暂时没有更多资料。',
        ]
        for index, prompt in enumerate(prompts):
            role = 'doctor' if index != 1 else 'nurse'
            user_id, assistant_id = str(uuid4()), str(uuid4())
            files = [{'type': 'file', 'id': file_id, 'name': 'synthetic-evidence.txt'}] if index == 0 else []
            result = client.post('/api/chat/completions', headers=headers[role], json={
                'model': 'deepseek-v4.1-flash-1017', 'stream': True,
                **({'session_id': sessions[role]} if sessions else {}),
                'chat_id': resident['chat_id'], 'parent_id': parent, 'id': assistant_id,
                'user_message': {'id': user_id, 'role': 'user', 'content': prompt, 'parentId': parent,
                                 'childrenIds': [assistant_id], 'timestamp': int(time.time()), 'files': files},
                'messages': [{'role': 'user', 'content': prompt}], 'files': files,
                'params': {'max_tokens': 1200},
            }).raise_for_status()
            if 'text/event-stream' not in result.headers['content-type']:
                data = result.json()
                # Saved-chat SSE is consumed into the event/DB path and returns JSON null here.
                if data is not None:
                    assert data.get('choices') or data.get('output') or data.get('status'), 'No model response'
            deadline = time.monotonic() + 210
            while True:
                history = client.get('/api/v1/chats/' + resident['chat_id'], headers=headers['doctor']).raise_for_status().json()['chat']['history']['messages']
                active = client.get('/api/tasks/chat/' + resident['chat_id'], headers=headers[role]).raise_for_status().json()['task_ids']
                if not active and history.get(assistant_id, {}).get('done') is not False:
                    break
                assert time.monotonic() < deadline, 'Model task did not finish'
                time.sleep(1)
            saved = history[assistant_id]
            assert saved.get('done') is not False and not saved.get('error'), 'Saved model reply failed'
            assert saved.get('content') or saved.get('output'), 'Saved model reply empty'
            parent = assistant_id
        events = client.get(diag, headers=headers['admin']).raise_for_status().json()['records']
        all_providers = [event for event in events if event['stage'] == 'provider']
        # Search-query rewriting is an auxiliary call with its own task prompt.
        providers = [event for event in all_providers if event.get('task') == 'conversation'
                     or str(event.get('task', '')).startswith('customer_care_')]
        if evidence:
            evidence.parent.mkdir(parents=True, exist_ok=True)
            captured = []
            for event in events:
                item = {'record': event}
                for part in ('request', 'body'):
                    if event.get(part):
                        item[part] = client.get(diag + '/' + event['id'] + '/' + part, headers=headers['admin']).raise_for_status().text
                captured.append(item)
            evidence.write_text(json.dumps(captured, ensure_ascii=False), encoding='utf-8')
        assert len(providers) >= 3, 'Missing provider-boundary evidence'
        assert all(event['master_prompt']['present'] for event in providers), [
            {'task': event.get('task'), 'master': event.get('master_prompt'), 'method': event.get('methodology_sections'),
             'roles': event.get('roles')} for event in providers if not event['master_prompt']['present']]
        assert all(all(part['present'] for part in event['methodology_sections']) for event in providers)
        assert all(event['reasoning_framework_present'] for event in providers)
        assert all(event['capture_complete'] for event in all_providers), [(e['state'], e.get('capture_reason')) for e in all_providers]
        assert any(event.get('upstream_done_seen') is True for event in providers), 'Missing real streamed response evidence'
        latest = next(event for event in providers if event['context_inventory'].get('conversation_policy', {}).get('user_turns') == 3)
        assert latest['context_inventory']['conversation_policy']['mode'] in ('plan_first', 'semantic_consultation')
        request_body = client.get(diag + '/' + latest['id'] + '/request', headers=headers['admin']).raise_for_status()
        payload = request_body.json()
        assert marker in json.dumps(payload, ensure_ascii=False), 'First-turn context lost'
        assert len([message for message in payload['messages'] if message.get('role') == 'user']) >= 3
        assert 'no-store' in request_body.headers.get('cache-control', '')
        for role in ('doctor', 'outsider'):
            assert client.get(diag + '/' + latest['id'] + '/request', headers=headers[role]).status_code == 401
        other_id = str(uuid4())
        assert client.get('/api/v1/hospital/care/' + other_id + '/diagnostics/' + latest['id'] + '/request',
                          headers=headers['admin']).status_code == 404
        parsed = [event for event in events if event['stage'] == 'file.extracted' and event.get('file_id') == file_id]
        assert parsed, 'Missing extraction evidence for attached file'
        original = client.get(diag + '/' + parsed[0]['id'] + '/body', headers=headers['admin']).raise_for_status().text
        assert marker + '-FILE' in original
        assert client.get('/static/care_diagnostics/events/' + latest['id'] + '.json').status_code == 404
        tools = [event for event in events if event['stage'] == 'tool.result']
        if sessions:
            assert any(event.get('tool_name') == 'list_knowledge_bases' for event in tools), 'Requested tool was not executed'
        models = client.get('/api/models', headers=headers['doctor']).raise_for_status().json()['data']
        assert next(item for item in models if item['id'] == 'deepseek-v4.1-flash-1017')['name'] == '岐元·中医辅助'
        avatar = client.get('/api/v1/models/model/profile/image', params={'id': 'deepseek-v4.1-flash-1017'},
                            headers=headers['doctor']).raise_for_status()
        assert avatar.headers['content-type'].startswith('image/png')
        print('PASS: three real model turns; shared doctor/nurse history; master/methodology actual presence; '
              'file extraction; tool results=' + str(len(tools)) + '; streaming completion; plan-first policy; private diagnostics/brand alias')
    with synthetic_client(origin, timeout=30) as client:
        assert client.get('/api/v1/hospital/care/' + created_id + '/diagnostics', headers=headers['admin']).status_code == 404
    return {'resident_id': created_id, 'file_id': file_id}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='https://care.ican.vip')
    parser.add_argument('--accounts', type=Path, required=True)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--sessions', type=Path)
    args = parser.parse_args()
    identifiers = verify(args.url, json.loads(args.accounts.read_text(encoding='utf-8')), args.evidence,
                         json.loads(args.sessions.read_text()) if args.sessions else None)
    print('Synthetic records cleaned: ' + json.dumps(identifiers))
