"""Refresh only the stopped, synthetic QA container; reuse its isolated data."""
import argparse
import json
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

ROOT = Path('/root/care-context-qa-20261205')
NAME = ROOT.name


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def inspect(name):
    return json.loads(run('docker', 'inspect', name))[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--refresh-synthetic-only', action='store_true', required=True)
    parser.parse_args()
    assert ROOT.resolve() == Path('/root/care-context-qa-20261205') and not ROOT.is_symlink()
    info, production = inspect(NAME), inspect('customer-care-preview')
    assert info['Config']['Labels']['qiyuan.synthetic-only'] == 'true'
    assert not info['State']['Running'], 'Stop QA explicitly before replacing'
    front = next(m['Source'] for m in production['Mounts'] if m['Destination'] == '/app/build')
    assert all(m['Source'].startswith(str(ROOT) + '/') or
               (m['Destination'] == '/app/build' and m['Source'] == front and not m['RW']) for m in info['Mounts'])
    env_file = ROOT / 'env'
    env = dict(line.split('=', 1) for line in env_file.read_text().splitlines() if '=' in line)
    assert env['DATABASE_URL'] == 'sqlite:////app/backend/data/webui.db'
    env.update(CARE_CONTEXT_SOURCE_REDUCTION='v1')
    env_file.write_text(''.join(key + '=' + value + '\n' for key, value in env.items()))
    env_file.chmod(0o600)
    assert front.startswith('/root/customer-care-preview/releases/') and Path(front).is_dir()
    gateway = json.loads(run('docker', 'network', 'inspect', info['HostConfig']['NetworkMode']))[0]['IPAM']['Config'][0]['Gateway']
    unit = 'care-context-qa-proxy-20261205.service'
    if subprocess.call(['systemctl', 'start', unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
        run('systemd-run', '--unit=' + unit.removesuffix('.service'),
            '--property=WorkingDirectory=' + str(ROOT), '/usr/bin/python3.11',
            str(ROOT / 'synthetic_provider.py'), '--bind', gateway)
    run('docker', 'rm', NAME)
    args = ['docker', 'run', '-d', '--pull=never', '--name', NAME, '--restart=no',
            '--label', 'qiyuan.synthetic-only=true', '--memory=750m', '--memory-swap=1g', '--cpus=1',
            '--network', info['HostConfig']['NetworkMode'], '-p', '127.0.0.1:28185:8080',
            '--env-file', str(env_file), '-v', str(ROOT / 'source/open_webui') + ':/app/backend/open_webui:ro',
            '-v', str(ROOT / 'data') + ':/app/backend/data',
            '-v', str(ROOT / 'accounts.json') + ':/tmp/care-context-qa-accounts.json:ro',
            '-v', front + ':/app/build:ro', production['Image']]
    run(*args)
    for _ in range(120):
        try:
            with urlopen('http://127.0.0.1:28185/health', timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise TimeoutError('Synthetic QA readiness')
    assert inspect('customer-care-preview')['Id'] == production['Id']
    print(json.dumps({'container': NAME, 'production_unchanged': True, 'synthetic_only': True}))


if __name__ == '__main__':
    main()
