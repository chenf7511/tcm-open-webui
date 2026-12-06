"""Create independent fictional UI accounts through the native platform API."""
import json,os,secrets,sqlite3
from pathlib import Path
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH','').startswith('care-iteration-qa-20261206')
    assert os.getenv('CARE_PHONE_AUTH_TEST_ONLY')=='1' and os.getenv('CARE_PHONE_AUTH_PROVIDER')=='mock'
    root=Path('/app/backend/data')
    output=root/'browser-collaboration-fixture.json'
    assert not output.exists(),'Inspect an existing fixture; do not replace it'
    old=json.loads(Path('/tmp/iteration-qa-accounts.json').read_text())
    admin={'email':'admin@iteration-qa.example.invalid','password':old['admin']}
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=45) as client:
        signed=client.post('/api/v1/auths/signin',json=admin).raise_for_status().json()
        headers={'Authorization':'Bearer '+signed['token']}
        overview=lambda:client.get('/api/v1/care-platform/overview',headers=headers).raise_for_status().json()
        hospital=client.post('/api/v1/care-platform/organizations',headers=headers,
            json={'revision':overview()['revision'],'name':'纯虚构网页协同 '+uuid4().hex[:8]}).raise_for_status().json()['id']
        accounts={'admin':admin};users={'admin':signed['id']}
        for role in ('doctor','nurse'):
            credentials={'email':'ui-'+role+'-'+uuid4().hex[:8]+'@iteration-qa.example.invalid','password':secrets.token_urlsafe(32)}
            created=client.post('/api/v1/care-platform/accounts',headers=headers,json={
                **credentials,'revision':overview()['revision'],'name':'合成网页'+role,'status':'approved',
                'hospital_ids':[hospital],'is_platform_admin':False}).raise_for_status().json()
            login=client.post('/api/v1/auths/signin',json=credentials).raise_for_status().json()
            accounts[role]=credentials;users[role]=login['id']
        # Only this new synthetic hospital's model configuration changes. This
        # mirrors the explicit configuration phase in clinical_flow.py, not a
        # shortcut for account grants, archive data, queue or adoption state.
        with sqlite3.connect(root/'webui.db') as db:
            assert not db.execute("select 1 from care_chat_request where status not in ('completed','failed','cancelled') limit 1").fetchone()
            db.execute('update care_hospital_workspace set model_id=? where id=?',('eval-context-model',hospital))
            db.commit()
        value={'synthetic_only':True,'phone_provider':'mock','hospital_id':hospital,'users':users,'accounts':accounts,
            'setup':'native_versioned_organization_and_account_api','model_config':'only_new_mock_hospital'}
        output.write_text(json.dumps(value));output.chmod(0o600)
        print(json.dumps({k:v for k,v in value.items() if k not in ('accounts','users')}))


if __name__=='__main__':main()
