"""Cancellation persistence regressions; real source bodies, isolated storage I/O.

These tests do not start the native app, database, socket, or browser. Runtime
HTTP/UI tests are still needed to verify the warning actually reaches users.
"""
import ast
import asyncio
import copy
import logging
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope
from open_webui.utils.care_stream_checkpoint import cancelled_reply_patch, incomplete, queued_request_id


ROOT = Path(__file__).resolve().parents[1]


def output(text='final received text beyond checkpoint😀'):
    return [{'type': 'message', 'id': 'reply', 'role': 'assistant', 'status': 'in_progress',
             'content': [{'type': 'output_text', 'text': text}]}]


def source_tree(path):
    return ast.parse((ROOT / path).read_text(encoding='utf-8'))


def cancellation_body(namespace):
    tree = source_tree('backend/open_webui/utils/middleware.py')
    handler = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)
                   and node.name == 'streaming_chat_response_handler')
    selected = [node for node in ast.walk(handler) if isinstance(node, ast.AsyncFunctionDef)
                and node.name == 'save_cancelled_state']
    assert len(selected) == 1
    exec(compile(ast.Module(selected, type_ignores=[]), 'middleware.py', 'exec'), namespace)
    return namespace['save_cancelled_state']


def native_table(namespace):
    """Use the real native text conversion and merge, mocking only storage."""
    tree = source_tree('backend/open_webui/utils/misc.py')
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == 'get_output_text']
    assert len(selected) == 1
    exec(compile(ast.Module(selected, type_ignores=[]), 'misc.py', 'exec'), namespace)
    tree = source_tree('backend/open_webui/models/chats.py')
    table = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'ChatTable')
    names = {'_add_child_id_to_parent', 'upsert_message_to_history',
             'upsert_message_to_chat_by_id_and_message_id'}
    selected = [node for node in table.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in names]
    assert len(selected) == len(names)
    cls = ast.ClassDef(name='ChatTable', bases=[], keywords=[], body=selected, decorator_list=[])
    prefix = ast.parse('from __future__ import annotations').body
    module = ast.fix_missing_locations(ast.Module(body=[*prefix, cls], type_ignores=[]))
    exec(compile(module, 'chats.py', 'exec'), namespace)
    return namespace['ChatTable']


class CancelWarningTest(unittest.IsolatedAsyncioTestCase):
    def test_missing_saved_message_still_warns_without_inventing_content_or_usage(self):
        for missing in (None, {}, {'meta': None, 'error': None}):
            for receipt in (None, {}):
                with self.subTest(message=missing, usage=receipt):
                    with execution_scope(CareQueueExecution('queue', 'resident', 'chat', 2)):
                        result = cancelled_reply_patch('chat', missing, [], receipt)
                    self.assertTrue(result['done'])
                    self.assertTrue(incomplete(result))
                    self.assertEqual(result['output'], [])
                    self.assertNotIn('content', result)
                    self.assertNotIn('usage', result)
                    self.assertEqual(result['meta']['care_generation'],
                                     {'status': 'interrupted', 'queue_request_id': 'queue'})
                    self.assertIn('未完成内容', result['error']['content'])

    def test_queued_stop_keeps_exact_reported_zero_usage_and_does_not_mutate_it(self):
        receipt = {'input_tokens': 0, 'output_tokens': 0, 'incomplete': False, 'provider_detail': {'keep': 1}}
        original = copy.deepcopy(receipt)
        with execution_scope(CareQueueExecution('queue', 'resident', 'chat', 2)):
            result = cancelled_reply_patch('chat', {}, output(), receipt)
        self.assertEqual(result['usage'], {**receipt, 'incomplete': True})
        self.assertEqual(receipt, original)
        self.assertIsNot(result['usage'], receipt)
        self.assertNotIn('total_tokens', result['usage'])

    async def test_typed_scope_survives_shielded_cancellation_and_resets_afterward(self):
        self.assertIsNone(queued_request_id('chat'))
        with execution_scope(CareQueueExecution('queue', 'resident', 'chat', 2)):
            async def save():
                await asyncio.sleep(0)
                return cancelled_reply_patch('chat', None, output())
            result = await asyncio.shield(save())
        self.assertEqual(result['meta']['care_generation']['queue_request_id'], 'queue')
        self.assertIsNone(queued_request_id('chat'))

    async def test_actual_cancel_body_reads_only_typed_current_chat_and_keeps_native_patch(self):
        scopes = (None, {'chat_id': 'chat', 'request_id': 'forged'},
                  SimpleNamespace(chat_id='chat', request_id='forged'),
                  CareQueueExecution('other-queue', 'resident', 'other-chat', 1),
                  CareQueueExecution('queue', 'resident', 'chat', 2))
        for scope in scopes:
            with self.subTest(scope=scope):
                values = output()
                chats = SimpleNamespace(get_message_by_id_and_message_id=AsyncMock(return_value=None),
                                        upsert_message_to_chat_by_id_and_message_id=AsyncMock(return_value=True))
                emit = AsyncMock()
                clear = AsyncMock()
                save = cancellation_body({'full_output': lambda: values, 'save_to_chat': True,
                    'metadata': {'chat_id': 'chat', 'message_id': 'reply'}, 'Chats': chats,
                    'usage': {'output_tokens': 0}, 'event_emitter': emit, 'clear_response_stream': clear,
                    'request': SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None))),
                    'response_stream_task_id': 'task'})
                with execution_scope(scope):
                    await asyncio.shield(save())
                args = chats.upsert_message_to_chat_by_id_and_message_id.await_args.args
                self.assertEqual(args[:2], ('chat', 'reply'))
                patch = args[2]
                self.assertEqual(patch['output'][0]['status'], 'incomplete')
                self.assertEqual(patch['usage'], {'output_tokens': 0, 'incomplete': True})
                if isinstance(scope, CareQueueExecution) and scope.chat_id == 'chat':
                    chats.get_message_by_id_and_message_id.assert_awaited_once_with('chat', 'reply')
                    self.assertTrue(incomplete(patch))
                    self.assertIn('未完成内容', patch['error']['content'])
                else:
                    chats.get_message_by_id_and_message_id.assert_not_awaited()
                    self.assertEqual(patch, {'done': True, 'output': values,
                                            'usage': {'output_tokens': 0, 'incomplete': True}})
                emit.assert_awaited_once_with({'type': 'chat:tasks:cancel', 'data': {'output': values}})
                clear.assert_awaited_once_with(None, 'task')

    async def test_unsaved_cancel_body_skips_storage_and_completes_cleanup(self):
        chats = SimpleNamespace(get_message_by_id_and_message_id=AsyncMock(),
                                upsert_message_to_chat_by_id_and_message_id=AsyncMock())
        clear = AsyncMock()
        save = cancellation_body({'full_output': lambda: [], 'save_to_chat': False,
            'metadata': {'chat_id': 'local:chat', 'message_id': 'reply'}, 'Chats': chats,
            'usage': None, 'event_emitter': AsyncMock(), 'clear_response_stream': clear,
            'request': SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None))),
            'response_stream_task_id': 'task'})
        with execution_scope(CareQueueExecution('queue', 'resident', 'local:chat', 1)):
            await save()
        chats.get_message_by_id_and_message_id.assert_not_awaited()
        chats.upsert_message_to_chat_by_id_and_message_id.assert_not_awaited()
        clear.assert_awaited_once_with(None, 'task')

    async def test_metadata_read_failure_keeps_native_save_cleanup_and_body_free_log(self):
        values = output()
        chats = SimpleNamespace(
            get_message_by_id_and_message_id=AsyncMock(side_effect=OSError('sensitive-storage-detail')),
            upsert_message_to_chat_by_id_and_message_id=AsyncMock(return_value=True))
        clear = AsyncMock()
        logger = logging.getLogger('cancel-warning-read-test')
        save = cancellation_body({'full_output': lambda: values, 'save_to_chat': True,
            'metadata': {'chat_id': 'chat', 'message_id': 'reply'}, 'Chats': chats,
            'usage': {'output_tokens': 3}, 'event_emitter': AsyncMock(), 'clear_response_stream': clear,
            'request': SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None))),
            'response_stream_task_id': 'task', 'log': logger})
        with execution_scope(CareQueueExecution('queue', 'resident', 'chat', 1)):
            with self.assertLogs(logger, level='ERROR') as captured:
                await save()
        chats.get_message_by_id_and_message_id.assert_awaited_once_with('chat', 'reply')
        chats.upsert_message_to_chat_by_id_and_message_id.assert_awaited_once_with(
            'chat', 'reply', {'done': True, 'output': values,
                              'usage': {'output_tokens': 3, 'incomplete': True}})
        self.assertEqual(values[0]['status'], 'incomplete')
        clear.assert_awaited_once_with(None, 'task')
        logs = ' '.join(captured.output)
        self.assertIn('OSError', logs)
        self.assertNotIn('sensitive-storage-detail', logs)
        self.assertNotIn(values[0]['content'][0]['text'], logs)

    async def test_native_merge_preserves_author_sources_metadata_and_full_received_text(self):
        original = {'id': 'reply', 'role': 'assistant', 'content': 'old checkpoint',
                    'user_id': 'original-author', 'timestamp': 123, 'parentId': 'parent', 'childrenIds': [],
                    'sources': [{'id': 'source-original'}], 'files': [{'id': 'file-original'}],
                    'meta': {'params': {'temperature': 0}, 'voice': {'speech': 'keep'}, 'task_id': 'task'}}
        rows = {'reply': copy.deepcopy(original)}
        writes = []
        async def read(chat_id, ids, **kwargs):
            return {mid: copy.deepcopy(rows[mid]) for mid in ids if mid in rows}
        async def write(mid, chat_id, author, message, **kwargs):
            writes.append((mid, chat_id, author, copy.deepcopy(message)))
            rows[mid] = copy.deepcopy(message)
        store = SimpleNamespace(get_messages_map_by_message_ids=read, upsert_message=write)
        table_type = native_table({'ChatMessages': store, 'time': time,
                                  'ChatModel': SimpleNamespace(model_validate=lambda value: value)})
        table = table_type()
        table._clean_null_bytes = lambda value: value
        @asynccontextmanager
        async def transaction(chat_id):
            self.assertEqual(chat_id, 'chat')
            yield object(), SimpleNamespace(user_id='different-chat-owner', current_message_id='reply', updated_at=0)
        table._chat_transaction = transaction
        values = output()
        with execution_scope(CareQueueExecution('queue', 'resident', 'chat', 1)):
            patch = cancelled_reply_patch('chat', copy.deepcopy(original), values)
            result = await table.upsert_message_to_chat_by_id_and_message_id('chat', 'reply', patch)
        self.assertIsNotNone(result)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][:3], ('reply', 'chat', 'original-author'))
        saved = rows['reply']
        self.assertEqual(saved['content'], values[0]['content'][0]['text'])
        self.assertNotEqual(saved['content'], original['content'])
        self.assertEqual(saved['output'], values)
        self.assertTrue(saved['done'])
        self.assertTrue(incomplete(saved))
        for field in ('user_id', 'timestamp', 'parentId', 'childrenIds', 'sources', 'files'):
            self.assertEqual(saved[field], original[field])
        for field in ('params', 'voice', 'task_id'):
            self.assertEqual(saved['meta'][field], original['meta'][field])
        self.assertIn('未完成内容', saved['error']['content'])
        self.assertNotIn('usage', saved)


if __name__ == '__main__':
    unittest.main()
