"""Keep the original MCP URL while routing only expert paths to new care."""
import argparse,hashlib,json,os,subprocess,time
from pathlib import Path
from urllib.request import urlopen

ROOT=Path('/root/customer-care-preview')
BLOCK='''        # Stable expert connection; independent of the retired clinical app.
        @qiyuan_expert path /expert-review/mcp /expert-review/oauth/* /.well-known/oauth-protected-resource /.well-known/oauth-protected-resource/expert-review/mcp /.well-known/oauth-authorization-server
        handle @qiyuan_expert {
                reverse_proxy 127.0.0.1:28184
        }
'''


def candidate(text):
    start=text.index('api.ican.vip {');end=text.index('\n}',start)
    site=text[start:end]
    if '@qiyuan_expert ' in site:
        assert BLOCK.strip() in site
        return text
    assert site.count('        handle {')==1,'Reinspect changed API site'
    site=site.replace('        handle {',BLOCK+'        handle {',1)
    return text[:start]+site+text[end:]


def main():
    import fcntl
    parser=argparse.ArgumentParser();parser.add_argument('--apply',required=True,action='store_true');parser.parse_args()
    os.umask(0o077)
    with urlopen('http://127.0.0.1:28184/.well-known/oauth-authorization-server',timeout=10) as response:
        assert json.load(response)['issuer']=='https://api.ican.vip','Deploy the compatible new issuer first'
    assert (ROOT/'migration/expert-public-client-import.json').is_file()
    with open('/run/lock/caddy-config.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        path=Path('/etc/caddy/Caddyfile');prior=path.read_text();updated=candidate(prior)
        if updated==prior:
            print(json.dumps({'already_routed':True}));return
        staged=path.with_name('Caddyfile.expert-candidate');staged.write_text(updated)
        subprocess.run(['/usr/bin/caddy','validate','--config',str(staged),'--adapter','caddyfile'],check=True,stdout=subprocess.DEVNULL)
        backup=ROOT/'backups'/('Caddyfile-before-expert-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime()))
        backup.write_text(prior);backup.chmod(0o600)
        assert path.read_text()==prior,'Caddy changed concurrently'
        staged.replace(path)
        try:subprocess.run(['systemctl','reload','caddy.service'],check=True)
        except Exception:
            assert path.read_text()==updated;path.write_text(prior)
            subprocess.run(['systemctl','reload','caddy.service'],check=True);raise
        print(json.dumps({'original_mcp_url_retained':True,'old_web_and_miniprogram_routes_unchanged':True,
            'caddy_sha256':hashlib.sha256(updated.encode()).hexdigest(),'previous_config':str(backup)}))


if __name__=='__main__':main()
