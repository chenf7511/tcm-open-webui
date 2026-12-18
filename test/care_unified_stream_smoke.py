"""Real HTTP/queue/provider protocol acceptance; fictional isolated QA only."""
import json, os, sqlite3, time
from pathlib import Path
from uuid import uuid4
import httpx


def main():
    assert os.environ.get('APP_BUILD_HASH') == 'care-iteration-qa-20261206-stream'
    assert os.environ.get('CARE_PHONE_AUTH_TEST_ONLY') == '1'
    data=Path('/app/backend/data')
    fixture=json.loads((data/'browser-collaboration-fixture.json').read_text())
    assert fixture['synthetic_only']
    run=uuid4().hex[:8]
    report={'synthetic_only':True,'run':run,'checks':{},'requests':[]}
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=45) as client:
        headers={}
        for role in ('doctor','nurse','admin'):
            session=client.post('/api/v1/auths/signin',json=fixture['accounts'][role]).raise_for_status().json()
            headers[role]={'Authorization':'Bearer '+session['token'],'X-Care-Hospital-ID':fixture['hospital_id']}
        def api(path,method='GET',body=None,role='doctor',status=200):
            result=client.request(method,path,json=body,headers=headers[role])
            assert result.status_code==status,(path,result.status_code,result.text[:900])
            return result.json()
        resident=api('/api/v1/hospital/residents','POST',{'name':'纯虚构统一流式 '+run})['resident']
        rid=resident['id'];care='/api/v1/hospital/care/'+rid;chat='/api/v1/chats/'+resident['chat_id']
        report.update(resident_id=rid,hospital_id=fixture['hospital_id'],chat_id=resident['chat_id'])
        api(care+'/start','POST',{})
        # A small exact legacy original, following the actual import table/schema.
        workflow={'reasoning_models':[{'model_id':'synthetic-old','version':1,'created_at':'2026-11-16T01:00:00Z',
            'content':{'format':'narrative','summary':'SYNTH_LEGACY_DIAGNOSIS 原诊断分析仅为历史模型稿'}}],
            'care_plans':[{'plan_id':'synthetic-old-w','version':1,'mode':'wellness','created_at':'2026-11-16T01:01:00Z',
                'content':{'format':'narrative','summary':'SYNTH_LEGACY_WELLNESS 原康养建议'}},
                {'plan_id':'synthetic-old-t','version':1,'mode':'treatment_assist','created_at':'2026-11-16T01:02:00Z',
                'content':{'format':'narrative','summary':'SYNTH_LEGACY_TREATMENT 原治疗辅助'}}]}
        sections={'current':{'encounter_id':'synthetic-legacy-'+run,'encounter_number':1,
            'encounter_type':'initial','workflow':workflow}}
        with sqlite3.connect(data/'webui.db') as db:
            db.execute('INSERT INTO care_legacy_archive(id,namespace,source_case_id,hospital_id,resident_id,source_revision,source_digest,sections,imported_at,source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('synthetic-stream-'+run,'synthetic-stream',run,fixture['hospital_id'],rid,1,'a'*64,json.dumps(sections),int(time.time()),'2026-11-16T01:03:00Z'))
        def history():return api(chat)['chat']['history']
        def send(text,kind=None,role='doctor'):
            mid,reply=str(uuid4()),str(uuid4());parent=history()['currentId']
            payload={'model':'eval-context-model','stream':True,'chat_id':resident['chat_id'],
                'session_id':'synthetic-stream-'+run+'-'+role,'parent_id':parent,'id':reply,
                'user_message':{'id':mid,'role':'user','content':text,'parentId':parent,'files':[],'timestamp':int(time.time())},
                'messages':[{'role':'user','content':text}],'features':{'native_tools':True,'memory':False}}
            if kind:payload['care_task']=kind
            result=api('/api/chat/completions','POST',payload,role=role,status=202)
            report['requests'].append({'id':mid,'reply':reply,'task':kind or 'conversation'})
            return mid,reply,result
        def wait(mid,reply,partial=False):
            start=time.monotonic();seen=False
            while time.monotonic()-start<100:
                states=api(care+'/requests');job=next((j for j in states['items'] if j['id']==mid),None)
                message=history()['messages'].get(reply,{})
                if message.get('content') and message.get('done') is False:seen=True
                if job and job['status'] in ('completed','failed','cancelled'):
                    assert not partial or seen,'Did not observe actual persisted partial text'
                    return job,message
                time.sleep(.15)
            raise AssertionError(('request did not terminate',mid,states))
        mid,reply,_=send('SYNTH_STREAM_HOLD 请基于迁入的历史诊断、康养和治疗辅助继续分析。','wellness')
        job,message=wait(mid,reply,partial=True);assert job['status']=='completed',job
        care_data=api(care)
        doc=next(d for d in care_data['documents'] if d.get('reply_message_id')==reply)
        assert doc['body']==message['content'] and doc['status']=='ready'
        again=api(care+'/replies/'+reply+'/document','POST',{'kind':'wellness'})
        assert again['id']==doc['id'] and again['body']==message['content']
        report['checks']['streamed_plan_and_exact_idempotent_save']=True
        report['first_plan']=doc['id']
        mid,reply,_=send('请继续说明迁入结果与本次补充之间的关系。')
        job,message=wait(mid,reply);assert job['status']=='completed',job
        before=len(report['requests'])
        selected=api(care+'/replies/'+reply+'/document','POST',{'kind':'wellness'})
        selected2=api(care+'/replies/'+reply+'/document','POST',{'kind':'wellness'})
        assert selected['body']==message['content'] and selected['id']==selected2['id']
        report['checks']['natural_reply_saved_without_inference']=len(report['requests'])==before
        adopted=api(care+'/documents/'+selected['id']+'/adopt','POST',{'body':selected['body']+'\n医生明确修订：仅为软件验收。',
            'reviewed':True,'followup_at':time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(time.time()+86400)),
            'question':'纯虚构软件验收回访'})
        assert adopted['id']==selected['id']
        mid,reply,_=send('护士补充：本次只确认一次软件测试记录，不代表治疗已执行。',role='nurse')
        job,message=wait(mid,reply);assert job['status']=='completed',job
        assert api(care,role='nurse')['active_plan']['adopted_body'].endswith('仅为软件验收。')
        report['checks']['shared_adoption_and_followup_context']=True
        mid,reply,_=send('SYNTH_STREAM_TOOL_HISTORY 请通过原生历史工具读取迁入来源，再给出完整分析。','wellness')
        job,message=wait(mid,reply);assert job['status']=='completed',job
        assert any(item.get('name')=='read_care_archive_history' for item in message.get('output',[])),message.get('output')
        tool_doc=next(d for d in api(care)['documents'] if d.get('reply_message_id')==reply)
        assert tool_doc['body']==message['content']
        report['checks']['native_tool_continuation_saved_as_one_result']=True
        mid,reply,_=send('请只整理本次新增资料，不添加新的建议。','intake')
        job,message=wait(mid,reply);assert job['status']=='completed',job
        record=next(d for d in api(care)['documents'] if d.get('reply_message_id')==reply)
        assert record['kind']=='intake' and record['body']==message['content']
        assert api(care)['latest_reply']['kind']=='intake'
        report['checks']['record_task_is_streamed_and_keeps_its_type']=True
        mid,reply,_=send('SYNTH_STREAM_CUTOFF 只验证截断状态。','wellness')
        job,message=wait(mid,reply)
        assert not any(d.get('reply_message_id')==reply for d in api(care)['documents'])
        api(care+'/replies/'+reply+'/document','POST',{'kind':'wellness'},status=409)
        report['checks']['truncated_reply_cannot_be_adopted']=True
        mid,reply,_=send('SYNTH_STREAM_HOLD 只验证停止后的部分正文。','wellness')
        for _ in range(150):
            partial=history()['messages'].get(reply,{})
            if partial.get('content') and not partial.get('done'):break
            time.sleep(.1)
        assert partial.get('content')
        api(care+'/requests/'+mid,'POST',{'action':'cancel'})
        job,message=wait(mid,reply);assert job['status']=='cancelled',job
        assert message.get('content') and message.get('error')
        api(care+'/replies/'+reply+'/document','POST',{'kind':'wellness'},status=409)
        report['checks']['cancelled_partial_is_retained_but_not_adoptable']=True
        # The second member must wait and receive the first completed reply in context.
        first=send('SYNTH_STREAM_HOLD 医生第一条排队验收。','wellness')
        second=send('护士第二条排队验收，沿用前一条回复。',role='nurse')
        states=api(care+'/requests');assert any(j['status']=='queued' for j in states['active'])
        assert sum(j['status']=='running' for j in states['active'])<=1
        for item in (first,second):
            job,_=wait(item[0],item[1]);assert job['status']=='completed',job
        report['checks']['two_members_serialized']=True
        mid,reply,_=send('SYNTH_STREAM_HOLD 验证生成中资料变化。','wellness')
        for _ in range(150):
            if history()['messages'].get(reply,{}).get('content'):break
            time.sleep(.1)
        latest=api(care);field=latest['catalogue']['groups'][0]['fields'][0]['key']
        api(care+'/intake','PUT',{'revision':latest['revision'],'answers':{field:{'state':'reported','value':'SYNTH_FACT_CHANGED_DURING_STREAM'}}})
        job,message=wait(mid,reply);assert job['status']=='completed',job
        stale=next(d for d in api(care)['documents'] if d.get('reply_message_id')==reply)
        api(care+'/documents/'+stale['id']+'/adopt','POST',{'body':stale['body'],'reviewed':True,
            'followup_at':time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(time.time()+86400)),
            'question':'不应接受过时草稿'},status=409)
        report['checks']['changed_facts_invalidate_streamed_plan']=True
        # Guidance never quietly spends a second non-streaming generation.
        api(care+'/documents','POST',{'kind':'guidance'},status=410)
        report['checks']['retired_background_guidance_rejected']=True
        report['current_reply']=reply
        print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
