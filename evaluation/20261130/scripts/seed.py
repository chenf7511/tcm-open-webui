"""Create isolated synthetic test identities through the applications' HTTP APIs."""

import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path('/root/chat-platform-evaluation-20261130')
PRIVATE = ROOT / 'private'
CREDS = json.loads((PRIVATE / 'credentials.json').read_text())
STATE_FILE = PRIVATE / 'sessions.json'
STATE = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def call(base, path, method='GET', payload=None, token=None, timeout=190):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(base + path, method=method, headers=headers,
                      data=None if payload is None else json.dumps(payload).encode())
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except HTTPError as error:
        raw = error.read()
        try:
            data = json.loads(raw)
        except ValueError:
            data = {'error': raw.decode(errors='replace')[:300]}
        return error.code, data


def seed_openwebui():
    base = 'http://127.0.0.1:28081'
    sessions = {}
    admin = CREDS['accounts'][0]
    status, data = call(base, '/api/v1/auths/signin', 'POST', admin)
    if status != 200:
        raise RuntimeError(f'Open WebUI admin sign-in returned {status}: {data}')
    sessions['admin'] = {'token': data['token'], 'id': data['id']}
    for account in CREDS['accounts'][1:]:
        status, data = call(base, '/api/v1/auths/signin', 'POST', account)
        if status != 200:
            payload = {**account, 'role': 'user'}
            status, data = call(base, '/api/v1/auths/add', 'POST', payload, sessions['admin']['token'])
            if status != 200:
                raise RuntimeError(f'Open WebUI account creation returned {status}: {data}')
            status, data = call(base, '/api/v1/auths/signin', 'POST', account)
        if status != 200:
            raise RuntimeError(f'Open WebUI account sign-in returned {status}')
        sessions[account['role']] = {'token': data['token'], 'id': data['id']}
    STATE['openwebui'] = sessions
    STATE_FILE.write_text(json.dumps(STATE, indent=2))
    STATE_FILE.chmod(0o600)
    print(json.dumps({'platform': 'openwebui', 'accounts_seeded': len(sessions)}))


def probe_provider():
    base = 'http://127.0.0.1:28100'
    token = CREDS['proxy_key']
    status, data = call(base, '/v1/chat/completions', 'POST', {
        'model': 'deepseek-v4.1-flash-1017', 'max_tokens': 50,
        'messages': [{'role': 'user', 'content': 'Synthetic connectivity test. Reply E2E_READY only.'}]}, token)
    print(json.dumps({'probe': 'text_provider', 'status': status,
                      'reply': data.get('choices', [{}])[0].get('message', {}).get('content', '')[:100]}))
    status, data = call(base, '/v1/embeddings', 'POST', {
        'model': 'text-embedding-v4', 'input': ['Synthetic resident E2E_A001.']}, token)
    print(json.dumps({'probe': 'embedding_provider', 'status': status,
                      'dimensions': len(data.get('data', [{}])[0].get('embedding', []))}))


if __name__ == '__main__':
    import sys
    if 'provider' in sys.argv:
        probe_provider()
    else:
        seed_openwebui()
