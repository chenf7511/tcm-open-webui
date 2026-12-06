"""Dedicated public-client OAuth with PKCE, rotating grants and exact audiences."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import urlsplit, urlencode
from fastapi import HTTPException
from sqlalchemy import select, text
from open_webui.internal.db import get_async_db
from open_webui.models.care_expert import CareOAuthRecord, CareExpertTarget
from open_webui.utils.care_expert import sha

SCOPES = ['expert:read', 'expert:write', 'expert:push', 'offline_access', 'expert:confirm']


def effective_scopes(scopes):
    """The original expert:confirm grant already authorized explicit delivery.

    Keep its wire spelling for cached clients. No old tokens are imported;
    the expert must consent again, and exact-version push still needs the
    existing human-request, assignment, archive and institution checks.
    """
    granted=set(scopes)
    if 'expert:confirm' in granted:granted.add('expert:push')
    return granted


def allows_refresh(scopes):
    # The original connection always issued rotating refresh tokens and did
    # not request offline_access. Its renewed consent explicitly discloses it.
    return bool(set(scopes) & {'offline_access','expert:confirm'})


def public_base(value):
    url = value.rstrip('/')
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or (parsed.scheme != 'https' and
        not (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1'))):
        raise HTTPException(503, '专家复核公共地址配置无效')
    return url


def web_base():
    return public_base(os.getenv('CARE_PUBLIC_URL', 'https://care.ican.vip'))


def base():
    # A stable legacy MCP address may outlive the old clinical application.
    # Its issuer/audience stay explicit; the new website remains independent.
    return public_base(os.getenv('CARE_EXPERT_PUBLIC_URL') or web_base())


def resource():
    return base() + '/expert-review/mcp'


def redirect_allowed(uri):
    allowed = {value.strip() for value in os.getenv('CARE_EXPERT_OAUTH_REDIRECT_URIS',
        'https://chatgpt.com/connector_platform_oauth_redirect').split(',') if value.strip()}
    return uri in allowed


async def get(db, kind, identifier, lock=False):
    statement = select(CareOAuthRecord).where(CareOAuthRecord.id == kind + ':' + identifier)
    return await db.scalar(statement.with_for_update() if lock else statement)


def put(db, kind, identifier, data):
    db.add(CareOAuthRecord(id=kind+':'+identifier, kind=kind, document=data))


async def client_metadata(db, identifier):
    row = await get(db, 'client', identifier)
    if row:
        return row.document
    # CIMD support is intentionally confined to the fixed OpenAI HTTPS origin;
    # arbitrary client URLs must never become an SSRF endpoint.
    if identifier != 'https://chatgpt.com/oauth/client.json':
        raise HTTPException(400, '未注册的授权客户端')
    import httpx
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        response = await client.get(identifier)
        response.raise_for_status()
        if len(response.content) > 64000:
            raise HTTPException(400, '客户端声明过大')
        value = response.json()
    if value.get('client_id') != identifier or not value.get('redirect_uris') or not all(
        redirect_allowed(uri) for uri in value['redirect_uris']):
        raise HTTPException(400, '客户端回调地址不在允许列表')
    methods = value.get('token_endpoint_auth_methods_supported', [value.get('token_endpoint_auth_method')])
    if 'none' not in methods:
        raise HTTPException(400, '客户端不支持当前公共客户端授权方式')
    put(db, 'client', identifier, value)
    await db.commit()
    return value


async def validate_authorize(db, data):
    client = await client_metadata(db, data.get('client_id', ''))
    if data.get('redirect_uri') not in client['redirect_uris'] or not redirect_allowed(data.get('redirect_uri')):
        raise HTTPException(400, '授权回调不匹配')
    if data.get('response_type') != 'code' or data.get('code_challenge_method') != 'S256' or not re.fullmatch(
        r'[A-Za-z0-9_-]{43}', str(data.get('code_challenge', ''))):
        raise HTTPException(400, '需要 PKCE S256 授权')
    scopes = str(data.get('scope', '')).split()
    if not scopes or 'expert:read' not in scopes or not set(scopes) <= set(SCOPES):
        raise HTTPException(400, '授权范围不受支持')
    if data.get('resource') != resource() or len(str(data.get('state', ''))) > 2000:
        raise HTTPException(400, '授权资源或参数不匹配')
    return client


async def eligible_expert(user):
    from open_webui.utils.care_workspace import available_workspaces
    hospitals = [row['id'] for row in await available_workspaces(user.id)]
    async with get_async_db() as db:
        found = await db.scalar(select(CareExpertTarget.id).where(CareExpertTarget.user_id == user.id,
            CareExpertTarget.hospital_id.in_(hospitals), CareExpertTarget.active.is_(True)).limit(1))
    if not found:
        raise HTTPException(403, '该账号尚未获授权担任医院复核专家')


async def authorize(data, user):
    from open_webui.models.auths import Auths
    await eligible_expert(user)
    auth = await Auths.get_auth_by_id(user.id)
    async with get_async_db() as db:
        await validate_authorize(db, data)
        code = secrets.token_urlsafe(40)
        put(db, 'code', sha(code), {**data, 'actor': user.id, 'session_stamp': auth.session_stamp,
            'expires': time.time()+180, 'used': False})
        await db.commit()
        return data['redirect_uri'] + ('&' if '?' in data['redirect_uri'] else '?') + urlencode(
            {'code': code, 'state': data.get('state', ''), 'iss': base()})


async def issue_token(data):
    grant = data.get('grant_type')
    if grant not in ('authorization_code', 'refresh_token'):
        raise HTTPException(400, '不支持的授权类型')
    kind = 'code' if grant == 'authorization_code' else 'refresh'
    secret = data.get('code' if grant == 'authorization_code' else 'refresh_token', '')
    async with get_async_db() as db:
        if db.bind.dialect.name == 'sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        row = await get(db, kind, sha(secret), lock=True)
        value = row.document if row else None
        if not value or value.get('used') or value['expires'] <= time.time() or value['client_id'] != data.get('client_id') or (
            value['resource'] != data.get('resource') or value['resource'] != resource()) or (
            value.get('family') and await get(db, 'revoked', value['family'])):
            raise HTTPException(400, '授权已失效或不匹配')
        if grant == 'authorization_code':
            verifier = str(data.get('code_verifier', ''))
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
            if not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', verifier) or not hmac.compare_digest(challenge, value['code_challenge']) or value['redirect_uri'] != data.get('redirect_uri'):
                raise HTTPException(400, '授权验证失败')
        from open_webui.models.auths import Auths
        from open_webui.models.users import Users
        auth = await Auths.get_auth_by_id(value['actor'])
        user = await Users.get_user_by_id(value['actor'])
        if not auth or not auth.active or auth.session_stamp != value['session_stamp'] or not user or user.role not in ('admin', 'user'):
            raise HTTPException(401, '账号状态已变化，请重新连接')
        await eligible_expert(user)
        row.document = {**value, 'used': True}
        family = value.get('family') or secrets.token_hex(16)
        access, refresh = secrets.token_urlsafe(40), secrets.token_urlsafe(48)
        common = {key: value[key] for key in ('actor', 'client_id', 'resource', 'scope', 'session_stamp')}
        put(db, 'access', sha(access), {**common, 'family': family, 'expires': time.time()+3600})
        result = {'access_token': access, 'token_type': 'Bearer', 'expires_in': 3600, 'scope': value['scope']}
        if allows_refresh(value['scope'].split()):
            put(db, 'refresh', sha(refresh), {**common, 'family': family, 'expires': time.time()+7*86400, 'used': False})
            result['refresh_token'] = refresh
        await db.commit()
        return result


async def principal(header, scopes):
    credential = header[7:] if header and header.startswith('Bearer ') else ''
    async with get_async_db() as db:
        row = await get(db, 'access', sha(credential)) if credential else None
        value = row.document if row else None
        if not value or value['expires'] < time.time() or value['resource'] != resource() or await get(db, 'revoked', value['family']):
            raise HTTPException(401, '请连接专家复核账号', headers={'WWW-Authenticate':
                f'Bearer resource_metadata="{base()}/.well-known/oauth-protected-resource/expert-review/mcp", scope="expert:read"'})
        if not set(scopes) <= effective_scopes(value['scope'].split()):
            raise HTTPException(403, '此连接未授权当前操作')
    from open_webui.models.users import Users
    from open_webui.models.auths import Auths
    user = await Users.get_user_by_id(value['actor'])
    auth = await Auths.get_auth_by_id(value['actor'])
    if not user or user.role not in ('admin', 'user') or not auth or not auth.active or auth.session_stamp != value['session_stamp']:
        raise HTTPException(401, '账号状态已变化，请重新连接')
    await eligible_expert(user)
    return user
