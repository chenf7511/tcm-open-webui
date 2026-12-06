"""Hospital ownership outranks personal file ownership and general admin bypass."""
from fastapi import Depends, HTTPException, Request
from contextlib import nullcontext
from sqlalchemy import select
from open_webui.internal.db import get_async_db_context
from open_webui.utils.auth import get_verified_user


async def hospital_file_access(file_id, user, db=None):
    from open_webui.models.chats import ChatFile
    from open_webui.models.files import File
    from open_webui.models.hospital import Resident
    from open_webui.models.care_files import CareFileOrigin
    from open_webui.utils.care_workspace import available_workspaces, explicit_workspace
    from open_webui.internal.db import get_async_db
    async with nullcontext(db) if db is not None else get_async_db() as session:
        file = await session.get(File, file_id)
        if not file:
            return None
        bound = (await session.execute(select(Resident.group_id, Resident.deleted_at)
            .join(ChatFile, ChatFile.chat_id == Resident.chat_id).where(ChatFile.file_id == file_id)
            .execution_options(care_security_lookup=True))).all()
        origin = await session.get(CareFileOrigin,file_id)
        marked = origin.hospital_id if origin else None
    if not bound and not marked:
        return None
    if not marked:
        origins={hospital for hospital,_ in bound}
        if len(origins)!=1:
            return False
        marked=next(iter(origins))
    memberships = {item['id'] for item in await available_workspaces(user.id)}
    current = explicit_workspace()
    if current:
        memberships.intersection_update({current['id']})
    hospitals = {hospital for hospital, deleted in bound if deleted is None}
    if marked:
        hospitals.intersection_update({marked}) if bound else hospitals.add(marked)
    return bool(hospitals.intersection(memberships))


async def bind_archive_file(db,file_id,chat_id,user):
    """Fix the first hospital origin with a compare-and-swap before linking."""
    import time
    from sqlalchemy.exc import IntegrityError
    from open_webui.models.hospital import Resident
    from open_webui.models.files import File
    from open_webui.models.care_files import CareFileOrigin
    from open_webui.utils.care_workspace import authorized_workspace, hospital_scope
    resident=await db.scalar(select(Resident).where(Resident.chat_id==chat_id))
    if not resident:
        return
    workspace=await authorized_workspace(user.id,resident.group_id)
    with hospital_scope(workspace):
        scoped=await hospital_file_access(file_id,user,db)
    if scoped is False:
        raise HTTPException(404,'附件不属于当前医院，未加入档案')
    file=await db.get(File,file_id,populate_existing=True)
    if not file:
        raise HTTPException(404,'附件已不可用')
    origin=await db.get(CareFileOrigin,file_id)
    if not origin:
        try:
            async with db.begin_nested():
                db.add(CareFileOrigin(file_id=file_id,hospital_id=resident.group_id,created_by=user.id,created_at=int(time.time())))
                await db.flush()
        except IntegrityError:
            origin=await db.get(CareFileOrigin,file_id,populate_existing=True)
            if not origin or origin.hospital_id!=resident.group_id:
                raise HTTPException(409,'附件已关联其他医院，请重新选择资料')
    elif origin.hospital_id!=resident.group_id:
        raise HTTPException(409,'附件已关联其他医院，请重新选择资料')


async def require_hospital_file_scope(request: Request, user=Depends(get_verified_user)):
    identifier = request.path_params.get('id')
    if identifier:
        scoped = await hospital_file_access(identifier, user)
        if scoped is False:
            raise HTTPException(404, '未找到可访问的档案附件')
        if scoped is not None and request.method == 'DELETE':
            raise HTTPException(409, '此附件已关联客户档案，请从档案资料流程处理')
    elif request.method == 'DELETE' and request.url.path.endswith('/all'):
        from open_webui.models.chats import ChatFile
        from open_webui.models.hospital import Resident
        from open_webui.models.files import File
        from open_webui.models.care_workspace import HospitalWorkspace
        async with get_async_db_context(None) as db:
            bound = await db.scalar(select(ChatFile.id).join(Resident, Resident.chat_id == ChatFile.chat_id).limit(1))
            marked = await db.scalar(select(File.id).where(File.meta['care_hospital_id'].as_string().is_not(None)).limit(1))
            configured=await db.scalar(select(HospitalWorkspace.id).limit(1))
            if bound or marked or configured:
                raise HTTPException(409, '存在客户档案附件，不能通过个人文件清空入口删除')


async def refuse_clinical_storage_reset():
    from open_webui.models.care_workspace import HospitalWorkspace
    async with get_async_db_context(None) as db:
        if await db.scalar(select(HospitalWorkspace.id).limit(1)):
            raise HTTPException(409,'医院档案正在使用独立资料存储，不能通过通用入口清空')
