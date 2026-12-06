"""Deterministic protocol fixture. Never forwards requests to real providers."""
import argparse
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bind',required=True);parser.add_argument('--root',type=Path,required=True);args=parser.parse_args()
    assert args.root==Path('/root/care-iteration-qa-20261206')
    captures=args.root/'provider-captures';captures.mkdir(mode=0o700,exist_ok=True)
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,value,status=200):
            body=json.dumps(value).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            self.reply({'object':'list','data':[{'id':'eval-context-model','object':'model','owned_by':'synthetic'}]})
        def do_POST(self):
            length=int(self.headers.get('Content-Length','0'))
            if length>4*1024*1024:return self.reply({'error':'fixture payload limit'},413)
            value=json.loads(self.rfile.read(length));identifier=str(uuid4())
            assert value.get('model') in ('eval-context-model','synthetic-embedding'),'Fixture never accepts a live model'
            with lock:
                path=captures/(identifier+'.json');path.write_text(json.dumps(value));path.chmod(0o600)
            if self.path.endswith('/embeddings'):
                texts=value.get('input',[]);texts=[texts] if isinstance(texts,str) else texts
                return self.reply({'object':'list','data':[{'index':i,'embedding':[0.1]*8,'object':'embedding'} for i,_ in enumerate(texts)],'usage':{'prompt_tokens':17,'total_tokens':17}})
            # Explicit, fictional browser-queue fixture only. This process never
            # accepts live model IDs and is not part of the production image.
            if any(isinstance(m.get('content'),str) and 'SYNTH_WEB_QUEUE_HOLD_4' in m['content']
                   for m in value.get('messages',[]) if m.get('role')=='user'):
                time.sleep(4)
            counters={'prompt_tokens':101,'completion_tokens':19,'total_tokens':120,
                'prompt_tokens_details':{'cached_tokens':50},'completion_tokens_details':{'reasoning_tokens':7}}
            text='已记录本次合成资料。请继续提供本次变化；本回复仅用于工程验证。'
            if not value.get('stream'):
                return self.reply({'id':identifier,'object':'chat.completion','model':value['model'],
                    'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':text}}],'usage':counters})
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('x-request-id',identifier);self.end_headers()
            latest_user = next((m.get('content') for m in reversed(value.get('messages', [])) if m.get('role') == 'user'), '')
            if latest_user == 'SYNTH_WEB_CANCEL_TAIL_HOLD_12':
                # The final two chunks arrive within the checkpoint throttle.
                # A user stop must preserve them, not overwrite with its first snapshot.
                for part in ('SYNTH_PARTIAL_ONLY_', 'BUFFERED_TAIL_', 'RECEIVED_NOT_CHECKPOINTED'):
                    self.wfile.write(('data: ' + json.dumps({'id': identifier, 'model': value['model'],
                        'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': part},
                                     'finish_reason': None}]}) + '\n\n').encode()); self.wfile.flush()
                    time.sleep(.05)
                time.sleep(12)
                text = ''
            if latest_user == 'SYNTH_WEB_PARTIAL_HOLD_12':
                # Persist an unfinished reply before the synthetic process crash.
                for part in ('SYNTH_PARTIAL_ONLY_', 'UNFINISHED_', 'DO_NOT_TREAT_AS_COMPLETE'):
                    self.wfile.write(('data: ' + json.dumps({'id': identifier, 'model': value['model'],
                        'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': part},
                                     'finish_reason': None}]}) + '\n\n').encode()); self.wfile.flush()
                    time.sleep(1)
                time.sleep(12)
                text = ''
            for item in ({'id':identifier,'model':value['model'],'choices':[{'index':0,'delta':{'role':'assistant','content':text},'finish_reason':None}]},
                {'id':identifier,'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]},
                {'id':identifier,'choices':[],'usage':counters}):
                self.wfile.write(('data: '+json.dumps(item)+'\n\n').encode());self.wfile.flush()
            self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush()
    ThreadingHTTPServer((args.bind,28192),Handler).serve_forever()


if __name__=='__main__':main()
