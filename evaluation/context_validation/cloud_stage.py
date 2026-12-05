"""Stage a new synthetic-only, loopback QA backend. No production mounts."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
from urllib.parse import urlsplit, urlunsplit

ROOT = Path('/root/care-context-qa-20261205')
NAME = 'care-context-qa-20261205'
NETWORK = 'hospital-platform-evaluation_default'
IMAGE = 'sha256:ac84352b677ab62ebcd82b0c514eb285020c68389b1cd81f9672de10dd87cec6'
DB = 'care_context_qa_20261205'


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def inspect(name):
    return json.loads(run('docker', 'inspect', name))[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--start-synthetic-qa', action='store_true', required=True)
    parser.parse_args()
    assert ROOT.resolve() == Path('/root/care-context-qa-20261205') and not ROOT.is_symlink()
    assert (ROOT / 'source/open_webui/main.py').is_file()
    before = {n: inspect(n)['Id'] for n in ['customer-care-preview', 'hospital-eval-pgvector']}
    assert inspect('customer-care-preview')['State']['Running']
    assert NAME not in run('docker', 'ps', '-a', '--format', '{{.Names}}').splitlines(), 'QA already exists; inspect before replacing'
    original = inspect('care-platform-qa-20261204')
    original_env = dict(v.split('=', 1) for v in original['Config']['Env'])
    database_url = urlsplit(original_env['PGVECTOR_DB_URL'])
    assert database_url.hostname == 'vectordb'
    vector = inspect('hospital-eval-pgvector')
    pg_env = dict(v.split('=', 1) for v in vector['Config']['Env'])
    pg_user = pg_env.get('POSTGRES_USER', 'postgres')
    exists = run('docker', 'exec', 'hospital-eval-pgvector', 'psql', '-U', pg_user, '-d', 'postgres', '-tAc',
                 "SELECT 1 FROM pg_database WHERE datname='" + DB + "'")
    if not exists:
        run('docker', 'exec', 'hospital-eval-pgvector', 'psql', '-U', pg_user, '-d', 'postgres', '-c', 'CREATE DATABASE ' + DB)
    gateway = json.loads(run('docker', 'network', 'inspect', NETWORK))[0]['IPAM']['Config'][0]['Gateway']
    account_file = ROOT / 'accounts.json'
    assert not account_file.exists(), 'Refuse to replace account credentials'
    accounts = {role: secrets.token_urlsafe(24) for role in ['admin', 'doctor', 'nurse', 'expert', 'outsider']}
    account_file.write_text(json.dumps(accounts)); account_file.chmod(0o600)
    env = {
        'OPENAI_API_BASE_URL': 'http://' + gateway + ':28186/v1', 'OPENAI_API_KEY': 'synthetic-no-external-key',
        'RAG_EMBEDDING_ENGINE': 'openai', 'VECTOR_DB': 'pgvector',
        'PGVECTOR_DB_URL': urlunsplit(database_url._replace(path='/' + DB)),
        'RAG_EMBEDDING_MODEL': 'synthetic-embedding', 'RAG_OPENAI_API_BASE_URL': 'http://' + gateway + ':28186/v1',
        'RAG_OPENAI_API_KEY': 'synthetic-no-external-key',
        'DATABASE_URL': 'sqlite:////app/backend/data/webui.db', 'DATA_DIR': '/app/backend/data',
        'STATIC_DIR': '/app/backend/data/static', 'WEBUI_SECRET_KEY': secrets.token_urlsafe(32),
        'WEBUI_ADMIN_EMAIL': 'admin@workspace-qa.example.invalid', 'WEBUI_ADMIN_PASSWORD': accounts['admin'],
        'WEBUI_ADMIN_NAME': 'Synthetic QA Admin', 'ENABLE_SIGNUP': 'true', 'ENABLE_FOLDERS': 'true',
        'ENABLE_OLLAMA_API': 'false', 'ENABLE_COMMUNITY_SHARING': 'false', 'ENABLE_VERSION_UPDATE_CHECK': 'false',
        'ENABLE_ADMIN_CHAT_ACCESS': 'true', 'RAG_EMBEDDING_MODEL_AUTO_UPDATE': 'false',
        'ENABLE_TITLE_GENERATION': 'false', 'ENABLE_FOLLOW_UP_GENERATION': 'false', 'ENABLE_TAGS_GENERATION': 'false',
        'WEBUI_URL': 'http://127.0.0.1:28185', 'CORS_ALLOW_ORIGIN': 'http://127.0.0.1:28185',
        'DEFAULT_MODELS': 'eval-context-model', 'HOSPITAL_WORKSPACE_MODEL': 'eval-context-model',
        'APP_BUILD_HASH': NAME, 'WEBUI_BUILD_HASH': NAME, 'CARE_TRACE_ENABLED': 'true',
        'CARE_TRACE_DIR': '/app/backend/data/care_diagnostics', 'CARE_SOURCE_CONTEXT_POLICY': 'v1',
        'CARE_CONTEXT_BUDGET_POLICY': 'v1', 'CARE_CONTEXT_MODEL_ID': 'eval-context-model',
        'CARE_CONTEXT_WINDOW_TOKENS': '131072', 'CARE_CONTEXT_SOFT_INPUT_TOKENS': '16000',
    }
    env_file = ROOT / 'env'
    assert not env_file.exists()
    env_file.write_text(''.join(k + '=' + v + '\n' for k, v in env.items())); env_file.chmod(0o600)
    (ROOT / 'data').mkdir(mode=0o700, exist_ok=True)
    run('systemd-run', '--unit=care-context-qa-proxy-20261205', '--property=WorkingDirectory=' + str(ROOT),
        '/usr/bin/python3.11', str(ROOT / 'synthetic_provider.py'), '--bind', gateway)
    args = ['docker', 'run', '-d', '--pull=never', '--name', NAME, '--restart=no',
            '--label', 'qiyuan.synthetic-only=true', '--memory=750m', '--memory-swap=1g', '--cpus=1',
            '--network', NETWORK, '-p', '127.0.0.1:28185:8080', '--env-file', str(env_file),
            '-v', str(ROOT / 'source/open_webui') + ':/app/backend/open_webui:ro',
            '-v', str(ROOT / 'data') + ':/app/backend/data',
            '-v', str(ROOT / 'accounts.json') + ':/tmp/care-context-qa-accounts.json:ro', IMAGE]
    container_id = run(*args)
    after = {n: inspect(n)['Id'] for n in before}
    assert before == after
    result = {'container': NAME, 'id': container_id, 'loopback_port': 28185, 'vector_database': DB,
              'synthetic_only': True, 'production_ids_unchanged': True}
    (ROOT / 'stage-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
