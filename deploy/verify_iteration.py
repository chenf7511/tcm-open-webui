"""Body-free production canary; no SMS, clinical writes or paid model calls."""
import json,sqlite3,subprocess,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

ROOT=Path('/root/customer-care-preview')


def request(base,path,body=None,token=None,method=None):
    req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+token} if token else {})},method=method)
    try:
        with urlopen(req,timeout=30) as response:return response.status,json.load(response)
    except HTTPError as error:return error.code,None


if __name__=='__main__':
    release=json.loads((ROOT/'release.json').read_text());base='https://care.ican.vip';issuer='https://api.ican.vip'
    assert request(base,'/health')[0]==200 and request(base,'/health/db')[0]==200
    assert request(base,'/_app/version.json')[1]['version']==release['commit']
    assert request(base,'/api/v1/care-phone-auth/config')[1]['enabled']
    for host in (base,issuer):
        assert request(host,'/.well-known/oauth-authorization-server')[1]['issuer']==issuer
        assert request(host,'/.well-known/oauth-protected-resource/expert-review/mcp')[1]['resource']==issuer+'/expert-review/mcp'
        assert len(request(host,'/expert-review/mcp',{'jsonrpc':'2.0','id':1,'method':'tools/list'})[1]['result']['tools'])==6
        assert request(host,'/expert-review/mcp',{'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'list_pending_care_reviews','arguments':{}}})[0]==401
    assert request(issuer,'/health')[0]==200 and request('http://127.0.0.1:8000','/health')[0]==200
    private=json.loads((ROOT/'platform-admin.json').read_text())
    token=request('http://127.0.0.1:28184','/api/v1/auths/signin',{key:private[key] for key in ('email','password')})[1]['token']
    day=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    stats=request(base,'/api/v1/care-platform/usage?start='+day+'&end='+day,token=token)[1]
    assert stats['coverage_started_at'] and stats['basis']=='reference_estimate_not_invoice_or_hospital_tariff'
    environment=dict(row.split('=',1) for row in (ROOT/'env').read_text().splitlines() if '=' in row)
    assert environment['CARE_USAGE_ENABLED']=='true' and environment['CARE_USAGE_ENVIRONMENT']=='production'
    assert not environment.get('CARE_USAGE_TEST_BUDGET_CNY')
    with sqlite3.connect((ROOT/'data/webui.db').resolve().as_uri()+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        assert not db.execute("SELECT 1 FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone()
    result={'frontend_commit':release['commit'],'backend_commit':release['backend_commit'],'health_both_services':True,
        'original_expert_url_and_oauth_resource_verified':True,'anonymous_clinical_tools_denied':True,
        'usage_superadmin_read_and_production_configuration':True,'usage_coverage_started_at':stats['coverage_started_at'],
        'clinical_model_calls':0,'sms_sent':0,'clinical_writes':0}
    (ROOT/'iteration-verification.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
