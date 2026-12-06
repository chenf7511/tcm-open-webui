"""Real HTTP/DB negative tests, synthetic data, isolated QA only."""
import asyncio
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH')=='care-platform-qa-20261204'
    accounts=json.loads(Path('/tmp/care-qa-accounts.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=60) as client:
        headers={};users={}
        for role in ('admin','doctor','nurse','expert'):
            value=client.post('/api/v1/auths/signin',json={'email':role+'@workspace-qa.example.invalid',
                'password':accounts[role]}).raise_for_status().json()
            headers[role]={'Authorization':'Bearer '+value['token']};users[role]=value['id']
        run=uuid4().hex[:8];marker='BOUNDARY-'+run
        group=client.post('/api/v1/groups/create',headers=headers['admin'],json={
            'name':marker,'description':'Synthetic security regression'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add',headers=headers['admin'],json={
            'user_ids':[users[role] for role in ('doctor','nurse','expert')]}).raise_for_status()
        client.post('/api/v1/hospital/workspaces',headers=headers['admin'],json={
            'group_id':group,'name':marker,'owner_id':users['admin'],'model_id':'eval-tool-model'}).raise_for_status()
        for role in ('doctor','nurse','expert'):
            headers[role]['X-Care-Hospital-ID']=group
        resident=client.post('/api/v1/hospital/residents',headers=headers['doctor'],json={
            'name':marker,'number':marker}).raise_for_status().json()['resident']
        path='/api/v1/hospital/care/'+resident['id'];native='/api/v1/chats/'+resident['chat_id']
        assert client.get(native,headers=headers['admin']).status_code==404
        assert client.delete(native,headers=headers['admin']).status_code==404
        file_marker='ATTACHMENT-ONLY-'+uuid4().hex
        upload=client.post('/api/v1/files/',params={'process':'false'},headers=headers['doctor'],
            files={'file':(marker+'.txt',file_marker.encode(),'text/plain')}).raise_for_status().json()
        async def set_content():
            from open_webui.internal.db import get_async_db
            from open_webui.models.files import File
            async with get_async_db() as db:
                file=await db.get(File,upload['id']);file.data={**(file.data or {}),'content':file_marker};await db.commit()
        asyncio.run(set_content())
        def send(model='eval-tool-model',files=None,reply=None,user_id=None):
            mid=user_id or str(uuid4());rid=reply or str(uuid4())
            value={'model':model,'stream':True,'chat_id':resident['chat_id'],'session_id':'boundary-'+run,'id':rid,
                'message_ids':{model:rid},'user_message':{'id':mid,'role':'user','content':marker,'files':files or [],
                    'timestamp':int(time.time())},'messages':[{'role':'user','content':marker}],
                'features':{'native_tools':False,'memory':False}}
            return client.post('/api/chat/completions',headers=headers['doctor'],json=value),mid,rid
        def wait(identifier,status=None):
            for _ in range(150):
                values=client.get(path+'/requests',headers=headers['nurse']).raise_for_status().json()
                job=next((row for row in values['items'] if row['id']==identifier),None)
                if job and (job['status']==status if status else job['status'] in ('completed','cancelled','failed')):
                    return job
                time.sleep(.4)
            raise AssertionError(values)
        response,first,reply=send(files=[{'type':'file','id':upload['id'],'name':marker+'.txt','context':'full'}])
        assert response.status_code==202,response.text
        assert wait(first)['status']=='completed'
        from open_webui.utils.care_trace import read_events,read_blob
        provider=[item for item in read_events(resident['id'],100) if item.get('stage')=='provider' and item.get('request')]
        assert any(file_marker in read_blob(item['request']['sha256']).decode() for item in provider)
        assert client.get('/api/v1/files/'+upload['id']+'/content',headers=headers['nurse']).status_code==200
        assert send(reply=reply)[0].status_code==409
        response,running,_=send('eval-slow-model');assert response.status_code==202
        wait(running,'running')
        stopped=client.post(path+'/requests/'+running,headers=headers['doctor'],json={'action':'cancel'})
        assert stopped.status_code==200,stopped.text
        assert wait(running)['status']=='cancelled'
        async def pending_approval():
            from open_webui.internal.db import get_async_db
            from open_webui.models.care_queue import CareChatLane,CareChatRequest
            from open_webui.models.chats import Chats
            from open_webui.models.auths import Auths
            identifier=str(uuid4());message=str(uuid4());now=int(time.time())
            chat=await Chats.get_chat_by_id(resident['chat_id'])
            await Chats.upsert_message_to_chat_by_id_and_message_id(resident['chat_id'],message,{
                'id':message,'role':'assistant','user_id':users['doctor'],'parentId':chat.chat['history']['currentId'],
                'content':'','done':False,'meta':{'task_id':identifier},'output':[{'type':'function_call',
                    'name':'synthetic_not_executed','call_id':'call_'+run,'status':'pending','arguments':'{}'}]})
            auth=await Auths.get_auth_by_id(users['doctor'])
            async with get_async_db() as db:
                lane=await db.get(CareChatLane,resident['id']);lane.fence+=1;lane.active_request_id=identifier;lane.heartbeat=now
                db.add(CareChatRequest(id=identifier,resident_id=resident['id'],hospital_id=group,actor_id=users['doctor'],
                    actor_name='合成审批',session_stamp=auth.session_stamp,kind='chat',payload={'id':message},
                    input_digest=marker,status='waiting_approval',fence=lane.fence,created_at=now,updated_at=now))
                await db.commit()
            return identifier,lane.fence,message
        approval,old_fence,approval_message=asyncio.run(pending_approval())
        assert client.post('/api/tasks/chat/'+resident['chat_id']+'/stop',headers=headers['doctor']).status_code==200
        assert wait(approval)['status']=='cancelled'
        async def stale_execution():
            from unittest.mock import AsyncMock,patch
            from fastapi import HTTPException
            from open_webui.models.chat_messages import ChatMessages
            from open_webui.utils.care_queue_scope import CareQueueExecution,execution_scope
            from open_webui.socket.main import get_event_emitter,sio
            scope=CareQueueExecution(approval,resident['id'],resident['chat_id'],old_fence)
            with execution_scope(scope),patch.object(sio,'emit',new_callable=AsyncMock) as emit:
                try:
                    await ChatMessages.upsert_message(approval_message,resident['chat_id'],users['doctor'],{'content':'STALE'})
                    raise AssertionError('Stale database write accepted')
                except HTTPException as error:assert error.status_code==409
                emitter=await get_event_emitter({'user_id':users['doctor'],'chat_id':resident['chat_id'],'message_id':approval_message})
                try:
                    await emitter({'type':'chat:message:delta','data':'STALE'})
                    raise AssertionError('Stale socket event accepted')
                except HTTPException as error:assert error.status_code==409
                emit.assert_not_called()
        asyncio.run(stale_execution())
        response,next_id,_=send();assert response.status_code==202
        assert wait(next_id)['status']=='completed'
        response,failed,_=send('eval-failure-model');assert response.status_code==202
        assert wait(failed)['status']=='failed'
        response,next_id,_=send();assert response.status_code==202
        assert wait(next_id)['status']=='completed'
        response=client.post(path+'/documents',headers=headers['doctor'],json={'kind':'wellness'})
        assert response.status_code==200,response.text
        document=response.json()
        for _ in range(150):
            current=client.get(path,headers=headers['nurse']).raise_for_status().json()
            ready=next((row for row in current['documents'] if row['id']==document['id']),None)
            if ready and ready['status']!='generating':break
            time.sleep(.4)
        assert ready['status']=='ready',ready
        again=client.post(path+'/documents',headers=headers['doctor'],json={'kind':'wellness'}).raise_for_status().json()
        assert again['id']==document['id'],(again,document)
        from datetime import datetime,timedelta,timezone
        adopted=client.post(path+'/documents/'+document['id']+'/adopt',headers=headers['nurse'],json={
            'body':ready['body'],'reviewed':True,'followup_at':(datetime.now(timezone.utc)+timedelta(days=3)).isoformat(),
            'question':'合成执行反馈'})
        assert adopted.status_code==200,adopted.text
        client.post('/api/v1/groups/id/'+group+'/users/remove',headers=headers['admin'],json={
            'user_ids':[users['doctor']]}).raise_for_status()
        for role in ('doctor','admin'):
            h=headers[role]
            assert client.get(native,headers=h).status_code==404
            assert client.get('/api/v1/files/'+upload['id']+'/content',headers=h).status_code==404
            result=client.get('/api/v1/files/user/search',headers=h,params={'filename':'*','content':'true'})
            assert result.status_code==200 and marker not in result.text and file_marker not in result.text
            assert client.post('/api/v1/retrieval/process/file',headers=h,json={'file_id':upload['id']}).status_code==404
            result=client.post('/api/v1/retrieval/query/doc',headers=h,json={'collection_name':'file-'+upload['id'],'query':marker})
            assert marker not in result.text and result.status_code in (400,401,403,404),result.text
        for endpoint in ('uploads','db'):
            assert client.post('/api/v1/retrieval/reset/'+endpoint,headers=headers['admin']).status_code==409
        # Custodian bulk operations must preserve clinical rows even without membership.
        client.delete('/api/v1/chats/',headers=headers['admin']).raise_for_status()
        assert client.get(native,headers=headers['nurse']).status_code==200
        current=client.get('/api/v1/hospital/residents/'+resident['id'],headers=headers['nurse']).raise_for_status().json()
        current=client.request('DELETE','/api/v1/hospital/residents/'+resident['id'],headers=headers['nurse'],json={
            'revision':current['revision'],'number':resident['number'],'reason':'回收本次边界合成测试'}).raise_for_status().json()['resident']
        client.request('DELETE','/api/v1/hospital/residents/'+resident['id']+'/purge',headers=headers['nurse'],json={
            'revision':current['revision'],'number':resident['number'],'confirmed':True,'request_id':str(uuid4())}).raise_for_status()
        print(json.dumps({name:'passed' for name in ['owner_and_admin_hospital_boundary','immutable_attachment_origin',
            'normal_file_context','running_cancel','approval_cancel_and_next_turn','stale_database_and_socket_fenced',
            'provider_failure_releases_lane','historical_reply_reuse_rejected',
            'document_reuse_and_adoption','removed_member_file_search_and_retrieval','global_storage_reset_blocked',
            'native_bulk_preserves_clinical_records','synthetic_cleanup']}))


if __name__=='__main__':
    verify()
