"""Real HTTP/SQLite/provider-capture acceptance using fictional records only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import logging
import os
import sys
from pathlib import Path
import time
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH') == 'care-context-qa-20261205'
    assert os.getenv('CARE_CONTEXT_BUDGET_POLICY') == 'v1'
    assert os.getenv('DATABASE_URL') == 'sqlite:////app/backend/data/webui.db'
    sys.path.insert(0, '/app/backend')
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    from context_synthetic_cases import source_rows
    from open_webui.internal.db import get_async_db
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.models.hospital import Resident
    from open_webui.models.chats import Chats
    from open_webui.models.chat_messages import ChatMessages
    from open_webui.utils.care_context_budget import digest
    logging.getLogger('httpx').setLevel(logging.WARNING)
    results = {}
    run_id = uuid4().hex[:8]
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=90) as client:
        headers, users = {}, {}
        for role in accounts:
            email = role + '@workspace-qa.example.invalid'
            if role == 'admin':
                client.post('/api/v1/auths/signup', json={'email': email, 'password': accounts[role], 'name': 'Synthetic Admin'})
            else:
                client.post('/api/v1/auths/add', headers=headers['admin'], json={
                    'email': email, 'password': accounts[role], 'name': 'Synthetic ' + role, 'role': 'user'})
            response = client.post('/api/v1/auths/signin', json={'email': email, 'password': accounts[role]}).raise_for_status().json()
            users[role] = response['id']; headers[role] = {'Authorization': 'Bearer ' + response['token']}
        hospitals = []
        for label, roles in [('A', ['admin', 'doctor', 'nurse', 'expert']), ('B', ['admin', 'outsider', 'expert'])]:
            group = client.post('/api/v1/groups/create', headers=headers['admin'], json={
                'name': 'Synthetic Context ' + label + run_id, 'description': 'Synthetic-only QA'}).raise_for_status().json()['id']
            client.post('/api/v1/groups/id/' + group + '/users/add', headers=headers['admin'], json={'user_ids': [users[r] for r in roles]}).raise_for_status()
            client.post('/api/v1/hospital/workspaces', headers=headers['admin'], json={
                'group_id': group, 'name': 'Synthetic Context ' + label, 'owner_id': users['admin'],
                'model_id': 'eval-context-model', 'maintainer_ids': [users['expert']]}).raise_for_status()
            hospitals.append(group)
        for role in ('admin', 'doctor', 'nurse', 'expert'):
            headers[role]['X-Care-Hospital-ID'] = hospitals[0]
        headers['outsider']['X-Care-Hospital-ID'] = hospitals[1]
        client.post('/api/v1/models/create', headers=headers['admin'], json={'id': 'eval-context-model',
            'name': 'Synthetic Context Model', 'meta': {}, 'params': {},
            'access_grants': [{'principal_type': 'user', 'principal_id': '*', 'permission': 'read'}]})
        resident = client.post('/api/v1/hospital/residents', headers=headers['doctor'], json={
            'name': 'Synthetic Context ' + run_id, 'number': 'CONTEXT-' + run_id}).raise_for_status().json()['resident']
        care = '/api/v1/hospital/care/' + resident['id']
        chat_path = '/api/v1/chats/' + resident['chat_id']
        archive_id = str(uuid4())

        async def seed_source():
            row = source_rows()[0]
            async with get_async_db() as db:
                db.add(CareLegacyArchive(id=archive_id, namespace='synthetic-context-qa', source_case_id=run_id,
                    hospital_id=hospitals[0], resident_id=resident['id'], source_revision=1,
                    source_digest=digest(row['sections']), sections=row['sections'], imported_at=int(time.time()),
                    source_updated_at='2026-11-16T13:00:00Z'))
                await db.commit()
        asyncio.run(seed_source())
        assert client.get('/api/v1/hospital/residents/' + resident['id'], headers=headers['outsider']).status_code == 404
        assert client.get(care + '/legacy', headers=headers['outsider']).status_code == 404
        assert client.get(chat_path, headers=headers['outsider']).status_code in (401, 403, 404)
        results['cross_hospital_archive_chat_sources'] = 'passed'
        client.post(care + '/start', headers=headers['doctor'], json={}).raise_for_status()

        def chat():
            return client.get(chat_path, headers=headers['expert']).raise_for_status().json()['chat']['history']

        def payload(text, parent=None):
            parent = parent or chat()['currentId']
            user_id, reply_id = str(uuid4()), str(uuid4())
            return {'model': 'eval-context-model', 'stream': True, 'chat_id': resident['chat_id'],
                'session_id': 'synthetic-browser-' + run_id, 'parent_id': parent, 'id': reply_id,
                'user_message': {'id': user_id, 'content': text, 'parentId': parent, 'files': [], 'role': 'user', 'timestamp': int(time.time())},
                'messages': [{'role': 'user', 'content': text}], 'features': {'native_tools': False, 'memory': False}, 'params': {'max_tokens': 1200}}

        def wait():
            maximum = 0
            for _ in range(300):
                states = client.get(care + '/requests', headers=headers['nurse']).raise_for_status().json()
                maximum = max(maximum, sum(r['status'] == 'running' for r in states['active']))
                if not states['active']:
                    assert all(r['status'] == 'completed' for r in states['items']), states
                    return maximum
                time.sleep(.2)
            raise AssertionError('Synthetic queue did not drain')

        parent = chat()['currentId']
        requests = {role: payload('SYNTH_' + role.upper() + '_' + run_id.upper(), parent) for role in ('doctor', 'nurse')}
        def submit(role):
            return client.post('/api/chat/completions', headers=headers[role], json=requests[role])
        with ThreadPoolExecutor(2) as executor:
            responses = list(executor.map(submit, ('doctor', 'nurse')))
        assert all(r.status_code == 202 for r in responses), [r.text for r in responses]
        assert wait() <= 1
        duplicate = client.post('/api/chat/completions', headers=headers['doctor'], json={**requests['doctor'], 'session_id': 'second-device'})
        assert duplicate.status_code == 202 and duplicate.json()['request_id'] == requests['doctor']['user_message']['id']
        results['two_users_serial_queue_and_same_user_second_device_dedup'] = 'passed'

        def providers():
            records = client.get(care + '/diagnostics', headers=headers['admin']).raise_for_status().json()['records']
            return sorted([r for r in records if r['stage'] == 'provider' and r.get('task') == 'conversation' and r.get('request')], key=lambda r: r['created_at'])

        def raw(record):
            return client.get(care + '/diagnostics/' + record['id'] + '/request', headers=headers['admin']).raise_for_status().text

        records = providers()
        assert len(records) == 2, records
        for record in records:
            source = raw(record)
            for marker in ('合成历史诊断原文', '合成康养原文', '合成治疗辅助原文', 'withdrawn', '2026-11-16', 'unknown'):
                assert marker in source, marker
            assert 'INTERNAL_JOB_NOISE' not in source
            coverage = record['selected_source_transport_coverage']
            assert coverage and all(r['all_selected_sources_present'] for r in coverage), coverage
            assert record['unified_context_budget']['counting_method'] == 'cl100k_base_estimate'
            assert record['unified_context_budget']['categories']['system'] > 0
        assert 'SYNTH_DOCTOR_' in raw(records[-1]) and 'SYNTH_NURSE_' in raw(records[-1])
        results['original_diagnosis_wellness_treatment_dates_states_actual_provider_coverage'] = 'passed'

        async def tool_checks():
            from open_webui.tools.care import read_care_archive_history
            from open_webui.utils.care_workspace import hospital_scope
            with hospital_scope({'id': hospitals[0], 'model_id': 'eval-context-model'}):
                common = {'__chat_id__': resident['chat_id'], '__user__': {'id': users['doctor']}}
                manifest = json.loads(await read_care_archive_history(**common))
                item = next(i for i in manifest['archives'][0]['source_catalog'] if i['kind'] == 'wellness')
                value = json.loads(await read_care_archive_history(archive_id=archive_id, section=item['ref'], expected_sha256=item['content_sha256'], **common))
                assert value['returned_full_source'] and '合成康养原文' in value['text']
                assert json.loads(await read_care_archive_history(archive_id='foreign', section=item['ref'], **common)).get('error')
                assert json.loads(await read_care_archive_history(archive_id=archive_id, section=item['ref'], expected_source_digest='old', **common))['source_changed']
            with hospital_scope({'id': hospitals[1], 'model_id': 'eval-context-model'}):
                assert json.loads(await read_care_archive_history(**common)).get('error')
        asyncio.run(tool_checks())
        results['real_database_history_tool_scope_exact_content_and_stale_version'] = 'passed'

        async def long_history():
            initial = chat()['currentId']
            async with Chats._chat_transaction(resident['chat_id']) as (db, row):
                parent = initial
                for i in range(100):
                    mid = str(uuid4())
                    content = ('SYNTH_OLD_' + str(i) + ' ' if i % 20 == 0 else '') + ('合成日常记录，没有新增临床结论。' * 32)
                    if i == 0:
                        content = 'SYNTH_PINNED_227 2026-11-16：合成药物乙2.5 mg，停用甲，过敏仍未知。' + content
                    message = {'id': mid, 'parentId': parent, 'childrenIds': [], 'role': 'user' if i % 2 == 0 else 'assistant',
                        'content': content, 'timestamp': 1794816000 + i, 'user_id': users['doctor']}
                    await ChatMessages.upsert_message(mid, resident['chat_id'], users['doctor'], message, db=db)
                    parent = mid
                row.current_message_id = parent
        asyncio.run(long_history())
        response = client.post('/api/chat/completions', headers=headers['doctor'], json=payload('SYNTH_LONG_HISTORY_CHECK'))
        assert response.status_code == 202, response.text
        wait()
        history = chat()['messages']
        checkpoints = [m for m in history.values() if m.get('contextSummaryProvenance')]
        assert checkpoints, 'No source-bound summary checkpoint persisted'
        assert all(m['contextSummaryProvenance']['status'] == 'derived_not_clinically_confirmed' for m in checkpoints)
        records = providers()
        assert records[-1]['context_inventory']['context_summary_applied'], records[-1]['context_inventory']
        assert records[-1]['unified_context_budget']['estimated_input_tokens'] < 25000
        assert 'reported_source_quotes' in raw(records[-1]) and '2.5 mg' in raw(records[-1])
        results['long_history_originals_retained_and_source_bound_summary_used'] = 'passed'
        count_before = len([m for m in history.values() if m.get('content')])

        async def correct_source():
            async with get_async_db() as db:
                row = await db.get(CareLegacyArchive, archive_id)
                sections = copy.deepcopy(row.sections)
                sections['current']['workflow']['care_plans'][0]['content'] = {'plan': 'SYNTH_CORRECTED_PLAN 已更正的康养原文'}
                row.sections = sections; row.source_revision += 1; row.source_digest = digest(sections)
                await db.commit()
        asyncio.run(correct_source())
        response = client.post('/api/chat/completions', headers=headers['nurse'], json=payload('SYNTH_CORRECTION_CHECK'))
        assert response.status_code == 202, response.text
        wait()
        records = providers()
        assert 'SYNTH_CORRECTED_PLAN' in raw(records[-1])
        assert records[-1]['context_inventory']['summary_checkpoints_rejected'], records[-1]['context_inventory']
        assert len(chat()['messages']) >= count_before
        results['source_correction_invalidates_old_summary_and_new_original_reaches_provider'] = 'passed'
        current_checkpoint = max((m for m in chat()['messages'].values() if m.get('contextSummaryProvenance')),
                                 key=lambda m: m['contextSummaryProvenance']['source_message_count'])['id']
        response = client.post('/api/chat/completions', headers=headers['doctor'], json=payload('SYNTH_UNCHANGED_SOURCE_CHECK'))
        assert response.status_code == 202, response.text
        wait()
        latest = providers()[-1]
        assert latest['context_inventory']['context_summary_applied']
        assert current_checkpoint not in latest['context_inventory']['summary_checkpoints_rejected']
        assert current_checkpoint in latest['context_inventory']['summary_checkpoints_accepted']
        results['unchanged_source_accepts_valid_summary_checkpoint'] = 'passed'
        async def check_document_source():
            from open_webui.models.hospital import get_resident_context
            from open_webui.utils.customer_care import source_snapshot
            from open_webui.utils.care_workspace import hospital_scope
            with hospital_scope({'id': hospitals[0], 'model_id': 'eval-context-model'}):
                async with get_async_db() as db:
                    row = await db.get(Resident, resident['id'])
                metadata = {}
                await get_resident_context(row.chat_id, users['doctor'], diagnostics=metadata)
                source = await source_snapshot(row, users['doctor'])
                assert source['context_scope'] == metadata['care_budget_scope']
                assert source['history_scope']['all_history_represented']
                assert source['conversation_summary'] and '2.5 mg' in source['conversation_summary']
                assert source['history_scope']['selection'] == 'validated_clinical_checkpoint_plus_originals'
        asyncio.run(check_document_source())
        results['chat_and_document_generation_share_source_version_and_validated_history'] = 'passed'
        result = {'synthetic_only': True, 'supplier_usage_is_fixture_not_real_cost': True, 'checks': results,
                  'resident_id': resident['id'], 'hospital_id': hospitals[0], 'run_id': run_id}
        Path('/app/backend/data/context-smoke-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
