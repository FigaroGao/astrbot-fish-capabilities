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

@pytest.mark.asyncio
async def test_analysis_is_claimed_once_and_accepts_only_matching_result(tmp_path):
    import asyncio

    (tmp_path / 'pairing.key').write_text('a' * 32)
    service = ProbeService(tmp_path, 0)
    service.start()
    try:
        state = service.state
        auth = 'Bearer ' + 'a' * 32
        poll = {'capabilities': ['analysis']}
        state.handle('/bridge/poll', auth, poll)
        running = asyncio.create_task(service.analyze('Explain why ice floats.'))
        await asyncio.sleep(0)
        assert await service.analyze('A second request') == {'state': 'busy'}
        assert state.handle('/bridge/poll', '', poll)[0] == 401
        job = state.handle('/bridge/poll', auth, poll)[1]['job']
        assert job['text'] == 'Explain why ice floats.'
        assert state.handle('/bridge/poll', auth, poll)[1]['job']['kind'] == 'probe'
        response = {'state': 'completed', 'text': 'Ice is less dense.'}
        assert state.handle('/bridge/result', auth, {'id': 'wrong', 'analysis': response})[0] == 409
        assert state.handle('/bridge/result', auth, {'id': job['id'], 'analysis': response})[0] == 200
        assert await running == response
    finally:
        service.close()
