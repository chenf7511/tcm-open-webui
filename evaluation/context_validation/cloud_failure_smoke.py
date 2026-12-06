"""Synthetic summary failure and final-window enforcement on the actual backend."""
import asyncio
import gzip
import json
import logging
import os
from pathlib import Path
import sys
import time
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH') == 'care-context-qa-20261205'
    sys.path.insert(0, '/app/backend')
    from open_webui.models.chats import Chats
    from open_webui.models.chat_messages import ChatMessages
    logging.getLogger('httpx').setLevel(logging.WARNING)
    fixture = json.loads(Path('/app/backend/data/context-smoke-result.json').read_text())
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    resident, hospital = fixture['resident_id'], fixture['hospital_id']
    care = '/api/v1/hospital/care/' + resident
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=90) as client:
        headers, users = {}, {}
        for role in ('admin', 'doctor'):
            result = client.post('/api/v1/auths/signin', json={'email': role + '@workspace-qa.example.invalid', 'password': accounts[role]}).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + result['token'], 'X-Care-Hospital-ID': hospital}
            users[role] = result['id']
        async def find_chat():
            from open_webui.internal.db import get_async_db
            from open_webui.models.hospital import Resident
            async with get_async_db() as db:
                return (await db.get(Resident, resident)).chat_id
        chat_id = asyncio.run(find_chat())
        def chat():
            return client.get('/api/v1/chats/' + chat_id, headers=headers['doctor']).raise_for_status().json()['chat']['history']
        new_ids = []
        async def append_history(marker='SYNTH_SUMMARY_FAIL'):
            async with Chats._chat_transaction(chat_id) as (db, row):
                parent = row.current_message_id
                for i in range(100):
                    mid = str(uuid4()); new_ids.append(mid)
                    text = (marker+' 2026-11-16：药物甲5 mg，过敏未知。' if i == 0 else '') + ('合成历史记录，无新的临床结论。'*20)
                    await ChatMessages.upsert_message(mid, chat_id, users['doctor'], {'id': mid, 'parentId': parent,
                        'childrenIds': [], 'role': 'user' if i % 2 == 0 else 'assistant', 'content': text,
                        'user_id': users['doctor'], 'timestamp': 1794816200 + i}, db=db)
                    parent = mid
                row.current_message_id = parent
        asyncio.run(append_history())
        def submit(text):
            parent = chat()['currentId']; user_id, reply_id = str(uuid4()), str(uuid4())
            response = client.post('/api/chat/completions', headers=headers['doctor'], json={
                'model': 'eval-context-model', 'stream': True, 'chat_id': chat_id, 'session_id': 'synthetic-failure-device',
                'parent_id': parent, 'id': reply_id, 'user_message': {'id': user_id, 'parentId': parent,
                    'role': 'user', 'content': text, 'files': [], 'timestamp': int(time.time())},
                'messages': [{'role': 'user', 'content': text}], 'features': {'native_tools': False, 'memory': False},
                'params': {'max_tokens': 1200}})
            assert response.status_code == 202, response.text
            for _ in range(400):
                rows = client.get(care + '/requests', headers=headers['doctor']).raise_for_status().json()
                item = next((r for r in rows['items'] if r['id'] == user_id), None)
                if item and item['status'] in ('failed', 'completed'):
                    return item, reply_id
                time.sleep(.2)
            raise AssertionError('Synthetic request did not finish')
        started = time.time()
        item, reply_id = submit('SYNTH_FAILURE_FALLBACK_CHECK')
        assert item['status'] == 'completed', item
        root = Path('/app/backend/data/care_diagnostics')
        def records():
            return [json.loads(p.read_text()) for p in (root / 'events').glob('*.json')]
        provider = next(r for r in records() if r['stage'] == 'provider' and r.get('message_id') == reply_id and r.get('task') == 'conversation')
        assert provider['context_inventory']['summary_attempt_error'] == 'ValueError'
        body = json.loads(gzip.decompress((root / 'blobs' / (provider['request']['sha256'] + '.gz')).read_bytes()))
        text = json.dumps(body, ensure_ascii=False)
        assert 'SYNTH_SUMMARY_FAIL' in text and '药物甲5 mg，过敏未知' in text
        assert set(new_ids).issubset(chat()['messages'])
        asyncio.run(append_history('SYNTH_SUMMARY_LENGTH'))
        item, reply_id = submit('SYNTH_TRUNCATED_SUMMARY_FALLBACK_CHECK')
        assert item['status'] == 'completed', item
        provider = next(r for r in records() if r['stage'] == 'provider' and r.get('message_id') == reply_id and r.get('task') == 'conversation')
        assert provider['context_inventory']['summary_attempt_error'] == 'ValueError'
        body = json.loads(gzip.decompress((root / 'blobs' / (provider['request']['sha256'] + '.gz')).read_bytes()))
        assert 'SYNTH_SUMMARY_LENGTH' in json.dumps(body) and set(new_ids).issubset(chat()['messages'])
        # This is a deliberately impossible single turn, not a routine field-validation block.
        item, reply_id = submit('SYNTH_HARD_CAP ' + '超长合成材料'*50000)
        assert item['status'] == 'failed', item
        blocked = [r for r in records() if r.get('message_id') == reply_id and r.get('state') == 'context_budget_exceeded']
        assert blocked and blocked[-1]['unified_context_budget']['hard_budget_exceeded']
        assert not blocked[-1]['capture_complete']
        result = {'synthetic_only': True, 'summary_failure_preserves_original_history': True,
                  'nonempty_truncated_summary_preserves_original_history': True,
                  'failed_summary_is_observable': True, 'hard_window_limit_stops_before_provider': True,
                  'blocked_provider_record_ids': [r['id'] for r in blocked], 'resident_id': resident,
                  'original_new_message_count': len(new_ids)}
        Path('/app/backend/data/context-failure-smoke-result.json').write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
