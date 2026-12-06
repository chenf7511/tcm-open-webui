"""Actual provider-payload check for scoped activation and policy rollback. QA only."""
import argparse
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH') == 'care-context-qa-20261205'
    parser = argparse.ArgumentParser(); parser.add_argument('--expected', choices=['on','off'], required=True)
    args = parser.parse_args()
    root = Path('/app/backend/data')
    fixtures = [json.loads((root/'context-acceptance/browser-fixture.json').read_text()),
                json.loads((root/'context-smoke-result.json').read_text())]
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    checks = []
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=90) as client:
        headers = {}
        for role in ('admin','doctor'):
            auth = client.post('/api/v1/auths/signin',json={'email':role+'@workspace-qa.example.invalid',
                'password':accounts[role]}).raise_for_status().json()
            headers[role] = {'Authorization':'Bearer '+auth['token']}
        for index,fixture in enumerate(fixtures):
            assert fixture['synthetic_only']
            active = args.expected == 'on' and index == 0
            for header in headers.values():header['X-Care-Hospital-ID'] = fixture['hospital_id']
            care = '/api/v1/hospital/care/'+fixture['resident_id']
            resident = client.get('/api/v1/hospital/residents/'+fixture['resident_id'],headers=headers['doctor']).raise_for_status().json()
            chat_id = resident['chat_id']
            history = client.get('/api/v1/chats/'+chat_id,headers=headers['doctor']).raise_for_status().json()['chat']['history']
            identifier,reply = str(uuid4()),str(uuid4()); text='SYNTH_POLICY_PROBE_'+args.expected
            response = client.post('/api/chat/completions',headers=headers['doctor'],json={
                'model':'eval-context-model','stream':True,'chat_id':chat_id,'id':reply,'session_id':'synthetic-policy-probe',
                'parent_id':history['currentId'],'messages':[{'role':'user','content':text}],
                'features':{'native_tools':False,'memory':False},'params':{'max_tokens':1200},
                'user_message':{'id':identifier,'role':'user','content':text,'files':[],
                    'timestamp':int(time.time()),'parentId':history['currentId']}}).raise_for_status()
            for _ in range(200):
                queue = client.get(care+'/requests',headers=headers['doctor']).raise_for_status().json()
                row = next(item for item in queue['items'] if item['id']==identifier)
                if row['status'] in ('completed','failed'):break
                time.sleep(.25)
            assert row['status']=='completed',row
            records = client.get(care+'/diagnostics',headers=headers['admin']).raise_for_status().json()['records']
            provider = next(row for row in records if row['stage']=='provider' and row.get('task')=='conversation' and row.get('message_id')==reply)
            actual = client.get(care+'/diagnostics/'+provider['id']+'/request',headers=headers['admin']).raise_for_status().json()
            text = json.dumps(actual,ensure_ascii=False)
            # Read the exact version labels from the shipped JSON, not a UI label.
            spec = json.loads((Path('/app/backend/open_webui/utils')/('customer_care_system.json' if active else 'customer_care_system_baseline.json')).read_text())
            assert spec['version'] in text
            assert bool(provider.get('unified_context_budget')) == active
            if not active:
                assert 'derived_source_notes' not in text and 'care-source-reading-v1' not in text
            checks.append({'institution_case': 'allowlisted' if index==0 else 'excluded',
                'enabled':active,'prompt_version':spec['version'],'actual_provider_payload_verified':True})
    result={'synthetic_only':True,'mode':args.expected,'checks':checks}
    (root/'context-acceptance'/('policy-probe-'+args.expected+'.json')).write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=='__main__':main()
