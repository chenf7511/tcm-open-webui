"""Platform management: explicit super-admin, hospital membership and audit."""
import time
from uuid import uuid4
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,func,delete,text,or_
from open_webui.internal.db import get_async_db
from open_webui.models.care_platform import PlatformAccess,PlatformEvent,PlatformState
from open_webui.models.care_workspace import HospitalWorkspace
from open_webui.models.users import User
from open_webui.models.auths import Auth
from open_webui.models.groups import Group,GroupMember
from open_webui.models.hospital import Resident
from open_webui.models.access_grants import AccessGrant
from open_webui.models.care_phone import CarePhoneIdentity,CarePhoneApplication
from open_webui.utils.auth import get_verified_user,get_password_hash,validate_password,revoke_user_tokens
from open_webui.utils.care_platform import is_platform_admin,platform_admin

router=APIRouter()


@router.get('/me')
async def me(response:Response,user=Depends(get_verified_user)):
    response.headers['Cache-Control']='no-store'
    return {'is_platform_admin':await is_platform_admin(user.id),'user_id':user.id,'name':user.name}


async def lock(db,revision,actor):
    if db.bind.dialect.name=='sqlite':await db.execute(text('BEGIN IMMEDIATE'))
    state=await db.get(PlatformState,'global',with_for_update=True)
    if not await is_platform_admin(actor.id,db):raise HTTPException(403,'平台权限已变更，请重新登录')
    if not state or state.revision!=revision:raise HTTPException(409,'管理配置已更新，请刷新后重试')
    return state


async def event(db,state,actor,action,target,details):
    state.revision+=1
    db.add(PlatformEvent(id=str(uuid4()),actor_id=actor.id,action=action,target_id=target,
        revision=state.revision,details=details,created_at=int(time.time())))


async def account_card(db,row):
    from open_webui.models.care_expert import CareExpertTarget
    access=await db.get(PlatformAccess,row.id)
    phone=await db.scalar(select(CarePhoneIdentity).where(CarePhoneIdentity.user_id==row.id))
    application=await db.scalar(select(CarePhoneApplication).where(CarePhoneApplication.user_id==row.id))
    source_profile=await db.scalar(select(PlatformEvent).where(PlatformEvent.target_id==row.id,PlatformEvent.action=='account.source_profile').order_by(PlatformEvent.revision.desc()).limit(1))
    groups=(await db.scalars(select(GroupMember.group_id).join(HospitalWorkspace,HospitalWorkspace.id==GroupMember.group_id)
        .where(GroupMember.user_id==row.id))).all()
    return {'id':row.id,'name':row.name,'email':row.email,'native_role':row.role,
        'status':'disabled' if access and access.disabled else ('rejected' if application and application.status=='rejected' else 'pending') if row.role=='pending' else 'approved',
        'mobile_hint':('尾号 '+phone.mobile_last4) if phone else '',
        'source_approval':source_profile.details if source_profile else None,
        'application':{'organization':application.organization,'department':application.department,'decision_note':application.decision_note} if application else None,
        'is_platform_admin':bool(access and access.is_admin and not access.disabled and row.role=='admin'),
        'hospital_ids':list(groups),
        'expert_hospital_ids':list((await db.scalars(select(CareExpertTarget.hospital_id).where(CareExpertTarget.user_id==row.id,CareExpertTarget.active.is_(True)))).all()),
        'maintainer_hospital_ids':[hospital.id for hospital in (await db.scalars(select(HospitalWorkspace))).all() if row.id in (hospital.maintainer_ids or [])],
        'created_at':row.created_at}


@router.get('/overview')
async def overview(response:Response,user=Depends(platform_admin)):
    response.headers['Cache-Control']='no-store'
    async with get_async_db() as db:
        hospitals=(await db.scalars(select(HospitalWorkspace).order_by(HospitalWorkspace.name))).all()
        organizations=[]
        for hospital in hospitals:
            organizations.append({'id':hospital.id,'name':hospital.name,'active':hospital.active,
                'archives':await db.scalar(select(func.count()).select_from(Resident).where(Resident.group_id==hospital.id)),
                'active_archives':await db.scalar(select(func.count()).select_from(Resident).where(Resident.group_id==hospital.id,Resident.deleted_at.is_(None))),
                'members':await db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id==hospital.id))})
        users=[await account_card(db,row) for row in (await db.scalars(select(User).order_by(User.created_at,User.id))).all()]
        state=await db.get(PlatformState,'global')
        orphans=await db.scalar(select(func.count()).select_from(Resident).outerjoin(HospitalWorkspace,Resident.group_id==HospitalWorkspace.id).where(HospitalWorkspace.id.is_(None)))
        return {'revision':state.revision,'organizations':organizations,'users':users,'unassigned_archives':orphans,
            'totals':{'users':len(users),'organizations':len(hospitals),'archives':sum(item['archives'] for item in organizations),
                'pending':sum(row['status']=='pending' for row in users)}}


class Versioned(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    revision:int=Field(ge=1)


class OrganizationInput(Versioned):
    name:str=Field(min_length=1,max_length=100)


@router.post('/organizations')
async def create_organization(payload:OrganizationInput,user=Depends(platform_admin)):
    now=int(time.time());identifier=str(uuid4())
    async with get_async_db() as db:
        state=await lock(db,payload.revision,user)
        if await db.scalar(select(HospitalWorkspace.id).where(HospitalWorkspace.name==payload.name)):
            raise HTTPException(409,'机构名称已存在，请打开原机构')
        model=await db.scalar(select(HospitalWorkspace.model_id).where(HospitalWorkspace.active.is_(True),HospitalWorkspace.model_id!='').limit(1)) or ''
        owner=await db.scalar(select(User.id).join(HospitalWorkspace,HospitalWorkspace.owner_id==User.id).where(User.role=='admin').limit(1)) or user.id
        db.add(Group(id=identifier,user_id=user.id,name=payload.name,description='岐元机构工作空间',data={},meta={},
            permissions=None,created_at=now,updated_at=now))
        await db.flush()
        db.add(HospitalWorkspace(id=identifier,name=payload.name,owner_id=owner,model_id=model,active=True,
            maintainer_ids=[],knowledge_revision=1,created_at=now))
        if model:db.add(AccessGrant(id=str(uuid4()),resource_type='model',resource_id=model,principal_type='group',principal_id=identifier,permission='read',created_at=now))
        await event(db,state,user,'organization.create',identifier,{'name':payload.name})
        await db.commit()
    return {'id':identifier}


@router.put('/organizations/{identifier}')
async def rename_organization(identifier:str,payload:OrganizationInput,user=Depends(platform_admin)):
    async with get_async_db() as db:
        state=await lock(db,payload.revision,user)
        hospital=await db.get(HospitalWorkspace,identifier)
        group=await db.get(Group,identifier)
        if not hospital or not group:raise HTTPException(404,'未找到机构')
        if await db.scalar(select(HospitalWorkspace.id).where(HospitalWorkspace.name==payload.name,HospitalWorkspace.id!=identifier)):
            raise HTTPException(409,'机构名称已存在')
        prior=hospital.name;hospital.name=payload.name;group.name=payload.name;group.updated_at=int(time.time())
        await event(db,state,user,'organization.rename',identifier,{'before':prior,'after':payload.name})
        await db.commit()
    return {'saved':True}


class AccountInput(Versioned):
    name:str=Field(min_length=1,max_length=100)
    mobile:str|None=Field(default=None,min_length=11,max_length=20,repr=False)
    status:Literal['approved','pending','rejected','disabled']
    decision_note:str=Field(default='',max_length=1000)
    is_platform_admin:bool=False
    hospital_ids:list[str]=Field(default_factory=list,max_length=100)
    expert_hospital_ids:list[str]=Field(default_factory=list,max_length=100)
    maintainer_hospital_ids:list[str]=Field(default_factory=list,max_length=100)


async def save_account(db,state,actor,target,payload):
    ids=list(dict.fromkeys(payload.hospital_ids))
    valid=set((await db.scalars(select(HospitalWorkspace.id).where(HospitalWorkspace.active.is_(True)))).all())
    if set(ids)-valid:raise HTTPException(422,'请选择有效的所属机构')
    if (set(payload.expert_hospital_ids)|set(payload.maintainer_hospital_ids))-set(ids):
        raise HTTPException(422,'专家与经验维护权限必须属于已分配的机构')
    if payload.status=='approved' and not ids and not payload.is_platform_admin:
        raise HTTPException(422,'普通账号审核通过前必须分配所属机构')
    if payload.is_platform_admin and payload.status!='approved':raise HTTPException(422,'超级管理员必须处于启用状态')
    old=await account_card(db,target)
    if payload.mobile:
        from open_webui.utils.care_phone_auth import mobile_hash,normalize_mainland_mobile
        try:mobile=normalize_mainland_mobile(payload.mobile)
        except ValueError:raise HTTPException(422,'请填写有效手机号') from None
        prior=await db.scalar(select(CarePhoneIdentity).where(CarePhoneIdentity.user_id==target.id))
        collision=await db.get(CarePhoneIdentity,mobile_hash(mobile))
        if (prior and prior.mobile_hash!=mobile_hash(mobile)) or (collision and collision.user_id!=target.id):
            raise HTTPException(409,'手机号已有关联，请核对原账号；不会合并或覆盖身份')
        if not prior:
            now=int(time.time())
            db.add(CarePhoneIdentity(mobile_hash=mobile_hash(mobile),user_id=target.id,mobile_last4=mobile[-4:],
                status='active',provenance='explicit_platform_admin_assignment',created_at=now,updated_at=now))
            await db.flush()
    owns_workspace=bool(await db.scalar(select(HospitalWorkspace.id).where(HospitalWorkspace.owner_id==target.id).limit(1)))
    if owns_workspace and payload.status!='approved':raise HTTPException(409,'此账号负责保管机构档案，请先转交保管职责')
    if old['is_platform_admin'] and not payload.is_platform_admin:
        count=await db.scalar(select(func.count()).select_from(PlatformAccess).join(User,User.id==PlatformAccess.user_id)
            .where(PlatformAccess.is_admin.is_(True),PlatformAccess.disabled.is_(False),User.role=='admin'))
        if count<=1:raise HTTPException(409,'不能停用或降级最后一个平台超级管理员')
    access=await db.get(PlatformAccess,target.id)
    if not access:access=PlatformAccess(user_id=target.id,is_admin=False,disabled=False);db.add(access)
    access.is_admin=payload.is_platform_admin;access.disabled=payload.status=='disabled'
    technical_admin=target.role=='admin' and (not old['is_platform_admin'] or owns_workspace)
    target.role=('admin' if payload.is_platform_admin or technical_admin else 'user') if payload.status=='approved' else 'pending'
    target.name=payload.name;target.updated_at=int(time.time())
    application=await db.scalar(select(CarePhoneApplication).where(CarePhoneApplication.user_id==target.id).with_for_update())
    if application:
        application.status=payload.status;application.decision_note=payload.decision_note
        application.revision+=1;application.updated_at=int(time.time())
    hospital_ids=(await db.scalars(select(HospitalWorkspace.id))).all()
    await db.execute(delete(GroupMember).where(GroupMember.user_id==target.id,GroupMember.group_id.in_(hospital_ids)))
    for identifier in ids:db.add(GroupMember(id=str(uuid4()),group_id=identifier,user_id=target.id,created_at=int(time.time()),updated_at=int(time.time())))
    # Removing a hospital also removes its specialist/knowledge-maintainer grants.
    from open_webui.models.care_expert import CareExpertTarget
    experts=(await db.scalars(select(CareExpertTarget).where(CareExpertTarget.user_id==target.id))).all()
    wanted=set(payload.expert_hospital_ids) if payload.status=='approved' else set()
    for expert in experts:
        expert.active=expert.hospital_id in wanted
        if expert.active:expert.name=payload.name
    for identifier in wanted-{expert.hospital_id for expert in experts}:
        db.add(CareExpertTarget(id=str(uuid4()),hospital_id=identifier,user_id=target.id,name=payload.name,aliases=[payload.name],active=True))
    for hospital in (await db.scalars(select(HospitalWorkspace))).all():
        maintainers=[value for value in hospital.maintainer_ids or [] if value!=target.id]
        if payload.status=='approved' and hospital.id in payload.maintainer_hospital_ids:maintainers.append(target.id)
        hospital.maintainer_ids=maintainers
    auth=await db.get(Auth,target.id)
    if auth:auth.session_stamp=str(uuid4())
    await db.flush()
    await event(db,state,actor,'account.update',target.id,{'before':old,'after':await account_card(db,target)})


@router.put('/accounts/{identifier}')
async def update_account(identifier:str,payload:AccountInput,request:Request,user=Depends(platform_admin)):
    async with get_async_db() as db:
        state=await lock(db,payload.revision,user);target=await db.get(User,identifier)
        if not target:raise HTTPException(404,'未找到账号')
        await save_account(db,state,user,target,payload);await db.commit()
    # Disconnect after the committed stamp invalidates old sessions.
    from open_webui.socket.main import disconnect_user_sessions
    await disconnect_user_sessions(identifier)
    return {'saved':True,'reauthenticate':identifier==user.id}


class AccountCreate(AccountInput):
    email:str|None=Field(default=None,min_length=3,max_length=254)
    password:str|None=Field(default=None,min_length=12,max_length=128,repr=False)
    mobile:str|None=Field(default=None,min_length=11,max_length=20,repr=False)


@router.post('/accounts')
async def create_account(payload:AccountCreate,user=Depends(platform_admin)):
    from open_webui.utils.misc import validate_email_format
    from open_webui.utils.care_phone_auth import normalize_mainland_mobile,mobile_hash
    import secrets
    identifier=str(uuid4());mobile=None
    if payload.mobile is not None:
        if payload.email or payload.password:raise HTTPException(422,'请选择一种账号创建方式')
        try:mobile=normalize_mainland_mobile(payload.mobile)
        except ValueError:raise HTTPException(422,'请填写有效的手机号') from None
        email='phone+'+identifier+'@accounts.ican.vip';password=secrets.token_urlsafe(48)
    else:
        if not payload.email or not payload.password or not validate_email_format(payload.email.lower()):raise HTTPException(422,'请填写手机号')
        email=payload.email.lower();password=payload.password
        try:validate_password(password)
        except Exception as error:raise HTTPException(422,str(error)) from None
    hashed=await get_password_hash(password)
    async with get_async_db() as db:
        state=await lock(db,payload.revision,user)
        if await db.scalar(select(User.id).where(User.email==email)):raise HTTPException(409,'该账号已存在')
        if mobile and await db.get(CarePhoneIdentity,mobile_hash(mobile)):raise HTTPException(409,'该手机号已关联账号，请编辑原账号')
        now=int(time.time())
        target=User(id=identifier,email=email,name=payload.name,role='pending',profile_image_url='/brand/qiyuan.svg',
            created_at=now,updated_at=now,last_active_at=now)
        db.add(target);db.add(Auth(id=identifier,email=target.email,password=hashed,active=True,session_stamp=str(uuid4())))
        await db.flush()
        if mobile:db.add(CarePhoneIdentity(mobile_hash=mobile_hash(mobile),user_id=identifier,mobile_last4=mobile[-4:],
            status='active',provenance='explicit_platform_admin_assignment',created_at=now,updated_at=now))
        await db.flush();await save_account(db,state,user,target,payload);await db.commit()
    return {'id':identifier}


@router.get('/directory')
async def directory(response:Response,q:str=Query('',max_length=80),page:int=Query(1,ge=1),user=Depends(platform_admin)):
    response.headers['Cache-Control']='no-store'
    async with get_async_db() as db:
        query=select(Resident,HospitalWorkspace.name).join(HospitalWorkspace,HospitalWorkspace.id==Resident.group_id)
        if q.strip():query=query.where(or_(Resident.name.contains(q.strip(),autoescape=True),Resident.number.contains(q.strip(),autoescape=True),HospitalWorkspace.name.contains(q.strip(),autoescape=True)))
        total=await db.scalar(select(func.count()).select_from(query.subquery()))
        rows=(await db.execute(query.order_by(HospitalWorkspace.name,Resident.updated_at.desc(),Resident.id).offset((page-1)*40).limit(40))).all()
        return {'total':total,'page':page,'items':[{'id':row.id,'name':row.name,'number':row.number,'hospital_id':row.group_id,
            'hospital_name':name,'deleted':row.deleted_at is not None} for row,name in rows]}


@router.get('/audit')
async def audit(response:Response,user=Depends(platform_admin)):
    response.headers['Cache-Control']='no-store'
    async with get_async_db() as db:
        rows=(await db.scalars(select(PlatformEvent).order_by(PlatformEvent.revision.desc()).limit(100))).all()
        return [{'id':row.id,'actor_id':row.actor_id,'action':row.action,'target_id':row.target_id,'revision':row.revision,
            'details':row.details,'created_at':row.created_at} for row in rows]
