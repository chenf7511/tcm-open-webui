"""Offline guards for cloud dev config, synthetic sandbox stores, and mobile/WeChat UI invariants."""
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_seeder_module():
    source = ROOT / 'scripts/care-dev/seed_e2e_sandbox.py'
    spec = importlib.util.spec_from_file_location('care_seed_e2e_sandbox', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CloudE2EGuardsTest(unittest.TestCase):
    def test_sandbox_seeder_refuses_production_or_existing_db_without_overwrite(self):
        seeder = load_seeder_module()
        with tempfile.TemporaryDirectory(prefix='care-seed-guard-') as tmp:
            data_dir = Path(tmp)
            valid_env = {
                'APP_BUILD_HASH': 'care-iteration-qa-cloud-e2e-test',
                'CARE_PHONE_AUTH_PROVIDER': 'mock',
                'CARE_PHONE_AUTH_TEST_ONLY': '1',
            }
            for bad_env in (
                dict(valid_env, APP_BUILD_HASH='production'),
                dict(valid_env, APP_BUILD_HASH=''),
                dict(valid_env, CARE_PHONE_AUTH_PROVIDER='aliyun'),
                dict(valid_env, CARE_PHONE_AUTH_TEST_ONLY='0'),
            ):
                with patch.dict(os.environ, bad_env, clear=False):
                    with self.assertRaises(AssertionError):
                        seeder.verify_sandbox_safety(data_dir, overwrite=False)

            (data_dir / 'webui.db').write_bytes(b'existing')
            with patch.dict(os.environ, valid_env, clear=False):
                with self.assertRaises(AssertionError):
                    seeder.verify_sandbox_safety(data_dir, overwrite=False)
                seeder.verify_sandbox_safety(data_dir, overwrite=True)

    def test_synthetic_retained_history_store_projects_cases_and_assets_cleanly(self):
        seeder = load_seeder_module()
        from open_webui.utils import care_history_store as store
        from open_webui.utils.care_legacy_conversation import conversation_documents

        with tempfile.TemporaryDirectory(prefix='care-retained-seed-') as tmp:
            data_dir = Path(tmp)
            seeder.build_retained_stores(data_dir)
            retained_root = data_dir / 'retained_history'

            stats = store.stats(retained_root)
            self.assertEqual(stats['counts'].get('tcm_cases'), 2)
            self.assertEqual(stats['files'], 1)
            self.assertEqual(stats['missing_files'], 1)
            self.assertEqual(stats['manifest'].get('synthetic_only'), 'true')
            self.assertTrue(stats['manifest'].get('captured_at'))

            catalog = store.catalog(retained_root, kind='tcm_cases')
            self.assertEqual(catalog['total'], 2)

            for item in catalog['items']:
                source, row = store.record(retained_root, 'tcm_cases', item['id'])
                self.assertIn('data', source)
                case_data = source['data']
                self.assertIn('纯虚构原主诉', case_data.get('patient_text', ''))
                twin = (case_data.get('profile_data') or {}).get('digital_twin') or {}
                docs = conversation_documents({'current': twin})
                self.assertGreaterEqual(len(docs), 2)
                self.assertEqual(row['name'], item['name'])

            with store.connect(retained_root) as db:
                assets = [
                    dict(r)
                    for r in db.execute(
                        'SELECT id,filename,available,sha256 FROM assets WHERE case_id=?',
                        ('synth-ret-001',),
                    )
                ]
            self.assertEqual(len(assets), 1)
            self.assertEqual(assets[0]['available'], 1)
            blob_path = retained_root / 'blobs' / assets[0]['sha256']
            self.assertTrue(blob_path.is_file())
            self.assertEqual(
                hashlib.sha256(blob_path.read_bytes()).hexdigest(),
                assets[0]['sha256'],
            )

    def test_cloud_dev_and_mobile_ui_regression_invariants(self):
        vite_cfg = (ROOT / 'vite.config.ts').read_text(encoding='utf-8')
        self.assertIn("path.join(repoRoot, 'deploy')", vite_cfg)
        self.assertIn("'**/.venv/**'", vite_cfg)
        self.assertIn("'/expert-review'", vite_cfg)
        self.assertIn("'/.well-known'", vite_cfg)

        env_example = (ROOT / '.devcontainer/care.env.example').read_text(encoding='utf-8')
        self.assertIn('STATIC_DIR=', env_example)
        self.assertIn('CARE_BRAND_NAME=岐元中医智能体', env_example)

        companion = (ROOT / 'src/lib/components/chat/CareCompanion.svelte').read_text(encoding='utf-8')
        self.assertNotIn('class="checkbox"', companion)
        self.assertIn("input:not([type='checkbox'])", companion)
        self.assertIn('appearance: auto;', companion)
        self.assertIn('@media (max-height: 560px)', companion)

        care_page = (ROOT / 'src/routes/(app)/care/+page.svelte').read_text(encoding='utf-8')
        self.assertIn('{#if hospitalReady && activeHospital}{#key activeHospital}<CareTeamTasks />{/key}{/if}', care_page)
        self.assertIn('@media (max-height: 560px)', care_page)

        phone_login = (ROOT / 'src/lib/components/auth/LegacyPhoneLogin.svelte').read_text(encoding='utf-8')
        self.assertIn('cooldownUntilByMobile', phone_login)
        self.assertIn('class="secondary"', phone_login)

        queue_status = (ROOT / 'src/lib/components/chat/CareQueueStatus.svelte').read_text(encoding='utf-8')
        self.assertIn('latestCompletedAt', queue_status)

        sidebar = (ROOT / 'src/lib/components/chat/CareSidebar.svelte').read_text(encoding='utf-8')
        self.assertIn('event.relatedTarget instanceof Node', sidebar)

        manage_page = (ROOT / 'src/routes/(app)/care/manage/+page.svelte').read_text(encoding='utf-8')
        self.assertIn('input:not([type=checkbox]),select,textarea{', manage_page)
        self.assertNotIn('<section class="editor" role="dialog"', manage_page)

        # Column alignment & proactive post-intake guidance guards
        self.assertIn('async function submitGuidance(', companion)
        self.assertIn('开始问诊引导', companion)
        self.assertIn('.workflow-inline {', companion)
        self.assertIn('max-width: 57rem;', companion)
        intake_card = (ROOT / 'src/lib/components/chat/CareIntakeCard.svelte').read_text(encoding='utf-8')
        self.assertIn('max-width: 57rem;', intake_card)
        self.assertIn("'profile.current_residence'", intake_card)
        self.assertIn('changedCount', intake_card)
        legacy_conv = (ROOT / 'src/lib/components/chat/CareLegacyConversation.svelte').read_text(encoding='utf-8')
        self.assertIn('max-width: 57rem;', legacy_conv)

    def test_has_legacy_archives_distinguishes_empty_v1_envelope(self):
        from open_webui.utils.care_context import has_legacy_archives

        self.assertFalse(has_legacy_archives(None))
        self.assertFalse(has_legacy_archives([]))
        empty_v1 = [
            {
                'policy_version': 'care-source-context-v1',
                'archives': [],
                'sources': [],
                'catalog': [],
                'coverage_summary': {'full_sources': 0},
            }
        ]
        self.assertFalse(has_legacy_archives(empty_v1))
        populated_v1 = [
            {
                'policy_version': 'care-source-context-v1',
                'archives': [{'id': 'arch-001', 'source_case_id': 'case-001'}],
                'sources': [],
                'catalog': [],
            }
        ]
        self.assertTrue(has_legacy_archives(populated_v1))
        self.assertTrue(has_legacy_archives([{'source_case_id': 'legacy-row-1', 'sections': {}}]))

    def test_tokenized_source_knowledge_search_and_review_button_and_tool_whitelist_guards(self):
        import gzip
        import sqlite3
        import sys
        from types import SimpleNamespace
        from open_webui.utils.care_prompts import is_delivered_plan_content

        # Short diagnostic follow-up questions must not be classified as delivered reviewable plans
        self.assertFalse(is_delivered_plan_content('起病约1个月，夜里醒来后一般能再睡着吗，大约需要多久？'))
        self.assertTrue(is_delivered_plan_content('## 一、中西医判断\n' + '临床证据分析与康养安排。' * 30))
        self.assertTrue(is_delivered_plan_content('**一、中西医判断**\n' + '临床分析。\n**二、康养方案（供参考，可执行）**\n' * 15))

        # Hospital resident chat must whitelist clinical/time/file tools and exclude generic mutating tools
        tools_src = (ROOT / 'backend/open_webui/utils/tools.py').read_text(encoding='utf-8')
        self.assertIn('care_allowed_builtins = {', tools_src)
        self.assertIn("'search_source_knowledge'", tools_src)

        # Verify multi-keyword TCM knowledge query ('不寐 失眠 辨证论治') hits and ranks entries properly
        with tempfile.TemporaryDirectory(prefix='care-knowledge-test-') as tmp:
            rh = Path(tmp) / 'retained_history'
            rh.mkdir(parents=True)
            kdb = rh / 'knowledge.sqlite'
            with sqlite3.connect(kdb) as db:
                db.execute(
                    'CREATE TABLE knowledge (id TEXT PRIMARY KEY, title TEXT, summary TEXT, '
                    'version_id TEXT, updated_at TEXT, sha256 TEXT, payload BLOB)'
                )
                sample_rows = [
                    ('k1', '针药结合治失眠--证型配穴解析--失眠分型', '针对心脾两虚、痰热扰心等失眠证型进行辨证与配穴解析', 'v1', '2026-12-01'),
                    ('k2', '归脾汤(十四五方剂学)', '益气补血，健脾养心。主治心脾气血两虚证，失眠多梦，心悸怔忡', 'v1', '2026-12-01'),
                    ('k3', '感冒辨证论治总纲', '风寒与风热感冒的辨证论治要点，与睡眠无关', 'v1', '2026-12-01'),
                    ('k4', '归脾汤(圣济总录)', '益气补血，健脾养心。主治心脾气血两虚证，失眠多梦，心悸怔忡，轻粉、朱砂丸剂总重', 'v1', '2026-12-01'),
                    ('k5', '失眠临床经验讲座第3讲', '视频元数据（暂不可播放），当前不可播放', 'v1', '2026-12-01'),
                ]
                for kid, title, summary, vid, uat in sample_rows:
                    gz = gzip.compress(summary.encode('utf-8'))
                    sha = hashlib.sha256(summary.encode('utf-8')).hexdigest()
                    db.execute(
                        'INSERT INTO knowledge VALUES (?,?,?,?,?,?,?)',
                        (kid, title, summary, vid, uat, sha, gz),
                    )
                db.commit()

            spec = importlib.util.spec_from_file_location(
                'care_source_knowledge_isolated',
                ROOT / 'backend/open_webui/utils/care_source_knowledge.py',
            )
            mod = importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules, {'open_webui.env': SimpleNamespace(DATA_DIR=Path(tmp))}):
                spec.loader.exec_module(mod)
                # Empty query excludes unplayable video metadata stubs (k5)
                catalog_all = mod.search('', page=1, size=20)
                self.assertEqual(catalog_all['total'], 4)
                self.assertNotIn('k5', [item['id'] for item in catalog_all['items']])

                res = mod.search('不寐 失眠 辨证论治', page=1, size=5)
                self.assertEqual(res['total'], 3)
                self.assertEqual(res['items'][0]['id'], 'k1')
                self.assertNotIn('k3', [item['id'] for item in res['items']])
                self.assertNotIn('k5', [item['id'] for item in res['items']])

                # Modern textbook (k2) outranks ancient encyclopedia entry (k4) with identical clinical keywords
                res_formula = mod.search('归脾汤 心脾两虚 失眠', page=1, size=5)
                self.assertEqual(res_formula['items'][0]['id'], 'k2')
                self.assertEqual(res_formula['items'][0]['source_tier'], 'modern_clinical')
                ancient_hit = next(item for item in res_formula['items'] if item['id'] == 'k4')
                self.assertEqual(ancient_hit['source_tier'], 'ancient_reference')
                self.assertIn('古籍文献记录', ancient_hit['source_notice'])

                ancient_read = mod.read('k4')
                self.assertEqual(ancient_read['source_tier'], 'ancient_reference')
                self.assertIn('不可直接作现代单日处方剂量', ancient_read['source_notice'])

    def test_complete_semantic_plan_autosave_and_stale_draft_refresh_ui_and_per_herb_check(self):
        import ast
        import asyncio
        import json
        from contextlib import asynccontextmanager
        from types import ModuleType, SimpleNamespace
        from unittest.mock import AsyncMock
        from uuid import uuid4
        from open_webui.utils.care_prompts import (
            is_complete_clinical_plan_draft,
            master_evidence,
        )
        from open_webui.utils import care_streaming as stream
        from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope

        # Locked v8 master prompt hash remains intact while hospital.py carries per-herb medication check
        self.assertEqual(
            master_evidence('conversation')['sha256'],
            'de0c4e0b9490e0c6ee344eae7c45be098237e9d3733b89118d3255c6a777afbb',
        )
        hospital_src = (ROOT / 'backend/open_webui/models/hospital.py').read_text(encoding='utf-8')
        self.assertIn('每味饮片逐一核对客户当前在用西药', hospital_src)

        short_q = '夜里醒后伴随口干口苦吗？方便拍一张自然光舌面照发在对话里参考吗？'
        full_plan = (
            '## 一、中西医判断\n'
            + '结合主诉入睡困难、舌淡苔薄白、纳差神疲，中医首先考虑心脾两虚证，西医考虑慢性失眠障碍。' * 5
            + '\n## 二、康养方案（供参考，可执行）\n'
            + '晚间22:30前熄灯安神，午后避免浓茶咖啡，睡前温水泡脚15分钟并配合神门穴轻柔按揉。' * 5
            + '\n## 三、治疗辅助（供医生审阅）\n'
            + '候选治法以益气健脾、养血安神为主，可由经治医生面诊核实后参考归脾汤方向化裁。' * 5
        )
        self.assertFalse(is_complete_clinical_plan_draft(short_q))
        self.assertTrue(is_complete_clinical_plan_draft(full_plan))

        # Verify finish_reply on a 'conversation' turn auto-saves full_plan as wellness CareDocument
        # while leaving short_q unsaved
        cc_path = ROOT / 'backend/open_webui/utils/customer_care.py'
        nodes = [
            n for n in ast.parse(cc_path.read_text(encoding='utf-8')).body
            if isinstance(n, ast.FunctionDef) and n.name in {'digest', 'material_fingerprint'}
        ]
        clinical = {'json': json, 'hashlib': hashlib}
        exec(compile(ast.Module(nodes, type_ignores=[]), str(cc_path), 'exec'), clinical)

        stored_docs = {}

        class FakeCareDocument:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        class FakeDB:
            async def get(self, model, key):
                return stored_docs.get(key)

            def add(self, obj):
                stored_docs[obj.id] = obj

            async def commit(self):
                pass

        @asynccontextmanager
        async def fake_get_async_db():
            yield FakeDB()

        def mod(name, **fields):
            m = ModuleType(name)
            m.__dict__.update(fields)
            return m

        frozen = {'reported_intake': {'concern': '失眠1月'}, 'recent_conversation': [], 'conversation_material_digest': 'd1'}
        current = {'reported_intake': {'concern': '失眠1月'}, 'recent_conversation': [], 'conversation_material_digest': 'd2'}
        resident = SimpleNamespace(id='res-1', chat_id='chat-1')
        user = SimpleNamespace(id='doc-1', name='测试医生')
        request = SimpleNamespace(state=SimpleNamespace(care_source_snapshot=frozen))
        persisted = AsyncMock()

        async def run_case():
            with patch.dict(sys.modules, {
                'open_webui.internal.db': mod('open_webui.internal.db', get_async_db=fake_get_async_db),
                'open_webui.models.customer_care': mod('open_webui.models.customer_care', CareDocument=FakeCareDocument),
                'open_webui.models.chat_messages': mod('open_webui.models.chat_messages', ChatMessages=SimpleNamespace(upsert_message=persisted)),
                'open_webui.utils.customer_care': mod('open_webui.utils.customer_care', source_snapshot=AsyncMock(return_value=current), **clinical),
                'open_webui.utils.care_workflow': mod('open_webui.utils.care_workflow', load=AsyncMock(return_value={'version': 'v1'})),
            }), patch('open_webui.utils.care_queue_scope.guard_execution', new=AsyncMock()), \
                execution_scope(CareQueueExecution('req-1', 'res-1', 'chat-1', 1)):
                q_msg = {'id': str(uuid4()), 'role': 'assistant', 'done': True, 'content': short_q, 'meta': {}}
                await stream.finish_reply(request, resident, user, q_msg, 'conversation')
                self.assertEqual(len(stored_docs), 0)

                plan_msg = {'id': str(uuid4()), 'role': 'assistant', 'done': True, 'content': full_plan, 'meta': {}}
                await stream.finish_reply(request, resident, user, plan_msg, 'conversation')
                expected_id = stream.document_id(plan_msg['id'], 'wellness', resident_id='res-1')
                self.assertIn(expected_id, stored_docs)
                self.assertEqual(stored_docs[expected_id].kind, 'wellness')
                self.assertEqual(stored_docs[expected_id].body, full_plan)
                saved_meta = persisted.await_args.args[3]['meta']
                self.assertEqual(saved_meta['care_stream']['task'], 'conversation')
                self.assertEqual(saved_meta['care_result'], {'document_id': expected_id, 'kind': 'wellness'})

        import sys
        asyncio.run(run_case())

        companion_src = (ROOT / 'src/lib/components/chat/CareCompanion.svelte').read_text(encoding='utf-8')
        self.assertIn('selectedDocument.is_current === false', companion_src)
        self.assertIn('基于最新资料更新方案', companion_src)
        self.assertIn('selectedRecord.is_current === false', companion_src)
        self.assertIn('基于最新对话重新整理记录', companion_src)


if __name__ == '__main__':
    unittest.main()



