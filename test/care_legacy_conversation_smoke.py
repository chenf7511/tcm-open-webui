"""Actual QA HTTP and database; synthetic archive, no model or original service writes."""
import json
import copy
import os
import sqlite3
import time
from pathlib import Path
from uuid import uuid4
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH') == 'care-platform-qa-20261204'
    fixture = json.loads(Path('/tmp/archive-create-fixture.json').read_text())
    db_path = Path(os.environ['DATA_DIR']) / 'webui.db'
    results_path = Path(os.getenv('CARE_STRUCTURED_FIXTURE_PATH', str(Path(__file__).parent / 'fixtures' / 'careStructuredResults.json')))
    results = json.loads(results_path.read_text(encoding='utf-8'))
    run = uuid4().hex
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=40) as client:
        token = client.post('/api/v1/auths/signin', json={key: fixture[key] for key in ('email', 'password')}).raise_for_status().json()['token']
        headers = {'Authorization': 'Bearer ' + token, 'X-Care-Hospital-ID': fixture['hospital_ids'][0]}
        resident = client.post('/api/v1/hospital/residents', headers=headers, json={'name': '历史对话合成' + run[:8], 'request_id': str(uuid4())}).raise_for_status().json()['resident']
        rid = resident['id']
        endpoint = '/api/v1/hospital/care/' + rid + '/legacy-conversation'
        empty = client.get(endpoint, headers=headers).raise_for_status().json()
        assert empty == {'has_legacy_sources': False, 'documents': []}
        narrative = '合成中西医诊断原文\n\n**完整保留段落**\n原样模板 {{user}}\n' + '完整正文。' * 100
        workflow = {'reasoning_models': [{'model_id': 'synthetic-model', 'created_at': '2026-11-16T01:00:00Z',
            'content': {'format': 'narrative', 'summary': narrative}}], 'care_plans': [
            {'plan_id': 'synthetic-wellness', 'mode': 'wellness', 'status': 'draft', 'created_at': '2026-11-16T01:01:00Z',
             'content': copy.deepcopy(results['wellness'])},
            {'plan_id': 'synthetic-treatment', 'mode': 'treatment_assist', 'status': 'withdrawn', 'created_at': '2026-11-16T01:02:00Z',
             'content': copy.deepcopy(results['treatment_assist'])}],
            'diagnosis_confirmations': [
                {'model_id': 'synthetic-model', 'scope': 'functional_trial_draft_selection', 'clinical': False, 'selected_at': '2026-11-16T01:00:05Z'},
                {'model_id': 'synthetic-model', 'scope': 'doctor_confirmed_current_model', 'confirmed_at': '2026-11-16T01:00:10Z'}],
            'jobs': {'failed': {'kind': 'care', 'mode': 'wellness', 'status': 'failed', 'raw_output': '不应显示为方案'}}}
        def snapshot(number):
            w = copy.deepcopy(workflow)
            w['functional_trial'] = True
            for model in w['reasoning_models']:
                model['model_id'] = str(number) + '-' + model['model_id']
                model['version'] = 1
            for confirmation in w['diagnosis_confirmations']:
                confirmation['model_id'] = str(number) + '-' + confirmation['model_id']
            for plan in w['care_plans']:
                plan['plan_id'] = str(number) + '-' + plan['plan_id']
                plan['version'] = 1
            if number == 1:
                w['reasoning_models'][0]['content'] = copy.deepcopy(results['reasoning'])
                w['care_plans'][0]['content'] = copy.deepcopy(results['wellness_hold'])
                w['care_plans'][1]['content'] = copy.deepcopy(results['treatment_hold'])
            if number == 2:
                wellness = w['care_plans'][0]
                for version in (2, 3):
                    next_plan = copy.deepcopy(wellness)
                    next_plan.update(plan_id=wellness['plan_id'] + '-v' + str(version), version=version,
                                     supersedes_plan_id=wellness['plan_id'], created_at=f'2026-11-16T01:0{version}:00Z')
                    next_plan['content']['title'] = '合成康养版本' + str(version)
                    w['care_plans'].append(next_plan)
            return {'encounter_id': 'synthetic-encounter-' + str(number), 'encounter_number': number,
                    'encounter_type': 'initial' if number == 1 else 'followup', 'workflow': w}
        current = snapshot(3)
        sections = {'current': current, 'encounters': [snapshot(1), snapshot(2)], 'previous_sessions': [copy.deepcopy(current)]}
        with sqlite3.connect(db_path) as db:
            before = db.execute('SELECT chat FROM chat WHERE id=?', (resident['chat_id'],)).fetchone()[0]
            db.execute('INSERT INTO care_legacy_archive(id,namespace,source_case_id,hospital_id,resident_id,source_revision,source_digest,sections,imported_at,source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('synthetic-' + run, 'synthetic-legacy', run, fixture['hospital_ids'][0], rid, 1, 'a' * 64, json.dumps(sections), int(time.time()), '2026-11-16T01:03:00Z'))
        result = client.get(endpoint, headers=headers).raise_for_status()
        assert result.headers['cache-control'] == 'no-store, private'
        documents = result.json()['documents']
        assert len(documents) == 11
        assert all(item['content']['outcome'] == 'safety_hold' for item in documents if item['encounter_number'] == 1 and item['kind'] != 'reasoning')
        assert all(item['content']['mode'] == item['kind'] for item in documents if item['kind'] in ('wellness', 'treatment_assist'))
        assert len({item['encounter_id'] for item in documents}) == 3
        assert all(item['functional_trial'] is True for item in documents)
        assert all(item['content']['summary'] == narrative for item in documents if item['kind'] == 'reasoning' and item['encounter_number'] != 1)
        versions = [item['document_version'] for item in documents if item['encounter_number'] == 2 and item['kind'] == 'wellness']
        assert sorted(versions) == [1, 2, 3]
        assert sum(item['is_current_encounter'] for item in documents) == 3
        assert all(item['source_status'] == 'draft' for item in documents if item['kind'] == 'wellness')
        assert httpx.get('http://127.0.0.1:8080' + endpoint).status_code in (401, 403)
        assert client.get(endpoint, headers={**headers, 'X-Care-Hospital-ID': fixture['hospital_ids'][1]}).status_code == 404
        with sqlite3.connect(db_path) as db:
            assert db.execute('SELECT chat FROM chat WHERE id=?', (resident['chat_id'],)).fetchone()[0] == before
        state = client.get('/api/v1/hospital/care/' + rid, headers=headers).raise_for_status().json()
        client.put('/api/v1/hospital/care/' + rid + '/intake', headers=headers,
                   json={'revision': state['revision'], 'answers': {}, 'completed': True}).raise_for_status()
        # Only the synthetic target is handed to browser QA. No patient data.
        Path('/tmp/legacy-conversation-fixture.json').write_text(json.dumps({**fixture, 'resident_id': rid, 'narrative': narrative}))
        print('PASS: exact narrative/structured documents, source status, snapshot deduplication, unauthenticated/wrong-hospital denial, no chat mutation; model calls=0')


if __name__ == '__main__':
    verify()
