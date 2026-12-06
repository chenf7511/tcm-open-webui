"""Native phone login and professional application. No legacy HTTP/socket/imports."""
import asyncio
import ipaddress
import secrets
import time
from uuid import uuid4
from fastapi import APIRouter,Depends,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import delete,select,text
from sqlalchemy.exc import IntegrityError
from open_webui.internal.db import get_async_db,get_async_session
from open_webui.models.auths import Auth,AuthModel
from open_webui.models.users import User,Users
from open_webui.models.care_phone import CarePhoneIdentity,CarePhoneApplication,CarePhoneProof
from open_webui.models.care_platform import PlatformAccess,PlatformEvent,PlatformState
from open_webui.utils import care_phone_auth as phone
from open_webui.utils.auth import create_signin_response,get_password_hash
from open_webui.utils.rate_limit import RateLimiter

router=APIRouter()
address_limit=RateLimiter(limit=30,window=180)
verify_limit=RateLimiter(limit=15,window=180)


class Phone(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    mobile:str=Field(min_length=11,max_length=20,repr=False)


class PhoneCode(Phone):
    code:str=Field(pattern=r'^\d{4,8}$',repr=False)


class Application(Phone):
    verification_token:str=Field(min_length=20,max_length=200,repr=False)
    name:str=Field(min_length=1,max_length=80)
    organization:str=Field(min_length=1,max_length=160)
    department:str=Field(min_length=1,max_length=80)


def normalized(payload):
    if not phone.phone_login_enabled():raise HTTPException(404,'手机号登录尚未启用')
    try:return phone.normalize_mainland_mobile(payload.mobile)
    except ValueError:raise HTTPException(422,'请输入正确的中国大陆手机号') from None


async def lock(db):
    if db.bind.dialect.name=='sqlite':await db.execute(text('BEGIN IMMEDIATE'))
    # Same first lock as platform account review, including on PostgreSQL.
    state=await db.get(PlatformState,'global',with_for_update=True)
    if not state:raise HTTPException(503,'平台初始化尚未完成')
    return state


async def limited(request,mobile,verify=False):
    try:address=str(ipaddress.ip_address(request.client.host))
    except (ValueError,AttributeError):raise HTTPException(400,'无法确认登录来源，请刷新后重试') from None
    redis=request.app.state.redis
    if await address_limit.is_limited(redis,'care-phone-ip:'+address) or (
        verify and await verify_limit.is_limited(redis,'care-phone-verify:'+phone.mobile_hash(mobile))):
        raise HTTPException(429,'登录操作过于频繁，请稍后再试')
    return address


async def verified(request,payload):
    mobile=normalized(payload);await limited(request,mobile,True)
    try:
        phone.guard.ensure_verify_allowed(mobile)
        accepted=await asyncio.wait_for(phone.provider().check_code(mobile,payload.code),timeout=18)
        if not accepted:
            phone.guard.record_verify_failure(mobile)
            raise HTTPException(401,'验证码无效或已过期，请重新获取')
        phone.guard.record_verify_success(mobile)
    except phone.PhoneAuthRateLimitError as error:
        raise HTTPException(429,'验证码尝试过于频繁，请稍后重试',headers={'Retry-After':str(error.retry_after_seconds)}) from None
    except (phone.PhoneVerificationError,TimeoutError):raise HTTPException(503,'手机号认证暂不可用，请稍后重试') from None
    return mobile


@router.get('/api/v1/care-phone-auth/config')
@router.get('/api/v1/care-legacy-auth/config',include_in_schema=False)
async def configuration():return {'enabled':phone.phone_login_enabled(),'mode':'native'}


@router.post('/api/v1/care-phone-auth/code')
@router.post('/api/v1/care-legacy-auth/code',include_in_schema=False)
async def send_code(request:Request,payload:Phone):
    mobile=normalized(payload);address=await limited(request,mobile)
    try:
        phone.guard.reserve_send(mobile,address)
        try:await asyncio.wait_for(phone.provider().send_code(mobile),timeout=18)
        except (phone.PhoneVerificationError,TimeoutError):
            phone.guard.cancel_send(mobile)
            raise HTTPException(503,'验证码暂时无法发送，请稍后重试') from None
    except phone.PhoneAuthRateLimitError as error:
        raise HTTPException(429,'验证码发送过于频繁，请稍后重试',headers={'Retry-After':str(error.retry_after_seconds)}) from None
    return {'masked_mobile':phone.mask_mobile(mobile),'delivery':'simulated' if phone.provider().__class__.__name__=='MockPhoneVerificationProvider' else 'sms'}


async def continue_verified(request,mobile,response,session_db,*,application_allowed):
    hashed=phone.mobile_hash(mobile);now=int(time.time());user=auth=None
    async with get_async_db() as db:
        await lock(db)
        binding=await db.get(CarePhoneIdentity,hashed,with_for_update=True)
        application=await db.get(CarePhoneApplication,hashed,with_for_update=True)
        if binding:
            access=await db.get(PlatformAccess,binding.user_id)
            user=await Users.get_user_by_id(binding.user_id,db=db)
            auth_row=await db.get(Auth,binding.user_id)
            if binding.status!='active' or (access and access.disabled) or not user or not auth_row or not auth_row.active:
                raise HTTPException(403,'当前账号已停用，请联系管理员')
            if user.role in ('admin','user'):
                auth=AuthModel.model_validate(auth_row)
            elif application and application.status=='pending':
                if not application_allowed:raise HTTPException(403,'账号申请待审核，请审核通过后再登录')
                return {'status':'application_pending','masked_mobile':phone.mask_mobile(mobile),
                    'application_name':application.name,'application_organization':application.organization,
                    'application_department':application.department}
            elif not application or application.status!='rejected':
                raise HTTPException(403,'当前账号尚未完成专业审核，请联系管理员')
        if auth is None:
            if not application_allowed:raise HTTPException(403,'请使用手机号登录入口完成账号申请或联系管理员')
            token=secrets.token_urlsafe(32)
            await db.execute(delete(CarePhoneProof).where((CarePhoneProof.expires_at<now)|(CarePhoneProof.mobile_hash==hashed)))
            db.add(CarePhoneProof(token_hash=phone.proof_hash(token),mobile_hash=hashed,
                application_revision=application.revision if application else 0,expires_at=now+600))
            await db.commit()
            return {'status':'application_required','verification_token':token,'masked_mobile':phone.mask_mobile(mobile),
                'application_name':application.name if application else '',
                'application_organization':application.organization if application else '',
                'application_department':application.department if application else '',
                'application_reason':application.decision_note if application else ''}
    from open_webui.utils.care_workspace import available_workspaces
    if not await available_workspaces(user.id):raise HTTPException(403,'当前账号尚未加入有效机构，请联系管理员')
    return await create_signin_response(request,user,session_db,response,set_cookie=True,source='oauth',provider='qiyuan-phone',auth=auth)


@router.post('/api/v1/care-phone-auth/continue')
async def continue_login(request:Request,payload:PhoneCode,response:Response,db=Depends(get_async_session)):
    mobile=await verified(request,payload)
    return await continue_verified(request,mobile,response,db,application_allowed=True)


@router.post('/api/v1/care-phone-auth/verify')
@router.post('/api/v1/care-legacy-auth/verify',include_in_schema=False)
async def login(request:Request,payload:PhoneCode,response:Response,db=Depends(get_async_session)):
    mobile=await verified(request,payload)
    return await continue_verified(request,mobile,response,db,application_allowed=False)


@router.post('/api/v1/care-phone-auth/application')
async def apply(request:Request,payload:Application):
    mobile=normalized(payload);await limited(request,mobile,True)
    hashed=phone.mobile_hash(mobile);now=int(time.time())
    # This random internal credential is never distributed; human login is SMS/MFA.
    password=await get_password_hash(secrets.token_urlsafe(48))
    async with get_async_db() as db:
        state=await lock(db)
        proof=await db.get(CarePhoneProof,phone.proof_hash(payload.verification_token),with_for_update=True)
        existing=await db.get(CarePhoneApplication,hashed,with_for_update=True)
        if not proof or proof.mobile_hash!=hashed or proof.consumed_at or proof.expires_at<=now or proof.application_revision!=(existing.revision if existing else 0):
            raise HTTPException(401,'手机号验证状态已失效，请重新验证')
        binding=await db.get(CarePhoneIdentity,hashed,with_for_update=True)
        if binding:
            target=await db.get(User,binding.user_id)
            if binding.status!='active' or not target or target.role!='pending' or not existing or existing.status!='rejected':
                raise HTTPException(409,'账号状态已更新，请重新登录或联系管理员')
            access=await db.get(PlatformAccess,target.id)
            if access and access.disabled:raise HTTPException(403,'当前账号已停用')
            existing.name=payload.name;existing.organization=payload.organization;existing.department=payload.department
            existing.status='pending';existing.revision+=1;existing.updated_at=now
            target.name=payload.name;target.updated_at=now
        else:
            identifier=str(uuid4());email='phone+'+identifier+'@accounts.ican.vip'
            target=User(id=identifier,email=email,name=payload.name,role='pending',profile_image_url='/brand/qiyuan.svg',
                created_at=now,updated_at=now,last_active_at=now)
            db.add(target);db.add(Auth(id=identifier,email=email,password=password,active=True,session_stamp=str(uuid4())))
            await db.flush()
            db.add(CarePhoneIdentity(mobile_hash=hashed,user_id=identifier,mobile_last4=mobile[-4:],status='active',
                provenance='sms_verified_application',created_at=now,updated_at=now))
            await db.flush()
            existing=CarePhoneApplication(mobile_hash=hashed,user_id=identifier,name=payload.name,organization=payload.organization,
                department=payload.department,status='pending',decision_note='',revision=1,created_at=now,updated_at=now)
            db.add(existing)
        proof.consumed_at=now
        state.revision+=1
        db.add(PlatformEvent(id=str(uuid4()),actor_id=target.id,action='account.application',target_id=target.id,
            revision=state.revision,details={'status':'pending','phone_verified':True},created_at=now))
        try:await db.commit()
        except IntegrityError:raise HTTPException(409,'账号状态已更新，请重新登录') from None
    return {'status':'pending','masked_mobile':phone.mask_mobile(mobile)}
