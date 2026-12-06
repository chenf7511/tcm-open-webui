import time
from uuid import uuid4
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, update
from open_webui.internal.db import get_async_db
from open_webui.models.care_workspace import HospitalWorkspace, HospitalKnowledge, HospitalKnowledgeVersion
from open_webui.utils.auth import get_verified_user, get_admin_user
from open_webui.utils.care_workspace import available_workspaces, authorized_workspace, bootstrap_legacy, workspace_card

router = APIRouter()


async def can_publish(user,workspace):
    from open_webui.utils.care_platform import is_platform_admin,platform_configured
    return await is_platform_admin(user.id) or user.id in workspace['maintainer_ids'] or (
        user.role=='admin' and not await platform_configured())


@router.get('/workspaces')
async def workspaces(user=Depends(get_verified_user)):
    return await available_workspaces(user.id)


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id: str
    name: str = Field(min_length=1, max_length=100)
    owner_id: str
    model_id: str = ''
    maintainer_ids: list[str] = Field(default_factory=list, max_length=50)


@router.post('/workspaces')
async def create_workspace(payload: WorkspaceCreate, user=Depends(get_admin_user)):
    from open_webui.utils.care_platform import platform_configured
    if await platform_configured():raise HTTPException(409,'请在平台管理创建机构，保留版本核对及操作记录')
    from open_webui.models.groups import Group
    from open_webui.models.users import Users
    owner = await Users.get_user_by_id(payload.owner_id)
    if not owner or owner.role != 'admin':
        raise HTTPException(422, '请选择有效的档案保管管理员')
    async with get_async_db() as db:
        if not await db.get(Group, payload.group_id):
            raise HTTPException(404, '请先建立医院成员工作组')
        if await db.get(HospitalWorkspace, payload.group_id):
            raise HTTPException(409, '该工作组已开通医院工作空间')
        row = HospitalWorkspace(id=payload.group_id, name=payload.name.strip(), owner_id=payload.owner_id,
            model_id=payload.model_id, active=True, maintainer_ids=payload.maintainer_ids,
            knowledge_revision=1, created_at=int(time.time()))
        db.add(row)
        await db.commit()
        return workspace_card(row)


def knowledge_card(row):
    return {key: getattr(row,key) for key in ('id','hospital_id','title','body','kind','status','revision',
        'sources','conditions','author_id','author_name','confirmed_by','created_at','updated_at')}


class KnowledgeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=16000)
    kind: Literal['instruction','clinical','reference'] = 'instruction'
    conditions: str = Field(default='', max_length=2000)
    sources: list[dict] = Field(default_factory=list, max_length=12)


async def validate_sources(db, hospital_id, sources):
    from open_webui.utils.hospital_knowledge import sources_available
    for source in sources:
        if set(source)-{'resident_id','message_id','quote'} or not source.get('resident_id') or not source.get('message_id'):
            raise HTTPException(422, '知识来源必须指向本院具体档案和消息')
    if not await sources_available(db, hospital_id, sources):
        raise HTTPException(409, '来源不可用或引用原文已变化，请重新核对')


@router.get('/workspaces/{hospital_id}/knowledge')
async def knowledge(hospital_id: str, user=Depends(get_verified_user)):
    workspace = await authorized_workspace(user.id, hospital_id)
    async with get_async_db() as db:
        rows = (await db.scalars(select(HospitalKnowledge).where(HospitalKnowledge.hospital_id == hospital_id)
            .order_by(HospitalKnowledge.updated_at.desc(), HospitalKnowledge.id))).all()
        from open_webui.utils.hospital_knowledge import sources_available
        items = []
        for row in rows:
            card = knowledge_card(row)
            if not await sources_available(db, hospital_id, row.sources):
                card.update(body='来源暂不可用，恢复或核对原始档案后再使用。', sources=[], status='source_unavailable')
            items.append(card)
        return {'revision': workspace['knowledge_revision'], 'can_publish': await can_publish(user,workspace), 'items': items}


@router.post('/workspaces/{hospital_id}/knowledge')
async def propose_knowledge(hospital_id: str, payload: KnowledgeInput, user=Depends(get_verified_user)):
    await authorized_workspace(user.id, hospital_id)
    now = int(time.time())
    async with get_async_db() as db:
        await validate_sources(db, hospital_id, payload.sources)
        row = HospitalKnowledge(id=str(uuid4()), hospital_id=hospital_id, **payload.model_dump(), status='candidate',
            revision=1, author_id=user.id, author_name=user.name, confirmed_by=None, created_at=now, updated_at=now)
        db.add(row)
        await db.commit()
        return knowledge_card(row)


class KnowledgeChange(BaseModel):
    revision: int = Field(ge=1)
    action: Literal['publish','retire']
    confirmed: Literal[True]


@router.post('/workspaces/{hospital_id}/knowledge/{knowledge_id}/status')
async def change_knowledge(hospital_id: str, knowledge_id: str, payload: KnowledgeChange, user=Depends(get_verified_user)):
    workspace = await authorized_workspace(user.id, hospital_id)
    if not await can_publish(user,workspace):
        raise HTTPException(403, '请由医院知识维护人员确认本院适用范围')
    async with get_async_db() as db:
        row = await db.get(HospitalKnowledge, knowledge_id)
        if not row or row.hospital_id != hospital_id:
            raise HTTPException(404, '未找到院内经验')
        await validate_sources(db, hospital_id, row.sources)
        before = knowledge_card(row)
        status = 'active' if payload.action == 'publish' else 'retired'
        result = await db.execute(update(HospitalKnowledge).where(HospitalKnowledge.id == knowledge_id,
            HospitalKnowledge.revision == payload.revision).values(status=status, revision=payload.revision+1,
                confirmed_by=user.id, updated_at=int(time.time())))
        if result.rowcount != 1:
            raise HTTPException(409, '经验已更新，请读取最新版本')
        db.add(HospitalKnowledgeVersion(id=str(uuid4()), hospital_id=hospital_id, knowledge_id=knowledge_id,
            revision=payload.revision, document=before, actor_id=user.id, created_at=int(time.time())))
        await db.execute(update(HospitalWorkspace).where(HospitalWorkspace.id == hospital_id).values(
            knowledge_revision=HospitalWorkspace.knowledge_revision+1))
        await db.commit()
        return {'id': knowledge_id, 'status': status, 'revision': payload.revision+1}


@router.get('/workspaces/{hospital_id}/case-search')
async def case_search(hospital_id: str, q: str = Query(max_length=4000), user=Depends(get_verified_user)):
    from open_webui.utils.hospital_knowledge import search_hospital_cases
    return await search_hospital_cases(hospital_id, user.id, q)


class KnowledgeEdit(KnowledgeInput):
    expected_revision: int = Field(ge=1)


@router.put('/workspaces/{hospital_id}/knowledge/{knowledge_id}')
async def edit_knowledge(hospital_id: str, knowledge_id: str, payload: KnowledgeEdit, user=Depends(get_verified_user)):
    workspace = await authorized_workspace(user.id, hospital_id)
    async with get_async_db() as db:
        row = await db.get(HospitalKnowledge, knowledge_id)
        if not row or row.hospital_id != hospital_id:
            raise HTTPException(404, '未找到本院经验')
        maintainer = await can_publish(user,workspace)
        if not maintainer and (row.author_id != user.id or row.status != 'candidate'):
            raise HTTPException(403, '请由知识维护人员修订已生效的经验')
        await validate_sources(db, hospital_id, payload.sources)
        before = knowledge_card(row)
        values = payload.model_dump(exclude={'expected_revision'})
        result = await db.execute(update(HospitalKnowledge).where(HospitalKnowledge.id == row.id,
            HospitalKnowledge.revision == payload.expected_revision).values(**values, status='candidate',
                confirmed_by=None, revision=payload.expected_revision+1, updated_at=int(time.time())))
        if result.rowcount != 1:
            raise HTTPException(409, '这条经验已被其他成员更新，请读取最新版本')
        db.add(HospitalKnowledgeVersion(id=str(uuid4()), hospital_id=hospital_id, knowledge_id=row.id,
            revision=before['revision'], document=before, actor_id=user.id, created_at=int(time.time())))
        await db.execute(update(HospitalWorkspace).where(HospitalWorkspace.id == hospital_id).values(
            knowledge_revision=HospitalWorkspace.knowledge_revision+1))
        await db.commit()
        return {'id': knowledge_id, 'revision': payload.expected_revision+1, 'status': 'candidate'}


@router.get('/workspaces/{hospital_id}/knowledge/{knowledge_id}/versions')
async def knowledge_versions(hospital_id: str, knowledge_id: str, user=Depends(get_verified_user)):
    await authorized_workspace(user.id, hospital_id)
    from open_webui.utils.hospital_knowledge import sources_available
    async with get_async_db() as db:
        current = await db.get(HospitalKnowledge, knowledge_id)
        if not current or current.hospital_id != hospital_id:
            raise HTTPException(404, '未找到本院经验')
        rows = (await db.scalars(select(HospitalKnowledgeVersion).where(HospitalKnowledgeVersion.hospital_id == hospital_id,
            HospitalKnowledgeVersion.knowledge_id == knowledge_id).order_by(HospitalKnowledgeVersion.revision.desc()))).all()
        return [{'revision': row.revision, 'document': row.document, 'actor_id': row.actor_id, 'created_at': row.created_at}
            for row in rows if await sources_available(db, hospital_id, row.document.get('sources') or [])]
