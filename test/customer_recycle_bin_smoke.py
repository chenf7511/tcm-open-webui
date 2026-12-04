"""Synthetic, isolated-runtime verification of recoverable customer deletion."""

import argparse
import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from care_test_support import synthetic_client


async def seed_paused_task(resident_id, actor):
    from open_webui.internal.db import get_async_db
    from open_webui.models.customer_care import CareDocument, CareState, CareTask
    from open_webui.models.hospital import Resident, WORKSPACE_GROUP

    async with get_async_db() as db:
        row = await db.get(Resident, resident_id)
        assert row and row.deleted_at and row.group_id == WORKSPACE_GROUP
        assert row.name.startswith('回收站测试 ') and row.number.startswith('TRASH-')
        now = int(time.time())
        plan_id, task_id = str(uuid4()), str(uuid4())
        db.add(CareDocument(id=plan_id, resident_id=resident_id, kind='wellness', input_digest=plan_id,
                            source={'synthetic_fixture': True}, status='ready',
                            body='合成测试夹具：仅验证暂停与恢复提醒。', adopted_body='合成测试夹具。',
                            adopted_at=now, adopted_by=actor['name'], author_id=actor['id'],
                            author_name=actor['name'], created_at=now, updated_at=now))
        state = await db.get(CareState, resident_id)
        state.active_plan_id = plan_id
        db.add(CareTask(id=task_id, resident_id=resident_id, plan_id=plan_id,
                        question='合成回收站提醒测试', due_at=now - 5, status='pending', revision=1,
                        author_id=actor['id'], author_name=actor['name'], created_at=now, updated_at=now))
        await db.commit()
    return task_id


async def audit_actions(resident_id):
    from sqlalchemy import select
    from open_webui.internal.db import get_async_db
    from open_webui.models.hospital import ResidentEvent

    async with get_async_db() as db:
        rows = (await db.scalars(select(ResidentEvent).where(ResidentEvent.resident_id == resident_id))).all()
        return sorted(row.action for row in rows)


def verify_general_chat(client, headers):
    message_id = str(uuid4())
    created = client.post('/api/v1/chats/new', headers=headers, json={'chat': {
        'title': 'Synthetic ordinary chat verification', 'models': [],
        'history': {'currentId': message_id, 'messages': {message_id: {
            'id': message_id, 'role': 'user', 'content': 'Synthetic original', 'parentId': None,
            'childrenIds': [], 'timestamp': int(time.time()),
        }}},
    }}).raise_for_status().json()
    path = '/api/v1/chats/' + created['id']
    try:
        updated = client.post(path + '/messages/' + message_id, headers=headers,
                              json={'content': 'Synthetic ordinary edit'}).raise_for_status().json()
        assert updated['chat']['history']['messages'][message_id]['content'] == 'Synthetic ordinary edit'
    finally:
        client.delete(path, headers=headers).raise_for_status()


def verify_failed_test_cleanup(base_url, headers):
    created_id = None
    try:
        with synthetic_client(base_url, timeout=30) as temporary:
            row = temporary.post('/api/v1/hospital/residents', headers=headers, json={
                'name': '自动回收失败分支测试 ' + uuid4().hex[:8], 'number': 'AUTOCLEAN-' + uuid4().hex[:8],
            }).raise_for_status().json()['resident']
            created_id = row['id']
            temporary.put('/api/v1/hospital/residents/' + created_id + '/summary', headers=headers,
                          json={'revision': row['revision'], 'summary': '合成测试，更新版本后仍需自动回收。'}).raise_for_status()
            raise ValueError('intentional_synthetic_failure')
    except ValueError as error:
        assert str(error) == 'intentional_synthetic_failure'
    assert created_id
    with synthetic_client(base_url, timeout=30) as check:
        assert check.get('/api/v1/hospital/residents/' + created_id, headers=headers).status_code == 404


def verify(base_url, accounts):
    with synthetic_client(base_url, timeout=40) as client:
        headers, actors = {}, {}
        for role in ('doctor', 'nurse', 'outsider'):
            actors[role] = client.post('/api/v1/auths/signin', json={
                'email': role + '@workspace-qa.example.invalid', 'password': accounts[role],
            }).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + actors[role]['token']}

        def call(role, method, path, body=None):
            return client.request(method, path, headers=headers[role], json=body)

        verify_general_chat(client, headers['doctor'])
        verify_failed_test_cleanup(base_url, headers['doctor'])

        token = uuid4().hex[:8]
        row = call('doctor', 'POST', '/api/v1/hospital/residents', {
            'name': '回收站测试 ' + token, 'number': 'TRASH-' + token,
        }).raise_for_status().json()['resident']
        path = '/api/v1/hospital/residents/' + row['id']
        care = '/api/v1/hospital/care/' + row['id']
        chat = '/api/v1/chats/' + row['chat_id']
        call('doctor', 'POST', care + '/start').raise_for_status()
        original_chat = call('doctor', 'GET', chat).raise_for_status().json()['chat']
        call('doctor', 'PUT', care + '/intake', {'revision': 1, 'answers': {
            'chief_complaint.1': {'value': '合成测试，资料保留标记 ARCHIVE-CEDAR。'},
        }}).raise_for_status()
        call('nurse', 'POST', path + '/feedback', {'body': '合成署名反馈保留测试。'}).raise_for_status()
        call('doctor', 'PUT', path + '/summary', {'revision': 1, 'summary': '合成摘要保留测试。'}).raise_for_status()
        current = call('doctor', 'GET', path).raise_for_status().json()
        payload = {'revision': current['revision'], 'number': current['number'], 'reason': '合成测试删除'}
        assert call('outsider', 'DELETE', path, payload).status_code == 404
        assert call('outsider', 'GET', '/api/v1/hospital/residents?deleted=true').status_code == 404
        assert call('doctor', 'DELETE', path, {**payload, 'revision': 1}).status_code == 409
        assert call('doctor', 'DELETE', path, {**payload, 'number': 'WRONG'}).status_code == 422
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda role: call(role, 'DELETE', path, payload), ('doctor', 'nurse')))
        assert all(result.status_code == 200 for result in responses)
        assert sorted(result.json()['already_processed'] for result in responses) == [False, True]
        deleted = responses[0].json()['resident']
        assert deleted['deleted_at']
        active = call('doctor', 'GET', '/api/v1/hospital/residents').raise_for_status().json()
        assert not any(item['id'] == row['id'] for item in active)
        trash = call('nurse', 'GET', '/api/v1/hospital/residents?deleted=true').raise_for_status().json()
        assert any(item['id'] == row['id'] for item in trash)
        assert call('doctor', 'GET', path).status_code == 410
        assert call('doctor', 'GET', care).status_code == 410
        assert call('nurse', 'PUT', care + '/intake', {'revision': 2, 'answers': {}}).status_code == 410
        repeated = call('doctor', 'POST', '/api/v1/hospital/residents', {
            'name': '同编号测试，不应新建', 'number': row['number'],
        }).raise_for_status().json()
        assert not repeated['created'] and repeated['resident']['id'] == row['id'] and repeated['resident']['deleted_at']
        assert call('doctor', 'GET', chat).raise_for_status().json()['archived']
        assistant_id, user_id = str(uuid4()), str(uuid4())
        response = call('doctor', 'POST', '/api/chat/completions', {
            'model': 'deepseek-v4.1-flash-1017', 'stream': False, 'chat_id': row['chat_id'],
            'id': assistant_id, 'parent_id': original_chat['history']['currentId'],
            'user_message': {'id': user_id, 'role': 'user', 'content': '合成测试，不应接受已删除档案的新消息。',
                             'parentId': original_chat['history']['currentId'], 'childrenIds': [assistant_id],
                             'timestamp': int(time.time())},
            'messages': [{'role': 'user', 'content': '合成测试，应在模型调用之前拒绝。'}],
        })
        assert response.status_code == 410, response.status_code

        task_id = asyncio.run(seed_paused_task(row['id'], actors['doctor']))
        assert not any(item['id'] == task_id for item in call('doctor', 'GET', '/api/v1/hospital/care/tasks').raise_for_status().json())
        time.sleep(12)
        archived_history = call('doctor', 'GET', chat).raise_for_status().json()['chat']['history']
        assert archived_history == original_chat['history']
        restore = {'revision': deleted['revision'], 'number': row['number'], 'reason': '合成测试恢复'}
        assert call('outsider', 'POST', path + '/restore', restore).status_code == 404
        assert call('doctor', 'POST', path + '/restore', {**restore, 'revision': 1}).status_code == 409
        restored = call('nurse', 'POST', path + '/restore', restore).raise_for_status().json()['resident']
        assert restored['id'] == row['id'] and restored['deleted_at'] is None
        assert call('doctor', 'POST', path + '/restore', restore).raise_for_status().json()['already_processed']
        detail = call('doctor', 'GET', path).raise_for_status().json()
        assert detail['summary'] == current['summary'] and detail['feedback'] == current['feedback']
        assert call('doctor', 'GET', care).raise_for_status().json()['intake']['chief_complaint.1']['value'].endswith('ARCHIVE-CEDAR。')
        assert not call('doctor', 'GET', chat).raise_for_status().json()['archived']
        assert asyncio.run(audit_actions(row['id'])) == ['delete', 'restore']
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            messages = call('doctor', 'GET', chat).raise_for_status().json()['chat']['history']['messages'].values()
            reminders = [message for message in messages if message.get('content') == '到了约定的跟进时间。\n\n合成回收站提醒测试']
            if reminders:
                assert len(reminders) == 1
                break
            time.sleep(2)
        else:
            raise AssertionError('Restored follow-up did not resume')
        print('PASS: team isolation, revision and identity checks, concurrent delete, recovery, reserved number, '
              'preserved data, stopped chat writes, paused/resumed scheduler and lifecycle audit')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()))
