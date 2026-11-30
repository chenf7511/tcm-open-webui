"""Bounded model proxy and synthetic MCP fixture used by both test platforms."""

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

ROOT = Path('/root/chat-platform-evaluation-20261130')
LOCK = threading.Lock()
CALLS = 0
MODELS = ['deepseek-v4.1-flash-1017', 'qwen3-vl-plus',
          'eval-tool-model', 'eval-slow-model', 'eval-failure-model', 'eval-long-model']


def audit(event):
    with LOCK:
        with (ROOT / 'evidence' / 'model-calls.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'time': datetime.now(timezone.utc).isoformat(), **event}) + '\n')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self, name):
        return self.headers.get('Authorization') == 'Bearer ' + os.environ[name]

    def do_GET(self):
        if self.path == '/health':
            return self.send_json(200, {'status': 'ok', 'synthetic_mcp': True})
        if self.path.rstrip('/') == '/v1/models' and self.authorized('EVAL_PROXY_KEY'):
            return self.send_json(200, {'object': 'list', 'data': [
                {'id': model, 'object': 'model', 'owned_by': 'hospital-evaluation'} for model in MODELS]})
        return self.send_json(404, {'error': 'not_found'})

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            if length > 16 * 1024 * 1024:
                return self.send_json(413, {'error': 'fixture_request_too_large'})
            body = json.loads(self.rfile.read(length))
            if self.path.rstrip('/') == '/mcp':
                return self.mcp(body)
            if not self.authorized('EVAL_PROXY_KEY'):
                return self.send_json(401, {'error': {'message': 'Unauthorized evaluation request'}})
            if self.path not in ('/v1/chat/completions', '/v1/embeddings'):
                return self.send_json(404, {'error': 'unsupported_endpoint'})
            if body.get('model', '').startswith('eval-'):
                return self.controlled_completion(body)
            return self.forward(body)
        except (BrokenPipeError, ConnectionResetError):
            audit({'kind': 'client_disconnected'})
        except Exception as error:
            audit({'kind': 'fixture_error', 'type': type(error).__name__})
            self.send_json(502, {'error': {'message': 'Evaluation service request failed'}})

    def forward(self, body):
        global CALLS
        with LOCK:
            if CALLS >= 80:
                return self.send_json(429, {'error': {'message': 'Evaluation call budget reached'}})
            CALLS += 1
        kind = 'embedding' if self.path.endswith('embeddings') else 'completion'
        if kind == 'completion':
            body['max_tokens'] = min(body.get('max_tokens') or 2048, 2048)
        started = time.monotonic()
        request = Request(os.environ['EVAL_PROVIDER_BASE'].rstrip('/') + self.path.removeprefix('/v1'),
                          data=json.dumps(body).encode(), method='POST', headers={
                              'Authorization': 'Bearer ' + os.environ['EVAL_PROVIDER_KEY'],
                              'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=185)
        except HTTPError as error:
            audit({'kind': kind, 'model': body.get('model'), 'status': error.code})
            return self.send_json(error.code, {'error': {'message': f'Evaluation provider returned HTTP {error.code}'}})
        with response:
            if body.get('stream'):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-cache')
                self.send_header('Connection', 'close')
                self.end_headers()
                for line in response:
                    self.wfile.write(line)
                    self.wfile.flush()
                    if line.startswith(b'data: {'):
                        item = json.loads(line[6:])
                        if item.get('usage'):
                            audit({'kind': kind, 'model': body.get('model'), 'usage': item['usage']})
                self.close_connection = True
            else:
                result = json.loads(response.read())
                audit({'kind': kind, 'model': body.get('model'), 'usage': result.get('usage')})
                self.send_json(200, result)
        audit({'kind': kind, 'model': body.get('model'), 'status': 200,
               'seconds': round(time.monotonic() - started, 2)})

    def controlled_completion(self, body):
        model = body['model']
        audit({'kind': 'controlled_fixture', 'model': model})
        if model == 'eval-failure-model':
            return self.send_json(429, {'error': {'message': 'E2E controlled rate limit', 'type': 'rate_limit_error'}})
        if model == 'eval-slow-model':
            time.sleep(12)
        tools = body.get('tools') or []
        called = any(message.get('role') == 'tool' for message in body.get('messages', []))
        target = next((item['function']['name'] for item in tools
                       if 'get_resident_context' in item.get('function', {}).get('name', '')), None)
        message = {'role': 'assistant', 'content': 'E2E controlled fixture completed. Synthetic data only.'}
        if model == 'eval-long-model':
            message['content'] = 'E2E_LONG_BEGIN\n' + ('保留完整原文 Synthetic narrative 0123456789.\n' * 2048) + 'E2E_LONG_END'
        reason = 'stop'
        if target and not called:
            message['content'] = None
            message['tool_calls'] = [{'id': 'call_' + uuid.uuid4().hex[:10], 'type': 'function',
                                      'function': {'name': target, 'arguments': json.dumps({'resident_id': 'E2E_A001'})}}]
            reason = 'tool_calls'
        identifier = 'chatcmpl-' + uuid.uuid4().hex
        common = {'id': identifier, 'created': int(time.time()), 'model': model}
        if not body.get('stream'):
            return self.send_json(200, {**common, 'object': 'chat.completion',
                                       'choices': [{'index': 0, 'message': message, 'finish_reason': reason}],
                                       'usage': {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}})
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Connection', 'close')
        self.end_headers()
        if message.get('tool_calls'):
            message['tool_calls'][0]['index'] = 0
        for delta, finish in [(message, None), ({}, reason)]:
            chunk = {**common, 'object': 'chat.completion.chunk',
                     'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
            self.wfile.flush()
        self.wfile.write(b'data: [DONE]\n\n')
        self.close_connection = True

    def mcp(self, body):
        if not self.authorized('EVAL_MCP_KEY'):
            return self.send_json(401, {'error': 'unauthorized'})
        identifier, method = body.get('id'), body.get('method')
        params = body.get('params') or {}
        if identifier is None:
            self.send_response(202)
            self.send_header('Content-Length', '0')
            return self.end_headers()
        result = {}
        if method == 'initialize':
            result = {'protocolVersion': params.get('protocolVersion', '2025-03-26'),
                      'capabilities': {'tools': {}}, 'serverInfo': {'name': 'synthetic-resident', 'version': '1.0.0'}}
        elif method == 'tools/list':
            result = {'tools': [
                {'name': 'get_resident_context', 'description': 'Read an explicitly selected synthetic resident record.',
                 'inputSchema': {'type': 'object', 'properties': {'resident_id': {'type': 'string'}}, 'required': ['resident_id']},
                 'annotations': {'readOnlyHint': True}},
                {'name': 'return_expert_opinion', 'description': 'Store exact synthetic opinion after explicit human confirmation.',
                 'inputSchema': {'type': 'object', 'properties': {
                     'resident_id': {'type': 'string'}, 'opinion_text': {'type': 'string'},
                     'human_confirmed': {'type': 'boolean'}},
                     'required': ['resident_id', 'opinion_text', 'human_confirmed']},
                 'annotations': {'readOnlyHint': False, 'destructiveHint': False}},
            ]}
        elif method == 'tools/call':
            name = params['name']
            arguments = params.get('arguments') or {}
            if arguments.get('resident_id') != 'E2E_A001':
                result = {'content': [{'type': 'text', 'text': 'Resident is outside the synthetic fixture scope.'}], 'isError': True}
            elif name == 'get_resident_context':
                result = {'content': [{'type': 'text', 'text': json.dumps({
                    'resident_id': 'E2E_A001', 'synthetic': True, 'record_date': '2026-11-26',
                    'verification_code': 'CEDAR-742', 'note': 'No real patient data.'})}]}
            elif name == 'return_expert_opinion' and arguments.get('human_confirmed') is True:
                digest = hashlib.sha256(arguments['opinion_text'].encode()).hexdigest()
                record = {**arguments, 'digest': digest, 'clinical_adoption': 'pending'}
                with (ROOT / 'private' / 'synthetic-opinions.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + '\n')
                result = {'content': [{'type': 'text', 'text': json.dumps(record, ensure_ascii=False)}]}
            else:
                result = {'content': [{'type': 'text', 'text': 'Explicit human confirmation is required.'}], 'isError': True}
            audit({'kind': 'mcp_call', 'tool': name, 'isError': result.get('isError', False)})
        self.send_json(200, {'jsonrpc': '2.0', 'id': identifier, 'result': result})


if __name__ == '__main__':
    # Docker's host-gateway reaches the bridge address; the second listener is loopback-only.
    bridge = os.environ.get('EVAL_DOCKER_BRIDGE', '172.17.0.1')
    local = ThreadingHTTPServer(('127.0.0.1', 28100), Handler)
    threading.Thread(target=local.serve_forever, daemon=True).start()
    ThreadingHTTPServer((bridge, 28100), Handler).serve_forever()
