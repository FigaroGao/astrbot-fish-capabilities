"""Authenticated loopback probe bridge. No model or tool execution endpoints."""
import hmac
import json
import time
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

class ProbeState:
    def __init__(self, key, names):
        if len(key) < 32: raise ValueError('pairing key too short')
        self.key=key
        self.job={'id':'probe-'+str(time.time_ns()),'kind':'probe','names':names}
        self.result=None
        self.last_seen=0
        self.tool_names=[]
        self.execution=None
        self.session_probe=None
    def handle(self,path,authorization,body):
        if not hmac.compare_digest(authorization, 'Bearer '+self.key): return 401, {}
        if not isinstance(body,dict): return 400, {}
        if path=='/bridge/poll':
            names=body.get('tool_names',[])
            if not isinstance(names,list) or len(names)>256 or any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}',n) for n in names):return 400, {}
            self.tool_names=names
            self.last_seen=time.time()
            return 200, {'job':None if self.result is not None else self.job}
        if path=='/bridge/result':
            result=body.get('result')
            if body.get('id')!=self.job['id'] or not isinstance(result,dict) or set(result)!=set(self.job['names']) or any(type(v) is not bool for v in result.values()):return 400, {}
            execution=body.get("execution")
            if execution is not None:
                if not isinstance(execution,dict) or execution.get("tool")!="working_directory" or type(execution.get("completed")) is not bool:return 400, {}
                self.execution={"tool":"working_directory","completed":execution["completed"]}
                reason = execution.get("reason")
                if reason in ("context", "permission", "timeout", "unavailable", "execution_error"):
                    self.execution["reason"] = reason
            probe = body.get("session_probe")
            if probe in ("passed", "model_unavailable", "unexpected_result", "timeout", "session_error"):
                self.session_probe = probe
            self.result=result
            return 200, {'accepted':True}
        return 404, {}

def make_server(state, output, port=3081):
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
                    temp.write_text(json.dumps({'last_seen':state.last_seen,'result':state.result,'tool_names':state.tool_names,'execution':state.execution,'session_probe':state.session_probe}),encoding='utf-8')
                    temp.replace(output)
            except (ValueError,OSError):status,result=400,{}
            raw=json.dumps(result).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    return HTTPServer(('127.0.0.1',port),Handler)


class ProbeService:
    def __init__(self, root, port=3081):
        self.root=Path(root); self.port=port; self.server=None; self.thread=None
    def start(self):
        import threading
        if self.server is not None:return True
        key=self.root/'pairing.key'
        if not key.is_file() or key.is_symlink():return False
        state=ProbeState(key.read_text().strip(),['web_search','web_fetch','android_screenshot','android_tap'])
        self.server=make_server(state,self.root/'status.json',self.port)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True,name='xiaojing-dsh-probe')
        self.thread.start()
        return True
    def close(self):
        if self.server is None:return
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=6)
        self.server=None;self.thread=None


def bridge_status(root):
    """Report fresh bridge evidence without exposing paths or credentials."""
    offline = {'online': False, 'tool_count': 0, 'read_only_probe': 'unverified'}
    try:
        snapshot = json.loads((Path(root) / 'status.json').read_text(encoding='utf-8'))
        age = time.time() - snapshot['last_seen']
        names = snapshot['tool_names']
    except (OSError, ValueError, TypeError, KeyError):
        return offline
    if not 0 <= age <= 35 or not isinstance(names, list):
        return offline
    receipt = snapshot.get('execution')
    result = 'unverified'
    if isinstance(receipt, dict) and receipt.get('tool') == 'working_directory':
        completed = receipt.get('completed')
        if type(completed) is bool:
            result = 'passed' if completed else 'failed'
    return {'online': True, 'tool_count': len(names), 'read_only_probe': result}
