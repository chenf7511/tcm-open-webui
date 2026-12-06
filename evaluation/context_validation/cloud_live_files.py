"""One real-model synthetic image+PDF request through the actual application."""
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import base64
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH')=='care-context-qa-20261205'
    root=Path('/app/backend/data/context-acceptance')
    accounts=json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    result={'synthetic_only':True,'real_model_application_path':True,'checks':{}}
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=90) as client:
        headers,users={},{}
        for role in ('admin','doctor','nurse'):
            auth=client.post('/api/v1/auths/signin',json={'email':role+'@workspace-qa.example.invalid',
                'password':accounts[role]}).raise_for_status().json()
            users[role]=auth['id'];headers[role]={'Authorization':'Bearer '+auth['token']}
        group=client.post('/api/v1/groups/create',headers=headers['admin'],json={
            'name':'Synthetic real-vision '+uuid4().hex[:6],'description':'Explicit real-model acceptance'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add',headers=headers['admin'],json={'user_ids':list(users.values())}).raise_for_status()
        client.post('/api/v1/hospital/workspaces',headers=headers['admin'],json={'group_id':group,'name':'合成图像验收',
            'owner_id':users['admin'],'model_id':'qa-real-clinical-model','maintainer_ids':[]}).raise_for_status()
        for h in headers.values():h['X-Care-Hospital-ID']=group
        # Fresh originals for this archive. A previous failed request may have
        # bound its files already; do not bypass archive attachment isolation.
        fixture={}
        for kind,name,mime,process in [('pdf','synthetic-two-page.pdf','application/pdf',True),
                                       ('image','synthetic-report.png','image/png',False)]:
            uploaded=client.post('/api/v1/files/?process='+str(process).lower()+'&process_in_background=false',
                headers=headers['doctor'],files={'file':(name,(root/name).read_bytes(),mime)}).raise_for_status().json()
            fixture[kind+'_id']=uploaded['id']
            if process:
                for _ in range(60):
                    state=client.get('/api/v1/files/'+uploaded['id']+'/process/status',headers=headers['doctor']).raise_for_status().json()
                    if state['status']=='completed':break
                    assert state['status']!='failed',state
                    time.sleep(.5)
                else:raise TimeoutError('PDF processing')
        resident=client.post('/api/v1/hospital/residents',headers=headers['doctor'],json={
            'name':'合成报告核对','number':'VISION-'+uuid4().hex[:8]}).raise_for_status().json()['resident']
        care='/api/v1/hospital/care/'+resident['id']
        client.post(care+'/start',headers=headers['doctor'],json={}).raise_for_status()
        history=client.get('/api/v1/chats/'+resident['chat_id'],headers=headers['doctor']).raise_for_status().json()['chat']['history']
        identifier,reply=str(uuid4()),str(uuid4())
        files=[{'id':fixture['pdf_id'],'type':'file','name':'synthetic-two-page.pdf','url':'/api/v1/files/'+fixture['pdf_id']+'/content',
                'content_type':'application/pdf'},
               {'id':fixture['image_id'],'type':'image','name':'synthetic-report.png','url':'/api/v1/files/'+fixture['image_id']+'/content',
                'content_type':'image/png'}]
        question='能核对这张图片和PDF中的日期、血钾数值及单位、过敏情况、草稿与撤回状态吗？这是虚构验收，只列所见原文和各自来源，区分历史日期，不诊疗，不把提取结果自动确认入档，400字以内。'
        payload={'model':'qa-real-clinical-model','stream':True,'chat_id':resident['chat_id'],'session_id':'synthetic-vision',
            'parent_id':history['currentId'],'id':reply,'params':{'max_tokens':12000},
            'features':{'native_tools':True,'memory':False},'messages':[{'role':'user','content':question}],
            'user_message':{'id':identifier,'role':'user','parentId':history['currentId'],'content':question,
                            'files':files,'timestamp':int(time.time())}}
        queued=client.post('/api/chat/completions',headers=headers['doctor'],json=payload)
        assert queued.status_code==202,queued.text
        for _ in range(360):
            queue=client.get(care+'/requests',headers=headers['doctor']).raise_for_status().json()
            row=next((row for row in queue['items'] if row['id']==identifier),None)
            if row and row['status'] not in ('queued','running'):
                assert row['status']=='completed',row
                break
            time.sleep(.5)
        else:raise TimeoutError('Real vision request')
        records=client.get(care+'/diagnostics',headers=headers['admin']).raise_for_status().json()['records']
        providers=[row for row in records if row['stage']=='provider' and row.get('request')]
        image_seen=False;usages=[]
        image_sha=hashlib.sha256((root/'synthetic-report.png').read_bytes()).hexdigest()
        for row in providers:
            request=json.loads(client.get(care+'/diagnostics/'+row['id']+'/request',headers=headers['admin']).raise_for_status().text)
            for message in request.get('messages',[]):
                for part in message.get('content',[]) if isinstance(message.get('content'),list) else []:
                    if isinstance(part,dict) and part.get('type')=='image_url':
                        url=part['image_url']['url']
                        if url.startswith('data:image/'):
                            actual=hashlib.sha256(base64.b64decode(url.split(',',1)[1])).hexdigest()
                            image_seen=image_seen or actual==image_sha
            raw=client.get(care+'/diagnostics/'+row['id']+'/response',headers=headers['admin'])
            if raw.is_success:
                for line in raw.text.splitlines():
                    if line.startswith('data:'):
                        try:value=json.loads(line[5:])
                        except ValueError:continue
                        if value.get('usage'):usages.append(value['usage'])
                try:
                    value=raw.json()
                    if value.get('usage'):usages.append(value['usage'])
                except ValueError:pass
        assert image_seen,'Actual original image bytes not present in provider request'
        result['checks']['original_image_bytes_in_actual_provider_payload']='passed'
        assert usages and any((usage.get('prompt_tokens_details') or {}).get('image_tokens',0)>0 for usage in usages),usages
        result['checks']['supplier_reports_nonzero_image_tokens']='passed'
        chat=client.get('/api/v1/chats/'+resident['chat_id'],headers=headers['doctor']).raise_for_status().json()['chat']['history']
        answer=chat['messages'][reply]['content']
        for word in ('2026-11-16','2026-12-05','5.5','6.1','mmol/L'):
            assert word in answer,answer
        assert '未知' in answer and ('草稿' in answer or 'DRAFT' in answer) and ('撤回' in answer or 'WITHDRAWN' in answer),answer
        result['checks']['actual_answer_preserves_dates_values_units_unknown_and_status']='passed'
        result.update(usage=usages,answer=answer,resident_id=resident['id'],hospital_id=group)
        (root/'real-vision-results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        print(json.dumps({key:value for key,value in result.items() if key!='answer'},ensure_ascii=False))


if __name__=='__main__':main()
