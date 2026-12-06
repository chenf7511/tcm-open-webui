"""Isolated, synthetic end-to-end coverage of the durable care lifecycle."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from care_test_support import synthetic_client


def verify(base_url, accounts):
    with synthetic_client(base_url, timeout=100) as client:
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
            'name': '管家测试 ' + token, 'number': 'CARE-' + token,
        }).raise_for_status().json()['resident']
        path = '/api/v1/hospital/care/' + record['id']
        assert call('outsider', 'GET', path).status_code == 404
        assert call('outsider', 'GET', '/api/v1/hospital/care/tasks').status_code == 404
        initial = call('nurse', 'GET', path).raise_for_status().json()
        assert initial['revision'] == 1 and not initial['has_context']
        assert initial['catalogue']['version'].startswith('consultation-atomic-intake-')
        answers = {
            'patient.goal.primary': {'value': '合成测试，希望规律作息。参考标记 INTAKE-PINE-674。'},
            'history.past_conditions': {'value': '', 'state': 'unknown'},
            'allergies.presence': {'value': '', 'state': 'deferred'},
        }
        assert call('doctor', 'PUT', path + '/intake', {
            'revision': 1, 'answers': answers,
        }).raise_for_status().json()['revision'] == 2
        assert call('nurse', 'PUT', path + '/intake', {
            'revision': 1, 'answers': {'patient.goal.primary': {'value': 'stale'}},
        }).status_code == 409
        intake = call('expert', 'GET', path).raise_for_status().json()['intake']
        assert intake['history.past_conditions']['state'] == 'unknown'
        assert intake['patient.goal.primary']['value'] == answers['patient.goal.primary']['value']
        assert intake['patient.goal.primary']['confirmed'] is False

        def prepare(kind):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda role: call(role, 'POST', path + '/documents', {
                    'kind': kind,
                }).raise_for_status().json(), ('doctor', 'nurse')))
            assert results[0]['id'] == results[1]['id']
            document_id = results[0]['id']
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                state = call('doctor', 'GET', path).raise_for_status().json()
                document = next(item for item in state['documents'] if item['id'] == document_id)
                if document['status'] != 'generating':
                    assert document['status'] == 'ready', document
                    assert document['body'].strip()
                    return document
                time.sleep(2)
            raise AssertionError('Generation did not finish')

        guidance = prepare('guidance')
        assert guidance['methodology_version'] == 'li-clinical-methodology-20261010-v1'
        document = prepare('wellness')
        adopted_body = document['body'] + '\n\n仅供测试的方案标记 PLAN-BIRCH-926。'
        adoption = {
            'body': adopted_body, 'reviewed': True,
            'followup_at': (datetime.now(timezone.utc) + timedelta(seconds=3)).isoformat(),
            'question': '合成测试，到约定时间请记录实际执行和变化。',
        }
        assert call('expert', 'POST', path + '/documents/' + document['id'] + '/adopt', adoption).is_success
        # A retry must retain the original plan and its one follow-up.
        assert call('doctor', 'POST', path + '/documents/' + document['id'] + '/adopt', adoption).raise_for_status().json()['already_adopted']
        state = call('nurse', 'GET', path).raise_for_status().json()
        assert state['active_plan']['body'] == document['body']
        assert state['active_plan']['adopted_body'] == adopted_body
        assert len(state['tasks']) == 1
        task = state['tasks'][0]
        assert any(item['id'] == task['id'] for item in call('nurse', 'GET', '/api/v1/hospital/care/tasks').raise_for_status().json())

        # Keep the browser closed. The server scheduler must still publish one assistant-authored reminder.
        deadline = time.monotonic() + 60
        reminders = []
        while time.monotonic() < deadline:
            chat = call('doctor', 'GET', '/api/v1/chats/' + record['chat_id']).raise_for_status().json()
            reminders = [item for item in chat['chat'].get('history', {}).get('messages', {}).values()
                         if item.get('content') == '到了约定的跟进时间。\n\n' + task['question']]
            if reminders:
                break
            time.sleep(2)
        assert len(reminders) == 1 and reminders[0]['role'] == 'assistant', reminders

        def send_reply(body):
            chat = call('doctor', 'GET', '/api/v1/chats/' + record['chat_id']).raise_for_status().json()
            parent = chat['chat']['history']['currentId']
            message_id, reply_id = str(uuid4()), str(uuid4())
            call('doctor', 'POST', '/api/chat/completions', {
                'model': 'deepseek-v4.1-flash-1017', 'stream': False,
                'chat_id': record['chat_id'], 'id': reply_id, 'parent_id': parent,
                'user_message': {'id': message_id, 'role': 'user', 'content': body,
                                 'parentId': parent, 'childrenIds': [reply_id], 'timestamp': int(time.time())},
                'messages': [{'role': 'user', 'content': body}],
            }).raise_for_status()
            return message_id

        unrelated = '仅供合成测试。这句话请保留在聊天里，稍后再记录反馈。请简短确认收到。'
        send_reply(unrelated)
        proposal = call('nurse', 'GET', path).raise_for_status().json()['followup_candidates'][0]
        assert proposal['body'] == unrelated
        assert call('outsider', 'POST', path + '/candidates/' + proposal['id'] + '/dismiss').status_code == 404
        call('nurse', 'POST', path + '/candidates/' + proposal['id'] + '/dismiss').raise_for_status()
        assert call('doctor', 'GET', path).raise_for_status().json()['followup_candidates'] == []

        reply = '仅供合成测试。昨天执行了一次散步安排，今天还没做，精力变化尚不清楚。请简短确认收到。'
        message_id = send_reply(reply)
        with ThreadPoolExecutor(2) as pool:
            snapshots = list(pool.map(lambda role: call(role, 'GET', path).raise_for_status().json(),
                                      ('doctor', 'nurse')))
        proposal = snapshots[0]['followup_candidates'][0]
        assert proposal == snapshots[1]['followup_candidates'][0]
        assert proposal['body'] == reply and unrelated not in proposal['body']
        assert proposal['messages'][0]['id'] == message_id
        assert proposal['messages'][0]['author'] == '合成医生'
        assert snapshots[0]['tasks'][0]['status'] == 'pending'
        assert snapshots[0]['intake'] == intake
        answer = {'action': 'respond', 'revision': task['revision'],
                  'response': reply, 'candidate_id': proposal['id']}
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda role: call(role, 'POST', path + '/tasks/' + task['id'], answer),
                                      ('doctor', 'nurse')))
        assert sorted(result.status_code for result in responses) == [200, 409]
        final = call('expert', 'GET', path).raise_for_status().json()
        assert final['tasks'][0]['response']['body'] == answer['response']
        assert final['tasks'][0]['response']['source'] == 'conversation_confirmed'
        assert final['tasks'][0]['response']['source_messages'][0]['content'] == reply
        assert final['followup_candidates'] == []
        assert final['intake'] == intake
        assert not any(item['id'] == task['id'] for item in call('doctor', 'GET', '/api/v1/hospital/care/tasks').raise_for_status().json())
        print('PASS: partial intake, source reuse, concurrent generation dedup, full draft preservation, '
              'adoption retry, offline scheduler, conversation capture, dismissal, source attribution, '
              'concurrent discovery and response protection')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()))
