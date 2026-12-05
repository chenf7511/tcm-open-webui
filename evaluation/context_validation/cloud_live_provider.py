"""Host-only: add one bounded real-model connection to isolated synthetic QA.

Reads production provider configuration read-only. Never prints/export credentials.
The deterministic fixture provider remains unchanged and never forwards requests.
"""
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT=Path('/root/care-context-qa-20261205')


def main():
    assert ROOT.resolve()==Path('/root/care-context-qa-20261205') and not ROOT.is_symlink()
    accounts=json.loads((ROOT/'accounts.json').read_text())
    def api(path,payload=None,token=None):
        headers={'Content-Type':'application/json'}
        if token:headers['Authorization']='Bearer '+token
        with urlopen(Request('http://127.0.0.1:28185'+path,
            data=json.dumps(payload).encode() if payload is not None else None,headers=headers),timeout=30) as response:
            return json.load(response)
    auth=api('/api/v1/auths/signin',{'email':'admin@workspace-qa.example.invalid','password':accounts['admin']})
    token=auth['token']
    current=api('/openai/config',token=token)
    backup=ROOT/'provider-config-before-live.json'
    if not backup.exists():
        backup.write_text(json.dumps(current));backup.chmod(0o600)
    with sqlite3.connect('file:/root/customer-care-preview/data/webui.db?mode=ro',uri=True) as db:
        cfg={k:json.loads(v) for k,v in db.execute("SELECT key,value FROM config WHERE key LIKE 'openai.%'")}
    bases,keys=cfg['openai.api_base_urls'],cfg['openai.api_keys']
    index=next(i for i,b in enumerate(bases) if (urlsplit(b).hostname or '').endswith('.aliyuncs.com') and keys[i])
    if bases[index] not in current['OPENAI_API_BASE_URLS']:
        slot=len(current['OPENAI_API_BASE_URLS'])
        current['OPENAI_API_BASE_URLS'].append(bases[index]);current['OPENAI_API_KEYS'].append(keys[index])
        current.setdefault('OPENAI_API_CONFIGS',{})[str(slot)]={'enable':True,'model_ids':['deepseek-v4.1-flash-1017']}
        api('/openai/config/update',current,token)
    # Match the application's existing base-model access convention. An alias
    # alone doesn't grant the test account access to an unregistered base row.
    with sqlite3.connect('file:'+str(ROOT/'data/webui.db')+'?mode=ro',uri=True) as db:
        base_registered=db.execute('SELECT 1 FROM model WHERE id=?',('deepseek-v4.1-flash-1017',)).fetchone()
    if not base_registered:
        api('/api/v1/models/create',{'id':'deepseek-v4.1-flash-1017','name':'Synthetic Real Base Model',
            'meta':{'capabilities':{'vision':True,'builtin_tools':True}},'params':{'max_tokens':12000},
            'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]},token)
    models=api('/api/models?refresh=true',token=token)
    if not any(item['id']=='qa-real-clinical-model' for item in models.get('data',[])):
        api('/api/v1/models/create',{'id':'qa-real-clinical-model','base_model_id':'deepseek-v4.1-flash-1017',
            'name':'Synthetic Real Model','meta':{'capabilities':{'vision':True,'builtin_tools':True}},
            'params':{'max_tokens':12000},'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]},token)
    models=api('/api/models?refresh=true',token=token)
    assert any(item['id']=='qa-real-clinical-model' for item in models.get('data',[])), 'QA model catalog not ready'
    print(json.dumps({'synthetic_qa_only':True,'real_model':'deepseek-v4.1-flash-1017',
                      'credentials_remain_on_host':True,'production_config_unchanged':True}))


if __name__=='__main__':main()
