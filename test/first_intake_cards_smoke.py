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
        assert source_keys == {field['key'] for field in state['catalogue']['source_fields']} and len(source_keys) == 58
        assert state['catalogue']['source_commit'] == source['source_commit']
        assert state['catalogue']['source_version'] == source['source_version'] == '2.4.3.0'
        assert [group['id'] for group in state['catalogue']['groups']] == ['basics', 'chief-safety', 'clinical']
        assert 'present_illness.onset' not in fields, 'Raw atomic fields must not replace production presentation'
        assert fields['history.past_conditions']['label'] == '既往史'
        assert fields['history.past_conditions']['merged_source_keys'] == ['history.past_conditions', 'history.surgery_trauma_transfusion']
        assert fields['patient.goal.primary']['label'] == '本次最希望解决的问题'
        assert len(fields['risk_screening']['screening_options']) == 16
        assert all(key in fields for key in ('chief_complaint.1', 'chief_complaint.2', 'chief_complaint.3',
                                             'profile.sex', 'profile.birth_date', 'profile.current_residence'))
        assert state['catalogue']['groups'][0]['id'] == 'basics'
        assert not state['intake']

        first = {'profile.sex': {'value': 'female'}, 'profile.birth_date': {'value': '1980-06-15'},
                 'chief_complaint.1': {'value': '合成测试：近一周作息不规律，希望改善。'},
                 'patient.goal.primary': {'value': '合成测试：希望规律起床。'},
                 'history.past_conditions': {'value': '合成既往史原文'},
                 'history.surgery_trauma_transfusion': {'value': '合成手术与外伤原文'}}
        saved = call('doctor', 'PUT', path + '/intake', {
            'revision': 1, 'answers': first, 'group_id': 'problem',
        }).raise_for_status().json()
        assert saved['revision'] == 2 and saved['collection']['group_id'] == 'clinical'
        assert not saved['collection']['completed']
        assert call('nurse', 'PUT', path + '/intake', {
            'revision': 1, 'answers': {}, 'group_id': 'continuity', 'completed': True,
        }).status_code == 409
        restored = call('nurse', 'GET', path).raise_for_status().json()
        assert restored['collection']['group_id'] == 'clinical' and not restored['collection']['completed']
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
        assert legacy['intake']['history.surgery_trauma_transfusion']['value'] == '合成手术与外伤原文'
        assert call('doctor', 'PUT', path + '/intake', {'revision': 6, 'answers': {
            'risk_screening': {'value': 'Synthetic invalid choice', 'selected_options': ['invalid']},
        }}).status_code == 422
        risk = call('doctor', 'PUT', path + '/intake', {'revision': 6, 'answers': {
            'risk_screening': {'value': '合成软件测试：已勾选重点情况', 'selected_options': ['acute_chest_pain']},
        }, 'group_id': 'chief-safety'}).raise_for_status().json()
        assert risk['intake']['risk_screening']['selected_options'] == ['acute_chest_pain']
        assert risk['intake']['risk_screening']['confirmed'] is False
        assert call('doctor', 'POST', path + '/documents', {'kind': 'wellness'}).status_code == 409
        none = call('doctor', 'PUT', path + '/intake', {'revision': 7, 'answers': {
            'risk_screening': {'value': '以上情况均无', 'selected_options': []},
        }}).raise_for_status().json()
        assert none['intake']['risk_screening']['selected_options'] == []
        detail = call('doctor', 'GET', '/api/v1/hospital/residents/' + record['id']).raise_for_status().json()
        assert detail['summary'] == ''
        print('PASS: production simplified presentation, original catalogue compatibility, screening, profile and chief complaints, shared partial save/resume, '
              'missing states, conflict protection, completion, clearing and legacy clients; record=' + record['id'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:28181')
    parser.add_argument('--accounts', type=Path, required=True)
    parser.add_argument('--catalogue', type=Path, default=Path(__file__).resolve().parents[1] / 'backend/open_webui/utils/customer_care_intake.json')
    args = parser.parse_args()
    verify(args.url, json.loads(args.accounts.read_text()), args.catalogue)
