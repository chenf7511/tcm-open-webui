from open_webui.utils.care_workspace import workspace_group, workspace_owner
"""Explicit, revision-bound permanent deletion of recycled customer records."""

import asyncio
import hashlib
import json
import logging
import re
import time

from fastapi import HTTPException
from sqlalchemy import Text, cast, delete, func, or_, select, text, update

from open_webui.internal.db import get_async_db
from open_webui.models.access_grants import AccessGrant
from open_webui.models.automations import Automation, AutomationRun
from open_webui.models.channels import ChannelFile
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chat_views import ChatViewState
from open_webui.models.chats import Chat, ChatFile
from open_webui.models.comments import delete_resource_comments
from open_webui.models.customer_care import CareDocument, CareState, CareTask
from open_webui.models.customer_purge import PurgeFileJob, PurgeReceipt
from open_webui.models.files import File
from open_webui.models.feedbacks import Feedback as ChatFeedback
from open_webui.models.folder_views import FolderViewState
from open_webui.models.folders import Folder
from open_webui.models.groups import Group
from open_webui.models.hospital import Feedback, Resident, ResidentEvent, is_workspace_member
from open_webui.models.knowledge import KnowledgeFile
from open_webui.models.models import Model
from open_webui.models.model_history import ModelHistory
from open_webui.models.memories import Memory
from open_webui.models.notes import Note
from open_webui.models.notifications import Notification
from open_webui.models.shared_chats import SharedChat
from open_webui.models.tags import delete_resource_tags

log = logging.getLogger(__name__)
UUID_PATTERN = re.compile(r'\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def trash_snapshot(rows):
    return digest(sorted((row.id, row.revision, row.deleted_at) for row in rows))


async def trash_rows(db, *, lock=False):
    query = select(Resident).where(
        Resident.group_id == workspace_group(), Resident.deleted_at.is_not(None),
    ).order_by(Resident.deleted_at.desc(), Resident.id)
    return (await db.scalars(query.with_for_update() if lock else query)).all()


def file_ids(value):
    return set(UUID_PATTERN.findall(json.dumps(value, ensure_ascii=False, default=str)))


def chat_feedback_scope(chat_ids):
    return func.coalesce(or_(ChatFeedback.meta['chat_id'].as_string().in_(chat_ids),
                            ChatFeedback.snapshot['chat']['id'].as_string().in_(chat_ids)), False)


async def externally_referenced(db, file, chat_ids, folder_ids, resident_ids):
    """Conservative reference checks: an uncertain/shared attachment stays intact."""
    fid = file.id
    checks = [
        select(ChatFile.file_id).where(ChatFile.file_id == fid, ChatFile.chat_id.not_in(chat_ids)),
        select(KnowledgeFile.file_id).where(KnowledgeFile.file_id == fid),
        select(ChannelFile.file_id).where(ChannelFile.file_id == fid),
        select(AccessGrant.id).where(AccessGrant.resource_type == 'file', AccessGrant.resource_id == fid),
        select(File.id).where(File.id != fid, File.path == file.path) if file.path else select(File.id).where(False),
    ]
    # JSON references need the same protection as normalized chat-file links.
    for model, columns, condition in (
        (Chat, [Chat.chat, Chat.meta], Chat.id.not_in(chat_ids)),
        (ChatMessage, [ChatMessage.files, ChatMessage.content, ChatMessage.output, ChatMessage.sources,
                       ChatMessage.embeds, ChatMessage.meta, ChatMessage.data], ChatMessage.chat_id.not_in(chat_ids)),
        (SharedChat, [SharedChat.chat], SharedChat.chat_id.not_in(chat_ids)),
        (Folder, [Folder.data, Folder.items, Folder.meta], Folder.id.not_in(folder_ids)),
        (Note, [Note.data, Note.meta], True),
        (Model, [Model.meta], True),
        (ModelHistory, [ModelHistory.snapshot], True),
        (Memory, [Memory.content, Memory.meta], True),
        (ChatFeedback, [ChatFeedback.data, ChatFeedback.meta, ChatFeedback.snapshot], ~chat_feedback_scope(chat_ids)),
        (CareDocument, [CareDocument.source, CareDocument.body, CareDocument.adopted_body], CareDocument.resident_id.not_in(resident_ids)),
        (Resident, [Resident.summary], Resident.id.not_in(resident_ids)),
        (Feedback, [Feedback.body], Feedback.resident_id.not_in(resident_ids)),
        (Automation, [Automation.data, Automation.meta], True),
    ):
        checks.append(select(model.id).where(condition, or_(*(cast(c, Text).contains(fid, autoescape=True) for c in columns))))
    for query in checks:
        if await db.scalar(query.limit(1)) is not None:
            return True
    return False


async def purge_records(user, request_id, *, target=None, snapshot=None):
    binding = digest({'group': workspace_group(), 'target': target, 'snapshot': snapshot})
    async with get_async_db() as db:
        if db.bind.dialect.name == 'sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        else:
            # Serialize purge requests for idempotent retries, then follow the
            # native chat -> resident lock order used by restore and chat writes.
            await db.scalar(select(Group).where(Group.id == workspace_group()).with_for_update())
        receipt = await db.get(PurgeReceipt, request_id)
        if receipt:
            if receipt.group_id != workspace_group() or receipt.actor_id != user.id or receipt.binding != binding:
                raise HTTPException(409, '操作标识已用于其他请求，请重新打开确认面板。')
            result = {'request_id': request_id, 'purged_count': len(receipt.record_ids)}
        else:
            if target:
                row = await db.scalar(select(Resident).where(Resident.id == target['id'], Resident.group_id == workspace_group()))
                if row is None:
                    raise HTTPException(404, '未找到客户档案')
                rows = [row]
            else:
                rows = await trash_rows(db)
            chat_ids = [row.chat_id for row in rows]
            if chat_ids:
                await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)).order_by(Chat.id).with_for_update())
            db.expire_all()
            if target:
                row = await db.scalar(select(Resident).where(Resident.id == target['id'], Resident.group_id == workspace_group()).with_for_update())
                if row is None:
                    raise HTTPException(409, '档案已被其他成员处理，请刷新回收站。')
                if row.deleted_at is None:
                    raise HTTPException(409, '档案已恢复，不能彻底删除。')
                if row.number != target['number']:
                    raise HTTPException(422, '客户编号不一致，请重新核对。')
                if row.revision != target['revision']:
                    raise HTTPException(409, '档案已有更新，请刷新回收站后重新确认。')
                rows = [row]
            else:
                rows = await trash_rows(db, lock=True)
                if trash_snapshot(rows) != snapshot:
                    raise HTTPException(409, '回收站已有变化，请刷新列表后重新确认清空。')
            await delete_owned_records(db, rows, request_id)
            db.add(PurgeReceipt(id=request_id, group_id=workspace_group(), actor_id=user.id,
                                actor_name=user.name, binding=binding,
                                record_ids=[row.id for row in rows], created_at=int(time.time())))
            result = {'request_id': request_id, 'purged_count': len(rows)}
        await db.commit()
    await process_file_cleanup(request_id=request_id, limit=10)
    async with get_async_db() as db:
        result['files_pending'] = await db.scalar(select(func.count()).select_from(PurgeFileJob).where(PurgeFileJob.request_id == request_id))
    return result


async def delete_owned_records(db, rows, request_id):
    if not rows:
        return
    resident_ids = [r.id for r in rows]
    folder_ids = [r.folder_id for r in rows]
    chat_ids = [r.chat_id for r in rows]
    roots = (await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)))).all()
    if len(roots) != len(rows):
        raise HTTPException(409, '档案会话关联异常，请联系管理员核对后再删除。')
    children = (await db.scalars(select(Chat).where(
        Chat.user_id.in_({c.user_id for c in roots}),
        Chat.meta['internal'].as_boolean().is_(True),
        Chat.meta['parent_chat_id'].as_string().in_(chat_ids),
    ).order_by(Chat.id).with_for_update())).all()
    chat_ids.extend(c.id for c in children)
    # Dedicated customer folders normally contain just the main conversation.
    # Unexpected native content must be moved/reviewed, never silently swept up.
    for query in (
        select(Chat.id).where(Chat.folder_id.in_(folder_ids), Chat.id.not_in(chat_ids)),
        select(Folder.id).where(Folder.parent_id.in_(folder_ids)),
        select(Note.id).where(Note.folder_id.in_(folder_ids)),
        select(Memory.id).where(Memory.meta['chat_id'].as_string().in_(chat_ids)),
        select(Automation.id).where(or_(Automation.folder_id.in_(folder_ids),
            *(cast(Automation.data, Text).contains(cid, autoescape=True) for cid in chat_ids))),
        select(Resident.id).where(Resident.id.not_in(resident_ids),
            or_(Resident.folder_id.in_(folder_ids), Resident.chat_id.in_(chat_ids))),
    ):
        if await db.scalar(query.limit(1)) is not None:
            raise HTTPException(409, '档案关联了其他内容、独立记忆或自动任务，请先清理或解除关联后再彻底删除。')
    candidates = set((await db.scalars(select(ChatFile.file_id).where(ChatFile.chat_id.in_(chat_ids)))).all())
    # Source withdrawals detach active chat links but retain the original until
    # the archive itself is purged. Include those historical originals too.
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.models.care_files import CareFileOrigin
    legacy_case_ids=(await db.scalars(select(CareLegacyArchive.source_case_id)
        .where(CareLegacyArchive.resident_id.in_(resident_ids)))).all()
    if legacy_case_ids:
        candidates.update((await db.scalars(select(File.id).join(CareFileOrigin,CareFileOrigin.file_id==File.id)
            .where(CareFileOrigin.hospital_id==workspace_group(),File.meta['source'].as_string()=='legacy_original',
                File.meta['legacy_source_case_id'].as_string().in_(legacy_case_ids)))).all())
    for row in roots + children:
        candidates.update(file_ids(row.chat))
    for value in (await db.scalars(select(SharedChat.chat).where(SharedChat.chat_id.in_(chat_ids)))).all():
        candidates.update(file_ids(value))
    for message in (await db.scalars(select(ChatMessage).where(ChatMessage.chat_id.in_(chat_ids)))).all():
        for value in (message.files, message.content, message.output, message.sources, message.embeds, message.meta, message.data):
            candidates.update(file_ids(value))
    for value in (await db.scalars(select(Folder.data).where(Folder.id.in_(folder_ids)))).all():
        candidates.update(file_ids(value))
    for value in (await db.scalars(select(CareDocument.source).where(CareDocument.resident_id.in_(resident_ids)))).all():
        candidates.update(file_ids(value))
    for value in (await db.scalars(select(ChatFeedback.snapshot).where(chat_feedback_scope(chat_ids)))).all():
        candidates.update(file_ids(value))
    exclusive_files = []
    for file in (await db.scalars(select(File).where(File.id.in_(candidates)).order_by(File.id).with_for_update())).all():
        team_owned = file.user_id == workspace_owner() or await is_workspace_member(file.user_id, workspace_group())
        if team_owned and not await externally_referenced(db, file, chat_ids, folder_ids, resident_ids):
            exclusive_files.append(file)
    await delete_resource_comments('chat', chat_ids, db)
    await delete_resource_tags('chat', chat_ids, db)
    # Structured provenance must not retain clinical quotations after the source is purged.
    from open_webui.models.care_workspace import HospitalKnowledge, HospitalKnowledgeVersion, HospitalWorkspace
    from open_webui.models.care_queue import CareChatRequest, CareChatLane
    from open_webui.models.care_expert import CareExpertRequest, CareExpertVersion
    from open_webui.models.care_outbox import CareOutbox
    from open_webui.models.care_legacy import CareLegacyArchive, CareLegacyRevision
    legacy_ids = (await db.scalars(select(CareLegacyArchive.id).where(CareLegacyArchive.resident_id.in_(resident_ids)))).all()
    review_ids = (await db.scalars(select(CareExpertRequest.id).where(CareExpertRequest.resident_id.in_(resident_ids)))).all()
    knowledge = (await db.scalars(select(HospitalKnowledge).where(HospitalKnowledge.hospital_id == workspace_group()))).all()
    affected = [row.id for row in knowledge if any(source.get('resident_id') in resident_ids for source in row.sources or [])]
    historical = (await db.scalars(select(HospitalKnowledgeVersion).where(HospitalKnowledgeVersion.hospital_id == workspace_group()))).all()
    historical_ids = [row.id for row in historical if any(source.get('resident_id') in resident_ids
        for source in row.document.get('sources') or [])]
    if historical_ids:
        await db.execute(delete(HospitalKnowledgeVersion).where(HospitalKnowledgeVersion.id.in_(historical_ids)))
    if affected:
        await db.execute(delete(HospitalKnowledgeVersion).where(HospitalKnowledgeVersion.knowledge_id.in_(affected)))
        await db.execute(delete(HospitalKnowledge).where(HospitalKnowledge.id.in_(affected)))
        await db.execute(update(HospitalWorkspace).where(HospitalWorkspace.id == workspace_group()).values(
            knowledge_revision=HospitalWorkspace.knowledge_revision+1))
    await db.execute(delete(Notification).where(or_(
        (Notification.resource_type == 'chat') & Notification.resource_id.in_(chat_ids),
        (Notification.resource_type == 'folder') & Notification.resource_id.in_(folder_ids),
    )))
    for model, condition in (
        (CareLegacyRevision, CareLegacyRevision.archive_id.in_(legacy_ids)),
        (CareLegacyArchive, CareLegacyArchive.resident_id.in_(resident_ids)),
        (CareExpertVersion, CareExpertVersion.request_id.in_(review_ids)),
        (CareExpertRequest, CareExpertRequest.resident_id.in_(resident_ids)),
        (CareOutbox, CareOutbox.chat_id.in_(chat_ids)),
        (CareChatRequest, CareChatRequest.resident_id.in_(resident_ids)),
        (CareChatLane, CareChatLane.resident_id.in_(resident_ids)),
        (CareTask, CareTask.resident_id.in_(resident_ids)),
        (CareState, CareState.resident_id.in_(resident_ids)),
        (CareDocument, CareDocument.resident_id.in_(resident_ids)),
        (Feedback, Feedback.resident_id.in_(resident_ids)),
        (ChatFeedback, chat_feedback_scope(chat_ids)),
        (ResidentEvent, ResidentEvent.resident_id.in_(resident_ids)),
        (AutomationRun, AutomationRun.chat_id.in_(chat_ids)),
        (ChatViewState, ChatViewState.chat_id.in_(chat_ids)),
        (FolderViewState, FolderViewState.folder_id.in_(folder_ids)),
        (AccessGrant, or_((AccessGrant.resource_type == 'chat') & AccessGrant.resource_id.in_(chat_ids),
                          (AccessGrant.resource_type == 'folder') & AccessGrant.resource_id.in_(folder_ids))),
        (SharedChat, SharedChat.chat_id.in_(chat_ids)),
        (ChatFile, ChatFile.chat_id.in_(chat_ids)),
        (ChatMessage, ChatMessage.chat_id.in_(chat_ids)),
        (Resident, Resident.id.in_(resident_ids)),
        (Chat, Chat.id.in_(chat_ids)),
        (Folder, Folder.id.in_(folder_ids)),
    ):
        await db.execute(delete(model).where(condition).execution_options(synchronize_session=False))
    for file in exclusive_files:
        from open_webui.models.care_files import CareFileOrigin
        await db.execute(delete(CareFileOrigin).where(CareFileOrigin.file_id == file.id))
        db.add(PurgeFileJob(id=file.id, request_id=request_id, path=file.path, attempts=0, next_attempt_at=0))
        await db.execute(delete(File).where(File.id == file.id).execution_options(synchronize_session=False))


async def process_file_cleanup(*, request_id=None, limit=5):
    """Retry physical/vector cleanup after commit; failures never resurrect records."""
    from open_webui.retrieval.vector.async_client import ASYNC_VECTOR_DB_CLIENT
    from open_webui.storage.provider import Storage

    now = int(time.time())
    from open_webui.utils.care_trace import has_storage as diagnostics_present, purge as purge_diagnostics
    from open_webui.utils.care_expert import snapshot_root
    from uuid import UUID
    import shutil
    async with get_async_db() as db:
        deleted_groups = (await db.scalars(select(PurgeReceipt.record_ids))).all()
    from open_webui.utils.care_legacy import raw_root
    from open_webui.utils.care_source_processing import cache_root
    roots = [snapshot_root().resolve(), raw_root().resolve(), cache_root().resolve()]
    for identifiers in deleted_groups:
        for resident_id in identifiers:
            if str(UUID(resident_id)) != resident_id:
                continue
            for root in roots:
                target = root / resident_id
                if target.exists() and not target.is_symlink() and target.resolve().parent == root:
                    try:
                        await asyncio.to_thread(shutil.rmtree, target)
                    except OSError:
                        log.warning('Source snapshot cleanup will retry resident=%s', resident_id)
    from open_webui.utils.care_usage import database_path as usage_path, UsageStore
    if usage_path().is_file():
        async with get_async_db() as db:
            usage_receipts = (await db.scalars(select(PurgeReceipt.record_ids))).all()
        for record_ids in usage_receipts:
            for resident_id in record_ids:
                try:
                    await asyncio.to_thread(UsageStore().redact_resident, resident_id)
                except Exception as error:
                    log.error('Usage identifier cleanup will retry (%s)', type(error).__name__)
    if diagnostics_present():
        async with get_async_db() as db:
            receipts = (await db.scalars(select(PurgeReceipt.record_ids))).all()
        for record_ids in receipts:
            for resident_id in record_ids:
                try:
                    await asyncio.to_thread(purge_diagnostics, 'resident_id', resident_id)
                except Exception as error:
                    log.error('Private diagnostic cleanup will retry (%s)', type(error).__name__)
    async with get_async_db() as db:
        query = select(PurgeFileJob.id).where(PurgeFileJob.next_attempt_at <= now)
        if request_id:
            query = query.where(PurgeFileJob.request_id == request_id)
        ids = (await db.scalars(query.order_by(PurgeFileJob.id).limit(limit))).all()
    for fid in ids:
        async with get_async_db() as db:
            claimed = await db.execute(update(PurgeFileJob).where(
                PurgeFileJob.id == fid, PurgeFileJob.next_attempt_at <= now,
            ).values(next_attempt_at=now + 300, attempts=PurgeFileJob.attempts + 1))
            if claimed.rowcount != 1:
                await db.rollback()
                continue
            job = await db.get(PurgeFileJob, fid)
            path, attempts = job.path, job.attempts
            # Defensive guard if an external importer reused a deleted UUID/path.
            live = await db.scalar(select(File.id).where(or_(File.id == fid, File.path == path) if path else File.id == fid).limit(1))
            if live:
                await db.delete(job)
                await db.commit()
                continue
            await db.commit()
        try:
            await ASYNC_VECTOR_DB_CLIENT.delete(collection_name='file-' + fid)
            if path:
                await asyncio.to_thread(Storage.delete_file, path)
            if diagnostics_present():
                await asyncio.to_thread(purge_diagnostics, 'file_id', fid)
            async with get_async_db() as db:
                await db.execute(delete(PurgeFileJob).where(PurgeFileJob.id == fid))
                await db.commit()
        except Exception as error:
            log.warning('Customer attachment cleanup will retry (%s)', type(error).__name__)
            async with get_async_db() as db:
                await db.execute(update(PurgeFileJob).where(PurgeFileJob.id == fid).values(
                    last_error=type(error).__name__, next_attempt_at=int(time.time()) + min(3600, 30 * attempts)))
                await db.commit()
