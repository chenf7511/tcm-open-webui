"""Bounded live-model fictional flows through the actual shared workbench.

Run inside the isolated iteration container. Every case starts with only basic
intake, releases hidden facts in response to questions, then introduces changes.
Historical dates and early task responses are explicit; no elapsed clinical
follow-up or treatment effect is claimed. Full evidence stays in private QA data.
"""
import argparse
import asyncio
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import httpx
from personas import CASES

ROOT=Path('/app/backend/data/iteration-simulation')
MODEL='deepseek-v4.1-flash-1017'
PRINT_LOCK=threading.Lock()


def private(path,value):
    temporary=path.with_suffix('.partial')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2));temporary.chmod(0o600);temporary.replace(path)


class Actor:
    def __init__(self,case):self.case=case;self.revealed=set()
    def reply(self,answer):
        paragraphs=re.split(r'[\n。]',answer)
        questions='\n'.join(p for p in paragraphs if re.search(r'[？?]|请.*(?:补充|告诉|确认)|有没有|是否',p))[-3000:]
        chosen=[]
        for index,(pattern,fact) in enumerate(self.case['facts']):
            if index not in self.revealed and re.search(pattern,questions):
                chosen.append(fact);self.revealed.add(index)
                if len(chosen)==2:break
        if chosen:return '补充本次问询记录：'+'；'.join(chosen)
        if questions:return '这一项目前尚未核实，请明确保留未知，并沿用已经提供的信息；先给医生可参考的初步判断和下一步，不必等待全部资料齐全。'
        return None


def calls_for(resident_id):
    with sqlite3.connect('file:/app/backend/data/care_usage/usage.sqlite?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute('SELECT id,turn_id,task,model,provider,started_at,ended_at,status,usage,coverage,estimated_nano_cny,category FROM calls WHERE resident_id=? ORDER BY started_at,id',(resident_id,))]


def run_case(case,fixture):
    hospital=fixture['hospitals'][1] if case['id']=='isolation' else fixture['hospitals'][0]
    headers={role:{**value,'X-Care-Hospital-ID':hospital} for role,value in fixture['headers'].items()}
    roles=('expert','outsider') if case['id']=='isolation' else ('doctor','nurse')
    # The expert's authenticated account is a member of both fictional hospitals.
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=240) as client:
        result={'synthetic_only':True,'case':case,'turns':[],'documents':[],'workflow':{},'status':'running'}
        output=ROOT/(case['id']+'.json')
        resident=client.post('/api/v1/hospital/residents',headers=headers[roles[0]],json={
            'name':case['name']+'（'+ROOT.name+'）','number':'SIM-'+case['id'].upper()+'-'+uuid4().hex[:7]}).raise_for_status().json()['resident']
        result['resident']=resident;private(output,result)
        care='/api/v1/hospital/care/'+resident['id'];chat_path='/api/v1/chats/'+resident['chat_id']
        def state():return client.get(care,headers=headers[roles[0]]).raise_for_status().json()
        def chat():return client.get(chat_path,headers=headers[roles[0]]).raise_for_status().json()['chat']['history']
        def wait(request_id=None):
            for _ in range(800):
                queue=client.get(care+'/requests',headers=headers[roles[0]]).raise_for_status().json()
                assert sum(r['status']=='running' for r in queue['active'])<=1
                selected=[r for r in queue['items'] if not request_id or r['id']==request_id]
                if not queue['active'] and selected:
                    if any(r['status'] not in ('completed','cancelled') for r in selected):
                        raise RuntimeError('Business request failed: '+','.join(r['status']+':'+str(r.get('error','')) for r in selected))
                    return
                time.sleep(.4)
            raise TimeoutError('Live fictional request did not settle')
        current=state();available={f['key'] for group in current['catalogue']['groups'] for f in group['fields']}
        answers={key:{'value':value,'state':'reported'} for key,value in {
            'profile.sex':case['gender'],'chief_complaint.1':case['chief']}.items() if key in available}
        assert len(answers)==2,'Intake catalogue changed; do not silently skip the first card'
        client.put(care+'/intake',headers=headers[roles[1]],json={'revision':current['revision'],'answers':answers,'completed':False}).raise_for_status()
        client.post(care+'/start',headers=headers[roles[0]],json={}).raise_for_status()
        def exchange(text,phase):
            role=roles[len(result['turns'])%2];history=chat();parent=history['currentId'];user_id,reply_id=str(uuid4()),str(uuid4())
            before={r['id'] for r in calls_for(resident['id'])};started=time.time()
            payload={'model':MODEL,'stream':True,'chat_id':resident['chat_id'],'session_id':'synthetic-'+role,
                'parent_id':parent,'id':reply_id,'user_message':{'id':user_id,'content':text,'parentId':parent,'files':[],'role':'user','timestamp':int(started)},
                'messages':[{'role':'user','content':text}],'features':{'native_tools':True,'memory':False},'params':{'max_tokens':12000}}
            response=client.post('/api/chat/completions',headers=headers[role],json=payload)
            response.raise_for_status();assert response.status_code==202
            wait(response.json()['request_id'])
            history=chat();message=history['messages'].get(reply_id) or history['messages'][history['currentId']]
            answer=message.get('content') or ''
            if not answer and message.get('output'):
                answer='\n'.join(str(part.get('text','')) for item in message['output'] if isinstance(item,dict) for part in item.get('content',[]) if isinstance(part,dict))
            assert answer.strip(),'No visible final answer; preserve failed evidence'
            receipts=[r for r in calls_for(resident['id']) if r['id'] not in before]
            assert receipts and all(r['category']=='development_test' for r in receipts)
            events=client.get(care+'/diagnostics',headers=headers['admin'],params={'limit':1000}).raise_for_status().json()['records']
            spans=[r for r in events if r['stage']=='provider' and r['created_at']>=started-.1]
            contexts=[]
            for span in spans:
                entry={k:span.get(k) for k in ('id','task','turn_id','message_id','model','provider','state','master_prompt','context_inventory','selected_source_transport_coverage','selected_attachment_transport_coverage')}
                if span.get('request'):
                    entry['actual_request']=client.get(care+'/diagnostics/'+span['id']+'/request',headers=headers['admin']).raise_for_status().json()
                contexts.append(entry)
            result['turns'].append({'number':len(result['turns'])+1,'phase':phase,'role':role,'user':text,'assistant':answer,
                'seconds':round(time.time()-started,2),'message_id':reply_id,'receipts':receipts,'provider_contexts':contexts})
            private(output,result)
            with PRINT_LOCK:print(json.dumps({'case':case['id'],'turn':len(result['turns']),'phase':phase,'model_calls':len(receipts),'seconds':round(time.time()-started,1)}),flush=True)
            return answer
        try:
            answer=exchange(case['chief']+' 我是记录本次资料的医护人员，希望你主动引导，信息足够时给出专业分析、可执行康养和治疗辅助草稿。','initial')
            actor=Actor(case)
            for _ in range(7 if not case.get('urgent') else 2):
                text=actor.reply(answer)
                if text is None:break
                answer=exchange(text,'guided_intake')
            result['workflow']['hidden_fact_indices_revealed']=sorted(actor.revealed)
            for change in case['changes']:answer=exchange(change,'new_information_or_correction')
            if not case.get('urgent'):
                followups=[
                    '请先列清本档案目前已知事实、临床推断和待核实项，分别保留时间及来源；不需要重复全文方案。',
                    '护士交接：请沿用之前明确记录的资料，只指出当前最影响下一步的缺口，已经回答的问题不必重复。',
                    '暂时无法补齐剩余问题。请在说明条件和风险的同时形成中西医诊断与鉴别、具体康养、治疗辅助草稿，供医生审阅。',
                    '请把康养安排写成医护可以执行和记录的项目，包含时间、频次、观察及复评条件；不要编造已经执行或改善。',
                    '医生核对：上面的候选方案尚未全部采用，尤其候选方药不能记为当前实际用药。请确认下一次会沿用这个状态。',
                ]
                for text in followups:answer=exchange(text,'clinical_draft_and_handoff')
                # Reuse the product's document lifecycle; no direct model endpoint.
                for kind in ('intake','wellness'):
                    document=client.post(care+'/documents',headers=headers[roles[0]],json={'kind':kind}).raise_for_status().json()
                    wait()
                    document=next(d for d in state()['documents'] if d['id']==document['id'])
                    assert document['status']=='ready' and document['body'].strip()
                    result['documents'].append(document);private(output,result)
                    if kind=='intake':
                        client.post(care+'/documents/'+document['id']+'/record',headers=headers[roles[0]],json={
                            'body':'仿真医护记录核对：以上会话按来源保留，未核实信息仍为未知；候选方案未自动执行。','reviewed':True}).raise_for_status()
                plan=result['documents'][-1]
                client.post(care+'/documents/'+plan['id']+'/adopt',headers=headers[roles[0]],json={
                    'body':'仿真医生仅采用症状、作息与实际执行情况的记录和复评安排；未签署处方，未采用候选方药。',
                    'reviewed':True,'followup_at':(datetime.now(timezone.utc)+timedelta(days=7)).isoformat(),
                    'question':'请记录实际完成的安排、变化和未完成原因，不能把未执行写成有效。'}).raise_for_status()
                task=next(t for t in state()['tasks'] if t['plan_id']==plan['id'] and t['status']=='pending')
                client.post(care+'/tasks/'+task['id'],headers=headers[roles[1]],json={'revision':task['revision'],
                    'action':'respond','response':'仿真提前响应：目前只完成记录，没有药物执行和疗效证据。'}).raise_for_status()
                result['workflow'].update(plan_selected_by_simulated_doctor=True,early_task_response=True,elapsed_week_not_claimed=True)
                exchange('护士补录：本次仅完成观察记录，没有执行候选药物，也没有足够资料判断改善。请据此更新跟进重点。','execution_feedback')
                assert state()['needs_plan_review'] is True
            result['status']='completed'
        except Exception as error:
            result.update(status='failed',error_type=type(error).__name__,error=str(error)[:600])
        result['all_receipts']=calls_for(resident['id']);private(output,result)
        return {'case':case['id'],'status':result['status'],'turns':len(result['turns']),'model_calls':len(result['all_receipts']),
            'error':result.get('error')}


def main():
    global ROOT
    parser=argparse.ArgumentParser();parser.add_argument('--live-synthetic-only',action='store_true',required=True)
    parser.add_argument('--cases',default='sleep,digestive,renal,prevention');parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--run-id',default='initial');args=parser.parse_args()
    assert os.getenv('APP_BUILD_HASH')=='care-iteration-qa-20261206'
    assert os.getenv('CARE_USAGE_ENVIRONMENT')=='staging' and os.getenv('CARE_USAGE_DEFAULT_CATEGORY')=='development_test'
    assert os.getenv('CARE_USAGE_TEST_BUDGET_CNY'),'A real test spending guard is required'
    assert 1<=args.workers<=3
    assert re.fullmatch(r'[a-z0-9-]{1,40}',args.run_id)
    ROOT=ROOT/args.run_id
    ROOT.mkdir(mode=0o700,exist_ok=True)
    fixture=json.loads(Path('/app/backend/data/iteration-fixture.json').read_text())
    selected=[case for case in CASES if case['id'] in args.cases.split(',')]
    assert len(selected)==len(args.cases.split(','))
    assert all(not (ROOT/(case['id']+'.json')).exists() for case in selected),'Preserve prior runs; select fresh cases'
    # This is configuration setup, not a clinical-flow shortcut.
    with sqlite3.connect('/app/backend/data/webui.db') as db:
        assert not db.execute("SELECT 1 FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone()
        db.executemany('UPDATE care_hospital_workspace SET model_id=? WHERE id=?',[(MODEL,h) for h in fixture['hospitals']]);db.commit()
    results=[]
    with ThreadPoolExecutor(args.workers) as pool:
        futures=[pool.submit(run_case,case,fixture) for case in selected]
        for future in as_completed(futures):
            try:value=future.result()
            except Exception as error:value={'status':'failed_before_exchange','error_type':type(error).__name__,'error':str(error)[:600]}
            results.append(value);print(json.dumps(value),flush=True)
            private(ROOT/('summary-'+','.join(args.cases.split(','))+'.json'),{'synthetic_only':True,'results':results})
    if any(r['status']!='completed' for r in results):raise SystemExit(1)


if __name__=='__main__':main()
