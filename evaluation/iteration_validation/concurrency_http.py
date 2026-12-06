"""Actual native API concurrency probe; labelled synthetic QA + mock model only."""
import asyncio
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

import httpx
import queue_restart_http as guard

ROOT = guard.ROOT
parser = argparse.ArgumentParser()
parser.add_argument('--run-id', required=True)
parser.add_argument('--synthetic-qa', required=True, action='store_true')
args = parser.parse_args()
guard.require(args.run_id.isalnum(), 'Safe run ID required')
OUT = ROOT / ('concurrency-closeout-' + args.run_id + '.json')
guard.require(not OUT.exists(), 'Never overwrite evidence')
fixture, runtime = guard.verify_runtime(True)
prod_id = guard.inspect('customer-care-preview')['Id']
dbpath = ROOT / 'data/webui.db'
usagepath = ROOT / 'data/care_usage/usage.sqlite'
with sqlite3.connect('file:' + str(dbpath) + '?mode=ro', uri=True) as db:
    guard.require(not db.execute("select 1 from care_chat_request where status not in ('completed','failed','cancelled') limit 1").fetchone(), 'Idle queue required')
with sqlite3.connect('file:' + str(usagepath) + '?mode=ro', uri=True) as db:
    guard.require(db.execute('select count(*) from calls where ended_at is null').fetchone()[0] == 0, 'No inflight usage')
report = {'synthetic_only': True, 'runtime': runtime, 'driver_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
          'checks': {}, 'scenarios': {}, 'status': 'running', 'captured_at': time.time()}
guard.dump(OUT, report)


def check(name, value):
    report['checks'][name] = bool(value)
    guard.dump(OUT, report)
    guard.require(value, name)


async def main():
    async with httpx.AsyncClient(base_url='http://127.0.0.1:28190', timeout=30, trust_env=False) as client:
        headers = {}
        for role in ('doctor', 'nurse', 'admin'):
            auth = await client.post('/api/v1/auths/signin', json=fixture['accounts'][role])
            headers[role] = {'Authorization': 'Bearer ' + auth.raise_for_status().json()['token'], 'X-Care-Hospital-ID': fixture['hospital_id']}

        async def create(label):
            response = await client.post('/api/v1/hospital/residents', headers=headers['doctor'], json={'name': '纯虚构并发验收 ' + label + ' ' + uuid4().hex[:6]})
            resident = response.raise_for_status().json()['resident']
            (await client.post('/api/v1/hospital/care/' + resident['id'] + '/start', headers=headers['doctor'], json={})).raise_for_status()
            return resident

        async def history(resident):
            return (await client.get('/api/v1/chats/' + resident['chat_id'], headers=headers['doctor'])).raise_for_status().json()['chat']['history']

        def payload(resident, parent, marker, device):
            uid, rid = str(uuid4()), str(uuid4())
            return {'model': guard.MODEL, 'stream': True, 'chat_id': resident['chat_id'], 'session_id': 'synthetic-concurrency-' + device,
                    'parent_id': parent, 'id': rid, 'user_message': {'id': uid, 'parentId': parent, 'role': 'user', 'content': marker, 'files': [], 'timestamp': int(time.time())},
                    'messages': [{'role': 'user', 'content': marker}], 'features': {'native_tools': True, 'memory': False}, 'params': {'max_tokens': 1000}}

        async def submit(body, role):
            response = await client.post('/api/chat/completions', headers=headers[role], json=body)
            guard.require(response.status_code == 202, 'Native queue acceptance required')
            guard.require(response.json()['request_id'] == body['user_message']['id'], 'Request identity changed')
            return {'id': body['user_message']['id'], 'reply_id': body['id'], 'role': role, 'body': body}

        async def queue(resident):
            return (await client.get('/api/v1/hospital/care/' + resident['id'] + '/requests', headers=headers['doctor'])).raise_for_status().json()['items']

        async def settle(resident, expected):
            samples = []
            for _ in range(240):
                rows = await queue(resident)
                samples.append({'at': time.time(), 'states': {row['id']: row['status'] for row in rows}})
                guard.require(sum(row['status'] == 'running' for row in rows) <= 1, 'More than one running executor')
                if len(rows) == expected and all(row['status'] in ('completed','failed','cancelled') for row in rows):
                    return rows, samples
                await asyncio.sleep(.2)
            raise RuntimeError('Synthetic queue did not settle')

        def usage(resident):
            with sqlite3.connect('file:' + str(usagepath) + '?mode=ro', uri=True) as db:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in db.execute('select id,queue_request_id,provider,model,started_at,ended_at,status,estimated_nano_cny from calls where resident_id=? order by started_at', (resident['id'],))]

        async def verify_chain(resident, sent, rows, name):
            hist = await history(resident)
            sentmap = {item['id']: item for item in sent}
            ordered = sorted(rows, key=lambda row: row['sequence'])
            previous = None
            for row in ordered:
                item = sentmap[row['id']]
                msg = hist['messages'][item['id']]
                reply = hist['messages'][item['reply_id']]
                guard.require(msg['content'] == item['body']['user_message']['content'], 'User text changed')
                guard.require(msg['user_id'] == fixture['users'][item['role']], 'Actor changed')
                if previous:
                    guard.require(msg['parentId'] == previous, 'Queued stale parent did not rebase')
                guard.require(reply['parentId'] == item['id'], 'Reply parent changed')
                previous = item['reply_id']
            check(name + '_one_linear_branch_and_original_authors', hist['currentId'] == previous)
            check(name + '_each_user_and_reply_once', all(sum(msg.get('id') == item[key] for msg in hist['messages'].values()) == 1 for item in sent for key in ('id','reply_id')))
            actual = usage(resident)
            check(name + '_only_mock_provider_and_no_inflight', len(actual) == len(sent) and all(row['provider'] == '10.255.3.1' and row['model'] == guard.MODEL and row['ended_at'] is not None for row in actual))
            check(name + '_recorded_stream_intervals_serial', all(previous['ended_at'] <= following['started_at'] for previous, following in zip(actual, actual[1:])))
            return actual

        try:
            resident = await create('五端同时发送')
            parent = (await history(resident))['currentId']
            roles = ['doctor','doctor','doctor','nurse','nurse']
            bodies = [payload(resident, parent, 'SYNTH_WEB_QUEUE_HOLD_4 concurrent-' + str(i), 'device-' + str(i)) for i in range(5)]
            accepted = await asyncio.gather(*(submit(body, role) for body, role in list(zip(bodies, roles)) + [(bodies[0], roles[0])] * 4))
            sent = accepted[:5]
            check('concurrent_identical_live_submits_same_request', all(item['id'] == sent[0]['id'] for item in accepted[5:]))
            rows, samples = await settle(resident, 5)
            check('simultaneous_five_accepted_and_completed', len({item['id'] for item in sent}) == 5 and all(row['status'] == 'completed' for row in rows))
            check('simultaneous_five_observed_waiting', any(sum(state == 'queued' for state in sample['states'].values()) >= 2 for sample in samples))
            intervals = await verify_chain(resident, sent, rows, 'simultaneous_five')
            diagnostic_base = '/api/v1/hospital/care/' + resident['id'] + '/diagnostics'
            events = (await client.get(diagnostic_base, headers=headers['admin'], params={'limit':1000})).raise_for_status().json()['records']
            expected_markers = []
            context_receipts = []
            sentmap = {item['id']: item for item in sent}
            for row in sorted(rows, key=lambda item:item['sequence']):
                item = sentmap[row['id']]
                expected_markers.append(item['body']['user_message']['content'])
                provider_events = [event for event in events if event['stage'] == 'provider' and event.get('message_id') == item['reply_id']]
                guard.require(len(provider_events) == 1, 'One actual mock request per turn required')
                event = provider_events[0]
                actual_request = (await client.get(diagnostic_base + '/' + event['id'] + '/request', headers=headers['admin'])).raise_for_status().json()
                user_texts = [message.get('content') for message in actual_request.get('messages', []) if message.get('role') == 'user' and isinstance(message.get('content'), str)]
                guard.require(all(any(marker in text for text in user_texts) for marker in expected_markers), 'Queued execution omitted preceding user turn from actual provider input')
                all_markers = [body['user_message']['content'] for body in bodies]
                guard.require(not any(marker in text for marker in all_markers if marker not in expected_markers for text in user_texts), 'Future queued input leaked into earlier execution')
                context_receipts.append({'queue_request_id':row['id'], 'preceding_and_current_markers':list(expected_markers), 'provider_event_id':event['id'], 'request_sha256':hashlib.sha256(json.dumps(actual_request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()})
            check('all_five_actual_provider_requests_include_preceding_turns', len(context_receipts) == 5)
            check('future_waiting_turns_not_in_earlier_provider_input', len(context_receipts) == 5)
            # Replay the same completed request from eight clients/tasks: no new generation.
            before = len(intervals)
            before_history = await history(resident)
            repeated = await asyncio.gather(*(submit(bodies[0], roles[0]) for _ in range(8)))
            check('eight_identical_replays_same_request', all(item['id'] == sent[0]['id'] for item in repeated))
            await asyncio.sleep(.5)
            after_history = await history(resident)
            check('eight_replays_no_new_queue_message_or_model_call', len(await queue(resident)) == 5 and len(usage(resident)) == before and after_history == before_history)
            changed = copy.deepcopy(bodies[0]); changed['user_message']['content'] += '-changed'
            rejected = await client.post('/api/chat/completions', headers=headers['doctor'], json=changed)
            check('same_id_changed_content_rejected', rejected.status_code == 409)
            report['scenarios']['five_devices'] = {'resident_id': resident['id'], 'queue': rows, 'poll_samples': samples, 'usage': intervals, 'context_receipts':context_receipts}
            guard.dump(OUT, report)

            stopped_resident = await create('重复停止')
            parent = (await history(stopped_resident))['currentId']
            first_body = payload(stopped_resident, parent, 'SYNTH_WEB_CANCEL_TAIL_HOLD_12', 'stop-owner')
            first = await submit(first_body, 'doctor')
            for _ in range(80):
                msg = (await history(stopped_resident))['messages'].get(first['reply_id'], {})
                if msg.get('content', '').startswith('SYNTH_PARTIAL_ONLY_') and msg.get('done') is False:
                    break
                await asyncio.sleep(.2)
            else:
                raise RuntimeError('No partial stream')
            await asyncio.sleep(.4)
            parent = (await history(stopped_resident))['currentId']
            followers = await asyncio.gather(*(submit(payload(stopped_resident, parent, 'SYNTH_CONCURRENT_STOP_FOLLOW_' + str(i), 'following-' + str(i)), role) for i, role in enumerate(('nurse','doctor','nurse'))))
            path = '/api/v1/hospital/care/' + stopped_resident['id'] + '/requests/' + first['id']
            stops = await asyncio.gather(*(client.post(path, headers=headers['doctor'], json={'action':'cancel'}) for _ in range(8)))
            check('duplicate_stops_bounded_http_no_server_failure', all(response.status_code in (200,409) for response in stops) and any(response.status_code == 200 for response in stops))
            rows, samples = await settle(stopped_resident, 4)
            check('duplicate_stop_only_target_cancelled', next(row for row in rows if row['id'] == first['id'])['status'] == 'cancelled' and all(row['status'] == 'completed' for row in rows if row['id'] != first['id']))
            repeated_stop = await client.post(path, headers=headers['doctor'], json={'action':'cancel'})
            check('terminal_stop_idempotent', repeated_stop.status_code == 200 and repeated_stop.json()['status'] == 'cancelled')
            intervals = await verify_chain(stopped_resident, [first] + followers, rows, 'duplicate_stop')
            msg = (await history(stopped_resident))['messages'][first['reply_id']]
            check('duplicate_stop_retains_warning_and_request_binding', (msg.get('error') or {}).get('content') == '本次生成已中断，以下为未完成内容，不是完整方案。' and ((msg.get('meta') or {}).get('care_generation') or {}).get('queue_request_id') == first['id'])
            check('duplicate_stop_keeps_full_received_tail', msg.get('content') == 'SYNTH_PARTIAL_ONLY_BUFFERED_TAIL_RECEIVED_NOT_CHECKPOINTED')
            report['scenarios']['duplicate_stop'] = {'resident_id': stopped_resident['id'], 'queue': rows, 'poll_samples': samples, 'stop_http_statuses': [response.status_code for response in stops], 'usage': intervals}
            check('production_container_unchanged', guard.inspect('customer-care-preview')['Id'] == prod_id)
            report['status'] = 'passed'
        except Exception as error:
            report['status'] = 'failed'; report['error_type'] = type(error).__name__; report['error'] = str(error)[:160]
            raise
        finally:
            guard.dump(OUT, report)


asyncio.run(main())
print(json.dumps({'status': report['status'], 'checks': report['checks']}), flush=True)
