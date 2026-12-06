import time
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from open_webui.internal.db import get_async_db
from open_webui.models.care_expert import CareExpertTarget, CareExpertRequest, CareExpertVersion
from open_webui.routers.hospital import member, get_resident
from open_webui.utils.auth import get_verified_user, get_admin_user
from open_webui.utils.care_workspace import authorized_workspace
from open_webui.utils.care_expert import create_review, card, version_card, load_review

router = APIRouter()


class TargetInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: str
    name: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, max_length=8)


@router.get('/workspaces/{hospital_id}/experts')
async def targets(hospital_id: str, user=Depends(get_verified_user)):
    await authorized_workspace(user.id, hospital_id)
    async with get_async_db() as db:
        rows = (await db.scalars(select(CareExpertTarget).where(CareExpertTarget.hospital_id == hospital_id,
            CareExpertTarget.active.is_(True)).order_by(CareExpertTarget.name))).all()
        return [{'id': row.id, 'name': row.name, 'aliases': row.aliases} for row in rows]


@router.post('/workspaces/{hospital_id}/experts')
async def register_target(hospital_id: str, payload: TargetInput, user=Depends(get_admin_user)):
    from open_webui.utils.care_platform import platform_configured
    if await platform_configured():raise HTTPException(409,'请在平台管理分配专家权限，保留版本核对及操作记录')
    await authorized_workspace(user.id, hospital_id)
    await authorized_workspace(payload.user_id, hospital_id)
    from open_webui.models.users import Users
    target_user = await Users.get_user_by_id(payload.user_id)
    if not target_user or target_user.role not in ('admin', 'user'):
        raise HTTPException(422, '请选择有效专家账号')
    async with get_async_db() as db:
        existing = await db.scalar(select(CareExpertTarget).where(CareExpertTarget.hospital_id == hospital_id,
            CareExpertTarget.user_id == payload.user_id))
        if existing:
            existing.name, existing.aliases, existing.active = payload.name, payload.aliases, True
        else:
            existing = CareExpertTarget(id=str(uuid4()), hospital_id=hospital_id, **payload.model_dump(), active=True)
            db.add(existing)
        await db.commit()
        return {'id': existing.id, 'name': existing.name, 'aliases': existing.aliases}


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target_id: str
    question: str = Field(min_length=1, max_length=4000)
    include_assistant_messages: bool = False
    command_id: UUID


@router.post('/care/{resident_id}/expert-reviews')
async def request_review(resident_id: str, payload: ReviewInput, user=Depends(member)):
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id)
    return await create_review(resident, payload.target_id, payload.question, payload.include_assistant_messages,
        str(payload.command_id), user)


@router.get('/care/{resident_id}/expert-reviews')
async def reviews(resident_id: str, user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db, resident_id)
        rows = (await db.scalars(select(CareExpertRequest).where(CareExpertRequest.resident_id == resident_id)
            .order_by(CareExpertRequest.created_at.desc()))).all()
        result = []
        for row in rows:
            versions = (await db.scalars(select(CareExpertVersion).where(CareExpertVersion.request_id == row.id)
                .order_by(CareExpertVersion.version))).all()
            # Unsent expert drafts remain private to the assigned expert.
            result.append({**card(row), 'versions': [version_card(item) for item in versions
                if item.delivered_at or row.reviewer_id == user.id]})
        return result


class ReviewAction(BaseModel):
    expected_revision: int = Field(ge=1)
    action: Literal['cancel', 'match', 'mismatch', 'use', 'decline']
    version: int | None = Field(default=None, ge=1)
    note: str = Field(default='', max_length=4000)


@router.post('/care/{resident_id}/expert-reviews/{review_id}')
async def review_action(resident_id: str, review_id: str, payload: ReviewAction, user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db, resident_id, lock=True)
        row, resident = await load_review(db, review_id, user, lock=True)
        if row.resident_id != resident_id:
            raise HTTPException(404, '未找到此档案的复核请求')
        if row.revision != payload.expected_revision:
            raise HTTPException(409, '这条复核记录已由其他成员更新，请读取最新版本；当前输入仍保留')
        if payload.action == 'cancel':
            if row.status == 'delivered':
                raise HTTPException(409, '意见已回传，可记录不采用及原因')
            if row.requester_id != user.id and user.role != 'admin':
                raise HTTPException(403, '请由发起人撤销复核')
            row.status = 'cancelled'
        else:
            opinion = await db.scalar(select(CareExpertVersion).where(CareExpertVersion.request_id == row.id,
                CareExpertVersion.version == payload.version, CareExpertVersion.delivered_at.is_not(None)))
            if not opinion:
                raise HTTPException(404, '未找到已回传的意见版本')
            if payload.action in ('match', 'mismatch'):
                opinion.comparison = 'matched' if payload.action == 'match' else 'mismatch'
                opinion.compared_by = user.id
            else:
                if not payload.note.strip():
                    raise HTTPException(422, '请简要记录临床采用范围或不采用原因')
                opinion.clinical_use = 'selected' if payload.action == 'use' else 'declined'
                opinion.clinical_note = payload.note
                opinion.clinical_actor = user.id
        row.updated_at = int(time.time())
        row.revision += 1
        from open_webui.models.hospital import ResidentEvent
        import json
        db.add(ResidentEvent(id=str(uuid4()), resident_id=resident_id, action='expert_' + payload.action,
            actor_id=user.id, actor_name=user.name, reason=json.dumps({'review_id': review_id,
                'version': payload.version, 'note': payload.note},ensure_ascii=False),
            revision=resident.revision, created_at=int(time.time())))
        from open_webui.utils.care_outbox import add_event
        add_event(db, resident.chat_id)
        await db.commit()
        return card(row)
