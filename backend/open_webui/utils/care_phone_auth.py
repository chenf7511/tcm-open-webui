"""Phone-format compatibility and independently configured SMS provider."""
import hashlib
import os
from open_webui.utils.care_phone_provider import (
    normalize_mainland_mobile,mask_mobile,PhoneAuthGuard,PhoneAuthRateLimitError,
    PhoneVerificationError,create_phone_verification_provider,phone_login_enabled)

guard=PhoneAuthGuard()


def mobile_hash(mobile):
    # Preserve the original verified identities; no name/phone-based account merging.
    return hashlib.sha256(('tcm-phone-login:'+normalize_mainland_mobile(mobile)).encode()).hexdigest()


def proof_hash(value):return hashlib.sha256(value.encode()).hexdigest()


def provider():
    if os.getenv('CARE_PHONE_AUTH_PROVIDER','').strip().lower()=='mock' and not (
        os.getenv('CARE_PHONE_AUTH_TEST_ONLY')=='1' and
        os.getenv('APP_BUILD_HASH','').startswith(('care-decouple-qa-','care-iteration-qa-'))):
        raise PhoneVerificationError('Mock SMS is restricted to isolated synthetic QA')
    return create_phone_verification_provider()
