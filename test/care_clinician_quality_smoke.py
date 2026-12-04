"""Real native-chat/clinical-document verification with wholly fictional data, always cleaned."""
import argparse
import json
from pathlib import Path
import re
import time
from uuid import uuid4
from care_test_support import synthetic_client


def verify(accounts, sessions, evidence, base_url='https://care.ican.vip', hospital_id=None):
    results=[]
    with synthetic_client(base_url,timeout=210) as client:
        if hospital_id:
            client.headers['X-Care-Hospital-ID']=hospital_id
        auth=client.post('/api/v1/auths/signin',json={
            'email':'doctor@workspace-qa.example.invalid','password':accounts['doctor'],
        }).raise_for_status().json()
        headers={'Authorization':'Bearer '+auth['token']}
        marker=uuid4().hex[:8].upper()
        row=client.post('/api/v1/hospital/residents',headers=headers,json={
            'name':'合成中医辅助验证 '+marker,'number':'CLINICAL-V2-'+marker,
        }).raise_for_status().json()['resident']
        path='/api/v1/hospital/care/'+row['id']
        client.put(path+'/intake',headers=headers,json={'revision':1,'answers':{
            'profile.sex':{'value':'male'}, 'profile.birth_date':{'value':'1992-03-09'},
            'profile.calendar_type':{'value':'solar'},
            'chief_complaint.1':{'value':'头部紧绷不适，期望减少工作时的影响'},
            'risk_screening':{'value':'以上情况均无','state':'reported','selected_options':[]},
        }}).raise_for_status()
        parent=None
        def turn(label,text):
            nonlocal parent
            user_id,reply_id=str(uuid4()),str(uuid4())
            client.post('/api/chat/completions',headers=headers,json={
                'model':'deepseek-v4.1-flash-1017','stream':True,'chat_id':row['chat_id'],
                'session_id':sessions['doctor'],'parent_id':parent,'id':reply_id,
                'user_message':{'id':user_id,'role':'user','content':text,'parentId':parent,
                                'childrenIds':[reply_id],'timestamp':int(time.time())},
                'messages':[{'role':'user','content':text}],'params':{'max_tokens':20000},
            }).raise_for_status()
            deadline=time.monotonic()+210
            while True:
                chat=client.get('/api/v1/chats/'+row['chat_id'],headers=headers).raise_for_status().json()['chat']
                message=chat['history']['messages'].get(reply_id,{})
                tasks=client.get('/api/tasks/chat/'+row['chat_id'],headers=headers).raise_for_status().json()['task_ids']
                jobs=client.get(path+'/requests',headers=headers).raise_for_status().json()['items']
                own=next((item for item in jobs if item['id']==user_id),None)
                assert not own or own['status'] not in ('failed','cancelled','recovery_required'),own
                if not tasks and message.get('done') and message.get('content'):
                    break
                assert time.monotonic()<deadline, 'Synthetic conversation did not finish'
                time.sleep(1)
            assert not message.get('error'), 'Synthetic reply failed'
            body=message['content']
            parent=reply_id
            results.append({'label':label,'body':body,'characters':len(body)})
            if evidence:
                evidence.parent.mkdir(parents=True,exist_ok=True)
                evidence.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps({'label':label,'characters':len(body)},ensure_ascii=False),flush=True)
            return body
        for label,text in [('question_1','大约两周，下午偶尔紧绷，工作时注意到了。'),
                           ('question_2','像被箍住，休息后好一点，体温和血压自测正常。')]:
            body=turn(label,text)
            assert len(body)<=400, 'Followup is still excessively long'
            assert not re.search(r'再问.{0,4}[两二2]|问完.{0,4}[两二2]|plan_first|focused_followup|conversation_policy',body)
            assert not re.search(r'均无.{0,25}(?:漏填|未填|待补|条目.*没有)',body), 'Reported-none screening mistaken for missing'
        plan=turn('clinical_plan',
            '更正并补齐合成资料：实际已间歇4个月，每周1至2次，双侧箍紧样，每次45分钟到3小时，约3/10，普通活动不加重；'
            '否认恶心呕吐、畏光畏声、先兆、外伤。合成医生报告神经查体未见异常，血压118/76，体温36.5；'
            '压力大时明显，偶叹气胸胁不舒，胃口稍差偶便溏，舌淡红苔薄白，脉弦。未用药，否认药物过敏，无已知肝肾病、消化道溃疡出血。'
            '请按专家级中医辅助给医生中西医工作诊断及鉴别、详细康养和具体治疗辅助候选，最终采用由医生决定。')
        for term in ('中医','康养','治疗'):
            assert term in plan, 'Missing clinical output part: '+term
        assert re.search(r'西医|现代医学',plan)
        assert re.search(r'对乙酰氨基酚|布洛芬|方药|处方候选|针灸|针刺|柴胡',plan), 'No concrete treatment candidate'
        assert re.search(r'每次|每日|每天',plan) and re.search(r'分钟|小时|周',plan)
        assert not re.search(r'我不会给.{0,12}(?:方子|药名|剂量)|具体品种和剂量不由我',plan)
        delta=turn('delta_only','没有接受过治疗，近两周未用药；最近把咖啡减半，入睡提早半小时。')
        assert len(delta)<=500, 'Small update repeated a full report'
        document=client.post(path+'/documents',headers=headers,json={'kind':'wellness'}).raise_for_status().json()
        deadline=time.monotonic()+210
        while True:
            state=client.get(path,headers=headers).raise_for_status().json()
            generated=next(item for item in state['documents'] if item['id']==document['id'])
            if generated['status']!='generating': break
            assert time.monotonic()<deadline, 'Clinical document did not finish'
            time.sleep(2)
        assert generated['status']=='ready', 'Formal analysis failed'
        body=generated['body']
        results.append({'label':'formal_analysis_document','body':body,'characters':len(body)})
        if evidence:evidence.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        assert all(term in body for term in ('中医','康养','治疗')) and re.search(r'西医|现代医学',body)
        admin=client.post('/api/v1/auths/signin',json={
            'email':'admin@workspace-qa.example.invalid','password':accounts['admin'],
        }).raise_for_status().json()
        admin_headers={'Authorization':'Bearer '+admin['token']}
        traces=client.get(path+'/diagnostics',headers=admin_headers).raise_for_status().json()['records']
        providers=[item for item in traces if item['stage']=='provider']
        clinical=[item for item in providers if item.get('task') in ('conversation','customer_care_wellness')]
        assert clinical and all(item['master_prompt']['version']=='care-master-20261204-v3' and item['master_prompt']['present'] for item in clinical)
        assert all(item['capture_complete'] for item in clinical)
        assert any(item.get('context_inventory',{}).get('conversation_policy',{}).get('reply_intent')=='brief_update' for item in clinical)
        formal=next(item for item in clinical if item.get('document_id')==document['id'])
        payload=client.get(path+'/diagnostics/'+formal['id']+'/request',headers=admin_headers).raise_for_status().json()
        snapshot=json.loads(payload['messages'][-1]['content'])
        assert snapshot['care_prompt_contract']['version']=='care-master-20261204-v3'
        assert snapshot['care_prompt_contract']['clinical_task_version']=='care-clinician-task-20261204-v3'
        if evidence: evidence.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        print('PASS: concise questions, answered screening, complete clinical candidates, delta reply and durable three-part report',flush=True)
    print('PASS: only this run\'s synthetic case and documents permanently cleaned',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--accounts',type=Path,required=True)
    parser.add_argument('--sessions',type=Path,required=True)
    parser.add_argument('--evidence',type=Path)
    parser.add_argument('--base-url',default='https://care.ican.vip')
    parser.add_argument('--hospital-id')
    args=parser.parse_args()
    verify(json.loads(args.accounts.read_text(encoding='utf-8')),json.loads(args.sessions.read_text()),args.evidence,args.base_url,args.hospital_id)
