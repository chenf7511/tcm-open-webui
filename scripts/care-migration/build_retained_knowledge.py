"""Build independently owned professional knowledge from exact retained policies.

Only published current versions with an active professional audience are indexed.
Private cases, drafts, bookmarks, learning progress and raw snapshots stay out.
No models, embeddings or external fetches. Source history is never modified.
"""
import argparse,gzip,hashlib,json,sqlite3
from pathlib import Path


def unpack(row):
    raw=gzip.decompress(row['payload'])
    assert len(raw)==row['byte_count'] and hashlib.sha256(raw).hexdigest()==row['sha256']
    return json.loads(raw)


def build(root):
    path=root/'knowledge.next.sqlite';assert not path.exists() and not (root/'knowledge.sqlite').exists()
    source=sqlite3.connect((root/'history.sqlite').resolve().as_uri()+'?mode=ro',uri=True);source.row_factory=sqlite3.Row
    output=sqlite3.connect(path);path.chmod(0o600)
    output.executescript('CREATE TABLE knowledge(id TEXT PRIMARY KEY,title TEXT,summary TEXT,version_id TEXT,policy_id TEXT,updated_at TEXT,sha256 TEXT,payload BLOB); CREATE INDEX knowledge_title ON knowledge(title);')
    policies={r['id']:unpack(r) for r in source.execute("SELECT * FROM records WHERE kind='tcm_knowledge_access_policies'")}
    count=0
    for row in source.execute("SELECT * FROM records WHERE kind='tcm_knowledge_items_v2'"):
        item=unpack(row);policy=policies.get(item['access_policy_id'],{})
        if item['status']!='published' or policy.get('status')!='active' or 'professional' not in policy.get('audiences',[]):continue
        version=source.execute("SELECT * FROM records WHERE kind='tcm_knowledge_item_versions' AND id=?",(item['current_version_id'],)).fetchone()
        if not version:raise ValueError('Published knowledge current version is missing')
        provenance=unpack(version)
        if provenance['item_id']!=item['id']:raise ValueError('Knowledge version belongs to a different item')
        blocks=[unpack(b) for b in source.execute("SELECT * FROM records WHERE kind='tcm_knowledge_content_blocks' AND parent_id=?",(item['current_version_id'],))]
        blocks.sort(key=lambda b:(b['position'],b['id']))
        content={'id':item['id'],'title':item['title'],'summary':item['summary'],'version_id':item['current_version_id'],
            'source_fingerprint':item['current_fingerprint'],'policy':policy['code'],'source_updated_at':item['updated_at'],
            'blocks':[{'name':b['name'],'type':b['block_type'],'content':b['content'],'position':b['position']} for b in blocks],
            'boundary':'历史知识资料，保留原版本与适用范围；不是当前客户事实或已采用方案。'}
        raw=json.dumps(content,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        output.execute('INSERT INTO knowledge VALUES(?,?,?,?,?,?,?,?)',(item['id'],item['title'],item['summary'],item['current_version_id'],item['access_policy_id'],item['updated_at'],hashlib.sha256(raw).hexdigest(),gzip.compress(raw,mtime=0)))
        count+=1
        if count%500==0:output.commit()
    # The original v1 library has no draft flag: visibility was explicitly
    # audience=doctor OR all (app/ingestion.py). Keep that policy, not author guesses.
    for row in source.execute("SELECT * FROM records WHERE kind='tcm_knowledge_items'"):
        original=unpack(row)
        if original['audience'] not in ('doctor','all'):continue
        item=original['data'];identifier='v1:'+original['id']
        content={'id':identifier,'title':item['title'],'summary':str(item.get('content') or '')[:400],
            'version_id':row['sha256'],'source_fingerprint':row['sha256'],'source_updated_at':original['updated_at'],
            'policy':'legacy_audience_'+original['audience'],'source_platform':item.get('source_platform'),
            'blocks':[{'name':item['title'],'type':item.get('content_type','text'),'content':item.get('content',''),'position':0}],
            'boundary':'原知识资料库，保留原受众范围、来源与版本；不是当前客户事实或已采用方案。'}
        raw=json.dumps(content,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        output.execute('INSERT INTO knowledge VALUES(?,?,?,?,?,?,?,?)',(identifier,item['title'],content['summary'],row['sha256'],content['policy'],original['updated_at'],hashlib.sha256(raw).hexdigest(),gzip.compress(raw,mtime=0)))
        count+=1
    output.commit();assert output.execute('PRAGMA quick_check').fetchone()[0]=='ok';output.close();source.close();path.rename(root/'knowledge.sqlite')
    print(json.dumps({'published_professional_knowledge':count,'source_writes':0,'model_requests':0}))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);build(Path(p.parse_args().source))
