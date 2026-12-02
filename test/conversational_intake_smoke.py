"""Synthetic QA for conversational intake and explicitly reviewed narrative records."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from care_test_support import synthetic_client


def verify(base_url, accounts):
    with synthetic_client(base_url, timeout=150) as client:
        headers = {}
        for role in ('doctor', 'nurse', 'expert', 'outsider'):
            response = client.post('/api/v1/auths/signin', json={
                'email': role + '@workspace-qa.example.invalid', 'password': accounts[role],
            }).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + response['token']}

        def call(role, method, path, body=None):
            return client.request(method, path, headers=headers[role], json=body)

        token = uuid4().hex[:8]
        record = call('doctor', 'POST', '/api/v1/hospital/residents', {
            'name': '对话采集测试 ' + token, 'number': 'INTAKE-' + token,
        }).raise_for_status().json()['resident']
        path = '/api/v1/hospital/care/' + record['id']
        chat_path = '/api/v1/chats/' + record['chat_id']
        assert call('outsider', 'POST', path + '/start').status_code == 404
        with ThreadPoolExecutor(2) as pool:
            starts = list(pool.map(lambda role: call(role, 'POST', path + '/start').raise_for_status().json(),
                                   ('doctor', 'nurse')))
        assert sorted(result['started'] for result in starts) == [False, True]
        chat = call('nurse', 'GET', chat_path).raise_for_status().json()['chat']
        messages = list(chat['history']['messages'].values())
        assert len(messages) == 1 and messages[0]['role'] == 'assistant'
        assert '信息收集卡片' in messages[0]['content']
        initial = call('doctor', 'GET', path).raise_for_status().json()
        assert not initial['has_context'] and not initial['has_unrecorded_conversation']

        def reply(role, body):
            chat = call(role, 'GET', chat_path).raise_for_status().json()['chat']
            parent = chat['history']['currentId']
            message_id, response_id = str(uuid4()), str(uuid4())
            call(role, 'POST', '/api/chat/completions', {
                'model': 'deepseek-v4.1-flash-1017', 'stream': False,
                'chat_id': record['chat_id'], 'id': response_id, 'parent_id': parent,
                'user_message': {'id': message_id, 'role': 'user', 'content': body,
                                 'parentId': parent, 'childrenIds': [response_id], 'timestamp': int(time.time())},
                'messages': [{'role': 'user', 'content': body}],
            }).raise_for_status()
            return message_id

        original = '合成测试：希望改善作息，持续两周。是否过敏不清楚，用药稍后补充。标记 NOTE-CEDAR-219。请只简短确认收到。'
        original_id = reply('doctor', original)
        assert call('nurse', 'GET', path).raise_for_status().json()['has_unrecorded_conversation']

        def prepare():
            with ThreadPoolExecutor(2) as pool:
                drafts = list(pool.map(lambda role: call(role, 'POST', path + '/documents', {
                    'kind': 'intake',
                }).raise_for_status().json(), ('doctor', 'nurse')))
            assert drafts[0]['id'] == drafts[1]['id']
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                state = call('doctor', 'GET', path).raise_for_status().json()
                document = next(item for item in state['documents'] if item['id'] == drafts[0]['id'])
                if document['status'] != 'generating':
                    assert document['status'] == 'ready', document
                    return document
                time.sleep(2)
            raise AssertionError('Record generation timed out')

        draft = prepare()
        assert not draft['adopted_at'] and draft['body'].strip()
        assert draft['source_replies'][0]['content'] == original
        assert draft['source_replies'][0]['id'] == original_id
        assert draft['source_replies'][0]['author'] == '合成医生'
        assert all(item['content'] != messages[0]['content'] for item in draft['source_replies'])
        assert call('outsider', 'POST', path + '/documents/' + draft['id'] + '/record', {
            'body': draft['body'], 'reviewed': True,
        }).status_code == 404
        assert call('doctor', 'POST', path + '/documents/' + draft['id'] + '/record', {
            'body': draft['body'], 'reviewed': False,
        }).status_code == 422

        correction = '合成测试更正：持续时间是一周，之前两周记错了。过敏仍不清楚。请只简短确认收到。'
        correction_id = reply('nurse', correction)
        assert call('doctor', 'POST', path + '/documents/' + draft['id'] + '/record', {
            'body': draft['body'], 'reviewed': True,
        }).status_code == 409
        current = prepare()
        assert current['id'] != draft['id']
        assert current['source_replies'][-1]['id'] == correction_id
        assert current['source_replies'][-1]['author'] == '合成护士'
        edited = current['body'] + '\n\n医护核对补充：持续一周，过敏信息仍待核实。'
        payload = {'body': edited, 'reviewed': True}
        with ThreadPoolExecutor(2) as pool:
            saves = list(pool.map(lambda role: call(role, 'POST', path + '/documents/' + current['id'] + '/record', payload),
                                  ('doctor', 'nurse')))
        assert all(result.status_code in (200, 409) for result in saves)
        assert any(result.status_code == 200 for result in saves)
        retry = call('doctor', 'POST', path + '/documents/' + current['id'] + '/record', payload).raise_for_status().json()
        assert retry['already_recorded']
        final = call('expert', 'GET', path).raise_for_status().json()
        saved = next(item for item in final['documents'] if item['id'] == current['id'])
        assert saved['adopted_body'] == edited and saved['body'] == current['body']
        assert saved['adopted_by'] in ('合成医生', '合成护士')
        assert not final['has_unrecorded_conversation']
        assert final['intake'] == {} and final['revision'] == 2
        detail = call('doctor', 'GET', '/api/v1/hospital/residents/' + record['id']).raise_for_status().json()
        assert detail['summary'] == ''
        assert call('nurse', 'POST', path + '/start').raise_for_status().json()['started'] is False
        print('PASS: one shared introduction, conversational intake, exact attributed sources, plain-text draft, '
              'stale-source protection, explicit review, idempotent record, unchanged verified facts; record=' + record['id'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()))
