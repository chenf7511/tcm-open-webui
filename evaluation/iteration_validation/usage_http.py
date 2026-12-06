"""Actual application/queue/SQLite accounting checks with fictional accounts."""
import asyncio
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH')=='care-iteration-qa-20261206'
    assert os.getenv('CARE_USAGE_DEFAULT_CATEGORY')=='development_test'
    assert os.getenv('CARE_PHONE_AUTH_TEST_ONLY')=='1'
    accounts=json.loads(Path('/tmp/iteration-qa-accounts.json').read_text())
    root=Path('/app/backend/data');results={}
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=120) as c:
        signed=c.post('/api/v1/auths/signin',json={'email':'admin@iteration-qa.example.invalid','password':accounts['admin']}).raise_for_status().json()
        headers={'admin':{'Authorization':'Bearer '+signed['token']}};users={'admin':signed['id']}
        for role in ('doctor','nurse','expert','outsider'):
            email=role+'@iteration-qa.example.invalid'
            response=c.post('/api/v1/auths/signin',json={'email':email,'password':accounts[role]})
            if response.status_code!=200:
                c.post('/api/v1/auths/add',headers=headers['admin'],json={
                    'email':email,'password':accounts[role],'name':'合成'+role,'role':'user'}).raise_for_status()
                response=c.post('/api/v1/auths/signin',json={'email':email,'password':accounts[role]})
            value=response.raise_for_status().json()
            users[role]=value['id'];headers[role]={'Authorization':'Bearer '+value['token']}
        hospitals=[]
        for label,roles in [('A',('admin','doctor','nurse','expert')),('B',('admin','outsider','expert'))]:
            group=c.post('/api/v1/groups/create',headers=headers['admin'],json={'name':'仿真机构'+label,'description':'Fictional iteration QA only'}).raise_for_status().json()['id']
            c.post('/api/v1/groups/id/'+group+'/users/add',headers=headers['admin'],json={'user_ids':[users[r] for r in roles]}).raise_for_status()
            c.post('/api/v1/hospital/workspaces',headers=headers['admin'],json={
                'group_id':group,'name':'仿真机构'+label,'owner_id':users['admin'],'model_id':'eval-context-model'}).raise_for_status()
            hospitals.append(group)
        async def grant_platform():
            from open_webui.internal.db import get_async_db
            from open_webui.models.users import User  # Load the referenced table into this script's metadata.
            from open_webui.models.care_platform import PlatformAccess
            async with get_async_db() as db:
                if not await db.get(PlatformAccess,users['admin']):
                    db.add(PlatformAccess(user_id=users['admin'],is_admin=True,disabled=False))
                await db.commit()
        asyncio.run(grant_platform())
        for role in ('admin','doctor','nurse','expert'):headers[role]['X-Care-Hospital-ID']=hospitals[0]
        headers['outsider']['X-Care-Hospital-ID']=hospitals[1]
        c.post('/api/v1/models/create',headers=headers['admin'],json={'id':'eval-context-model','name':'合成协议模型','meta':{},'params':{},
            'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]}).raise_for_status()
        c.get('/api/models?refresh=true',headers=headers['admin']).raise_for_status()
        resident=c.post('/api/v1/hospital/residents',headers=headers['doctor'],json={'name':'合成成本核验对象','number':'SIM-COST-001'}).raise_for_status().json()['resident']
        care='/api/v1/hospital/care/'+resident['id'];chat_path='/api/v1/chats/'+resident['chat_id']
        c.post(care+'/start',headers=headers['doctor'],json={}).raise_for_status()
        def chat():return c.get(chat_path,headers=headers['nurse']).raise_for_status().json()['chat']['history']
        def wait():
            for _ in range(300):
                state=c.get(care+'/requests',headers=headers['nurse']).raise_for_status().json()
                assert sum(r['status']=='running' for r in state['active'])<=1
                if not state['active']:
                    assert all(r['status']=='completed' for r in state['items']),state
                    return
                time.sleep(.3)
            raise TimeoutError('Synthetic queue')
        def payload(text,parent):
            return {'model':'eval-context-model','stream':True,'chat_id':resident['chat_id'],
                'session_id':'synthetic-browser','parent_id':parent,'id':str(uuid4()),
                'user_message':{'id':str(uuid4()),'content':text,'parentId':parent,'files':[],'role':'user','timestamp':int(time.time())},
                'messages':[{'role':'user','content':text}],'features':{'native_tools':False,'memory':False},'params':{'max_tokens':1000}}
        wait();parent=chat()['currentId']
        commands={role:payload('合成测试：'+role+'记录本次睡眠和饮食变化。',parent) for role in ('doctor','nurse')}
        with ThreadPoolExecutor(2) as pool:
            replies=list(pool.map(lambda role:c.post('/api/chat/completions',headers=headers[role],json=commands[role]),('doctor','nurse')))
        assert all(r.status_code==202 for r in replies),[r.status_code for r in replies]
        wait()
        now=datetime.now(timezone(timedelta(hours=8))).date();query={'start':str(now-timedelta(days=1)),'end':str(now+timedelta(days=1))}
        def stats(extra=None):return c.get('/api/v1/care-platform/usage',headers=headers['admin'],params={**query,**(extra or {})}).raise_for_status().json()
        before=stats();total=before['total']
        assert total>=2 and before['totals']['pending_usage']==0,before['totals']
        assert before['totals']['total_tokens']==total*120,before['totals']
        assert {r['hospital_id'] for r in before['calls']}=={hospitals[0]}
        assert {r['category'] for r in before['calls']}=={'development_test'}
        assert stats({'hospital_id':hospitals[1]})['total']==0
        for role in ('doctor','nurse','outsider'):
            assert c.get('/api/v1/care-platform/usage',headers=headers[role],params=query).status_code==403
            assert c.get('/api/v1/care-platform/usage/export',headers=headers[role],params=query).status_code==403
        assert c.get('/api/v1/care-platform/usage',params=query).status_code in (401,403)
        results['supplier_usage_full_chain_and_permission_scope']=True
        duplicate=c.post('/api/chat/completions',headers=headers['doctor'],json={**commands['doctor'],'session_id':'second-device'})
        assert duplicate.status_code==202;wait();assert stats()['total']==total
        results['serial_and_duplicate_do_not_double_charge']=True
        setting={'category':'customer','monthly_budget_cny':'0.000001','warning_percent':80,'revision':0}
        endpoint='/api/v1/care-platform/usage/settings/'+hospitals[0]
        assert c.put(endpoint,headers=headers['doctor'],json=setting).status_code==403
        c.put(endpoint,headers=headers['admin'],json=setting).raise_for_status()
        assert c.put(endpoint,headers=headers['admin'],json=setting).status_code==409
        next_command=payload('合成测试：请根据本次记录给出简短的下一步建议。',chat()['currentId'])
        assert c.post('/api/chat/completions',headers=headers['doctor'],json=next_command).status_code==202;wait()
        after=stats()
        assert stats({'category':'development_test'})['total']==total
        assert stats({'category':'customer'})['total']>=1
        assert after['settings'][0]['monthly_customer_unpriced_calls']>=1
        export=c.get('/api/v1/care-platform/usage/export',headers=headers['admin'],params=query).raise_for_status()
        assert 'text/csv' in export.headers['content-type'] and 'no-store' in export.headers['cache-control']
        results['audited_future_classification_budget_unknown_and_export']=True
        # Store only fictional fixture credentials in a private QA file, never stdout.
        fixture={'headers':headers,'users':users,'hospitals':hospitals,'resident':resident,'baseline_calls':after['total']}
        file=root/'iteration-fixture.json';file.write_text(json.dumps(fixture));file.chmod(0o600)
        report={'synthetic_only':True,'real_model_calls':0,'results':results,'calls':after['total'],'reported_tokens':after['totals']['total_tokens']}
        (root/'usage-http-result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))


if __name__=='__main__':main()
