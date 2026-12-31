"""Install the independent care preview on the existing host; dry-run by default.

Runs on the server with Python 3.11. It never reads the clinical production DB.
Secrets remain in host-only environment/config files and are never printed.
"""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path('/root/customer-care-preview')
OLD = Path('/root/hospital-workspace-qa-20261201')
SOURCE_CONTAINER = 'hospital-resident-qa-20261201'
CONTAINER = 'customer-care-preview'
VECTOR_CONTAINER = 'hospital-eval-pgvector'
VECTOR_DB = 'customer_care_preview'
COMMIT = '541b15ad6865e0ad4b48c068f0603899ca8fdbf1'
DOMAIN = 'care.ican.vip'
ALIAS = 'care-preview.39.96.116.122.nip.io'
PORT = 28184
ARTIFACTS = {
    'care-frontend-541b15a.tar.gz': '7700bc8591893265fcef9f0371dd85290be34307c62761c0b27cc84fe11d54b5',
    'care-backend-541b15a.tar': 'f5c21d2bd8d1c22404364a56de1e5030deb2e0501ceddbbf1a4209191245d63b',
}


def run(*args):
    return subprocess.check_output(list(args), text=True).strip()


def environment(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line and not line.startswith('#'))


def private_file(path, body):
    path.write_text(body)
    path.chmod(0o600)


def snapshot(db_path):
    with sqlite3.connect(db_path) as db:
        # Preserve every clinical/collaboration row, not only the directory count.
        tables = ['hospital_resident', 'hospital_feedback', 'hospital_resident_event',
                  'customer_care_state', 'customer_care_document', 'customer_care_task',
                  'chat', 'chat_message', 'chat_file', 'file', 'folder', 'access_grant']
        result = {}
        for name in tables:
            rows = sorted(db.execute('SELECT * FROM "' + name + '"').fetchall(), key=repr)
            result[name] = {'count': len(rows), 'sha256': hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()}
        return result


def extract(archive, target):
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as bundle:
        for item in bundle.getmembers():
            dest = (target / item.name).resolve()
            if not dest.is_relative_to(target.resolve()) or item.issym() or item.islnk():
                raise RuntimeError('Unsafe release archive member')
        bundle.extractall(target)


def healthy(expected_commit=None):
    try:
        if expected_commit is None:
            manifest = ROOT / 'release.json'
            expected_commit = json.loads(manifest.read_text())['commit'] if manifest.exists() else COMMIT
        info = json.loads(run('docker', 'inspect', CONTAINER))[0]
        if not info['State']['Running'] or info['Config']['Labels'].get('vip.ican.care.release') != expected_commit:
            return False
        with urlopen('http://127.0.0.1:' + str(PORT) + '/health', timeout=3) as response:
            if response.status != 200:
                return False
        with urlopen('http://127.0.0.1:' + str(PORT) + '/_app/version.json', timeout=3) as response:
            return json.load(response).get('version') == expected_commit
    except Exception:
        return False


def install():
    if (ROOT / 'release.json').exists():
        raise RuntimeError('A release already exists; inspect it before updating')
    if (ROOT / 'data').exists() or (ROOT / 'install-in-progress.json').exists():
        raise RuntimeError('Partial install exists; use --recover to preserve it before retrying')
    existing = subprocess.run(['docker', 'inspect', CONTAINER], capture_output=True)
    if existing.returncode == 0:
        raise RuntimeError('Destination container already exists')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', PORT))
    for name, checksum in ARTIFACTS.items():
        if hashlib.sha256((OLD / name).read_bytes()).hexdigest() != checksum:
            raise RuntimeError('Release checksum mismatch: ' + name)
    old_info = json.loads(run('docker', 'inspect', SOURCE_CONTAINER))[0]
    provider = environment(Path('/root/chat-platform-evaluation-20261130/private/support.env'))
    provider_url = provider['EVAL_PROVIDER_BASE'].rstrip('/')
    if not (urlsplit(provider_url).hostname or '').endswith('aliyuncs.com'):
        raise RuntimeError('Expected the existing Alibaba model provider')
    with sqlite3.connect(OLD / 'data/webui.db') as db:
        if db.execute("SELECT COUNT(*) FROM customer_care_document WHERE status='generating'").fetchone()[0]:
            raise RuntimeError('Wait for active generation before migration')
    if run('docker', 'exec', VECTOR_CONTAINER, 'psql', '-U', 'evaluation', '-d', 'postgres', '-tAc',
           "SELECT count(*) FROM pg_database WHERE datname='customer_care_preview'") != '0':
        raise RuntimeError('Destination vector database already exists')
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    (ROOT / 'backups').mkdir(mode=0o700, exist_ok=True)
    release = ROOT / 'releases' / COMMIT[:7]
    extract(OLD / 'care-frontend-541b15a.tar.gz', release / 'frontend')
    extract(OLD / 'care-backend-541b15a.tar', release / 'source')
    prod_pid = run('systemctl', 'show', 'tcm-agent.service', '-p', 'MainPID')
    journal = {'commit': COMMIT, 'phase': 'prepared', 'vector_created': False, 'data_copied': False}
    def checkpoint(phase):
        journal['phase'] = phase
        private_file(ROOT / 'install-in-progress.json', json.dumps(journal))
    checkpoint('prepared')
    stopped = False
    try:
        run('docker', 'stop', '-t', '45', SOURCE_CONTAINER)
        stopped = True
        before = snapshot(OLD / 'data/webui.db')
        journal['snapshot'] = before
        checkpoint('source-stopped')
        shutil.copytree(OLD / 'data', ROOT / 'data')
        journal['data_copied'] = True
        checkpoint('data-copied')
        assert before == snapshot(ROOT / 'data/webui.db'), 'Clinical snapshot mismatch'
        with sqlite3.connect(ROOT / 'data/webui.db') as db, sqlite3.connect(ROOT / 'backups/before-cloud-config.db') as backup:
            db.backup(backup)
            assert backup.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        journal['vector_creation_intended'] = True
        checkpoint('vector-creation-starting')
        run('docker', 'exec', VECTOR_CONTAINER, 'createdb', '-U', 'evaluation', '-T', 'hospital_qa_20261201', VECTOR_DB)
        journal['vector_created'] = True
        checkpoint('vector-copied')
        env = environment(OLD / 'env')
        env.update(WEBUI_URL='https://' + DOMAIN, CORS_ALLOW_ORIGIN='https://' + DOMAIN + ';https://' + ALIAS,
                   OPENAI_API_BASE_URL=provider_url, OPENAI_API_KEY=provider['EVAL_PROVIDER_KEY'],
                   RAG_OPENAI_API_BASE_URL=provider_url, RAG_OPENAI_API_KEY=provider['EVAL_PROVIDER_KEY'],
                   AIOHTTP_CLIENT_TIMEOUT='180', STATIC_DIR='/app/backend/data/static',
                   FRONTEND_BUILD_DIR='/app/build', ENABLE_SIGNUP='false',
                   APP_BUILD_HASH=COMMIT, WEBUI_BUILD_HASH=COMMIT, APP_BUILD_CHANNEL='unknown')
        env['PGVECTOR_DB_URL'] = env['PGVECTOR_DB_URL'].rsplit('/', 1)[0] + '/' + VECTOR_DB
        private_file(ROOT / 'env', ''.join(key + '=' + value + '\n' for key, value in env.items()))
        (ROOT / 'data/static').mkdir(exist_ok=True)
        with sqlite3.connect(ROOT / 'data/webui.db') as db:
            def config(key, value):
                db.execute('INSERT INTO config(key,value,updated_at) VALUES(?,?,?) '
                           'ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
                           (key, json.dumps(value), int(time.time())))
            config('openai.api_base_urls', [provider_url])
            config('openai.api_keys', [provider['EVAL_PROVIDER_KEY']])
            config('openai.api_configs', {'0': {'enable': True, 'model_ids': ['deepseek-v4.1-flash-1017', 'qwen3-vl-plus']}})
            config('rag.openai.api_base_url', provider_url)
            config('rag.openai.api_key', provider['EVAL_PROVIDER_KEY'])
            # Hide only the pre-existing controlled test model; retain its history.
            for identifier, metadata in db.execute("SELECT id,meta FROM model WHERE id='eval-tool-model'").fetchall():
                meta = json.loads(metadata or '{}'); meta['hidden'] = True
                db.execute('UPDATE model SET meta=? WHERE id=?', (json.dumps(meta), identifier))
        # Configuration/model visibility edits must not change clinical data.
        assert before == snapshot(ROOT / 'data/webui.db')
        checkpoint('configured')
        args = ['docker', 'run', '-d', '--name', CONTAINER, '--pull', 'never', '--restart', 'unless-stopped',
                '--label', 'vip.ican.care.release=' + COMMIT,
                '--network', 'hospital-platform-evaluation_default', '--add-host', 'host.docker.internal:host-gateway',
                '--memory', '650m', '--memory-swap', '1000m', '--cpus', '0.6',
                '--env-file', str(ROOT / 'env'), '-p', '127.0.0.1:' + str(PORT) + ':8080',
                '--log-opt', 'max-size=5m', '--log-opt', 'max-file=3',
                '--mount', 'type=bind,src=' + str(ROOT / 'data') + ',dst=/app/backend/data',
                '--mount', 'type=bind,src=' + str(release / 'frontend') + ',dst=/app/build,readonly',
                '--mount', 'type=bind,src=' + str(release / 'source/backend/open_webui') + ',dst=/app/backend/open_webui,readonly',
                old_info['Image']]
        run(*args)
        checkpoint('container-created')
        for _ in range(90):
            if healthy(COMMIT):
                break
            time.sleep(2)
        else:
            raise RuntimeError('Cloud container health check timed out')
        if prod_pid != run('systemctl', 'show', 'tcm-agent.service', '-p', 'MainPID'):
            raise RuntimeError('Production service PID changed during deployment; inspect before routing')
        unit = ('[Unit]\nDescription=Independent customer care preview\nRequires=docker.service\n'
                'After=docker.service network-online.target\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n'
                'ExecStart=/usr/bin/docker start customer-care-preview\n'
                'ExecStop=/usr/bin/docker stop -t 45 customer-care-preview\nTimeoutStopSec=60\n'
                '\n[Install]\nWantedBy=multi-user.target\n')
        Path('/etc/systemd/system/customer-care-preview.service').write_text(unit)
        run('systemctl', 'daemon-reload')
        run('systemctl', 'enable', '--now', 'customer-care-preview.service')
        checkpoint('complete')
        private_file(ROOT / 'release.json', json.dumps({'commit': COMMIT, 'artifacts': ARTIFACTS,
                     'image': old_info['Image'], 'snapshot': before, 'production_pid': prod_pid,
                     'source_container_stopped': SOURCE_CONTAINER, 'port': PORT}, indent=2))
        print('Cloud container healthy; clinical snapshot preserved; automatic startup enabled')
    except Exception:
        if stopped:
            if Path('/etc/systemd/system/customer-care-preview.service').exists():
                subprocess.run(['systemctl', 'disable', '--now', 'customer-care-preview.service'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(['docker', 'stop', '-t', '15', CONTAINER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            run('docker', 'start', SOURCE_CONTAINER)
        raise


def recover():
    """Quarantine a failed private install without deleting any data."""
    if (ROOT / 'release.json').exists():
        raise RuntimeError('A published/complete release exists; do not use failed-install recovery')
    journal_path = ROOT / 'install-in-progress.json'
    journal = json.loads(journal_path.read_text())
    if journal['commit'] != COMMIT:
        raise RuntimeError('Unexpected install journal')
    suffix = time.strftime('%Y%m%d%H%M%S', time.gmtime())
    exists = subprocess.run(['docker', 'inspect', CONTAINER], capture_output=True, text=True)
    if exists.returncode == 0:
        info = json.loads(exists.stdout)[0]
        if info['Config']['Labels'].get('vip.ican.care.release') != COMMIT:
            raise RuntimeError('Refusing to change a container from another deployment')
        run('docker', 'stop', '-t', '30', CONTAINER)
        run('docker', 'update', '--restart', 'no', CONTAINER)
        run('docker', 'rename', CONTAINER, CONTAINER + '-failed-' + suffix)
    if journal.get('vector_created') or journal.get('vector_creation_intended'):
        vector_exists = run('docker', 'exec', VECTOR_CONTAINER, 'psql', '-U', 'evaluation', '-d', 'postgres', '-tAc',
                            "SELECT count(*) FROM pg_database WHERE datname='customer_care_preview'") == '1'
        if vector_exists:
            run('docker', 'exec', VECTOR_CONTAINER, 'psql', '-U', 'evaluation', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-c',
                'ALTER DATABASE customer_care_preview RENAME TO customer_care_preview_failed_' + suffix)
    if (ROOT / 'data').exists():
        (ROOT / 'data').rename(ROOT / 'backups' / ('failed-data-' + suffix))
    journal_path.rename(ROOT / 'backups' / ('failed-install-' + suffix + '.json'))
    run('docker', 'start', SOURCE_CONTAINER)
    print('Failed private install retained in quarantine; original QA restored; installer can be retried')


def route_locked(primary=False):
    if not (ROOT / 'release.json').exists() or not healthy():
        raise RuntimeError('Install and verify the independent app before adding its hostname')
    main = Path('/etc/caddy/Caddyfile')
    original = main.read_text()
    fragment = Path('/etc/caddy/customer-care-preview.caddy')
    previous_fragment = fragment.read_text() if fragment.exists() else None
    marker = '# Managed independent customer-care-preview site\n'
    if previous_fragment is not None and not previous_fragment.startswith(marker):
        raise RuntimeError('Unrecognized hostname fragment; inspect before updating')
    if primary and '39.96.116.122' not in {item[4][0] for item in socket.getaddrinfo(DOMAIN, 443)}:
        raise RuntimeError('Primary DNS is not ready; refusing premature certificate requests')
    if not (ROOT / 'backups/Caddyfile-before').exists():
        private_file(ROOT / 'backups/Caddyfile-before', original)
    hosts = DOMAIN + ', ' + ALIAS if primary else ALIAS
    wechat_dir = Path('/var/www/care-wechat-verification')
    wechat_files = sorted(p.name for p in wechat_dir.glob('*.txt') if p.is_file() and not p.is_symlink()) if wechat_dir.is_dir() else []
    wechat_block = (
        '    @wechat_verification path ' + ' '.join('/' + name for name in wechat_files) + '\n'
        '    handle @wechat_verification {\n'
        '        root * /var/www/care-wechat-verification\n'
        '        header Content-Type "text/plain; charset=utf-8"\n'
        '        header X-Content-Type-Options "nosniff"\n'
        '        file_server\n'
        '    }\n'
        '    handle {\n'
        '        redir / /care 302\n'
        '        reverse_proxy 127.0.0.1:' + str(PORT) + '\n'
        '    }\n'
    ) if wechat_files else (
        '    redir / /care 302\n'
        '    reverse_proxy 127.0.0.1:' + str(PORT) + '\n'
    )
    fragment.write_text(marker + hosts + ' {\n'
                        '    tls {\n        alpn http/1.1\n    }\n    header -Alt-Svc\n'
                        + wechat_block +
                        '    encode gzip\n'
                        '    header X-Robots-Tag "noindex, nofollow, noarchive"\n'
                        '    header X-Content-Type-Options nosniff\n}\n')
    if 'import ' + str(fragment) not in original:
        if main.read_text() != original:
            raise RuntimeError('Shared Caddyfile changed concurrently; refusing to overwrite it')
        candidate = original + '\n# Independent care preview; original sites above are unchanged.\nimport ' + str(fragment) + '\n'
        staged = main.with_name('Caddyfile.care-staged')
        staged.write_text(candidate)
        os.replace(staged, main)
    else:
        candidate = original
    try:
        run('/usr/bin/caddy', 'validate', '--config', str(main))
        run('systemctl', 'reload', 'caddy.service')
    except Exception:
        if main.read_text() == candidate:
            main.write_text(original)
        if previous_fragment is not None:
            fragment.write_text(previous_fragment)
        else:
            fragment.unlink()
        raise
    print('Independent hostname configured; DNS and public HTTPS must still be verified')


def route(primary=False):
    with open('/run/lock/caddy-config.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        route_locked(primary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--route', action='store_true')
    parser.add_argument('--primary', action='store_true')
    parser.add_argument('--recover', action='store_true')
    options = parser.parse_args()
    if not options.apply:
        print('Plan: copy isolated QA into', ROOT, '; container', CONTAINER, '; port', PORT,
              '; DNS', DOMAIN, '; fallback', ALIAS, '; clinical production is not modified')
    elif options.route:
        route(options.primary)
    elif options.recover:
        recover()
    else:
        install()
