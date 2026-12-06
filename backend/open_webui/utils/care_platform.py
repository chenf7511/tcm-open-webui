from fastapi import Depends,HTTPException
from sqlalchemy import select
from open_webui.internal.db import get_async_db
from open_webui.models.care_platform import PlatformAccess
from open_webui.models.users import User
from open_webui.utils.auth import get_verified_user


async def is_platform_admin(user_id,db=None):
    async def check(session):
        return bool(await session.scalar(select(User.id).join(PlatformAccess,PlatformAccess.user_id==User.id).where(
            User.id==user_id,User.role=='admin',PlatformAccess.is_admin.is_(True),PlatformAccess.disabled.is_(False))))
    if db is not None:return await check(db)
    async with get_async_db() as session:return await check(session)


async def platform_admin(user=Depends(get_verified_user)):
    if not await is_platform_admin(user.id):raise HTTPException(403,'需要平台超级管理员权限')
    return user


async def platform_configured():
    from open_webui.models.care_platform import PlatformState
    from open_webui.models.care_workspace import HospitalWorkspace
    async with get_async_db() as db:
        if not await db.scalar(select(HospitalWorkspace.id).limit(1)):return False
        state=await db.get(PlatformState,'global')
        return bool((state and state.revision>1) or await db.scalar(select(PlatformAccess.user_id).limit(1)))


async def guard_native_account_change(db,user_id):
    from open_webui.models.care_workspace import HospitalWorkspace
    from open_webui.models.groups import GroupMember
    from open_webui.models.care_legacy import CareLegacyIdentity
    from open_webui.models.care_phone import CarePhoneIdentity
    if await db.scalar(select(CarePhoneIdentity.user_id).where(CarePhoneIdentity.user_id==user_id)):
        raise HTTPException(409,'手机号专业账号请在平台管理审核、编辑或停用')
    protected=await db.get(PlatformAccess,user_id)
    if protected or await db.scalar(select(HospitalWorkspace.id).where(HospitalWorkspace.owner_id==user_id).limit(1)):
        raise HTTPException(409,'请在平台管理编辑此账号，保留超级管理员及档案保管保护')
    if await db.scalar(select(GroupMember.id).join(HospitalWorkspace,HospitalWorkspace.id==GroupMember.group_id).where(GroupMember.user_id==user_id).limit(1)) or await db.scalar(select(CareLegacyIdentity.id).where(CareLegacyIdentity.user_id==user_id).limit(1)):
        raise HTTPException(409,'该账号已关联机构或历史档案，请在平台管理审核、编辑或停用')


async def guard_native_hospital_group(db,group_id):
    from open_webui.models.care_workspace import HospitalWorkspace
    if await db.get(HospitalWorkspace,group_id) and await platform_configured():
        raise HTTPException(409,'请在平台管理维护机构及成员，保留版本核对及操作记录')
