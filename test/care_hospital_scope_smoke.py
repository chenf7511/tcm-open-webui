"""Two-hospital synthetic integration checks. Run only inside the isolated QA container."""
import asyncio
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH') == 'care-platform-qa-20261204', 'Isolated QA only'
    accounts = json.loads(Path('/tmp/care-qa-accounts.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=60) as client:
        token, users = {}, {}
        email = 'admin@workspace-qa.example.invalid'
        client.post('/api/v1/auths/signup', json={'email':email,'password':accounts['admin'],'name':'QA 保管员'})
        for role in ('admin','doctor','nurse','expert','outsider'):
            email = role+'@workspace-qa.example.invalid'
            if role != 'admin':
                client.post('/api/v1/auths/add', headers=token['admin'], json={'email':email,
                    'password':accounts[role], 'name':'合成'+role, 'role':'user'})
            result = client.post('/api/v1/auths/signin', json={'email':email,'password':accounts[role]}).raise_for_status().json()
            token[role] = {'Authorization':'Bearer '+result['token']}
            users[role] = result['id']
        run_id = uuid4().hex[:8]
        hospitals = []
        for label, roles in [('甲',['admin','doctor','expert']),('乙',['admin','nurse','expert'])]:
            group = client.post('/api/v1/groups/create',headers=token['admin'],json={
                'name':'合成医院'+label+run_id,'description':'Synthetic scope verification'}).raise_for_status().json()['id']
            client.post('/api/v1/groups/id/'+group+'/users/add',headers=token['admin'],json={
                'user_ids':[users[role] for role in roles]}).raise_for_status()
            result=client.post('/api/v1/hospital/workspaces',headers=token['admin'],json={
                'group_id':group,'name':'合成医院'+label+run_id,'owner_id':users['admin'],
                'model_id':'deepseek-v4.1-flash-1017','maintainer_ids':[users['expert']]}).raise_for_status().json()
            hospitals.append(result['id'])
        def headers(role,hospital=None):
            return {**token[role],**({'X-Care-Hospital-ID':hospital} if hospital else {})}
        assert client.get('/api/v1/hospital/workspaces',headers=token['outsider']).raise_for_status().json()==[]
        assert client.get('/api/v1/hospital/residents',headers=token['expert']).status_code==409
        cases=[]
        for role,hospital in [('doctor',hospitals[0]),('nurse',hospitals[1])]:
            payload={'name':'合成客户'+run_id,'number':'SHARED-'+run_id}
            row=client.post('/api/v1/hospital/residents',headers=headers(role,hospital),json=payload).raise_for_status().json()
            assert row['created'] and row['resident']['hospital_id']==hospital
            again=client.post('/api/v1/hospital/residents',headers=headers(role,hospital),json=payload).raise_for_status().json()
            assert not again['created'] and again['resident']['id']==row['resident']['id']
            cases.append(row['resident'])
        assert cases[0]['id']!=cases[1]['id']
        assert client.get('/api/v1/hospital/residents/'+cases[1]['id'],headers=token['doctor']).status_code==404
        assert client.get('/api/v1/hospital/residents/'+cases[0]['id'],headers=headers('expert',hospitals[1])).status_code==404
        for role,hospital,case in [('doctor',hospitals[0],cases[0]),('nurse',hospitals[1],cases[1])]:
            rows=client.get('/api/v1/hospital/residents',headers=headers(role,hospital)).raise_for_status().json()
            assert case['id'] in [r['id'] for r in rows]
            assert all(r['hospital_id']==hospital for r in rows)
        marker='HOSPITAL-KNOWLEDGE-'+run_id
        path='/api/v1/hospital/workspaces/'+hospitals[0]+'/knowledge'
        entry=client.post(path,headers=token['doctor'],json={'title':'合成院内要求','body':marker,
            'kind':'instruction','conditions':'仅供合成验证'}).raise_for_status().json()
        assert entry['status']=='candidate'
        assert client.get(path,headers=token['nurse']).status_code==404
        status_path=path+'/'+entry['id']+'/status'
        assert client.post(status_path,headers=token['doctor'],json={'revision':1,'action':'publish','confirmed':True}).status_code==403
        client.post(status_path,headers=token['expert'],json={'revision':1,'action':'publish','confirmed':True}).raise_for_status()
        assert client.post(status_path,headers=token['expert'],json={'revision':1,'action':'publish','confirmed':True}).status_code==409

        async def inspect_sources(active=True):
            from open_webui.internal.db import get_async_db
            from open_webui.models.hospital import Resident
            from open_webui.utils.customer_care import source_snapshot
            for role,case in [('doctor',cases[0]),('nurse',cases[1])]:
                async with get_async_db() as db:
                    resident=await db.get(Resident,case['id'])
                source=await source_snapshot(resident,users[role])
                knowledge=json.dumps(source['hospital']['knowledge'])
                assert (marker in knowledge)==(active and role=='doctor')
                assert source['hospital']['id']==case['hospital_id']
        asyncio.run(inspect_sources())
        client.post(status_path,headers=token['expert'],json={'revision':2,'action':'retire','confirmed':True}).raise_for_status()
        asyncio.run(inspect_sources(False))
        for case in cases:
            h=headers('expert',case['hospital_id'])
            path='/api/v1/hospital/residents/'+case['id']
            current=client.get(path,headers=h).raise_for_status().json()
            current=client.request('DELETE',path,headers=h,json={'revision':current['revision'],'number':case['number'],
                'reason':'回收本次合成验证'}).raise_for_status().json()['resident']
            client.request('DELETE',path+'/purge',headers=h,json={'revision':current['revision'],
                'number':case['number'],'confirmed':True,'request_id':str(uuid4())}).raise_for_status()
        print(json.dumps({'two_hospital_scope':'passed','same_number_isolation':'passed','membership_and_selection':'passed',
            'knowledge_candidate_publish_retire':'passed','actual_context_scope':'passed','synthetic_case_cleanup':'passed'}))


if __name__=='__main__':
    verify()
