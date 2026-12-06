"""Final HTTP positive/negative adoption checks; deterministic provider only."""
import json,os,sqlite3,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH')=='care-iteration-qa-20261206'
    root=Path('/app/backend/data');f=json.loads((root/'iteration-fixture.json').read_text());headers=f['headers']['doctor']
    with sqlite3.connect(root/'webui.db') as db:
        assert not db.execute("SELECT 1 FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone()
        db.execute('UPDATE care_hospital_workspace SET model_id=? WHERE id=?',('eval-context-model',f['hospitals'][0]));db.commit()
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=90) as c:
        def resident():return c.post('/api/v1/hospital/residents',headers=headers,json={'name':'合成边界核对 '+uuid4().hex[:6]}).raise_for_status().json()['resident']
        subject=resident();other=resident();care='/api/v1/hospital/care/'+subject['id']
        adoption={'body':'合成仅采用观察记录，不执行治疗','reviewed':True,
            'followup_at':(datetime.now(timezone.utc)+timedelta(days=7)).isoformat(),'question':'合成工程核对实际完成情况'}
        c.post(care+'/start',headers=headers,json={}).raise_for_status()
        def wait():
            for _ in range(300):
                queue=c.get(care+'/requests',headers=headers).raise_for_status().json()
                if not queue['active']:
                    assert all(r['status']=='completed' for r in queue['items']);return
                time.sleep(.2)
            raise TimeoutError('Boundary HTTP queue')
        def exchange(text):
            h=c.get('/api/v1/chats/'+subject['chat_id'],headers=headers).raise_for_status().json()['chat']['history']
            payload={'model':'eval-context-model','stream':True,'chat_id':subject['chat_id'],'session_id':'synthetic-boundary',
                'parent_id':h['currentId'],'id':str(uuid4()),'params':{'max_tokens':1000},'features':{'native_tools':False,'memory':False},
                'messages':[{'role':'user','content':text}],
                'user_message':{'id':str(uuid4()),'role':'user','parentId':h['currentId'],'content':text,'files':[],'timestamp':int(time.time())}}
            c.post('/api/chat/completions',headers=headers,json=payload).raise_for_status();wait()
        def generate():
            doc=c.post(care+'/documents',headers=headers,json={'kind':'wellness'}).raise_for_status().json();wait()
            state=c.get(care,headers=headers).raise_for_status().json()
            return next(row for row in state['documents'] if row['id']==doc['id'])
        exchange('纯合成工程测试：睡眠时长未知，仅核对方案流程，不能作为真实诊疗。')
        doc=generate();assert doc['status']=='ready'
        # A genuine update to another client is harmless to this document.
        current=c.get('/api/v1/hospital/residents/'+other['id'],headers=headers).raise_for_status().json()
        c.put('/api/v1/hospital/residents/'+other['id']+'/summary',headers=headers,json={'summary':'合成其他档案新信息','revision':current['revision']}).raise_for_status()
        c.post(care+'/documents/'+doc['id']+'/adopt',headers=headers,json=adoption).raise_for_status()
        doc=generate()
        exchange('本档案出现新的明确更正，先前内容需要重新核对。')
        assert c.post(care+'/documents/'+doc['id']+'/adopt',headers=headers,json=adoption).status_code==409
        report={'synthetic_only':True,'provider':'protocol_mock','other_archive_change_allowed':True,'own_new_facts_reject_stale_adoption':True}
        (root/'workflow-boundaries-result.json').write_text(json.dumps(report));print(json.dumps(report))


if __name__=='__main__':main()
