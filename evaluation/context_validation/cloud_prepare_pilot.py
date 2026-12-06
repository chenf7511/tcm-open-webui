"""Prepare verified artifacts and private rollback evidence; does not switch services."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tarfile

ROOT = Path('/root/customer-care-preview')
QA = Path('/root/care-context-qa-20261205')
EVIDENCE = ROOT/'context-pilot-20261205'
BACKEND = '499d101'
HOSPITAL = '917e1923-0384-47d1-a1a1-d782920fe193'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def run(*args):return subprocess.check_output(args,text=True).strip()


def main():
    EVIDENCE.mkdir(mode=0o700,exist_ok=True)
    manifest = json.loads((ROOT/'release.json').read_text())
    assert manifest['backend_commit']=='7a6ab88d8b9f8c70d84e5f4aaa106fd5ee5fe84b'
    backend = ROOT/('care-backend-'+BACKEND+'.tar')
    assert backend.is_file()
    verified=0
    with tarfile.open(backend) as archive:
        for item in archive:
            if not item.isfile():continue
            relative = Path(item.name)
            assert relative.parts[:2]==('backend','open_webui') and '..' not in relative.parts
            expected=hashlib.sha256(archive.extractfile(item).read()).hexdigest()
            assert sha(QA/'source'/Path(*relative.parts[1:]))==expected
            verified+=1
    with sqlite3.connect('file:'+str(ROOT/'data/webui.db')+'?mode=ro',uri=True) as db:
        assert db.execute('SELECT name,active FROM care_hospital_workspace WHERE id=?',(HOSPITAL,)).fetchone()==('岐元测试机构',1)
        assert not db.execute("SELECT 1 FROM care_chat_request WHERE status NOT IN ('completed','failed','cancelled') LIMIT 1").fetchone()
        assert not db.execute("SELECT 1 FROM customer_care_document WHERE status='generating' LIMIT 1").fetchone()
    pilot = {**dict.fromkeys(['CARE_SOURCE_CONTEXT_POLICY','CARE_CONTEXT_BUDGET_POLICY','CARE_CONTEXT_SOURCE_REDUCTION'],'v1'),
        'CARE_CONTEXT_HOSPITAL_IDS':HOSPITAL,'CARE_CONTEXT_SOFT_INPUT_TOKENS':96000,
        'CARE_CONTEXT_SOURCE_REDUCTION_TRIGGER_TOKENS':64000,'CARE_CONTEXT_LONG_SOURCE_TOKENS':6000,
        'CARE_CONTEXT_SOURCE_MAX_CALLS':24,'CARE_CONTEXT_MODEL_ID':'deepseek-v4.1-flash-1017',
        'CARE_CONTEXT_WINDOW_TOKENS':262144,'CARE_CONTEXT_SAFETY_TOKENS':8192,'CARE_CONTEXT_OUTPUT_RESERVE_TOKENS':24000}
    path=EVIDENCE/'pilot.json';path.write_text(json.dumps(pilot,indent=2));path.chmod(0o600)
    front = ROOT/('care-frontend-'+manifest['commit'][:7]+'.tar.gz')
    source = Path(manifest['frontend_release'])
    assert source.resolve().is_relative_to(ROOT/'releases') and not source.is_symlink()
    assert not any(p.is_symlink() for p in source.rglob('*'))
    with tarfile.open(front,'w:gz',compresslevel=1,dereference=True) as bundle:
        for file in sorted(source.rglob('*')):
            if file.is_file():bundle.add(file,arcname=str(file.relative_to(source)),recursive=False)
    current=json.loads(run('docker','inspect','customer-care-preview'))[0]
    result={'backend_prefix':BACKEND,'verified_backend_files':verified,'frontend_commit':manifest['commit'],
        'backend_sha256':sha(backend),'frontend_sha256':sha(front),'pilot_sha256':sha(path),
        'preflight':{'production_container':current['Id'],
            'original_tcm_pid':run('systemctl','show','tcm-agent.service','-p','MainPID'),
            'original_tcm_commit':run('git','-C','/root/projects/tcm-agent','rev-parse','HEAD'),
            'release_manifest_sha256':sha(ROOT/'release.json'),
            'caddy_config_sha256':sha(Path('/etc/caddy/customer-care-preview.caddy')),
            'vector_container':json.loads(run('docker','inspect','hospital-eval-pgvector'))[0]['Id']}}
    (EVIDENCE/'preflight.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=='__main__':main()
