"""Protected historical archive view and verified legacy-phone login adapter."""
import gzip
import hashlib
import os
import ipaddress
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from open_webui.internal.db import get_async_db, get_async_session
from open_webui.models.care_legacy import CareLegacyIdentity, CareLegacyArchive, CareLegacyRevision
from open_webui.routers.hospital import member, get_resident
from open_webui.utils.auth import create_signin_response, get_admin_user
from open_webui.utils.care_legacy import raw_root
from open_webui.utils.rate_limit import RateLimiter

router = APIRouter()
auth_limit = RateLimiter(limit=15, window=180)
address_limit = RateLimiter(limit=30, window=180)


@router.get('/api/v1/hospital/care/{resident_id}/legacy-conversation')
async def historical_conversation(resident_id: str, response: Response, user=Depends(member)):
    from open_webui.utils.care_legacy_conversation import conversation_documents, document_order
    response.headers['Cache-Control'] = 'no-store, private'
    async with get_async_db() as db:
        await get_resident(db, resident_id)
        rows = (await db.scalars(select(CareLegacyArchive).where(
            CareLegacyArchive.resident_id == resident_id).order_by(CareLegacyArchive.id))).all()
        documents = []
        for row in rows:
            for item in conversation_documents(row.sections):
                documents.append({**item, 'id': row.id + ':' + item['id'], 'archive_id': row.id,
                    'source_revision': row.source_revision, 'source_digest': row.source_digest,
                    'source_updated_at': row.source_updated_at, 'source': '岐元笔记'})
        documents.sort(key=document_order)
        return {'has_legacy_sources': bool(rows), 'documents': documents}


@router.get('/api/v1/hospital/care/{resident_id}/legacy')
async def history(resident_id: str, user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db,resident_id)
        rows=(await db.scalars(select(CareLegacyArchive).where(CareLegacyArchive.resident_id==resident_id))).all()
        result=[]
        for row in rows:
            versions=(await db.scalars(select(CareLegacyRevision).where(CareLegacyRevision.archive_id==row.id)
                .order_by(CareLegacyRevision.imported_at.desc()))).all()
            result.append({'id':row.id,'source':row.namespace,'source_case_id':row.source_case_id,
                'source_revision':row.source_revision,'source_digest':row.source_digest,'source_updated_at':row.source_updated_at,
                'imported_at':row.imported_at,'sections':row.sections,
                'versions':[{'id':item.id,'source_revision':item.source_revision,'source_digest':item.source_digest,
                    'imported_at':item.imported_at} for item in versions]})
        from open_webui.utils.customer_care import LABELS
        for item in result:
            item['field_labels'] = LABELS
        return result


@router.get('/api/v1/hospital/care/{resident_id}/legacy/{version_id}/original')
async def original(resident_id: str, version_id: str, user=Depends(member), admin=Depends(get_admin_user)):
    async with get_async_db() as db:
        await get_resident(db,resident_id)
        version=await db.get(CareLegacyRevision,version_id)
        archive=await db.get(CareLegacyArchive,version.archive_id) if version else None
        if not version or not archive or archive.resident_id!=resident_id:
            raise HTTPException(404,'未找到历史原始版本')
        path=(raw_root()/version.raw_file).resolve()
        if not path.is_relative_to(raw_root().resolve()) or not path.is_file():
            raise HTTPException(409,'历史原始版本暂不可用')
        # Verify without loading a full command/event cache into process memory.
        digest=hashlib.sha256()
        with gzip.open(path,'rb') as stream:
            while chunk:=stream.read(1024*1024):
                digest.update(chunk)
        if digest.hexdigest()!=version.source_digest:
            raise HTTPException(409,'历史原始版本校验未通过')
    def chunks():
        with gzip.open(path,'rb') as stream:
            while chunk:=stream.read(256*1024):
                yield chunk
    return StreamingResponse(chunks(),media_type='application/json',headers={'Cache-Control':'no-store, private',
        'Content-Disposition':'attachment; filename="legacy-'+version_id+'.json"'})


class Phone(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    mobile: str=Field(pattern=r'^1[3-9]\d{9}$')


class PhoneCode(Phone):
    code: str=Field(pattern=r'^\d{4,8}$')


async def source_auth(request,payload,operation):
    if os.getenv('CARE_LEGACY_PHONE_ENABLED','0')!='1':
        raise HTTPException(404,'原账号登录尚未启用')
    # A private local bridge preserves the verified client IP at the original
    # authenticator without changing its public trust or rate-limit settings.
    import httpx
    try:
        client_ip=str(ipaddress.ip_address(request.client.host))
    except (ValueError,AttributeError):
        raise HTTPException(400,'无法确认登录来源，请刷新后重试') from None
    key=hashlib.sha256(payload.mobile.encode()).hexdigest()
    if await address_limit.is_limited(request.app.state.redis,'legacy-ip:'+client_ip) or await auth_limit.is_limited(request.app.state.redis,'legacy-mobile:'+key):
        raise HTTPException(429,'登录操作过于频繁，请稍后再试')
    try:
        transport=httpx.AsyncHTTPTransport(uds=os.getenv('CARE_LEGACY_AUTH_SOCKET','/run/qiyuan-care/legacy-auth.sock'))
        async with httpx.AsyncClient(transport=transport,timeout=20,follow_redirects=False) as client:
            response=await client.post('http://legacy-auth/'+operation,json={**payload.model_dump(),'client_ip':client_ip})
            value=response.json()
    except (httpx.HTTPError,ValueError):
        raise HTTPException(503,'原账号认证暂不可用，请稍后重试') from None
    if not response.is_success:
        detail=value.get('detail') if isinstance(value,dict) else None
        raise HTTPException(response.status_code if response.status_code in (400,401,403,409,422,429,503) else 503,
            detail if isinstance(detail,str) else '原账号认证暂未通过')
    return value


@router.get('/api/v1/care-legacy-auth/config')
async def login_configuration():
    return {'enabled':os.getenv('CARE_LEGACY_PHONE_ENABLED','0')=='1'}


@router.post('/api/v1/care-legacy-auth/code')
async def send_code(request: Request,payload: Phone):
    result=await source_auth(request,payload,'code')
    return {'masked_mobile':result.get('masked_mobile'),'delivery':result.get('delivery')}


@router.post('/api/v1/care-legacy-auth/verify')
async def login(request: Request,payload: PhoneCode,response: Response,db=Depends(get_async_session)):
    result=await source_auth(request,payload,'verify')
    if result.get('role') not in ('doctor','admin') or not result.get('user_id'):
        raise HTTPException(403,'该原账号尚未通过专业审核')
    mapping=await db.scalar(select(CareLegacyIdentity).where(CareLegacyIdentity.namespace=='api.ican.vip',
        CareLegacyIdentity.source_user_id==result['user_id'],CareLegacyIdentity.source_status=='active'))
    if not mapping:
        raise HTTPException(403,'该原账号尚未纳入本院迁移范围，请联系管理员核对，无需重新注册')
    from open_webui.models.users import Users
    from open_webui.utils.care_workspace import available_workspaces
    user=await Users.get_user_by_id(mapping.user_id)
    if not user or user.role not in ('admin','user') or not await available_workspaces(user.id):
        raise HTTPException(403,'当前账号尚未加入有效医院')
    # Source cookies/tokens are discarded. The care service issues its own
    # session and retains its normal MFA/account-revocation checks.
    return await create_signin_response(request,user,db,response,set_cookie=True,source='oauth',provider='qiyuan-legacy-phone')
