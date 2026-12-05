import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from open_webui.utils.care_context import canonical, digest
from open_webui.utils.care_context import manifest_from_envelope, verify_provider_sources, verify_provider_attachments
from open_webui.utils import care_source_processing as reading
from open_webui.utils.care_context_budget import active


SCOPE = {'hospital_id': 'hospital-A', 'resident_id': '00000000-0000-4000-8000-000000000001', 'source_version': 'v1'}


class SourceReadingTest(unittest.IsolatedAsyncioTestCase):
    def test_short_sources_keep_originals_without_an_extra_model_call(self):
        from open_webui.utils.care_context_budget import Meter
        meter=Meter(counter=len)
        short={'attachment_sources':{'items':[{'id':'f','text':'2026-11-16 5.5 mmol/L 未知'}]}}
        self.assertEqual(reading.reading_decision(short,trigger=1000,meter=meter)['action'],'originals_retained')
        long={'attachment_sources':{'items':[{'id':'f','text':'合成长文'*1000}]}}
        self.assertEqual(reading.reading_decision(long,trigger=1000,meter=meter)['action'],'paged_reading')

    async def test_lossless_pages_cache_resume_and_changed_source(self):
        item = {'archive_id': 'archive-A', 'ref': 'document:doc-A',
                'content': {'text': '2026-11-16 5.5 mmol/L；原草稿撤回；过敏史未知。' * 1200}}
        captured = []
        async def read(page, provenance):
            captured.append((page, provenance))
            return {'text': '仅为派生资料：日期、数值和未知原话待回查。', 'finish_reason': 'stop', 'usage': {'prompt_tokens': 12}}
        with tempfile.TemporaryDirectory() as folder:
            partial = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder, max_calls=2)
            self.assertFalse(partial['all_original_pages_processed'])
            self.assertEqual(partial['processed_pages'], 2)
            complete = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
            self.assertTrue(complete['all_original_pages_processed'])
            self.assertEqual(complete['cached_pages'], 2)
            self.assertEqual(''.join(page for page, _ in captured), canonical(item['content']))
            count = len(captured)
            reused = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
            self.assertEqual(len(captured), count)
            self.assertEqual(reused['attempted_pages'], 0)
            with patch.object(reading, 'INSTRUCTIONS', reading.INSTRUCTIONS + ' 更新读取规则。'):
                refreshed = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
                self.assertEqual(refreshed['cached_pages'], 0)
            changed = {**item, 'content': {'text': item['content']['text'] + '更正：值为6.1 mmol/L'}}
            revised = await reading.read_long_source(changed, scope=SCOPE, model='m', read=read, root=folder)
            self.assertEqual(revised['cached_pages'], 0)
            self.assertNotEqual(revised['original_sha256'], complete['original_sha256'])

    async def test_empty_truncated_and_failed_reads_are_not_complete_or_cached(self):
        item = {'archive_id': 'a', 'ref': 'document:d', 'content': '合成内容' * 5000}
        with tempfile.TemporaryDirectory() as folder:
            for finish, text in [('length', '截断内容'), ('stop', '')]:
                async def read(page, provenance):
                    return {'text': text, 'finish_reason': finish}
                result = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
                self.assertEqual(result['processed_pages'], 0)
                self.assertFalse(result['all_original_pages_processed'])
                self.assertEqual(result['attempted_pages'], 1)
                self.assertTrue(result['read_error'])
                self.assertEqual(list(Path(folder).rglob('*.json')), [])

    async def test_cache_is_bound_to_tenant_model_and_all_preceding_pages(self):
        item = {'archive_id': 'a', 'ref': 'document:d', 'content': '合成内容' * 5000}
        async def read(page, provenance):
            return {'text': '合成索引', 'finish_reason': 'stop'}
        with tempfile.TemporaryDirectory() as folder:
            first = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
            for scope, model in [({**SCOPE, 'hospital_id': 'hospital-B'}, 'm'), (SCOPE, 'other-model')]:
                result = await reading.read_long_source(item, scope=scope, model=model, read=read, root=folder)
                self.assertEqual(result['cached_pages'], 0)
            path = next(p for p in Path(folder).rglob('*.json') if json.loads(p.read_text(encoding='utf-8'))['binding']['model'] == 'other-model')
            cached = json.loads(path.read_text(encoding='utf-8'))
            cached['notes'][0]['text'] = '伪造已读摘要'
            path.write_text(json.dumps(cached), encoding='utf-8')
            result = await reading.read_long_source(item, scope=SCOPE, model='other-model', read=read, root=folder)
            self.assertEqual(result['cached_pages'], 0)

    async def test_valid_json_with_invalid_cache_shape_is_discarded(self):
        item = {'archive_id': 'a', 'ref': 'document:d', 'content': '合成资料' * 1000}
        async def read(page, provenance):
            return {'text': '合成索引', 'finish_reason': 'stop'}
        with tempfile.TemporaryDirectory() as folder:
            await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
            path = next(Path(folder).rglob('*.json'))
            original = json.loads(path.read_text(encoding='utf-8'))
            for malformed in ([], None, {**original, 'notes': None}, {**original, 'notes': [None]}):
                path.write_text(json.dumps(malformed), encoding='utf-8')
                result = await reading.read_long_source(item, scope=SCOPE, model='m', read=read, root=folder)
                self.assertEqual(result['cached_pages'], 0)
                self.assertTrue(result['all_original_pages_processed'])

    async def test_envelope_never_labels_notes_as_full_original_and_global_call_limit(self):
        item = {'archive_id': 'a', 'ref': 'document:d', 'content': '合成内容' * 5000}
        envelope = {'sources': [item, {**item, 'ref': 'document:d2'}],
                    'catalog': [{'archive_id': 'a', 'ref': ref, 'coverage': 'full_original'} for ref in ('document:d', 'document:d2')],
                    'coverage_summary': {'source_snapshot_sha256': 'original-hash'}}
        original = copy.deepcopy(envelope)
        calls = []
        async def read(page, provenance):
            calls.append(page)
            raise RuntimeError('synthetic failure')
        with tempfile.TemporaryDirectory() as folder:
            result, reports = await reading.process_sources({'legacy_sources': [envelope]}, scope=SCOPE,
                model='m', read=read, root=folder, threshold=1, max_calls=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(envelope, original)
        updated = result['legacy_sources'][0]
        self.assertEqual(updated['coverage_summary']['full_sources'], 0)
        self.assertFalse(updated['coverage_summary']['all_catalog_sources_loaded'])
        self.assertFalse(updated['coverage_summary']['all_catalog_originals_in_final_request'])
        self.assertEqual({e['coverage'] for e in updated['catalog']}, {'derived_pages_partial'})

    def test_pilot_allowlist_and_rollback_disable_other_hospitals(self):
        metadata = {'care_budget_scope': SCOPE}
        with patch.dict('os.environ', {'CARE_CONTEXT_BUDGET_POLICY': 'v1', 'CARE_CONTEXT_HOSPITAL_IDS': 'hospital-A'}):
            self.assertTrue(active(metadata))
            self.assertFalse(active({'care_budget_scope': {**SCOPE, 'hospital_id': 'hospital-B'}}))
        with patch.dict('os.environ', {'CARE_CONTEXT_BUDGET_POLICY': ''}):
            self.assertFalse(active(metadata))

    def test_transport_coverage_distinguishes_notes_originals_and_image_reading(self):
        original={'archive_id':'a','ref':'document:1','content':'原文'}
        notes={'archive_id':'a','ref':'document:2','content':{'notes':'派生索引'},'content_mode':'derived_source_notes'}
        envelope={'policy_version':'care-source-context-v1','sources':[original,notes],
                  'coverage_summary':{'source_snapshot_sha256':'v1'}}
        file={'id':'f1','text':'日期2026-11-16，5.5 mmol/L，状态未知','excerpt':False}
        payload={'legacy_sources':[envelope],'attachment_sources':{'items':[file]}}
        messages=[{'role':'system','content':reading.MARKER+json.dumps(payload,ensure_ascii=False)}]
        result=verify_provider_sources(messages,manifest_from_envelope(envelope))[0]
        self.assertEqual(result['matched_full_sources'],1)
        self.assertEqual(result['matched_derived_sources'],1)
        expected=[{'id':'f1','payload_sha256':digest(file),'content_mode':'full_extraction'}]
        found=verify_provider_attachments(messages,expected)[0]
        self.assertTrue(found['payload_present'])
        self.assertEqual(found['scope'],'extracted_text_transport_not_image_reading')
        payload['attachment_sources']['items'][0]['text']='被改写的数值'
        messages[0]['content']=reading.MARKER+json.dumps(payload,ensure_ascii=False)
        self.assertFalse(verify_provider_attachments(messages,expected)[0]['payload_present'])


if __name__ == '__main__':
    unittest.main()
