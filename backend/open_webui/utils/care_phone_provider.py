"""Ported from the deployed Qiyuan SMS implementation (eaf65ee, app/phone_auth.py).
Own configuration and runtime; no imports or calls to the retired application.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import asyncio
import logging
from pathlib import Path
from dataclasses import dataclass
from uuid import uuid4


MAINLAND_MOBILE_RE = re.compile(r"1[3-9]\d{9}")


class PhoneVerificationError(RuntimeError):
    """The SMS provider could not complete the requested operation."""
    def __init__(self,message='',*,provider_code='',request_id=''):
        super().__init__(message);self.provider_code=provider_code;self.request_id=request_id


def sms_metadata(error_type='',provider_code='',request_id=''):
    def allow(value,pattern):return str(value) if re.fullmatch(pattern,str(value or '')) else ''
    return {'error_type':allow(error_type,r'[A-Za-z][A-Za-z0-9_]{0,79}'),
        'provider_code':allow(provider_code,r'[A-Za-z][A-Za-z0-9_.-]{0,79}'),
        'request_id':allow(request_id,r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')}


def exception_metadata(error):
    cause=error.__cause__;data=getattr(cause,'data',{})
    return sms_metadata(type(error).__name__,getattr(error,'provider_code','') or getattr(cause,'code',''),
        getattr(error,'request_id','') or (data.get('RequestId','') if isinstance(data,dict) else ''))


class PhoneAuthRateLimitError(RuntimeError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Phone authentication rate limit exceeded")
        self.retry_after_seconds = max(1, retry_after_seconds)


def normalize_mainland_mobile(value: str) -> str:
    mobile = re.sub(r"[\s-]+", "", str(value or ""))
    if mobile.startswith("+86"):
        mobile = mobile[3:]
    elif mobile.startswith("0086"):
        mobile = mobile[4:]
    if not MAINLAND_MOBILE_RE.fullmatch(mobile):
        raise ValueError("Invalid mainland mobile number")
    return mobile


def mask_mobile(mobile: str) -> str:
    normalized = normalize_mainland_mobile(mobile)
    return f"{normalized[:3]}****{normalized[-4:]}"


def phone_login_enabled() -> bool:
    enabled = os.getenv("CARE_PHONE_AUTH_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    provider = os.getenv("CARE_PHONE_AUTH_PROVIDER", "disabled").strip().lower()
    return enabled and provider in {"aliyun", "mock"}


def phone_login_simulated() -> bool:
    return phone_login_enabled() and os.getenv("CARE_PHONE_AUTH_PROVIDER", "").strip().lower() == "mock"


class PhoneVerificationProvider:
    async def send_code(self, mobile: str) -> None:
        raise NotImplementedError

    async def check_code(self, mobile: str, code: str) -> bool:
        raise NotImplementedError


class DisabledPhoneVerificationProvider(PhoneVerificationProvider):
    async def send_code(self, mobile: str) -> None:
        raise PhoneVerificationError("Phone authentication is disabled")

    async def check_code(self, mobile: str, code: str) -> bool:
        raise PhoneVerificationError("Phone authentication is disabled")


class MockPhoneVerificationProvider(PhoneVerificationProvider):
    """Deterministic test provider; only available through an explicit setting."""

    async def send_code(self, mobile: str) -> None:
        normalize_mainland_mobile(mobile)

    async def check_code(self, mobile: str, code: str) -> bool:
        normalize_mainland_mobile(mobile)
        expected = os.getenv("CARE_PHONE_AUTH_TEST_CODE", "246810").strip()
        return bool(expected) and code == expected


class AliyunPhoneVerificationProvider(PhoneVerificationProvider):
    """Alibaba Cloud SMS Authentication client with an isolated cloud identity."""

    @staticmethod
    def _credential_options() -> dict[str, str]:
        access_key_id = os.getenv("ALIYUN_SMS_ACCESS_KEY_ID", "").strip()
        access_key_secret = os.getenv("ALIYUN_SMS_ACCESS_KEY_SECRET", "").strip()
        if access_key_id or access_key_secret:
            if not access_key_id or not access_key_secret:
                raise PhoneVerificationError("Alibaba Cloud SMS AccessKey configuration is incomplete")
            return {
                "type": "access_key",
                "access_key_id": access_key_id,
                "access_key_secret": access_key_secret,
            }

        role_name = os.getenv("ALIYUN_SMS_RAM_ROLE_NAME", "").strip()
        credential_options = {"type": "ecs_ram_role"}
        if role_name:
            credential_options["role_name"] = role_name
        return credential_options

    def _client(self):
        try:
            from alibabacloud_credentials.client import Client as CredentialsClient
            from alibabacloud_credentials.models import Config as CredentialsConfig
            from alibabacloud_dypnsapi20170525.client import Client as DypnsClient
            from alibabacloud_tea_openapi import models as open_api_models
        except ImportError as exc:
            raise PhoneVerificationError("Alibaba Cloud SMS SDK dependencies are unavailable") from exc

        credential = CredentialsClient(CredentialsConfig(**self._credential_options()))
        config = open_api_models.Config(
            credential=credential,
            region_id=os.getenv("ALIYUN_SMS_REGION_ID", "cn-beijing").strip() or "cn-beijing",
        )
        config.endpoint = os.getenv("ALIYUN_SMS_ENDPOINT", "dypnsapi.aliyuncs.com").strip()
        return DypnsClient(config)

    @staticmethod
    def _scheme_name() -> str | None:
        return os.getenv("ALIYUN_SMS_SCHEME_NAME", "").strip() or None

    async def send_code(self, mobile: str) -> None:
        try:
            from alibabacloud_dypnsapi20170525 import models as dypns_models
        except ImportError as exc:
            raise PhoneVerificationError("Alibaba Cloud SMS SDK dependencies are unavailable") from exc

        sign_name = os.getenv("ALIYUN_SMS_SIGN_NAME", "").strip()
        template_code = os.getenv("ALIYUN_SMS_TEMPLATE_CODE", "").strip()
        if not sign_name or not template_code:
            raise PhoneVerificationError("Alibaba Cloud SMS sign or template is not configured")
        request = dypns_models.SendSmsVerifyCodeRequest(
            phone_number=normalize_mainland_mobile(mobile),
            country_code="86",
            scheme_name=self._scheme_name(),
            sign_name=sign_name,
            template_code=template_code,
            template_param=json.dumps({"code": "##code##", "min": "5"}, ensure_ascii=False),
            code_length=6,
            code_type=1,
            valid_time=300,
            interval=60,
            duplicate_policy=1,
            return_verify_code=False,
            out_id=uuid4().hex,
        )
        try:
            response = await self._client().send_sms_verify_code_async(request)
        except Exception as exc:
            raise PhoneVerificationError("Alibaba Cloud SMS send request failed") from exc
        body = response.body
        if not body or body.success is not True or str(body.code or "").upper() != "OK":
            raise PhoneVerificationError('Alibaba Cloud SMS send rejected',provider_code=getattr(body,'code',''),request_id=getattr(body,'request_id',''))

    async def check_code(self, mobile: str, code: str) -> bool:
        try:
            from alibabacloud_dypnsapi20170525 import models as dypns_models
        except ImportError as exc:
            raise PhoneVerificationError("Alibaba Cloud SMS SDK dependencies are unavailable") from exc

        request = dypns_models.CheckSmsVerifyCodeRequest(
            phone_number=normalize_mainland_mobile(mobile),
            country_code="86",
            scheme_name=self._scheme_name(),
            verify_code=code,
        )
        try:
            response = await self._client().check_sms_verify_code_async(request)
        except Exception as exc:
            raise PhoneVerificationError("Alibaba Cloud SMS check request failed") from exc
        body = response.body
        if not body or body.success is not True or str(body.code or "").upper() != "OK":
            raise PhoneVerificationError('Alibaba Cloud SMS check rejected',provider_code=getattr(body,'code',''),request_id=getattr(body,'request_id',''))
        return bool(body.model and str(body.model.verify_result or "").upper() == "PASS")


class IsolatedAliyunProvider(PhoneVerificationProvider):
    """SDK runs in this image's own venv. No phone/code/secrets in argv or logs."""
    async def _request(self, operation, mobile, code=''):
        executable = os.getenv('CARE_SMS_PYTHON', '/opt/care-sms/bin/python')
        if executable != '/opt/care-sms/bin/python':
            raise PhoneVerificationError('Invalid SMS runtime')
        worker = str(Path(__file__).with_name('care_sms_worker.py'))
        started=time.monotonic();log=logging.getLogger(__name__)
        environment={key:value for key,value in os.environ.items() if key.startswith('ALIYUN_SMS_') or key in ('PATH','LANG','SSL_CERT_FILE','SSL_CERT_DIR')}
        try:
            process = await asyncio.create_subprocess_exec(executable, '-I', worker, env=environment,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            raise PhoneVerificationError('SMS runtime unavailable') from None
        try:
            output, _ = await asyncio.wait_for(process.communicate(json.dumps({
                'operation': operation, 'mobile': normalize_mainland_mobile(mobile), 'code': code}).encode()), 16)
            if len(output) > 1024:
                raise PhoneVerificationError('SMS worker failed')
            result = json.loads(output)
            if process.returncode or result.get('ok') is not True:
                details=sms_metadata(result.get('error_type',''),result.get('provider_code',''),result.get('request_id',''))
                log.warning('Care SMS operation=%s outcome=failed duration_ms=%s details=%s',operation,int((time.monotonic()-started)*1000),details)
                raise PhoneVerificationError('SMS provider unavailable')
            log.info('Care SMS operation=%s outcome=completed accepted=%s duration_ms=%s',operation,result.get('accepted') is True,int((time.monotonic()-started)*1000))
            return result.get('accepted') is True
        except (TimeoutError, ValueError, OSError) as error:
            log.warning('Care SMS operation=%s outcome=failed duration_ms=%s error_type=%s',operation,int((time.monotonic()-started)*1000),type(error).__name__)
            raise PhoneVerificationError('SMS worker unavailable') from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def send_code(self, mobile):
        await self._request('send', mobile)

    async def check_code(self, mobile, code):
        return await self._request('check', mobile, code)


def create_phone_verification_provider() -> PhoneVerificationProvider:
    if not phone_login_enabled():
        return DisabledPhoneVerificationProvider()
    provider = os.getenv("CARE_PHONE_AUTH_PROVIDER", "disabled").strip().lower()
    if provider == "mock":
        return MockPhoneVerificationProvider()
    if provider == "aliyun":
        return IsolatedAliyunProvider()
    return DisabledPhoneVerificationProvider()


@dataclass
class _AttemptWindow:
    started_at: float
    count: int


class PhoneAuthGuard:
    """Process-local first-line throttling in addition to provider-side limits."""

    def __init__(
        self,
        *,
        send_interval_seconds: int = 60,
        ip_hour_limit: int = 20,
        verify_window_seconds: int = 600,
        verify_failure_limit: int = 5,
    ) -> None:
        self.send_interval_seconds = max(1, send_interval_seconds)
        self.ip_hour_limit = max(1, ip_hour_limit)
        self.verify_window_seconds = max(1, verify_window_seconds)
        self.verify_failure_limit = max(1, verify_failure_limit)
        self._last_send: dict[str, float] = {}
        self._ip_sends: dict[str, _AttemptWindow] = {}
        self._verify_failures: dict[str, _AttemptWindow] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def reserve_send(self, mobile: str, client_address: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        phone_key = self._key(normalize_mainland_mobile(mobile))
        ip_key = self._key(client_address or "unknown")
        with self._lock:
            self._last_send = {
                key: sent_at
                for key, sent_at in self._last_send.items()
                if current - sent_at < self.send_interval_seconds
            }
            self._ip_sends = {
                key: window
                for key, window in self._ip_sends.items()
                if current - window.started_at < 3600
            }
            last = self._last_send.get(phone_key)
            if last is not None and current - last < self.send_interval_seconds:
                raise PhoneAuthRateLimitError(self.send_interval_seconds - int(current - last))
            window = self._ip_sends.get(ip_key)
            if not window or current - window.started_at >= 3600:
                window = _AttemptWindow(started_at=current, count=0)
            if window.count >= self.ip_hour_limit:
                raise PhoneAuthRateLimitError(3600 - int(current - window.started_at))
            self._last_send[phone_key] = current
            window.count += 1
            self._ip_sends[ip_key] = window

    def cancel_send(self, mobile: str) -> None:
        phone_key = self._key(normalize_mainland_mobile(mobile))
        with self._lock:
            self._last_send.pop(phone_key, None)

    def ensure_verify_allowed(self, mobile: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        phone_key = self._key(normalize_mainland_mobile(mobile))
        with self._lock:
            self._verify_failures = {
                key: window
                for key, window in self._verify_failures.items()
                if current - window.started_at < self.verify_window_seconds
            }
            window = self._verify_failures.get(phone_key)
            if not window or current - window.started_at >= self.verify_window_seconds:
                return
            if window.count >= self.verify_failure_limit:
                raise PhoneAuthRateLimitError(self.verify_window_seconds - int(current - window.started_at))

    def record_verify_failure(self, mobile: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        phone_key = self._key(normalize_mainland_mobile(mobile))
        with self._lock:
            window = self._verify_failures.get(phone_key)
            if not window or current - window.started_at >= self.verify_window_seconds:
                window = _AttemptWindow(started_at=current, count=0)
            window.count += 1
            self._verify_failures[phone_key] = window

    def record_verify_success(self, mobile: str) -> None:
        phone_key = self._key(normalize_mainland_mobile(mobile))
        with self._lock:
            self._verify_failures.pop(phone_key, None)
