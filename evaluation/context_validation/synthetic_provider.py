"""Deterministic transport fixtures. Never forwards to external model services."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import time
from uuid import uuid4

ROOT = Path('/root/care-context-qa-20261205')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, value):
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def do_GET(self):
        self.respond({'object': 'list', 'data': [{'id': 'eval-context-model', 'object': 'model', 'owned_by': 'synthetic-fixture'}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        with (ROOT / 'synthetic-provider-requests.jsonl').open('a') as stream:
            stream.write(json.dumps({'time': time.time(), 'payload': payload}, ensure_ascii=False) + '\n')
        if self.path.endswith('/embeddings'):
            values = payload.get('input', [])
            values = [values] if isinstance(values, str) else values
            return self.respond({'data': [{'index': i, 'embedding': [0.0]*8, 'object': 'embedding'} for i in range(len(values))], 'model': 'synthetic-embedding'})
        messages = payload.get('messages', [])
        last = next((m.get('content', '') for m in reversed(messages) if m.get('role') == 'user'), '')
        text = '\n'.join(m['content'] for m in messages if isinstance(m.get('content'), str))
        finish_reason = 'stop'
        if '原资料的分段证据索引' in text:
            markers = list(dict.fromkeys(re.findall(r'SYNTH_[A-Z0-9_]+', last)))
            answer = '' if 'SYNTH_SOURCE_READ_FAIL' in last else '合成分段索引，非原文或确认事实：' + '；'.join(markers)
        elif 'Clinical handover summary for clinicians' in text:
            if 'SYNTH_SUMMARY_LENGTH' in text:
                answer, finish_reason = '合成截断摘要，有正文但未完成', 'length'
            elif 'SYNTH_SUMMARY_FAIL' in text:
                answer = ''
            else:
                markers = list(dict.fromkeys(re.findall(r'SYNTH_[A-Z0-9_]+', text)))
                answer = '派生交接摘要，历史资料不等于当前事实。来源标记：' + '；'.join(markers)
        else:
            time.sleep(12 if isinstance(last, str) and 'SYNTH_BROWSER_QUEUE' in last else 1)
            answer = '合成传输验证回复，非临床建议。已接收：' + (last if isinstance(last, str) else '多模态消息')
        identifier = 'fixture-' + uuid4().hex
        usage = {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120}
        if payload.get('stream'):
            self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
            for value in [
                {'id': identifier, 'object': 'chat.completion.chunk', 'model': 'eval-context-model', 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': answer}, 'finish_reason': None}]},
                {'id': identifier, 'object': 'chat.completion.chunk', 'model': 'eval-context-model', 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': usage}]:
                self.wfile.write(('data: ' + json.dumps(value, ensure_ascii=False) + '\n\n').encode()); self.wfile.flush()
            self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()
        else:
            self.respond({'id': identifier, 'object': 'chat.completion', 'model': 'eval-context-model',
                          'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': answer}, 'finish_reason': finish_reason}], 'usage': usage})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--bind', required=True)
    args = parser.parse_args()
    ThreadingHTTPServer((args.bind, 28186), Handler).serve_forever()
