import json
import time
from http.client import HTTPException
import pytest
from astrbot_plugin_fish_capabilities.services.dsh_connection import DshConnection

class Transport:
    def __init__(self, status=200, headers=(), error=None):
        self.status, self.headers, self.error = status, headers, error
        self.calls = []
        self.closed = False
    def __call__(self, host, port, timeout):
        assert (host, port, timeout) == ('127.0.0.1', 3080, 2)
        return self
    def request(self, method, path, headers):
        self.calls.append((method, path, headers))
        if self.error:
            raise self.error
    def getresponse(self): return self
    def getheaders(self): return self.headers
    def close(self): self.closed = True

@pytest.mark.parametrize('url', ['https://127.0.0.1:3080/?token=x','http://example.com/?token=x','http://127.0.0.1:3080/other?token=x','http://127.0.0.1:3080/?token=x&token=y',None,'http://['])
def test_invalid_pairing_never_connects(tmp_path, url):
    t = Transport()
    assert DshConnection(tmp_path/'cookie',t).pair(url)['state'] == 'invalid_launch_url'
    assert not t.calls

def test_pair_cookie_no_redirect_or_secret_result(tmp_path):
    t = Transport(303,[('Set-Cookie','dsh-auth-test=secret; Max-Age=60; HttpOnly'),('Location','https://example.com/')])
    client = DshConnection(tmp_path/'cookie',t)
    result = client.pair('http://127.0.0.1:3080/?token=launch-secret')
    assert result == {'state':'paired'}
    assert len(t.calls) == 1 and t.closed
    t.status = 200
    assert client.status()['authenticated']
    assert t.calls[-1][2]['Cookie'] == 'dsh-auth-test=secret'

@pytest.mark.parametrize('record', [[],None,{'authority':'evil','expires':9999999999,'cookie':'dsh-auth-x=secret'}, {'authority':'127.0.0.1:3080','expires':0,'cookie':'dsh-auth-x=secret'}, {'authority':'127.0.0.1:3080','expires':9999999999,'cookie':{}}, {'authority':'127.0.0.1:3080','expires':9999999999,'cookie':'dsh-auth-x=secret\r\nX: bad'}])
def test_bad_credentials_not_sent(tmp_path, record):
    path=tmp_path/'cookie'; path.write_text(json.dumps(record))
    t=Transport(401)
    result=DshConnection(path,t).status()
    assert result['authentication_required'] and not result['authenticated']
    assert t.calls[-1][2] == {}

@pytest.mark.parametrize('error',[TimeoutError(),HTTPException()])
def test_failure_closed_and_sanitized(tmp_path,error):
    t=Transport(error=error); client=DshConnection(tmp_path/'cookie',t)
    assert client.status() == {'reachable':False,'authenticated':False}
    assert client.pair('http://127.0.0.1:3080/?token=x') == {'state':'pairing_failed'}
    assert t.closed

def test_missing_cookie_preserves_existing(tmp_path):
    path=tmp_path/'cookie'; path.write_text('old')
    t=Transport(303,[('Set-Cookie','other=x')])
    assert DshConnection(path,t).pair('http://127.0.0.1:3080/?token=x')['state']=='missing_cookie'
    assert path.read_text()=='old'
