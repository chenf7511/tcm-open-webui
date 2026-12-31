"""Save native streamed replies as reviewable records, without another inference."""
import copy
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException

TASKS = {'conversation', 'intake', 'wellness'}
PROMPTS = {
    'intake': '请整理本次新增或更正的资料，形成供医护核对的记录草稿。只记录已报告的信息，不新增诊疗建议。',
    'wellness': '请根据当前档案、历史诊断与方案，以及本次补充资料，给出完整的中西医诊断与鉴别、可执行康养方案和治疗辅助，供医生审阅。资料缺口明确保留，不机械重复追问。',
}
HISTORY_KEYS = {'recent_conversation', 'conversation_digest', 'conversation_material_digest',
                'history_scope', 'conversation_summary', 'earlier_report_references'}


def task_kind(value):
    if value is None:
        return 'conversation'
    if not isinstance(value, str) or value not in TASKS:
        raise HTTPException(422, '未识别的会话任务')
    return value


def document_id(message_id, kind, *, resident_id):
    return str(uuid5(NAMESPACE_URL, f'care-stream:{resident_id}:{message_id}:{kind}'))


def complete_reply(message):
    from open_webui.utils.care_stream_checkpoint import incomplete
    return bool(message and message.get('role') == 'assistant' and message.get('done') is True
                and not incomplete(message)
                and isinstance(message.get('content'), str) and message['content'].strip()
                and not (message.get('meta') or {}).get('source'))


def business_fingerprint(source):
    from open_webui.utils.customer_care import material_fingerprint
    return material_fingerprint({key: value for key, value in source.items() if key not in HISTORY_KEYS})


def result_source(frozen, current, message_id, request_id):
    """Keep facts from inference time and anchor the completed conversation."""
    from open_webui.utils.customer_care import material_fingerprint
    result = copy.deepcopy(frozen)
    # Digests anchor adoption after the completed reply. The stored input view
    # stays at inference time and must not claim the result was its own input.
    for key in ('conversation_digest', 'conversation_material_digest'):
        if key in current:
            result[key] = copy.deepcopy(current[key])
    result['recent_conversation'] = [item for item in result.get('recent_conversation', [])
                                     if item.get('id') != message_id]
    result['_stream_generation'] = {'reply_message_id': message_id, 'queue_request_id': request_id,
        'inference_conversation_digest': frozen.get('conversation_material_digest')}
    result['material_digest'] = material_fingerprint(result)
    return result


async def finish_reply(request, resident, user, reply, kind):
    """Runs under the existing archive lane, after native persistence completed."""
    from open_webui.models.chat_messages import ChatMessages
    from open_webui.internal.db import get_async_db
    from open_webui.models.customer_care import CareDocument
    from open_webui.utils.customer_care import source_snapshot, digest
    from open_webui.utils.care_queue_scope import guard_execution, execution
    from open_webui.utils.care_workflow import load as workflow_snapshot

    frozen = getattr(request.state, 'care_source_snapshot', None)
    if not complete_reply(reply) or frozen is None:
        return
    current = await source_snapshot(resident, user.id)
    source = result_source(frozen, current, reply['id'], execution.get().request_id)
    meta = copy.deepcopy(reply.get('meta') or {})
    meta['care_stream'] = {'task': kind, 'basis_sha256': business_fingerprint(frozen),
        'conversation_sha256': current.get('conversation_material_digest'),
        'source_unchanged': business_fingerprint(frozen) == business_fingerprint(current),
        'body_sha256': digest(reply['content'])}
    from open_webui.utils.care_prompts import is_complete_clinical_plan_draft
    effective_kind = (
        kind if kind in PROMPTS
        else ('wellness' if is_complete_clinical_plan_draft(reply.get('content')) else kind)
    )
    async with get_async_db() as db:
        await guard_execution(db, resident.chat_id)
        if effective_kind in PROMPTS:
            identifier = document_id(reply['id'], effective_kind, resident_id=resident.id)
            document = await db.get(CareDocument, identifier)
            if document and (document.resident_id != resident.id or document.kind != effective_kind):
                raise HTTPException(409, '生成结果归属不匹配')
            if document is None:
                now = int(time.time())
                source['_display_workflow'] = await workflow_snapshot(db, resident.id)
                document = CareDocument(id=identifier, resident_id=resident.id, kind=effective_kind,
                    input_digest=digest({'reply_message_id': reply['id']}), source=source,
                    status='ready', body=reply['content'], author_id=user.id, author_name=user.name,
                    created_at=now, updated_at=now)
                db.add(document)
            meta['care_result'] = {'document_id': identifier, 'kind': effective_kind}
        await ChatMessages.upsert_message(reply['id'], resident.chat_id, reply.get('user_id') or user.id,
                                         {'meta': meta}, db=db)
        await db.commit()


async def save_reply(resident, user, message_id, kind):
    """An explicit human selection can save the latest exact reply; never regenerate."""
    from open_webui.models.chats import Chats
    from open_webui.internal.db import get_async_db
    from open_webui.models.customer_care import CareDocument
    from open_webui.utils.customer_care import source_snapshot, conversation_branch, digest, document_card
    from open_webui.utils.care_workflow import load as workflow_snapshot
    if kind not in PROMPTS:
        raise HTTPException(422, '请选择方案或记录')
    chat = await Chats.get_chat_by_id(resident.chat_id)
    branch = conversation_branch(chat) if chat else []
    reply = next((item for item in branch if item['id'] == message_id), None)
    if not complete_reply(reply):
        raise HTTPException(409, '这条回复未完整完成，暂不能保存为方案或记录')
    identifier = document_id(message_id, kind, resident_id=resident.id)
    async with get_async_db() as db:
        existing = await db.get(CareDocument, identifier)
        if existing:
            if existing.resident_id != resident.id or existing.kind != kind:
                raise HTTPException(404, '未找到本档案的结果')
            return document_card(existing)
    stamp = (reply.get('meta') or {}).get('care_stream') or {}
    if not branch or branch[-1]['id'] != message_id or not stamp.get('source_unchanged'):
        raise HTTPException(409, '请根据当前资料生成新回复，再审阅保存；原回复仍保留在会话中')
    source = await source_snapshot(resident, user.id)
    if (business_fingerprint(source) != stamp.get('basis_sha256')
            or source.get('conversation_material_digest') != stamp.get('conversation_sha256')
            or digest(reply['content']) != stamp.get('body_sha256')):
        raise HTTPException(409, '资料或会话已有更新，请先核对当前回复')
    source = result_source(source, source, message_id, None)
    async with Chats._chat_transaction(resident.chat_id) as (db, locked_chat):
        # Serialize selection with message writes and deletion, without a model call.
        if not locked_chat or locked_chat.current_message_id != message_id:
            raise HTTPException(409, '会话已有更新，请刷新后选择')
        existing = await db.get(CareDocument, identifier)
        if existing:
            if existing.resident_id != resident.id or existing.kind != kind:
                raise HTTPException(404, '未找到本档案的结果')
            return document_card(existing)
        now = int(time.time())
        source['_display_workflow'] = await workflow_snapshot(db, resident.id)
        document = CareDocument(id=identifier, resident_id=resident.id, kind=kind,
            input_digest=digest({'reply_message_id': message_id}), source=source, status='ready',
            body=reply['content'], author_id=user.id, author_name=user.name, created_at=now, updated_at=now)
        db.add(document)
        await db.flush()
        return document_card(document)


async def enqueue_task(request, resident, user, kind):
    """Compatibility entry for old document buttons, using the same native stream."""
    from open_webui.utils.care_queue import enqueue_native
    from open_webui.utils.care_workspace import workspace_model
    if kind not in PROMPTS:
        raise HTTPException(410, '请在档案会话中继续交流；此后台引导入口已停用')
    message_id, reply_id = str(uuid4()), str(uuid4())
    accepted = await enqueue_native(request, {
        'model': workspace_model(), 'stream': True, 'care_task': kind,
        'chat_id': resident.chat_id, 'session_id': 'care-task-' + message_id,
        'id': reply_id, 'parent_id': None,
        'user_message': {'id': message_id, 'role': 'user', 'content': PROMPTS[kind],
                         'files': [], 'timestamp': int(time.time())},
        'messages': [{'role': 'user', 'content': PROMPTS[kind]}],
        'features': {'native_tools': True, 'memory': False},
    }, user)
    return {'id': document_id(reply_id, kind, resident_id=resident.id), 'kind': kind, 'status': 'generating', 'body': '',
            'reply_message_id': reply_id, 'queue_request_id': accepted['request_id'],
            'streamed_in_conversation': True}
