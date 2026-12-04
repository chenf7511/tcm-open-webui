"""One-time host bootstrap of a dedicated platform admin; default is preflight.

Credentials stay in a private host file and are never printed. Does not change
the trial doctor's role or touch the original TCM application.
"""
import argparse,fcntl,json,secrets,sqlite3,subprocess,time
from pathlib import Path
from uuid import uuid4
from urllib.request import Request,urlopen

ROOT=Path('/root/customer-care-preview')
EMAIL='admin@care.ican.vip'


def http(path,body,token=None):
    req=Request('http://127.0.0.1:28184'+path,data=json.dumps(body).encode(),
        headers={'Content-Type':'application/json',**({'Authorization':'Bearer '+token} if token else {})})
    with urlopen(req,timeout=60) as response:return json.load(response)


def configure(apply):
    source_pid=subprocess.check_output(['systemctl','show','tcm-agent.service','-p','MainPID'],text=True)
    assert source_pid.strip()!='MainPID=0'
    with sqlite3.connect(ROOT/'data/webui.db') as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='care_platform_access'").fetchone()
        before=db.execute('SELECT count(*) FROM hospital_resident').fetchone()[0]
        assert db.execute('SELECT count(*) FROM hospital_resident r LEFT JOIN care_hospital_workspace w ON w.id=r.group_id WHERE w.id IS NULL').fetchone()[0]==0
    if not apply:
        print(json.dumps({'mode':'preflight','archives':before,'unassigned':0,'target_writes':0}));return
    credentials_path=ROOT/'platform-admin.json'
    if credentials_path.exists():
        credentials=json.loads(credentials_path.read_text());assert credentials['email']==EMAIL
    else:
        with sqlite3.connect(ROOT/'data/webui.db') as db:
            assert not db.execute('SELECT id FROM user WHERE email=?',(EMAIL,)).fetchone(),'Resolve pre-existing account explicitly'
        credentials={'email':EMAIL,'password':'Qy!'+secrets.token_urlsafe(24)}
        credentials_path.write_text(json.dumps(credentials));credentials_path.chmod(0o600)
    passwords=json.loads(Path('/root/hospital-workspace-qa-20261201/accounts.json').read_text())
    technical=http('/api/v1/auths/signin',{'email':'admin@workspace-qa.example.invalid','password':passwords['admin']})
    with sqlite3.connect(ROOT/'data/webui.db') as db:existing=db.execute('SELECT id FROM user WHERE email=?',(EMAIL,)).fetchone()
    if not existing:
        created=http('/api/v1/auths/add',{'email':EMAIL,'password':credentials['password'],'name':'平台超级管理员','role':'admin'},technical['token'])
        identifier=created['id']
    else:
        identifier=http('/api/v1/auths/signin',{'email':EMAIL,'password':credentials['password']})['id']
        assert identifier==existing[0]
    with sqlite3.connect(ROOT/'data/webui.db') as db:
        db.execute('BEGIN IMMEDIATE')
        assert db.execute('SELECT role FROM user WHERE id=?',(identifier,)).fetchone()[0]=='admin'
        revision=db.execute("SELECT revision FROM care_platform_state WHERE id='global'").fetchone()[0]
        if not db.execute('SELECT user_id FROM care_platform_access WHERE user_id=?',(identifier,)).fetchone():
            db.execute('INSERT INTO care_platform_access(user_id,is_admin,disabled) VALUES (?,1,0)',(identifier,))
            revision+=1
            db.execute('INSERT INTO care_platform_event(id,actor_id,action,target_id,revision,details,created_at) VALUES (?,?,?,?,?,?,?)',
                (str(uuid4()),technical['id'],'platform.bootstrap',identifier,revision,json.dumps({'email':EMAIL,'explicit_global_admin':True}),int(time.time())))
        else:
            assert db.execute('SELECT is_admin,disabled FROM care_platform_access WHERE user_id=?',(identifier,)).fetchone()==(1,0)
        trial='917e1923-0384-47d1-a1a1-d782920fe193'
        row=db.execute('SELECT name FROM care_hospital_workspace WHERE id=?',(trial,)).fetchone()
        if row and row[0]=='合成住养中心':
            db.execute('UPDATE care_hospital_workspace SET name=? WHERE id=?',('岐元测试机构',trial))
            db.execute('UPDATE "group" SET name=?,updated_at=? WHERE id=?',('岐元测试机构',int(time.time()),trial))
            revision+=1
            db.execute('INSERT INTO care_platform_event(id,actor_id,action,target_id,revision,details,created_at) VALUES (?,?,?,?,?,?,?)',
                (str(uuid4()),identifier,'organization.rename',trial,revision,json.dumps({'before':'合成住养中心','after':'岐元测试机构'}),int(time.time())))
        db.execute("UPDATE care_platform_state SET revision=? WHERE id='global'",(revision,))
        assert db.execute('SELECT count(*) FROM hospital_resident').fetchone()[0]==before
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    credentials['id']=identifier;credentials_path.write_text(json.dumps(credentials));credentials_path.chmod(0o600)
    assert source_pid==subprocess.check_output(['systemctl','show','tcm-agent.service','-p','MainPID'],text=True)
    print(json.dumps({'mode':'applied','dedicated_platform_admin':True,'archives_preserved':before,'trial_doctor_role_unchanged':True,'sms_sent':False}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    with open('/run/lock/customer-care-preview-release.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX);configure(args.apply)
