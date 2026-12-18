import copy
import os
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from datetime import date, datetime, timezone, timedelta
from unittest.mock import patch
from open_webui.utils import care_prompts as care


class MasterPromptTest(unittest.TestCase):
    def setUp(self):
        environment=patch.dict('os.environ',{'CARE_CLINICAL_PROMPT_VERSION':''})
        environment.start();self.addCleanup(environment.stop)

    def test_nonpilot_hospital_keeps_exact_production_prompts_and_policy(self):
        workspace=SimpleNamespace(explicit_workspace=lambda:{'id':'hospital-existing'})
        golden={'conversation':'c983db685dd0f0ce4fdc145350c176fef480fe49919551c466c1c6237bc93590',
                'guidance':'5ece14e4f452ce517bfe0ba3871f915b6b0b272c2499e3b06f9eae3c440d7a7b',
                'intake':'13dedc49f8ba32dc2f04439fcb8461ac17a58f3bf95f92ae7b496554cb3e0ade',
                'wellness':'5668fa625c247f517ebf140bc26a796bb47e3b565695af3aec71821dbefea7fc'}
        with patch.dict('sys.modules',{'open_webui.utils.care_workspace':workspace}), patch.dict('os.environ',{
            'CARE_CONTEXT_BUDGET_POLICY':'v1','CARE_CONTEXT_HOSPITAL_IDS':'hospital-pilot',
            'CARE_CLINICAL_PROMPT_VERSION':'care-master-20261204-v3'}):
            for kind,expected in golden.items():
                evidence=care.master_evidence(kind)
                self.assertEqual(evidence['sha256'],expected)
                self.assertEqual(evidence['version'],'care-master-20261204-v3')
                self.assertNotIn('safety_references_version',evidence)
            policy=care.consultation_policy([],{'reported_intake':{'risk_screening':{
                'value':'以上情况均无','selected_options':[],'legacy_recorded_at':'2026-11-16'}}})
            self.assertEqual(policy['screening_status'],'reported_none')
            self.assertEqual(policy['version'],'care-convergence-20261204-v3')
            self.assertNotIn('temporal_evidence',policy)

    def test_context_budget_and_allowlist_do_not_select_clinical_policy(self):
        workspace=SimpleNamespace(explicit_workspace=lambda:{'id':'hospital-pilot'})
        with patch.dict('sys.modules',{'open_webui.utils.care_workspace':workspace}), patch.dict('os.environ',{
            'CARE_CONTEXT_BUDGET_POLICY':'v1','CARE_CONTEXT_HOSPITAL_IDS':'hospital-pilot'}):
            self.assertEqual(care.master_evidence()['version'],care.SYSTEM['version'])
            self.assertIn('safety_references_version',care.master_evidence())
            with patch.dict('os.environ',{'CARE_CONTEXT_BUDGET_POLICY':''}):
                self.assertEqual(care.master_evidence()['version'],care.SYSTEM['version'])
                self.assertIn('safety_references_version',care.master_evidence())
            with patch.dict('os.environ',{'CARE_CONTEXT_HOSPITAL_IDS':'other-hospital',
                                         'CARE_CLINICAL_PROMPT_VERSION':care.BASE_SYSTEM['version']}):
                self.assertEqual(care.master_evidence()['version'],care.BASE_SYSTEM['version'])
                self.assertNotIn('safety_references_version',care.master_evidence())

    def test_production_v8_prompt_hashes_do_not_change_across_context_settings(self):
        golden={'conversation':'de0c4e0b9490e0c6ee344eae7c45be098237e9d3733b89118d3255c6a777afbb',
                'guidance':'a51edc1548c2186113e741c37054877173a67f8db15aa0765d68180a2ca20a7b',
                'intake':'cd376772842fcf569a2d9304b32c1e86829c78a7a6b473ed81155e68299b7247',
                'wellness':'ca0ede917b61ad6fd1b8a7bebc5f8d457f16d7f0a811c67bb68d443ae6efcda2'}
        for budget in ('','v1'):
            for scope in ('','hospital-existing','other-hospital'):
                with self.subTest(budget=budget,scope=scope),patch.dict('os.environ',{
                    'CARE_CLINICAL_PROMPT_VERSION':care.SYSTEM['version'],
                    'CARE_CONTEXT_BUDGET_POLICY':budget,'CARE_CONTEXT_HOSPITAL_IDS':scope}):
                    for kind,value in golden.items():self.assertEqual(care.master_evidence(kind)['sha256'],value)

    def test_unknown_prompt_version_fails_without_silent_fallback(self):
        with patch.dict('os.environ',{'CARE_CLINICAL_PROMPT_VERSION':'unavailable-policy'}):
            with self.assertRaisesRegex(ValueError,'Unsupported CARE_CLINICAL_PROMPT_VERSION'):
                care.selected_system()

    def test_fresh_process_refuses_invalid_pin_at_module_import(self):
        backend = str(Path(care.__file__).resolve().parents[2])
        result = subprocess.run([sys.executable, '-c', 'from open_webui.utils import care_prompts'],
                                env={**os.environ, 'CARE_CLINICAL_PROMPT_VERSION': 'unavailable-policy',
                                     'PYTHONPATH': backend + os.pathsep + os.environ.get('PYTHONPATH', '')},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unsupported CARE_CLINICAL_PROMPT_VERSION', result.stderr)

    def test_explicit_formal_report_is_not_reduced_to_last_chat_delta(self):
        branch=[{'role':'assistant','done':True,'content':'## 康养方案\n'+'既有建议。'*100},
            {'role':'user','content':'近两周未用药，入睡提早半小时。'}]
        self.assertEqual(care.consultation_policy(branch,{})['reply_intent'],'brief_update')
        report=care.consultation_policy(branch,{},task='wellness')
        self.assertEqual(report['reply_intent'],'clinical_plan')
        self.assertEqual(report['mode'],'plan_first')

    def test_all_tasks_share_positioning_and_methodology(self):
        for kind in ('conversation', 'guidance', 'intake', 'wellness'):
            prompt = care.master_prompt(kind)
            self.assertIn(care.SYSTEM['version'], prompt)
            for section in care.BASELINE['methodology_sections']:
                self.assertIn(section['content'], prompt)
            for item in care.BASELINE['reasoning_framework']:
                self.assertIn(item['guidance'], prompt)
            self.assertEqual(care.master_evidence(kind)['methodology_version'], care.BASELINE['methodology_version'])

    def test_semantic_convergence_by_default_and_explicit_round_cap_override_keeps_safety_priority(self):
        kickoff = {'role': 'user', 'content': '已完成首次资料收集，请开始问诊引导。', 'timestamp': 1}
        turns = [kickoff] + [{'role': 'user', 'content': f'合成补充{i}', 'timestamp': i + 2} for i in range(4)]
        opening = care.consultation_policy([kickoff], {})
        self.assertEqual(opening['mode'], 'focused_followup')
        self.assertEqual(opening['reply_intent'], 'focused_question')
        self.assertEqual(opening['clinical_user_turns'], 0)
        self.assertIsNone(opening['max_followup_rounds'])
        self.assertEqual(opening['convergence_mode'], 'semantic_clinical_sufficiency')
        # Default semantic mode does not prematurely force plan_first after 2-3 short user replies
        mid_dialogue = care.consultation_policy(turns, {})
        self.assertEqual(mid_dialogue['mode'], 'semantic_consultation')
        self.assertEqual(mid_dialogue['reply_intent'], 'semantic_consultation')
        self.assertEqual(mid_dialogue['clinical_user_turns'], 4)
        # Natural Chinese question without '?' is detected as answer_question
        q_policy = care.consultation_policy(turns + [{'role': 'user', 'content': '不需要舌面像图片吗', 'timestamp': 10}], {})
        self.assertEqual(q_policy['reply_intent'], 'answer_question')
        # Explicit CARE_MAX_FOLLOWUP_ROUNDS override is still honored when set
        with patch.dict('os.environ', {'CARE_MAX_FOLLOWUP_ROUNDS': '2'}):
            self.assertEqual(care.consultation_policy(turns[:3], {})['mode'], 'focused_followup')
            self.assertEqual(care.consultation_policy(turns[:4], {})['mode'], 'plan_first')
        self.assertEqual(care.consultation_policy(turns, {'reported_intake': {
            'risk_screening': {'selected_options': ['acute_chest_pain']}}})['mode'], 'safety_review')

    def test_explicit_request_or_unavailable_answer_converges_appropriately(self):
        for text in ('先给我一个方案', '不要再问了', '就这些', '没别的了', '不知道'):
            self.assertEqual(care.consultation_policy([{'role': 'user', 'content': text}], {})['mode'], 'plan_first', text)
        # When intake facts exist, a single '记不清' on one detail does NOT prematurely abort questioning,
        # whereas two consecutive unavailable answers ('没有印象' -> '没印象') DOES converge to plan_first.
        with_intake = {'reported_intake': {'chief_complaint.1': {'value': '月经推后伴潮热', 'state': 'reported'}}}
        single_unknown = care.consultation_policy([
            {'role': 'user', 'content': '已完成首次资料收集，请开始问诊引导。', 'timestamp': 1},
            {'role': 'user', 'content': '记不清', 'timestamp': 2},
        ], with_intake)
        self.assertEqual(single_unknown['mode'], 'semantic_consultation')
        double_unknown = care.consultation_policy([
            {'role': 'user', 'content': '已完成首次资料收集，请开始问诊引导。', 'timestamp': 1},
            {'role': 'user', 'content': '没有印象', 'timestamp': 2},
            {'role': 'user', 'content': '没印象', 'timestamp': 3},
        ], with_intake)
        self.assertEqual(double_unknown['mode'], 'plan_first')
        # Chinese renal lab expressions ('血肌酐', '估算肾小球滤过率') trigger safety_reference_context
        cn_renal = care.safety_reference_context({}, [{'role': 'user', 'content': '上个月查血肌酐152，估算肾小球滤过率39，吃利伐沙班15mg'}])
        self.assertIsNotNone(cn_renal)
        self.assertEqual(cn_renal['selection'], 'lexical_recall_not_diagnosis')

    def test_approved_plan_starts_new_followup_window(self):
        branch = [{'role': 'user', 'content': '旧问题', 'timestamp': 1}] * 4
        branch.append({'role': 'user', 'content': '新的执行反馈', 'timestamp': 100})
        self.assertEqual(care.consultation_policy(branch, {'adopted_plan_at': 99})['user_turns'], 1)

    def test_single_case_or_unapproved_experience_never_becomes_global(self):
        system = copy.deepcopy(care.SYSTEM)
        system['approved_experiences'] = [
            {'content': 'UNREVIEWED', 'status': 'draft', 'scope': 'general'},
            {'content': 'SINGLE_CASE', 'status': 'approved', 'scope': 'case', 'approved_by': 'expert', 'source_id': 'case-1'},
            {'content': 'APPROVED_GENERAL', 'status': 'approved', 'scope': 'general', 'approved_by': 'expert', 'source_id': 'review-1'},
        ]
        with patch.object(care, 'SYSTEM', system):
            prompt = care.master_prompt()
            self.assertNotIn('UNREVIEWED', prompt)
            self.assertNotIn('SINGLE_CASE', prompt)
            self.assertIn('APPROVED_GENERAL', prompt)
            self.assertEqual(care.master_evidence()['approved_experience_ids'], ['review-1'])

    def test_reported_none_is_an_answer_not_a_missing_checkbox_list(self):
        row = {'value': '以上情况均无', 'state': 'reported', 'selected_options': [], 'confirmed': False,
               'recorded_at': datetime.now(timezone(timedelta(hours=8))).isoformat()}
        result = care.consultation_policy([], {'reported_intake': {'risk_screening': row}})
        self.assertEqual(result['screening_status'], 'reported_none')
        self.assertNotEqual(result['mode'], 'safety_review')
        self.assertEqual(care.screening_status({'selected_options': []}), 'unknown')
        self.assertEqual(care.screening_status({**row, 'state': 'unknown'}), 'unknown')
        self.assertEqual(care.screening_status(None), 'unknown')
        self.assertEqual(care.screening_status({'value': None}), 'unknown')

    def test_historical_none_does_not_exclude_risk_today_or_refresh_at_migration(self):
        row = {'value': '以上情况均无', 'state': 'reported', 'selected_options': [],
               'legacy_recorded_at': '2026-11-16T13:49:30.923Z',
               'verified_at': '2026-12-05T12:00:00Z', 'updated_at': '2026-12-05T12:00:00Z'}
        policy = care.consultation_policy([], {'reported_intake': {'risk_screening': row}})
        self.assertEqual(policy['screening_original_report'], 'reported_none')
        self.assertEqual(policy['screening_status'], 'unknown')
        self.assertEqual(policy['screening_observation_date'], '2026-11-16')
        self.assertEqual(care.observation_date({'updated_at': 1796430000}), None)

    def test_time_navigation_preserves_future_unknown_and_positive_risks(self):
        rows = {'lab': {'value': '5.5 mmol/L', 'legacy_recorded_at': '2026-11-16'},
                'undated': {'value': 'HR 62', 'updated_at': '2026-12-05'},
                'future': {'value': '尚未采样', 'recorded_at': '2027-01-01'},
                'risk_screening': {'selected_options': ['acute_chest_pain'], 'recorded_at': '2026-11-16'}}
        result = care.temporal_evidence(rows, date(2026, 12, 5))
        self.assertEqual({g['status'] for g in result['groups']},
                         {'historical_report', 'date_unknown', 'future_record'})
        self.assertEqual(care.consultation_policy([], {'reported_intake': rows})['mode'], 'safety_review')
        self.assertEqual(care.observation_date({'recorded_at': 'broken', 'legacy_recorded_at': '2026-11-16'}), None)
        self.assertEqual(care.observation_date({'recorded_at': '2026-12-05T23:50:00'}), date(2026, 12, 5))
        self.assertEqual(care.observation_date({'recorded_at': '2026-12-05T18:00:00Z'}), date(2026, 12, 6))

    def test_treatment_request_enters_clinical_plan_without_another_question_round(self):
        for text in ('有推荐的治疗方案吗', '请给我中西医诊断', '这个方案再详细一些', '给一个参考方案就好',
                     '给我一个康养方案', '有诊疗方案吗', '请给我一个健康管理方案'):
            result = care.consultation_policy([{'role': 'user', 'content': text}], {})
            self.assertEqual(result['reply_intent'], 'clinical_plan', text)
            self.assertTrue(result['explicit_plan_request'], text)

    def test_post_plan_update_is_a_delta_and_ordinary_drug_history_is_not_a_request(self):
        branch = [{'role': 'assistant', 'content': '## 康养方案\n' + '仅为合成方案。' * 50},
                  {'role': 'user', 'content': '最近未用药，大便正常'}]
        self.assertEqual(care.consultation_policy(branch, {})['reply_intent'], 'brief_update')
        branch[-1]['content'] = '请推荐治疗辅助方案'
        self.assertEqual(care.consultation_policy(branch, {})['reply_intent'], 'clinical_plan')
        for text in ('没有接受过治疗，近两周未用药。', '之前有针灸治疗，最近已经停止。', '之前医生给我治疗方案，目前没有执行。'):
            branch[-1]['content'] = text
            result = care.consultation_policy(branch, {})
            self.assertFalse(result['explicit_plan_request'], text)
            self.assertEqual(result['reply_intent'], 'brief_update', text)

    def test_generation_fingerprint_changes_with_prompt_contract_not_only_customer_data(self):
        import hashlib
        import json
        source = {'clinical_data': {'fixture': True}, 'care_prompt_contract': care.master_evidence('wellness')}
        current = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        previous = copy.deepcopy(care.SYSTEM)
        previous['version'] = 'care-master-20261203-v1'
        previous.pop('clinical_task_version')
        with patch.object(care, 'SYSTEM', previous):
            source['care_prompt_contract'] = care.master_evidence('wellness')
            old = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        self.assertNotEqual(current, old)

    def test_short_future_plan_mention_does_not_count_as_a_delivered_plan(self):
        branch = [{'role': 'assistant', 'content': '后续可以给康养方案。'}, {'role': 'user', 'content': '两周左右'}]
        self.assertEqual(care.consultation_policy(branch, {})['reply_intent'], 'semantic_consultation')
        self.assertNotEqual(care.consultation_policy(branch, {})['reply_intent'], 'brief_update')

    def test_clinical_tasks_are_separate_from_expert_experience_and_share_original_provenance(self):
        self.assertEqual(care.SYSTEM['clinical_task_source']['commit'], care.BASELINE['source_commit'])
        self.assertEqual(len(care.SYSTEM['clinical_tasks']), 3)
        self.assertEqual(care.master_evidence()['clinical_task_version'], care.SYSTEM['clinical_task_version'])
        self.assertIn('供医生审阅修改', care.master_prompt())
        self.assertIn('不能用另一份生活方式清单替代', care.master_prompt())

    def test_age_has_current_assessment_date_and_requires_known_solar_calendar(self):
        policy = care.consultation_policy([], {'reported_intake': {
            'profile.birth_date': {'value': '2000-01-01'}, 'profile.calendar_type': {'value': 'solar'}}})
        self.assertEqual(policy['age_years_from_reported_solar_birth'], int(policy['assessment_date'][:4]) - 2000)
        for calendar in ('lunar', ''):
            policy = care.consultation_policy([], {'reported_intake': {
                'profile.birth_date': {'value': '2000-01-01'}, 'profile.calendar_type': {'value': calendar}}})
            self.assertIsNone(policy['age_years_from_reported_solar_birth'])

    def test_safety_references_are_scoped_navigation_not_new_patient_facts(self):
        self.assertIsNone(care.safety_reference_context({'sleep': {'value': '难入睡'}}, []))
        selected = care.safety_reference_context({'history': {'value': '过去肾功能不足；度洛西汀、利伐沙班、右佐匹克隆用药史'}}, [])
        self.assertEqual(selected['selection'], 'lexical_recall_not_diagnosis')
        self.assertEqual({item['id'] for item in selected['references']},
                         {item['id'] for item in care.SAFETY['references']})
        # A negated mention may trigger review, never a new confirmed diagnosis.
        self.assertEqual(care.safety_reference_context({'history': {'value': '否认肾病'}}, [])['selection'],
                         'lexical_recall_not_diagnosis')
        ignored = care.safety_reference_context({'history': {'value': '透析', 'state': 'unknown'}}, [])
        self.assertIsNone(ignored)

    def test_changed_reference_content_changes_source_provenance_even_at_same_version(self):
        before = care.master_evidence()['safety_references_sha256']
        changed = copy.deepcopy(care.SAFETY)
        changed['references'][0]['note'] += '经核实的来源更正。'
        with patch.object(care, 'SAFETY', changed):
            self.assertNotEqual(care.master_evidence()['safety_references_sha256'], before)


if __name__ == '__main__': unittest.main()
