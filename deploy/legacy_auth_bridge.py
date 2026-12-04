"""Care-only Unix-socket transport to the unchanged original authenticator.

Run as a separate local service. No credentials or clinical data are logged.
Only the isolated care container receives this private directory as a mount.
"""
import ipaddress
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
from http.server import BaseHTTPRequestHandler
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SOCKET=Path('/run/qiyuan-care/legacy-auth.sock')


def source_headers(client_ip):
    pid=subprocess.check_output(['systemctl','show','tcm-agent.service','-p','MainPID','--value'],text=True).strip()
    values=dict(item.decode().split('=',1) for item in Path('/proc/'+pid+'/environ').read_bytes().split(b'\0') if b'=' in item)
    token=values.get('TCM_AGENT_API_TOKEN','')
    if not token:
        # Read only the fixed source application's own configuration.
        from dotenv import dotenv_values
        token=dotenv_values('/root/projects/tcm-agent/.env').get('TCM_AGENT_API_TOKEN','')
    return {'Content-Type':'application/json','X-Forwarded-For':client_ip,**({'X-TCM-Agent-Token':token} if token else {})}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        return self.reply(200 if self.path=='/health' else 404,b'{"status":"ready"}' if self.path=='/health' else b'{}')

    def do_POST(self):
        try:
            if self.path not in ('/code','/verify'):
                return self.reply(404,b'{"detail":"Unavailable operation"}')
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=4096:
                return self.reply(413,b'{"detail":"Invalid request size"}')
            body=json.loads(self.rfile.read(length))
            client_ip=str(ipaddress.ip_address(body.pop('client_ip')))
            expected={'mobile'} if self.path=='/code' else {'mobile','code'}
            if set(body)!=expected or not re.fullmatch(r'1[3-9]\d{9}',body['mobile']) or (
                self.path=='/verify' and not re.fullmatch(r'\d{4,8}',body['code'])):
                raise ValueError()
            upstream=Request('http://127.0.0.1:8000/api/v1/auth/phone-login'+self.path,
                data=json.dumps(body).encode(),headers=source_headers(client_ip))
            try:
                with urlopen(upstream,timeout=18) as response:
                    return self.reply(response.status,response.read(256*1024))
            except HTTPError as error:
                return self.reply(error.code,error.read(256*1024))
        except (KeyError,TypeError,ValueError):
            return self.reply(400,b'{"detail":"Invalid authentication request"}')
        except Exception:
            return self.reply(503,b'{"detail":"Original authentication temporarily unavailable"}')

    def reply(self,status,body):
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__=='__main__':
    SOCKET.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    SOCKET.parent.chmod(0o700)
    SOCKET.unlink(missing_ok=True)
    with socketserver.ThreadingUnixStreamServer(str(SOCKET),Handler) as server:
        os.chmod(SOCKET,0o600)
        server.serve_forever()
