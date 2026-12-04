"""Isolated actual HTTP/SQLite verification; synthetic archives, no model calls."""
import json
import os
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4, uuid5, UUID
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH') == 'care-platform-qa-20261204', 'Isolated QA only'
    fixture = json.loads(Path('/tmp/archive-create-fixture.json').read_text())
    created = []
    run = uuid4().hex[:8]
    ward = '/api/v1/hospital/residents'
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=40) as client:
        session = client.post('/api/v1/auths/signin', json={'email': fixture['email'], 'password': fixture['password']}).raise_for_status().json()
        def headers(index=0):
            return {'Authorization': 'Bearer ' + session['token'], 'X-Care-Hospital-ID': fixture['hospital_ids'][index]}
        def create(payload, index=0):
            result = client.post(ward, headers=headers(index), json=payload).raise_for_status().json()
            if result.get('created'):
                created.append((result['resident'], index))
            return result
        def purge(row, index):
            path = ward + '/' + row['id']
            current = client.get(path, headers=headers(index)).raise_for_status().json()
            recycled = client.request('DELETE', path, headers=headers(index), json={'revision': current['revision'], 'number': current['number']}).raise_for_status().json()['resident']
            client.request('DELETE', path + '/purge', headers=headers(index), json={'revision': recycled['revision'], 'number': recycled['number'], 'confirmed': True, 'request_id': str(uuid4())}).raise_for_status()
        try:
            passwords = json.loads(Path('/tmp/care-qa-accounts.json').read_text())
            member = client.post('/api/v1/auths/signin', json={'email': 'doctor@workspace-qa.example.invalid', 'password': passwords['doctor']}).raise_for_status().json()
            assert member['role'] == 'user'
            trial = '917e1923-0384-47d1-a1a1-d782920fe193'
            fixture['hospital_ids'].append(trial)
            ordinary = client.post(ward, headers={'Authorization': 'Bearer ' + member['token'], 'X-Care-Hospital-ID': trial}, json={'name': '普通医护合成' + run, 'request_id': str(uuid4())}).raise_for_status().json()
            assert ordinary['created']
            created.append((ordinary['resident'], len(fixture['hospital_ids']) - 1))
            payload = {'name': '自动编号合成' + run, 'request_id': str(uuid4())}
            first = create(payload)
            assert first['created'] and re.fullmatch(r'QY-[0-9A-F]{12}', first['resident']['number'])
            original = first['resident']
            retry = create(payload)
            assert not retry['created'] and retry['resident']['id'] == original['id']
            assert client.post(ward, headers=headers(), json={**payload, 'name': '不同信息' + run}).status_code == 409
            same = {**payload, 'request_id': str(uuid4())}
            candidates = create(same)
            assert not candidates['created'] and candidates['match_reason'] == 'same_name'
            assert candidates['candidates'][0]['id'] == original['id']
            # Reuse the real intake API, so hints reflect persisted declared fields.
            care = '/api/v1/hospital/care/' + original['id']
            state = client.get(care, headers=headers()).raise_for_status().json()
            answers = {key: {'value': value, 'state': 'reported'} for key, value in {
                'profile.sex': 'male', 'profile.birth_date': '1950-01-02', 'profile.calendar_type': 'solar'}.items()}
            client.put(care + '/intake', headers=headers(), json={'revision': state['revision'], 'answers': answers}).raise_for_status()
            hint = create(same)['candidates'][0]['identity_hint']
            assert '男' in hint and '1950-01-02' in hint and '公历' in hint
            second = create({**same, 'confirm_distinct': True})['resident']
            assert second['id'] != original['id'] and second['number'] != original['number']
            assert create({**same, 'confirm_distinct': True})['resident']['id'] == second['id']
            conflict = create({'name': '另一个姓名' + run, 'number': original['number'], 'confirm_distinct': True})
            assert conflict['match_reason'] == 'number_conflict' and 'resident' not in conflict
            assert create({'name': payload['name'], 'number': original['number']})['resident']['id'] == original['id']
            cross = create({'name': payload['name'], 'number': original['number'], 'request_id': payload['request_id']}, 1)['resident']
            assert cross['id'] != original['id'] and cross['hospital_id'] != original['hospital_id']
            collision_key = str(uuid4())
            proposed_id = uuid5(UUID('cedd59dd-1b64-4b35-aaf5-7b9817e836bf'), fixture['hospital_ids'][0] + ':' + collision_key)
            occupied = create({'name': '编号碰撞占位合成' + run, 'number': 'QY-' + proposed_id.hex[:12].upper()})['resident']
            collision = create({'name': '自动避让编号合成' + run, 'request_id': collision_key})['resident']
            assert collision['id'] != occupied['id'] and collision['number'] != occupied['number']
            assert create({'name': '空编号合成' + run, 'number': '   '})['created']
            concurrent_name = '并发姓名合成' + run
            requests = [{'name': concurrent_name, 'request_id': str(uuid4())} for _ in range(2)]
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(create, requests))
            assert sum(row['created'] for row in results) == 1
            assert sum(bool(row.get('candidates')) for row in results) == 1
            tombstone = {'name': '清理后防复活合成' + run, 'request_id': str(uuid4())}
            target = create(tombstone)['resident']
            purge(target, 0)
            created.remove((target, 0))
            assert client.post(ward, headers=headers(), json=tombstone).status_code == 410
            print('PASS: name-only auto numbering, idempotent retries, same-name hints/explicit distinct, number conflict, concurrent creation, hospital isolation, purge replay protection; model calls=0')
        finally:
            for row, index in reversed(created):
                purge(row, index)


if __name__ == '__main__':
    verify()
