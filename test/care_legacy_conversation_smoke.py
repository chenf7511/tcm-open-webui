"""Actual QA HTTP and database; synthetic archive, no model or original service writes."""
import json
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
             'content': {'title': '合成康养方案', 'goal': '原目标', 'actions': [{'task': '原执行内容', 'parameters': {'timing': '原时间'}}]}},
            {'plan_id': 'synthetic-treatment', 'mode': 'treatment_assist', 'status': 'withdrawn', 'created_at': '2026-11-16T01:02:00Z',
             'content': {'format': 'narrative', 'summary': '合成治疗辅助原文'}}],
            'diagnosis_confirmations': [
                {'model_id': 'synthetic-model', 'scope': 'functional_trial_draft_selection', 'clinical': False, 'selected_at': '2026-11-16T01:00:05Z'},
                {'model_id': 'synthetic-model', 'scope': 'doctor_confirmed_current_model', 'confirmed_at': '2026-11-16T01:00:10Z'}],
            'jobs': {'failed': {'kind': 'care', 'mode': 'wellness', 'status': 'failed', 'raw_output': '不应显示为方案'}}}
        sections = {'current': {'encounter_id': 'synthetic-encounter', 'workflow': workflow},
                    'previous_sessions': [{'encounter_id': 'synthetic-encounter', 'workflow': workflow}]}
        with sqlite3.connect(db_path) as db:
            before = db.execute('SELECT chat FROM chat WHERE id=?', (resident['chat_id'],)).fetchone()[0]
            db.execute('INSERT INTO care_legacy_archive(id,namespace,source_case_id,hospital_id,resident_id,source_revision,source_digest,sections,imported_at,source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('synthetic-' + run, 'synthetic-legacy', run, fixture['hospital_ids'][0], rid, 1, 'a' * 64, json.dumps(sections), int(time.time()), '2026-11-16T01:03:00Z'))
        result = client.get(endpoint, headers=headers).raise_for_status()
        assert result.headers['cache-control'] == 'no-store, private'
        documents = result.json()['documents']
        assert [item['kind'] for item in documents] == ['reasoning', 'wellness', 'treatment_assist']
        assert documents[0]['content']['summary'] == narrative
        assert documents[1]['source_status'] == 'draft' and documents[2]['source_status'] == 'withdrawn'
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
