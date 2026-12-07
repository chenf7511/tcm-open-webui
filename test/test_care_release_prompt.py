"""Release pins must survive budget changes and reject missing artifact policies."""
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('care_release_prompt_under_test', ROOT / 'deploy/care_release_runtime.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
CURRENT = 'care-master-20261205-v8'
LEGACY = 'care-master-20261204-v3'


class ReleasePromptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.artifact = Path(temporary.name) / 'backend.tar'
        with tarfile.open(self.artifact, 'w') as archive:
            for name in ('customer_care_system.json', 'customer_care_system_baseline.json'):
                archive.add(ROOT / 'backend/open_webui/utils' / name,
                            arcname='backend/open_webui/utils/' + name)

    def test_existing_release_policy_is_inherited_without_new_bundle_default(self):
        for version in (CURRENT, LEGACY):
            for budget in ('', 'v1'):
                values = {'CARE_CONTEXT_BUDGET_POLICY': budget, 'CARE_CONTEXT_HOSPITAL_IDS': 'other'}
                self.assertEqual(release.clinical_prompt_version(self.artifact, values, {'master_prompt_version': version}), version)

    def test_explicit_supported_change_is_recorded_and_old_inputs_are_untouched(self):
        values = {'CARE_CLINICAL_PROMPT_VERSION': LEGACY}
        previous = {'master_prompt_version': LEGACY}
        self.assertEqual(release.clinical_prompt_version(self.artifact, values, previous, CURRENT), CURRENT)
        self.assertEqual(values['CARE_CLINICAL_PROMPT_VERSION'], LEGACY)
        self.assertEqual(previous['master_prompt_version'], LEGACY)

    def test_environment_pin_is_respected(self):
        self.assertEqual(release.clinical_prompt_version(self.artifact, {'CARE_CLINICAL_PROMPT_VERSION': LEGACY},
                                                       {'master_prompt_version': CURRENT}), LEGACY)

    def test_unknown_missing_and_removed_versions_fail_before_activation(self):
        for version in ('unavailable', 'care-master-20261204-v2', ''):
            with self.subTest(version=version), self.assertRaises(ValueError):
                release.clinical_prompt_version(self.artifact, {}, {'master_prompt_version': version})

    def test_missing_artifact_policy_is_not_silently_substituted(self):
        with tarfile.open(self.artifact, 'w'):
            pass
        with self.assertRaises(KeyError):
            release.clinical_prompt_version(self.artifact, {}, {}, CURRENT)

    def test_nonordinary_and_oversized_policy_members_are_rejected(self):
        for kind, size in ((tarfile.SYMTYPE, 0), (tarfile.REGTYPE, 1024 * 1024 + 1)):
            with self.subTest(kind=kind), tarfile.open(self.artifact, 'w') as package:
                member = tarfile.TarInfo('backend/open_webui/utils/customer_care_system.json')
                member.type, member.size = kind, size
                member.linkname = '/not-a-policy' if kind == tarfile.SYMTYPE else ''
                package.addfile(member, io.BytesIO(b' ' * size) if size else None)
            with self.assertRaisesRegex(ValueError, 'Invalid bundled clinical policy'):
                release.clinical_prompt_version(self.artifact, {}, {}, CURRENT)


if __name__ == '__main__':
    unittest.main()
