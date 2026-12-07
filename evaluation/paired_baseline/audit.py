"""Read-only engineering audit of saved paired runs, original blobs and QA ledger.

No HTTP, model calls, clinical scoring, source repairs or UsageStore initialization.
The report contains identifiers/parameters/counters and raw references, never text.
"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zlib

HERE = Path(__file__).resolve().parent
MODEL = 'deepseek-v4.1-flash-1017'
POLICY = 'care-master-20261205-v8'
CAPS = {'conversation': 6000, 'intake': 12000, 'wellness': 24000}
MAX_BLOB_BYTES = 64 * 1024 * 1024
BOUNDARIES = [
    'A model inputs omit authenticated doctor/nurse recorder identity; do not score recorder attribution as equal-information reasoning.',
    'This is an engineering audit, not clinical reliability or superiority scoring.',
    'Source v8 metadata is not proof that the A direct prompt contains the platform master prompt.',
    'Provider span metadata comes from saved arm diagnostics; raw blobs and the independent current QA ledger are cross-checked.',
    'Reference prices are estimates, not supplier invoices. No missing evidence is repaired.',
]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


USAGE = load_module('paired_audit_usage', HERE.parents[1] / 'backend/open_webui/utils/care_usage.py')
FIXTURES = load_module('paired_audit_cases', HERE / 'cases.py')


class AuditError(ValueError):
    pass


def require(value, code):
    if not value:
        raise AuditError(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_blob(trace_dir, reference):
    require(isinstance(reference, dict), 'missing_blob_reference')
    digest = reference.get('sha256', '')
    require(isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest), 'invalid_blob_sha')
    require(reference.get('encoding') == 'gzip', 'unsupported_blob_encoding')
    size = reference.get('bytes')
    require(type(size) is int and 0 <= size <= MAX_BLOB_BYTES, 'invalid_blob_length')
    path = Path(trace_dir) / 'blobs' / (digest + '.gz')
    require(path.is_file() and not path.is_symlink(), 'missing_or_symlink_blob')
    with gzip.open(path, 'rb') as stream:
        raw = stream.read(MAX_BLOB_BYTES + 1)
    require(len(raw) == size, 'blob_length_mismatch')
    require(hashlib.sha256(raw).hexdigest() == digest, 'blob_sha_mismatch')
    return raw, {'path': str(path.resolve()), 'sha256': digest, 'bytes': size, 'encoding': 'gzip'}


def arm_shape(arm):
    require(isinstance(arm, dict), 'invalid_arm_shape')
    for field in ('turns', 'documents', 'all_receipts', 'diagnostics'):
        values = arm.get(field)
        require(isinstance(values, list) and all(isinstance(value, dict) for value in values), 'invalid_arm_' + field)
    for step in arm['turns'] + arm['documents']:
        require(isinstance(step.get('receipts'), list) and all(isinstance(row, dict) and isinstance(row.get('id'), str)
                for row in step['receipts']), 'invalid_step_receipts')
    require(all(isinstance(row.get('id'), str) for row in arm['all_receipts']), 'invalid_all_receipt_ids')


def response_metadata(raw):
    """Only counters and termination metadata escape this parser."""
    text = raw.decode('utf-8')
    events, done = [], False
    if text.lstrip().startswith('{'):
        events = [json.loads(text)]
        transport = 'json'
        done = True  # JSON still requires an explicit successful finish reason.
    else:
        transport = 'sse'
        for block in re.split(r'\r?\n\r?\n', text):
            data = '\n'.join(line[5:].lstrip(' ') for line in block.splitlines() if line.startswith('data:'))
            if not data:
                continue
            if data.strip() == '[DONE]':
                done = True
            else:
                require(not done, 'sse_data_after_done')
                events.append(json.loads(data))
    counters, reasons, models = [], [], set()
    for event in events:
        require(isinstance(event, dict) and not event.get('error'), 'provider_error_response')
        if event.get('model'):
            models.add(event['model'])
        if event.get('usage') is not None:
            normalized, coverage = USAGE.normalize_usage(event['usage'])
            require(coverage == 'reported', 'response_usage_not_reported')
            counters.append(normalized)
        for choice in event.get('choices', []):
            if choice.get('finish_reason') is not None:
                reasons.append(choice['finish_reason'])
    require(done, 'response_not_terminated')
    require(reasons and all(reason in ('stop', 'tool_calls', 'function_call') for reason in reasons),
            'response_unfinished_or_filtered')
    require(counters and all(value == counters[0] for value in counters), 'response_usage_missing_or_conflicting')
    return {'transport': transport, 'finish_reasons': reasons, 'usage': counters[0], 'models': sorted(models)}


def task_kind(task):
    if task in ('conversation', 'paired_direct_conversation'):
        return 'conversation'
    for kind in ('intake', 'wellness'):
        if task in ('customer_care_' + kind, 'paired_direct_' + kind):
            return kind
    raise AuditError('unfrozen_provider_task')


def ledger_usage(row):
    value = json.loads(row['usage']) if isinstance(row['usage'], str) else row['usage']
    normalized, coverage = USAGE.normalize_usage(value)
    require(coverage == 'reported' and row.get('coverage') == 'reported', 'ledger_usage_not_reported')
    return normalized


def match_span(span, request, response, row, tolerance):
    if row.get('task') != span.get('task') or row.get('model') != request.get('model'):
        return False
    if response['usage'] != ledger_usage(row):
        return False
    for key in ('resident_id', 'hospital_id', 'chat_id', 'actor_id', 'turn_id', 'queue_request_id'):
        if span.get(key) != row.get(key):
            return False
    if span.get('provider') != row.get('provider'):
        return False
    if (span.get('provider_request_id') and row.get('provider_request_id')
            and span['provider_request_id'] != row['provider_request_id']):
        return False
    return (all(finite(value) for value in (span.get('created_at'), span.get('ended_at'), row.get('started_at'), row.get('ended_at')))
            and abs(span['created_at'] - row['started_at']) <= tolerance
            and abs(span['ended_at'] - row['ended_at']) <= tolerance)


def audit_arm(arm, rows, trace_dir, *, hospital_id, tolerance=5.0):
    errors, calls = [], []
    def fail(code, identifier=None):
        errors.append({'code': code, **({'id': identifier} if identifier else {})})
    if not arm.get('synthetic_only') or arm.get('status') != 'completed':
        fail('arm_not_completed_synthetic')
    if len(arm.get('turns', [])) != 12 or len(arm.get('documents', [])) != 3:
        fail('incomplete_workflow_count')
    if Counter(item.get('kind') for item in arm.get('documents', [])) != {'intake': 1, 'wellness': 2}:
        fail('unexpected_document_schedule')
    if any(item.get('status') != 'ready' for item in arm.get('documents', [])):
        fail('document_not_ready')
    exported = arm.get('all_receipts', [])
    by_id = {row['id']: row for row in rows}
    snapshot = {row['id']: row for row in exported}
    if len(by_id) != len(rows) or len(snapshot) != len(exported):
        fail('duplicate_receipt_id')
    if snapshot != by_id:
        fail('arm_ledger_snapshot_mismatch')
    step_receipts = [row for item in arm.get('turns', []) + arm.get('documents', []) for row in item.get('receipts', [])]
    if Counter(row.get('id') for row in step_receipts) != Counter(row['id'] for row in rows):
        fail('workflow_receipt_partition_mismatch')
    if any(row != by_id.get(row.get('id')) for row in step_receipts):
        fail('step_receipt_snapshot_mismatch')
    valid, total, totals = [], 0, Counter()
    for row in rows:
        try:
            require(row.get('resident_id') == arm.get('resident_id') and row.get('hospital_id') == hospital_id, 'ledger_wrong_scope')
            require(row.get('status') == 'completed' and row.get('category') == 'development_test', 'ledger_not_completed_test')
            require(type(row.get('estimated_nano_cny')) is int and row['estimated_nano_cny'] >= 0, 'ledger_unpriced')
            require(row.get('model') == MODEL and row.get('environment') == 'staging', 'ledger_wrong_runtime')
            require(row.get('build_hash') == arm.get('build'), 'ledger_build_mismatch')
            require(finite(row.get('started_at')) and finite(row.get('ended_at')) and row['ended_at'] >= row['started_at'], 'ledger_unfinished_time')
            require(row.get('http_status') == 200, 'ledger_http_not_success')
            normalized = ledger_usage(row)
            price = json.loads(row['price']) if isinstance(row.get('price'), str) else row.get('price')
            amount, _ = USAGE.estimate(normalized, 'reported', price)
            require(amount == row['estimated_nano_cny'], 'ledger_price_snapshot_mismatch')
            total += amount
            totals.update(normalized)
            valid.append(row)
        except (AuditError, ValueError, TypeError, KeyError, ArithmeticError) as error:
            fail(str(error) if isinstance(error, AuditError) else 'invalid_ledger_receipt', row.get('id'))
    spans = [span for span in arm.get('diagnostics', []) if span.get('stage') == 'provider']
    ids = [span.get('id') for span in spans]
    if len(set(ids)) != len(ids):
        fail('duplicate_provider_span')
    used = set()
    for span in spans:
        try:
            require(span.get('resident_id') == arm.get('resident_id') and span.get('hospital_id') == hospital_id, 'span_wrong_scope')
            require(span.get('state') == 'completed' and span.get('capture_complete') is True, 'span_not_complete')
            require(span.get('build_hash') == arm.get('build'), 'span_build_mismatch')
            require(finite(span.get('created_at')) and finite(span.get('ended_at')) and span['ended_at'] >= span['created_at'], 'span_unfinished_time')
            raw_request, request_ref = read_blob(trace_dir, span.get('request'))
            raw_response, response_ref = read_blob(trace_dir, span.get('response'))
            request = json.loads(raw_request)
            kind = task_kind(span.get('task'))
            require(request.get('model') == MODEL, 'request_wrong_model')
            require(type(request.get('temperature')) in (int, float) and request['temperature'] == 0, 'request_wrong_temperature')
            require(request.get('enable_thinking') is False, 'request_wrong_thinking')
            cap = request.get('max_completion_tokens', request.get('max_tokens'))
            require(type(cap) is int and cap == CAPS[kind], 'request_wrong_output_capacity')
            require(request.get('n', 1) == 1, 'request_multiple_choices')
            response = response_metadata(raw_response)
            require(not response['models'] or response['models'] == [MODEL], 'response_wrong_model')
            require(isinstance(span.get('master_prompt'), dict), 'span_source_policy_missing')
            pin = span['master_prompt'].get('version')
            require(pin == POLICY, 'span_wrong_source_policy')
            candidates = [row for row in valid if row['id'] not in used and match_span(span, request, response, row, tolerance)]
            require(len(candidates) == 1, 'provider_ledger_match_missing_or_ambiguous')
            row = candidates[0]; used.add(row['id'])
            calls.append({'span_id': span['id'], 'receipt_id': row['id'], 'task': row['task'], 'model': request['model'],
                'source_v8_pin': pin, 'master_prompt_present': (span.get('master_prompt') or {}).get('present'),
                'parameters': {'temperature': request['temperature'], 'enable_thinking': request['enable_thinking'],
                               'max_tokens': cap, 'stream': request.get('stream', False)},
                'request': request_ref, 'response': response_ref, **response,
                'estimated_nano_cny': row['estimated_nano_cny'], 'started_at': row['started_at'],
                'ended_at': row['ended_at'], 'provider_seconds': row['ended_at'] - row['started_at']})
        except (AuditError, OSError, ValueError, TypeError, KeyError, EOFError, zlib.error) as error:
            fail(str(error) if isinstance(error, AuditError) else 'invalid_provider_blob_or_metadata', span.get('id'))
    if used != set(by_id) or len(spans) != len(rows):
        fail('provider_ledger_not_one_to_one')
    matched = {call['receipt_id']: call for call in calls}
    for step in arm.get('turns', []) + arm.get('documents', []):
        candidates = [by_id.get(row.get('id')) for row in step.get('receipts', [])]
        candidates = [row for row in candidates if row and finite(row.get('ended_at'))]
        last = max(candidates, key=lambda row: row['ended_at'], default=None)
        if not last or matched.get(last['id'], {}).get('finish_reasons') != ['stop']:
            fail('workflow_step_has_no_final_stop')
    if not rows:
        fail('no_paid_call_evidence')
    if not finite(arm.get('cost_cny')) or arm['cost_cny'] < 0:
        fail('arm_cost_missing')
    elif len(valid) == len(rows) and abs(arm['cost_cny'] - total / 1e9) > 1e-8:
        fail('arm_cost_mismatch')
    if not finite(arm.get('seconds')) or arm['seconds'] < 0:
        fail('arm_workflow_time_missing')
    return {'case_id': arm.get('case_id'), 'arm': arm.get('arm'), 'resident_id': arm.get('resident_id'),
            'hospital_id': hospital_id, 'build': arm.get('build'), 'source_v8_pin': POLICY,
            'fixture_sha256': arm.get('fixture_sha256'), 'ok': not errors, 'errors': errors,
            'ledger_calls': len(rows), 'matched_calls': len(calls), 'calls': calls,
            'known_estimated_nano_cny': total, 'estimated_cny': total / 1e9 if len(valid) == len(rows) else None,
            'normalized_usage': dict(totals), 'observed_workflow_seconds': arm.get('seconds'),
            'summed_provider_seconds': sum(call['provider_seconds'] for call in calls),
            'provider_span_evidence': [{'span_id': span.get('id'), 'request':
                {key: (span.get('request') if isinstance(span.get('request'), dict) else {}).get(key) for key in ('sha256', 'bytes', 'encoding')},
                'response': {key: (span.get('response') if isinstance(span.get('response'), dict) else {}).get(key) for key in ('sha256', 'bytes', 'encoding')}} for span in spans]}


def audit_run(run_dir, usage_db, trace_dir, *, tolerance=5.0):
    run_dir, usage_db, trace_dir = Path(run_dir).resolve(), Path(usage_db).resolve(), Path(trace_dir).resolve()
    errors, results, protected = [], [], {run_dir / name for name in ('frozen.json', 'runtime.json', 'setup.json', 'summary.json')}
    frozen = json.loads((run_dir / 'frozen.json').read_text(encoding='utf-8'))
    runtime = json.loads((run_dir / 'runtime.json').read_text(encoding='utf-8'))
    setup = json.loads((run_dir / 'setup.json').read_text(encoding='utf-8'))
    expected = FIXTURES.cases()
    if (frozen.get('fixtures') != FIXTURES.manifest() or frozen.get('model') != MODEL
            or frozen.get('policy') != POLICY or frozen.get('max_tokens_by_task') != CAPS
            or frozen.get('temperature') != 0 or frozen.get('enable_thinking') is not False
            or frozen.get('qa_cumulative_limit_cny') != '100' or frozen.get('future_arm_c') is not False
            or frozen.get('direct_system_sha256') != hashlib.sha256((HERE / 'direct-system.txt').read_bytes()).hexdigest()):
        errors.append({'code': 'frozen_protocol_mismatch'})
    if runtime.get('max_tokens_by_task') != CAPS:
        errors.append({'code': 'runtime_capacity_mismatch'})
    source = []
    for case in expected:
        for label in ('A', 'B'):
            path = run_dir / (case['id'] + '-' + label + '.json'); protected.add(path)
            try:
                raw = path.read_bytes(); arm = json.loads(raw)
                arm_shape(arm)
                require(arm.get('case_id') == case['id'] and arm.get('arm') == label, 'arm_identity_mismatch')
                require(arm.get('fixture_sha256') == FIXTURES.manifest()['sha256'], 'arm_fixture_mismatch')
                require(arm.get('build') == runtime.get('build'), 'arm_build_mismatch')
                require(arm.get('resident_id') and setup.get('organizations', {}).get(case['id']), 'arm_setup_missing')
                require([turn.get('id') for turn in arm.get('turns', [])] == [turn['id'] for turn in case['turns']], 'arm_turn_schedule_mismatch')
                initial = '\n\n'.join('历史原文[' + item['id'] + ']：' + item['text'] for item in case['initial_sources'])
                require(all(turn.get('actual_user') == (initial + '\n\n' if i == 0 else '') + case['turns'][i]['text']
                            and turn.get('role') == case['turns'][i]['role'] for i, turn in enumerate(arm['turns'])), 'arm_material_mismatch')
                if label == 'B':
                    state = arm.get('final_business_state', {})
                    require((state.get('active_plan') or {}).get('adopted_body') == case['adopted_body'], 'adoption_original_mismatch')
                    require(any(task.get('status') == 'completed' and (task.get('response') or {}).get('body') == case['turns'][8]['text']
                                for task in state.get('tasks', [])), 'followup_original_missing')
                source.append((arm, {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}, setup['organizations'][case['id']]))
            except (AuditError, OSError, ValueError, TypeError, KeyError) as error:
                errors.append({'code': str(error) if isinstance(error, AuditError) else 'missing_or_invalid_arm_file',
                               'case_id': case['id'], 'arm': label, 'path': str(path)})
    residents = [arm['resident_id'] for arm, _, _ in source]
    if len(residents) != len(set(residents)):
        errors.append({'code': 'resident_reused_between_arms'})
    rows_by_resident = {}
    with closing(sqlite3.connect(usage_db.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
        for resident in residents:
            rows_by_resident[resident] = [dict(row) for row in db.execute('SELECT * FROM calls WHERE resident_id=? ORDER BY started_at,id', (resident,))]
        cumulative = db.execute('SELECT COALESCE(SUM(COALESCE(estimated_nano_cny,reserved_nano_cny)),0) FROM calls').fetchone()[0]
    if cumulative > 100 * 10**9:
        errors.append({'code': 'shared_cumulative_budget_exceeded'})
    for arm, reference, hospital in source:
        result = audit_arm(arm, rows_by_resident[arm['resident_id']], trace_dir, hospital_id=hospital, tolerance=tolerance)
        result['source_arm'] = reference
        results.append(result)
    total_usage = Counter()
    for result in results:
        total_usage.update(result['normalized_usage'])
    passed = not errors and len(results) == 16 and all(arm['ok'] for arm in results)
    return {'format': 1, 'audit': 'paired_engineering_only', 'created_at': datetime.now(timezone.utc).isoformat(),
            'ok': passed,
            'errors': errors, 'arms': results, 'expected_arms': 16, 'observed_arms': len(results),
            'source_paths': {'run_dir': str(run_dir), 'usage_db_read_only': str(usage_db), 'trace_dir': str(trace_dir)},
            'runtime': {'build': runtime.get('build'), 'runner_sha256': runtime.get('runner_sha256')},
            'audit_sources': {'auditor_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                              'usage_implementation_sha256': hashlib.sha256(Path(USAGE.__file__).read_bytes()).hexdigest()},
            'source_v8_pin': frozen.get('policy'), 'matching_time_tolerance_seconds': tolerance,
            'ledger_selected_rows_sha256': hashlib.sha256(canonical(rows_by_resident)).hexdigest(),
            'totals': {'ledger_calls': sum(result['ledger_calls'] for result in results),
                       'matched_calls': sum(result['matched_calls'] for result in results),
                       'normalized_usage_from_valid_receipts': dict(total_usage),
                       'known_run_estimated_cny': sum(result['known_estimated_nano_cny'] for result in results) / 1e9,
                       'complete_run_estimated_cny': sum(result['known_estimated_nano_cny'] for result in results) / 1e9 if passed else None,
                       'summed_provider_seconds': sum(result['summed_provider_seconds'] for result in results)},
            'shared_cumulative_estimated_or_reserved_cny': cumulative / 1e9,
            'boundaries': BOUNDARIES}, protected | {usage_db}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--usage-db', type=Path, required=True)
    parser.add_argument('--trace-dir', type=Path, default=None)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--time-tolerance-seconds', type=float, default=5.0)
    args = parser.parse_args()
    try:
        require(math.isfinite(args.time_tolerance_seconds) and 0 <= args.time_tolerance_seconds <= 30, 'invalid_time_tolerance')
        trace = args.trace_dir or Path(os.getenv('CARE_TRACE_DIR', str(args.usage_db.parent.parent / 'care_diagnostics')))
        report, protected = audit_run(args.run_dir, args.usage_db, trace, tolerance=args.time_tolerance_seconds)
        output = args.output.resolve()
        require(output not in protected and not output.exists(), 'output_exists_or_is_source')
        # No overwrite publication, even if another audit starts concurrently.
        descriptor, temporary = tempfile.mkstemp(prefix='.paired-audit-', dir=output.parent)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                os.chmod(temporary, 0o600); stream.write(canonical(report)); stream.flush(); os.fsync(stream.fileno())
            os.link(temporary, output)
        finally:
            Path(temporary).unlink(missing_ok=True)
        print(json.dumps({'ok': report['ok'], 'observed_arms': report['observed_arms'],
                          'error_count': len(report['errors']) + sum(len(arm['errors']) for arm in report['arms']),
                          'report': str(output)}))
        return 0 if report['ok'] else 1
    except (AuditError, OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        print(json.dumps({'ok': False, 'error': str(error) if isinstance(error, AuditError) else type(error).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
