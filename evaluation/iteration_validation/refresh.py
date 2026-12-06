"""Refresh only the labelled fictional QA container after its queue drains."""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path('/root/care-iteration-qa-20261206')


def inspect(name):return json.loads(subprocess.check_output(['docker','inspect',name]))[0]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--apply-synthetic-only',action='store_true',required=True)
    parser.add_argument('--frontend-revision');parameters=parser.parse_args()
    if parameters.frontend_revision:assert re.fullmatch('[0-9a-f]{40}',parameters.frontend_revision)
    root=ROOT;name=root.name;info=inspect(name)
    assert root.resolve()==root and info['Config']['Labels'].get('qiyuan.synthetic-only')=='true'
    with sqlite3.connect(root/'data/webui.db') as db:
        assert not db.execute("SELECT 1 FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone()
    prod=inspect('customer-care-preview')['Id']
    sys.path.insert(0,str(root/'source/deploy'))
    from care_frontend_unpack import extract_frontend
    release=json.loads(Path('/root/customer-care-preview/release.json').read_text())
    target=root/('frontend-'+parameters.frontend_revision[:7] if parameters.frontend_revision else 'frontend')
    if target.is_dir() and not any(target.iterdir()):
        assert target.resolve().parent==root and not target.is_symlink();target.rmdir()
    if not target.exists():
        archive=(Path('/root/customer-care-preview')/('care-frontend-'+parameters.frontend_revision[:7]+'.tar.gz')
                 if parameters.frontend_revision else root/'frontend-candidate.tar.gz')
        shared=extract_frontend(archive,target,Path(release['frontend_release']))
        print(json.dumps({'qa_frontend_shared_files':shared}),flush=True)
    if parameters.frontend_revision:
        assert json.loads((target/'_app/version.json').read_text())['version']==parameters.frontend_revision
    env=dict(line.split('=',1) for line in (root/'env').read_text().splitlines() if '=' in line)
    env.update(CARE_CONTEXT_MODEL_ID='deepseek-v4.1-flash-1017',CARE_CONTEXT_SOFT_INPUT_TOKENS='96000',
        CARE_CONTEXT_SOURCE_REDUCTION_TRIGGER_TOKENS='64000',CARE_CONTEXT_LONG_SOURCE_TOKENS='6000',
        CARE_CONTEXT_SOURCE_MAX_CALLS='24',CARE_CONTEXT_SAFETY_TOKENS='8192',CARE_CONTEXT_OUTPUT_RESERVE_TOKENS='24000',
        CARE_EXPERT_PUBLIC_URL='http://localhost:28190',CARE_USAGE_TEST_BUDGET_CNY='35')
    (root/'env').write_text(''.join(k+'='+v+'\n' for k,v in env.items()));(root/'env').chmod(0o600)
    old=name+'-before-refresh-'+str(int(time.time()))
    subprocess.check_call(['docker','stop','-t','30',name],stdout=subprocess.DEVNULL)
    subprocess.check_call(['docker','rename',name,old])
    args=['docker','run','-d','--pull=never','--name',name,'--restart=no','--label','qiyuan.synthetic-only=true',
        '--network','care-iteration-isolated-20261206','--memory=800m','--memory-swap=1100m','--cpus=.8','--env-file',str(root/'env')]
    for mount in info['Mounts']:
        if mount['Destination']=='/app/build':continue
        assert not mount['Source'].startswith('/root/customer-care-preview/data')
        args+=['--mount','type=bind,src='+mount['Source']+',dst='+mount['Destination']+(',readonly' if not mount['RW'] else '')]
    args+=['--mount','type=bind,src='+str(target)+',dst=/app/build,readonly','--log-opt','max-size=5m','--log-opt','max-file=3',info['Image']]
    subprocess.check_call(args,stdout=subprocess.DEVNULL)
    subprocess.check_call(['docker','network','connect','hospital-platform-evaluation_default',name])
    for _ in range(180):
        probe=subprocess.run(['docker','exec',name,'python','-c',
            "from urllib.request import urlopen; assert urlopen('http://127.0.0.1:8080/health',timeout=1).status==200"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if probe.returncode==0:break
        time.sleep(1)
    else:raise TimeoutError('QA readiness; old labelled container retained')
    assert inspect('customer-care-preview')['Id']==prod
    report={'synthetic_only':True,'production_unchanged':True,'test_budget_cny':'35','queue_was_idle':True,
        'old_container_retained':old,'actual_app_readiness':True,'legacy_expert_origin_separate_from_web':True}
    (root/'refresh-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)


if __name__=='__main__':main()
