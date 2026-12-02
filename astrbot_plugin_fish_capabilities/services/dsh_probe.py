"""Authenticated loopback status and owner analysis bridge."""
import asyncio
import threading
import uuid
import hmac
import json
import time
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

def tool_receipts(items):
    if not isinstance(items, list):
        return []
    return [
        {'name': item['name'], 'state': item['state']}
        for item in items[:20]
        if isinstance(item, dict)
        and isinstance(item.get('name'), str)
        and re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', item['name'])
        and item.get('state') in ('succeeded', 'failed', 'unconfirmed')
    ]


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
        self.apps_probe=None
        self.search_probe=None
        self.delegate_probe=None
        self.toolbox_probe=None
        self.toolbox_probe_tools=[]
        self.lock = threading.Lock()
        self.analysis = None
        self.analysis_supported = set()
    def handle(self,path,authorization,body):
        if not hmac.compare_digest(authorization, 'Bearer '+self.key): return 401, {}
        if not isinstance(body,dict): return 400, {}
        if path=='/bridge/poll':
            names=body.get('tool_names',[])
            if not isinstance(names,list) or len(names)>256 or any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}',n) for n in names):return 400, {}
            self.tool_names=names
            self.last_seen=time.time()
            with self.lock:
                capabilities = body.get('capabilities')
                self.analysis_supported = {name for name in ('analysis', 'apps', 'search', 'delegate', 'toolbox', 'source_draft', 'background_play') if isinstance(capabilities, list) and name in capabilities}
                if self.analysis and self.analysis['job']['kind'] in self.analysis_supported and not self.analysis['claimed']:
                    self.analysis['claimed'] = True
                    return 200, {'job': self.analysis['job']}
            return 200, {'job':None if self.result is not None else self.job}
        if path=='/bridge/result':
            if 'analysis' in body:
                with self.lock:
                    task, result = self.analysis, body['analysis']
                    if not task or not task['claimed'] or body.get('id') != task['job']['id']:
                        return 409, {}
                    background_skip = task['job']['kind'] == 'background_play' and isinstance(result, dict) and result.get('state') == 'skipped_difficulty'
                    if not background_skip and (not isinstance(result, dict) or result.get('state') not in (
                        'completed', 'failed', 'timeout', 'model_unavailable', 'session_error', 'tool_failed', 'tool_not_called', 'partial', 'tool_unconfirmed', 'search_unavailable', 'search_provider_failed', 'preset_unavailable'
                    )):
                        return 400, {}
                    clean = {'state': result['state']}
                    if clean['state'] == 'completed':
                        if not isinstance(result.get('text'), str) or not 1 <= len(result['text']) <= 3000:
                            return 400, {}
                        clean['text'] = result['text']
                    workspace = result.get('workspace')
                    if task['job']['kind'] == 'background_play' and isinstance(workspace,str) and re.fullmatch(r'xiaojing-play-[A-Za-z0-9]{6}',workspace):
                        clean['workspace'] = workspace
                    if 'tools' in result:
                        clean['tools'] = tool_receipts(result['tools'])
                    if clean['state'] in ('partial', 'tool_unconfirmed'):
                        clean['retry'] = 'check_current_state_first'
                    if task['result'] is None:
                        task['result'] = clean
                    return 200, {'accepted': True}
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
            apps = body.get("apps_probe")
            if apps in ("tool_passed", "tool_failed", "tool_not_called", "timeout", "session_error", "model_unavailable"):
                self.apps_probe = apps
            search = body.get("search_probe")
            if search in ("completed", "tool_failed", "tool_not_called", "timeout", "session_error", "model_unavailable", "search_unavailable", "search_provider_failed"):
                self.search_probe = search
            delegated = body.get("delegate_probe")
            if delegated in ("completed", "failed", "tool_failed", "tool_not_called", "timeout", "session_error", "model_unavailable"):
                self.delegate_probe = delegated
            toolbox = body.get("toolbox_probe")
            if toolbox in ("completed", "failed", "tool_failed", "tool_not_called", "timeout", "session_error", "model_unavailable", "preset_unavailable", "partial", "tool_unconfirmed"):
                self.toolbox_probe = toolbox
                self.toolbox_probe_tools = tool_receipts(body.get("toolbox_probe_tools"))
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
                    temp.write_text(json.dumps({'last_seen':state.last_seen,'result':state.result,'tool_names':state.tool_names,'execution':state.execution,'session_probe':state.session_probe,'apps_probe':state.apps_probe,'search_probe':state.search_probe,'delegate_probe':state.delegate_probe,'toolbox_probe':state.toolbox_probe,'toolbox_probe_tools':state.toolbox_probe_tools}),encoding='utf-8')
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
        self.state=state
        self.server=make_server(state,self.root/'status.json',self.port)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True,name='xiaojing-dsh-probe')
        self.thread.start()
        return True
    def supports(self, kind):
        if not self.server:
            return False
        state = self.state
        with state.lock:
            return kind in state.analysis_supported and time.time() - state.last_seen <= 35

    async def analyze(self, text, timeout=42, *, kind='analysis'):
        if not self.server:
            return {'state': 'offline'}
        state = self.state
        with state.lock:
            if kind not in state.analysis_supported or time.time() - state.last_seen > 35:
                return {'state': 'offline'}
            if state.analysis is not None:
                return {'state': 'busy'}
            task = {'job': {'id': uuid.uuid4().hex, 'kind': kind, 'text': text},
                    'claimed': False, 'result': None}
            state.analysis = task
        try:
            async with asyncio.timeout(timeout):
                while self.server:
                    with state.lock:
                        if task['result'] is not None:
                            return task['result']
                    await asyncio.sleep(0.2)
        except TimeoutError:
            return {'state': 'timeout'}
        finally:
            with state.lock:
                state.analysis = None
        return {'state': 'offline'}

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
