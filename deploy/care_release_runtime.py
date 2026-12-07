"""Self-contained release helpers. No evaluation or retired app installation."""
import hashlib,json,sqlite3,subprocess,tarfile
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen
ROOT=Path('/root/customer-care-preview')
CONTAINER='customer-care-preview'


def run(*args):return subprocess.check_output(list(args),text=True).strip()
def environment(path):return dict(line.split('=',1) for line in path.read_text().splitlines() if '=' in line and not line.startswith('#'))


def clinical_prompt_version(artifact, values, previous, requested=None):
    """Keep a release's clinical pin independent of context configuration.

    Existing installations inherit their recorded policy; changing it requires
    an explicit supported pin. Never silently take a newer bundled prompt.
    """
    version = (requested or values.get('CARE_CLINICAL_PROMPT_VERSION')
               or previous.get('master_prompt_version') or '').strip()
    with tarfile.open(artifact) as package:
        supported = set()
        for name in ('customer_care_system.json', 'customer_care_system_baseline.json'):
            member = package.getmember('backend/open_webui/utils/' + name)
            if not member.isfile() or member.size > 1024 * 1024:
                raise ValueError('Invalid bundled clinical policy')
            supported.add(json.load(package.extractfile(member))['version'])
    if not version or version not in supported:
        raise ValueError('Explicit supported CARE_CLINICAL_PROMPT_VERSION required: ' + version)
    return version


def private_file(path,body):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True);path.write_text(body);path.chmod(0o600)


def snapshot(path, *, reference=None, allowed_null_additions=None):
    """Protect every original column; explicitly bound nullable schema additions.

    A new column changes SELECT * even when all historical values are untouched.
    Reference comparisons still reject removed/unknown columns, non-null/defaulted
    additions and any assigned value in an approved newly added column.
    """
    result={}
    allowed_null_additions=allowed_null_additions or {}
    quote=lambda value:'"'+value.replace('"','""')+'"'
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for name in ('hospital_resident','hospital_feedback','hospital_resident_event','customer_care_state',
            'customer_care_document','customer_care_task','chat','chat_message','chat_file','file','folder','access_grant'):
            info={row[1]:row for row in db.execute('PRAGMA table_xinfo('+quote(name)+')')}
            columns=list(info)
            if reference is not None:
                columns=reference[name].get('columns')
                if not columns or any(not isinstance(key,str) for key in columns):
                    raise ValueError('Capture a fresh column-aware business snapshot before release')
                removed=set(columns)-set(info)
                added=set(info)-set(columns)
                if removed or added-set(allowed_null_additions.get(name,())):
                    raise ValueError('Unexpected protected business schema change: '+name)
                for key in added:
                    if info[key][2].upper() != 'TEXT' or info[key][6] != 0:
                        raise ValueError('Only ordinary TEXT actor additions are approved: '+name+'.'+key)
                    if info[key][3] or info[key][4] is not None:
                        raise ValueError('Only nullable, default-free additions are approved: '+name+'.'+key)
                    if db.execute('SELECT 1 FROM '+quote(name)+' WHERE '+quote(key)+' IS NOT NULL LIMIT 1').fetchone():
                        raise ValueError('A newly added operator field must not infer historical values: '+name+'.'+key)
            if not columns:
                raise ValueError('Missing protected business table: '+name)
            rows=sorted(db.execute('SELECT '+','.join(quote(key) for key in columns)+' FROM '+quote(name)).fetchall(),key=repr)
            result[name]={'columns':columns,'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()}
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
