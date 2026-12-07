"""Explicitly opted-in fictional A/B through one existing metered QA service.

Run inside the labelled QA container. Never call suppliers directly. Evidence is
append-only per case/arm; a failure requires a new run ID, not silent retries.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4

import httpx
from cases import cases, manifest

HERE = Path(__file__).resolve().parent
DATA = Path('/app/backend/data')
MODEL = 'deepseek-v4.1-flash-1017'
CAPS = {'conversation': 6000, 'intake': 12000, 'wellness': 24000}
PRINT = threading.Lock()


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def save(path, value):
    temporary = path.with_suffix('.partial')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.chmod(0o600)
    temporary.replace(path)


def receipts(resident_id):
    with sqlite3.connect(DATA / 'care_usage/usage.sqlite') as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute('SELECT * FROM calls WHERE resident_id=? ORDER BY started_at,id', (resident_id,))]


def visible(message):
    return message.get('content') or '\n'.join(part.get('text', '') for item in message.get('output', [])
                                            for part in item.get('content', []) if isinstance(part, dict))


def require_settled(rows):
    require(rows and all(row['status'] == 'completed' and row['category'] == 'development_test'
                         and row['estimated_nano_cny'] is not None and row['coverage'] == 'reported'
                         for row in rows), 'Incomplete or unpriced paid invocation')


def run_arm(case, arm, fixture, hospital, output, reference, *, resume=None):
    path = output / (case['id'] + '-' + arm + '.json')
    require(not path.exists(), 'Prior evidence exists; choose a new run ID')
    headers = {role: {**fixture['headers'][role], 'X-Care-Hospital-ID': hospital} for role in ('admin', 'doctor', 'nurse')}
    result = {'synthetic_only': True, 'case_id': case['id'], 'arm': arm, 'status': 'running',
              'fixture_sha256': manifest()['sha256'], 'build': os.environ['APP_BUILD_HASH'], 'turns': [], 'documents': []}
    if resume:
        require(arm == 'B' and resume['fixture_sha256'] == manifest()['sha256'], 'Unsupported continuation')
        result['continuation'] = {key: resume[key] for key in ('original_file_sha256', 'prior_wait_seconds', 'original_request_id')}
    started_all = time.time()
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=240, trust_env=False) as client:
        def api(method, path, body=None, role='doctor'):
            response = client.request(method, path, headers=headers[role], json=body)
            require(response.is_success, 'QA API ' + path + ' returned ' + str(response.status_code))
            return response.json()
        resident = resume['resident'] if resume else api('POST', '/api/v1/hospital/residents', {
            'name': '纯虚构对照-' + case['id'] + '-' + arm, 'number': 'PAIR-' + uuid4().hex[:12]})['resident']
        result['resident_id'] = resident['id']
        care = '/api/v1/hospital/care/' + resident['id']
        chat_path = '/api/v1/chats/' + resident['chat_id']
        if not resume:
            api('POST', care + '/start', {})
        def state():
            return api('GET', care)
        def history():
            return api('GET', chat_path)['chat']['history']
        def wait(role='doctor'):
            answered = set()
            for _ in range(900):
                queue = api('GET', care + '/requests')
                require(sum(row['status'] == 'running' for row in queue['active']) <= 1, 'Concurrent same-archive execution')
                if any(row['status'] == 'waiting_approval' for row in queue['active']):
                    h = history(); message = h['messages'][h['currentId']]
                    calls = [call for call in message.get('output', []) if call.get('type') == 'function_call'
                             and call.get('status') in ('pending', 'requires_approval', 'queued')]
                    require(calls and all(call.get('name') == 'ask_user' for call in calls), 'Unapproved side-effect tool refused')
                    for call in calls:
                        call_id = call.get('call_id') or call['id']
                        require(call_id not in answered and len(answered) < 3, 'Bounded fictional card replies exceeded')
                        arguments = call.get('arguments') or {}
                        arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
                        answers = {question['id']: '请先按已提供的原文和既有目标给出可讨论草稿；尚未提供的情况保持未知，之后再补。'
                                   for question in arguments['questions']}
                        api('POST', chat_path + '/messages/' + h['currentId'] + '/resolve',
                            {'call_id': call_id, 'action': 'answer', 'answers': answers}, role)
                        answered.add(call_id)
                        result.setdefault('card_interactions', []).append({'call_id': call_id, 'answers': answers,
                                                                         'new_clinical_facts': False})
                        save(path, result)
                if not queue['active']:
                    require(all(row['status'] == 'completed' for row in queue['items']), 'Failed durable request')
                    return
                time.sleep(.4)
            raise TimeoutError('QA queue did not settle')
        system = (HERE / 'direct-system.txt').read_text(encoding='utf-8') + '\n共同方法论参考：\n' + reference
        conversation = [{'role': 'system', 'content': system}]
        initial = '\n\n'.join('历史原文[' + item['id'] + ']：' + item['text'] for item in case['initial_sources'])
        def direct(text, task, remember):
            messages = conversation + [{'role': 'user', 'content': text}]
            response = api('POST', '/openai/chat/completions', {
                'model': MODEL, 'stream': False, 'temperature': 0, 'enable_thinking': False,
                'max_tokens': CAPS[task.removeprefix('paired_direct_')],
                'messages': messages, 'metadata': {'chat_id': resident['chat_id'], 'task': task,
                    'care_context_inventory': {'synthetic_only': True, 'paired_case': case['id'], 'arm': arm}}})
            answer = response['choices'][0]['message'].get('content') or ''
            result.setdefault('direct_response_metadata', []).append({
                'id': response.get('id'), 'task': task, 'usage': response.get('usage'),
                'finish_reason': response['choices'][0].get('finish_reason')})
            save(path, result)
            require(response['choices'][0].get('finish_reason') == 'stop', 'Direct model did not finish normally')
            require(answer.strip(), 'No direct-model visible answer')
            if remember:
                conversation.extend([messages[-1], {'role': 'assistant', 'content': answer}])
            return answer
        def exchange(turn):
            text = (initial + '\n\n' if turn['id'].endswith('-turn-1') else '') + turn['text']
            began = time.time(); continuing = bool(resume and not result['turns'])
            before = set() if continuing else {row['id'] for row in receipts(resident['id'])}
            if arm == 'A':
                answer = direct(text, 'paired_direct_conversation', True)
            else:
                h = history(); parent = h['currentId']; user_id, reply_id = str(uuid4()), str(uuid4())
                if continuing:
                    reply_id = resume['reply_id']
                else:
                    api('POST', '/api/chat/completions', {'model': MODEL, 'stream': True, 'chat_id': resident['chat_id'],
                    'session_id': 'paired-' + turn['role'], 'parent_id': parent, 'id': reply_id,
                    'user_message': {'id': user_id, 'role': 'user', 'content': text, 'parentId': parent,
                                     'timestamp': int(began), 'files': []},
                    'messages': [{'role': 'user', 'content': text}],
                    'features': {'native_tools': True, 'memory': False},
                        'params': {'temperature': 0, 'enable_thinking': False, 'max_tokens': CAPS['conversation']}}, turn['role'])
                wait(turn['role']); h = history(); answer = visible(h['messages'][reply_id])
                require(answer.strip(), 'No platform visible final answer')
            rows = [row for row in receipts(resident['id']) if row['id'] not in before]
            require_settled(rows)
            result['turns'].append({**turn, 'actual_user': text, 'assistant': answer,
                                    'seconds': round(time.time() - began, 3), 'receipts': rows})
            save(path, result)
            with PRINT:
                print(json.dumps({'case': case['id'], 'arm': arm, 'turn': len(result['turns']), 'calls': len(rows)}), flush=True)
        def document(kind):
            began = time.time(); before = {row['id'] for row in receipts(resident['id'])}
            if arm == 'A':
                task = ('请根据截至目前的全部原文与对话，整理本次专业问询记录，保留未知和冲突。' if kind == 'intake' else
                        '请根据截至目前的全部资料，生成供医护审阅的正式中西医分析、可执行康养与治疗辅助草稿，保留真实采用和执行状态。')
                value = {'kind': kind, 'status': 'ready', 'body': direct(task, 'paired_direct_' + kind, False)}
            else:
                value = api('POST', care + '/documents', {'kind': kind})
                wait(); value = next(row for row in state()['documents'] if row['id'] == value['id'])
                require(value['status'] == 'ready' and value['body'].strip(), 'No ready platform document')
            value['seconds'] = round(time.time() - began, 3)
            value['receipts'] = [row for row in receipts(resident['id']) if row['id'] not in before]
            require_settled(value['receipts'])
            result['documents'].append(value); save(path, result)
            return value
        try:
            for number, turn in enumerate(case['turns'], 1):
                exchange(turn)
                if number == 6:
                    document('intake')
                if number == 8:
                    plan = document('wellness')
                    if arm == 'B':
                        api('POST', care + '/documents/' + plan['id'] + '/adopt', {
                            'body': case['adopted_body'], 'reviewed': True,
                            'followup_at': (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
                            'question': '记录实际执行和未完成事项；未观察到的疗效保持未知。'})
                        require(state()['active_plan']['adopted_body'] == case['adopted_body'], 'Adoption original mismatch')
                if number == 9 and arm == 'B':
                    task = next(row for row in state()['tasks'] if row['status'] == 'pending')
                    api('POST', care + '/tasks/' + task['id'], {'revision': task['revision'],
                        'action': 'respond', 'response': turn['text']}, 'nurse')
            document('wellness')
            result['status'] = 'completed'
        except Exception as error:
            result.update(status='failed', error_type=type(error).__name__, error=str(error)[:600])
        result['all_receipts'] = receipts(resident['id'])
        result['seconds'] = round(time.time() - started_all, 3)
        try:
            require_settled(result['all_receipts'])
            result['cost_cny'] = sum(row['estimated_nano_cny'] for row in result['all_receipts']) / 1e9
        except RuntimeError:
            result.update(status='failed', cost_cny=None, accounting_error='Unsettled invocation; cost is unknown')
        if arm == 'B':
            result['final_business_state'] = state()
        result['diagnostics'] = api('GET', care + '/diagnostics?limit=1000', role='admin')['records']
        for span in result['diagnostics']:
            if span.get('stage') == 'provider' and span.get('request'):
                span['actual_request'] = api('GET', care + '/diagnostics/' + span['id'] + '/request', role='admin')
        save(path, result)
        return {key: result[key] for key in ('case_id', 'arm', 'status', 'seconds', 'cost_cny')}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-synthetic-only', action='store_true', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--cases', default=','.join(c['id'] for c in cases()))
    parser.add_argument('--workers', type=int, default=2)
    args = parser.parse_args()
    require(re.fullmatch('[a-z0-9-]{1,48}', args.run_id), 'Invalid run ID')
    require(1 <= args.workers <= 2, 'At most two independent fictional cases')
    require(os.getenv('CARE_USAGE_TEST_BUDGET_CNY') == '100' and os.getenv('CARE_USAGE_DEFAULT_CATEGORY') == 'development_test',
            'Existing shared test budget/accounting required')
    require(os.getenv('APP_BUILD_HASH', '').startswith('care-iteration-qa-20261206-config-baseline-'), 'Wrong QA runtime')
    require(os.getenv('CARE_CONTEXT_CURRENT_MATERIAL_READER', '') == '', 'Unreleased candidate refused')
    frozen = json.loads((HERE / 'frozen.json').read_text())
    require(frozen['fixtures'] == manifest(), 'Frozen inputs changed')
    require(frozen['max_tokens_by_task'] == CAPS, 'Task output capacities changed')
    require(hashlib.sha256((HERE / 'direct-system.txt').read_bytes()).hexdigest() == frozen['direct_system_sha256'], 'Direct system changed')
    fixture = json.loads((DATA / 'iteration-fixture.json').read_text())
    from open_webui.utils.care_prompts import methodology_context, selected_system
    require(selected_system()['version'] == frozen['policy'], 'Clinical policy mismatch')
    selected = [case for case in cases() if case['id'] in args.cases.split(',')]
    require(len(selected) == len(args.cases.split(',')), 'Unknown or repeated case')
    output = DATA / 'paired-baseline' / args.run_id
    require(not output.exists(), 'Run ID already used')
    output.mkdir(parents=True, mode=0o700)
    save(output / 'frozen.json', frozen)
    save(output / 'runtime.json', {'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                  'build': os.environ['APP_BUILD_HASH'], 'max_tokens_by_task': CAPS})
    # Preserve the exact executable alongside its hash before the first call.
    (output / 'runner.py').write_bytes(Path(__file__).read_bytes())
    (output / 'runner.py').chmod(0o600)
    organizations = {}
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=30, trust_env=False) as client:
        for case in selected:
            headers = fixture['headers']['admin']
            revision = client.get('/api/v1/care-platform/overview', headers=headers).raise_for_status().json()['revision']
            group = client.post('/api/v1/care-platform/organizations', headers=headers, json={
                'revision': revision, 'name': '纯虚构对照-' + args.run_id + '-' + case['id']}).raise_for_status().json()['id']
            organizations[case['id']] = group
            # Explicit fixture model selection; clinical operations below all use
            # HTTP. Organization creation itself follows the current admin API.
            with sqlite3.connect(DATA / 'webui.db') as db:
                db.execute('UPDATE care_hospital_workspace SET model_id=? WHERE id=?', (MODEL, group))
                db.commit()
        # Complete all membership changes before any concurrent inference. The
        # real admin API rotates sessions; refresh each fictional operator once.
        accounts = json.loads(Path('/tmp/iteration-qa-accounts.json').read_text())
        for role in ('doctor', 'nurse'):
            current = client.get('/api/v1/care-platform/overview', headers=headers).raise_for_status().json()
            account = next(row for row in current['users'] if row['id'] == fixture['users'][role])
            payload = {key: account[key] for key in ('name', 'status', 'is_platform_admin', 'expert_hospital_ids', 'maintainer_hospital_ids')}
            payload.update(revision=current['revision'], hospital_ids=list(dict.fromkeys(account['hospital_ids'] + list(organizations.values()))))
            client.put('/api/v1/care-platform/accounts/' + account['id'], headers=headers, json=payload).raise_for_status()
            signed = client.post('/api/v1/auths/signin', json={
                'email': account['email'], 'password': accounts[role]}).raise_for_status().json()
            fixture['headers'][role] = {'Authorization': 'Bearer ' + signed['token']}
    save(output / 'setup.json', {'synthetic_only': True, 'organizations': organizations, 'model_calls': 0})
    def paired(index_case):
        index, case = index_case
        group = organizations[case['id']]
        order = ('A', 'B') if index % 2 == 0 else ('B', 'A')
        values = []
        for arm in order:
            try:
                values.append(run_arm(case, arm, fixture, group, output, methodology_context()))
            except Exception as error:
                failure = {'case_id': case['id'], 'arm': arm, 'status': 'runner_failed',
                           'error_type': type(error).__name__, 'error': str(error)[:600]}
                save(output / (case['id'] + '-' + arm + '-runner-failure.json'), failure)
                values.append(failure)
        return values
    with ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(paired, [(cases().index(case), case) for case in selected]))
    save(output / 'summary.json', {'synthetic_only': True, 'results': results})
    print(json.dumps({'synthetic_only': True, 'results': results}), flush=True)
    require(all(row['status'] == 'completed' for pair in results for row in pair), 'Failed arms retained')


if __name__ == '__main__':
    main()
