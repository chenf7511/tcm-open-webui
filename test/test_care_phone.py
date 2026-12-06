"""SMS policy/format/rate-boundary checks without cloud calls or real phone numbers."""
import hashlib
import unittest
from unittest.mock import patch
from open_webui.utils import care_phone_auth as auth
from open_webui.utils.care_phone_provider import PhoneAuthGuard,PhoneAuthRateLimitError
from open_webui.utils.care_phone_provider import sms_metadata,exception_metadata,PhoneVerificationError


class PhonePolicyTest(unittest.TestCase):
    def test_sms_diagnostics_never_return_phone_codes_messages_or_credential_text(self):
        result=sms_metadata('PhoneVerificationError','mobile=13900000101','13900000101')
        self.assertEqual(result,{'error_type':'PhoneVerificationError','provider_code':'','request_id':''})
        result=exception_metadata(PhoneVerificationError('secret-code-246810 credential-text',provider_code='InvalidAccessKeyId.NotFound',request_id='12345678-1234-1234-1234-123456789abc'))
        self.assertEqual(result['provider_code'],'InvalidAccessKeyId.NotFound')
        self.assertNotIn('246810',str(result));self.assertNotIn('credential-text',str(result))
    def test_existing_verified_hash_is_preserved_after_normalizing(self):
        expected=hashlib.sha256(b'tcm-phone-login:13900000001').hexdigest()
        for phone in ['13900000001','+86 139-0000-0001','008613900000001']:
            self.assertEqual(auth.mobile_hash(phone),expected)
        with self.assertRaises(ValueError):auth.mobile_hash('example')

    def test_mock_cannot_be_selected_on_production_even_with_casing_or_spaces(self):
        for provider in ['mock','MOCK',' mock ']:
            with patch.dict('os.environ',{'CARE_PHONE_AUTH_ENABLED':'1','CARE_PHONE_AUTH_PROVIDER':provider,
                 'CARE_PHONE_AUTH_TEST_ONLY':'1','APP_BUILD_HASH':'production-commit'}):
                with self.assertRaises(auth.PhoneVerificationError):auth.provider()

    def test_mock_needs_both_isolated_build_and_explicit_test_flag(self):
        for build in ('care-decouple-qa-20261205','care-iteration-qa-20261206'):
            with patch.dict('os.environ',{'CARE_PHONE_AUTH_ENABLED':'1','CARE_PHONE_AUTH_PROVIDER':'mock',
                 'APP_BUILD_HASH':build,'CARE_PHONE_AUTH_TEST_ONLY':'1'}):
                self.assertEqual(type(auth.provider()).__name__,'MockPhoneVerificationProvider')
        with patch.dict('os.environ',{'CARE_PHONE_AUTH_ENABLED':'1','CARE_PHONE_AUTH_PROVIDER':'mock',
             'APP_BUILD_HASH':'care-decouple-qa-20261205','CARE_PHONE_AUTH_TEST_ONLY':'0'}):
            with self.assertRaises(auth.PhoneVerificationError):auth.provider()

    def test_send_interval_and_ip_hour_window(self):
        guard=PhoneAuthGuard(send_interval_seconds=60,ip_hour_limit=2)
        guard.reserve_send('13900000001','127.0.0.1',now=100)
        with self.assertRaises(PhoneAuthRateLimitError):guard.reserve_send('13900000001','127.0.0.1',now=110)
        guard.reserve_send('13900000002','127.0.0.1',now=120)
        with self.assertRaises(PhoneAuthRateLimitError):guard.reserve_send('13900000003','127.0.0.1',now=130)
        guard.reserve_send('13900000003','127.0.0.1',now=3800)

    def test_provider_send_failure_can_release_send_reservation(self):
        guard=PhoneAuthGuard();guard.reserve_send('13900000001','127.0.0.1',now=100)
        guard.cancel_send('13900000001');guard.reserve_send('13900000001','127.0.0.1',now=101)

    def test_failed_verify_is_bounded_and_success_resets(self):
        guard=PhoneAuthGuard()
        for _ in range(5):guard.record_verify_failure('13900000001',now=100)
        with self.assertRaises(PhoneAuthRateLimitError):guard.ensure_verify_allowed('13900000001',now=101)
        guard.ensure_verify_allowed('13900000002',now=101)
        guard.record_verify_success('13900000001');guard.ensure_verify_allowed('13900000001',now=101)


if __name__=='__main__':unittest.main()
