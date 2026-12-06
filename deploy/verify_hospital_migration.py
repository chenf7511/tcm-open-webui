"""Read-only production verification. No SMS, model calls or clinical-body output."""
import json
from pathlib import Path
import sqlite3
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen

ROOT=Path('/root/customer-care-preview')
BASE='https://care.ican.vip'


def request(path,body=None,token=None,base=BASE):
    req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+token} if token else {})})
    try:
        with urlopen(req,timeout=30) as response:return response.status,json.load(response)
    except HTTPError as error:return error.code,None


if __name__=='__main__':
    release=json.loads((ROOT/'release.json').read_text())
    migration=json.loads((ROOT/'migration/latest.json').read_text())
    hospital=migration['hospital_id'];applied=migration['results'][1]
    for _ in range(90):
        try:
            if request('/health')[0]==200:break
        except Exception:pass
        time.sleep(2)
    else:raise RuntimeError('Care did not become healthy')
    assert request('/health/db')[0]==200
    assert request('/_app/version.json')[1]['version']==release['commit']
    assert request('/api/v1/care-legacy-auth/config')[1]['enabled']
    assert request('/.well-known/oauth-protected-resource/expert-review/mcp')[1]['resource']=='https://api.ican.vip/expert-review/mcp'
    assert request('/.well-known/oauth-authorization-server')[1]['issuer']=='https://api.ican.vip'
    assert request('/health',base='http://127.0.0.1:8000')[0]==200
    assert request('/health',base='https://api.ican.vip')[0]==200
    assert subprocess.check_output(['systemctl','show','tcm-agent.service','-p','MainPID'],text=True).strip()=='MainPID=767311'
    with sqlite3.connect('file:'+str(ROOT/'data/webui.db')+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        users_total=db.execute('SELECT count(*) FROM user').fetchone()[0]
        archives_total=db.execute('SELECT count(*) FROM hospital_resident').fetchone()[0]
        assert users_total>=applied['after']['users']
        assert archives_total>=applied['after']['archives']
        assert db.execute('SELECT count(*) FROM care_legacy_archive WHERE hospital_id=?',(hospital,)).fetchone()[0]==applied['counts']['archives_new']
        # Hospital migration coverage is scoped to hospital members; an explicitly
        # linked platform administrator need not gain persistent hospital membership.
        assert db.execute('SELECT count(*) FROM care_legacy_identity i JOIN group_member m ON m.user_id=i.user_id AND m.group_id=?',(hospital,)).fetchone()[0]==14
        assert db.execute('SELECT count(DISTINCT i.user_id) FROM care_legacy_identity i JOIN group_member m ON m.user_id=i.user_id AND m.group_id=?',(hospital,)).fetchone()[0]==11
        assert db.execute("SELECT count(*) FROM care_legacy_identity i LEFT JOIN group_member m ON m.user_id=i.user_id AND m.group_id=? LEFT JOIN care_platform_access p ON p.user_id=i.user_id LEFT JOIN user u ON u.id=i.user_id WHERE m.id IS NULL AND NOT (COALESCE(p.is_admin,0)=1 AND COALESCE(p.disabled,1)=0 AND COALESCE(u.role,'')='admin')",(hospital,)).fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM care_expert_target WHERE hospital_id=? AND active=1',(hospital,)).fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM access_grant WHERE resource_type='model' AND resource_id='deepseek-v4.1-flash-1017' AND principal_type='group' AND principal_id=? AND permission='read'",(hospital,)).fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled')").fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM care_expert_request').fetchone()[0]==0
        resident=db.execute('SELECT resident_id FROM care_legacy_archive WHERE hospital_id=? LIMIT 1',(hospital,)).fetchone()[0]
        originals=db.execute('SELECT f.path FROM file f JOIN care_file_origin o ON o.file_id=f.id WHERE o.hospital_id=?',(hospital,)).fetchall()
        assert len(originals)==applied['counts']['originals']
        for (filename,) in originals:
            path=Path(filename)
            path=ROOT/'data'/path.relative_to('/app/backend/data')
            assert path.is_file()
    accounts=json.loads(Path('/root/hospital-workspace-qa-20261201/accounts.json').read_text())
    def login(role):
        return request('/api/v1/auths/signin',{'email':role+'@workspace-qa.example.invalid','password':accounts[role]},base='http://127.0.0.1:28184')[1]['token']
    credentials_path=ROOT/'platform-admin.json'
    if credentials_path.exists():
        credentials=json.loads(credentials_path.read_text())
        admin=request('/api/v1/auths/signin',{'email':credentials['email'],'password':credentials['password']},base='http://127.0.0.1:28184')[1]['token']
        assert request('/api/v1/care-platform/me',token=admin)[1]['is_platform_admin']
        assert request('/api/tasks',token=admin)[0]==200
        assert request('/api/v1/care-platform/overview',token=login('admin'))[0]==403
    else:admin=login('admin')
    doctor=login('doctor')
    admin_hospitals=request('/api/v1/hospital/workspaces',token=admin)[1]
    assert hospital in {row['id'] for row in admin_hospitals}
    assert hospital not in {row['id'] for row in request('/api/v1/hospital/workspaces',token=doctor)[1]}
    assert request('/api/v1/hospital/residents',token=admin)[0]==(409 if len(admin_hospitals)>1 else 200)
    assert request('/api/v1/hospital/workspaces/'+hospital+'/knowledge',token=doctor)[0]==404
    assert request('/api/v1/hospital/care/'+resident+'/legacy',token=doctor)[0]==404
    result={'care_commit':release['backend_commit'],'frontend_commit':release['commit'],
        'migrated_accounts':applied['counts']['accounts_new'],'migrated_archives':applied['counts']['archives_new'],
        'verified_originals':len(originals),'users_total':users_total,'archives_total':archives_total,
        'source_pid_unchanged':True,'source_health':True,'cross_hospital_rejection':True,
        'oauth_discovery':True,'legacy_phone_enabled':True,'sms_sent':False,'model_requests':0,
        'verified_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
    path=ROOT/'migration/verification.json';path.write_text(json.dumps(result,indent=2));path.chmod(0o600)
    print(json.dumps(result))
