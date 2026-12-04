"""Keep custodial clinical records outside native personal-chat bulk operations."""
from contextvars import ContextVar
from contextlib import contextmanager
from fastapi import Depends, HTTPException, Request
from sqlalchemy import event, select
from sqlalchemy.orm import Session, with_loader_criteria
from open_webui.internal.db import get_async_db
from open_webui.utils.auth import get_optional_verified_user_from_request
from open_webui.utils.care_workspace import authorized_workspace, hospital_scope

_personal = ContextVar('native_personal_chat_operations', default=False)


@contextmanager
def personal_chat_scope():
    token=_personal.set(True)
    try:
        yield
    finally:
        _personal.reset(token)


@event.listens_for(Session, 'do_orm_execute')
def exclude_care_from_personal_operations(state):
    if not _personal.get() or state.execution_options.get('care_security_lookup') or not (state.is_select or state.is_update or state.is_delete):
        return
    from open_webui.models.chats import Chat, ChatFile
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.shared_chats import SharedChat
    from open_webui.models.folders import Folder
    from open_webui.models.hospital import Resident
    ids = select(Resident.chat_id)
    state.statement = state.statement.options(
        with_loader_criteria(Chat, Chat.id.not_in(ids), include_aliases=True),
        with_loader_criteria(ChatMessage, ChatMessage.chat_id.not_in(ids), include_aliases=True),
        with_loader_criteria(ChatFile, ChatFile.chat_id.not_in(ids), include_aliases=True),
        with_loader_criteria(SharedChat, SharedChat.chat_id.not_in(ids), include_aliases=True),
        with_loader_criteria(Folder, Folder.id.not_in(select(Resident.folder_id)), include_aliases=True),
    )


async def guard_native_chats(request: Request, user=Depends(get_optional_verified_user_from_request)):
    from open_webui.models.hospital import Resident
    from open_webui.models.shared_chats import SharedChat
    identifier = request.path_params.get('id') or request.path_params.get('chat_id') or request.path_params.get('share_id')
    async with get_async_db() as db:
        if request.path_params.get('share_id'):
            shared = await db.get(SharedChat, identifier)
            if shared:
                identifier = shared.chat_id
        resident = await db.scalar(select(Resident).where(Resident.chat_id == identifier)) if identifier else None
    if resident is None:
        token = _personal.set(True)
        try:
            yield
        finally:
            _personal.reset(token)
        return
    if not user:
        raise HTTPException(404, '未找到可访问的客户档案')
    workspace = await authorized_workspace(user.id, resident.group_id)
    if resident.deleted_at is not None:
        raise HTTPException(410, '档案已移入回收站')
    route = request.scope['route'].path
    if request.method not in ('GET', 'HEAD'):
        suffix = route.split('{id}', 1)[-1] if '{id}' in route else route
        if request.method == 'DELETE' or '/messages/' in suffix or any(part in suffix.split('/') for part in (
            'fork', 'clone', 'share', 'shared', 'folder', 'compact', 'archive', 'access')):
            raise HTTPException(409, '客户档案保留连续原始记录，请从医院工作台补充更正或处理档案')
        if suffix == '':
            value = await request.json()
            if set((value or {}).get('chat') or {}) - {'models', 'params'}:
                raise HTTPException(409, '客户档案的资料和会话请通过医院工作台更新')
    with hospital_scope(workspace):
        yield


async def guard_native_folders(request: Request,user=Depends(get_optional_verified_user_from_request)):
    from open_webui.models.hospital import Resident
    identifier=request.path_params.get('folder_id') or request.path_params.get('id')
    async with get_async_db() as db:
        resident=await db.scalar(select(Resident).where(Resident.folder_id==identifier)) if identifier else None
    if resident:
        if not user:
            raise HTTPException(404,'未找到可访问的客户目录')
        workspace=await authorized_workspace(user.id,resident.group_id)
        if resident.deleted_at is not None:
            raise HTTPException(410,'档案已移入回收站')
        if request.method not in ('GET','HEAD'):
            raise HTTPException(409,'客户目录由医院档案管理，请在医院工作台更新')
        with hospital_scope(workspace):
            yield
    else:
        token=_personal.set(True)
        try:
            yield
        finally:
            _personal.reset(token)
