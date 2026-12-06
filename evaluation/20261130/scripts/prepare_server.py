"""Prepare isolated evaluation configuration without printing service credentials."""

import json
import os
from pathlib import Path
import secrets
import subprocess

ROOT = Path('/root/chat-platform-evaluation-20261130')
PRIVATE = ROOT / 'private'
PRIVATE.mkdir(mode=0o700, exist_ok=True)


def write_private(name, content):
    path = PRIVATE / name
    path.write_text(content, encoding='utf-8')
    path.chmod(0o600)


def read_env(path):
    values = {}
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if line.strip() and not line.lstrip().startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip().strip('\"').strip("'")
    return values


state_path = PRIVATE / 'credentials.json'
if state_path.exists():
    state = json.loads(state_path.read_text())
else:
    state = {
        'proxy_key': secrets.token_hex(24),
        'mcp_key': secrets.token_hex(24),
        'postgres_password': secrets.token_hex(24),
        'meili_key': secrets.token_hex(24),
        'ow_secret': secrets.token_hex(32),
        'lc_jwt': secrets.token_hex(32),
        'lc_refresh': secrets.token_hex(32),
        'lc_creds': secrets.token_hex(32),
        'lc_iv': secrets.token_hex(16),
        'accounts': [
            {'name': name, 'email': f'{role}@hospital-eval.example.com',
             'password': 'Eval!' + secrets.token_urlsafe(20), 'role': role}
            for role, name in [('admin', 'Evaluation Administrator'),
                               ('doctor', 'Synthetic Doctor'),
                               ('nurse', 'Synthetic Nurse'),
                               ('outsider', 'Unassigned Staff')]
        ],
    }
    write_private('credentials.json', json.dumps(state, indent=2))

import argparse
parser = argparse.ArgumentParser()
parser.add_argument('--provider-env', required=True, help='Private file containing the explicitly authorized provider credentials')
args = parser.parse_args()
provider = read_env(args.provider_env)
key = provider.get('DASHSCOPE_API_KEY', '')
if not key:
    raise RuntimeError('Existing provider key is unavailable')
bridge = json.loads(subprocess.check_output(['docker', 'network', 'inspect', 'bridge']))[0]['IPAM']['Config'][0]['Gateway']
write_private('support.env', '\n'.join([
    f'EVAL_PROVIDER_KEY={key}',
    'EVAL_PROVIDER_BASE=' + provider.get('DASHSCOPE_BASE_URL', 'https://dashscope.aliyuncs.com/compatible-mode/v1'),
    f'EVAL_PROXY_KEY={state["proxy_key"]}', f'EVAL_MCP_KEY={state["mcp_key"]}',
    f'EVAL_DOCKER_BRIDGE={bridge}',
]) + '\n')

common = {
    'EVAL_PROXY_KEY': state['proxy_key'], 'EVAL_MCP_KEY': state['mcp_key'],
    'POSTGRES_PASSWORD': state['postgres_password'], 'MEILI_MASTER_KEY': state['meili_key'],
    'WEBUI_SECRET_KEY': state['ow_secret'],
    'WEBUI_ADMIN_EMAIL': state['accounts'][0]['email'],
    'WEBUI_ADMIN_PASSWORD': state['accounts'][0]['password'],
    'JWT_SECRET': state['lc_jwt'], 'JWT_REFRESH_SECRET': state['lc_refresh'],
    'CREDS_KEY': state['lc_creds'], 'CREDS_IV': state['lc_iv'],
}
write_private('compose.env', ''.join(f'{key}={value}\n' for key, value in common.items()))

existing_lc = read_env(PRIVATE / 'librechat.env') if (PRIVATE / 'librechat.env').exists() else {}
lc_env = {
    'HOST': '0.0.0.0', 'PORT': '3080', 'NODE_ENV': 'production',
    'MONGO_URI': 'mongodb://mongodb:27017/hospital_evaluation',
    'DOMAIN_CLIENT': 'https://librechat-eval.39.96.116.122.nip.io',
    'DOMAIN_SERVER': 'https://librechat-eval.39.96.116.122.nip.io',
    'ALLOW_REGISTRATION': existing_lc.get('ALLOW_REGISTRATION', 'true'), 'ALLOW_EMAIL_LOGIN': 'true',
    'ALLOW_UNVERIFIED_EMAIL_LOGIN': 'true', 'ALLOW_SOCIAL_LOGIN': 'false',
    'ALLOW_SOCIAL_REGISTRATION': 'false', 'ALLOW_PASSWORD_RESET': 'false',
    'ALLOW_SHARED_LINKS': 'true', 'ALLOW_SHARED_LINKS_PUBLIC': 'false',
    'SEARCH': 'true', 'MEILI_HOST': 'http://meilisearch:7700',
    'MEILI_MASTER_KEY': state['meili_key'],
    'CONFIG_PATH': '/app/librechat.yaml', 'NO_INDEX': 'true',
    'JWT_SECRET': state['lc_jwt'], 'JWT_REFRESH_SECRET': state['lc_refresh'],
    'CREDS_KEY': state['lc_creds'], 'CREDS_IV': state['lc_iv'],
    'RAG_API_URL': 'http://rag-api:8000', 'RAG_PORT': '8000',
    'DB_HOST': 'vectordb', 'DB_PORT': '5432', 'POSTGRES_DB': 'evaluation',
    'POSTGRES_USER': 'evaluation', 'POSTGRES_PASSWORD': state['postgres_password'],
    'EMBEDDINGS_PROVIDER': 'openai', 'EMBEDDINGS_MODEL': 'text-embedding-v4',
    'OPENAI_API_KEY': state['proxy_key'],
    'OPENAI_BASE_URL': 'http://host.docker.internal:28100/v1',
    'OPENAI_REVERSE_PROXY': 'http://host.docker.internal:28100/v1',
    'ENDPOINTS': 'custom,agents', 'EVAL_PROXY_KEY': state['proxy_key'],
    'EVAL_MCP_KEY': state['mcp_key'], 'TRUST_PROXY': '1',
    'MONGO_MAX_POOL_SIZE': '10', 'MONGO_MIN_POOL_SIZE': '1',
    'NODE_OPTIONS': '--max-old-space-size=448', 'DEBUG_LOGGING': 'false',
    'CONSOLE_JSON': 'true', 'DEBUG_CONSOLE': 'false',
    'TELEMETRY_ENABLED': 'false', 'RUM_ENABLED': 'false',
}
write_private('librechat.env', ''.join(f'{key}={value}\n' for key, value in lc_env.items()))
for directory in ['open-webui', 'librechat', 'mongo', 'meili', 'pgvector', 'lc-uploads', 'lc-images', 'lc-logs']:
    (PRIVATE / directory).mkdir(exist_ok=True)
    os.chmod(PRIVATE / directory, 0o700 if directory != 'librechat' else 0o755)

print(json.dumps({'prepared': True, 'provider_configured': bool(key),
                  'accounts': len(state['accounts']), 'private_files': str(PRIVATE)}))
