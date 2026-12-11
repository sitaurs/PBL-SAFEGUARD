#!/usr/bin/env python3
"""Private HTTPS-proxied blob storage; keep evidence on the existing persistent VPS disk."""
import hmac
import os
import re
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path(os.environ.get('SG_BLOB_ROOT','/var/lib/safeguard/evidence'))
TOKEN=os.environ['SG_BLOB_TOKEN']
KEY=re.compile(r'evidence/[0-9a-f-]{36}/[0-9a-f-]{36}\.jpg\Z')
PREFIX='/internal/storage/'
MAX=5*1024*1024

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,code,data=b''):
        self.send_response(code);self.send_header('Content-Length',str(len(data)))
        self.send_header('Content-Type','application/octet-stream');self.send_header('Cache-Control','no-store')
        self.end_headers();self.wfile.write(data)
    def authorized(self):
        return hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+TOKEN)
    def key(self):
        value=self.path[len(PREFIX):] if self.path.startswith(PREFIX) else ''
        return value if KEY.fullmatch(value) else None
    def do_GET(self):
        if not self.authorized():return self.reply(401)
        if self.path==PREFIX+'health':return self.reply(200,b'ok')
        key=self.key()
        if not key:return self.reply(404)
        p=ROOT/key
        try:return self.reply(200,p.read_bytes())
        except FileNotFoundError:return self.reply(404)
        except OSError:return self.reply(503)
    def do_PUT(self):
        if not self.authorized():return self.reply(401)
        key=self.key()
        if not key:return self.reply(404)
        try:size=int(self.headers.get('Content-Length','-1'))
        except ValueError:return self.reply(400)
        if not 0<size<=MAX:return self.reply(413)
        data=self.rfile.read(size)
        if len(data)!=size:return self.reply(400)
        p=ROOT/key
        tmp=None
        try:
            p.parent.mkdir(parents=True,exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=p.parent)
            with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
            try:os.link(tmp,p)
            except FileExistsError:
                if p.read_bytes()!=data:return self.reply(409)
            return self.reply(200)
        except OSError:return self.reply(503)
        finally:
            if tmp:
                try:os.unlink(tmp)
                except FileNotFoundError:pass

if __name__=='__main__':
    ThreadingHTTPServer(('127.0.0.1',18001),Handler).serve_forever()
