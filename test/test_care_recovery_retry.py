"""Actual recovery sidecar function with isolated DB/usage faults; no app startup."""
import ast
import asyncio
import copy
import logging
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


class RecoveryRetryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.row=SimpleNamespace(id='request',resident_id='resident',payload={
            '_usage_recovery_pending':True,'_usage_recovery_actor':'operator','unrelated':{'keep':True}})
        self.resident=SimpleNamespace(chat_id='chat')
        self.store=SimpleNamespace(interrupt_queue=Mock(return_value=['call']))
        self.first=SimpleNamespace(scalar=AsyncMock(return_value=self.row),get=AsyncMock(return_value=self.resident))
        self.second=SimpleNamespace(scalar=AsyncMock(return_value=self.row),commit=AsyncMock())
        self.sessions=[self.first,self.second]
        @asynccontextmanager
        async def get_db():
            db=self.sessions.pop(0)
            before=copy.deepcopy(self.row.payload) if self.row else None
            try:yield db
            except BaseException:
                if self.row:self.row.payload=before
                raise
        query=Mock();query.where.return_value=query;query.with_for_update.return_value=query
        namespace={'asyncio':asyncio,'get_async_db':get_db,'select':Mock(return_value=query),
            'CareChatRequest':SimpleNamespace(id='id'),'Resident':object(),
            'log':logging.getLogger('recovery-retry-test')}
        source=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_queue.py'
        tree=ast.parse(source.read_text(encoding='utf-8'))
        selected=[node for node in tree.body if isinstance(node,ast.AsyncFunctionDef)
            and node.name=='reconcile_recovered_usage']
        self.assertEqual(len(selected),1)
        exec(compile(ast.Module(selected,type_ignores=[]),str(source),'exec'),namespace)
        self.reconcile=namespace['reconcile_recovered_usage']
        self.module_patch=patch.dict(sys.modules,{'open_webui.utils.care_usage':SimpleNamespace(UsageStore=lambda:self.store)})
        self.module_patch.start();self.addCleanup(self.module_patch.stop)

    async def test_missing_row_or_absent_marker_is_noop(self):
        self.first.scalar.return_value=None
        await self.reconcile('request');self.store.interrupt_queue.assert_not_called()
        self.row.payload.pop('_usage_recovery_pending')
        self.sessions=[self.first];self.first.scalar.return_value=self.row
        await self.reconcile('request');self.store.interrupt_queue.assert_not_called()
        self.first.get.assert_not_awaited();self.second.commit.assert_not_awaited()

    async def test_missing_resident_keeps_durable_marker_for_later_resolution(self):
        self.first.get.return_value=None
        await self.reconcile('request')
        self.assertTrue(self.row.payload['_usage_recovery_pending'])
        self.store.interrupt_queue.assert_not_called();self.second.commit.assert_not_awaited()

    async def test_success_uses_saved_binding_and_removes_only_recovery_fields(self):
        await self.reconcile('request')
        self.store.interrupt_queue.assert_called_once_with('request','resident','chat','operator')
        self.assertEqual(self.row.payload,{'unrelated':{'keep':True}})
        self.second.commit.assert_awaited_once()

    async def test_sidecar_failure_keeps_marker_logs_only_error_type_and_retries(self):
        self.store.interrupt_queue.side_effect=OSError('private-path-and-body')
        with self.assertLogs('recovery-retry-test',level='ERROR') as logs:
            await self.reconcile('request')
        self.assertTrue(self.row.payload['_usage_recovery_pending'])
        self.second.commit.assert_not_awaited()
        self.assertIn('OSError',' '.join(logs.output));self.assertNotIn('private-path-and-body',' '.join(logs.output))
        self.store.interrupt_queue.side_effect=None;self.sessions=[self.first,self.second]
        await self.reconcile('request')
        self.assertNotIn('_usage_recovery_pending',self.row.payload)
        self.assertEqual(self.store.interrupt_queue.call_count,2)

    async def test_marker_commit_failure_keeps_marker_and_next_attempt_repeats_safely(self):
        self.second.commit.side_effect=OSError('db unavailable')
        with self.assertLogs('recovery-retry-test',level='ERROR'):await self.reconcile('request')
        self.assertTrue(self.row.payload['_usage_recovery_pending'])
        self.second.commit.side_effect=None;self.sessions=[self.first,self.second]
        await self.reconcile('request')
        self.assertEqual(self.row.payload,{'unrelated':{'keep':True}})
        self.assertEqual(self.store.interrupt_queue.call_count,2)

    async def test_other_worker_already_cleared_marker_does_not_commit_stale_payload(self):
        self.second.scalar.return_value=SimpleNamespace(payload={'unrelated':'newer'})
        await self.reconcile('request')
        self.store.interrupt_queue.assert_called_once()
        self.second.commit.assert_not_awaited()
        self.assertEqual(self.second.scalar.return_value.payload,{'unrelated':'newer'})

    async def test_database_failure_is_deferred_and_does_not_touch_usage(self):
        self.first.scalar.side_effect=OSError('database private detail')
        with self.assertLogs('recovery-retry-test',level='ERROR'):await self.reconcile('request')
        self.store.interrupt_queue.assert_not_called()
        self.assertTrue(self.row.payload['_usage_recovery_pending'])


if __name__=='__main__':unittest.main()
