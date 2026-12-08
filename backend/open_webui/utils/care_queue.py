"""One durable generation lane per archive, shared by every account and device."""
import asyncio
from contextlib import nullcontext
import copy
import hashlib
import json
import logging
import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from starlette.requests import Request
from sqlalchemy import select, update, func, text
from sqlalchemy.exc import IntegrityError
from open_webui.internal.db import get_async_db
from open_webui.models.care_queue import CareChatLane, CareChatRequest
from open_webui.models.hospital import Resident
from open_webui.utils.care_queue_scope import CareQueueExecution, execution_scope
from open_webui.utils.care_workspace import authorized_workspace, hospital_scope

log=logging.getLogger(__name__)
PROCESS_ID=str(uuid4())
TERMINAL={'completed','failed','cancelled'}


def native_payload(payload):
    """Client input cannot create durable server-only recovery instructions."""
    return {key:copy.deepcopy(value) for key,value in payload.items()
        if key not in ('_usage_recovery_pending','_usage_recovery_actor')}


def job_card(row):
    message=(row.payload or {}).get('user_message') or {}
    return {'id':row.id,'sequence':row.sequence,'resident_id':row.resident_id,'hospital_id':row.hospital_id,
        'actor_id':row.actor_id,'actor_name':row.actor_name,'kind':row.kind,'status':row.status,
        'content':str(message.get('content',''))[:400],'created_at':row.created_at,'updated_at':row.updated_at,'error':row.error}


async def notify(chat_id):
    from open_webui.socket.main import sio
    try:
        await sio.emit('events',{'chat_id':chat_id,'data':{'type':'care:queue'}},room='chat:'+chat_id)
    except Exception:
        # Acceptance is already committed. A notification outage must never turn
        # an accepted request into an apparent failure and invite double sending.
        log.exception('Care queue notification deferred chat=%s', chat_id)


async def reconcile_recovered_usage(request_id):
    """Retryable sidecar finalization after the durable explicit recovery action."""
    from open_webui.utils.care_usage import UsageStore
    try:
        async with get_async_db() as db:
            row=await db.scalar(select(CareChatRequest).where(CareChatRequest.id==request_id))
            if not row or not row.payload.get('_usage_recovery_pending'):
                return
            resident=await db.get(Resident,row.resident_id)
            if not resident:
                return
            binding=(row.id,row.resident_id,resident.chat_id,row.payload['_usage_recovery_actor'])
        await asyncio.to_thread(UsageStore().interrupt_queue,*binding)
        async with get_async_db() as db:
            row=await db.scalar(select(CareChatRequest).where(CareChatRequest.id==request_id).with_for_update())
            if row and row.payload.get('_usage_recovery_pending'):
                row.payload={key:value for key,value in row.payload.items()
                    if key not in ('_usage_recovery_pending','_usage_recovery_actor')}
                await db.commit()
    except Exception as error:
        # The clinical recovery is already committed. Do not turn it into a
        # failed HTTP response; the durable marker permits the worker to retry.
        log.error('Care recovered usage pending request=%s error_type=%s',request_id,type(error).__name__)


async def cancel_request(app, request_id, user, *, resident_id=None, recover=False, confirmed_stopped=False):
    """Do not release a running lane until its executor acknowledges stopping."""
    from open_webui.models.chat_messages import ChatMessages
    from open_webui.tasks import tasks, stop_task
    from open_webui.utils.care_outbox import add_event
    stop_running=False
    async with get_async_db() as db:
        if db.bind.dialect.name=='sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        row=await db.scalar(select(CareChatRequest).where(CareChatRequest.id==request_id).with_for_update())
        if not row or (resident_id and row.resident_id!=resident_id):
            raise HTTPException(404,'未找到排队请求')
        await authorized_workspace(user.id,row.hospital_id)
        resident=await db.get(Resident,row.resident_id)
        if not resident or resident.deleted_at is not None:
            raise HTTPException(410,'档案已移入回收站')
        if row.actor_id!=user.id and user.role!='admin':
            raise HTTPException(403,'只能处理本人提交的请求')
        if row.status in TERMINAL:
            return job_card(row)
        lane=await db.get(CareChatLane,row.resident_id,with_for_update=True)
        if row.status=='running':
            # Commit/close before awaiting cancellation: the executor must be
            # able to acquire the same transaction to finalize the lane.
            stop_running=True
        else:
            if row.status=='recovery_required':
                live=tasks.get(row.id)
                if not recover or not confirmed_stopped or (live and not live.done()):
                    raise HTTPException(409,'需先确认上一次执行已经结束，再恢复队列')
            elif recover:
                raise HTTPException(409,'当前请求不需要恢复')
            replies={item.get('message_id') for item in row.payload.get('message_ids') or [] if isinstance(item,dict)}
            if row.payload.get('id'):
                replies.add(row.payload['id'])
            for message_id in replies:
                messages=await ChatMessages.get_messages_map_by_message_ids(resident.chat_id,[message_id],db=db)
                message=messages.get(message_id)
                if not message or message.get('done') is not False:
                    continue
                output=copy.deepcopy(message.get('output') or [])
                from open_webui.utils.tool_approval import pending_tool_calls
                for call in pending_tool_calls(output):
                    call['status']='rejected';call.pop('approved',None)
                    call_id=call.get('call_id') or call.get('id')
                    output.append({'type':'function_call_output','id':'fco_'+call_id,'call_id':call_id,
                        'status':'rejected','output':[{'type':'input_text','text':'本轮已由操作人停止，工具未执行。'}]})
                from open_webui.utils.care_stream_checkpoint import interrupted_reply_patch
                await ChatMessages.upsert_message(message_id,resident.chat_id,message.get('user_id') or row.actor_id,
                    interrupted_reply_patch(message,row.id,output),db=db)
            row.status='failed' if recover else 'cancelled'
            if recover:
                from open_webui.utils.care_usage import enabled as usage_enabled
                if usage_enabled():
                    row.payload={**row.payload,'_usage_recovery_pending':True,'_usage_recovery_actor':user.id}
            row.error='已确认旧执行结束，可重新发送' if recover else '已取消本次请求'
            row.updated_at=int(time.time())
            if lane and lane.active_request_id==row.id:
                lane.active_request_id=None;lane.fence+=1
            if row.kind=='document':
                from open_webui.models.customer_care import CareDocument
                document=await db.get(CareDocument,row.payload['document_id'])
                if document and document.status=='generating':
                    document.status='failed';document.body=row.error
            add_event(db,resident.chat_id,'chat:reload')
        await db.commit()
        result=job_card(row);chat_id=resident.chat_id
    if recover:
        await reconcile_recovered_usage(request_id)
    if stop_running:
        stopped=await stop_task(app.state.redis,request_id)
        if not stopped.get('status'):
            raise HTTPException(409,'执行状态正在同步，请稍后再停止；队列仍保持串行')
        async with get_async_db() as db:
            result=job_card(await db.scalar(select(CareChatRequest).where(CareChatRequest.id==request_id)))
    await notify(chat_id)
    return result


async def enqueue_approval(chat_id, message_id, command, user):
    """Persist a human tool decision before executing or resuming anything."""
    from open_webui.models.chats import Chats
    from open_webui.utils.tool_approval import pending_tool_calls
    chat = await Chats.get_accessible_chat_by_id(chat_id, user, permission='write')
    if not chat:
        raise HTTPException(404, '未找到可访问的档案会话')
    message = (chat.chat.get('history', {}).get('messages') or {}).get(message_id, {})
    if message.get('user_id') != user.id:
        raise HTTPException(403, '请由请求发起人确认工具操作')
    async with get_async_db() as db:
        if db.bind.dialect.name == 'sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        resident = await db.scalar(select(Resident).where(Resident.chat_id == chat_id))
        if resident is None:
            return None
        lane = await db.scalar(select(CareChatLane).where(CareChatLane.resident_id == resident.id).with_for_update())
        row = await db.scalar(select(CareChatRequest).where(CareChatRequest.id == lane.active_request_id)) if lane else None
        if not row or row.actor_id != user.id:
            raise HTTPException(409, '未找到本次等待确认的请求')
        expected_replies = {row.payload.get('id')}
        expected_replies.update(item.get('message_id') for item in row.payload.get('message_ids') or [] if isinstance(item,dict))
        if message_id not in expected_replies or (message.get('meta') or {}).get('task_id') != row.id:
            raise HTTPException(409, '该工具确认不属于当前正在等待的请求')
        decision = {'message_id': message_id, 'command': command.model_dump()}
        if row.status in ('resume_queued', 'running') and (row.payload or {}).get('_approval') == decision:
            return {'status': True, 'chat_id': chat_id, 'task_ids': [row.id]}
        if row.status != 'waiting_approval' or not any(
            call.get('call_id') == command.call_id or call.get('id') == command.call_id
            for call in pending_tool_calls(message.get('output') or [])
        ):
            raise HTTPException(409, '工具确认状态已变化，请刷新后查看')
        row.payload = {**row.payload, '_approval': decision}
        row.status = 'resume_queued'
        row.updated_at = int(time.time())
        await db.commit()
        result = {'status': True, 'chat_id': chat_id, 'task_ids': [row.id]}
    await notify(chat_id)
    return result


async def enqueue_native(request,payload,user):
    """Return None for personal/non-archive calls; always enqueue archive user turns."""
    chat_id=payload.get('chat_id')
    if not isinstance(chat_id,str):
        return None
    async with get_async_db() as db:
        resident=await db.scalar(select(Resident).where(Resident.chat_id==chat_id))
    if resident is None:
        return None
    await authorized_workspace(user.id,resident.group_id)
    if resident.deleted_at is not None:
        raise HTTPException(410,'档案已移入回收站')
    from open_webui.models.chats import Chats
    from open_webui.models.auths import Auths
    if not await Chats.has_chat_access(chat_id,user,permission='write'):
        raise HTTPException(404,'未找到可继续的档案会话')
    message=payload.get('user_message')
    if not isinstance(message,dict) or not message.get('id'):
        raise HTTPException(409,'请在档案主会话中追加消息；历史修改请记录为补充更正')
    try:
        identifier=str(UUID(message['id']))
    except (ValueError,TypeError,AttributeError):
        raise HTTPException(422,'请求编号无效')
    values=native_payload(payload)
    values['queue']=False
    # Hospital knowledge is shared and versioned separately from personal memory.
    values['features'] = {**(values.get('features') or {}), 'memory': False}
    values['user_message'].pop('meta',None)
    values['user_message']['id'] = identifier
    response_entries = values.get('message_ids')
    if isinstance(response_entries,dict):
        response_entries = [{'model_id':key,'message_id':value} for key,value in response_entries.items()]
    elif response_entries is None:
        response_entries = [{'model_id':values.get('model'),'message_id':values.get('id')}]
    if not isinstance(response_entries,list) or len(response_entries) != 1 or not isinstance(response_entries[0],dict):
        raise HTTPException(422,'同一档案每轮请选择一个中医辅助模型')
    entry = response_entries[0]
    if entry.get('model_id') != values.get('model'):
        raise HTTPException(422, '本轮模型与回复请求不匹配')
    try:
        response_id = str(UUID(entry.get('message_id')))
    except (ValueError,TypeError,AttributeError):
        raise HTTPException(422, '回复请求编号无效')
    if response_id == identifier:
        raise HTTPException(422, '消息与回复请求编号不能相同')
    values['id'] = response_id
    values['message_ids'] = [{'model_id':values['model'],'message_id':response_id}]
    if len(json.dumps(values,ensure_ascii=False).encode())>4*1024*1024:
        raise HTTPException(413,'本次内容过大，请通过档案附件上传')
    stable={'model':values.get('model'),'content':message.get('content'),'files':message.get('files'),
        'params':values.get('params'),'features':values.get('features'),'tool_ids':values.get('tool_ids')}
    digest=hashlib.sha256(json.dumps(stable,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    auth=await Auths.get_auth_by_id(user.id)
    now=int(time.time())
    async with get_async_db() as db:
        if db.bind.dialect.name=='sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        existing=await db.scalar(select(CareChatRequest).where(CareChatRequest.id==identifier))
        if existing:
            if existing.actor_id!=user.id or existing.resident_id!=resident.id or existing.input_digest!=digest:
                raise HTTPException(409,'该请求编号已用于其他内容')
            return {'status':True,'queued':existing.status not in TERMINAL,'chat_id':chat_id,
                'request_id':identifier,'task_ids':[],'care_request':job_card(existing)}
        from open_webui.models.chat_messages import ChatMessages
        if await ChatMessages.get_messages_map_by_message_ids(chat_id,[identifier,response_id],db=db):
            raise HTTPException(409, '历史消息不能重新分叉生成，请追加一条补充或更正')
        lane=await db.scalar(select(CareChatLane).where(CareChatLane.resident_id==resident.id).with_for_update())
        if lane is None:
            db.add(CareChatLane(resident_id=resident.id,active_request_id=None,fence=0,heartbeat=0))
        count=await db.scalar(select(func.count()).select_from(CareChatRequest).where(
            CareChatRequest.resident_id==resident.id,CareChatRequest.status.not_in(TERMINAL)))
        if count>=30:
            raise HTTPException(429,'本档案排队请求较多，请稍后再发；本次尚未受理')
        from open_webui.models.chats import ChatFile
        from open_webui.models.files import Files
        from open_webui.utils.access_control.files import has_access_to_file
        from open_webui.utils.care_file_scope import bind_archive_file
        from open_webui.utils.care_workspace import hospital_scope
        workspace=await authorized_workspace(user.id,resident.group_id)
        files={item['id'] for item in [*(values.get('files') or []),*(values['user_message'].get('files') or [])]
            if isinstance(item,dict) and isinstance(item.get('id'),str)}
        with hospital_scope(workspace):
            for file_id in sorted(files):
                file=await Files.get_file_by_id(file_id,db=db)
                if file and (file.meta or {}).get('legacy_active') is False:
                    raise HTTPException(409,'此附件已在原系统撤回，请核对后重新选择当前资料')
                if not file or (user.role!='admin' and not await has_access_to_file(file_id,'read',user,db=db)):
                    raise HTTPException(404,'本次附件暂不可访问，请重新选择资料')
                await bind_archive_file(db,file_id,chat_id,user)
                if not await db.scalar(select(ChatFile.id).where(ChatFile.chat_id==chat_id,ChatFile.file_id==file_id)):
                    db.add(ChatFile(id=str(uuid4()),user_id=user.id,chat_id=chat_id,message_id=identifier,file_id=file_id,
                        created_at=now,updated_at=now))
        row=CareChatRequest(id=identifier,resident_id=resident.id,hospital_id=resident.group_id,
            actor_id=user.id,actor_name=user.name,session_stamp=auth.session_stamp if auth else None,
            kind='chat',payload=values,input_digest=digest,status='queued',fence=0,
            created_at=now,updated_at=now)
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            # Another identical submit may have committed while this transaction was waiting.
            prior=await db.scalar(select(CareChatRequest).where(CareChatRequest.id==identifier))
            if prior and prior.actor_id==user.id and prior.resident_id==resident.id and prior.input_digest==digest:
                return {'status':True,'queued':True,'chat_id':chat_id,'request_id':identifier,'task_ids':[],'care_request':job_card(prior)}
            raise HTTPException(409,'请求状态已变化，请查看排队列表后重试')
        card=job_card(row)
    await notify(chat_id)
    return {'status':True,'queued':count>0,'chat_id':chat_id,'request_id':identifier,'task_ids':[identifier] if count==0 else [],
        'care_request':card,'waiting_ahead':count}


async def claim(resident_id):
    async with get_async_db() as db:
        if db.bind.dialect.name=='sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        lane=await db.scalar(select(CareChatLane).where(CareChatLane.resident_id==resident_id).with_for_update())
        if lane is None:
            return None
        if lane.active_request_id:
            row = await db.scalar(select(CareChatRequest).where(CareChatRequest.id == lane.active_request_id,
                CareChatRequest.status == 'resume_queued'))
        else:
            row=await db.scalar(select(CareChatRequest).where(CareChatRequest.resident_id==resident_id,
                CareChatRequest.status=='queued').order_by(CareChatRequest.sequence).limit(1))
        if row is None:
            return None
        lane.fence+=1
        lane.active_request_id=row.id
        lane.heartbeat=int(time.time())
        row.status='running';row.fence=lane.fence;row.owner_process=PROCESS_ID;row.updated_at=lane.heartbeat
        await db.commit()
        return {'id':row.id,'resident_id':row.resident_id,'hospital_id':row.hospital_id,'actor_id':row.actor_id,
            'session_stamp':row.session_stamp,'payload':copy.deepcopy(row.payload),'kind':row.kind,'fence':row.fence}


async def enqueue_document(resident_id,document_id,user,db=None):
    from open_webui.models.auths import Auths
    from open_webui.models.customer_care import CareDocument
    auth=await Auths.get_auth_by_id(user.id)
    now=int(time.time())
    owns_transaction = db is None
    async with nullcontext(db) if db is not None else get_async_db() as db:
        if owns_transaction and db.bind.dialect.name=='sqlite':
            await db.execute(text('BEGIN IMMEDIATE'))
        resident=await db.get(Resident,resident_id)
        document=await db.get(CareDocument,document_id)
        if not resident or resident.deleted_at is not None or not document or document.resident_id!=resident_id:
            raise HTTPException(404,'档案或生成任务不可用')
        if not await db.get(CareChatLane,resident_id):
            db.add(CareChatLane(resident_id=resident_id,active_request_id=None,fence=0,heartbeat=0))
        identifier=str(uuid4())
        document.source={**document.source,'queue_request_id':identifier}
        db.add(CareChatRequest(id=identifier,resident_id=resident_id,hospital_id=resident.group_id,actor_id=user.id,
            actor_name=user.name,session_stamp=auth.session_stamp if auth else None,kind='document',
            payload={'document_id':document_id,'document_kind':document.kind},input_digest=document.input_digest,
            status='queued',fence=0,created_at=now,updated_at=now))
        if owns_transaction:
            await db.commit()
        else:
            await db.flush()
    if owns_transaction:
        await notify(resident.chat_id)
    return identifier


async def finish(job,status,error=None):
    async with get_async_db() as db:
        lane=await db.scalar(select(CareChatLane).where(CareChatLane.resident_id==job['resident_id']).with_for_update())
        if not lane or lane.active_request_id!=job['id'] or lane.fence!=job['fence']:
            return
        await db.execute(update(CareChatRequest).where(CareChatRequest.id==job['id'],CareChatRequest.fence==job['fence']).values(
            status=status,error=error,updated_at=int(time.time())))
        if status in TERMINAL:
            lane.active_request_id=None
            if job['kind'] == 'document' and status != 'completed':
                from open_webui.models.customer_care import CareDocument
                await db.execute(update(CareDocument).where(CareDocument.id == job['payload']['document_id'],
                    CareDocument.status == 'generating').values(status='failed', body=error or '本次生成已停止'))
        if status in TERMINAL or status == 'recovery_required':
            from open_webui.utils.care_outbox import add_event
            resident = await db.get(Resident, job['resident_id'])
            if resident:
                add_event(db, resident.chat_id, 'chat:reload')
        lane.heartbeat=int(time.time())
        await db.commit()


async def execute(app,job):
    from open_webui.models.users import Users
    from open_webui.models.auths import Auths
    from open_webui.models.chats import Chats
    from open_webui.utils.subagents import _build_request
    from open_webui.utils.session_records import has_pending_tool_approval
    from open_webui.main import chat_completion
    chat_id=None
    try:
        user=await Users.get_user_by_id(job['actor_id'])
        auth=await Auths.get_auth_by_id(job['actor_id'])
        if not user or not auth or not auth.active or user.role not in ('user','admin') or auth.session_stamp!=job['session_stamp']:
            raise HTTPException(403,'账号状态已变化，请重新登录后发送')
        workspace=await authorized_workspace(user.id,job['hospital_id'])
        async with get_async_db() as db:
            resident=await db.get(Resident,job['resident_id'])
            if not resident or resident.deleted_at is not None or resident.group_id!=job['hospital_id']:
                raise HTTPException(410,'档案已删除或归属已变化')
            chat_id=resident.chat_id
        chat=await Chats.get_chat_by_id(chat_id)
        if not chat:
            raise HTTPException(404,'档案会话不可用')
        source=Request({'type':'http','method':'POST','path':'/api/chat/completions','headers':[],
            'query_string':b'','app':app,'server':('127.0.0.1',80),'scheme':'http'})
        request=await _build_request(source,user.id,internal=False)
        scope=CareQueueExecution(job['id'],resident.id,chat_id,job['fence'])
        request.state.care_queue_execution=scope
        payload=job['payload']
        if job['kind'] == 'expert_delivery':
            from open_webui.utils.care_expert import deliver_opinion
            with hospital_scope(workspace), execution_scope(scope):
                await deliver_opinion(job, user)
            await finish(job, 'completed')
            return
        if job['kind']=='document':
            from open_webui.utils.customer_care import generate_document, source_snapshot, material_fingerprint
            from open_webui.models.customer_care import CareDocument
            with hospital_scope(workspace),execution_scope(scope):
                refreshed = await source_snapshot(resident, user.id)
                async with get_async_db() as db:
                    from open_webui.utils.care_queue_scope import guard_execution
                    await guard_execution(db, chat_id)
                    document = await db.get(CareDocument, payload['document_id'])
                    if not document or document.status != 'generating':
                        raise HTTPException(409, '生成任务状态已变化')
                    material_digest = material_fingerprint(refreshed)
                    reused = await db.scalar(select(CareDocument).where(CareDocument.resident_id == resident.id,
                        CareDocument.kind == document.kind, CareDocument.id != document.id, CareDocument.status == 'ready',
                        CareDocument.source['material_digest'].as_string() == material_digest).limit(1))
                    refreshed['material_digest'] = material_digest
                    refreshed['queue_request_id'] = job['id']
                    refreshed['accepted_input_digest'] = document.input_digest
                    if reused:
                        refreshed['reused_document_id'] = reused.id
                        document.status = 'ready'; document.body = reused.body
                    from open_webui.utils.care_workflow import for_document
                    # A reused body retains its own original display evidence.
                    # Older reports without a snapshot must never inherit today's state.
                    refreshed['_display_workflow'] = await for_document(db, resident.id, reused)
                    document.source = refreshed
                    await db.commit()
                if not reused:
                    await generate_document(request,payload['document_id'],user)
            async with get_async_db() as db:
                document=await db.get(CareDocument,payload['document_id'])
                complete=bool(document and document.status=='ready')
            await finish(job,'completed' if complete else 'failed',None if complete else '本次分析未完成，请查看草稿状态')
            return
        approval = payload.pop('_approval', None)
        if approval:
            from open_webui.utils.tool_approval import resolve_tool_call_output, ResolveToolCallForm, build_tool_approval_resume_payload
            with hospital_scope(workspace), execution_scope(scope):
                resolution = await resolve_tool_call_output(chat_id, approval['message_id'],
                    ResolveToolCallForm(**approval['command']), user)
            if resolution['resume'] is None:
                await finish(job, 'waiting_approval', '等待其余工具操作确认')
                return
            request.state.tool_approval_resume = (chat_id, approval['message_id'], resolution['resume'])
            payload = await build_tool_approval_resume_payload(chat_id, approval['message_id'], chat=resolution['chat'])
        else:
            payload['parent_id']=chat.chat.get('history',{}).get('currentId')
        # ChatModel also keeps the authoritative current_message_id in its projection.
        if payload.get('user_message'):
            payload['user_message']['parentId']=payload['parent_id']
        payload['session_id']=payload.get('session_id') or 'care-worker-'+job['id']
        with hospital_scope(workspace),execution_scope(scope):
            await chat_completion(request,payload,user)
        response_ids=payload.get('message_ids')
        # The native handler consumes form keys, so inspect the committed branch instead.
        latest=await Chats.get_chat_by_id(chat_id)
        history=(latest.chat or {}).get('history',{}) if latest else {}
        reply=history.get('messages',{}).get(history.get('currentId'),{})
        if has_pending_tool_approval(reply.get('output')):
            await finish(job,'waiting_approval','等待发起人确认工具操作')
        elif reply.get('error'):
            await finish(job,'failed','本次生成未完成，请查看会话中的错误提示')
        elif reply.get('role')=='assistant' and reply.get('done'):
            await finish(job,'completed')
        else:
            await finish(job,'failed','未收到完整回复，可核对后重试')
    except asyncio.CancelledError:
        # A process shutdown does not prove an upstream call ended; require explicit recovery.
        interrupted = bool(getattr(app.state,'care_shutting_down',False))
        await asyncio.shield(finish(job,'recovery_required' if interrupted else 'cancelled',
            '生成被中断，确认旧执行结束后恢复队列' if interrupted else '已停止本次生成，部分回复不代表完整方案'))
        raise
    except HTTPException as error:
        await finish(job,'failed',str(error.detail))
    except Exception as error:
        log.error('Care queue execution failed request=%s error_type=%s',job['id'],type(error).__name__)
        await finish(job,'failed','生成未完成，请查看诊断记录后重试')
    finally:
        if chat_id:
            await notify(chat_id)
            from open_webui.socket.main import sio
            await sio.emit('events',{'chat_id':chat_id,'data':{'type':'chat:reload'}},room='chat:'+chat_id)


async def reconcile_pending_usage():
    """A bounded sidecar batch must not delay generation lanes or heartbeats."""
    try:
        async with get_async_db() as db:
            pending=(await db.scalars(select(CareChatRequest.id).where(
                CareChatRequest.status=='failed',CareChatRequest.payload['_usage_recovery_pending'].as_boolean()==True).limit(20))).all()
        for request_id in pending:
            await reconcile_recovered_usage(request_id)
    except Exception as error:
        log.error('Care usage recovery batch deferred error_type=%s',type(error).__name__)


async def worker_loop(app):
    """Database lanes coordinate workers; no automatic reclaim of uncertain running calls."""
    from open_webui.tasks import create_task
    active={};last_usage_recovery=0;usage_recovery=None
    while True:
        try:
            active={key:task for key,task in active.items() if not task.done()}
            if active:
                async with get_async_db() as db:
                    await db.execute(update(CareChatLane).where(CareChatLane.active_request_id.in_(list(active))).values(heartbeat=int(time.time())))
                    await db.commit()
            # A stale heartbeat blocks progress; it does not grant another worker permission to overlap it.
            async with get_async_db() as db:
                stale=(await db.scalars(select(CareChatLane.active_request_id).where(
                    CareChatLane.active_request_id.is_not(None),CareChatLane.heartbeat<int(time.time())-45))).all()
                if stale:
                    await db.execute(update(CareChatRequest).where(CareChatRequest.id.in_(stale),CareChatRequest.status=='running').values(
                        status='recovery_required',error='执行心跳已中断，请确认旧执行结束后恢复'))
                    await db.commit()
            from open_webui.utils.care_outbox import deliver_events
            await deliver_events()
            if time.monotonic()-last_usage_recovery>=5 and (usage_recovery is None or usage_recovery.done()):
                last_usage_recovery=time.monotonic()
                usage_recovery=asyncio.create_task(reconcile_pending_usage())
            if len(active)<4:
                async with get_async_db() as db:
                    from sqlalchemy import or_, and_
                    ids=(await db.scalars(select(CareChatRequest.resident_id).join(CareChatLane,
                        CareChatLane.resident_id == CareChatRequest.resident_id).where(or_(
                            and_(CareChatRequest.status == 'queued', CareChatLane.active_request_id.is_(None)),
                            and_(CareChatRequest.status == 'resume_queued', CareChatLane.active_request_id == CareChatRequest.id)))
                        .order_by(CareChatRequest.sequence).limit(60))).all()
                for resident_id in dict.fromkeys(ids):
                    if len(active)>=4:
                        break
                    job=await claim(resident_id)
                    if job:
                        async with get_async_db() as db:
                            resident=await db.get(Resident,resident_id)
                            chat_id=resident.chat_id if resident else None
                        _,task=await create_task(app.state.redis,execute(app,job),id=chat_id,task_id=job['id'])
                        active[job['id']]=task
            await asyncio.sleep(.5)
        except asyncio.CancelledError:
            if usage_recovery is not None:
                usage_recovery.cancel()
                await asyncio.gather(usage_recovery,return_exceptions=True)
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(),return_exceptions=True)
            raise
        except Exception:
            log.exception('Care queue dispatcher failed')
            await asyncio.sleep(2)
