"""A single fictional request in the explicitly allowlisted production test institution."""
import hashlib
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from uuid import uuid4

ROOT=Path('/root/customer-care-preview')
EVIDENCE=ROOT/'context-pilot-20261205'
HOSPITAL='917e1923-0384-47d1-a1a1-d782920fe193'


def run(*args):return subprocess.check_output(args,text=True).strip()
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--resume-existing-synthetic',action='store_true')
    args=parser.parse_args()
    preflight=json.loads((EVIDENCE/'preflight.json').read_text())
    manifest=json.loads((ROOT/'release.json').read_text())
    assert manifest['backend_commit'].startswith('499d101')
    env=dict(line.split('=',1) for line in (ROOT/'env').read_text().splitlines() if '=' in line)
    assert env['CARE_CONTEXT_HOSPITAL_IDS']==HOSPITAL and env['CARE_CONTEXT_BUDGET_POLICY']=='v1'
    credentials=json.loads((ROOT/'platform-admin.json').read_text())
    headers={'Content-Type':'application/json'}
    def api(path,value=None,method=None):
        with urlopen(Request('http://127.0.0.1:28184'+path,headers=headers,
            data=json.dumps(value,ensure_ascii=False).encode() if value is not None else None,method=method),timeout=30) as response:
            return json.load(response)
    token=api('/api/v1/auths/signin',{'email':credentials['email'],'password':credentials['password']})['token']
    headers.update(Authorization='Bearer '+token)
    retrieval=api('/api/v1/retrieval/config')
    saved=EVIDENCE/'retrieval-before.json'
    if not saved.exists():saved.write_text(json.dumps(retrieval));saved.chmod(0o600)
    # Only these two settings change; existing embedding/provider settings stay intact.
    api('/api/v1/retrieval/config/update',{'CONTENT_EXTRACTION_ENGINE':'tika','TIKA_SERVER_URL':'http://tika:9998'})
    assert api('/api/v1/retrieval/config')['CONTENT_EXTRACTION_ENGINE']=='tika'
    headers['X-Care-Hospital-ID']=HOSPITAL
    suffix=uuid4().hex[:8]; name='合成上下文发布验收'+suffix; number='SYNTH-PILOT-'+suffix
    if args.resume_existing_synthetic:
        previous=json.loads((EVIDENCE/'canary-resident.json').read_text());assert previous['synthetic_only']
        resident=api('/api/v1/hospital/residents/'+previous['id'])
        assert resident['number']==previous['number'].upper() and resident['number'].startswith('SYNTH-PILOT-')
        assert resident['name']=='合成上下文发布验收'+previous['number'].rsplit('-',1)[1].lower()
        name=resident['name']
    else:
        resident=api('/api/v1/hospital/residents',{'name':name,'number':number,'request_id':str(uuid4())})['resident']
    number=resident['number']  # The application canonicalizes identifiers.
    (EVIDENCE/'canary-resident.json').write_text(json.dumps({'synthetic_only':True,'id':resident['id'],'number':number}))
    care='/api/v1/hospital/care/'+resident['id']
    result={'synthetic_only':True,'backend_commit':manifest['backend_commit'],'hospital_id':HOSPITAL,'checks':{}}
    try:
        if not args.resume_existing_synthetic:api(care+'/start',{})
        chatpath='/api/v1/chats/'+resident['chat_id']; history=api(chatpath)['chat']['history']
        identifier,reply=str(uuid4()),str(uuid4())
        text='SYNTH_CONTEXT_PILOT_20261205：这是虚构技术验收档案，未提供任何真实健康资料。请仅用一句中文确认收到，不生成医学建议。'
        if args.resume_existing_synthetic:
            identifier=next(m['id'] for m in history['messages'].values() if m.get('role')=='user' and m.get('content')==text)
            reply=next(m['id'] for m in history['messages'].values() if m.get('role')=='assistant' and m.get('parentId')==identifier)
        else:api('/api/chat/completions',{'model':'deepseek-v4.1-flash-1017','stream':True,'chat_id':resident['chat_id'],
            'id':reply,'session_id':'synthetic-release-canary','parent_id':history['currentId'],
            'messages':[{'role':'user','content':text}],'features':{'native_tools':False,'memory':False},
            'params':{'max_tokens':1200},'user_message':{'id':identifier,'role':'user','content':text,'files':[],
                'timestamp':int(time.time()),'parentId':history['currentId']}})
        for _ in range(240):
            queue=api(care+'/requests');row=next(row for row in queue['items'] if row['id']==identifier)
            if row['status'] in ('completed','failed'):break
            time.sleep(.5)
        assert row['status']=='completed',row['status']
        records=api(care+'/diagnostics')['records']
        provider=next(r for r in records if r['stage']=='provider' and r.get('task')=='conversation' and r.get('message_id')==reply)
        assert provider['master_prompt']['version'].endswith('-v8') and provider['master_prompt']['present']
        assert provider['unified_context_budget']['configured_context_window']==262144
        assert not provider['unified_context_budget']['hard_budget_exceeded']
        actual=api(care+'/diagnostics/'+provider['id']+'/request')
        with urlopen(Request('http://127.0.0.1:28184'+care+'/diagnostics/'+provider['id']+'/response',headers=headers),timeout=30) as response:
            (EVIDENCE/'synthetic-canary-response.txt').write_bytes(response.read())
        (EVIDENCE/'synthetic-canary-request.json').write_text(json.dumps(actual,ensure_ascii=False))
        (EVIDENCE/'synthetic-canary-provider.json').write_text(json.dumps(provider))
        assert actual['model']=='deepseek-v4.1-flash-1017' and text in json.dumps(actual,ensure_ascii=False)
        final=api(chatpath)['chat']['history']['messages']
        assert sum(m.get('role')=='user' and m.get('content')==text for m in final.values())==1
        assert final[reply].get('content','').strip()
        result.update(provider_trace_id=provider['id'],budget=provider['unified_context_budget'])
        result['checks'].update(real_provider_canary='passed',master_v8_in_actual_request='passed',
            verified_model_operating_capacity='passed',original_message_once='passed',tika_configured='passed')
    finally:
        current=api('/api/v1/hospital/residents/'+resident['id'])
        assert current['name']==name and current['number']==number and number.startswith('SYNTH-PILOT-')
        deleted=api('/api/v1/hospital/residents/'+resident['id'],{'revision':current['revision'],'number':number,
            'reason':'本轮合成发布验收结束，清理本脚本唯一创建的档案'},'DELETE')['resident']
        api('/api/v1/hospital/residents/'+resident['id']+'/purge',{'revision':deleted['revision'],'number':number,
            'confirmed':True,'request_id':str(uuid4())},'DELETE')
        with sqlite3.connect('file:'+str(ROOT/'data/webui.db')+'?mode=ro',uri=True) as db:
            assert not db.execute('SELECT 1 FROM hospital_resident WHERE id=?',(resident['id'],)).fetchone()
        result['checks']['only_created_synthetic_archive_purged']='passed'
        (EVIDENCE/'canary-result.json').write_text(json.dumps(result,indent=2))
    assert run('systemctl','show','tcm-agent.service','-p','MainPID')==preflight['preflight']['original_tcm_pid']
    assert sha(Path('/etc/caddy/customer-care-preview.caddy'))==preflight['preflight']['caddy_config_sha256']
    assert json.loads(run('docker','inspect','hospital-eval-pgvector'))[0]['Id']==preflight['preflight']['vector_container']
    result['checks']['original_backend_proxy_and_vector_unchanged']='passed'
    (EVIDENCE/'canary-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({'checks':result['checks'],'backend_commit':result['backend_commit']}))


if __name__=='__main__':main()
