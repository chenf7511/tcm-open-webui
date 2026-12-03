"""Customer care context, generation and durable in-chat reminders."""

import hashlib
import json
import logging
import time
import traceback
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy import select, update

from open_webui.internal.db import get_async_db
from open_webui.models.chat_messages import ChatMessages
from open_webui.models.chats import Chats
from open_webui.models.customer_care import CareDocument, CareState, CareTask
from open_webui.models.hospital import Feedback, Resident, WORKSPACE_GROUP, WORKSPACE_MODEL, WORKSPACE_OWNER

from open_webui.utils.care_prompts import (
    BASELINE, SYSTEM, master_prompt, master_evidence, consultation_policy, methodology_context,
)

log = logging.getLogger(__name__)

INTAKE_SOURCE = json.loads(Path(__file__).with_name('customer_care_intake.json').read_text(encoding='utf-8'))


def profile_field(key, label, *, options=None, optional=True):
    return {'key': 'profile.' + key, 'label': label, 'optional': optional,
            'options': [{'value': value, 'label': text} for value, text in (options or [])]}


PROFILE_FIELDS = [
    profile_field('sex', '性别', options=[('female', '女'), ('male', '男')], optional=False),
    profile_field('birth_date', '出生日期', optional=False),
    profile_field('calendar_type', '出生历法', options=[('solar', '公历（阳历）'), ('lunar', '农历（阴历）')], optional=False),
    profile_field('is_leap_lunar_month', '是否农历闰月', options=[('true', '是'), ('false', '否')]),
    profile_field('birth_time', '出生时间'),
    profile_field('birth_time_precision', '出生时间准确程度', options=[('exact', '准确'), ('approximate', '大约'), ('unknown', '不清楚')]),
    profile_field('birthplace', '出生地'),
    profile_field('current_residence', '常居地', optional=False),
    profile_field('residence_history', '长期居住经历'),
]
CHIEF_FIELDS = [{'key': 'chief_complaint.' + str(index),
                 'label': '主诉（主要不适或本次健康关注）' if index == 1 else f'其他主诉 {index}',
                 'guidance': '用自己的话写清主要情况、具体表现和持续时间。没有不适也可以记录本次健康关注。',
                 'optional': index != 1} for index in range(1, 4)]


def catalogue():
    source = {field['key']: field for group in INTAKE_SOURCE['catalogue']['groups'] for field in group['fields']}
    presentation = INTAKE_SOURCE['presentation']
    sections, fields = [], []
    represented = set()
    for section in presentation['sections']:
        definitions = [{**source[key], **presentation['field_copy'].get(key, {}), 'optional': False}
                       for key in section['keys'] if key in source]
        represented.update(field['key'] for field in definitions)
        copy = presentation['merged_groups'].get(section['id'])
        if copy and len(definitions) > 1:
            # Match production's one readable field per clinical section.
            # The UI only consolidates persisted source slots after an explicit edit.
            definitions = [{**definitions[0], 'label': copy['label'],
                            'guidance': '\n'.join(dict.fromkeys(f['guidance'].strip() for f in definitions if f['guidance'].strip())),
                            'merged_source_keys': [field['key'] for field in definitions]}]
        for field in definitions:
            field['label'] = field['label'].replace('患者', '客户')
            field['guidance'] = field['guidance'].replace('患者', '客户')
        fields.extend(definitions)
        sections.append({**section, 'followup_only': 'encounterTypes' in section,
                         'fields': definitions, 'female_only': section['id'] == 'women'})
    risk = {**source['risk_screening'], 'label': '需要优先留意的情况', 'optional': False,
            'screening_options': presentation['screening_categories']}
    groups = [
        {'id': 'basics', 'title': '客户资料', 'fields': PROFILE_FIELDS},
        {'id': 'chief-safety', 'title': '主诉与重点情况', 'fields': [*CHIEF_FIELDS, risk]},
        {'id': 'clinical', 'title': '补充健康资料', 'fields': fields, 'sections': sections},
    ]
    return {
        'version': INTAKE_SOURCE['catalogue']['schema_version'],
        'layout_version': 'production-simplified-cards-20261202-v2',
        'source_commit': INTAKE_SOURCE['source_commit'], 'groups': groups,
        'source_version': INTAKE_SOURCE['source_version'],
        'source_fields': [field for group in INTAKE_SOURCE['catalogue']['groups'] for field in group['fields']],
        'additional_fields': [field for key, field in source.items() if key not in represented and key != 'risk_screening'],
    }


ALL_FIELDS = [field for group in INTAKE_SOURCE['catalogue']['groups'] for field in group['fields']]
FIELD_KEYS = {field['key'] for field in [*ALL_FIELDS, *PROFILE_FIELDS, *CHIEF_FIELDS]}
# Keep the model input labels stable across a presentation-only update, so
# existing generated drafts/plans do not become stale merely because UI copy changed.
LABELS = {field['key']: field['label'].replace('患者', '客户') for field in [*ALL_FIELDS, *PROFILE_FIELDS, *CHIEF_FIELDS]}
LABELS.update({'patient.goal.primary': '本次健康目标',
               'patient.treatment_preferences_constraints': '服务偏好与现实约束',
               'response_to_care': '执行后变化与感受', 'profile.sex': '登记性别',
               'profile.calendar_type': '出生日期历法', 'profile.current_residence': '现居住地'})
LEGACY_GROUP_IDS = {group['id'] for group in INTAKE_SOURCE['catalogue']['groups']}
SCREENING_IDS = {option['id'] for option in INTAKE_SOURCE['presentation']['screening_categories']}


def intake_progress_id(resident_id):
    return str(uuid5(NAMESPACE_URL, 'customer-care-intake-progress:' + resident_id))


def collection_card(progress):
    group_id = progress.source.get('group_id', 'basics') if progress else 'basics'
    if group_id in LEGACY_GROUP_IDS:
        group_id = 'clinical'
    return {'completed': bool(progress and progress.source.get('completed')),
            'group_id': group_id,
            'started': progress is not None}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def document_card(row):
    return {
        'id': row.id, 'kind': row.kind, 'status': row.status, 'body': row.body,
        'adopted_body': row.adopted_body, 'adopted_at': row.adopted_at,
        'adopted_by': row.adopted_by,
        'author': row.author_name, 'created_at': row.created_at,
        'methodology_version': row.source.get('methodology_version'),
        'source_revision': row.source.get('intake_revision'),
        **({'source_replies': [message for message in row.source.get('recent_conversation', [])
                             if message.get('role') == 'user'],
            'source_files': [{'id': file['id'], 'name': file['name']}
                             for file in row.source.get('attachment_excerpts', [])]}
           if row.kind == 'intake' else {}),
    }


def task_card(row):
    return {
        'id': row.id, 'plan_id': row.plan_id, 'question': row.question, 'due_at': row.due_at,
        'status': row.status, 'response': row.response, 'author': row.author_name,
        'updated_at': row.updated_at,
        'revision': row.revision,
    }


def conversation_branch(chat):
    history = (chat.chat or {}).get('history') or {}
    messages = history.get('messages') or {}
    branch, visited = [], set()
    current = history.get('currentId')
    while current in messages and current not in visited:
        visited.add(current)
        message = messages[current]
        branch.append({**message, 'id': current})
        current = message.get('parentId')
    return list(reversed(branch))


def conversation_digest(branch):
    return digest([
        {'id': message['id'], 'content': message.get('content'), 'files': message.get('files') or []}
        for message in branch if message.get('role') == 'user'
    ][-24:])


async def start_conversation(resident):
    """Introduce an empty shared thread once, under the same lock as normal chat writes."""
    async with Chats._chat_transaction(resident.chat_id) as (db, chat):
        if not chat:
            raise HTTPException(409, '共享会话暂不可用')
        messages = await ChatMessages.get_messages_map_by_chat_id(resident.chat_id, db=db) or {}
        if messages:
            return {'started': False}
        now = int(time.time())
        state = await db.get(CareState, resident.id)
        introduction = ('已有资料会继续沿用，可以从信息收集卡片继续补充本次情况。'
                        if resident.summary or (state and state.intake) else
                        '请先填写上方的信息收集卡片，记录基本资料、主诉和本次健康目标，再分组补充已知情况。')
        message_id = str(uuid5(NAMESPACE_URL, 'customer-care-introduction:' + resident.id))
        await ChatMessages.upsert_message(message_id, resident.chat_id, WORKSPACE_OWNER, {
            'id': message_id, 'role': 'assistant', 'parentId': None, 'childrenIds': [],
            'content': introduction + '\n\n已有档案、检查报告或用药资料可以直接上传；不清楚的内容可以稍后补充。',
            'done': True, 'timestamp': now, 'modelName': '中医辅助',
            'meta': {'source': 'care_introduction'},
        }, db=db)
        chat.current_message_id, chat.updated_at = message_id, now
    return {'started': True}


async def recorded_notes(db, resident_id):
    rows = (await db.scalars(select(CareDocument).where(
        CareDocument.resident_id == resident_id, CareDocument.kind == 'intake',
        CareDocument.adopted_at.is_not(None),
    ).order_by(CareDocument.adopted_at.desc(), CareDocument.id.desc()).limit(5))).all()
    return [{
        'id': row.id, 'body': row.adopted_body[:6000], 'excerpt': len(row.adopted_body) > 6000,
        'recorded_by': row.adopted_by, 'recorded_at': row.adopted_at,
        'source': 'reviewed_team_report', 'clinically_verified': False,
    } for row in rows]


async def followup_candidates(resident, tasks, user):
    pending = [task for task in tasks if task.status == 'pending' and task.announced_at is not None]
    if not pending:
        return []
    chat = await Chats.get_chat_by_id(resident.chat_id)
    if not chat:
        return []
    branch = conversation_branch(chat)
    async with Chats._chat_transaction(resident.chat_id) as (db, current_chat):
        if not current_chat:
            return []
        return await collect_followup_candidates(resident, pending, user, branch, db)


async def collect_followup_candidates(resident, pending, user, branch, db):
    from open_webui.models.users import Users

    author_ids = {message.get('user_id') for message in branch if message.get('role') == 'user'}
    authors = {author.id: author.name for author in await Users.get_users_by_user_ids(
        [author_id for author_id in author_ids if author_id], db=db
    )} if author_ids else {}
    candidates = []
    for previous in pending:
        task = await db.get(CareTask, previous.id)
        if not task or task.status != 'pending' or task.announced_at is None:
            continue
        marker = next((index for index in range(len(branch) - 1, -1, -1)
                       if (branch[index].get('meta') or {}).get('care_task_id') == task.id), None)
        if marker is None:
            continue
        dismissed = (await db.scalars(select(CareDocument).where(
            CareDocument.resident_id == resident.id, CareDocument.kind == 'followup_candidate',
            CareDocument.status == 'dismissed',
            CareDocument.source['task_id'].as_string() == task.id,
        ))).all()
        ignored = {(message['id'], message['content'])
                   for candidate in dismissed for message in candidate.source.get('messages', [])}
        replies = []
        for message in branch[marker + 1:]:
            if (message.get('meta') or {}).get('care_task_id'):
                break
            text = message.get('content')
            if message.get('role') == 'user' and isinstance(text, str) and text.strip():
                if (message['id'], text) in ignored:
                    continue
                replies.append({
                    'id': message['id'], 'content': text,
                    'author_id': message.get('user_id'),
                    'author': authors.get(message.get('user_id')) or '团队成员',
                    'timestamp': message.get('timestamp'),
                })
        body = '\n\n'.join(message['content'] for message in replies)
        # Longer conversations remain available in the thread and the existing feedback form.
        if not body or len(body) > 10000:
            continue
        source = {'chat_id': resident.chat_id, 'task_id': task.id, 'task_revision': task.revision,
                  'messages': replies}
        fingerprint = digest(source)
        query = select(CareDocument).where(
            CareDocument.resident_id == resident.id, CareDocument.kind == 'followup_candidate',
            CareDocument.input_digest == fingerprint,
        )
        candidate = await db.scalar(query)
        if candidate is None:
            now = int(time.time())
            candidate = CareDocument(
                id=str(uuid4()), resident_id=resident.id, kind='followup_candidate',
                input_digest=fingerprint, source=source, status='proposed', body=body,
                author_id=user.id, author_name=user.name, created_at=now, updated_at=now,
            )
            db.add(candidate)
            await db.flush()
        if candidate.status == 'proposed':
            candidates.append({'id': candidate.id, 'task_id': task.id, 'body': candidate.body,
                               'messages': candidate.source['messages']})
    return candidates


async def source_snapshot(resident, user_id):
    from open_webui.models.files import Files
    from open_webui.models.users import Users
    from open_webui.utils.access_control.files import has_access_to_file

    async with get_async_db() as db:
        state = await db.get(CareState, resident.id)
        plan = await db.get(CareDocument, state.active_plan_id) if state and state.active_plan_id else None
        tasks = (await db.scalars(
            select(CareTask).where(CareTask.resident_id == resident.id)
            .order_by(CareTask.created_at.desc(), CareTask.id.desc()).limit(20)
        )).all()
        feedback = (await db.scalars(
            select(Feedback).where(Feedback.resident_id == resident.id)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc()).limit(5)
        )).all()
        source = {
            'client': {'name': resident.name, 'number': resident.number},
            'verified_summary': resident.summary, 'summary_revision': resident.revision,
            'intake_revision': state.revision if state else 1,
            'reported_intake': state.intake if state else {},
            'recorded_notes': await recorded_notes(db, resident.id),
            'field_labels': LABELS,
            'active_plan': {'id': plan.id, 'body': plan.adopted_body, 'adopted_at': plan.adopted_at} if plan else None,
            'followups': [task_card(task) for task in tasks],
            'feedback': [{'author': item.author_name, 'body': item.body, 'time': item.created_at} for item in feedback],
            'methodology_version': BASELINE['methodology_version'],
            'methodology_digest': BASELINE['methodology_digest'],
            'care_prompt_contract': master_evidence('wellness'),
            'reasoning_framework': BASELINE['reasoning_framework'],
        }
    chat = await Chats.get_chat_by_id(resident.chat_id)
    if not chat:
        raise HTTPException(409, '共享会话暂不可用')
    raw_branch = conversation_branch(chat)
    author_ids = {message.get('user_id') for message in raw_branch if message.get('user_id')}
    authors = {author.id: author.name for author in await Users.get_users_by_user_ids(list(author_ids))}
    branch = [
        {
            'id': message['id'], 'role': message.get('role'), 'content': message.get('content', ''),
            'files': message.get('files') or [], 'timestamp': message.get('timestamp'),
            'author_id': message.get('user_id'),
            'author': authors.get(message.get('user_id')) if message.get('role') == 'user' else '中医辅助',
        }
        for message in raw_branch
    ]
    source['history_scope'] = {'total_turns': len(branch), 'included_turns': min(24, len(branch))}
    source['recent_conversation'] = branch[-24:]
    source['conversation_digest'] = conversation_digest(branch)
    # Include extracted source text, authorized through the shared chat's existing file rules.
    files = {}
    for message in branch:
        for item in message['files']:
            if item.get('type') == 'file' and item.get('id'):
                files[item['id']] = item
    user = await Users.get_user_by_id(user_id)
    attachments = []
    for file_id in list(files)[-6:]:
        if user and await has_access_to_file(file_id, 'read', user):
            file = await Files.get_file_by_id(file_id)
            if file:
                text = (file.data or {}).get('content') or ''
                attachments.append({'id': file_id, 'name': file.filename, 'text': text[:12000],
                                    'excerpt': len(text) > 12000})
    source['attachment_excerpts'] = attachments
    return source


def generation_prompt(kind):
    role = master_prompt(kind) + '\n\n本次任务说明：'
    if kind == 'guidance':
        return role + (
            '根据档案和最近对话以及 conversation_policy 决定本次引导。focused_followup 时提出最值得跟进的1至2个具体问题；'
            'plan_first 时用一段短文引导先生成初步康养方案，缺口后补，不继续提问；safety_review 时优先处理风险。'
            '优先处理到期任务、方案执行反馈和会影响判断的信息缺口，已明确回答且未发生变化的内容不重复问。'
            '用简短自然的一段话提问，不列举内部数据状态或说明系统流程。'
            '只有确有既往会话时才谈与上次对话的关系。'
            '不要生成诊断、方案、已执行结论或未经确认的安排。'
        )
    if kind == 'intake':
        return role + (
            '请把本次尚未整理的会话资料写成简短、可由医护核对的档案记录草稿，使用自然 Markdown 正文。'
            '以已有记录为背景，优先整理其后新增或更正的客户目标、健康情况、用药、生活习惯及实际变化。'
            '每项注明是谁在何时报告，必要时保留关键原话；档案摘录注明文件来源。'
            '账号署名代表录入或报告者，不默认是档案本人；未明确是否代录时保留这个不确定性。'
            '正文只整理实际新增或更正的信息，控制在几段短文；未涉及的问卷项目不逐项列出。'
            '客户不知道、记不清、否认和稍后补充需照实区分，矛盾并列等待核对。'
            '助手回复和模型猜测不能变成客户既往史、用药史、诊断或已执行事实。'
            '不复述助手的提问、计算过程或内部记录状态说明。'
            '不新增建议、诊断或处方，不声称已经入档或临床核实。没有可整理的信息就明确说明。'
            '末尾用一句话提示下一项值得了解的信息，不要求填齐问卷。'
        )
    return role + (
        '本次是供医护团队审阅的完整分析与方案，充分展开主提示词中的三类临床任务，使用可读Markdown正文。'
        '分清中西医诊断与鉴别、可执行康养安排、医生参考的治疗辅助三部分；不是继续引导补问的短回复。'
        '已有事实支持初步诊断或有条件治疗候选时直接给出，不要求先取得全部舌脉、检查或执行批准。'
        '康养部分写明日程、具体动作/数量、频次、周期、观察指标、停止条件与复评。'
        '治疗辅助写出有依据的具体候选及成立条件，不能只写面诊后由医生决定；不把它混入可自行执行的康养任务。'
        '若确无依据提出某项诊断或治疗，说明该项关键缺口及补充后怎样继续，不编造证型、方药剂量或出处。'
        '本报告中的治疗内容始终为医生参考草稿；本工作区的康养采用操作不签署处方或授予治疗执行许可。'
        '资料来源、未知与自述否认按输入保留。草稿未审阅、未采用的说明只在需要处简短写一次。'
        '无需JSON或十辨机械分章；完整正文不做格式重试，不展示内部逐步推理。'
    )


async def generate_document(request, document_id, user):
    from open_webui.utils.chat import generate_chat_completion
    from open_webui.utils.models import get_all_models

    async with get_async_db() as db:
        document = await db.get(CareDocument, document_id)
        if not document or document.status != 'generating':
            return
        resident = await db.get(Resident, document.resident_id)
        if not resident or resident.deleted_at is not None:
            document.status = 'failed'
            document.body = '档案已移入回收站，本次整理已停止。'
            await db.commit()
            return
        source, kind, attempt_started = document.source, document.kind, document.updated_at
        resident_id = document.resident_id
    raw_result = None
    try:
        if not request.app.state.MODELS:
            await get_all_models(request, user=user)
        if not WORKSPACE_MODEL:
            raise ValueError('缺少工作台模型配置')
        prompt = generation_prompt(kind)
        policy = consultation_policy(source.get('recent_conversation', []), {
            'reported_intake': source.get('reported_intake', {}),
            'adopted_plan_at': (source.get('active_plan') or {}).get('adopted_at'),
        })
        source['conversation_policy'] = policy
        if kind == 'guidance' and policy['mode'] == 'plan_first':
            prompt += '本轮已到补问预算或客户希望先看建议。不要继续提问，用一段短文引导先基于当前资料生成初步康养方案，缺失资料后补；本任务不直接代替方案正文。'
        if kind == 'guidance' and not source['recent_conversation'] and not source['active_plan']:
            prompt += '当前是初次了解情况，尚无历史会话或采用的方案。直接围绕已报告的目标补问。'
        result = await generate_chat_completion(request, {
            'model': WORKSPACE_MODEL, 'stream': False, 'max_tokens': 24000 if kind == 'wellness' else 12000,
            'messages': [
                {'role': 'system', 'content': prompt},
                {'role': 'user', 'content': json.dumps(source, ensure_ascii=False)},
            ],
            'metadata': {'task': 'customer_care_' + kind, 'chat_id': resident.chat_id,
                         'care_document_id': document_id,
                         'care_context_inventory': {'methodology_injected': True,
                             'master_prompt': master_evidence(kind), 'conversation_policy': policy,
                             'methodology_version': BASELINE.get('methodology_version', BASELINE.get('version')),
                             'source_snapshot_sha256': digest(source),
                             'attachment_excerpts': [{'id': f['id'], 'excerpt': f['excerpt'], 'characters': len(f['text'])}
                                                     for f in source.get('attachment_excerpts', [])]}},
        }, user=user)
        raw_result = result if isinstance(result, dict) else None
        if not isinstance(result, dict):
            raise ValueError('模型未返回完整正文')
        body = result['choices'][0]['message'].get('content') or ''
        if not body.strip():
            raise ValueError('模型返回了空正文')
        status = 'failed' if result['choices'][0].get('finish_reason') == 'length' else 'ready'
    except Exception as error:
        frames = [(Path(frame.filename).name, frame.lineno, frame.name) for frame in traceback.extract_tb(error.__traceback__)]
        log.warning('Customer care generation failed for %s (%s, frames=%s)', document_id, type(error).__name__, frames)
        body, status = '本次整理未完成，已保存的信息仍可使用。请稍后重试。', 'failed'
    async with get_async_db() as db:
        # A generation accepted before permanent deletion must not recreate
        # a document/attempt after its customer has been removed.
        if db.bind.dialect.name == 'sqlite':
            from sqlalchemy import text
            await db.execute(text('BEGIN IMMEDIATE'))
        if await db.scalar(select(Resident.id).where(Resident.id == resident_id).with_for_update()) is None:
            return
        if raw_result is not None:
            db.add(CareDocument(
                id=str(uuid4()), resident_id=resident_id, kind='generation_attempt',
                input_digest=str(uuid4()), source={'document_id': document_id, 'started_at': attempt_started},
                status=status, body=json.dumps(raw_result, ensure_ascii=False),
                author_id=user.id, author_name=user.name,
                created_at=int(time.time()), updated_at=int(time.time()),
            ))
        await db.execute(update(CareDocument).where(
            CareDocument.id == document_id, CareDocument.status == 'generating',
            CareDocument.updated_at == attempt_started,
        ).values(body=body, status=status, updated_at=int(time.time())))
        await db.commit()


async def companion_context(resident_id):
    """Supplement normal chat without turning a reported answer into a confirmed fact."""
    async with get_async_db() as db:
        state = await db.get(CareState, resident_id)
        plan = await db.get(CareDocument, state.active_plan_id) if state and state.active_plan_id else None
        tasks = (await db.scalars(
            select(CareTask).where(CareTask.resident_id == resident_id)
            .order_by(CareTask.updated_at.desc()).limit(10)
        )).all()
        return {
            'reported_intake': state.intake if state else {}, 'field_labels': LABELS,
            'initial_collection': collection_card(await db.get(CareDocument, intake_progress_id(resident_id))),
            'recorded_notes': await recorded_notes(db, resident_id),
            'adopted_wellness_plan': plan.adopted_body if plan else None,
            'adopted_plan_at': plan.adopted_at if plan else None,
            'followups': [task_card(task) for task in tasks],
        }


async def dispatch_due_followups(app):
    """Use the existing scheduler. A fixed task message is committed once with its marker."""
    from open_webui.socket.main import sio
    from open_webui.tasks import has_active_tasks
    from open_webui.utils.customer_purge import process_file_cleanup

    await process_file_cleanup()

    now = int(time.time())
    async with get_async_db() as db:
        rows = (await db.execute(
            select(CareTask.id, Resident.chat_id).join(Resident, CareTask.resident_id == Resident.id)
            .where(Resident.group_id == WORKSPACE_GROUP, Resident.deleted_at.is_(None), CareTask.status == 'pending',
                   CareTask.due_at <= now, CareTask.announced_at.is_(None)).limit(20)
        )).all()
    for task_id, chat_id in rows:
        if await has_active_tasks(app.state.redis, chat_id):
            continue
        async with Chats._chat_transaction(chat_id, allow_deleted_resident=True) as (db, chat):
            if not chat:
                continue
            active = await db.scalar(select(Resident.id).where(
                Resident.chat_id == chat_id, Resident.deleted_at.is_(None),
            ))
            if not active:
                continue
            changed = await db.execute(update(CareTask).where(
                CareTask.id == task_id, CareTask.status == 'pending', CareTask.due_at <= now,
                CareTask.announced_at.is_(None),
            ).values(announced_at=now))
            if changed.rowcount != 1:
                continue
            task = await db.get(CareTask, task_id)
            message_id = str(uuid5(NAMESPACE_URL, 'customer-care-followup:' + task_id + ':' + str(task.due_at)))
            parent_id = chat.current_message_id
            messages = await ChatMessages.get_messages_map_by_chat_id(chat_id, db=db) or {}
            if parent_id in messages:
                parent = messages[parent_id]
                parent['childrenIds'] = list(dict.fromkeys([*(parent.get('childrenIds') or []), message_id]))
                await ChatMessages.upsert_message(parent_id, chat_id, parent.get('user_id') or chat.user_id, parent, db=db)
            await ChatMessages.upsert_message(message_id, chat_id, WORKSPACE_OWNER, {
                'id': message_id, 'role': 'assistant', 'content': '到了约定的跟进时间。\n\n' + task.question,
                'parentId': parent_id, 'childrenIds': [], 'done': True, 'timestamp': now,
                'modelName': '中医辅助', 'meta': {'care_task_id': task_id, 'source': 'scheduled_followup'},
            }, db=db)
            chat.current_message_id = message_id
            chat.updated_at = now
        await sio.emit('events', {'chat_id': chat_id, 'data': {'type': 'chat:reload'}}, room='chat:' + chat_id)
