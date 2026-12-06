"""Exercise the actual isolated worker with a synthetic SDK transport.

Run with /opt/care-sms/bin/python, including during image build. This checks
script-directory shadowing as well as real SDK imports, client construction,
send/check request serialization and response parsing. No real SMS is sent.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


PROBE = r'''
import sys, runpy
worker_directory = sys.argv[1]
# Reproduce normal script invocation, including the real sibling calendar.py.
# The worker must be safe both with and without the launcher's -I flag.
sys.path.insert(0, worker_directory)
worker = runpy.run_path(worker_directory + '/care_sms_worker.py', run_name='runtime_probe')
provider_class = worker['AliyunPhoneVerificationProvider']
client = provider_class()._client()
import calendar, io, json, asyncio
assert calendar.__file__ != worker_directory + '/calendar.py'
assert callable(calendar.monthrange)
from unittest.mock import AsyncMock
operation, expected = sys.argv[2:4]
body = {'Code': 'OK', 'Success': True}
if operation == 'check': body['Model'] = {'VerifyResult': expected}
client.call_api_async = AsyncMock(return_value={'headers': {}, 'statusCode': 200, 'body': body})
provider_class._client = lambda self: client
value = {'operation': operation, 'mobile': '13900000000', 'code': '246810'}
sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(value).encode()))
asyncio.run(worker['main']())
params, request, _ = client.call_api_async.call_args.args
assert params.action == ('SendSmsVerifyCode' if operation == 'send' else 'CheckSmsVerifyCode')
assert request.query['PhoneNumber'] == value['mobile']
assert request.query['CountryCode'] == '86'
if operation == 'send': assert str(request.query['ReturnVerifyCode']).lower() == 'false'
'''


class SmsRuntimeTest(unittest.TestCase):
    def probe(self, operation, expected='PASS'):
        directory = os.environ.get('CARE_SMS_SMOKE_DIR', '/opt/care-sms-smoke')
        self.assertTrue((Path(directory) / 'calendar.py').is_file())
        environment = {'PATH': os.environ.get('PATH', ''), 'LANG': 'C.UTF-8',
            'ALIYUN_SMS_ACCESS_KEY_ID': 'synthetic-runtime-key',
            'ALIYUN_SMS_ACCESS_KEY_SECRET': 'synthetic-runtime-secret',
            'ALIYUN_SMS_SIGN_NAME': 'synthetic', 'ALIYUN_SMS_TEMPLATE_CODE': 'synthetic'}
        process = subprocess.run([sys.executable, '-I', '-c', PROBE, directory,
            operation, expected], env=environment, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_actual_worker_send_with_sibling_calendar(self):
        self.assertEqual(self.probe('send'), {'ok': True, 'accepted': True})

    def test_actual_worker_check_preserves_pass_and_fail(self):
        for expected, accepted in [('PASS', True), ('FAIL', False)]:
            self.assertEqual(self.probe('check', expected), {'ok': True, 'accepted': accepted})


if __name__ == '__main__':
    unittest.main()
