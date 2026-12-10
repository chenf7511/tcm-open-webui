#!/usr/bin/env bash
# Run isolated full-stack Desktop Chrome + Mobile/WeChat E2E regressions.
# Uses 100% synthetic SQLite data and deterministic local mock streaming;
# never touches production databases, real SMS gateways, or external LLM APIs.
set -euo pipefail

care_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$care_root"

app_python="${CARE_APP_PYTHON:-$care_root/.venv/bin/python}"
if [[ ! -x "$app_python" ]]; then
	echo "Missing full-stack Python venv with backend + playwright at: $app_python" >&2
	exit 1
fi

work_dir="${CARE_E2E_WORK_DIR:-$care_root/.private/cloud-e2e-run-$$}"
data_dir="$work_dir/data"
static_dir="$work_dir/static"
artifacts_dir="${CARE_E2E_ARTIFACTS_DIR:-$work_dir/artifacts}"
mkdir -p "$data_dir" "$static_dir" "$artifacts_dir"
chmod 700 "$work_dir" "$data_dir"

mock_port="${CARE_E2E_MOCK_PORT:-28292}"
backend_port="${CARE_E2E_BACKEND_PORT:-18080}"
frontend_port="${CARE_E2E_FRONTEND_PORT:-5174}"
secret_key="$("$app_python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
tiktoken_dir="${TIKTOKEN_CACHE_DIR:-$care_root/.cache/care-tiktoken}"

pids=()
cleanup() {
	for pid in "${pids[@]:-}"; do
		if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
			kill "$pid" 2>/dev/null || true
			wait "$pid" 2>/dev/null || true
		fi
	done
	if [[ "${CARE_E2E_KEEP_WORKDIR:-0}" != "1" && -z "${CARE_E2E_WORK_DIR:-}" ]]; then
		rm -rf "$work_dir"
	fi
}
trap cleanup EXIT INT TERM

export WEBUI_SECRET_KEY="$secret_key"
export DATA_DIR="$data_dir"
export STATIC_DIR="$static_dir"
export DATABASE_URL="sqlite:///$data_dir/webui.db"
export TIKTOKEN_CACHE_DIR="$tiktoken_dir"
export CARE_BRAND_NAME="岐元中医智能体"
export CARE_CLINICAL_PROMPT_VERSION="care-master-20261205-v8"
export OPENAI_API_BASE_URL="http://127.0.0.1:${mock_port}/v1"
export OPENAI_API_KEY="synthetic-only"
export RAG_EMBEDDING_ENGINE="openai"
export RAG_EMBEDDING_MODEL="synthetic-embedding"
export RAG_OPENAI_API_BASE_URL="http://127.0.0.1:${mock_port}/v1"
export RAG_OPENAI_API_KEY="synthetic-only"
export RAG_EMBEDDING_MODEL_AUTO_UPDATE="false"
export OFFLINE_MODE="true"
export ENABLE_OLLAMA_API="false"
export ENABLE_VERSION_UPDATE_CHECK="false"
export ENABLE_TITLE_GENERATION="false"
export ENABLE_FOLLOW_UP_GENERATION="false"
export ENABLE_TAGS_GENERATION="false"
export APP_BUILD_HASH="care-iteration-qa-20261210-cloud-e2e"
export WEBUI_BUILD_HASH="care-iteration-qa-20261210-cloud-e2e"
export CARE_PHONE_AUTH_ENABLED="1"
export CARE_PHONE_AUTH_PROVIDER="mock"
export CARE_PHONE_AUTH_TEST_ONLY="1"
export CARE_PHONE_AUTH_TEST_CODE="246810"
export CARE_SOURCE_CONTEXT_POLICY="v1"
export CARE_CONTEXT_BUDGET_POLICY="v1"
export CARE_CONTEXT_SOURCE_REDUCTION="v1"
export CARE_CONTEXT_MODEL_ID="eval-context-model"
export CARE_CONTEXT_WINDOW_TOKENS="262144"
export CARE_TRACE_ENABLED="true"
export CARE_TRACE_DIR="$data_dir/care_diagnostics"
export CARE_USAGE_ENABLED="true"
export CARE_USAGE_ENVIRONMENT="staging"
export CARE_USAGE_DEFAULT_CATEGORY="development_test"
export CORS_ALLOW_ORIGIN="http://127.0.0.1:${frontend_port};http://localhost:${frontend_port};http://127.0.0.1:${backend_port};http://localhost:${backend_port}"
export WEBUI_URL="http://127.0.0.1:${frontend_port}"
export CARE_PUBLIC_URL="http://127.0.0.1:${frontend_port}"

"$app_python" scripts/care-dev/seed_e2e_sandbox.py --overwrite >"$work_dir/seed.log"

"$app_python" scripts/care-dev/mock_stream_provider.py \
	--bind 127.0.0.1 --port "$mock_port" --root "$work_dir" \
	>"$work_dir/mock.log" 2>&1 &
pids+=("$!")

"$app_python" -m uvicorn open_webui.main:app \
	--app-dir backend --host 127.0.0.1 --port "$backend_port" \
	>"$work_dir/backend.log" 2>&1 &
pids+=("$!")

npm run crypto:verify >/dev/null
tail -f /dev/null | WEBUI_BACKEND_URL="http://127.0.0.1:${backend_port}" \
	./node_modules/.bin/vite dev --host 127.0.0.1 --port "$frontend_port" --strictPort \
	>"$work_dir/vite.log" 2>&1 &
pids+=("$!")

"$app_python" - "$backend_port" "$frontend_port" <<'PY'
import sys
import time
import urllib.request

backend_port, frontend_port = sys.argv[1], sys.argv[2]
for url in (
    f'http://127.0.0.1:{backend_port}/api/config',
    f'http://127.0.0.1:{frontend_port}/auth',
):
    deadline = time.time() + 60
    while True:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    break
        except Exception:
            if time.time() >= deadline:
                raise TimeoutError(f'Timed out waiting for {url}')
            time.sleep(0.5)
PY

"$app_python" test/care_cloud_browser_mobile_e2e.py \
	--base-url "http://127.0.0.1:${frontend_port}" \
	--manifest "$data_dir/sandbox-manifest.json" \
	--output "$artifacts_dir"
