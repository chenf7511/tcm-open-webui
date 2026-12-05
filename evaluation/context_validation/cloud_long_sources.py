"""Application-level long-source paging/cache/version test; synthetic QA only."""
import asyncio
import gzip
import json
import os
import sys
from pathlib import Path
import time
from uuid import uuid4
import httpx


def main():
    assert os.getenv('APP_BUILD_HASH') == 'care-context-qa-20261205'
    sys.path[:0] = ['/app/backend', '/tmp']
    from open_webui.internal.db import get_async_db
    from open_webui.models.care_legacy import CareLegacyArchive
    from open_webui.models.hospital import Resident
    from open_webui.models.chats import Chats
    from open_webui.models.chat_messages import ChatMessages
    from open_webui.utils.care_context import digest, canonical
    from context_synthetic_cases import source_rows
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    root = Path('/app/backend/data/context-acceptance'); root.mkdir(mode=0o700, exist_ok=True)
    results = {'synthetic_only': True, 'checks': {}}
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=90) as client:
        headers, users = {}, {}
        for role in ('admin', 'doctor', 'nurse', 'expert'):
            value = client.post('/api/v1/auths/signin', json={'email': role+'@workspace-qa.example.invalid',
                'password': accounts[role]}).raise_for_status().json()
            users[role] = value['id']; headers[role] = {'Authorization': 'Bearer '+value['token']}
        group = client.post('/api/v1/groups/create', headers=headers['admin'], json={
            'name': 'Synthetic acceptance '+uuid4().hex[:6], 'description': 'Synthetic-only acceptance'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add', headers=headers['admin'],
            json={'user_ids': list(users.values())}).raise_for_status()
        client.post('/api/v1/hospital/workspaces', headers=headers['admin'], json={'group_id': group,
            'name': '合成验收机构', 'owner_id': users['admin'], 'model_id': 'eval-context-model',
            'maintainer_ids': [users['expert']]}).raise_for_status()
        for h in headers.values(): h['X-Care-Hospital-ID'] = group
        resident = client.post('/api/v1/hospital/residents', headers=headers['doctor'],
            json={'name': '合成跨端与长资料验收', 'number': 'ACCEPT-'+uuid4().hex[:8]}).raise_for_status().json()['resident']
        care = '/api/v1/hospital/care/'+resident['id']
        archive = str(uuid4())
        sections = source_rows(job_size=10000)[0]['sections']
        # One continuous original, including first/last-page markers.
        sections['current']['clinical_state']['long_source'] = 'SYNTH_LONG_BEGIN '+('无新增临床事实。'*20000)+' SYNTH_LONG_END'
        async def seed():
            async with get_async_db() as db:
                db.add(CareLegacyArchive(id=archive, namespace='synthetic-long-source', source_case_id=archive,
                    hospital_id=group,resident_id=resident['id'],source_revision=1, source_digest=digest(sections),
                    sections=sections, imported_at=int(time.time()),source_updated_at='2026-11-16T13:00:00Z'))
                await db.commit()
        asyncio.run(seed())
        client.post(care+'/start', headers=headers['doctor'],json={}).raise_for_status()
        def send(text):
            history=client.get('/api/v1/chats/'+resident['chat_id'],headers=headers['doctor']).raise_for_status().json()['chat']['history']
            identifier, reply = str(uuid4()), str(uuid4())
            payload={'model':'eval-context-model','stream':True,'chat_id':resident['chat_id'],'session_id':'acceptance-test',
                'parent_id':history['currentId'],'id':reply,'params':{'max_tokens':1200},
                'messages':[{'role':'user','content':text}],
                'features':{'native_tools':False,'memory':False},
                'user_message':{'id':identifier,'role':'user','content':text,'parentId':history['currentId'],
                                'timestamp':int(time.time()),'files':[]}}
            response=client.post('/api/chat/completions',headers=headers['doctor'],json=payload)
            assert response.status_code==202, response.text
            for _ in range(180):
                queue=client.get(care+'/requests',headers=headers['nurse']).raise_for_status().json()
                if not queue['active']:
                    assert queue['items'][0]['status']=='completed',queue
                    break
                time.sleep(.5)
            else: raise TimeoutError('Long source queue')
            return reply
        def evidence(reply):
            events=[]
            for file in Path('/app/backend/data/care_diagnostics/events').glob('*.json'):
                value=json.loads(file.read_text())
                if value.get('resident_id')==resident['id'] and value.get('message_id')==reply:
                    events.append(value)
            return events
        first=send('SYNTH_LONG_READING_ONE')
        events=evidence(first)
        processing=[e for e in events if e['stage']=='context.sources_processed']
        assert processing,events
        def body(event):
            pointer=(event.get('artifacts') or {}).get('source_reading')
            return pointer
        # Private event records contain blob pointers; actual provider records
        # additionally prove the selected originals/notes reached the wire.
        provider=[e for e in events if e['stage']=='provider']
        assert any(e.get('selected_source_transport_coverage') and all(c['all_selected_sources_present'] for c in e['selected_source_transport_coverage']) for e in provider),provider
        notes=list((Path('/app/backend/data/care_source_notes')/resident['id']).glob('*.json'))
        assert notes
        cached=json.loads(notes[0].read_text())
        assert cached['notes'][0]['offset']==0
        original=canonical(sections['current']['clinical_state']['long_source'])
        assert cached['notes'][-1]['end']==len(original)
        assert 'SYNTH_LONG_BEGIN' in cached['notes'][0]['text'] and 'SYNTH_LONG_END' in cached['notes'][-1]['text']
        results['checks']['automatic_first_to_last_page_and_actual_provider_transport']='passed'
        ledger=Path('/tmp/does-not-exist')
        second=send('SYNTH_LONG_READING_TWO')
        assert len(list((Path('/app/backend/data/care_source_notes')/resident['id']).glob('*.json')))==len(notes)
        # Scope was unchanged; cached note timestamps and body are unchanged.
        assert json.loads(notes[0].read_text())==cached
        results['checks']['unchanged_source_reuses_complete_version_bound_cache']='passed'
        results.update(resident_id=resident['id'],hospital_id=group,archive_id=archive,
                       chat_id=resident['chat_id'],pages=len(cached['notes']))
        (root/'browser-fixture.json').write_text(json.dumps({**results,'users':users}))
        (root/'long-source-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
        print(json.dumps(results,ensure_ascii=False))


if __name__=='__main__': main()
