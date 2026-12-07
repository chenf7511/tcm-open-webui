"""Fixture integrity protects a fair scheduled comparison, not a clinical gold."""
import importlib.util
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import unittest

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'evaluation/paired_baseline'
spec = importlib.util.spec_from_file_location('paired_baseline_cases', DIRECTORY / 'cases.py')
cases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases)
with patch.dict(sys.modules, {'cases': cases}):
    run_spec = importlib.util.spec_from_file_location('paired_baseline_runner', DIRECTORY / 'run.py')
    runner = importlib.util.module_from_spec(run_spec)
    run_spec.loader.exec_module(runner)


class PairedBaselineTests(unittest.TestCase):
    def test_every_paid_step_requires_settled_priced_receipts(self):
        valid = {'status': 'completed', 'category': 'development_test', 'coverage': 'reported', 'estimated_nano_cny': 1}
        runner.require_settled([valid])
        for changes in ({'status': 'started'}, {'category': 'customer'}, {'coverage': 'not_reported'}, {'estimated_nano_cny': None}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                runner.require_settled([{**valid, **changes}])
        with self.assertRaises(RuntimeError):
            runner.require_settled([])

    def test_wrong_runtime_is_rejected_before_any_http_or_model_request(self):
        with patch.object(sys, 'argv', ['run.py', '--live-synthetic-only', '--run-id', 'guard-check']), patch.dict(os.environ, {
                'CARE_USAGE_TEST_BUDGET_CNY': '100', 'CARE_USAGE_DEFAULT_CATEGORY': 'development_test', 'APP_BUILD_HASH': 'production'}), \
                patch.object(runner.httpx, 'Client', side_effect=AssertionError('HTTP must not run')):
            with self.assertRaisesRegex(RuntimeError, 'Wrong QA runtime'):
                runner.main()

    def test_frozen_case_set_matches_manifest(self):
        self.assertEqual(cases.manifest(), json.loads((DIRECTORY / 'frozen.json').read_text(encoding='utf-8'))['fixtures'])

    def test_schedule_has_no_answer_dependent_or_future_fact_release(self):
        values = cases.cases()
        self.assertEqual(len(values), 8)
        ids = set()
        for value in values:
            self.assertTrue(value['synthetic_only'])
            self.assertEqual(len(value['turns']), 12)
            self.assertEqual(value['adoption_after_turn'], 8)
            self.assertIn(value['adopted_body'], value['turns'][7]['text'])
            for item in value['initial_sources'] + value['turns']:
                self.assertNotIn(item['id'], ids)
                ids.add(item['id'])
                self.assertTrue(item['text'].strip())
            self.assertTrue(all(t['role'] in ('doctor', 'nurse') for t in value['turns']))


if __name__ == '__main__':
    unittest.main()
