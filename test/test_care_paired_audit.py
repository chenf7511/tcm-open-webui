"""Synthetic gzip/SQLite fixtures only; the audit must never initiate HTTP."""
from copy import deepcopy
from contextlib import closing
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('paired_audit', ROOT / 'evaluation/paired_baseline/audit.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class PairedAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.trace = self.root / 'diagnostics'; (self.trace / 'blobs').mkdir(parents=True)

    def blob(self, raw):
        raw = json.dumps(raw).encode() if isinstance(raw, dict) else raw
        digest = hashlib.sha256(raw).hexdigest()
        (self.trace / 'blobs' / (digest + '.gz')).write_bytes(gzip.compress(raw))
        return {'sha256': digest, 'bytes': len(raw), 'encoding': 'gzip'}

    def fixture(self, case=None, label='A'):
        case = case or audit.FIXTURES.cases()[0]
        resident = case['id'] + '-' + label
        arm = {'case_id': case['id'], 'arm': label, 'resident_id': resident, 'synthetic_only': True,
               'status': 'completed', 'build': 'synthetic-build', 'fixture_sha256': audit.FIXTURES.manifest()['sha256'],
               'turns': [], 'documents': [], 'diagnostics': [], 'all_receipts': [], 'seconds': 30.0}
        rows = []
        initial = '\n\n'.join('历史原文[' + item['id'] + ']：' + item['text'] for item in case['initial_sources'])
        schedule = [('conversation', turn) for turn in case['turns']] + [('intake', {}), ('wellness', {}), ('wellness', {})]
        for i, (kind, turn) in enumerate(schedule):
            task = ('paired_direct_' if label == 'A' else 'customer_care_') + kind
            if label == 'B' and kind == 'conversation': task = 'conversation'
            raw_usage = {'prompt_tokens': 100 + i, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 0}}
            normalized, _ = audit.USAGE.normalize_usage(raw_usage)
            price = {'version': 'synthetic', 'input_per_million': '2', 'cached_input_per_million': '.04', 'output_per_million': '8'}
            amount, _ = audit.USAGE.estimate(normalized, 'reported', price)
            row = {'id': resident + '-call-' + str(i), 'resident_id': resident, 'hospital_id': 'hospital-' + case['id'],
                   'chat_id': 'chat-' + resident, 'actor_id': 'operator', 'turn_id': str(i), 'queue_request_id': None,
                   'model': audit.MODEL, 'task': task, 'status': 'completed', 'environment': 'staging', 'build_hash': 'synthetic-build',
                   'provider': 'dashscope.aliyuncs.com', 'provider_request_id': 'req-' + resident + '-' + str(i),
                   'category': 'development_test', 'started_at': 1000.0 + i * 20, 'ended_at': 1010.0 + i * 20,
                   'estimated_nano_cny': amount, 'reserved_nano_cny': 999999, 'coverage': 'reported', 'http_status': 200,
                   'usage': json.dumps(normalized), 'price': json.dumps(price)}
            request = {'model': audit.MODEL, 'temperature': 0, 'enable_thinking': False,
                       'max_tokens': audit.CAPS[kind], 'stream': label == 'B' and kind == 'conversation',
                       'messages': [{'role': 'user', 'content': 'synthetic secret body must never reach report'}]}
            response = {'model': audit.MODEL, 'choices': [{'message': {'content': 'synthetic secret output'}, 'finish_reason': 'stop'}], 'usage': raw_usage}
            if request['stream']:
                response_raw = ('data: ' + json.dumps(response) + '\r\n\r\ndata: [DONE]\r\n\r\n').encode()
            else:
                response_raw = json.dumps(response).encode()
            span = {key: row[key] for key in ('resident_id', 'hospital_id', 'chat_id', 'actor_id', 'turn_id', 'queue_request_id', 'task', 'provider', 'provider_request_id')}
            span.update(id=resident + '-span-' + str(i), stage='provider', state='completed', capture_complete=True,
                        build_hash='synthetic-build',
                        created_at=row['started_at'] - .01, ended_at=row['ended_at'] - .01,
                        master_prompt={'version': audit.POLICY, 'present': label == 'B'},
                        request=self.blob(request), response=self.blob(response_raw))
            arm['diagnostics'].append(span); rows.append(row)
            if kind == 'conversation':
                arm['turns'].append({**turn, 'actual_user': (initial + '\n\n' if i == 0 else '') + turn['text'], 'receipts': [row]})
            else:
                arm['documents'].append({'kind': kind, 'status': 'ready', 'receipts': [row]})
        arm['all_receipts'] = deepcopy(rows)
        arm['cost_cny'] = sum(row['estimated_nano_cny'] for row in rows) / 1e9
        if label == 'B':
            arm['final_business_state'] = {'active_plan': {'adopted_body': case['adopted_body']},
                'tasks': [{'status': 'completed', 'response': {'body': case['turns'][8]['text']}}]}
        return arm, rows

    def run_arm(self, arm, rows):
        return audit.audit_arm(arm, rows, self.trace, hospital_id='hospital-' + arm['case_id'])

    def codes(self, result):
        return {error['code'] for error in result['errors']}

    def test_json_and_sse_success_match_exactly_and_report_contains_no_body(self):
        for label in ('A', 'B'):
            arm, rows = self.fixture(label=label)
            report = self.run_arm(arm, rows)
            self.assertTrue(report['ok'], report['errors'])
            self.assertEqual(report['matched_calls'], 15)
            self.assertNotIn('synthetic secret', json.dumps(report))
            self.assertEqual(report['known_estimated_nano_cny'], sum(row['estimated_nano_cny'] for row in rows))

    def test_length_filter_missing_finish_and_unterminated_sse_are_rejected(self):
        for reason in ('length', 'content_filter', None):
            arm, rows = self.fixture()
            raw = {'choices': [{'finish_reason': reason}], 'usage': {'prompt_tokens': 100, 'completion_tokens': 20}}
            arm['diagnostics'][0]['response'] = self.blob(raw)
            report = self.run_arm(arm, rows)
            self.assertIn('response_unfinished_or_filtered', self.codes(report))
        with self.assertRaisesRegex(audit.AuditError, 'not_terminated'):
            audit.response_metadata(b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\n')

    def test_corrupt_missing_and_wrong_length_blobs_fail_with_references_retained(self):
        for fault in ('sha', 'missing', 'size', 'gzip'):
            arm, rows = self.fixture()
            ref = arm['diagnostics'][0]['response']
            path = self.trace / 'blobs' / (ref['sha256'] + '.gz')
            if fault == 'sha': path.write_bytes(gzip.compress(b'x' * ref['bytes']))
            elif fault == 'missing': path.unlink()
            elif fault == 'gzip': path.write_bytes(b'not a gzip archive')
            else: ref['bytes'] += 1
            report = self.run_arm(arm, rows)
            self.assertFalse(report['ok'])
            self.assertEqual(report['provider_span_evidence'][0]['response']['sha256'], ref['sha256'])

    def test_unknown_unfinished_wrong_scope_and_changed_ledger_are_not_zero_cost_success(self):
        for key, value in (('estimated_nano_cny', None), ('status', 'started'), ('coverage', 'not_reported'),
                           ('category', 'customer'), ('resident_id', 'other'), ('ended_at', None), ('estimated_nano_cny', 1)):
            arm, rows = self.fixture(); rows = deepcopy(rows); rows[0][key] = value
            report = self.run_arm(arm, rows)
            self.assertFalse(report['ok'])
            self.assertIsNone(report['estimated_cny'])
            self.assertIn('arm_ledger_snapshot_mismatch', self.codes(report))

    def test_bad_parameters_or_source_pin_reject_real_request_despite_good_arm_metadata(self):
        for key, value in (('max_tokens', 6001), ('temperature', .2), ('enable_thinking', True), ('model', 'other')):
            arm, rows = self.fixture()
            request, _ = audit.read_blob(self.trace, arm['diagnostics'][0]['request'])
            data = json.loads(request); data[key] = value
            arm['diagnostics'][0]['request'] = self.blob(data)
            self.assertFalse(self.run_arm(arm, rows)['ok'])
        arm, rows = self.fixture(); arm['diagnostics'][0]['master_prompt']['version'] = 'other'
        self.assertIn('span_wrong_source_policy', self.codes(self.run_arm(arm, rows)))

    def test_usage_time_provider_identity_and_duplicate_span_cannot_match_arbitrarily(self):
        for fault in ('usage', 'time', 'provider_id', 'duplicate', 'missing', 'ambiguous'):
            arm, rows = self.fixture(); span = arm['diagnostics'][0]
            if fault == 'usage':
                span['response'] = self.blob({'choices': [{'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 999, 'completion_tokens': 20}})
            elif fault == 'time': span['ended_at'] += 20
            elif fault == 'provider_id': span['provider_request_id'] = 'wrong-request'
            elif fault == 'duplicate': arm['diagnostics'].append(deepcopy(span))
            elif fault == 'ambiguous':
                extra = deepcopy(rows[0]); extra['id'] = 'ambiguous'
                rows.append(extra); arm['all_receipts'].append(deepcopy(extra)); arm['turns'][0]['receipts'].append(deepcopy(extra))
                arm['cost_cny'] += extra['estimated_nano_cny'] / 1e9
            else: arm['diagnostics'].pop()
            self.assertFalse(self.run_arm(arm, rows)['ok'])

    def test_receipts_must_partition_every_workflow_step_without_reuse(self):
        arm, rows = self.fixture()
        arm['documents'][0]['receipts'] = arm['turns'][0]['receipts']
        self.assertIn('workflow_receipt_partition_mismatch', self.codes(self.run_arm(arm, rows)))

    def test_tool_call_is_completed_provider_step_but_not_a_final_reply(self):
        arm, rows = self.fixture()
        arm['diagnostics'][0]['response'] = self.blob({'choices': [{'finish_reason': 'tool_calls'}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 0}}})
        self.assertIn('workflow_step_has_no_final_stop', self.codes(self.run_arm(arm, rows)))

    def test_full_batch_read_only_db_and_immutable_source_artifacts(self):
        run = self.root / 'run'; run.mkdir()
        frozen = json.loads((ROOT / 'evaluation/paired_baseline/frozen.json').read_text(encoding='utf-8'))
        (run / 'frozen.json').write_text(json.dumps(frozen), encoding='utf-8')
        (run / 'runtime.json').write_text(json.dumps({'build': 'synthetic-build', 'runner_sha256': 'f'*64, 'max_tokens_by_task': audit.CAPS}))
        (run / 'setup.json').write_text(json.dumps({'organizations': {case['id']: 'hospital-' + case['id'] for case in audit.FIXTURES.cases()}}))
        all_rows = []
        for case in audit.FIXTURES.cases():
            for label in ('A', 'B'):
                arm, rows = self.fixture(case, label); all_rows.extend(rows)
                (run / (case['id'] + '-' + label + '.json')).write_text(json.dumps(arm), encoding='utf-8')
        db_path = self.root / 'usage.sqlite'
        with closing(sqlite3.connect(db_path)) as db, db:
            columns = list(all_rows[0])
            db.execute('CREATE TABLE calls(' + ','.join('"'+column+'"' for column in columns) + ')')
            db.executemany('INSERT INTO calls VALUES(' + ','.join('?' for _ in columns) + ')', [[row[column] for column in columns] for row in all_rows])
        before = {str(p): p.read_bytes() for p in [db_path, *run.glob('*.json')]}
        report, protected = audit.audit_run(run, db_path, self.trace)
        self.assertTrue(report['ok'], report['errors'] + [arm['errors'] for arm in report['arms'] if arm['errors']])
        self.assertEqual(report['observed_arms'], 16)
        self.assertEqual(report['totals']['matched_calls'], 240)
        self.assertIsNotNone(report['totals']['complete_run_estimated_cny'])
        self.assertEqual(before, {path: Path(path).read_bytes() for path in before})
        self.assertIn(db_path, protected)
        self.assertNotIn('synthetic secret', json.dumps(report))
        with closing(sqlite3.connect(db_path)) as db, db: db.execute('UPDATE calls SET estimated_nano_cny=100000000001 WHERE rowid=1')
        report, _ = audit.audit_run(run, db_path, self.trace)
        self.assertIn('shared_cumulative_budget_exceeded', self.codes(report))
        (run / 'sleep-shift-A.json').write_text('{"turns": [null]}')
        report, _ = audit.audit_run(run, db_path, self.trace)
        self.assertIn('invalid_arm_turns', self.codes(report))


if __name__ == '__main__':
    unittest.main()
