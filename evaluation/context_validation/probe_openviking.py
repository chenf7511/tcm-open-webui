"""Private, loopback-only runtime experiment. Models are deterministic substitutes."""
import argparse
import hashlib
import json
import math
import os
import signal
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from uuid import uuid4
from importlib.metadata import version
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument('--start-local-service', action='store_true', required=True)
parser.add_argument('--workdir', type=Path, required=True)
args = parser.parse_args()
ROOT = args.workdir.expanduser().resolve()
if not str(ROOT).isascii():
    parser.error('This Windows native-storage probe requires an ASCII-only private workdir')
ROOT.mkdir(parents=True, exist_ok=True)
WORK = ROOT / 'openviking-runtime'
WORK.mkdir(exist_ok=True)
run_id = uuid4().hex
log_path = WORK / ('server-' + run_id + '.log')
events = []


class Models(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        events.append({'path': self.path, 'model': request.get('model')})
        if self.path.endswith('/embeddings'):
            inputs = request.get('input', [])
            inputs = inputs if isinstance(inputs, list) else [inputs]
            vectors = []
            for index, value in enumerate(inputs):
                vector = [int(x) / 255 for x in hashlib.sha256(str(value).encode()).digest()[:16]]
                norm = math.sqrt(sum(x*x for x in vector))
                vectors.append({'object': 'embedding', 'index': index, 'embedding': [x/norm for x in vector]})
            result = {'object': 'list', 'data': vectors, 'model': 'synthetic-embedding', 'usage': {'prompt_tokens': 1, 'total_tokens': 1}}
        else:
            result = {'id': 'synthetic', 'object': 'chat.completion', 'created': 1, 'model': 'synthetic-vlm',
                      'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps({
                          'abstract': 'synthetic source', 'overview': '# Synthetic source', 'summary': 'synthetic source',
                          'title': 'Synthetic', 'tags': [], 'keywords': []})}}],
                      'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


mock = ThreadingHTTPServer(('127.0.0.1', 0), Models)
threading.Thread(target=mock.serve_forever, daemon=True).start()
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
config = {
    'service_name': 'care-context-validation',
    'server': {'host': '127.0.0.1', 'port': port, 'root_api_key': 'synthetic-local-key'},
    'storage': {'workspace': str(WORK / 'data'),
                'vectordb': {'name': 'context', 'backend': 'local'}, 'agfs': {'backend': 'local'}},
    'embedding': {'dense': {'provider': 'openai', 'api_base': f'http://127.0.0.1:{mock.server_port}/v1',
                             'api_key': 'synthetic-model-key', 'dimension': 16, 'model': 'synthetic-embedding'}},
    'vlm': {'provider': 'openai', 'api_base': f'http://127.0.0.1:{mock.server_port}/v1',
            'api_key': 'synthetic-model-key', 'model': 'synthetic-vlm'},
}
config_path = WORK / 'ov.conf'
config_path.write_text(json.dumps(config), encoding='utf-8')
environment = {**os.environ, 'OPENVIKING_CONFIG_FILE': str(config_path), 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8',
               'PYTHONDONTWRITEBYTECODE': '1', 'LITELLM_LOCAL_MODEL_COST_MAP': 'true', 'DO_NOT_TRACK': '1',
               'PYTHONPROFILEIMPORTTIME': '1'}
report = {'synthetic_only': True, 'real_model_calls': 0, 'models': 'local deterministic substitutes; no semantic-quality claim',
          'openviking_version': version('openviking'), 'sdk_version': version('openviking-sdk'),
          'health': False, 'resource_roundtrip': False, 'retrieval': False, 'deletion': False}
server = None
started = time.monotonic()
try:
    with log_path.open('w', encoding='utf-8') as log:
        server = subprocess.Popen([str(Path(sys.executable).parent / ('openviking-server.exe' if os.name == 'nt' else 'openviking-server')), '--config', str(config_path)],
            cwd=str(WORK), env=environment, stdout=log, stderr=subprocess.STDOUT, creationflags=(subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0), start_new_session=os.name != 'nt')
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError('server_exited_' + str(server.returncode))
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
                    if response.status == 200:
                        report['health'] = True
                        break
            except Exception:
                time.sleep(0.5)
        if not report['health']:
            raise TimeoutError('local_server_startup_exceeded_180_seconds')
        from openviking_sdk import SyncHTTPClient
        from openviking_sdk.errors import NotFoundError, PermissionDeniedError
        admin = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key='synthetic-local-key', timeout=15)
        admin.initialize()
        run = uuid4().hex[:12]
        a = admin.admin_create_account('care-a-' + run, 'doctor-a')
        b = admin.admin_create_account('care-b-' + run, 'doctor-b')
        client = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key=a['user_key'], timeout=15)
        client.initialize()
        report['stub_calls_after_account_setup'] = len(events)
        source = WORK / 'source.md'
        original = '# Synthetic\nSYNTHETIC_SOURCE_MARKER\n2026-11-16: unknown; 5.5 mmol/L.\n'
        source.write_text(original, encoding='utf-8', newline='\n')
        imported = client.add_resource(str(source), to='viking://resources/care-context-validation', wait=True, timeout=30)
        root = imported.get('root_uri') or imported.get('uri')
        if not root and imported.get('task_id'):
            root = (client.get_task(imported['task_id']).get('result') or {}).get('root_uri')
        report['resource_result_keys'] = list(imported)
        if not root:
            raise RuntimeError('no_import_root')
        matches = client.glob('**/*.md', uri=root).get('matches', [])
        chosen = next((u for u in matches if u.endswith('/source.md')), root)
        actual = client.read(chosen)
        report['resource_roundtrip'] = actual.encode('utf-8') == source.read_bytes()
        report['original_text'] = original
        report['parsed_text'] = actual
        report['matches'] = matches
        report['chosen'] = chosen
        report['source_markers_preserved'] = all(marker in actual for marker in ('SYNTHETIC_SOURCE_MARKER', '2026-11-16', '5.5 mmol/L', 'unknown'))
        report['stub_calls_after_import'] = len(events)
        other = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key=b['user_key'], timeout=15,
                               extra_headers={'X-OpenViking-Account': a['account_id']})
        other.initialize()
        try:
            other.read(chosen)
            report['cross_account_denied'] = False
        except (NotFoundError, PermissionDeniedError):
            report['cross_account_denied'] = True
        other.close()
        found = client.find('SYNTHETIC_SOURCE_MARKER', target_uri=root)
        report['retrieval'] = bool(found.get('resources'))
        client.rm(root, recursive=True, wait=True, timeout=20)
        try:
            client.read(chosen)
        except NotFoundError:
            report['deletion'] = True
        try:
            report['deleted_source_not_retrieved'] = not client.find('SYNTHETIC_SOURCE_MARKER', target_uri=root).get('resources')
        except NotFoundError:
            report['deleted_source_not_retrieved'] = True
        client.close()
        admin.close()
except Exception as error:
    report['error'] = type(error).__name__ + ': ' + str(error)
finally:
    if server and server.poll() is None:
        if os.name == 'nt':
            subprocess.run(['taskkill.exe', '/PID', str(server.pid), '/T', '/F'], capture_output=True)
        else:
            os.killpg(server.pid, signal.SIGTERM)
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
    mock.shutdown()
    report['seconds'] = time.monotonic() - started
    report['mock_calls'] = events
    report['server_log'] = str(log_path)
    with (ROOT / 'openviking-runtime-history.jsonl').open('a', encoding='utf-8') as history:
        history.write(json.dumps(report, ensure_ascii=False) + '\n')
    (ROOT / 'openviking-runtime-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


sys.exit(0 if all(report.get(key) for key in ('health', 'resource_roundtrip', 'source_markers_preserved', 'cross_account_denied', 'retrieval', 'deletion', 'deleted_source_not_retrieved')) else 1)

