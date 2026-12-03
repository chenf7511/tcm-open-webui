import copy
import unittest
from unittest.mock import patch
from open_webui.utils import care_prompts as care


class MasterPromptTest(unittest.TestCase):
    def test_all_tasks_share_positioning_and_methodology(self):
        for kind in ('conversation', 'guidance', 'intake', 'wellness'):
            prompt = care.master_prompt(kind)
            self.assertIn(care.SYSTEM['version'], prompt)
            for section in care.BASELINE['methodology_sections']:
                self.assertIn(section['content'], prompt)
            for item in care.BASELINE['reasoning_framework']:
                self.assertIn(item['guidance'], prompt)
            self.assertEqual(care.master_evidence(kind)['methodology_version'], care.BASELINE['methodology_version'])

    def test_question_budget_converges_but_keeps_safety_priority(self):
        branch = [{'role': 'user', 'content': '合成补充', 'timestamp': i + 1} for i in range(3)]
        self.assertEqual(care.consultation_policy(branch[:2], {})['mode'], 'focused_followup')
        self.assertEqual(care.consultation_policy(branch, {})['mode'], 'plan_first')
        self.assertEqual(care.consultation_policy(branch, {'reported_intake': {
            'risk_screening': {'selected_options': ['acute_chest_pain']}}})['mode'], 'safety_review')

    def test_explicit_request_or_unavailable_answer_converges_early(self):
        for text in ('先给我一个方案', '不要再问了', '不知道'):
            self.assertEqual(care.consultation_policy([{'role': 'user', 'content': text}], {})['mode'], 'plan_first')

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


if __name__ == '__main__': unittest.main()
