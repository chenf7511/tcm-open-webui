"""No paid model: ordinary-chat regression beside the shared archive queue."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4
import httpx
from queue_restart_http import ROOT,MODEL,require,verify_runtime,dump


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--run-id',required=True)
    parser.add_argument('--stop-stream',action='store_true',help='Stop the synthetic tail fixture using the real native personal-chat API')
    args=parser.parse_args();require(args.run_id.isalnum(),'safe_run_id_required')
    fixture,runtime=verify_runtime(production_compatible=True)
    output=ROOT/('personal-chat-'+args.run_id);require(not output.exists(),'preserve_evidence');output.mkdir(mode=0o700)
    report={'synthetic_only':True,'runtime':runtime,'checks':{},'driver_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        with httpx.Client(base_url='http://127.0.0.1:28190',timeout=35,trust_env=False) as client:
            signed=client.post('/api/v1/auths/signin',json=fixture['accounts']['doctor']).raise_for_status().json()
            headers={'Authorization':'Bearer '+signed['token']}
            uid,rid=str(uuid4()),str(uuid4());marker='SYNTH_WEB_CANCEL_TAIL_HOLD_12' if args.stop_stream else 'SYNTH_ORDINARY_CHAT_'+uuid4().hex[:8]
            user_message={'id':uid,'role':'user','content':marker,'timestamp':int(time.time()),'parentId':None,'childrenIds':[rid]}
            reply={'id':rid,'role':'assistant','content':'','parentId':uid,'childrenIds':[],'done':False,'model':MODEL}
            created=client.post('/api/v1/chats/new',headers=headers,json={'chat':{
                'title':'纯虚构普通会话回归','models':[MODEL],'messages':[user_message,reply],
                'history':{'currentId':rid,'messages':{uid:user_message,rid:reply}}}}).raise_for_status().json()
            chat_id=created['id'];report['chat_id']=chat_id
            payload={'model':MODEL,'stream':True,'chat_id':chat_id,'id':rid,'session_id':'synthetic-personal',
                'parent_id':None,'messages':[{'role':'user','content':marker}],
                'message_ids':[{'model_id':MODEL,'message_id':rid}],
                'features':{'native_tools':False,'memory':False},'params':{'max_tokens':1000}}
            response=client.post('/api/chat/completions',headers=headers,json=payload).raise_for_status()
            require(response.status_code!=202,'personal_chat_wrongly_entered_archive_queue')
            if args.stop_stream:
                require(response.json().get('task_ids'),'native_personal_background_task_required')
                started=time.time()
                for _ in range(75):
                    matching=[]
                    for path in (ROOT/'provider-captures').glob('*.json'):
                        if path.stat().st_mtime<started-2:continue
                        captured=json.loads(path.read_text())
                        users=[m.get('content') for m in captured.get('messages',[]) if m.get('role')=='user']
                        if users and users[-1]==marker:matching.append(path)
                    if matching:break
                    time.sleep(.2)
                else:raise TimeoutError('synthetic_personal_provider_request_not_observed')
                time.sleep(.4)
                client.post('/api/tasks/chat/'+chat_id+'/stop',headers=headers).raise_for_status()
            for _ in range(120):
                chat=client.get('/api/v1/chats/'+chat_id,headers=headers).raise_for_status().json()
                saved=chat['chat']['history']['messages'].get(rid,{})
                if saved.get('done') is True:break
                time.sleep(.25)
            else:raise TimeoutError('ordinary_chat_not_completed')
            expected='SYNTH_PARTIAL_ONLY_BUFFERED_TAIL_RECEIVED_NOT_CHECKPOINTED' if args.stop_stream else '已记录本次合成资料'
            require(expected in saved.get('content',''),'ordinary_final_text_not_saved')
            require(not saved.get('error') and not (saved.get('meta') or {}).get('care_generation'),'ordinary_success_marked_interrupted')
            with sqlite3.connect('file:'+str(ROOT/'data/webui.db')+'?mode=ro',uri=True) as db:
                require(db.execute("select count(*) from care_chat_request where json_extract(payload,'$.chat_id')=?",(chat_id,)).fetchone()[0]==0,
                    'ordinary_chat_has_care_queue_request')
            report['checks'].update(native_personal_completion=True,no_archive_queue=True,final_text_retained=True,no_interruption_warning=True)
            if args.stop_stream:
                require(any(item.get('status')=='incomplete' for item in saved.get('output') or []),'ordinary_stop_not_marked_incomplete_natively')
                report['checks']['native_personal_stop_keeps_original_protocol']=True
                report['checks']['full_tail_retained_after_native_stop']=True
            report['saved_message']=saved
            report['status']='passed';print(json.dumps({'status':'passed','checks':report['checks']}))
    except Exception as error:
        report['status']='failed';report['error_type']=type(error).__name__
        # httpx failure call logs can include authentication. Persist no request
        # headers or unchecked transport exception body to public console.
        raise RuntimeError('ordinary_synthetic_chat_failed_'+type(error).__name__) from None
    finally:dump(output/'result.json',report)


if __name__=='__main__':main()
