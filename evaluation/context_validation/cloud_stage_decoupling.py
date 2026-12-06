"""Fresh synthetic QA in an INTERNAL network, without legacy mounts or routing."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import time
from urllib.request import urlopen
from urllib.parse import quote, urlunsplit

ROOT=Path('/root/care-decouple-qa-20261205')
NAME=ROOT.name
NETWORK='care-decouple-isolated-20261205'
VECTOR='care-decouple-vector-qa-20261205'


def run(*args):return subprocess.check_output(args,text=True).strip()
def inspect(name):return json.loads(run('docker','inspect',name))[0]
def private(path,value):path.write_text(value);path.chmod(0o600)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--start-synthetic-only',action='store_true',required=True);parser.parse_args()
    assert ROOT.resolve()==ROOT and not ROOT.is_symlink()
    assert (ROOT/'source/backend/open_webui/routers/care_phone.py').is_file()
    production=inspect('customer-care-preview')['Id']
    existing=run('docker','ps','-a','--format','{{.Names}}').splitlines()
    assert NAME not in existing and VECTOR not in existing,'Existing QA must be inspected, never overwritten'
    if NETWORK not in run('docker','network','ls','--format','{{.Name}}').splitlines():run('docker','network','create','--internal',NETWORK)
    assert json.loads(run('docker','network','inspect',NETWORK))[0]['Internal']
    image=inspect('care-standalone:sms-20261205')['Id']
    pg_image=inspect('hospital-eval-pgvector')['Image']
    password=secrets.token_urlsafe(32)
    private(ROOT/'vector-env','POSTGRES_USER=evaluation\nPOSTGRES_PASSWORD='+password+'\nPOSTGRES_DB=care_decoupling_qa\n')
    run('docker','run','-d','--pull=never','--name',VECTOR,'--restart=no','--label','qiyuan.synthetic-only=true',
        '--memory=256m','--memory-swap=384m','--cpus=.4','--network',NETWORK,'--network-alias','vectordb',
        '--env-file',str(ROOT/'vector-env'),'-v',str(ROOT/'pgvector')+':/var/lib/postgresql/data',pg_image)
    for _ in range(60):
        if subprocess.run(['docker','exec',VECTOR,'pg_isready','-U','evaluation'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
        time.sleep(1)
    else:raise TimeoutError('Synthetic vector readiness')
    prior=Path('/root/care-context-qa-20261205/synthetic_provider.py').read_text()
    prior=prior.replace("/root/care-context-qa-20261205",str(ROOT)).replace('28186','28189')
    private(ROOT/'synthetic_provider.py',prior)
    gateway=json.loads(run('docker','network','inspect',NETWORK))[0]['IPAM']['Config'][0]['Gateway']
    run('systemd-run','--unit=care-decouple-qa-proxy-20261205','--property=WorkingDirectory='+str(ROOT),
        '--property=MemoryMax=96M','--property=CPUQuota=20%','/usr/bin/python3.11',str(ROOT/'synthetic_provider.py'),'--bind',gateway)
    accounts={key:secrets.token_urlsafe(24) for key in ['admin','technical','doctor','outsider']}
    private(ROOT/'accounts.json',json.dumps(accounts))
    env={'DATABASE_URL':'sqlite:////app/backend/data/webui.db','DATA_DIR':'/app/backend/data','STATIC_DIR':'/app/backend/data/static',
        'VECTOR_DB':'pgvector','PGVECTOR_DB_URL':urlunsplit(('postgresql',
            'evaluation:'+quote(password,safe='')+'@vectordb:5432','/care_decoupling_qa','','')),
        'OPENAI_API_BASE_URL':'http://'+gateway+':28189/v1','OPENAI_API_KEY':'synthetic-only',
        'RAG_EMBEDDING_ENGINE':'openai','RAG_EMBEDDING_MODEL':'synthetic-embedding',
        'RAG_OPENAI_API_BASE_URL':'http://'+gateway+':28189/v1','RAG_OPENAI_API_KEY':'synthetic-only',
        'RAG_EMBEDDING_MODEL_AUTO_UPDATE':'false','ENABLE_OLLAMA_API':'false','ENABLE_VERSION_UPDATE_CHECK':'false',
        'ENABLE_SIGNUP':'true','ENABLE_FOLDERS':'true','WEBUI_SECRET_KEY':secrets.token_urlsafe(32),
        'WEBUI_ADMIN_EMAIL':'admin@decouple-qa.example.invalid','WEBUI_ADMIN_PASSWORD':accounts['admin'],
        'WEBUI_ADMIN_NAME':'Synthetic platform admin','ENABLE_ADMIN_CHAT_ACCESS':'true',
        'APP_BUILD_HASH':NAME,'WEBUI_BUILD_HASH':NAME,'WEBUI_URL':'http://127.0.0.1:28187','CORS_ALLOW_ORIGIN':'http://127.0.0.1:28187',
        'CARE_PHONE_AUTH_ENABLED':'1','CARE_PHONE_AUTH_PROVIDER':'mock','CARE_PHONE_AUTH_TEST_ONLY':'1','CARE_PHONE_AUTH_TEST_CODE':'246810',
        'CARE_SOURCE_CONTEXT_POLICY':'v1','CARE_CONTEXT_BUDGET_POLICY':'v1','CARE_CONTEXT_SOURCE_REDUCTION':'v1',
        'CARE_CONTEXT_MODEL_ID':'eval-context-model','CARE_CONTEXT_WINDOW_TOKENS':'131072',
        'CARE_TRACE_ENABLED':'true','CARE_TRACE_DIR':'/app/backend/data/care_diagnostics',
        'ENABLE_TITLE_GENERATION':'false','ENABLE_FOLLOW_UP_GENERATION':'false','ENABLE_TAGS_GENERATION':'false',
        'AUDIT_LOG_LEVEL':'METADATA'}
    private(ROOT/'env',''.join(k+'='+v+'\n' for k,v in env.items()))
    (ROOT/'data').mkdir(mode=0o700,exist_ok=True)
    # The fixed public vocabulary is the only asset copied from the new care
    # installation; verify its public checksum before using it in synthetic QA.
    import hashlib,shutil
    vocabulary=Path('/root/customer-care-preview/data/cache/tiktoken/9b5ad71b2ce5302211f9c61530b329a4922fc6a4')
    assert hashlib.sha256(vocabulary.read_bytes()).hexdigest()=='223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7'
    cache=ROOT/'data/cache/tiktoken';cache.mkdir(mode=0o700,parents=True)
    shutil.copyfile(vocabulary,cache/vocabulary.name)
    run('docker','run','-d','--pull=never','--name',NAME,'--restart=no','--label','qiyuan.synthetic-only=true',
        '--network',NETWORK,'--memory=800m','--memory-swap=1g','--cpus=1','--env-file',str(ROOT/'env'),
        '-p','127.0.0.1:28187:8080','-v',str(ROOT/'source/backend/open_webui')+':/app/backend/open_webui:ro',
        '-v',str(ROOT/'data')+':/app/backend/data','-v',str(ROOT/'accounts.json')+':/tmp/decouple-qa-accounts.json:ro',
        '--log-opt','max-size=5m','--log-opt','max-file=3',image)
    for _ in range(120):
        try:
            check=subprocess.run(['docker','exec',NAME,'python','-c',
                "from urllib.request import urlopen; assert urlopen('http://127.0.0.1:8080/health',timeout=1).status==200"],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
            if check.returncode==0:break
        except OSError:pass
        time.sleep(1)
    else:raise TimeoutError('Synthetic application readiness')
    assert inspect('customer-care-preview')['Id']==production
    result={'synthetic_only':True,'internal_network':True,'legacy_mounts':False,'production_unchanged':True,'image':image}
    private(ROOT/'stage-result.json',json.dumps(result,indent=2));print(json.dumps(result))


if __name__=='__main__':main()
