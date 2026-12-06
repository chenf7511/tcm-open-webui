"""Host-only fresh fictional QA. No production data mounts or real SMS.

Run with --apply-synthetic-only after unpacking this revision at ROOT/source.
The initial network has no public egress; live-model access is a separate step.
"""
import argparse
import json
import secrets
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlunsplit

ROOT=Path('/root/care-iteration-qa-20261206')
NAME=ROOT.name
NETWORK='care-iteration-isolated-20261206'
VECTOR='care-iteration-vector-20261206'
PORT=28190


def run(*args):return subprocess.check_output(args,text=True).strip()
def inspect(name):return json.loads(run('docker','inspect',name))[0]
def private(path,body):path.write_text(body);path.chmod(0o600)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--apply-synthetic-only',action='store_true',required=True);parser.parse_args()
    assert ROOT.resolve()==ROOT and not ROOT.is_symlink()
    assert (ROOT/'source/backend/open_webui/utils/care_usage.py').is_file()
    assert not (ROOT/'data').exists(),'Existing QA data must be inspected, never overwritten'
    old_id=inspect('customer-care-preview')['Id']
    names=run('docker','ps','-a','--format','{{.Names}}').splitlines()
    assert NAME not in names and VECTOR not in names
    assert NETWORK not in run('docker','network','ls','--format','{{.Name}}').splitlines()
    run('docker','network','create','--internal',NETWORK)
    image=inspect('customer-care-preview')['Image'];pg_image=inspect('hospital-eval-pgvector')['Image']
    password=secrets.token_urlsafe(32)
    private(ROOT/'vector-env','POSTGRES_USER=evaluation\nPOSTGRES_PASSWORD='+password+'\nPOSTGRES_DB=care_iteration_qa\n')
    run('docker','run','-d','--pull=never','--name',VECTOR,'--restart=no','--label','qiyuan.synthetic-only=true',
        '--memory=192m','--memory-swap=256m','--cpus=.3','--network',NETWORK,'--network-alias','vectordb',
        '--env-file',str(ROOT/'vector-env'),'-v',str(ROOT/'pgvector')+':/var/lib/postgresql/data',pg_image)
    for _ in range(60):
        if subprocess.run(['docker','exec',VECTOR,'pg_isready','-U','evaluation'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
        time.sleep(1)
    else:raise TimeoutError('QA vector readiness')
    gateway=json.loads(run('docker','network','inspect',NETWORK))[0]['IPAM']['Config'][0]['Gateway']
    run('systemd-run','--unit=care-iteration-mock-20261206','--property=MemoryMax=96M','--property=CPUQuota=20%',
        '/usr/bin/python3.11',str(ROOT/'source/evaluation/iteration_validation/mock_provider.py'),'--bind',gateway,'--root',str(ROOT))
    accounts={role:secrets.token_urlsafe(24) for role in ('admin','doctor','nurse','expert','outsider')}
    private(ROOT/'accounts.json',json.dumps(accounts))
    env={'DATABASE_URL':'sqlite:////app/backend/data/webui.db','DATA_DIR':'/app/backend/data','STATIC_DIR':'/app/backend/data/static',
        'VECTOR_DB':'pgvector','PGVECTOR_DB_URL':urlunsplit(('postgresql','evaluation:'+password+'@vectordb:5432','/care_iteration_qa','','')),
        'OPENAI_API_BASE_URL':'http://'+gateway+':28192/v1','OPENAI_API_KEY':'synthetic-only',
        'RAG_EMBEDDING_ENGINE':'openai','RAG_EMBEDDING_MODEL':'synthetic-embedding',
        'RAG_OPENAI_API_BASE_URL':'http://'+gateway+':28192/v1','RAG_OPENAI_API_KEY':'synthetic-only',
        'RAG_EMBEDDING_MODEL_AUTO_UPDATE':'false','ENABLE_OLLAMA_API':'false','ENABLE_VERSION_UPDATE_CHECK':'false',
        'ENABLE_SIGNUP':'true','ENABLE_FOLDERS':'true','WEBUI_SECRET_KEY':secrets.token_urlsafe(32),
        'WEBUI_ADMIN_EMAIL':'admin@iteration-qa.example.invalid','WEBUI_ADMIN_PASSWORD':accounts['admin'],
        'WEBUI_ADMIN_NAME':'Synthetic platform admin','ENABLE_ADMIN_CHAT_ACCESS':'true',
        'APP_BUILD_HASH':NAME,'WEBUI_BUILD_HASH':NAME,'WEBUI_URL':'http://127.0.0.1:'+str(PORT),
        'CORS_ALLOW_ORIGIN':'http://127.0.0.1:'+str(PORT),'CARE_PUBLIC_URL':'http://127.0.0.1:'+str(PORT),
        'CARE_PHONE_AUTH_ENABLED':'1','CARE_PHONE_AUTH_PROVIDER':'mock','CARE_PHONE_AUTH_TEST_ONLY':'1','CARE_PHONE_AUTH_TEST_CODE':'246810',
        'CARE_SOURCE_CONTEXT_POLICY':'v1','CARE_CONTEXT_BUDGET_POLICY':'v1','CARE_CONTEXT_SOURCE_REDUCTION':'v1',
        'CARE_CONTEXT_MODEL_ID':'eval-context-model','CARE_CONTEXT_WINDOW_TOKENS':'262144',
        'CARE_TRACE_ENABLED':'true','CARE_TRACE_DIR':'/app/backend/data/care_diagnostics',
        'CARE_TRACE_MAX_BYTES':str(256*1024*1024),'CARE_USAGE_ENABLED':'true','CARE_USAGE_ENVIRONMENT':'staging',
        'CARE_USAGE_DEFAULT_CATEGORY':'development_test','ENABLE_TITLE_GENERATION':'false',
        'ENABLE_FOLLOW_UP_GENERATION':'false','ENABLE_TAGS_GENERATION':'false','AUDIT_LOG_LEVEL':'METADATA'}
    private(ROOT/'env',''.join(k+'='+v+'\n' for k,v in env.items()))
    (ROOT/'data').mkdir(mode=0o700)
    run('docker','run','-d','--pull=never','--name',NAME,'--restart=no','--label','qiyuan.synthetic-only=true',
        '--network',NETWORK,'--memory=800m','--memory-swap=1100m','--cpus=.8','--env-file',str(ROOT/'env'),
        '-p','127.0.0.1:'+str(PORT)+':8080','-v',str(ROOT/'source/backend/open_webui')+':/app/backend/open_webui:ro',
        '-v',str(ROOT/'data')+':/app/backend/data','-v',str(ROOT/'accounts.json')+':/tmp/iteration-qa-accounts.json:ro',
        '-v',str(ROOT/'source/evaluation/iteration_validation')+':/iteration-tests:ro',
        '--log-opt','max-size=5m','--log-opt','max-file=3',image)
    for _ in range(180):
        probe=subprocess.run(['docker','exec',NAME,'python','-c',
            "from urllib.request import urlopen; assert urlopen('http://127.0.0.1:8080/health',timeout=1).status==200"],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if probe.returncode==0:break
        time.sleep(1)
    else:raise TimeoutError('QA application readiness; inspect restricted logs')
    assert inspect('customer-care-preview')['Id']==old_id
    result={'synthetic_only':True,'internal_network':True,'production_data_mounts':False,'production_unchanged':True,'image':image,
        'readiness_probe':'container_loopback_internal_network_does_not_publish_host_port'}
    private(ROOT/'stage-result.json',json.dumps(result));print(json.dumps(result))


if __name__=='__main__':main()
