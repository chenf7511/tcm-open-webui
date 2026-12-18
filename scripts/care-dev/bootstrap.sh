#!/usr/bin/env bash
# Prepare only the isolated engineering tests; no production data or credentials.
set -euo pipefail
care_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$care_root"
care_python="${CARE_DEV_PYTHON:-python3.11}"
"$care_python" -c 'import sqlite3,sys; assert sys.version_info[:2] == (3,11), "Use Python 3.11"; assert sqlite3.sqlite_version_info >= (3,35,0), "Use SQLite >= 3.35"'
"$care_python" -m venv .venv-care-test
.venv-care-test/bin/python -m pip install --disable-pip-version-check -r test/care-requirements.lock
export TIKTOKEN_CACHE_DIR="$care_root/.cache/care-tiktoken"
mkdir -p "$TIKTOKEN_CACHE_DIR"
PYTHONPATH=deploy .venv-care-test/bin/python -c 'import os; from care_tokenizer_cache import ensure_cache; ensure_cache(os.environ["TIKTOKEN_CACHE_DIR"])'
printf '%s\n' 'Cloud test environment ready.' 'Run: TIKTOKEN_CACHE_DIR="$PWD/.cache/care-tiktoken" .venv-care-test/bin/python test/run_care_regressions.py'
