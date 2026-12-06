"""Actual dispatcher function keeps progressing during a blocked sidecar retry."""
import ast
import asyncio
import copy
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_queue.py'


def functions(names,namespace):
    tree=ast.parse(SOURCE.read_text(encoding='utf-8'))
    nodes=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in names]
    assert len(nodes)==len(names)
    exec(compile(ast.Module(nodes,type_ignores=[]),str(SOURCE),'exec'),namespace)


class Node:
    def __getattr__(self,name):return self
    def __getitem__(self,key):return self
    def __eq__(self,value):return self
    def __lt__(self,value):return self
    def __call__(self,*args,**kwargs):return self


class RecoveryDispatchTest(unittest.IsolatedAsyncioTestCase):
    def test_client_cannot_create_recovery_marker_or_mutate_other_payload(self):
        namespace={'copy':copy}
        functions({'native_payload'},namespace)
        payload={'_usage_recovery_pending':True,'_usage_recovery_actor':'forged-admin',
                 'user_message':{'content':'保留原文','files':[]},'features':{'native_tools':True}}
        saved=namespace['native_payload'](payload)
        self.assertNotIn('_usage_recovery_pending',saved)
        self.assertNotIn('_usage_recovery_actor',saved)
        self.assertEqual(saved['user_message'],payload['user_message'])
        saved['user_message']['files'].append('later')
        self.assertEqual(payload['user_message']['files'],[])

    async def test_slow_sidecar_does_not_block_dispatch_or_spawn_overlapping_batches(self):
        progressed=asyncio.Event();blocked=asyncio.Event();stopped=asyncio.Event()
        counts={'ticks':0,'batches':0}
        async def sidecar():
            counts['batches']+=1
            try:await blocked.wait()
            finally:stopped.set()
        async def deliver():
            counts['ticks']+=1
            if counts['ticks']>=3:progressed.set()
        real_sleep=asyncio.sleep
        async def sleep(_):await real_sleep(.001)
        class DB:
            async def scalars(self,*args):return SimpleNamespace(all=lambda:[])
            async def commit(self):pass
        @asynccontextmanager
        async def database():yield DB()
        outbox=ModuleType('open_webui.utils.care_outbox');outbox.deliver_events=deliver
        tasks=ModuleType('open_webui.tasks');tasks.create_task=None
        clock=[10]
        def monotonic():clock[0]+=10;return clock[0]
        namespace={'asyncio':SimpleNamespace(create_task=asyncio.create_task,gather=asyncio.gather,
            sleep=sleep,CancelledError=asyncio.CancelledError), 'time':SimpleNamespace(monotonic=monotonic,time=lambda:100),
            'get_async_db':database,'select':Node(),'CareChatLane':Node(),'CareChatRequest':Node(),
            'reconcile_pending_usage':sidecar,'log':logging.getLogger('recovery-dispatch-test')}
        functions({'worker_loop'},namespace)
        # SQLAlchemy is available in the runtime image; this fake only supplies
        # expression builders to avoid importing any application DB on the host.
        sql=ModuleType('sqlalchemy');sql.or_=sql.and_=Node()
        with patch.dict(sys.modules,{'open_webui.tasks':tasks,'open_webui.utils.care_outbox':outbox,'sqlalchemy':sql}):
            worker=asyncio.create_task(namespace['worker_loop'](SimpleNamespace()))
            try:
                await asyncio.wait_for(progressed.wait(),1)
                self.assertEqual(counts['batches'],1)
                self.assertFalse(stopped.is_set())
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):await worker
            self.assertTrue(stopped.is_set(),'worker shutdown must cancel and await its retry task')


if __name__=='__main__':unittest.main()
