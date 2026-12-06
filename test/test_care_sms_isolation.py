"""Exercise the real SMS launcher and worker protocol with no SDK or network calls."""
import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch


UTILITY_ROOT = Path(__file__).resolve().parents[1] / 'backend/open_webui/utils'
SPEC = importlib.util.spec_from_file_location('care_sms_isolation_provider', UTILITY_ROOT / 'care_phone_provider.py')
provider = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = provider
SPEC.loader.exec_module(provider)


class SmsLauncherTest(unittest.IsolatedAsyncioTestCase):
    def process(self, output=b'{"ok":true,"accepted":true}', returncode=0):
        process = Mock(returncode=returncode)
        process.communicate = AsyncMock(return_value=(output, b''))
        process.wait = AsyncMock()
        return process

    async def test_send_uses_isolated_fixed_worker_and_private_stdin(self):
        process = self.process()
        environment = {'PATH': 'synthetic-path', 'LANG': 'C.UTF-8',
            'ALIYUN_SMS_ACCESS_KEY_SECRET': 'synthetic-only', 'PYTHONPATH': 'hostile-import-path',
            'APP_DATABASE_URL': 'must-not-cross-process', 'CARE_SMS_PYTHON': '/opt/care-sms/bin/python'}
        with patch.dict(os.environ, environment, clear=True), patch.object(
                provider.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)) as launch:
            await provider.IsolatedAliyunProvider().send_code('+86 139-0000-0000')
        args, options = launch.call_args
        self.assertEqual(args, ('/opt/care-sms/bin/python', '-I', str(UTILITY_ROOT / 'care_sms_worker.py')))
        self.assertEqual(options['env'], {key: environment[key] for key in (
            'PATH', 'LANG', 'ALIYUN_SMS_ACCESS_KEY_SECRET')})
        self.assertEqual(options['stderr'], asyncio.subprocess.DEVNULL)
        self.assertEqual(json.loads(process.communicate.call_args.args[0]),
            {'operation': 'send', 'mobile': '13900000000', 'code': ''})
        process.kill.assert_not_called()

    async def test_check_preserves_failure_and_requires_boolean_acceptance(self):
        for accepted in (False, True, 'true', 1, None):
            with self.subTest(accepted=accepted):
                process = self.process(json.dumps({'ok': True, 'accepted': accepted}).encode())
                with patch.object(provider.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
                    result = await provider.IsolatedAliyunProvider().check_code('13900000000', '246810')
                self.assertIs(result, accepted is True)
                self.assertEqual(json.loads(process.communicate.call_args.args[0])['code'], '246810')

    async def test_invalid_runtime_is_rejected_before_launch(self):
        with patch.dict(os.environ, {'CARE_SMS_PYTHON': 'unexpected-python'}), patch.object(
                provider.asyncio, 'create_subprocess_exec', AsyncMock()) as launch:
            with self.assertRaisesRegex(provider.PhoneVerificationError, 'Invalid SMS runtime'):
                await provider.IsolatedAliyunProvider().send_code('13900000000')
        launch.assert_not_called()

    async def test_missing_runtime_reports_generic_error(self):
        with patch.object(provider.asyncio, 'create_subprocess_exec', AsyncMock(side_effect=OSError('synthetic secret'))):
            with self.assertRaisesRegex(provider.PhoneVerificationError, '^SMS runtime unavailable$'):
                await provider.IsolatedAliyunProvider().send_code('13900000000')

    async def test_timeout_or_cancellation_reaps_worker(self):
        for failure in (TimeoutError(), asyncio.CancelledError()):
            with self.subTest(failure=type(failure).__name__):
                process = self.process(returncode=None)
                process.communicate.side_effect = failure
                with patch.object(provider.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
                    expected = asyncio.CancelledError if isinstance(failure, asyncio.CancelledError) else provider.PhoneVerificationError
                    with self.assertRaises(expected):
                        await provider.IsolatedAliyunProvider().send_code('13900000000')
                process.kill.assert_called_once()
                process.wait.assert_awaited_once()

    async def test_malformed_oversized_or_rejected_worker_fails_closed_without_secret_logs(self):
        cases = [(b'not-json', 0), (b'x' * 1025, 0),
            (b'{"ok":true,"accepted":true}', 1),
            (json.dumps({'ok': False, 'error_type': 'PhoneVerificationError',
                'provider_code': 'mobile=13900000000', 'request_id': 'secret-246810'}).encode(), 0)]
        for output, returncode in cases:
            with self.subTest(output=output[:24], returncode=returncode):
                process = self.process(output, returncode)
                with patch.object(provider.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
                    with self.assertRaises(provider.PhoneVerificationError), self.assertLogs(provider.__name__, 'WARNING') as logs:
                        await provider.IsolatedAliyunProvider().check_code('13900000000', '246810')
                self.assertNotIn('13900000000', str(logs.output))
                self.assertNotIn('246810', str(logs.output))


class SmsWorkerProtocolTest(unittest.TestCase):
    def setUp(self):
        # Loading the actual worker executes the fixed sibling import. Preserve
        # the test runner's paths/modules because worker startup removes paths.
        with patch.object(sys, 'path', [str(UTILITY_ROOT), str(UTILITY_ROOT) + os.sep] + list(sys.path)), patch.dict(sys.modules):
            self.worker = runpy.run_path(str(UTILITY_ROOT / 'care_sms_worker.py'), run_name='isolation_test')
            self.worker_import_paths = list(sys.path)

    def run_worker(self, value, *, accepted=True, failure=None):
        worker_main = self.worker['main']
        service = Mock(send_code=AsyncMock(side_effect=failure),
            check_code=AsyncMock(return_value=accepted, side_effect=failure))
        encoded = value if isinstance(value, bytes) else json.dumps(value).encode()
        stdin = io.TextIOWrapper(io.BytesIO(encoded))
        with patch.dict(worker_main.__globals__, {'AliyunPhoneVerificationProvider': Mock(return_value=service)}), patch.object(
                sys, 'stdin', stdin), patch('sys.stdout', new_callable=io.StringIO) as stdout:
            try:
                asyncio.run(worker_main())
                exitcode = 0
            except SystemExit as error:
                exitcode = error.code
        return json.loads(stdout.getvalue()), exitcode, service

    def test_worker_loads_the_fixed_sibling_provider(self):
        self.assertEqual(Path(self.worker['provider_module'].__file__).resolve(), UTILITY_ROOT / 'care_phone_provider.py')
        self.assertTrue(all(Path(entry or os.getcwd()).resolve() != UTILITY_ROOT for entry in self.worker_import_paths))

    def test_send_and_check_protocol_preserve_boolean_result(self):
        for operation, accepted in [('send', True), ('check', True), ('check', False)]:
            with self.subTest(operation=operation, accepted=accepted):
                result, exitcode, service = self.run_worker(
                    {'operation': operation, 'mobile': '13900000000', 'code': '246810'}, accepted=accepted)
                self.assertEqual((result, exitcode), ({'ok': True, 'accepted': accepted}, 0))
                if operation == 'send': service.send_code.assert_awaited_once_with('13900000000')
                else: service.check_code.assert_awaited_once_with('13900000000', '246810')

    def test_bad_json_unknown_operation_or_missing_fields_return_safe_error(self):
        for value in (b'{', {'operation': 'unexpected'}, {'operation': 'send'},
                {'operation': 'check', 'mobile': '13900000000'}):
            with self.subTest(value=value):
                result, exitcode, service = self.run_worker(value)
                self.assertEqual(exitcode, 1)
                self.assertIs(result['ok'], False)
                self.assertEqual(set(result), {'ok', 'error_type', 'provider_code', 'request_id'})
                service.send_code.assert_not_awaited()
                service.check_code.assert_not_awaited()

    def test_provider_failure_retains_only_allowlisted_metadata(self):
        error = self.worker['provider_module'].PhoneVerificationError('secret-246810',
            provider_code='InvalidAccessKeyId.NotFound', request_id='12345678-1234-1234-1234-123456789abc')
        result, exitcode, _ = self.run_worker({'operation': 'send', 'mobile': '13900000000'}, failure=error)
        self.assertEqual(exitcode, 1)
        self.assertEqual(result, {'ok': False, 'error_type': 'PhoneVerificationError',
            'provider_code': 'InvalidAccessKeyId.NotFound', 'request_id': '12345678-1234-1234-1234-123456789abc'})
        self.assertNotIn('246810', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
