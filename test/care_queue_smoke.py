"""Exercise the real queue and provider request capture with deterministic model fixtures."""
import json, os, time
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH')=='care-platform-qa-20261204'
    accounts=json.loads(Path('/tmp/care-qa-accounts.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=60) as client:
        headers={};users={}
        for role in ('admin','doctor','nurse','expert'):
            result=client.post('/api/v1/auths/signin',json={'email':role+'@workspace-qa.example.invalid','password':accounts[role]}).raise_for_status().json()
            users[role]=result['id'];headers[role]={'Authorization':'Bearer '+result['token']}
        group=client.post('/api/v1/groups/create',headers=headers['admin'],json={
            'name':'串行合成医院'+uuid4().hex[:8],'description':'Synthetic queue test'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add',headers=headers['admin'],json={'user_ids':list(users.values())}).raise_for_status()
        client.post('/api/v1/hospital/workspaces',headers=headers['admin'],json={'group_id':group,'name':'串行合成医院',
            'owner_id':users['admin'],'model_id':'eval-slow-model'}).raise_for_status()
        for role in headers:
            headers[role]['X-Care-Hospital-ID']=group
        for model in ('eval-slow-model','eval-tool-model','eval-failure-model'):
            client.post('/api/v1/models/create',headers=headers['admin'],json={'id':model,'name':model,'meta':{},'params':{},
                'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]})
        run=uuid4().hex[:8]
        resident=client.post('/api/v1/hospital/residents',headers=headers['doctor'],json={
            'name':'队列合成'+run,'number':'QUEUE-'+run}).raise_for_status().json()['resident']
        path='/api/v1/hospital/residents/'+resident['id']
        queue='/api/v1/hospital/care/'+resident['id']+'/requests'
        try:
            client.post('/api/v1/hospital/care/'+resident['id']+'/start',headers=headers['doctor'],json={}).raise_for_status()
            initial=client.get('/api/v1/chats/'+resident['chat_id'],headers=headers['doctor']).raise_for_status().json()['chat']['history']
            parent=initial['currentId']
            ids={role:{'user':str(uuid4()),'reply':str(uuid4())} for role in ('doctor','nurse')}
            def payload(role):
                return {'model':'eval-slow-model','stream':True,'chat_id':resident['chat_id'],
                    'session_id':'synthetic-browser-'+role,'parent_id':parent,'id':ids[role]['reply'],
                    'user_message':{'id':ids[role]['user'],'content':role.upper()+'-'+run,'parentId':parent,
                        'files':[],'role':'user','timestamp':int(time.time())},
                    'messages':[{'role':'user','content':role.upper()+'-'+run}],
                    'features':{'native_tools':False,'memory':False},'params':{'max_tokens':300}}
            def send(role):
                return role,client.post('/api/chat/completions',headers=headers[role],json=payload(role))
            with ThreadPoolExecutor(2) as pool:
                submitted=dict(pool.map(send,('doctor','nurse')))
            for response in submitted.values():
                assert response.status_code==202,response.text
            again=client.post('/api/chat/completions',headers=headers['doctor'],json={**payload('doctor'),'session_id':'different-device'})
            assert again.status_code==202 and again.json()['request_id']==ids['doctor']['user'],again.text
            maximum=0
            for _ in range(160):
                states=client.get(queue,headers=headers['nurse']).raise_for_status().json()
                maximum=max(maximum,sum(row['status']=='running' for row in states['active']))
                if not states['active']:
                    break
                time.sleep(.5)
            assert not states['active'],states
            assert maximum<=1,states
            assert len(states['items'])==2,states
            assert all(row['status']=='completed' for row in states['items']),states
            history=client.get('/api/v1/chats/'+resident['chat_id'],headers=headers['expert']).raise_for_status().json()['chat']['history']
            branch=[];mid=history['currentId']
            while mid:
                branch.append(mid);mid=history['messages'][mid].get('parentId')
            assert all(value['user'] in branch and value['reply'] in branch for value in ids.values()),branch
            assert history['messages'][ids['doctor']['user']]['user_id']==users['doctor']
            assert history['messages'][ids['nurse']['user']]['user_id']==users['nurse']
            records=client.get('/api/v1/hospital/care/'+resident['id']+'/diagnostics',headers=headers['admin']).raise_for_status().json()['records']
            providers=[row for row in records if row['stage']=='provider' and row.get('task')=='conversation' and row.get('request')]
            assert len(providers)>=2,records
            values=[]
            for row in sorted(providers,key=lambda item:item['created_at']):
                raw=client.get('/api/v1/hospital/care/'+resident['id']+'/diagnostics/'+row['id']+'/request',headers=headers['admin']).raise_for_status().text
                values.append(raw)
            assert sum(marker in values[-1] for marker in ('DOCTOR-'+run,'NURSE-'+run))==2
            assert not ('DOCTOR-'+run in values[0] and 'NURSE-'+run in values[0])
            print(json.dumps({'queue_maximum_running':maximum,'shared_mainline':'passed','two_accounts':'passed',
                'same_account_retry_deduplication':'passed','fresh_provider_context':'passed','author_attribution':'passed'}))
        finally:
            active=client.get(queue,headers=headers['admin']).raise_for_status().json()['active']
            # Never delete an archive while the test deliberately still has work running.
            if not active:
                current=client.get(path,headers=headers['doctor']).raise_for_status().json()
                current=client.request('DELETE',path,headers=headers['doctor'],json={'revision':current['revision'],
                    'number':resident['number'],'reason':'回收本次合成队列测试'}).raise_for_status().json()['resident']
                client.request('DELETE',path+'/purge',headers=headers['doctor'],json={'revision':current['revision'],
                    'number':resident['number'],'confirmed':True,'request_id':str(uuid4())}).raise_for_status()

if __name__=='__main__':
    verify()
