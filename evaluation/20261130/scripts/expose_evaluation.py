"""Add only the two isolated test sites, after their registration gates pass."""
import hashlib
import json
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen, Request
from urllib.error import HTTPError

ROOT=Path('/root/chat-platform-evaluation-20261130')
def http(url, payload=None):
    try:
        req=Request(url,data=None if payload is None else json.dumps(payload).encode(),
                    headers={'Content-Type':'application/json'})
        with urlopen(req,timeout=10) as response:return response.status,response.read()
    except HTTPError as error:return error.code,error.read()

assert http('http://127.0.0.1:8000/health')[0]==200
assert http('http://127.0.0.1:28081/health')[0]==200
assert http('http://127.0.0.1:28082/')[0]==200
assert http('http://127.0.0.1:28081/api/v1/auths/signup',{
    'name':'Not invited','email':'not-invited@hospital-eval.example.com','password':'E2E!123456789'})[0]==403
assert http('http://127.0.0.1:28082/api/auth/register',{
    'name':'Not invited','email':'not-invited@hospital-eval.example.com',
    'password':'E2E!123456789','confirm_password':'E2E!123456789'})[0]==403
config=Path('/etc/caddy/Caddyfile'); original=config.read_text()
marker='# BEGIN hospital-platform-evaluation-20261130'
if marker not in original:
    backups=ROOT/'private/backups';backups.mkdir(exist_ok=True)
    backup=backups/'Caddyfile.before-evaluation'
    if not backup.exists():backup.write_text(original)
    block='\n'+marker+'\n'
    for name,port in [('openwebui',28081),('librechat',28082)]:
        block+=f'''{name}-eval.39.96.116.122.nip.io {{
    tls {{
        alpn http/1.1
    }}
    header -Alt-Svc
    reverse_proxy 127.0.0.1:{port}
    encode gzip
    header X-Robots-Tag "noindex, nofollow, noarchive"
}}
'''
    block+='# END hospital-platform-evaluation-20261130\n'
    candidate=ROOT/'private/Caddyfile.candidate';candidate.write_text(original+block)
    validated=subprocess.run(['caddy','validate','--config',str(candidate),'--adapter','caddyfile'],capture_output=True,text=True)
    if validated.returncode:raise RuntimeError('Caddy candidate validation failed')
    assert config.read_text()==original, 'Caddy configuration changed during validation'
    config.write_text(original+block)
    subprocess.run(['systemctl','reload','caddy'],check=True)
assert http('http://127.0.0.1:8000/health')[0]==200
result={'production_health':'ok','isolated_sites_added':2,'public_registration_closed':True,
        'original_caddy_sha256':hashlib.sha256(original.encode()).hexdigest()}
(ROOT/'evidence/ingress.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
