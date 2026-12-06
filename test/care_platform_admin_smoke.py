"""Isolated actual HTTP/DB checks for platform grants and institution management."""
import asyncio,json,os,secrets,time
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH')=='care-platform-qa-20261204','Isolated QA only'
    passwords=json.loads(Path('/tmp/care-qa-accounts.json').read_text())
    run=uuid4().hex[:8];password=secrets.token_urlsafe(24)
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=60) as client:
        def signin(email,pwd):
            return client.post('/api/v1/auths/signin',json={'email':email,'password':pwd}).raise_for_status().json()
        technical=signin('admin@workspace-qa.example.invalid',passwords['admin'])
        th={'Authorization':'Bearer '+technical['token']}
        assert not client.get('/api/v1/care-platform/me',headers=th).json()['is_platform_admin']
        assert client.get('/api/v1/care-platform/overview',headers=th).status_code==403
        async def bootstrap():
            from sqlalchemy import select,delete
            from open_webui.internal.db import get_async_db
            from open_webui.models.users import User
            from open_webui.models.auths import Auth
            from open_webui.models.care_platform import PlatformAccess
            from open_webui.utils.auth import get_password_hash
            async with get_async_db() as db:
                prior=(await db.scalars(select(User.id).where(User.email.like('platform-%@example.invalid'),User.name.like('合成平台管理员%')))).all()
                await db.execute(delete(PlatformAccess).where(PlatformAccess.user_id.in_(prior)))
                identifier=str(uuid4());email='platform-'+run+'@example.invalid';now=int(time.time())
                db.add(User(id=identifier,email=email,name='合成平台管理员'+run,role='admin',profile_image_url='/user.png',created_at=now,updated_at=now,last_active_at=now))
                db.add(Auth(id=identifier,email=email,password=await get_password_hash(password),active=True,session_stamp=str(uuid4())))
                await db.flush();db.add(PlatformAccess(user_id=identifier,is_admin=True,disabled=False));await db.commit()
                return {'id':identifier,'email':email}
        created=asyncio.run(bootstrap())
        admin=signin(created['email'],password);ah={'Authorization':'Bearer '+admin['token']}
        def overview():return client.get('/api/v1/care-platform/overview',headers=ah).raise_for_status().json()
        def revision():return overview()['revision']
        hospitals=[]
        for label in ('甲','乙'):
            r=revision()
            hospital=client.post('/api/v1/care-platform/organizations',headers=ah,json={'name':'合成机构'+label+run,'revision':r}).raise_for_status().json()['id']
            hospitals.append(hospital)
            assert client.post('/api/v1/care-platform/organizations',headers=ah,json={'name':'过期配置'+run,'revision':r}).status_code==409
        assert all(identifier in [row['id'] for row in client.get('/api/v1/hospital/workspaces',headers=ah).json()] for identifier in hospitals)
        assert overview()['unassigned_archives']==0
        assert client.get('/api/v1/users/',headers=th).status_code==403
        assert client.get('/api/tasks',headers=th).status_code==403
        assert client.get('/api/tasks',headers=ah).status_code==200
        assert client.post('/api/v1/groups/id/'+hospitals[0]+'/users/add',headers=th,json={'user_ids':[technical['id']]}).status_code==403
        assert client.post('/api/v1/groups/id/'+hospitals[0]+'/users/add',headers=ah,json={'user_ids':[technical['id']]}).status_code==409
        assert client.post('/api/v1/users/'+admin['id']+'/update',headers=th,json={'name':'forbidden'}).status_code==403
        assert client.post('/api/v1/users/'+admin['id']+'/update',headers=ah,json={'role':'pending'}).status_code==409
        assert client.delete('/api/v1/users/'+admin['id'],headers=ah).status_code==409
        assert client.post('/api/v1/hospital/workspaces/'+hospitals[0]+'/experts',headers=ah,json={'user_id':admin['id'],'name':admin['name']}).status_code==409
        assert client.delete('/api/v1/groups/id/'+hospitals[0]+'/delete',headers=ah).status_code==409
        owner=next(row for row in overview()['users'] if row['id']==technical['id'])
        assert client.put('/api/v1/care-platform/accounts/'+technical['id'],headers=ah,json={
            'revision':revision(),'name':owner['name'],'status':'disabled','is_platform_admin':False,
            'hospital_ids':owner['hospital_ids'],'expert_hospital_ids':[],'maintainer_hospital_ids':[]}).status_code==409
        email='member-'+run+'@example.invalid'
        payload={'revision':revision(),'name':'合成审核账号'+run,'status':'pending','is_platform_admin':False,
            'hospital_ids':[],'expert_hospital_ids':[],'maintainer_hospital_ids':[],'email':email,'password':password}
        identifier=client.post('/api/v1/care-platform/accounts',headers=ah,json=payload).raise_for_status().json()['id']
        pending=signin(email,password);ph={'Authorization':'Bearer '+pending['token']}
        assert client.get('/api/v1/hospital/workspaces',headers=ph).status_code==401
        body={key:value for key,value in payload.items() if key not in ('email','password')}
        body.update(revision=revision(),status='approved')
        endpoint='/api/v1/care-platform/accounts/'+identifier
        assert client.put(endpoint,headers=ah,json=body).status_code==422
        body.update(hospital_ids=hospitals,expert_hospital_ids=[hospitals[0]],maintainer_hospital_ids=[hospitals[1]])
        client.put(endpoint,headers=ah,json=body).raise_for_status()
        saved=next(row for row in overview()['users'] if row['id']==identifier)
        assert saved['expert_hospital_ids']==[hospitals[0]] and saved['maintainer_hospital_ids']==[hospitals[1]]
        member=signin(email,password);mh={'Authorization':'Bearer '+member['token']}
        assert client.get('/api/v1/care-platform/overview',headers=mh).status_code==403
        assert client.post('/api/v1/care-platform/organizations',headers=mh,json={'name':'越权'+run,'revision':revision()}).status_code==403
        assert len(client.get('/api/v1/hospital/workspaces',headers=mh).json())==2
        assert client.get('/api/v1/hospital/residents',headers=mh).status_code==409
        cases=[]
        for hospital in hospitals:
            headers={**mh,'X-Care-Hospital-ID':hospital}
            case=client.post('/api/v1/hospital/residents',headers=headers,json={'name':'合成管理验收'+run,'number':'ADMIN-'+run}).raise_for_status().json()['resident']
            cases.append(case)
            assert client.get('/api/v1/chats/'+case['chat_id'],headers=ah).status_code==200
            assert client.get('/api/v1/chats/'+case['chat_id'],headers=th).status_code==404
        assert cases[0]['hospital_id']!=cases[1]['hospital_id']
        listing=client.get('/api/v1/care-platform/directory',headers=ah,params={'q':run}).raise_for_status().json()
        assert {row['hospital_id'] for row in listing['items']}==set(hospitals)
        upload=client.post('/api/v1/files/',headers=mh,params={'process':'false'},files={'file':('scope.txt',b'synthetic scope fixture','text/plain')}).raise_for_status().json()
        async def origin():
            from open_webui.internal.db import get_async_db
            from open_webui.models.care_files import CareFileOrigin
            from open_webui.models.files import File
            async with get_async_db() as db:
                db.add(CareFileOrigin(file_id=upload['id'],hospital_id=hospitals[0],created_by=identifier,created_at=int(time.time())));await db.commit()
        asyncio.run(origin())
        file='/api/v1/files/'+upload['id']+'/content'
        assert client.get(file,headers=ah).status_code==200
        assert client.get(file,headers=th).status_code==404
        body.update(revision=revision(),hospital_ids=[hospitals[1]],expert_hospital_ids=[])
        client.put(endpoint,headers=ah,json=body).raise_for_status()
        assert client.get('/api/v1/hospital/workspaces',headers=mh).status_code==401
        member=signin(email,password);mh={'Authorization':'Bearer '+member['token']}
        assert client.get('/api/v1/chats/'+cases[0]['chat_id'],headers=mh).status_code==404
        assert client.get(file,headers=mh).status_code==404
        assert client.get('/api/v1/chats/'+cases[1]['chat_id'],headers=mh).status_code==200
        body.update(revision=revision(),is_platform_admin=True,hospital_ids=[],expert_hospital_ids=[],maintainer_hospital_ids=[])
        client.put(endpoint,headers=ah,json=body).raise_for_status()
        elevated=signin(email,password);eh={'Authorization':'Bearer '+elevated['token']}
        assert client.get('/api/v1/care-platform/overview',headers=eh).status_code==200
        assert client.get('/api/v1/chats/'+cases[0]['chat_id'],headers=eh).status_code==200
        body.update(revision=revision(),is_platform_admin=False,hospital_ids=[hospitals[1]])
        client.put(endpoint,headers=ah,json=body).raise_for_status()
        assert client.get('/api/v1/care-platform/overview',headers=eh).status_code==401
        self_body={**body,'revision':revision(),'name':admin['name']}
        assert client.put('/api/v1/care-platform/accounts/'+admin['id'],headers=ah,json=self_body).status_code==409
        r=revision()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda index:client.put('/api/v1/care-platform/organizations/'+hospitals[index],headers=ah,
                json={'name':'合成并发机构'+str(index)+run,'revision':r}),range(2)))
        assert sorted(response.status_code for response in responses)==[200,409]
        body.update(revision=revision(),status='disabled')
        client.put(endpoint,headers=ah,json=body).raise_for_status()
        disabled=signin(email,password)
        assert client.get('/api/v1/hospital/workspaces',headers={'Authorization':'Bearer '+disabled['token']}).status_code==401
        audit=client.get('/api/v1/care-platform/audit',headers=ah).raise_for_status().json()
        assert any(row['action']=='account.update' for row in audit) and password not in json.dumps(audit)
        record={'email':admin['email'],'password':password,'user_id':admin['id'],'hospital_ids':hospitals,
            'member_id':identifier,'case_ids':[row['id'] for row in cases]}
        path=Path('/tmp/care-platform-admin-fixture.json');path.write_text(json.dumps(record));path.chmod(0o600)
    print('PASS: explicit platform grant, scope, global directory/files, approval, membership/session revocation, specialist grants, last-admin and concurrent revision checks; no SMS or model calls')


if __name__=='__main__':verify()
