"""Host-only actual restart recovery. Only the guarded synthetic container changes."""
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request,urlopen
from urllib.error import URLError
from uuid import uuid4

ROOT=Path('/root/care-context-qa-20261205')
NAME=ROOT.name


def run(*args):return subprocess.check_output(args,text=True).strip()
def inspect(name):return json.loads(run('docker','inspect',name))[0]


def main():
    info=inspect(NAME)
    assert info['Config']['Labels'].get('qiyuan.synthetic-only')=='true'
    assert all(m['Source'].startswith(str(ROOT)+'/') or (m['Destination']=='/app/build' and not m['RW']) for m in info['Mounts'])
    production=inspect('customer-care-preview')['Id']
    old_pid=run('systemctl','show','tcm-agent.service','-p','MainPID')
    fixture=json.loads((ROOT/'data/context-acceptance/browser-fixture.json').read_text());assert fixture['synthetic_only']
    accounts=json.loads((ROOT/'accounts.json').read_text())
    def api(path,payload=None,headers=None):
        headers={'Content-Type':'application/json',**(headers or {})}
        with urlopen(Request('http://127.0.0.1:28185'+path,data=json.dumps(payload).encode() if payload is not None else None,
                     headers=headers),timeout=15) as response:return json.load(response)
    auth=api('/api/v1/auths/signin',{'email':'nurse@workspace-qa.example.invalid','password':accounts['nurse']})
    headers={'Authorization':'Bearer '+auth['token'],'X-Care-Hospital-ID':fixture['hospital_id']}
    care='/api/v1/hospital/care/'+fixture['resident_id']
    chatpath='/api/v1/chats/'+fixture['chat_id']
    # Recover only this deterministic fixture if a preceding harness readiness
    # failure left its already-ended synthetic upstream in the recovery state.
    for pending in api(care+'/requests',headers=headers)['items']:
        if pending['status']=='recovery_required' and pending['content'].startswith('SYNTH_BROWSER_QUEUE_RESTART_'):
            assert time.time()-pending['created_at']>30
            api(care+'/requests/'+pending['id'],{'action':'recover','confirmed_stopped':True},headers)
    history=api(chatpath,headers=headers)['chat']['history']
    identifier,reply=str(uuid4()),str(uuid4())
    marker='SYNTH_BROWSER_QUEUE_RESTART_'+uuid4().hex[:8]
    api('/api/chat/completions',{'model':'eval-context-model','stream':True,'chat_id':fixture['chat_id'],'id':reply,
        'session_id':'synthetic-restart','parent_id':history['currentId'],'messages':[{'role':'user','content':marker}],
        'features':{'native_tools':False,'memory':False},'params':{'max_tokens':1200},
        'user_message':{'id':identifier,'role':'user','content':marker,'files':[],
                        'timestamp':int(time.time()),'parentId':history['currentId']}},headers)
    for _ in range(40):
        data=api(care+'/requests',headers=headers)
        row=next(r for r in data['items'] if r['id']==identifier)
        if row['status']=='running':break
        time.sleep(.25)
    else:raise TimeoutError('Synthetic request did not start')
    run('docker','restart','--time','5',NAME)
    for _ in range(120):
        try:
            if api('/health').get('status') is True:break
        except (OSError,URLError,TimeoutError):pass
        time.sleep(1)
    else:raise TimeoutError('QA restart readiness')
    for _ in range(60):
        data=api(care+'/requests',headers=headers)
        row=next(r for r in data['items'] if r['id']==identifier)
        if row['status']=='recovery_required':break
        time.sleep(1)
    else:raise AssertionError('Interrupted request did not require explicit recovery: '+str(row['status']))
    final=api(chatpath,headers=headers)['chat']['history']['messages']
    assert sum(m.get('role')=='user' and m.get('content')==marker for m in final.values())==1
    # The deterministic provider has ended by now. This is an operator test
    # acknowledgement, never a real expert or clinical confirmation.
    api(care+'/requests/'+identifier,{'action':'recover','confirmed_stopped':True},headers)
    data=api(care+'/requests',headers=headers)
    row=next(r for r in data['items'] if r['id']==identifier)
    assert row['status']=='failed' and not data['active']
    assert inspect(NAME)['Id']==info['Id']
    assert inspect('customer-care-preview')['Id']==production
    assert run('systemctl','show','tcm-agent.service','-p','MainPID')==old_pid
    report={'synthetic_only':True,'checks':{'actual_qa_restart_keeps_original_message_once':'passed',
        'interrupted_upstream_not_silently_retried':'passed','explicit_operator_recovery_releases_lane':'passed',
        'production_ids_and_original_pid_unchanged':'passed'},'request_id':identifier}
    (ROOT/'data/context-acceptance/restart-recovery-results.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':main()
