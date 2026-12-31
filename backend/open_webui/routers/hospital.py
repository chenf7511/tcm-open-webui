from open_webui.utils.care_workspace import workspace_group, workspace_owner, workspace_model
import time
import unicodedata
import logging
from uuid import uuid4, uuid5
from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from open_webui.internal.db import get_async_session, get_async_db
from open_webui.models.access_grants import AccessGrant
from open_webui.models.chats import Chat, Chats
from open_webui.models.folders import Folder
from open_webui.models.hospital import Feedback, Resident, ResidentEvent, is_workspace_member
from open_webui.models.users import Users
from open_webui.utils.auth import get_verified_user

router = APIRouter()
log = logging.getLogger(__name__)


class NewResident(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    number: str = Field(default='', max_length=40)
    confirm_distinct: bool = False
    request_id: UUID | None = None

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


class RecycleAction(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    revision: int = Field(ge=1)
    number: str = Field(min_length=1, max_length=40)
    reason: str = Field(default='', max_length=500)


class PermanentDelete(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    revision: int = Field(ge=1)
    number: str = Field(min_length=1, max_length=40)
    confirmed: Literal[True]
    request_id: UUID


class EmptyRecycleBin(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    snapshot: str = Field(pattern=r'^[0-9a-f]{64}$')
    confirmation: Literal['清空回收站']
    request_id: UUID


def normalize_number(value: str) -> str:
    return unicodedata.normalize('NFKC', value).strip().upper()


async def member(request: Request, response: Response, user=Depends(get_verified_user)):
    from open_webui.utils.care_workspace import authorized_workspace, workspace_for_resident, hospital_scope
    response.headers['Cache-Control'] = 'private, no-store'
    requested = request.headers.get('X-Care-Hospital-ID') or request.query_params.get('hospital')
    resident_id = request.path_params.get('resident_id')
    if resident_id:
        workspace = await workspace_for_resident(user.id, resident_id)
        if requested and requested != workspace['id']:
            raise HTTPException(404, '档案不属于当前医院')
    else:
        workspace = await authorized_workspace(user.id, requested)
    with hospital_scope(workspace):
        yield user


def card(row: Resident) -> dict:
    return {'id': row.id, 'hospital_id': row.group_id, 'name': row.name, 'number': row.number, 'chat_id': row.chat_id,
            'revision': row.revision, 'deleted_at': row.deleted_at}


async def candidate_cards(db, rows):
    from open_webui.models.customer_care import CareState
    intake = dict((await db.execute(select(CareState.resident_id, CareState.intake).where(
        CareState.resident_id.in_([row.id for row in rows])))).all()) if rows else {}
    result = []
    for row in rows:
        fields = intake.get(row.id) or {}
        def value(key):
            item = fields.get(key)
            if not isinstance(item, dict) or item.get('state') not in (None, 'reported'):
                return ''
            raw = item.get('value')
            return raw.strip()[:80] if isinstance(raw, str) else ''
        sex = {'male': '男', 'female': '女', '男': '男', '女': '女'}.get(value('profile.sex'), '')
        birth = value('profile.birth_date')
        calendar = {'solar': '公历', 'lunar': '农历'}.get(value('profile.calendar_type'), '历法待核实')
        hints = [sex] if sex else []
        if birth:
            hints.append('出生日期：' + birth + '（' + calendar + '）')
        result.append({**card(row), 'identity_hint': ' · '.join(hints) or '身份资料尚未补充，请打开档案核对'})
    return result


async def allocate_number(db, resident_id):
    # A readable identifier is separate from person matching. Never open an
    # unrelated archive just because a generated identifier collided.
    for attempt in range(5):
        suffix = UUID(resident_id).hex[:12] if not attempt else uuid4().hex[:12]
        number = 'QY-' + suffix.upper()
        if not await db.scalar(select(Resident.id).where(
            Resident.group_id == workspace_group(), Resident.number == number)):
            return number
    raise HTTPException(503, '暂时无法分配档案编号，请稍后重试')


def feedback_card(row: Feedback) -> dict:
    return {'id': row.id, 'body': row.body, 'author': row.author_name, 'created_at': row.created_at}


async def get_resident(db: AsyncSession, resident_id: str, *, include_deleted: bool = False, lock: bool = False) -> Resident:
    if lock and db.bind.dialect.name == 'sqlite' and not db.in_transaction():
        await db.execute(text('BEGIN IMMEDIATE'))
    query = select(Resident).where(Resident.id == resident_id, Resident.group_id == workspace_group())
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, '未找到客户档案')
    if row.deleted_at is not None and not include_deleted:
        raise HTTPException(410, '档案已移入回收站，可在回收站恢复。')
    return row


@router.get('/residents')
async def list_residents(
    q: str = Query('', max_length=80), deleted: bool = False, include_total: bool = False,
    user=Depends(member), db=Depends(get_async_session),
):
    scope = (
        Resident.group_id == workspace_group(),
        Resident.deleted_at.is_not(None) if deleted else Resident.deleted_at.is_(None),
    )
    stmt = select(Resident).where(*scope)
    if q.strip():
        stmt = stmt.where(
            or_(Resident.name.contains(q.strip(), autoescape=True), Resident.number.contains(normalize_number(q), autoescape=True))
        )
    limit = 1000
    rows = (await db.scalars(stmt.order_by(Resident.updated_at.desc(), Resident.name, Resident.id).limit(limit))).all()
    records = [card(row) for row in rows]
    if not include_total:
        return records

    # Search narrows the rows, never the directory total. Reuse a complete unfiltered result.
    total = len(records)
    if q.strip() or total == limit:
        total = await db.scalar(select(func.count()).select_from(Resident).where(*scope))
    return {'records': records, 'total': total}


@router.post('/residents')
async def open_or_create(payload: NewResident, user=Depends(member), db=Depends(get_async_session)):
    from open_webui.models.care_workspace import HospitalWorkspace
    # Serialize name checks and creation within one institution. This also
    # stops two simultaneous numberless submissions both missing a new record.
    if db.bind.dialect.name == 'sqlite' and not db.in_transaction():
        await db.execute(text('BEGIN IMMEDIATE'))
    workspace = await db.scalar(select(HospitalWorkspace).where(
        HospitalWorkspace.id == workspace_group()).with_for_update())
    if not workspace:
        raise HTTPException(503, '当前机构暂不可用')
    resident_id = str(uuid5(UUID('cedd59dd-1b64-4b35-aaf5-7b9817e836bf'),
                           workspace_group() + ':' + str(payload.request_id))) if payload.request_id else str(uuid4())
    if payload.request_id:
        prior = await db.scalar(select(Resident).where(Resident.id == resident_id, Resident.group_id == workspace_group()))
        if prior:
            if prior.name != payload.name or (payload.number and prior.number != payload.number):
                raise HTTPException(409, '本次建档请求已有不同信息，请重新发起建档')
            return {'created': False, 'resident': card(prior)}
        from open_webui.models.customer_purge import PurgeReceipt
        if any(resident_id in ids for ids in (await db.scalars(select(PurgeReceipt.record_ids).where(
            PurgeReceipt.group_id == workspace_group()))).all()):
            raise HTTPException(410, '本次建档对应档案已彻底删除，请重新发起建档')
    same_number = select(Resident).where(Resident.group_id == workspace_group(), Resident.number == payload.number)
    existing = await db.scalar(same_number) if payload.number else None
    if existing:
        if existing.name != payload.name:
            return {'created': False, 'candidates': await candidate_cards(db, [existing]), 'match_reason': 'number_conflict'}
        return {'created': False, 'resident': card(existing)}
    candidates = (
        await db.scalars(
            select(Resident).where(Resident.group_id == workspace_group(), Resident.name == payload.name).limit(10)
        )
    ).all()
    if candidates and not payload.confirm_distinct:
        return {'created': False, 'candidates': await candidate_cards(db, candidates), 'match_reason': 'same_name'}

    await Chats.require_chat_creation_permission(user.id, db=db)
    owner = await Users.get_user_by_id(workspace_owner(), db=db)
    if not owner or owner.role != 'admin':
        raise HTTPException(503, '工作台尚未配置档案保管账号')

    now = int(time.time())
    folder_id, chat_id = [str(uuid4()) for _ in range(2)]
    number = payload.number or await allocate_number(db, resident_id)
    title = f'{payload.name} · {number}'
    # The general insert helpers each commit. The three records and the grants must be atomic here.
    db.add(Folder(
        id=folder_id, user_id=owner.id, name=title, data={'share_mode': 'continue'},
        meta={}, is_expanded=False, created_at=now, updated_at=now,
    ))
    db.add(Chat(
        id=chat_id, user_id=owner.id, title=title, folder_id=folder_id,
        chat={'id': chat_id, 'title': title, 'models': [workspace_model()] if workspace_model() else [],
              'params': {}, 'files': [], 'timestamp': now * 1000},
        meta={}, variables={}, created_at=now, updated_at=now,
    ))
    try:
        await db.flush()
        resident = Resident(
            id=resident_id, group_id=workspace_group(), number=number, name=payload.name,
            folder_id=folder_id, chat_id=chat_id, summary='', revision=1, updated_at=now, updated_by=user.id,
        )
        db.add(resident)
        from open_webui.models.care_queue import CareChatLane
        db.add(CareChatLane(resident_id=resident_id,active_request_id=None,fence=0,heartbeat=0))
        for permission in ('read', 'write'):
            db.add(AccessGrant(
                id=str(uuid4()), resource_type='folder', resource_id=folder_id,
                principal_type='group', principal_id=workspace_group(), permission=permission, created_at=now,
            ))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if not payload.number:
            raise HTTPException(409, '档案编号分配发生冲突，请重试本次建档') from None
        existing = await db.scalar(same_number)
        if existing is None:
            raise
        if existing.name != payload.name:
            return {'created': False, 'candidates': await candidate_cards(db, [existing]), 'match_reason': 'number_conflict'}
        return {'created': False, 'resident': card(existing)}
    return {'created': True, 'resident': card(resident)}


async def recycle_resident(request, resident_id, payload, user, restore):
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, include_deleted=True)
        chat_id = resident.chat_id
    async with Chats._chat_transaction(chat_id, allow_deleted_resident=True) as (db, chat):
        resident = await get_resident(db, resident_id, include_deleted=True)
        if normalize_number(payload.number) != resident.number:
            raise HTTPException(422, '客户编号不一致，请重新核对目标档案。')
        if (resident.deleted_at is None) == restore:
            return {'resident': card(resident), 'already_processed': True}
        if resident.revision != payload.revision:
            raise HTTPException(409, '档案已有更新，请读取最新版本后重新核对。')
        if not chat:
            raise HTTPException(409, '关联会话暂不可用，请联系管理员检查。')
        now = int(time.time())
        changed = await db.execute(update(Resident).where(
            Resident.id == resident_id, Resident.group_id == workspace_group(),
            Resident.revision == payload.revision,
        ).values(deleted_at=None if restore else now, deleted_by=None if restore else user.id,
                 revision=Resident.revision + 1, updated_at=now, updated_by=user.id))
        if changed.rowcount != 1:
            raise HTTPException(409, '档案已被其他成员处理，请刷新查看。')
        chat.archived, chat.updated_at = not restore, now
        db.add(ResidentEvent(
            id=str(uuid4()), resident_id=resident_id, action='restore' if restore else 'delete',
            actor_id=user.id, actor_name=user.name, reason=payload.reason,
            revision=payload.revision + 1, created_at=now,
        ))
        await db.flush()
        await db.refresh(resident)
        result = card(resident)
    if not restore:
        from open_webui.tasks import list_task_ids_by_item_id, stop_task

        for task_id in await list_task_ids_by_item_id(request.app.state.redis, chat_id):
            try:
                await stop_task(request.app.state.redis, task_id)
            except Exception as error:
                # Task cleanup may try one last write after the archive guard closes.
                if not isinstance(error, HTTPException) or error.status_code != 410:
                    log.warning('Task cancellation after customer deletion: %s', type(error).__name__)
    return {'resident': result, 'already_processed': False}


@router.delete('/residents/{resident_id}')
async def delete_resident(request: Request, resident_id: str, payload: RecycleAction, user=Depends(member)):
    return await recycle_resident(request, resident_id, payload, user, False)


@router.post('/residents/{resident_id}/restore')
async def restore_resident(request: Request, resident_id: str, payload: RecycleAction, user=Depends(member)):
    return await recycle_resident(request, resident_id, payload, user, True)


@router.get('/recycle-bin')
async def recycle_bin(user=Depends(member), db=Depends(get_async_session)):
    from open_webui.utils.customer_purge import trash_rows, trash_snapshot

    rows = await trash_rows(db)
    return {'records': [card(row) for row in rows], 'count': len(rows), 'snapshot': trash_snapshot(rows)}


@router.delete('/residents/{resident_id}/purge')
async def permanently_delete(request: Request, response: Response, resident_id: str,
                             payload: PermanentDelete, user=Depends(get_verified_user)):
    from open_webui.utils.customer_purge import purge_records
    from open_webui.utils.care_workspace import hospital_scope

    workspace = await purge_workspace(user.id, resident_id, str(payload.request_id),
        request.headers.get('X-Care-Hospital-ID') or request.query_params.get('hospital'))
    response.headers['Cache-Control'] = 'private, no-store'
    with hospital_scope(workspace):
        return await purge_records(user, str(payload.request_id), target={
            'id': resident_id, 'revision': payload.revision, 'number': normalize_number(payload.number),
        })


async def purge_workspace(user_id: str, resident_id: str, request_id: str, requested: str | None):
    """An exact retry may use its own receipt after the resident is gone.

    Current hospital access is always checked again. A receipt belonging to a
    different actor or target cannot grant access to that hospital or receipt.
    The purge transaction still verifies the complete original request binding.
    """
    from open_webui.models.customer_purge import PurgeReceipt
    from open_webui.utils.care_workspace import authorized_workspace

    async with get_async_db() as db:
        resident = await db.get(Resident, resident_id)
        if resident is not None:
            hospital_id = resident.group_id
        else:
            receipt = await db.get(PurgeReceipt, request_id)
            if (receipt is None or receipt.actor_id != user_id or not isinstance(receipt.record_ids, list)
                    or resident_id not in receipt.record_ids):
                raise HTTPException(404, '未找到客户档案或本人删除回执')
            hospital_id = receipt.group_id
    if requested and requested != hospital_id:
        raise HTTPException(404, '档案不属于当前医院')
    return await authorized_workspace(user_id, hospital_id)


@router.post('/recycle-bin/empty')
async def empty_recycle_bin(payload: EmptyRecycleBin, user=Depends(member)):
    from open_webui.utils.customer_purge import purge_records

    return await purge_records(user, str(payload.request_id), snapshot=payload.snapshot)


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
    await get_resident(db, resident_id, lock=True)
    result = await db.execute(
        update(Resident)
        .where(Resident.id == resident_id, Resident.group_id == workspace_group(), Resident.revision == payload.revision)
        .values(summary=payload.summary.strip(), revision=Resident.revision + 1,
                updated_at=int(time.time()), updated_by=user.id)
    )
    if result.rowcount != 1:
        raise HTTPException(409, '另一位成员已更新档案摘要，请查看最新版本后再保存')
    await db.commit()
    return {'summary': payload.summary.strip(), 'revision': payload.revision + 1}


@router.post('/residents/{resident_id}/feedback')
async def add_feedback(resident_id: str, payload: NewFeedback, user=Depends(member), db=Depends(get_async_session)):
    await get_resident(db, resident_id, lock=True)
    entry = Feedback(
        id=str(uuid4()), resident_id=resident_id, body=payload.body,
        author_id=user.id, author_name=user.name, created_at=int(time.time()),
    )
    db.add(entry)
    await db.commit()
    return feedback_card(entry)


from open_webui.routers.hospital_workspaces import router as workspace_router
router.include_router(workspace_router)
