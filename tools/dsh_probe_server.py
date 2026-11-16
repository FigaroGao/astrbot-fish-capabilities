"""Authenticated loopback probe bridge. No model or tool execution endpoints."""
import hmac
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

class ProbeState:
    def __init__(self, key, names):
        if len(key) < 32: raise ValueError('pairing key too short')
        self.key=key
        self.job={'id':'probe-'+str(time.time_ns()),'kind':'probe','names':names}
        self.result=None
        self.last_seen=0
    def handle(self,path,authorization,body):
        if not hmac.compare_digest(authorization, 'Bearer '+self.key): return 401, {}
        if not isinstance(body,dict): return 400, {}
        if path=='/bridge/poll':
            self.last_seen=time.time()
            return 200, {'job':None if self.result is not None else self.job}
        if path=='/bridge/result':
            result=body.get('result')
            if body.get('id')!=self.job['id'] or not isinstance(result,dict) or set(result)!=set(self.job['names']) or any(type(v) is not bool for v in result.values()):return 400, {}
            self.result=result
            return 200, {'accepted':True}
        return 404, {}

def serve(state, output, port=3081):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            self.connection.settimeout(5)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=16384:raise ValueError()
                body=json.loads(self.rfile.read(size))
                status,result=state.handle(self.path,self.headers.get('Authorization',''),body)
                if status==200:
                    temp=output.with_suffix('.tmp')
                    temp.write_text(json.dumps({'last_seen':state.last_seen,'result':state.result}),encoding='utf-8')
                    temp.replace(output)
            except (ValueError,OSError):status,result=400,{}
            raw=json.dumps(result).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    HTTPServer(('127.0.0.1',port),Handler).serve_forever()

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--key-file',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args()
    serve(ProbeState(Path(args.key_file).read_text().strip(),['web_search','web_fetch','android_screenshot','android_tap']),Path(args.output))
