"""Exercise the actual transport wrapper + line parser without importing the app DB."""
import ast
import asyncio
import hashlib
import json
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
import test_care_trace as storage
import test_care_usage as accounting

trace = storage.trace

BASE = Path(__file__).resolve().parents[1] / 'backend/open_webui/utils'


def functions(filename, names, namespace):
    tree = ast.parse((BASE / filename).read_text(encoding='utf-8'))
    selected = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    prefix = ast.parse('from __future__ import annotations').body
    exec(compile(ast.Module(prefix + selected, type_ignores=[]), filename, 'exec'), namespace)


class StreamIntegration(unittest.IsolatedAsyncioTestCase):
    setUp = storage.TraceTest.setUp
    tearDown = storage.TraceTest.tearDown
    span = storage.TraceTest.span
    async def test_usage_is_captured_with_diagnostics_disabled_or_enabled(self):
        namespace = {'hashlib': hashlib, 'log': logging.getLogger('usage-transport-fixture'),
                     'CHAT_STREAM_RESPONSE_CHUNK_MAX_BUFFER_SIZE': None}
        functions('misc.py', {'stream_chunks_handler'}, namespace)
        functions('session_pool.py', {'stream_wrapper', 'cleanup_response'}, namespace)
        store = accounting.usage.UsageStore(Path(self.directory.name)/'usage.sqlite')
        payload = b'data: {"usage":{"prompt_tokens":101,"completion_tokens":9}}\n\ndata: [DONE]\n\n'
        class Reader:
            async def iter_chunks(self):
                for piece in (payload[:27],payload[27:]):yield piece,False
        for capture in (False,True):
            identifier=store.start({'hospital_id':'synthetic-hospital'},provider='unknown',model='synthetic')
            call=accounting.usage.UsageCall(store,identifier)
            response=SimpleNamespace(content=Reader(),closed=False)
            def close():response.closed=True
            response.close=close
            span=self.span() if capture else None
            received=b''.join([part async for part in namespace['stream_wrapper'](response,trace=span,usage=call)])
            self.assertEqual(received,payload);self.assertTrue(response.closed)
        result=store.snapshot(0,9999999999)
        self.assertEqual(result['totals']['calls'],2);self.assertEqual(result['totals']['total_tokens'],220)

    async def test_consumer_close_finalizes_nested_accounting_before_response_cleanup(self):
        namespace = {'hashlib': hashlib, 'log': logging.getLogger('usage-cancel-fixture'),
                     'CHAT_STREAM_RESPONSE_CHUNK_MAX_BUFFER_SIZE': None}
        functions('misc.py', {'stream_chunks_handler'}, namespace)
        functions('session_pool.py', {'stream_wrapper', 'cleanup_response'}, namespace)
        store=accounting.usage.UsageStore(Path(self.directory.name)/'usage.sqlite')
        identifier=store.start({},provider='unknown',model='synthetic')
        class Reader:
            async def iter_chunks(self):
                yield b'data: {"usage":{"prompt_tokens":11,"completion_tokens":3}}\n\n',False
                yield b'data: [DONE]\n\n',False
        response=SimpleNamespace(content=Reader(),closed=False)
        def close():response.closed=True
        response.close=close
        stream=namespace['stream_wrapper'](response,trace=self.span(),usage=accounting.usage.UsageCall(store,identifier))
        await anext(stream);await stream.aclose()
        row=store.snapshot(0,9999999999)['calls'][0]
        self.assertEqual(row['status'],'interrupted');self.assertIsNotNone(row['ended_at'])
        self.assertTrue(response.closed)

    def test_clinical_summary_rejects_nonempty_truncation_and_incomplete_responses(self):
        class JSONResponse:
            def __init__(self, value):self.body = json.dumps(value).encode()
        namespace = {'JSONResponse': JSONResponse, 'JSONCodec': SimpleNamespace(loads=json.loads)}
        functions('context_compaction.py', {'_response_text'}, namespace)
        text = namespace['_response_text']
        truncated = {'choices': [{'finish_reason': 'length', 'message': {'content': '有正文但未完成'}}]}
        self.assertEqual(text(truncated, require_complete=True), '')
        self.assertTrue(text(truncated))  # Ordinary upstream behavior is unchanged.
        complete = {'choices': [{'finish_reason': 'stop', 'message': {'content': '完整摘要'}}]}
        self.assertEqual(text(JSONResponse(complete), require_complete=True), '完整摘要')
        for status in ('incomplete', 'failed', None):
            self.assertEqual(text({'status': status, 'output': [{'type': 'message', 'status': 'completed',
                'content': [{'type': 'output_text', 'text': '不完整'}]}]}, require_complete=True), '')
        response = {'status': 'completed', 'output': [{'type': 'message', 'status': 'completed',
            'content': [{'type': 'output_text', 'text': '完整'}]}]}
        self.assertEqual(text(response, require_complete=True), '完整')
    async def test_line_filter_difference_is_observable_and_original_capture_is_lossless(self):
        namespace = {'hashlib': hashlib, 'log': logging.getLogger('transport-fixture'),
                     'CHAT_STREAM_RESPONSE_CHUNK_MAX_BUFFER_SIZE': 64}
        functions('misc.py', {'stream_chunks_handler'}, namespace)
        functions('session_pool.py', {'stream_wrapper', 'cleanup_response'}, namespace)
        chunks = [b'data: ' + b'x' * 100000, b'\n\n', b'data: [DONE]\n\n']
        class Reader:
            async def iter_chunks(self):
                for chunk in chunks: yield chunk, False
        response = SimpleNamespace(content=Reader(), closed=False)
        def close(): response.closed = True
        response.close = close
        span = self.span()
        await span.save(request='{}')
        delivered = b''.join([part async for part in namespace['stream_wrapper'](response, trace=span)])
        self.assertEqual(trace.read_blob(span.record['response']['sha256']), b''.join(chunks))
        self.assertNotIn(b'x' * 100000, delivered)
        self.assertTrue(span.record['delivery_changed'])
        self.assertTrue(span.record['capture_complete'])
        self.assertTrue(response.closed)

    async def test_upstream_cancellation_releases_response_and_retains_partial_evidence(self):
        namespace = {'hashlib': hashlib, 'log': logging.getLogger('transport-fixture'),
                     'CHAT_STREAM_RESPONSE_CHUNK_MAX_BUFFER_SIZE': None}
        functions('misc.py', {'stream_chunks_handler'}, namespace)
        functions('session_pool.py', {'stream_wrapper', 'cleanup_response'}, namespace)
        class Reader:
            async def iter_chunks(self):
                yield b'data: synthetic partial\n\n', False
                raise asyncio.CancelledError
        response = SimpleNamespace(content=Reader(), closed=False)
        def close(): response.closed = True
        response.close = close
        span = self.span()
        await span.save(request='{}')
        with self.assertRaises(asyncio.CancelledError):
            _ = [part async for part in namespace['stream_wrapper'](response, trace=span)]
        self.assertTrue(response.closed)
        self.assertFalse(span.record['capture_complete'])
        self.assertEqual(trace.read_blob(span.record['response']['sha256']), b'data: synthetic partial\n\n')


if __name__ == '__main__':
    import unittest
    unittest.main()
