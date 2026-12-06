import asyncio
import copy
import unittest
from unittest.mock import AsyncMock, patch

from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope,bound_request_id
from open_webui.utils.care_stream_checkpoint import queued_checkpoint,incomplete,interrupted_reply_patch,StreamCheckpoint,cancelled_reply_patch


class StreamCheckpointTest(unittest.IsolatedAsyncioTestCase):
    def test_native_user_stop_is_unchanged_outside_the_typed_current_chat(self):
        output=self.output('last received text');usage={'output_tokens':12}
        baseline={'done':True,'output':output,'usage':{**usage,'incomplete':True}}
        source={'meta':{'private':'existing'}}
        self.assertEqual(cancelled_reply_patch('chat',source,output,usage),baseline)
        with execution_scope({'chat_id':'chat','request_id':'forged'}):
            self.assertEqual(cancelled_reply_patch('chat',source,output,usage),baseline)
        with execution_scope(CareQueueExecution('real','resident','foreign',1)):
            self.assertEqual(cancelled_reply_patch('chat',source,output,usage),baseline)

    def test_queued_user_stop_marks_incomplete_without_replaying_stale_checkpoint_text(self):
        source={'content':'older checkpoint','meta':{'params':{'temperature':0}},'user_id':'author'}
        output=self.output('newer complete received prefix😀');original=copy.deepcopy(source)
        with execution_scope(CareQueueExecution('real','resident','chat',2)):
            patch=cancelled_reply_patch('chat',source,output)
        self.assertNotIn('content',patch)
        self.assertNotIn('usage',patch)
        self.assertEqual(patch['output'],output)
        self.assertEqual(patch['meta']['care_generation'],{'status':'interrupted','queue_request_id':'real'})
        self.assertEqual(patch['meta']['params'],{'temperature':0})
        self.assertIn('未完成内容',patch['error']['content'])
        self.assertTrue(incomplete(patch));self.assertEqual(source,original)
        patch['meta']['params']['temperature']=1
        self.assertEqual(source['meta']['params']['temperature'],0)

    def test_queued_user_stop_keeps_original_error_and_does_not_invent_usage(self):
        source={'error':{'content':'original error'}}
        with execution_scope(CareQueueExecution('real','resident','chat',2)):
            patch=cancelled_reply_patch('chat',source,[],{})
        self.assertEqual(patch['error'],source['error']);self.assertNotIn('usage',patch)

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

    async def test_tool_reasoning_and_empty_text_do_not_consume_checkpoint_interval(self):
        write=AsyncMock(return_value=True);clock=unittest.mock.Mock(return_value=0)
        checkpoint=StreamCheckpoint(write,clock)
        for output in ([],[{'type':'function_call','arguments':'secret'}],
                [{'type':'reasoning','content':[{'type':'output_text','text':'reasoning'}]}],
                self.output(''),[None,{'type':'message','content':[None,{'type':'input_text','text':'input'}]}]):
            self.assertFalse(await checkpoint.maybe(output))
        clock.assert_not_called();write.assert_not_awaited()
        self.assertTrue(await checkpoint.maybe(self.output()))

    async def test_exception_is_body_free_and_retries_at_exact_interval(self):
        now=[0.0];write=AsyncMock(side_effect=[OSError('private-storage-detail'),True])
        checkpoint=StreamCheckpoint(write,lambda:now[0]);output=self.output('private-patient-body')
        with self.assertLogs('open_webui.utils.care_stream_checkpoint',level='ERROR') as logs:
            self.assertFalse(await checkpoint.maybe(output))
        self.assertIsNone(checkpoint.saved)
        self.assertIn('OSError',' '.join(logs.output))
        self.assertNotIn('private-storage-detail',' '.join(logs.output))
        self.assertNotIn('private-patient-body',' '.join(logs.output))
        now[0]=.999;self.assertFalse(await checkpoint.maybe(output))
        now[0]=1;self.assertTrue(await checkpoint.maybe(output))
        self.assertEqual(write.await_count,2)

    async def test_cancellation_is_not_swallowed_or_recorded_as_saved(self):
        checkpoint=StreamCheckpoint(AsyncMock(side_effect=asyncio.CancelledError),lambda:0)
        with self.assertRaises(asyncio.CancelledError):await checkpoint.maybe(self.output())
        self.assertIsNone(checkpoint.saved)

    def test_incomplete_classification_retains_each_protocol_signal(self):
        for message in ({'done':False},{'done':True,'error':{'content':'stopped'}},
                {'done':True,'meta':{'care_generation':{'status':'interrupted'}}},
                *({'done':True,'output':[None,{'type':'message','status':status}]} for status in
                    ('in_progress','incomplete','failed','cancelled'))):
            with self.subTest(message=message):self.assertTrue(incomplete(message))
        for message in ({},{'done':True},{'done':True,'output':[{'type':'message','status':'completed'}]},
                {'done':True,'output':[{'type':'function_call','status':'in_progress'}]}):
            with self.subTest(message=message):self.assertFalse(incomplete(message))

    def test_recovery_keeps_existing_error_and_detaches_nested_metadata(self):
        source={'done':False,'error':{'content':'original provider error'},
            'meta':{'existing':{'nested':['original']},'care_generation':{'status':'old'}}}
        result=interrupted_reply_patch(source,'request',[])
        self.assertEqual(result['error'],source['error']);self.assertEqual(result['content'],'')
        self.assertEqual(result['meta']['care_generation'],{'status':'interrupted','queue_request_id':'request'})
        result['meta']['existing']['nested'].append('new')
        self.assertEqual(source['meta']['existing']['nested'],['original'])


if __name__=='__main__':unittest.main()
