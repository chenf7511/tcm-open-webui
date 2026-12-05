"""Additional synthetic-only acceptance after the independent login smoke.
Checks source suppression after purge, mapped-source deduplication, knowledge
HTTP/tool scope and native source-approval provenance; prepares a fake UI login.
"""
import asyncio,gzip,hashlib,json,os,sqlite3,sys,time
from pathlib import Path
from uuid import uuid4,uuid5,NAMESPACE_URL
import httpx
sys.path.insert(0,'/app/backend')


def main():
    assert os.getenv('APP_BUILD_HASH')=='care-decouple-qa-20261205'
    assert os.getenv('CARE_PHONE_AUTH_TEST_ONLY')=='1'
    root=Path('/app/backend/data/retained_history')
    with sqlite3.connect(root/'history.sqlite') as d:assert d.execute('SELECT id FROM records').fetchall()==[('fictional-source',)]
    with sqlite3.connect('/app/backend/data/webui.db') as d:
        rows=d.execute("SELECT u.id FROM user u JOIN care_platform_access p ON p.user_id=u.id WHERE u.name='Synthetic super admin' AND u.role='admin' AND p.is_admin=1 AND p.disabled=0").fetchall();assert len(rows)==1
        uid=rows[0][0];now=int(time.time());hashed=hashlib.sha256(b'tcm-phone-login:13900000201').hexdigest()
        d.execute('INSERT OR IGNORE INTO care_phone_identity VALUES(?,?,?,?,?,?,?)',(hashed,uid,'0201','active','synthetic_UI_fixture',now,now))
        assert d.execute('SELECT user_id FROM care_phone_identity WHERE mobile_hash=?',(hashed,)).fetchone()[0]==uid
        group=d.execute('SELECT id FROM care_hospital_workspace LIMIT 1').fetchone()[0]
        state=d.execute("SELECT revision FROM care_platform_state WHERE id='global'").fetchone()[0]+1
        d.execute("UPDATE care_platform_state SET revision=? WHERE id='global'",(state,))
        d.execute('INSERT INTO care_platform_event VALUES(?,?,?,?,?,?,?)',(str(uuid4()),uid,'account.source_profile',uid,state,json.dumps({'original_decision':'approved','organization':'合成原机构','department':'测试','boundary':'Synthetic only'}),now))
    raw=json.dumps({'id':'synthetic-kb','title':'合成参考','version_id':'v1','source_updated_at':'2026-12-05','boundary':'合成测试资料',
        'blocks':[{'name':'原文','content':'SYNTHETIC_KNOWLEDGE_ORIGINAL'}]},ensure_ascii=False).encode();digest=hashlib.sha256(raw).hexdigest()
    with sqlite3.connect(root/'knowledge.sqlite') as d:
        d.execute('CREATE TABLE IF NOT EXISTS knowledge(id TEXT PRIMARY KEY,title TEXT,summary TEXT,version_id TEXT,policy_id TEXT,updated_at TEXT,sha256 TEXT,payload BLOB)')
        d.execute('INSERT OR REPLACE INTO knowledge VALUES(?,?,?,?,?,?,?,?)',('synthetic-kb','合成参考','Fictional only','v1','professional','2026',digest,gzip.compress(raw)))
    results={}
    with httpx.Client(base_url='http://127.0.0.1:8080',timeout=30) as c:
        signed=c.post('/api/v1/care-phone-auth/continue',json={'mobile':'13900000201','code':'246810'}).raise_for_status().json();assert signed['id']==uid
        headers={'Authorization':'Bearer '+signed['token'],'X-Care-Hospital-ID':group}
        overview=c.get('/api/v1/care-platform/overview',headers=headers).raise_for_status().json()
        assert next(r for r in overview['users'] if r['id']==uid)['source_approval']['original_decision']=='approved'
        history='/api/v1/care-platform/retained-history'
        assert c.get(history+'/cases',headers=headers).raise_for_status().json()['total']==1
        assert 'Fictional only' in json.dumps(c.get(history+'/cases/fictional-source',headers=headers).raise_for_status().json()['intake'])
        receipt=str(uuid4());rid=str(uuid5(NAMESPACE_URL,'care-legacy-v1:api.ican.vip:resident:fictional-source'))
        with sqlite3.connect('/app/backend/data/webui.db') as d:d.execute('INSERT INTO customer_purge_receipt VALUES(?,?,?,?,?,?,?)',(receipt,group,uid,'Synthetic super admin','synthetic',json.dumps([rid]),now))
        assert c.get(history+'/cases',headers=headers).raise_for_status().json()['total']==0
        for path in ['/cases/fictional-source','/cases/fictional-source/original','/cases/fictional-source/files/any']:
            assert c.get(history+path,headers=headers).status_code==410
        with sqlite3.connect('/app/backend/data/webui.db') as d:d.execute('DELETE FROM customer_purge_receipt WHERE id=?',(receipt,))
        resident=c.post('/api/v1/hospital/residents',headers=headers,json={'name':'合成已迁入档案','number':'SYNTH-MAPPED'}).raise_for_status().json()['resident']
        archive=str(uuid4())
        with sqlite3.connect('/app/backend/data/webui.db') as d:
            d.execute('INSERT INTO care_legacy_archive(id,namespace,source_case_id,hospital_id,resident_id,source_revision,source_digest,sections,imported_at,source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (archive,'api.ican.vip','fictional-source',group,resident['id'],1,'synthetic',json.dumps({}),now,'2026'))
        result=c.get(history+'/cases',headers=headers).raise_for_status().json();assert result['total']==0 and result['already_migrated']==1
        with sqlite3.connect('/app/backend/data/webui.db') as d:d.execute('DELETE FROM care_legacy_archive WHERE id=?',(archive,))
        results['purged_sources_not_resurrected_and_mapped_sources_not_duplicated']=True
        kb='/api/v1/hospital/source-knowledge'
        assert httpx.get('http://127.0.0.1:8080'+kb).status_code==401
        assert c.get(kb,headers={**headers,'X-Care-Hospital-ID':str(uuid4())}).status_code==404
        assert c.get(kb,headers=headers).raise_for_status().json()['total']==1
        content=c.get(kb+'/synthetic-kb?sha256='+digest,headers=headers).raise_for_status().json()
        assert content['complete'] and 'SYNTHETIC_KNOWLEDGE_ORIGINAL' in content['content']
        assert c.get(kb+'/synthetic-kb?sha256='+'0'*64,headers=headers).status_code==409
        async def tool():
            from open_webui.tools.care import search_source_knowledge
            from open_webui.utils.care_workspace import hospital_scope
            with hospital_scope({'id':group}):
                result=json.loads(await search_source_knowledge('合成',__user__={'id':uid}));assert result['items'][0]['id']=='synthetic-kb'
                result=json.loads(await search_source_knowledge('',identifier='synthetic-kb',expected_sha256=digest,__user__={'id':uid}));assert 'SYNTHETIC_KNOWLEDGE_ORIGINAL' in result['content']
            assert 'error' in json.loads(await search_source_knowledge('合成',__user__={'id':uid}))
        asyncio.run(tool());results['knowledge_http_and_tool_authorization_hash_exact_source']=True
    (Path('/app/backend/data')/'decoupling-extended.json').write_text(json.dumps(results,indent=2))
    print(json.dumps(results))


if __name__=='__main__':main()
