"""Isolated real HTTP/SQLite tests. Fictional identities only; zero real SMS."""
import asyncio,gzip,hashlib,json,os,secrets,socket,sqlite3,time,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import httpx


def main():
    sys.path.insert(0,'/app/backend')
    assert os.getenv('APP_BUILD_HASH')=='care-decouple-qa-20261205'
    assert os.getenv('CARE_PHONE_AUTH_TEST_ONLY')=='1'
    assert not Path('/run/qiyuan-care/legacy-auth.sock').exists()
    accounts=json.loads(Path('/tmp/decouple-qa-accounts.json').read_text())
    results={};suffix=uuid4().hex[:7]
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=35) as c:
        technical=c.post('/api/v1/auths/signin',json={'email':'admin@decouple-qa.example.invalid','password':accounts['admin']}).raise_for_status().json()
        th={'Authorization':'Bearer '+technical['token']}
        group=c.post('/api/v1/groups/create',headers=th,json={'name':'Synthetic decouple '+suffix,'description':'Fictional only'}).raise_for_status().json()['id']
        c.post('/api/v1/groups/id/'+group+'/users/add',headers=th,json={'user_ids':[technical['id']]}).raise_for_status()
        c.post('/api/v1/hospital/workspaces',headers=th,json={'group_id':group,'name':'Synthetic decouple '+suffix,'owner_id':technical['id'],'model_id':'eval-context-model'}).raise_for_status()
        password=secrets.token_urlsafe(32);email='platform-'+suffix+'@decouple-qa.example.invalid'
        async def bootstrap():
            from open_webui.internal.db import get_async_db
            from open_webui.models.users import User
            from open_webui.models.auths import Auth
            from open_webui.models.care_platform import PlatformAccess
            from open_webui.utils.auth import get_password_hash
            identifier=str(uuid4());now=int(time.time())
            async with get_async_db() as db:
                db.add(User(id=identifier,email=email,name='Synthetic super admin',role='admin',profile_image_url='/brand/qiyuan.svg',created_at=now,updated_at=now,last_active_at=now))
                db.add(Auth(id=identifier,email=email,password=await get_password_hash(password),active=True,session_stamp=str(uuid4())))
                await db.flush();db.add(PlatformAccess(user_id=identifier,is_admin=True,disabled=False));await db.commit()
        asyncio.run(bootstrap())
        administrator=c.post('/api/v1/auths/signin',json={'email':email,'password':password}).raise_for_status().json()
        ah={'Authorization':'Bearer '+administrator['token']}
        def overview():return c.get('/api/v1/care-platform/overview',headers=ah).raise_for_status().json()
        phone={'mobile':'13900000101','code':'246810'}
        assert c.get('/api/v1/care-phone-auth/config').json()=={'enabled':True,'mode':'native'}
        assert c.post('/api/v1/care-phone-auth/code',json={'mobile':phone['mobile']}).json()['delivery']=='simulated'
        assert c.post('/api/v1/care-phone-auth/code',json={'mobile':phone['mobile']}).status_code==429
        assert c.post('/api/v1/care-phone-auth/continue',json={**phone,'code':'111111'}).status_code==401
        proof=c.post('/api/v1/care-phone-auth/continue',json=phone).raise_for_status().json()
        assert proof['status']=='application_required' and 'token' not in proof
        application={k:phone[k] for k in ['mobile']};application.update(verification_token=proof['verification_token'],name='Synthetic professional',organization='Synthetic decouple',department='Fictional QA')
        assert c.post('/api/v1/care-phone-auth/application',json={**application,'mobile':'13900000102'}).status_code==401
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda _:c.post('/api/v1/care-phone-auth/application',json=application).status_code,range(2)))
        assert sorted(statuses)==[200,401],statuses
        assert c.post('/api/v1/care-legacy-auth/verify',json=phone).status_code==403
        pending=c.post('/api/v1/care-phone-auth/continue',json=phone).raise_for_status().json()
        assert pending['status']=='application_pending' and 'token' not in pending
        row=next(x for x in overview()['users'] if x['name']==application['name']);identifier=row['id']
        endpoint='/api/v1/care-platform/accounts/'+identifier
        body={'revision':overview()['revision'],'name':application['name'],'status':'rejected','decision_note':'Synthetic missing information','hospital_ids':[],'expert_hospital_ids':[],'maintainer_hospital_ids':[]}
        c.put(endpoint,headers=ah,json=body).raise_for_status()
        proof=c.post('/api/v1/care-phone-auth/continue',json=phone).raise_for_status().json()
        assert proof['application_reason']=='Synthetic missing information'
        c.post('/api/v1/care-phone-auth/application',json={**application,'verification_token':proof['verification_token']}).raise_for_status()
        body.update(revision=overview()['revision'],status='approved',hospital_ids=[group])
        c.put(endpoint,headers=ah,json=body).raise_for_status()
        signed=c.post('/api/v1/care-phone-auth/continue',json=phone).raise_for_status().json()
        assert signed['id']==identifier
        ph={'Authorization':'Bearer '+signed['token']}
        assert [x['id'] for x in c.get('/api/v1/hospital/workspaces',headers=ph).raise_for_status().json()]==[group]
        assert c.post('/api/v1/users/'+identifier+'/update',headers=ah,json={'role':'admin','name':'forbidden'}).status_code==409
        results['phone_login_approval_rejection_resubmission_replay_scope']=True
        history=Path('/app/backend/data/retained_history');history.mkdir()
        with sqlite3.connect(history/'history.sqlite') as db:
            db.executescript('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT); CREATE TABLE records(kind,id,parent_id,name,owner_id,updated_at,sha256,byte_count,payload,PRIMARY KEY(kind,id)); CREATE TABLE assets(id,case_id,filename,available,sha256,byte_count,reason);')
            raw=json.dumps({'id':'fictional-source','data':{'id':'fictional-source','patient_text':'Fictional only','profile_data':{'patient_identity':{'name':'合成受限档案'}}}}).encode()
            db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',('tcm_cases','fictional-source','','合成受限档案','synthetic-owner','2026-12-05',hashlib.sha256(raw).hexdigest(),len(raw),gzip.compress(raw)))
            db.execute('INSERT INTO metadata VALUES(?,?)',('captured_at','synthetic-only'))
        path='/api/v1/care-platform/retained-history'
        for headers in [ph,th,{}]:
            for suffix_path in ['/status','/cases','/cases/fictional-source','/cases/fictional-source/original','/cases/fictional-source/files/any']:
                assert c.get(path+suffix_path,headers=headers).status_code in (401,403)
        assert c.get(path+'/cases',headers=ah).raise_for_status().json()['total']==1
        assert c.get(path+'/cases/fictional-source',headers=ah).raise_for_status().json()['name']=='合成受限档案'
        assert c.get(path+'/cases/fictional-source/original',headers=ah).raise_for_status().json()['source']['id']=='fictional-source'
        assert c.get(path+'/cases/absent',headers=ah).status_code==404
        results['retained_archive_superadmin_only']=True
        body.update(revision=overview()['revision'],status='disabled')
        c.put(endpoint,headers=ah,json=body).raise_for_status()
        assert c.get('/api/v1/hospital/workspaces',headers=ph).status_code in (401,403)
        assert c.post('/api/v1/care-phone-auth/continue',json=phone).status_code==403
        results['disabled_account_and_old_session_revoked']=True
        for host,port in [('127.0.0.1',8000),('39.96.116.122',443)]:
            try:
                connection=socket.create_connection((host,port),timeout=2);connection.close()
            except OSError:continue
            raise AssertionError('Legacy network unexpectedly reachable')
        results['old_service_network_denied_and_no_legacy_mount']=True
    Path('/app/backend/data/decoupling-smoke.json').write_text(json.dumps({'synthetic_only':True,'results':results,'real_sms_sent':0,'model_requests':0},indent=2))
    print(json.dumps(results))


if __name__=='__main__':main()
