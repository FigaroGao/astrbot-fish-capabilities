from astrbot_plugin_fish_capabilities.services.dsh_probe import ProbeService
import json,urllib.request,urllib.error
import pytest

def test_lifecycle_and_auth(tmp_path):
    (tmp_path/'pairing.key').write_text('a'*32)
    service=ProbeService(tmp_path,0)
    assert service.start()
    port=service.server.server_address[1]
    url=f'http://127.0.0.1:{port}/bridge/poll'
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url,data=b'{}'))
        assert e.value.code==401
        req=urllib.request.Request(url,data=b'{}',headers={'Authorization':'Bearer '+'a'*32})
        assert json.load(urllib.request.urlopen(req))['job']['kind']=='probe'
        assert service.start()
    finally:service.close()
    assert service.server is None
    assert service.start()
    service.close()

def test_no_pairing_no_listener(tmp_path):
    assert ProbeService(tmp_path,0).start() is False
