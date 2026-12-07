"""Execute actual deployer code against tiny artifacts and blocked host actions.

Only deployment root/lock literals and external host services are replaced.
Invalid clinical configuration must not consume uploads or create a release.
"""
import ast
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_preflight_helpers', ROOT / 'deploy/care_release_runtime.py')
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class ReleasePreflightTests(unittest.TestCase):
    def test_invalid_pin_preserves_uploads_and_retry_reaches_next_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            front, backend = 'a' * 40, 'b' * 40
            (root / 'data').mkdir()
            (root / 'data/webui.db').touch()
            (root / 'env').write_text('CARE_CLINICAL_PROMPT_VERSION=care-master-20261205-v8\n')
            (root / 'release.json').write_text(json.dumps({'commit': front, 'backend_commit': front,
                                                         'master_prompt_version': 'care-master-20261205-v8'}))
            front_path, back_path = root / ('care-frontend-' + front[:7] + '.tar.gz'), root / ('care-backend-' + backend[:7] + '.tar')
            with tarfile.open(front_path, 'w:gz') as package:
                member = tarfile.TarInfo('tiny.txt'); member.size = 3
                package.addfile(member, io.BytesIO(b'abc'))
            with tarfile.open(back_path, 'w') as package:
                for name in ('customer_care_system.json', 'customer_care_system_baseline.json'):
                    package.add(ROOT / 'backend/open_webui/utils' / name, arcname='backend/open_webui/utils/' + name)
            sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
            before = sha(front_path), sha(back_path)
            healthy = Mock(return_value=False)
            blocked = Mock(side_effect=AssertionError('Host mutation must not run during failed preflight'))
            cloud = SimpleNamespace(run=blocked, healthy=healthy, clinical_prompt_version=helper.clinical_prompt_version,
                                    environment=lambda path: ({'CARE_PHONE_AUTH_ENABLED': '1', 'CARE_PHONE_AUTH_PROVIDER': 'aliyun'}
                                                              if path.name == 'native-phone.env' else helper.environment(path)))
            class LocalRoots(ast.NodeTransformer):
                def visit_Constant(self, node):
                    paths = {'/root/customer-care-preview': str(root),
                             '/run/lock/customer-care-preview-release.lock': str(root / 'release.lock')}
                    return ast.copy_location(ast.Constant(paths[node.value]), node) if isinstance(node.value, str) and node.value in paths else node
            argv = ['update_care.py', front, backend, *before, front, front, '', 'sha256:' + 'c' * 64]
            # No pilot file is requested: trim the optional-path placeholder by
            # replacing only the actual module's argv-derived pilot value.
            tree = ast.parse((ROOT / 'deploy/update_care.py').read_text(encoding='utf-8'))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'pilot_path' for t in node.targets):
                    node.value = ast.Constant(None)
            code = compile(ast.fix_missing_locations(LocalRoots().visit(tree)), str(ROOT / 'deploy/update_care.py'), 'exec')
            fake_modules = {'care_release_runtime': cloud,
                            'care_tokenizer_cache': SimpleNamespace(ensure_cache=lambda path: None),
                            'fcntl': SimpleNamespace(LOCK_EX=2, flock=lambda *args: None)}
            with patch.dict(sys.modules, fake_modules), patch.object(sys, 'argv', argv + ['missing-policy']):
                with self.assertRaisesRegex(ValueError, 'supported CARE_CLINICAL_PROMPT_VERSION'):
                    exec(code, {'__file__': str(ROOT / 'deploy/update_care.py')})
            healthy.assert_not_called(); blocked.assert_not_called()
            self.assertFalse((root / 'releases').exists())
            self.assertEqual((sha(front_path), sha(back_path)), before)
            with patch.dict(sys.modules, fake_modules), patch.object(sys, 'argv', argv + ['care-master-20261205-v8']):
                with self.assertRaisesRegex(AssertionError, 'Existing care instance is not healthy'):
                    exec(code, {'__file__': str(ROOT / 'deploy/update_care.py')})
            healthy.assert_called_once()
            self.assertFalse((root / 'releases').exists())
            self.assertEqual((sha(front_path), sha(back_path)), before)

    def test_actual_overlay_block_cannot_override_selected_pin(self):
        tree = ast.parse((ROOT / 'deploy/update_care.py').read_text(encoding='utf-8'))
        attempt = next(node for node in ast.walk(tree) if isinstance(node, ast.Try)
                       and any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'env' for t in n.targets) for n in node.body))
        start = next(i for i, node in enumerate(attempt.body) if isinstance(node, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == 'env' for t in node.targets))
        stop = next(i for i, node in enumerate(attempt.body[start:], start) if isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == 'cloud.private_file')
        values = {'cloud': SimpleNamespace(environment=lambda path: {'CARE_CLINICAL_PROMPT_VERSION': 'old'}),
                  'env_path': Path('unused'), 'backend': 'b' * 40, 'pilot': {'CARE_CLINICAL_PROMPT_VERSION': 'wrong'},
                  'native_phone': {'CARE_CLINICAL_PROMPT_VERSION': 'care-master-20261204-v3'},
                  'info': {'NetworkSettings': {'Networks': {}}}, 'runtime_image': 'synthetic',
                  'prompt_version': 'care-master-20261205-v8'}
        exec(compile(ast.Module(body=attempt.body[start:stop], type_ignores=[]), '<actual release overlays>', 'exec'), values)
        self.assertEqual(values['env']['CARE_CLINICAL_PROMPT_VERSION'], values['prompt_version'])


if __name__ == '__main__':
    unittest.main()
