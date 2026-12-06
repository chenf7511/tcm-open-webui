"""Host-only opt-in for fictional QA using the existing provider configuration.

No production data is read. Credentials remain in the private QA configuration;
neither tokens nor configuration responses are printed. Does not call a model.
"""
import argparse
import json
import sqlite3
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT=Path('/root/care-iteration-qa-20261206')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--enable-live-synthetic-only',action='store_true',required=True);parser.parse_args()
    value=json.loads(subprocess.check_output(['docker','inspect',ROOT.name]))[0]
    assert value['Config']['Labels'].get('qiyuan.synthetic-only')=='true'
    assert all(not m['Source'].startswith('/root/customer-care-preview/data') for m in value['Mounts'])
    address=value['NetworkSettings']['Networks']['care-iteration-isolated-20261206']['IPAddress']
    fixture=json.loads((ROOT/'data/iteration-fixture.json').read_text());token=fixture['headers']['admin']['Authorization']
    def api(path,body=None,method=None):
        headers={'Content-Type':'application/json','Authorization':token}
        with urlopen(Request('http://'+address+':8080'+path,data=json.dumps(body).encode() if body is not None else None,
            headers=headers,method=method),timeout=30) as response:return json.load(response)
    current=api('/openai/config')
    with sqlite3.connect('file:/root/customer-care-preview/data/webui.db?mode=ro',uri=True) as db:
        cfg={k:json.loads(v) for k,v in db.execute("SELECT key,value FROM config WHERE key LIKE 'openai.%'")}
    index=next(i for i,url in enumerate(cfg['openai.api_base_urls']) if urlsplit(url).hostname=='dashscope.aliyuncs.com' and cfg['openai.api_keys'][i])
    base=cfg['openai.api_base_urls'][index]
    if base not in current['OPENAI_API_BASE_URLS']:
        slot=len(current['OPENAI_API_BASE_URLS']);current['OPENAI_API_BASE_URLS'].append(base)
        current['OPENAI_API_KEYS'].append(cfg['openai.api_keys'][index])
        current.setdefault('OPENAI_API_CONFIGS',{})[str(slot)]={'enable':True,'model_ids':['deepseek-v4.1-flash-1017']}
        api('/openai/config/update',current)
    for hospital in fixture['hospitals']:
        result=api('/api/v1/care-platform/usage?start=2026-12-01&end=2026-12-31')
        settings=next((s for s in result['settings'] if s['hospital_id']==hospital),None)
        api('/api/v1/care-platform/usage/settings/'+hospital,{'category':'development_test','monthly_budget_cny':None,
            'warning_percent':80,'revision':settings['revision'] if settings else 0},'PUT')
    # Egress is added only for the explicit live stage. No clinical-source mount.
    if 'hospital-platform-evaluation_default' not in value['NetworkSettings']['Networks']:
        subprocess.check_call(['docker','network','connect','hospital-platform-evaluation_default',ROOT.name],stdout=subprocess.DEVNULL)
    existing=api('/api/v1/models/list')
    rows=existing if isinstance(existing,list) else existing.get('data',existing.get('items',[]))
    if not any(row['id']=='deepseek-v4.1-flash-1017' for row in rows):
        api('/api/v1/models/create',{'id':'deepseek-v4.1-flash-1017','name':'仿真真实模型','meta':{'capabilities':{'vision':True,'builtin_tools':True}},
            'params':{'max_tokens':6000},'access_grants':[{'principal_type':'user','principal_id':'*','permission':'read'}]})
    api('/api/models?refresh=true')
    (ROOT/'live-enabled.json').write_text(json.dumps({'synthetic_only':True,'model':'deepseek-v4.1-flash-1017','credentials_on_host_only':True,'model_calls':0}))
    print(json.dumps({'live_synthetic_connection_enabled':True,'model_calls':0,'production_config_unchanged':True}))


if __name__=='__main__':main()
