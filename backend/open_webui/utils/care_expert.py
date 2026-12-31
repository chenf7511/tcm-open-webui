"""Preserve the local snapshot and exact opinion. External reads receive a text-only view."""
import asyncio
from open_webui.utils.care_privacy import Projection, MEDIA
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4, uuid5, NAMESPACE_URL
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from open_webui.internal.db import get_async_db
from open_webui.models.care_expert import CareExpertRequest, CareExpertVersion, CareExpertTarget
from open_webui.models.care_queue import CareChatLane, CareChatRequest
from open_webui.models.hospital import Resident
from open_webui.utils.care_workspace import authorized_workspace, available_workspaces


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def snapshot_root():
    from open_webui.env import DATA_DIR
    return Path(DATA_DIR) / 'care_expert_snapshots'


def card(row):
    return {key: getattr(row, key) for key in ('id', 'hospital_id', 'resident_id', 'target_id', 'reviewer_id',
        'requester_name', 'question', 'snapshot_digest', 'status', 'revision', 'delivered_version', 'created_at', 'updated_at')}


def version_card(row, *, include_body=True):
    result = {key: getattr(row, key) for key in ('id', 'request_id', 'version', 'body_digest', 'author_id',
        'created_at', 'confirmed_at', 'delivered_at', 'delivery_request_id', 'comparison', 'clinical_use', 'clinical_note', 'clinical_actor')}
    if include_body:
        result['body'] = row.body
    return result


async def load_review(db, identifier, user, *, expert=False, lock=False):
    row = await db.get(CareExpertRequest, identifier, with_for_update=lock)
    if not row:
        raise HTTPException(404, '未找到专家复核请求')
    await authorized_workspace(user.id, row.hospital_id)
    resident = await db.get(Resident, row.resident_id)
    if not resident or resident.deleted_at is not None:
        raise HTTPException(410, '原档案已删除，复核暂停')
    target = await db.get(CareExpertTarget, row.target_id)
    if expert and (row.reviewer_id != user.id or not target or not target.active or target.user_id != user.id):
        raise HTTPException(403, '此请求未分配给当前专家账号')
    if expert and row.status == 'cancelled':
        raise HTTPException(410, '医院已撤销该次复核请求')
    return row, resident


async def freeze_snapshot(resident, user, identifier, include_assistant):
    from open_webui.models.chats import Chats
    from open_webui.models.customer_care import CareState, CareDocument, CareTask
    from open_webui.models.files import Files
    from open_webui.models.users import Users
    from open_webui.storage.provider import Storage
    from open_webui.utils.access_control.files import has_access_to_file
    from open_webui.utils.customer_care import conversation_branch
    from open_webui.utils.care_workflow import clinical_source
    chat = await Chats.get_chat_by_id(resident.chat_id)
    if not chat or not await Chats.has_chat_access(resident.chat_id, user):
        raise HTTPException(404, '未找到可提交的档案会话')
    branch = conversation_branch(chat)
    async with get_async_db() as db:
        unfinished=(await db.scalars(select(CareChatRequest.id).where(CareChatRequest.resident_id==resident.id,
            CareChatRequest.status.not_in(('completed','failed','cancelled'))))).all()
    if include_assistant and unfinished:
        raise HTTPException(409,'本档案还有未完成的请求，请结束后再提交；也可取消勾选智能体回复，仅送审已保存的原始资料')
    authors = {item.id: item.name for item in await Users.get_users_by_user_ids(list({
        item.get('user_id') for item in branch if item.get('user_id')}))}
    from open_webui.utils.care_context_budget import original_chat_payload
    messages = [{**original_chat_payload(item), 'source_author_name': authors.get(item.get('user_id'), ''),
        'source_type': 'human_report' if item.get('role') == 'user' else 'assistant_or_expert_output_not_patient_fact'}
        for item in branch if include_assistant or item.get('role') == 'user']
    async with get_async_db() as db:
        state = await db.get(CareState, resident.id)
        documents = (await db.scalars(select(CareDocument).where(CareDocument.resident_id == resident.id,
            CareDocument.kind.in_(('intake', 'wellness')), CareDocument.status.in_(('ready', 'adopted')))
            .order_by(CareDocument.created_at))).all()
        records = [{**{key: clinical_source(item.source) if key == 'source' else getattr(item, key)
            for key in ('id', 'kind', 'body', 'source', 'status',
            'adopted_body', 'adopted_by', 'adopted_at', 'created_at', 'author_id', 'author_name')},
            **({'adopted_by_user_id': item.adopted_by_user_id}
               if getattr(item, 'adopted_by_user_id', None) else {})} for item in documents]
        followups = (await db.scalars(select(CareTask).where(CareTask.resident_id == resident.id)
            .order_by(CareTask.created_at, CareTask.id))).all()
        followup_records = [{key: getattr(item, key) for key in ('id', 'plan_id', 'question', 'due_at',
            'status', 'response', 'author_id', 'author_name', 'created_at', 'updated_at', 'revision')}
            for item in followups]
    sections = {
        'archive': {'id': resident.id, 'name': resident.name, 'number': resident.number, 'hospital_id': resident.group_id,
            'summary': resident.summary, 'summary_revision': resident.revision, 'reported_intake': state.intake if state else {},
            'intake_revision': state.revision if state else None,
            'recorded_followups': followup_records,
            'followup_boundary': '任务状态表示跟进记录状态；已回复不证明干预已实施、有效或因果成立。'},
        'conversation': messages, 'documents': records,
    }
    from open_webui.models.care_legacy import CareLegacyArchive
    async with get_async_db() as db:
        historical = (await db.scalars(select(CareLegacyArchive).where(CareLegacyArchive.resident_id == resident.id))).all()
        sections['legacy_clinical_sources'] = [{'source_case_id': item.source_case_id, 'source_revision': item.source_revision,
            'source_digest': item.source_digest, 'source_updated_at': item.source_updated_at, 'sections': item.sections} for item in historical]
    attachments = {}
    for attachment in (chat.chat or {}).get('files') or []:
        if isinstance(attachment, dict) and attachment.get('id'):
            attachments[attachment['id']] = attachment
    for item in branch:
        for attachment in item.get('files') or []:
            if isinstance(attachment, dict) and attachment.get('id'):
                attachments[attachment['id']] = attachment
    frozen = []
    folder = snapshot_root() / resident.id / identifier
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    for file_id in attachments:
        if not await has_access_to_file(file_id, 'read', user):
            raise HTTPException(409, '部分附件已不可访问，请核对后提交')
        file = await Files.get_file_by_id(file_id)
        if not file:
            raise HTTPException(409, '部分附件已删除，请核对后提交')
        entry = {'id': file_id, 'name': file.filename, 'extracted': file.data or {}, 'metadata': file.meta or {},
            'original_available': False}
        if (file.meta or {}).get('legacy_active') is False:
            entry['original_error']='原系统已撤回此附件；保留历史引用线索，不作为当前复核依据'
            frozen.append(entry)
            continue
        if file.path:
            try:
                local = await asyncio.to_thread(Storage.get_file, file.path)
                raw = await asyncio.to_thread(Path(local).read_bytes)
                # A full copy, never a silent excerpt. Large originals remain in
                # their protected source storage and are reported unavailable.
                if len(raw) > 30 * 1024 * 1024:
                    raise HTTPException(413, '单份复核附件超过30MB，请先拆分后提交')
                name = sha(raw) + '.source'
                await asyncio.to_thread((folder / name).write_bytes, raw)
                (folder / name).chmod(0o600)
                entry.update(original_available=True, sha256=sha(raw), bytes=len(raw), snapshot_file=name)
            except HTTPException:
                raise
            except (OSError, ValueError):
                entry['original_error'] = '原件暂不可读；仅有提取结果不代表已查看原件'
        frozen.append(entry)
    sections['attachments'] = frozen
    return {'schema': 'care-expert-source-v1', 'captured_at': int(time.time()),
        'unfinished_request_ids_at_capture':unfinished,
        'includes_assistant_messages': include_assistant, 'source_current_message_id': chat.chat.get('history', {}).get('currentId'),
        'sections': sections}


async def create_review(resident, target_id, question, include_assistant, command_id, user):
    identifier = str(uuid5(NAMESPACE_URL, 'care-review:' + user.id + ':' + command_id))
    async with get_async_db() as db:
        prior = await db.get(CareExpertRequest, identifier)
        if prior:
            if prior.resident_id != resident.id or prior.target_id != target_id or prior.question != question or prior.snapshot.get('includes_assistant_messages') != include_assistant:
                raise HTTPException(409, '该请求编号已用于其他复核内容')
            return card(prior)
        target = await db.get(CareExpertTarget, target_id)
        if not target or target.hospital_id != resident.group_id or not target.active:
            raise HTTPException(404, '该医院尚未开通所选专家')
        await authorized_workspace(target.user_id, resident.group_id)
        reviewer_id = target.user_id
    packet = await freeze_snapshot(resident, user, identifier, include_assistant)
    now = int(time.time())
    async with get_async_db() as db:
        current = await db.get(Resident, resident.id)
        if not current or current.deleted_at is not None or current.group_id != resident.group_id:
            raise HTTPException(409, '档案状态已变化，请重新提交')
        row = CareExpertRequest(id=identifier, hospital_id=resident.group_id, resident_id=resident.id, target_id=target_id,
            reviewer_id=reviewer_id, requester_id=user.id, requester_name=user.name, question=question,
            snapshot=packet, snapshot_digest=sha(canonical(packet)), status='pending', revision=1,
            delivered_version=0, created_at=now, updated_at=now)
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            prior = await db.get(CareExpertRequest, identifier)
            if not prior or prior.resident_id != resident.id or prior.target_id != target_id or prior.question != question or prior.snapshot.get('includes_assistant_messages') != include_assistant:
                raise HTTPException(409, '该请求编号已用于其他复核内容')
            return card(prior)
        return card(row)


async def pending_reviews(user, cursor='', limit=25, include_delivered=False):
    hospital_ids = [item['id'] for item in await available_workspaces(user.id)]
    async with get_async_db() as db:
        stmt = select(CareExpertRequest, Resident).join(Resident, Resident.id == CareExpertRequest.resident_id).join(
            CareExpertTarget, CareExpertTarget.id == CareExpertRequest.target_id).where(
            CareExpertRequest.hospital_id.in_(hospital_ids), CareExpertRequest.reviewer_id == user.id,
            Resident.deleted_at.is_(None), CareExpertTarget.active.is_(True), CareExpertRequest.status != 'cancelled')
        if not include_delivered:
            stmt = stmt.where(CareExpertRequest.status != 'delivered')
        if cursor:
            stmt = stmt.where(CareExpertRequest.id > cursor)
        rows = (await db.execute(stmt.order_by(CareExpertRequest.id).limit(limit+1))).all()
        return {'items': [Projection({'client': {'name': resident.name, 'number': resident.number}},
            card(row)).clean({**card(row), 'client_name': '患者本人', 'client_number': '复核单-' + row.id[:8]})
            for row, resident in rows[:limit]], 'next_cursor': rows[limit-1][0].id if len(rows)>limit else None}


def external_sections(row):
    sections = row.snapshot['sections']
    view = Projection(sections, card(row))
    # Only extracted text. No storage metadata, raw attachment bytes or local paths.
    attachments = [{'id': item['id'], 'original_available': False, 'boundary': MEDIA,
                    'text': (item.get('extracted') or {}).get('content') or ''}
                   for item in sections.get('attachments', [])]
    return view, view.clean({**sections, 'attachments': attachments})


async def manifest(identifier, user):
    async with get_async_db() as db:
        row, _ = await load_review(db, identifier, user, expert=True)
        versions = (await db.scalars(select(CareExpertVersion).where(CareExpertVersion.request_id == identifier)
            .order_by(CareExpertVersion.version))).all()
        view, sections = external_sections(row)
        return {**view.clean(card(row)), 'sections': [
            {'ref': key, 'characters': len(canonical(value)), 'sha256': sha(canonical(value))}
            for key, value in sections.items()], 'versions': [view.clean(version_card(item)) for item in versions]}


async def read_section(identifier, section, expected_digest, offset, limit, user):
    async with get_async_db() as db:
        row, _ = await load_review(db, identifier, user, expert=True)
        if row.snapshot_digest != expected_digest:
            raise HTTPException(409, '原始资料版本不匹配，请重新读取清单')
        if section not in row.snapshot['sections']:
            raise HTTPException(404, '未找到原始资料分段')
        _, sections = external_sections(row)
        value = canonical(sections[section])
        if not 0 <= offset <= len(value):
            raise HTTPException(422, '分段位置无效')
        end = min(len(value), offset + limit)
        audit_read(db,row,user,'section',{'section':section,'offset':offset,'end':end,'sha256':sha(value)})
        await db.commit()
        return {'text': value[offset:end], 'offset': offset, 'next_offset': end if end<len(value) else None,
            'complete': end == len(value), 'total_characters': len(value), 'sha256': sha(value),
            'snapshot_digest': expected_digest}


async def read_attachment(identifier, file_id, expected_digest, user):
    async with get_async_db() as db:
        row, _ = await load_review(db, identifier, user, expert=True)
        if row.snapshot_digest != expected_digest:
            raise HTTPException(409, '原始资料版本不匹配')
        item = next((item for item in row.snapshot['sections']['attachments'] if item['id'] == file_id), None)
        if not item:
            raise HTTPException(404, '未找到该附件')
        audit_read(db, row, user, 'attachment_text', {'file_id': file_id})
        await db.commit()
        return {'type': 'text', 'text': MEDIA + '请分段读取 attachments 中的脱敏文字。'}


def audit_read(db,row,user,kind,details):
    from open_webui.models.hospital import ResidentEvent
    db.add(ResidentEvent(id=str(uuid4()),resident_id=row.resident_id,action='expert_read_'+kind,
        actor_id=user.id,actor_name=user.name,reason=canonical({'review_id':row.id,
            'snapshot_digest':row.snapshot_digest,**details}),revision=0,created_at=int(time.time())))


async def save_opinion(identifier, body, expected_revision, user):
    async with get_async_db() as db:
        if db.bind.dialect.name == 'sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        row, _ = await load_review(db, identifier, user, expert=True, lock=True)
        def receipt(version):
            result = {**version_card(version), 'request_revision': row.revision}
            view = Projection(row.snapshot['sections'], card(row))
            safe = view.clean(result)
            # Only echo an exact match. The digest always identifies the original.
            if safe['body'] != version.body:
                safe.pop('body')
            return safe

        if row.revision != expected_revision:
            # Exact resends after a lost response are harmless.
            previous = await db.scalar(select(CareExpertVersion).where(CareExpertVersion.request_id == identifier)
                .order_by(CareExpertVersion.version.desc()).limit(1))
            if previous and previous.body == body and previous.author_id == user.id:
                return receipt(previous)
            raise HTTPException(409, '复核内容已更新，请读取最新版本')
        previous = await db.scalar(select(CareExpertVersion.version).where(CareExpertVersion.request_id == identifier)
            .order_by(CareExpertVersion.version.desc()).limit(1)) or 0
        version = CareExpertVersion(id=str(uuid4()), request_id=identifier, version=previous+1,
            body=body, body_digest=sha(body), author_id=user.id, created_at=int(time.time()), comparison='pending',
            clinical_use='unreviewed', clinical_note='')
        db.add(version)
        row.revision += 1
        row.status = 'in_review'
        row.updated_at = int(time.time())
        await db.commit()
        return receipt(version)


async def push_opinion(identifier, version_number, expected_body_digest, user):
    from open_webui.models.auths import Auths
    auth = await Auths.get_auth_by_id(user.id)
    async with get_async_db() as db:
        if db.bind.dialect.name == 'sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        row, resident = await load_review(db, identifier, user, expert=True, lock=True)
        opinion = await db.scalar(select(CareExpertVersion).where(CareExpertVersion.request_id == identifier,
            CareExpertVersion.version == version_number))
        if not opinion or opinion.body_digest != expected_body_digest:
            raise HTTPException(409, '待回传的意见版本不匹配')
        if opinion.delivery_request_id:
            prior = await db.scalar(select(CareChatRequest).where(CareChatRequest.id == opinion.delivery_request_id))
            if opinion.delivered_at or (prior and prior.status not in ('failed', 'cancelled')):
                return {'request_id': identifier, 'delivery_request_id': opinion.delivery_request_id,
                    'version': version_number, 'body_digest': opinion.body_digest, 'delivered_at': opinion.delivered_at}
        queue_id = str(uuid4())
        now = int(time.time())
        if not await db.get(CareChatLane, resident.id):
            db.add(CareChatLane(resident_id=resident.id, active_request_id=None, fence=0, heartbeat=0))
        db.add(CareChatRequest(id=queue_id, resident_id=resident.id, hospital_id=row.hospital_id,
            actor_id=user.id, actor_name=user.name, session_stamp=auth.session_stamp, kind='expert_delivery',
            payload={'review_id': identifier, 'version_id': opinion.id}, input_digest=opinion.body_digest,
            status='queued', fence=0, created_at=now, updated_at=now))
        opinion.confirmed_at = now
        opinion.delivery_request_id = queue_id
        row.status = 'delivery_queued'
        row.updated_at = now
        await db.commit()
        return {'request_id': identifier, 'delivery_request_id': queue_id, 'version': version_number,
            'body_digest': opinion.body_digest, 'delivered_at': None}


async def deliver_opinion(job, user):
    from open_webui.models.chats import Chats
    from open_webui.models.chat_messages import ChatMessages
    from open_webui.utils.care_queue_scope import guard_execution
    from open_webui.utils.care_outbox import add_event
    async with get_async_db() as db:
        row, resident = await load_review(db, job['payload']['review_id'], user, expert=True)
        chat_id = resident.chat_id
    async with Chats._chat_transaction(chat_id) as (db, chat):
        await guard_execution(db, chat_id)
        row, _ = await load_review(db, job['payload']['review_id'], user, expert=True)
        opinion = await db.get(CareExpertVersion, job['payload']['version_id'])
        if not opinion or opinion.request_id != row.id or opinion.delivery_request_id != job['id']:
            raise HTTPException(409, '意见回传状态已变化')
        if opinion.delivered_at:
            return
        if sha(opinion.body) != opinion.body_digest:
            raise HTTPException(409, '意见完整性校验未通过')
        target = await db.get(CareExpertTarget, row.target_id)
        now = int(time.time())
        message_id = str(uuid5(NAMESPACE_URL, 'care-expert-delivery:' + opinion.id))
        parent_id = chat.current_message_id
        if parent_id:
            parent = (await ChatMessages.get_messages_map_by_message_ids(chat_id, [parent_id], db=db) or {}).get(parent_id)
            if parent:
                parent['childrenIds'] = list(dict.fromkeys([*(parent.get('childrenIds') or []), message_id]))
                await ChatMessages.upsert_message(parent_id, chat_id, parent.get('user_id') or chat.user_id, parent, db=db)
        await ChatMessages.upsert_message(message_id, chat_id, user.id, {
            'id': message_id, 'role': 'assistant', 'content': opinion.body, 'parentId': parent_id,
            'childrenIds': [], 'done': True, 'timestamp': now, 'modelName': target.name + '复核 · 第' + str(opinion.version) + '版',
            'meta': {'source': 'expert_feedback', 'review_id': row.id, 'version': opinion.version,
                'body_sha256': opinion.body_digest, 'delivery_confirmed': True, 'comparison': 'pending', 'clinical_use': 'unreviewed'},
        }, db=db)
        chat.current_message_id = message_id
        chat.updated_at = now
        opinion.delivered_at = now
        row.delivered_version = max(row.delivered_version, opinion.version)
        latest = await db.scalar(select(CareExpertVersion.version).where(CareExpertVersion.request_id == row.id)
            .order_by(CareExpertVersion.version.desc()).limit(1))
        row.status = 'in_review' if latest > row.delivered_version else 'delivered'
        row.updated_at = now
        add_event(db, chat_id)
