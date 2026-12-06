"""Import exact allowed public OAuth registrations; never old bearer grants."""
import argparse,hashlib,json,os,sqlite3
from contextlib import closing
from pathlib import Path

ROOT=Path('/root/customer-care-preview')
ALLOWED={'https://chatgpt.com/connector_platform_oauth_redirect'}
FIELDS={'client_id','client_name','redirect_uris','token_endpoint_auth_method','grant_types','response_types'}


def transfer(database,source):
    records=json.loads(source.read_text())
    if isinstance(records,dict):records=records.get('clients',records.get('records'))
    assert isinstance(records,list) and len(records)<=20
    checked=[]
    for value in records:
        assert isinstance(value,dict) and set(value)<=FIELDS,'Unexpected source fields; no credentials may be imported'
        assert isinstance(value.get('client_id'),str) and 1<=len(value['client_id'])<=2000
        assert value.get('token_endpoint_auth_method','none')=='none'
        assert value.get('redirect_uris') and set(value['redirect_uris'])<=ALLOWED,'Exact callback allowlist required'
        assert set(value.get('grant_types',['authorization_code','refresh_token']))<={'authorization_code','refresh_token'}
        assert value.get('response_types',['code'])==['code']
        checked.append(value)
    imported=existing=0
    with closing(sqlite3.connect(database)) as db:
        db.execute('BEGIN IMMEDIATE')
        for value in checked:
            identifier='client:'+value['client_id']
            row=db.execute('SELECT kind,document FROM care_expert_oauth WHERE id=?',(identifier,)).fetchone()
            if row:
                assert row[0]=='client' and json.loads(row[1])==value,'Existing client differs; do not overwrite'
                existing+=1
            else:
                db.execute('INSERT INTO care_expert_oauth(id,kind,document) VALUES(?,?,?)',(identifier,'client',json.dumps(value)))
                imported+=1
        db.commit()
    return {'public_clients_imported':imported,'identical_existing_clients':existing,'bearer_grants_imported':0,
        'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'requires_explicit_new_consent':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true',required=True);parser.parse_args()
    os.umask(0o077)
    report=transfer(ROOT/'data/webui.db',ROOT/'migration/legacy-expert-public-clients.json')
    (ROOT/'migration/expert-public-client-import.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
