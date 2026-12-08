from open_webui.utils.care_workspace import workspace_group, workspace_owner
import json
import asyncio
import time
from datetime import datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update, or_
from sqlalchemy.exc import IntegrityError

from open_webui.internal.db import get_async_db
from open_webui.models.customer_care import CareDocument, CareState, CareTask
from open_webui.models.chat_messages import ChatMessage, ChatMessages
from open_webui.models.hospital import Resident, is_workspace_member
from open_webui.utils.auth import get_admin_user
from open_webui.routers.hospital import get_resident, member
from open_webui.utils.care_workflow import load as workflow_records
from open_webui.utils.customer_care import (
    FIELD_KEYS, catalogue, digest, material_fingerprint, material_is_current, document_card, followup_candidates, generate_document, source_snapshot,
    start_conversation, task_card, collection_card, intake_progress_id,
    LEGACY_GROUP_IDS, SCREENING_IDS,
)

router = APIRouter()


async def diagnostic_access(resident_id, user):
    async with get_async_db() as db:
        resident = await db.get(Resident, resident_id)
        if not resident or not await is_workspace_member(user.id, resident.group_id):
            raise HTTPException(404, '未找到诊断记录')
        rows = (await db.scalars(select(ChatMessage.files).where(ChatMessage.chat_id == resident.chat_id))).all()
        files = {item['id'] for row in rows for item in row or [] if isinstance(item, dict) and item.get('id')}
    return files


@router.get('/{resident_id}/diagnostics')
async def diagnostics(resident_id: str, limit: int = Query(100, ge=1, le=1000),
                      before: float | None = None, user=Depends(get_admin_user)):
    from open_webui.utils.care_trace import enabled, has_storage, read_events
    files = await diagnostic_access(resident_id, user)
    entries = await asyncio.to_thread(read_events, resident_id, limit, before, files) if has_storage() else []
    return {'enabled': enabled(), 'records': entries, 'next_before': entries[-1]['created_at'] if len(entries) == limit else None}


@router.get('/{resident_id}/diagnostics/{trace_id}/{part}')
async def diagnostic_body(resident_id: str, trace_id: str, part: Literal['request', 'response', 'body'],
                          user=Depends(get_admin_user)):
    from open_webui.utils.care_trace import has_storage, read_events, read_blob
    files = await diagnostic_access(resident_id, user)
    entries = await asyncio.to_thread(read_events, resident_id, 100000, None, files) if has_storage() else []
    record = next((item for item in entries if item['id'] == trace_id), None)
    if record is None or not record.get(part):
        raise HTTPException(404, '未找到该段诊断正文')
    try:
        body = await asyncio.to_thread(read_blob, record[part]['sha256'])
    except (OSError, ValueError):
        raise HTTPException(409, '诊断正文无法通过完整性校验')
    return Response(body, media_type='application/octet-stream', headers={'Cache-Control': 'no-store',
                    'Content-Disposition': f'attachment; filename="{trace_id}-{part}.txt"'})


class Answer(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    value: str = Field(default='', max_length=3000)
    state: Literal['reported', 'unknown', 'deferred', 'not_applicable', 'unavailable', 'declined'] = 'reported'
    reason: str = Field(default='', max_length=1000)
    selected_options: list[str] | None = Field(default=None, max_length=16)


class IntakeUpdate(BaseModel):
    revision: int = Field(ge=1)
    answers: dict[str, Answer] = Field(max_length=80)
    group_id: str | None = None
    completed: bool | None = None


class Generate(BaseModel):
    kind: Literal['guidance', 'wellness', 'intake'] = 'guidance'
    retry: bool = False


class Adopt(BaseModel):
    body: str = Field(min_length=1, max_length=100000)
    reviewed: Literal[True]
    followup_at: datetime
    question: str = Field(min_length=1, max_length=1600)


class TaskAction(BaseModel):
    revision: int = Field(ge=1)
    action: Literal['respond', 'snooze', 'cancel']
    response: str = Field(default='', max_length=10000)
    next_at: datetime | None = None
    candidate_id: str | None = Field(default=None, max_length=80)


class RecordNote(BaseModel):
    body: str = Field(min_length=1, max_length=20000)
    reviewed: Literal[True]


def future(value):
    if value is None or value.tzinfo is None or value.timestamp() <= time.time():
        raise HTTPException(422, '请选择包含时区的未来跟进时间')
    return int(value.timestamp())


async def state_for(db, resident_id):
    row = await db.get(CareState, resident_id)
    if row is None:
        try:
            # A competing first reader may create this row. Keep the caller's
            # already loaded resident alive when that insert loses the race.
            async with db.begin_nested():
                db.add(CareState(resident_id=resident_id, intake={}, revision=1))
                await db.flush()
        except IntegrityError:
            pass
        await db.flush()
        row = await db.get(CareState, resident_id)
    return row


@router.get('/tasks')
async def team_tasks(user=Depends(member)):
    async with get_async_db() as db:
        rows = (await db.execute(
            select(CareTask, Resident).join(Resident, Resident.id == CareTask.resident_id)
            .where(Resident.group_id == workspace_group(), Resident.deleted_at.is_(None), CareTask.status == 'pending')
            .order_by(CareTask.due_at).limit(100)
        )).all()
        return [{'resident_id': resident.id, 'name': resident.name, 'number': resident.number,
                 **task_card(task)} for task, resident in rows]


@router.get('/{resident_id}')
async def read_care(resident_id: str, user=Depends(member)):
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, lock=True)
        state = await state_for(db, resident_id)
        # Interrupted background work is retryable after its bounded generation window.
        await db.execute(update(CareDocument).where(
            CareDocument.resident_id == resident_id, CareDocument.status == 'generating',
            CareDocument.source['queue_request_id'].as_string().is_(None),
            CareDocument.updated_at < int(time.time()) - 300,
        ).values(status='failed', body='本次整理已中断，可以重试。'))
        await db.commit()
        documents = (await db.scalars(select(CareDocument).where(
            CareDocument.resident_id == resident_id, CareDocument.kind.in_(['guidance', 'wellness', 'intake'])
        ).order_by(CareDocument.created_at.desc(), CareDocument.id.desc()).limit(30))).all()
        tasks = (await db.scalars(select(CareTask).where(CareTask.resident_id == resident_id)
                                  .order_by(CareTask.created_at.desc(), CareTask.id.desc()).limit(50))).all()
        active = await db.get(CareDocument, state.active_plan_id) if state.active_plan_id else None
        has_history = bool(await db.scalar(select(ChatMessage.id).where(
            ChatMessage.chat_id == resident.chat_id, ChatMessage.role == 'user'
        ).limit(1)))
        source = await source_snapshot(resident, user.id)
        fingerprint = material_fingerprint(source)
        latest_note = await db.scalar(select(CareDocument).where(
            CareDocument.resident_id == resident_id, CareDocument.kind == 'intake',
            CareDocument.adopted_at.is_not(None),
        ).order_by(CareDocument.adopted_at.desc(), CareDocument.id.desc()).limit(1))
        progress = await db.get(CareDocument, intake_progress_id(resident_id))
        candidates = await followup_candidates(resident, tasks, user)
        return {
            'revision': state.revision, 'intake': state.intake, 'catalogue': catalogue(),
            'client': source['client'], 'collection': collection_card(progress),
            'active_plan_id': state.active_plan_id,
            'active_plan': document_card(active) if active else None,
            'workflow_state': await workflow_records(db, resident_id),
            'has_context': bool(state.intake or resident.summary or has_history or source.get('legacy_sources')),
            'has_legacy_sources': bool(source.get('legacy_sources')), 'has_live_conversation': has_history,
            'documents': [document_card(row) for row in documents],
            'tasks': [task_card(row) for row in tasks], 'server_time': int(time.time()),
            'followup_candidates': candidates,
            'current_guidance_id': next((row.id for row in documents
                                         if row.kind == 'guidance' and row.source.get('material_digest',row.input_digest) == fingerprint), None),
            'has_unrecorded_conversation': has_history and (not latest_note or
                latest_note.source.get('conversation_digest') != source['conversation_digest']),
            'needs_plan_review': bool(active and (
                active.source.get('conversation_digest') != source['conversation_digest'] or
                active.source.get('intake_revision', 0) + 1 != state.revision or
                active.source.get('summary_revision') != resident.revision)),
        }


@router.post('/{resident_id}/start')
async def begin_conversation(resident_id: str, user=Depends(member)):
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id)
    return await start_conversation(resident)


@router.put('/{resident_id}/intake')
async def save_intake(resident_id: str, payload: IntakeUpdate, user=Depends(member)):
    if not set(payload.answers) <= FIELD_KEYS:
        raise HTTPException(422, '包含未识别的采集项目')
    if payload.group_id and payload.group_id not in ({group['id'] for group in catalogue()['groups']} | LEGACY_GROUP_IDS):
        raise HTTPException(422, '未找到该采集分组')
    for key, answer in payload.answers.items():
        if answer.selected_options is not None and (key != 'risk_screening' or not set(answer.selected_options) <= SCREENING_IDS):
            raise HTTPException(422, '包含未识别的重点情况选项')
    async with get_async_db() as db:
        await get_resident(db, resident_id, lock=True)
        state = await state_for(db, resident_id)
        previous = dict(state.intake)
        now = int(time.time())
        answers = {
            key: {**answer.model_dump(exclude_none=True), 'recorded_by': user.name, 'recorded_by_user_id': user.id, 'recorded_at': now,
                  'source': 'team_report', 'confirmed': False}
            for key, answer in payload.answers.items()
            if answer.state != 'reported' or answer.value
        }
        cleared = [key for key, answer in payload.answers.items() if answer.state == 'reported' and not answer.value]
        revised = {**{key: value for key, value in previous.items() if key not in cleared}, **answers}
        changed = await db.execute(update(CareState).where(
            CareState.resident_id == resident_id, CareState.revision == payload.revision
        ).values(intake=revised, revision=CareState.revision + 1))
        if changed.rowcount != 1:
            raise HTTPException(409, '另一位成员已更新档案，请读取最新版本后再保存。当前输入仍保留。')
        db.add(CareDocument(
            id=str(uuid4()), resident_id=resident_id, kind='intake_record',
            input_digest=str(payload.revision), source={'previous_intake': previous, 'cleared_fields': cleared,
                                                      'group_id': payload.group_id, 'completed': payload.completed},
            status='ready', body=json.dumps(answers, ensure_ascii=False),
            author_id=user.id, author_name=user.name, created_at=now, updated_at=now,
        ))
        progress = await db.get(CareDocument, intake_progress_id(resident_id))
        if payload.group_id is not None or payload.completed is not None:
            if progress is None:
                progress = CareDocument(id=intake_progress_id(resident_id), resident_id=resident_id,
                                        kind='intake_progress', input_digest='first-stage-v1', source={},
                                        status='ready', body='', author_id=user.id, author_name=user.name,
                                        created_at=now, updated_at=now)
                db.add(progress)
            progress.source = {**progress.source, 'group_id': payload.group_id or progress.source.get('group_id', 'basics'),
                               'completed': payload.completed if payload.completed is not None else progress.source.get('completed', False),
                               'saved_by': user.name, 'saved_at': now}
            progress.updated_at = now
        await db.commit()
        collection = collection_card(progress)
    return {'revision': payload.revision + 1, 'intake': revised, 'collection': collection}


@router.post('/{resident_id}/documents')
async def prepare_document(
    request: Request, resident_id: str, payload: Generate, background_tasks: BackgroundTasks, user=Depends(member),
):
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, lock=True)
        state = await state_for(db, resident_id)
        risk = state.intake.get('risk_screening', {})
        if payload.kind == 'wellness' and risk.get('state') == 'reported' and risk.get('selected_options'):
            raise HTTPException(409, '当前记录有需优先处理的情况，请先由医护人员核实处置并更新记录，再生成康养方案。')
        source = await source_snapshot(resident, user.id)
        fingerprint = material_fingerprint(source)
        query = select(CareDocument).where(
            CareDocument.resident_id == resident_id, CareDocument.kind == payload.kind,
            or_(CareDocument.input_digest == fingerprint, CareDocument.source['material_digest'].as_string() == fingerprint),
        )
        existing = await db.scalar(query)
        now = int(time.time())
        if existing:
            if existing.status != 'failed' or not payload.retry:
                await db.commit()
                return document_card(existing)
            changed = await db.execute(update(CareDocument).where(
                CareDocument.id == existing.id, CareDocument.status == 'failed'
            ).values(status='generating', body='', updated_at=now))
            if changed.rowcount:
                from open_webui.utils.care_queue import enqueue_document
                await enqueue_document(resident_id, existing.id, user, db=db)
            await db.commit()
            await db.refresh(existing)
            return document_card(existing)
        document = CareDocument(
            id=str(uuid4()), resident_id=resident_id, kind=payload.kind, input_digest=fingerprint,
            source=source, status='generating', body='', author_id=user.id, author_name=user.name,
            created_at=now, updated_at=now,
        )
        db.add(document)
        try:
            await db.flush()
            from open_webui.utils.care_queue import enqueue_document
            await enqueue_document(resident_id, document.id, user, db=db)
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return document_card(await db.scalar(query))
        return document_card(document)


@router.post('/{resident_id}/documents/{document_id}/adopt')
async def adopt_plan(resident_id: str, document_id: str, payload: Adopt, user=Depends(member)):
    due_at = future(payload.followup_at)
    if not payload.body.strip() or not payload.question.strip():
        raise HTTPException(422, '请填写方案正文和跟进问题')
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, lock=True)
        state = await state_for(db, resident_id)
        document = await db.scalar(select(CareDocument).where(
            CareDocument.id == document_id, CareDocument.resident_id == resident_id,
            CareDocument.kind == 'wellness', CareDocument.status == 'ready',
        ))
        if not document:
            raise HTTPException(404, '未找到可采用的方案草稿')
        if document.adopted_at:
            return {'id': document.id, 'already_adopted': True}
        current=await source_snapshot(resident,user.id)
        if not material_is_current(document.source,current,document.input_digest):
            raise HTTPException(409, '档案或对话已有更新，请根据最新信息重新生成方案。')
        changed = await db.execute(update(CareState).where(
            CareState.resident_id == resident_id, CareState.revision == state.revision
        ).values(active_plan_id=document.id, revision=CareState.revision + 1))
        if changed.rowcount != 1:
            raise HTTPException(409, '另一位成员已更新方案，请刷新查看。')
        now = int(time.time())
        document.adopted_body = payload.body
        document.adopted_at, document.adopted_by = now, user.name
        document.adopted_by_user_id = user.id
        # A replacement plan supersedes only outstanding tasks, keeping recorded responses intact.
        await db.execute(update(CareTask).where(
            CareTask.resident_id == resident_id, CareTask.status == 'pending'
        ).values(status='cancelled', revision=CareTask.revision + 1, updated_at=now))
        db.add(CareTask(
            id=str(uuid4()), resident_id=resident_id, plan_id=document.id, question=payload.question.strip(),
            due_at=due_at, status='pending', revision=1, author_id=user.id, author_name=user.name,
            created_at=now, updated_at=now,
        ))
        await db.commit()
    return {'id': document_id, 'already_adopted': False}


@router.post('/{resident_id}/documents/{document_id}/record')
async def record_note(resident_id: str, document_id: str, payload: RecordNote, user=Depends(member)):
    if not payload.body.strip():
        raise HTTPException(422, '请核对并填写本次记录')
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, lock=True)
        state = await state_for(db, resident_id)
        document = await db.scalar(select(CareDocument).where(
            CareDocument.id == document_id, CareDocument.resident_id == resident_id,
            CareDocument.kind == 'intake', CareDocument.status == 'ready',
        ))
        if not document:
            raise HTTPException(404, '未找到可核对的记录草稿')
        if document.adopted_at:
            return {'id': document.id, 'already_recorded': True}
        current=await source_snapshot(resident,user.id)
        if not material_is_current(document.source,current,document.input_digest):
            raise HTTPException(409, '档案或对话已有更新，请根据最新资料重新整理。当前输入仍保留。')
        changed = await db.execute(update(CareState).where(
            CareState.resident_id == resident_id, CareState.revision == state.revision
        ).values(revision=CareState.revision + 1))
        if changed.rowcount != 1:
            raise HTTPException(409, '另一位成员已更新记录，请刷新后重新核对。当前输入仍保留。')
        document.adopted_body = payload.body
        document.adopted_at, document.adopted_by = int(time.time()), user.name
        document.adopted_by_user_id = user.id
        await db.commit()
    return {'id': document_id, 'already_recorded': False}


@router.post('/{resident_id}/tasks/{task_id}')
async def act_on_task(resident_id: str, task_id: str, payload: TaskAction, user=Depends(member)):
    next_at = future(payload.next_at) if payload.next_at else None
    if payload.action == 'snooze' and not next_at:
        raise HTTPException(422, '请选择下次提醒时间')
    if payload.action == 'respond' and not payload.response.strip():
        raise HTTPException(422, '请记录实际执行、变化或遇到的困难')
    async with get_async_db() as db:
        resident = await get_resident(db, resident_id, lock=True)
        task = await db.scalar(select(CareTask).where(
            CareTask.id == task_id, CareTask.resident_id == resident_id
        ))
        if not task:
            raise HTTPException(404, '未找到跟进事项')
        candidate = None
        if payload.candidate_id:
            candidate = await db.scalar(select(CareDocument).where(
                CareDocument.id == payload.candidate_id, CareDocument.resident_id == resident_id,
                CareDocument.kind == 'followup_candidate', CareDocument.status == 'proposed',
            ))
            if (not candidate or payload.action != 'respond' or candidate.source.get('task_id') != task.id
                    or candidate.source.get('task_revision') != task.revision):
                raise HTTPException(409, '这段回复或跟进事项已有更新，请刷新后重新核对。')
            originals = candidate.source['messages']
            current = await ChatMessages.get_messages_map_by_message_ids(
                resident.chat_id, [message['id'] for message in originals], db=db
            )
            if any(current.get(message['id'], {}).get('content') != message['content'] for message in originals):
                raise HTTPException(409, '引用的聊天原文已修改或删除，请刷新后重新核对。')
        now = int(time.time())
        values = {'updated_at': now, 'revision': CareTask.revision + 1}
        if payload.action == 'snooze':
            values.update(due_at=next_at, announced_at=None)
        else:
            values.update(status='completed' if payload.action == 'respond' else 'cancelled',
                          response={'body': payload.response, 'author': user.name, 'actor_id': user.id, 'recorded_at': now,
                                    'recording_event': 'response_saved' if payload.action == 'respond' else 'task_cancelled',
                                    'source': 'team_report', 'causal_claim': 'not_established'})
        if candidate:
            values['response'].update(
                source='conversation_confirmed', candidate_id=candidate.id,
                source_messages=candidate.source['messages'],
                edited=payload.response != candidate.body,
            )
        changed = await db.execute(update(CareTask).where(
            CareTask.id == task.id, CareTask.status == 'pending', CareTask.revision == payload.revision
        ).values(**values))
        if changed.rowcount != 1:
            raise HTTPException(409, '该事项已被其他成员处理，请刷新查看。当前输入仍保留。')
        if candidate:
            accepted = await db.execute(update(CareDocument).where(
                CareDocument.id == candidate.id, CareDocument.status == 'proposed'
            ).values(status='accepted', updated_at=now))
            if accepted.rowcount != 1:
                raise HTTPException(409, '这段回复已被其他成员处理，请刷新查看。')
        await db.execute(update(CareState).where(CareState.resident_id == resident_id)
                         .values(revision=CareState.revision + 1))
        if payload.action == 'respond' and next_at:
            db.add(CareTask(
                id=str(uuid4()), resident_id=resident_id, plan_id=task.plan_id, question=task.question,
                due_at=next_at, status='pending', revision=1, author_id=user.id, author_name=user.name,
                created_at=now, updated_at=now,
            ))
        await db.commit()
    return {'saved': True}


@router.post('/{resident_id}/candidates/{candidate_id}/dismiss')
async def dismiss_candidate(resident_id: str, candidate_id: str, user=Depends(member)):
    async with get_async_db() as db:
        await get_resident(db, resident_id, lock=True)
        candidate = await db.scalar(select(CareDocument).where(
            CareDocument.id == candidate_id, CareDocument.resident_id == resident_id,
            CareDocument.kind == 'followup_candidate',
        ))
        if not candidate:
            raise HTTPException(404, '未找到这段待核对的回复')
        if candidate.status == 'accepted':
            raise HTTPException(409, '这段回复已记录为跟进反馈')
        if candidate.status == 'dismissed':
            return {'dismissed': True}
        changed = await db.execute(update(CareDocument).where(
            CareDocument.id == candidate.id, CareDocument.status == 'proposed'
        ).values(status='dismissed', updated_at=int(time.time())))
        if changed.rowcount != 1:
            raise HTTPException(409, '这段回复已被其他成员处理，请刷新查看。')
        await db.commit()
    return {'dismissed': True}
