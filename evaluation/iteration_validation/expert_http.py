"""Fictional expert OAuth/PKCE, frozen original and exact return acceptance."""
import argparse,base64,hashlib,json,os,re,secrets,sqlite3,time
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from uuid import uuid4
import httpx


def main():
    options=argparse.ArgumentParser();options.add_argument('--legacy-scopes',action='store_true');options=options.parse_args()
    assert re.fullmatch(r'care-iteration-qa-20261206(?:-[0-9a-f]{7,40})?',os.getenv('APP_BUILD_HASH',''))
    assert os.getenv('CARE_USAGE_ENVIRONMENT')=='staging'
    root=Path('/app/backend/data');fixture=json.loads((root/'iteration-fixture.json').read_text())
    headers=fixture['headers'];hospital=fixture['hospitals'][0];users=fixture['users'];result={}
    # Test-only role and phone fixtures. No production identity is read or used.
    target=str(uuid4());now=int(time.time())
    with sqlite3.connect(root/'webui.db') as db:
        existing=db.execute('SELECT id FROM care_expert_target WHERE hospital_id=? AND user_id=?',(hospital,users['expert'])).fetchone()
        if existing:target=existing[0]
        else:db.execute('INSERT INTO care_expert_target VALUES(?,?,?,?,?,?)',(target,hospital,users['expert'],'合成复核专家',json.dumps(['合成专家']),True))
        mobile=hashlib.sha256(b'tcm-phone-login:13900000601').hexdigest()
        db.execute('INSERT OR IGNORE INTO care_phone_identity VALUES(?,?,?,?,?,?,?)',
            (mobile,users['admin'],'0601','active','synthetic_UI_fixture',now,now))
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=90,follow_redirects=False) as c:
        resource='http://localhost:28190/expert-review/mcp';web='http://127.0.0.1:28190'
        meta=c.get('/.well-known/oauth-protected-resource/expert-review/mcp').raise_for_status().json()
        assert meta['resource']==resource and meta['authorization_servers']==['http://localhost:28190']
        issuer=c.get('/.well-known/oauth-authorization-server').raise_for_status().json()
        assert issuer['issuer']=='http://localhost:28190'
        def rpc(method,params=None,credential=None):
            return c.post('/expert-review/mcp',json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}},
                headers={'Authorization':'Bearer '+credential} if credential else {})
        assert rpc('initialize').status_code==200
        assert len(rpc('tools/list').raise_for_status().json()['result']['tools'])==6
        assert rpc('tools/call',{'name':'list_pending_care_reviews','arguments':{}}).status_code==401
        assert c.post('/expert-review/mcp',headers={'Origin':'https://untrusted.example.invalid'},json={'jsonrpc':'2.0','id':1,'method':'initialize'}).status_code==403
        client=c.post('/expert-review/oauth/register',json={'redirect_uris':['https://chatgpt.com/connector_platform_oauth_redirect'],
            'client_name':'Synthetic existing connection','token_endpoint_auth_method':'none'}).raise_for_status().json()
        assert c.post('/expert-review/oauth/register',json={'redirect_uris':['https://untrusted.example.invalid/']} ).status_code==400
        verifier=secrets.token_urlsafe(48)
        parameters={'client_id':client['client_id'],'redirect_uri':client['redirect_uris'][0],'response_type':'code',
            'code_challenge':base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='),
            'code_challenge_method':'S256','scope':'expert:read expert:write expert:confirm' if options.legacy_scopes else
                'expert:read expert:write expert:push offline_access','resource':resource,'state':'synthetic-original-connection'}
        assert c.get('/expert-review/oauth/authorize',params={**parameters,'resource':web+'/expert-review/mcp'}).status_code==400
        response=c.get('/expert-review/oauth/authorize',params=parameters)
        assert response.status_code==307
        redirect=response.headers['location']
        assert redirect.startswith(web+'/care/expert-connect?')
        assert c.post('/expert-review/oauth/consent',headers={**headers['doctor'],'Origin':web},json={'approved':True,'parameters':parameters}).status_code==403
        approved=c.post('/expert-review/oauth/consent',headers={**headers['expert'],'Origin':web},json={'approved':True,'parameters':parameters}).raise_for_status().json()
        code=parse_qs(urlsplit(approved['redirect']).query)['code'][0]
        form={'grant_type':'authorization_code','code':code,'client_id':client['client_id'],'redirect_uri':client['redirect_uris'][0],
            'resource':resource,'code_verifier':verifier}
        assert c.post('/expert-review/oauth/token',data={**form,'code_verifier':'x'*64}).status_code==400
        tokens=c.post('/expert-review/oauth/token',data=form).raise_for_status().json()
        assert tokens['scope']==parameters['scope'] and tokens.get('refresh_token')
        assert c.post('/expert-review/oauth/token',data=form).status_code==400
        access=tokens['access_token']
        def tool(name,args):
            value=rpc('tools/call',{'name':name,'arguments':args},access).raise_for_status().json()['result']
            assert not value.get('isError'),value
            return json.loads(value['content'][0]['text'])
        resident=c.post('/api/v1/hospital/residents',headers=headers['doctor'],json={'name':'合成专家闭环 '+uuid4().hex[:6]}).raise_for_status().json()['resident']
        care='/api/v1/hospital/care/'+resident['id']
        review=c.post(care+'/expert-reviews',headers=headers['doctor'],json={'target_id':target,'question':'合成原文复核，不作真实诊疗',
            'include_assistant_messages':False,'command_id':str(uuid4())}).raise_for_status().json()
        assert review['id'] in {r['id'] for r in tool('list_pending_care_reviews',{})['items']}
        manifest=tool('open_care_review',{'review_id':review['id']})
        for section in manifest['sections']:
            offset=0;parts=[]
            while True:
                page=tool('read_care_review_section',{'review_id':review['id'],'section':section['ref'],
                    'expected_snapshot_digest':manifest['snapshot_digest'],'offset':offset,'limit':1000})
                parts.append(page['text'])
                if page['complete']:break
                offset=page['next_offset']
            assert hashlib.sha256(''.join(parts).encode()).hexdigest()==section['sha256']
        opinion='合成专家意见原文\n\n保留格式、来源与未知。\n- 未自动采用方药\n- 由模拟医生决定范围\n'
        saved=tool('save_care_expert_opinion',{'review_id':review['id'],'opinion_text':opinion,'expected_revision':review['revision']})
        private=c.get(care+'/expert-reviews',headers=headers['nurse']).raise_for_status().json()[0]
        assert private['versions']==[]
        args={'review_id':review['id'],'version':saved['version'],'expected_body_digest':saved['body_digest'],'human_requested_push':True}
        read_parameters={**parameters,'scope':'expert:read','state':'synthetic-read-only'}
        read_approved=c.post('/expert-review/oauth/consent',headers={**headers['expert'],'Origin':web},
            json={'approved':True,'parameters':read_parameters}).raise_for_status().json()
        read_code=parse_qs(urlsplit(read_approved['redirect']).query)['code'][0]
        read_token=c.post('/expert-review/oauth/token',data={**form,'code':read_code}).raise_for_status().json()
        assert 'refresh_token' not in read_token
        assert rpc('tools/call',{'name':'save_care_expert_opinion','arguments':{'review_id':review['id'],
            'opinion_text':'read-only must not write','expected_revision':saved.get('revision',1)}},read_token['access_token']).status_code==403
        assert rpc('tools/call',{'name':'push_care_expert_opinion','arguments':args},read_token['access_token']).status_code==403
        result['read_only_cannot_save_or_push']=True
        bad=rpc('tools/call',{'name':'push_care_expert_opinion','arguments':{**args,'human_requested_push':False}},access).raise_for_status().json()['result']
        assert bad['isError']
        pushed=tool('push_care_expert_opinion',args)
        assert tool('push_care_expert_opinion',args)['delivery_request_id']==pushed['delivery_request_id']
        for _ in range(200):
            reviews=c.get(care+'/expert-reviews',headers=headers['nurse']).raise_for_status().json()
            if reviews[0]['versions'] and reviews[0]['versions'][0]['delivered_at']:break
            time.sleep(.2)
        else:raise TimeoutError('Exact expert delivery')
        delivered=reviews[0]['versions'][0]
        assert delivered['body']==opinion and delivered['comparison']=='pending' and delivered['clinical_use']=='unreviewed'
        history=c.get('/api/v1/chats/'+resident['chat_id'],headers=headers['nurse']).raise_for_status().json()['chat']['history']
        # The shared-chat read API deliberately strips internal metadata. The
        # separate review API above is authoritative for provenance and states.
        messages=[m for m in history['messages'].values() if m.get('content')==opinion]
        assert len(messages)==1 and messages[0]['content']==opinion
        row=c.post(care+'/expert-reviews/'+review['id'],headers=headers['nurse'],json={'expected_revision':reviews[0]['revision'],
            'action':'match','version':1}).raise_for_status().json()
        c.post(care+'/expert-reviews/'+review['id'],headers=headers['doctor'],json={'expected_revision':row['revision'],'action':'use','version':1,
            'note':'合成医生只采用观察记录部分，无处方执行。'}).raise_for_status()
        result['frozen_sources_exact_return_idempotent_comparison_and_separate_clinical_selection']=True
        refresh={'grant_type':'refresh_token','refresh_token':tokens['refresh_token'],'resource':resource,'client_id':client['client_id']}
        rotated=c.post('/expert-review/oauth/token',data=refresh).raise_for_status().json()
        assert c.post('/expert-review/oauth/token',data=refresh).status_code==400
        access=rotated['access_token']
        c.post('/expert-review/oauth/revoke',data={'token':access,'client_id':client['client_id']}).raise_for_status()
        assert rpc('tools/call',{'name':'list_pending_care_reviews','arguments':{}},access).status_code==401
        result['separate_issuer_web_origin_pkce_replay_rotation_and_revocation']=True
    report={'synthetic_only':True,'real_model_calls':0,'legacy_scope_mode':options.legacy_scopes,'results':result}
    (root/'expert-http-result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))


if __name__=='__main__':main()
