"""End-to-end checks for the isolated hospital prototype. Uses only synthetic records."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
from care_test_support import synthetic_client


def verify(base_url, accounts, model):
    with synthetic_client(base_url, timeout=80) as client:
        tokens = {}
        ids = {}
        for role in ('doctor', 'nurse', 'expert', 'outsider'):
            response = client.post('/api/v1/auths/signin', json={
                'email': f'{role}@workspace-qa.example.invalid', 'password': accounts[role],
            }).raise_for_status().json()
            tokens[role] = {'Authorization': 'Bearer ' + response['token']}
            ids[role] = response['id']

        def call(role, method, path, **kwargs):
            return client.request(method, path, headers=tokens[role], **kwargs)

        ward = '/api/v1/hospital/residents'
        run = uuid4().hex[:8]
        payload = {'name': '模拟客户 ' + run, 'number': 'QA-' + run}
        assert httpx.get(base_url + ward).status_code in (401, 403)
        assert call('outsider', 'GET', ward).status_code == 404
        assert call('doctor', 'GET', '/api/config').raise_for_status().json()['features']['enable_hospital_workspace']
        assert not call('outsider', 'GET', '/api/config').raise_for_status().json()['features']['enable_hospital_workspace']
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda role: call(role, 'POST', ward, json=payload).raise_for_status().json(),
                                    ('doctor', 'nurse')))
        assert sorted(item['created'] for item in results) == [False, True], results
        resident = results[0]['resident']
        assert resident == results[1]['resident']
        again = call('expert', 'POST', ward, json={**payload, 'number': ' ' + payload['number'].lower()})
        assert again.raise_for_status().json() == {'created': False, 'resident': resident}
        same_name = call('nurse', 'POST', ward, json={**payload, 'number': 'OTHER-' + run}).raise_for_status().json()
        assert not same_name['created'] and same_name['match_reason'] == 'same_name'
        assert len(same_name['candidates']) == 1
        assert {key: same_name['candidates'][0][key] for key in resident} == resident
        other = call('nurse', 'POST', ward, json={**payload, 'number': 'OTHER-' + run, 'confirm_distinct': True})
        assert other.raise_for_status().json()['resident']['id'] != resident['id']
        found = call('nurse', 'GET', ward, params={'q': payload['number'].lower()}).raise_for_status().json()
        assert found == [resident]

        path = ward + '/' + resident['id']
        assert call('outsider', 'GET', path).status_code == 404
        chat = '/api/v1/chats/' + resident['chat_id']
        assert call('outsider', 'GET', chat).status_code in (401, 403, 404)
        native = call('doctor', 'GET', chat).raise_for_status().json()
        assert native['write_access'] is True
        assert call('nurse', 'GET', chat).raise_for_status().json()['write_access'] is True
        assert call('nurse', 'POST', '/api/v1/chats/new', json={
            'chat': {'title': 'Synthetic duplicate'}, 'folder_id': native['folder_id'],
        }).status_code in (403, 404, 409)
        assert call('nurse', 'POST', chat + '/fork', json={}).status_code == 409

        assert call('doctor', 'PUT', path + '/summary', json={
            'summary': '仅供测试。共享资料校验码为 MAPLE-572。', 'revision': 1,
        }).raise_for_status().json()['revision'] == 2
        assert call('nurse', 'PUT', path + '/summary', json={'summary': 'stale', 'revision': 1}).status_code == 409
        note = '仅供测试。协作反馈校验码为 SPRUCE-837。\n原文第二行。'
        posted = call('expert', 'POST', path + '/feedback', json={'body': note}).raise_for_status().json()
        assert posted['body'] == note and posted['author'] == '合成专家'
        assert call('nurse', 'GET', path).raise_for_status().json()['feedback'][0] == posted

        file_body = b'Synthetic report for shared attachment verification.'
        uploaded = call(
            'doctor', 'POST', '/api/v1/files/', params={'process': False},
            files={'file': ('synthetic-report.txt', file_body, 'text/plain')},
        ).raise_for_status().json()
        file_id = uploaded['id']
        parent = None
        for role, prompt in [('doctor', '仅作合成验证。请只回答共享资料校验码。'),
                             ('nurse', '请只回答协作反馈校验码。')]:
            user_id, assistant_id = str(uuid4()), str(uuid4())
            response = call(role, 'POST', '/api/chat/completions', json={
                'model': model, 'stream': False, 'chat_id': resident['chat_id'], 'parent_id': parent, 'id': assistant_id,
                'user_message': {'id': user_id, 'role': 'user', 'content': prompt,
                                 'parentId': parent, 'childrenIds': [assistant_id], 'timestamp': int(time.time()),
                                 'files': [{'type': 'file', 'id': file_id}] if role == 'doctor' else []},
                'messages': [{'role': 'user', 'content': prompt}],
            }).raise_for_status().json()
            text = response['choices'][0]['message'].get('content') or ''
            assert ('MAPLE-572' if role == 'doctor' else 'SPRUCE-837') in text, text
            history = call('expert', 'GET', chat).raise_for_status().json()['chat']['history']['messages']
            assert history[user_id]['user_id'] == ids[role]
            parent = assistant_id

        url = f'/api/v1/files/{file_id}/content'
        assert call('nurse', 'GET', url).raise_for_status().content == file_body
        assert call('outsider', 'GET', url).status_code in (401, 403, 404)
        print('PASS: concurrent dedup and normalization, same-name choice, group isolation, shared chat, '
              'shared attachment access, summary revision, feedback attribution and real-model context reuse')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    parser.add_argument('--model', default='deepseek-v4.1-flash-1017')
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()), args.model)
