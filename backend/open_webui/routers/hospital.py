import time
import unicodedata
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from open_webui.internal.db import get_async_session
from open_webui.models.access_grants import AccessGrant
from open_webui.models.chats import Chat, Chats
from open_webui.models.folders import Folder
from open_webui.models.hospital import Feedback, Resident, WORKSPACE_GROUP, WORKSPACE_MODEL, WORKSPACE_OWNER, is_workspace_member
from open_webui.models.users import Users
from open_webui.utils.auth import get_verified_user

router = APIRouter()


class NewResident(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    number: str = Field(min_length=1, max_length=40)
    confirm_distinct: bool = False

    @field_validator('number', mode='before')
    @classmethod
    def normalize_number(cls, value):
        return normalize_number(value) if isinstance(value, str) else value

    @field_validator('name', 'number')
    @classmethod
    def single_line(cls, value):
        if any(not c.isprintable() for c in value):
            raise ValueError('请使用单行文字')
        return value


class SummaryUpdate(BaseModel):
    summary: str = Field(max_length=6000)
    revision: int = Field(ge=1)


class NewFeedback(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    body: str = Field(min_length=1, max_length=10000)


def normalize_number(value: str) -> str:
    return unicodedata.normalize('NFKC', value).strip().upper()


async def member(response: Response, user=Depends(get_verified_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    if await is_workspace_member(user.id):
        return user
    raise HTTPException(404, '当前账号没有开通客户工作台')


def card(row: Resident) -> dict:
    return {'id': row.id, 'name': row.name, 'number': row.number, 'chat_id': row.chat_id}


def feedback_card(row: Feedback) -> dict:
    return {'id': row.id, 'body': row.body, 'author': row.author_name, 'created_at': row.created_at}


async def get_resident(db: AsyncSession, resident_id: str) -> Resident:
    row = await db.scalar(
        select(Resident).where(Resident.id == resident_id, Resident.group_id == WORKSPACE_GROUP)
    )
    if row is None:
        raise HTTPException(404, '未找到客户档案')
    return row


@router.get('/residents')
async def list_residents(q: str = Query('', max_length=80), user=Depends(member), db=Depends(get_async_session)):
    stmt = select(Resident).where(Resident.group_id == WORKSPACE_GROUP)
    if q.strip():
        stmt = stmt.where(
            or_(Resident.name.contains(q.strip(), autoescape=True), Resident.number.contains(normalize_number(q), autoescape=True))
        )
    # The directory resizes as the list grows. Search remains available above the recent list.
    rows = (await db.scalars(stmt.order_by(Resident.updated_at.desc(), Resident.name, Resident.id).limit(100))).all()
    return [card(row) for row in rows]


@router.post('/residents')
async def open_or_create(payload: NewResident, user=Depends(member), db=Depends(get_async_session)):
    same_number = select(Resident).where(Resident.group_id == WORKSPACE_GROUP, Resident.number == payload.number)
    existing = await db.scalar(same_number)
    if existing:
        return {'created': False, 'resident': card(existing)}
    candidates = (
        await db.scalars(
            select(Resident).where(Resident.group_id == WORKSPACE_GROUP, Resident.name == payload.name).limit(10)
        )
    ).all()
    if candidates and not payload.confirm_distinct:
        return {'created': False, 'candidates': [card(row) for row in candidates]}

    await Chats.require_chat_creation_permission(user.id)
    owner = await Users.get_user_by_id(WORKSPACE_OWNER)
    if not owner or owner.role != 'admin':
        raise HTTPException(503, '工作台尚未配置档案保管账号')

    now = int(time.time())
    resident_id, folder_id, chat_id = [str(uuid4()) for _ in range(3)]
    title = f'{payload.name} · {payload.number}'
    # The general insert helpers each commit. The three records and the grants must be atomic here.
    db.add(Folder(
        id=folder_id, user_id=owner.id, name=title, data={'share_mode': 'continue'},
        meta={}, is_expanded=False, created_at=now, updated_at=now,
    ))
    db.add(Chat(
        id=chat_id, user_id=owner.id, title=title, folder_id=folder_id,
        chat={'id': chat_id, 'title': title, 'models': [WORKSPACE_MODEL] if WORKSPACE_MODEL else [],
              'params': {}, 'files': [], 'timestamp': now * 1000},
        meta={}, variables={}, created_at=now, updated_at=now,
    ))
    try:
        await db.flush()
        resident = Resident(
            id=resident_id, group_id=WORKSPACE_GROUP, number=payload.number, name=payload.name,
            folder_id=folder_id, chat_id=chat_id, summary='', revision=1, updated_at=now, updated_by=user.id,
        )
        db.add(resident)
        for permission in ('read', 'write'):
            db.add(AccessGrant(
                id=str(uuid4()), resource_type='folder', resource_id=folder_id,
                principal_type='group', principal_id=WORKSPACE_GROUP, permission=permission, created_at=now,
            ))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(same_number)
        if existing is None:
            raise
        return {'created': False, 'resident': card(existing)}
    return {'created': True, 'resident': card(resident)}


@router.get('/residents/{resident_id}')
async def detail(resident_id: str, user=Depends(member), db=Depends(get_async_session)):
    row = await get_resident(db, resident_id)
    if await db.get(Chat, row.chat_id) is None:
        raise HTTPException(409, '主会话暂不可用，请联系管理员检查档案关联')
    feedback = (
        await db.scalars(
            select(Feedback).where(Feedback.resident_id == resident_id)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc()).limit(100)
        )
    ).all()
    return {**card(row), 'summary': row.summary, 'revision': row.revision,
            'feedback': [feedback_card(entry) for entry in feedback]}


@router.put('/residents/{resident_id}/summary')
async def update_summary(resident_id: str, payload: SummaryUpdate, user=Depends(member), db=Depends(get_async_session)):
    await get_resident(db, resident_id)
    result = await db.execute(
        update(Resident)
        .where(Resident.id == resident_id, Resident.group_id == WORKSPACE_GROUP, Resident.revision == payload.revision)
        .values(summary=payload.summary.strip(), revision=Resident.revision + 1,
                updated_at=int(time.time()), updated_by=user.id)
    )
    if result.rowcount != 1:
        raise HTTPException(409, '另一位成员已更新档案摘要，请查看最新版本后再保存')
    await db.commit()
    return {'summary': payload.summary.strip(), 'revision': payload.revision + 1}


@router.post('/residents/{resident_id}/feedback')
async def add_feedback(resident_id: str, payload: NewFeedback, user=Depends(member), db=Depends(get_async_session)):
    await get_resident(db, resident_id)
    entry = Feedback(
        id=str(uuid4()), resident_id=resident_id, body=payload.body,
        author_id=user.id, author_name=user.name, created_at=int(time.time()),
    )
    db.add(entry)
    await db.commit()
    return feedback_card(entry)
