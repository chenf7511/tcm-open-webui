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
                res = mod.search('不寐 失眠 辨证论治', page=1, size=5)
                self.assertEqual(res['total'], 2)
                self.assertEqual(res['items'][0]['id'], 'k1')
                self.assertNotIn('k3', [item['id'] for item in res['items']])

                res_formula = mod.search('归脾汤 心脾两虚 失眠', page=1, size=5)
                self.assertGreaterEqual(res_formula['total'], 2)
                self.assertEqual(res_formula['items'][0]['id'], 'k2')


if __name__ == '__main__':
    unittest.main()


