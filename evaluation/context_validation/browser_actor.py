"""A second synthetic account sends while a real QA browser stays open."""
import argparse
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4
import httpx


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--marker',required=True)
    args=parser.parse_args()
    assert args.marker.startswith('SYNTH_BROWSER_QUEUE_') and not args.output.exists()
    fixture=json.loads(args.fixture.read_text(encoding='utf-8'));assert fixture['synthetic_only']
    raw=subprocess.run(['ssh','-o','BatchMode=yes','root@39.96.116.122',
        'cat /root/care-context-qa-20261205/accounts.json'],capture_output=True,encoding='utf-8',check=True).stdout
    accounts=json.loads(raw)
    report={'synthetic_only':True,'marker':args.marker,'states':[],'checks':{}}
    with httpx.Client(base_url='http://127.0.0.1:28185',timeout=30) as client:
        value=client.post('/api/v1/auths/signin',json={'email':'nurse@workspace-qa.example.invalid',
            'password':accounts['nurse']}).raise_for_status().json()
        headers={'Authorization':'Bearer '+value['token'],'X-Care-Hospital-ID':fixture['hospital_id']}
        path='/api/v1/hospital/care/'+fixture['resident_id']
        chatpath='/api/v1/chats/'+fixture['chat_id']
        history=client.get(chatpath,headers=headers).raise_for_status().json()['chat']['history']
        identifier,reply=str(uuid4()),str(uuid4())
        payload={'model':'eval-context-model','stream':True,'chat_id':fixture['chat_id'],'id':reply,
            'session_id':'synthetic-nurse-http','parent_id':history['currentId'],
            'messages':[{'role':'user','content':args.marker}],'features':{'native_tools':False,'memory':False},
            'params':{'max_tokens':1200},'user_message':{'id':identifier,'role':'user','content':args.marker,
                'timestamp':int(time.time()),'parentId':history['currentId'],'files':[]}}
        response=client.post('/api/chat/completions',headers=headers,json=payload)
        assert response.status_code==202,response.text
        report.update(request_id=identifier,reply_id=reply,queued_at=time.time())
        args.output.write_text(json.dumps(report),encoding='utf-8')
        for _ in range(300):
            data=client.get(path+'/requests',headers=headers).raise_for_status().json()
            report['states'].append({'time':time.time(),'active':[[r['id'],r['status']] for r in data['active']]})
            current=next(row for row in data['items'] if row['id']==identifier)
            if current['status'] in ('completed','failed','cancelled','recovery_required'):
                assert current['status']=='completed',current
                break
            time.sleep(.25)
        else:raise TimeoutError('Browser partner request')
        final=client.get(chatpath,headers=headers).raise_for_status().json()['chat']['history']['messages']
        assert sum(m.get('role')=='user' and m.get('content')==args.marker for m in final.values())==1
        assert all(sum(status=='running' for _,status in row['active'])<=1 for row in report['states'])
        report['checks']={'second_account_shared_archive_send':'passed','at_most_one_running':'passed','original_message_once':'passed'}
        report['completed_at']=time.time()
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'checks':report['checks']}))


if __name__=='__main__':main()
