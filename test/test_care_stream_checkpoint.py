import asyncio
import copy
import unittest
from unittest.mock import AsyncMock, patch

from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope,bound_request_id
from open_webui.utils.care_stream_checkpoint import queued_checkpoint,incomplete,interrupted_reply_patch


class StreamCheckpointTest(unittest.IsolatedAsyncioTestCase):
    def test_usage_binding_cannot_be_supplied_by_client_or_cross_archive(self):
        self.assertIsNone(bound_request_id('chat','person'))
        with execution_scope({'request_id':'forged','chat_id':'chat','resident_id':'person'}):
            self.assertIsNone(bound_request_id('chat','person'))
        with execution_scope(CareQueueExecution('real','person','chat',3)):
            self.assertEqual(bound_request_id('chat','person'),'real')
            self.assertIsNone(bound_request_id('other','person'))
            self.assertIsNone(bound_request_id('chat','other'))
    def test_recovery_preserves_partial_body_and_marks_protocol_done_as_incomplete(self):
        source={'done':False,'content':'原始片段😀','output':self.output('原始片段😀'),
                'meta':{'existing':'preserve'},'user_id':'author','timestamp':42}
        original=copy.deepcopy(source)
        patch=interrupted_reply_patch(source,'request',copy.deepcopy(source['output']))
        self.assertEqual(patch['content'],source['content']);self.assertEqual(patch['output'],source['output'])
        self.assertTrue(patch['done']);self.assertTrue(incomplete({**source,**patch}))
        self.assertEqual(patch['meta']['existing'],'preserve');self.assertTrue(patch['error'])
        self.assertEqual(source,original)

    def output(self, text='未完成的原文😀'):
        return [{'type':'message','id':'m','status':'in_progress','role':'assistant',
                 'content':[{'type':'output_text','text':text}]}]

    async def test_only_server_bound_current_queue_can_checkpoint(self):
        write=AsyncMock(return_value=True)
        await queued_checkpoint('chat',write).maybe(self.output())
        write.assert_not_awaited()
        with execution_scope({'chat_id':'chat'}):
            await queued_checkpoint('chat',write).maybe(self.output())
        write.assert_not_awaited()
        with execution_scope(CareQueueExecution('request','resident','other',1)):
            await queued_checkpoint('chat',write).maybe(self.output())
        write.assert_not_awaited()
        with execution_scope(CareQueueExecution('request','resident','chat',1)):
            checkpoint=queued_checkpoint('chat',write,clock=lambda:0)
            self.assertTrue(await checkpoint.maybe(self.output()))
        write.assert_awaited_once()

    async def test_first_text_and_changed_interval_are_saved_as_independent_snapshots(self):
        now=[0.0];saved=[]
        async def write(output):saved.append(output);return True
        with execution_scope(CareQueueExecution('r','person','chat',1)):
            checkpoint=queued_checkpoint('chat',write,clock=lambda:now[0])
            self.assertFalse(await checkpoint.maybe([]))
            output=self.output();original=copy.deepcopy(output)
            self.assertTrue(await checkpoint.maybe(output))
            output[0]['content'][0]['text']+='后续'
            now[0]=.5;self.assertFalse(await checkpoint.maybe(output))
            self.assertEqual(saved[0],original)
            now[0]=1.1;self.assertTrue(await checkpoint.maybe(output))
            now[0]=3;self.assertFalse(await checkpoint.maybe(output))
            self.assertEqual(len(saved),2)

    async def test_failed_write_is_not_a_success_and_can_retry_without_dropping_text(self):
        now=[0.0];write=AsyncMock(side_effect=[False,True])
        with execution_scope(CareQueueExecution('r','person','chat',1)):
            checkpoint=queued_checkpoint('chat',write,clock=lambda:now[0])
            output=self.output();original=copy.deepcopy(output)
            self.assertFalse(await checkpoint.maybe(output))
            now[0]=.5;self.assertFalse(await checkpoint.maybe(output))
            now[0]=1.1;self.assertTrue(await checkpoint.maybe(output))
            self.assertEqual(output,original);self.assertEqual(write.await_count,2)


if __name__=='__main__':unittest.main()
