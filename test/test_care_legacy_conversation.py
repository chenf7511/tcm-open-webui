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

    def test_candidate_job_alias_across_snapshots(self):
        source = {'current': {'workflow': {'reasoning_models': [{'model_id': 'm', 'job_id': 'j', 'content': '完整正文'}]}},
            'encounters': [{'workflow': {'jobs': {'j': {'kind': 'reasoning', 'status': 'completed', 'raw_output': '完整正文'}}}}]}
        self.assertEqual(len(projection.conversation_documents(source)), 1)

    def test_pre_workflow_ai_and_doctor_snapshots(self):
        review = {'generated_at': '2026-11-01T01:00:00Z', 'reviewed_at': '2026-11-01T02:00:00Z',
            'diagnosis_status': 'confirmed', 'document_status': 'draft', 'recommendation_mode': 'wellness',
            'diagnosis_ai_snapshot': {'clinical_summary': '原AI诊断'},
            'diagnosis_doctor_snapshot': {'clinical_diagnosis': '原医生修订'},
            'clinical_diagnosis': '原医生修订',
            'document_ai_snapshots_by_mode': {'wellness': {'wellness_advice_text': '原康养'},
                                           'treatment_assist': {'prescription_remarks': '原治疗辅助'}},
            'document_ai_snapshot': {'wellness_advice_text': '别名不重复'},
            'document_doctor_snapshot': {'recommendation_mode': 'wellness', 'wellness_advice_text': '医生修改康养'},
            'document_drafts_by_mode': {'treatment_assist': {'document_status': 'draft', 'prescription_remarks': '保存中的治疗草稿'}}}
        source = {'current': {'encounter_id': 'old-visit', 'clinician_review': review}}
        source['previous_sessions'] = [copy.deepcopy(source['current'])]
        before = copy.deepcopy(source)
        result = projection.conversation_documents(source)
        self.assertEqual(len(result), 6)
        self.assertEqual(source, before)
        self.assertEqual({item['origin'] for item in result}, {'legacy_ai', 'legacy_doctor', 'legacy_saved'})
        doctor = next(item for item in result if 'diagnosis_doctor_snapshot' in item['source_path'])
        self.assertEqual(doctor['source_status'], 'confirmed')
        self.assertEqual(doctor['content'], {'clinical_diagnosis': '原医生修订'})
        self.assertIn('医生修订', doctor['title'])
        inactive = next(item for item in result if 'document_ai_snapshots_by_mode.treatment_assist' in item['source_path'])
        self.assertIsNone(inactive['created_at'])

    def test_unknown_old_mode_and_metadata_only_not_a_document(self):
        self.assertEqual(projection.conversation_documents({'current': {'clinician_review': {
            'document_drafts_by_mode': {'wellness': {'document_status': 'draft', 'recommendation_mode': 'wellness'}}}}}), [])
        rows = projection.conversation_documents({'current': {'workflow': 'not-an-object', 'clinician_review': {
            'document_doctor_snapshot': {'medical_record_text': '原文，未记录类型'}, 'document_ai_snapshots_by_mode': []}}})
        self.assertEqual(rows[0]['kind'], 'clinical_document')

    def test_confirmation_scope_and_original_time(self):
        result = projection.conversation_documents({'current': {'workflow': {
            'reasoning_models': [{'model_id': 'm', 'content': '原诊断'}],
            'diagnosis_confirmations': [{'model_id': 'm', 'clinical': False, 'scope': 'functional_trial_draft_selection'},
                {'model_id': 'm', 'scope': 'doctor_confirmed_current_model', 'confirmed_at': '原临床确认时间'}]}}})
        self.assertFalse(result[0]['confirmations'][0]['clinical'])
        self.assertEqual(result[0]['confirmations'][1]['confirmed_at'], '原临床确认时间')

    def test_old_doctor_metadata_does_not_borrow_another_mode(self):
        review = {'recommendation_mode': 'treatment_assist', 'document_status': 'draft', 'reviewed_at': '别处的时间',
            'document_doctor_snapshot': {'recommendation_mode': 'wellness', 'wellness_advice_text': '原康养修订'}}
        source = {'current': {'clinician_review': review}}
        result = projection.conversation_documents(source)
        self.assertEqual(result[0]['source_status'], 'not_recorded')
        self.assertIsNone(result[0]['created_at'])
        review['document_feedback_by_mode'] = {'wellness': {'status': 'captured', 'captured_at': '2026-11-01T00:00:00Z'}}
        result = projection.conversation_documents(source)
        self.assertEqual(result[0]['source_status'], 'confirmed')
        self.assertEqual(result[0]['created_at'], '2026-11-01T00:00:00Z')

    def test_undated_distinct_encounters_not_content_merged(self):
        snapshot = {'clinician_review': {'diagnosis_ai_snapshot': {'clinical_summary': '相同原文'}}}
        result = projection.conversation_documents({'encounters': [snapshot, copy.deepcopy(snapshot)]})
        self.assertEqual(len(result), 2)

    def test_older_report_reply_and_notes_verbatim(self):
        rows = projection.conversation_documents({'reports': [{'version': 2, 'report_type': 'initial_consultation',
            'reply': ' 原报告完整正文\n{{user}}', 'disclaimers': ['原提示'], 'created_at': '2026-10-10T00:00:00Z'},
            {'version': 3, 'reply': ''}]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['content'], ' 原报告完整正文\n{{user}}')
        self.assertEqual(rows[0]['source_disclaimers'], ['原提示'])

    def test_source_encounter_and_document_versions_are_independent(self):
        source = {'current': {'encounter_id': 'e3', 'encounter_number': 3, 'encounter_type': 'followup',
            'workflow': {'functional_trial': True, 'care_plans': [{'plan_id': 'p3', 'version': 3, 'mode': 'wellness',
                'supersedes_plan_id': 'p2', 'content': '原正文'}]}}}
        row = projection.conversation_documents(source)[0]
        self.assertEqual((row['encounter_number'], row['document_version']), (3, 3))
        self.assertEqual(row['encounter_type'], 'followup')
        self.assertTrue(row['functional_trial'])
        self.assertTrue(row['is_current_encounter'])
        self.assertEqual(row['supersedes_document_id'], 'p2')
        source['current']['workflow']['functional_trial'] = 'false'
        self.assertIsNone(projection.conversation_documents(source)[0]['functional_trial'])


if __name__ == '__main__':
    unittest.main()
