"""Synthetic privacy canaries and evidence-preservation contracts. No patient data."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_webui.utils import care_privacy as privacy, care_context, care_trace, care_usage


def dump(x):
    return json.dumps(x, ensure_ascii=False)


def sample():
    return {'client': {'name': '虚构甲', 'number': 'QY-ABC1234567'},
            'hospital': {'name': '示例康复中心', 'knowledge': [{'body': '虚构甲随访，脉细'}]},
            'reported_intake': {'profile.birth_date': '1956-02-08', 'profile.sex': 'female',
                                'profile.current_residence': '山东省示例市绿荫街58号',
                                'profile.birth_time': '16:30', 'profile.calendar_type': 'solar'},
            'feedback': [{'author': '虚构乙', 'body': '虚构甲未服药'}],
            'attachment_context': {'items': [{'id': 'f1', 'name': '报告秘密.pdf',
                'original_content_type': 'application/pdf', 'text': '姓名:虚构甲，Hb 92 g/L'}]},
            'recent_conversation': [{'author': '虚构丙', 'content': '虚构甲诉夜尿3次'}]}


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.src = sample()
        self.view = privacy.Projection(self.src)

    def assertPrivate(self, value):
        s = dump(value)
        for token in ('虚构甲', '虚构乙', '虚构丙', '例康复中心', '绿荫街', 'ABC1234567', '1956-02-08',
                      '报告秘密', '13800000021', '11010119560208012X', '秘密标记', 'data:image', 'image_url',
                      'example.invalid', 'SIGNATURE_PRIVATE', '大化路', '林小乙', '张晓冬'):
            self.assertNotIn(token, s, token)

    def test_structured_age_role_and_immutable_evidence(self):
        original = copy.deepcopy(self.src)
        value = self.view.clean(self.src)
        self.assertPrivate(value)
        self.assertEqual(self.src, original)
        self.assertEqual(value['client']['name'], '患者本人')
        self.assertRegex(value['reported_intake']['profile.birth_date'], r'现龄\d+岁')
        self.assertEqual(value['reported_intake']['profile.sex'], 'female')
        self.assertEqual(value['reported_intake']['profile.current_residence'], '山东省')
        self.assertEqual(value['attachment_context']['items'][0]['id'], 'f1')
        self.assertIn('Hb 92 g/L', dump(value))
        self.assertEqual(self.view.clean(value), value)

    def test_retains_exact_clinical_facts_dates_and_speaker_statements(self):
        for fact in ('症状发生于2026-09-12，今日缓解。', '2026-11-03起头痛，现住院第3天；否认胸痛。', '患者：胃脘痛，未用药。',
                     '女儿：夜间多尿，患者：已服阿司匹林。', '家属代述，父亲有高血压史，母亲否认糖尿病。',
                     '剂量0.25 mg，每日2次，体温37.8℃，血压135/78 mmHg，HbA1c 7.1%。',
                     '舌淡苔白，脉细；怕冷、汗少。肌酐89 μmol/L，白细胞4.5×10^9/L。',
                     '复诊2026年12月8日。既往青霉素过敏，昨日停药，夜尿3次。',
                     '妊娠12周，否认出血，既往房颤，华法林2.5mg。古籍《伤寒论》原文。',
                     '患者本人，既往住院2次。服用二甲双胍500mg，eGFR 61 mL/min/1.73m²。'):
            self.assertEqual(self.view.text(fact), fact)

    def test_multiple_encodings_relatives_identity_addresses_and_labels(self):
        s = self.view.text('虚 构 甲，姓名：张晓冬；女儿林小乙代述，脉细。医师虚构乙，虚构丙记录。'
            '身份证11010119560208012X，13800000021，邮箱name@example.invalid，床号88，病案号H8731，'
            '医保号 Y892，现住山东省示例市大化路31号，工作单位：秘密标记。'
            '电话+86 138 0000 0021，１１０１０１１９５６０２０８０１２Ｘ，138\u200b00000021。')
        self.assertPrivate(s)
        for token in ('H8731', 'Y892', '0000 0021', '１１０１０１', '虚 构 甲', '88'):
            self.assertNotIn(token, s)
        self.assertIn('女儿', s)
        self.assertIn('脉细', s)

    def test_multiturn_payload_tool_calls_history_retry_and_headers(self):
        body = {'model': 'deepseek-v4.1-flash-1017', 'stream': True, 'user': '秘密标记',
                'metadata': {'phone': '13800000021'}, 'extra_body': {'raw': '秘密标记'},
                'messages': [
                    {'role': 'system', 'content': '固定规范\n' + privacy.MARKER + dump(self.src)},
                    {'role': 'user', 'name': '秘密标记', 'content': '虚构甲夜尿3次，电话13800000021。'},
                    {'role': 'assistant', 'content': '虚构乙记录血压152/90，否认头痛。',
                     'tool_calls': [{'id': 'call_1', 'type': 'function', 'function': {
                         'name': 'read_care_archive_history', 'arguments': dump({'query': '虚构甲服药'})}}]},
                    {'role': 'tool', 'tool_call_id': 'call_1', 'content': dump({'filename': '报告秘密.pdf',
                        'text': '原记录2026-10-04，虚构丙复核，血钾3.8 mmol/L，证件11010119560208012X'})},
                    {'role': 'user', 'content': [{'type': 'text', 'text': '今日苔白，无出血'},
                       {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,SIGNATURE_PRIVATE'}}]}],
                'tools': [{'type': 'function', 'function': {'name': 'read_care_archive_history'}}]}
        headers = {'Authorization': 'Bearer synthetic', 'X-OpenWebUI-User-Email': 'name@example.invalid',
                   'Cookie': 'SIGNATURE_PRIVATE', 'X-Forwarded-For': '秘密标记'}
        before = copy.deepcopy(body)
        for _ in range(2):
            result, h = privacy.provider_payload(body, headers, self.src)
            self.assertPrivate([result, h])
            self.assertEqual(h, {'Authorization': 'Bearer synthetic'})
            self.assertEqual(body, before)
            self.assertEqual(result['tools'], body['tools'])
            self.assertEqual(result['model'], body['model'])
            self.assertTrue(result['stream'])
            self.assertEqual(len(result['messages']), len(body['messages']))
            for fact in ('夜尿3次', '152/90', '否认头痛', '2026-10-04', '3.8 mmol/L', '苔白', '无出血',
                         'call_1', '模型未查看图片', '固定规范'):
                self.assertIn(fact, dump(result))

    def test_no_remote_files_hidden_layers_or_image_payload(self):
        for part in ({'type': 'input_file', 'file_data': 'SIGNATURE_PRIVATE'},
                     {'type': 'input_image', 'image_url': 'https://example.invalid/SIGNATURE_PRIVATE'},
                     {'type': 'image', 'source': {'type': 'base64', 'data': 'SIGNATURE_PRIVATE'}},
                     {'type': 'input_audio', 'input_audio': {'data': 'SIGNATURE_PRIVATE'}},
                     {'type': 'resource', 'resource': {'blob': 'SIGNATURE_PRIVATE'}}):
            result, _ = privacy.provider_payload({'input': [{'role': 'user', 'content': [part]}]}, {}, self.src)
            self.assertPrivate(result)
            self.assertFalse(result['store'])
        self.assertPrivate(self.view.text('![](data:image/png;base64,SIGNATURE_PRIVATE) https://example.invalid/test'))

    def test_split_before_paging_keeps_original_checksums(self):
        value = {'summary': '甲' * 992 + '11010119560208012X，虚构甲' + '乙' * 1000 + '，夜尿3次'}
        source = {'current': value}
        checksum = care_context.digest(value)
        pages = []
        offset = 0
        while offset is not None:
            page = care_context.read_source_page(source, 'current', offset=offset, limit=1000,
                                                  expected_sha256=checksum, projection=self.view)
            pages.append(page['text'])
            self.assertEqual(page['section_sha256'], checksum)
            offset = page['next_offset']
        output = ''.join(pages)
        self.assertPrivate(output)
        self.assertEqual(hashlib.sha256(output.encode()).hexdigest(), page['view_sha256'])
        self.assertIn('夜尿3次', output)
        self.assertEqual(checksum, care_context.digest(value))
        self.assertTrue(care_context.read_source_page(source, 'current', expected_sha256='stale',
                                                       projection=self.view)['source_changed'])

    def test_per_request_scope_and_no_global_map(self):
        self.assertEqual(privacy.Projection().text('虚构甲'), '虚构甲')
        self.assertEqual(self.view.text('虚构甲'), '患者本人')
        self.assertNotEqual(privacy.Projection({'author': '虚构甲'}).text('虚构甲'), '患者本人')

    def test_embeddings_and_raw_capture_protected_even_with_trace_switch(self):
        with patch.dict(os.environ, {'CARE_USAGE_ENVIRONMENT': 'production', 'CARE_TRACE_ENABLED': 'true'}):
            self.assertFalse(care_trace.enabled())
            self.assertEqual(care_trace.read_events('synthetic'), [])
            with self.assertRaises(FileNotFoundError):
                care_trace.read_blob('a' * 64)
            clean = privacy.embedding_input(['虚构乙，姓名：张晓冬，电话13800000021，脉细。'],
                                            SimpleNamespace(name='虚构乙'))
            self.assertPrivate(clean)
            self.assertIn('脉细', clean[0])

    def test_overdeep_input_rejected_instead_of_unsanitized_fallback(self):
        value = '秘密标记'
        for _ in range(56):
            value = [value]
        with self.assertRaises(ValueError):
            privacy.provider_payload({'input': value}, {}, self.src)

    def test_production_manifest_reflects_capture_flags(self):
        source = (Path(__file__).resolve().parents[1] / 'deploy/update_care.py').read_text(encoding='utf-8')
        self.assertIn("CARE_TRACE_ENABLED='false'", source)
        self.assertIn("CARE_TEXT_ONLY='1'", source)
        self.assertIn("'diagnostics_enabled': env['CARE_TRACE_ENABLED']", source)
        self.assertIn("'care_text_only': env['CARE_TEXT_ONLY']", source)

    def test_local_parser_only(self):
        for kind, url, allowed in [('tika', 'http://tika:9998', 'tika'),
                                   ('tika', 'http://tika:9998@outsider.invalid', ''),
                                   ('mistral_ocr', 'http://tika:9998', ''), ('external', '', '')]:
            settings = privacy.local_extraction_config({'rag.content_extraction_engine': kind,
                'rag.tika_server_url': url, 'rag.pdf_extract_images': True})
            self.assertEqual(settings['rag.content_extraction_engine'], allowed)
            self.assertFalse(settings['rag.pdf_extract_images'])

    def test_receipt_committed_without_request_body(self):
        with tempfile.TemporaryDirectory() as temp:
            store = care_usage.UsageStore(Path(temp) / 'ledger.sqlite')
            checksum = hashlib.sha256(dump(self.src).encode()).hexdigest()
            identifier = store.start({}, provider='synthetic', model='synthetic', receipt=(privacy.POLICY, checksum))
            with store.db() as db:
                row = db.execute('SELECT * FROM privacy_receipts WHERE call_id=?', (identifier,)).fetchone()
                self.assertEqual(tuple(row), (identifier, privacy.POLICY, checksum))
                self.assertPrivate(list(db.iterdump()))
