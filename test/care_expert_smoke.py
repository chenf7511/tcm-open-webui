"""Real HTTP/OAuth/MCP exact-text round trip, isolated synthetic environment only."""
import base64
import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit, parse_qs
from uuid import uuid4
import httpx


def verify():
    build = os.getenv('APP_BUILD_HASH')
    assert build in ('care-platform-qa-20261204', 'care-context-qa-20261205')
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json' if build == 'care-context-qa-20261205' else '/tmp/care-qa-accounts.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=60, follow_redirects=False) as client:
        headers, users = {}, {}
        for role in ('admin', 'doctor', 'expert', 'outsider'):
            result = client.post('/api/v1/auths/signin', json={'email': role+'@workspace-qa.example.invalid',
                'password': accounts[role]}).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer '+result['token']}
            users[role] = result['id']
        group = client.post('/api/v1/groups/create', headers=headers['admin'], json={
            'name': '专家复核合成'+uuid4().hex[:8], 'description': 'Synthetic expert verification'}).raise_for_status().json()['id']
        client.post('/api/v1/groups/id/'+group+'/users/add', headers=headers['admin'], json={
            'user_ids': [users[role] for role in ('admin','doctor','expert')]}).raise_for_status()
        client.post('/api/v1/hospital/workspaces', headers=headers['admin'], json={
            'group_id': group, 'name': '专家复核合成', 'owner_id': users['admin'], 'model_id': 'eval-tool-model'}).raise_for_status()
        for value in headers.values():
            value['X-Care-Hospital-ID'] = group
        target = client.post('/api/v1/hospital/workspaces/'+group+'/experts', headers=headers['admin'],
            json={'user_id': users['expert'], 'name': '合成专家', 'aliases': ['合成复核']}).raise_for_status().json()
        run = uuid4().hex[:8]
        resident = client.post('/api/v1/hospital/residents', headers=headers['doctor'], json={
            'name': '专家合成客户'+run, 'number': 'EXPERT-'+run}).raise_for_status().json()['resident']
        care = '/api/v1/hospital/care/'+resident['id']
        client.post(care+'/start', headers=headers['doctor'], json={}).raise_for_status()
        if build == 'care-context-qa-20261205':
            async def seed_checkpoint():
                from open_webui.models.chats import Chats
                chat = await Chats.get_chat_by_id(resident['chat_id'])
                await Chats.upsert_message_to_chat_by_id_and_message_id(resident['chat_id'], str(uuid4()), {
                    'role': 'user', 'content': 'ORIGINAL_EXPERT_SOURCE 完整原话', 'user_id': users['doctor'],
                    'parentId': chat.current_message_id, 'timestamp': int(time.time()),
                    'contextSummary': 'DERIVED_CHECKPOINT_SHOULD_NOT_TRANSMIT',
                    'contextSummaryProvenance': {'status': 'derived_not_clinically_confirmed'},
                })
            asyncio.run(seed_checkpoint())
        path = care+'/expert-reviews'
        command = {'target_id': target['id'], 'question': '请复核合成记录 '+run,
            'include_assistant_messages': True, 'command_id': str(uuid4())}
        review = client.post(path, headers=headers['doctor'], json=command).raise_for_status().json()
        assert client.post(path, headers=headers['doctor'], json=command).raise_for_status().json()['id'] == review['id']
        assert client.get(path, headers=headers['outsider']).status_code == 404

        registration = client.post('/expert-review/oauth/register', json={
            'redirect_uris': ['https://chatgpt.com/connector_platform_oauth_redirect'],
            'token_endpoint_auth_method': 'none'}).raise_for_status().json()
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        parameters = {'response_type': 'code', 'client_id': registration['client_id'],
            'redirect_uri': registration['redirect_uris'][0], 'code_challenge_method': 'S256', 'code_challenge': challenge,
            'resource': 'https://care.ican.vip/expert-review/mcp', 'scope': 'expert:read expert:write expert:push offline_access',
            'state': 'synthetic-'+run}
        assert client.get('/expert-review/oauth/authorize', params=parameters).status_code == 307
        assert client.post('/expert-review/oauth/consent', headers={**headers['doctor'], 'Origin':'https://care.ican.vip'},
            json={'parameters': parameters, 'approved': True}).status_code == 403
        redirect = client.post('/expert-review/oauth/consent', headers={**headers['expert'], 'Origin':'https://care.ican.vip'},
            json={'parameters': parameters, 'approved': True}).raise_for_status().json()['redirect']
        parsed = parse_qs(urlsplit(redirect).query)
        assert parsed['state'][0] == parameters['state'] and parsed['iss'][0] == 'https://care.ican.vip'
        grant = {'grant_type': 'authorization_code', 'code': parsed['code'][0], 'client_id': parameters['client_id'],
            'redirect_uri': parameters['redirect_uri'], 'resource': parameters['resource'], 'code_verifier': verifier}
        assert client.post('/expert-review/oauth/token', data={**grant, 'code_verifier':'wrong'}).status_code == 400
        credential = client.post('/expert-review/oauth/token', data=grant).raise_for_status().json()
        assert client.post('/expert-review/oauth/token', data=grant).status_code == 400
        mcp_headers = {'Authorization':'Bearer '+credential['access_token'],
            'Accept':'application/json, text/event-stream', 'MCP-Protocol-Version':'2025-11-25'}
        assert client.post('/expert-review/mcp', json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code == 200
        clinical_call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'list_pending_care_reviews','arguments':{}}}
        assert client.post('/expert-review/mcp',json=clinical_call).status_code==401
        assert client.post('/expert-review/mcp', headers=headers['expert'],json=clinical_call).status_code==401
        def rpc(method, params=None):
            return client.post('/expert-review/mcp', headers=mcp_headers, json={
                'jsonrpc':'2.0','id':str(uuid4()),'method':method,'params':params or {}}).raise_for_status().json()['result']
        def call(name, arguments):
            result = rpc('tools/call', {'name':name, 'arguments':arguments})
            assert not result.get('isError'), result
            return json.loads(result['content'][0]['text'])
        assert rpc('initialize', {'protocolVersion':'2025-11-25', 'capabilities':{}, 'clientInfo':{'name':'synthetic','version':'1'}})['protocolVersion'] == '2025-11-25'
        assert len(rpc('tools/list')['tools']) == 6
        async def sdk_roundtrip():
            from mcp import Client
            from mcp.client.streamable_http import streamable_http_client
            from open_webui.utils.mcp.client import create_httpx_client
            async with create_httpx_client(headers=mcp_headers) as http_client:
                transport=streamable_http_client('http://127.0.0.1:8080/expert-review/mcp',http_client=http_client)
                async with Client(transport,read_timeout_seconds=20) as session:
                    assert 'Clinical records' in session.instructions
                    definitions=await session.list_tools()
                    assert len(definitions.tools)==6
        asyncio.run(sdk_roundtrip())
        pending = call('list_pending_care_reviews', {'limit':1})
        while review['id'] not in [item['id'] for item in pending['items']] and pending['next_cursor']:
            pending = call('list_pending_care_reviews', {'limit':1,'cursor':pending['next_cursor']})
        assert review['id'] in [item['id'] for item in pending['items']]
        manifest = call('open_care_review', {'review_id':review['id']})
        for section in manifest['sections']:
            content = ''; offset = 0
            while True:
                part = call('read_care_review_section', {'review_id':review['id'], 'section':section['ref'],
                    'expected_snapshot_digest':review['snapshot_digest'], 'offset':offset, 'limit':1000})
                content += part['text']
                if part['complete']:
                    break
                offset = part['next_offset']
            assert hashlib.sha256(content.encode()).hexdigest() == section['sha256']
            if build == 'care-context-qa-20261205' and section['ref'] == 'conversation':
                assert 'ORIGINAL_EXPERT_SOURCE' in content
                assert 'DERIVED_CHECKPOINT_SHOULD_NOT_TRANSMIT' not in content
                assert all('contextSummary' not in message and 'contextSummaryProvenance' not in message for message in json.loads(content))
        opinion = '合成专家完整意见 '+run+'\n\n第一段保留原样。\n第二段：不进行服务端改写。  \n\n末尾。'
        saved = call('save_care_expert_opinion', {'review_id':review['id'], 'opinion_text':opinion, 'expected_revision':1})
        assert saved['body'] == opinion and saved['body_digest'] == hashlib.sha256(opinion.encode()).hexdigest()
        hospital = client.get(path, headers=headers['doctor']).raise_for_status().json()
        assert next(item for item in hospital if item['id']==review['id'])['versions'] == []
        pushed = call('push_care_expert_opinion', {'review_id':review['id'], 'version':saved['version'],
            'expected_body_digest':saved['body_digest'], 'human_requested_push':True})
        duplicate = call('push_care_expert_opinion', {'review_id':review['id'], 'version':saved['version'],
            'expected_body_digest':saved['body_digest'], 'human_requested_push':True})
        assert pushed['delivery_request_id'] == duplicate['delivery_request_id']
        for _ in range(60):
            hospital = client.get(path, headers=headers['doctor']).raise_for_status().json()
            current = next(item for item in hospital if item['id']==review['id'])
            if current['status'] == 'delivered':
                break
            time.sleep(.5)
        assert current['status'] == 'delivered', current
        version = current['versions'][0]
        assert version['body'] == opinion and version['comparison'] == 'pending' and version['clinical_use'] == 'unreviewed'
        history = client.get('/api/v1/chats/'+resident['chat_id'], headers=headers['doctor']).raise_for_status().json()['chat']['history']
        assert history['messages'][history['currentId']]['content'] == opinion
        client.post(path+'/'+review['id'], headers=headers['doctor'], json={'action':'match', 'version':1,'expected_revision':current['revision']}).raise_for_status()
        current = client.get(path, headers=headers['doctor']).raise_for_status().json()[0]
        assert current['versions'][0]['comparison'] == 'matched' and current['versions'][0]['clinical_use'] == 'unreviewed'
        client.post(path+'/'+review['id'], headers=headers['doctor'], json={
            'action':'use', 'version':1, 'expected_revision':current['revision'],'note':'仅采用合成验证的记录组织方式'}).raise_for_status()
        current = client.get(path, headers=headers['doctor']).raise_for_status().json()[0]
        assert current['versions'][0]['clinical_actor'] == users['doctor']
        refresh = {'grant_type':'refresh_token','refresh_token':credential['refresh_token'],
            'client_id':parameters['client_id'],'resource':parameters['resource']}
        renewed = client.post('/expert-review/oauth/token', data=refresh).raise_for_status().json()
        assert client.post('/expert-review/oauth/token', data=refresh).status_code == 400
        client.post('/expert-review/oauth/revoke', data={
            'token':renewed['access_token'],'client_id':parameters['client_id']}).raise_for_status()
        assert client.post('/expert-review/mcp', headers=mcp_headers,json=clinical_call).status_code==401
        record_path = '/api/v1/hospital/residents/'+resident['id']
        current = client.get(record_path, headers=headers['doctor']).raise_for_status().json()
        current = client.request('DELETE', record_path, headers=headers['doctor'], json={
            'revision':current['revision'],'number':resident['number'],'reason':'回收本次合成复核验证'}).raise_for_status().json()['resident']
        client.request('DELETE', record_path+'/purge', headers=headers['doctor'], json={
            'revision':current['revision'],'number':resident['number'],'confirmed':True,'request_id':str(uuid4())}).raise_for_status()
        print(json.dumps({key:'passed' for key in ['oauth_pkce_replay_rejection','dedicated_token_scope','pending_pagination',
            'immutable_source_chunk_hash','private_draft','exact_full_text_delivery','delivery_idempotency',
            'comparison_separate_from_clinical_adoption','refresh_rotation_and_revocation','synthetic_cleanup',
            'server_summary_metadata_excluded_from_original_transport']}))


if __name__ == '__main__':
    verify()
