"""Synthetic original documents only. No API, PHI, database or model dependency."""
import copy
import hashlib
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('projection', Path(__file__).resolve().parents[1] /
    'backend/open_webui/utils/care_legacy_conversation.py')
projection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(projection)


class HistoricalDocuments(unittest.TestCase):
    def test_saved_versions_verbatim_and_deduplicated(self):
        narrative = {'format': 'narrative', 'summary': '完整原文\n第二段 **未删改**\n' + '长正文' * 4000}
        workflow = {'reasoning_models': [{'model_id': 'm1', 'job_id': 'j1', 'content': narrative,
            'created_at': '2026-11-15T08:00:00Z', 'origin': 'model_proposal'}],
            'care_plans': [{'plan_id': 'p1', 'mode': 'wellness', 'status': 'draft', 'content': {'goal': '合成目标'}},
                           {'plan_id': 'p2', 'mode': 'treatment_assist', 'status': 'withdrawn', 'content': '旧治疗辅助'}],
            'jobs': {'j1': {'kind': 'reasoning', 'status': 'completed', 'raw_output': '原模型原文\n'}},
            'diagnosis_confirmations': [{'model_id': 'm1', 'selected_at': '原确认时间', 'valid_until': '原有效期', 'clinical': False}]}
        snapshot = {'encounter_id': 'e1', 'workflow': workflow}
        source = {'current': snapshot, 'previous_sessions': [copy.deepcopy(snapshot)]}
        before = copy.deepcopy(source)
        result = projection.conversation_documents(source)
        self.assertEqual(len(result), 3)
        self.assertEqual(source, before)
        model = next(item for item in result if item['kind'] == 'reasoning')
        self.assertEqual(model['content'], narrative)
        self.assertEqual(model['raw_output'], '原模型原文\n')
        self.assertEqual(model['raw_sha256'], hashlib.sha256('原模型原文\n'.encode()).hexdigest())
        self.assertFalse(model['confirmations'][0]['clinical'])
        self.assertEqual({item['source_status'] for item in result}, {'draft', 'withdrawn', 'not_recorded'})

    def test_only_completed_job_fallbacks_no_rejected_or_failed(self):
        jobs = {status: {'kind': 'care', 'mode': 'wellness', 'status': status, 'raw_output': '未完成内容'}
                for status in ['failed', 'cancelled', 'running', 'stale']}
        jobs['done'] = {'kind': 'reasoning', 'status': 'completed', 'raw_output': '{"summary":"原结构化正文"}',
                        'finished_at': '2026-11-16T10:00:00Z', 'rejected_attempt': {'raw_output': '废弃尝试'}}
        jobs['plain'] = {'kind': 'care', 'mode': 'wellness', 'status': 'completed', 'raw_output': '  完整正文\n'}
        jobs['empty'] = {'kind': 'care', 'mode': 'wellness', 'status': 'completed', 'raw_output': '   '}
        result = projection.conversation_documents({'current': {'workflow': {'jobs': jobs}}})
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['content'], '  完整正文\n')
        self.assertEqual(result[1]['content'], {'summary': '原结构化正文'})
        self.assertEqual(result[1]['created_at'], '2026-11-16T10:00:00Z')

    def test_same_text_distinct_records_and_chronological_offsets(self):
        records = [{'plan_id': 'p1', 'mode': 'wellness', 'content': '同文不同次', 'created_at': '2026-11-16T10:00:00+08:00'},
                   {'plan_id': 'p2', 'mode': 'wellness', 'content': '同文不同次', 'created_at': '2026-11-16T03:00:00Z'}]
        result = projection.conversation_documents({'current': {'workflow': {'care_plans': records}}})
        self.assertEqual([item['id'] for item in result], ['wellness:p1', 'wellness:p2'])

    def test_missing_unknown_and_empty(self):
        self.assertEqual(projection.conversation_documents({}), [])
        self.assertEqual(projection.conversation_documents({'current': None, 'encounters': [None]}), [])
        source = {'current': {'workflow': {'care_plans': [{'plan_id': 'p', 'mode': 'other', 'content': '不是已知方案'}],
            'jobs': {'j': {'kind': 'care', 'mode': 'wellness', 'status': 'completed', 'raw_output': '原文'}}}}}
        self.assertEqual(projection.conversation_documents(source)[0]['created_at'], None)


if __name__ == '__main__':
    unittest.main()
