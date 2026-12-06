"""Fixture refusal paths must run before credentials, HTTP or database access."""
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch


class BrowserFixtureGuardTest(unittest.TestCase):
    def test_wrong_build_provider_flag_or_existing_fixture_never_calls_http_or_db(self):
        source = Path(__file__).resolve().parents[1] / 'evaluation/iteration_validation/browser_fixture.py'
        spec = importlib.util.spec_from_file_location('care_browser_fixture_guards', source)
        module = importlib.util.module_from_spec(spec)
        # The boundary test does not need an installed HTTP transport.
        with patch.dict(sys.modules, {'httpx': SimpleNamespace(Client=Mock())}):
            spec.loader.exec_module(module)
        valid = {'APP_BUILD_HASH': 'care-iteration-qa-20261206-component-test',
            'CARE_PHONE_AUTH_TEST_ONLY': '1', 'CARE_PHONE_AUTH_PROVIDER': 'mock'}
        cases = [dict(valid, APP_BUILD_HASH='production'), dict(valid, CARE_PHONE_AUTH_TEST_ONLY='0'),
            dict(valid, CARE_PHONE_AUTH_PROVIDER='aliyun'), valid]
        for environment in cases:
            with self.subTest(environment=environment):
                root = MagicMock()
                (root / 'browser-collaboration-fixture.json').exists.return_value = True
                with patch.dict(os.environ, environment, clear=True), patch.object(module, 'Path', return_value=root), patch.object(
                        module.sqlite3, 'connect') as database, patch.object(module.httpx, 'Client') as http:
                    with self.assertRaises(AssertionError): module.main()
                    database.assert_not_called()
                    http.assert_not_called()
                    root.read_text.assert_not_called()
                    root.write_text.assert_not_called()


if __name__ == '__main__': unittest.main()
