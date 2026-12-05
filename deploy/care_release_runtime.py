"""Self-contained release helpers. No evaluation or retired app installation."""
import hashlib,json,sqlite3,subprocess,tarfile
from pathlib import Path
from urllib.request import urlopen
ROOT=Path('/root/customer-care-preview')
CONTAINER='customer-care-preview'


def run(*args):return subprocess.check_output(list(args),text=True).strip()
def environment(path):return dict(line.split('=',1) for line in path.read_text().splitlines() if '=' in line and not line.startswith('#'))
def private_file(path,body):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True);path.write_text(body);path.chmod(0o600)


def snapshot(path):
    result={}
    with sqlite3.connect(path) as db:
        for name in ('hospital_resident','hospital_feedback','hospital_resident_event','customer_care_state',
            'customer_care_document','customer_care_task','chat','chat_message','chat_file','file','folder','access_grant'):
            rows=sorted(db.execute('SELECT * FROM "'+name+'"').fetchall(),key=repr)
            result[name]={'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()}
    return result


def extract(archive,target):
    target.mkdir(parents=True,exist_ok=True)
    with tarfile.open(archive) as bundle:
        for item in bundle.getmembers():
            if not (target/item.name).resolve().is_relative_to(target.resolve()) or item.issym() or item.islnk() or not(item.isdir() or item.isfile()):raise ValueError('Unsafe artifact member')
        bundle.extractall(target)


def healthy(commit=None):
    try:
        if commit is None:commit=json.loads((ROOT/'release.json').read_text())['commit']
        info=json.loads(run('docker','inspect',CONTAINER))[0]
        if not info['State']['Running'] or info['Config']['Labels'].get('vip.ican.care.release')!=commit:return False
        with urlopen('http://127.0.0.1:28184/health',timeout=3) as response:
            if response.status!=200:return False
        with urlopen('http://127.0.0.1:28184/_app/version.json',timeout=3) as response:return json.load(response)['version']==commit
    except Exception:return False


def compatible_rollback(info,original_env,stamp):
    """Retain new business data and additive schema when starting the old code.

    An old Alembic graph cannot resolve a newer revision, even if all its tables
    are compatible. Recreate only the old runtime, explicitly skipping upgrades;
    never downgrade the live revision or restore an old business database.
    """
    assert info['Name']=='/'+CONTAINER
    values=dict(line.split('=',1) for line in original_env.splitlines() if '=' in line and not line.startswith('#'))
    values['ENABLE_DB_MIGRATIONS']='false'
    raw=''.join(k+'='+v+'\n' for k,v in values.items())
    path=ROOT/'backups'/('compatible-rollback-env-'+stamp);private_file(path,raw);private_file(ROOT/'env',raw)
    args=['docker','run','-d','--pull=never','--name',CONTAINER,'--restart','unless-stopped',
        '--network',info['HostConfig']['NetworkMode'],'--add-host','host.docker.internal:host-gateway',
        '--memory',str(info['HostConfig']['Memory']),'--memory-swap',str(info['HostConfig']['MemorySwap']),
        '--cpus','0.6','--env-file',str(path),'-p','127.0.0.1:28184:8080','--log-opt','max-size=5m','--log-opt','max-file=3']
    for key,value in (info['Config']['Labels'] or {}).items():args+=['--label',key+'='+value]
    for mount in info['Mounts']:
        assert mount['Type']=='bind'
        args+=['--mount','type=bind,src='+mount['Source']+',dst='+mount['Destination']+(',readonly' if not mount['RW'] else '')]
    run(*args,info['Image'])
