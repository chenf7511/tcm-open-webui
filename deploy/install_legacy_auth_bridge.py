"""Install only the care-local authentication transport; never restart source."""
import argparse
import hashlib
from pathlib import Path
import subprocess

ROOT=Path('/root/customer-care-preview')
UNIT='qiyuan-care-legacy-auth.service'


def run(*args):
    return subprocess.check_output(args,text=True).strip()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    script=ROOT/'legacy_auth_bridge.py'
    assert hashlib.sha256(script.read_bytes()).hexdigest()==args.sha256
    source_pid=run('systemctl','show','tcm-agent.service','-p','MainPID')
    assert source_pid!='MainPID=0'
    assert Path('/root/projects/tcm-agent/.venv/bin/python').exists()
    if not args.apply:
        print('PASS: care-only bridge preflight; no changes')
    else:
        script.chmod(0o600)
        unit=Path('/etc/systemd/system')/UNIT
        body='''[Unit]
Description=Qiyuan care private legacy authentication transport
After=network.target

[Service]
Type=simple
ExecStart=/root/projects/tcm-agent/.venv/bin/python /root/customer-care-preview/legacy_auth_bridge.py
Restart=on-failure
RestartSec=3
UMask=0077
MemoryMax=64M
MemorySwapMax=64M
CPUQuota=10%
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
'''
        if unit.exists():
            assert 'Qiyuan care private legacy authentication transport' in unit.read_text()
        unit.write_text(body);unit.chmod(0o644)
        run('systemctl','daemon-reload')
        run('systemctl','enable',UNIT)
        run('systemctl','restart',UNIT)
        assert source_pid==run('systemctl','show','tcm-agent.service','-p','MainPID')
        assert run('systemctl','is-active',UNIT)=='active'
        print('PASS: care bridge installed; original service PID unchanged; no SMS sent')
