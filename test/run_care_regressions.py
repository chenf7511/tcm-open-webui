"""Run care regressions without loading the full RAG/model application stack.

Prepare the verified public tokenizer first. No model credentials are needed.
CI rejects skipped tests rather than reporting partial coverage as a full pass.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'deploy'))
from care_tokenizer_cache import NAME, SHA256


def main():
    if sqlite3.sqlite_version_info < (3, 35, 0):
        raise RuntimeError('Care schema regressions require SQLite >= 3.35 (use the standalone runtime image)')
    cache = Path(os.environ['TIKTOKEN_CACHE_DIR']) / NAME
    if not cache.is_file() or hashlib.sha256(cache.read_bytes()).hexdigest() != SHA256:
        raise RuntimeError('Prepare the verified public tokenizer cache before the offline test stage')
    with tempfile.TemporaryDirectory(prefix='care-regression-') as data:
        os.environ['DATA_DIR'] = data
        os.environ['CARE_CLINICAL_PROMPT_VERSION'] = 'care-master-20261205-v8'
        suite = unittest.defaultTestLoader.discover(str(ROOT / 'test'), pattern='test_care*.py')
        if suite.countTestCases() == 0:
            raise RuntimeError('No care regressions discovered')
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    report = {'run': result.testsRun, 'failures': len(result.failures),
              'errors': len(result.errors), 'skipped': len(result.skipped),
              'model_calls': 0, 'scope': 'care_unit_and_sqlite_regression'}
    print(json.dumps(report), flush=True)
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)


if __name__ == '__main__':
    main()
