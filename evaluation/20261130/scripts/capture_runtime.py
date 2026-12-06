"""Publish only allowlisted runtime metadata; never dump container environments."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen

ROOT=Path('/root/chat-platform-evaluation-20261130')
record={'generated_at':datetime.now(timezone.utc).isoformat(),'containers':{},'public_sites':{}}
for name in ['open-webui','librechat','rag','mongo','meili','pgvector','tika']:
    item=json.loads(subprocess.check_output(['docker','inspect','hospital-eval-'+name]))[0]
    image=json.loads(subprocess.check_output(['docker','image','inspect',item['Image']]))[0]
    record['containers'][name]={'image':item['Config']['Image'],'image_id':item['Image'],
        'repo_digests':image['RepoDigests'],'running':item['State']['Running'],
        'health':item['State'].get('Health',{}).get('Status'),'memory_limit_bytes':item['HostConfig']['Memory'],
        'published_ports':item['HostConfig'].get('PortBindings'), 'restart_policy':item['HostConfig']['RestartPolicy']}
    assert item['State']['Running'],name
record['librechat_transport_source_digests']=json.loads((ROOT/'private/image-transport/image-digests.json').read_text())
record['source_checks']={}
for repository,container,commit,files in [
    ('open-webui','hospital-eval-open-webui','926f826eaef6179c092a936eede6c7363e425975',
     ['backend/open_webui/main.py','backend/open_webui/routers/folders.py','backend/open_webui/models/chats.py']),
    ('librechat','hospital-eval-librechat','4700c44eb77c142b4f9f8b87476924f22890eb39',
     ['api/server/index.js','api/server/routes/projects.js','api/server/routes/agents/chat.js'])]:
    checks={}
    for relative in files:
        actual=subprocess.check_output(['docker','exec',container,'cat','/app/'+relative])
        expected=subprocess.check_output(['git','-C',str(ROOT/repository),'show',commit+':'+relative])
        assert actual==expected,repository+':'+relative
        checks[relative]={'baseline_exact_match':True,'sha256':hashlib.sha256(actual).hexdigest()}
    record['source_checks'][repository]={'baseline':commit,'files':checks}
for name in ['openwebui','librechat']:
    url=f'https://{name}-eval.39.96.116.122.nip.io/'
    with urlopen(url,timeout=15) as response:
        assert response.status==200
        record['public_sites'][name]={'url':url,'status':response.status,'tls_hostname_verified':True,
            'robots_header':response.headers.get('X-Robots-Tag')}
with urlopen('http://127.0.0.1:8000/health',timeout=10) as response:
    record['existing_tcm_health']=json.load(response)
record['existing_tcm_commit']=subprocess.check_output(['git','-C','/root/projects/tcm-agent','rev-parse','HEAD'],text=True).strip()
assert record['existing_tcm_commit']=='9aca9e61e82ecc288ee5411663934ad62b8d4ecd'
record['existing_tcm_version']=Path('/root/projects/tcm-agent/VERSION').read_text().strip()
record['existing_tcm_main_at_audit']='2ccaa369a48d38b8d34ed14ac542e865a7ace4a0'
record['source_application_changes']='none; evaluation tooling and documentation are separate from frozen upstream source'
(ROOT/'evidence/runtime-lock.json').write_text(json.dumps(record,indent=2))
print(json.dumps({'running_containers':len(record['containers']),'verified_public_sites':len(record['public_sites']),
    'baseline_source_files_exact':6,'existing_tcm_health':record['existing_tcm_health']['status']}))
