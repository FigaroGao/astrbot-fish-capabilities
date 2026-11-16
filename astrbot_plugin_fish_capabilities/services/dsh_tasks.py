"""DSH v1.1.0 unary protocol; transport supplies authenticated HTTP. No replay."""
import uuid

class DshRpcError(RuntimeError):
    pass

class DshTasks:
    def __init__(self, transport):
        self.transport = transport

    async def _call(self, endpoint, request):
        rpc_id = str(uuid.uuid4())
        envelope = {'type':'client-request','rpcId':rpc_id,'method':endpoint,'payload':{'args':{'request':request}}}
        status, reply = await self.transport('/api/'+endpoint, envelope)
        if status != 200:
            raise DshRpcError('DSH transport refused request')
        if not isinstance(reply,dict) or reply.get('type') != 'server-response' or reply.get('rpcId') != rpc_id:
            raise DshRpcError('DSH invalid response')
        result = reply.get('result')
        if not isinstance(result,dict) or result.get('ok') is not True:
            raise DshRpcError('DSH request failed')
        return result.get('value')

    async def create(self):
        result = await self._call('session/create',{})
        if not isinstance(result,dict) or not isinstance(result.get('sessionId'),str) or not result['sessionId']:
            raise DshRpcError('DSH missing session ID')
        return result['sessionId']

    async def prompt(self, session_id, text, request_id):
        if not all(isinstance(x,str) and x.strip() for x in (session_id,text,request_id)):
            raise ValueError('session, text and stable request ID required')
        await self._call('session/prompt',{'sessionId':session_id,'requestId':request_id,'mode':'queue','content':[{'type':'text','text':text}]})
        return {'state':'accepted','request_id':request_id,'completed':False}

    async def cancel(self, session_id):
        return await self._call('session/cancel',{'sessionId':session_id})


class AuthenticatedHttpTransport:
    """Fixed-loopback unary transport; never redirects or repeats requests."""
    def __init__(self, connection):
        self.connection = connection

    async def __call__(self, path, envelope):
        import asyncio
        import json
        from http.client import HTTPException
        if path not in ('/api/session/create','/api/session/prompt','/api/session/cancel','/api/session/page'):
            raise DshRpcError('Unsupported endpoint')
        headers = self.connection.auth_headers()
        if not headers:
            raise DshRpcError('Local pairing required')
        headers['Content-Type'] = 'application/json'
        def run():
            conn = self.connection.factory('127.0.0.1', 3080, timeout=10)
            try:
                conn.request('POST', path, body=json.dumps(envelope).encode(), headers=headers)
                response=conn.getresponse()
                if response.status != 200:
                    return response.status, {}
                body=response.read(1048577)
                if len(body)>1048576:
                    raise DshRpcError('Response too large')
                return response.status,json.loads(body)
            except (OSError, HTTPException, ValueError):
                raise DshRpcError('DSH transport failed') from None
            finally:
                conn.close()
        return await asyncio.to_thread(run)
