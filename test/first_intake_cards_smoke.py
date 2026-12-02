"""Synthetic API verification of first-stage cards, progress and legacy intake compatibility."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from care_test_support import synthetic_client


def verify(base_url, accounts, catalogue_path):
    source = json.loads(catalogue_path.read_text(encoding='utf-8'))
    source_keys = {field['key'] for group in source['catalogue']['groups'] for field in group['fields']}
    with synthetic_client(base_url, timeout=30) as client:
        headers = {}
        for role in ('doctor', 'nurse', 'outsider'):
            auth = client.post('/api/v1/auths/signin', json={
                'email': role + '@workspace-qa.example.invalid', 'password': accounts[role],
            }).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + auth['token']}

        def call(role, method, path, body=None):
            return client.request(method, path, headers=headers[role], json=body)

        token = uuid4().hex[:8]
        record = call('doctor', 'POST', '/api/v1/hospital/residents', {
            'name': '卡片采集测试 ' + token, 'number': 'CARD-' + token,
        }).raise_for_status().json()['resident']
        path = '/api/v1/hospital/care/' + record['id']
        with ThreadPoolExecutor(8) as pool:
            first_reads = list(pool.map(lambda role: call(role, 'GET', path), ('doctor', 'nurse') * 4))
        assert all(response.status_code == 200 for response in first_reads), [response.status_code for response in first_reads]
        assert all(response.json()['revision'] == 1 and response.json()['intake'] == {} for response in first_reads)
        call('doctor', 'POST', path + '/start').raise_for_status()
        assert not call('nurse', 'POST', path + '/start').raise_for_status().json()['started']
        state = call('doctor', 'GET', path).raise_for_status().json()
        assert not state['collection']['completed'] and state['collection']['group_id'] == 'basics'
        assert state['client']['number'] == ('CARD-' + token).upper()
        fields = {field['key']: field for group in state['catalogue']['groups'] for field in group['fields']}
        assert source_keys <= fields.keys() and len(source_keys) == 58
        assert all(key in fields for key in ('chief_complaint.1', 'chief_complaint.2', 'chief_complaint.3',
                                             'profile.sex', 'profile.birth_date', 'profile.current_residence'))
        assert state['catalogue']['groups'][0]['id'] == 'basics'
        assert not state['intake']

        first = {'profile.sex': {'value': 'female'}, 'profile.birth_date': {'value': '1980-06-15'},
                 'chief_complaint.1': {'value': '合成测试：近一周作息不规律，希望改善。'},
                 'patient.goal.primary': {'value': '合成测试：希望规律起床。'}}
        saved = call('doctor', 'PUT', path + '/intake', {
            'revision': 1, 'answers': first, 'group_id': 'problem',
        }).raise_for_status().json()
        assert saved['revision'] == 2 and saved['collection']['group_id'] == 'problem'
        assert not saved['collection']['completed']
        assert call('nurse', 'PUT', path + '/intake', {
            'revision': 1, 'answers': {}, 'group_id': 'continuity', 'completed': True,
        }).status_code == 409
        restored = call('nurse', 'GET', path).raise_for_status().json()
        assert restored['collection']['group_id'] == 'problem' and not restored['collection']['completed']
        assert restored['intake']['chief_complaint.1']['value'] == first['chief_complaint.1']['value']

        batch = {key: {'value': '', 'state': 'unknown', 'reason': '合成测试，暂不清楚。'}
                 for key in sorted(source_keys - first.keys())[:17]}
        saved = call('nurse', 'PUT', path + '/intake', {
            'revision': 2, 'answers': batch, 'group_id': 'safety',
        }).raise_for_status().json()
        assert saved['revision'] == 3 and len(saved['intake']) == len(first) + 17
        assert saved['intake'][next(iter(batch))]['reason'] == '合成测试，暂不清楚。'
        assert all(item['confirmed'] is False for item in saved['intake'].values())
        assert call('doctor', 'PUT', path + '/intake', {'revision': 3, 'answers': {}, 'group_id': 'invalid'}).status_code == 422
        assert call('outsider', 'PUT', path + '/intake', {'revision': 3, 'answers': {}, 'completed': True}).status_code == 404

        cleared = call('doctor', 'PUT', path + '/intake', {
            'revision': 3, 'answers': {'chief_complaint.1': {'value': ''}},
        }).raise_for_status().json()
        assert 'chief_complaint.1' not in cleared['intake']
        finished = call('doctor', 'PUT', path + '/intake', {
            'revision': 4, 'answers': {'chief_complaint.1': first['chief_complaint.1'],
                                    'history.menstrual_reproductive': {'value': '', 'state': 'not_applicable'}},
            'group_id': 'continuity', 'completed': True,
        }).raise_for_status().json()
        assert finished['collection']['completed']
        final = call('nurse', 'GET', path).raise_for_status().json()
        assert final['collection']['completed'] and final['intake'] == finished['intake']
        # A compatible older client can still update one existing field without a progress payload.
        legacy = call('nurse', 'PUT', path + '/intake', {
            'revision': 5, 'answers': {'history.past_conditions': {'value': '', 'state': 'deferred'}},
        }).raise_for_status().json()
        assert legacy['collection']['completed'] and legacy['revision'] == 6
        detail = call('doctor', 'GET', '/api/v1/hospital/residents/' + record['id']).raise_for_status().json()
        assert detail['summary'] == ''
        print('PASS: full original catalogue, profile and chief complaints, shared partial save/resume, '
              'missing states, conflict protection, completion, clearing and legacy clients; record=' + record['id'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    parser.add_argument('--catalogue', type=Path, default=Path(__file__).resolve().parents[1] / 'backend/open_webui/utils/customer_care_intake.json')
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()), args.catalogue)
