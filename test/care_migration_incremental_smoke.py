"""Synthetic end-to-end incremental import, human edits, withdrawal and purge."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4
import httpx


def verify():
    assert os.getenv('APP_BUILD_HASH')=='care-platform-qa-20261204'
    from open_webui.config import UPLOAD_DIR
    from open_webui.utils import care_legacy as legacy
    from open_webui.utils.care_expert import canonical,sha
    spec=importlib.util.spec_from_file_location('migration_under_test','/tmp/import_legacy.py')
    importer=importlib.util.module_from_spec(spec);spec.loader.exec_module(importer)
    scope=json.loads(Path('/tmp/hospital_scopes.json').read_text())['hospitals']['boxing-lean-cixiao']
    accounts=json.loads(Path('/tmp/care-qa-accounts.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=90) as client,tempfile.TemporaryDirectory() as directory:
        users={};headers={};run=uuid4().hex
        for role in ('admin','doctor','nurse'):
            value=client.post('/api/v1/auths/signin',json={'email':role+'@workspace-qa.example.invalid',
                'password':accounts[role]}).raise_for_status().json()
            users[role]=value['id'];headers[role]={'Authorization':'Bearer '+value['token']}
        group=client.post('/api/v1/groups/create',headers=headers['admin'],json={'name':'合成增量迁移'+run[:8],
            'description':'Synthetic migration'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add',headers=headers['admin'],json={'user_ids':list(users.values())}).raise_for_status()
        client.post('/api/v1/hospital/workspaces',headers=headers['admin'],json={'group_id':group,'name':scope['name'],
            'owner_id':users['admin'],'model_id':'eval-tool-model'}).raise_for_status()
        for value in headers.values():value['X-Care-Hospital-ID']=group
        principal='SYNTH-IDENTITY-'+run;case_id='SYNTH-ARCHIVE-'+run;attachment_id='SYNTH-FILE-'+run
        resident_id=importer.stable('api.ican.vip:resident:'+case_id)
        root=Path(directory);(root/'blobs').mkdir()
        raw_image=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j3ioAAAAASUVORK5CYII=')
        original={'id':attachment_id,'filename':'synthetic.png','content_type':'image/png'}
        attachment={'source_case_id':case_id,'source_attachment_id':attachment_id,'available':True,
            'sha256':sha(raw_image),'bytes':len(raw_image),'blob':sha(raw_image),'original':original}
        (root/'blobs'/attachment['blob']).write_bytes(raw_image)
        original_path=Path(UPLOAD_DIR)/importer.blob_name('api.ican.vip',case_id,attachment)
        original_path.write_bytes(raw_image)
        case={'id':case_id,'revision':1,'owner_user_id':principal,'doctor_user_id':principal,
            'created_at':'2026-12-04T00:00:00+00:00','updated_at':'2026-12-04T00:00:00+00:00',
            'profile_data':{'patient_identity':{'name':'合成增量客户'+run[:8]},'digital_twin':{'workflow':{
                'chief_complaints':[{'symptom':'原始主诉'}],'observations':{
                    'chief_complaint':{'value':'原始主诉','missing_state':'present'},
                    'profile.sex':{'value':'male','missing_state':'present'},
                    'profile.birth_date':{'value':'1980-06-08','missing_state':'present'},
                    'examination.vital_signs.blood_pressure':{'value':'120/80','missing_state':'present'}}}}},
            'events':[{'id':'event-'+run,'attachments':[original]}]}
        def apply(revision,available=True,dry=False,wrong_scope=False):
            case['revision']=revision;case['updated_at']=f'2026-12-04T00:00:0{revision}+00:00'
            raw=canonical(case);case_path=root/('case-'+sha(raw)+'.json');case_path.write_text(raw)
            packet={'schema':'qiyuan-legacy-export-v2','namespace':'api.ican.vip','hospital_key':'boxing-lean-cixiao',
                'hospital_scope':scope,'hospital_scope_digest':sha(canonical(scope)),'organizations':scope['aliases'],
                'quarantine':[],'accounts':[{'principal_id':principal,'aliases':[principal],'source_role':'doctor',
                    'source_status':'active','professional_approved':True,'display_name':'合成迁移账号','organization':scope['name']}],
                'cases':[{'id':case_id,'file':case_path.name,'sha256':sha(raw)}],'attachments':[attachment] if available else []}
            if wrong_scope:packet['organizations']=[*scope['aliases'],'另一家医院']
            raw_packet=canonical(packet);snapshot=root/'snapshot.json';snapshot.write_text(raw_packet)
            args=SimpleNamespace(snapshot=str(snapshot),snapshot_sha256=sha(raw_packet),hospital_id=group,
                scope_file='/tmp/hospital_scopes.json',qa=True,apply=not dry)
            with redirect_stdout(io.StringIO()) as output:asyncio.run(importer.run(args))
            return json.loads(output.getvalue().strip().splitlines()[-1])
        try:
            apply(1,wrong_scope=True);raise AssertionError('Mixed hospital scope accepted')
        except ValueError as error:assert str(error)=='source_hospital_scope_not_explicitly_mapped'
        dry=apply(1,dry=True);assert dry['before']==dry['after']
        apply(1);assert apply(1)['counts']['archives_unchanged']==1
        references=client.get('/api/v1/hospital/workspaces/'+group+'/case-search',headers=headers['nurse'],
            params={'q':'原始主诉'}).raise_for_status().json()
        assert any(item['resident_id']==resident_id and item['source_type']=='other_client_legacy_report_not_current_fact' for item in references)
        path='/api/v1/hospital/care/'+resident_id
        def send(image=False):
            mid=str(uuid4());reply=str(uuid4())
            payload={'model':'eval-tool-model','chat_id':importer.stable('api.ican.vip:chat:'+case_id),
                'session_id':'migration-synthetic','stream':True,'id':reply,
                'features':{'native_tools':False,'memory':False},'messages':[{'role':'user','content':'合成资料核对'}],
                'user_message':{'id':mid,'role':'user','content':'合成资料核对','files':[{
                    'id':importer.file_id('api.ican.vip',case_id,attachment_id),'type':'image','content_type':'image/png',
                    'url':'data:image/png;base64,'+base64.b64encode(raw_image).decode()}] if image else []}}
            client.post('/api/chat/completions',headers=headers['doctor'],json=payload).raise_for_status()
            for _ in range(100):
                jobs=client.get(path+'/requests',headers=headers['doctor']).raise_for_status().json()['items']
                job=next((row for row in jobs if row['id']==mid),None)
                if job and job['status'] in ('completed','failed'):break
                time.sleep(.3)
            assert job['status']=='completed',job
        send(True)
        state=client.get(path,headers=headers['doctor']).raise_for_status().json()
        client.put(path+'/intake',headers=headers['doctor'],json={'revision':state['revision'],'answers':{
            'profile.sex':{'value':'female'},'examination.vital_signs.blood_pressure':{'value':''}}}).raise_for_status()
        state=client.get(path,headers=headers['doctor']).raise_for_status().json()
        case['profile_data']['digital_twin']['workflow']['chief_complaints'][0]['symptom']='源端更正主诉'
        case['profile_data']['digital_twin']['workflow']['observations']['profile.birth_date']['value']='1981-06-08'
        case['events']=[]
        merge=legacy.merge_imported_intake;future=None
        with ThreadPoolExecutor(1) as pool:
            def interleave(*args,**kwargs):
                nonlocal future
                future=pool.submit(client.put,path+'/intake',headers=headers['nurse'],json={
                    'revision':state['revision'],'answers':{'profile.sex':{'value':'male'}}})
                time.sleep(.3);assert not future.done(),'Concurrent save bypassed import transaction'
                return merge(*args,**kwargs)
            legacy.merge_imported_intake=interleave
            try:apply(2,available=False)
            finally:legacy.merge_imported_intake=merge
            assert future.result().status_code==409
        state=client.get(path,headers=headers['doctor']).raise_for_status().json()
        assert state['intake']['profile.sex']['value']=='female'
        assert 'examination.vital_signs.blood_pressure' not in state['intake']
        assert state['intake']['profile.birth_date']['value']=='1981-06-08'
        assert state['intake']['chief_complaint.1']['value']=='源端更正主诉'
        send(False)
        from open_webui.utils.care_trace import read_events,read_blob
        providers=[item for item in read_events(resident_id,1000) if item.get('stage')=='provider' and item.get('request')]
        latest=max(providers,key=lambda item:item['created_at'])
        request=json.loads(read_blob(latest['request']['sha256']))
        assert not any(block.get('type')=='image_url' for message in request['messages']
            for block in message.get('content',[]) if isinstance(block,dict))
        row=client.get('/api/v1/hospital/residents/'+resident_id,headers=headers['doctor']).raise_for_status().json()
        row=client.request('DELETE','/api/v1/hospital/residents/'+resident_id,headers=headers['doctor'],json={
            'revision':row['revision'],'number':row['number'],'reason':'回收合成增量验证'}).raise_for_status().json()['resident']
        client.request('DELETE','/api/v1/hospital/residents/'+resident_id+'/purge',headers=headers['doctor'],json={
            'revision':row['revision'],'number':row['number'],'confirmed':True,'request_id':str(uuid4())}).raise_for_status()
        assert client.get('/api/v1/files/'+importer.file_id('api.ican.vip',case_id,attachment_id)+'/content',headers=headers['doctor']).status_code==404
        for _ in range(20):
            if not original_path.exists():break
            time.sleep(.5)
        assert not original_path.exists(),'Withdrawn original survived archive purge'
        assert apply(3,available=False)['counts']['purged_sources_skipped']==1
        print('PASS: hospital scope, dry run, idempotency, real chief-complaint mapping, two-connection conflict, manual edits and clears, source withdrawal, historical image replay, purge and tombstone')


if __name__=='__main__':verify()
