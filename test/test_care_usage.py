"""Supplier-shaped receipts and durable multi-attempt accounting; no model calls."""
import asyncio
import importlib.util
import json
import os
import csv
import io
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('care_usage_subject',Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_usage.py')
usage=importlib.util.module_from_spec(spec);spec.loader.exec_module(usage)


class UsageTest(unittest.IsolatedAsyncioTestCase):
    def queued_call(self,request='queue-a',reserve=12345):
        return self.store.start({'hospital_id':'hospital-a','resident_id':'synthetic-person','chat_id':'chat-a',
            'actor_id':'doctor','queue_request_id':request},provider='dashscope.aliyuncs.com',
            model='deepseek-v4.1-flash-1017',started_at=self.start,reserve_nano=reserve)

    def test_explicit_recovery_closes_only_exact_queue_scope_without_fabricating_usage(self):
        selected=self.queued_call();other=self.queued_call('queue-b');raw=self.begin()
        stopped=self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        self.assertEqual(stopped,[selected])
        rows={row['id']:row for row in self.snapshot()['calls']}
        row=rows[selected]
        self.assertIsNotNone(row['ended_at']);self.assertEqual(row['status'],'interrupted')
        self.assertEqual(row['coverage'],'not_reported');self.assertIsNone(row['estimated_nano_cny'])
        self.assertEqual(row['reserved_nano_cny'],12345);self.assertEqual(row['usage'],{})
        self.assertIsNone(rows[other]['ended_at']);self.assertIsNone(rows[raw]['ended_at'])
        self.assertEqual(self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator'),[])
        with self.store.db() as db:
            self.assertEqual(db.execute("select count(*) from events where action='usage_execution_recovery'").fetchone()[0],1)

    def test_recovery_cannot_overwrite_known_receipt_or_cross_archive(self):
        selected=self.queued_call();self.store.finish(selected,usage={'prompt_tokens':100,'completion_tokens':20})
        before=self.snapshot()['calls'][0]
        self.assertEqual(self.store.interrupt_queue('queue-a','wrong','chat-a','operator'),[])
        self.assertEqual(self.store.interrupt_queue('queue-a','synthetic-person','wrong','operator'),[])
        self.assertEqual(self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator'),[])
        self.assertEqual(self.snapshot()['calls'][0],before)

    def test_authentic_late_receipt_can_resolve_unknown_cost_once_without_claiming_completed_execution(self):
        selected=self.queued_call();self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        stopped=self.snapshot()['calls'][0]
        self.store.finish(selected,usage={'prompt_tokens':100,'completion_tokens':20},status='completed')
        actual=self.snapshot()['calls'][0]
        self.assertEqual(actual['status'],'interrupted');self.assertEqual(actual['ended_at'],stopped['ended_at'])
        self.assertEqual(actual['coverage'],'reported');self.assertIsNotNone(actual['estimated_nano_cny'])
        self.assertEqual(actual['usage']['input_tokens'],100)
        self.store.finish(selected,usage={'prompt_tokens':99999,'completion_tokens':99999})
        self.assertEqual(self.snapshot()['calls'][0],actual)

    def test_queue_binding_is_redacted_and_not_reintroduced(self):
        identifier=self.queued_call()
        self.store.redact_resident('synthetic-person')
        next_id=self.queued_call('queue-after-redaction')
        rows={row['id']:row for row in self.snapshot()['calls']}
        for call_id in (identifier,next_id):
            self.assertIsNone(rows[call_id]['resident_id'])
            self.assertIsNone(rows[call_id]['chat_id'])
            self.assertIsNone(rows[call_id]['queue_request_id'])

    def test_recovery_rejects_missing_or_nonstring_scope_without_mutation(self):
        self.queued_call();before=self.snapshot()
        for index in range(4):
            for invalid in ('',None,0,False,{},[]):
                values=['queue-a','synthetic-person','chat-a','operator'];values[index]=invalid
                with self.subTest(index=index,value=invalid):
                    with self.assertRaises(ValueError):self.store.interrupt_queue(*values)
        self.assertEqual(self.snapshot(),before)

    def test_recovery_covers_all_attempts_but_never_crosses_resident_or_chat(self):
        expected={self.queued_call(),self.queued_call()};others=[]
        for resident,chat in (('other','chat-a'),('synthetic-person','other')):
            others.append(self.store.start({'resident_id':resident,'chat_id':chat,'queue_request_id':'queue-a'},
                provider='test.invalid',model='test',started_at=self.start))
        self.assertEqual(set(self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')),expected)
        rows={row['id']:row for row in self.snapshot()['calls']}
        self.assertTrue(all(rows[identifier]['ended_at'] is None for identifier in others))
        with self.store.db() as db:
            event=dict(db.execute("select * from events where action='usage_execution_recovery'").fetchone())
        self.assertEqual(event['actor_id'],'operator');self.assertEqual(event['target'],'queue-a')
        self.assertEqual(set(json.loads(event['details'])['calls']),expected)

    def test_late_missing_partial_or_invalid_receipt_cannot_replace_unknown_recovery(self):
        identifier=self.queued_call();self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        before=self.snapshot()['calls'][0]
        for raw in (None,{}, {'total_tokens':8},{'prompt_tokens':True,'completion_tokens':3}):
            self.store.finish(identifier,usage=raw,status='completed',error_type='new-error')
            self.assertEqual(self.snapshot()['calls'][0],before)
        self.store.finish(identifier,usage={'prompt_tokens':3,'completion_tokens':2})
        self.assertEqual(self.snapshot()['calls'][0]['usage']['total_tokens'],5)

    def test_late_zero_receipt_is_authentic_usage_and_sanitizes_provider_identifier(self):
        identifier=self.queued_call();self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        before=self.snapshot()['calls'][0]
        self.store.finish(identifier,usage={'input_tokens':0,'output_tokens':0},http_status=200,
            provider_request_id='private header\nbody',status='completed',error_type='overwrite')
        row=self.snapshot()['calls'][0]
        self.assertEqual(row['estimated_nano_cny'],0);self.assertEqual(row['coverage'],'reported')
        self.assertEqual(row['provider_request_id'],'');self.assertEqual(row['http_status'],200)
        self.assertEqual(row['ended_at'],before['ended_at']);self.assertEqual(row['error_type'],before['error_type'])
        self.assertEqual(row['status'],'interrupted');self.assertEqual(row['reserved_nano_cny'],12345)

    def test_late_unpriced_receipt_remains_unpriced_and_cannot_be_rewritten(self):
        identifier=self.store.start({'actor_id':'doctor','resident_id':'synthetic-person','chat_id':'chat-a',
            'queue_request_id':'queue-a'},provider='unpriced.invalid',model='unknown',started_at=self.start)
        self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        self.store.finish(identifier,usage={'prompt_tokens':3,'completion_tokens':2},provider_request_id='valid-123:ok')
        row=self.snapshot()['calls'][0]
        self.assertIsNone(row['estimated_nano_cny']);self.assertEqual(row['cost_basis'],'missing_price')
        self.assertEqual(row['coverage'],'reported');self.assertEqual(row['status'],'interrupted')
        self.assertEqual(row['provider_request_id'],'valid-123:ok')
        self.store.finish(identifier,usage={'prompt_tokens':30,'completion_tokens':20})
        self.assertEqual(self.snapshot()['calls'][0],row)

    def test_redaction_between_recovery_and_late_receipt_never_relinks_call(self):
        identifier=self.queued_call();self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        self.store.redact_resident('synthetic-person')
        self.store.finish(identifier,usage={'prompt_tokens':3,'completion_tokens':2})
        row=self.snapshot()['calls'][0]
        self.assertTrue(all(row[key] is None for key in ('resident_id','chat_id','queue_request_id')))
        self.assertEqual(row['status'],'interrupted');self.assertEqual(row['usage']['total_tokens'],5)
        self.assertEqual(row['reserved_nano_cny'],12345)
        self.assertEqual(self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator'),[])

    def test_racing_recovery_and_duplicate_receipts_have_one_final_accounting_result(self):
        identifier=self.queued_call()
        receipt=lambda:self.store.finish(identifier,usage={'prompt_tokens':3,'completion_tokens':2})
        recover=lambda:self.store.interrupt_queue('queue-a','synthetic-person','chat-a','operator')
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(action) for action in (recover,receipt,receipt,recover)]
            for future in futures:future.result(timeout=20)
        row=self.snapshot()['calls'][0]
        self.assertEqual(row['usage']['total_tokens'],5);self.assertIsNotNone(row['estimated_nano_cny'])
        self.assertIn(row['status'],('completed','interrupted'))
        with self.store.db() as db:
            counts=dict(db.execute('select action,count(*) from events group by action').fetchall())
        self.assertLessEqual(counts.get('usage_execution_recovery',0),1)
        self.assertLessEqual(counts.get('usage_receipt_after_recovery',0),1)

    def test_existing_usage_database_migrates_queue_column_without_rewriting_old_calls(self):
        identifier=self.begin()
        with self.store.db() as db:
            db.execute('DROP INDEX usage_queue_request');db.execute('ALTER TABLE calls DROP COLUMN queue_request_id')
        usage._INITIALIZED.clear()
        migrated=usage.UsageStore(self.path);result=migrated.snapshot(self.start-1,self.start+1)
        self.assertEqual(result['calls'][0]['id'],identifier);self.assertIsNone(result['calls'][0]['queue_request_id'])
        self.assertEqual(migrated.interrupt_queue('queue-a','synthetic-person','chat-a','operator'),[])
        with migrated.db() as db:
            self.assertIn('usage_queue_request',{row[1] for row in db.execute('PRAGMA index_list(calls)')})

    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.path=Path(self.folder.name)/'usage.sqlite'
        self.store=usage.UsageStore(self.path)
        self.env=patch.dict(os.environ,{'CARE_USAGE_DEFAULT_CATEGORY':'development_test','CARE_USAGE_ENVIRONMENT':'test'})
        self.env.start()
        self.start=datetime(2026,12,6,4,tzinfo=timezone.utc).timestamp()

    def tearDown(self):
        self.env.stop();self.folder.cleanup()

    def begin(self,hospital='hospital-a',turn='turn-a',task='conversation',provider='dashscope.aliyuncs.com'):
        return self.store.start({'hospital_id':hospital,'resident_id':'synthetic-person','turn_id':turn},
            model='deepseek-v4.1-flash-1017',provider=provider,task=task,started_at=self.start)

    def snapshot(self,**kwargs):
        return self.store.snapshot(self.start-3600,self.start+3600,**kwargs)

    def test_cache_and_reasoning_are_subsets_not_extra_tokens(self):
        counters,coverage=usage.normalize_usage({'prompt_tokens':1000,'completion_tokens':100,
            'total_tokens':1100,'prompt_tokens_details':{'cached_tokens':800},
            'completion_tokens_details':{'reasoning_tokens':60}})
        self.assertEqual(coverage,'reported');self.assertEqual(counters['total_tokens'],1100)
        price=usage.price_snapshot('dashscope.aliyuncs.com','deepseek-v4.1-flash-1017',self.start)
        amount,_=usage.estimate(counters,coverage,price)
        self.assertEqual(amount,1232000)  # 200*2 + 800*.04 + 100*8, in nanoyuan.

    def test_responses_api_zero_usage_and_unknown_cache(self):
        counters,coverage=usage.normalize_usage({'input_tokens':0,'output_tokens':0,'total_tokens':0})
        self.assertEqual((coverage,counters['total_tokens']),('reported',0))
        amount,basis=usage.estimate(counters,coverage,usage.price_snapshot('dashscope.aliyuncs.com','deepseek-v4.1-flash',self.start))
        self.assertEqual(amount,0);self.assertIn('cache_unknown',basis)
        self.assertEqual(usage.normalize_usage({'total_tokens':100})[1],'partial')

    def test_invalid_or_conflicting_receipts_never_look_complete(self):
        for raw in ({'prompt_tokens':True,'completion_tokens':2},
            {'prompt_tokens':3,'completion_tokens':2,'total_tokens':8},
            {'prompt_tokens':3,'completion_tokens':2,'cached_tokens':4},
            {'prompt_tokens':3,'completion_tokens':2,'reasoning_tokens':4},
            {'prompt_tokens':3,'input_tokens':4,'completion_tokens':2}):
            self.assertEqual(usage.normalize_usage(raw)[1],'invalid')

    def test_prices_bound_to_provider_model_time_and_saved_snapshot(self):
        price=usage.price_snapshot('dashscope.aliyuncs.com','deepseek-v4.1-flash-1017',self.start)
        night=usage.price_snapshot('dashscope.aliyuncs.com','deepseek-v4.1-flash-1017',self.start+12*3600)
        self.assertEqual(price['input_per_million'],'2');self.assertEqual(night['input_per_million'],'1')
        self.assertIsNone(usage.price_snapshot('other.example','deepseek-v4.1-flash-1017',self.start))
        self.assertIsNone(usage.price_snapshot('dashscope.aliyuncs.com','custom-alias',self.start))
        identifier=self.begin()
        with patch.object(usage,'price_snapshot',return_value={'input_per_million':'999'}):
            self.store.finish(identifier,usage={'prompt_tokens':10,'completion_tokens':5})
        self.assertEqual(self.snapshot()['totals']['estimated_nano_cny'],60000)

    def test_turn_counts_all_attempts_and_child_tasks_without_double_receipt(self):
        for task in ('conversation','care_context_summary','care_source_reading'):
            identifier=self.begin(task=task)
            self.store.finish(identifier,usage={'prompt_tokens':100,'completion_tokens':10})
            self.store.finish(identifier,usage={'prompt_tokens':99999,'completion_tokens':99999})
        result=self.snapshot()
        self.assertEqual(result['totals']['calls'],3);self.assertEqual(result['totals']['turns'],1)
        self.assertEqual(result['totals']['total_tokens'],330)
        self.assertEqual(len(result['tasks']),3)

    def test_failed_or_cancelled_attempts_with_no_usage_remain_unknown(self):
        for status in ('provider_error','cancelled','interrupted'):
            identifier=self.begin();self.store.finish(identifier,status=status)
        self.begin()  # Crash after start remains a visible pending receipt.
        totals=self.snapshot()['totals']
        self.assertEqual(totals['calls'],4);self.assertEqual(totals['unpriced_calls'],4)
        self.assertEqual(totals['pending_usage'],4);self.assertEqual(totals['failed_calls'],3)

    def test_institution_category_filter_and_revision_do_not_rewrite_history(self):
        self.begin('hospital-a');self.begin('hospital-b')
        settings=dict(category='customer',budget_nano=1_000_000,warning_percent=80,revision=0,actor_id='admin')
        self.store.set_settings('hospital-a',**settings)
        with self.assertRaises(ValueError):self.store.set_settings('hospital-a',**settings)
        self.begin('hospital-a')
        self.assertEqual(self.snapshot(hospital_id='hospital-a',category='customer')['total'],1)
        self.assertEqual(self.snapshot(category='development_test')['total'],2)
        self.assertEqual(self.store.settings()[0]['revision'],1)
        with self.store.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],1)

    def test_pagination_aggregates_all_rows_without_loading_all_receipts(self):
        for _ in range(4):self.begin()
        result=self.snapshot(limit=1,offset=2)
        self.assertEqual(result['total'],4);self.assertEqual(len(result['calls']),1)
        self.assertEqual(self.snapshot(limit=0)['calls'],[])

    def test_purging_subject_removes_links_without_erasing_cost_or_relinking(self):
        identifier=self.begin()
        self.store.redact_resident('synthetic-person')
        self.store.finish(identifier,usage={'prompt_tokens':10,'completion_tokens':5})
        self.begin()
        result=self.snapshot()
        self.assertEqual(result['total'],2);self.assertEqual(result['totals']['total_tokens'],15)
        self.assertTrue(all(row['resident_id'] is None and row['chat_id'] is None for row in result['calls']))

    def test_cst_day_and_unpriced_provider_are_explicit(self):
        self.begin(provider='unpriced.example')
        result=self.snapshot();self.assertEqual(result['daily'][0]['date'],'2026-12-06')
        self.assertEqual(result['totals']['unpriced_calls'],1)
        self.assertEqual(result['basis'],'reference_estimate_not_invoice_or_hospital_tariff')

    def test_concurrent_calls_survive_new_store_and_csv_is_safe(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            identifiers=list(pool.map(lambda n:self.begin(task='=formula'),range(12)))
        self.assertEqual(len(set(identifiers)),12)
        recovered=usage.UsageStore(self.path)
        self.assertEqual(recovered.snapshot(self.start-1,self.start+1)['total'],12)
        self.assertIn("'=formula",recovered.export_csv(self.start-1,self.start+1))
        self.assertNotIn('messages',self.path.read_bytes().decode(errors='ignore'))

    def test_first_calls_initialize_unwarmed_database_across_threads_and_processes(self):
        for batch in range(10):
            path=Path(self.folder.name)/('fresh-'+str(batch)+'.sqlite')
            with ThreadPoolExecutor(max_workers=8) as pool:
                ids=list(pool.map(lambda n:usage.UsageStore(path).start({'hospital_id':'synthetic'},provider='test.invalid',model='test'),range(8)))
            self.assertEqual(len(set(ids)),8)
            self.assertEqual(usage.UsageStore(path).snapshot(0,1e12)['total'],8)
        path=Path(self.folder.name)/'multiprocess.sqlite'
        script="import importlib.util,sys; s=importlib.util.spec_from_file_location('subject',sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.UsageStore(sys.argv[2]).start({},provider='test.invalid',model='test')"
        workers=[subprocess.Popen([sys.executable,'-c',script,str(Path(usage.__file__)),str(path)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(6)]
        try:
            for worker in workers:
                _,error=worker.communicate(timeout=20);self.assertEqual(worker.returncode,0,error)
        finally:
            for worker in workers:
                if worker.poll() is None:worker.kill();worker.wait()
        self.assertEqual(usage.UsageStore(path).snapshot(0,1e12)['total'],6)

    def test_csv_cannot_smuggle_formulas_after_spreadsheet_ignored_prefixes(self):
        dangerous=['\t=1+1','\r=1+1','\n@SUM(A1)','  +1',' \t-1']
        for value in dangerous:self.begin(task=value)
        rows=list(csv.reader(io.StringIO(self.store.export_csv(self.start-1,self.start+1))))
        self.assertEqual({row[4] for row in rows[1:]},{"'"+v for v in dangerous})

    async def test_fragmented_and_repeated_sse_usage_is_not_summed(self):
        identifier=self.begin();call=usage.UsageCall(self.store,identifier)
        body=b'data: {"usage":{"prompt_tokens":100,"completion_tokens":5}}\n\ndata: {"usage":{"prompt_tokens":100,"completion_tokens":10}}\n\ndata: [DONE]\n\n'
        chunks=[body[:19],body[19:77],body[77:]]
        async def stream():
            for chunk in chunks:yield chunk,False
        received=[chunk async for chunk in call.stream(stream(),paired=True)]
        self.assertEqual([c[0] for c in received],chunks)
        row=self.snapshot()['calls'][0]
        self.assertEqual(row['usage']['total_tokens'],110);self.assertEqual(row['status'],'completed')

    async def test_responses_sse_and_cancellation_preserve_supplier_usage(self):
        identifier=self.begin();call=usage.UsageCall(self.store,identifier)
        async def stream():
            yield b'data: {"type":"response.completed","response":{"usage":{"input_tokens":12,"output_tokens":7}}}\n\n'
        _=[c async for c in call.stream(stream())]
        self.assertEqual(self.snapshot()['calls'][0]['status'],'completed')
        identifier=self.begin();call=usage.UsageCall(self.store,identifier)
        async def cancelled():
            yield b'data: {"usage":{"prompt_tokens":9,"completion_tokens":2}}\n\n'
            raise asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):_=[c async for c in call.stream(cancelled())]
        row=next(r for r in self.snapshot()['calls'] if r['id']==identifier)
        self.assertEqual(row['status'],'interrupted');self.assertEqual(row['usage']['total_tokens'],11)

    def test_meter_is_bounded_and_does_not_parse_usage_from_answer_text(self):
        meter=usage.SSEUsage();meter.feed(b'data: '+b'x'*(3*1024*1024))
        self.assertLess(len(meter.buffer),2*1024*1024)
        meter.feed(b'\n\ndata: {"choices":[{"delta":{"content":"usage [DONE]"}}]}\n\n')
        self.assertIsNone(meter.usage);self.assertFalse(meter.done)

    def test_test_budget_reserves_unknown_attempts_and_settles_reported_usage(self):
        with patch.dict(os.environ,{'CARE_USAGE_ENVIRONMENT':'staging','CARE_USAGE_TEST_BUDGET_CNY':'0.00001'}):
            identifier=self.store.start({},provider='unknown',model='fixture',reserve_nano=6000)
            with self.assertRaises(usage.TestBudgetExceeded):
                self.store.start({},provider='unknown',model='fixture',reserve_nano=6000)
            self.store.finish(identifier)  # A missing receipt does not release the reserve.
            with self.assertRaises(usage.TestBudgetExceeded):
                self.store.start({},provider='unknown',model='fixture',reserve_nano=6000)
        with patch.dict(os.environ,{'CARE_USAGE_ENVIRONMENT':'production','CARE_USAGE_TEST_BUDGET_CNY':'1'}):
            with self.assertRaisesRegex(ValueError,'clinical production'):
                self.store.start({},provider='unknown',model='fixture')


if __name__=='__main__':unittest.main()
