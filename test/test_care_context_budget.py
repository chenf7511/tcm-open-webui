"""Budget, multimodal accounting and stale-summary regressions; fictional input."""
import copy
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / 'backend/open_webui/utils/care_context_budget.py'
spec = importlib.util.spec_from_file_location('clinical_budget_subject', path)
budget = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = budget
spec.loader.exec_module(budget)


class ClinicalBudgetContracts(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {'CARE_CONTEXT_BUDGET_POLICY': 'v1'})
        self.environment.start()
        self.scope = {'hospital_id': 'fictional-hospital', 'resident_id': 'fictional-client', 'source_version': 'v1'}
        self.meter = budget.Meter(counter=len, name='test_character_estimate')

    def tearDown(self):
        self.environment.stop()

    def metadata(self):
        return {'care_budget_scope': copy.deepcopy(self.scope)}

    def messages(self):
        return [{'id': 'a', 'role': 'user', 'content': '11月16日自述；过敏未知', 'user_id': 'doctor-a'},
                {'id': 'b', 'role': 'assistant', 'content': '待核实，不是本次阴性'},
                {'id': 'c', 'role': 'user', 'content': '12月5日更正；原方案撤回'}]

    def checkpoint(self):
        messages, metadata = self.messages(), self.metadata()
        budget.guard_checkpoints(messages, metadata)
        messages[2]['contextSummary'] = '历史自述，过敏未知；原方案待核实。'
        messages[2]['contextSummaryProvenance'] = budget.summary_provenance(messages[2], messages[2]['contextSummary'], metadata)
        return messages, metadata

    def test_total_includes_system_tools_and_tool_results_without_changing_input(self):
        payload = {'model': 'fixture', 'max_tokens': 200,
                   'messages': [{'role': 'system', 'content': '规则'}, {'role': 'user', 'content': '提问'},
                                {'role': 'tool', 'tool_call_id': 'x', 'content': '完整原文'}],
                   'tools': [{'type': 'function', 'function': {'name': 'read', 'description': '工具说明'}}]}
        before = copy.deepcopy(payload)
        result = budget.measure(payload, meter=self.meter)
        self.assertEqual(result['estimated_input_tokens'], sum(result['categories'].values()))
        self.assertTrue(all(result['categories'][k] > 0 for k in ('system', 'tool_results', 'tool_definitions')))
        self.assertEqual(result['output_reserve_tokens'], 200)
        self.assertEqual(payload, before)
        self.assertFalse(result['supplier_usage'])

    def test_long_tool_return_is_counted_again_on_each_request(self):
        base = {'messages': [{'role': 'tool', 'content': '原文'}]}
        first = budget.measure(base, meter=self.meter)
        base['messages'][0]['content'] *= 1000
        self.assertGreater(budget.measure(base, meter=self.meter)['estimated_input_tokens'], first['estimated_input_tokens'])

    def test_image_base64_not_counted_as_text_and_unknown_cost_is_honest(self):
        payload = {'messages': [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + 'A'*100000}}]}]}
        result = budget.measure(payload, meter=self.meter)
        self.assertLess(result['estimated_input_tokens'], 10000)
        self.assertEqual(result['image_parts'], 1)
        self.assertFalse(result['multimodal_cost_verified'])
        self.assertFalse(result['input_fit_verified'])

    def test_unknown_window_does_not_claim_provider_fit(self):
        result = budget.measure({'messages': []}, settings=budget.Settings(), meter=self.meter)
        self.assertIsNone(result['hard_input_limit_tokens'])
        self.assertFalse(result['hard_budget_exceeded'])
        self.assertEqual(result['window_limit_source'], 'unknown')

    def test_explicit_window_reserves_output_and_margin(self):
        settings = budget.Settings(soft_input=1000, output_reserve=300, safety_reserve=100, window=1000)
        result = budget.measure({'messages': [{'role': 'user', 'content': 'X'*700}]}, settings=settings, meter=self.meter)
        self.assertEqual(result['hard_input_limit_tokens'], 600)
        self.assertEqual(result['input_target_tokens'], 600)
        self.assertTrue(result['hard_budget_exceeded'])
        self.assertFalse(result['originals_truncated'])

    def test_request_output_reserve_overrides_default(self):
        result = budget.measure({'messages': [], 'max_completion_tokens': 900}, settings=budget.Settings(window=1000, safety_reserve=10), meter=self.meter)
        self.assertEqual(result['hard_input_limit_tokens'], 90)

    def test_window_applies_only_to_the_explicitly_configured_model(self):
        with patch.dict(os.environ, {'CARE_CONTEXT_MODEL_ID': 'fixture', 'CARE_CONTEXT_WINDOW_TOKENS': '64000'}):
            self.assertEqual(budget.Settings.environment('fixture').window, 64000)
            self.assertIsNone(budget.Settings.environment('other').window)

    def test_invalid_output_setting_rejected_instead_of_zero_cost(self):
        for value in (-1, 0, True, False, 'all'):
            with self.assertRaises(ValueError):
                budget.measure({'messages': [], 'max_tokens': value}, meter=self.meter)

    def test_history_budget_accounts_for_current_system_and_tool_schema(self):
        metadata = self.metadata()
        first = budget.prepare_history_budget({'messages': []}, metadata, meter=self.meter)
        available = metadata['care_history_budget_tokens']
        budget.prepare_history_budget({'messages': [{'role': 'system', 'content': '资料'*200}], 'tools': [{'description': '定义'*200}]}, metadata, meter=self.meter)
        self.assertLess(metadata['care_history_budget_tokens'], available)
        self.assertEqual(first['policy_version'], budget.VERSION)

    def test_complete_turns_and_active_tool_chain_stay_together(self):
        messages = self.messages() + [{'role': 'assistant', 'tool_calls': [{'id': 'call'}]},
                                      {'role': 'tool', 'tool_call_id': 'call', 'content': 'new evidence'}]
        self.assertEqual(budget.history_boundary(messages, 1, meter=self.meter), 2)
        self.assertEqual(budget.history_boundary(messages[:2], 1, meter=self.meter), 0)

    def test_same_original_prefix_allows_checkpoint(self):
        messages, metadata = self.checkpoint()
        guarded = budget.guard_checkpoints(messages, metadata)
        self.assertIn('contextSummary', guarded[2])
        self.assertEqual(metadata['care_summary_checkpoints_rejected'], [])

    def test_source_correction_and_hospital_or_client_change_invalidates(self):
        for key in ('source_version', 'hospital_id', 'resident_id'):
            messages, metadata = self.checkpoint()
            metadata['care_budget_scope'][key] = 'changed'
            self.assertNotIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_earlier_message_edit_author_or_attachment_invalidates(self):
        for key, value in [('content', '更正后的原话'), ('user_id', 'nurse-b'), ('files', [{'id': 'changed'}])]:
            messages, metadata = self.checkpoint()
            messages[0][key] = value
            self.assertNotIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_summary_edit_cannot_reuse_old_provenance(self):
        messages, metadata = self.checkpoint()
        messages[2]['contextSummary'] = '没有来源支持的新结论'
        self.assertNotIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_newer_messages_do_not_invalidate_unchanged_old_prefix(self):
        messages, metadata = self.checkpoint()
        messages.append({'id': 'd', 'role': 'assistant', 'content': '后续草稿'})
        self.assertIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_usage_changes_are_not_original_content_changes(self):
        messages, metadata = self.checkpoint()
        messages[0]['usage'] = {'input_tokens': 123}
        self.assertIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_unproven_generic_and_mid_tool_summaries_cannot_hide_originals(self):
        messages, metadata = self.messages(), self.metadata()
        messages[2]['contextSummary'] = '旧无来源摘要'
        messages[1]['output'] = [{'type': 'open_webui:context_compaction', 'summary': '截取内容'}]
        guarded = budget.guard_checkpoints(messages, metadata)
        self.assertEqual(len(guarded), 3)
        self.assertEqual(guarded[1]['output'], [])
        self.assertNotIn('contextSummary', guarded[2])
        self.assertIn('contextSummary', messages[2])

    def test_rollback_replays_originals_without_reusing_unverified_clinical_checkpoint(self):
        messages, metadata = self.checkpoint()
        with patch.dict(os.environ, {'CARE_CONTEXT_BUDGET_POLICY': ''}):
            result = budget.guard_checkpoints(messages, metadata)
            self.assertEqual(len(result), len(messages))
            self.assertNotIn('contextSummary', result[2])
        self.assertNotIn('contextSummary', budget.guard_checkpoints(messages, {})[2])
        ordinary = [{'role': 'user', 'contextSummary': 'ordinary summary', 'content': 'original'}]
        self.assertIs(budget.guard_checkpoints(ordinary, {}), ordinary)

    def test_medication_date_and_unknown_original_survive_a_bad_summary(self):
        import json
        source = {'id': 'fact-a', 'role': 'user', 'user_id': 'nurse-a', 'timestamp': 1794816000,
                  'content': '2026-11-16：药物甲5 mg，过敏未知；不是本次筛查结果。'}
        value = json.loads(budget.clinical_summary('错误摘要未提用药', [source]))
        self.assertEqual(value['reported_source_quotes'][0]['original_text'], source['content'])
        self.assertEqual(value['reported_source_quotes'][0]['status'], 'reported_original_not_verified_current_fact')
        self.assertEqual(value['derived_summary'], '错误摘要未提用药')

    def test_evidence_does_not_clip_long_original_or_promote_assistant_inference(self):
        import json
        content = '用药待核实；' + '原话。'*5000
        value = json.loads(budget.clinical_summary('摘要', [{'role': 'user', 'content': content},
            {'role': 'assistant', 'content': '推测过敏已排除'}]))
        self.assertEqual(len(value['reported_source_quotes']), 1)
        self.assertEqual(value['reported_source_quotes'][0]['original_text'], content)

    def test_rolling_summary_retains_previous_quotes_and_new_correction(self):
        import json
        old = budget.clinical_summary('旧摘要', [{'id': 'a', 'role': 'user', 'content': '药物甲5 mg，过敏未知'}])
        new = json.loads(budget.clinical_summary('新摘要', [{'id': 'b', 'role': 'user', 'content': '更正：原方案撤回'}], old))
        self.assertEqual(len(new['reported_source_quotes']), 2)
        self.assertEqual(new['reported_source_quotes'][1]['message_id'], 'b')

    def test_older_stale_checkpoint_does_not_invalidate_a_later_valid_one(self):
        messages, metadata = self.checkpoint()
        metadata['care_budget_scope']['source_version'] = 'v2'
        messages.append({'id': 'd', 'role': 'user', 'content': '更正后继续'})
        budget.guard_checkpoints(messages, metadata)
        messages[-1]['contextSummary'] = '新摘要'
        messages[-1]['contextSummaryProvenance'] = budget.summary_provenance(messages[-1], '新摘要', metadata)
        guarded = budget.guard_checkpoints(messages, metadata)
        self.assertEqual(metadata['care_summary_checkpoints_accepted'], ['d'])
        self.assertEqual(metadata['care_summary_checkpoints_rejected'], ['c'])
        self.assertEqual(guarded[-1]['contextSummary'], '新摘要')

    def test_expert_transport_excludes_derived_checkpoints_but_preserves_original_text(self):
        message = {'id': 'human-a', 'role': 'user', 'content': '原始报告；contextSummary是原话的一部分',
                   'contextSummary': '服务端生成的摘要', 'contextSummaryProvenance': {'derived': True},
                   'files': [{'id': 'file-a'}], 'output': [
                       {'type': 'open_webui:context_compaction', 'summary': '隐藏摘要'},
                       {'type': 'message', 'content': '完整原始答复'}]}
        before = copy.deepcopy(message)
        payload = budget.original_chat_payload(message)
        self.assertEqual(payload['content'], message['content'])
        self.assertEqual(payload['files'], message['files'])
        self.assertEqual(payload['output'], [message['output'][1]])
        self.assertNotIn('contextSummary', payload)
        self.assertNotIn('contextSummaryProvenance', payload)
        self.assertEqual(message, before)

    def test_irreducible_quotes_do_not_trigger_pointless_repeated_summaries(self):
        messages = [{'role': 'user', 'content': '更正：' + '原话不能截断'*1000}]
        self.assertTrue(budget.preserved_evidence_over_budget(messages, None, 100, self.meter))
        self.assertFalse(budget.preserved_evidence_over_budget([{'role': 'user', 'content': '一般交流'}], None, 1, self.meter))

    def test_document_history_reuses_only_valid_clinical_summary(self):
        messages, metadata = self.checkpoint()
        view = budget.clinical_history_view(messages, metadata)
        self.assertEqual(view['selected_message_ids'], ['c'])
        self.assertEqual(view['summary_covered_message_count'], 2)
        self.assertFalse(view['all_history_loaded_as_originals'])
        metadata['care_budget_scope']['source_version'] = 'corrected'
        view = budget.clinical_history_view(messages, metadata)
        self.assertEqual(view['selected_message_ids'], ['a', 'b', 'c'])
        self.assertTrue(view['all_history_loaded_as_originals'])
        self.assertIsNone(view['conversation_summary'])

    def test_serialization_defaults_do_not_invalidate_unchanged_originals(self):
        messages, metadata = self.checkpoint()
        messages[0].update(output=[], files=[], tool_calls=[], parentId=None)
        self.assertIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])

    def test_responses_instructions_input_and_output_reserve_are_counted(self):
        result = budget.measure({'instructions': 'system rules', 'input': 'current question', 'max_output_tokens': 300}, meter=self.meter)
        self.assertGreater(result['categories']['system'], 0)
        self.assertGreater(result['categories']['conversation'], 0)
        self.assertEqual(result['output_reserve_tokens'], 300)

    def test_responses_images_are_reserved_separately(self):
        result = budget.measure({'input': [{'type': 'input_image', 'image_url': 'data:image/png;base64,' + 'A'*100000}]}, meter=self.meter)
        self.assertEqual(result['image_parts'], 1)
        self.assertLess(result['estimated_input_tokens'], 10000)

    def test_long_history_boundary_counts_each_message_once(self):
        calls = []
        meter = budget.Meter(counter=lambda text: calls.append(text) or len(text))
        messages = [{'id': str(i), 'role': 'user' if i % 2 == 0 else 'assistant', 'content': 'synthetic'} for i in range(1000)]
        budget.history_boundary(messages, 1, meter=meter)
        self.assertEqual(len(calls), len(messages))

    def test_changed_original_order_invalidates_streaming_prefix(self):
        messages, metadata = self.checkpoint()
        messages[0], messages[1] = messages[1], messages[0]
        self.assertNotIn('contextSummary', budget.guard_checkpoints(messages, metadata)[2])


if __name__ == '__main__':
    unittest.main()
