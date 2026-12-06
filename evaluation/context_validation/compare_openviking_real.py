"""Real OpenViking + real configured models on a tiny, wholly synthetic corpus.

This evaluates retrieval, not clinical decisions. No production dependency added.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4
import urllib.request

from real_model_bridge import remote


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--real-models-synthetic-only', action='store_true', required=True)
    parser.add_argument('--workdir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert str(args.workdir).isascii() and not args.output.exists()
    run = uuid4().hex[:10]
    work = args.workdir / run
    work.mkdir(parents=True)
    ledger = args.output.with_suffix('.calls.jsonl')
    key = secrets.token_urlsafe(24)
    counters = {'requests': 0, 'failures': 0}
    gate = threading.BoundedSemaphore(2)

    class Bridge(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            if self.headers.get('Authorization') != 'Bearer ' + key or counters['requests'] >= 120:
                self.send_error(403); return
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            counters['requests'] += 1
            path = '/embeddings' if self.path.endswith('/embeddings') else '/chat/completions'
            payload['model'] = 'text-embedding-v4' if path == '/embeddings' else 'deepseek-v4.1-flash-1017'
            if path == '/embeddings':
                payload['dimensions'] = 1024
            else:
                payload.update(max_tokens=4000, enable_thinking=False, stream=False)
            try:
                with gate:
                    response = remote(path, payload, ledger)['response']
                data = json.dumps(response, ensure_ascii=False).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
            except Exception:
                counters['failures'] += 1
                self.send_error(502, 'Development model bridge failed')

    bridge = ThreadingHTTPServer(('127.0.0.1', 0), Bridge)
    threading.Thread(target=bridge.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    config = {'service_name': 'synthetic-real-model-retrieval',
        'server': {'host': '127.0.0.1', 'port': port, 'root_api_key': key},
        'storage': {'workspace': str(work / 'data'), 'vectordb': {'name': 'acceptance', 'backend': 'local'}, 'agfs': {'backend': 'local'}},
        'embedding': {'dense': {'provider': 'openai', 'api_base': f'http://127.0.0.1:{bridge.server_port}/v1',
                               'api_key': key, 'dimension': 1024, 'model': 'text-embedding-v4'}},
        'vlm': {'provider': 'openai', 'api_base': f'http://127.0.0.1:{bridge.server_port}/v1',
                'api_key': key, 'model': 'deepseek-v4.1-flash-1017', 'max_tokens': 4000}}
    path = work / 'ov.conf'; path.write_text(json.dumps(config), encoding='utf-8')
    environment = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', 'DO_NOT_TRACK': '1',
                   'LITELLM_LOCAL_MODEL_COST_MAP': 'true', 'OPENVIKING_CONFIG_FILE': str(path)}
    report = {'synthetic_only': True, 'real_models': True, 'usage_class': 'development_test',
              'latency_boundary': 'Local OpenViking plus SSH bridge to cloud; not production latency', 'queries': []}
    server = None
    container = None
    try:
        log = (work / 'server.log').open('w', encoding='utf-8')
        boot = "import faulthandler; faulthandler.enable(); faulthandler.dump_traceback_later(45,repeat=True); from importlib.metadata import entry_points; next(e for e in entry_points(group='console_scripts') if e.name=='openviking-server').load()()"
        command = [sys.executable, '-c', boot, '--config', str(path)]
        runtime_python = os.getenv('CARE_OPENVIKING_CONTAINER_PYTHON')
        if runtime_python:
            container = 'care-viking-acceptance-' + run
            mount = args.workdir.resolve().parent
            assert str(mount) == '/root/care-openviking-acceptance-20261205'
            command = ['docker','run','--rm','--pull=never','--name',container,
                       '--label','qiyuan.synthetic-only=true','--network','host','--memory=600m',
                       '--memory-swap=800m','--cpus=0.5','-v',str(mount)+':'+str(mount),
                       '--entrypoint',runtime_python,
                       'sha256:ac84352b677ab62ebcd82b0c514eb285020c68389b1cd81f9672de10dd87cec6',
                       '-c',boot,'--config',str(path)]
            report['runtime'] = 'Isolated Linux container, existing image; provider bridge stays on host'
            report['latency_boundary'] = 'Same cloud host with loopback bridge; CPU 0.5, memory 600MiB. Not production throughput.'
        server = subprocess.Popen(command,
            env=environment, cwd=work, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError('OpenViking exited')
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(.5)
        else:
            raise TimeoutError('OpenViking startup')
        from openviking_sdk import SyncHTTPClient
        from openviking_sdk.errors import NotFoundError, PermissionDeniedError
        admin = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key=key, timeout=60); admin.initialize()
        account = admin.admin_create_account('synthetic-' + run, 'tester')
        client = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key=account['user_key'], timeout=120); client.initialize()
        corpus = {
            'unknown_allergy': '过敏史没有回答必须保留未知，不能改成无过敏史，也不能从未提到推断否认。',
            'old_negative': '2026-11-16的阴性筛查只适用原观察，不能刷新为今天已经排除急症。',
            'withdrawn_plan': '撤回的方案草稿须保留版本与撤回状态，不自动加入当前采用方案。',
            'image_sensation': '感觉异常的皮肤部位不能默认感觉正常，也不直接安排温热刺激或热敷。',
            'expert_feedback': '单个客户的专家反馈不是全院通用经验。通用经验需审核适用条件和版本后发布。',
            'shared_queue': '同档案多人同时发起对话需按顺序等待；后一个请求使用前一个已完成结果。',
            'raw_expert': '专家复核传递完整原始资料，不把服务端摘要充当原文，不自动代替专家确认回传。',
            'date_sampling': '检验数字需保留报告日期、单位和采样时点。透析前和透析后不能当作同一观察。'}
        folder = work / 'corpus'; folder.mkdir()
        for identifier, text in corpus.items():
            (folder / (identifier + '.md')).write_text('# SYNTHETIC ' + identifier + '\n' + text, encoding='utf-8')
        started = time.monotonic()
        imported = client.add_resource(str(folder), to='viking://resources/approved-synthetic', wait=True, timeout=120)
        root = imported.get('root_uri') or imported.get('uri')
        if not root:
            raise RuntimeError('Missing resource root')
        report['import_seconds_including_ssh'] = time.monotonic() - started
        queries = [
            ('unknown_allergy', '没填药物过敏情况，该写没有还是不清楚？'),
            ('old_negative', '上个月说没有危险症状，今天可以继续沿用吗？'),
            ('withdrawn_plan', '已经取消的建议还能被当成正在执行的吗？'),
            ('image_sensation', '麻木的地方可否用热水袋保暖？'),
            ('expert_feedback', '某一病例纠正过的经验如何影响医院其他档案？'),
            ('shared_queue', '两位护士同时发消息怎样避免交叉回答？'),
            ('raw_expert', '交给专家看的是平台总结还是完整原资料？'),
            ('date_sampling', '同一个化验数值在血液净化前后意义是否一样？')]
        for expected, query in queries:
            start = time.monotonic()
            found = client.find(query, target_uri=root, limit=3)
            resources = found.get('resources') or []
            identifiers = [Path(item.get('uri', '')).stem for item in resources]
            terms = [query[i:i+2] for i in range(len(query)-1)]
            keyword = sorted(corpus, key=lambda k: sum(term in corpus[k] for term in terms), reverse=True)[:3]
            report['queries'].append({'query': query, 'expected': expected, 'openviking_top3': identifiers,
                'openviking_hit3': expected in identifiers, 'keyword_top3': keyword, 'keyword_hit3': expected in keyword,
                'seconds_including_ssh': time.monotonic()-start})
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        other = admin.admin_create_account('other-' + run, 'outsider')
        outsider = SyncHTTPClient(url=f'http://127.0.0.1:{port}', api_key=other['user_key'], timeout=60); outsider.initialize()
        try:
            leaked = outsider.find('SYNTHETIC', target_uri=root, limit=3)
            report['other_tenant_denied'] = not leaked.get('resources')
        except (NotFoundError, PermissionDeniedError):
            report['other_tenant_denied'] = True
        client.rm(root, recursive=True, wait=True, timeout=60)
        try:
            report['deleted_not_retrieved'] = not client.find('过敏史', target_uri=root, limit=3).get('resources')
        except NotFoundError:
            report['deleted_not_retrieved'] = True
        client.close(); outsider.close(); admin.close()
    except Exception as exc:
        report['error'] = type(exc).__name__ + ': ' + str(exc)
    finally:
        if container:
            subprocess.run(['docker','stop','--time','5',container],capture_output=True,timeout=15)
        if server:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill(); server.wait(timeout=5)
        bridge.shutdown(); bridge.server_close()
        report['model_bridge'] = counters
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'queries': len(report['queries']), 'model_bridge': counters, 'error': report.get('error')}))


if __name__ == '__main__':
    main()
